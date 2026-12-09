"""Persistent job queue — SQLite-backed for the 0-budget tier.

Why SQLite here, and how to swap to Redis (documented in docs/DEPLOYMENT.md):
- Free tier has no Redis server; SQLite needs no extra service, no cost,
  and the queue table survives restarts because it IS the database.
- The interface is deliberately Redis/BullMQ-shaped: enqueue (dedup by key),
  claim-one, complete, fail-with-backoff, recover-stuck. Swapping the
  backend means replacing _enqueue/_claim/_finish with Redis LPUSH/BRPOP
  and a BullMQ job — callers (worker, scheduler, API) do not change.
- Limits (honest): SQLite is single-writer; fine for 5-10 accounts and the
  sequential one-worker design. For 100-500 accounts use Redis + BullMQ
  and PostgreSQL (see docs/DEPLOYMENT.md § migration).

Dedup: job_key = '<task>:<account_id|all>:<YYYY-MM-DD>' (+ optional suffix).
Enqueueing the same key twice returns the existing job instead of a duplicate.
Backoff: retry delays 60s, 300s, 900s (configurable via env JOB_BACKOFF_SECONDS).
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta

from ..database import SessionLocal
from ..models import JobRecord

BACKOFF_SECONDS = [int(x) for x in os.getenv("JOB_BACKOFF_SECONDS", "60,300,900").split(",")]


def enqueue(task: str, account_id: int | None = None, day: str | None = None,
            payload: dict | None = None, max_attempts: int = 3) -> JobRecord:
    day = day or datetime.utcnow().date().isoformat()
    key = f"{task}:{account_id if account_id is not None else 'all'}:{day}"
    if payload and payload.get("suffix"):
        key += f":{payload['suffix']}"
    db = SessionLocal()
    try:
        existing = db.query(JobRecord).filter(JobRecord.job_key == key).first()
        if existing:
            return existing
        job = JobRecord(job_key=key, task=task, account_id=account_id,
                        max_attempts=max_attempts,
                        payload_json=json.dumps(payload or {}))
        db.add(job)
        db.commit()
        db.refresh(job)
        return job
    finally:
        db.close()


def enqueue_for_all_accounts(task: str, day: str | None = None) -> list[JobRecord]:
    """One job per account for a task (sequential worker processes them in order)."""
    from ..models import Account

    db = SessionLocal()
    try:
        ids = [a.id for a in db.query(Account).order_by(Account.id).all()]
    finally:
        db.close()
    return [enqueue(task, account_id=i, day=day) for i in ids] or [enqueue(task, day=day)]


def recover_stuck_jobs(max_running_minutes: int = 10) -> int:
    """Startup recovery (Test D): jobs left 'running' by a killed/crashed worker
    are returned to 'pending' so they are not lost. Attempts are preserved,
    so a repeatedly-crashing job still reaches max_attempts and fails honestly."""
    db = SessionLocal()
    try:
        cutoff = datetime.utcnow() - timedelta(minutes=max_running_minutes)
        stuck = db.query(JobRecord).filter(
            JobRecord.status == "running", JobRecord.updated_at < cutoff
        ).all()
        for job in stuck:
            job.status = "pending"
            job.error_detail = (job.error_detail or "") + " [recovered after worker restart]"
        db.commit()
        return len(stuck)
    finally:
        db.close()


def claim_one() -> JobRecord | None:
    """Claim the oldest due pending job. Single worker = no two workers
    can hold the same account at once (also enforced by sequential design)."""
    db = SessionLocal()
    try:
        now = datetime.utcnow()
        job = (
            db.query(JobRecord)
            .filter(JobRecord.status == "pending")
            .filter((JobRecord.next_retry_at.is_(None)) | (JobRecord.next_retry_at <= now))
            .order_by(JobRecord.created_at)
            .first()
        )
        if not job:
            return None
        job.status = "running"
        job.attempts += 1
        job.updated_at = now
        db.commit()
        db.refresh(job)
        # Detach: return a plain copy so the worker can use it after session close.
        return job
    finally:
        db.close()


def finish(job_id: int, ok: bool, error: str | None = None):
    db = SessionLocal()
    try:
        job = db.query(JobRecord).filter(JobRecord.id == job_id).first()
        if not job:
            return
        if ok:
            job.status, job.error_detail = "completed", None
        elif job.attempts >= job.max_attempts:
            job.status, job.error_detail = "failed", error
        else:
            delay = BACKOFF_SECONDS[min(job.attempts - 1, len(BACKOFF_SECONDS) - 1)]
            job.status = "pending"
            job.next_retry_at = datetime.utcnow() + timedelta(seconds=delay)
            job.error_detail = error
        job.updated_at = datetime.utcnow()
        db.commit()
    finally:
        db.close()


def queue_stats() -> dict:
    db = SessionLocal()
    try:
        rows = db.query(JobRecord).all()
        return {
            "pending": sum(1 for r in rows if r.status == "pending"),
            "running": sum(1 for r in rows if r.status == "running"),
            "completed": sum(1 for r in rows if r.status == "completed"),
            "failed": sum(1 for r in rows if r.status == "failed"),
            "total": len(rows),
        }
    finally:
        db.close()
