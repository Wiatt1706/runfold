from __future__ import annotations
from datetime import datetime, timedelta, timezone
import fnmatch
import os
import threading
import time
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
_EVENT_TEMP_SUFFIXES = (".crdownload", ".part", ".tmp", ".download")
_EVENT_POLL_INTERVAL_SEC = 1.0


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
    elif sch.trigger_type == "file_watch":
        cfg = getattr(sch, "event_config", None) or {}
        raw_dir = os.path.expanduser(os.path.expandvars(str(cfg.get("directory") or "").strip()))
        if not raw_dir:
            raise ValueError("请填写要监听的目录路径")
        if not os.path.isabs(raw_dir):
            raise ValueError("监听目录必须是绝对路径")
        pattern = str(cfg.get("pattern") or "*").strip()
        if not pattern:
            raise ValueError("请填写文件名匹配规则（如 *.xlsx 或 *）")
        raw_cd = cfg.get("cooldown_sec", 3)
        cooldown = float(3 if raw_cd in (None, "") else raw_cd)
        if not (1 <= cooldown <= 3600):
            raise ValueError("冷却时间需在 1 到 3600 秒之间")
    elif sch.trigger_type == "window_watch":
        cfg = getattr(sch, "event_config", None) or {}
        title_pat = str(cfg.get("title_pattern") or "").strip()
        proc_pat = str(cfg.get("process_pattern") or "").strip()
        if not title_pat and not proc_pat:
            raise ValueError("请至少填写窗口标题正则或进程名")
        raw_cd = cfg.get("cooldown_sec", 5)
        cooldown = float(5 if raw_cd in (None, "") else raw_cd)
        if not (2 <= cooldown <= 3600):
            raise ValueError("冷却时间需在 2 到 3600 秒之间")
    else:
        dt = _run_at_datetime(sch, tz)
        if sch.enabled and dt <= datetime.now(dt.tzinfo):
            raise ValueError("Select a future time on the host PC")


def _list_windows_for_watch(include_empty_title: bool) -> list[dict[str, Any]]:
    from app.core.window_engine import list_windows
    return list_windows(include_empty_title=include_empty_title)


class ScheduleManager:
    def __init__(self) -> None:
        self._scheduler = self._new_scheduler()
        self._started = False
        self._retry_timers: set[threading.Timer] = set()
        self._event_lock = threading.Lock()
        self._event_watches: dict[str, dict[str, Any]] = {}
        self._event_stop = threading.Event()
        self._event_thread: Optional[threading.Thread] = None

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
        self._event_stop.clear()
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
            self._event_stop.set()
            with self._event_lock:
                self._event_watches.clear()
            thread = self._event_thread
            self._event_thread = None
            if thread and thread.is_alive():
                thread.join(timeout=1.0)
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
        with self._event_lock:
            self._event_watches.clear()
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
        if jid:
            self._unregister_event_watch(jid)
        if schedule and schedule.enabled:
            self._add_job(schedule)

    def _ensure_event_thread(self) -> None:
        with self._event_lock:
            if self._event_thread and self._event_thread.is_alive():
                return
            self._event_stop.clear()
            t = threading.Thread(target=self._event_watch_loop, name="runfold-event-watch", daemon=True)
            self._event_thread = t
            t.start()

    def _register_event_watch(self, sch: Schedule) -> None:
        state: dict[str, Any] = {
            "id": sch.id,
            "name": sch.name,
            "trigger_type": sch.trigger_type,
            "revision": schedule_revision(sch),
            "version_id": sch.version_id,
            "version_number": sch.version_number,
            "cfg": dict(sch.event_config or {}),
            "seeded": False,
            "baseline": {},
            "pending": {},
            "active_hwnds": set(),
            "last_fire_mono": 0.0,
        }
        with self._event_lock:
            self._event_watches[sch.id] = state
        # Perform immediate baseline seed when it cannot fire synchronously (file_watch and default window_watch).
        # Leave `seeded=False` for `window_watch` with `fire_if_present=True` so the background thread fires it asynchronously.
        if not (sch.trigger_type == "window_watch" and bool((sch.event_config or {}).get("fire_if_present"))):
            self._poll_single_event_watch(state, time.monotonic())
        self._ensure_event_thread()

    def _unregister_event_watch(self, schedule_id: str) -> None:
        with self._event_lock:
            self._event_watches.pop(schedule_id, None)

    def _event_watch_loop(self) -> None:
        while not self._event_stop.is_set() and self._started:
            try:
                self._poll_event_watches_once()
            except Exception:
                pass
            self._event_stop.wait(_EVENT_POLL_INTERVAL_SEC)

    def _poll_event_watches_once(self) -> list[str]:
        with self._event_lock:
            watches = list(self._event_watches.values())
        if not watches:
            return []
        now_mono = time.monotonic()
        fired: list[str] = []
        for state in watches:
            if self._event_stop.is_set():
                break
            try:
                run_id = self._poll_single_event_watch(state, now_mono)
                if run_id:
                    fired.append(run_id)
            except Exception:
                continue
        return fired

    def _poll_single_event_watch(self, state: dict[str, Any], now_mono: float) -> str:
        tt = state["trigger_type"]
        cfg = state["cfg"]
        if tt == "file_watch":
            raw_dir = os.path.expanduser(os.path.expandvars(str(cfg.get("directory") or "").strip()))
            if not raw_dir or not os.path.isdir(raw_dir):
                return ""
            dir_p = os.path.realpath(raw_dir)
            pattern = str(cfg.get("pattern") or "*").strip() or "*"
            cooldown = max(1.0, float(cfg.get("cooldown_sec", 3) if cfg.get("cooldown_sec") not in (None, "") else 3))
            cur: dict[str, tuple[int, int]] = {}
            try:
                with os.scandir(dir_p) as it:
                    for entry in it:
                        name = entry.name
                        if name.startswith("~$") or name.lower().endswith(_EVENT_TEMP_SUFFIXES):
                            continue
                        if not fnmatch.fnmatch(name, pattern):
                            continue
                        try:
                            if not entry.is_file(follow_symlinks=False):
                                continue
                            st = entry.stat(follow_symlinks=False)
                            cur[name] = (st.st_mtime_ns, st.st_size)
                        except OSError:
                            continue
            except OSError:
                return ""

            baseline: dict[str, tuple[int, int]] = state["baseline"]
            pending: dict[str, tuple[int, int]] = state["pending"]
            if not state["seeded"]:
                baseline.clear()
                baseline.update(cur)
                pending.clear()
                state["seeded"] = True
                return ""

            # Prune removed files so re-dropping the same filename triggers cleanly.
            for gone in [k for k in baseline if k not in cur]:
                baseline.pop(gone, None)
            for gone in [k for k in pending if k not in cur]:
                pending.pop(gone, None)

            ready: list[tuple[int, str, tuple[int, int]]] = []
            for name, sig in cur.items():
                if baseline.get(name) == sig:
                    pending.pop(name, None)
                    continue
                if pending.get(name) == sig:
                    fpath = os.path.join(dir_p, name)
                    try:
                        with open(fpath, "rb") as _probe:
                            _probe.read(1)
                    except OSError:
                        continue
                    ready.append((sig[0], name, sig))
                else:
                    pending[name] = sig

            if not ready:
                return ""
            ready.sort(reverse=True)
            _, fname, sig = ready[0]
            if state["last_fire_mono"] > 0 and (now_mono - state["last_fire_mono"]) < cooldown:
                return ""
            # Mark all stable files as observed before firing to prevent duplicate bursts.
            for _, rname, rsig in ready:
                baseline[rname] = rsig
                pending.pop(rname, None)
            state["last_fire_mono"] = now_mono
            fpath = os.path.join(dir_p, fname)
            ev_vars: dict[str, Any] = {
                "trigger_file": fpath,
                "trigger_filename": fname,
                "trigger_dir": dir_p,
            }
            custom_var = str(cfg.get("var_name") or "").strip()
            if custom_var:
                ev_vars[custom_var] = fpath
            return self._fire_event_schedule(state["id"], state["revision"], ev_vars, state["version_id"], state["version_number"])

        if tt == "window_watch":
            from app.core.window_engine import _safe_pattern_match
            title_pat = str(cfg.get("title_pattern") or "").strip()
            proc_pat = str(cfg.get("process_pattern") or "").strip()
            if not title_pat and not proc_pat:
                return ""
            cooldown = max(2.0, float(cfg.get("cooldown_sec", 5) if cfg.get("cooldown_sec") not in (None, "") else 5))
            wins = _list_windows_for_watch(include_empty_title=bool(proc_pat and not title_pat))
            matched: dict[int, dict[str, Any]] = {}
            allow_studio = "runfold" in title_pat.lower()
            for w in wins:
                t = str(w.get("title") or "")
                proc = str(w.get("process") or "")
                if not allow_studio and "Runfold · 工作台" in t:
                    continue
                if title_pat and not _safe_pattern_match(title_pat, t):
                    continue
                if proc_pat and not _safe_pattern_match(proc_pat, proc):
                    continue
                hwnd = int(w.get("hwnd") or 0)
                if hwnd:
                    matched[hwnd] = w

            active: set[int] = state["active_hwnds"]
            if not state["seeded"]:
                state["seeded"] = True
                if not cfg.get("fire_if_present", False):
                    active.clear()
                    active.update(matched.keys())
                    return ""

            new_hwnds = [h for h in matched if h not in active]
            active.clear()
            active.update(matched.keys())
            if not new_hwnds:
                return ""
            if state["last_fire_mono"] > 0 and (now_mono - state["last_fire_mono"]) < cooldown:
                return ""
            state["last_fire_mono"] = now_mono
            hit = matched[new_hwnds[0]]
            hit_title = str(hit.get("title") or "")
            ev_vars = {
                "trigger_window_title": hit_title,
                "trigger_window_hwnd": int(hit.get("hwnd") or 0),
                "trigger_window_process": str(hit.get("process") or ""),
            }
            custom_var = str(cfg.get("var_name") or "").strip()
            if custom_var:
                ev_vars[custom_var] = hit_title
            return self._fire_event_schedule(state["id"], state["revision"], ev_vars, state["version_id"], state["version_number"])
        return ""

    def _fire_event_schedule(
        self,
        schedule_id: str,
        revision: str,
        event_vars: dict[str, Any],
        version_id: str | None = None,
        version_number: int | None = None,
    ) -> str:
        instant = scheduled_instant(datetime.now(timezone.utc))

        def record(status: str, reason: str) -> None:
            db.record_schedule_outcome(
                schedule_id, instant, status, reason,  # type: ignore[arg-type]
                expected_version_id=version_id, expected_version_number=version_number,
            )

        try:
            sch = db.get_schedule(schedule_id)
            if not sch:
                return ""
            if not sch.enabled or schedule_revision(sch) != revision:
                record("skipped", "监听计划已停用或变更")
                return ""
            bundle = None
            if sch.version_id:
                try:
                    bundle = db.get_workflow_bundle(sch.workflow_id, sch.version_id)
                except ValueError:
                    record("failed", "计划绑定的工作流版本无法加载")
                    self._notify_failure(sch, "计划绑定的工作流版本无法加载")
                    return ""
                wf = bundle[sch.workflow_id]
            else:
                wf = db.get_workflow(sch.workflow_id)
            if not wf:
                record("failed", "关联工作流不存在")
                self._notify_failure(sch, "关联工作流不存在")
                return ""
            merged_vars = {**(sch.variables or {}), **(event_vars or {})}
            run_id = runner.start_workflow_async(
                wf,
                override_vars=merged_vars,
                trigger_type=f"event:{sch.trigger_type}:{sch.name}",
                schedule_occurrence=(sch.id, instant, revision, workflow_revision(wf)),
                version_id=sch.version_id,
                frozen_workflows=bundle,
            )
            if run_id:
                broadcaster.emit("toast", {"level": "info", "message": f"事件触发任务「{sch.name}」已启动"})
            return run_id or ""
        except Exception:
            record("failed", "事件触发派发失败，请核对运行记录")
            try:
                sch = db.get_schedule(schedule_id)
                if sch:
                    self._notify_failure(sch, "事件触发派发失败，请核对运行记录")
            except Exception:
                pass
            return ""

    def get_next_run_time(self, schedule_id: str) -> Optional[str]:
        if not self._started:
            return None
        job = self._scheduler.get_job(schedule_id)
        if job and job.next_run_time:
            return job.next_run_time.strftime("%Y-%m-%d %H:%M:%S")
        return None

    def _add_job(self, sch: Schedule, *, catch_up: bool = False) -> None:
        if sch.trigger_type in ("file_watch", "window_watch"):
            try:
                validate_schedule(sch)
                self._register_event_watch(sch)
            except Exception as e:
                broadcaster.emit("toast", {"level": "error", "message": f"事件监听「{sch.name}」配置无效: {e}"})
            return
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
