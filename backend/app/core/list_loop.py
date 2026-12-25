"""List iteration, scanning and per-item execution for the loop_list step."""
from __future__ import annotations

import random
import time
from typing import TYPE_CHECKING, Any, Callable, Optional

from app.core.list_filter import describe_filter, eval_filter, normalize_filter, split_items
from app.core.readiness import poll_until
from app.core.run_context import (
    SkipRemainingError, StopRequestedError, TakeoverRecordError, _LoopBreakSignal,
    _LoopContinueSignal, _restore_loop_scope_after_children, _safe_int, _sync_loop_frame,
    _wait_hint, render_template,
)
from app.core.runtime_display import display_text
from app.core.script_sdk import ExecutionContext
from app.core.web_engine import WebAccessRestricted
from app.models import WorkflowSettings, WorkflowStep

if TYPE_CHECKING:
    from app.core.runner import ActiveRunHandle
    from app.core.step_executor import StepExecutor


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
    source_mode = str(p.get("source_mode") or "web_cards").strip()
    item_var = str(p.get("item_var") or "card_text").strip() or "card_text"
    click_before = bool(p.get("click_before_children", True))
    # 循环项内部的点击目标（如表格行里的「修改」按钮）；为空表示直接点循环项本身
    click_inner = str(p.get("click_inner") or "").strip()
    after_click_wait_ms = max(0, _safe_int(p.get("after_click_wait_ms"), 600))
    smart_click = source_mode != "web_cards" and p.get("after_click_mode") == "smart"
    first_child = next((s for s in step.children if s.enabled), None)
    dedupe = bool(p.get("dedupe", True))
    auto_scroll = bool(p.get("auto_scroll", True))
    scroll_clicks = int(p.get("scroll_clicks", -6) or -6)
    scroll_delta_y = int(p.get("scroll_delta_y", 650) or 650)
    scroll_wait_ms = max(200, int(p.get("scroll_wait_ms", 900) or 900))
    raw_max = int(p.get("max_items", 30) if p.get("max_items") not in (None, "") else 30)
    cap = 500 if raw_max <= 0 else max(1, min(500, raw_max))
    on_item_error = str(p.get("on_item_error") or "continue_item").strip()
    return_mode = str(p.get("return_mode") or "none").strip()
    region = p.get("region") if isinstance(p.get("region"), dict) else None
    raw_window_title = str(p.get("window_title") or "").strip()
    try:
        raw_window_hwnd = int(p.get("window_hwnd") or 0)
    except Exception:
        raw_window_hwnd = 0
    effective_window_title = raw_window_title or (
        getattr(ctx, "_last_window_title", "") if source_mode != "web_cards" else ""
    )
    initial_wait_sec = max(0.0, min(30.0, float(p.get("initial_wait_sec", 3.5) if p.get("initial_wait_sec") not in (None, "") else 3.5)))

    # Filter: only items matching ALL/ANY conditions enter the loop (empty filter = every item).
    filter_spec = normalize_filter(p.get("filter"))
    filter_needs_card_text = any(c["field"] == "card_text" for c in filter_spec["conditions"])
    tab_index = p.get("tab_index")
    tab_match = str(p.get("tab_match") or "").strip()

    seen_fps: set[str] = set()
    dup_counted: set[str] = set()
    filtered_keys: set[str] = set()
    processed = 0
    skipped_dupes = 0
    filtered_out = 0
    failed_items = 0
    empty_scrolls = 0
    active_win_rect: Optional[dict[str, int]] = None

    def _run_card_children(*, restore_web_page: bool = True) -> None:
        _sync_loop_frame(ctx)
        if handle:
            handle.current_step_id = step.id
            handle.current_step_name = display_text(step.name) or step.type
            handle.hud_context = f"第 {processed + failed_items + 1} 项   ·   已完成 {processed}   ·   失败 {failed_items}"
            handle.step_hint = _wait_hint(step) if smart_click and click_before else ""
            handle.live_vars = dict(ctx.vars)
            handle.refresh_hud(reason="waiting" if handle.step_hint else "running")
        if click_before and source_mode != "web_cards":
            _after_desktop_click()
        if not step.children:
            return
        page = getattr(ctx.web, "_page", None) if restore_web_page else None
        window = getattr(ctx, "_last_window_title", "")
        try:
            with ctx.pool.iteration():
                runner._run_steps_list(step.children, ctx, settings, handle, log_fn, depth + 1, workflow_id=workflow_id)
        finally:
            _restore_loop_scope_after_children(ctx, page, window)

    def _after_desktop_click() -> None:
        if not smart_click:
            if after_click_wait_ms:
                ctx.sleep(after_click_wait_ms / 1000)
            return
        raw_marker = str(step.params.get("ready_text") or "").strip()
        if not raw_marker and first_child and (first_child.type == "wait" or first_child.delay_before_ms > 0):
            return  # The user has already specified how to wait.
        marker = render_template(raw_marker, ctx.vars, ctx.secrets)
        runner._execute_smart_wait({
            "ready_text": marker, "ready_region": p.get("ready_region"),
            "ready_window_title": render_template(step.params.get("ready_window_title", ""), ctx.vars, ctx.secrets),
            "ready_exact": p.get("ready_exact", False),
            "max_wait_ms": p.get("max_wait_ms", 10000),
        }, after_click_wait_ms, first_child, ctx, log_fn, step)

    def _scan_list(scan: Callable[[], list[dict[str, Any]]]) -> list[dict[str, Any]]:
        # A list may disappear briefly when returning from a detail view.
        deadline = time.perf_counter() + initial_wait_sec
        items = scan()
        if items or initial_wait_sec <= 0 or (processed + failed_items and not smart_click):
            return items
        items = poll_until(ctx, deadline, scan, interval=0.16, max_interval=0.5,
                           initial_delay=0.12) or []
        if not items:
            log_fn(f"等待 {initial_wait_sec:g}s 后仍未发现列表项，结束本轮遍历", "warn", step.id, step.name)
        return items

    if filter_spec["enabled"]:
        log_fn(f"🔎 循环过滤条件：{describe_filter(filter_spec)}", "info", step.id, step.name)

    def _summary_tail() -> str:
        return (
            (f"，条件过滤掉 {filtered_out} 项" if filtered_out else "")
            + (f"，跳过重复 {skipped_dupes} 次" if skipped_dupes else "")
            + (f"，异常跳过 {failed_items} 项" if failed_items else "")
        )

    has_prev_loop_idx = "loop_index" in ctx.vars
    prev_loop_idx = ctx.vars.get("loop_index")
    has_prev_card_idx = "card_index" in ctx.vars
    prev_card_idx = ctx.vars.get("card_index")

    def _ensure_target_window() -> Optional[dict[str, int]]:
        """Bring target desktop window to foreground and refresh its live bounds before scanning/scrolling."""
        nonlocal active_win_rect
        if not effective_window_title and not raw_window_hwnd:
            return None
        try:
            w = activate_window(
                title_pattern=effective_window_title,
                hwnd=raw_window_hwnd or None,
                timeout_sec=3.0,
            )
            if w and w.get("rect") and w["rect"].get("width", 0) > 20:
                active_win_rect = w["rect"]
                ctx._last_window_title = effective_window_title or str(w.get("title") or "")
                return active_win_rect
        except Exception as we:
            raise RuntimeError(f"未能置顶目标窗口「{effective_window_title or raw_window_hwnd}」：{we}") from we
        return active_win_rect

    def _effective_bounds() -> Optional[dict[str, int]]:
        if region and region.get("width", 0) > 0 and region.get("height", 0) > 0:
            return region
        if active_win_rect and active_win_rect.get("width", 0) > 0 and active_win_rect.get("height", 0) > 0:
            return active_win_rect
        return None

    def _restore_outer_indices() -> None:
        if has_prev_loop_idx:
            ctx.vars["loop_index"] = prev_loop_idx
        else:
            ctx.vars.pop("loop_index", None)
        if has_prev_card_idx:
            ctx.vars["card_index"] = prev_card_idx
        else:
            ctx.vars.pop("card_index", None)

    def _make_card_region(cx: int, cy: int, slot_top: Optional[int] = None, slot_bot: Optional[int] = None) -> dict[str, int]:
        if region and region.get("width", 0) > 0 and region.get("height", 0) > 0:
            rl, rt = int(region["left"]), int(region["top"])
            rw, rh = int(region["width"]), int(region["height"])
            t_y = max(rt, (slot_top - 6) if slot_top is not None else (cy - 48))
            b_y = min(rt + rh, (slot_bot + 6) if slot_bot is not None else (cy + 48))
            return {"left": rl, "top": t_y, "width": max(40, rw), "height": max(32, b_y - t_y)}
        t_y = max(0, (slot_top - 6) if slot_top is not None else (cy - 48))
        b_y = (slot_bot + 6) if slot_bot is not None else (cy + 48)
        return {"left": max(0, cx - 220), "top": t_y, "width": 440, "height": max(32, b_y - t_y)}

    def _push_card_ctx(card_dict: dict[str, Any]) -> None:
        reg_c = card_dict.get("region") or {}
        ctx.vars["card_x"] = int(card_dict.get("x", 0) or 0)
        ctx.vars["card_y"] = int(card_dict.get("y", 0) or 0)
        ctx.vars["card_left"] = int(reg_c.get("left", 0) or 0)
        ctx.vars["card_top"] = int(reg_c.get("top", 0) or 0)
        ctx.vars["card_width"] = int(reg_c.get("width", 0) or 0)
        ctx.vars["card_height"] = int(reg_c.get("height", 0) or 0)
        if hasattr(ctx, "_card_stack"):
            ctx._card_stack.append(card_dict)

    def _pop_card_ctx() -> None:
        if hasattr(ctx, "_card_stack") and ctx._card_stack:
            ctx._card_stack.pop()

    def _get_screen_bounds() -> tuple[int, int]:
        try:
            import ctypes
            u32 = ctypes.windll.user32
            return max(800, int(u32.GetSystemMetrics(0))), max(600, int(u32.GetSystemMetrics(1)))
        except Exception:
            return 1920, 1080

    sw_all, sh_all = _get_screen_bounds()

    def _park_mouse_safe(settle_sec: float = 0.12) -> None:
        """
        Park cursor at a neutral hover-free edge before scanning or after scrolling,
        preventing accidental :hover popups/tooltips/menus from obscuring cards or corrupting fingerprints.
        """
        try:
            bounds = _effective_bounds()
            if bounds:
                rl, rt = int(bounds["left"]), int(bounds["top"])
                rw, rh = int(bounds["width"]), int(bounds["height"])
                if rl >= 24:
                    px, py = max(8, rl - 16), max(40, min(sh_all - 40, rt + 16))
                elif rl + rw <= sw_all - 24:
                    px, py = min(sw_all - 8, rl + rw + 16), max(40, min(sh_all - 40, rt + 16))
                else:
                    px, py = max(8, rl + 10), max(40, min(sh_all - 40, rt + rh // 2))
            else:
                # Safe neutral left margin (never (0,0) hot corner, never over center cards)
                px, py = 10, max(90, min(sh_all - 90, sh_all // 2))
            if get_cursor_pos() == (px, py):
                return
        except OSError:
            pass
        ctx._input_engine.move_to(px, py, human_like=False)
        if settle_sec > 0:
            ctx.sleep(settle_sec)

    def _is_in_safe_viewport(cx: int, cy: int) -> bool:
        """Skip cards clipped within 22px of the bottom/top edge so scroll brings them cleanly into view first."""
        edge_pad = 22
        bounds = _effective_bounds()
        if bounds:
            rt = int(bounds["top"])
            rb = rt + int(bounds["height"])
            return (rt + 8) <= cy <= (rb - edge_pad)
        return 28 <= cy <= (sh_all - 48)

    def _scroll_gutter(fallback_xy: Optional[tuple[int, int]] = None) -> tuple[Optional[int], Optional[int]]:
        """Prefer right-side safe gutter inside the list/window region so scrolling doesn't hover card centers."""
        bounds = _effective_bounds()
        if bounds:
            gx = int(bounds["left"]) + max(16, int(bounds["width"]) - 24)
            gy = int(bounds["top"]) + int(bounds["height"]) // 2
            return gx, gy
        if fallback_xy:
            return fallback_xy
        return sw_all // 2, sh_all // 2

    from app.core.vision_engine import VisionEngine as _VE

    def _smart_scroll_and_align(fallback_xy: Optional[tuple[int, int]] = None) -> bool:
        """
        Closed-loop overlap-safe scroll:
        1. Ensures target desktop window is focused (if configured).
        2. Captures before-scroll thumbnail.
        3. Scrolls with gentle overlap-safe clicks (never skips cards!), then immediately parks mouse safely.
        4. Waits until scrolling animation settles (2 steady frames), and verifies pixels actually moved.
        Returns True if the list visually moved, False if we reached the true bottom!
        """
        if effective_window_title or raw_window_hwnd:
            _ensure_target_window()
        scan_reg = region or None
        before = _VE.capture_region_thumb(region=scan_reg, window_title=effective_window_title)
        if before is None:
            raise RuntimeError("无法获取滚动前的列表位置")
        # Gentle overlap-safe clicks: default -4 instead of huge jumps so ~35% overlap prevents skipped cards
        gentle_clicks = scroll_clicks if p.get("scroll_clicks") not in (None, "") else -4
        sx, sy = _scroll_gutter(fallback_xy)

        def _do_wheel_and_settle(x_pos: Optional[int], y_pos: Optional[int]) -> float:
            ctx._input_engine.scroll(clicks=gentle_clicks, x=x_pos, y=y_pos)
            _park_mouse_safe(settle_sec=0.14)
            # A static old frame immediately after a wheel event is not the bottom.
            deadline = time.perf_counter() + scroll_wait_ms / 1000
            previous = before
            stable = 0

            def moved_and_settled() -> bool:
                nonlocal stable, previous
                current = _VE.capture_region_thumb(region=scan_reg, window_title=effective_window_title)
                if current is None:
                    raise RuntimeError("滚动后无法确认列表位置")
                moved = _VE.thumb_diff_ratio(before, current) >= 0.008
                quiet = _VE.thumb_diff_ratio(previous, current) < 0.005
                previous = current
                stable = stable + 1 if moved and quiet else 0
                return stable >= 2

            settled = poll_until(ctx, deadline, moved_and_settled, interval=0.05, max_interval=0.12)
            movement = _VE.thumb_diff_ratio(before, previous)
            if not settled and movement >= 0.008:
                raise TimeoutError("列表仍在滚动，请增加滚动等待上限")
            return movement

        moved_ratio = _do_wheel_and_settle(sx, sy)
        if moved_ratio < 0.008 and fallback_xy and (sx, sy) != fallback_xy:
            # Gutter may have been outside inner scroll container — retry once at last card coordinate
            moved_ratio = _do_wheel_and_settle(fallback_xy[0], fallback_xy[1])
        return moved_ratio >= 0.008

    def _finish(message: str) -> dict[str, Any]:
        _restore_outer_indices()
        log_fn(message + _summary_tail(), "success", step.id, step.name)
        return {
            "processed": processed,
            "filtered_out": filtered_out,
            "skipped_duplicates": skipped_dupes,
            "failed_items": failed_items,
            "source_mode": source_mode,
        }

    def _run_desktop_card(x: int, y: int, failure: str) -> bool:
        """Run one UIA, image, OCR or grid item. Return True for an explicit loop break."""
        nonlocal processed, failed_items
        try:
            if click_before:
                ctx._input_engine.click(x, y)
            _run_card_children()
        except _LoopContinueSignal:
            pass
        except _LoopBreakSignal:
            processed += 1
            return True
        except (StopRequestedError, SkipRemainingError, TakeoverRecordError, WebAccessRestricted, ValueError):
            raise
        except Exception as item_err:
            if on_item_error != "continue_item":
                raise
            failed_items += 1
            log_fn(f"⚠ 第 {ctx.vars['card_index']} {failure}：{item_err}", "warn", step.id, step.name)
            return False
        finally:
            _pop_card_ctx()
        processed += 1
        return False

    # ---- Mode 1: Web Similar DOM Cards (CDP / Playwright) ----
    if source_mode == "web_cards":
        selector = str(p.get("selector") or "").strip()
        if not selector:
            raise ValueError("请先在右侧属性栏拾取或填写网页同类卡片选择器")
        # Pin the user-selected tab/window (index or title/url match) before iterating.
        if tab_index is not None or tab_match:
            try:
                tab = ctx.web.resolve_target_page(tab_index=tab_index, tab_match=tab_match)
                log_fn(
                    f"🎯 已定位目标标签页：#{tab.get('index')} {str(tab.get('title') or '')[:30]}",
                    "info",
                    step.id,
                    step.name,
                )
            except WebAccessRestricted:
                raise
            except Exception as te:
                log_fn(f"⚠ 未能定位目标标签页：{te}", "warn", step.id, step.name)
        list_page = ctx.web._ensure_page()
        epoch = 0
        nodupe_keys: set[str] = set()
        dedupe_pool = str(p.get("dedupe_pool") or "").strip()
        dedupe_field = str(p.get("dedupe_field") or "item_key").strip() or "item_key"
        save_snapshot_to = str(p.get("save_snapshot_to") or "").strip()
        max_empty_scrolls = 5 if filter_spec["enabled"] else 2
        skipped_ledger = 0

        def _card_ledger_key(it: dict[str, Any]) -> str:
            for k in ("did", "href", "fingerprint"):
                v = str(it.get(k) or "").strip()
                if v:
                    return v[:180]
            return ""

        def _in_dedupe_ledger(it: dict[str, Any]) -> bool:
            if not dedupe_pool:
                return False
            lkey = _card_ledger_key(it)
            if not lkey:
                return False
            try:
                found = ctx.pool.find(dedupe_pool, dedupe_field, lkey, op="eq")
                return bool(found)
            except Exception:
                return False

        def _return_to_list(
            mode: str,
            known_pages: Optional[set[Any]] = None,
            list_url_before: str = "",
        ) -> None:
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
                runner._reserve_web_action(ctx, settings)
            ret = ctx.web.return_to_list_page(
                list_page,
                return_mode=mode,
                known_pages=known_pages,
                list_url_before=list_url_before,
            )
            if (ret or {}).get("went_back") or (ret or {}).get("dismissed_modal") or mode == "browser_back":
                # 返回列表页/关闭详情浮层后等待列表 DOM 重新出现，避免下一轮直接扫空提前退出
                deadline = time.perf_counter() + 2.0
                poll_until(ctx, deadline, lambda: ctx.web.query_list_items(selector), interval=0.14, max_interval=0.32)
            else:
                ctx.sleep(0.20)

        def _resolve_web_target(t: dict[str, Any]) -> Optional[dict[str, Any]]:
            """
            Re-scan immediately before acting and resolve the SAME item (uid → fingerprint → index),
            so a re-render / lazy-load between scan and click can never make us click a different card.
            """
            fresh = ctx.web.query_list_items(selector)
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

        while processed + failed_items < cap:
            if handle:
                handle.check_stop()
            if list_page and not list_page.is_closed():
                ctx.web._page = list_page
                try:
                    list_page.bring_to_front()
                except Exception:
                    pass

            # Park virtual pointer at neutral (2, 2) so CSS :hover popups don't block cards
            ctx.web.park_mouse_neutral()
            items = _scan_list(lambda: ctx.web.query_list_items(selector))
            if not items:
                if processed == 0 and failed_items == 0:
                    ctx.vars["last_list_empty"] = True
                    ctx.vars["last_list_count"] = 0
                    log_fn("📭 当前搜索/列表为空数据（0 条匹配），已跳过无效滚动与重复查询", "info", step.id, step.name)
                break
            target: Optional[dict[str, Any]] = None
            passed_items, rejected_items = split_items(items, filter_spec)
            for it in rejected_items:
                fk = it["fingerprint"]
                if fk not in filtered_keys:
                    filtered_keys.add(fk)
                    filtered_out += 1
            if filter_spec["enabled"] and (processed + failed_items == 0 or empty_scrolls > 0):
                log_fn(
                    f"🔍 卡片筛选（{describe_filter(filter_spec)}）：本屏扫描 {len(items)} 项，命中 {len(passed_items)} 项，过滤 {len(rejected_items)} 项",
                    "info",
                    step.id,
                    step.name,
                )
            if dedupe:
                for it in passed_items:
                    fp = it["fingerprint"]
                    if fp in seen_fps:
                        if fp not in dup_counted:
                            dup_counted.add(fp)
                            skipped_dupes += 1
                        continue
                    if _in_dedupe_ledger(it):
                        seen_fps.add(fp)
                        skipped_ledger += 1
                        continue
                    target = it
                    break
            else:
                # No-dedupe: every visible item once per screen; after a scroll a new epoch starts.
                for it in passed_items:
                    key = f"{epoch}:{it['index']}:{it['fingerprint']}"
                    if key in nodupe_keys:
                        continue
                    if _in_dedupe_ledger(it):
                        nodupe_keys.add(key)
                        skipped_ledger += 1
                        continue
                    nodupe_keys.add(key)
                    target = it
                    break

            if target is None:
                if auto_scroll and empty_scrolls < max_empty_scrolls:
                    empty_scrolls += 1
                    epoch += 1
                    log_fn(
                        f"当前屏卡片已全部处理，对齐滚动加载更多（第 {empty_scrolls}/{max_empty_scrolls} 次）...",
                        "info",
                        step.id,
                        step.name,
                    )
                    runner._reserve_web_action(ctx, settings)
                    moved = ctx.web.scroll_list_aligned(selector=selector, delta_y=scroll_delta_y)
                    wait_s = scroll_wait_ms / 1000.0
                    if getattr(ctx.web, "human_level", "off") != "off":
                        wait_s *= random.uniform(0.92, 1.18)
                    ctx.sleep(wait_s)
                    if not moved:
                        break
                    continue
                break

            empty_scrolls = 0
            seen_fps.add(target["fingerprint"])
            card_label = target["text"][:32] or f"#{target['index'] + 1}"

            # 仅当在动作间隔期等待过时才二次复扫，否则直接沿用刚打好 data-af-uid 的快照
            had_wait = bool(click_before and settings.web_action_interval_ms > 0)
            if click_before:
                runner._reserve_web_action(ctx, settings)
            live = _resolve_web_target(target) if had_wait else target
            if live is None:
                failed_items += 1
                log_fn(f"⚠ 卡片已从列表中消失或内容已变化，自动跳过：{card_label}", "warn", step.id, step.name)
                continue

            ctx.vars["loop_index"] = processed + failed_items
            ctx.vars["card_index"] = processed + failed_items + 1
            ctx.vars[item_var] = live["text"]
            ctx.vars["item_index"] = processed + failed_items + 1
            ctx.vars["item_href"] = live.get("href", "")
            ctx.vars["item_id"] = live.get("did", "")
            ctx.vars["item_attrs"] = live.get("attrs", {})
            log_fn(f"▶ 开始处理第 {ctx.vars['card_index']} 张网页卡片：{card_label}", "info", step.id, step.name)

            card_rect = {
                "left": int(live.get("left", 0) or 0),
                "top": int(live.get("top", 0) or 0),
                "width": int(live.get("width", 0) or 0),
                "height": int(live.get("height", 0) or 0),
            }
            _push_card_ctx(
                {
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
                }
            )
            known_pages_before: Optional[set[Any]] = None
            if getattr(ctx.web, "_context", None) is not None:
                try:
                    known_pages_before = set(ctx.web._context.pages)
                except Exception:
                    known_pages_before = None
            list_url_before = ""
            if list_page is not None:
                try:
                    u0 = list_page.url
                    list_url_before = u0 if isinstance(u0, str) else ""
                except Exception:
                    list_url_before = ""
            pre_win = getattr(ctx, "_last_window_title", "")

            break_requested = False
            ledger_recorded = False
            ctx.vars["_card_human_reviewed"] = False
            ctx.vars["_card_human_decision"] = ""

            def _record_ledger(status_label: str) -> None:
                nonlocal ledger_recorded
                if ledger_recorded or not dedupe_pool:
                    return
                lkey = _card_ledger_key(live)
                if not lkey:
                    return
                ledger_recorded = True
                try:
                    ctx.pool.push(
                        dedupe_pool,
                        {
                            dedupe_field: lkey,
                            "title": card_label,
                            "href": str(live.get("href") or "")[:180],
                            "status": status_label,
                        },
                    )
                except Exception as ledger_err:
                    log_fn(f"⚠ 写入去重台账「{dedupe_pool}」失败：{ledger_err}", "warn", step.id, step.name)

            try:
                if click_before:
                    ctx.web.click_nth(selector, live.get("dom_index", live["index"]), uid=live.get("uid", ""), inner=click_inner)
                    if after_click_wait_ms > 0:
                        ctx.sleep(after_click_wait_ms / 1000.0)
                    try:
                        ctx.web.wait_for_settled(ctx.web._ensure_page(), timeout_ms=2000)
                    except Exception:
                        pass
                    ctx.web.check_access(flush=True, stop_text=settings.web_stop_text)
                    if save_snapshot_to:
                        try:
                            from app.config import APPROVALS_DIR
                            snap_name = f"card_{int(time.time() * 1000)}.png"
                            APPROVALS_DIR.mkdir(parents=True, exist_ok=True)
                            cur_pg = ctx.web._ensure_page()
                            cur_pg.screenshot(path=str(APPROVALS_DIR / snap_name))
                            ctx.vars[save_snapshot_to] = snap_name
                        except Exception:
                            ctx.vars[save_snapshot_to] = ""
                else:
                    # In-card mode: center card cleanly in viewport without opening detail page!
                    fresh_r = ctx.web.center_nth(selector, live.get("dom_index", live["index"]), uid=live.get("uid", ""))
                    if fresh_r and fresh_r.get("width", 0) > 0:
                        ctx.vars["card_x"] = fresh_r["left"] + fresh_r["width"] // 2
                        ctx.vars["card_y"] = fresh_r["top"] + fresh_r["height"] // 2
                        if hasattr(ctx, "_card_stack") and ctx._card_stack:
                            ctx._card_stack[-1]["x"] = ctx.vars["card_x"]
                            ctx._card_stack[-1]["y"] = ctx.vars["card_y"]
                            ctx._card_stack[-1]["region"] = fresh_r
                _run_card_children(restore_web_page=False)
                _return_to_list(return_mode, known_pages_before, list_url_before)
                _record_ledger(str(ctx.vars.get("_card_human_decision") or "已处理"))
                processed += 1
            except _LoopContinueSignal:
                # 凡在卡片内经过人工审批（如拒绝跳过）或显式跳过，均写入去重台账，后续运行直接排除
                _record_ledger(str(ctx.vars.get("_card_human_decision") or "已跳过"))
                processed += 1
                _return_to_list(return_mode, known_pages_before, list_url_before)
            except _LoopBreakSignal:
                if ctx.vars.get("_card_human_reviewed"):
                    _record_ledger(str(ctx.vars.get("_card_human_decision") or "已审批"))
                processed += 1
                break_requested = True
                _return_to_list(return_mode, known_pages_before, list_url_before)
            except (StopRequestedError, SkipRemainingError, TakeoverRecordError, WebAccessRestricted, ValueError):
                if ctx.vars.get("_card_human_reviewed"):
                    _record_ledger(str(ctx.vars.get("_card_human_decision") or "已审批"))
                raise
            except Exception as item_err:
                if ctx.vars.get("_card_human_reviewed"):
                    _record_ledger(str(ctx.vars.get("_card_human_decision") or "已审批"))
                ctx.web.check_access(stop_text=settings.web_stop_text)
                if on_item_error == "continue_item":
                    failed_items += 1
                    log_fn(f"⚠ 第 {ctx.vars['card_index']} 张卡片处理异常，已自动跳过继续下一张：{item_err}", "warn", step.id, step.name)
                    has_extra_tab = bool(ctx.web._page and list_page and ctx.web._page != list_page)
                    if not has_extra_tab and known_pages_before is not None and getattr(ctx.web, "_context", None) is not None:
                        try:
                            has_extra_tab = any(
                                pg is not list_page and pg not in known_pages_before for pg in ctx.web._context.pages
                            )
                        except Exception:
                            pass
                    eff_ret = return_mode
                    if eff_ret == "none" and has_extra_tab:
                        eff_ret = "auto" if list_url_before else "close_new_tab"
                    elif eff_ret == "close_new_tab" and list_url_before:
                        eff_ret = "auto"
                    _return_to_list(eff_ret, known_pages_before, list_url_before)
                else:
                    raise
            finally:
                _pop_card_ctx()
                _restore_loop_scope_after_children(ctx, list_page, pre_win)
            if break_requested:
                break

        ctx.vars["last_list_empty"] = processed == 0 and failed_items == 0 and skipped_ledger == 0
        ctx.vars["last_list_count"] = processed
        ledger_note = f"，跨日台账已跳过 {skipped_ledger} 项" if skipped_ledger else ""
        res_out = _finish(f"✓ 网页卡片循环完成：共处理 {processed} 张{ledger_note}")
        if skipped_ledger:
            res_out["skipped_ledger"] = skipped_ledger
        return res_out

    # ---- Mode 1.5: Native Windows UIA Desktop List/Card Items (`uia_items`) ----
    if source_mode == "uia_items":
        uia_ctrl_type = str(p.get("uia_control_type") or "ListItemControl,DataItemControl,TreeItemControl").strip()
        uia_ctrl_name = str(p.get("uia_control_name") or "").strip()
        uia_class_name = str(p.get("uia_class_name") or "").strip()
        uia_automation_id = str(p.get("uia_automation_id") or "").strip()
        uia_container = p.get("uia_container") if isinstance(p.get("uia_container"), dict) else None
        uia_size = p.get("uia_size") if isinstance(p.get("uia_size"), dict) else None
        ox = int(p.get("offset_x", 0) or 0)
        oy = int(p.get("offset_y", 0) or 0)
        last_hit_xy: Optional[tuple[int, int]] = None
        page_cursor = 0

        def _scan_uia() -> list[dict[str, Any]]:
            return ctx.uia.find_list_items(
                window_title=effective_window_title,
                control_type=uia_ctrl_type,
                control_name=uia_ctrl_name,
                region=region,
                class_name=uia_class_name,
                automation_id=uia_automation_id,
                container=uia_container,
                size=uia_size,
                actionable=click_before,
            )

        while processed + failed_items < cap:
            if handle:
                handle.check_stop()
            if effective_window_title or raw_window_hwnd:
                _ensure_target_window()
            _park_mouse_safe(settle_sec=0.1)

            uia_hits = _scan_list(_scan_uia)
            if not uia_hits:
                break
            picked_uia: Optional[dict[str, Any]] = None
            clipped_remaining = False
            passed_hits, rejected_hits = split_items(uia_hits, filter_spec)
            for h in rejected_hits:
                fk = h["fingerprint"]
                if fk not in filtered_keys:
                    filtered_keys.add(fk)
                    filtered_out += 1
            if dedupe:
                for h in passed_hits:
                    if not _is_in_safe_viewport(int(h["cx"]), int(h["cy"])):
                        clipped_remaining = True
                        continue
                    fp = h["fingerprint"]
                    if _VE.is_fingerprint_seen(fp, seen_fps):
                        if fp not in dup_counted:
                            dup_counted.add(fp)
                            skipped_dupes += 1
                        continue
                    picked_uia = h
                    break
            else:
                safe_hits = [h for h in passed_hits if _is_in_safe_viewport(int(h["cx"]), int(h["cy"]))]
                if page_cursor < len(safe_hits):
                    picked_uia = safe_hits[page_cursor]
                    page_cursor += 1
                elif len(safe_hits) < len(uia_hits):
                    clipped_remaining = True

            if picked_uia is None:
                if auto_scroll and empty_scrolls < 2 and (processed > 0 or uia_hits):
                    empty_scrolls += 1
                    page_cursor = 0
                    hint = "底部有半截控件项，微调滚屏对齐..." if clipped_remaining else f"当前屏桌面列表项已处理完，对齐滚屏加载更多（第 {empty_scrolls}/2 次）..."
                    log_fn(hint, "info", step.id, step.name)
                    moved = _smart_scroll_and_align(last_hit_xy)
                    if not moved:
                        log_fn("已检测到窗口列表触底（画面无位移），自动结束循环", "info", step.id, step.name)
                        break
                    continue
                break

            empty_scrolls = 0
            seen_fps.add(picked_uia["fingerprint"])
            last_hit_xy = (int(picked_uia["cx"]), int(picked_uia["cy"]))
            ctx.vars["loop_index"] = processed + failed_items
            ctx.vars["card_index"] = processed + failed_items + 1
            ctx.vars[item_var] = picked_uia.get("text") or picked_uia.get("name") or ""
            ctx.vars["item_index"] = processed + failed_items + 1
            ctx.vars["item_name"] = picked_uia.get("name") or ""
            ctx.vars["item_automation_id"] = picked_uia.get("automation_id") or ""
            ctx.vars["item_control_type"] = picked_uia.get("control_type") or ""
            ctx.vars["item_class_name"] = picked_uia.get("class_name") or ""
            log_fn(
                f"▶ 开始处理第 {ctx.vars['card_index']} 项桌面列表控件：{str(ctx.vars[item_var])[:32]}",
                "info",
                step.id,
                step.name,
            )
            _push_card_ctx(
                {
                    "x": int(picked_uia["cx"]),
                    "y": int(picked_uia["cy"]),
                    "region": picked_uia["rect"],
                    "text": str(ctx.vars[item_var]),
                    "name": picked_uia.get("name") or "",
                    "automation_id": picked_uia.get("automation_id") or "",
                    "control_type": picked_uia.get("control_type") or "",
                    "class_name": picked_uia.get("class_name") or "",
                }
            )
            if _run_desktop_card(last_hit_xy[0] + ox, last_hit_xy[1] + oy, "项桌面控件执行失败，已跳过继续下一项"):
                break

        return _finish(f"✓ 桌面控件列表循环完成：共处理 {processed} 项")

    # ---- Mode 2 & 3: Zero-CDP Screen Multi-Target OCR / OpenCV Image List ----
    if source_mode in ("ocr_items", "image_items"):
        query = str(p.get("query") or "").strip()
        template = str(p.get("template") or "").strip()
        if source_mode == "ocr_items" and not query:
            raise ValueError("请填写每张卡片入口按钮上的文字（如「立即沟通」）")
        if source_mode == "image_items" and not template:
            raise ValueError("请框选每张卡片上的特征图标/按钮模板")
        confidence = float(p.get("confidence", 0.82) or 0.82)
        exact = bool(p.get("exact", False))
        ox = int(p.get("offset_x", 0) or 0)
        oy = int(p.get("offset_y", 0) or 0)
        last_hit_xy: Optional[tuple[int, int]] = None
        page_cursor = 0

        def _scan_visual_hits() -> list[dict[str, Any]]:
            if source_mode == "ocr_items":
                return ctx.vision.find_all_texts(query=query, region=region, window_title=effective_window_title, exact=exact)
            return ctx.vision.find_image(template=template, confidence=confidence, region=region, window_title=effective_window_title, find_all=True) or []

        while processed + failed_items < cap:
            if handle:
                handle.check_stop()
            if effective_window_title or raw_window_hwnd:
                _ensure_target_window()

            # Park cursor cleanly out of hover range before scanning the list!
            _park_mouse_safe(settle_sec=0.12)

            hits = _scan_list(_scan_visual_hits)
            if not hits:
                break
            picked: Optional[tuple[dict[str, Any], str, str]] = None
            clipped_remaining = False
            eligible: list[tuple[dict[str, Any], str, str]] = []
            for i_h, h in enumerate(hits):
                if not _is_in_safe_viewport(int(h["cx"]), int(h["cy"])):
                    clipped_remaining = True
                    continue
                need_fp = dedupe or filter_needs_card_text
                if need_fp:
                    summary, fp = ctx.vision.card_fingerprint(h["cx"], h["cy"], region=region)
                else:
                    summary, fp = str(h.get("text") or ""), f"nodup_{h['cx']}_{h['cy']}"
                ok, _why = eval_filter(
                    filter_spec,
                    {"index": i_h, "text": str(h.get("text") or ""), "card_text": summary},
                    fallback_index=i_h,
                )
                if not ok:
                    if fp not in filtered_keys:
                        filtered_keys.add(fp)
                        filtered_out += 1
                    continue
                if dedupe:
                    if _VE.is_fingerprint_seen(fp, seen_fps):
                        if fp not in dup_counted:
                            dup_counted.add(fp)
                            skipped_dupes += 1
                        continue
                    picked = (h, summary, fp)
                    break
                eligible.append((h, summary, fp))

            if not dedupe and picked is None:
                if page_cursor < len(eligible):
                    picked = eligible[page_cursor]
                    page_cursor += 1
                elif len(eligible) < len(hits):
                    clipped_remaining = True

            if picked is None:
                if auto_scroll and empty_scrolls < 2:
                    empty_scrolls += 1
                    page_cursor = 0
                    hint = "底部有半截卡片，微调滚屏对齐..." if clipped_remaining else f"当前屏列表已处理完，对齐滚屏加载更多（第 {empty_scrolls}/2 次）..."
                    log_fn(hint, "info", step.id, step.name)
                    moved = _smart_scroll_and_align(last_hit_xy)
                    if not moved:
                        log_fn("已检测到滚动条触底（画面无位移），自动结束循环", "info", step.id, step.name)
                        break
                    continue
                break

            hit, summary, fp = picked
            empty_scrolls = 0
            seen_fps.add(fp)
            last_hit_xy = (int(hit["cx"]), int(hit["cy"]))
            ctx.vars["loop_index"] = processed + failed_items
            ctx.vars["card_index"] = processed + failed_items + 1
            ctx.vars[item_var] = summary or str(hit.get("text") or "")
            ctx.vars["item_index"] = processed + failed_items + 1
            ctx.vars["item_text"] = str(hit.get("text") or "")
            log_fn(f"▶ 开始处理第 {ctx.vars['card_index']} 张屏幕卡片 ({hit['cx']},{hit['cy']}) {summary[:28]}", "info", step.id, step.name)

            card_reg = _make_card_region(int(hit["cx"]), int(hit["cy"]))
            _push_card_ctx({"x": int(hit["cx"]), "y": int(hit["cy"]), "region": card_reg, "text": summary})
            if _run_desktop_card(int(hit["cx"]) + ox, int(hit["cy"]) + oy, "张卡片执行失败，已跳过继续下一张"):
                break

        return _finish(f"✓ 屏幕列表循环完成：共处理 {processed} 张")

    # ---- Mode 4: Adaptive Irregular-Card / Two-Point Step List (`grid_step`) ----
    start_x = int(p.get("start_x", 0) or 0)
    start_y = int(p.get("start_y", 0) or 0)
    step_x = int(p.get("step_x", 0) or 0)
    step_y = int(p.get("step_y", 90) or 0)
    per_page = max(1, int(p.get("count", 6) or 6))
    is_vertical_list = abs(step_x) <= 20 and abs(step_y) >= 24
    page_no = 0
    last_xy: tuple[int, int] = (start_x, start_y)

    while processed + failed_items < cap:
        if handle:
            handle.check_stop()
        if effective_window_title or raw_window_hwnd:
            _ensure_target_window()

        # Park mouse safely before scanning so hover tooltips/menus never interfere!
        _park_mouse_safe(settle_sec=0.12)

        # For vertical lists, auto-cluster real irregular card blocks so uneven card heights NEVER drift!
        candidate_slots: list[dict[str, Any]] = []
        if is_vertical_list:
            try:
                detected = ctx.vision.detect_irregular_card_slots(
                    start_x=start_x,
                    start_y=start_y,
                    approx_step_y=abs(step_y),
                    region=region,
                    window_title=effective_window_title,
                )
                if len(detected) >= 2:
                    candidate_slots = detected
            except (StopRequestedError, TakeoverRecordError):
                raise
            except Exception:
                candidate_slots = []

        if not candidate_slots:
            # Fallback to regular grid slots (for purely graphical / horizontal grids)
            for slot_i in range(per_page):
                tx = start_x + step_x * slot_i
                ty = start_y + step_y * slot_i
                if region and region.get("width", 0) > 0 and region.get("height", 0) > 0:
                    if not (
                        region["left"] <= tx <= region["left"] + region["width"]
                        and region["top"] <= ty <= region["top"] + region["height"]
                    ):
                        break
                candidate_slots.append({"cx": tx, "cy": ty, "text": ""})

        picked_slot: Optional[tuple[int, int, str, str, Optional[int], Optional[int]]] = None
        for i_s, sl in enumerate(candidate_slots):
            tx, ty = int(sl["cx"]), int(sl["cy"])
            if not _is_in_safe_viewport(tx, ty):
                continue
            if dedupe:
                summary, fp = ctx.vision.card_fingerprint(tx, ty, region=region)
                if not summary and sl.get("text"):
                    summary = str(sl["text"])[:120]
                    fp = summary[:90].lower()
            else:
                summary = str(sl.get("text") or "")
                fp = f"grid_{page_no}_{tx}_{ty}"
                if fp in seen_fps:
                    continue
            ok, _why = eval_filter(
                filter_spec,
                {"index": i_s, "text": str(sl.get("text") or ""), "card_text": summary},
                fallback_index=i_s,
            )
            if not ok:
                if fp not in filtered_keys:
                    filtered_keys.add(fp)
                    filtered_out += 1
                continue
            if dedupe:
                if _VE.is_fingerprint_seen(fp, seen_fps):
                    if fp not in dup_counted:
                        dup_counted.add(fp)
                        skipped_dupes += 1
                    continue
            picked_slot = (tx, ty, summary, fp, sl.get("top"), sl.get("bottom"))
            break

        if picked_slot is None:
            page_no += 1
            if not auto_scroll or processed >= cap:
                break
            empty_scrolls += 1
            if empty_scrolls > 2:
                break
            log_fn(f"当前屏卡片已处理完，对齐滚屏加载后续卡片（第 {empty_scrolls}/2 次）...", "info", step.id, step.name)
            moved = _smart_scroll_and_align(last_xy)
            if not moved:
                log_fn("已检测到滚动条触底（画面无位移），自动结束循环", "info", step.id, step.name)
                break
            continue

        tx, ty, summary, fp, sl_top, sl_bot = picked_slot
        empty_scrolls = 0
        seen_fps.add(fp)
        last_xy = (tx, ty)
        ctx.vars["loop_index"] = processed + failed_items
        ctx.vars["card_index"] = processed + failed_items + 1
        ctx.vars[item_var] = summary
        ctx.vars["item_index"] = processed + failed_items + 1
        log_fn(f"▶ 智能定位处理第 {ctx.vars['card_index']} 张卡片 ({tx},{ty}) {summary[:26]}", "info", step.id, step.name)
        card_reg = _make_card_region(tx, ty, slot_top=sl_top, slot_bot=sl_bot)
        _push_card_ctx({"x": tx, "y": ty, "region": card_reg, "text": summary})
        if _run_desktop_card(tx, ty, "张卡片异常已跳过"):
            break

    return _finish(f"✓ 自适应卡片循环完成：共处理 {processed} 张")
