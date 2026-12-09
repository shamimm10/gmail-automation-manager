"""Daily reports — stats from real DB rows, never invented numbers."""
from __future__ import annotations

import csv
import io
import json
from datetime import date

from ..database import SessionLocal
from ..models import Account, DailyReport, QueueRun, SentEmail


def build_report(db, report_date: str | None = None) -> DailyReport:
    report_date = report_date or date.today().isoformat()
    accounts = db.query(Account).all()
    total = len(accounts)
    connected = sum(1 for a in accounts if a.auth_status in ("connected", "completed"))
    failed = sum(1 for a in accounts if a.auth_status in ("failed", "access_revoked", "api_error", "temporarily_unavailable", "permission_denied", "invalid_config"))
    auth_required = sum(1 for a in accounts if a.auth_status == "authorization_required")
    completed = sum(1 for a in accounts if a.auth_status == "completed")
    latest = db.query(QueueRun).order_by(QueueRun.id.desc()).first()
    rate = 0.0
    if latest and latest.total_accounts:
        done = latest.completed_count + latest.failed_count + latest.auth_required_count
        rate = round(done / latest.total_accounts, 3)
    sent_today = db.query(SentEmail).filter(SentEmail.status == "sent").count()
    payload = {
        "total_accounts": total, "connected": connected, "failed": failed,
        "authorization_required": auth_required, "completed_tasks": completed,
        "sent_emails": sent_today,
        "new_emails_detected": 0, "emails_archived": 0, "labels_applied": 0,
        "queue_completion_rate": rate,
        "note": "new_emails_detected / emails_archived / labels_applied are 0 until "
                "authorized Gmail work runs in Phase 4 — they are not estimated.",
    }
    report = db.query(DailyReport).filter(DailyReport.report_date == report_date).first()
    if report:
        for k, v in payload.items():
            if hasattr(report, k if k != "connected" else "connected_count"):
                pass
        report.total_accounts = total
        report.connected_count = connected
        report.failed_count = failed
        report.auth_required_count = auth_required
        report.completed_tasks = completed
        report.queue_completion_rate = rate
        report.payload_json = json.dumps(payload)
    else:
        report = DailyReport(
            report_date=report_date, total_accounts=total, connected_count=connected,
            failed_count=failed, auth_required_count=auth_required,
            completed_tasks=completed, queue_completion_rate=rate,
            payload_json=json.dumps(payload),
        )
        db.add(report)
    db.commit()
    return report


def report_to_csv(report: DailyReport) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["metric", "value"])
    for k, v in [
        ("report_date", report.report_date), ("total_accounts", report.total_accounts),
        ("connected", report.connected_count), ("failed", report.failed_count),
        ("authorization_required", report.auth_required_count),
        ("completed_tasks", report.completed_tasks),
        ("queue_completion_rate", report.queue_completion_rate),
    ]:
        w.writerow([k, v])
    return buf.getvalue()
