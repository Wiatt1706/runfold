from __future__ import annotations
import itertools
import os
import random
import re
import subprocess
import time
from pathlib import Path
from urllib.parse import urlsplit
from typing import Any, Callable, Optional
import httpx

from app.config import BROWSER_PROFILE_DIR, DATA_DIR
from app.core.input_engine import set_clipboard_text, get_clipboard_text
from app.core.web_lists import LIST_HIGHLIGHT_JS, LIST_PICKER_JS, _LIST_SCAN_JS
from app.core.web_pickers import PICKER_JS, SIMILAR_PICKER_JS
from app.core.stealth import (
    STEALTH_INIT_JS,
    VERIFY_SELECTOR_JS,
    apply_stealth,
    detection_report,
    human_click,
    human_move_to,
    normalize_human_level,
    normalize_stealth_level,
    point_in_box,
    probe_element,
    profile_for,
    stealth_launch_args,
)

# 每次列表扫描的唯一前缀序号：嵌套循环在同一毫秒内连续扫描时，避免 uid 撞号导致点错元素
_UID_SEQ = itertools.count()

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
]
EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]


def _resolve_local_upload_path(raw: str) -> Path:
    text = os.path.expandvars(os.path.expanduser(str(raw or "").strip()))
    path = Path(text)
    if not path.is_absolute():
        path = DATA_DIR / path
    if not text or not path.is_file():
        raise RuntimeError(f"上传文件不存在：{raw}")
    return path.resolve()


def _download_dir(raw: str = "") -> Path:
    text = os.path.expandvars(os.path.expanduser(str(raw or "").strip()))
    if not text:
        return DATA_DIR / "downloads"
    path = Path(text)
    return path if path.is_absolute() else (DATA_DIR / path)


def _safe_download_name(raw: str) -> str:
    base = str(raw or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base).strip(". ")
    return base[:180] or "download"


def _unique_download_path(path: Path) -> Path:
    if not path.exists():
        return path
    for idx in range(1, 1000):
        candidate = path.with_name(f"{path.stem} ({idx}){path.suffix}")
        if not candidate.exists():
            return candidate
    return path


def find_browser_exe(channel: str = "chrome") -> Optional[str]:
    candidates = EDGE_CANDIDATES if channel == "msedge" else CHROME_CANDIDATES
    for p in candidates:
        if Path(p).is_file():
            return p
    return None


def resolve_available_browser(preferred: str = "chrome") -> tuple[str, Optional[str]]:
    """Returns (channel, exe_path), automatically falling back to Windows built-in Edge if Chrome is absent."""
    pref = "msedge" if preferred == "msedge" else "chrome"
    exe = find_browser_exe(pref)
    if exe:
        return pref, exe
    fallback = "chrome" if pref == "msedge" else "msedge"
    exe_fb = find_browser_exe(fallback)
    if exe_fb:
        return fallback, exe_fb
    return pref, None


def check_cdp_status(cdp_url: str = "http://127.0.0.1:9222") -> dict[str, Any]:
    url = cdp_url.rstrip("/")
    try:
        with httpx.Client(timeout=2.0, trust_env=False) as client:
            ver = client.get(f"{url}/json/version").json()
            pages = client.get(f"{url}/json/list").json()
            tab_list = [
                {"id": p.get("id", ""), "title": p.get("title", ""), "url": p.get("url", ""), "type": p.get("type", "")}
                for p in pages
                if p.get("type") == "page"
            ]
            return {
                "connected": True,
                "cdp_url": url,
                "browser": ver.get("Browser", ""),
                "tabs": tab_list,
            }
    except Exception as e:
        return {"connected": False, "cdp_url": url, "error": str(e), "tabs": []}


def launch_browser_with_cdp(
    channel: str = "chrome",
    port: int = 9222,
    use_dedicated_profile: bool = True,
    start_url: str = "https://cn.bing.com",
    fullscreen: bool = False,
) -> dict[str, Any]:
    resolved_channel, exe = resolve_available_browser(channel)
    if not exe:
        raise RuntimeError("未在本机找到 Chrome 或 Microsoft Edge 浏览器，请先安装其中任意一款浏览器。")
    args = [exe, f"--remote-debugging-port={port}", "--no-first-run", "--no-default-browser-check"]
    if fullscreen:
        args.append("--start-fullscreen")
    if use_dedicated_profile:
        prof = DATA_DIR / f"cdp_profile_{resolved_channel}_{port}"
        prof.mkdir(parents=True, exist_ok=True)
        args.append(f"--user-data-dir={prof}")
    if start_url:
        args.append(start_url)
    subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # Poll briefly until CDP port responds
    cdp_url = f"http://127.0.0.1:{port}"
    for _ in range(25):
        st = check_cdp_status(cdp_url)
        if st["connected"]:
            return st
        time.sleep(0.25)
    return check_cdp_status(cdp_url)


from app.core.web_list_ops import _WebListOpsMixin
from app.core.web_settle import WebAccessRestricted, _WebSettleMixin
from app.core.web_target import _WebTargetMixin


class WebSession(_WebSettleMixin, _WebTargetMixin, _WebListOpsMixin):
    """Dual-mode Playwright browser controller: CDP real-browser hijack + persistent isolated browser."""

    def _clock(self) -> float:
        return time.monotonic()

    def __init__(
        self,
        default_mode: str = "cdp",
        default_cdp_url: str = "http://127.0.0.1:9222",
        default_channel: str = "chrome",
        default_headless: bool = False,
        stop_checker: Optional[Callable[[], None]] = None,
        human_level: Optional[str] = None,
        stealth_level: Optional[str] = None,
        human_like: bool = True,
        mouse_speed: float = 1.0,
    ) -> None:
        self.default_mode = default_mode
        self.default_cdp_url = default_cdp_url
        self.default_channel = default_channel
        self.default_headless = default_headless
        self.stop_checker = stop_checker
        self.human_level = normalize_human_level(human_level, human_like, mouse_speed)
        self.stealth_level = normalize_stealth_level(stealth_level)
        self._cursor: Optional[tuple[float, float]] = None
        self._stealth_bound = False
        self._headless_active = bool(default_headless)
        # 新标签页事件监听：避免每次点击后固定 sleep 250ms 猜有没有弹新页
        self._page_events: list[Any] = []
        self._followed_events = 0

        self._pw: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._page: Any = None
        self._active_mode: Optional[str] = None
        self._connection = {}
        self._connection_key = None
        self._restricted_status: Optional[int] = None
        self._last_action_at: Optional[float] = None
        self._action_count = 0
        self._stop_text = ""
        self._inflight_requests: dict[int, float] = {}
        self._req_seq = 0


    @property
    def human_profile(self) -> dict[str, Any]:
        profile = dict(profile_for(self.human_level))
        # 无头环境下渲染与输入确认会被浏览器节流，单次 mouse.move 可能上百毫秒；
        # 这里限制轨迹点数，避免每一步点击都被轨迹拖慢（无头本身可被识别，连接时已告警）
        if self._headless_active:
            profile["max_steps"] = min(int(profile.get("max_steps") or 1), 4)
        return profile

    def _check_stop(self) -> None:
        if self.stop_checker:
            self.stop_checker()
        self.check_access()


    def connect(
        self,
        mode: Optional[str] = None,
        cdp_url: Optional[str] = None,
        channel: Optional[str] = None,
        headless: Optional[bool] = None,
        profile_name: str = "default",
        human_level: Optional[str] = None,
        stealth_level: Optional[str] = None,
        window_state: str = "keep",
    ) -> dict[str, Any]:
        self._check_stop()
        if human_level:
            self.human_level = normalize_human_level(human_level)
        if stealth_level:
            self.stealth_level = normalize_stealth_level(stealth_level)
        use_mode = mode or self.default_mode
        use_cdp = cdp_url or self.default_cdp_url
        use_channel = channel or self.default_channel
        use_headless = self.default_headless if headless is None else headless
        self._headless_active = bool(use_headless)

        key = (use_mode, use_cdp) if use_mode == "cdp" else (use_mode, use_channel, profile_name, use_headless)
        if self._page and self._connection_key == key and not self._page.is_closed():
            try:
                title = self._page.title()
            except Exception:
                pass
            else:
                self._set_window_state(window_state)
                if window_state != "keep":
                    self._connection["window_state"] = window_state
                if self.stealth_level != "off":
                    if not self._stealth_bound:
                        self._context.add_init_script(STEALTH_INIT_JS)
                        self._stealth_bound = True
                    apply_stealth(self._page)
                return {
                    "mode": self._active_mode,
                    "url": self._page.url,
                    "title": title,
                    "human_level": self.human_level,
                    "stealth_level": self.stealth_level,
                }

        self.close()
        self._connection = dict(mode=use_mode, cdp_url=use_cdp, channel=use_channel,
                                headless=use_headless, profile_name=profile_name, window_state=window_state)
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        if use_mode == "cdp":
            st = check_cdp_status(use_cdp)
            if not st["connected"]:
                # Smart Auto-CDP: automatically launch Chrome/Edge with CDP debugging port instead of failing!
                try:
                    import urllib.parse
                    parsed = urllib.parse.urlparse(use_cdp)
                    if parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
                        raise ValueError("非本机连接")
                    cdp_port = int(parsed.port or 9222)
                    st = launch_browser_with_cdp(
                        channel=use_channel,
                        port=cdp_port,
                        use_dedicated_profile=True,
                        start_url="about:blank",
                        fullscreen=window_state == "fullscreen",
                    )
                except Exception:
                    st = {"connected": False}
            if st.get("connected"):
                self._browser = self._pw.chromium.connect_over_cdp(use_cdp)
                contexts = self._browser.contexts
                self._context = contexts[0] if contexts else self._browser.new_context()
                pages = self._context.pages
                self._page = pages[-1] if pages else self._context.new_page()
                self._active_mode = "cdp"
                self._headless_active = False
            else:
                # Graceful fallback to persistent Playwright Chrome so workflows NEVER crash on missing CDP!
                use_mode = "persistent"
        if use_mode != "cdp":
            prof_dir = BROWSER_PROFILE_DIR / profile_name
            prof_dir.mkdir(parents=True, exist_ok=True)
            hardening = stealth_launch_args() if self.stealth_level != "off" else {}
            launch_kwargs: dict[str, Any] = {
                "user_data_dir": str(prof_dir),
                "headless": use_headless,
                "no_viewport": not use_headless,
                "args": hardening.get("args") or [
                    "--disable-blink-features=AutomationControlled",
                    "--start-maximized",
                    "--no-first-run",
                ],
                "ignore_default_args": hardening.get("ignore_default_args") or ["--enable-automation"],
            }
            if not use_headless and window_state in ("fullscreen", "normal"):
                args = [arg for arg in launch_kwargs["args"] if arg != "--start-maximized"]
                if window_state == "fullscreen":
                    args.append("--start-fullscreen")
                launch_kwargs["args"] = args
            resolved_channel, resolved_exe = resolve_available_browser(use_channel)
            if resolved_exe:
                launch_kwargs["channel"] = resolved_channel
            self._context = self._pw.chromium.launch_persistent_context(**launch_kwargs)
            pages = self._context.pages
            self._page = pages[0] if pages else self._context.new_page()
            self._active_mode = "persistent"

        # 监听新标签页事件与同源在途请求：避免每次点击后固定 sleep，也能在请求真正落定后再继续下一步
        self._connection_key = key
        self._page_events = []
        self._followed_events = 0
        self._inflight_requests.clear()
        self._context.on("response", self._observe_response)
        for ev_name, handler in (
            ("request", self._observe_request),
            ("requestfinished", self._observe_request_end),
            ("requestfailed", self._observe_request_end),
        ):
            try:
                self._context.on(ev_name, handler)
            except Exception:
                pass
        try:
            self._context.on("page", lambda pg: self._page_events.append(pg))
        except Exception:
            pass

        # 指纹加固：新文档走 init script（含子框架），当前已打开的文档单独补一次
        # 只注册一次，避免多次 web_connect 反复叠加同一个 init script
        if self.stealth_level != "off":
            if not self._stealth_bound:
                try:
                    self._context.add_init_script(STEALTH_INIT_JS)
                    self._stealth_bound = True
                except Exception:
                    pass
            apply_stealth(self._page)

        try:
            self._page.bring_to_front()
        except Exception:
            pass
        self._set_window_state(window_state)
        warnings: list[str] = []
        if use_headless and self.stealth_level != "off":
            warnings.append("无头模式会被多数风控站点识别（UA/渲染特征），建议改为有头或 CDP 模式")
        if self._active_mode == "persistent" and self.stealth_level == "strict":
            warnings.append("严格档最推荐搭配 CDP 模式（直接驱动本机真实 Chrome）")
        return {
            "mode": self._active_mode,
            "url": self._page.url,
            "title": self._page.title(),
            "human_level": self.human_level,
            "stealth_level": self.stealth_level,
            "warnings": warnings,
        }

    def _set_window_state(self, state: str) -> None:
        if self._headless_active or state == "keep":
            return
        if state not in ("fullscreen", "maximized", "normal"):
            raise ValueError("不支持的浏览器窗口模式")
        session = self._context.new_cdp_session(self._page)
        try:
            current = session.send("Browser.getWindowForTarget")
            old = current["bounds"]["windowState"]
            if old == state:
                return
            def change(value):
                session.send("Browser.setWindowBounds", {
                    "windowId": current["windowId"], "bounds": {"windowState": value},
                })
            if old != "normal" and state != "normal":
                change("normal")
            change(state)
        finally:
            session.detach()

    def sync_latest_page(self) -> Any:
        """若已有活跃会话且浏览器刚弹出新标签页，立即将 _page 同步到最新标签页（不会冷启动新浏览器）。"""
        if self._page is None:
            return None
        if len(self._page_events) > self._followed_events:
            latest = self._page_events[-1]
            self._followed_events = len(self._page_events)
            try:
                if latest is not self._page and not latest.is_closed():
                    self._page = latest
                    self._page.bring_to_front()
            except Exception:
                pass
        return self._page

    def _ensure_page(self) -> Any:
        self._check_stop()
        previous = self._page
        if self._page is None:
            self.connect(**self._connection)
        elif self._page.is_closed():
            try:
                pages = [pg for pg in self._context.pages if not pg.is_closed()]
                self._page = pages[-1] if pages else self._context.new_page()
            except Exception:
                self.connect(**self._connection)
        # 迟到的弹窗（点击后浏览器稍晚才创建标签页）：下一次操作时补跟一次
        self.sync_latest_page()
        if self._page is not previous:
            self.check_access(stop_text=self._stop_text)
        return self._page


    def goto(self, url: str, wait_until: str = "domcontentloaded", timeout_ms: int = 30000,
             window_state: str = "keep") -> dict[str, Any]:
        url = url.strip()
        if not url or url in ("http://", "https://"):
            raise ValueError("请填写目标网址")
        # Playwright dispatches external window-close events on the next protocol call.
        # Drain those events before choosing a tab. Never replay a navigation on timeout.
        if self._page is not None and not self._page.is_closed():
            try:
                self._page.wait_for_timeout(0)
            except Exception:
                if not self._page.is_closed():
                    raise
        if self._page is None and window_state != "keep":
            self.connect(**{**self._connection, "window_state": window_state})
        page = self._ensure_page()
        self._set_window_state(window_state)
        if not url.startswith(("http://", "https://", "file://", "about:", "data:", "chrome://", "edge://")):
            url = "https://" + url
        try:
            response = page.goto(url, wait_until=wait_until, timeout=timeout_ms)
        except Exception as exc:
            msg = str(exc)
            if any(code in msg for code in ("ERR_CONNECTION_CLOSED", "ERR_CONNECTION_RESET", "ERR_PROXY_CONNECTION_FAILED")):
                raise RuntimeError(
                    f"网页连接被关闭或重置（{url}）：常见原因为本机 VPN/代理拦截、网络波动，或目标站点拒绝空白浏览器会话。"
                    f"请先检查代理/网络，或在 Chrome 中正常登录后通过 CDP 模式运行。原始错误：{msg.splitlines()[0][:160]}"
                ) from exc
            if "ERR_TIMED_OUT" in msg:
                raise RuntimeError(f"打开网页超时（{url}），请检查网络或适当增大超时时间。原始错误：{msg.splitlines()[0][:160]}") from exc
            raise
        if response and response.status in (403, 429):
            self._restricted_status = response.status
        self.check_access()
        if wait_until == "domcontentloaded" and url.startswith(("http://", "https://")):
            self.wait_for_settled(page, timeout_ms=min(4000, max(1200, int(timeout_ms) // 3)))
        return {"url": page.url, "title": page.title()}


    def _perform_single_click_or_hover(
        self,
        selector: str,
        *,
        action: str = "click",
        button: str = "left",
        clicks: int = 1,
        force: bool = False,
        timeout_ms: int = 10000,
        parent_selector: str = "",
        parent_index: Optional[int] = None,
        selector_candidates: Optional[list[str]] = None,
        parent_uid: str = "",
    ) -> dict[str, Any]:
        sel = str(selector or "").strip()
        act = str(action or "click").strip().lower()
        is_hover = act == "hover"
        if not sel:
            raise RuntimeError("点击网页元素：选择器为空，请先拾取或填写元素选择器")

        candidates: list[str] = []
        for c in selector_candidates or []:
            c = str(c or "").strip()
            if c and c != sel and c not in candidates:
                candidates.append(c)

        page = self._ensure_page()
        try:
            page.bring_to_front()
        except Exception:
            pass

        budget_ms = max(1000, int(timeout_ms))
        deadline = time.monotonic() + budget_ms / 1000.0
        profile = self.human_profile
        errors: list[str] = []

        target, scope_label, matched, used_sel = self._resolve_target(
            page,
            [sel] + candidates,
            parent_selector=parent_selector,
            parent_index=parent_index,
            deadline=deadline,
            last_err_holder=errors,
            parent_uid=parent_uid,
        )
        if target is None:
            detail = f"；选择器解析错误：{errors[-1]}" if errors else ""
            searched = "主页面与内嵌框架" if not parent_selector else "当前卡片"
            verb = "悬停" if is_hover else "点击"
            raise RuntimeError(
                f"{verb}网页元素超时：{budget_ms}ms 内在{searched}未找到匹配元素"
                f"（选择器：{sel}；已尝试 {1 + len(candidates)} 个候选{detail}）"
            )

        # 1) 滚动稳定 + 可见/命中校验（所见即所得）
        if not force:
            self._wait_element_stable(target, deadline=deadline)
        hit: dict[str, Any] = {"ok": True, "reason": "forced"} if force else self._verify_hit(target, profile)
        healed = False
        if not force and not hit.get("ok"):
            hit = self._hoverthen_recheck(target, profile, hit, deadline=deadline)
            healed = bool(hit.get("ok"))

        # 不可见（display:none / 尺寸为 0）：任何降级都点不到，直接给出明确错误
        if not force and hit.get("reason") == "not_visible":
            raise RuntimeError(
                f"{'悬停' if is_hover else '点击'}目标不可见：{sel}（元素尺寸为 0 或 display:none）。"
                f"请先触发它的展开/渲染条件，或改用可见的父元素/按钮"
            )

        # 仍被遮挡：严格模式不做「看起来成功、实际没点到」的强制点击，直接给出可操作的错误
        if not force and not hit.get("ok") and self.stealth_level == "strict":
            occluder = hit.get("occluder") or hit.get("reason") or "未知浮层"
            raise RuntimeError(
                f"{'悬停' if is_hover else '点击'}被阻断：目标元素「{sel}」被「{occluder}」遮挡，且严格反检测模式已禁用 DOM 事件兜底。"
                f"请改用更精确的选择器（如目标按钮本身），或在流程设置里把反检测强度调为「均衡」"
            )

        url_before = ""
        try:
            url_before = page.url
        except Exception:
            pass
        pages_before = len(self._context.pages) if self._context else 0
        events_before = len(self._page_events)
        req_seq_before = self._req_seq
        remaining_ms = max(1500, int((deadline - time.monotonic()) * 1000))
        self.check_access()

        pointer: dict[str, Any] = {}
        if is_hover:
            self._last_was_hover = True
            method = "hover"
            if profile.get("enabled") and hit.get("ok") and hit.get("box"):
                try:
                    box = hit.get("box") or {}
                    hx, hy = (
                        float(box.get("x", 0)) + float(box.get("width", 0)) * float(hit.get("fx", 0.5)),
                        float(box.get("y", 0)) + float(box.get("height", 0)) * float(hit.get("fy", 0.5)),
                    )
                    end_xy = human_move_to(page, hx, hy, profile, start=self._cursor)
                    self._cursor = end_xy
                    pointer = {"x": end_xy[0], "y": end_xy[1]}
                    dwell = profile.get("hover_dwell_ms") or (60, 140)
                    time.sleep(max(0.08, random.uniform(dwell[0], max(dwell[1], 120)) / 1000.0))
                    method = "human_hover"
                except Exception:
                    method = "hover"
            if method == "hover":
                try:
                    target.hover(force=force, timeout=remaining_ms)
                except Exception:
                    if self.stealth_level == "strict":
                        raise
                    target.dispatch_event("mouseenter")
                    target.dispatch_event("mouseover")
                    method = "dispatch_hover"
        else:
            # 2) 优先拟人点击（真实 CDP 输入事件，isTrusted=true）
            method = "click"
            if force:
                method = self._click_locator(target, remaining_ms, button=button, clicks=clicks, force=True)
            elif profile.get("enabled") and hit.get("ok") and hit.get("box"):
                def _verify_still_target(cx: float, cy: float) -> bool:
                    try:
                        still = target.evaluate(
                            """(el, pt) => {
                                const r = el.getBoundingClientRect();
                                if (r.width <= 0 || r.height <= 0) return false;
                                const s = getComputedStyle(el);
                                if (s.display === 'none' || s.visibility === 'hidden' || s.opacity === '0') return false;
                                const h = document.elementFromPoint(pt.x, pt.y);
                                return !h || h === el || el.contains(h) || h.contains(el);
                            }""",
                            {"x": cx, "y": cy},
                        )
                        return still is not False
                    except Exception:
                        return True

                try:
                    box = hit.get("box") or {}
                    point = None
                    if box:
                        point = (
                            float(box.get("x", 0)) + float(box.get("width", 0)) * float(hit.get("fx", 0.5)),
                            float(box.get("y", 0)) + float(box.get("height", 0)) * float(hit.get("fy", 0.5)),
                        )
                    fast_after_hover = bool(getattr(self, "_last_was_hover", False))
                    self._last_was_hover = False
                    pointer = human_click(
                        page,
                        box,
                        profile,
                        button=button,
                        clicks=clicks,
                        start=self._cursor,
                        light=fast_after_hover,
                        point=point,
                        before_down=_verify_still_target,
                    )
                    self._cursor = (pointer.get("x"), pointer.get("y"))
                    method = "human"
                except Exception as e:
                    if "target_vanished_before_click" in str(e):
                        raise RuntimeError(
                            f"点击前目标元素消失或浮层已收起（target_vanished_before_click）：{sel}"
                        ) from e
                    errors.append(f"拟人点击失败：{str(e)[:120]}")
            else:
                self._last_was_hover = False
            if method == "click":
                # 3) 降级链：真实点击 → 强制点击 → DOM 派发（严格反检测下禁用未受信事件）
                # 若 React/Vue 重渲染导致节点刚解析就脱离 DOM，在剩余预算内自动重解析补点一次
                try:
                    method = self._click_locator(
                        target,
                        remaining_ms,
                        button=button,
                        clicks=clicks,
                        force=False,
                        allow_dispatch=self.stealth_level != "strict",
                        use_human=False,
                        pre_scrolled=bool(hit.get("ok")),
                    )
                except Exception as click_err:
                    err_low = str(click_err).lower()
                    if any(k in err_low for k in ("not attached", "detached", "stale")) and time.monotonic() < deadline:
                        fresh_target, _, _, _ = self._resolve_target(
                            page,
                            [sel] + candidates,
                            parent_selector=parent_selector,
                            parent_index=parent_index,
                            deadline=deadline,
                            parent_uid=parent_uid,
                        )
                        if fresh_target is not None:
                            rem2 = max(1200, int((deadline - time.monotonic()) * 1000))
                            method = self._click_locator(
                                fresh_target,
                                rem2,
                                button=button,
                                clicks=clicks,
                                force=False,
                                allow_dispatch=self.stealth_level != "strict",
                                use_human=False,
                                pre_scrolled=False,
                            )
                        else:
                            raise
                    else:
                        raise

        opened_new_tab = self._settle_after_action(
            page, url_before, pages_before, events_before, req_seq_before, remaining_ms
        )

        return {
            "selector": selector,
            "selector_used": used_sel,
            "url": self._page.url if self._page else page.url,
            "action": "hover" if is_hover else "click",
            "click_method": method,
            "matched": matched,
            "scope": scope_label,
            "opened_new_tab": opened_new_tab,
            "hit_test": hit,
            "healed": healed,
            "pointer": pointer,
            "human_level": self.human_level,
            "stealth_level": self.stealth_level,
        }

    def click(
        self,
        selector: str,
        button: str = "left",
        clicks: int = 1,
        force: bool = False,
        timeout_ms: int = 10000,
        parent_selector: str = "",
        parent_index: Optional[int] = None,
        selector_candidates: Optional[list[str]] = None,
        parent_uid: str = "",
        *,
        action: str = "click",
        until_selector: str = "",
        until_state: str = "visible",
        until_timeout_ms: int = 2200,
        until_attempts: int = 3,
    ) -> dict[str, Any]:
        """
        Click (or hover) a web element.
        When `until_selector` is set, polls up to `until_timeout_ms` after each attempt for `until_selector`
        to reach `until_state` (visible/hidden/attached/detached), re-clicking up to `until_attempts` times
        only if the expected target still hasn't appeared (e.g., Douyin DM button opening drawer first, chat second).
        """
        until_sel = str(until_selector or "").strip()
        if not until_sel:
            return self._perform_single_click_or_hover(
                selector,
                action=action,
                button=button,
                clicks=clicks,
                force=force,
                timeout_ms=timeout_ms,
                parent_selector=parent_selector,
                parent_index=parent_index,
                selector_candidates=selector_candidates,
                parent_uid=parent_uid,
            )

        max_tries = max(1, min(10, int(until_attempts or 3)))
        wait_each_ms = max(250, min(20000, int(until_timeout_ms or 2200)))
        last_res: dict[str, Any] = {}
        last_click_err: Optional[Exception] = None

        # 幂等前置校验：若期待的目标状态已经满足（例如抽屉/面板本来就已展开），直接放行，避免把已展开的面板误点收起
        if self._check_until_condition(self._ensure_page(), until_sel, until_state):
            return {
                "selector": selector,
                "selector_used": selector,
                "url": self._page.url if self._page else "",
                "action": "hover" if str(action or "click").strip().lower() == "hover" else "click",
                "click_method": "already_satisfied",
                "opened_new_tab": False,
                "until_selector": until_sel,
                "until_state": until_state,
                "until_satisfied": True,
                "already_satisfied": True,
                "attempts_used": 0,
            }

        for attempt in range(1, max_tries + 1):
            self._check_stop()
            try:
                last_res = self._perform_single_click_or_hover(
                    selector,
                    action=action,
                    button=button,
                    clicks=clicks,
                    force=force,
                    timeout_ms=timeout_ms,
                    parent_selector=parent_selector,
                    parent_index=parent_index,
                    selector_candidates=selector_candidates,
                    parent_uid=parent_uid,
                )
                last_click_err = None
            except WebAccessRestricted:
                raise
            except Exception as exc:
                last_click_err = exc
                # If the trigger itself disappeared because a previous click already opened the target, check target!
                if self._check_until_condition(self._ensure_page(), until_sel, until_state):
                    return {
                        **last_res,
                        "selector": selector,
                        "until_selector": until_sel,
                        "until_state": until_state,
                        "until_satisfied": True,
                        "attempts_used": attempt,
                    }
                if attempt >= max_tries:
                    raise

            poll_end = time.monotonic() + wait_each_ms / 1000.0
            while True:
                self._check_stop()
                cur_page = self._ensure_page()
                if self._check_until_condition(cur_page, until_sel, until_state):
                    return {
                        **last_res,
                        "until_selector": until_sel,
                        "until_state": until_state,
                        "until_satisfied": True,
                        "attempts_used": attempt,
                    }
                if time.monotonic() >= poll_end:
                    break
                time.sleep(0.10)

        if last_click_err is not None:
            raise last_click_err
        verb = "悬停" if str(action or "click").strip().lower() == "hover" else "点击"
        raise RuntimeError(
            f"{verb}「{selector}」共尝试 {max_tries} 次后，期待的目标「{until_sel}」仍未达到 {until_state} 状态"
            f"（每次等待 {wait_each_ms}ms）"
        )

    def input_text(
        self,
        selector: str,
        text: str,
        input_mode: str = "fill",  # fill | type | paste
        clear_before: bool = True,
        press_enter: bool = False,
        delay_ms: int = 35,
        timeout_ms: int = 10000,
        parent_selector: str = "",
        parent_index: Optional[int] = None,
        selector_candidates: Optional[list[str]] = None,
        parent_uid: str = "",
    ) -> dict[str, Any]:
        page = self._ensure_page()
        sel = str(selector or "").strip()
        if not sel:
            raise RuntimeError("输入文本：选择器为空，请先拾取或填写元素选择器")
        candidates: list[str] = []
        for c in selector_candidates or []:
            c = str(c or "").strip()
            if c and c != sel and c not in candidates:
                candidates.append(c)
        budget_ms = max(1000, int(timeout_ms))
        deadline = time.monotonic() + budget_ms / 1000.0
        loc, _, _, used_sel = self._resolve_target(
            page,
            [sel] + candidates,
            parent_selector=parent_selector,
            parent_index=parent_index,
            deadline=deadline,
            parent_uid=parent_uid,
        )
        if loc is None:
            raise RuntimeError(f"输入文本：{timeout_ms}ms 内未找到输入框（选择器：{sel}）")
        self.check_access()

        # 拟人聚焦前先滚动稳定并校验命中与遮挡；human_level=off 时交由 Playwright 原生 click 等待可见/可点
        profile = self.human_profile
        clicked = False
        if profile.get("enabled"):
            self._wait_element_stable(loc, deadline=deadline)
            hit = self._verify_hit(loc, profile)
            if not hit.get("ok"):
                hit = self._hoverthen_recheck(loc, profile, hit, deadline=deadline)
            if hit.get("reason") == "not_visible":
                raise RuntimeError(f"输入目标不可见：{sel}（元素尺寸为 0 或 display:none）")
            try:
                box = hit.get("box") or {}
                point = None
                if box:
                    point = (
                        float(box.get("x", 0)) + float(box.get("width", 0)) * float(hit.get("fx", 0.5)),
                        float(box.get("y", 0)) + float(box.get("height", 0)) * float(hit.get("fy", 0.5)),
                    )
                if hit.get("ok") and box:
                    pos = human_click(page, box, profile, start=self._cursor, light=True, point=point)
                    self._cursor = (pos.get("x"), pos.get("y"))
                    clicked = True
            except Exception:
                clicked = False
        if not clicked:
            self.check_access()
            loc.click(timeout=timeout_ms)
        self.check_access()

        # 确认焦点确实落入目标输入框（或内部输入节点），防止 Control+A 误全选整页
        try:
            focused = loc.evaluate(
                "el => { const a = document.activeElement; return !!a && (a === el || el.contains(a) || a.contains(el)); }"
            )
            if focused is False:
                loc.focus(timeout=min(2000, timeout_ms))
        except Exception:
            pass

        # 富文本 / contenteditable（如抖音私信框、评论框、Slate/Draft.js 编辑器）：
        # 点击占位提示（如「留下你的精彩评论吧」）后，真实焦点会落到 document.activeElement 的 contenteditable 节点上；
        # 此时若再对原占位节点调用 fill() 或 press_sequentially() 会失效，改走 page.keyboard 向当前焦点真实键入！
        is_contenteditable = False
        use_active_keyboard = False
        try:
            ce_info = loc.evaluate(
                """el => {
                    const a = document.activeElement;
                    const elCe = Boolean(el && el.isContentEditable && el.tagName !== 'INPUT' && el.tagName !== 'TEXTAREA');
                    const actCe = Boolean(a && a.isContentEditable && a.tagName !== 'INPUT' && a.tagName !== 'TEXTAREA');
                    const elEditable = Boolean(el && (el.isContentEditable || el.tagName === 'INPUT' || el.tagName === 'TEXTAREA'));
                    const actEditable = Boolean(a && (a.isContentEditable || a.tagName === 'INPUT' || a.tagName === 'TEXTAREA'));
                    return { isCe: elCe || actCe, useActiveKb: !elEditable && actEditable };
                }"""
            )
            if isinstance(ce_info, dict):
                is_contenteditable = ce_info.get("isCe") is True
                use_active_keyboard = ce_info.get("useActiveKb") is True
            elif ce_info is True:
                is_contenteditable = True
        except Exception:
            is_contenteditable = False
            use_active_keyboard = False

        # fill() 只产生一次 input 事件、没有 keydown 序列，风控站点能直接看出来；
        # 严格档统一改走真实键入（短文本；长文本仍走 fill 以免拖垮流程）
        effective_mode = input_mode
        if is_contenteditable and effective_mode == "fill":
            effective_mode = "type" if len(text) <= 240 else "insert_text"
        elif input_mode == "fill" and self.stealth_level == "strict" and 0 < len(text) <= 200:
            effective_mode = "type"
        if input_mode == "paste" and self.stealth_level == "strict":
            # 粘贴的 inputType=insertFromPaste 且无按键序列，同样是好判据
            effective_mode = "type"

        # 富文本/占位节点激活后留出极短落焦窗口，避免 Draft.js/Slate 尚未完成挂载就吞掉首字（如「私聊了」变成「聊了」）
        if text and (is_contenteditable or use_active_keyboard):
            time.sleep(0.14)

        if not text:
            # 空文本场景（如仅聚焦输入框并回车发送）：除非显式 clear_before，否则不做多余输入/覆盖
            if clear_before:
                if effective_mode == "fill" and not is_contenteditable:
                    try:
                        loc.fill("", timeout=timeout_ms)
                    except Exception:
                        page.keyboard.press("Control+A")
                        page.keyboard.press("Backspace")
                else:
                    page.keyboard.press("Control+A")
                    page.keyboard.press("Backspace")
        elif effective_mode == "fill":
            try:
                if clear_before:
                    loc.fill(text, timeout=timeout_ms)
                else:
                    existing = ""
                    try:
                        existing = loc.input_value(timeout=2000)
                    except Exception:
                        pass
                    loc.fill(existing + text, timeout=timeout_ms)
            except Exception:
                # 富文本 / contenteditable 在部分站点下不支持 fill()，自动降级为真实键入
                if clear_before:
                    page.keyboard.press("Control+A")
                    page.keyboard.press("Backspace")
                self._human_type(loc, text, max(12, int(delay_ms)), timeout_ms)
                effective_mode = "type"
        elif effective_mode == "insert_text":
            if clear_before:
                page.keyboard.press("Control+A")
                page.keyboard.press("Backspace")
            page.keyboard.insert_text(text)
        elif effective_mode == "paste":
            if clear_before:
                page.keyboard.press("Control+A")
                page.keyboard.press("Backspace")
            prev = get_clipboard_text()
            set_clipboard_text(text)
            time.sleep(0.03)
            page.keyboard.press("Control+V")
            time.sleep(0.06)
            set_clipboard_text(prev)
        else:
            # "type": authentic human-like keystrokes, triggers every JS input/keydown event
            if clear_before:
                page.keyboard.press("Control+A")
                page.keyboard.press("Backspace")
            self._human_type(loc, text, max(5, int(delay_ms)), timeout_ms, page=page, use_keyboard=use_active_keyboard)

        # 输入落盘完整性自检：若富文本/延迟挂载输入框吞掉全部或部分字符（如「私聊了」只落了「聊了」），
        # 自动清空残缺内容并用 insert_text 原子补写完整文本后再回车！
        if text and effective_mode in ("type", "insert_text"):
            try:
                landed = page.evaluate(
                    """() => {
                        const a = document.activeElement;
                        if (!a) return '';
                        if (a.tagName === 'INPUT' || a.tagName === 'TEXTAREA') return String(a.value || '');
                        if (a.isContentEditable) return String(a.innerText || a.textContent || '');
                        return '__non_editable__';
                    }"""
                )
                if isinstance(landed, str) and landed != "__non_editable__":
                    norm_expected = " ".join(text.split())
                    norm_landed = " ".join(landed.split())
                    if norm_expected and norm_expected not in norm_landed:
                        try:
                            if not norm_landed:
                                loc.click(timeout=min(2000, timeout_ms))
                        except Exception:
                            pass
                        time.sleep(0.10)
                        if norm_landed:
                            page.keyboard.press("Control+A")
                            page.keyboard.press("Backspace")
                            time.sleep(0.05)
                        page.keyboard.insert_text(text)
            except Exception:
                pass

        if press_enter:
            url_before = ""
            try:
                url_before = page.url
            except Exception:
                pass
            pages_before = len(self._context.pages) if self._context else 0
            events_before = len(self._page_events)
            req_seq_before = self._req_seq
            time.sleep(random.uniform(0.05, 0.14))
            self.check_access(flush=True)
            page.keyboard.press("Enter")
            remaining_ms = max(1500, int((deadline - time.monotonic()) * 1000))
            self._settle_after_action(
                page, url_before, pages_before, events_before, req_seq_before, remaining_ms
            )
        return {
            "selector": selector,
            "selector_used": used_sel,
            "length": len(text),
            "input_mode": effective_mode,
            "human_level": self.human_level,
            "stealth_level": self.stealth_level,
        }

    def _human_type(
        self,
        loc: Any,
        text: str,
        delay_ms: int,
        timeout_ms: int,
        *,
        page: Any = None,
        use_keyboard: bool = False,
    ) -> None:
        """分块逐字输入：块间隔带抖动，偶尔插入一次思考停顿；占位节点点击后焦点转移到 activeElement 时改走 page.keyboard。"""
        profile = self.human_profile
        chunk = int(profile.get("type_chunk") or 0)

        def _send_piece(piece: str, delay: int, budget: int) -> None:
            if use_keyboard and page is not None:
                page.keyboard.type(piece, delay=delay)
                return
            try:
                loc.press_sequentially(piece, delay=delay, timeout=budget)
            except Exception:
                if page is not None:
                    page.keyboard.type(piece, delay=delay)
                else:
                    raise

        if not profile.get("enabled") or chunk <= 0 or len(text) <= 1:
            _send_piece(text, delay_ms, max(timeout_ms, len(text) * max(10, delay_ms) + 5000))
            return

        jitter = float(profile.get("type_jitter") or 0.0)
        budget = max(timeout_ms, len(text) * max(10, delay_ms) * 2 + 5000)
        i = 0
        while i < len(text):
            size = random.randint(1, max(1, chunk))
            piece = text[i:i + size]
            _send_piece(
                piece,
                max(5, int(delay_ms * random.uniform(1 - jitter, 1 + jitter))),
                budget,
            )
            i += size
            if profile.get("settle_pause") and random.random() < 0.12:
                time.sleep(random.uniform(0.12, 0.34))
            else:
                time.sleep(random.uniform(0.008, 0.03))

    def wait_for(self, selector: str = "", state: str = "visible", timeout_ms: int = 15000) -> dict[str, Any]:
        page = self._ensure_page()
        if selector:
            self._locator(page, selector).wait_for(state=state, timeout=timeout_ms)
        else:
            try:
                page.wait_for_load_state("load", timeout=min(timeout_ms, 5000))
            except Exception:
                pass
            self.wait_for_settled(page, timeout_ms=min(timeout_ms, 4500))
        return {"selector": selector, "state": state}

    def extract(
        self,
        selector: str,
        extract_type: str = "inner_text",
        attr_name: str = "",
        timeout_ms: int = 10000,
        parent_selector: str = "",
        parent_index: Optional[int] = None,
        parent_uid: str = "",
    ) -> Any:
        page = self._ensure_page()
        if extract_type == "page_url":
            return str(getattr(page, "url", "") or "")
        if extract_type == "page_path":
            from urllib.parse import urlsplit
            raw_u = str(getattr(page, "url", "") or "")
            return urlsplit(raw_u).path.rstrip("/") if raw_u else ""
        sel = str(selector or "").strip()
        if not sel:
            raise RuntimeError("提取网页内容：选择器为空")
        if extract_type == "all_texts":
            all_loc = self._locator_all(
                page, sel, parent_selector=parent_selector, parent_index=parent_index, parent_uid=parent_uid
            )
            try:
                all_loc.first.wait_for(state="visible", timeout=min(timeout_ms, 6000))
            except Exception:
                all_loc.first.wait_for(state="attached", timeout=timeout_ms)
            return all_loc.all_inner_texts()

        deadline = time.monotonic() + max(1000, int(timeout_ms)) / 1000.0
        loc, _, _, _ = self._resolve_target(
            page,
            [sel],
            parent_selector=parent_selector,
            parent_index=parent_index,
            deadline=deadline,
            require_visible=extract_type in ("inner_text", "value"),
            parent_uid=parent_uid,
        )
        if loc is None:
            loc = self._locator(
                page, sel, parent_selector=parent_selector, parent_index=parent_index, parent_uid=parent_uid
            )
            loc.wait_for(state="attached", timeout=timeout_ms)
        if extract_type == "value":
            return loc.input_value(timeout=timeout_ms)
        if extract_type == "html":
            return loc.inner_html(timeout=timeout_ms)
        if extract_type == "attr":
            return loc.get_attribute(attr_name, timeout=timeout_ms)

        val = loc.inner_text(timeout=timeout_ms)
        # 若容器刚挂载尚未填入异步文本，做一次短暂收敛等待，防止骨架屏阶段取到空串
        if isinstance(val, str) and not val.strip():
            poll_end = min(deadline, time.monotonic() + min(1.2, int(timeout_ms) / 3000.0))
            while time.monotonic() < poll_end:
                self._check_stop()
                time.sleep(0.12)
                try:
                    cur = loc.inner_text(timeout=1000)
                except Exception:
                    break
                if isinstance(cur, str) and cur.strip():
                    return cur
        return val

    def select_option(self, selector: str, value: str = "", label: str = "", timeout_ms: int = 10000) -> list[str]:
        page = self._ensure_page()
        loc = self._locator(page, selector)
        loc.wait_for(state="visible", timeout=timeout_ms)
        self.check_access()
        if label:
            return loc.select_option(label=label, timeout=timeout_ms)
        return loc.select_option(value=value, timeout=timeout_ms)

    def upload_file(
        self,
        selector: str,
        file_path: str,
        timeout_ms: int = 10000,
        parent_selector: str = "",
        parent_index: Optional[int] = None,
        parent_uid: str = "",
        selector_candidates: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        page = self._ensure_page()
        sel = str(selector or "").strip()
        if not sel:
            raise RuntimeError("上传文件：选择器为空")
        lines = [ln.strip() for ln in str(file_path or "").replace("\r\n", "\n").splitlines() if ln.strip()]
        if not lines:
            raise RuntimeError("上传文件：未填写文件路径")
        paths = [str(_resolve_local_upload_path(item)) for item in lines]
        payload: Any = paths if len(paths) > 1 else paths[0]
        candidates = [sel] + [c for c in (selector_candidates or []) if isinstance(c, str) and c.strip() and c != sel]
        deadline = time.monotonic() + max(1000, int(timeout_ms)) / 1000.0
        loc, label, _, used_sel = self._resolve_target(
            page,
            candidates,
            parent_selector=parent_selector,
            parent_index=parent_index,
            deadline=deadline,
            require_visible=False,
            parent_uid=parent_uid,
        )
        if loc is None:
            loc = self._locator(
                page, used_sel or sel, parent_selector=parent_selector, parent_index=parent_index, parent_uid=parent_uid
            )
            try:
                loc.wait_for(state="attached", timeout=timeout_ms)
            except Exception:
                pass
        self.check_access()
        try:
            is_input = bool(loc.evaluate("el => el.tagName === 'INPUT' && String(el.type || '').toLowerCase() === 'file'"))
        except Exception:
            is_input = False
        if is_input:
            loc.set_input_files(payload, timeout=timeout_ms)
        else:
            nested = loc.locator("xpath=.//input[@type='file']")
            nested_count = 0
            try:
                nested_count = nested.count()
            except Exception:
                nested_count = 0
            if nested_count > 0:
                nested.first.set_input_files(payload, timeout=timeout_ms)
            else:
                try:
                    with page.expect_file_chooser(timeout=timeout_ms) as chooser_info:
                        loc.click(timeout=min(timeout_ms, 15000))
                    chooser_info.value.set_files(payload)
                except Exception as exc:
                    raise RuntimeError(f"无法触发文件选择：{str(exc).splitlines()[0][:160]}") from exc
        return {
            "selector": used_sel or sel,
            "files": paths,
            "count": len(paths),
            "scope": label or "主页面",
            "uploaded": True,
        }

    def download(
        self,
        selector: str = "",
        url: str = "",
        filename: str = "",
        save_dir: str = "",
        timeout_ms: int = 30000,
        button: str = "left",
        force: bool = False,
        parent_selector: str = "",
        parent_index: Optional[int] = None,
        parent_uid: str = "",
    ) -> dict[str, Any]:
        page = self._ensure_page()
        sel = str(selector or "").strip()
        direct_url = str(url or "").strip()
        if not sel and not direct_url:
            raise RuntimeError("网页下载：请填写下载按钮选择器或直链 URL")
        target_dir = _download_dir(save_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        self.check_access()
        explicit = str(filename or "").strip()
        if sel:
            deadline = time.monotonic() + max(1000, int(timeout_ms)) / 1000.0
            loc, _, _, _ = self._resolve_target(
                page,
                [sel],
                parent_selector=parent_selector,
                parent_index=parent_index,
                deadline=deadline,
                require_visible=True,
                parent_uid=parent_uid,
            )
            if loc is None:
                loc = self._locator(
                    page, sel, parent_selector=parent_selector, parent_index=parent_index, parent_uid=parent_uid
                )
                loc.wait_for(state="visible", timeout=min(int(timeout_ms), 10000))
            try:
                with page.expect_download(timeout=timeout_ms) as dl_info:
                    loc.click(button=button, force=force, timeout=min(int(timeout_ms), 15000))
                download = dl_info.value
            except Exception as exc:
                raise RuntimeError(f"等待下载失败：{str(exc).splitlines()[0][:160]}") from exc
            suggested = _safe_download_name(getattr(download, "suggested_filename", "") or explicit or "download")
            dest_name = _safe_download_name(explicit) if explicit else suggested
            dest = (target_dir / dest_name) if explicit else _unique_download_path(target_dir / dest_name)
            try:
                download.save_as(str(dest))
            except Exception as exc:
                raise RuntimeError(f"保存下载文件失败：{str(exc).splitlines()[0][:160]}") from exc
            failure = None
            try:
                failure = download.failure()
            except Exception:
                failure = None
            if failure:
                raise RuntimeError(f"下载失败：{failure}")
            return {
                "path": str(dest),
                "filename": dest.name,
                "suggested_filename": suggested,
                "size": dest.stat().st_size if dest.exists() else 0,
                "source": "click",
            }
        try:
            referer = str(getattr(page, "url", "") or "")
            resp = page.request.get(direct_url, timeout=int(timeout_ms), headers={"Referer": referer} if referer else {})
        except Exception as exc:
            raise RuntimeError(f"下载请求失败：{str(exc).splitlines()[0][:160]}") from exc
        if not resp.ok:
            raise RuntimeError(f"下载链接返回状态码 {resp.status}")
        guessed = explicit or Path(urlsplit(direct_url).path).name or "download"
        dest_name = _safe_download_name(guessed)
        dest = (target_dir / dest_name) if explicit else _unique_download_path(target_dir / dest_name)
        try:
            dest.write_bytes(resp.body())
        except Exception as exc:
            raise RuntimeError(f"保存下载文件失败：{str(exc).splitlines()[0][:160]}") from exc
        return {
            "path": str(dest),
            "filename": dest.name,
            "suggested_filename": dest_name,
            "size": dest.stat().st_size,
            "source": "url",
        }

    def eval_js(self, script: str) -> Any:
        page = self._ensure_page()
        code = script.strip()
        if code.startswith(("(", "function", "async ")):
            return page.evaluate(code)
        # Allow multi-line script with return, or direct JS expression
        if "return " in code and "\n" in code:
            return page.evaluate(f"() => {{\n{code}\n}}")
        return page.evaluate(f"() => ({code})")


    def scroll(self, delta_y: int = 500, selector: str = "") -> None:
        page = self._ensure_page()
        if selector:
            self._locator(page, selector).scroll_into_view_if_needed()
            return
        total = int(delta_y)
        profile = self.human_profile
        if not profile.get("enabled") or abs(total) < 60:
            page.mouse.wheel(0, total)
            return
        # 渐进滚动：真人不会一次滚到底，分段 + 随机间隔，最后一小段回弹更自然
        left = total
        while abs(left) > 0:
            self._check_stop()
            step = int(min(abs(left), random.randint(90, 220)) * (1 if left > 0 else -1))
            page.mouse.wheel(0, step)
            left -= step
            time.sleep(random.uniform(0.03, 0.09))

    def press_key(self, key: str) -> None:
        page = self._ensure_page()
        page.keyboard.press(key)

    def detection_report(self) -> dict[str, Any]:
        """环境体检：把风控实际能采集到的信号与风险项列出来（配置期自检用）。"""
        page = self._ensure_page()
        report = detection_report(page)
        report["mode"] = self._active_mode
        report["human_level"] = self.human_level
        report["stealth_level"] = self.stealth_level
        return report

    def list_tabs(self) -> list[dict[str, Any]]:
        self._ensure_page()
        pages = self._context.pages if self._context else []
        return [
            {"index": i, "title": p.title(), "url": p.url, "active": p == self._page}
            for i, p in enumerate(pages)
        ]

    def resolve_target_page(self, tab_index: Optional[int] = None, tab_match: str = "") -> dict[str, Any]:
        """Pin this session to the user-selected browser tab (index or title/url substring) and bring it to front."""
        self._ensure_page()
        pages = list(self._context.pages) if self._context else []
        if not pages:
            raise RuntimeError("浏览器中没有任何可用的标签页")

        target = None
        if tab_index is not None and str(tab_index) != "":
            try:
                idx = int(tab_index)
            except Exception:
                idx = -1
            if 0 <= idx < len(pages):
                target = pages[idx]
        if target is None and (tab_match or "").strip():
            needle = tab_match.strip().lower()
            for p in pages:
                try:
                    if needle in (p.title() or "").lower() or needle in (p.url or "").lower():
                        target = p
                        break
                except Exception:
                    continue
        if target is None:
            target = self._page or pages[-1]

        self._page = target
        self._followed_events = len(self._page_events)
        try:
            target.bring_to_front()
        except Exception:
            pass
        return {
            "index": pages.index(target) if target in pages else 0,
            "url": target.url,
            "title": target.title(),
        }


    def switch_tab(
        self,
        match: str = "",
        index: Optional[int] = None,
        new_url: str = "",
        close_current: bool = False,
    ) -> dict[str, Any]:
        cur = self._ensure_page()
        # 手动指定标签页后，同步「已跟随」标记，避免自动跟随又把页面抢回去
        self._followed_events = len(self._page_events)
        if close_current:
            try:
                if cur and not cur.is_closed():
                    cur.close()
            except Exception:
                pass
            remaining = [pg for pg in (self._context.pages if self._context else []) if not pg.is_closed()]
            if not remaining:
                self._page = self._context.new_page()
                self._followed_events = len(self._page_events)
                if new_url:
                    return self.goto(new_url)
                return {"url": self._page.url, "title": self._page.title(), "closed": True}
            self._page = remaining[-1]
            if not match and index is None and not new_url:
                try:
                    self._page.bring_to_front()
                except Exception:
                    pass
                return {"url": self._page.url, "title": self._page.title(), "closed": True}
        if new_url:
            self._page = self._context.new_page()
            self._followed_events = len(self._page_events)
            return self.goto(new_url)
        pages = [pg for pg in (self._context.pages if self._context else []) if not pg.is_closed()]
        if index is not None and 0 <= index < len(pages):
            self._page = pages[index]
            self._page.bring_to_front()
            return {"url": self._page.url, "title": self._page.title()}
        if match:
            m_low = match.lower()
            for p in pages:
                if m_low in p.title().lower() or m_low in p.url.lower():
                    self._page = p
                    self._page.bring_to_front()
                    return {"url": self._page.url, "title": self._page.title()}
        raise RuntimeError(f"未找到匹配的浏览器标签页: match='{match}', index={index}")

    def screenshot(self, path: str, full_page: bool = False) -> str:
        page = self._ensure_page()
        page.screenshot(path=path, full_page=full_page)
        return path

    def close(self) -> None:
        try:
            if self._active_mode == "persistent" and self._context:
                self._context.close()
            elif self._active_mode == "cdp" and self._browser:
                self._browser.close()  # Detaches CDP without killing user's Chrome!
        except Exception:
            pass
        try:
            if self._pw:
                self._pw.stop()
        except Exception:
            pass
        self._pw = None
        self._browser = None
        self._context = None
        self._page = None
        self._active_mode = None
        self._connection_key = None
        self._stealth_bound = False


def _verify_picked_selector(page: Any, selector: str, token: str) -> Optional[tuple[int, int]]:
    """用 Playwright 校验候选选择器：返回 (匹配数, 命中被拾取元素的下标)，无法解析/未命中返回 None。"""
    sel = (selector or "").strip()
    if not sel:
        return None
    try:
        loc = page.locator(WebSession._selector_query(sel))
        cnt = loc.count()
        if cnt <= 0:
            return None
        idx = loc.evaluate_all(
            "(els, t) => els.findIndex(e => e.getAttribute('data-af-pick') === t)", token
        )
        return int(cnt), int(idx)
    except Exception:
        return None


def pick_web_element_over_cdp(cdp_url: str = "http://127.0.0.1:9222", tab_index: Optional[int] = None) -> dict[str, Any]:
    """Attach temporarily to user's CDP Chrome/Edge and let them click any DOM element visually."""
    sess = WebSession(default_mode="cdp", default_cdp_url=cdp_url)
    page = None
    try:
        sess.connect(mode="cdp", cdp_url=cdp_url)
        if tab_index is not None:
            sess.switch_tab(index=tab_index)
        page = sess._ensure_page()
        page.bring_to_front()
        result = page.evaluate(PICKER_JS) or {"cancelled": True}
        if result.get("cancelled"):
            return result

        # 候选选择器逐个用 Playwright 校验（可穿透 open shadow root），优先取唯一命中的那个
        token = str(result.get("token") or "")
        candidates = [str(c).strip() for c in (result.get("candidates") or []) if str(c).strip()]
        chosen, chosen_count, verified, unique = "", 0, False, False
        for cand in candidates:
            info = _verify_picked_selector(page, cand, token)
            if not info or info[1] < 0:
                continue
            cnt, idx = info
            if cnt == 1:
                chosen, chosen_count, verified, unique = cand, cnt, True, True
                break
            if not chosen:
                nth = f"{cand} >> nth={idx}"
                chk = _verify_picked_selector(page, nth, token)
                if chk and chk[1] == 0:
                    chosen, verified = nth, True
                else:
                    chosen = cand
                chosen_count = cnt
        if not chosen and candidates:
            chosen, chosen_count = candidates[0], -1

        result["selector"] = chosen
        result["verified"] = verified
        result["unique"] = unique
        result["match_count"] = chosen_count
        return result
    finally:
        try:
            if page is not None and not page.is_closed():
                page.locator("[data-af-pick]").evaluate_all(
                    "(els) => els.forEach(e => e.removeAttribute('data-af-pick'))"
                )
        except Exception:
            pass
        sess.close()


def verify_web_selector_over_cdp(
    cdp_url: str = "http://127.0.0.1:9222",
    tab_index: Optional[int] = None,
    selector: str = "",
    parent_selector: str = "",
    parent_index: Optional[int] = None,
) -> dict[str, Any]:
    """配置期校验选择器：能否命中、是否可见、是否被遮挡，并在页面上绿色高亮 2.6 秒。"""
    sess = WebSession(default_mode="cdp", default_cdp_url=cdp_url, stealth_level="off")
    try:
        sess.connect(mode="cdp", cdp_url=cdp_url, stealth_level="off")
        if tab_index is not None:
            sess.switch_tab(index=tab_index)
        return sess.verify_selector(
            selector=selector, parent_selector=parent_selector, parent_index=parent_index
        )
    finally:
        sess.close()


def inspect_web_detection_over_cdp(
    cdp_url: str = "http://127.0.0.1:9222",
    tab_index: Optional[int] = None,
) -> dict[str, Any]:
    """配置期环境体检：按「站点实际能采集到的信号」给出风险项，不加任何伪装。"""
    sess = WebSession(default_mode="cdp", default_cdp_url=cdp_url, stealth_level="off")
    try:
        sess.connect(mode="cdp", cdp_url=cdp_url, stealth_level="off")
        if tab_index is not None:
            sess.switch_tab(index=tab_index)
        return sess.detection_report()
    finally:
        sess.close()


def pick_similar_web_elements_over_cdp(
    cdp_url: str = "http://127.0.0.1:9222",
    tab_index: Optional[int] = None,
) -> dict[str, Any]:
    """2-click interactive similar-card selector capturer over CDP (highlights ALL matched cards live!)."""
    sess = WebSession(default_mode="cdp", default_cdp_url=cdp_url)
    try:
        sess.connect(mode="cdp", cdp_url=cdp_url)
        if tab_index is not None:
            sess.switch_tab(index=tab_index)
        page = sess._ensure_page()
        page.bring_to_front()
        result = page.evaluate(SIMILAR_PICKER_JS)
        return result or {"cancelled": True}
    finally:
        sess.close()


def pick_list_items_over_cdp(
    cdp_url: str = "http://127.0.0.1:9222",
    tab_index: Optional[int] = None,
    tab_match: str = "",
    auto_hide_studio: bool = True,
    mode: str = "items",
    selector: str = "",
) -> dict[str, Any]:
    """
    Single-click list picker over CDP: activates the chosen tab, pops the browser window to the foreground
    (tucking Studio away), then live-highlights EVERY element the derived selector matches — exactly what the
    loop will iterate — before the user confirms.

    mode='inner'：在已保存的循环项内部再选一个「点击目标」（表格行 → 行内按钮），同样所见即所得。
    """
    sess = WebSession(default_mode="cdp", default_cdp_url=cdp_url)
    minimized_studio: list[int] = []
    try:
        sess.connect(mode="cdp", cdp_url=cdp_url)
        tab = sess.resolve_target_page(tab_index=tab_index, tab_match=tab_match)
        page = sess._ensure_page()

        # Pop the real browser window forward (tab title → browser process fallback) so picking is visible.
        try:
            from app.core.overlay_tools import _prepare_window_for_pick

            minimized_studio, resolved_hwnd, _title = _prepare_window_for_pick(
                window_title=str(tab.get("title") or "").strip(),
                auto_hide_studio=auto_hide_studio,
            )
            if not resolved_hwnd:
                for proc in ("msedge", "chrome"):
                    _m, resolved_hwnd, _t = _prepare_window_for_pick(
                        process_pattern=proc,
                        auto_hide_studio=False,
                    )
                    if resolved_hwnd:
                        break
        except Exception:
            minimized_studio = []

        try:
            page.bring_to_front()
        except Exception:
            pass

        result = page.evaluate(LIST_PICKER_JS, {"mode": mode, "selector": selector})
        out = result or {"cancelled": True}
        if not out.get("cancelled"):
            out["tab"] = tab
        return out
    finally:
        if minimized_studio:
            try:
                from app.core.overlay_tools import _restore_after_pick

                _restore_after_pick(minimized_studio)
            except Exception:
                pass
        sess.close()
