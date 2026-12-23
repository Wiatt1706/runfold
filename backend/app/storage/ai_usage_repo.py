"""Monthly AI token/cost ledger persisted independently from run history."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.storage.connection import utc_now_iso


class AiUsageRepositoryMixin:
    def record_ai_usage(
        self, model: str, prompt_tokens: int, completion_tokens: int, total_tokens: int,
        *, day: str | None = None,
    ) -> None:
        day_key = day or datetime.now().strftime("%Y-%m-%d")
        model_name = (str(model or "unknown").strip() or "unknown")[:160]
        prompt = max(0, int(prompt_tokens or 0))
        completion = max(0, int(completion_tokens or 0))
        total = max(0, int(total_tokens or 0))
        with self._tx() as conn:  # type: ignore[attr-defined]
            conn.execute(
                """
                INSERT INTO ai_usage_daily
                    (day, model, calls, prompt_tokens, completion_tokens, total_tokens, updated_at)
                VALUES (?, ?, 1, ?, ?, ?, ?)
                ON CONFLICT(day, model) DO UPDATE SET
                    calls = calls + 1,
                    prompt_tokens = prompt_tokens + excluded.prompt_tokens,
                    completion_tokens = completion_tokens + excluded.completion_tokens,
                    total_tokens = total_tokens + excluded.total_tokens,
                    updated_at = excluded.updated_at
                """,
                (day_key, model_name, prompt, completion, total, utc_now_iso()),
            )

    def get_ai_usage_month(self, month: str | None = None) -> dict[str, Any]:
        month_key = month or datetime.now().strftime("%Y-%m")
        with self._tx() as conn:  # type: ignore[attr-defined]
            rows = conn.execute(
                """
                SELECT day, model, calls, prompt_tokens, completion_tokens, total_tokens
                FROM ai_usage_daily
                WHERE day LIKE ?
                ORDER BY day ASC, model ASC
                """,
                (f"{month_key}-%",),
            ).fetchall()
        totals = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        by_model: dict[str, dict[str, int]] = {}
        days: list[dict[str, Any]] = []
        for row in rows:
            entry = {
                "day": row["day"],
                "model": row["model"],
                "calls": int(row["calls"] or 0),
                "prompt_tokens": int(row["prompt_tokens"] or 0),
                "completion_tokens": int(row["completion_tokens"] or 0),
                "total_tokens": int(row["total_tokens"] or 0),
            }
            days.append(entry)
            for key in totals:
                totals[key] += entry[key]
            bucket = by_model.setdefault(
                entry["model"],
                {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            )
            for key in bucket:
                bucket[key] += entry[key]
        return {"month": month_key, **totals, "by_model": by_model, "days": days}

    def claim_ai_budget_alert(self, month: str, level: str) -> bool:
        """Return True exactly once per month/level so webhook alerts stay deduplicated."""
        with self._tx() as conn:  # type: ignore[attr-defined]
            cur = conn.execute(
                "INSERT OR IGNORE INTO ai_budget_alerts (month, level, created_at) VALUES (?, ?, ?)",
                (month, level, utc_now_iso()),
            )
            return bool(cur.rowcount)
