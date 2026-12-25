"""List iteration, scanning and per-item execution for the `loop_list` step."""
from __future__ import annotations

import ctypes
import random
import time
from typing import TYPE_CHECKING, Any, Callable, Optional

from app.core.list_filter import describe_filter, eval_filter, normalize_filter, split_items
from app.core.readiness import poll_until
from app.core.run_context import (
    SkipRemainingError,
    StopRequestedError,
    TakeoverRecordError,
    _LoopBreakSignal,
    _LoopContinueSignal,
    _restore_loop_scope_after_children,
    _safe_int,
    _sync_loop_frame,
    _wait_hint,
    render_template,
)
from app.core.runtime_display import display_text
from app.core.script_sdk import ExecutionContext
from app.core.vision_engine import VisionEngine as _VE
from app.core.web_engine import WebAccessRestricted
from app.models import WorkflowSettings, WorkflowStep

if TYPE_CHECKING:
    from app.core.runner import ActiveRunHandle
    from app.core.step_executor import StepExecutor


def _screen_bounds() -> tuple[int, int]:
    try:
        u32 = ctypes.windll.user32
        return max(800, int(u32.GetSystemMetrics(0))), max(600, int(u32.GetSystemMetrics(1)))
    except Exception:
        return 1920, 1080


class _ListLoopRunner:
    """Decomposed execution coordinator for web cards, UIA lists, OCR/image lists, and irregular grids."""

    def __init__(
        self,
        runner: StepExecutor,
        step: WorkflowStep,
        p: dict[str, Any],
        ctx: ExecutionContext,
        settings: WorkflowSettings,
        handle: Optional[ActiveRunHandle],
        depth: int,
        log_fn: Callable[..., None],
        workflow_id: str,
        *,
        activate_window: Callable,
        get_cursor_pos: Callable,
    ) -> None:
        self.runner = runner
        self.step = step
        self.p = p
        self.ctx = ctx
        self.settings = settings
        self.handle = handle
        self.depth = depth
        self.log_fn = log_fn
        self.workflow_id = workflow_id
        self.activate_window = activate_window
        self.get_cursor_pos = get_cursor_pos

        self.source_mode = str(p.get("source_mode") or "web_cards").strip()
        self.item_var = str(p.get("item_var") or "card_text").strip() or "card_text"
        self.click_before = bool(p.get("click_before_children", True))
        self.click_inner = str(p.get("click_inner") or "").strip()
        self.after_click_wait_ms = max(0, _safe_int(p.get("after_click_wait_ms"), 600))
        self.smart_click = self.source_mode != "web_cards" and p.get("after_click_mode") == "smart"
        self.first_child = next((s for s in step.children if s.enabled), None)
        self.dedupe = bool(p.get("dedupe", True))
        self.auto_scroll = bool(p.get("auto_scroll", True))
        self.scroll_clicks = int(p.get("scroll_clicks", -6) or -6)
        self.scroll_delta_y = int(p.get("scroll_delta_y", 650) or 650)
        self.scroll_wait_ms = max(200, int(p.get("scroll_wait_ms", 900) or 900))
        raw_max = int(p.get("max_items", 30) if p.get("max_items") not in (None, "") else 30)
        self.cap = 500 if raw_max <= 0 else max(1, min(500, raw_max))
        self.on_item_error = str(p.get("on_item_error") or "continue_item").strip()
        self.return_mode = str(p.get("return_mode") or "none").strip()
        self.region = p.get("region") if isinstance(p.get("region"), dict) else None
        raw_wt = str(p.get("window_title") or "").strip()
        try:
            self.raw_window_hwnd = int(p.get("window_hwnd") or 0)
        except Exception:
            self.raw_window_hwnd = 0
        self.effective_window_title = raw_wt or (
            getattr(ctx, "_last_window_title", "") if self.source_mode != "web_cards" else ""
        )
        self.initial_wait_sec = max(
            0.0,
            min(30.0, float(p.get("initial_wait_sec", 3.5) if p.get("initial_wait_sec") not in (None, "") else 3.5)),
        )
        self.filter_spec = normalize_filter(p.get("filter"))
        self.filter_needs_card_text = any(c["field"] == "card_text" for c in self.filter_spec["conditions"])
        self.tab_index = p.get("tab_index")
        self.tab_match = str(p.get("tab_match") or "").strip()

        self.seen_fps: set[str] = set()
        self.dup_counted: set[str] = set()
        self.filtered_keys: set[str] = set()
        self.processed = 0
        self.skipped_dupes = 0
        self.filtered_out = 0
        self.failed_items = 0
        self.empty_scrolls = 0
        self.active_win_rect: Optional[dict[str, int]] = None
        self.sw_all, self.sh_all = _screen_bounds()

        self._has_prev_loop_idx = "loop_index" in ctx.vars
        self._prev_loop_idx = ctx.vars.get("loop_index")
        self._has_prev_card_idx = "card_index" in ctx.vars
        self._prev_card_idx = ctx.vars.get("card_index")

        if self.filter_spec["enabled"]:
            self.log_fn(f"🔎 循环过滤条件：{describe_filter(self.filter_spec)}", "info", step.id, step.name)

    def _log(self, msg: str, level: str = "info") -> None:
        self.log_fn(msg, level, self.step.id, self.step.name)

    def _check_stop(self) -> None:
        if self.handle:
            self.handle.check_stop()

    def _summary_tail(self) -> str:
        return (
            (f"，条件过滤掉 {self.filtered_out} 项" if self.filtered_out else "")
            + (f"，跳过重复 {self.skipped_dupes} 次" if self.skipped_dupes else "")
            + (f"，异常跳过 {self.failed_items} 项" if self.failed_items else "")
        )

    def _restore_outer_indices(self) -> None:
        if self._has_prev_loop_idx:
            self.ctx.vars["loop_index"] = self._prev_loop_idx
        else:
            self.ctx.vars.pop("loop_index", None)
        if self._has_prev_card_idx:
            self.ctx.vars["card_index"] = self._prev_card_idx
        else:
            self.ctx.vars.pop("card_index", None)

    def _finish(self, message: str) -> dict[str, Any]:
        self._restore_outer_indices()
        self._log(message + self._summary_tail(), "success")
        return {
            "processed": self.processed,
            "filtered_out": self.filtered_out,
            "skipped_duplicates": self.skipped_dupes,
            "failed_items": self.failed_items,
            "source_mode": self.source_mode,
        }

    def _after_desktop_click(self) -> None:
        if not self.smart_click:
            if self.after_click_wait_ms:
                self.ctx.sleep(self.after_click_wait_ms / 1000)
            return
        raw_marker = str(self.step.params.get("ready_text") or "").strip()
        if not raw_marker and self.first_child and (self.first_child.type == "wait" or self.first_child.delay_before_ms > 0):
            return
        marker = render_template(raw_marker, self.ctx.vars, self.ctx.secrets)
        self.runner._execute_smart_wait(
            {
                "ready_text": marker,
                "ready_region": self.p.get("ready_region"),
                "ready_window_title": render_template(self.step.params.get("ready_window_title", ""), self.ctx.vars, self.ctx.secrets),
                "ready_exact": self.p.get("ready_exact", False),
                "max_wait_ms": self.p.get("max_wait_ms", 10000),
            },
            self.after_click_wait_ms,
            self.first_child,
            self.ctx,
            self.log_fn,
            self.step,
        )

    def _run_card_children(self, *, restore_web_page: bool = True) -> None:
        _sync_loop_frame(self.ctx)
        if self.handle:
            self.handle.current_step_id = self.step.id
            self.handle.current_step_name = display_text(self.step.name) or self.step.type
            self.handle.hud_context = f"第 {self.processed + self.failed_items + 1} 项   ·   已完成 {self.processed}   ·   失败 {self.failed_items}"
            self.handle.step_hint = _wait_hint(self.step) if self.smart_click and self.click_before else ""
            self.handle.live_vars = dict(self.ctx.vars)
            self.handle.refresh_hud(reason="waiting" if self.handle.step_hint else "running")
        if self.click_before and self.source_mode != "web_cards":
            self._after_desktop_click()
        if not self.step.children:
            return
        page = getattr(self.ctx.web, "_page", None) if restore_web_page else None
        window = getattr(self.ctx, "_last_window_title", "")
        try:
            with self.ctx.pool.iteration():
                self.runner._run_steps_list(self.step.children, self.ctx, self.settings, self.handle, self.log_fn, self.depth + 1, workflow_id=self.workflow_id)
        finally:
            _restore_loop_scope_after_children(self.ctx, page, window)

    def _scan_list(self, scan: Callable[[], list[dict[str, Any]]]) -> list[dict[str, Any]]:
        deadline = time.perf_counter() + self.initial_wait_sec
        items = scan()
        if items or self.initial_wait_sec <= 0 or (self.processed + self.failed_items and not self.smart_click):
            return items
        items = poll_until(self.ctx, deadline, scan, interval=0.16, max_interval=0.5, initial_delay=0.12) or []
        if not items:
            self._log(f"等待 {self.initial_wait_sec:g}s 后仍未发现列表项，结束本轮遍历", "warn")
        return items

    def _ensure_target_window(self) -> Optional[dict[str, int]]:
        if not self.effective_window_title and not self.raw_window_hwnd:
            return None
        try:
            w = self.activate_window(title_pattern=self.effective_window_title, hwnd=self.raw_window_hwnd or None, timeout_sec=3.0)
            if w and w.get("rect") and w["rect"].get("width", 0) > 20:
                self.active_win_rect = w["rect"]
                self.ctx._last_window_title = self.effective_window_title or str(w.get("title") or "")
                return self.active_win_rect
        except Exception as we:
            raise RuntimeError(f"未能置顶目标窗口「{self.effective_window_title or self.raw_window_hwnd}」：{we}") from we
        return self.active_win_rect

    def _effective_bounds(self) -> Optional[dict[str, int]]:
        if self.region and self.region.get("width", 0) > 0 and self.region.get("height", 0) > 0:
            return self.region
        if self.active_win_rect and self.active_win_rect.get("width", 0) > 0 and self.active_win_rect.get("height", 0) > 0:
            return self.active_win_rect
        return None

    def _make_card_region(self, cx: int, cy: int, slot_top: Optional[int] = None, slot_bot: Optional[int] = None) -> dict[str, int]:
        if self.region and self.region.get("width", 0) > 0 and self.region.get("height", 0) > 0:
            rl, rt = int(self.region["left"]), int(self.region["top"])
            rw, rh = int(self.region["width"]), int(self.region["height"])
            t_y = max(rt, (slot_top - 6) if slot_top is not None else (cy - 48))
            b_y = min(rt + rh, (slot_bot + 6) if slot_bot is not None else (cy + 48))
            return {"left": rl, "top": t_y, "width": max(40, rw), "height": max(32, b_y - t_y)}
        t_y = max(0, (slot_top - 6) if slot_top is not None else (cy - 48))
        b_y = (slot_bot + 6) if slot_bot is not None else (cy + 48)
        return {"left": max(0, cx - 220), "top": t_y, "width": 440, "height": max(32, b_y - t_y)}

    def _push_card_ctx(self, card_dict: dict[str, Any]) -> None:
        reg_c = card_dict.get("region") or {}
        self.ctx.vars["card_x"] = int(card_dict.get("x", 0) or 0)
        self.ctx.vars["card_y"] = int(card_dict.get("y", 0) or 0)
        self.ctx.vars["card_left"] = int(reg_c.get("left", 0) or 0)
        self.ctx.vars["card_top"] = int(reg_c.get("top", 0) or 0)
        self.ctx.vars["card_width"] = int(reg_c.get("width", 0) or 0)
        self.ctx.vars["card_height"] = int(reg_c.get("height", 0) or 0)
        if hasattr(self.ctx, "_card_stack"):
            self.ctx._card_stack.append(card_dict)

    def _pop_card_ctx(self) -> None:
        if hasattr(self.ctx, "_card_stack") and self.ctx._card_stack:
            self.ctx._card_stack.pop()

    def _park_mouse_safe(self, settle_sec: float = 0.12) -> None:
        px, py = 10, max(90, min(self.sh_all - 90, self.sh_all // 2))
        try:
            bounds = self._effective_bounds()
            if bounds:
                rl, rt = int(bounds["left"]), int(bounds["top"])
                rw, rh = int(bounds["width"]), int(bounds["height"])
                if rl >= 24:
                    px, py = max(8, rl - 16), max(40, min(self.sh_all - 40, rt + 16))
                elif rl + rw <= self.sw_all - 24:
                    px, py = min(self.sw_all - 8, rl + rw + 16), max(40, min(self.sh_all - 40, rt + 16))
                else:
                    px, py = max(8, rl + 10), max(40, min(self.sh_all - 40, rt + rh // 2))
            if self.get_cursor_pos() == (px, py):
                return
        except OSError:
            pass
        self.ctx._input_engine.move_to(px, py, human_like=False)
        if settle_sec > 0:
            self.ctx.sleep(settle_sec)

    def _is_in_safe_viewport(self, cx: int, cy: int) -> bool:
        bounds = self._effective_bounds()
        if bounds:
            rt = int(bounds["top"])
            return (rt + 8) <= cy <= (rt + int(bounds["height"]) - 22)
        return 28 <= cy <= (self.sh_all - 48)

    def _scroll_gutter(self, fallback_xy: Optional[tuple[int, int]] = None) -> tuple[Optional[int], Optional[int]]:
        bounds = self._effective_bounds()
        if bounds:
            return int(bounds["left"]) + max(16, int(bounds["width"]) - 24), int(bounds["top"]) + int(bounds["height"]) // 2
        return fallback_xy or (self.sw_all // 2, self.sh_all // 2)

    def _smart_scroll_and_align(self, fallback_xy: Optional[tuple[int, int]] = None) -> bool:
        if self.effective_window_title or self.raw_window_hwnd:
            self._ensure_target_window()
        scan_reg = self.region or None
        before = _VE.capture_region_thumb(region=scan_reg, window_title=self.effective_window_title)
        if before is None:
            raise RuntimeError("无法获取滚动前的列表位置")
        gentle_clicks = self.scroll_clicks if self.p.get("scroll_clicks") not in (None, "") else -4
        sx, sy = self._scroll_gutter(fallback_xy)

        def _do_wheel(x_pos: Optional[int], y_pos: Optional[int]) -> float:
            self.ctx._input_engine.scroll(clicks=gentle_clicks, x=x_pos, y=y_pos)
            self._park_mouse_safe(settle_sec=0.14)
            deadline = time.perf_counter() + self.scroll_wait_ms / 1000
            previous = before
            stable = 0

            def moved_and_settled() -> bool:
                nonlocal stable, previous
                current = _VE.capture_region_thumb(region=scan_reg, window_title=self.effective_window_title)
                if current is None:
                    raise RuntimeError("滚动后无法确认列表位置")
                moved = _VE.thumb_diff_ratio(before, current) >= 0.008
                quiet = _VE.thumb_diff_ratio(previous, current) < 0.005
                previous = current
                stable = stable + 1 if moved and quiet else 0
                return stable >= 2

            settled = poll_until(self.ctx, deadline, moved_and_settled, interval=0.05, max_interval=0.12)
            movement = _VE.thumb_diff_ratio(before, previous)
            if not settled and movement >= 0.008:
                raise TimeoutError("列表仍在滚动，请增加滚动等待上限")
            return movement

        moved_ratio = _do_wheel(sx, sy)
        if moved_ratio < 0.008 and fallback_xy and (sx, sy) != fallback_xy:
            moved_ratio = _do_wheel(fallback_xy[0], fallback_xy[1])
        return moved_ratio >= 0.008

    def _run_desktop_card(self, x: int, y: int, failure: str) -> bool:
        try:
            if self.click_before:
                self.ctx._input_engine.click(x, y)
            self._run_card_children()
        except _LoopContinueSignal:
            pass
        except _LoopBreakSignal:
            self.processed += 1
            return True
        except (StopRequestedError, SkipRemainingError, TakeoverRecordError, WebAccessRestricted, ValueError):
            raise
        except Exception as item_err:
            if self.on_item_error != "continue_item":
                raise
            self.failed_items += 1
            self._log(f"⚠ 第 {self.ctx.vars['card_index']} {failure}：{item_err}", "warn")
            return False
        finally:
            self._pop_card_ctx()
        self.processed += 1
        return False

    def _record_filtered(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        passed, rejected = split_items(items, self.filter_spec)
        for it in rejected:
            fk = it["fingerprint"]
            if fk not in self.filtered_keys:
                self.filtered_keys.add(fk)
                self.filtered_out += 1
        return passed

    # ---- Mode 1: Web Similar DOM Cards ----
    @staticmethod
    def _card_ledger_key(it: dict[str, Any]) -> str:
        for k in ("did", "href", "fingerprint"):
            v = str(it.get(k) or "").strip()
            if v:
                return v[:180]
        return ""

    def _in_dedupe_ledger(self, pool: str, field: str, it: dict[str, Any]) -> bool:
        if not pool:
            return False
        lkey = self._card_ledger_key(it)
        if not lkey:
            return False
        try:
            return bool(self.ctx.pool.find(pool, field, lkey, op="eq"))
        except Exception:
            return False

    def _resolve_web_target(self, selector: str, t: dict[str, Any]) -> Optional[dict[str, Any]]:
        fresh = self.ctx.web.query_list_items(selector)
        if not fresh:
            return None
        for it in fresh:
            if t.get("uid") and it.get("uid") == t.get("uid"):
                return it
        for it in fresh:
            if it["fingerprint"] == t["fingerprint"]:
                return it
        idx = int(t.get("index", -1))
        if 0 <= idx < len(fresh) and fresh[idx]["fingerprint"] == t["fingerprint"]:
            return fresh[idx]
        return None

    def _return_to_list(self, list_page: Any, selector: str, mode: str, known_pages: Optional[set[Any]] = None, list_url_before: str = "") -> None:
        if mode not in ("close_new_tab", "browser_back", "auto"):
            return
        will_back = mode == "browser_back"
        if mode == "auto" and list_page is not None and list_url_before:
            try:
                cur_u = list_page.url
                will_back = bool(isinstance(cur_u, str) and cur_u and cur_u != list_url_before)
            except Exception:
                will_back = False
        if will_back:
            self.runner._reserve_web_action(self.ctx, self.settings)
        ret = self.ctx.web.return_to_list_page(list_page, return_mode=mode, known_pages=known_pages, list_url_before=list_url_before)
        if (ret or {}).get("went_back") or (ret or {}).get("dismissed_modal") or mode == "browser_back":
            deadline = time.perf_counter() + 2.0
            poll_until(self.ctx, deadline, lambda: self.ctx.web.query_list_items(selector), interval=0.14, max_interval=0.32)
        else:
            self.ctx.sleep(0.20)

    def _pick_web_target(self, passed: list[dict[str, Any]], epoch: int, nodupe_keys: set[str], dedupe_pool: str, dedupe_field: str) -> tuple[Optional[dict[str, Any]], int]:
        ledger_skips = 0
        for it in passed:
            fp = it["fingerprint"]
            if self.dedupe:
                if fp in self.seen_fps:
                    if fp not in self.dup_counted:
                        self.dup_counted.add(fp)
                        self.skipped_dupes += 1
                    continue
                if self._in_dedupe_ledger(dedupe_pool, dedupe_field, it):
                    self.seen_fps.add(fp)
                    ledger_skips += 1
                    continue
                return it, ledger_skips
            key = f"{epoch}:{it['index']}:{fp}"
            if key in nodupe_keys:
                continue
            if self._in_dedupe_ledger(dedupe_pool, dedupe_field, it):
                nodupe_keys.add(key)
                ledger_skips += 1
                continue
            nodupe_keys.add(key)
            return it, ledger_skips
        return None, ledger_skips

    def _run_web_cards(self) -> dict[str, Any]:
        selector = str(self.p.get("selector") or "").strip()
        if not selector:
            raise ValueError("请先在右侧属性栏拾取或填写网页同类卡片选择器")
        if self.tab_index is not None or self.tab_match:
            try:
                tab = self.ctx.web.resolve_target_page(tab_index=self.tab_index, tab_match=self.tab_match)
                self._log(f"🎯 已定位目标标签页：#{tab.get('index')} {str(tab.get('title') or '')[:30]}")
            except WebAccessRestricted:
                raise
            except Exception as te:
                self._log(f"⚠ 未能定位目标标签页：{te}", "warn")
        list_page = self.ctx.web._ensure_page()
        epoch = 0
        nodupe_keys: set[str] = set()
        dedupe_pool = str(self.p.get("dedupe_pool") or "").strip()
        dedupe_field = str(self.p.get("dedupe_field") or "item_key").strip() or "item_key"
        save_snapshot_to = str(self.p.get("save_snapshot_to") or "").strip()
        max_empty_scrolls = 5 if self.filter_spec["enabled"] else 2
        skipped_ledger = 0

        while self.processed + self.failed_items < self.cap:
            self._check_stop()
            if list_page and not list_page.is_closed():
                self.ctx.web._page = list_page
                try:
                    list_page.bring_to_front()
                except Exception:
                    pass
            self.ctx.web.park_mouse_neutral()
            items = self._scan_list(lambda: self.ctx.web.query_list_items(selector))
            if not items:
                if self.processed == 0 and self.failed_items == 0:
                    self.ctx.vars["last_list_empty"] = True
                    self.ctx.vars["last_list_count"] = 0
                    self._log("📭 当前搜索/列表为空数据（0 条匹配），已跳过无效滚动与重复查询")
                break
            passed = self._record_filtered(items)
            if self.filter_spec["enabled"] and (self.processed + self.failed_items == 0 or self.empty_scrolls > 0):
                self._log(f"🔍 卡片筛选（{describe_filter(self.filter_spec)}）：本屏扫描 {len(items)} 项，命中 {len(passed)} 项，过滤 {len(items) - len(passed)} 项")
            target, l_skip = self._pick_web_target(passed, epoch, nodupe_keys, dedupe_pool, dedupe_field)
            skipped_ledger += l_skip
            if target is None:
                if self.auto_scroll and self.empty_scrolls < max_empty_scrolls:
                    self.empty_scrolls += 1
                    epoch += 1
                    self._log(f"当前屏卡片已全部处理，对齐滚动加载更多（第 {self.empty_scrolls}/{max_empty_scrolls} 次）...")
                    self.runner._reserve_web_action(self.ctx, self.settings)
                    moved = self.ctx.web.scroll_list_aligned(selector=selector, delta_y=self.scroll_delta_y)
                    wait_s = self.scroll_wait_ms / 1000.0
                    if getattr(self.ctx.web, "human_level", "off") != "off":
                        wait_s *= random.uniform(0.92, 1.18)
                    self.ctx.sleep(wait_s)
                    if not moved:
                        break
                    continue
                break

            self.empty_scrolls = 0
            self.seen_fps.add(target["fingerprint"])
            card_label = target["text"][:32] or f"#{target['index'] + 1}"
            had_wait = bool(self.click_before and self.settings.web_action_interval_ms > 0)
            if self.click_before:
                self.runner._reserve_web_action(self.ctx, self.settings)
            live = self._resolve_web_target(selector, target) if had_wait else target
            if live is None:
                self.failed_items += 1
                self._log(f"⚠ 卡片已从列表中消失或内容已变化，自动跳过：{card_label}", "warn")
                continue

            if self._execute_single_web_card(list_page, selector, live, card_label, dedupe_pool, dedupe_field, save_snapshot_to):
                break

        self.ctx.vars["last_list_empty"] = self.processed == 0 and self.failed_items == 0 and skipped_ledger == 0
        self.ctx.vars["last_list_count"] = self.processed
        ledger_note = f"，跨日台账已跳过 {skipped_ledger} 项" if skipped_ledger else ""
        res_out = self._finish(f"✓ 网页卡片循环完成：共处理 {self.processed} 张{ledger_note}")
        if skipped_ledger:
            res_out["skipped_ledger"] = skipped_ledger
        return res_out

    def _execute_single_web_card(self, list_page: Any, selector: str, live: dict[str, Any], card_label: str, dedupe_pool: str, dedupe_field: str, save_snapshot_to: str) -> bool:
        self.ctx.vars["loop_index"] = self.processed + self.failed_items
        self.ctx.vars["card_index"] = self.processed + self.failed_items + 1
        self.ctx.vars[self.item_var] = live["text"]
        self.ctx.vars["item_index"] = self.processed + self.failed_items + 1
        self.ctx.vars["item_href"] = live.get("href", "")
        self.ctx.vars["item_id"] = live.get("did", "")
        self.ctx.vars["item_attrs"] = live.get("attrs", {})
        self._log(f"▶ 开始处理第 {self.ctx.vars['card_index']} 张网页卡片：{card_label}")

        card_rect = {k: int(live.get(k, 0) or 0) for k in ("left", "top", "width", "height")}
        self._push_card_ctx({
            "x": card_rect["left"] + card_rect["width"] // 2,
            "y": card_rect["top"] + card_rect["height"] // 2,
            "region": card_rect if card_rect["width"] > 0 else None,
            "selector": selector,
            "index": live.get("dom_index", live["index"]),
            "uid": live.get("uid", ""),
            "text": live["text"],
            "href": live.get("href", ""),
            "id": live.get("did", ""),
            "attrs": live.get("attrs", {}),
        })
        known_pages_before: Optional[set[Any]] = None
        if getattr(self.ctx.web, "_context", None) is not None:
            try:
                known_pages_before = set(self.ctx.web._context.pages)
            except Exception:
                pass
        list_url_before = ""
        if list_page is not None:
            try:
                u0 = list_page.url
                list_url_before = u0 if isinstance(u0, str) else ""
            except Exception:
                pass
        pre_win = getattr(self.ctx, "_last_window_title", "")
        break_requested = False
        ledger_recorded = False
        self.ctx.vars["_card_human_reviewed"] = False
        self.ctx.vars["_card_human_decision"] = ""

        def _record_ledger(status_label: str) -> None:
            nonlocal ledger_recorded
            if ledger_recorded or not dedupe_pool:
                return
            lkey = self._card_ledger_key(live)
            if not lkey:
                return
            ledger_recorded = True
            try:
                self.ctx.pool.push(dedupe_pool, {dedupe_field: lkey, "title": card_label, "href": str(live.get("href") or "")[:180], "status": status_label})
            except Exception as ledger_err:
                self._log(f"⚠ 写入去重台账「{dedupe_pool}」失败：{ledger_err}", "warn")

        try:
            if self.click_before:
                self.ctx.web.click_nth(selector, live.get("dom_index", live["index"]), uid=live.get("uid", ""), inner=self.click_inner)
                if self.after_click_wait_ms > 0:
                    self.ctx.sleep(self.after_click_wait_ms / 1000.0)
                try:
                    self.ctx.web.wait_for_settled(self.ctx.web._ensure_page(), timeout_ms=2000)
                except Exception:
                    pass
                self.ctx.web.check_access(flush=True, stop_text=self.settings.web_stop_text)
                if save_snapshot_to:
                    try:
                        from app.config import APPROVALS_DIR
                        snap_name = f"card_{int(time.time() * 1000)}.png"
                        APPROVALS_DIR.mkdir(parents=True, exist_ok=True)
                        self.ctx.web._ensure_page().screenshot(path=str(APPROVALS_DIR / snap_name))
                        self.ctx.vars[save_snapshot_to] = snap_name
                    except Exception:
                        self.ctx.vars[save_snapshot_to] = ""
            else:
                fresh_r = self.ctx.web.center_nth(selector, live.get("dom_index", live["index"]), uid=live.get("uid", ""))
                if fresh_r and fresh_r.get("width", 0) > 0:
                    self.ctx.vars["card_x"] = fresh_r["left"] + fresh_r["width"] // 2
                    self.ctx.vars["card_y"] = fresh_r["top"] + fresh_r["height"] // 2
                    if hasattr(self.ctx, "_card_stack") and self.ctx._card_stack:
                        self.ctx._card_stack[-1].update(x=self.ctx.vars["card_x"], y=self.ctx.vars["card_y"], region=fresh_r)
            self._run_card_children(restore_web_page=False)
            self._return_to_list(list_page, selector, self.return_mode, known_pages_before, list_url_before)
            _record_ledger(str(self.ctx.vars.get("_card_human_decision") or "已处理"))
            self.processed += 1
        except _LoopContinueSignal:
            _record_ledger(str(self.ctx.vars.get("_card_human_decision") or "已跳过"))
            self.processed += 1
            self._return_to_list(list_page, selector, self.return_mode, known_pages_before, list_url_before)
        except _LoopBreakSignal:
            if self.ctx.vars.get("_card_human_reviewed"):
                _record_ledger(str(self.ctx.vars.get("_card_human_decision") or "已审批"))
            self.processed += 1
            break_requested = True
            self._return_to_list(list_page, selector, self.return_mode, known_pages_before, list_url_before)
        except (StopRequestedError, SkipRemainingError, TakeoverRecordError, WebAccessRestricted, ValueError):
            if self.ctx.vars.get("_card_human_reviewed"):
                _record_ledger(str(self.ctx.vars.get("_card_human_decision") or "已审批"))
            raise
        except Exception as item_err:
            if self.ctx.vars.get("_card_human_reviewed"):
                _record_ledger(str(self.ctx.vars.get("_card_human_decision") or "已审批"))
            self.ctx.web.check_access(stop_text=self.settings.web_stop_text)
            if self.on_item_error != "continue_item":
                raise
            self.failed_items += 1
            self._log(f"⚠ 第 {self.ctx.vars['card_index']} 张卡片处理异常，已自动跳过继续下一张：{item_err}", "warn")
            has_extra_tab = bool(self.ctx.web._page and list_page and self.ctx.web._page != list_page)
            if not has_extra_tab and known_pages_before is not None and getattr(self.ctx.web, "_context", None) is not None:
                try:
                    has_extra_tab = any(pg is not list_page and pg not in known_pages_before for pg in self.ctx.web._context.pages)
                except Exception:
                    pass
            eff_ret = self.return_mode
            if eff_ret == "none" and has_extra_tab:
                eff_ret = "auto" if list_url_before else "close_new_tab"
            elif eff_ret == "close_new_tab" and list_url_before:
                eff_ret = "auto"
            self._return_to_list(list_page, selector, eff_ret, known_pages_before, list_url_before)
        finally:
            self._pop_card_ctx()
            _restore_loop_scope_after_children(self.ctx, list_page, pre_win)
        return break_requested

    # ---- Mode 1.5: Windows UIA List Items ----
    def _run_uia_items(self) -> dict[str, Any]:
        p = self.p
        uia_ctrl_type = str(p.get("uia_control_type") or "ListItemControl,DataItemControl,TreeItemControl").strip()
        ox, oy = int(p.get("offset_x", 0) or 0), int(p.get("offset_y", 0) or 0)
        last_hit_xy: Optional[tuple[int, int]] = None
        page_cursor = 0

        def _scan() -> list[dict[str, Any]]:
            return self.ctx.uia.find_list_items(
                window_title=self.effective_window_title,
                control_type=uia_ctrl_type,
                control_name=str(p.get("uia_control_name") or "").strip(),
                region=self.region,
                class_name=str(p.get("uia_class_name") or "").strip(),
                automation_id=str(p.get("uia_automation_id") or "").strip(),
                container=p.get("uia_container") if isinstance(p.get("uia_container"), dict) else None,
                size=p.get("uia_size") if isinstance(p.get("uia_size"), dict) else None,
                actionable=self.click_before,
            )

        while self.processed + self.failed_items < self.cap:
            self._check_stop()
            if self.effective_window_title or self.raw_window_hwnd:
                self._ensure_target_window()
            self._park_mouse_safe(settle_sec=0.1)
            uia_hits = self._scan_list(_scan)
            if not uia_hits:
                break
            passed = self._record_filtered(uia_hits)
            picked: Optional[dict[str, Any]] = None
            clipped = False
            if self.dedupe:
                for h in passed:
                    if not self._is_in_safe_viewport(int(h["cx"]), int(h["cy"])):
                        clipped = True
                        continue
                    fp = h["fingerprint"]
                    if _VE.is_fingerprint_seen(fp, self.seen_fps):
                        if fp not in self.dup_counted:
                            self.dup_counted.add(fp)
                            self.skipped_dupes += 1
                        continue
                    picked = h
                    break
            else:
                safe_hits = [h for h in passed if self._is_in_safe_viewport(int(h["cx"]), int(h["cy"]))]
                if page_cursor < len(safe_hits):
                    picked = safe_hits[page_cursor]
                    page_cursor += 1
                elif len(safe_hits) < len(uia_hits):
                    clipped = True

            if picked is None:
                if self.auto_scroll and self.empty_scrolls < 2 and (self.processed > 0 or uia_hits):
                    self.empty_scrolls += 1
                    page_cursor = 0
                    self._log("底部有半截控件项，微调滚屏对齐..." if clipped else f"当前屏桌面列表项已处理完，对齐滚屏加载更多（第 {self.empty_scrolls}/2 次）...")
                    if not self._smart_scroll_and_align(last_hit_xy):
                        self._log("已检测到窗口列表触底（画面无位移），自动结束循环")
                        break
                    continue
                break

            self.empty_scrolls = 0
            self.seen_fps.add(picked["fingerprint"])
            last_hit_xy = (int(picked["cx"]), int(picked["cy"]))
            text = picked.get("text") or picked.get("name") or ""
            self.ctx.vars.update(
                loop_index=self.processed + self.failed_items,
                card_index=self.processed + self.failed_items + 1,
                item_index=self.processed + self.failed_items + 1,
                item_name=picked.get("name") or "",
                item_automation_id=picked.get("automation_id") or "",
                item_control_type=picked.get("control_type") or "",
                item_class_name=picked.get("class_name") or "",
            )
            self.ctx.vars[self.item_var] = text
            self._log(f"▶ 开始处理第 {self.ctx.vars['card_index']} 项桌面列表控件：{str(text)[:32]}")
            self._push_card_ctx({
                "x": last_hit_xy[0], "y": last_hit_xy[1], "region": picked["rect"], "text": str(text),
                "name": picked.get("name") or "", "automation_id": picked.get("automation_id") or "",
                "control_type": picked.get("control_type") or "", "class_name": picked.get("class_name") or "",
            })
            if self._run_desktop_card(last_hit_xy[0] + ox, last_hit_xy[1] + oy, "项桌面控件执行失败，已跳过继续下一项"):
                break
        return self._finish(f"✓ 桌面控件列表循环完成：共处理 {self.processed} 项")

    # ---- Mode 2 & 3: Screen OCR / OpenCV Image Items ----
    def _run_visual_items(self) -> dict[str, Any]:
        p = self.p
        query = str(p.get("query") or "").strip()
        template = str(p.get("template") or "").strip()
        if self.source_mode == "ocr_items" and not query:
            raise ValueError("请填写每张卡片入口按钮上的文字（如「立即沟通」）")
        if self.source_mode == "image_items" and not template:
            raise ValueError("请框选每张卡片上的特征图标/按钮模板")
        confidence = float(p.get("confidence", 0.82) or 0.82)
        exact = bool(p.get("exact", False))
        ox, oy = int(p.get("offset_x", 0) or 0), int(p.get("offset_y", 0) or 0)
        last_hit_xy: Optional[tuple[int, int]] = None
        page_cursor = 0

        def _scan() -> list[dict[str, Any]]:
            if self.source_mode == "ocr_items":
                return self.ctx.vision.find_all_texts(query=query, region=self.region, window_title=self.effective_window_title, exact=exact)
            return self.ctx.vision.find_image(template=template, confidence=confidence, region=self.region, window_title=self.effective_window_title, find_all=True) or []

        while self.processed + self.failed_items < self.cap:
            self._check_stop()
            if self.effective_window_title or self.raw_window_hwnd:
                self._ensure_target_window()
            self._park_mouse_safe(settle_sec=0.12)
            hits = self._scan_list(_scan)
            if not hits:
                break
            picked: Optional[tuple[dict[str, Any], str, str]] = None
            clipped = False
            eligible: list[tuple[dict[str, Any], str, str]] = []
            for i_h, h in enumerate(hits):
                if not self._is_in_safe_viewport(int(h["cx"]), int(h["cy"])):
                    clipped = True
                    continue
                if self.dedupe or self.filter_needs_card_text:
                    summary, fp = self.ctx.vision.card_fingerprint(h["cx"], h["cy"], region=self.region)
                else:
                    summary, fp = str(h.get("text") or ""), f"nodup_{h['cx']}_{h['cy']}"
                ok, _ = eval_filter(self.filter_spec, {"index": i_h, "text": str(h.get("text") or ""), "card_text": summary}, fallback_index=i_h)
                if not ok:
                    if fp not in self.filtered_keys:
                        self.filtered_keys.add(fp)
                        self.filtered_out += 1
                    continue
                if self.dedupe:
                    if _VE.is_fingerprint_seen(fp, self.seen_fps):
                        if fp not in self.dup_counted:
                            self.dup_counted.add(fp)
                            self.skipped_dupes += 1
                        continue
                    picked = (h, summary, fp)
                    break
                eligible.append((h, summary, fp))

            if not self.dedupe and picked is None:
                if page_cursor < len(eligible):
                    picked = eligible[page_cursor]
                    page_cursor += 1
                elif len(eligible) < len(hits):
                    clipped = True

            if picked is None:
                if self.auto_scroll and self.empty_scrolls < 2:
                    self.empty_scrolls += 1
                    page_cursor = 0
                    self._log("底部有半截卡片，微调滚屏对齐..." if clipped else f"当前屏列表已处理完，对齐滚屏加载更多（第 {self.empty_scrolls}/2 次）...")
                    if not self._smart_scroll_and_align(last_hit_xy):
                        self._log("已检测到滚动条触底（画面无位移），自动结束循环")
                        break
                    continue
                break

            hit, summary, fp = picked
            self.empty_scrolls = 0
            self.seen_fps.add(fp)
            last_hit_xy = (int(hit["cx"]), int(hit["cy"]))
            self.ctx.vars.update(
                loop_index=self.processed + self.failed_items,
                card_index=self.processed + self.failed_items + 1,
                item_index=self.processed + self.failed_items + 1,
                item_text=str(hit.get("text") or ""),
            )
            self.ctx.vars[self.item_var] = summary or str(hit.get("text") or "")
            self._log(f"▶ 开始处理第 {self.ctx.vars['card_index']} 张屏幕卡片 ({hit['cx']},{hit['cy']}) {summary[:28]}")
            self._push_card_ctx({"x": last_hit_xy[0], "y": last_hit_xy[1], "region": self._make_card_region(*last_hit_xy), "text": summary})
            if self._run_desktop_card(last_hit_xy[0] + ox, last_hit_xy[1] + oy, "张卡片执行失败，已跳过继续下一张"):
                break
        return self._finish(f"✓ 屏幕列表循环完成：共处理 {self.processed} 张")

    # ---- Mode 4: Adaptive Irregular-Card / Two-Point Grid ----
    def _run_grid_step(self) -> dict[str, Any]:
        p = self.p
        start_x, start_y = int(p.get("start_x", 0) or 0), int(p.get("start_y", 0) or 0)
        step_x, step_y = int(p.get("step_x", 0) or 0), int(p.get("step_y", 90) or 0)
        per_page = max(1, int(p.get("count", 6) or 6))
        is_vertical_list = abs(step_x) <= 20 and abs(step_y) >= 24
        page_no = 0
        last_xy = (start_x, start_y)

        while self.processed + self.failed_items < self.cap:
            self._check_stop()
            if self.effective_window_title or self.raw_window_hwnd:
                self._ensure_target_window()
            self._park_mouse_safe(settle_sec=0.12)
            candidate_slots: list[dict[str, Any]] = []
            if is_vertical_list:
                try:
                    detected = self.ctx.vision.detect_irregular_card_slots(
                        start_x=start_x, start_y=start_y, approx_step_y=abs(step_y),
                        region=self.region, window_title=self.effective_window_title,
                    )
                    if len(detected) >= 2:
                        candidate_slots = detected
                except (StopRequestedError, TakeoverRecordError):
                    raise
                except Exception:
                    candidate_slots = []
            if not candidate_slots:
                for slot_i in range(per_page):
                    tx, ty = start_x + step_x * slot_i, start_y + step_y * slot_i
                    if self.region and self.region.get("width", 0) > 0 and self.region.get("height", 0) > 0:
                        if not (self.region["left"] <= tx <= self.region["left"] + self.region["width"] and self.region["top"] <= ty <= self.region["top"] + self.region["height"]):
                            break
                    candidate_slots.append({"cx": tx, "cy": ty, "text": ""})

            picked_slot: Optional[tuple[int, int, str, str, Optional[int], Optional[int]]] = None
            for i_s, sl in enumerate(candidate_slots):
                tx, ty = int(sl["cx"]), int(sl["cy"])
                if not self._is_in_safe_viewport(tx, ty):
                    continue
                if self.dedupe:
                    summary, fp = self.ctx.vision.card_fingerprint(tx, ty, region=self.region)
                    if not summary and sl.get("text"):
                        summary = str(sl["text"])[:120]
                        fp = summary[:90].lower()
                else:
                    summary = str(sl.get("text") or "")
                    fp = f"grid_{page_no}_{tx}_{ty}"
                    if fp in self.seen_fps:
                        continue
                ok, _ = eval_filter(self.filter_spec, {"index": i_s, "text": str(sl.get("text") or ""), "card_text": summary}, fallback_index=i_s)
                if not ok:
                    if fp not in self.filtered_keys:
                        self.filtered_keys.add(fp)
                        self.filtered_out += 1
                    continue
                if self.dedupe and _VE.is_fingerprint_seen(fp, self.seen_fps):
                    if fp not in self.dup_counted:
                        self.dup_counted.add(fp)
                        self.skipped_dupes += 1
                    continue
                picked_slot = (tx, ty, summary, fp, sl.get("top"), sl.get("bottom"))
                break

            if picked_slot is None:
                page_no += 1
                if not self.auto_scroll or self.processed >= self.cap:
                    break
                self.empty_scrolls += 1
                if self.empty_scrolls > 2:
                    break
                self._log(f"当前屏卡片已处理完，对齐滚屏加载后续卡片（第 {self.empty_scrolls}/2 次）...")
                if not self._smart_scroll_and_align(last_xy):
                    self._log("已检测到滚动条触底（画面无位移），自动结束循环")
                    break
                continue

            tx, ty, summary, fp, sl_top, sl_bot = picked_slot
            self.empty_scrolls = 0
            self.seen_fps.add(fp)
            last_xy = (tx, ty)
            self.ctx.vars.update(
                loop_index=self.processed + self.failed_items,
                card_index=self.processed + self.failed_items + 1,
                item_index=self.processed + self.failed_items + 1,
            )
            self.ctx.vars[self.item_var] = summary
            self._log(f"▶ 智能定位处理第 {self.ctx.vars['card_index']} 张卡片 ({tx},{ty}) {summary[:26]}")
            self._push_card_ctx({"x": tx, "y": ty, "region": self._make_card_region(tx, ty, slot_top=sl_top, slot_bot=sl_bot), "text": summary})
            if self._run_desktop_card(tx, ty, "张卡片异常已跳过"):
                break
        return self._finish(f"✓ 自适应卡片循环完成：共处理 {self.processed} 张")

    def run(self) -> dict[str, Any]:
        if self.source_mode == "web_cards":
            return self._run_web_cards()
        if self.source_mode == "uia_items":
            return self._run_uia_items()
        if self.source_mode in ("ocr_items", "image_items"):
            return self._run_visual_items()
        return self._run_grid_step()


def execute_list_items(
    runner: StepExecutor,
    step: WorkflowStep,
    p: dict[str, Any],
    ctx: ExecutionContext,
    settings: WorkflowSettings,
    handle: Optional[ActiveRunHandle],
    depth: int,
    log_fn: Callable[..., None],
    workflow_id: str,
    *,
    activate_window: Callable,
    get_cursor_pos: Callable,
) -> dict[str, Any]:
    """Iterate web or desktop items in the variable scope established by WorkflowRunner."""
    return _ListLoopRunner(
        runner, step, p, ctx, settings, handle, depth, log_fn, workflow_id,
        activate_window=activate_window, get_cursor_pos=get_cursor_pos,
    ).run()
