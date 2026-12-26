"""File search, window management, and Windows UIA control step handlers."""
from __future__ import annotations

from typing import Any, Callable

from app.core import step_executor as _se
from app.core.extracted_text import clean_extracted_text
from app.core.input_engine import is_running_as_admin, set_clipboard_text
from app.core.run_context import StopRequestedError, TakeoverRecordError, _coerce_input_text
from app.core.window_engine import wait_window
from app.engine.step_registry import step_registry


def _warn_if_uipi_blocked(win_info: Any, log_fn: Callable[..., None], step: Any) -> None:
    if isinstance(win_info, dict) and win_info.get("elevated") and not is_running_as_admin():
        log_fn(
            f"⚠ 目标窗口「{win_info.get('title') or win_info.get('process') or '窗口'}」正以管理员权限运行（UIPI 隔离），"
            "当前 Runfold 为普通权限，模拟键鼠输入可能被 Windows 静默拦截；建议以管理员身份启动 Runfold",
            "warn",
            step.id,
            step.name,
        )


@step_registry.register("file_search")
def handle_file_search(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    key = str(p.get("save_to") or "file_path").strip() or "file_path"
    ctx.vars.pop(key, None)
    result = ctx.find_file(
        str(p.get("directory") or ""),
        str(p.get("pattern") or ""),
        recursive=bool(p.get("recursive", True)),
        mode=str(p.get("mode") or "unique"),
        open_result=bool(p.get("open_result")),
        timeout_sec=float(p.get("timeout_sec", 30)),
    )
    ctx.vars[key] = result
    return result


@step_registry.register("app_launch")
def handle_app_launch(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    launch_res = ctx.window.launch(
        str(p.get("target", "")),
        str(p.get("args", "")),
        use_shell=bool(p.get("use_shell", False)),
        cwd=str(p.get("cwd", "") or ""),
        wait_exit=bool(p.get("wait_exit", False)),
        timeout_sec=float(p.get("timeout_sec", 30.0) or 30.0),
    )
    if p.get("wait_ms") and not p.get("wait_exit"):
        ctx.sleep(int(p["wait_ms"]) / 1000.0)
    out = launch_res if isinstance(launch_res, dict) else {"pid": launch_res}
    if p.get("save_to"):
        ctx.vars[str(p["save_to"])] = out
    return out


@step_registry.register("file_ops")
def handle_file_ops(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    res = ctx.files.op(
        str(p.get("op") or "read_text"),
        path=str(p.get("path") or ""),
        target_path=str(p.get("target_path") or ""),
        content=p.get("content", ""),
        encoding=str(p.get("encoding") or "utf-8"),
        parse_format=str(p.get("parse_format") or "raw"),
        append=bool(p.get("append", False)),
        pattern=str(p.get("pattern") or "*"),
        timeout_sec=float(p.get("timeout_sec", 30.0) or 30.0),
        sheet=str(p.get("sheet") or ""),
        header_row=bool(p.get("header_row", True)),
    )
    if p.get("save_to"):
        ctx.vars[str(p["save_to"])] = res
    return res


@step_registry.register("window_control")
def handle_window_control(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    action = str(p.get("action") or "file_dialog").strip().lower()
    if action == "file_dialog":
        res = ctx.window.fill_file_dialog(
            file_path=str(p.get("file_path") or ""),
            dialog_title=str(p.get("title_pattern") or ""),
            timeout_sec=float(p.get("timeout_sec", 10.0) or 10.0),
        )
    else:
        res = ctx.window.control(
            action=action,
            title_pattern=str(p.get("title_pattern") or ""),
            process_pattern=str(p.get("process_pattern") or ""),
            timeout_sec=float(p.get("timeout_sec", 5.0) or 5.0),
            force_kill=bool(p.get("force_kill", False)),
        )
    if p.get("save_to"):
        ctx.vars[str(p["save_to"])] = res
    return res


@step_registry.register("window_activate")
def handle_window_activate(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    move_rect = None
    if p.get("resize_w") and p.get("resize_h"):
        move_rect = (int(p.get("move_x", 0)), int(p.get("move_y", 0)), int(p["resize_w"]), int(p["resize_h"]))
    win_res = _se.activate_window(
        title_pattern=str(p.get("title_pattern", "")),
        process_pattern=str(p.get("process_pattern", "")),
        timeout_sec=float(p.get("timeout_sec", 5.0)),
        maximize=bool(p.get("maximize", False)),
        move_rect=move_rect,
        allow_studio_host=bool(p.get("allow_studio_host", False)),
    )
    if win_res and win_res.get("title"):
        ctx._last_window_title = str(p.get("title_pattern") or win_res["title"])
    _warn_if_uipi_blocked(win_res, log_fn, step)
    return win_res


@step_registry.register("window_wait")
def handle_window_wait(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    win_res = wait_window(
        title_pattern=str(p.get("title_pattern", "")),
        process_pattern=str(p.get("process_pattern", "")),
        state=str(p.get("state", "appear")),
        timeout_sec=float(p.get("timeout_sec", 15.0)),
    )
    if win_res and win_res.get("title"):
        ctx._last_window_title = str(p.get("title_pattern") or win_res["title"])
    return win_res


@step_registry.register("uia_click")
def handle_uia_click(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    wt = str(p.get("window_title", "")) or getattr(ctx, "_last_window_title", "")
    if wt:
        ctx._last_window_title = wt
    return ctx.uia.click_control(
        window_title=wt,
        process_name=str(p.get("process_name", "")),
        control_name=str(p.get("control_name", "")),
        automation_id=str(p.get("automation_id", "")),
        control_type=str(p.get("control_type", "")),
        class_name=str(p.get("class_name", "")),
        index=int(p.get("index", 0)),
        timeout_sec=float(p.get("timeout_sec", 5.0)),
        use_invoke=bool(p.get("use_invoke", False)),
        silent=bool(p.get("silent", False)),
        fallback_foreground=bool(p.get("fallback_foreground", True)),
        toggle_state=str(p.get("toggle_state", "click") or "click"),
        button=str(p.get("button", "left")),
        clicks=int(p.get("clicks", 1)),
        input_engine=ctx._input_engine,
    )


@step_registry.register("uia_set_text")
def handle_uia_set_text(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    wt = str(p.get("window_title", "")) or getattr(ctx, "_last_window_title", "")
    if wt:
        ctx._last_window_title = wt
    final_text = _coerce_input_text(raw_params.get("text"), p.get("text", ""), log_fn, step.id, step.name)
    return ctx.uia.set_text(
        text=final_text,
        window_title=wt,
        process_name=str(p.get("process_name", "")),
        control_name=str(p.get("control_name", "")),
        automation_id=str(p.get("automation_id", "")),
        control_type=str(p.get("control_type", "")),
        class_name=str(p.get("class_name", "")),
        index=int(p.get("index", 0)),
        timeout_sec=float(p.get("timeout_sec", 5.0)),
        method=str(p.get("method", "auto")),
        clear_before=bool(p.get("clear_before", True)),
        press_enter=bool(p.get("press_enter", False)),
        silent=bool(p.get("silent", False)),
        fallback_foreground=bool(p.get("fallback_foreground", True)),
        input_engine=ctx._input_engine,
    )


@step_registry.register("uia_get_text")
def handle_uia_get_text(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    wt = str(p.get("window_title", "")) or getattr(ctx, "_last_window_title", "")
    if wt:
        ctx._last_window_title = wt
    val = ""
    try:
        val = ctx.uia.get_text(
            window_title=wt,
            process_name=str(p.get("process_name", "")),
            control_name=str(p.get("control_name", "")),
            automation_id=str(p.get("automation_id", "")),
            control_type=str(p.get("control_type", "")),
            index=int(p.get("index", 0)),
            timeout_sec=float(p.get("timeout_sec", 4.0)),
        )
    except (StopRequestedError, TakeoverRecordError):
        raise
    except Exception:
        if p.get("fallback_region"):
            log_fn("UIA 未直接命中控件，已自动降级为原位置区域 OCR 提取", "warn", step.id, step.name)
            val = ctx.vision.read_text(region=p["fallback_region"], clean_mode="raw")
        else:
            raise
    if p.get("clean_mode"):
        val = clean_extracted_text(str(val), str(p["clean_mode"]))
    if p.get("save_to"):
        ctx.vars[str(p["save_to"])] = val
    if p.get("copy_to_clipboard") and val:
        set_clipboard_text(str(val))
    return val
