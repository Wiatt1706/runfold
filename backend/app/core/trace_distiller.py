"""Recent execution trace memory, deterministic trace distillation, live CDP page inspection, and empty-query cooldown cache."""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any, Optional

_TRACE_LOCK = threading.Lock()
_RECENT_TRACES: deque[dict[str, Any]] = deque(maxlen=12)

_EMPTY_LOCK = threading.Lock()
# Keyed by (scope_id, normalized_query) -> monotonic/epoch timestamp of last empty search result
_EMPTY_QUERY_CACHE: dict[tuple[str, str], float] = {}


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


def distill_action_trace_to_python(
    action_trace: list[dict[str, Any]],
    *,
    url: str = "",
    scope: str = "web",
) -> tuple[str, int]:
    """
    Distill a live `execute_now` / `ai_agent` action trace into clean, zero-AI deterministic
    Runfold Python SDK code (`ctx.web.*` / `ctx.window.*` / `ctx.keyboard.*`).
    Returns (python_code, deterministic_step_count).
    """
    lines: list[str] = []
    det_count = 0
    has_web = bool(url) or scope == "web" or any(
        str(a.get("tool") or "").startswith("web_") for a in (action_trace or []) if isinstance(a, dict)
    )
    if has_web:
        lines.append("ctx.web.connect(mode='cdp', cdp_url='http://127.0.0.1:9222', channel='chrome', headless=False)")
    if url:
        lines.append(f"ctx.web.goto({url!r}, wait_until='domcontentloaded')")
        det_count += 1

    last_url = url
    for raw in action_trace or []:
        if not isinstance(raw, dict):
            continue
        if raw.get("ok") is False or raw.get("error"):
            continue
        tool = str(raw.get("tool") or raw.get("action") or "").strip().lower()
        args = raw.get("args") if isinstance(raw.get("args"), dict) else raw

        if tool in ("web_goto", "goto", "open_url"):
            u = str(args.get("url") or "").strip()
            if u and u != last_url:
                lines.append(f"ctx.web.goto({u!r}, wait_until='domcontentloaded')")
                last_url = u
                det_count += 1
        elif tool in ("web_click", "click", "click_element"):
            sel = str(args.get("selector") or raw.get("selector") or "").strip()
            if not sel:
                continue
            action = "hover" if str(args.get("action") or "").strip().lower() == "hover" else "click"
            extras: list[str] = []
            if action == "hover":
                extras.append("action='hover'")
            cands = args.get("selector_candidates")
            if isinstance(cands, list) and cands:
                extras.append(f"selector_candidates={list(cands)!r}")
            until_sel = str(args.get("until_selector") or "").strip()
            if until_sel:
                extras.append(f"until_selector={until_sel!r}")
            extra_str = (", " + ", ".join(extras)) if extras else ""
            lines.append(f"ctx.web.click({sel!r}, button='left', clicks=1{extra_str})")
            det_count += 1
        elif tool in ("web_input", "web_type", "input_text", "type_text"):
            sel = str(args.get("selector") or raw.get("selector") or "").strip()
            text = str(args.get("text") if args.get("text") is not None else args.get("value", ""))
            if not sel:
                continue
            press_enter = bool(args.get("press_enter", False))
            clear_before = bool(args.get("clear_before", True))
            imode = str(args.get("input_mode") or "type")
            lines.append(
                f"ctx.web.input_text({sel!r}, {text!r}, input_mode={imode!r}, "
                f"clear_before={clear_before}, press_enter={press_enter})"
            )
            det_count += 1
        elif tool in ("web_scroll", "scroll"):
            dy = int(args.get("delta_y") or 600)
            sel = str(args.get("selector") or "")
            lines.append(f"ctx.web.scroll(delta_y={dy}, selector={sel!r})")
            det_count += 1
        elif tool in ("web_wait", "wait_for"):
            sel = str(args.get("selector") or "").strip()
            if sel:
                lines.append(f"ctx.web.wait_for({sel!r}, state='visible', timeout_ms=12000)")
                det_count += 1
        elif tool in ("web_switch_tab", "switch_tab", "close_tab"):
            if tool == "close_tab" or args.get("close_current"):
                lines.append("ctx.web.switch_tab(match='', new_url='', close_current=True)")
                det_count += 1
            else:
                m = str(args.get("match") or "")
                nu = str(args.get("new_url") or "")
                lines.append(f"ctx.web.switch_tab(match={m!r}, new_url={nu!r})")
                det_count += 1
        elif tool in ("web_extract", "extract"):
            sel = str(args.get("selector") or "").strip()
            if sel:
                var = str(args.get("save_to") or "extracted_data")
                lines.append(f"ctx.vars[{var!r}] = ctx.web.extract({sel!r}, extract_type='inner_text')")
                det_count += 1

    return ("\n".join(lines), det_count) if det_count > 0 else ("", 0)


def record_execution_trace(
    *,
    goal: str,
    scope: str,
    url: str,
    window_title: str,
    res: dict[str, Any],
) -> dict[str, Any]:
    """Record a recent direct-control execution so the user can distill it into a workflow on demand."""
    raw_trace = [a for a in (res.get("action_trace") or []) if isinstance(a, dict)]
    distilled_code, det_steps = distill_action_trace_to_python(raw_trace, url=url, scope=scope)
    entry = {
        "id": f"exec_{int(time.time() * 1000)}",
        "timestamp": time.time(),
        "goal": str(goal or "")[:300],
        "scope": scope,
        "url": url,
        "window_title": window_title,
        "success": bool(res.get("success")),
        "summary": str(res.get("summary") or "")[:300],
        "steps_used": int(res.get("steps_used") or 0),
        "action_trace": raw_trace[:40],
        "distilled_python": distilled_code,
        "deterministic_steps": det_steps,
    }
    with _TRACE_LOCK:
        _RECENT_TRACES.append(entry)
    return entry


def get_recent_execution_traces(limit: int = 3) -> list[dict[str, Any]]:
    cap = max(1, min(10, int(limit or 3)))
    with _TRACE_LOCK:
        return list(_RECENT_TRACES)[-cap:][::-1]


_LIVE_INSPECT_JS = r"""() => {
  const norm = s => String(s == null ? '' : s).replace(/\s+/g, ' ').trim();
  const vw = window.innerWidth || document.documentElement.clientWidth || 0;
  const vh = window.innerHeight || document.documentElement.clientHeight || 0;
  const isTopVisible = el => {
    const r = el.getBoundingClientRect();
    if (r.width < 4 || r.height < 4) return false;
    if (r.right < 1 || r.bottom < 1 || r.left > vw - 1 || r.top > vh - 1) return false;
    const s = getComputedStyle(el);
    if (s.display === 'none' || s.visibility === 'hidden' || s.opacity === '0') return false;
    const cx = Math.min(vw - 2, Math.max(1, r.left + r.width * 0.5));
    const cy = Math.min(vh - 2, Math.max(1, r.top + r.height * 0.5));
    const hit = document.elementFromPoint(cx, cy);
    return !hit || hit === el || el.contains(hit) || hit.contains(el);
  };
  const buildSelector = el => {
    const e2e = el.getAttribute('data-e2e');
    if (e2e) return `[data-e2e="${e2e.replace(/"/g, '\\"')}"]`;
    const tid = el.getAttribute('data-testid');
    if (tid) return `[data-testid="${tid.replace(/"/g, '\\"')}"]`;
    if (el.id && !/^\d/.test(el.id) && el.id.length <= 42) return `#${el.id}`;
    const tag = el.tagName.toLowerCase();
    if (el.isContentEditable) return `${tag}[contenteditable="true"]`;
    const ph = el.getAttribute('placeholder');
    if (ph) return `${tag}[placeholder*="${ph.slice(0, 18).replace(/"/g, '\\"')}"]`;
    const aria = el.getAttribute('aria-label');
    if (aria) return `${tag}[aria-label="${aria.slice(0, 24).replace(/"/g, '\\"')}"]`;
    const href = el.getAttribute('href');
    if (tag === 'a' && href && !href.startsWith('javascript:')) {
      return `a[href*="${href.slice(0, 32).replace(/"/g, '\\"')}"]`;
    }
    const txt = norm(el.innerText || el.textContent).slice(0, 18);
    if (txt) return `${tag}:has-text("${txt.replace(/"/g, '\\"')}")`;
    return tag;
  };

  const controls = [];
  const seen = new Set();
  const q = 'input, textarea, [contenteditable="true"], button, a[href], [role="button"], [role="textbox"], [data-e2e]';
  for (const el of Array.from(document.querySelectorAll(q))) {
    if (controls.length >= 36) break;
    if (!isTopVisible(el)) continue;
    const sel = buildSelector(el);
    const txt = norm(el.innerText || el.getAttribute('placeholder') || el.getAttribute('aria-label') || '').slice(0, 40);
    const key = sel + '|' + txt;
    if (seen.has(key)) continue;
    seen.add(key);
    controls.push({
      tag: el.tagName.toLowerCase(),
      selector: sel,
      text: txt,
      contenteditable: Boolean(el.isContentEditable && el.tagName !== 'INPUT' && el.tagName !== 'TEXTAREA'),
      href: (el.getAttribute('href') || '').slice(0, 80),
    });
  }

  // Detect repeating card lists (common waterfall / feed / table rows)
  const listHints = [];
  const candidates = [
    'div[id^="waterfall_item_"]',
    '[data-e2e="scroll-list"] > li',
    'ul[data-e2e*="search"] > li',
    'table tbody tr',
    '[role="listitem"]',
    'article',
  ];
  for (const csel of candidates) {
    try {
      const nodes = Array.from(document.querySelectorAll(csel)).filter(n => {
        const r = n.getBoundingClientRect();
        return r.width > 20 && r.height > 20;
      });
      if (nodes.length >= 2) {
        listHints.push({
          selector: csel,
          count: nodes.length,
          sample: norm(nodes[0].innerText || '').slice(0, 60),
        });
      }
    } catch (e) {}
  }

  const bodySample = norm(document.body ? document.body.innerText : '').slice(0, 600);
  const emptyMarkers = ['暂无相关内容', '没有找到相关', '暂无数据', '搜索结果为空', '未找到匹配', 'No results found'];
  const emptyHint = emptyMarkers.find(m => bodySample.includes(m)) || '';

  return {
    url: location.href,
    title: document.title || '',
    controls: controls,
    list_hints: listHints.slice(0, 6),
    empty_hint: emptyHint,
  };
}"""


def inspect_live_browser_page(cdp_url: str = "http://127.0.0.1:9222") -> dict[str, Any]:
    """
    Read-only snapshot of the currently active browser tab via CDP (never launches a browser or clicks anything).
    Gives the floating Runo / AI Architect real URL, top-layer selectors, list hints, and empty-state detection.
    """
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        return {"ok": False, "error": f"Playwright 未就绪: {exc}"}

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(cdp_url, timeout=2500)
            try:
                pages = [pg for ctx in browser.contexts for pg in ctx.pages if not pg.is_closed()]
                if not pages:
                    return {"ok": False, "error": "本机浏览器中暂无已打开的网页标签页"}
                # Prefer the last non-blank HTTP/HTTPS page
                http_pages = [pg for pg in pages if str(pg.url or "").startswith(("http://", "https://"))]
                target = http_pages[-1] if http_pages else pages[-1]
                data = target.evaluate(_LIVE_INSPECT_JS)
                if not isinstance(data, dict):
                    return {"ok": False, "error": "未能读取页面 DOM 结构"}
                return {
                    "ok": True,
                    "tabs_count": len(pages),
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
