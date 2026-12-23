"""Continuous Jarvis voice & multimodal WebSocket endpoint (`/ws/voice`)."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Any, Optional

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.api.local import is_remote_peer, same_origin_headers
from app.core.live_session import (
    RealtimeBridgeConfig,
    create_live_session,
    match_voice_control_command,
)
from app.core.runner import runner
from app.core.streaming_copilot import copilot_hub
from app.database import db
from app.engine.action_contract import safety_gate_broker

logger = logging.getLogger(__name__)
router = APIRouter(tags=["voice"])


def _is_remote_ws(websocket: WebSocket) -> tuple[bool, bool]:
    client_host = websocket.client.host if websocket.client else "127.0.0.1"
    is_proxied = any(
        websocket.headers.get(h)
        for h in ("cf-connecting-ip", "x-forwarded-for", "forwarded", "x-runfold-relayed")
    )
    return is_remote_peer(client_host, websocket.headers), is_proxied


def _is_voice_ws_authorized(websocket: WebSocket) -> tuple[bool, bool]:
    """Enforce same-origin locally and PIN remotely for computer-control voice sessions."""
    is_remote, _is_proxied = _is_remote_ws(websocket)
    if not is_remote:
        return same_origin_headers(websocket.headers), False
    pin = (db.get_global_config().mobile_pin or "").strip()
    provided = (
        websocket.query_params.get("pin")
        or websocket.headers.get("X-AutoForge-Pin")
        or ""
    ).strip()
    if not pin or provided != pin:
        return False, True
    return True, True


@router.websocket("/ws/voice")
async def ws_voice(websocket: WebSocket):
    authorized, is_remote = _is_voice_ws_authorized(websocket)
    if not authorized:
        await websocket.close(code=4401)
        return

    await websocket.accept()
    gcfg = db.get_global_config()
    mode_param = (websocket.query_params.get("mode") or "").strip()
    mode = mode_param or (getattr(gcfg, "ai_realtime_provider", "") or "pragmatic").strip()
    model_param = (websocket.query_params.get("model") or getattr(gcfg, "ai_realtime_model", "") or "").strip()
    raw_fps = websocket.query_params.get("fps")
    fps = int(raw_fps) if (raw_fps and raw_fps.isdigit()) else int(getattr(gcfg, "ai_realtime_fps", 0) or 0)
    session = create_live_session(
        RealtimeBridgeConfig(provider=mode, model=model_param, send_screen_fps=fps)
    )
    send_lock = asyncio.Lock()
    active_task: Optional[asyncio.Task[Any]] = None
    native_listener: Any = None
    native_poll_task: Optional[asyncio.Task[Any]] = None

    async def send_event(payload: dict[str, Any]) -> None:
        async with send_lock:
            await websocket.send_json(payload)

    async def run_and_emit(coro_factory: Any) -> None:
        nonlocal active_task
        if active_task is not None and not active_task.done():
            active_task.cancel()
            try:
                await active_task
            except BaseException:
                pass

        async def _runner() -> None:
            try:
                events = await coro_factory()
                for evt in events:
                    await send_event(evt)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Voice session task error")
                await send_event({
                    "type": "error",
                    "code": "session_error",
                    "message": str(exc)[:180],
                })

        active_task = asyncio.create_task(_runner())

    async def handle_vad_events(events: list[dict[str, Any]]) -> None:
        for ev in events:
            ev_type = ev.get("type")
            if ev_type == "speech_start":
                await send_event({"type": "speech_start", "rms": float(ev.get("rms") or 0.0)})
            elif ev_type == "utterance":
                wav_bytes = bytes(ev.get("wav_bytes") or b"")
                dur = int(ev.get("duration_ms") or 0)
                await send_event({
                    "type": "processing",
                    "stage": "transcribe",
                    "duration_ms": dur,
                })
                await run_and_emit(
                    lambda wb=wav_bytes, d=dur: session.process_utterance_wav(wb, duration_ms=d)
                )
            elif ev_type == "partial_transcript":
                await send_event({"type": "partial_transcript", "text": str(ev.get("text") or "")})
            elif ev_type == "control":
                if ev.get("action") == "stop" and active_task is not None and not active_task.done():
                    active_task.cancel()
                await send_event(ev)
            elif ev_type == "error":
                await send_event({"type": "error", "message": str(ev.get("message") or "VAD error")})

    async def poll_native_listener() -> None:
        assert native_listener is not None
        while native_listener is not None and native_listener.is_running():
            ev = native_listener.poll_event()
            if ev is not None:
                await handle_vad_events([ev])
                continue
            await asyncio.sleep(0.03)

    await send_event({"type": "ready", **session.snapshot()})
    if hasattr(session, "start"):
        await session.start(send_event)

    loop = asyncio.get_running_loop()

    def _on_copilot_event(evt: dict[str, Any]) -> None:
        loop.call_soon_threadsafe(lambda payload=evt: asyncio.create_task(send_event(payload)))

    unsubscribe_copilot = copilot_hub.subscribe(_on_copilot_event)

    try:
        while True:
            msg = await websocket.receive()
            if msg.get("type") == "websocket.disconnect":
                break
            raw_bytes = msg.get("bytes")
            if raw_bytes:
                vad_events = await session.push_pcm16_streaming(raw_bytes)
                if vad_events:
                    await handle_vad_events(vad_events)
                continue

            raw_text = msg.get("text")
            if raw_text is None:
                continue
            if raw_text == "ping":
                await send_event({"type": "pong"})
                continue

            try:
                data = json.loads(raw_text)
            except ValueError:
                data = {"type": "text", "text": raw_text}
            if not isinstance(data, dict):
                continue

            msg_type = str(data.get("type") or "text")
            if msg_type == "ping":
                await send_event({"type": "pong"})
            elif msg_type == "interrupt":
                if active_task is not None and not active_task.done():
                    active_task.cancel()
                copilot_hub.abort_all(reason="voice_interrupt")
                ctrl = await session.interrupt()
                await send_event(ctrl)
            elif msg_type == "partial_text":
                partial = str(data.get("text") or "").strip()
                if partial and hasattr(session, "feed_partial_transcript"):
                    for evt in session.feed_partial_transcript(partial):
                        await send_event(evt)
            elif msg_type == "safety_resolve":
                resolved = safety_gate_broker.resolve(
                    approved=bool(data.get("approved", False)),
                    ticket_id=str(data.get("ticket_id") or ""),
                    source="voice_ws",
                )
                await send_event({"type": "safety_resolved_ack", "ok": resolved is not None, "ticket": resolved})
            elif msg_type == "flush":
                vad_events = session.flush_audio()
                if vad_events:
                    await handle_vad_events(vad_events)
            elif msg_type == "config":
                if hasattr(session, "configure_vad"):
                    session.configure_vad(
                        silence_ms=data.get("silence_ms"),
                        rms_threshold=data.get("rms_threshold"),
                    )
                await send_event({"type": "context_updated", **session.snapshot()})
            elif msg_type == "context":
                session.update_context(
                    existing_workflow_id=data.get("existing_workflow_id"),
                    existing_workflow_name=data.get("existing_workflow_name"),
                    existing_script_code=data.get("existing_script_code"),
                    selected_step_hint=data.get("selected_step_hint"),
                    allow_mutations=data.get("allow_mutations"),
                )
                await send_event({"type": "context_updated", **session.snapshot()})
            elif msg_type == "start_native_mic":
                if is_remote or os.environ.get("RUNFOLD_DISABLE_NATIVE") == "1":
                    await send_event({"type": "error", "message": "本机原生麦克风仅支持桌面端本地会话。"})
                    continue
                try:
                    import runfold_native

                    listener_cls = getattr(runfold_native, "NativeVoiceListener", None)
                    if listener_cls is None:
                        raise RuntimeError("NativeVoiceListener not built")
                    if native_listener is None:
                        native_listener = listener_cls()
                    native_listener.start()
                    if native_poll_task is None or native_poll_task.done():
                        native_poll_task = asyncio.create_task(poll_native_listener())
                    await send_event({"type": "native_mic", "running": True})
                except Exception as exc:
                    await send_event({"type": "error", "message": f"启动本机麦克风失败：{str(exc)[:140]}"})
            elif msg_type == "stop_native_mic":
                if native_poll_task is not None and not native_poll_task.done():
                    native_poll_task.cancel()
                if native_listener is not None:
                    native_listener.stop()
                await send_event({"type": "native_mic", "running": False})
            elif msg_type == "text":
                prompt = str(data.get("text") or "").strip()
                if not prompt:
                    continue
                cmd = match_voice_control_command(prompt)
                if cmd == "stop":
                    if active_task is not None and not active_task.done():
                        active_task.cancel()
                    stopped_bg = copilot_hub.abort_all(reason="voice_stop")
                    stopped = runner.stop_all() + stopped_bg
                    await send_event({
                        "type": "control",
                        "action": "stop",
                        "stopped": stopped,
                        "reply": f"已立即中止当前执行（{stopped} 项任务）。" if stopped else "当前没有正在运行的任务。",
                    })
                    continue
                await send_event({"type": "transcript", "text": prompt})
                await run_and_emit(lambda p=prompt: session.process_text(p))
    except WebSocketDisconnect:
        pass
    finally:
        unsubscribe_copilot()
        if hasattr(session, "close"):
            try:
                await session.close()
            except Exception:
                pass
        if active_task is not None and not active_task.done():
            active_task.cancel()
        if native_poll_task is not None and not native_poll_task.done():
            native_poll_task.cancel()
        if native_listener is not None:
            try:
                native_listener.stop()
            except Exception:
                pass
