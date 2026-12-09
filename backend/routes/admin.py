"""A3-A6 — account health, costs/quota, maintenance mode, data export/removal."""
import json
import os
import shutil
from datetime import date
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Account, ApiUsage, AppSetting, BulkCampaign, JobRecord, QueueRun, ScheduledJob, SentEmail
from .auth import get_role, require

router = APIRouter(prefix="/api/admin", tags=["admin"])


def _maintenance_on(db) -> bool:
    row = db.query(AppSetting).filter(AppSetting.key == "maintenance_mode").first()
    return bool(row and row.value == "on")


@router.get("/health/accounts")
def account_health(db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("accounts", ctx)
    schedules = {s.task: s.next_run_at for s in db.query(ScheduledJob).all()}
    out = []
    for a in db.query(Account).order_by(Account.id).all():
        pending = db.query(JobRecord).filter(JobRecord.account_id == a.id, JobRecord.status == "pending").count()
        out.append({
            "id": a.id, "email": a.email, "auth_status": a.auth_status,
            "connected": a.auth_status in ("connected", "completed"),
            "last_successful_sync": str(a.last_sync_at) if a.last_sync_at else None,
            "last_activity": str(a.last_activity_at) if a.last_activity_at else None,
            "last_error": a.last_error,
            "pending_tasks": pending, "completed_tasks": a.completed_tasks,
            "next_scheduled_run": str(schedules.get("new_email_monitor")) if schedules.get("new_email_monitor") else None,
        })
    return out


@router.get("/costs")
def costs(ctx: dict = Depends(get_role)):
    """Monthly hosting cost estimate — free tier is NOT guaranteed 24/7.
    Render free tier sleeps after inactivity; Oracle Always Free does not
    sleep but has setup complexity; Fly.io free allowance is limited.
    See docs/DEPLOYMENT.md for exact caveats."""
    return {
        "currency": "USD/month (estimates, check provider pages — prices change)",
        "options": [
            {"host": "Local PC / Raspberry Pi", "cost": 0, "caveat": "Not 24/7 unless the machine stays on. Good for testing only."},
            {"host": "Render free tier", "cost": 0, "caveat": "Free web service sleeps after 15 min inactivity; background worker is NOT free. Not guaranteed 24/7."},
            {"host": "Railway trial", "cost": "5 trial credit, then paid", "caveat": "Trial credit runs out; then ~$5+/mo."},
            {"host": "Oracle Cloud Always Free (Ampere VM)", "cost": 0, "caveat": "Truly always-on free VM (up to 4 OCPU/24GB shared), but signup + setup is the hardest of these."},
            {"host": "Fly.io free allowance", "cost": 0, "caveat": "Free allowance covers a small VM, but overages are billed — set a spending cap."},
            {"host": "Paid VPS (e.g. $5/mo)", "cost": 5, "caveat": "Reliable 24/7 for 5-10 accounts; the honest recommendation for real use."},
        ],
        "gmail_api": "Gmail API itself is free within quota; sending is capped (see /api/admin/quota).",
        "recommendation": "For real 24/7 use, budget ~$5/month for a small VPS. Free tiers are for testing, not a guarantee.",
    }


@router.get("/quota")
def quota(db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("reports", ctx)
    today = date.today().isoformat()
    usage = {r.operation: r.count for r in db.query(ApiUsage).filter(ApiUsage.day == today).all()}
    sent = db.query(SentEmail).filter(SentEmail.status == "sent").count()
    return {"day": today, "api_usage": usage,
            "send_limits": {"personal_gmail_per_day": 500, "workspace_per_day": 2000,
                            "local_soft_cap_per_sender_per_day": int(os.getenv("SEND_DAILY_LIMIT", "200")),
                            "per_minute_throttle": int(os.getenv("SEND_PER_MINUTE", "10"))},
            "note": "Limits are Google's, not ours — the app enforces the local soft cap and throttles, it never bypasses Google's limits."}


@router.get("/maintenance")
def get_maintenance(db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("team", ctx)
    return {"maintenance_mode": "on" if _maintenance_on(db) else "off"}


@router.post("/maintenance")
def set_maintenance(payload: dict, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("team", ctx)
    value = "on" if payload.get("enabled") else "off"
    row = db.query(AppSetting).filter(AppSetting.key == "maintenance_mode").first()
    if row:
        row.value = value
    else:
        db.add(AppSetting(key="maintenance_mode", value=value))
    db.commit()
    return {"maintenance_mode": value, "note": "When on, the worker claims no new jobs."}


@router.get("/resources")
def resources(ctx: dict = Depends(get_role)):
    require("team", ctx)
    total, used, free = shutil.disk_usage("/")
    return {"disk_total_gb": round(total / 1e9, 2), "disk_free_gb": round(free / 1e9, 2),
            "load_avg": os.getloadavg() if hasattr(os, "getloadavg") else None,
            "note": "Lightweight resource monitoring (stdlib only). For production, add provider monitoring."}


@router.get("/export/{account_id}")
def export_account(account_id: int, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    """User data export (GDPR-style): everything stored about this account,
    excluding the encrypted token value itself (only its presence)."""
    require("accounts", ctx)
    acc = db.query(Account).filter(Account.id == account_id).first()
    if not acc:
        raise HTTPException(404, "Account not found")
    return {"account": {"email": acc.email, "label": acc.label, "auth_status": acc.auth_status,
                        "has_encrypted_token": bool(acc.encrypted_refresh_token),
                        "notes": acc.notes, "created_at": str(acc.created_at)},
            "sent_emails": db.query(SentEmail).filter(SentEmail.account_id == account_id).count(),
            "bulk_campaigns": db.query(BulkCampaign).filter(BulkCampaign.account_id == account_id).count(),
            "note": "Token values are never exported. Delete the account to remove its data (below)."}


@router.delete("/remove-account/{account_id}")
def remove_account(account_id: int, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    """Full account removal: deletes the account, its encrypted token, and
    related rows. The owner must also revoke access at
    myaccount.google.com/permissions — the dashboard links to it."""
    require("team", ctx)
    acc = db.query(Account).filter(Account.id == account_id).first()
    if not acc:
        raise HTTPException(404, "Account not found")
    email = acc.email
    db.delete(acc)
    db.commit()
    return {"removed": email, "also_revoke_at": "https://myaccount.google.com/permissions"}
