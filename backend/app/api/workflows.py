from __future__ import annotations
import re
import sqlite3
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field, ValidationError, ValidationInfo, field_validator
from app.api.chat import ChatPoll, chat_response, poll_chat
from app.api.local import local_only
from app.config import APP_VERSION
from app.api.versions import router as versions_router, version_errors
from app.core.ai_abstractor import abstract_workflow_with_ai
from app.core.ai_architect import run_architect
from app.core.ai_bridge import AIBridge, MissingModelConfig, empty_usage_summary, safe_usage_summary  # noqa: F401 - re-exported for test patch hooks
from app.core.audio_engines import transcribe_audio_flexible
from app.core.editor_commands import EditorContext, plan_edits, try_local_edits
from app.core.intent_router import execute_control_command, match_control_command
from app.core.scheduler import schedule_manager, validate_schedule
from app.core.trace_distiller import get_execution_trace_by_id, get_recent_execution_traces
from app.core.workflow_planner import plan_workflow, try_local_home
from app.core.code_sync import python_to_steps, steps_to_python
from app.core.diagnostics import diagnose_workflow
from app.core.hotkey_manager import hotkey_manager
from app.core.rehearsal import preview_workflow
from app.core.runner import broadcaster, runner
from app.core.workspace_drafts import SaveDraft
from app.database import DraftConflict, db, utc_now_iso
from app.models import (
    RunRequest,
    ScheduleCreate,
    SingleStepTestRequest,
    Workflow,
    WorkflowCreate,
    WorkflowInput,
    WorkflowStep,
    WorkflowSettings,
    WorkflowUpdate,
    new_id,
)

router = APIRouter(prefix="/api/workflows", tags=["workflows"])
router.include_router(versions_router)


class RenderCodeRequest(BaseModel):
    steps: list[WorkflowStep] = Field(default_factory=list)


class SyncCodeRequest(BaseModel):
    code: str = ""
    existing_steps: list[WorkflowStep] = Field(default_factory=list)


@router.get("", response_model=list[Workflow])
def list_workflows():
    return db.list_workflows()


@router.get("/summaries")
def workflow_summaries():
    """List top-level counts without loading scripts, credentials or thumbnails."""
    return db.mobile_workflows()


@router.get("/assistant-models")
def assistant_models():
    config = db.get_global_config()
    return {"default": config.ai_model or "gpt-4o", "fast": (config.ai_fast_model or "").strip()}


@router.get("/traces/recent")
def list_recent_traces(limit: int = 8):
    """Return recent persisted execution traces that can be turned into repeatable tasks."""
    traces = get_recent_execution_traces(limit=max(1, min(20, int(limit or 8))))
    return [
        {
            "id": tr.get("id", ""),
            "goal": tr.get("goal", ""),
            "scope": tr.get("scope", "auto"),
            "url": tr.get("url", ""),
            "window_title": tr.get("window_title", ""),
            "success": bool(tr.get("success")),
            "summary": tr.get("summary", ""),
            "steps_used": int(tr.get("steps_used") or 0),
            "deterministic_steps": int(tr.get("deterministic_steps") or 0),
            "zero_ai": bool(tr.get("zero_ai", False)),
            "inputs": tr.get("inputs") or [],
            "variables": tr.get("variables") or {},
            "summary_steps": tr.get("summary_steps") or [],
            "created_at": tr.get("created_at", ""),
        }
        for tr in traces
    ]


class CreateWorkflowFromTraceRequest(BaseModel):
    trace_id: str = ""
    name: str = Field(default="", max_length=64)
    description: str = Field(default="", max_length=300)
    script_code: str = Field(default="", max_length=24000)
    steps: list[WorkflowStep] = Field(default_factory=list)
    inputs: list[dict[str, Any]] = Field(default_factory=list)
    variables: dict[str, Any] = Field(default_factory=dict)
    schedule_preset: Literal["none", "daily_9", "weekday_9", "hourly", "custom_cron"] = "none"
    cron_expr: str = ""
    auto_publish: bool = True


_SCHEDULE_PRESETS: dict[str, tuple[str, str, str | None, int | None]] = {
    "daily_9": ("每天 09:00", "cron", "0 9 * * *", None),
    "weekday_9": ("工作日 09:00", "cron", "0 9 * * 1-5", None),
    "hourly": ("每小时", "interval", None, 3600),
}


@router.post("/from-trace")
def create_workflow_from_trace(req: CreateWorkflowFromTraceRequest):
    """One-click turn an execution trace (or persist suggestion) into a saved, versioned, optionally scheduled task."""
    trace = get_execution_trace_by_id(req.trace_id) if req.trace_id.strip() else None
    if req.trace_id.strip() and trace is None and not req.script_code.strip() and not req.steps:
        raise HTTPException(404, "未找到对应的执行轨迹，请重新执行后再沉淀")

    script_code = req.script_code.strip() or str((trace or {}).get("distilled_python") or "").strip()
    steps = list(req.steps)
    if not steps and script_code:
        ok, parsed_steps, parse_err, _ = python_to_steps(script_code)
        if not ok:
            raise HTTPException(422, f"轨迹编译为步骤失败：{parse_err or '语法无效'}")
        steps = list(parsed_steps)
    if not steps:
        raise HTTPException(422, "没有可沉淀的操作步骤")
    if not script_code:
        script_code = steps_to_python(steps)

    raw_inputs = req.inputs if req.inputs else list((trace or {}).get("inputs") or [])
    wf_inputs: list[WorkflowInput] = []
    merged_vars: dict[str, Any] = dict((trace or {}).get("variables") or {})
    merged_vars.update(req.variables or {})
    for item in raw_inputs:
        if not isinstance(item, dict):
            continue
        key = str(item.get("name") or "").strip()
        if not key:
            continue
        default_val = merged_vars.get(key, item.get("default", ""))
        merged_vars[key] = default_val
        wf_inputs.append(
            WorkflowInput(
                key=key,
                type="string",
                required=bool(item.get("required", False)),
                default=default_val,
                desc=str(item.get("label") or item.get("description") or "")[:80],
            )
        )

    wf_name = req.name.strip() or str((trace or {}).get("goal") or "").strip()[:32] or "自动任务"
    zero_ai = bool((trace or {}).get("zero_ai", False)) or not any(s.type in ("ai_agent", "ai_ask", "ai_vision") for s in steps)
    det_steps = int((trace or {}).get("deterministic_steps") or len(steps))
    wf_desc = req.description.strip() or (
        f"已沉淀为 {det_steps} 步确定性任务（后续 0 费用复跑）" if zero_ai else f"由对话操作沉淀（共 {len(steps)} 步）"
    )

    wf = db.create_workflow(
        WorkflowCreate(
            name=wf_name,
            description=wf_desc,
            mode="steps",
            steps=steps,
            script_code=script_code,
            variables=merged_vars,
            inputs=wf_inputs,
        )
    )

    version_info = None
    if req.auto_publish:
        try:
            meta = db.list_workflow_versions(wf.id)
            version_info = db.publish_workflow(wf.id, meta["draft_revision"], note="由执行轨迹一键沉淀")
        except Exception:
            version_info = None

    schedule_obj = None
    if req.schedule_preset != "none":
        if req.schedule_preset == "custom_cron":
            cron_val = req.cron_expr.strip()
            if not cron_val:
                raise HTTPException(422, "请填写自定义定时 Cron 表达式")
            sch_create = ScheduleCreate(
                workflow_id=wf.id,
                version_id=version_info["id"] if version_info else None,
                name=f"{wf.name} · 自定义定时",
                enabled=True,
                trigger_type="cron",
                cron_expr=cron_val,
            )
        else:
            label, trig, cron_val, interval_val = _SCHEDULE_PRESETS[req.schedule_preset]
            sch_create = ScheduleCreate(
                workflow_id=wf.id,
                version_id=version_info["id"] if version_info else None,
                name=f"{wf.name} · {label}",
                enabled=True,
                trigger_type=trig,
                cron_expr=cron_val,
                interval_seconds=interval_val,
            )
        try:
            validate_schedule(sch_create)
            schedule_obj = db.create_schedule(sch_create)
            schedule_manager.sync_schedule(schedule_obj)
            schedule_obj.next_run_at = schedule_manager.get_next_run_time(schedule_obj.id)
        except Exception as exc:
            raise HTTPException(422, f"任务已保存，但定时规则无效：{exc}") from exc

    return {
        "workflow": wf,
        "version": version_info,
        "schedule": schedule_obj,
        "zero_ai": zero_ai,
        "deterministic_steps": det_steps,
    }


@router.get("/{workflow_id}", response_model=Workflow)
def get_workflow(workflow_id: str):
    wf = db.get_workflow(workflow_id)
    if not wf:
        raise HTTPException(status_code=404, detail="工作流不存在")
    return wf


@router.get("/{workflow_id}/preview")
def saved_workflow_preview(workflow_id: str):
    wf = get_workflow(workflow_id)
    return {"name": wf.name, "edit_revision": wf.edit_revision, "summary": preview_workflow(wf)["summary"]}


@router.get("/{workflow_id}/mobile-steps")
def mobile_steps(workflow_id: str, response: Response, version_id: str = ""):
    """Load a single outline on demand, without workflow credentials or recorder images."""
    response.headers["Cache-Control"] = "private, no-store"
    binding = {}
    if version_id:
        try:
            bundle, number = db.get_workflow_release(workflow_id, version_id)
            wf = bundle[workflow_id]
            binding = {"version_id": version_id, "version_number": number}
        except (KeyError, ValueError) as exc:
            raise HTTPException(404, "找不到对应的发布版本") from exc
    else:
        wf = get_workflow(workflow_id)

    def outline(step: WorkflowStep):
        # Only the number of Python lines is displayed. Raw scripts, HTTP
        # payloads and subflow arguments are unnecessary for a step preview.
        params = {k: v for k, v in step.params.items()
                  if k not in {"code", "script", "headers", "body", "variables", "items_text"}}
        if version_id:
            # A historic version may still hold values that were removed from the live draft.
            params = {}
        if step.type == "python_script":
            params["line_count"] = str(step.params.get("code") or "").count("\n") + 1
        return {
            **step.model_dump(exclude={"thumbnail", "children", "else_children", "params"}),
            "params": params,
            "children": [outline(child) for child in step.children],
            "else_children": [outline(child) for child in step.else_children],
        }

    return {"id": wf.id, "name": wf.name, "description": wf.description, "mode": wf.mode,
            "steps": [outline(step) for step in wf.steps], **binding}


@router.post("", response_model=Workflow)
def create_workflow(data: WorkflowCreate):
    # Keep steps and script_code unified as two synchronized views of the same workflow!
    if data.steps and not (data.script_code or "").strip():
        data.script_code = steps_to_python(data.steps)
    elif not data.steps and (data.script_code or "").strip():
        ok, parsed, _, _ = python_to_steps(data.script_code, [])
        if ok and parsed:
            data.steps = parsed
    wf = db.create_workflow(data)
    if wf.hotkey:
        hotkey_manager.reload()
    return wf


@router.put("/{workflow_id}", response_model=Workflow)
def update_workflow(workflow_id: str, data: WorkflowUpdate):
    # Ensure unified steps <-> script_code consistency on save
    if data.steps is not None and (data.script_code is None or not data.script_code.strip()):
        data.script_code = steps_to_python(data.steps)
    with version_errors():
        wf = db.update_workflow(workflow_id, data)
    if not wf:
        raise HTTPException(status_code=404, detail="工作流不存在")
    if data.hotkey is not None:
        hotkey_manager.reload()
    return wf


class HomeTurn(BaseModel):
    user: str = Field(max_length=500)
    assistant: str = Field(max_length=500)


class PlanRequest(BaseModel):
    history: list[HomeTurn] = Field(default_factory=list, max_length=4)
    home: bool = False
    editor: EditorContext | None = None
    prompt: str = Field(min_length=1, max_length=1600)
    draft: list = Field(default_factory=list, max_length=40)


@router.post("/plan")
def generate_draft(req: PlanRequest):
    """Preview only. The existing workflow save/run endpoints remain separate."""
    if not req.prompt.strip():
        raise HTTPException(422, "请描述要完成的任务")

    bridge: AIBridge | None = None

    def ask(prompt: str, **options):
        nonlocal bridge
        if bridge is None:
            bridge = AIBridge()
        return bridge.ask(prompt, **options)

    try:
        if req.editor is not None:
            if req.draft:
                raise ValueError("编辑操作和生成草稿不能混用")
            res = plan_edits(req.prompt.strip(), req.editor, ask)
        else:
            res = plan_workflow(req.prompt.strip(), req.draft, ask, home=req.home,
                                history=[turn.model_dump() for turn in req.history])
        if isinstance(res, dict):
            res["usage"] = safe_usage_summary(bridge)
        return res
    except MissingModelConfig as exc:
        raise HTTPException(409, "请先在系统设置中配置 AI 模型，或尝试本地指令。") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, "无法生成草稿，请检查电脑端 AI 配置、模型兼容性和网络") from exc


def _is_saved_preview(prompt: str) -> bool:
    if " ".join(prompt.lower().split()).rstrip(".?!") == "preview current workflow":
        return True
    return bool(re.fullmatch(
        r"(?:请)?(?:帮我)?(?:静态)?(?:预演|试跑)(?:一下)?(?:(?:当前|这个|此|本)?(?:流程|工作流))?[。！!？?]?",
        "".join(prompt.split()),
    ))


class ArchitectRequest(BaseModel):
    draft_mode: bool = False
    model_role: Literal["default", "fast"] = "default"
    stream: bool = False
    relay_stream: bool = False
    prompt: str = Field(min_length=1, max_length=2000)
    history: list[HomeTurn] = Field(default_factory=list, max_length=6)
    home: bool = False
    editor: EditorContext | None = None
    existing_workflow_id: str = ""
    existing_workflow_name: str = ""
    existing_script_code: str = Field(default="", max_length=12000)
    selected_step_hint: str = ""
    allow_mutations: bool = True

    @field_validator("existing_script_code", mode="before")
    @classmethod
    def discard_unused_preview_script(cls, value, info: ValidationInfo):
        # The editor includes the raw draft even for local commands. A large
        # draft should not block a saved-version preview or reach the model.
        return "" if _is_saved_preview(info.data.get("prompt", "")) else value


@router.post("/architect")
async def architect_workspace(req: ArchitectRequest):
    """Unified IDE-style AI Assistant: handles instant local commands, context-bound edits, sub-workflows, tables, and schedules."""
    return await chat_response(lambda stream: _architect_workspace(req, stream), req.stream, req.relay_stream)


@router.post("/architect/poll")
async def poll_architect(req: ChatPoll):
    return await poll_chat(req)


@router.post("/save-draft")
def save_draft(req: SaveDraft):
    """Explicit create-only save. No run, scheduling, webhook invocation or hotkey registration."""
    try:
        result = db.save_workspace_draft(
            req.table_draft.to_create() if req.table_draft else None,
            req.workflow.to_create() if req.workflow else None,
        )
    except DraftConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, "草稿与现有数据冲突，请核对后重试") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if result["table"]:
        broadcaster.emit("pool_updated", {"pool_id": result["table"]["id"], "name": result["table"]["name"]})
    return result


def _architect_workspace(req: ArchitectRequest, stream):
    prompt = req.prompt.strip()
    if not prompt:
        raise HTTPException(422, "请描述需要执行或搭建的内容")
    try:
        empty_artifacts = {
            "created_tables": [], "updated_tables": [], "created_workflows": [],
            "created_schedules": [], "updated_schedules": [], "planned_schedules": [],
        }
        zero_usage = empty_usage_summary()
        allow_mutations = req.allow_mutations and not req.draft_mode
        ctrl_cmd = match_control_command(prompt)
        if ctrl_cmd is not None:
            ctrl_res = (execute_control_command(ctrl_cmd) if allow_mutations else
                        {"reply": "未操作任何任务。请在运行卡片上控制当前任务，F12 可紧急停止全部任务。"})
            return {
                "reply": ctrl_res["reply"],
                "source": "local",
                "workflow": None,
                "artifacts": empty_artifacts,
                "tool_trace": [],
                "usage": zero_usage,
            }
        if _is_saved_preview(prompt):
            workflow_id = req.existing_workflow_id.strip()
            saved = db.get_workflow(workflow_id) if workflow_id else None
            preview = preview_workflow(saved) if saved else None
            reply = (
                "本次仅检查已保存版本，不含未保存的修改。" + preview["summary"]
                if preview else "请先在流程编辑器打开已保存的流程，再输入「预演当前流程」。本次未运行流程。"
            )
            return {
                "reply": reply, "source": "local", "preview": preview,
                "workflow": None, "artifacts": empty_artifacts, "tool_trace": [], "usage": zero_usage,
            }
        if req.editor is not None:
            local_edit = try_local_edits(prompt, req.editor)
            if local_edit is not None:
                return {
                    "reply": "",
                    "source": "local",
                    "commands": local_edit["commands"],
                    "workflow": None,
                    "artifacts": empty_artifacts,
                    "tool_trace": [],
                    "usage": zero_usage,
                }
        if req.draft_mode:
            from app.core.desktop_draft import desktop_draft
            proposed = desktop_draft(prompt, req.model_role)
            if proposed is not None:
                return proposed
        if req.home:
            local_home = try_local_home(prompt)
            if local_home is not None:
                if "reply" in local_home:
                    return {"reply": local_home["reply"], "source": "local", "workflow": None, "artifacts": empty_artifacts, "tool_trace": [], "usage": zero_usage}
                if "run_name" in local_home:
                    return {"reply": "", "source": "local", "run_name": local_home["run_name"], "workflow": None, "artifacts": empty_artifacts, "tool_trace": [], "usage": zero_usage}
                if "steps" in local_home:
                    return {
                        "reply": "已按本地规则快速生成流程草稿。",
                        "source": "local",
                        "workflow": {
                            "name": local_home["name"],
                            "description": "",
                            "apply_mode": "create_new",
                            "steps": [s.model_dump() for s in local_home["steps"]],
                            "script_code": steps_to_python(local_home["steps"]),
                        },
                        "artifacts": empty_artifacts,
                        "tool_trace": [],
                        "usage": zero_usage,
                    }

        model = ""
        if req.model_role == "fast":
            model = (db.get_global_config().ai_fast_model or "").strip()
            if not model:
                raise ValueError("未配置快速模型，请切换到默认模型")
        return run_architect(
            prompt,
            ask_bridge=AIBridge(model=model, stream=stream) if stream or model else None,
            history=[turn.model_dump() for turn in req.history],
            existing_workflow_id=req.existing_workflow_id,
            existing_workflow_name=req.existing_workflow_name,
            existing_script_code=req.existing_script_code,
            selected_step_hint=req.selected_step_hint,
            allow_mutations=allow_mutations,
            draft_mode=req.draft_mode,
        )
    except MissingModelConfig as exc:
        raise HTTPException(409, "请先在系统设置中配置 AI 模型后再使用智能助手。") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"AI 助手响应失败，请检查模型配置与网络：{str(exc)[:180]}") from exc


class AbstractWorkflowRequest(BaseModel):
    workflow_id: str = ""
    workflow_name: str = ""
    steps: list[WorkflowStep] = Field(default_factory=list)
    hint: str = Field(default="", max_length=1000)
    allow_mutations: bool = True


@router.post("/abstract")
def abstract_workflow_endpoint(req: AbstractWorkflowRequest):
    """Clean raw recorded steps and ask AI to parameterize constants into multidimensional tables & sub-workflows."""
    steps = req.steps
    wf_name = req.workflow_name
    if not steps and req.workflow_id:
        wf = db.get_workflow(req.workflow_id)
        if not wf:
            raise HTTPException(404, "工作流不存在")
        steps = wf.steps
        wf_name = wf_name or wf.name
    try:
        return abstract_workflow_with_ai(
            steps,
            workflow_name=wf_name,
            hint=req.hint,
            allow_mutations=req.allow_mutations,
        )
    except MissingModelConfig as exc:
        raise HTTPException(409, "请先在系统设置中配置 AI 模型后再使用智能抽象优化。") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"AI 抽象优化失败：{str(exc)[:180]}") from exc


@router.post("/transcribe")
async def transcribe_voice_command(file: UploadFile = File(...)):
    """Transcribe uploaded voice audio into text for the unified AI assistant."""
    raw = await file.read(12 * 1024 * 1024 + 1)
    if len(raw) > 12 * 1024 * 1024:
        raise HTTPException(413, "语音文件不能超过 12MB")
    try:
        text = transcribe_audio_flexible(
            raw,
            filename=file.filename or "voice.webm",
            mime_type=file.content_type or "audio/webm",
        )
        return {"text": text}
    except MissingModelConfig as exc:
        raise HTTPException(409, "请先在系统设置中配置支持语音转写的 AI 模型。") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"语音转写失败：{str(exc)[:180]}") from exc


@router.post("/render-code")
def render_steps_as_code(req: RenderCodeRequest):
    """Live Steps -> Python translation (same unified workflow entity)."""
    return {"code": steps_to_python(req.steps)}


@router.post("/sync-code")
def sync_code_to_steps(req: SyncCodeRequest):
    """Live Python -> Steps reverse translation (AST-based, zero data loss)."""
    ok, steps, err, lineno = python_to_steps(req.code, req.existing_steps)
    return {
        "ok": ok,
        "steps": [s.model_dump() for s in steps],
        "error": err,
        "line": lineno,
    }


@router.delete("/{workflow_id}")
def delete_workflow(workflow_id: str):
    if not db.delete_workflow(workflow_id):
        raise HTTPException(status_code=404, detail="工作流不存在")
    hotkey_manager.reload()
    return {"ok": True}


@router.get("/{workflow_id}/export")
def export_workflow(workflow_id: str):
    wf = db.get_workflow(workflow_id)
    if not wf:
        raise HTTPException(status_code=404, detail="工作流不存在")
    return {
        "schema": "runfold.workflow",
        "schema_version": 1,
        "exported_at": utc_now_iso(),
        "app_version": APP_VERSION,
        "workflow": {
            "name": wf.name,
            "description": wf.description,
            "category": wf.category,
            "tags": wf.tags,
            "mode": wf.mode,
            "steps": [s.model_dump(mode="json") for s in wf.steps],
            "script_code": wf.script_code,
            "variables": wf.variables,
            "inputs": [i.model_dump(mode="json") for i in wf.inputs],
            "outputs": [o.model_dump(mode="json") for o in wf.outputs],
            "settings": wf.settings.model_dump(mode="json"),
        },
    }


_IMPORT_WORKFLOW_FIELDS = frozenset({
    "name", "description", "category", "tags", "mode", "steps", "script_code",
    "variables", "inputs", "outputs", "settings",
})


@router.post("/import", response_model=Workflow)
def import_workflow(payload: dict[str, Any]):
    source = payload.get("workflow") if isinstance(payload.get("workflow"), dict) else payload
    if not isinstance(source, dict):
        raise HTTPException(status_code=422, detail="无效的流程导出文件")
    fields = {key: value for key, value in source.items() if key in _IMPORT_WORKFLOW_FIELDS}
    raw_name = str(fields.get("name") or "").strip()
    if not raw_name:
        raise HTTPException(status_code=422, detail="流程名称不能为空")
    raw_steps = fields.get("steps")
    if isinstance(raw_steps, list) and len(raw_steps) > 2000:
        raise HTTPException(status_code=422, detail="流程步骤数量过多")
    try:
        data = WorkflowCreate.model_validate({**fields, "name": raw_name[:64], "hotkey": None})
    except ValidationError as exc:
        first = exc.errors()[0] if exc.errors() else {}
        raise HTTPException(status_code=422, detail=f"流程格式无效: {first.get('msg', '')}") from exc
    existing = {wf.name for wf in db.list_workflows()}
    name = data.name
    if name in existing:
        base = name[:56]
        idx = 1
        while True:
            suffix = " (导入)" if idx == 1 else f" (导入 {idx})"
            candidate = (base + suffix)[:64]
            if candidate not in existing:
                name = candidate
                break
            idx += 1
    return create_workflow(data.model_copy(update={"name": name, "hotkey": None}))


@router.post("/{workflow_id}/duplicate", response_model=Workflow)
def duplicate_workflow(workflow_id: str):
    orig = db.get_workflow(workflow_id)
    if not orig:
        raise HTTPException(status_code=404, detail="工作流不存在")
    copy_data = WorkflowCreate(
        name=f"{orig.name} (副本)",
        description=orig.description,
        category=orig.category,
        tags=orig.tags,
        mode=orig.mode,
        steps=orig.steps,
        script_code=orig.script_code,
        variables=orig.variables,
        inputs=orig.inputs,
        outputs=orig.outputs,
        settings=orig.settings,
        hotkey=None,
    )
    return db.create_workflow(copy_data)


class DesktopOnceRequest(BaseModel):
    goal: str = Field(min_length=1, max_length=500)
    model_role: Literal["default", "fast"] = "default"
    companion_hud: bool = False
    model_config = {"extra": "forbid"}


@router.post("/desktop-once", dependencies=[Depends(local_only)])
def run_desktop_once(req: DesktopOnceRequest):
    """Rebuild the reviewed desktop action locally. Never accept executable steps or scripts."""
    from app.core.desktop_draft import desktop_draft
    try:
        proposal = desktop_draft("操作电脑，" + req.goal, req.model_role)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if not proposal or proposal["workflow"]["description"] != req.goal:
        raise HTTPException(422, "请核对本次桌面任务的目标")
    draft = proposal["workflow"]
    now = utc_now_iso()
    workflow = Workflow(
        id=new_id("once"), name=draft["name"], description=req.goal, steps=draft["steps"],
        webhook_token="", created_at=now, updated_at=now,
        settings=WorkflowSettings(show_hud=not req.companion_hud, screenshot_on_error=False,
                                  concurrency_mode="exclusive_desktop", on_conflict="skip"),
    )
    return {"run_id": runner.start_workflow_async(workflow)}


@router.post("/{workflow_id}/run")
def run_workflow(workflow_id: str, req: RunRequest = RunRequest()):
    wf = get_workflow(workflow_id)
    if req.expected_edit_revision is not None and wf.edit_revision != req.expected_edit_revision:
        raise HTTPException(409, "流程在预览后发生变化，请重新预览并确认")
    if req.companion_hud and req.expected_edit_revision and not req.debug_mode:
        # The native capsule owns progress and stop controls for this launch.
        # Do not write the override back to the saved workflow or its versions.
        wf = wf.model_copy(update={"settings": wf.settings.model_copy(update={"show_hud": False})})
    run_id = runner.start_workflow_async(
        wf,
        override_vars=req.variables,
        step_ids=req.step_ids,
        trigger_type=req.trigger_type,
        debug_mode=req.debug_mode,
        pause_on_error=req.pause_on_error,
        start_from_step_id=req.start_from_step_id,
        stop_after_step_id=req.stop_after_step_id,
        then_record=req.then_record,
        record_options=req.record_options,
        priority=req.priority,
        on_conflict=req.on_conflict,
    )
    run_rec = db.get_run_status(run_id)
    st = run_rec["status"] if run_rec else "running"
    return {
        "run_id": run_id,
        "workflow_id": workflow_id,
        "status": st,
        "queued": st == "queued",
        "queue": runner.queue_snapshot(),
    }


@router.post("/{workflow_id}/to-python")
def convert_to_python(workflow_id: str):
    wf = get_workflow(workflow_id)
    code = steps_to_python(wf.steps)
    return {"code": code}


@router.post("/test-step")
def test_single_step(req: SingleStepTestRequest):
    return runner.test_single_step(req.step, req.variables, req.settings)


@router.post("/diagnose")
def diagnose_draft_workflow(data: WorkflowCreate, workflow_id: str = ""):
    return diagnose_workflow(data, workflow_id=workflow_id)


@router.get("/{workflow_id}/diagnose")
def diagnose_saved_workflow(workflow_id: str):
    wf = get_workflow(workflow_id)
    return diagnose_workflow(wf, workflow_id=wf.id)


@router.get("/{workflow_id}/metrics")
def get_workflow_metrics(workflow_id: str, limit: int = 500):
    if not db.workflow_exists(workflow_id):
        raise HTTPException(status_code=404, detail="工作流不存在")
    return db.get_workflow_metrics_summary(workflow_id, limit_rows=limit)


class OptimizeWorkflowRequest(BaseModel):
    hint: str = ""
    allow_ai_rewrite: bool = True


@router.post("/{workflow_id}/optimize")
def optimize_workflow_endpoint(workflow_id: str, req: OptimizeWorkflowRequest = OptimizeWorkflowRequest()):
    """Run quantitative runtime diagnosis and optionally ask AI to harden bottlenecks."""
    from app.core.ai_optimizer import optimize_workflow_with_metrics

    wf = get_workflow(workflow_id)
    return optimize_workflow_with_metrics(
        workflow_id=workflow_id,
        workflow_name=wf.name,
        steps=wf.steps,
        hint=req.hint,
        allow_ai_rewrite=req.allow_ai_rewrite,
    )
