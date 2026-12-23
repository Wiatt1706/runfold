"""Web browser automation step handlers (`web_*`) registered in `step_registry`."""
from __future__ import annotations

import json
from typing import Any, Callable

from app.core.extracted_text import clean_extracted_text
from app.core.input_engine import set_clipboard_text
from app.core.run_context import _coerce_input_text, _safe_int
from app.engine.step_registry import step_registry


@step_registry.register("web_connect")
def handle_web_connect(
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
    res = ctx.web.connect(
        window_state=p.get("window_state", "keep"),
        mode=str(p.get("mode", settings.browser_mode)),
        cdp_url=str(p.get("cdp_url", settings.cdp_url)),
        channel=str(p.get("channel", settings.browser_channel)),
        headless=bool(p.get("headless", settings.headless)),
        profile_name=str(p.get("profile_name", "default")),
        human_level=str(p.get("human_level") or settings.human_level),
        stealth_level=str(p.get("stealth_level") or settings.stealth_level),
    )
    log_fn(
        f"浏览器已连接（{res.get('mode')}）：拟人感 {res.get('human_level')}，反检测 {res.get('stealth_level')}",
        "info",
        step.id,
        step.name,
    )
    for warn in res.get("warnings") or []:
        log_fn(f"⚠ {warn}", "warn", step.id, step.name)
    return res


@step_registry.register("web_goto")
def handle_web_goto(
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
    executor._reserve_web_action(ctx, settings)
    return ctx.web.goto(
        window_state=p.get("window_state", "keep"),
        url=str(p.get("url", "")),
        wait_until=str(p.get("wait_until", "domcontentloaded")),
        timeout_ms=int(p.get("timeout_ms", 30000)),
    )


@step_registry.register("web_click")
def handle_web_click(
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
    executor._reserve_web_action(ctx, settings)
    card = ctx.current_card if p.get("within_current_card") else None
    raw_cands = p.get("selector_candidates") or p.get("selectorCandidates") or []
    candidates = [str(c) for c in raw_cands] if isinstance(raw_cands, list) else []
    res = ctx.web.click(
        selector=str(p.get("selector", "")),
        button=str(p.get("button", "left")),
        clicks=_safe_int(p.get("clicks"), 1),
        force=bool(p.get("force", False)),
        timeout_ms=_safe_int(p.get("timeout_ms"), 10000),
        parent_selector=str(card.get("selector", "")) if card else "",
        parent_index=card.get("index") if card else None,
        selector_candidates=candidates,
        parent_uid=str(card.get("uid", "")) if card else "",
        action=str(p.get("action") or "click"),
        until_selector=str(p.get("until_selector") or ""),
        until_state=str(p.get("until_state") or "visible"),
        until_timeout_ms=_safe_int(p.get("until_timeout_ms"), 2200),
        until_attempts=_safe_int(p.get("until_attempts"), 3),
    )
    method = str((res or {}).get("click_method", "click"))
    if method == "force":
        log_fn(
            f"⚠ 目标被遮挡或不可直接点击，已降级为强制坐标点击：{p.get('selector', '')}",
            "warn",
            step.id,
            step.name,
        )
    elif method == "dispatch":
        log_fn(
            f"⚠ 目标被浮层遮挡，已改用 DOM 事件派发（该事件的 isTrusted=false，站点理论上可识别）：{p.get('selector', '')}",
            "warn",
            step.id,
            step.name,
        )
    elif method == "human":
        ptr = (res or {}).get("pointer") or {}
        log_fn(
            f"拟人点击完成（落点 {ptr.get('x')}, {ptr.get('y')}）",
            "info",
            step.id,
            step.name,
        )
    used = str((res or {}).get("selector_used") or "")
    if used and used != str(p.get("selector", "")):
        log_fn(f"主选择器未命中，已自愈为候选选择器：{used}", "info", step.id, step.name)
    if (res or {}).get("healed"):
        log_fn("目标疑似被遮挡，已通过滚动/悬停自动解除遮挡后点击", "info", step.id, step.name)
    if (res or {}).get("opened_new_tab"):
        log_fn("点击后已自动切换到新打开的标签页", "info", step.id, step.name)
    if (res or {}).get("until_satisfied") and int((res or {}).get("attempts_used") or 1) > 1:
        log_fn(
            f"目标状态「{res.get('until_selector')}」在第 {res.get('attempts_used')} 次触发后就绪",
            "info",
            step.id,
            step.name,
        )
    return res


@step_registry.register("web_input")
def handle_web_input(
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
    executor._reserve_web_action(ctx, settings)
    final_text = _coerce_input_text(raw_params.get("text"), p.get("text", ""), log_fn, step.id, step.name)
    card = ctx.current_card if p.get("within_current_card") else None
    raw_cands = p.get("selector_candidates") or p.get("selectorCandidates") or []
    candidates = [str(c) for c in raw_cands] if isinstance(raw_cands, list) else []
    res = ctx.web.input_text(
        selector=str(p.get("selector", "")),
        text=final_text,
        input_mode=str(p.get("input_mode", "fill")),
        clear_before=bool(p.get("clear_before", True)),
        press_enter=bool(p.get("press_enter", False)),
        delay_ms=_safe_int(p.get("delay_ms"), 35),
        timeout_ms=_safe_int(p.get("timeout_ms"), 10000),
        parent_selector=str(card.get("selector", "")) if card else "",
        parent_index=card.get("index") if card else None,
        selector_candidates=candidates,
        parent_uid=str(card.get("uid", "")) if card else "",
    )
    want = str(p.get("input_mode", "fill"))
    got = str((res or {}).get("input_mode") or want)
    if got != want:
        if got in ("type", "insert_text") and settings.stealth_level != "strict":
            log_fn(
                "检测到富文本编辑器 (contenteditable)，已自动切换为真实键入以激活页面发送状态",
                "info",
                step.id,
                step.name,
            )
        else:
            label = "真实逐字键入" if got == "type" else got
            log_fn(
                f"严格反检测模式：为避免 fill/粘贴的无按键序列特征，已改为{label}",
                "info",
                step.id,
                step.name,
            )
    return res


@step_registry.register("web_wait")
def handle_web_wait(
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
    return ctx.web.wait_for(
        selector=str(p.get("selector", "")),
        state=str(p.get("state", "visible")),
        timeout_ms=int(p.get("timeout_ms", 15000)),
    )


@step_registry.register("web_extract")
def handle_web_extract(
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
    card = ctx.current_card if p.get("within_current_card") else None
    val = ctx.web.extract(
        selector=str(p.get("selector", "")),
        extract_type=str(p.get("extract_type", "inner_text")),
        attr_name=str(p.get("attr_name", "")),
        timeout_ms=int(p.get("timeout_ms", 10000)),
        parent_selector=str(card.get("selector", "")) if card else "",
        parent_index=card.get("index") if card else None,
        parent_uid=str(card.get("uid", "")) if card else "",
    )
    if isinstance(val, str):
        val = clean_extracted_text(val, str(p.get("clean_mode", "trim")))
    if p.get("save_to"):
        ctx.vars[str(p["save_to"])] = val
    if p.get("copy_to_clipboard") and val is not None:
        set_clipboard_text(val if isinstance(val, str) else json.dumps(val, ensure_ascii=False))
    return val


@step_registry.register("web_select")
def handle_web_select(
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
    executor._reserve_web_action(ctx, settings)
    return ctx.web.select_option(
        selector=str(p.get("selector", "")),
        value=str(p.get("value", "")),
        label=str(p.get("label", "")),
    )


@step_registry.register("web_eval_js")
def handle_web_eval_js(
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
    executor._reserve_web_action(ctx, settings)
    val = ctx.web.eval_js(str(p.get("script", "")))
    if p.get("save_to"):
        ctx.vars[str(p["save_to"])] = val
    return val


@step_registry.register("web_switch_tab")
def handle_web_switch_tab(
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
    if p.get("new_url"):
        executor._reserve_web_action(ctx, settings)
    idx = int(p["index"]) if p.get("index") not in (None, "") else None
    return ctx.web.switch_tab(
        match=str(p.get("match", "")),
        index=idx,
        new_url=str(p.get("new_url", "")),
        close_current=bool(p.get("close_current", False)),
    )


@step_registry.register("web_upload_file")
def handle_web_upload_file(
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
    executor._reserve_web_action(ctx, settings)
    card = ctx.current_card if p.get("within_current_card") else None
    raw_cands = p.get("selector_candidates") or p.get("selectorCandidates") or []
    candidates = [str(c) for c in raw_cands] if isinstance(raw_cands, list) else []
    res = ctx.web.upload_file(
        selector=str(p.get("selector", "")),
        file_path=str(p.get("file_path", "")),
        timeout_ms=_safe_int(p.get("timeout_ms"), 10000),
        parent_selector=str(card.get("selector", "")) if card else "",
        parent_index=card.get("index") if card else None,
        parent_uid=str(card.get("uid", "")) if card else "",
        selector_candidates=candidates,
    )
    log_fn(f"已选择上传文件：{', '.join((res or {}).get('files') or [])}", "info", step.id, step.name)
    return res


@step_registry.register("web_download")
def handle_web_download(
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
    executor._reserve_web_action(ctx, settings)
    card = ctx.current_card if p.get("within_current_card") else None
    res = ctx.web.download(
        selector=str(p.get("selector", "")),
        url=str(p.get("url", "")),
        filename=str(p.get("filename", "")),
        save_dir=str(p.get("save_dir", "")),
        timeout_ms=_safe_int(p.get("timeout_ms"), 30000),
        button=str(p.get("button", "left")),
        force=bool(p.get("force", False)),
        parent_selector=str(card.get("selector", "")) if card else "",
        parent_index=card.get("index") if card else None,
        parent_uid=str(card.get("uid", "")) if card else "",
    )
    if p.get("save_to"):
        ctx.vars[str(p["save_to"])] = res.get("path", "")
    log_fn(f"已保存下载文件：{res.get('path')}", "info", step.id, step.name)
    return res


@step_registry.register("web_scroll")
def handle_web_scroll(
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
    executor._reserve_web_action(ctx, settings)
    ctx.web.scroll(delta_y=int(p.get("delta_y", 500)), selector=str(p.get("selector", "")))
    return True
