"""Step-to-step causal coupling & implicit precondition self-healing mixin for WorkflowRunner."""
from __future__ import annotations

import time
from typing import Any, Callable, Optional

from app.core.assistance import observe as _default_observe
from app.core.run_context import SkipRemainingError, StopRequestedError, TakeoverRecordError, render_template
from app.core.run_handle import ActiveRunHandle
from app.core.vision_engine import VisionEngine
from app.core.web_engine import WebAccessRestricted, WebSession
from app.core.window_engine import UIAEngine, find_window
from app.models import ScreenCondition, WorkflowSettings, WorkflowStep


class _StepCouplingMixin:
    """Enforces explicit and zero-config implicit preconditions between sequential UI steps."""

    _RETRIGGERABLE_UI_TYPES = frozenset({
        "web_click", "web_scroll", "web_download", "window_activate", "mouse_click", "uia_click", "ocr_click", "image_click",
    })
    _COMMIT_ACTION_WORDS = (
        "发送", "提交", "支付", "付款", "确认支付", "删除", "清空", "注销", "下单", "购买", "转账",
        "submit", "send", "pay", "delete", "checkout", "purchase",
    )

    @staticmethod
    def _observe_fn(*args: Any, **kwargs: Any) -> Any:
        return _default_observe(*args, **kwargs)

    @staticmethod
    def _monotonic_fn() -> float:
        return time.monotonic()

    @classmethod
    def _is_safe_predecessor(
        cls,
        prev_info: Optional[dict[str, Any]],
        settings: WorkflowSettings,
        guarded: bool,
        *,
        explicit_retry_prev: bool = False,
    ) -> bool:
        if not prev_info or guarded or settings.assist_on_error:
            return False
        if not explicit_retry_prev and not getattr(settings, "step_coupling", True):
            return False
        if int(getattr(settings, "step_coupling_retries", 2) or 0) <= 0:
            return False
        prev_step: WorkflowStep = prev_info["step"]
        if prev_step.type not in cls._RETRIGGERABLE_UI_TYPES:
            return False
        prev_params = prev_step.params or {}
        if prev_params.get("completion_check"):
            return False
        if prev_step.type == "web_click":
            if prev_info.get("opened_new_tab") or prev_info.get("url_changed"):
                return False
        if not explicit_retry_prev and not prev_params.get("allow_retrigger"):
            hay = f"{prev_step.name or ''} {prev_params.get('selector', '')} {prev_params.get('query', '')}".lower()
            if any(word in hay for word in cls._COMMIT_ACTION_WORDS):
                return False
        return True

    @staticmethod
    def _current_web_url(ctx: Any) -> str:
        web = getattr(ctx, "web", None)
        if not (isinstance(WebSession, type) and isinstance(web, WebSession)):
            return ""
        sync_fn = getattr(web, "sync_latest_page", None)
        if callable(sync_fn):
            try:
                sync_fn()
            except Exception:
                pass
        page = getattr(web, "_page", None)
        if page is None:
            return ""
        try:
            if page.is_closed():
                return ""
            u = page.url
            return u if isinstance(u, str) else ""
        except Exception:
            return ""

    @staticmethod
    def _probe_implicit_target_ready(step: WorkflowStep, ctx: Any) -> Optional[bool]:
        """
        Zero-config implicit readiness probe for web-targeted and desktop-targeted steps.
        Returns True if the step's own target element is already visible, False if not yet visible,
        or None if this step has no implicit target (or live engine is absent / mocked).
        """
        p = render_template(step.params or {}, ctx.vars, ctx.secrets)

        # Desktop zero-config readiness probe (strictly gated on real engine instances)
        if step.type in ("uia_click", "uia_set_text", "uia_get_text"):
            uia = getattr(ctx, "uia", None)
            if not (isinstance(UIAEngine, type) and isinstance(uia, UIAEngine)):
                return None
            if not any((p.get("control_name"), p.get("automation_id"), p.get("control_type"), p.get("class_name"))):
                return None
            wt = str(p.get("window_title") or getattr(ctx, "_last_window_title", "") or "")
            return uia.probe_control_exists(
                window_title=wt,
                process_name=str(p.get("process_name") or ""),
                control_name=str(p.get("control_name") or ""),
                automation_id=str(p.get("automation_id") or ""),
                control_type=str(p.get("control_type") or ""),
                class_name=str(p.get("class_name") or ""),
                index=int(p.get("index", 0) or 0),
            )

        if step.type in ("image_click", "image_wait"):
            if step.type == "image_wait" and str(p.get("state") or "appear").lower() != "appear":
                return None
            vision = getattr(ctx, "vision", None)
            if not (isinstance(VisionEngine, type) and isinstance(vision, VisionEngine)):
                return None
            tpl = str(p.get("template") or "").strip()
            if not tpl:
                return None
            try:
                hit = vision.find_image(
                    template=tpl,
                    confidence=float(p.get("confidence", 0.82) or 0.82),
                    region=p.get("region") if isinstance(p.get("region"), dict) else None,
                    window_title=str(p.get("window_title") or ""),
                    grayscale=bool(p.get("grayscale", False)),
                    multi_scale=bool(p.get("multi_scale", False)),
                    find_all=False,
                )
                return bool(hit)
            except FileNotFoundError:
                return None
            except Exception:
                return None

        if step.type == "ocr_click":
            vision = getattr(ctx, "vision", None)
            if not (isinstance(VisionEngine, type) and isinstance(vision, VisionEngine)):
                return None
            query = str(p.get("query") or "").strip()
            if not query:
                return None
            try:
                hits = vision.find_all_texts(
                    query=query,
                    region=p.get("region") if isinstance(p.get("region"), dict) else None,
                    window_title=str(p.get("window_title") or ""),
                    exact=bool(p.get("exact", False)),
                    use_regex=bool(p.get("use_regex", False)),
                )
                return bool(hits)
            except Exception:
                return None

        if step.type in ("window_activate", "window_wait"):
            if step.type == "window_wait" and str(p.get("state") or "appear").lower() != "appear":
                return None
            uia = getattr(ctx, "uia", None)
            if not (isinstance(UIAEngine, type) and isinstance(uia, UIAEngine)):
                return None
            tp = str(p.get("title_pattern") or "").strip()
            pp = str(p.get("process_pattern") or "").strip()
            if not (tp or pp):
                return None
            try:
                return bool(find_window(title_pattern=tp, process_pattern=pp))
            except Exception:
                return None

        web = getattr(ctx, "web", None)
        if not (isinstance(WebSession, type) and isinstance(web, WebSession)):
            return None
        sync_fn = getattr(web, "sync_latest_page", None)
        if callable(sync_fn):
            try:
                sync_fn()
            except Exception:
                pass
        page = getattr(web, "_page", None)
        if page is None:
            return None
        try:
            if page.is_closed():
                return None
        except Exception:
            return None

        if step.type == "loop_list":
            if str(p.get("source_mode") or "web_cards").strip() != "web_cards":
                return None
            sel = str(p.get("selector") or "").strip()
            if not sel:
                return None
            try:
                items = ctx.web.query_list_items(sel)
                return bool(items)
            except Exception:
                return None

        if step.type not in ("web_click", "web_input", "web_extract", "web_select", "web_upload_file", "web_download"):
            return None
        sel = str(p.get("selector") or "").strip()
        if not sel:
            return None
        cands = [str(c).strip() for c in (p.get("selector_candidates") or p.get("selectorCandidates") or []) if str(c).strip()]
        all_sels = [sel] + [c for c in cands if c != sel]
        card = ctx.current_card if p.get("within_current_card") else None
        p_sel = str(card.get("selector", "")) if card else ""
        p_idx = card.get("index") if card else None
        p_uid = str(card.get("uid", "")) if card else ""

        saw_real_count = False
        for s in all_sels:
            main, frames = ctx.web._scopes_for(page, s, p_sel, p_idx, parent_uid=p_uid)
            for base, _lbl, _raw in [main] + frames:
                try:
                    cnt = base.count()
                except Exception:
                    continue
                if isinstance(cnt, bool) or not isinstance(cnt, int):
                    continue
                saw_real_count = True
                if cnt <= 0:
                    continue
                vis, status = ctx.web._first_visible_with_status(base)
                if vis is not None and status == "visible":
                    return True
                if status == "unknown":
                    return None
        return False if saw_real_count else None

    def _ensure_step_precondition(
        self,
        step: WorkflowStep,
        prev_info: Optional[dict[str, Any]],
        ctx: Any,
        settings: WorkflowSettings,
        handle: Optional[ActiveRunHandle],
        depth: int,
        emit_log: Callable[..., None],
        workflow_id: str,
        guarded: bool,
    ) -> None:
        """
        Enforce step-to-step causal coupling before executing `step`:
        1) Explicit `params.precondition`: must hold before running `step`; optionally backtracks to re-trigger `prev_step`.
        2) Zero-config implicit target readiness: when `prev_step` is a safe UI trigger and `step`'s own target is not
           yet visible, automatically backtracks to re-trigger `prev_step` so swallowed clicks / two-step drawers self-heal.
        """
        raw_pre = (step.params or {}).get("precondition")
        if raw_pre:
            try:
                pre_cond = ScreenCondition.model_validate(raw_pre)
                if not pre_cond.value.strip():
                    raise ValueError("请填写步骤前置条件")
                timeout_sec = max(0, min(120, int(raw_pre.get("timeout_sec", 8))))
                on_fail = str(raw_pre.get("on_fail") or "retry_prev").strip().lower()
            except (TypeError, ValueError) as exc:
                raise StopRequestedError("步骤前置条件配置无效，请检查步骤属性") from exc

            can_retry_prev = on_fail == "retry_prev" and self._is_safe_predecessor(
                prev_info, settings, guarded, explicit_retry_prev=True
            )
            max_backtracks = max(0, min(5, int(getattr(settings, "step_coupling_retries", 2) or 0))) if can_retry_prev else 0
            interval = 0.45 if pre_cond.kind == "screen_text" else 0.14
            overall_deadline = self._monotonic_fn() + timeout_sec

            for backtrack_idx in range(max_backtracks + 1):
                if backtrack_idx < max_backtracks:
                    round_deadline = min(
                        overall_deadline,
                        self._monotonic_fn() + min(2.2, max(0.4, timeout_sec / max(1, max_backtracks + 1))),
                    )
                else:
                    round_deadline = overall_deadline

                while True:
                    if handle:
                        handle.check_stop()
                    ctx.web.check_access(flush=True, stop_text=settings.web_stop_text)
                    res_state = self._observe_fn(ctx, settings.interruption_rules, pre_cond)
                    if res_state == "blocked":
                        self._check_screen(step, ctx, settings, handle, before=True)  # type: ignore[attr-defined]
                        continue
                    if res_state == "ready":
                        if backtrack_idx > 0:
                            emit_log(
                                f"✓ 回溯重触发上一步后，当前步骤「{step.name}」前置条件已满足",
                                "success",
                                step.id,
                                step.name,
                            )
                        return
                    if self._monotonic_fn() >= round_deadline:
                        break
                    ctx.sleep(min(interval, max(0.05, round_deadline - self._monotonic_fn())))

                if backtrack_idx < max_backtracks and prev_info is not None:
                    prev_step: WorkflowStep = prev_info["step"]
                    emit_log(
                        f"↺ 步骤「{step.name}」前置条件（{pre_cond.kind}: {pre_cond.value[:24]}）未就绪，自动回溯补触发上一步「{prev_step.name}」(第 {backtrack_idx + 1}/{max_backtracks} 次)",
                        "warn",
                        step.id,
                        step.name,
                    )
                    u0 = self._current_web_url(ctx)
                    r_prev = self._execute_step_core(prev_step, ctx, settings, handle, depth, emit_log, workflow_id=workflow_id)  # type: ignore[attr-defined]
                    u1 = self._current_web_url(ctx)
                    prev_info["opened_new_tab"] = bool(isinstance(r_prev, dict) and r_prev.get("opened_new_tab"))
                    prev_info["url_changed"] = bool(u0 and u1 and u1 != u0)
                    if prev_info["opened_new_tab"] or prev_info["url_changed"]:
                        break

            if on_fail == "assist" and handle:
                emit_log(f"步骤「{step.name}」前置条件超时，已暂停等待远程协助确认", "warn", step.id, step.name)
                fake_step = step.model_copy(deep=True)
                fake_step.params = {**(step.params or {}), "completion_check": raw_pre}
                self._check_screen(fake_step, ctx, settings, handle, before=False)  # type: ignore[attr-defined]
                return
            raise RuntimeError(
                f"步骤「{step.name}」前置条件未满足（{pre_cond.kind}: {pre_cond.value}，等待 {timeout_sec}s 超时），已阻止盲目执行"
            )

        # Phase 2: Zero-config implicit causal coupling between safe UI predecessor and current web-targeted step
        if prev_info is not None:
            web = getattr(ctx, "web", None)
            sync_fn = getattr(web, "sync_latest_page", None)
            if callable(sync_fn):
                try:
                    sync_fn()
                except Exception:
                    pass
            prev_page = prev_info.get("page_after")
            cur_page = getattr(web, "_page", None) if web is not None else None
            if prev_page is not None and cur_page is not None and cur_page is not prev_page:
                prev_info["opened_new_tab"] = True
        if not self._is_safe_predecessor(prev_info, settings, guarded):
            return
        ready = self._probe_implicit_target_ready(step, ctx)
        if ready is not False:
            return

        max_backtracks = max(0, min(5, int(getattr(settings, "step_coupling_retries", 2) or 0)))
        wait_window_s = 1.8
        for backtrack_idx in range(max_backtracks + 1):
            poll_end = self._monotonic_fn() + wait_window_s
            while self._monotonic_fn() < poll_end:
                if handle:
                    handle.check_stop()
                ctx.sleep(0.12)
                if self._probe_implicit_target_ready(step, ctx) is not False:
                    if backtrack_idx > 0:
                        emit_log(
                            f"✓ 回溯补触发「{prev_info['step'].name}」后，当前步骤「{step.name}」目标已就绪",
                            "success",
                            step.id,
                            step.name,
                        )
                    return

            if backtrack_idx < max_backtracks and prev_info is not None:
                prev_step = prev_info["step"]
                emit_log(
                    f"↺ 步骤「{step.name}」目标尚未出现，自动回溯补触发上一步「{prev_step.name}」(第 {backtrack_idx + 1}/{max_backtracks} 次)",
                    "warn",
                    step.id,
                    step.name,
                )
                u0 = self._current_web_url(ctx)
                try:
                    r_prev = self._execute_step_core(prev_step, ctx, settings, handle, depth, emit_log, workflow_id=workflow_id)  # type: ignore[attr-defined]
                except (StopRequestedError, SkipRemainingError, TakeoverRecordError, WebAccessRestricted):
                    raise
                except Exception:
                    if self._probe_implicit_target_ready(step, ctx) is True:
                        return
                    return
                u1 = self._current_web_url(ctx)
                prev_info["opened_new_tab"] = bool(isinstance(r_prev, dict) and r_prev.get("opened_new_tab"))
                prev_info["url_changed"] = bool(u0 and u1 and u1 != u0)
                if prev_info["opened_new_tab"] or prev_info["url_changed"]:
                    return
