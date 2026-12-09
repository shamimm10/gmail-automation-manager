"""Schedules — editable from the dashboard, persisted in the DB."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import ScheduledJob
from .auth import get_role, require

router = APIRouter(prefix="/api/schedules", tags=["schedules"])

TASKS = ("new_email_monitor", "inbox_organize", "security_checklist", "daily_report")


class ScheduleIn(BaseModel):
    name: str
    task: str
    interval_minutes: int | None = None
    time_of_day: str | None = None
    enabled: bool = True


@router.get("")
def list_schedules(db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("queue", ctx)
    rows = db.query(ScheduledJob).order_by(ScheduledJob.id).all()
    return [{"id": r.id, "name": r.name, "task": r.task, "interval_minutes": r.interval_minutes,
             "time_of_day": r.time_of_day, "enabled": r.enabled,
             "last_run_at": str(r.last_run_at) if r.last_run_at else None,
             "next_run_at": str(r.next_run_at) if r.next_run_at else None} for r in rows]


@router.post("", status_code=201)
def create_schedule(payload: ScheduleIn, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("queue", ctx)
    if payload.task not in TASKS:
        raise HTTPException(400, f"task must be one of {TASKS}")
    if payload.interval_minutes is None and payload.time_of_day is None:
        raise HTTPException(400, "Set interval_minutes (recurring) or time_of_day (daily, e.g. '22:00').")
    row = ScheduledJob(name=payload.name, task=payload.task, interval_minutes=payload.interval_minutes,
                       time_of_day=payload.time_of_day, enabled=payload.enabled)
    db.add(row)
    db.commit()
    return {"id": row.id, "name": row.name, "task": row.task}


@router.post("/{schedule_id}/toggle")
def toggle_schedule(schedule_id: int, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("queue", ctx)
    row = db.query(ScheduledJob).filter(ScheduledJob.id == schedule_id).first()
    if not row:
        raise HTTPException(404, "Schedule not found")
    row.enabled = not row.enabled
    db.commit()
    return {"id": row.id, "enabled": row.enabled}


@router.delete("/{schedule_id}")
def delete_schedule(schedule_id: int, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("queue", ctx)
    row = db.query(ScheduledJob).filter(ScheduledJob.id == schedule_id).first()
    if not row:
        raise HTTPException(404, "Schedule not found")
    db.delete(row)
    db.commit()
    return {"deleted": schedule_id}
