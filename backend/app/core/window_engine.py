from __future__ import annotations
import ctypes
from ctypes import wintypes
import os
import re
import time
from collections import deque
from typing import Any, Callable, Optional
import psutil

from app.core.input_engine import InputEngine, ensure_dpi_aware, is_running_as_admin

ensure_dpi_aware()

user32 = ctypes.windll.user32
dwmapi = ctypes.windll.dwmapi
kernel32 = ctypes.windll.kernel32
advapi32 = ctypes.windll.advapi32

SW_RESTORE = 9
SW_SHOW = 5
SW_MAXIMIZE = 3
SW_MINIMIZE = 6
WM_CLOSE = 0x0010
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14


class _TOKEN_ELEVATION(ctypes.Structure):
    _fields_ = [("TokenIsElevated", wintypes.DWORD)]


def is_process_elevated(pid: int) -> bool:
    """Detect whether target PID runs elevated (UIPI blocks SendInput from non-elevated processes)."""
    if os.name != "nt" or not pid or int(pid) <= 0:
        return False
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    TOKEN_QUERY = 0x0008
    TOKEN_ELEVATION = 20
    try:
        ctypes.set_last_error(0)
        h_proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not h_proc:
            err = ctypes.get_last_error()
            if err == 5 and not is_running_as_admin():
                return True
            return False
        try:
            h_tok = wintypes.HANDLE()
            if not advapi32.OpenProcessToken(h_proc, TOKEN_QUERY, ctypes.byref(h_tok)):
                return False
            try:
                elev = _TOKEN_ELEVATION()
                ret_len = wintypes.DWORD(0)
                if advapi32.GetTokenInformation(
                    h_tok, TOKEN_ELEVATION, ctypes.byref(elev), ctypes.sizeof(elev), ctypes.byref(ret_len)
                ):
                    return bool(elev.TokenIsElevated)
            finally:
                kernel32.CloseHandle(h_tok)
        finally:
            kernel32.CloseHandle(h_proc)
    except Exception:
        return False
    return False


class RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG), ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _get_window_rect(hwnd: int) -> dict[str, int]:
    rect = RECT()
    hr = dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd),
        wintypes.DWORD(DWMWA_EXTENDED_FRAME_BOUNDS),
        ctypes.byref(rect),
        ctypes.sizeof(rect),
    )
    if hr != 0:
        user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect))
    return {
        "left": int(rect.left),
        "top": int(rect.top),
        "right": int(rect.right),
        "bottom": int(rect.bottom),
        "width": max(0, int(rect.right - rect.left)),
        "height": max(0, int(rect.bottom - rect.top)),
    }


def _is_window_cloaked(hwnd: int) -> bool:
    cloaked = wintypes.DWORD(0)
    hr = dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd),
        wintypes.DWORD(DWMWA_CLOAKED),
        ctypes.byref(cloaked),
        ctypes.sizeof(cloaked),
    )
    return hr == 0 and cloaked.value != 0


def _get_window_title(hwnd: int) -> str:
    length = user32.GetWindowTextLengthW(wintypes.HWND(hwnd))
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(wintypes.HWND(hwnd), buf, length + 1)
    return buf.value


def _get_window_class(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(wintypes.HWND(hwnd), buf, 256)
    return buf.value


def _get_window_pid_and_process(hwnd: int) -> tuple[int, str]:
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    pid_val = int(pid.value)
    proc_name = ""
    if pid_val > 0:
        try:
            proc_name = psutil.Process(pid_val).name()
        except Exception:
            proc_name = ""
    return pid_val, proc_name


def list_windows(include_empty_title: bool = False) -> list[dict[str, Any]]:
    windows: list[dict[str, Any]] = []

    def _callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(wintypes.HWND(hwnd)):
            return True
        if _is_window_cloaked(hwnd):
            return True
        title = _get_window_title(hwnd)
        if not include_empty_title and not title.strip():
            return True
        rect = _get_window_rect(hwnd)
        if rect["width"] < 20 or rect["height"] < 20:
            if not user32.IsIconic(wintypes.HWND(hwnd)):
                return True
        pid, proc = _get_window_pid_and_process(hwnd)
        windows.append(
            {
                "hwnd": int(hwnd),
                "title": title,
                "class_name": _get_window_class(hwnd),
                "pid": pid,
                "process": proc,
                "rect": rect,
                "minimized": bool(user32.IsIconic(wintypes.HWND(hwnd))),
                "foreground": int(hwnd) == int(user32.GetForegroundWindow()),
                "elevated": is_process_elevated(pid),
            }
        )
        return True

    user32.EnumWindows(WNDENUMPROC(_callback), 0)
    return windows


def _safe_pattern_match(pattern: str, text: str) -> bool:
    if not pattern:
        return True
    if not text:
        return False
    try:
        if re.search(pattern, text, re.IGNORECASE):
            return True
    except re.error:
        pass
    return pattern.lower() in text.lower()


def _extract_app_suffix(title: str) -> str:
    """Extract stable app name suffix from titles like '订单查询 - Google Chrome' -> 'Google Chrome'."""
    for sep in (" - ", " — ", " – ", " | "):
        if sep in title:
            tail = title.rsplit(sep, 1)[-1].strip()
            if len(tail) >= 2:
                return tail
    return ""


def _win_rank_key(w: dict[str, Any]) -> tuple[int, int, int]:
    """Prefer foreground, non-minimized, largest main application window."""
    r = w.get("rect") or {}
    area = max(0, int(r.get("width", 0))) * max(0, int(r.get("height", 0)))
    return (
        1 if w.get("foreground") else 0,
        0 if w.get("minimized") else 1,
        area,
    )


def find_window(
    title_pattern: str = "",
    process_pattern: str = "",
    hwnd: Optional[int] = None,
    allow_studio_host: bool = False,
) -> Optional[dict[str, Any]]:
    all_wins = list_windows(include_empty_title=bool(process_pattern or hwnd))
    if hwnd:
        for w in all_wins:
            if w["hwnd"] == int(hwnd):
                return w
        return None

    tp = (title_pattern or "").strip()
    pp = (process_pattern or "").strip()

    # Never pick AutoForge's own floating overlays (pill / HUD / cropper)
    try:
        from app.core.runtime_owner import get_active_overlay_pids
        overlay_pids = get_active_overlay_pids()
    except Exception:
        overlay_pids = set()

    def _not_overlay(w: dict[str, Any]) -> bool:
        if overlay_pids and w.get("pid") in overlay_pids:
            return False
        t = w.get("title") or ""
        return "Runfold 录制" not in t and "Runfold 运行" not in t and "Runfold 悬浮" not in t

    # Exclude AutoForge's own browser studio window when matching generic browser processes (unless explicitly allowed)
    def _not_autoforge_studio(w: dict[str, Any]) -> bool:
        if not _not_overlay(w):
            return False
        if allow_studio_host:
            return True
        t = w.get("title") or ""
        return "Runfold · 工作台" not in t

    # Tier 1: Both title_pattern and process_pattern match (regex or safe substring)
    tier1 = [
        w for w in all_wins
        if _not_overlay(w) and _safe_pattern_match(tp, w["title"]) and _safe_pattern_match(pp, w["process"])
    ]
    if tier1:
        # Prefer non-Studio window first if multiple match
        non_studio = [w for w in tier1 if "Runfold · 工作台" not in (w.get("title") or "")]
        pool = non_studio if (non_studio and not allow_studio_host) else tier1
        pool.sort(key=_win_rank_key, reverse=True)
        return pool[0]

    # Tier 2: App suffix fallback (e.g. browser tab changed from '百度 - Google Chrome' to '首页 - Google Chrome')
    suffix = _extract_app_suffix(tp)
    if suffix:
        tier2 = [
            w for w in all_wins
            if _not_autoforge_studio(w)
            and suffix.lower() in (w.get("title") or "").lower()
            and _safe_pattern_match(pp, w["process"])
        ]
        if tier2:
            tier2.sort(key=_win_rank_key, reverse=True)
            return tier2[0]

    # Tier 3: Process fallback — if document/tab title changed completely, still activate the app's main window!
    if pp:
        tier3 = [
            w for w in all_wins
            if _not_autoforge_studio(w)
            and _safe_pattern_match(pp, w["process"])
            and (w.get("title") or "").strip() != ""
        ]
        if not tier3:
            tier3 = [w for w in all_wins if _not_autoforge_studio(w) and _safe_pattern_match(pp, w["process"])]
        if tier3:
            tier3.sort(key=_win_rank_key, reverse=True)
            return tier3[0]

    # Tier 4: Loose token match on title when only title_pattern was provided
    if tp and not pp:
        clean_tp = re.sub(r"\\([()\[\].+*?^$|{}])", r"\1", tp)
        tokens = [tok for tok in re.split(r"[\s\-—_|/\\()\[\]]+", clean_tp) if len(tok) >= 2]
        if tokens:
            tail_tok = tokens[-1].lower()
            tier4 = [w for w in all_wins if _not_autoforge_studio(w) and tail_tok in (w.get("title") or "").lower()]
            if tier4:
                tier4.sort(key=_win_rank_key, reverse=True)
                return tier4[0]

    return None


def minimize_studio_windows() -> list[int]:
    """Minimize Runfold · 工作台 desktop/browser window(s) before running/debugging so target apps are unobstructed."""
    SW_MINIMIZE = 6
    minimized: list[int] = []
    try:
        from app.core.runtime_owner import get_active_overlay_pids
        overlay_pids = get_active_overlay_pids()
    except Exception:
        overlay_pids = set()
    try:
        for w in list_windows(include_empty_title=False):
            if w.get("pid") in overlay_pids:
                continue
            title = w.get("title") or ""
            if "Runfold · 工作台" in title and not w.get("minimized"):
                hwnd = int(w["hwnd"])
                user32.ShowWindow(wintypes.HWND(hwnd), SW_MINIMIZE)
                minimized.append(hwnd)
    except Exception:
        pass
    return minimized


def restore_studio_windows(hwnds: Optional[list[int]] = None) -> None:
    """Restore previously minimized Runfold · 工作台 window(s) cleanly."""
    targets = list(hwnds or [])
    if not targets:
        try:
            for w in list_windows(include_empty_title=False):
                if "Runfold · 工作台" in (w.get("title") or ""):
                    targets.append(int(w["hwnd"]))
        except Exception:
            pass
    for h in targets:
        try:
            if user32.IsWindow(wintypes.HWND(h)):
                if user32.IsIconic(wintypes.HWND(h)):
                    user32.ShowWindow(wintypes.HWND(h), SW_RESTORE)
                user32.SetForegroundWindow(wintypes.HWND(h))
        except Exception:
            pass


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


user32.WindowFromPoint.argtypes = (POINT,)
user32.WindowFromPoint.restype = wintypes.HWND
user32.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
user32.GetAncestor.restype = wintypes.HWND
user32.GetForegroundWindow.restype = wintypes.HWND


def get_window_at_point(x: int, y: int) -> Optional[dict[str, Any]]:
    hwnd = user32.WindowFromPoint(POINT(int(x), int(y)))
    if not hwnd:
        return None
    # GA_ROOT = 2
    root = user32.GetAncestor(hwnd, 2) or hwnd
    title = _get_window_title(root)
    rect = _get_window_rect(root)
    pid, proc = _get_window_pid_and_process(root)
    return {
        "hwnd": int(root),
        "title": title,
        "class_name": _get_window_class(root),
        "pid": pid,
        "process": proc,
        "rect": rect,
    }


def activate_window(
    title_pattern: str = "",
    process_pattern: str = "",
    hwnd: Optional[int] = None,
    timeout_sec: float = 5.0,
    maximize: bool = False,
    move_rect: Optional[tuple[int, int, int, int]] = None,
    allow_studio_host: bool = False,
) -> dict[str, Any]:
    deadline = time.time() + max(0.2, timeout_sec)
    target = None
    while time.time() <= deadline:
        target = find_window(
            title_pattern=title_pattern,
            process_pattern=process_pattern,
            hwnd=hwnd,
            allow_studio_host=allow_studio_host,
        )
        if target:
            break
        time.sleep(0.15)

    if not target:
        raise RuntimeError(f"未找到目标窗口 (title='{title_pattern}', process='{process_pattern}')")

    h = target["hwnd"]
    # Fast-path: already foreground & visible with no resize/maximize needed
    if (
        int(user32.GetForegroundWindow()) == int(h)
        and not user32.IsIconic(wintypes.HWND(h))
        and not maximize
        and not move_rect
    ):
        target["rect"] = _get_window_rect(h)
        target["foreground"] = True
        return target

    if user32.IsIconic(wintypes.HWND(h)):
        user32.ShowWindow(wintypes.HWND(h), SW_RESTORE)
        time.sleep(0.1)

    # Reliable foreground activation using AttachThreadInput trick
    fg = user32.GetForegroundWindow()
    cur_tid = kernel32.GetCurrentThreadId()
    fg_tid = user32.GetWindowThreadProcessId(wintypes.HWND(fg), None) if fg else 0
    tgt_tid = user32.GetWindowThreadProcessId(wintypes.HWND(h), None)

    attached_fg = False
    attached_tgt = False
    try:
        if fg_tid and fg_tid != cur_tid:
            attached_fg = bool(user32.AttachThreadInput(fg_tid, cur_tid, True))
        if tgt_tid and tgt_tid != cur_tid:
            attached_tgt = bool(user32.AttachThreadInput(tgt_tid, cur_tid, True))
        user32.BringWindowToTop(wintypes.HWND(h))
        user32.ShowWindow(wintypes.HWND(h), SW_MAXIMIZE if maximize else SW_SHOW)
        if not user32.SetForegroundWindow(wintypes.HWND(h)):
            # Brief Alt tap releases Windows foreground lock
            user32.keybd_event(0x12, 0, 0, 0)
            user32.keybd_event(0x12, 0, 2, 0)
            user32.SetForegroundWindow(wintypes.HWND(h))
    finally:
        if attached_fg:
            user32.AttachThreadInput(fg_tid, cur_tid, False)
        if attached_tgt:
            user32.AttachThreadInput(tgt_tid, cur_tid, False)

    if move_rect:
        x, y, w, ht = move_rect
        user32.MoveWindow(wintypes.HWND(h), int(x), int(y), int(w), int(ht), True)

    time.sleep(0.12)
    target["rect"] = _get_window_rect(h)
    target["foreground"] = True
    return target


def wait_window(
    title_pattern: str = "",
    process_pattern: str = "",
    state: str = "appear",  # appear | close
    timeout_sec: float = 15.0,
) -> Optional[dict[str, Any]]:
    deadline = time.time() + max(0.5, timeout_sec)
    while time.time() <= deadline:
        found = find_window(title_pattern=title_pattern, process_pattern=process_pattern)
        if state == "appear" and found:
            return found
        if state == "close" and not found:
            return None
        time.sleep(0.2)
    raise TimeoutError(f"等待窗口 {state} 超时: title='{title_pattern}', process='{process_pattern}'")


def resolve_coords(
    x: int,
    y: int,
    window_title: str = "",
    process_name: str = "",
    relative_to_window: bool = False,
) -> tuple[int, int]:
    if not relative_to_window or (not window_title and not process_name):
        return int(x), int(y)
    win = find_window(title_pattern=window_title, process_pattern=process_name)
    if not win:
        raise RuntimeError(f"计算相对坐标失败，未找到窗口: {window_title or process_name}")
    r = win["rect"]
    return int(r["left"] + x), int(r["top"] + y)


def control_window(
    title_pattern: str = "",
    process_pattern: str = "",
    hwnd: Optional[int] = None,
    action: str = "close",
    timeout_sec: float = 5.0,
    force_kill: bool = False,
) -> dict[str, Any]:
    """Lifecycle control for desktop windows: close / minimize / restore / maximize / topmost / untopmost."""
    act = (action or "close").strip().lower()
    if act not in ("close", "minimize", "restore", "maximize", "topmost", "untopmost"):
        raise ValueError(f"不支持的窗口控制动作: {action}")
    deadline = time.time() + max(0.2, float(timeout_sec or 5.0))
    target = None
    while time.time() <= deadline:
        target = find_window(title_pattern=title_pattern, process_pattern=process_pattern, hwnd=hwnd)
        if target:
            break
        time.sleep(0.15)
    if not target:
        raise RuntimeError(f"未找到目标窗口 (title='{title_pattern}', process='{process_pattern}')")

    h = wintypes.HWND(int(target["hwnd"]))
    pid = int(target.get("pid") or 0)
    killed = False
    if act == "close":
        user32.PostMessageW(h, WM_CLOSE, 0, 0)
        if force_kill:
            kill_deadline = time.time() + 2.5
            while time.time() < kill_deadline:
                if not user32.IsWindow(h):
                    break
                time.sleep(0.12)
            if user32.IsWindow(h) and pid > 0:
                try:
                    psutil.Process(pid).terminate()
                    killed = True
                except Exception:
                    pass
    elif act == "minimize":
        user32.ShowWindow(h, SW_MINIMIZE)
    elif act == "restore":
        user32.ShowWindow(h, SW_RESTORE)
    elif act == "maximize":
        user32.ShowWindow(h, SW_MAXIMIZE)
    elif act == "topmost":
        user32.SetWindowPos(h, wintypes.HWND(HWND_TOPMOST), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)
    elif act == "untopmost":
        user32.SetWindowPos(h, wintypes.HWND(HWND_NOTOPMOST), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)

    return {
        "hwnd": int(target["hwnd"]),
        "title": target.get("title", ""),
        "process": target.get("process", ""),
        "action": act,
        "force_killed": killed,
    }


def _find_native_file_dialog(dialog_title: str = "") -> Optional[dict[str, Any]]:
    wins = list_windows(include_empty_title=False)
    if dialog_title.strip():
        return find_window(title_pattern=dialog_title.strip())
    title_re = re.compile(r"打开|另存为|保存|选择文件|上传|Open|Save(?:\s+As)?|Choose\s+File", re.IGNORECASE)
    dialogs = [w for w in wins if w.get("class_name") == "#32770" and title_re.search(w.get("title") or "")]
    if not dialogs:
        dialogs = [w for w in wins if w.get("class_name") == "#32770"]
    if not dialogs:
        dialogs = [w for w in wins if title_re.search(w.get("title") or "") and "Runfold" not in (w.get("title") or "")]
    if not dialogs:
        return None
    dialogs.sort(key=_win_rank_key, reverse=True)
    return dialogs[0]


def fill_file_dialog(
    file_path: str,
    dialog_title: str = "",
    timeout_sec: float = 10.0,
    input_engine: Optional[InputEngine] = None,
) -> dict[str, Any]:
    """Locate a Windows native Open/Save file dialog (#32770), fill `file_path`, and confirm."""
    raw = (file_path or "").strip()
    if not raw:
        raise ValueError("请填写要填入文件对话框的本地路径")
    abs_path = os.path.abspath(os.path.expanduser(os.path.expandvars(raw)))
    parent_dir = os.path.dirname(abs_path)
    if not os.path.exists(abs_path) and not os.path.isdir(parent_dir):
        raise FileNotFoundError(f"文件路径或其父目录不存在: {abs_path}")

    deadline = time.time() + max(0.5, float(timeout_sec or 10.0))
    dlg = None
    while time.time() <= deadline:
        dlg = _find_native_file_dialog(dialog_title)
        if dlg:
            break
        time.sleep(0.18)
    if not dlg:
        raise TimeoutError(f"等待系统文件对话框超时（title='{dialog_title}'）")

    activate_window(hwnd=dlg["hwnd"], timeout_sec=2.0)
    eng = input_engine or InputEngine()
    filled_via = "clipboard_fallback"

    try:
        import uiautomation as auto

        with auto.UIAutomationInitializerInThread():
            root = auto.ControlFromHandle(int(dlg["hwnd"]))
            if root:
                edit_ctrl = None
                confirm_btn = None
                queue = deque([(root, 0)])
                visited = 0
                edit_candidates: list[Any] = []
                while queue and visited < 600:
                    curr, depth = queue.popleft()
                    visited += 1
                    try:
                        ctype = str(curr.ControlTypeName or "")
                        aid = str(curr.AutomationId or "")
                        cname = str(curr.Name or "")
                        if ctype == "EditControl" and curr.IsEnabled and not curr.IsOffscreen:
                            if aid == "1148" or re.search(r"文件名|File\s*name", cname, re.IGNORECASE):
                                edit_ctrl = curr
                            else:
                                edit_candidates.append(curr)
                        elif ctype == "ButtonControl" and curr.IsEnabled and not curr.IsOffscreen:
                            if aid == "1" or re.search(r"^(打开|保存|确定|Open|Save)(\(\&[OS]\))?$", cname.strip(), re.IGNORECASE):
                                confirm_btn = curr
                        if depth < 8:
                            for ch in curr.GetChildren():
                                queue.append((ch, depth + 1))
                    except Exception:
                        pass

                if edit_ctrl is None and edit_candidates:
                    edit_ctrl = edit_candidates[-1]

                if edit_ctrl is not None:
                    try:
                        edit_ctrl.SetFocus()
                    except Exception:
                        pass
                    set_ok = False
                    try:
                        vp = edit_ctrl.GetValuePattern()
                        if vp and not getattr(vp, "IsReadOnly", False):
                            vp.SetValue(abs_path)
                            set_ok = True
                            filled_via = "uia_value_pattern"
                    except Exception:
                        pass
                    if not set_ok:
                        rect = edit_ctrl.BoundingRectangle
                        if rect:
                            eng.smart_input(
                                abs_path,
                                mode="clipboard",
                                click_x=int((rect.left + rect.right) // 2),
                                click_y=int((rect.top + rect.bottom) // 2),
                                clear_before=True,
                                press_enter=False,
                            )
                            filled_via = "uia_clipboard"
                            set_ok = True
                    if set_ok:
                        time.sleep(0.12)
                        if confirm_btn is not None:
                            try:
                                inv = confirm_btn.GetInvokePattern()
                                if inv:
                                    inv.Invoke()
                                else:
                                    br = confirm_btn.BoundingRectangle
                                    if br:
                                        eng.click(int((br.left + br.right) // 2), int((br.top + br.bottom) // 2))
                                    else:
                                        eng.key_press("enter")
                            except Exception:
                                eng.key_press("enter")
                        else:
                            eng.key_press("enter")
                        return {"ok": True, "path": abs_path, "dialog_title": dlg.get("title", ""), "via": filled_via}
    except Exception:
        pass

    # Fallback: type/paste path into focused filename box and press Enter
    eng.smart_input(abs_path, mode="clipboard", clear_before=True, press_enter=True)
    return {"ok": True, "path": abs_path, "dialog_title": dlg.get("title", ""), "via": filled_via}


# ---- Windows UI Automation (UIA) Engine ----
class UIAEngine:
    def __init__(self, stop_checker: Optional[Callable[[], None]] = None) -> None:
        self._stop_checker = stop_checker

    @staticmethod
    def _actionable(ctrl: Any) -> bool:
        if not ctrl.IsEnabled or ctrl.IsOffscreen:
            return False
        rect = ctrl.BoundingRectangle
        return bool(rect and rect.right > rect.left and rect.bottom > rect.top)

    """Thread-safe Windows UI Automation engine for real desktop control inspection and interaction."""

    def _serialize_control(self, ctrl: Any) -> dict[str, Any]:
        rect = ctrl.BoundingRectangle
        box = {
            "left": int(rect.left) if rect else 0,
            "top": int(rect.top) if rect else 0,
            "right": int(rect.right) if rect else 0,
            "bottom": int(rect.bottom) if rect else 0,
            "width": int(rect.width()) if rect else 0,
            "height": int(rect.height()) if rect else 0,
        }
        val = ""
        try:
            vp = ctrl.GetValuePattern()
            if vp:
                val = vp.Value or ""
        except Exception:
            pass
        return {
            "name": ctrl.Name or "",
            "control_type": ctrl.ControlTypeName or "",
            "automation_id": ctrl.AutomationId or "",
            "class_name": ctrl.ClassName or "",
            "value": val,
            "rect": box,
            "cx": box["left"] + box["width"] // 2,
            "cy": box["top"] + box["height"] // 2,
            "is_enabled": bool(getattr(ctrl, "IsEnabled", True)),
        }

    def control_from_point(self, x: int, y: int) -> dict[str, Any]:
        import uiautomation as auto

        with auto.UIAutomationInitializerInThread():
            ctrl = auto.ControlFromPoint(int(x), int(y))
            if not ctrl:
                return {}
            info = self._serialize_control(ctrl)
            try:
                top = ctrl.GetTopLevelControl()
                if top:
                    info["window_title"] = top.Name or ""
                    info["window_hwnd"] = int(top.NativeWindowHandle or 0)
            except Exception:
                pass
            return info

    def inspect_window_tree(self, hwnd: int, max_depth: int = 5, max_nodes: int = 250) -> dict[str, Any]:
        import uiautomation as auto

        count = 0

        def walk(node: Any, depth: int) -> dict[str, Any]:
            nonlocal count
            count += 1
            data = self._serialize_control(node)
            children_data = []
            if depth < max_depth and count < max_nodes:
                try:
                    for ch in node.GetChildren():
                        if count >= max_nodes:
                            break
                        children_data.append(walk(ch, depth + 1))
                except Exception:
                    pass
            data["children"] = children_data
            return data

        with auto.UIAutomationInitializerInThread():
            root = auto.ControlFromHandle(int(hwnd))
            if not root:
                raise RuntimeError(f"无法读取窗口句柄 {hwnd} 的 UIA 控件树")
            return walk(root, 0)

    def _find_control_in_thread(
        self,
        auto: Any,
        window_title: str = "",
        process_name: str = "",
        control_name: str = "",
        automation_id: str = "",
        control_type: str = "",
        class_name: str = "",
        index: int = 0,
        timeout_sec: float = 5.0,
        actionable: bool = False,
        max_depth: int = 18,
        max_nodes: int = 4500,
    ) -> Any:
        deadline = time.monotonic() + max(0.1, timeout_sec)
        while time.monotonic() < deadline:
            if self._stop_checker:
                self._stop_checker()
            root = auto.GetRootControl()
            if window_title or process_name:
                win = find_window(title_pattern=window_title, process_pattern=process_name)
                if win:
                    root = auto.ControlFromHandle(win["hwnd"])
                else:
                    time.sleep(min(0.15, max(0, deadline - time.monotonic())))
                    continue

            matched = []
            queue = deque([(root, 0)])
            visited = 0
            while queue and visited < max_nodes and time.monotonic() < deadline:
                if self._stop_checker and visited % 32 == 0:
                    self._stop_checker()
                curr, depth = queue.popleft()
                visited += 1
                if depth > 0:
                    ok = True
                    if control_name and not re.search(control_name, curr.Name or "", re.IGNORECASE):
                        ok = False
                    if ok and automation_id and (curr.AutomationId or "") != automation_id:
                        ok = False
                    if ok and control_type:
                        ct = (curr.ControlTypeName or "").lower()
                        want = control_type.lower()
                        if want not in ct:
                            ok = False
                    if ok and class_name and not re.search(class_name, curr.ClassName or "", re.IGNORECASE):
                        ok = False
                    if ok:
                        matched.append(curr)
                        if len(matched) > index:
                            # Keep the original ordinal when the requested item is disabled.
                            if actionable and not self._actionable(matched[index]):
                                break
                            return matched[index]
                if depth < max_depth:
                    try:
                        for ch in curr.GetChildren():
                            queue.append((ch, depth + 1))
                    except Exception:
                        pass
            time.sleep(min(0.15, max(0, deadline - time.monotonic())))

        raise RuntimeError(
            f"未找到就绪的 UIA 控件 (window='{window_title}', name='{control_name}', id='{automation_id}', type='{control_type}')"
        )

    @staticmethod
    def _is_plain_uia_filter(pattern: str) -> bool:
        if not pattern:
            return True
        return not any(ch in pattern for ch in "^$*+?{}[]\\|()")

    @staticmethod
    def _load_native_uia() -> Any:
        if os.environ.get("RUNFOLD_DISABLE_NATIVE") == "1":
            return None
        try:
            import sys
            from unittest.mock import NonCallableMock
            if isinstance(sys.modules.get("uiautomation"), NonCallableMock):
                return None
            from app.core.sensory_motor import get_native_backend
            if get_native_backend() == "python":
                return None
            import runfold_native
            return runfold_native if hasattr(runfold_native, "uia_probe_control") else None
        except Exception:
            return None

    def probe_control_exists(
        self,
        window_title: str = "",
        process_name: str = "",
        control_name: str = "",
        automation_id: str = "",
        control_type: str = "",
        class_name: str = "",
        index: int = 0,
    ) -> Optional[bool]:
        """Single fast non-activating UIA readiness probe for step coupling and wait_any."""
        if not any((control_name, automation_id, control_type, class_name)):
            return None
        if (window_title or process_name) and all(
            self._is_plain_uia_filter(v)
            for v in (window_title, process_name, control_name, class_name)
        ):
            native = self._load_native_uia()
            if native is not None:
                try:
                    return bool(
                        native.uia_probe_control(
                            window_title=window_title,
                            process_name=process_name,
                            control_name=control_name,
                            automation_id=automation_id,
                            control_type=control_type,
                            class_name=class_name,
                            index=max(0, int(index)),
                        )
                    )
                except Exception:
                    pass
        try:
            import uiautomation as auto

            with auto.UIAutomationInitializerInThread():
                if window_title or process_name:
                    win = find_window(title_pattern=window_title, process_pattern=process_name)
                    if not win:
                        return False
                self._find_control_in_thread(
                    auto,
                    window_title=window_title,
                    process_name=process_name,
                    control_name=control_name,
                    automation_id=automation_id,
                    control_type=control_type,
                    class_name=class_name,
                    index=index,
                    timeout_sec=0.2,
                    actionable=True,
                )
                return True
        except Exception:
            return False

    @staticmethod
    def _try_silent_click(ctrl: Any) -> bool:
        """Invoke, toggle, or select a UIA control without activating foreground focus or moving the cursor."""
        for getter, action in (
            ("GetInvokePattern", lambda pat: pat.Invoke()),
            ("GetTogglePattern", lambda pat: pat.Toggle()),
            ("GetSelectionItemPattern", lambda pat: pat.Select()),
        ):
            try:
                fn = getattr(ctrl, getter, None)
                pat = fn() if fn else None
                if pat:
                    action(pat)
                    return True
            except Exception:
                pass
        return False

    def click_control(
        self,
        window_title: str = "",
        process_name: str = "",
        control_name: str = "",
        automation_id: str = "",
        control_type: str = "",
        class_name: str = "",
        index: int = 0,
        timeout_sec: float = 5.0,
        use_invoke: bool = False,
        silent: bool = False,
        fallback_foreground: bool = False,
        toggle_state: str = "click",
        button: str = "left",
        clicks: int = 1,
        input_engine: Optional[InputEngine] = None,
    ) -> dict[str, Any]:
        import uiautomation as auto

        if not silent and (window_title or process_name):
            activate_window(title_pattern=window_title, process_pattern=process_name, timeout_sec=timeout_sec)

        tstate = (toggle_state or "click").strip().lower()
        with auto.UIAutomationInitializerInThread():
            ctrl = self._find_control_in_thread(
                auto, window_title, process_name, control_name, automation_id, control_type, class_name, index, timeout_sec,
                actionable=True,
            )
            info = self._serialize_control(ctrl)

            # Idempotent checkbox/toggle handling
            if tstate in ("check", "uncheck"):
                want = 1 if tstate == "check" else 0
                try:
                    tpat = ctrl.GetTogglePattern()
                    if tpat is not None:
                        cur_state = getattr(tpat, "CurrentToggleState", None)
                        if cur_state is None:
                            cur_state = getattr(tpat, "ToggleState", None)
                        if cur_state is not None and int(cur_state) == want:
                            info["already_in_state"] = True
                            info["toggle_state"] = tstate
                            info["silent"] = bool(silent)
                            return info
                        tpat.Toggle()
                        info["toggle_state"] = tstate
                        info["silent"] = True
                        return info
                except Exception:
                    pass

            if (silent or use_invoke) and button == "left" and clicks == 1:
                if self._try_silent_click(ctrl):
                    info["silent"] = True
                    return info
            if silent:
                if not fallback_foreground:
                    raise RuntimeError("目标控件不支持后台静默点击（缺少 Invoke/Toggle/SelectionItem Pattern）")
                if window_title or process_name:
                    activate_window(title_pattern=window_title, process_pattern=process_name, timeout_sec=timeout_sec)
                info["silent"] = False
                info["fallback_foreground"] = True
            eng = input_engine or InputEngine()
            eng.click(info["cx"], info["cy"], button=button, clicks=clicks)
            return info

    def set_text(
        self,
        text: str,
        window_title: str = "",
        process_name: str = "",
        control_name: str = "",
        automation_id: str = "",
        control_type: str = "",
        class_name: str = "",
        index: int = 0,
        timeout_sec: float = 5.0,
        method: str = "auto",  # auto | value_pattern | unicode | clipboard
        clear_before: bool = True,
        press_enter: bool = False,
        silent: bool = False,
        fallback_foreground: bool = False,
        input_engine: Optional[InputEngine] = None,
    ) -> dict[str, Any]:
        import uiautomation as auto

        if not silent and (window_title or process_name):
            activate_window(title_pattern=window_title, process_pattern=process_name, timeout_sec=timeout_sec)

        with auto.UIAutomationInitializerInThread():
            ctrl = self._find_control_in_thread(
                auto, window_title, process_name, control_name, automation_id, control_type, class_name, index, timeout_sec,
                actionable=True,
            )
            info = self._serialize_control(ctrl)
            eng = input_engine or InputEngine()

            if method in ("auto", "value_pattern") or silent:
                try:
                    vp = ctrl.GetValuePattern()
                    if vp and not getattr(vp, "IsReadOnly", False):
                        if not silent:
                            ctrl.SetFocus()
                        vp.SetValue(text)
                        if press_enter:
                            if silent and not fallback_foreground:
                                raise RuntimeError("后台静默写入不支持同时发送回车按键")
                            if silent and fallback_foreground:
                                if window_title or process_name:
                                    activate_window(title_pattern=window_title, process_pattern=process_name, timeout_sec=timeout_sec)
                                info["fallback_foreground"] = True
                            time.sleep(0.05)
                            eng.key_press("enter")
                        if silent and not info.get("fallback_foreground"):
                            info["silent"] = True
                        return info
                except Exception as exc:
                    if silent and not fallback_foreground:
                        raise RuntimeError(f"目标控件不支持后台静默写入：{exc}") from exc
                    if method == "value_pattern" and not (silent and fallback_foreground):
                        raise

            if silent:
                if not fallback_foreground:
                    raise RuntimeError("目标控件不支持后台静默写入（缺少可写 ValuePattern）")
                if window_title or process_name:
                    activate_window(title_pattern=window_title, process_pattern=process_name, timeout_sec=timeout_sec)
                info["silent"] = False
                info["fallback_foreground"] = True

            # Fallback to realistic focus + IME-proof input
            try:
                ctrl.SetFocus()
            except Exception:
                pass
            eng.smart_input(
                text=text,
                mode="clipboard" if method == "clipboard" else "unicode",
                click_x=info["cx"],
                click_y=info["cy"],
                clear_before=clear_before,
                press_enter=press_enter,
            )
            return info

    def get_text(
        self,
        window_title: str = "",
        process_name: str = "",
        control_name: str = "",
        automation_id: str = "",
        control_type: str = "",
        class_name: str = "",
        index: int = 0,
        timeout_sec: float = 5.0,
    ) -> str:
        import uiautomation as auto

        with auto.UIAutomationInitializerInThread():
            ctrl = self._find_control_in_thread(
                auto, window_title, process_name, control_name, automation_id, control_type, class_name, index, timeout_sec
            )
            try:
                vp = ctrl.GetValuePattern()
                if vp and vp.Value is not None:
                    return str(vp.Value)
            except Exception:
                pass
            # Avoid DocumentPattern full-webpage dump when targeting a generic container/document
            ctrl_type_name = str(getattr(ctrl, "ControlTypeName", "") or "")
            if ctrl_type_name != "DocumentControl":
                try:
                    tp = ctrl.GetTextPattern()
                    if tp:
                        doc_txt = str(tp.DocumentRange.GetText(-1) or "")
                        if doc_txt and (len(doc_txt) <= 800 or not ctrl.Name):
                            return doc_txt
                except Exception:
                    pass
            try:
                lp = ctrl.GetLegacyIAccessiblePattern()
                if lp and lp.Value:
                    return str(lp.Value)
            except Exception:
                pass
            return str(ctrl.Name or "")

    def snapshot_visible_controls(
        self,
        hwnd: int,
        max_depth: int = 6,
        max_nodes: int = 380,
    ) -> list[dict[str, Any]]:
        """
        Capture a flat list of visible UIA control bounding boxes inside `hwnd`
        for zero-lag live hover highlighting in the desktop control picker overlay.
        """
        import uiautomation as auto

        controls: list[dict[str, Any]] = []
        win_rect = _get_window_rect(int(hwnd))
        wl, wt, wr, wb = win_rect["left"], win_rect["top"], win_rect["right"], win_rect["bottom"]

        with auto.UIAutomationInitializerInThread():
            root = auto.ControlFromHandle(int(hwnd))
            if not root:
                return []
            queue = deque([(root, 0)])
            visited = 0
            while queue and visited < max_nodes:
                curr, depth = queue.popleft()
                visited += 1
                try:
                    rect = curr.BoundingRectangle
                    if rect:
                        l, t, r, b = int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
                        w, h = r - l, b - t
                        if w >= 6 and h >= 6 and r > wl and l < wr and b > wt and t < wb:
                            controls.append(
                                {
                                    "name": curr.Name or "",
                                    "control_type": curr.ControlTypeName or "",
                                    "automation_id": curr.AutomationId or "",
                                    "class_name": curr.ClassName or "",
                                    "rect": {"left": l, "top": t, "right": r, "bottom": b, "width": w, "height": h},
                                    "area": w * h,
                                    "depth": depth,
                                }
                            )
                except Exception:
                    pass
                if depth < max_depth:
                    try:
                        for ch in curr.GetChildren():
                            queue.append((ch, depth + 1))
                    except Exception:
                        pass
        return controls

    def snapshot_control_tree(
        self,
        hwnd: int,
        max_depth: int = 10,
        max_nodes: int = 1200,
    ) -> list[dict[str, Any]]:
        """
        Flat UIA tree snapshot WITH parent links so the interactive list picker can derive
        "all sibling items of the hovered level" exactly like the browser DevTools picker.
        """
        import uiautomation as auto

        nodes: list[dict[str, Any]] = []
        with auto.UIAutomationInitializerInThread():
            root = auto.ControlFromHandle(int(hwnd))
            if not root:
                return []
            queue = deque([(root, 0, -1)])
            visited = 0
            while queue and visited < max_nodes:
                curr, depth, parent_idx = queue.popleft()
                visited += 1
                my_idx = len(nodes)
                try:
                    rect = curr.BoundingRectangle
                    if rect:
                        l, t, r, b = int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
                        box = {"left": l, "top": t, "right": r, "bottom": b, "width": max(0, r - l), "height": max(0, b - t)}
                    else:
                        box = {"left": 0, "top": 0, "right": 0, "bottom": 0, "width": 0, "height": 0}
                except Exception:
                    box = {"left": 0, "top": 0, "right": 0, "bottom": 0, "width": 0, "height": 0}
                try:
                    name = curr.Name or ""
                except Exception:
                    name = ""
                try:
                    ctype = curr.ControlTypeName or ""
                except Exception:
                    ctype = ""
                try:
                    aid = curr.AutomationId or ""
                except Exception:
                    aid = ""
                try:
                    cls = curr.ClassName or ""
                except Exception:
                    cls = ""
                nodes.append(
                    {
                        "index": my_idx,
                        "parent": parent_idx,
                        "depth": depth,
                        "name": name,
                        "control_type": ctype,
                        "automation_id": aid,
                        "class_name": cls,
                        "rect": box,
                        "area": max(0, box["width"]) * max(0, box["height"]),
                    }
                )
                if depth < max_depth:
                    try:
                        for ch in curr.GetChildren():
                            queue.append((ch, depth + 1, my_idx))
                    except Exception:
                        pass
        return nodes

    def find_list_items(
        self,
        window_title: str = "",
        process_name: str = "",
        control_type: str = "ListItemControl",
        control_name: str = "",
        region: Optional[dict[str, int]] = None,
        max_nodes: int = 3600,
        class_name: str = "",
        automation_id: str = "",
        container: Optional[dict[str, Any]] = None,
        size: Optional[dict[str, int]] = None,
        size_tolerance: float = 0.4,
        actionable: bool = False,
    ) -> list[dict[str, Any]]:
        """
        Discover visible desktop list/card items inside a Windows application via UIA.
        Works natively on WeChat, DingTalk, ERP clients, Explorer, Qt/WPF/Electron desktop apps.

        `class_name` / `automation_id` / `container` / `size` are the anchors captured by the
        interactive list picker so runtime iteration matches exactly what the user confirmed.
        """
        import uiautomation as auto

        win = find_window(title_pattern=window_title, process_pattern=process_name) if (window_title or process_name) else None
        if (window_title or process_name) and not win:
            return []

        want_types = [t.strip().lower() for t in (control_type or "ListItemControl,DataItemControl,TreeItemControl").split(",") if t.strip()]
        bounds = region if (region and region.get("width", 0) > 0 and region.get("height", 0) > 0) else (win["rect"] if win else None)
        want_container = container if isinstance(container, dict) else None
        want_size = size if isinstance(size, dict) and size.get("width") and size.get("height") else None

        def _container_ok(parent_info: dict[str, str]) -> bool:
            if not want_container:
                return True
            cid = str(want_container.get("automation_id") or "").strip()
            ccls = str(want_container.get("class_name") or "").strip()
            ctype = str(want_container.get("control_type") or "").strip()
            cname = str(want_container.get("name") or "").strip()
            if cid and parent_info.get("automation_id", "") != cid:
                return False
            if ccls and parent_info.get("class_name", "") != ccls:
                return False
            if ctype and parent_info.get("control_type", "").lower() != ctype.lower():
                return False
            if cname and parent_info.get("name", "") != cname:
                return False
            return True

        def _size_ok(w: int, h: int) -> bool:
            if not want_size:
                return True
            ww, wh = int(want_size.get("width") or 0), int(want_size.get("height") or 0)
            if ww <= 0 or wh <= 0:
                return True
            tol = max(0.05, float(size_tolerance))
            return abs(w - ww) <= ww * tol and abs(h - wh) <= wh * tol

        def _extract_item_text(node: Any) -> str:
            parts: list[str] = []
            nm = (getattr(node, "Name", "") or "").strip()
            if nm:
                parts.append(nm)
            try:
                for ch in node.GetChildren()[:12]:
                    cn = (getattr(ch, "Name", "") or "").strip()
                    if cn and cn not in parts:
                        parts.append(cn)
                    if len(parts) >= 5:
                        break
            except Exception:
                pass
            return " · ".join(parts)[:180]

        def _parent_info(node: Any) -> dict[str, str]:
            info = {"name": "", "control_type": "", "automation_id": "", "class_name": ""}
            try:
                p = node.GetParentControl()
                if p:
                    info["name"] = p.Name or ""
                    info["control_type"] = p.ControlTypeName or ""
                    info["automation_id"] = p.AutomationId or ""
                    info["class_name"] = p.ClassName or ""
            except Exception:
                pass
            return info

        found: list[dict[str, Any]] = []
        with auto.UIAutomationInitializerInThread():
            root = auto.ControlFromHandle(win["hwnd"]) if win else auto.GetRootControl()
            if not root:
                return []
            queue = deque([(root, 0)])
            visited = 0
            while queue and visited < max_nodes:
                if self._stop_checker and visited % 32 == 0:
                    self._stop_checker()
                curr, depth = queue.popleft()
                visited += 1
                is_match = False
                if depth > 0:
                    ct = (curr.ControlTypeName or "").lower()
                    if any(wt in ct for wt in want_types):
                        nm = curr.Name or ""
                        if not control_name or _safe_pattern_match(control_name, nm):
                            try:
                                rect = curr.BoundingRectangle
                                if rect:
                                    l, t, r, b = int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
                                    w, h = r - l, b - t
                                    if w >= 24 and h >= 14 and _size_ok(w, h):
                                        cx, cy = l + w // 2, t + h // 2
                                        in_bounds = True
                                        if bounds:
                                            bl, bt = int(bounds["left"]), int(bounds["top"])
                                            br, bb = bl + int(bounds["width"]), bt + int(bounds["height"])
                                            in_bounds = (bl <= cx <= br) and (bt <= cy <= bb)
                                        if in_bounds and not curr.IsOffscreen and (not actionable or curr.IsEnabled):
                                            parent_info = _parent_info(curr)
                                            if _container_ok(parent_info):
                                                txt = _extract_item_text(curr)
                                                aid = curr.AutomationId or ""
                                                cls = curr.ClassName or ""
                                                fp = (
                                                    re.sub(r"\s+", " ", txt).strip().lower()[:90]
                                                    or f"uia_{aid}_{cls}_{w}x{h}_{cy // 12}"
                                                )
                                                found.append(
                                                    {
                                                        "cx": cx,
                                                        "cy": cy,
                                                        "rect": {"left": l, "top": t, "right": r, "bottom": b, "width": w, "height": h},
                                                        "text": txt,
                                                        "name": nm,
                                                        "control_type": curr.ControlTypeName or "",
                                                        "automation_id": aid,
                                                        "class_name": cls,
                                                        "container": parent_info,
                                                        "fingerprint": fp,
                                                    }
                                                )
                                                is_match = True
                            except Exception:
                                pass
                if not is_match and depth < 16:
                    try:
                        for ch in curr.GetChildren():
                            queue.append((ch, depth + 1))
                    except Exception:
                        pass

        # Sort naturally top-to-bottom, left-to-right
        found.sort(key=lambda it: (it["rect"]["top"] // 12, it["rect"]["left"]))
        for i, it in enumerate(found):
            it["index"] = i
        return found
