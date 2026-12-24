from __future__ import annotations
from datetime import datetime, timedelta, timezone
import os
import threading
from typing import Any, Optional
from zoneinfo import ZoneInfo
from apscheduler.events import (
    EVENT_JOB_ERROR,
    EVENT_JOB_EXECUTED,
    EVENT_JOB_MAX_INSTANCES,
    EVENT_JOB_MISSED,
    JobExecutionEvent,
    JobSubmissionEvent,
)
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger
from croniter import croniter

from app.core.maintenance import run_retention_hygiene
from app.core.notifications import send_webhook_notification
from app.core.runner import broadcaster, runner
from app.database import db
from app.models import Schedule
from app.storage.schedule_schema import (
    MISFIRE_GRACE_SECONDS,
    OCCURRENCE_RETENTION_DAYS,
    schedule_revision,
    scheduled_instant,
    workflow_revision,
)

_OCCURRENCE_CLEANUP_JOB = "_runfold_prune_schedule_occurrences"


def _schedule_tick(revision: str, version_id: str, version_number: int | None) -> tuple[str, str, int | None]:
    # APScheduler 3 only exposes the actual scheduled_run_time on its event.
    # Keep this callback side-effect free until that time is available.
    return revision, version_id, version_number


def _resolve_timezone(name: str | None) -> Optional[ZoneInfo]:
    value = (name or "").strip()
    if not value:
        return None
    try:
        return ZoneInfo(value)
    except Exception as exc:
        raise ValueError(f"无效的时区：{value}") from exc


def _run_at_datetime(sch, tz: Optional[ZoneInfo] = None) -> datetime:
    dt = datetime.fromisoformat((sch.run_at or "").replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz or datetime.now().astimezone().tzinfo)
    return dt


def cron_trigger(expr: str, tz_name: str = "") -> CronTrigger:
    """Use standard Sunday=0/7 numbering, with optional leading seconds."""
    parts = expr.strip().split()
    if len(parts) not in (5, 6):
        raise ValueError("Expected five cron fields or six with seconds first")
    minute, hour, day, month, weekday = parts[-5:]
    days, nth = croniter.expand("0 0 * * " + weekday)
    if nth:
        raise ValueError("Unsupported weekday qualifier")
    labels = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")
    dow = ",".join("*" if n == "*" else labels[n] for n in days[4])
    tz = _resolve_timezone(tz_name)
    extra = {"timezone": tz} if tz is not None else {}
    return CronTrigger(second=parts[0] if len(parts) == 6 else 0, minute=minute,
                       hour=hour, day=day, month=month, day_of_week=dow, **extra)


def preview_cron_times(cron_expr: str, count: int = 5, tz_name: str = "") -> list[str]:
    trigger = cron_trigger(cron_expr, tz_name)
    now = datetime.now(trigger.timezone)
    previous = None
    times = []
    for _ in range(count):
        previous = trigger.get_next_fire_time(previous, previous or now)
        if previous is None:
            break
        times.append(previous.strftime("%Y-%m-%d %H:%M:%S"))
    if not times:
        raise ValueError("No future occurrence")
    return times


def _catch_up_max_age_seconds() -> int:
    raw = os.environ.get("RUNFOLD_SCHEDULE_CATCH_UP_MAX_SEC", "").strip()
    if raw:
        try:
            return max(60, int(float(raw)))
        except ValueError:
            pass
    return 24 * 3600


def _parse_utc(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _once_already_ran(sch: Schedule, dt_utc: datetime) -> bool:
    last = _parse_utc(getattr(sch, "last_run_at", None))
    return bool(last and last >= dt_utc)


def latest_missed_fire_time(sch: Schedule, now: Optional[datetime] = None) -> Optional[datetime]:
    """Return the latest missed fire time within the catch-up window, if any."""
    if not sch.enabled or not getattr(sch, "catch_up_missed", False):
        return None
    now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    lower = now_utc - timedelta(seconds=_catch_up_max_age_seconds())
    for value in (getattr(sch, "last_run_at", None), getattr(sch, "updated_at", None)):
        parsed = _parse_utc(value)
        if parsed and parsed > lower:
            lower = parsed
    if sch.trigger_type == "cron" and sch.cron_expr:
        try:
            parts = str(sch.cron_expr).strip().split()
            if len(parts) not in (5, 6):
                return None
            expr = " ".join(parts[1:] + [parts[0]]) if len(parts) == 6 else " ".join(parts)
            tz = _resolve_timezone(getattr(sch, "timezone", "")) or now_utc.astimezone().tzinfo
            local_now = now_utc.astimezone(tz)
            previous = croniter(expr, local_now).get_prev(datetime)
            if previous is None:
                return None
            if previous.tzinfo is None:
                previous = previous.replace(tzinfo=tz)
            previous_utc = previous.astimezone(timezone.utc)
            if lower < previous_utc <= now_utc:
                return previous_utc
        except Exception:
            return None
        return None
    if sch.trigger_type == "interval" and sch.interval_seconds:
        seconds = max(5, int(sch.interval_seconds))
        anchor = _parse_utc(getattr(sch, "updated_at", None))
        if anchor is None:
            return None
        start = anchor + timedelta(seconds=seconds)
        if start > now_utc:
            return None
        ticks = int((now_utc - start).total_seconds() // seconds)
        tick = start + timedelta(seconds=seconds * ticks)
        if lower < tick <= now_utc:
            return tick
    return None


def validate_schedule(sch):
    tz = _resolve_timezone(getattr(sch, "timezone", ""))
    if sch.trigger_type == "cron":
        preview_cron_times(sch.cron_expr or "", 1, getattr(sch, "timezone", ""))
    elif sch.trigger_type == "interval":
        if not sch.interval_seconds or sch.interval_seconds < 5:
            raise ValueError("Minimum interval is 5 seconds")
    else:
        dt = _run_at_datetime(sch, tz)
        if sch.enabled and dt <= datetime.now(dt.tzinfo):
            raise ValueError("Select a future time on the host PC")


class ScheduleManager:
    def __init__(self) -> None:
        self._scheduler = self._new_scheduler()
        self._started = False
        self._retry_timers: set[threading.Timer] = set()

    def _new_scheduler(self) -> BackgroundScheduler:
        scheduler = BackgroundScheduler()
        scheduler.add_listener(
            self._on_schedule_event,
            EVENT_JOB_EXECUTED | EVENT_JOB_MISSED | EVENT_JOB_MAX_INSTANCES | EVENT_JOB_ERROR,
        )
        return scheduler

    def start(self) -> None:
        if self._started:
            return
        self._scheduler.start()
        self._started = True
        broadcaster.add_hook(self._on_bus_event)
        self.reload_all()
        self._launch_retention_hygiene()

    def _launch_retention_hygiene(self) -> None:
        """Prune aged run logs, step metrics and generated media asynchronously."""
        def _worker() -> None:
            try:
                run_retention_hygiene()
            except Exception:
                pass

        t = threading.Thread(target=_worker, name="runfold-db-hygiene", daemon=True)
        t.start()

    def shutdown(self) -> None:
        if self._started:
            self._started = False
            try:
                broadcaster.remove_hook(self._on_bus_event)
            except Exception:
                pass
            for timer in list(self._retry_timers):
                timer.cancel()
            self._retry_timers.clear()
            try:
                self._scheduler.remove_listener(self._on_schedule_event)
                self._scheduler.shutdown(wait=False)
            except Exception:
                pass
            self._scheduler = self._new_scheduler()

    def reload_all(self) -> None:
        if not self._started:
            return
        self._scheduler.remove_all_jobs()
        self._scheduler.add_job(run_retention_hygiene, "interval", days=1, id=_OCCURRENCE_CLEANUP_JOB)
        for sch in db.list_schedules():
            if sch.enabled:
                self._add_job(sch, catch_up=True)

    def sync_schedule(self, schedule: Optional[Schedule], schedule_id: str = "") -> None:
        if not self._started:
            return
        jid = schedule.id if schedule else schedule_id
        if jid and self._scheduler.get_job(jid):
            self._scheduler.remove_job(jid)
        if schedule and schedule.enabled:
            self._add_job(schedule)

    def get_next_run_time(self, schedule_id: str) -> Optional[str]:
        if not self._started:
            return None
        job = self._scheduler.get_job(schedule_id)
        if job and job.next_run_time:
            return job.next_run_time.strftime("%Y-%m-%d %H:%M:%S")
        return None

    def _add_job(self, sch: Schedule, *, catch_up: bool = False) -> None:
        trigger: Any = None
        try:
            if sch.trigger_type == "cron" and sch.cron_expr:
                trigger = cron_trigger(sch.cron_expr, sch.timezone)
            elif sch.trigger_type == "interval" and sch.interval_seconds:
                seconds = max(5, int(sch.interval_seconds))
                anchor = datetime.fromisoformat(sch.updated_at).astimezone(timezone.utc)
                trigger = IntervalTrigger(
                    seconds=seconds, start_date=anchor + timedelta(seconds=seconds),
                    timezone=self._scheduler.timezone,
                )
            elif sch.trigger_type == "once" and sch.run_at:
                dt = _run_at_datetime(sch, _resolve_timezone(sch.timezone)).astimezone(timezone.utc)
                now = datetime.now(timezone.utc)
                if dt > now:
                    trigger = DateTrigger(run_date=dt.astimezone(self._scheduler.timezone))
                elif (catch_up and sch.catch_up_missed
                      and now - dt <= timedelta(seconds=_catch_up_max_age_seconds())
                      and not _once_already_ran(sch, dt)):
                    broadcaster.emit("toast", {
                        "level": "info", "message": f"定时任务「{sch.name}」启动后补跑错过的单次计划",
                    })
                    self._fire_schedule(
                        sch.id, scheduled_instant(dt), schedule_revision(sch),
                        sch.version_id, sch.version_number, allow_late=True,
                    )
                    return
                elif now - dt <= timedelta(days=OCCURRENCE_RETENTION_DAYS) and (
                    not sch.last_run_at or sch.last_run_at < dt.astimezone().strftime("%Y-%m-%d %H:%M:%S")
                ):
                    # Older installations may already have run this once without a ledger.
                    db.record_schedule_outcome(
                        sch.id, scheduled_instant(dt), "missed",
                        "启动时已错过单次计划，未自动补发",
                    )
        except Exception as e:
            broadcaster.emit("toast", {"level": "error", "message": f"定时任务「{sch.name}」规则解析失败: {e}"})
            return

        if trigger is None:
            return

        self._scheduler.add_job(
            _schedule_tick,
            trigger=trigger,
            id=sch.id,
            args=[schedule_revision(sch), sch.version_id, sch.version_number],
            replace_existing=True,
            coalesce=True,
            misfire_grace_time=MISFIRE_GRACE_SECONDS,
        )
        if catch_up and sch.catch_up_missed and sch.trigger_type in ("cron", "interval"):
            missed = latest_missed_fire_time(sch)
            if missed is not None:
                broadcaster.emit("toast", {
                    "level": "info", "message": f"定时任务「{sch.name}」启动后补跑错过的最近一次计划",
                })
                self._fire_schedule(
                    sch.id, scheduled_instant(missed), schedule_revision(sch),
                    sch.version_id, sch.version_number, allow_late=True,
                )

    def _notify_failure(self, sch: Schedule, message: str, attempts: int = 0) -> None:
        try:
            suffix = f"（已自动重试 {attempts} 次）" if attempts else ""
            workflow = sch.workflow_name or sch.workflow_id
            send_webhook_notification(
                title=f"Runfold 定时任务失败：{sch.name}",
                body=f"流程「{workflow}」定时执行失败{suffix}：{message}",
                event="schedule_failed",
                extra={
                    "schedule_id": sch.id,
                    "schedule_name": sch.name,
                    "workflow_id": sch.workflow_id,
                    "workflow_name": workflow,
                    "attempts": attempts,
                    "message": message,
                },
                database=db,
            )
        except Exception:
            pass

    def _retry_delay_seconds(self, attempt: int) -> int:
        raw = os.environ.get("RUNFOLD_SCHEDULE_RETRY_DELAY_SEC", "").strip()
        if raw:
            try:
                return max(0, int(float(raw)))
            except ValueError:
                pass
        return min(300, 15 * (2 ** max(0, attempt - 1)))

    def _on_bus_event(self, event: str, payload: dict[str, Any]) -> None:
        if event != "run_finished" or not self._started:
            return
        if payload.get("status") != "failed":
            return
        run_id = str(payload.get("run_id") or "")
        if not run_id:
            return
        try:
            occurrence = db.get_schedule_occurrence_by_run(run_id)
            if not occurrence:
                return
            sch = db.get_schedule(occurrence["schedule_id"])
            if not sch:
                return
            attempts = int(occurrence.get("retry_count") or 0)
            run = db.get_run(run_id, include_logs=False) or {}
            message = str(run.get("error_message") or payload.get("error_message") or "执行失败")
            max_retries = max(0, int(getattr(sch, "max_retries", 0) or 0))
            if sch.enabled and attempts < max_retries:
                attempt = attempts + 1
                delay = self._retry_delay_seconds(attempt)
                timer: threading.Timer

                def _retry() -> None:
                    self._retry_timers.discard(timer)
                    self._retry_schedule_run(sch.id, occurrence["scheduled_for"], run_id, attempt)

                timer = threading.Timer(delay, _retry)
                timer.daemon = True
                self._retry_timers.add(timer)
                timer.start()
                broadcaster.emit("toast", {
                    "level": "warn",
                    "message": f"定时任务「{sch.name}」执行失败，将在 {delay} 秒后重试（{attempt}/{max_retries}）",
                })
                return
            self._notify_failure(sch, message, attempts)
            broadcaster.emit("toast", {"level": "error", "message": f"定时任务「{sch.name}」执行失败：{message}"})
        except Exception:
            pass

    def _retry_schedule_run(self, schedule_id: str, scheduled_for: str,
                            failed_run_id: str, attempt: int) -> None:
        try:
            sch = db.get_schedule(schedule_id)
            if not sch or not sch.enabled:
                return
            bundle = None
            if sch.version_id:
                bundle = db.get_workflow_bundle(sch.workflow_id, sch.version_id)
                wf = bundle[sch.workflow_id]
            else:
                wf = db.get_workflow(sch.workflow_id)
            if not wf:
                return
            run_id = runner.start_workflow_async(
                wf, override_vars=sch.variables, trigger_type=f"schedule-retry:{sch.name}",
                version_id=sch.version_id, frozen_workflows=bundle,
            )
            if not run_id:
                return
            if db.link_schedule_retry(schedule_id, scheduled_for, failed_run_id, run_id, attempt):
                broadcaster.emit("toast", {
                    "level": "info",
                    "message": f"定时任务「{sch.name}」已发起第 {attempt} 次自动重试",
                })
        except Exception:
            pass

    def _on_schedule_event(self, event: JobExecutionEvent | JobSubmissionEvent) -> None:
        if not self._started or event.job_id == _OCCURRENCE_CLEANUP_JOB:
            return
        if isinstance(event, JobSubmissionEvent):
            for tick in event.scheduled_run_times:
                db.record_schedule_outcome(event.job_id, scheduled_instant(tick), "skipped", "上次计划仍在派发")
            return
        instant = scheduled_instant(event.scheduled_run_time)
        if event.code == EVENT_JOB_MISSED:
            db.record_schedule_outcome(event.job_id, instant, "missed", "已超出计划触发时间窗口")
            return
        if event.code == EVENT_JOB_ERROR:
            db.record_schedule_outcome(event.job_id, instant, "failed", "计划触发失败")
            return
        self._fire_schedule(event.job_id, instant, *event.retval)

    def _fire_schedule(self, schedule_id: str, instant: str, revision: str,
                       version_id: str | None = None, version_number: int | None = None,
                       *, allow_late: bool = False) -> None:
        def record(status, reason):
            db.record_schedule_outcome(schedule_id, instant, status, reason,
                                       expected_version_id=version_id, expected_version_number=version_number)

        try:
            sch = db.get_schedule(schedule_id)
            if not sch:
                return
            if not sch.enabled or schedule_revision(sch) != revision:
                record("skipped", "计划已停用或变更")
                return
            bundle = None
            if sch.version_id:
                try:
                    bundle = db.get_workflow_bundle(sch.workflow_id, sch.version_id)
                except ValueError:
                    record("failed", "计划绑定的工作流版本无法加载")
                    self._notify_failure(sch, "计划绑定的工作流版本无法加载")
                    return
                wf = bundle[sch.workflow_id]
            else:
                wf = db.get_workflow(sch.workflow_id)
            if not wf:
                record("failed", "关联工作流不存在")
                self._notify_failure(sch, "关联工作流不存在")
                return
            run_id = runner.start_workflow_async(
                wf, override_vars=sch.variables, trigger_type=f"schedule:{sch.name}",
                schedule_occurrence=(sch.id, instant, revision, workflow_revision(wf)),
                schedule_allow_late=allow_late,
                version_id=sch.version_id, frozen_workflows=bundle,
            )
            if not run_id:
                latest = db.list_schedule_occurrences(sch.id, 1)
                if latest and latest[0]["scheduled_for"] == instant and latest[0]["status"] == "skipped":
                    broadcaster.emit("toast", {"level": "warn", "message": f"定时任务「{sch.name}」跳过：{latest[0]['reason']}"})
        except Exception:
            # Never overwrite a committed admission or expose an exception payload.
            record("failed", "计划派发失败，请核对运行记录")
            try:
                sch = db.get_schedule(schedule_id)
                if sch:
                    self._notify_failure(sch, "计划派发失败，请核对运行记录")
            except Exception:
                pass
            broadcaster.emit("toast", {"level": "error", "message": "定时任务派发异常，请核对运行记录"})


schedule_manager = ScheduleManager()
