"""Run records, logs, dashboard stats, and human approvals repository mixin."""
from __future__ import annotations

from datetime import datetime
import json
import sqlite3
from typing import Any, Optional

from app.models import new_id
from app.storage.connection import utc_now_iso


def insert_run(
    conn: sqlite3.Connection, workflow_id: str, workflow_name: str, trigger_type: str, total_steps: int,
    variables: dict[str, Any], *, queued: bool, version_id: str, version_number: int | None, now: str,
) -> str:
    """One admission path for manual runs and the scheduler's larger transaction."""
    run_id = new_id("run")
    conn.execute(
        """
        INSERT INTO runs (
            id, workflow_id, workflow_name, trigger_type, status, started_at, total_steps, completed_steps,
            variables_json, version_id, version_number, dispatched, takeover_count
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)
        """,
        (run_id, workflow_id, workflow_name, trigger_type, "queued" if queued else "running", now,
         total_steps, json.dumps(variables, ensure_ascii=False, default=str), version_id, version_number,
         int(not queued), None if queued else 0),
    )
    return run_id


def dispatch_run(conn: sqlite3.Connection, run_id: str) -> bool:
    """Mark dispatch in the same transaction as validation, including legacy queued rows."""
    return conn.execute(
        """UPDATE runs SET status = 'running', current_step = '启动中...', dispatched = 1, takeover_count = 0
           WHERE id = ? AND status = 'queued' AND finished_at IS NULL
             AND completed_steps = 0 AND dispatched IS NOT 1""",
        (run_id,),
    ).rowcount == 1


class RunRepositoryMixin:
    def create_run(self, workflow_id: str, workflow_name: str, trigger_type: str, total_steps: int,
                   variables: dict[str, Any], *, queued: bool = False,
                   version_id: str = "", version_number: int | None = None) -> str:
        with self._tx() as conn:  # type: ignore[attr-defined]
            return insert_run(conn, workflow_id, workflow_name, trigger_type, total_steps, variables,
                              queued=queued, version_id=version_id, version_number=version_number, now=utc_now_iso())

    def dispatch_queued_run(self, run_id: str) -> bool:
        with self._tx() as conn:  # type: ignore[attr-defined]
            return dispatch_run(conn, run_id)

    def record_run_takeover(self, run_id: str) -> None:
        with self._tx() as conn:  # type: ignore[attr-defined]
            conn.execute(
                "UPDATE runs SET takeover_count = takeover_count + 1 WHERE id = ? AND dispatched = 1",
                (run_id,),
            )

    def close_interrupted_runs(self) -> int:
        """Only the exclusive runtime owner may call this, before admitting new runs."""
        now = utc_now_iso()
        with self._tx() as conn:  # type: ignore[attr-defined]
            conn.execute(
                """UPDATE approvals SET status = 'cancelled', resolved_at = ?
                   WHERE status = 'pending' AND run_id IN
                       (SELECT id FROM runs WHERE status IN ('running', 'queued'))""", (now,),
            )
            conn.execute(
                """UPDATE schedule_occurrences SET reason = '服务重启，原运行已派发，请核对实际结果'
                   WHERE run_id IN (SELECT id FROM runs WHERE status = 'running')"""
            )
            return conn.execute(
                """UPDATE runs SET status = 'failed', finished_at = ?, current_step = '',
                       error_message = CASE WHEN status = 'queued'
                         THEN '服务重启，原排队请求已中止，请核对后手动启动'
                         ELSE '服务重启，先前执行结果未知，请核对已执行的操作，系统未自动重放' END
                   WHERE status = 'running' OR (status = 'queued' AND NOT EXISTS (
                       SELECT 1 FROM schedule_occurrences o WHERE o.run_id = runs.id AND o.status = 'admitted'
                   ))""", (now,),
            ).rowcount

    def update_run(self, run_id: str, **fields: Any) -> None:
        if not fields:
            return
        cols = []
        vals = []
        for k, v in fields.items():
            if k in ("variables", "result"):
                cols.append(f"{k}_json = ?")
                vals.append(json.dumps(v, ensure_ascii=False, default=str))
            else:
                cols.append(f"{k} = ?")
                vals.append(v)
        vals.append(run_id)
        with self._tx() as conn:  # type: ignore[attr-defined]
            conn.execute(f"UPDATE runs SET {', '.join(cols)} WHERE id = ?", vals)

    def add_run_log(
        self,
        run_id: str,
        level: str,
        message: str,
        step_id: Optional[str] = None,
        step_name: Optional[str] = None,
        extra: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        ts = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        with self._tx() as conn:  # type: ignore[attr-defined]
            cur = conn.execute(
                """
                INSERT INTO run_logs (run_id, timestamp, level, step_id, step_name, message, extra_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (run_id, ts, level, step_id, step_name, message, json.dumps(extra or {}, ensure_ascii=False, default=str)),
            )
            log_id = cur.lastrowid
        return {
            "id": log_id,
            "run_id": run_id,
            "timestamp": ts,
            "level": level,
            "step_id": step_id,
            "step_name": step_name,
            "message": message,
            "extra": extra or {},
        }

    def add_run_logs_batch(self, entries: list[dict[str, Any]]) -> int:
        """Insert a batch of structured run log entries in one SQLite transaction."""
        if not entries:
            return 0
        now_ts = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        rows = [
            (
                e["run_id"],
                e.get("timestamp") or now_ts,
                e.get("level", "info"),
                e.get("step_id"),
                e.get("step_name"),
                e.get("message", ""),
                json.dumps(e.get("extra") or {}, ensure_ascii=False, default=str),
            )
            for e in entries
        ]
        with self._tx() as conn:  # type: ignore[attr-defined]
            conn.executemany(
                """
                INSERT INTO run_logs (run_id, timestamp, level, step_id, step_name, message, extra_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
        return len(rows)

    def mobile_recent_runs(self) -> list[dict[str, Any]]:
        with self._tx() as conn:  # type: ignore[attr-defined]
            rows = conn.execute(
                """
                SELECT id, workflow_name, started_at, status, duration_ms, version_id, version_number
                FROM runs WHERE status IN ('completed', 'stopped', 'failed')
                ORDER BY started_at DESC, rowid DESC LIMIT 5
                """
            )
            return [dict(row) for row in rows]

    @staticmethod
    def _row_to_run(row: sqlite3.Row) -> dict[str, Any]:
        run = dict(row)
        for key in ("variables", "result"):
            run[key] = json.loads(run.pop(f"{key}_json") or "{}")
        return run

    def list_runs(self, limit: int = 50, workflow_id: Optional[str] = None, *, offset: int = 0,
                  status: str = "", day: str = "", query: str = "", summary: bool = False) -> list[dict[str, Any]]:
        clauses = []
        args: list[Any] = []
        if workflow_id:
            clauses.append("workflow_id = ?")
            args.append(workflow_id)
        if status:
            clauses.append("status = ?")
            args.append(status)
        if day:
            clauses.append("started_at >= ? AND started_at < date(?, '+1 day')")
            args.extend((day, day))
        if query.strip():
            # instr treats pasted %, _ and other characters as literal search text.
            clauses.append("""instr(lower(workflow_name || ' ' || id || ' ' || coalesce(trigger_type, '') ||
                ' ' || coalesce(error_message, '') || ' ' || version_id || ' ' || coalesce('v' || version_number, '')),
                lower(?)) > 0""")
            args.append(query.strip())
        columns = ("id, workflow_id, workflow_name, status, started_at, duration_ms, trigger_type, "
                   "error_message, version_id, version_number, run_ai_tokens") if summary else "*"
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with self._tx() as conn:  # type: ignore[attr-defined]
            rows = conn.execute(
                f"SELECT {columns} FROM runs{where} ORDER BY started_at DESC, rowid DESC LIMIT ? OFFSET ?",
                [*args, limit, offset],
            )
            return [dict(row) if summary else self._row_to_run(row) for row in rows]

    def get_run_status(self, run_id: str) -> dict[str, Any] | None:
        with self._tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute(
                "SELECT id, status, version_number, error_message FROM runs WHERE id = ?", (run_id,),
            ).fetchone()
            return dict(row) if row else None

    def get_run(self, run_id: str, *, include_logs: bool = True) -> Optional[dict[str, Any]]:
        with self._tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            if not row:
                return None
            d = self._row_to_run(row)
            if not include_logs:
                return d
            logs = conn.execute("SELECT * FROM run_logs WHERE run_id = ? ORDER BY id ASC", (run_id,))
            d["logs"] = [
                {
                    "id": l["id"],
                    "timestamp": l["timestamp"],
                    "level": l["level"],
                    "step_id": l["step_id"],
                    "step_name": l["step_name"],
                    "message": l["message"],
                    "extra": json.loads(l["extra_json"] or "{}"),
                }
                for l in logs
            ]
            return d

    def delete_run(self, run_id: str) -> bool:
        with self._tx() as conn:  # type: ignore[attr-defined]
            cur = conn.execute("DELETE FROM runs WHERE id = ? AND status NOT IN ('queued','running')", (run_id,))
            if not cur.rowcount and conn.execute("SELECT 1 FROM runs WHERE id = ?", (run_id,)).fetchone():
                raise ValueError("排队或运行中的记录不能删除，请先停止运行")
            return cur.rowcount > 0

    def prune_old_runs(self, *, max_runs: int = 500) -> int:
        """Retain the newest `max_runs` finished runs and purge older runs plus their logs."""
        keep = max(20, int(max_runs))
        with self._tx() as conn:  # type: ignore[attr-defined]
            cur = conn.execute(
                """
                DELETE FROM runs
                WHERE status NOT IN ('running', 'queued')
                  AND id NOT IN (
                      SELECT id FROM runs ORDER BY started_at DESC, rowid DESC LIMIT ?
                  )
                """,
                (keep,),
            )
            deleted = cur.rowcount
            if deleted > 0:
                conn.execute("DELETE FROM run_logs WHERE run_id NOT IN (SELECT id FROM runs)")
            return deleted

    @staticmethod
    def _pending_approvals(conn: sqlite3.Connection) -> int:
        return conn.execute("SELECT COUNT(*) FROM approvals WHERE status = 'pending'").fetchone()[0]

    def toolbox_summary(self) -> dict[str, Any]:
        """The floating widget polls frequently and only needs names and one count."""
        with self._tx() as conn:
            workflows = conn.execute("SELECT id, name, mode FROM workflows ORDER BY updated_at DESC")
            return {
                "workflows": [dict(row) for row in workflows],
                "pending_approvals": self._pending_approvals(conn),
            }

    def get_stats(self) -> dict[str, Any]:
        today = datetime.now().strftime("%Y-%m-%d")
        with self._tx() as conn:  # type: ignore[attr-defined]
            total_workflows = conn.execute("SELECT COUNT(*) FROM workflows").fetchone()[0]
            active_schedules = conn.execute("SELECT COUNT(*) FROM schedules WHERE enabled = 1").fetchone()[0]
            run_agg = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_runs,
                    SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS total_success,
                    SUM(CASE WHEN started_at LIKE ? THEN 1 ELSE 0 END) AS today_runs,
                    SUM(CASE WHEN started_at LIKE ? AND status = 'completed' THEN 1 ELSE 0 END) AS today_success
                FROM runs
                """,
                (f"{today}%", f"{today}%"),
            ).fetchone()
            total_runs = int(run_agg["total_runs"] or 0)
            total_success = int(run_agg["total_success"] or 0)
            today_runs = int(run_agg["today_runs"] or 0)
            today_success = int(run_agg["today_success"] or 0)
            templates_count = conn.execute("SELECT COUNT(*) FROM templates").fetchone()[0]
            pending_approvals = self._pending_approvals(conn)
            pools_count = conn.execute("SELECT COUNT(*) FROM data_pools").fetchone()[0]
            return {
                "total_workflows": total_workflows,
                "active_schedules": active_schedules,
                "today_runs": today_runs,
                "today_success": today_success,
                "total_runs": total_runs,
                "success_rate": round((total_success / total_runs * 100), 1) if total_runs else 100.0,
                "templates_count": templates_count,
                "pending_approvals": pending_approvals,
                "pools_count": pools_count,
            }

    # ---------- Human-in-the-Loop Approvals ----------
    def _row_to_approval(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["options"] = json.loads(d.pop("options_json", "[]") or "[]")
        d["image_meta"] = json.loads(d.pop("image_meta_json", "{}") or "{}")
        d["response_data"] = json.loads(d.pop("response_data_json", "{}") or "{}")
        return d

    def create_approval(
        self,
        run_id: str,
        workflow_id: str,
        workflow_name: str,
        title: str,
        prompt: str = "",
        approval_type: str = "text_input",
        options: Optional[list[str]] = None,
        screenshot_filename: Optional[str] = None,
        image_meta: Optional[dict[str, Any]] = None,
        step_id: str = "",
        step_name: str = "",
        timeout_sec: int = 300,
    ) -> dict[str, Any]:
        aid = new_id("apr")
        now = utc_now_iso()
        with self._tx() as conn:  # type: ignore[attr-defined]
            conn.execute(
                """
                INSERT INTO approvals (
                    id, run_id, workflow_id, workflow_name, step_id, step_name,
                    title, prompt, approval_type, options_json, screenshot_filename,
                    image_meta_json, status, timeout_sec, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
                """,
                (
                    aid,
                    run_id,
                    workflow_id,
                    workflow_name,
                    step_id,
                    step_name,
                    title,
                    prompt,
                    approval_type,
                    json.dumps(options or [], ensure_ascii=False),
                    screenshot_filename,
                    json.dumps(image_meta or {}, ensure_ascii=False),
                    int(timeout_sec),
                    now,
                ),
            )
        return self.get_approval(aid)  # type: ignore

    def get_approval(self, approval_id: str) -> Optional[dict[str, Any]]:
        with self._tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
            return self._row_to_approval(row) if row else None

    def list_approvals(self, status: Optional[str] = None, limit: int = 60) -> list[dict[str, Any]]:
        with self._tx() as conn:  # type: ignore[attr-defined]
            if status:
                rows = conn.execute(
                    "SELECT * FROM approvals WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM approvals ORDER BY CASE WHEN status='pending' THEN 0 ELSE 1 END, created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [self._row_to_approval(r) for r in rows]

    def resolve_approval_record(
        self,
        approval_id: str,
        status: str,
        response_text: str = "",
        response_data: Optional[dict[str, Any]] = None,
    ) -> Optional[dict[str, Any]]:
        now = utc_now_iso()
        with self._tx() as conn:  # type: ignore[attr-defined]
            conn.execute(
                """
                UPDATE approvals SET status = ?, response_text = ?, response_data_json = ?, resolved_at = ?
                WHERE id = ?
                """,
                (status, response_text, json.dumps(response_data or {}, ensure_ascii=False), now, approval_id),
            )
        return self.get_approval(approval_id)

    def delete_approval(self, approval_id: str) -> bool:
        with self._tx() as conn:  # type: ignore[attr-defined]
            cur = conn.execute("DELETE FROM approvals WHERE id = ?", (approval_id,))
            return cur.rowcount > 0

    def update_approval_screenshot(
        self,
        approval_id: str,
        screenshot_filename: str,
        image_meta: Optional[dict[str, Any]] = None,
    ) -> Optional[dict[str, Any]]:
        with self._tx() as conn:  # type: ignore[attr-defined]
            conn.execute(
                "UPDATE approvals SET screenshot_filename = ?, image_meta_json = ? WHERE id = ?",
                (screenshot_filename, json.dumps(image_meta or {}, ensure_ascii=False), approval_id),
            )
            row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
            return self._row_to_approval(row) if row else None
