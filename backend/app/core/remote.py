"""Local opt-in and input state for an attended, single-controller desktop share."""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
import secrets
import threading
import time
from contextlib import ExitStack
from pathlib import Path
from typing import Any

from app.config import DATA_DIR
from app.database import VaultCipher
from app.core.input_engine import InputEngine


def _sanitize_color(raw: Any, default: str = "#365ce5") -> str:
    val = str(raw or "").strip()
    return val.lower() if re.fullmatch(r"#[0-9a-fA-F]{6}", val) else default


def _sanitize_logo(raw: Any, default: str = "fold") -> str:
    val = str(raw or "").strip()[:120]
    return val or default


def _sanitize_kind(raw: Any, default: str = "mobile") -> str:
    val = str(raw or "").strip().lower()
    return val if val in ("desktop", "mobile", "web") else default


def _sanitize_trust_mode(raw: Any, default: str = "permanent") -> str:
    val = str(raw or "").strip().lower()
    return val if val in ("permanent", "session", "timed") else default


def signature(key: str, *parts: str) -> str:
    return hmac.new(key.encode(), "\n".join(parts).encode(), hashlib.sha256).hexdigest()


class DesktopUnavailable(RuntimeError):
    """The interactive desktop cannot currently be captured."""


class DesktopAccess:
    """Trusted mobile bindings and active remote sessions (supports multi-device)."""

    def __init__(self, path: Path | None = None) -> None:
        self.lock = threading.RLock()
        self._path = path
        self._cipher = VaultCipher() if path else None
        self._key = ""
        self._code = ""
        self.binding = ""
        self._devices: dict[str, dict[str, Any]] = {}
        self._pair_defaults = dict(direct=True, keyboard=True, shortcuts=True, clipboard=True)
        self.direct = False
        self._expires = 0.0
        self._nonces: dict[str, float] = {}
        self.keyboard = False
        self.shortcuts = False
        self.clipboard = False
        # Only the last accepted session can sign a continuation. This is
        # intentionally volatile, unlike the long-lived device binding.
        self.resume_id = ""
        self._sessions: dict[str, Any] = {}
        self._legacy_session: Any = None
        self._pending_pairs: dict[str, dict[str, Any]] = {}
        self._cursors: dict[str, dict[str, Any]] = {}
        self._control_owner: str = ""
        self._control_owner_label: str = ""
        self._control_owner_color: str = "#365ce5"
        self._control_last_input: float = 0.0
        self._control_locked: bool = False
        if path and path.exists():
            try:
                saved = json.loads(self._cipher.decrypt(path.read_text("ascii")))
                now_ts = int(time.time())
                pruned = False
                if isinstance(saved.get("devices"), dict):
                    if not saved["devices"]:
                        self._pair_defaults = {key: saved.get(key) is True for key in self._pair_defaults}
                    for b, info in saved["devices"].items():
                        if isinstance(b, str) and b and isinstance(info, dict) and len(str(info.get("key") or "")) == 64:
                            trust_mode = _sanitize_trust_mode(info.get("trust_mode"), "permanent")
                            expires_at = int(info.get("expires_at") or 0)
                            # Session-scoped grants never survive a process restart; expired timed grants are pruned.
                            if trust_mode == "session" or (expires_at > 0 and now_ts >= expires_at):
                                pruned = True
                                continue
                            kb = info.get("keyboard") is True
                            self._devices[b] = {
                                "key": info["key"],
                                "direct": info.get("direct", True) is True,
                                "control": info.get("control", True) is True,
                                "keyboard": kb,
                                "shortcuts": kb and info.get("shortcuts") is True,
                                "clipboard": info.get("clipboard", True) is True,
                                "label": str(info.get("label") or "")[:40],
                                "device_kind": _sanitize_kind(info.get("device_kind"), "mobile"),
                                "logo": _sanitize_logo(info.get("logo"), "fold"),
                                "color": _sanitize_color(info.get("color"), "#365ce5"),
                                "trust_mode": trust_mode,
                                "expires_at": expires_at,
                                "paired_at": int(info.get("paired_at") or 0),
                                "last_seen": int(info.get("last_seen") or 0),
                            }
                    latest = str(saved.get("latest") or "")
                    if latest not in self._devices and self._devices:
                        latest = next(iter(self._devices))
                    if latest in self._devices:
                        cur = self._devices[latest]
                        self.binding = latest
                        self._key = cur["key"]
                        self.direct = cur["direct"]
                        self.keyboard = cur["keyboard"]
                        self.shortcuts = cur["shortcuts"]
                        self.clipboard = cur["clipboard"]
                    if pruned and self._devices:
                        try:
                            self._save(self.binding, self._key, self.direct, self.keyboard, self.shortcuts, self.clipboard)
                        except OSError:
                            pass
                elif len(saved.get("key", "")) == 64 and saved.get("binding"):
                    b = saved["binding"]
                    kb = saved["keyboard"] is True
                    sc = kb and saved.get("shortcuts") is True
                    cb = saved.get("clipboard", True) is True
                    dr = saved["direct"] is True
                    self._devices[b] = {
                        "key": saved["key"],
                        "direct": dr,
                        "control": True,
                        "keyboard": kb,
                        "shortcuts": sc,
                        "clipboard": cb,
                        "device_kind": "mobile",
                        "logo": "fold",
                        "color": "#365ce5",
                        "trust_mode": "permanent",
                        "expires_at": 0,
                    }
                    self.binding = b
                    self.keyboard = kb
                    self.shortcuts = sc
                    self.clipboard = cb
                    self.direct = dr
                    self._key = saved["key"]
            except (OSError, ValueError, KeyError, TypeError):
                pass  # Damaged or unreadable grants never authorize a session.

    @property
    def session(self) -> Any:
        with self.lock:
            if self._legacy_session is not None:
                return self._legacy_session
            if self._sessions:
                return next(reversed(self._sessions.values()))
            return None

    @session.setter
    def session(self, value: Any) -> None:
        with self.lock:
            if value is None:
                self._legacy_session = None
                self._sessions.clear()
            else:
                self._legacy_session = value

    def add_session(self, nonce: str, sess: Any) -> None:
        with self.lock:
            self._sessions[nonce] = sess

    def get_session(self, nonce: str = "") -> Any:
        with self.lock:
            if nonce and nonce in self._sessions:
                return self._sessions[nonce]
            if self._legacy_session is not None and (not nonce or getattr(self._legacy_session, "nonce", "") == nonce):
                return self._legacy_session
            return self.session if not nonce else None

    def remove_session(self, sess: Any) -> bool:
        """Remove session and return True if no active sessions remain."""
        with self.lock:
            if self._legacy_session is sess:
                self._legacy_session = None
            removed_keys: list[str] = []
            for k, v in list(self._sessions.items()):
                if v is sess:
                    self._sessions.pop(k, None)
                    removed_keys.append(k)
            sid = getattr(sess, "session_id", "") or getattr(sess, "nonce", "")
            if sid:
                self._cursors.pop(sid, None)
                if self._control_owner == sid:
                    self._control_owner = ""
                    self._control_owner_label = ""
                    self._control_locked = False
            for rk in removed_keys:
                self._cursors.pop(rk, None)
                if self._control_owner == rk:
                    self._control_owner = ""
                    self._control_owner_label = ""
                    self._control_locked = False
            # If this was a one-time session-scoped grant and no active sessions use it anymore, expire it.
            sess_key = getattr(sess, "key", "")
            if sess_key:
                still_active = any(getattr(s, "key", "") == sess_key for s in self._sessions.values())
                if not still_active and (self._legacy_session is None or getattr(self._legacy_session, "key", "") != sess_key):
                    for b, info in list(self._devices.items()):
                        if info.get("key") == sess_key and info.get("trust_mode") == "session":
                            self._devices.pop(b, None)
                            if self.binding == b:
                                nxt_b = next(iter(self._devices), "")
                                self.binding = nxt_b
                                self._key = self._devices[nxt_b]["key"] if nxt_b else ""
                            try:
                                if self._devices:
                                    self._save(self.binding, self._key, self.direct, self.keyboard, self.shortcuts, self.clipboard)
                                elif self._path:
                                    self._path.unlink(missing_ok=True)
                            except OSError:
                                pass
                            break
            return not self.busy

    @property
    def busy(self) -> bool:
        with self.lock:
            return self._legacy_session is not None or bool(self._sessions)

    def _is_device_active_locked(self, info: dict[str, Any]) -> bool:
        exp = int(info.get("expires_at") or 0)
        return exp <= 0 or time.time() < exp

    def _prune_expired_devices_locked(self) -> None:
        now_ts = time.time()
        expired = [b for b, info in self._devices.items() if int(info.get("expires_at") or 0) > 0 and now_ts >= int(info["expires_at"])]
        if not expired:
            return
        for b in expired:
            self._devices.pop(b, None)
        if self.binding not in self._devices:
            nxt_b = next(iter(self._devices), "")
            self.binding = nxt_b
            self._key = self._devices[nxt_b]["key"] if nxt_b else ""
        try:
            if self._devices:
                self._save(self.binding, self._key, self.direct, self.keyboard, self.shortcuts, self.clipboard)
            elif self._path:
                self._path.unlink(missing_ok=True)
        except OSError:
            pass

    def device_for_key(self, key: str) -> tuple[str, dict[str, Any]] | None:
        if not key:
            return None
        with self.lock:
            self._prune_expired_devices_locked()
            for b, info in self._devices.items():
                if info.get("key") == key and self._is_device_active_locked(info):
                    return b, dict(info)
            return None

    def device_for_binding(self, binding: str) -> dict[str, Any] | None:
        if not binding:
            return None
        with self.lock:
            self._prune_expired_devices_locked()
            info = self._devices.get(binding)
            if info and self._is_device_active_locked(info):
                return dict(info)
            return None

    def update_cursor(
        self,
        session_id: str,
        *,
        binding: str = "",
        label: str = "",
        color: str = "#365ce5",
        logo: str = "fold",
        device_kind: str = "desktop",
        x: float = 0.5,
        y: float = 0.5,
        clicking: bool = False,
    ) -> None:
        if not session_id:
            return
        now = time.monotonic()
        with self.lock:
            self._cursors[session_id] = {
                "id": session_id,
                "binding": binding,
                "label": (label or "远程设备")[:40],
                "color": _sanitize_color(color),
                "logo": _sanitize_logo(logo),
                "device_kind": _sanitize_kind(device_kind, "desktop"),
                "x": max(0.0, min(1.0, float(x))),
                "y": max(0.0, min(1.0, float(y))),
                "clicking": bool(clicking),
                "updated_at": now,
            }

    def remove_cursor(self, session_id: str) -> None:
        if not session_id:
            return
        with self.lock:
            self._cursors.pop(session_id, None)
            if self._control_owner == session_id:
                self._control_owner = ""
                self._control_owner_label = ""
                self._control_locked = False

    def _find_session_by_id_locked(self, session_id: str) -> Any:
        if not session_id:
            return None
        for s in self._sessions.values():
            if getattr(s, "session_id", "") == session_id:
                return s
        if self._legacy_session is not None and getattr(self._legacy_session, "session_id", "") == session_id:
            return self._legacy_session
        return None

    def control_status(self, session_id: str = "") -> dict[str, Any]:
        """Return unified mouse/keyboard floor ownership state for multi-user collaboration."""
        with self.lock:
            owner_sess = self._find_session_by_id_locked(self._control_owner)
            if self._control_owner and (owner_sess is None or getattr(owner_sess, "closed", None) and owner_sess.closed.is_set()):
                self._control_owner = ""
                self._control_owner_label = ""
                self._control_locked = False
            return {
                "owner_id": self._control_owner,
                "owner_label": self._control_owner_label,
                "owner_color": self._control_owner_color,
                "is_owner": bool(session_id and self._control_owner == session_id),
                "locked": bool(self._control_owner and self._control_locked),
                "active_viewers": max(1, len(self._sessions) + (1 if self._legacy_session else 0)),
            }

    def claim_control(self, sess: Any, *, force: bool = False, lock: bool | None = None) -> bool:
        """Acquire or transfer the single hardware mouse/keyboard control token cleanly."""
        if not getattr(sess, "control", False):
            return False
        sid = getattr(sess, "session_id", "") or getattr(sess, "nonce", "")
        if not sid:
            return False
        now = time.monotonic()
        with self.lock:
            if self._control_owner == sid:
                self._control_last_input = now
                if lock is not None:
                    self._control_locked = bool(lock)
                self._control_owner_label = getattr(sess, "peer_label", "") or self._control_owner_label
                self._control_owner_color = getattr(sess, "peer_color", "#365ce5") or self._control_owner_color
                return True
            prev = self._find_session_by_id_locked(self._control_owner)
            if prev is not None and not (getattr(prev, "closed", None) and prev.closed.is_set()):
                if not force:
                    prev_held = bool(getattr(getattr(prev, "pointer", None), "held", ""))
                    prev_typing = bool(getattr(prev, "text_task", None))
                    if self._control_locked or prev_held or prev_typing or (now - self._control_last_input < 3.5):
                        return False
                # Safely release any held button/modifier on previous owner before transferring control.
                try:
                    prev.pointer.interrupt()
                    prev.text_stop.set()
                except Exception:
                    pass
            self._control_owner = sid
            self._control_owner_label = str(getattr(sess, "peer_label", "") or "远程设备")[:40]
            self._control_owner_color = str(getattr(sess, "peer_color", "#365ce5") or "#365ce5")
            self._control_last_input = now
            self._control_locked = bool(lock) if lock is not None else False
            return True

    def release_control(self, session_id: str) -> None:
        if not session_id:
            return
        with self.lock:
            if self._control_owner == session_id:
                self._control_owner = ""
                self._control_owner_label = ""
                self._control_locked = False

    def can_drive_hardware(self, sess: Any, op: str) -> bool:
        """Arbitrate hardware mouse/keyboard access so multiple operators never fight over the OS cursor."""
        if not getattr(sess, "control", False):
            return False
        sid = getattr(sess, "session_id", "") or getattr(sess, "nonce", "")
        if not sid:
            return False
        # Discrete intentional actions auto-claim the control floor if idle/unowned.
        if op in ("down", "middle", "scroll", "key", "chord", "text", "mod_down"):
            return self.claim_control(sess, force=False)
        with self.lock:
            if self._control_owner == sid:
                self._control_last_input = time.monotonic()
                return True
            # When solo (no other active owner), allow hover/position seamlessly.
            if not self._control_owner and op in ("hover", "position"):
                return self.claim_control(sess, force=False)
            return False

    def active_cursors(self, self_session_id: str = "") -> list[dict[str, Any]]:
        now = time.monotonic()
        with self.lock:
            stale = [sid for sid, item in self._cursors.items() if now - item["updated_at"] > 4.5]
            for sid in stale:
                self._cursors.pop(sid, None)
            return [
                {
                    "id": item["id"],
                    "binding": item["binding"],
                    "label": item["label"],
                    "color": item["color"],
                    "logo": item["logo"],
                    "device_kind": item["device_kind"],
                    "x": round(item["x"], 4),
                    "y": round(item["y"], 4),
                    "clicking": item["clicking"],
                    "self": item["id"] == self_session_id,
                }
                for item in self._cursors.values()
            ]

    def list_devices(self) -> list[dict[str, Any]]:
        with self.lock:
            self._prune_expired_devices_locked()
            active_keys = {getattr(s, "key", "") for s in self._sessions.values()}
            if self._legacy_session is not None:
                active_keys.add(getattr(self._legacy_session, "key", ""))
            rows = []
            for b, info in self._devices.items():
                rows.append({
                    "binding": b,
                    "label": info.get("label") or f"设备 · {b[-6:]}",
                    "device_kind": _sanitize_kind(info.get("device_kind"), "mobile"),
                    "logo": _sanitize_logo(info.get("logo"), "fold"),
                    "color": _sanitize_color(info.get("color"), "#365ce5"),
                    "trust_mode": _sanitize_trust_mode(info.get("trust_mode"), "permanent"),
                    "expires_at": int(info.get("expires_at") or 0),
                    "paired_at": int(info.get("paired_at") or 0),
                    "last_seen": int(info.get("last_seen") or 0),
                    "online": info["key"] in active_keys,
                    "direct": bool(info.get("direct", True)),
                    "control": bool(info.get("control", True)),
                    "keyboard": bool(info.get("keyboard", True)),
                    "shortcuts": bool(info.get("shortcuts", True)),
                    "clipboard": bool(info.get("clipboard", True)),
                })
            rows.sort(key=lambda r: (not r["online"], -r["paired_at"]))
            return rows

    def _expire_pairs_locked(self, now: float) -> None:
        self._pending_pairs = {
            pid: p for pid, p in self._pending_pairs.items() if p["expires"] > now
        }

    def pending_pairs(self) -> list[dict[str, Any]]:
        with self.lock:
            # Studio refreshes immediately after a decision. Only the phone
            # consumes that decision, even when it is no longer listed here.
            self._expire_pairs_locked(time.monotonic())
            return [
                {
                    "pending_id": pid,
                    "verify_code": p["verify_code"],
                    "label": p["label"],
                    "device_kind": p.get("device_kind", "mobile"),
                    "logo": p.get("logo", "fold"),
                    "color": p.get("color", "#365ce5"),
                    "want_permanent": bool(p.get("want_permanent", True)),
                    "created_at": p["created_at"],
                }
                for pid, p in self._pending_pairs.items() if p["status"] == "pending"
            ]

    @staticmethod
    def _pair_binding(client: str) -> str:
        return hashlib.sha256(client.strip().encode("utf-8")).hexdigest()[:32]

    def cancel_pair(self, pending_id: str, client: str) -> None:
        with self.lock:
            p = self._pending_pairs.get(pending_id)
            if p and p["status"] == "pending" and p["binding"] == self._pair_binding(client):
                del self._pending_pairs[pending_id]

    def request_pair(
        self,
        client: str,
        label: str = "",
        pin: str = "",
        expected_pin: str = "",
        *,
        device_kind: str = "mobile",
        logo: str = "fold",
        color: str = "#365ce5",
        want_permanent: bool = True,
    ) -> dict[str, Any]:
        clean_client = (client or "").strip() or secrets.token_hex(32)
        clean_kind = _sanitize_kind(device_kind, "mobile")
        default_label = "远程电脑" if clean_kind == "desktop" else "手机设备"
        clean_label = (label or default_label).strip()[:40] or default_label
        clean_logo = _sanitize_logo(logo)
        clean_color = _sanitize_color(color)
        binding = self._pair_binding(clean_client)
        with self.lock:
            now = time.monotonic()
            self._prune_expired_devices_locked()
            # Silent cryptographic re-authorization: a previously permanently/timed trusted device
            # proves possession of the 256-bit client preimage of its stored SHA-256 binding.
            if not pin and len(clean_client) >= 32:
                existing = self._devices.get(binding)
                if (
                    existing is not None
                    and self._is_device_active_locked(existing)
                    and existing.get("trust_mode") in ("permanent", "timed")
                ):
                    existing["label"] = clean_label
                    existing["device_kind"] = clean_kind
                    existing["logo"] = clean_logo
                    existing["color"] = clean_color
                    existing["last_seen"] = int(time.time())
                    self._save(self.binding, self._key, self.direct, self.keyboard, self.shortcuts, self.clipboard)
                    self._pending_pairs = {
                        pid: p for pid, p in self._pending_pairs.items() if p["binding"] != binding
                    }
                    return {
                        "status": "approved",
                        "binding": binding,
                        "key": existing["key"],
                        "trust_mode": existing["trust_mode"],
                    }
            if pin:
                if not expected_pin or not hmac.compare_digest(pin.strip().encode(), expected_pin.strip().encode()):
                    raise ValueError("连接口令不正确，请核对电脑端口令")
                key = secrets.token_hex(32)
                self._commit_device_locked(
                    binding, key, clean_label,
                    device_kind=clean_kind, logo=clean_logo, color=clean_color,
                    trust_mode="permanent" if want_permanent else "session",
                )
                # A late approval of the original scan would rotate the new key again.
                self._pending_pairs = {
                    pid: p for pid, p in self._pending_pairs.items() if p["binding"] != binding
                }
                return {"status": "approved", "binding": binding, "key": key, "trust_mode": self._devices[binding]["trust_mode"]}
            self._expire_pairs_locked(now)
            for pid, p in self._pending_pairs.items():
                if p.get("binding") == binding and p.get("status") == "pending":
                    return {"status": "pending", "pending_id": pid, "verify_code": p["verify_code"]}
            if len(self._pending_pairs) >= 16:
                raise RuntimeError("待确认配对请求过多，请先在电脑端处理")
            pid = secrets.token_urlsafe(16)
            verify_code = f"{secrets.randbelow(9000) + 1000}"
            self._pending_pairs[pid] = {
                "binding": binding,
                "label": clean_label,
                "device_kind": clean_kind,
                "logo": clean_logo,
                "color": clean_color,
                "want_permanent": bool(want_permanent),
                "verify_code": verify_code,
                "status": "pending",
                "created_at": int(time.time()),
                "expires": now + 180,
                "key": "",
            }
            return {"status": "pending", "pending_id": pid, "verify_code": verify_code}

    def approve_pair(
        self,
        pending_id: str,
        approve: bool = True,
        *,
        direct: bool | None = None,
        control: bool | None = None,
        keyboard: bool | None = None,
        shortcuts: bool | None = None,
        clipboard: bool | None = None,
        trust_mode: str | None = None,
        ttl_hours: int = 0,
    ) -> dict[str, Any]:
        with self.lock:
            p = self._pending_pairs.get(pending_id)
            if not p or p.get("expires", 0) <= time.monotonic():
                self._pending_pairs.pop(pending_id, None)
                raise LookupError("配对请求已过期，请让对方设备重新发起连接")
            if p["status"] != "pending":
                raise LookupError("配对请求已处理")
            if not approve:
                p["status"] = "rejected"
                p["expires"] = time.monotonic() + 30
                return {"ok": True, "status": "rejected"}
            key = secrets.token_hex(32)
            binding = p["binding"]
            resolved_mode = _sanitize_trust_mode(
                trust_mode if trust_mode is not None else ("permanent" if p.get("want_permanent", True) else "session"),
                "permanent",
            )
            expires_at = (int(time.time()) + max(1, int(ttl_hours)) * 3600) if (resolved_mode == "timed" and ttl_hours > 0) else 0
            self._commit_device_locked(
                binding,
                key,
                p["label"],
                device_kind=p.get("device_kind", "mobile"),
                logo=p.get("logo", "fold"),
                color=p.get("color", "#365ce5"),
                direct=direct,
                control=control,
                keyboard=keyboard,
                shortcuts=shortcuts,
                clipboard=clipboard,
                trust_mode=resolved_mode,
                expires_at=expires_at,
            )
            p["status"] = "approved"
            p["key"] = key
            p["expires"] = time.monotonic() + 60
            return {"ok": True, "status": "approved", "binding": binding, "trust_mode": resolved_mode}

    def poll_pair(self, pending_id: str) -> dict[str, Any]:
        with self.lock:
            p = self._pending_pairs.get(pending_id)
            if not p or p.get("expires", 0) <= time.monotonic():
                self._pending_pairs.pop(pending_id, None)
                return {"status": "expired"}
            status = p.get("status")
            if status == "approved":
                self._pending_pairs.pop(pending_id, None)
                # Revocation or a newer approval may have invalidated this grant.
                dev = self._devices.get(p["binding"])
                if not dev or dev.get("key") != p["key"]:
                    return {"status": "expired"}
                return {
                    "status": "approved",
                    "binding": p["binding"],
                    "key": p["key"],
                    "trust_mode": dev.get("trust_mode", "permanent"),
                }
            if status == "rejected":
                self._pending_pairs.pop(pending_id, None)
                return {"status": "rejected"}
            return {"status": "pending", "verify_code": p["verify_code"]}

    def _new_device_rights(self) -> dict[str, bool]:
        # Fixed QR and PIN pairing use the same local policy. Copy only rights,
        # never a key or label from another paired phone.
        current = self._devices.get(self.binding, self._pair_defaults)
        return {k: current[k] for k in self._pair_defaults}

    def _commit_device_locked(
        self,
        binding: str,
        key: str,
        label: str,
        *,
        device_kind: str = "mobile",
        logo: str = "fold",
        color: str = "#365ce5",
        direct: bool | None = None,
        control: bool | None = None,
        keyboard: bool | None = None,
        shortcuts: bool | None = None,
        clipboard: bool | None = None,
        trust_mode: str = "permanent",
        expires_at: int = 0,
    ) -> None:
        # A rescan rotates the key without re-enabling permissions the PC disabled unless explicitly passed.
        existed = binding in self._devices
        device = self._devices.setdefault(binding, {
            **self._new_device_rights(),
            "control": True,
            "paired_at": int(time.time()),
            "last_seen": int(time.time()),
        })
        device.update(
            key=key,
            label=label,
            device_kind=_sanitize_kind(device_kind, device.get("device_kind", "mobile")),
            logo=_sanitize_logo(logo, device.get("logo", "fold")),
            color=_sanitize_color(color, device.get("color", "#365ce5")),
            trust_mode=_sanitize_trust_mode(trust_mode, "permanent"),
            expires_at=int(expires_at or 0),
            last_seen=int(time.time()),
        )
        if direct is not None:
            device["direct"] = bool(direct)
        if control is not None:
            device["control"] = bool(control)
        elif not existed:
            device.setdefault("control", True)
        if keyboard is not None:
            device["keyboard"] = bool(keyboard)
        if shortcuts is not None:
            device["shortcuts"] = bool(device["keyboard"] and shortcuts)
        else:
            device["shortcuts"] = bool(device["keyboard"] and device.get("shortcuts", False))
        if clipboard is not None:
            device["clipboard"] = bool(clipboard)
        self.binding = binding
        self._key = key
        self.direct = device["direct"]
        self.keyboard = device["keyboard"]
        self.shortcuts = device["shortcuts"]
        self.clipboard = device["clipboard"]
        self._save(binding, key, self.direct, self.keyboard, self.shortcuts, self.clipboard)

    def update_device(
        self,
        binding: str,
        *,
        label: str | None = None,
        direct: bool | None = None,
        control: bool | None = None,
        keyboard: bool | None = None,
        shortcuts: bool | None = None,
        clipboard: bool | None = None,
        trust_mode: str | None = None,
        ttl_hours: int = 0,
    ) -> bool:
        """Update an individual device's permissions & trust durability live without disconnecting other peers."""
        with self.lock:
            dev = self._devices.get(binding)
            if not dev:
                return False
            if label is not None and label.strip():
                dev["label"] = label.strip()[:40]
            if direct is not None:
                dev["direct"] = bool(direct)
            if control is not None:
                dev["control"] = bool(control)
            if keyboard is not None:
                dev["keyboard"] = bool(keyboard)
            if shortcuts is not None:
                dev["shortcuts"] = bool(dev["keyboard"] and shortcuts)
            else:
                dev["shortcuts"] = bool(dev["keyboard"] and dev.get("shortcuts", False))
            if clipboard is not None:
                dev["clipboard"] = bool(clipboard)
            if trust_mode is not None:
                mode = _sanitize_trust_mode(trust_mode, "permanent")
                dev["trust_mode"] = mode
                if mode == "permanent":
                    dev["expires_at"] = 0
                elif mode == "timed" and ttl_hours > 0:
                    dev["expires_at"] = int(time.time()) + max(1, int(ttl_hours)) * 3600
                elif mode == "session":
                    dev["expires_at"] = 0
            if binding == self.binding:
                self.direct = dev["direct"]
                self.keyboard = dev["keyboard"]
                self.shortcuts = dev["shortcuts"]
                self.clipboard = dev["clipboard"]
            self._save(self.binding, self._key, self.direct, self.keyboard, self.shortcuts, self.clipboard)
            # Propagate updated permissions live to active sessions owned by this binding!
            target_key = dev["key"]
            for s in list(self._sessions.values()):
                if getattr(s, "key", "") == target_key and hasattr(s, "apply_device_rights"):
                    s.apply_device_rights(dev)
            if self._legacy_session is not None and getattr(self._legacy_session, "key", "") == target_key:
                if hasattr(self._legacy_session, "apply_device_rights"):
                    self._legacy_session.apply_device_rights(dev)
            return True

    def disconnect_device(self, binding: str) -> bool:
        """Disconnect active sessions for a single device while preserving its trust binding."""
        target_sessions: list[Any] = []
        with self.lock:
            dev = self._devices.get(binding)
            if not dev:
                return False
            target_key = dev["key"]
            for s in list(self._sessions.values()):
                if getattr(s, "key", "") == target_key:
                    target_sessions.append(s)
            if self._legacy_session is not None and getattr(self._legacy_session, "key", "") == target_key:
                target_sessions.append(self._legacy_session)
        for s in target_sessions:
            s.end()
        return True

    def revoke_device(self, binding: str) -> bool:
        target_sessions: list[Any] = []
        with self.lock:
            dev = self._devices.pop(binding, None)
            if not dev:
                return False
            target_key = dev["key"]
            for s in list(self._sessions.values()):
                if getattr(s, "key", "") == target_key:
                    target_sessions.append(s)
            if self._legacy_session is not None and getattr(self._legacy_session, "key", "") == target_key:
                target_sessions.append(self._legacy_session)
            if self.binding == binding:
                if self._devices:
                    nxt_b = next(iter(self._devices))
                    nxt = self._devices[nxt_b]
                    self.binding, self._key = nxt_b, nxt["key"]
                else:
                    self.binding = self._key = ""
            if self._devices:
                self._save(self.binding, self._key, self.direct, self.keyboard, self.shortcuts, self.clipboard)
            elif self._path:
                try:
                    self._path.unlink(missing_ok=True)
                except OSError:
                    pass
        for s in target_sessions:
            s.end()
        return True

    def active_connections(self) -> list[dict[str, Any]]:
        """Return live connected inbound remote controllers with identity and mode (deduplicated per device)."""
        with self.lock:
            sessions: list[Any] = list(self._sessions.values())
            if self._legacy_session is not None and self._legacy_session not in sessions:
                sessions.append(self._legacy_session)
            by_device: dict[str, dict[str, Any]] = {}
            for s in sessions:
                closed_ev = getattr(s, "closed", None)
                if closed_ev is not None and closed_ev.is_set() is True:
                    continue
                key = getattr(s, "key", "")
                binding = getattr(s, "binding", "")
                dev = self._devices.get(binding) if binding else None
                if not dev and key:
                    for b, info in self._devices.items():
                        if info.get("key") == key:
                            binding = b
                            dev = info
                            break
                sid = str(getattr(s, "session_id", "") or getattr(s, "nonce", "")[:16])
                dedup_key = binding or sid
                by_device[dedup_key] = {
                    "session_id": sid,
                    "binding": binding,
                    "label": str(getattr(s, "peer_label", "") or (dev.get("label") if dev else "") or "远程设备")[:40],
                    "device_kind": str(getattr(s, "peer_kind", "") or (dev.get("device_kind") if dev else "") or "mobile"),
                    "logo": str(getattr(s, "peer_logo", "") or (dev.get("logo") if dev else "") or "fold"),
                    "color": str(getattr(s, "peer_color", "") or (dev.get("color") if dev else "") or "#365ce5"),
                    "control": bool(getattr(s, "control", dev.get("control", True) if dev else True)),
                    "trust_mode": str(getattr(s, "trust_mode", "") or (dev.get("trust_mode") if dev else "") or "permanent"),
                }
            return list(by_device.values())

    def remote_changed_payload(self) -> dict[str, Any]:
        conns = self.active_connections()
        return {
            "busy": bool(conns),
            "active_sessions": len(conns),
            "active_connections": conns,
        }

    def status(self) -> dict:
        with self.lock:
            conns = self.active_connections()
            return {"pairing": bool(self._code and self._expires > time.monotonic()),
                    "paired": bool(self._devices), "busy": self.busy, "binding": self.binding,
                    "device_count": len(self._devices),
                    "active_sessions": len(conns),
                    "active_connections": conns,
                    "devices": self.list_devices(),
                    "pending_pairs": self.pending_pairs(),
                    "pair_defaults": self._new_device_rights(),
                    "keyboard": self.keyboard, "shortcuts": self.shortcuts, "direct": self.direct,
                    "clipboard": self.clipboard}

    def enable(self, *, keyboard: bool = False, direct: bool = True, shortcuts: bool = False,
               clipboard: bool = False) -> str:
        with self.lock:
            self._nonces.clear()
            self.keyboard = keyboard
            self.shortcuts = keyboard and shortcuts
            self.clipboard = clipboard
            self.direct = direct
            self._code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(20))
            self._expires = time.monotonic() + 3600
            return self._code

    def _save(self, binding: str, key: str, direct: bool, keyboard: bool, shortcuts: bool, clipboard: bool) -> None:
        if self._path:
            data = json.dumps(dict(
                devices=self._devices,
                latest=binding,
                key=key,
                binding=binding,
                keyboard=keyboard,
                shortcuts=shortcuts,
                direct=direct,
                clipboard=clipboard,
            ))
            temp = self._path.with_suffix(".tmp")
            temp.write_text(self._cipher.encrypt(data), encoding="ascii")
            temp.replace(self._path)

    def permissions(self, binding: str, direct: bool, keyboard: bool, shortcuts: bool, clipboard: bool = False) -> None:
        with self.lock:
            if (binding and binding not in self._devices) or self.busy:
                raise RuntimeError("请先断开远控并确认当前绑定的手机")
            sc = keyboard and shortcuts
            if not self._devices:
                # Save preferences without provisioning a key or creating a device.
                self._save("", "", direct, keyboard, sc, clipboard)
                self._pair_defaults.update(direct=direct, keyboard=keyboard, shortcuts=sc, clipboard=clipboard)
                return
            target = binding or self.binding
            for dev in self._devices.values():
                dev.update(direct=direct, keyboard=keyboard, shortcuts=sc, clipboard=clipboard)
            self._save(target, self._devices[target]["key"], direct, keyboard, sc, clipboard)
            self.direct, self.keyboard, self.shortcuts = direct, keyboard, sc
            self.clipboard = clipboard
            self.resume_id = ""

    def pair(self, nonce: str, client: str, proof: str) -> tuple[str, str]:
        with self.lock:
            now = time.monotonic()
            if (now >= min(self._nonces.pop(nonce, 0), self._expires) or not self._code
                    or not hmac.compare_digest(signature(self._code, nonce, "pair", client), proof)):
                raise PermissionError("连接二维码无效或已过期，请在电脑上重新生成")
            key = signature(self._code, nonce, "device", client)
            # Both sides can derive the ID before committing. A lost HTTP reply
            # must not leave the only valid device key stranded on the PC.
            binding = signature(self._code, nonce, "binding", client)[:32]
            self._devices[binding] = {
                "key": key,
                "direct": self.direct,
                "keyboard": self.keyboard,
                "shortcuts": self.shortcuts,
                "clipboard": self.clipboard,
            }
            self.binding, self._key = binding, key
            self._save(binding, key, self.direct, self.keyboard, self.shortcuts, self.clipboard)
            return binding, signature(key, nonce, "paired", binding)

    def disconnect(self) -> None:
        with self.lock:
            self.resume_id = ""
            self._nonces.clear()
            sessions = list(self._sessions.values())
            if self._legacy_session is not None:
                sessions.append(self._legacy_session)
        for sess in sessions:
            sess.end()

    def finish_takeover(self) -> bool:
        """Close an idle controller without cutting a drag or a text batch short."""
        with self.lock:
            sessions = list(self._sessions.values())
            if self._legacy_session is not None:
                sessions.append(self._legacy_session)
            for session in sessions:
                with session.pointer.lock:
                    if (session.pointer.held or session.pointer.held_mods or session.text_task
                            or session.unavailable):
                        return False
            self.disconnect()
            return True

    def revoke(self) -> None:
        with self.lock:
            self._key = ""
            self._code = self.binding = ""
            self._devices.clear()
            self._pending_pairs.clear()
            self.direct = False
            self._expires = 0
            self.keyboard = False
            self.shortcuts = False
            self.clipboard = False
            self._nonces.clear()
            try:
                if self._path:
                    self._path.unlink(missing_ok=True)
            finally:
                self.disconnect()

    def challenge(self, binding: str = "") -> str:
        with self.lock:
            now = time.monotonic()
            if not self._devices and (not self._code or now >= self._expires):
                raise PermissionError("请在电脑「连接手机」中生成连接二维码")
            self._nonces = {n: d for n, d in self._nonces.items() if d > now}
            if len(self._nonces) >= 64:
                raise RuntimeError("请求过于频繁，请稍后再试")
            nonce = secrets.token_urlsafe(24)
            self._nonces[nonce] = now + 45
            return nonce

    def has_binding(self, binding: str) -> bool:
        with self.lock:
            self._prune_expired_devices_locked()
            info = self._devices.get(binding)
            return bool(info) and self._is_device_active_locked(info)

    def verify(self, nonce: str, proof: str, *parts: str, consume: bool = True) -> str:
        with self.lock:
            self._prune_expired_devices_locked()
            until = self._nonces.get(nonce, 0)
            if consume:
                self._nonces.pop(nonce, None)
            if time.monotonic() >= until or not self._devices or not proof.isascii():
                raise PermissionError("设备校验失败，请检查绑定状态后重连")
            for dev in self._devices.values():
                if not self._is_device_active_locked(dev):
                    continue
                k = dev["key"]
                if hmac.compare_digest(signature(k, nonce, *parts), proof):
                    dev["last_seen"] = int(time.time())
                    return k
            raise PermissionError("设备校验失败，请检查绑定状态后重连")

    def valid(self, key: str) -> bool:
        with self.lock:
            self._prune_expired_devices_locked()
            return bool(key) and any(
                d["key"] == key and self._is_device_active_locked(d) for d in self._devices.values()
            )


access = DesktopAccess(DATA_DIR / ".remote-device")


class Pointer:
    """Apply absolute samples, never resurrect a cancelled or finished gesture."""

    MODIFIERS = frozenset(("ctrl", "alt", "shift", "win"))
    SPECIAL_KEYS = frozenset(("esc", "tab", "enter", "backspace", "space", "delete", "insert",
                              "home", "end", "pageup", "pagedown", "left", "right", "up", "down",
                              *(f"f{i}" for i in range(1, 13))))

    def __init__(self, width: int, height: int, engine: Any = None, keyboard: bool = False,
                 shortcuts: bool = False, origin_x: int = 0, origin_y: int = 0) -> None:
        self.engine = engine or InputEngine(human_like=False)
        self.width, self.height = width, height
        self.origin_x, self.origin_y = origin_x, origin_y
        self.keyboard = keyboard
        self.shortcuts = keyboard and shortcuts
        self.seq = -1
        self.gesture = -1
        self.held = ""
        self.held_mods: list[str] = []
        self._mod_down_at: dict[str, float] = {}
        self._mod_down_seq: dict[str, int] = {}
        self.last_mod_at = 0.0
        self.lock = threading.RLock()
        self.closed = False
        self.last_hold = 0.0
        self.hold_seq = -1
        self.hover_seq = -1

    def _release(self) -> None:
        if self.held:
            self.engine.mouse_up(self.held)
            self.held = ""

    def _release_mods(self) -> None:
        if self.held_mods:
            mods = list(self.held_mods)
            self.held_mods.clear()
            self._mod_down_at.clear()
            self._mod_down_seq.clear()
            for mod in reversed(mods):
                self.engine.key_up(mod)

    def _release_mod(self, mod: str, min_hold: float = 0.0) -> None:
        if mod not in self.held_mods:
            return
        down_at = self._mod_down_at.pop(mod, 0.0)
        self._mod_down_seq.pop(mod, None)
        if min_hold > 0 and down_at > 0:
            rem = min_hold - (time.monotonic() - down_at)
            if 0 < rem <= min_hold:
                time.sleep(rem)
        self.held_mods.remove(mod)
        self.engine.key_up(mod)

    def sync_mods(self, desired: list) -> None:
        """Keep PC modifier keys strictly bounded to what the phone still reports held."""
        with self.lock:
            keep = {m for m in desired if isinstance(m, str) and m in self.MODIFIERS}
            stale = [m for m in self.held_mods if m not in keep]
            for mod in reversed(stale):
                self._release_mod(mod)
            if self.held_mods:
                self.last_mod_at = time.monotonic()

    def set_bounds(self, width: int, height: int, origin_x: int = 0, origin_y: int = 0) -> None:
        with self.lock:
            self._release()
            self.width, self.height = width, height
            self.origin_x, self.origin_y = origin_x, origin_y

    def close(self) -> None:
        with self.lock:
            self.closed = True
            self._release()
            self._release_mods()

    def interrupt(self) -> None:
        """End a drag or modifier hold on transport loss without closing the controller's lease."""
        with self.lock:
            self._release()
            self._release_mods()

    def expire(self, now: float) -> bool:
        with self.lock:
            released = False
            if self.held and now - self.last_hold > .8:
                self._release()
                released = True
            if self.held_mods and now - self.last_mod_at > 20.0:
                self._release_mods()
                released = True
            return released

    def release_late(self, data: dict) -> None:
        """A delayed release may lift this button or modifier, never move it or end another gesture."""
        with self.lock:
            op = data.get("op")
            if op == "mod_up":
                mod = data.get("mod")
                seq = data.get("seq")
                if (isinstance(mod, str) and mod in self.held_mods
                        and (type(seq) is not int or seq > self._mod_down_seq.get(mod, -1))):
                    min_hold = 0.035 if (mod == "win" and isinstance(InputEngine, type) and isinstance(self.engine, InputEngine)) else 0.0
                    self._release_mod(mod, min_hold=min_hold)
                return
            if op == "cancel":
                self._release_mods()
            if (op in ("cancel", "up") and type(data.get("gesture")) is int
                    and data["gesture"] == self.gesture and self.held):
                self._release()

    def reserve_text(self, data: dict) -> bool:
        """Reserve the reliable sequence before handing text to the input worker."""
        seq, gesture, text = data.get("seq"), data.get("gesture"), data.get("text")
        mode = data.get("mode", "auto")
        max_len = 8192 if mode == "paste" else 128
        extra_ok = ("\u200d", "\u00a0", "\n", "\r", "\t") if mode == "paste" else ("\u200d", "\u00a0")
        with self.lock:
            if (self.closed or self.held or not self.keyboard
                    or type(seq) is not int or seq <= self.seq
                    or type(gesture) is not int or gesture < self.gesture
                    or mode not in ("auto", "keys", "paste")
                    or (mode == "paste" and not self.shortcuts)
                    or not isinstance(text, str) or not 0 < len(text) <= max_len
                    or not all(ch.isprintable() or ch in extra_ok for ch in text)):
                return False
            self.seq = seq
            return True

    def _chord(self, modifiers: list, key: str) -> None:
        # Execute a shortcut cleanly and release every involved modifier in reverse
        # order (including ones already pressed via mod_down), with realistic dwell
        # times so Windows Shell / Start Menu / UWP never drop Win or combo keys.
        if (not isinstance(modifiers, list) or len(modifiers) > 4
                or not all(isinstance(m, str) and m in self.MODIFIERS for m in modifiers)
                or len(set(modifiers)) != len(modifiers) or not isinstance(key, str)):
            return
        if not (key in self.SPECIAL_KEYS or (key == "win" and not modifiers)
                or (modifiers and len(key) == 1 and key.isascii()
                    and (key.isalnum() or key in "-=[]\\;',./`"))):
            return
        real_engine = isinstance(InputEngine, type) and isinstance(self.engine, InputEngine)
        with ExitStack() as release:
            def _drop(part: str, is_mod: bool) -> None:
                if is_mod and part in self.held_mods:
                    self.held_mods.remove(part)
                    self._mod_down_at.pop(part, None)
                    self._mod_down_seq.pop(part, None)
                self.engine.key_up(part)
                if real_engine and is_mod:
                    time.sleep(0.01)

            for mod in modifiers:
                if mod not in self.held_mods:
                    self.engine.key_down(mod)
                    if real_engine:
                        time.sleep(0.015)
                release.callback(_drop, mod, True)
            self.engine.key_down(key)
            release.callback(_drop, key, False)
            if real_engine:
                time.sleep(0.035 if key == "win" or "win" in modifiers else 0.025)

    def apply(self, data: dict, moves: bool = False) -> None:
        op, seq, gesture = data.get("op"), data.get("seq"), data.get("gesture")
        if type(seq) is not int or type(gesture) is not int or moves != (op in ("move","hover")):
            return
        with self.lock:
            if self.closed or gesture < self.gesture:
                return
            # Reliable holds and unordered motion can cross in flight. Moving
            # the pointer must neither discard a fresh hold nor extend it.
            if op == "hold":
                if self.held and gesture == self.gesture and seq > self.hold_seq:
                    self.hold_seq = seq
                    self.last_hold = time.monotonic()
                return
            if seq <= self.seq:
                return
            if op == "cancel":
                self._release()
                self._release_mods()
                self.seq, self.gesture = seq, gesture
                return
            if op == "mod_down" and self.shortcuts:
                mod = data.get("mod")
                if isinstance(mod, str) and mod in self.MODIFIERS:
                    self.seq = seq
                    if mod not in self.held_mods:
                        self.engine.key_down(mod)
                        self.held_mods.append(mod)
                        self._mod_down_at[mod] = time.monotonic()
                    self._mod_down_seq[mod] = seq
                    self.last_mod_at = time.monotonic()
                return
            if op == "mod_up" and self.shortcuts:
                mod = data.get("mod")
                if isinstance(mod, str) and mod in self.MODIFIERS:
                    self.seq = seq
                    min_hold = 0.035 if (mod == "win" and isinstance(InputEngine, type) and isinstance(self.engine, InputEngine)) else 0.0
                    self._release_mod(mod, min_hold=min_hold)
                return
            if op == "chord" and self.shortcuts and not self.held:
                self.seq = seq
                self._chord(data.get("modifiers"), data.get("key"))
                return
            if op == "key" and self.keyboard and not self.held:
                key = data.get("key")
                if isinstance(key, str) and key in self.SPECIAL_KEYS:
                    self.engine.key_down(key)
                    if isinstance(InputEngine, type) and isinstance(self.engine, InputEngine):
                        time.sleep(0.015)
                    self.engine.key_up(key)
                elif isinstance(key, str) and len(key) == 1 and key.isprintable():
                    self.engine._send_unicode_char(key)
                self.seq = seq
                return
            if op not in {"move", "up", "down", "scroll", "hover", "position", "middle"}:
                return
            if op in ("hover","position"):
                # An unordered hover may overtake an earlier click on the
                # reliable channel. It must never suppress that click.
                if self.held or seq <= self.hover_seq:
                    return
            elif op in ("down", "middle"):
                if self.held or gesture <= self.gesture:
                    return
            elif op == "scroll":
                if self.held:
                    return
                delta = data.get("delta")
                amount = data.get("amount")
                if delta is not None:
                    if type(delta) is not int or delta == 0 or not -720 <= delta <= 720:
                        return
                elif type(amount) is not int or amount == 0 or not -12 <= amount <= 12:
                    return
            elif gesture != self.gesture or not self.held:
                return
            u, v = data.get("x"), data.get("y")
            if not all(type(x) in (float, int) and 0 <= x <= 1 and math.isfinite(x) for x in (u, v)):
                self._release()
                return
            self.engine.move_to(
                self.origin_x + round(u * (self.width - 1)),
                self.origin_y + round(v * (self.height - 1)),
            )
            if op == "hover":
                self.hover_seq = seq
                return
            self.seq = seq
            if op == "move" and self.held and gesture == self.gesture:
                # Keep drag lease alive during continuous movement so drags never drop at 0.8s.
                self.last_hold = time.monotonic()
            elif op in ("down", "middle"):
                self.gesture = gesture
                self.hold_seq = seq
                self.last_hold = time.monotonic()
                self.held = "middle" if op == "middle" else "right" if data.get("right") is True else "left"
                self.engine.mouse_down(self.held)
                if op == "middle":
                    self._release()
            elif op == "up":
                self._release()
            elif op == "scroll":
                delta = data.get("delta")
                horizontal = data.get("horizontal") is True
                if delta is not None:
                    self.engine.scroll(clicks=0, delta=int(delta), horizontal=horizontal, smooth=False)
                else:
                    self.engine.scroll(clicks=int(data["amount"]), horizontal=horizontal, smooth=False)
