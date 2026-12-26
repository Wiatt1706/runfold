"""Session-specific HTTPS signaling through the existing LAN / relay HTTP route."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import re
import secrets
import time
from typing import Any, Literal
from urllib.parse import quote, unquote

from fastapi import APIRouter, Depends, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from app.api.local import local_only
from app.config import DATA_DIR
from app.core.remote import access, signature
from app.core.runner import broadcaster, runner
from app.database import db

router = APIRouter(prefix="/api/remote", tags=["remote"])
log = logging.getLogger(__name__)


def pin_required(request: Request) -> str:
    cfg = db.get_global_config()
    pin = (cfg.mobile_pin or "").strip()
    provided = request.headers.get("x-autoforge-pin", "")
    if pin and provided and hmac.compare_digest(pin.encode(), provided.encode()):
        return pin
    # Permanently or actively paired peers may authenticate directly via their persisted binding
    # (every session & operation still requires cryptographic HMAC-SHA256 proof with the device key).
    binding = (request.headers.get("x-runfold-binding") or "").strip()
    if binding and access.has_binding(binding):
        return ""
    raise HTTPException(403, "请先设置并验证手机访问口令")


def _host_identity_dict(cfg) -> dict:
    from app.core.relay_client import ensure_device_identity
    try:
        dev_id, dev_name = ensure_device_identity()
        cfg = db.get_global_config()
    except Exception:
        dev_id = getattr(cfg, "device_id", "") or ""
        dev_name = getattr(cfg, "device_name", "") or dev_id
    return {
        "device_id": dev_id,
        "device_name": dev_name,
        "connect_code": getattr(cfg, "connect_code", "") or "",
        "device_logo": getattr(cfg, "device_logo", "fold") or "fold",
        "device_color": getattr(cfg, "device_color", "#365ce5") or "#365ce5",
        "device_kind": "desktop",
    }


@router.get("/local", dependencies=[Depends(local_only)])
def status():
    cfg = db.get_global_config()
    return {
        **access.status(),
        **_host_identity_dict(cfg),
        "turn": any("credential" in s for s in ice_servers()),
        "hotkey": getattr(cfg, "emergency_stop_hotkey", ""),
    }


class Grant(BaseModel):
    action: Literal[
        "pair", "invite", "permissions", "disconnect", "revoke",
        "approve_pair", "reject_pair", "revoke_device",
        "update_device", "disconnect_device",
    ]
    binding: str = Field(default="", max_length=64)
    pending_id: str = Field(default="", max_length=64)
    label: str = Field(default="", max_length=40)
    direct: bool = True
    control: bool = True
    keyboard: bool = True
    shortcuts: bool = True
    clipboard: bool = True
    trust_mode: Literal["permanent", "session", "timed"] = "permanent"
    ttl_hours: int = Field(default=0, ge=0, le=8760)


@router.post("/local", dependencies=[Depends(local_only)])
def grant(req: Grant):
    if req.action in ("approve_pair", "reject_pair"):
        try:
            fields = req.model_fields_set
            access.approve_pair(
                req.pending_id,
                approve=(req.action == "approve_pair"),
                direct=req.direct if "direct" in fields else None,
                control=req.control if "control" in fields else None,
                keyboard=req.keyboard if "keyboard" in fields else None,
                shortcuts=req.shortcuts if "shortcuts" in fields else None,
                clipboard=req.clipboard if "clipboard" in fields else None,
                trust_mode=req.trust_mode if "trust_mode" in fields else None,
                ttl_hours=req.ttl_hours,
            )
        except LookupError as exc:
            raise HTTPException(404, str(exc))
        except OSError:
            raise HTTPException(503, "保存授权失败，请检查数据目录写入权限")
        return status()
    if req.action == "update_device":
        fields = req.model_fields_set
        if not req.binding or not access.update_device(
            req.binding,
            label=req.label if "label" in fields else None,
            direct=req.direct if "direct" in fields else None,
            control=req.control if "control" in fields else None,
            keyboard=req.keyboard if "keyboard" in fields else None,
            shortcuts=req.shortcuts if "shortcuts" in fields else None,
            clipboard=req.clipboard if "clipboard" in fields else None,
            trust_mode=req.trust_mode if "trust_mode" in fields else None,
            ttl_hours=req.ttl_hours,
        ):
            raise HTTPException(404, "未找到该绑定设备")
        broadcaster.emit("remote_changed", access.remote_changed_payload())
        return status()
    if req.action == "disconnect_device":
        if not req.binding or not access.disconnect_device(req.binding):
            raise HTTPException(404, "未找到该绑定设备")
        broadcaster.emit("remote_changed", access.remote_changed_payload())
        return status()
    if req.action == "revoke_device":
        if not req.binding or not access.revoke_device(req.binding):
            raise HTTPException(404, "未找到该绑定设备")
        broadcaster.emit("remote_changed", access.remote_changed_payload())
        return status()
    if req.action == "permissions":
        try:
            access.permissions(req.binding, req.direct, req.keyboard, req.shortcuts, req.clipboard)
        except RuntimeError as exc:
            raise HTTPException(409, str(exc))
        except OSError:
            raise HTTPException(503, "保存权限失败，请检查数据目录写入权限")
        return status()
    if req.action in ("disconnect", "revoke"):
        try:
            access.revoke() if req.action == "revoke" else access.disconnect()
        except OSError:
            raise HTTPException(500, "已断开，无法删除本机绑定文件。请检查数据目录写入权限并再次撤销")
        return status()
    cfg = db.get_global_config()
    if not cfg.mobile_pin.strip():
        if req.action != "invite":
            raise HTTPException(400, "请先在设置中配置手机访问口令")
        cfg.mobile_pin = str(secrets.randbelow(900000) + 100000)
        cfg.mobile_pin_auto = True
        db.save_global_config(cfg)
    try:
        from app.core import remote_media  # noqa: F401
        # Older clients use "pair" and retain their opt-in defaults; modern
        # "invite" grants direct control, keyboard, shortcuts and clipboard by default.
        keyboard = req.keyboard if "keyboard" in req.model_fields_set else req.action == "invite"
        shortcuts = req.shortcuts if "shortcuts" in req.model_fields_set else req.action == "invite"
        clipboard = req.clipboard if "clipboard" in req.model_fields_set else req.action == "invite"
        code = access.enable(keyboard=keyboard, direct=req.direct, shortcuts=shortcuts, clipboard=clipboard)
    except ImportError:
        raise HTTPException(503, "请更新电脑端依赖并重启，缺少 WebRTC 组件")
    except RuntimeError as exc:
        raise HTTPException(409, str(exc))
    return {**status(), "code": code}


class LicenseRedeem(BaseModel):
    code: str = Field(min_length=6, max_length=64)


@router.post("/local/takeover/{run_id}/{ticket}", dependencies=[Depends(local_only)])
def route_takeover(run_id: str, ticket: str, local: bool):
    return {"ok": runner.route_takeover(run_id, ticket, local)}


@router.post("/local/license", dependencies=[Depends(local_only)])
async def redeem_local_license(req: LicenseRedeem):
    from app.core.relay_client import relay_client
    try:
        return await asyncio.to_thread(relay_client.redeem_license, req.code)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except RuntimeError as exc:
        raise HTTPException(400, str(exc))
    except Exception:
        raise HTTPException(502, "无法连接云中继校验卡密，请检查网络")


@router.get("/device", dependencies=[Depends(pin_required)])
def device(binding: str = ""):
    state = status()
    matched = binding if (binding and access.has_binding(binding)) else state["binding"]
    dev = access.device_for_binding(matched) if matched else None
    return {
        "binding": matched,
        "direct": dev["direct"] if dev else state["direct"],
        "control": dev.get("control", True) if dev else True,
        "trust_mode": dev.get("trust_mode", "permanent") if dev else "permanent",
        "turn": state["turn"],
        "pairing": state["pairing"],
        "device_id": state.get("device_id", ""),
        "device_name": state.get("device_name", ""),
        "connect_code": state.get("connect_code", ""),
        "device_logo": state.get("device_logo", "fold"),
        "device_color": state.get("device_color", "#365ce5"),
        "device_kind": state.get("device_kind", "desktop"),
    }


class ChallengeReq(BaseModel):
    binding: str = Field(default="", max_length=64)


@router.post("/challenge", dependencies=[Depends(pin_required)])
def challenge(req: ChallengeReq | None = None):
    try:
        with access.lock:
            req_binding = req.binding if req else ""
            matched = req_binding if (req_binding and access.has_binding(req_binding)) else access.binding
            nonce = access.challenge()
            servers = ice_servers()
            out: dict[str, object] = {
                "nonce": nonce,
                "binding": matched,
                "derive_binding": True,
                "stream": True,
                "stream_start": True,
                "ice": bool(servers),
                "resume": True,
            }
            dev_key = (access._devices.get(matched) or {}).get("key") or access.key if matched else ""
            if servers and dev_key:
                payload = json.dumps(servers)
                out["servers"] = payload
                out["servers_proof"] = signature(dev_key, nonce, "servers", payload)
            return out
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
    except RuntimeError as exc:
        raise HTTPException(429, str(exc))


def ice_servers() -> list[dict]:
    servers: list[dict] = []
    stun_urls: list[str] = []
    for raw in (os.getenv("RUNFOLD_STUN_URLS", ""), os.getenv("RUNFOLD_STUN_URL", "")):
        for url in raw.split(","):
            u = url.strip()
            if u.startswith("stun:") and u not in stun_urls:
                stun_urls.append(u)
    if stun_urls:
        servers.append({"urls": stun_urls[0] if len(stun_urls) == 1 else stun_urls})
    else:
        from app.core.relay_client import relay_client
        servers.extend(relay_client.stun_servers())
    secret = os.getenv("RUNFOLD_TURN_SECRET", "")
    urls = [url.strip() for url in os.getenv("RUNFOLD_TURN_URLS", "").split(",")
            if url.strip().startswith(("turn:", "turns:"))]
    if urls and secret:
        username = f"{int(time.time()) + 600}:runfold"
        digest = hmac.new(secret.encode(), username.encode(), hashlib.sha1).digest()
        servers.append({"urls": urls, "username": username, "credential": base64.b64encode(digest).decode()})
    else:
        from app.core.relay_client import relay_client
        if turn := relay_client.media_server():
            servers.append(turn)
    return servers


class Proof(BaseModel):
    nonce: str = Field(min_length=32, max_length=32)
    proof: str = Field(pattern="^[a-f0-9]{64}$")

    def validate_proof(self, *parts: str, consume: bool = True) -> str:
        try:
            return access.verify(self.nonce, self.proof, *parts, consume=consume)
        except PermissionError as exc:
            raise HTTPException(403, str(exc))


class PairRequest(BaseModel):
    client: str = Field(default="", max_length=128)
    label: str = Field(default="手机设备", max_length=40)
    pin: str = Field(default="", max_length=16)
    device_kind: Literal["desktop", "mobile", "web"] = "mobile"
    logo: str = Field(default="fold", max_length=120)
    color: str = Field(default="#365ce5", max_length=16)
    want_permanent: bool = True


@router.post("/pair-request")
def pair_request(req: PairRequest):
    cfg = db.get_global_config()
    expected_pin = (cfg.mobile_pin or "").strip()
    if not expected_pin:
        expected_pin = f"{secrets.randbelow(900000) + 100000}"
        cfg.mobile_pin = expected_pin
        cfg.mobile_pin_auto = True
        db.save_global_config(cfg)
    try:
        res = access.request_pair(
            req.client, req.label, req.pin, expected_pin,
            device_kind=req.device_kind,
            logo=req.logo,
            color=req.color,
            want_permanent=req.want_permanent,
        )
    except ValueError as exc:
        raise HTTPException(403, str(exc))
    except RuntimeError as exc:
        raise HTTPException(429, str(exc))
    except OSError:
        raise HTTPException(503, "电脑无法保存绑定，请检查数据目录写入权限")
    if res.get("status") == "approved":
        res["pin"] = expected_pin
        res["host"] = _host_identity_dict(cfg)
    elif res.get("status") == "pending":
        broadcaster.emit("pair_requested", {
            "pending_id": res["pending_id"],
            "verify_code": res["verify_code"],
            "label": req.label,
            "device_kind": req.device_kind,
            "logo": req.logo,
            "color": req.color,
            "want_permanent": req.want_permanent,
        })
    return res


class CancelPair(BaseModel):
    client: str = Field(min_length=1, max_length=128)


@router.post("/pair-status/{pending_id}/cancel")
def cancel_pair(pending_id: str, req: CancelPair):
    access.cancel_pair(pending_id, req.client)
    return {"ok": True}


@router.get("/pair-status/{pending_id}")
def pair_status(pending_id: str):
    res = access.poll_pair(pending_id)
    if res.get("status") == "approved":
        cfg = db.get_global_config()
        res["pin"] = (cfg.mobile_pin or "").strip()
        res["host"] = _host_identity_dict(cfg)
    return res


class PushSubscribeReq(BaseModel):
    endpoint: str = Field(min_length=8, max_length=2048)
    p256dh: str = Field(min_length=16, max_length=256)
    auth: str = Field(min_length=8, max_length=128)
    label: str = Field(default="", max_length=80)
    host: str = Field(default="", max_length=80)


class PushUnsubscribeReq(BaseModel):
    endpoint: str = Field(min_length=8, max_length=2048)


@router.get("/push/key", dependencies=[Depends(pin_required)])
def push_key():
    from app.core.push_service import public_key
    return {
        "public_key": public_key(db),
        "count": db.count_push_subscriptions(),
    }


@router.post("/push/subscribe", dependencies=[Depends(pin_required)])
def push_subscribe(req: PushSubscribeReq):
    from app.core.push_service import validate_endpoint, validate_subscription_keys
    try:
        endpoint = validate_endpoint(req.endpoint)
        p256dh, auth = validate_subscription_keys(req.p256dh, req.auth)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    db.upsert_push_subscription(endpoint, p256dh, auth, label=req.label, host_label=req.host)
    return {"ok": True, "count": db.count_push_subscriptions()}


@router.post("/push/unsubscribe", dependencies=[Depends(pin_required)])
def push_unsubscribe(req: PushUnsubscribeReq):
    db.delete_push_subscription(req.endpoint.strip())
    return {"ok": True, "count": db.count_push_subscriptions()}


class Pair(Proof):
    client: str = Field(pattern="^[a-f0-9]{64}$")


@router.post("/pair", dependencies=[Depends(pin_required)])
def pair(req: Pair):
    try:
        binding, proof = access.pair(req.nonce, req.client, req.proof)
        return {"binding": binding, "proof": proof}
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
    except OSError:
        raise HTTPException(503, "电脑无法保存绑定，请检查数据目录写入权限")


@router.post("/ice", dependencies=[Depends(pin_required)])
def ice(req: Proof):
    key = req.validate_proof("ice", consume=False)
    payload = json.dumps(ice_servers())
    return {"payload": payload, "proof": signature(key, req.nonce, "servers", payload)}


class DesktopRequest(Proof):
    run_id: str = Field(default="", pattern="^[a-zA-Z0-9_-]{0,80}$")
    ticket: str = Field(default="", pattern="^[a-zA-Z0-9_-]{0,80}$")
    resume: str = Field(default="", pattern="^([a-zA-Z0-9_-]{32})?$")

    def verify_claim(self, route: str, *extra: str) -> str:
        continuity = ("resume", self.resume) if self.resume else ()
        return self.validate_proof(route, self.run_id, self.ticket, *extra, *continuity)


class Offer(DesktopRequest):
    sdp: str = Field(min_length=1, max_length=65536)


def claim(req: DesktopRequest, key: str, pin: str, servers: list):
    from app.core.remote_media import Session
    max_sessions = max(4, min(64, int(os.getenv("RUNFOLD_MAX_REMOTE_SESSIONS", "16") or "16")))
    with access.lock:
        if req.resume:
            if req.resume != access.resume_id:
                raise HTTPException(409, "原连接已结束，请手动重新连接")
            if req.resume in access._sessions or access._legacy_session is not None:
                raise HTTPException(423, "正在等待原连接释放")
        dev_match = access.device_for_key(key)
        if not dev_match:
            if not access.valid(key):
                raise HTTPException(409, "授权已撤销或已过期，请重新连接")
            dev_info = {"direct": access.direct}
        else:
            _, dev_info = dev_match
        if (req.run_id and access.busy) or any(getattr(s, "run_id", "") for s in access._sessions.values()):
            raise HTTPException(409, "已有控制者正在协助此流程")
        if not req.run_id and not bool(dev_info.get("direct", access.direct)):
            raise HTTPException(403, "这台设备仅允许响应流程协助")
        if len(access._sessions) >= max_sessions:
            raise HTTPException(409, f"同时连接的设备已达上限（{max_sessions}台）")
        # Close any previous session from the exact same device key/binding so reconnects never leave ghost entries!
        stale_same_device: list[Any] = []
        for old_nonce, old_sess in list(access._sessions.items()):
            if getattr(old_sess, "key", "") == key and old_nonce != req.nonce:
                stale_same_device.append(old_sess)
                access._sessions.pop(old_nonce, None)
        already_leased = bool(access._sessions or access._legacy_session)
        session = Session(key, pin, servers)
        session.run_id = req.run_id
        session.nonce = req.nonce
        session.session_id = req.nonce[:16]
        access.resume_id = req.resume or req.nonce
        access.add_session(req.nonce, session)
    for old_sess in stale_same_device:
        old_sess.end()
    session.task = asyncio.create_task(session.supervise())
    if not already_leased:
        try:
            record = runner.claim_remote(
                req.run_id, req.ticket, access.disconnect, direct=access.direct,
            )
            if req.run_id:
                def ready():
                    runner.phone_ready(req.run_id, req.ticket)
                    if record:
                        record()
                session.on_control_ready = ready
        except RuntimeError as exc:
            session.end()
            raise HTTPException(409, str(exc))
    broadcaster.emit("remote_changed", access.remote_changed_payload())
    log.info("已接受远程桌面连接，关联运行 %s", req.run_id or "无")
    return session


@router.post("/offer")
async def offer(req: Offer, pin: str = Depends(pin_required)):
    key = req.verify_claim("offer", req.sdp)
    if req.sdp.count("m=video ") != 1 or req.sdp.count("m=application ") != 1 or "m=audio " in req.sdp:
        raise HTTPException(400, "仅支持单路桌面视频与控制通道")
    session = claim(req, key, pin, ice_servers())
    try:
        answer = await asyncio.wait_for(session.answer(req.sdp), timeout=12)
        if session.closed.is_set():
            raise RuntimeError("连接已关闭")
        return {"sdp": answer, "proof": signature(key, req.nonce, "answer", answer)}
    except asyncio.CancelledError:
        session.end()
        raise
    except Exception:
        session.end()
        raise HTTPException(503, "桌面连接协商失败，请检查当前会话和网络")


class StreamRequest(DesktopRequest):
    upgrade: bool = False


# Older Go relays reserve the entire /stream path for WebSocket traffic.
@router.post("/stream/start", include_in_schema=False)
@router.post("/stream")
async def start_stream(req: StreamRequest, pin: str = Depends(pin_required)):
    from app.core.remote_stream import DesktopStream
    if req.upgrade:
        # Only the same signed, still-owned session may leave a stalled
        # media route. Never replace an active controller or resume a drag.
        session = access.get_session(req.nonce)
        if (not session or session.nonce != req.nonce or session.closed.is_set()
                or session.stream or session.pointer.held or not access.valid(session.key)
                or (session.heartbeat and time.monotonic() - session.heartbeat < 1)
                or not hmac.compare_digest(req.proof, signature(session.key, req.nonce, "fallback"))):
            raise HTTPException(409, "原连接已结束，请重新连接")
    else:
        key = req.verify_claim("stream")
        session = claim(req, key, pin, [])
    session.stream = DesktopStream(session)
    # Bound the first download before the phone can report link quality.
    session.track.adapt({"profile": "balanced"})
    session.ready.set()
    if req.upgrade:
        await session.pc.close()
    return {"proof": signature(session.key, req.nonce, "stream-ready")}


def active_stream(nonce: str):
    session = access.get_session(nonce)
    if not session or nonce != session.nonce or not session.stream or not session.stream.active():
        raise HTTPException(409, "电脑已结束连接")
    return session.stream


@router.websocket("/stream")
async def stream_socket(ws: WebSocket):
    await ws.accept()
    stream = None
    try:
        req = Proof(**await asyncio.wait_for(ws.receive_json(), timeout=5))
        stream = active_stream(req.nonce)
        if stream.socket or not hmac.compare_digest(req.proof, signature(stream.session.key, req.nonce, "socket")):
            return
        stream.socket = True
        await stream.serve(ws)
    except (HTTPException, WebSocketDisconnect, ValueError, TypeError, KeyError, asyncio.TimeoutError):
        pass
    finally:
        # When a WS stream drops, shorten idle orphan lifetime (8s grace for WAN HTTP fallback instead of 18s ghost HUD).
        if stream is not None and not stream.session.closed.is_set() and stream.poll == 0:
            cutoff = time.monotonic() - 10.0
            stream.session.heartbeat = min(stream.session.heartbeat or cutoff, cutoff)
            stream.session.last_alive = min(stream.session.last_alive or cutoff, cutoff)
        try:
            await ws.close()
        except (RuntimeError, OSError, WebSocketDisconnect):
            pass


# Existing cloud relays and some proxies only pass ordinary HTTPS requests.
# Pulling frames is idempotent with respect to input. Never retry a command.
class FrameRequest(Proof):
    index: int = Field(ge=1, le=2**53 - 1)
    frame: int = Field(default=0, ge=0, le=2**53 - 1)
    tick: int = Field(default=0, ge=0, le=2**53 - 1)
    profile: Literal["clear", "balanced", "economy", "preview", "thumb", "micro"] = "balanced"
    idle: bool = False
    paused: bool = False
    partial: bool = False
    atlas: bool = False
    local_pointer: bool = False


@router.post("/frame", dependencies=[Depends(pin_required)])
async def stream_frame(req: FrameRequest):
    stream = active_stream(req.nonce)
    ack = (str(req.frame), str(req.tick), req.profile, "1" if req.idle else "0") if req.frame else ()
    if req.partial:
        ack += ("partial",)
    if req.local_pointer:
        ack += ("local_pointer",)
    if req.atlas:
        ack += ("atlas",)
    if (req.index <= stream.poll or not hmac.compare_digest(
            req.proof, signature(stream.session.key, req.nonce, "poll", str(req.index), *ack))):
        raise HTTPException(403, "验证失败")
    stream.poll = req.index
    if req.frame:
        stream.heartbeat({"op": "alive", "tick": req.tick, "frame": req.frame,
                          "profile": req.profile, "idle": req.idle, "reuse": True,
                          **({"paused": True} if req.paused else {}),
                          **({"partial": True} if req.partial else {}),
                          **({"atlas": True} if req.atlas else {}),
                          **({"local_pointer": True} if req.local_pointer else {})})
    elif req.paused != (getattr(stream.session, "paused", False) is True):
        stream.session.paused = req.paused
        if not req.paused:
            stream.wake_now()
    try:
        packet = await stream.frame()
    except PermissionError:
        raise HTTPException(409, "电脑已结束连接")
    return Response(packet, media_type="application/octet-stream", headers={"Cache-Control": "no-store"})


@router.post("/input", dependencies=[Depends(pin_required)])
async def stream_input(request: Request):
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 32800:
            raise HTTPException(413, "输入消息过长")
        body.extend(chunk)
    try:
        stream = active_stream(body[:32].decode("ascii"))
        stream.receive(bytes(body[32:]))
    except (PermissionError, UnicodeError):
        raise HTTPException(403, "输入校验失败")
    return {"ok": True}


@router.post("/close", dependencies=[Depends(pin_required)])
async def close(req: Proof):
    session = access.get_session(req.nonce)
    if session and session.nonce == req.nonce:
        if not hmac.compare_digest(req.proof, signature(session.key, req.nonce, "close")):
            raise HTTPException(403, "无权断开此连接")
        session.end()
        await asyncio.wait_for(session.done.wait(), timeout=4)
    return {"ok": True}


class Recheck(BaseModel):
    ticket: str = Field(max_length=80)
    retry: bool = False


@router.post("/request/{run_id}", dependencies=[Depends(pin_required)])
def request_assistance(run_id: str, req: Proof):
    key = req.validate_proof("pause", run_id)
    if not access.valid(key) or not access.direct:
        raise HTTPException(403, "这台电脑仅允许响应流程协助")
    if not runner.request_assist(run_id):
        raise HTTPException(409, "任务当前无法接管，请刷新任务状态")
    return {"ok": True}


@router.post("/recheck/{run_id}")
def recheck(run_id: str, req: Recheck, request: Request):
    if request.headers.get("x-runfold-local"):
        local_only(request)
    else:
        pin_required(request)
    if not runner.request_recheck(run_id, req.ticket, req.retry):
        raise HTTPException(409, "请先断开远程控制，或刷新协助状态")
    return {"ok": True}


_MAX_CLIPBOARD_TEXT_CHARS = 262_144
_MAX_TRANSFER_FILE_BYTES = 100 * 1024 * 1024
_MAX_TRANSFER_CHUNK_BYTES = 4 * 1024 * 1024
_RESERVED_WIN_NAMES = frozenset({
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
})


def _receive_dir() -> Path:
    try:
        downloads = Path.home() / "Downloads"
        target = (downloads / "Runfold") if downloads.exists() else (DATA_DIR / "received")
        target.mkdir(parents=True, exist_ok=True)
        return target
    except OSError:
        fallback = DATA_DIR / "received"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def _sanitize_filename(raw: str) -> str:
    leaf = Path((raw or "").replace("\\", "/")).name
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", leaf).strip(" .")
    if not clean or clean in (".", ".."):
        clean = "file"
    p = Path(clean)
    stem, suffix = p.stem or "file", p.suffix[:24]
    if stem.upper() in _RESERVED_WIN_NAMES:
        stem = "_" + stem
    if len(stem) + len(suffix) > 120:
        stem = stem[: max(1, 120 - len(suffix))]
    return stem + suffix


def _unique_path(folder: Path, filename: str) -> Path:
    candidate = folder / filename
    if not candidate.exists():
        return candidate
    p = Path(filename)
    for idx in range(1, 1000):
        alt = folder / f"{p.stem} ({idx}){p.suffix}"
        if not alt.exists():
            return alt
    return folder / f"{p.stem}_{secrets.token_hex(3)}{p.suffix}"


def _active_signed_session(nonce: str, proof: str, *parts: str):
    session = access.get_session(nonce)
    if not session or session.nonce != nonce or session.closed.is_set() or not access.valid(session.key):
        raise HTTPException(409, "远程连接已结束，请重新连接")
    if not proof.isascii() or not hmac.compare_digest(proof, signature(session.key, nonce, *parts)):
        raise HTTPException(403, "会话签名校验失败")
    return session


class ClipboardPushRequest(Proof):
    text: str = Field(min_length=1, max_length=_MAX_CLIPBOARD_TEXT_CHARS)
    seq: int = Field(ge=1, le=2**53 - 1)
    paste: bool = False


@router.post("/clipboard/push", dependencies=[Depends(pin_required)])
async def clipboard_push(req: ClipboardPushRequest):
    from app.core import remote_media
    from app.core.remote_text import _stroke, is_remote_desktop_foreground

    digest = hashlib.sha256(req.text.encode("utf-8")).hexdigest()
    session = _active_signed_session(req.nonce, req.proof, "clipboard-push", str(req.seq), "1" if req.paste else "0", digest)
    if not session.clipboard and not (req.paste and session.pointer.shortcuts):
        raise HTTPException(403, "电脑未开启剪贴板与文件互传权限")
    if req.paste and not session.pointer.shortcuts:
        raise HTTPException(403, "电脑未开启键盘组合键权限")
    if session.unavailable or not remote_media.interactive_desktop():
        raise HTTPException(409, "电脑桌面暂不可用")
    if time.monotonic() < session.local_until:
        raise HTTPException(409, "电脑端正在操作，请稍后再试")
    if req.seq <= session.clipboard_push_seq:
        raise HTTPException(409, "重复的剪贴板请求")
    session.clipboard_push_seq = req.seq

    def apply_push():
        if not remote_media.set_clipboard_text(req.text):
            return False, 0, False
        version = int(remote_media.user32.GetClipboardSequenceNumber() or 0)
        session.clipboard_own_seq = version
        pasted = False
        if req.paste:
            time.sleep(.4 if is_remote_desktop_foreground() else .04)
            if (not session.closed.is_set() and not session.unavailable
                    and time.monotonic() >= session.local_until
                    and int(remote_media.user32.GetClipboardSequenceNumber() or 0) == version):
                pasted = bool(_stroke(session.pointer.engine, ord("V"), 0xA2))
        return True, version, pasted

    ok, version, pasted = await asyncio.to_thread(apply_push)
    if not ok:
        raise HTTPException(503, "写入电脑剪贴板失败，请稍后重试")
    return {"ok": True, "version": version, "pasted": pasted}


class ClipboardTextRequest(Proof):
    version: int = Field(ge=0, le=2**53 - 1)


@router.post("/clipboard/text", dependencies=[Depends(pin_required)])
async def clipboard_text(req: ClipboardTextRequest):
    from app.core import remote_media

    session = _active_signed_session(req.nonce, req.proof, "clipboard-text", str(req.version))
    if not session.clipboard:
        raise HTTPException(403, "电脑未开启剪贴板读取权限")
    if session.unavailable or not remote_media.interactive_desktop():
        raise HTTPException(409, "电脑桌面暂不可用")
    current_ver = req.version
    if not session.can_read_clipboard(current_ver):
        raise HTTPException(409, "电脑剪贴板已更新，请重新获取")
    try:
        value = await asyncio.to_thread(remote_media.get_clipboard_text, max_bytes=_MAX_CLIPBOARD_TEXT_CHARS * 2 + 2)
    except OverflowError:
        raise HTTPException(413, "剪贴板文本超过 256 KB 上限")
    if not value:
        raise HTTPException(404, "电脑剪贴板中没有文字内容")
    if session.closed.is_set() or not session.can_read_clipboard(current_ver):
        raise HTTPException(409, "电脑剪贴板已更新，请重新获取")
    return {"ok": True, "text": value, "version": current_ver}


class ClipboardDownloadRequest(Proof):
    item_id: str = Field(pattern="^[a-f0-9]{16}$")
    version: int = Field(ge=1, le=2**53 - 1)
    offset: int = Field(default=0, ge=0, le=_MAX_TRANSFER_FILE_BYTES)
    length: int = Field(default=3 * 1024 * 1024, ge=1, le=_MAX_TRANSFER_CHUNK_BYTES)


@router.post("/clipboard/download", dependencies=[Depends(pin_required)])
async def clipboard_download(req: ClipboardDownloadRequest):
    from app.core import remote_media

    session = _active_signed_session(req.nonce, req.proof, "clipboard-download", req.item_id, str(req.version), str(req.offset))
    if not session.clipboard:
        raise HTTPException(403, "电脑未开启剪贴板与文件互传权限")
    if session.unavailable or not remote_media.interactive_desktop():
        raise HTTPException(409, "电脑桌面暂不可用")

    img_meta = session.clipboard_image
    if img_meta and img_meta.get("id") == req.item_id and img_meta.get("version") == req.version:
        cached = img_meta.get("bytes")
        if cached is None:
            if int(remote_media.user32.GetClipboardSequenceNumber() or 0) != req.version:
                raise HTTPException(409, "电脑剪贴板已更新，请重新复制")
            try:
                cached = await asyncio.to_thread(remote_media.get_clipboard_image_png)
            except OverflowError:
                raise HTTPException(413, "剪贴板图片过大")
            if not cached:
                raise HTTPException(404, "电脑剪贴板中没有可用图片")
            img_meta["bytes"] = cached
        total = len(cached)
        if req.offset > total:
            raise HTTPException(416, "读取偏移超出范围")
        chunk = cached[req.offset : req.offset + req.length]
        name = f"clipboard-{time.strftime('%Y%m%d-%H%M%S')}.png"
        return Response(
            chunk,
            media_type="image/png",
            headers={
                "Cache-Control": "no-store",
                "X-File-Name": quote(name),
                "X-File-Size": str(total),
                "X-Chunk-Offset": str(req.offset),
                "X-Chunk-End": str(req.offset + len(chunk)),
            },
        )

    file_meta = session.clipboard_files.get(req.item_id)
    if not file_meta or file_meta.get("version") != req.version:
        raise HTTPException(404, "电脑剪贴板中的文件已失效，请重新复制")
    target = Path(file_meta["path"])
    if not target.is_file():
        raise HTTPException(404, "文件已移动或不存在")
    total = target.stat().st_size
    if total > _MAX_TRANSFER_FILE_BYTES:
        raise HTTPException(413, "文件超过 100 MB 传输上限")
    if req.offset > total:
        raise HTTPException(416, "读取偏移超出范围")

    def read_chunk() -> bytes:
        with target.open("rb") as fh:
            fh.seek(req.offset)
            return fh.read(req.length)

    chunk = await asyncio.to_thread(read_chunk)
    return Response(
        chunk,
        media_type="application/octet-stream",
        headers={
            "Cache-Control": "no-store",
            "X-File-Name": quote(file_meta["name"]),
            "X-File-Size": str(total),
            "X-Chunk-Offset": str(req.offset),
            "X-Chunk-End": str(req.offset + len(chunk)),
        },
    )


@router.post("/files/upload", dependencies=[Depends(pin_required)])
async def upload_file_chunk(request: Request):
    from app.core import remote_media

    nonce = (request.headers.get("x-remote-nonce") or "").strip()
    proof = (request.headers.get("x-remote-proof") or "").strip()
    upload_id = (request.headers.get("x-upload-id") or "").strip()
    raw_name = unquote(request.headers.get("x-file-name") or "")
    try:
        offset = int(request.headers.get("x-upload-offset") or "0")
        total = int(request.headers.get("x-upload-total") or "0")
    except ValueError:
        raise HTTPException(400, "无效的上传参数")
    done = (request.headers.get("x-upload-done") or "0") == "1"

    if not re.fullmatch(r"[a-zA-Z0-9_-]{8,40}", upload_id):
        raise HTTPException(400, "无效的上传标识")
    if offset < 0 or total < 0 or total > _MAX_TRANSFER_FILE_BYTES or offset > total:
        raise HTTPException(413, "文件超过 100 MB 传输上限或分片参数错误")

    body = bytearray()
    async for piece in request.stream():
        if len(body) + len(piece) > _MAX_TRANSFER_CHUNK_BYTES:
            raise HTTPException(413, "单个分片不能超过 4 MB")
        body.extend(piece)
    chunk = bytes(body)
    digest = hashlib.sha256(chunk).hexdigest()
    session = _active_signed_session(nonce, proof, "file-upload", upload_id, str(offset), digest)
    if not session.clipboard:
        raise HTTPException(403, "电脑未开启剪贴板与文件互传权限")
    if session.unavailable or not remote_media.interactive_desktop():
        raise HTTPException(409, "电脑桌面暂不可用")

    folder = _receive_dir()
    entry = session.uploads.get(upload_id)
    if offset == 0:
        if entry is not None:
            raise HTTPException(409, "重复的上传任务")
        safe_name = _sanitize_filename(raw_name)
        part_path = folder / f".runfold-upload-{upload_id}.part"
        entry = {
            "name": safe_name,
            "part_path": str(part_path),
            "final_path": "",
            "total": total,
            "received": 0,
            "done": False,
        }
        session.uploads[upload_id] = entry
    else:
        if not entry or entry["done"] or entry["received"] != offset or entry["total"] != total:
            raise HTTPException(409, "上传分片顺序不匹配")

    if offset + len(chunk) > total:
        raise HTTPException(400, "分片数据超出文件大小")

    def write_chunk():
        mode = "wb" if offset == 0 else "ab"
        part = Path(entry["part_path"])
        with part.open(mode) as fh:
            if chunk:
                fh.write(chunk)
        entry["received"] = offset + len(chunk)
        if done:
            if entry["received"] != total:
                raise ValueError("文件未接收完整")
            final = _unique_path(folder, entry["name"])
            part.replace(final)
            entry["final_path"] = str(final)
            entry["name"] = final.name
            entry["done"] = True
        return entry["received"], entry["name"], entry["done"]

    try:
        received, final_name, finished = await asyncio.to_thread(write_chunk)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except OSError:
        raise HTTPException(503, "保存文件失败，请检查电脑磁盘空间和权限")
    return {"ok": True, "upload_id": upload_id, "received": received, "done": finished, "name": final_name, "size": total}


class FinalizeUploadsRequest(Proof):
    upload_ids: list[str] = Field(min_length=1, max_length=20)
    copy_to_clipboard: bool = True
    paste: bool = False


@router.post("/files/finalize", dependencies=[Depends(pin_required)])
async def finalize_uploads(req: FinalizeUploadsRequest):
    from app.core import remote_media
    from app.core.remote_text import _stroke, is_remote_desktop_foreground

    joined = ",".join(req.upload_ids)
    session = _active_signed_session(req.nonce, req.proof, "file-finalize", joined, "1" if req.paste else "0")
    if not session.clipboard:
        raise HTTPException(403, "电脑未开启剪贴板与文件互传权限")
    if session.unavailable or not remote_media.interactive_desktop():
        raise HTTPException(409, "电脑桌面暂不可用")

    files = []
    paths = []
    for uid in req.upload_ids:
        entry = session.uploads.get(uid)
        if not entry or not entry.get("done") or not entry.get("final_path"):
            raise HTTPException(404, "存在未完成的上传文件")
        paths.append(entry["final_path"])
        files.append({"name": entry["name"], "size": entry["total"]})

    def finish_transfer():
        copied = False
        pasted = False
        version = 0
        if req.copy_to_clipboard and paths:
            copied = bool(remote_media.set_clipboard_files(paths))
            if copied:
                version = int(remote_media.user32.GetClipboardSequenceNumber() or 0)
                session.clipboard_own_seq = version
                if req.paste and session.pointer.shortcuts and time.monotonic() >= session.local_until:
                    time.sleep(.25 if is_remote_desktop_foreground() else .05)
                    if (not session.closed.is_set() and not session.unavailable
                            and time.monotonic() >= session.local_until
                            and int(remote_media.user32.GetClipboardSequenceNumber() or 0) == version):
                        pasted = bool(_stroke(session.pointer.engine, ord("V"), 0xA2))
        return copied, pasted, version

    copied, pasted, version = await asyncio.to_thread(finish_transfer)
    folder = str(Path(paths[0]).parent) if paths else str(_receive_dir())
    return {"ok": True, "files": files, "folder": folder, "clipboard_copied": copied, "pasted": pasted, "version": version}


class MonitorSwitchRequest(Proof):
    index: int = Field(ge=0, le=15)


@router.post("/monitor", dependencies=[Depends(pin_required)])
async def switch_monitor(req: MonitorSwitchRequest):
    from app.core import remote_media

    session = _active_signed_session(req.nonce, req.proof, "monitor", str(req.index))
    if session.unavailable or not remote_media.interactive_desktop():
        raise HTTPException(409, "电脑桌面暂不可用")
    try:
        info = session.switch_monitor(req.index)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True, **info}


@router.post("/windows", dependencies=[Depends(pin_required)])
async def list_remote_windows(req: Proof):
    from app.core import remote_media, window_engine

    session = _active_signed_session(req.nonce, req.proof, "windows")
    if session.unavailable or not remote_media.interactive_desktop():
        raise HTTPException(409, "电脑桌面暂不可用")
    raw = await asyncio.to_thread(window_engine.list_windows, False)
    skip_titles = {"Program Manager", "Windows Input Experience"}
    items = []
    for w in raw:
        title = (w.get("title") or "").strip()
        if not title or title in skip_titles:
            continue
        if w.get("class_name") in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
            continue
        items.append({
            "hwnd": int(w["hwnd"]),
            "title": title[:80],
            "process": str(w.get("process") or "")[:40],
            "minimized": bool(w.get("minimized")),
            "foreground": bool(w.get("foreground")),
        })
        if len(items) >= 18:
            break
    return {"ok": True, "windows": items}


class FocusWindowRequest(Proof):
    hwnd: int = Field(default=0, ge=0)
    show_desktop: bool = False


@router.post("/windows/focus", dependencies=[Depends(pin_required)])
async def focus_remote_window(req: FocusWindowRequest):
    from app.core import remote_media, window_engine

    session = _active_signed_session(req.nonce, req.proof, "window-focus", str(req.hwnd), "1" if req.show_desktop else "0")
    if session.unavailable or not remote_media.interactive_desktop():
        raise HTTPException(409, "电脑桌面暂不可用")
    if time.monotonic() < session.local_until:
        raise HTTPException(409, "电脑端正在操作，请稍后再试")
    if req.show_desktop:
        if not session.pointer.shortcuts:
            raise HTTPException(403, "电脑未开启键盘组合键权限")
        await asyncio.to_thread(session.pointer._chord, ["win"], "d")
        return {"ok": True, "show_desktop": True}
    if req.hwnd <= 0:
        raise HTTPException(400, "无效的窗口标识")

    def activate():
        visible = {int(w["hwnd"]) for w in window_engine.list_windows(False)}
        if req.hwnd not in visible:
            return None
        return window_engine.activate_window(hwnd=req.hwnd, timeout_sec=1.2, allow_studio_host=True)

    target = await asyncio.to_thread(activate)
    if not target:
        raise HTTPException(404, "目标窗口已关闭或无法切换")
    return {"ok": True, "hwnd": req.hwnd, "title": str(target.get("title") or "")[:80]}
