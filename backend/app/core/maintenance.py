"""Periodic retention hygiene for run history, metrics, and generated media."""
from __future__ import annotations

import os
import time
from typing import Any

from app.config import APPROVALS_DIR, SCREENSHOTS_DIR, THUMBNAILS_DIR
from app.database import db

_MEDIA_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp"})


def _env_int(name: str, default: int) -> int:
    try:
        return int((os.environ.get(name) or "").strip() or default)
    except ValueError:
        return default


def prune_media_files(*, days: int | None = None, now: float | None = None) -> dict[str, int]:
    """Delete aged generated media while keeping manual templates untouched."""
    keep_days = _env_int("RUNFOLD_MEDIA_RETENTION_DAYS", 30) if days is None else days
    removed = {"screenshots": 0, "approvals": 0, "thumbnails": 0}
    if keep_days <= 0:
        return removed
    cutoff = (time.time() if now is None else now) - keep_days * 86400
    targets = (
        ("screenshots", SCREENSHOTS_DIR),
        ("approvals", APPROVALS_DIR),
        ("thumbnails", THUMBNAILS_DIR),
    )
    for key, directory in targets:
        if not directory.is_dir():
            continue
        for path in directory.iterdir():
            try:
                if not path.is_file() or path.suffix.lower() not in _MEDIA_SUFFIXES:
                    continue
                if path.stat().st_mtime < cutoff:
                    path.unlink()
                    removed[key] += 1
            except OSError:
                continue
    return removed


def run_retention_hygiene() -> dict[str, Any]:
    """Prune database history and generated media. Safe to run concurrently."""
    result: dict[str, Any] = {}
    try:
        result["runs_deleted"] = db.prune_old_runs(
            max_runs=max(50, _env_int("RUNFOLD_RUN_RETENTION_COUNT", 500))
        )
    except Exception:
        result["runs_deleted"] = 0
    try:
        result["metrics_deleted"] = db.prune_old_metrics(
            max_rows=max(100, _env_int("RUNFOLD_METRICS_RETENTION_ROWS", 20000))
        )
    except Exception:
        result["metrics_deleted"] = 0
    try:
        result["occurrences_deleted"] = db.prune_old_schedule_occurrences()
    except Exception:
        result["occurrences_deleted"] = 0
    result["media_deleted"] = prune_media_files()
    return result
