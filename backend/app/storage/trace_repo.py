"""Persistent storage for recent agent execution traces eligible for workflow distillation."""
from __future__ import annotations

import json
from typing import Any, Optional

from app.storage.connection import utc_now_iso

_MAX_PERSISTED_TRACES = 50


class TraceRepositoryMixin:
    def save_execution_trace(self, entry: dict[str, Any]) -> dict[str, Any]:
        trace_id = str(entry.get("id") or "").strip()
        if not trace_id:
            raise ValueError("trace id 不能为空")
        created_at = str(entry.get("created_at") or utc_now_iso())
        payload = {
            "action_trace": list(entry.get("action_trace") or [])[:50],
            "summary_steps": list(entry.get("summary_steps") or [])[:40],
            "inputs": list(entry.get("inputs") or [])[:12],
            "variables": dict(entry.get("variables") or {}),
            "zero_ai": bool(entry.get("zero_ai", False)),
            "dropped_actions": int(entry.get("dropped_actions") or 0),
        }
        with self._tx() as conn:  # type: ignore[attr-defined]
            conn.execute(
                """
                INSERT INTO execution_traces (
                    id, goal, scope, url, window_title, success, summary,
                    steps_used, deterministic_steps, distilled_python,
                    meta_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    goal = excluded.goal,
                    scope = excluded.scope,
                    url = excluded.url,
                    window_title = excluded.window_title,
                    success = excluded.success,
                    summary = excluded.summary,
                    steps_used = excluded.steps_used,
                    deterministic_steps = excluded.deterministic_steps,
                    distilled_python = excluded.distilled_python,
                    meta_json = excluded.meta_json
                """,
                (
                    trace_id,
                    str(entry.get("goal") or "")[:300],
                    str(entry.get("scope") or "auto")[:24],
                    str(entry.get("url") or "")[:500],
                    str(entry.get("window_title") or "")[:200],
                    1 if entry.get("success") else 0,
                    str(entry.get("summary") or "")[:300],
                    int(entry.get("steps_used") or 0),
                    int(entry.get("deterministic_steps") or 0),
                    str(entry.get("distilled_python") or ""),
                    json.dumps(payload, ensure_ascii=False),
                    created_at,
                ),
            )
            conn.execute(
                """
                DELETE FROM execution_traces
                WHERE id NOT IN (
                    SELECT id FROM execution_traces
                    ORDER BY created_at DESC, rowid DESC
                    LIMIT ?
                )
                """,
                (_MAX_PERSISTED_TRACES,),
            )
        return {**entry, "created_at": created_at}

    def _hydrate_trace_row(self, row: Any) -> dict[str, Any]:
        meta: dict[str, Any] = {}
        try:
            parsed = json.loads(row["meta_json"] or "{}")
            if isinstance(parsed, dict):
                meta = parsed
        except Exception:
            meta = {}
        return {
            "id": row["id"],
            "goal": row["goal"] or "",
            "scope": row["scope"] or "auto",
            "url": row["url"] or "",
            "window_title": row["window_title"] or "",
            "success": bool(row["success"]),
            "summary": row["summary"] or "",
            "steps_used": int(row["steps_used"] or 0),
            "deterministic_steps": int(row["deterministic_steps"] or 0),
            "distilled_python": row["distilled_python"] or "",
            "action_trace": meta.get("action_trace") or [],
            "summary_steps": meta.get("summary_steps") or [],
            "inputs": meta.get("inputs") or [],
            "variables": meta.get("variables") or {},
            "zero_ai": bool(meta.get("zero_ai", False)),
            "dropped_actions": int(meta.get("dropped_actions") or 0),
            "created_at": row["created_at"] or "",
        }

    def get_execution_trace(self, trace_id: str) -> Optional[dict[str, Any]]:
        tid = str(trace_id or "").strip()
        if not tid:
            return None
        with self._tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute("SELECT * FROM execution_traces WHERE id = ?", (tid,)).fetchone()
            return self._hydrate_trace_row(row) if row else None

    def list_execution_traces(self, limit: int = 10, *, only_success: bool = False) -> list[dict[str, Any]]:
        cap = max(1, min(_MAX_PERSISTED_TRACES, int(limit or 10)))
        sql = "SELECT * FROM execution_traces"
        params: list[Any] = []
        if only_success:
            sql += " WHERE success = 1"
        sql += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        params.append(cap)
        with self._tx() as conn:  # type: ignore[attr-defined]
            rows = conn.execute(sql, tuple(params)).fetchall()
            return [self._hydrate_trace_row(r) for r in rows]
