"""Web list scanning, card clicking, highlight overlays, and safe list-return mixin for WebSession."""
from __future__ import annotations

import itertools
import random
import time
from typing import Any, Optional
from urllib.parse import urlsplit

from app.core.stealth import human_click, human_move_to
from app.core.web_lists import LIST_HIGHLIGHT_JS, _LIST_SCAN_JS
from app.core.web_settle import WebAccessRestricted

_UID_SEQ = itertools.count()


class _WebListOpsMixin:
    """List item scanning, uid-pinned clicks, aligned scrolling, and modal/tab return logic."""

    def _all_locator(self, page: Any, selector: str) -> Any:
        sel = (selector or "").strip()
        return page.locator(f"xpath={sel}") if sel.startswith(("//", "(//")) else page.locator(sel)

    def _uid_locator(self, page: Any, uid: str) -> Any:
        loc = page.locator(f'[data-af-uid="{uid}"]')
        return loc.first if loc.count() > 0 else None

    def query_list_items(self, selector: str) -> list[dict[str, Any]]:
        """Atomically snapshot ALL rendered items matching `selector` in ONE round-trip."""
        page = self._ensure_page()  # type: ignore[attr-defined]
        sel = (selector or "").strip()
        if not sel:
            return []
        uid_prefix = f"af{int(time.time() * 1000) % 100000000}_{next(_UID_SEQ)}"
        try:
            result = page.evaluate(_LIST_SCAN_JS, [sel, uid_prefix])
        except Exception as e:
            raise RuntimeError(f"列表选择器无法解析：{sel}（{e}）")

        raw_items = (result or {}).get("items") or []
        return [it for it in raw_items if it.get("visible")]

    def center_nth(self, selector: str, index: int, uid: str = "") -> dict[str, int]:
        """Scroll a card to viewport center WITHOUT clicking it (for in-card multi-field fill!)."""
        page = self._ensure_page()  # type: ignore[attr-defined]
        loc = self._uid_locator(page, uid) if uid else None
        if loc is None:
            loc = self._all_locator(page, selector).nth(int(index))
        try:
            rect = loc.evaluate(
                """(el) => {
                  el.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'instant' });
                  const r = el.getBoundingClientRect();
                  return { left: Math.round(r.left), top: Math.round(r.top), width: Math.round(r.width), height: Math.round(r.height) };
                }"""
            )
            time.sleep(0.10)
            return rect or {"left": 0, "top": 0, "width": 0, "height": 0}
        except Exception:
            return {"left": 0, "top": 0, "width": 0, "height": 0}

    def click_nth(self, selector: str, index: int, timeout_ms: int = 10000, uid: str = "", inner: str = "") -> dict[str, Any]:
        """Click one list item, preferring its `data-af-uid` token over its positional index."""
        page = self._ensure_page()  # type: ignore[attr-defined]
        url_before = ""
        try:
            url_before = page.url
        except Exception:
            pass
        prev_pages = list(self._context.pages) if self._context else [page]  # type: ignore[attr-defined]
        events_before = len(self._page_events)  # type: ignore[attr-defined]
        req_seq_before = self._req_seq  # type: ignore[attr-defined]
        loc = self._uid_locator(page, uid) if uid else None
        method = "uid"
        if loc is None:
            method = "index"
            loc = self._all_locator(page, selector).nth(int(index))
        inner_used = False
        item_loc = loc
        if inner:
            try:
                sub = item_loc.locator(self._selector_query(inner.strip()))  # type: ignore[attr-defined]
                if sub.count() > 0:
                    vis_sub = self._first_visible(sub)  # type: ignore[attr-defined]
                    loc = vis_sub if vis_sub is not None else sub.first
                    inner_used = True
            except Exception:
                pass
        allow_dispatch = self.stealth_level != "strict"  # type: ignore[attr-defined]
        deadline = self._clock() + max(1000, int(timeout_ms)) / 1000.0  # type: ignore[attr-defined]
        try:
            click_method = self._click_verified_locator(loc, timeout_ms, deadline=deadline, allow_dispatch=allow_dispatch)
        except WebAccessRestricted:
            raise
        except Exception:
            self.check_access()  # type: ignore[attr-defined]
            if not inner_used:
                raise
            click_method = self._click_verified_locator(item_loc, timeout_ms, deadline=deadline, allow_dispatch=allow_dispatch)
            inner_used = False

        opened_new_tab = self._settle_after_action(  # type: ignore[attr-defined]
            page, url_before, len(prev_pages), events_before, req_seq_before, max(1500, int(timeout_ms))
        )
        return {
            "index": index,
            "method": method,
            "inner": inner_used,
            "click_method": click_method,
            "opened_new_tab": opened_new_tab,
            "url": self._page.url if self._page else "",  # type: ignore[attr-defined]
        }

    def _click_verified_locator(
        self,
        loc: Any,
        timeout_ms: int,
        *,
        deadline: float,
        allow_dispatch: bool = True,
    ) -> str:
        """先滚动稳定并过遮挡/命中校验，再决定拟人坐标点击还是安全降级。"""
        profile = self.human_profile  # type: ignore[attr-defined]
        self._wait_element_stable(loc, deadline=deadline)  # type: ignore[attr-defined]
        hit = self._verify_hit(loc, profile)  # type: ignore[attr-defined]
        if not hit.get("ok"):
            hit = self._hoverthen_recheck(loc, profile, hit, deadline=deadline)  # type: ignore[attr-defined]
        if hit.get("reason") == "not_visible":
            raise RuntimeError("列表目标当前不可见")
        if hit.get("ok") and hit.get("box") and profile.get("enabled"):
            try:
                box = hit.get("box") or {}
                point = (
                    float(box.get("x", 0)) + float(box.get("width", 0)) * float(hit.get("fx", 0.5)),
                    float(box.get("y", 0)) + float(box.get("height", 0)) * float(hit.get("fy", 0.5)),
                )
                pos = human_click(self._page, box, profile, start=self._cursor, point=point)  # type: ignore[attr-defined]
                self._cursor = (pos.get("x"), pos.get("y"))  # type: ignore[attr-defined]
                return "human"
            except Exception:
                pass
        if not hit.get("ok") and not allow_dispatch:
            occluder = hit.get("occluder") or hit.get("reason") or "未知浮层"
            raise RuntimeError(f"列表点击被「{occluder}」遮挡（严格模式已禁用 DOM 事件兜底）")
        return self._click_locator(
            loc,
            max(1500, int((deadline - self._clock()) * 1000)),  # type: ignore[attr-defined]
            allow_dispatch=allow_dispatch,
            use_human=False,
            pre_scrolled=bool(hit.get("ok")),
        )

    def _click_locator(
        self,
        loc: Any,
        timeout_ms: int,
        button: str = "left",
        clicks: int = 1,
        force: bool = False,
        allow_dispatch: bool = True,
        use_human: bool = True,
        pre_scrolled: bool = False,
    ) -> str:
        """点击一个定位器，并在被固定列 / 浮层遮挡时逐级降级。"""
        if not pre_scrolled:
            self._wait_element_stable(loc)  # type: ignore[attr-defined]

        self.check_access()  # type: ignore[attr-defined]
        n = max(1, int(clicks or 1))
        profile = self.human_profile  # type: ignore[attr-defined]

        def _act(frc: bool, budget: int) -> None:
            self.check_access()  # type: ignore[attr-defined]
            if n == 2:
                loc.dblclick(button=button, force=frc, timeout=budget)
            else:
                loc.click(button=button, click_count=n, force=frc, timeout=budget)

        if force:
            try:
                _act(True, timeout_ms)
                return "force"
            except Exception:
                if not allow_dispatch:
                    raise
            self.check_access()  # type: ignore[attr-defined]
            loc.dispatch_event("click")
            return "dispatch"

        if use_human and profile.get("enabled"):
            try:
                hit = self._verify_hit(loc, profile)  # type: ignore[attr-defined]
                box = hit.get("box") or {}
                if hit.get("ok") and box and float(box.get("width") or 0) > 0 and float(box.get("height") or 0) > 0:
                    point = (
                        float(box.get("x", 0)) + float(box.get("width", 0)) * float(hit.get("fx", 0.5)),
                        float(box.get("y", 0)) + float(box.get("height", 0)) * float(hit.get("fy", 0.5)),
                    )
                    pos = human_click(
                        self._page, box, profile, button=button, clicks=n, start=self._cursor, point=point  # type: ignore[attr-defined]
                    )
                    self._cursor = (pos.get("x"), pos.get("y"))  # type: ignore[attr-defined]
                    return "human"
            except Exception:
                pass

        try:
            _act(False, timeout_ms)
            return "click"
        except Exception as err:
            occluded = any(k in str(err).lower() for k in ("intercept", "obscured", "pointer events"))

        ways = ("force", "dispatch") if (not occluded or not allow_dispatch) else ("dispatch", "force")
        last_err = ""
        for way in ways:
            self.check_access()  # type: ignore[attr-defined]
            if way == "dispatch" and not allow_dispatch:
                continue
            try:
                if way == "force":
                    _act(True, min(timeout_ms, 2000))
                else:
                    loc.dispatch_event("click")
                return way
            except Exception as e:
                last_err = str(e)
        raise RuntimeError(f"元素存在但无法点击（可能被遮挡或不可用）：{last_err}")

    def highlight_list_items(self, marks: list[dict[str, Any]], duration_ms: int = 6000) -> dict[str, Any]:
        """Draw pass / filtered-out marks over live list items inside the page (config-time preview)."""
        page = self._ensure_page()  # type: ignore[attr-defined]
        try:
            res = page.evaluate(LIST_HIGHLIGHT_JS, {"marks": marks, "duration_ms": int(duration_ms)})
            return res or {"drawn": 0, "pass": 0, "fail": 0}
        except Exception as e:
            raise RuntimeError(f"页面内高亮失败：{e}")

    def clear_list_highlight(self) -> None:
        try:
            self._ensure_page().evaluate("() => { const el = document.getElementById('__af_list_hl__'); if (el) el.remove(); }")  # type: ignore[attr-defined]
        except Exception:
            pass

    def park_mouse_neutral(self) -> None:
        """将鼠标平滑移出卡片区到安全留白区（避开固定 (2,2) 瞬移特征，消除 CSS :hover 浮层遮挡）。"""
        try:
            page = self._ensure_page()  # type: ignore[attr-defined]
            if self._cursor and 6 <= self._cursor[0] <= 42 and 48 <= self._cursor[1] <= 180:  # type: ignore[attr-defined]
                return
            nx = round(random.uniform(10.0, 32.0), 1)
            ny = round(random.uniform(58.0, 150.0), 1)
            profile = self.human_profile  # type: ignore[attr-defined]
            if profile.get("enabled") and self._cursor:  # type: ignore[attr-defined]
                small_prof = {**profile, "max_steps": min(4, int(profile.get("max_steps") or 3))}
                self._cursor = human_move_to(page, nx, ny, small_prof, start=self._cursor)  # type: ignore[attr-defined]
            else:
                page.mouse.move(nx, ny)
                self._cursor = (nx, ny)  # type: ignore[attr-defined]
        except Exception:
            pass

    def scroll_list_aligned(self, selector: str = "", delta_y: int = 0) -> bool:
        """优先用真实鼠标滚轮分段自然滚动列表容器，无法由滚轮驱动再降级 scrollBy。"""
        page = self._ensure_page()  # type: ignore[attr-defined]
        try:
            info = page.evaluate(
                """([sel, dy]) => {
                  let scroller = null;
                  if (sel) {
                    let el = null;
                    if (sel.startsWith('//') || sel.startsWith('(//')) {
                      try {
                        const snap = document.evaluate(sel, document, null, XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null);
                        if (snap.snapshotLength > 0) el = snap.snapshotItem(0);
                      } catch (e) { el = null; }
                    } else {
                      try { el = document.querySelector(sel); } catch (e) { el = null; }
                    }
                    let cur = el ? el.parentElement : null;
                    while (cur && cur !== document.body && cur !== document.documentElement) {
                      const st = getComputedStyle(cur);
                      if ((st.overflowY === 'auto' || st.overflowY === 'scroll') && cur.scrollHeight > cur.clientHeight + 8) {
                        scroller = cur;
                        break;
                      }
                      cur = cur.parentElement;
                    }
                  }
                  if (scroller) {
                    const r = scroller.getBoundingClientRect();
                    const step = dy > 0 ? Math.min(dy, Math.round(scroller.clientHeight * 0.72)) : Math.round(scroller.clientHeight * 0.65);
                    return {
                      isWindow: false,
                      before: scroller.scrollTop,
                      step: Math.max(120, step),
                      ax: Math.round(r.left + Math.max(20, r.width * 0.5)),
                      ay: Math.round(r.top + Math.max(20, r.height * 0.5)),
                    };
                  }
                  const step = dy > 0 ? Math.min(dy, Math.round(window.innerHeight * 0.72)) : Math.round(window.innerHeight * 0.65);
                  return {
                    isWindow: true,
                    before: window.scrollY,
                    step: Math.max(120, step),
                    ax: Math.round(window.innerWidth * 0.5),
                    ay: Math.round(window.innerHeight * 0.5),
                  };
                }""",
                [selector.strip(), int(delta_y)],
            )
            if not isinstance(info, dict):
                self.scroll(delta_y=delta_y or 480)  # type: ignore[attr-defined]
                return True

            step = int(info.get("step") or 480)
            before = float(info.get("before") or 0)
            ax = float(info.get("ax") or 400) + random.uniform(-35, 35)
            ay = float(info.get("ay") or 350) + random.uniform(-25, 25)
            profile = self.human_profile  # type: ignore[attr-defined]
            if profile.get("enabled"):
                move_prof = {**profile, "max_steps": min(5, int(profile.get("max_steps") or 4))}
                self._cursor = human_move_to(page, ax, ay, move_prof, start=self._cursor)  # type: ignore[attr-defined]
            else:
                page.mouse.move(ax, ay)
                self._cursor = (ax, ay)  # type: ignore[attr-defined]

            left = step
            while left > 0:
                self._check_stop()  # type: ignore[attr-defined]
                chunk = min(left, random.randint(110, 230))
                page.mouse.wheel(0, chunk)
                left -= chunk
                time.sleep(random.uniform(0.025, 0.065))

            time.sleep(0.08)
            after = page.evaluate(
                """([sel, isWin]) => {
                  if (isWin) return window.scrollY;
                  let el = null;
                  if (sel) {
                    if (sel.startsWith('//') || sel.startsWith('(//')) {
                      try { el = document.evaluate(sel, document, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue; } catch (e) {}
                    } else {
                      try { el = document.querySelector(sel); } catch (e) {}
                    }
                  }
                  let cur = el ? el.parentElement : null;
                  while (cur && cur !== document.body && cur !== document.documentElement) {
                    const st = getComputedStyle(cur);
                    if ((st.overflowY === 'auto' || st.overflowY === 'scroll') && cur.scrollHeight > cur.clientHeight + 8) {
                      return cur.scrollTop;
                    }
                    cur = cur.parentElement;
                  }
                  return window.scrollY;
                }""",
                [selector.strip(), bool(info.get("isWindow"))],
            )
            if isinstance(after, (int, float)) and abs(float(after) - before) > 2:
                return True

            moved = page.evaluate(
                """([sel, step, isWin]) => {
                  if (isWin) {
                    const b = window.scrollY;
                    window.scrollBy({ top: step, behavior: 'instant' });
                    return Math.abs(window.scrollY - b) > 2;
                  }
                  let el = null;
                  if (sel) {
                    if (sel.startsWith('//') || sel.startsWith('(//')) {
                      try { el = document.evaluate(sel, document, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue; } catch (e) {}
                    } else {
                      try { el = document.querySelector(sel); } catch (e) {}
                    }
                  }
                  let cur = el ? el.parentElement : null;
                  while (cur && cur !== document.body && cur !== document.documentElement) {
                    const st = getComputedStyle(cur);
                    if ((st.overflowY === 'auto' || st.overflowY === 'scroll') && cur.scrollHeight > cur.clientHeight + 8) {
                      const b = cur.scrollTop;
                      cur.scrollBy({ top: step, behavior: 'instant' });
                      return Math.abs(cur.scrollTop - b) > 2;
                    }
                    cur = cur.parentElement;
                  }
                  return false;
                }""",
                [selector.strip(), step, bool(info.get("isWindow"))],
            )
            return bool(moved)
        except Exception:
            self.scroll(delta_y=delta_y or 480)  # type: ignore[attr-defined]
            return True

    def return_to_list_page(
        self,
        list_page: Any,
        return_mode: str = "none",
        *,
        known_pages: Optional[set[Any]] = None,
        list_url_before: str = "",
    ) -> dict[str, Any]:
        """Cleanly return to `list_page` after finishing one card."""
        if return_mode not in ("close_new_tab", "browser_back", "auto"):
            return {"closed_tabs": 0, "went_back": False, "dismissed_modal": False}

        closed_tabs = 0
        went_back = False
        dismissed_modal = False
        extra_pages: list[Any] = []
        if self._context is not None and known_pages is not None:  # type: ignore[attr-defined]
            try:
                for pg in list(self._context.pages):  # type: ignore[attr-defined]
                    if pg is not list_page and pg not in known_pages:
                        extra_pages.append(pg)
            except Exception:
                pass
        if not extra_pages and self._page and list_page and self._page != list_page:  # type: ignore[attr-defined]
            extra_pages.append(self._page)  # type: ignore[attr-defined]

        for pg in reversed(extra_pages):
            try:
                if not pg.is_closed():
                    pg.close()
                    closed_tabs += 1
            except Exception:
                pass

        if list_page is not None:
            try:
                if not list_page.is_closed():
                    self._page = list_page  # type: ignore[attr-defined]
                    self._followed_events = len(self._page_events)  # type: ignore[attr-defined]
                    list_page.bring_to_front()
            except Exception:
                self._page = list_page  # type: ignore[attr-defined]

        def _safe_url(pg: Any) -> str:
            try:
                u = pg.url
                return u if isinstance(u, str) else ""
            except Exception:
                return ""

        def _same_path(u1: str, u2: str) -> bool:
            if not u1 or not u2:
                return False
            p1, p2 = urlsplit(u1), urlsplit(u2)
            return (p1.scheme, p1.netloc, p1.path.rstrip("/")) == (p2.scheme, p2.netloc, p2.path.rstrip("/"))

        page = list_page if list_page is not None else self._ensure_page()  # type: ignore[attr-defined]
        cur_u = _safe_url(page) if page is not None else ""
        url_changed = bool(list_url_before and cur_u and cur_u != list_url_before)
        same_path_modal = bool(return_mode == "auto" and url_changed and _same_path(cur_u, list_url_before))

        if same_path_modal and page is not None:
            kb = getattr(page, "keyboard", None)
            if kb is not None and callable(getattr(kb, "press", None)):
                for _ in range(2):
                    try:
                        kb.press("Escape")
                    except Exception:
                        break
                    wait_end = self._clock() + 0.42  # type: ignore[attr-defined]
                    while self._clock() < wait_end:  # type: ignore[attr-defined]
                        now_u = _safe_url(page)
                        if now_u and now_u != cur_u and _same_path(now_u, list_url_before):
                            dismissed_modal = True
                            cur_u = now_u
                            break
                        time.sleep(0.06)
                    if dismissed_modal:
                        self.wait_for_settled(page, timeout_ms=1500)  # type: ignore[attr-defined]
                        break

        need_back = return_mode == "browser_back"
        if return_mode == "auto" and not dismissed_modal and list_url_before:
            cur_u = _safe_url(page) if page is not None else ""
            if cur_u and cur_u != list_url_before:
                need_back = True

        if need_back and page is not None:
            try:
                page.go_back(wait_until="domcontentloaded", timeout=10000)
                went_back = True
                self.wait_for_settled(page, timeout_ms=2500)  # type: ignore[attr-defined]
            except Exception:
                pass
            if return_mode == "auto" and list_url_before:
                after_u = _safe_url(page)
                if after_u and not _same_path(after_u, list_url_before):
                    try:
                        page.goto(list_url_before, wait_until="domcontentloaded", timeout=15000)
                        self.wait_for_settled(page, timeout_ms=2500)  # type: ignore[attr-defined]
                    except Exception:
                        pass
            if list_page is not None:
                try:
                    if not list_page.is_closed():
                        self._page = list_page  # type: ignore[attr-defined]
                        self._followed_events = len(self._page_events)  # type: ignore[attr-defined]
                        list_page.bring_to_front()
                except Exception:
                    pass

        return {"closed_tabs": closed_tabs, "went_back": went_back, "dismissed_modal": dismissed_modal}
