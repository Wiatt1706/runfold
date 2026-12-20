"""Unified Streaming Copilot, Multi-Engine Audio Switcher, and Safety Gate REST API."""
from __future__ import annotations

import threading
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.local import local_only
from app.core.audio_engines import list_audio_engines, synthesize_speech_flexible
from app.core.runner import runner
from app.core.streaming_copilot import IncrementalClauseSegmenter, copilot_hub
from app.database import db
from app.engine.action_contract import safety_gate_broker

router = APIRouter(prefix="/api/copilot", tags=["copilot"])

_SEG_LOCK = threading.Lock()
_SESSION_SEGMENTERS: dict[str, IncrementalClauseSegmenter] = {}


def _get_segmenter(session_id: str) -> IncrementalClauseSegmenter:
    key = (session_id or "default").strip()[:64] or "default"
    with _SEG_LOCK:
        seg = _SESSION_SEGMENTERS.get(key)
        if seg is None:
            if len(_SESSION_SEGMENTERS) >= 32:
                _SESSION_SEGMENTERS.pop(next(iter(_SESSION_SEGMENTERS)))
            seg = IncrementalClauseSegmenter()
            _SESSION_SEGMENTERS[key] = seg
        return seg


class StreamSpeechRequest(BaseModel):
    text: str = Field(default="", max_length=2000)
    is_final: bool = False
    session_id: str = Field(default="default", max_length=64)
    reset: bool = False


class SafetyResolveRequest(BaseModel):
    approved: bool
    ticket_id: str = Field(default="", max_length=64)


class AudioEngineUpdateRequest(BaseModel):
    engine: Optional[
        Literal[
            "pragmatic",
            "hybrid_stream",
            "modular_stream",
            "openai_realtime",
            "gemini_live",
            "local_private",
        ]
    ] = None
    asr_provider: Optional[Literal["inherit", "browser", "openai_compatible", "local_sherpa"]] = None
    asr_base_url: Optional[str] = None
    asr_model: Optional[str] = None
    tts_provider: Optional[Literal["browser", "system_sapi", "openai_tts", "muted"]] = None
    tts_voice: Optional[str] = None
    speculative_clauses: Optional[bool] = None
    zero_focus: Optional[bool] = None


@router.get("/status")
def get_copilot_status():
    return {
        **copilot_hub.snapshot(),
        "audio": list_audio_engines(),
        "double_esc_kill_switch": True,
    }


@router.get("/audio-engines")
def get_audio_engines():
    return list_audio_engines()


@router.put("/audio-engines", dependencies=[Depends(local_only)])
def update_audio_engines(req: AudioEngineUpdateRequest):
    cfg = db.get_global_config()
    updates: dict[str, object] = {}
    if req.engine is not None:
        updates["ai_realtime_provider"] = req.engine
    if req.asr_provider is not None:
        updates["audio_asr_provider"] = req.asr_provider
    if req.asr_base_url is not None:
        updates["audio_asr_base_url"] = req.asr_base_url.strip()
    if req.asr_model is not None:
        updates["audio_asr_model"] = req.asr_model.strip() or "whisper-1"
    if req.tts_provider is not None:
        updates["audio_tts_provider"] = req.tts_provider
    if req.tts_voice is not None:
        updates["audio_tts_voice"] = req.tts_voice.strip() or "alloy"
    if req.speculative_clauses is not None:
        updates["copilot_speculative"] = bool(req.speculative_clauses)
    if req.zero_focus is not None:
        updates["copilot_zero_focus"] = bool(req.zero_focus)
    saved = db.save_global_config(cfg.model_copy(update=updates)) if updates else cfg
    return list_audio_engines(saved)


@router.post("/stream-speech", dependencies=[Depends(local_only)])
def stream_speech_clause(req: StreamSpeechRequest):
    """Feed interim or final speech into the mid-sentence clause dispatcher ('话没说完就开工')."""
    seg = _get_segmenter(req.session_id)
    if req.reset:
        seg.reset()
        if not req.text.strip():
            return {"committed": [], "dispatched": [], "status": copilot_hub.snapshot()}

    cfg = db.get_global_config()
    speculative = bool(getattr(cfg, "copilot_speculative", True))
    if not req.is_final and not speculative:
        return {"committed": [], "dispatched": [], "status": copilot_hub.snapshot()}

    clauses = seg.feed_final(req.text) if req.is_final else seg.feed_partial(req.text)
    dispatched = [
        copilot_hub.dispatch_clause(clause, is_partial=not req.is_final)
        for clause in clauses
    ]
    replies = [str(d.get("reply") or "") for d in dispatched if d.get("reply")]
    tts = synthesize_speech_flexible(" ".join(replies), cfg=cfg) if (req.is_final and replies) else None
    return {
        "committed": clauses,
        "dispatched": dispatched,
        "reply": " ".join(replies),
        "tts": tts,
        "status": copilot_hub.snapshot(),
    }


@router.post("/safety-gate/resolve", dependencies=[Depends(local_only)])
def resolve_safety_gate(req: SafetyResolveRequest):
    resolved = safety_gate_broker.resolve(
        approved=req.approved,
        ticket_id=req.ticket_id,
        source="companion_ui",
    )
    if resolved is None:
        raise HTTPException(404, "当前没有待确认的敏感操作或该请求已超时。")
    return {"ok": True, "ticket": resolved}


@router.post("/abort", dependencies=[Depends(local_only)])
def abort_copilot():
    stopped_copilot = copilot_hub.abort_all(reason="double_esc")
    stopped_runner = runner.stop_all()
    return {
        "ok": True,
        "stopped_copilot": stopped_copilot,
        "stopped_runner": stopped_runner,
    }
