"""Launch native overlays and dispatch both Python and packaged --overlay commands."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from typing import Any, Optional

from app.config import BACKEND_DIR, SERVER_PORT, IS_FROZEN

_NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

_overlay_pids_lock = threading.Lock()
_overlay_pids: set[int] = set()


def register_overlay_pid(pid: Optional[int]) -> None:
    if pid:
        with _overlay_pids_lock:
            _overlay_pids.add(int(pid))


def unregister_overlay_pid(pid: Optional[int]) -> None:
    if pid:
        with _overlay_pids_lock:
            _overlay_pids.discard(int(pid))


def get_active_overlay_pids() -> set[int]:
    """Return PIDs of all currently running AutoForge floating overlays (pill, HUD, cropper, picker)."""
    with _overlay_pids_lock:
        return set(_overlay_pids)


def _overlay_cmd(mode: str, *args: str) -> list[str]:
    if IS_FROZEN:
        return [sys.executable, "--overlay", mode, *[str(a) for a in args]]
    return [sys.executable, "-m", "app.core.overlay_tools", mode, *[str(a) for a in args]]


def _overlay_cwd() -> Optional[str]:
    return None if IS_FROZEN else str(BACKEND_DIR)


def _prepare_window_for_pick(
    window_title: str = "",
    hwnd: int = 0,
    process_pattern: str = "",
    auto_hide_studio: bool = True,
) -> tuple[list[int], int, str]:
    """
    Smoothly minimize Runfold · 工作台 and pop the target desktop window to foreground
    so picking desktop controls / points / regions works effortlessly from inside the editor panel.
    Returns `(minimized_studio_hwnds, resolved_target_hwnd, resolved_target_title)`.
    """
    from app.core.window_engine import activate_window, minimize_studio_windows

    minimized_studio: list[int] = []
    if auto_hide_studio:
        try:
            minimized_studio = minimize_studio_windows()
            if minimized_studio:
                time.sleep(0.18)
        except Exception:
            minimized_studio = []

    resolved_hwnd = 0
    resolved_title = (window_title or "").strip()
    if hwnd or resolved_title or (process_pattern or "").strip():
        try:
            win = activate_window(
                title_pattern=resolved_title,
                process_pattern=(process_pattern or "").strip(),
                hwnd=int(hwnd) if hwnd else None,
                timeout_sec=3.0,
            )
            if win:
                resolved_hwnd = int(win.get("hwnd") or 0)
                resolved_title = str(win.get("title") or resolved_title)
                time.sleep(0.22)
        except Exception:
            pass

    return minimized_studio, resolved_hwnd, resolved_title


def _restore_after_pick(minimized_studio: list[int]) -> None:
    if not minimized_studio:
        return
    try:
        from app.core.window_engine import restore_studio_windows
        time.sleep(0.06)
        restore_studio_windows(minimized_studio)
    except Exception:
        pass


def _run_picker(
    mode: str, label: str, timeout: int, window_title: str, hwnd: int,
    auto_hide_studio: bool, *, process_pattern: str = "", save_name: str = "",
) -> dict[str, Any]:
    minimized, target, title = _prepare_window_for_pick(window_title, hwnd, process_pattern, auto_hide_studio)
    try:
        args = [str(target), title] if mode in ("pick_control", "pick_list") else []
        if save_name:
            args.append(save_name)
        proc = subprocess.Popen(
            _overlay_cmd(mode, *args), cwd=_overlay_cwd(), stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8", creationflags=_NO_WIN,
        )
        register_overlay_pid(proc.pid)
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        finally:
            unregister_overlay_pid(proc.pid)
    finally:
        _restore_after_pick(minimized)
    if proc.returncode != 0:
        raise RuntimeError(f"{label}启动失败: {(stderr or '').strip()}")
    # Pickers can emit diagnostics before the final JSON line.
    result = next((line for line in reversed((stdout or "").splitlines()) if line.strip()), None)
    return json.loads(result) if result else {"cancelled": True}


def run_pick_point_subprocess(
    timeout: int = 120,
    window_title: str = "",
    hwnd: int = 0,
    process_pattern: str = "",
    auto_hide_studio: bool = True,
) -> dict[str, Any]:
    return _run_picker("pick_point", "屏幕取点器", timeout, window_title, hwnd, auto_hide_studio,
                       process_pattern=process_pattern)


def run_pick_control_subprocess(
    window_title: str = "",
    hwnd: int = 0,
    process_pattern: str = "",
    timeout: int = 120,
    auto_hide_studio: bool = True,
) -> dict[str, Any]:
    return _run_picker("pick_control", "桌面控件拾取器", timeout, window_title, hwnd, auto_hide_studio,
                       process_pattern=process_pattern)


def run_pick_list_subprocess(
    window_title: str = "",
    hwnd: int = 0,
    process_pattern: str = "",
    timeout: int = 180,
    auto_hide_studio: bool = True,
) -> dict[str, Any]:
    return _run_picker("pick_list", "桌面列表拾取器", timeout, window_title, hwnd, auto_hide_studio,
                       process_pattern=process_pattern)


def run_highlight_rects_async(
    rects: list[dict[str, Any]],
    duration_ms: int = 6000,
    title: str = "",
    auto_hide_studio: bool = False,
) -> int:
    """
    Fire-and-forget highlight overlay for the config-time preview: draws pass (green) / filtered-out (grey)
    marks over desktop items for a few seconds without blocking the API call.
    """
    payload = json.dumps({"rects": rects, "duration_ms": int(duration_ms), "title": title}, ensure_ascii=False)
    cmd = _overlay_cmd("highlight_rects", payload)
    proc = subprocess.Popen(cmd, cwd=_overlay_cwd(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", creationflags=_NO_WIN)
    register_overlay_pid(proc.pid)
    return proc.pid


def run_crop_region_subprocess(
    save_name: str = "",
    timeout: int = 120,
    window_title: str = "",
    hwnd: int = 0,
    auto_hide_studio: bool = True,
) -> dict[str, Any]:
    return _run_picker("crop_region", "区域框选器", timeout, window_title, hwnd, auto_hide_studio,
                       save_name=save_name)


class RuntimeHUDProcess:
    def __init__(self, workflow_name: str, api_base: str, run_id: str) -> None:
        self.proc: Optional[subprocess.Popen] = None
        self._condition = threading.Condition()
        self._pending: Optional[dict[str, Any]] = None
        self._closed = False
        try:
            from app.config import DATA_DIR
            log_dir = DATA_DIR / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            cmd = _overlay_cmd("hud", workflow_name, api_base, run_id)
            with open(log_dir / "overlay.log", "a", encoding="utf-8") as err_fh:
                self.proc = subprocess.Popen(
                    cmd, cwd=_overlay_cwd(), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                    stderr=err_fh, creationflags=_NO_WIN,
                )
            register_overlay_pid(self.proc.pid)
            threading.Thread(target=self._write_updates, args=(self.proc,), daemon=True).start()
        except Exception:
            self.close()

    def _write_updates(self, proc: subprocess.Popen) -> None:
        # The Tk subprocess can be slow to start. Never block replay on a full pipe.
        if proc.stdin is None:
            return
        try:
            with proc.stdin as stream:
                while True:
                    with self._condition:
                        self._condition.wait_for(lambda: self._closed or self._pending is not None)
                        if self._closed:
                            return
                        payload, self._pending = self._pending, None
                    # ASCII-safe JSON is independent of the system code page (including GBK).
                    stream.write(json.dumps(payload, ensure_ascii=True).encode("ascii") + b"\n")
                    stream.flush()
        except (OSError, ValueError):
            return

    def update(
        self,
        step_text: str,
        progress: str = "",
        paused: bool = False,
        reason: str = "",
        step_id: str = "",
        context: str = "",
        detail: str = "",
    ) -> None:
        with self._condition:
            if not self.proc or self._closed:
                return
            self._pending = {
                "step": step_text, "progress": progress, "paused": paused,
                "reason": reason, "step_id": step_id, "context": context, "detail": detail,
            }
            self._condition.notify()

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._condition.notify()
            proc, self.proc = self.proc, None
        if proc:
            try:
                proc.terminate()
            except OSError:
                pass
            unregister_overlay_pid(proc.pid)


class FloatingToolboxManager:
    """Thread-safe singleton manager for Floating Debug Toolbox & Recording Pill processes."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._toolbox_proc: Optional[subprocess.Popen] = None
        self._rec_pill_proc: Optional[subprocess.Popen] = None

    def is_toolbox_open(self) -> bool:
        with self._lock:
            return self._toolbox_proc is not None and self._toolbox_proc.poll() is None

    def open_toolbox(self, workflow_id: str = "") -> dict[str, Any]:
        with self._lock:
            if self._toolbox_proc is not None and self._toolbox_proc.poll() is None:
                return {"open": True}
            api_base = f"http://127.0.0.1:{SERVER_PORT}"
            cmd = _overlay_cmd("toolbox", api_base, workflow_id)
            self._toolbox_proc = subprocess.Popen(cmd, cwd=_overlay_cwd(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=_NO_WIN)
            register_overlay_pid(self._toolbox_proc.pid)
            return {"open": True, "pid": self._toolbox_proc.pid}

    def close_toolbox(self) -> dict[str, Any]:
        with self._lock:
            if self._toolbox_proc:
                pid = self._toolbox_proc.pid
                if self._toolbox_proc.poll() is None:
                    try:
                        self._toolbox_proc.terminate()
                    except Exception:
                        pass
                unregister_overlay_pid(pid)
            self._toolbox_proc = None
        return {"open": False}

    def open_recorder_pill(self) -> None:
        with self._lock:
            if self._rec_pill_proc and self._rec_pill_proc.poll() is None:
                return
            api_base = f"http://127.0.0.1:{SERVER_PORT}"
            try:
                from app.config import DATA_DIR
                log_dir = DATA_DIR / "logs"
                log_dir.mkdir(parents=True, exist_ok=True)
                err_fh = open(log_dir / "overlay.log", "a", encoding="utf-8")
                cmd = _overlay_cmd("recorder_pill", api_base)
                self._rec_pill_proc = subprocess.Popen(cmd, cwd=_overlay_cwd(), stdout=subprocess.DEVNULL, stderr=err_fh, creationflags=_NO_WIN)
                register_overlay_pid(self._rec_pill_proc.pid)
            except Exception:
                pass

    def close_recorder_pill(self) -> None:
        with self._lock:
            if self._rec_pill_proc:
                pid = self._rec_pill_proc.pid
                if self._rec_pill_proc.poll() is None:
                    try:
                        self._rec_pill_proc.terminate()
                    except Exception:
                        pass
                unregister_overlay_pid(pid)
            self._rec_pill_proc = None


toolbox_manager = FloatingToolboxManager()


def run_overlay_cli(argv: list[str]) -> None:
    from app.core.overlays import pickers

    mode = argv[0] if len(argv) > 0 else "pick_point"
    if mode == "pick_point":
        pickers.pick_point()
    elif mode == "pick_control":
        pickers.pick_control(argv[1] if len(argv) > 1 else "0", argv[2] if len(argv) > 2 else "")
    elif mode == "pick_list":
        pickers.pick_list(argv[1] if len(argv) > 1 else "0", argv[2] if len(argv) > 2 else "")
    elif mode == "highlight_rects":
        pickers.highlight_rects(argv[1] if len(argv) > 1 else "")
    elif mode == "crop_region":
        pickers.crop_region(argv[1] if len(argv) > 1 else "")
    elif mode == "hud":
        from app.core.overlay_ui import main_hud_light
        main_hud_light(
            argv[1] if len(argv) > 1 else "AutoForge",
            argv[2] if len(argv) > 2 else f"http://127.0.0.1:{SERVER_PORT}",
            argv[3] if len(argv) > 3 else "",
        )
    elif mode == "recorder_pill":
        from app.core.overlay_ui import main_recorder_pill_light
        main_recorder_pill_light(argv[1] if len(argv) > 1 else f"http://127.0.0.1:{SERVER_PORT}")
    elif mode == "toolbox":
        from app.core.overlay_ui import main_toolbox_light
        main_toolbox_light(
            argv[1] if len(argv) > 1 else f"http://127.0.0.1:{SERVER_PORT}",
            argv[2] if len(argv) > 2 else "",
        )


if __name__ == "__main__":
    run_overlay_cli(sys.argv[1:])
