"""Shared page-side list matching, scanning, selection and preview scripts."""

# 列表拾取 / 列表扫描共用的页面内工具函数（文本提取 + 遮挡去重）。
# 「高亮看到的集合 == 循环集合 == 点击集合」必须由同一套逻辑保证，
# 否则就会出现「明明高亮里有内容，结果却是空的」这种不一致。
_LIST_COMMON_JS = r"""
  function norm(s) { return String(s == null ? '' : s).replace(/\s+/g, ' ').trim(); }
  const TEXT_ATTRS = ['title', 'aria-label', 'alt', 'placeholder', 'data-title', 'data-text', 'data-label', 'data-name', 'data-tooltip'];
  function attrText(n) {
    if (!n || n.nodeType !== 1) return '';
    const tag = n.tagName;
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') {
      const v = norm(n.value);
      if (v) return v;
    }
    for (let i = 0; i < TEXT_ATTRS.length; i++) {
      const v = norm(n.getAttribute(TEXT_ATTRS[i]));
      if (v) return v;
    }
    return '';
  }
  /** 文本提取：innerText → textContent → 自身 title/alt/aria-label/value → 后代属性文本；任何一层有内容都不允许返回空 */
  function textOf(n) {
    if (!n || n.nodeType !== 1) return '';
    let t = norm(n.innerText);
    if (t) return t;
    t = norm(n.textContent);
    if (t) return t;
    t = attrText(n);
    if (t) return t;
    let acc = '';
    try {
      const subs = n.querySelectorAll('[title],[alt],[aria-label],[placeholder],input,textarea,select,img');
      for (let i = 0; i < subs.length && i < 40; i++) {
        const s = attrText(subs[i]);
        if (s && acc.indexOf(s) < 0) acc += (acc ? ' ' : '') + s;
      }
    } catch (e) {}
    return acc;
  }
  function overlapRatio(a, b) {
    const x = Math.max(0, Math.min(a.right, b.right) - Math.max(a.left, b.left));
    const y = Math.max(0, Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top));
    const inter = x * y;
    const minArea = Math.max(1, Math.min(a.width * a.height, b.width * b.height));
    return inter / minArea;
  }
  /** 元素中心点是否真的能点到；null = 元素在视口外，无法判定 */
  function hitSelf(n) {
    const r = n.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return false;
    const cx = r.left + r.width / 2;
    const cy = r.top + r.height / 2;
    if (cx < 0 || cy < 0 || cx > window.innerWidth || cy > window.innerHeight) return null;
    let top = null;
    try { top = document.elementFromPoint(cx, cy); } catch (e) { top = null; }
    if (!top) return null;
    return top === n || n.contains(top);
  }
  /**
   * 去掉「固定列 / 浮层」造成的重复项：位置与文本都重合、且其中一个被另一个盖住时，只保留能点到的那一个。
   * 这样 10 行数据不会因为 el-table 的 fixed 固定列被识别成 20 项。
   */
  function pruneCoveredDuplicates(nodes) {
    if (!nodes || nodes.length < 2) return nodes || [];
    const kept = [];
    const info = new Map();
    for (let i = 0; i < nodes.length; i++) {
      const n = nodes[i];
      const r = n.getBoundingClientRect();
      if (r.width < 2 || r.height < 2) continue;
      const t = textOf(n).slice(0, 60);
      let dup = -1;
      for (let j = 0; j < kept.length; j++) {
        const ki = info.get(kept[j]);
        if (ki.t !== t) continue;
        if (overlapRatio(r, ki.r) < 0.6) continue;
        dup = j;
        break;
      }
      const h = hitSelf(n);
      if (dup < 0) { kept.push(n); info.set(n, { r: r, t: t, h: h }); continue; }
      const prev = kept[dup];
      const hPrev = info.get(prev).h;
      if ((h === true && hPrev !== true) || (h === null && hPrev === null)) {
        info.delete(prev);
        kept[dup] = n;
        info.set(n, { r: r, t: t, h: h });
      }
    }
    if (kept.length === nodes.length) return nodes;
    return nodes.filter(n => kept.indexOf(n) >= 0);
  }
  function resolveNodes(sel) {
    if (!sel) return [];
    try {
      if (sel.startsWith('//') || sel.startsWith('(//')) {
        const snap = document.evaluate(sel, document, null, XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null);
        const out = [];
        for (let i = 0; i < snap.snapshotLength; i++) {
          const n = snap.snapshotItem(i);
          if (n && n.nodeType === 1) out.push(n);
        }
        return out;
      }
      return Array.from(document.querySelectorAll(sel));
    } catch (e) { return []; }
  }
  /**
   * 多列瀑布流（如抖音「多列」搜索结果、小红书瀑布流）在 DOM 中按列容器竖向分组：
   * 第 1 列的第 4 张离线卡片在 DOM 顺序中排在第 2 列第 1 张首屏卡片之前。
   * 仅当检测到后续节点明显跳回上方（y 回跳超过半张卡片高度）时，按视觉阅读顺序（从上到下、同行从左到右）重排；
   * 普通单列列表、表格、CSS Grid 行优先网格则 100% 保持原 DOM 顺序。
   */
  function sortVisualWaterfall(entries) {
    if (!entries || entries.length < 3) return entries || [];
    let isWaterfall = false;
    for (let i = 1; i < entries.length; i++) {
      const prev = entries[i - 1].r, cur = entries[i].r;
      if (prev.width <= 1 || prev.height <= 1 || cur.width <= 1 || cur.height <= 1) continue;
      const jumpThreshold = Math.max(28, Math.min(prev.height, cur.height) * 0.45);
      if (cur.top < prev.top - jumpThreshold && Math.abs(cur.left - prev.left) > 24) {
        isWaterfall = true;
        break;
      }
    }
    if (!isWaterfall) return entries;
    return entries.slice().sort((a, b) => {
      const ra = a.r, rb = b.r;
      const band = Math.max(28, Math.min(ra.height || 80, rb.height || 80) * 0.35);
      if (Math.abs(ra.top - rb.top) <= band) {
        if (Math.abs(ra.left - rb.left) > 4) return ra.left - rb.left;
      }
      if (ra.top !== rb.top) return ra.top - rb.top;
      return a.domIdx - b.domIdx;
    });
  }
"""

# 运行时列表扫描：与拾取器共用同一套文本提取与遮挡去重，保证「高亮看到的 == 循环到的 == 点击到的」
_LIST_SCAN_JS = r"""([sel, uidPrefix]) => {
""" + _LIST_COMMON_JS + r"""
  // 清掉上一次扫描残留的 uid，避免不同循环步骤/不同选择器在同一 DOM 上「共用」同一批锚点
  document.querySelectorAll('[data-af-uid]').forEach(n => { try { n.removeAttribute('data-af-uid'); } catch (e) {} });
  const all = resolveNodes(sel);
  const keptSet = new Set(pruneCoveredDuplicates(all));
  const rawEntries = [];
  for (let i = 0; i < all.length; i++) {
    const node = all[i];
    if (!node || node.nodeType !== 1 || !keptSet.has(node)) continue;
    rawEntries.push({ node: node, domIdx: i, r: node.getBoundingClientRect() });
  }
  const ordered = sortVisualWaterfall(rawEntries);
  const occ = new Map();
  const items = [];
  let idx = 0;
  for (let k = 0; k < ordered.length; k++) {
    const node = ordered[k].node;
    const i = ordered[k].domIdx;
    const r = ordered[k].r;
    const uid = uidPrefix + '_' + idx;
    try { node.setAttribute('data-af-uid', uid); } catch (e) {}
    const txt = textOf(node);
    const a = node.tagName === 'A' ? node : node.querySelector('a[href]');
    const href = a ? (a.getAttribute('href') || '') : '';
    const did = node.getAttribute('data-aweme-id') || node.getAttribute('data-item-id')
      || node.getAttribute('data-id') || node.getAttribute('data-key')
      || node.getAttribute('data-vid') || node.getAttribute('data-cid')
      || node.id || '';
    let mediaHint = '';
    if (!did && !href && !txt) {
      const m = node.querySelector('img[src],video[poster]');
      if (m) mediaHint = (m.getAttribute('poster') || m.getAttribute('src') || '').slice(-64);
    }
    const attrs = {};
    if (node.attributes) {
      for (const at of Array.from(node.attributes)) {
        const nm = at.name;
        if (nm === 'data-af-uid' || nm === 'class' || nm === 'style') continue;
        if (nm.startsWith('data-') || ['id','title','role','aria-label','href','name','type','value'].indexOf(nm) >= 0) {
          attrs[nm] = (at.value || '').slice(0, 120);
        }
      }
    }
    const base = [did, href, txt.slice(0, 90), mediaHint].filter(Boolean).join('|');
    let fp;
    if (!base) {
      fp = 'uid:' + uid;
    } else {
      const c = (occ.get(base) || 0) + 1;
      occ.set(base, c);
      fp = base + '#' + c;
    }
    items.push({
      index: idx,
      dom_index: i,
      uid: uid,
      text: txt.slice(0, 180),
      href: href.slice(0, 180),
      did: did.slice(0, 80),
      attrs: attrs,
      tag: node.tagName.toLowerCase(),
      visible: r.width > 1 && r.height > 1,
      top: Math.round(r.top),
      left: Math.round(r.left),
      width: Math.round(r.width),
      height: Math.round(r.height),
      fingerprint: fp,
    });
    idx += 1;
  }
  return { items: items };
}"""

# Single-click list picker: hovering ANY element live-highlights ALL items that the derived selector
# matches (i.e. exactly what the loop will iterate), ↑/↓ (or W/S) adjusts the item level, click confirms.
# payload = { mode: 'items' | 'inner', selector: '<已保存的循环项选择器，inner 模式用>' }
LIST_PICKER_JS = r"""
(payload) => new Promise((resolve) => {
""" + _LIST_COMMON_JS + r"""
  const opt = payload || {};
  const mode = opt.mode === 'inner' ? 'inner' : 'items';
  const baseSelector = String(opt.selector || '').trim();
  const old = document.getElementById('__af_list_pick__');
  if (old) old.remove();

  const root = document.createElement('div');
  root.id = '__af_list_pick__';
  root.style.cssText = 'position:fixed;inset:0;pointer-events:none;z-index:2147483647;';
  document.documentElement.appendChild(root);

  const layer = document.createElement('div');
  root.appendChild(layer);

  const hoverBox = document.createElement('div');
  hoverBox.style.cssText = 'position:fixed;pointer-events:none;border:2px solid #2563eb;background:rgba(37,99,235,0.10);border-radius:6px;';
  root.appendChild(hoverBox);

  const badge = document.createElement('div');
  badge.style.cssText = 'position:fixed;left:50%;top:12px;transform:translateX(-50%);pointer-events:none;background:#0f172a;color:#ffffff;font:13px/1.5 system-ui,sans-serif;padding:8px 18px;border-radius:999px;border:1px solid #3b82f6;box-shadow:0 8px 24px rgba(15,23,42,0.35);white-space:nowrap;';
  root.appendChild(badge);

  const BAD_CLS = /(active|selected|hover|focus|open|checked|current|disabled|is-|has-|ng-|jsx-|css-[a-z0-9]{5,}|sc-[a-zA-Z0-9]{5,}|svelte-[a-z0-9]+|emotion-)/i;

  function cleanClasses(el) {
    if (!el || !el.classList) return [];
    return Array.from(el.classList).filter(c => c && c.length <= 40 && !/^\d/.test(c) && !BAD_CLS.test(c) && !/[:\[\]\/]/.test(c));
  }
  function clsSig(el) { return cleanClasses(el).slice(0, 3).sort().join('.'); }
  function itemSel(el) {
    const cls = cleanClasses(el).slice(0, 2);
    return el.tagName.toLowerCase() + (cls.length ? '.' + cls.map(c => CSS.escape(c)).join('.') : '');
  }
  function stableSel(el) {
    if (!el || el.nodeType !== 1) return '';
    if (el.id && !/^\d/.test(el.id)) return '#' + CSS.escape(el.id);
    const cls = cleanClasses(el).slice(0, 2);
    if (cls.length) return el.tagName.toLowerCase() + '.' + cls.map(c => CSS.escape(c)).join('.');
    return el.tagName.toLowerCase();
  }
  /** 从 base 到 el 的最短相对选择器（用于「循环项内再点某个子元素」，如表格行里的按钮） */
  function relSel(el, base) {
    let cur = el;
    const parts = [];
    let guard = 0;
    while (cur && cur !== base && cur.nodeType === 1 && guard < 12) {
      const cls = cleanClasses(cur).slice(0, 2);
      parts.unshift(cur.tagName.toLowerCase() + (cls.length ? '.' + cls.map(c => CSS.escape(c)).join('.') : ''));
      cur = cur.parentElement;
      guard += 1;
    }
    return cur === base ? parts.join(' > ') : '';
  }
  function similarSiblings(el) {
    const p = el.parentElement;
    if (!p) return [];
    const sig = clsSig(el);
    const direct = Array.from(p.children).filter(c => c.tagName === el.tagName && (sig === '' || clsSig(c) === sig));
    // 多列瀑布流兼容：若父容器本身是并排瀑布流列（兄弟列同标签同签名），把相邻列中的同签名子卡片一并计入预期集合
    const gp = p.parentElement;
    if (gp) {
      const pSig = clsSig(p);
      const cols = Array.from(gp.children).filter(col => col.tagName === p.tagName && (pSig === '' || clsSig(col) === pSig));
      if (cols.length >= 2 && cols.length <= 12) {
        const across = [];
        cols.forEach(col => {
          Array.from(col.children).forEach(c => {
            if (c.tagName === el.tagName && (sig === '' || clsSig(c) === sig)) across.push(c);
          });
        });
        if (across.length > direct.length) return across;
      }
    }
    return direct;
  }
  function sigOf(el) { return el.tagName + '|' + clsSig(el); }
  function anchorsOf(el) {
    const out = [];
    let cur = el.parentElement;
    let guard = 0;
    while (cur && cur.nodeType === 1 && cur !== document.body && cur !== document.documentElement && guard < 3) {
      out.push(cur);
      cur = cur.parentElement;
      guard += 1;
    }
    return out;
  }
  /**
   * 所见即所得：鼠标停在按钮文字上时，真正要循环/点击的是按钮本身，而不是里面那个 <span>。
   * 只有当可交互祖先的面积不比悬停元素大太多（≤8 倍）时才上提，避免「卡片整块链接」把范围放大。
   */
  function effectiveHover(el) {
    const SEL = 'button,a[href],[role=button],[role=link],[role=menuitem],[role=tab],summary,label,input,select,textarea';
    const r0 = el.getBoundingClientRect();
    const a0 = Math.max(1, r0.width * r0.height);
    let cur = el.parentElement;
    let guard = 0;
    while (cur && cur.nodeType === 1 && guard < 3) {
      let m = false;
      try { m = cur.matches(SEL); } catch (e) { m = false; }
      if (m) {
        const r = cur.getBoundingClientRect();
        const a = Math.max(1, r.width * r.height);
        if (a <= a0 * 8) return cur;
      }
      cur = cur.parentElement;
      guard += 1;
    }
    return el;
  }
  function deriveCandidates(hovered) {
    const chain = [];
    let cur = hovered;
    let guard = 0;
    while (cur && cur.nodeType === 1 && cur !== document.body && cur !== document.documentElement && guard < 10) {
      chain.push(cur);
      cur = cur.parentElement;
      guard += 1;
    }
    const out = [];
    chain.forEach((el, level) => {
      const sibs = similarSiblings(el);
      const mySig = sigOf(el);
      const anchors = anchorsOf(el);
      const cands = [];
      for (let d = 0; d < anchors.length; d++) {
        const path = relSel(el, anchors[d]);
        if (!path) continue;
        cands.push({ selector: stableSel(anchors[d]) + ' > ' + path, depth: d + 1 });
      }
      cands.push({ selector: itemSel(el), depth: 0 });
      const evaluated = [];
      for (const c of cands) {
        let nodes = [];
        try { nodes = Array.from(document.querySelectorAll(c.selector)); } catch (e) { continue; }
        if (nodes.indexOf(el) < 0) continue;
        let foreign = 0;
        for (const n of nodes) { if (sigOf(n) !== mySig) foreign += 1; }
        evaluated.push({
          selector: c.selector,
          nodes: nodes,
          depth: c.depth,
          foreign: foreign,
          exact: nodes.length === sibs.length && sibs.length >= 2,
        });
      }
      if (!evaluated.length) return;
      const clean = evaluated.filter(c => c.foreign === 0 && c.nodes.length >= 2);
      const pool = clean.length ? clean : evaluated;
      let maxN = 0;
      pool.forEach(c => { if (c.nodes.length > maxN) maxN = c.nodes.length; });
      const band = pool.filter(c => c.nodes.length >= Math.max(2, Math.ceil(maxN * 0.6)));
      const use = band.length ? band : pool;
      // 命中数越少越精确（不会把别的列/别的表里的同类按钮一起捞进来），同样多时取更具体（路径更长）的那条
      use.forEach(c => { c.score = (c.exact ? 0 : 100) + c.nodes.length + c.foreign * 5 - c.depth * 0.5; });
      use.sort((a, b) => a.score - b.score);
      const best = use[0];
      let nodes = pruneCoveredDuplicates(best.nodes);
      if (nodes.indexOf(el) < 0) nodes = best.nodes;
      nodes = sortVisualWaterfall(nodes.map((n, di) => ({ node: n, domIdx: di, r: n.getBoundingClientRect() }))).map(x => x.node);
      const r = el.getBoundingClientRect();
      out.push({ level: level, el: el, selector: best.selector, nodes: nodes, siblingCount: sibs.length, area: r.width * r.height });
    });
    return out;
  }
  function fieldsOf(n, idx) {
    const a = n.tagName === 'A' ? n : n.querySelector('a[href]');
    const attrs = {};
    if (n.attributes) {
      for (const at of Array.from(n.attributes)) {
        const nm = at.name;
        if (nm === 'data-af-uid' || nm === 'class' || nm === 'style') continue;
        if (nm.startsWith('data-') || ['id','title','role','aria-label','href','name','type','value'].indexOf(nm) >= 0) {
          attrs[nm] = (at.value || '').slice(0, 120);
        }
      }
    }
    return {
      index: idx,
      text: textOf(n).slice(0, 180),
      href: a ? (a.getAttribute('href') || '').slice(0, 180) : '',
      did: (n.getAttribute('data-id') || n.getAttribute('data-key') || n.id || '').slice(0, 80),
      attrs: attrs,
    };
  }

  let candidates = [];
  let levelIdx = 0;
  let lastHover = null;
  let hoveredEl = null;
  let finishing = false;
  let rafPending = false;
  // inner 模式：已保存的循环项 + 项内点击目标
  let itemNodes = [];
  let innerChain = [];
  let innerIdx = 0;
  let innerItem = null;

  function textStats(nodes) {
    let txt = 0;
    let areaSum = 0;
    nodes.forEach(n => {
      if (textOf(n)) txt += 1;
      const r = n.getBoundingClientRect();
      areaSum += Math.max(0, r.width) * Math.max(0, r.height);
    });
    return { texty: txt, ratio: nodes.length ? txt / nodes.length : 0, avgArea: nodes.length ? areaSum / nodes.length : 0 };
  }

  /**
   * 所见即所得：默认就循环「鼠标悬停的那个元素」这一层（高亮什么就循环什么、就点什么）；
   * 只有当这一层不足 2 项时，才往上找第一个能构成列表的层级。↑/↓ 仍可手动换层。
   */
  function pickDefaultLevel(cands) {
    for (let i = 0; i < cands.length; i++) {
      if (cands[i].nodes.length >= 2) return i;
    }
    return 0;
  }

  function setHoverBox(r) {
    hoverBox.style.left = r.left + 'px';
    hoverBox.style.top = r.top + 'px';
    hoverBox.style.width = r.width + 'px';
    hoverBox.style.height = r.height + 'px';
  }

  function nearestItem(el) {
    let cur = el;
    let guard = 0;
    while (cur && cur.nodeType === 1 && guard < 30) {
      if (itemNodes.indexOf(cur) >= 0) return cur;
      cur = cur.parentElement;
      guard += 1;
    }
    return null;
  }

  function buildInnerChain(el, item) {
    const chain = [];
    let cur = el;
    let guard = 0;
    while (cur && cur.nodeType === 1 && guard < 12) {
      chain.push(cur);
      if (cur === item) break;
      cur = cur.parentElement;
      guard += 1;
    }
    return chain;
  }

  function innerTargets(sel) {
    const out = [];
    itemNodes.forEach(n => {
      let t = null;
      if (!sel) t = n;
      else { try { t = n.querySelector(sel); } catch (e) { t = null; } }
      if (t) out.push(t);
    });
    return out;
  }

  function paintInner() {
    layer.innerHTML = '';
    itemNodes.forEach((n, idx) => {
      const r = n.getBoundingClientRect();
      if (r.width < 2 || r.height < 2) return;
      const b = document.createElement('div');
      b.style.cssText = 'position:fixed;pointer-events:none;border:1px dashed #94a3b8;background:rgba(148,163,184,0.05);border-radius:6px;';
      b.style.left = r.left + 'px';
      b.style.top = r.top + 'px';
      b.style.width = r.width + 'px';
      b.style.height = r.height + 'px';
      const tag = document.createElement('span');
      tag.style.cssText = 'position:absolute;top:-1px;left:-1px;background:#64748b;color:#fff;font:bold 10px monospace;padding:1px 5px;border-radius:4px 0 4px 0;';
      tag.textContent = '项#' + (idx + 1);
      b.appendChild(tag);
      layer.appendChild(b);
    });
    const c = innerChain[innerIdx];
    if (!c || !innerItem) {
      badge.textContent = '选择点击目标：把鼠标移到任意一个循环项内部要点击的元素上（绿色 = 每一项里将被点击的元素 · Esc 取消）';
      return;
    }
    const sel = relSel(c, innerItem);
    const targets = innerTargets(sel);
    targets.forEach(t => {
      const r = t.getBoundingClientRect();
      if (r.width < 2 || r.height < 2) return;
      const b = document.createElement('div');
      b.style.cssText = 'position:fixed;pointer-events:none;border:2px solid #16a34a;background:rgba(22,163,74,0.20);border-radius:6px;';
      b.style.left = r.left + 'px';
      b.style.top = r.top + 'px';
      b.style.width = r.width + 'px';
      b.style.height = r.height + 'px';
      layer.appendChild(b);
    });
    const missing = itemNodes.length - targets.length;
    const label = textOf(c).slice(0, 16) || c.tagName.toLowerCase();
    badge.textContent = '点击目标「' + label + '」· ' + targets.length + '/' + itemNodes.length + ' 项命中'
      + (missing > 0 ? ' · ⚠ 有 ' + missing + ' 项里没有这个元素' : '')
      + ' · ↑/↓ 换层级 · 左键确认 · Esc 取消';
  }

  function paint() {
    layer.innerHTML = '';
    if (mode === 'inner') { paintInner(); return; }
    const c = candidates[levelIdx];
    if (!c) {
      badge.textContent = '循环列表拾取：把鼠标移到任意一张卡片上，绿色高亮 = 将被循环的全部元素（Esc 取消）';
      return;
    }
    let drawn = 0;
    c.nodes.forEach((n, idx) => {
      const r = n.getBoundingClientRect();
      if (r.width < 2 || r.height < 2) return;
      drawn += 1;
      const b = document.createElement('div');
      b.style.cssText = 'position:fixed;pointer-events:none;border:2px solid #16a34a;background:rgba(22,163,74,0.14);border-radius:6px;';
      b.style.left = r.left + 'px';
      b.style.top = r.top + 'px';
      b.style.width = r.width + 'px';
      b.style.height = r.height + 'px';
      const tag = document.createElement('span');
      tag.style.cssText = 'position:absolute;top:-1px;left:-1px;background:#16a34a;color:#fff;font:bold 10px monospace;padding:1px 5px;border-radius:4px 0 4px 0;';
      tag.textContent = '#' + (idx + 1);
      b.appendChild(tag);
      layer.appendChild(b);
    });
    const sample = textOf(c.el).slice(0, 26);
    const st = textStats(c.nodes);
    const emptyHint = st.texty < drawn ? ' · ⚠ 其中 ' + (drawn - st.texty) + ' 项无文本' : '';
    const clickHint = (hoveredEl && hoveredEl !== c.el) ? ' · 点击目标「' + (textOf(hoveredEl).slice(0, 12) || hoveredEl.tagName.toLowerCase()) + '」' : '';
    badge.textContent = '将循环 ' + drawn + ' 项 · 层级 ' + (levelIdx + 1) + '/' + candidates.length
      + '（↑/↓ 调整 · 绿色 = 命中）' + (sample ? ' · 「' + sample + '」' : '') + clickHint + emptyHint + ' · 左键确认 · Esc 取消';
  }

  function onMove(e) {
    if (finishing || rafPending) return;
    const el = document.elementFromPoint(e.clientX, e.clientY);
    if (!el || root.contains(el)) return;
    if (el === lastHover) return;
    lastHover = el;
    rafPending = true;
    requestAnimationFrame(() => {
      rafPending = false;
      if (finishing) return;
      const target = effectiveHover(el);
      if (mode === 'inner') {
        const item = nearestItem(target);
        if (!item) { innerChain = []; innerItem = null; paint(); return; }
        innerItem = item;
        innerChain = buildInnerChain(target, item);
        innerIdx = 0;
        setHoverBox(target.getBoundingClientRect());
        paint();
        return;
      }
      hoveredEl = target;
      candidates = deriveCandidates(target);
      levelIdx = pickDefaultLevel(candidates);
      setHoverBox(target.getBoundingClientRect());
      paint();
    });
  }

  function onClick(e) {
    if (finishing) return;
    e.preventDefault();
    e.stopPropagation();
    if (mode === 'inner') {
      const c = innerChain[innerIdx];
      if (!c || !innerItem) return;
      finishing = true;
      const sel = relSel(c, innerItem);
      const targets = innerTargets(sel);
      const samples = targets.slice(0, 6).map(t => textOf(t).slice(0, 48));
      badge.style.background = '#15803d';
      badge.style.borderColor = '#86efac';
      badge.textContent = '✓ 已确认点击目标（' + targets.length + '/' + itemNodes.length + ' 项命中），正在返回设置...';
      setTimeout(() => {
        cleanup();
        resolve({
          cancelled: false,
          mode: 'inner',
          selector: baseSelector,
          count: itemNodes.length,
          inner_selector: sel,
          inner_count: targets.length,
          missing_count: itemNodes.length - targets.length,
          sample_texts: samples,
          items: [],
          url: location.href,
          title: document.title,
        });
      }, 500);
      return;
    }
    const c = candidates[levelIdx];
    if (!c) return;
    finishing = true;
    const nodes = c.nodes;
    const items = nodes.slice(0, 12).map((n, i) => fieldsOf(n, i));
    const samples = items.slice(0, 6).map(it => it.text.slice(0, 48));
    const emptyCount = nodes.filter(n => !textOf(n)).length;
    // 点击目标 = 鼠标悬停的那个元素（自动获取，不需要用户手写选择器）
    const innerSel = hoveredEl ? relSel(hoveredEl, c.el) : '';
    let innerCount = nodes.length;
    if (innerSel) {
      innerCount = 0;
      nodes.forEach(n => { try { if (n.querySelector(innerSel)) innerCount += 1; } catch (e) {} });
    }
    const r = c.el.getBoundingClientRect();
    badge.style.background = '#15803d';
    badge.style.borderColor = '#86efac';
    badge.textContent = '✓ 已确认循环 ' + nodes.length + ' 项，正在返回设置...';
    setTimeout(() => {
      cleanup();
      resolve({
        cancelled: false,
        mode: 'items',
        selector: c.selector,
        count: nodes.length,
        empty_count: emptyCount,
        inner_selector: innerSel,
        inner_count: innerCount,
        sample_texts: samples,
        items: items,
        url: location.href,
        title: document.title,
        item_rect: { left: Math.round(r.left), top: Math.round(r.top), width: Math.round(r.width), height: Math.round(r.height) },
      });
    }, 600);
  }

  function onKey(e) {
    if (finishing) return;
    if (e.key === 'Escape') {
      e.preventDefault();
      cleanup();
      resolve({ cancelled: true });
      return;
    }
    const up = e.key === 'ArrowUp' || e.key === 'w' || e.key === 'W';
    const down = e.key === 'ArrowDown' || e.key === 's' || e.key === 'S';
    if (!up && !down) return;
    e.preventDefault();
    if (mode === 'inner') {
      if (up && innerIdx < innerChain.length - 1) { innerIdx += 1; paint(); }
      if (down && innerIdx > 0) { innerIdx -= 1; paint(); }
      return;
    }
    if (up && levelIdx < candidates.length - 1) { levelIdx += 1; paint(); }
    if (down && levelIdx > 0) { levelIdx -= 1; paint(); }
  }

  function cleanup() {
    document.removeEventListener('mousemove', onMove, true);
    document.removeEventListener('click', onClick, true);
    document.removeEventListener('keydown', onKey, true);
    root.remove();
  }

  if (mode === 'inner') {
    itemNodes = pruneCoveredDuplicates(resolveNodes(baseSelector));
    if (!itemNodes.length) {
      badge.style.borderColor = '#ef4444';
      badge.textContent = '⚠ 当前列表项选择器没有匹配到任何元素，请先完成「选择元素」（Esc 取消）';
    }
    paint();
  } else {
    badge.textContent = '循环列表拾取：把鼠标移到任意一张卡片上，绿色高亮 = 将被循环的全部元素（Esc 取消）';
  }
  document.addEventListener('mousemove', onMove, true);
  document.addEventListener('click', onClick, true);
  document.addEventListener('keydown', onKey, true);
})
"""


# Draws pass / filtered-out marks over live list items (used by the config-time preview).
LIST_HIGHLIGHT_JS = r"""
(payload) => {
  const old = document.getElementById('__af_list_hl__');
  if (old) old.remove();
  if (!payload || !payload.marks || !payload.marks.length) return { drawn: 0, pass: 0, fail: 0 };

  const root = document.createElement('div');
  root.id = '__af_list_hl__';
  root.style.cssText = 'position:fixed;inset:0;pointer-events:none;z-index:2147483647;';
  document.documentElement.appendChild(root);

  let pass = 0;
  let fail = 0;
  let drawn = 0;
  payload.marks.forEach((m, i) => {
    let el = null;
    if (m.uid) { try { el = document.querySelector('[data-af-uid="' + m.uid + '"]'); } catch (e) { el = null; } }
    if (!el && m.selector) {
      try { el = document.querySelectorAll(m.selector)[m.index || 0]; } catch (e) { el = null; }
    }
    if (!el) return;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return;
    const ok = !!m.pass;
    if (ok) pass += 1; else fail += 1;
    drawn += 1;
    const b = document.createElement('div');
    b.style.cssText = 'position:fixed;pointer-events:none;border:2px solid ' + (ok ? '#16a34a' : '#94a3b8')
      + ';background:' + (ok ? 'rgba(22,163,74,0.14)' : 'rgba(148,163,184,0.18)') + ';border-radius:6px;';
    b.style.left = r.left + 'px';
    b.style.top = r.top + 'px';
    b.style.width = r.width + 'px';
    b.style.height = r.height + 'px';
    const tag = document.createElement('span');
    tag.style.cssText = 'position:absolute;top:-1px;left:-1px;background:' + (ok ? '#16a34a' : '#64748b')
      + ';color:#fff;font:bold 10px monospace;padding:1px 5px;border-radius:4px 0 4px 0;';
    tag.textContent = (ok ? '✓ #' : '✕ #') + (i + 1);
    b.appendChild(tag);
    root.appendChild(b);
  });

  const badge = document.createElement('div');
  badge.style.cssText = 'position:fixed;left:50%;top:12px;transform:translateX(-50%);pointer-events:none;background:#0f172a;color:#fff;font:13px/1.5 system-ui,sans-serif;padding:8px 18px;border-radius:999px;border:1px solid #3b82f6;box-shadow:0 8px 24px rgba(15,23,42,0.35);white-space:nowrap;';
  badge.textContent = '循环预览：命中 ' + pass + ' 项' + (fail ? ' · 过滤掉 ' + fail + ' 项' : '') + '（绿色 = 进入循环）';
  root.appendChild(badge);

  const ttl = Math.max(1500, Number(payload.duration_ms || 6000));
  setTimeout(() => { try { root.remove(); } catch (e) {} }, ttl);
  return { drawn: drawn, pass: pass, fail: fail };
}
"""
