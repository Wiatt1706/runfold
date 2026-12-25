"""Step quantification metrics and AI skill/selector cache repository mixin."""
from __future__ import annotations

import json
from typing import Any, Optional

from app.domain.metrics import step_summary, version_summary
from app.models import new_id
from app.storage.base import utc_now_iso
from app.storage.workflow_versions import version_number_for


_FINISHED_VERSION = "r.workflow_id = ? AND r.version_id = ? AND r.status IN ('completed', 'failed', 'stopped')"
_VERSION_SAMPLE = f"""
    SELECT r.status, r.dispatched, r.completed_steps, r.duration_ms, r.run_ai_tokens, r.takeover_count,
           o.auto_confirmed, o.pending, o.manual_confirmed, o.reopened
    FROM runs r LEFT JOIN run_row_outcomes o ON o.run_id = r.id
    WHERE {_FINISHED_VERSION}
    ORDER BY r.started_at DESC, r.rowid DESC LIMIT ?
"""


class MetricsRepositoryMixin:
    def record_step_metric(
        self,
        *,
        run_id: str,
        workflow_id: str,
        step_id: str,
        step_name: str,
        step_type: str,
        status: str,
        duration_ms: int,
        retry_count: int = 0,
        ai_tokens: int = 0,
        ai_steps: int = 0,
        cache_hit: bool = False,
        error_message: str = "",
    ) -> None:
        self.record_step_metrics_batch([{
            "run_id": run_id,
            "workflow_id": workflow_id,
            "step_id": step_id,
            "step_name": step_name,
            "step_type": step_type,
            "status": status,
            "duration_ms": duration_ms,
            "retry_count": retry_count,
            "ai_tokens": ai_tokens,
            "ai_steps": ai_steps,
            "cache_hit": cache_hit,
            "error_message": error_message,
        }])

    def record_step_metrics_batch(self, items: list[dict[str, Any]]) -> int:
        if not items:
            return 0
        now = utc_now_iso()
        rows = [
            (
                it["run_id"],
                it.get("workflow_id", ""),
                it["step_id"],
                it.get("step_name", ""),
                it["step_type"],
                it["status"],
                int(it.get("duration_ms", 0) or 0),
                int(it.get("retry_count", 0) or 0),
                int(it.get("ai_tokens", 0) or 0),
                int(it.get("ai_steps", 0) or 0),
                1 if it.get("cache_hit") else 0,
                str(it.get("error_message", "") or "")[:500],
                it.get("created_at") or now,
            )
            for it in items
        ]
        with self._tx() as conn:  # type: ignore[attr-defined]
            conn.executemany(
                """
                INSERT INTO step_metrics (
                    run_id, workflow_id, step_id, step_name, step_type, status,
                    duration_ms, retry_count, ai_tokens, ai_steps, cache_hit, error_message, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
        return len(rows)

    def get_run_step_metrics(self, run_id: str) -> list[dict[str, Any]]:
        with self._tx() as conn:  # type: ignore[attr-defined]
            rows = conn.execute(
                "SELECT * FROM step_metrics WHERE run_id = ? ORDER BY id ASC",
                (run_id,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["cache_hit"] = bool(d["cache_hit"])
                out.append(d)
            return out

    def get_workflow_metrics_summary(self, workflow_id: str, limit_rows: int = 500, *,
                                     version_id: str | None = None) -> dict[str, Any]:
        """None keeps the workflow-wide dashboard. Empty means runs of the unpinned root only."""
        scope = ""
        args = [workflow_id]
        if version_id is not None:
            scope = f"AND run_id IN (SELECT r.id FROM runs r WHERE {_FINISHED_VERSION})"
            args.extend((workflow_id, version_id))
        with self._tx() as conn:
            rows = conn.execute(
                f"""
                SELECT step_id, step_name, step_type, status, duration_ms, retry_count, ai_tokens, ai_steps, cache_hit
                FROM step_metrics
                WHERE workflow_id = ? {scope}
                ORDER BY id DESC LIMIT ?
                """,
                (*args, max(1, min(5000, int(limit_rows)))),
            ).fetchall()
        return step_summary(workflow_id, rows)

    def version_performance(self, workflow_id: str, version_id: str, baseline_id: str = "", limit: int = 50) -> dict:
        """Read both versions in one snapshot without decoding any run payloads or encrypted releases."""
        if baseline_id == version_id:
            raise ValueError("请选择另一个发布版本进行比较")
        limit = max(1, min(200, int(limit)))
        samples = {}
        versions = (version_id, baseline_id) if baseline_id else (version_id,)
        with self._tx() as conn:
            conn.execute("BEGIN")
            for key in versions:
                number = version_number_for(conn, workflow_id, key)
                rows = conn.execute(_VERSION_SAMPLE, (workflow_id, key, limit)).fetchall()
                samples[key] = number, rows
        return {
            "limit": limit,
            "selected": version_summary(version_id, *samples[version_id]),
            "baseline": version_summary(baseline_id, *samples[baseline_id]) if baseline_id else None,
        }

    def lookup_skill_cache(self, scope_key: str, goal_key: str) -> Optional[dict[str, Any]]:
        with self._tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute(
                "SELECT * FROM ai_skill_cache WHERE scope_key = ? AND goal_key = ?",
                (scope_key, goal_key),
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["meta"] = json.loads(d.pop("meta_json", "{}") or "{}")
            return d

    def save_skill_cache(
        self,
        *,
        scope_key: str,
        goal_key: str,
        domain: str = "",
        selector: str = "",
        action_kind: str = "web_click",
        meta: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        cid = new_id("skc")
        meta_str = json.dumps(meta or {}, ensure_ascii=False)
        with self._tx() as conn:  # type: ignore[attr-defined]
            conn.execute(
                """
                INSERT INTO ai_skill_cache (
                    id, scope_key, goal_key, domain, selector, action_kind, meta_json,
                    hit_count, fail_count, last_verified_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, 0, ?, ?, ?)
                ON CONFLICT(scope_key, goal_key) DO UPDATE SET
                    domain = excluded.domain,
                    selector = excluded.selector,
                    action_kind = excluded.action_kind,
                    meta_json = excluded.meta_json,
                    last_verified_at = excluded.last_verified_at,
                    updated_at = excluded.updated_at
                """,
                (cid, scope_key, goal_key, domain, selector, action_kind, meta_str, now, now, now),
            )
        return self.lookup_skill_cache(scope_key, goal_key) or {"id": cid, "selector": selector}

    def record_skill_cache_outcome(self, cache_id: str, success: bool) -> None:
        now = utc_now_iso()
        col = "hit_count" if success else "fail_count"
        with self._tx() as conn:  # type: ignore[attr-defined]
            if success:
                conn.execute(
                    f"UPDATE ai_skill_cache SET {col} = {col} + 1, last_verified_at = ?, updated_at = ? WHERE id = ?",
                    (now, now, cache_id),
                )
            else:
                conn.execute(
                    f"UPDATE ai_skill_cache SET {col} = {col} + 1, updated_at = ? WHERE id = ?",
                    (now, cache_id),
                )

    def list_skill_cache(self, *, domain: str = "", limit: int = 80) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 300))
        with self._tx() as conn:  # type: ignore[attr-defined]
            if domain:
                rows = conn.execute(
                    "SELECT * FROM ai_skill_cache WHERE domain = ? ORDER BY updated_at DESC LIMIT ?",
                    (domain.lower(), safe_limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM ai_skill_cache ORDER BY updated_at DESC LIMIT ?",
                    (safe_limit,),
                ).fetchall()
            out: list[dict[str, Any]] = []
            for row in rows:
                d = dict(row)
                d["meta"] = json.loads(d.pop("meta_json", "{}") or "{}")
                out.append(d)
            return out

    def delete_skill_cache(self, cache_id: str) -> bool:
        with self._tx() as conn:  # type: ignore[attr-defined]
            cur = conn.execute("DELETE FROM ai_skill_cache WHERE id = ?", (cache_id,))
            return cur.rowcount > 0

    def prune_old_metrics(self, *, max_rows: int = 20000) -> int:
        keep = max(100, int(max_rows))
        with self._tx() as conn:  # type: ignore[attr-defined]
            cur = conn.execute(
                """
                DELETE FROM step_metrics
                WHERE rowid NOT IN (
                    SELECT rowid FROM step_metrics ORDER BY rowid DESC LIMIT ?
                )
                """,
                (keep,),
            )
            return cur.rowcount
