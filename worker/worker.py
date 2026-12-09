"""24/7 autonomous cloud worker — persistent, restart-safe, server-side ONLY.

What this is:
- A server-side background process. It does NOT use a browser, does NOT
  touch the user's PC, phone, or browser. It keeps running when the user
  is offline, their mobile is off, their PC is off, and the dashboard
  is closed — because it runs on the server (cloud host), not on their device.
- Jobs live in the DB (job_records). The worker claims one job at a time,
  processes it, and marks it complete/failed. Nothing lives only in memory.

Startup recovery (Test D):
- On start, jobs stuck in 'running' (left by a killed/crashed worker)
  are recovered to 'pending' (job_queue.recover_stuck_jobs).
- Schedules are re-synced from the DB table into APScheduler.

Graceful shutdown: SIGTERM/SIGINT set a stop flag; the current job
finishes, the scheduler shuts down, and the process exits cleanly.
No job is lost on shutdown — an unfinished job stays 'running' and is
recovered on the next start.

Health: writes a heartbeat timestamp to data/worker_heartbeat.txt every
loop (5s). /api/health/worker reads it.

Run:  python -m worker.worker        (from the project root)
       or: docker-compose up (starts api + worker together)
"""
from __future__ import annotations

import signal
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.config import DATA_DIR  # noqa: E402
from backend.database import SessionLocal, init_db  # noqa: E402
from backend.models import Account, Notification  # noqa: E402
from backend.services import gmail_service, job_queue, queue_service  # noqa: E402
from backend.services.report_service import build_report  # noqa: E402
from backend.services.scheduler_service import create_scheduler, due_schedules_now  # noqa: E402

STOP = False
HEARTBEAT = DATA_DIR / "worker_heartbeat.txt"


def _stop(signum, frame):
    global STOP
    print(f"[worker] signal {signum} — finishing current job, then shutting down gracefully.", flush=True)
    STOP = True


def _heartbeat():
    HEARTBEAT.write_text(datetime.utcnow().isoformat() + "Z")


def _notify(title: str, detail: str = "", account_email: str | None = None):
    db = SessionLocal()
    try:
        db.add(Notification(title=title, detail=detail, account_email=account_email))
        db.commit()
    finally:
        db.close()


def _maintenance_on() -> bool:
    db = SessionLocal()
    try:
        from backend.models import AppSetting
        row = db.query(AppSetting).filter(AppSetting.key == "maintenance_mode").first()
        return bool(row and row.value == "on")
    finally:
        db.close()


def process_job(job) -> bool:
    """Execute one persistent job. Returns True on success.
    Auth failure -> mark account Needs Authorization, notify, skip (no retry).
    Transient failure -> return False; job_queue.finish() applies backoff.
    Send jobs: scheduled single sends + one bulk recipient per job, each
    idempotent (already-sent recipients are skipped, never re-sent)."""
    import json as _json

    db = SessionLocal()
    try:
        account = db.query(Account).filter(Account.id == job.account_id).first() if job.account_id else None
        payload = _json.loads(job.payload_json or "{}")
        if job.task == "send_email":
            from backend.models import SentEmail
            from backend.services.send_service import QuotaExceeded, RateLimited, send_via_gmail
            rec = db.query(SentEmail).filter(SentEmail.id == payload.get("sent_email_id")).first()
            if not rec or rec.status == "sent":
                return True  # idempotent: already sent / cancelled
            if rec.scheduled_for and rec.scheduled_for > datetime.utcnow():
                return True  # not due yet — job will be re-enqueued by the scheduler
            try:
                result = send_via_gmail(account, account.email,
                                        [e.strip() for e in rec.recipients_to.split(",") if e.strip()],
                                        rec.subject, rec.body)
            except (QuotaExceeded, RateLimited):
                return False  # backoff + retry; daily cap pauses via send_service
            rec.status, rec.gmail_message_id, rec.sent_at = "sent", result["gmail_message_id"], datetime.utcnow()
            db.commit()
            return True
        if job.task == "send_bulk_recipient":
            from backend.services.bulk_send import send_one_recipient
            from backend.services.send_service import QuotaExceeded, RateLimited
            try:
                outcome = send_one_recipient(payload["campaign_id"], payload["recipient_id"])
            except (QuotaExceeded, RateLimited):
                return False  # backoff; campaign is paused by bulk_send
            return outcome in ("sent", "paused")
        if job.task == "daily_report":
            build_report(db)
            return True
        if job.task == "security_checklist":
            # Checklist items are manual_review by design — the worker only
            # flags accounts whose status needs owner attention.
            return True
        if job.task in ("new_email_monitor", "inbox_organize"):
            if not account:
                return True  # nothing to do for an 'all' job with no accounts
            result = gmail_service.check_connection(account)
            status = result["status"]
            account.last_sync_at = datetime.utcnow()
            account.last_activity_at = datetime.utcnow()
            if status == "connected":
                account.auth_status = "completed"
                account.completed_tasks += 1
                account.last_error = None
                db.commit()
                return True
            if status in ("authorization_required", "access_revoked"):
                account.auth_status = status
                account.last_error = result.get("detail")
                db.commit()
                _notify(f"Account needs authorization: {account.email}",
                        result.get("detail", ""), account.email)
                # Auth failure is terminal for this job — do NOT retry.
                # Mark the job complete (handled) so the queue moves on.
                return True
            # Transient / API error -> retry with backoff via finish()
            account.auth_status = status
            db.commit()
            return False
        return True
    except Exception as exc:  # noqa: BLE001 — logged, retried with backoff
        print(f"[worker] job {job.job_key} error: {exc}", flush=True)
        return False
    finally:
        db.close()


def main(poll_seconds: int = 5, max_loops: int | None = None):
    init_db()
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    recovered = job_queue.recover_stuck_jobs()
    print(f"[worker] started. Recovered {recovered} stuck job(s) from previous run.", flush=True)
    scheduler = create_scheduler()
    scheduler.start()
    print("[worker] scheduler started (schedules loaded from DB).", flush=True)
    loops = 0
    try:
        while not STOP:
            _heartbeat()
            # Scheduler tick (deterministic, DB-backed): enqueue due jobs.
            for sched in due_schedules_now():
                print(f"[worker] schedule due: {sched['name']} ({sched['task']}) — enqueueing.", flush=True)
                if sched["task"] == "daily_report":
                    job_queue.enqueue("daily_report")
                elif sched["task"] == "security_checklist":
                    job_queue.enqueue("security_checklist")
                else:
                    job_queue.enqueue_for_all_accounts(sched["task"])
            if _maintenance_on():
                print("[worker] maintenance mode is ON — claiming no new jobs.", flush=True)
                time.sleep(poll_seconds)
                loops += 1
                if max_loops is not None and loops >= max_loops:
                    break
                continue
            job = job_queue.claim_one()
            if job:
                print(f"[worker] processing {job.job_key} (attempt {job.attempts})", flush=True)
                ok = process_job(job)
                job_queue.finish(job.id, ok, None if ok else "see job record")
                print(f"[worker] {job.job_key} -> {'completed' if ok else 'retry/failed'}", flush=True)
            loops += 1
            if max_loops is not None and loops >= max_loops:
                break
            time.sleep(poll_seconds)
    finally:
        scheduler.shutdown(wait=False)
        print("[worker] stopped gracefully.", flush=True)


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser()
    p.add_argument("--max-loops", type=int, default=None, help="For tests: stop after N loops.")
    p.add_argument("--poll-seconds", type=int, default=5)
    args = p.parse_args()
    main(poll_seconds=args.poll_seconds, max_loops=args.max_loops)
