"""Read-only handoff checks, always executed by the workflow owner thread."""
from __future__ import annotations

import time
from typing import Any, Callable, Literal

from pydantic import BaseModel

from app.core.assistance import observe
from app.core.run_context import StopRequestedError, TakeoverRecordError
from app.core.web_engine import WebAccessRestricted
from app.models import ScreenCondition


class TakeoverPlan(BaseModel):
    scene: Literal["slide", "pick", "code", "login", "popup", "review", "desktop"] = "desktop"
    resume: Literal["manual", "verify", "auto"] = "manual"
    check: ScreenCondition | None = None

    def public(self) -> dict[str, str]:
        # Detection targets can contain account names or private selectors.
        return {"scene": self.scene, "resume": self.resume}


class TakeoverReview:
    """A positive reply asks for a check. Only the worker can approve the request."""

    def __init__(self, plan: TakeoverPlan, ctx: Any, rules: list[ScreenCondition],
                 stop_text: str, release: Callable[[], bool], restore: Callable[[], None],
                 local: Callable[[], bool] = lambda: False):
        if plan.resume != "manual" and not (plan.check and plan.check.value.strip()):
            raise StopRequestedError("手机接管需要有效的完成条件，请在步骤中设置检测目标")
        if (plan.resume != "manual" and plan.check.kind.startswith("web_")
                and getattr(ctx.web, "_page", None) is None):
            raise StopRequestedError("复查前需要先连接目标网页。单步试跑可使用桌面文字、图片或窗口标题")
        self.plan = plan
        self.ctx = ctx
        self.rules = rules
        self.stop_text = stop_text
        self.release = release
        self.restore = restore
        self.local = local
        self.next_poll = 0.0
        self.matches = 0
        self.interval = .85 if any(r and r.kind == "screen_text" for r in [plan.check, *rules]) else .32

    def _ready(self) -> bool:
        self.ctx.web.check_access(flush=True, stop_text=self.stop_text)
        try:
            return observe(self.ctx, self.rules, self.plan.check) == "ready"
        except (WebAccessRestricted, StopRequestedError, TakeoverRecordError):
            raise
        except Exception:
            return False  # A missing window or a page in transition is not a success.

    def poll(self, requested: bool) -> bool | None:
        """None waits for another sample, False leaves the same ticket open."""
        if not requested and self.plan.resume != "auto":
            return None
        if self.plan.resume == "manual":
            return self.release()
        if time.monotonic() < self.next_poll:
            return None
        self.matches = self.matches + 1 if self._ready() else 0
        self.next_poll = time.monotonic() + self.interval
        if not self.matches:
            return False
        if self.matches < 2:
            return None
        self.matches = 0
        if not self.release():
            return False
        # Focus may change while inputs drain. Re-read before releasing the worker.
        if self._ready():
            return True
        self.restore()
        return False
