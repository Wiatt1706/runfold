"""Idempotent streaming migrator from legacy `autoforge.db` (`data_pool_items`) to `pools.db`."""
from __future__ import annotations

import json
import sqlite3
from typing import Any, Optional

from app.storage.base import utc_now_iso
from app.storage.pool_engine.blobs import BlobStore
from app.storage.pool_engine.schema import (
    STATUS_AVAILABLE,
    STATUS_TO_INT,
    encode_row_values,
    ensure_pool_physical_table,
    field_col_name,
    init_pools_db_schema,
    iso_to_ms,
    pool_table_name,
    rebuild_pool_stats,
)

_BATCH_SIZE = 2000


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?", (name,)
        ).fetchone()
        is not None
    )


def migrate_legacy_pools(
    main_conn: sqlite3.Connection,
    pools_conn: sqlite3.Connection,
    blob_store: Optional[BlobStore] = None,
) -> dict[str, int]:
    """Stream any legacy pool tables out of `main_conn` into `pools_conn` physical tables.

    Safe to call repeatedly on startup; skips immediately when legacy tables are already gone.
    Drops legacy pool tables from `main_conn` once verified so `ATTACH pools.db AS pools`
    resolves unqualified pool table names cleanly to `pools.db`.
    """
    init_pools_db_schema(pools_conn)

    if not _table_exists(main_conn, "data_pools"):
        return {"pools": 0, "rows": 0}

    legacy_pools = main_conn.execute("SELECT * FROM data_pools").fetchall()
    has_fields_tbl = _table_exists(main_conn, "data_fields")
    has_views_tbl = _table_exists(main_conn, "data_views")
    has_items_tbl = _table_exists(main_conn, "data_pool_items")
    has_links_tbl = _table_exists(main_conn, "data_links")
    has_claims_tbl = _table_exists(main_conn, "data_pool_claims")

    migrated_pools = 0
    migrated_rows = 0
    now_ms = iso_to_ms(utc_now_iso()) or 0

    with pools_conn:
        for lp in legacy_pools:
            pid = lp["id"]
            tbl = pool_table_name(pid)
            p_keys = set(lp.keys())
            pools_conn.execute(
                """
                INSERT OR IGNORE INTO data_pools (
                    id, name, description, mode, cycle_cursor,
                    primary_field_id, default_view_id, storage_table,
                    schema_version, fts_enabled, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 2, 0, ?, ?)
                """,
                (
                    pid,
                    lp["name"],
                    lp["description"] or "",
                    lp["mode"] or "consume_once",
                    lp["cycle_cursor"] or 0,
                    lp["primary_field_id"] if "primary_field_id" in p_keys else "",
                    lp["default_view_id"] if "default_view_id" in p_keys else "",
                    tbl,
                    lp["created_at"],
                    lp["updated_at"],
                ),
            )

            fields_list: list[dict[str, Any]] = []
            if has_fields_tbl:
                for lf in main_conn.execute(
                    "SELECT * FROM data_fields WHERE pool_id = ? ORDER BY order_index ASC, created_at ASC",
                    (pid,),
                ).fetchall():
                    cname = field_col_name(lf["id"])
                    pools_conn.execute(
                        """
                        INSERT OR IGNORE INTO data_fields (
                            id, pool_id, name, field_key, field_type, config_json,
                            order_index, is_system, col_name, is_indexed, is_unique,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?)
                        """,
                        (
                            lf["id"],
                            pid,
                            lf["name"],
                            lf["field_key"],
                            lf["field_type"],
                            lf["config_json"],
                            lf["order_index"],
                            lf["is_system"],
                            cname,
                            lf["created_at"],
                            lf["updated_at"],
                        ),
                    )
                    fields_list.append({
                        "id": lf["id"],
                        "name": lf["name"],
                        "field_key": lf["field_key"],
                        "field_type": lf["field_type"],
                        "col_name": cname,
                    })

            if has_views_tbl:
                for lv in main_conn.execute("SELECT * FROM data_views WHERE pool_id = ?", (pid,)).fetchall():
                    pools_conn.execute(
                        """
                        INSERT OR IGNORE INTO data_views (
                            id, pool_id, name, view_type, filters_json, sorts_json,
                            hidden_fields_json, group_by_field_id, order_index,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            lv["id"],
                            pid,
                            lv["name"],
                            lv["view_type"],
                            lv["filters_json"],
                            lv["sorts_json"],
                            lv["hidden_fields_json"],
                            lv["group_by_field_id"],
                            lv["order_index"],
                            lv["created_at"],
                            lv["updated_at"],
                        ),
                    )

            ensure_pool_physical_table(pools_conn, pid, fields_list)

            if has_items_tbl:
                existing_count = pools_conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
                legacy_count = main_conn.execute(
                    "SELECT COUNT(*) FROM data_pool_items WHERE pool_id = ?", (pid,)
                ).fetchone()[0]
                if existing_count == 0 and legacy_count > 0:
                    data_cols = [
                        f["col_name"] for f in fields_list if f["field_type"] not in ("lookup", "rollup")
                    ]
                    base_cols = [
                        "rid", "row_uid", "status", "created_at", "updated_at",
                        "consumed_at", "consumed_by", "last_error", "raw_scalar", "extra_json",
                    ]
                    all_cols = base_cols + data_cols
                    marks = ",".join("?" for _ in all_cols)
                    insert_sql = f"INSERT OR IGNORE INTO {tbl} ({', '.join(all_cols)}) VALUES ({marks})"

                    cur = main_conn.execute(
                        "SELECT * FROM data_pool_items WHERE pool_id = ? ORDER BY seq ASC",
                        (pid,),
                    )
                    while True:
                        batch = cur.fetchmany(_BATCH_SIZE)
                        if not batch:
                            break
                        params_batch: list[tuple[Any, ...]] = []
                        for row in batch:
                            r_keys = set(row.keys())
                            try:
                                parsed = json.loads(row["value_json"])
                            except Exception:
                                parsed = row["raw_text"]
                            col_vals, raw_scalar, extra_json = encode_row_values(parsed, fields_list, blob_store)
                            st_int = STATUS_TO_INT.get(row["status"], STATUS_AVAILABLE)
                            c_ms = iso_to_ms(row["created_at"])
                            if c_ms is None:
                                c_ms = now_ms
                            u_raw = row["updated_at"] if "updated_at" in r_keys else ""
                            u_ms = iso_to_ms(u_raw) if u_raw else 0
                            cons_ms = iso_to_ms(row["consumed_at"])
                            lerr = (row["last_error"] or "") if "last_error" in r_keys else ""
                            tuple_row = [
                                int(row["seq"]),
                                row["id"],
                                st_int,
                                c_ms,
                                u_ms if u_ms is not None else 0,
                                cons_ms,
                                row["consumed_by_run_id"],
                                lerr,
                                raw_scalar,
                                extra_json,
                            ] + [col_vals.get(c) for c in data_cols]
                            params_batch.append(tuple(tuple_row))
                        pools_conn.executemany(insert_sql, params_batch)
                        migrated_rows += len(params_batch)
                    # Verify migrated count matches legacy count before allowing drop
                    new_count = pools_conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
                    if new_count < legacy_count:
                        raise RuntimeError(
                            f"数据池 {pid} 迁移校验失败: expected {legacy_count}, got {new_count}"
                        )
            rebuild_pool_stats(pools_conn, pid)
            migrated_pools += 1

        if has_links_tbl:
            for lk in main_conn.execute("SELECT * FROM data_links").fetchall():
                pools_conn.execute(
                    """
                    INSERT OR IGNORE INTO data_links (
                        id, src_pool_id, src_item_id, src_field_id, dst_pool_id, dst_item_id, seq
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        lk["id"],
                        lk["src_pool_id"],
                        lk["src_item_id"],
                        lk["src_field_id"],
                        lk["dst_pool_id"],
                        lk["dst_item_id"],
                        lk["seq"],
                    ),
                )

        if has_claims_tbl and has_items_tbl:
            for cl in main_conn.execute(
                """
                SELECT c.*, i.pool_id
                FROM data_pool_claims c
                JOIN data_pool_items i ON i.id = c.item_id
                """
            ).fetchall():
                pools_conn.execute(
                    """
                    INSERT OR IGNORE INTO data_pool_claims (
                        item_id, pool_id, token, review_id, run_id, step_id, started, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        cl["item_id"],
                        cl["pool_id"],
                        cl["token"],
                        cl["review_id"],
                        cl["run_id"],
                        cl["step_id"],
                        cl["started"],
                        cl["created_at"],
                    ),
                )

    # All data verified in pools.db — drop legacy pool tables from autoforge.db
    with main_conn:
        main_conn.execute("PRAGMA foreign_keys = OFF;")
        try:
            for legacy_tbl in (
                "data_pool_claims",
                "data_links",
                "data_views",
                "data_fields",
                "data_pool_items",
                "data_pools",
            ):
                main_conn.execute(f"DROP TABLE IF EXISTS main.{legacy_tbl}")
        finally:
            main_conn.execute("PRAGMA foreign_keys = ON;")

    return {"pools": migrated_pools, "rows": migrated_rows}
