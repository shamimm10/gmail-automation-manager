"""Google OAuth 2.0 — connect / callback / disconnect / status.

Flow: GET /api/oauth/authorize?account_id=N  -> Google consent screen
      GET /api/oauth/callback?code=...&state=<account_id>
          -> exchange code, encrypt refresh token with Fernet, store it,
             mark account 'connected'. No plaintext passwords ever.
Each Gmail owner must consent individually; there is no way around that,
and this code does not try.
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Account, ActivityLog
from ..security import encrypt_token
from ..services import gmail_service
from .auth import get_role, require

router = APIRouter(prefix="/api/oauth", tags=["oauth"])


@router.get("/authorize")
def authorize(account_id: int, db: Session = Depends(get_db)):
    acc = db.query(Account).filter(Account.id == account_id).first()
    if not acc:
        raise HTTPException(404, "Account not found")
    try:
        flow = gmail_service.build_oauth_flow()
    except RuntimeError as exc:
        raise HTTPException(400, str(exc))
    url, _ = flow.authorization_url(access_type="offline", prompt="consent",
                                    login_hint=acc.email, state=str(account_id))
    return {"authorize_url": url, "account": acc.email,
            "note": "Open this URL as the owner of that Gmail account and consent on Google's screen."}


@router.get("/callback")
def callback(request: Request, db: Session = Depends(get_db)):
    code = request.query_params.get("code")
    state = request.query_params.get("state")
    error = request.query_params.get("error")
    if error:
        raise HTTPException(400, f"Google OAuth failed: {error}")
    if not code or not state:
        raise HTTPException(400, "Missing code/state from Google.")
    acc = db.query(Account).filter(Account.id == int(state)).first()
    if not acc:
        raise HTTPException(404, "Account not found")
    try:
        flow = gmail_service.build_oauth_flow()
        flow.fetch_token(code=code)
    except RuntimeError as exc:
        raise HTTPException(400, str(exc))
    creds = flow.credentials
    if not creds.refresh_token:
        raise HTTPException(400, "Google did not return a refresh token. Re-authorize with prompt=consent (the authorize URL already does this).")
    acc.encrypted_refresh_token = encrypt_token(creds.refresh_token)
    acc.auth_status = "connected"
    db.add(ActivityLog(action="oauth_connected", account_email=acc.email, detail="Refresh token stored encrypted (Fernet)."))
    db.commit()
    return {"status": "connected", "account": acc.email}


@router.get("/status/{account_id}")
def oauth_status(account_id: int, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("accounts", ctx)
    acc = db.query(Account).filter(Account.id == account_id).first()
    if not acc:
        raise HTTPException(404, "Account not found")
    return {"account": acc.email, "auth_status": acc.auth_status,
            "has_encrypted_token": bool(acc.encrypted_refresh_token),
            "oauth_configured": gmail_service.oauth_configured()}


@router.post("/disconnect/{account_id}")
def disconnect(account_id: int, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    """Remove the stored token locally and mark authorization_required.
    Revoking on Google's side is the owner's step:
    https://myaccount.google.com/permissions — linked in the dashboard."""
    require("accounts", ctx)
    acc = db.query(Account).filter(Account.id == account_id).first()
    if not acc:
        raise HTTPException(404, "Account not found")
    acc.encrypted_refresh_token = None
    acc.auth_status = "authorization_required"
    db.add(ActivityLog(actor=ctx["actor"], actor_role=ctx["role"], action="oauth_disconnected",
                       account_email=acc.email,
                       detail="Local token deleted. Also revoke at myaccount.google.com/permissions."))
    db.commit()
    return {"status": "authorization_required", "account": acc.email,
            "revoke_on_google": "https://myaccount.google.com/permissions"}
