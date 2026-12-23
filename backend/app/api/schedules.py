from __future__ import annotations
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from app.core.scheduler import preview_cron_times, schedule_manager, validate_schedule
from app.database import db
from app.models import Schedule, ScheduleCreate, ScheduleUpdate

router = APIRouter(prefix="/api/schedules", tags=["schedules"])


class CronPreviewReq(BaseModel):
    cron_expr: str
    count: int = 5
    timezone: str = ""


def check_schedule(data: ScheduleCreate):
    try:
        validate_schedule(data)
    except (ValueError, TypeError, OverflowError) as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("", response_model=list[Schedule])
def list_schedules():
    items = db.list_schedules()
    for s in items:
        s.next_run_at = schedule_manager.get_next_run_time(s.id)
    return items


@router.get("/{schedule_id}/occurrences")
def list_schedule_occurrences(schedule_id: str, limit: Annotated[int, Query(ge=1, le=100)] = 20):
    if not db.get_schedule(schedule_id):
        raise HTTPException(status_code=404, detail="定时任务不存在")
    return db.list_schedule_occurrences(schedule_id, limit)


@router.post("", response_model=Schedule)
def create_schedule(data: ScheduleCreate):
    if not db.workflow_exists(data.workflow_id):
        raise HTTPException(status_code=404, detail="关联的工作流不存在")
    check_schedule(data)
    try:
        sch = db.create_schedule(data)
    except ValueError as exc:
        raise HTTPException(422, "无法绑定该工作流版本，请刷新后重新选择") from exc
    schedule_manager.sync_schedule(sch)
    sch.next_run_at = schedule_manager.get_next_run_time(sch.id)
    return sch


@router.put("/{schedule_id}", response_model=Schedule)
def update_schedule(schedule_id: str, data: ScheduleUpdate):
    existing = db.get_schedule(schedule_id)
    if not existing:
        raise HTTPException(404, "Schedule not found")
    changes = data.model_dump(exclude_unset=True)
    if changes != {"enabled": False}:
        try:
            check_schedule(ScheduleCreate.model_validate({**existing.model_dump(), **changes}))
        except ValueError as exc:
            raise HTTPException(422, "Invalid schedule") from exc
    try:
        sch = db.update_schedule(schedule_id, data)
    except ValueError as exc:
        raise HTTPException(422, "无法绑定该工作流版本，请刷新后重新选择") from exc
    if not sch:
        raise HTTPException(status_code=404, detail="定时任务不存在")
    schedule_manager.sync_schedule(sch)
    sch.next_run_at = schedule_manager.get_next_run_time(sch.id)
    return sch


@router.delete("/{schedule_id}")
def delete_schedule(schedule_id: str):
    if not db.delete_schedule(schedule_id):
        raise HTTPException(status_code=404, detail="定时任务不存在")
    schedule_manager.sync_schedule(None, schedule_id)
    return {"ok": True}


@router.post("/cron-preview")
def cron_preview(req: CronPreviewReq):
    try:
        times = preview_cron_times(req.cron_expr, count=min(10, max(1, req.count)), tz_name=req.timezone)
        return {"valid": True, "next_times": times}
    except Exception as e:
        return {"valid": False, "error": str(e), "next_times": []}
