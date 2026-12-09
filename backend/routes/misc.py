"""Health, activity logs, notifications, team — read/admin endpoints."""
import os
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..database import get_db, SessionLocal
from ..models import ActivityLog, Notification, TeamMember
from ..services import job_queue
from .auth import get_role, require

router = APIRouter(tags=["misc"])


@router.get("/api/health")
def health():
    return {"status": "ok", "service": "gmail-automation-manager", "time": datetime.utcnow().isoformat()}


@router.get("/api/health/worker")
def worker_health(ctx: dict = Depends(get_role)):
    """Worker health monitoring: heartbeat file written by worker/worker.py,
    plus persistent queue counts from the DB. If the worker has never run,
    heartbeat is null — reported honestly, not faked."""
    require("queue", ctx)
    from ..config import DATA_DIR
    hb_file = DATA_DIR / "worker_heartbeat.txt"
    heartbeat = hb_file.read_text().strip() if hb_file.exists() else None
    return {"worker_heartbeat": heartbeat, "queue": job_queue.queue_stats(),
            "note": "Heartbeat is written by the worker every loop (5s). "
                    "Null means the worker has not run since the last start."}


@router.get("/api/activity")
def activity(db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("reports", ctx)
    rows = db.query(ActivityLog).order_by(ActivityLog.id.desc()).limit(100).all()
    return [{"id": r.id, "actor": r.actor, "role": r.actor_role, "action": r.action,
             "account_email": r.account_email, "detail": r.detail,
             "created_at": str(r.created_at)} for r in rows]


@router.get("/api/notifications")
def notifications(db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    rows = db.query(Notification).order_by(Notification.id.desc()).limit(50).all()
    return [{"id": n.id, "kind": n.kind, "title": n.title, "detail": n.detail,
             "account_email": n.account_email, "is_read": n.is_read,
             "created_at": str(n.created_at)} for n in rows]


@router.post("/api/notifications/{nid}/read")
def mark_read(nid: int, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    n = db.query(Notification).filter(Notification.id == nid).first()
    if not n:
        raise HTTPException(404, "Notification not found")
    n.is_read = True
    db.commit()
    return {"id": nid, "is_read": True}


@router.get("/api/team")
def list_team(db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("team", ctx)
    return [{"id": m.id, "name": m.name, "email": m.email, "role": m.role}
            for m in db.query(TeamMember).all()]


@router.post("/api/team", status_code=201)
def add_team(payload: dict, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("team", ctx)
    if payload.get("role") not in ("owner", "admin", "operator", "viewer"):
        raise HTTPException(400, "role must be owner, admin, operator or viewer")
    m = TeamMember(name=payload["name"], email=payload["email"], role=payload["role"])
    db.add(m)
    db.commit()
    return {"id": m.id, "name": m.name, "email": m.email, "role": m.role}


@router.get("/api/overview")
def overview(db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    from ..models import Account, QueueRun
    accounts = db.query(Account).all()
    latest = db.query(QueueRun).order_by(QueueRun.id.desc()).first()
    return {
        "total_accounts": len(accounts),
        "connected": sum(1 for a in accounts if a.auth_status in ("connected", "completed")),
        "needs_authorization": sum(1 for a in accounts if a.auth_status == "authorization_required"),
        "failed": sum(1 for a in accounts if a.auth_status in ("failed", "access_revoked", "api_error", "temporarily_unavailable", "permission_denied", "invalid_config")),
        "completed_tasks": sum(1 for a in accounts if a.auth_status == "completed"),
        "demo_accounts": sum(1 for a in accounts if a.is_demo),
        "latest_run": {"id": latest.id, "status": latest.status} if latest else None,
        "persistent_jobs": job_queue.queue_stats(),
    }
