"""Daily reports — view, generate, CSV export."""
import json
from fastapi import APIRouter, Depends
from fastapi.responses import PlainTextResponse
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import DailyReport
from ..services.report_service import build_report, report_to_csv
from .auth import get_role, require

router = APIRouter(prefix="/api/reports", tags=["reports"])


@router.get("")
def list_reports(db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("reports", ctx)
    rows = db.query(DailyReport).order_by(DailyReport.report_date.desc()).limit(30).all()
    return [{"report_date": r.report_date, "total_accounts": r.total_accounts,
             "connected": r.connected_count, "failed": r.failed_count,
             "authorization_required": r.auth_required_count, "completed_tasks": r.completed_tasks,
             "queue_completion_rate": r.queue_completion_rate} for r in rows]


@router.post("/generate")
def generate(db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("reports", ctx)
    report = build_report(db)
    return {"report_date": report.report_date, "total_accounts": report.total_accounts,
            "connected": report.connected_count, "failed": report.failed_count,
            "authorization_required": report.auth_required_count,
            "completed_tasks": report.completed_tasks,
            "queue_completion_rate": report.queue_completion_rate,
            "payload": json.loads(report.payload_json or "{}")}


@router.get("/{report_date}/csv", response_class=PlainTextResponse)
def export_csv(report_date: str, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("reports", ctx)
    report = db.query(DailyReport).filter(DailyReport.report_date == report_date).first()
    if not report:
        report = build_report(db, report_date)
    return report_to_csv(report)
