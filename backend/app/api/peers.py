"""Local peer fleet registry, Sunlogin-style pairing initiator, Control Canvas layout & stream proxy."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import re
import secrets
from typing import Any, Literal, Optional
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from app.api.local import local_only, same_origin_headers
from app.config import SECRET_KEY_PATH, SERVER_PORT
from app.core.relay_client import _ws_to_http_base, ensure_device_identity, normalize_relay_url, relay_client, relay_endpoint
from app.core.remote import access
from app.database import db

router = APIRouter(prefix="/api/peers", tags=["peers"])
log = logging.getLogger(__name__)


def _local_identity() -> dict[str, Any]:
    dev_id, dev_name = ensure_device_identity()
    cfg = db.get_global_config()
    return {
        "device_id": dev_id,
        "device_name": dev_name,
        "connect_code": getattr(cfg, "connect_code", "") or "",
        "device_logo": getattr(cfg, "device_logo", "fold") or "fold",
        "device_color": getattr(cfg, "device_color", "#365ce5") or "#365ce5",
        "device_kind": "desktop",
        "port": SERVER_PORT,
    }


def _client_id_for_target(base_url: str = "") -> str:
    """Stable, unguessable 256-bit per-target client identity derived from this PC's local vault key.

    Scoped per target host/device_id so two targets never share the same client secret,
    yet invariant across port shifts and software updates.
    """
    dev_id, _ = ensure_device_identity()
    clean = (base_url or "").strip().rstrip("/")
    parsed = urlsplit(clean)
    if "/d/" in parsed.path:
        scope = "relay:" + parsed.path.split("/d/", 1)[1].split("/", 1)[0]
    else:
        scope = "host:" + (parsed.hostname or clean or "local").lower()
    try:
        secret_bytes = SECRET_KEY_PATH.read_bytes() if SECRET_KEY_PATH.exists() else dev_id.encode("utf-8")
    except OSError:
        secret_bytes = dev_id.encode("utf-8")
    return hmac.new(secret_bytes, f"runfold-peer-client::{dev_id}::{scope}".encode("utf-8"), hashlib.sha256).hexdigest()


def _normalize_target_input(raw: str) -> tuple[str, str, str]:
    """Return (kind: 'url'|'code'|'device_id', normalized_value, extracted_pin)."""
    text = (raw or "").strip()
    if not text:
        raise ValueError("请输入对方设备的 9 位识别码、设备码、局域网 IP 或配对链接")

    pin = ""
    # Extract optional space/hash pin shorthand: "192.168.1.5 123456" or "482917305#123456"
    if not re.match(r"^https?://", text, re.I):
        m_hash = re.match(r"^(.+?)#(\d{4,12})$", text)
        if m_hash:
            text, pin = m_hash.group(1).strip(), m_hash.group(2)

    # 9-digit Sunlogin-style code (with optional spaces/dashes, e.g. "482 917 305")
    digits_only = re.sub(r"[\s-]+", "", text)
    if re.fullmatch(r"\d{9}", digits_only):
        return "code", digits_only, pin

    # Bare relay device ID (pc_xxxxxxxx or mob_xxxxxxxx)
    if re.fullmatch(r"(pc|mob)_[a-zA-Z0-9_-]{4,48}", text):
        return "device_id", text, pin

    # Full URL or LAN IP/hostname
    if not re.match(r"^https?://", text, re.I):
        parts = text.split()
        if len(parts) == 2 and re.fullmatch(r"\d{4,12}", parts[1]):
            text, pin = parts[0], parts[1]
        is_lan = bool(re.match(r"^(192\.168\.|10\.|172\.(1[6-9]|2\d|3[01])\.|127\.|localhost)", text, re.I)) or f":{SERVER_PORT}" in text
        if is_lan and ":" not in text and "/" not in text:
            text = f"http://{text}:{SERVER_PORT}"
        else:
            text = ("http://" if is_lan else "https://") + text

    parsed = urlsplit(text)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("无法识别的设备地址，请输入 9 位识别码、IP 或完整链接")
    clean = f"{parsed.scheme}://{parsed.netloc}{parsed.path}".rstrip("/")
    if clean.endswith("/mobile"):
        clean = clean[:-len("/mobile")]
    return "url", clean, pin


async def _resolve_target(raw_target: str, relay_override: str = "") -> dict[str, Any]:
    kind, val, extracted_pin = _normalize_target_input(raw_target)
    if kind == "url":
        dev_kind = "mobile" if "/d/mob_" in val else "desktop"
        name = val.split("/d/")[-1] if "/d/" in val else urlsplit(val).hostname or "远程设备"
        return {
            "base_url": val,
            "device_kind": dev_kind,
            "name": name,
            "connect_code": "",
            "logo": "fold",
            "color": "#365ce5",
            "extracted_pin": extracted_pin,
        }

    if relay_override.strip():
        ws_url = normalize_relay_url(relay_override)
    else:
        ws_url, _ = relay_endpoint(db.get_global_config())
    if not ws_url:
        raise HTTPException(400, "使用识别码或设备码连接需先连接云中继，或改用局域网 IP / 链接直连")
    relay_http = _ws_to_http_base(ws_url)

    async with httpx.AsyncClient(timeout=8.0, trust_env=False) as client:
        try:
            resp = await client.get(f"{relay_http}/api/resolve/{val}")
        except Exception as exc:
            raise HTTPException(502, f"无法连接中继解析识别码：{exc}") from exc
        try:
            data = resp.json()
        except ValueError:
            data = None
        unsupported = "当前中继未提供识别码查询，请升级中继或直接粘贴手机上的「中控画布连接地址」"
        if resp.status_code == 404:
            if kind == "device_id":
                return {
                    "base_url": f"{relay_http}/d/{val}",
                    "device_kind": "mobile" if val.startswith("mob_") else "desktop",
                    "name": val,
                    "connect_code": "",
                    "logo": "fold",
                    "color": "#365ce5",
                    "extracted_pin": extracted_pin,
                    "online": False,
                }
            # Older Go relays return net/http's plain 404 for the missing route.
            if not isinstance(data, dict) or data.get("detail") in (None, "Not Found"):
                raise HTTPException(502, unsupported)
            raise HTTPException(404, "此中继未找到该识别码，请核对号码、确认手机已上线且双方使用同一中继，或粘贴手机上的「中控画布连接地址」")
        if resp.status_code == 409:
            raise HTTPException(409, "多个在线设备使用相同识别码，请直接粘贴目标设备的连接地址")
        if resp.status_code >= 400:
            raise HTTPException(resp.status_code, "中继解析识别码失败")
        if not isinstance(data, dict) or not data.get("base_path"):
            raise HTTPException(502, unsupported)
        return {
            "base_url": f"{relay_http}{data['base_path']}",
            "device_id": data.get("device_id", ""),
            "device_kind": data.get("device_kind", "desktop"),
            "name": data.get("device_name") or val,
            "connect_code": data.get("connect_code") or (val if kind == "code" else ""),
            "logo": data.get("logo") or "fold",
            "color": data.get("color") or "#365ce5",
            "extracted_pin": extracted_pin,
            "online": bool(data.get("online", True)),
        }


@router.get("/canvas", dependencies=[Depends(local_only)])
def get_canvas():
    return {
        "peers": db.list_remote_peers(include_secrets=False),
        "groups": db.list_canvas_groups(),
        "prefs": db.get_canvas_prefs(),
        "local_identity": _local_identity(),
        "inbound": access.status(),
        "relay": relay_client.status(),
    }


@router.get("/history", dependencies=[Depends(local_only)])
def list_peer_history(limit: int = 20):
    return {"items": db.list_peer_history(limit=limit)}


@router.delete("/history", dependencies=[Depends(local_only)])
def clear_peer_history():
    deleted = db.clear_peer_history()
    return {"ok": True, "deleted": deleted}


@router.delete("/history/{history_id}", dependencies=[Depends(local_only)])
def delete_peer_history(history_id: str):
    if not db.delete_peer_history(history_id):
        raise HTTPException(404, "未找到该历史连接记录")
    return {"ok": True}


class PeerUpsertReq(BaseModel):
    id: str = Field(default="", max_length=64)
    name: str = Field(min_length=1, max_length=60)
    base_url: str = Field(min_length=4, max_length=300)
    device_kind: Literal["desktop", "mobile"] = "desktop"
    connect_code: str = Field(default="", max_length=20)
    pin: Optional[str] = Field(default=None, max_length=24)
    binding: Optional[str] = Field(default=None, max_length=64)
    device_key: Optional[str] = Field(default=None, max_length=128)
    logo: str = Field(default="fold", max_length=120)
    color: str = Field(default="#365ce5", max_length=16)
    group_id: Optional[str] = Field(default=None, max_length=64)
    canvas_x: Optional[float] = None
    canvas_y: Optional[float] = None
    canvas_w: Optional[float] = None
    canvas_h: Optional[float] = None
    trust_mode: Literal["permanent", "session", "timed"] = "permanent"
    permissions: Optional[dict[str, Any]] = None
    notes: Optional[str] = Field(default=None, max_length=400)


@router.post("", dependencies=[Depends(local_only)])
def upsert_peer(req: PeerUpsertReq):
    return db.upsert_remote_peer(
        peer_id=req.id,
        name=req.name,
        base_url=req.base_url,
        device_kind=req.device_kind,
        connect_code=req.connect_code,
        pin=req.pin,
        binding=req.binding,
        device_key=req.device_key,
        logo=req.logo,
        color=req.color,
        group_id=req.group_id,
        canvas_x=req.canvas_x,
        canvas_y=req.canvas_y,
        canvas_w=req.canvas_w,
        canvas_h=req.canvas_h,
        trust_mode=req.trust_mode,
        permissions=req.permissions,
        notes=req.notes,
    )


class PeerPatchReq(BaseModel):
    name: Optional[str] = Field(default=None, max_length=60)
    device_kind: Optional[Literal["desktop", "mobile"]] = None
    logo: Optional[str] = Field(default=None, max_length=120)
    color: Optional[str] = Field(default=None, max_length=16)
    group_id: Optional[str] = Field(default=None, max_length=64)
    canvas_x: Optional[float] = None
    canvas_y: Optional[float] = None
    canvas_w: Optional[float] = None
    canvas_h: Optional[float] = None
    z_index: Optional[int] = None
    notes: Optional[str] = Field(default=None, max_length=400)


@router.patch("/{peer_id}", dependencies=[Depends(local_only)])
def patch_peer(peer_id: str, req: PeerPatchReq):
    updated = db.patch_remote_peer(peer_id, req.model_dump(exclude_unset=True))
    if not updated:
        raise HTTPException(404, "未找到该远程设备")
    return updated


@router.delete("/{peer_id}", dependencies=[Depends(local_only)])
def delete_peer(peer_id: str):
    if not db.delete_remote_peer(peer_id):
        raise HTTPException(404, "未找到该远程设备")
    return {"ok": True}


@router.get("/{peer_id}/credentials", dependencies=[Depends(local_only)])
def peer_credentials(peer_id: str):
    peer = db.get_remote_peer(peer_id, include_secrets=True)
    if not peer:
        raise HTTPException(404, "未找到该远程设备")
    return {
        "id": peer["id"],
        "name": peer["name"],
        "device_kind": peer["device_kind"],
        "base_url": peer["base_url"],
        "pin": peer.get("pin", ""),
        "binding": peer.get("binding", ""),
        "device_key": peer.get("device_key", ""),
        "trust_mode": peer.get("trust_mode", "permanent"),
        "logo": peer.get("logo", "fold"),
        "color": peer.get("color", "#365ce5"),
    }


@router.post("/add-local", dependencies=[Depends(local_only)])
def add_local_peer(request: Request):
    """Provision a permanent self-loopback peer card so users can test live canvas streaming on 1 PC."""
    ident = _local_identity()
    cfg = db.get_global_config()
    pin = (cfg.mobile_pin or "").strip()
    if not pin:
        pin = f"{secrets.randbelow(900000) + 100000}"
        cfg.mobile_pin = pin
        cfg.mobile_pin_auto = True
        db.save_global_config(cfg)
    live_port = request.url.port or SERVER_PORT
    base_url = f"http://127.0.0.1:{live_port}"
    client_id = _client_id_for_target(base_url)
    res = access.request_pair(
        client_id,
        f"{ident['device_name']}（本机）",
        pin=pin,
        expected_pin=pin,
        device_kind="desktop",
        logo=ident["device_logo"],
        color=ident["device_color"],
        want_permanent=True,
    )
    return db.upsert_remote_peer(
        name=f"{ident['device_name']}（本机）",
        base_url=base_url,
        device_kind="desktop",
        connect_code=ident["connect_code"],
        pin=pin,
        binding=res["binding"],
        device_key=res["key"],
        logo=ident["device_logo"],
        color=ident["device_color"],
        trust_mode="permanent",
        permissions={"direct": True, "control": True, "keyboard": True, "shortcuts": True, "clipboard": True},
    )


class GroupCreateReq(BaseModel):
    name: str = Field(min_length=1, max_length=48)
    color: str = Field(default="#365ce5", max_length=16)
    x: float = 40.0
    y: float = 40.0
    width: float = 780.0
    height: float = 520.0
    member_ids: list[str] = Field(default_factory=list)


@router.post("/groups", dependencies=[Depends(local_only)])
def create_group(req: GroupCreateReq):
    return db.create_canvas_group(
        name=req.name,
        color=req.color,
        x=req.x,
        y=req.y,
        width=req.width,
        height=req.height,
        member_ids=req.member_ids,
    )


class GroupPatchReq(BaseModel):
    name: Optional[str] = Field(default=None, max_length=48)
    color: Optional[str] = Field(default=None, max_length=16)
    x: Optional[float] = None
    y: Optional[float] = None
    width: Optional[float] = None
    height: Optional[float] = None
    collapsed: Optional[bool] = None
    z_index: Optional[int] = None


@router.patch("/groups/{group_id}", dependencies=[Depends(local_only)])
def patch_group(group_id: str, req: GroupPatchReq):
    updated = db.update_canvas_group(group_id, req.model_dump(exclude_unset=True))
    if not updated:
        raise HTTPException(404, "未找到该分组")
    return updated


@router.delete("/groups/{group_id}", dependencies=[Depends(local_only)])
def delete_group(group_id: str):
    if not db.delete_canvas_group(group_id):
        raise HTTPException(404, "未找到该分组")
    return {"ok": True}


class LayoutSaveReq(BaseModel):
    peers: list[dict[str, Any]] = Field(default_factory=list)
    groups: list[dict[str, Any]] = Field(default_factory=list)
    prefs: Optional[dict[str, Any]] = None


@router.post("/layout", dependencies=[Depends(local_only)])
def save_layout(req: LayoutSaveReq):
    return db.save_canvas_layout(peers=req.peers, groups=req.groups, prefs=req.prefs)


class ResolveTargetReq(BaseModel):
    target: str = Field(min_length=1, max_length=320)
    relay_url: str = Field(default="", max_length=240)


@router.post("/resolve", dependencies=[Depends(local_only)])
async def resolve_target_endpoint(req: ResolveTargetReq):
    try:
        return await _resolve_target(req.target, req.relay_url)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


class PeerPairInitReq(BaseModel):
    target: str = Field(min_length=1, max_length=320)
    name: str = Field(default="", max_length=60)
    pin: str = Field(default="", max_length=24)
    device_kind: Optional[Literal["desktop", "mobile"]] = None
    group_id: str = Field(default="", max_length=64)
    want_permanent: bool = True
    relay_url: str = Field(default="", max_length=240)


@router.post("/pair", dependencies=[Depends(local_only)])
async def initiate_peer_pair(req: PeerPairInitReq):
    try:
        resolved = await _resolve_target(req.target, req.relay_url)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    base_url = resolved["base_url"].rstrip("/")
    pin = req.pin.strip() or resolved.get("extracted_pin", "")
    ident = _local_identity()
    client_id = _client_id_for_target(base_url)

    payload = {
        "client": client_id,
        "label": ident["device_name"][:40],
        "pin": pin,
        "device_kind": "desktop",
        "logo": ident["device_logo"],
        "color": ident["device_color"],
        "want_permanent": req.want_permanent,
    }
    async with httpx.AsyncClient(timeout=12.0, trust_env=False) as client:
        try:
            resp = await client.post(f"{base_url}/api/remote/pair-request", json=payload)
        except Exception as exc:
            raise HTTPException(502, f"无法连接到目标设备（{base_url}）：请确认对方已开启 Runfold 且网络可达") from exc
        data = resp.json() if resp.content else {}
        if resp.status_code >= 400:
            raise HTTPException(resp.status_code, data.get("detail") or f"目标设备拒绝了配对请求（HTTP {resp.status_code}）")

    if data.get("status") == "approved":
        host_info = data.get("host") or {}
        peer = db.upsert_remote_peer(
            name=req.name.strip() or host_info.get("device_name") or resolved["name"],
            base_url=base_url,
            device_kind=req.device_kind or host_info.get("device_kind") or resolved["device_kind"],
            connect_code=host_info.get("connect_code") or resolved.get("connect_code", ""),
            pin=data.get("pin") or pin,
            binding=data.get("binding", ""),
            device_key=data.get("key", ""),
            logo=host_info.get("device_logo") or resolved.get("logo", "fold"),
            color=host_info.get("device_color") or resolved.get("color", "#365ce5"),
            group_id=req.group_id or None,
            trust_mode=data.get("trust_mode") or ("permanent" if req.want_permanent else "session"),
        )
        return {"status": "approved", "peer": peer}

    return {
        "status": "pending",
        "pending_id": data.get("pending_id", ""),
        "verify_code": data.get("verify_code", ""),
        "base_url": base_url,
        "resolved": resolved,
        "client_id": client_id,
    }


class PeerPairPollReq(BaseModel):
    base_url: str = Field(min_length=4, max_length=300)
    pending_id: str = Field(min_length=1, max_length=128)
    name: str = Field(default="", max_length=60)
    device_kind: Literal["desktop", "mobile"] = "desktop"
    connect_code: str = Field(default="", max_length=20)
    group_id: str = Field(default="", max_length=64)


@router.post("/pair/poll", dependencies=[Depends(local_only)])
async def poll_peer_pair(req: PeerPairPollReq):
    base_url = req.base_url.rstrip("/")
    async with httpx.AsyncClient(timeout=10.0, trust_env=False) as client:
        try:
            resp = await client.get(f"{base_url}/api/remote/pair-status/{req.pending_id}")
        except Exception as exc:
            raise HTTPException(502, f"轮询目标设备授权状态失败：{exc}") from exc
        data = resp.json() if resp.content else {}
        if resp.status_code >= 400:
            raise HTTPException(resp.status_code, data.get("detail") or "查询授权状态失败")

    if data.get("status") == "approved":
        host_info = data.get("host") or {}
        peer = db.upsert_remote_peer(
            name=req.name.strip() or host_info.get("device_name") or urlsplit(base_url).hostname or "远程设备",
            base_url=base_url,
            device_kind=host_info.get("device_kind") or req.device_kind,
            connect_code=host_info.get("connect_code") or req.connect_code,
            pin=data.get("pin", ""),
            binding=data.get("binding", ""),
            device_key=data.get("key", ""),
            logo=host_info.get("device_logo") or "fold",
            color=host_info.get("device_color") or "#365ce5",
            group_id=req.group_id or None,
            trust_mode=data.get("trust_mode") or "permanent",
        )
        return {"status": "approved", "peer": peer}
    return data


class PeerPairCancelReq(BaseModel):
    base_url: str = Field(min_length=4, max_length=300)
    pending_id: str = Field(min_length=1, max_length=128)


@router.post("/pair/cancel", dependencies=[Depends(local_only)])
async def cancel_peer_pair(req: PeerPairCancelReq):
    base_url = req.base_url.rstrip("/")
    client_id = _client_id_for_target(base_url)
    async with httpx.AsyncClient(timeout=6.0, trust_env=False) as client:
        try:
            await client.post(f"{base_url}/api/remote/pair-status/{req.pending_id}/cancel", json={"client": client_id})
        except Exception:
            pass
    return {"ok": True}


_SKIP_PROXY_HEADERS = {
    "host", "connection", "content-length", "transfer-encoding",
    "x-runfold-local", "origin", "referer", "accept-encoding",
}
_PROXY_HTTP_CLIENT: httpx.AsyncClient | None = None


def _get_proxy_http_client() -> httpx.AsyncClient:
    global _PROXY_HTTP_CLIENT
    if _PROXY_HTTP_CLIENT is None or _PROXY_HTTP_CLIENT.is_closed:
        _PROXY_HTTP_CLIENT = httpx.AsyncClient(
            timeout=httpx.Timeout(18.0, connect=5.0),
            trust_env=False,
            limits=httpx.Limits(max_connections=64, max_keepalive_connections=32, keepalive_expiry=30.0),
        )
    return _PROXY_HTTP_CLIENT


@router.api_route("/{peer_id}/proxy/{subpath:path}", methods=["GET", "POST", "PUT", "DELETE"], dependencies=[Depends(local_only)])
async def proxy_peer_http(peer_id: str, subpath: str, request: Request):
    """Local CORS-free proxy to a paired peer's /api/remote/* or /api/health routes."""
    clean_sub = "/" + subpath.lstrip("/")
    if not clean_sub.startswith(("/api/remote/", "/api/health", "/api/runs/mobile")):
        raise HTTPException(403, "仅允许代理远程协议接口")
    peer = db.get_remote_peer(peer_id, include_secrets=True)
    if not peer:
        raise HTTPException(404, "未找到该远程设备")
    target = f"{peer['base_url'].rstrip('/')}{clean_sub}"
    if request.url.query:
        target += "?" + request.url.query
    headers = {k: v for k, v in request.headers.items() if k.lower() not in _SKIP_PROXY_HEADERS}
    if peer.get("pin") and "x-autoforge-pin" not in {k.lower() for k in headers}:
        headers["X-AutoForge-Pin"] = peer["pin"]
    if peer.get("binding"):
        headers["X-Runfold-Binding"] = peer["binding"]
    body = await request.body()
    client = _get_proxy_http_client()
    try:
        resp = await client.request(request.method, target, headers=headers, content=body if body else None)
    except Exception as exc:
        raise HTTPException(502, f"无法连接目标设备：{exc}") from exc
    out_headers = {
        k: v for k, v in resp.headers.items()
        if k.lower() not in ("content-encoding", "content-length", "transfer-encoding", "connection")
    }
    return Response(content=resp.content, status_code=resp.status_code, headers=out_headers)


@router.websocket("/{peer_id}/ws/stream")
async def proxy_peer_stream_ws(websocket: WebSocket, peer_id: str):
    """Local WebSocket bridge for a paired peer's binary AES-GCM desktop stream."""
    host = websocket.client.host if websocket.client else ""
    if host not in ("127.0.0.1", "::1", "localhost", "testclient") or not same_origin_headers(websocket.headers):
        await websocket.close(code=4403)
        return
    peer = db.get_remote_peer(peer_id, include_secrets=True)
    if not peer:
        await websocket.close(code=4404)
        return
    base = peer["base_url"].rstrip("/")
    ws_base = ("wss://" + base[8:]) if base.startswith("https://") else ("ws://" + base[7:])
    upstream_url = f"{ws_base}/api/remote/stream"
    ws_headers: dict[str, str] = {}
    if peer.get("pin"):
        ws_headers["X-AutoForge-Pin"] = peer["pin"]
    if peer.get("binding"):
        ws_headers["X-Runfold-Binding"] = peer["binding"]
    await websocket.accept()
    import websockets
    try:
        async with websockets.connect(
            upstream_url,
            additional_headers=ws_headers or None,
            open_timeout=10,
            ping_interval=20,
            ping_timeout=15,
            compression=None,
            proxy=None,
            max_size=16 * 1024 * 1024,
        ) as upstream:
            async def down_to_up():
                while True:
                    msg = await websocket.receive()
                    if msg.get("type") == "websocket.disconnect":
                        return
                    if msg.get("bytes") is not None:
                        await upstream.send(msg["bytes"])
                    elif msg.get("text") is not None:
                        await upstream.send(msg["text"])

            async def up_to_down():
                while True:
                    frame = await upstream.recv()
                    if isinstance(frame, bytes):
                        await websocket.send_bytes(frame)
                    else:
                        await websocket.send_text(frame)

            t1 = asyncio.create_task(down_to_up())
            t2 = asyncio.create_task(up_to_down())
            try:
                await asyncio.wait([t1, t2], return_when=asyncio.FIRST_COMPLETED)
            finally:
                for t in (t1, t2):
                    t.cancel()
                await asyncio.gather(t1, t2, return_exceptions=True)
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        log.warning("Peer WS proxy failed for %s (%s): %s", peer_id, upstream_url, exc)
    finally:
        try:
            await websocket.close()
        except Exception:
            pass
