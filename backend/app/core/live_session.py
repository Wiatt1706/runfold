"""Live continuous voice & multimodal session orchestration with pluggable Realtime adapter seam."""
from __future__ import annotations

import asyncio
import io
import logging
import math
import os
import re
import struct
import wave
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable, Optional, Protocol, runtime_checkable

from app.core.ai_architect import run_architect
from app.core.ai_bridge import MissingModelConfig
from app.core.audio_engines import synthesize_speech_flexible, transcribe_audio_flexible
from app.core.code_sync import steps_to_python
from app.core.intent_router import execute_control_command, match_control_command
from app.core.runner import runner  # noqa: F401 - re-exported singleton for callers & test hooks
from app.core.streaming_copilot import IncrementalClauseSegmenter, classify_fast_reflex, copilot_hub
from app.core.workflow_planner import try_local_home

logger = logging.getLogger(__name__)


def _empty_artifacts() -> dict[str, list[Any]]:
    return {
        "created_tables": [],
        "updated_tables": [],
        "created_workflows": [],
        "created_schedules": [],
        "planned_schedules": [],
    }


def match_voice_control_command(text: str) -> Optional[str]:
    """L0 deterministic voice command classifier (<1 ms) for instant barge-in control."""
    return match_control_command(text)


class PythonVadSegmenter:
    """Pure-Python fallback mirroring `runfold_native.NativeVadSegmenter`."""

    def __init__(
        self,
        sample_rate: int = 16000,
        rms_threshold: float = 0.015,
        silence_ms: int = 660,
    ) -> None:
        self.sample_rate = max(8000, int(sample_rate))
        self.rms_threshold = max(0.002, min(0.5, float(rms_threshold)))
        self.onset_frames = 2
        self.hangover_frames = max(4, int(silence_ms) // 30)
        self.min_speech_frames = 6
        self.max_utterance_frames = 500
        self.preroll_frames = 3
        self._preroll: deque[list[int]] = deque(maxlen=self.preroll_frames)
        self._pending_onset: list[list[int]] = []
        self._pending_peak_rms = 0.0
        self._active_samples: list[int] = []
        self._in_speech = False
        self._speech_frames = 0
        self._silence_frames = 0
        self._total_active_frames = 0
        self._peak_rms = 0.0

    def is_speaking(self) -> bool:
        return self._in_speech

    @staticmethod
    def _encode_wav(samples: list[int], sample_rate: int) -> bytes:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(struct.pack(f"<{len(samples)}h", *samples))
        return buf.getvalue()

    def _analyze(self, samples: list[int]) -> tuple[bool, float]:
        if not samples:
            return False, 0.0
        sum_sq = 0.0
        crossings = 0
        prev_pos = samples[0] >= 0
        for idx, s in enumerate(samples):
            norm = s / 32768.0
            sum_sq += norm * norm
            if idx > 0:
                cur_pos = s >= 0
                if cur_pos != prev_pos:
                    crossings += 1
                    prev_pos = cur_pos
        rms = math.sqrt(sum_sq / len(samples))
        zcr = crossings / max(1, len(samples) - 1) if len(samples) > 1 else 0.0
        return (rms >= self.rms_threshold and 0.01 <= zcr <= 0.45), rms

    def _finalize(self, events: list[dict[str, Any]]) -> None:
        if self._speech_frames >= self.min_speech_frames and self._active_samples:
            duration_ms = int(len(self._active_samples) * 1000 / self.sample_rate)
            events.append({
                "type": "utterance",
                "wav_bytes": self._encode_wav(self._active_samples, self.sample_rate),
                "duration_ms": duration_ms,
                "peak_rms": self._peak_rms,
            })
        self._active_samples.clear()
        self._in_speech = False
        self._speech_frames = 0
        self._silence_frames = 0
        self._total_active_frames = 0
        self._peak_rms = 0.0

    def push_pcm16(self, pcm16_le: bytes) -> list[dict[str, Any]]:
        n = len(pcm16_le) // 2
        if n <= 0:
            return []
        samples = list(struct.unpack(f"<{n}h", pcm16_le[: n * 2]))
        is_speech, rms = self._analyze(samples)
        events: list[dict[str, Any]] = []

        if not self._in_speech:
            if is_speech:
                self._pending_onset.append(samples)
                self._pending_peak_rms = max(self._pending_peak_rms, rms)
                if len(self._pending_onset) >= self.onset_frames:
                    self._in_speech = True
                    self._silence_frames = 0
                    self._speech_frames = len(self._pending_onset)
                    self._peak_rms = self._pending_peak_rms
                    for pre in self._preroll:
                        self._active_samples.extend(pre)
                        self._total_active_frames += 1
                    self._preroll.clear()
                    for on in self._pending_onset:
                        self._active_samples.extend(on)
                        self._total_active_frames += 1
                    self._pending_onset.clear()
                    self._pending_peak_rms = 0.0
                    events.append({"type": "speech_start", "rms": self._peak_rms})
            else:
                for dropped in self._pending_onset:
                    self._preroll.append(dropped)
                self._pending_onset.clear()
                self._pending_peak_rms = 0.0
                self._preroll.append(samples)
            return events

        self._active_samples.extend(samples)
        self._total_active_frames += 1
        if is_speech:
            self._speech_frames += 1
            self._silence_frames = 0
            self._peak_rms = max(self._peak_rms, rms)
        else:
            self._silence_frames += 1

        if (
            self._silence_frames >= self.hangover_frames
            or self._total_active_frames >= self.max_utterance_frames
        ):
            self._finalize(events)
        return events

    def flush(self) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        self._pending_onset.clear()
        self._pending_peak_rms = 0.0
        if self._in_speech:
            self._finalize(events)
        return events


def create_vad_segmenter(
    *,
    sample_rate: int = 16000,
    rms_threshold: float = 0.015,
    silence_ms: int = 660,
    force_python: bool = False,
) -> tuple[Any, str]:
    """Instantiate Rust `NativeVadSegmenter` when compiled, falling back to `PythonVadSegmenter`."""
    if not force_python and os.environ.get("RUNFOLD_DISABLE_NATIVE") != "1":
        try:
            import runfold_native

            seg_cls = getattr(runfold_native, "NativeVadSegmenter", None)
            if seg_cls is not None:
                return seg_cls(sample_rate, rms_threshold, silence_ms), "runfold_native"
        except Exception as exc:
            logger.debug("NativeVadSegmenter unavailable, using Python fallback: %s", exc)
    return PythonVadSegmenter(sample_rate, rms_threshold, silence_ms), "python_fallback"


@dataclass
class LiveSessionContext:
    existing_workflow_id: str = ""
    existing_workflow_name: str = ""
    existing_script_code: str = ""
    selected_step_hint: str = ""
    allow_mutations: bool = True


@dataclass
class RealtimeBridgeConfig:
    """Configuration descriptor for future bidirectional OpenAI Realtime / Gemini Live providers."""

    provider: str = "pragmatic"
    model: str = ""
    endpoint: str = ""
    send_screen_fps: int = 0


@runtime_checkable
class LiveMultimodalSession(Protocol):
    mode: str
    vad_backend: str

    def update_context(self, **kwargs: Any) -> None: ...

    def push_pcm16(self, pcm16_le: bytes) -> list[dict[str, Any]]: ...

    def flush_audio(self) -> list[dict[str, Any]]: ...

    async def process_utterance_wav(
        self, wav_bytes: bytes, *, duration_ms: int = 0
    ) -> list[dict[str, Any]]: ...

    async def process_text(self, text: str) -> list[dict[str, Any]]: ...

    async def interrupt(self) -> dict[str, Any]: ...

    def snapshot(self) -> dict[str, Any]: ...


@runtime_checkable
class StreamingAsrSession(Protocol):
    """Optional incremental ASR provider yielding partial text mid-utterance for sub-second barge-in."""

    def reset(self) -> None: ...

    async def feed_pcm16(self, pcm16_le: bytes) -> Optional[str]: ...

    async def finish(self) -> Optional[str]: ...


_REALTIME_ADAPTERS: dict[str, Callable[[RealtimeBridgeConfig, dict[str, Any]], LiveMultimodalSession]] = {}


def register_realtime_adapter(
    provider: str,
    factory: Callable[[RealtimeBridgeConfig, dict[str, Any]], LiveMultimodalSession],
) -> None:
    """Register an optional full-duplex Gemini Live / OpenAI Realtime session factory."""
    key = str(provider or "").strip().lower()
    if key:
        _REALTIME_ADAPTERS[key] = factory


class PragmaticLiveSession:
    """Pragmatic Jarvis session combining Rust VAD, L0 barge-in controls, ASR, and Architect."""

    mode = "pragmatic"

    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        rms_threshold: float = 0.015,
        silence_ms: int = 660,
        force_python_vad: bool = False,
        transcribe_fn: Optional[Callable[[bytes], str]] = None,
        streaming_asr: Optional[StreamingAsrSession] = None,
        architect_fn: Optional[Callable[..., dict[str, Any]]] = None,
    ) -> None:
        self._sample_rate = max(8000, int(sample_rate))
        self._rms_threshold = float(rms_threshold)
        self._silence_ms = int(silence_ms)
        self._custom_silence = False
        self._force_python_vad = force_python_vad
        self._segmenter, self.vad_backend = create_vad_segmenter(
            sample_rate=self._sample_rate,
            rms_threshold=self._rms_threshold,
            silence_ms=self._silence_ms,
            force_python=self._force_python_vad,
        )
        self.context = LiveSessionContext()
        self.history: list[dict[str, str]] = []
        self._transcribe_fn = transcribe_fn
        self._streaming_asr = streaming_asr
        self._architect_fn = architect_fn or run_architect
        self._clause_segmenter = IncrementalClauseSegmenter()

    def configure_vad(
        self,
        *,
        silence_ms: Optional[int] = None,
        rms_threshold: Optional[float] = None,
    ) -> None:
        changed = False
        if silence_ms is not None:
            clamped = max(180, min(2000, int(silence_ms)))
            self._custom_silence = True
            if clamped != self._silence_ms:
                self._silence_ms = clamped
                changed = True
        if rms_threshold is not None:
            clamped_rms = max(0.002, min(0.5, float(rms_threshold)))
            if abs(clamped_rms - self._rms_threshold) > 1e-6:
                self._rms_threshold = clamped_rms
                changed = True
        if changed and not self._segmenter.is_speaking():
            self._segmenter, self.vad_backend = create_vad_segmenter(
                sample_rate=self._sample_rate,
                rms_threshold=self._rms_threshold,
                silence_ms=self._silence_ms,
                force_python=self._force_python_vad,
            )

    def _sync_adaptive_hangover(self) -> None:
        if self._custom_silence or self._segmenter.is_speaking():
            return
        desired = 360 if runner.active_runs_info() else 660
        if desired != self._silence_ms:
            self._silence_ms = desired
            self._segmenter, self.vad_backend = create_vad_segmenter(
                sample_rate=self._sample_rate,
                rms_threshold=self._rms_threshold,
                silence_ms=self._silence_ms,
                force_python=self._force_python_vad,
            )

    def update_context(self, **kwargs: Any) -> None:
        for key in (
            "existing_workflow_id",
            "existing_workflow_name",
            "existing_script_code",
            "selected_step_hint",
        ):
            if key in kwargs and kwargs[key] is not None:
                setattr(self.context, key, str(kwargs[key]))
        if "allow_mutations" in kwargs and kwargs["allow_mutations"] is not None:
            self.context.allow_mutations = bool(kwargs["allow_mutations"])

    def push_pcm16(self, pcm16_le: bytes) -> list[dict[str, Any]]:
        self._sync_adaptive_hangover()
        return self._segmenter.push_pcm16(pcm16_le)

    async def push_pcm16_streaming(self, pcm16_le: bytes) -> list[dict[str, Any]]:
        """Process binary PCM16 chunk and optionally stream interim ASR partials for fast L0 barge-in."""
        events = self.push_pcm16(pcm16_le)
        if self._streaming_asr is None:
            return events
        if any(e.get("type") == "speech_start" for e in events):
            self._streaming_asr.reset()
        if self._segmenter.is_speaking():
            try:
                partial = await self._streaming_asr.feed_pcm16(pcm16_le)
            except Exception:
                partial = None
            if partial:
                events.append({"type": "partial_transcript", "text": partial})
                if match_voice_control_command(partial) == "stop":
                    events.append(self._execute_control("stop"))
                else:
                    for clause in self._clause_segmenter.feed_partial(partial):
                        events.append(copilot_hub.dispatch_clause(clause, is_partial=True))
        return events

    def feed_partial_transcript(self, partial_text: str) -> list[dict[str, Any]]:
        """Accept interim transcripts directly from hybrid WebSpeech/streaming clients for mid-sentence execution."""
        events: list[dict[str, Any]] = []
        if not partial_text:
            return events
        if match_voice_control_command(partial_text) == "stop":
            self._clause_segmenter.reset()
            events.append(self._execute_control("stop"))
            return events
        for clause in self._clause_segmenter.feed_partial(partial_text):
            events.append(copilot_hub.dispatch_clause(clause, is_partial=True))
        return events

    def flush_audio(self) -> list[dict[str, Any]]:
        return self._segmenter.flush()

    def _run_transcribe(self, wav_bytes: bytes) -> str:
        if self._transcribe_fn is not None:
            return self._transcribe_fn(wav_bytes)
        return transcribe_audio_flexible(
            wav_bytes,
            filename="voice.wav",
            mime_type="audio/wav",
        )

    def _execute_control(self, cmd: str) -> dict[str, Any]:
        return execute_control_command(cmd)

    async def process_utterance_wav(
        self, wav_bytes: bytes, *, duration_ms: int = 0
    ) -> list[dict[str, Any]]:
        if not wav_bytes:
            return []
        try:
            text = await asyncio.to_thread(self._run_transcribe, wav_bytes)
        except MissingModelConfig:
            return [{
                "type": "error",
                "code": "missing_model",
                "message": "请先在系统设置中配置支持语音转写的 AI 模型。",
            }]
        except Exception as exc:
            return [{
                "type": "error",
                "code": "transcribe_failed",
                "message": f"语音识别失败：{str(exc)[:180]}",
            }]

        cleaned = (text or "").strip()
        if not cleaned:
            return []
        events: list[dict[str, Any]] = [
            {"type": "transcript", "text": cleaned, "duration_ms": duration_ms}
        ]
        events.extend(await self.process_text(cleaned))
        return events

    async def process_text(self, text: str) -> list[dict[str, Any]]:
        prompt = str(text or "").strip()
        if not prompt:
            return []

        cmd = match_voice_control_command(prompt)
        if cmd is not None:
            self._clause_segmenter.reset()
            if cmd == "stop":
                copilot_hub.abort_all(reason="voice_stop")
            return [self._execute_control(cmd)]

        reflex = classify_fast_reflex(prompt)
        if reflex is not None:
            self._clause_segmenter.reset()
            return [copilot_hub.execute_reflex(prompt, reflex)]

        local_home = try_local_home(prompt)
        if local_home is not None:
            if "reply" in local_home:
                reply = str(local_home["reply"])
                self._record_turn(prompt, reply)
                return [{
                    "type": "result",
                    "source": "local",
                    "reply": reply,
                    "workflow": None,
                    "tool_trace": [],
                    "artifacts": _empty_artifacts(),
                }]
            if "run_name" in local_home:
                return [{
                    "type": "result",
                    "source": "local",
                    "reply": "",
                    "run_name": local_home["run_name"],
                    "workflow": None,
                    "tool_trace": [],
                    "artifacts": _empty_artifacts(),
                }]
            if "steps" in local_home:
                reply = "已按本地规则快速生成流程草稿。"
                self._record_turn(prompt, reply)
                return [{
                    "type": "result",
                    "source": "local",
                    "reply": reply,
                    "workflow": {
                        "name": local_home["name"],
                        "description": "",
                        "apply_mode": "create_new",
                        "steps": [s.model_dump() for s in local_home["steps"]],
                        "script_code": steps_to_python(local_home["steps"]),
                    },
                    "artifacts": _empty_artifacts(),
                    "tool_trace": [],
                }]

        try:
            res = await asyncio.to_thread(
                self._architect_fn,
                prompt,
                ask_bridge=None,
                history=list(self.history[-10:]),
                existing_workflow_id=self.context.existing_workflow_id,
                existing_workflow_name=self.context.existing_workflow_name,
                existing_script_code=self.context.existing_script_code,
                selected_step_hint=self.context.selected_step_hint,
                allow_mutations=self.context.allow_mutations,
            )
        except MissingModelConfig:
            return [{
                "type": "error",
                "code": "missing_model",
                "message": "请先在系统设置中配置 AI 模型后再使用持续伴随语音。",
            }]
        except Exception as exc:
            return [{
                "type": "error",
                "code": "architect_failed",
                "message": f"语音指令处理失败：{str(exc)[:180]}",
            }]

        reply = str(res.get("reply") or "")
        if reply:
            self._record_turn(prompt, reply)
        artifacts = {**_empty_artifacts(), **(res.get("artifacts") or {})}
        return [{
            "type": "result",
            "source": res.get("source") or "ai",
            "route": res.get("route"),
            "reply": reply,
            "tts": synthesize_speech_flexible(reply) if reply else None,
            "workflow": res.get("workflow"),
            "persist_suggestion": res.get("persist_suggestion"),
            "tool_trace": res.get("tool_trace") or [],
            "artifacts": artifacts,
        }]

    def _record_turn(self, user_text: str, assistant_text: str) -> None:
        self.history.append({"role": "user", "content": user_text})
        self.history.append({"role": "assistant", "content": assistant_text})
        if len(self.history) > 20:
            self.history = self.history[-20:]

    async def interrupt(self) -> dict[str, Any]:
        return self._execute_control("stop")

    def snapshot(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "vad_backend": self.vad_backend,
            "silence_ms": self._silence_ms,
            "streaming_asr": self._streaming_asr is not None,
            "is_speaking": bool(self._segmenter.is_speaking()),
            "history_turns": len(self.history) // 2,
            "workflow_id": self.context.existing_workflow_id,
        }


def create_live_session(
    config: Optional[RealtimeBridgeConfig] = None,
    **session_kwargs: Any,
) -> LiveMultimodalSession:
    """Create the active Live Multimodal session (plugin Realtime adapter or Pragmatic fallback)."""
    cfg = config or RealtimeBridgeConfig()
    key = str(cfg.provider or "").strip().lower()
    if key in ("openai_realtime", "gemini_live") and key not in _REALTIME_ADAPTERS:
        try:
            import importlib

            importlib.import_module("app.core.realtime_adapter")
        except Exception as exc:
            logger.debug("Realtime adapter load failed: %s", exc)
    if key in _REALTIME_ADAPTERS:
        return _REALTIME_ADAPTERS[key](cfg, session_kwargs)
    if key not in ("", "pragmatic", "auto"):
        logger.info(
            "Realtime provider '%s' requested without registered transport; using pragmatic VAD+Architect session.",
            cfg.provider,
        )
    return PragmaticLiveSession(**session_kwargs)
