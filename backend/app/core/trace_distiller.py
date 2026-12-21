"""Recent execution trace memory, SQLite persistence, deterministic full-stack trace compiler, live CDP inspection, and empty-query cooldown cache."""
from __future__ import annotations

import re
import threading
import time
import uuid
from collections import deque
from typing import Any, Optional
from urllib.parse import urlsplit

_TRACE_LOCK = threading.Lock()
_RECENT_TRACES: deque[dict[str, Any]] = deque(maxlen=20)

_EMPTY_LOCK = threading.Lock()
# Keyed by (scope_id, normalized_query) -> monotonic/epoch timestamp of last empty search result
_EMPTY_QUERY_CACHE: dict[tuple[str, str], float] = {}

_SENSITIVE_HINT_RE = re.compile(
    r"密码|口令|验证码|动态码|密钥|私钥|支付|银行卡|"
    r"\b(?:password|passwd|passcode|secret|token|api[_\-]?key|otp|pin|cvv|cvc)\b",
    re.IGNORECASE,
)
_SECRET_VALUE_RE = re.compile(r"^(?:sk-[A-Za-z0-9_\-]{12,}|ghp_[A-Za-z0-9]{16,}|Bearer\s+\S+)$")
_TEMPLATE_MARKER_RE = re.compile(r"\{\{[^}]+\}\}")

_PARAM_RULES: list[tuple[re.Pattern[str], str, str]] = [
    (re.compile(r"订单|单号|运单|快递|物流|order|tracking|invoice", re.I), "order_no", "订单号"),
    (re.compile(r"邮箱|邮件|email|mail", re.I), "email", "邮箱"),
    (re.compile(r"手机|电话|phone|mobile", re.I), "phone", "手机号"),
    (re.compile(r"私信|消息|回复|评论|正文|话术|内容|message|reply|comment|body", re.I), "message", "发送内容"),
    (re.compile(r"标题|主题|title|subject", re.I), "title", "标题"),
    (re.compile(r"客户|姓名|昵称|联系人|customer|contact", re.I), "target_name", "目标名称"),
    (re.compile(r"搜索|查找|检索|查询|关键词|search|query|find|keyword", re.I), "keyword", "搜索关键词"),
]


def _short_host(url: str) -> str:
    try:
        parsed = urlsplit(url)
        return parsed.hostname or url[:36]
    except Exception:
        return url[:36]


def _pick_resolved(raw: dict[str, Any], args: dict[str, Any], key: str, default: Any = "") -> Any:
    resolved = raw.get("resolved") if isinstance(raw.get("resolved"), dict) else {}
    result = raw.get("result") if isinstance(raw.get("result"), dict) else {}
    for src in (args, resolved, result, raw):
        val = src.get(key)
        if val is not None and val != "" and val != []:
            return val
    return default


def _looks_sensitive(hint: str, value: str) -> bool:
    if _SENSITIVE_HINT_RE.search(hint or ""):
        return True
    if _SECRET_VALUE_RE.match((value or "").strip()):
        return True
    return False


def _allocate_input_param(
    text: str,
    hint: str,
    *,
    inputs: list[dict[str, Any]],
    variables: dict[str, Any],
    by_value: dict[str, str],
) -> tuple[str, str]:
    """Parameterize a concrete text input into {{var}} unless empty, sensitive, or already templated."""
    clean = str(text or "")
    stripped = clean.strip()
    if not stripped or len(stripped) > 120 or _TEMPLATE_MARKER_RE.search(clean) or _looks_sensitive(hint, stripped):
        return clean, ""
    if clean in by_value:
        key = by_value[clean]
        lbl = next((i["label"] for i in inputs if i["name"] == key), key)
        return f"{{{{{key}}}}}", lbl

    base_key, label = "input_text", "输入内容"
    for pat, k, lbl in _PARAM_RULES:
        if pat.search(hint or ""):
            base_key, label = k, lbl
            break
    used = {i["name"] for i in inputs}
    key = base_key
    idx = 2
    while key in used:
        key = f"{base_key}_{idx}"
        idx += 1
    if key != base_key and label != "输入内容":
        label = f"{label} {idx - 1}"
    elif key != base_key:
        label = f"输入内容 {idx - 1}"

    inputs.append({
        "name": key,
        "label": label,
        "type": "string",
        "required": False,
        "default": clean,
        "description": hint[:60] if hint else "",
    })
    variables[key] = clean
    by_value[clean] = key
    return f"{{{{{key}}}}}", label


def record_empty_query(scope_id: str, query: str, *, now: Optional[float] = None) -> None:
    """Remember that `query` returned empty results under `scope_id` to avoid redundant re-queries."""
    norm = " ".join(str(query or "").strip().lower().split())
    if not norm:
        return
    ts = time.time() if now is None else float(now)
    with _EMPTY_LOCK:
        if len(_EMPTY_QUERY_CACHE) >= 512:
            # Evict oldest quarter
            oldest = sorted(_EMPTY_QUERY_CACHE.items(), key=lambda kv: kv[1])[:128]
            for k, _ in oldest:
                _EMPTY_QUERY_CACHE.pop(k, None)
        _EMPTY_QUERY_CACHE[(str(scope_id or "default"), norm)] = ts


def is_empty_query_cached(
    scope_id: str,
    query: str,
    *,
    cooldown_sec: float = 0.0,
    now: Optional[float] = None,
) -> bool:
    """Return True if `query` was recently recorded as empty within `cooldown_sec`."""
    if cooldown_sec <= 0:
        return False
    norm = " ".join(str(query or "").strip().lower().split())
    if not norm:
        return False
    ts = time.time() if now is None else float(now)
    with _EMPTY_LOCK:
        hit = _EMPTY_QUERY_CACHE.get((str(scope_id or "default"), norm))
        if hit is None:
            return False
        if (ts - hit) <= cooldown_sec:
            return True
        _EMPTY_QUERY_CACHE.pop((str(scope_id or "default"), norm), None)
        return False


def clear_empty_query_cache(scope_id: Optional[str] = None) -> None:
    with _EMPTY_LOCK:
        if scope_id is None:
            _EMPTY_QUERY_CACHE.clear()
        else:
            for k in [k for k in _EMPTY_QUERY_CACHE if k[0] == scope_id]:
                _EMPTY_QUERY_CACHE.pop(k, None)


def distill_execution_trace(
    action_trace: list[dict[str, Any]],
    *,
    url: str = "",
    scope: str = "auto",
    window_title: str = "",
    parameterize: bool = True,
) -> dict[str, Any]:
    """
    Compile a live `execute_now` / `ai_agent` action trace into clean, zero-AI deterministic
    Runfold Python SDK code (`ctx.web.*` / `ctx.window.*` / `ctx.uia.*` / `ctx.keyboard.*` / `ctx.pool.*`),
    with noise pruning, multi-candidate selectors, smart input parameterization, and plain-language summaries.
    """
    lines: list[str] = []
    summary_steps: list[str] = []
    inputs: list[dict[str, Any]] = []
    variables: dict[str, Any] = {}
    by_value: dict[str, str] = {}
    det_count = 0
    dropped = 0

    clean_trace = [a for a in (action_trace or []) if isinstance(a, dict)]
    has_web = bool(url) or scope == "web" or any(
        str(a.get("tool") or a.get("action") or "").strip().lower().startswith("web_")
        or bool(_pick_resolved(a, a.get("args") if isinstance(a.get("args"), dict) else a, "selector", ""))
        for a in clean_trace
    )
    if has_web:
        lines.append("ctx.web.connect(mode='cdp', cdp_url='http://127.0.0.1:9222', channel='chrome', headless=False)")
    if url:
        lines.append(f"ctx.web.goto({url!r}, wait_until='domcontentloaded')")
        summary_steps.append(f"打开网页 {_short_host(url)}")
        det_count += 1

    last_url = url
    active_window = ""
    pending_sleep_sec: Optional[float] = None

    def _flush_sleep() -> None:
        nonlocal pending_sleep_sec, det_count
        if pending_sleep_sec is not None and pending_sleep_sec >= 0.3:
            sec = round(min(10.0, pending_sleep_sec), 2)
            lines.append(f"ctx.sleep({sec})")
            summary_steps.append(f"等待 {sec:g} 秒")
            det_count += 1
        pending_sleep_sec = None

    def _ensure_window(w_title: str, w_proc: str = "") -> None:
        nonlocal active_window, det_count
        wt = str(w_title or window_title or "").strip()
        wp = str(w_proc or "").strip()
        key = f"{wt}|{wp}"
        if wt and key != active_window:
            lines.append(f"ctx.window.activate(title={wt!r}, process={wp!r}, timeout=5, maximize=False)")
            summary_steps.append(f"切换到窗口「{wt[:20]}」")
            active_window = key
            det_count += 1

    for raw in clean_trace:
        if raw.get("ok") is False or raw.get("error"):
            dropped += 1
            continue
        tool = str(raw.get("tool") or raw.get("action") or "").strip().lower()
        args = raw.get("args") if isinstance(raw.get("args"), dict) else raw

        if tool in ("request_screenshot", "web_list_tabs", "finish", "observe_web", "observe_desktop"):
            dropped += 1
            continue

        if tool in ("wait_ms", "wait", "sleep"):
            ms = int(_pick_resolved(raw, args, "waited_ms", 0) or args.get("ms") or 0)
            if ms >= 300:
                pending_sleep_sec = (pending_sleep_sec or 0.0) + (ms / 1000.0)
            else:
                dropped += 1
            continue

        if tool in ("web_goto", "goto", "open_url"):
            u = str(_pick_resolved(raw, args, "url", "")).strip()
            if u and u != last_url:
                _flush_sleep()
                lines.append(f"ctx.web.goto({u!r}, wait_until='domcontentloaded')")
                summary_steps.append(f"打开网页 {_short_host(u)}")
                last_url = u
                det_count += 1
            else:
                dropped += 1
            continue

        if tool in ("web_click", "web_click_selector", "click", "click_element"):
            sel = str(_pick_resolved(raw, args, "selector", "")).strip()
            if not sel:
                dropped += 1
                continue
            _flush_sleep()
            action = "hover" if str(args.get("action") or "").strip().lower() == "hover" else "click"
            extras: list[str] = []
            if action == "hover":
                extras.append("action='hover'")
            cands = _pick_resolved(raw, args, "selector_candidates", [])
            if isinstance(cands, list) and cands:
                deduped = [str(c) for c in cands if c and str(c) != sel][:4]
                if deduped:
                    extras.append(f"selector_candidates={deduped!r}")
            until_sel = str(args.get("until_selector") or "").strip()
            if until_sel:
                extras.append(f"until_selector={until_sel!r}")
            extra_str = (", " + ", ".join(extras)) if extras else ""
            lines.append(f"ctx.web.click({sel!r}, button='left', clicks=1{extra_str})")
            el_label = str(_pick_resolved(raw, args, "element_text", "") or args.get("reason") or sel)[:24]
            summary_steps.append(f"{'悬停' if action == 'hover' else '点击'}「{el_label}」")
            det_count += 1
            continue

        if tool in ("web_input", "web_type", "input_text", "type_text"):
            sel = str(_pick_resolved(raw, args, "selector", "")).strip()
            raw_text = str(args.get("text") if args.get("text") is not None else args.get("value", ""))
            if not sel:
                dropped += 1
                continue
            hint = " ".join(filter(None, [
                str(_pick_resolved(raw, args, "element_placeholder", "")),
                str(_pick_resolved(raw, args, "element_text", "")),
                sel,
            ]))
            if _looks_sensitive(hint, raw_text):
                dropped += 1
                continue
            _flush_sleep()
            if parameterize:
                emit_text, param_lbl = _allocate_input_param(
                    raw_text, hint, inputs=inputs, variables=variables, by_value=by_value,
                )
            else:
                emit_text, param_lbl = raw_text, ""
            press_enter = bool(args.get("press_enter", False))
            clear_before = bool(args.get("clear_before", True))
            imode = str(args.get("input_mode") or "type")
            cands = _pick_resolved(raw, args, "selector_candidates", [])
            extra_str = ""
            if isinstance(cands, list) and cands:
                deduped = [str(c) for c in cands if c and str(c) != sel][:4]
                if deduped:
                    extra_str = f", selector_candidates={deduped!r}"
            lines.append(
                f"ctx.web.input_text({sel!r}, {emit_text!r}, input_mode={imode!r}, "
                f"clear_before={clear_before}, press_enter={press_enter}{extra_str})"
            )
            field_desc = param_lbl or str(_pick_resolved(raw, args, "element_placeholder", "") or "输入框")[:18]
            summary_steps.append(f"填写「{field_desc}」" + ("并回车" if press_enter else ""))
            det_count += 1
            continue

        if tool in ("web_press_key", "press_key"):
            key = str(_pick_resolved(raw, args, "pressed", "") or args.get("key") or "").strip()
            if not key:
                dropped += 1
                continue
            _flush_sleep()
            lines.append(f"ctx.keyboard.press({key!r}, count=1)")
            summary_steps.append(f"按键 {key}")
            det_count += 1
            continue

        if tool in ("web_scroll", "scroll"):
            direction = str(args.get("direction") or "down").lower()
            amt = args.get("delta_y")
            if amt is None:
                raw_amt = int(_pick_resolved(raw, args, "scrolled", 0) or args.get("amount") or 550)
                dy = -abs(raw_amt) if direction == "up" and raw_amt > 0 else raw_amt
            else:
                dy = int(amt)
            sel = str(args.get("selector") or "")
            _flush_sleep()
            lines.append(f"ctx.web.scroll(delta_y={dy}, selector={sel!r})")
            summary_steps.append("向上滚动页面" if dy < 0 else "向下滚动页面")
            det_count += 1
            continue

        if tool in ("web_wait", "wait_for"):
            sel = str(_pick_resolved(raw, args, "selector", "")).strip()
            if sel:
                _flush_sleep()
                lines.append(f"ctx.web.wait_for({sel!r}, state='visible', timeout_ms=12000)")
                summary_steps.append(f"等待元素出现 {sel[:20]}")
                det_count += 1
            else:
                dropped += 1
            continue

        if tool in ("web_switch_tab", "switch_tab", "close_tab"):
            _flush_sleep()
            if tool == "close_tab" or args.get("close_current"):
                lines.append("ctx.web.switch_tab(match='', new_url='', close_current=True)")
                summary_steps.append("关闭当前标签页")
                det_count += 1
            else:
                m = str(args.get("match") or "")
                nu = str(args.get("new_url") or "")
                lines.append(f"ctx.web.switch_tab(match={m!r}, new_url={nu!r})")
                summary_steps.append(f"切换标签页「{m or nu or '目标页'}」")
                det_count += 1
            continue

        if tool in ("web_extract", "extract"):
            sel = str(_pick_resolved(raw, args, "selector", "")).strip()
            if sel:
                _flush_sleep()
                var = str(args.get("save_to") or "extracted_data")
                lines.append(f"ctx.vars[{var!r}] = ctx.web.extract({sel!r}, extract_type='inner_text')")
                summary_steps.append(f"提取页面信息 → {var}")
                det_count += 1
            else:
                dropped += 1
            continue

        if tool in ("desktop_uia_click", "uia_click"):
            wt = str(_pick_resolved(raw, args, "window_title", "") or window_title).strip()
            wp = str(_pick_resolved(raw, args, "window_process", "")).strip()
            cname = str(_pick_resolved(raw, args, "control_name", "") or _pick_resolved(raw, args, "name", "")).strip()
            aid = str(_pick_resolved(raw, args, "automation_id", "")).strip()
            ctype = str(_pick_resolved(raw, args, "control_type", "")).strip()
            if not (cname or aid):
                dropped += 1
                continue
            _flush_sleep()
            _ensure_window(wt, wp)
            lines.append(
                f"ctx.uia.click_control(window_title={wt!r}, control_name={cname!r}, "
                f"automation_id={aid!r}, control_type={ctype!r})"
            )
            summary_steps.append(f"点击控件「{(cname or aid)[:20]}」")
            det_count += 1
            continue

        if tool in ("desktop_uia_type", "uia_set_text"):
            wt = str(_pick_resolved(raw, args, "window_title", "") or window_title).strip()
            wp = str(_pick_resolved(raw, args, "window_process", "")).strip()
            cname = str(_pick_resolved(raw, args, "control_name", "") or _pick_resolved(raw, args, "name", "")).strip()
            aid = str(_pick_resolved(raw, args, "automation_id", "")).strip()
            raw_text = str(args.get("text") or "")
            if not (cname or aid):
                dropped += 1
                continue
            hint = f"{cname} {aid}".strip()
            if _looks_sensitive(hint, raw_text):
                dropped += 1
                continue
            _flush_sleep()
            _ensure_window(wt, wp)
            if parameterize:
                emit_text, param_lbl = _allocate_input_param(
                    raw_text, hint, inputs=inputs, variables=variables, by_value=by_value,
                )
            else:
                emit_text, param_lbl = raw_text, ""
            lines.append(
                f"ctx.uia.set_text({emit_text!r}, window_title={wt!r}, "
                f"control_name={cname!r}, automation_id={aid!r})"
            )
            summary_steps.append(f"向「{(param_lbl or cname or aid)[:18]}」写入内容")
            det_count += 1
            if bool(args.get("press_enter", False)):
                lines.append("ctx.keyboard.press('enter', count=1)")
                det_count += 1
            continue

        if tool == "desktop_type":
            raw_text = str(args.get("text") or "")
            wt = str(_pick_resolved(raw, args, "window_title", "") or window_title).strip()
            wp = str(_pick_resolved(raw, args, "window_process", "")).strip()
            if not raw_text or _looks_sensitive(wt, raw_text):
                dropped += 1
                continue
            _flush_sleep()
            _ensure_window(wt, wp)
            if parameterize:
                emit_text, param_lbl = _allocate_input_param(
                    raw_text, wt, inputs=inputs, variables=variables, by_value=by_value,
                )
            else:
                emit_text, param_lbl = raw_text, ""
            pe = bool(args.get("press_enter", False))
            lines.append(f"ctx.input.type({emit_text!r}, press_enter={pe})")
            summary_steps.append(f"输入「{(param_lbl or raw_text)[:18]}」" + ("并回车" if pe else ""))
            det_count += 1
            continue

        if tool == "desktop_hotkey":
            keys = str(_pick_resolved(raw, args, "keys", "")).strip()
            wt = str(_pick_resolved(raw, args, "window_title", "") or window_title).strip()
            wp = str(_pick_resolved(raw, args, "window_process", "")).strip()
            if not keys:
                dropped += 1
                continue
            _flush_sleep()
            _ensure_window(wt, wp)
            lines.append(f"ctx.keyboard.hotkey({keys!r})")
            summary_steps.append(f"按下快捷键 {keys}")
            det_count += 1
            continue

        if tool == "desktop_scroll":
            clicks = int(_pick_resolved(raw, args, "scrolled_clicks", 0) or 0)
            if clicks == 0:
                direction = str(args.get("direction") or "down").lower()
                c = max(1, min(12, int(args.get("clicks") or 4)))
                clicks = -c if direction == "down" else c
            wt = str(_pick_resolved(raw, args, "window_title", "") or window_title).strip()
            wp = str(_pick_resolved(raw, args, "window_process", "")).strip()
            _flush_sleep()
            _ensure_window(wt, wp)
            lines.append(f"ctx.mouse.scroll({clicks}, x=None, y=None, horizontal=False)")
            summary_steps.append("向上滚动窗口" if clicks > 0 else "向下滚动窗口")
            det_count += 1
            continue

        if tool == "desktop_click":
            x = _pick_resolved(raw, args, "x", None)
            y = _pick_resolved(raw, args, "y", None)
            if x is None or y is None:
                dropped += 1
                continue
            wt = str(_pick_resolved(raw, args, "window_title", "") or window_title).strip()
            wp = str(_pick_resolved(raw, args, "window_process", "")).strip()
            btn = str(args.get("button") or "left")
            clicks = int(args.get("clicks") or 1)
            _flush_sleep()
            _ensure_window(wt, wp)
            lines.append(f"ctx.mouse.click({int(x)}, {int(y)}, button={btn!r}, clicks={clicks})")
            summary_steps.append(f"点击桌面坐标 ({int(x)}, {int(y)})")
            det_count += 1
            continue

        if tool == "pool_find":
            tname = str(args.get("table_name") or "").strip()
            fkey = str(args.get("field_key") or "").strip()
            val = args.get("value", "")
            if tname and fkey:
                _flush_sleep()
                lines.append(f"ctx.vars['found_row'] = ctx.pool.find({tname!r}, {fkey!r}, {val!r}, op='eq')")
                summary_steps.append(f"查询数据表「{tname}」")
                det_count += 1
            else:
                dropped += 1
            continue

        if tool == "pool_push":
            tname = str(args.get("table_name") or _pick_resolved(raw, args, "table", "")).strip()
            row = args.get("row")
            if tname and isinstance(row, dict):
                _flush_sleep()
                lines.append(f"ctx.pool.push({tname!r}, {row!r})")
                summary_steps.append(f"写入数据表「{tname}」")
                det_count += 1
            else:
                dropped += 1
            continue

        if tool == "set_var":
            k = str(args.get("key") or "").strip()
            v = args.get("value", "")
            if k and not _looks_sensitive(k, str(v)):
                _flush_sleep()
                lines.append(f"ctx.vars[{k!r}] = {v!r}")
                summary_steps.append(f"记录结果 → {k}")
                det_count += 1
            else:
                dropped += 1
            continue

        dropped += 1

    # Deliberately discard trailing wait_ms at the end of a trace.
    if pending_sleep_sec is not None:
        dropped += 1

    code = "\n".join(lines) if det_count > 0 else ""
    return {
        "script_code": code,
        "deterministic_steps": det_count,
        "total_actions": len(clean_trace),
        "dropped_actions": dropped,
        "inputs": inputs,
        "variables": variables,
        "summary_steps": summary_steps,
        "zero_ai": bool(code and det_count > 0),
    }


def distill_action_trace_to_python(
    action_trace: list[dict[str, Any]],
    *,
    url: str = "",
    scope: str = "web",
    window_title: str = "",
    parameterize: bool = False,
) -> tuple[str, int]:
    """
    Backwards-compatible wrapper returning `(python_code, deterministic_step_count)`.
    Set `parameterize=True` or use `distill_execution_trace` to extract workflow input parameters.
    """
    res = distill_execution_trace(
        action_trace,
        url=url,
        scope=scope,
        window_title=window_title,
        parameterize=parameterize,
    )
    return str(res["script_code"]), int(res["deterministic_steps"])


def record_execution_trace(
    *,
    goal: str,
    scope: str,
    url: str,
    window_title: str,
    res: dict[str, Any],
) -> dict[str, Any]:
    """Record a recent direct-control execution (memory + SQLite) so the user can distill it into a workflow."""
    raw_trace = [a for a in (res.get("action_trace") or []) if isinstance(a, dict)]
    compiled = distill_execution_trace(
        raw_trace,
        url=url,
        scope=scope,
        window_title=window_title,
        parameterize=True,
    )
    entry = {
        "id": f"exec_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}",
        "timestamp": time.time(),
        "goal": str(goal or "")[:300],
        "scope": scope,
        "url": url,
        "window_title": window_title,
        "success": bool(res.get("success")),
        "summary": str(res.get("summary") or "")[:300],
        "steps_used": int(res.get("steps_used") or 0),
        "action_trace": raw_trace[:40],
        "distilled_python": compiled["script_code"],
        "deterministic_steps": compiled["deterministic_steps"],
        "inputs": compiled["inputs"],
        "variables": compiled["variables"],
        "summary_steps": compiled["summary_steps"],
        "zero_ai": compiled["zero_ai"],
        "dropped_actions": compiled["dropped_actions"],
    }
    with _TRACE_LOCK:
        _RECENT_TRACES.append(entry)
    try:
        from app.database import db
        db.save_execution_trace(entry)
    except Exception:
        pass
    return entry


def get_execution_trace_by_id(trace_id: str) -> Optional[dict[str, Any]]:
    tid = str(trace_id or "").strip()
    if not tid:
        return None
    with _TRACE_LOCK:
        for item in reversed(_RECENT_TRACES):
            if item.get("id") == tid:
                return dict(item)
    try:
        from app.database import db
        return db.get_execution_trace(tid)
    except Exception:
        return None


def get_recent_execution_traces(limit: int = 3) -> list[dict[str, Any]]:
    cap = max(1, min(20, int(limit or 3)))
    try:
        from app.database import db
        rows = db.list_execution_traces(limit=cap)
        if rows:
            return rows
    except Exception:
        pass
    with _TRACE_LOCK:
        return list(_RECENT_TRACES)[-cap:][::-1]


_LIVE_INSPECT_JS = r"""(opts) => {
  const options = opts && typeof opts === 'object' ? opts : {};
  const maxControls = Math.max(20, Math.min(100, Number(options.maxControls || 72)));
  const searchFilter = String(options.searchText || '').trim().toLowerCase();
  const norm = s => String(s == null ? '' : s).replace(/\s+/g, ' ').trim();
  const vw = window.innerWidth || document.documentElement.clientWidth || 0;
  const vh = window.innerHeight || document.documentElement.clientHeight || 0;
  const escAttr = v => String(v).replace(/\\/g, '\\\\').replace(/"/g, '\\"');
  const countCss = sel => {
    try { return document.querySelectorAll(sel).length; } catch (_) { return -1; }
  };
  const isVisibleBox = el => {
    const r = el.getBoundingClientRect();
    if (r.width < 4 || r.height < 4) return false;
    if (r.right < 1 || r.bottom < 1 || r.left > vw - 1 || r.top > vh - 1) return false;
    const s = getComputedStyle(el);
    if (s.display === 'none' || s.visibility === 'hidden' || parseFloat(s.opacity || '1') <= 0.05) return false;
    return true;
  };
  const isTopVisible = el => {
    if (!isVisibleBox(el)) return false;
    const r = el.getBoundingClientRect();
    const cx = Math.min(vw - 2, Math.max(1, r.left + r.width * 0.5));
    const cy = Math.min(vh - 2, Math.max(1, r.top + r.height * 0.5));
    const hit = document.elementFromPoint(cx, cy);
    return !hit || hit === el || el.contains(hit) || hit.contains(el);
  };
  const buildSelectorCandidates = el => {
    const tag = el.tagName.toLowerCase();
    const unique = [];
    const multi = [];
    const addCss = sel => {
      if (!sel || unique.includes(sel) || multi.includes(sel)) return;
      const c = countCss(sel);
      if (c === 1) unique.push(sel);
      else if (c > 1) multi.push(sel);
    };
    const e2e = el.getAttribute('data-e2e');
    if (e2e) addCss(`[data-e2e="${escAttr(e2e)}"]`);
    const tid = el.getAttribute('data-testid');
    if (tid) addCss(`[data-testid="${escAttr(tid)}"]`);
    if (el.id && !/^\d/.test(el.id) && !el.id.includes(':') && el.id.length <= 48) addCss(`#${el.id}`);
    const nameAttr = el.getAttribute('name');
    if (nameAttr) addCss(`${tag}[name="${escAttr(nameAttr)}"]`);
    const ph = el.getAttribute('placeholder');
    if (ph) addCss(`${tag}[placeholder*="${escAttr(ph.slice(0, 24))}"]`);
    const aria = el.getAttribute('aria-label');
    if (aria) addCss(`${tag}[aria-label="${escAttr(aria.slice(0, 32))}"]`);
    if (el.isContentEditable && tag !== 'input' && tag !== 'textarea') addCss(`${tag}[contenteditable="true"]`);
    const href = el.getAttribute('href');
    if (tag === 'a' && href && !href.startsWith('javascript:') && href.length <= 80) {
      addCss(`a[href*="${escAttr(href.slice(0, 40))}"]`);
    }
    const txt = norm(el.innerText || el.textContent).slice(0, 24);
    const pw = [];
    if (txt && !txt.includes('"') && !txt.includes("'")) {
      pw.push(`${tag}:text-is("${txt}")`);
      pw.push(`${tag}:has-text("${txt}")`);
    }
    const all = [...unique, ...pw, ...multi];
    const primary = all[0] || tag;
    const matchCount = unique.includes(primary) ? 1 : (primary.includes(':text-is(') || primary.includes(':has-text(') ? -1 : countCss(primary));
    return { primary, candidates: all.slice(1, 4), matchCount };
  };

  const q = 'input, textarea, select, [contenteditable="true"], button, a[href], [role="button"], [role="textbox"], [role="tab"], [role="menuitem"], [data-e2e], [data-testid], [onclick]';
  const rawEls = [];
  const seenEl = new Set();
  for (const el of Array.from(document.querySelectorAll(q))) {
    if (seenEl.has(el) || !isTopVisible(el)) continue;
    seenEl.add(el);
    rawEls.push(el);
  }
  if (rawEls.length < maxControls * 2) {
    for (const el of Array.from(document.querySelectorAll('div, span, li, label'))) {
      if (rawEls.length >= maxControls * 2) break;
      if (seenEl.has(el) || !isTopVisible(el)) continue;
      if (getComputedStyle(el).cursor !== 'pointer') continue;
      if (el.querySelector('a[href], button, input, textarea, select, [role="button"]')) continue;
      const t = norm(el.innerText);
      if (!t || t.length > 40) continue;
      seenEl.add(el);
      rawEls.push(el);
    }
  }

  const scored = rawEls.map((el, idx) => {
    const tag = el.tagName.toLowerCase();
    const inDialog = !!el.closest('dialog,[role="dialog"],[role="alertdialog"],[aria-modal="true"]');
    const isInput = tag === 'input' || tag === 'textarea' || tag === 'select' || el.isContentEditable;
    const isNav = !!el.closest('nav, header, footer');
    let score = (inDialog ? 100 : 0) + (isInput ? 35 : 0) + (tag === 'button' ? 20 : 0) + (isNav ? 0 : 12);
    if (searchFilter) {
      const hay = norm([el.innerText, el.getAttribute('placeholder'), el.getAttribute('aria-label'), el.getAttribute('href'), el.getAttribute('data-e2e')].filter(Boolean).join(' ')).toLowerCase();
      if (hay.includes(searchFilter)) score += 200;
    }
    return { el, score, idx, inDialog };
  });
  scored.sort((a, b) => (b.score - a.score) || (a.idx - b.idx));

  const controls = [];
  const seenKey = new Set();
  for (const item of scored) {
    if (controls.length >= maxControls) break;
    const el = item.el;
    const tag = el.tagName.toLowerCase();
    const isPwd = (el.getAttribute('type') || '').toLowerCase() === 'password';
    const ph = norm(el.getAttribute('placeholder') || '').slice(0, 40);
    const aria = norm(el.getAttribute('aria-label') || '').slice(0, 40);
    const txt = norm(el.innerText || ph || aria).slice(0, 44);
    if (searchFilter) {
      const hay = `${txt} ${ph} ${aria} ${el.getAttribute('href') || ''}`.toLowerCase();
      if (!hay.includes(searchFilter)) continue;
    }
    const built = buildSelectorCandidates(el);
    const key = built.primary + '|' + txt;
    if (seenKey.has(key)) continue;
    seenKey.add(key);
    const curVal = (!isPwd && (tag === 'input' || tag === 'textarea' || el.isContentEditable))
      ? norm(el.value != null ? el.value : el.innerText).slice(0, 40)
      : '';
    controls.push({
      tag,
      selector: built.primary,
      selector_candidates: built.candidates,
      match_count: built.matchCount,
      text: txt,
      placeholder: ph || undefined,
      value: curVal || undefined,
      in_dialog: item.inDialog || undefined,
      contenteditable: Boolean(el.isContentEditable && tag !== 'input' && tag !== 'textarea') || undefined,
      href: (el.getAttribute('href') || '').slice(0, 80) || undefined,
    });
  }

  // Detect repeating card lists (known patterns + generic structural auto-discovery!)
  const listHints = [];
  const seenListSel = new Set();
  const pushList = (sel, nodes) => {
    if (!sel || seenListSel.has(sel) || nodes.length < 2) return;
    seenListSel.add(sel);
    const sample0 = norm(nodes[0].innerText || '').slice(0, 70);
    const sample1 = norm(nodes[1].innerText || '').slice(0, 70);
    const link = nodes[0].querySelector('a[href]');
    listHints.push({
      selector: sel,
      count: nodes.length,
      samples: [sample0, sample1].filter(Boolean),
      has_inner_link: Boolean(link),
    });
  };
  const knownCandidates = [
    'div[id^="waterfall_item_"]',
    '[data-e2e="scroll-list"] > li',
    'ul[data-e2e*="search"] > li',
    'table tbody tr',
    '[role="listitem"]',
    'article',
  ];
  for (const csel of knownCandidates) {
    try {
      const nodes = Array.from(document.querySelectorAll(csel)).filter(n => {
        const r = n.getBoundingClientRect();
        return r.width > 30 && r.height > 20;
      });
      if (nodes.length >= 2) pushList(csel, nodes);
    } catch (_) {}
  }
  // Generic repeating-sibling container discovery for arbitrary websites/ERPs
  if (listHints.length < 5) {
    const containers = Array.from(document.querySelectorAll('main, section, ul, ol, tbody, [role="list"], [role="grid"], div'));
    for (const parent of containers) {
      if (listHints.length >= 6) break;
      const kids = Array.from(parent.children).filter(k => {
        const r = k.getBoundingClientRect();
        return r.width > 60 && r.height > 28 && norm(k.innerText || '').length >= 4;
      });
      if (kids.length < 3 || kids.length > 200) continue;
      const tag0 = kids[0].tagName.toLowerCase();
      if (!kids.every(k => k.tagName.toLowerCase() === tag0)) continue;
      const stableClass = Array.from(kids[0].classList || []).find(
        c => c.length >= 3 && c.length <= 32 && !/\d{4,}|__|--[a-z0-9]{5,}/i.test(c) && kids.every(k => k.classList.contains(c))
      );
      const pId = parent.id && !/^\d/.test(parent.id) && !parent.id.includes(':') ? `#${parent.id}` : '';
      const pE2e = parent.getAttribute('data-e2e') ? `[data-e2e="${escAttr(parent.getAttribute('data-e2e'))}"]` : '';
      const pTest = parent.getAttribute('data-testid') ? `[data-testid="${escAttr(parent.getAttribute('data-testid'))}"]` : '';
      const pSel = pE2e || pTest || pId;
      let sel = '';
      if (pSel) sel = `${pSel} > ${tag0}`;
      else if (stableClass) sel = `${tag0}.${stableClass}`;
      if (sel && countCss(sel) >= 3) pushList(sel, kids);
    }
  }

  const bodySample = norm(document.body ? document.body.innerText : '').slice(0, 900);
  const emptyMarkers = ['暂无相关内容', '没有找到相关', '暂无数据', '搜索结果为空', '未找到匹配', 'No results found'];
  const emptyHint = emptyMarkers.find(m => bodySample.includes(m)) || '';
  const loginMarkers = ['扫码登录', '验证码登录', '手机号登录', '请先登录', 'Sign in', 'Log in'];
  const hasLoginPrompt = Boolean(loginMarkers.find(m => bodySample.includes(m)));

  return {
    url: location.href,
    title: document.title || '',
    controls: controls,
    list_hints: listHints.slice(0, 6),
    empty_hint: emptyHint,
    has_login_prompt: hasLoginPrompt,
    page_text: bodySample,
  };
}"""


def inspect_live_browser_page(
    cdp_url: str = "http://127.0.0.1:9222",
    *,
    tab_index: Optional[int] = None,
    tab_match: str = "",
    search_text: str = "",
    max_controls: int = 72,
) -> dict[str, Any]:
    """
    Read-only snapshot of an open browser tab via CDP (never launches a browser or clicks anything).
    Gives the floating Runo / AI Architect real URL, all open tabs, uniqueness-scored top-layer selectors,
    auto-discovered repeating list selectors, login/empty-state hints, and visible page text.
    """
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        return {"ok": False, "error": f"Playwright 未就绪: {exc}"}

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(cdp_url, timeout=3000)
            try:
                pages = [pg for ctx in browser.contexts for pg in ctx.pages if not pg.is_closed()]
                if not pages:
                    return {"ok": False, "error": "本机浏览器中暂无已打开的网页标签页"}
                tabs_meta: list[dict[str, Any]] = []
                for idx, pg in enumerate(pages):
                    try:
                        t_title = pg.title() or ""
                    except Exception:
                        t_title = ""
                    tabs_meta.append({"index": idx, "title": t_title[:60], "url": str(pg.url or "")[:120]})

                target = None
                if tab_index is not None and 0 <= int(tab_index) < len(pages):
                    target = pages[int(tab_index)]
                elif tab_match.strip():
                    low = tab_match.strip().lower()
                    for idx, meta in enumerate(tabs_meta):
                        if low in meta["title"].lower() or low in meta["url"].lower():
                            target = pages[idx]
                            break
                if target is None:
                    http_pages = [pg for pg in pages if str(pg.url or "").startswith(("http://", "https://"))]
                    target = http_pages[-1] if http_pages else pages[-1]
                active_idx = pages.index(target)
                data = target.evaluate(_LIVE_INSPECT_JS, {"maxControls": max_controls, "searchText": search_text})
                if not isinstance(data, dict):
                    return {"ok": False, "error": "未能读取页面 DOM 结构"}
                return {
                    "ok": True,
                    "tabs_count": len(pages),
                    "active_tab_index": active_idx,
                    "tabs": tabs_meta[:15],
                    **data,
                }
            finally:
                try:
                    browser.close()
                except Exception:
                    pass
    except Exception as exc:
        return {
            "ok": False,
            "error": f"未检测到已开启远程调试端口的本机浏览器（{cdp_url}）：{str(exc).splitlines()[0][:120]}",
        }


def verify_web_selector_over_cdp(
    selector: str,
    *,
    cdp_url: str = "http://127.0.0.1:9222",
    tab_index: Optional[int] = None,
    tab_match: str = "",
    selector_candidates: Optional[list[str]] = None,
) -> dict[str, Any]:
    """
    Read-only dry-check of one primary selector plus optional fallback candidates against the live CDP browser.
    Reports match count, visible count, top-layer occlusion, and sample matched text/tag so AI never ships blind selectors.
    """
    primary = str(selector or "").strip()
    if not primary:
        return {"ok": False, "error": "selector 不能为空"}
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        return {"ok": False, "error": f"Playwright 未就绪: {exc}"}

    candidates = [primary] + [
        str(c).strip() for c in (selector_candidates or []) if str(c or "").strip() and str(c).strip() != primary
    ][:6]

    def _probe_one(page: Any, sel: str) -> dict[str, Any]:
        query = f"xpath={sel}" if sel.startswith(("//", "(//")) else sel
        try:
            loc = page.locator(query)
            total = loc.count()
        except Exception as exc:
            return {"selector": sel, "valid": False, "error": str(exc).splitlines()[0][:120], "matched_count": 0, "visible_count": 0}
        vis_count = 0
        samples: list[dict[str, Any]] = []
        for i in range(min(total, 10)):
            item = loc.nth(i)
            try:
                vis = item.is_visible()
            except Exception:
                vis = False
            if vis:
                vis_count += 1
            if len(samples) < 3:
                try:
                    info = item.evaluate(
                        """el => {
                            const r = el.getBoundingClientRect();
                            const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
                            let occluded = false;
                            if (r.width > 2 && r.height > 2 && cx >= 0 && cy >= 0 && cx <= innerWidth && cy <= innerHeight) {
                                const topEl = document.elementFromPoint(cx, cy);
                                if (topEl && !el.contains(topEl) && !topEl.contains(el)) occluded = true;
                            }
                            return {
                                tag: el.tagName.toLowerCase(),
                                text: String(el.innerText || el.getAttribute('placeholder') || el.getAttribute('aria-label') || '').replace(/\\s+/g, ' ').trim().slice(0, 60),
                                occluded,
                                width: Math.round(r.width),
                                height: Math.round(r.height),
                            };
                        }"""
                    )
                except Exception:
                    info = {}
                samples.append({"index": i, "visible": vis, **(info if isinstance(info, dict) else {})})
        return {
            "selector": sel,
            "valid": True,
            "matched_count": total,
            "visible_count": vis_count,
            "unique_visible": vis_count == 1,
            "samples": samples,
        }

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(cdp_url, timeout=3000)
            try:
                pages = [pg for ctx in browser.contexts for pg in ctx.pages if not pg.is_closed()]
                if not pages:
                    return {"ok": False, "error": "本机浏览器中暂无已打开的网页标签页"}
                target = None
                if tab_index is not None and 0 <= int(tab_index) < len(pages):
                    target = pages[int(tab_index)]
                elif tab_match.strip():
                    low = tab_match.strip().lower()
                    for pg in pages:
                        try:
                            t = (pg.title() or "").lower()
                        except Exception:
                            t = ""
                        if low in t or low in str(pg.url or "").lower():
                            target = pg
                            break
                if target is None:
                    http_pages = [pg for pg in pages if str(pg.url or "").startswith(("http://", "https://"))]
                    target = http_pages[-1] if http_pages else pages[-1]
                results = [_probe_one(target, s) for s in candidates]
                best = next((r for r in results if r.get("unique_visible")), None) or next(
                    (r for r in results if r.get("visible_count", 0) > 0), None
                )
                return {
                    "ok": True,
                    "url": str(target.url or ""),
                    "title": target.title() or "",
                    "primary": results[0],
                    "results": results,
                    "recommended_selector": best["selector"] if best else "",
                }
            finally:
                try:
                    browser.close()
                except Exception:
                    pass
    except Exception as exc:
        return {
            "ok": False,
            "error": f"未检测到已开启远程调试端口的本机浏览器（{cdp_url}）：{str(exc).splitlines()[0][:120]}",
        }
