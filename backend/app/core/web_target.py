"""Element targeting, iframe scoping, visibility/occlusion probing, and selector verification mixin."""
from __future__ import annotations

import random
import time
from typing import Any, Optional

from app.core.stealth import VERIFY_SELECTOR_JS, point_in_box, probe_element


class _WebTargetMixin:
    """Resolves CSS/XPath targets across main frame and child iframes with top-level hit verification."""

    MAX_FRAME_SCAN = 10

    @staticmethod
    def _selector_query(sel: str) -> str:
        """XPath 选择器补上引擎前缀，避免被当作 CSS 解析。"""
        return f"xpath={sel}" if sel.startswith(("//", "(//", "/html")) else sel

    def _locator_all(
        self,
        page: Any,
        selector: str,
        parent_selector: str = "",
        parent_index: Optional[int] = None,
        parent_uid: str = "",
    ) -> Any:
        sel = selector.strip()
        if parent_uid:
            uid_loc = self._uid_locator(page, parent_uid)  # type: ignore[attr-defined]
            if uid_loc is not None:
                return uid_loc.locator(self._selector_query(sel))
        if parent_selector and parent_index is not None:
            psel = parent_selector.strip()
            pbase = page.locator(self._selector_query(psel))
            proot = pbase.nth(int(parent_index))
            return proot.locator(self._selector_query(sel))
        return page.locator(self._selector_query(sel))

    def _locator(
        self,
        page: Any,
        selector: str,
        parent_selector: str = "",
        parent_index: Optional[int] = None,
        parent_uid: str = "",
    ) -> Any:
        return self._locator_all(
            page, selector, parent_selector=parent_selector, parent_index=parent_index, parent_uid=parent_uid
        ).first

    def _scopes_for(
        self,
        page: Any,
        selector: str,
        parent_selector: str = "",
        parent_index: Optional[int] = None,
        parent_uid: str = "",
    ) -> tuple[tuple[Any, str, str], list[tuple[Any, str, str]]]:
        """返回 (主页面作用域, [内嵌框架作用域])；限定卡片时不跨框架。"""
        main = (
            self._locator_all(page, selector, parent_selector=parent_selector, parent_index=parent_index, parent_uid=parent_uid),
            "主页面",
            selector,
        )
        frames: list[tuple[Any, str, str]] = []
        if parent_uid or (parent_selector and parent_index is not None):
            return main, frames
        sel = selector.strip()
        try:
            candidates = [f for f in page.frames if f is not page.main_frame and f.parent_frame is not None]
        except Exception:
            return main, frames
        for fr in candidates[: self.MAX_FRAME_SCAN]:
            try:
                frames.append((fr.locator(self._selector_query(sel)), f"框架 {fr.url[:60] or fr.name or '?'}", selector))
            except Exception:
                continue
        return main, frames

    @staticmethod
    def _first_visible_with_status(loc: Any) -> tuple[Any, str]:
        """
        一次往返找出第一个「可见且处于顶层未被浮层/弹窗遮挡」的匹配：
        - 优先返回视口内且 elementFromPoint 命中的元素（"visible"）
        - 其次返回视口外可见元素（需滚动，"visible"）
        - 仅当所有可见元素都被上层弹窗/遮罩挡住时才返回 ("occluded")，防止误点弹窗底下的背景链接
        - 兼容单测 Mock 返回整数索引的旧协议
        """
        try:
            res = loc.evaluate_all(
                """els => {
                    const vw = window.innerWidth || document.documentElement.clientWidth || 0;
                    const vh = window.innerHeight || document.documentElement.clientHeight || 0;
                    let offscreenIdx = -1;
                    let occludedIdx = -1;
                    for (let i = 0; i < els.length; i++) {
                        const e = els[i];
                        const r = e.getBoundingClientRect();
                        if (r.width <= 0 || r.height <= 0) continue;
                        const s = getComputedStyle(e);
                        if (s.visibility === 'hidden' || s.display === 'none' || s.opacity === '0') continue;
                        if (e.disabled === true || e.getAttribute('aria-disabled') === 'true') continue;
                        const inView = r.right > 1 && r.bottom > 1 && r.left < vw - 1 && r.top < vh - 1;
                        if (!inView) {
                            if (offscreenIdx < 0) offscreenIdx = i;
                            continue;
                        }
                        const cx = Math.min(vw - 2, Math.max(1, r.left + r.width * 0.5));
                        const cy = Math.min(vh - 2, Math.max(1, r.top + r.height * 0.5));
                        const hit = document.elementFromPoint(cx, cy);
                        if (hit && (hit === e || e.contains(hit) || hit.contains(e))) {
                            return { idx: i, status: 'top' };
                        }
                        const lx = Math.min(vw - 2, Math.max(1, r.left + Math.min(12, r.width * 0.25)));
                        const ly = Math.min(vh - 2, Math.max(1, r.top + Math.min(12, r.height * 0.25)));
                        const hit2 = document.elementFromPoint(lx, ly);
                        if (hit2 && (hit2 === e || e.contains(hit2) || hit2.contains(e))) {
                            return { idx: i, status: 'top' };
                        }
                        if (occludedIdx < 0) occludedIdx = i;
                    }
                    if (offscreenIdx >= 0) return { idx: offscreenIdx, status: 'offscreen' };
                    if (occludedIdx >= 0) return { idx: occludedIdx, status: 'occluded' };
                    return { idx: -1, status: 'hidden' };
                }"""
            )
        except Exception:
            return None, "unknown"
        if isinstance(res, dict):
            idx_val = res.get("idx", -1)
            st = str(res.get("status") or "hidden")
            if isinstance(idx_val, bool) or not isinstance(idx_val, (int, float)):
                return None, "unknown"
            i = int(idx_val)
            if i < 0:
                return None, "hidden"
            if st == "occluded":
                return loc.nth(i), "occluded"
            return loc.nth(i), "visible"
        if isinstance(res, bool) or not isinstance(res, (int, float)):
            return None, "unknown"
        i = int(res)
        return (loc.nth(i), "visible") if i >= 0 else (None, "hidden")

    @classmethod
    def _first_visible(cls, loc: Any) -> Any:
        found, status = cls._first_visible_with_status(loc)
        return found if status == "visible" else None

    def _resolve_target(
        self,
        page: Any,
        selectors: list[str],
        parent_selector: str = "",
        parent_index: Optional[int] = None,
        deadline: float = 0.0,
        last_err_holder: Optional[list[str]] = None,
        require_visible: bool = True,
        parent_uid: str = "",
    ) -> tuple[Any, str, int, str]:
        """按「主选择器 → 候选选择器」+「主页面 → 内嵌框架」顺序解析，优先返回顶层可见未被遮挡的节点。"""
        main_scopes: list[tuple[Any, str, str]] = []
        frame_scopes: list[tuple[Any, str, str]] = []
        for sel in selectors:
            main, frames = self._scopes_for(page, sel, parent_selector, parent_index, parent_uid=parent_uid)
            main_scopes.append(main)
            frame_scopes.extend(frames)
        scopes = main_scopes + frame_scopes
        occluded_fallback: Optional[tuple[Any, str, int, str]] = None
        first_occluded_at: Optional[float] = None
        hidden_fallback: Optional[tuple[Any, str, int, str]] = None

        while True:
            self._check_stop()  # type: ignore[attr-defined]
            for base, label, sel in scopes:
                try:
                    cnt = base.count()
                except Exception as e:
                    if last_err_holder is not None:
                        last_err_holder.append(f"{label}：{str(e).splitlines()[0][:120]}")
                    continue
                if cnt <= 0:
                    continue
                vis, status = self._first_visible_with_status(base)
                if vis is not None and status == "visible":
                    return vis, label, cnt, sel
                if status == "unknown" or not require_visible:
                    return (vis if vis is not None else base.first), label, cnt, sel
                if vis is not None and status == "occluded":
                    if occluded_fallback is None:
                        occluded_fallback = (vis, label, cnt, sel)
                        first_occluded_at = self._clock()  # type: ignore[attr-defined]
                    continue
                if hidden_fallback is None:
                    hidden_fallback = (base.first, label, cnt, sel)
            now = self._clock()  # type: ignore[attr-defined]
            if occluded_fallback is not None and first_occluded_at is not None and (now - first_occluded_at) >= 0.8:
                return occluded_fallback
            if now >= deadline:
                if occluded_fallback is not None:
                    return occluded_fallback
                return hidden_fallback if hidden_fallback is not None else (None, "", 0, "")
            time.sleep(0.12)

    def _wait_element_stable(self, loc: Any, deadline: Optional[float] = None) -> None:
        """滚动定位并等待元素坐标稳定（防止弹窗滑入/图片撑开布局导致点击瞬移点偏）。"""
        try:
            loc.scroll_into_view_if_needed(timeout=1500)
        except Exception:
            pass
        try:
            loc.evaluate("(el) => el.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'instant' })")
        except Exception:
            pass

        def _rect() -> Optional[tuple[float, float, float, float]]:
            try:
                r = loc.evaluate(
                    "el => { const b = el.getBoundingClientRect(); return { x: b.left, y: b.top, w: b.width, h: b.height }; }"
                )
                if not isinstance(r, dict):
                    return None
                return float(r.get("x", 0)), float(r.get("y", 0)), float(r.get("w", 0)), float(r.get("h", 0))
            except Exception:
                return None

        prev = _rect()
        if prev is None:
            return
        max_wait = 0.38
        if deadline is not None:
            max_wait = min(max_wait, max(0.06, deadline - self._clock()))  # type: ignore[attr-defined]
        end = self._clock() + max_wait  # type: ignore[attr-defined]
        while self._clock() < end:  # type: ignore[attr-defined]
            self._check_stop()  # type: ignore[attr-defined]
            time.sleep(0.05)
            cur = _rect()
            if cur is None:
                return
            if (
                abs(cur[0] - prev[0]) <= 2.5
                and abs(cur[1] - prev[1]) <= 2.5
                and abs(cur[2] - prev[2]) <= 2.5
                and abs(cur[3] - prev[3]) <= 2.5
            ):
                return
            prev = cur

    def _verify_hit(self, loc: Any, profile: dict[str, Any]) -> dict[str, Any]:
        """点击前的所见即所得校验：可见 + 落点最上层就是它（或它的子元素）。单次往返完成。"""
        m = float(profile.get("margin") or 0.2)
        fx, fy = random.uniform(m, 1 - m), random.uniform(m, 1 - m)
        res = probe_element(loc, fx, fy)
        res["fx"], res["fy"] = fx, fy
        rect = res.get("rect") or {}
        if res.get("ok") or res.get("reason") not in ("not_visible",):
            if res.get("topLevel", True) and rect:
                res["box"] = {
                    "x": rect.get("x", 0),
                    "y": rect.get("y", 0),
                    "width": rect.get("width", 0),
                    "height": rect.get("height", 0),
                }
            else:
                try:
                    res["box"] = loc.bounding_box(timeout=1500)
                except Exception:
                    res["box"] = None
        return res

    def _hoverthen_recheck(
        self,
        loc: Any,
        profile: dict[str, Any],
        hit: dict[str, Any],
        deadline: Optional[float] = None,
    ) -> dict[str, Any]:
        """滚动居中 + 悬停后再校验：浮层/吸顶栏/加载遮罩常在这之后消失（含淡出过渡）。"""
        self._wait_element_stable(loc, deadline=deadline)

        budget = 0.7
        if deadline is not None:
            budget = min(2.4, max(0.7, (deadline - self._clock()) * 0.35))  # type: ignore[attr-defined]
        end = self._clock() + budget  # type: ignore[attr-defined]
        last = self._verify_hit(loc, profile)
        if last.get("reason") == "not_visible":
            time.sleep(0.15)
            return self._verify_hit(loc, profile)
        moved = False
        while not last.get("ok") and self._clock() < end:  # type: ignore[attr-defined]
            self._check_stop()  # type: ignore[attr-defined]
            box = last.get("box") or hit.get("box")
            if not moved and box:
                try:
                    x, y = point_in_box(box, float(profile.get("margin") or 0.2))
                    self._page.mouse.move(x, y)  # type: ignore[attr-defined]
                    self._cursor = (x, y)  # type: ignore[attr-defined]
                    moved = True
                except Exception:
                    pass
            time.sleep(0.18)
            last = self._verify_hit(loc, profile)
        return last

    def verify_selector(
        self,
        selector: str,
        parent_selector: str = "",
        parent_index: Optional[int] = None,
    ) -> dict[str, Any]:
        """配置期「所见即所得」校验：命中数 / 可见性 / 是否被遮挡 / 能否点到，并在页面上绿色高亮。"""
        sel = str(selector or "").strip()
        if not sel:
            return {"ok": False, "reason": "empty_selector", "matched": 0}
        page = self._ensure_page()  # type: ignore[attr-defined]
        try:
            page.bring_to_front()
        except Exception:
            pass

        pidx = None if parent_index is None else int(parent_index)
        for fr in [page.main_frame] + [f for f in page.frames if f is not page.main_frame]:
            try:
                res = fr.evaluate(VERIFY_SELECTOR_JS, [sel, parent_selector or "", pidx])
            except Exception:
                continue
            if not res:
                continue
            if res.get("matched"):
                res["scope"] = "主页面" if fr is page.main_frame else f"框架 {fr.url[:50]}"
                res["selector"] = sel
                if res.get("ok") and self.stealth_level != "off":  # type: ignore[attr-defined]
                    res["stealth_level"] = self.stealth_level  # type: ignore[attr-defined]
                return res
        return {"ok": False, "reason": "not_found", "matched": 0, "selector": sel}
