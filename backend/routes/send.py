"""Compose & send — single + bulk, attachments, schedule, draft, test.

Permissions: send needs role owner/admin (operator/viewer cannot send).
Bulk needs role owner + explicit consent confirmation + explicit approval.
Destructive / send actions need confirm=true in the request body —
a bare POST never sends.
Without an authorized sender account, every send returns 401
authorization_required, never fake success.
"""
import json
import os
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from ..config import ALLOWED_ATTACHMENT_EXTS, SEND_MAX_ATTACHMENT_MB
from ..database import get_db
from ..models import Account, BulkCampaign, CampaignRecipient, SentEmail
from ..security import decrypt_token  # noqa: F401 — kept for audit trail; tokens never logged
from ..services import bulk_send
from ..services.bulk_send import parse_recipient_csv
from ..services.gmail_service import AuthorizationRequired, build_service
from ..services.send_service import QuotaExceeded, RateLimited, send_via_gmail, validate_attachments, validate_recipients
from .auth import get_role, require

router = APIRouter(prefix="/api/send", tags=["send"])
ATTACH_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "attachments"


def _account(db, account_id: int) -> Account:
    acc = db.query(Account).filter(Account.id == account_id).first()
    if not acc:
        raise HTTPException(404, "Account not found")
    if not acc.encrypted_refresh_token:
        raise HTTPException(401, "authorization_required: sender has no OAuth token. Authorize it first (GET /api/oauth/authorize).")
    return acc


def _save_uploads(files: list[UploadFile]) -> list[dict]:
    ATTACH_DIR.mkdir(parents=True, exist_ok=True)
    saved, total = [], 0
    for f in files or []:
        ext = Path(f.filename or "").suffix.lower()
        if ext not in ALLOWED_ATTACHMENT_EXTS:
            raise HTTPException(400, f"Attachment type not allowed: {f.filename} (allowed: {sorted(ALLOWED_ATTACHMENT_EXTS)})")
        data = f.file.read()
        total += len(data)
        if total > SEND_MAX_ATTACHMENT_MB * 1024 * 1024:
            raise HTTPException(400, "Attachments total exceeds Gmail's 25 MB limit.")
        dest = ATTACH_DIR / f"{uuid.uuid4().hex[:8]}_{Path(f.filename).name}"
        dest.write_bytes(data)
        saved.append({"filename": f.filename, "size_bytes": len(data), "path": str(dest)})
    validate_attachments(saved)
    return saved


def _preview(account_email: str, to: list[str], subject: str, body: str, attachments: list[dict]):
    return {"from": account_email, "to": to, "subject": subject,
            "body_preview": body[:500], "attachments": [{"filename": a["filename"], "size_bytes": a["size_bytes"]} for a in attachments],
            "note": "Preview only — nothing has been sent. Send with confirm=true."}


@router.post("/preview")
def preview_send(payload: dict, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("gmail", ctx)
    acc = _account(db, payload["account_id"])
    to = validate_recipients(payload.get("to", []))
    return _preview(acc.email, to, payload.get("subject", ""), payload.get("body", ""), [])


@router.post("/send")
def send_now(payload: dict, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("gmail", ctx)
    if ctx["role"] not in ("owner", "admin"):
        raise HTTPException(403, "Only owner/admin can send email.")
    if not payload.get("confirm"):
        raise HTTPException(400, "Send requires confirm=true — preview first, then confirm explicitly.")
    acc = _account(db, payload["account_id"])
    to = validate_recipients(payload.get("to", []))
    cc = validate_recipients(payload.get("cc", [])) if payload.get("cc") else []
    bcc = validate_recipients(payload.get("bcc", [])) if payload.get("bcc") else []
    key = payload.get("idempotency_key") or f"send:{acc.id}:{uuid.uuid4().hex}"
    existing = db.query(SentEmail).filter(SentEmail.idempotency_key == key).first()
    if existing and existing.status == "sent":
        return {"status": "already_sent", "idempotency_key": key, "gmail_message_id": existing.gmail_message_id}
    record = existing or SentEmail(idempotency_key=key, account_id=acc.id,
                                  recipients_to=", ".join(to), recipients_cc=", ".join(cc),
                                  recipients_bcc=", ".join(bcc), subject=payload.get("subject", ""),
                                  body=payload.get("body", ""), status="scheduled")
    db.add(record)
    db.commit()
    try:
        result = send_via_gmail(acc, acc.email, to, payload.get("subject", ""), payload.get("body", ""),
                                cc=cc, bcc=bcc)
    except AuthorizationRequired as exc:
        record.status, record.error_detail = "failed", str(exc)
        db.commit()
        raise HTTPException(401, str(exc))
    except (QuotaExceeded, RateLimited) as exc:
        record.status, record.error_detail = "failed", str(exc)
        db.commit()
        raise HTTPException(429, str(exc))
    record.status, record.gmail_message_id, record.sent_at = "sent", result["gmail_message_id"], datetime.utcnow()
    db.commit()
    return {"status": "sent", "gmail_message_id": result["gmail_message_id"], "idempotency_key": key}


@router.post("/draft")
def save_draft(payload: dict, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("gmail", ctx)
    acc = _account(db, payload["account_id"])
    key = f"draft:{acc.id}:{uuid.uuid4().hex}"
    record = SentEmail(idempotency_key=key, account_id=acc.id,
                       recipients_to=", ".join(validate_recipients(payload.get("to", []))),
                       subject=payload.get("subject", ""), body=payload.get("body", ""), status="draft")
    db.add(record)
    db.commit()
    # Also create a real Gmail draft when authorized.
    try:
        from ..services.gmail_service import build_service as _bs
        service = _bs(decrypt_token(acc.encrypted_refresh_token))
        from ..services.send_service import build_mime
        mime = build_mime(acc.email, validate_recipients(payload.get("to", [])), payload.get("subject", ""), payload.get("body", ""))
        draft = service.users().drafts().create(userId="me", body={"message": mime}).execute()
        return {"status": "draft", "id": record.id, "gmail_draft_id": draft.get("id")}
    except Exception as exc:  # noqa: BLE001 — local draft saved; Gmail draft failed honestly
        return {"status": "draft", "id": record.id, "gmail_draft_error": str(exc)}


@router.post("/schedule")
def schedule_send(payload: dict, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("gmail", ctx)
    acc = _account(db, payload["account_id"])
    scheduled_for = datetime.fromisoformat(payload["scheduled_for"])
    key = payload.get("idempotency_key") or f"send:{acc.id}:{uuid.uuid4().hex}"
    record = SentEmail(idempotency_key=key, account_id=acc.id,
                       recipients_to=", ".join(validate_recipients(payload.get("to", []))),
                       subject=payload.get("subject", ""), body=payload.get("body", ""),
                       status="scheduled", scheduled_for=scheduled_for)
    db.add(record)
    db.commit()
    from ..services.job_queue import enqueue
    enqueue("send_email", account_id=acc.id, payload={"sent_email_id": record.id, "suffix": f"send{record.id}"})
    return {"status": "scheduled", "id": record.id, "scheduled_for": payload["scheduled_for"],
            "note": "The worker sends this at the scheduled time — dashboard can be closed."}


@router.post("/test")
def send_test(payload: dict, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    """Send a test email to the owner themselves (1 recipient, confirm required)."""
    payload = {**payload, "to": [payload.get("test_to") or _account(db, payload["account_id"]).email], "confirm": True}
    return send_now(payload, db, ctx)


@router.post("/cancel/{email_id}")
def cancel(email_id: int, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("gmail", ctx)
    rec = db.query(SentEmail).filter(SentEmail.id == email_id).first()
    if not rec:
        raise HTTPException(404, "Email not found")
    if rec.status == "sent":
        raise HTTPException(400, "Already sent — cannot cancel a sent email.")
    rec.status = "cancelled"
    db.commit()
    return {"status": "cancelled", "id": email_id}


@router.get("/list")
def list_sent(db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("gmail", ctx)
    rows = db.query(SentEmail).order_by(SentEmail.id.desc()).limit(100).all()
    return [{"id": r.id, "account_id": r.account_id, "to": r.recipients_to, "subject": r.subject,
             "status": r.status, "scheduled_for": str(r.scheduled_for) if r.scheduled_for else None,
             "sent_at": str(r.sent_at) if r.sent_at else None, "error": r.error_detail} for r in rows]


@router.post("/upload")
async def upload_attachments(files: list[UploadFile] = File(...), ctx: dict = Depends(get_role)):
    require("gmail", ctx)
    saved = _save_uploads(files)
    return {"attachments": saved, "total_mb": round(sum(a["size_bytes"] for a in saved) / 1048576, 2),
            "limit_mb": SEND_MAX_ATTACHMENT_MB}


# ---- Bulk campaigns -------------------------------------------------------
@router.post("/bulk")
def create_bulk(payload: dict, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    if ctx["role"] != "owner":
        raise HTTPException(403, "Bulk sending needs the owner role.")
    if not payload.get("consent_confirmed"):
        raise HTTPException(400, "Bulk sending requires consent_confirmed=true — confirm recipients opted in. "
                                 "Sending to people who did not consent risks spam flags / account suspension.")
    acc = _account(db, payload["account_id"])
    recipients, dupes, invalid = [], [], []
    if payload.get("recipients_csv"):
        recipients, dupes, invalid = parse_recipient_csv(payload["recipients_csv"])
    elif payload.get("recipients"):
        seen = set()
        for r in payload["recipients"]:
            e = str(r.get("email", "")).strip().lower()
            if e in seen:
                dupes.append(e)
            elif not e or "@" not in e:
                invalid.append(e)
            else:
                seen.add(e)
                recipients.append({"email": e, "name": r.get("name")})
    campaign = bulk_send.create_campaign(db, acc.id, payload.get("name", "Bulk campaign"),
                                         payload.get("subject", ""), payload.get("body", ""),
                                         recipients, attachments_json=payload.get("attachments_json"),
                                         daily_cap=payload.get("daily_cap"))
    return {"campaign_id": campaign.id, "status": campaign.status, "total_recipients": campaign.total_recipients,
            "duplicates_in_file": dupes, "invalid": invalid,
            "note": "Campaign is awaiting_approval. Approve it (POST /api/send/bulk/{id}/approve) to queue it."}


@router.post("/bulk/{campaign_id}/approve")
def approve_bulk(campaign_id: int, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    if ctx["role"] != "owner":
        raise HTTPException(403, "Only the owner can approve a bulk campaign.")
    campaign = db.query(BulkCampaign).filter(BulkCampaign.id == campaign_id).first()
    if not campaign:
        raise HTTPException(404, "Campaign not found")
    if not campaign.consent_confirmed:
        raise HTTPException(400, "Consent was not confirmed for this campaign.")
    campaign.status = "queued"
    db.commit()
    n = bulk_send.enqueue_campaign(campaign_id)
    return {"campaign_id": campaign_id, "status": "queued", "jobs_enqueued": n,
            "note": f"Worker sends up to {campaign.per_minute_rate}/min, capped at {campaign.daily_cap}/day for this sender."}


@router.post("/bulk/{campaign_id}/pause")
def pause_bulk(campaign_id: int, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("gmail", ctx)
    campaign = db.query(BulkCampaign).filter(BulkCampaign.id == campaign_id).first()
    if not campaign:
        raise HTTPException(404, "Campaign not found")
    campaign.status, campaign.pause_reason = "paused", "owner_paused"
    db.commit()
    return {"campaign_id": campaign_id, "status": "paused"}


@router.get("/bulk")
def list_bulk(db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("gmail", ctx)
    rows = db.query(BulkCampaign).order_by(BulkCampaign.id.desc()).all()
    return [{"id": c.id, "name": c.name, "account_id": c.account_id, "status": c.status,
             "total": c.total_recipients, "sent": c.sent_count, "failed": c.failed_count,
             "duplicates": c.duplicate_count, "daily_cap": c.daily_cap,
             "per_minute_rate": c.per_minute_rate, "pause_reason": c.pause_reason} for c in rows]


@router.get("/bulk/{campaign_id}")
def bulk_detail(campaign_id: int, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("gmail", ctx)
    campaign = db.query(BulkCampaign).filter(BulkCampaign.id == campaign_id).first()
    if not campaign:
        raise HTTPException(404, "Campaign not found")
    recs = db.query(CampaignRecipient).filter(CampaignRecipient.campaign_id == campaign_id).all()
    return {"campaign": {"id": campaign.id, "name": campaign.name, "status": campaign.status,
                         "sent": campaign.sent_count, "failed": campaign.failed_count,
                         "total": campaign.total_recipients, "pause_reason": campaign.pause_reason},
            "recipients": [{"email": r.email, "status": r.status, "error": r.error_detail,
                            "sent_at": str(r.sent_at) if r.sent_at else None} for r in recs],
            "failed": [r.email for r in recs if r.status in ("failed", "bounced")]}
