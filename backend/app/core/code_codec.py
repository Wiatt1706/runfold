"""Declarative bidirectional codec between visual `WorkflowStep` actions and `ctx.*` Python AST calls."""
from __future__ import annotations

import ast
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

_MISSING = object()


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


@dataclass(frozen=True)
class ArgSpec:
    param: str
    default: Any = ""
    kind: str = "str"  # str | int | int_or | float | num | bool | opt_int | keys | any | str_or
    pos: bool = False
    arg: str = ""
    parse_idx: int = -1
    omit_if: Any = _MISSING

    @property
    def call_arg(self) -> str:
        return self.arg or self.param

    def render_value(self, p: dict[str, Any]) -> Any:
        k = self.kind
        if k == "int":
            return int(p.get(self.param, self.default))
        if k == "int_or":
            return int(p.get(self.param, self.default) or self.default)
        if k == "float":
            return float(p.get(self.param, self.default))
        if k == "num":
            return p.get(self.param, self.default)
        if k == "bool":
            return bool(p.get(self.param, self.default))
        if k == "opt_int":
            return int(p[self.param]) if p.get(self.param) not in (None, "") else None
        if k == "str_or":
            return p.get(self.param) or self.default
        return p.get(self.param, self.default)

    def parse_value(self, pos: list[tuple[bool, Any]], kw: dict[str, tuple[bool, Any]], idx: int) -> Any:
        slot = self.parse_idx if self.parse_idx >= 0 else idx
        raw = _arg_val(pos, kw, slot, self.call_arg, self.default)
        k = self.kind
        if k in ("str", "str_or"):
            return str(raw or self.default)
        if k in ("int", "int_or"):
            return int(raw or self.default)
        if k in ("float", "num"):
            return float(raw or float(self.default))
        if k == "bool":
            return bool(raw)
        if k == "opt_int":
            return "" if raw is None else raw
        if k == "keys":
            if isinstance(raw, list):
                raw = "+".join(str(x) for x in raw)
            return str(raw or self.default)
        return raw


@dataclass(frozen=True)
class ActionCodecSpec:
    step_type: str
    chain: tuple[str, ...]
    args: tuple[ArgSpec, ...]
    name_fn: Callable[[dict[str, Any]], str]
    save_to_default: Optional[str] = None
    require_save_to_on_parse: bool = False
    render_suffix: str = ""
    parse_extra: dict[str, Any] = field(default_factory=dict)


ACTION_CODECS: tuple[ActionCodecSpec, ...] = (
    ActionCodecSpec(
        "mouse_move", ("ctx", "mouse", "move"),
        (ArgSpec("x", 0, "int", pos=True), ArgSpec("y", 0, "int", pos=True)),
        lambda p: f"移动鼠标 ({p['x']}, {p['y']})",
    ),
    ActionCodecSpec(
        "mouse_drag", ("ctx", "mouse", "drag"),
        (
            ArgSpec("x1", 0, "int", pos=True), ArgSpec("y1", 0, "int", pos=True),
            ArgSpec("x2", 0, "int", pos=True), ArgSpec("y2", 0, "int", pos=True),
            ArgSpec("button", "left", "str"), ArgSpec("duration_sec", 0.45, "float", arg="duration"),
        ),
        lambda p: f"拖拽 ({p['x1']},{p['y1']}) → ({p['x2']},{p['y2']})",
    ),
    ActionCodecSpec(
        "mouse_scroll", ("ctx", "mouse", "scroll"),
        (
            ArgSpec("clicks", -3, "int", pos=True),
            ArgSpec("x", None, "opt_int"), ArgSpec("y", None, "opt_int"),
            ArgSpec("horizontal", False, "bool"),
        ),
        lambda p: f"滚轮滚动 ({p['clicks']})",
    ),
    ActionCodecSpec(
        "key_press", ("ctx", "keyboard", "press"),
        (
            ArgSpec("key", "enter", "str", pos=True),
            ArgSpec("count", 1, "int_or"),
            ArgSpec("hold_ms", 0, "int_or", omit_if=0),
        ),
        lambda p: f"按键 {p['key'].upper()}",
    ),
    ActionCodecSpec(
        "hotkey", ("ctx", "keyboard", "hotkey"),
        (ArgSpec("keys", "ctrl+c", "keys", pos=True),),
        lambda p: f"组合键 {p['keys'].upper()}",
    ),
    ActionCodecSpec(
        "clipboard_set", ("ctx", "input", "set_clipboard"),
        (
            ArgSpec("text", "", "any", pos=True),
            ArgSpec("content_type", "text", "str", omit_if="text"),
        ),
        lambda p: "写入剪贴板" + (f" ({p['content_type']})" if p.get("content_type", "text") != "text" else ""),
    ),
    ActionCodecSpec(
        "clipboard_get", ("ctx", "input", "get_clipboard"),
        (ArgSpec("content_type", "text", "str", omit_if="text"),),
        lambda p: f"读取剪贴板 → {p['save_to']}",
        save_to_default="clip_text",
    ),
    ActionCodecSpec(
        "file_search", ("ctx", "find_file"),
        (
            ArgSpec("directory", "", "any", pos=True),
            ArgSpec("pattern", "", "any", pos=True),
            ArgSpec("recursive", True, "bool"),
            ArgSpec("mode", "unique", "any"),
            ArgSpec("open_result", False, "bool"),
            ArgSpec("timeout_sec", 30, "any"),
        ),
        lambda _p: "检索文件",
        save_to_default="file_path",
        require_save_to_on_parse=True,
    ),
    ActionCodecSpec(
        "app_launch", ("ctx", "window", "launch"),
        (
            ArgSpec("target", "", "str", pos=True),
            ArgSpec("args", "", "str", pos=True),
            ArgSpec("use_shell", False, "bool", omit_if=False),
            ArgSpec("cwd", "", "str", omit_if=""),
            ArgSpec("wait_exit", False, "bool", omit_if=False),
            ArgSpec("timeout_sec", 30, "num", omit_if=30),
        ),
        lambda p: f"启动「{p['target'][:20]}」",
        parse_extra={"wait_ms": 800},
    ),
    ActionCodecSpec(
        "file_ops", ("ctx", "files", "op"),
        (
            ArgSpec("op", "read_text", "str", pos=True),
            ArgSpec("path", "", "str"),
            ArgSpec("target_path", "", "str", omit_if=""),
            ArgSpec("content", "", "any", omit_if=""),
            ArgSpec("encoding", "utf-8", "str", omit_if="utf-8"),
            ArgSpec("parse_format", "raw", "str", omit_if="raw"),
            ArgSpec("append", False, "bool", omit_if=False),
            ArgSpec("pattern", "*", "str", omit_if="*"),
            ArgSpec("timeout_sec", 30, "num", omit_if=30),
            ArgSpec("sheet", "", "str", omit_if=""),
            ArgSpec("header_row", True, "bool", omit_if=True),
        ),
        lambda p: f"文件操作 {p['op']}",
        save_to_default="file_data",
    ),
    ActionCodecSpec(
        "window_activate", ("ctx", "window", "activate"),
        (
            ArgSpec("title_pattern", "", "str", arg="title"),
            ArgSpec("process_pattern", "", "str", arg="process"),
            ArgSpec("timeout_sec", 5, "num", arg="timeout"),
            ArgSpec("maximize", False, "bool"),
        ),
        lambda p: f"切换窗口「{(p['title_pattern'] or p['process_pattern'] or '窗口')[:18]}」",
    ),
    ActionCodecSpec(
        "window_wait", ("ctx", "window", "wait"),
        (
            ArgSpec("title_pattern", "", "str", arg="title"),
            ArgSpec("process_pattern", "", "str", arg="process"),
            ArgSpec("state", "appear", "str"),
            ArgSpec("timeout_sec", 15, "num", arg="timeout"),
        ),
        lambda p: f"等待窗口「{(p['title_pattern'] or p['process_pattern'])[:18]}」",
    ),
    ActionCodecSpec(
        "uia_click", ("ctx", "uia", "click_control"),
        (
            ArgSpec("window_title", "", "str"),
            ArgSpec("control_name", "", "str"),
            ArgSpec("automation_id", "", "str"),
            ArgSpec("control_type", "", "str"),
            ArgSpec("silent", False, "bool", omit_if=False),
            ArgSpec("fallback_foreground", True, "bool", omit_if=True),
            ArgSpec("toggle_state", "click", "str", omit_if="click"),
        ),
        lambda p: f"点击控件「{p['control_name'] or p['automation_id'] or p['control_type']}」",
    ),
    ActionCodecSpec(
        "uia_set_text", ("ctx", "uia", "set_text"),
        (
            ArgSpec("text", "", "str", pos=True),
            ArgSpec("window_title", "", "str"),
            ArgSpec("control_name", "", "str"),
            ArgSpec("automation_id", "", "str"),
            ArgSpec("silent", False, "bool", omit_if=False),
            ArgSpec("fallback_foreground", True, "bool", omit_if=True),
        ),
        lambda p: f"控件写入「{p['text'][:14]}」",
    ),
    ActionCodecSpec(
        "uia_get_text", ("ctx", "uia", "get_text"),
        (
            ArgSpec("window_title", "", "str"),
            ArgSpec("control_name", "", "str"),
            ArgSpec("automation_id", "", "str"),
        ),
        lambda p: f"读取控件文本 → {p['save_to']}",
        save_to_default="ctrl_text",
    ),
    ActionCodecSpec(
        "image_click", ("ctx", "vision", "click_image"),
        (
            ArgSpec("template", "", "str", pos=True),
            ArgSpec("timeout_sec", 8, "num"),
            ArgSpec("confidence", 0.82, "num"),
        ),
        lambda p: f"找图点击「{p['template']}」",
    ),
    ActionCodecSpec(
        "image_wait", ("ctx", "vision", "wait_image"),
        (
            ArgSpec("template", "", "str", pos=True),
            ArgSpec("state", "appear", "str"),
            ArgSpec("timeout_sec", 10, "num"),
            ArgSpec("confidence", 0.82, "num"),
        ),
        lambda p: f"等待图像「{p['template']}」",
    ),
    ActionCodecSpec(
        "web_wait", ("ctx", "web", "wait_for"),
        (
            ArgSpec("selector", "", "str", pos=True),
            ArgSpec("state", "visible", "str"),
            ArgSpec("timeout_ms", 15000, "int_or"),
        ),
        lambda p: f"等待网页元素 {p['selector'][:22]}",
    ),
    ActionCodecSpec(
        "web_select", ("ctx", "web", "select_option"),
        (
            ArgSpec("selector", "", "str", pos=True),
            ArgSpec("value", "", "str"),
            ArgSpec("label", "", "str"),
        ),
        lambda p: f"网页下拉选择 {p['selector'][:20]}",
    ),
    ActionCodecSpec(
        "web_eval_js", ("ctx", "web", "eval_js"),
        (ArgSpec("script", "", "str", pos=True),),
        lambda p: f"执行网页 JS → {p['save_to']}",
        save_to_default="js_result",
    ),
    ActionCodecSpec(
        "web_scroll", ("ctx", "web", "scroll"),
        (ArgSpec("delta_y", 600, "int_or"), ArgSpec("selector", "", "str")),
        lambda p: f"网页滚动 ({p['delta_y']}px)",
    ),
    ActionCodecSpec(
        "web_upload_file", ("ctx", "web", "upload_file"),
        (
            ArgSpec("selector", "", "str", pos=True),
            ArgSpec("file_path", "", "str", pos=True),
            ArgSpec("timeout_ms", 10000, "int_or"),
        ),
        lambda p: f"上传文件 {p['selector'][:22]}",
    ),
    ActionCodecSpec(
        "web_download", ("ctx", "web", "download"),
        (
            ArgSpec("selector", "", "str"),
            ArgSpec("url", "", "str"),
            ArgSpec("filename", "", "str"),
            ArgSpec("save_dir", "", "str"),
            ArgSpec("timeout_ms", 30000, "int_or"),
        ),
        lambda p: f"等待网页下载 → {p['save_to']}",
        save_to_default="download_path",
        render_suffix=".get('path', '')",
    ),
    ActionCodecSpec(
        "pool_find", ("ctx", "pool", "find"),
        (
            ArgSpec("pool_name", "", "str", pos=True),
            ArgSpec("field_key", "", "str", pos=True),
            ArgSpec("value", "", "any", pos=True),
            ArgSpec("op", "eq", "str_or"),
        ),
        lambda p: f"查询数据表「{p['pool_name']}」→ {p['save_to']}",
        save_to_default="found_row",
    ),
    ActionCodecSpec(
        "ai_ask", ("ctx", "ai", "ask"),
        (ArgSpec("prompt", "", "str", pos=True), ArgSpec("expect_json", False, "bool")),
        lambda p: f"AI 决策 → {p['save_to']}",
        save_to_default="ai_reply",
    ),
    ActionCodecSpec(
        "ai_vision", ("ctx", "ai", "see"),
        (ArgSpec("prompt", "", "str", pos=True), ArgSpec("window_title", "", "str")),
        lambda p: f"AI 视觉定位 → {p['save_to']}",
        save_to_default="ai_pos",
    ),
)

_CODEC_BY_TYPE: dict[str, ActionCodecSpec] = {c.step_type: c for c in ACTION_CODECS}
_CODEC_BY_CHAIN: dict[tuple[str, ...], ActionCodecSpec] = {c.chain: c for c in ACTION_CODECS}


def render_codec_step(step_type: str, params: dict[str, Any]) -> Optional[list[str]]:
    spec = _CODEC_BY_TYPE.get(step_type)
    if spec is None:
        return None
    rendered_args: list[str] = []
    for a in spec.args:
        val = a.render_value(params)
        if a.omit_if is not _MISSING and val == a.omit_if:
            continue
        rendered_args.append(f"{val!r}" if a.pos else f"{a.call_arg}={val!r}")
    call_expr = f"{'.'.join(spec.chain)}({', '.join(rendered_args)}){spec.render_suffix}"
    if spec.save_to_default is not None:
        var_name = params.get("save_to") or spec.save_to_default
        return [f"ctx.vars[{var_name!r}] = {call_expr}"]
    return [call_expr]


def parse_codec_call(
    chain: list[str],
    pos: list[tuple[bool, Any]],
    kw: dict[str, tuple[bool, Any]],
    save_to: Optional[str],
) -> Optional[tuple[str, str, dict[str, Any]]]:
    spec = _CODEC_BY_CHAIN.get(tuple(chain))
    if spec is None:
        return None
    if spec.require_save_to_on_parse and not save_to:
        return None
    params: dict[str, Any] = {a.param: a.parse_value(pos, kw, idx) for idx, a in enumerate(spec.args)}
    if spec.parse_extra:
        params.update(spec.parse_extra)
    if spec.save_to_default is not None:
        params["save_to"] = save_to or spec.save_to_default
    return spec.step_type, spec.name_fn(params), params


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
