"""Sequential queue controls + worker health + persistent job queue view."""
import threading
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..database import get_db, SessionLocal
from ..models import Account, QueueRun
from ..services import job_queue, queue_service
from .auth import get_role, require

router = APIRouter(prefix="/api/queue", tags=["queue"])
_background_threads: dict[int, threading.Thread] = {}


@router.get("/status")
def queue_status(db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("queue", ctx)
    latest = db.query(QueueRun).order_by(QueueRun.id.desc()).first()
    return {
        "latest_run": queue_service.summary(latest.id) if latest else None,
        "persistent_jobs": job_queue.queue_stats(),
    }


@router.post("/start")
def start_queue(db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("queue", ctx)
    account_ids = [a.id for a in db.query(Account).order_by(Account.id).all()]
    if not account_ids:
        return {"error": "No accounts imported yet. Import accounts first."}
    run = queue_service.create_run(db, account_ids)
    # Run in a background thread so the dashboard does not need to stay open.
    # The persistent worker (worker/worker.py) is the 24/7 path; this thread
    # is the local/demo path for the same sequential logic.
    t = threading.Thread(target=queue_service.run_queue, args=(run.id,), daemon=True)
    t.start()
    _background_threads[run.id] = t
    return {"run_id": run.id, "status": "running", "total_accounts": len(account_ids)}


@router.post("/{run_id}/pause")
def pause_queue(run_id: int, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("queue", ctx)
    run = db.query(QueueRun).filter(QueueRun.id == run_id).first()
    if not run:
        return {"error": "run not found"}
    run.status = "paused"
    db.commit()
    return {"run_id": run_id, "status": "paused"}


@router.post("/{run_id}/resume")
def resume_queue(run_id: int, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("queue", ctx)
    run = db.query(QueueRun).filter(QueueRun.id == run_id).first()
    if not run:
        return {"error": "run not found"}
    run.status = "running"
    db.commit()
    t = threading.Thread(target=queue_service.run_queue, args=(run.id,), daemon=True)
    t.start()
    return {"run_id": run_id, "status": "running"}


@router.post("/{run_id}/stop")
def stop_queue(run_id: int, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("queue", ctx)
    run = db.query(QueueRun).filter(QueueRun.id == run_id).first()
    if not run:
        return {"error": "run not found"}
    run.status = "stopped"
    db.commit()
    return {"run_id": run_id, "status": "stopped"}


@router.get("/{run_id}/summary")
def run_summary(run_id: int, ctx: dict = Depends(get_role)):
    require("queue", ctx)
    return queue_service.summary(run_id)


@router.get("/jobs")
def list_jobs(ctx: dict = Depends(get_role)):
    require("queue", ctx)
    db = SessionLocal()
    try:
        from ..models import JobRecord
        jobs = db.query(JobRecord).order_by(JobRecord.id.desc()).limit(100).all()
        return [{"id": j.id, "job_key": j.job_key, "task": j.task, "account_id": j.account_id,
                 "status": j.status, "attempts": j.attempts, "error_detail": j.error_detail,
                 "created_at": str(j.created_at)} for j in jobs]
    finally:
        db.close()


@router.post("/jobs/retry-eligible")
def retry_eligible(ctx: dict = Depends(get_role)):
    """Re-queue failed jobs (once, as new attempts) — no infinite retry."""
    require("queue", ctx)
    db = SessionLocal()
    try:
        from ..models import JobRecord
        failed = db.query(JobRecord).filter(JobRecord.status == "failed").all()
        for j in failed:
            j.status, j.attempts, j.next_retry_at, j.error_detail = "pending", 0, None, None
        db.commit()
        return {"requeued": len(failed)}
    finally:
        db.close()
