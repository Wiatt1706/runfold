"""Multidimensional table / data pool tool handlers mixin for ArchitectToolkit."""
from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from app.core.ai_tool_schemas import VALID_FIELD_TYPES
from app.core.workspace_drafts import TableDraft, check_table_reference
from app.models import (
    DataFieldCreate,
    DataPoolCreate,
    DataPoolUpdate,
    DataViewCreate,
    FieldType,
    ViewFilterRule,
    ViewSortRule,
)


class _TableToolsMixin:
    """Encapsulates all 9 multidimensional table / data pool tools for ArchitectToolkit."""

    def _tool_list_tables(self, _: dict[str, Any]) -> dict[str, Any]:
        pools = self._db().list_pools()  # type: ignore[attr-defined]
        items = []
        for p in pools[:30]:
            fields_out = []
            for f in (p.get("fields") or []):
                f_info: dict[str, Any] = {
                    "name": f["name"],
                    "field_key": f["field_key"],
                    "field_type": f["field_type"],
                }
                opts = (f.get("config") or {}).get("options") if isinstance(f.get("config"), dict) else None
                if isinstance(opts, list) and opts:
                    f_info["options"] = [
                        (o.get("label") or o.get("value")) if isinstance(o, dict) else str(o)
                        for o in opts[:20]
                    ]
                fields_out.append(f_info)
            items.append({
                "id": p["id"],
                "name": p["name"],
                "description": p.get("description", ""),
                "mode": p.get("mode", "consume_once"),
                "total_count": p.get("total_count", 0),
                "available_count": p.get("available_count", 0),
                "consumed_count": p.get("consumed_count", 0),
                "review_count": p.get("review_count", 0),
                "fields": fields_out,
                "views": [
                    {"id": v["id"], "name": v["name"], "view_type": v.get("view_type", "grid")}
                    for v in (p.get("views") or [])[:10]
                ],
            })
        return {"ok": True, "tables": items}

    def _tool_get_table_rows(self, args: dict[str, Any]) -> dict[str, Any]:
        store = self._db()  # type: ignore[attr-defined]
        target = str(args.get("table_name") or "").strip()
        if not target:
            return {"ok": False, "error": "table_name 不能为空"}
        limit = max(1, min(20, int(args.get("limit") or 5)))
        query = str(args.get("query") or "").strip()
        status = str(args.get("status") or "").strip()
        view_id = str(args.get("view_id") or "").strip()
        raw_page = args.get("page")
        if self.draft_mode and not query and not status and not view_id and raw_page is None:  # type: ignore[attr-defined]
            pool = store.get_pool(target, page=1)
        elif query or status or view_id or raw_page is not None:
            pool = store.get_pool(
                target,
                page=max(1, int(raw_page or 1)),
                query=query,
                status=status,
                view_id=view_id,
            )
        else:
            pool = store.get_pool(target)
        if not pool:
            return {"ok": False, "error": f"未找到多维表: {target}"}
        rows = [
            {"id": it["id"], "status": it["status"], "value": it["value"]}
            for it in (pool.get("items") or [])[:limit]
        ]
        return {
            "ok": True,
            "table": pool["name"],
            "rows": rows,
            "total": pool.get("total_count", 0),
            "available": pool.get("available_count", 0),
        }

    def _tool_find_table_rows(self, args: dict[str, Any]) -> dict[str, Any]:
        target = str(args.get("table_name") or "").strip()
        fkey = str(args.get("field_key") or "").strip()
        if not target or not fkey:
            return {"ok": False, "error": "table_name 与 field_key 必填"}
        op = str(args.get("op") or "eq").strip()
        if op not in ("eq", "neq", "contains", "not_contains", "gt", "lt", "is_empty", "not_empty"):
            op = "eq"
        val = args.get("value", "")
        status = str(args.get("status") or "").strip()
        limit = max(1, min(20, int(args.get("limit") or 10)))
        try:
            hits = self._db().find_pool_rows(target, field_ident=fkey, op=op, value=val, status=status, limit=limit)  # type: ignore[attr-defined]
        except KeyError as exc:
            return {"ok": False, "error": str(exc)}
        rows = [{"id": it["id"], "status": it["status"], "value": it["value"]} for it in hits]
        return {"ok": True, "table": target, "found": bool(rows), "count": len(rows), "rows": rows}

    def _tool_propose_table(self, args: dict[str, Any]) -> dict[str, Any]:
        try:
            draft = TableDraft.model_validate(args)
            if self.compiled_workflow:  # type: ignore[attr-defined]
                check_table_reference(draft, self.compiled_workflow["steps"])  # type: ignore[attr-defined]
        except ValidationError as exc:
            return {"ok": False, "error": "数据表草稿无效，请核对名称、字段和空表要求。" + exc.errors()[0]["msg"]}
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        self.table_draft = draft  # type: ignore[attr-defined]
        return {"ok": True, "table_draft": draft.model_dump(), "saved": False}

    def _tool_create_table(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:  # type: ignore[attr-defined]
            return {"ok": False, "error": "当前只读预览模式不允许直接创建数据表"}
        store = self._db()  # type: ignore[attr-defined]
        name = str(args.get("name") or "").strip()[:64]
        if not name:
            return {"ok": False, "error": "表名不能为空"}
        existing = store.get_pool(name)
        if existing:
            return {
                "ok": True,
                "already_exists": True,
                "table": {
                    "id": existing["id"],
                    "name": existing["name"],
                    "mode": existing["mode"],
                    "fields": [f["field_key"] for f in (existing.get("fields") or [])],
                },
            }
        mode = str(args.get("mode") or "consume_once")
        if mode not in ("consume_once", "cycle", "random"):
            mode = "consume_once"
        raw_fields = args.get("fields") or []
        fields: list[DataFieldCreate] = []
        for f in raw_fields[:30]:
            if not isinstance(f, dict):
                continue
            fname = str(f.get("name") or f.get("field_key") or "").strip()
            fkey = str(f.get("field_key") or fname).strip()
            ftype_raw = str(f.get("field_type") or "text").strip()
            ftype: FieldType = ftype_raw if ftype_raw in VALID_FIELD_TYPES else "text"  # type: ignore[assignment]
            cfg: dict[str, Any] = {}
            raw_opts = f.get("options")
            if isinstance(raw_opts, list) and raw_opts and ftype in ("select", "multi_select"):
                palette = ("blue", "emerald", "amber", "violet", "rose", "slate")
                cfg["options"] = [
                    {"id": f"opt_{idx}", "label": str(o).strip(), "color": palette[idx % len(palette)]}
                    for idx, o in enumerate(raw_opts[:30]) if str(o).strip()
                ]
            if fname:
                fields.append(DataFieldCreate(name=fname, field_key=fkey, field_type=ftype, config=cfg))
        initial_rows = [r for r in (args.get("initial_rows") or []) if isinstance(r, dict)][:200]
        created = store.create_pool(
            DataPoolCreate(
                name=name,
                description=str(args.get("description") or "").strip()[:300],
                mode=mode,  # type: ignore[arg-type]
                fields=fields,
                initial_items=initial_rows,
            )
        )
        self._emit_pool_updated(created["id"])  # type: ignore[attr-defined]
        summary = {
            "id": created["id"],
            "name": created["name"],
            "mode": created["mode"],
            "row_count": created.get("total_count", len(initial_rows)),
            "fields": [f["field_key"] for f in (created.get("fields") or [])],
        }
        self.created_tables.append(summary)  # type: ignore[attr-defined]
        return {"ok": True, "table": summary}

    def _tool_add_table_rows(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:  # type: ignore[attr-defined]
            return {"ok": False, "error": "当前只读模式不允许写入数据表"}
        store = self._db()  # type: ignore[attr-defined]
        target = str(args.get("table_name") or "").strip()
        rows = [r for r in (args.get("rows") or []) if isinstance(r, dict)][:200]
        if not target or not rows:
            return {"ok": False, "error": "table_name 和非空 rows 必填"}
        existing = store.get_pool(target, include_items=False)
        defined_keys = {f["field_key"] for f in ((existing or {}).get("fields") or [])}
        unknown_keys = sorted({str(k) for r in rows for k in r.keys()} - defined_keys) if defined_keys else []
        try:
            res = store.push_pool_items(target, rows, summary=True)
        except KeyError as exc:
            return {"ok": False, "error": str(exc)}
        self._emit_pool_updated(res["pool"]["id"])  # type: ignore[attr-defined]
        info = {"id": res["pool"]["id"], "name": res["pool"]["name"], "added": res["added"]}
        self.updated_tables.append(info)  # type: ignore[attr-defined]
        out: dict[str, Any] = {"ok": True, **info}
        if unknown_keys:
            out["unknown_keys_warning"] = (
                f"以下键名原本不在表字段中（已自动补充列）：{unknown_keys}；原定义字段为 {sorted(defined_keys)}"
            )
        return out

    def _tool_update_table_row(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:  # type: ignore[attr-defined]
            return {"ok": False, "error": "当前只读模式不允许修改数据表行"}
        store = self._db()  # type: ignore[attr-defined]
        target = str(args.get("table_name") or "").strip()
        row_id = str(args.get("row_id") or "").strip()
        cells = args.get("cells") if isinstance(args.get("cells"), dict) else None
        status = str(args.get("status") or "").strip() or None
        if not target or not row_id:
            return {"ok": False, "error": "table_name 与 row_id 必填"}
        if cells is None and status is None:
            return {"ok": False, "error": "至少提供 cells 或 status 之一"}
        if status is not None and status not in ("available", "consumed"):
            return {"ok": False, "error": "status 仅支持 available 或 consumed"}
        try:
            updated = store.patch_pool_row(target, row_id, cells=cells, status=status)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        if not updated:
            return {"ok": False, "error": f"未找到行: {row_id}"}
        pool = store.get_pool(target, include_items=False)
        pid = pool["id"] if pool else ""
        pname = pool["name"] if pool else target
        self._emit_pool_updated(pid)  # type: ignore[attr-defined]
        self.updated_tables.append({"id": pid, "name": pname, "updated_row": row_id})  # type: ignore[attr-defined]
        return {"ok": True, "table": pname, "row": {"id": updated["id"], "status": updated["status"], "value": updated["value"]}}

    def _tool_update_table_schema(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:  # type: ignore[attr-defined]
            return {"ok": False, "error": "当前只读模式不允许修改数据表结构"}
        store = self._db()  # type: ignore[attr-defined]
        target = str(args.get("table_name") or "").strip()
        action = str(args.get("action") or "").strip()
        if not target or action not in ("add_field", "update_meta", "create_view"):
            return {"ok": False, "error": "table_name 与有效 action(add_field/update_meta/create_view) 必填"}
        pool = store.get_pool(target, include_items=False)
        if not pool:
            return {"ok": False, "error": f"未找到多维表: {target}"}
        pid = pool["id"]
        try:
            if action == "add_field":
                fname = str(args.get("field_name") or args.get("field_key") or "").strip()
                fkey = str(args.get("field_key") or fname).strip()
                if not fname:
                    return {"ok": False, "error": "add_field 需要 field_name"}
                ftype_raw = str(args.get("field_type") or "text").strip()
                ftype: FieldType = ftype_raw if ftype_raw in VALID_FIELD_TYPES else "text"  # type: ignore[assignment]
                cfg: dict[str, Any] = {}
                if isinstance(args.get("options"), list) and args["options"] and ftype in ("select", "multi_select"):
                    palette = ("blue", "emerald", "amber", "violet", "rose", "slate")
                    cfg["options"] = [
                        {"id": f"opt_{idx}", "label": str(o).strip(), "color": palette[idx % len(palette)]}
                        for idx, o in enumerate(args["options"][:30]) if str(o).strip()
                    ]
                field = store.create_pool_field(pid, DataFieldCreate(name=fname, field_key=fkey, field_type=ftype, config=cfg))
                self._emit_pool_updated(pid)  # type: ignore[attr-defined]
                self.updated_tables.append({"id": pid, "name": pool["name"], "added_field": field["field_key"]})  # type: ignore[attr-defined]
                return {"ok": True, "table": pool["name"], "field": {"id": field["id"], "name": field["name"], "field_key": field["field_key"], "field_type": field["field_type"]}}
            if action == "update_meta":
                patch_kw: dict[str, Any] = {}
                if args.get("new_name"):
                    patch_kw["name"] = str(args["new_name"]).strip()[:64]
                if args.get("description") is not None:
                    patch_kw["description"] = str(args["description"]).strip()[:300]
                if args.get("mode") in ("consume_once", "cycle", "random"):
                    patch_kw["mode"] = args["mode"]
                if not patch_kw:
                    return {"ok": False, "error": "update_meta 需要 new_name / description / mode 至少一项"}
                updated = store.update_pool(pid, DataPoolUpdate(**patch_kw), summary=True)
                self._emit_pool_updated(pid)  # type: ignore[attr-defined]
                self.updated_tables.append({"id": pid, "name": (updated or pool)["name"], "updated_meta": True})  # type: ignore[attr-defined]
                return {"ok": True, "table": {"id": pid, "name": (updated or pool)["name"], "mode": (updated or pool)["mode"]}}
            vname = str(args.get("view_name") or "").strip()[:48]
            if not vname:
                return {"ok": False, "error": "create_view 需要 view_name"}
            vtype = "kanban" if str(args.get("view_type") or "grid") == "kanban" else "grid"
            filters = [
                ViewFilterRule(
                    field=str(f.get("field") or "").strip(),
                    op=f.get("op") if f.get("op") in ("eq", "neq", "contains", "not_contains", "gt", "lt", "is_empty", "not_empty") else "eq",
                    value=f.get("value", ""),
                )
                for f in (args.get("filters") or [])
                if isinstance(f, dict) and str(f.get("field") or "").strip()
            ]
            sorts = [
                ViewSortRule(
                    field=str(s.get("field") or "").strip(),
                    direction="desc" if str(s.get("direction") or "asc").lower() == "desc" else "asc",
                )
                for s in (args.get("sorts") or [])
                if isinstance(s, dict) and str(s.get("field") or "").strip()
            ]
            view = store.create_pool_view(pid, DataViewCreate(name=vname, view_type=vtype, filters=filters, sorts=sorts))
            self._emit_pool_updated(pid)  # type: ignore[attr-defined]
            self.updated_tables.append({"id": pid, "name": pool["name"], "created_view": view["name"]})  # type: ignore[attr-defined]
            return {"ok": True, "table": pool["name"], "view": {"id": view["id"], "name": view["name"], "view_type": view.get("view_type", "grid")}}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def _tool_manage_table_rows(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:  # type: ignore[attr-defined]
            return {"ok": False, "error": "当前只读模式不允许批量维护数据表行"}
        store = self._db()  # type: ignore[attr-defined]
        target = str(args.get("table_name") or "").strip()
        action = str(args.get("action") or "").strip()
        if not target or action not in ("reset_all", "clear_consumed", "delete_rows"):
            return {"ok": False, "error": "table_name 与有效 action(reset_all/clear_consumed/delete_rows) 必填"}
        pool = store.get_pool(target, include_items=False)
        if not pool:
            return {"ok": False, "error": f"未找到多维表: {target}"}
        pid = pool["id"]
        try:
            if action == "reset_all":
                res = store.reset_pool_items(pid, summary=True)
                self._emit_pool_updated(pid)  # type: ignore[attr-defined]
                self.updated_tables.append({"id": pid, "name": pool["name"], "action": "reset_all"})  # type: ignore[attr-defined]
                return {"ok": True, "table": pool["name"], "action": "reset_all", "available_count": res.get("available_count", 0)}
            if action == "clear_consumed":
                res = store.clear_consumed_items(pid, summary=True)
                self._emit_pool_updated(pid)  # type: ignore[attr-defined]
                self.updated_tables.append({"id": pid, "name": pool["name"], "action": "clear_consumed"})  # type: ignore[attr-defined]
                return {"ok": True, "table": pool["name"], "action": "clear_consumed", "total_count": res.get("total_count", 0)}
            row_ids = [str(rid).strip() for rid in (args.get("row_ids") or []) if str(rid).strip()]
            if not row_ids:
                return {"ok": False, "error": "delete_rows 需要非空 row_ids 列表"}
            store.delete_pool_items(pid, row_ids)
            self._emit_pool_updated(pid)  # type: ignore[attr-defined]
            self.updated_tables.append({"id": pid, "name": pool["name"], "deleted": len(row_ids)})  # type: ignore[attr-defined]
            return {"ok": True, "table": pool["name"], "action": "delete_rows", "deleted_count": len(row_ids)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def _tool_link_tables(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:  # type: ignore[attr-defined]
            return {"ok": False, "error": "当前只读模式不允许修改表结构"}
        store = self._db()  # type: ignore[attr-defined]
        src = str(args.get("src_table") or "").strip()
        dst = str(args.get("target_table") or "").strip()
        fname = str(args.get("field_name") or "").strip()
        fkey = str(args.get("field_key") or fname).strip()
        if not src or not dst or not fname:
            return {"ok": False, "error": "src_table、field_name、target_table 均必填"}
        target_pool = store.get_pool(dst, include_items=False)
        if not target_pool:
            return {"ok": False, "error": f"目标多维表不存在: {dst}"}
        try:
            field = store.create_pool_field(
                src,
                DataFieldCreate(
                    name=fname,
                    field_key=fkey,
                    field_type="link",
                    config={
                        "target_pool_id": target_pool["id"],
                        "allow_multiple": bool(args.get("allow_multiple", False)),
                    },
                    create_reverse=True,
                ),
            )
            self._emit_pool_updated()  # type: ignore[attr-defined]
            return {"ok": True, "field": {"id": field["id"], "name": field["name"], "field_key": field["field_key"]}}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
