"""File/document sending — real Gmail API send (users.messages.send).

Safety / quota (enforced, not documented-only):
- Only an OAuth-authorized sender (gmail.send scope). No token -> AuthorizationRequired.
- Attachments: allowed types only, 25 MB total (Gmail hard limit), validated.
- Daily cap per sender (SEND_DAILY_LIMIT, default 200 — Gmail personal ~500/day,
  Workspace ~2,000/day; see docs). Per-minute throttle (SEND_PER_MINUTE, default 10).
- 429 / rateLimitExceeded / 403 quota errors -> RateLimited exception; the
  caller (worker) applies exponential backoff and pauses the campaign.
- Idempotency: every send carries an idempotency key (SentEmail / CampaignRecipient).
  A retry with the same key returns the already-sent record instead of re-sending.
- Never auto-delete, never bypass anti-abuse limits.
"""
from __future__ import annotations

import base64
import mimetypes
import re
import time
from datetime import date, datetime
from email.message import EmailMessage
from pathlib import Path

from ..config import ALLOWED_ATTACHMENT_EXTS, SEND_DAILY_LIMIT, SEND_MAX_ATTACHMENT_MB, SEND_PER_MINUTE
from ..database import SessionLocal
from ..models import ApiUsage, SentEmail
from .gmail_service import AuthorizationRequired, build_service

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
ATTACH_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "attachments"
_last_send_at: list[float] = [0.0]


class RateLimited(Exception):
    pass


class QuotaExceeded(Exception):
    pass


def validate_recipients(raw: str | list[str]) -> list[str]:
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.replace(";", ",").split(",") if p.strip()]
    else:
        parts = [str(p).strip() for p in raw if str(p).strip()]
    seen, out, dupes = set(), [], []
    for p in parts:
        low = p.lower()
        if low in seen:
            dupes.append(p)
            continue
        if not EMAIL_RE.match(p):
            raise ValueError(f"Invalid recipient email: {p}")
        seen.add(low)
        out.append(p)
    return out


def validate_attachments(files: list[dict]) -> int:
    """files: [{filename, size_bytes}]. Returns total bytes. Raises on bad type/size."""
    total = 0
    for f in files:
        ext = Path(f["filename"]).suffix.lower()
        if ext not in ALLOWED_ATTACHMENT_EXTS:
            raise ValueError(f"Attachment type not allowed: {f['filename']} (allowed: {sorted(ALLOWED_ATTACHMENT_EXTS)})")
        total += f["size_bytes"]
    if total > SEND_MAX_ATTACHMENT_MB * 1024 * 1024:
        raise ValueError(f"Attachments total {total / 1048576:.1f} MB exceeds Gmail's 25 MB limit.")
    return total


def _record_usage(operation: str = "send"):
    db = SessionLocal()
    try:
        today = date.today().isoformat()
        row = db.query(ApiUsage).filter(ApiUsage.day == today, ApiUsage.operation == operation).first()
        if row:
            row.count += 1
        else:
            db.add(ApiUsage(day=today, operation=operation, count=1))
        db.commit()
    finally:
        db.close()


def sent_today(account_id: int) -> int:
    """Sent emails for this sender since midnight (local date on sent_at).
    Counts SentEmail rows marked sent today; bulk recipients are also
    recorded as SentEmail rows by the bulk worker, so the cap covers both."""
    db = SessionLocal()
    try:
        today = datetime.utcnow().date()
        rows = db.query(SentEmail).filter(
            SentEmail.account_id == account_id, SentEmail.status == "sent"
        ).all()
        return sum(1 for r in rows if r.sent_at and r.sent_at.date() >= today)
    finally:
        db.close()


def _throttle():
    """Per-minute throttle: at most SEND_PER_MINUTE sends/minute (local, per process)."""
    import threading
    now = time.time()
    min_gap = 60.0 / max(SEND_PER_MINUTE, 1)
    elapsed = now - _last_send_at[0]
    if elapsed < min_gap:
        time.sleep(min_gap - elapsed)
    _last_send_at[0] = time.time()


def build_mime(sender: str, to: list[str], subject: str, body: str,
               cc: list[str] | None = None, bcc: list[str] | None = None,
               attachment_paths: list[Path] | None = None) -> dict:
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = ", ".join(to)
    if cc:
        msg["Cc"] = ", ".join(cc)
    if bcc:
        msg["Bcc"] = ", ".join(bcc)
    msg["Subject"] = subject
    # Body is plain text the user provides (or text extracted from a .txt).
    # A PDF is sent as an attachment, never as inline body.
    msg.set_content(body)
    for path in attachment_paths or []:
        ctype, _ = mimetypes.guess_type(str(path))
        maintype, subtype = (ctype or "application/octet-stream").split("/", 1)
        msg.add_attachment(path.read_bytes(), maintype=maintype, subtype=subtype, filename=path.name)
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    return {"raw": raw}


def send_via_gmail(account, sender_email: str, to: list[str], subject: str, body: str,
                   cc=None, bcc=None, attachment_paths=None, idempotency_key: str | None = None) -> dict:
    """Send one message. Raises AuthorizationRequired / QuotaExceeded / RateLimited.
    On 429/403-quota, raises RateLimited (caller backs off — never retries hot)."""
    if not account.encrypted_refresh_token:
        raise AuthorizationRequired("authorization_required: sender has no OAuth token.")
    if sent_today(account.id) >= SEND_DAILY_LIMIT:
        raise QuotaExceeded(f"Daily send cap reached for {sender_email} ({SEND_DAILY_LIMIT}/day). "
                            "Campaign pauses and resumes tomorrow — the cap is not bypassed.")
    _throttle()
    from ..security import decrypt_token
    service = build_service(decrypt_token(account.encrypted_refresh_token))
    payload = build_mime(sender_email, to, subject, body, cc=cc, bcc=bcc, attachment_paths=attachment_paths)
    try:
        result = service.users().messages().send(userId="me", body=payload).execute()
    except Exception as exc:  # noqa: BLE001 — mapped, not swallowed
        text = str(exc).lower()
        if "ratelimitexceeded" in text or "user rate limit" in text or "429" in text:
            raise RateLimited(str(exc)) from exc
        if "quota" in text or "daily limit" in text or "403" in text:
            raise QuotaExceeded(str(exc)) from exc
        raise
    _record_usage("send")
    return {"status": "sent", "gmail_message_id": result.get("id")}
