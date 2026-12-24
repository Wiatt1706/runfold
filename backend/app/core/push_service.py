"""Standards-based Web Push (VAPID + aes128gcm) delivery for background mobile alerts."""
from __future__ import annotations

import base64
import ipaddress
import json
import os
import threading
import time
from typing import Any, Optional
from urllib.parse import urlsplit

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.database import db

_P256_SPKI_LENGTH = 65


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def decode_b64url(value: str) -> bytes:
    if not isinstance(value, str) or not value:
        raise ValueError("empty base64url value")
    padded = value + "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def validate_endpoint(endpoint: str) -> str:
    clean = (endpoint or "").strip()
    parsed = urlsplit(clean)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("推送订阅地址必须是有效的 HTTPS 地址")
    host = parsed.hostname.strip().lower().strip("[]")
    if host == "localhost" or host.endswith(".local"):
        raise ValueError("推送订阅地址不能指向本机或局域网")
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise ValueError("推送订阅地址不能指向内网")
    except ValueError as exc:
        if "不能指向" in str(exc):
            raise
    return clean


def validate_subscription_keys(p256dh: str, auth: str) -> tuple[str, str]:
    p256_raw = decode_b64url(p256dh)
    auth_raw = decode_b64url(auth)
    if len(p256_raw) != _P256_SPKI_LENGTH:
        raise ValueError("p256dh 公钥长度无效")
    if len(auth_raw) != 16:
        raise ValueError("auth 密钥长度无效")
    try:
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), p256_raw)
    except Exception as exc:
        raise ValueError("p256dh 公钥无效") from exc
    return p256dh.strip(), auth.strip()


def _load_private_key(database: Any) -> ec.EllipticCurvePrivateKey:
    pem = ""
    try:
        pem = database.get_push_vapid_private()
    except Exception:
        pem = ""
    if pem:
        try:
            key = serialization.load_pem_private_key(pem.encode("utf-8"), password=None)
            if isinstance(key, ec.EllipticCurvePrivateKey):
                return key
        except Exception:
            pass
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("ascii")
    try:
        database.save_push_vapid_private(pem)
    except Exception:
        pass
    return key


def public_key(database: Any = None) -> str:
    store = database or db
    key = _load_private_key(store)
    raw = key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint,
    )
    return _b64url(raw)


def build_vapid_authorization(endpoint: str, database: Any = None) -> str:
    store = database or db
    parsed = urlsplit(endpoint)
    audience = f"{parsed.scheme}://{parsed.netloc}"
    header = _b64url(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
    claims = _b64url(json.dumps({
        "aud": audience,
        "exp": int(time.time()) + 12 * 3600,
        "sub": "mailto:runfold@localhost",
    }, separators=(",", ":")).encode())
    signing_input = f"{header}.{claims}".encode("ascii")
    key = _load_private_key(store)
    der = key.sign(signing_input, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der)
    signature = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    return f"vapid t={header}.{claims}.{_b64url(signature)}, k={public_key(store)}"


def _hkdf(ikm: bytes, salt: bytes, info: bytes, length: int) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(ikm)


def encrypt_payload(payload: bytes, p256dh: str, auth: str) -> bytes:
    """RFC 8291 aes128gcm single-record Web Push encryption."""
    ua_public = decode_b64url(p256dh)
    auth_secret = decode_b64url(auth)
    if len(ua_public) != _P256_SPKI_LENGTH or len(auth_secret) != 16:
        raise ValueError("Invalid push subscription keys")
    ua_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public)
    as_private = ec.generate_private_key(ec.SECP256R1())
    as_public = as_private.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint,
    )
    shared = as_private.exchange(ec.ECDH(), ua_key)
    key_info = b"WebPush: info\x00" + ua_public + as_public
    ikm = _hkdf(shared, auth_secret, key_info, 32)
    salt = os.urandom(16)
    cek = _hkdf(ikm, salt, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = _hkdf(ikm, salt, b"Content-Encoding: nonce\x00", 12)
    ciphertext = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)
    header = salt + (4096).to_bytes(4, "big") + bytes([len(as_public)]) + as_public
    return header + ciphertext


def _send_one(subscription: dict[str, Any], payload: bytes, database: Any) -> bool:
    endpoint = subscription["endpoint"]
    body = encrypt_payload(payload, subscription["p256dh"], subscription["auth"])
    headers = {
        "Authorization": build_vapid_authorization(endpoint, database),
        "Content-Encoding": "aes128gcm",
        "Content-Type": "application/octet-stream",
        "TTL": "86400",
        "Urgency": "high",
    }
    try:
        with httpx.Client(timeout=10.0) as client:
            response = client.post(endpoint, content=body, headers=headers)
        status = response.status_code
        if 200 <= status < 300:
            database.mark_push_result(endpoint, True)
            return True
        database.mark_push_result(endpoint, False, remove=status in (404, 410))
        return False
    except Exception:
        try:
            database.mark_push_result(endpoint, False)
        except Exception:
            pass
        return False


def notify_mobile(
    title: str, body: str, target: Optional[dict[str, Any]] = None,
    *, tag: str = "runfold", database: Any = None,
) -> None:
    """Deliver a background push to all active subscriptions without blocking callers."""
    store = database or db

    def _deliver() -> None:
        try:
            subs = store.list_push_subscriptions()
            if not subs:
                return
            message: dict[str, Any] = {
                "title": str(title or "Runfold")[:120],
                "body": str(body or "")[:800],
                "tag": tag,
            }
            if target:
                message["data"] = target
            raw = json.dumps(message, ensure_ascii=False).encode("utf-8")
            if len(raw) > 3500:
                message["body"] = str(message["body"])[: max(80, 3500 - len(json.dumps({**message, "body": ""}, ensure_ascii=False).encode("utf-8")))]
                raw = json.dumps(message, ensure_ascii=False).encode("utf-8")
            for sub in subs:
                try:
                    _send_one(sub, raw, store)
                except Exception:
                    try:
                        store.mark_push_result(sub["endpoint"], False)
                    except Exception:
                        pass
        except Exception:
            pass

    threading.Thread(target=_deliver, daemon=True, name="runfold-webpush").start()


def on_event(event: str, payload: dict[str, Any], database: Any = None) -> None:
    """Bridge workflow/mobile events to background notifications."""
    try:
        store = database or db
        if event == "approval_created":
            approval_id = str(payload.get("id") or "")
            title = f"Runfold 待审批：{payload.get('title') or '流程等待处理'}"
            parts = [str(payload.get("workflow_name") or ""), str(payload.get("prompt") or "")]
            body = " · ".join(part for part in parts if part) or str(payload.get("title") or "流程正在等待处理")
            notify_mobile(
                title, body, {"approvalId": approval_id} if approval_id else None,
                tag="approval", database=store,
            )
        elif event == "assist_created":
            notify_mobile(
                "Runfold 协助请求", str(payload.get("message") or "流程正在等待协助"),
                tag="assist", database=store,
            )
        elif event == "run_finished" and payload.get("status") == "failed":
            cfg = store.get_global_config()
            if getattr(cfg, "notify_on_run_failure", False) is not True:
                return
            run_id = str(payload.get("run_id") or "")
            if not run_id:
                return
            run = store.get_run(run_id, include_logs=False) or {}
            trigger_type = str(run.get("trigger_type") or "") if isinstance(run, dict) else ""
            if trigger_type.startswith("schedule"):
                return
            workflow_name = str(run.get("workflow_name") or payload.get("workflow_id") or "流程")
            error_message = str(payload.get("error_message") or run.get("error_message") or "执行失败")
            notify_mobile(
                f"Runfold 流程执行失败：{workflow_name}", error_message,
                tag="run-failed", database=store,
            )
    except Exception:
        pass
