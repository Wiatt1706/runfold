"""Keep crash recovery exclusive even when another Runfold uses a different port."""
from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import BinaryIO, Optional

_overlay_pids_lock = threading.Lock()
_overlay_pids: set[int] = set()
_native_backend_lock = threading.Lock()
_native_backend_name: Optional[str] = None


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


def get_native_backend() -> Optional[str]:
    with _native_backend_lock:
        return _native_backend_name


def set_native_backend(name: Optional[str]) -> None:
    global _native_backend_name
    with _native_backend_lock:
        _native_backend_name = name


def lock_runtime(database: Path) -> BinaryIO:
    """Hold the OS lock until the last worker exits. Never unlink a live lock file."""
    handle = database.with_name(database.name + ".runtime.lock").open("a+b")
    try:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.close()
        raise RuntimeError("无法独占运行数据库，请确认同一数据目录没有其他 Runfold 服务在运行") from exc
    return handle
