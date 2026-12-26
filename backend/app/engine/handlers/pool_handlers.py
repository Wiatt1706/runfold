"""Multidimensional table / data pool step handlers (`pool_pop`, `pool_push`, `pool_update`, `pool_find`)."""
from __future__ import annotations

import json
from typing import Any, Callable

from app.core.run_context import SkipRemainingError, _maybe_parse_json_container
from app.engine.step_registry import step_registry


def _pool_ref_and_label(p: dict[str, Any]) -> tuple[str, str]:
    pool_id = str(p.get("pool_id") or "").strip()
    pool_name = str(p.get("pool_name") or "").strip()
    return (pool_id or pool_name), (pool_name or pool_id)


@step_registry.register("pool_pop")
def handle_pool_pop(
    executor: Any,
    step: Any,
    p: dict[str, Any],
    raw_params: dict[str, Any],
    ctx: Any,
    settings: Any,
    handle: Any,
    log_fn: Callable[..., None],
    **_: Any,
) -> Any:
    pool_ref, pool_name = _pool_ref_and_label(p)
    view_id = str(p.get("view_id", "")).strip()
    row_id = str(p.get("row_id", "") or "").strip()
    item = ctx.pool.read_item(pool_ref, fresh=p.get("fresh") is True, view_id=view_id, row_id=row_id)
    save_var = str(p.get("save_to") or "pool_item")
    if item is None:
        ctx.vars[save_var] = None
        ctx.vars[f"{save_var}_id"] = ""
        ctx.vars[f"{save_var}_empty"] = True
        on_empty = str(p.get("on_empty", "skip_remaining"))
        if on_empty == "skip_remaining":
            raise SkipRemainingError(f"数据池「{pool_name}」已全部消费完毕")
        if on_empty == "fail":
            raise RuntimeError(f"数据池「{pool_name}」为空，无法获取下一条配置")
        return {"empty": True, "pool": pool_name}
    val = _maybe_parse_json_container(item["value"])
    ctx.vars[save_var] = val
    ctx.vars[f"{save_var}_id"] = item["id"]
    ctx.vars[f"{save_var}_empty"] = False
    ctx.vars[f"{save_var}_remaining"] = item["remaining"]
    display_name = item.get("pool_name") or pool_name
    if item.get("reused"):
        log_fn(f"复用数据池「{display_name}」本轮数据", "info", step.id, step.name)
        return item
    log_fn(f"📦 从数据池「{display_name}」取出条目 (剩余 {item['remaining']} 条): {str(item['raw_text'])[:60]}", "info", step.id, step.name)
    return item


@step_registry.register("pool_push")
def handle_pool_push(
    executor: Any,
    step: Any,
    p: dict[str, Any],
    raw_params: dict[str, Any],
    ctx: Any,
    settings: Any,
    handle: Any,
    log_fn: Callable[..., None],
    db_ref: Any = None,
    **_: Any,
) -> Any:
    pool_ref, pool_name = _pool_ref_and_label(p)
    cells = p.get("cells")
    if isinstance(cells, dict) and len(cells) > 0:
        created = db_ref.create_pool_row(pool_ref, cells)
        save_var = str(p.get("save_to") or "").strip()
        if save_var:
            ctx.vars[save_var] = db_ref._wrap_runtime_value(created.get("pool_id") or pool_ref, created["id"], created["value"])
            ctx.vars[f"{save_var}_id"] = created["id"]
        log_fn(f"➕ 已新增一行到「{pool_name}」(#{created['seq']})", "info", step.id, step.name)
        return {"added": 1, "pool": pool_name, "row_id": created["id"]}
    val = p.get("value", "")
    if isinstance(val, str):
        try:
            val = json.loads(val)
        except Exception:
            pass
    res = db_ref.push_pool_items(pool_ref, val if isinstance(val, list) else [val])
    save_var = str(p.get("save_to") or "").strip()
    if save_var and res.get("item_ids"):
        ctx.vars[f"{save_var}_id"] = res["item_ids"][0]
    return {"added": res["added"], "pool": pool_name}


@step_registry.register("pool_update")
def handle_pool_update(
    executor: Any,
    step: Any,
    p: dict[str, Any],
    raw_params: dict[str, Any],
    ctx: Any,
    settings: Any,
    handle: Any,
    log_fn: Callable[..., None],
    db_ref: Any = None,
    **_: Any,
) -> Any:
    pool_ref, pool_name = _pool_ref_and_label(p)
    row_id = str(p.get("row_id", "") or "").strip()
    if not row_id:
        row_id = ctx.pool.current_row_id(pool_ref)
    if not row_id:
        raise ValueError("无法确定要更新的数据行（请指定行 ID 或将步骤放在数据表循环内部）")
    cells = p.get("cells")
    if isinstance(cells, str):
        try:
            cells = json.loads(cells)
        except Exception:
            cells = None
    status_val = str(p.get("status") or "").strip() or None
    err_val = p.get("last_error")
    updated = ctx.pool.update(
        pool_ref,
        row_id=row_id,
        cells=cells if isinstance(cells, dict) else None,
        status=status_val,
        last_error=str(err_val) if err_val is not None else None,
    )
    if not updated:
        raise RuntimeError(f"未找到目标记录行: {row_id}")
    log_fn(f"📝 已更新数据表「{pool_name or pool_ref}」第 #{updated['seq']} 行", "info", step.id, step.name)
    return {"updated": True, "pool": pool_name or pool_ref, "row_id": row_id}


@step_registry.register("pool_find")
def handle_pool_find(
    executor: Any,
    step: Any,
    p: dict[str, Any],
    raw_params: dict[str, Any],
    ctx: Any,
    settings: Any,
    handle: Any,
    log_fn: Callable[..., None],
    db_ref: Any = None,
    **_: Any,
) -> Any:
    pool_ref, pool_name = _pool_ref_and_label(p)
    field_key = str(p.get("field_key", "")).strip()
    op = str(p.get("op", "eq") or "eq")
    target_val = p.get("value", "")
    status_filter = str(p.get("status", "") or "").strip()
    save_var = str(p.get("save_to") or "found_row").strip() or "found_row"
    matches = db_ref.find_pool_rows(
        pool_ref,
        field_ident=field_key,
        op=op,
        value=target_val,
        status=status_filter,
        limit=1,
    )
    if matches:
        hit = matches[0]
        ctx.vars[save_var] = hit.get("runtime_value", hit.get("value"))
        ctx.vars[f"{save_var}_id"] = hit["id"]
        ctx.vars[f"{save_var}_found"] = True
        log_fn(f"🔍 在「{pool_name}」命中记录 #{hit['seq']}", "info", step.id, step.name)
        return {"found": True, "row_id": hit["id"], "pool": pool_name}
    if p.get("create_if_missing"):
        default_cells = p.get("default_cells")
        if not isinstance(default_cells, dict):
            default_cells = {}
        if field_key and field_key not in default_cells:
            default_cells = {field_key: target_val, **default_cells}
        created = db_ref.create_pool_row(pool_ref, default_cells)
        ctx.vars[save_var] = db_ref._wrap_runtime_value(created.get("pool_id") or pool_ref, created["id"], created["value"])
        ctx.vars[f"{save_var}_id"] = created["id"]
        ctx.vars[f"{save_var}_found"] = False
        log_fn(f"🔍 未命中，已在「{pool_name}」自动新建记录 #{created['seq']}", "info", step.id, step.name)
        return {"found": False, "created": True, "row_id": created["id"], "pool": pool_name}
    ctx.vars[save_var] = None
    ctx.vars[f"{save_var}_id"] = ""
    ctx.vars[f"{save_var}_found"] = False
    if p.get("on_missing") == "fail":
        raise RuntimeError(f"数据表「{pool_name}」中未找到 {field_key} {op} {target_val!r} 的记录")
    return {"found": False, "pool": pool_name}
