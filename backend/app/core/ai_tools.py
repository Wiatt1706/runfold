"""Platform tool registry allowing AI agents to inspect context, manage multidimensional tables, schedules, and compile workflows."""
from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from app.core.ai_table_tools import _TableToolsMixin
from app.core.ai_tool_schemas import ARCHITECT_TOOLS, VALID_FIELD_TYPES  # noqa: F401
from app.core.ai_workflow_audit import (
    _apply_step_patch_ops,
    _flatten_step_index,
    _parse_workflow_io_and_settings,
    audit_compiled_workflow_steps,
    set_audit_db_getter,
)
from app.core.code_sync import python_to_steps, steps_to_python
from app.core.diagnostics import diagnose_workflow as static_diagnose_workflow
from app.core.rehearsal import preview_workflow
from app.core.runner import broadcaster, runner
from app.core.scheduler import preview_cron_times, schedule_manager, validate_schedule
from app.core.trace_distiller import (
    distill_execution_trace,
    get_recent_execution_traces,
    inspect_live_browser_page,
    record_execution_trace,
    verify_web_selector_over_cdp,
)
from app.core.workspace_drafts import TableDraft, WorkflowDraft, check_table_reference, validate_step_count
from app.database import db
from app.models import (
    ScheduleCreate,
    ScheduleUpdate,
    WorkflowCreate,
    WorkflowInput,
    WorkflowOutput,
    WorkflowSettings,
    WorkflowStep,
)

set_audit_db_getter(lambda: db)

_READ_ONLY_NAMES = {
    "list_tables", "get_table_rows", "find_table_rows",
    "list_workflows", "get_workflow_detail", "diagnose_workflow",
    "list_schedules", "preview_cron", "get_schedule_occurrences",
    "compile_workflow_script", "run_workflow_dry_run",
    "get_run_report", "list_runs", "analyze_workflow_metrics", "get_runtime_status",
    "inspect_live_page", "verify_web_selector", "check_browser_status",
    "list_desktop_windows", "inspect_desktop_controls",
    "get_recent_execution_trace", "diagnose_failed_run",
}
_DRAFT_TABLE_TOOL = {
    "type": "function",
    "function": {
        "name": "propose_table",
        "description": "为本轮对话提议一张空数据表，不写入数据库。field_key 使用简洁的英文或拼音标识符。",
        "parameters": TableDraft.model_json_schema(),
    },
}
_TABLE_NAMES = {
    "list_tables", "get_table_rows", "find_table_rows",
    "create_table", "add_table_rows", "update_table_row",
    "update_table_schema", "manage_table_rows", "link_tables",
}
_ABSTRACT_NAMES = _TABLE_NAMES | {
    "create_subworkflow", "compile_workflow_script", "patch_workflow_steps",
    "list_workflows", "get_workflow_detail", "diagnose_workflow",
    "inspect_live_page", "verify_web_selector", "list_desktop_windows", "inspect_desktop_controls",
}
TABLE_TOOLS = [t for t in ARCHITECT_TOOLS if t["function"]["name"] in _TABLE_NAMES]
ABSTRACT_TOOLS = [t for t in ARCHITECT_TOOLS if t["function"]["name"] in _ABSTRACT_NAMES]


class ArchitectToolkit(_TableToolsMixin):
    """Stateful per-request tool executor that records created/planned platform artifacts."""

    def __init__(
        self, *, allow_mutations: bool = True, has_bound_workflow: bool = False,
        existing_workflow_id: str = "",
        tools: list[dict[str, Any]] | None = None, allow_replace: bool = True,
        stream: Any = None, agent_bridge: Any = None, draft_mode: bool = False,
        user_prompt: str = "",
    ) -> None:
        self.allow_replace = allow_replace
        self.draft_mode = draft_mode
        self.user_prompt = user_prompt
        self.existing_workflow_id = "" if draft_mode else str(existing_workflow_id or "").strip()
        self.allow_mutations = allow_mutations and not draft_mode
        self.has_bound_workflow = has_bound_workflow and not draft_mode
        self.table_draft: TableDraft | None = None
        self.stream = stream
        self.agent_bridge = agent_bridge
        available = ARCHITECT_TOOLS if tools is None else tools
        self.tools = [t for t in available if self.allow_mutations or t["function"]["name"] in _READ_ONLY_NAMES]
        if draft_mode:
            self.tools.append(_DRAFT_TABLE_TOOL)
        self._allowed_names = frozenset(t["function"]["name"] for t in self.tools)
        self.preview: dict[str, Any] | None = None
        self.created_tables: list[dict[str, Any]] = []
        self.updated_tables: list[dict[str, Any]] = []
        self.created_workflows: list[dict[str, Any]] = []
        self.created_schedules: list[dict[str, Any]] = []
        self.updated_schedules: list[dict[str, Any]] = []
        self.planned_schedules: list[dict[str, Any]] = []
        self.saved_memories: list[dict[str, Any]] = []
        self.compiled_workflow: dict[str, Any] | None = None
        self.execution_result: dict[str, Any] | None = None
        self.persist_suggestion: dict[str, Any] | None = None

    def execute(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        # Providers can send undeclared tool calls. Enforce the same scope at dispatch.
        if name not in self._allowed_names:
            return {"ok": False, "error": f"当前模式不支持工具: {name}"}
        if self.preview is not None and name not in _READ_ONLY_NAMES:
            return {"ok": False, "error": "静态预演后不允许执行写入或录制操作"}
        handler = getattr(self, f"_tool_{name}", None)
        if not handler:
            return {"ok": False, "error": f"未知工具: {name}"}
        return handler(args or {})

    def _db(self) -> Any:
        return db

    def _emit_pool_updated(self, pool_id: str = "") -> None:
        try:
            broadcaster.emit("pool_updated", {"pool_id": pool_id} if pool_id else {})
        except Exception:
            pass

    def _resolve_workflow(self, ident: str) -> Any:
        key = str(ident or "").strip()
        if not key:
            return None
        wf = db.get_workflow(key)
        if not wf and self.draft_mode:
            target = next((w["id"] for w in db.mobile_workflows() if w["name"] == key), None)
            wf = db.get_workflow(target) if target else None
        elif not wf:
            wf = next((w for w in db.list_workflows() if w.name == key), None)
        return wf

    def _resolve_schedule(self, ident: str) -> Any:
        key = str(ident or "").strip()
        if not key:
            return None
        sch = db.get_schedule(key)
        if not sch:
            sch = next((s for s in db.list_schedules() if s.name == key), None)
        return sch

    def _tool_list_workflows(self, _: dict[str, Any]) -> dict[str, Any]:
        if self.draft_mode:
            return {"ok": True, "workflows": db.mobile_workflows()[:30]}
        wfs = db.list_workflows()
        return {
            "ok": True,
            "workflows": [
                {
                    "id": w.id,
                    "name": w.name,
                    "description": w.description,
                    "category": w.category,
                    "step_count": len(w.steps or []),
                    "variables": list((w.variables or {}).keys())[:10],
                    "inputs": [i.key for i in (w.inputs or [])][:10],
                }
                for w in wfs[:30]
            ],
        }

    def _tool_get_workflow_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        ident = str(args.get("workflow_id_or_name") or "").strip()
        if not ident:
            return {"ok": False, "error": "workflow_id_or_name 不能为空"}
        wf = self._resolve_workflow(ident)
        if not wf:
            return {"ok": False, "error": f"未找到工作流: {ident}"}
        code = (wf.script_code or "").strip() or steps_to_python(wf.steps or [])
        wf_info: dict[str, Any] = {
            "id": wf.id,
            "name": wf.name,
            "description": wf.description,
            "step_count": len(wf.steps or []),
            "variables": wf.variables or {},
            "inputs": [i.model_dump() for i in (wf.inputs or [])],
            "outputs": [o.model_dump() for o in (wf.outputs or [])],
            "step_index": _flatten_step_index(wf.steps or []),
            "python_code": code[:12000],
        }
        if not self.draft_mode:
            try:
                diag = static_diagnose_workflow(wf, workflow_id=wf.id, db_override=db)
                wf_info["diagnosis"] = {
                    "score": diag["score"],
                    "lane": diag["concurrency_lane"],
                    "summary": diag["summary"],
                    "issues": diag["issues"][:10],
                }
            except Exception:
                pass
        return {"ok": True, "workflow": wf_info}

    def _tool_list_schedules(self, _: dict[str, Any]) -> dict[str, Any]:
        items = db.list_schedules()
        return {
            "ok": True,
            "schedules": [
                {
                    "id": s.id,
                    "name": s.name,
                    "workflow_id": s.workflow_id,
                    "workflow_name": s.workflow_name,
                    "trigger_type": s.trigger_type,
                    "cron_expr": s.cron_expr,
                    "interval_seconds": s.interval_seconds,
                    "run_at": s.run_at,
                    "enabled": s.enabled,
                    "prevent_overlap": s.prevent_overlap,
                    "max_retries": s.max_retries,
                    "timezone": s.timezone,
                    "catch_up_missed": s.catch_up_missed,
                    "variables": s.variables or {},
                    "next_run_at": schedule_manager.get_next_run_time(s.id) or s.next_run_at,
                    "last_run_at": s.last_run_at,
                }
                for s in items[:30]
            ],
        }

    def _validate_and_compile_python(
        self, code: str, existing_steps: list[WorkflowStep] | None = None,
    ) -> tuple[list[WorkflowStep], int]:
        ok, steps, err, lineno = python_to_steps(code, existing_steps or [])
        if not ok:
            raise ValueError(f"脚本第 {lineno or '?'} 行语法错误: {err}")
        return steps, validate_step_count(steps)

    def _tool_create_subworkflow(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:
            return {"ok": False, "error": "当前只读模式不允许创建子流程"}
        name = str(args.get("name") or "AI 子流程").strip()[:48] or "AI 子流程"
        description = str(args.get("description") or "").strip()[:300]
        code = str(args.get("python_code") or "").strip()
        if not code:
            return {"ok": False, "error": "python_code 不能为空"}
        try:
            steps, total_steps = self._validate_and_compile_python(code)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

        inputs = [
            WorkflowInput(
                key=str(item.get("key") or "").strip(),
                type=item.get("type") if item.get("type") in ("string", "number", "boolean", "json", "any") else "string",
                required=bool(item.get("required", False)),
                desc=str(item.get("desc") or ""),
            )
            for item in (args.get("inputs") or [])
            if isinstance(item, dict) and str(item.get("key") or "").strip()
        ]
        outputs = [
            WorkflowOutput(
                key=str(item.get("key") or "").strip(),
                desc=str(item.get("desc") or ""),
            )
            for item in (args.get("outputs") or [])
            if isinstance(item, dict) and str(item.get("key") or "").strip()
        ]

        created = db.create_workflow(
            WorkflowCreate(
                name=name,
                description=description,
                category="子流程",
                mode="steps",
                steps=steps,
                script_code=steps_to_python(steps),
                inputs=inputs,
                outputs=outputs,
            )
        )
        info = {
            "id": created.id,
            "name": created.name,
            "step_count": total_steps,
            "inputs": [i.key for i in inputs],
            "outputs": [o.key for o in outputs],
        }
        self.created_workflows.append(info)
        return {"ok": True, "workflow_id": created.id, **info}

    def _tool_compile_workflow_script(self, args: dict[str, Any]) -> dict[str, Any]:
        name = str(args.get("name") or "AI 生成工作流").strip()[:48] or "AI 生成工作流"
        description = str(args.get("description") or "").strip()[:300]
        code = str(args.get("python_code") or "").strip()
        if not code:
            return {"ok": False, "error": "python_code 不能为空"}

        raw_mode = str(args.get("apply_mode") or "auto").strip()
        if raw_mode not in ("auto", "replace_current", "append_current", "create_new"):
            raw_mode = "auto"
        if raw_mode == "auto":
            apply_mode = "replace_current" if self.has_bound_workflow else "create_new"
        elif not self.has_bound_workflow and raw_mode in ("replace_current", "append_current"):
            apply_mode = "create_new"
        else:
            apply_mode = raw_mode

        if apply_mode == "replace_current" and not self.allow_replace:
            return {"ok": False, "error": "当前脚本上下文不完整，请改用 append_current 追加或创建独立草稿"}

        existing_wf = (
            db.get_workflow(self.existing_workflow_id)
            if (apply_mode == "replace_current" and self.existing_workflow_id and not self.draft_mode)
            else None
        )
        existing_steps = list(existing_wf.steps) if existing_wf and existing_wf.steps else []
        try:
            steps, total_steps = self._validate_and_compile_python(code, existing_steps=existing_steps)
            if self.draft_mode:
                WorkflowDraft(name=name, description=description, steps=steps).to_create()
            if self.table_draft:
                check_table_reference(self.table_draft, steps)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

        variables, inputs, outputs, settings_dict = _parse_workflow_io_and_settings(
            args,
            base_variables=(existing_wf.variables if existing_wf else None),
            base_settings=(existing_wf.settings if existing_wf else None),
        )
        audit_errors, audit_warnings = audit_compiled_workflow_steps(
            steps,
            self.user_prompt,
            variables=variables,
            inputs=inputs,
            workflow_id=self.existing_workflow_id,
            is_append=(apply_mode == "append_current"),
            db_override=db,
            skip_db_scan=self.draft_mode,
        )
        if audit_errors:
            return {"ok": False, "error": "；".join(audit_errors)}

        compiled: dict[str, Any] = {
            "name": name,
            "description": description,
            "steps": steps,
            "script_code": steps_to_python(steps) if existing_steps else code,
            "apply_mode": apply_mode,
        }
        if variables is not None:
            compiled["variables"] = variables
        if inputs is not None:
            compiled["inputs"] = [i.model_dump() for i in inputs]
        if outputs is not None:
            compiled["outputs"] = [o.model_dump() for o in outputs]
        if settings_dict is not None:
            compiled["settings"] = settings_dict
        self.compiled_workflow = compiled

        result: dict[str, Any] = {
            "ok": True,
            "name": name,
            "apply_mode": apply_mode,
            "top_level_steps": len(steps),
            "total_steps": total_steps,
            "step_types": [s.type for s in steps],
            "steps_outline": _flatten_step_index(steps, max_items=40),
        }
        if audit_warnings:
            result["architecture_warnings"] = audit_warnings
        return result

    def _tool_patch_workflow_steps(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:
            return {"ok": False, "error": "当前只读模式不允许修补流程步骤"}
        ops = args.get("operations")
        if not isinstance(ops, list) or not ops:
            return {"ok": False, "error": "operations 必须是非空数组"}

        target_ident = str(args.get("workflow_id") or "").strip()
        wf = None
        base_steps: list[WorkflowStep] = []
        base_name = ""
        base_desc = ""
        base_vars: dict[str, Any] = {}
        base_inputs: list[WorkflowInput] = []
        base_outputs: list[WorkflowOutput] = []
        base_settings = WorkflowSettings()

        if not target_ident and self.compiled_workflow is not None:
            cw = self.compiled_workflow
            base_steps = list(cw["steps"])
            base_name = str(cw.get("name") or "")
            base_desc = str(cw.get("description") or "")
            base_vars = dict(cw.get("variables") or {})
            base_inputs = [WorkflowInput(**i) for i in (cw.get("inputs") or []) if isinstance(i, dict)]
            base_outputs = [WorkflowOutput(**o) for o in (cw.get("outputs") or []) if isinstance(o, dict)]
            if isinstance(cw.get("settings"), dict):
                base_settings = WorkflowSettings(**cw["settings"])
        else:
            lookup = target_ident or self.existing_workflow_id
            wf = self._resolve_workflow(lookup)
            if not wf:
                return {"ok": False, "error": f"未找到可修补的工作流: {lookup or '当前绑定流程'}"}
            base_steps = list(wf.steps or [])
            base_name = wf.name
            base_desc = wf.description
            base_vars = dict(wf.variables or {})
            base_inputs = list(wf.inputs or [])
            base_outputs = list(wf.outputs or [])
            base_settings = wf.settings or WorkflowSettings()

        try:
            patched_steps, applied = _apply_step_patch_ops(base_steps, ops)
            total_steps = validate_step_count(patched_steps)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

        name = str(args.get("name") or base_name or "AI 修补工作流").strip()[:48]
        description = str(args.get("description") if args.get("description") is not None else base_desc).strip()[:300]
        variables, inputs, outputs, settings_dict = _parse_workflow_io_and_settings(
            args, base_variables=base_vars, base_settings=base_settings,
        )
        eff_vars = variables if variables is not None else base_vars
        eff_inputs = inputs if inputs is not None else base_inputs
        eff_outputs = outputs if outputs is not None else base_outputs
        eff_wf_id = wf.id if wf else self.existing_workflow_id

        audit_errors, audit_warnings = audit_compiled_workflow_steps(
            patched_steps,
            self.user_prompt,
            variables=eff_vars,
            inputs=eff_inputs,
            workflow_id=eff_wf_id,
            is_append=False,
            db_override=db,
            skip_db_scan=False,
        )
        if audit_errors:
            return {"ok": False, "error": "；".join(audit_errors)}

        apply_mode = "replace_current" if self.has_bound_workflow else "create_new"
        compiled: dict[str, Any] = {
            "name": name,
            "description": description,
            "steps": patched_steps,
            "script_code": steps_to_python(patched_steps),
            "apply_mode": apply_mode,
        }
        if eff_vars:
            compiled["variables"] = eff_vars
        if eff_inputs:
            compiled["inputs"] = [i.model_dump() for i in eff_inputs]
        if eff_outputs:
            compiled["outputs"] = [o.model_dump() for o in eff_outputs]
        if settings_dict is not None:
            compiled["settings"] = settings_dict
        self.compiled_workflow = compiled

        result: dict[str, Any] = {
            "ok": True,
            "name": name,
            "apply_mode": apply_mode,
            "applied_ops": applied,
            "top_level_steps": len(patched_steps),
            "total_steps": total_steps,
            "steps_outline": _flatten_step_index(patched_steps, max_items=40),
        }
        if audit_warnings:
            result["architecture_warnings"] = audit_warnings
        return result

    def _tool_plan_schedule(self, args: dict[str, Any]) -> dict[str, Any]:
        name = str(args.get("name") or "定时自动执行").strip()[:60]
        trigger_type = str(args.get("trigger_type") or "cron").strip()
        if trigger_type not in ("cron", "interval", "once", "file_watch", "window_watch"):
            return {"ok": False, "error": "trigger_type 仅支持 cron / interval / once / file_watch / window_watch"}
        cron_expr = str(args.get("cron_expr") or "").strip() or None
        interval_seconds = args.get("interval_seconds")
        run_at = str(args.get("run_at") or "").strip() or None
        event_config = args.get("event_config") if isinstance(args.get("event_config"), dict) else {}
        enabled = bool(args.get("enabled", False))
        raw_wf_ref = str(args.get("workflow_id") or "").strip()
        create_now = bool(args.get("create_now", False))
        variables = args.get("variables") if isinstance(args.get("variables"), dict) else {}
        prevent_overlap = bool(args.get("prevent_overlap", True))
        max_retries = max(0, min(5, int(args.get("max_retries") or 0)))
        timezone = str(args.get("timezone") or "").strip()
        catch_up_missed = bool(args.get("catch_up_missed", False))

        resolved_wf = self._resolve_workflow(raw_wf_ref) if raw_wf_ref else None
        if resolved_wf is None and create_now and not raw_wf_ref and self.existing_workflow_id:
            resolved_wf = db.get_workflow(self.existing_workflow_id)
        workflow_id = resolved_wf.id if resolved_wf else raw_wf_ref

        probe = ScheduleCreate(
            workflow_id=workflow_id or "__pending__",
            name=name,
            enabled=enabled,
            trigger_type=trigger_type,  # type: ignore[arg-type]
            cron_expr=cron_expr,
            interval_seconds=int(interval_seconds) if interval_seconds is not None else None,
            run_at=run_at,
            event_config=event_config,
            variables=variables,
            prevent_overlap=prevent_overlap,
            max_retries=max_retries,
            timezone=timezone,
            catch_up_missed=catch_up_missed,
        )
        try:
            validate_schedule(probe)
        except Exception as exc:
            return {"ok": False, "error": f"定时规则无效: {exc}"}

        next_times: list[str] = []
        if trigger_type == "cron" and cron_expr:
            try:
                next_times = preview_cron_times(cron_expr, 3, timezone)
            except Exception:
                next_times = []

        spec = {
            "name": name,
            "trigger_type": trigger_type,
            "cron_expr": cron_expr,
            "interval_seconds": probe.interval_seconds,
            "run_at": run_at,
            "event_config": event_config,
            "enabled": enabled,
            "workflow_id": workflow_id,
            "variables": variables,
            "prevent_overlap": prevent_overlap,
            "max_retries": max_retries,
            "timezone": timezone,
            "catch_up_missed": catch_up_missed,
        }
        if create_now and self.allow_mutations and workflow_id and resolved_wf is not None:
            created = db.create_schedule(probe)
            schedule_manager.sync_schedule(created)
            created.next_run_at = schedule_manager.get_next_run_time(created.id)
            item = created.model_dump()
            self.created_schedules.append(item)
            return {"ok": True, "created": True, "schedule": item, "next_run_times": next_times}

        self.planned_schedules.append(spec)
        return {"ok": True, "created": False, "schedule": spec, "next_run_times": next_times}

    def _tool_update_schedule(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:
            return {"ok": False, "error": "当前只读模式不允许修改定时任务"}
        ident = str(args.get("schedule_id_or_name") or "").strip()
        if not ident:
            return {"ok": False, "error": "schedule_id_or_name 不能为空"}
        existing = self._resolve_schedule(ident)
        if not existing:
            return {"ok": False, "error": f"未找到定时任务: {ident}"}
        patch_data: dict[str, Any] = {}
        for key in ("name", "enabled", "trigger_type", "cron_expr", "interval_seconds", "run_at", "event_config", "variables", "prevent_overlap", "max_retries", "timezone", "catch_up_missed"):
            if key in args and args[key] is not None:
                patch_data[key] = args[key]
        if not patch_data:
            return {"ok": False, "error": "未提供任何要修改的字段"}
        merged = existing.model_dump()
        merged.update(patch_data)
        try:
            validate_schedule(ScheduleCreate(**{k: merged[k] for k in ScheduleCreate.model_fields if k in merged}))
            updated = db.update_schedule(existing.id, ScheduleUpdate(**patch_data))
        except Exception as exc:
            return {"ok": False, "error": f"修改定时任务失败: {exc}"}
        if not updated:
            return {"ok": False, "error": f"更新定时任务失败: {existing.id}"}
        schedule_manager.sync_schedule(updated)
        updated.next_run_at = schedule_manager.get_next_run_time(updated.id)
        item = updated.model_dump()
        self.updated_schedules.append(item)
        return {"ok": True, "schedule": item}

    def _tool_delete_schedule(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:
            return {"ok": False, "error": "当前只读模式不允许删除定时任务"}
        ident = str(args.get("schedule_id_or_name") or "").strip()
        if not ident:
            return {"ok": False, "error": "schedule_id_or_name 不能为空"}
        existing = self._resolve_schedule(ident)
        if not existing:
            return {"ok": False, "error": f"未找到定时任务: {ident}"}
        deleted = db.delete_schedule(existing.id)
        schedule_manager.sync_schedule(None, schedule_id=existing.id)
        self.updated_schedules.append({"id": existing.id, "name": existing.name, "deleted": True})
        return {"ok": deleted, "deleted_id": existing.id, "name": existing.name}

    def _tool_preview_cron(self, args: dict[str, Any]) -> dict[str, Any]:
        expr = str(args.get("cron_expr") or "").strip()
        if not expr:
            return {"ok": False, "error": "cron_expr 不能为空"}
        count = max(1, min(10, int(args.get("count") or 5)))
        try:
            times = preview_cron_times(expr, count)
            return {"ok": True, "cron_expr": expr, "next_run_times": times}
        except Exception as exc:
            return {"ok": False, "error": f"Cron 表达式无效: {exc}"}

    def _tool_get_schedule_occurrences(self, args: dict[str, Any]) -> dict[str, Any]:
        ident = str(args.get("schedule_id_or_name") or "").strip()
        if not ident:
            return {"ok": False, "error": "schedule_id_or_name 不能为空"}
        existing = self._resolve_schedule(ident)
        if not existing:
            return {"ok": False, "error": f"未找到定时任务: {ident}"}
        limit = max(1, min(20, int(args.get("limit") or 10)))
        occs = db.list_schedule_occurrences(existing.id, limit=limit)
        return {"ok": True, "schedule_id": existing.id, "schedule_name": existing.name, "occurrences": occs}

    def _tool_start_recording(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:
            return {"ok": False, "error": "当前只读模式不允许启动录制"}
        from app.core.overlay_tools import toolbox_manager
        from app.core.recorder import recorder
        from app.core.window_engine import list_windows

        if len(list_windows()) == 0:
            return {"ok": False, "error": "当前后端运行在非交互桌面会话中，无法捕获本机键鼠录制"}
        if recorder.is_recording:
            return {"ok": True, "already_recording": True, "message": "录制器已在运行中，请直接操作后按 ESC 结束"}
        target_wf = str(args.get("target_workflow_id") or "").strip() or None
        st = recorder.start(target_workflow_id=target_wf, ignore_studio=True)
        toolbox_manager.open_recorder_pill()
        return {"ok": True, "recording": True, "status": st}

    def _tool_stop_recording(self, _: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:
            return {"ok": False, "error": "当前只读模式不允许停止录制"}
        from app.core.overlay_tools import toolbox_manager
        from app.core.recorder import recorder

        if not recorder.is_recording:
            return {"ok": False, "error": "当前没有正在进行的录制"}
        res = recorder.stop()
        toolbox_manager.close_recorder_pill()
        raw_steps = [WorkflowStep(**s) for s in (res.get("steps") or [])]
        return {
            "ok": True,
            "step_count": len(raw_steps),
            "python_code": steps_to_python(raw_steps)[:6000] if raw_steps else "",
            "target_workflow_id": res.get("target_workflow_id") or "",
        }

    def _tool_run_workflow_dry_run(self, args: dict[str, Any]) -> dict[str, Any]:
        wf_id = str(args.get("workflow_id") or "").strip()
        self.preview = {
            "ok": False, "mode": "static_preview", "executed": False, "run_id": None,
            "summary": "静态预演未完成，未运行流程。",
        }
        try:
            cap = int(args.get("max_items") or 1)
        except (TypeError, ValueError, OverflowError):
            self.preview["error"] = "max_items 应为整数"
            return self.preview
        wf = db.get_workflow(wf_id) if wf_id else None
        if not wf:
            self.preview["error"] = "请提供已保存的工作流 ID"
            return self.preview
        self.preview = preview_workflow(wf, cap)
        return {**self.preview, "_terminate_loop": True}

    def _tool_get_run_report(self, args: dict[str, Any]) -> dict[str, Any]:
        run_id = str(args.get("run_id") or "").strip()
        if not run_id:
            return {"ok": False, "error": "run_id 不能为空"}
        run = db.get_run(run_id)
        if not run:
            return {"ok": False, "error": f"运行记录不存在: {run_id}"}
        metrics = db.get_run_step_metrics(run_id)
        recent_logs = [
            {"level": l["level"], "step": l.get("step_name") or "", "msg": l["message"][:200]}
            for l in (run.get("logs") or [])[-20:]
        ]
        return {
            "ok": True,
            "run_id": run_id,
            "status": run.get("status"),
            "duration_ms": run.get("duration_ms"),
            "completed_steps": run.get("completed_steps"),
            "total_steps": run.get("total_steps"),
            "error_message": run.get("error_message") or "",
            "screenshot_path": run.get("screenshot_path") or "",
            "step_metrics": metrics[:30],
            "recent_logs": recent_logs,
        }

    def _tool_analyze_workflow_metrics(self, args: dict[str, Any]) -> dict[str, Any]:
        wf_id = str(args.get("workflow_id") or "").strip()
        if not wf_id:
            return {"ok": False, "error": "workflow_id 不能为空"}
        if not db.workflow_exists(wf_id):
            return {"ok": False, "error": f"工作流不存在: {wf_id}"}
        return {"ok": True, **db.get_workflow_metrics_summary(wf_id)}

    def _synthesize_persist_suggestion(
        self,
        *,
        goal: str,
        scope: str,
        url: str,
        window_title: str,
        suggest_name: str,
        res: dict[str, Any],
        trace_entry: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        if not res.get("success"):
            return None
        steps_used = int(res.get("steps_used") or 0)
        raw_trace = [a for a in (res.get("action_trace") or []) if isinstance(a, dict)]
        compiled = (
            {
                "script_code": str(trace_entry.get("distilled_python") or ""),
                "deterministic_steps": int(trace_entry.get("deterministic_steps") or 0),
                "inputs": list(trace_entry.get("inputs") or []),
                "variables": dict(trace_entry.get("variables") or {}),
                "summary_steps": list(trace_entry.get("summary_steps") or []),
                "zero_ai": bool(trace_entry.get("zero_ai", False)),
            }
            if trace_entry
            else distill_execution_trace(
                raw_trace,
                url=url,
                scope=scope,
                window_title=window_title,
                parameterize=True,
            )
        )
        det_count = int(compiled["deterministic_steps"] or 0)
        if det_count < 1 and steps_used < 2:
            return None
        zero_ai = bool(compiled["script_code"] and det_count >= 1)
        if zero_ai:
            code = str(compiled["script_code"])
            desc_prefix = f"已自动转为 {det_count} 步确定性任务（后续 0 费用复跑）"
        else:
            lines: list[str] = []
            eff_scope = "web" if url or scope == "web" else ("desktop" if scope == "desktop" else "auto")
            if url:
                lines.append("ctx.web.connect(mode='cdp', cdp_url='http://127.0.0.1:9222', channel='chrome', headless=False)")
                lines.append(f"ctx.web.goto({url!r}, wait_until='domcontentloaded')")
                lines.append(f"ctx.vars['res'] = ctx.ai.agent({goal!r}, scope='web', max_steps=12, allow_human_fallback=True)")
            else:
                wt_arg = f", window_title={window_title!r}" if window_title else ""
                lines.append(f"ctx.vars['res'] = ctx.ai.agent({goal!r}, scope={eff_scope!r}{wt_arg}, max_steps=12, allow_human_fallback=True)")
            code = "\n".join(lines)
            desc_prefix = f"由刚才操作沉淀（实跑 {steps_used} 步）"
        try:
            steps, _ = self._validate_and_compile_python(code)
        except ValueError:
            return None
        name = (suggest_name or goal).strip()[:32] or "对话沉淀任务"
        return {
            "name": name,
            "description": f"{desc_prefix}：{goal[:120]}",
            "apply_mode": "create_new",
            "steps": [s.model_dump() for s in steps],
            "script_code": code,
            "trace_id": str(trace_entry["id"]) if trace_entry and trace_entry.get("id") else "",
            "deterministic_steps": det_count,
            "zero_ai": zero_ai,
            "inputs": compiled["inputs"],
            "variables": compiled["variables"],
            "summary_steps": compiled["summary_steps"],
        }

    def _tool_execute_now(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:
            return {"ok": False, "error": "当前只读模式不允许立即执行桌面或网页操作"}
        goal = str(args.get("goal") or "").strip()
        if not goal:
            return {"ok": False, "error": "goal 不能为空"}
        url = str(args.get("url") or "").strip()
        if url:
            try:
                parsed = urlsplit(url)
                if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None:
                    raise ValueError
            except ValueError:
                return {"ok": False, "error": "仅支持不带登录信息的 HTTP/HTTPS 网址"}
        scope = str(args.get("scope") or "auto").strip().lower()
        if scope not in ("auto", "web", "desktop"):
            scope = "auto"
        window_title = str(args.get("window_title") or "").strip()
        max_steps = max(1, min(20, int(args.get("max_steps") or 10)))
        silent_desktop = bool(args.get("silent_desktop", True))
        vision_mode = str(args.get("vision_mode") or "structure_first").strip().lower()
        if vision_mode not in ("structure_first", "always"):
            vision_mode = "structure_first"
        suggest_name = str(args.get("suggest_name") or "").strip()

        def _on_action(act: dict[str, Any]) -> None:
            if self.stream is not None:
                try:
                    self.stream.emit("tool", name=f"execute_now:{act.get('tool', 'step')}")
                except Exception:
                    pass

        try:
            res = runner.run_ephemeral_agent(
                goal=goal,
                scope=scope,
                url=url,
                window_title=window_title,
                max_steps=max_steps,
                vision_mode=vision_mode,
                silent_desktop=silent_desktop,
                stream=self.stream,
                on_action=_on_action,
                ai_bridge=self.agent_bridge,
            )
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

        self.execution_result = {
            "success": bool(res.get("success")),
            "summary": str(res.get("summary") or ""),
            "steps_used": int(res.get("steps_used") or 0),
            "tokens_used": int(res.get("tokens_used") or 0),
            "cache_hit": bool(res.get("cache_hit", False)),
            "needs_review": bool(res.get("needs_review", False)),
            "structure_only_steps": int(res.get("structure_only_steps") or 0),
            "vision_frames_used": int(res.get("vision_frames_used") or 0),
            "timings": res.get("timings") or {},
            "action_trace": res.get("action_trace") or [],
            "data": res.get("data") or {},
        }
        trace_entry = record_execution_trace(
            goal=goal, scope=scope, url=url, window_title=window_title, res=res,
        )
        if self.persist_suggestion is None:
            self.persist_suggestion = self._synthesize_persist_suggestion(
                goal=goal,
                scope=scope,
                url=url,
                window_title=window_title,
                suggest_name=suggest_name,
                res=res,
                trace_entry=trace_entry,
            )
        return {
            "ok": bool(res.get("success")),
            **self.execution_result,
            "trace_id": trace_entry["id"],
            "deterministic_distilled_steps": trace_entry["deterministic_steps"],
            "zero_ai": trace_entry["zero_ai"],
            "inputs": trace_entry["inputs"],
            "summary_steps": trace_entry["summary_steps"],
            "has_persist_suggestion": self.persist_suggestion is not None,
        }

    def _tool_inspect_live_page(self, args: dict[str, Any]) -> dict[str, Any]:
        cdp_url = str(args.get("cdp_url") or "http://127.0.0.1:9222").strip() or "http://127.0.0.1:9222"
        tab_index = int(args["tab_index"]) if args.get("tab_index") is not None else None
        tab_match = str(args.get("tab_match") or "").strip()
        search_text = str(args.get("search_text") or "").strip()
        max_controls = max(10, min(120, int(args.get("max_controls") or 72)))
        return inspect_live_browser_page(
            cdp_url=cdp_url,
            tab_index=tab_index,
            tab_match=tab_match,
            search_text=search_text,
            max_controls=max_controls,
        )

    def _tool_verify_web_selector(self, args: dict[str, Any]) -> dict[str, Any]:
        selector = str(args.get("selector") or "").strip()
        if not selector:
            return {"ok": False, "error": "selector 不能为空"}
        cdp_url = str(args.get("cdp_url") or "http://127.0.0.1:9222").strip() or "http://127.0.0.1:9222"
        tab_index = int(args["tab_index"]) if args.get("tab_index") is not None else None
        tab_match = str(args.get("tab_match") or "").strip()
        cands = [str(c) for c in (args.get("selector_candidates") or []) if str(c or "").strip()]
        return verify_web_selector_over_cdp(
            selector,
            cdp_url=cdp_url,
            tab_index=tab_index,
            tab_match=tab_match,
            selector_candidates=cands,
        )

    def _tool_check_browser_status(self, args: dict[str, Any]) -> dict[str, Any]:
        from app.core.web_engine import check_cdp_status, resolve_available_browser
        cdp_url = str(args.get("cdp_url") or "http://127.0.0.1:9222").strip() or "http://127.0.0.1:9222"
        status = check_cdp_status(cdp_url)
        ch, exe = resolve_available_browser("chrome")
        return {"ok": True, **status, "detected_channel": ch, "browser_found": bool(exe)}

    def _tool_launch_browser_cdp(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:
            return {"ok": False, "error": "当前只读模式不允许启动浏览器"}
        from app.core.web_engine import launch_browser_with_cdp
        start_url = str(args.get("start_url") or "").strip()
        if start_url:
            try:
                parsed = urlsplit(start_url)
                if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None:
                    raise ValueError
            except ValueError:
                return {"ok": False, "error": "start_url 仅支持不带凭据的 HTTP/HTTPS 网址"}
        channel = "msedge" if str(args.get("channel") or "chrome").strip().lower() == "msedge" else "chrome"
        cdp_url = str(args.get("cdp_url") or "http://127.0.0.1:9222").strip() or "http://127.0.0.1:9222"
        try:
            res = launch_browser_with_cdp(cdp_url=cdp_url, channel=channel, start_url=start_url)
            return {"ok": bool(res.get("ok", True)), **res}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def _tool_list_desktop_windows(self, _: dict[str, Any]) -> dict[str, Any]:
        from app.core.sensory_motor import _is_own_ui_title
        from app.core.window_engine import list_windows
        try:
            wins = list_windows(include_empty_title=False)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        visible = [
            {
                "hwnd": w.get("hwnd"),
                "title": str(w.get("title") or "")[:120],
                "process": str(w.get("process") or ""),
                "foreground": bool(w.get("foreground")),
                "minimized": bool(w.get("minimized")),
                "rect": w.get("rect") or {},
            }
            for w in wins
            if not _is_own_ui_title(str(w.get("title") or ""))
        ]
        return {"ok": True, "count": len(visible), "windows": visible[:30]}

    def _tool_inspect_desktop_controls(self, args: dict[str, Any]) -> dict[str, Any]:
        from app.core.sensory_motor import _active_non_studio_window, _collect_uia_elements
        from app.core.window_engine import find_window, list_windows
        hwnd = int(args["hwnd"]) if args.get("hwnd") is not None else 0
        wtitle = str(args.get("window_title") or "").strip()
        win_meta: dict[str, Any] | None = None
        try:
            if hwnd > 0:
                win_meta = next((w for w in list_windows(include_empty_title=False) if int(w.get("hwnd") or 0) == hwnd), {"hwnd": hwnd, "title": wtitle})
            elif wtitle:
                win_meta = find_window(title_pattern=wtitle)
            else:
                win_meta = _active_non_studio_window()
            if not win_meta or not win_meta.get("hwnd"):
                return {"ok": False, "error": f"未找到目标桌面窗口: {wtitle or hwnd or '前景窗口'}"}
            max_el = max(10, min(100, int(args.get("max_elements") or 60)))
            controls = _collect_uia_elements(int(win_meta["hwnd"]), max_elements=max_el * 2)
        except Exception as exc:
            return {"ok": False, "error": f"读取桌面控件失败: {exc}"}
        ctype_filter = str(args.get("control_type") or "").strip().lower()
        search_filter = str(args.get("search_text") or "").strip().lower()
        filtered: list[dict[str, Any]] = []
        for c in controls:
            if ctype_filter and ctype_filter not in str(c.get("control_type") or "").lower():
                continue
            if search_filter:
                hay = f"{c.get('name', '')} {c.get('automation_id', '')} {c.get('class_name', '')}".lower()
                if search_filter not in hay:
                    continue
            filtered.append(c)
            if len(filtered) >= max_el:
                break
        return {
            "ok": True,
            "window": {
                "hwnd": win_meta.get("hwnd"),
                "title": str(win_meta.get("title") or "")[:120],
                "process": str(win_meta.get("process") or ""),
            },
            "count": len(filtered),
            "controls": filtered,
        }

    def _tool_get_runtime_status(self, _: dict[str, Any]) -> dict[str, Any]:
        from app.core.web_engine import check_cdp_status
        recent = db.list_runs(limit=5)
        try:
            cdp = check_cdp_status()
        except Exception:
            cdp = {"connected": False}
        return {
            "ok": True,
            "desktop_busy": runner.is_desktop_busy(),
            "active_runs": runner.active_runs_info(),
            "queue": runner.queue_snapshot(),
            "cdp": cdp,
            "recent_runs": [
                {
                    "id": r.get("id"),
                    "workflow_name": r.get("workflow_name"),
                    "status": r.get("status"),
                    "duration_ms": r.get("duration_ms"),
                    "run_ai_tokens": r.get("run_ai_tokens"),
                    "error_message": str(r.get("error_message") or "")[:120],
                }
                for r in recent
            ],
        }

    def _tool_list_runs(self, args: dict[str, Any]) -> dict[str, Any]:
        wf_id = str(args.get("workflow_id") or "").strip() or None
        status_filter = str(args.get("status") or "").strip().lower()
        limit = max(1, min(30, int(args.get("limit") or 10)))
        rows = db.list_runs(workflow_id=wf_id, limit=min(50, limit * 2 if status_filter else limit))
        if status_filter:
            rows = [r for r in rows if str(r.get("status") or "").lower() == status_filter]
        return {
            "ok": True,
            "runs": [
                {
                    "id": r.get("id"),
                    "workflow_id": r.get("workflow_id"),
                    "workflow_name": r.get("workflow_name"),
                    "status": r.get("status"),
                    "trigger_type": r.get("trigger_type"),
                    "duration_ms": r.get("duration_ms"),
                    "completed_steps": r.get("completed_steps"),
                    "total_steps": r.get("total_steps"),
                    "run_ai_tokens": r.get("run_ai_tokens"),
                    "error_message": str(r.get("error_message") or "")[:200],
                    "started_at": r.get("started_at"),
                }
                for r in rows[:limit]
            ],
        }

    def _tool_diagnose_workflow(self, args: dict[str, Any]) -> dict[str, Any]:
        ident = str(args.get("workflow_id_or_name") or "").strip()
        if ident:
            wf = self._resolve_workflow(ident)
            if not wf:
                return {"ok": False, "error": f"未找到工作流: {ident}"}
            if self.draft_mode:
                return {"ok": True, "workflow_id": wf.id, "name": wf.name, "step_count": len(wf.steps or []), "ready": True, "issues": []}
            diag = static_diagnose_workflow(wf, workflow_id=wf.id, db_override=db)
            return {"ok": True, "workflow_id": wf.id, "name": wf.name, **diag}
        if self.compiled_workflow is not None:
            cw = self.compiled_workflow
            if self.draft_mode:
                return {"ok": True, "name": cw["name"], "step_count": len(cw["steps"]), "ready": True, "issues": []}
            wf_draft = WorkflowCreate(
                name=cw["name"],
                description=cw.get("description", ""),
                steps=cw["steps"],
                variables=dict(cw.get("variables") or {}),
                inputs=[WorkflowInput(**i) for i in (cw.get("inputs") or []) if isinstance(i, dict)],
                outputs=[WorkflowOutput(**o) for o in (cw.get("outputs") or []) if isinstance(o, dict)],
            )
            diag = static_diagnose_workflow(wf_draft, workflow_id=self.existing_workflow_id, db_override=db)
            return {"ok": True, "name": cw["name"], **diag}
        if self.existing_workflow_id and not self.draft_mode:
            wf = db.get_workflow(self.existing_workflow_id)
            if wf:
                diag = static_diagnose_workflow(wf, workflow_id=wf.id, db_override=db)
                return {"ok": True, "workflow_id": wf.id, "name": wf.name, **diag}
        return {"ok": False, "error": "请提供 workflow_id_or_name，或先编译工作流草稿"}

    def _tool_get_recent_execution_trace(self, args: dict[str, Any]) -> dict[str, Any]:
        limit = max(1, min(10, int(args.get("limit") or 3)))
        traces = get_recent_execution_traces(limit=limit)
        return {
            "ok": True,
            "count": len(traces),
            "traces": [
                {
                    "id": t["id"],
                    "goal": t["goal"],
                    "scope": t["scope"],
                    "url": t["url"],
                    "success": t["success"],
                    "steps_used": t["steps_used"],
                    "deterministic_steps": t["deterministic_steps"],
                    "distilled_python": t["distilled_python"],
                    "action_trace": t["action_trace"][:20],
                }
                for t in traces
            ],
        }

    def _tool_diagnose_failed_run(self, args: dict[str, Any]) -> dict[str, Any]:
        run_id = str(args.get("run_id") or "").strip()
        wf_filter = str(args.get("workflow_id") or "").strip()
        run = db.get_run(run_id) if run_id else None
        if run is None:
            recent = db.list_runs(workflow_id=wf_filter or None, limit=25)
            failed = next((r for r in recent if r.get("status") in ("failed", "error")), None)
            if not failed:
                return {"ok": False, "error": "未找到失败的运行记录"}
            run = db.get_run(failed["id"]) or failed

        rid = str(run.get("id") or "")
        wf_id = str(run.get("workflow_id") or "")
        err_msg = str(run.get("error_message") or "")
        logs = run.get("logs") or []
        recent_logs = [
            {"level": l.get("level"), "step": l.get("step_name") or "", "msg": str(l.get("message") or "")[:240]}
            for l in logs[-25:]
        ]
        hay = (err_msg + "\n" + "\n".join(l["msg"] for l in recent_logs)).lower()
        hints: list[str] = []
        if any(k in hay for k in ("遮挡", "intercept", "obscured")):
            hints.append("目标被浮层/弹窗遮挡：请拆分为主 selector + selector_candidates 并排除背景/自身链接（如 :not([href*='/user/self'])），或先点击前置抽屉触发按钮。")
        if any(k in hay for k in ("前置条件未满足", "web_url")):
            hints.append("前置页面/URL 门控未满足：请检查上一步点击是否真正打开了目标页签（例如先展开侧边抽屉再点抽屉内链接）。")
        if any(k in hay for k in ("超时", "未找到匹配元素", "未找到输入框")):
            hints.append("元素定位超时：建议先调用 inspect_live_page 读取当前真实 DOM 选择器，或为触发步骤补充 until_selector 收敛目标出现。")
        if any(k in hay for k in ("token 预算", "budget")):
            hints.append("已触发 AI Token 预算熔断：建议把重复步骤蒸馏固化为零 AI 确定性步骤，或在流程设置中调整 ai_token_budget。")
        if any(k in hay for k in ("登录", "验证", "403", "429")):
            hints.append("命中登录态或访问限制：请增加 ctx.check_web(..., match_mode='visible', wait_ms=2500) + remote_takeover 人工接管，并调大网页动作间隔。")
        if not hints:
            hints.append("请结合失败步骤日志与当前流程脚本核对选择器、前置条件与循环返回模式（return_mode='auto'）。")

        wf = db.get_workflow(wf_id) if wf_id else None
        wf_code = ""
        if wf and wf.steps:
            try:
                wf_code = steps_to_python(wf.steps)[:4500]
            except Exception:
                wf_code = ""
        return {
            "ok": True,
            "run_id": rid,
            "workflow_id": wf_id,
            "workflow_name": run.get("workflow_name") or (wf.name if wf else ""),
            "status": run.get("status"),
            "current_step": run.get("current_step") or "",
            "error_message": err_msg,
            "diagnosis_hints": hints,
            "recent_logs": recent_logs,
            "step_metrics": db.get_run_step_metrics(rid) if rid else [],
            "workflow_python_code": wf_code,
        }

    def _tool_save_memory(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self.allow_mutations:
            return {"ok": False, "error": "当前只读模式不允许写入记忆"}
        key = str(args.get("key") or "").strip()
        content = str(args.get("content") or "").strip()
        kind = str(args.get("kind") or "preference").strip()
        if kind not in ("preference", "rule", "env"):
            kind = "preference"
        if not key or not content:
            return {"ok": False, "error": "key 与 content 不能为空"}
        if any(tok in content.lower() for tok in ("password", "api_key", "secret", "sk-")):
            return {"ok": False, "error": "记忆库禁止保存密码或密钥，请使用系统保险箱"}
        saved = db.upsert_assistant_memory(key, content, kind=kind)
        self.saved_memories.append({"key": saved["key"], "content": saved["content"], "kind": saved["kind"]})
        return {"ok": True, "memory": self.saved_memories[-1]}


def serialize_artifacts(kit: ArchitectToolkit) -> dict[str, Any]:
    """Build UI-friendly summary of tables, sub-workflows & schedules created or planned during planning."""
    return {
        "created_tables": kit.created_tables,
        "updated_tables": kit.updated_tables,
        "created_workflows": kit.created_workflows,
        "created_schedules": kit.created_schedules,
        "updated_schedules": kit.updated_schedules,
        "planned_schedules": kit.planned_schedules,
    }
