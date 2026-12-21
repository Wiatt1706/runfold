"""L0-L2 Fast Intent Router & Risk Gate for unified chat/voice routing."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Literal, Optional

from app.core.ai_bridge import AIBridge, _extract_json
from app.core.sensory_motor import ContextSnapshot

RouteLane = Literal["immediate_action", "build_asset", "evolve_asset", "converse_query"]
PerceptionMode = Literal["none", "structure_first", "vision"]
RiskTier = Literal["read_only", "ui_safe", "state_mutating"]


@dataclass(frozen=True)
class RouteDecision:
    lane: RouteLane
    perception_mode: PerceptionMode
    risk_tier: RiskTier
    suggest_persist: bool
    source: str = "heuristic"
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "lane": self.lane,
            "perception_mode": self.perception_mode,
            "risk_tier": self.risk_tier,
            "suggest_persist": self.suggest_persist,
            "source": self.source,
            "reason": self.reason,
        }


_STOP_RE = re.compile(
    r"^(停|停下|停止|停止运行|紧急停止(?:全部|所有)?(?:任务|运行)?|停止(?:全部|所有)(?:任务|运行)|"
    r"别动|别点了|取消执行|中止|终止|stop|stop all|abort|halt|cancel run)(吧|啊|了|一下|执行|运行)?$",
    re.IGNORECASE,
)
_PAUSE_RE = re.compile(
    r"^(暂停|先暂停|等一下|pause|hold on)(吧|啊|一下|运行|执行)?$",
    re.IGNORECASE,
)
_RESUME_RE = re.compile(
    r"^(继续|继续执行|继续运行|恢复|恢复运行|resume|continue)(吧|啊|一下)?$",
    re.IGNORECASE,
)


def match_control_command(text: str) -> Optional[str]:
    """L0 deterministic control classifier (<1 ms) shared across voice and text chat."""
    cleaned = re.sub(r"[\s。，,.!！?？~～]+", " ", str(text or "")).strip()
    if not cleaned or len(cleaned) > 18:
        return None
    if _STOP_RE.match(cleaned):
        return "stop"
    if _PAUSE_RE.match(cleaned):
        return "pause"
    if _RESUME_RE.match(cleaned):
        return "resume"
    return None


def execute_control_command(cmd: str) -> dict[str, Any]:
    """Execute L0 emergency stop / pause / resume deterministically without any LLM call."""
    from app.core.runner import runner

    if cmd == "stop":
        stopped = runner.stop_all()
        msg = f"已立即中止当前执行（{stopped} 项任务）。" if stopped else "当前没有正在运行的任务。"
        return {"type": "control", "action": "stop", "stopped": stopped, "reply": msg}
    if cmd == "pause":
        paused = 0
        for info in runner.active_runs_info():
            if not info.get("paused") and runner.pause_run(info["run_id"]):
                paused += 1
        msg = f"已暂停 {paused} 个运行中的任务。" if paused else "当前没有可暂停的运行任务。"
        return {"type": "control", "action": "pause", "affected": paused, "reply": msg}
    if cmd == "resume":
        resumed = 0
        for info in runner.active_runs_info():
            if info.get("paused") and runner.resume_run(info["run_id"]):
                resumed += 1
        msg = f"已恢复 {resumed} 个已暂停的任务。" if resumed else "当前没有已暂停的任务。"
        return {"type": "control", "action": "resume", "affected": resumed, "reply": msg}
    return {"type": "control", "action": cmd, "reply": ""}


_BUILD_RE = re.compile(
    r"每天|每周|每月|工作日|每隔|定时|cron|建表|多维表|数据池|数据表|新建流程|创建流程|生成流程|"
    r"工作流|子流程|做成流程|批量|遍历|循环|台账|去重表|自动化流程|录制|"
    r"\b(?:workflow|schedule|cron|data\s*pool|table|batch|loop)\b",
    re.IGNORECASE,
)
_IMMEDIATE_RE = re.compile(
    r"帮我打开|帮我点|帮我在|帮我查一下|查一下|搜一下|发给|发送到|保存到|存到桌面|现在就|马上|立刻|立即|"
    r"当前页面|当前窗口|点一下|输入|填一下|关闭当前|切换标签|"
    r"\b(?:open|click|search|send|fill|submit|check\s+now|execute\s+now)\b",
    re.IGNORECASE,
)
_EVOLVE_RE = re.compile(
    r"追加|加一步|加到后面|改成|改为|修改|替换|拆出|优化|加上|补充|导入|加几行|更新表|改一下|"
    r"\b(?:append|modify|update|refactor|extract\s+subworkflow|add\s+rows)\b",
    re.IGNORECASE,
)
_QUERY_RE = re.compile(
    r"为什么|原因|报错|失败|慢|耗时|指标|预演|试跑|有哪些|有多少|还剩|状态|怎么用|是什么|"
    r"\b(?:why|error|failed|slow|metrics|preview|dry\s*run|status|how\s+many|list)\b",
    re.IGNORECASE,
)
_MUTATING_RE = re.compile(
    r"发送|发私信|私信|提交|下单|付款|转账|删除|清空|覆盖|发布|启用定时|写入|修改表|"
    r"\b(?:send|submit|pay|delete|remove|publish|overwrite|write)\b",
    re.IGNORECASE,
)
_VISION_HINT_RE = re.compile(
    r"截图|看屏幕|画面|图标|按钮位置|Photoshop|Illustrator|画布|微信|桌面|"
    r"\b(?:screenshot|screen|canvas|photoshop|desktop)\b",
    re.IGNORECASE,
)

_FAST_ROUTER_PROMPT = (
    "你是 Runfold 的快脑意图路由器。只返回严格 JSON："
    '{"lane":"immediate_action|build_asset|evolve_asset|converse_query",'
    '"perception_mode":"none|structure_first|vision",'
    '"risk_tier":"read_only|ui_safe|state_mutating",'
    '"suggest_persist":true|false,"reason":"简短原因"}。\n'
    "规则：\n"
    "1. 一次性桌面/网页动手操作 -> immediate_action；若需看界面默认 structure_first，涉及画布/复杂视觉再用 vision。\n"
    "2. 涉及每天/批量/循环/数据池台账/长期复用 -> build_asset。\n"
    "3. 修改或增量补充已有流程/表 -> evolve_asset。\n"
    "4. 查询/诊断/预演/闲聊 -> converse_query。\n"
    "5. 发消息/提交/删除/写入外部系统 -> state_mutating。"
)


def classify_route_heuristic(prompt: str, *, has_bound_workflow: bool = False) -> RouteDecision:
    text = str(prompt or "").strip()
    is_mutating = bool(_MUTATING_RE.search(text))
    risk: RiskTier = "state_mutating" if is_mutating else "ui_safe"

    if has_bound_workflow:
        if _QUERY_RE.search(text) and not _EVOLVE_RE.search(text) and not _BUILD_RE.search(text):
            return RouteDecision("converse_query", "none", "read_only", False, reason="绑定上下文查询/诊断")
        if _IMMEDIATE_RE.search(text) and not _EVOLVE_RE.search(text) and not _BUILD_RE.search(text):
            pmode: PerceptionMode = "vision" if _VISION_HINT_RE.search(text) else "structure_first"
            return RouteDecision("immediate_action", pmode, risk, False, reason="请求立即执行临时操作")
        return RouteDecision("evolve_asset", "none", risk, True, reason="基于当前绑定流程增量编排")

    if _BUILD_RE.search(text):
        return RouteDecision("build_asset", "none", risk, True, reason="识别到流程/数据池/定时沉淀需求")

    if _IMMEDIATE_RE.search(text) and not _QUERY_RE.search(text):
        pmode = "vision" if _VISION_HINT_RE.search(text) else "structure_first"
        return RouteDecision("immediate_action", pmode, risk, False, reason="一次性桌面或网页即时执行")

    if _EVOLVE_RE.search(text):
        return RouteDecision("evolve_asset", "none", risk, True, reason="增量调整已有流程或数据表")

    if _QUERY_RE.search(text):
        return RouteDecision("converse_query", "none", "read_only", False, reason="查询、诊断或静态预演")

    return RouteDecision("build_asset", "none", risk, True, reason="默认由统一助手综合规划")


def route_intent(
    prompt: str,
    context: Optional[ContextSnapshot] = None,
    *,
    has_bound_workflow: bool = False,
    bridge: Optional[AIBridge] = None,
    allow_llm: Optional[bool] = None,
) -> RouteDecision:
    """Route user input via deterministic L0/L1 heuristic and optional dedicated fast model."""
    heuristic = classify_route_heuristic(prompt, has_bound_workflow=has_bound_workflow)

    # Zero extra network latency by default unless a dedicated fast model is configured or explicitly enabled.
    use_llm = allow_llm if allow_llm is not None else bool(
        bridge is not None and bridge.fast_model and bridge.fast_model != bridge.model
    )
    if not use_llm or bridge is None:
        return heuristic

    try:
        # Use a dedicated non-streaming sub-bridge so internal router JSON never leaks to ChatStream deltas.
        fast_bridge = AIBridge(
            base_url=bridge.base_url,
            api_key=bridge.api_key,
            model=bridge.fast_model,
            vision_model=bridge.vision_model,
            fast_model=bridge.fast_model,
            stream=None,
        )
        ctx_text = context.to_prompt_text() if context else ""
        user_text = (f"{ctx_text}\n\n" if ctx_text else "") + f"【用户输入】{prompt.strip()[:600]}"
        resp = fast_bridge._post_chat(
            {
                "model": fast_bridge.fast_model,
                "messages": [
                    {"role": "system", "content": _FAST_ROUTER_PROMPT},
                    {"role": "user", "content": user_text},
                ],
                "temperature": 0.0,
                "max_tokens": 160,
            },
            timeout_sec=12.0,
        ) if not fast_bridge._is_anthropic() else None
        if resp is None:
            raw = fast_bridge.ask(user_text, system=_FAST_ROUTER_PROMPT, model=fast_bridge.fast_model, expect_json=True, timeout_sec=12.0)
            parsed = raw if isinstance(raw, dict) else _extract_json(str(raw))
        else:
            raw_content = ((resp.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            parsed = _extract_json(str(raw_content))
        bridge.merge_usage(fast_bridge)

        if isinstance(parsed, dict):
            lane = parsed.get("lane")
            pmode = parsed.get("perception_mode")
            risk = parsed.get("risk_tier")
            if lane in ("immediate_action", "build_asset", "evolve_asset", "converse_query"):
                return RouteDecision(
                    lane=lane,
                    perception_mode=pmode if pmode in ("none", "structure_first", "vision") else heuristic.perception_mode,
                    risk_tier=risk if risk in ("read_only", "ui_safe", "state_mutating") else heuristic.risk_tier,
                    suggest_persist=bool(parsed.get("suggest_persist", heuristic.suggest_persist)),
                    source="fast_llm",
                    reason=str(parsed.get("reason") or heuristic.reason)[:120],
                )
    except Exception:
        pass
    return heuristic
