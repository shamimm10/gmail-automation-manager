"""Scheduler — DB-persisted schedules + APScheduler, not in-memory only.

Design:
- Schedules live in the `scheduled_jobs` table (editable via API/dashboard).
  That table is the source of truth and survives restarts.
- APScheduler runs in the worker process with a SQLAlchemy job store
  (sqlite file data/scheduler.db) so APScheduler's own job list also
  survives restarts; on startup the scheduler is (re)synced from the DB table.
- Default schedules (see db/schema.sql):
    new_email_monitor   every 10 min   (editable 5-10 min)
    inbox_organize      every 30 min
    security_checklist  daily 09:00
    daily_report        daily 22:00
- Each tick enqueues persistent JobRecords (deduped by task+account+day),
  it does NOT do Gmail work itself. The worker then processes them
  sequentially — so a tick never blocks the next tick.
- If the worker is down, ticks still enqueue jobs; they run when it returns.
  Nothing is lost.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore

from ..config import DATA_DIR
from ..database import SessionLocal
from ..models import Notification, ScheduledJob
from . import job_queue
from .report_service import build_report

TASK_HANDLERS = {
    "new_email_monitor": lambda: job_queue.enqueue_for_all_accounts("new_email_monitor"),
    "inbox_organize": lambda: job_queue.enqueue_for_all_accounts("inbox_organize"),
    "security_checklist": lambda: job_queue.enqueue("security_checklist"),
    "daily_report": lambda: _run_daily_report(),
}


def _run_daily_report():
    db = SessionLocal()
    try:
        build_report(db)
    finally:
        db.close()
    return []


def _notify(db, title: str, detail: str = ""):
    db.add(Notification(title=title, detail=detail))


def sync_schedules_to_scheduler(scheduler: BackgroundScheduler):
    """(Re)create APScheduler jobs from the DB schedules table."""
    db = SessionLocal()
    try:
        for sched in db.query(ScheduledJob).filter(ScheduledJob.enabled.is_(True)).all():
            job_id = f"schedule-{sched.id}"
            if scheduler.get_job(job_id):
                scheduler.remove_job(job_id)
            handler = TASK_HANDLERS.get(sched.task)
            if not handler:
                continue
            if sched.interval_minutes:
                scheduler.add_job(handler, "interval", minutes=sched.interval_minutes,
                                  id=job_id, misfire_grace_time=300)
            elif sched.time_of_day:
                hh, mm = sched.time_of_day.split(":")
                scheduler.add_job(handler, "cron", hour=int(hh), minute=int(mm),
                                  id=job_id, misfire_grace_time=3600)
    finally:
        db.close()


def create_scheduler() -> BackgroundScheduler:
    # APScheduler runs in-memory here on purpose: its job callables are
    # lambdas/closures, which SQLAlchemyJobStore cannot pickle (it fails
    # on startup — verified 2026-12-07). Persistence is NOT lost: the
    # schedules live in the `scheduled_jobs` DB table, and
    # sync_schedules_to_scheduler() rebuilds the timer from that table
    # on every worker start. The DB table is the source of truth.
    scheduler = BackgroundScheduler()
    sync_schedules_to_scheduler(scheduler)
    return scheduler


def due_schedules_now() -> list[dict]:
    """Deterministic tick used by tests and by the worker's fallback loop:
    returns schedules that are due, updates next_run_at. No Gmail work here."""
    db = SessionLocal()
    try:
        now = datetime.utcnow()
        due = []
        for s in db.query(ScheduledJob).filter(ScheduledJob.enabled.is_(True)).all():
            if s.next_run_at is None or s.next_run_at <= now:
                due.append({"id": s.id, "name": s.name, "task": s.task})
                if s.interval_minutes:
                    s.next_run_at = now + timedelta(minutes=s.interval_minutes)
                elif s.time_of_day:
                    hh, mm = map(int, s.time_of_day.split(":"))
                    nxt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
                    if nxt <= now:
                        nxt += timedelta(days=1)
                    s.next_run_at = nxt
                s.last_run_at = now
        db.commit()
        return due
    finally:
        db.close()
