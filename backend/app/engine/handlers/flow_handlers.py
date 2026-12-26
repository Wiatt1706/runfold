"""Control-flow, HTTP, approval, sub-workflow, logging, and Python script step handlers."""
from __future__ import annotations

import json
import random
from typing import Any, Callable

from app.core.run_context import (
    SkipRemainingError,
    StopRequestedError,
    TakeoverRecordError,
    _LoopBreakSignal,
    _LoopContinueSignal,
    _TEMPLATE_RE,
    render_template,
)
from app.core.runtime_display import display_text
from app.core.web_engine import WebAccessRestricted
from app.core.workflow_contract import parse_args
from app.engine.step_registry import step_registry


@step_registry.register("human_approval")
def handle_human_approval(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    save_var = str(p.get("save_to") or "captcha_code")
    if bool(p.get("auto_approve", False)):
        ctx.vars[save_var] = str(p.get("auto_approve_text") or "")
        ctx.vars[f"{save_var}_approved"] = True
        log_fn(f"⚡ 审批「{p.get('title', step.name)}」已设为自动放行，跳过人工确认继续执行", "info", step.id, step.name)
        return {"approved": True, "auto_approved": True, "text": ctx.vars[save_var], "save_to": save_var}

    apr_type = str(p.get("approval_type", "text_input"))
    log_fn(
        f"📱 已发送{'远程接管屏幕' if apr_type == 'remote_takeover' else '审批/人工协助'}请求至手机端「{p.get('title', step.name)}」，挂起等待处理...",
        "warn",
        step.id,
        step.name,
    )

    opts = p.get("options") or []
    if isinstance(opts, str):
        opts = [o.strip() for o in opts.split(",") if o.strip()]

    apr_res = ctx.approval.request(
        title=str(p.get("title") or step.name),
        prompt=str(p.get("prompt", "")),
        approval_type=apr_type,
        allow_takeover=p.get("allow_takeover", True) is not False,
        takeover_plan=p.get("takeover_plan"),
        settings=settings,
        options=opts,
        capture_mode=str(p.get("capture_mode") or "full_screen"),
        window_title=str(p.get("window_title", "")),
        region=p.get("region"),
        web_selector=str(p.get("web_selector", "")),
        image_file=str(p.get("image_file", "")),
        step_id=step.id,
        step_name=step.name,
        timeout_sec=int(p.get("timeout_sec", 300)),
        notify_webhook=str(p.get("notify_webhook", "")),
    )

    approved_flag = bool(apr_res.get("approved", False))
    ctx.vars[save_var] = apr_res.get("text", "")
    ctx.vars[f"{save_var}_approved"] = approved_flag
    ctx.vars["_card_human_reviewed"] = True
    ctx.vars["_card_human_decision"] = "已批准" if approved_flag else "已拒绝跳过"
    if apr_res.get("point"):
        ctx.vars[f"{save_var}_point"] = apr_res["point"]
    if apr_res.get("extra_vars"):
        ctx.vars.update(apr_res["extra_vars"])

    if not apr_res.get("approved", True):
        on_reject = str(p.get("on_reject", "fail"))
        if on_reject == "skip_item":
            if getattr(ctx, "_loop_frames", None):
                log_fn(f"⏭ 审批「{p.get('title')}」未通过，已跳过当前循环项继续下一条", "warn", step.id, step.name)
                raise _LoopContinueSignal()
            raise SkipRemainingError(f"审批「{p.get('title')}」被拒绝，结束流程")
        if on_reject == "skip_remaining":
            raise SkipRemainingError(f"审批「{p.get('title')}」被拒绝，结束流程")
        if on_reject == "fail":
            raise RuntimeError(f"审批「{p.get('title')}」被人工拒绝")
        return apr_res

    if apr_type == "click_point" and p.get("auto_click_point") and apr_res.get("point"):
        pt = apr_res["point"]
        if pt.get("is_web_viewport"):
            ctx.web._ensure_page().mouse.click(int(pt["x"]), int(pt["y"]))
        else:
            ctx._input_engine.click(int(pt["x"]), int(pt["y"]))
        log_fn(f"已自动点击手机端标定的坐标 ({pt['x']}, {pt['y']})", "success", step.id, step.name)

    reply = (
        apr_type == "text_input"
        and apr_res.get("text") != "remote_takeover_done"
        and not (apr_res.get("extra_vars") or {}).get("taken_over")
    )
    if reply and p.get("auto_input_selector") and apr_res.get("text"):
        ctx.web.input_text(
            str(p["auto_input_selector"]),
            str(apr_res["text"]),
            input_mode="fill",
            clear_before=bool(p.get("clear_before", True)),
            press_enter=bool(p.get("press_enter", False)),
        )
    elif reply and p.get("auto_type_desktop") and apr_res.get("text"):
        tx = int(p["target_x"]) if p.get("target_x") not in (None, "") else None
        ty = int(p["target_y"]) if p.get("target_y") not in (None, "") else None
        ctx._input_engine.smart_input(
            str(apr_res["text"]),
            mode="auto",
            click_x=tx,
            click_y=ty,
            clear_before=bool(p.get("clear_before", False)),
            press_enter=bool(p.get("press_enter", False)),
        )

    log_fn(f"✅ 收到客户端回传：{save_var} = {apr_res.get('text') or apr_res.get('point') or '已批准'}", "success", step.id, step.name)
    return apr_res


@step_registry.register("random_choice", "step_group")
def handle_group_or_choice(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], depth: int = 0, workflow_id: str = "", **_: Any) -> Any:
    children = step.children
    result: dict[str, Any] = {}
    is_choice = step.type == "random_choice"
    if is_choice:
        selected = ctx.choose_entry(
            [s.name if s.enabled else None for s in children],
            step.id,
            avoid_repeat=bool(p.get("avoid_repeat", True)),
            save_to=str(p.get("save_to", "entry")).strip(),
        )
        child = children[selected - 1]
        children = [child]
        result = {"index": selected, "name": child.name}
        log_fn(f"随机选中第 {selected} 个入口「{child.name}」", "info", step.id, step.name)
        if handle:
            handle.entry_path.append(f"入口 {selected} · {display_text(child.name)}")
    try:
        executor._run_steps_list(children, ctx, settings, handle, log_fn, depth + 1, workflow_id=workflow_id)
    finally:
        if handle and is_choice:
            handle.entry_path.pop()
    return result


@step_registry.register("wait")
def handle_wait(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], next_step: Any = None, **_: Any) -> Any:
    use_smart = bool(p.get("smart_wait", False))
    raw_ms = int(p.get("ms", 1000))
    min_ms = p.get("min_ms")
    max_ms = p.get("max_ms")
    if "smart_wait" not in p and getattr(settings, "smart_pacing", True) and raw_ms >= 1500 and min_ms in (None, "") and max_ms in (None, ""):
        use_smart = True
    if use_smart:
        return executor._execute_smart_wait(p, raw_ms, next_step, ctx, log_fn, step)
    ms = random.randint(int(min_ms), max(int(min_ms), int(max_ms))) if min_ms not in (None, "") and max_ms not in (None, "") else raw_ms
    ctx.sleep(ms / 1000.0)
    return {"slept_ms": ms}


@step_registry.register("set_var")
def handle_set_var(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    key = str(p.get("key", "var1"))
    val = executor._eval_expr(str(raw_params.get("value", "")), ctx) if p.get("is_expression") else p.get("value", "")
    ctx.vars[key] = val
    return {key: val}


@step_registry.register("loop_control")
def handle_loop_control(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    act = str(p.get("action") or "continue").strip().lower()
    if act == "break":
        log_fn("⏹ 触发跳出当前循环 (break)", "info", step.id, step.name)
        if handle:
            handle.step_states[step.id] = {"status": "ok", "duration_ms": 0}
        raise _LoopBreakSignal()
    log_fn("⏭ 跳过本轮剩余步骤，继续下一项 (continue)", "info", step.id, step.name)
    if handle:
        handle.step_states[step.id] = {"status": "ok", "duration_ms": 0}
    raise _LoopContinueSignal()


def _race_spec_for_step(step: Any, ctx: Any) -> dict[str, Any] | None:
    """Derive a non-blocking readiness probe spec from a `wait_any` child step."""
    if not getattr(step, "enabled", True):
        return None
    target = step
    if step.type == "step_group":
        target = next((c for c in (step.children or []) if getattr(c, "enabled", True)), None)
        if target is None:
            return None
    tp = render_template(target.params or {}, ctx.vars, ctx.secrets)
    t = target.type
    name = str(step.name or t)
    if t == "condition_if":
        return {"kind": "condition", "name": name, **tp}
    if t.startswith("web_") and tp.get("selector"):
        return {"kind": "web", "name": name, "selector": tp["selector"], "match_mode": tp.get("state") or "visible"}
    if t.startswith("uia_") and any((tp.get("control_name"), tp.get("automation_id"), tp.get("control_type"))):
        return {
            "kind": "uia",
            "name": name,
            "window_title": tp.get("window_title", ""),
            "process_name": tp.get("process_name", ""),
            "control_name": tp.get("control_name", ""),
            "automation_id": tp.get("automation_id", ""),
            "control_type": tp.get("control_type", ""),
        }
    if t == "ocr_click" and tp.get("query"):
        return {
            "kind": "ocr",
            "name": name,
            "query": tp["query"],
            "region": tp.get("region"),
            "window_title": tp.get("window_title", ""),
            "exact": bool(tp.get("exact", False)),
            "use_regex": bool(tp.get("use_regex", False)),
        }
    if t in ("image_click", "image_wait") and tp.get("template"):
        return {
            "kind": "image",
            "name": name,
            "template": tp["template"],
            "confidence": float(tp.get("confidence", 0.82) or 0.82),
            "region": tp.get("region"),
            "window_title": tp.get("window_title", ""),
        }
    if t in ("window_activate", "window_wait") and (tp.get("title_pattern") or tp.get("process_pattern")):
        return {
            "kind": "window",
            "name": name,
            "title_pattern": tp.get("title_pattern", ""),
            "process_pattern": tp.get("process_pattern", ""),
            "state": tp.get("state", "appear"),
        }
    return None


@step_registry.register("try_catch")
def handle_try_catch(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], depth: int = 0, workflow_id: str = "", **_: Any) -> Any:
    error_var = str(p.get("error_var") or "last_error").strip() or "last_error"
    rethrow = bool(p.get("rethrow", False))
    on_claim_error = str(p.get("on_claim_error") or "review").strip().lower()
    try:
        if step.children:
            executor._run_steps_list(step.children, ctx, settings, handle, log_fn, depth + 1, workflow_id=workflow_id)
        return {"caught": False}
    except (StopRequestedError, SkipRemainingError, TakeoverRecordError, _LoopBreakSignal, _LoopContinueSignal):
        raise
    except Exception as err:
        err_info = {"message": str(err), "type": type(err).__name__}
        ctx.vars[error_var] = err_info
        ctx.vars[f"{error_var}_message"] = str(err)
        pool = getattr(ctx, "pool", None)
        if pool and getattr(pool, "has_claim", False) and on_claim_error != "handled":
            pool.require_review()
        log_fn(f"⚠ 异常捕获 [{err_info['type']}]：{err_info['message']}，转入补偿分支", "warn", step.id, step.name)
        if step.else_children:
            executor._run_steps_list(step.else_children, ctx, settings, handle, log_fn, depth + 1, workflow_id=workflow_id)
        if rethrow:
            raise
        return {"caught": True, "error": err_info}


@step_registry.register("wait_any")
def handle_wait_any(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], depth: int = 0, workflow_id: str = "", **_: Any) -> Any:
    children = step.children or []
    specs = [_race_spec_for_step(child, ctx) for child in children]
    timeout_sec = float(p.get("timeout_sec", 15.0) or 15.0)
    poll_ms = int(p.get("poll_ms", 250) or 250)
    on_timeout = str(p.get("on_timeout") or "fail").strip().lower()
    save_to = str(p.get("save_to") or "race_winner").strip()

    winner = ctx.wait_any(
        specs,
        timeout_sec=timeout_sec,
        poll_ms=poll_ms,
        on_timeout=on_timeout,
        save_to=save_to,
    )
    if winner <= 0:
        log_fn(f"⏱ 竞态等待超时（{timeout_sec:g}s），按配置继续后续步骤", "warn", step.id, step.name)
        return {"index": 0, "name": "", "matched": False}

    child = children[winner - 1]
    log_fn(f"⚡ 竞态命中第 {winner} 路分支「{child.name}」", "success", step.id, step.name)
    if handle:
        handle.entry_path.append(f"命中 {winner} · {display_text(child.name)}")
    try:
        run_branch = child.children if child.type == "condition_if" else [child]
        if run_branch:
            executor._run_steps_list(run_branch, ctx, settings, handle, log_fn, depth + 1, workflow_id=workflow_id)
    finally:
        if handle:
            handle.entry_path.pop()
    return {"index": winner, "name": child.name, "matched": True}


@step_registry.register("switch_case")
def handle_switch_case(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], depth: int = 0, workflow_id: str = "", **_: Any) -> Any:
    children = step.children or []
    val = render_template(raw_params.get("value", ""), ctx.vars, ctx.secrets)
    op = str(p.get("op") or "equals").strip().lower()
    save_to = str(p.get("save_to") or "matched_case").strip()
    cases: list[str | None] = [
        (str(render_template((c.params or {}).get("case_value", ""), ctx.vars, ctx.secrets)) if c.enabled else None)
        for c in children
    ]
    winner = ctx.switch_case(val, cases, op=op, save_to=save_to)
    if winner > 0:
        child = children[winner - 1]
        log_fn(f"多路分支命中第 {winner} 项「{child.name}」（值: {str(val)[:40]}）", "info", step.id, step.name)
        if handle:
            handle.entry_path.append(f"Case {winner} · {display_text(child.name)}")
        try:
            executor._run_steps_list([child], ctx, settings, handle, log_fn, depth + 1, workflow_id=workflow_id)
        finally:
            if handle:
                handle.entry_path.pop()
        return {"index": winner, "name": child.name, "value": val, "matched": True}

    log_fn(f"多路分支未命中任何 Case（值: {str(val)[:40]}），转入默认兜底分支", "info", step.id, step.name)
    if step.else_children:
        executor._run_steps_list(step.else_children, ctx, settings, handle, log_fn, depth + 1, workflow_id=workflow_id)
    return {"index": 0, "name": "default", "value": val, "matched": False}


@step_registry.register("condition_if")
def handle_condition_if(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], depth: int = 0, workflow_id: str = "", **_: Any) -> Any:
    cond, desc = executor._eval_structured_condition(p, ctx)
    log_fn(f"条件 [{desc}] → {'成立 (走满足分支)' if cond else '不成立 (走否则分支)'}", "info", step.id, step.name)
    branch = step.children if cond else step.else_children
    if branch:
        executor._run_steps_list(branch, ctx, settings, handle, log_fn, depth + 1, workflow_id=workflow_id)
    return {"condition": cond, "desc": desc}


@step_registry.register("loop_list")
def handle_loop_list(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], depth: int = 0, workflow_id: str = "", **_: Any) -> Any:
    return executor._execute_loop_list(step, p, ctx, settings, handle, depth, log_fn, workflow_id=workflow_id)


@step_registry.register("loop")
def handle_loop(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], depth: int = 0, workflow_id: str = "", **_: Any) -> Any:
    return executor._execute_generic_loop(step, p, raw_params, ctx, settings, handle, depth, log_fn, workflow_id=workflow_id)


@step_registry.register("http_request")
def handle_http_request(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    executor._reserve_web_action(ctx, settings)
    headers = p.get("headers") or {}
    if isinstance(headers, str):
        headers = json.loads(headers) if headers.strip() else {}
    body = p.get("body")
    if isinstance(body, str) and body.strip():
        try:
            body = json.loads(body)
        except Exception:
            pass
    res = ctx.http.request(
        method=str(p.get("method", "GET")),
        url=str(p.get("url", "")),
        headers=headers,
        json_body=body if body else None,
    )
    if res["status"] in (403, 429):
        raise WebAccessRestricted(res["status"])
    if p.get("save_to"):
        ctx.vars[str(p["save_to"])] = res["data"]
    return res


@step_registry.register("call_workflow")
def handle_call_workflow(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    sub_id = str(p.get("workflow_id", "")).strip()
    if not sub_id:
        raise ValueError("未指定要调用的子流程")
    raw_vars = raw_params.get("variables")
    candidate = p.get("variables") if isinstance(raw_vars, str) and _TEMPLATE_RE.fullmatch(raw_vars.strip()) else raw_vars
    sub_vars, args_err = parse_args(candidate)
    if args_err:
        raise ValueError(args_err)
    return ctx.call_workflow(sub_id, sub_vars or {}, save_to=str(p.get("save_to") or "").strip())


@step_registry.register("log_message")
def handle_log_message(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    log_fn(str(p.get("message", "")), str(p.get("level", "info")), step.id, step.name)
    return True


@step_registry.register("python_script")
def handle_python_script(executor: Any, step: Any, p: dict[str, Any], raw_params: dict[str, Any], ctx: Any, settings: Any, handle: Any, log_fn: Callable[..., None], **_: Any) -> Any:
    executor._exec_python_code(str(p.get("code", "")), ctx)
    return True
