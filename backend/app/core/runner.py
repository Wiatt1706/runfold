"""Workflow queue, run lifecycle, debugging, assistance and step sequencing."""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import logging
import re
import secrets
import threading
import time
import traceback
from typing import Any, Callable, Optional

from app.config import SERVER_PORT
from app.core.ai_bridge import AIBridge
from app.core.approval_engine import approval_manager
from app.core.assistance import observe
from app.core.execution_policy import classify_workflow_concurrency
from app.core.run_context import (
    AgentStepError, SkipRemainingError, StopRequestedError, TakeoverRecordError, _LoopBreakSignal,
    _LoopContinueSignal, _wait_hint, render_template,
)
from app.core.input_engine import HumanInterventionGuard, InputEngine, get_cursor_pos
from app.core.overlay_tools import RuntimeHUDProcess
from app.core.runtime_display import display_text
from app.core.runtime_owner import lock_runtime
from app.core.recorder import recorder
from app.core.code_sync import python_to_steps
from app.core.script_sdk import ExecutionContext
from app.core.step_executor import StepExecutor
from app.core.vision_engine import VisionEngine, capture_to_file
from app.core.web_engine import WebAccessRestricted, WebSession
from app.core.versioning import MAX_WORKFLOW_DEPTH
from app.core.workflow_contract import collect_outputs, resolve_inputs
from app.core.window_engine import UIAEngine, minimize_studio_windows, restore_studio_windows
from app.database import db, utc_now_iso
from app.engine.event_bus import EventBroadcaster, EventBus
from app.engine.telemetry import record_step_telemetry
from app.models import ScreenCondition, Workflow, WorkflowSettings, WorkflowStep
from app.storage.schedule_schema import MISFIRE_GRACE_SECONDS, schedule_revision, workflow_revision


broadcaster = EventBus()
approval_manager.set_broadcaster(broadcaster)


def _find_step_by_id(steps: list[WorkflowStep], step_id: str) -> Optional[WorkflowStep]:
    for s in steps:
        if s.id == step_id:
            return s
        c1 = _find_step_by_id(s.children or [], step_id)
        if c1:
            return c1
        c2 = _find_step_by_id(s.else_children or [], step_id)
        if c2:
            return c2
    return None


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
            broadcaster.emit("run_progress", {"run_id": self.run_id, **self.step_progress()})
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

        broadcaster.emit(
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
        db.add_run_log(self.run_id, "warn", f"✋ {detail}，已自动断点暂停在「{sname}」——可点浮窗「继续」或「接管续录」", step_id=sid or None, step_name=sname)
        broadcaster.emit(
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
        broadcaster.emit("run_status", {"run_id": self.run_id, "status": "takeover_record"})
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
        broadcaster.emit("run_status", {"run_id": self.run_id, "status": "paused"})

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
        broadcaster.emit("run_status", {"run_id": self.run_id, "status": "running"})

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
        broadcaster.emit("run_status", {"run_id": self.run_id, "status": "running"})

    def retry_current(self) -> None:
        self.debug_action = "retry"
        self.paused_reason = ""
        if self.human_guard:
            self.human_guard.arm_grace(0.75)
        self.pause_event.set()
        with self._state_cond:
            self._state_cond.notify_all()
        self.refresh_hud()
        broadcaster.emit("run_status", {"run_id": self.run_id, "status": "running"})

    def skip_current(self) -> None:
        self.debug_action = "skip"
        self.paused_reason = ""
        if self.human_guard:
            self.human_guard.arm_grace(0.75)
        self.pause_event.set()
        with self._state_cond:
            self._state_cond.notify_all()
        self.refresh_hud()
        broadcaster.emit("run_status", {"run_id": self.run_id, "status": "running"})

    def stop(self) -> None:
        self.stop_event.set()
        self.pause_event.set()
        with self._state_cond:
            self._state_cond.notify_all()
        broadcaster.emit("run_status", {"run_id": self.run_id, "status": "stopping"})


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


class WorkflowRunner(StepExecutor):
    """Executes visual step workflows & Python scripts with Desktop Mutex, Priority Queue, and Background Pool."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._active_runs: dict[str, ActiveRunHandle] = {}
        self._run_lanes: dict[str, str] = {}
        self._desktop_run_id: Optional[str] = None
        self._background_run_ids: set[str] = set()
        self._desktop_queue: list[QueuedJob] = []
        self._background_queue: list[QueuedJob] = []
        self._enqueue_seq: int = 0
        self._remote_end: Optional[Callable[[], None]] = None
        self._remote_run = ""
        self._testing = 0
        self._ephemeral_stops: set[threading.Event] = set()
        self._recording = False
        self._owner = None
        self._session_ended = False
        self._closing = False

    @contextmanager
    def runtime_session(self, database_path: Path):
        """Start recovery before hotkeys, schedulers and HTTP admission become live."""
        with self._lock:
            if self._owner or self._active_runs or self._desktop_queue or self._background_queue or self._testing:
                raise RuntimeError("运行服务已启动，不能并行恢复任务")
            self._owner = lock_runtime(database_path)
            self._session_ended = False
            self._closing = False
        try:
            with self._lock:
                self._recover_locked()
            yield
        finally:
            self.begin_shutdown()
            with self._lock:
                self._session_ended = True
                self._close_if_idle_locked()

    def begin_shutdown(self) -> None:
        """Stop admission before releasing desktop controls or stopping background services."""
        with self._lock:
            if self._closing:
                return
            self._closing = True
            # Keep undispatched schedule requests in SQLite for the next session.
            self._desktop_queue.clear()
            self._background_queue.clear()
            for handle in self._active_runs.values():
                handle.stop()

    def _close_if_idle_locked(self) -> None:
        if self._owner and self._session_ended and not self._active_runs and not self._desktop_busy_locked():
            db.close_pooled_connections()
            self._owner.close()
            self._owner = None

    def _recover_locked(self) -> None:
        counts = db.recover_pool_claims()
        interrupted = db.close_interrupted_runs()
        restored = 0
        for candidate in db.list_recoverable_scheduled_runs():
            run_id = candidate["run_id"]
            reason = candidate["recovery_error"]
            if not reason:
                try:
                    job = self._restore_job(candidate)
                except (ValueError, TypeError, KeyError, OverflowError):
                    reason = "恢复时无法核验计划、工作流或执行时间，请手动核对"
            if reason:
                db.fail_schedule_recovery(run_id, reason)
                db.add_run_log(run_id, "warn", reason)
                interrupted += 1
                continue
            db.add_run_log(run_id, "info", "服务重启，已校验并恢复尚未派发的定时任务")
            job.recovered = True
            queue = self._desktop_queue if job.lane == "exclusive_desktop" else self._background_queue
            queue.append(job)
            restored += 1
        if interrupted or restored or any(counts.values()):
            logging.info("启动恢复：%d 个运行中断，%d 个排队计划恢复，%d 行释放，%d 行待核对",
                         interrupted, restored, counts["released"], counts["review"])
        if restored:
            self._dispatch_next_locked()

    def _restore_job(self, candidate: dict[str, Any]) -> QueuedJob:
        version_id = candidate.get("version_id") or ""
        wid = candidate["workflow_id"]
        bundle = db.get_workflow_bundle(wid, version_id) if version_id else None
        workflow = bundle[wid] if bundle is not None else db.get_workflow(wid)
        schedule = db.get_schedule(candidate["schedule_id"])
        run = db.get_run(candidate["run_id"], include_logs=False)
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(candidate["scheduled_for"])).total_seconds()
        if (not workflow or workflow_revision(workflow) != candidate["workflow_revision"]
                or not schedule or not schedule.enabled or schedule_revision(schedule) != candidate["schedule_revision"]
                or not run or run["status"] != "queued" or not 0 <= age <= MISFIRE_GRACE_SECONDS):
            raise ValueError("计划恢复条件已改变")
        # The repository verified the original plain variables against the current configuration.
        # Secrets are resolved by the worker as usual and never copied into the occurrence.
        self._enqueue_seq += 1
        return QueuedJob(
            run_id=run["id"], workflow=workflow, version_id=version_id,
            version_number=candidate.get("version_number"), frozen_workflows=bundle,
            lane=classify_workflow_concurrency(workflow, resolved_steps=self._resolve_unified_steps(workflow)),
            priority=workflow.settings.priority, seq=self._enqueue_seq, trigger_type=run["trigger_type"],
            merged_vars=run["variables"], step_ids=None, debug_mode=False, pause_on_error=False,
            start_from_step_id=None, stop_after_step_id=None, then_record=False, record_options={},
        )

    def _desktop_busy_locked(self) -> bool:
        return bool(self._desktop_run_id or self._remote_end or self._testing or self._recording)

    def claim_recording(self, owner_run_id: str = "") -> Callable[[], None]:
        """Acquire before installing hooks, including a handoff from the current worker."""
        with self._lock:
            if self._closing:
                raise RuntimeError("服务正在关闭")
            if self._remote_end or self._testing or self._recording:
                raise RuntimeError("电脑正在被控制、试跑或录制")
            if self._desktop_run_id and self._desktop_run_id != owner_run_id:
                raise RuntimeError("电脑正在执行桌面任务，请等待任务结束后录制")
            owner = self._active_runs.get(owner_run_id)
            if owner and owner.stop_event.is_set():
                raise StopRequestedError("任务已停止，取消衔接录制")
            self._recording = True

        released = False

        def release() -> None:
            nonlocal released
            with self._lock:
                if released:
                    return
                released = True
                self._recording = False
                self._dispatch_next_locked()

        return release

    def claim_remote(self, run_id: str, ticket: str, end: Callable[[], None], *,
                     direct: bool = True) -> Callable[[], None] | None:
        """Reserve the desktop. The callback counts a linked handoff only once control is usable."""
        with self._lock:
            if self._closing:
                raise RuntimeError("服务正在关闭")
            if self._remote_end or self._testing or self._recording or recorder.is_recording:
                raise RuntimeError("电脑正在被控制、试跑或录制")
            if run_id:
                h = self._active_runs.get(run_id)
                has_assist = bool(h and h.assistance and h.assistance["id"] == ticket and not h.assist_check.is_set())
                approval = h.approval_takeover if h else None
                has_apr = bool(approval and approval["id"] == ticket)
                if not h or (not has_assist and not has_apr) or h.stop_event.is_set():
                    raise RuntimeError("协助已结束或正在复查")
                if has_apr and approval.get("local"):
                    raise RuntimeError("本次操作已由电脑接手")
                if has_assist and h.assistance.get("manual") and not direct:
                    raise RuntimeError("电脑未授权主动控制")
            if self._desktop_run_id and self._desktop_run_id != run_id:
                raise RuntimeError("电脑正在执行任务，请等待任务结束或发出协助请求")
            self._remote_run, self._remote_end = run_id, end
            if not run_id:
                return None
            if has_assist:
                h.assistance["expires_at"] = None
            if h.last_takeover_ticket == ticket:
                return None  # Reconnecting to the same request is not a new takeover.

        def record_takeover() -> None:
            with self._lock:
                if self._remote_run != run_id or h.last_takeover_ticket == ticket:
                    return
                h.last_takeover_ticket = ticket
            db.record_run_takeover(run_id)

        return record_takeover

    def phone_ready(self, run_id: str, ticket: str) -> None:
        """The HUD tracks every usable connection, including a resumed phone."""
        with self._lock:
            handle = self._active_runs.get(run_id)
            current = handle.approval_takeover if handle else None
            if self._remote_run == run_id and current and current["id"] == ticket and not current.get("local"):
                current["connected"] = True
                handle.refresh_hud(detail="手机正在操作")

    def is_remote_connected_for(self, run_id: str) -> bool:
        with self._lock:
            return bool(run_id and self._remote_end and self._remote_run == run_id)

    def route_takeover(self, run_id: str, ticket: str, local: bool) -> bool:
        """Only the local studio can recall this exact ticket. Keep the workflow parked."""
        with self._lock:
            handle = self._active_runs.get(run_id)
            current = handle.approval_takeover if handle else None
            if (not current or current["id"] != ticket or current.get("approval_type") != "remote_takeover"
                    or handle.stop_event.is_set()):
                return False
            current["local"] = local
            if local and self._remote_run == run_id and self._remote_end:
                self._remote_end()
            handle.refresh_hud(detail="正在电脑上处理" if local else "等待手机处理")
        broadcaster.emit("remote_changed", {"run_id": run_id})
        return True

    def finish_takeover(self, handle: ActiveRunHandle) -> bool:
        """Prevent new claims while the workflow performs its final observation."""
        from app.core.remote import access

        with self._lock:
            if not handle.approval_takeover or handle.stop_event.is_set():
                return False
            if self._remote_run == handle.run_id and not access.finish_takeover():
                return False
            handle.approval_takeover = None
        deadline = time.monotonic() + 4
        while self.is_remote_connected_for(handle.run_id):
            handle.check_stop()
            if time.monotonic() >= deadline:
                raise StopRequestedError("手机控制尚未释放，已停止流程")
            time.sleep(.04)
        return True

    def disconnect_remote_for(self, run_id: str) -> None:
        end: Optional[Callable[[], None]] = None
        with self._lock:
            if run_id and self._remote_run == run_id and self._remote_end:
                end = self._remote_end
        if end:
            try:
                end()
            except Exception:
                pass

    def release_remote(self, end: Callable[[], None]) -> None:
        with self._lock:
            # Each lookup of access.disconnect creates a new bound method.
            # Equality matches the same function on the same receiver.
            if self._remote_end == end:
                handle = self._active_runs.get(self._remote_run)
                self._remote_end, self._remote_run = None, ""
                ticket = handle.approval_takeover if handle else None
                if ticket:
                    ticket["connected"] = False
                    handle.refresh_hud(detail="正在电脑上处理" if ticket.get("local") else "等待手机处理")
                self._dispatch_next_locked()

    def request_recheck(self, run_id: str, ticket: str, retry: bool) -> bool:
        with self._lock:
            h = self._active_runs.get(run_id)
            if (not h or not h.assistance or h.assistance["id"] != ticket or self._remote_end
                    or h.assistance["retry"] != retry or h.assist_check.is_set()):
                return False
            h.assist_check.set()
            return True

    def request_assist(self, run_id: str) -> bool:
        with self._lock:
            h = self._active_runs.get(run_id)
            if not h or self._desktop_run_id != run_id or h.paused_reason or h.stop_event.is_set():
                return False
            h.manual_assist = True
            return True

    def _max_bg_workers(self) -> int:
        try:
            return max(1, min(16, int(db.get_global_config().max_background_workers or 4)))
        except Exception:
            return 4

    def queue_snapshot(self) -> dict[str, Any]:
        with self._lock:
            now = time.time()
            desktop_run = self._active_runs.get(self._desktop_run_id) if self._desktop_run_id else None
            queued_all = sorted(
                self._desktop_queue + self._background_queue,
                key=lambda j: (0 if j.lane == "exclusive_desktop" else 1, j.priority, j.seq),
            )
            return {
                "desktop_busy": self._desktop_busy_locked(),
                "desktop_run_id": self._desktop_run_id,
                "desktop_workflow_name": desktop_run.workflow_name if desktop_run else "",
                "background_running": len(self._background_run_ids),
                "max_background_workers": self._max_bg_workers(),
                "queued_count": len(queued_all),
                "queued": [
                    {
                        "run_id": j.run_id,
                        "workflow_id": j.workflow.id,
                        "workflow_name": j.workflow.name,
                        "version_id": j.version_id, "version_number": j.version_number,
                        "lane": j.lane,
                        "priority": j.priority,
                        "trigger_type": j.trigger_type,
                        "wait_sec": round(now - j.enqueued_at, 1),
                    }
                    for j in queued_all
                ],
            }

    def run_progress(self, run_id: str) -> dict[str, Any]:
        """One live handle, without taking a snapshot of all other workers."""
        with self._lock:
            handle = self._active_runs.get(run_id)
            if not handle:
                return {}
            progress = handle.step_progress()
            # Only this run's ownership is public. Never infer pointer activity
            # from the workflow name, chat content or another worker's queue.
            progress["desktop_control"] = (
                self._desktop_run_id == run_id and not self._remote_end and not self._recording
                and not handle.takeover_record_requested and not handle.approval_takeover
                and not handle.stop_event.is_set() and not progress["paused"]
                and not progress["paused_reason"]
            )
            return progress

    def active_runs_info(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {
                    "run_id": h.run_id,
                    "workflow_id": h.workflow_id,
                    "workflow_name": display_text(h.workflow_name),
                    "version_id": h.version_id, "version_number": h.version_number,
                    "lane": self._run_lanes.get(h.run_id, "exclusive_desktop"),
                    **h.step_progress(),
                    "debug_mode": h.debug_mode,
                    "step_states": h.step_states,
                    "variables": h.live_vars,
                    "elapsed_sec": round(time.time() - h.started_at, 1),
                }
                for h in self._active_runs.values()
            ]

    def is_workflow_running(self, workflow_id: str) -> bool:
        with self._lock:
            if any(h.workflow_id == workflow_id for h in self._active_runs.values()):
                return True
            if any(j.workflow.id == workflow_id for j in self._desktop_queue):
                return True
            if any(j.workflow.id == workflow_id for j in self._background_queue):
                return True
            return False

    def is_desktop_busy(self) -> bool:
        with self._lock:
            return self._desktop_busy_locked()

    def _get(self, run_id: str) -> Optional[ActiveRunHandle]:
        with self._lock:
            return self._active_runs.get(run_id)

    def cancel_queued(self, run_id: str) -> bool:
        with self._lock:
            for q in (self._desktop_queue, self._background_queue):
                for idx, j in enumerate(q):
                    if j.run_id == run_id:
                        q.pop(idx)
                        db.add_run_log(run_id, "warn", "排队中的任务已被手动取消")
                        db.update_run(run_id, status="stopped", finished_at=utc_now_iso(), error_message="排队阶段被取消")
                        broadcaster.emit("queue_updated", self.queue_snapshot())
                        broadcaster.emit("run_finished", {"run_id": run_id, "workflow_id": j.workflow.id, "status": "stopped", "duration_ms": 0})
                        return True
        return False

    def boost_queued(self, run_id: str) -> bool:
        with self._lock:
            for q in (self._desktop_queue, self._background_queue):
                for j in q:
                    if j.run_id == run_id:
                        j.priority = 1
                        j.seq = -int(time.time() * 1000)
                        q.sort(key=lambda x: (x.priority, x.seq))
                        broadcaster.emit("queue_updated", self.queue_snapshot())
                        return True
        return False

    def stop_run(self, run_id: str) -> bool:
        if self.cancel_queued(run_id):
            return True
        h = self._get(run_id)
        if h:
            h.stop()
            with self._lock:
                if self._remote_run == run_id and self._remote_end:
                    self._remote_end()
            return True
        return False

    def pause_run(self, run_id: str) -> bool:
        h = self._get(run_id)
        if h and not h.paused_reason:
            h.pause()
            return True
        return False

    def resume_run(self, run_id: str) -> bool:
        h = self._get(run_id)
        if h and h.paused_reason not in ("error", "approval", "assistance"):
            h.resume()
            return True
        return False

    def step_over_run(self, run_id: str) -> bool:
        h = self._get(run_id)
        if h and h.paused_reason not in ("error", "approval", "assistance"):
            h.step_over()
            return True
        return False

    def retry_step_run(self, run_id: str) -> bool:
        h = self._get(run_id)
        if h and h.paused_reason == "error":
            h.retry_current()
            return True
        return False

    def skip_step_run(self, run_id: str) -> bool:
        h = self._get(run_id)
        if h and h.paused_reason in ("error", "breakpoint", "step_over"):
            h.skip_current()
            return True
        return False

    def takeover_record_run(self, run_id: str) -> bool:
        h = self._get(run_id)
        if h and not h.assistance and not h.version_id:
            return h.request_takeover_record()
        return False

    def restore_studio_for_run(self, run_id: str) -> bool:
        h = self._get(run_id)
        if h:
            h.restore_studio()
            return True
        restore_studio_windows()
        return True

    def stop_all(self) -> int:
        from app.core.remote import access
        with self._lock:
            try:
                access.revoke()
            except OSError:
                import logging
                logging.getLogger(__name__).exception("无法删除本机绑定文件，请检查目录权限")
            count = len(self._active_runs) + len(self._desktop_queue) + len(self._background_queue)
            for h in self._active_runs.values():
                h.stop()
            for evt in list(self._ephemeral_stops):
                evt.set()
            for q in (self._desktop_queue, self._background_queue):
                while q:
                    j = q.pop(0)
                    db.update_run(j.run_id, status="stopped", finished_at=utc_now_iso(), error_message="全局急停清空队列")
                    broadcaster.emit("run_finished", {"run_id": j.run_id, "workflow_id": j.workflow.id, "status": "stopped", "duration_ms": 0})
            broadcaster.emit("queue_updated", self.queue_snapshot())
            return count

    def _launch_job_locked(self, job: QueuedJob) -> None:
        handle = ActiveRunHandle(
            job.run_id,
            job.workflow.id,
            job.workflow.name,
            failsafe_corner=job.workflow.settings.failsafe_corner,
            debug_mode=job.debug_mode,
            pause_on_error=job.pause_on_error or job.debug_mode,
        )
        if job.recovered or (job.scheduled and job.version_id):
            if not db.dispatch_queued_schedule(job.run_id, recovered=job.recovered):
                run = db.get_run_status(job.run_id)
                if run and run["status"] in ("failed", "stopped"):
                    broadcaster.emit("run_finished", {"run_id": job.run_id, "workflow_id": job.workflow.id,
                                                      "status": run["status"], "error_message": run["error_message"]})
                return
        elif not db.dispatch_queued_run(job.run_id):
            return
        handle.version_id = job.version_id
        handle.version_number = job.version_number
        handle.frozen_workflows = job.frozen_workflows
        handle.live_vars = dict(job.merged_vars)
        self._active_runs[job.run_id] = handle
        self._run_lanes[job.run_id] = job.lane
        if job.lane == "exclusive_desktop":
            self._desktop_run_id = job.run_id
        else:
            self._background_run_ids.add(job.run_id)
        try:
            threading.Thread(
                target=self._worker_entry, args=(handle, job), daemon=True,
                name=f"AutoForgeRun-{job.run_id}",
            ).start()
        except Exception:
            self._release_job_locked(job.run_id)
            self._fail_worker(job, "无法启动执行线程，任务已中止")

    def _release_job_locked(self, run_id: str) -> None:
        self._active_runs.pop(run_id, None)
        self._run_lanes.pop(run_id, None)
        if self._desktop_run_id == run_id:
            self._desktop_run_id = None
        self._background_run_ids.discard(run_id)

    @staticmethod
    def _fail_worker(job: QueuedJob, reason: str) -> None:
        logging.exception("Worker %s failed", job.run_id)
        db.update_run(job.run_id, status="failed", finished_at=utc_now_iso(), error_message=reason)
        broadcaster.emit("run_finished", {"run_id": job.run_id, "workflow_id": job.workflow.id,
                                          "status": "failed", "error_message": reason})

    def _worker_entry(self, handle: ActiveRunHandle, job: QueuedJob) -> None:
        try:
            self._run_worker(handle, job.workflow, job.merged_vars, job.step_ids, job.start_from_step_id,
                             job.stop_after_step_id, job.then_record, job.record_options)
        except Exception:
            # Initialization or teardown failed outside the normal step error handler.
            self._fail_worker(job, "执行进程异常，请核对已执行的操作")
            db.recover_pool_claims(run_id=job.run_id)
        finally:
            with self._lock:
                self._release_job_locked(job.run_id)
                self._dispatch_next_locked()

    def _dispatch_next_locked(self) -> None:
        if self._closing:
            self._close_if_idle_locked()
            return
        while self._desktop_queue and not self._desktop_busy_locked():
            self._desktop_queue.sort(key=lambda j: (j.priority, j.seq))
            nxt = self._desktop_queue.pop(0)
            db.add_run_log(nxt.run_id, "info", "桌面执行资源已释放，准备派发排队任务")
            self._launch_job_locked(nxt)
        max_bg = self._max_bg_workers()
        while len(self._background_run_ids) < max_bg and self._background_queue:
            self._background_queue.sort(key=lambda j: (j.priority, j.seq))
            nxt = self._background_queue.pop(0)
            db.add_run_log(nxt.run_id, "info", "后台并发槽位已释放，准备派发排队任务")
            self._launch_job_locked(nxt)
        broadcaster.emit("queue_updated", self.queue_snapshot())

    def start_workflow_async(
        self,
        workflow: Workflow,
        override_vars: Optional[dict[str, Any]] = None,
        step_ids: Optional[list[str]] = None,
        trigger_type: str = "manual",
        debug_mode: bool = False,
        pause_on_error: bool = False,
        start_from_step_id: Optional[str] = None,
        stop_after_step_id: Optional[str] = None,
        then_record: bool = False,
        record_options: Optional[dict[str, Any]] = None,
        priority: Optional[int] = None,
        on_conflict: Optional[str] = None,
        schedule_occurrence: tuple[str, str, str, str] | None = None,
        schedule_allow_late: bool = False,
        version_id: str = "",
        frozen_workflows: dict[str, Workflow] | None = None,
    ) -> str:
        version_number = None
        if version_id:
            if then_record or debug_mode or step_ids or start_from_step_id or stop_after_step_id:
                raise ValueError("发布版本仅支持完整运行，请在草稿中调试或续录")
            if frozen_workflows is None:
                frozen_workflows = db.get_workflow_bundle(workflow.id, version_id)
            if workflow.id not in frozen_workflows:
                raise ValueError("发布版本缺少主流程")
            workflow = frozen_workflows[workflow.id]
            version_number = db.get_workflow_version_number(workflow.id, version_id)
        elif frozen_workflows is not None:
            raise ValueError("冻结的流程缺少发布版本 ID")
        global_vars, _ = db.get_all_vars_and_secrets()
        merged_vars = {**global_vars, **(workflow.variables or {}), **(override_vars or {})}
        unified_steps = self._resolve_unified_steps(workflow)
        total = len(unified_steps) if unified_steps else (1 if (workflow.script_code or "").strip() else 0)
        lane = "exclusive_desktop" if then_record else classify_workflow_concurrency(workflow, resolved_steps=unified_steps)
        prio = int(priority if priority is not None else getattr(workflow.settings, "priority", 5))
        conflict_policy = on_conflict or getattr(workflow.settings, "on_conflict", "queue")

        with self._lock:
            if self._closing:
                raise RuntimeError("服务正在关闭，已暂停接收运行请求")
            desktop_busy = lane == "exclusive_desktop" and self._desktop_busy_locked()
            bg_busy = lane == "parallel_background" and len(self._background_run_ids) >= self._max_bg_workers()

            reason = ""
            if (desktop_busy or bg_busy) and conflict_policy == "skip":
                holder = self._active_runs.get(self._desktop_run_id) if self._desktop_run_id else None
                reason = (f"跳过执行：桌面键鼠正被「{holder.workflow_name if holder else '其他任务'}」独占"
                          if desktop_busy else "跳过执行：后台并发槽位已满")
            if schedule_occurrence:
                run_id = db.create_scheduled_run(
                    *schedule_occurrence, workflow.id, workflow.name, trigger_type, total, merged_vars,
                    overlapping=self.is_workflow_running(workflow.id), conflict_reason=reason,
                    expected_version_id=version_id, expected_version_number=version_number,
                    allow_late=schedule_allow_late,
                )
                if not run_id:
                    return ""
            else:
                run_id = db.create_run(workflow.id, workflow.name, trigger_type, total, merged_vars, queued=True,
                                       version_id=version_id, version_number=version_number)
                if reason:
                    db.add_run_log(run_id, "warn", reason)
                    db.update_run(run_id, status="stopped", finished_at=utc_now_iso(), error_message=reason)
                    broadcaster.emit("toast", {"level": "warn", "message": f"「{workflow.name}」{reason}"})
                    return run_id

            self._enqueue_seq += 1
            job = QueuedJob(
                run_id=run_id,
                workflow=workflow,
                lane=lane,
                priority=prio,
                seq=self._enqueue_seq,
                trigger_type=trigger_type,
                merged_vars=merged_vars,
                step_ids=step_ids,
                debug_mode=debug_mode,
                pause_on_error=pause_on_error,
                start_from_step_id=start_from_step_id,
                stop_after_step_id=stop_after_step_id,
                then_record=then_record,
                record_options=record_options or {},
                version_id=version_id, version_number=version_number, frozen_workflows=frozen_workflows,
                scheduled=schedule_occurrence is not None,
            )

            if not desktop_busy and not bg_busy:
                self._launch_job_locked(job)
                broadcaster.emit("queue_updated", self.queue_snapshot())
            else:
                target_q = self._desktop_queue if lane == "exclusive_desktop" else self._background_queue
                target_q.append(job)
                target_q.sort(key=lambda j: (j.priority, j.seq))
                pos = target_q.index(job) + 1
                holder = self._active_runs.get(self._desktop_run_id) if self._desktop_run_id else None
                wait_msg = (
                    f"防撞车保护：桌面正由「{holder.workflow_name if holder else '前置任务'}」占用，已自动进入执行队列第 {pos} 位（优先级 P{job.priority}）"
                    if lane == "exclusive_desktop"
                    else f"后台并发槽位已满，已进入后台队列第 {pos} 位（优先级 P{job.priority}）"
                )
                db.update_run(run_id, current_step=f"排队中（第 {pos} 位）")
                db.add_run_log(run_id, "warn", wait_msg)
                broadcaster.emit("queue_updated", self.queue_snapshot())
                broadcaster.emit("toast", {"level": "info", "message": f"⏳ 「{workflow.name}」已加入排队（第 {pos} 位），前序完成后自动接力"})
        return run_id

    def test_single_step(self, step: WorkflowStep, variables: dict[str, Any], settings: WorkflowSettings) -> dict[str, Any]:
        with self._lock:
            if self._closing:
                return {"ok": False, "error": "服务正在关闭"}
            if self._remote_end:
                return {"ok": False, "error": "请先结束远程控制"}
            if self._desktop_busy_locked():
                return {"ok": False, "error": "电脑正在执行桌面任务、试跑或录制，请稍后重试"}
            self._testing += 1
        try:
            return self._test_single_step(step, variables, settings)
        finally:
            with self._lock:
                self._testing -= 1
                self._dispatch_next_locked()

    def _test_single_step(self, step: WorkflowStep, variables: dict[str, Any], settings: WorkflowSettings) -> dict[str, Any]:
        global_vars, secrets_map = db.get_all_vars_and_secrets()
        merged = {**global_vars, **variables}
        logs: list[dict[str, str]] = []

        def _log(msg: str, level: str = "info") -> None:
            logs.append({"level": level, "message": msg})

        dummy_stop = lambda: None
        inp = InputEngine(human_like=settings.human_like, mouse_speed=settings.mouse_speed, stop_checker=dummy_stop)
        vis = VisionEngine(input_engine=inp, stop_checker=dummy_stop)
        uia = UIAEngine()
        web = WebSession(
            default_mode=settings.browser_mode,
            default_cdp_url=settings.cdp_url,
            default_channel=settings.browser_channel,
            default_headless=settings.headless,
            stop_checker=dummy_stop,
            human_level=settings.human_level,
            stealth_level=settings.stealth_level,
            human_like=settings.human_like,
            mouse_speed=settings.mouse_speed,
        )
        ai = AIBridge(token_budget=int(getattr(settings, "ai_token_budget", 0) or 0))
        ctx = ExecutionContext(
            "debug_step", merged, secrets_map, inp, vis, uia, web, ai, _log, dummy_stop,
            reserve_web_action=lambda: self._reserve_web_action(ctx, settings),
        )
        t0 = time.perf_counter()
        try:
            self._check_screen(step, ctx, settings, None, before=True)
            res = self._execute_step_core(step, ctx, settings, handle=None, depth=0)
            web.check_access(flush=True, stop_text=settings.web_stop_text)
            self._check_screen(step, ctx, settings, None)
            ctx.pool.close_claims()
            if ctx.pool.review_count:
                raise RuntimeError(f"试跑有 {ctx.pool.review_count} 行待核对，请到数据中心确认")
            return {
                "ok": True,
                "duration_ms": int((time.perf_counter() - t0) * 1000),
                "result": res,
                "variables": merged,
                "logs": logs,
            }
        except Exception as e:
            return {
                "ok": False,
                "duration_ms": int((time.perf_counter() - t0) * 1000),
                "error": str(e),
                "traceback": traceback.format_exc(),
                "variables": merged,
                "logs": logs,
            }
        finally:
            try:
                ctx.pool.close_claims()
            finally:
                web.close()
                if ctx.pool.claim_count:
                    broadcaster.emit("pool_updated", {})

    def run_ephemeral_agent(
        self,
        *,
        goal: str,
        scope: str = "auto",
        url: str = "",
        window_title: str = "",
        max_steps: int = 10,
        vision_mode: str = "structure_first",
        silent_desktop: bool = True,
        headless: bool = False,
        parallel_background: bool = False,
        enforce_safety_gate: bool = False,
        stream: Any = None,
        on_action: Optional[Callable[[dict[str, Any]], None]] = None,
        ai_bridge: Optional[AIBridge] = None,
    ) -> dict[str, Any]:
        """Run a one-off conversational agent task under desktop/stop coordination without persisting a workflow."""
        from app.core.ai_agent import run_bounded_agent
        from app.core.streaming_copilot import copilot_hub
        from app.engine.action_contract import ContractAssessment, safety_gate_broker

        scope_norm = str(scope or "auto").strip().lower()
        needs_desktop = not (scope_norm == "web" and headless) and not parallel_background
        stop_evt = threading.Event()
        with self._lock:
            if self._closing:
                raise RuntimeError("服务正在关闭，无法启动即时任务")
            if needs_desktop:
                if self._remote_end:
                    raise RuntimeError("电脑正在远程协助中，请先结束远程控制")
                if self._desktop_busy_locked():
                    raise RuntimeError("电脑正在执行桌面任务、试跑或录制，请稍后重试")
                self._testing += 1
            self._ephemeral_stops.add(stop_evt)

        def _check_stop() -> None:
            if self._closing or stop_evt.is_set():
                raise StopRequestedError("即时任务已被停止")
            if stream is not None:
                try:
                    stream.check()
                except Exception as exc:
                    raise StopRequestedError("请求已取消") from exc

        cfg = db.get_global_config()
        global_vars, secrets_map = db.get_all_vars_and_secrets()
        logs: list[dict[str, str]] = []
        inp = InputEngine(human_like=cfg.default_human_like, mouse_speed=cfg.default_mouse_speed, stop_checker=_check_stop)
        vis = VisionEngine(input_engine=inp, stop_checker=_check_stop)
        uia = UIAEngine(stop_checker=_check_stop)
        web = WebSession(
            default_mode="persistent" if headless else "cdp",
            default_cdp_url=cfg.default_cdp_url or "http://127.0.0.1:9222",
            default_headless=headless,
            stop_checker=_check_stop,
            human_like=cfg.default_human_like,
            mouse_speed=cfg.default_mouse_speed,
        )
        ai = ai_bridge or AIBridge()
        ctx = ExecutionContext(
            f"ephemeral_{secrets.token_hex(4)}",
            dict(global_vars),
            secrets_map,
            inp,
            vis,
            uia,
            web,
            ai,
            lambda m, lvl="info": logs.append({"level": lvl, "message": m}),
            _check_stop,
        )
        try:
            clean_url = str(url or "").strip()
            cdp_addr = cfg.default_cdp_url or "http://127.0.0.1:9222"
            if clean_url:
                if scope_norm == "auto":
                    scope_norm = "web"
                ctx.web.connect(mode="persistent" if headless else "cdp", cdp_url=cdp_addr, headless=headless)
                ctx.web.goto(clean_url)
            elif scope_norm == "web" and getattr(ctx.web, "_page", None) is None:
                ctx.web.connect(mode="persistent" if headless else "cdp", cdp_url=cdp_addr, headless=headless)
            elif (
                scope_norm == "auto"
                and not window_title
                and getattr(ctx.web, "_page", None) is None
                and re.search(r"https?://|网页|浏览器|标签页|网站|当前页|chrome|edge", goal, re.IGNORECASE)
            ):
                from app.core.web_engine import check_cdp_status
                if check_cdp_status(cdp_addr).get("connected"):
                    scope_norm = "web"
                    ctx.web.connect(mode="cdp", cdp_url=cdp_addr, headless=False)

            def _gate_cb(assessment: ContractAssessment) -> tuple[bool, str]:
                return safety_gate_broker.request_confirmation(
                    assessment,
                    timeout_sec=120.0,
                    stop_checker=_check_stop,
                )

            def _ghost_cb(gx: int, gy: int, summary: str) -> None:
                copilot_hub._update_ghost(
                    active=True,
                    x=gx,
                    y=gy,
                    label=summary,
                    window_title=window_title,
                )

            res = run_bounded_agent(
                ctx,
                goal=goal,
                scope=scope_norm,
                max_steps=max_steps,
                allow_human_fallback=not headless,
                allow_pool_access=True,
                use_skill_cache=True,
                vision_mode=vision_mode,
                silent_desktop=silent_desktop,
                prefer_background=bool(silent_desktop and not window_title),
                window_title=window_title,
                log_fn=lambda m, lvl: logs.append({"level": lvl, "message": m}),
                on_action=on_action,
                safety_gate=_gate_cb if enforce_safety_gate else None,
                ghost_cursor_cb=_ghost_cb if silent_desktop else None,
            )
            return {**res, "logs": logs[-20:]}
        finally:
            if silent_desktop:
                copilot_hub._update_ghost(active=False)
            try:
                web.close()
            finally:
                with self._lock:
                    self._ephemeral_stops.discard(stop_evt)
                    if needs_desktop:
                        self._testing -= 1
                        self._dispatch_next_locked()

    def _run_worker(
        self,
        handle: ActiveRunHandle,
        workflow: Workflow,
        variables: dict[str, Any],
        step_ids: Optional[list[str]],
        start_from_step_id: Optional[str],
        stop_after_step_id: Optional[str],
        then_record: bool,
        record_options: dict[str, Any],
    ) -> None:
        run_id = handle.run_id
        settings = workflow.settings
        global_vars, secrets_map = db.get_all_vars_and_secrets()
        t0 = time.perf_counter()

        def emit_log(msg: str, level: str = "info", step_id: Optional[str] = None, step_name: Optional[str] = None) -> None:
            entry = db.add_run_log(run_id, level, msg, step_id=step_id, step_name=step_name)
            broadcaster.emit("run_log", entry)

        broadcaster.emit(
            "run_started",
            {
                "run_id": run_id,
                "workflow_id": workflow.id,
                "workflow_name": workflow.name,
                "version_id": handle.version_id, "version_number": handle.version_number,
                "mode": workflow.mode,
                "debug_mode": handle.debug_mode,
                "then_record": then_record,
            },
        )
        mode_desc = "断点调试" if handle.debug_mode else ("衔接录制前置回放" if then_record else "正常执行")
        version_label = f" · 已发布 v{handle.version_number}" if handle.version_id else ""
        emit_log(f"开始{mode_desc}「{workflow.name}」{version_label}")

        is_desktop_lane = self._run_lanes.get(run_id, "exclusive_desktop") == "exclusive_desktop"
        # Check if first step intentionally targets a browser tab inside the Runfold window
        first_enabled = next((s for s in (workflow.steps or []) if s.enabled), None)
        first_uses_studio_host = bool(
            first_enabled and (first_enabled.params or {}).get("allow_studio_host")
        )
        if is_desktop_lane:
            # Auto-minimize Studio window into sleek Top-Center Floating Debug Pill so target apps are unobstructed!
            if not first_uses_studio_host:
                handle.minimized_studio_hwnds = minimize_studio_windows()
                if handle.minimized_studio_hwnds:
                    time.sleep(0.18)
            if settings.show_hud or handle.debug_mode:
                handle.hud = RuntimeHUDProcess(workflow.name, f"http://127.0.0.1:{SERVER_PORT}", run_id)
            # Arm physical human intervention auto-breakpoint guard!
            handle.human_guard = HumanInterventionGuard(
                on_intervene=lambda _k, detail: handle.request_human_pause(detail),
                is_paused_fn=lambda: not handle.pause_event.is_set(),
            )
            handle.human_guard.start()
        elif settings.show_hud:
            handle.hud = RuntimeHUDProcess(workflow.name, f"http://127.0.0.1:{SERVER_PORT}", run_id)

        inp = InputEngine(human_like=settings.human_like, mouse_speed=settings.mouse_speed, stop_checker=handle.check_stop)
        vis = VisionEngine(input_engine=inp, stop_checker=handle.check_stop)
        uia = UIAEngine(stop_checker=handle.check_stop)
        web = WebSession(
            default_mode=settings.browser_mode,
            default_cdp_url=settings.cdp_url,
            default_channel=settings.browser_channel,
            default_headless=settings.headless,
            stop_checker=handle.check_stop,
            human_level=settings.human_level,
            stealth_level=settings.stealth_level,
            human_like=settings.human_like,
            mouse_speed=settings.mouse_speed,
        )
        ai = AIBridge(token_budget=int(getattr(settings, "ai_token_budget", 0) or 0))

        # A published run must never resolve a missing child against a mutable draft.
        resolve_workflow = (handle.frozen_workflows.get if handle.frozen_workflows is not None
                            else db.get_workflow)

        def _make_sub_caller(parent_ctx_holder: list[ExecutionContext], base_depth: int,
                             parent_settings: WorkflowSettings) -> Callable[..., dict[str, Any]]:
            def call_sub_workflow(sub_id: str, sub_vars: dict[str, Any], save_to: str = "") -> dict[str, Any]:
                parent_ctx = parent_ctx_holder[0]
                sub_wf = resolve_workflow(sub_id)
                if not sub_wf:
                    raise ValueError(f"找不到子流程: {sub_id}")

                cur_stack = list(getattr(parent_ctx, "_call_stack", []) or [])
                if sub_wf.id in cur_stack:
                    chain_names = []
                    for wid in cur_stack + [sub_wf.id]:
                        w_obj = resolve_workflow(wid)
                        chain_names.append(w_obj.name if w_obj else wid)
                    raise ValueError(f"检测到子流程循环调用：{' → '.join(chain_names)}")
                if len(cur_stack) >= MAX_WORKFLOW_DEPTH:
                    raise ValueError(f"子流程嵌套深度超过上限 ({MAX_WORKFLOW_DEPTH} 层)，已中止防死循环")

                emit_log(f"↳ 进入子流程「{sub_wf.name}」")
                # Snapshot outer loop counters so an inner loop inside the sub-workflow never clobbers outer counters!
                has_outer_loop_idx = "loop_index" in parent_ctx.vars
                outer_loop_idx = parent_ctx.vars.get("loop_index")
                has_outer_card_idx = "card_index" in parent_ctx.vars
                outer_card_idx = parent_ctx.vars.get("card_index")

                # Render passed sub_vars templates against live parent_ctx.vars
                rendered_sub_vars = render_template(sub_vars or {}, parent_ctx.vars, secrets_map)
                if not isinstance(rendered_sub_vars, dict):
                    rendered_sub_vars = {}

                declared_inputs = list(getattr(sub_wf, "inputs", None) or [])
                declared_outputs = list(getattr(sub_wf, "outputs", None) or [])
                has_contract = bool(declared_inputs or declared_outputs)

                if has_contract:
                    # 契约模式：只接收声明过的参数，与父流程变量彻底解耦
                    in_values, in_errors, in_extras = resolve_inputs(declared_inputs, rendered_sub_vars)
                    if in_errors:
                        raise ValueError(f"子流程「{sub_wf.name}」入参校验失败：{'；'.join(in_errors)}")
                    if in_extras:
                        emit_log(f"⚠ 子流程「{sub_wf.name}」未声明这些参数，已忽略：{', '.join(in_extras)}", "warn")
                    merged_sub = {
                        **(getattr(parent_ctx, "globals", None) or {}),
                        **(sub_wf.variables or {}),
                        **in_values,
                        "in": dict(in_values),
                    }
                else:
                    # 历史行为：子流程默认值 < 父流程实时变量 < 显式传入参数
                    merged_sub = {**(sub_wf.variables or {}), **parent_ctx.vars, **rendered_sub_vars}

                child_holder: list[ExecutionContext] = []
                child_depth = base_depth + 1
                child_settings = sub_wf.settings.with_parent_web_limits(parent_settings)
                sub_ctx = ExecutionContext(
                    run_id,
                    merged_sub,
                    secrets_map,
                    inp,
                    vis,
                    uia,
                    web,
                    ai,
                    lambda m, lvl="info": emit_log(m, lvl),
                    handle.check_stop,
                    _make_sub_caller(child_holder, child_depth, child_settings),
                    workflow_id=sub_wf.id,
                    workflow_name=sub_wf.name,
                    card_stack=parent_ctx._card_stack,
                    last_window_title=getattr(parent_ctx, "_last_window_title", ""),
                    call_stack=cur_stack + [sub_wf.id],
                    global_vars=getattr(parent_ctx, "globals", None),
                    reserve_web_action=lambda: self._reserve_web_action(sub_ctx, child_settings),
                )
                sub_ctx.pool = parent_ctx.pool
                sub_ctx._previous_entries = parent_ctx._previous_entries
                child_holder.append(sub_ctx)

                result_vars: dict[str, Any] = {}
                sub_steps = self._resolve_unified_steps(sub_wf)
                try:
                    if sub_steps:
                        self._run_steps_list(
                            sub_steps,
                            sub_ctx,
                            child_settings,
                            handle,
                            emit_log,
                            depth=child_depth,
                            workflow_id=sub_wf.id,
                        )
                    elif (sub_wf.script_code or "").strip():
                        self._exec_python_code(sub_wf.script_code, sub_ctx)
                except SkipRemainingError as sub_skip:
                    sub_ctx.pool.require_review()
                    # Isolate skip_remaining to the sub-workflow itself so enclosing loops continue cleanly!
                    emit_log(f"↳ 子流程「{sub_wf.name}」提前结束剩余步骤: {sub_skip}", "info")
                finally:
                    # Propagate produced variables & last active window back to parent context
                    parent_ctx._last_window_title = getattr(sub_ctx, "_last_window_title", "") or getattr(parent_ctx, "_last_window_title", "")
                    if has_contract:
                        # 契约模式：只回写声明过的输出，避免子流程内部变量污染父作用域
                        out_values, out_missing = collect_outputs(declared_outputs, sub_ctx.vars)
                        for mk in out_missing:
                            emit_log(f"⚠ 子流程「{sub_wf.name}」未产出声明的输出「{mk}」", "warn")
                        if save_to:
                            parent_ctx.vars[save_to] = out_values
                        else:
                            parent_ctx.vars.update(out_values)
                        result_vars = dict(out_values)
                    else:
                        for k, v in sub_ctx.vars.items():
                            if k in ("loop_index", "card_index"):
                                continue
                            parent_ctx.vars[k] = v
                        if has_outer_loop_idx:
                            parent_ctx.vars["loop_index"] = outer_loop_idx
                        else:
                            parent_ctx.vars.pop("loop_index", None)
                        if has_outer_card_idx:
                            parent_ctx.vars["card_index"] = outer_card_idx
                        else:
                            parent_ctx.vars.pop("card_index", None)
                        if save_to:
                            parent_ctx.vars[save_to] = dict(sub_ctx.vars)
                        result_vars = dict(sub_ctx.vars)

                emit_log(f"↵ 完成子流程「{sub_wf.name}」", "success")
                return result_vars

            return call_sub_workflow

        root_ctx_holder: list[ExecutionContext] = []
        ctx = ExecutionContext(
            run_id,
            variables,
            secrets_map,
            inp,
            vis,
            uia,
            web,
            ai,
            lambda m, lvl="info": emit_log(m, lvl),
            handle.check_stop,
            _make_sub_caller(root_ctx_holder, 0, settings),
            workflow_id=workflow.id,
            workflow_name=workflow.name,
            call_stack=[workflow.id],
            global_vars=global_vars,
            reserve_web_action=lambda: self._reserve_web_action(ctx, settings),
        )
        root_ctx_holder.append(ctx)

        handed_off = False

        def begin_recording(after: str, delay: float) -> None:
            nonlocal handed_off
            # A stop during the HUD transition must cancel the handoff too.
            if handle.stop_event.wait(delay):
                raise StopRequestedError("任务已停止，取消衔接录制")
            recorder.start(
                owner_run_id=run_id,
                record_delays=bool(record_options.get("record_delays", True)),
                min_delay_ms=int(record_options.get("min_delay_ms", 400)),
                delay_mode=str(record_options.get("delay_mode", "wait_step")),
                auto_window_activate=bool(record_options.get("auto_window_activate", True)),
                use_relative_coords=bool(record_options.get("use_relative_coords", False)),
                capture_thumbnails=bool(record_options.get("capture_thumbnails", True)),
                ignore_studio=True,
                target_workflow_id=workflow.id,
                insert_after_step_id=after,
            )
            handed_off = True
            from app.core.overlay_tools import toolbox_manager
            toolbox_manager.open_recorder_pill()

        status = "completed"
        err_msg: Optional[str] = None
        shot_file: Optional[str] = None
        completed_count = 0
        last_ran_step_id: Optional[str] = stop_after_step_id

        try:
            unified_steps = self._resolve_unified_steps(workflow)
            if not unified_steps and not step_ids and (workflow.script_code or "").strip():
                handle.step_index = handle.step_total = 1
                handle.current_step_name = "运行 Python 代码"
                handle.refresh_hud(reason="running")
                db.update_run(run_id, current_step="Python 代码")
                self._exec_python_code(workflow.script_code, ctx)
                completed_count = 1
            else:
                target_steps = list(unified_steps)
                if step_ids:
                    id_set = set(step_ids)
                    target_steps = [s for s in target_steps if s.id in id_set]
                    if not target_steps and len(step_ids) == 1:
                        nested = _find_step_by_id(unified_steps, step_ids[0])
                        if nested and nested.type == "human_approval" and nested.params.get("approval_type") == "remote_takeover":
                            target_steps = [nested]
                    if not target_steps:
                        raise ValueError("未找到指定的试跑步骤")
                if start_from_step_id:
                    idx = next((i for i, s in enumerate(target_steps) if s.id == start_from_step_id), 0)
                    target_steps = target_steps[idx:]
                    emit_log(f"从第 {idx + 1} 步「{target_steps[0].name if target_steps else ''}」开始执行")
                if stop_after_step_id:
                    idx = next((i for i, s in enumerate(target_steps) if s.id == stop_after_step_id), len(target_steps) - 1)
                    target_steps = target_steps[: idx + 1]
                    last_ran_step_id = target_steps[-1].id if target_steps else stop_after_step_id
                    emit_log(f"将在第 {len(target_steps)} 步「{target_steps[-1].name if target_steps else ''}」后停下")
                elif target_steps:
                    last_ran_step_id = target_steps[-1].id

                completed_count = self._run_steps_list(target_steps, ctx, settings, handle, emit_log, workflow_id=workflow.id)

            ctx.pool.close_claims()
            if ctx.pool.review_count:
                raise RuntimeError(f"本次执行有 {ctx.pool.review_count} 行待核对，请到数据中心确认")
            emit_log(f"前置/任务执行完成，总耗时 {int((time.perf_counter() - t0) * 1000)} ms", "success")

            # ★ Replay-Then-Record handoff!
            if then_record:
                try:
                    import winsound
                    winsound.Beep(880, 140)
                    winsound.Beep(1175, 180)
                except Exception:
                    pass
                emit_log("前置步骤已完整复现！正在开启衔接追加录制（按 ESC 结束录制并自动插入）...", "success")
                broadcaster.emit(
                    "replay_ready_for_record",
                    {
                        "workflow_id": workflow.id,
                        "insert_after_step_id": last_ran_step_id,
                        "completed_steps": completed_count,
                    },
                )
                # Close execution HUD before starting recorder pill
                if handle.hud:
                    handle.hud.close()
                    handle.hud = None
                begin_recording(last_ran_step_id, 0.35)
            # Keep persistent Playwright browser open while user records subsequent steps!
            if then_record and web._active_mode == "persistent":
                emit_log("保持浏览器窗口开启供衔接录制，结束录制 (ESC) 后将自动回收会话...", "info")
                while recorder.is_recording and not handle.stop_event.is_set():
                    time.sleep(0.25)
        except TakeoverRecordError:
            status = "stopped"
            err_msg = "人工接管并无缝进入续录模式"
            emit_log("已由人工接管，正在从当前步骤后自动衔接续录（按 ESC 完成并自动插入）...", "success")
            if handle.human_guard:
                handle.human_guard.stop()
                handle.human_guard = None
            if handle.hud:
                handle.hud.close()
                handle.hud = None
            after_id = handle.takeover_after_step_id or last_ran_step_id
            broadcaster.emit(
                "replay_ready_for_record",
                {
                    "workflow_id": workflow.id,
                    "insert_after_step_id": after_id,
                    "completed_steps": completed_count,
                },
            )
            try:
                begin_recording(after_id, 0.25)
            except StopRequestedError as exc:
                err_msg = str(exc)
                emit_log(err_msg, "warn")
        except SkipRemainingError as e:
            status = "completed"
            emit_log(f"提前结束当前流程: {e}", "warn")
        except StopRequestedError as e:
            status = "stopped"
            err_msg = str(e)
            emit_log(f"任务已停止: {e}", "warn")
        except Exception as e:
            status = "failed"
            err_msg = str(e)
            emit_log(f"执行出错: {e}", "error")
            emit_log(traceback.format_exc(), "error")
            if settings.screenshot_on_error:
                try:
                    cap = capture_to_file(filename=f"err_{run_id}.png")
                    shot_file = cap["filename"]
                    emit_log(f"已自动保存失败现场截图: {shot_file}", "warn")
                except Exception:
                    pass
        finally:
            ctx.pool.close_claims()
            if ctx.pool.claim_count:
                broadcaster.emit("pool_updated", {})
            if ctx.pool.review_count and status == "completed":
                status = "failed"
                err_msg = f"本次执行有 {ctx.pool.review_count} 行待核对，请到数据中心确认"
            if handle.human_guard:
                handle.human_guard.stop()
                handle.human_guard = None
            web.close()
            if handle.hud:
                handle.hud.close()
            if handle.minimized_studio_hwnds and not handed_off:
                restore_studio_windows(handle.minimized_studio_hwnds)
                handle.minimized_studio_hwnds = []
            dur_ms = int((time.perf_counter() - t0) * 1000)
            reported_tokens = getattr(ai, "reported_tokens", None)
            db.update_run(
                run_id,
                status=status,
                finished_at=utc_now_iso(),
                duration_ms=dur_ms,
                run_ai_tokens=reported_tokens if type(reported_tokens) is int else None,
                completed_steps=completed_count,
                error_message=err_msg,
                screenshot_path=shot_file,
                variables=ctx.vars,
            )
            db.update_workflow_last_run(workflow.id, status)
            broadcaster.emit(
                "run_finished",
                {
                    "run_id": run_id,
                    "workflow_id": workflow.id,
                    "status": status,
                    "duration_ms": dur_ms,
                    "run_ai_tokens": reported_tokens if type(reported_tokens) is int else None,
                    "ai_usage": ai.usage_summary(),
                    "error_message": err_msg,
                    "screenshot_path": shot_file,
                    "step_states": handle.step_states,
                },
            )
            if status == "failed":
                try:
                    cfg = db.get_global_config()
                    if getattr(cfg, "notify_on_run_failure", False) is True:
                        stored = db.get_run(run_id, include_logs=False) or {}
                        trigger_type = str(stored.get("trigger_type") or "") if isinstance(stored, dict) else ""
                        if not trigger_type.startswith("schedule"):
                            from app.core.notifications import send_webhook_notification
                            send_webhook_notification(
                                title=f"Runfold 流程执行失败：{workflow.name}",
                                body=f"运行 {run_id} 失败：{str(err_msg or '未知错误')[:500]}",
                                event="workflow_failed",
                                extra={
                                    "run_id": run_id,
                                    "workflow_id": workflow.id,
                                    "workflow_name": workflow.name,
                                    "trigger_type": trigger_type,
                                    "error": str(err_msg or "")[:500],
                                },
                                database=db,
                            )
                except Exception:
                    pass

    @staticmethod
    def _resolve_unified_steps(workflow: Workflow) -> list[WorkflowStep]:
        """Steps Flow and Code are one unified entity: always resolve executable steps seamlessly."""
        if workflow.steps:
            return list(workflow.steps)
        if (workflow.script_code or "").strip():
            ok, parsed, _, _ = python_to_steps(workflow.script_code, [])
            if ok and parsed:
                return parsed
        return []

    def _check_screen(self, step: WorkflowStep, ctx: ExecutionContext, settings: WorkflowSettings,
                      handle: Optional[ActiveRunHandle], *, before: bool = False, failed: bool = False) -> None:
        raw = step.params.get("completion_check")
        rules = settings.interruption_rules
        manual = bool(handle and handle.manual_assist)
        if not (rules or raw or failed or manual):
            return
        try:
            expected = ScreenCondition.model_validate(raw) if raw else None
            if expected and not expected.value.strip():
                raise ValueError("请填写步骤完成条件")
            if any(not rule.value.strip() for rule in rules):
                raise ValueError("请填写流程异常条件")
            timeout = max(0, min(120, int(raw.get("timeout_sec", 15)))) if raw else 0
            if before:
                expected = None
                if not rules and not manual:
                    return
        except (TypeError, ValueError) as exc:
            raise StopRequestedError("检查条件配置无效，请检查步骤和流程设置") from exc
        retry = failed and expected is None
        interval = .8 if any(r and r.kind == "screen_text" for r in [*rules, expected]) else .22
        deadline = time.monotonic() + timeout
        expires = None
        ticket = secrets.token_urlsafe(16)
        stable = 0
        try:
            while True:
                if handle:
                    handle.check_stop()
                ctx.web.check_access(flush=True, stop_text=settings.web_stop_text)
                try:
                    result = observe(ctx, rules, expected)
                except (WebAccessRestricted, StopRequestedError, TakeoverRecordError):
                    raise
                except Exception:
                    result = "unknown"
                now = time.monotonic()
                if expires is not None and now >= expires:
                    raise StopRequestedError("人工协助超时，未执行后续步骤")
                if result == "ready" and not ((manual or failed) and expires is None):
                    stable += 1
                    if stable >= 2 or (not expected and expires is None):
                        return
                    ctx.sleep(interval)
                    continue
                stable = 0
                if result == "pending" and now < deadline and not failed and not manual:
                    ctx.sleep(min(interval, deadline - now))
                    continue
                reason = {"blocked": "检测到需要处理的弹窗或提示", "pending": "尚未检测到步骤完成标记",
                          "unknown": "无法确认检测目标，请核对窗口和页面",
                          "ready": "手机申请接管，已停在步骤边界" if manual and not failed else "步骤执行异常"}[result]
                if not handle:
                    raise StopRequestedError(reason)
                first = expires is None
                if first:
                    expires = now + (settings.assist_timeout_sec or float("inf"))
                else:
                    # An acknowledgment delayed by a handover belongs only to
                    # the previous check, even if the same popup is still open.
                    ticket = secrets.token_urlsafe(16)
                with self._lock:
                    handle.manual_assist = False
                    handle.assist_check.clear()
                    handle.current_step_id, handle.current_step_name = step.id, display_text(step.name)
                    handle.paused_reason = "assistance"
                    handle.step_states[step.id] = {"status": "paused", "reason": "assistance"}
                    handle.assistance = {"id": ticket, "message": reason, "retry": retry, "manual": manual,
                                         "expires_at": time.time() + expires - now if settings.assist_timeout_sec else None}
                handle.refresh_hud(detail=reason)
                if first:
                    broadcaster.emit("assist_created", {"run_id": handle.run_id, "message": reason})
                    try:
                        approval_manager.notify_assistance(reason)
                    except Exception:
                        pass  # optional external notification must never cause a replay
                else:
                    broadcaster.emit("assist_changed", {"run_id": handle.run_id})
                # Keep the worker alive, but do not share the general debugger's resume event.
                while True:
                    checked = handle.assist_check.wait(.15)
                    handle.check_stop()
                    with self._lock:
                        if self._remote_run == handle.run_id and self._remote_end:
                            continue
                        # Only unanswered requests have a deadline. After a handoff
                        # allow a fresh response window even for a long session.
                        if settings.assist_timeout_sec and handle.assistance["expires_at"] is None:
                            expires = time.monotonic() + settings.assist_timeout_sec
                            handle.assistance["expires_at"] = time.time() + settings.assist_timeout_sec
                        if checked:
                            break
                        if time.monotonic() >= expires:
                            handle.assistance = None
                            handle.paused_reason = ""
                            raise StopRequestedError("人工协助超时，未执行后续步骤")
                    ctx.web.check_access(flush=True, stop_text=settings.web_stop_text)
                deadline = min(expires, time.monotonic() + 2)
        finally:
            if handle and handle.assistance and handle.assistance["id"] == ticket:
                with self._lock:
                    handle.assistance = None
                    handle.assist_check.clear()
                    handle.paused_reason = ""
                    if self._remote_run == handle.run_id and self._remote_end:
                        self._remote_end()
                if handle.human_guard:
                    handle.human_guard.arm_grace(.75)
                handle.refresh_hud()
                broadcaster.emit("assist_changed", {"run_id": handle.run_id})

    _RETRIGGERABLE_UI_TYPES = frozenset({
        "web_click", "web_scroll", "web_download", "window_activate", "mouse_click", "uia_click", "ocr_click", "image_click",
    })
    _COMMIT_ACTION_WORDS = (
        "发送", "提交", "支付", "付款", "确认支付", "删除", "清空", "注销", "下单", "购买", "转账",
        "submit", "send", "pay", "delete", "checkout", "purchase",
    )

    @classmethod
    def _is_safe_predecessor(
        cls,
        prev_info: Optional[dict[str, Any]],
        settings: WorkflowSettings,
        guarded: bool,
        *,
        explicit_retry_prev: bool = False,
    ) -> bool:
        if not prev_info or guarded or settings.assist_on_error:
            return False
        if not explicit_retry_prev and not getattr(settings, "step_coupling", True):
            return False
        if int(getattr(settings, "step_coupling_retries", 2) or 0) <= 0:
            return False
        prev_step: WorkflowStep = prev_info["step"]
        if prev_step.type not in cls._RETRIGGERABLE_UI_TYPES:
            return False
        prev_params = prev_step.params or {}
        if prev_params.get("completion_check"):
            return False
        if prev_step.type == "web_click":
            if prev_info.get("opened_new_tab") or prev_info.get("url_changed"):
                return False
        if not explicit_retry_prev and not prev_params.get("allow_retrigger"):
            hay = f"{prev_step.name or ''} {prev_params.get('selector', '')} {prev_params.get('query', '')}".lower()
            if any(word in hay for word in cls._COMMIT_ACTION_WORDS):
                return False
        return True

    @staticmethod
    def _current_web_url(ctx: ExecutionContext) -> str:
        web = getattr(ctx, "web", None)
        if not (isinstance(WebSession, type) and isinstance(web, WebSession)):
            return ""
        sync_fn = getattr(web, "sync_latest_page", None)
        if callable(sync_fn):
            try:
                sync_fn()
            except Exception:
                pass
        page = getattr(web, "_page", None)
        if page is None:
            return ""
        try:
            if page.is_closed():
                return ""
            u = page.url
            return u if isinstance(u, str) else ""
        except Exception:
            return ""

    @staticmethod
    def _probe_implicit_target_ready(step: WorkflowStep, ctx: ExecutionContext) -> Optional[bool]:
        """
        Zero-config implicit readiness probe for web-targeted steps.
        Returns True if the step's own target element is already visible, False if not yet visible,
        or None if this step has no implicit web target (or WebSession is not live).
        """
        web = getattr(ctx, "web", None)
        if not (isinstance(WebSession, type) and isinstance(web, WebSession)):
            return None
        sync_fn = getattr(web, "sync_latest_page", None)
        if callable(sync_fn):
            try:
                sync_fn()
            except Exception:
                pass
        page = getattr(web, "_page", None)
        if page is None:
            return None
        try:
            if page.is_closed():
                return None
        except Exception:
            return None

        p = render_template(step.params or {}, ctx.vars, ctx.secrets)
        if step.type == "loop_list":
            if str(p.get("source_mode") or "web_cards").strip() != "web_cards":
                return None
            sel = str(p.get("selector") or "").strip()
            if not sel:
                return None
            try:
                items = ctx.web.query_list_items(sel)
                return bool(items)
            except Exception:
                return None

        if step.type not in ("web_click", "web_input", "web_extract", "web_select", "web_upload_file", "web_download"):
            return None
        sel = str(p.get("selector") or "").strip()
        if not sel:
            return None
        cands = [str(c).strip() for c in (p.get("selector_candidates") or p.get("selectorCandidates") or []) if str(c).strip()]
        all_sels = [sel] + [c for c in cands if c != sel]
        card = ctx.current_card if p.get("within_current_card") else None
        p_sel = str(card.get("selector", "")) if card else ""
        p_idx = card.get("index") if card else None
        p_uid = str(card.get("uid", "")) if card else ""

        saw_real_count = False
        for s in all_sels:
            main, frames = ctx.web._scopes_for(page, s, p_sel, p_idx, parent_uid=p_uid)
            for base, _lbl, _raw in [main] + frames:
                try:
                    cnt = base.count()
                except Exception:
                    continue
                if isinstance(cnt, bool) or not isinstance(cnt, int):
                    continue
                saw_real_count = True
                if cnt <= 0:
                    continue
                vis, status = ctx.web._first_visible_with_status(base)
                if vis is not None and status == "visible":
                    return True
                if status == "unknown":
                    return None
        return False if saw_real_count else None

    def _ensure_step_precondition(
        self,
        step: WorkflowStep,
        prev_info: Optional[dict[str, Any]],
        ctx: ExecutionContext,
        settings: WorkflowSettings,
        handle: Optional[ActiveRunHandle],
        depth: int,
        emit_log: Callable[..., None],
        workflow_id: str,
        guarded: bool,
    ) -> None:
        """
        Enforce step-to-step causal coupling before executing `step`:
        1) Explicit `params.precondition`: must hold before running `step`; optionally backtracks to re-trigger `prev_step`.
        2) Zero-config implicit target readiness: when `prev_step` is a safe UI trigger and `step`'s own target is not
           yet visible, automatically backtracks to re-trigger `prev_step` so swallowed clicks / two-step drawers self-heal.
        """
        raw_pre = (step.params or {}).get("precondition")
        if raw_pre:
            try:
                pre_cond = ScreenCondition.model_validate(raw_pre)
                if not pre_cond.value.strip():
                    raise ValueError("请填写步骤前置条件")
                timeout_sec = max(0, min(120, int(raw_pre.get("timeout_sec", 8))))
                on_fail = str(raw_pre.get("on_fail") or "retry_prev").strip().lower()
            except (TypeError, ValueError) as exc:
                raise StopRequestedError("步骤前置条件配置无效，请检查步骤属性") from exc

            can_retry_prev = on_fail == "retry_prev" and self._is_safe_predecessor(
                prev_info, settings, guarded, explicit_retry_prev=True
            )
            max_backtracks = max(0, min(5, int(getattr(settings, "step_coupling_retries", 2) or 0))) if can_retry_prev else 0
            interval = 0.45 if pre_cond.kind == "screen_text" else 0.14
            overall_deadline = time.monotonic() + timeout_sec

            for backtrack_idx in range(max_backtracks + 1):
                if backtrack_idx < max_backtracks:
                    round_deadline = min(overall_deadline, time.monotonic() + min(2.2, max(0.4, timeout_sec / max(1, max_backtracks + 1))))
                else:
                    round_deadline = overall_deadline

                while True:
                    if handle:
                        handle.check_stop()
                    ctx.web.check_access(flush=True, stop_text=settings.web_stop_text)
                    res_state = observe(ctx, settings.interruption_rules, pre_cond)
                    if res_state == "blocked":
                        self._check_screen(step, ctx, settings, handle, before=True)
                        continue
                    if res_state == "ready":
                        if backtrack_idx > 0:
                            emit_log(
                                f"✓ 回溯重触发上一步后，当前步骤「{step.name}」前置条件已满足",
                                "success",
                                step.id,
                                step.name,
                            )
                        return
                    if time.monotonic() >= round_deadline:
                        break
                    ctx.sleep(min(interval, max(0.05, round_deadline - time.monotonic())))

                if backtrack_idx < max_backtracks and prev_info is not None:
                    prev_step: WorkflowStep = prev_info["step"]
                    emit_log(
                        f"↺ 步骤「{step.name}」前置条件（{pre_cond.kind}: {pre_cond.value[:24]}）未就绪，自动回溯补触发上一步「{prev_step.name}」(第 {backtrack_idx + 1}/{max_backtracks} 次)",
                        "warn",
                        step.id,
                        step.name,
                    )
                    u0 = self._current_web_url(ctx)
                    r_prev = self._execute_step_core(prev_step, ctx, settings, handle, depth, emit_log, workflow_id=workflow_id)
                    u1 = self._current_web_url(ctx)
                    prev_info["opened_new_tab"] = bool(isinstance(r_prev, dict) and r_prev.get("opened_new_tab"))
                    prev_info["url_changed"] = bool(u0 and u1 and u1 != u0)
                    if prev_info["opened_new_tab"] or prev_info["url_changed"]:
                        break

            if on_fail == "assist" and handle:
                emit_log(f"步骤「{step.name}」前置条件超时，已暂停等待远程协助确认", "warn", step.id, step.name)
                fake_step = step.model_copy(deep=True)
                fake_step.params = {**(step.params or {}), "completion_check": raw_pre}
                self._check_screen(fake_step, ctx, settings, handle, before=False)
                return
            raise RuntimeError(
                f"步骤「{step.name}」前置条件未满足（{pre_cond.kind}: {pre_cond.value}，等待 {timeout_sec}s 超时），已阻止盲目执行"
            )

        # Phase 2: Zero-config implicit causal coupling between safe UI predecessor and current web-targeted step
        if prev_info is not None:
            web = getattr(ctx, "web", None)
            sync_fn = getattr(web, "sync_latest_page", None)
            if callable(sync_fn):
                try:
                    sync_fn()
                except Exception:
                    pass
            prev_page = prev_info.get("page_after")
            cur_page = getattr(web, "_page", None) if web is not None else None
            if prev_page is not None and cur_page is not None and cur_page is not prev_page:
                prev_info["opened_new_tab"] = True
        if not self._is_safe_predecessor(prev_info, settings, guarded):
            return
        ready = self._probe_implicit_target_ready(step, ctx)
        if ready is not False:
            return

        max_backtracks = max(0, min(5, int(getattr(settings, "step_coupling_retries", 2) or 0)))
        wait_window_s = 1.8
        for backtrack_idx in range(max_backtracks + 1):
            poll_end = time.monotonic() + wait_window_s
            while time.monotonic() < poll_end:
                if handle:
                    handle.check_stop()
                ctx.sleep(0.12)
                if self._probe_implicit_target_ready(step, ctx) is not False:
                    if backtrack_idx > 0:
                        emit_log(
                            f"✓ 回溯补触发「{prev_info['step'].name}」后，当前步骤「{step.name}」目标已就绪",
                            "success",
                            step.id,
                            step.name,
                        )
                    return

            if backtrack_idx < max_backtracks and prev_info is not None:
                prev_step = prev_info["step"]
                emit_log(
                    f"↺ 步骤「{step.name}」目标尚未出现，自动回溯补触发上一步「{prev_step.name}」(第 {backtrack_idx + 1}/{max_backtracks} 次)",
                    "warn",
                    step.id,
                    step.name,
                )
                u0 = self._current_web_url(ctx)
                try:
                    r_prev = self._execute_step_core(prev_step, ctx, settings, handle, depth, emit_log, workflow_id=workflow_id)
                except (StopRequestedError, SkipRemainingError, TakeoverRecordError, WebAccessRestricted):
                    raise
                except Exception:
                    # Predecessor trigger may have vanished because the target actually just rendered — re-probe once!
                    if self._probe_implicit_target_ready(step, ctx) is True:
                        return
                    return
                u1 = self._current_web_url(ctx)
                prev_info["opened_new_tab"] = bool(isinstance(r_prev, dict) and r_prev.get("opened_new_tab"))
                prev_info["url_changed"] = bool(u0 and u1 and u1 != u0)
                if prev_info["opened_new_tab"] or prev_info["url_changed"]:
                    return

    def _run_steps_list(
        self,
        steps: list[WorkflowStep],
        ctx: ExecutionContext,
        settings: WorkflowSettings,
        handle: Optional[ActiveRunHandle],
        emit_log: Callable[..., None],
        depth: int = 0,
        workflow_id: str = "",
    ) -> int:
        completed = 0
        total = len(steps)
        pool = getattr(ctx, "pool", None)
        last_trigger: Optional[dict[str, Any]] = None
        for idx, step in enumerate(steps, 1):
            if handle:
                handle.check_stop()
            if not step.enabled:
                if handle:
                    handle.step_states[step.id] = {"status": "skipped"}
                emit_log(f"跳过已禁用步骤: {step.name}", "info", step.id, step.name)
                continue

            if handle:
                handle.step_hint = ""
                handle.waiting = False
                if depth == 0:
                    handle.step_index, handle.step_total = idx, total
                    handle.hud_context = ""
                else:
                    loop_path = " / ".join(str(frame.values["loop_index"] + 1)
                                           for frame in getattr(ctx, "_loop_frames", ())
                                           if isinstance(frame.values.get("loop_index"), int))
                    parts = [f"第 {loop_path} 轮" if loop_path else "", *handle.entry_path, f"子步骤 {idx}/{total}"]
                    handle.hud_context = "   ·   ".join(filter(None, parts))

            # Interactive Breakpoint or Step-Over Pause BEFORE running step!
            if handle and (step.breakpoint or handle.step_over_once):
                reason = "breakpoint" if step.breakpoint else "step_over"
                handle.step_over_once = False
                emit_log(f"⏸ 调试暂停于步骤「{step.name}」({reason}) — 可查看变量或修改步骤后继续/单步", "warn", step.id, step.name)
                action = handle.pause_and_wait_debug(reason, step.id, step.name, vars_snapshot=ctx.vars)
                if action == "skip":
                    if pool and pool.has_claim:
                        pool.require_review()
                    handle.step_states[step.id] = {"status": "skipped"}
                    emit_log(f"调试跳过步骤「{step.name}」", "warn", step.id, step.name)
                    continue

            # Retry loop supporting live step hot-reload on debug retry!
            live_step = step
            while True:
                if handle:
                    handle.check_stop()
                    handle.current_step_id = live_step.id
                    handle.current_step_name = display_text(live_step.name) or live_step.type
                    handle.step_states[live_step.id] = {"status": "running"}
                    if depth == 0:
                        db.update_run(handle.run_id, current_step=live_step.name, completed_steps=completed)
                    handle.step_hint = _wait_hint(live_step)
                    handle.live_vars = dict(ctx.vars)
                    handle.refresh_hud(reason="waiting" if handle.step_hint else "running", publish=False)
                    broadcaster.emit(
                        "step_started",
                        {
                            "run_id": handle.run_id,
                            "step_id": live_step.id,
                            "step_name": handle.current_step_name,
                            "index": idx,
                            "total": total,
                            **handle.step_progress(),
                            "variables": ctx.vars,
                        },
                    )

                if live_step.delay_before_ms > 0:
                    ctx.sleep(live_step.delay_before_ms / 1000.0)

                checked = bool(live_step.params.get("completion_check"))
                # Never implicitly repeat a child action or a wrapper that already claimed rows.
                prior_claims = getattr(pool, "claim_count", 0)
                guarded = getattr(pool, "has_claim", False) is True
                attempts = 1 if checked or settings.assist_on_error or guarded else max(1, int(live_step.retry_count) + 1)
                last_err: Optional[Exception] = None
                interrupted = False
                step_t0 = time.perf_counter()
                res: Any = None

                for attempt in range(1, attempts + 1):
                    try:
                        if handle:
                            handle.check_stop()
                        emit_log(
                            f"执行 [{live_step.type}] {live_step.name}" + (f" (第 {attempt}/{attempts} 次尝试)" if attempt > 1 else ""),
                            "info",
                            live_step.id,
                            live_step.name,
                        )
                        # Only smart waits inspect their successor. Never copy the remaining list.
                        next_enabled = None
                        if live_step.type == "wait":
                            next_enabled = next((steps[j] for j in range(idx, len(steps)) if steps[j].enabled), None)
                        ctx.web.check_access(stop_text=settings.web_stop_text)
                        self._check_screen(live_step, ctx, settings, handle, before=True)
                        self._ensure_step_precondition(
                            live_step,
                            last_trigger,
                            ctx,
                            settings,
                            handle,
                            depth,
                            emit_log,
                            workflow_id,
                            guarded,
                        )
                        url_before_step = self._current_web_url(ctx)
                        ai_bridge_ref = getattr(getattr(ctx, "ai", None), "_bridge", None)
                        raw_before = getattr(ai_bridge_ref, "_usage_total", 0) if ai_bridge_ref is not None else 0
                        ai_tok_before = raw_before if type(raw_before) is int else 0
                        try:
                            res = self._execute_step_core(
                                live_step,
                                ctx,
                                settings,
                                handle,
                                depth,
                                emit_log,
                                workflow_id=workflow_id,
                                next_step=next_enabled,
                            )
                        except RuntimeError as vanish_err:
                            # 鼠标移动到悬停菜单项途中若菜单收起（target_vanished_before_click），绝不误点底层；
                            # 自动回溯重触发安全前驱步骤（如重新悬停展开「筛选」）再重执行当前步！
                            if "target_vanished_before_click" in str(vanish_err) and self._is_safe_predecessor(
                                last_trigger, settings, guarded
                            ):
                                prev_s: WorkflowStep = last_trigger["step"]
                                emit_log(
                                    f"↺ 鼠标到位前浮层收起，已阻止误点底层；自动重触发「{prev_s.name}」后重试「{live_step.name}」",
                                    "warn",
                                    live_step.id,
                                    live_step.name,
                                )
                                self._execute_step_core(prev_s, ctx, settings, handle, depth, emit_log, workflow_id=workflow_id)
                                res = self._execute_step_core(
                                    live_step,
                                    ctx,
                                    settings,
                                    handle,
                                    depth,
                                    emit_log,
                                    workflow_id=workflow_id,
                                    next_step=next_enabled,
                                )
                            else:
                                raise
                        raw_after = getattr(ai_bridge_ref, "_usage_total", 0) if ai_bridge_ref is not None else 0
                        ai_tok_after = raw_after if type(raw_after) is int else 0
                        ai_tok_delta = max(0, ai_tok_after - ai_tok_before)
                        url_after_step = self._current_web_url(ctx)
                        ctx.web.check_access(
                            flush=live_step.type in ("web_goto", "web_click", "web_input", "web_select", "web_scroll", "web_extract", "web_upload_file", "web_download"),
                            stop_text=settings.web_stop_text,
                        )
                        self._check_screen(live_step, ctx, settings, handle)
                        if live_step.type in ("condition_if", "loop", "loop_list", "call_workflow", "human_approval", "web_goto", "web_switch_tab"):
                            last_trigger = None
                        elif live_step.type not in ("wait", "log_message", "set_var"):
                            last_trigger = {
                                "step": live_step,
                                "result": res,
                                "opened_new_tab": bool(isinstance(res, dict) and res.get("opened_new_tab")),
                                "url_changed": bool(url_before_step and url_after_step and url_after_step != url_before_step),
                                "page_after": getattr(ctx.web, "_page", None) if isinstance(WebSession, type) and isinstance(getattr(ctx, "web", None), WebSession) else None,
                            }
                        if guarded and isinstance(res, dict):
                            if ((live_step.type == "ai_agent" and (res.get("needs_review") or not res.get("success")))
                                    or (live_step.type == "http_request" and res.get("ok") is False)
                                    or (live_step.type == "human_approval" and res.get("approved") is False)
                                    or (live_step.type in ("loop", "loop_list") and res.get("failed_items"))):
                                pool.require_review()
                        last_err = None
                        step_ms = int((time.perf_counter() - step_t0) * 1000)
                        emit_log(f"✓ 完成「{live_step.name}」({step_ms}ms)", "success", live_step.id, live_step.name)
                        record_step_telemetry(
                            handle,
                            workflow_id,
                            live_step,
                            status="completed",
                            duration_ms=step_ms,
                            retry_count=attempt - 1,
                            result=res,
                            ai_tokens_delta=ai_tok_delta,
                        )
                        if handle:
                            handle.live_vars = dict(ctx.vars)
                            handle.step_states[live_step.id] = {"status": "ok", "duration_ms": step_ms}
                            broadcaster.emit(
                                "step_finished",
                                {
                                    "run_id": handle.run_id,
                                    "step_id": live_step.id,
                                    "status": "ok",
                                    "duration_ms": step_ms,
                                    "result": res,
                                    "variables": ctx.vars,
                                },
                            )
                        break
                    except (StopRequestedError, SkipRemainingError, TakeoverRecordError, _LoopContinueSignal, _LoopBreakSignal):
                        raise
                    except Exception as e:
                        last_err = e
                        try:
                            if not isinstance(e, WebAccessRestricted):
                                ctx.web.check_access(stop_text=settings.web_stop_text)
                        except WebAccessRestricted as restricted:
                            last_err = restricted
                        if isinstance(last_err, WebAccessRestricted):
                            break
                        if isinstance(e, AgentStepError) and e.result.get("needs_review"):
                            break
                        if handle and settings.interruption_rules and not checked and not settings.assist_on_error:
                            try:
                                interrupted = observe(ctx, settings.interruption_rules, None) != "ready"
                            except (WebAccessRestricted, StopRequestedError, TakeoverRecordError):
                                raise
                            except Exception:
                                interrupted = True
                            if interrupted:
                                break
                        if getattr(pool, "claim_count", 0) != prior_claims:
                            break
                        if attempt < attempts:
                            emit_log(f"步骤「{live_step.name}」失败，{live_step.retry_interval_ms}ms 后重试: {e}", "warn", live_step.id, live_step.name)
                            ctx.sleep(max(0.1, live_step.retry_interval_ms / 1000.0))

                if last_err is None:
                    break  # Step succeeded!

                if isinstance(last_err, WebAccessRestricted):
                    raise last_err
                if handle and (checked or settings.assist_on_error or interrupted) and live_step.type != "human_approval":
                    # A timeout may follow a successful submit. Do not implicitly replay it.
                    emit_log("执行结果待核对，已暂停自动重试", "warn", live_step.id, live_step.name)
                    self._check_screen(live_step, ctx, settings, handle, failed=True)
                    if not checked:
                        continue  # only an explicit retry request can take this path
                    handle.step_states[live_step.id] = {"status": "ok"}
                    broadcaster.emit("step_finished", {"run_id": handle.run_id, "step_id": live_step.id, "status": "ok"})
                    break

                # Step failed — handle debug pause_on_error first!
                fail_ms = int((time.perf_counter() - step_t0) * 1000)
                record_step_telemetry(
                    handle,
                    workflow_id,
                    live_step,
                    status="failed",
                    duration_ms=fail_ms,
                    retry_count=attempt - 1,
                    result=last_err.result if isinstance(last_err, AgentStepError) else None,
                    error_message=str(last_err),
                )
                if handle:
                    handle.step_states[live_step.id] = {"status": "error", "error": str(last_err)}
                    broadcaster.emit(
                        "step_finished",
                        {
                            "run_id": handle.run_id,
                            "step_id": live_step.id,
                            "status": "error",
                            "error": str(last_err),
                            "variables": ctx.vars,
                        },
                    )

                if handle and handle.pause_on_error and live_step.on_error == "fail":
                    emit_log(
                        f"⚠ 调试捕获错误「{live_step.name}」: {last_err} — 现场已冻结！可修改此步骤并保存后点「重试当前步」，或点「跳过/停止」",
                        "error",
                        live_step.id,
                        live_step.name,
                    )
                    action = handle.pause_and_wait_debug("error", live_step.id, live_step.name, error_msg=str(last_err), vars_snapshot=ctx.vars)
                    if action == "retry":
                        # Hot-reload latest saved step from SQLite so user's fix applies immediately!
                        if workflow_id and not getattr(handle, "version_id", ""):
                            fresh_wf = db.get_workflow(workflow_id)
                            if fresh_wf:
                                fresh_step = _find_step_by_id(fresh_wf.steps, live_step.id)
                                if fresh_step:
                                    live_step = fresh_step
                                    emit_log(f"已热加载最新保存的步骤配置「{live_step.name}」，重新尝试执行...", "info", live_step.id, live_step.name)
                        continue
                    elif action == "skip":
                        if guarded:
                            pool.require_review()
                        handle.step_states[live_step.id] = {"status": "skipped", "error": str(last_err)}
                        emit_log(f"已跳过出错步骤「{live_step.name}」继续后续步骤", "warn", live_step.id, live_step.name)
                        break
                    else:
                        raise last_err

                if live_step.on_error == "continue":
                    if guarded:
                        pool.require_review()
                    emit_log(f"步骤「{live_step.name}」出错（已忽略并继续）: {last_err}", "warn", live_step.id, live_step.name)
                    break
                elif live_step.on_error == "skip_remaining":
                    emit_log(f"步骤「{live_step.name}」出错，跳过后续步骤: {last_err}", "warn", live_step.id, live_step.name)
                    raise SkipRemainingError(str(last_err))
                else:
                    raise last_err

            completed += 1
            after_ms = settings.default_delay_ms if live_step.delay_after_ms is None else live_step.delay_after_ms
            if after_ms > 0:
                ctx.sleep(after_ms / 1000.0)

        return completed


runner = WorkflowRunner()
recorder.claim_desktop = runner.claim_recording
