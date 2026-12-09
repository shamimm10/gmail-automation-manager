"""Sequential queue — one account at a time, failures skipped, no infinite retry.

Policy:
- Accounts are processed in queue order, exactly one worker at a time.
- A failed account is retried at most MAX_RETRIES (2) times with backoff
  (2s, 4s) *within* the run, then marked failed/skipped and the queue moves on.
- authorization_required / access_revoked are NOT retried — retrying them
  cannot succeed without the owner acting on Google's consent screen.
- A run is resumable: pause stops after the current account; resume continues
  from the next pending item.
"""
from __future__ import annotations

import time
from datetime import datetime

from ..database import SessionLocal
from ..models import Account, ActivityLog, QueueItem, QueueRun
from . import gmail_service

MAX_RETRIES = 2
BACKOFF_SECONDS = (2, 4)
NO_RETRY_STATUSES = {"authorization_required", "access_revoked", "permission_denied", "invalid_config"}


def log(db, action: str, account_email=None, detail=None, actor="system", actor_role="owner"):
    db.add(ActivityLog(actor=actor, actor_role=actor_role, action=action, account_email=account_email, detail=detail))


def create_run(db, account_ids: list[int]) -> QueueRun:
    run = QueueRun(status="running", total_accounts=len(account_ids), started_at=datetime.utcnow())
    db.add(run)
    db.flush()
    for pos, aid in enumerate(account_ids):
        db.add(QueueItem(run_id=run.id, account_id=aid, position=pos))
    db.commit()
    return run


def _run_one_account(db, run: QueueRun, item: QueueItem) -> str:
    """Process one queue item. Returns its final status string."""
    account = db.query(Account).filter(Account.id == item.account_id).first()
    if not account:
        item.status, item.error_detail = "failed", "Account no longer exists."
        return "failed"
    item.status, item.started_at = "running", datetime.utcnow()
    db.commit()

    result = gmail_service.check_connection(account)
    status = result["status"]

    if status == "connected":
        # Connection check passed. In Phase 2 the per-account task set is:
        # unread count + (rules preview). Real Gmail work happens only here,
        # only for authorized accounts, and is recorded in the activity log.
        account.auth_status = "completed"
        item.status = "completed"
        run.completed_count += 1
        run.connected_count += 1
        log(db, "queue_account_completed", account.email, result.get("detail"))
    elif status in NO_RETRY_STATUSES:
        account.auth_status = status
        item.status = "authorization_required" if status == "authorization_required" else "failed"
        item.error_detail = result.get("detail")
        if status == "authorization_required":
            run.auth_required_count += 1
        else:
            run.failed_count += 1
        log(db, "queue_account_failed", account.email, f"{status}: {result.get('detail')}")
    else:
        # Transient failure — retry up to MAX_RETRIES with backoff, then skip.
        attempts = 0
        while attempts < MAX_RETRIES:
            item.attempts = attempts + 1
            db.commit()
            time.sleep(BACKOFF_SECONDS[min(attempts, len(BACKOFF_SECONDS) - 1)])
            result = gmail_service.check_connection(account)
            if result["status"] == "connected":
                account.auth_status = "completed"
                item.status = "completed"
                run.completed_count += 1
                run.connected_count += 1
                log(db, "queue_account_completed_after_retry", account.email, result.get("detail"))
                break
            attempts += 1
        else:
            account.auth_status = "failed"
            item.status = "failed"
            item.error_detail = result.get("detail")
            run.failed_count += 1
            log(db, "queue_account_failed", account.email, f"{result['status']}: {result.get('detail')}")

    item.finished_at = datetime.utcnow()
    db.commit()
    return item.status


def run_queue(run_id: int, stop_after_current: bool = False) -> dict:
    """Synchronous worker entry point (called by the API and by worker/worker.py).
    Processes pending items in order. Safe to call again to resume a paused run.
    """
    db = SessionLocal()
    try:
        run = db.query(QueueRun).filter(QueueRun.id == run_id).first()
        if not run:
            return {"error": "run not found"}
        run.status = "running"
        db.commit()
        items = (
            db.query(QueueItem)
            .filter(QueueItem.run_id == run_id, QueueItem.status == "pending")
            .order_by(QueueItem.position)
            .all()
        )
        for item in items:
            # Re-check pause/stop before each account — one worker, one account.
            db.refresh(run)
            if run.status in ("paused", "stopped"):
                break
            _run_one_account(db, run, item)
            if stop_after_current:
                break
        db.refresh(run)
        pending = db.query(QueueItem).filter(
            QueueItem.run_id == run_id, QueueItem.status == "pending"
        ).count()
        if pending == 0 and run.status == "running":
            run.status = "completed"
            run.finished_at = datetime.utcnow()
        db.commit()
        return summary(run_id)
    finally:
        db.close()


def summary(run_id: int) -> dict:
    db = SessionLocal()
    try:
        run = db.query(QueueRun).filter(QueueRun.id == run_id).first()
        if not run:
            return {"error": "run not found"}
        total = run.total_accounts or 0
        done = run.completed_count + run.failed_count + run.auth_required_count
        return {
            "run_id": run.id,
            "status": run.status,
            "total_accounts": total,
            "connected": run.connected_count,
            "failed": run.failed_count,
            "authorization_required": run.auth_required_count,
            "completed_tasks": run.completed_count,
            "queue_completion_rate": round(done / total, 3) if total else 0,
        }
    finally:
        db.close()
