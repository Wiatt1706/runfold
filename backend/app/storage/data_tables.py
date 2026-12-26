"""Multidimensional data table engine (typed fields, cross-table links, lookup/rollup & views)."""
from __future__ import annotations

from copy import deepcopy
import json
import sqlite3
from typing import Any, Callable, Optional

from app.models import (
    DataFieldCreate,
    DataFieldUpdate,
    DataPoolCreate,
    DataViewCreate,
    DataViewUpdate,
    ViewFilterRule,
    new_id,
)
from app.storage.pool_claims import ClaimConflict
from app.storage.pool_engine.blobs import BlobStore
from app.storage.pool_engine.schema import (
    STATUS_CLAIMED,
    STATUS_REVIEW,
    decode_physical_row,
    drop_field_index,
    encode_cell_value,
    ensure_field_column,
    ensure_field_index,
    ensure_fts_index,
    field_col_name,
    iso_to_ms,
    pool_table_name,
)

SELECT_COLORS = ("blue", "emerald", "amber", "rose", "violet", "cyan", "slate")


class PoolRowDict(dict):
    """Dict subclass carrying table/row identity for lazy cross-table traversal in templates & scripts."""

    def __init__(
        self,
        data: dict[str, Any],
        *,
        pool_id: str = "",
        row_id: str = "",
        resolver: Optional[Callable[[str, str, str, Optional[dict[str, str]], Optional[set[tuple[str, str]]]], Any]] = None,
    ) -> None:
        super().__init__(data)
        self._pool_id = pool_id
        self._row_id = row_id
        self._resolver = resolver

    def __deepcopy__(self, memo: dict[int, Any]) -> "PoolRowDict":
        copied = PoolRowDict(
            {k: deepcopy(v, memo) for k, v in self.items()},
            pool_id=self._pool_id,
            row_id=self._row_id,
            resolver=self._resolver,
        )
        memo[id(self)] = copied
        return copied

    def ref(self, field_name: str) -> Any:
        """Resolve a relation, lookup, rollup, or secret_ref field directly from Python scripts."""
        if self._resolver and self._pool_id and self._row_id:
            found, val = self._resolver(self._pool_id, self._row_id, field_name, None, None)
            if found:
                return val
        return self.get(field_name)


def ensure_table_schema(
    conn: sqlite3.Connection,
    ensure_columns_fn: Callable[[sqlite3.Connection, str, dict[str, str]], None],
    now_iso: str,
) -> None:
    """Create multidimensional table metadata/link/view tables and backfill existing pools."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS data_fields (
            id TEXT PRIMARY KEY,
            pool_id TEXT NOT NULL,
            name TEXT NOT NULL,
            field_key TEXT NOT NULL,
            field_type TEXT NOT NULL DEFAULT 'text',
            config_json TEXT NOT NULL DEFAULT '{}',
            order_index INTEGER NOT NULL DEFAULT 0,
            is_system INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (pool_id) REFERENCES data_pools(id) ON DELETE CASCADE,
            UNIQUE(pool_id, field_key)
        );

        CREATE INDEX IF NOT EXISTS idx_data_fields_pool_order
            ON data_fields(pool_id, order_index);

        CREATE TABLE IF NOT EXISTS data_links (
            id TEXT PRIMARY KEY,
            src_pool_id TEXT NOT NULL,
            src_item_id TEXT NOT NULL,
            src_field_id TEXT NOT NULL,
            dst_pool_id TEXT NOT NULL,
            dst_item_id TEXT NOT NULL,
            seq INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY (src_pool_id) REFERENCES data_pools(id) ON DELETE CASCADE,
            FOREIGN KEY (src_item_id) REFERENCES data_pool_items(id) ON DELETE CASCADE,
            FOREIGN KEY (src_field_id) REFERENCES data_fields(id) ON DELETE CASCADE,
            FOREIGN KEY (dst_pool_id) REFERENCES data_pools(id) ON DELETE CASCADE,
            FOREIGN KEY (dst_item_id) REFERENCES data_pool_items(id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_data_links_src
            ON data_links(src_item_id, src_field_id, seq);

        CREATE INDEX IF NOT EXISTS idx_data_links_dst
            ON data_links(dst_item_id, dst_pool_id);

        CREATE TABLE IF NOT EXISTS data_views (
            id TEXT PRIMARY KEY,
            pool_id TEXT NOT NULL,
            name TEXT NOT NULL,
            view_type TEXT NOT NULL DEFAULT 'grid',
            filters_json TEXT NOT NULL DEFAULT '[]',
            sorts_json TEXT NOT NULL DEFAULT '[]',
            hidden_fields_json TEXT NOT NULL DEFAULT '[]',
            group_by_field_id TEXT DEFAULT '',
            order_index INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (pool_id) REFERENCES data_pools(id) ON DELETE CASCADE
        );
        """
    )
    ensure_columns_fn(
        conn,
        "data_pools",
        {
            "primary_field_id": "TEXT DEFAULT ''",
            "default_view_id": "TEXT DEFAULT ''",
        },
    )
    ensure_columns_fn(
        conn,
        "data_pool_items",
        {
            "updated_at": "TEXT DEFAULT ''",
            "last_error": "TEXT DEFAULT ''",
        },
    )
    backfill_existing_pools(conn, now_iso)


def backfill_existing_pools(conn: sqlite3.Connection, now_iso: str) -> None:
    """Infer fields for legacy pools that contain dict rows but have no schema yet."""
    pools = conn.execute("SELECT id, primary_field_id FROM data_pools").fetchall()
    for pool in pools:
        pid = pool["id"]
        cnt = conn.execute("SELECT COUNT(*) FROM data_fields WHERE pool_id = ?", (pid,)).fetchone()[0]
        if cnt > 0:
            continue
        rows = conn.execute(
            "SELECT value_json FROM data_pool_items WHERE pool_id = ? ORDER BY seq ASC LIMIT 100",
            (pid,),
        ).fetchall()
        dicts: list[dict[str, Any]] = []
        for r in rows:
            try:
                val = json.loads(r["value_json"])
            except Exception:
                continue
            if isinstance(val, dict):
                dicts.append(val)
        if dicts:
            infer_fields_from_dicts(conn, pid, dicts, now_iso)


def normalize_field_key(raw: str, existing_keys: set[str]) -> str:
    """Create a template-safe unique key (dots are reserved for path traversal)."""
    base = raw.strip().replace(".", "_").replace("{", "").replace("}", "")
    if not base:
        base = "col"
    candidate = base
    idx = 2
    while candidate in existing_keys or candidate in ("_id", "_pool_id"):
        candidate = f"{base}_{idx}"
        idx += 1
    existing_keys.add(candidate)
    return candidate


def infer_field_type(values: list[Any]) -> str:
    non_null = [v for v in values if v is not None and v != ""]
    if not non_null:
        return "text"
    if all(isinstance(v, bool) for v in non_null):
        return "boolean"
    if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in non_null):
        return "number"
    if any(isinstance(v, (dict, list)) for v in non_null):
        return "json"
    return "text"


def row_to_field(row: sqlite3.Row) -> dict[str, Any]:
    keys = set(row.keys())
    col_name = row["col_name"] if ("col_name" in keys and row["col_name"]) else field_col_name(row["id"])
    return {
        "id": row["id"],
        "pool_id": row["pool_id"],
        "name": row["name"],
        "field_key": row["field_key"],
        "field_type": row["field_type"],
        "config": json.loads(row["config_json"] or "{}"),
        "order_index": int(row["order_index"] or 0),
        "is_system": bool(row["is_system"]),
        "col_name": col_name,
        "is_indexed": bool(row["is_indexed"]) if "is_indexed" in keys else False,
        "is_unique": bool(row["is_unique"]) if "is_unique" in keys else False,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def row_to_view(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "pool_id": row["pool_id"],
        "name": row["name"],
        "view_type": row["view_type"] or "grid",
        "filters": json.loads(row["filters_json"] or "[]"),
        "sorts": json.loads(row["sorts_json"] or "[]"),
        "hidden_fields": json.loads(row["hidden_fields_json"] or "[]"),
        "group_by_field_id": row["group_by_field_id"] or "",
        "order_index": int(row["order_index"] or 0),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def list_fields(conn: sqlite3.Connection, pool_id: str, *, schema: str = "") -> list[dict[str, Any]]:
    prefix = f"{schema}." if schema else ""
    rows = conn.execute(
        f"SELECT * FROM {prefix}data_fields WHERE pool_id = ? ORDER BY order_index ASC, created_at ASC",
        (pool_id,),
    ).fetchall()
    return [row_to_field(r) for r in rows]


def list_views(conn: sqlite3.Connection, pool_id: str, *, schema: str = "") -> list[dict[str, Any]]:
    prefix = f"{schema}." if schema else ""
    rows = conn.execute(
        f"SELECT * FROM {prefix}data_views WHERE pool_id = ? ORDER BY order_index ASC, created_at ASC",
        (pool_id,),
    ).fetchall()
    return [row_to_view(r) for r in rows]


def infer_fields_from_dicts(
    conn: sqlite3.Connection,
    pool_id: str,
    dicts: list[dict[str, Any]],
    now_iso: str,
    *,
    schema: str = "",
) -> list[dict[str, Any]]:
    """Register any unseen keys from dict items into data_fields and add their physical columns."""
    prefix = f"{schema}." if schema else ""
    if not dicts:
        return list_fields(conn, pool_id, schema=schema)
    existing = list_fields(conn, pool_id, schema=schema)
    known_keys = {f["field_key"] for f in existing}
    known_names = {f["name"] for f in existing}
    next_order = max((f["order_index"] for f in existing), default=-1) + 1

    key_samples: dict[str, list[Any]] = {}
    ordered_keys: list[str] = []
    for d in dicts:
        for k, v in d.items():
            ks = str(k).strip()
            if not ks or ks in ("_id", "_pool_id"):
                continue
            if ks not in key_samples:
                key_samples[ks] = []
                ordered_keys.append(ks)
            key_samples[ks].append(v)

    first_created_id = ""
    created_fields: list[dict[str, Any]] = []
    for ks in ordered_keys:
        if ks in known_keys or ks in known_names:
            continue
        fkey = normalize_field_key(ks, known_keys)
        known_names.add(ks)
        fid = new_id("fld")
        ftype = infer_field_type(key_samples[ks])
        cname = field_col_name(fid)
        conn.execute(
            f"""
            INSERT INTO {prefix}data_fields (
                id, pool_id, name, field_key, field_type, config_json,
                order_index, is_system, col_name, is_indexed, is_unique, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, '{{}}', ?, 0, ?, 0, 0, ?, ?)
            """,
            (fid, pool_id, ks, fkey, ftype, next_order, cname, now_iso, now_iso),
        )
        fld_dict = {"id": fid, "field_type": ftype, "col_name": cname, "field_key": fkey, "name": ks}
        ensure_field_column(conn, pool_id, fld_dict, schema=schema)
        created_fields.append(fld_dict)
        if not first_created_id:
            first_created_id = fid
        next_order += 1

    pool_row = conn.execute(
        f"SELECT primary_field_id, fts_enabled FROM {prefix}data_pools WHERE id = ?", (pool_id,)
    ).fetchone()
    if pool_row and not (pool_row["primary_field_id"] or "") and first_created_id:
        conn.execute(
            f"UPDATE {prefix}data_pools SET primary_field_id = ? WHERE id = ?",
            (first_created_id, pool_id),
        )
    all_fields = list_fields(conn, pool_id, schema=schema)
    if created_fields and pool_row and pool_row["fts_enabled"]:
        ensure_fts_index(conn, pool_id, all_fields, rebuild=True, schema=schema)
    return all_fields


def create_field(
    conn: sqlite3.Connection,
    pool_id: str,
    data: DataFieldCreate,
    now_iso: str,
    *,
    schema: str = "",
) -> dict[str, Any]:
    prefix = f"{schema}." if schema else ""
    pool = conn.execute(
        f"SELECT id, name, primary_field_id, fts_enabled FROM {prefix}data_pools WHERE id = ?", (pool_id,)
    ).fetchone()
    if not pool:
        raise KeyError(f"数据表不存在: {pool_id}")
    name = data.name.strip()
    if not name:
        raise ValueError("字段名称不能为空")

    existing = list_fields(conn, pool_id, schema=schema)
    known_keys = {f["field_key"] for f in existing}
    fkey = normalize_field_key(data.field_key or name, known_keys)
    order_index = max((f["order_index"] for f in existing), default=-1) + 1
    config = dict(data.config or {})

    if data.field_type == "link":
        target_pool_id = str(config.get("target_pool_id") or "").strip()
        target_pool = conn.execute(
            f"SELECT id, name FROM {prefix}data_pools WHERE id = ? OR name = ?",
            (target_pool_id, target_pool_id),
        ).fetchone()
        if not target_pool:
            raise ValueError("关联的目标数据表不存在")
        config["target_pool_id"] = target_pool["id"]
        config["allow_multiple"] = bool(config.get("allow_multiple", False))
    elif data.field_type in ("lookup", "rollup"):
        link_fid = str(config.get("link_field_id") or "").strip()
        link_field = next((f for f in existing if f["id"] == link_fid and f["field_type"] == "link"), None)
        if not link_field:
            raise ValueError("引用/统计列必须选择一个关联字段")
        target_fid = str(config.get("target_field_id") or "").strip()
        if data.field_type == "lookup" and not target_fid:
            raise ValueError("引用列必须指定目标表的字段")
        if data.field_type == "rollup":
            config.setdefault("agg", "count")

    fid = new_id("fld")
    cname = field_col_name(fid)
    is_unique = bool(data.is_unique) and data.field_type not in ("lookup", "rollup")
    is_indexed = (bool(data.is_indexed) or is_unique) and data.field_type not in ("lookup", "rollup")
    conn.execute(
        f"""
        INSERT INTO {prefix}data_fields (
            id, pool_id, name, field_key, field_type, config_json,
            order_index, is_system, col_name, is_indexed, is_unique, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)
        """,
        (
            fid, pool_id, name, fkey, data.field_type, json.dumps(config, ensure_ascii=False),
            order_index, cname, int(is_indexed), int(is_unique), now_iso, now_iso,
        ),
    )

    fld_meta = {"id": fid, "field_type": data.field_type, "col_name": cname}
    ensure_field_column(conn, pool_id, fld_meta, schema=schema)
    if is_indexed or is_unique:
        ensure_field_index(conn, pool_id, fld_meta, unique=is_unique, schema=schema)

    if not (pool["primary_field_id"] or "") and data.field_type not in ("lookup", "rollup"):
        conn.execute(f"UPDATE {prefix}data_pools SET primary_field_id = ? WHERE id = ?", (fid, pool_id))

    # Symmetric reverse link field on target table
    if data.field_type == "link" and data.create_reverse:
        dst_pool_id = config["target_pool_id"]
        if dst_pool_id != pool_id:
            dst_fields = list_fields(conn, dst_pool_id, schema=schema)
            dst_keys = {f["field_key"] for f in dst_fields}
            rev_name = f"关联_{pool['name']}"
            rev_key = normalize_field_key(rev_name, dst_keys)
            rev_order = max((f["order_index"] for f in dst_fields), default=-1) + 1
            rev_id = new_id("fld")
            rev_cname = field_col_name(rev_id)
            rev_cfg = {
                "target_pool_id": pool_id,
                "allow_multiple": True,
                "reverse_field_id": fid,
                "is_reverse": True,
            }
            conn.execute(
                f"""
                INSERT INTO {prefix}data_fields (
                    id, pool_id, name, field_key, field_type, config_json,
                    order_index, is_system, col_name, is_indexed, is_unique, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 'link', ?, ?, 0, ?, 0, 0, ?, ?)
                """,
                (rev_id, dst_pool_id, rev_name, rev_key, json.dumps(rev_cfg, ensure_ascii=False), rev_order, rev_cname, now_iso, now_iso),
            )
            ensure_field_column(conn, dst_pool_id, {"id": rev_id, "field_type": "link", "col_name": rev_cname}, schema=schema)
            config["reverse_field_id"] = rev_id
            conn.execute(
                f"UPDATE {prefix}data_fields SET config_json = ? WHERE id = ?",
                (json.dumps(config, ensure_ascii=False), fid),
            )

    if pool["fts_enabled"] and data.field_type not in ("lookup", "rollup", "secret_ref"):
        ensure_fts_index(conn, pool_id, list_fields(conn, pool_id, schema=schema), rebuild=True, schema=schema)

    conn.execute(f"UPDATE {prefix}data_pools SET updated_at = ? WHERE id = ?", (now_iso, pool_id))
    row = conn.execute(f"SELECT * FROM {prefix}data_fields WHERE id = ?", (fid,)).fetchone()
    return row_to_field(row)


def update_field(
    conn: sqlite3.Connection,
    pool_id: str,
    field_id: str,
    data: DataFieldUpdate,
    now_iso: str,
    *,
    schema: str = "",
) -> Optional[dict[str, Any]]:
    prefix = f"{schema}." if schema else ""
    row = conn.execute(
        f"SELECT * FROM {prefix}data_fields WHERE pool_id = ? AND id = ?", (pool_id, field_id)
    ).fetchone()
    if not row:
        return None
    cur = row_to_field(row)
    name = data.name.strip() if data.name is not None else cur["name"]
    if not name:
        raise ValueError("字段名称不能为空")
    fkey = cur["field_key"]
    if data.field_key is not None and data.field_key.strip() and data.field_key.strip() != cur["field_key"]:
        existing_keys = {
            f["field_key"] for f in list_fields(conn, pool_id, schema=schema) if f["id"] != field_id
        }
        fkey = normalize_field_key(data.field_key, existing_keys)
    ftype = data.field_type if data.field_type is not None else cur["field_type"]
    cfg = {**cur["config"], **(data.config or {})} if data.config is not None else cur["config"]
    order_idx = data.order_index if data.order_index is not None else cur["order_index"]
    is_unique = cur["is_unique"] if data.is_unique is None else bool(data.is_unique)
    is_indexed = cur["is_indexed"] if data.is_indexed is None else bool(data.is_indexed)
    if is_unique:
        is_indexed = True
    if ftype in ("lookup", "rollup"):
        is_indexed = False
        is_unique = False
    conn.execute(
        f"""
        UPDATE {prefix}data_fields
        SET name = ?, field_key = ?, field_type = ?, config_json = ?, order_index = ?,
            is_indexed = ?, is_unique = ?, updated_at = ?
        WHERE id = ? AND pool_id = ?
        """,
        (
            name, fkey, ftype, json.dumps(cfg, ensure_ascii=False), order_idx,
            int(is_indexed), int(is_unique), now_iso, field_id, pool_id,
        ),
    )
    updated_meta = {"id": field_id, "field_type": ftype, "col_name": cur["col_name"]}
    ensure_field_column(conn, pool_id, updated_meta, schema=schema)
    if is_indexed or is_unique:
        ensure_field_index(conn, pool_id, updated_meta, unique=is_unique, schema=schema)
    elif cur["is_indexed"] or cur["is_unique"]:
        drop_field_index(conn, pool_id, field_id, schema=schema)
    conn.execute(f"UPDATE {prefix}data_pools SET updated_at = ? WHERE id = ?", (now_iso, pool_id))
    updated = conn.execute(f"SELECT * FROM {prefix}data_fields WHERE id = ?", (field_id,)).fetchone()
    return row_to_field(updated)


def delete_field(conn: sqlite3.Connection, pool_id: str, field_id: str, now_iso: str, *, schema: str = "") -> bool:
    prefix = f"{schema}." if schema else ""
    row = conn.execute(
        f"SELECT * FROM {prefix}data_fields WHERE pool_id = ? AND id = ?", (pool_id, field_id)
    ).fetchone()
    if not row:
        return False
    fld = row_to_field(row)
    rev_id = fld["config"].get("reverse_field_id")
    if rev_id:
        rev_row = conn.execute(f"SELECT * FROM {prefix}data_fields WHERE id = ?", (rev_id,)).fetchone()
        if rev_row:
            rev_cfg = json.loads(rev_row["config_json"] or "{}")
            rev_cfg.pop("reverse_field_id", None)
            conn.execute(
                f"UPDATE {prefix}data_fields SET config_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(rev_cfg, ensure_ascii=False), now_iso, rev_id),
            )
    drop_field_index(conn, pool_id, field_id, schema=schema)
    conn.execute(f"DELETE FROM {prefix}data_fields WHERE id = ? AND pool_id = ?", (field_id, pool_id))
    pool_row = conn.execute(
        f"SELECT primary_field_id, fts_enabled FROM {prefix}data_pools WHERE id = ?", (pool_id,)
    ).fetchone()
    if pool_row and pool_row["primary_field_id"] == field_id:
        remaining = list_fields(conn, pool_id, schema=schema)
        next_primary = remaining[0]["id"] if remaining else ""
        conn.execute(f"UPDATE {prefix}data_pools SET primary_field_id = ? WHERE id = ?", (next_primary, pool_id))
    if pool_row and pool_row["fts_enabled"]:
        ensure_fts_index(conn, pool_id, list_fields(conn, pool_id, schema=schema), rebuild=True, schema=schema)
    conn.execute(f"UPDATE {prefix}data_pools SET updated_at = ? WHERE id = ?", (now_iso, pool_id))
    return True


def create_view(conn: sqlite3.Connection, pool_id: str, data: DataViewCreate, now_iso: str) -> dict[str, Any]:
    if not conn.execute("SELECT 1 FROM data_pools WHERE id = ?", (pool_id,)).fetchone():
        raise KeyError(f"数据表不存在: {pool_id}")
    existing = list_views(conn, pool_id)
    order_idx = max((v["order_index"] for v in existing), default=-1) + 1
    vid = new_id("viw")
    conn.execute(
        """
        INSERT INTO data_views (id, pool_id, name, view_type, filters_json, sorts_json, hidden_fields_json, group_by_field_id, order_index, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            vid,
            pool_id,
            data.name.strip() or "新视图",
            data.view_type,
            json.dumps([f.model_dump() for f in data.filters], ensure_ascii=False),
            json.dumps([s.model_dump() for s in data.sorts], ensure_ascii=False),
            json.dumps(data.hidden_fields or [], ensure_ascii=False),
            data.group_by_field_id or "",
            order_idx,
            now_iso,
            now_iso,
        ),
    )
    row = conn.execute("SELECT * FROM data_views WHERE id = ?", (vid,)).fetchone()
    return row_to_view(row)


def update_view(conn: sqlite3.Connection, pool_id: str, view_id: str, data: DataViewUpdate, now_iso: str) -> Optional[dict[str, Any]]:
    row = conn.execute("SELECT * FROM data_views WHERE pool_id = ? AND id = ?", (pool_id, view_id)).fetchone()
    if not row:
        return None
    cur = row_to_view(row)
    name = data.name.strip() if data.name is not None else cur["name"]
    vtype = data.view_type if data.view_type is not None else cur["view_type"]
    filters = [f.model_dump() for f in data.filters] if data.filters is not None else cur["filters"]
    sorts = [s.model_dump() for s in data.sorts] if data.sorts is not None else cur["sorts"]
    hidden = data.hidden_fields if data.hidden_fields is not None else cur["hidden_fields"]
    group_by = data.group_by_field_id if data.group_by_field_id is not None else cur["group_by_field_id"]
    conn.execute(
        """
        UPDATE data_views
        SET name = ?, view_type = ?, filters_json = ?, sorts_json = ?, hidden_fields_json = ?, group_by_field_id = ?, updated_at = ?
        WHERE id = ? AND pool_id = ?
        """,
        (
            name,
            vtype,
            json.dumps(filters, ensure_ascii=False),
            json.dumps(sorts, ensure_ascii=False),
            json.dumps(hidden, ensure_ascii=False),
            group_by,
            now_iso,
            view_id,
            pool_id,
        ),
    )
    updated = conn.execute("SELECT * FROM data_views WHERE id = ?", (view_id,)).fetchone()
    return row_to_view(updated)


def delete_view(conn: sqlite3.Connection, pool_id: str, view_id: str) -> bool:
    cur = conn.execute("DELETE FROM data_views WHERE id = ? AND pool_id = ?", (view_id, pool_id))
    return cur.rowcount > 0


def _normalize_link_ids(raw_val: Any, allow_multiple: bool) -> list[str]:
    if raw_val is None or raw_val == "":
        return []
    if isinstance(raw_val, str):
        s = raw_val.strip()
        if s.startswith("[") and s.endswith("]"):
            try:
                raw_val = json.loads(s)
            except Exception:
                return [s] if s else []
        else:
            return [s] if s else []
    if isinstance(raw_val, dict):
        rid = str(raw_val.get("id") or raw_val.get("_id") or "").strip()
        return [rid] if rid else []
    if isinstance(raw_val, list):
        out: list[str] = []
        seen: set[str] = set()
        for entry in raw_val:
            if isinstance(entry, dict):
                rid = str(entry.get("id") or entry.get("_id") or "").strip()
            else:
                rid = str(entry or "").strip()
            if rid and rid not in seen:
                seen.add(rid)
                out.append(rid)
        return out if allow_multiple else out[:1]
    return []


def _mutate_target_json_link(
    conn: sqlite3.Connection,
    dst_pool_id: str,
    dst_item_id: str,
    rev_field: dict[str, Any],
    src_item_id: str,
    *,
    add: bool,
    allow_multiple: bool,
    now_iso: str,
    schema: str = "",
) -> None:
    prefix = f"{schema}." if schema else ""
    dst_tbl = pool_table_name(dst_pool_id)
    cname = ensure_field_column(conn, dst_pool_id, rev_field, schema=schema)
    if not cname:
        return
    row = conn.execute(
        f"SELECT status, {cname} AS cell_val FROM {prefix}{dst_tbl} WHERE row_uid = ?",
        (dst_item_id,),
    ).fetchone()
    if not row:
        return
    if row["status"] in (STATUS_CLAIMED, STATUS_REVIEW):
        raise ClaimConflict("反向关联的记录正在执行或待核对，暂时无法修改")
    cur_list = _normalize_link_ids(row["cell_val"], allow_multiple=True)
    if add:
        if src_item_id not in cur_list:
            cur_list = cur_list + [src_item_id] if allow_multiple else [src_item_id]
    else:
        cur_list = [x for x in cur_list if x != src_item_id]
    encoded = json.dumps(cur_list, ensure_ascii=False)
    conn.execute(
        f"UPDATE {prefix}{dst_tbl} SET {cname} = ?, updated_at = ? WHERE row_uid = ?",
        (encoded, iso_to_ms(now_iso) or 0, dst_item_id),
    )


def valid_link_ids(conn: sqlite3.Connection, config: dict[str, Any], value: Any, *, schema: str = "") -> list[str]:
    ids = _normalize_link_ids(value, allow_multiple=bool(config.get("allow_multiple")))
    target = config.get("target_pool_id")
    if not ids or not target:
        return []
    prefix = f"{schema}." if schema else ""
    dst_tbl = pool_table_name(str(target))
    marks = ",".join("?" for _ in ids)
    try:
        found = {r["row_uid"] for r in conn.execute(
            f"SELECT row_uid FROM {prefix}{dst_tbl} WHERE row_uid IN ({marks})",
            ids,
        )}
    except sqlite3.OperationalError:
        return []
    return [rid for rid in ids if rid in found]


def sync_item_links(
    conn: sqlite3.Connection,
    pool_id: str,
    item_id: str,
    val_obj: Any,
    now_iso: str,
    *,
    schema: str = "",
) -> Any:
    """Sync data_links (and symmetric reverse link fields) for a row's link fields."""
    if not isinstance(val_obj, dict):
        return val_obj
    prefix = f"{schema}." if schema else ""
    fields = [f for f in list_fields(conn, pool_id, schema=schema) if f["field_type"] == "link"]
    if not fields:
        return val_obj

    src_tbl = pool_table_name(pool_id)
    for f in fields:
        fkey = f["field_key"]
        fname = f["name"]
        raw_present = fkey in val_obj or fname in val_obj
        if not raw_present:
            continue
        raw_val = val_obj.get(fkey, val_obj.get(fname))
        dst_pool_id = str(f["config"].get("target_pool_id") or "")
        valid_ids = valid_link_ids(conn, f["config"], raw_val, schema=schema)

        old_rows = conn.execute(
            f"SELECT dst_item_id FROM {prefix}data_links WHERE src_item_id = ? AND src_field_id = ? ORDER BY seq ASC",
            (item_id, f["id"]),
        ).fetchall()
        old_ids = [r["dst_item_id"] for r in old_rows]

        if old_ids != valid_ids:
            conn.execute(
                f"DELETE FROM {prefix}data_links WHERE src_item_id = ? AND src_field_id = ?",
                (item_id, f["id"]),
            )
            for idx, dst_id in enumerate(valid_ids):
                conn.execute(
                    f"""
                    INSERT INTO {prefix}data_links (id, src_pool_id, src_item_id, src_field_id, dst_pool_id, dst_item_id, seq)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (new_id("lnk"), pool_id, item_id, f["id"], dst_pool_id, dst_id, idx),
                )

            rev_fid = f["config"].get("reverse_field_id")
            if rev_fid and dst_pool_id:
                rev_row = conn.execute(f"SELECT * FROM {prefix}data_fields WHERE id = ?", (rev_fid,)).fetchone()
                if rev_row:
                    rev_field = row_to_field(rev_row)
                    rev_multi = bool(rev_field["config"].get("allow_multiple", True))
                    removed = set(old_ids) - set(valid_ids)
                    added = [x for x in valid_ids if x not in set(old_ids)]
                    for dst_id in removed:
                        conn.execute(
                            f"DELETE FROM {prefix}data_links WHERE src_item_id = ? AND src_field_id = ? AND dst_item_id = ?",
                            (dst_id, rev_fid, item_id),
                        )
                        _mutate_target_json_link(
                            conn, dst_pool_id, dst_id, rev_field, item_id,
                            add=False, allow_multiple=rev_multi, now_iso=now_iso, schema=schema,
                        )
                    for dst_id in added:
                        if not rev_multi:
                            conn.execute(
                                f"DELETE FROM {prefix}data_links WHERE src_item_id = ? AND src_field_id = ?",
                                (dst_id, rev_fid),
                            )
                        exists = conn.execute(
                            f"SELECT 1 FROM {prefix}data_links WHERE src_item_id = ? AND src_field_id = ? AND dst_item_id = ?",
                            (dst_id, rev_fid, item_id),
                        ).fetchone()
                        if not exists:
                            max_seq = conn.execute(
                                f"SELECT COALESCE(MAX(seq), -1) FROM {prefix}data_links WHERE src_item_id = ? AND src_field_id = ?",
                                (dst_id, rev_fid),
                            ).fetchone()[0]
                            conn.execute(
                                f"""
                                INSERT INTO {prefix}data_links (id, src_pool_id, src_item_id, src_field_id, dst_pool_id, dst_item_id, seq)
                                VALUES (?, ?, ?, ?, ?, ?, ?)
                                """,
                                (new_id("lnk"), dst_pool_id, dst_id, rev_fid, pool_id, item_id, max_seq + 1),
                            )
                        _mutate_target_json_link(
                            conn, dst_pool_id, dst_id, rev_field, item_id,
                            add=True, allow_multiple=rev_multi, now_iso=now_iso, schema=schema,
                        )

        if fkey not in val_obj and fname in val_obj:
            val_obj.pop(fname, None)
        val_obj[fkey] = valid_ids
        cname = ensure_field_column(conn, pool_id, f, schema=schema)
        if cname:
            conn.execute(
                f"UPDATE {prefix}{src_tbl} SET {cname} = ? WHERE row_uid = ?",
                (encode_cell_value("link", valid_ids), item_id),
            )
    return val_obj


def _field_by_identifier(fields: list[dict[str, Any]], ident: str) -> Optional[dict[str, Any]]:
    for f in fields:
        if f["id"] == ident or f["field_key"] == ident or f["name"] == ident:
            return f
    return None


def _item_display_label(
    item: dict[str, Any],
    primary_field_id: str,
    fields: list[dict[str, Any]],
) -> str:
    val = item.get("value")
    if isinstance(val, dict):
        pf = next((f for f in fields if f["id"] == primary_field_id), None)
        if pf:
            pv = val.get(pf["field_key"])
            if pv not in (None, "", []):
                return str(pv)[:60]
        for f in fields:
            if f["field_type"] in ("text", "number", "select"):
                fv = val.get(f["field_key"])
                if fv not in (None, "", []):
                    return str(fv)[:60]
        for v in val.values():
            if v not in (None, "", []):
                return str(v)[:60]
    raw = str(item.get("raw_text") or "").strip()
    return raw[:60] if raw else f"#{item.get('seq', '')}"


def resolve_pool_rows(
    conn: sqlite3.Connection,
    pool: dict[str, Any],
    items: list[dict[str, Any]],
    fields: list[dict[str, Any]],
    *,
    schema: str = "",
    blob_store: Optional[BlobStore] = None,
) -> list[dict[str, Any]]:
    """Enrich rows with `resolved` values for link, lookup, rollup, and masked secret_ref fields."""
    if not items:
        return items

    link_fields = [f for f in fields if f["field_type"] == "link"]
    lookup_fields = [f for f in fields if f["field_type"] == "lookup"]
    rollup_fields = [f for f in fields if f["field_type"] == "rollup"]
    secret_fields = [f for f in fields if f["field_type"] == "secret_ref"]

    if not (link_fields or lookup_fields or rollup_fields or secret_fields):
        return items

    prefix = f"{schema}." if schema else ""
    item_ids = [it["id"] for it in items if it.get("id")]
    link_rows = []
    if item_ids:
        marks = ",".join("?" for _ in item_ids)
        link_rows = conn.execute(
            f"SELECT src_item_id, src_field_id, dst_pool_id, dst_item_id FROM {prefix}data_links WHERE src_item_id IN ({marks}) ORDER BY seq ASC",
            item_ids,
        ).fetchall()

    # Group links: (src_item_id, src_field_id) -> [dst_item_id]
    links_map: dict[tuple[str, str], list[str]] = {}
    dst_pool_ids: set[str] = set()
    dst_ids_by_pool: dict[str, set[str]] = {}
    for lr in link_rows:
        links_map.setdefault((lr["src_item_id"], lr["src_field_id"]), []).append(lr["dst_item_id"])
        dst_pool_ids.add(lr["dst_pool_id"])
        dst_ids_by_pool.setdefault(lr["dst_pool_id"], set()).add(lr["dst_item_id"])

    # Also honor direct IDs stored in cells if data_links wasn't populated yet
    for it in items:
        val = it.get("value")
        if not isinstance(val, dict):
            continue
        for lf in link_fields:
            key = (it["id"], lf["id"])
            if key not in links_map:
                ids = _normalize_link_ids(val.get(lf["field_key"]), allow_multiple=True)
                if ids:
                    links_map[key] = ids
                    tp = str(lf["config"].get("target_pool_id") or "")
                    if tp:
                        dst_pool_ids.add(tp)
                        dst_ids_by_pool.setdefault(tp, set()).update(ids)

    dst_fields_by_pool: dict[str, list[dict[str, Any]]] = {}
    dst_primary_by_pool: dict[str, str] = {}
    if dst_pool_ids:
        pm = ",".join("?" for _ in dst_pool_ids)
        for pr in conn.execute(
            f"SELECT id, primary_field_id FROM {prefix}data_pools WHERE id IN ({pm})",
            list(dst_pool_ids),
        ).fetchall():
            dst_primary_by_pool[pr["id"]] = pr["primary_field_id"] or ""
            dst_fields_by_pool[pr["id"]] = list_fields(conn, pr["id"], schema=schema)

    dst_items: dict[str, dict[str, Any]] = {}
    for dpid, dids in dst_ids_by_pool.items():
        if not dids:
            continue
        dtbl = pool_table_name(dpid)
        dfields = dst_fields_by_pool.get(dpid, [])
        dm = ",".join("?" for _ in dids)
        try:
            rows = conn.execute(
                f"SELECT * FROM {prefix}{dtbl} WHERE row_uid IN ({dm})",
                list(dids),
            ).fetchall()
        except sqlite3.OperationalError:
            continue
        for r in rows:
            decoded = decode_physical_row(r, dpid, dfields, blob_store)
            dst_items[decoded["id"]] = decoded

    # Cache nested lookup resolution to avoid N+1 on chained lookups
    for dpid in dst_pool_ids:
        dp_items = [di for di in dst_items.values() if di["pool_id"] == dpid]
        dp_fields = dst_fields_by_pool.get(dpid, [])
        if any(f["field_type"] in ("link", "lookup", "rollup", "secret_ref") for f in dp_fields):
            for di in dp_items:
                di_res: dict[str, Any] = {}
                val = di.get("value")
                if isinstance(val, dict):
                    for df in dp_fields:
                        if df["field_type"] == "secret_ref":
                            sk = str(val.get(df["field_key"]) or "")
                            di_res[df["field_key"]] = {"key": sk, "masked": "••••••••" if sk else ""}
                        elif df["field_type"] == "link":
                            sub_ids = [
                                lr["dst_item_id"]
                                for lr in conn.execute(
                                    f"SELECT dst_item_id FROM {prefix}data_links WHERE src_item_id = ? AND src_field_id = ? ORDER BY seq ASC",
                                    (di["id"], df["id"]),
                                ).fetchall()
                            ]
                            sub_pool_id = df["config"].get("target_pool_id", "")
                            sub_fields = list_fields(conn, sub_pool_id, schema=schema) if sub_pool_id else []
                            sub_primary = ""
                            if sub_pool_id:
                                spr = conn.execute(
                                    f"SELECT primary_field_id FROM {prefix}data_pools WHERE id = ?", (sub_pool_id,)
                                ).fetchone()
                                sub_primary = (spr["primary_field_id"] or "") if spr else ""
                            sub_list = []
                            if sub_ids and sub_pool_id:
                                stbl = pool_table_name(sub_pool_id)
                                sm = ",".join("?" for _ in sub_ids)
                                try:
                                    srows = {
                                        r["row_uid"]: decode_physical_row(r, sub_pool_id, sub_fields, blob_store)
                                        for r in conn.execute(
                                            f"SELECT * FROM {prefix}{stbl} WHERE row_uid IN ({sm})",
                                            sub_ids,
                                        ).fetchall()
                                    }
                                except sqlite3.OperationalError:
                                    srows = {}
                                for sid in sub_ids:
                                    sdict = srows.get(sid)
                                    if sdict:
                                        sub_list.append({
                                            "id": sid,
                                            "pool_id": sub_pool_id,
                                            "status": sdict["status"],
                                            "label": _item_display_label(sdict, sub_primary, sub_fields),
                                        })
                            di_res[df["field_key"]] = sub_list
                di["_nested_resolved"] = di_res

    fields_by_id = {f["id"]: f for f in fields}

    for it in items:
        resolved: dict[str, Any] = {}
        val = it.get("value")
        val_dict = val if isinstance(val, dict) else {}

        for sf in secret_fields:
            sk = str(val_dict.get(sf["field_key"]) or "")
            resolved[sf["field_key"]] = {"key": sk, "masked": "••••••••" if sk else ""}

        for lf in link_fields:
            linked_ids = links_map.get((it["id"], lf["id"]), [])
            entries = []
            for did in linked_ids:
                di = dst_items.get(did)
                if not di:
                    continue
                dfields = dst_fields_by_pool.get(di["pool_id"], [])
                dprimary = dst_primary_by_pool.get(di["pool_id"], "")
                entries.append({
                    "id": did,
                    "pool_id": di["pool_id"],
                    "status": di["status"],
                    "label": _item_display_label(di, dprimary, dfields),
                })
            resolved[lf["field_key"]] = entries

        def _extract_from_linked(link_field_id: str, target_field_id: str) -> list[Any]:
            lf = fields_by_id.get(link_field_id)
            if not lf:
                return []
            linked_ids = links_map.get((it["id"], lf["id"]), [])
            out_vals: list[Any] = []
            for did in linked_ids:
                di = dst_items.get(did)
                if not di:
                    continue
                dfields = dst_fields_by_pool.get(di["pool_id"], [])
                tf = _field_by_identifier(dfields, target_field_id)
                if not tf:
                    continue
                tkey = tf["field_key"]
                if tf["field_type"] == "secret_ref":
                    out_vals.append(di.get("_nested_resolved", {}).get(tkey) or {"key": "", "masked": ""})
                elif tf["field_type"] == "link":
                    out_vals.append(di.get("_nested_resolved", {}).get(tkey) or [])
                elif isinstance(di.get("value"), dict):
                    out_vals.append(di["value"].get(tkey))
            return out_vals

        for lkf in lookup_fields:
            l_fid = str(lkf["config"].get("link_field_id") or "")
            t_fid = str(lkf["config"].get("target_field_id") or "")
            vals = _extract_from_linked(l_fid, t_fid)
            lf = fields_by_id.get(l_fid)
            multi = bool(lf and lf["config"].get("allow_multiple"))
            resolved[lkf["field_key"]] = vals if multi else (vals[0] if vals else None)

        for rf in rollup_fields:
            l_fid = str(rf["config"].get("link_field_id") or "")
            t_fid = str(rf["config"].get("target_field_id") or "")
            agg = str(rf["config"].get("agg") or "count")
            lf = fields_by_id.get(l_fid)
            linked_ids = links_map.get((it["id"], lf["id"]), []) if lf else []
            if agg == "count":
                resolved[rf["field_key"]] = sum(1 for did in linked_ids if did in dst_items)
                continue
            vals = _extract_from_linked(l_fid, t_fid)
            non_empty = [v for v in vals if v not in (None, "", [])]
            if agg == "count_non_empty":
                resolved[rf["field_key"]] = len(non_empty)
            elif agg == "join":
                resolved[rf["field_key"]] = ", ".join(str(v) for v in non_empty)
            elif agg in ("sum", "avg", "min", "max"):
                nums: list[float] = []
                for v in non_empty:
                    try:
                        nums.append(float(v))
                    except (TypeError, ValueError):
                        pass
                if not nums:
                    resolved[rf["field_key"]] = 0 if agg == "sum" else None
                elif agg == "sum":
                    total = sum(nums)
                    resolved[rf["field_key"]] = int(total) if total.is_integer() else round(total, 4)
                elif agg == "avg":
                    resolved[rf["field_key"]] = round(sum(nums) / len(nums), 4)
                elif agg == "min":
                    m = min(nums)
                    resolved[rf["field_key"]] = int(m) if m.is_integer() else m
                elif agg == "max":
                    m = max(nums)
                    resolved[rf["field_key"]] = int(m) if m.is_integer() else m
            else:
                resolved[rf["field_key"]] = len(non_empty)

        it["resolved"] = resolved
    return items


def _cell_value_for_eval(item: dict[str, Any], field_ident: str, fields: list[dict[str, Any]]) -> Any:
    if field_ident == "status":
        return item.get("status", "")
    f = _field_by_identifier(fields, field_ident)
    fkey = f["field_key"] if f else field_ident
    resolved = item.get("resolved") or {}
    if fkey in resolved:
        rv = resolved[fkey]
        if isinstance(rv, list):
            return ", ".join(str(x.get("label") if isinstance(x, dict) else x) for x in rv)
        if isinstance(rv, dict) and "key" in rv:
            return rv["key"]
        return rv
    val = item.get("value")
    if isinstance(val, dict):
        if fkey in val:
            return val[fkey]
        if field_ident in val:
            return val[field_ident]
    return None


def match_row_filters(
    item: dict[str, Any],
    filters: list[dict[str, Any]],
    fields: list[dict[str, Any]],
) -> bool:
    for rule in filters:
        f_ident = str(rule.get("field") or "").strip()
        if not f_ident:
            continue
        op = str(rule.get("op") or "eq")
        target = rule.get("value")
        actual = _cell_value_for_eval(item, f_ident, fields)

        if op == "is_empty":
            if actual not in (None, "", [], {}):
                return False
            continue
        if op == "is_not_empty":
            if actual in (None, "", [], {}):
                return False
            continue

        a_str = "" if actual is None else str(actual)
        t_str = "" if target is None else str(target)

        if op == "eq":
            if a_str.casefold() != t_str.casefold():
                return False
        elif op == "neq":
            if a_str.casefold() == t_str.casefold():
                return False
        elif op == "contains":
            if t_str.casefold() not in a_str.casefold():
                return False
        elif op == "not_contains":
            if t_str.casefold() in a_str.casefold():
                return False
        elif op in ("gt", "gte", "lt", "lte"):
            try:
                na, nt = float(actual), float(target)
                if op == "gt" and not (na > nt):
                    return False
                if op == "gte" and not (na >= nt):
                    return False
                if op == "lt" and not (na < nt):
                    return False
                if op == "lte" and not (na <= nt):
                    return False
            except (TypeError, ValueError):
                if op == "gt" and not (a_str > t_str):
                    return False
                if op == "gte" and not (a_str >= t_str):
                    return False
                if op == "lt" and not (a_str < t_str):
                    return False
                if op == "lte" and not (a_str <= t_str):
                    return False
    return True


def sort_resolved_rows(
    items: list[dict[str, Any]],
    sorts: list[dict[str, Any]],
    fields: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if not sorts:
        return items
    result = list(items)
    for rule in reversed(sorts):
        f_ident = str(rule.get("field") or "").strip()
        if not f_ident:
            continue
        reverse = str(rule.get("direction") or "asc").lower() == "desc"

        def _key(it: dict[str, Any], fi: str = f_ident) -> tuple[int, Any]:
            v = _cell_value_for_eval(it, fi, fields)
            if v in (None, ""):
                return (1, "")
            try:
                return (0, (0, float(v)))
            except (TypeError, ValueError):
                return (0, (1, str(v).casefold()))

        result.sort(key=_key, reverse=reverse)
    return result


def build_starter_templates(db_obj: Any, template_key: str) -> dict[str, Any]:
    """Create ready-to-use multidimensional table templates demonstrating atomic relations."""
    if template_key == "account_proxy":
        proxy_name = "示例_代理节点库"
        acc_name = "示例_账号资产库"
        if db_obj.get_pool(proxy_name, include_items=False) or db_obj.get_pool(acc_name, include_items=False):
            raise ValueError("示例关联表「示例_代理节点库 / 示例_账号资产库」已存在")

        proxy_table = db_obj.create_pool(
            DataPoolCreate(
                name=proxy_name,
                description="原子化代理池：修改代理 IP 后，所有引用该代理的账号自动同步更新",
                mode="cycle",
                fields=[
                    DataFieldCreate(name="节点名称", field_type="text"),
                    DataFieldCreate(name="代理地址", field_type="text"),
                    DataFieldCreate(name="端口", field_type="number"),
                    DataFieldCreate(
                        name="地区",
                        field_type="select",
                        config={
                            "options": [
                                {"id": "us", "label": "美区", "color": "blue"},
                                {"id": "jp", "label": "日区", "color": "emerald"},
                                {"id": "sg", "label": "新加坡", "color": "violet"},
                            ]
                        },
                    ),
                ],
            )
        )
        p_res = db_obj.push_pool_items(
            proxy_table["id"],
            [
                {"节点名称": "美西节点-01", "代理地址": "198.51.100.11", "端口": 8080, "地区": "美区"},
                {"节点名称": "东京节点-02", "代理地址": "203.0.113.22", "端口": 1080, "地区": "日区"},
            ],
        )
        proxy_ids = [it["id"] for it in p_res["pool"]["items"]]

        acc_table = db_obj.create_pool(
            DataPoolCreate(
                name=acc_name,
                description="多维账号库：关联代理节点、安全引用凭据，流程可直接写 {{row.绑定代理.代理地址}}",
                mode="consume_once",
                fields=[
                    DataFieldCreate(name="账号名称", field_type="text"),
                    DataFieldCreate(name="登录密码", field_type="secret_ref"),
                    DataFieldCreate(
                        name="绑定代理",
                        field_type="link",
                        config={"target_pool_id": proxy_table["id"], "allow_multiple": False},
                    ),
                    DataFieldCreate(
                        name="分组标签",
                        field_type="select",
                        config={
                            "options": [
                                {"id": "vip", "label": "主力号", "color": "emerald"},
                                {"id": "test", "label": "测试号", "color": "amber"},
                            ]
                        },
                    ),
                    DataFieldCreate(name="备注", field_type="text"),
                ],
            )
        )
        acc_fields = acc_table["fields"]
        link_field = next(f for f in acc_fields if f["field_type"] == "link")
        proxy_addr_fid = next(f["id"] for f in proxy_table["fields"] if f["field_key"] == "代理地址")
        db_obj.create_pool_field(
            acc_table["id"],
            DataFieldCreate(
                name="代理IP(引用)",
                field_key="代理IP",
                field_type="lookup",
                config={"link_field_id": link_field["id"], "target_field_id": proxy_addr_fid},
            ),
        )
        rev_fid = link_field["config"].get("reverse_field_id")
        if rev_fid:
            db_obj.create_pool_field(
                proxy_table["id"],
                DataFieldCreate(
                    name="绑定账号数",
                    field_type="rollup",
                    config={"link_field_id": rev_fid, "agg": "count"},
                ),
            )

        db_obj.push_pool_items(
            acc_table["id"],
            [
                {"账号名称": "alpha_shop_01", "登录密码": "", "绑定代理": [proxy_ids[0]], "分组标签": "主力号", "备注": "示例账号 1"},
                {"账号名称": "beta_shop_02", "登录密码": "", "绑定代理": [proxy_ids[1]], "分组标签": "测试号", "备注": "示例账号 2"},
            ],
        )
        return {"created": [proxy_table["id"], acc_table["id"]], "primary_id": acc_table["id"]}

    if template_key == "task_pipeline":
        t_name = "示例_多阶段采集流水线"
        if db_obj.get_pool(t_name, include_items=False):
            raise ValueError(f"「{t_name}」已存在")
        tbl = db_obj.create_pool(
            DataPoolCreate(
                name=t_name,
                description="单表驱动多流程接力：通过视图筛选「待采集 / 待审核 / 失败」，跑完直接更新同一行",
                mode="consume_once",
                fields=[
                    DataFieldCreate(name="目标关键词", field_type="text"),
                    DataFieldCreate(
                        name="阶段状态",
                        field_type="select",
                        config={
                            "options": [
                                {"id": "s1", "label": "待采集", "color": "blue"},
                                {"id": "s2", "label": "待AI清洗", "color": "amber"},
                                {"id": "s3", "label": "已完成", "color": "emerald"},
                                {"id": "s4", "label": "失败", "color": "rose"},
                            ]
                        },
                    ),
                    DataFieldCreate(name="采集结果", field_type="text"),
                    DataFieldCreate(name="人工复核", field_type="boolean"),
                ],
            )
        )
        db_obj.create_pool_view(
            tbl["id"],
            DataViewCreate(
                name="待采集",
                view_type="grid",
                filters=[ViewFilterRule(field="阶段状态", op="eq", value="待采集")],
            ),
        )
        db_obj.create_pool_view(
            tbl["id"],
            DataViewCreate(
                name="失败重试",
                view_type="grid",
                filters=[ViewFilterRule(field="阶段状态", op="eq", value="失败")],
            ),
        )
        stage_fid = next(f["id"] for f in tbl["fields"] if f["field_key"] == "阶段状态")
        db_obj.create_pool_view(
            tbl["id"],
            DataViewCreate(
                name="阶段看板",
                view_type="kanban",
                group_by_field_id=stage_fid,
            ),
        )
        db_obj.push_pool_items(
            tbl["id"],
            [
                {"目标关键词": "机械键盘", "阶段状态": "待采集", "采集结果": "", "人工复核": False},
                {"目标关键词": "人体工学椅", "阶段状态": "待AI清洗", "采集结果": "已抓取 12 条价格", "人工复核": False},
                {"目标关键词": "4K 显示器", "阶段状态": "失败", "采集结果": "页面超时", "人工复核": False},
            ],
        )
        return {"created": [tbl["id"]], "primary_id": tbl["id"]}

    raise ValueError(f"未知的模板类型: {template_key}")
