"""Mobile pairing info, cloud relay, and public tunnel management endpoints."""
from __future__ import annotations

from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.api import resolve_tools_attr
from app.config import SERVER_PORT, get_lan_ips
from app.core.relay_client import relay_client
from app.core.tunnel_engine import tunnel_manager
from app.database import db

router = APIRouter()


class RelayConnectReq(BaseModel):
    relay_url: Optional[str] = None
    secret: Optional[str] = None


@router.get("/mobile-info")
def mobile_info():
    """Returns Cloud Relay + Public Tunnel + LAN URLs so Mobile App works on both Wi-Fi & 4G/5G cellular."""
    tm = resolve_tools_attr("tunnel_manager", tunnel_manager)
    rc = resolve_tools_attr("relay_client", relay_client)
    database = resolve_tools_attr("db", db)

    ips = get_lan_ips()
    cfg = database.get_global_config()
    pin = (cfg.mobile_pin or "").strip()
    primary_ip = ips[0]
    lan_base = f"http://{primary_ip}:{SERVER_PORT}/mobile"
    suffix = f"?pin={quote(pin, safe='')}" if pin else ""
    lan_url = lan_base + suffix
    best_url, access_mode = tm.get_best_mobile_url()
    relay_st = rc.status()
    if not relay_st["running"]:
        from app.core.commercial_defaults import official_relay_config
        official_url, _ = official_relay_config()
        if (cfg.cloud_relay_url or "").strip() or official_url:
            try:
                relay_st = rc.start()
            except Exception:
                pass
    if relay_st["connected"] and relay_st["mobile_url"]:
        best_url = relay_st["mobile_url"]
        access_mode = "cloud_relay"
    t_status = tm.status()
    return {
        "port": SERVER_PORT,
        "lan_ips": ips,
        "primary_ip": primary_ip,
        "mobile_url": best_url,
        "lan_url": lan_url,
        "base_mobile_url": lan_base,
        "all_urls": [f"http://{ip}:{SERVER_PORT}/mobile" + suffix for ip in ips],
        "access_mode": access_mode,  # cloud_relay | tunnel | custom_public | lan
        "public_base_url": cfg.public_base_url or "",
        "pin_enabled": bool(pin),
        "mobile_pin": pin,
        "device_id": relay_st["device_id"],
        "device_name": relay_st["device_name"],
        "connect_code": relay_st.get("connect_code") or getattr(cfg, "connect_code", "") or "",
        "device_logo": getattr(cfg, "device_logo", "fold") or "fold",
        "device_color": getattr(cfg, "device_color", "#365ce5") or "#365ce5",
        "device_kind": "desktop",
        "tunnel": t_status,
        "relay": relay_st,
        "pending_approvals": database.get_stats().get("pending_approvals", 0),
    }


@router.get("/relay/status")
def relay_status():
    rc = resolve_tools_attr("relay_client", relay_client)
    return rc.status()


@router.post("/relay/connect")
def relay_connect(req: RelayConnectReq = RelayConnectReq()):
    rc = resolve_tools_attr("relay_client", relay_client)
    info_fn = resolve_tools_attr("mobile_info", mobile_info)
    try:
        st = rc.start(relay_url=req.relay_url, secret=req.secret)
        return {**st, "mobile_info": info_fn()}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/relay/disconnect")
def relay_disconnect():
    rc = resolve_tools_attr("relay_client", relay_client)
    info_fn = resolve_tools_attr("mobile_info", mobile_info)
    st = rc.stop()
    return {**st, "mobile_info": info_fn()}


@router.get("/tunnel/status")
def tunnel_status():
    tm = resolve_tools_attr("tunnel_manager", tunnel_manager)
    return tm.status()


@router.post("/tunnel/start")
def tunnel_start():
    tm = resolve_tools_attr("tunnel_manager", tunnel_manager)
    info_fn = resolve_tools_attr("mobile_info", mobile_info)
    try:
        st = tm.start(port=SERVER_PORT)
        return {**st, "mobile_info": info_fn()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/tunnel/stop")
def tunnel_stop():
    tm = resolve_tools_attr("tunnel_manager", tunnel_manager)
    info_fn = resolve_tools_attr("mobile_info", mobile_info)
    st = tm.stop()
    return {**st, "mobile_info": info_fn()}


@router.post("/tunnel/check")
def tunnel_check():
    tm = resolve_tools_attr("tunnel_manager", tunnel_manager)
    info_fn = resolve_tools_attr("mobile_info", mobile_info)
    tm.check_now()
    return {"mobile_info": info_fn()}
