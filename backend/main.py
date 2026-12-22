from __future__ import annotations
import asyncio
import logging
import os
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api import (
    approvals,
    blueprints,
    copilot,
    mcp,
    peers,
    pools,
    presets,
    remote,
    runs,
    schedules,
    tools,
    updates,
    vault,
    voice,
    webhooks,
    workflows,
)
from app.config import (
    APP_VERSION,
    APPROVALS_DIR,
    DB_PATH,
    ENV_MODE,
    FRONTEND_DIST_DIR,
    IS_FROZEN,
    RELEASE_REPO,
    SCREENSHOTS_DIR,
    SERVER_HOST,
    SERVER_PORT,
    TEMPLATES_DIR,
    THUMBNAILS_DIR,
)
from app.frontend import mount_frontend
from app.core.hotkey_manager import hotkey_manager
from app.core.input_engine import ensure_dpi_aware
from app.core.keep_awake import keep_awake_guard
from app.core.overlay_tools import toolbox_manager
from app.core.recorder import recorder, stitch_recording
from app.core.relay_client import ensure_device_identity, relay_client
from app.core.mobile_events import MobileOutbox
from app.core.runner import broadcaster, runner
from app.core.scheduler import schedule_manager
from app.core.sensory_motor import sensory_backend_info, try_load_native_sensory_motor
from app.core.tunnel_engine import tunnel_manager
from app.database import db
from app.models import WorkflowStep, WorkflowUpdate

ensure_dpi_aware()
RUNO_LOCAL = os.environ.get("RUNFOLD_RUNO_LOCAL") == "1"


def _on_recorder_change(status_payload: dict) -> None:
    broadcaster.emit("recorder_status", status_payload)


def _on_recorder_finish(finish_payload: dict) -> None:
    wf_id = finish_payload.get("target_workflow_id")
    after_id = finish_payload.get("insert_after_step_id")
    new_raw = finish_payload.get("steps") or []
    stitched = False
    if wf_id and new_raw and not finish_payload.get("discarded"):
        from app.core.code_sync import steps_to_python
        wf = db.get_workflow(wf_id)
        if not wf:
            raise RuntimeError("录制目标流程不存在")
        new_steps = [WorkflowStep(**s) for s in new_raw]
        merged = stitch_recording(wf.steps, new_steps, after_id)
        if not db.update_workflow(wf_id, WorkflowUpdate(steps=merged, script_code=steps_to_python(merged))):
            raise RuntimeError("录制结果未保存")
        stitched = True

    # A notification failure after committing must never cause duplicate insertion on retry.
    try:
        broadcaster.emit("recorder_finished", {**finish_payload, "stitched": stitched})
    except Exception:
        logging.exception("录制完成通知失败")
    try:
        toolbox_manager.close_recorder_pill()
    except Exception:
        logging.exception("关闭录制看板失败")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    close_tray = None
    broadcaster.set_loop(asyncio.get_running_loop())
    with runner.runtime_session(DB_PATH):
        try:
            try_load_native_sensory_motor()
            broadcaster.add_hook(relay_client.forward_event)
            ensure_device_identity()
            recorder.set_callbacks(on_change=_on_recorder_change, on_finish=_on_recorder_finish)
            schedule_manager.start()
            hotkey_manager.start()
            keep_awake_guard.start()
            if not RUNO_LOCAL:
                try:
                    from app.core.commercial_defaults import official_relay_config
                    cfg = db.get_global_config()
                    official_url, _ = official_relay_config()
                    if (cfg.cloud_relay_url or "").strip() or official_url:
                        relay_client.start()
                    tunnel_manager.restore_on_boot(port=SERVER_PORT)
                except Exception:
                    pass
            if os.name == "nt" and not IS_FROZEN and os.getenv("RUNFOLD_SERVICE_TRAY") == str(SERVER_PORT):
                import _thread
                from desktop_entry import start_service_tray

                # Uvicorn handles SIGINT on its main thread.
                close_tray = start_service_tray(_thread.interrupt_main)
            yield
        finally:
            if close_tray:
                close_tray()
            runner.begin_shutdown()
            schedule_manager.shutdown()
            try:
                recorder.stop()
            except Exception:
                logging.exception("关闭服务时保存录制失败")
            remote.access.disconnect()
            keep_awake_guard.stop()
            relay_client.stop()
            hotkey_manager.stop()
            tunnel_manager.stop(persist=False)
            toolbox_manager.close_recorder_pill()
            toolbox_manager.close_toolbox()


app = FastAPI(
    title="Runfold — 桌面与网页自动化数字员工引擎",
    version=APP_VERSION,
    lifespan=lifespan,
)


@app.middleware("http")
async def lan_pin_guard(request: Request, call_next):
    """Protect LAN & Public Tunnel (Cloudflare/FRP) API and sensitive media endpoints with PIN while keeping localhost & CORS preflight frictionless."""
    if request.method == "OPTIONS":
        return await call_next(request)
    path = request.url.path
    is_protected = (
        (path.startswith("/api/") and not path.startswith(("/api/health", "/api/webhooks/", "/api/remote/pair-request", "/api/remote/pair-status/")))
        or path.startswith("/media/approvals/")
        or path.startswith("/media/screenshots/")
    )
    if is_protected:
        client_host = request.client.host if request.client else "127.0.0.1"
        is_proxied_remote = any(k in request.headers for k in ("cf-connecting-ip", "x-forwarded-for", "x-runfold-relayed"))
        is_remote = is_proxied_remote or (client_host not in ("127.0.0.1", "::1", "localhost", "testclient"))
        if is_remote:
            pin = (db.get_global_config().mobile_pin or "").strip()
            if is_proxied_remote and not pin:
                return JSONResponse(status_code=403, content={"detail":"公网访问需要先在电脑上设置手机口令"})
            if path.rstrip("/") in {"/api/vault/config", "/api/tools/tunnel/start",
                                    "/api/tools/tunnel/stop", "/api/tools/tunnel/check",
                                    "/api/tools/relay/connect",
                                    "/api/tools/relay/disconnect", "/api/tools/mobile-info"}:
                return JSONResponse(status_code=403, content={"detail":"请在电脑本机管理网络与配对设置"})
            norm_path = path.rstrip("/")
            if not pin and (
                norm_path in {
                    "/api/workflows/plan",
                    "/api/workflows/architect",
                    "/api/workflows/architect/poll",
                    "/api/workflows/abstract",
                    "/api/workflows/transcribe",
                    "/api/pools/ai-generate",
                }
                or norm_path.endswith("/optimize")
                or (norm_path.startswith("/api/workflows/") and (
                    {"versions", "proposals"} & set(norm_path.split("/")) or "version_id" in request.query_params
                ))
                or (norm_path.startswith("/api/pools/") and norm_path.endswith("/resolve"))
                or norm_path.startswith("/api/tools/recorder/")
                or (norm_path.startswith("/api/tools/skills") and request.method != "GET")
                or norm_path == "/api/mcp"
                or norm_path.startswith("/api/vault/memories")
            ):
                return JSONResponse(status_code=403, content={"detail": "请先在电脑端设置手机访问口令"})
            if pin:
                provided = request.headers.get("X-AutoForge-Pin") or request.query_params.get("pin") or ""
                binding_hdr = (request.headers.get("X-Runfold-Binding") or "").strip()
                trusted_remote = (
                    path.startswith("/api/remote/")
                    and not path.startswith("/api/remote/local")
                    and bool(binding_hdr)
                    and remote.access.has_binding(binding_hdr)
                )
                if provided != pin and not trusted_remote:
                    return JSONResponse(status_code=401, content={"detail": "需要访问口令 (PIN)", "pin_required": True})
    return await call_next(request)


# Register CORSMiddleware AFTER lan_pin_guard so it wraps outermost (even 401 responses carry CORS headers for Android APK!)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


app.include_router(workflows.router)
app.include_router(remote.router)
app.include_router(peers.router)
app.include_router(schedules.router)
app.include_router(tools.router)
app.include_router(updates.router)
app.include_router(vault.router)
app.include_router(runs.router)
app.include_router(webhooks.router)
app.include_router(approvals.router)
app.include_router(blueprints.router)
app.include_router(pools.router)
app.include_router(presets.router)
app.include_router(mcp.router)
app.include_router(voice.router)
app.include_router(copilot.router)

app.mount("/media/templates", StaticFiles(directory=str(TEMPLATES_DIR)), name="templates")
app.mount("/media/screenshots", StaticFiles(directory=str(SCREENSHOTS_DIR)), name="screenshots")
app.mount("/media/approvals", StaticFiles(directory=str(APPROVALS_DIR)), name="approvals")
app.mount("/media/thumbnails", StaticFiles(directory=str(THUMBNAILS_DIR)), name="thumbnails")


@app.get("/api/health/tunnel")
def tunnel_probe():
    from app.core.tunnel_engine import PROBE_ID
    return JSONResponse({"instance": PROBE_ID}, headers={"Cache-Control": "no-store"})


@app.get("/api/health")
def health():
    from app.core.input_engine import is_running_as_admin
    from app.core.window_engine import list_windows
    win_count = len(list_windows())
    return {
        "status": "ok",
        "engine": "Runfold",
        "runo_protocol": 1,
        "runo_local": RUNO_LOCAL,
        "version": APP_VERSION,
        "env_mode": ENV_MODE,
        "port": SERVER_PORT,
        "is_frozen": IS_FROZEN,
        "release_repo": RELEASE_REPO,
        "desktop_interactive": win_count > 0,
        "visible_windows": win_count,
        "is_admin": is_running_as_admin(),
        "sensory_motor": sensory_backend_info(),
    }


@app.websocket("/ws/events")
async def ws_events(websocket: WebSocket):
    client_host = websocket.client.host if websocket.client else "127.0.0.1"
    is_proxied_remote = bool(websocket.headers.get("cf-connecting-ip") or websocket.headers.get("x-forwarded-for"))
    is_remote = is_proxied_remote or (client_host not in ("127.0.0.1", "::1", "localhost", "testclient"))
    if is_remote:
        pin = (db.get_global_config().mobile_pin or "").strip()
        if (is_proxied_remote and not pin) or (pin and (websocket.query_params.get("pin") or "") != pin):
            await websocket.close(code=4401)
            return
    await websocket.accept()
    feed = None
    try:
        if websocket.query_params.get("client") == "mobile":
            await websocket.send_json({"type":"hello", "heartbeat":True})
            feed = MobileOutbox(websocket.send_text, lambda: websocket.close(code=1012))
            broadcaster.add_hook(feed.post)
        else:
            broadcaster.add(websocket)
        while True:
            if is_remote:
                try:
                    message = await asyncio.wait_for(websocket.receive_text(), timeout=15)
                except asyncio.TimeoutError:
                    message = ""
                if message in ("", "ping"):
                    config = await asyncio.to_thread(db.get_global_config)
                    if (config.mobile_pin or "").strip() != pin:
                        await websocket.close(code=4401)
                        break
            else:
                message = await websocket.receive_text()
            if message == "ping":
                if feed:
                    feed.post("pong", {})
                else:
                    await websocket.send_json({"type":"pong"})
    except WebSocketDisconnect:
        pass
    except Exception:
        logging.debug("事件连接已关闭", exc_info=True)
    finally:
        if feed:
            broadcaster.remove_hook(feed.post)
            await feed.close()
        else:
            broadcaster.remove(websocket)


mount_frontend(app, FRONTEND_DIST_DIR, frozen=IS_FROZEN)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host=SERVER_HOST, port=SERVER_PORT, reload=False)
