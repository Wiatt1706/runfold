"""Step actions, conditions and waits used for both test runs and full workflows."""
from __future__ import annotations

import json
import os
import random
import re
import time
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any, Callable, Optional

from app.config import THUMBNAILS_DIR
from app.core.list_loop import execute_list_items
from app.core.run_context import (
    SkipRemainingError, StopRequestedError, TakeoverRecordError, _LoopBreakSignal,
    _LoopContinueSignal, _LoopFrame, _TEMPLATE_RE, _maybe_parse_json_container, _safe_int, render_template,
)
from app.core.input_engine import REMOTE_DESKTOP_PROCESSES, get_cursor_pos, is_remote_desktop_foreground
from app.core.readiness import poll_until, wait_for_patch, wait_for_screen
from app.core.script_sdk import ExecutionContext
from app.core.web_engine import WebAccessRestricted
from app.core.window_engine import activate_window, find_window, resolve_coords
from app.database import db
import app.engine.handlers  # noqa: F401 - register modular step handlers
from app.engine.step_registry import step_registry
from app.models import WorkflowSettings, WorkflowStep

if TYPE_CHECKING:
    from app.core.run_handle import ActiveRunHandle


class StepExecutor(ABC):
    """Run individual steps. Nested branches re-enter the runner for the usual stop and retry checks."""

    @abstractmethod
    def _run_steps_list(
        self,
        steps: list[WorkflowStep],
        ctx: ExecutionContext,
        settings: WorkflowSettings,
        handle: Optional[ActiveRunHandle],
        emit_log: Callable[..., None],
        depth: int = 0,
        workflow_id: str = "",
    ) -> int:
        """Execute a sequence using the current workflow's debugging and error policy."""

    def _exec_python_code(self, code: str, ctx: ExecutionContext) -> None:
        ns: dict[str, Any] = {
            "ctx": ctx,
            "vars": ctx.vars,
            "secrets": ctx.secrets,
            "log": ctx.log,
            "sleep": ctx.sleep,
            "time": time,
            "json": json,
            "re": re,
            "random": random,
            "os": os,
            "__name__": "__autoforge_script__",
        }
        compiled = compile(code, "<autoforge_script>", "exec")
        try:
            exec(compiled, ns, ns)
        except (SystemExit, KeyboardInterrupt) as exc:
            raise RuntimeError("Python 步骤提前退出") from exc

    def _eval_expr(self, expr: str, ctx: ExecutionContext) -> Any:
        # IMPORTANT: In Python 3, generator expressions & comprehensions inside eval()
        # resolve free variables against `globals`, NOT `locals`. Passing a single unified
        # globals dict ensures `any(... vars.get(...) for k in ...)` sees ctx.vars cleanly
        # instead of falling back to Python's builtin `vars()` function!
        env: dict[str, Any] = {
            "__builtins__": __builtins__,
            "ctx": ctx,
            "vars": ctx.vars,
            "secrets": ctx.secrets,
            "len": len,
            "int": int,
            "float": float,
            "str": str,
            "bool": bool,
            "list": list,
            "dict": dict,
            "min": min,
            "max": max,
            "sum": sum,
            "any": any,
            "all": all,
            "re": re,
            **ctx.vars,
        }
        return eval(expr, env, env)

    @staticmethod
    def _reserve_web_action(ctx: ExecutionContext, settings: WorkflowSettings) -> None:
        ctx.web.wait_for_action_slot(settings.web_action_interval_ms, ctx.sleep,
                                     limit=settings.web_action_limit, stop_text=settings.web_stop_text)

    def _execute_step_core(
        self,
        step: WorkflowStep,
        ctx: ExecutionContext,
        settings: WorkflowSettings,
        handle: Optional[ActiveRunHandle],
        depth: int,
        emit_log: Optional[Callable[..., None]] = None,
        workflow_id: str = "",
        next_step: Optional[WorkflowStep] = None,
    ) -> Any:
        log_fn = emit_log or (lambda m, lvl="info", *_a: ctx.log(m, lvl))
        raw_params = step.params or {}
        if step.type == "pool_push":
            # Parse structured templates before inserting OCR text containing quotes or newlines.
            raw = raw_params.get("value")
            if isinstance(raw, str) and raw.lstrip().startswith(("{", "[")) and not _TEMPLATE_RE.fullmatch(raw.strip()):
                try:
                    raw_params = {**raw_params, "value": json.loads(raw)}
                except json.JSONDecodeError:
                    pass  # A template may also have unquoted numeric placeholders.
        if step.type in ("python_script", "condition_if"):
            p = dict(raw_params)
        else:
            p = render_template(raw_params, ctx.vars, ctx.secrets)

        t = step.type
        registered = step_registry.get(t)
        if registered is not None:
            return registered(
                self,
                step,
                p,
                raw_params,
                ctx,
                settings,
                handle,
                log_fn,
                db_ref=db,
                depth=depth,
                workflow_id=workflow_id,
                next_step=next_step,
            )

        raise ValueError(f"不支持的步骤类型: {t}")

    def _eval_structured_condition(self, p: dict[str, Any], ctx: ExecutionContext) -> tuple[bool, str]:
        """
        Unified visual + expression condition evaluator for `condition_if` and `loop(while)`.
        Supports: `var_check`, `screen_text`, `screen_image`, `web_element`, and raw Python `expr`.
        """
        ctype = str(p.get("cond_type") or "expr").strip().lower()
        negate = bool(p.get("negate", False))

        if ctype == "var_check":
            vname = str(p.get("var_name") or "card_text").strip()
            op = str(p.get("op") or "contains").strip()
            tgt = render_template(p.get("target", ""), ctx.vars, ctx.secrets)
            ok = ctx.check_var(vname, op=op, target=tgt)
            op_lbl = {
                "contains": "包含", "not_contains": "不包含", "contains_any": "包含任一词",
                "not_contains_any": "均不包含", "equals": "等于", "not_equals": "不等于",
                "not_empty": "非空", "is_empty": "为空", "gt": ">", "gte": "≥",
                "lt": "<", "lte": "≤", "regex": "匹配正则",
            }.get(op, op)
            desc = f"变量 {vname} {op_lbl}" + (f" 「{str(tgt)[:24]}」" if op not in ("not_empty", "is_empty") else "")
        elif ctype == "screen_text":
            q = str(render_template(p.get("query", ""), ctx.vars, ctx.secrets))
            mm = str(p.get("match_mode") or "exists")
            cur_card = bool(p.get("use_current_card_region", False))
            reg = p.get("region") if isinstance(p.get("region"), dict) else None
            ok = ctx.check_screen_text(
                query=q,
                match_mode=mm,
                region=reg,
                current_card=cur_card,
                window_title=str(p.get("window_title") or ""),
                exact=bool(p.get("exact", False)),
            )
            scope_lbl = "当前卡片内" if cur_card else ("指定区域" if reg else "屏幕")
            desc = f"{scope_lbl}{'未出现' if mm == 'not_exists' else '出现'}文字「{q[:24]}」"
        elif ctype == "screen_image":
            tpl = str(p.get("template") or "")
            conf = float(p.get("confidence", 0.82) or 0.82)
            mm = str(p.get("match_mode") or "exists")
            cur_card = bool(p.get("use_current_card_region", False))
            reg = p.get("region") if isinstance(p.get("region"), dict) else None
            ok = ctx.check_image(
                template=tpl,
                confidence=conf,
                match_mode=mm,
                region=reg,
                current_card=cur_card,
                window_title=str(p.get("window_title") or ""),
            )
            desc = f"{'未出现' if mm == 'not_exists' else '出现'}图片「{tpl[:20]}」"
        elif ctype == "web_element":
            sel = str(render_template(p.get("selector", ""), ctx.vars, ctx.secrets))
            mm = str(p.get("match_mode") or "exists")
            tgt = str(render_template(p.get("target", ""), ctx.vars, ctx.secrets))
            wcard = bool(p.get("within_current_card", False))
            wms = _safe_int(p.get("wait_ms"), 0)
            ok = ctx.check_web(selector=sel, match_mode=mm, target=tgt, within_current_card=wcard, wait_ms=wms)
            desc = f"网页元素 {sel[:24]} ({mm}{f', 等{wms}ms' if wms > 0 else ''})"
        else:
            expr = str(p.get("expression") or "True").strip() or "True"
            ok = bool(self._eval_expr(expr, ctx))
            desc = expr[:42]

        if negate:
            ok = not ok
            desc = f"非({desc})"
        return ok, desc

    def _execute_generic_loop(
        self,
        step: WorkflowStep,
        p: dict[str, Any],
        raw_params: dict[str, Any],
        ctx: ExecutionContext,
        settings: WorkflowSettings,
        handle: Optional[ActiveRunHandle],
        depth: int,
        log_fn: Callable[..., None],
        workflow_id: str = "",
    ) -> dict[str, Any]:
        """
        Universal Nestable Loop Engine (`loop`):
        Supports 5 modes:
          - `data_pool`: Iterate dynamic Data Pool rows into `{{item_var}}` (supports `{{row.field}}`!)
          - `text_lines`: Iterate inline multi-line keywords/values
          - `for_each`: Iterate list variable (or JSON/multi-line string variable)
          - `times`: Fixed N iterations
          - `while`: Repeat while visual/expression condition holds
        Preserves outer `loop_index` across arbitrary nesting depth & honors `continue`/`break` + `max_items`!
        """
        loop_mode = str(p.get("loop_mode") or "times").strip().lower()
        item_var = str(p.get("item_var") or ("row" if loop_mode == "data_pool" else "item")).strip() or "item"
        on_item_error = str(p.get("on_item_error") or "continue_item").strip()
        raw_max = p.get("max_items", p.get("max_iterations", 50))
        max_cap = 500 if int(raw_max or 0) <= 0 else max(1, min(500, int(raw_max)))

        frame = _LoopFrame(ctx, item_var)
        iterations = 0
        failed_items = 0

        def _run_one_iteration(idx_num: int, label_str: str, pool_row: Optional[dict] = None) -> str:
            """Returns 'ok' | 'continue' | 'break'."""
            nonlocal failed_items
            ctx.vars["loop_index"] = idx_num
            frame.sync()
            log_fn(f"▶ 循环第 {idx_num + 1} 轮{f'：{label_str}' if label_str else ''}", "info", step.id, step.name)
            try:
                if step.children:
                    with ctx.pool.iteration(str(p.get("pool_id") or p.get("pool_name") or ""), pool_row):
                        self._run_steps_list(step.children, ctx, settings, handle, log_fn, depth + 1, workflow_id=workflow_id)
                return "ok"
            except _LoopContinueSignal:
                return "continue"
            except _LoopBreakSignal:
                return "break"
            except (StopRequestedError, SkipRemainingError, TakeoverRecordError, WebAccessRestricted, ValueError):
                # Never silently swallow configuration errors (ValueError) like missing selector/sub-workflow!
                raise
            except Exception as item_err:
                if on_item_error == "continue_item":
                    failed_items += 1
                    ctx.pool.require_review()
                    log_fn(f"⚠ 第 {idx_num + 1} 轮执行异常，已跳过继续下一轮：{item_err}", "warn", step.id, step.name)
                    return "continue"
                raise

        try:
            if loop_mode == "data_pool":
                pool_id = str(p.get("pool_id") or "").strip()
                pool_name = str(p.get("pool_name") or "").strip()
                pool_ref = pool_id or pool_name
                pool_label = pool_name or pool_id
                view_id = str(p.get("view_id") or "").strip()
                if not pool_ref:
                    raise ValueError("请在循环步骤中选择一个动态数据池")
                reliable = p.get("reliable_consume", False)
                if reliable and not any(child.enabled for child in step.children):
                    raise ValueError("可靠消费需要至少一个已启用的循环子步骤")
                single_pass = p.get("single_pass", True) is not False
                seen_cycle_ids: Optional[set[str]] = set() if single_pass else None
                empty_cooldown_min = max(0.0, float(p.get("empty_cooldown_min") or 0))
                cache_scope = f"{workflow_id or 'wf'}:{pool_ref}"
                run_empty_keys: set[str] = set()
                skipped_empty = 0

                def _row_query_key(val: Any) -> str:
                    if isinstance(val, dict):
                        for v in val.values():
                            s = str(v or "").strip()
                            if s:
                                return " ".join(s.lower().split())[:120]
                        return ""
                    return " ".join(str(val or "").strip().lower().split())[:120]

                from app.core.trace_distiller import is_empty_query_cached, record_empty_query

                before = ctx.pool.review_count
                for idx in range(max_cap):
                    if handle:
                        handle.check_stop()
                    with ctx.pool.acquire(pool_ref, reliable=reliable, view_id=view_id, step_id=step.id,
                                          check_stop=handle.check_stop if handle else None,
                                          exclude_ids=seen_cycle_ids) as item:
                        if item is None:
                            log_fn(f"📦 数据池「{pool_label}」无更多可用行（共 {iterations} 条）", "info", step.id, step.name)
                            break
                        display_label = item.get("pool_name") or pool_label
                        parsed_row = _maybe_parse_json_container(item["value"])
                        q_key = _row_query_key(parsed_row)
                        if q_key and (
                            q_key in run_empty_keys
                            or (empty_cooldown_min > 0 and is_empty_query_cached(cache_scope, q_key, cooldown_sec=empty_cooldown_min * 60.0))
                        ):
                            skipped_empty += 1
                            log_fn(f"⏭ 智能避重：「{q_key[:32]}」近期检索为空数据，跳过重复查询", "info", step.id, step.name)
                            continue
                        ctx.vars[item_var] = parsed_row
                        ctx.vars[f"{item_var}_id"] = item["id"]
                        ctx.vars[f"{item_var}_remaining"] = item["remaining"]
                        ctx.vars["last_list_empty"] = False
                        sig = _run_one_iteration(idx, f"「{display_label}」(余{item['remaining']})", item)
                        iterations += 1
                        if sig == "ok" and ctx.vars.get("last_list_empty") is True and q_key:
                            run_empty_keys.add(q_key)
                            record_empty_query(cache_scope, q_key)
                        if sig == "break":
                            if reliable:
                                ctx.pool.require_review()
                            break
                reviews = ctx.pool.review_count - before
                result = {"iterations": iterations, "failed_items": failed_items, "loop_mode": loop_mode}
                if skipped_empty:
                    result["skipped_empty"] = skipped_empty
                if reviews:
                    log_fn(f"数据池循环执行 {iterations} 轮，{reviews} 行待核对，请在数据中心确认结果", "warn", step.id, step.name)
                    result["review_count"] = reviews
                else:
                    extra_skip = f"，空数据避重跳过 {skipped_empty} 轮" if skipped_empty else ""
                    log_fn(f"✓ 数据池循环完成：共执行 {iterations} 轮" + (f"（跳过异常 {failed_items} 轮{extra_skip}）" if failed_items else (f"（{extra_skip.lstrip('，')}）" if extra_skip else "")), "success", step.id, step.name)
                return result

            if loop_mode == "text_lines":
                raw_txt = str(p.get("items_text") or "")
                lines_list = [ln.strip() for ln in raw_txt.replace("\r\n", "\n").splitlines() if ln.strip()]
                for idx, val in enumerate(lines_list[:max_cap]):
                    if handle:
                        handle.check_stop()
                    ctx.vars[item_var] = val
                    sig = _run_one_iteration(idx, val[:32])
                    iterations += 1
                    if sig == "break":
                        break
                log_fn(f"✓ 清单循环完成：共执行 {iterations} 轮", "success", step.id, step.name)
                return {"iterations": iterations, "failed_items": failed_items, "loop_mode": loop_mode}

            if loop_mode == "for_each":
                items_raw = p.get("items")
                if isinstance(items_raw, str):
                    resolved = ctx.resolve_var_path(items_raw)
                    items_obj = resolved if resolved not in ("", None) else _maybe_parse_json_container(items_raw)
                else:
                    items_obj = items_raw
                if isinstance(items_obj, str):
                    items_list = [ln.strip() for ln in items_obj.replace("\r\n", "\n").splitlines() if ln.strip()]
                elif isinstance(items_obj, list):
                    items_list = items_obj
                elif isinstance(items_obj, dict):
                    items_list = list(items_obj.values())
                else:
                    items_list = list(items_obj) if items_obj else []
                for idx, item in enumerate(items_list[:max_cap]):
                    if handle:
                        handle.check_stop()
                    ctx.vars[item_var] = item
                    sig = _run_one_iteration(idx, str(item)[:32])
                    iterations += 1
                    if sig == "break":
                        break
                return {"iterations": iterations, "failed_items": failed_items, "loop_mode": loop_mode}

            if loop_mode == "while":
                cond_params = dict(raw_params)
                if not cond_params.get("cond_type"):
                    cond_params["cond_type"] = "expr"
                while iterations < max_cap:
                    if handle:
                        handle.check_stop()
                    ok, desc = self._eval_structured_condition(cond_params, ctx)
                    if not ok:
                        log_fn(f"While 条件 [{desc}] 不再成立，循环结束（共 {iterations} 轮）", "info", step.id, step.name)
                        break
                    sig = _run_one_iteration(iterations, desc[:28])
                    iterations += 1
                    if sig == "break":
                        break
                return {"iterations": iterations, "failed_items": failed_items, "loop_mode": loop_mode}

            # Default: `times`
            times = max(0, min(500, int(p.get("times", 3) or 0)))
            for idx in range(times):
                if handle:
                    handle.check_stop()
                sig = _run_one_iteration(idx, f"第 {idx + 1}/{times} 次")
                iterations += 1
                if sig == "break":
                    break
            return {"iterations": iterations, "failed_items": failed_items, "loop_mode": "times"}
        finally:
            frame.close()

    def _execute_loop_list(
        self,
        step: WorkflowStep,
        p: dict[str, Any],
        ctx: ExecutionContext,
        settings: WorkflowSettings,
        handle: Optional[ActiveRunHandle],
        depth: int,
        log_fn: Callable[..., None],
        workflow_id: str = "",
    ) -> dict[str, Any]:
        """遍历列表卡片（动态元素循环）—— 外层包装：为本层循环建立独立变量作用域。"""
        item_var = str(p.get("item_var") or "card_text").strip() or "card_text"
        frame = _LoopFrame(ctx, item_var)
        try:
            return execute_list_items(
                self, step, p, ctx, settings, handle, depth, log_fn, workflow_id,
                activate_window=activate_window, get_cursor_pos=get_cursor_pos,
            )
        finally:
            frame.close()

    @staticmethod
    def _click_position(p: dict[str, Any], ctx: ExecutionContext) -> tuple[int, int]:
        if p.get("relative_to_card") and ctx.current_card and ctx.current_card.get("x") is not None:
            x = int(ctx.current_card["x"]) + int(p.get("card_offset_x", 0) or 0)
            y = int(ctx.current_card["y"]) + int(p.get("card_offset_y", 0) or 0)
        else:
            relative = bool(p.get("relative_to_window"))
            x, y = resolve_coords(
                int(p.get("rel_x", p.get("x", 0))) if relative else int(p.get("x", 0)),
                int(p.get("rel_y", p.get("y", 0))) if relative else int(p.get("y", 0)),
                window_title=str(p.get("window_title", "")), relative_to_window=relative,
            )
        return x + int(p.get("offset_x", 0)), y + int(p.get("offset_y", 0))

    def _execute_smart_wait(
        self,
        p: dict[str, Any],
        raw_ms: int,
        next_step: Optional[WorkflowStep],
        ctx: ExecutionContext,
        log_fn: Callable[..., None],
        step: WorkflowStep,
    ) -> dict[str, Any]:
        start = time.perf_counter()
        kind = next_step.type if next_step else ""
        target = render_template(next_step.params, ctx.vars, ctx.secrets) if next_step and kind in (
            "mouse_click", "window_activate", "window_wait"
        ) else {}
        proc = str(target.get("process_pattern") or "")
        title = str(target.get("title_pattern") or "")
        remote = is_remote_desktop_foreground() or any(rp in proc.lower() for rp in REMOTE_DESKTOP_PROCESSES)
        limit = _safe_int(p.get("max_wait_ms"), 10000)
        floor = max(0, _safe_int(p.get("min_ms"), 360 if remote else 240))
        idle = max(0, _safe_int(p.get("idle_cap_ms"), 3200 if remote else 1400))
        deadline = start + limit / 1000
        if floor >= limit:
            raise ValueError("智能等待的最短缓冲必须小于超时时间")
        marker = str(p["ready_text"] if p.get("ready_text") is not None else "").strip().casefold()
        if not marker and str(step.params.get("ready_text") or "").strip():
            raise ValueError("就绪文字为空，请检查引用的变量")
        window_target = kind in ("window_activate", "window_wait") and (title or proc)
        patch_target = kind == "mouse_click" and target.get("ready_patch") and target.get("check_ready", True) and not (
            target.get("tab_name") or target.get("activate_window")
        )
        self_waiting = kind in ("image_click", "image_wait", "ocr_click", "uia_click", "uia_set_text",
                                "uia_get_text", "web_wait", "web_click", "web_input", "web_select", "web_extract")
        if floor and (marker or window_target or patch_target or self_waiting):
            ctx.sleep(min(floor / 1000, max(0, deadline - time.perf_counter())))

        if marker:
            exact = bool(p.get("ready_exact"))
            ready_window = str(p.get("ready_window_title") or "").strip()
            if not ready_window and str(step.params.get("ready_window_title") or "").strip():
                raise ValueError("就绪窗口标题为空，请检查引用的变量")
            window_visible = False

            def text_visible() -> bool:
                nonlocal window_visible
                region = p.get("ready_region")
                if ready_window:
                    win = find_window(title_pattern=ready_window)
                    window_visible = bool(win and win.get("foreground") and not win.get("minimized"))
                    if not window_visible:
                        return False
                    bounds = win["rect"]
                    if region:
                        # The crop is in absolute desktop coordinates. Never scan outside the target.
                        left, top = max(region["left"], bounds["left"]), max(region["top"], bounds["top"])
                        right = min(r["left"] + r["width"] for r in (region, bounds))
                        bottom = min(r["top"] + r["height"] for r in (region, bounds))
                        if right <= left or bottom <= top:
                            return False
                        region = dict(left=left, top=top, width=right-left, height=bottom-top)
                    else:
                        region = bounds
                items = ctx.vision.scan_ocr(region=region)
                texts = (item["text"].strip().casefold() for item in items)
                return any(text == marker if exact else marker in text for text in texts)

            if not poll_until(ctx, deadline, text_visible, interval=0.2, max_interval=0.5):
                if ready_window and not window_visible:
                    raise TimeoutError(f"等待就绪窗口出现在前台超时（{limit}ms），请检查窗口标题和遮挡")
                raise TimeoutError(f"等待指定文字出现超时（{limit}ms）")
            reason = "text_visible"
        elif window_target:
            closing = kind == "window_wait" and target.get("state") == "close"

            def window_ready() -> bool:
                found = find_window(title_pattern=title, process_pattern=proc,
                                    allow_studio_host=bool(target.get("allow_studio_host")))
                return bool(found) != closing

            if not poll_until(ctx, deadline, window_ready):
                raise TimeoutError(f"等待目标窗口{'关闭' if closing else '出现'}超时（{limit}ms）")
            reason = "window_closed" if closing else "window_ready"
        elif patch_target:
            wait_for_patch(ctx, THUMBNAILS_DIR / str(target["ready_patch"]),
                           lambda: self._click_position(target, ctx), deadline)
            reason = "visual_anchor_ready"
        elif self_waiting:
            # The action has its own lookup and timeout. Avoid a second OCR/UIA scan
            # and don't wait for unrelated animations before an explicit target check.
            reason = "next_step_wait"
        else:
            guard = min(raw_ms, max(idle, 2400) if remote else idle)
            watch_region = None
            watch_title = title or str(getattr(ctx, "_last_window_title", "") or "")
            if watch_title or proc:
                try:
                    w = find_window(title_pattern=watch_title, process_pattern=proc)
                    if w and not w.get("minimized"):
                        wr = w.get("rect") or {}
                        if int(wr.get("width") or 0) > 20 and int(wr.get("height") or 0) > 20:
                            watch_region = wr
                except Exception:
                    watch_region = None
            wait_for_screen(
                ctx, deadline, start + guard / 1000, remote,
                not_before=start + floor / 1000, region=watch_region,
            )
            reason = "screen_tiles_stable"

        elapsed = int((time.perf_counter() - start) * 1000)
        saved = max(0, raw_ms - elapsed)
        if saved > 300:
            detail = "下一步自行等待目标" if reason == "next_step_wait" else "满足等待条件"
            log_fn(f"智能等待 {elapsed}ms，{detail}，原停顿 {raw_ms}ms", "info", step.id, step.name)
        return {"slept_ms": elapsed, "smart": True, "reason": reason, "saved_ms": saved}
