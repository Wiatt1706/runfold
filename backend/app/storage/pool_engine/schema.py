"""Physical Table-per-Pool schema, integer codecs, O(1) stats triggers, and FTS5 helpers."""
from __future__ import annotations

from datetime import datetime, timedelta
import json
import re
import sqlite3
from typing import Any, Optional

from app.storage.base import ensure_columns
from app.storage.pool_engine.blobs import BlobStore

STATUS_AVAILABLE = 0
STATUS_CLAIMED = 1
STATUS_REVIEW = 2
STATUS_CONSUMED = 3

STATUS_TO_INT: dict[str, int] = {
    "available": STATUS_AVAILABLE,
    "claimed": STATUS_CLAIMED,
    "review": STATUS_REVIEW,
    "consumed": STATUS_CONSUMED,
}
INT_TO_STATUS: dict[int, str] = {v: k for k, v in STATUS_TO_INT.items()}

_EPOCH = datetime(1970, 1, 1)
_IDENT_RE = re.compile(r"[^a-zA-Z0-9_]")
_JSON_SCALAR_PREFIX = "\x01json:"


def _safe_suffix(raw_id: str) -> str:
    cleaned = _IDENT_RE.sub("_", str(raw_id or "").strip())
    if not cleaned:
        raise ValueError(f"无效的标识符: {raw_id!r}")
    return cleaned


def pool_table_name(pool_id: str) -> str:
    return f"dp_{_safe_suffix(pool_id)}"


def field_col_name(field_id: str) -> str:
    return f"c_{_safe_suffix(field_id)}"


def fts_table_name(pool_id: str) -> str:
    return f"fts_{_safe_suffix(pool_id)}"


def field_index_name(pool_id: str, field_id: str) -> str:
    return f"idx_{_safe_suffix(pool_id)}_{_safe_suffix(field_id)}"


def sql_type_for_field(field_type: str) -> str:
    if field_type == "number":
        return "REAL"
    if field_type == "boolean":
        return "INTEGER"
    return "TEXT"


def iso_to_ms(value: Any) -> Optional[int]:
    """Convert a naive local ISO timestamp string (or int ms) into lossless 64-bit integer ms."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip()
    if not text:
        return None
    normalized = text.replace("T", " ").rstrip("Z")
    try:
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is not None:
            dt = dt.replace(tzinfo=None)
        return int(round((dt - _EPOCH).total_seconds() * 1000))
    except ValueError:
        return None


def ms_to_iso(ms: Any) -> str:
    """Convert stored local epoch ms back to `YYYY-MM-DD HH:MM:SS`."""
    if ms is None or ms == "":
        return ""
    if isinstance(ms, str):
        return ms
    dt = _EPOCH + timedelta(milliseconds=int(ms))
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def apply_pool_pragmas(conn: sqlite3.Connection, *, init_file: bool = False) -> None:
    """Apply high-performance SQLite settings to a `pools.db` connection."""
    if init_file:
        # Must be set before the first table is created on a brand-new database file.
        try:
            page_count = conn.execute("PRAGMA page_count;").fetchone()[0]
            if page_count == 0:
                conn.execute("PRAGMA page_size = 8192;")
                conn.execute("PRAGMA auto_vacuum = INCREMENTAL;")
        except sqlite3.DatabaseError:
            pass
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA temp_store = MEMORY;")
    conn.execute("PRAGMA cache_size = -64000;")
    try:
        conn.execute("PRAGMA mmap_size = 268435456;")
    except sqlite3.DatabaseError:
        pass


def init_pools_db_schema(conn: sqlite3.Connection) -> None:
    """Create catalog, link, claim, and O(1) stats tables inside `pools.db`."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS data_pools (
            id TEXT PRIMARY KEY,
            name TEXT UNIQUE NOT NULL,
            description TEXT DEFAULT '',
            mode TEXT NOT NULL DEFAULT 'consume_once',
            cycle_cursor INTEGER DEFAULT 0,
            primary_field_id TEXT DEFAULT '',
            default_view_id TEXT DEFAULT '',
            storage_table TEXT DEFAULT '',
            schema_version INTEGER NOT NULL DEFAULT 2,
            fts_enabled INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS data_fields (
            id TEXT PRIMARY KEY,
            pool_id TEXT NOT NULL,
            name TEXT NOT NULL,
            field_key TEXT NOT NULL,
            field_type TEXT NOT NULL DEFAULT 'text',
            config_json TEXT NOT NULL DEFAULT '{}',
            order_index INTEGER NOT NULL DEFAULT 0,
            is_system INTEGER NOT NULL DEFAULT 0,
            col_name TEXT NOT NULL DEFAULT '',
            is_indexed INTEGER NOT NULL DEFAULT 0,
            is_unique INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (pool_id) REFERENCES data_pools(id) ON DELETE CASCADE,
            UNIQUE(pool_id, field_key)
        );

        CREATE INDEX IF NOT EXISTS idx_data_fields_pool_order
            ON data_fields(pool_id, order_index);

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

        CREATE TABLE IF NOT EXISTS data_links (
            id TEXT PRIMARY KEY,
            src_pool_id TEXT NOT NULL,
            src_item_id TEXT NOT NULL,
            src_field_id TEXT NOT NULL,
            dst_pool_id TEXT NOT NULL,
            dst_item_id TEXT NOT NULL,
            seq INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY (src_pool_id) REFERENCES data_pools(id) ON DELETE CASCADE,
            FOREIGN KEY (src_field_id) REFERENCES data_fields(id) ON DELETE CASCADE,
            FOREIGN KEY (dst_pool_id) REFERENCES data_pools(id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_data_links_src
            ON data_links(src_item_id, src_field_id, seq);

        CREATE INDEX IF NOT EXISTS idx_data_links_dst
            ON data_links(dst_item_id, dst_pool_id);

        CREATE TABLE IF NOT EXISTS pool_stats (
            pool_id TEXT PRIMARY KEY REFERENCES data_pools(id) ON DELETE CASCADE,
            total_count INTEGER NOT NULL DEFAULT 0,
            available_count INTEGER NOT NULL DEFAULT 0,
            claimed_count INTEGER NOT NULL DEFAULT 0,
            review_count INTEGER NOT NULL DEFAULT 0,
            consumed_count INTEGER NOT NULL DEFAULT 0
        ) WITHOUT ROWID;

        CREATE TABLE IF NOT EXISTS data_pool_claims (
            item_id TEXT PRIMARY KEY,
            pool_id TEXT NOT NULL REFERENCES data_pools(id) ON DELETE RESTRICT,
            token TEXT UNIQUE,
            review_id TEXT UNIQUE,
            run_id TEXT NOT NULL,
            step_id TEXT NOT NULL,
            started INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            CHECK ((token IS NULL) <> (review_id IS NULL))
        );

        CREATE INDEX IF NOT EXISTS idx_pool_claims_run ON data_pool_claims(run_id);
        CREATE INDEX IF NOT EXISTS idx_pool_claims_pool ON data_pool_claims(pool_id);
        """
    )
    ensure_columns(
        conn,
        "data_pools",
        {
            "primary_field_id": "TEXT DEFAULT ''",
            "default_view_id": "TEXT DEFAULT ''",
            "storage_table": "TEXT DEFAULT ''",
            "schema_version": "INTEGER NOT NULL DEFAULT 2",
            "fts_enabled": "INTEGER NOT NULL DEFAULT 0",
        },
    )
    ensure_columns(
        conn,
        "data_fields",
        {
            "col_name": "TEXT NOT NULL DEFAULT ''",
            "is_indexed": "INTEGER NOT NULL DEFAULT 0",
            "is_unique": "INTEGER NOT NULL DEFAULT 0",
        },
    )


def _table_exists(conn: sqlite3.Connection, table_name: str, schema: str = "") -> bool:
    prefix = f"{schema}." if schema else ""
    row = conn.execute(
        f"SELECT 1 FROM {prefix}sqlite_master WHERE type='table' AND name = ?",
        (table_name,),
    ).fetchone()
    return row is not None


def _table_columns(conn: sqlite3.Connection, table_name: str, schema: str = "") -> set[str]:
    prefix = f"{schema}." if schema else ""
    return {r["name"] for r in conn.execute(f"PRAGMA {prefix}table_info({table_name})").fetchall()}


def ensure_pool_physical_table(
    conn: sqlite3.Connection,
    pool_id: str,
    fields: Optional[list[dict[str, Any]]] = None,
    *,
    schema: str = "",
) -> str:
    """Create or align the physical table `dp_<pool_id>`, partial indexes, and O(1) stats triggers."""
    tbl = pool_table_name(pool_id)
    prefix = f"{schema}." if schema else ""
    q_tbl = f"{prefix}{tbl}"
    suf = _safe_suffix(pool_id)

    if not _table_exists(conn, tbl, schema):
        extra_cols = []
        for f in fields or []:
            if f.get("field_type") in ("lookup", "rollup"):
                continue
            cname = f.get("col_name") or field_col_name(f["id"])
            extra_cols.append(f"{cname} {sql_type_for_field(f.get('field_type', 'text'))}")
        extra_sql = (",\n            " + ",\n            ".join(extra_cols)) if extra_cols else ""
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {q_tbl} (
                rid INTEGER PRIMARY KEY,
                row_uid TEXT NOT NULL UNIQUE,
                status INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                consumed_at INTEGER,
                consumed_by TEXT,
                last_error TEXT NOT NULL DEFAULT '',
                raw_scalar TEXT,
                extra_json TEXT{extra_sql}
            )
            """
        )
        conn.execute(f"CREATE INDEX IF NOT EXISTS {prefix}idx_{suf}_status_rid ON {tbl}(status, rid)")
        conn.execute(f"CREATE INDEX IF NOT EXISTS {prefix}idx_{suf}_avail ON {tbl}(status, rid) WHERE status = 0")
        conn.execute(f"CREATE INDEX IF NOT EXISTS {prefix}idx_{suf}_created ON {tbl}(created_at)")
        conn.execute(
            f"INSERT OR IGNORE INTO {prefix}pool_stats (pool_id) VALUES (?)",
            (pool_id,),
        )
        _install_stats_triggers(conn, pool_id, tbl, schema=schema)
        conn.execute(
            f"UPDATE {prefix}data_pools SET storage_table = ? WHERE id = ? AND (storage_table IS NULL OR storage_table = '')",
            (tbl, pool_id),
        )
    else:
        existing = _table_columns(conn, tbl, schema)
        for f in fields or []:
            if f.get("field_type") in ("lookup", "rollup"):
                continue
            cname = f.get("col_name") or field_col_name(f["id"])
            if cname not in existing:
                conn.execute(f"ALTER TABLE {q_tbl} ADD COLUMN {cname} {sql_type_for_field(f.get('field_type', 'text'))}")
                existing.add(cname)
        conn.execute(f"INSERT OR IGNORE INTO {prefix}pool_stats (pool_id) VALUES (?)", (pool_id,))
    return tbl


def _install_stats_triggers(
    conn: sqlite3.Connection, pool_id: str, tbl: str, *, schema: str = ""
) -> None:
    prefix = f"{schema}." if schema else ""
    suf = _safe_suffix(pool_id)
    pid_lit = pool_id.replace("'", "''")
    conn.execute(
        f"""
        CREATE TRIGGER IF NOT EXISTS {prefix}trg_{suf}_ai AFTER INSERT ON {tbl}
        BEGIN
            UPDATE pool_stats SET
                total_count = total_count + 1,
                available_count = available_count + (NEW.status = 0),
                claimed_count = claimed_count + (NEW.status = 1),
                review_count = review_count + (NEW.status = 2),
                consumed_count = consumed_count + (NEW.status = 3)
            WHERE pool_id = '{pid_lit}';
        END;
        """
    )
    conn.execute(
        f"""
        CREATE TRIGGER IF NOT EXISTS {prefix}trg_{suf}_au AFTER UPDATE OF status ON {tbl}
        WHEN OLD.status != NEW.status
        BEGIN
            UPDATE pool_stats SET
                available_count = available_count - (OLD.status = 0) + (NEW.status = 0),
                claimed_count = claimed_count - (OLD.status = 1) + (NEW.status = 1),
                review_count = review_count - (OLD.status = 2) + (NEW.status = 2),
                consumed_count = consumed_count - (OLD.status = 3) + (NEW.status = 3)
            WHERE pool_id = '{pid_lit}';
        END;
        """
    )
    conn.execute(
        f"""
        CREATE TRIGGER IF NOT EXISTS {prefix}trg_{suf}_ad AFTER DELETE ON {tbl}
        BEGIN
            UPDATE pool_stats SET
                total_count = total_count - 1,
                available_count = available_count - (OLD.status = 0),
                claimed_count = claimed_count - (OLD.status = 1),
                review_count = review_count - (OLD.status = 2),
                consumed_count = consumed_count - (OLD.status = 3)
            WHERE pool_id = '{pid_lit}';
        END;
        """
    )


def rebuild_pool_stats(conn: sqlite3.Connection, pool_id: str, *, schema: str = "") -> dict[str, int]:
    """Recompute exact `pool_stats` row for `pool_id` from its physical table."""
    tbl = pool_table_name(pool_id)
    prefix = f"{schema}." if schema else ""
    if not _table_exists(conn, tbl, schema):
        counts = {"total_count": 0, "available_count": 0, "claimed_count": 0, "review_count": 0, "consumed_count": 0}
    else:
        row = conn.execute(
            f"""
            SELECT
                COUNT(*) AS total_count,
                COUNT(CASE WHEN status = 0 THEN 1 END) AS available_count,
                COUNT(CASE WHEN status = 1 THEN 1 END) AS claimed_count,
                COUNT(CASE WHEN status = 2 THEN 1 END) AS review_count,
                COUNT(CASE WHEN status = 3 THEN 1 END) AS consumed_count
            FROM {prefix}{tbl}
            """
        ).fetchone()
        counts = dict(row)
    conn.execute(
        f"""
        INSERT INTO {prefix}pool_stats (pool_id, total_count, available_count, claimed_count, review_count, consumed_count)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(pool_id) DO UPDATE SET
            total_count = excluded.total_count,
            available_count = excluded.available_count,
            claimed_count = excluded.claimed_count,
            review_count = excluded.review_count,
            consumed_count = excluded.consumed_count
        """,
        (
            pool_id,
            counts["total_count"],
            counts["available_count"],
            counts["claimed_count"],
            counts["review_count"],
            counts["consumed_count"],
        ),
    )
    return counts


def ensure_field_column(
    conn: sqlite3.Connection,
    pool_id: str,
    field: dict[str, Any],
    *,
    schema: str = "",
) -> Optional[str]:
    """Ensure physical column `c_<field_id>` exists on `dp_<pool_id>`."""
    if field.get("field_type") in ("lookup", "rollup"):
        return None
    tbl = ensure_pool_physical_table(conn, pool_id, schema=schema)
    cname = field.get("col_name") or field_col_name(field["id"])
    existing = _table_columns(conn, tbl, schema)
    prefix = f"{schema}." if schema else ""
    if cname not in existing:
        conn.execute(f"ALTER TABLE {prefix}{tbl} ADD COLUMN {cname} {sql_type_for_field(field.get('field_type', 'text'))}")
    return cname


def ensure_field_index(
    conn: sqlite3.Connection,
    pool_id: str,
    field: dict[str, Any],
    *,
    unique: bool = False,
    schema: str = "",
) -> Optional[str]:
    """Create (or upgrade) a B-Tree or UNIQUE index on a physical column."""
    if field.get("field_type") in ("lookup", "rollup"):
        return None
    cname = ensure_field_column(conn, pool_id, field, schema=schema)
    if not cname:
        return None
    tbl = pool_table_name(pool_id)
    idx = field_index_name(pool_id, field["id"])
    prefix = f"{schema}." if schema else ""
    conn.execute(f"DROP INDEX IF EXISTS {prefix}{idx}")
    uniq_sql = "UNIQUE " if unique else ""
    collate = " COLLATE NOCASE" if sql_type_for_field(field.get("field_type", "text")) == "TEXT" else ""
    try:
        conn.execute(
            f"CREATE {uniq_sql}INDEX IF NOT EXISTS {prefix}{idx} ON {tbl}({cname}{collate}) WHERE {cname} IS NOT NULL AND {cname} != ''"
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError("该列已存在重复值，无法开启唯一约束") from exc
    return idx


def drop_field_index(conn: sqlite3.Connection, pool_id: str, field_id: str, *, schema: str = "") -> None:
    prefix = f"{schema}." if schema else ""
    conn.execute(f"DROP INDEX IF EXISTS {prefix}{field_index_name(pool_id, field_id)}")


def drop_pool_physical_table(conn: sqlite3.Connection, pool_id: str, *, schema: str = "") -> None:
    """Drop physical table, FTS5 table, and reclaim disk pages incrementally."""
    tbl = pool_table_name(pool_id)
    fts = fts_table_name(pool_id)
    prefix = f"{schema}." if schema else ""
    suf = _safe_suffix(pool_id)
    for trg in (f"trg_{suf}_ai", f"trg_{suf}_au", f"trg_{suf}_ad", f"trg_{suf}_fts_ai", f"trg_{suf}_fts_au", f"trg_{suf}_fts_ad"):
        conn.execute(f"DROP TRIGGER IF EXISTS {prefix}{trg}")
    conn.execute(f"DROP TABLE IF EXISTS {prefix}{fts}")
    conn.execute(f"DROP TABLE IF EXISTS {prefix}{tbl}")


def ensure_fts_index(
    conn: sqlite3.Connection,
    pool_id: str,
    fields: list[dict[str, Any]],
    *,
    rebuild: bool = True,
    schema: str = "",
) -> str:
    """Create or rebuild an FTS5 trigram full-text index for fast substring search."""
    tbl = pool_table_name(pool_id)
    fts = fts_table_name(pool_id)
    prefix = f"{schema}." if schema else ""
    suf = _safe_suffix(pool_id)

    text_cols = [
        f.get("col_name") or field_col_name(f["id"])
        for f in fields
        if f.get("field_type") not in ("lookup", "rollup", "secret_ref")
    ]
    expr_parts = ["coalesce(raw_scalar, '')", "coalesce(consumed_by, '')"] + [f"coalesce({c}, '')" for c in text_cols]
    concat_new = " || ' ' || ".join(p.replace("coalesce(", "coalesce(NEW.") for p in expr_parts)
    concat_row = " || ' ' || ".join(expr_parts)

    for trg in (f"trg_{suf}_fts_ai", f"trg_{suf}_fts_au", f"trg_{suf}_fts_ad"):
        conn.execute(f"DROP TRIGGER IF EXISTS {prefix}{trg}")
    conn.execute(f"DROP TABLE IF EXISTS {prefix}{fts}")

    try:
        conn.execute(f"CREATE VIRTUAL TABLE {prefix}{fts} USING fts5(body, tokenize='trigram')")
    except sqlite3.DatabaseError:
        conn.execute(f"CREATE VIRTUAL TABLE {prefix}{fts} USING fts5(body)")

    if rebuild and _table_exists(conn, tbl, schema):
        conn.execute(f"INSERT INTO {prefix}{fts}(rowid, body) SELECT rid, {concat_row} FROM {prefix}{tbl}")

    conn.execute(
        f"""
        CREATE TRIGGER {prefix}trg_{suf}_fts_ai AFTER INSERT ON {tbl}
        BEGIN
            INSERT INTO {fts}(rowid, body) VALUES (NEW.rid, {concat_new});
        END;
        """
    )
    conn.execute(
        f"""
        CREATE TRIGGER {prefix}trg_{suf}_fts_au AFTER UPDATE ON {tbl}
        BEGIN
            DELETE FROM {fts} WHERE rowid = OLD.rid;
            INSERT INTO {fts}(rowid, body) VALUES (NEW.rid, {concat_new});
        END;
        """
    )
    conn.execute(
        f"""
        CREATE TRIGGER {prefix}trg_{suf}_fts_ad AFTER DELETE ON {tbl}
        BEGIN
            DELETE FROM {fts} WHERE rowid = OLD.rid;
        END;
        """
    )
    conn.execute(f"UPDATE {prefix}data_pools SET fts_enabled = 1 WHERE id = ?", (pool_id,))
    return fts


def encode_cell_value(field_type: str, value: Any, blob_store: Optional[BlobStore] = None) -> Any:
    """Encode a Python cell value into its compact native SQLite column representation."""
    if value is None:
        return None
    if field_type == "number":
        if value == "":
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None
    if field_type == "boolean":
        if isinstance(value, bool):
            return 1 if value else 0
        if isinstance(value, (int, float)):
            return 1 if value else 0
        s = str(value).strip().lower()
        if s in ("", "none", "null"):
            return None
        return 1 if s in ("1", "true", "yes", "on", "是") else 0
    if field_type in ("multi_select", "link"):
        if isinstance(value, (list, dict)):
            encoded = json.dumps(value, ensure_ascii=False)
        else:
            encoded = str(value)
        return blob_store.encode_text(encoded) if blob_store else encoded
    if isinstance(value, (dict, list)):
        encoded = json.dumps(value, ensure_ascii=False)
        return blob_store.encode_text(encoded) if blob_store else encoded
    text = str(value)
    return blob_store.encode_text(text) if blob_store else text


def decode_cell_value(field_type: str, stored: Any, blob_store: Optional[BlobStore] = None) -> Any:
    """Decode a physical SQLite column value back into its Python API representation."""
    if stored is None:
        return None
    if blob_store and isinstance(stored, str) and blob_store.is_pointer(stored):
        stored = blob_store.decode_text(stored)
    if field_type == "boolean":
        return bool(stored)
    if field_type == "number":
        if isinstance(stored, float) and stored.is_integer():
            return int(stored)
        return stored
    if field_type == "json":
        if isinstance(stored, str):
            try:
                return json.loads(stored)
            except Exception:
                return stored
        return stored
    if field_type in ("multi_select", "link"):
        if isinstance(stored, str):
            try:
                parsed = json.loads(stored)
                if isinstance(parsed, list):
                    return parsed
            except Exception:
                pass
            return [stored] if stored else []
        return stored if isinstance(stored, list) else []
    return stored


def encode_row_values(
    item: Any,
    fields: list[dict[str, Any]],
    blob_store: Optional[BlobStore] = None,
) -> tuple[dict[str, Any], Optional[str], Optional[str]]:
    """Split a Python row payload into `(col_values, raw_scalar, extra_json)`."""
    if not isinstance(item, dict):
        if isinstance(item, str):
            scalar = blob_store.encode_text(item) if blob_store else item
        else:
            scalar = _JSON_SCALAR_PREFIX + json.dumps(item, ensure_ascii=False, allow_nan=False)
            if blob_store:
                scalar = blob_store.encode_text(scalar)
        return {}, scalar, None

    by_key = {f["field_key"]: f for f in fields if f.get("field_type") not in ("lookup", "rollup")}
    by_name = {f["name"]: f for f in fields if f.get("field_type") not in ("lookup", "rollup")}
    col_vals: dict[str, Any] = {}
    extras: dict[str, Any] = {}
    for k, v in item.items():
        f = by_key.get(k) or by_name.get(k)
        if f is not None:
            cname = f.get("col_name") or field_col_name(f["id"])
            col_vals[cname] = encode_cell_value(f["field_type"], v, blob_store)
        else:
            extras[str(k)] = v
    extra_json = json.dumps(extras, ensure_ascii=False, allow_nan=False) if extras else None
    if extra_json and blob_store:
        extra_json = blob_store.encode_text(extra_json)
    return col_vals, None, extra_json


def decode_physical_row(
    row: sqlite3.Row,
    pool_id: str,
    fields: list[dict[str, Any]],
    blob_store: Optional[BlobStore] = None,
) -> dict[str, Any]:
    """Reconstruct the API-compatible item dictionary from a physical `dp_<pool_id>` row."""
    row_keys = set(row.keys())
    raw_scalar = row["raw_scalar"] if "raw_scalar" in row_keys else None
    extra_raw = row["extra_json"] if "extra_json" in row_keys else None

    if raw_scalar is not None:
        decoded_scalar = blob_store.decode_text(raw_scalar) if blob_store else raw_scalar
        if isinstance(decoded_scalar, str) and decoded_scalar.startswith(_JSON_SCALAR_PREFIX):
            raw_text = decoded_scalar[len(_JSON_SCALAR_PREFIX):]
            try:
                val: Any = json.loads(raw_text)
            except Exception:
                val = raw_text
        else:
            val = decoded_scalar
            raw_text = decoded_scalar if isinstance(decoded_scalar, str) else json.dumps(val, ensure_ascii=False)
    else:
        val_dict: dict[str, Any] = {}
        if extra_raw:
            decoded_extra = blob_store.decode_text(extra_raw) if blob_store else extra_raw
            try:
                parsed_extra = json.loads(decoded_extra)
                if isinstance(parsed_extra, dict):
                    val_dict.update(parsed_extra)
            except Exception:
                pass
        for f in fields:
            if f.get("field_type") in ("lookup", "rollup"):
                continue
            cname = f.get("col_name") or field_col_name(f["id"])
            if cname in row_keys:
                cell = row[cname]
                if cell is not None:
                    val_dict[f["field_key"]] = decode_cell_value(f["field_type"], cell, blob_store)
        val = val_dict
        raw_text = json.dumps(val_dict, ensure_ascii=False)

    status_raw = row["status"]
    status_str = INT_TO_STATUS.get(status_raw, str(status_raw)) if isinstance(status_raw, int) else str(status_raw)
    return {
        "id": row["row_uid"],
        "pool_id": pool_id,
        "seq": row["rid"],
        "value": val,
        "raw_text": raw_text,
        "status": status_str,
        "consumed_at": ms_to_iso(row["consumed_at"]) if row["consumed_at"] is not None else None,
        "consumed_by_run_id": row["consumed_by"],
        "created_at": ms_to_iso(row["created_at"]),
        "updated_at": ms_to_iso(row["updated_at"]) if row["updated_at"] is not None else "",
        "last_error": row["last_error"] or "",
    }
