"""Set-of-Mark (SoM) interactive element extraction and visual overlay for Playwright pages."""
from __future__ import annotations

import base64
import hashlib
import json
from typing import Any

_EXTRACT_SOM_JS = r"""
([maxCount, annotate]) => {
  const prevOverlay = document.getElementById('__af_som_overlay__');
  if (prevOverlay) prevOverlay.remove();
  document.querySelectorAll('[data-af-som]').forEach((el) => el.removeAttribute('data-af-som'));

  const vw = window.innerWidth || document.documentElement.clientWidth || 1280;
  const vh = window.innerHeight || document.documentElement.clientHeight || 800;

  const isVisible = (el) => {
    const style = window.getComputedStyle(el);
    if (!style || style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity || '1') <= 0.05) {
      return false;
    }
    const r = el.getBoundingClientRect();
    if (r.width < 8 || r.height < 8) return false;
    if (r.bottom <= 0 || r.right <= 0 || r.top >= vh || r.left >= vw) return false;
    return true;
  };

  const isTopHit = (el, r) => {
    const cx = Math.min(vw - 2, Math.max(1, r.left + r.width * 0.5));
    const cy = Math.min(vh - 2, Math.max(1, r.top + r.height * 0.5));
    const hit = document.elementFromPoint(cx, cy);
    return !hit || hit === el || el.contains(hit) || hit.contains(el);
  };

  const candidates = [];
  const seen = new Set();
  const selector = [
    'a[href]',
    'button',
    'input',
    'textarea',
    'select',
    '[contenteditable="true"]',
    '[contenteditable=""]',
    '[role="button"]',
    '[role="link"]',
    '[role="textbox"]',
    '[role="tab"]',
    '[role="menuitem"]',
    '[role="option"]',
    '[role="checkbox"]',
    '[role="switch"]',
    '[data-e2e]',
    '[onclick]',
    '[tabindex]:not([tabindex="-1"])',
  ].join(',');

  const rawMatched = [];
  for (const el of document.querySelectorAll(selector)) {
    if (seen.has(el)) continue;
    if (!isVisible(el)) continue;
    seen.add(el);
    rawMatched.push(el);
  }
  // Supplement clickable non-semantic controls (div/span/li with cursor:pointer common in modern SPAs)
  if (rawMatched.length < maxCount * 2) {
    for (const el of document.querySelectorAll('div, span, li, label')) {
      if (rawMatched.length >= maxCount * 2) break;
      if (seen.has(el)) continue;
      if (!isVisible(el)) continue;
      const st = window.getComputedStyle(el);
      if (st.cursor !== 'pointer') continue;
      if (el.querySelector('a[href], button, input, textarea, select, [role="button"]')) continue;
      const txt = (el.innerText || '').replace(/\s+/g, ' ').trim();
      if (!txt || txt.length > 48) continue;
      seen.add(el);
      rawMatched.push(el);
    }
  }

  // Prioritize modal/dialog elements, top-layer unoccluded controls, inputs & primary buttons over nav clutter
  const scored = rawMatched.map((el, order) => {
    const r = el.getBoundingClientRect();
    const inDialog = !!el.closest('dialog,[role="dialog"],[role="alertdialog"],[aria-modal="true"]');
    const topHit = isTopHit(el, r);
    const tag = (el.tagName || '').toLowerCase();
    const isInput = tag === 'input' || tag === 'textarea' || tag === 'select' || el.isContentEditable;
    const isNav = !!el.closest('nav, header, footer');
    let score = 0;
    if (inDialog) score += 100;
    if (topHit) score += 40;
    if (isInput) score += 25;
    if (tag === 'button' || el.getAttribute('role') === 'button') score += 15;
    if (!isNav) score += 10;
    return { el, score, order, topHit };
  });
  scored.sort((a, b) => (b.score - a.score) || (a.order - b.order));
  for (const s of scored) {
    candidates.push(s);
    if (candidates.length > maxCount) break;
  }

  const overlay = document.createElement('div');
  overlay.id = '__af_som_overlay__';
  overlay.style.cssText = 'position:fixed;inset:0;pointer-events:none;z-index:2147483647;';

  const isUniqueCss = (sel) => {
    try { return document.querySelectorAll(sel).length === 1; } catch (_) { return false; }
  };

  const items = [];
  candidates.slice(0, maxCount).forEach((entry, i) => {
    const el = entry.el;
    const id = i + 1;
    el.setAttribute('data-af-som', String(id));
    const r = el.getBoundingClientRect();

    if (annotate) {
      const badge = document.createElement('div');
      badge.textContent = String(id);
      const top = Math.max(0, Math.min(vh - 18, r.top));
      const left = Math.max(0, Math.min(vw - 24, r.left));
      badge.style.cssText = [
        'position:fixed',
        `top:${top}px`,
        `left:${left}px`,
        'background:#dc2626',
        'color:#ffffff',
        'font:bold 11px/14px monospace',
        'padding:1px 4px',
        'border-radius:4px',
        'border:1px solid #ffffff',
        'box-shadow:0 1px 2px rgba(0,0,0,0.45)',
      ].join(';');
      overlay.appendChild(badge);
    }

    const tag = (el.tagName || '').toLowerCase();
    const role = el.getAttribute('role') || '';
    const aria = el.getAttribute('aria-label') || '';
    const placeholder = el.getAttribute('placeholder') || '';
    const editable = tag === 'input' || tag === 'textarea' || el.isContentEditable;
    const txt = editable ? '' : (el.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 60);
    const escAttr = (v) => String(v).replace(/\\/g, '\\\\').replace(/"/g, '\\"');
    const isPassword = (el.getAttribute('type') || '').toLowerCase() === 'password';
    const curVal = (!isPassword && editable)
      ? String(el.value != null ? el.value : (el.innerText || '')).replace(/\s+/g, ' ').trim().slice(0, 50)
      : '';
    const elId = el.getAttribute('id') || '';
    const dataE2e = el.getAttribute('data-e2e') || '';
    const dataTestId = el.getAttribute('data-testid') || '';
    const elName = el.getAttribute('name') || '';
    const href = el.getAttribute('href') || '';
    const uniqueSels = [];
    const fallbackSels = [];
    const pushCss = (s) => {
      if (!s || uniqueSels.includes(s) || fallbackSels.includes(s)) return;
      if (isUniqueCss(s)) uniqueSels.push(s);
      else fallbackSels.push(s);
    };
    const pushPlaywright = (s) => {
      if (s && !uniqueSels.includes(s) && !fallbackSels.includes(s)) fallbackSels.push(s);
    };
    if (!isPassword) {
      if (dataTestId) pushCss(`[data-testid="${escAttr(dataTestId)}"]`);
      if (dataE2e) pushCss(`[data-e2e="${escAttr(dataE2e)}"]`);
      if (elId && !/^\d+$/.test(elId) && !elId.includes(':') && elId.length <= 48) {
        pushCss(`#${elId}`);
      }
      if (elName) pushCss(`${tag}[name="${escAttr(elName)}"]`);
      if (aria && aria.length <= 48) pushCss(`${tag}[aria-label="${escAttr(aria)}"]`);
      if (placeholder && placeholder.length <= 48) pushCss(`${tag}[placeholder="${escAttr(placeholder)}"]`);
      if (el.isContentEditable && tag !== 'input' && tag !== 'textarea') {
        pushCss(`${tag}[contenteditable="true"]`);
      }
      if (tag === 'a' && href && !href.startsWith('javascript:') && href.length <= 80) {
        pushCss(`a[href*="${escAttr(href.slice(0, 48))}"]`);
      }
      if (txt && txt.length <= 24 && !txt.includes('"') && !txt.includes("'")) {
        pushPlaywright(`${tag}:text-is("${txt}")`);
        pushPlaywright(`${tag}:has-text("${txt}")`);
      }
    }
    const selectorCandidates = [...uniqueSels, ...fallbackSels];
    const selectorHint = selectorCandidates[0] || '';
    items.push({
      id,
      tag,
      disabled: el.matches(':disabled,[aria-disabled="true"]') || undefined,
      focused: el === document.activeElement || undefined,
      checked: el.getAttribute('aria-checked') ?? (el.checked ? 'true' : undefined),
      selected: el.getAttribute('aria-selected') ?? undefined,
      pressed: el.getAttribute('aria-pressed') ?? undefined,
      expanded: el.getAttribute('aria-expanded') ?? undefined,
      dialog: !!el.closest('dialog,[role="dialog"],[role="alertdialog"],[aria-modal="true"]') || undefined,
      occluded: !entry.topHit || undefined,
      role: role || undefined,
      type: el.getAttribute('type')?.toLowerCase() || undefined,
      text: txt || aria || undefined,
      placeholder: placeholder || undefined,
      value: curVal || undefined,
      editable: editable || undefined,
      contenteditable: (el.isContentEditable && tag !== 'input' && tag !== 'textarea') || undefined,
      selector_hint: selectorHint || undefined,
      selector_candidates: selectorCandidates.length > 1 ? selectorCandidates.slice(1, 5) : undefined,
      cx: Math.round(r.left + r.width / 2),
      cy: Math.round(r.top + r.height / 2),
    });
  });

  if (annotate && document.body) {
    document.body.appendChild(overlay);
  }

  const pageText = (document.body ? (document.body.innerText || '') : '').replace(/\s+/g, ' ').trim().slice(0, 600);

  return {
    url: location.href,
    title: document.title,
    viewport: { width: vw, height: vh },
    scrollY: Math.round(window.scrollY || 0),
    page_text: pageText,
    elements: items,
    truncated: candidates.length > maxCount,
  };
}
"""

_CLEAR_SOM_OVERLAY_JS = r"""
() => {
  const prevOverlay = document.getElementById('__af_som_overlay__');
  if (prevOverlay) prevOverlay.remove();
}
"""


def observe_web_som(page: Any, *, max_elements: int = 90, include_screenshot: bool = True) -> dict[str, Any]:
    """Annotate visible interactive elements with `[data-af-som="N"]` and capture a clean viewport snapshot."""
    meta = page.evaluate(_EXTRACT_SOM_JS, [max_elements, include_screenshot])
    data_url = ""
    if include_screenshot:
        try:
            raw = page.screenshot(type="jpeg", quality=75)
            data_url = "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii")
        finally:
            try:
                page.evaluate(_CLEAR_SOM_OVERLAY_JS)
            except Exception:
                pass

    elements = meta.get("elements") or []
    signature = hashlib.blake2s(json.dumps(meta, sort_keys=True, ensure_ascii=False).encode(), digest_size=16).hexdigest()
    return {
        "url": meta.get("url", ""),
        "title": meta.get("title", ""),
        "viewport": meta.get("viewport") or {},
        "scrollY": meta.get("scrollY", 0),
        "page_text": meta.get("page_text", ""),
        "elements": elements,
        "truncated": bool(meta.get("truncated")),
        "signature": signature,
        "data_url": data_url,
    }
