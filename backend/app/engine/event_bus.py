"""Thread-safe async WebSocket event hub with topic subscriptions."""
from __future__ import annotations

import asyncio
import json
from typing import Any, Callable, Optional


class EventBus:
    """Pushes real-time execution & system telemetry to Desktop, Mobile, and Cloud Relay clients."""

    def __init__(self) -> None:
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._clients: set[Any] = set()
        self._hooks: list[Callable[[str, dict[str, Any]], None]] = []
        self._subscribers: dict[str, list[Callable[[str, dict[str, Any]], None]]] = {}

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def add_hook(self, fn: Callable[[str, dict[str, Any]], None]) -> None:
        if fn not in self._hooks:
            self._hooks.append(fn)

    def remove_hook(self, fn: Callable[[str, dict[str, Any]], None]) -> None:
        if fn in self._hooks:
            self._hooks.remove(fn)

    def subscribe(self, topic_prefix: str, fn: Callable[[str, dict[str, Any]], None]) -> None:
        """Subscribe a listener to events matching `topic_prefix` (or '*' for all)."""
        bucket = self._subscribers.setdefault(topic_prefix, [])
        if fn not in bucket:
            bucket.append(fn)

    def unsubscribe(self, topic_prefix: str, fn: Callable[[str, dict[str, Any]], None]) -> None:
        bucket = self._subscribers.get(topic_prefix)
        if bucket and fn in bucket:
            bucket.remove(fn)

    def add(self, ws: Any) -> None:
        self._clients.add(ws)

    def remove(self, ws: Any) -> None:
        self._clients.discard(ws)

    def emit(self, event_type: str, payload: dict[str, Any]) -> None:
        for hook in list(self._hooks):
            try:
                hook(event_type, payload)
            except Exception:
                pass
        for prefix, listeners in list(self._subscribers.items()):
            if prefix == "*" or event_type.startswith(prefix):
                for fn in list(listeners):
                    try:
                        fn(event_type, payload)
                    except Exception:
                        pass
        if not self._loop or not self._clients:
            return
        msg = json.dumps({"type": event_type, "data": payload}, ensure_ascii=False, default=str)

        async def _send_all():
            dead = []
            for ws in list(self._clients):
                try:
                    await ws.send_text(msg)
                except Exception:
                    dead.append(ws)
            for ws in dead:
                self._clients.discard(ws)

        try:
            asyncio.run_coroutine_threadsafe(_send_all(), self._loop)
        except Exception:
            pass


EventBroadcaster = EventBus
broadcaster = EventBus()
