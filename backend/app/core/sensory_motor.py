"""Sensory & Motor abstraction seams for Stage 1 structure-first perception and Stage 2 Rust swapping."""
from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Optional, Protocol

from app.core.vision_engine import capture_to_base64_jpeg
from app.core.web_som import observe_web_som
from app.core.window_engine import UIAEngine, find_window, list_windows
from app.database import db


_TOKEN_RE = re.compile(r"[a-z0-9_]+|[\u3400-\u9fff]+")

_INTERACTIVE_UIA_TYPES = frozenset({
    "ButtonControl",
    "CheckBoxControl",
    "ComboBoxControl",
    "EditControl",
    "HyperlinkControl",
    "ListItemControl",
    "MenuItemControl",
    "RadioButtonControl",
    "SplitButtonControl",
    "TabItemControl",
    "TreeItemControl",
    "DocumentControl",
})


def _terms(text: str) -> set[str]:
    norm = unicodedata.normalize("NFKC", str(text or "").lower())
    out: set[str] = set()
    for chunk in _TOKEN_RE.findall(norm):
        if chunk.isascii():
            out.add(chunk)
        elif len(chunk) == 1:
            out.add(chunk)
        else:
            for i in range(len(chunk) - 1):
                out.add(chunk[i : i + 2])
    return out


def _score_match(query_terms: set[str], text: str) -> float:
    if not query_terms or not text:
        return 0.0
    cand = _terms(text)
    if not cand:
        return 0.0
    overlap = len(query_terms & cand)
    if overlap == 0:
        return 0.0
    return overlap / ((len(query_terms) * len(cand)) ** 0.5)


@dataclass
class ContextSnapshot:
    """Compact local context (<1.5KB) injected into Fast Router and AI Architect without screenshots."""

    active_window: Optional[dict[str, Any]] = None
    top_workflows: list[dict[str, Any]] = field(default_factory=list)
    top_tables: list[dict[str, Any]] = field(default_factory=list)
    memories: list[dict[str, Any]] = field(default_factory=list)
    recent_runs: list[dict[str, Any]] = field(default_factory=list)

    def to_prompt_text(self) -> str:
        lines: list[str] = []
        if self.active_window:
            lines.append(
                f"【当前活动窗口】标题：{self.active_window.get('title', '')} | "
                f"进程：{self.active_window.get('process', '')}"
            )
        if self.top_workflows:
            wf_lines = [
                f"- {w['name']} (id={w['id']}, steps={w['step_count']}, last={w.get('last_run_status') or '未运行'})"
                + (f": {w['description']}" if w.get("description") else "")
                for w in self.top_workflows
            ]
            lines.append("【相关已有流程(Top召回)】\n" + "\n".join(wf_lines))
        if self.top_tables:
            tb_lines = [
                f"- {tb['name']} (mode={tb['mode']}, 可用/总行={tb['available_count']}/{tb['total_count']}, "
                f"字段=[{', '.join(tb['fields'])}])"
                for tb in self.top_tables
            ]
            lines.append("【相关多维数据池(Top召回)】\n" + "\n".join(tb_lines))
        if self.memories:
            mem_lines = [f"- [{m.get('kind', 'pref')}] {m.get('key', '')}: {m.get('content', '')}" for m in self.memories]
            lines.append("【用户习惯与业务规则记忆】\n" + "\n".join(mem_lines))
        if self.recent_runs:
            run_lines = [
                f"- {r['workflow_name']} ({r['status']}, run_id={r['id']})"
                for r in self.recent_runs
            ]
            lines.append("【最近运行记录】\n" + "\n".join(run_lines))
        return "\n".join(lines)


class SensoryMotorProvider(Protocol):
    """Contract implemented by Python now and swappable with Stage 2 Rust PyO3/IPC daemon."""

    def capture_context_snapshot(
        self,
        prompt: str = "",
        *,
        max_workflows: int = 5,
        max_tables: int = 5,
        max_memories: int = 6,
    ) -> ContextSnapshot: ...

    def observe_web(self, page: Any, *, max_elements: int = 60, include_screenshot: bool = True) -> dict[str, Any]: ...

    def observe_desktop(
        self,
        *,
        window_title: str = "",
        include_screenshot: bool = True,
        max_elements: int = 50,
        max_width: int = 1440,
        quality: int = 80,
        prefer_background: bool = False,
    ) -> dict[str, Any]: ...

    def click_control(self, *, silent: bool = False, **kwargs: Any) -> dict[str, Any]: ...

    def set_control_text(self, text: str, *, silent: bool = False, **kwargs: Any) -> dict[str, Any]: ...

    def background_click(self, hwnd: int, screen_x: int, screen_y: int, right_button: bool = False) -> bool: ...

    def background_scroll(
        self,
        hwnd: int,
        delta_clicks: int = -3,
        screen_x: Optional[int] = None,
        screen_y: Optional[int] = None,
    ) -> bool: ...

    def background_key(self, hwnd: int, key: str = "PageDown") -> bool: ...

    def find_parallel_window(
        self,
        title_pattern: str = "",
        process_pattern: str = "",
        prefer_background: bool = True,
    ) -> Optional[dict[str, Any]]: ...


def _is_own_ui_title(title: str) -> bool:
    return any(
        marker in title
        for marker in (
            "Runfold · 工作台",
            "Runfold 录制",
            "Runfold 运行",
            "Runfold 悬浮",
            "Runfold · Runo",
            "Runfold · 语音胶囊",
        )
    )


def _active_non_studio_window(*, prefer_background: bool = False) -> Optional[dict[str, Any]]:
    try:
        wins = list_windows(include_empty_title=False)
    except Exception:
        return None
    visible = [w for w in wins if not _is_own_ui_title(w.get("title") or "")]
    if not visible:
        return None
    if prefer_background:
        bg = [w for w in visible if not w.get("foreground") and not w.get("minimized")]
        if bg:
            bg.sort(key=lambda w: (w.get("rect") or {}).get("width", 0) * (w.get("rect") or {}).get("height", 0), reverse=True)
            top_bg = bg[0]
            return {
                "hwnd": top_bg["hwnd"],
                "title": (top_bg.get("title") or "")[:120],
                "process": top_bg.get("process") or "",
                "rect": top_bg.get("rect") or {},
                "foreground": False,
            }
    for w in visible:
        if w.get("foreground"):
            return {
                "hwnd": w["hwnd"],
                "title": (w.get("title") or "")[:120],
                "process": w.get("process") or "",
                "rect": w.get("rect") or {},
                "foreground": True,
            }
    visible.sort(key=lambda w: (0 if w.get("minimized") else 1, (w.get("rect") or {}).get("width", 0)), reverse=True)
    top = visible[0]
    return {
        "hwnd": top["hwnd"],
        "title": (top.get("title") or "")[:120],
        "process": top.get("process") or "",
        "rect": top.get("rect") or {},
        "foreground": bool(top.get("foreground")),
    }


def _collect_uia_elements(hwnd: int, max_elements: int = 50) -> list[dict[str, Any]]:
    raw = UIAEngine().snapshot_visible_controls(hwnd, max_depth=6, max_nodes=240)
    items: list[dict[str, Any]] = []
    seen_coords: set[tuple[int, int, str]] = set()
    for ctrl in raw:
        ctype = ctrl.get("control_type") or ""
        name = (ctrl.get("name") or "").strip()
        aid = (ctrl.get("automation_id") or "").strip()
        if ctype not in _INTERACTIVE_UIA_TYPES and not (name and aid):
            continue
        rect = ctrl.get("rect") or {}
        w, h = int(rect.get("width") or 0), int(rect.get("height") or 0)
        if w < 10 or h < 10 or w > 1800 or h > 1000:
            continue
        cx = int(rect.get("left", 0)) + w // 2
        cy = int(rect.get("top", 0)) + h // 2
        key = (cx // 4, cy // 4, ctype)
        if key in seen_coords:
            continue
        seen_coords.add(key)
        items.append({
            "id": len(items) + 1,
            "name": name[:60],
            "control_type": ctype,
            "automation_id": aid[:60],
            "class_name": (ctrl.get("class_name") or "")[:40],
            "cx": cx,
            "cy": cy,
            "editable": ctype in ("EditControl", "DocumentControl", "ComboBoxControl"),
        })
        if len(items) >= max_elements:
            break
    return items


class PythonSensoryMotor:
    """Default Stage 1 Windows/Playwright implementation of SensoryMotorProvider."""

    def capture_context_snapshot(
        self,
        prompt: str = "",
        *,
        max_workflows: int = 5,
        max_tables: int = 5,
        max_memories: int = 6,
    ) -> ContextSnapshot:
        q_terms = _terms(prompt)
        active_win = _active_non_studio_window()

        top_workflows: list[dict[str, Any]] = []
        try:
            all_wfs = db.list_workflows()
            scored_wfs = sorted(
                all_wfs,
                key=lambda w: (
                    _score_match(q_terms, f"{w.name} {w.description} {w.category}"),
                    w.updated_at or "",
                ),
                reverse=True,
            )
            for wf in scored_wfs[:max_workflows]:
                top_workflows.append({
                    "id": wf.id,
                    "name": wf.name,
                    "description": (wf.description or "")[:80],
                    "step_count": len(wf.steps or []),
                    "last_run_status": wf.last_run_status or "",
                })
        except Exception:
            pass

        top_tables: list[dict[str, Any]] = []
        try:
            all_pools = db.list_pools()
            scored_pools = sorted(
                all_pools,
                key=lambda p: (
                    _score_match(
                        q_terms,
                        f"{p['name']} {p.get('description', '')} "
                        + " ".join(f"{f.get('name', '')} {f.get('field_key', '')}" for f in (p.get("fields") or [])),
                    ),
                    p.get("updated_at") or "",
                ),
                reverse=True,
            )
            for pool in scored_pools[:max_tables]:
                top_tables.append({
                    "id": pool["id"],
                    "name": pool["name"],
                    "mode": pool.get("mode", "consume_once"),
                    "total_count": pool.get("total_count", 0),
                    "available_count": pool.get("available_count", 0),
                    "fields": [f.get("field_key") or f.get("name") for f in (pool.get("fields") or [])[:8]],
                })
        except Exception:
            pass

        memories: list[dict[str, Any]] = []
        list_mem = getattr(db, "list_assistant_memories", None)
        if callable(list_mem):
            try:
                raw_mems = list_mem(limit=30)
                scored_mems = sorted(
                    raw_mems,
                    key=lambda m: (
                        _score_match(q_terms, f"{m.get('key', '')} {m.get('content', '')}"),
                        int(m.get("hits") or 0),
                    ),
                    reverse=True,
                )
                memories = scored_mems[:max_memories]
            except Exception:
                pass

        recent_runs: list[dict[str, Any]] = []
        try:
            for r in (db.list_runs(limit=3) or [])[:3]:
                recent_runs.append({
                    "id": r["id"],
                    "workflow_name": r.get("workflow_name", ""),
                    "status": r.get("status", ""),
                })
        except Exception:
            pass

        return ContextSnapshot(
            active_window=active_win,
            top_workflows=top_workflows,
            top_tables=top_tables,
            memories=memories,
            recent_runs=recent_runs,
        )

    def observe_web(self, page: Any, *, max_elements: int = 60, include_screenshot: bool = True) -> dict[str, Any]:
        return observe_web_som(page, max_elements=max_elements, include_screenshot=include_screenshot)

    def observe_desktop(
        self,
        *,
        window_title: str = "",
        include_screenshot: bool = True,
        max_elements: int = 50,
        max_width: int = 1440,
        quality: int = 80,
        prefer_background: bool = False,
    ) -> dict[str, Any]:
        target = None
        try:
            if window_title:
                target = find_window(title_pattern=window_title)
            else:
                target = _active_non_studio_window(prefer_background=prefer_background)
        except Exception:
            target = None

        elements: list[dict[str, Any]] = []
        if target and target.get("hwnd"):
            try:
                elements = _collect_uia_elements(int(target["hwnd"]), max_elements=max_elements)
            except Exception:
                elements = []

        effective_title = window_title or (str(target.get("title") or "") if (prefer_background and target) else "")
        if include_screenshot or not elements:
            snap = capture_to_base64_jpeg(
                window_title=effective_title,
                max_width=max_width,
                quality=quality,
                keep_click_reference=True,
            )
            sig = hashlib.blake2s(
                (snap["data_url"] + json.dumps(elements, ensure_ascii=False, sort_keys=True)).encode(),
                digest_size=16,
            ).hexdigest()
            return {
                **snap,
                "window": target or {},
                "elements": elements,
                "signature": sig,
                "vision_attached": True,
            }

        sig = hashlib.blake2s(
            json.dumps({"window": target, "elements": elements}, ensure_ascii=False, sort_keys=True).encode(),
            digest_size=16,
        ).hexdigest()
        return {
            "data_url": "",
            "orig_width": 0,
            "orig_height": 0,
            "scale": 1.0,
            "offset_x": 0,
            "offset_y": 0,
            "window": target or {},
            "elements": elements,
            "signature": sig,
            "vision_attached": False,
        }

    def click_control(self, *, silent: bool = False, **kwargs: Any) -> dict[str, Any]:
        return UIAEngine().click_control(silent=silent, **kwargs)

    def set_control_text(self, text: str, *, silent: bool = False, **kwargs: Any) -> dict[str, Any]:
        return UIAEngine().set_text(text=text, silent=silent, **kwargs)

    def background_click(self, hwnd: int, screen_x: int, screen_y: int, right_button: bool = False) -> bool:
        import ctypes
        from ctypes import wintypes

        if os.name != "nt" or not hwnd:
            return False
        user32 = ctypes.windll.user32
        pt = wintypes.POINT(int(screen_x), int(screen_y))
        user32.ScreenToClient(wintypes.HWND(hwnd), ctypes.byref(pt))
        lparam = ((pt.y & 0xFFFF) << 16) | (pt.x & 0xFFFF)
        down_msg, up_msg, mk = (0x0204, 0x0205, 0x0002) if right_button else (0x0201, 0x0202, 0x0001)
        return bool(
            user32.PostMessageW(wintypes.HWND(hwnd), down_msg, mk, lparam)
            and user32.PostMessageW(wintypes.HWND(hwnd), up_msg, 0, lparam)
        )

    def background_scroll(
        self,
        hwnd: int,
        delta_clicks: int = -3,
        screen_x: Optional[int] = None,
        screen_y: Optional[int] = None,
    ) -> bool:
        import ctypes
        from ctypes import wintypes

        if os.name != "nt" or not hwnd:
            return False
        user32 = ctypes.windll.user32
        rect = wintypes.RECT()
        user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect))
        sx = int(screen_x if screen_x is not None else (rect.left + rect.right) // 2)
        sy = int(screen_y if screen_y is not None else (rect.top + rect.bottom) // 2)
        wheel_delta = max(-20, min(20, int(delta_clicks))) * 120
        wparam = ((wheel_delta & 0xFFFF) << 16)
        lparam = ((sy & 0xFFFF) << 16) | (sx & 0xFFFF)
        return bool(user32.PostMessageW(wintypes.HWND(hwnd), 0x020A, wparam, lparam))

    def background_key(self, hwnd: int, key: str = "PageDown") -> bool:
        import ctypes
        from ctypes import wintypes

        vk_map = {
            "pagedown": 0x22,
            "pgdn": 0x22,
            "pageup": 0x21,
            "pgup": 0x21,
            "home": 0x24,
            "end": 0x23,
            "up": 0x26,
            "down": 0x28,
            "left": 0x25,
            "right": 0x27,
            "escape": 0x1B,
            "esc": 0x1B,
            "tab": 0x09,
            "space": 0x20,
            "enter": 0x0D,
        }
        vk = vk_map.get(str(key or "").strip().lower())
        if os.name != "nt" or not hwnd or vk is None:
            return False
        user32 = ctypes.windll.user32
        return bool(
            user32.PostMessageW(wintypes.HWND(hwnd), 0x0100, vk, 1)
            and user32.PostMessageW(wintypes.HWND(hwnd), 0x0101, vk, 0xC0000001)
        )

    def find_parallel_window(
        self,
        title_pattern: str = "",
        process_pattern: str = "",
        prefer_background: bool = True,
    ) -> Optional[dict[str, Any]]:
        if title_pattern.strip() or process_pattern.strip():
            return find_window(title_pattern=title_pattern, process_pattern=process_pattern)
        return _active_non_studio_window(prefer_background=prefer_background)


_active_provider: SensoryMotorProvider = PythonSensoryMotor()
_native_backend_name: str = "python"
_native_probed: bool = False


def get_sensory_motor() -> SensoryMotorProvider:
    global _native_probed
    if not _native_probed:
        _native_probed = True
        try_load_native_sensory_motor()
    return _active_provider


def set_sensory_motor(provider: SensoryMotorProvider, *, backend_name: str = "custom") -> None:
    """Allow Stage 2 Rust PyO3/IPC provider or tests to swap in without touching callers."""
    from app.core.runtime_owner import set_native_backend

    global _active_provider, _native_backend_name, _native_probed
    _active_provider = provider
    _native_backend_name = backend_name
    _native_probed = True
    set_native_backend(backend_name)


def sensory_backend_info() -> dict[str, Any]:
    get_sensory_motor()
    return {"backend": _native_backend_name, "native": _native_backend_name != "python"}


def try_load_native_sensory_motor(module_name: str = "") -> bool:
    """Optionally attach a compiled Stage 2 Rust PyO3 extension if present in the Python environment."""
    import importlib
    import os

    global _native_probed
    _native_probed = True
    if os.environ.get("RUNFOLD_DISABLE_NATIVE") == "1" and not module_name:
        return False
    target = (module_name or os.environ.get("RUNFOLD_NATIVE_MODULE") or "runfold_native").strip()
    if not target:
        return False
    try:
        mod = importlib.import_module(target)
        factory = getattr(mod, "create_sensory_motor", None)
        if callable(factory):
            set_sensory_motor(factory(), backend_name=target)
            return True
    except Exception:
        pass
    return False
