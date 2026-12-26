"""SQL pushdown query compiler for Table-per-Pool physical tables.

Compiles view filters, column sorts, date ranges, keyword/FTS5 search,
Keyset cursor pagination, and `pool_find` lookups directly into parameterized SQLite SQL.
Only falls back to Python post-processing for cross-table computed columns (`link`/`lookup`/`rollup`/`secret_ref`).
"""
from __future__ import annotations

from dataclasses import dataclass, field as dc_field
from typing import Any, Optional

from app.storage.pool_engine.schema import (
    STATUS_TO_INT,
    field_col_name,
    fts_table_name,
    iso_to_ms,
    pool_table_name,
)

_COMPUTED_TYPES = {"link", "lookup", "rollup", "secret_ref"}
_SYSTEM_TIME_COLS = {
    "created_at": "created_at",
    "updated_at": "coalesce(nullif(updated_at, 0), created_at)",
    "consumed_at": "consumed_at",
}


@dataclass
class CompiledQuery:
    where_sql: str = " WHERE 1=1"
    where_args: list[Any] = dc_field(default_factory=list)
    order_sql: str = " ORDER BY status ASC, rid ASC"
    order_args: list[Any] = dc_field(default_factory=list)
    python_filters: list[dict[str, Any]] = dc_field(default_factory=list)
    python_sorts: list[dict[str, Any]] = dc_field(default_factory=list)
    needs_python_post: bool = False


def _find_field(fields: list[dict[str, Any]], ident: str) -> Optional[dict[str, Any]]:
    for f in fields:
        if f["id"] == ident or f["field_key"] == ident or f["name"] == ident:
            return f
    return None


def _compile_single_filter(
    rule: dict[str, Any],
    fields: list[dict[str, Any]],
) -> Optional[tuple[str, list[Any]]]:
    """Compile one filter rule into `(sql_expr, args)` or return None if Python fallback is needed."""
    ident = str(rule.get("field") or "").strip()
    op = str(rule.get("op") or "eq")
    target = rule.get("value")

    if ident == "status":
        st_int = STATUS_TO_INT.get(str(target or "").strip())
        if op == "eq" and st_int is not None:
            return "status = ?", [st_int]
        if op == "neq" and st_int is not None:
            return "status != ?", [st_int]
        return None

    f = _find_field(fields, ident)
    if not f or f["field_type"] in _COMPUTED_TYPES:
        return None
    col = f.get("col_name") or field_col_name(f["id"])
    ftype = f["field_type"]

    if op == "is_empty":
        if ftype == "number":
            return f"{col} IS NULL", []
        if ftype == "boolean":
            return f"{col} IS NULL", []
        return f"({col} IS NULL OR {col} = '' OR {col} = '[]')", []

    if op == "not_empty":
        if ftype == "number":
            return f"{col} IS NOT NULL", []
        if ftype == "boolean":
            return f"{col} IS NOT NULL", []
        return f"({col} IS NOT NULL AND {col} != '' AND {col} != '[]')", []

    if ftype == "number":
        try:
            num = float(target)
        except (TypeError, ValueError):
            return None
        op_map = {"eq": "=", "neq": "!=", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}
        sql_op = op_map.get(op)
        if sql_op:
            if op == "neq":
                return f"({col} IS NULL OR {col} != ?)", [num]
            if f.get("is_indexed") or f.get("is_unique"):
                return f"{col} IS NOT NULL AND {col} != '' AND {col} {sql_op} ?", [num]
            return f"{col} {sql_op} ?", [num]
        return None

    if ftype == "boolean":
        s = str(target).strip().lower()
        bval = 1 if s in ("1", "true", "yes", "on", "是") else 0
        if op == "eq":
            return f"{col} = ?", [bval]
        if op == "neq":
            return f"({col} IS NULL OR {col} != ?)", [bval]
        return None

    if ftype == "multi_select":
        # JSON array stored as text; let Python handle exact list membership cleanly unless simple contains
        if op == "contains":
            return f"instr(lower(coalesce({col}, '')), lower(?)) > 0", [str(target or "")]
        return None

    t_str = "" if target is None else str(target)
    has_index = bool(f.get("is_indexed") or f.get("is_unique"))
    if op == "eq":
        if has_index and t_str != "":
            return f"{col} IS NOT NULL AND {col} != '' AND {col} = ? COLLATE NOCASE", [t_str]
        if has_index:
            return f"{col} = ? COLLATE NOCASE", [t_str]
        return f"casefold(coalesce({col}, '')) = ?", [t_str.casefold()]
    if op == "neq":
        if has_index:
            return f"(coalesce({col}, '') != ? COLLATE NOCASE)", [t_str]
        return f"casefold(coalesce({col}, '')) != ?", [t_str.casefold()]
    if op == "contains":
        return f"instr(casefold(coalesce({col}, '')), ?) > 0", [t_str.casefold()]
    if op == "not_contains":
        return f"instr(casefold(coalesce({col}, '')), ?) = 0", [t_str.casefold()]
    if op in ("gt", "gte", "lt", "lte"):
        sql_op = {"gt": ">", "gte": ">=", "lt": "<", "lte": "<="}[op]
        return f"{col} {sql_op} ?", [t_str]
    return None


def _date_bound_ms(bound: str, *, end_of_minute: bool) -> Optional[int]:
    """Convert `YYYY-MM-DD HH:MM` (or full ISO) into inclusive millisecond boundary."""
    text = bound.strip().replace("T", " ")
    if not text:
        return None
    if len(text) == 10:
        text += " 23:59:59" if end_of_minute else " 00:00:00"
    elif len(text) == 16:
        text += ":59" if end_of_minute else ":00"
    ms = iso_to_ms(text)
    if ms is not None and end_of_minute:
        ms += 999
    return ms


def compile_pool_query(
    pool_id: str,
    fields: list[dict[str, Any]],
    *,
    status: str = "",
    query: str = "",
    item_ids: Optional[list[str]] = None,
    date_field: str = "created_at",
    date_from: str = "",
    date_to: str = "",
    sort_field: str = "",
    direction: str = "asc",
    view_filters: Optional[list[dict[str, Any]]] = None,
    view_sorts: Optional[list[dict[str, Any]]] = None,
    fts_enabled: bool = False,
    has_claims: bool = False,
    cursor_rid: Optional[int] = None,
    schema: str = "",
) -> CompiledQuery:
    """Compile table listing / view / search / cursor query into SQL pushdown."""
    clauses: list[str] = []
    args: list[Any] = []
    py_filters: list[dict[str, Any]] = []
    py_sorts: list[dict[str, Any]] = []
    prefix = f"{schema}." if schema else ""
    tbl = pool_table_name(pool_id)

    if item_ids is not None:
        if not item_ids:
            clauses.append("0=1")
        else:
            marks = ",".join("?" for _ in item_ids)
            clauses.append(f"row_uid IN ({marks})")
            args.extend(item_ids)

    if status:
        st_int = STATUS_TO_INT.get(status)
        if st_int is not None:
            clauses.append("status = ?")
            args.append(st_int)

    if date_from or date_to:
        tcol = _SYSTEM_TIME_COLS.get(date_field, "created_at")
        if date_from:
            ms_from = _date_bound_ms(date_from, end_of_minute=False)
            if ms_from is not None:
                clauses.append(f"{tcol} IS NOT NULL AND {tcol} >= ?")
                args.append(ms_from)
        if date_to:
            ms_to = _date_bound_ms(date_to, end_of_minute=True)
            if ms_to is not None:
                clauses.append(f"{tcol} IS NOT NULL AND {tcol} <= ?")
                args.append(ms_to)

    q_clean = query.strip()
    if q_clean:
        needle = q_clean.casefold()
        if fts_enabled and len(q_clean) >= 3:
            fts = fts_table_name(pool_id)
            fts_quoted = '"' + q_clean.replace('"', '""') + '"'
            sub = f"rid IN (SELECT rowid FROM {prefix}{fts} WHERE {fts} MATCH ?)"
            sub_args: list[Any] = [fts_quoted]
            if has_claims:
                sub = (
                    f"({sub} OR (status IN (1, 2) AND EXISTS ("
                    f"SELECT 1 FROM {prefix}data_pool_claims c WHERE c.item_id = {tbl}.row_uid AND instr(casefold(c.run_id), ?) > 0"
                    f")))"
                )
                sub_args.append(needle)
            clauses.append(sub)
            args.extend(sub_args)
        else:
            # Search directly across physical columns + raw_scalar + extra_json + consumed_by
            searchable = ["coalesce(raw_scalar, '')", "coalesce(extra_json, '')", "coalesce(consumed_by, '')"]
            for f in fields:
                if f.get("field_type") in ("lookup", "rollup"):
                    continue
                cname = f.get("col_name") or field_col_name(f["id"])
                fkey_lit = f["field_key"].replace("'", "''")
                searchable.append(f"CASE WHEN {cname} IS NOT NULL THEN '{fkey_lit} ' || {cname} ELSE '' END")
            haystack = " || ' ' || ".join(searchable)
            sub = f"(instr(casefold({haystack}), ?) > 0"
            sub_args = [needle]
            if has_claims:
                sub += (
                    f" OR (status IN (1, 2) AND EXISTS ("
                    f"SELECT 1 FROM {prefix}data_pool_claims c WHERE c.item_id = {tbl}.row_uid AND instr(casefold(c.run_id), ?) > 0"
                    f"))"
                )
                sub_args.append(needle)
            sub += ")"
            clauses.append(sub)
            args.extend(sub_args)

    for rule in view_filters or []:
        compiled = _compile_single_filter(rule, fields)
        if compiled is not None:
            clauses.append(compiled[0])
            args.extend(compiled[1])
        else:
            py_filters.append(rule)

    # Keyset cursor pagination (when browsing default order without computed sorts)
    if cursor_rid is not None and not sort_field and not view_sorts:
        clauses.append("rid > ?")
        args.append(int(cursor_rid))

    # Ordering compilation
    order_parts: list[str] = []
    order_args: list[Any] = []
    dir_sql = "DESC" if direction == "desc" else "ASC"

    if sort_field.startswith("system:") and (tcol := _SYSTEM_TIME_COLS.get(sort_field[7:])):
        order_parts.append(f"{tcol} {dir_sql} NULLS LAST")
        order_parts.append("rid ASC")
    elif sort_field:
        sf = _find_field(fields, sort_field)
        if sf and sf["field_type"] in _COMPUTED_TYPES:
            py_sorts = [{"field": sf["id"], "direction": direction}]
            order_parts.append("status ASC, rid ASC")
        elif sf:
            col = sf.get("col_name") or field_col_name(sf["id"])
            if sf["field_type"] == "number":
                order_parts.append(f"{col} {dir_sql} NULLS LAST")
            elif sf["field_type"] == "boolean":
                order_parts.append(f"{col} {dir_sql} NULLS LAST")
            else:
                order_parts.append(f"nullif({col}, '') COLLATE NOCASE {dir_sql} NULLS LAST")
            order_parts.append("rid ASC")
        else:
            order_parts.append("status ASC, rid ASC")
    elif view_sorts:
        # Try to compile ALL view_sorts to SQL; if any is computed, fall back to Python sort
        sql_sorts: list[str] = []
        can_push = True
        for rule in view_sorts:
            sf = _find_field(fields, str(rule.get("field") or ""))
            if not sf or sf["field_type"] in _COMPUTED_TYPES:
                can_push = False
                break
            col = sf.get("col_name") or field_col_name(sf["id"])
            rdir = "DESC" if rule.get("direction") == "desc" else "ASC"
            if sf["field_type"] in ("number", "boolean"):
                sql_sorts.append(f"{col} {rdir} NULLS LAST")
            else:
                sql_sorts.append(f"nullif({col}, '') COLLATE NOCASE {rdir} NULLS LAST")
        if can_push and sql_sorts:
            order_parts.extend(sql_sorts)
            order_parts.append("rid ASC")
        else:
            py_sorts = list(view_sorts)
            order_parts.append("status ASC, rid ASC")
    elif cursor_rid is not None:
        order_parts.append("rid ASC")
    else:
        order_parts.append("status ASC, rid ASC")

    where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    order_sql = " ORDER BY " + ", ".join(order_parts)
    return CompiledQuery(
        where_sql=where_sql,
        where_args=args,
        order_sql=order_sql,
        order_args=order_args,
        python_filters=py_filters,
        python_sorts=py_sorts,
        needs_python_post=bool(py_filters or py_sorts),
    )


def compile_find_query(
    fields: list[dict[str, Any]],
    *,
    field_ident: str = "",
    op: str = "eq",
    value: Any = "",
    status: str = "",
) -> CompiledQuery:
    """Compile `find_pool_rows` into indexed SQL pushdown whenever possible."""
    clauses: list[str] = []
    args: list[Any] = []
    py_filters: list[dict[str, Any]] = []

    if status in STATUS_TO_INT:
        clauses.append("status = ?")
        args.append(STATUS_TO_INT[status])

    ident = str(field_ident or "").strip()
    if ident:
        rule = {"field": ident, "op": op, "value": value}
        compiled = _compile_single_filter(rule, fields)
        if compiled is not None:
            clauses.append(compiled[0])
            args.extend(compiled[1])
        else:
            py_filters.append(rule)

    where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    return CompiledQuery(
        where_sql=where_sql,
        where_args=args,
        order_sql=" ORDER BY rid ASC",
        python_filters=py_filters,
        needs_python_post=bool(py_filters),
    )
