"""Security audit — checklist + owner-action password-change flow.

The Gmail API CANNOT verify passwords, 2FA, or recovery settings.
Those items are therefore stored as 'manual_review' / 'owner_confirmed' /
'attention' — NEVER 'verified'. The password-change flow is owner-action
only, linking to Google's official security page.
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Account, ActivityLog, SecurityChecklist
from ..services.gmail_service import GOOGLE_SECURITY_URL
from .auth import get_role, require

router = APIRouter(prefix="/api/security", tags=["security"])


@router.get("/checklist/{account_id}")
def checklist(account_id: int, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("security", ctx)
    acc = db.query(Account).filter(Account.id == account_id).first()
    if not acc:
        raise HTTPException(404, "Account not found")
    items = db.query(SecurityChecklist).filter(SecurityChecklist.account_id == account_id).all()
    return {"account": acc.email,
            "items": [{"item": i.item, "status": i.status, "notes": i.notes} for i in items],
            "note": "Items the Gmail API cannot verify are 'manual_review', never 'verified'."}


@router.post("/checklist/{account_id}/{item}/confirm")
def confirm_item(account_id: int, item: str, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    """Owner confirms they reviewed an item themselves (e.g. changed a password
    on Google's site). This records an owner confirmation, not a verification."""
    require("security", ctx)
    row = db.query(SecurityChecklist).filter(
        SecurityChecklist.account_id == account_id, SecurityChecklist.item == item).first()
    if not row:
        raise HTTPException(404, "Checklist item not found")
    row.status = "owner_confirmed"
    acc = db.query(Account).filter(Account.id == account_id).first()
    db.add(ActivityLog(actor=ctx["actor"], actor_role=ctx["role"], action="security_item_confirmed",
                       account_email=acc.email if acc else None, detail=item))
    db.commit()
    return {"item": item, "status": "owner_confirmed"}


@router.get("/password-change/{account_id}")
def password_change(account_id: int, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    """Owner-action flow: the system never changes a Gmail password via API
    (Google does not allow it). It gives the owner the official link + checklist."""
    require("security", ctx)
    acc = db.query(Account).filter(Account.id == account_id).first()
    if not acc:
        raise HTTPException(404, "Account not found")
    return {
        "account": acc.email,
        "status": "owner_action_required",
        "google_official_url": GOOGLE_SECURITY_URL,
        "steps": [
            "Open the Google security page above as the account owner.",
            "Change the password there (and review 2FA / recovery email / phone).",
            "Return here and confirm the checklist item 'password_review'.",
        ],
        "note": "The system will never ask for, store, or change your Gmail password.",
    }
