"""Read-only visual checks. All browser work stays on the workflow thread."""
from __future__ import annotations

from typing import Any

from app.core.window_engine import list_windows
from app.models import ScreenCondition


def matches(ctx: Any, rule: ScreenCondition, *, blocking: bool = False) -> bool:
    value = rule.value.strip()
    if not value:
        raise ValueError("请填写异常或完成条件")
    if rule.kind.startswith("web_"):
        sync_fn = getattr(ctx.web, "sync_latest_page", None)
        if callable(sync_fn):
            try:
                sync_fn()
            except Exception:
                pass
        page = ctx.web._page
        if page is None:
            # A desktop step may precede the first browser connection.
            return False
        if page.is_closed():
            raise ValueError("原网页已关闭，无法确认目标")
        if rule.kind == "web_url":
            cur_url = str(getattr(page, "url", "") or "")
            return value.casefold() in cur_url.casefold()
        if rule.kind == "web_text":
            loc = page.get_by_text(value, exact=False)
        else:
            loc = ctx.web._locator_all(page, value)
        # Hidden templates must not count. Never treat a truncated search as clear.
        count = loc.count()
        for index in range(min(count, 24)):
            if loc.nth(index).is_visible():
                return True
        if count > 24 and blocking:
            raise ValueError("匹配过多，请缩小网页检测范围")
        return False
    region = None
    title = value if rule.kind == "window" else rule.window.strip()
    if title:
        # Window activation uses a fuzzy fallback to the application name. A
        # successful checkpoint requires the actual, non-minimized window.
        windows = [w for w in list_windows() if not w["minimized"] and title.casefold() in w["title"].casefold()]
        if rule.kind == "window":
            return bool(windows)
        if not windows:
            return False
        foreground = next((w for w in windows if w["foreground"]), None)
        if foreground is None:
            raise ValueError("检测窗口不在前台")
        region = foreground["rect"]
    if rule.kind == "screen_text":
        return ctx.check_screen_text(query=value, region=region)
    return ctx.check_image(template=value, region=region)


def observe(ctx: Any, rules: list[ScreenCondition], expected: ScreenCondition | None) -> str:
    if any(matches(ctx, rule, blocking=True) for rule in rules):
        return "blocked"
    if expected is not None and not matches(ctx, expected):
        return "pending"
    return "ready"
