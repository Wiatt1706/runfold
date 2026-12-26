"""Desktop admission policy shared by preview, diagnostics and the live queue."""
from __future__ import annotations

from app.models import WorkflowCreate, WorkflowSettings, WorkflowStep


_DESKTOP_ACTIONS = frozenset({
    "mouse_click", "mouse_move", "mouse_drag", "mouse_scroll", "key_press", "hotkey",
    "text_input", "clipboard_set", "clipboard_get", "app_launch", "window_activate",
    "window_wait", "window_control", "uia_click", "uia_set_text", "uia_get_text", "image_click",
    "image_wait", "ocr_click", "ocr_read", "screenshot", "ai_vision",
    # A child can be edited after admission. Reserve before resolving it.
    "call_workflow", "python_script",
})


def requires_desktop(step: WorkflowStep, settings: WorkflowSettings) -> bool:
    """Check one enabled node. A background preference cannot waive device ownership."""
    kind, p = step.type, step.params
    if kind in ("uia_click", "uia_set_text") and p.get("silent") is True and p.get("fallback_foreground") is False:
        return bool(p.get("completion_check"))
    if kind in _DESKTOP_ACTIONS or p.get("completion_check"):
        return True
    if kind == "file_search":
        return bool(p.get("open_result"))
    if kind == "wait":
        return bool(p.get("smart_wait") and p.get("ready_text"))
    if kind == "human_approval":
        return bool(
            p.get("allow_takeover", True) is not False or p.get("approval_type") == "remote_takeover"
            or p.get("auto_type_desktop") or p.get("auto_click_point")
            or (p.get("capture_mode") or "full_screen") in ("full_screen", "region", "window")
        )
    if kind == "set_var" and p.get("is_expression"):
        return True  # Expressions have access to the complete Python context.
    if kind == "condition_if" or (kind == "loop" and str(p.get("loop_mode")).strip().lower() == "while"):
        cond = str(p.get("cond_type") or "expr").strip().lower()
        if cond == "web_element":
            return settings.browser_mode != "persistent" or not settings.headless
        if cond != "var_check":
            return cond in ("screen_image", "screen_text") or bool(p.get("expression"))
    if kind == "ai_agent":
        if p.get("scope") != "web" or p.get("allow_human_fallback", True) is not False:
            return True
    if kind == "loop_list" and p.get("source_mode", "web_cards") != "web_cards":
        return True
    if kind == "web_connect":
        # CDP attaches to an existing interactive browser even if headless is set.
        return p.get("mode", settings.browser_mode) != "persistent" or p.get("headless", settings.headless) is not True
    if kind.startswith("web_") or kind in ("loop_list", "ai_agent"):
        return settings.browser_mode != "persistent" or not settings.headless
    return False


def classify_workflow_concurrency(workflow: WorkflowCreate, *, resolved_steps: list[WorkflowStep] | None = None) -> str:
    settings = workflow.settings
    if settings.interruption_rules or settings.assist_on_error or settings.concurrency_mode == "exclusive_desktop":
        return "exclusive_desktop"
    steps = workflow.steps if resolved_steps is None else resolved_steps
    if not steps and workflow.script_code.strip():
        if resolved_steps is None:
            from app.core.code_sync import python_to_steps
            ok, parsed, _, _ = python_to_steps(workflow.script_code, [])
            steps = parsed if ok else []
        if not steps:
            return "exclusive_desktop"  # arbitrary Python runs outside the step registry

    def uses_desktop(nodes: list[WorkflowStep]) -> bool:
        return any(
            step.enabled and (requires_desktop(step, settings)
                              or uses_desktop(step.children) or uses_desktop(step.else_children))
            for step in nodes
        )

    return "exclusive_desktop" if uses_desktop(steps) else "parallel_background"
