"""Launch the local Runfold UI without blocking the Windows tray thread."""
from __future__ import annotations

import ctypes
import os
from pathlib import Path
import subprocess
import threading
import webbrowser


def _request_close(pid: int) -> None:
    """Ask only our own Runo windows to close. Never kill a task or a browser."""
    from ctypes import wintypes

    user32 = ctypes.windll.user32

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid:
            title = ctypes.create_unicode_buffer(128)
            user32.GetWindowTextW(hwnd, title, len(title))
            if "Runo" in title.value:
                user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
        return True

    user32.EnumWindows(visit, 0)


class DesktopClient:
    def __init__(self, port: int, executable: Path):
        self.port = port
        self.url = f"http://127.0.0.1:{port}"
        self.executable = executable
        self._launching = threading.Lock()
        self._closed = threading.Event()
        self._process: subprocess.Popen | None = None

    @property
    def closed(self) -> bool:
        return self._closed.is_set()

    def accepts(self, health: dict) -> bool:
        return (
            isinstance(health, dict)
            and health.get("engine") in ("Runfold", "Runfold Studio")
            and health.get("port") == self.port
            and bool(health.get("runo_local")) == (os.getenv("RUNFOLD_RUNO_LOCAL") == "1")
        )

    def open(self, health: dict, *, studio: bool = True) -> None:
        if self._closed.is_set() or not self.accepts(health):
            return
        if studio or health.get("runo_protocol") != 1:
            webbrowser.open(self.url + "/")
            return
        if not self._launching.acquire(blocking=False):
            return
        try:
            if self._process and self._process.poll() is None:
                return
            if self.executable.is_file():
                try:
                    process = subprocess.Popen(
                        [str(self.executable)], cwd=self.executable.parent,
                        env={**os.environ, "AUTOFORGE_PORT": str(self.port)},
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                    self._process = process
                    if self._closed.is_set():
                        self.close()
                        return
                    # The shell has its own 20 s watchdog until the first frame.
                    # 0 means normal close, 6 means another instance is active.
                    if process.wait(timeout=22) in (0, 6):
                        return
                    print(f"Runo failed to start ({process.returncode}), opening the browser UI")
                except subprocess.TimeoutExpired:
                    return
                except OSError as exc:
                    print(f"Cannot launch Runo ({exc}), opening the browser UI")
            if not self._closed.is_set():
                webbrowser.open(self.url + "/?runo=1")
        finally:
            self._launching.release()

    def close(self) -> None:
        self._closed.set()
        process = self._process
        if process and process.poll() is None:
            _request_close(process.pid)
