from __future__ import annotations
import csv
import io
import json
from datetime import date
from urllib.parse import quote
from typing import Any, Literal
from fastapi import APIRouter, Body, HTTPException, Query, Response

from pydantic import BaseModel, Field

from app.api.chat import chat_response
from app.core.ai_architect import generate_tables_with_ai
from app.core.ai_bridge import AIBridge, MissingModelConfig
from app.core.pool_export import pool_excel
from app.core.pool_bindings import pool_bindings
from app.core.runner import broadcaster
from app.database import db
from app.storage.pool_claims import ClaimConflict
from app.models import (
    DataFieldCreate,
    DataFieldUpdate,
    DataPoolCreate,
    DataPoolPushRequest,
    DataPoolUpdate,
    DataRowCreate,
    DataRowPatch,
    DataViewCreate,
    DataViewUpdate,
)

router = APIRouter(prefix="/api/pools", tags=["pools"])


def _parse_bulk_text(bulk_text: str, parse_json_lines: bool = True) -> list[Any]:
    items: list[Any] = []
    txt = bulk_text.strip()
    if not txt:
        return items
    # 1. Try decoding whole text as JSON array, single multi-line JSON object, or concatenated JSON objects!
    if parse_json_lines and (txt.startswith("{") or txt.startswith("[")):
        decoder = json.JSONDecoder()
        pos = 0
        decoded_objs: list[Any] = []
        ok_all = True
        while pos < len(txt):
            while pos < len(txt) and txt[pos] in " \t\r\n,":
                pos += 1
            if pos >= len(txt):
                break
            try:
                obj, end = decoder.raw_decode(txt, pos)
                if isinstance(obj, list) and len(decoded_objs) == 0 and end == len(txt.rstrip()):
                    return obj
                decoded_objs.append(obj)
                pos = end
            except Exception:
                ok_all = False
                break
        if ok_all and decoded_objs:
            return decoded_objs

    # 2. Fallback: line-by-line parsing (supports mixed plain text & single-line JSON)
    for line in txt.splitlines():
        ln = line.strip()
        if not ln:
            continue
        if parse_json_lines and (ln.startswith("{") or ln.startswith("[")):
            try:
                items.append(json.loads(ln))
                continue
            except Exception:
                pass
        items.append(ln)
    return items


@router.post("/preview")
def preview_import(text: str = Body(embed=True), csv_file: bool = Body(False, embed=True)):
    text = text.lstrip("\ufeff")
    if not csv_file:
        return _parse_bulk_text(text)
    try:
        rows = csv.reader(io.StringIO(text, newline=""), strict=True)
        fields = [h.strip() for h in next(rows, [])]
        if not fields or not all(fields) or len(set(fields)) != len(fields):
            raise HTTPException(422, "CSV 需要唯一且非空的列名 / Missing or duplicate CSV headers")
        items = []
        for row in rows:
            if not row:
                continue
            if len(row) != len(fields):
                raise HTTPException(422, f"CSV 列数不匹配 / Column mismatch at line {rows.line_num}")
            items.append(dict(zip(fields, row)))
        return items
    except csv.Error as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("")
def list_pools():
    return db.list_pools()


@router.get("/usage/workflows")
def workflow_bindings():
    return pool_bindings(db.list_workflows())


@router.get("/storage/stats")
def pool_storage_stats():
    return db.get_pool_storage_stats()


_CLOCK = r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$"


class PoolQuery(BaseModel):
    query: str = ""
    status: Literal["", "available", "consumed", "claimed", "review"] = ""
    view_id: str = ""
    sort_field: str = ""
    direction: Literal["asc", "desc"] = "asc"
    date_field: Literal["created_at", "updated_at", "consumed_at"] = "created_at"
    date_from: date | None = None
    date_to: date | None = None
    time_from: str | None = Field(default=None, pattern=_CLOCK)
    time_to: str | None = Field(default=None, pattern=_CLOCK)

    def read(
        self,
        pool_id: str,
        *,
        page: int | None = None,
        cursor_rid: int | None = None,
        item_ids: list[str] | None = None,
    ):
        if (self.time_from and not self.date_from) or (self.time_to and not self.date_to):
            raise HTTPException(422, "请填写对应日期 / A time requires a date")
        start = f"{self.date_from} {self.time_from or '00:00'}" if self.date_from else None
        end = f"{self.date_to} {self.time_to or '23:59'}" if self.date_to else None
        if start and end and start > end:
            raise HTTPException(422, "结束时间不能早于开始时间 / End time precedes start time")
        pool = db.get_pool(pool_id, page=page, cursor_rid=cursor_rid, item_ids=item_ids, query=self.query, status=self.status,
                           view_id=self.view_id, sort_field=self.sort_field, direction=self.direction,
                           date_field=self.date_field, date_from=start, date_to=end)
        if not pool:
            raise HTTPException(404, "数据池不存在 / Pool not found")
        return pool


class PoolPage(PoolQuery):
    page: int | None = None
    cursor_rid: int | None = None


@router.get("/{pool_id}")
def get_pool(pool_id: str, params: PoolPage = Query()):
    return params.read(pool_id, page=params.page, cursor_rid=params.cursor_rid)


@router.post("/{pool_id}/fts")
def toggle_pool_fts(pool_id: str, enabled: bool = Body(embed=True)):
    try:
        pool = db.toggle_pool_fts(pool_id, enabled)
    except KeyError as e:
        raise HTTPException(404, str(e))
    broadcaster.emit("pool_updated", {"pool_id": pool["id"], "name": pool["name"]})
    return pool


class PoolExport(PoolQuery):
    format: Literal["xlsx", "json"]
    item_ids: list[str] | None = Field(default=None, min_length=1, max_length=50)
    language: Literal["zh", "en"] = "zh"


@router.post("/{pool_id}/export")
def export_pool(pool_id: str, data: PoolExport):
    pool = data.read(pool_id, item_ids=data.item_ids)
    if data.view_id and not any(v["id"] == data.view_id for v in pool["views"]):
        raise HTTPException(409, "视图已变更，请刷新 / View changed. Refresh and try again.")
    items = pool["items"]
    if data.item_ids and len(items) != len(set(data.item_ids)):
        raise HTTPException(409, "所选记录已变更，请刷新 / Selection changed. Refresh and try again.")
    try:
        if data.format == "json":
            content = json.dumps([item["value"] for item in items], ensure_ascii=False, indent=2, allow_nan=False).encode()
            mime = "application/json"
        else:
            content = pool_excel(pool, english=data.language == "en")
            mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    filename = quote(pool["name"], safe="") + "." + data.format
    return Response(content, media_type=mime, headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
        "Cache-Control": "no-store",
    })


@router.post("")
def create_pool(data: DataPoolCreate):
    if not data.name.strip():
        raise HTTPException(status_code=400, detail="数据池名称不能为空")
    try:
        pool = db.create_pool(data)
        broadcaster.emit("pool_updated", {"pool_id": pool["id"], "name": pool["name"]})
        return pool
    except ClaimConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"创建失败（可能名称已存在）: {e}")


@router.put("/{pool_id}")
def update_pool(pool_id: str, data: DataPoolUpdate, summary: bool = False):
    try:
        pool = db.update_pool(pool_id, data, summary=summary)
    except ClaimConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    if not pool:
        raise HTTPException(status_code=404, detail="配置数据池不存在")
    broadcaster.emit(
        "pool_updated",
        {
            "pool_id": pool["id"],
            "name": pool["name"],
            "synced_workflows": pool.get("synced_workflows", 0),
        },
    )
    return pool


@router.delete("/{pool_id}")
def delete_pool(pool_id: str):
    try:
        deleted = db.delete_pool(pool_id)
    except ClaimConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="配置数据池不存在")
    broadcaster.emit("pool_updated", {"pool_id": pool_id})
    return {"ok": True}


@router.post("/{pool_id}/push")
def push_items(pool_id: str, req: DataPoolPushRequest, summary: bool = False):
    items = list(req.items or [])
    if req.bulk_text:
        items.extend(_parse_bulk_text(req.bulk_text, parse_json_lines=req.parse_json_lines))
    try:
        res = db.push_pool_items(pool_id, items, summary=summary)
        broadcaster.emit("pool_updated", {"pool_id": res["pool"]["id"], "name": res["pool"]["name"]})
        return res
    except ClaimConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/{pool_id}/pop")
def pop_item(pool_id: str):
    try:
        item = db.pop_pool_item(pool_id, run_id="manual_test")
        broadcaster.emit("pool_updated", {"pool_id": pool_id})
        return {"empty": item is None, "item": item}
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/{pool_id}/reset")
def reset_pool(pool_id: str, summary: bool = False):
    try:
        pool = db.reset_pool_items(pool_id, summary=summary)
    except ClaimConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    broadcaster.emit("pool_updated", {"pool_id": pool_id})
    return pool


@router.post("/{pool_id}/clear-consumed")
def clear_consumed(pool_id: str, summary: bool = False):
    pool = db.clear_consumed_items(pool_id, summary=summary)
    broadcaster.emit("pool_updated", {"pool_id": pool_id})
    return pool


@router.put("/{pool_id}/items/{item_id}")
def edit_item(pool_id: str, item_id: str, previous: str = Body(), value: Any = Body()):
    if value is None or (isinstance(value, str) and not value.strip()):
        raise HTTPException(422, "记录不能为空")
    try:
        changed = db.edit_pool_item(pool_id, item_id, previous, value)
    except ClaimConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, "数据格式无效") from exc
    if not changed:
        raise HTTPException(409, "记录已变更或已取用，请刷新后重试 / Record changed or consumed. Refresh and retry.")
    broadcaster.emit("pool_updated", {"pool_id": pool_id})
    return {"ok": True}


@router.post("/{pool_id}/delete-items")
def delete_items(pool_id: str, item_ids: list[str] = Body(embed=True, min_length=1, max_length=50)):
    try:
        db.delete_pool_items(pool_id, item_ids)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    broadcaster.emit("pool_updated", {"pool_id": pool_id})
    return {"deleted": len(item_ids)}


@router.delete("/items/{item_id}")
def delete_item(item_id: str):
    try:
        deleted = db.delete_pool_item(item_id)
    except ClaimConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="条目不存在")
    broadcaster.emit("pool_updated", {})
    return {"ok": True}


# ---- Multidimensional Table Fields, Views, Rows & Starter Templates ----
@router.post("/templates/{template_key}")
def create_template(template_key: str):
    try:
        res = db.create_table_template(template_key)
        broadcaster.emit("pool_updated", {"pool_id": res["primary_id"]})
        return res
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{pool_id}/fields")
def create_field(pool_id: str, data: DataFieldCreate):
    try:
        field = db.create_pool_field(pool_id, data)
        broadcaster.emit("pool_updated", {"pool_id": pool_id})
        return field
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/{pool_id}/fields/reorder")
def reorder_fields(pool_id: str, field_ids: list[str] = Body(embed=True)):
    try:
        fields = db.reorder_pool_fields(pool_id, field_ids)
        broadcaster.emit("pool_updated", {"pool_id": pool_id})
        return {"fields": fields}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.put("/{pool_id}/fields/{field_id}")
def update_field(pool_id: str, field_id: str, data: DataFieldUpdate):
    try:
        field = db.update_pool_field(pool_id, field_id, data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not field:
        raise HTTPException(status_code=404, detail="字段不存在")
    broadcaster.emit("pool_updated", {"pool_id": pool_id})
    return field


@router.delete("/{pool_id}/fields/{field_id}")
def delete_field(pool_id: str, field_id: str):
    if not db.delete_pool_field(pool_id, field_id):
        raise HTTPException(status_code=404, detail="字段不存在")
    broadcaster.emit("pool_updated", {"pool_id": pool_id})
    return {"ok": True}


@router.post("/{pool_id}/views")
def create_view(pool_id: str, data: DataViewCreate):
    try:
        view = db.create_pool_view(pool_id, data)
        broadcaster.emit("pool_updated", {"pool_id": pool_id})
        return view
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.put("/{pool_id}/views/{view_id}")
def update_view(pool_id: str, view_id: str, data: DataViewUpdate):
    view = db.update_pool_view(pool_id, view_id, data)
    if not view:
        raise HTTPException(status_code=404, detail="视图不存在")
    broadcaster.emit("pool_updated", {"pool_id": pool_id})
    return view


@router.delete("/{pool_id}/views/{view_id}")
def delete_view(pool_id: str, view_id: str):
    if not db.delete_pool_view(pool_id, view_id):
        raise HTTPException(status_code=404, detail="视图不存在")
    broadcaster.emit("pool_updated", {"pool_id": pool_id})
    return {"ok": True}


@router.post("/{pool_id}/rows")
def create_row(pool_id: str, data: DataRowCreate):
    try:
        row = db.create_pool_row(pool_id, data.cells, status=data.status)
        broadcaster.emit("pool_updated", {"pool_id": pool_id})
        return row
    except ClaimConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/{pool_id}/rows/{item_id}/resolve")
def resolve_row(pool_id: str, item_id: str, review_id: str = Body(min_length=1, max_length=128),
                decision: Literal["complete", "release"] = Body()):
    try:
        db.resolve_pool_claim(pool_id, item_id, review_id, decision)
    except KeyError as exc:
        raise HTTPException(404, "记录不存在") from exc
    except ClaimConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    broadcaster.emit("pool_updated", {"pool_id": pool_id})
    return {"ok": True}


@router.patch("/{pool_id}/rows/{item_id}")
def patch_row(pool_id: str, item_id: str, data: DataRowPatch):
    try:
        row = db.patch_pool_row(pool_id, item_id, cells=data.cells, status=data.status, last_error=data.last_error)
    except ClaimConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not row:
        raise HTTPException(status_code=404, detail="记录不存在")
    broadcaster.emit("pool_updated", {"pool_id": pool_id})
    return row


@router.post("/{pool_id}/preview-links")
def preview_links(pool_id: str, links: dict[str, list[str]]):
    try:
        return db.preview_pool_links(pool_id, links)
    except KeyError as exc:
        raise HTTPException(404, "数据池不存在") from exc


@router.get("/{pool_id}/link-options")
def get_link_options(pool_id: str, query: str = "", limit: int = 40, offset: int = 0, display_field: str = ""):
    return db.get_link_options(pool_id, query=query, limit=limit, offset=offset, display_field=display_field)


class PoolAIGenerateReq(BaseModel):
    stream: bool = False
    prompt: str = Field(min_length=1, max_length=1500)


@router.post("/ai-generate")
async def ai_generate_tables(req: PoolAIGenerateReq):
    """Create multidimensional tables, fields, cross-table links, and sample rows from natural language."""
    return await chat_response(lambda stream: _ai_generate_tables(req, stream), req.stream)


def _ai_generate_tables(req: PoolAIGenerateReq, stream):
    try:
        res = generate_tables_with_ai(req.prompt.strip(), ask_bridge=AIBridge(stream=stream) if stream else None)
        if res["artifacts"]["created_tables"] or res["artifacts"]["updated_tables"]:
            broadcaster.emit("pool_updated", {"pool_id": res.get("primary_id", "")})
        return res
    except MissingModelConfig as exc:
        raise HTTPException(409, "请先在系统设置中配置 AI 模型后再使用 AI 建表。") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"AI 建表失败：{str(exc)[:180]}") from exc
