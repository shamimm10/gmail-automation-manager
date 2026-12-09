"""Gmail API service — OAuth 2.0 ONLY.

Honesty contract (enforced by every method below):
- No OAuth token  -> return {"status": "authorization_required", ...}, never fake data.
- No plaintext passwords, no automated login, no CAPTCHA/OTP/2FA bypass anywhere.
- Destructive actions are preview-first: archive/label are the only writes in Phase 1-2.
  Nothing here deletes mail. Important mail is never auto-deleted by design.
"""
from __future__ import annotations

import os
import time
from datetime import date
from typing import Any


def _record_api_usage(operation: str):
    """A5 — count Gmail API calls per day (quota monitoring). Best-effort."""
    try:
        from ..database import SessionLocal
        from ..models import ApiUsage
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
    except Exception:
        pass


def call_with_backoff(fn, operation: str, max_attempts: int = 3):
    """A5 — rate-limit backoff: on 429/403-quota, wait 2s, 4s, 8s then give up.
    Never retries hot, never bypasses the limit."""
    delay = 2
    for attempt in range(max_attempts):
        try:
            result = fn()
            _record_api_usage(operation)
            return result
        except Exception as exc:  # noqa: BLE001
            text = str(exc).lower()
            if ("ratelimitexceeded" in text or "429" in text or "quota" in text) and attempt < max_attempts - 1:
                time.sleep(delay)
                delay *= 2
                continue
            raise

from ..config import GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_OAUTH_SCOPES, GOOGLE_REDIRECT_URI

GOOGLE_SECURITY_URL = "https://myaccount.google.com/security"


class AuthorizationRequired(Exception):
    pass


def oauth_configured() -> bool:
    return bool(GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET)


def build_oauth_flow():
    """Return a Google OAuth flow, or raise with a clear, actionable message."""
    if not oauth_configured():
        raise RuntimeError(
            "Google OAuth is not configured. Set GOOGLE_CLIENT_ID and "
            "GOOGLE_CLIENT_SECRET in .env — see docs/GOOGLE_OAUTH_SETUP.md. "
            "Each Gmail owner must consent individually on Google's consent screen."
        )
    from google_auth_oauthlib.flow import Flow

    return Flow.from_client_config(
        {
            "web": {
                "client_id": GOOGLE_CLIENT_ID,
                "client_secret": GOOGLE_CLIENT_SECRET,
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
                "redirect_uris": [GOOGLE_REDIRECT_URI],
            }
        },
        scopes=GOOGLE_OAUTH_SCOPES,
        redirect_uri=GOOGLE_REDIRECT_URI,
    )


def build_service(refresh_token: str):
    """Build an authorized Gmail API client from a decrypted refresh token."""
    if not refresh_token:
        raise AuthorizationRequired("No OAuth refresh token stored for this account.")
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=GOOGLE_CLIENT_ID,
        client_secret=GOOGLE_CLIENT_SECRET,
        scopes=GOOGLE_OAUTH_SCOPES,
    )
    return build("gmail", "v1", credentials=creds)


def check_connection(account) -> dict[str, Any]:
    """Check one account's OAuth connection. Used by the sequential queue.

    Returns a status dict; never raises for expected Gmail failures —
    the queue maps them to the account status enum instead.
    """
    if not account.encrypted_refresh_token:
        return {"status": "authorization_required", "detail": "No OAuth token stored. Owner must authorize on Google's consent screen."}
    if not oauth_configured():
        return {"status": "invalid_config", "detail": "GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET are not set in .env."}
    try:
        from ..security import decrypt_token

        token = decrypt_token(account.encrypted_refresh_token)
    except ValueError as exc:
        return {"status": "invalid_config", "detail": str(exc)}
    try:
        service = build_service(token)
        profile = call_with_backoff(lambda: service.users().getProfile(userId="me").execute(), "profile")
        return {"status": "connected", "detail": f"Connected as {profile.get('emailAddress')}", "profile": profile}
    except Exception as exc:  # noqa: BLE001 — mapped to enum, logged by caller
        msg = str(exc).lower()
        if "invalid_grant" in msg or "revoked" in msg:
            return {"status": "access_revoked", "detail": str(exc)}
        if "insufficient" in msg or "permission" in msg or "forbidden" in msg:
            return {"status": "permission_denied", "detail": str(exc)}
        if "unavailable" in msg or "timeout" in msg or "503" in msg:
            return {"status": "temporarily_unavailable", "detail": str(exc)}
        return {"status": "api_error", "detail": str(exc)}


def _require_service(account):
    if not account.encrypted_refresh_token:
        raise AuthorizationRequired("authorization_required: this account has no OAuth token.")
    from ..security import decrypt_token

    return build_service(decrypt_token(account.encrypted_refresh_token))


def list_messages(account, query: str = "", max_results: int = 20) -> dict[str, Any]:
    service = _require_service(account)
    resp = service.users().messages().list(userId="me", q=query, maxResults=max_results).execute()
    return {"status": "connected", "messages": resp.get("messages", []), "result_size_estimate": resp.get("resultSizeEstimate", 0)}


def search_messages(account, sender=None, subject=None, keyword=None, after=None, before=None, unread_only=False, label=None, has_attachment=False) -> dict[str, Any]:
    parts = []
    if sender:
        parts.append(f"from:{sender}")
    if subject:
        parts.append(f"subject:{subject}")
    if keyword:
        parts.append(keyword)
    if after:
        parts.append(f"after:{after}")
    if before:
        parts.append(f"before:{before}")
    if unread_only:
        parts.append("is:unread")
    if label:
        parts.append(f"label:{label}")
    if has_attachment:
        parts.append("has:attachment")
    return list_messages(account, query=" ".join(parts))


def get_message(account, message_id: str) -> dict[str, Any]:
    service = _require_service(account)
    msg = service.users().messages().get(userId="me", id=message_id, format="metadata", metadataHeaders=["From", "Subject", "Date"]).execute()
    return {"status": "connected", "message": msg}


def create_label(account, name: str) -> dict[str, Any]:
    service = _require_service(account)
    label = service.users().labels().create(userId="me", body={"name": name}).execute()
    return {"status": "connected", "label": label}


def apply_label(account, message_ids, label_id: str) -> dict[str, Any]:
    service = _require_service(account)
    service.users().messages().batchModify(
        userId="me", body={"ids": message_ids, "addLabelIds": [label_id]}
    ).execute()
    return {"status": "connected", "applied_to": len(message_ids), "label_id": label_id}


def remove_label(account, message_ids, label_id: str) -> dict[str, Any]:
    service = _require_service(account)
    service.users().messages().batchModify(
        userId="me", body={"ids": message_ids, "removeLabelIds": [label_id]}
    ).execute()
    return {"status": "connected", "removed_from": len(message_ids), "label_id": label_id}


def archive_messages(account, message_ids, preview_only: bool = False) -> dict[str, Any]:
    """Archive = remove INBOX label. Preview first — never delete. Important mail is
    excluded by the rules engine before this is ever called (see rules_engine.py)."""
    if preview_only:
        return {"status": "preview", "would_archive": len(message_ids), "message_ids": message_ids}
    service = _require_service(account)
    service.users().messages().batchModify(
        userId="me", body={"ids": message_ids, "removeLabelIds": ["INBOX"]}
    ).execute()
    return {"status": "connected", "archived": len(message_ids)}


def monitor_new(account, since_history_id=None) -> dict[str, Any]:
    """New-email monitoring via Gmail history / unread search. Returns honest
    authorization_required when there is no token — no fake '0 new emails'."""
    return search_messages(account, unread_only=True)
