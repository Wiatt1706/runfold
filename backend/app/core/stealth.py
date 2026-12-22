"""
拟人化操控 + 浏览器指纹加固。

一切以「站点真正会采集的信号」为准，不做无意义的随机化：

行为层（human_level）针对的是真实可采集的判定点：
  - isTrusted：合成事件 → 严格档禁用 DOM 派发
  - 轨迹瞬移：从上次落点沿贝塞尔移动，而非 (0,0) 直接跳到目标
  - 零停留点击：mousedown 前是否先 hover 过目标（真人必先移入）
  - 落点正中：机械点击永远落在元素几何中心 → 改到元素内部随机点
  - 按键节奏：fill() 不产生 keydown/beforeinput 序列 → 严格档改走真实键入
轨迹抖动、悬停时长只作为「让上面几条成立」的必要条件，不额外堆料。

指纹层（stealth_level）针对静态环境判定：
  - navigator.webdriver / window.chrome / plugins / languages / permissions
  - WebGL 软件渲染串（仅当真的是 SwiftShader 才替换，真实 GPU 不动，避免自相矛盾）
  - Playwright / CDP 注入残留（__playwright、cdc_*）
  - Function.prototype.toString 原生性（被改写的函数必须仍显示 [native code]）

不做的（避免制造新的矛盾指纹）：UA/时区/语言/分辨率统一伪装、电池/网络信息伪造、Canvas 噪声。
真实可信度最高的做法仍是 web_connect 的 CDP 模式：直接操作本机真实 Chrome。
"""

from __future__ import annotations

import math
import random
import time
from typing import Any, Optional

# ---- 拟人行为画像 -------------------------------------------------------------
# max_steps 是「长距离移动」的上限；实际步数按距离自适应，短距离不会白白多打协议调用。

HUMAN_PROFILES: dict[str, dict[str, Any]] = {
    # 关闭：坐标直点。只适合内网/自建系统，公开站点容易被轨迹模型直接标记
    "off": {
        "enabled": False,
        "max_steps": 1,
        "jitter_px": 0,
        "margin": 0.0,
        "hover_dwell_ms": (0, 0),
        "hold_ms": (0, 0),
        "between_clicks_ms": (0, 0),
        "settle_pause": False,
        "type_chunk": 0,
        "type_jitter": 0.0,
    },
    # 低：只保证「有轨迹、有停留」，最省时间
    "low": {
        "enabled": True,
        "max_steps": 5,
        "jitter_px": 1,
        "margin": 0.18,
        "hover_dwell_ms": (30, 90),
        "hold_ms": (28, 55),
        "between_clicks_ms": (50, 90),
        "settle_pause": False,
        "type_chunk": 4,
        "type_jitter": 0.2,
    },
    # 中：默认。补齐 mousedown 前的 hover、非正中落点、非固定按下时长
    "medium": {
        "enabled": True,
        "max_steps": 10,
        "jitter_px": 2,
        "margin": 0.26,
        "hover_dwell_ms": (100, 220),
        "hold_ms": (38, 80),
        "between_clicks_ms": (60, 110),
        "settle_pause": True,
        "type_chunk": 2,
        "type_jitter": 0.4,
    },
    # 高：风控较强站点。更长的悬停与键入节奏，代价是每步慢一点
    "high": {
        "enabled": True,
        "max_steps": 16,
        "jitter_px": 3,
        "margin": 0.3,
        "hover_dwell_ms": (180, 420),
        "hold_ms": (50, 110),
        "between_clicks_ms": (80, 160),
        "settle_pause": True,
        "type_chunk": 1,
        "type_jitter": 0.55,
    },
}

LEVELS = ("off", "low", "medium", "high")
# balanced = 普通站点；strict = 风控站点（禁用未受信事件、键入优先）
STEALTH_LEVELS = ("off", "balanced", "strict")


def normalize_human_level(level: Optional[str], human_like: bool = True, mouse_speed: float = 1.0) -> str:
    """兼容旧字段：没有 human_level 时，用 human_like / mouse_speed 推导一个等效档位。"""
    raw = str(level or "").strip().lower()
    if raw in LEVELS:
        return raw
    if not human_like or mouse_speed <= 0:
        return "off"
    if mouse_speed >= 1.6:
        return "low"
    if mouse_speed <= 0.7:
        return "high"
    return "medium"


def normalize_stealth_level(level: Optional[str]) -> str:
    raw = str(level or "").strip().lower()
    return raw if raw in STEALTH_LEVELS else "balanced"


def profile_for(level: str) -> dict[str, Any]:
    return HUMAN_PROFILES.get(normalize_human_level(level), HUMAN_PROFILES["medium"])


# ---- 指纹加固 ----------------------------------------------------------------

# 只在「页面缺证据」时补齐，不覆盖真实的浏览器特征，避免与真实 Chrome 产生矛盾指纹。
STEALTH_INIT_JS = r"""
(() => {
  const w = window;
  try {
    if (Object.prototype.hasOwnProperty.call(w, '__af_stealth__')) return;
    Object.defineProperty(w, '__af_stealth__', { value: 1, enumerable: false, configurable: false });
  } catch (e) { return; }

  // 仅在确实需要修补环境缺口时才按需安装 Function.prototype.toString 掩码，
  // 真实 Chrome CDP 模式下尽量保持原生原型链零改动，避免多此一举留下 Proxy 痕迹
  const nativeText = Function.prototype.toString;
  const fakeText = new WeakMap();
  let toStringPatched = false;
  const ensureToStringMask = () => {
    if (toStringPatched) return;
    toStringPatched = true;
    try {
      const proxy = new Proxy(nativeText, {
        apply(target, self, args) {
          if (fakeText.has(self)) return fakeText.get(self);
          return Reflect.apply(target, self, args);
        }
      });
      fakeText.set(proxy, 'function toString() { [native code] }');
      Function.prototype.toString = proxy;
    } catch (e) {}
  };
  const mask = (fn, name) => {
    ensureToStringMask();
    try { fakeText.set(fn, 'function ' + (name || fn.name || '') + '() { [native code] }'); } catch (e) {}
    return fn;
  };

  const define = (obj, key, getter) => {
    try {
      const desc = Object.getOwnPropertyDescriptor(obj, key);
      Object.defineProperty(obj, key, { get: mask(getter, 'get ' + key), configurable: true, enumerable: !desc || desc.enumerable });
    } catch (e) {}
  };

  let needsHardening = false;

  // 1. navigator.webdriver：最直接的自动化标志
  try {
    if (navigator.webdriver) {
      needsHardening = true;
      define(Navigator.prototype, 'webdriver', function () { return false; });
    }
  } catch (e) {}

  // 2. 语言 / 平台 / 并发：headless 常见缺口
  try {
    if (!navigator.languages || !navigator.languages.length) {
      needsHardening = true;
      define(Navigator.prototype, 'languages', function () { return ['zh-CN', 'zh', 'en']; });
    }
    if (navigator.hardwareConcurrency === undefined || navigator.hardwareConcurrency <= 0) {
      needsHardening = true;
      define(Navigator.prototype, 'hardwareConcurrency', function () { return 8; });
    }
    if (navigator.deviceMemory === undefined) {
      needsHardening = true;
      define(Navigator.prototype, 'deviceMemory', function () { return 8; });
    }
  } catch (e) {}

  // 3. 插件列表：无头浏览器为空数组，是最常见的判定点之一
  try {
    if (!navigator.plugins || navigator.plugins.length === 0) {
      needsHardening = true;
      const names = ['PDF Viewer', 'Chrome PDF Viewer', 'Chromium PDF Viewer'];
      const plugins = names.map((n) => ({ name: n, filename: 'internal-pdf-viewer', description: 'Portable Document Format', length: 1 }));
      const arr = {
        length: plugins.length,
        item: (i) => plugins[i] || null,
        namedItem: (n) => plugins.find((p) => p.name === n) || null,
        refresh: () => undefined,
      };
      plugins.forEach((p, i) => { arr[i] = p; });
      define(Navigator.prototype, 'plugins', function () { return arr; });
      const mimes = [{ type: 'application/pdf', suffixes: 'pdf', description: 'Portable Document Format', enabledPlugin: plugins[0] }];
      const mimeArr = { length: 1, item: (i) => mimes[i] || null, namedItem: (n) => mimes.find((m) => m.type === n) || null, refresh: () => undefined, 0: mimes[0] };
      define(Navigator.prototype, 'mimeTypes', function () { return mimeArr; });
    }
  } catch (e) {}

  // 4. window.chrome：真实 Chrome 一定存在，Playwright 打包版可能缺失
  try {
    if (!w.chrome) {
      needsHardening = true;
      w.chrome = {
        app: { isInstalled: false, InstallState: { DISABLED: 'disabled', INSTALLED: 'installed', NOT_INSTALLED: 'not_installed' }, RunningState: { CANNOT_RUN: 'cannot_run', READY_TO_RUN: 'ready_to_run', RUNNING: 'running' } },
        runtime: { OnInstalledReason: { CHROME_UPDATE: 'chrome_update', INSTALL: 'install', SHARED_MODULE_UPDATE: 'shared_module_update', UPDATE: 'update' }, OnRestartRequiredReason: { APP_UPDATE: 'app_update', OS_UPDATE: 'os_update', PERIODIC: 'periodic' }, PlatformArch: { ARM: 'arm', ARM64: 'arm64', X86_32: 'x86-32', X86_64: 'x86-64' }, PlatformOs: { ANDROID: 'android', CROS: 'cros', LINUX: 'linux', MAC: 'mac', OPENBSD: 'openbsd', WIN: 'win' } },
        csi: function () { return {}; },
        loadTimes: function () { return {}; }
      };
    }
  } catch (e) {}

  // 5. WebGL 厂商串：仅在检测到 SwiftShader / llvmpipe 等软件渲染时替换，避免与真实 GPU 产生矛盾指纹
  try {
    const software = /swiftshader|llvmpipe|software|basic render/i;
    const spoof = (proto) => {
      if (!proto) return;
      const orig = proto.getParameter;
      if (!orig || orig.__af_patched__) return;
      const patched = function (p) {
        const v = orig.call(this, p);
        if ((p === 37445 || p === 37446) && typeof v === 'string' && software.test(v)) {
          return p === 37445
            ? 'Google Inc. (Intel)'
            : 'ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0, D3D11)';
        }
        return v;
      };
      patched.__af_patched__ = true;
      mask(patched, 'getParameter');
      try { proto.getParameter = patched; } catch (e) {}
    };
    spoof(w.WebGLRenderingContext && w.WebGLRenderingContext.prototype);
    spoof(w.WebGL2RenderingContext && w.WebGL2RenderingContext.prototype);
  } catch (e) {}

  // 6. 通知权限：仅当确实在自动化/无头环境修补过时对齐 permissions.query，真实 Chrome 不碰原生实现
  try {
    if (needsHardening && navigator.permissions && navigator.permissions.query) {
      const origQuery = navigator.permissions.query.bind(navigator.permissions);
      const patched = function (params) {
        if (params && params.name === 'notifications') {
          return Promise.resolve({ state: Notification.permission, onchange: null });
        }
        return origQuery(params);
      };
      mask(patched, 'query');
      navigator.permissions.query = patched;
    }
  } catch (e) {}

  // 7. 视口与屏幕：headless 下 outerWidth/outerHeight 常为 0
  try {
    if (!w.outerWidth || !w.outerHeight) {
      define(w, 'outerWidth', function () { return w.innerWidth; });
      define(w, 'outerHeight', function () { return w.innerHeight + 85; });
    }
  } catch (e) {}

  // 8. 清掉 Playwright / CDP 注入痕迹（含不可枚举属性）
  try {
    ['__playwright', '__pw_manual', '__PW_inspect', '__puppeteer_evaluation_script__'].forEach((k) => {
      try { delete w[k]; } catch (e) {}
    });
    const keys = new Set([...Object.keys(w), ...Object.getOwnPropertyNames(w)]);
    keys.forEach((k) => {
      if (k.startsWith('cdc_') || k === '__pw_manual' || k === '__PW_inspect' || k === '__playwright') {
        try { delete w[k]; } catch (e) {}
      }
    });
  } catch (e) {}
})();
"""

# 配置期「所见即所得」校验：命中数、可见性、命中测试、遮挡来源
VERIFY_SELECTOR_JS = r"""
([sel, parentSel, parentIndex]) => {
  const paint = (el) => {
    try {
      const r = el.getBoundingClientRect();
      const old = document.getElementById('__af_verify_box__');
      if (old) old.remove();
      const box = document.createElement('div');
      box.id = '__af_verify_box__';
      box.style.cssText = 'position:fixed;pointer-events:none;z-index:2147483647;border:2px solid #22c55e;background:rgba(34,197,94,0.14);border-radius:4px;transition:all 90ms ease;';
      box.style.left = r.left + 'px';
      box.style.top = r.top + 'px';
      box.style.width = r.width + 'px';
      box.style.height = r.height + 'px';
      document.documentElement.appendChild(box);
      setTimeout(() => { try { box.remove(); } catch (e) {} }, 2600);
    } catch (e) {}
  };

  let root = document;
  if (parentSel && parentIndex !== null && parentIndex !== undefined) {
    let proot = null;
    try { proot = document.evaluate(parentSel, document, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue; } catch (e) {}
    if (proot && proot.querySelectorAll) root = proot;
  }

  let list = [];
  try {
    if (sel.trim().startsWith('//') || sel.trim().startsWith('(//')) {
      const snap = document.evaluate(sel, document, null, XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null);
      for (let i = 0; i < snap.snapshotLength; i++) list.push(snap.snapshotItem(i));
    } else {
      list = Array.from(root.querySelectorAll(sel));
    }
  } catch (e) {
    return { ok: false, reason: 'invalid_selector', detail: String(e && e.message || e) };
  }
  if (!list.length) return { ok: false, reason: 'not_found', matched: 0 };

  const el = list[0];
  const rect = el.getBoundingClientRect();
  const cx = rect.left + rect.width / 2;
  const cy = rect.top + rect.height / 2;
  const top = document.elementFromPoint(cx, cy);
  let node = top, reach = false;
  while (node) {
    if (node === el) { reach = true; break; }
    node = node.parentElement || (node.getRootNode && node.getRootNode().host) || null;
  }
  let occluder = '';
  if (!reach) {
    occluder = top ? ((top.tagName || '').toLowerCase() + (top.id ? '#' + top.id : '') + (top.className && typeof top.className === 'string' ? '.' + top.className.trim().split(/\s+/).slice(0, 2).join('.') : '')) : 'nothing';
  }
  const visible = !!(rect.width > 0 && rect.height > 0) && getComputedStyle(el).visibility !== 'hidden';
  if (visible && reach) paint(el);
  return {
    ok: visible && reach,
    matched: list.length,
    visible: visible,
    in_viewport: rect.top < window.innerHeight && rect.bottom > 0 && rect.left < window.innerWidth && rect.right > 0,
    clickable: reach,
    occluder: occluder,
    tag: (el.tagName || '').toLowerCase(),
    text: (el.innerText || el.value || '').trim().slice(0, 80),
    box: { left: Math.round(rect.left), top: Math.round(rect.top), width: Math.round(rect.width), height: Math.round(rect.height) }
  };
}
"""


def apply_stealth(page: Any) -> None:
    """把加固脚本套到「当前已打开」的文档上（CDP 直连时旧标签页拿不到 init script）。"""
    try:
        page.evaluate(STEALTH_INIT_JS)
    except Exception:
        pass


# 环境体检：把风控引擎实际能看到的关键信号摊开，别凭感觉判断"是否安全"
DETECTION_REPORT_JS = r"""
() => {
  const out = { signals: {}, risks: [] };
  const put = (k, v) => { out.signals[k] = v; };
  try { put('webdriver', navigator.webdriver); } catch (e) {}
  try { put('plugins', navigator.plugins ? navigator.plugins.length : -1); } catch (e) {}
  try { put('languages', (navigator.languages || []).join(',')); } catch (e) {}
  try { put('chrome', typeof window.chrome); } catch (e) {}
  try { put('hardwareConcurrency', navigator.hardwareConcurrency); } catch (e) {}
  try { put('deviceMemory', navigator.deviceMemory); } catch (e) {}
  try { put('ua', navigator.userAgent); } catch (e) {}
  try { put('headlessUa', /headless/i.test(navigator.userAgent)); } catch (e) {}
  try { put('outerWindow', [window.outerWidth, window.outerHeight, window.innerWidth, window.innerHeight]); } catch (e) {}
  try { put('notification', Notification.permission); } catch (e) {}
  try {
    const gl = document.createElement('canvas').getContext('webgl');
    const ext = gl && gl.getExtension('WEBGL_debug_renderer_info');
    put('webglRenderer', ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : (gl ? gl.getParameter(gl.RENDERER) : 'none'));
  } catch (e) { put('webglRenderer', 'error'); }
  try {
    put('leakedGlobals', Object.keys(window).filter(k => k.startsWith('__playwright') || k.startsWith('__pw') || k.startsWith('cdc_')).length);
  } catch (e) {}
  try { put('toStringNative', navigator.permissions.query.toString().indexOf('[native code]') >= 0); } catch (e) {}

  const s = out.signals;
  if (s.webdriver) out.risks.push('navigator.webdriver=true（最直接的自动化标记）');
  if (s.headlessUa) out.risks.push('UA 含 HeadlessChrome（无头特征）');
  if (s.plugins === 0) out.risks.push('plugins 为空（无头浏览器典型特征）');
  if (s.chrome === 'undefined') out.risks.push('window.chrome 缺失（非真实 Chrome 环境）');
  if (typeof s.webglRenderer === 'string' && /swiftshader|llvmpipe|software/i.test(s.webglRenderer)) {
    out.risks.push('WebGL 使用软件渲染（SwiftShader/llvmpipe）');
  }
  if (s.leakedGlobals > 0) out.risks.push('存在 Playwright/CDP 全局残留');
  if (s.toStringNative === false) out.risks.push('Function.prototype.toString 已非原生（可能由注入脚本改写后未掩码）');
  if (Array.isArray(s.outerWindow) && (!s.outerWindow[0] || !s.outerWindow[1])) {
    out.risks.push('outerWidth/outerHeight 为 0（无头窗口特征）');
  }
  out.score = Math.max(0, 100 - out.risks.length * 20);
  return out;
}
"""


def detection_report(page: Any) -> dict[str, Any]:
    """返回风控视角下的环境信号与风险项，用于配置期自检。"""
    try:
        res = page.evaluate(DETECTION_REPORT_JS) or {}
    except Exception as e:
        return {"score": 0, "risks": [f"无法读取环境信号：{str(e)[:80]}"], "signals": {}}
    res.setdefault("signals", {})
    res.setdefault("risks", [])
    res["score"] = max(0, 100 - len(res["risks"]) * 20)
    return res


def stealth_launch_args() -> dict[str, Any]:
    """persistent 模式启动参数：减少自动化痕迹，同时保持真实浏览器行为。"""
    return {
        "args": [
            "--disable-blink-features=AutomationControlled",
            "--start-maximized",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-infobars",
            "--disable-dev-shm-usage",
        ],
        "ignore_default_args": ["--enable-automation"],
    }


# ---- 拟人指针 ----------------------------------------------------------------


def point_in_box(box: dict[str, float], margin: float = 0.25) -> tuple[float, float]:
    """在元素内部取一个随机落点，避开边缘 1px 死区和正中心（正中心是自动化特征）。"""
    left, top = float(box["x"]), float(box["y"])
    width, height = float(box["width"]), float(box["height"])
    m = max(0.0, min(0.45, margin))
    x = left + width * random.uniform(m, 1 - m)
    y = top + height * random.uniform(m, 1 - m)
    return round(x, 1), round(y, 1)


def human_move_to(
    page: Any,
    x: float,
    y: float,
    profile: dict[str, Any],
    start: Optional[tuple[float, float]] = None,
) -> tuple[float, float]:
    """贝塞尔轨迹（CDP 真实输入事件）。步数按距离自适应，避免短距离多打无意义的协议调用。"""
    max_steps = int(profile.get("max_steps") or 1)
    if max_steps <= 1:
        page.mouse.move(x, y)
        return x, y

    sx, sy = start if start else (
        x + random.uniform(-80, 80),
        y + random.uniform(-60, 60),
    )
    dx, dy = x - sx, y - sy
    dist = math.hypot(dx, dy)
    if dist < 4:
        page.mouse.move(x, y)
        return x, y

    # 每步约 60~90px 已经足够平滑（真人两次采样也不会更密），远距离才需要更多步
    steps = max(3, min(max_steps, int(dist / 75) + 3))

    nx, ny = -dy / max(1.0, dist), dx / max(1.0, dist)
    arc = min(70.0, dist * random.uniform(0.03, 0.12)) * random.choice([-1, 1])
    c1x = sx + dx * random.uniform(0.20, 0.40) + nx * arc * random.uniform(0.5, 1.1)
    c1y = sy + dy * random.uniform(0.20, 0.40) + ny * arc * random.uniform(0.5, 1.1)
    c2x = sx + dx * random.uniform(0.60, 0.82) + nx * arc * random.uniform(0.2, 0.7)
    c2y = sy + dy * random.uniform(0.60, 0.82) + ny * arc * random.uniform(0.2, 0.7)

    jitter = int(profile.get("jitter_px") or 0)
    for i in range(1, steps + 1):
        u = i / steps
        u = u * u * (3 - 2 * u)  # smoothstep 缓入缓出
        inv = 1.0 - u
        px = (inv ** 3) * sx + 3 * (inv ** 2) * u * c1x + 3 * inv * (u ** 2) * c2x + (u ** 3) * x
        py = (inv ** 3) * sy + 3 * (inv ** 2) * u * c1y + 3 * inv * (u ** 2) * c2y + (u ** 3) * y
        if jitter and i < steps:
            px += random.uniform(-jitter, jitter)
            py += random.uniform(-jitter, jitter)
        page.mouse.move(round(px, 1), round(py, 1))
        time.sleep(random.uniform(0.003, 0.012))
    return x, y


def human_click(
    page: Any,
    box: dict[str, float],
    profile: dict[str, Any],
    button: str = "left",
    clicks: int = 1,
    start: Optional[tuple[float, float]] = None,
    light: bool = False,
    point: Optional[tuple[float, float]] = None,
    before_down: Optional[Any] = None,
) -> dict[str, Any]:
    """
    在元素真实坐标上完成一次拟人点击，返回落点坐标。

    `point`：已做过命中校验的落点（页面坐标）。传入即用该点，保证「校验的点」和「点击的点」一致。
    `light=True` 用于「聚焦输入框」这类前置动作：省掉落点微调与悬停停顿，
    因为真正的行为可信度由随后的键入节奏提供，没必要在此多等。
    `before_down`：按下鼠标前的最后一次命中复检回调，防止鼠标移动途中悬停浮层/下拉菜单收起导致误点底层元素。
    """
    if point:
        x, y = float(point[0]), float(point[1])
    else:
        x, y = point_in_box(box, float(profile.get("margin") or 0.2))
    x, y = human_move_to(page, x, y, profile, start=start)

    if not light and profile.get("settle_pause"):
        # 落点微调：真人不会一次就停在最终位置（同时产生 pointermove 历史）
        x = round(x + random.uniform(-1.5, 1.5), 1)
        y = round(y + random.uniform(-1.5, 1.5), 1)
        page.mouse.move(x, y)
        time.sleep(random.uniform(0.03, 0.08))

    dwell = profile.get("hover_dwell_ms") or (0, 0)
    if not light and dwell[1] > 0:
        time.sleep(random.uniform(dwell[0], dwell[1]) / 1000.0)

    if callable(before_down) and not before_down(x, y):
        raise RuntimeError("target_vanished_before_click")

    hold = profile.get("hold_ms") or (0, 0)
    gap = profile.get("between_clicks_ms") or (0, 0)
    total = max(1, int(clicks or 1))
    for i in range(total):
        page.mouse.down(button=button)
        if hold[1] > 0:
            time.sleep(random.uniform(hold[0], hold[1]) / 1000.0)
        page.mouse.up(button=button)
        if i < total - 1 and gap[1] > 0:
            time.sleep(random.uniform(gap[0], gap[1]) / 1000.0)
    return {"x": x, "y": y}


def probe_element(loc: Any, fx: float, fy: float) -> dict[str, Any]:
    """
    一次往返完成「可见性 + 落点 + 命中测试」，返回结果里带 frame 内坐标与是否主框架。

    之前拆成 bounding_box + evaluate 两次调用，且在 iframe 里坐标系会错位；
    这里统一在元素所在 frame 内计算，主框架情况下 rect 即可直接当作页面坐标使用。
    """
    try:
        res = loc.evaluate(
            """(el, pt) => {
              const r = el.getBoundingClientRect();
              const style = getComputedStyle(el);
              const visible = r.width > 0 && r.height > 0 && style.visibility !== 'hidden' && style.display !== 'none' && style.opacity !== '0';
              if (!visible) return { ok: false, reason: 'not_visible', rect: { x: r.left, y: r.top, width: r.width, height: r.height } };
              const disabled = el.disabled === true || el.getAttribute('aria-disabled') === 'true';
              const x = r.left + r.width * pt.fx;
              const y = r.top + r.height * pt.fy;
              const top = document.elementFromPoint(x, y);
              const topLevel = (() => { try { return window === window.top; } catch (e) { return false; } })();
              const rect = { x: r.left, y: r.top, width: r.width, height: r.height };
              const point = { x: x, y: y };
              if (!top) return { ok: false, reason: 'empty', rect: rect, point: point, topLevel: topLevel, disabled: disabled };
              let node = top, reach = false;
              while (node) {
                if (node === el) { reach = true; break; }
                if (node.parentElement) node = node.parentElement;
                else { const root = node.getRootNode ? node.getRootNode() : null; node = root && root.host ? root.host : null; }
              }
              if (reach) return { ok: true, rect: rect, point: point, topLevel: topLevel, disabled: disabled };
              const desc = (top.tagName || '').toLowerCase()
                + (top.id ? '#' + top.id : '')
                + (typeof top.className === 'string' && top.className.trim()
                    ? '.' + top.className.trim().split(/\\s+/).slice(0, 2).join('.') : '');
              return {
                ok: false,
                reason: style.pointerEvents === 'none' ? 'pointer_events_none' : 'occluded',
                occluder: desc,
                rect: rect,
                point: point,
                topLevel: topLevel
              };
            }""",
            {"fx": fx, "fy": fy},
        )
        return res if isinstance(res, dict) else {"ok": False, "reason": "unknown"}
    except Exception as e:
        return {"ok": False, "reason": "probe_error", "detail": str(e)[:120]}
