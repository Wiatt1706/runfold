"""High-performance local database storage kernel for Runfold data pools.

Architecture:
- Dedicated `pools.db` SQLite database (data plane) isolated from `autoforge.db` (control plane).
- Table-per-Pool physical tables (`dp_<pool_id>`) with `INTEGER PRIMARY KEY` (`rid`),
  1-byte integer status, 8-byte integer millisecond timestamps, and typed physical columns (`c_<field_id>`).
- Partial index on `status = 0` for O(log N) constant-time queue pickup regardless of consumed history.
- Trigger-maintained O(1) `pool_stats` counters, optional per-column B-Tree/UNIQUE indexes,
  FTS5 trigram full-text search, Keyset cursor pagination, and content-addressed compressed BlobStore.
"""
from app.storage.pool_engine.blobs import BLOB_PREFIX, BlobStore
from app.storage.pool_engine.migrator import migrate_legacy_pools
from app.storage.pool_engine.query_compiler import (
    CompiledQuery,
    compile_find_query,
    compile_pool_query,
)
from app.storage.pool_engine.schema import (
    INT_TO_STATUS,
    STATUS_AVAILABLE,
    STATUS_CLAIMED,
    STATUS_CONSUMED,
    STATUS_REVIEW,
    STATUS_TO_INT,
    apply_pool_pragmas,
    decode_physical_row,
    drop_field_index,
    drop_pool_physical_table,
    encode_cell_value,
    encode_row_values,
    ensure_field_column,
    ensure_field_index,
    ensure_fts_index,
    ensure_pool_physical_table,
    field_col_name,
    field_index_name,
    fts_table_name,
    init_pools_db_schema,
    iso_to_ms,
    ms_to_iso,
    pool_table_name,
    rebuild_pool_stats,
    sql_type_for_field,
)

__all__ = [
    "BLOB_PREFIX",
    "BlobStore",
    "CompiledQuery",
    "INT_TO_STATUS",
    "STATUS_AVAILABLE",
    "STATUS_CLAIMED",
    "STATUS_CONSUMED",
    "STATUS_REVIEW",
    "STATUS_TO_INT",
    "apply_pool_pragmas",
    "compile_find_query",
    "compile_pool_query",
    "decode_physical_row",
    "drop_field_index",
    "drop_pool_physical_table",
    "encode_cell_value",
    "encode_row_values",
    "ensure_field_column",
    "ensure_field_index",
    "ensure_fts_index",
    "ensure_pool_physical_table",
    "field_col_name",
    "field_index_name",
    "fts_table_name",
    "init_pools_db_schema",
    "iso_to_ms",
    "migrate_legacy_pools",
    "ms_to_iso",
    "pool_table_name",
    "rebuild_pool_stats",
    "sql_type_for_field",
]
