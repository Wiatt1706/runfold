"""Streaming mid-sentence clause segmenter, <35ms Fast Reflex executor, and Zero-Focus Parallel Copilot.

Implements the core interaction breakthroughs:
1. "话没说完就开工": `IncrementalClauseSegmenter` commits completed sub-clauses while the user is still speaking,
   dispatching instant reflex commands (<35ms, 0 LLM tokens) and spawning background tasks mid-utterance.
2. "不抢鼠标": `ParallelBackgroundCopilot` operates background/side windows and browser tabs via silent UIA,
   Win32 PostMessage, and Playwright DOM channels while broadcasting AI Ghost Cursor coordinates `(cx, cy)`
   without moving the user's physical cursor or stealing active editor focus.
3. "关键时刻绝不乱来": Every mutating step runs under `ActionContract` + `safety_gate_broker`, halting on
   send/delete/payment/credential operations and aborting <1ms on double-Esc.
"""
from __future__ import annotations

import concurrent.futures
import logging
import re
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from app.core.ai_agent import run_bounded_agent
from app.core.ai_bridge import AIBridge, MissingModelConfig
from app.core.intent_router import execute_control_command, match_control_command
from app.core.run_context import StopRequestedError
from app.core.sensory_motor import get_sensory_motor
from app.core.window_engine import activate_window, find_window
from app.database import db
from app.engine.action_contract import ContractAssessment, safety_gate_broker

logger = logging.getLogger(__name__)

# ---- 1. App Alias Map for Natural Language Window Targeting ----
_APP_ALIASES: dict[str, tuple[str, str]] = {
    "浏览器": ("", "chrome"),
    "谷歌浏览器": ("", "chrome"),
    "chrome": ("", "chrome"),
    "edge": ("", "msedge"),
    "火狐": ("", "firefox"),
    "微信": ("微信", "WeChat"),
    "企业微信": ("企业微信", "WXWork"),
    "飞书": ("飞书", "Feishu"),
    "钉钉": ("钉钉", "DingTalk"),
    "邮箱": ("邮件", "olk"),
    "邮件": ("邮件", "olk"),
    "outlook": ("Outlook", "olk"),
    "记事本": ("记事本", "notepad"),
    "notepad": ("Notepad", "notepad"),
    "终端": ("", "WindowsTerminal"),
    "命令行": ("", "powershell"),
    "编辑器": ("Visual Studio Code", "Code"),
    "vscode": ("Visual Studio Code", "Code"),
    "资源管理器": ("文件资源管理器", "explorer"),
}


def resolve_target_window(
    app_hint: str = "",
    *,
    prefer_background: bool = True,
) -> Optional[dict[str, Any]]:
    """Find a target desktop window by natural-language app name or pick the side background window."""
    provider = get_sensory_motor()
    hint = str(app_hint or "").strip()
    if hint:
        low = hint.lower()
        for alias, (title_pat, proc_pat) in _APP_ALIASES.items():
            if alias in low:
                win = provider.find_parallel_window(
                    title_pattern=title_pat,
                    process_pattern=proc_pat,
                    prefer_background=False,
                )
                if win:
                    return win
                if proc_pat == "chrome":
                    for alt_proc in ("msedge", "firefox", "brave"):
                        win = provider.find_parallel_window("", alt_proc, False)
                        if win:
                            return win
        win = provider.find_parallel_window(title_pattern=hint, process_pattern="", prefer_background=False)
        if win:
            return win
    return provider.find_parallel_window("", "", prefer_background=prefer_background)


# ---- 2. Incremental Mid-Sentence Clause Segmenter ----
_CLAUSE_SPLIT_RE = re.compile(
    r"(?:[，,。；;！!？?]+\s*(?:(?:然后|接着|顺便|再帮我|同时|另外|完了之后|and\s+then)\s*)?|"
    r"\s+(?:然后|接着|顺便|再帮我|同时|另外|完了之后|and\s+then)\s*|"
    r"(?<=[^\s，,。；;])(?:然后|接着|顺便|再帮我|同时|另外))",
    re.IGNORECASE,
)

_NORM_STRIP_RE = re.compile(r"[\s，,。；;！!？?、~～·]+")


def _norm_clause(text: str) -> str:
    return _NORM_STRIP_RE.sub("", str(text or "").lower())


class IncrementalClauseSegmenter:
    """Commits completed sub-clauses from live interim speech before the user finishes the full sentence."""

    def __init__(self, *, min_clause_chars: int = 2) -> None:
        self.min_clause_chars = max(2, int(min_clause_chars))
        self._committed_norms: list[str] = []
        self._last_partial: str = ""
        self._stable_hits: int = 0

    def reset(self) -> None:
        self._committed_norms.clear()
        self._last_partial = ""
        self._stable_hits = 0

    def _is_already_committed(self, clause: str) -> bool:
        norm = _norm_clause(clause)
        if not norm or len(norm) < self.min_clause_chars:
            return True
        for prev in self._committed_norms:
            if norm == prev or prev.startswith(norm):
                return True
        return False

    def _extract_clauses(self, text: str) -> list[str]:
        parts = [p.strip(" ，,。；;！!？?") for p in _CLAUSE_SPLIT_RE.split(text or "")]
        return [p for p in parts if len(_norm_clause(p)) >= self.min_clause_chars]

    def feed_partial(self, partial_text: str) -> list[str]:
        """Inspect streaming interim transcript and return newly completed mid-sentence clauses."""
        raw = str(partial_text or "").strip()
        if not raw:
            return []

        if raw == self._last_partial:
            self._stable_hits += 1
        else:
            self._last_partial = raw
            self._stable_hits = 1

        clauses = self._extract_clauses(raw)
        newly_ready: list[str] = []

        # All clauses strictly BEFORE the trailing active clause are complete because a delimiter/connector followed.
        if len(clauses) >= 2:
            for finished_clause in clauses[:-1]:
                if not self._is_already_committed(finished_clause):
                    self._committed_norms.append(_norm_clause(finished_clause))
                    newly_ready.append(finished_clause)

        # If the trailing (or sole) clause is an unambiguous fast reflex command and stabilized (or ends with punctuation),
        # fire it immediately without waiting for utterance end!
        trailing = clauses[-1] if clauses else raw.strip(" ，,。；;！!？?")
        trailing_ended = bool(raw and raw[-1] in "，,。；;！!？?")
        if (
            trailing
            and not self._is_already_committed(trailing)
            and classify_fast_reflex(trailing) is not None
            and (trailing_ended or self._stable_hits >= 2)
        ):
            self._committed_norms.append(_norm_clause(trailing))
            newly_ready.append(trailing)

        return newly_ready

    def feed_final(self, final_text: str) -> list[str]:
        """Commit remaining unexecuted clause(s) at utterance end without re-running mid-sentence clauses."""
        raw = str(final_text or "").strip()
        if not raw:
            self.reset()
            return []

        clauses = self._extract_clauses(raw)
        remaining: list[str] = []
        for c in clauses:
            norm = _norm_clause(c)
            if not norm:
                continue
            # Skip any clause already committed mid-sentence.
            if any(norm == prev or (len(norm) >= 3 and norm in prev) for prev in self._committed_norms):
                continue
            self._committed_norms.append(norm)
            remaining.append(c)

        self.reset()
        return remaining


# ---- 3. <35ms Fast Reflex Classifier & Zero-Focus Executor ----
_APPROVE_GATE_RE = re.compile(
    r"^(?:确认|确认执行|确认发送|确认提交|确认删除|确认付款|允许|允许执行|同意|放行|继续发|可以发|yes|confirm|approve)$",
    re.IGNORECASE,
)
_REJECT_GATE_RE = re.compile(
    r"^(?:取消|取消操作|别发|别发了|不要发|别删|别点|算了|拒绝|拦截|不发|no|cancel|reject|deny)$",
    re.IGNORECASE,
)
_PAGE_DOWN_RE = re.compile(
    r"^(?:请|帮我|把右边)?(?:下一页|往下翻|往下翻页|向下翻|向下翻页|翻一页|翻页|下翻|page\s*down|next\s*page)$",
    re.IGNORECASE,
)
_PAGE_UP_RE = re.compile(
    r"^(?:请|帮我|把右边)?(?:上一页|往上翻|往上翻页|向上翻|向上翻页|上翻|page\s*up|prev(?:ious)?\s*page)$",
    re.IGNORECASE,
)
_SCROLL_DOWN_RE = re.compile(
    r"^(?:请|帮我|把右边)?(?:往下滚|往下滑|向下滚动?|下滑(?:一点)?|scroll\s*down)$",
    re.IGNORECASE,
)
_SCROLL_UP_RE = re.compile(
    r"^(?:请|帮我|把右边)?(?:往上滚|往上滑|向上滚动?|上滑(?:一点)?|scroll\s*up)$",
    re.IGNORECASE,
)
_SCROLL_TOP_RE = re.compile(
    r"^(?:请|帮我|把右边)?(?:回到顶部|滚到顶|滑到顶|到顶部|scroll\s*to\s*top)$",
    re.IGNORECASE,
)
_SCROLL_BOTTOM_RE = re.compile(
    r"^(?:请|帮我|把右边)?(?:滑到底|滚到底|到底部|跳到底部|scroll\s*to\s*bottom)$",
    re.IGNORECASE,
)
_PIN_BG_RE = re.compile(
    r"^(?:右边盯着|后台锁定|后台操作|锁定右边的?|操作右边的?)\s*(.{1,24})$",
    re.IGNORECASE,
)
_SWITCH_WIN_RE = re.compile(
    r"^(?:请|帮我)?(?:切到|切换到|激活|切回|打开窗口|switch\s+to)\s*(.{1,24})$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ReflexIntent:
    kind: str
    arg: str = ""


def classify_fast_reflex(clause: str) -> Optional[ReflexIntent]:
    """Sub-millisecond deterministic matcher for instant zero-LLM micro-commands."""
    cleaned = re.sub(r"[\s。，,.!！?？~～]+", " ", str(clause or "")).strip()
    if not cleaned or len(cleaned) > 28:
        return None

    ctrl = match_control_command(cleaned)
    if ctrl is not None:
        return ReflexIntent(kind=f"control_{ctrl}")

    if safety_gate_broker.latest_pending() is not None:
        if _APPROVE_GATE_RE.match(cleaned):
            return ReflexIntent(kind="gate_approve")
        if _REJECT_GATE_RE.match(cleaned):
            return ReflexIntent(kind="gate_reject")

    if _PAGE_DOWN_RE.match(cleaned):
        return ReflexIntent(kind="page_down")
    if _PAGE_UP_RE.match(cleaned):
        return ReflexIntent(kind="page_up")
    if _SCROLL_DOWN_RE.match(cleaned):
        return ReflexIntent(kind="scroll_down")
    if _SCROLL_UP_RE.match(cleaned):
        return ReflexIntent(kind="scroll_up")
    if _SCROLL_TOP_RE.match(cleaned):
        return ReflexIntent(kind="scroll_top")
    if _SCROLL_BOTTOM_RE.match(cleaned):
        return ReflexIntent(kind="scroll_bottom")

    m_pin = _PIN_BG_RE.match(cleaned)
    if m_pin:
        return ReflexIntent(kind="pin_background", arg=m_pin.group(1).strip())

    m_sw = _SWITCH_WIN_RE.match(cleaned)
    if m_sw:
        return ReflexIntent(kind="switch_window", arg=m_sw.group(1).strip())

    return None


# ---- 4. Zero-Focus Lightweight Execution Context for Parallel Background Tasks ----
class _ZeroFocusInputStub:
    def type(self, text: str, press_enter: bool = False) -> None:
        raise RejectedByZeroFocusError("零抢占后台模式禁止盲目向当前前台焦点打字，请使用带 element_id 的 UIA 或网页控件输入。")


class _ZeroFocusKeyboardStub:
    def hotkey(self, keys: str) -> None:
        raise RejectedByZeroFocusError(f"零抢占后台模式已拦截全局热键 `{keys}`，避免打断你正在输入的窗口。")


class _ZeroFocusMouseStub:
    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> None:
        raise RejectedByZeroFocusError("零抢占后台模式禁止移动物理鼠标，请使用后台窗口句柄点击或 UIA 静默模式。")


class RejectedByZeroFocusError(RuntimeError):
    pass


class _ZeroFocusAIAdapter:
    def __init__(self, bridge: AIBridge) -> None:
        self._bridge = bridge

    def chat_with_tools(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        model: str = "",
        temperature: float = 0.1,
    ) -> dict[str, Any]:
        return self._bridge.chat_with_tools(
            messages=messages,
            tools=tools,
            model=model or self._bridge.vision_model or self._bridge.model,
            temperature=temperature,
        )


class ZeroFocusTaskContext:
    """Isolated context for background copilot tasks — never locks the user's physical mouse or editor focus."""

    def __init__(self, *, cancel_event: threading.Event, bridge: Optional[AIBridge] = None) -> None:
        self._cancel = cancel_event
        self.vars: dict[str, Any] = {}
        self.input = _ZeroFocusInputStub()
        self.keyboard = _ZeroFocusKeyboardStub()
        self.mouse = _ZeroFocusMouseStub()
        self.ai = _ZeroFocusAIAdapter(bridge or AIBridge())
        self._web_engine: Any = None

    @property
    def web(self) -> Any:
        if self._web_engine is None:
            from app.core.web_engine import WebSession

            cfg = db.get_global_config()
            self._web_engine = WebSession(
                default_mode="cdp",
                default_cdp_url=cfg.default_cdp_url or "http://127.0.0.1:9222",
                stop_checker=self._stop_checker,
            )
            self._web_engine.connect(
                mode="cdp",
                cdp_url=cfg.default_cdp_url or "http://127.0.0.1:9222",
            )
        return self._web_engine

    def _stop_checker(self) -> None:
        if self._cancel.is_set():
            raise StopRequestedError("后台任务已取消或被急停")

    def sleep(self, seconds: float) -> None:
        deadline = time.monotonic() + max(0.0, float(seconds))
        while time.monotonic() < deadline:
            self._stop_checker()
            time.sleep(min(0.08, max(0.01, deadline - time.monotonic())))

    def close(self) -> None:
        if self._web_engine is not None:
            try:
                self._web_engine.close()
            except Exception:
                pass
            self._web_engine = None


@dataclass
class CopilotTaskRecord:
    task_id: str
    clause: str
    lane: str  # "reflex" | "background_agent"
    status: str = "running"  # "running" | "waiting_confirm" | "completed" | "stopped" | "failed"
    window_title: str = ""
    window_hwnd: int = 0
    ghost_point: Optional[tuple[int, int]] = None
    summary: str = ""
    steps_used: int = 0
    started_at: float = field(default_factory=time.time)
    finished_at: Optional[float] = None
    elapsed_ms: float = 0.0
    _cancel: threading.Event = field(default_factory=threading.Event, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "clause": self.clause,
            "lane": self.lane,
            "status": self.status,
            "window_title": self.window_title,
            "window_hwnd": self.window_hwnd,
            "ghost_point": list(self.ghost_point) if self.ghost_point else None,
            "summary": self.summary,
            "steps_used": self.steps_used,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "elapsed_ms": round(self.elapsed_ms, 1),
        }


class StreamingCopilotHub:
    """Central coordinator for mid-sentence reflexes, background zero-focus tasks, and AI Ghost Cursor telemetry."""

    def __init__(self, *, max_workers: int = 3) -> None:
        self._lock = threading.Lock()
        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="RunfoldZeroFocusCopilot",
        )
        self._tasks: dict[str, CopilotTaskRecord] = {}
        self._recent_ids: deque[str] = deque(maxlen=24)
        self._session_facts: deque[str] = deque(maxlen=8)
        self._pinned_window_title: str = ""
        self._ghost_state: dict[str, Any] = {
            "active": False,
            "x": 0,
            "y": 0,
            "label": "",
            "window_title": "",
            "updated_at": 0.0,
        }
        self._listeners: list[Callable[[dict[str, Any]], None]] = []
        safety_gate_broker.subscribe(self._forward_safety_event)

    def subscribe(self, listener: Callable[[dict[str, Any]], None]) -> Callable[[], None]:
        with self._lock:
            self._listeners.append(listener)

        def _unsub() -> None:
            with self._lock:
                if listener in self._listeners:
                    self._listeners.remove(listener)

        return _unsub

    def _emit(self, payload: dict[str, Any]) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for fn in listeners:
            try:
                fn(payload)
            except Exception:
                pass
        try:
            from app.engine.event_bus import broadcaster

            broadcaster.emit("copilot_event", payload)
        except Exception:
            pass

    def _forward_safety_event(self, payload: dict[str, Any]) -> None:
        self._emit(payload)

    def _update_ghost(
        self,
        *,
        active: bool,
        x: int = 0,
        y: int = 0,
        label: str = "",
        window_title: str = "",
    ) -> None:
        with self._lock:
            self._ghost_state = {
                "active": active,
                "x": int(x),
                "y": int(y),
                "label": str(label)[:90],
                "window_title": str(window_title)[:80],
                "updated_at": time.time(),
            }
            snap = dict(self._ghost_state)
        self._emit({"type": "ghost_cursor", "ghost": snap})

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            tasks = [self._tasks[tid].to_dict() for tid in reversed(self._recent_ids) if tid in self._tasks]
            ghost = dict(self._ghost_state)
            pinned = self._pinned_window_title
            facts = list(self._session_facts)
        return {
            "pinned_window": pinned,
            "ghost_cursor": ghost,
            "pending_safety_gates": safety_gate_broker.list_pending(),
            "active_count": sum(1 for t in tasks if t["status"] in ("running", "waiting_confirm")),
            "tasks": tasks[:12],
            "recent_facts": facts,
        }

    def abort_all(self, reason: str = "double_esc") -> int:
        """Immediately halt all running background copilot tasks and clear the AI Ghost Cursor."""
        with self._lock:
            active = [
                t
                for t in self._tasks.values()
                if t.status in ("running", "waiting_confirm")
            ]
            for t in active:
                t._cancel.set()
                t.status = "stopped"
                t.summary = "已被双击 Esc 紧急叫停" if reason == "double_esc" else "已紧急中止"
                t.finished_at = time.time()
                t.elapsed_ms = (t.finished_at - t.started_at) * 1000.0
        aborted_gates = safety_gate_broker.abort_all(reason=reason)
        self._update_ghost(active=False)
        if active or aborted_gates:
            self._emit({
                "type": "copilot_aborted",
                "reason": reason,
                "stopped_tasks": len(active),
                "aborted_gates": aborted_gates,
            })
        return len(active)

    def execute_reflex(self, clause: str, intent: ReflexIntent) -> dict[str, Any]:
        """Execute a <35ms zero-token deterministic reflex action without stealing user cursor."""
        t0 = time.perf_counter()
        provider = get_sensory_motor()

        if intent.kind.startswith("control_"):
            cmd = intent.kind.replace("control_", "", 1)
            if cmd == "stop":
                stopped_bg = self.abort_all(reason="voice_stop")
                ctrl = execute_control_command("stop")
                ctrl["stopped"] = int(ctrl.get("stopped", 0)) + stopped_bg
                return {"type": "reflex_done", "intent": intent.kind, **ctrl}
            ctrl = execute_control_command(cmd)
            return {"type": "reflex_done", "intent": intent.kind, **ctrl}

        if intent.kind in ("gate_approve", "gate_reject"):
            approved = intent.kind == "gate_approve"
            resolved = safety_gate_broker.resolve(approved=approved, source="voice")
            msg = (
                f"已确认放行：{resolved['summary']}"
                if (resolved and approved)
                else "已拦截并取消该敏感操作。"
            )
            return {
                "type": "reflex_done",
                "intent": intent.kind,
                "ok": resolved is not None,
                "reply": msg,
                "ticket": resolved,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            }

        if intent.kind == "pin_background":
            win = resolve_target_window(intent.arg, prefer_background=True)
            if not win:
                return {
                    "type": "reflex_done",
                    "intent": intent.kind,
                    "ok": False,
                    "reply": f"未找到名为「{intent.arg}」的后台窗口。",
                }
            title = str(win.get("title") or intent.arg)
            with self._lock:
                self._pinned_window_title = title
            rect = win.get("rect") or {}
            gx = int(rect.get("left", 0)) + int(rect.get("width", 400)) // 2
            gy = int(rect.get("top", 0)) + 36
            self._update_ghost(active=True, x=gx, y=gy, label=f"已锁定后台窗口：{title}", window_title=title)
            return {
                "type": "reflex_done",
                "intent": intent.kind,
                "ok": True,
                "window": win,
                "reply": f"已在后台锁定「{title}」，不移动你的光标。",
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            }

        if intent.kind == "switch_window":
            win = resolve_target_window(intent.arg, prefer_background=False)
            if not win:
                return {
                    "type": "reflex_done",
                    "intent": intent.kind,
                    "ok": False,
                    "reply": f"未找到窗口「{intent.arg}」。",
                }
            title = str(win.get("title") or intent.arg)
            try:
                activate_window(hwnd=int(win["hwnd"]))
            except Exception:
                find_window(title_pattern=title)
            return {
                "type": "reflex_done",
                "intent": intent.kind,
                "ok": True,
                "window": win,
                "reply": f"已切换到「{title}」。",
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            }

        # Zero-focus background page flip & scroll!
        win = resolve_target_window(self._pinned_window_title, prefer_background=True)
        if not win or not win.get("hwnd"):
            return {
                "type": "reflex_done",
                "intent": intent.kind,
                "ok": False,
                "reply": "未检测到可后台操作的窗口。",
            }

        hwnd = int(win["hwnd"])
        wtitle = str(win.get("title") or "")
        rect = win.get("rect") or {}
        cx = int(rect.get("left", 0)) + int(rect.get("width", 400)) // 2
        cy = int(rect.get("top", 0)) + int(rect.get("height", 300)) // 2

        ok = False
        label = ""
        if intent.kind == "page_down":
            ok = provider.background_key(hwnd, "PageDown") or provider.background_scroll(hwnd, -6, cx, cy)
            label = "后台下一页"
        elif intent.kind == "page_up":
            ok = provider.background_key(hwnd, "PageUp") or provider.background_scroll(hwnd, 6, cx, cy)
            label = "后台上一页"
        elif intent.kind == "scroll_down":
            ok = provider.background_scroll(hwnd, -4, cx, cy)
            label = "后台向下滚动"
        elif intent.kind == "scroll_up":
            ok = provider.background_scroll(hwnd, 4, cx, cy)
            label = "后台向上滚动"
        elif intent.kind == "scroll_top":
            ok = provider.background_key(hwnd, "Home")
            label = "后台回到顶部"
        elif intent.kind == "scroll_bottom":
            ok = provider.background_key(hwnd, "End")
            label = "后台滑到底部"

        elapsed = round((time.perf_counter() - t0) * 1000.0, 1)
        self._update_ghost(active=True, x=cx, y=cy, label=f"{label} · {wtitle[:24]}", window_title=wtitle)
        rec = CopilotTaskRecord(
            task_id=f"rfx_{uuid.uuid4().hex[:8]}",
            clause=clause,
            lane="reflex",
            status="completed" if ok else "failed",
            window_title=wtitle,
            window_hwnd=hwnd,
            ghost_point=(cx, cy),
            summary=f"{label}（{wtitle[:28]}）",
            steps_used=1,
            finished_at=time.time(),
            elapsed_ms=elapsed,
        )
        with self._lock:
            self._tasks[rec.task_id] = rec
            self._recent_ids.append(rec.task_id)
        payload = {
            "type": "reflex_done",
            "intent": intent.kind,
            "ok": ok,
            "task": rec.to_dict(),
            "reply": f"已在后台完成{label}（{elapsed} ms，未抢鼠标）。" if ok else f"{label}未能生效。",
            "elapsed_ms": elapsed,
        }
        self._emit(payload)
        return payload

    def dispatch_clause(
        self,
        clause: str,
        *,
        is_partial: bool = False,
        agent_runner: Optional[Callable[[CopilotTaskRecord, str], dict[str, Any]]] = None,
    ) -> dict[str, Any]:
        """Route a committed mid-sentence or final clause to <35ms Reflex or Zero-Focus Background Copilot."""
        cleaned = str(clause or "").strip()
        if not cleaned:
            return {"type": "ignored"}

        reflex = classify_fast_reflex(cleaned)
        if reflex is not None:
            return self.execute_reflex(cleaned, reflex)

        # Spawn a non-blocking Zero-Focus Background Copilot task!
        target_win = resolve_target_window(self._pinned_window_title, prefer_background=True)
        wtitle = str((target_win or {}).get("title") or self._pinned_window_title or "")
        whwnd = int((target_win or {}).get("hwnd") or 0)
        task = CopilotTaskRecord(
            task_id=f"cp_{uuid.uuid4().hex[:8]}",
            clause=cleaned,
            lane="background_agent",
            status="running",
            window_title=wtitle,
            window_hwnd=whwnd,
            summary="正在后台拆解观察（不抢鼠标）…",
        )
        with self._lock:
            self._tasks[task.task_id] = task
            self._recent_ids.append(task.task_id)
            prior_facts = list(self._session_facts)

        self._emit({
            "type": "copilot_task_started",
            "mid_sentence": is_partial,
            "task": task.to_dict(),
        })

        def _worker() -> None:
            t0 = time.perf_counter()
            ctx: Optional[ZeroFocusTaskContext] = None
            try:
                if agent_runner is not None:
                    res = agent_runner(task, "\n".join(prior_facts))
                else:
                    cfg = db.get_global_config()
                    zero_focus = bool(getattr(cfg, "copilot_zero_focus", True))
                    ctx = ZeroFocusTaskContext(cancel_event=task._cancel)
                    enriched_goal = cleaned
                    if prior_facts:
                        enriched_goal = (
                            "【前序分句已完成上下文】\n"
                            + "\n".join(f"- {f}" for f in prior_facts[-4:])
                            + f"\n\n【当前子任务】{cleaned}\n"
                            "注意：优先在后台通过结构化控件完成检索与草稿填写；遇到发送/删除/付款/密码操作时请直接点击对应控件由系统安全闸门弹窗确认。"
                        )

                    def _on_safety_gate(assessment: ContractAssessment) -> tuple[bool, str]:
                        task.status = "waiting_confirm"
                        task.summary = assessment.summary
                        self._emit({"type": "copilot_task_updated", "task": task.to_dict()})
                        approved, by = safety_gate_broker.request_confirmation(
                            assessment,
                            timeout_sec=120.0,
                            stop_checker=ctx._stop_checker if ctx else None,
                        )
                        if not task._cancel.is_set():
                            task.status = "running"
                            self._emit({"type": "copilot_task_updated", "task": task.to_dict()})
                        return approved, by

                    def _on_ghost(gx: int, gy: int, summary: str) -> None:
                        task.ghost_point = (gx, gy)
                        self._update_ghost(
                            active=True,
                            x=gx,
                            y=gy,
                            label=summary,
                            window_title=task.window_title,
                        )

                    def _on_action(evt: dict[str, Any]) -> None:
                        task.steps_used = int(evt.get("step") or task.steps_used)
                        task.summary = str(evt.get("summary") or f"正在后台执行 {evt.get('tool', '')}")[:100]
                        self._emit({"type": "copilot_task_updated", "task": task.to_dict()})

                    is_web_goal = bool(re.search(r"网页|浏览器|网址|https?://|搜索网页|标签页", cleaned, re.I))
                    res = run_bounded_agent(
                        ctx,
                        goal=enriched_goal,
                        raw_goal=cleaned,
                        scope="web" if is_web_goal else "desktop",
                        max_steps=8,
                        stagnation_limit=3,
                        allow_human_fallback=False,
                        allow_pool_access=True,
                        use_skill_cache=True,
                        vision_mode="structure_first",
                        silent_desktop=zero_focus,
                        prefer_background=zero_focus,
                        window_title=wtitle if not is_web_goal else "",
                        on_action=_on_action,
                        safety_gate=_on_safety_gate,
                        ghost_cursor_cb=_on_ghost,
                    )

                task.finished_at = time.time()
                task.elapsed_ms = ( time.perf_counter() - t0 ) * 1000.0
                task.steps_used = int(res.get("steps_used") or task.steps_used)
                task.summary = str(res.get("summary") or "后台任务已完成")
                task.status = "completed" if res.get("success", True) else "failed"
                if res.get("success", True):
                    with self._lock:
                        self._session_facts.append(f"{cleaned} => {task.summary[:120]}")
            except StopRequestedError as exc:
                task.finished_at = time.time()
                task.elapsed_ms = (time.perf_counter() - t0) * 1000.0
                task.status = "stopped"
                task.summary = str(exc) or "已中止"
            except MissingModelConfig:
                task.finished_at = time.time()
                task.elapsed_ms = (time.perf_counter() - t0) * 1000.0
                task.status = "failed"
                task.summary = "尚未配置 AI 模型，仅可执行翻页/滚动/切窗等本地瞬时指令。"
            except Exception as exc:
                logger.warning("Background copilot task failed: %s", exc)
                task.finished_at = time.time()
                task.elapsed_ms = (time.perf_counter() - t0) * 1000.0
                task.status = "failed"
                task.summary = f"后台执行异常：{str(exc)[:140]}"
            finally:
                if ctx is not None:
                    ctx.close()
                with self._lock:
                    still_running = any(
                        t.status in ("running", "waiting_confirm") for t in self._tasks.values()
                    )
                if not still_running:
                    self._update_ghost(active=False)
                self._emit({"type": "copilot_task_finished", "task": task.to_dict()})

        self._executor.submit(_worker)
        return {
            "type": "copilot_task_spawned",
            "mid_sentence": is_partial,
            "task": task.to_dict(),
            "reply": f"已边听边在后台启动：「{cleaned}」（不抢鼠标）",
        }


copilot_hub = StreamingCopilotHub()
