"""Static workflow rehearsal. Never render templates, load rows or invoke a handler."""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from typing import Any

from app.core.execution_policy import requires_desktop
from app.models import WorkflowCreate, WorkflowStep


_MAX_STEPS = 500
_MAX_LOOPS = 20
_EFFECT_LABELS = {
    "desktop": "占用桌面",
    "browser": "操作浏览器",
    "network": "请求外部服务",
    "table_read": "读取表行",
    "table_consume": "领取表行",
    "table_write": "写入表行",
    "human": "请求人工协助",
    "ai": "调用模型",
    "files": "访问文件",
    "script": "运行脚本",
    "subworkflow": "调用子流程",
    "unknown": "未知操作",
}


def _walk(steps: list[WorkflowStep]) -> Iterator[WorkflowStep]:
    for step in steps:
        yield step
        if step.enabled:
            yield from _walk(step.children)
            yield from _walk(step.else_children)


def _loop_boundary(step: WorkflowStep, cap: int) -> dict[str, Any]:
    # Match the distinct defaults in _execute_generic_loop and list_loop. A
    # templated limit cannot be resolved without live execution context.
    p = step.params
    if step.type == "loop_list":
        mode = "loop_list"
        raw = p.get("max_items")
        if raw in (None, ""):
            raw = 30
    else:
        mode = str(p.get("loop_mode") or "times").strip().lower()
        if mode not in ("times", "data_pool", "for_each", "text_lines", "while"):
            mode = "unknown"
        raw = p.get("times", 3) if mode == "times" else p.get("max_items", p.get("max_iterations", 50))
    try:
        limit = int(raw or 0)
        if mode == "unknown":
            limit = None
        elif mode == "times":
            limit = max(0, min(500, limit))
        else:
            limit = min(500, limit) if limit > 0 else 500
    except (TypeError, ValueError, OverflowError):
        limit = None
    return {
        "step_id": step.id[:64],
        "mode": mode,
        "runtime_limit": limit,
        **({"reliable_consume": True} if mode == "data_pool" and p.get("reliable_consume") is True else {}),
        "preview_limit": min(cap, limit) if limit is not None else None,
    }


def _effects(step: WorkflowStep, workflow: WorkflowCreate) -> set[str]:
    t, p = step.type, step.params
    effects: set[str] = set()
    if requires_desktop(step, workflow.settings):
        effects.add("desktop")
    if t.startswith("web_") or (t == "loop_list" and (p.get("source_mode") or "web_cards") == "web_cards"):
        effects.add("browser")
    if t in ("python_script", "web_eval_js", "app_launch") or (t == "set_var" and p.get("is_expression")):
        effects.add("script")
    if t in ("file_search", "file_ops"):
        effects.add("files")
    if t == "http_request":
        effects.add("network")
    if t == "call_workflow":
        effects.add("subworkflow")
    if t == "human_approval":
        effects.add("human")
    if t == "pool_find":
        effects.add("table_read")
    if t in ("pool_push", "pool_update"):
        effects.add("table_write")
    if t == "pool_pop" or (t == "loop" and str(p.get("loop_mode")).strip().lower() == "data_pool"):
        effects.add("table_consume")
    if t in ("ai_agent", "ai_ask", "ai_vision"):
        effects.add("ai")
    if t == "ai_agent":
        if p.get("scope") != "desktop":
            effects.add("browser")
        if p.get("allow_human_fallback", True):
            effects.add("human")
        if p.get("allow_pool_access", True):
            effects.update(("table_read", "table_write"))
    if t == "condition_if" or (t == "loop" and p.get("loop_mode") == "while"):
        if p.get("cond_type") == "web_element":
            effects.add("browser")
        elif p.get("cond_type") in ("screen_image", "screen_text"):
            effects.add("desktop")
        elif p.get("cond_type") != "var_check" and p.get("expression"):
            effects.add("script")
    if not effects and t not in (
        "set_var", "wait", "condition_if", "switch_case", "try_catch", "wait_any",
        "random_choice", "step_group", "loop", "loop_control", "log_message",
    ):
        effects.add("unknown")
    return effects


def preview_workflow(workflow: WorkflowCreate, max_items: int = 1) -> dict[str, Any]:
    """Count enabled nodes once across both branches. Never expand loops or subflows."""
    cap = max(1, min(3, int(max_items or 1)))
    effects: Counter[str] = Counter()
    loops = []
    step_count = skipped_count = loop_count = 0
    desktop_agent = False
    truncated = False
    if not workflow.steps and workflow.script_code.strip():
        effects["script"] += 1
    for index, step in enumerate(_walk(workflow.steps)):
        if index >= _MAX_STEPS:
            truncated = True
            break
        if not step.enabled:
            skipped_count += 1
            continue
        step_count += 1
        if step.type == "ai_agent" and step.params.get("scope") != "web":
            desktop_agent = True
        effects.update(_effects(step, workflow))
        if step.type in ("loop", "loop_list"):
            loop_count += 1
            if len(loops) < _MAX_LOOPS:
                loops.append(_loop_boundary(step, cap))
            else:
                truncated = True

    summary = f"仅静态预演，未运行流程。已检查 {step_count} 个启用步骤，含条件分支，不展开循环。"
    if effects:
        summary += "实际执行可能涉及" + "、".join(
            f"{label}（{effects[key]}）" for key, label in _EFFECT_LABELS.items() if effects[key]
        ) + "。"
    if desktop_agent:
        summary += "桌面代理可能向配置的模型发送屏幕截图，并执行点击、键盘输入和快捷键。请先隐藏敏感内容。"
    if loops:
        limits = [str(item["runtime_limit"]) if item["runtime_limit"] is not None else "未知" for item in loops]
        summary += f"预览上限为每个循环 {cap} 项，实际配置的循环上限依次为{'、'.join(limits)}。"
    if any(item.get("reliable_consume") for item in loops):
        summary += "已开启可靠消费的表格循环会逐行确认，未确认的记录需在数据池核对。"
    if effects["script"] or effects["subworkflow"] or effects["unknown"]:
        summary += "脚本、子流程及未知操作的内部影响需另行核对。"
    if truncated:
        summary += "报告已截断，未列出的内容需另行核对。"
    return {
        "ok": True,
        "mode": "static_preview",
        "executed": False,
        "run_id": None,
        "workflow_id": getattr(workflow, "id", ""),
        "clamped_max_items": cap,
        "step_count": step_count,
        "skipped_count": skipped_count,
        "effects": dict(effects),
        "loop_count": loop_count,
        "loops": loops,
        "truncated": truncated,
        "summary": summary,
    }
