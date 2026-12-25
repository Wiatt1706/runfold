from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException

from app.config import BUNDLE_DIR, IS_FROZEN
from app.database import db
from app.models import DataPoolCreate, WorkflowCreate, WorkflowSettings, WorkflowStep

router = APIRouter(prefix="/api/blueprints", tags=["blueprints"])


def _load_blueprints() -> list[dict[str, Any]]:
    candidates = [Path(__file__).resolve().parent.parent / "data" / "blueprints.json"]
    if IS_FROZEN:
        candidates.insert(0, BUNDLE_DIR / "app" / "data" / "blueprints.json")
    for path in candidates:
        if path.is_file():
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                return raw
    return []


STANDARD_BLUEPRINTS: list[dict[str, Any]] = _load_blueprints()


def _ensure_pool(cp: dict[str, Any]) -> tuple[bool, str]:
    pool_name = cp["name"]
    existing_pool = db.get_pool(pool_name, include_items=False)
    if existing_pool:
        return False, pool_name
    db.create_pool(
        DataPoolCreate(
            name=pool_name,
            description=cp.get("description", ""),
            mode=cp.get("mode", "consume_once"),
            initial_items=cp.get("items") or [],
        )
    )
    return True, pool_name


def _install_one(bp: dict[str, Any]) -> dict[str, Any]:
    pool_created = False
    pool_name = ""
    cp = bp.get("companion_pool")
    if cp:
        pool_created, pool_name = _ensure_pool(cp)
    for ep in bp.get("extra_pools") or []:
        _ensure_pool(ep)

    wf_spec = bp["workflow"]
    wf_create = WorkflowCreate(
        name=wf_spec["name"],
        description=wf_spec.get("description", ""),
        category=wf_spec.get("category", "标准案例"),
        tags=wf_spec.get("tags", []),
        mode=wf_spec.get("mode", "steps"),
        steps=[WorkflowStep(**s) for s in (wf_spec.get("steps") or [])],
        script_code=wf_spec.get("script_code", ""),
        variables=wf_spec.get("variables") or {},
        settings=WorkflowSettings(**(wf_spec.get("settings") or {})),
    )
    created = db.create_workflow(wf_create)
    return {
        "workflow": created.model_dump(),
        "pool_created": pool_created,
        "pool_name": pool_name,
    }


@router.get("")
def list_blueprints():
    return STANDARD_BLUEPRINTS


@router.post("/install-all")
def install_all_blueprints():
    existing_names = {w.name for w in db.list_workflows()}
    installed = []
    skipped = []
    for bp in STANDARD_BLUEPRINTS:
        if bp["workflow"]["name"] in existing_names:
            skipped.append(bp["workflow"]["name"])
            continue
        installed.append(_install_one(bp))
    return {"installed": installed, "skipped": skipped, "count": len(installed)}


@router.post("/{blueprint_id}/install")
def install_blueprint(blueprint_id: str):
    bp = next((b for b in STANDARD_BLUEPRINTS if b["id"] == blueprint_id), None)
    if not bp:
        raise HTTPException(status_code=404, detail="标准案例不存在")
    return _install_one(bp)
