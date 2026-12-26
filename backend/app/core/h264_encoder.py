"""Zero-latency hardware-accelerated H.264 Annex-B encoder for Runfold remote desktop streams.

Automatically probes and selects the fastest 1-in-1-out encoder available on the host:
  NVIDIA NVENC -> Intel Quick Sync (QSV) -> AMD AMF -> libx264 ultrafast zerolatency.
"""
from __future__ import annotations

from fractions import Fraction
import logging
import os
import threading
import time
from typing import Any

import av
import cv2
import numpy as np

log = logging.getLogger(__name__)

_CANDIDATES: list[tuple[str, str, str, dict[str, str]]] = [
    (
        "h264_nvenc",
        "nvenc",
        "nv12",
        {"preset": "p1", "tune": "ull", "zerolatency": "1", "rc": "cbr", "repeat-headers": "1"},
    ),
    (
        "h264_qsv",
        "qsv",
        "nv12",
        {"preset": "veryfast", "async_depth": "1"},
    ),
    (
        "h264_amf",
        "amf",
        "nv12",
        {"usage": "ultralowlatency", "quality": "speed"},
    ),
    (
        "libx264",
        "x264",
        "yuv420p",
        {"preset": "ultrafast", "tune": "zerolatency", "profile": "baseline", "sliced-threads": "1"},
    ),
]

_probe_lock = threading.Lock()
_cached_backend: tuple[str, str, str, dict[str, str]] | None = None
_probe_done = False
_probe_started = False


def warmup_h264_encoder() -> None:
    """Start hardware H.264 encoder probing on a background thread so first frame never blocks."""
    global _probe_started
    if _probe_done or _probe_started:
        return
    with _probe_lock:
        if _probe_done or _probe_started:
            return
        _probe_started = True
    threading.Thread(target=_probe_encoder, name="RunfoldH264Probe", daemon=True).start()


def is_h264_ready() -> bool:
    """Return True only when background probing has completed and found a zero-latency H.264 encoder."""
    return _probe_done and _cached_backend is not None


def extract_avc_codec_string(annex_b: bytes) -> str:
    """Extract WebCodecs `avc1.PPCCLL` string from an Annex-B H.264 SPS NAL unit."""
    n = len(annex_b)
    i = 0
    while i < n - 6:
        if annex_b[i] == 0 and annex_b[i + 1] == 0:
            if annex_b[i + 2] == 1:
                nal_start = i + 3
            elif annex_b[i + 2] == 0 and annex_b[i + 3] == 1:
                nal_start = i + 4
            else:
                i += 1
                continue
            if nal_start + 3 < n:
                nal_type = annex_b[nal_start] & 0x1F
                if nal_type == 7:  # SPS
                    p = annex_b[nal_start + 1]
                    c = annex_b[nal_start + 2]
                    lvl = annex_b[nal_start + 3]
                    return f"avc1.{p:02x}{c:02x}{lvl:02x}"
            i = nal_start
        else:
            i += 1
    return "avc1.42e01f"


def _has_sps(annex_b: bytes) -> bool:
    n = len(annex_b)
    i = 0
    while i < n - 4:
        if annex_b[i] == 0 and annex_b[i + 1] == 0:
            if annex_b[i + 2] == 1:
                nal_start = i + 3
            elif annex_b[i + 2] == 0 and annex_b[i + 3] == 1:
                nal_start = i + 4
            else:
                i += 1
                continue
            if nal_start < n and (annex_b[nal_start] & 0x1F) == 7:
                return True
            i = nal_start
        else:
            i += 1
    return False


def _extract_sps_pps_annexb(annex_b: bytes) -> bytes:
    """Extract Annex-B SPS (7) and PPS (8) NAL units to prepend before IDR frames if needed."""
    starts: list[tuple[int, int]] = []
    n = len(annex_b)
    i = 0
    while i < n - 4:
        if annex_b[i] == 0 and annex_b[i + 1] == 0:
            if annex_b[i + 2] == 1:
                starts.append((i, i + 3))
                i += 3
                continue
            if annex_b[i + 2] == 0 and annex_b[i + 3] == 1:
                starts.append((i, i + 4))
                i += 4
                continue
        i += 1
    out = bytearray()
    for idx, (sc_pos, nal_pos) in enumerate(starts):
        end = starts[idx + 1][0] if idx + 1 < len(starts) else n
        if nal_pos < end and (annex_b[nal_pos] & 0x1F) in (7, 8):
            out.extend(annex_b[sc_pos:end])
    return bytes(out)


def _probe_encoder() -> tuple[str, str, str, dict[str, str]] | None:
    global _cached_backend, _probe_done
    with _probe_lock:
        if _probe_done:
            return _cached_backend
        forced = os.getenv("RUNFOLD_H264_ENCODER", "").strip().lower()
        if forced in ("off", "none", "0", "false"):
            _probe_done = True
            _cached_backend = None
            return None

        test_frame = av.VideoFrame.from_ndarray(np.zeros((360, 640, 3), dtype=np.uint8), format="bgr24")
        candidates = [c for c in _CANDIDATES if not forced or forced in (c[0], c[1])]
        for codec_name, short_label, pix_fmt, opts in candidates:
            ctx = None
            try:
                ctx = av.CodecContext.create(codec_name, "w")
                ctx.width = 640
                ctx.height = 360
                ctx.pix_fmt = pix_fmt
                ctx.time_base = Fraction(1, 30)
                ctx.framerate = Fraction(30, 1)
                ctx.bit_rate = 2_000_000
                ctx.gop_size = 120
                ctx.max_b_frames = 0
                ctx.options = dict(opts)
                ctx.open()
                vf = test_frame.reformat(format=pix_fmt)
                vf.pts = 0
                pkts = ctx.encode(vf)
                raw = b"".join(bytes(p) for p in pkts)
                if pkts and raw:
                    _cached_backend = (codec_name, short_label, pix_fmt, dict(opts))
                    _probe_done = True
                    log.info("Selected zero-latency H.264 encoder: %s (%s)", codec_name, short_label)
                    return _cached_backend
            except Exception:
                continue
            finally:
                if ctx is not None:
                    try:
                        ctx.close()
                    except Exception:
                        pass
        _probe_done = True
        _cached_backend = None
        return None


class RealtimeH264Encoder:
    """Stateful per-stream zero-latency H.264 Annex-B encoder with dynamic resize & bitrate."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ctx: Any = None
        self._codec_name = ""
        self._short_label = ""
        self._pix_fmt = "yuv420p"
        self._width = 0
        self._height = 0
        self._bitrate = 0
        self._fps = 30
        self._pts = 0
        self._last_key_at = 0.0
        self._avc_codec = "avc1.42e01f"
        self._sps_pps_prefix = b""
        self._closed = False
        self._opening_spec: tuple[int, int, int, int] | None = None
        self._pending_ready: tuple[Any, str, str, str, int, int, int, int, bytes] | None = None

    @property
    def encoder_label(self) -> str:
        return self._short_label

    @property
    def avc_codec(self) -> str:
        return self._avc_codec

    @staticmethod
    def _build_context(
        width: int, height: int, bitrate: int, fps: int
    ) -> tuple[Any, str, str, str, int, int, int, int, bytes] | None:
        backend = _probe_encoder()
        if backend is None:
            return None
        codec_name, short_label, pix_fmt, opts = backend
        w = max(64, width & ~1)
        h = max(64, height & ~1)
        br = max(120_000, int(bitrate))
        rate = max(4, min(60, int(fps)))
        ctx = None
        try:
            ctx = av.CodecContext.create(codec_name, "w")
            ctx.width = w
            ctx.height = h
            ctx.pix_fmt = pix_fmt
            ctx.time_base = Fraction(1, rate)
            ctx.framerate = Fraction(rate, 1)
            ctx.bit_rate = br
            ctx.gop_size = max(30, rate * 3)
            ctx.max_b_frames = 0
            ctx.options = dict(opts)
            ctx.open()
            prefix = bytes(ctx.extradata) if ctx.extradata else b""
            return (ctx, codec_name, short_label, pix_fmt, w, h, br, rate, prefix)
        except Exception:
            log.debug("Failed to open H.264 encoder %s (%dx%d)", codec_name, w, h, exc_info=True)
            if ctx is not None:
                try:
                    ctx.close()
                except Exception:
                    pass
            return None

    def _install_context(self, built: tuple[Any, str, str, str, int, int, int, int, bytes]) -> None:
        if self._ctx is not None:
            try:
                self._ctx.close()
            except Exception:
                pass
        ctx, codec_name, short_label, pix_fmt, w, h, br, rate, prefix = built
        self._ctx = ctx
        self._codec_name = codec_name
        self._short_label = short_label
        self._pix_fmt = pix_fmt
        self._width = w
        self._height = h
        self._bitrate = br
        self._fps = rate
        self._pts = 0
        self._last_key_at = 0.0
        self._sps_pps_prefix = prefix

    def _start_async_open(self, width: int, height: int, bitrate: int, fps: int) -> None:
        spec = (max(64, width & ~1), max(64, height & ~1), max(120_000, int(bitrate)), max(4, min(60, int(fps))))
        with self._lock:
            if self._closed or self._opening_spec == spec:
                return
            self._opening_spec = spec

        def _worker() -> None:
            built = self._build_context(*spec)
            with self._lock:
                if self._opening_spec == spec:
                    self._opening_spec = None
                if built is None:
                    return
                if self._closed:
                    try:
                        built[0].close()
                    except Exception:
                        pass
                    return
                if self._pending_ready is not None:
                    try:
                        self._pending_ready[0].close()
                    except Exception:
                        pass
                self._pending_ready = built

        threading.Thread(target=_worker, name="RunfoldH264Open", daemon=True).start()

    def encode(
        self,
        bgr: np.ndarray,
        *,
        bitrate: int = 2_500_000,
        fps: int = 45,
        force_keyframe: bool = False,
        non_blocking: bool = False,
    ) -> tuple[bytes, bool, str, int, int] | None:
        """Encode one BGR24 frame into Annex-B H.264 bytes.

        When `non_blocking=True`, hardware context creation runs on a background thread
        and returns `None` until ready so live streams keep serving instant JPEG frames
        with zero startup/resize stall.
        """
        h, w = bgr.shape[:2]
        even_w = max(64, w & ~1)
        even_h = max(64, h & ~1)
        if even_w != w or even_h != h:
            bgr = bgr[:even_h, :even_w]

        # Swap in any freshly warmed background hardware context atomically
        with self._lock:
            ready = self._pending_ready
            self._pending_ready = None
        if ready is not None:
            self._install_context(ready)
            force_keyframe = True

        bitrate_changed = self._bitrate > 0 and abs(bitrate - self._bitrate) / self._bitrate > 0.35
        need_reopen = self._ctx is None or self._width != even_w or self._height != even_h or bitrate_changed
        if need_reopen:
            if non_blocking:
                self._start_async_open(even_w, even_h, bitrate, fps)
                # If dimensions still match an existing warm context (bitrate-only change), keep using it!
                if self._ctx is None or self._width != even_w or self._height != even_h:
                    return None
            else:
                built = self._build_context(even_w, even_h, bitrate, fps)
                if built is None:
                    return None
                self._install_context(built)
                force_keyframe = True

        # Fast C++ BGR -> YUV420p / NV12 conversion via OpenCV before wrapping in VideoFrame
        if self._pix_fmt == "yuv420p":
            i420 = cv2.cvtColor(bgr, cv2.COLOR_BGR2YUV_I420)
            frame = av.VideoFrame.from_ndarray(i420, format="yuv420p")
        else:
            i420 = cv2.cvtColor(bgr, cv2.COLOR_BGR2YUV_I420)
            flat = i420.reshape(-1)
            y_sz = even_h * even_w
            uv_h = even_h // 2
            uv_w = even_w // 2
            uv_sz = uv_h * uv_w
            y_plane = flat[:y_sz].reshape((even_h, even_w))
            u_plane = flat[y_sz : y_sz + uv_sz].reshape((uv_h, uv_w))
            v_plane = flat[y_sz + uv_sz : y_sz + uv_sz * 2].reshape((uv_h, uv_w))
            uv_interleaved = np.empty((uv_h, even_w), dtype=np.uint8)
            uv_interleaved[:, 0::2] = u_plane
            uv_interleaved[:, 1::2] = v_plane
            nv12 = np.vstack((y_plane, uv_interleaved))
            frame = av.VideoFrame.from_ndarray(nv12, format="nv12")

        now = time.monotonic()
        need_key = force_keyframe or self._pts == 0 or (now - self._last_key_at >= 3.5)
        frame.pts = self._pts
        self._pts += 1
        if need_key:
            frame.pict_type = av.video.frame.PictureType.I

        pkts = self._ctx.encode(frame)
        if not pkts:
            return None
        is_key = any(p.is_keyframe for p in pkts) or need_key
        raw = b"".join(bytes(p) for p in pkts)
        if not raw:
            return None
        if is_key:
            self._last_key_at = now
            if _has_sps(raw):
                self._avc_codec = extract_avc_codec_string(raw)
                # Cache Annex-B SPS/PPS prefix from the first keyframe for hardware encoders
                # (QSV/AMF) that may omit parameter sets on subsequent forced IDR frames.
                if not self._sps_pps_prefix or not _has_sps(self._sps_pps_prefix):
                    extracted = _extract_sps_pps_annexb(raw)
                    if extracted:
                        self._sps_pps_prefix = extracted
            elif self._sps_pps_prefix and _has_sps(self._sps_pps_prefix):
                raw = self._sps_pps_prefix + raw
                self._avc_codec = extract_avc_codec_string(raw)
        return raw, is_key, self._avc_codec, even_w, even_h

    def close(self) -> None:
        with self._lock:
            self._closed = True
            pending = self._pending_ready
            self._pending_ready = None
        if pending is not None:
            try:
                pending[0].close()
            except Exception:
                pass
        if self._ctx is not None:
            try:
                self._ctx.close()
            except Exception:
                pass
            self._ctx = None
        self._width = 0
        self._height = 0
        self._bitrate = 0
