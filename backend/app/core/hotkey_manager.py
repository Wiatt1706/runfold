from __future__ import annotations
import os
import threading
from typing import Any, Callable, Optional
from pynput import keyboard

from app.core.runner import broadcaster, runner
from app.database import db


def _normalize_hotkey_to_pynput(combo: str) -> Optional[str]:
    if not combo or not combo.strip():
        return None
    parts = [p.strip().lower() for p in combo.replace(" ", "").split("+") if p.strip()]
    if not parts:
        return None
    mapped = []
    special = {
        "ctrl": "<ctrl>", "control": "<ctrl>",
        "alt": "<alt>",
        "shift": "<shift>",
        "win": "<cmd>", "cmd": "<cmd>", "meta": "<cmd>",
        "esc": "<esc>", "escape": "<esc>",
        "enter": "<enter>", "space": "<space>", "tab": "<tab>",
        "pause": "<pause>", "insert": "<insert>", "delete": "<delete>",
        **{f"f{i}": f"<f{i}>" for i in range(1, 13)},
    }
    for p in parts:
        if p in special:
            mapped.append(special[p])
        elif len(p) == 1:
            mapped.append(p)
        else:
            mapped.append(f"<{p}>")
    return "+".join(mapped)


class HotkeyManager:
    """Global Windows hotkey listener for Emergency Stop (F12 / Ctrl+Shift+Esc) & Workflow Launchers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._listener: Optional[keyboard.GlobalHotKeys] = None
        self._native_guard: Any = None
        self._native_poll_stop = threading.Event()
        self._native_poll_thread: Optional[threading.Thread] = None
        self._recorder: Any = None

    def set_recorder_controller(self, rec: Any) -> None:
        """Register the active ActionRecorder without importing recorder back into hotkey_manager."""
        self._recorder = rec

    def start(self) -> None:
        self.reload()

    def stop(self) -> None:
        self._native_poll_stop.set()
        with self._lock:
            poll_t = self._native_poll_thread
            self._native_poll_thread = None
            guard = self._native_guard
            self._native_guard = None
            if self._listener:
                try:
                    self._listener.stop()
                except Exception:
                    pass
                self._listener = None
        if poll_t is not None and poll_t.is_alive():
            poll_t.join(timeout=0.3)
        del guard

    def is_native_stop_requested(self) -> bool:
        guard = self._native_guard
        return bool(guard is not None and guard.is_stop_requested())

    def _start_native_f12_guard(self) -> None:
        if os.environ.get("RUNFOLD_DISABLE_NATIVE") == "1":
            return
        if "mock" in type(keyboard.GlobalHotKeys).__module__.lower():
            return
        try:
            import runfold_native

            guard_cls = getattr(runfold_native, "NativeStopGuard", None)
            if guard_cls is None:
                return
            guard = guard_cls()
            self._native_guard = guard
            self._native_poll_stop.clear()

            def _watch_native_stop() -> None:
                while not self._native_poll_stop.wait(0.03):
                    g = self._native_guard
                    if g is not None and g.is_stop_requested():
                        reason = getattr(g, "stop_reason", lambda: "f12")() or "f12"
                        g.reset_stop()
                        self._on_emergency_stop(reason=reason)

            t = threading.Thread(
                target=_watch_native_stop,
                name="RunfoldNativeF12Watcher",
                daemon=True,
            )
            t.start()
            self._native_poll_thread = t
        except Exception:
            self._native_guard = None

    def reload(self) -> None:
        self.stop()
        mapping: dict[str, Callable[[], None]] = {}

        cfg = db.get_global_config()
        raw_stop = (cfg.emergency_stop_hotkey or "f12").strip()
        stop_combo = _normalize_hotkey_to_pynput(raw_stop)
        if stop_combo:
            mapping[stop_combo] = self._on_emergency_stop
        # Always bind Ctrl+Shift+Pause as backup kill-switch
        mapping["<ctrl>+<shift>+<f12>"] = self._on_emergency_stop

        for wf in db.list_workflows():
            if wf.hotkey:
                hk = _normalize_hotkey_to_pynput(wf.hotkey)
                if hk and hk not in mapping:
                    mapping[hk] = self._make_launcher(wf.id, wf.name)

        with self._lock:
            if raw_stop.lower() in ("", "f12"):
                self._start_native_f12_guard()
            try:
                self._listener = keyboard.GlobalHotKeys(mapping)
                self._listener.daemon = True
                self._listener.start()
            except Exception as e:
                print(f"[HotkeyManager] 注册全局热键失败: {e}")

    def _on_emergency_stop(self, reason: str = "hotkey") -> None:
        from app.core.overlay_tools import toolbox_manager
        from app.engine.action_contract import safety_gate_broker

        aborted_gates = safety_gate_broker.abort_all(reason=reason)
        copilot_stopped = 0
        try:
            from app.core.streaming_copilot import copilot_hub
            copilot_stopped = copilot_hub.abort_all(reason=reason)
        except Exception:
            pass
        stopped = runner.stop_all()
        rec_stopped = False
        rec = self._recorder
        if rec is not None and rec.is_recording:
            rec.stop()
            toolbox_manager.close_recorder_pill()
            rec_stopped = True
        label = "连按两下 Esc" if reason == "double_esc" else "全局热键 F12"
        total_stopped = stopped + copilot_stopped + aborted_gates
        broadcaster.emit(
            "emergency_stop",
            {"reason": reason, "stopped": total_stopped, "recording_stopped": rec_stopped},
        )
        if total_stopped > 0 or rec_stopped:
            broadcaster.emit(
                "toast",
                {
                    "level": "warn",
                    "message": f"{label} 急停触发：已立刻叫停后台任务({stopped + copilot_stopped})与待确认操作({aborted_gates})！",
                },
            )

    def _make_launcher(self, workflow_id: str, workflow_name: str) -> Callable[[], None]:
        def _launch() -> None:
            wf = db.get_workflow(workflow_id)
            if not wf:
                return
            if runner.is_workflow_running(wf.id):
                broadcaster.emit("toast", {"level": "info", "message": f"流程「{workflow_name}」已在运行中"})
                return
            broadcaster.emit("toast", {"level": "info", "message": f"全局快捷键唤醒：「{workflow_name}」"})
            runner.start_workflow_async(wf, trigger_type=f"hotkey:{wf.hotkey}")

        return _launch


hotkey_manager = HotkeyManager()
