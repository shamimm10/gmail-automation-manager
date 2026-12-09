"""Bulk send — 100-200 recipients per campaign, throttled, per-recipient status.

Flow:
1. Owner creates a campaign (subject/body/attachments) and imports recipients
   via CSV (columns: email, name) or JSON list. Max 200 recipients.
2. Import dedupes: same email twice in the file -> one 'duplicate' row, one pending.
   Invalid emails are reported, never silently sent to.
3. Campaign starts in 'awaiting_approval' (bulk needs owner approval — role owner).
   Owner approves -> 'queued'. The worker then sends one recipient at a time,
   respecting per-minute throttle + daily cap, each as its own persistent job
   (dedup by job_key, idempotent per recipient).
4. Bounce / spam-complaint signals (5xx / 'bounce' / 'spam' in the Gmail error)
   pause the whole campaign immediately and raise a dashboard notification.
   The campaign does NOT keep sending into bounces.
5. Daily cap reached -> campaign pauses with pause_reason='daily_cap_reached'
   and resumes the next day (worker re-queues pending recipients).
"""
from __future__ import annotations

import csv
import io
import re
import uuid
from datetime import datetime

from ..config import BULK_CAMPAIGN_MAX_RECIPIENTS
from ..database import SessionLocal
from ..models import BulkCampaign, CampaignRecipient
from .send_service import QuotaExceeded, RateLimited, validate_recipients

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


def parse_recipient_csv(raw_text: str) -> tuple[list[dict], list[str], list[str]]:
    """Returns (valid, duplicates, invalid). valid entries are unique, lower-cased."""
    reader = csv.DictReader(io.StringIO(raw_text))
    if not reader.fieldnames or "email" not in [h.strip().lower() for h in reader.fieldnames]:
        raise ValueError("CSV must have an 'email' column (optional 'name').")
    seen, valid, dupes, invalid = set(), [], [], []
    for row in reader:
        norm = {(k.strip().lower() if k else ""): (v or "").strip() for k, v in row.items()}
        email = norm.get("email", "").lower()
        if not email:
            continue
        if email in seen:
            dupes.append(email)
            continue
        if not EMAIL_RE.match(email):
            invalid.append(email)
            continue
        seen.add(email)
        valid.append({"email": email, "name": norm.get("name") or None})
    return valid, dupes, invalid


def create_campaign(db, account_id: int, name: str, subject: str, body: str,
                    recipients: list[dict], attachments_json: str | None = None,
                    daily_cap: int | None = None) -> BulkCampaign:
    if len(recipients) > BULK_CAMPAIGN_MAX_RECIPIENTS:
        raise ValueError(f"Campaign max is {BULK_CAMPAIGN_MAX_RECIPIENTS} recipients per campaign; "
                         f"got {len(recipients)}. Split into multiple campaigns.")
    if not recipients:
        raise ValueError("No valid recipients.")
    campaign = BulkCampaign(name=name, account_id=account_id, subject=subject, body=body,
                            attachments_json=attachments_json, consent_confirmed=True,
                            daily_cap=daily_cap or 200, status="awaiting_approval",
                            total_recipients=len(recipients))
    db.add(campaign)
    db.flush()
    for r in recipients:
        db.add(CampaignRecipient(
            campaign_id=campaign.id, email=r["email"], name=r.get("name"),
            idempotency_key=f"bulk:{campaign.id}:{r['email']}:{uuid.uuid4().hex[:8]}"))
    db.commit()
    return campaign


def enqueue_campaign(campaign_id: int) -> int:
    """Enqueue one persistent job per pending recipient. Returns job count.
    Job keys are deduped, so re-enqueueing never double-sends."""
    from .job_queue import enqueue

    db = SessionLocal()
    try:
        campaign = db.query(BulkCampaign).filter(BulkCampaign.id == campaign_id).first()
        if not campaign:
            return 0
        pending = db.query(CampaignRecipient).filter(
            CampaignRecipient.campaign_id == campaign_id,
            CampaignRecipient.status == "pending").all()
        for rec in pending:
            enqueue("send_bulk_recipient", account_id=campaign.account_id,
                    payload={"campaign_id": campaign_id, "recipient_id": rec.id,
                             "suffix": f"campaign{campaign_id}-rec{rec.id}"})
        return len(pending)
    finally:
        db.close()


def is_bounce_error(text: str) -> bool:
    t = (text or "").lower()
    return any(k in t for k in ("bounce", "550", "mailbox unavailable", "spam", "blocked", "suspended"))


def send_one_recipient(campaign_id: int, recipient_id: int) -> str:
    """Worker-side: send to one recipient. Returns 'sent' | 'failed' | 'paused'.
    Raises RateLimited/QuotaExceeded for the worker to back off / pause."""
    from ..models import Account
    from .send_service import send_via_gmail

    db = SessionLocal()
    try:
        campaign = db.query(BulkCampaign).filter(BulkCampaign.id == campaign_id).first()
        rec = db.query(CampaignRecipient).filter(CampaignRecipient.id == recipient_id).first()
        if not campaign or not rec:
            return "failed"
        if campaign.status in ("paused", "completed"):
            return "paused"
        if rec.status == "sent":
            return "sent"  # idempotent: already sent, do not re-send
        account = db.query(Account).filter(Account.id == campaign.account_id).first()
        import json as _json
        from pathlib import Path as _Path
        attachments = []
        if campaign.attachments_json:
            for a in _json.loads(campaign.attachments_json):
                p = _Path(a["path"])
                if p.exists():
                    attachments.append(p)
        result = send_via_gmail(account, account.email, [rec.email], campaign.subject,
                                campaign.body, attachment_paths=attachments)
        rec.status, rec.gmail_message_id, rec.sent_at = "sent", result["gmail_message_id"], datetime.utcnow()
        campaign.sent_count += 1
        db.commit()
        return "sent"
    except (RateLimited, QuotaExceeded) as exc:
        db = SessionLocal()
        try:
            campaign = db.query(BulkCampaign).filter(BulkCampaign.id == campaign_id).first()
            if campaign:
                campaign.status = "paused"
                campaign.pause_reason = "daily_cap_reached" if isinstance(exc, QuotaExceeded) else "rate_limited"
                db.commit()
        finally:
            db.close()
        raise
    except Exception as exc:  # noqa: BLE001
        db = SessionLocal()
        try:
            rec = db.query(CampaignRecipient).filter(CampaignRecipient.id == recipient_id).first()
            campaign = db.query(BulkCampaign).filter(BulkCampaign.id == campaign_id).first()
            if rec:
                rec.status = "bounced" if is_bounce_error(str(exc)) else "failed"
                rec.error_detail = str(exc)[:500]
            if campaign:
                campaign.failed_count += 1
                if is_bounce_error(str(exc)):
                    campaign.status = "paused"
                    campaign.pause_reason = "bounce_detected — campaign paused, do not keep sending into bounces."
            db.commit()
        finally:
            db.close()
        return "bounced" if is_bounce_error(str(exc)) else "failed"
    finally:
        db.close()
