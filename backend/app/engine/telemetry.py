"""Step-level quantitative telemetry collector."""
from __future__ import annotations

from typing import Any, Optional

from app.database import db
from app.models import WorkflowStep


def record_step_telemetry(
    handle: Any,
    workflow_id: str,
    step: WorkflowStep,
    *,
    status: str,
    duration_ms: int,
    retry_count: int = 0,
    result: Any = None,
    error_message: str = "",
    ai_tokens_delta: int = 0,
) -> None:
    """Persist quantitative per-step metrics for performance & reliability analysis."""
    if not handle or not getattr(handle, "run_id", ""):
        return
    wf_id = workflow_id or getattr(handle, "workflow_id", "") or ""
    ai_steps = 0
    ai_tokens = 0
    cache_hit = False
    # Ordinary result dictionaries may contain business fields with these same names.
    if step.type == "ai_agent" and isinstance(result, dict):
        ai_steps = int(result.get("steps_used", 0) or 0)
        ai_tokens = int(result.get("tokens_used", 0) or 0)
        cache_hit = bool(result.get("cache_hit", False))
    elif step.type in ("ai_ask", "ai_vision") and ai_tokens_delta > 0:
        ai_steps = 1
        ai_tokens = int(ai_tokens_delta)
    try:
        db.record_step_metric(
            run_id=handle.run_id,
            workflow_id=wf_id,
            step_id=step.id,
            step_name=step.name or step.type,
            step_type=step.type,
            status=status,
            duration_ms=max(0, int(duration_ms)),
            retry_count=max(0, int(retry_count)),
            ai_tokens=ai_tokens,
            ai_steps=ai_steps,
            cache_hit=cache_hit,
            error_message=error_message[:400] if error_message else "",
        )
    except Exception:
        # Metrics recording must never abort workflow execution.
        pass
