"""Desktop mouse, keyboard, text input, and clipboard step handlers."""
from __future__ import annotations

from typing import Any, Callable

from app.config import THUMBNAILS_DIR
from app.core import step_executor as _se
from app.core.extracted_text import clean_extracted_text
from app.core.input_engine import (
    get_clipboard_text,
    is_running_as_admin,
    set_clipboard_text,
)
from app.core.readiness import wait_for_patch
from app.core.run_context import StopRequestedError, TakeoverRecordError, _coerce_input_text
from app.core.window_engine import resolve_coords
from app.engine.step_registry import step_registry
import time


@step_registry.register("mouse_move")
def handle_mouse_move(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    x, y = resolve_coords(
        int(p.get("rel_x", p.get("x", 0))) if p.get("relative_to_window") else int(p.get("x", 0)),
        int(p.get("rel_y", p.get("y", 0))) if p.get("relative_to_window") else int(p.get("y", 0)),
        window_title=str(p.get("window_title", "")),
        relative_to_window=bool(p.get("relative_to_window", False)),
    )
    return ctx._input_engine.move_to(x, y, jitter_px=int(p.get("jitter_px", 0)))


@step_registry.register("mouse_click")
def handle_mouse_click(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    if p.get("activate_window") and p.get("window_title"):
        _se.activate_window(
            title_pattern=str(p["window_title"]),
            timeout_sec=3.0,
            allow_studio_host=bool(p.get("allow_studio_host", False)),
        )

    tab_name = str(p.get("tab_name") or "").strip()
    if tab_name:
        proc_pat = str(p.get("process_pattern") or "").strip()
        try:
            if proc_pat:
                _se.activate_window(process_pattern=proc_pat, timeout_sec=2.5, allow_studio_host=True)
                ctx.sleep(0.10)
            ctx.uia.click_control(
                process_name=proc_pat,
                control_name=tab_name,
                control_type="TabItemControl",
                timeout_sec=1.8,
                button=str(p.get("button", "left")),
                clicks=int(p.get("clicks", 1)),
                input_engine=ctx._input_engine,
            )
            return {"tab_clicked": tab_name, "via": "uia"}
        except (StopRequestedError, TakeoverRecordError):
            raise
        except Exception:
            pass

    x, y = executor._click_position(p, ctx)
    if p.get("ready_patch") and p.get("check_ready", True) and settings.smart_pacing:
        remote = _se.is_remote_desktop_foreground()
        deadline = time.perf_counter() + (7.5 if remote else 2.8)
        wait_for_patch(ctx, THUMBNAILS_DIR / str(p["ready_patch"]), lambda: (x, y), deadline)
        ctx.check_stop()

    return ctx._input_engine.click(
        x, y,
        button=str(p.get("button", "left")),
        clicks=int(p.get("clicks", 1)),
        jitter_px=int(p.get("jitter_px", 0)),
        hold_ms=int(p.get("hold_ms", 0)),
    )


@step_registry.register("mouse_drag")
def handle_mouse_drag(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    use_rel = bool(p.get("relative_to_window", False))
    wt = str(p.get("window_title", ""))
    if use_rel and wt:
        _se.activate_window(title_pattern=wt, timeout_sec=3.0, allow_studio_host=bool(p.get("allow_studio_host", False)))
    x1, y1 = resolve_coords(
        int(p.get("rel_x1", p.get("x1", 0))) if use_rel else int(p.get("x1", 0)),
        int(p.get("rel_y1", p.get("y1", 0))) if use_rel else int(p.get("y1", 0)),
        window_title=wt,
        relative_to_window=use_rel,
    )
    x2, y2 = resolve_coords(
        int(p.get("rel_x2", p.get("x2", 0))) if use_rel else int(p.get("x2", 0)),
        int(p.get("rel_y2", p.get("y2", 0))) if use_rel else int(p.get("y2", 0)),
        window_title=wt,
        relative_to_window=use_rel,
    )
    ctx._input_engine.drag(
        x1, y1, x2, y2,
        button=str(p.get("button", "left")),
        duration_sec=float(p.get("duration_sec", 0.45)),
    )
    return True


@step_registry.register("mouse_scroll")
def handle_mouse_scroll(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    use_rel = bool(p.get("relative_to_window", False))
    wt = str(p.get("window_title", ""))
    if use_rel and wt:
        _se.activate_window(title_pattern=wt, timeout_sec=3.0, allow_studio_host=bool(p.get("allow_studio_host", False)))
    x = int(p["x"]) if p.get("x") not in (None, "") else None
    y = int(p["y"]) if p.get("y") not in (None, "") else None
    if use_rel and wt and p.get("rel_x") not in (None, "") and p.get("rel_y") not in (None, ""):
        x, y = resolve_coords(int(p["rel_x"]), int(p["rel_y"]), window_title=wt, relative_to_window=True)
    ctx._input_engine.scroll(
        clicks=int(p.get("clicks", -3)),
        x=x,
        y=y,
        horizontal=bool(p.get("horizontal", False)),
    )
    return True


@step_registry.register("key_press")
def handle_key_press(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    ctx._input_engine.key_press(str(p.get("key", "enter")), count=int(p.get("count", 1)), hold_ms=int(p.get("hold_ms", 0)))
    return True


@step_registry.register("hotkey")
def handle_hotkey(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    ctx._input_engine.hotkey(str(p.get("keys", "ctrl+c")))
    return True


@step_registry.register("text_input")
def handle_text_input(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    cx, cy = None, None
    if p.get("click_first"):
        use_rel = bool(p.get("relative_to_window", False))
        rx = int(p.get("rel_x", p.get("x", 0))) if use_rel else int(p.get("x", 0))
        ry = int(p.get("rel_y", p.get("y", 0))) if use_rel else int(p.get("y", 0))
        cx, cy = resolve_coords(rx, ry, window_title=str(p.get("window_title", "")), relative_to_window=use_rel)
    final_text = _coerce_input_text(raw_params.get("text"), p.get("text", ""), log_fn, step.id, step.name)
    if _se.is_remote_desktop_foreground() and not is_running_as_admin():
        log_fn(
            "⚠ 检测到当前前台为向日葵/远程桌面软件，而本服务非管理员权限；若输入被系统拦截，请右键「启动_Runfold.bat」以管理员身份运行",
            "warn",
            step.id,
            step.name,
        )
    ctx._input_engine.smart_input(
        text=final_text,
        mode=str(p.get("mode", "auto")),
        click_x=cx,
        click_y=cy,
        clear_before=bool(p.get("clear_before", False)),
        press_enter=bool(p.get("press_enter", False)),
        char_delay_ms=int(p.get("char_delay_ms", 20)),
        restore_clipboard=bool(p.get("restore_clipboard", True)),
    )
    return True


@step_registry.register("clipboard_set")
def handle_clipboard_set(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    ctype = str(p.get("content_type") or "text").strip().lower()
    if ctype != "text":
        ok = ctx.input.set_clipboard(p.get("text", ""), content_type=ctype)
        if not ok:
            raise RuntimeError(f"写入剪贴板失败（模式：{ctype}）")
        return True
    set_clipboard_text(str(p.get("text", "")))
    return True


@step_registry.register("clipboard_get")
def handle_clipboard_get(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    ctype = str(p.get("content_type") or "text").strip().lower()
    if ctype != "text":
        val = ctx.input.get_clipboard(content_type=ctype)
        if isinstance(val, str):
            val = clean_extracted_text(val, str(p.get("clean_mode", "trim")))
        if p.get("save_to"):
            ctx.vars[str(p["save_to"])] = val
        return val
    txt = clean_extracted_text(get_clipboard_text(), str(p.get("clean_mode", "trim")))
    if p.get("save_to"):
        ctx.vars[str(p["save_to"])] = txt
    return txt
