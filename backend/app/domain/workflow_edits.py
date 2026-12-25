"""Pure workflow edit models and deterministic patch application (zero core/AI dependencies)."""
from __future__ import annotations

from typing import Callable, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models import Workflow, WorkflowStep


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    step_id: str
    action: Literal["smart_wait", "wait_ms", "bind_text"]
    milliseconds: int | None = Field(default=None, ge=120, le=60_000)


class Edits(BaseModel):
    model_config = ConfigDict(extra="forbid")
    edits: list[Edit] = Field(min_length=1, max_length=40)


class CustomScriptError(ValueError):
    pass


def eligible_edits(workflow: Workflow):
    """Yield `(step, allowed_actions, var_key)` for editable steps without leaking secret values."""
    variables: dict[str, str | None] = {}
    for key, value in workflow.variables.items():
        if isinstance(value, str) and value and key.isidentifier() and key not in ("secret", "secrets", "env"):
            variables[value] = None if value in variables else key
    stack = list(reversed(workflow.steps))
    while stack:
        step = stack.pop()
        if not step.enabled:
            continue
        stack.extend(reversed(step.else_children))
        stack.extend(reversed(step.children))
        params = step.params
        if step.type == "wait":
            ms = params.get("ms")
            if type(ms) is not int or not 120 <= ms <= 60_000 or params.get("smart_wait"):
                continue
            if any(params.get(k) not in (None, "") for k in ("min_ms", "max_ms", "ready_text", "ready_window_title")):
                continue
            if ms >= 1500 and "smart_wait" not in params and workflow.settings.smart_pacing:
                continue
            actions = ["wait_ms"]
            if ms >= 1500:
                actions.append("smart_wait")
            yield step, actions, None
        elif step.type in ("text_input", "web_input"):
            text = params.get("text")
            if isinstance(text, str) and "{{" not in text and variables.get(text):
                yield step, ["bind_text"], variables[text]


def check_custom_script(workflow: Workflow, render_code: Callable[[list[WorkflowStep]], str] | None) -> None:
    if render_code is None:
        return
    if workflow.steps and workflow.script_code.strip() and (
        workflow.script_code.replace("\r\n", "\n").strip() != render_code(workflow.steps).strip()
    ):
        raise CustomScriptError("流程包含自定义脚本，无法安全地自动同步。请先在代码视图核对并手动修改。")


def apply_edits(
    workflow: Workflow,
    edits: Edits,
    *,
    render_code: Callable[[list[WorkflowStep]], str] | None = None,
) -> Workflow:
    check_custom_script(workflow, render_code)
    updated = workflow.model_copy(deep=True)
    by_id = {s.id: (s, allowed, key) for s, allowed, key in eligible_edits(updated)}
    for edit in edits.edits:
        target = by_id.pop(edit.step_id, None)
        if not target or edit.action not in target[1]:
            raise ValueError("候选修改包含未授权、重复或已经变化的步骤")
        step, _, key = target
        if edit.action == "wait_ms":
            if edit.milliseconds is None or edit.milliseconds == step.params["ms"]:
                raise ValueError("请提供变更后的等待时间")
            step.params["ms"] = edit.milliseconds
        elif edit.milliseconds is not None:
            raise ValueError("只有 wait_ms 支持毫秒参数")
        elif edit.action == "smart_wait":
            step.params["smart_wait"] = True
        elif edit.action == "bind_text":
            step.params["text"] = "{{" + key + "}}"
    if render_code is not None:
        updated.script_code = render_code(updated.steps)
    return updated
