from __future__ import annotations
import io
import time
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from PIL import Image
from pydantic import BaseModel, Field

from app.config import TEMPLATES_DIR
from app.core.ai_bridge import AIBridge
from app.core.hotkey_manager import hotkey_manager
from app.core.relay_client import normalize_relay_url, relay_endpoint
from app.database import NETWORK_SECRETS, db
from app.models import GlobalConfig, VariableItem

router = APIRouter(prefix="/api/vault", tags=["vault"])


@router.get("/variables")
def list_variables():
    return db.list_variables(reveal_secrets=False)


@router.post("/variables")
def upsert_variable(item: VariableItem):
    if not item.key.strip():
        raise HTTPException(status_code=400, detail="变量名不能为空")
    return db.upsert_variable(item.key.strip(), item.value, item.description, item.is_secret)


@router.delete("/variables/{key}")
def delete_variable(key: str):
    if not db.delete_variable(key):
        raise HTTPException(status_code=404, detail="变量不存在")
    return {"ok": True}


class MemoryItem(BaseModel):
    key: str = Field(min_length=1, max_length=80)
    content: str = Field(min_length=1, max_length=400)
    kind: str = "preference"


@router.get("/memories")
def list_memories():
    return db.list_assistant_memories(limit=50)


@router.post("/memories")
def upsert_memory(item: MemoryItem):
    kind = item.kind if item.kind in ("preference", "rule", "env") else "preference"
    if any(tok in item.content.lower() for tok in ("password", "api_key", "secret", "sk-")):
        raise HTTPException(status_code=400, detail="记忆库禁止保存密码或密钥，请使用系统保险箱")
    return db.upsert_assistant_memory(item.key, item.content, kind=kind)


@router.delete("/memories/{memory_id}")
def delete_memory(memory_id: str):
    if not db.delete_assistant_memory(memory_id):
        raise HTTPException(status_code=404, detail="记忆条目不存在")
    return {"ok": True}


@router.get("/templates")
def list_templates():
    return db.list_templates()


@router.post("/templates/upload")
async def upload_template(file: UploadFile = File(...), name: str = Form("")):
    content = await file.read()
    try:
        img = Image.open(io.BytesIO(content))
        w, h = img.size
    except Exception:
        raise HTTPException(status_code=400, detail="上传文件不是有效的图像")
    fname = f"tpl_{int(time.time() * 1000)}.png"
    out = TEMPLATES_DIR / fname
    img.convert("RGB").save(str(out), format="PNG")
    tpl = db.create_template(
        name=name.strip() or (file.filename or fname),
        filename=fname,
        width=w,
        height=h,
    )
    return tpl


@router.delete("/templates/{template_id}")
def delete_template(template_id: str):
    fname = db.delete_template(template_id)
    if not fname:
        raise HTTPException(status_code=404, detail="模板不存在")
    fp = TEMPLATES_DIR / fname
    if fp.is_file():
        try:
            fp.unlink()
        except Exception:
            pass
    return {"ok": True}


_MASK = "••••••••"


def _config_response(cfg: GlobalConfig) -> dict:
    d = cfg.model_dump()
    if d.pop("mobile_pin_auto"):
        d["mobile_pin"] = ""
    for key_field in ("ai_api_key", "audio_asr_api_key", "audio_tts_api_key"):
        if d.get(key_field):
            val = d[key_field]
            d[key_field] = "••••" + val[-4:] if len(val) > 6 else "••••••"
    for name in NETWORK_SECRETS:
        if d[name]:
            d[name] = _MASK
    return d


@router.get("/config")
def get_config():
    return _config_response(db.get_global_config())


@router.put("/config")
def save_config(cfg: GlobalConfig):
    prior = db.get_global_config()
    # Only explicit edits replace stored values. Never save the UI's placeholders.
    updates = cfg.model_dump(exclude_unset=True, exclude={"mobile_pin_auto"})
    for key_field in ("ai_api_key", "audio_asr_api_key", "audio_tts_api_key"):
        if updates.get(key_field, "").startswith("••••"):
            updates.pop(key_field)
    if "mobile_pin" in updates:
        updates["mobile_pin"] = updates["mobile_pin"].strip()
        if prior.mobile_pin_auto and not updates["mobile_pin"]:
            updates.pop("mobile_pin")
        else:
            updates["mobile_pin_auto"] = False
    for name in NETWORK_SECRETS:
        if updates.get(name) == _MASK:
            updates.pop(name)
    try:
        if "device_color" in updates:
            import re
            col = str(updates["device_color"] or "").strip()
            if not re.fullmatch(r"#[0-9a-fA-F]{6}", col):
                raise ValueError("设备标识颜色格式无效，请使用 6 位十六进制颜色如 #365ce5")
            updates["device_color"] = col.lower()
        if "device_logo" in updates:
            logo = str(updates["device_logo"] or "fold").strip()[:120] or "fold"
            updates["device_logo"] = logo
        if "connect_code" in updates and not str(updates["connect_code"] or "").strip():
            # Never erase the persistent connect_code accidentally on generic settings save.
            updates.pop("connect_code")
        if "cloud_relay_url" in updates:
            url = normalize_relay_url(updates["cloud_relay_url"])
            updates["cloud_relay_url"] = url
            if url != prior.cloud_relay_url:
                # A saved or masked key belongs to its original endpoint only.
                updates.setdefault("cloud_relay_secret", "")
        if "cloud_relay_secret" in updates:
            updates["cloud_relay_secret"] = updates["cloud_relay_secret"].strip()
        cfg = prior.model_copy(update=updates)
        relay_url, _ = relay_endpoint(cfg)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if prior.mobile_pin != cfg.mobile_pin:
        from app.core.remote import access
        try:
            access.revoke()
        except OSError as exc:
            raise HTTPException(500, "无法撤销原绑定，请检查电脑数据目录写入权限") from exc
    saved = db.save_global_config(cfg)
    hotkey_manager.reload()
    # Apply network persistence immediately when user saves relay / fixed tunnel settings
    try:
        from app.core.relay_client import relay_client
        from app.core.tunnel_engine import tunnel_manager
        from app.config import SERVER_PORT

        pin_rotated = prior.mobile_pin != saved.mobile_pin and relay_client.status()["running"]
        if pin_rotated or not saved.mobile_pin or (prior.cloud_relay_url, prior.cloud_relay_secret, prior.device_id, prior.device_name) != (
                saved.cloud_relay_url, saved.cloud_relay_secret, saved.device_id, saved.device_name):
            if relay_url:
                relay_client.start()
            else:
                relay_client.stop()
        if (prior.cloudflare_tunnel_token, prior.public_base_url) != (
                saved.cloudflare_tunnel_token, saved.public_base_url) or not saved.auto_start_tunnel:
            tunnel_manager.stop(persist=False)
        if saved.auto_start_tunnel:
            tunnel_manager.restore_on_boot(port=SERVER_PORT)
        saved = db.get_global_config()
    except Exception as exc:
        raise HTTPException(500, "设置已保存，远程连接更新失败，请在「连接手机」查看状态") from exc
    return _config_response(saved)


@router.post("/config/test-ai")
def test_ai_connection():
    try:
        bridge = AIBridge()
        reply = bridge.ask("请仅回复：OK", timeout_sec=20.0)
        supports_tools = False
        try:
            probe = bridge.chat_with_tools(
                [{"role": "user", "content": "请调用 ping_tool 工具"}],
                tools=[{
                    "type": "function",
                    "function": {
                        "name": "ping_tool",
                        "description": "Connectivity probe",
                        "parameters": {"type": "object", "properties": {}},
                    },
                }],
                timeout_sec=15.0,
                max_tokens=120,
            )
            supports_tools = bool(probe.get("tool_calls"))
        except Exception:
            supports_tools = False
        return {"ok": True, "reply": str(reply)[:120], "supports_tools": supports_tools}
    except Exception as e:
        return {"ok": False, "error": str(e)}
