"""Durable schedule identities. No workflow source or parameter values live here."""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import sqlite3

from app.models import Schedule, ScheduleCreate, Workflow, WorkflowCreate


MISFIRE_GRACE_SECONDS = 60
OCCURRENCE_RETENTION_DAYS = 7


def init_schedule_schema(conn: sqlite3.Connection) -> None:
    from app.storage.base import ensure_columns

    # Run-log retention must not free a trigger key. Keep the association even
    # after a schedule is deleted, so its queued run can be closed on restart.
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schedule_occurrences (
            schedule_id TEXT NOT NULL,
            scheduled_for TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('admitted', 'skipped', 'missed', 'failed')),
            reason TEXT NOT NULL DEFAULT '',
            run_id TEXT UNIQUE,
            schedule_revision TEXT,
            workflow_revision TEXT,
            created_at TEXT NOT NULL,
            PRIMARY KEY(schedule_id, scheduled_for)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_schedule_occurrences_time ON schedule_occurrences(scheduled_for)"
    )
    # Keep the label alongside the immutable reference for audit even if a run is pruned.
    for table in ("schedules", "schedule_occurrences"):
        ensure_columns(conn, table, {"version_id": "TEXT NOT NULL DEFAULT ''", "version_number": "INTEGER"})
    ensure_columns(conn, "schedules", {
        "timezone": "TEXT NOT NULL DEFAULT ''",
        "catch_up_missed": "INTEGER NOT NULL DEFAULT 0",
        "event_config_json": "TEXT NOT NULL DEFAULT '{}'",
    })
    ensure_columns(conn, "schedule_occurrences", {"retry_count": "INTEGER NOT NULL DEFAULT 0"})


def scheduled_instant(value: datetime) -> str:
    """Represent the same physical tick identically across offsets and DST folds."""
    if value.utcoffset() is None:
        raise ValueError("Scheduled time requires a timezone")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _digest(payload: dict) -> str:
    data = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256(data.encode("utf-8")).hexdigest()


def workflow_revision(workflow: Workflow) -> str:
    return _digest(workflow.model_dump(mode="json", include=set(WorkflowCreate.model_fields)))


def schedule_revision(schedule: Schedule) -> str:
    fields = {*ScheduleCreate.model_fields, "updated_at"}
    if not schedule.version_id:
        # Preserve the hashes of queued draft schedules written before version support.
        fields.remove("version_id")
    if not getattr(schedule, "timezone", ""):
        # Preserve hashes of queued schedules written before per-schedule timezones.
        fields.discard("timezone")
    if not getattr(schedule, "catch_up_missed", False):
        # Preserve hashes of queued schedules written before missed-run catch-up support.
        fields.discard("catch_up_missed")
    if not getattr(schedule, "event_config", None):
        # Preserve hashes of schedules written before local OS event triggers.
        fields.discard("event_config")
    return _digest(schedule.model_dump(mode="json", include=fields))
