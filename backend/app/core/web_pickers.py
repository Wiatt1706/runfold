"""Page scripts for picking an element or a pair of similar elements."""

# Injected JS for interactive real-webpage element picker!
PICKER_JS = r"""
() => new Promise((resolve) => {
  const existing = document.getElementById('__autoforge_picker_overlay__');
  if (existing) existing.remove();

  const overlay = document.createElement('div');
  overlay.id = '__autoforge_picker_overlay__';
  overlay.style.cssText = 'position:fixed;pointer-events:none;z-index:2147483647;border:2px solid #06b6d4;background:rgba(6,182,212,0.16);border-radius:4px;transition:all 60ms ease;box-shadow:0 0 0 1px rgba(0,0,0,0.5);';
  document.documentElement.appendChild(overlay);

  const badge = document.createElement('div');
  badge.style.cssText = 'position:fixed;pointer-events:none;z-index:2147483647;background:#0f172a;color:#67e8f9;font:12px/1.4 monospace;padding:4px 8px;border-radius:4px;border:1px solid #06b6d4;box-shadow:0 4px 12px rgba(0,0,0,0.4);max-width:460px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;';
  badge.textContent = 'Runfold 网页拾取模式：点击选择元素，按 Esc 取消';
  badge.style.left = '12px';
  badge.style.top = '12px';
  document.documentElement.appendChild(badge);

  function isStableId(id) {
    if (!id || /^\d/.test(id)) return false;
    if (id.length > 80) return false;
    if (/[0-9]{4,}/.test(id)) return false;                                  // 自增 / 随机数字串
    if (/^[0-9a-f]{8}-[0-9a-f]{4}-/i.test(id)) return false;                  // UUID
    if (/^:r[0-9a-z]+:$/i.test(id)) return false;                             // React useId
    if (/[0-9a-f]{12,}/i.test(id)) return false;                              // hash 片段
    if (/^(el-id|rc|mui|ember|ng|react|vue|uid|uuid|guid|auto|gen|ext|dojo|dijit)[-_]?\d/i.test(id)) return false;
    return true;
  }

  function quoteAttr(v) { return String(v).replace(/\\/g, '\\\\').replace(/"/g, '\\"'); }

  function parentOf(el) {
    if (!el) return null;
    if (el.parentElement) return el.parentElement;
    const root = el.getRootNode ? el.getRootNode() : null;
    return root && root.host ? root.host : null;      // 跨 open shadow root，Playwright CSS 可穿透
  }

  function lightCount(sel) {
    try { return document.querySelectorAll(sel).length; } catch (e) { return -1; }
  }

  function cleanActionLabel(node) {
    if (!node || node.nodeType !== 1) return '';
    const raw = String(node.innerText || node.textContent || '');
    if (raw.indexOf('\n') >= 0) return '';
    const t = raw.replace(/\s+/g, ' ').trim();
    if (!t || t.length > 16) return '';
    // 排除纯数字、时间戳、动态计数（如 "383粉丝"、"消息 (5)"、"00:59"、"11月25日"）
    if (/^\d+$/.test(t) || /^\d+[.:\/-]\d+/.test(t)) return '';
    if (/\(\d+\)|\d+\s*(万|粉丝|获赞|关注|作品|评论|点赞|收藏|分钟|小时|天前|月|日)/.test(t)) return '';
    return t;
  }

  function buildCandidates(el) {
    const out = [];
    if (!el || el.nodeType !== 1) return out;
    const tag = el.tagName.toLowerCase();
    if (el.id && isStableId(el.id)) out.push('#' + CSS.escape(el.id));
    const attrs = ['data-e2e', 'data-testid', 'data-test', 'data-qa', 'data-cy', 'name', 'aria-label', 'placeholder', 'contenteditable', 'role', 'title', 'alt'];
    for (let i = 0; i < attrs.length; i++) {
      const v = el.getAttribute(attrs[i]);
      if (!v || v.length > 80) continue;
      if (attrs[i] === 'role' && (v === 'presentation' || v === 'none' || v === 'generic')) continue;
      out.push(tag + '[' + attrs[i] + '="' + quoteAttr(v) + '"]');
    }
    // 语义文本与可交互祖先候选（对抗抖音/现代 SPA 混淆 CSS 类名与动态额外标签导致的 nth-of-type 漂移）
    const lbl = cleanActionLabel(el);
    if (lbl) {
      let anc = el;
      for (let d = 0; d < 3 && anc && anc.nodeType === 1; d++) {
        const atag = anc.tagName.toLowerCase();
        const arole = anc.getAttribute('role') || '';
        if ((atag === 'button' || atag === 'a' || arole === 'button' || arole === 'tab' || arole === 'menuitem') && cleanActionLabel(anc) === lbl) {
          if (atag === 'button' || atag === 'a') out.push(atag + ':has-text("' + quoteAttr(lbl) + '")');
          else out.push('[role="' + quoteAttr(arole) + '"]:has-text("' + quoteAttr(lbl) + '")');
          break;
        }
        anc = anc.parentElement;
      }
      out.push(tag + ':text-is("' + quoteAttr(lbl) + '")');
    }
    // 若最近 3 层祖先带有稳定 data-e2e / data-testid，优先生成锚定该语义容器的短选择器
    let e2eAnc = el.parentElement;
    for (let d = 0; d < 4 && e2eAnc && e2eAnc.nodeType === 1; d++) {
      const e2e = e2eAnc.getAttribute('data-e2e') || e2eAnc.getAttribute('data-testid');
      const attrKey = e2eAnc.hasAttribute('data-e2e') ? 'data-e2e' : 'data-testid';
      if (e2e && e2e.length <= 64) {
        const base = '[' + attrKey + '="' + quoteAttr(e2e) + '"]';
        if (el.getAttribute('contenteditable') === 'true') out.push(base + ' [contenteditable="true"]');
        if (lbl) out.push(base + ' ' + tag + ':text-is("' + quoteAttr(lbl) + '")');
        if (tag === 'input' || tag === 'textarea' || tag === 'button') out.push(base + ' ' + tag);
        break;
      }
      e2eAnc = e2eAnc.parentElement;
    }
    const parts = [];
    let cur = el;
    let guard = 0;
    while (cur && cur.nodeType === 1 && guard < 12) {
      guard += 1;
      if (cur.id && isStableId(cur.id)) {
        parts.unshift('#' + CSS.escape(cur.id));
        out.push(parts.join(' > '));
        break;
      }
      const ce2e = cur.getAttribute && cur.getAttribute('data-e2e');
      if (ce2e && ce2e.length <= 64 && cur !== el) {
        parts.unshift('[data-e2e="' + quoteAttr(ce2e) + '"]');
        out.push(parts.join(' > '));
        break;
      }
      let part = cur.tagName.toLowerCase();
      const parent = cur.parentElement;
      if (parent) {
        const siblings = Array.from(parent.children).filter(c => c.tagName === cur.tagName);
        if (siblings.length > 1) part += ':nth-of-type(' + (siblings.indexOf(cur) + 1) + ')';
      }
      parts.unshift(part);
      out.push(parts.join(' > '));
      cur = parentOf(cur);
    }
    return out.filter((s, i) => !!s && out.indexOf(s) === i);
  }

  function targetOf(e) {
    if (e && typeof e.composedPath === 'function') {
      const path = e.composedPath();
      for (let i = 0; i < path.length; i++) {
        const n = path[i];
        if (n && n.nodeType === 1 && n !== overlay && n !== badge) return n;
      }
    }
    const el = document.elementFromPoint(e.clientX, e.clientY);
    return (el && el !== overlay && el !== badge) ? el : null;
  }

  function cleanup() {
    window.removeEventListener('mousemove', onMove, true);
    window.removeEventListener('mousedown', onDown, true);
    window.removeEventListener('mouseup', onDown, true);
    window.removeEventListener('pointerdown', onDown, true);
    window.removeEventListener('pointerup', onDown, true);
    window.removeEventListener('click', onClick, true);
    window.removeEventListener('keydown', onKey, true);
    overlay.remove();
    badge.remove();
  }

  let lastEl = null;
  function onMove(e) {
    const el = targetOf(e);
    if (!el) return;
    const r = el.getBoundingClientRect();
    overlay.style.left = r.left + 'px';
    overlay.style.top = r.top + 'px';
    overlay.style.width = r.width + 'px';
    overlay.style.height = r.height + 'px';
    if (el === lastEl) return;
    lastEl = el;
    const cands = buildCandidates(el);
    let preview = '';
    for (let i = 0; i < cands.length; i++) {
      if (lightCount(cands[i]) === 1) { preview = cands[i]; break; }
    }
    badge.textContent = el.tagName.toLowerCase() + '  |  ' + (preview || cands[cands.length - 1] || '');
  }

  // 拦截按下/抬起，避免页面自身在拾取点击前重渲染、关闭弹层导致选到失效节点
  function onDown(e) {
    e.preventDefault();
    e.stopPropagation();
  }

  function onClick(e) {
    e.preventDefault();
    e.stopPropagation();
    const el = targetOf(e) || lastEl || e.target;
    if (!el || el.nodeType !== 1) {
      cleanup();
      resolve({ cancelled: true });
      return;
    }
    const cands = buildCandidates(el);
    const token = 'af' + Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
    try { el.setAttribute('data-af-pick', token); } catch (err) {}
    const r = el.getBoundingClientRect();
    const info = {
      cancelled: false,
      selector: cands[0] || '',
      candidates: cands,
      token: token,
      tag: el.tagName.toLowerCase(),
      text: (el.innerText || el.value || el.getAttribute('placeholder') || '').trim().slice(0, 120),
      url: location.href,
      title: document.title,
      rect: { left: Math.round(r.left), top: Math.round(r.top), width: Math.round(r.width), height: Math.round(r.height) }
    };
    cleanup();
    resolve(info);
  }

  function onKey(e) {
    if (e.key === 'Escape') {
      e.preventDefault();
      cleanup();
      resolve({ cancelled: true });
    }
  }

  window.addEventListener('mousemove', onMove, true);
  window.addEventListener('mousedown', onDown, true);
  window.addEventListener('mouseup', onDown, true);
  window.addEventListener('pointerdown', onDown, true);
  window.addEventListener('pointerup', onDown, true);
  window.addEventListener('click', onClick, true);
  window.addEventListener('keydown', onKey, true);
})
"""

# 2-Click Interactive Similar-Card / List Element Capturer (UiPath / YingDao style!)
SIMILAR_PICKER_JS = r"""
() => new Promise((resolve) => {
  const old = document.getElementById('__autoforge_sim_root__');
  if (old) old.remove();

  const root = document.createElement('div');
  root.id = '__autoforge_sim_root__';
  root.style.cssText = 'position:fixed;inset:0;pointer-events:none;z-index:2147483647;';
  document.documentElement.appendChild(root);

  const hoverBox = document.createElement('div');
  hoverBox.style.cssText = 'position:fixed;pointer-events:none;border:2px solid #2563eb;background:rgba(37,99,235,0.14);border-radius:6px;transition:all 50ms ease;';
  root.appendChild(hoverBox);

  const firstBox = document.createElement('div');
  firstBox.style.cssText = 'position:fixed;pointer-events:none;display:none;border:2px solid #16a34a;background:rgba(22,163,74,0.14);border-radius:6px;';
  root.appendChild(firstBox);

  const badge = document.createElement('div');
  badge.style.cssText = 'position:fixed;left:50%;top:14px;transform:translateX(-50%);pointer-events:none;background:#0f172a;color:#ffffff;font:13px/1.45 system-ui,sans-serif;padding:8px 16px;border-radius:999px;border:1px solid #3b82f6;box-shadow:0 8px 24px rgba(15,23,42,0.35);white-space:nowrap;';
  badge.textContent = '循环列表拾取 (1/2)：请点击【第 1 张卡片】或卡片上的入口按钮（Esc 取消）';
  root.appendChild(badge);

  function cleanClasses(el) {
    if (!el || !el.classList) return [];
    const bad = /(active|selected|hover|focus|open|checked|current|disabled|ng-|jsx-|css-[a-z0-9]{5,}|sc-[a-zA-Z0-9]{5,})/i;
    return Array.from(el.classList).filter(c => c && c.length <= 40 && !/^\d/.test(c) && !bad.test(c) && !/[:\[\]\/]/.test(c));
  }

  function pathFromAncestor(ancestor, el) {
    const arr = [];
    let cur = el;
    while (cur && cur !== ancestor && cur.nodeType === 1) {
      arr.unshift(cur);
      cur = cur.parentElement;
    }
    return arr;
  }

  function findLCA(a, b) {
    const setA = new Set();
    let cur = a;
    while (cur && cur.nodeType === 1) { setA.add(cur); cur = cur.parentElement; }
    cur = b;
    while (cur && cur.nodeType === 1) {
      if (setA.has(cur)) return cur;
      cur = cur.parentElement;
    }
    return document.body;
  }

  function deriveSimilarSelector(el1, el2) {
    if (el1 === el2) {
      const cls = cleanClasses(el1);
      if (cls.length) {
        const s = el1.tagName.toLowerCase() + '.' + cls.slice(0, 2).map(c => CSS.escape(c)).join('.');
        const list = Array.from(document.querySelectorAll(s));
        if (list.length >= 2) return { selector: s, count: list.length, nodes: list };
      }
      const list = Array.from(document.querySelectorAll(el1.tagName.toLowerCase()));
      return { selector: el1.tagName.toLowerCase(), count: list.length, nodes: list };
    }
    const lca = findLCA(el1, el2);
    const p1 = pathFromAncestor(lca, el1);
    const p2 = pathFromAncestor(lca, el2);

    let prefix = '';
    if (lca && lca !== document.body && lca !== document.documentElement) {
      if (lca.id && !/^\d/.test(lca.id)) {
        prefix = '#' + CSS.escape(lca.id) + ' ';
      } else {
        const lcls = cleanClasses(lca).slice(0, 2);
        if (lcls.length) prefix = lca.tagName.toLowerCase() + '.' + lcls.map(c => CSS.escape(c)).join('.') + ' ';
      }
    }

    const candidates = [];
    if (p1.length === p2.length && p1.length > 0) {
      const segsStrict = [];
      const segsLoose = [];
      for (let i = 0; i < p1.length; i++) {
        const a = p1[i], b = p2[i];
        const tag = a.tagName === b.tagName ? a.tagName.toLowerCase() : '*';
        const c1 = new Set(cleanClasses(a));
        const shared = cleanClasses(b).filter(c => c1.has(c)).slice(0, 2);
        segsStrict.push(shared.length ? tag + '.' + shared.map(c => CSS.escape(c)).join('.') : tag);
        segsLoose.push(tag);
      }
      candidates.push(prefix + segsStrict.join(' > '));
      candidates.push(segsStrict.join(' > '));
      candidates.push(prefix + segsLoose.join(' > '));
    }

    const c1 = new Set(cleanClasses(el1));
    const sharedLeaf = cleanClasses(el2).filter(c => c1.has(c));
    if (sharedLeaf.length) {
      const leaf = el1.tagName.toLowerCase() + '.' + sharedLeaf.slice(0, 2).map(c => CSS.escape(c)).join('.');
      candidates.push(prefix + leaf);
      candidates.push(leaf);
    }

    for (const attr of ['data-testid', 'role', 'data-type', 'data-card']) {
      const v1 = el1.getAttribute(attr);
      if (v1 && v1 === el2.getAttribute(attr)) {
        candidates.push(prefix + el1.tagName.toLowerCase() + '[' + attr + '="' + v1.replace(/"/g, '\\"') + '"]');
      }
    }

    let best = null;
    for (const sel of candidates) {
      try {
        const list = Array.from(document.querySelectorAll(sel));
        if (list.length >= 2 && list.includes(el1) && list.includes(el2)) {
          if (!best || list.length < best.count) {
            best = { selector: sel.trim(), count: list.length, nodes: list };
          }
        }
      } catch (e) {}
    }
    if (best) return best;

    const fallback = (prefix + el1.tagName.toLowerCase()).trim();
    const list = Array.from(document.querySelectorAll(fallback));
    return { selector: fallback, count: list.length, nodes: list };
  }

  let firstEl = null;
  let lastEl = null;
  let finishing = false;

  function cleanup() {
    document.removeEventListener('mousemove', onMove, true);
    document.removeEventListener('click', onClick, true);
    document.removeEventListener('keydown', onKey, true);
    root.remove();
  }

  function onMove(e) {
    if (finishing) return;
    const el = document.elementFromPoint(e.clientX, e.clientY);
    if (!el || root.contains(el)) return;
    lastEl = el;
    const r = el.getBoundingClientRect();
    hoverBox.style.left = r.left + 'px';
    hoverBox.style.top = r.top + 'px';
    hoverBox.style.width = r.width + 'px';
    hoverBox.style.height = r.height + 'px';
  }

  function onClick(e) {
    if (finishing) return;
    e.preventDefault();
    e.stopPropagation();
    const el = lastEl || e.target;
    if (!firstEl) {
      firstEl = el;
      const r = el.getBoundingClientRect();
      firstBox.style.display = 'block';
      firstBox.style.left = r.left + 'px';
      firstBox.style.top = r.top + 'px';
      firstBox.style.width = r.width + 'px';
      firstBox.style.height = r.height + 'px';
      badge.style.borderColor = '#16a34a';
      badge.textContent = '循环列表拾取 (2/2)：已选中第 1 张，请点击【第 2 张同类卡片】完成识别';
      return;
    }

    finishing = true;
    const derived = deriveSimilarSelector(firstEl, el);
    const nodes = derived.nodes || [];
    const samples = nodes.slice(0, 6).map(n => (n.innerText || n.value || n.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim().slice(0, 48));
    const r1 = firstEl.getBoundingClientRect();
    const r2 = el.getBoundingClientRect();

    hoverBox.style.display = 'none';
    firstBox.style.display = 'none';
    nodes.slice(0, 40).forEach((n, idx) => {
      const nr = n.getBoundingClientRect();
      if (nr.width < 2 || nr.height < 2) return;
      const b = document.createElement('div');
      b.style.cssText = 'position:fixed;pointer-events:none;border:2px solid #16a34a;background:rgba(22,163,74,0.12);border-radius:6px;';
      b.style.left = nr.left + 'px';
      b.style.top = nr.top + 'px';
      b.style.width = nr.width + 'px';
      b.style.height = nr.height + 'px';
      const tag = document.createElement('span');
      tag.style.cssText = 'position:absolute;top:-1px;left:-1px;background:#16a34a;color:#fff;font:bold 10px monospace;padding:1px 5px;border-radius:4px 0 4px 0;';
      tag.textContent = '#' + (idx + 1);
      b.appendChild(tag);
      root.appendChild(b);
    });
    badge.style.background = '#15803d';
    badge.style.borderColor = '#86efac';
    badge.textContent = '✓ 已识别 ' + derived.count + ' 张同类卡片！即将返回设置...';

    setTimeout(() => {
      cleanup();
      resolve({
        cancelled: false,
        selector: derived.selector,
        count: derived.count,
        sample_texts: samples,
        url: location.href,
        title: document.title,
        first_rect: { left: Math.round(r1.left), top: Math.round(r1.top), width: Math.round(r1.width), height: Math.round(r1.height) },
        second_rect: { left: Math.round(r2.left), top: Math.round(r2.top), width: Math.round(r2.width), height: Math.round(r2.height) },
      });
    }, 650);
  }

  function onKey(e) {
    if (e.key === 'Escape') {
      e.preventDefault();
      cleanup();
      resolve({ cancelled: true });
    }
  }

  document.addEventListener('mousemove', onMove, true);
  document.addEventListener('click', onClick, true);
  document.addEventListener('keydown', onKey, true);
})
"""
