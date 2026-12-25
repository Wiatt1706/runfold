from __future__ import annotations
from functools import wraps
import ctypes
import math
import queue
import threading
import time
from typing import Any, Callable, Optional

from pynput import keyboard, mouse

from app.config import THUMBNAILS_DIR
from app.core.input_engine import (
    BROWSER_PROCESSES,
    _EDITABLE_UIA_TYPES,
    _STATE_SYSTEM_READONLY,
    _build_uia_control_id,
    _get_process_name_by_pid,
    _read_focused_editable_uia,
)
from app.core.window_engine import get_window_at_point
from app.models import WorkflowStep, new_id


SPECIAL_KEY_NAMES = {
    keyboard.Key.enter: "enter",
    keyboard.Key.tab: "tab",
    keyboard.Key.space: "space",
    keyboard.Key.backspace: "backspace",
    keyboard.Key.delete: "delete",
    keyboard.Key.esc: "esc",
    keyboard.Key.up: "up",
    keyboard.Key.down: "down",
    keyboard.Key.left: "left",
    keyboard.Key.right: "right",
    keyboard.Key.home: "home",
    keyboard.Key.end: "end",
    keyboard.Key.page_up: "pgup",
    keyboard.Key.page_down: "pgdn",
    keyboard.Key.insert: "insert",
    keyboard.Key.f1: "f1",
    keyboard.Key.f2: "f2",
    keyboard.Key.f3: "f3",
    keyboard.Key.f4: "f4",
    keyboard.Key.f5: "f5",
    keyboard.Key.f6: "f6",
    keyboard.Key.f7: "f7",
    keyboard.Key.f8: "f8",
    keyboard.Key.f9: "f9",
    keyboard.Key.f10: "f10",
    keyboard.Key.f11: "f11",
    keyboard.Key.f12: "f12",
}

MODIFIER_KEYS = {
    keyboard.Key.ctrl: "ctrl",
    keyboard.Key.ctrl_l: "ctrl",
    keyboard.Key.ctrl_r: "ctrl",
    keyboard.Key.alt: "alt",
    keyboard.Key.alt_l: "alt",
    keyboard.Key.alt_r: "alt",
    keyboard.Key.alt_gr: "alt",
    keyboard.Key.shift: "shift",
    keyboard.Key.shift_l: "shift",
    keyboard.Key.shift_r: "shift",
    keyboard.Key.cmd: "win",
    keyboard.Key.cmd_l: "win",
    keyboard.Key.cmd_r: "win",
}

IGNORED_WINDOW_MARKERS = (
    "Runfold · 工作台",
    "Runfold 悬浮工具",
    "Runfold 悬浮调试",
    "Runfold 录制悬浮条",
    "Runfold 录制控制条",
    "Runfold 运行中",
    "Runfold 调试",
    "Runfold 插入",
    "Runfold 区域框选",
    "Runfold 屏幕拾取",
)

EPHEMERAL_SHELL_PROCESSES = {
    "searchhost.exe",
    "searchapp.exe",
    "startmenuexperiencehost.exe",
    "shellexperiencehost.exe",
    "textinputhost.exe",
}
EPHEMERAL_SHELL_CLASSES = {
    "shell_traywnd",
    "shell_secondarytraywnd",
    "progman",
    "workerw",
    "windows.ui.core.corewindow",
    "#32768",
}


def _has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" or "\u3000" <= ch <= "\u303f" or "\uff00" <= ch <= "\uffef" for ch in text)


def _read_focused_uia_text() -> Optional[str]:
    res = _read_focused_editable_uia()
    return res[1] if res is not None else None


def _is_plausible_ime_commit(raw_text: str, delta: Optional[str]) -> bool:
    """
    Guard against UIA returning non-user text (ARIA labels, placeholder/autocomplete hints,
    page text) when comparing against actual recorded raw keystrokes.
    Only returns True when `delta` is genuinely plausible as a CJK IME commit of `raw_text`.
    """
    if not delta or not _has_cjk(delta):
        return False
    d_clean = delta.strip()
    r_clean = (raw_text or "").strip()
    if not d_clean or not r_clean:
        return False

    # User typing single-line text cannot commit multi-line page dumps
    if ("\n" in d_clean or "\r" in d_clean) and ("\n" not in raw_text and "\r" not in raw_text):
        return False

    # Pure URL / email / numeric / symbol typing should NEVER be overwritten by CJK IME guesses
    r_lower = r_clean.lower()
    if (
        r_lower.startswith(("http://", "https://", "www."))
        or "@" in r_clean
        or all(not ch.isalpha() for ch in r_clean)
    ):
        return False

    # If the user typed pure English/ASCII and that exact string already appears inside a longer
    # CJK-decorated UI string (e.g. autocomplete suffix or ARIA hint), keep the exact user text!
    if not _has_cjk(r_clean) and len(r_clean) >= 2:
        if r_lower in d_clean.lower() and len(d_clean) > len(r_clean):
            return False

    # Reject obvious accessibility/ARIA prompt phrases unless user actually typed matching pinyin/words
    if ("按 Enter" in d_clean or "按 enter" in d_clean) and "enter" not in r_lower:
        return False
    if ("按钮，" in d_clean or "按钮," in d_clean) and "anniu" not in r_lower and "按钮" not in r_clean:
        return False

    # Length sanity: committing N CJK chars requires comparable keystrokes (even 2-char abbreviations <= 2x)
    import re as _re

    raw_len = len(_re.sub(r"\s+", "", r_clean))
    delta_len = len(_re.sub(r"\s+", "", d_clean))
    if delta_len > max(4, raw_len * 2 + 1):
        return False

    return True


def _compute_committed_delta(before: Optional[str], after: Optional[str]) -> Optional[str]:
    if after is None:
        return None
    b = before or ""
    a = after
    if not a:
        return None
    if not b:
        return a
    if a == b:
        return None
    if a.startswith(b):
        return a[len(b) :]
    # Common prefix + suffix diff for inserting in the middle of an existing input box
    pre = 0
    max_pre = min(len(b), len(a))
    while pre < max_pre and b[pre] == a[pre]:
        pre += 1
    suf = 0
    while suf < (min(len(b), len(a)) - pre) and b[len(b) - 1 - suf] == a[len(a) - 1 - suf]:
        suf += 1
    delta = a[pre : len(a) - suf if suf > 0 else len(a)]
    return delta if delta else a


def _capture_click_visuals(x: int, y: int) -> tuple[Optional[str], Optional[str]]:
    """
    Captures TWO assets around (x, y) right BEFORE a recorded click:
    1. thumb_*.png: 150x90 annotated preview with red/cyan anchor ring (for Studio UI)
    2. patch_*.png: clean 56x40 un-annotated template patch (used by Smart Adaptive Wait to fire the instant this button/input renders!)
    """
    try:
        import mss
        from PIL import Image, ImageDraw

        w, h = 150, 90
        left = int(x - w // 2)
        top = int(y - h // 2)
        with mss.mss() as sct:
            raw = sct.grab({"left": left, "top": top, "width": w, "height": h})
            clean_img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

        # Save clean un-annotated 56x40 patch for Smart Adaptive Wait visual readiness!
        pw, ph = 56, 40
        pl = (w - pw) // 2
        pt = (h - ph) // 2
        patch_img = clean_img.crop((pl, pt, pl + pw, pt + ph))
        uid = f"{int(time.time() * 1000)}_{new_id()[:6]}"
        patch_name = f"patch_{uid}.png"
        patch_img.save(str(THUMBNAILS_DIR / patch_name), format="PNG")

        # Save annotated thumbnail for Studio step preview
        thumb_img = clean_img.copy()
        draw = ImageDraw.Draw(thumb_img)
        cx, cy = w // 2, h // 2
        draw.ellipse((cx - 8, cy - 8, cx + 8, cy + 8), outline=(244, 63, 94), width=2)
        draw.ellipse((cx - 2, cy - 2, cx + 2, cy + 2), fill=(34, 211, 238))
        thumb_name = f"thumb_{uid}.png"
        thumb_img.save(str(THUMBNAILS_DIR / thumb_name), format="PNG")
        return thumb_name, patch_name
    except Exception:
        return None, None


def stitch_recording(steps: list[WorkflowStep], recorded: list[WorkflowStep], after_id: Optional[str]):
    """Copy only the path to the anchor, including nested else branches."""
    def insert(nodes):
        for index, node in enumerate(nodes):
            if node.id == after_id:
                return [*nodes[:index + 1], *recorded, *nodes[index + 1:]]
            for key in ("children", "else_children"):
                children = getattr(node, key)
                if children:
                    updated = insert(children)
                    if updated is not None:
                        result = list(nodes)
                        result[index] = node.model_copy(update={key: updated})
                        return result
        return None

    if after_id:
        updated = insert(steps)
        if updated is not None:
            return updated
    return [*steps, *recorded]


def _serialized(method):
    """Serialize lifecycle changes without blocking the native hook threads."""
    @wraps(method)
    def run(self, *args, **kwargs):
        with self._controls:
            return method(self, *args, **kwargs)
    return run


def _ordered_edit(method):
    """Place an edit after previously admitted events and before subsequent input."""
    @wraps(method)
    @_serialized
    def run(self, *args, **kwargs):
        if not self._recording:
            raise RuntimeError("录制已结束")
        release = threading.Event()
        try:
            self._drain(release)
            result = method(self, *args, **kwargs)
            self._last_click = self._scroll_id = None
            return result
        finally:
            release.set()
    return run


class ActionRecorder:
    """
    Director-grade non-blocking Windows desktop recorder:
    - Live Chinese IME capture: snapshots focused UIA Value/TextPattern on Space/Digit candidate commit
      AND on 220ms typing idle pauses WHILE focus is still inside the input box (never loses focus before reading!).
    - Mid-recording live step injection (`insert_steps`): inject Approval/Captcha, Data Pool pop+input,
      Variable/Secret input, OpenCV Image Click, or OCR Click directly at the exact point in the recording!
    - Live Undo (`undo_last_step`) right from the floating bar!
    """

    def __init__(self) -> None:
        self._controls = threading.RLock()
        self._gate = threading.Lock()
        self._accepting = False
        self._scroll_id = None
        self._gap_ids: set[str] = set()
        self._step_count = 0
        self._pending_save = None
        self._save_failed = False
        self._session_id = ""
        self._text_gap_ms = 0
        self._lock = threading.RLock()
        self._recording = False
        self.claim_desktop: Optional[Callable[[str], Callable[[], None]]] = None
        self._release_desktop: Optional[Callable[[], None]] = None
        self._paused = False
        self._steps: list[dict[str, Any]] = []
        self._mouse_listener: Optional[mouse.Listener] = None
        self._key_listener: Optional[keyboard.Listener] = None
        self._event_queue: queue.Queue = queue.Queue()
        self._worker_thread: Optional[threading.Thread] = None

        self._pressed_mods: set[str] = set()
        self._win_alone_pending: bool = False
        self._win_down_ts: float = 0.0

        # Typing & live Chinese IME tracking (strictly bound to the focused editable control!)
        self._text_buffer: list[str] = []
        self._text_start_time: float = 0.0
        self._last_key_ts: float = 0.0
        self._text_focus_id: Optional[str] = None
        self._text_before_uia: Optional[str] = None
        self._text_burst_id: int = 0
        self._ime_committed_text: Optional[str] = None
        self._ime_dirty: bool = False
        self._post_click_focus: Optional[tuple[float, str, str]] = None  # (ts, control_id, text)

        self._down_pos: Optional[tuple[int, int, str, float, Optional[str], Optional[str], Optional[dict[str, Any]]]] = None
        self._last_click: Optional[tuple[int, int, str, float, Optional[int]]] = None
        self._last_target_click_xy: Optional[tuple[int, int]] = None  # Exact pixel of last user click (for multi-segment inputs!)
        self._last_event_time: float = 0.0
        self._last_window_hwnd: Optional[int] = None

        self._record_delays: bool = True
        self._min_delay_ms: int = 400
        self._delay_mode: str = "wait_step"
        self._auto_window_activate: bool = True
        self._use_relative_coords: bool = False
        self._capture_thumbnails: bool = True
        self._ignore_studio: bool = True

        self._target_workflow_id: Optional[str] = None
        self._insert_after_step_id: Optional[str] = None
        # True unlimited-depth nesting stack: e.g. [Outer Loop, Inner Card Loop, Inner If (Then)]
        self._scope_stack: list[dict[str, Any]] = []
        self._live_vars: dict[str, str] = {}  # mid-recording extracted & loop-sample variables {name: sample_value}
        self._on_change_cb: Optional[Any] = None
        self._on_finish_cb: Optional[Any] = None

    @staticmethod
    def _find_step_by_id(steps: list[dict[str, Any]], step_id: str) -> Optional[dict[str, Any]]:
        for s in steps:
            if s.get("id") == step_id:
                return s
            for key in ("children", "else_children"):
                sub = s.get(key)
                if isinstance(sub, list) and sub:
                    found = ActionRecorder._find_step_by_id(sub, step_id)
                    if found:
                        return found
        return None

    @staticmethod
    def _count_steps(steps: list[dict[str, Any]]) -> int:
        total = 0
        for s in steps:
            total += 1
            for key in ("children", "else_children"):
                sub = s.get(key)
                if isinstance(sub, list) and sub:
                    total += ActionRecorder._count_steps(sub)
        return total

    def _prune_scope_stack(self) -> None:
        while self._scope_stack:
            top = self._scope_stack[-1]
            sid = str(top.get("step_id") or "")
            br = str(top.get("branch") or "")
            if sid and br in ("then", "else", "loop") and self._find_step_by_id(self._steps, sid):
                break
            self._scope_stack.pop()

    @property
    def _active_scope(self) -> Optional[dict[str, Any]]:
        self._prune_scope_stack()
        return self._scope_stack[-1] if self._scope_stack else None

    def active_pool_bindings(self) -> dict[str, str]:
        """Resolve the current data row even through nested conditions and shadowed names."""
        with self._lock:
            self._prune_scope_stack()
            loops = [self._find_step_by_id(self._steps, f["step_id"])
                     for f in self._scope_stack if f["branch"] == "loop"]
            bindings = {}
            for index, loop in enumerate(loops):
                params = (loop or {}).get("params", {})
                if params.get("loop_mode") == "data_pool" and params.get("pool_name"):
                    var = params.get("item_var") or "row"
                    bindings[params["pool_name"]] = var if index == len(loops) - 1 else f"loops.{index}.{var}"
            return bindings

    def _active_card_scope(self) -> Optional[dict[str, Any]]:
        """Find nearest enclosing in-card loop_list scope (even across nested condition_if frames!)."""
        for frame in reversed(self._scope_stack):
            if frame.get("card_relative") and frame.get("card_anchor"):
                return frame
        return None

    def _target_list(self) -> list[dict[str, Any]]:
        """Returns the active step list at the top of `_scope_stack` (supports arbitrary nested loops & ifs!)."""
        self._prune_scope_stack()
        if self._scope_stack:
            top = self._scope_stack[-1]
            node = self._find_step_by_id(self._steps, str(top["step_id"]))
            if node:
                key = "else_children" if top["branch"] == "else" else "children"
                if not isinstance(node.get(key), list):
                    node[key] = []
                return node[key]
        return self._steps

    @_ordered_edit
    def set_scope(
        self,
        branch: str = "main",
        step_id: str = "",
        label: str = "",
        action: str = "",
        card_anchor: Optional[list[int]] = None,
        card_relative: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            self._flush_text_buffer()
            self._prune_scope_stack()
            act = (action or "").strip().lower()
            br = (branch or "").strip().lower()

            if act == "pop" or br == "pop":
                if self._scope_stack:
                    self._scope_stack.pop()
            elif act == "switch_branch" or (br in ("then", "else") and not step_id and self._scope_stack):
                # Toggle top condition_if frame between `then` and `else` while preserving ALL outer loops!
                if self._scope_stack and self._scope_stack[-1].get("branch") in ("then", "else"):
                    new_br = br if br in ("then", "else") else ("else" if self._scope_stack[-1]["branch"] == "then" else "then")
                    self._scope_stack[-1]["branch"] = new_br
                    base_lbl = str(self._scope_stack[-1].get("base_label") or self._scope_stack[-1].get("label") or "条件")
                    self._scope_stack[-1]["base_label"] = base_lbl
                    self._scope_stack[-1]["label"] = label or f"{base_lbl}·{'满足' if new_br == 'then' else '否则'}"
            elif act == "root" or (not act and br == "main" and not step_id):
                self._scope_stack.clear()
            elif br in ("then", "else", "loop") and step_id:
                node = self._find_step_by_id(self._steps, step_id)
                if node:
                    default_lbl = "循环体" if br == "loop" else ("满足分支" if br == "then" else "否则分支")
                    frame: dict[str, Any] = {
                        "step_id": step_id,
                        "branch": br,
                        "step_type": str(node.get("type") or ""),
                        "base_label": label or str(node.get("name") or default_lbl)[:14],
                        "label": label or default_lbl,
                        "card_anchor": list(card_anchor) if (card_anchor and len(card_anchor) >= 2) else None,
                        "card_relative": bool(card_relative and card_anchor and len(card_anchor) >= 2),
                    }
                    # If pushing the same step_id again, update top frame instead of duplicating
                    if self._scope_stack and self._scope_stack[-1].get("step_id") == step_id:
                        self._scope_stack[-1] = frame
                    else:
                        self._scope_stack.append(frame)
            st = self.status()
        self._notify_change()
        return st

    @property
    def is_recording(self) -> bool:
        return self._recording

    def set_callbacks(self, on_change: Any = None, on_finish: Any = None) -> None:
        self._on_change_cb = on_change
        self._on_finish_cb = on_finish

    def set_live_var(self, name: str, value: str) -> dict[str, str]:
        with self._lock:
            clean = str(name or "").strip()
            if clean:
                self._live_vars[clean] = str(value or "")
            out = dict(self._live_vars)
        self._notify_change()
        return out

    def match_live_var_for_text(self, text: str) -> Optional[str]:
        """If pasted clipboard text matches a recently extracted variable, return that variable name."""
        norm = str(text or "").strip()
        if not norm:
            return None
        # Match most recently extracted variable first
        for k, v in reversed(list(self._live_vars.items())):
            if str(v or "").strip() == norm:
                return k
        return None

    def status(self, compact: bool = False) -> dict[str, Any]:
        with self._lock:
            target = self._target_list()
            last_name = target[-1]["name"] if target else (self._steps[-1]["name"] if self._steps else "")
            if self._text_buffer:
                preview = self._ime_committed_text or "".join(self._text_buffer)
                last_name = f"正在输入: {preview[-16:]}"
            self._prune_scope_stack()
            top_scope = dict(self._scope_stack[-1]) if self._scope_stack else None
            return {
                "recording": self._recording or self._pending_save is not None,
                "paused": self._paused or self._pending_save is not None,
                "save_failed": self._save_failed,
                "session_id": self._session_id,
                "step_count": self._step_count + (1 if self._text_buffer else 0),
                "last_step": last_name,
                "last_click_xy": list(self._last_target_click_xy) if self._last_target_click_xy else None,
                "active_scope": top_scope,
                "scope_stack": [dict(f) for f in self._scope_stack],
                "scope_depth": len(self._scope_stack),
                "live_vars": dict(self._live_vars),
                "branch_count": len(target),
                "recent_steps": [{"id": s["id"], "type": s["type"], "name": s["name"]} for s in target[-6:]],
                **({} if compact else {"steps": list(self._steps)}),
                "target_workflow_id": self._target_workflow_id,
                "insert_after_step_id": self._insert_after_step_id,
                "options": {
                    "record_delays": self._record_delays,
                    "min_delay_ms": self._min_delay_ms,
                    "delay_mode": self._delay_mode,
                    "auto_window_activate": self._auto_window_activate,
                    "use_relative_coords": self._use_relative_coords,
                    "capture_thumbnails": self._capture_thumbnails,
                },
            }

    def _notify_change(self) -> None:
        if self._on_change_cb:
            try:
                self._on_change_cb(self.status(compact=True))
            except Exception:
                pass

    @_serialized
    def start(
        self,
        record_delays: bool = True,
        min_delay_ms: int = 400,
        delay_mode: str = "wait_step",
        auto_window_activate: bool = True,
        use_relative_coords: bool = False,
        capture_thumbnails: bool = True,
        ignore_studio: bool = True,
        target_workflow_id: Optional[str] = None,
        insert_after_step_id: Optional[str] = None,
        *,
        owner_run_id: str = "",
    ) -> dict[str, Any]:
        with self._lock:
            if self._recording:
                return self.status()
            if self._pending_save:
                raise RuntimeError("上一段录制尚未保存，请先重试保存或放弃录制")
            from app.core.remote import access
            if access.busy:
                raise RuntimeError("手机正在接管，结束远程控制后才能录制")
            self._step_count = 0
            self._session_id = new_id("rec")
            self._gap_ids.clear()
            self._scroll_id = None
            self._steps = []
            self._scope_stack = []
            self._live_vars = {}
            self._text_buffer = []
            self._text_focus_id = None
            self._text_before_uia = None
            self._text_burst_id += 1
            self._ime_committed_text = None
            self._ime_dirty = False
            self._post_click_focus = None
            self._pressed_mods = set()
            self._win_alone_pending = False
            self._down_pos = None
            self._last_click = None
            self._last_target_click_xy = None
            self._last_window_hwnd = None
            self._last_event_time = time.time()
            self._paused = False
            self._event_queue = queue.Queue()

            self._record_delays = bool(record_delays)
            self._min_delay_ms = max(150, int(min_delay_ms))
            self._delay_mode = delay_mode if delay_mode in ("wait_step", "inline") else "wait_step"
            self._auto_window_activate = bool(auto_window_activate)
            self._use_relative_coords = bool(use_relative_coords)
            self._capture_thumbnails = bool(capture_thumbnails)
            self._ignore_studio = bool(ignore_studio)
            self._target_workflow_id = target_workflow_id
            self._insert_after_step_id = insert_after_step_id
            if self.claim_desktop:
                self._release_desktop = self.claim_desktop(owner_run_id)
            self._recording = True

            try:
                from app.core.hotkey_manager import hotkey_manager
                hotkey_manager.set_recorder_controller(self)
                hotkey_manager.stop()
            except Exception:
                pass

            try:
                self._mouse_listener = mouse.Listener(on_click=self._hook_click, on_scroll=self._hook_scroll)
                self._key_listener = keyboard.Listener(on_press=self._hook_key_press, on_release=self._hook_key_release)
                self._mouse_listener.start()
                self._key_listener.start()
                # No hook events are accepted yet. On hook failure stop() must
                # not join a worker waiting for the lock held by start().
                self._worker_thread = threading.Thread(target=self._process_loop, daemon=True, name="AutoForgeRecorderWorker")
                self._worker_thread.start()
            except Exception:
                # No event can enter the queue before both listeners have started.
                self.stop(discard=True)
                raise
            with self._gate:
                self._accepting = True
            st = self.status()
        self._notify_change()
        return st

    def _drain(self, release=None):
        worker = self._worker_thread
        if not worker or not worker.is_alive():
            return
        reached = threading.Event()
        self._event_queue.put(("barrier", reached, release))
        if not reached.wait(6):
            raise TimeoutError("录制事件仍在处理中，请稍后重试")

    @_serialized
    def pause(self) -> dict[str, Any]:
        was_paused = self._paused
        if self._recording and not was_paused:
            with self._gate:
                self._accepting = False
            try:
                self._drain()
                with self._lock:
                    self._flush_text_buffer()
                    self._pressed_mods.clear()
                    self._win_alone_pending = False
                    self._down_pos = self._last_click = self._scroll_id = None
                    self._post_click_focus = None
                    self._paused = True
            except Exception:
                with self._gate:
                    self._accepting = True
                raise
            self._notify_change()
        return {**self.status(), "was_paused": was_paused}

    @_serialized
    def resume(self) -> dict[str, Any]:
        with self._lock:
            if self._recording and self._paused:
                self._paused = False
                self._last_event_time = time.time()
                with self._gate:
                    self._accepting = True
            st = self.status()
        self._notify_change()
        return st

    @_serialized
    def insert_with_preview(self, raw_steps, preview, **options):
        """Run the preview with hooks gated. Only commit a successful action."""
        if not self._recording:
            raise RuntimeError("录制已结束")
        steps = [WorkflowStep.model_validate(raw) for raw in raw_steps]
        status = self.pause()
        try:
            preview(status)
            self.insert_steps(steps, **options)
        finally:
            if not status["was_paused"]:
                self.resume()
        return self.status()

    @_ordered_edit
    def insert_steps(
        self,
        raw_steps: list[dict[str, Any]],
        enter_branch: str = "",
        branch_label: str = "",
        card_anchor: Optional[list[int]] = None,
        card_relative: bool = False,
        live_vars_update: Optional[dict[str, str]] = None,
        expected_session: Optional[str] = None,
    ) -> dict[str, Any]:
        """Inject rich smart steps (Nested Loops, Conditions, Approvals, Data Pools, Loop Controls) mid-recording!"""
        with self._lock:
            if expected_session and expected_session != self._session_id:
                raise RuntimeError("录制会话已切换")
            validated = [WorkflowStep.model_validate(raw) for raw in raw_steps]
            self._flush_text_buffer()
            if live_vars_update:
                for k, v in live_vars_update.items():
                    ck = str(k or "").strip()
                    if ck:
                        self._live_vars[ck] = str(v if v is not None else "")
            target = self._target_list()
            last_cond_id = ""
            last_cond_name = ""
            last_loop_id = ""
            last_loop_type = ""
            last_loop_name = ""
            for s in validated:
                d = s.model_dump()
                target.append(d)
                self._step_count += self._count_steps([d])
                if d.get("type") == "condition_if":
                    last_cond_id = str(d.get("id") or "")
                    last_cond_name = str(d.get("name") or "条件")
                elif d.get("type") in ("loop_list", "loop"):
                    last_loop_id = str(d.get("id") or "")
                    last_loop_type = str(d.get("type") or "")
                    last_loop_name = str(d.get("name") or "循环")
            if enter_branch in ("then", "else") and last_cond_id:
                base_lbl = (branch_label or last_cond_name)[:14]
                self._scope_stack.append(
                    {
                        "step_id": last_cond_id,
                        "branch": enter_branch,
                        "step_type": "condition_if",
                        "base_label": base_lbl,
                        "label": f"{base_lbl}·{'满足' if enter_branch == 'then' else '否则'}",
                        "card_anchor": None,
                        "card_relative": False,
                    }
                )
            elif enter_branch == "loop" and last_loop_id:
                lbl = (branch_label or last_loop_name)[:14]
                self._scope_stack.append(
                    {
                        "step_id": last_loop_id,
                        "branch": "loop",
                        "step_type": last_loop_type,
                        "base_label": lbl,
                        "label": lbl,
                        "card_anchor": list(card_anchor) if (card_anchor and len(card_anchor) >= 2) else None,
                        "card_relative": bool(card_relative and card_anchor and len(card_anchor) >= 2),
                    }
                )
            self._last_event_time = time.time()
            st = self.status()
        self._notify_change()
        return st

    @_ordered_edit
    def undo_last_step(self) -> dict[str, Any]:
        """Undo the most recently captured step right while recording (respecting nested scope stack)."""
        with self._lock:
            target = self._target_list()
            if self._text_buffer:
                self._text_buffer.clear()
                self._text_focus_id = None
                self._text_before_uia = None
                self._text_burst_id += 1
                self._ime_committed_text = None
                self._ime_dirty = False
            elif target:
                removed = target.pop()
                self._step_count -= self._count_steps([removed])
                if removed["type"] == "mouse_click":
                    self._last_target_click_xy = None
                if target and target[-1]["id"] in self._gap_ids:
                    self._gap_ids.discard(target.pop()["id"])
                    self._step_count -= 1
            elif self._scope_stack:
                # If current nested layer is empty, pop ONLY 1 level back to parent scope!
                self._scope_stack.pop()
            st = self.status()
        self._notify_change()
        return st

    def _finish(self, payload):
        try:
            if self._on_finish_cb:
                self._on_finish_cb(payload)
        except Exception:
            self._save_failed = True
            self._notify_change()
            raise
        with self._lock:
            self._pending_save = None
            self._save_failed = False
        self._notify_change()
        return payload

    @_serialized
    def stop(self, discard: bool = False) -> dict[str, Any]:
        if self._pending_save is not None:
            if discard:
                self._steps = []
                self._step_count = 0
                self._pending_save.update(discarded=True, steps=[], step_count=0)
            return self._finish(self._pending_save)
        with self._lock:
            if not self._recording:
                return {
                    "recording": False,
                    "discarded": discard,
                    "steps": [] if discard else list(self._steps),
                    "step_count": 0 if discard else self._count_steps(self._steps),
                    "target_workflow_id": self._target_workflow_id,
                    "insert_after_step_id": self._insert_after_step_id,
                }
            with self._gate:
                self._accepting = False
            if self._mouse_listener:
                try:
                    self._mouse_listener.stop()
                except Exception:
                    pass
                self._mouse_listener = None
            if self._key_listener:
                try:
                    self._key_listener.stop()
                except Exception:
                    pass
                self._key_listener = None
            self._event_queue.put(("__STOP__", time.time()))
            worker = self._worker_thread
            self._worker_thread = None

        if worker and worker.is_alive() and worker is not threading.current_thread():
            worker.join()

        with self._lock:
            self._flush_text_buffer()
            final_steps = [] if discard else list(self._steps)
            self._steps = list(final_steps)
            self._step_count = self._count_steps(final_steps)
            self._recording = False
            self._paused = False
            payload = {
                "recording": False,
                "discarded": discard,
                "steps": final_steps,
                "step_count": self._step_count,
                "target_workflow_id": self._target_workflow_id,
                "insert_after_step_id": self._insert_after_step_id,
            }
            self._pending_save = payload
        try:
            from app.core.hotkey_manager import hotkey_manager
            hotkey_manager.reload()
        except Exception:
            pass
        release, self._release_desktop = self._release_desktop, None
        try:
            return self._finish(payload)
        finally:
            if release:
                release()

    def _enqueue(self, kind, *args):
        with self._gate:
            if self._accepting:
                self._event_queue.put((kind, time.time(), *args))

    def _hook_click(self, x, y, button, pressed):
        self._enqueue("click", int(x), int(y), button, bool(pressed))

    def _hook_scroll(self, x, y, dx, dy):
        self._enqueue("scroll", int(x), int(y), int(dx), int(dy))

    def _hook_key_press(self, key):
        self._enqueue("key_press", key)

    def _hook_key_release(self, key):
        self._enqueue("key_release", key)

    def _request_stop(self):
        with self._gate:
            if not self._accepting:
                return
            self._accepting = False
            session = self._event_queue

        def finish():
            with self._controls:
                if self._recording and session is self._event_queue:
                    try:
                        self.stop()
                    except Exception:
                        # The toolbar exposes a retry while the payload is retained.
                        return
        threading.Thread(target=finish, daemon=True).start()

    def _process_loop(self) -> None:
        while True:
            try:
                ev = self._event_queue.get(timeout=0.06)
            except queue.Empty:
                # ★ Live Chinese IME Snapshot: 180ms after typing/Space/Digit while input STILL has focus!
                # IMPORTANT: Read UIA OUTSIDE self._lock so status() polling never blocks/stutters!
                should_snap = False
                focus_id = None
                before_uia = None
                raw_buf = ""
                burst_id = 0
                with self._lock:
                    if self._ime_dirty and self._text_buffer and (time.time() - self._last_key_ts) >= 0.18:
                        self._ime_dirty = False
                        should_snap = True
                        focus_id = self._text_focus_id
                        before_uia = self._text_before_uia
                        raw_buf = "".join(self._text_buffer)
                        burst_id = self._text_burst_id
                if should_snap:
                    self._snapshot_live_ime_text_unlocked(focus_id, before_uia, raw_buf, burst_id)
                continue
            kind = ev[0]
            if kind == "barrier":
                ev[1].set()
                if ev[2] is not None:
                    ev[2].wait()
                continue
            if kind == "__STOP__":
                break
            try:
                if kind == "click":
                    self._handle_click(ev[1], ev[2], ev[3], ev[4], ev[5])
                elif kind == "scroll":
                    self._handle_scroll(ev[1], ev[2], ev[3], ev[4], ev[5])
                elif kind == "key_press":
                    self._handle_key_press(ev[1], ev[2])
                elif kind == "key_release":
                    self._handle_key_release(ev[1], ev[2])
            except Exception as e:
                print(f"[RecorderWorker] event error: {e}")

    def _snapshot_live_ime_text_unlocked(
        self,
        focus_id: Optional[str],
        before_uia: Optional[str],
        raw_buf: str,
        burst_id: int,
    ) -> None:
        """
        Read focused editable UIA input OUTSIDE self._lock so HTTP status polling responds in <1ms.
        Strictly requires the focused control's identity to match `focus_id` AND passes plausibility checks!
        """
        if not focus_id:
            return
        cur = _read_focused_editable_uia()
        if cur is None or cur[0] != focus_id:
            return
        after_val = cur[1]
        if after_val == (before_uia or ""):
            with self._lock:
                if self._text_burst_id == burst_id:
                    self._ime_committed_text = None
            return
        delta = _compute_committed_delta(before_uia, after_val)
        if delta and _is_plausible_ime_commit(raw_buf, delta):
            updated = False
            with self._lock:
                if self._text_buffer and self._text_burst_id == burst_id and self._text_focus_id == focus_id:
                    self._ime_committed_text = delta
                    updated = True
            if updated:
                self._notify_change()

    def _schedule_async_ime_snapshot(self) -> None:
        """Fire non-blocking 28ms + 90ms delayed UIA snapshots after Space/1-9, bound to burst_id & focus_id."""
        focus_id = self._text_focus_id
        before_uia = self._text_before_uia
        raw_buf = "".join(self._text_buffer)
        burst_id = self._text_burst_id
        if not focus_id:
            return

        def _snap():
            for delay in (0.028, 0.062):
                time.sleep(delay)
                if not self._recording or self._paused:
                    return
                with self._lock:
                    if self._text_burst_id != burst_id or not self._text_buffer:
                        return
                    cur_raw = "".join(self._text_buffer)
                self._snapshot_live_ime_text_unlocked(focus_id, before_uia, cur_raw, burst_id)

        threading.Thread(target=_snap, daemon=True).start()

    def _schedule_post_click_focus_probe(self) -> None:
        """After a left click settles (35ms), capture the clicked editable input's initial text before typing begins."""
        click = self._last_click
        def _probe():
            time.sleep(0.035)
            if not self._recording or self._paused:
                return
            with self._lock:
                if self._text_buffer:
                    return
            res = _read_focused_editable_uia()
            if res is not None:
                cid, txt = res
                with self._lock:
                    if not self._text_buffer and self._last_click is click:
                        self._post_click_focus = (time.time(), cid, txt)

        threading.Thread(target=_probe, daemon=True).start()

    def _is_overlay_window(self, win: Optional[dict[str, Any]]) -> bool:
        if not win:
            return False
        try:
            from app.core.overlay_tools import get_active_overlay_pids
            if win.get("pid") in get_active_overlay_pids():
                return True
        except Exception:
            pass
        title = win.get("title") or ""
        return any(m in title for m in IGNORED_WINDOW_MARKERS if m != "Runfold · 工作台")

    def _is_browser_tab_strip_click(self, win: Optional[dict[str, Any]], x: int, y: int) -> bool:
        """Detect clicks on Chrome/Edge top tab strip even when the active tab is Runfold · 工作台!"""
        if not win:
            return False
        proc = (win.get("process") or "").lower()
        if proc not in BROWSER_PROCESSES:
            return False
        rect = win.get("rect") or {}
        top = int(rect.get("top", 0))
        left = int(rect.get("left", 0))
        right = int(rect.get("right", left + int(rect.get("width", 0))))
        # Browser tab strip is top 0..54px (excluding rightmost window min/max/close buttons ~140px)
        return (top - 2) <= y <= (top + 54) and left <= x <= max(left, right - 140)

    def _is_ignored_window(self, win: Optional[dict[str, Any]], x: Optional[int] = None, y: Optional[int] = None) -> bool:
        if not win:
            return False
        # ALWAYS ignore our own floating overlays (recorder pill, docked drawers, HUD, cropper)
        if self._is_overlay_window(win):
            return True
        if not self._ignore_studio:
            return False
        title = win.get("title") or ""
        if "Runfold · 工作台" in title:
            # Allow clicking another tab in the SAME browser window that hosts Runfold · 工作台!
            if x is not None and y is not None and self._is_browser_tab_strip_click(win, x, y):
                return False
            return True
        return False

    def _is_ephemeral_shell_window(self, win: Optional[dict[str, Any]]) -> bool:
        if not win:
            return True
        proc = (win.get("process") or "").lower()
        cls = (win.get("class_name") or "").lower()
        return proc in EPHEMERAL_SHELL_PROCESSES or cls in EPHEMERAL_SHELL_CLASSES

    def _consume_gap_ms(self, ts: float) -> int:
        gap_ms = int((ts - self._last_event_time) * 1000)
        self._last_event_time = ts
        if not self._record_delays or not self._steps:
            return 0
        if gap_ms < self._min_delay_ms:
            return 0
        return gap_ms

    def _make_wait_step(self, gap_ms: int) -> dict[str, Any]:
        sec_lbl = f"{gap_ms / 1000.0:.1f}s" if gap_ms >= 1000 else f"{gap_ms}ms"
        step_id = new_id("step")
        self._gap_ids.add(step_id)
        return WorkflowStep(
            id=step_id, name=f"停顿等待 {sec_lbl}", type="wait",
            params={"ms": gap_ms, "smart_wait": False},
        ).model_dump()

    def _append_step(self, step: WorkflowStep, gap_ms: int = 0) -> None:
        target = self._target_list()
        if gap_ms >= self._min_delay_ms:
            if self._delay_mode == "inline":
                step.delay_before_ms = gap_ms
            else:
                target.append(self._make_wait_step(gap_ms))
                self._step_count += 1
        target.append(step.model_dump())
        self._step_count += 1

    def _maybe_record_window_switch(
        self,
        win: Optional[dict[str, Any]],
        gap_ms: int,
        allow_studio_host: bool = False,
    ) -> int:
        if not self._auto_window_activate or not win:
            return gap_ms
        if self._is_ephemeral_shell_window(win):
            return gap_ms
        hwnd = win.get("hwnd")
        title = (win.get("title") or "").strip()
        proc = (win.get("process") or "").strip()
        rect = win.get("rect") or {}
        if not hwnd or hwnd == self._last_window_hwnd or not title:
            return gap_ms
        # Skip tiny floating tooltips/menus/popups that won't exist during replay
        if int(rect.get("width", 0)) < 160 or int(rect.get("height", 0)) < 90:
            return gap_ms
        self._last_window_hwnd = hwnd

        from app.core.input_engine import REMOTE_DESKTOP_PROCESSES
        from app.core.window_engine import _extract_app_suffix
        import re as _re

        proc_lower = proc.lower()
        is_remote_proc = proc_lower in REMOTE_DESKTOP_PROCESSES
        dynamic_title_procs = BROWSER_PROCESSES | {
            "code.exe", "notepad.exe", "wps.exe", "et.exe", "excel.exe", "winword.exe",
        }
        timeout_s = 6
        step_comment = ""
        display_name = title[:18]

        if is_remote_proc and _re.fullmatch(r"[\d\s\-]{6,24}", title):
            title_pat = r"^\d[\d\s\-]{5,}$"
            timeout_s = 20
            step_comment = f"检测到远程桌面动态会话窗口（原标题：{title}），已自动泛化匹配并延长等待超时"
        elif proc_lower in dynamic_title_procs:
            # Browser / multi-doc app titles change constantly -> anchor on stable app suffix + process!
            suffix = _extract_app_suffix(title)
            title_pat = _re.escape(suffix) if suffix else ""
            display_name = suffix or proc.replace(".exe", "")
            step_comment = f"已自动泛化匹配进程「{proc}」，切换网页标签或文档标题也不会报错"
        else:
            # Escape regex special chars like (3), [v2], +, . so re.search NEVER fails!
            title_pat = _re.escape(title[:36])

        step = WorkflowStep(
            id=new_id("step"),
            name=f"切换窗口「{display_name}」",
            type="window_activate",
            comment=step_comment,
            params={
                "title_pattern": title_pat,
                "process_pattern": _re.escape(proc) if proc else "",
                "timeout_sec": timeout_s,
                "maximize": False,
                **({"allow_studio_host": True} if allow_studio_host else {}),
            },
        )
        self._append_step(step, gap_ms=gap_ms)
        return 0

    def _flush_text_buffer(self, press_enter: bool = False, check_ime: bool = True) -> None:
        if not self._text_buffer:
            self._text_focus_id = None
            self._text_before_uia = None
            self._ime_committed_text = None
            self._ime_dirty = False
            self._text_burst_id += 1
            return
        raw_text = "".join(self._text_buffer)
        focus_id = self._text_focus_id
        before_uia = self._text_before_uia
        committed = self._ime_committed_text

        self._text_buffer.clear()
        self._text_focus_id = None
        self._text_before_uia = None
        self._ime_committed_text = None
        self._ime_dirty = False
        self._text_burst_id += 1

        # Fresh UIA check ONLY if focus STILL remains inside the EXACT SAME editable control!
        # If Enter submitted the form or a click moved focus to another control (e.g. Chrome's
        # 'AI 模式' ButtonControl or webpage DocumentControl), cur will be None or cid != focus_id,
        # so we NEVER contaminate the user's real typed text!
        if check_ime and focus_id:
            cur = _read_focused_editable_uia()
            if cur is not None and cur[0] == focus_id:
                delta = _compute_committed_delta(before_uia, cur[1])
                if delta and _is_plausible_ime_commit(raw_text, delta):
                    committed = delta

        # Double-check even previously snapped IME text passes plausibility against final raw_text
        if committed and not _is_plausible_ime_commit(raw_text, committed):
            committed = None

        final_text = committed or raw_text

        if not final_text:
            return

        elapsed = max(0.05, self._last_key_ts - self._text_start_time)
        avg_char_ms = int(min(90, max(15, (elapsed * 1000) / max(1, len(final_text)))))
        step = WorkflowStep(
            id=new_id("step"),
            name=f"输入「{final_text[:16]}{'...' if len(final_text) > 16 else ''}」" + (" ↵" if press_enter else ""),
            type="text_input",
            params={
                "text": final_text,
                "mode": "auto",
                "clear_before": False,
                "press_enter": press_enter,
                "char_delay_ms": avg_char_ms,
            },
        )
        self._append_step(step, self._text_gap_ms)

    def _handle_click(self, ts: float, x: int, y: int, button: mouse.Button, pressed: bool) -> None:
        if self._paused:
            return
        btn_name = "left" if button == mouse.Button.left else ("right" if button == mouse.Button.right else "middle")
        with self._lock:
            self._win_alone_pending = False
            if pressed:
                # Flush typing using the already-captured live Chinese IME snapshot BEFORE click shifts focus!
                self._flush_text_buffer(press_enter=False, check_ime=True)

                win = get_window_at_point(x, y)
                if self._is_ignored_window(win, x, y):
                    self._down_pos = None
                    return
                thumb, patch = _capture_click_visuals(x, y) if self._capture_thumbnails else (None, None)
                self._down_pos = (x, y, btn_name, ts, thumb, patch, win)
                return

            if not self._down_pos:
                return
            sx, sy, sbtn, t0, thumb, patch, down_win = self._down_pos
            if sbtn != btn_name:
                return
            self._down_pos = None

            win = down_win or get_window_at_point(x, y)
            is_tab_click = self._is_browser_tab_strip_click(win, sx, sy)
            is_studio_host = bool(win and "Runfold · 工作台" in (win.get("title") or ""))
            tab_name = ""
            if is_tab_click and sbtn == "left":
                try:
                    from app.core.window_engine import UIAEngine
                    u = UIAEngine().control_from_point(sx, sy)
                    cname = (u.get("name") or "").strip()
                    ctype = (u.get("control_type") or "")
                    if cname and ("Tab" in ctype or not cname.startswith("关闭")) and "Runfold · 工作台" not in cname:
                        tab_name = cname[:80]
                except Exception:
                    tab_name = ""
                # If the user clicked the Runfold · 工作台 tab itself, ignore!
                if is_studio_host and not tab_name:
                    # Wait briefly to see if clicking switched away from Runfold · 工作台
                    time.sleep(0.06)
                    after_win = get_window_at_point(x, y)
                    after_title = (after_win.get("title") or "") if after_win else ""
                    if "Runfold · 工作台" in after_title:
                        return
                    elif after_title:
                        tab_name = after_title.split(" - ")[0].strip()[:60]

            dist = math.hypot(x - sx, y - sy)
            gap_ms = self._consume_gap_ms(t0)
            self._last_event_time = ts
            gap_ms = self._maybe_record_window_switch(win, gap_ms, allow_studio_host=is_studio_host or is_tab_click)

            if dist > 14:
                win_title = (win["title"] if win else "") or ""
                ephemeral = self._is_ephemeral_shell_window(win)
                use_rel = self._use_relative_coords and bool(win_title) and not ephemeral
                rel_x1 = sx - win["rect"]["left"] if win else 0
                rel_y1 = sy - win["rect"]["top"] if win else 0
                rel_x2 = x - win["rect"]["left"] if win else 0
                rel_y2 = y - win["rect"]["top"] if win else 0
                step = WorkflowStep(
                    id=new_id("step"),
                    name=f"拖拽 ({sx},{sy}) → ({x},{y})",
                    type="mouse_drag",
                    thumbnail=thumb,
                    params={
                        "x1": sx, "y1": sy, "x2": x, "y2": y, "button": sbtn,
                        "duration_sec": round(max(0.05, ts - t0), 2),
                        "relative_to_window": use_rel,
                        "window_title": "" if ephemeral else win_title,
                        "rel_x1": rel_x1, "rel_y1": rel_y1,
                        "rel_x2": rel_x2, "rel_y2": rel_y2,
                    },
                )
                self._append_step(step, gap_ms=gap_ms)
                self._last_click = None
                self._notify_change()
                return

            x, y = sx, sy
            cur_target = self._target_list()
            if (
                self._last_click
                and cur_target
                and cur_target[-1]["type"] == "mouse_click"
                and self._last_click[2] == btn_name
                and not cur_target[-1]["params"].get("hold_ms")
                and ts - t0 < 0.35 and (ts - self._last_click[3]) < 0.42
                and self._last_click[4] == (win or {}).get("hwnd")
                and math.hypot(x - self._last_click[0], y - self._last_click[1]) < 10
            ):
                cur_target[-1]["params"]["clicks"] = int(cur_target[-1]["params"].get("clicks", 1)) + 1
                if cur_target[-1]["params"]["clicks"] == 2:
                    cur_target[-1]["name"] = cur_target[-1]["name"].replace("点击", "双击", 1)
                self._last_click = None
                self._notify_change()
                return

            win_title = (win["title"] if win else "") or ""
            rel_x = x - win["rect"]["left"] if win else 0
            rel_y = y - win["rect"]["top"] if win else 0
            short_title = (tab_name[:16] if tab_name else (win_title[:16] if win_title else "桌面"))
            label = "切换浏览器页签" if tab_name else {"left": "左键点击", "right": "右键点击", "middle": "中键点击"}[btn_name]

            # If recording inside an in-card `loop_list` (`card_relative=True`), auto-capture card-relative offset!
            card_scope = self._active_card_scope() if not tab_name else None
            card_rel_params: dict[str, Any] = {}
            if card_scope and card_scope.get("card_anchor"):
                ax, ay = int(card_scope["card_anchor"][0]), int(card_scope["card_anchor"][1])
                cdx, cdy = int(x - ax), int(y - ay)
                card_rel_params = {
                    "relative_to_card": True,
                    "card_offset_x": cdx,
                    "card_offset_y": cdy,
                }
                step_name = f"{label} 卡片内位置 Δ({cdx:+d},{cdy:+d})"
            else:
                step_name = f"{label}「{short_title}」" if tab_name else f"{label}「{short_title}」({x}, {y})"

            proc_lower = ((win.get("process") or "") if win else "").lower()
            is_browser_click = proc_lower in BROWSER_PROCESSES and not tab_name
            step = WorkflowStep(
                id=new_id("step"),
                name=step_name,
                type="mouse_click",
                thumbnail=thumb,
                comment=(
                    "智能页签切换：优先按页签名称精准定位，顺序变化也能点中"
                    if tab_name
                    else ("卡片内相对偏移点击：循环每张卡片时自动跟随当前卡片坐标定位" if card_rel_params else "")
                ),
                params={
                    "x": x, "y": y, "button": btn_name, "clicks": 1,
                    "relative_to_window": (not card_rel_params) and self._use_relative_coords and bool(win_title) and not self._is_ephemeral_shell_window(win),
                    "window_title": "" if self._is_ephemeral_shell_window(win) else win_title,
                    "process_pattern": (win.get("process") or "") if win else "",
                    "rel_x": rel_x, "rel_y": rel_y,
                    "hold_ms": int((ts - t0) * 1000) if (ts - t0) >= 0.35 else 0,
                    **card_rel_params,
                    **({"tab_name": tab_name, "allow_studio_host": True} if tab_name else {}),
                    **({"ready_patch": patch, **({"check_ready": False} if is_browser_click else {})} if patch else {}),
                },
            )
            self._append_step(step, gap_ms=gap_ms)
            self._last_click = (x, y, btn_name, ts, (win or {}).get("hwnd"))
            if btn_name == "left":
                self._last_target_click_xy = (x, y)
                self._post_click_focus = None
                self._schedule_post_click_focus_probe()
            self._notify_change()

    def _handle_scroll(self, ts: float, x: int, y: int, dx: int, dy: int) -> None:
        if self._paused:
            return
        with self._lock:
            win = get_window_at_point(x, y)
            if self._is_ignored_window(win, x, y):
                return
            self._flush_text_buffer()
            target = self._target_list()
            win_title = (win["title"] if win else "") or ""
            ephemeral = self._is_ephemeral_shell_window(win)
            use_rel = self._use_relative_coords and bool(win_title) and not ephemeral
            rel_x = x - win["rect"]["left"] if win else 0
            rel_y = y - win["rect"]["top"] if win else 0
            for horizontal, clicks in ((False, dy), (True, dx)):
                if not clicks:
                    continue
                last = target[-1] if target else None
                if last and last["id"] == self._scroll_id and ts - self._last_event_time < 0.15:
                    params = last["params"]
                    if (params["horizontal"] == horizontal and clicks * params["clicks"] > 0
                            and (x, y) == (params["x"], params["y"])):
                        params["clicks"] += clicks
                        last["name"] = f"滚轮滚动 ({params['clicks']})"
                        self._last_event_time = ts
                        continue
                gap_ms = self._consume_gap_ms(ts)
                gap_ms = self._maybe_record_window_switch(win, gap_ms)
                scroll_params: dict[str, Any] = {"clicks": clicks, "x": x, "y": y, "horizontal": horizontal}
                if use_rel:
                    scroll_params.update({
                        "relative_to_window": True,
                        "window_title": win_title,
                        "rel_x": rel_x,
                        "rel_y": rel_y,
                    })
                step = WorkflowStep(
                    name=f"滚轮滚动 ({clicks})", type="mouse_scroll",
                    params=scroll_params,
                )
                self._append_step(step, gap_ms=gap_ms)
                self._scroll_id = step.id
            self._notify_change()

    def _handle_key_press(self, ts: float, key: Any) -> None:
        with self._lock:
            is_esc = (key == keyboard.Key.esc) or (getattr(key, "vk", None) == 0x1B)
            if is_esc and not self._pressed_mods and not self._paused:
                self._request_stop()
                return
            if self._paused:
                return
            if key in MODIFIER_KEYS:
                mod_name = MODIFIER_KEYS[key]
                if mod_name == "win" and not self._pressed_mods:
                    self._win_alone_pending = True
                    self._win_down_ts = ts
                else:
                    self._win_alone_pending = False
                self._pressed_mods.add(mod_name)
                return

            self._win_alone_pending = False

            active_non_shift = [m for m in ("ctrl", "alt", "win") if m in self._pressed_mods]
            if active_non_shift or ("shift" in self._pressed_mods and key in SPECIAL_KEY_NAMES):
                self._flush_text_buffer()
                kname = self._key_to_name(key)
                if kname:
                    mods = list(active_non_shift)
                    if "shift" in self._pressed_mods:
                        mods.append("shift")
                    combo = "+".join(mods + [kname])
                    gap_ms = self._consume_gap_ms(ts)
                    if combo == "ctrl+v":
                        from app.core.input_engine import get_clipboard_text
                        pasted = get_clipboard_text()
                        matched_var = self.match_live_var_for_text(pasted) if pasted else None
                        if matched_var:
                            step = WorkflowStep(
                                id=new_id("step"),
                                name=f"粘贴提取结果 {{{{{matched_var}}}}}",
                                type="text_input",
                                params={
                                    "text": f"{{{{{matched_var}}}}}",
                                    "mode": "auto",
                                    "clear_before": False,
                                    "press_enter": False,
                                    "restore_clipboard": True,
                                },
                            )
                            self._append_step(step, gap_ms=gap_ms)
                            self._notify_change()
                            return
                        if pasted and len(pasted) <= 4000:
                            step = WorkflowStep(
                                id=new_id("step"),
                                name=f"粘贴输入「{pasted[:16]}{'...' if len(pasted) > 16 else ''}」",
                                type="text_input",
                                params={
                                    "text": pasted,
                                    "mode": "clipboard",
                                    "clear_before": False,
                                    "press_enter": False,
                                    "restore_clipboard": True,
                                },
                            )
                            self._append_step(step, gap_ms=gap_ms)
                            self._notify_change()
                            return
                    step = WorkflowStep(
                        id=new_id("step"),
                        name=f"组合键 {combo.upper()}",
                        type="hotkey",
                        delay_after_ms=260 if combo == "alt+tab" else 0,
                        params={"keys": combo},
                    )
                    self._append_step(step, gap_ms=gap_ms)
                    self._notify_change()
                return

            if key == keyboard.Key.backspace and self._text_buffer:
                self._text_buffer.pop()
                self._last_event_time = ts
                self._last_key_ts = ts
                self._ime_dirty = True
                self._notify_change()
                return

            if key == keyboard.Key.enter and self._text_buffer:
                self._flush_text_buffer(press_enter=True, check_ime=True)
                self._last_event_time = ts
                self._notify_change()
                return

            if key == keyboard.Key.space and self._text_buffer:
                self._last_event_time = ts
                self._text_buffer.append(" ")
                self._last_key_ts = ts
                self._ime_dirty = True
                self._schedule_async_ime_snapshot()
                self._notify_change()
                return

            if hasattr(key, "char") and key.char and ord(key.char) >= 32:
                if not self._text_buffer:
                    self._text_gap_ms = self._consume_gap_ms(ts)
                    self._text_start_time = ts
                    self._text_burst_id += 1
                    self._ime_committed_text = None
                    self._text_focus_id = None
                    self._text_before_uia = None

                    # Capture exact focused editable control identity & pre-typing text
                    cur = _read_focused_editable_uia()
                    if cur is not None:
                        cid, cur_txt = cur
                        # Prefer the clean post-click pre-typing text if it belongs to the exact same control!
                        if (
                            self._post_click_focus is not None
                            and (ts - self._post_click_focus[0]) <= 5.0
                            and self._post_click_focus[1] == cid
                        ):
                            self._text_focus_id = cid
                            self._text_before_uia = self._post_click_focus[2]
                        else:
                            # OS may have already delivered this 1st ASCII char before our worker ran;
                            # strip that single trailing char so mixed English+Chinese never drops char #1.
                            before_txt = cur_txt
                            if (
                                len(key.char) == 1
                                and not _has_cjk(key.char)
                                and before_txt.endswith(key.char)
                            ):
                                before_txt = before_txt[:-1]
                            self._text_focus_id = cid
                            self._text_before_uia = before_txt
                    self._post_click_focus = None
                elif self._text_focus_id is None and len(self._text_buffer) <= 2:
                    # Lazy focus bind for windows that open asynchronously right after Win/hotkey (e.g. Start Search)
                    cur = _read_focused_editable_uia()
                    if cur is not None:
                        cid, cur_txt = cur
                        so_far = "".join(self._text_buffer) + key.char
                        if cur_txt == "" or cur_txt == so_far or cur_txt == "".join(self._text_buffer):
                            self._text_focus_id = cid
                            self._text_before_uia = ""
                self._text_buffer.append(key.char)
                self._last_event_time = ts
                self._last_key_ts = ts
                self._ime_dirty = True
                if key.char in "123456789" and len(self._text_buffer) >= 2:
                    self._schedule_async_ime_snapshot()
                self._notify_change()
                return

            if key in SPECIAL_KEY_NAMES:
                self._flush_text_buffer()
                kname = SPECIAL_KEY_NAMES[key]
                gap_ms = self._consume_gap_ms(ts)
                step = WorkflowStep(
                    id=new_id("step"),
                    name=f"按键 {kname.upper()}",
                    type="key_press",
                    params={"key": kname, "count": 1},
                )
                self._append_step(step, gap_ms=gap_ms)
                self._notify_change()

    def _handle_key_release(self, ts: float, key: Any) -> None:
        with self._lock:
            if key in MODIFIER_KEYS:
                mod_name = MODIFIER_KEYS[key]
                self._pressed_mods.discard(mod_name)
                if mod_name == "win" and self._win_alone_pending and (ts - self._win_down_ts) < 1.2:
                    self._win_alone_pending = False
                    if not self._paused:
                        self._flush_text_buffer()
                        gap_ms = self._consume_gap_ms(ts)
                        step = WorkflowStep(
                            id=new_id("step"),
                            name="按下 WIN 键（打开开始菜单）",
                            type="key_press",
                            delay_after_ms=450,
                            params={"key": "win", "count": 1},
                        )
                        self._append_step(step, gap_ms=gap_ms)
                        self._notify_change()

    def _key_to_name(self, key: Any) -> str:
        if key in SPECIAL_KEY_NAMES:
            return SPECIAL_KEY_NAMES[key]
        if hasattr(key, "vk") and key.vk is not None:
            vk = key.vk
            if 65 <= vk <= 90:
                return chr(vk).lower()
            if 48 <= vk <= 57:
                return chr(vk)
        if hasattr(key, "char") and key.char:
            return key.char.lower()
        return ""


recorder = ActionRecorder()
