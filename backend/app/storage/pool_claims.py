"""SQLite bookkeeping for opt-in, acknowledged consumption of pool items."""
from __future__ import annotations

from datetime import datetime
import secrets
import sqlite3
from itertools import islice
from typing import Any

from app.storage.pool_engine.schema import (
    STATUS_AVAILABLE,
    STATUS_CLAIMED,
    STATUS_CONSUMED,
    STATUS_REVIEW,
    STATUS_TO_INT,
    iso_to_ms,
    pool_table_name,
)


class ClaimConflict(ValueError):
    """A protected row or a stale worker/reviewer cannot perform this change."""


def init_claim_schema(conn: sqlite3.Connection) -> None:
    """Keep per-run outcome totals in `autoforge.db` synced with `pools.data_pool_claims`."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS run_row_outcomes (
            run_id TEXT PRIMARY KEY REFERENCES runs(id) ON DELETE CASCADE,
            auto_confirmed INTEGER NOT NULL DEFAULT 0,
            pending INTEGER NOT NULL DEFAULT 0 CHECK (pending >= 0),
            manual_confirmed INTEGER NOT NULL DEFAULT 0,
            reopened INTEGER NOT NULL DEFAULT 0
        ) WITHOUT ROWID
    """)
    # Only outstanding reviews can be recovered on upgrade. The pool may have
    # been reset, and its consumed rows also include non-reliable reads.
    conn.execute("""
        INSERT INTO run_row_outcomes (run_id, pending)
        SELECT c.run_id, COUNT(*) FROM data_pool_claims c
        WHERE c.started = 1 AND c.review_id IS NOT NULL
          AND EXISTS (SELECT 1 FROM runs WHERE id = c.run_id)
        GROUP BY c.run_id ON CONFLICT(run_id) DO NOTHING
    """)


def begin_write(conn: sqlite3.Connection) -> None:
    # sqlite3 normally starts the transaction only on the first DML statement.
    # Reserve the writer before selecting a row, including across DB instances.
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")


def guard_pool(conn: sqlite3.Connection, pool_id: str, *, schema: str = "") -> None:
    prefix = f"{schema}." if schema else ""
    tbl = pool_table_name(pool_id)
    if conn.execute(
        f"SELECT 1 FROM {prefix}{tbl} WHERE status IN ({STATUS_CLAIMED}, {STATUS_REVIEW}) LIMIT 1",
    ).fetchone():
        raise ClaimConflict("数据表中有执行中或待核对的记录，请先处理这些记录")


def annotate_claims(conn: sqlite3.Connection, items: list[dict[str, Any]], *, schema: str = "") -> None:
    """Expose origin and review ID on the requested page, never the worker token."""
    prefix = f"{schema}." if schema else ""
    pending = {item["id"]: item for item in items if item["status"] in ("claimed", "review")}
    ids = iter(pending)
    while batch := list(islice(ids, 500)):
        marks = ",".join("?" for _ in batch)
        for claim in conn.execute(
            f"SELECT item_id, run_id, step_id, review_id FROM {prefix}data_pool_claims WHERE item_id IN ({marks})",
            batch,
        ):
            item = pending[claim["item_id"]]
            item.update(claim_run_id=claim["run_id"], claim_step_id=claim["step_id"])
            if item["status"] == "review":
                item["review_id"] = claim["review_id"]


def create_claim(
    conn: sqlite3.Connection,
    pool_id: str,
    item_id: str,
    run_id: str,
    step_id: str,
    now: str,
    *,
    schema: str = "",
) -> str:
    prefix = f"{schema}." if schema else ""
    tbl = pool_table_name(pool_id)
    now_ms = iso_to_ms(now) or 0
    cur = conn.execute(
        f"""UPDATE {prefix}{tbl} SET status = ?, updated_at = ?
           WHERE row_uid = ? AND status = ?""",
        (STATUS_CLAIMED, now_ms, item_id, STATUS_AVAILABLE),
    )
    if not cur.rowcount:
        raise ClaimConflict("记录已被领取，请刷新后重试")
    token = secrets.token_urlsafe(32)
    conn.execute(
        f"INSERT INTO {prefix}data_pool_claims (item_id, pool_id, token, run_id, step_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (item_id, pool_id, token, run_id, step_id, now),
    )
    return token


def _count_outcome(conn: sqlite3.Connection, run_id: str, reviewing: bool, consumed: bool) -> None:
    """Each started attempt has one current outcome. The run may already be pruned."""
    if reviewing:
        conn.execute("""
            UPDATE run_row_outcomes SET pending = pending - 1,
                manual_confirmed = manual_confirmed + ?, reopened = reopened + ?
            WHERE run_id = ?
        """, (consumed, not consumed, run_id))
    else:
        conn.execute("""
            INSERT INTO run_row_outcomes (run_id, auto_confirmed, pending)
            SELECT id, ?, ? FROM runs WHERE id = ?
            ON CONFLICT(run_id) DO UPDATE SET
                auto_confirmed = auto_confirmed + excluded.auto_confirmed,
                pending = pending + excluded.pending
        """, (consumed, not consumed, run_id))


def settle_claim(conn: sqlite3.Connection, claim: sqlite3.Row, outcome: str, now: str) -> None:
    """Transition one claim inside an atomic cross-DB write transaction (main + attached pools)."""
    if outcome not in ("available", "consumed", "review"):
        raise ValueError("无效的领取结果")
    reviewing = claim["review_id"] is not None
    if not reviewing:
        if outcome == "available" and claim["started"]:
            raise ClaimConflict("已开始执行的记录需要人工核对后才能释放")
        if outcome == "consumed" and not claim["started"]:
            raise ClaimConflict("未开始执行的记录不能确认完成")
    item_id = claim["item_id"]
    pool_id = claim["pool_id"]
    tbl = pool_table_name(pool_id)
    consumed = outcome == "consumed"
    now_ms = iso_to_ms(now) or 0
    target_status = STATUS_TO_INT[outcome]
    expected_status = STATUS_REVIEW if reviewing else STATUS_CLAIMED
    cur = conn.execute(
        f"""UPDATE pools.{tbl} SET status = ?, consumed_at = ?, consumed_by = ?, updated_at = ?
           WHERE row_uid = ? AND status = ?""",
        (target_status, now_ms if consumed else None, claim["run_id"] if consumed else None,
         now_ms, item_id, expected_status),
    )
    if not cur.rowcount:
        raise ClaimConflict("领取已失效，请刷新后重试")
    if claim["started"]:
        _count_outcome(conn, claim["run_id"], reviewing, consumed)
    # Log only identifiers and the transition. Review may outlive the run history.
    if reviewing or outcome == "review":
        action = "等待人工核对" if not reviewing else ("人工确认已完成" if consumed else "人工重新开放")
        conn.execute(
            """INSERT INTO run_logs (run_id, timestamp, level, step_id, message)
               SELECT id, ?, ?, ?, ? FROM runs WHERE id = ?""",
            (datetime.now().strftime("%H:%M:%S.%f")[:-3], "info" if reviewing else "warn",
             claim["step_id"], f"数据行 {item_id} · {action}", claim["run_id"]),
        )
    if outcome == "review":
        conn.execute(
            "UPDATE pools.data_pool_claims SET token = NULL, review_id = ? WHERE item_id = ?",
            (secrets.token_urlsafe(20), item_id),
        )
    else:
        conn.execute("DELETE FROM pools.data_pool_claims WHERE item_id = ?", (item_id,))
    conn.execute("UPDATE pools.data_pools SET updated_at = ? WHERE id = ?", (now, pool_id))
