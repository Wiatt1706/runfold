"""Live run controller (`ActiveRunHandle`) and priority queue item (`QueuedJob`)."""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Optional

from app.core.input_engine import HumanInterventionGuard, get_cursor_pos
from app.core.overlay_tools import RuntimeHUDProcess
from app.core.run_context import StopRequestedError, TakeoverRecordError
from app.core.runtime_display import display_text
from app.core.window_engine import restore_studio_windows
from app.database import db as _default_db
from app.engine.event_bus import broadcaster as _default_broadcaster
from app.models import Workflow

_get_broadcaster: Callable[[], Any] = lambda: _default_broadcaster
_get_db: Callable[[], Any] = lambda: _default_db


def set_runner_hooks(*, get_broadcaster: Callable[[], Any], get_db: Callable[[], Any]) -> None:
    """Wire live references back to runner module globals so unit test patches keep intercepting."""
    global _get_broadcaster, _get_db
    _get_broadcaster = get_broadcaster
    _get_db = get_db


def _emit(event_type: str, payload: dict[str, Any]) -> None:
    _get_broadcaster().emit(event_type, payload)


class ActiveRunHandle:
    """Live runtime controller supporting Breakpoints, Step-Over, Pause-On-Error, and Live Retry."""

    def __init__(
        self,
        run_id: str,
        workflow_id: str,
        workflow_name: str,
        failsafe_corner: bool = False,
        debug_mode: bool = False,
        pause_on_error: bool = False,
    ) -> None:
        self.run_id = run_id
        self.workflow_id = workflow_id
        self.workflow_name = workflow_name
        self.version_id = ""
        self.version_number: int | None = None
        self.frozen_workflows: dict[str, Workflow] | None = None
        self.failsafe_corner = failsafe_corner
        self.debug_mode = debug_mode
        self.pause_on_error = pause_on_error

        self.stop_event = threading.Event()
        self.pause_event = threading.Event()
        self.pause_event.set()  # Set = running; Clear = paused
        self._state_cond = threading.Condition()

        # Live interactive debugger state
        self.step_over_once = False
        self.debug_action: str = "continue"  # continue | step_over | retry | skip
        self.paused_reason: str = ""  # "" | "manual" | "breakpoint" | "step_over" | "error" | "approval" | "human_intervention"
        self.assistance: Optional[dict[str, Any]] = None
        self.approval_takeover: Optional[dict[str, Any]] = None
        self.assist_check = threading.Event()
        self.manual_assist = False
        self.last_takeover_ticket = ""
        self.current_step_id: str = ""
        self.current_step_name: str = ""
        self.step_index: int = 0
        self.step_total: int = 0
        self.hud_context = ""
        self.step_hint = ""
        self.entry_path: list[str] = []
        self.waiting = False
        self.last_error: str = ""
        self.step_states: dict[str, dict[str, Any]] = {}
        self.live_vars: dict[str, Any] = {}

        self.hud: Optional[RuntimeHUDProcess] = None
        self.human_guard: Optional[HumanInterventionGuard] = None
        self.minimized_studio_hwnds: list[int] = []
        self.takeover_record_requested: bool = False
        self.takeover_after_step_id: str = ""
        self.started_at = time.time()

    def _progress_str(self) -> str:
        return f"{self.step_index}/{self.step_total}" if self.step_total > 0 else ""

    def refresh_hud(self, *, detail: str = "", reason: str = "", publish: bool = True) -> None:
        if reason:
            self.waiting = reason == "waiting"
        if publish:
            _emit("run_progress", {"run_id": self.run_id, **self.step_progress()})
        if self.hud:
            status = self.paused_reason or ("waiting" if self.waiting else "running")
            self.hud.update(
                self.current_step_name or "准备执行", self._progress_str(),
                paused=bool(self.assistance) or not self.pause_event.is_set(), reason=status,
                step_id=self.current_step_id, context=self.hud_context, detail=detail or self.step_hint,
            )

    def step_progress(self) -> dict[str, Any]:
        ticket = self.approval_takeover
        phone = None
        if ticket and ticket.get("approval_type") == "remote_takeover":
            phone = {"id": ticket["id"], "resume": ticket.get("resume", "manual"),
                     "connected": bool(ticket.get("connected")), "local": bool(ticket.get("local"))}
        return {
            "current_step_id": self.current_step_id, "current_step_name": self.current_step_name,
            "step_index": self.step_index, "step_total": self.step_total,
            "step_context": self.hud_context, "step_hint": self.step_hint, "waiting": self.waiting,
            "paused": bool(self.assistance) or not self.pause_event.is_set(), "paused_reason": self.paused_reason,
            "assistance": self.assistance,
            "phone_task": phone,
            "last_error": self.last_error if self.paused_reason in ("error", "human_intervention") else "",
        }

    def check_stop(self) -> None:
        if self.stop_event.is_set():
            raise StopRequestedError("任务已被紧急停止")
        if self.takeover_record_requested:
            raise TakeoverRecordError("已切换为接管续录模式")
        if self.failsafe_corner:
            x, y = get_cursor_pos()
            if x <= 2 and y <= 2:
                self.stop_event.set()
                raise StopRequestedError("触发左上角安全防线 (0,0)，任务紧急停止")
        while not self.pause_event.is_set() or self.stop_event.is_set() or self.takeover_record_requested:
            if self.stop_event.is_set():
                raise StopRequestedError("任务在暂停期间被停止")
            if self.takeover_record_requested:
                raise TakeoverRecordError("已切换为接管续录模式")
            with self._state_cond:
                if not self.pause_event.is_set() and not self.stop_event.is_set() and not self.takeover_record_requested:
                    self._state_cond.wait(timeout=0.15)

    def pause_and_wait_debug(self, reason: str, step_id: str, step_name: str, error_msg: str = "", vars_snapshot: Optional[dict[str, Any]] = None) -> str:
        """Suspend execution in-place while keeping live browser & variables intact until user Resume / Step / Retry / Skip / Takeover / Stop."""
        self.paused_reason = reason
        self.current_step_id = step_id
        self.current_step_name = display_text(step_name)
        self.last_error = error_msg
        if vars_snapshot is not None:
            self.live_vars = dict(vars_snapshot)
        self.debug_action = "continue"
        self.pause_event.clear()

        self.step_states[step_id] = {
            "status": "error_paused" if reason == "error" else "paused",
            "reason": reason,
            "error": error_msg,
        }
        self.refresh_hud(detail=error_msg)

        _emit(
            "debug_paused",
            {
                "run_id": self.run_id,
                "workflow_id": self.workflow_id,
                "step_id": step_id,
                "step_name": step_name,
                "reason": reason,
                "error": error_msg,
                "variables": self.live_vars,
            },
        )

        while not self.pause_event.is_set() or self.stop_event.is_set() or self.takeover_record_requested:
            if self.stop_event.is_set():
                raise StopRequestedError("调试已停止")
            if self.takeover_record_requested:
                raise TakeoverRecordError("已切换为接管续录模式")
            with self._state_cond:
                if not self.pause_event.is_set() and not self.stop_event.is_set() and not self.takeover_record_requested:
                    self._state_cond.wait(timeout=0.15)

        self.paused_reason = ""
        return self.debug_action

    def request_human_pause(self, detail: str = "检测到人工操作键鼠") -> None:
        """Triggered immediately by HumanInterventionGuard when user physically touches mouse/keyboard."""
        if self.paused_reason or not self.pause_event.is_set() or self.stop_event.is_set() or self.takeover_record_requested:
            return
        self.paused_reason = "human_intervention"
        self.last_error = detail
        self.pause_event.clear()
        sid = self.current_step_id
        sname = self.current_step_name or "当前步骤"
        if sid:
            self.step_states[sid] = {"status": "paused", "reason": "human_intervention", "error": detail}
        self.refresh_hud(detail=detail)
        _get_db().add_run_log(self.run_id, "warn", f"✋ {detail}，已自动断点暂停在「{sname}」——可点浮窗「继续」或「接管续录」", step_id=sid or None, step_name=sname)
        _emit(
            "debug_paused",
            {
                "run_id": self.run_id,
                "workflow_id": self.workflow_id,
                "step_id": sid,
                "step_name": sname,
                "reason": "human_intervention",
                "error": detail,
                "variables": self.live_vars,
            },
        )

    def request_takeover_record(self) -> bool:
        """Stop execution cleanly right here and hand off directly into Recorder Pill inserting after current step!"""
        if self.stop_event.is_set() or self.takeover_record_requested:
            return False
        self.takeover_after_step_id = self.current_step_id or ""
        self.takeover_record_requested = True
        self.pause_event.set()
        with self._state_cond:
            self._state_cond.notify_all()
        _emit("run_status", {"run_id": self.run_id, "status": "takeover_record"})
        return True

    def restore_studio(self) -> None:
        restore_studio_windows(self.minimized_studio_hwnds)
        self.minimized_studio_hwnds = []

    def pause(self) -> None:
        self.paused_reason = "manual"
        self.pause_event.clear()
        with self._state_cond:
            self._state_cond.notify_all()
        self.refresh_hud()
        _emit("run_status", {"run_id": self.run_id, "status": "paused"})

    def resume(self) -> None:
        self.step_over_once = False
        self.debug_action = "continue"
        self.paused_reason = ""
        if self.human_guard:
            self.human_guard.arm_grace(0.75)
        self.pause_event.set()
        with self._state_cond:
            self._state_cond.notify_all()
        self.refresh_hud()
        _emit("run_status", {"run_id": self.run_id, "status": "running"})

    def step_over(self) -> None:
        self.step_over_once = True
        self.debug_action = "step_over"
        self.paused_reason = ""
        if self.human_guard:
            self.human_guard.arm_grace(0.75)
        self.pause_event.set()
        with self._state_cond:
            self._state_cond.notify_all()
        self.refresh_hud()
        _emit("run_status", {"run_id": self.run_id, "status": "running"})

    def retry_current(self) -> None:
        self.debug_action = "retry"
        self.paused_reason = ""
        if self.human_guard:
            self.human_guard.arm_grace(0.75)
        self.pause_event.set()
        with self._state_cond:
            self._state_cond.notify_all()
        self.refresh_hud()
        _emit("run_status", {"run_id": self.run_id, "status": "running"})

    def skip_current(self) -> None:
        self.debug_action = "skip"
        self.paused_reason = ""
        if self.human_guard:
            self.human_guard.arm_grace(0.75)
        self.pause_event.set()
        with self._state_cond:
            self._state_cond.notify_all()
        self.refresh_hud()
        _emit("run_status", {"run_id": self.run_id, "status": "running"})

    def stop(self) -> None:
        self.stop_event.set()
        self.pause_event.set()
        with self._state_cond:
            self._state_cond.notify_all()
        _emit("run_status", {"run_id": self.run_id, "status": "stopping"})


class QueuedJob:
    def __init__(
        self,
        run_id: str,
        workflow: Workflow,
        lane: str,
        priority: int,
        seq: int,
        trigger_type: str,
        merged_vars: dict[str, Any],
        step_ids: Optional[list[str]],
        debug_mode: bool,
        pause_on_error: bool,
        start_from_step_id: Optional[str],
        stop_after_step_id: Optional[str],
        then_record: bool,
        record_options: dict[str, Any],
        version_id: str = "",
        version_number: int | None = None,
        frozen_workflows: dict[str, Workflow] | None = None,
        scheduled: bool = False,
    ) -> None:
        self.scheduled = scheduled
        self.version_id = version_id
        self.version_number = version_number
        self.frozen_workflows = frozen_workflows
        self.run_id = run_id
        self.workflow = workflow
        self.lane = lane
        self.priority = max(1, min(9, int(priority)))
        self.seq = seq
        self.trigger_type = trigger_type
        self.merged_vars = merged_vars
        self.step_ids = step_ids
        self.debug_mode = debug_mode
        self.pause_on_error = pause_on_error
        self.start_from_step_id = start_from_step_id
        self.stop_after_step_id = stop_after_step_id
        self.then_record = then_record
        self.record_options = record_options
        self.enqueued_at = time.time()
        self.recovered = False
