"""Consumable/cycle data pools and multidimensional table repository mixin."""
from __future__ import annotations

import json
import random
import sqlite3
from itertools import islice
from typing import Any, Iterable, Iterator, Optional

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
    row_to_field as dt_row_to_field,
    row_to_view as dt_row_to_view,
    sort_resolved_rows,
    sync_item_links,
    update_field as dt_update_field,
    update_view as dt_update_view,
    valid_link_ids,
)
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
from app.storage.pool_claims import (
    ClaimConflict,
    annotate_claims,
    begin_write,
    create_claim,
    guard_pool,
    settle_claim,
)


_FIND_BATCH_SIZE = 128
_COUNTS_SQL = """
    COUNT(*) AS total_count,
    COUNT(CASE WHEN status = 'available' THEN 1 END) AS available_count,
    COUNT(CASE WHEN status = 'consumed' THEN 1 END) AS consumed_count,
    COUNT(CASE WHEN status = 'claimed' THEN 1 END) AS claimed_count,
    COUNT(CASE WHEN status = 'review' THEN 1 END) AS review_count
"""
_CLAIM_SQL = """
    SELECT c.*, i.pool_id FROM data_pool_claims c
    JOIN data_pool_items i ON i.id = c.item_id
"""


def _resolve_batches(
    conn: sqlite3.Connection,
    pool: dict[str, Any],
    items: Iterable[dict[str, Any]],
    fields: list[dict[str, Any]],
) -> Iterator[dict[str, Any]]:
    """Keep source row IDs in each relation query bounded, even for a full scan."""
    source = iter(items)
    while batch := list(islice(source, _FIND_BATCH_SIZE)):
        yield from resolve_pool_rows(conn, pool, batch, fields)


class PoolRepositoryMixin:
    def _pool_summary(self, conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        pid = row["id"]
        counts = conn.execute(f"SELECT {_COUNTS_SQL} FROM data_pool_items WHERE pool_id = ?", (pid,)).fetchone()
        d = dict(row)
        d.setdefault("primary_field_id", "")
        d.setdefault("default_view_id", "")
        d.update(counts)
        d["fields"] = dt_list_fields(conn, pid)
        d["views"] = dt_list_views(conn, pid)
        return d

    def _wrap_runtime_value(self, pool_id: str, row_id: str, raw_val: Any) -> Any:
        if isinstance(raw_val, dict):
            return PoolRowDict(raw_val, pool_id=pool_id, row_id=row_id, resolver=self.resolve_row_member)
        return raw_val

    def _row_to_item_dict(self, it: sqlite3.Row) -> dict[str, Any]:
        keys = it.keys()
        return {
            "id": it["id"],
            "seq": it["seq"],
            "value": json.loads(it["value_json"]),
            "raw_text": it["raw_text"],
            "status": it["status"],
            "consumed_at": it["consumed_at"],
            "consumed_by_run_id": it["consumed_by_run_id"],
            "created_at": it["created_at"],
            "updated_at": it["updated_at"] if "updated_at" in keys else "",
            "last_error": it["last_error"] if "last_error" in keys else "",
        }

    def list_pools(self, *, with_samples: bool = False) -> list[dict[str, Any]]:
        """Fetch all multidimensional tables + aggregated item counts + schemas in O(1) queries."""
        with self._tx() as conn:  # type: ignore[attr-defined]
            # The recorder needs one example per table. Use the same indexed order as
            # get_pool (available first), without loading every row and resolving links.
            sample = """, (SELECT value_json FROM data_pool_items
                           WHERE pool_id = p.id ORDER BY status, seq LIMIT 1) AS sample_json""" if with_samples else ""
            rows = conn.execute(f"SELECT p.*{sample} FROM data_pools p ORDER BY p.updated_at DESC").fetchall()
            if not rows:
                return []
            counts_by_pool = {
                row["pool_id"]: {key: row[key] for key in row.keys() if key != "pool_id"}
                for row in conn.execute(f"SELECT pool_id, {_COUNTS_SQL} FROM data_pool_items GROUP BY pool_id")
            }

            fields_by_pool: dict[str, list[dict[str, Any]]] = {}
            for fr in conn.execute("SELECT * FROM data_fields ORDER BY order_index ASC, created_at ASC").fetchall():
                fields_by_pool.setdefault(fr["pool_id"], []).append(dt_row_to_field(fr))

            views_by_pool: dict[str, list[dict[str, Any]]] = {}
            for vr in conn.execute("SELECT * FROM data_views ORDER BY order_index ASC, created_at ASC").fetchall():
                views_by_pool.setdefault(vr["pool_id"], []).append(dt_row_to_view(vr))

            out: list[dict[str, Any]] = []
            for row in rows:
                pid = row["id"]
                d = dict(row)
                if with_samples:
                    d["sample_value"] = json.loads(d.pop("sample_json") or "null")
                d.setdefault("primary_field_id", "")
                d.setdefault("default_view_id", "")
                d.update(counts_by_pool.get(pid, {
                    "total_count": 0, "available_count": 0, "consumed_count": 0,
                    "claimed_count": 0, "review_count": 0,
                }))
                d["fields"] = fields_by_pool.get(pid, [])
                d["views"] = views_by_pool.get(pid, [])
                out.append(d)
            return out

    def get_pool(self, pool_id_or_name: str, include_items: bool = True, *,
                 mobile_page: int | None = None, page: int | None = None,
                 query: str = "", status: str = "", view_id: str = "",
                 sort_field: str = "", direction: str = "asc") -> Optional[dict[str, Any]]:
        with self._tx() as conn:  # type: ignore[attr-defined]
            # Keep counts, page rows and their claim metadata on one WAL snapshot.
            if not conn.in_transaction:
                conn.execute("BEGIN")
            row = conn.execute(
                "SELECT * FROM data_pools WHERE id = ? OR name = ?",
                (pool_id_or_name, pool_id_or_name),
            ).fetchone()
            if not row:
                return None
            d = self._pool_summary(conn, row)
            fields = d["fields"]
            if mobile_page is not None:
                size = 40
                pages = max(1, (d["total_count"] + size - 1) // size)
                page = max(1, min(pages, mobile_page))
                # The mobile list has no status filter. Keep the indexed order for
                # ordinary tables and put pending decisions first when present.
                priority = "(status = 'review') DESC," if d["review_count"] else ""
                items_rows = conn.execute(
                    f"""
                    SELECT id, seq, status, substr(raw_text, 1, 200) AS raw_text, value_json
                    FROM data_pool_items WHERE pool_id = ?
                    ORDER BY {priority} status, seq
                    LIMIT ? OFFSET ?
                    """,
                    (row["id"], size, (page - 1) * size),
                ).fetchall()
                mobile_items = []
                for item in items_rows:
                    entry: dict[str, Any] = {
                        "id": item["id"],
                        "seq": item["seq"],
                        "status": item["status"],
                        "raw_text": item["raw_text"],
                    }
                    if fields:
                        try:
                            parsed = json.loads(item["value_json"])
                        except Exception:
                            parsed = None
                        if isinstance(parsed, dict):
                            temp_resolved = resolve_pool_rows(
                                conn,
                                d,
                                [{"id": item["id"], "seq": item["seq"], "value": parsed, "raw_text": item["raw_text"], "status": item["status"]}],
                                fields,
                            )[0]
                            summary_pairs: list[dict[str, str]] = []
                            for f in fields[:4]:
                                fkey = f["field_key"]
                                rv = (temp_resolved.get("resolved") or {}).get(fkey)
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
                where = " WHERE pool_id = ?"
                args: list[Any] = [row["id"]]
                if status:
                    where += " AND status = ?"
                    args.append(status)
                if query.strip():
                    conn.create_function("casefold", 1, str.casefold)
                    needle = query.strip().casefold()
                    where += " AND (instr(casefold(raw_text || ' ' || coalesce(consumed_by_run_id, '')), ?) > 0"
                    args.append(needle)
                    if d["claimed_count"] or d["review_count"]:
                        where += """ OR (status IN ('claimed', 'review') AND EXISTS (
                            SELECT 1 FROM data_pool_claims c
                            WHERE c.item_id = data_pool_items.id AND instr(casefold(c.run_id), ?) > 0
                        ))"""
                        args.append(needle)
                    where += ")"

                # A temporary column sort changes only this read. Apply it before pagination.
                order = " ORDER BY status, seq"
                sort = next((f for f in fields if f["id"] == sort_field), None)
                sorts = active_view.get("sorts") if active_view else None
                order_args = []
                if sort and sort["field_type"] in ("lookup", "rollup", "link"):
                    sorts = [{"field": sort["id"], "direction": direction}]
                elif sort:
                    sorts = None
                    expr = "nullif(coalesce(json_extract(value_json, ?), json_extract(value_json, ?)), '')"
                    order_args = ["$." + json.dumps(sort[key], ensure_ascii=False) for key in ("field_key", "name")]
                    if sort["field_type"] == "number":
                        expr = f"CAST({expr} AS REAL)"
                    else:
                        expr += " COLLATE NOCASE"
                    order = f" ORDER BY {expr} " + ("DESC" if direction == "desc" else "ASC") + " NULLS LAST, seq"
                has_view_logic = bool(sorts or (active_view and active_view.get("filters")))
                if page is not None and not has_view_logic:
                    size = 50
                    if query.strip():
                        matches = conn.execute("SELECT COUNT(*) FROM data_pool_items" + where, args).fetchone()[0]
                    else:
                        matches = d[(status or "total") + "_count"]
                    pages = max(1, (matches + size - 1) // size)
                    page = max(1, min(page, pages))
                    d.update(page=page, pages=pages, matches=matches)
                    limit = " LIMIT ? OFFSET ?"
                    rows = conn.execute("SELECT * FROM data_pool_items" + where + order + limit,
                                        [*args, *order_args, size, (page - 1) * size]).fetchall()
                    d["items"] = resolve_pool_rows(conn, d, [self._row_to_item_dict(it) for it in rows], fields)
                else:
                    rows = conn.execute("SELECT * FROM data_pool_items" + where + order, args + order_args).fetchall()
                    resolved_items = resolve_pool_rows(conn, d, [self._row_to_item_dict(it) for it in rows], fields)
                    if active_view and active_view.get("filters"):
                        resolved_items = [
                            it for it in resolved_items
                            if match_row_filters(it, active_view["filters"], fields)
                        ]
                    if sorts:
                        resolved_items = sort_resolved_rows(resolved_items, sorts, fields)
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
        with self._tx() as conn:  # type: ignore[attr-defined]
            pid = self._insert_pool(conn, data)
        return self.get_pool(pid)  # type: ignore

    @staticmethod
    def _insert_pool(conn: sqlite3.Connection, data: DataPoolCreate) -> str:
        now = utc_now_iso()
        pid = new_id("pool")
        conn.execute(
            "INSERT INTO data_pools (id, name, description, mode, cycle_cursor, created_at, updated_at) VALUES (?, ?, ?, ?, 0, ?, ?)",
            (pid, data.name.strip(), data.description, data.mode, now, now),
        )
        for fdef in (data.fields or []):
            dt_create_field(conn, pid, fdef, now)

        dict_items: list[dict[str, Any]] = []
        inserted: list[tuple[str, Any]] = []
        for idx, item in enumerate(data.initial_items or [], 1):
            raw = item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
            iid = new_id("itm")
            conn.execute(
                """
                INSERT INTO data_pool_items (id, pool_id, seq, value_json, raw_text, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 'available', ?, ?)
                """,
                (iid, pid, idx, json.dumps(item, ensure_ascii=False), raw, now, now),
            )
            if isinstance(item, dict):
                dict_items.append(item)
                inserted.append((iid, item))
        if dict_items and not data.fields:
            infer_fields_from_dicts(conn, pid, dict_items, now)
        for iid, item in inserted:
            sync_item_links(conn, pid, iid, item, now)
        return pid

    def update_pool(self, pool_id: str, data: DataPoolUpdate, *, summary: bool = False) -> Optional[dict[str, Any]]:
        with self._tx() as conn:  # type: ignore[attr-defined]
            begin_write(conn)
            existing = conn.execute(
                "SELECT * FROM data_pools WHERE id = ? OR name = ?", (pool_id, pool_id)
            ).fetchone()
            if not existing:
                return None
            name = data.name.strip() if data.name is not None else existing["name"]
            desc = data.description if data.description is not None else existing["description"]
            mode = data.mode if data.mode is not None else existing["mode"]
            primary_fid = data.primary_field_id if data.primary_field_id is not None else existing["primary_field_id"]
            default_vid = data.default_view_id if data.default_view_id is not None else existing["default_view_id"]
            if mode != existing["mode"]:
                guard_pool(conn, existing["id"])
            conn.execute(
                """
                UPDATE data_pools
                SET name = ?, description = ?, mode = ?, primary_field_id = ?, default_view_id = ?, updated_at = ?
                WHERE id = ?
                """,
                (name, desc, mode, primary_fid, default_vid, utc_now_iso(), existing["id"]),
            )
        return self.get_pool(existing["id"], include_items=not summary)

    def delete_pool(self, pool_id: str) -> bool:
        with self._tx() as conn:  # type: ignore[attr-defined]
            begin_write(conn)
            pool = conn.execute("SELECT id FROM data_pools WHERE id = ? OR name = ?", (pool_id, pool_id)).fetchone()
            if not pool:
                return False
            guard_pool(conn, pool["id"])
            cur = conn.execute("DELETE FROM data_pools WHERE id = ?", (pool["id"],))
            return cur.rowcount > 0

    def push_pool_items(self, pool_id_or_name: str, items: list[Any], *, summary: bool = False) -> dict[str, Any]:
        now = utc_now_iso()
        created_ids: list[str] = []
        with self._tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute(
                "SELECT id FROM data_pools WHERE id = ? OR name = ?",
                (pool_id_or_name, pool_id_or_name),
            ).fetchone()
            if not row:
                raise KeyError(f"配置数据池不存在: {pool_id_or_name}")
            pid = row["id"]
            max_seq = conn.execute("SELECT COALESCE(MAX(seq), 0) FROM data_pool_items WHERE pool_id = ?", (pid,)).fetchone()[0]
            added = 0
            dict_items: list[dict[str, Any]] = []
            inserted: list[tuple[str, dict[str, Any]]] = []
            for item in items:
                if item is None or (isinstance(item, str) and not item.strip()):
                    continue
                max_seq += 1
                raw = item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
                iid = new_id("itm")
                conn.execute(
                    """
                    INSERT INTO data_pool_items (id, pool_id, seq, value_json, raw_text, status, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, 'available', ?, ?)
                    """,
                    (iid, pid, max_seq, json.dumps(item, ensure_ascii=False), raw, now, now),
                )
                created_ids.append(iid)
                if isinstance(item, dict):
                    dict_items.append(item)
                    inserted.append((iid, item))
                added += 1
            if dict_items:
                infer_fields_from_dicts(conn, pid, dict_items, now)
            for iid, item in inserted:
                sync_item_links(conn, pid, iid, item, now)
            conn.execute("UPDATE data_pools SET updated_at = ? WHERE id = ?", (now, pid))
        pool = self.get_pool(pool_id_or_name, include_items=not summary)
        return {"added": added, "item_ids": created_ids, "pool": pool}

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
        with self._tx() as conn:  # type: ignore[attr-defined]
            begin_write(conn)
            now = utc_now_iso()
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

            def _apply_view(rows_list: list[sqlite3.Row]) -> list[sqlite3.Row]:
                if not view_id:
                    return rows_list
                views = dt_list_views(conn, pid)
                active_view = next((v for v in views if v["id"] == view_id or v["name"] == view_id), None)
                if not active_view:
                    if reliable:
                        raise ValueError("指定的数据表视图不存在")
                    return rows_list
                fields = dt_list_fields(conn, pid)
                resolved = resolve_pool_rows(conn, dict(pool), [self._row_to_item_dict(r) for r in rows_list], fields)
                if active_view.get("filters"):
                    resolved = [it for it in resolved if match_row_filters(it, active_view["filters"], fields)]
                if active_view.get("sorts"):
                    resolved = sort_resolved_rows(resolved, active_view["sorts"], fields)
                by_id = {r["id"]: r for r in rows_list}
                return [by_id[it["id"]] for it in resolved if it["id"] in by_id]

            remaining = None
            if row_id:
                item = conn.execute(
                    "SELECT * FROM data_pool_items WHERE pool_id = ? AND id = ?",
                    (pid, row_id),
                ).fetchone()
                # Legacy direct reads can revisit consumed rows, but never a live claim.
                if not item or item["status"] in ("claimed", "review"):
                    return None
                if reliable and (item["status"] != "available" or not _apply_view([item])):
                    return None
            elif mode == "consume_once" and not view_id:
                item = conn.execute(
                    "SELECT * FROM data_pool_items WHERE pool_id = ? AND status = 'available' ORDER BY seq ASC LIMIT 1",
                    (pid,),
                ).fetchone()
                if not item:
                    return None
            else:
                available = _apply_view(conn.execute(
                    "SELECT * FROM data_pool_items WHERE pool_id = ? AND status = 'available' ORDER BY seq ASC",
                    (pid,),
                ).fetchall())
                if not available:
                    return None
                if mode == "consume_once":
                    item = available[0]
                elif mode == "random":
                    remaining = len(available)
                    item = random.choice(available)
                else:
                    if exclude_ids is not None:
                        unseen = [r for r in available if r["id"] not in exclude_ids]
                        if not unseen:
                            return None
                        item = unseen[0]
                        remaining = max(0, len(unseen) - 1)
                    else:
                        remaining = len(available)
                        cursor = int(pool["cycle_cursor"] or 0) % remaining
                        item = available[cursor]
                        conn.execute(
                            "UPDATE data_pools SET cycle_cursor = ?, updated_at = ? WHERE id = ?",
                            ((cursor + 1) % remaining, now, pid),
                        )

            result = {
                "id": item["id"],
                "pool_id": pid,
                "pool_name": pool["name"],
                "value": self._wrap_runtime_value(pid, item["id"], json.loads(item["value_json"])),
                "raw_text": item["raw_text"],
                "mode": mode,
            }
            if mode == "consume_once" and item["status"] == "available":
                if claim_step_id is not None:
                    result["claim_token"] = create_claim(conn, item["id"], run_id, claim_step_id, now)
                else:
                    conn.execute(
                        """UPDATE data_pool_items SET status = 'consumed', consumed_at = ?, consumed_by_run_id = ?,
                           updated_at = ? WHERE id = ? AND status = 'available'""",
                        (now, run_id, now, item["id"]),
                    )
                conn.execute("UPDATE data_pools SET updated_at = ? WHERE id = ?", (now, pid))
            if remaining is None:
                remaining = conn.execute(
                    "SELECT COUNT(*) FROM data_pool_items WHERE pool_id = ? AND status = 'available'", (pid,),
                ).fetchone()[0]
            result["remaining"] = remaining
            return result

    def start_pool_claim(self, claim_token: str) -> None:
        """Persist the point after which an interrupted operation needs a human decision."""
        with self._tx() as conn:  # type: ignore[attr-defined]
            cur = conn.execute(
                "UPDATE data_pool_claims SET started = 1 WHERE token = ? AND started = 0", (claim_token,)
            )
            if not cur.rowcount:
                raise ClaimConflict("领取已失效或已开始")

    def finish_pool_claim(self, claim_token: str, outcome: str) -> None:
        with self._tx() as conn:  # type: ignore[attr-defined]
            begin_write(conn)
            claim = conn.execute(_CLAIM_SQL + " WHERE c.token = ?", (claim_token,)).fetchone()
            if not claim:
                raise ClaimConflict("领取已失效")
            settle_claim(conn, claim, outcome, utc_now_iso())

    def recover_pool_claims(self, *, run_id: str = "") -> dict[str, int]:
        """Recover a stopped run, or all abandoned claims on exclusive startup."""
        with self._tx() as conn:  # type: ignore[attr-defined]
            begin_write(conn)
            sql = _CLAIM_SQL + " WHERE c.token IS NOT NULL"
            if run_id:
                sql += " AND c.run_id = ?"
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
                "SELECT * FROM data_pools WHERE id = ? OR name = ?", (pool_id_or_name, pool_id_or_name),
            ).fetchone()
            if not pool:
                raise KeyError(f"数据表不存在: {pool_id_or_name}")
            pid = pool["id"]
            if not conn.execute("SELECT 1 FROM data_pool_items WHERE id = ? AND pool_id = ?", (row_id, pid)).fetchone():
                raise KeyError("记录不存在")
            claim = conn.execute(
                _CLAIM_SQL + " WHERE c.item_id = ? AND c.review_id = ? AND i.pool_id = ?",
                (row_id, review_id, pid),
            ).fetchone()
            if not claim:
                raise ClaimConflict("核对请求已过期，请刷新后重试")
            settle_claim(conn, claim, "consumed" if decision == "complete" else "available", utc_now_iso())
            row = conn.execute("SELECT * FROM data_pool_items WHERE id = ?", (row_id,)).fetchone()
            return resolve_pool_rows(conn, dict(pool), [self._row_to_item_dict(row)], dt_list_fields(conn, pid))[0]

    def reset_pool_items(self, pool_id: str, *, summary: bool = False) -> dict[str, Any]:
        with self._tx() as conn:  # type: ignore[attr-defined]
            begin_write(conn)
            guard_pool(conn, pool_id)
            conn.execute(
                "UPDATE data_pool_items SET status = 'available', consumed_at = NULL, consumed_by_run_id = NULL, updated_at = ? WHERE pool_id = ?",
                (utc_now_iso(), pool_id),
            )
            conn.execute("UPDATE data_pools SET cycle_cursor = 0, updated_at = ? WHERE id = ?", (utc_now_iso(), pool_id))
        return self.get_pool(pool_id, include_items=not summary) or {}

    def clear_consumed_items(self, pool_id: str, *, summary: bool = False) -> dict[str, Any]:
        with self._tx() as conn:  # type: ignore[attr-defined]
            conn.execute("DELETE FROM data_pool_items WHERE pool_id = ? AND status = 'consumed'", (pool_id,))
            conn.execute("UPDATE data_pools SET updated_at = ? WHERE id = ?", (utc_now_iso(), pool_id))
        return self.get_pool(pool_id, include_items=not summary) or {}

    def edit_pool_item(self, pool_id: str, item_id: str, previous: str, value: Any) -> bool:
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False)
        raw = value if isinstance(value, str) else encoded
        now = utc_now_iso()
        with self._tx() as conn:  # type: ignore[attr-defined]
            cur = conn.execute(
                """
                UPDATE data_pool_items SET value_json = ?, raw_text = ?, updated_at = ?
                WHERE pool_id = ? AND id = ? AND status = 'available' AND raw_text = ?
                """,
                (encoded, raw, now, pool_id, item_id, previous),
            )
            if not cur.rowcount:
                if conn.execute(
                    "SELECT 1 FROM data_pool_items WHERE pool_id = ? AND id = ? AND status IN ('claimed', 'review')",
                    (pool_id, item_id),
                ).fetchone():
                    raise ClaimConflict("执行中或待核对的记录无法修改")
                return False
            if isinstance(value, dict):
                infer_fields_from_dicts(conn, pool_id, [value], now)
                sync_item_links(conn, pool_id, item_id, value, now)
            conn.execute("UPDATE data_pools SET updated_at = ? WHERE id = ?", (now, pool_id))
            return True

    def create_pool_row(self, pool_id_or_name: str, cells: dict[str, Any], status: str = "available") -> dict[str, Any]:
        now = utc_now_iso()
        with self._tx() as conn:  # type: ignore[attr-defined]
            pool = conn.execute(
                "SELECT id FROM data_pools WHERE id = ? OR name = ?",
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
            max_seq = conn.execute("SELECT COALESCE(MAX(seq), 0) FROM data_pool_items WHERE pool_id = ?", (pid,)).fetchone()[0] + 1
            iid = new_id("itm")
            encoded = json.dumps(normalized, ensure_ascii=False, allow_nan=False)
            conn.execute(
                """
                INSERT INTO data_pool_items (id, pool_id, seq, value_json, raw_text, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (iid, pid, max_seq, encoded, encoded, status if status in ("available", "consumed") else "available", now, now),
            )
            infer_fields_from_dicts(conn, pid, [normalized], now)
            sync_item_links(conn, pid, iid, normalized, now)
            conn.execute("UPDATE data_pools SET updated_at = ? WHERE id = ?", (now, pid))
            row = conn.execute("SELECT * FROM data_pool_items WHERE id = ?", (iid,)).fetchone()
            pool_row = dict(conn.execute("SELECT * FROM data_pools WHERE id = ?", (pid,)).fetchone())
            return resolve_pool_rows(conn, pool_row, [self._row_to_item_dict(row)], dt_list_fields(conn, pid))[0]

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
        with self._tx() as conn:  # type: ignore[attr-defined]
            begin_write(conn)
            pool = conn.execute(
                "SELECT * FROM data_pools WHERE id = ? OR name = ?",
                (pool_id_or_name, pool_id_or_name),
            ).fetchone()
            if not pool:
                raise KeyError(f"数据表不存在: {pool_id_or_name}")
            pid = pool["id"]
            item = conn.execute(
                "SELECT * FROM data_pool_items WHERE pool_id = ? AND id = ?",
                (pid, item_id),
            ).fetchone()
            if not item:
                return None
            if item["status"] == "review":
                raise ClaimConflict("待核对记录无法修改")
            if claim_token or item["status"] == "claimed":
                owner = conn.execute(
                    "SELECT 1 FROM data_pool_claims WHERE item_id = ? AND token = ?",
                    (item_id, claim_token),
                ).fetchone()
                if not owner or item["status"] != "claimed":
                    raise ClaimConflict("只有领取记录的任务可以修改该记录")
                if status is not None or last_error is not None:
                    raise ClaimConflict("执行中的任务只能修改单元格")

            fields = dt_list_fields(conn, pid)
            cur_val = json.loads(item["value_json"])
            if cells is not None:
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
                    infer_fields_from_dicts(conn, pid, [new_keys_dict], now)
                encoded = json.dumps(cur_val, ensure_ascii=False, allow_nan=False)
                conn.execute(
                    "UPDATE data_pool_items SET value_json = ?, raw_text = ?, updated_at = ? WHERE id = ?",
                    (encoded, encoded, now, item_id),
                )
                sync_item_links(conn, pid, item_id, cur_val, now)

            if status in ("available", "consumed"):
                if status == "available":
                    conn.execute(
                        "UPDATE data_pool_items SET status = 'available', consumed_at = NULL, consumed_by_run_id = NULL, updated_at = ? WHERE id = ?",
                        (now, item_id),
                    )
                else:
                    conn.execute(
                        "UPDATE data_pool_items SET status = 'consumed', consumed_at = COALESCE(consumed_at, ?), updated_at = ? WHERE id = ?",
                        (now, now, item_id),
                    )

            if last_error is not None:
                conn.execute(
                    "UPDATE data_pool_items SET last_error = ?, updated_at = ? WHERE id = ?",
                    (str(last_error), now, item_id),
                )

            conn.execute("UPDATE data_pools SET updated_at = ? WHERE id = ?", (now, pid))
            updated = conn.execute("SELECT * FROM data_pool_items WHERE id = ?", (item_id,)).fetchone()
            return resolve_pool_rows(conn, dict(pool), [self._row_to_item_dict(updated)], dt_list_fields(conn, pid))[0]

    def find_pool_rows(
        self,
        pool_id_or_name: str,
        *,
        field_ident: str = "",
        op: str = "eq",
        value: Any = None,
        status: str = "",
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        with self._tx() as conn:  # type: ignore[attr-defined]
            pool = conn.execute(
                "SELECT * FROM data_pools WHERE id = ? OR name = ?",
                (pool_id_or_name, pool_id_or_name),
            ).fetchone()
            if not pool:
                raise KeyError(f"数据表不存在: {pool_id_or_name}")
            pid = pool["id"]
            where = " WHERE pool_id = ?"
            args: list[Any] = [pid]
            if status in ("available", "consumed", "claimed", "review"):
                where += " AND status = ?"
                args.append(status)
            fields = dt_list_fields(conn, pid)
            field = _field_by_identifier(fields, str(field_ident or "").strip())
            needs_resolution = field is not None and field["field_type"] in ("link", "lookup", "rollup", "secret_ref")
            filters = [{"field": field_ident, "op": op, "value": value}] if field_ident else []
            rows = conn.execute("SELECT * FROM data_pool_items" + where + " ORDER BY seq ASC", args)
            items: Iterator[dict[str, Any]] = (self._row_to_item_dict(row) for row in rows)
            # Compare computed fields on their displayed values. For ordinary keys (including
            # AI deduplication), stop at the requested hit and only expand links on results.
            if needs_resolution:
                items = _resolve_batches(conn, dict(pool), items, fields)
            matches = (it for it in items if not filters or match_row_filters(it, filters, fields))
            hits: Iterator[dict[str, Any]] = islice(matches, max(1, limit))
            if not needs_resolution:
                hits = _resolve_batches(conn, dict(pool), hits, fields)
            matched = list(hits)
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
        with self._tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute(
                "SELECT * FROM data_pool_items WHERE pool_id = ? AND id = ?",
                (pool_id, row_id),
            ).fetchone()
            if not row:
                return False, None
            val = json.loads(row["value_json"])
            fields = dt_list_fields(conn, pool_id)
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
                srow = conn.execute("SELECT value_json, is_secret FROM variables WHERE key = ?", (skey,)).fetchone()
                if not srow:
                    return True, ""
                return True, self._cipher.decrypt(srow["value_json"]) if srow["is_secret"] else json.loads(srow["value_json"])  # type: ignore[attr-defined]

            if ftype == "link":
                link_ids = [
                    r["dst_item_id"]
                    for r in conn.execute(
                        "SELECT dst_item_id FROM data_links WHERE src_item_id = ? AND src_field_id = ? ORDER BY seq ASC",
                        (row_id, f["id"]),
                    ).fetchall()
                ]
                if not link_ids:
                    link_ids = _normalize_link_ids(val_dict.get(f["field_key"]), allow_multiple=True)
                linked_objs: list[Any] = []
                if link_ids:
                    marks = ",".join("?" for _ in link_ids)
                    dst_rows = {
                        r["id"]: r
                        for r in conn.execute(
                            f"SELECT * FROM data_pool_items WHERE id IN ({marks})",
                            link_ids,
                        ).fetchall()
                    }
                    for did in link_ids:
                        dr = dst_rows.get(did)
                        if not dr:
                            continue
                        dval = json.loads(dr["value_json"])
                        if isinstance(dval, dict):
                            linked_objs.append(
                                PoolRowDict(dval, pool_id=dr["pool_id"], row_id=dr["id"], resolver=self.resolve_row_member)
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
                enriched = resolve_pool_rows(conn, dict(pool_row), [self._row_to_item_dict(row)], fields)
                return True, enriched[0].get("resolved", {}).get(f["field_key"])

            return True, val_dict.get(f["field_key"], val_dict.get(f["name"]))

    def create_pool_field(self, pool_id_or_name: str, data: DataFieldCreate) -> dict[str, Any]:
        now = utc_now_iso()
        with self._tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute("SELECT id FROM data_pools WHERE id = ? OR name = ?", (pool_id_or_name, pool_id_or_name)).fetchone()
            if not row:
                raise KeyError(f"数据表不存在: {pool_id_or_name}")
            return dt_create_field(conn, row["id"], data, now)

    def update_pool_field(self, pool_id_or_name: str, field_id: str, data: DataFieldUpdate) -> Optional[dict[str, Any]]:
        now = utc_now_iso()
        with self._tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute("SELECT id FROM data_pools WHERE id = ? OR name = ?", (pool_id_or_name, pool_id_or_name)).fetchone()
            if not row:
                return None
            return dt_update_field(conn, row["id"], field_id, data, now)

    def delete_pool_field(self, pool_id_or_name: str, field_id: str) -> bool:
        now = utc_now_iso()
        with self._tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute("SELECT id FROM data_pools WHERE id = ? OR name = ?", (pool_id_or_name, pool_id_or_name)).fetchone()
            if not row:
                return False
            return dt_delete_field(conn, row["id"], field_id, now)

    def reorder_pool_fields(self, pool_id_or_name: str, field_ids: list[str]) -> list[dict[str, Any]]:
        now = utc_now_iso()
        with self._tx() as conn:  # type: ignore[attr-defined]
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
        with self._tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute("SELECT id FROM data_pools WHERE id = ? OR name = ?", (pool_id_or_name, pool_id_or_name)).fetchone()
            if not row:
                raise KeyError(f"数据表不存在: {pool_id_or_name}")
            return dt_create_view(conn, row["id"], data, now)

    def update_pool_view(self, pool_id_or_name: str, view_id: str, data: DataViewUpdate) -> Optional[dict[str, Any]]:
        now = utc_now_iso()
        with self._tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute("SELECT id FROM data_pools WHERE id = ? OR name = ?", (pool_id_or_name, pool_id_or_name)).fetchone()
            if not row:
                return None
            return dt_update_view(conn, row["id"], view_id, data, now)

    def delete_pool_view(self, pool_id_or_name: str, view_id: str) -> bool:
        with self._tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute("SELECT id FROM data_pools WHERE id = ? OR name = ?", (pool_id_or_name, pool_id_or_name)).fetchone()
            if not row:
                return False
            return dt_delete_view(conn, row["id"], view_id)

    def preview_pool_links(self, pool_id: str, links: dict[str, list[str]]) -> dict[str, Any]:
        """Resolve unsaved links with the same lookup and rollup rules as persisted rows."""
        with self._tx() as conn:  # type: ignore[attr-defined]
            pool = conn.execute("SELECT * FROM data_pools WHERE id = ?", (pool_id,)).fetchone()
            if not pool:
                raise KeyError(pool_id)
            fields = [f for f in dt_list_fields(conn, pool_id) if f["field_type"] in ("link", "lookup", "rollup")]
            cells = {
                f["field_key"]: valid_link_ids(conn, f["config"], links.get(f["field_key"]))
                for f in fields if f["field_type"] == "link"
            }
            draft = {"id": "", "value": cells}
            return resolve_pool_rows(conn, dict(pool), [draft], fields)[0]["resolved"]

    def get_link_options(
        self, pool_id_or_name: str, query: str = "", limit: int = 40, offset: int = 0, display_field: str = "",
    ) -> list[dict[str, Any]]:
        with self._tx() as conn:  # type: ignore[attr-defined]
            pool = conn.execute("SELECT * FROM data_pools WHERE id = ? OR name = ?", (pool_id_or_name, pool_id_or_name)).fetchone()
            if not pool:
                return []
            pid = pool["id"]
            fields = dt_list_fields(conn, pid)
            display = next((f for f in fields if f["id"] == display_field and f["field_type"] in (
                "text", "number", "boolean", "select", "multi_select",
            )), None)
            q = query.strip().casefold()
            sql = "SELECT id, seq, value_json, raw_text, status FROM data_pool_items WHERE pool_id = ? ORDER BY status, seq, id"
            if q:
                rows = conn.execute(sql, (pid,))
            else:
                rows = conn.execute(sql + " LIMIT ? OFFSET ?", (pid, limit, offset))
                offset = 0
            out: list[dict[str, Any]] = []
            for r in rows:
                it = {"id": r["id"], "seq": r["seq"], "value": json.loads(r["value_json"]), "raw_text": r["raw_text"], "status": r["status"]}
                label = _item_display_label(it, pool["primary_field_id"] or "", fields)
                if q and q != f"#{r['seq']}" and q not in label.casefold() and q not in (r["raw_text"] or "").casefold():
                    continue
                if offset > 0:
                    offset -= 1
                    continue
                option = {"id": r["id"], "seq": r["seq"], "label": label, "status": r["status"]}
                if display and isinstance(it["value"], dict):
                    option["display"] = it["value"].get(display["field_key"])
                out.append(option)
                if len(out) >= limit:
                    break
            return out

    def create_table_template(self, template_key: str) -> dict[str, Any]:
        return build_starter_templates(self, template_key)

    def delete_pool_items(self, pool_id: str, item_ids: list[str]) -> None:
        with self._tx() as conn:  # type: ignore[attr-defined]
            marks = ",".join("?" for _ in item_ids)
            cur = conn.execute(
                f"DELETE FROM data_pool_items WHERE pool_id = ? AND id IN ({marks}) AND status IN ('available', 'consumed')",
                [pool_id, *item_ids],
            )
            if cur.rowcount != len(item_ids):
                raise ClaimConflict("记录已变更、正在执行或待核对，请刷新后重试")
            conn.execute("UPDATE data_pools SET updated_at = ? WHERE id = ?", (utc_now_iso(), pool_id))

    def delete_pool_item(self, item_id: str) -> bool:
        with self._tx() as conn:  # type: ignore[attr-defined]
            cur = conn.execute(
                "DELETE FROM data_pool_items WHERE id = ? AND status IN ('available', 'consumed')", (item_id,)
            )
            if not cur.rowcount and conn.execute("SELECT 1 FROM data_pool_items WHERE id = ?", (item_id,)).fetchone():
                raise ClaimConflict("执行中或待核对的记录无法删除")
            return cur.rowcount > 0
