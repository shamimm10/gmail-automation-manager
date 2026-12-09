"""Accounts CRUD + CSV import. No passwords anywhere — OAuth only."""
import csv
import io
import re
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..config import ACCOUNT_STATUSES
from ..database import get_db
from ..models import Account, ActivityLog, SecurityChecklist
from ..security import CHECKLIST_ITEMS
from .auth import get_role, require

router = APIRouter(prefix="/api/accounts", tags=["accounts"])
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


class AccountIn(BaseModel):
    email: str
    label: str | None = None
    notes: str | None = None
    is_demo: bool = False


class AccountOut(BaseModel):
    id: int
    email: str
    label: str | None
    auth_status: str
    notes: str | None
    is_demo: bool

    class Config:
        from_attributes = True


def _validate_email(email: str) -> str:
    email = email.strip().lower()
    if not EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail=f"Invalid email format: {email}")
    return email


def _init_checklist(db, account_id: int):
    for item in CHECKLIST_ITEMS:
        db.add(SecurityChecklist(account_id=account_id, item=item, status="manual_review"))


@router.get("", response_model=list[AccountOut])
def list_accounts(db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("accounts", ctx)
    return db.query(Account).order_by(Account.id).all()


@router.post("", response_model=AccountOut, status_code=201)
def create_account(payload: AccountIn, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("accounts", ctx)
    email = _validate_email(payload.email)
    if db.query(Account).filter(Account.email == email).first():
        raise HTTPException(status_code=409, detail=f"Duplicate account (already exists): {email}")
    acc = Account(email=email, label=payload.label, notes=payload.notes, is_demo=payload.is_demo)
    db.add(acc)
    db.flush()
    _init_checklist(db, acc.id)
    db.add(ActivityLog(actor=ctx["actor"], actor_role=ctx["role"], action="account_created", account_email=email))
    db.commit()
    return acc


@router.get("/{account_id}", response_model=AccountOut)
def get_account(account_id: int, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("accounts", ctx)
    acc = db.query(Account).filter(Account.id == account_id).first()
    if not acc:
        raise HTTPException(404, "Account not found")
    return acc


@router.delete("/{account_id}")
def delete_account(account_id: int, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("accounts", ctx)
    acc = db.query(Account).filter(Account.id == account_id).first()
    if not acc:
        raise HTTPException(404, "Account not found")
    db.delete(acc)
    db.add(ActivityLog(actor=ctx["actor"], actor_role=ctx["role"], action="account_deleted", account_email=acc.email))
    db.commit()
    return {"deleted": acc.email}


@router.post("/import")
async def import_csv(file: UploadFile = File(...), db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    """CSV import. Columns: email, label, auth_status, notes (header row required).
    Duplicate / invalid rows are reported, never silently dropped. No password column
    is accepted — a file containing a password column is rejected outright."""
    require("accounts", ctx)
    raw = (await file.read()).decode("utf-8-sig", errors="strict")
    reader = csv.DictReader(io.StringIO(raw))
    if not reader.fieldnames:
        raise HTTPException(400, "Empty CSV — a header row is required.")
    lowered = [h.strip().lower() for h in reader.fieldnames]
    if "password" in lowered:
        raise HTTPException(400, "Rejected: CSV must never contain passwords. Use Google OAuth (see docs/GOOGLE_OAUTH_SETUP.md).")
    if "email" not in lowered:
        raise HTTPException(400, "CSV must have an 'email' column.")
    created, duplicates, invalid = [], [], []
    for row in reader:
        norm = {(k.strip().lower() if k else ""): (v or "").strip() for k, v in row.items()}
        email = norm.get("email", "")
        if not email:
            continue
        if not EMAIL_RE.match(email.lower()):
            invalid.append(email)
            continue
        if db.query(Account).filter(Account.email == email.lower()).first():
            duplicates.append(email)
            continue
        status = norm.get("auth_status") or norm.get("authorization_status") or "authorization_required"
        if status not in ACCOUNT_STATUSES:
            status = "authorization_required"
        acc = Account(
            email=email.lower(), label=norm.get("label") or None,
            auth_status=status, notes=norm.get("notes") or None,
            is_demo=norm.get("is_demo", "").lower() in ("1", "true", "demo"),
        )
        db.add(acc)
        db.flush()
        _init_checklist(db, acc.id)
        created.append(email.lower())
    db.add(ActivityLog(actor=ctx["actor"], actor_role=ctx["role"], action="csv_import",
                       detail=f"created={len(created)} duplicates={len(duplicates)} invalid={len(invalid)}"))
    db.commit()
    return {"created": created, "duplicates": duplicates, "invalid": invalid,
            "counts": {"created": len(created), "duplicates": len(duplicates), "invalid": len(invalid)}}


@router.post("/clear-demo")
def clear_demo(db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("accounts", ctx)
    n = db.query(Account).filter(Account.is_demo.is_(True)).delete(synchronize_session=False)
    db.add(ActivityLog(actor=ctx["actor"], actor_role=ctx["role"], action="demo_data_cleared", detail=f"removed={n}"))
    db.commit()
    return {"removed_demo_accounts": n}
