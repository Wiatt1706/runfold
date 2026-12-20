"""Rattle-inspired formal Action Contract engine (`requires` / `EffectTier` / `ensures`) and Safety Gate broker.

Every desktop, native-app, and web action passes through deterministic precondition verification,
effect-tier classification (ReadOnly -> ReversibleUI -> SensitiveGate), and postcondition state-delta checking.
"""
from __future__ import annotations

import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Literal, Optional

EffectTier = Literal["read_only", "reversible_ui", "sensitive_gate"]
SensitiveCategory = Literal["none", "send", "delete", "payment", "credential", "system_danger"]

_SEARCH_FIELD_RE = re.compile(
    r"搜索|查找|筛选|检索|查询|联系人|地址栏|网址|search|find|filter|query|lookup|omnibox",
    re.IGNORECASE,
)

_CREDENTIAL_RE = re.compile(
    r"密码|口令|支付密码|动态码|验证码|私钥|密钥|助记词|银行卡号|安全码|"
    r"\b(?:password|passcode|passwd|pin\s*code|api[_\-\s]?key|secret[_\-\s]?key|private[_\-\s]?key|cvv|cvc|otp)\b",
    re.IGNORECASE,
)

_PAYMENT_RE = re.compile(
    r"立即支付|确认支付|去支付|付款|立即付款|确认付款|去付款|去结算|立即购买|确认购买|提交订单|确认下单|确认转账|立即转账|充值|"
    r"\b(?:pay\s*now|confirm\s*payment|place\s*order|checkout|buy\s*now|complete\s*purchase|wire\s*transfer|send\s*money)\b",
    re.IGNORECASE,
)

_DELETE_RE = re.compile(
    r"删除|彻底删除|永久删除|全部删除|清空回收站|清空聊天|清空数据|卸载|格式化|注销账号|移除成员|移入废纸篓|"
    r"\b(?:delete|remove\s+permanently|empty\s+trash|uninstall|wipe|format\s+disk|destroy|purge)\b",
    re.IGNORECASE,
)

_SEND_BUTTON_RE = re.compile(
    r"^(?:立即)?(?:发送|发送邮件|确认发送|提交|确认提交|发布|立即发布|群发|确认群发|转发|回复并发送)$|"
    r"\b(?:send|send\s+email|send\s+message|submit|publish|post\s+now|reply\s+all)\b",
    re.IGNORECASE,
)

_COMPOSER_FIELD_RE = re.compile(
    r"正文|邮件内容|私信|消息|聊天|回复|评论|留言|撰写|"
    r"\b(?:message|chat|reply|comment|compose|email\s*body)\b",
    re.IGNORECASE,
)

_SEND_HOTKEY_RE = re.compile(
    r"^(?:ctrl\+enter|cmd\+enter|alt\+s|ctrl\+shift\+enter)$",
    re.IGNORECASE,
)

_DELETE_HOTKEY_RE = re.compile(
    r"^(?:shift\+del|shift\+delete|ctrl\+d)$",
    re.IGNORECASE,
)

_READ_ONLY_ACTIONS = frozenset({
    "request_screenshot",
    "wait_ms",
    "pool_find",
    "set_var",
    "web_list_tabs",
    "web_scroll",
    "desktop_scroll",
    "observe_web",
    "observe_desktop",
    "finish",
})


@dataclass(frozen=True)
class PreconditionVerdict:
    """`requires` clause verdict verified immediately prior to side-effect dispatch."""

    satisfied: bool
    reason: str = ""
    target_point: Optional[tuple[int, int]] = None
    target_label: str = ""
    window_hwnd: int = 0
    window_title: str = ""


@dataclass(frozen=True)
class ContractAssessment:
    """Combined pre-dispatch contract evaluation for an atomic agent/copilot action."""

    action: str
    tier: EffectTier
    category: SensitiveCategory
    requires: PreconditionVerdict
    summary: str

    @property
    def requires_confirmation(self) -> bool:
        return self.tier == "sensitive_gate"

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "tier": self.tier,
            "category": self.category,
            "requires_confirmation": self.requires_confirmation,
            "summary": self.summary,
            "target_label": self.requires.target_label,
            "target_point": list(self.requires.target_point) if self.requires.target_point else None,
            "window_hwnd": self.requires.window_hwnd,
            "window_title": self.requires.window_title,
            "precondition_ok": self.requires.satisfied,
            "precondition_reason": self.requires.reason,
        }


@dataclass(frozen=True)
class PostconditionVerdict:
    """`ensures` clause verdict comparing pre-action and post-action UI signatures."""

    verified: bool
    changed: bool
    delta_summary: str
    pre_signature: str = ""
    post_signature: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "verified": self.verified,
            "changed": self.changed,
            "delta_summary": self.delta_summary,
            "pre_signature": self.pre_signature,
            "post_signature": self.post_signature,
        }


def _element_label(el: Optional[dict[str, Any]]) -> str:
    if not el:
        return ""
    parts = [
        str(el.get("name") or ""),
        str(el.get("text") or ""),
        str(el.get("placeholder") or ""),
        str(el.get("aria_label") or ""),
        str(el.get("automation_id") or ""),
    ]
    seen: list[str] = []
    for p in parts:
        cleaned = p.strip()
        if cleaned and cleaned not in seen:
            seen.append(cleaned)
    return " / ".join(seen)[:90]


def _element_point(el: Optional[dict[str, Any]], frame: dict[str, Any]) -> Optional[tuple[int, int]]:
    if el:
        cx, cy = el.get("cx"), el.get("cy")
        if isinstance(cx, (int, float)) and isinstance(cy, (int, float)):
            return (int(cx), int(cy))
    win = frame.get("window") or {}
    rect = win.get("rect") or {}
    if rect.get("width") and rect.get("height"):
        return (
            int(rect.get("left", 0)) + int(rect["width"]) // 2,
            int(rect.get("top", 0)) + int(rect["height"]) // 2,
        )
    return None


def _is_credential_element(el: Optional[dict[str, Any]], label: str) -> bool:
    if not el:
        return False
    if bool(el.get("is_password")):
        return True
    el_type = str(el.get("type") or "").strip().lower()
    if el_type == "password":
        return True
    auto = str(el.get("autocomplete") or "").strip().lower()
    if auto in ("current-password", "new-password", "one-time-code", "cc-number", "cc-csc"):
        return True
    return bool(_CREDENTIAL_RE.search(label))


def evaluate_action_contract(
    action: str,
    args: dict[str, Any],
    frame: dict[str, Any],
) -> ContractAssessment:
    """Deterministically evaluate `requires` preconditions and `EffectTier` before dispatch."""
    win = frame.get("window") or {}
    win_hwnd = int(win.get("hwnd") or 0)
    win_title = str(win.get("title") or frame.get("title") or "")[:100]
    elements: list[dict[str, Any]] = list(frame.get("elements") or [])

    target_el: Optional[dict[str, Any]] = None
    if "element_id" in args:
        try:
            eid = int(args["element_id"])
            target_el = next((e for e in elements if int(e.get("id", -1)) == eid), None)
        except (TypeError, ValueError):
            target_el = None

    # 1. `requires` precondition check
    if action in ("web_click", "web_input", "desktop_uia_click", "desktop_uia_type"):
        if target_el is None:
            return ContractAssessment(
                action=action,
                tier="reversible_ui",
                category="none",
                requires=PreconditionVerdict(
                    satisfied=False,
                    reason=f"目标控件 #{args.get('element_id')} 在当前观测帧中不存在",
                    window_hwnd=win_hwnd,
                    window_title=win_title,
                ),
                summary="前置契约未通过：目标控件不存在",
            )
        if target_el.get("disabled"):
            return ContractAssessment(
                action=action,
                tier="reversible_ui",
                category="none",
                requires=PreconditionVerdict(
                    satisfied=False,
                    reason=f"目标控件 #{args.get('element_id')} 当前处于禁用状态",
                    target_label=_element_label(target_el),
                    window_hwnd=win_hwnd,
                    window_title=win_title,
                ),
                summary="前置契约未通过：目标控件不可交互",
            )

    target_pt = _element_point(target_el, frame)
    if action == "desktop_click" and "x" in args and "y" in args:
        scale = float(frame.get("scale") or 1.0) or 1.0
        ox = int(frame.get("offset_x") or 0)
        oy = int(frame.get("offset_y") or 0)
        target_pt = (int(round(float(args["x"]) / scale)) + ox, int(round(float(args["y"]) / scale)) + oy)

    label = _element_label(target_el)
    pre_ok = PreconditionVerdict(
        satisfied=True,
        target_point=target_pt,
        target_label=label,
        window_hwnd=win_hwnd,
        window_title=win_title,
    )

    # 2. Read-only actions
    if action in _READ_ONLY_ACTIONS:
        return ContractAssessment(
            action=action,
            tier="read_only",
            category="none",
            requires=pre_ok,
            summary=f"只读/浏览操作：{action}",
        )

    # 3. Credential / password field protection (highest priority)
    if _is_credential_element(target_el, label):
        return ContractAssessment(
            action=action,
            tier="sensitive_gate",
            category="credential",
            requires=pre_ok,
            summary=f"敏感操作拦截：即将触碰密码或凭据字段「{label or '密码框'}」",
        )
    if action in ("web_press_key", "desktop_type"):
        focused = next((e for e in elements if e.get("focused")), None)
        focused_label = _element_label(focused)
        if _is_credential_element(focused, focused_label):
            return ContractAssessment(
                action=action,
                tier="sensitive_gate",
                category="credential",
                requires=pre_ok,
                summary=f"敏感操作拦截：当前焦点位于密码或凭据框「{focused_label or '密码框'}」",
            )

    # 4. Inspect button/click/key semantics for Payment / Delete / Send
    reason_hint = str(args.get("reason") or "")
    probe_text = f"{label} {reason_hint}".strip()

    if action in ("web_click", "desktop_uia_click", "desktop_click"):
        if _PAYMENT_RE.search(probe_text):
            return ContractAssessment(
                action=action,
                tier="sensitive_gate",
                category="payment",
                requires=pre_ok,
                summary=f"敏感操作确认：即将点击支付/下单控件「{label or reason_hint or '付款'}」",
            )
        if _DELETE_RE.search(probe_text):
            return ContractAssessment(
                action=action,
                tier="sensitive_gate",
                category="delete",
                requires=pre_ok,
                summary=f"敏感操作确认：即将执行删除/清空操作「{label or reason_hint or '删除'}」",
            )
        if _SEND_BUTTON_RE.search(label) or _SEND_BUTTON_RE.search(reason_hint):
            return ContractAssessment(
                action=action,
                tier="sensitive_gate",
                category="send",
                requires=pre_ok,
                summary=f"敏感操作确认：即将发送/提交内容「{label or reason_hint or '发送'}」",
            )

    if action in ("web_input", "desktop_uia_type", "desktop_type"):
        typed = str(args.get("text") or "")
        press_enter = bool(args.get("press_enter", False))
        if press_enter and not _SEARCH_FIELD_RE.search(label):
            if _COMPOSER_FIELD_RE.search(label) or not label:
                preview = typed.strip()[:28]
                return ContractAssessment(
                    action=action,
                    tier="sensitive_gate",
                    category="send",
                    requires=pre_ok,
                    summary=f"敏感操作确认：输入后将按回车直接发送「{preview}」",
                )

    if action == "desktop_hotkey":
        combo = str(args.get("keys") or "").strip().lower().replace(" ", "")
        if _SEND_HOTKEY_RE.match(combo):
            return ContractAssessment(
                action=action,
                tier="sensitive_gate",
                category="send",
                requires=pre_ok,
                summary=f"敏感操作确认：快捷键 `{combo}` 将直接触发发送",
            )
        if _DELETE_HOTKEY_RE.match(combo):
            return ContractAssessment(
                action=action,
                tier="sensitive_gate",
                category="delete",
                requires=pre_ok,
                summary=f"敏感操作确认：快捷键 `{combo}` 将触发删除操作",
            )

    if action == "web_press_key":
        key_name = str(args.get("key") or "").strip().lower()
        focused = next((e for e in elements if e.get("focused")), None)
        focused_label = _element_label(focused)
        if key_name in ("enter", "return") and focused_label and _COMPOSER_FIELD_RE.search(focused_label):
            return ContractAssessment(
                action=action,
                tier="sensitive_gate",
                category="send",
                requires=pre_ok,
                summary=f"敏感操作确认：在「{focused_label}」按回车可能直接发送消息",
            )
        if key_name in ("delete",) and focused_label and not focused.get("editable", True):
            return ContractAssessment(
                action=action,
                tier="sensitive_gate",
                category="delete",
                requires=pre_ok,
                summary=f"敏感操作确认：按键 Delete 将删除「{focused_label}」",
            )

    return ContractAssessment(
        action=action,
        tier="reversible_ui",
        category="none",
        requires=pre_ok,
        summary=f"安全界面操作：{action}" + (f" ({label})" if label else ""),
    )


def verify_postconditions(
    action: str,
    pre_frame: dict[str, Any],
    post_frame: Optional[dict[str, Any]],
    dispatch_result: dict[str, Any],
) -> PostconditionVerdict:
    """`ensures` verifier checking that a dispatched action produced an observable, valid state transition."""
    pre_sig = str(pre_frame.get("signature") or "")
    if not dispatch_result.get("ok", False):
        return PostconditionVerdict(
            verified=False,
            changed=False,
            delta_summary=str(dispatch_result.get("error") or "动作未成功执行"),
            pre_signature=pre_sig,
            post_signature=pre_sig,
        )
    if action in _READ_ONLY_ACTIONS or post_frame is None:
        return PostconditionVerdict(
            verified=True,
            changed=False,
            delta_summary="只读或无界面变更契约通过",
            pre_signature=pre_sig,
            post_signature=pre_sig,
        )

    post_sig = str(post_frame.get("signature") or "")
    pre_url = str(pre_frame.get("url") or "")
    post_url = str(post_frame.get("url") or "")
    pre_count = len(pre_frame.get("elements") or [])
    post_count = len(post_frame.get("elements") or [])
    changed = bool(post_sig and pre_sig != post_sig) or (pre_url != post_url) or (pre_count != post_count)

    if pre_url and post_url and pre_url != post_url:
        summary = f"页面已跳转至 {post_url[:64]}"
    elif pre_count != post_count:
        summary = f"界面控件树已更新（{pre_count} -> {post_count} 项）"
    elif changed:
        summary = "界面状态签名已确认更新"
    else:
        summary = "动作已派发，但界面签名尚未变化"

    return PostconditionVerdict(
        verified=changed or action in ("web_input", "desktop_uia_type", "desktop_type"),
        changed=changed,
        delta_summary=summary,
        pre_signature=pre_sig,
        post_signature=post_sig,
    )


@dataclass
class SafetyTicket:
    """In-flight sensitive action awaiting explicit user approval (UI click or voice '确认/取消')."""

    ticket_id: str
    category: SensitiveCategory
    summary: str
    action: str
    target_label: str
    target_point: Optional[tuple[int, int]]
    window_title: str
    created_at: float = field(default_factory=time.time)
    _event: threading.Event = field(default_factory=threading.Event, repr=False)
    approved: Optional[bool] = None
    resolved_by: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ticket_id": self.ticket_id,
            "category": self.category,
            "summary": self.summary,
            "action": self.action,
            "target_label": self.target_label,
            "target_point": list(self.target_point) if self.target_point else None,
            "window_title": self.window_title,
            "created_at": self.created_at,
            "approved": self.approved,
            "resolved_by": self.resolved_by,
        }


class SafetyGateBroker:
    """Thread-safe non-focus-stealing confirmation gate for sensitive actions."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending: dict[str, SafetyTicket] = {}
        self._listeners: list[Callable[[dict[str, Any]], None]] = []

    def subscribe(self, listener: Callable[[dict[str, Any]], None]) -> Callable[[], None]:
        with self._lock:
            self._listeners.append(listener)

        def _unsubscribe() -> None:
            with self._lock:
                if listener in self._listeners:
                    self._listeners.remove(listener)

        return _unsubscribe

    def _emit(self, payload: dict[str, Any]) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for fn in listeners:
            try:
                fn(payload)
            except Exception:
                pass

    def list_pending(self) -> list[dict[str, Any]]:
        with self._lock:
            return [t.to_dict() for t in self._pending.values()]

    def latest_pending(self) -> Optional[SafetyTicket]:
        with self._lock:
            if not self._pending:
                return None
            return max(self._pending.values(), key=lambda t: t.created_at)

    def request_confirmation(
        self,
        assessment: ContractAssessment,
        *,
        timeout_sec: float = 120.0,
        stop_checker: Optional[Callable[[], None]] = None,
    ) -> tuple[bool, str]:
        """Pause the background worker until the user approves/rejects or emergency-stops."""
        ticket = SafetyTicket(
            ticket_id=f"sg_{uuid.uuid4().hex[:10]}",
            category=assessment.category,
            summary=assessment.summary,
            action=assessment.action,
            target_label=assessment.requires.target_label,
            target_point=assessment.requires.target_point,
            window_title=assessment.requires.window_title,
        )
        with self._lock:
            self._pending[ticket.ticket_id] = ticket
        self._emit({"type": "safety_gate_pending", "ticket": ticket.to_dict()})

        deadline = time.monotonic() + max(1.0, float(timeout_sec))
        try:
            while time.monotonic() < deadline:
                if stop_checker is not None:
                    stop_checker()
                if ticket._event.wait(timeout=0.12):
                    return bool(ticket.approved), ticket.resolved_by or "user"
            ticket.approved = False
            ticket.resolved_by = "timeout"
            return False, "timeout"
        finally:
            with self._lock:
                self._pending.pop(ticket.ticket_id, None)
            self._emit({"type": "safety_gate_resolved", "ticket": ticket.to_dict()})

    def resolve(
        self,
        *,
        approved: bool,
        ticket_id: str = "",
        source: str = "ui",
    ) -> Optional[dict[str, Any]]:
        """Approve or reject a specific (or latest pending) safety ticket."""
        with self._lock:
            target: Optional[SafetyTicket] = None
            if ticket_id:
                target = self._pending.get(ticket_id)
            elif self._pending:
                target = max(self._pending.values(), key=lambda t: t.created_at)
            if target is None:
                return None
            target.approved = bool(approved)
            target.resolved_by = source
            target._event.set()
            return target.to_dict()

    def abort_all(self, reason: str = "emergency_stop") -> int:
        """Immediately reject all waiting safety tickets (e.g. on double-Esc)."""
        with self._lock:
            tickets = list(self._pending.values())
            for t in tickets:
                t.approved = False
                t.resolved_by = reason
                t._event.set()
            return len(tickets)


safety_gate_broker = SafetyGateBroker()
