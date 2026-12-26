"""Bounded, authenticated screen transport for networks without an ICE route."""
from __future__ import annotations

import asyncio
import json
import threading
import time
from typing import Any
import zlib

import cv2
import numpy as np
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.h264_encoder import RealtimeH264Encoder, is_h264_ready, warmup_h264_encoder
from app.core.remote import DesktopUnavailable, access, signature


_TILE = 128  # aligned to JPEG MCU boundaries, including 4:2:0 encoders
_PROFILES = {
    # longest edge, JPEG quality, maximum fps, soft bytes/sec
    "clear": (1920, 82, 30, 3_600_000),
    "balanced": (1440, 74, 24, 1_800_000),
    "economy": (960, 62, 14, 320_000),
    # Canvas LOD tiers: ultra-low bandwidth for 100-device overview while staying live & snappy.
    "preview": (760, 64, 10, 180_000),
    "thumb": (420, 52, 5, 55_000),
    "micro": (240, 42, 2, 18_000),
    # Free-tier soft floor: keeps remote takeover readable & responsive when high-speed relay quota is spent.
    "floor": (720, 56, 10, 65_000),
}

# Hardware H.264 over ordered WebSocket: higher FPS ceilings at a fraction of JPEG bandwidth!
_H264_PROFILES = {
    # longest edge, target bitrate (bps), max fps, soft pacing budget (bytes/sec)
    "clear": (1920, 4_800_000, 60, 4_000_000),
    "balanced": (1440, 2_400_000, 45, 2_000_000),
    "economy": (960, 550_000, 20, 420_000),
    "preview": (960, 900_000, 24, 520_000),
    "thumb": (480, 260_000, 10, 120_000),
    "micro": (280, 110_000, 4, 48_000),
    "floor": (720, 320_000, 15, 85_000),
}


def _tiles(pixels):
    """Keep only fast 32-bit tile digests between captures, never a raw copy of the desktop."""
    h, w = pixels.shape[:2]
    out = []
    crc32 = zlib.crc32
    ascontig = np.ascontiguousarray
    for y in range(0, h, _TILE):
        for x in range(0, w, _TILE):
            out.append(crc32(ascontig(pixels[y:y+_TILE, x:x+_TILE])))
    return tuple(out)


def _changes(before, after, w, h, atlas):
    columns = (w + _TILE - 1) // _TILE
    changed = [i for i, (a, b) in enumerate(zip(before, after)) if a != b]
    if not changed:
        return None
    rows, cols = zip(*(divmod(i, columns) for i in changed))
    x, y = min(cols) * _TILE, min(rows) * _TILE
    right = min(w, (max(cols) + 1) * _TILE)
    bottom = min(h, (max(rows) + 1) * _TILE)
    area = (right - x) * (bottom - y)
    # A blinking caret and a distant clock/overlay should not require
    # transmitting all the unchanged pixels between them.
    if atlas and len(changed) * _TILE**2 < area * .45:
        return changed
    if area >= w * h * .75:
        return None
    return x, y, right, bottom


def _pack_tiles(pixels, indices):
    columns = (pixels.shape[1] + _TILE - 1) // _TILE
    stride = min(8, len(indices))
    rows = (len(indices) + stride - 1) // stride
    packed = np.zeros((rows * _TILE, stride * _TILE, 3), dtype=np.uint8)
    for offset, index in enumerate(indices):
        y, x = divmod(index, columns)
        tile = pixels[y*_TILE:(y+1)*_TILE, x*_TILE:(x+1)*_TILE]
        row, col = divmod(offset, stride)
        dy, dx = row * _TILE, col * _TILE
        packed[dy:dy+tile.shape[0], dx:dx+tile.shape[1]] = tile
    return packed


class DesktopStream:
    """One connection, one capture at a time, no queue of old screens.

    WebSocket and HTTP use the same session keys and sequence spaces. The
    tunnel can forward binary data without seeing the desktop or the keys.
    """
    def __init__(self, session):
        self.session = session
        self.video = AESGCM(bytes.fromhex(signature(session.key, session.nonce, "frames")))
        self.control = AESGCM(bytes.fromhex(signature(session.key, session.nonce, "inputs")))
        self.sent = self.received = self.ack = self.poll = 0
        self.last_frame = 0.0
        self._pacing = 0.0
        self._image = 0
        self._fingerprint = None
        self._refresh = 0.0
        self._reuse = False
        self._partial = False
        self._atlas = False
        self._pipeline = False
        self._ack_changed = asyncio.Event()
        self._sent_at = {}
        self._slow_until = 0.0
        self._compact = False
        self._frame_seq: int | None = None
        self._frame_limit = 0
        self._last_profile = ""
        self._h264_requested = False
        self._h264_force_key = False
        self._h264_enc: RealtimeH264Encoder | None = None
        self._h264_last_hash: tuple[Any, ...] | None = None
        self._wake = asyncio.Event()
        self.capturing = asyncio.Lock()
        self.socket = False
        warmup_h264_encoder()

    _shared_encode_lock = threading.Lock()
    _shared_full_cache: dict[tuple[tuple[int, int], tuple[int, int], int, int], tuple[float, Any, bytes]] = {}

    def wake_now(self, *, force_refresh: bool = False) -> None:
        """Immediately wake a paused or paced stream without forcing full keyframes on normal input."""
        self._pacing = 0.0
        if force_refresh:
            self._refresh = 0.0
        try:
            self._wake.set()
        except Exception:
            pass

    def active(self):
        return not self.session.closed.is_set() and access.valid(self.session.key)

    def heartbeat(self, data: dict):
        # HTTPS clients may include a signed acknowledgement in their next
        # frame request. That path cannot supply a mouse or keyboard command.
        if type(data.get("frame")) is int and self.ack < data["frame"] <= self.sent:
            self._reuse = data.get("reuse") is True
            self._partial = self._reuse and data.get("partial") is True
            self._atlas = self._partial and data.get("atlas") is True
            self._pipeline = self._partial and data.get("pipeline") is True
            want_h264 = data.get("h264") is True
            if want_h264 and not self._h264_requested:
                warmup_h264_encoder()
                self._h264_force_key = True
            self._h264_requested = want_h264
            if data.get("keyframe") is True:
                self._h264_force_key = True
                self.wake_now(force_refresh=True)
            self.ack = data["frame"]
            self._ack_changed.set()
            # Measure delivery through presentation and acknowledgement on
            # the PC clock. A slow transfer gets a bounded jitter allowance,
            # never an extension of mouse holds or delayed motion.
            sent_at = self._sent_at.get(self.ack)
            if sent_at is not None:
                now = time.monotonic()
                delay = now - sent_at
                if delay >= .24:
                    self._slow_until = now + 8
                slow = now < self._slow_until
                self.session.input_window = min(2.4, max(1.35, delay + 0.85)) if slow else .75
                self.session.frame_ms = 850 if slow else 550
            # A slow JPEG can arrive after the input deadline. Honour a
            # request for a smaller next frame even then, without renewing
            # the input lease or accepting a late click.
            if data.get("profile") in _PROFILES:
                prev_profile = self.session.track.profile
                self.session.track.adapt(data)
                if self.session.track.profile != prev_profile:
                    self.wake_now(force_refresh=True)
        was_paused = getattr(self.session, "paused", False) is True
        self.session.receive(data, False)
        if was_paused and getattr(self.session, "paused", False) is not True:
            self.wake_now(force_refresh=True)

    def receive(self, packet: bytes):
        if not self.active() or not 28 <= len(packet) <= 32768:
            raise PermissionError
        seq = int.from_bytes(packet[:12], "big")
        if seq <= self.received:
            raise PermissionError
        try:
            batch = json.loads(self.control.decrypt(packet[:12], packet[12:], None))
        except (InvalidTag, ValueError, UnicodeError):
            raise PermissionError
        if not isinstance(batch, list) or not 0 < len(batch) <= 128:
            raise PermissionError
        self.received = seq
        should_wake = False
        for data in batch:
            if not isinstance(data, dict):
                raise PermissionError
            op = data.get("op")
            try:
                if op == "alive":
                    self.heartbeat(data)
                else:
                    self.session.receive(data, op in ("move", "hover"))
                    if op in ("move", "hover", "down", "up", "middle", "scroll", "key", "chord", "text", "mod_down", "mod_up", "control_claim"):
                        should_wake = True
            except Exception:
                self.session.end()
                raise
        if should_wake:
            self.wake_now()

    def _capture_h264(self, limit: int, bitrate: int, fps: int, force_key: bool):
        from app.core.remote_media import Screen

        scr = self.session.screen
        is_real_screen = isinstance(scr, Screen)
        seq = None
        if is_real_screen:
            want_seq = self._frame_seq if (not force_key and self._frame_limit == limit) else None
            changed, seq, pixels = scr.read_bgr_if_changed(self.session.size, limit, want_seq)
            if not changed and not force_key:
                return None, b"", False, "", 0, 0, ""
            assert pixels is not None
        else:
            frame = scr.read(self.session.size, limit)
            pixels = frame.to_ndarray(format="bgr24")

        # Fast static-frame skip when DXGI seq is unavailable (e.g. mss/synthetic tests)
        if not force_key and self._h264_last_hash is not None:
            sig = (pixels.shape, _tiles(pixels))
            if sig == self._h264_last_hash:
                return sig, b"", False, "", pixels.shape[1], pixels.shape[0], ""
        else:
            sig = (pixels.shape, _tiles(pixels))

        if self._h264_enc is None:
            self._h264_enc = RealtimeH264Encoder()
        encoded = self._h264_enc.encode(pixels, bitrate=bitrate, fps=fps, force_keyframe=force_key, non_blocking=True)
        if encoded is None:
            return None
        if is_real_screen:
            self._frame_seq = seq
            self._frame_limit = limit
        raw_bytes, is_key, avc_codec, w, h = encoded
        self._h264_last_hash = sig
        return sig, raw_bytes, is_key, avc_codec, w, h, self._h264_enc.encoder_label

    def close(self) -> None:
        if self._h264_enc is not None:
            self._h264_enc.close()
            self._h264_enc = None

    def _capture(self, limit: int, quality: int, confirmed, partial: bool, atlas: bool):
        from app.core.remote_media import Screen

        scr = self.session.screen
        is_real_screen = isinstance(scr, Screen)
        # Multi-viewer fan-out cache: if N collaborators request a full frame at the
        # same resolution/quality within 16ms, reuse the encoded JPEG instead of encoding N times.
        cache_key = (getattr(scr, "origin", (0, 0)), self.session.size, limit, quality)
        if is_real_screen and confirmed is None and "read" not in getattr(scr, "__dict__", {}):
            now_m = time.monotonic()
            with DesktopStream._shared_encode_lock:
                cached = DesktopStream._shared_full_cache.get(cache_key)
                if cached and now_m - cached[0] < 0.016:
                    return cached[1], cached[2], None

        if is_real_screen:
            want_seq = self._frame_seq if (confirmed is not None and self._frame_limit == limit) else None
            changed, seq, pixels = scr.read_bgr_if_changed(self.session.size, limit, want_seq)
            if not changed and confirmed is not None:
                return confirmed, b"", None
            assert pixels is not None
            self._frame_seq = seq
            self._frame_limit = limit
        else:
            frame = scr.read(self.session.size, limit)
            pixels = frame.to_ndarray(format="bgr24")
        fingerprint = (quality, pixels.shape, _tiles(pixels))
        if fingerprint == confirmed:
            return fingerprint, b"", None
        rect = None
        if partial and confirmed and fingerprint[:2] == confirmed[:2]:
            h, w = pixels.shape[:2]
            rect = _changes(confirmed[2], fingerprint[2], w, h, atlas)
            if isinstance(rect, list):
                pixels = _pack_tiles(pixels, rect)
            elif rect:
                x, y, right, bottom = rect
                pixels = pixels[y:bottom, x:right]
        ok, jpg = cv2.imencode(".jpg", pixels, [cv2.IMWRITE_JPEG_QUALITY, quality])
        if not ok:
            raise RuntimeError("桌面编码失败")
        jpg_bytes = jpg.tobytes()
        if is_real_screen and rect is None:
            with DesktopStream._shared_encode_lock:
                DesktopStream._shared_full_cache[cache_key] = (time.monotonic(), fingerprint, jpg_bytes)
        return fingerprint, jpg_bytes, rect

    async def frame(self, *, ordered=False) -> bytes:
        async with self.capturing:
            if not self.active():
                raise PermissionError
            from app.core.relay_client import relay_client
            floor_active = relay_client.relay_floor()
            profile = self.session.track.profile
            use_h264 = ordered and not self.poll and self._h264_requested and is_h264_ready()
            if use_h264:
                h_key = "floor" if floor_active else (profile if profile in _H264_PROFILES else "balanced")
                limit, h264_bitrate, fps, budget = _H264_PROFILES[h_key]
                quality = 74
            elif floor_active:
                limit, quality, fps, budget = _PROFILES["floor"]
                h264_bitrate = 320_000
            else:
                limit, quality, fps, budget = _PROFILES.get(profile, _PROFILES["balanced"])
                h264_bitrate = 1_800_000
                if not self.session.pointer.held:
                    self._compact = profile == "economy" and time.monotonic() < self._slow_until
                if self._compact:
                    limit, quality = 720, 58
            if self.session.idle:
                fps = min(fps, 5)
            # Off-screen canvas card hibernation: zero pixel capture, zero JPEG bandwidth!
            if getattr(self.session, "paused", False) is True:
                self._wake.clear()
                wait_for = max(0.0, self.last_frame + 1.2 - time.monotonic())
                if wait_for > 0:
                    try:
                        await asyncio.wait_for(self._wake.wait(), timeout=wait_for)
                    except asyncio.TimeoutError:
                        pass
                if not self.active():
                    raise PermissionError
                if getattr(self.session, "paused", False) is True:
                    self.last_frame = time.monotonic()
                    self.sent += 1
                    iv = self.sent.to_bytes(12, "big")
                    info = {**self.session.sample(), "image": self._image, "inline_ack": True,
                            "partial": True, "atlas": True, "profile": profile, "paused": True,
                            **({"floor": True} if floor_active else {})}
                    meta = json.dumps(info, ensure_ascii=False, separators=(",", ":")).encode()
                    packet = iv + self.video.encrypt(iv, meta + b"\n", None)
                    self._sent_at[self.sent] = time.monotonic()
                    self._sent_at.pop(self.sent - 3, None)
                    self._pacing = 0.0
                    return packet
            if self._last_profile and self._last_profile != profile:
                self._pacing = 0.0
                self._refresh = 0.0
                self._h264_force_key = True
            self._last_profile = profile
            gap = max(1 / fps, self._pacing)
            wait_sec = max(0.0, self.last_frame + gap - time.monotonic())
            if wait_sec > 0:
                self._wake.clear()
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=wait_sec)
                except asyncio.TimeoutError:
                    pass
            # A disconnect during pacing may have already stopped the
            # capture thread. Do not enqueue a final read after screen.close.
            if not self.active():
                raise PermissionError
            self.last_frame = time.monotonic()

            if use_h264:
                try:
                    force_key = self._h264_force_key or self._h264_enc is None or (self.last_frame >= self._refresh)
                    h_res = await self.session.loop.run_in_executor(
                        self.session.pool,
                        self._capture_h264,
                        limit,
                        h264_bitrate,
                        fps,
                        force_key,
                    )
                    if h_res is not None:
                        sig, h264_bytes, is_key, avc_codec, hw, hh, enc_label = h_res
                        if not self.active():
                            raise PermissionError
                        self.session.set_unavailable(False)
                        self.sent += 1
                        iv = self.sent.to_bytes(12, "big")
                        if h264_bytes:
                            self._h264_force_key = False
                            self._image = self.sent
                            # Invalidate JPEG delta base whenever H.264 advances the display state
                            self._fingerprint = None
                            if is_key:
                                self._refresh = self.last_frame + 12.0
                        info = {
                            **self.session.sample(),
                            "image": self._image,
                            "inline_ack": True,
                            "partial": True,
                            "atlas": True,
                            "profile": profile,
                            "codec": "h264",
                            **({"avc": avc_codec, "keyframe": is_key, "w": hw, "h": hh, "enc": enc_label} if h264_bytes else {}),
                            **({"floor": True} if floor_active else {}),
                        }
                        meta = json.dumps(info, ensure_ascii=False, separators=(",", ":")).encode()
                        packet = iv + self.video.encrypt(iv, meta + b"\n" + h264_bytes, None)
                        self._sent_at[self.sent] = time.monotonic()
                        self._sent_at.pop(self.sent - 4, None)
                        max_pace = 0.25 if floor_active else 0.012
                        # Pace static unchanged H.264 keepalives to ~5 Hz (wakes instantly on input!)
                        self._pacing = min(max_pace, len(packet) / max(1, budget)) if h264_bytes else 0.18
                        return packet
                except DesktopUnavailable:
                    self._h264_force_key = True
                    self.session.set_unavailable(True)
                    self.sent += 1
                    iv = self.sent.to_bytes(12, "big")
                    info = {**self.session.sample(), "image": self._image, "inline_ack": True,
                            "partial": True, "atlas": True, "profile": profile,
                            **({"floor": True} if floor_active else {})}
                    meta = json.dumps(info, ensure_ascii=False, separators=(",", ":")).encode()
                    packet = iv + self.video.encrypt(iv, meta + b"\n", None)
                    self._sent_at[self.sent] = time.monotonic()
                    self._pacing = 0.6
                    return packet
                except asyncio.CancelledError:
                    if self.session.closed.is_set():
                        raise PermissionError from None
                    raise
                except Exception:
                    # Seamless automatic fallback to JPEG tiles if hardware H.264 fails mid-stream
                    self._h264_requested = False
                    self._fingerprint = None
                    self._refresh = 0.0
                    self.close()

            try:
                refresh = self.last_frame >= self._refresh
                # Only an ordered WS decoder can use the preceding in-flight
                # image. A switch to HTTP always requires a confirmed base.
                chained = ordered and self._pipeline and not self.poll and self.sent-self.ack == 1
                confirmed = self._reuse and (self.ack >= self._image or chained) and not refresh
                base = self._image
                fingerprint, jpg, rect = await self.session.loop.run_in_executor(
                    self.session.pool, self._capture, limit, quality,
                    self._fingerprint if confirmed else None, self._partial, self._atlas)
            except DesktopUnavailable:
                # Send only encrypted status, even if the first capture failed.
                # The next successful frame must repair the full canvas.
                fingerprint, jpg, rect = None, b"", None
                self._refresh = 0.0
            except asyncio.CancelledError:
                if self.session.closed.is_set():
                    raise PermissionError from None
                raise
            except Exception:
                self.session.end()
                raise
            if not self.active():
                raise PermissionError
            self.session.set_unavailable(fingerprint is None)
            self.sent += 1
            iv = self.sent.to_bytes(12, "big")
            # Only update the base after a successful capture. The deadline
            # forces an independent frame even during continuous small edits.
            if refresh or self._fingerprint != fingerprint:
                self._image, self._fingerprint = self.sent, fingerprint
            if jpg and not rect:
                self._refresh = self.last_frame + 20
            info = {**self.session.sample(), "image": self._image, "inline_ack": True,
                    "partial": True, "atlas": True, "profile": profile,
                    **({"floor": True} if floor_active else {})}
            if isinstance(rect, list):
                info.update(base=base, tiles=rect)
            elif rect:
                info.update(base=base, patch=rect[:2])
            meta = json.dumps(info, ensure_ascii=False, separators=(",", ":")).encode()
            packet = iv + self.video.encrypt(iv, meta + b"\n" + jpg, None)
            self._sent_at[self.sent] = time.monotonic()
            self._sent_at.pop(self.sent-3, None)
            max_pace = .35 if floor_active else .024
            self._pacing = .6 if fingerprint is None else min(max_pace, len(packet) / budget)
            return packet

    async def serve(self, ws):
        async def receive():
            while self.active():
                self.receive(await ws.receive_bytes())

        async def send():
            large = 0
            while self.active() and not self.poll:
                # Never queue duplicate full screenshots behind a slow
                # download, while letting pipelined WS sessions overlap 2-3 delta/H.264 frames.
                pending = self._image > self.ack and not self._pipeline
                max_inflight = 3 if (self._h264_requested and is_h264_ready()) else 2
                if pending or large > self.ack or self.sent - self.ack >= max_inflight:
                    self._ack_changed.clear()
                    try:
                        await asyncio.wait_for(self._ack_changed.wait(), timeout=1)
                    except asyncio.TimeoutError:
                        pass
                    continue
                packet = await self.frame(ordered=True)
                if self.poll:
                    return
                large_limit = 360 * 1024 if (self._pipeline and self.ack >= 1) else 32 * 1024
                if len(packet) > large_limit:
                    large = self.sent
                await asyncio.wait_for(ws.send_bytes(packet), timeout=3)

        tasks = [asyncio.create_task(receive()), asyncio.create_task(send())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self.close()
