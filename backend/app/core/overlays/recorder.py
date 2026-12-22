"""State shared by the toolbar and the currently open recording panel."""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Callable, Optional


class LocalHttp:
    """Keep a separate client for long requests such as phone approval."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self._lock = threading.Lock()
        self._fast: Any = None
        self._long: Any = None

    def _get_client(self, long_timeout: bool = False):
        import httpx
        with self._lock:
            if long_timeout:
                if self._long is None:
                    self._long = httpx.Client(
                        base_url=self.base_url,
                        trust_env=False,
                        timeout=httpx.Timeout(320.0, connect=3.0),
                    )
                return self._long
            if self._fast is None:
                self._fast = httpx.Client(
                    base_url=self.base_url,
                    trust_env=False,
                    timeout=httpx.Timeout(8.0, connect=2.0),
                )
            return self._fast

    def get_json(self, path: str, timeout: float = 4.0) -> Any:
        c = self._get_client(long_timeout=timeout > 10.0)
        r = c.get(path, timeout=timeout)
        r.raise_for_status()
        return r.json()

    def post_json(self, path: str, payload: Optional[dict] = None, timeout: float = 8.0) -> Any:
        c = self._get_client(long_timeout=timeout > 10.0)
        needs_local = (payload and payload.get("live_secret_key")) or path.startswith("/api/remote/local")
        headers = {"X-Runfold-Local": "studio"} if needs_local else {}
        r = c.post(path, json=payload if payload is not None else {}, headers=headers, timeout=timeout)
        r.raise_for_status()
        return r.json()

    def close(self) -> None:
        with self._lock:
            for c in (self._fast, self._long):
                if c is not None:
                    try:
                        c.close()
                    except Exception:
                        pass
            self._fast = None
            self._long = None


@dataclass
class RecorderPanel:
    root: Any
    step_lbl: Any
    state: dict[str, Any]
    active_drawer: dict[str, Any]
    http: LocalHttp
    create_sheet: Callable
    close_drawer: Callable
    resume: Callable
    post_bg: Callable
    notice: Callable

    def close_if_open(self, kind: str) -> bool:
        if self.active_drawer["kind"] != kind:
            return False
        self.close_drawer(resume=True)
        return True
