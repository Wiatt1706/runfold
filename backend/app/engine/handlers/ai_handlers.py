"""AI step handlers (`ai_ask`, `ai_vision`, `ai_agent`)."""
from __future__ import annotations

from typing import Any, Callable, Optional

from app.engine.step_registry import step_registry


@step_registry.register("ai_ask")
def handle_ai_ask(
    executor: Any,
    step: Any,
    p: dict[str, Any],
    raw_params: dict[str, Any],
    ctx: Any,
    settings: Any,
    handle: Any,
    log_fn: Callable[..., None],
    **_: Any,
) -> Any:
    reply = ctx.ai.ask(
        prompt=str(p.get("prompt", "")),
        system=str(p.get("system", "你是精准高效的自动化数字员工决策助手。")),
        model=str(p.get("model", "")),
        expect_json=bool(p.get("expect_json", False)),
    )
    if p.get("save_to"):
        ctx.vars[str(p["save_to"])] = reply
    return reply


@step_registry.register("ai_vision")
def handle_ai_vision(
    executor: Any,
    step: Any,
    p: dict[str, Any],
    raw_params: dict[str, Any],
    ctx: Any,
    settings: Any,
    handle: Any,
    log_fn: Callable[..., None],
    **_: Any,
) -> Any:
    res = ctx.ai.see(
        prompt=str(p.get("prompt", "")),
        region=p.get("region"),
        window_title=str(p.get("window_title", "")),
        model=str(p.get("model", "")),
    )
    if p.get("save_to"):
        ctx.vars[str(p["save_to"])] = res
    if p.get("auto_click") and res.get("found"):
        ctx._input_engine.click(int(res["x"]), int(res["y"]))
        res["clicked"] = True
    return res


@step_registry.register("ai_agent")
def handle_ai_agent(
    executor: Any,
    step: Any,
    p: dict[str, Any],
    raw_params: dict[str, Any],
    ctx: Any,
    settings: Any,
    handle: Any,
    log_fn: Callable[..., None],
    **_: Any,
) -> Any:
    from app.core.ai_agent import run_bounded_agent
    from app.core.run_context import AgentStepError

    def _update_hud(text: str) -> None:
        if handle:
            handle.hud_context = text
            handle.refresh_hud(reason="running")

    res = run_bounded_agent(
        ctx,
        goal=str(p.get("goal", "")),
        raw_goal=str(raw_params.get("goal") or p.get("goal", "")),
        cache_namespace=f"{getattr(handle, 'version_id', '') or getattr(handle, 'workflow_id', '')}:{step.id}",
        success_criteria=str(p.get("success_criteria", "")),
        scope=str(p.get("scope", "auto") or "auto"),
        max_steps=int(p.get("max_steps", 12) or 12),
        stagnation_limit=int(p.get("stagnation_limit", 3) or 3),
        allow_human_fallback=bool(p.get("allow_human_fallback", True)),
        allow_pool_access=bool(p.get("allow_pool_access", True)),
        use_skill_cache=bool(p.get("use_skill_cache", True)),
        vision_mode=str(p.get("vision_mode") or "always"),
        model=str(p.get("model", "")),
        window_title=str(p.get("window_title", "")),
        log_fn=lambda msg, lvl="info": log_fn(msg, lvl, step.id, step.name),
        hud_fn=_update_hud if handle else None,
        reserve_web_action=lambda: executor._reserve_web_action(ctx, settings),
    )
    save_var = str(p.get("save_to") or "agent_result").strip() or "agent_result"
    ctx.vars[save_var] = res
    if p.get("fail_if_unsuccessful", True) and not res.get("success"):
        raise AgentStepError(res)
    return res
