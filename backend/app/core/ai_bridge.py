from __future__ import annotations
import base64
import json
import re
import time
from typing import Any, Optional
import httpx

from app.core.chat_stream import ActionLineBuffer, ChatStream
from app.core.vision_engine import capture_to_base64_jpeg
from app.database import db


def _extract_json(text: str) -> Any:
    raw = text.strip()
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", raw)
    if m:
        raw = m.group(1).strip()
    try:
        return json.loads(raw)
    except Exception:
        # Try finding first { ... } or [ ... ]
        for open_c, close_c in (("{", "}"), ("[", "]")):
            i = raw.find(open_c)
            j = raw.rfind(close_c)
            if i != -1 and j > i:
                try:
                    return json.loads(raw[i : j + 1])
                except Exception:
                    pass
    return raw


def usage_tokens(usage: Any) -> int | None:
    """Count a reported total once. Missing or malformed counters are not zero."""
    if not isinstance(usage, dict):
        return None
    if "total_tokens" in usage:
        parts = (usage["total_tokens"],)
    elif "input_tokens" in usage:
        parts = (usage["input_tokens"], usage.get("output_tokens"),
                 usage.get("cache_read_input_tokens", 0), usage.get("cache_creation_input_tokens", 0))
    else:
        parts = (usage.get("prompt_tokens"), usage.get("completion_tokens"))
    if not all(type(value) is int and value >= 0 for value in parts):
        return None
    total = sum(parts)
    return total if total < 2**63 else None


_RETRYABLE_AI_STATUS = {408, 425, 429, 500, 502, 503, 504}


def _ai_retry_delay(attempt: int, retry_after: str | None = None) -> float:
    raw = (retry_after or "").strip()
    if raw:
        try:
            return max(0.0, min(5.0, float(raw)))
        except ValueError:
            pass
    return min(4.0, 0.5 * (2 ** max(0, attempt)))


def _nonneg_int(val: Any) -> int:
    return val if type(val) is int and 0 <= val < 2**63 else 0


def extract_usage_details(usage: Any) -> dict[str, int] | None:
    """Normalize OpenAI / DeepSeek / Anthropic usage dicts into a consistent breakdown."""
    total = usage_tokens(usage)
    if total is None or not isinstance(usage, dict):
        return None
    if "input_tokens" in usage:
        cache_read = _nonneg_int(usage.get("cache_read_input_tokens"))
        cache_create = _nonneg_int(usage.get("cache_creation_input_tokens"))
        prompt = _nonneg_int(usage.get("input_tokens")) + cache_read + cache_create
        completion = _nonneg_int(usage.get("output_tokens"))
        reasoning = 0
    else:
        prompt = _nonneg_int(usage.get("prompt_tokens"))
        completion = _nonneg_int(usage.get("completion_tokens"))
        p_details = usage.get("prompt_tokens_details") if isinstance(usage.get("prompt_tokens_details"), dict) else {}
        c_details = usage.get("completion_tokens_details") if isinstance(usage.get("completion_tokens_details"), dict) else {}
        cache_read = _nonneg_int(usage.get("prompt_cache_hit_tokens")) or _nonneg_int(p_details.get("cached_tokens"))
        cache_create = _nonneg_int(usage.get("cache_creation_input_tokens"))
        reasoning = _nonneg_int(c_details.get("reasoning_tokens"))
    if prompt == 0 and completion == 0 and total > 0:
        prompt = total
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": total,
        "cache_read_tokens": cache_read,
        "cache_creation_tokens": cache_create,
        "reasoning_tokens": reasoning,
    }


def _approx_text_tokens(text: str) -> int:
    """Rough fallback estimate ONLY when provider omits usage (never mixed into reported_tokens)."""
    if not text:
        return 0
    ascii_chars = sum(1 for ch in text if ord(ch) < 128)
    non_ascii = len(text) - ascii_chars
    return max(1, int(round(ascii_chars / 3.8 + non_ascii * 1.15)))


def _estimate_payload_usage(payload: dict[str, Any], data: Any) -> dict[str, int]:
    in_parts: list[str] = []
    if isinstance(payload.get("system"), str):
        in_parts.append(payload["system"])
    for msg in payload.get("messages") or []:
        if not isinstance(msg, dict):
            continue
        c = msg.get("content")
        if isinstance(c, str):
            in_parts.append(c)
        elif isinstance(c, list):
            for blk in c:
                if isinstance(blk, dict):
                    if blk.get("type") == "text":
                        in_parts.append(str(blk.get("text") or ""))
                    elif blk.get("type") in ("image_url", "image"):
                        in_parts.append("x" * 1600)
        for tc in msg.get("tool_calls") or []:
            if isinstance(tc, dict):
                fn = tc.get("function") or {}
                in_parts.append(str(fn.get("name") or "") + str(fn.get("arguments") or ""))
    if payload.get("tools"):
        try:
            in_parts.append(json.dumps(payload["tools"], ensure_ascii=False))
        except Exception:
            pass
    out_parts: list[str] = []
    if isinstance(data, dict):
        if isinstance(data.get("content"), list):
            for blk in data["content"]:
                if isinstance(blk, dict):
                    if blk.get("type") == "text":
                        out_parts.append(str(blk.get("text") or ""))
                    elif blk.get("type") == "tool_use":
                        out_parts.append(json.dumps(blk.get("input") or {}, ensure_ascii=False))
        else:
            msg = ((data.get("choices") or [{}])[0].get("message") or {})
            out_parts.append(str(msg.get("content") or ""))
            out_parts.append(str(msg.get("reasoning_content") or ""))
            for tc in msg.get("tool_calls") or []:
                fn = (tc.get("function") or {}) if isinstance(tc, dict) else {}
                out_parts.append(str(fn.get("name") or "") + str(fn.get("arguments") or ""))
    prompt_est = _approx_text_tokens("\n".join(in_parts))
    completion_est = _approx_text_tokens("\n".join(out_parts))
    return {
        "prompt_tokens": prompt_est,
        "completion_tokens": completion_est,
        "total_tokens": prompt_est + completion_est,
        "cache_read_tokens": 0,
        "cache_creation_tokens": 0,
        "reasoning_tokens": 0,
    }


def _strip_images_from_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Strip image_url parts for text-only models (e.g. deepseek-chat / deepseek-reasoner) while preserving all DOM/UIA text."""
    cleaned: list[dict[str, Any]] = []
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, list):
            texts = [str(p.get("text") or "") for p in content if isinstance(p, dict) and p.get("type") == "text"]
            cleaned.append({**msg, "content": "\n".join(t for t in texts if t)})
        else:
            cleaned.append(dict(msg))
    return cleaned


_VISION_UNSUPPORTED_MARKERS = (
    "image_url", "unknown variant", "does not support image", "not support vision",
    "multimodal", "vision is not", "content must be a string", "invalid type for 'messages",
)


def empty_usage_summary() -> dict[str, Any]:
    return {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "cache_read_tokens": 0,
        "cache_creation_tokens": 0,
        "reasoning_tokens": 0,
        "calls": 0,
        "exact": True,
        "estimated": False,
        "models": [],
        "by_model": {},
    }


def safe_usage_summary(bridge: Any, fallback_result: Any = None, extra_bridge: Any = None) -> dict[str, Any]:
    """Extract JSON-serializable usage dict safely even when AIBridge is mocked in unit tests."""
    if bridge is not None:
        if extra_bridge is not None:
            merge_fn = getattr(bridge, "merge_usage", None)
            if callable(merge_fn):
                try:
                    merge_fn(extra_bridge)
                except Exception:
                    pass
        summary_fn = getattr(bridge, "usage_summary", None)
        if callable(summary_fn):
            try:
                cand = summary_fn()
                if isinstance(cand, dict) and isinstance(cand.get("total_tokens"), int):
                    return cand
            except Exception:
                pass
    if isinstance(fallback_result, dict):
        raw = fallback_result.get("usage")
        if isinstance(raw, dict) and isinstance(raw.get("total_tokens"), int):
            return raw
    return empty_usage_summary()


class MissingModelConfig(RuntimeError):
    pass


class AIBridge:
    """OpenAI-compatible LLM & Vision bridge for Digital Employee reasoning and visual locating."""

    def __init__(self, base_url: str = "", api_key: str = "", model: str = "", vision_model: str = "",
                 fast_model: str = "", *, stream: ChatStream | None = None, token_budget: int = 0,
                 fallback_model: str = "") -> None:
        self.stream = stream
        cfg = db.get_global_config()
        self.base_url = (base_url or cfg.ai_base_url or "https://api.openai.com/v1").rstrip("/")
        self.api_key = api_key or cfg.ai_api_key or ""
        self.model = model or cfg.ai_model or "gpt-4o"
        self.vision_model = vision_model or cfg.ai_vision_model or self.model
        raw_fast = fast_model or getattr(cfg, "ai_fast_model", "")
        self.fast_model = raw_fast.strip() if isinstance(raw_fast, str) and raw_fast.strip() else self.model
        raw_fallback = fallback_model or getattr(cfg, "ai_fallback_model", "")
        self.fallback_model = raw_fallback.strip() if isinstance(raw_fallback, str) else ""
        self.token_budget = max(0, int(token_budget or 0))
        # One bridge per worker, shared with its subworkflows and SDK calls.
        self.reported_tokens: int | None = 0
        self.last_call_tokens: int | None = None
        self._vision_unsupported = False
        self._usage_calls = 0
        self._usage_prompt = 0
        self._usage_completion = 0
        self._usage_total = 0
        self._usage_cache_read = 0
        self._usage_cache_creation = 0
        self._usage_reasoning = 0
        self._usage_exact = True
        self._usage_estimated = False
        self._usage_by_model: dict[str, dict[str, int]] = {}

    def _record_usage(self, data: Any, payload: dict[str, Any]) -> None:
        model_name = str(
            (data.get("model") if isinstance(data, dict) else "")
            or payload.get("model")
            or self.model
            or "unknown"
        ).strip()
        raw_usage = data.get("usage") if isinstance(data, dict) else None
        count = usage_tokens(raw_usage)
        self.last_call_tokens = count
        if self.reported_tokens is not None:
            total = self.reported_tokens + count if count is not None else None
            self.reported_tokens = total if total is not None and total < 2**63 else None

        details = extract_usage_details(raw_usage)
        self._usage_calls += 1
        if details is None:
            self._usage_exact = False
            self._usage_estimated = True
            details = _estimate_payload_usage(payload, data)
        self._usage_prompt += details["prompt_tokens"]
        self._usage_completion += details["completion_tokens"]
        self._usage_total += details["total_tokens"]
        self._usage_cache_read += details["cache_read_tokens"]
        self._usage_cache_creation += details["cache_creation_tokens"]
        self._usage_reasoning += details["reasoning_tokens"]
        bucket = self._usage_by_model.setdefault(
            model_name,
            {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "cache_read_tokens": 0, "reasoning_tokens": 0},
        )
        bucket["calls"] += 1
        bucket["prompt_tokens"] += details["prompt_tokens"]
        bucket["completion_tokens"] += details["completion_tokens"]
        bucket["total_tokens"] += details["total_tokens"]
        bucket["cache_read_tokens"] += details["cache_read_tokens"]
        bucket["reasoning_tokens"] += details["reasoning_tokens"]
        try:
            from app.core.ai_budget import record_and_alert
            record_and_alert(
                db, model_name, details["prompt_tokens"], details["completion_tokens"], details["total_tokens"],
            )
        except Exception:
            pass

    def usage_summary(self) -> dict[str, Any]:
        return {
            "prompt_tokens": self._usage_prompt,
            "completion_tokens": self._usage_completion,
            "total_tokens": self._usage_total,
            "cache_read_tokens": self._usage_cache_read,
            "cache_creation_tokens": self._usage_cache_creation,
            "reasoning_tokens": self._usage_reasoning,
            "calls": self._usage_calls,
            "exact": self._usage_exact,
            "estimated": self._usage_estimated,
            "models": list(self._usage_by_model.keys()),
            "by_model": {k: dict(v) for k, v in self._usage_by_model.items()},
        }

    def merge_usage(self, other: Any) -> None:
        if other is None:
            return
        if isinstance(other, AIBridge):
            if other.reported_tokens is None:
                self.reported_tokens = None
            elif self.reported_tokens is not None:
                self.reported_tokens += other.reported_tokens
        summary = other.usage_summary() if isinstance(other, AIBridge) else (other if isinstance(other, dict) else None)
        if not summary or not int(summary.get("calls") or 0):
            return
        self._usage_calls += int(summary.get("calls") or 0)
        self._usage_prompt += int(summary.get("prompt_tokens") or 0)
        self._usage_completion += int(summary.get("completion_tokens") or 0)
        self._usage_total += int(summary.get("total_tokens") or 0)
        self._usage_cache_read += int(summary.get("cache_read_tokens") or 0)
        self._usage_cache_creation += int(summary.get("cache_creation_tokens") or 0)
        self._usage_reasoning += int(summary.get("reasoning_tokens") or 0)
        if not summary.get("exact", True):
            self._usage_exact = False
        if summary.get("estimated"):
            self._usage_estimated = True
        for m, st in (summary.get("by_model") or {}).items():
            if not isinstance(st, dict):
                continue
            bucket = self._usage_by_model.setdefault(
                str(m),
                {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "cache_read_tokens": 0, "reasoning_tokens": 0},
            )
            for k in ("calls", "prompt_tokens", "completion_tokens", "total_tokens", "cache_read_tokens", "reasoning_tokens"):
                bucket[k] += int(st.get(k) or 0)

    def _check_token_budget(self) -> None:
        if self.token_budget > 0 and self.reported_tokens is not None and self.reported_tokens >= self.token_budget:
            raise RuntimeError(
                f"已触发单次运行 AI Token 预算熔断（已用 {self.reported_tokens} / 上限 {self.token_budget}），已自动停止以节省开支"
            )
        try:
            from app.core.ai_budget import enforce_ai_budget
            enforce_ai_budget(db)
        except RuntimeError:
            raise
        except Exception:
            pass

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._is_anthropic():
            if self.api_key:
                headers["x-api-key"] = self.api_key
            headers["anthropic-version"] = "2023-06-01"
            return headers
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _is_anthropic(self) -> bool:
        return "anthropic" in self.base_url.lower()

    def _ensure_configured(self, vision: bool = False) -> None:
        if not self.api_key and "localhost" not in self.base_url and "127.0.0.1" not in self.base_url:
            target = "视觉大模型接口" if vision else "大模型 Base URL 与 API Key"
            raise MissingModelConfig(f"尚未配置 AI API Key，请前往「数字员工配置」中填写{target}。")

    @staticmethod
    def _has_image_content(messages: list[dict[str, Any]]) -> bool:
        for msg in messages:
            content = msg.get("content")
            if isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and part.get("type") == "image_url":
                        return True
        return False

    def _request_json(self, endpoint: str, payload: dict[str, Any], timeout_sec: float) -> dict[str, Any]:
        attempts = 3
        last_error: Exception | None = None
        for attempt in range(attempts):
            try:
                with httpx.Client(timeout=timeout_sec) as client:
                    resp = client.post(endpoint, headers=self._headers(), json=payload)
                if resp.status_code < 400:
                    return resp.json()
                error = RuntimeError(f"AI 接口请求失败 ({resp.status_code}): {resp.text[:300]}")
                if resp.status_code not in _RETRYABLE_AI_STATUS or attempt >= attempts - 1:
                    raise error
                last_error = error
                time.sleep(_ai_retry_delay(attempt, resp.headers.get("Retry-After")))
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = exc
                if attempt >= attempts - 1:
                    raise
                time.sleep(_ai_retry_delay(attempt))
        raise last_error or RuntimeError("AI 接口请求失败")

    def _post_model(self, endpoint: str, payload: dict[str, Any], timeout_sec: float) -> dict[str, Any]:
        self._check_token_budget()
        used_payload = payload
        try:
            if self.stream:
                try:
                    data = self.stream.request(endpoint, self._headers(), payload, timeout_sec, self._is_anthropic())
                except (TypeError, ValueError, KeyError) as exc:
                    raise RuntimeError("模型响应格式异常") from exc
            else:
                used_payload = dict(payload)
                path = endpoint.split("?", 1)[0]
                supports_fallback = (
                    isinstance(used_payload.get("model"), str) and bool(used_payload.get("model"))
                    and (path.endswith("/chat/completions") or path.endswith("/messages"))
                )
                primary = str(used_payload.get("model") or "")
                try:
                    data = self._request_json(endpoint, used_payload, timeout_sec)
                except Exception as primary_exc:
                    fallback = self.fallback_model
                    if not supports_fallback or not fallback or fallback == primary:
                        raise
                    used_payload = {**used_payload, "model": fallback}
                    try:
                        data = self._request_json(endpoint, used_payload, timeout_sec)
                    except Exception as fallback_exc:
                        raise RuntimeError(
                            f"{primary_exc}；备用模型 {fallback} 也失败: {fallback_exc}"
                        ) from fallback_exc
        except Exception:
            # A failed request may still have reached the provider.
            self.reported_tokens = None
            self.last_call_tokens = None
            raise
        self._record_usage(data, used_payload)
        return data

    def stream_action_lines(
        self,
        messages: list[dict[str, Any]],
        on_action: Any,
        *,
        model: str = "",
        use_vision: bool = False,
        temperature: float = 0.1,
        timeout_sec: float = 60.0,
        max_tokens: Optional[int] = 800,
    ) -> dict[str, Any]:
        """Stream compact JSON-line actions from model content deltas and dispatch per newline."""
        self._check_token_budget()
        has_img = use_vision or self._has_image_content(messages)
        self._ensure_configured(vision=has_img)
        chosen_model = model or (self.vision_model if has_img else self.model)
        if self._is_anthropic():
            endpoint = f"{self.base_url}/messages"
            sys_parts = [str(m.get("content") or "").strip() for m in messages if m.get("role") == "system" and str(m.get("content") or "").strip()]
            anth_msgs = [m for m in messages if m.get("role") != "system"]
            payload: dict[str, Any] = {
                "model": chosen_model,
                "messages": anth_msgs,
                "max_tokens": int(max_tokens or 800),
                "temperature": temperature,
            }
            if sys_parts:
                payload["system"] = "\n\n".join(sys_parts)
        else:
            endpoint = f"{self.base_url}/chat/completions"
            payload = {
                "model": chosen_model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": int(max_tokens or 800),
            }

        if self.stream:
            data = self.stream.stream_lines(endpoint, self._headers(), payload, timeout_sec, self._is_anthropic(), on_action)
            self._record_usage(data, payload)
        else:
            data = self._post_model(endpoint, payload, timeout_sec)
            raw_text = (
                "".join(b.get("text", "") for b in data.get("content", []) if isinstance(b, dict))
                if self._is_anthropic() else str(((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
            )
            buf = ActionLineBuffer()
            dispatched: list[dict[str, Any]] = []
            for act in buf.feed(raw_text) + buf.flush():
                dispatched.append(act)
                if on_action(act) is False:
                    break
            data = {**data, "_streamed_actions": dispatched}
        return data

    def _post_chat(self, payload: dict[str, Any], timeout_sec: float) -> dict[str, Any]:
        return self._post_model(f"{self.base_url}/chat/completions", payload, timeout_sec)

    def _post_anthropic_chat(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str,
        tools: Optional[list[dict[str, Any]]] = None,
        tool_choice: str = "auto",
        temperature: float = 0.1,
        max_tokens: Optional[int] = 2000,
        timeout_sec: float = 90.0,
    ) -> dict[str, Any]:
        """Translate OpenAI-style messages & tool schemas to Anthropic `/v1/messages` and normalize response."""
        sys_parts: list[str] = []
        anth_msgs: list[dict[str, Any]] = []

        for m in messages:
            role = m.get("role", "user")
            content = m.get("content")
            if role == "system":
                if isinstance(content, str) and content.strip():
                    sys_parts.append(content.strip())
                continue
            if role == "tool":
                anth_msgs.append({
                    "role": "user",
                    "content": [{
                        "type": "tool_result",
                        "tool_use_id": m.get("tool_call_id", ""),
                        "content": str(content or ""),
                    }],
                })
                continue
            if role == "assistant" and m.get("tool_calls"):
                blocks: list[dict[str, Any]] = []
                if isinstance(content, str) and content.strip():
                    blocks.append({"type": "text", "text": content})
                for tc in m["tool_calls"]:
                    fn = tc.get("function") or {}
                    raw_args = fn.get("arguments", "{}")
                    parsed = _extract_json(raw_args) if isinstance(raw_args, str) else raw_args
                    blocks.append({
                        "type": "tool_use",
                        "id": tc.get("id", ""),
                        "name": fn.get("name", ""),
                        "input": parsed if isinstance(parsed, dict) else {},
                    })
                anth_msgs.append({"role": "assistant", "content": blocks})
                continue

            if isinstance(content, list):
                blocks = []
                for part in content:
                    if not isinstance(part, dict):
                        continue
                    if part.get("type") == "text":
                        blocks.append({"type": "text", "text": part.get("text", "")})
                    elif part.get("type") == "image_url":
                        url = (part.get("image_url") or {}).get("url", "")
                        if url.startswith("data:") and ";base64," in url:
                            header, b64 = url.split(";base64,", 1)
                            media_type = header.split("data:", 1)[1] or "image/jpeg"
                            blocks.append({
                                "type": "image",
                                "source": {"type": "base64", "media_type": media_type, "data": b64},
                            })
                anth_msgs.append({"role": "user" if role == "user" else "assistant", "content": blocks})
            else:
                anth_msgs.append({"role": "user" if role == "user" else "assistant", "content": str(content or "")})

        payload: dict[str, Any] = {
            "model": model,
            "messages": anth_msgs,
            "max_tokens": int(max_tokens or 2048),
            "temperature": temperature,
        }
        if sys_parts:
            payload["system"] = "\n\n".join(sys_parts)
        if tools:
            payload["tools"] = [
                {
                    "name": (t.get("function") or {}).get("name", ""),
                    "description": (t.get("function") or {}).get("description", ""),
                    "input_schema": (t.get("function") or {}).get("parameters", {"type": "object", "properties": {}}),
                }
                for t in tools
            ]
            if tool_choice == "required":
                payload["tool_choice"] = {"type": "any"}
            else:
                payload["tool_choice"] = {"type": "auto"}

        endpoint = self.base_url if self.base_url.endswith("/messages") else f"{self.base_url}/messages"
        data = self._post_model(endpoint, payload, timeout_sec)

        texts: list[str] = []
        calls: list[dict[str, Any]] = []
        for idx, blk in enumerate(data.get("content") or []):
            if not isinstance(blk, dict):
                continue
            if blk.get("type") == "text":
                texts.append(str(blk.get("text") or ""))
            elif blk.get("type") == "tool_use":
                inp = blk.get("input") if isinstance(blk.get("input"), dict) else {}
                calls.append({
                    "id": str(blk.get("id") or f"call_{idx}"),
                    "name": str(blk.get("name") or ""),
                    "arguments": inp,
                    "raw_arguments": json.dumps(inp, ensure_ascii=False),
                })

        return {
            "content": "\n".join(filter(None, texts)),
            "tool_calls": calls,
            "raw_message": data,
            "finish_reason": str(data.get("stop_reason") or ""),
            "usage": data.get("usage") or {},
        }

    def ask(
        self,
        prompt: str,
        system: str = "你是精准高效的自动化数字员工决策助手，请简洁、准确地回答。",
        model: str = "",
        expect_json: bool = False,
        temperature: float = 0.2,
        timeout_sec: float = 60.0,
        max_tokens: Optional[int] = None,
    ) -> Any:
        self._ensure_configured(vision=False)

        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        if self._is_anthropic():
            res = self._post_anthropic_chat(
                messages,
                model=model or self.model,
                temperature=temperature,
                max_tokens=max_tokens,
                timeout_sec=timeout_sec,
            )
            return _extract_json(res["content"]) if expect_json else res["content"]

        payload: dict[str, Any] = {
            "model": model or self.model,
            "messages": messages,
            "temperature": temperature,
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if expect_json:
            payload["response_format"] = {"type": "json_object"}

        try:
            data = self._post_chat(payload, timeout_sec)
        except RuntimeError as exc:
            if expect_json and any(code in str(exc) for code in ("(400)", "(422)")):
                payload.pop("response_format", None)
                data = self._post_chat(payload, timeout_sec)
            else:
                raise
        content = data["choices"][0]["message"]["content"]
        return _extract_json(content) if expect_json else content

    @staticmethod
    def _fallback_parse_text_tool_call(content_str: str, tools: Optional[list[dict[str, Any]]]) -> list[dict[str, Any]]:
        if not tools or not content_str.strip():
            return []
        valid_names = {str((t.get("function") or {}).get("name") or "") for t in tools}
        parsed = _extract_json(content_str)
        if not isinstance(parsed, dict):
            return []
        tname = str(parsed.get("tool") or parsed.get("name") or "").strip()
        if tname not in valid_names:
            return []
        targs = parsed.get("arguments") or parsed.get("args") or {}
        if not isinstance(targs, dict):
            targs = {}
        return [{
            "id": "call_fallback_0",
            "name": tname,
            "arguments": targs,
            "raw_arguments": json.dumps(targs, ensure_ascii=False),
        }]

    def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: Optional[list[dict[str, Any]]] = None,
        *,
        model: str = "",
        use_vision: bool = False,
        tool_choice: str = "auto",
        temperature: float = 0.1,
        timeout_sec: float = 90.0,
        max_tokens: Optional[int] = 2000,
    ) -> dict[str, Any]:
        """Execute one chat completion round across OpenAI-compatible or Anthropic endpoints with tool schemas."""
        has_img = use_vision or self._has_image_content(messages)
        if has_img and self._vision_unsupported:
            messages = _strip_images_from_messages(messages)
            has_img = False
        self._ensure_configured(vision=has_img)

        chosen_model = model or (self.vision_model if has_img else self.model)
        if self._is_anthropic():
            return self._post_anthropic_chat(
                messages,
                model=chosen_model,
                tools=tools,
                tool_choice=tool_choice,
                temperature=temperature,
                max_tokens=max_tokens,
                timeout_sec=timeout_sec,
            )

        payload: dict[str, Any] = {
            "model": chosen_model,
            "messages": messages,
            "temperature": temperature,
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice

        prev_reported = self.reported_tokens
        try:
            data = self._post_chat(payload, timeout_sec)
        except (RuntimeError, httpx.HTTPStatusError) as exc:
            err_body = ""
            status_code = 0
            if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None:
                status_code = exc.response.status_code
                try:
                    err_body = exc.response.text[:400]
                except Exception:
                    err_body = str(exc)
            err_low = f"{exc} {err_body}".lower()
            is_client_err = status_code in (400, 422) or any(code in err_low for code in ("(400)", "(422)"))
            if is_client_err and has_img and any(m in err_low for m in _VISION_UNSUPPORTED_MARKERS):
                # Text-only model (e.g. deepseek-chat / deepseek-reasoner) rejected image_url:
                # strip images and gracefully continue with structured DOM/UIA text!
                self._vision_unsupported = True
                self.reported_tokens = prev_reported
                payload["messages"] = _strip_images_from_messages(messages)
                payload["model"] = model or self.model
                data = self._post_chat(payload, timeout_sec)
            elif tools and tool_choice == "required" and is_client_err:
                self.reported_tokens = prev_reported
                payload["tool_choice"] = "auto"
                data = self._post_chat(payload, timeout_sec)
            else:
                raise

        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        raw_content = msg.get("content")
        if isinstance(raw_content, list):
            text_parts = [p.get("text", "") for p in raw_content if isinstance(p, dict) and p.get("type") == "text"]
            content_str = "\n".join(filter(None, text_parts))
        else:
            content_str = str(raw_content or "")

        normalized_calls: list[dict[str, Any]] = []
        for idx, tc in enumerate(msg.get("tool_calls") or []):
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments", "{}")
            if isinstance(raw_args, dict):
                parsed_args = raw_args
            else:
                parsed = _extract_json(str(raw_args or "{}"))
                parsed_args = parsed if isinstance(parsed, dict) else {"_raw": str(raw_args or "")}
            normalized_calls.append({
                "id": str(tc.get("id") or f"call_{idx}"),
                "name": str(fn.get("name") or ""),
                "arguments": parsed_args,
                "raw_arguments": raw_args if isinstance(raw_args, str) else json.dumps(parsed_args, ensure_ascii=False),
            })

        if not normalized_calls and tools:
            normalized_calls = self._fallback_parse_text_tool_call(content_str, tools)

        return {
            "content": content_str,
            "tool_calls": normalized_calls,
            "raw_message": msg,
            "finish_reason": str(choice.get("finish_reason") or ""),
            "usage": data.get("usage") or {},
        }

    def run_tool_loop(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        tool_executor: Any,
        *,
        max_rounds: int = 8,
        model: str = "",
        use_vision: bool = False,
        temperature: float = 0.1,
        timeout_sec: float = 90.0,
        max_tokens: Optional[int] = 2400,
        stop_checker: Any = None,
        on_round: Any = None,
    ) -> dict[str, Any]:
        """Run a bounded multi-turn Tool-Calling loop until the model stops calling tools or max_rounds is hit."""
        convo = [dict(m) for m in messages]
        trace: list[dict[str, Any]] = []
        cap = max(1, min(30, int(max_rounds or 8)))
        last_content = ""
        terminated_by_limit = False

        declared = {tool["function"]["name"] for tool in tools} if self.stream else set()
        for round_idx in range(1, cap + 1):
            if self.stream and round_idx > 1:
                self.stream.emit("reset")
            if stop_checker:
                stop_checker()
            resp = self.chat_with_tools(
                convo,
                tools=tools,
                model=model,
                use_vision=use_vision,
                temperature=temperature,
                timeout_sec=timeout_sec,
                max_tokens=max_tokens,
            )
            last_content = resp["content"]
            calls = resp["tool_calls"]
            if not calls:
                convo.append({"role": "assistant", "content": last_content})
                break

            assistant_entry: dict[str, Any] = {
                "role": "assistant",
                "content": last_content or None,
                "tool_calls": [
                    {
                        "id": tc["id"],
                        "type": "function",
                        "function": {"name": tc["name"], "arguments": tc["raw_arguments"]},
                    }
                    for tc in calls
                ],
            }
            raw_msg = resp.get("raw_message")
            reasoning = resp.get("reasoning_content")
            if not reasoning and isinstance(raw_msg, dict):
                reasoning = raw_msg.get("reasoning_content")
            if isinstance(reasoning, str) and reasoning:
                assistant_entry["reasoning_content"] = reasoning
            convo.append(assistant_entry)

            round_results: list[dict[str, Any]] = []
            stop_now = False
            for tc in calls:
                if self.stream:
                    if tc["name"] in declared:
                        self.stream.emit("tool", name=tc["name"])
                    self.stream.check()
                if stop_checker:
                    stop_checker()
                try:
                    out = tool_executor(tc["name"], tc["arguments"])
                except Exception as exc:
                    out = {"ok": False, "error": str(exc)}
                if isinstance(out, dict) and out.get("_terminate_loop"):
                    stop_now = True
                serialized = json.dumps(out, ensure_ascii=False, default=str)
                if len(serialized) > 12000:
                    serialized = serialized[:12000] + "...(truncated)"
                convo.append({
                    "role": "tool",
                    "tool_call_id": tc["id"],
                    "content": serialized,
                })
                entry = {"round": round_idx, "tool": tc["name"], "args": tc["arguments"], "result": out}
                trace.append(entry)
                round_results.append(entry)

            if on_round:
                on_round(round_idx, resp, round_results)
            if stop_now:
                break
        else:
            terminated_by_limit = True
            if trace and not last_content.strip():
                try:
                    if self.stream:
                        self.stream.emit("reset")
                    if stop_checker:
                        stop_checker()
                    convo.append({
                        "role": "user",
                        "content": "工具调用轮次已达上限，请直接根据目前已完成的结果向用户给出清晰简洁的中文总结，并说明下一步建议。",
                    })
                    final_resp = self.chat_with_tools(
                        convo,
                        tools=None,
                        model=model,
                        use_vision=False,
                        temperature=temperature,
                        timeout_sec=timeout_sec,
                        max_tokens=min(int(max_tokens or 1600), 1600),
                    )
                    last_content = final_resp["content"]
                    if last_content:
                        convo.append({"role": "assistant", "content": last_content})
                except Exception:
                    pass

        return {
            "content": last_content,
            "rounds": len({t["round"] for t in trace}) or (1 if last_content else 0),
            "tool_trace": trace,
            "messages": convo,
            "hit_limit": terminated_by_limit,
            "usage": self.usage_summary(),
        }

    def see(
        self,
        prompt: str,
        region: Optional[dict[str, int]] = None,
        window_title: str = "",
        model: str = "",
        expect_json: bool = False,
        timeout_sec: float = 90.0,
    ) -> dict[str, Any]:
        """Capture current screen/window and ask a Vision LLM to analyze or return target [x, y] coordinates."""
        self._ensure_configured(vision=True)

        snap = capture_to_base64_jpeg(region=region, window_title=window_title, max_width=1600, quality=85)
        img_w = int(snap["orig_width"] * snap["scale"])
        img_h = int(snap["orig_height"] * snap["scale"])

        sys_hint = (
            f"你正在查看一张尺寸为 {img_w}x{img_h} 像素的桌面截图。"
            "如果用户要求定位某个界面元素以便点击，请返回严格 JSON："
            '{"found": true, "x": 像素X, "y": 像素Y, "reason": "简短说明"}；'
            '如果找不到则返回 {"found": false, "reason": "..."}。'
        )
        messages = [
            {"role": "system", "content": sys_hint},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": snap["data_url"]}},
                ],
            },
        ]

        payload: dict[str, Any] = {
            "model": model or self.vision_model,
            "messages": messages,
            "temperature": 0.1,
        }
        data = self._post_chat(payload, timeout_sec)
        raw_text = data["choices"][0]["message"]["content"]
        parsed = _extract_json(raw_text)

        result: dict[str, Any] = {"raw": raw_text, "parsed": parsed}
        # Map returned image coordinates back to absolute physical desktop coordinates!
        if isinstance(parsed, dict) and parsed.get("found") and "x" in parsed and "y" in parsed:
            scale = snap["scale"] or 1.0
            abs_x = int(round(float(parsed["x"]) / scale)) + snap["offset_x"]
            abs_y = int(round(float(parsed["y"]) / scale)) + snap["offset_y"]
            result["found"] = True
            result["x"] = abs_x
            result["y"] = abs_y
        else:
            result["found"] = False
        return result

    @staticmethod
    def _infer_audio_format(filename: str, mime_type: str) -> str:
        low = f"{filename} {mime_type}".lower()
        for ext in ("wav", "mp3", "m4a", "mp4", "ogg", "webm"):
            if ext in low:
                return "mp4" if ext == "m4a" else ext
        return "webm"

    def transcribe_audio(
        self,
        audio_bytes: bytes,
        *,
        filename: str = "voice.webm",
        mime_type: str = "audio/webm",
        model: str = "whisper-1",
        timeout_sec: float = 45.0,
    ) -> str:
        """Transcribe uploaded voice audio via `/audio/transcriptions` with multimodal `chat/completions` fallback."""
        self._ensure_configured(vision=False)
        if self._is_anthropic():
            raise RuntimeError("当前配置的 Anthropic 接口暂不支持音频转写，请换用 OpenAI/Gemini 兼容接口。")
        if not audio_bytes:
            raise ValueError("音频内容为空")

        bearer_headers: dict[str, str] = {}
        if self.api_key:
            bearer_headers["Authorization"] = f"Bearer {self.api_key}"

        fmt = self._infer_audio_format(filename or "", mime_type or "")
        files = {"file": (filename or f"voice.{fmt}", audio_bytes, mime_type or f"audio/{fmt}")}
        data = {"model": model or "whisper-1", "language": "zh"}
        with httpx.Client(timeout=timeout_sec) as client:
            resp = client.post(
                f"{self.base_url}/audio/transcriptions",
                headers=bearer_headers,
                files=files,
                data=data,
            )
            if resp.status_code < 400:
                payload = resp.json()
                text = str(payload.get("text") or "").strip()
                if text:
                    return text

            # Fallback for Gemini OpenAI-compat / GPT-4o multimodal gateways that omit /audio/transcriptions
            if resp.status_code in (400, 404, 405, 501):
                b64 = base64.b64encode(audio_bytes).decode("ascii")
                chat_payload = {
                    "model": self.model,
                    "temperature": 0.0,
                    "max_tokens": 500,
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": "请精确转写这段语音的文字内容，只输出转写文本本身，不要解释或加引号。"},
                                {"type": "input_audio", "input_audio": {"data": b64, "format": fmt}},
                            ],
                        }
                    ],
                }
                c_resp = client.post(
                    f"{self.base_url}/chat/completions",
                    headers=self._headers(),
                    json=chat_payload,
                )
                if c_resp.status_code < 400:
                    c_data = c_resp.json()
                    choices = c_data.get("choices") or []
                    if choices:
                        msg = (choices[0].get("message") or {}).get("content") or ""
                        return str(msg).strip()

            raise RuntimeError(f"语音转写请求失败 ({resp.status_code}): {resp.text[:240]}")
