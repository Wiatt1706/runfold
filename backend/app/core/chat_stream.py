"""Collect streamed model replies into the same provider payloads as non-stream requests."""
from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from threading import Event
from typing import Any

import httpx


def _events(response: httpx.Response, check: Callable[[], None]) -> Iterator[dict]:
    """Ignore SSE comments and transport metadata, including the provider's event name."""
    data: list[str] = []
    size = 0
    for line in response.iter_lines():
        check()
        size += len(line) + 1
        if size > 4_000_000:
            raise RuntimeError("模型响应过大")
        if line.startswith("data:"):
            data.append(line[5:].lstrip(" "))
        elif not line and data:
            raw = "\n".join(data)
            data.clear()
            if raw == "[DONE]":
                return
            message = json.loads(raw)
            if not isinstance(message, dict) or message.get("error") or message.get("type") == "error":
                raise RuntimeError("模型流返回错误")
            yield message


def _arguments(raw: str) -> dict:
    # Incomplete tool JSON must never reach the bridge's permissive legacy text parser.
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise RuntimeError("模型工具参数格式不完整")
    return value


def _openai(events: Iterator[dict], text: Callable[[str], None]) -> dict:
    content: list[str] = []
    reasoning: list[str] = []
    calls: dict[int, dict] = {}
    usage = None
    finish = None
    for event in events:
        if event.get("usage"):
            usage = event["usage"]
        for choice in event.get("choices", []):
            if choice.get("index", 0) != 0:
                continue
            delta = choice.get("delta") or {}
            piece = delta.get("content")
            if isinstance(piece, list):
                piece = "".join(p.get("text", "") for p in piece if p.get("type") == "text")
            r_piece = delta.get("reasoning_content")
            has_tool_delta = bool(delta.get("tool_calls"))
            if finish:
                if piece or has_tool_delta:
                    raise RuntimeError("模型在结束后又返回了内容")
                continue
            if isinstance(r_piece, str) and r_piece:
                # Retain internal reasoning for multi-turn tool continuity (e.g. DeepSeek-Reasoner)
                # without leaking private reasoning text into user stream deltas.
                reasoning.append(r_piece)
            if piece:
                content.append(piece)
                text(piece)
            for part in delta.get("tool_calls") or []:
                index = part.get("index", 0)
                if index not in calls:
                    calls[index] = {"type": "function", "id": "", "function": {"name": "", "arguments": ""}}
                tool = calls[index]
                fn = part.get("function") or {}
                tool["id"] += part.get("id") or ""
                tool["function"]["name"] += fn.get("name") or ""
                tool["function"]["arguments"] += fn.get("arguments") or ""
            finish = choice.get("finish_reason")
    if finish not in ("stop", "tool_calls") or (finish == "tool_calls" and not calls):
        raise RuntimeError("模型回复中断或被截断")
    for call in calls.values():
        _arguments(call["function"]["arguments"])
    message: dict[str, Any] = {"content": "".join(content), "tool_calls": [calls[k] for k in sorted(calls)]}
    if reasoning:
        message["reasoning_content"] = "".join(reasoning)
    return {"choices": [{"message": message, "finish_reason": finish}], "usage": usage}


def _anthropic(events: Iterator[dict], text: Callable[[str], None]) -> dict:
    blocks: dict[int, dict] = {}
    partial: dict[int, list[str]] = {}
    usage: dict = {}
    finish = None
    for event in events:
        kind = event.get("type")
        index = event.get("index")
        delta = event.get("delta") or {}
        if kind == "message_start":
            usage.update(event["message"].get("usage") or {})
        elif kind == "content_block_start":
            block = event["content_block"]
            if block["type"] in ("text", "tool_use"):
                blocks[index] = block
                if block.get("text"):
                    text(block["text"])
        elif kind == "content_block_delta":
            if delta.get("type") == "text_delta":
                piece = delta["text"]
                blocks[index]["text"] += piece
                text(piece)
            elif delta.get("type") == "input_json_delta":
                partial.setdefault(index, []).append(delta["partial_json"])
        elif kind == "content_block_stop" and index in partial:
            blocks[index]["input"] = _arguments("".join(partial.pop(index)))
        elif kind == "message_delta":
            finish = delta.get("stop_reason") or finish
            usage.update(event.get("usage") or {})
        elif kind == "message_stop":
            if partial or finish not in ("end_turn", "tool_use", "stop_sequence"):
                break
            return {"content": [blocks[i] for i in sorted(blocks)], "stop_reason": finish, "usage": usage}
    raise RuntimeError("模型回复中断或被截断")


class ActionLineBuffer:
    """Incrementally extract complete JSON-line actions from streamed model text deltas."""

    def __init__(self) -> None:
        self._buf = ""

    def feed(self, chunk: str) -> list[dict[str, Any]]:
        if not chunk:
            return []
        self._buf += chunk
        actions: list[dict[str, Any]] = []
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            parsed = self._parse_line(line)
            if parsed is not None:
                actions.append(parsed)
        return actions

    def flush(self) -> list[dict[str, Any]]:
        if not self._buf.strip():
            self._buf = ""
            return []
        line = self._buf
        self._buf = ""
        parsed = self._parse_line(line)
        return [parsed] if parsed is not None else []

    @staticmethod
    def _parse_line(line: str) -> dict[str, Any] | None:
        raw = line.strip()
        if not raw or raw.startswith("```"):
            return None
        try:
            obj = json.loads(raw)
        except Exception:
            return None
        if not isinstance(obj, dict):
            return None
        name = obj.get("tool") or obj.get("name") or obj.get("op")
        if not isinstance(name, str) or not name.strip():
            return None
        args = obj.get("args") if isinstance(obj.get("args"), dict) else obj.get("arguments")
        if not isinstance(args, dict):
            args = {k: v for k, v in obj.items() if k not in ("tool", "name", "op", "args", "arguments")}
        return {"name": name.strip(), "arguments": args}


class ChatStream:
    """One client per conversation turn. A disconnect prevents any subsequent tool dispatch."""

    def __init__(self, emit: Callable[[dict], None]):
        self._emit = emit
        self._closed = Event()
        self._client: httpx.Client | None = None
        self._streaming = True
        self._include_usage = True

    def emit(self, kind: str, **fields: Any) -> None:
        self.check()
        self._emit({"type": kind, **fields})

    def check(self) -> None:
        if self._closed.is_set():
            raise RuntimeError("请求已取消")

    def cancel(self) -> None:
        self._closed.set()

    def close(self) -> None:
        if self._client:
            self._client.close()

    @staticmethod
    def _complete(res: httpx.Response, anthropic: bool) -> dict:
        res.read()
        data = res.json()
        if not isinstance(data, dict) or data.get("error"):
            raise RuntimeError("模型响应错误")
        if anthropic:
            if not isinstance(data.get("content"), list) or data.get("stop_reason") == "max_tokens":
                raise RuntimeError("模型回复不完整")
        else:
            choice = (data.get("choices") or [{}])[0]
            if not choice.get("message") or choice.get("finish_reason") in ("length", "content_filter"):
                raise RuntimeError("模型回复不完整")
            for call in choice["message"].get("tool_calls") or []:
                raw = call["function"]["arguments"]
                if not isinstance(raw, dict):
                    _arguments(raw)
        return data

    def _stream_payload(self, payload: dict, anthropic: bool) -> dict:
        body = {**payload, "stream": True}
        if not anthropic and self._include_usage:
            body["stream_options"] = {"include_usage": True}
        return body

    def request(self, endpoint: str, headers: dict, payload: dict, timeout: float, anthropic: bool) -> dict:
        self.check()
        if self._client is None:
            self._client = httpx.Client()
        while self._streaming:
            with self._client.stream("POST", endpoint, headers=headers,
                                     json=self._stream_payload(payload, anthropic), timeout=timeout) as res:
                if res.status_code in (400, 422, 501):
                    err_low = res.read().decode("utf-8", "replace").lower()
                    if not anthropic and self._include_usage and (
                        "stream_options" in err_low or "include_usage" in err_low
                    ):
                        # Pre-stream rejection of stream_options: retry streaming cleanly without it.
                        self._include_usage = False
                        continue
                    if "stream" in err_low:
                        # Retry this model request only on an explicit pre-stream incompatibility.
                        # Neither prior rounds nor local actions are replayed.
                        self._streaming = False
                        break
                    res.raise_for_status()
                res.raise_for_status()
                if "application/json" in res.headers.get("content-type", "").lower():
                    return self._complete(res, anthropic)
                parse = _anthropic if anthropic else _openai
                return parse(_events(res, self.check), lambda piece: self.emit("delta", text=piece))
        self.check()
        res = self._client.post(endpoint, headers=headers, json=payload, timeout=timeout)
        res.raise_for_status()
        return self._complete(res, anthropic)

    def stream_lines(
        self,
        endpoint: str,
        headers: dict,
        payload: dict,
        timeout: float,
        anthropic: bool,
        on_action: Callable[[dict[str, Any]], bool],
    ) -> dict:
        """Stream model text deltas and invoke `on_action` on each complete JSON-line action."""
        self.check()
        if self._client is None:
            self._client = httpx.Client()
        buf = ActionLineBuffer()
        dispatched: list[dict[str, Any]] = []
        aborted = False

        def handle_piece(piece: str) -> None:
            nonlocal aborted
            if aborted:
                return
            for act in buf.feed(piece):
                dispatched.append(act)
                if on_action(act) is False:
                    aborted = True
                    return

        with self._client.stream("POST", endpoint, headers=headers,
                                 json=self._stream_payload(payload, anthropic), timeout=timeout) as res:
            res.raise_for_status()
            if "application/json" in res.headers.get("content-type", "").lower():
                data = self._complete(res, anthropic)
                raw_text = (
                    "".join(b.get("text", "") for b in data.get("content", []) if isinstance(b, dict))
                    if anthropic else str(((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
                )
                for act in buf.feed(raw_text) + buf.flush():
                    dispatched.append(act)
                    if on_action(act) is False:
                        break
                return {**data, "_streamed_actions": dispatched}

            parse = _anthropic if anthropic else _openai
            try:
                data = parse(_events(res, self.check), handle_piece)
            except RuntimeError:
                if not aborted:
                    raise
                data = {"choices": [{"message": {"content": ""}, "finish_reason": "stop"}], "usage": None}
            if not aborted:
                for act in buf.flush():
                    dispatched.append(act)
                    if on_action(act) is False:
                        break
            return {**data, "_streamed_actions": dispatched}
