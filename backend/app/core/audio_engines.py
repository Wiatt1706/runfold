"""Pluggable Multi-Engine Audio Bus decoupling ASR, Realtime Full-Duplex, Reasoning LLM, and TTS.

Eliminates single-vendor audio lock-in (unlike OpenAI-only Skydive or Gemini-only Spacedive):
- Supports pairing any reasoning LLM (Claude / Gemini / OpenAI / DeepSeek / Ollama) with independent
  fast ASR endpoints (Groq Whisper Turbo, Deepgram, local Sherpa-ONNX / FunASR, or WebSpeech interim streams)
  and independent TTS engines (Browser zero-latency TTS, Windows native SAPI, OpenAI/Kokoro TTS, or Muted).
- Also bridges native full-duplex WebSocket protocols (`gemini_live`, `openai_realtime`).
"""
from __future__ import annotations

import base64
import logging
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from typing import Any, Callable, Optional
from urllib import request as urlrequest

from app.core.ai_bridge import AIBridge, MissingModelConfig
from app.database import db
from app.models import GlobalConfig

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AudioEngineProfile:
    id: str
    name: str
    tagline: str
    supports_interim_clauses: bool
    supports_full_duplex_ws: bool
    vendor_lock: bool = False
    local_only: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "tagline": self.tagline,
            "supports_interim_clauses": self.supports_interim_clauses,
            "supports_full_duplex_ws": self.supports_full_duplex_ws,
            "vendor_lock": self.vendor_lock,
            "local_only": self.local_only,
        }


_BUILTIN_PROFILES: list[AudioEngineProfile] = [
    AudioEngineProfile(
        id="hybrid_stream",
        name="混合流式双速引擎（推荐）",
        tagline="边说边拆增量分句 + 任意推理大模型（Claude/Gemini/OpenAI/DeepSeek）+ 零延迟播报",
        supports_interim_clauses=True,
        supports_full_duplex_ws=False,
    ),
    AudioEngineProfile(
        id="modular_stream",
        name="Rust 原生 VAD + 独立极速 ASR/TTS",
        tagline="Rust 麦克风采集与低延迟静音切分 + 独立 Whisper/Sherpa/FunASR 接口 + 独立 TTS",
        supports_interim_clauses=True,
        supports_full_duplex_ws=False,
    ),
    AudioEngineProfile(
        id="gemini_live",
        name="Gemini Live 原生多模态全双工",
        tagline="原生双向 PCM16 音频流 + DXGI 脏帧画面直通 + 实时工具调用",
        supports_interim_clauses=True,
        supports_full_duplex_ws=True,
    ),
    AudioEngineProfile(
        id="openai_realtime",
        name="OpenAI Realtime 原生全双工",
        tagline="原生双向 PCM16 音频流 + 服务端 VAD 打断 + 实时工具调用",
        supports_interim_clauses=True,
        supports_full_duplex_ws=True,
    ),
    AudioEngineProfile(
        id="local_private",
        name="纯本地离线隐私引擎",
        tagline="本机 Rust VAD + 本地 Sherpa/Whisper ASR + 本地 Ollama + Windows 原生 SAPI 语音",
        supports_interim_clauses=True,
        supports_full_duplex_ws=False,
        local_only=True,
    ),
]

_CUSTOM_PROFILES: dict[str, AudioEngineProfile] = {}
_CUSTOM_ASR_HANDLERS: dict[str, Callable[[bytes, GlobalConfig], str]] = {}
_CUSTOM_TTS_HANDLERS: dict[str, Callable[[str, GlobalConfig], dict[str, Any]]] = {}


def register_audio_engine(
    profile: AudioEngineProfile,
    *,
    asr_handler: Optional[Callable[[bytes, GlobalConfig], str]] = None,
    tts_handler: Optional[Callable[[str, GlobalConfig], dict[str, Any]]] = None,
) -> None:
    """Register a custom third-party or local audio engine profile at runtime."""
    _CUSTOM_PROFILES[profile.id] = profile
    if asr_handler is not None:
        _CUSTOM_ASR_HANDLERS[profile.id] = asr_handler
    if tts_handler is not None:
        _CUSTOM_TTS_HANDLERS[profile.id] = tts_handler


def list_audio_engines(cfg: Optional[GlobalConfig] = None) -> dict[str, Any]:
    """Return all available audio engine profiles and current active configuration."""
    active_cfg = cfg or db.get_global_config()
    raw_provider = str(getattr(active_cfg, "ai_realtime_provider", "pragmatic") or "pragmatic")
    active_id = "hybrid_stream" if raw_provider == "pragmatic" else raw_provider

    native_vad = False
    input_devices = 0
    if os.environ.get("RUNFOLD_DISABLE_NATIVE") != "1":
        try:
            import runfold_native

            probe = runfold_native.audio_probe()
            native_vad = bool(probe.get("vad_ready"))
            input_devices = int(probe.get("input_devices") or 0)
        except Exception:
            pass

    profiles = [p.to_dict() for p in _BUILTIN_PROFILES]
    for cid, cprof in _CUSTOM_PROFILES.items():
        if not any(p["id"] == cid for p in profiles):
            profiles.append(cprof.to_dict())

    return {
        "active_engine": active_id,
        "asr_provider": getattr(active_cfg, "audio_asr_provider", "inherit"),
        "asr_model": getattr(active_cfg, "audio_asr_model", "whisper-1"),
        "asr_custom_endpoint": bool((getattr(active_cfg, "audio_asr_base_url", "") or "").strip()),
        "tts_provider": getattr(active_cfg, "audio_tts_provider", "browser"),
        "tts_voice": getattr(active_cfg, "audio_tts_voice", "alloy"),
        "speculative_clauses": bool(getattr(active_cfg, "copilot_speculative", True)),
        "zero_focus": bool(getattr(active_cfg, "copilot_zero_focus", True)),
        "native_vad_available": native_vad,
        "input_devices": input_devices,
        "engines": profiles,
    }


def transcribe_audio_flexible(
    wav_bytes: bytes,
    *,
    cfg: Optional[GlobalConfig] = None,
    filename: str = "voice.wav",
    mime_type: str = "audio/wav",
) -> str:
    """Transcribe WAV audio using the configured independent ASR provider or fallback LLM bridge."""
    if not wav_bytes:
        return ""
    active_cfg = cfg or db.get_global_config()
    engine_id = str(getattr(active_cfg, "ai_realtime_provider", "") or "")
    if engine_id in _CUSTOM_ASR_HANDLERS:
        return _CUSTOM_ASR_HANDLERS[engine_id](wav_bytes, active_cfg)

    asr_provider = str(getattr(active_cfg, "audio_asr_provider", "inherit") or "inherit")
    asr_url = (getattr(active_cfg, "audio_asr_base_url", "") or "").strip()
    asr_key = (getattr(active_cfg, "audio_asr_api_key", "") or "").strip()
    asr_model = (getattr(active_cfg, "audio_asr_model", "") or "whisper-1").strip()

    if engine_id == "local_private" and not asr_url:
        asr_url = "http://127.0.0.1:8000/v1"
        asr_key = asr_key or "local"

    if asr_provider in ("openai_compatible", "local_sherpa") or asr_url:
        base_url = asr_url or active_cfg.ai_base_url
        api_key = asr_key or active_cfg.ai_api_key or ("local" if "127.0.0.1" in base_url or "localhost" in base_url else "")
        if not api_key:
            raise MissingModelConfig("已启用独立语音识别接口，但尚未配置 ASR API Key。")
        bridge = AIBridge(base_url=base_url, api_key=api_key, model=asr_model)
        return bridge.transcribe_audio(
            wav_bytes,
            filename=filename,
            mime_type=mime_type,
            stt_model=asr_model,
        )

    return AIBridge().transcribe_audio(
        wav_bytes,
        filename=filename,
        mime_type=mime_type,
        stt_model=asr_model or "whisper-1",
    )


_MD_STRIP_RE = re.compile(r"[`*_#>\[\]\(\)]+")


def clean_speech_text(text: str, max_chars: int = 360) -> str:
    cleaned = _MD_STRIP_RE.sub(" ", str(text or ""))
    cleaned = re.sub(r"https?://\S+", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:max_chars]


def _synthesize_openai_tts(text: str, cfg: GlobalConfig) -> dict[str, Any]:
    import json

    base_url = ((cfg.audio_tts_base_url or "").strip() or cfg.ai_base_url).rstrip("/")
    api_key = (cfg.audio_tts_api_key or "").strip() or cfg.ai_api_key or "local"
    voice = (cfg.audio_tts_voice or "alloy").strip() or "alloy"
    payload = json.dumps({
        "model": "tts-1",
        "input": text,
        "voice": voice,
        "response_format": "mp3",
    }).encode("utf-8")
    req = urlrequest.Request(
        f"{base_url}/audio/speech",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    with urlrequest.urlopen(req, timeout=12) as resp:
        audio_bytes = resp.read()
    return {
        "mode": "audio_base64",
        "mime_type": "audio/mpeg",
        "audio_base64": base64.b64encode(audio_bytes).decode("ascii"),
        "text": text,
    }


def _synthesize_windows_sapi_wav(text: str) -> dict[str, Any]:
    if os.name != "nt":
        return {"mode": "client_tts", "text": text}
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        wav_path = tmp.name
    try:
        escaped_text = text.replace("'", "''")
        escaped_path = wav_path.replace("'", "''")
        ps_cmd = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            f"$s.SetOutputToWaveFile('{escaped_path}'); "
            f"$s.Speak('{escaped_text}'); "
            "$s.Dispose()"
        )
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
            check=True,
            timeout=10,
            capture_output=True,
        )
        with open(wav_path, "rb") as fh:
            wav_bytes = fh.read()
        if len(wav_bytes) > 44:
            return {
                "mode": "audio_base64",
                "mime_type": "audio/wav",
                "audio_base64": base64.b64encode(wav_bytes).decode("ascii"),
                "text": text,
            }
    except Exception as exc:
        logger.debug("Windows SAPI TTS fallback to client_tts: %s", exc)
    finally:
        try:
            os.unlink(wav_path)
        except OSError:
            pass
    return {"mode": "client_tts", "text": text}


def synthesize_speech_flexible(text: str, *, cfg: Optional[GlobalConfig] = None) -> dict[str, Any]:
    """Synthesize reply speech via the configured TTS engine without vendor lock-in."""
    cleaned = clean_speech_text(text)
    if not cleaned:
        return {"mode": "muted", "text": ""}
    active_cfg = cfg or db.get_global_config()
    engine_id = str(getattr(active_cfg, "ai_realtime_provider", "") or "")
    if engine_id in _CUSTOM_TTS_HANDLERS:
        return _CUSTOM_TTS_HANDLERS[engine_id](cleaned, active_cfg)

    tts_mode = str(getattr(active_cfg, "audio_tts_provider", "browser") or "browser")
    if tts_mode == "muted":
        return {"mode": "muted", "text": cleaned}
    if tts_mode == "openai_tts":
        try:
            return _synthesize_openai_tts(cleaned, active_cfg)
        except Exception as exc:
            logger.warning("OpenAI/Kokoro TTS failed, falling back to client TTS: %s", exc)
            return {"mode": "client_tts", "text": cleaned}
    if tts_mode == "system_sapi":
        return _synthesize_windows_sapi_wav(cleaned)
    return {"mode": "client_tts", "text": cleaned}
