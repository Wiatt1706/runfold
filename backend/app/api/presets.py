from __future__ import annotations
from fastapi import APIRouter, HTTPException

from app.database import db
from app.models import ParamPreset, ParamPresetCreate

router = APIRouter(prefix="/api/param-presets", tags=["param-presets"])


@router.get("", response_model=list[ParamPreset])
def list_param_presets(target_workflow_id: str = ""):
    """列出传参预设；指定 target_workflow_id 时同时返回通用预设（target 为空的）。"""
    return db.list_param_presets(target_workflow_id or None)


@router.post("", response_model=ParamPreset)
def create_param_preset(data: ParamPresetCreate):
    if not data.name.strip():
        raise HTTPException(status_code=400, detail="预设名称不能为空")
    return db.create_param_preset(data)


@router.delete("/{preset_id}")
def delete_param_preset(preset_id: str):
    if not db.delete_param_preset(preset_id):
        raise HTTPException(status_code=404, detail="预设不存在")
    return {"ok": True}
