"""Run control signals, template values and the variable scope of nested loops."""
from __future__ import annotations

from datetime import datetime
import json
import os
import re
import time
from typing import Any, Callable, Optional

from app.models import WorkflowStep


class StopRequestedError(Exception):
    """Raised immediately when emergency stop (F12 / API / HUD) is triggered."""


class TakeoverRecordError(Exception):
    """Raised cleanly when user chooses mid-run/mid-debug Takeover & Continue Recording."""


class AgentStepError(RuntimeError):
    """Keep the measured outcome available to the runner, including uncertain writes."""

    def __init__(self, result: dict[str, Any]) -> None:
        self.result = result
        super().__init__(f"AI 自主代理未达成目标：{result.get('summary') or '超出尝试限制'}")


class SkipRemainingError(Exception):
    """Raised cleanly when a step chooses skip_remaining (e.g., empty data pool or rejected approval)."""


class _LoopContinueSignal(Exception):
    """Internal control-flow signal: skip rest of current iteration in the innermost enclosing loop."""


class _LoopBreakSignal(Exception):
    """Internal control-flow signal: exit the innermost enclosing loop cleanly."""


# Matches {{var}}, {{pool_item.连接地址}}, {{secret.密码}}, {{items.0.name}} — full Unicode/Chinese key support!
_TEMPLATE_RE = re.compile(r"\{\{\s*([^\{\}]+?)\s*\}\}")


def render_template(value: Any, variables: dict[str, Any], secrets_map: dict[str, str]) -> Any:
    if isinstance(value, str):
        if "{{" not in value:
            return value
        m_full = _TEMPLATE_RE.fullmatch(value.strip())
        if m_full:
            resolved = _eval_template_expr(m_full.group(1), variables, secrets_map)
            if resolved is not None:
                return resolved

        def _repl(m: re.Match) -> str:
            res = _eval_template_expr(m.group(1), variables, secrets_map)
            return "" if res is None else str(res)

        return _TEMPLATE_RE.sub(_repl, value)
    if isinstance(value, dict):
        return {k: render_template(v, variables, secrets_map) for k, v in value.items()}
    if isinstance(value, list):
        return [render_template(v, variables, secrets_map) for v in value]
    return value


_MISSING = object()

# 一层循环会写入 ctx.vars 的"循环作用域"变量（嵌套时必须逐层隔离，否则内层会污染外层）
_LOOP_PUBLISHED_FIXED_KEYS = (
    "loop_index",
    "card_index",
    "item_index",
    "item_href",
    "item_id",
    "item_attrs",
    "item_name",
    "item_automation_id",
    "item_control_type",
    "item_class_name",
    "item_text",
    "card_x",
    "card_y",
    "card_left",
    "card_top",
    "card_width",
    "card_height",
)


class _LoopFrame:
    """一层循环的变量作用域。

    - 进入时快照本层会发布的变量，退出（含异常）时原样还原 → 任意层嵌套互不污染
    - 每一层把自己的当前项同步到帧，发布 `{{loops.N.变量}}`（0=最外层）与 `{{outer.变量}}`（上一层），
      内层循环因此可以安全读取外层当前项
    """

    def __init__(self, ctx: Any, item_var: str) -> None:
        self.ctx = ctx
        self.keys = tuple(_LOOP_PUBLISHED_FIXED_KEYS) + (item_var, f"{item_var}_id", f"{item_var}_remaining")
        self.values: dict[str, Any] = {}
        self.snapshot = {k: ctx.vars.get(k, _MISSING) for k in self.keys}
        self.prev_loops = ctx.vars.get("loops", _MISSING)
        self.prev_outer = ctx.vars.get("outer", _MISSING)
        frames = getattr(ctx, "_loop_frames", None)
        if frames is None:
            frames = []
            ctx._loop_frames = frames
        self.frames = frames
        frames.append(self)
        self._publish_stack()

    def _publish_stack(self) -> None:
        self.ctx.vars["loops"] = [f.values for f in self.frames]
        self.ctx.vars["outer"] = self.frames[-2].values if len(self.frames) >= 2 else {}

    def sync(self) -> None:
        """把本层当前已发布的变量同步进帧（供 {{loops.N.x}} / {{outer.x}} 读取）。"""
        for k in self.keys:
            if k in self.ctx.vars:
                self.values[k] = self.ctx.vars[k]
            else:
                self.values.pop(k, None)

    def close(self) -> None:
        for k, v in self.snapshot.items():
            if v is _MISSING:
                self.ctx.vars.pop(k, None)
            else:
                self.ctx.vars[k] = v
        try:
            self.frames.remove(self)
        except ValueError:
            pass
        if self.prev_loops is _MISSING:
            self.ctx.vars.pop("loops", None)
        else:
            self.ctx.vars["loops"] = self.prev_loops
        if self.prev_outer is _MISSING:
            self.ctx.vars.pop("outer", None)
        else:
            self.ctx.vars["outer"] = self.prev_outer


def _sync_loop_frame(ctx: Any) -> None:
    frames = getattr(ctx, "_loop_frames", None)
    if frames:
        frames[-1].sync()


def _restore_loop_scope_after_children(ctx: Any, pre_page: Any, pre_win: str) -> None:
    """子步骤（尤其内层循环）可能切走浏览器标签页或目标窗口，跑完后把作用域交还给本层循环。"""
    try:
        if pre_page is not None and not pre_page.is_closed():
            ctx.web._page = pre_page
    except Exception:
        pass
    ctx._last_window_title = pre_win


def _maybe_parse_json_container(obj: Any) -> Any:
    if isinstance(obj, str):
        s = obj.strip()
        if (s.startswith("{") and s.endswith("}")) or (s.startswith("[") and s.endswith("]")):
            try:
                return json.loads(s)
            except Exception:
                pass
    return obj


def _split_top_level(text: str, sep: str) -> list[str]:
    """Split `text` by `sep` outside single/double quotes and parentheses."""
    parts: list[str] = []
    buf: list[str] = []
    quote = ""
    escaped = False
    depth = 0
    for ch in text:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if quote:
            buf.append(ch)
            if ch == "\\":
                escaped = True
            elif ch == quote:
                quote = ""
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
        elif ch == "(":
            depth += 1
            buf.append(ch)
        elif ch == ")":
            depth = max(0, depth - 1)
            buf.append(ch)
        elif ch == sep and depth == 0:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    return parts


def _parse_filter_arg(raw: str) -> Any:
    s = raw.strip()
    if not s:
        return ""
    if (len(s) >= 2) and s[0] == s[-1] and s[0] in ("'", '"'):
        return s[1:-1].replace("\\'", "'").replace('\\"', '"').replace("\\\\", "\\")
    if s.lower() == "none":
        return None
    if s.lower() == "true":
        return True
    if s.lower() == "false":
        return False
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        return s


def _apply_template_filter(val: Any, raw_filter: str) -> Any:
    spec = raw_filter.strip()
    if not spec:
        return val
    args: list[Any] = []
    if "(" in spec and spec.endswith(")"):
        name, arg_str = spec.split("(", 1)
        fname = name.strip().lower()
        inner = arg_str[:-1].strip()
        if inner:
            args = [_parse_filter_arg(a) for a in _split_top_level(inner, ",")]
    else:
        fname = spec.lower()

    if fname == "trim":
        return "" if val is None else str(val).strip()
    if fname == "lower":
        return "" if val is None else str(val).lower()
    if fname == "upper":
        return "" if val is None else str(val).upper()
    if fname == "single_line":
        return "" if val is None else re.sub(r"\s+", " ", str(val)).strip()
    if fname == "default":
        fallback = args[0] if args else ""
        if val is None or (isinstance(val, str) and val == "") or val == []:
            return fallback
        return val
    if fname in ("number", "float", "int"):
        default_num: Any = 0 if fname != "float" else 0.0
        if isinstance(val, bool):
            return int(val) if fname != "float" else float(val)
        if isinstance(val, (int, float)):
            num = float(val)
        else:
            m = re.search(r"[-+]?\d+(?:\.\d+)?", str(val or "").replace(",", ""))
            if not m:
                return default_num
            num = float(m.group(0))
        if fname == "int":
            return int(round(num))
        if fname == "float":
            return float(num)
        return int(num) if num.is_integer() else float(num)
    if fname == "len":
        if val is None:
            return 0
        try:
            return len(val)
        except TypeError:
            return 0
    if fname == "json":
        if isinstance(val, str):
            try:
                return json.loads(val)
            except Exception:
                return val
        if isinstance(val, (dict, list)):
            return json.dumps(val, ensure_ascii=False)
        return val
    if fname == "replace":
        if len(args) >= 1:
            old = str(args[0])
            new = str(args[1]) if len(args) >= 2 else ""
            return "" if val is None else str(val).replace(old, new)
        return val
    if fname == "slice":
        start = int(args[0]) if len(args) >= 1 and args[0] is not None else 0
        end = int(args[1]) if len(args) >= 2 and args[1] is not None else None
        if isinstance(val, (list, tuple, str)):
            return val[start:end]
        return "" if val is None else str(val)[start:end]
    if fname == "regex":
        if not args:
            return ""
        pattern = str(args[0])
        group_idx: Optional[int] = None
        if len(args) >= 2 and args[1] is not None:
            try:
                group_idx = int(args[1])
            except (TypeError, ValueError):
                group_idx = None
        try:
            m = re.search(pattern, "" if val is None else str(val))
        except re.error:
            return ""
        if not m:
            return ""
        if group_idx is not None:
            try:
                return m.group(group_idx)
            except IndexError:
                return ""
        return m.group(1) if m.lastindex else m.group(0)
    return val


def _eval_template_expr(expr: str, variables: dict[str, Any], secrets_map: dict[str, str]) -> Any:
    if "|" not in expr:
        return _lookup_path(expr, variables, secrets_map)
    segments = _split_top_level(expr, "|")
    head = segments[0].strip()
    if len(head) >= 2 and head[0] == head[-1] and head[0] in ("'", '"'):
        val: Any = _parse_filter_arg(head)
    else:
        val = _lookup_path(head, variables, secrets_map)
    for seg in segments[1:]:
        val = _apply_template_filter(val, seg)
    return val


def _lookup_path(path: str, variables: dict[str, Any], secrets_map: dict[str, str]) -> Any:
    clean = path.strip()
    if clean.startswith("secret."):
        return secrets_map.get(clean[7:].strip(), "")
    if clean.startswith("env."):
        return os.environ.get(clean[4:].strip(), "")
    if clean not in variables:
        if clean == "$today":
            return datetime.now().strftime("%Y-%m-%d")
        if clean == "$now":
            return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if clean == "$timestamp":
            return int(time.time())
    parts = [pt.strip() for pt in clean.split(".") if pt.strip()]
    cur: Any = variables
    visited: set[tuple[str, str]] = set()
    for part in parts:
        cur = _maybe_parse_json_container(cur)
        resolver = getattr(cur, "_resolver", None)
        pool_id = getattr(cur, "_pool_id", "")
        row_id = getattr(cur, "_row_id", "")
        if resolver and pool_id and row_id:
            found, resolved_val = resolver(pool_id, row_id, part, secrets_map, visited)
            if found:
                if getattr(resolved_val, "_row_id", ""):
                    visited = visited | {(row_id, part)}
                cur = resolved_val
                continue
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return None
    return cur


def _safe_int(val: Any, default: int) -> int:
    """步骤参数可能被清空或写成字符串，安全转 int，非法值回退默认值。"""
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _coerce_input_text(raw_template: Any, rendered_val: Any, log_fn: Callable[..., None], step_id: str, step_name: str) -> str:
    """
    Safely convert rendered template value to plain text for input boxes:
    - Rejects accidental raw dict/JSON dumps (if 1-key dict, unwraps cleanly; if multi-key dict, raises actionable error!)
    - Rejects unresolved {{...}} placeholders so garbage templates never get typed into target apps!
    """
    if isinstance(rendered_val, dict):
        if len(rendered_val) == 1:
            only_k, only_v = next(iter(rendered_val.items()))
            log_fn(f"提示：变量为单字段对象，已自动提取字段「{only_k}」的值", "info", step_id, step_name)
            return "" if only_v is None else str(only_v)
        keys_preview = ", ".join(list(rendered_val.keys())[:5])
        raise ValueError(
            f"输入内容解析结果是 JSON 对象而非单值（包含字段：{keys_preview}），请指定具体字段如 {{{{pool_item.{next(iter(rendered_val.keys()))}}}}}"
        )
    if isinstance(rendered_val, list):
        return ", ".join(str(x) for x in rendered_val)
    text = "" if rendered_val is None else str(rendered_val)
    if isinstance(raw_template, str) and _TEMPLATE_RE.search(raw_template):
        if not text.strip():
            log_fn(
                f"⚠ 输入模板「{raw_template.strip()[:40]}」未解析出任何内容（变量未定义或变量名不匹配），本次将输入空文本",
                "warn",
                step_id,
                step_name,
            )
        elif _TEMPLATE_RE.search(text):
            raise ValueError(f"模板变量未解析成功：{text}（请检查前置数据池取值 pool_pop 或变量名拼写）")
    return text


def _wait_hint(step: WorkflowStep) -> str:
    # Never echo the OCR target on the screen being scanned.
    p = step.params
    if step.type == "loop_list" or (step.type == "wait" and p.get("smart_wait")):
        kind = "窗口内的就绪文字" if p.get("ready_window_title") else "就绪文字"
        if not p.get("ready_text"):
            kind = "界面就绪"
        return f"等待{kind} · 最长 {_safe_int(p.get('max_wait_ms'), 10000) / 1000:g} 秒"
    return {"window_wait": "等待窗口状态变化", "image_wait": "等待目标图像",
            "web_wait": "等待网页元素"}.get(step.type, "")
