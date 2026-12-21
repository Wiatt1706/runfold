"""Bounded, ID-based edits. No model tool in this path can run or save a workflow."""
from __future__ import annotations

import json
from itertools import islice
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.ai_bridge import AIBridge, MissingModelConfig, empty_usage_summary, safe_usage_summary
from app.core.code_sync import steps_to_python
from app.models import Workflow


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    step_id: str
    action: Literal["smart_wait", "wait_ms", "bind_text"]
    milliseconds: int | None = Field(default=None, ge=120, le=60_000)


class Edits(BaseModel):
    model_config = ConfigDict(extra="forbid")
    edits: list[Edit] = Field(min_length=1, max_length=40)


_TOOL = {
    "type": "function",
    "function": {
        "name": "suggest_edits",
        "description": "给出一次完整的候选修改。仅 wait_ms 需要 milliseconds。相同步骤只允许修改一次。",
        "parameters": {
            "type": "object",
            "properties": {"edits": {"type": "array", "minItems": 1, "maxItems": 40,
                                      "items": Edit.model_json_schema()}},
            "required": ["edits"], "additionalProperties": False,
        },
    },
}


def _eligible(workflow: Workflow):
    # Match declared defaults locally. Do not send input text, credentials or variable values to the model.
    variables: dict[str, str | None] = {}
    for key, value in workflow.variables.items():
        if isinstance(value, str) and value and key.isidentifier() and key not in ("secret", "secrets", "env"):
            # Ambiguous defaults cannot establish the user's intent.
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
                continue  # The runner already treats this legacy wait as smart.
            actions = ["wait_ms"]
            if ms >= 1500:
                actions.append("smart_wait")
            yield step, actions, None
        elif step.type in ("text_input", "web_input"):
            text = params.get("text")
            if isinstance(text, str) and "{{" not in text and variables.get(text):
                yield step, ["bind_text"], variables[text]


class CustomScriptError(ValueError):
    pass


def _check_script(workflow: Workflow):
    # Both editor modes can contain custom source. Never regenerate over it silently.
    if workflow.steps and workflow.script_code.strip() and (
        workflow.script_code.replace("\r\n", "\n").strip() != steps_to_python(workflow.steps).strip()
    ):
        raise CustomScriptError("流程包含自定义脚本，无法安全地自动同步。请先在代码视图核对并手动修改。")


def apply_edits(workflow: Workflow, edits: Edits) -> Workflow:
    _check_script(workflow)
    updated = workflow.model_copy(deep=True)
    by_id = {s.id: (s, allowed, key) for s, allowed, key in _eligible(updated)}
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
    updated.script_code = steps_to_python(updated.steps)
    return updated


def suggest_with_usage(workflow: Workflow, kind: str, report: dict | None) -> tuple[str, Edits | None, dict]:
    _check_script(workflow)
    metrics = {row["step_id"]: row for row in (report or {}).get("metrics", {}).get("steps", [])}
    candidates = []
    local = []
    for step, allowed, _key in islice(_eligible(workflow), 81):
        sample = metrics.get(step.id, {})
        candidate = {"step_id": step.id, "type": step.type, "allowed": allowed,
                     "metrics": {k: sample[k] for k in ("executions", "p95_ms", "success_rate") if k in sample}}
        if step.type == "wait":
            candidate["ms"] = step.params["ms"]
        candidates.append(candidate)
        if "smart_wait" in allowed or "bind_text" in allowed:
            local.append(Edit(step_id=step.id, action="smart_wait" if "smart_wait" in allowed else "bind_text"))
    if not candidates:
        return "没有找到可调整的固定等待，或与流程变量值相同的输入文本。草稿未改变。", None, empty_usage_summary()
    # Only a bounded list of eligible IDs is sent. Omitted steps remain byte-for-byte model fields.
    scope = candidates[:80]
    visible = {item["step_id"] for item in scope}
    accepted = None

    def execute(name: str, arguments: dict):
        nonlocal accepted
        if name != "suggest_edits" or accepted is not None:
            return {"ok": False, "error": "只能调用一次 suggest_edits"}
        try:
            proposal = Edits.model_validate(arguments)
            if any(edit.step_id not in visible for edit in proposal.edits):
                raise ValueError
            apply_edits(workflow, proposal)
        except (ValidationError, ValueError, TypeError):
            return {"ok": False, "error": "请检查 ID、允许的操作、等待时长及重复项"}
        accepted = proposal
        return {"ok": True, "count": len(proposal.edits)}

    goal = "清洗录制步骤，优先提取可复用输入" if kind == "abstract" else "根据历史耗时和成功率优化等待。草稿运行可能包含较早的修改，原始耗时不能直接作为新等待时长。"
    bridge = None
    try:
        bridge = AIBridge()
        result = bridge.run_tool_loop(
            [{"role": "system", "content": (
                "你是流程评审员。只允许对提供的步骤 ID 使用 allowed 中的操作。smart_wait 将固定等待改为智能等待，"
                "bind_text 使用与原文本相同的现有流程变量，wait_ms 调整等待时长（120 到 60000 毫秒）。"
                "没有足够依据时保留原步骤。用 suggest_edits 提交一次建议，然后简短说明理由。没有实际执行或写入。"
            )}, {"role": "user", "content": goal + "\n" + json.dumps(scope, ensure_ascii=False)}],
            [_TOOL], execute, max_rounds=4, max_tokens=1600, timeout_sec=90,
        )
    except MissingModelConfig:
        if not local:
            return "尚未配置模型，未发现可用的本地参数替换或智能等待建议。", None, empty_usage_summary()
        limited = [item for item in local if item.step_id in visible][:40]
        if not limited:
            return "前 80 个候选步骤中没有本地建议，草稿未改变。", None, empty_usage_summary()
        message = "当前未配置模型。已用本地规则生成建议，请核对变量绑定和等待条件。"
        if len(candidates) > len(scope):
            message += " 本次只检查前 80 个候选步骤。"
        return message, Edits(edits=limited), empty_usage_summary()

    usage = safe_usage_summary(bridge, result)
    if not accepted:
        return "没有收到通过校验的修改建议，草稿未改变。", None, usage
    reply = str(result.get("content") or "").strip()[:1000] or "已生成候选修改，请检查后再应用。"
    if len(candidates) > len(scope):
        reply += f" 本次只检查前 {len(scope)} 个候选步骤，其余步骤保持不变。"
    return reply, accepted, usage


def suggest(workflow: Workflow, kind: str, report: dict | None) -> tuple[str, Edits | None]:
    reply, accepted, _ = suggest_with_usage(workflow, kind, report)
    return reply, accepted
