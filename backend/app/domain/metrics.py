"""Statistics over bounded samples. No database access or workflow payloads."""
from __future__ import annotations

from collections import Counter
from sqlite3 import Row


def _percentile(sorted_values: list[int], percent: int) -> int | None:
    """Nearest rank, including small samples where interpolated times would be misleading."""
    if not sorted_values:
        return None
    return sorted_values[(len(sorted_values) * percent - 1) // 100]


def _timings(durations: list[int]) -> tuple[int, int]:
    durations.sort()
    return round(sum(durations) / len(durations)) if durations else 0, _percentile(durations, 95) or 0


def step_summary(workflow_id: str, rows: list[Row]) -> dict:
    """Rows arrive newest first, so reuse the newest display name for each step."""
    groups = {}
    for row in rows:
        sid = row["step_id"]
        if sid not in groups:
            groups[sid] = {
                "step_id": sid, "step_name": row["step_name"] or sid, "step_type": row["step_type"],
                "durations": [], "success_count": 0, "retries": 0, "ai_tokens": 0, "ai_steps": 0, "cache_hits": 0,
            }
        group = groups[sid]
        group["durations"].append(int(row["duration_ms"] or 0))
        group["success_count"] += row["status"] == "completed"
        group["retries"] += int(row["retry_count"] or 0)
        group["ai_tokens"] += int(row["ai_tokens"] or 0)
        group["ai_steps"] += int(row["ai_steps"] or 0)
        group["cache_hits"] += bool(row["cache_hit"])

    steps = list(groups.values())
    all_times = []
    for step in steps:
        times = step.pop("durations")
        all_times.extend(times)
        step["executions"] = len(times)
        step["success_rate"] = round(step["success_count"] / len(times) * 100, 1)
        step["avg_ms"], step["p95_ms"] = _timings(times)

    steps.sort(key=lambda s: (-s["avg_ms"], s["success_rate"]))
    avg, p95 = _timings(all_times)
    completed = sum(s["success_count"] for s in steps)
    return {
        "workflow_id": workflow_id,
        "sample_count": len(rows),
        "overall_success_rate": round(completed / len(rows) * 100, 1) if rows else 100.0,
        "avg_step_ms": avg, "p95_step_ms": p95,
        "total_ai_tokens": sum(s["ai_tokens"] for s in steps),
        "total_ai_steps": sum(s["ai_steps"] for s in steps),
        "total_cache_hits": sum(s["cache_hits"] for s in steps),
        "steps": steps,
    }


def version_summary(version_id: str, version_number: int, rows: list[Row]) -> dict:
    """Include dispatched failures and stops. A cancelled queue item is not an execution."""
    statuses = Counter()
    durations = []
    tokens = []
    takeovers = []
    outcomes = dict.fromkeys(("auto_confirmed", "pending", "manual_confirmed", "reopened"), 0)
    for row in rows:
        status = row["status"]
        duration = row["duration_ms"] or 0
        if row["dispatched"] == 0:
            statuses["not_dispatched"] += 1
            continue
        if (row["dispatched"] is None and status != "completed" and duration <= 0
                and not row["completed_steps"] and row["pending"] is None):
            # A pre-migration crash or stop may have happened before the worker ever started.
            statuses["unknown"] += 1
            continue
        statuses[status] += 1
        # Interrupted workers may have the schema's default 0 rather than a measured time.
        if duration > 0 or status == "completed":
            durations.append(duration)
        if row["run_ai_tokens"] is not None:
            tokens.append(row["run_ai_tokens"])
        if row["takeover_count"] is not None:
            takeovers.append(row["takeover_count"])
        for key in outcomes:
            outcomes[key] += row[key] or 0

    durations.sort()
    executed = len(rows) - statuses["not_dispatched"] - statuses["unknown"]
    return {
        "version_id": version_id, "version_number": version_number, "sampled": len(rows),
        "executed": executed, "not_dispatched": statuses["not_dispatched"], "unknown": statuses["unknown"],
        "completed": statuses["completed"], "failed": statuses["failed"], "stopped": statuses["stopped"],
        "completion_rate": round(statuses["completed"] / executed * 100, 1) if executed else None,
        "timed_runs": len(durations), "p50_ms": _percentile(durations, 50), "p95_ms": _percentile(durations, 95),
        "ai_tokens": sum(tokens), "token_runs": len(tokens),
        "takeover_count": sum(takeovers), "takeover_runs": len(takeovers),
        "rows": outcomes,
    }
