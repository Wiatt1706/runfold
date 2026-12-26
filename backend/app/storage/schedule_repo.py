"""Schedule persistence repository mixin."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import sqlite3
from typing import Any, Literal, Optional

from app.models import Schedule, ScheduleCreate, ScheduleUpdate, Workflow, new_id
from app.storage.base import utc_now_iso
from app.storage.run_repo import dispatch_run, insert_run
from app.storage.schedule_schema import (
    MISFIRE_GRACE_SECONDS,
    OCCURRENCE_RETENTION_DAYS,
    schedule_revision,
    scheduled_instant,
    workflow_revision,
)

_QUEUED_SCHEDULE_QUERY = """
    SELECT r.id AS run_id, r.workflow_id, r.variables_json, r.completed_steps, r.finished_at, r.dispatched,
           r.version_id, r.version_number, o.version_id AS admitted_version_id,
           o.version_number AS admitted_version_number,
           o.schedule_id, o.schedule_revision, o.workflow_revision, o.scheduled_for
    FROM runs r JOIN schedule_occurrences o ON o.run_id = r.id
    WHERE r.status = 'queued' AND o.status = 'admitted'
"""


def _in_dispatch_window(scheduled_for: str) -> bool:
    age = (datetime.now(timezone.utc) - datetime.fromisoformat(scheduled_for)).total_seconds()
    return 0 <= age <= MISFIRE_GRACE_SECONDS


class ScheduleRepositoryMixin:
    def _load_schedule_version(self, conn: sqlite3.Connection, workflow_id: str, version_id: str) -> tuple[Workflow, int]:
        """Validate ownership and decrypt the full dependency bundle on this transaction's connection."""
        from app.storage.workflow_versions import load_release

        bundle, number = load_release(conn, workflow_id, version_id, self._cipher)
        return bundle[workflow_id], number

    def _scheduled_workflow(self, conn: sqlite3.Connection, schedule: Schedule) -> Optional[Workflow]:
        if schedule.version_id:
            workflow, number = self._load_schedule_version(conn, schedule.workflow_id, schedule.version_id)
            if number != schedule.version_number:
                raise ValueError("计划绑定的版本号不一致")
            return workflow
        row = conn.execute("SELECT * FROM workflows WHERE id = ?", (schedule.workflow_id,)).fetchone()
        return self._row_to_workflow(row) if row else None  # type: ignore[attr-defined]

    def _row_to_schedule(self, row: sqlite3.Row) -> Schedule:
        return Schedule(
            id=row["id"],
            workflow_id=row["workflow_id"],
            version_id=row["version_id"],
            version_number=row["version_number"],
            workflow_name=row["workflow_name"] if "workflow_name" in row.keys() and row["workflow_name"] else "",
            name=row["name"],
            enabled=bool(row["enabled"]),
            trigger_type=row["trigger_type"],
            cron_expr=row["cron_expr"],
            interval_seconds=row["interval_seconds"],
            run_at=row["run_at"],
            event_config=(json.loads(row["event_config_json"] or "{}") if "event_config_json" in row.keys() else {}),
            variables=json.loads(row["variables_json"] or "{}"),
            prevent_overlap=bool(row["prevent_overlap"]),
            max_retries=row["max_retries"] or 0,
            timezone=(row["timezone"] or "") if "timezone" in row.keys() else "",
            catch_up_missed=bool(row["catch_up_missed"]) if "catch_up_missed" in row.keys() else False,
            last_run_at=row["last_run_at"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def list_schedules(self) -> list[Schedule]:
        with self._tx() as conn:  # type: ignore[attr-defined]
            rows = conn.execute(
                """
                SELECT s.*, w.name as workflow_name
                FROM schedules s
                LEFT JOIN workflows w ON s.workflow_id = w.id
                ORDER BY s.created_at DESC
                """
            ).fetchall()
            return [self._row_to_schedule(r) for r in rows]

    def get_schedule(self, schedule_id: str) -> Optional[Schedule]:
        with self._tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute(
                """
                SELECT s.*, w.name as workflow_name
                FROM schedules s
                LEFT JOIN workflows w ON s.workflow_id = w.id
                WHERE s.id = ?
                """,
                (schedule_id,),
            ).fetchone()
            return self._row_to_schedule(row) if row else None

    def create_schedule(self, data: ScheduleCreate) -> Schedule:
        now = utc_now_iso()
        sid = new_id("sch")
        with self._tx() as conn:  # type: ignore[attr-defined]
            number = None
            if data.version_id:
                conn.execute("BEGIN IMMEDIATE")
                _, number = self._load_schedule_version(conn, data.workflow_id, data.version_id)
            conn.execute(
                """
                INSERT INTO schedules (
                    id, workflow_id, name, enabled, trigger_type, cron_expr,
                    interval_seconds, run_at, event_config_json, variables_json, prevent_overlap,
                    max_retries, timezone, catch_up_missed, created_at, updated_at, version_id, version_number
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    data.workflow_id,
                    data.name,
                    1 if data.enabled else 0,
                    data.trigger_type,
                    data.cron_expr,
                    data.interval_seconds,
                    data.run_at,
                    json.dumps(data.event_config or {}, ensure_ascii=False),
                    json.dumps(data.variables, ensure_ascii=False),
                    1 if data.prevent_overlap else 0,
                    data.max_retries,
                    (data.timezone or "").strip(),
                    1 if data.catch_up_missed else 0,
                    now,
                    now,
                    data.version_id,
                    number,
                ),
            )
        return self.get_schedule(sid)  # type: ignore

    def update_schedule(self, schedule_id: str, data: ScheduleUpdate) -> Optional[Schedule]:
        with self._tx() as conn:  # type: ignore[attr-defined]
            # A concurrent toggle without version_id must not undo a newer explicit pin.
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM schedules WHERE id = ?", (schedule_id,)).fetchone()
            if not row:
                return None
            existing = self._row_to_schedule(row)
            merged = existing.model_dump()
            merged.update(data.model_dump(exclude_unset=True))
            version_id = merged["version_id"]
            number = existing.version_number if version_id else None
            # Always allow stopping a schedule, even when its snapshot cannot be decrypted.
            if version_id and (merged["enabled"] or version_id != existing.version_id):
                _, number = self._load_schedule_version(conn, existing.workflow_id, version_id)
            updated_at = utc_now_iso()
            if (existing.version_id or version_id) and updated_at == existing.updated_at[:19]:
                # The schedule digest must change even for a disable/enable pair within one second.
                previous = datetime.fromisoformat(existing.updated_at)
                updated_at = (previous + timedelta(microseconds=1)).isoformat(sep=" ")
            conn.execute(
                """
                UPDATE schedules SET
                    name = ?, enabled = ?, trigger_type = ?, cron_expr = ?,
                    interval_seconds = ?, run_at = ?, event_config_json = ?, variables_json = ?,
                    prevent_overlap = ?, max_retries = ?, timezone = ?, catch_up_missed = ?, updated_at = ?, version_id = ?, version_number = ?
                WHERE id = ?
                """,
                (
                    merged["name"],
                    1 if merged["enabled"] else 0,
                    merged["trigger_type"],
                    merged["cron_expr"],
                    merged["interval_seconds"],
                    merged["run_at"],
                    json.dumps(merged.get("event_config") or {}, ensure_ascii=False),
                    json.dumps(merged["variables"], ensure_ascii=False),
                    1 if merged["prevent_overlap"] else 0,
                    merged["max_retries"],
                    (merged.get("timezone") or "").strip(),
                    1 if merged.get("catch_up_missed") else 0,
                    updated_at,
                    version_id,
                    number,
                    schedule_id,
                ),
            )
        return self.get_schedule(schedule_id)

    def delete_schedule(self, schedule_id: str) -> bool:
        with self._tx() as conn:  # type: ignore[attr-defined]
            cur = conn.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,))
            return cur.rowcount > 0

    def record_schedule_outcome(
        self, schedule_id: str, scheduled_for: str,
        status: Literal["skipped", "missed", "failed"], reason: str,
        *, expected_version_id: str | None = None, expected_version_number: int | None = None,
    ) -> None:
        """A late failure or a duplicate event cannot change an admitted run."""
        instant = scheduled_instant(datetime.fromisoformat(scheduled_for))
        with self._tx() as conn:  # type: ignore[attr-defined]
            conn.execute(
                """
                INSERT INTO schedule_occurrences (
                    schedule_id, scheduled_for, status, reason, created_at, version_id, version_number
                )
                SELECT id, ?, ?, ?, ?, COALESCE(?, version_id),
                       CASE WHEN ? IS NULL THEN version_number ELSE ? END FROM schedules WHERE id = ?
                ON CONFLICT(schedule_id, scheduled_for) DO NOTHING
                """,
                (instant, status, reason, utc_now_iso(), expected_version_id, expected_version_id,
                 expected_version_number, schedule_id),
            )

    def create_scheduled_run(
        self, schedule_id: str, scheduled_for: str, expected_schedule: str, expected_workflow: str,
        workflow_id: str, workflow_name: str, trigger_type: str, total_steps: int,
        variables: dict[str, Any], *, overlapping: bool = False, conflict_reason: str = "",
        expected_version_id: str | None = None, expected_version_number: int | None = None,
        allow_late: bool = False,
    ) -> str:
        """Claim the tick and persist its queued run in one SQLite transaction."""
        instant = scheduled_instant(datetime.fromisoformat(scheduled_for))
        late = not _in_dispatch_window(instant)
        now = utc_now_iso()
        with self._tx() as conn:  # type: ignore[attr-defined]
            claimed = conn.execute(
                """
                INSERT INTO schedule_occurrences (
                    schedule_id, scheduled_for, status, schedule_revision, workflow_revision, created_at,
                    version_id, version_number
                )
                SELECT id, ?, 'admitted', ?, ?, ?, version_id, version_number FROM schedules WHERE id = ?
                ON CONFLICT(schedule_id, scheduled_for) DO NOTHING
                """,
                (instant, expected_schedule, expected_workflow, now, schedule_id),
            )
            if not claimed.rowcount:
                return ""
            # The write lock above also serializes schedule edits and deletes.
            sch = self._row_to_schedule(conn.execute("SELECT * FROM schedules WHERE id = ?", (schedule_id,)).fetchone())
            status, reason = "skipped", conflict_reason
            if not sch.enabled:
                reason = "计划已停用"
            elif sch.workflow_id != workflow_id or schedule_revision(sch) != expected_schedule:
                reason = "计划配置已变更"
            elif expected_version_id is not None and (
                expected_version_id != sch.version_id or expected_version_number != sch.version_number
            ):
                reason = "计划版本已变更"
            elif late and not allow_late:
                status, reason = "missed", "已超出计划触发时间窗口"
            elif sch.prevent_overlap and overlapping:
                reason = "此流程正在运行或已排队"
            elif not reason:
                try:
                    workflow = self._scheduled_workflow(conn, sch)
                    if not workflow or workflow_revision(workflow) != expected_workflow:
                        reason = "工作流内容已变更"
                except ValueError:
                    status, reason = "failed", "无法核验计划绑定的工作流版本"
            if reason:
                # A rebind between reading the plan and claiming the tick must not relabel the old request.
                binding = ((expected_version_id, expected_version_number) if expected_version_id is not None
                           else (sch.version_id, sch.version_number))
                conn.execute(
                    """UPDATE schedule_occurrences SET status = ?, reason = ?, version_id = ?, version_number = ?
                       WHERE schedule_id = ? AND scheduled_for = ?""",
                    (status, reason, *binding, schedule_id, instant),
                )
                return ""
            run_id = insert_run(conn, workflow_id, workflow_name, trigger_type, total_steps, variables,
                                queued=True, version_id=sch.version_id, version_number=sch.version_number, now=now)
            conn.execute(
                "UPDATE schedule_occurrences SET run_id = ?, reason = ? WHERE schedule_id = ? AND scheduled_for = ?",
                (run_id, "启动后补跑错过的计划" if late else "", schedule_id, instant),
            )
            conn.execute("UPDATE schedules SET last_run_at = ? WHERE id = ?", (now, schedule_id))
            return run_id

    def list_schedule_occurrences(self, schedule_id: str, limit: int = 20) -> list[dict[str, Any]]:
        with self._tx() as conn:  # type: ignore[attr-defined]
            rows = conn.execute(
                """
                SELECT o.schedule_id, o.scheduled_for, o.status, o.reason, o.created_at,
                       o.run_id, r.status AS run_status, o.version_id, o.version_number,
                       o.retry_count
                FROM schedule_occurrences o LEFT JOIN runs r ON r.id = o.run_id
                WHERE o.schedule_id = ? ORDER BY o.scheduled_for DESC LIMIT ?
                """,
                (schedule_id, min(100, max(1, limit))),
            )
            return [dict(row) for row in rows]

    def get_schedule_occurrence_by_run(self, run_id: str) -> Optional[dict[str, Any]]:
        with self._tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute(
                """SELECT schedule_id, scheduled_for, status, reason, run_id, retry_count
                   FROM schedule_occurrences WHERE run_id = ?""",
                (run_id,),
            ).fetchone()
            return dict(row) if row else None

    def link_schedule_retry(
        self, schedule_id: str, scheduled_for: str, failed_run_id: str,
        new_run_id: str, retry_count: int,
    ) -> bool:
        with self._tx() as conn:  # type: ignore[attr-defined]
            cur = conn.execute(
                """UPDATE schedule_occurrences SET run_id = ?, retry_count = ?, reason = ?
                   WHERE schedule_id = ? AND scheduled_for = ? AND run_id = ?""",
                (new_run_id, retry_count, f"失败自动重试（第 {retry_count} 次）",
                 schedule_id, scheduled_for, failed_run_id),
            )
            return cur.rowcount > 0

    def prune_old_schedule_occurrences(self) -> int:
        """Retire orphaned keys far outside the dispatch window, never a linked run."""
        cutoff = datetime.now(timezone.utc) - timedelta(days=OCCURRENCE_RETENTION_DAYS)
        with self._tx() as conn:  # type: ignore[attr-defined]
            cur = conn.execute(
                """
                DELETE FROM schedule_occurrences
                WHERE scheduled_for < ?
                  AND NOT EXISTS (SELECT 1 FROM runs WHERE id = schedule_occurrences.run_id)
                """,
                (scheduled_instant(cutoff),),
            )
            return cur.rowcount

    def list_recoverable_scheduled_runs(self) -> list[dict[str, Any]]:
        """Startup candidates. Callers must close those with a recovery_error."""
        with self._tx() as conn:  # type: ignore[attr-defined]
            candidates = []
            for row in conn.execute(_QUEUED_SCHEDULE_QUERY + " ORDER BY r.rowid"):
                entry = dict(row)
                del entry["variables_json"]
                entry["recovery_error"] = self._schedule_dispatch_error(conn, row, recovered=True)
                candidates.append(entry)
            return candidates

    @staticmethod
    def _close_queued_schedule(conn: sqlite3.Connection, run_id: str, reason: str,
                               status: Literal["failed", "stopped"]) -> None:
        if conn.execute(
            """UPDATE runs SET status = ?, finished_at = ?, current_step = '', error_message = ?
               WHERE id = ? AND status = 'queued'""",
            (status, utc_now_iso(), reason, run_id),
        ).rowcount:
            conn.execute("UPDATE schedule_occurrences SET reason = ? WHERE run_id = ?", (reason, run_id))

    def fail_schedule_recovery(self, run_id: str, reason: str) -> None:
        with self._tx() as conn:  # type: ignore[attr-defined]
            self._close_queued_schedule(conn, run_id, reason, "failed")

    def dispatch_recovered_schedule(self, run_id: str) -> bool:
        return self.dispatch_queued_schedule(run_id, recovered=True)

    def dispatch_queued_schedule(self, run_id: str, *, recovered: bool) -> bool:
        """Serialize final validation and dispatch with schedule edits and cancellation."""
        with self._tx() as conn:  # type: ignore[attr-defined]
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(_QUEUED_SCHEDULE_QUERY + " AND r.id = ?", (run_id,)).fetchone()
            if row is None:
                return False
            reason = self._schedule_dispatch_error(conn, row, recovered=recovered)
            if reason:
                self._close_queued_schedule(conn, run_id, reason, "failed" if recovered else "stopped")
                return False
            return dispatch_run(conn, run_id)

    def _schedule_dispatch_error(self, conn: sqlite3.Connection, entry: sqlite3.Row, *, recovered: bool) -> str:
        try:
            if entry["dispatched"] or entry["completed_steps"] != 0 or entry["finished_at"] is not None:
                return "排队记录存在已执行痕迹，请手动核对"
            if recovered and not _in_dispatch_window(entry["scheduled_for"]):
                return "超出计划恢复时间窗口，请手动核对"
            cancel = "取消恢复" if recovered else "取消执行"
            row = conn.execute("SELECT * FROM schedules WHERE id = ?", (entry["schedule_id"],)).fetchone()
            if not row or not row["enabled"]:
                return f"计划已删除或停用，{cancel}"
            sch = self._row_to_schedule(row)
            if sch.workflow_id != entry["workflow_id"] or schedule_revision(sch) != entry["schedule_revision"]:
                return f"计划配置已变更，{cancel}"
            if (sch.version_id != entry["version_id"] or sch.version_id != entry["admitted_version_id"]
                    or sch.version_number != entry["version_number"]
                    or sch.version_number != entry["admitted_version_number"]):
                return f"排队请求与计划版本不一致，{cancel}"
            workflow = self._scheduled_workflow(conn, sch)
            if not workflow or workflow_revision(workflow) != entry["workflow_revision"]:
                return f"工作流已删除或变更，{cancel}"
            if not recovered:
                # A live job already holds the exact variables captured at admission.
                return ""
            plain = conn.execute("SELECT key, value_json FROM variables WHERE is_secret = 0")
            global_vars = {v["key"]: json.loads(v["value_json"]) for v in plain}
            merged_vars = {**global_vars, **workflow.variables, **sch.variables}
            entry_vars = json.loads(entry["variables_json"])
            if sch.trigger_type in ("file_watch", "window_watch"):
                dynamic_keys = {
                    "trigger_file", "trigger_filename", "trigger_dir",
                    "trigger_window_title", "trigger_window_hwnd", "trigger_window_process",
                }
                custom_var = str((sch.event_config or {}).get("var_name") or "").strip()
                if custom_var:
                    dynamic_keys.add(custom_var)
                entry_vars = {k: v for k, v in entry_vars.items() if k not in dynamic_keys}
                merged_vars = {k: v for k, v in merged_vars.items() if k not in dynamic_keys}
            if json.dumps(merged_vars, sort_keys=True) != json.dumps(entry_vars, sort_keys=True):
                return "运行变量已变更，取消恢复"
            return ""
        except (ValueError, TypeError, KeyError, OverflowError):
            return "计划或运行配置无法核验，请手动核对"
