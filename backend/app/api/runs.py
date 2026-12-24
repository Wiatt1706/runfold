from __future__ import annotations
import json
import time
from typing import Literal, Optional
from fastapi import APIRouter, HTTPException, Response

from app.config import APP_VERSION
from app.core.approval_engine import approval_manager
from app.core.runner import runner
from app.core.scheduler import schedule_manager
from app.database import db

router = APIRouter(prefix="/api/runs", tags=["runs"])


@router.get("")
def list_runs(limit: int = 60, workflow_id: Optional[str] = None, offset: int = 0,
              status: str = "", day: str = "", query: str = "", summary: bool = False):
    return db.list_runs(limit=limit, workflow_id=workflow_id, offset=offset, status=status,
                        day=day, query=query, summary=summary)


@router.get("/active")
def get_active_runs():
    return runner.active_runs_info()


@router.get("/queue")
def get_execution_queue():
    return runner.queue_snapshot()


@router.get("/stats")
def get_stats():
    return {
        **db.get_stats(),
        "active_runs": runner.active_runs_info(),
        "queue": runner.queue_snapshot(),
    }


@router.get("/mobile")
def mobile_snapshot(response: Response, view: Literal["approvals", "workers", "pools", "monitor", "schedules"] = "approvals",
                    pool_id: str = "", pool_page: int = 1, summary: bool = False):
    """One bounded read per sync. Only return data needed by the current view."""
    response.headers["Cache-Control"] = "private, no-store"
    stats = db.get_stats()
    fields = ("run_id", "workflow_id", "workflow_name", "lane", "paused", "paused_reason",
              "current_step_name", "current_step_id", "assistance", "step_index", "step_total",
              "waiting", "elapsed_sec", "version_id", "version_number")
    active_runs = runner.active_runs_info()
    stats["active_runs"] = [{k: run[k] for k in fields if k in run} for run in active_runs]
    result = {"stats": stats}
    if view == "approvals" and summary:
        # Other computers only need the inbox index, never screenshots or prior answers.
        result["approvals"] = [
            {k: item.get(k) for k in ("id", "title", "workflow_name", "status", "created_at")}
            for item in db.list_approvals(status="pending", limit=60)
        ]
    elif view == "approvals":
        local_tickets = {task["id"] for run in active_runs
                         if (task := run.get("phone_task")) and task.get("local")}
        # History only displays the title, time and response. Avoid returning
        # previous screenshots, image metadata or input values from other steps.
        history = 0
        approvals = []
        for item in db.list_approvals(limit=60):
            if item["status"] == "pending":
                if item["id"] in local_tickets:
                    item["image_meta"]["local"] = True
                approvals.append(item)
            elif history < 15:
                history += 1
                approvals.append({k: item.get(k) for k in ("id","title","status","resolved_at","response_text")})
        result["approvals"] = approvals
    elif view == "monitor":
        result["recent_runs"] = db.mobile_recent_runs()
    elif view == "schedules":
        fields = {"id", "name", "workflow_id", "workflow_name", "trigger_type", "cron_expr",
                  "interval_seconds", "run_at", "enabled", "last_run_at", "version_id", "version_number"}
        result["schedules"] = [
            {**schedule.model_dump(include=fields), "next_run_at": schedule_manager.get_next_run_time(schedule.id)}
            for schedule in db.list_schedules()
        ]
    elif view == "workers":
        result["workflows"] = db.mobile_workflows()
    elif view == "pools":
        if pool_id:
            result["pool"] = db.get_pool(pool_id, mobile_page=pool_page)
        else:
            result["pools"] = db.list_pools()
    return result


@router.post("/stop-all")
def stop_all_runs():
    from app.core.recorder import recorder
    from app.core.overlay_tools import toolbox_manager
    count = runner.stop_all()
    rec_stopped = False
    if recorder.is_recording:
        recorder.stop()
        toolbox_manager.close_recorder_pill()
        rec_stopped = True
    return {"stopped": count, "recorder_stopped": rec_stopped}


@router.get("/{run_id}")
def get_run_detail(run_id: str):
    r = db.get_run(run_id)
    if not r:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    return r


@router.get("/{run_id}/metrics")
def get_run_metrics(run_id: str):
    if not db.get_run_status(run_id):
        raise HTTPException(status_code=404, detail="运行记录不存在")
    return {"run_id": run_id, "steps": db.get_run_step_metrics(run_id)}


@router.get("/{run_id}/export")
def export_run(run_id: str, format: Literal["json", "text"] = "json"):
    run = db.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    metrics = db.get_run_step_metrics(run_id)
    exported_at = time.strftime("%Y-%m-%d %H:%M:%S")
    if format == "text":
        lines = [
            f"Workflow: {run.get('workflow_name', '')}",
            f"Run ID: {run.get('id', '')}",
            f"Status: {run.get('status', '')}",
            f"Trigger: {run.get('trigger_type', '')}",
            f"Version: {run.get('version_number') or '-'}",
            f"Started: {run.get('started_at', '')}",
            f"Finished: {run.get('finished_at') or '-'}",
            f"Duration: {run.get('duration_ms', 0)} ms",
            f"Steps: {run.get('completed_steps', 0)}/{run.get('total_steps', 0)}",
        ]
        if run.get("error_message"):
            lines.append(f"Error: {run['error_message']}")
        lines.extend(["", "== Step metrics =="])
        for step in metrics:
            lines.append(
                f"- {step.get('step_name') or step.get('step_id')} [{step.get('status')}] "
                f"{step.get('duration_ms', 0)}ms tokens={step.get('ai_tokens', 0)} "
                f"retries={step.get('retry_count', 0)} {step.get('error_message') or ''}".rstrip()
            )
        lines.extend(["", "== Logs =="])
        for log in run.get("logs") or []:
            parts = [f"[{log.get('timestamp', '')}]", str(log.get("level", "")).upper()]
            if log.get("step_name") or log.get("step_id"):
                parts.append(f"[{log.get('step_name') or log.get('step_id')}]")
            parts.append(str(log.get("message", "")))
            lines.append(" ".join(parts))
        filename = f"runfold-run-{run_id}.txt"
        return Response(
            content="\n".join(lines) + "\n",
            media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    bundle = {
        "schema": "runfold.run",
        "schema_version": 1,
        "exported_at": exported_at,
        "app_version": APP_VERSION,
        "run": run,
        "step_metrics": metrics,
    }
    filename = f"runfold-run-{run_id}.json"
    return Response(
        content=json.dumps(bundle, ensure_ascii=False, indent=2, default=str),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{run_id}/status")
def run_status(run_id: str, response: Response):
    """Provide live progress without serializing variables, logs or other runs."""
    response.headers["Cache-Control"] = "private, no-store"
    status = db.get_run_status(run_id)
    if not status:
        raise HTTPException(404, "运行记录不存在")
    if status["status"] == "running":
        live = runner.run_progress(run_id)
        if live:
            for key in ("current_step_id", "current_step_name", "paused", "paused_reason", "step_index", "step_total",
                        "desktop_control"):
                status[key] = live.get(key)
            if live.get("paused_reason") == "approval":
                status["paused"] = True
                status["approval_id"] = approval_manager.pending_id(run_id)
            if live.get("paused_reason") in ("error", "human_intervention"):
                status["error_message"] = str(live.get("last_error") or "")[:500]
    return status


@router.delete("/{run_id}")
def delete_run(run_id: str):
    try:
        deleted = db.delete_run(run_id)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    return {"ok": True}


@router.post("/{run_id}/rerun")
def rerun_run(run_id: str):
    old = db.get_run(run_id, include_logs=False)
    if not old:
        raise HTTPException(404, "运行记录不存在")
    if old.get("status") in ("queued", "running"):
        raise HTTPException(409, "运行尚未结束，请先停止或等待完成后再重新运行")
    version_id = str(old.get("version_id") or "")
    bundle = None
    if version_id:
        try:
            bundle = db.get_workflow_bundle(old["workflow_id"], version_id)
        except ValueError as exc:
            raise HTTPException(409, "该运行绑定的发布版本已不存在，无法重新运行") from exc
        workflow = bundle.get(old["workflow_id"])
    else:
        workflow = db.get_workflow(old["workflow_id"])
    if not workflow:
        raise HTTPException(404, "关联工作流不存在，无法重新运行")
    variables = old.get("variables") if isinstance(old.get("variables"), dict) else {}
    try:
        new_run_id = runner.start_workflow_async(
            workflow, override_vars=variables, trigger_type="rerun",
            version_id=version_id, frozen_workflows=bundle,
        )
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if not new_run_id:
        raise HTTPException(409, "无法创建新的运行，流程可能正在运行且配置为跳过冲突")
    return {"ok": True, "run_id": new_run_id}


@router.post("/{run_id}/stop")
def stop_run(run_id: str):
    return {"ok": runner.stop_run(run_id)}


@router.post("/{run_id}/pause")
def pause_run(run_id: str):
    return {"ok": runner.pause_run(run_id)}


@router.post("/{run_id}/resume")
def resume_run(run_id: str):
    return {"ok": runner.resume_run(run_id)}


@router.post("/{run_id}/step-over")
def step_over_run(run_id: str):
    return {"ok": runner.step_over_run(run_id)}


@router.post("/{run_id}/retry-step")
def retry_step_run(run_id: str):
    return {"ok": runner.retry_step_run(run_id)}


@router.post("/{run_id}/skip-step")
def skip_step_run(run_id: str):
    return {"ok": runner.skip_step_run(run_id)}


@router.post("/{run_id}/takeover-record")
def takeover_record_run(run_id: str):
    return {"ok": runner.takeover_record_run(run_id)}


@router.post("/{run_id}/restore-studio")
def restore_studio_for_run(run_id: str):
    return {"ok": runner.restore_studio_for_run(run_id)}


@router.post("/{run_id}/cancel-queue")
def cancel_queued_run(run_id: str):
    return {"ok": runner.cancel_queued(run_id)}


@router.post("/{run_id}/boost-priority")
def boost_queued_run(run_id: str):
    return {"ok": runner.boost_queued(run_id)}
