"""Published workflow metadata, comparison, explicit restoration and manual runs."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from app.core.ai_optimizer import build_quantitative_diagnosis
from app.core.runner import runner
from app.core.code_sync import steps_to_python
from app.core.workflow_proposals import CustomScriptError, suggest_with_usage
from app.database import db
from app.models import Workflow
from app.storage.workflow_versions import VersionConflict

router = APIRouter(prefix="/{workflow_id}")


class RevisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: str = Field(min_length=1, max_length=64)


class PublishRequest(RevisionRequest):
    note: str = Field(default="", max_length=240)


class VersionRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    variables: dict[str, Any] = Field(default_factory=dict)


@contextmanager
def version_errors():
    try:
        yield
    except KeyError as exc:
        raise HTTPException(404, "工作流不存在") from exc
    except VersionConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/versions")
def list_versions(workflow_id: str, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    with version_errors():
        return db.list_workflow_versions(workflow_id)


@router.post("/versions")
def publish_version(workflow_id: str, data: PublishRequest):
    with version_errors():
        return db.publish_workflow(workflow_id, data.expected_revision, data.note)


@router.get("/versions/{version_id}/performance")
def version_performance(workflow_id: str, version_id: str, response: Response,
                        baseline_id: str = Query("", max_length=128), limit: int = Query(50, ge=1, le=200)):
    response.headers["Cache-Control"] = "private, no-store"
    with version_errors():
        return db.version_performance(workflow_id, version_id, baseline_id, limit)


@router.get("/versions/{version_id}/diff")
def compare_version(workflow_id: str, version_id: str, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    with version_errors():
        return db.compare_workflow_version(workflow_id, version_id)


@router.post("/versions/{version_id}/restore", response_model=Workflow)
def restore_version(workflow_id: str, version_id: str, data: RevisionRequest):
    with version_errors():
        return db.restore_workflow_version(workflow_id, version_id, data.expected_revision)


@router.post("/versions/{version_id}/run")
def run_version(workflow_id: str, version_id: str, data: VersionRunRequest = VersionRunRequest()):
    with version_errors():
        bundle = db.get_workflow_bundle(workflow_id, version_id)
        run_id = runner.start_workflow_async(
            bundle[workflow_id], override_vars=data.variables, trigger_type="manual",
            version_id=version_id, frozen_workflows=bundle,
        )
        run = db.get_run_status(run_id)
        if run is None:
            raise VersionConflict("运行记录已清理，请先核对执行状态")
        return {"workflow_id": workflow_id, "run_id": run_id, "status": run["status"],
                "queued": run["status"] == "queued", "version_id": version_id,
                "version_number": run["version_number"]}


class ProposalRequest(RevisionRequest):
    kind: Literal["optimize", "abstract"]


class ApplyProposalRequest(RevisionRequest):
    token: str = Field(min_length=1, max_length=64_000)


@router.post("/proposals")
def propose_changes(workflow_id: str, data: ProposalRequest, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    with version_errors():
        wf, version_id = db.proposal_source(workflow_id, data.expected_revision)
        report = None
        if data.kind == "optimize":
            report = build_quantitative_diagnosis(workflow_id, wf.steps, version_id=version_id)
        try:
            reply, edits, usage = suggest_with_usage(wf, data.kind, report)
        except CustomScriptError:
            raise
        except Exception as exc:
            raise HTTPException(502, "无法生成修改建议，草稿未改变，请检查模型连接") from exc
        proposal = db.preview_edits(workflow_id, data.expected_revision, edits, render_code=steps_to_python)
        return {
            "reply": reply,
            "proposal": proposal,
            "usage": usage,
            **({"report": report} if report is not None else {}),
        }


@router.post("/proposals/apply", response_model=Workflow)
def apply_changes(workflow_id: str, data: ApplyProposalRequest):
    with version_errors():
        return db.apply_workflow_proposal(workflow_id, data.expected_revision, data.token, render_code=steps_to_python)
