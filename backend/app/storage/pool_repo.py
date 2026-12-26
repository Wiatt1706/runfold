"""Consumable/cycle data pools and multidimensional table repository mixin.

Backed by the dedicated `pools.db` Table-per-Pool storage engine (`app.storage.pool_engine`):
- Physical table `dp_<pool_id>` per pool (INTEGER PRIMARY KEY `rid`, 1B status, 8B ms timestamps, typed columns)
- Partial index on `status = 0` for O(log N) queue pickup
- Trigger-maintained O(1) `pool_stats` counters
- SQL pushdown for view filters, sorts, date ranges, `pool_find`, FTS5 trigram search, and Keyset cursor pagination
- Transparent compressed BlobStore for large cells (> 4 KB)
"""
from __future__ import annotations

import json
import random
import sqlite3
from itertools import islice
from typing import Any, Iterable, Iterator, Optional

from app.models import (
    DataFieldCreate,
    DataFieldUpdate,
    DataPoolCreate,
    DataPoolUpdate,
    DataViewCreate,
    DataViewUpdate,
    new_id,
)
from app.storage.base import utc_now_iso
from app.storage.data_tables import (
    PoolRowDict,
    _field_by_identifier,
    _item_display_label,
    _normalize_link_ids,
    build_starter_templates,
    create_field as dt_create_field,
    create_view as dt_create_view,
    delete_field as dt_delete_field,
    delete_view as dt_delete_view,
    infer_fields_from_dicts,
    list_fields as dt_list_fields,
    list_views as dt_list_views,
    match_row_filters,
    resolve_pool_rows,
    sort_resolved_rows,
    sync_item_links,
    update_field as dt_update_field,
    update_view as dt_update_view,
    valid_link_ids,
)
from app.storage.pool_claims import (
    ClaimConflict,
    annotate_claims,
    begin_write,
    create_claim,
    guard_pool,
    settle_claim,
)
from app.storage.pool_engine import (
    STATUS_AVAILABLE,
    STATUS_CLAIMED,
    STATUS_CONSUMED,
    STATUS_REVIEW,
    STATUS_TO_INT,
    compile_find_query,
    compile_pool_query,
    decode_physical_row,
    drop_pool_physical_table,
    encode_cell_value,
    encode_row_values,
    ensure_field_column,
    ensure_field_index,
    ensure_fts_index,
    ensure_pool_physical_table,
    field_col_name,
    fts_table_name,
    iso_to_ms,
    pool_table_name,
    rebuild_pool_stats,
)

_FIND_BATCH_SIZE = 128
_AUTO_FTS_THRESHOLD = 5000
_AUTO_INDEX_THRESHOLD = 2000


def _resolve_batches(
    conn: sqlite3.Connection,
    pool: dict[str, Any],
    items: Iterable[dict[str, Any]],
    fields: list[dict[str, Any]],
    *,
    schema: str = "",
    blob_store: Any = None,
) -> Iterator[dict[str, Any]]:
    """Keep source row IDs in each relation query bounded, even for a full scan."""
    source = iter(items)
    while batch := list(islice(source, _FIND_BATCH_SIZE)):
        yield from resolve_pool_rows(conn, pool, batch, fields, schema=schema, blob_store=blob_store)


class PoolRepositoryMixin:
    def _pool_summary(self, conn: sqlite3.Connection, row: sqlite3.Row, *, schema: str = "") -> dict[str, Any]:
        prefix = f"{schema}." if schema else ""
        pid = row["id"]
        stats = conn.execute(
            f"""
            SELECT total_count, available_count, claimed_count, review_count, consumed_count
            FROM {prefix}pool_stats WHERE pool_id = ?
            """,
            (pid,),
        ).fetchone()
        if stats is None:
            counts = rebuild_pool_stats(conn, pid, schema=schema)
        else:
            counts = dict(stats)
        d = dict(row)
        d.setdefault("primary_field_id", "")
        d.setdefault("default_view_id", "")
        d["fts_enabled"] = bool(d.get("fts_enabled"))
        d.update(counts)
        d["fields"] = dt_list_fields(conn, pid, schema=schema)
        d["views"] = dt_list_views(conn, pid, schema=schema)
        return d

    def _wrap_runtime_value(self, pool_id: str, row_id: str, raw_val: Any) -> Any:
        if isinstance(raw_val, dict):
            return PoolRowDict(raw_val, pool_id=pool_id, row_id=row_id, resolver=self.resolve_row_member)
        return raw_val

    def _decode_row(self, row: sqlite3.Row, pool_id: str, fields: list[dict[str, Any]]) -> dict[str, Any]:
        return decode_physical_row(row, pool_id, fields, getattr(self, "_blob_store", None))

    def _insert_physical_rows(
        self,
        conn: sqlite3.Connection,
        pool_id: str,
        fields: list[dict[str, Any]],
        rows_data: list[tuple[str, Any, int, int, int]],
        *,
        schema: str = "",
    ) -> list[str]:
        """Bulk-insert `(row_uid, item_value, status_int, created_ms, updated_ms)` into `dp_<pool_id>`."""
        if not rows_data:
            return []
        prefix = f"{schema}." if schema else ""
        tbl = ensure_pool_physical_table(conn, pool_id, fields, schema=schema)
        blob_store = getattr(self, "_blob_store", None)
        data_cols = [
            f.get("col_name") or field_col_name(f["id"])
            for f in fields
            if f.get("field_type") not in ("lookup", "rollup")
        ]
        base_cols = ["row_uid", "status", "created_at", "updated_at", "raw_scalar", "extra_json"]
        all_cols = base_cols + data_cols
        marks = ",".join("?" for _ in all_cols)
        sql = f"INSERT INTO {prefix}{tbl} ({', '.join(all_cols)}) VALUES ({marks})"

        params_batch: list[tuple[Any, ...]] = []
        created_ids: list[str] = []
        for row_uid, item, status_int, created_ms, updated_ms in rows_data:
            col_vals, raw_scalar, extra_json = encode_row_values(item, fields, blob_store)
            row_tuple = [row_uid, status_int, created_ms, updated_ms, raw_scalar, extra_json] + [
                col_vals.get(c) for c in data_cols
            ]
            params_batch.append(tuple(row_tuple))
            created_ids.append(row_uid)
        try:
            conn.executemany(sql, params_batch)
        except sqlite3.IntegrityError as exc:
            if "UNIQUE" in str(exc).upper():
                raise ValueError("写入失败：字段值违反唯一索引约束（已存在重复记录）") from exc
            raise
        return created_ids

    def list_pools(self, with_samples: bool = False) -> list[dict[str, Any]]:
        with self._pool_tx() as conn:  # type: ignore[attr-defined]
            rows = conn.execute(
                """
                SELECT p.*,
                    COALESCE(s.total_count, 0) AS total_count,
                    COALESCE(s.available_count, 0) AS available_count,
                    COALESCE(s.claimed_count, 0) AS claimed_count,
                    COALESCE(s.review_count, 0) AS review_count,
                    COALESCE(s.consumed_count, 0) AS consumed_count
                FROM data_pools p
                LEFT JOIN pool_stats s ON s.pool_id = p.id
                ORDER BY p.updated_at DESC
                """
            ).fetchall()
            if not rows:
                return []
            fields_by_pool: dict[str, list[dict[str, Any]]] = {}
            for fr in conn.execute("SELECT * FROM data_fields ORDER BY order_index ASC, created_at ASC").fetchall():
                fields_by_pool.setdefault(fr["pool_id"], []).append(
                    {
                        "id": fr["id"],
                        "pool_id": fr["pool_id"],
                        "name": fr["name"],
                        "field_key": fr["field_key"],
                        "field_type": fr["field_type"],
                        "config": json.loads(fr["config_json"] or "{}"),
                        "order_index": int(fr["order_index"] or 0),
                        "is_system": bool(fr["is_system"]),
                        "col_name": fr["col_name"] or field_col_name(fr["id"]),
                        "is_indexed": bool(fr["is_indexed"]),
                        "is_unique": bool(fr["is_unique"]),
                        "created_at": fr["created_at"],
                        "updated_at": fr["updated_at"],
                    }
                )
            views_by_pool: dict[str, list[dict[str, Any]]] = {}
            for vr in conn.execute("SELECT * FROM data_views ORDER BY order_index ASC, created_at ASC").fetchall():
                views_by_pool.setdefault(vr["pool_id"], []).append(
                    {
                        "id": vr["id"],
                        "pool_id": vr["pool_id"],
                        "name": vr["name"],
                        "view_type": vr["view_type"] or "grid",
                        "filters": json.loads(vr["filters_json"] or "[]"),
                        "sorts": json.loads(vr["sorts_json"] or "[]"),
                        "hidden_fields": json.loads(vr["hidden_fields_json"] or "[]"),
                        "group_by_field_id": vr["group_by_field_id"] or "",
                        "order_index": int(vr["order_index"] or 0),
                        "created_at": vr["created_at"],
                        "updated_at": vr["updated_at"],
                    }
                )
            result = []
            for r in rows:
                pid = r["id"]
                d = dict(r)
                d["fts_enabled"] = bool(d.get("fts_enabled"))
                fields = fields_by_pool.get(pid, [])
                d["fields"] = fields
                d["views"] = views_by_pool.get(pid, [])
                if with_samples:
                    tbl = pool_table_name(pid)
                    try:
                        srow = conn.execute(
                            f"SELECT * FROM {tbl} WHERE status = {STATUS_AVAILABLE} ORDER BY rid ASC LIMIT 1"
                        ).fetchone()
                        if srow is None:
                            srow = conn.execute(f"SELECT * FROM {tbl} ORDER BY rid ASC LIMIT 1").fetchone()
                    except sqlite3.OperationalError:
                        srow = None
                    if srow is not None:
                        decoded = self._decode_row(srow, pid, fields)
                        d["sample_value"] = decoded["value"]
                    else:
                        d["sample_value"] = None
                result.append(d)
            return result

    def get_pool(
        self,
        pool_id_or_name: str,
        include_items: bool = True,
        *,
        page: int | None = None,
        mobile_page: int | None = None,
        status: str = "",
        query: str = "",
        view_id: str = "",
        item_ids: list[str] | None = None,
        sort_field: str = "",
        direction: str = "asc",
        date_field: str = "created_at",
        date_from: str = "",
        date_to: str = "",
        cursor_rid: int | None = None,
    ) -> Optional[dict[str, Any]]:
        with self._pool_tx() as conn:  # type: ignore[attr-defined]
            if not conn.in_transaction:
                conn.execute("BEGIN")
            row = conn.execute(
                "SELECT * FROM data_pools WHERE id = ? OR name = ?",
                (pool_id_or_name, pool_id_or_name),
            ).fetchone()
            if not row:
                return None
            pid = row["id"]
            tbl = ensure_pool_physical_table(conn, pid)
            d = self._pool_summary(conn, row)
            fields = d["fields"]
            blob_store = getattr(self, "_blob_store", None)

            if mobile_page is not None:
                size = 40
                pages = max(1, (d["total_count"] + size - 1) // size)
                page = max(1, min(pages, mobile_page))
                priority = f"(status = {STATUS_REVIEW}) DESC," if d["review_count"] else ""
                items_rows = conn.execute(
                    f"""
                    SELECT * FROM {tbl}
                    ORDER BY {priority} status ASC, rid ASC
                    LIMIT ? OFFSET ?
                    """,
                    (size, (page - 1) * size),
                ).fetchall()
                mobile_items = []
                decoded_batch = [self._decode_row(r, pid, fields) for r in items_rows]
                resolved_batch = resolve_pool_rows(conn, d, decoded_batch, fields, blob_store=blob_store) if fields else decoded_batch
                for item in resolved_batch:
                    entry: dict[str, Any] = {
                        "id": item["id"],
                        "seq": item["seq"],
                        "status": item["status"],
                        "raw_text": (item["raw_text"] or "")[:200],
                    }
                    if fields and isinstance(item["value"], dict):
                        parsed = item["value"]
                        summary_pairs: list[dict[str, str]] = []
                        for f in fields[:4]:
                            fkey = f["field_key"]
                            rv = (item.get("resolved") or {}).get(fkey)
                            if f["field_type"] == "secret_ref":
                                disp = "••••••" if (rv and rv.get("key")) else ""
                            elif f["field_type"] == "link" and isinstance(rv, list):
                                disp = ", ".join(x.get("label", "") for x in rv if x.get("label"))
                            elif rv is not None:
                                disp = str(rv)
                            else:
                                raw_v = parsed.get(fkey, "")
                                disp = "" if raw_v is None else str(raw_v)
                            summary_pairs.append({"name": f["name"], "key": fkey, "type": f["field_type"], "text": disp[:80]})
                        entry["summary_fields"] = summary_pairs
                    mobile_items.append(entry)
                annotate_claims(conn, mobile_items)
                return {**d, "items": mobile_items, "page": page, "pages": pages}

            if include_items:
                active_view = next((v for v in d["views"] if v["id"] == view_id or v["name"] == view_id), None) if view_id else None
                # Zero-knob adaptive FTS5: lazily build trigram index on first search of a large table.
                if (
                    len(query.strip()) >= 3
                    and not d.get("fts_enabled")
                    and d["total_count"] >= _AUTO_FTS_THRESHOLD
                ):
                    try:
                        conn.commit()
                        begin_write(conn)
                        ensure_fts_index(conn, pid, fields, rebuild=True)
                        conn.commit()
                        d["fts_enabled"] = True
                    except sqlite3.DatabaseError:
                        try:
                            conn.rollback()
                        except Exception:
                            pass
                if query.strip():
                    conn.create_function("casefold", 1, str.casefold)
                compiled = compile_pool_query(
                    pid,
                    fields,
                    status=status,
                    query=query,
                    item_ids=item_ids,
                    date_field=date_field,
                    date_from=date_from,
                    date_to=date_to,
                    sort_field=sort_field,
                    direction=direction,
                    view_filters=active_view.get("filters") if active_view else None,
                    view_sorts=active_view.get("sorts") if active_view else None,
                    fts_enabled=bool(d.get("fts_enabled")),
                    has_claims=bool(d["claimed_count"] or d["review_count"]),
                    cursor_rid=cursor_rid,
                )

                if cursor_rid is not None and not compiled.needs_python_post:
                    size = 50
                    rows = conn.execute(
                        f"SELECT * FROM {tbl}{compiled.where_sql}{compiled.order_sql} LIMIT ?",
                        [*compiled.where_args, *compiled.order_args, size + 1],
                    ).fetchall()
                    has_more = len(rows) > size
                    page_rows = rows[:size]
                    items = resolve_pool_rows(
                        conn, d, [self._decode_row(r, pid, fields) for r in page_rows], fields, blob_store=blob_store
                    )
                    annotate_claims(conn, items)
                    d["items"] = items
                    d["has_more"] = has_more
                    d["next_cursor_rid"] = items[-1]["seq"] if (has_more and items) else None
                    return d

                if page is not None and not compiled.needs_python_post:
                    size = 50
                    has_extra_filter = bool(
                        query.strip()
                        or item_ids is not None
                        or date_from
                        or date_to
                        or (active_view and active_view.get("filters"))
                    )
                    if has_extra_filter:
                        matches = conn.execute(
                            f"SELECT COUNT(*) FROM {tbl}{compiled.where_sql}", compiled.where_args
                        ).fetchone()[0]
                    else:
                        matches = d[(status or "total") + "_count"]
                    pages = max(1, (matches + size - 1) // size)
                    page = max(1, min(page, pages))
                    d.update(page=page, pages=pages, matches=matches)
                    rows = conn.execute(
                        f"SELECT * FROM {tbl}{compiled.where_sql}{compiled.order_sql} LIMIT ? OFFSET ?",
                        [*compiled.where_args, *compiled.order_args, size, (page - 1) * size],
                    ).fetchall()
                    d["items"] = resolve_pool_rows(
                        conn, d, [self._decode_row(r, pid, fields) for r in rows], fields, blob_store=blob_store
                    )
                else:
                    rows = conn.execute(
                        f"SELECT * FROM {tbl}{compiled.where_sql}{compiled.order_sql}",
                        [*compiled.where_args, *compiled.order_args],
                    )
                    resolved_items = list(
                        _resolve_batches(
                            conn, d, (self._decode_row(r, pid, fields) for r in rows), fields, blob_store=blob_store
                        )
                    )
                    if compiled.python_filters:
                        resolved_items = [
                            it for it in resolved_items
                            if match_row_filters(it, compiled.python_filters, fields)
                        ]
                    if compiled.python_sorts:
                        resolved_items = sort_resolved_rows(resolved_items, compiled.python_sorts, fields)
                    if page is not None:
                        size = 50
                        matches = len(resolved_items)
                        pages = max(1, (matches + size - 1) // size)
                        page = max(1, min(page, pages))
                        d.update(page=page, pages=pages, matches=matches)
                        start = (page - 1) * size
                        resolved_items = resolved_items[start:start + size]
                    d["items"] = resolved_items
                annotate_claims(conn, d["items"])
            return d

    def create_pool(self, data: DataPoolCreate) -> dict[str, Any]:
        with self._pool_tx() as conn:  # type: ignore[attr-defined]
            pid = self._insert_pool(conn, data)
        return self.get_pool(pid)  # type: ignore

    def _insert_pool(self, conn: sqlite3.Connection, data: DataPoolCreate, *, schema: str = "") -> str:
        prefix = f"{schema}." if schema else ""
        pid = new_id("pool")
        now = utc_now_iso()
        now_ms = iso_to_ms(now) or 0
        tbl = pool_table_name(pid)
        conn.execute(
            f"""
            INSERT INTO {prefix}data_pools (
                id, name, description, mode, cycle_cursor, storage_table, schema_version, fts_enabled, created_at, updated_at
            ) VALUES (?, ?, ?, ?, 0, ?, 2, 0, ?, ?)
            """,
            (pid, data.name.strip(), data.description, data.mode, tbl, now, now),
        )
        ensure_pool_physical_table(conn, pid, schema=schema)

        for fdef in data.fields or []:
            dt_create_field(conn, pid, fdef, now, schema=schema)

        dict_items: list[dict[str, Any]] = []
        filtered_items: list[Any] = []
        for item in data.initial_items or []:
            if item is None or (isinstance(item, str) and not item.strip()):
                continue
            filtered_items.append(item)
            if isinstance(item, dict):
                dict_items.append(item)

        if dict_items:
            infer_fields_from_dicts(conn, pid, dict_items, now, schema=schema)
        fields = dt_list_fields(conn, pid, schema=schema)

        rows_to_insert: list[tuple[str, Any, int, int, int]] = []
        inserted_dicts: list[tuple[str, dict[str, Any]]] = []
        for item in filtered_items:
            iid = new_id("itm")
            rows_to_insert.append((iid, item, STATUS_AVAILABLE, now_ms, now_ms))
            if isinstance(item, dict):
                inserted_dicts.append((iid, item))

        self._insert_physical_rows(conn, pid, fields, rows_to_insert, schema=schema)
        if inserted_dicts and any(f["field_type"] == "link" for f in fields):
            for iid, item in inserted_dicts:
                sync_item_links(conn, pid, iid, item, now, schema=schema)
        return pid

    def update_pool(self, pool_id: str, data: DataPoolUpdate, *, summary: bool = False) -> Optional[dict[str, Any]]:
        old_name = ""
        new_name = ""
        pid = ""
        with self._pool_tx() as conn:  # type: ignore[attr-defined]
            begin_write(conn)
            existing = conn.execute(
                "SELECT * FROM data_pools WHERE id = ? OR name = ?", (pool_id, pool_id)
            ).fetchone()
            if not existing:
                return None
            pid = existing["id"]
            old_name = existing["name"]
            new_name = data.name.strip() if data.name is not None else existing["name"]
            desc = data.description if data.description is not None else existing["description"]
            mode = data.mode if data.mode is not None else existing["mode"]
            primary_fid = data.primary_field_id if data.primary_field_id is not None else existing["primary_field_id"]
            default_vid = data.default_view_id if data.default_view_id is not None else existing["default_view_id"]
            if mode != existing["mode"]:
                guard_pool(conn, pid)
            conn.execute(
                """
                UPDATE data_pools
                SET name = ?, description = ?, mode = ?, primary_field_id = ?, default_view_id = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_name, desc, mode, primary_fid, default_vid, utc_now_iso(), pid),
            )
        synced_ids: list[str] = []
        if new_name and new_name != old_name and hasattr(self, "sync_workflows_for_pool_rename"):
            synced_ids = self.sync_workflows_for_pool_rename(pid, old_name, new_name)  # type: ignore[attr-defined]
        result = self.get_pool(pid, include_items=not summary)
        if result is not None and synced_ids:
            result["synced_workflows"] = len(synced_ids)
        return result

    def delete_pool(self, pool_id: str) -> bool:
        with self._pool_tx() as conn:  # type: ignore[attr-defined]
            begin_write(conn)
            pool = conn.execute("SELECT id FROM data_pools WHERE id = ? OR name = ?", (pool_id, pool_id)).fetchone()
            if not pool:
                return False
            pid = pool["id"]
            guard_pool(conn, pid)
            drop_pool_physical_table(conn, pid)
            cur = conn.execute("DELETE FROM data_pools WHERE id = ?", (pid,))
            deleted = cur.rowcount > 0
        if deleted:
            try:
                with self._pool_tx() as conn:  # type: ignore[attr-defined]
                    conn.execute("PRAGMA incremental_vacuum(128);")
            except sqlite3.DatabaseError:
                pass
        return deleted

    def push_pool_items(self, pool_id_or_name: str, items: list[Any], *, summary: bool = False) -> dict[str, Any]:
        now = utc_now_iso()
        now_ms = iso_to_ms(now) or 0
        with self._pool_tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute(
                "SELECT id FROM data_pools WHERE id = ? OR name = ?",
                (pool_id_or_name, pool_id_or_name),
            ).fetchone()
            if not row:
                raise KeyError(f"配置数据池不存在: {pool_id_or_name}")
            pid = row["id"]
            filtered: list[Any] = []
            dict_items: list[dict[str, Any]] = []
            for item in items:
                if item is None or (isinstance(item, str) and not item.strip()):
                    continue
                filtered.append(item)
                if isinstance(item, dict):
                    dict_items.append(item)
            if dict_items:
                infer_fields_from_dicts(conn, pid, dict_items, now)
            fields = dt_list_fields(conn, pid)
            rows_to_insert: list[tuple[str, Any, int, int, int]] = []
            inserted_dicts: list[tuple[str, dict[str, Any]]] = []
            for item in filtered:
                iid = new_id("itm")
                rows_to_insert.append((iid, item, STATUS_AVAILABLE, now_ms, now_ms))
                if isinstance(item, dict):
                    inserted_dicts.append((iid, item))
            created_ids = self._insert_physical_rows(conn, pid, fields, rows_to_insert)
            if inserted_dicts and any(f["field_type"] == "link" for f in fields):
                for iid, item in inserted_dicts:
                    sync_item_links(conn, pid, iid, item, now)
            conn.execute("UPDATE data_pools SET updated_at = ? WHERE id = ?", (now, pid))
        pool = self.get_pool(pool_id_or_name, include_items=not summary)
        return {"added": len(created_ids), "item_ids": created_ids, "pool": pool}

    def pop_pool_item(
        self,
        pool_id_or_name: str,
        run_id: str = "",
        *,
        view_id: str = "",
        row_id: str = "",
        exclude_ids: Optional[set[str]] = None,
    ) -> Optional[dict[str, Any]]:
        return self._take_pool_item(
            pool_id_or_name, run_id, view_id, row_id, claim_step_id=None, exclude_ids=exclude_ids
        )

    def claim_pool_item(
        self,
        pool_id_or_name: str,
        run_id: str,
        *,
        step_id: str = "",
        view_id: str = "",
        row_id: str = "",
    ) -> Optional[dict[str, Any]]:
        """Reserve an available row. Only the worker gets the token needed to start and finish."""
        if not run_id or not run_id.strip():
            raise ValueError("领取记录需要运行 ID")
        return self._take_pool_item(pool_id_or_name, run_id, view_id, row_id, claim_step_id=step_id or "")

    def _take_pool_item(
        self,
        pool_id_or_name: str,
        run_id: str,
        view_id: str,
        row_id: str,
        *,
        claim_step_id: str | None,
        exclude_ids: Optional[set[str]] = None,
    ) -> Optional[dict[str, Any]]:
        reliable = claim_step_id is not None
        with self._pool_tx() as conn:  # type: ignore[attr-defined]
            begin_write(conn)
            now = utc_now_iso()
            now_ms = iso_to_ms(now) or 0
            pool = conn.execute(
                "SELECT * FROM data_pools WHERE id = ? OR name = ?",
                (pool_id_or_name, pool_id_or_name),
            ).fetchone()
            if not pool:
                raise KeyError(f"配置数据池不存在: {pool_id_or_name}")
            pid = pool["id"]
            mode = pool["mode"]
            if reliable and mode != "consume_once":
                raise ValueError("仅一次性消费的数据表支持确认后消费")
            tbl = ensure_pool_physical_table(conn, pid)
            fields = dt_list_fields(conn, pid)
            blob_store = getattr(self, "_blob_store", None)

            active_view = None
            if view_id:
                views = dt_list_views(conn, pid)
                active_view = next((v for v in views if v["id"] == view_id or v["name"] == view_id), None)
                if not active_view and reliable:
                    raise ValueError("指定的数据表视图不存在")

            def _apply_view_items(decoded_list: list[dict[str, Any]]) -> list[dict[str, Any]]:
                if not active_view:
                    return decoded_list
                resolved = resolve_pool_rows(conn, dict(pool), decoded_list, fields, blob_store=blob_store)
                if active_view.get("filters"):
                    resolved = [it for it in resolved if match_row_filters(it, active_view["filters"], fields)]
                if active_view.get("sorts"):
                    resolved = sort_resolved_rows(resolved, active_view["sorts"], fields)
                return resolved

            remaining = None
            picked_item: Optional[dict[str, Any]] = None
            picked_status_int: int = STATUS_AVAILABLE

            if row_id:
                raw_row = conn.execute(
                    f"SELECT * FROM {tbl} WHERE row_uid = ?",
                    (row_id,),
                ).fetchone()
                if not raw_row or raw_row["status"] in (STATUS_CLAIMED, STATUS_REVIEW):
                    return None
                decoded = self._decode_row(raw_row, pid, fields)
                if reliable and (raw_row["status"] != STATUS_AVAILABLE or not _apply_view_items([decoded])):
                    return None
                picked_item = decoded
                picked_status_int = raw_row["status"]
            elif mode == "consume_once" and not active_view:
                # Hits partial index idx_<pid>_avail in O(log N) constant time!
                raw_row = conn.execute(
                    f"SELECT * FROM {tbl} WHERE status = {STATUS_AVAILABLE} ORDER BY rid ASC LIMIT 1"
                ).fetchone()
                if not raw_row:
                    return None
                picked_item = self._decode_row(raw_row, pid, fields)
                picked_status_int = raw_row["status"]
            else:
                compiled = compile_pool_query(
                    pid,
                    fields,
                    status="available",
                    view_filters=active_view.get("filters") if active_view else None,
                    view_sorts=active_view.get("sorts") if active_view else None,
                )
                if not compiled.needs_python_post and mode == "consume_once":
                    raw_row = conn.execute(
                        f"SELECT * FROM {tbl}{compiled.where_sql}{compiled.order_sql} LIMIT 1",
                        [*compiled.where_args, *compiled.order_args],
                    ).fetchone()
                    if not raw_row:
                        return None
                    picked_item = self._decode_row(raw_row, pid, fields)
                    picked_status_int = raw_row["status"]
                else:
                    avail_rows = conn.execute(
                        f"SELECT * FROM {tbl}{compiled.where_sql}{compiled.order_sql}",
                        [*compiled.where_args, *compiled.order_args],
                    ).fetchall()
                    decoded_avail = [self._decode_row(r, pid, fields) for r in avail_rows]
                    if compiled.needs_python_post:
                        decoded_avail = _apply_view_items(decoded_avail)
                    if not decoded_avail:
                        return None
                    if mode == "consume_once":
                        picked_item = decoded_avail[0]
                    elif mode == "random":
                        remaining = len(decoded_avail)
                        picked_item = random.choice(decoded_avail)
                    else:
                        if exclude_ids is not None:
                            unseen = [r for r in decoded_avail if r["id"] not in exclude_ids]
                            if not unseen:
                                return None
                            picked_item = unseen[0]
                            remaining = max(0, len(unseen) - 1)
                        else:
                            remaining = len(decoded_avail)
                            cursor = int(pool["cycle_cursor"] or 0) % remaining
                            picked_item = decoded_avail[cursor]
                            conn.execute(
                                "UPDATE data_pools SET cycle_cursor = ?, updated_at = ? WHERE id = ?",
                                ((cursor + 1) % remaining, now, pid),
                            )

            assert picked_item is not None
            result = {
                "id": picked_item["id"],
                "pool_id": pid,
                "pool_name": pool["name"],
                "value": self._wrap_runtime_value(pid, picked_item["id"], picked_item["value"]),
                "raw_text": picked_item["raw_text"],
                "mode": mode,
            }
            if mode == "consume_once" and picked_status_int == STATUS_AVAILABLE:
                if claim_step_id is not None:
                    result["claim_token"] = create_claim(conn, pid, picked_item["id"], run_id, claim_step_id, now)
                else:
                    conn.execute(
                        f"""UPDATE {tbl} SET status = ?, consumed_at = ?, consumed_by = ?, updated_at = ?
                           WHERE row_uid = ? AND status = ?""",
                        (STATUS_CONSUMED, now_ms, run_id, now_ms, picked_item["id"], STATUS_AVAILABLE),
                    )
                conn.execute("UPDATE data_pools SET updated_at = ? WHERE id = ?", (now, pid))
            if remaining is None:
                st_row = conn.execute(
                    "SELECT available_count FROM pool_stats WHERE pool_id = ?", (pid,)
                ).fetchone()
                remaining = st_row["available_count"] if st_row else 0
            result["remaining"] = remaining
            return result

    def start_pool_claim(self, claim_token: str) -> None:
        """Persist the point after which an interrupted operation needs a human decision."""
        with self._pool_tx() as conn:  # type: ignore[attr-defined]
            cur = conn.execute(
                "UPDATE data_pool_claims SET started = 1 WHERE token = ? AND started = 0", (claim_token,)
            )
            if not cur.rowcount:
                raise ClaimConflict("领取已失效或已开始")

    def finish_pool_claim(self, claim_token: str, outcome: str) -> None:
        with self._tx() as conn:  # type: ignore[attr-defined]
            begin_write(conn)
            claim = conn.execute(
                "SELECT * FROM pools.data_pool_claims WHERE token = ?", (claim_token,)
            ).fetchone()
            if not claim:
                raise ClaimConflict("领取已失效")
            settle_claim(conn, claim, outcome, utc_now_iso())

    def recover_pool_claims(self, *, run_id: str = "") -> dict[str, int]:
        """Recover a stopped run, or all abandoned claims on exclusive startup."""
        with self._tx() as conn:  # type: ignore[attr-defined]
            begin_write(conn)
            sql = "SELECT * FROM pools.data_pool_claims WHERE token IS NOT NULL"
            if run_id:
                sql += " AND run_id = ?"
            claims = conn.execute(sql, (run_id,) if run_id else ()).fetchall()
            now = utc_now_iso()
            counts = {"released": 0, "review": 0}
            for claim in claims:
                settle_claim(conn, claim, "review" if claim["started"] else "available", now)
                counts["review" if claim["started"] else "released"] += 1
            return counts

    def resolve_pool_claim(
        self, pool_id_or_name: str, row_id: str, review_id: str, decision: str
    ) -> dict[str, Any]:
        if decision not in ("complete", "release"):
            raise ValueError("核对结果只能为 complete 或 release")
        with self._tx() as conn:  # type: ignore[attr-defined]
            begin_write(conn)
            pool = conn.execute(
                "SELECT * FROM pools.data_pools WHERE id = ? OR name = ?",
                (pool_id_or_name, pool_id_or_name),
            ).fetchone()
            if not pool:
                raise KeyError(f"数据表不存在: {pool_id_or_name}")
            pid = pool["id"]
            tbl = pool_table_name(pid)
            if not conn.execute(f"SELECT 1 FROM pools.{tbl} WHERE row_uid = ?", (row_id,)).fetchone():
                raise KeyError("记录不存在")
            claim = conn.execute(
                "SELECT * FROM pools.data_pool_claims WHERE item_id = ? AND review_id = ? AND pool_id = ?",
                (row_id, review_id, pid),
            ).fetchone()
            if not claim:
                raise ClaimConflict("核对请求已过期，请刷新后重试")
            settle_claim(conn, claim, "consumed" if decision == "complete" else "available", utc_now_iso())
            row = conn.execute(f"SELECT * FROM pools.{tbl} WHERE row_uid = ?", (row_id,)).fetchone()
            fields = dt_list_fields(conn, pid, schema="pools")
            decoded = self._decode_row(row, pid, fields)
            return resolve_pool_rows(
                conn, dict(pool), [decoded], fields, schema="pools", blob_store=getattr(self, "_blob_store", None)
            )[0]

    def reset_pool_items(self, pool_id: str, *, summary: bool = False) -> dict[str, Any]:
        now = utc_now_iso()
        now_ms = iso_to_ms(now) or 0
        with self._pool_tx() as conn:  # type: ignore[attr-defined]
            begin_write(conn)
            pool = conn.execute("SELECT id FROM data_pools WHERE id = ? OR name = ?", (pool_id, pool_id)).fetchone()
            if not pool:
                return {}
            pid = pool["id"]
            guard_pool(conn, pid)
            tbl = ensure_pool_physical_table(conn, pid)
            conn.execute(
                f"UPDATE {tbl} SET status = ?, consumed_at = NULL, consumed_by = NULL, updated_at = ?",
                (STATUS_AVAILABLE, now_ms),
            )
            conn.execute("UPDATE data_pools SET cycle_cursor = 0, updated_at = ? WHERE id = ?", (now, pid))
        return self.get_pool(pid, include_items=not summary) or {}

    def clear_consumed_items(self, pool_id: str, *, summary: bool = False) -> dict[str, Any]:
        with self._pool_tx() as conn:  # type: ignore[attr-defined]
            pool = conn.execute("SELECT id FROM data_pools WHERE id = ? OR name = ?", (pool_id, pool_id)).fetchone()
            if not pool:
                return {}
            pid = pool["id"]
            tbl = ensure_pool_physical_table(conn, pid)
            conn.execute(f"DELETE FROM {tbl} WHERE status = ?", (STATUS_CONSUMED,))
            conn.execute("UPDATE data_pools SET updated_at = ? WHERE id = ?", (utc_now_iso(), pid))
        try:
            with self._pool_tx() as conn:  # type: ignore[attr-defined]
                conn.execute("PRAGMA incremental_vacuum(64);")
        except sqlite3.DatabaseError:
            pass
        return self.get_pool(pid, include_items=not summary) or {}

    def edit_pool_item(self, pool_id: str, item_id: str, previous: str, value: Any) -> bool:
        json.dumps(value, ensure_ascii=False, allow_nan=False)
        now = utc_now_iso()
        now_ms = iso_to_ms(now) or 0
        blob_store = getattr(self, "_blob_store", None)
        with self._pool_tx() as conn:  # type: ignore[attr-defined]
            begin_write(conn)
            pool = conn.execute("SELECT id FROM data_pools WHERE id = ? OR name = ?", (pool_id, pool_id)).fetchone()
            if not pool:
                return False
            pid = pool["id"]
            tbl = ensure_pool_physical_table(conn, pid)
            fields = dt_list_fields(conn, pid)
            row = conn.execute(f"SELECT * FROM {tbl} WHERE row_uid = ?", (item_id,)).fetchone()
            if not row:
                return False
            if row["status"] in (STATUS_CLAIMED, STATUS_REVIEW):
                raise ClaimConflict("执行中或待核对的记录无法修改")
            if row["status"] != STATUS_AVAILABLE:
                return False
            decoded = self._decode_row(row, pid, fields)
            if decoded["raw_text"] != previous:
                return False
            if isinstance(value, dict):
                fields = infer_fields_from_dicts(conn, pid, [value], now)
            col_vals, raw_scalar, extra_json = encode_row_values(value, fields, blob_store)
            data_cols = [
                f.get("col_name") or field_col_name(f["id"])
                for f in fields
                if f.get("field_type") not in ("lookup", "rollup")
            ]
            set_clauses = ["updated_at = ?", "raw_scalar = ?", "extra_json = ?"] + [f"{c} = ?" for c in data_cols]
            params = [now_ms, raw_scalar, extra_json] + [col_vals.get(c) for c in data_cols] + [item_id]
            try:
                conn.execute(f"UPDATE {tbl} SET {', '.join(set_clauses)} WHERE row_uid = ?", params)
            except sqlite3.IntegrityError as exc:
                if "UNIQUE" in str(exc).upper():
                    raise ValueError("修改失败：字段值违反唯一索引约束（已存在重复记录）") from exc
                raise
            if isinstance(value, dict):
                sync_item_links(conn, pid, item_id, value, now)
            conn.execute("UPDATE data_pools SET updated_at = ? WHERE id = ?", (now, pid))
            return True

    def create_pool_row(self, pool_id_or_name: str, cells: dict[str, Any], status: str = "available") -> dict[str, Any]:
        now = utc_now_iso()
        now_ms = iso_to_ms(now) or 0
        blob_store = getattr(self, "_blob_store", None)
        with self._pool_tx() as conn:  # type: ignore[attr-defined]
            pool = conn.execute(
                "SELECT * FROM data_pools WHERE id = ? OR name = ?",
                (pool_id_or_name, pool_id_or_name),
            ).fetchone()
            if not pool:
                raise KeyError(f"数据表不存在: {pool_id_or_name}")
            pid = pool["id"]
            fields = dt_list_fields(conn, pid)
            normalized: dict[str, Any] = {}
            for k, v in (cells or {}).items():
                f = _field_by_identifier(fields, str(k))
                if f and f["field_type"] in ("lookup", "rollup"):
                    continue
                normalized[f["field_key"] if f else str(k)] = v
            fields = infer_fields_from_dicts(conn, pid, [normalized], now)
            iid = new_id("itm")
            st_int = STATUS_TO_INT.get(status, STATUS_AVAILABLE) if status in ("available", "consumed") else STATUS_AVAILABLE
            self._insert_physical_rows(conn, pid, fields, [(iid, normalized, st_int, now_ms, now_ms)])
            sync_item_links(conn, pid, iid, normalized, now)
            conn.execute("UPDATE data_pools SET updated_at = ? WHERE id = ?", (now, pid))
            tbl = pool_table_name(pid)
            row = conn.execute(f"SELECT * FROM {tbl} WHERE row_uid = ?", (iid,)).fetchone()
            decoded = self._decode_row(row, pid, fields)
            return resolve_pool_rows(conn, dict(pool), [decoded], fields, blob_store=blob_store)[0]

    def patch_pool_row(
        self,
        pool_id_or_name: str,
        item_id: str,
        *,
        cells: Optional[dict[str, Any]] = None,
        status: Optional[str] = None,
        last_error: Optional[str] = None,
        claim_token: str = "",
    ) -> Optional[dict[str, Any]]:
        now = utc_now_iso()
        now_ms = iso_to_ms(now) or 0
        blob_store = getattr(self, "_blob_store", None)
        with self._pool_tx() as conn:  # type: ignore[attr-defined]
            begin_write(conn)
            pool = conn.execute(
                "SELECT * FROM data_pools WHERE id = ? OR name = ?",
                (pool_id_or_name, pool_id_or_name),
            ).fetchone()
            if not pool:
                raise KeyError(f"数据表不存在: {pool_id_or_name}")
            pid = pool["id"]
            tbl = ensure_pool_physical_table(conn, pid)
            item = conn.execute(f"SELECT * FROM {tbl} WHERE row_uid = ?", (item_id,)).fetchone()
            if not item:
                return None
            if item["status"] == STATUS_REVIEW:
                raise ClaimConflict("待核对记录无法修改")
            if claim_token or item["status"] == STATUS_CLAIMED:
                owner = conn.execute(
                    "SELECT 1 FROM data_pool_claims WHERE item_id = ? AND token = ?",
                    (item_id, claim_token),
                ).fetchone()
                if not owner or item["status"] != STATUS_CLAIMED:
                    raise ClaimConflict("只有领取记录的任务可以修改该记录")
                if status is not None or last_error is not None:
                    raise ClaimConflict("执行中的任务只能修改单元格")

            fields = dt_list_fields(conn, pid)
            if cells is not None:
                decoded = self._decode_row(item, pid, fields)
                cur_val = decoded["value"]
                if not isinstance(cur_val, dict):
                    primary = next((f for f in fields if f["id"] == pool["primary_field_id"]), None)
                    cur_val = {primary["field_key"]: cur_val} if primary else {}
                new_keys_dict: dict[str, Any] = {}
                for k, v in cells.items():
                    f = _field_by_identifier(fields, str(k))
                    if f:
                        if f["field_type"] in ("lookup", "rollup"):
                            continue
                        cur_val[f["field_key"]] = v
                    else:
                        cur_val[str(k)] = v
                        new_keys_dict[str(k)] = v
                if new_keys_dict:
                    fields = infer_fields_from_dicts(conn, pid, [new_keys_dict], now)
                col_vals, raw_scalar, extra_json = encode_row_values(cur_val, fields, blob_store)
                data_cols = [
                    f.get("col_name") or field_col_name(f["id"])
                    for f in fields
                    if f.get("field_type") not in ("lookup", "rollup")
                ]
                set_clauses = ["updated_at = ?", "raw_scalar = ?", "extra_json = ?"] + [f"{c} = ?" for c in data_cols]
                params = [now_ms, raw_scalar, extra_json] + [col_vals.get(c) for c in data_cols] + [item_id]
                try:
                    conn.execute(f"UPDATE {tbl} SET {', '.join(set_clauses)} WHERE row_uid = ?", params)
                except sqlite3.IntegrityError as exc:
                    if "UNIQUE" in str(exc).upper():
                        raise ValueError("更新失败：字段值违反唯一索引约束（已存在重复记录）") from exc
                    raise
                sync_item_links(conn, pid, item_id, cur_val, now)

            if status in ("available", "consumed"):
                if status == "available":
                    conn.execute(
                        f"UPDATE {tbl} SET status = ?, consumed_at = NULL, consumed_by = NULL, updated_at = ? WHERE row_uid = ?",
                        (STATUS_AVAILABLE, now_ms, item_id),
                    )
                else:
                    conn.execute(
                        f"UPDATE {tbl} SET status = ?, consumed_at = COALESCE(consumed_at, ?), updated_at = ? WHERE row_uid = ?",
                        (STATUS_CONSUMED, now_ms, now_ms, item_id),
                    )

            if last_error is not None:
                conn.execute(
                    f"UPDATE {tbl} SET last_error = ?, updated_at = ? WHERE row_uid = ?",
                    (str(last_error), now_ms, item_id),
                )

            conn.execute("UPDATE data_pools SET updated_at = ? WHERE id = ?", (now, pid))
            updated = conn.execute(f"SELECT * FROM {tbl} WHERE row_uid = ?", (item_id,)).fetchone()
            final_fields = dt_list_fields(conn, pid)
            decoded_u = self._decode_row(updated, pid, final_fields)
            return resolve_pool_rows(conn, dict(pool), [decoded_u], final_fields, blob_store=blob_store)[0]

    def find_pool_rows(
        self,
        pool_id_or_name: str,
        *,
        field_ident: str = "",
        op: str = "eq",
        value: Any = "",
        status: str = "",
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        blob_store = getattr(self, "_blob_store", None)
        with self._pool_tx() as conn:  # type: ignore[attr-defined]
            pool = conn.execute(
                "SELECT * FROM data_pools WHERE id = ? OR name = ?",
                (pool_id_or_name, pool_id_or_name),
            ).fetchone()
            if not pool:
                raise KeyError(f"数据表不存在: {pool_id_or_name}")
            pid = pool["id"]
            tbl = ensure_pool_physical_table(conn, pid)
            fields = dt_list_fields(conn, pid)
            # Zero-knob adaptive column index: auto-index hot lookup/range columns on large tables.
            if field_ident and op in ("eq", "gt", "gte", "lt", "lte"):
                target_field = _field_by_identifier(fields, str(field_ident).strip())
                if (
                    target_field
                    and target_field["field_type"] in ("text", "number", "select", "boolean")
                    and not target_field.get("is_indexed")
                    and not target_field.get("is_unique")
                ):
                    st_row = conn.execute("SELECT total_count FROM pool_stats WHERE pool_id = ?", (pid,)).fetchone()
                    if st_row and st_row["total_count"] >= _AUTO_INDEX_THRESHOLD:
                        try:
                            ensure_field_index(conn, pid, target_field, unique=False)
                            conn.execute("UPDATE data_fields SET is_indexed = 1 WHERE id = ?", (target_field["id"],))
                            target_field["is_indexed"] = True
                        except sqlite3.DatabaseError:
                            pass
            compiled = compile_find_query(
                fields,
                field_ident=field_ident,
                op=op,
                value=value,
                status=status,
            )
            max_limit = max(1, limit)
            if not compiled.needs_python_post:
                rows = conn.execute(
                    f"SELECT * FROM {tbl}{compiled.where_sql}{compiled.order_sql} LIMIT ?",
                    [*compiled.where_args, max_limit],
                ).fetchall()
                decoded = [self._decode_row(r, pid, fields) for r in rows]
                matched = list(_resolve_batches(conn, dict(pool), decoded, fields, blob_store=blob_store))
            else:
                rows = conn.execute(
                    f"SELECT * FROM {tbl}{compiled.where_sql}{compiled.order_sql}",
                    compiled.where_args,
                )
                items = _resolve_batches(
                    conn, dict(pool), (self._decode_row(r, pid, fields) for r in rows), fields, blob_store=blob_store
                )
                matches = (it for it in items if match_row_filters(it, compiled.python_filters, fields))
                matched = list(islice(matches, max_limit))
            for it in matched:
                it["runtime_value"] = self._wrap_runtime_value(pid, it["id"], it["value"])
            return matched

    def resolve_row_member(
        self,
        pool_id: str,
        row_id: str,
        member_name: str,
        secrets_map: Optional[dict[str, str]] = None,
        visited: Optional[set[tuple[str, str]]] = None,
    ) -> tuple[bool, Any]:
        if member_name == "_id":
            return True, row_id
        if member_name == "_pool_id":
            return True, pool_id
        seen = visited or set()
        blob_store = getattr(self, "_blob_store", None)
        with self._pool_tx() as conn:  # type: ignore[attr-defined]
            tbl = pool_table_name(pool_id)
            try:
                row = conn.execute(f"SELECT * FROM {tbl} WHERE row_uid = ?", (row_id,)).fetchone()
            except sqlite3.OperationalError:
                return False, None
            if not row:
                return False, None
            fields = dt_list_fields(conn, pool_id)
            decoded = self._decode_row(row, pool_id, fields)
            val = decoded["value"]
            f = _field_by_identifier(fields, member_name)
            if not f:
                if isinstance(val, dict) and member_name in val:
                    return True, val[member_name]
                return False, None

            guard = (row_id, f["id"])
            if guard in seen or (row_id, f["field_key"]) in seen or (row_id, f["name"]) in seen:
                return True, None
            next_seen = seen | {guard, (row_id, f["field_key"]), (row_id, f["name"])}
            ftype = f["field_type"]
            val_dict = val if isinstance(val, dict) else {}

            if ftype == "secret_ref":
                skey = str(val_dict.get(f["field_key"]) or val_dict.get(f["name"]) or "")
                if not skey:
                    return True, ""
                if secrets_map is not None:
                    return True, secrets_map.get(skey, "")
                with self._tx() as main_conn:  # type: ignore[attr-defined]
                    srow = main_conn.execute("SELECT value_json, is_secret FROM variables WHERE key = ?", (skey,)).fetchone()
                if not srow:
                    return True, ""
                return True, self._cipher.decrypt(srow["value_json"]) if srow["is_secret"] else json.loads(srow["value_json"])  # type: ignore[attr-defined]

            if ftype == "link":
                link_rows = conn.execute(
                    "SELECT dst_pool_id, dst_item_id FROM data_links WHERE src_item_id = ? AND src_field_id = ? ORDER BY seq ASC",
                    (row_id, f["id"]),
                ).fetchall()
                dst_pool_id = str(f["config"].get("target_pool_id") or "")
                link_pairs = [(r["dst_pool_id"], r["dst_item_id"]) for r in link_rows]
                if not link_pairs and dst_pool_id:
                    link_pairs = [(dst_pool_id, lid) for lid in _normalize_link_ids(val_dict.get(f["field_key"]), allow_multiple=True)]
                linked_objs: list[Any] = []
                ids_by_pool: dict[str, list[str]] = {}
                for dpid, did in link_pairs:
                    ids_by_pool.setdefault(dpid, []).append(did)
                dst_rows_map: dict[str, dict[str, Any]] = {}
                for dpid, dids in ids_by_pool.items():
                    dtbl = pool_table_name(dpid)
                    dfields = dt_list_fields(conn, dpid)
                    marks = ",".join("?" for _ in dids)
                    try:
                        for dr in conn.execute(f"SELECT * FROM {dtbl} WHERE row_uid IN ({marks})", dids).fetchall():
                            dec = self._decode_row(dr, dpid, dfields)
                            dst_rows_map[dec["id"]] = dec
                    except sqlite3.OperationalError:
                        continue
                for dpid, did in link_pairs:
                    dec = dst_rows_map.get(did)
                    if not dec:
                        continue
                    dval = dec["value"]
                    if isinstance(dval, dict):
                        linked_objs.append(
                            PoolRowDict(dval, pool_id=dpid, row_id=did, resolver=self.resolve_row_member)
                        )
                    else:
                        linked_objs.append(dval)
                if f["config"].get("allow_multiple"):
                    return True, linked_objs
                return True, (linked_objs[0] if linked_objs else None)

            if ftype in ("lookup", "rollup"):
                pool_row = conn.execute("SELECT * FROM data_pools WHERE id = ?", (pool_id,)).fetchone()
                if not pool_row:
                    return False, None
                if ftype == "lookup":
                    l_fid = str(f["config"].get("link_field_id") or "")
                    t_fid = str(f["config"].get("target_field_id") or "")
                    lf = next((x for x in fields if x["id"] == l_fid), None)
                    if not lf:
                        return True, None
                    _, linked = self.resolve_row_member(pool_id, row_id, lf["field_key"], secrets_map, next_seen)
                    if linked is None:
                        return True, ([] if lf["config"].get("allow_multiple") else None)
                    targets = linked if isinstance(linked, list) else [linked]
                    out = []
                    for tgt in targets:
                        if isinstance(tgt, PoolRowDict):
                            found_t, tval = self.resolve_row_member(tgt._pool_id, tgt._row_id, t_fid, secrets_map, next_seen)
                            if found_t:
                                out.append(tval)
                    return True, (out if lf["config"].get("allow_multiple") else (out[0] if out else None))
                enriched = resolve_pool_rows(conn, dict(pool_row), [decoded], fields, blob_store=blob_store)
                return True, enriched[0].get("resolved", {}).get(f["field_key"])

            return True, val_dict.get(f["field_key"], val_dict.get(f["name"]))

    def create_pool_field(self, pool_id_or_name: str, data: DataFieldCreate) -> dict[str, Any]:
        now = utc_now_iso()
        with self._pool_tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute("SELECT id FROM data_pools WHERE id = ? OR name = ?", (pool_id_or_name, pool_id_or_name)).fetchone()
            if not row:
                raise KeyError(f"数据表不存在: {pool_id_or_name}")
            return dt_create_field(conn, row["id"], data, now)

    def update_pool_field(self, pool_id_or_name: str, field_id: str, data: DataFieldUpdate) -> Optional[dict[str, Any]]:
        now = utc_now_iso()
        with self._pool_tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute("SELECT id FROM data_pools WHERE id = ? OR name = ?", (pool_id_or_name, pool_id_or_name)).fetchone()
            if not row:
                return None
            return dt_update_field(conn, row["id"], field_id, data, now)

    def delete_pool_field(self, pool_id_or_name: str, field_id: str) -> bool:
        now = utc_now_iso()
        with self._pool_tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute("SELECT id FROM data_pools WHERE id = ? OR name = ?", (pool_id_or_name, pool_id_or_name)).fetchone()
            if not row:
                return False
            return dt_delete_field(conn, row["id"], field_id, now)

    def reorder_pool_fields(self, pool_id_or_name: str, field_ids: list[str]) -> list[dict[str, Any]]:
        now = utc_now_iso()
        with self._pool_tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute("SELECT id FROM data_pools WHERE id = ? OR name = ?", (pool_id_or_name, pool_id_or_name)).fetchone()
            if not row:
                raise KeyError(f"数据表不存在: {pool_id_or_name}")
            pid = row["id"]
            for idx, fid in enumerate(field_ids):
                conn.execute(
                    "UPDATE data_fields SET order_index = ?, updated_at = ? WHERE pool_id = ? AND id = ?",
                    (idx, now, pid, fid),
                )
            conn.execute("UPDATE data_pools SET updated_at = ? WHERE id = ?", (now, pid))
            return dt_list_fields(conn, pid)

    def create_pool_view(self, pool_id_or_name: str, data: DataViewCreate) -> dict[str, Any]:
        now = utc_now_iso()
        with self._pool_tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute("SELECT id FROM data_pools WHERE id = ? OR name = ?", (pool_id_or_name, pool_id_or_name)).fetchone()
            if not row:
                raise KeyError(f"数据表不存在: {pool_id_or_name}")
            return dt_create_view(conn, row["id"], data, now)

    def update_pool_view(self, pool_id_or_name: str, view_id: str, data: DataViewUpdate) -> Optional[dict[str, Any]]:
        now = utc_now_iso()
        with self._pool_tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute("SELECT id FROM data_pools WHERE id = ? OR name = ?", (pool_id_or_name, pool_id_or_name)).fetchone()
            if not row:
                return None
            return dt_update_view(conn, row["id"], view_id, data, now)

    def delete_pool_view(self, pool_id_or_name: str, view_id: str) -> bool:
        with self._pool_tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute("SELECT id FROM data_pools WHERE id = ? OR name = ?", (pool_id_or_name, pool_id_or_name)).fetchone()
            if not row:
                return False
            return dt_delete_view(conn, row["id"], view_id)

    def preview_pool_links(self, pool_id: str, links: dict[str, list[str]]) -> dict[str, Any]:
        """Resolve unsaved links with the same lookup and rollup rules as persisted rows."""
        with self._pool_tx() as conn:  # type: ignore[attr-defined]
            pool = conn.execute("SELECT * FROM data_pools WHERE id = ?", (pool_id,)).fetchone()
            if not pool:
                raise KeyError(pool_id)
            fields = [f for f in dt_list_fields(conn, pool_id) if f["field_type"] in ("link", "lookup", "rollup")]
            cells = {
                f["field_key"]: valid_link_ids(conn, f["config"], links.get(f["field_key"]))
                for f in fields if f["field_type"] == "link"
            }
            draft = {"id": "", "value": cells}
            return resolve_pool_rows(
                conn, dict(pool), [draft], fields, blob_store=getattr(self, "_blob_store", None)
            )[0]["resolved"]

    def get_link_options(
        self, pool_id_or_name: str, query: str = "", limit: int = 40, offset: int = 0, display_field: str = "",
    ) -> list[dict[str, Any]]:
        with self._pool_tx() as conn:  # type: ignore[attr-defined]
            pool = conn.execute("SELECT * FROM data_pools WHERE id = ? OR name = ?", (pool_id_or_name, pool_id_or_name)).fetchone()
            if not pool:
                return []
            pid = pool["id"]
            tbl = ensure_pool_physical_table(conn, pid)
            fields = dt_list_fields(conn, pid)
            display = next((f for f in fields if f["id"] == display_field and f["field_type"] in (
                "text", "number", "boolean", "select", "multi_select",
            )), None)
            q = query.strip().casefold()
            sql = f"SELECT * FROM {tbl} ORDER BY status ASC, rid ASC"
            if q:
                rows = conn.execute(sql)
            else:
                rows = conn.execute(sql + " LIMIT ? OFFSET ?", (limit, offset))
                offset = 0
            out: list[dict[str, Any]] = []
            for r in rows:
                it = self._decode_row(r, pid, fields)
                label = _item_display_label(it, pool["primary_field_id"] or "", fields)
                if q and q != f"#{it['seq']}" and q not in label.casefold() and q not in (it["raw_text"] or "").casefold():
                    continue
                if offset > 0:
                    offset -= 1
                    continue
                option = {"id": it["id"], "seq": it["seq"], "label": label, "status": it["status"]}
                if display and isinstance(it["value"], dict):
                    option["display"] = it["value"].get(display["field_key"])
                out.append(option)
                if len(out) >= limit:
                    break
            return out

    def create_table_template(self, template_key: str) -> dict[str, Any]:
        return build_starter_templates(self, template_key)

    def delete_pool_items(self, pool_id: str, item_ids: list[str]) -> None:
        if not item_ids:
            return
        with self._pool_tx() as conn:  # type: ignore[attr-defined]
            begin_write(conn)
            pool = conn.execute("SELECT id FROM data_pools WHERE id = ? OR name = ?", (pool_id, pool_id)).fetchone()
            if not pool:
                return
            pid = pool["id"]
            tbl = ensure_pool_physical_table(conn, pid)
            marks = ",".join("?" for _ in item_ids)
            cur = conn.execute(
                f"DELETE FROM {tbl} WHERE row_uid IN ({marks}) AND status IN ({STATUS_AVAILABLE}, {STATUS_CONSUMED})",
                item_ids,
            )
            if cur.rowcount != len(item_ids):
                if conn.execute(
                    f"SELECT 1 FROM {tbl} WHERE row_uid IN ({marks}) AND status IN ({STATUS_CLAIMED}, {STATUS_REVIEW}) LIMIT 1",
                    item_ids,
                ).fetchone():
                    raise ClaimConflict("执行中或待核对的记录不能删除")
                raise ValueError("部分记录不存在或不属于当前数据表")
            conn.execute(f"DELETE FROM data_links WHERE src_item_id IN ({marks}) OR dst_item_id IN ({marks})", [*item_ids, *item_ids])
            conn.execute("UPDATE data_pools SET updated_at = ? WHERE id = ?", (utc_now_iso(), pid))

    def delete_pool_item(self, item_id: str) -> bool:
        with self._pool_tx() as conn:  # type: ignore[attr-defined]
            begin_write(conn)
            for p in conn.execute("SELECT id FROM data_pools").fetchall():
                pid = p["id"]
                tbl = pool_table_name(pid)
                try:
                    cur = conn.execute(
                        f"DELETE FROM {tbl} WHERE row_uid = ? AND status IN ({STATUS_AVAILABLE}, {STATUS_CONSUMED})",
                        (item_id,),
                    )
                except sqlite3.OperationalError:
                    continue
                if cur.rowcount > 0:
                    conn.execute("DELETE FROM data_links WHERE src_item_id = ? OR dst_item_id = ?", (item_id, item_id))
                    conn.execute("UPDATE data_pools SET updated_at = ? WHERE id = ?", (utc_now_iso(), pid))
                    return True
                if conn.execute(f"SELECT 1 FROM {tbl} WHERE row_uid = ?", (item_id,)).fetchone():
                    raise ClaimConflict("执行中或待核对的记录不能删除")
            return False

    def toggle_pool_fts(self, pool_id_or_name: str, enabled: bool) -> dict[str, Any]:
        """Enable or disable FTS5 trigram full-text index on a pool's physical table."""
        with self._pool_tx() as conn:  # type: ignore[attr-defined]
            begin_write(conn)
            pool = conn.execute(
                "SELECT id FROM data_pools WHERE id = ? OR name = ?", (pool_id_or_name, pool_id_or_name)
            ).fetchone()
            if not pool:
                raise KeyError(f"数据表不存在: {pool_id_or_name}")
            pid = pool["id"]
            fields = dt_list_fields(conn, pid)
            if enabled:
                ensure_fts_index(conn, pid, fields, rebuild=True)
            else:
                fts = fts_table_name(pid)
                suf = pid.replace("-", "_")
                for trg in (f"trg_{suf}_fts_ai", f"trg_{suf}_fts_au", f"trg_{suf}_fts_ad"):
                    conn.execute(f"DROP TRIGGER IF EXISTS {trg}")
                conn.execute(f"DROP TABLE IF EXISTS {fts}")
                conn.execute("UPDATE data_pools SET fts_enabled = 0, updated_at = ? WHERE id = ?", (utc_now_iso(), pid))
        return self.get_pool(pid, include_items=False) or {}

    def get_pool_storage_stats(self) -> dict[str, Any]:
        """Return diagnostic metrics for the `pools.db` engine and content-addressed blob store."""
        pools_path = self._pools_db_path()  # type: ignore[attr-defined]
        blob_stats = self._blob_store.stats() if hasattr(self, "_blob_store") else {"count": 0, "disk_bytes": 0}
        with self._pool_tx() as conn:  # type: ignore[attr-defined]
            page_size = conn.execute("PRAGMA page_size").fetchone()[0]
            page_count = conn.execute("PRAGMA page_count").fetchone()[0]
            freelist_count = conn.execute("PRAGMA freelist_count").fetchone()[0]
            totals = conn.execute(
                """
                SELECT COUNT(*) AS pool_count,
                       COALESCE(SUM(total_count), 0) AS total_rows,
                       COALESCE(SUM(available_count), 0) AS available_rows
                FROM pool_stats
                """
            ).fetchone()
        return {
            "engine": "sqlite-table-per-pool-v2",
            "db_path": str(pools_path),
            "db_size_bytes": pools_path.stat().st_size if pools_path.is_file() else 0,
            "page_size": page_size,
            "page_count": page_count,
            "freelist_pages": freelist_count,
            "pool_count": totals["pool_count"],
            "total_rows": totals["total_rows"],
            "available_rows": totals["available_rows"],
            "blobs": blob_stats,
        }
