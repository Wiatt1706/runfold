from __future__ import annotations
import json
import fnmatch
import random
import stat
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
import os
import subprocess
import time
from typing import Any, Callable, Optional
import httpx

from app.core.ai_bridge import AIBridge
from app.core.approval_engine import approval_manager
from app.core.input_engine import InputEngine, get_clipboard_text, set_clipboard_text, get_cursor_pos
from app.core.vision_engine import VisionEngine, capture_to_file
from app.core.web_engine import WebSession
from app.core.window_engine import (
    UIAEngine,
    activate_window,
    find_window,
    list_windows,
    resolve_coords,
    wait_window,
)
from app.database import db
from app.models import WorkflowSettings, WorkflowStep


class _MouseFacade:
    def __init__(self, inp: InputEngine, ctx_ref: Optional[Any] = None) -> None:
        self._inp = inp
        self._ctx = ctx_ref

    def pos(self) -> tuple[int, int]:
        return get_cursor_pos()

    def move(self, x: int, y: int, human_like: Optional[bool] = None, speed: Optional[float] = None) -> tuple[int, int]:
        return self._inp.move_to(x, y, human_like=human_like, speed=speed)

    def click(
        self,
        x: Optional[int] = None,
        y: Optional[int] = None,
        button: str = "left",
        clicks: int = 1,
        window_title: str = "",
        relative: bool = False,
        jitter_px: int = 0,
    ) -> tuple[int, int]:
        if x is not None and y is not None and relative and window_title:
            x, y = resolve_coords(x, y, window_title=window_title, relative_to_window=True)
        return self._inp.click(x, y, button=button, clicks=clicks, jitter_px=jitter_px)

    def click_card_offset(
        self,
        dx: int = 0,
        dy: int = 0,
        button: str = "left",
        clicks: int = 1,
        fallback_x: Optional[int] = None,
        fallback_y: Optional[int] = None,
    ) -> tuple[int, int]:
        """Click at offset `(dx, dy)` relative to the current active card inside `loop_list`!"""
        card = self._ctx.current_card if self._ctx else None
        if card and card.get("x") is not None and card.get("y") is not None:
            tx = int(card["x"]) + int(dx)
            ty = int(card["y"]) + int(dy)
            return self._inp.click(tx, ty, button=button, clicks=clicks)
        if fallback_x is not None and fallback_y is not None:
            return self._inp.click(int(fallback_x), int(fallback_y), button=button, clicks=clicks)
        raise RuntimeError("当前不在卡片循环内，无法按卡片相对偏移点击")

    def double_click(self, x: Optional[int] = None, y: Optional[int] = None) -> tuple[int, int]:
        return self._inp.click(x, y, button="left", clicks=2)

    def right_click(self, x: Optional[int] = None, y: Optional[int] = None) -> tuple[int, int]:
        return self._inp.click(x, y, button="right", clicks=1)

    def drag(self, x1: int, y1: int, x2: int, y2: int, button: str = "left", duration: float = 0.45) -> None:
        self._inp.drag(x1, y1, x2, y2, button=button, duration_sec=duration)

    def scroll(self, clicks: int = -3, x: Optional[int] = None, y: Optional[int] = None, horizontal: bool = False) -> None:
        self._inp.scroll(clicks=clicks, x=x, y=y, horizontal=horizontal)


class _KeyboardFacade:
    def __init__(self, inp: InputEngine) -> None:
        self._inp = inp

    def press(self, key: str, count: int = 1, hold_ms: int = 0) -> None:
        self._inp.key_press(key, count=count, hold_ms=hold_ms)

    def hotkey(self, keys: str | list[str]) -> None:
        self._inp.hotkey(keys)

    def down(self, key: str) -> None:
        self._inp.key_down(key)

    def up(self, key: str) -> None:
        self._inp.key_up(key)


class _InputFacade:
    def __init__(self, inp: InputEngine) -> None:
        self._inp = inp

    def type(
        self,
        text: str,
        mode: str = "unicode",
        x: Optional[int] = None,
        y: Optional[int] = None,
        clear_before: bool = False,
        press_enter: bool = False,
        char_delay_ms: int = 20,
    ) -> None:
        self._inp.smart_input(
            text=str(text),
            mode=mode,
            click_x=x,
            click_y=y,
            clear_before=clear_before,
            press_enter=press_enter,
            char_delay_ms=char_delay_ms,
        )

    def paste(self, text: str, restore_clipboard: bool = True) -> None:
        self._inp.paste_text(str(text), restore_clipboard=restore_clipboard)

    def get_clipboard(self) -> str:
        return get_clipboard_text()

    def set_clipboard(self, text: str) -> bool:
        return set_clipboard_text(str(text))


class _WindowFacade:
    def list_windows(self) -> list[dict[str, Any]]:
        return list_windows()

    def find(self, title: str = "", process: str = "") -> Optional[dict[str, Any]]:
        return find_window(title_pattern=title, process_pattern=process)

    def activate(self, title: str = "", process: str = "", timeout: float = 5.0, maximize: bool = False) -> dict[str, Any]:
        return activate_window(title_pattern=title, process_pattern=process, timeout_sec=timeout, maximize=maximize)

    def wait(self, title: str = "", process: str = "", state: str = "appear", timeout: float = 15.0) -> Optional[dict[str, Any]]:
        return wait_window(title_pattern=title, process_pattern=process, state=state, timeout_sec=timeout)

    def launch(self, target: str, args: str = "") -> int:
        cmd = f'"{target}" {args}'.strip() if " " in target and not target.startswith('"') else f"{target} {args}".strip()
        proc = subprocess.Popen(cmd, shell=True)
        return proc.pid


class _OCRFacade:
    def __init__(self, vision: VisionEngine) -> None:
        self._v = vision

    def scan_screen(self, region: Optional[dict[str, int]] = None, window_title: str = "", min_conf: float = 0.45) -> list[dict[str, Any]]:
        return self._v.scan_ocr(region=region, window_title=window_title, min_confidence=min_conf)

    def read(self, region: Optional[dict[str, int]] = None, window_title: str = "") -> str:
        return self._v.read_text(region=region, window_title=window_title)

    def find(self, text: str, timeout: float = 6.0, region: Optional[dict[str, int]] = None, window_title: str = "", exact: bool = False, regex: bool = False) -> Optional[dict[str, Any]]:
        return self._v.find_text(query=text, timeout_sec=timeout, region=region, window_title=window_title, exact=exact, use_regex=regex)

    def click_text(self, text: str, timeout: float = 8.0, region: Optional[dict[str, int]] = None, window_title: str = "", exact: bool = False, offset_x: int = 0, offset_y: int = 0) -> dict[str, Any]:
        return self._v.click_text(query=text, timeout_sec=timeout, region=region, window_title=window_title, exact=exact, offset_x=offset_x, offset_y=offset_y)


class _HTTPFacade:
    def __init__(self, ctx: "ExecutionContext") -> None:
        self._ctx = ctx

    def request(
        self,
        method: str,
        url: str,
        headers: Optional[dict[str, str]] = None,
        params: Optional[dict[str, Any]] = None,
        json_body: Any = None,
        timeout: float = 20.0,
    ) -> dict[str, Any]:
        with httpx.Client(timeout=timeout) as client:
            resp = client.request(method.upper(), url, headers=headers, params=params, json=json_body)
            try:
                body: Any = resp.json()
            except Exception:
                body = resp.text
            if not resp.is_success:
                self._ctx.pool.require_review()
            return {"status": resp.status_code, "ok": resp.is_success, "data": body, "headers": dict(resp.headers)}

    def get(self, url: str, **kwargs: Any) -> dict[str, Any]:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, json_body: Any = None, **kwargs: Any) -> dict[str, Any]:
        return self.request("POST", url, json_body=json_body, **kwargs)


@dataclass(eq=False, repr=False)
class _RowClaim:
    row_id: str
    token: str
    review: bool = False


class _PoolFacade:
    """Consumable / Cycle Data Pool & Multidimensional Table API for scripts (`ctx.pool.pop('accounts')`)."""

    def __init__(self, run_id: str) -> None:
        self._run_id = run_id

        # Each entry is scoped to one iteration, never to the process or the whole run.
        self._rows: list[dict[str, dict]] = []
        self._closed = False
        self._claims: list[_RowClaim] = []
        self.claim_count = 0
        self.review_count = 0

    @property
    def has_claim(self) -> bool:
        return bool(self._claims)

    def require_review(self) -> None:
        # An ignored failure inside a nested loop also affects the outer row.
        for claim in self._claims:
            claim.review = True

    @contextmanager
    def acquire(self, name: str, *, reliable: bool, view_id: str, step_id: str = "",
                check_stop: Optional[Callable[[], None]] = None,
                exclude_ids: Optional[set[str]] = None):
        """Share the dispatch boundary between visual loops and Python generators."""
        if self._closed:
            raise RuntimeError("运行已结束，不能继续领取数据")
        if not isinstance(reliable, bool):
            raise ValueError("reliable_consume 只能为布尔值")
        if not reliable:
            item = db.pop_pool_item(name, run_id=self._run_id, view_id=view_id, exclude_ids=exclude_ids)
            if item is not None and exclude_ids is not None and item.get("mode") == "cycle":
                exclude_ids.add(item["id"])
            yield item
            return
        item = db.claim_pool_item(name, self._run_id, view_id=view_id, step_id=step_id)
        if item is None:
            yield None
            return
        # The capability must never enter row snapshots, step results or variables.
        claim = _RowClaim(item["id"], item.pop("claim_token"))
        self._claims.append(claim)
        self.claim_count += 1
        outcome = "available"
        try:
            if check_stop:
                check_stop()
            db.start_pool_claim(claim.token)
            outcome = "review"
            yield item
            if check_stop:
                check_stop()
            if not claim.review:
                outcome = "consumed"
        finally:
            # A script can hold a suspended iterator past the end of its run.
            if claim in self._claims:
                db.finish_pool_claim(claim.token, outcome)
                self._claims.remove(claim)
                if outcome == "review":
                    self.review_count += 1
                    self.require_review()

    def close_claims(self) -> None:
        self._closed = True
        # Suspended generators may still own their stack frames and pop them on close.
        for rows in self._rows:
            rows.clear()
        if self._claims:
            recovered = db.recover_pool_claims(run_id=self._run_id)
            self.review_count += recovered["review"]
            self._claims.clear()

    def _remember(self, name: str, item: dict) -> None:
        if self._rows:
            snapshot = deepcopy(item)
            for key in (name, item.get("pool_id"), item.get("pool_name")):
                if key:
                    self._rows[-1][key] = snapshot

    def current_row_id(self, pool_name: str = "") -> str:
        """Return the active row ID for `pool_name` (or the innermost active pool row) in this iteration."""
        for rows in reversed(self._rows):
            if pool_name and pool_name in rows:
                return str(rows[pool_name].get("id") or "")
            if not pool_name and rows:
                first = next(iter(rows.values()))
                return str(first.get("id") or "")
        return ""

    @contextmanager
    def iteration(self, name: str = "", item: Optional[dict] = None):
        self._rows.append({})
        try:
            if item:
                self._remember(name, item)
            yield
        finally:
            self._rows.pop()

    def read_item(
        self,
        pool_name: str,
        *,
        fresh: bool = False,
        view_id: str = "",
        row_id: str = "",
    ) -> Optional[dict]:
        if self._closed:
            raise RuntimeError("运行已结束，不能继续取用数据")
        if not fresh and not row_id:
            for rows in reversed(self._rows):
                if pool_name in rows:
                    cached = rows[pool_name]
                    if cached.get("mode") == "consume_once":
                        return {**deepcopy(cached), "reused": True}
        item = db.pop_pool_item(pool_name, run_id=self._run_id, view_id=view_id, row_id=row_id)
        if item and not fresh:
            self._remember(pool_name, item)
        return item

    def pop(
        self,
        pool_name: str,
        default: Any = None,
        *,
        fresh: bool = False,
        view_id: str = "",
        row_id: str = "",
    ) -> Any:
        res = self.read_item(pool_name, fresh=fresh, view_id=view_id, row_id=row_id)
        return res["value"] if res else default

    def push(self, pool_name: str, item: Any) -> dict[str, Any]:
        items = item if isinstance(item, list) else [item]
        return db.push_pool_items(pool_name, items)

    def update(
        self,
        pool_name: str,
        cells: Optional[dict[str, Any]] = None,
        *,
        row_id: str = "",
        status: str = "",
        last_error: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        target_row_id = row_id or self.current_row_id(pool_name)
        if not target_row_id:
            raise ValueError(f"未找到数据表「{pool_name or '当前循环'}」对应的记录行 ID")
        if not pool_name:
            pool_name = next((item["pool_id"] for rows in reversed(self._rows)
                              for item in rows.values() if item.get("id") == target_row_id), "")
        claim = next((c for c in reversed(self._claims) if c.row_id == target_row_id), None)
        return db.patch_pool_row(
            pool_name,
            target_row_id,
            cells=cells,
            status=status or None,
            last_error=last_error,
            **({"claim_token": claim.token} if claim else {}),
        )

    def find(
        self,
        pool_name: str,
        field_key: str,
        value: Any = None,
        *,
        op: str = "eq",
        status: str = "",
    ) -> Any:
        rows = db.find_pool_rows(pool_name, field_ident=field_key, op=op, value=value, status=status, limit=1)
        if not rows:
            return None
        return rows[0].get("runtime_value", rows[0].get("value"))

    def remaining(self, pool_name: str) -> int:
        p = db.get_pool(pool_name, include_items=False)
        return int(p["available_count"]) if p else 0


class _ApprovalFacade:
    """Human-in-the-loop Mobile/Desktop approval & captcha helper (`ctx.approval.request(...)`)."""

    def __init__(self, run_id: str, workflow_id: str, workflow_name: str, web_session: WebSession, stop_checker: Callable[[], None],
                 ctx: Optional["ExecutionContext"] = None) -> None:
        self._ctx = ctx
        self._run_id = run_id
        self._workflow_id = workflow_id
        self._workflow_name = workflow_name
        self._web = web_session
        self._stop_checker = stop_checker

    def request(
        self,
        title: str,
        prompt: str = "",
        approval_type: str = "text_input",
        capture_mode: str = "full_screen",
        window_title: str = "",
        web_selector: str = "",
        image_file: str = "",
        region: Optional[dict[str, int]] = None,
        options: Optional[list[str]] = None,
        timeout_sec: int = 300,
        *,
        allow_takeover: bool = False,
        takeover_plan: Optional[dict[str, Any]] = None,
        settings: Optional[WorkflowSettings] = None,
        notify_webhook: str = "",
        step_id: str = "",
        step_name: str = "",
    ) -> dict[str, Any]:
        import importlib
        runner = importlib.import_module("app.core.runner").runner

        handle = runner._get(self._run_id) if self._run_id else None
        takeover = bool(handle and (approval_type == "remote_takeover" or allow_takeover))
        if handle:
            self._stop_checker()
            step_id = step_id or handle.current_step_id
            step_name = step_name or handle.current_step_name
            previous_state = handle.step_states.get(step_id)
            previous_reason = handle.paused_reason

        ticket: dict[str, Any] = {}

        def bind_ticket(record: dict[str, Any]) -> None:
            if not handle or handle.stop_event.is_set():
                return
            ticket.update({
                "id": record["id"], "title": record.get("title", ""),
                "prompt": record.get("prompt", ""), "approval_type": approval_type,
                "resume": review.plan.resume if review else "manual", "connected": False,
            })
            handle.approval_takeover = ticket
            handle.refresh_hud(detail="正在电脑上处理" if ticket.get("local") else f"等待手机处理 · {record.get('title') or step_name}")

        review = None
        if approval_type == "remote_takeover" and takeover_plan is not None:
            from app.core.takeover import TakeoverPlan, TakeoverReview
            from app.core.run_context import StopRequestedError

            if not handle:
                raise StopRequestedError("请通过流程运行器启动手机接管")
            try:
                plan = TakeoverPlan.model_validate(takeover_plan)
            except ValueError as exc:
                raise StopRequestedError("手机接管配置无效，请检查场景与完成条件") from exc
            review = TakeoverReview(
                plan, self._ctx, settings.interruption_rules if settings else [],
                settings.web_stop_text if settings else "",
                release=lambda: runner.finish_takeover(handle),
                restore=lambda: bind_ticket(ticket),
                local=lambda: bool(ticket.get("local")),
            )

        try:
            if handle:
                handle.paused_reason = "approval"
                if step_id:
                    handle.step_states[step_id] = {"status": "waiting_approval"}
                handle.refresh_hud(detail=title or step_name)
            result = approval_manager.request_approval(
                run_id=self._run_id,
                workflow_id=self._workflow_id,
                workflow_name=self._workflow_name,
                title=title,
                prompt=prompt,
                approval_type=approval_type,
                options=options,
                capture_mode=capture_mode,
                window_title=window_title,
                region=region,
                web_selector=web_selector,
                image_file=image_file,
                web_session=self._web,
                step_id=step_id,
                step_name=step_name,
                timeout_sec=timeout_sec,
                notify_webhook=notify_webhook,
                stop_checker=self._stop_checker,
                on_created=bind_ticket if takeover else None,
                takeover_active=(lambda: runner.is_remote_connected_for(self._run_id)) if takeover else None,
                review=review,
            )
            if self._ctx and result.get("approved") is False:
                self._ctx.pool.require_review()
            return result
        except TimeoutError as exc:
            if review:
                raise StopRequestedError(str(exc)) from exc
            raise
        finally:
            if handle:
                if takeover:
                    handle.approval_takeover = None
                    runner.disconnect_remote_for(self._run_id)
                if handle.human_guard:
                    handle.human_guard.arm_grace(0.75)
                if handle.paused_reason == "approval":
                    handle.paused_reason = previous_reason
                if step_id:
                    if previous_state is None:
                        handle.step_states.pop(step_id, None)
                    else:
                        handle.step_states[step_id] = previous_state
                handle.refresh_hud()


class _AIFacade:
    """Facade over AIBridge exposing single-turn LLM/Vision and bounded autonomous `ctx.ai.agent(...)`."""

    def __init__(self, bridge: AIBridge, ctx_ref: "ExecutionContext") -> None:
        self._bridge = bridge
        self._ctx = ctx_ref

    def ask(self, *args: Any, **kwargs: Any) -> Any:
        return self._bridge.ask(*args, **kwargs)

    def see(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return self._bridge.see(*args, **kwargs)

    def chat_with_tools(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return self._bridge.chat_with_tools(*args, **kwargs)

    def run_tool_loop(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return self._bridge.run_tool_loop(*args, **kwargs)

    def agent(
        self,
        goal: str,
        *,
        success_criteria: str = "",
        scope: str = "auto",
        max_steps: int = 12,
        stagnation_limit: int = 3,
        allow_human_fallback: bool = True,
        allow_pool_access: bool = True,
        use_skill_cache: bool = True,
        fail_if_unsuccessful: bool = False,
        vision_mode: str = "always",
        model: str = "",
        window_title: str = "",
    ) -> dict[str, Any]:
        from app.core.ai_agent import run_bounded_agent
        from app.core.run_context import AgentStepError
        import importlib
        runner = importlib.import_module("app.core.runner").runner

        handle = runner._get(self._ctx.run_id) if self._ctx.run_id else None
        namespace = self._ctx._workflow_id or self._ctx.run_id
        if getattr(handle, "version_id", ""):
            namespace = f"{handle.version_id}:{namespace}"
        result = run_bounded_agent(
            self._ctx,
            goal=goal,
            cache_namespace=f"sdk:{namespace}:{handle.current_step_id if handle else ''}",
            success_criteria=success_criteria,
            scope=scope,
            max_steps=max_steps,
            stagnation_limit=stagnation_limit,
            allow_human_fallback=allow_human_fallback,
            allow_pool_access=allow_pool_access,
            use_skill_cache=use_skill_cache,
            vision_mode=vision_mode,
            model=model,
            window_title=window_title,
            log_fn=self._ctx._log_fn,
            reserve_web_action=self._ctx._reserve_web_action,
        )
        if result.get("needs_review") or not result.get("success"):
            self._ctx.pool.require_review()
        if fail_if_unsuccessful and not result.get("success"):
            raise AgentStepError(result)
        return result


class ExecutionContext:
    """The unified `ctx` SDK injected into all Python dynamic scripts and embedded code steps."""

    def __init__(
        self,
        run_id: str,
        variables: dict[str, Any],
        secrets_map: dict[str, str],
        input_engine: InputEngine,
        vision_engine: VisionEngine,
        uia_engine: UIAEngine,
        web_session: WebSession,
        ai_bridge: AIBridge,
        log_fn: Callable[[str, str], None],
        stop_checker: Callable[[], None],
        call_workflow_fn: Optional[Callable[..., dict[str, Any]]] = None,
        workflow_id: str = "",
        workflow_name: str = "",
        card_stack: Optional[list[dict[str, Any]]] = None,
        last_window_title: str = "",
        call_stack: Optional[list[str]] = None,
        global_vars: Optional[dict[str, Any]] = None,
        reserve_web_action: Callable[[], None] | None = None,
    ) -> None:
        self.run_id = run_id
        self._workflow_id = workflow_id
        self._reserve_web_action = reserve_web_action
        self.vars = variables
        self.secrets = secrets_map
        self.env = dict(os.environ)
        # 全局变量 / 密钥始终跨流程可见（与父流程局部变量无关）
        self.globals: dict[str, Any] = dict(global_vars or {})

        self._input_engine = input_engine
        self._card_stack: list[dict[str, Any]] = card_stack if card_stack is not None else []
        self._last_window_title: str = last_window_title
        self._call_stack: list[str] = list(call_stack) if call_stack is not None else ([workflow_id] if workflow_id else [])
        self.mouse = _MouseFacade(input_engine, ctx_ref=self)
        self.keyboard = _KeyboardFacade(input_engine)
        self.input = _InputFacade(input_engine)
        self.window = _WindowFacade()
        self.uia = uia_engine
        self.vision = vision_engine
        self.ocr = _OCRFacade(vision_engine)
        self.web = web_session
        self.ai = _AIFacade(ai_bridge, self)
        self.http = _HTTPFacade(self)
        self.pool = _PoolFacade(run_id)
        self.approval = _ApprovalFacade(run_id, workflow_id, workflow_name, web_session, stop_checker, self)

        self._log_fn = log_fn
        self._stop_checker = stop_checker
        self._call_workflow_fn = call_workflow_fn
        self._previous_entries: dict[str, int] = {}

    def find_file(self, directory: str, pattern: str, recursive: bool = True,
                  mode: str = "unique", open_result: bool = False, timeout_sec: float = 30) -> str | list[str]:
        """Search an explicit local directory, without following junctions or links."""
        root = os.path.expanduser(os.path.expandvars(directory.strip()))
        pattern = pattern.strip()
        if not os.path.isabs(root) or (os.name == "nt" and not os.path.splitdrive(root)[0]) or not os.path.isdir(root):
            raise ValueError("请填写存在的绝对目录路径")
        if not pattern or any(ch in pattern for ch in "/\\:"):
            raise ValueError("请填写文件名或通配符，目录请单独设置")
        if mode not in ("unique", "newest", "all") or (open_result and mode == "all"):
            raise ValueError("打开文件时请选择唯一匹配或最新文件")
        deadline = time.monotonic() + max(0.1, timeout_sec)
        pending = [root]
        matches: list[str] = []
        newest = -1
        skipped = 0

        def check() -> None:
            self.check_stop()
            if time.monotonic() >= deadline:
                raise TimeoutError("文件检索超时，请缩小搜索目录或增加超时时间")

        while pending:
            check()
            folder = pending.pop()
            try:
                with os.scandir(folder) as entries:
                    for i, entry in enumerate(entries):
                        if i % 64 == 0:
                            check()
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if recursive and not (getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
                                                  & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                                pending.append(entry.path)
                            continue
                        if not fnmatch.fnmatch(entry.name, pattern) or not entry.is_file(follow_symlinks=False):
                            continue
                        if mode == "newest":
                            stamp = entry.stat(follow_symlinks=False).st_mtime_ns
                            if not matches or stamp > newest or (stamp == newest and entry.path < matches[0]):
                                newest = stamp
                                matches = [entry.path]
                        else:
                            matches.append(entry.path)
                            if mode == "unique" and len(matches) > 1:
                                raise ValueError("匹配到多个文件，未打开。请缩小范围或选择最新文件")
                            if len(matches) > 500:
                                raise ValueError("匹配超过 500 个文件，请缩小检索范围")
            except (PermissionError, FileNotFoundError):
                skipped += 1
        check()
        if skipped:
            self.log(f"检索时跳过 {skipped} 个无法读取或已移动的目录", "warn")
        if not matches:
            raise FileNotFoundError(f"未找到匹配文件 {pattern}")
        if mode == "all":
            return sorted(matches, key=str.casefold)
        if open_result:
            os.startfile(matches[0])
        return matches[0]

    def choose_entry(self, entries: list[Optional[str]], key: str, avoid_repeat: bool = True,
                     save_to: str = "entry") -> int:
        indices = [i for i, name in enumerate(entries, 1) if name is not None]
        if not indices:
            raise ValueError("随机入口中没有已启用的候选步骤")
        previous = self._previous_entries.get(key)
        if avoid_repeat and len(indices) > 1 and previous in indices:
            indices.remove(previous)
        index = random.choice(indices)
        self._previous_entries[key] = index
        if save_to:
            self.vars[save_to] = {"index": index, "name": entries[index - 1]}
        return index

    @contextmanager
    def step_group(self):
        """A sequential group is a single candidate inside a random choice."""
        yield

    def log(self, message: Any, level: str = "info") -> None:
        self._log_fn(str(message), level)

    def check_stop(self) -> None:
        self._stop_checker()

    def wait_ready(self, **options: Any) -> dict[str, Any]:
        """Use the same readiness checks in a Python step and in the visual editor."""
        import importlib
        runner = importlib.import_module("app.core.runner").runner
        from app.models import WorkflowSettings
        step = WorkflowStep(type="wait", params={**options, "smart_wait": True})
        return runner._execute_step_core(step, self, WorkflowSettings(), None, 0)

    def sleep(self, seconds: float) -> None:
        end = time.perf_counter() + max(0.0, float(seconds))
        while True:
            self._stop_checker()
            rem = end - time.perf_counter()
            if rem <= 0:
                break
            time.sleep(min(0.05, rem))

    def screenshot(self, filename: Optional[str] = None, region: Optional[dict[str, int]] = None, window_title: str = "") -> dict[str, Any]:
        return capture_to_file(filename=filename, region=region, window_title=window_title)

    @property
    def current_card(self) -> Optional[dict[str, Any]]:
        return self._card_stack[-1] if self._card_stack else None

    def resolve_var_path(self, path: str) -> Any:
        """Resolve dotted variable path like `row.keyword`, `card_text`, or `{{row.price}}`."""
        key = str(path or "").strip()
        if key.startswith("{{") and key.endswith("}}"):
            key = key[2:-2].strip()
        if not key:
            return ""
        if key in self.vars:
            return self.vars[key]
        parts = key.split(".")
        cur: Any = self.vars
        for part in parts:
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            elif isinstance(cur, list) and part.isdigit() and 0 <= int(part) < len(cur):
                cur = cur[int(part)]
            else:
                return ""
        return cur

    def check_var(self, var_name: str, op: str = "contains", target: Any = "") -> bool:
        """Unified zero-code variable condition evaluator (identical in Steps Flow & Python Code)."""
        import re as _re

        val = self.resolve_var_path(var_name)
        sval = "" if val is None else str(val)
        stgt = "" if target is None else str(target)
        o = (op or "contains").strip().lower()

        if o == "not_empty":
            return bool(sval.strip())
        if o == "is_empty":
            return not bool(sval.strip())
        if o == "contains":
            return stgt in sval
        if o == "not_contains":
            return stgt not in sval
        if o == "contains_any":
            kws = [k.strip() for k in stgt.replace("，", ",").split(",") if k.strip()]
            return any(k in sval for k in kws)
        if o == "not_contains_any":
            kws = [k.strip() for k in stgt.replace("，", ",").split(",") if k.strip()]
            return not any(k in sval for k in kws)
        if o == "equals":
            return sval.strip() == stgt.strip()
        if o == "not_equals":
            return sval.strip() != stgt.strip()
        if o == "regex":
            try:
                return bool(_re.search(stgt, sval, _re.IGNORECASE))
            except Exception:
                return False
        if o in ("gt", "gte", "lt", "lte"):
            def _to_num(x: str) -> Optional[float]:
                m = _re.search(r"[-+]?\d+(?:\.\d+)?", x.replace(",", ""))
                return float(m.group(0)) if m else None

            n1, n2 = _to_num(sval), _to_num(stgt)
            if n1 is None or n2 is None:
                return False
            if o == "gt":
                return n1 > n2
            if o == "gte":
                return n1 >= n2
            if o == "lt":
                return n1 < n2
            return n1 <= n2
        return bool(val)

    def check_screen_text(
        self,
        query: str,
        match_mode: str = "exists",
        region: Optional[dict[str, int]] = None,
        current_card: bool = False,
        window_title: str = "",
        exact: bool = False,
    ) -> bool:
        """Live OCR text presence check (optionally scoped to the active loop card's bounding box!)."""
        eff_region = region
        if current_card and self.current_card and self.current_card.get("region"):
            eff_region = self.current_card["region"]
        txt = self.vision.read_text(region=eff_region, window_title="" if eff_region else window_title, clean_mode="single_line")
        kws = [k.strip() for k in str(query or "").replace("，", ",").split(",") if k.strip()]
        if not kws:
            matched = bool(txt.strip())
        elif exact:
            matched = any(txt.strip().lower() == k.lower() for k in kws)
        else:
            matched = any(k.lower() in txt.lower() for k in kws)
        return (not matched) if match_mode == "not_exists" else matched

    def check_image(
        self,
        template: str,
        confidence: float = 0.82,
        match_mode: str = "exists",
        region: Optional[dict[str, int]] = None,
        current_card: bool = False,
        window_title: str = "",
    ) -> bool:
        """Live OpenCV template check (optionally scoped to the active loop card's bounding box!)."""
        eff_region = region
        if current_card and self.current_card and self.current_card.get("region"):
            eff_region = self.current_card["region"]
        found = bool(
            self.vision.find_image(
                template=template,
                confidence=confidence,
                region=eff_region,
                window_title="" if eff_region else window_title,
                find_all=False,
            )
        )
        return (not found) if match_mode == "not_exists" else found

    def check_web(
        self,
        selector: str,
        match_mode: str = "exists",
        target: str = "",
        within_current_card: bool = False,
        wait_ms: int = 0,
    ) -> bool:
        """
        Live CDP DOM check (optionally scoped inside the active web card, with optional bounded `wait_ms` poll).
        Supports `match_mode`:
          - `visible` / `not_visible`: checks real rendered visibility (width/height > 0, not display:none/hidden)
          - `exists` / `not_exists`: checks DOM attachment count
          - `text_contains` / `text_not_contains`: checks inner_text (preferring visible matched node)
        """
        sel = str(selector or "").strip()
        if not sel:
            return False
        mm = str(match_mode or "exists").strip().lower()
        budget_s = max(0.0, min(30.0, int(wait_ms or 0) / 1000.0))
        deadline = time.monotonic() + budget_s

        def _probe_once() -> bool:
            try:
                page = self.web._ensure_page()
                card = self.current_card if within_current_card else None
                p_sel = str(card.get("selector", "")).strip() if card else ""
                p_idx = card.get("index") if card else None
                p_uid = str(card.get("uid", "")).strip() if card else ""

                if within_current_card and card and (p_uid or (p_sel and p_idx is not None)):
                    locs = [
                        self.web._locator_all(
                            page, sel, parent_selector=p_sel, parent_index=p_idx, parent_uid=p_uid
                        )
                    ]
                else:
                    main, frames = self.web._scopes_for(page, sel)
                    locs = [main[0]] + [fr[0] for fr in frames]

                total_cnt = 0
                first_vis = None
                first_any = None
                any_vis = False
                for loc in locs:
                    try:
                        cnt = loc.count()
                    except Exception:
                        continue
                    if cnt <= 0:
                        continue
                    total_cnt += cnt
                    if first_any is None:
                        first_any = loc.first
                    if mm in ("visible", "not_visible", "text_contains", "text_not_contains"):
                        vis, status = self.web._first_visible_with_status(loc)
                        if vis is not None:
                            any_vis = True
                            if first_vis is None:
                                first_vis = vis
                        elif status == "unknown":
                            any_vis = True
                            if first_vis is None:
                                first_vis = loc.first

                if mm == "not_exists":
                    return total_cnt == 0
                if mm == "exists":
                    return total_cnt > 0
                if mm == "visible":
                    return any_vis
                if mm == "not_visible":
                    return not any_vis
                if total_cnt == 0:
                    return False
                if mm in ("text_contains", "text_not_contains"):
                    node = first_vis if first_vis is not None else first_any
                    txt = ((node.inner_text(timeout=2000) if node is not None else "") or "").strip()
                    has = str(target or "") in txt
                    return (not has) if mm == "text_not_contains" else has
                return total_cnt > 0
            except Exception:
                return mm in ("not_exists", "not_visible")

        while True:
            self._stop_checker()
            if _probe_once():
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.12)

    def iter_pool(
        self,
        pool_name: str,
        max_items: int = 50,
        *,
        view_id: str = "",
        reliable_consume: bool = False,
        single_pass: bool = True,
        item_var: str = "row",
    ):
        """Yield parsed items from a Data Pool / Table up to `max_items` (0 = up to 500)."""
        from app.core.run_context import _LoopFrame

        cap = 500 if int(max_items or 0) <= 0 else max(1, min(500, int(max_items)))
        var_key = str(item_var or "row").strip() or "row"
        seen_cycle_ids: Optional[set[str]] = set() if single_pass else None
        frame = _LoopFrame(self, var_key)
        try:
            for idx in range(cap):
                self._stop_checker()
                with self.pool.acquire(
                    pool_name,
                    reliable=reliable_consume,
                    view_id=view_id,
                    check_stop=self._stop_checker,
                    exclude_ids=seen_cycle_ids,
                ) as item:
                    if item is None:
                        break
                    val = item["value"]
                    if isinstance(val, str):
                        s = val.strip()
                        if (s.startswith("{") and s.endswith("}")) or (s.startswith("[") and s.endswith("]")):
                            try:
                                val = json.loads(s)
                            except ValueError:
                                pass
                    self.vars["loop_index"] = idx
                    self.vars[var_key] = val
                    self.vars[f"{var_key}_id"] = item["id"]
                    self.vars[f"{var_key}_remaining"] = item["remaining"]
                    frame.sync()
                    with self.pool.iteration(pool_name, item):
                        yield val
        finally:
            frame.close()

    def iter_lines(self, items: Any, max_items: int = 50, *, item_var: str = "kw"):
        """Yield non-empty items from a list or newline/comma-separated text up to `max_items`."""
        from app.core.run_context import _LoopFrame

        cap = 500 if int(max_items or 0) <= 0 else max(1, min(500, int(max_items)))
        var_key = str(item_var or "kw").strip() or "kw"
        if isinstance(items, str):
            raw_list = [ln.strip() for ln in items.replace("\r\n", "\n").splitlines() if ln.strip()]
        elif isinstance(items, list):
            raw_list = list(items)
        else:
            raw_list = list(items) if items else []
        frame = _LoopFrame(self, var_key)
        try:
            for idx, it in enumerate(raw_list[:cap]):
                self._stop_checker()
                self.vars["loop_index"] = idx
                self.vars[var_key] = it
                frame.sync()
                with self.pool.iteration():
                    yield it
        finally:
            frame.close()

    def iter_list(self, source_mode: str = "web_cards", **params: Any):
        """Generator version of `loop_list` for embedded/pure Python scripts (`for card in ctx.iter_list(...)`)."""
        from app.core.list_filter import normalize_filter, split_items
        from app.core.run_context import _LoopFrame, _restore_loop_scope_after_children

        item_var = str(params.get("item_var") or "card_text").strip() or "card_text"
        click_before = params.get("click_before_children", True) is not False
        click_inner = str(params.get("click_inner") or "").strip()
        after_wait_ms = max(0, int(params.get("after_click_wait_ms", 600) or 0))
        dedupe = params.get("dedupe", True) is not False
        auto_scroll = params.get("auto_scroll", True) is not False
        scroll_delta_y = int(params.get("scroll_delta_y", 650) or 650)
        scroll_wait_ms = max(200, int(params.get("scroll_wait_ms", 900) or 900))
        raw_max = int(params.get("max_items", 30) if params.get("max_items") not in (None, "") else 30)
        cap = 500 if raw_max <= 0 else max(1, min(500, raw_max))
        return_mode = str(params.get("return_mode") or "none").strip()
        filter_spec = normalize_filter(params.get("filter"))

        if source_mode != "web_cards":
            raise ValueError(f"ctx.iter_list 生成器当前仅支持 source_mode='web_cards'，可视化步骤支持 {source_mode}")
        selector = str(params.get("selector") or "").strip()
        if not selector:
            raise ValueError("ctx.iter_list 缺少 selector 参数")

        frame = _LoopFrame(self, item_var)
        list_page = self.web._ensure_page()
        seen_fps: set[str] = set()
        nodupe_keys: set[str] = set()
        epoch = 0
        empty_scrolls = 0
        processed = 0
        try:
            while processed < cap:
                self._stop_checker()
                if list_page and not list_page.is_closed():
                    self.web._page = list_page
                self.web.park_mouse_neutral()
                items = self.web.query_list_items(selector)
                if not items:
                    break
                passed_items, _ = split_items(items, filter_spec)
                target = None
                if dedupe:
                    for it in passed_items:
                        if it["fingerprint"] not in seen_fps:
                            target = it
                            break
                else:
                    for it in passed_items:
                        k = f"{epoch}:{it['index']}:{it['fingerprint']}"
                        if k not in nodupe_keys:
                            nodupe_keys.add(k)
                            target = it
                            break
                if target is None:
                    if auto_scroll and empty_scrolls < 2:
                        empty_scrolls += 1
                        epoch += 1
                        if self._reserve_web_action:
                            self._reserve_web_action()
                        moved = self.web.scroll_list_aligned(selector=selector, delta_y=scroll_delta_y)
                        self.sleep(scroll_wait_ms / 1000.0)
                        if not moved and empty_scrolls >= 2:
                            break
                        continue
                    break

                empty_scrolls = 0
                seen_fps.add(target["fingerprint"])
                self.vars["loop_index"] = processed
                self.vars["card_index"] = processed + 1
                self.vars[item_var] = target["text"]
                self.vars["item_index"] = processed + 1
                self.vars["item_href"] = target.get("href", "")
                self.vars["item_id"] = target.get("did", "")
                self.vars["item_attrs"] = target.get("attrs", {})
                frame.sync()

                known_pages = set(self.web._context.pages) if getattr(self.web, "_context", None) else set()
                list_url_before = ""
                try:
                    list_url_before = list_page.url if list_page else ""
                except Exception:
                    pass

                card_rect = {
                    "left": int(target.get("left", 0) or 0),
                    "top": int(target.get("top", 0) or 0),
                    "width": int(target.get("width", 0) or 0),
                    "height": int(target.get("height", 0) or 0),
                }
                self._card_stack.append({
                    "x": card_rect["left"] + card_rect["width"] // 2,
                    "y": card_rect["top"] + card_rect["height"] // 2,
                    "region": card_rect if card_rect["width"] > 0 else None,
                    "selector": selector,
                    "index": target.get("dom_index", target["index"]),
                    "uid": target.get("uid", ""),
                    "text": target["text"],
                    "href": target.get("href", ""),
                    "id": target.get("did", ""),
                    "attrs": target.get("attrs", {}),
                })
                pre_win = self._last_window_title
                try:
                    if click_before:
                        if self._reserve_web_action:
                            self._reserve_web_action()
                        self.web.click_nth(
                            selector, target.get("dom_index", target["index"]),
                            uid=target.get("uid", ""), inner=click_inner,
                        )
                        if after_wait_ms > 0:
                            self.sleep(after_wait_ms / 1000.0)
                    else:
                        self.web.center_nth(selector, target.get("dom_index", target["index"]), uid=target.get("uid", ""))
                    with self.pool.iteration():
                        yield target["text"]
                    processed += 1
                finally:
                    if self._card_stack:
                        self._card_stack.pop()
                    if return_mode in ("close_new_tab", "browser_back", "auto"):
                        self.web.return_to_list_page(
                            list_page,
                            return_mode=return_mode,
                            known_pages=known_pages,
                            list_url_before=list_url_before,
                        )
                    _restore_loop_scope_after_children(self, list_page, pre_win)
        finally:
            frame.close()

    def call_workflow(self, workflow_id: str, variables: Optional[dict[str, Any]] = None, save_to: str = "") -> dict[str, Any]:
        """调用子流程。声明了输入契约的子流程只接收自己声明的参数，返回值只含声明的输出。

        save_to 非空时，返回值整体存入该变量（不再平铺回当前作用域）。
        """
        if not self._call_workflow_fn:
            raise RuntimeError("当前上下文不支持调用子流程")
        return self._call_workflow_fn(workflow_id, variables or {}, save_to)


from app.core.code_sync import python_to_steps, steps_to_python  # noqa: E402,F401
