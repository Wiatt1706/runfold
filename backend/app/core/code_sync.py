from __future__ import annotations

import ast
import json
import re
from typing import Any, Optional

from app.database import new_id
from app.models import WorkflowStep

# Header comment format emitted above every translated step:
#   # [1] 步骤名称  @af:step_abc12345
#   # [1] [断点] 步骤名称  @af:step_abc12345
#   # [1] [已禁用] 步骤名称  @af:step_abc12345
_STEP_HEADER_RE = re.compile(
    r"^\s*#\s*(?:\[\d+\]\s*)?(?P<flags>(?:\[(?:断点|已禁用)\]\s*)*)(?P<name>.*?)(?:\s+@af:(?P<sid>[A-Za-z0-9_-]+))?\s*$"
)
_DISABLED_CODE_RE = re.compile(r"^\s*#\s?(?P<code>.+)$")
_AGENT_FLAGS = ("allow_human_fallback", "allow_pool_access", "use_skill_cache")


def _index_steps(steps: list[WorkflowStep] | None) -> dict[str, WorkflowStep]:
    out: dict[str, WorkflowStep] = {}
    if not steps:
        return out
    for s in steps:
        out[s.id] = s
        if s.children:
            out.update(_index_steps(s.children))
        if s.else_children:
            out.update(_index_steps(s.else_children))
    return out


def _render_step_body_lines(s: WorkflowStep) -> list[str]:
    """Translate a single WorkflowStep into clean, directly executable `ctx.*` Python lines (without outer indent)."""
    p = s.params or {}
    t = s.type

    if t == "mouse_click":
        btn = p.get("button", "left")
        clicks = int(p.get("clicks", 1) or 1)
        if p.get("relative_to_card"):
            return [
                f"ctx.mouse.click_card_offset({int(p.get('card_offset_x', 0) or 0)}, "
                f"{int(p.get('card_offset_y', 0) or 0)}, button={btn!r}, clicks={clicks})"
            ]
        if p.get("relative_to_window") and p.get("window_title"):
            return [
                f"ctx.mouse.click({int(p.get('rel_x', 0))}, {int(p.get('rel_y', 0))}, "
                f"button={btn!r}, clicks={clicks}, window_title={p.get('window_title', '')!r}, relative=True)"
            ]
        extra = ""
        if int(p.get("jitter_px", 0) or 0) > 0:
            extra = f", jitter_px={int(p.get('jitter_px', 0))}"
        return [
            f"ctx.mouse.click({int(p.get('x', 0))}, {int(p.get('y', 0))}, button={btn!r}, clicks={clicks}{extra})"
        ]

    if t == "mouse_move":
        return [f"ctx.mouse.move({int(p.get('x', 0))}, {int(p.get('y', 0))})"]

    if t == "mouse_drag":
        return [
            f"ctx.mouse.drag({int(p.get('x1', 0))}, {int(p.get('y1', 0))}, "
            f"{int(p.get('x2', 0))}, {int(p.get('y2', 0))}, "
            f"button={p.get('button', 'left')!r}, duration={float(p.get('duration_sec', 0.45))})"
        ]

    if t == "mouse_scroll":
        x_val = int(p["x"]) if p.get("x") not in (None, "") else None
        y_val = int(p["y"]) if p.get("y") not in (None, "") else None
        horiz = bool(p.get("horizontal", False))
        return [f"ctx.mouse.scroll({int(p.get('clicks', -3))}, x={x_val!r}, y={y_val!r}, horizontal={horiz})"]

    if t == "key_press":
        hold = int(p.get("hold_ms", 0) or 0)
        extra = f", hold_ms={hold}" if hold > 0 else ""
        return [f"ctx.keyboard.press({p.get('key', 'enter')!r}, count={int(p.get('count', 1) or 1)}{extra})"]

    if t == "hotkey":
        return [f"ctx.keyboard.hotkey({p.get('keys', 'ctrl+c')!r})"]

    if t == "text_input":
        args = [
            f"{p.get('text', '')!r}",
            f"mode={p.get('mode', 'auto')!r}",
            f"clear_before={bool(p.get('clear_before', False))}",
            f"press_enter={bool(p.get('press_enter', False))}",
            f"char_delay_ms={int(p.get('char_delay_ms', 22) or 22)}",
        ]
        if p.get("click_first"):
            args.append(f"x={int(p.get('x', 0))}")
            args.append(f"y={int(p.get('y', 0))}")
        return [f"ctx.input.type({', '.join(args)})"]

    if t == "clipboard_set":
        return [f"ctx.input.set_clipboard({p.get('text', '')!r})"]

    if t == "clipboard_get":
        var_name = p.get("save_to") or "clip_text"
        return [f"ctx.vars[{var_name!r}] = ctx.input.get_clipboard()"]

    if t == "file_search":
        out = p.get("save_to") or "file_path"
        return [f"ctx.vars[{out!r}] = ctx.find_file({p.get('directory', '')!r}, {p.get('pattern', '')!r}, "
                f"recursive={bool(p.get('recursive', True))}, mode={p.get('mode', 'unique')!r}, "
                f"open_result={bool(p.get('open_result'))}, timeout_sec={p.get('timeout_sec', 30)!r})"]

    if t == "app_launch":
        return [f"ctx.window.launch({p.get('target', '')!r}, {p.get('args', '')!r})"]

    if t == "window_activate":
        return [
            f"ctx.window.activate(title={p.get('title_pattern', '')!r}, "
            f"process={p.get('process_pattern', '')!r}, "
            f"timeout={p.get('timeout_sec', 5)}, maximize={bool(p.get('maximize', False))})"
        ]

    if t == "window_wait":
        return [
            f"ctx.window.wait(title={p.get('title_pattern', '')!r}, "
            f"process={p.get('process_pattern', '')!r}, "
            f"state={p.get('state', 'appear')!r}, timeout={p.get('timeout_sec', 15)})"
        ]

    if t == "uia_click":
        return [
            f"ctx.uia.click_control(window_title={p.get('window_title', '')!r}, "
            f"control_name={p.get('control_name', '')!r}, "
            f"automation_id={p.get('automation_id', '')!r}, "
            f"control_type={p.get('control_type', '')!r})"
        ]

    if t == "uia_set_text":
        return [
            f"ctx.uia.set_text({p.get('text', '')!r}, window_title={p.get('window_title', '')!r}, "
            f"control_name={p.get('control_name', '')!r}, automation_id={p.get('automation_id', '')!r})"
        ]

    if t == "uia_get_text":
        var_name = p.get("save_to") or "ctrl_text"
        return [
            f"ctx.vars[{var_name!r}] = ctx.uia.get_text(window_title={p.get('window_title', '')!r}, "
            f"control_name={p.get('control_name', '')!r}, automation_id={p.get('automation_id', '')!r})"
        ]

    if t == "image_click":
        return [
            f"ctx.vision.click_image({p.get('template', '')!r}, "
            f"timeout_sec={p.get('timeout_sec', 8)}, confidence={p.get('confidence', 0.82)})"
        ]

    if t == "image_wait":
        return [
            f"ctx.vision.wait_image({p.get('template', '')!r}, "
            f"state={p.get('state', 'appear')!r}, "
            f"timeout_sec={p.get('timeout_sec', 10)}, confidence={p.get('confidence', 0.82)})"
        ]

    if t == "ocr_click":
        scope = "".join(f", {key}={p[key]!r}" for key in ("window_title", "region") if p.get(key))
        return [
            f"ctx.ocr.click_text({p.get('query', '')!r}, "
            f"timeout={p.get('timeout_sec', 8)}, exact={bool(p.get('exact', False))}{scope})"
        ]

    if t == "ocr_read":
        var_name = p.get("save_to") or "screen_text"
        reg = p.get("region")
        if reg:
            return [f"ctx.vars[{var_name!r}] = ctx.ocr.read(region={reg!r}, window_title={p.get('window_title', '')!r})"]
        return [f"ctx.vars[{var_name!r}] = ctx.ocr.read(window_title={p.get('window_title', '')!r})"]

    if t == "screenshot":
        var_name = p.get("save_to") or "shot_path"
        return [f"ctx.vars[{var_name!r}] = ctx.screenshot(filename={p.get('filename') or None!r}, window_title={p.get('window_title', '')!r})"]

    if t in ("web_connect", "web_goto"):
        window = f", window_state={p['window_state']!r}" if p.get("window_state") else ""

    if t == "web_connect":
        return [
            f"ctx.web.connect(mode={p.get('mode', 'cdp')!r}, "
            f"cdp_url={p.get('cdp_url', 'http://127.0.0.1:9222')!r}, "
            f"channel={p.get('channel', 'chrome')!r}, headless={bool(p.get('headless', False))}{window})"
        ]

    if t == "web_goto":
        timeout = f", timeout_ms={p['timeout_ms']!r}" if p.get("timeout_ms") is not None else ""
        return [f"ctx.web.goto({p.get('url', '')!r}, wait_until={p.get('wait_until', 'domcontentloaded')!r}{timeout}{window})"]

    if t == "web_click":
        cands = p.get("selector_candidates") or []
        extras = []
        if isinstance(cands, list) and cands:
            extras.append(f"selector_candidates={list(cands)!r}")
        if p.get("action") == "hover":
            extras.append("action='hover'")
        if str(p.get("until_selector") or "").strip():
            extras.append(f"until_selector={str(p['until_selector']).strip()!r}")
            if p.get("until_state") and p.get("until_state") != "visible":
                extras.append(f"until_state={p['until_state']!r}")
            if int(p.get("until_timeout_ms", 2200) or 2200) != 2200:
                extras.append(f"until_timeout_ms={int(p['until_timeout_ms'])}")
            if int(p.get("until_attempts", 3) or 3) != 3:
                extras.append(f"until_attempts={int(p['until_attempts'])}")
        if isinstance(p.get("precondition"), dict) and str(p["precondition"].get("value") or "").strip():
            extras.append(f"precondition={dict(p['precondition'])!r}")
        extra_str = (", " + ", ".join(extras)) if extras else ""
        return [
            f"ctx.web.click({p.get('selector', '')!r}, button={p.get('button', 'left')!r}, "
            f"clicks={int(p.get('clicks', 1) or 1)}{extra_str})"
        ]

    if t == "web_input":
        cands = p.get("selector_candidates") or []
        in_extras = []
        if isinstance(cands, list) and cands:
            in_extras.append(f"selector_candidates={list(cands)!r}")
        if isinstance(p.get("precondition"), dict) and str(p["precondition"].get("value") or "").strip():
            in_extras.append(f"precondition={dict(p['precondition'])!r}")
        extra = (", " + ", ".join(in_extras)) if in_extras else ""
        return [
            f"ctx.web.input_text({p.get('selector', '')!r}, {p.get('text', '')!r}, "
            f"input_mode={p.get('input_mode', 'fill')!r}, clear_before={bool(p.get('clear_before', True))}, "
            f"press_enter={bool(p.get('press_enter', False))}{extra})"
        ]

    if t == "web_wait":
        return [
            f"ctx.web.wait_for({p.get('selector', '')!r}, "
            f"state={p.get('state', 'visible')!r}, timeout_ms={int(p.get('timeout_ms', 15000) or 15000)})"
        ]

    if t == "web_extract":
        var_name = p.get("save_to") or "web_data"
        et = p.get("extract_type", "inner_text")
        extra = f", attr_name={p.get('attr_name', '')!r}" if et == "attr" and p.get("attr_name") else ""
        return [
            f"ctx.vars[{var_name!r}] = ctx.web.extract({p.get('selector', '')!r}, "
            f"extract_type={et!r}{extra})"
        ]

    if t == "web_select":
        return [
            f"ctx.web.select_option({p.get('selector', '')!r}, "
            f"value={p.get('value', '')!r}, label={p.get('label', '')!r})"
        ]

    if t == "web_eval_js":
        var_name = p.get("save_to") or "js_result"
        return [f"ctx.vars[{var_name!r}] = ctx.web.eval_js({p.get('script', '')!r})"]

    if t == "web_switch_tab":
        extra_close = ", close_current=True" if p.get("close_current") else ""
        return [f"ctx.web.switch_tab(match={p.get('match', '')!r}, new_url={p.get('new_url', '')!r}{extra_close})"]

    if t == "web_scroll":
        return [f"ctx.web.scroll(delta_y={int(p.get('delta_y', 600) or 600)}, selector={p.get('selector', '')!r})"]

    if t == "web_upload_file":
        return [
            f"ctx.web.upload_file({p.get('selector', '')!r}, {p.get('file_path', '')!r}, "
            f"timeout_ms={int(p.get('timeout_ms', 10000) or 10000)})"
        ]

    if t == "web_download":
        var_name = p.get("save_to") or "download_path"
        return [
            f"ctx.vars[{var_name!r}] = ctx.web.download(selector={p.get('selector', '')!r}, "
            f"url={p.get('url', '')!r}, filename={p.get('filename', '')!r}, "
            f"save_dir={p.get('save_dir', '')!r}, "
            f"timeout_ms={int(p.get('timeout_ms', 30000) or 30000)}).get('path', '')"
        ]

    if t == "human_approval":
        var_name = p.get("save_to") or "client_feedback"
        on_rej = str(p.get("on_reject") or "").strip()
        extra_rej = f", on_reject={on_rej!r}" if on_rej and on_rej != "fail" else ""
        extra = "".join(f", {key}={p[key]!r}" for key in ("window_title", "region", "timeout_sec", "takeover_plan", "image_file", "auto_approve")
                        if key in p and p[key] not in (None, "") and (key != "auto_approve" or p[key]))
        return [
            f"ctx.vars[{var_name!r}] = ctx.approval.request("
            f"title={p.get('title', '请人工处理')!r}, "
            f"prompt={p.get('prompt', '')!r}, "
            f"approval_type={p.get('approval_type', 'text_input')!r}, "
            f"capture_mode={p.get('capture_mode', 'region')!r}, "
            f"allow_takeover={p.get('allow_takeover', True) is not False}, "
            f"web_selector={p.get('web_selector', '')!r}{extra}{extra_rej}).get('text', '')"
        ]

    if t == "pool_pop":
        var_name = p.get("save_to") or "pool_item"
        extras = []
        if p.get("fresh") is True:
            extras.append("fresh=True")
        if p.get("view_id"):
            extras.append(f"view_id={p['view_id']!r}")
        extra_str = (", " + ", ".join(extras)) if extras else ""
        return [f"ctx.vars[{var_name!r}] = ctx.pool.pop({p.get('pool_name', '')!r}{extra_str})"]

    if t == "pool_push":
        cells = p.get("cells")
        if isinstance(cells, dict) and cells:
            return [f"ctx.pool.push({p.get('pool_name', '')!r}, {cells!r})"]
        return [f"ctx.pool.push({p.get('pool_name', '')!r}, {p.get('value', '')!r})"]

    if t == "pool_update":
        extras = []
        if p.get("row_id"):
            extras.append(f"row_id={p['row_id']!r}")
        if p.get("status"):
            extras.append(f"status={p['status']!r}")
        extra_str = (", " + ", ".join(extras)) if extras else ""
        return [f"ctx.pool.update({p.get('pool_name', '')!r}, {p.get('cells', {})!r}{extra_str})"]

    if t == "pool_find":
        var_name = p.get("save_to") or "found_row"
        op_val = p.get("op") or "eq"
        return [f"ctx.vars[{var_name!r}] = ctx.pool.find({p.get('pool_name', '')!r}, {p.get('field_key', '')!r}, {p.get('value', '')!r}, op={op_val!r})"]

    if t == "wait":
        if p.get("smart_wait"):
            keys = ("ms", "ready_text", "ready_region", "ready_window_title", "ready_exact",
                    "min_ms", "idle_cap_ms", "max_wait_ms")
            args = ", ".join(f"{k}={p[k]!r}" for k in keys if k in p)
            return [f"ctx.wait_ready({args})"]
        ms = int(p.get("ms", 1000) or 1000)
        sec = round(ms / 1000.0, 3)
        return [f"ctx.sleep({sec})"]

    if t == "set_var":
        key = p.get("key") or "my_var"
        val = p.get("value", "")
        if p.get("is_expression") and str(val).strip():
            return [f"ctx.vars[{key!r}] = {str(val).strip()}"]
        return [f"ctx.vars[{key!r}] = {val!r}"]

    if t == "http_request":
        var_name = p.get("save_to") or "http_resp"
        method = str(p.get("method") or "GET").upper()
        url = str(p.get("url") or "")
        body = p.get("body", "")
        if body not in ("", None):
            return [f"ctx.vars[{var_name!r}] = ctx.http.request({method!r}, {url!r}, json_body={body!r})"]
        return [f"ctx.vars[{var_name!r}] = ctx.http.request({method!r}, {url!r})"]

    if t == "call_workflow":
        wf_id = p.get("workflow_id", "")
        vars_raw = p.get("variables", "{}")
        if isinstance(vars_raw, str):
            try:
                vars_obj = json.loads(vars_raw) if vars_raw.strip() else {}
            except Exception:
                vars_obj = {}
        else:
            vars_obj = vars_raw or {}
        save_to = str(p.get("save_to") or "").strip()
        call_line = f"ctx.call_workflow({wf_id!r}, {vars_obj!r})"
        return [f"ctx.vars[{save_to!r}] = {call_line}" if save_to else call_line]

    if t == "loop_control":
        act = str(p.get("action") or "continue").strip().lower()
        return ["break" if act == "break" else "continue"]

    if t == "log_message":
        lvl = p.get("level", "info")
        if lvl != "info":
            return [f"ctx.log({p.get('message', '')!r}, level={lvl!r})"]
        return [f"ctx.log({p.get('message', '')!r})"]

    if t == "python_script":
        raw_code = str(p.get("code", "")).rstrip()
        return raw_code.splitlines() if raw_code else ["pass"]

    if t == "ai_ask":
        var_name = p.get("save_to") or "ai_reply"
        return [f"ctx.vars[{var_name!r}] = ctx.ai.ask({p.get('prompt', '')!r}, expect_json={bool(p.get('expect_json', False))})"]

    if t == "ai_vision":
        var_name = p.get("save_to") or "ai_pos"
        return [f"ctx.vars[{var_name!r}] = ctx.ai.see({p.get('prompt', '')!r}, window_title={p.get('window_title', '')!r})"]

    if t == "ai_agent":
        var_name = p.get("save_to") or "agent_result"
        extras = []
        if p.get("success_criteria"):
            extras.append(f"success_criteria={p['success_criteria']!r}")
        if p.get("scope") and p.get("scope") != "auto":
            extras.append(f"scope={p['scope']!r}")
        if int(p.get("max_steps", 12) or 12) != 12:
            extras.append(f"max_steps={int(p['max_steps'])}")
        if int(p.get("stagnation_limit") or 3) != 3:
            extras.append(f"stagnation_limit={int(p['stagnation_limit'])}")
        for name in _AGENT_FLAGS:
            if not p.get(name, True):
                extras.append(f"{name}=False")
        for name in ("model", "window_title"):
            if p.get(name):
                extras.append(f"{name}={p[name]!r}")
        if p.get("vision_mode") and p.get("vision_mode") != "always":
            extras.append(f"vision_mode={p['vision_mode']!r}")
        # Direct SDK calls traditionally return a result even on failure.
        extras.append(f"fail_if_unsuccessful={bool(p.get('fail_if_unsuccessful', True))}")
        return [f"ctx.vars[{var_name!r}] = ctx.ai.agent({p.get('goal', '')!r}, {', '.join(extras)})"]

    return [f"ctx.log('执行步骤 {s.name}: ' + {json.dumps(p, ensure_ascii=False)!r})"]


def _render_condition_expr(p: dict[str, Any]) -> str:
    """Render structured visual `condition_if` / `loop(while)` params into clean executable Python."""
    ctype = str(p.get("cond_type") or "expr").strip().lower()
    neg = bool(p.get("negate", False))
    if ctype == "var_check":
        vname = str(p.get("var_name") or "card_text").strip()
        op = str(p.get("op") or "contains").strip()
        tgt = str(p.get("target") or "")
        expr = f"ctx.check_var({vname!r}, {op!r}, {tgt!r})"
    elif ctype == "screen_text":
        q = str(p.get("query") or "")
        mm = str(p.get("match_mode") or "exists")
        kw = [f"{q!r}"]
        if mm != "exists":
            kw.append(f"match_mode={mm!r}")
        if p.get("use_current_card_region"):
            kw.append("current_card=True")
        elif p.get("region"):
            kw.append(f"region={p['region']!r}")
        expr = f"ctx.check_screen_text({', '.join(kw)})"
    elif ctype == "screen_image":
        tpl = str(p.get("template") or "")
        conf = float(p.get("confidence", 0.82) or 0.82)
        mm = str(p.get("match_mode") or "exists")
        kw = [f"{tpl!r}", f"confidence={conf}"]
        if mm != "exists":
            kw.append(f"match_mode={mm!r}")
        if p.get("use_current_card_region"):
            kw.append("current_card=True")
        elif p.get("region"):
            kw.append(f"region={p['region']!r}")
        expr = f"ctx.check_image({', '.join(kw)})"
    elif ctype == "web_element":
        sel = str(p.get("selector") or "")
        mm = str(p.get("match_mode") or "exists")
        tgt = str(p.get("target") or "")
        wms = int(p.get("wait_ms") or 0)
        kw = [f"{sel!r}"]
        if mm != "exists":
            kw.append(f"match_mode={mm!r}")
        if tgt:
            kw.append(f"target={tgt!r}")
        if p.get("within_current_card"):
            kw.append("within_current_card=True")
        if wms > 0:
            kw.append(f"wait_ms={wms}")
        expr = f"ctx.check_web({', '.join(kw)})"
    else:
        expr = str(p.get("expression") or "True").strip() or "True"
    return f"not ({expr})" if neg else expr


def _parse_condition_test(test_node: ast.AST, expr_src: str) -> tuple[dict[str, Any], str]:
    """Reverse-parse `if [not] ctx.check_*` back into structured visual condition params (or `expr`)."""
    negate = False
    node = test_node
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        negate = True
        node = node.operand

    if isinstance(node, ast.Call):
        ch = _attr_chain(node.func)
        pos, kw = _extract_call_args(node)
        if not any(not ok for ok, _ in pos) and not any(not ok for ok, _ in kw.values()):
            if ch == ["ctx", "check_var"]:
                vname = str(_arg_val(pos, kw, 0, "var_name", "card_text") or "card_text")
                op = str(_arg_val(pos, kw, 1, "op", "contains") or "contains")
                tgt = str(_arg_val(pos, kw, 2, "target", "") or "")
                return (
                    {"cond_type": "var_check", "var_name": vname, "op": op, "target": tgt, "negate": negate},
                    f"判断 {vname} ({op} {tgt[:12]})",
                )
            if ch == ["ctx", "check_screen_text"]:
                q = str(_arg_val(pos, kw, 0, "query", "") or "")
                mm = str(_arg_val(pos, kw, 1, "match_mode", "exists") or "exists")
                cur_c = bool(_arg_val(pos, kw, 3, "current_card", False))
                reg = _arg_val(pos, kw, 2, "region", None)
                return (
                    {
                        "cond_type": "screen_text",
                        "query": q,
                        "match_mode": mm,
                        "use_current_card_region": cur_c,
                        "region": reg if isinstance(reg, dict) else None,
                        "negate": negate,
                    },
                    f"判断{'卡片内' if cur_c else '屏幕'}文字「{q[:14]}」",
                )
            if ch == ["ctx", "check_image"]:
                tpl = str(_arg_val(pos, kw, 0, "template", "") or "")
                conf = float(_arg_val(pos, kw, 1, "confidence", 0.82) or 0.82)
                mm = str(_arg_val(pos, kw, 2, "match_mode", "exists") or "exists")
                cur_c = bool(_arg_val(pos, kw, 4, "current_card", False))
                reg = _arg_val(pos, kw, 3, "region", None)
                return (
                    {
                        "cond_type": "screen_image",
                        "template": tpl,
                        "confidence": conf,
                        "match_mode": mm,
                        "use_current_card_region": cur_c,
                        "region": reg if isinstance(reg, dict) else None,
                        "negate": negate,
                    },
                    f"判断出现图片「{tpl[:14]}」",
                )
            if ch == ["ctx", "check_web"]:
                sel = str(_arg_val(pos, kw, 0, "selector", "") or "")
                mm = str(_arg_val(pos, kw, 1, "match_mode", "exists") or "exists")
                tgt = str(_arg_val(pos, kw, 2, "target", "") or "")
                wc = bool(_arg_val(pos, kw, 3, "within_current_card", False))
                wms = int(_arg_val(pos, kw, 4, "wait_ms", 0) or 0)
                c_out: dict[str, Any] = {
                    "cond_type": "web_element",
                    "selector": sel,
                    "match_mode": mm,
                    "target": tgt,
                    "within_current_card": wc,
                    "negate": negate,
                }
                if wms > 0:
                    c_out["wait_ms"] = wms
                return c_out, f"判断网页元素 {sel[:16]}"

    return {"cond_type": "expr", "expression": expr_src}, f"条件分支 ({expr_src[:20]})"


def steps_to_python(steps: list[WorkflowStep], indent: int = 0, *, _numbers: dict[str, int] | None = None) -> str:
    """
    Canonical Steps → Python translator.
    Steps Flow and Code are two views of the exact same workflow entity:
    every step carries a subtle `# [N] 名称  @af:<step_id>` header so editing Python code
    syncs cleanly back into `WorkflowStep[]` with zero loss of thumbnails, breakpoints, or metadata!
    """
    pad = " " * indent
    lines: list[str] = []
    if indent == 0:
        lines.append("# Runfold · 步骤流与代码双向同体视图")
        lines.append("# 修改下方代码后，切回「步骤流」或保存/运行时将自动同步为可视化步骤")
        lines.append("")

    if _numbers is None:
        _numbers = {sid: n for n, sid in enumerate(_index_steps(steps), 1)}
    for s in steps:
        p = s.params or {}
        t = s.type

        flags = ""
        if s.breakpoint:
            flags += "[断点] "
        if not s.enabled:
            flags += "[已禁用] "

        clean_name = (s.name or t).replace("\n", " ").strip()
        header = f"{pad}# [{_numbers[s.id]}] {flags}{clean_name}  @af:{s.id}"
        lines.append(header)

        if not s.enabled:
            if t == "loop_list":
                lines.append(f"{pad}# for {p.get('item_var', 'card_text')} in ctx.iter_list(source_mode={p.get('source_mode', 'web_cards')!r}): ...")
            elif t == "loop":
                lines.append(f"{pad}# for _i in range({int(p.get('times', 3) or 3)}): ...")
            elif t == "condition_if":
                lines.append(f"{pad}# if {p.get('expression', 'True')}: ...")
            else:
                for bl in _render_step_body_lines(s):
                    lines.append(f"{pad}# {bl}")
            lines.append("")
            continue

        if t == "random_choice":
            names = [child.name if child.enabled else None for child in s.children]
            lines.append(f"{pad}match ctx.choose_entry({names!r}, key={s.id!r}, "
                         f"avoid_repeat={bool(p.get('avoid_repeat', True))}, save_to={p.get('save_to', 'entry')!r}):")
            for number, child in enumerate(s.children, 1):
                lines.append(f"{pad}    case {number}:")
                lines.append(steps_to_python([child], indent=indent + 8, _numbers=_numbers))
                if not child.enabled:
                    lines.append(f"{pad}        pass")
            if not s.children:
                lines.append(f"{pad}    case _: pass")
            lines.append("")
            continue

        if t == "step_group":
            lines.append(f"{pad}with ctx.step_group():")
            lines.append(steps_to_python(s.children, indent=indent + 4, _numbers=_numbers))
            if not any(c.enabled for c in s.children):
                lines.append(f"{pad}    pass")
            lines.append("")
            continue

        if t == "loop_list":
            item_var = str(p.get("item_var") or "card_text").strip() or "card_text"
            sm = str(p.get("source_mode") or "web_cards")
            kw_parts = [f"source_mode={sm!r}"]
            if sm == "web_cards":
                kw_parts.append(f"selector={p.get('selector', '')!r}")
                if p.get("click_inner"):
                    kw_parts.append(f"click_inner={p.get('click_inner')!r}")
                if p.get("return_mode") and p.get("return_mode") != "none":
                    kw_parts.append(f"return_mode={p.get('return_mode')!r}")
                if isinstance(p.get("filter"), dict) and p["filter"].get("enabled"):
                    kw_parts.append(f"filter={p.get('filter')!r}")
            elif sm == "uia_items":
                if p.get("window_title"):
                    kw_parts.append(f"window_title={p.get('window_title', '')!r}")
                if p.get("uia_control_type"):
                    kw_parts.append(f"uia_control_type={p.get('uia_control_type', '')!r}")
                if p.get("uia_control_name"):
                    kw_parts.append(f"uia_control_name={p.get('uia_control_name', '')!r}")
            elif sm == "ocr_items":
                kw_parts.append(f"query={p.get('query', '')!r}")
                if p.get("exact"):
                    kw_parts.append("exact=True")
            elif sm == "image_items":
                kw_parts.append(f"template={p.get('template', '')!r}")
                kw_parts.append(f"confidence={float(p.get('confidence', 0.82))}")
            else:
                kw_parts.append(f"start_x={int(p.get('start_x', 0))}")
                kw_parts.append(f"start_y={int(p.get('start_y', 0))}")
                kw_parts.append(f"step_x={int(p.get('step_x', 0))}")
                kw_parts.append(f"step_y={int(p.get('step_y', 90))}")
                kw_parts.append(f"count={int(p.get('count', 6))}")
            if sm != "uia_items" and p.get("window_title"):
                kw_parts.append(f"window_title={p.get('window_title', '')!r}")
            if p.get("region"):
                kw_parts.append(f"region={p.get('region')!r}")
            if p.get("click_before_children") is False:
                kw_parts.append("click_before_children=False")
            for key in ("after_click_mode", "after_click_wait_ms", "initial_wait_sec", "scroll_wait_ms",
                        "ready_text", "ready_region", "ready_window_title", "ready_exact", "max_wait_ms",
                        "on_item_error", "dedupe_pool", "dedupe_field", "save_snapshot_to"):
                if p.get(key) not in (None, ""):
                    kw_parts.append(f"{key}={p[key]!r}")
            kw_parts.append(f"dedupe={bool(p.get('dedupe', True))}")
            kw_parts.append(f"auto_scroll={bool(p.get('auto_scroll', True))}")
            kw_parts.append(f"max_items={int(p['max_items']) if p.get('max_items') not in (None, '') else 30}")
            lines.append(f"{pad}for {item_var} in ctx.iter_list({', '.join(kw_parts)}):")
            if s.children:
                lines.append(steps_to_python(s.children, indent=indent + 4, _numbers=_numbers))
            else:
                lines.append(f"{pad}    pass")
            lines.append("")
            continue

        if t == "loop":
            lmode = p.get("loop_mode", "times")
            max_items_v = int(p.get("max_items", p.get("max_iterations", 50)) or 0)
            if lmode == "data_pool":
                item_var = str(p.get("item_var") or "row").strip() or "row"
                pool_name = str(p.get("pool_name") or "").strip()
                view_arg = f", view_id={p['view_id']!r}" if p.get("view_id") else ""
                reliable_arg = ", reliable_consume=True" if p.get("reliable_consume") is True else ""
                sp_arg = ", single_pass=False" if p.get("single_pass") is False else ""
                lines.append(f"{pad}for {item_var} in ctx.iter_pool({pool_name!r}, max_items={max_items_v}{view_arg}{reliable_arg}{sp_arg}):")
                lines.append(f"{pad}    ctx.vars[{item_var!r}] = {item_var}")
            elif lmode == "text_lines":
                item_var = str(p.get("item_var") or "kw").strip() or "kw"
                raw_lines = [ln.strip() for ln in str(p.get("items_text") or "").replace("\r\n", "\n").splitlines() if ln.strip()]
                lines.append(f"{pad}for {item_var} in ctx.iter_lines({raw_lines!r}, max_items={max_items_v}):")
                lines.append(f"{pad}    ctx.vars[{item_var!r}] = {item_var}")
            elif lmode == "for_each":
                item_var = str(p.get("item_var") or "item").strip() or "item"
                items_key = str(p.get("items") or "items").strip()
                lines.append(f"{pad}for {item_var} in ctx.vars.get({items_key!r}, []):")
                lines.append(f"{pad}    ctx.vars[{item_var!r}] = {item_var}")
            elif lmode == "while":
                expr = _render_condition_expr(p)
                lines.append(f"{pad}while {expr}:")
            else:
                times = int(p.get("times", 3) or 3)
                lines.append(f"{pad}for _i in range({times}):")
                lines.append(f"{pad}    ctx.vars['loop_index'] = _i")
            if s.children:
                lines.append(steps_to_python(s.children, indent=indent + 4, _numbers=_numbers))
            else:
                lines.append(f"{pad}    pass")
            lines.append("")
            continue

        if t == "condition_if":
            expr = _render_condition_expr(p)
            lines.append(f"{pad}if {expr}:")
            if s.children:
                lines.append(steps_to_python(s.children, indent=indent + 4, _numbers=_numbers))
            else:
                lines.append(f"{pad}    pass")
            if s.else_children:
                lines.append(f"{pad}else:")
                lines.append(steps_to_python(s.else_children, indent=indent + 4, _numbers=_numbers))
            lines.append("")
            continue

        for bl in _render_step_body_lines(s):
            lines.append(f"{pad}{bl}")
        lines.append("")

    # Trim extra trailing blank lines cleanly
    while len(lines) > 1 and lines[-1] == "" and lines[-2] == "":
        lines.pop()
    if indent > 0:
        while lines and lines[-1] == "":
            lines.pop()
    return "\n".join(lines)


# =========================================================================
# Canonical Python → Steps Reverse Parser (AST-based, zero data loss!)
# =========================================================================


def _lit(node: ast.AST, default: Any = None) -> tuple[bool, Any]:
    """Safely evaluate literal AST nodes (str, int, float, bool, None, list, dict, unary +/-)."""
    try:
        return True, ast.literal_eval(node)
    except Exception:
        return False, default


def _attr_chain(node: ast.AST) -> Optional[list[str]]:
    parts: list[str] = []
    cur = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
        parts.reverse()
        return parts
    return None


def _extract_call_args(call: ast.Call) -> tuple[list[tuple[bool, Any]], dict[str, tuple[bool, Any]]]:
    pos = [_lit(a) for a in call.args]
    kw = {k.arg: _lit(k.value) for k in call.keywords if k.arg is not None}
    return pos, kw


def _arg_val(
    pos: list[tuple[bool, Any]],
    kw: dict[str, tuple[bool, Any]],
    idx: int,
    name: str,
    default: Any = None,
) -> Any:
    if name in kw and kw[name][0]:
        return kw[name][1]
    if idx < len(pos) and pos[idx][0]:
        return pos[idx][1]
    return default


def _parse_ctx_call(call: ast.Call, save_to: Optional[str] = None) -> Optional[tuple[str, str, dict[str, Any]]]:
    """
    Recognize an AutoForge `ctx.*` AST Call node and map it to `(step_type, default_name, params)`.
    Returns None for arbitrary custom Python calls (which are preserved verbatim as `python_script`).
    """
    # Unwrap `.get('text', '')` on `ctx.approval.request(...).get(...)`
    if isinstance(call.func, ast.Attribute) and call.func.attr == "get" and isinstance(call.func.value, ast.Call):
        inner_chain = _attr_chain(call.func.value.func)
        if inner_chain in (["ctx", "approval", "request"], ["ctx", "web", "download"]):
            call = call.func.value

    chain = _attr_chain(call.func)
    if not chain or chain[0] != "ctx":
        return None

    # Ensure all passed arguments are static literals (if user wrote dynamic expressions like `x + 1`,
    # preserve as `python_script` so we NEVER break Python semantics!)
    pos, kw = _extract_call_args(call)
    if any(not ok for ok, _ in pos) or any(not ok for ok, _ in kw.values()):
        return None
    if any(k.arg is None for k in call.keywords):
        return None

    # ---- ctx.mouse.* ----
    if chain == ["ctx", "mouse", "click"]:
        x = int(_arg_val(pos, kw, 0, "x", 0) or 0)
        y = int(_arg_val(pos, kw, 1, "y", 0) or 0)
        btn = str(_arg_val(pos, kw, 2, "button", "left") or "left")
        clicks = int(_arg_val(pos, kw, 3, "clicks", 1) or 1)
        win_title = str(_arg_val(pos, kw, 4, "window_title", "") or "")
        rel = bool(_arg_val(pos, kw, 5, "relative", False))
        jitter = int(_arg_val(pos, kw, 6, "jitter_px", 0) or 0)
        lbl = {"left": "左键点击", "right": "右键点击", "middle": "中键点击"}.get(btn, "点击")
        if clicks == 2:
            lbl = "双击"
        params = {
            "x": x if not rel else 0,
            "y": y if not rel else 0,
            "button": btn,
            "clicks": clicks,
            "relative_to_window": rel,
            "window_title": win_title,
            "rel_x": x if rel else 0,
            "rel_y": y if rel else 0,
            "jitter_px": jitter,
        }
        return "mouse_click", f"{lbl} ({x}, {y})", params

    if chain == ["ctx", "mouse", "click_card_offset"]:
        dx = int(_arg_val(pos, kw, 0, "dx", 0) or 0)
        dy = int(_arg_val(pos, kw, 1, "dy", 0) or 0)
        btn = str(_arg_val(pos, kw, 2, "button", "left") or "left")
        clicks = int(_arg_val(pos, kw, 3, "clicks", 1) or 1)
        return "mouse_click", f"点击卡片内位置 Δ({dx:+d},{dy:+d})", {
            "relative_to_card": True,
            "card_offset_x": dx,
            "card_offset_y": dy,
            "button": btn,
            "clicks": clicks,
        }

    if chain == ["ctx", "mouse", "double_click"]:
        x = int(_arg_val(pos, kw, 0, "x", 0) or 0)
        y = int(_arg_val(pos, kw, 1, "y", 0) or 0)
        return "mouse_click", f"双击 ({x}, {y})", {"x": x, "y": y, "button": "left", "clicks": 2}

    if chain == ["ctx", "mouse", "right_click"]:
        x = int(_arg_val(pos, kw, 0, "x", 0) or 0)
        y = int(_arg_val(pos, kw, 1, "y", 0) or 0)
        return "mouse_click", f"右键点击 ({x}, {y})", {"x": x, "y": y, "button": "right", "clicks": 1}

    if chain == ["ctx", "mouse", "move"]:
        x = int(_arg_val(pos, kw, 0, "x", 0) or 0)
        y = int(_arg_val(pos, kw, 1, "y", 0) or 0)
        return "mouse_move", f"移动鼠标 ({x}, {y})", {"x": x, "y": y}

    if chain == ["ctx", "mouse", "drag"]:
        x1 = int(_arg_val(pos, kw, 0, "x1", 0) or 0)
        y1 = int(_arg_val(pos, kw, 1, "y1", 0) or 0)
        x2 = int(_arg_val(pos, kw, 2, "x2", 0) or 0)
        y2 = int(_arg_val(pos, kw, 3, "y2", 0) or 0)
        btn = str(_arg_val(pos, kw, 4, "button", "left") or "left")
        dur = float(_arg_val(pos, kw, 5, "duration", 0.45) or 0.45)
        return "mouse_drag", f"拖拽 ({x1},{y1}) → ({x2},{y2})", {
            "x1": x1, "y1": y1, "x2": x2, "y2": y2, "button": btn, "duration_sec": dur
        }

    if chain == ["ctx", "mouse", "scroll"]:
        clicks = int(_arg_val(pos, kw, 0, "clicks", -3) or -3)
        x = _arg_val(pos, kw, 1, "x", None)
        y = _arg_val(pos, kw, 2, "y", None)
        horiz = bool(_arg_val(pos, kw, 3, "horizontal", False))
        return "mouse_scroll", f"滚轮滚动 ({clicks})", {
            "clicks": clicks, "x": "" if x is None else x, "y": "" if y is None else y, "horizontal": horiz
        }

    # ---- ctx.keyboard.* ----
    if chain == ["ctx", "keyboard", "press"]:
        key = str(_arg_val(pos, kw, 0, "key", "enter") or "enter")
        cnt = int(_arg_val(pos, kw, 1, "count", 1) or 1)
        hold = int(_arg_val(pos, kw, 2, "hold_ms", 0) or 0)
        return "key_press", f"按键 {key.upper()}", {"key": key, "count": cnt, "hold_ms": hold}

    if chain == ["ctx", "keyboard", "hotkey"]:
        keys = _arg_val(pos, kw, 0, "keys", "ctrl+c")
        if isinstance(keys, list):
            keys = "+".join(str(k) for k in keys)
        keys_s = str(keys or "ctrl+c")
        return "hotkey", f"组合键 {keys_s.upper()}", {"keys": keys_s}

    # ---- ctx.input.* ----
    if chain == ["ctx", "input", "type"]:
        text = str(_arg_val(pos, kw, 0, "text", "") or "")
        mode = str(_arg_val(pos, kw, 1, "mode", "auto") or "auto")
        x = _arg_val(pos, kw, 2, "x", None)
        y = _arg_val(pos, kw, 3, "y", None)
        clear_before = bool(_arg_val(pos, kw, 4, "clear_before", False))
        press_enter = bool(_arg_val(pos, kw, 5, "press_enter", False))
        delay_ms = int(_arg_val(pos, kw, 6, "char_delay_ms", 22) or 22)
        params: dict[str, Any] = {
            "text": text,
            "mode": mode,
            "clear_before": clear_before,
            "press_enter": press_enter,
            "char_delay_ms": delay_ms,
            "click_first": x is not None and y is not None,
        }
        if x is not None and y is not None:
            params["x"] = int(x)
            params["y"] = int(y)
        short = text[:16] + ("..." if len(text) > 16 else "")
        return "text_input", f"输入「{short}」" + (" ↵" if press_enter else ""), params

    if chain == ["ctx", "input", "paste"]:
        text = str(_arg_val(pos, kw, 0, "text", "") or "")
        restore = bool(_arg_val(pos, kw, 1, "restore_clipboard", True))
        short = text[:16] + ("..." if len(text) > 16 else "")
        return "text_input", f"粘贴输入「{short}」", {
            "text": text, "mode": "clipboard", "clear_before": False, "press_enter": False, "restore_clipboard": restore
        }

    if chain == ["ctx", "input", "set_clipboard"]:
        text = str(_arg_val(pos, kw, 0, "text", "") or "")
        return "clipboard_set", "写入剪贴板", {"text": text}

    if chain == ["ctx", "input", "get_clipboard"]:
        var = save_to or "clip_text"
        return "clipboard_get", f"读取剪贴板 → {var}", {"save_to": var}

    # ---- ctx.window.* ----
    if chain == ["ctx", "window", "activate"]:
        title = str(_arg_val(pos, kw, 0, "title", "") or "")
        proc = str(_arg_val(pos, kw, 1, "process", "") or "")
        timeout = float(_arg_val(pos, kw, 2, "timeout", 5.0) or 5.0)
        maximize = bool(_arg_val(pos, kw, 3, "maximize", False))
        lbl = title or proc or "窗口"
        return "window_activate", f"切换窗口「{lbl[:18]}」", {
            "title_pattern": title, "process_pattern": proc, "timeout_sec": timeout, "maximize": maximize
        }

    if chain == ["ctx", "window", "wait"]:
        title = str(_arg_val(pos, kw, 0, "title", "") or "")
        proc = str(_arg_val(pos, kw, 1, "process", "") or "")
        state = str(_arg_val(pos, kw, 2, "state", "appear") or "appear")
        timeout = float(_arg_val(pos, kw, 3, "timeout", 15.0) or 15.0)
        return "window_wait", f"等待窗口「{(title or proc)[:18]}」", {
            "title_pattern": title, "process_pattern": proc, "state": state, "timeout_sec": timeout
        }

    if chain == ["ctx", "find_file"] and save_to:
        fields = (("directory", ""), ("pattern", ""), ("recursive", True), ("mode", "unique"),
                  ("open_result", False), ("timeout_sec", 30))
        params = {k: _arg_val(pos, kw, i, k, default) for i, (k, default) in enumerate(fields)}
        return "file_search", "检索文件", {**params, "save_to": save_to}

    if chain == ["ctx", "window", "launch"]:
        target = str(_arg_val(pos, kw, 0, "target", "") or "")
        args = str(_arg_val(pos, kw, 1, "args", "") or "")
        return "app_launch", f"启动「{target[:20]}」", {"target": target, "args": args, "wait_ms": 800}

    # ---- ctx.uia.* ----
    if chain == ["ctx", "uia", "click_control"]:
        win = str(_arg_val(pos, kw, 0, "window_title", "") or "")
        cname = str(_arg_val(pos, kw, 1, "control_name", "") or "")
        aid = str(_arg_val(pos, kw, 2, "automation_id", "") or "")
        ctype = str(_arg_val(pos, kw, 3, "control_type", "") or "")
        return "uia_click", f"点击控件「{cname or aid or ctype}」", {
            "window_title": win, "control_name": cname, "automation_id": aid, "control_type": ctype
        }

    if chain == ["ctx", "uia", "set_text"]:
        text = str(_arg_val(pos, kw, 0, "text", "") or "")
        win = str(_arg_val(pos, kw, 1, "window_title", "") or "")
        cname = str(_arg_val(pos, kw, 2, "control_name", "") or "")
        aid = str(_arg_val(pos, kw, 3, "automation_id", "") or "")
        return "uia_set_text", f"控件写入「{text[:14]}」", {
            "text": text, "window_title": win, "control_name": cname, "automation_id": aid
        }

    if chain == ["ctx", "uia", "get_text"]:
        win = str(_arg_val(pos, kw, 0, "window_title", "") or "")
        cname = str(_arg_val(pos, kw, 1, "control_name", "") or "")
        aid = str(_arg_val(pos, kw, 2, "automation_id", "") or "")
        var = save_to or "ctrl_text"
        return "uia_get_text", f"读取控件文本 → {var}", {
            "window_title": win, "control_name": cname, "automation_id": aid, "save_to": var
        }

    # ---- ctx.vision.* / ctx.ocr.* ----
    if chain == ["ctx", "vision", "click_image"]:
        tpl = str(_arg_val(pos, kw, 0, "template", "") or "")
        timeout = float(_arg_val(pos, kw, 1, "timeout_sec", 8.0) or 8.0)
        conf = float(_arg_val(pos, kw, 2, "confidence", 0.82) or 0.82)
        return "image_click", f"找图点击「{tpl}」", {"template": tpl, "timeout_sec": timeout, "confidence": conf}

    if chain == ["ctx", "vision", "wait_image"]:
        tpl = str(_arg_val(pos, kw, 0, "template", "") or "")
        state = str(_arg_val(pos, kw, 1, "state", "appear") or "appear")
        timeout = float(_arg_val(pos, kw, 2, "timeout_sec", 10.0) or 10.0)
        conf = float(_arg_val(pos, kw, 3, "confidence", 0.82) or 0.82)
        return "image_wait", f"等待图像「{tpl}」", {
            "template": tpl, "state": state, "timeout_sec": timeout, "confidence": conf
        }

    if chain == ["ctx", "ocr", "click_text"]:
        query = str(_arg_val(pos, kw, 0, "text", "") or "")
        timeout = float(_arg_val(pos, kw, 1, "timeout", 8.0) or 8.0)
        exact = bool(_arg_val(pos, kw, 4, "exact", False))
        scope = {k: _arg_val(pos, kw, i, k) for i, k in [(2, "region"), (3, "window_title")]
                 if i < len(pos) or k in kw}
        return "ocr_click", f"点击文字「{query[:16]}」", {"query": query, "timeout_sec": timeout, "exact": exact, **scope}

    if chain == ["ctx", "ocr", "read"]:
        reg = _arg_val(pos, kw, 0, "region", None)
        win = str(_arg_val(pos, kw, 1, "window_title", "") or "")
        var = save_to or "screen_text"
        return "ocr_read", f"OCR 读屏 → {var}", {"region": reg, "window_title": win, "save_to": var}

    if chain == ["ctx", "screenshot"]:
        fn = _arg_val(pos, kw, 0, "filename", None) or ""
        win = str(_arg_val(pos, kw, 2, "window_title", "") or "")
        var = save_to or "shot_path"
        return "screenshot", "截取屏幕留档", {"filename": str(fn), "window_title": win, "save_to": var}

    # ---- ctx.web.* ----
    if chain == ["ctx", "web", "connect"]:
        mode = str(_arg_val(pos, kw, 0, "mode", "cdp") or "cdp")
        cdp = str(_arg_val(pos, kw, 1, "cdp_url", "http://127.0.0.1:9222") or "http://127.0.0.1:9222")
        ch = str(_arg_val(pos, kw, 2, "channel", "chrome") or "chrome")
        hl = bool(_arg_val(pos, kw, 3, "headless", False))
        return "web_connect", "连接 / 启动浏览器", {"mode": mode, "cdp_url": cdp, "channel": ch, "headless": hl, "window_state": _arg_val(pos, kw, 7, "window_state", "keep")}

    if chain == ["ctx", "web", "goto"]:
        url = str(_arg_val(pos, kw, 0, "url", "") or "")
        wu = str(_arg_val(pos, kw, 1, "wait_until", "domcontentloaded") or "domcontentloaded")
        return "web_goto", f"网页跳转 {url[:28]}", {"url": url, "wait_until": wu, "timeout_ms": _arg_val(pos, kw, 2, "timeout_ms", 30000), "window_state": _arg_val(pos, kw, 3, "window_state", "keep")}

    if chain == ["ctx", "web", "click"]:
        sel = str(_arg_val(pos, kw, 0, "selector", "") or "")
        btn = str(_arg_val(pos, kw, 1, "button", "left") or "left")
        clicks = int(_arg_val(pos, kw, 2, "clicks", 1) or 1)
        params_c: dict[str, Any] = {"selector": sel, "button": btn, "clicks": clicks}
        if "selector_candidates" in kw and isinstance(kw["selector_candidates"][1], list):
            params_c["selector_candidates"] = list(kw["selector_candidates"][1])
        if "action" in kw and kw["action"][1] == "hover":
            params_c["action"] = "hover"
        if "until_selector" in kw and str(kw["until_selector"][1] or "").strip():
            params_c["until_selector"] = str(kw["until_selector"][1]).strip()
            params_c["until_state"] = str(_arg_val(pos, kw, 99, "until_state", "visible") or "visible")
            params_c["until_timeout_ms"] = int(_arg_val(pos, kw, 99, "until_timeout_ms", 2200) or 2200)
            params_c["until_attempts"] = int(_arg_val(pos, kw, 99, "until_attempts", 3) or 3)
        if "precondition" in kw and isinstance(kw["precondition"][1], dict):
            params_c["precondition"] = dict(kw["precondition"][1])
        verb_lbl = "悬停网页元素" if params_c.get("action") == "hover" else "点击网页元素"
        return "web_click", f"{verb_lbl} {sel[:22]}", params_c

    if chain == ["ctx", "web", "input_text"]:
        sel = str(_arg_val(pos, kw, 0, "selector", "") or "")
        text = str(_arg_val(pos, kw, 1, "text", "") or "")
        imode = str(_arg_val(pos, kw, 2, "input_mode", "fill") or "fill")
        cb = bool(_arg_val(pos, kw, 3, "clear_before", True))
        pe = bool(_arg_val(pos, kw, 4, "press_enter", False))
        params_in: dict[str, Any] = {
            "selector": sel, "text": text, "input_mode": imode, "clear_before": cb, "press_enter": pe
        }
        if "selector_candidates" in kw and isinstance(kw["selector_candidates"][1], list):
            params_in["selector_candidates"] = list(kw["selector_candidates"][1])
        if "precondition" in kw and isinstance(kw["precondition"][1], dict):
            params_in["precondition"] = dict(kw["precondition"][1])
        return "web_input", f"网页填写「{text[:14]}」", params_in

    if chain == ["ctx", "web", "wait_for"]:
        sel = str(_arg_val(pos, kw, 0, "selector", "") or "")
        st = str(_arg_val(pos, kw, 1, "state", "visible") or "visible")
        tms = int(_arg_val(pos, kw, 2, "timeout_ms", 15000) or 15000)
        return "web_wait", f"等待网页元素 {sel[:22]}", {"selector": sel, "state": st, "timeout_ms": tms}

    if chain == ["ctx", "web", "extract"]:
        sel = str(_arg_val(pos, kw, 0, "selector", "") or "")
        et = str(_arg_val(pos, kw, 1, "extract_type", "inner_text") or "inner_text")
        aname = str(_arg_val(pos, kw, 2, "attr_name", "") or "")
        var = save_to or "web_data"
        extra = {"attr_name": aname} if aname else {}
        return "web_extract", f"提取网页内容 → {var}", {"selector": sel, "extract_type": et, "save_to": var, **extra}

    if chain == ["ctx", "web", "select_option"]:
        sel = str(_arg_val(pos, kw, 0, "selector", "") or "")
        val = str(_arg_val(pos, kw, 1, "value", "") or "")
        lbl = str(_arg_val(pos, kw, 2, "label", "") or "")
        return "web_select", f"网页下拉选择 {sel[:20]}", {"selector": sel, "value": val, "label": lbl}

    if chain == ["ctx", "web", "eval_js"]:
        sc = str(_arg_val(pos, kw, 0, "script", "") or "")
        var = save_to or "js_result"
        return "web_eval_js", f"执行网页 JS → {var}", {"script": sc, "save_to": var}

    if chain == ["ctx", "web", "switch_tab"]:
        match = str(_arg_val(pos, kw, 0, "match", "") or "")
        new_url = str(_arg_val(pos, kw, 2, "new_url", _arg_val(pos, kw, 1, "new_url", "")) or "")
        close_cur = bool(_arg_val(pos, kw, 3, "close_current", False))
        p_tab: dict[str, Any] = {"match": match, "new_url": new_url}
        if close_cur:
            p_tab["close_current"] = True
        return "web_switch_tab", "关闭当前标签页" if (close_cur and not match and not new_url) else "切换 / 新建标签页", p_tab

    if chain == ["ctx", "web", "scroll"]:
        dy = int(_arg_val(pos, kw, 0, "delta_y", 600) or 600)
        sel = str(_arg_val(pos, kw, 1, "selector", "") or "")
        return "web_scroll", f"网页滚动 ({dy}px)", {"delta_y": dy, "selector": sel}

    if chain == ["ctx", "web", "upload_file"]:
        sel = str(_arg_val(pos, kw, 0, "selector", "") or "")
        fp = str(_arg_val(pos, kw, 1, "file_path", "") or "")
        tms = int(_arg_val(pos, kw, 2, "timeout_ms", 10000) or 10000)
        return "web_upload_file", f"上传文件 {sel[:22]}", {"selector": sel, "file_path": fp, "timeout_ms": tms}

    if chain == ["ctx", "web", "download"]:
        sel = str(_arg_val(pos, kw, 0, "selector", "") or "")
        url = str(_arg_val(pos, kw, 1, "url", "") or "")
        filename = str(_arg_val(pos, kw, 2, "filename", "") or "")
        save_dir = str(_arg_val(pos, kw, 3, "save_dir", "") or "")
        tms = int(_arg_val(pos, kw, 4, "timeout_ms", 30000) or 30000)
        var = save_to or "download_path"
        return "web_download", f"等待网页下载 → {var}", {
            "selector": sel, "url": url, "filename": filename, "save_dir": save_dir,
            "save_to": var, "timeout_ms": tms,
        }

    # ---- ctx.approval / ctx.pool / ctx.http / ctx.ai / ctx.sleep / ctx.log / ctx.call_workflow ----
    if chain == ["ctx", "approval", "request"]:
        if len(kw) != len(call.keywords):
            return None
        title = str(_arg_val(pos, kw, 0, "title", "请人工处理") or "请人工处理")
        prompt = str(_arg_val(pos, kw, 1, "prompt", "") or "")
        atype = str(_arg_val(pos, kw, 2, "approval_type", "text_input") or "text_input")
        cmode = str(_arg_val(pos, kw, 3, "capture_mode", "region") or "region")
        wsel = str(_arg_val(pos, kw, 5, "web_selector", "") or "")
        var = save_to or "client_feedback"
        return "human_approval", f"远程协助「{title[:16]}」", {
            "title": title, "prompt": prompt, "approval_type": atype,
            "capture_mode": cmode, "web_selector": wsel, "save_to": var,
            **{key: kw[key][1] for key in ("window_title", "region", "timeout_sec", "takeover_plan", "image_file", "auto_approve") if key in kw},
            **({"allow_takeover": bool(kw["allow_takeover"][1])} if "allow_takeover" in kw else {}),
            **({"on_reject": str(kw["on_reject"][1])} if "on_reject" in kw and str(kw["on_reject"][1] or "").strip() else {}),
        }

    if chain == ["ctx", "pool", "pop"]:
        pname = str(_arg_val(pos, kw, 0, "pool_name", "") or "")
        var = save_to or "pool_item"
        params = {"pool_name": pname, "save_to": var, "fresh": _arg_val(pos, kw, 2, "fresh", False) is True}
        vid = str(_arg_val(pos, kw, 3, "view_id", "") or "")
        if vid:
            params["view_id"] = vid
        return "pool_pop", f"数据池取数「{pname}」→ {var}", params

    if chain == ["ctx", "pool", "push"]:
        pname = str(_arg_val(pos, kw, 0, "pool_name", "") or "")
        val = _arg_val(pos, kw, 1, "item", "")
        if isinstance(val, dict):
            return "pool_push", f"追加数据池「{pname}」", {"pool_name": pname, "cells": val, "value": ""}
        return "pool_push", f"追加数据池「{pname}」", {"pool_name": pname, "value": val}

    if chain == ["ctx", "pool", "update"]:
        pname = str(_arg_val(pos, kw, 0, "pool_name", "") or "")
        cells = _arg_val(pos, kw, 1, "cells", {})
        rid = str(_arg_val(pos, kw, 2, "row_id", "") or "")
        st = str(_arg_val(pos, kw, 3, "status", "") or "")
        return "pool_update", f"更新数据行「{pname or '当前行'}」", {
            "pool_name": pname,
            "cells": cells if isinstance(cells, dict) else {},
            "row_id": rid,
            "status": st,
        }

    if chain == ["ctx", "pool", "find"]:
        pname = str(_arg_val(pos, kw, 0, "pool_name", "") or "")
        fkey = str(_arg_val(pos, kw, 1, "field_key", "") or "")
        val = _arg_val(pos, kw, 2, "value", "")
        op_val = str(_arg_val(pos, kw, 3, "op", "eq") or "eq")
        var = save_to or "found_row"
        return "pool_find", f"查询数据表「{pname}」→ {var}", {
            "pool_name": pname, "field_key": fkey, "value": val, "op": op_val, "save_to": var,
        }

    if chain == ["ctx", "http", "request"]:
        method = str(_arg_val(pos, kw, 0, "method", "GET") or "GET").upper()
        url = str(_arg_val(pos, kw, 1, "url", "") or "")
        body = _arg_val(pos, kw, 4, "json_body", "")
        var = save_to or "http_resp"
        return "http_request", f"HTTP {method} {url[:22]}", {
            "method": method, "url": url, "body": body if body is not None else "", "save_to": var
        }

    if chain in (["ctx", "http", "get"], ["ctx", "http", "post"]):
        method = chain[2].upper()
        url = str(_arg_val(pos, kw, 0, "url", "") or "")
        body = _arg_val(pos, kw, 1, "json_body", "") if method == "POST" else ""
        var = save_to or "http_resp"
        return "http_request", f"HTTP {method} {url[:22]}", {
            "method": method, "url": url, "body": body if body is not None else "", "save_to": var
        }

    if chain == ["ctx", "ai", "ask"]:
        prompt = str(_arg_val(pos, kw, 0, "prompt", "") or "")
        ej = bool(_arg_val(pos, kw, 1, "expect_json", False))
        var = save_to or "ai_reply"
        return "ai_ask", f"AI 决策 → {var}", {"prompt": prompt, "expect_json": ej, "save_to": var}

    if chain == ["ctx", "ai", "see"]:
        prompt = str(_arg_val(pos, kw, 0, "prompt", "") or "")
        win = str(_arg_val(pos, kw, 1, "window_title", "") or "")
        var = save_to or "ai_pos"
        return "ai_vision", f"AI 视觉定位 → {var}", {"prompt": prompt, "window_title": win, "save_to": var}

    if chain == ["ctx", "ai", "agent"]:
        # Preserve dynamic **options in Python instead of dropping permissions.
        if len(kw) != len(call.keywords) or len(pos) > 1:
            return None
        options = {name: value for name, (_, value) in kw.items()}
        goal = str(_arg_val(pos, kw, 0, "goal", "") or "")
        max_steps = int(options.get("max_steps") or 12)
        return "ai_agent", f"AI 自主完成：{goal[:18]}", {
            "goal": goal,
            "success_criteria": str(options.get("success_criteria") or ""),
            "scope": str(options.get("scope") or "auto"),
            "max_steps": max(1, min(30, max_steps)),
            "stagnation_limit": int(options.get("stagnation_limit") or 3),
            **{name: bool(options.get(name, True)) for name in _AGENT_FLAGS},
            "model": str(options.get("model") or ""),
            "window_title": str(options.get("window_title") or ""),
            **({"vision_mode": str(options["vision_mode"])} if options.get("vision_mode") in ("always", "structure_first") else {}),
            "fail_if_unsuccessful": bool(options.get("fail_if_unsuccessful", True)),
            "save_to": save_to or "agent_result",
        }

    if chain == ["ctx", "wait_ready"]:
        if pos or len(kw) != len(call.keywords) or not all(ok for ok, _ in kw.values()):
            return None
        params = {k: v for k, (_, v) in kw.items()}
        return "wait", "智能等待", {**params, "smart_wait": True}

    if chain == ["ctx", "sleep"]:
        sec = float(_arg_val(pos, kw, 0, "seconds", 1.0) or 1.0)
        ms = max(0, int(round(sec * 1000)))
        lbl = f"{sec:.1f}s" if ms >= 1000 else f"{ms}ms"
        return "wait", f"停顿等待 {lbl}", {"ms": ms}

    if chain == ["ctx", "log"]:
        msg = str(_arg_val(pos, kw, 0, "message", "") or "")
        lvl = str(_arg_val(pos, kw, 1, "level", "info") or "info")
        return "log_message", f"日志「{msg[:18]}」", {"message": msg, "level": lvl}

    if chain == ["ctx", "call_workflow"]:
        wf_id = str(_arg_val(pos, kw, 0, "workflow_id", "") or "")
        v = _arg_val(pos, kw, 1, "variables", {})
        params: dict[str, Any] = {"workflow_id": wf_id, "variables": v or {}}
        if save_to:
            params["save_to"] = save_to
        return "call_workflow", f"调用子流程 {wf_id}", params

    return None


def _match_ctx_vars_target(target: ast.AST) -> Optional[str]:
    """Match `ctx.vars['foo']` assignment target and return `'foo'`."""
    if isinstance(target, ast.Subscript):
        chain = _attr_chain(target.value)
        if chain == ["ctx", "vars"]:
            ok, key = _lit(target.slice)
            if ok and isinstance(key, str):
                return key
    return None


def _is_loop_boilerplate_stmt(stmt: ast.stmt, loop_var: str) -> bool:
    """Detect generated `ctx.vars['loop_index'] = _i` or `ctx.vars[item] = item` inside a loop body."""
    if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1:
        return False
    k = _match_ctx_vars_target(stmt.targets[0])
    if not k:
        return False
    return isinstance(stmt.value, ast.Name) and stmt.value.id == loop_var and (k == "loop_index" or k == loop_var)


def _static_pool_loop(stmt: ast.For, call: ast.Call, loop_var: str) -> bool:
    """Keep the original Python when parsing would change selection, scope or acknowledgement."""
    if len(call.args) > 2 or any(kw.arg is None for kw in call.keywords):
        return False
    names = ("pool_name", "max_items")
    args = dict(zip(names, call.args))
    for kw in call.keywords:
        if kw.arg in args or kw.arg not in (*names, "view_id", "reliable_consume", "single_pass"):
            return False
        args[kw.arg] = kw.value
    types = {"pool_name": str, "max_items": int, "view_id": str, "reliable_consume": bool, "single_pass": bool}
    if "pool_name" not in args or any(type(_lit(node)[1]) is not types[key] for key, node in args.items()):
        return False
    body = stmt.body[1:] if _is_loop_boilerplate_stmt(stmt.body[0], loop_var) else stmt.body

    def reads_local(node: ast.AST) -> bool:
        if isinstance(node, ast.For) and isinstance(node.target, ast.Name) and node.target.id == loop_var:
            return reads_local(node.iter)
        if isinstance(node, ast.Name) and node.id == loop_var and isinstance(node.ctx, ast.Load):
            return True
        return any(reads_local(child) for child in ast.iter_child_nodes(node))

    return not any(reads_local(child) for child in body)


def _extract_comment_meta(lines: list[str], start_lineno: int, prev_end_lineno: int) -> tuple[Optional[str], bool, Optional[str]]:
    """
    Inspect comment lines immediately preceding `start_lineno` (after `prev_end_lineno`).
    Returns `(custom_name, has_breakpoint, step_id)`.
    """
    for ln in range(start_lineno - 1, prev_end_lineno, -1):
        if ln < 1 or ln > len(lines):
            continue
        raw = lines[ln - 1]
        s = raw.strip()
        if not s:
            continue
        if not s.startswith("#"):
            break
        # Skip global file banner comments
        if "Orlume Studio" in s or "AutoForge Studio" in s or "Runfold Studio" in s or "Runfold · 步骤流" in s or "修改下方代码" in s:
            break
        m = _STEP_HEADER_RE.match(raw)
        if m:
            flags = m.group("flags") or ""
            if "[已禁用]" in flags:
                break
            name = (m.group("name") or "").strip() or None
            sid = m.group("sid") or None
            bp = "[断点]" in flags
            return name, bp, sid
        break
    return None, False, None


def _collect_disabled_steps_between(
    lines: list[str],
    after_lineno: int,
    before_lineno: int,
    indent_col: int,
    existing_by_id: dict[str, WorkflowStep],
) -> list[WorkflowStep]:
    """Recover `[已禁用]` steps sitting cleanly between AST statements at the matching indentation level."""
    found: list[WorkflowStep] = []
    ln = after_lineno + 1
    while ln < before_lineno:
        if ln < 1 or ln > len(lines):
            ln += 1
            continue
        raw = lines[ln - 1]
        stripped = raw.lstrip(" ")
        col = len(raw) - len(stripped)
        if col == indent_col and stripped.startswith("#"):
            m = _STEP_HEADER_RE.match(raw)
            if m and "[已禁用]" in (m.group("flags") or ""):
                sid = m.group("sid") or ""
                name = (m.group("name") or "").strip()
                bp = "[断点]" in (m.group("flags") or "")
                if sid and sid in existing_by_id:
                    cloned = existing_by_id[sid].model_copy(deep=True)
                    cloned.enabled = False
                    cloned.breakpoint = bp
                    if name:
                        cloned.name = name
                    found.append(cloned)
                else:
                    # Try parsing the commented-out line immediately below
                    next_code = ""
                    if ln < len(lines):
                        dm = _DISABLED_CODE_RE.match(lines[ln])
                        if dm:
                            next_code = dm.group("code").strip()
                    step_obj: Optional[WorkflowStep] = None
                    if next_code:
                        try:
                            sub_mod = ast.parse(next_code)
                            stmt = sub_mod.body[0] if sub_mod.body else None
                            if isinstance(stmt, (ast.Expr, ast.Assign)) and isinstance(stmt.value, ast.Call):
                                parsed = None
                                if isinstance(stmt, ast.Expr):
                                    parsed = _parse_ctx_call(stmt.value)
                                elif len(stmt.targets) == 1 and _attr_chain(stmt.value.func) == ["ctx", "ai", "agent"]:
                                    save_to = _match_ctx_vars_target(stmt.targets[0])
                                    if save_to is not None:
                                        parsed = _parse_ctx_call(stmt.value, save_to=save_to)
                                if parsed:
                                    stype, dname, params = parsed
                                    step_obj = WorkflowStep(
                                        id=sid or new_id("step"),
                                        name=name or dname,
                                        type=stype,
                                        enabled=False,
                                        breakpoint=bp,
                                        params=params,
                                    )
                        except Exception:
                            pass
                    if step_obj is None:
                        step_obj = WorkflowStep(
                            id=sid or new_id("step"),
                            name=name or "已禁用步骤",
                            type="python_script",
                            enabled=False,
                            breakpoint=bp,
                            params={"code": next_code or "pass"},
                        )
                    found.append(step_obj)
        ln += 1
    return found


def _merge_with_existing(
    existing_by_id: dict[str, WorkflowStep],
    sid: Optional[str],
    step_type: str,
    header_name: Optional[str],
    default_name: str,
    parsed_params: dict[str, Any],
    breakpoint: bool,
    children: list[WorkflowStep] | None = None,
    else_children: list[WorkflowStep] | None = None,
) -> WorkflowStep:
    """
    Merge parsed Python call parameters onto the existing WorkflowStep (if `@af:<id>` matches),
    preserving thumbnails, smart-wait tuning, ready_patch, comment, retry_count, delay_before_ms, etc.
    """
    old = existing_by_id.get(sid) if sid else None
    if old and old.type == step_type:
        merged_params = dict(old.params or {})
        if step_type == "loop":
            merged_params.pop("reliable_consume", None)
            merged_params.pop("view_id", None)
            merged_params.pop("single_pass", None)
        merged_params.update(parsed_params)

        # Smart name refresh: if user edited key content in code (e.g., text_input text / web_goto url)
        # while leaving the auto-generated header comment unchanged, refresh the display name cleanly!
        final_name = header_name or old.name or default_name
        if step_type == "text_input" and old.params.get("text") != parsed_params.get("text") and final_name == old.name:
            final_name = default_name
        elif step_type == "web_goto" and old.params.get("url") != parsed_params.get("url") and final_name == old.name:
            final_name = default_name
        elif step_type == "wait" and old.params.get("ms") != parsed_params.get("ms") and final_name == old.name:
            final_name = default_name
        elif step_type == "mouse_click" and (
            old.params.get("x") != parsed_params.get("x") or old.params.get("y") != parsed_params.get("y")
        ) and final_name == old.name:
            # Update coordinate suffix in name if present
            final_name = re.sub(r"\(\d+,\s*\d+\)", f"({parsed_params.get('x', 0)}, {parsed_params.get('y', 0)})", final_name)

        return WorkflowStep(
            id=old.id,
            name=final_name,
            type=step_type,
            enabled=True,
            breakpoint=breakpoint,
            thumbnail=old.thumbnail,
            delay_before_ms=old.delay_before_ms,
            delay_after_ms=old.delay_after_ms,
            retry_count=old.retry_count,
            retry_interval_ms=old.retry_interval_ms,
            on_error=old.on_error,
            comment=old.comment,
            params=merged_params,
            children=children if children is not None else [],
            else_children=else_children if else_children is not None else [],
        )

    return WorkflowStep(
        id=sid if (sid and sid not in existing_by_id) else new_id("step"),
        name=header_name or default_name,
        type=step_type,
        enabled=True,
        breakpoint=breakpoint,
        params=parsed_params,
        children=children if children is not None else [],
        else_children=else_children if else_children is not None else [],
    )


def _get_stmt_source(lines: list[str], stmt: ast.stmt, base_indent: int) -> str:
    start = max(1, stmt.lineno)
    end = max(start, getattr(stmt, "end_lineno", start) or start)
    chunk = lines[start - 1 : end]
    out: list[str] = []
    for ln in chunk:
        if len(ln) >= base_indent and ln[:base_indent] == " " * base_indent:
            out.append(ln[base_indent:])
        else:
            out.append(ln.lstrip() if base_indent > 0 else ln)
    return "\n".join(out).rstrip()


def _parse_block(
    stmts: list[ast.stmt],
    code: str,
    lines: list[str],
    existing_by_id: dict[str, WorkflowStep],
    block_start_line: int,
    block_end_line: int,
    indent_col: int,
) -> list[WorkflowStep]:
    steps: list[WorkflowStep] = []
    prev_end = block_start_line

    # Accumulator for consecutive arbitrary custom Python statements
    raw_py_buf: list[str] = []
    raw_py_meta: tuple[Optional[str], bool, Optional[str]] = (None, False, None)
    in_tagged_py_block = False

    def flush_raw_py() -> None:
        nonlocal raw_py_buf, raw_py_meta, in_tagged_py_block
        in_tagged_py_block = False
        if not raw_py_buf:
            return
        joined = "\n".join(raw_py_buf).strip()
        hname, bp, sid = raw_py_meta
        raw_py_buf = []
        raw_py_meta = (None, False, None)
        if not joined or joined == "pass":
            return
        first_line = joined.splitlines()[0][:24]
        steps.append(
            _merge_with_existing(
                existing_by_id,
                sid,
                "python_script",
                hname,
                f"Python 代码 ({first_line})",
                {"code": joined},
                bp,
            )
        )

    for stmt in stmts:
        # Recover any `[已禁用]` steps between previous statement and this one
        disabled_between = _collect_disabled_steps_between(lines, prev_end, stmt.lineno, indent_col, existing_by_id)
        if disabled_between:
            flush_raw_py()
            steps.extend(disabled_between)

        # Skip lone `pass` placeholders inside empty branches unless explicitly tagged
        hname, bp, sid = _extract_comment_meta(lines, stmt.lineno, prev_end)
        stmt_end = getattr(stmt, "end_lineno", stmt.lineno) or stmt.lineno

        if isinstance(stmt, ast.Pass) and not sid:
            prev_end = stmt_end
            continue

        # If this statement carries an explicit `@af:<id>` belonging to an existing `python_script` step,
        # OR is contiguous inside that tagged python_script block without a new step header, keep it grouped!
        if sid and sid in existing_by_id and existing_by_id[sid].type == "python_script":
            flush_raw_py()
            raw_py_buf.append(_get_stmt_source(lines, stmt, indent_col))
            raw_py_meta = (hname, bp, sid)
            in_tagged_py_block = True
            prev_end = stmt_end
            continue

        if in_tagged_py_block and not hname and not sid and stmt.lineno <= prev_end + 1:
            raw_py_buf.append(_get_stmt_source(lines, stmt, indent_col))
            prev_end = stmt_end
            continue
        if in_tagged_py_block:
            flush_raw_py()

        if isinstance(stmt, ast.With) and len(stmt.items) == 1:
            group = stmt.items[0].context_expr
            if isinstance(group, ast.Call) and _attr_chain(group.func) == ["ctx", "step_group"]:
                flush_raw_py()
                children = _parse_block(stmt.body, code, lines, existing_by_id, stmt.lineno, stmt_end + 1, indent_col + 4)
                steps.append(_merge_with_existing(existing_by_id, sid, "step_group", hname, "步骤组", {}, bp, children=children))
                prev_end = stmt_end
                continue

        if (isinstance(stmt, ast.Match) and isinstance(stmt.subject, ast.Call)
                and _attr_chain(stmt.subject.func) == ["ctx", "choose_entry"]):
            pos, kw = _extract_call_args(stmt.subject)
            names = _arg_val(pos, kw, 0, "entries")
            numbered = isinstance(names, list) and len(names) == len(stmt.cases) and all(
                not c.guard and isinstance(c.pattern, ast.MatchValue) and _lit(c.pattern.value) == (True, i)
                for i, c in enumerate(stmt.cases, 1)
            )
            empty = (names == [] and len(stmt.cases) == 1 and not stmt.cases[0].guard
                     and isinstance(stmt.cases[0].pattern, ast.MatchAs)
                     and all(isinstance(s, ast.Pass) for s in stmt.cases[0].body))
            if (numbered or empty) and len(kw) == len(stmt.subject.keywords) and all(ok for ok, _ in [*pos, *kw.values()]):
                flush_raw_py()
                entries = []
                for case in stmt.cases:
                    children = _parse_block(case.body, code, lines, existing_by_id, case.pattern.lineno,
                                            case.body[-1].end_lineno + 1, indent_col + 8)
                    if len(children) == 1:
                        entries.append(children[0])
                    elif children:
                        entries.append(WorkflowStep(type="step_group", name="步骤组", children=children))
                params = {"avoid_repeat": _arg_val(pos, kw, 2, "avoid_repeat", True),
                          "save_to": _arg_val(pos, kw, 3, "save_to", "entry")}
                steps.append(_merge_with_existing(existing_by_id, sid, "random_choice", hname, "随机入口",
                                                  params, bp, children=entries))
                prev_end = stmt_end
                continue

        # 1) Standalone `ctx.*(...)` call expression
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
            parsed = _parse_ctx_call(stmt.value)
            if parsed:
                flush_raw_py()
                stype, dname, params = parsed
                steps.append(_merge_with_existing(existing_by_id, sid, stype, hname, dname, params, bp))
                prev_end = stmt_end
                continue

        # 2) `ctx.vars['k'] = ...` assignment (either returning ctx call OR set_var!)
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
            var_key = _match_ctx_vars_target(stmt.targets[0])
            if var_key is not None:
                if isinstance(stmt.value, ast.Call):
                    parsed = _parse_ctx_call(stmt.value, save_to=var_key)
                    if parsed:
                        flush_raw_py()
                        stype, dname, params = parsed
                        steps.append(_merge_with_existing(existing_by_id, sid, stype, hname, dname, params, bp))
                        prev_end = stmt_end
                        continue
                ok, lit_val = _lit(stmt.value)
                flush_raw_py()
                if ok:
                    val_str = lit_val if isinstance(lit_val, str) else json.dumps(lit_val, ensure_ascii=False)
                    steps.append(
                        _merge_with_existing(
                            existing_by_id,
                            sid,
                            "set_var",
                            hname,
                            f"设置变量 {var_key}",
                            {"key": var_key, "value": val_str, "is_expression": False},
                            bp,
                        )
                    )
                else:
                    expr_src = ast.get_source_segment(code, stmt.value) or ""
                    steps.append(
                        _merge_with_existing(
                            existing_by_id,
                            sid,
                            "set_var",
                            hname,
                            f"计算变量 {var_key}",
                            {"key": var_key, "value": expr_src.strip(), "is_expression": True},
                            bp,
                        )
                    )
                prev_end = stmt_end
                continue

        # 2.5) `continue` / `break` -> loop_control
        if isinstance(stmt, ast.Continue):
            flush_raw_py()
            steps.append(
                _merge_with_existing(
                    existing_by_id, sid, "loop_control", hname, "跳过本轮继续下一项 (continue)", {"action": "continue"}, bp
                )
            )
            prev_end = stmt_end
            continue

        if isinstance(stmt, ast.Break):
            flush_raw_py()
            steps.append(
                _merge_with_existing(
                    existing_by_id, sid, "loop_control", hname, "跳出当前循环 (break)", {"action": "break"}, bp
                )
            )
            prev_end = stmt_end
            continue

        # 3) `if <expr>: ... [else: ...]` -> condition_if (recognizes structured ctx.check_* AND raw Python!)
        if isinstance(stmt, ast.If):
            flush_raw_py()
            expr_src = (ast.get_source_segment(code, stmt.test) or "True").strip()
            cond_params, cond_default_name = _parse_condition_test(stmt.test, expr_src)
            body_end = (stmt.orelse[0].lineno - 1) if stmt.orelse else stmt_end
            children = _parse_block(
                stmt.body, code, lines, existing_by_id,
                stmt.lineno, body_end + 1, indent_col + 4,
            )
            else_children: list[WorkflowStep] = []
            if stmt.orelse:
                # Find the `else:` line above `stmt.orelse[0]` so header comments right below `else:` are preserved!
                else_start = stmt.lineno
                for ln_no in range(stmt.orelse[0].lineno - 1, stmt.lineno, -1):
                    if lines[ln_no - 1].strip().startswith("else:"):
                        else_start = ln_no
                        break
                else_children = _parse_block(
                    stmt.orelse, code, lines, existing_by_id,
                    else_start, stmt_end + 1, indent_col + 4,
                )
            steps.append(
                _merge_with_existing(
                    existing_by_id,
                    sid,
                    "condition_if",
                    hname,
                    cond_default_name,
                    cond_params,
                    bp,
                    children=children,
                    else_children=else_children,
                )
            )
            prev_end = stmt_end
            continue

        # 4) `for ... in ctx.iter_list(...)` -> loop_list; `for _i in range(N):` / `ctx.vars` -> loop
        if isinstance(stmt, ast.For) and isinstance(stmt.target, ast.Name) and not stmt.orelse:
            loop_var = stmt.target.id

            if isinstance(stmt.iter, ast.Call) and _attr_chain(stmt.iter.func) == ["ctx", "iter_list"]:
                pos_l, kw_l = _extract_call_args(stmt.iter)
                if not any(not ok for ok, _ in pos_l) and not any(not ok for ok, _ in kw_l.values()):
                    flush_raw_py()
                    ll_params: dict[str, Any] = {k: v for k, (ok, v) in kw_l.items() if ok}
                    ll_params.setdefault("source_mode", "web_cards")
                    ll_params["item_var"] = loop_var
                    children = _parse_block(
                        list(stmt.body), code, lines, existing_by_id,
                        stmt.lineno, stmt_end + 1, indent_col + 4,
                    )
                    sm = ll_params.get("source_mode", "web_cards")
                    dname = (
                        f"遍历网页卡片 ({str(ll_params.get('selector', ''))[:16]})"
                        if sm == "web_cards"
                        else f"遍历桌面控件列表 ({str(ll_params.get('window_title', '') or '当前窗口')[:14]})"
                        if sm == "uia_items"
                        else f"遍历找字卡片「{str(ll_params.get('query', ''))[:12]}」"
                        if sm == "ocr_items"
                        else f"遍历找图卡片「{str(ll_params.get('template', ''))[:12]}」"
                        if sm == "image_items"
                        else "步进遍历卡片"
                    )
                    steps.append(
                        _merge_with_existing(
                            existing_by_id,
                            sid,
                            "loop_list",
                            hname,
                            dname,
                            ll_params,
                            bp,
                            children=children,
                        )
                    )
                    prev_end = stmt_end
                    continue

            loop_params: Optional[dict[str, Any]] = None
            loop_default_name = "循环控制"

            if isinstance(stmt.iter, ast.Call):
                iter_chain = _attr_chain(stmt.iter.func)
                if iter_chain == ["ctx", "iter_pool"] and _static_pool_loop(stmt, stmt.iter, loop_var):
                    pos_p, kw_p = _extract_call_args(stmt.iter)
                    pname = str(_arg_val(pos_p, kw_p, 0, "pool_name", "") or "")
                    m_cap = int(_arg_val(pos_p, kw_p, 1, "max_items", 50) or 0)
                    vid = str(_arg_val(pos_p, kw_p, 2, "view_id", "") or "")
                    loop_params = {"loop_mode": "data_pool", "pool_name": pname, "item_var": loop_var, "max_items": m_cap}
                    if vid:
                        loop_params["view_id"] = vid
                    if _arg_val(pos_p, kw_p, 3, "reliable_consume", False) is True:
                        loop_params["reliable_consume"] = True
                        if sid not in existing_by_id:
                            loop_params["on_item_error"] = "fail"
                    if _arg_val(pos_p, kw_p, 4, "single_pass", True) is False:
                        loop_params["single_pass"] = False
                    loop_default_name = f"遍历数据池「{pname[:14]}」"
                elif iter_chain == ["ctx", "iter_lines"]:
                    pos_l2, kw_l2 = _extract_call_args(stmt.iter)
                    raw_items = _arg_val(pos_l2, kw_l2, 0, "items", [])
                    m_cap = int(_arg_val(pos_l2, kw_l2, 1, "max_items", 50) or 50)
                    items_txt = "\n".join(str(x) for x in raw_items) if isinstance(raw_items, list) else str(raw_items or "")
                    loop_params = {"loop_mode": "text_lines", "items_text": items_txt, "item_var": loop_var, "max_items": m_cap}
                    loop_default_name = f"遍历清单 ({len(items_txt.splitlines())} 项)"
                elif iter_chain == ["range"] and len(stmt.iter.args) == 1:
                    ok, n_val = _lit(stmt.iter.args[0])
                    if ok and isinstance(n_val, int):
                        loop_params = {"loop_mode": "times", "times": max(1, n_val)}
                        loop_default_name = f"循环 {n_val} 次"
                elif iter_chain == ["ctx", "vars", "get"] and len(stmt.iter.args) >= 1:
                    ok, key_val = _lit(stmt.iter.args[0])
                    if ok and isinstance(key_val, str):
                        loop_params = {"loop_mode": "for_each", "items": key_val, "item_var": loop_var}
                        loop_default_name = f"遍历 {key_val}"
            elif isinstance(stmt.iter, ast.Subscript):
                k = _match_ctx_vars_target(stmt.iter)
                if k:
                    loop_params = {"loop_mode": "for_each", "items": k, "item_var": loop_var}
                    loop_default_name = f"遍历 {k}"

            if loop_params is not None:
                flush_raw_py()
                body_stmts = list(stmt.body)
                body_start = stmt.lineno
                if body_stmts and _is_loop_boilerplate_stmt(body_stmts[0], loop_var):
                    body_start = getattr(body_stmts[0], "end_lineno", body_stmts[0].lineno) or body_stmts[0].lineno
                    body_stmts = body_stmts[1:]
                children = _parse_block(
                    body_stmts, code, lines, existing_by_id,
                    body_start, stmt_end + 1, indent_col + 4,
                )
                steps.append(
                    _merge_with_existing(
                        existing_by_id,
                        sid,
                        "loop",
                        hname,
                        loop_default_name,
                        loop_params,
                        bp,
                        children=children,
                    )
                )
                prev_end = stmt_end
                continue

        # 5) `while <expr>:` -> loop (while mode, preserves structured conditions too!)
        if isinstance(stmt, ast.While) and not stmt.orelse:
            flush_raw_py()
            expr_src = (ast.get_source_segment(code, stmt.test) or "True").strip()
            w_cond_params, _ = _parse_condition_test(stmt.test, expr_src)
            children = _parse_block(
                stmt.body, code, lines, existing_by_id,
                stmt.lineno, stmt_end + 1, indent_col + 4,
            )
            steps.append(
                _merge_with_existing(
                    existing_by_id,
                    sid,
                    "loop",
                    hname,
                    f"循环 while {expr_src[:18]}",
                    {"loop_mode": "while", **w_cond_params},
                    bp,
                    children=children,
                )
            )
            prev_end = stmt_end
            continue

        # 6) Any arbitrary custom Python statement -> accumulate cleanly into `python_script`!
        if sid and raw_py_buf:
            flush_raw_py()
        if not raw_py_buf:
            raw_py_meta = (hname, bp, sid)
        raw_py_buf.append(_get_stmt_source(lines, stmt, indent_col))
        prev_end = stmt_end

    flush_raw_py()

    # Recover any trailing `[已禁用]` steps after the last statement
    trailing_disabled = _collect_disabled_steps_between(lines, prev_end, block_end_line, indent_col, existing_by_id)
    if trailing_disabled:
        steps.extend(trailing_disabled)

    return steps


def python_to_steps(
    code: str,
    existing_steps: list[WorkflowStep] | None = None,
) -> tuple[bool, list[WorkflowStep], Optional[str], Optional[int]]:
    """
    Canonical Python → Steps reverse parser.
    Returns `(ok, steps, error_message, error_line)`.
    - Recognizes all AutoForge `ctx.*` calls + `if/else` + `for/while` + disabled steps.
    - Preserves hidden metadata (thumbnails, ready_patch, smart-wait tuning, comments, retries)
      via `@af:<step_id>` linkage against `existing_steps`.
    - Wraps any custom arbitrary Python cleanly in `python_script` steps (zero data loss!).
    """
    src = code or ""
    if not src.strip():
        return True, [], None, None

    try:
        tree = ast.parse(src)
    except SyntaxError as e:
        return False, list(existing_steps or []), f"Python 语法错误（第 {e.lineno or 1} 行）：{e.msg}", e.lineno or 1

    lines = src.splitlines()
    existing_by_id = _index_steps(existing_steps)
    steps = _parse_block(tree.body, src, lines, existing_by_id, 0, len(lines) + 1, 0)
    return True, steps, None, None
