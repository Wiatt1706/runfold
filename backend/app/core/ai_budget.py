"""Global monthly AI budget enforcement, cost estimation and webhook alerts."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.core.notifications import send_webhook_notification


def _safe_number(value: Any, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return max(0.0, float(value))
    if isinstance(value, str):
        try:
            return max(0.0, float(value.strip()))
        except ValueError:
            return default
    return default


def budget_settings(cfg: Any) -> dict[str, Any]:
    alert = int(_safe_number(getattr(cfg, "ai_budget_alert_percent", 80), 80))
    if alert <= 0 or alert > 100:
        alert = 80 if alert <= 0 else 100
    return {
        "token_budget": int(_safe_number(getattr(cfg, "ai_monthly_token_budget", 0))),
        "cost_budget": _safe_number(getattr(cfg, "ai_monthly_cost_budget", 0)),
        "input_price_per_m": _safe_number(getattr(cfg, "ai_input_price_per_m", 0)),
        "output_price_per_m": _safe_number(getattr(cfg, "ai_output_price_per_m", 0)),
        "alert_percent": alert,
    }


def estimate_cost(usage: dict[str, Any], cfg: Any) -> float:
    settings = budget_settings(cfg)
    prompt = _safe_number(usage.get("prompt_tokens", 0))
    completion = _safe_number(usage.get("completion_tokens", 0))
    cost = prompt / 1_000_000 * settings["input_price_per_m"] + completion / 1_000_000 * settings["output_price_per_m"]
    return round(cost, 6)


def monthly_usage_status(database: Any, cfg: Any = None) -> dict[str, Any]:
    try:
        settings_cfg = cfg or database.get_global_config()
    except Exception:
        settings_cfg = cfg
    month = datetime.now().strftime("%Y-%m")
    raw: dict[str, Any] = {}
    try:
        data = database.get_ai_usage_month(month)
        if isinstance(data, dict):
            raw = data
    except Exception:
        pass
    usage = {
        "month": str(raw.get("month") or month),
        "calls": int(_safe_number(raw.get("calls", 0))),
        "prompt_tokens": int(_safe_number(raw.get("prompt_tokens", 0))),
        "completion_tokens": int(_safe_number(raw.get("completion_tokens", 0))),
        "total_tokens": int(_safe_number(raw.get("total_tokens", 0))),
        "by_model": raw.get("by_model") if isinstance(raw.get("by_model"), dict) else {},
    }
    settings = budget_settings(settings_cfg)
    cost = estimate_cost(usage, settings_cfg)
    token_percent = round(usage["total_tokens"] / settings["token_budget"] * 100, 1) if settings["token_budget"] > 0 else 0.0
    cost_percent = round(cost / settings["cost_budget"] * 100, 1) if settings["cost_budget"] > 0 else 0.0
    usage.update({
        "estimated_cost_usd": cost,
        "token_budget": settings["token_budget"],
        "cost_budget_usd": settings["cost_budget"],
        "input_price_per_m": settings["input_price_per_m"],
        "output_price_per_m": settings["output_price_per_m"],
        "alert_percent": settings["alert_percent"],
        "token_percent": token_percent,
        "cost_percent": cost_percent,
    })
    return usage


def maybe_alert(database: Any, cfg: Any, status: dict[str, Any]) -> None:
    try:
        settings = budget_settings(cfg)
        percent = max(
            _safe_number(status.get("token_percent", 0)),
            _safe_number(status.get("cost_percent", 0)),
        )
        if percent <= 0:
            return
        level = "exceeded" if percent >= 100 else ("warning" if percent >= settings["alert_percent"] else "")
        if not level:
            return
        if not database.claim_ai_budget_alert(status["month"], level):
            return
        title = "Runfold AI 月度预算超限" if level == "exceeded" else "Runfold AI 月度预算提醒"
        body = (
            f"月份 {status['month']} 已使用 {status['total_tokens']} tokens，"
            f"估算费用 ${status['estimated_cost_usd']:.2f}"
        )
        if status.get("token_budget"):
            body += f"；Token 预算 {status['token_budget']}（{status['token_percent']}%）"
        if status.get("cost_budget_usd"):
            body += f"；费用预算 ${status['cost_budget_usd']:.2f}（{status['cost_percent']}%）"
        send_webhook_notification(
            title=title,
            body=body,
            event="ai_budget",
            extra={
                "month": status["month"],
                "level": level,
                "percent": percent,
                "total_tokens": status["total_tokens"],
                "estimated_cost_usd": status["estimated_cost_usd"],
                "token_budget": status.get("token_budget", 0),
                "cost_budget_usd": status.get("cost_budget_usd", 0),
            },
            database=database,
        )
    except Exception:
        pass


def enforce_ai_budget(database: Any, cfg: Any = None) -> dict[str, Any]:
    """Raise before an AI call that would exceed a configured monthly cap."""
    try:
        settings_cfg = cfg or database.get_global_config()
        settings = budget_settings(settings_cfg)
    except Exception:
        return {}
    if settings["token_budget"] <= 0 and settings["cost_budget"] <= 0:
        return {}
    status = monthly_usage_status(database, settings_cfg)
    maybe_alert(database, settings_cfg, status)
    if settings["token_budget"] > 0 and status["total_tokens"] >= settings["token_budget"]:
        raise RuntimeError(
            f"已触发全局月度 AI Token 预算（本月已用 {status['total_tokens']} / 上限 {settings['token_budget']}），"
            "请在设置中调高预算或等待下月重置"
        )
    if settings["cost_budget"] > 0 and status["estimated_cost_usd"] >= settings["cost_budget"]:
        raise RuntimeError(
            f"已触发全局月度 AI 费用预算（本月估算 ${status['estimated_cost_usd']:.2f} / 上限 ${settings['cost_budget']:.2f}），"
            "请在设置中调高预算、核对价格配置或等待下月重置"
        )
    return status


def record_and_alert(
    database: Any, model: str, prompt_tokens: int, completion_tokens: int, total_tokens: int,
) -> None:
    """Persist token usage for the month and emit deduplicated threshold alerts."""
    try:
        database.record_ai_usage(model, prompt_tokens, completion_tokens, total_tokens)
    except Exception:
        return
    try:
        cfg = database.get_global_config()
        settings = budget_settings(cfg)
        if settings["token_budget"] <= 0 and settings["cost_budget"] <= 0:
            return
        status = monthly_usage_status(database, cfg)
        maybe_alert(database, cfg, status)
    except Exception:
        pass
