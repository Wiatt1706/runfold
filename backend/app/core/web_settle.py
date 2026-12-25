"""Web access restriction guard, action pacing, and bounded settle mixin for WebSession."""
from __future__ import annotations

import time
from typing import Any, Callable, Optional
from urllib.parse import urlsplit


class WebAccessRestricted(RuntimeError):
    """An explicit refusal must not be retried by a step or an enclosing loop."""

    def __init__(self, status: int | str) -> None:
        if isinstance(status, int):
            detail = "请求过于频繁" if status == 429 else "访问被拒绝"
            status = f"HTTP {status} {detail}"
        super().__init__(f"{status}，已停止本次运行。请人工检查访问权限和平台限额。")


class _WebSettleMixin:
    """Action rate pacing, refusal detection, XHR/DOM settle waits, and after-action tab following."""

    _NOISY_REQ_KEYWORDS = ("/log", "/monitor", "/collect", "/beacon", "/telemetry", "/heartbeat", "/ping", "mcs.snssdk", "mon.snssdk")

    def _clock(self) -> float:
        return time.monotonic()

    def wait_for_action_slot(self, interval_ms: int, sleep: Callable[[float], None], *,
                             limit: int = 0, stop_text: str = "") -> None:
        """Count attempts across loops, retries and subflows sharing this session."""
        self._check_stop()  # type: ignore[attr-defined]
        if limit and self._action_count >= limit:  # type: ignore[attr-defined]
            raise WebAccessRestricted(f"本次运行已达到网页动作上限（{limit} 次）")
        if interval_ms > 0 and self._last_action_at is not None:  # type: ignore[attr-defined]
            remaining = self._last_action_at + interval_ms / 1000 - self._clock()  # type: ignore[attr-defined]
            if remaining > 0:
                sleep(remaining)
        self.check_access(flush=True, stop_text=stop_text)
        self._action_count += 1  # type: ignore[attr-defined]
        self._last_action_at = self._clock()  # type: ignore[attr-defined]

    @staticmethod
    def _registrable_domain(host: str) -> str:
        h = (host or "").split(":", 1)[0].strip().lower().strip(".")
        if not h or h.replace(".", "").isdigit():
            return h
        parts = h.split(".")
        if len(parts) <= 2:
            return h
        if len(parts) >= 3 and parts[-2] in ("com", "net", "org", "gov", "edu", "co") and len(parts[-1]) == 2:
            return ".".join(parts[-3:])
        return ".".join(parts[-2:])

    @classmethod
    def _is_related_api_origin(cls, page_url: str, req_url: str) -> bool:
        cur_p = urlsplit(page_url)
        req_p = urlsplit(req_url)
        if not cur_p.netloc or not req_p.netloc:
            return True
        if (cur_p.scheme, cur_p.netloc) == (req_p.scheme, req_p.netloc):
            low_path = (req_p.path or "").lower()
            return not any(k in low_path for k in cls._NOISY_REQ_KEYWORDS)
        if cur_p.scheme != req_p.scheme:
            return False
        if cls._registrable_domain(cur_p.hostname or "") != cls._registrable_domain(req_p.hostname or ""):
            return False
        low_full = f"{req_p.netloc}{req_p.path}".lower()
        return not any(k in low_full for k in cls._NOISY_REQ_KEYWORDS)

    def _observe_request(self, request: Any) -> None:
        try:
            kind = request.resource_type
            if kind not in ("xhr", "fetch", "document"):
                return
            if self._page is None or request.frame != self._page.main_frame:  # type: ignore[attr-defined]
                return
            if not self._is_related_api_origin(self._page.url, request.url):  # type: ignore[attr-defined]
                return
            self._req_seq += 1  # type: ignore[attr-defined]
            self._inflight_requests[id(request)] = self._clock()  # type: ignore[attr-defined]
        except Exception:
            return

    def _observe_request_end(self, request: Any) -> None:
        try:
            self._inflight_requests.pop(id(request), None)  # type: ignore[attr-defined]
        except Exception:
            pass

    def _active_inflight_count(self, max_age_sec: float = 3.5) -> int:
        now = self._clock()
        stale = [k for k, ts in self._inflight_requests.items() if (now - ts) > max_age_sec]  # type: ignore[attr-defined]
        for k in stale:
            self._inflight_requests.pop(k, None)  # type: ignore[attr-defined]
        return len(self._inflight_requests)  # type: ignore[attr-defined]

    def wait_for_settled(
        self,
        page: Any,
        timeout_ms: int = 3500,
        *,
        wait_network: bool = True,
        min_quiet_ms: int = 100,
    ) -> None:
        """
        有界页面收敛等待：确保文档加载完成、同源在途请求落定且 DOM 渲染不再剧烈跳动。
        不会像 networkidle 那样被视频流/长轮询/统计心跳拖到硬超时，同时对 Mock 测试页零侵入。
        """
        if page is None:
            return
        try:
            if page.is_closed():
                return
        except Exception:
            return

        probe_js = """() => ({
            ready: document.readyState,
            len: document.body ? (document.body.innerText || '').length : 0,
            h: document.documentElement ? document.documentElement.scrollHeight : 0,
        })"""
        try:
            first = page.evaluate(probe_js)
        except Exception:
            return
        if not isinstance(first, dict):
            return

        budget = max(0.2, min(4.5, int(timeout_ms) / 1000.0))
        deadline = self._clock() + budget
        quiet_sec = max(0.06, min(0.25, min_quiet_ms / 1000.0))

        while self._clock() < deadline and first.get("ready") == "loading":
            self._check_stop()  # type: ignore[attr-defined]
            time.sleep(0.06)
            try:
                nxt = page.evaluate(probe_js)
                if isinstance(nxt, dict):
                    first = nxt
            except Exception:
                break

        if wait_network:
            net_deadline = min(deadline, self._clock() + min(2.6, budget * 0.7))
            while self._clock() < net_deadline:
                self._check_stop()  # type: ignore[attr-defined]
                try:
                    page.wait_for_timeout(0)
                except Exception:
                    break
                if self._active_inflight_count() == 0:
                    break
                time.sleep(0.06)

        prev = first
        stable_hits = 0
        dom_deadline = min(deadline, self._clock() + min(1.4, budget * 0.5))
        while self._clock() < dom_deadline:
            self._check_stop()  # type: ignore[attr-defined]
            time.sleep(quiet_sec)
            try:
                cur = page.evaluate(probe_js)
            except Exception:
                break
            if not isinstance(cur, dict):
                break
            len_diff = abs(int(cur.get("len", 0)) - int(prev.get("len", 0)))
            h_diff = abs(int(cur.get("h", 0)) - int(prev.get("h", 0)))
            if len_diff <= 12 and h_diff <= 16 and (not wait_network or self._active_inflight_count() == 0):
                stable_hits += 1
                if stable_hits >= 1:
                    break
            else:
                stable_hits = 0
            prev = cur

    def _observe_response(self, response: Any) -> None:
        if response.status not in (403, 429) or self._restricted_status:  # type: ignore[attr-defined]
            return
        try:
            frame = response.request.frame
            if self._page is None or frame != self._page.main_frame:  # type: ignore[attr-defined]
                return
            kind = response.request.resource_type
            if kind == "document" or (
                kind in ("xhr", "fetch") and urlsplit(response.url)[:2] == urlsplit(self._page.url)[:2]  # type: ignore[attr-defined]
            ):
                self._restricted_status = response.status  # type: ignore[attr-defined]
        except Exception:
            return

    def check_access(self, *, flush: bool = False, stop_text: Optional[str] = None) -> None:
        if stop_text is not None:
            self._stop_text = stop_text  # type: ignore[attr-defined]
        if flush and not self._restricted_status and self._page and not self._page.is_closed():  # type: ignore[attr-defined]
            try:
                self._page.wait_for_timeout(0)  # type: ignore[attr-defined]
            except Exception:
                if not self._page.is_closed() and not self._restricted_status:  # type: ignore[attr-defined]
                    raise
        if self._restricted_status:  # type: ignore[attr-defined]
            raise WebAccessRestricted(self._restricted_status)  # type: ignore[attr-defined]
        if not stop_text or not self._page or self._page.is_closed():  # type: ignore[attr-defined]
            return
        phrases = [line.strip() for line in stop_text.splitlines()]
        if not any(phrases):
            return
        try:
            hit = self._page.evaluate(r"""phrases => {
                const normalize = s => s.replace(/\s+/g, '').toLowerCase()
                const text = normalize(document.body?.innerText || '')
                return phrases.findIndex(p => normalize(p) && text.includes(normalize(p)))
            }""", phrases)  # type: ignore[attr-defined]
        except Exception as exc:
            raise WebAccessRestricted("无法检查当前页面的停止提示词") from exc
        if self._restricted_status:  # type: ignore[attr-defined]
            raise WebAccessRestricted(self._restricted_status)  # type: ignore[attr-defined]
        if hit >= 0:
            raise WebAccessRestricted(f"当前页面命中第 {hit + 1} 条停止提示词")

    def _settle_after_action(
        self,
        page: Any,
        url_before: str,
        pages_before: int,
        events_before: int,
        req_seq_before: int,
        remaining_ms: int,
    ) -> bool:
        """
        动作（点击/回车提交）后统一收敛：
        - 若弹出新标签页 → 自动切过去并等待页面/请求就绪
        - 若同页发生 URL 跳转或触发了同源 XHR/fetch → 等待加载与渲染收敛再放行下一步
        """
        opened_new_tab = False
        new_page = None
        url_changed = False
        req_started = self._req_seq > req_seq_before  # type: ignore[attr-defined]

        if self._context is not None:  # type: ignore[attr-defined]
            end = self._clock() + 0.36
            while self._clock() < end:
                if len(self._page_events) > events_before:  # type: ignore[attr-defined]
                    new_page = self._page_events[-1]  # type: ignore[attr-defined]
                    break
                try:
                    pages = self._context.pages  # type: ignore[attr-defined]
                    if len(pages) > pages_before:
                        new_page = pages[-1]
                        break
                except Exception:
                    break
                try:
                    if page.url != url_before:
                        url_changed = True
                        break
                except Exception:
                    pass
                if self._req_seq > req_seq_before:  # type: ignore[attr-defined]
                    req_started = True
                time.sleep(0.03)

        def _adopt_new_page(pg: Any) -> bool:
            try:
                self._page = pg  # type: ignore[attr-defined]
                self._page.wait_for_load_state("domcontentloaded", timeout=remaining_ms)  # type: ignore[attr-defined]
                self.wait_for_settled(self._page, timeout_ms=min(3500, remaining_ms))  # type: ignore[attr-defined]
            except Exception:
                pass
            try:
                self._page.bring_to_front()  # type: ignore[attr-defined]
            except Exception:
                pass
            self._followed_events = len(self._page_events)  # type: ignore[attr-defined]
            return True

        if new_page is not None:
            return _adopt_new_page(new_page)

        try:
            url_changed = url_changed or (page.url != url_before)
        except Exception:
            pass
        if url_changed:
            try:
                page.wait_for_load_state("domcontentloaded", timeout=min(5000, remaining_ms))
            except Exception:
                pass
            self.wait_for_settled(page, timeout_ms=min(3500, remaining_ms))
        elif req_started or self._active_inflight_count() > 0:
            self.wait_for_settled(page, timeout_ms=min(3000, remaining_ms))

        if self._context is not None:  # type: ignore[attr-defined]
            late_page = None
            if len(self._page_events) > events_before:  # type: ignore[attr-defined]
                late_page = self._page_events[-1]  # type: ignore[attr-defined]
            else:
                try:
                    pages = self._context.pages  # type: ignore[attr-defined]
                    if len(pages) > pages_before:
                        late_page = pages[-1]
                except Exception:
                    late_page = None
            if late_page is not None and late_page is not page:
                return _adopt_new_page(late_page)

        return opened_new_tab

    def _check_until_condition(self, page: Any, until_selector: str, until_state: str = "visible") -> bool:
        """Check if `until_selector` has reached `until_state` (visible | hidden | attached | detached)."""
        sel = str(until_selector or "").strip()
        if not sel:
            return True
        st = str(until_state or "visible").strip().lower()
        main, frames = self._scopes_for(page, sel)  # type: ignore[attr-defined]
        scopes = [main] + frames
        total_cnt = 0
        any_visible = False
        for base, _lbl, _s in scopes:
            try:
                cnt = base.count()
            except Exception:
                continue
            if cnt <= 0:
                continue
            total_cnt += cnt
            vis, status = self._first_visible_with_status(base)  # type: ignore[attr-defined]
            if (vis is not None and status == "visible") or status == "unknown":
                any_visible = True
                if st in ("visible", "attached"):
                    return True
        if st == "visible":
            return any_visible
        if st == "attached":
            return total_cnt > 0
        if st == "detached":
            return total_cnt == 0
        return not any_visible
