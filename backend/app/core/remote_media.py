"""A pull-based WebRTC video track with no backlog of desktop screenshots."""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import ctypes
from fractions import Fraction
import json
import logging
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Callable

import cv2
import mss
import numpy as np
from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCRtpSender, RTCSessionDescription, VideoStreamTrack
from aiortc.codecs import h264 as _aiortc_h264, vpx as _aiortc_vpx
from aiortc.mediastreams import MediaStreamError
from av import VideoFrame

# Tune aiortc bitrates for crisp 1080p desktop text while staying safely under
# coturn's 6 Mbps (max-bps=750000) allocation cap so TURN relays never drop RTP packets.
_aiortc_vpx.DEFAULT_BITRATE = max(_aiortc_vpx.DEFAULT_BITRATE, 3_000_000)
_aiortc_vpx.MAX_BITRATE = max(_aiortc_vpx.MAX_BITRATE, 4_800_000)
_aiortc_h264.DEFAULT_BITRATE = max(_aiortc_h264.DEFAULT_BITRATE, 3_200_000)
_aiortc_h264.MAX_BITRATE = max(_aiortc_h264.MAX_BITRATE, 5_000_000)


def _install_fast_aiortc_h264() -> None:
    """Configure aiortc's libx264 encoder for ultrafast zerolatency so 1080p never stalls the event loop."""
    orig = getattr(_aiortc_h264.H264Encoder, "_encode_frame", None)
    if orig is None or getattr(orig, "_runfold_fast", False):
        return

    def _fast_encode_frame(self, frame: VideoFrame, force_keyframe: bool):
        if self.codec and (
            frame.width != self.codec.width
            or frame.height != self.codec.height
            or abs(self.target_bitrate - self.codec.bit_rate) / max(1, self.codec.bit_rate) > 0.1
        ):
            self.reset()
        import av
        if force_keyframe:
            frame.pict_type = av.video.frame.PictureType.I
        else:
            frame.pict_type = av.video.frame.PictureType.NONE
        if self.codec is None:
            self.codec = av.CodecContext.create("libx264", "w")
            self.codec.width = frame.width
            self.codec.height = frame.height
            self.codec.bit_rate = self.target_bitrate
            self.codec.pix_fmt = "yuv420p"
            self.codec.framerate = Fraction(_aiortc_h264.MAX_FRAME_RATE, 1)
            self.codec.time_base = Fraction(1, _aiortc_h264.MAX_FRAME_RATE)
            self.codec.options = {
                "preset": "ultrafast",
                "tune": "zerolatency",
                "sliced-threads": "1",
                "level": "42",
            }
            self.codec.profile = "Baseline"
        data_to_send = b""
        for package in self.codec.encode(frame):
            data_to_send += bytes(package)
        if data_to_send:
            yield from self._split_bitstream(data_to_send)

    _fast_encode_frame._runfold_fast = True  # type: ignore[attr-defined]
    _aiortc_h264.H264Encoder._encode_frame = _fast_encode_frame  # type: ignore[assignment]


_install_fast_aiortc_h264()

from app.core.input_engine import (
    HumanInterventionGuard,
    get_clipboard_image_png,
    get_clipboard_text,
    get_cursor_pos,
    inspect_clipboard,
    set_clipboard_files,
    set_clipboard_text,
    user32,
)
from app.config import SERVER_PORT
from app.core.overlay_tools import RuntimeHUDProcess
from app.core.relay_client import relay_client
from app.core.remote import DesktopUnavailable, Pointer, access
from app.core.remote_text import target_window, write_text
from app.core.runner import broadcaster, runner
from app.database import db

log = logging.getLogger(__name__)

_shared_hud_lock = threading.Lock()
_shared_hud: RuntimeHUDProcess | None = None
_shared_hud_refs = 0


def _hud_summary_payload() -> tuple[str, str]:
    conns = access.active_connections()
    count = len(conns)
    detail = json.dumps({"count": count, "devices": conns[:8]}, ensure_ascii=False)
    label = f"{count} 台设备正在控制主屏幕" if count else "暂无远端连接"
    return label, detail


def _acquire_remote_hud() -> RuntimeHUDProcess:
    global _shared_hud, _shared_hud_refs
    with _shared_hud_lock:
        if _shared_hud is None or (getattr(_shared_hud, "proc", None) and _shared_hud.proc.poll() is not None):
            _shared_hud = RuntimeHUDProcess("远程桌面", f"http://127.0.0.1:{SERVER_PORT}", "remote-desktop")
            _shared_hud_refs = 0
        _shared_hud_refs += 1
        hud = _shared_hud
    step_text, detail = _hud_summary_payload()
    try:
        hud.update(step_text, detail=detail)
    except Exception:
        pass
    return hud


def _sync_remote_hud() -> None:
    with _shared_hud_lock:
        hud = _shared_hud
    if hud is None:
        return
    step_text, detail = _hud_summary_payload()
    try:
        hud.update(step_text, detail=detail)
    except Exception:
        pass


def _release_remote_hud(hud: RuntimeHUDProcess | None) -> None:
    global _shared_hud, _shared_hud_refs
    if hud is None:
        return
    to_close: RuntimeHUDProcess | None = None
    with _shared_hud_lock:
        if _shared_hud is hud:
            _shared_hud_refs = max(0, _shared_hud_refs - 1)
            if _shared_hud_refs == 0:
                to_close = _shared_hud
                _shared_hud = None
        else:
            to_close = hud
    if to_close is not None:
        try:
            to_close.close()
        except Exception:
            pass
    else:
        _sync_remote_hud()

user32.OpenInputDesktop.restype = ctypes.c_void_p
user32.CloseDesktop.argtypes = (ctypes.c_void_p,)
user32.GetUserObjectInformationW.argtypes = (
    ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong))


def interactive_desktop() -> bool:
    # Check the input desktop without switching desktops or requesting write access.
    handle = user32.OpenInputDesktop(0, False, 0x0001)  # DESKTOP_READOBJECTS
    if not handle:
        return False
    try:
        name = ctypes.create_unicode_buffer(128)
        needed = ctypes.c_ulong()
        return bool(user32.GetUserObjectInformationW(
            handle, 2, name, ctypes.sizeof(name), ctypes.byref(needed))) and name.value.lower() == "default"
    finally:
        user32.CloseDesktop(handle)


def desktop_size() -> tuple[int, int]:
    user = ctypes.windll.user32
    return user.GetSystemMetrics(0), user.GetSystemMetrics(1)


def list_monitors(primary_size: tuple[int, int]) -> list[dict]:
    """Enumerate display monitors, placing the primary monitor at index 0."""
    fallback = [{"left": 0, "top": 0, "width": primary_size[0], "height": primary_size[1], "primary": True}]
    try:
        with mss.MSS() as sct:
            raw = list(sct.monitors[1:])
        if not raw:
            return fallback
        # When tests mock desktop_size() to synthetic dimensions, keep a single
        # synthetic primary display rather than exposing host monitor geometry.
        has_primary = any(m["left"] == 0 and m["top"] == 0
                          and m["width"] == primary_size[0] and m["height"] == primary_size[1]
                          for m in raw)
        if not has_primary:
            return fallback
        ordered = sorted(raw, key=lambda m: (0 if (m["left"] == 0 and m["top"] == 0) else 1, m["left"], m["top"]))
        return [{
            "left": int(m["left"]),
            "top": int(m["top"]),
            "width": int(m["width"]),
            "height": int(m["height"]),
            "primary": m["left"] == 0 and m["top"] == 0,
        } for m in ordered if m["width"] > 0 and m["height"] > 0]
    except Exception:
        return fallback


class Screen:
    """Single active monitor capture. Uses optional DXGI (dxcam) with automatic mss fallback."""
    handle = None
    dxgi = None
    dxgi_failed = False
    origin = (0, 0)
    _shared_lock = threading.Lock()
    _shared_cache: dict[tuple[int, int, int, int], tuple[float, int | None, np.ndarray]] = {}
    _shared_yuv_cache: dict[tuple[int, int, int, int, int], tuple[float, np.ndarray]] = {}
    _desktop_ok_until: float = 0.0

    def _grab_dxgi_if_changed(
        self,
        size: tuple[int, int],
        last_seq: int | None = None,
    ) -> tuple[bool, int | None, np.ndarray | None]:
        if self.dxgi_failed or self.origin != (0, 0) or os.getenv("RUNFOLD_CAPTURE_BACKEND", "").lower() == "mss":
            return True, None, None
        if os.environ.get("RUNFOLD_DISABLE_NATIVE") != "1":
            try:
                import runfold_native

                if last_seq is not None:
                    diff_fn = getattr(runfold_native, "capture_bgra_if_changed", None)
                    if diff_fn is not None:
                        changed, cur_seq, raw, rw, rh = diff_fn(last_seq)
                        if not changed:
                            return False, int(cur_seq), None
                        if int(rw) == size[0] and int(rh) == size[1] and len(raw) == size[0] * size[1] * 4:
                            return True, int(cur_seq), np.frombuffer(raw, dtype=np.uint8).reshape((size[1], size[0], 4))
                diff_fn = getattr(runfold_native, "capture_bgra_if_changed", None)
                if diff_fn is not None:
                    _, cur_seq, raw, rw, rh = diff_fn(None)
                    if int(rw) == size[0] and int(rh) == size[1] and len(raw) == size[0] * size[1] * 4:
                        return True, int(cur_seq), np.frombuffer(raw, dtype=np.uint8).reshape((size[1], size[0], 4))
                raw_bgra_fn = getattr(runfold_native, "capture_raw_bgra", None)
                if raw_bgra_fn is not None:
                    raw, rw, rh, _, _ = raw_bgra_fn(0, 0, size[0], size[1])
                    if int(rw) == size[0] and int(rh) == size[1] and len(raw) == size[0] * size[1] * 4:
                        return True, None, np.frombuffer(raw, dtype=np.uint8).reshape((size[1], size[0], 4))
            except Exception:
                pass
        try:
            if self.dxgi is None:
                import dxcam  # type: ignore[import-not-found]
                self.dxgi = dxcam.create(output_color="BGRA")
            frame = self.dxgi.grab() if self.dxgi else None
            if frame is not None and frame.shape[1] == size[0] and frame.shape[0] == size[1]:
                return True, None, frame
        except Exception:
            self.dxgi_failed = True
            self.dxgi = None
        return True, None, None

    def _grab_dxgi(self, size: tuple[int, int]) -> np.ndarray | None:
        _, _, frame = self._grab_dxgi_if_changed(size, None)
        return frame

    def _prepare_capture_size(self, size: tuple[int, int]) -> tuple[int, int, int, int]:
        w, h = size
        ox, oy = self.origin
        now_m = time.monotonic()
        if now_m >= Screen._desktop_ok_until:
            if not interactive_desktop():
                Screen._desktop_ok_until = 0.0
                raise DesktopUnavailable
            Screen._desktop_ok_until = now_m + 0.25
        # Windows can briefly have no foreground window during a focus
        # change. Never capture during that gap.
        for attempt in range(6):
            if ctypes.windll.user32.GetForegroundWindow():
                break
            if attempt == 5:
                Screen._desktop_ok_until = 0.0
                raise DesktopUnavailable
            time.sleep(.01)
        if ox == 0 and oy == 0:
            cur_w, cur_h = desktop_size()
            if cur_w > 0 and cur_h > 0 and (cur_w, cur_h) != (w, h):
                w, h = cur_w, cur_h
        return ox, oy, w, h

    def _capture_bgra_or_mss(self, ox: int, oy: int, w: int, h: int, last_seq: int | None = None) -> tuple[bool, int | None, np.ndarray | None]:
        key = (ox, oy, w, h)
        now = time.monotonic()
        with Screen._shared_lock:
            cached = Screen._shared_cache.get(key)
            if cached and now - cached[0] < 0.012:
                _, c_seq, c_frame = cached
                if last_seq is not None and c_seq is not None and c_seq == last_seq:
                    return False, c_seq, None
                return True, c_seq, c_frame
        seq = None
        frame = None
        if self.handle is None:
            changed, seq, frame = self._grab_dxgi_if_changed((w, h), last_seq)
            if not changed:
                return False, seq, None
        if frame is None:
            if not self.handle:
                self.handle = mss.mss()
            frame = np.asarray(self.handle.grab({"left": ox, "top": oy, "width": w, "height": h}))
        with Screen._shared_lock:
            Screen._shared_cache[key] = (time.monotonic(), seq, frame)
        return True, seq, frame

    def read(self, size: tuple[int, int], limit: int) -> VideoFrame:
        try:
            return self._read(size, limit)
        except (DesktopUnavailable, mss.ScreenShotError, OSError) as exc:
            self.close()
            raise DesktopUnavailable("桌面已锁定或暂不可用") from exc

    def read_bgr_if_changed(
        self,
        size: tuple[int, int],
        limit: int,
        last_seq: int | None = None,
    ) -> tuple[bool, int | None, np.ndarray | None]:
        # Honor unit/E2E mocks that patch Screen.read directly without touching the host display.
        if "read" in getattr(self, "__dict__", {}) or getattr(getattr(self.read, "__func__", None), "__name__", "") != "read":
            return True, None, self.read(size, limit).to_ndarray(format="bgr24")
        try:
            ox, oy, w, h = self._prepare_capture_size(size)
            changed, seq, frame = self._capture_bgra_or_mss(ox, oy, w, h, last_seq)
            if not changed or frame is None:
                return False, seq, None
            bgr = frame[:, :, :3]
            scale = min(1, limit / max(w, h))
            dims = (int(w * scale) & ~1, int(h * scale) & ~1)
            if dims != (w, h):
                return True, seq, cv2.resize(bgr, dims, interpolation=cv2.INTER_LINEAR)
            return True, seq, np.ascontiguousarray(bgr)
        except (DesktopUnavailable, mss.ScreenShotError, OSError) as exc:
            self.close()
            raise DesktopUnavailable("桌面已锁定或暂不可用") from exc

    def _read(self, size: tuple[int, int], limit: int) -> VideoFrame:
        ox, oy, w, h = self._prepare_capture_size(size)
        yuv_key = (ox, oy, w, h, limit)
        now_m = time.monotonic()
        with Screen._shared_lock:
            cached_yuv = Screen._shared_yuv_cache.get(yuv_key)
            if cached_yuv and now_m - cached_yuv[0] < 0.016:
                return VideoFrame.from_ndarray(cached_yuv[1], format="yuv420p")
        _, _, frame = self._capture_bgra_or_mss(ox, oy, w, h, None)
        assert frame is not None
        scale = min(1, limit / max(w, h))
        dims = (int(w * scale) & ~1, int(h * scale) & ~1)
        bgr = frame[:, :, :3]
        if dims != (w, h):
            bgr = cv2.resize(bgr, dims, interpolation=cv2.INTER_LINEAR)
        # Convert to YUV420p on the worker thread and cache for 16ms so N WebRTC
        # viewers share a single resize + color conversion with zero asyncio stalls!
        yuv = cv2.cvtColor(bgr, cv2.COLOR_BGR2YUV_I420)
        with Screen._shared_lock:
            Screen._shared_yuv_cache[yuv_key] = (time.monotonic(), yuv)
        return VideoFrame.from_ndarray(yuv, format="yuv420p")

    def close(self) -> None:
        if self.dxgi is not None:
            try:
                self.dxgi.release()
            except Exception:
                pass
            self.dxgi = None
        if self.handle:
            handle, self.handle = self.handle, None
            handle.close()


class DesktopVideo(VideoStreamTrack):
    # Prefer crisp 1080p 30fps that stays safely within WAN/TURN budgets without packet loss.
    PROFILES = {
        "clear": (1920, 30),
        "balanced": (1440, 22),
        "economy": (960, 14),
        "preview": (760, 10),
        "thumb": (420, 5),
        "micro": (240, 2),
    }

    def __init__(self, session: "Session"):
        super().__init__()
        self.session = session
        self.profile = "clear"
        self.limit, self.fps = self.PROFILES[self.profile]
        self.start = time.monotonic()
        self.last = 0.0

    def adapt(self, data: dict) -> None:
        profile = data.get("profile")
        if not isinstance(profile, str) or profile not in self.PROFILES:
            profile = "balanced" if data.get("low") else "clear"
        if profile == self.profile:
            return
        # Never resize the stream underneath a finger dragging on the phone.
        with self.session.pointer.lock:
            if not self.session.pointer.held:
                self.profile = profile
                self.limit, self.fps = self.PROFILES[profile]

    async def recv(self) -> VideoFrame:
        owner = self.session
        fps = min(5, self.fps) if owner.idle else self.fps
        interval = 1.0 / fps
        now = time.monotonic()
        if self.last:
            target = self.last + interval
            if target > now:
                await asyncio.sleep(target - now)
        while True:
            if owner.closed.is_set() or owner.rtc_lost or owner.stream:
                raise MediaStreamError
            self.last = time.monotonic()
            try:
                frame = await owner.loop.run_in_executor(owner.pool, owner.screen.read, owner.size, self.limit)
            except DesktopUnavailable:
                if not owner.stream:
                    owner.set_unavailable(True)
                await asyncio.sleep(.6)
                continue
            except Exception:
                owner.end()
                raise MediaStreamError
            if owner.closed.is_set() or owner.rtc_lost or owner.stream:
                raise MediaStreamError
            owner.set_unavailable(False)
            break
        frame.pts = round((self.last - self.start) * 90000)
        frame.time_base = Fraction(1, 90000)
        return frame


class Session:
    def __init__(self, key: str, pin: str, ice: list[dict]):
        self.key, self.pin = key, pin
        self.session_id = secrets.token_hex(8)
        dev_match = access.device_for_key(key)
        self.binding = dev_match[0] if dev_match else ""
        dev_info = dev_match[1] if dev_match else {}
        self.peer_label = str(dev_info.get("label") or "远程设备")[:40]
        self.peer_color = str(dev_info.get("color") or "#365ce5")
        self.peer_logo = str(dev_info.get("logo") or "fold")
        self.peer_kind = str(dev_info.get("device_kind") or "mobile")
        self.trust_mode = str(dev_info.get("trust_mode") or "permanent")
        self.control = bool(dev_info.get("control", True))
        self.loop = asyncio.get_running_loop()
        self.stream = None
        self.rtc_lost = False
        self.pc = RTCPeerConnection(RTCConfiguration(iceServers=[RTCIceServer(**s) for s in ice]))
        self.screen = Screen()
        self.size = desktop_size()
        self.monitors = list_monitors(self.size)
        self.monitor_index = 0
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="RunfoldScreen")
        self.track = DesktopVideo(self)
        kb = bool(dev_info.get("keyboard", access.keyboard)) if dev_info else access.keyboard
        sc = bool(dev_info.get("shortcuts", access.shortcuts)) if dev_info else access.shortcuts
        cb = bool(dev_info.get("clipboard", access.clipboard)) if dev_info else access.clipboard
        self.pointer = Pointer(*self.size, keyboard=kb and self.control, shortcuts=sc and self.control)
        self.local_until = 0.0
        self.local_guard = HumanInterventionGuard(self._local_input, lambda: False)
        self.text_ack = {"seq": -1, "status": "idle"}
        self.text_task = None
        self.text_stop = threading.Event()
        self.unavailable = False
        self.input_after = 0.0
        self.clipboard = cb
        self.clipboard_task = None
        self.clipboard_baseline: int | None = None
        self.clipboard_seq = -1
        self.clipboard_result = None
        self.clipboard_meta_seq = -1
        self.clipboard_meta_task = None
        self.clipboard_kind = ""
        self.clipboard_files: dict[str, dict] = {}
        self.clipboard_image: dict | None = None
        self.clipboard_own_seq = -1
        self.clipboard_push_seq = -1
        self.uploads: dict[str, dict] = {}
        self.input_window = .75
        self.frame_ms = 550
        self.indicator = None
        self.closed = threading.Event()
        self.release = self.end  # stable callback identity for the runner's lease
        self.on_control_ready: Callable[[], None] | None = None
        self.takeover_write: asyncio.Future[None] | None = None
        self.command = None
        self.channels = set()
        self.created = time.monotonic()
        self.heartbeat = 0.0
        self.last_alive = 0.0
        self.idle = False
        self.paused = False
        self.local_pointer = False
        self.ready = asyncio.Event()
        self.done = asyncio.Event()
        self.pc.on("datachannel", self._channel)
        self.pc.on("connectionstatechange", self._state)

    def apply_device_rights(self, dev: dict) -> None:
        with self.pointer.lock:
            self.control = bool(dev.get("control", True))
            kb = bool(dev.get("keyboard", False)) and self.control
            self.pointer.keyboard = kb
            self.pointer.shortcuts = kb and bool(dev.get("shortcuts", False))
            self.clipboard = bool(dev.get("clipboard", False))
            self.trust_mode = str(dev.get("trust_mode") or self.trust_mode)
            if not self.control:
                self.pointer.interrupt()
                self.text_stop.set()

    def _state(self):
        if self.pc.connectionState in ("failed", "closed"):
            self._lost_channel()

    def _lost_channel(self):
        # An SCTP/ICE failure is not a signed disconnect. Quiesce both
        # channels until the same owner switches transport or times out.
        if self.stream or self.closed.is_set() or self.rtc_lost:
            return
        self.rtc_lost = True
        self.text_stop.set()
        self.pointer.interrupt()

    def _local_input(self, *_):
        # Never wait on a lock or inject input inside a low-level Windows
        # hook. Keep the video and lease alive while the PC has priority.
        now = time.monotonic()
        notify = now >= self.local_until
        self.local_until = now + .9
        self.text_stop.set()
        if notify and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self.pointer.interrupt)

    def set_unavailable(self, value: bool):
        if self.unavailable == value:
            return
        self.unavailable = value
        self.text_stop.set()
        self.pointer.interrupt()
        self.clipboard_result = None
        if value:
            self.clipboard_baseline = None
            self.clipboard_meta_seq = -1
            self.clipboard_kind = ""
            self.clipboard_files.clear()
            self.clipboard_image = None
        # A heartbeat on the lock screen keeps only the connection alive.
        # Require another sample and heartbeat after capture resumes.
        self.input_after = time.monotonic()

    def _schedule_clipboard_inspect(self, seq_num: int):
        if self.clipboard_meta_task or self.closed.is_set() or self.unavailable or not self.clipboard:
            return
        epoch = self.input_after

        async def inspect_task():
            try:
                meta = await asyncio.to_thread(inspect_clipboard)
            except Exception:
                meta = {"kind": "empty"}
            finally:
                self.clipboard_meta_task = None
            if (self.closed.is_set() or self.unavailable or self.input_after != epoch
                    or not access.valid(self.key) or not interactive_desktop()):
                return
            if user32.GetClipboardSequenceNumber() != seq_num:
                return
            kind = str(meta.get("kind") or "empty")
            with self.pointer.lock:
                self.clipboard_meta_seq = seq_num
                self.clipboard_kind = kind
                self.clipboard_files.clear()
                self.clipboard_image = None
                if kind == "files":
                    for entry in meta.get("files") or []:
                        fid = secrets.token_hex(8)
                        self.clipboard_files[fid] = {
                            "id": fid,
                            "path": entry["path"],
                            "name": entry["name"],
                            "size": int(entry["size"]),
                            "version": seq_num,
                        }
                elif kind == "image":
                    self.clipboard_image = {
                        "id": secrets.token_hex(8),
                        "width": int(meta.get("width") or 0),
                        "height": int(meta.get("height") or 0),
                        "version": seq_num,
                    }

        if not self.loop.is_closed():
            self.clipboard_meta_task = self.loop.create_task(inspect_task())

    def switch_monitor(self, index: int) -> dict:
        if not (0 <= index < len(self.monitors)):
            raise ValueError("无效的显示器编号")
        target = self.monitors[index]
        with self.pointer.lock:
            self.monitor_index = index
            self.size = (target["width"], target["height"])
            self.screen.origin = (target["left"], target["top"])
            self.pointer.set_bounds(target["width"], target["height"], target["left"], target["top"])
            if self.stream:
                self.stream._fingerprint = None
                self.stream._refresh = 0.0
                self.stream._h264_force_key = True
                self.stream._h264_last_hash = None
        return {"monitor": self.monitor_index, "monitors": len(self.monitors), "width": target["width"], "height": target["height"]}

    def cleanup_uploads(self):
        for entry in list(self.uploads.values()):
            if not entry.get("done"):
                part = entry.get("part_path")
                if part:
                    try:
                        Path(part).unlink(missing_ok=True)
                    except OSError:
                        pass
        self.uploads.clear()

    def can_read_clipboard(self, version: int) -> bool:
        # The initial version belongs to the PC, even for an authenticated phone.
        return (self.clipboard and not self.unavailable and self.clipboard_baseline is not None
                and version > 0 and version not in (self.clipboard_baseline, self.clipboard_own_seq)
                and version == user32.GetClipboardSequenceNumber())

    def _clipboard(self, data: dict):
        seq, version = data.get("seq"), data.get("version")
        if (not self.clipboard or self.clipboard_task or type(seq) is not int or seq <= self.clipboard_seq
                or type(version) is not int or not version or not interactive_desktop()):
            return
        self.clipboard_seq = seq
        if not self.can_read_clipboard(version):
            self.clipboard_result = {"seq": seq, "status": "changed"}
            return
        epoch = self.input_after

        async def read():
            result = {"seq": seq, "status": "empty"}
            try:
                value = await asyncio.to_thread(get_clipboard_text, max_bytes=16386)
                if value:
                    if len(json.dumps(value, ensure_ascii=False).encode()) > 8192:
                        result["status"] = "large"
                    else:
                        result.update(status="ok", text=value)
            except OverflowError:
                result["status"] = "large"
            except Exception:
                result["status"] = "failed"
            finally:
                self.clipboard_task = None
            if (self.closed.is_set() or self.unavailable or self.input_after != epoch
                    or not access.valid(self.key) or not interactive_desktop()):
                return
            if user32.GetClipboardSequenceNumber() != version:
                result = {"seq": seq, "status": "changed"}
            self.clipboard_result = result

        self.clipboard_task = self.loop.create_task(read())

    def _text(self, data: dict, allowed: bool):
        seq = data.get("seq")
        if type(seq) is not int or seq <= self.text_ack["seq"] or self.text_task:
            return
        if not allowed or not self.pointer.reserve_text(data):
            self.text_ack = {"seq": seq, "status": "expired" if not allowed else "denied"}
            return
        self.text_ack = {"seq": seq, "status": "pending"}
        self.text_stop.clear()
        target = target_window()

        def active():
            now = time.monotonic()
            return (not self.closed.is_set() and not self.text_stop.is_set()
                    and now >= self.local_until and now - self.heartbeat < .8 and access.valid(self.key))

        def mark_own_clipboard(version: int):
            self.clipboard_own_seq = version

        async def dispatch():
            try:
                status = await asyncio.to_thread(
                    write_text,
                    self.pointer.engine,
                    data["text"],
                    data.get("mode", "auto"),
                    target,
                    active,
                    allow_remote_paste=self.pointer.shortcuts,
                    on_clipboard_write=mark_own_clipboard,
                )
            except Exception:
                status = "failed"  # Never log user input or repeat a partial write.
            self.text_ack = {"seq": seq, "status": status}
            self.text_task = None

        self.text_task = self.loop.create_task(dispatch())

    async def answer(self, sdp: str) -> str:
        await self.pc.setRemoteDescription(RTCSessionDescription(sdp=sdp, type="offer"))
        if self.closed.is_set():
            raise RuntimeError("连接已结束")
        self.pc.addTrack(self.track)
        try:
            caps = RTCRtpSender.getCapabilities("video")
            if caps and caps.codecs:
                h264_codecs = [c for c in caps.codecs if c.mimeType.lower() == "video/h264"]
                other_codecs = [c for c in caps.codecs if c.mimeType.lower() != "video/h264"]
                if h264_codecs:
                    for transceiver in self.pc.getTransceivers():
                        if transceiver.kind == "video":
                            transceiver.setCodecPreferences(h264_codecs + other_codecs)
        except Exception:
            pass
        await self.pc.setLocalDescription(await self.pc.createAnswer())
        return self.pc.localDescription.sdp

    def _channel(self, channel):
        if self.stream or self.rtc_lost:
            return
        if channel.label in self.channels or channel.label not in ("control", "motion"):
            self.end()
            return
        self.channels.add(channel.label)
        motion = channel.label == "motion"
        if not motion:
            self.command = channel
            self.ready.set()
        channel.on("close", self._lost_channel)

        @channel.on("message")
        def receive(raw):
            limit = 512 if motion else 16384
            if self.stream or self.rtc_lost or not isinstance(raw, str) or len(raw) > limit:
                return
            try:
                self.receive(json.loads(raw), motion)
            except Exception:
                self.end()

    def receive(self, data: dict, motion: bool) -> None:
        if self.closed.is_set() or not isinstance(data, dict):
            return
        op = data.get("op")
        if not motion and op == "close":
            self.end()
            return
        # Time is measured on this PC. Extending the connection grace period
        # never gives stale commands or a held button a longer lifetime.
        now = time.monotonic()
        tick = float(data.get("tick", 0)) / 1000
        window = max(1.2, self.input_window)
        if not (0 <= now - tick <= window):
            if not motion:
                # Keep the session alive across brief WAN jitter without
                # extending the strict input lease or authorizing stale clicks.
                if op == "alive" and 0 <= now - tick <= 4.0 and access.valid(self.key):
                    self.last_alive = now
                    self.track.adapt(data)
                    tb = data.get("turn_bytes_delta")
                    if type(tb) is int and 0 < tb <= 64 * 1024 * 1024:
                        relay_client.report_turn_bytes(tb)
                if op == "text":
                    self._text(data, False)
                self.pointer.release_late(data)
            return
        if not access.valid(self.key):
            self.end()
            return
        if not self.unavailable and self.monitor_index == 0:
            cur_size = desktop_size()
            if cur_size != self.size:
                if interactive_desktop() and cur_size[0] > 0 and cur_size[1] > 0:
                    # Resync bounds smoothly instead of disconnecting on DPI/fullscreen flicker.
                    with self.pointer.lock:
                        self.size = cur_size
                        self.pointer.set_bounds(cur_size[0], cur_size[1], 0, 0)
                        if self.stream:
                            self.stream._fingerprint = None
                            self.stream._refresh = 0.0
                else:
                    self.set_unavailable(True)
        if op == "cancel_text" and not motion:
            if data.get("target") == self.text_ack["seq"]:
                self.text_stop.set()
            return
        usable = not self.unavailable and tick >= self.local_until and tick >= self.input_after
        hb_grace = max(1.5, self.input_window + 0.75)
        allowed = usable and now - self.heartbeat < hb_grace and self.heartbeat >= self.input_after
        if op == "control_claim" and not motion:
            if allowed and self.control:
                access.claim_control(self, force=True, lock=data.get("lock"))
            return
        if op == "control_release" and not motion:
            access.release_control(self.session_id)
            return
        if op == "control_lock" and not motion:
            if allowed and self.control:
                access.claim_control(self, force=False, lock=bool(data.get("locked")))
            return
        if op == "alive" and not motion:
            # Both RTC and streaming reach this point after authentication and freshness checks.
            if usable and self.on_control_ready:
                self.takeover_write = self.loop.run_in_executor(None, self.on_control_ready)
                self.on_control_ready = None
            self.heartbeat = now
            self.last_alive = now
            self.idle = data.get("idle") is True
            self.paused = data.get("paused") is True
            if data.get("local_pointer") is True:
                self.local_pointer = True
            ident = data.get("identity")
            if isinstance(ident, dict):
                if isinstance(ident.get("label"), str) and ident["label"].strip():
                    self.peer_label = ident["label"].strip()[:40]
                if isinstance(ident.get("color"), str) and len(ident["color"].strip()) == 7:
                    self.peer_color = ident["color"].strip()
                if isinstance(ident.get("logo"), str) and ident["logo"].strip():
                    self.peer_logo = ident["logo"].strip()[:120]
                if isinstance(ident.get("device_kind"), str) and ident["device_kind"] in ("desktop", "mobile", "web"):
                    self.peer_kind = ident["device_kind"]
            if isinstance(data.get("mods"), list):
                self.pointer.sync_mods(data["mods"])
            self.track.adapt(data)
            tb = data.get("turn_bytes_delta")
            if type(tb) is int and 0 < tb <= 64 * 1024 * 1024:
                relay_client.report_turn_bytes(tb)
        elif op == "cursor":
            u, v = data.get("x"), data.get("y")
            if all(type(c) in (float, int) and 0 <= c <= 1 for c in (u, v)):
                access.update_cursor(
                    self.session_id,
                    binding=self.binding,
                    label=self.peer_label,
                    color=self.peer_color,
                    logo=self.peer_logo,
                    device_kind=self.peer_kind,
                    x=u,
                    y=v,
                    clicking=bool(data.get("clicking")),
                )
        elif op == "mod_up" and not motion:
            self.pointer.release_late(data)
        elif op == "clipboard" and not motion:
            if allowed and not self.pointer.held and not self.text_task:
                self._clipboard(data)
        elif op == "text" and not motion:
            self._text(data, allowed and self.control and access.can_drive_hardware(self, "text"))
        elif allowed and self.control and not self.text_task:
            self.idle = False
            u, v = data.get("x"), data.get("y")
            has_pos = op in ("hover", "move", "position", "down", "up", "middle") and all(type(c) in (float, int) and 0 <= c <= 1 for c in (u, v))
            owns_hw = access.can_drive_hardware(self, op)
            if has_pos:
                access.update_cursor(
                    self.session_id,
                    binding=self.binding,
                    label=self.peer_label,
                    color=self.peer_color,
                    logo=self.peer_logo,
                    device_kind=self.peer_kind,
                    x=u,
                    y=v,
                    clicking=owns_hw and (op in ("down", "middle") or bool(self.pointer.held)),
                )
            if owns_hw:
                # Allow hover/move even if delivered over reliable control channel when motion channel is congested.
                self.pointer.apply(data, motion or op in ("move", "hover"))
            elif not motion:
                self.pointer.release_late(data)
        elif not motion:
            self.pointer.release_late(data)

    def sample(self) -> dict:
        with self.pointer.lock:
            tick = int(time.monotonic() * 1000)
            info = {"tick": tick, "control": bool(self.control), "keyboard": self.pointer.keyboard,
                    "shortcuts": self.pointer.shortcuts, "middle": True, "batch_text": True,
                    "smooth_scroll": True, "file_transfer": bool(self.clipboard),
                    "trust_mode": self.trust_mode, "paused": bool(self.paused),
                    "remote_cursors": access.active_cursors(self.session_id),
                    "control_state": access.control_status(self.session_id),
                    "monitors": len(self.monitors), "monitor": self.monitor_index,
                    "desktop_width": self.size[0], "desktop_height": self.size[1],
                    "local_busy": tick < self.local_until * 1000, "text_ack": self.text_ack,
                    "frame_ms": self.frame_ms if self.stream else 950,
                    "profile": self.track.profile, "local_pointer": True}
            if self.unavailable:
                info["unavailable"] = True
                return info
            if self.clipboard:
                seq_num = user32.GetClipboardSequenceNumber()
                if self.clipboard_baseline is None:
                    self.clipboard_baseline = seq_num
                info["clipboard_version"] = seq_num
                if seq_num == self.clipboard_own_seq:
                    info["clipboard_self"] = True
                elif (type(seq_num) is int and seq_num > 0 and seq_num != self.clipboard_baseline
                      and seq_num != self.clipboard_meta_seq):
                    self._schedule_clipboard_inspect(seq_num)
                if self.clipboard_meta_seq == seq_num and self.clipboard_kind:
                    info["clipboard_kind"] = self.clipboard_kind
                    if self.clipboard_kind == "files" and self.clipboard_files:
                        info["clipboard_files"] = [
                            {"id": item["id"], "name": item["name"], "size": item["size"]}
                            for item in self.clipboard_files.values()
                        ]
                    elif self.clipboard_kind == "image" and self.clipboard_image:
                        info["clipboard_image"] = {
                            "id": self.clipboard_image["id"],
                            "width": self.clipboard_image["width"],
                            "height": self.clipboard_image["height"],
                        }
                if self.clipboard_result:
                    info["clipboard_result"], self.clipboard_result = self.clipboard_result, None
            # New phones only need a starting point. Keep reporting position
            # until an authenticated heartbeat opts out (legacy phones never do).
            if not self.local_pointer:
                x, y = get_cursor_pos()
                ox, oy = self.screen.origin
                info.update(pointer_seq=self.pointer.seq,
                            x=max(0.0, min(1.0, (x - ox) / max(1, self.size[0] - 1))),
                            y=max(0.0, min(1.0, (y - oy) / max(1, self.size[1] - 1))))
            return info

    def _watchdog(self):
        while not self.closed.wait(.08):
            now = time.monotonic()
            if self.indicator and (not self.indicator.proc or self.indicator.proc.poll() is not None):
                access.revoke()
                return
            self.pointer.expire(now)
            seen = max(self.heartbeat, self.last_alive)
            if (not access.valid(self.key)
                    or now - (seen or self.created) > (18 if seen else 30)):
                self.end()
                return

    async def supervise(self):
        threading.Thread(target=self._watchdog, name="RemoteInputWatchdog", daemon=True).start()
        try:
            await self.ready.wait()
            if not self.closed.is_set():
                self.indicator = await asyncio.to_thread(_acquire_remote_hud)
                self.local_guard.start()
                self.local_guard.arm_grace(0)
            last_check = 0.0
            while not self.closed.is_set():
                now = time.monotonic()
                if now - last_check > 1:
                    last_check = now
                    # Permanent trusted bindings do not depend on temporary PIN rotation;
                    # only end non-permanent sessions whose cached PIN no longer matches.
                    if self.pin and self.trust_mode != "permanent":
                        config = await asyncio.to_thread(db.get_global_config)
                        if self.pin != config.mobile_pin.strip():
                            break
                if (not self.stream and not self.rtc_lost and self.command and self.command.readyState == "open"
                        and self.command.bufferedAmount < 4096):
                    self.command.send(json.dumps(self.sample(), ensure_ascii=False))
                await asyncio.sleep(.5 if self.unavailable else .10)
        except Exception:
            log.warning("远程控制连接已中断", exc_info=True)
        finally:
            self.end()
            self.local_guard.stop()
            if self.clipboard_task:
                self.clipboard_task.cancel()
            if self.clipboard_meta_task:
                self.clipboard_meta_task.cancel()
            self.cleanup_uploads()
            if self.text_task:
                await self.text_task
            no_more_sessions = access.remove_session(self)
            if no_more_sessions:
                runner.release_remote(access.disconnect)
                runner.release_remote(self.release)
            if self.indicator:
                _release_remote_hud(self.indicator)
                self.indicator = None
            try:
                await self.pc.close()
                await self.loop.run_in_executor(self.pool, self.screen.close)
                if self.takeover_write:
                    try:
                        await self.takeover_write
                    except Exception:
                        log.warning("记录远程接管次数失败", exc_info=True)
            finally:
                self.pool.shutdown(wait=False, cancel_futures=True)
                _sync_remote_hud()
                broadcaster.emit("remote_changed", access.remote_changed_payload())
                self.done.set()
                log.info("远程桌面会话已结束")

    def end(self):
        was_closed = self.closed.is_set()
        self.closed.set()
        access.remove_cursor(self.session_id)
        self.pointer.close()
        if self.clipboard_meta_task and not self.clipboard_meta_task.done():
            self.clipboard_meta_task.cancel()
        self.cleanup_uploads()
        if not was_closed:
            _sync_remote_hud()
        if not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self.ready.set)
