"""Vision template matching, OCR, and screenshot step handlers."""
from __future__ import annotations

from typing import Any, Callable

from app.core.input_engine import set_clipboard_text
from app.core.vision_engine import capture_to_file
from app.engine.step_registry import step_registry


@step_registry.register("image_click")
def handle_image_click(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    res = ctx.vision.click_image(
        template=str(p.get("template", "")),
        timeout_sec=float(p.get("timeout_sec", 8.0)),
        confidence=float(p.get("confidence", 0.82)),
        region=p.get("region"),
        window_title=str(p.get("window_title", "")),
        grayscale=bool(p.get("grayscale", False)),
        multi_scale=bool(p.get("multi_scale", False)),
        offset_x=int(p.get("offset_x", 0)),
        offset_y=int(p.get("offset_y", 0)),
        button=str(p.get("button", "left")),
        clicks=int(p.get("clicks", 1)),
    )
    if p.get("save_to"):
        ctx.vars[str(p["save_to"])] = res
    return res


@step_registry.register("image_wait")
def handle_image_wait(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    res = ctx.vision.wait_image(
        template=str(p.get("template", "")),
        timeout_sec=float(p.get("timeout_sec", 10.0)),
        confidence=float(p.get("confidence", 0.82)),
        region=p.get("region"),
        window_title=str(p.get("window_title", "")),
        state=str(p.get("state", "appear")),
    )
    if p.get("save_to"):
        ctx.vars[str(p["save_to"])] = res or {"found": False}
    if res is None and p.get("fail_on_timeout", True):
        raise TimeoutError(f"等待图像 {p.get('template')} 超时")
    return res


@step_registry.register("ocr_click")
def handle_ocr_click(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    res = ctx.vision.click_text(
        query=str(p.get("query", "")),
        timeout_sec=float(p.get("timeout_sec", 8.0)),
        region=p.get("region"),
        window_title=str(p.get("window_title", "")),
        exact=bool(p.get("exact", False)),
        use_regex=bool(p.get("use_regex", False)),
        index=int(p.get("index", 0)),
        offset_x=int(p.get("offset_x", 0)),
        offset_y=int(p.get("offset_y", 0)),
        button=str(p.get("button", "left")),
        clicks=int(p.get("clicks", 1)),
    )
    if p.get("save_to"):
        ctx.vars[str(p["save_to"])] = res
    return res


@step_registry.register("ocr_read")
def handle_ocr_read(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    txt = ctx.vision.read_text(
        region=p.get("region"),
        window_title=str(p.get("window_title", "")),
        clean_mode=str(p.get("clean_mode", "trim")),
    )
    if p.get("save_to"):
        ctx.vars[str(p["save_to"])] = txt
    if p.get("copy_to_clipboard") and txt:
        set_clipboard_text(txt)
    return txt


@step_registry.register("screenshot")
def handle_screenshot(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    cap = capture_to_file(
        filename=p.get("filename") or None,
        region=p.get("region"),
        window_title=str(p.get("window_title", "")),
    )
    if p.get("save_to"):
        ctx.vars[str(p["save_to"])] = cap["path"]
    return cap
