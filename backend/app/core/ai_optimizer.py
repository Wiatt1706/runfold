"""Closed-loop quantitative workflow diagnostics and AI optimization."""
from __future__ import annotations

from typing import Any, Callable, Optional

from app.core.ai_abstractor import abstract_workflow_with_ai
from app.core.ai_bridge import MissingModelConfig, empty_usage_summary
from app.database import db
from app.models import WorkflowStep


def _flatten_steps(steps: list[WorkflowStep]) -> list[WorkflowStep]:
    flat: list[WorkflowStep] = []
    for s in steps or []:
        flat.append(s)
        if s.children:
            flat.extend(_flatten_steps(s.children))
        if s.else_children:
            flat.extend(_flatten_steps(s.else_children))
    return flat


def build_quantitative_diagnosis(workflow_id: str, steps: list[WorkflowStep], *,
                                 version_id: str | None = None) -> dict[str, Any]:
    """Diagnose the current workflow from its own step samples and static structure."""
    metrics_summary = db.get_workflow_metrics_summary(workflow_id, limit_rows=500, version_id=version_id)
    by_step_id = {s["step_id"]: s for s in (metrics_summary.get("steps") or [])}

    bottlenecks: list[dict[str, Any]] = []
    penalty = 0

    for st in _flatten_steps(steps):
        m = by_step_id.get(st.id)
        if m:
            sr = float(m["success_rate"])
            p95 = int(m.get("p95_ms") or 0)
            retries = int(m.get("retries") or 0)
            tokens = int(m.get("ai_tokens") or 0)
            cache_hits = int(m.get("cache_hits") or 0)

            if sr < 80.0:
                penalty += 18
                bottlenecks.append({
                    "step_id": st.id,
                    "step_name": st.name,
                    "step_type": st.type,
                    "severity": "high",
                    "reason": f"历史成功率仅 {sr:.1f}%（近 {m['executions']} 次执行），容易导致流程中断",
                    "suggestion": "建议升级为多备用选择器、UIA/视觉语义定位，或增加失败兜底分支/人工接管。",
                })
            elif retries >= 2:
                penalty += 8
                bottlenecks.append({
                    "step_id": st.id,
                    "step_name": st.name,
                    "step_type": st.type,
                    "severity": "medium",
                    "reason": f"累计触发 {retries} 次重试，稳定性欠佳",
                    "suggestion": "建议在前置添加 smart_wait / web_wait 等待页面加载收敛。",
                })

            if p95 >= 5000 and st.type not in ("wait", "human_approval"):
                penalty += 8
                bottlenecks.append({
                    "step_id": st.id,
                    "step_name": st.name,
                    "step_type": st.type,
                    "severity": "medium",
                    "reason": f"P95 单步耗时达 {p95}ms，属于显著性能瓶颈",
                    "suggestion": "建议压缩超时/轮询上限，或将重复探索动作固化为确定性选择器。",
                })

            if tokens >= 600 and cache_hits == 0 and st.type == "ai_agent":
                penalty += 6
                bottlenecks.append({
                    "step_id": st.id,
                    "step_name": st.name,
                    "step_type": st.type,
                    "severity": "info",
                    "reason": f"累计消耗 {tokens} AI Token 且尚未命中 SkillCache 零成本缓存",
                    "suggestion": "建议明确 `{{row.字段}}` 参数化目标描述，或拆分为具体点击+输入步骤以便自动缓存。",
                })

        if st.type == "wait" and not st.params.get("smart_wait") and int(st.params.get("ms") or 0) > 1800:
            penalty += 4
            bottlenecks.append({
                "step_id": st.id,
                "step_name": st.name,
                "step_type": st.type,
                "severity": "info",
                "reason": f"存在 {int(st.params.get('ms') or 0)}ms 固定死等，拖慢整体吞吐",
                "suggestion": "可替换为元素等待（web_wait / window_wait）或开启智能等待。",
            })
        elif (
            st.type == "mouse_click"
            and not st.params.get("tab_name")
            and not st.params.get("relative_to_window")
            and not st.params.get("ready_patch")
        ):
            penalty += 5
            bottlenecks.append({
                "step_id": st.id,
                "step_name": st.name,
                "step_type": st.type,
                "severity": "medium",
                "reason": "使用绝对屏幕坐标点击，窗口移动或分辨率变化易点偏",
                "suggestion": "建议转为相对窗口定位、UIA 控件点击或视觉文字定位。",
            })

    overall_sr = float(metrics_summary["overall_success_rate"])
    sample_count = int(metrics_summary.get("sample_count") or 0)
    if sample_count > 0 and overall_sr < 95.0:
        penalty += int(round((95.0 - overall_sr) * 0.6))

    health_score = max(10, min(100, 100 - penalty))
    evidence = (
        f"最近 {sample_count} 次步骤执行的成功率为 {overall_sr:.1f}%"
        if sample_count else "暂无运行样本，仅评估步骤结构"
    )
    findings = f"发现 {len(bottlenecks)} 项可优化点" if bottlenecks else "暂未发现明显瓶颈"
    summary = f"当前健康度 {health_score}/100。{evidence}，{findings}。"
    if version_id is not None:
        summary += ("仅统计与当前内容匹配的发布版本。" if version_id else "仅统计草稿运行，可能包含较早的草稿。")

    return {
        "workflow_id": workflow_id,
        "health_score": health_score,
        "summary": summary,
        "bottlenecks": bottlenecks[:12],
        # Keep the legacy numeric field. Shared cache entries have no workflow attribution.
        "stale_skills": 0,
        "stale_skills_available": False,
        "metrics": metrics_summary,
    }


def optimize_workflow_with_metrics(
    *,
    workflow_id: str,
    workflow_name: str,
    steps: list[WorkflowStep],
    hint: str = "",
    allow_ai_rewrite: bool = True,
    tool_loop_fn: Optional[Callable[..., dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Combine quantitative runtime bottlenecks with optional AI self-healing step rewrite."""
    report = build_quantitative_diagnosis(workflow_id, steps)
    if not allow_ai_rewrite:
        return {
            **report,
            "reply": report["summary"],
            "workflow": None,
            "artifacts": None,
            "usage": empty_usage_summary(),
        }

    diag_lines = [
        f"- [{b['severity']}] {b['step_name']} ({b['step_type']}): {b['reason']} -> {b['suggestion']}"
        for b in report["bottlenecks"]
    ]
    combined_hint = "\n".join([
        "请结合以下真实运行量化瓶颈对流程进行针对性重构优化：",
        *(diag_lines or ["- 当前无显式告警，请重点消除冗长固定等待、提取变量入多维表并确保失败兜底。"]),
        f"额外用户需求：{hint.strip()}" if hint.strip() else "",
    ]).strip()

    try:
        res = abstract_workflow_with_ai(
            steps,
            workflow_name=workflow_name,
            hint=combined_hint,
            allow_mutations=True,
            tool_loop_fn=tool_loop_fn,
        )
        return {
            **report,
            "reply": res["reply"],
            "workflow": res["workflow"],
            "artifacts": res["artifacts"],
            "usage": res.get("usage") or empty_usage_summary(),
        }
    except MissingModelConfig:
        return {
            **report,
            "reply": report["summary"] + "（尚未配置 AI 大模型 Key，仅展示确定性量化体检报告）",
            "workflow": None,
            "artifacts": None,
            "usage": empty_usage_summary(),
        }
