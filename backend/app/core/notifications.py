"""Outbound webhook notifications for non-approval events (schedules, failures)."""
from __future__ import annotations

import threading
from typing import Any

import httpx

from app.database import db


def _format_payload(kind: str, title: str, body: str, event: str, extra: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    if kind == "bark":
        return "BARK", {"title": title, "body": body, "group": "Runfold"}
    if kind == "feishu":
        return "FEISHU", {
            "msg_type": "text",
            "content": {"text": f"{title}\n{body}"},
        }
    if kind == "dingtalk":
        return "DINGTALK", {
            "msgtype": "text",
            "text": {"content": f"{title}\n{body}"},
        }
    if kind == "wecom":
        return "WECOM", {
            "msgtype": "text",
            "text": {"content": f"{title}\n{body}"},
        }
    if kind == "ntfy":
        return "NTFY", {"title": title, "message": body, "tags": ["robot"]}
    return "GENERIC", {"event": event, "title": title, "body": body, **extra}


def send_webhook_notification(
    *, title: str, body: str, event: str = "notification",
    extra: dict[str, Any] | None = None, database: Any = None,
) -> bool:
    """Fire-and-forget notification using the configured global webhook."""
    try:
        cfg = (database or db).get_global_config()
        url = (getattr(cfg, "notify_webhook_url", "") or "").strip()
        if not url:
            return False
        kind = (getattr(cfg, "notify_webhook_type", "") or "generic").strip().lower()
        headers, payload = _format_payload(kind, title, body, event, extra or {})
    except Exception:
        return False

    def _deliver() -> None:
        try:
            with httpx.Client(timeout=8.0, follow_redirects=True) as client:
                client.post(url, json=payload, headers={"Content-Type": "application/json"})
        except Exception:
            pass

    threading.Thread(target=_deliver, daemon=True, name="runfold-notify").start()
    return True
