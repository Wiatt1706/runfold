from __future__ import annotations
import ctypes
from ctypes import wintypes
import math
import os
import random
import threading
import time
from typing import Callable, Optional


# ---- Enable Per-Monitor DPI Awareness V2 ----
def ensure_dpi_aware() -> None:
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass


ensure_dpi_aware()

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
user32.VkKeyScanW.argtypes = [wintypes.WCHAR]
user32.VkKeyScanW.restype = ctypes.c_short

# Win32 SendInput Structures
ULONG_PTR = ctypes.POINTER(ctypes.c_ulong)
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

CF_DIB = 8
CF_UNICODETEXT = 13
CF_HDROP = 15
GMEM_MOVEABLE = 0x0002
shell32 = ctypes.windll.shell32

# Remote desktop / VM viewers that ignore KEYEVENTF_UNICODE and require hardware VK+SCANCODE / clipboard sync!
REMOTE_DESKTOP_PROCESSES = {
    "awesun.exe",
    "sunloginclient.exe",
    "sunloginremote.exe",
    "oray.exe",
    "todesk.exe",
    "todeskd.exe",
    "mstsc.exe",
    "teamviewer.exe",
    "anydesk.exe",
    "rustdesk.exe",
    "vmware.exe",
    "vmware-vmx.exe",
    "virtualboxvm.exe",
    "parsec.exe",
    "parsecd.exe",
    "moonlight.exe",
    "vncviewer.exe",
}


def is_running_as_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def get_foreground_process_name() -> str:
    try:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return ""
        import psutil
        return (psutil.Process(pid.value).name() or "").lower()
    except Exception:
        return ""


def _flush_foreground_window_queue(hwnd: int, timeout_ms: int = 200) -> None:
    """Ping the foreground GUI thread with WM_NULL so buffered SendInput keystrokes drain in lockstep."""
    if not hwnd:
        return
    try:
        SMTO_ABORTIFHUNG = 0x0002
        result = ctypes.c_size_t(0)
        user32.SendMessageTimeoutW(
            wintypes.HWND(hwnd),
            0x0000,  # WM_NULL
            0,
            0,
            SMTO_ABORTIFHUNG,
            int(timeout_ms),
            ctypes.byref(result),
        )
    except Exception:
        pass


BROWSER_PROCESSES = {
    "chrome.exe",
    "msedge.exe",
    "firefox.exe",
    "brave.exe",
    "360chrome.exe",
    "360se.exe",
    "qqbrowser.exe",
    "opera.exe",
    "vivaldi.exe",
}
_EDITABLE_UIA_TYPES = {"EditControl", "ComboBoxControl", "DocumentControl"}
_STATE_SYSTEM_READONLY = 0x40


def _get_process_name_by_pid(pid: int) -> str:
    if not pid:
        return ""
    try:
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(512)
            size = ctypes.c_uint(512)
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                path = buf.value
                return path.rsplit("\\", 1)[-1].lower()
        finally:
            kernel32.CloseHandle(h)
    except Exception:
        pass
    return ""


def _build_uia_control_id(ctrl: object, ctype: str) -> str:
    try:
        rid = tuple(ctrl.GetRuntimeId() or ())  # type: ignore[attr-defined]
    except Exception:
        rid = ()
    try:
        hwnd = int(getattr(ctrl, "NativeWindowHandle", 0) or 0)
    except Exception:
        hwnd = 0
    try:
        aid = str(getattr(ctrl, "AutomationId", "") or "")
    except Exception:
        aid = ""
    return f"{ctype}:{hwnd}:{rid}:{aid}"


def _read_focused_editable_uia() -> Optional[tuple[str, str]]:
    """
    Strictly read text ONLY from a genuinely editable focused Windows text input control.
    Returns `(control_id, text)` or `None` if focus is on a non-editable control (e.g., ButtonControl,
    HyperlinkControl, browser webpage DocumentControl, read-only field, password box).
    Prevents ARIA button labels like 'AI 模式按钮，按 Enter ...' from EVER polluting recorded input!
    """
    try:
        import uiautomation as auto

        with auto.UIAutomationInitializerInThread():
            ctrl = auto.GetFocusedControl()
            if not ctrl:
                return None

            ctype = str(getattr(ctrl, "ControlTypeName", "") or "")
            if ctype not in _EDITABLE_UIA_TYPES:
                return None

            try:
                if getattr(ctrl, "IsPassword", False):
                    return None
                if hasattr(ctrl, "IsEnabled") and not ctrl.IsEnabled:
                    return None
            except Exception:
                pass

            proc_name = ""
            try:
                pid = int(getattr(ctrl, "ProcessId", 0) or 0)
                proc_name = _get_process_name_by_pid(pid)
            except Exception:
                proc_name = ""
            is_browser = proc_name in BROWSER_PROCESSES

            is_legacy_readonly = False
            legacy_val: Optional[str] = None
            try:
                lp = ctrl.GetLegacyIAccessiblePattern()
                if lp:
                    state = int(getattr(lp, "State", 0) or 0)
                    if state & _STATE_SYSTEM_READONLY:
                        is_legacy_readonly = True
                    if lp.Value is not None:
                        legacy_val = str(lp.Value)
            except Exception:
                pass

            cid = _build_uia_control_id(ctrl, ctype)

            try:
                vp = ctrl.GetValuePattern()
                if vp is not None:
                    if getattr(vp, "IsReadOnly", False):
                        return None
                    if vp.Value is not None:
                        val = str(vp.Value)
                        if len(val) <= 3000:
                            return cid, val
            except Exception:
                pass

            if is_legacy_readonly:
                return None

            if ctype in ("EditControl", "ComboBoxControl") and legacy_val is not None and len(legacy_val) <= 3000:
                return cid, legacy_val

            if ctype == "ComboBoxControl":
                return None
            if ctype == "DocumentControl" and is_browser:
                return None

            try:
                tp = ctrl.GetTextPattern()
                if tp:
                    val = str(tp.DocumentRange.GetText(3000))
                    if val is not None:
                        return cid, val.rstrip("\r\n")
            except Exception:
                pass
    except Exception:
        pass
    return None


def _read_focused_editable_uia_fast() -> Optional[tuple[str, str]]:
    """Strict editable-only UIA probe (never reads buttons or read-only pages)."""
    return _read_focused_editable_uia()


def _expected_tail_probe(text: str) -> tuple[str, str]:
    """Return `(clean_full, tail_probe)` used to confirm the target input box finished receiving `text`."""
    clean = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not clean:
        return "", ""
    lines = [ln.strip() for ln in clean.split("\n") if ln.strip()]
    last_ln = lines[-1] if lines else clean
    tail = last_ln[-8:] if len(last_ln) > 8 else last_ln
    return clean, tail


def is_remote_desktop_foreground() -> bool:
    proc = get_foreground_process_name()
    return proc in REMOTE_DESKTOP_PROCESSES


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _INPUT_UNION)]


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class DROPFILES(ctypes.Structure):
    _fields_ = [
        ("pFiles", wintypes.DWORD),
        ("pt", POINT),
        ("fNC", wintypes.BOOL),
        ("fWide", wintypes.BOOL),
    ]


user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.SendInput.restype = wintypes.UINT
kernel32.GlobalAlloc.argtypes = (wintypes.UINT, ctypes.c_size_t)
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = (wintypes.HGLOBAL,)
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = (wintypes.HGLOBAL,)
kernel32.GlobalUnlock.restype = wintypes.BOOL
kernel32.GlobalSize.argtypes = (wintypes.HGLOBAL,)
kernel32.GlobalSize.restype = ctypes.c_size_t
user32.SetClipboardData.argtypes = (wintypes.UINT, wintypes.HANDLE)
user32.SetClipboardData.restype = wintypes.HANDLE
user32.GetClipboardData.argtypes = (wintypes.UINT,)
user32.GetClipboardData.restype = wintypes.HANDLE
user32.IsClipboardFormatAvailable.argtypes = (wintypes.UINT,)
user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
user32.RegisterClipboardFormatW.argtypes = (wintypes.LPCWSTR,)
user32.RegisterClipboardFormatW.restype = wintypes.UINT
shell32.DragQueryFileW.argtypes = (wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT)
shell32.DragQueryFileW.restype = wintypes.UINT
_CF_PNG = int(user32.RegisterClipboardFormatW("PNG") or 0)


VK_MAP: dict[str, int] = {
    "backspace": 0x08, "bs": 0x08, "back": 0x08,
    "tab": 0x09,
    "enter": 0x0D, "return": 0x0D,
    "shift": 0xA0, "lshift": 0xA0, "rshift": 0xA1,
    "ctrl": 0xA2, "control": 0xA2, "lctrl": 0xA2, "rctrl": 0xA3,
    "alt": 0xA4, "menu": 0xA4, "lalt": 0xA4, "ralt": 0xA5,
    "pause": 0x13, "capslock": 0x14, "caps": 0x14,
    "esc": 0x1B, "escape": 0x1B,
    "space": 0x20, " ": 0x20,
    "pageup": 0x21, "pgup": 0x21,
    "pagedown": 0x22, "pgdn": 0x22,
    "end": 0x23, "home": 0x24,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "printscreen": 0x2C, "prtsc": 0x2C,
    "insert": 0x2D, "ins": 0x2D,
    "delete": 0x2E, "del": 0x2E,
    "win": 0x5B, "lwin": 0x5B, "meta": 0x5B, "cmd": 0x5B, "rwin": 0x5C,
    "apps": 0x5D,
    "num0": 0x60, "num1": 0x61, "num2": 0x62, "num3": 0x63, "num4": 0x64,
    "num5": 0x65, "num6": 0x66, "num7": 0x67, "num8": 0x68, "num9": 0x69,
    "multiply": 0x6A, "add": 0x6B, "subtract": 0x6D, "decimal": 0x6E, "divide": 0x6F,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74, "f6": 0x75,
    "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
    "numlock": 0x90, "scrolllock": 0x91,
    ";": 0xBA, "semicolon": 0xBA,
    "=": 0xBB, "equal": 0xBB, "plus": 0xBB,
    ",": 0xBC, "comma": 0xBC,
    "-": 0xBD, "minus": 0xBD,
    ".": 0xBE, "period": 0xBE,
    "/": 0xBF, "slash": 0xBF,
    "`": 0xC0, "grave": 0xC0,
    "[": 0xDB, "lbracket": 0xDB,
    "\\": 0xDC, "backslash": 0xDC,
    "]": 0xDD, "rbracket": 0xDD,
    "'": 0xDE, "quote": 0xDE,
}
for _c in "abcdefghijklmnopqrstuvwxyz":
    VK_MAP[_c] = ord(_c.upper())
for _d in "0123456789":
    VK_MAP[_d] = ord(_d)

EXTENDED_VKS = {
    0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28,
    0x2C, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D, 0xA3, 0xA5, 0x6F,
}


def get_cursor_pos() -> tuple[int, int]:
    pt = POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def get_virtual_screen_bounds() -> tuple[int, int, int, int]:
    vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    vw = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
    vh = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
    return int(vx), int(vy), int(vw), int(vh)


AUTOFORGE_SYNTHETIC_TAG = 0xAF0F6E01
_last_synthetic_ts: float = 0.0


def _send_inputs(*inputs: INPUT) -> bool:
    global _last_synthetic_ts
    for inp in inputs:
        if inp.type == INPUT_MOUSE:
            inp.union.mi.dwExtraInfo = AUTOFORGE_SYNTHETIC_TAG
        elif inp.type == INPUT_KEYBOARD:
            inp.union.ki.dwExtraInfo = AUTOFORGE_SYNTHETIC_TAG
    _last_synthetic_ts = time.monotonic()
    arr = (INPUT * len(inputs))(*inputs)
    return user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT)) == len(inputs)


def _move_raw(x: int, y: int) -> None:
    vx, vy, vw, vh = get_virtual_screen_bounds()
    dx = int(round((x - vx) * 65535.0 / max(1, vw - 1)))
    dy = int(round((y - vy) * 65535.0 / max(1, vh - 1)))
    inp = INPUT(
        type=INPUT_MOUSE,
        union=_INPUT_UNION(
            mi=MOUSEINPUT(
                dx=dx,
                dy=dy,
                mouseData=0,
                dwFlags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                time=0,
                dwExtraInfo=0,
            )
        ),
    )
    _send_inputs(inp)


def _ease_in_out_cubic(t: float) -> float:
    if t < 0.5:
        return 4 * t * t * t
    return 1 - pow(-2 * t + 2, 3) / 2


def get_clipboard_text(*, max_bytes: int | None = None) -> str:
    for _ in range(10):
        if user32.OpenClipboard(0):
            try:
                handle = user32.GetClipboardData(CF_UNICODETEXT)
                if not handle:
                    return ""
                if max_bytes is not None and kernel32.GlobalSize(handle) > max_bytes:
                    raise OverflowError("剪贴板文本过长")
                ptr = kernel32.GlobalLock(handle)
                if not ptr:
                    return ""
                try:
                    return ctypes.wstring_at(ptr)
                finally:
                    kernel32.GlobalUnlock(handle)
            finally:
                user32.CloseClipboard()
        time.sleep(0.02)
    return ""


def set_clipboard_text(text: str) -> bool:
    # EmptyClipboard needs a real owner. A message-only window on this
    # thread also works for the packaged app, which has no console window.
    user32.CreateWindowExW.restype = wintypes.HWND
    owner = user32.CreateWindowExW(0, "STATIC", "", 0, 0, 0, 0, 0, wintypes.HWND(-3), None, None, None)
    if not owner:
        return False
    try:
        return _copy_text(wintypes.HWND(owner), text)
    finally:
        user32.DestroyWindow(wintypes.HWND(owner))


def _copy_text(owner, text: str) -> bool:
    encoded = (text + "\0").encode("utf-16-le")
    for _ in range(10):
        if user32.OpenClipboard(owner):
            hmem = None
            try:
                hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
                if not hmem:
                    return False
                ptr = kernel32.GlobalLock(hmem)
                if not ptr:
                    return False
                try:
                    ctypes.memmove(ptr, encoded, len(encoded))
                finally:
                    kernel32.GlobalUnlock(hmem)
                if not user32.EmptyClipboard() or not user32.SetClipboardData(CF_UNICODETEXT, hmem):
                    return False
                hmem = None  # ownership transferred to Windows
                return True
            finally:
                user32.CloseClipboard()
                if hmem:
                    kernel32.GlobalFree(wintypes.HGLOBAL(hmem))
        time.sleep(0.02)
    return False


def inspect_clipboard(max_files: int = 20) -> dict:
    """Inspect Windows clipboard kind & lightweight metadata (files/text/image)."""
    import os
    import struct

    has_files = bool(user32.IsClipboardFormatAvailable(CF_HDROP))
    has_text = bool(user32.IsClipboardFormatAvailable(CF_UNICODETEXT))
    has_png = bool(_CF_PNG and user32.IsClipboardFormatAvailable(_CF_PNG))
    has_dib = bool(user32.IsClipboardFormatAvailable(CF_DIB))
    if not (has_files or has_text or has_png or has_dib):
        return {"kind": "empty"}

    if has_files:
        for _ in range(6):
            if user32.OpenClipboard(0):
                try:
                    handle = user32.GetClipboardData(CF_HDROP)
                    if handle:
                        total = int(shell32.DragQueryFileW(handle, 0xFFFFFFFF, None, 0))
                        files = []
                        for idx in range(min(total, max_files)):
                            length = int(shell32.DragQueryFileW(handle, idx, None, 0))
                            if length <= 0 or length > 4096:
                                continue
                            buf = ctypes.create_unicode_buffer(length + 1)
                            if shell32.DragQueryFileW(handle, idx, buf, length + 1):
                                path = buf.value
                                try:
                                    if os.path.isfile(path):
                                        files.append({
                                            "path": path,
                                            "name": os.path.basename(path),
                                            "size": int(os.path.getsize(path)),
                                        })
                                except OSError:
                                    continue
                        if files:
                            return {"kind": "files", "files": files}
                finally:
                    user32.CloseClipboard()
                break
            time.sleep(0.015)

    if has_text:
        return {"kind": "text"}

    if has_png or has_dib:
        for _ in range(6):
            if user32.OpenClipboard(0):
                try:
                    w = h = 0
                    if has_png:
                        handle = user32.GetClipboardData(_CF_PNG)
                        if handle:
                            size = int(kernel32.GlobalSize(handle))
                            if size >= 24:
                                ptr = kernel32.GlobalLock(handle)
                                if ptr:
                                    try:
                                        head = ctypes.string_at(ptr, 24)
                                        if head[:8] == b"\x89PNG\r\n\x1a\n":
                                            w, h = struct.unpack(">II", head[16:24])
                                    finally:
                                        kernel32.GlobalUnlock(handle)
                    if not (w and h) and has_dib:
                        handle = user32.GetClipboardData(CF_DIB)
                        if handle and int(kernel32.GlobalSize(handle)) >= 40:
                            ptr = kernel32.GlobalLock(handle)
                            if ptr:
                                try:
                                    head = ctypes.string_at(ptr, 16)
                                    _, bw, bh = struct.unpack("<Iii", head[:12])
                                    w, h = abs(bw), abs(bh)
                                finally:
                                    kernel32.GlobalUnlock(handle)
                    if w > 0 and h > 0:
                        return {"kind": "image", "width": w, "height": h}
                finally:
                    user32.CloseClipboard()
                break
            time.sleep(0.015)

    return {"kind": "empty"}


def get_clipboard_image_png(*, max_bytes: int = 16 * 1024 * 1024) -> bytes:
    """Read an image from Windows clipboard and return encoded PNG bytes."""
    import struct
    import cv2
    import numpy as np

    for _ in range(10):
        if user32.OpenClipboard(0):
            try:
                if _CF_PNG and user32.IsClipboardFormatAvailable(_CF_PNG):
                    handle = user32.GetClipboardData(_CF_PNG)
                    if handle:
                        size = int(kernel32.GlobalSize(handle))
                        if size > max_bytes:
                            raise OverflowError("剪贴板图片过大")
                        ptr = kernel32.GlobalLock(handle)
                        if ptr:
                            try:
                                raw = ctypes.string_at(ptr, size)
                                if raw.startswith(b"\x89PNG\r\n\x1a\n"):
                                    return raw
                            finally:
                                kernel32.GlobalUnlock(handle)
                handle = user32.GetClipboardData(CF_DIB)
                if not handle:
                    return b""
                size = int(kernel32.GlobalSize(handle))
                if size < 40:
                    return b""
                if size > max_bytes * 4:
                    raise OverflowError("剪贴板图片过大")
                ptr = kernel32.GlobalLock(handle)
                if not ptr:
                    return b""
                try:
                    dib = ctypes.string_at(ptr, size)
                finally:
                    kernel32.GlobalUnlock(handle)
                bi_size, _, _, _, bi_bit_count, bi_comp, _, _, _, bi_clr_used = struct.unpack("<IiiHHIIiiI", dib[:36])
                palette = 0
                if bi_bit_count <= 8:
                    palette = (bi_clr_used or (1 << bi_bit_count)) * 4
                elif bi_size == 40 and bi_comp == 3:
                    palette = 12
                off_bits = 14 + bi_size + palette
                bmp_header = struct.pack("<2sIHHI", b"BM", 14 + len(dib), 0, 0, off_bits)
                img = cv2.imdecode(np.frombuffer(bmp_header + dib, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
                if img is None:
                    return b""
                ok, encoded = cv2.imencode(".png", img)
                if not ok:
                    return b""
                out = encoded.tobytes()
                if len(out) > max_bytes:
                    raise OverflowError("剪贴板图片过大")
                return out
            finally:
                user32.CloseClipboard()
        time.sleep(0.02)
    return b""


def set_clipboard_files(paths: list[str]) -> bool:
    """Load local file paths onto the Windows clipboard as CF_HDROP for instant Ctrl+V."""
    import os

    clean = [os.path.abspath(p) for p in paths if p and os.path.exists(p)]
    if not clean:
        return False
    user32.CreateWindowExW.restype = wintypes.HWND
    owner = user32.CreateWindowExW(0, "STATIC", "", 0, 0, 0, 0, 0, wintypes.HWND(-3), None, None, None)
    if not owner:
        return False
    try:
        payload = ("\0".join(clean) + "\0\0").encode("utf-16-le")
        drop = DROPFILES(pFiles=ctypes.sizeof(DROPFILES), pt=POINT(0, 0), fNC=0, fWide=1)
        raw = bytes(drop) + payload
        for _ in range(10):
            if user32.OpenClipboard(wintypes.HWND(owner)):
                hmem = None
                try:
                    hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(raw))
                    if not hmem:
                        return False
                    ptr = kernel32.GlobalLock(hmem)
                    if not ptr:
                        return False
                    try:
                        ctypes.memmove(ptr, raw, len(raw))
                    finally:
                        kernel32.GlobalUnlock(hmem)
                    if not user32.EmptyClipboard() or not user32.SetClipboardData(CF_HDROP, hmem):
                        return False
                    hmem = None
                    return True
                finally:
                    user32.CloseClipboard()
                    if hmem:
                        kernel32.GlobalFree(wintypes.HGLOBAL(hmem))
            time.sleep(0.02)
        return False
    finally:
        user32.DestroyWindow(wintypes.HWND(owner))


def set_clipboard_image(image_path: str) -> bool:
    """Load a local image file onto the Windows clipboard as CF_DIB (+ PNG) for instant Ctrl+V."""
    import struct
    import cv2
    import numpy as np

    clean = os.path.abspath(os.path.expanduser(os.path.expandvars((image_path or "").strip())))
    if not clean or not os.path.isfile(clean):
        raise FileNotFoundError(f"剪贴板图片文件不存在: {image_path}")
    data = np.fromfile(clean, dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_UNCHANGED)
    if img is None:
        raise ValueError(f"无法解码图片文件: {image_path}")

    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        img_dib = img
    elif img.ndim == 3 and img.shape[2] == 4:
        # Convert BGRA to 24-bit BGR composited on white for widest IM compatibility in CF_DIB
        bgr_src = img[:, :, :3].astype(np.float32)
        alpha = img[:, :, 3:4].astype(np.float32) / 255.0
        img_dib = np.clip(bgr_src * alpha + 255.0 * (1.0 - alpha), 0, 255).astype(np.uint8)
    else:
        img_dib = img[:, :, :3]

    h, w = img_dib.shape[:2]
    # Standard bottom-up 24-bit BGR DIB with 4-byte row alignment
    flipped = np.ascontiguousarray(img_dib[::-1, :, :])
    row_bytes = w * 3
    stride = (row_bytes + 3) & ~3
    if stride != row_bytes:
        padded = np.zeros((h, stride), dtype=np.uint8)
        padded[:, :row_bytes] = flipped.reshape(h, row_bytes)
        pixel_bytes = padded.tobytes()
    else:
        pixel_bytes = flipped.tobytes()

    dib_header = struct.pack("<IiiHHIIiiII", 40, w, h, 1, 24, 0, len(pixel_bytes), 0, 0, 0, 0)
    dib_bytes = dib_header + pixel_bytes

    ok_png, png_buf = cv2.imencode(".png", img)
    png_bytes = png_buf.tobytes() if ok_png else b""

    user32.CreateWindowExW.restype = wintypes.HWND
    owner = user32.CreateWindowExW(0, "STATIC", "", 0, 0, 0, 0, 0, wintypes.HWND(-3), None, None, None)
    if not owner:
        return False
    try:
        for _ in range(10):
            if user32.OpenClipboard(wintypes.HWND(owner)):
                h_dib = None
                h_png = None
                try:
                    if not user32.EmptyClipboard():
                        return False
                    h_dib = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(dib_bytes))
                    if not h_dib:
                        return False
                    ptr = kernel32.GlobalLock(h_dib)
                    if not ptr:
                        return False
                    try:
                        ctypes.memmove(ptr, dib_bytes, len(dib_bytes))
                    finally:
                        kernel32.GlobalUnlock(h_dib)
                    if not user32.SetClipboardData(CF_DIB, h_dib):
                        return False
                    h_dib = None
                    if _CF_PNG and png_bytes:
                        h_png = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(png_bytes))
                        if h_png:
                            ptr_p = kernel32.GlobalLock(h_png)
                            if ptr_p:
                                try:
                                    ctypes.memmove(ptr_p, png_bytes, len(png_bytes))
                                finally:
                                    kernel32.GlobalUnlock(h_png)
                                if user32.SetClipboardData(_CF_PNG, h_png):
                                    h_png = None
                    return True
                finally:
                    user32.CloseClipboard()
                    if h_dib:
                        kernel32.GlobalFree(wintypes.HGLOBAL(h_dib))
                    if h_png:
                        kernel32.GlobalFree(wintypes.HGLOBAL(h_png))
            time.sleep(0.02)
        return False
    finally:
        user32.DestroyWindow(wintypes.HWND(owner))


class InputEngine:
    """High-precision Win32 SendInput mouse, keyboard & IME-proof text engine."""

    def __init__(
        self,
        human_like: bool = True,
        mouse_speed: float = 1.0,
        stop_checker: Optional[Callable[[], None]] = None,
    ) -> None:
        self.human_like = human_like
        self.mouse_speed = mouse_speed
        self.stop_checker = stop_checker

    def _check_stop(self) -> None:
        if self.stop_checker:
            self.stop_checker()

    def _sleep(self, seconds: float) -> None:
        if seconds <= 0:
            return
        end = time.perf_counter() + seconds
        while True:
            self._check_stop()
            rem = end - time.perf_counter()
            if rem <= 0:
                break
            time.sleep(min(0.02, rem))

    # ---- Mouse ----
    def move_to(
        self,
        x: int,
        y: int,
        human_like: Optional[bool] = None,
        speed: Optional[float] = None,
        jitter_px: int = 0,
    ) -> tuple[int, int]:
        self._check_stop()
        use_human = self.human_like if human_like is None else human_like
        spd = self.mouse_speed if speed is None else speed

        tx = int(round(x)) + (random.randint(-jitter_px, jitter_px) if jitter_px > 0 else 0)
        ty = int(round(y)) + (random.randint(-jitter_px, jitter_px) if jitter_px > 0 else 0)

        if not use_human or spd <= 0:
            _move_raw(tx, ty)
            return tx, ty

        sx, sy = get_cursor_pos()
        dist = math.hypot(tx - sx, ty - sy)
        if dist < 3:
            _move_raw(tx, ty)
            return tx, ty

        # Duration scales smoothly with distance (approx 0.14s ~ 0.65s at speed=1.0)
        duration = max(0.08, min(0.75, (0.12 + dist / 2600.0) / max(0.2, spd)))
        steps = max(12, min(90, int(duration * 110)))

        # Generate organic cubic Bezier control points
        dx, dy = tx - sx, ty - sy
        perp_x, perp_y = -dy, dx
        norm = max(1.0, math.hypot(perp_x, perp_y))
        perp_x /= norm
        perp_y /= norm

        arc = min(90.0, dist * random.uniform(0.04, 0.16)) * random.choice([-1, 1])
        c1x = sx + dx * random.uniform(0.22, 0.38) + perp_x * arc * random.uniform(0.5, 1.1)
        c1y = sy + dy * random.uniform(0.22, 0.38) + perp_y * arc * random.uniform(0.5, 1.1)
        c2x = sx + dx * random.uniform(0.62, 0.80) + perp_x * arc * random.uniform(0.2, 0.7)
        c2y = sy + dy * random.uniform(0.62, 0.80) + perp_y * arc * random.uniform(0.2, 0.7)

        step_dt = duration / steps
        for i in range(1, steps + 1):
            self._check_stop()
            u = _ease_in_out_cubic(i / steps)
            inv = 1.0 - u
            px = (inv ** 3) * sx + 3 * (inv ** 2) * u * c1x + 3 * inv * (u ** 2) * c2x + (u ** 3) * tx
            py = (inv ** 3) * sy + 3 * (inv ** 2) * u * c1y + 3 * inv * (u ** 2) * c2y + (u ** 3) * ty
            _move_raw(int(round(px)), int(round(py)))
            time.sleep(step_dt * random.uniform(0.8, 1.2))

        _move_raw(tx, ty)
        return tx, ty

    def mouse_down(self, button: str = "left") -> None:
        flag = {
            "left": MOUSEEVENTF_LEFTDOWN,
            "right": MOUSEEVENTF_RIGHTDOWN,
            "middle": MOUSEEVENTF_MIDDLEDOWN,
        }.get(button.lower(), MOUSEEVENTF_LEFTDOWN)
        _send_inputs(INPUT(type=INPUT_MOUSE, union=_INPUT_UNION(mi=MOUSEINPUT(0, 0, 0, flag, 0, 0))))

    def mouse_up(self, button: str = "left") -> None:
        flag = {
            "left": MOUSEEVENTF_LEFTUP,
            "right": MOUSEEVENTF_RIGHTUP,
            "middle": MOUSEEVENTF_MIDDLEUP,
        }.get(button.lower(), MOUSEEVENTF_LEFTUP)
        _send_inputs(INPUT(type=INPUT_MOUSE, union=_INPUT_UNION(mi=MOUSEINPUT(0, 0, 0, flag, 0, 0))))

    def click(
        self,
        x: Optional[int] = None,
        y: Optional[int] = None,
        button: str = "left",
        clicks: int = 1,
        human_like: Optional[bool] = None,
        speed: Optional[float] = None,
        jitter_px: int = 0,
        hold_ms: int = 0,
    ) -> tuple[int, int]:
        self._check_stop()
        use_human = self.human_like if human_like is None else human_like
        if x is not None and y is not None:
            pos = self.move_to(x, y, human_like=use_human, speed=speed, jitter_px=jitter_px)
        else:
            pos = get_cursor_pos()

        remote_fg = is_remote_desktop_foreground()
        if remote_fg:
            # Give remote desktop viewer (Sunlogin/ToDesk/RDP) time to sync cursor hover position before clicking!
            self._sleep(0.055)

        for i in range(max(1, clicks)):
            self._check_stop()
            self.mouse_down(button)
            if hold_ms > 0:
                self._sleep(hold_ms / 1000.0)
            elif remote_fg:
                self._sleep(0.048)
            elif use_human:
                self._sleep(random.uniform(0.025, 0.065))
            else:
                time.sleep(0.015)
            self.mouse_up(button)
            if i < clicks - 1:
                self._sleep(0.08 if remote_fg else (random.uniform(0.055, 0.095) if use_human else 0.04))
        if remote_fg:
            self._sleep(0.05)
        return pos

    def drag(
        self,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        button: str = "left",
        duration_sec: float = 0.45,
        human_like: Optional[bool] = None,
    ) -> None:
        self._check_stop()
        use_human = self.human_like if human_like is None else human_like
        self.move_to(x1, y1, human_like=use_human)
        self._sleep(0.05)
        self.mouse_down(button)
        self._sleep(0.06)
        speed = max(0.25, 0.4 / max(0.1, duration_sec))
        self.move_to(x2, y2, human_like=True, speed=speed)
        self._sleep(0.05)
        self.mouse_up(button)

    def scroll(
        self,
        clicks: int = -3,
        x: Optional[int] = None,
        y: Optional[int] = None,
        horizontal: bool = False,
        smooth: bool = True,
        delta: Optional[int] = None,
    ) -> None:
        self._check_stop()
        if x is not None and y is not None:
            self.move_to(x, y)
        flag = MOUSEEVENTF_HWHEEL if horizontal else MOUSEEVENTF_WHEEL
        if delta is not None:
            data = ctypes.c_uint32(int(delta)).value
            _send_inputs(INPUT(type=INPUT_MOUSE, union=_INPUT_UNION(mi=MOUSEINPUT(0, 0, data, flag, 0, 0))))
            return
        if not smooth or abs(clicks) <= 1:
            data = ctypes.c_uint32(clicks * 120).value
            _send_inputs(INPUT(type=INPUT_MOUSE, union=_INPUT_UNION(mi=MOUSEINPUT(0, 0, data, flag, 0, 0))))
            return
        step_dir = 1 if clicks > 0 else -1
        for _ in range(abs(clicks)):
            self._check_stop()
            data = ctypes.c_uint32(step_dir * 120).value
            _send_inputs(INPUT(type=INPUT_MOUSE, union=_INPUT_UNION(mi=MOUSEINPUT(0, 0, data, flag, 0, 0))))
            self._sleep(random.uniform(0.025, 0.055))

    # ---- Keyboard ----
    def _resolve_vk(self, key: str) -> int:
        k = key.strip().lower()
        if k in VK_MAP:
            return VK_MAP[k]
        if len(k) == 1:
            res = user32.VkKeyScanW(k)
            if res != -1:
                return res & 0xFF
        raise ValueError(f"无法识别的按键名称: {key}")

    def key_down(self, key: str) -> None:
        vk = self._resolve_vk(key)
        scan = user32.MapVirtualKeyW(vk, 0)
        flags = KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0
        _send_inputs(INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=KEYBDINPUT(vk, scan, flags, 0, 0))))

    def key_up(self, key: str) -> None:
        vk = self._resolve_vk(key)
        scan = user32.MapVirtualKeyW(vk, 0)
        flags = KEYEVENTF_KEYUP | (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0)
        _send_inputs(INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=KEYBDINPUT(vk, scan, flags, 0, 0))))

    def key_press(self, key: str, count: int = 1, hold_ms: int = 0) -> None:
        for i in range(max(1, count)):
            self._check_stop()
            self.key_down(key)
            if hold_ms > 0:
                self._sleep(hold_ms / 1000.0)
            else:
                self._sleep(random.uniform(0.02, 0.045) if self.human_like else 0.01)
            self.key_up(key)
            if i < count - 1:
                self._sleep(0.04)

    def hotkey(self, keys: str | list[str]) -> None:
        self._check_stop()
        if isinstance(keys, str):
            parts = [p.strip() for p in keys.replace(" ", "").split("+") if p.strip()]
        else:
            parts = [p.strip() for p in keys if p.strip()]
        if not parts:
            return
        pressed: list[str] = []
        try:
            for k in parts:
                self.key_down(k)
                pressed.append(k)
                time.sleep(0.018)
            time.sleep(0.03)
        finally:
            for k in reversed(pressed):
                try:
                    self.key_up(k)
                    time.sleep(0.012)
                except Exception:
                    pass

    # ---- Bulletproof IME-Proof Input Control ----
    def _send_unicode_char(self, ch: str) -> bool:
        if ch == "\n":
            self.key_press("enter")
            return True
        if ch == "\r":
            return True
        if ch == "\t":
            self.key_press("tab")
            return True
        # Handle BMP and surrogate pairs (emojis etc.) via UTF-16LE code units
        utf16 = ch.encode("utf-16-le")
        inputs = []
        for i in range(0, len(utf16), 2):
            code_unit = int.from_bytes(utf16[i : i + 2], "little")
            inputs.append(
                INPUT(
                    type=INPUT_KEYBOARD,
                    union=_INPUT_UNION(ki=KEYBDINPUT(0, code_unit, KEYEVENTF_UNICODE, 0, 0)),
                )
            )
            inputs.append(
                INPUT(
                    type=INPUT_KEYBOARD,
                    union=_INPUT_UNION(ki=KEYBDINPUT(0, code_unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0)),
                )
            )
        return bool(inputs) and _send_inputs(*inputs)

    def type_unicode(self, text: str, char_delay_ms: int = 0, human_like: bool = False) -> None:
        fg_hwnd = int(user32.GetForegroundWindow() or 0)
        for idx, ch in enumerate(text, 1):
            self._check_stop()
            self._send_unicode_char(ch)
            if human_like:
                base = max(8, char_delay_ms) if char_delay_ms > 0 else 24
                dt = random.uniform(base * 0.55, base * 1.35) / 1000.0
                if ch in "，。！？,.!?\n":
                    dt *= 1.6
                self._sleep(dt)
            elif char_delay_ms > 0:
                self._sleep(char_delay_ms / 1000.0)
            else:
                # Never flood the OS input queue at 0ms — yield 4ms so target app drains smoothly!
                self._sleep(0.004)
            # Keep Python in lockstep with the target app's UI thread every 8 chars
            if fg_hwnd and (idx % 8 == 0):
                _flush_foreground_window_queue(fg_hwnd, timeout_ms=140)
        if fg_hwnd and text:
            _flush_foreground_window_queue(fg_hwnd, timeout_ms=200)

    def paste_text(
        self,
        text: str,
        restore_clipboard: bool = True,
        remote_sync: bool = False,
        pre_uia: Optional[tuple[str, str]] = None,
    ) -> None:
        self._check_stop()
        previous = get_clipboard_text() if restore_clipboard else ""
        if not set_clipboard_text(text):
            # Clipboard locked by another session/elevated app: seamlessly fall back
            if remote_sync and text.isascii():
                self.type_hardware_scancode(text, char_delay_ms=35)
            else:
                self.type_unicode(text, char_delay_ms=6, human_like=False)
            return
        # Remote desktop tools (Sunlogin/ToDesk/RDP) need ~240ms to sync local clipboard over network before Ctrl+V!
        self._sleep(0.24 if remote_sync else 0.055)
        self.hotkey("ctrl+v")

        # Wait until target app has actually consumed Ctrl+V BEFORE restoring the previous clipboard!
        _, tail = _expected_tail_probe(text)
        if not remote_sync and pre_uia is not None and tail:
            deadline = time.perf_counter() + 0.85
            landed = False
            while time.perf_counter() < deadline:
                self._check_stop()
                self._sleep(0.035)
                cur = _read_focused_editable_uia_fast()
                if cur is None or cur[0] != pre_uia[0]:
                    landed = True
                    break
                if tail.lower() in cur[1].lower() or cur[1] != pre_uia[1]:
                    landed = True
                    break
            if not landed:
                self._sleep(0.08)
            else:
                self._sleep(0.04)
        else:
            self._sleep(0.42 if remote_sync else 0.16)

        if restore_clipboard:
            set_clipboard_text(previous)

    def _send_vk_scancode(self, vk: int, key_up: bool = False) -> bool:
        scan = user32.MapVirtualKeyW(vk, 0)
        flags = (KEYEVENTF_KEYUP if key_up else 0) | (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0)
        return _send_inputs(INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=KEYBDINPUT(vk, scan, flags, 0, 0))))

    def type_hardware_scancode(self, text: str, char_delay_ms: int = 38) -> None:
        """
        True hardware VK + Scancode typing engine built specifically for Remote Desktop & VM viewers
        (Sunlogin/AweSun, ToDesk, RDP, TeamViewer, VMware, Remote Lock Screens) where KEYEVENTF_UNICODE is ignored!
        Automatically groups non-ASCII (Chinese) segments and delivers them via remote clipboard sync paste.
        """
        delay_sec = max(0.028, char_delay_ms / 1000.0)
        cjk_buf: list[str] = []

        def _flush_cjk():
            if not cjk_buf:
                return
            chunk = "".join(cjk_buf)
            cjk_buf.clear()
            self.paste_text(chunk, restore_clipboard=True, remote_sync=True)

        for ch in text:
            self._check_stop()
            if ch == "\r":
                continue
            if ch == "\n":
                _flush_cjk()
                self.key_press("enter")
                self._sleep(delay_sec)
                continue
            if ch == "\t":
                _flush_cjk()
                self.key_press("tab")
                self._sleep(delay_sec)
                continue

            if ord(ch) < 128:
                _flush_cjk()
                vk_scan = user32.VkKeyScanW(ch)
                if vk_scan == -1:
                    self._send_unicode_char(ch)
                    self._sleep(delay_sec)
                    continue
                vk = vk_scan & 0xFF
                shift_state = (vk_scan >> 8) & 0xFF
                mods: list[int] = []
                if shift_state & 1:
                    mods.append(0xA0)  # VK_LSHIFT
                if shift_state & 2:
                    mods.append(0xA2)  # VK_LCONTROL
                if shift_state & 4:
                    mods.append(0xA4)  # VK_LMENU
                try:
                    for m in mods:
                        self._send_vk_scancode(m, key_up=False)
                        self._sleep(0.015)
                    self._send_vk_scancode(vk, key_up=False)
                    self._sleep(random.uniform(0.02, 0.032))
                    self._send_vk_scancode(vk, key_up=True)
                finally:
                    for m in reversed(mods):
                        self._sleep(0.012)
                        self._send_vk_scancode(m, key_up=True)
                self._sleep(delay_sec * random.uniform(0.85, 1.25))
            else:
                cjk_buf.append(ch)
        _flush_cjk()

    def _wait_roi_visual_settle(
        self,
        anchor_xy: tuple[int, int],
        min_settle_s: float,
        max_wait_s: float,
        poll_s: float = 0.085,
        needed_calm: int = 3,
    ) -> None:
        """
        Watch a compact grayscale strip around the target input box until characters stop appearing.
        Ignores 1-2px blinking text carets (requires >= 4 changed x-columns or >= 45 changed pixels to
        count as active typing!), so it never stalls on carets while faithfully waiting for Remote Desktop
        (Sunlogin/ToDesk/RDP) or Canvas inputs to finish rendering every character!
        """
        t0 = time.perf_counter()
        deadline = t0 + max(min_settle_s, max_wait_s)
        try:
            import mss
            import numpy as np_arr

            vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
            vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
            vw = max(320, user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
            vh = max(240, user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))

            ax, ay = int(anchor_xy[0]), int(anchor_xy[1])
            w, h = 440, 110
            left = max(vx, min(vx + vw - w, ax - 80))
            top = max(vy, min(vy + vh - h, ay - 45))
            roi = {"left": left, "top": top, "width": w, "height": h}

            prev_gray = None
            calm_hits = 0
            with mss.mss() as sct:
                while time.perf_counter() < deadline:
                    self._check_stop()
                    shot = sct.grab(roi)
                    arr = np_arr.frombuffer(shot.bgra, dtype=np_arr.uint8).reshape(shot.height, shot.width, 4)
                    # Fast luminance approximation (no OpenCV overhead needed)
                    gray = (arr[:, :, 0].astype(np_arr.uint16) + arr[:, :, 1].astype(np_arr.uint16) * 2 + arr[:, :, 2].astype(np_arr.uint16)) >> 2
                    if prev_gray is not None:
                        diff = np_arr.abs(gray.astype(np_arr.int16) - prev_gray.astype(np_arr.int16))
                        mask = diff > 22
                        changed_px = int(mask.sum())
                        # Blinking 1-2px caret touches <= 2 x-columns; new glyph typing touches >= 4 columns
                        changed_cols = int(mask.any(axis=0).sum()) if changed_px > 0 else 0
                        is_actively_typing = (changed_cols >= 4 and changed_px >= 16) or (changed_px >= 45)
                        if is_actively_typing:
                            calm_hits = 0
                        else:
                            calm_hits += 1
                    prev_gray = gray
                    elapsed = time.perf_counter() - t0
                    if elapsed >= min_settle_s and calm_hits >= needed_calm:
                        return
                    self._sleep(poll_s)
        except Exception:
            rem = min_settle_s - (time.perf_counter() - t0)
            if rem > 0:
                self._sleep(rem)

    def _wait_input_committed(
        self,
        text: str,
        pre_uia: Optional[tuple[str, str]],
        clear_before: bool,
        remote_fg: bool,
        eff_mode: str,
        anchor_xy: tuple[int, int],
        fg_hwnd: int,
    ) -> None:
        """
        Closed-loop input completion barrier:
        Guarantees the target input box has ACTUALLY finished receiving all typed/pasted characters
        BEFORE pressing Enter or advancing to the next workflow step!
        - Path A (Local + Editable UIA): polls focused control until expected tail & length land and stabilize.
        - Path B (Remote Desktop): proportional queue drain + visual ROI stability around the input box.
        - Path C (Local Non-UIA / Password / Canvas): WM_NULL queue flush + visual ROI stability.
        """
        clean, tail = _expected_tail_probe(text)
        if not clean:
            return

        # Path A: Local app with live editable UIA (Chrome/Edge/Win32/WPF/Electron/WeChat)
        if not remote_fg and pre_uia is not None:
            focus_id, before_val = pre_uia
            expected_min_len = len(clean) if clear_before else (len(before_val) + len(clean))
            max_wait = min(4.0, 1.0 + len(clean) * 0.03)
            t0 = time.perf_counter()
            deadline = t0 + max_wait
            prev_val: Optional[str] = None
            stable_hits = 0

            while time.perf_counter() < deadline:
                self._check_stop()
                cur = _read_focused_editable_uia_fast()
                if cur is None or cur[0] != focus_id:
                    # Input control dismissed or auto-advanced focus
                    break
                cur_val = cur[1]
                if prev_val is not None and cur_val == prev_val:
                    stable_hits += 1
                else:
                    stable_hits = 0
                    prev_val = cur_val

                delta_val = cur_val[len(before_val) :] if (not clear_before and before_val and cur_val.startswith(before_val)) else cur_val
                tail_ok = (not tail) or (tail.lower() in delta_val.lower())
                len_ok = len(cur_val) >= expected_min_len or cur_val.strip() == clean

                if tail_ok and len_ok and stable_hits >= 1:
                    break
                if tail_ok and stable_hits >= 2 and (time.perf_counter() - t0) >= 0.09:
                    break
                if cur_val != before_val and stable_hits >= 6 and (time.perf_counter() - t0) >= 0.28:
                    # Respect inputs with maxLength / custom formatting once output completely stabilizes
                    break
                self._sleep(0.04)

            if fg_hwnd:
                _flush_foreground_window_queue(fg_hwnd, timeout_ms=180)
            self._sleep(0.06)
            return

        # Path B: Remote Desktop (Sunlogin/ToDesk/RDP) — wait for network keystroke queue & visual render!
        if remote_fg:
            if eff_mode in ("remote_paste", "clipboard"):
                min_s = 0.40
            else:
                min_s = min(1.25, 0.28 + len(clean) * 0.018)
            max_s = min(5.0, 1.8 + len(clean) * 0.045)
            self._wait_roi_visual_settle(anchor_xy, min_settle_s=min_s, max_wait_s=max_s, poll_s=0.09, needed_calm=3)
            return

        # Path C: Local non-UIA input (password box, canvas, game, custom DirectUI)
        if fg_hwnd:
            _flush_foreground_window_queue(fg_hwnd, timeout_ms=250)
        min_s = min(0.50, 0.14 + len(clean) * 0.010)
        max_s = min(2.4, 0.9 + len(clean) * 0.025)
        self._wait_roi_visual_settle(anchor_xy, min_settle_s=min_s, max_wait_s=max_s, poll_s=0.075, needed_calm=2)

    def smart_input(
        self,
        text: str,
        mode: str = "auto",  # auto | unicode | human_unicode | clipboard | hardware_scancode | remote_paste
        click_x: Optional[int] = None,
        click_y: Optional[int] = None,
        clear_before: bool = False,
        press_enter: bool = False,
        char_delay_ms: int = 20,
        restore_clipboard: bool = True,
    ) -> None:
        self._check_stop()
        remote_fg = is_remote_desktop_foreground()
        if click_x is not None and click_y is not None:
            self.click(click_x, click_y)
            self._sleep(0.14 if remote_fg else 0.09)
            remote_fg = is_remote_desktop_foreground()

        anchor_xy = (int(click_x), int(click_y)) if (click_x is not None and click_y is not None) else get_cursor_pos()
        fg_hwnd = int(user32.GetForegroundWindow() or 0)
        pre_uia = None if remote_fg else _read_focused_editable_uia_fast()

        if clear_before:
            self.hotkey("ctrl+a")
            self._sleep(0.09 if remote_fg else 0.05)
            self.key_press("backspace")
            self._sleep(0.09 if remote_fg else 0.05)
            if pre_uia is not None:
                pre_uia = (pre_uia[0], "")

        eff_mode = (mode or "auto").strip().lower()
        # Automatic Remote Desktop Upgrade: Sunlogin(AweSun)/ToDesk/RDP drop KEYEVENTF_UNICODE!
        if remote_fg and eff_mode in ("auto", "unicode", "human_unicode"):
            eff_mode = "hardware_scancode"
        elif eff_mode == "auto":
            # For longer variable values on local desktop, use steady synchronized Unicode delivery
            # (still 100% IME-proof & paste-safe, without excessive jitter backlog)
            eff_mode = "unicode" if (len(text) > 16 and "\t" not in text) else "human_unicode"

        if eff_mode == "hardware_scancode":
            self.type_hardware_scancode(text, char_delay_ms=max(32, char_delay_ms))
        elif eff_mode == "remote_paste":
            self.paste_text(text, restore_clipboard=restore_clipboard, remote_sync=True)
        elif eff_mode == "clipboard":
            self.paste_text(text, restore_clipboard=restore_clipboard, remote_sync=remote_fg, pre_uia=pre_uia)
        elif eff_mode == "human_unicode":
            self.type_unicode(text, char_delay_ms=char_delay_ms, human_like=True)
        else:
            step_ms = 6 if char_delay_ms <= 0 else min(char_delay_ms, 10)
            self.type_unicode(text, char_delay_ms=step_ms, human_like=False)

        # ★ Closed-Loop Completion Barrier: NEVER press Enter or advance to the next step while text is still landing!
        self._wait_input_committed(
            text=text,
            pre_uia=pre_uia,
            clear_before=clear_before,
            remote_fg=remote_fg,
            eff_mode=eff_mode,
            anchor_xy=anchor_xy,
            fg_hwnd=fg_hwnd,
        )

        if press_enter:
            self._sleep(0.12 if remote_fg else 0.08)
            self.key_press("enter")
            self._sleep(0.15 if remote_fg else 0.08)


class HumanInterventionGuard:
    """
    Kernel-hook (WH_MOUSE_LL / WH_KEYBOARD_LL) Physical Human Intervention Detector.
    - Filters out ALL synthetic/injected inputs (`LLMHF_INJECTED`, `LLKHF_INJECTED`, and `AUTOFORGE_SYNTHETIC_TAG`)
      so AutoForge's own mouse/keyboard automation produces ZERO false positives.
    - Ignores clicks inside AutoForge's own floating HUD/overlays (`get_active_overlay_pids()`) and F12 emergency stop.
    - Immediately invokes `on_intervene(kind, detail)` when the user physically clicks, presses a key, or deliberately moves the mouse.
    """

    def __init__(
        self,
        on_intervene: Callable[[str, str], None],
        is_paused_fn: Callable[[], bool],
        move_threshold_px: int = 58,
    ) -> None:
        self._on_intervene = on_intervene
        self._is_paused_fn = is_paused_fn
        self._move_threshold_px = move_threshold_px
        self._m_listener: Optional[object] = None
        self._k_listener: Optional[object] = None
        self._native_guard: Optional[object] = None
        self._native_poll_stop = threading.Event()
        self._native_poll_thread: Optional[threading.Thread] = None
        self._active = False
        self._grace_until = 0.0
        self._move_anchor: Optional[tuple[int, int, float]] = None

    def arm_grace(self, seconds: float = 0.70) -> None:
        self._grace_until = time.monotonic() + seconds
        self._move_anchor = None
        if self._native_guard is not None:
            try:
                self._native_guard.arm_grace(float(seconds))
            except Exception:
                pass

    @staticmethod
    def _is_point_on_overlay(x: int, y: int) -> bool:
        try:
            from app.core.overlay_tools import get_active_overlay_pids
            pids = get_active_overlay_pids()
            if not pids:
                return False
            hwnd = user32.WindowFromPoint(POINT(int(x), int(y)))
            if not hwnd:
                return False
            root = user32.GetAncestor(hwnd, 2) or hwnd
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(root, ctypes.byref(pid))
            return int(pid.value) in pids
        except Exception:
            return False

    def _start_native_guard(self) -> bool:
        if os.environ.get("RUNFOLD_DISABLE_NATIVE") == "1":
            return False
        if "mock" in type(user32).__module__.lower():
            return False
        try:
            import runfold_native

            guard_cls = getattr(runfold_native, "NativeInterventionGuard", None)
            if guard_cls is None:
                return False
            guard = guard_cls(int(self._move_threshold_px))
            guard.start()
            guard.arm_grace(0.85)
            self._native_guard = guard
            self._native_poll_stop.clear()

            def _pump_native_events() -> None:
                last_pids: tuple[int, ...] = ()
                while self._active and not self._native_poll_stop.wait(0.025):
                    g = self._native_guard
                    if g is None:
                        break
                    try:
                        g.set_paused(bool(self._is_paused_fn()))
                        from app.core.overlay_tools import get_active_overlay_pids

                        cur_pids = tuple(sorted(get_active_overlay_pids()))
                        if cur_pids != last_pids:
                            g.set_overlay_pids(list(cur_pids))
                            last_pids = cur_pids
                        while True:
                            ev = g.poll_event()
                            if not ev:
                                break
                            kind, detail = ev
                            if kind == "emergency_stop":
                                from app.core.hotkey_manager import hotkey_manager
                                hotkey_manager._on_emergency_stop(reason="double_esc")
                            else:
                                self._on_intervene(kind, detail)
                    except Exception:
                        break

            t = threading.Thread(
                target=_pump_native_events,
                name="RunfoldNativeInterventionPump",
                daemon=True,
            )
            t.start()
            self._native_poll_thread = t
            return True
        except Exception:
            self._native_guard = None
            return False

    def start(self) -> None:
        if self._active:
            return
        self._active = True
        self.arm_grace(0.85)
        if self._start_native_guard():
            return
        try:
            from pynput import keyboard as _kb, mouse as _ms

            WM_MOUSEMOVE = 0x0200
            WM_LBUTTONDOWN = 0x0201
            WM_RBUTTONDOWN = 0x0204
            WM_MBUTTONDOWN = 0x0207
            WM_KEYDOWN = 0x0100
            WM_KEYUP = 0x0101
            WM_SYSKEYDOWN = 0x0104
            WM_SYSKEYUP = 0x0105
            LLMHF_INJECTED = 0x00000001
            LLKHF_INJECTED = 0x00000010
            VK_F12 = 0x7B
            VK_ESCAPE = 0x1B
            esc_state = {"held": False, "last_down": 0.0}

            def _mouse_filter(msg: int, data) -> bool:
                if not self._active or self._is_paused_fn():
                    self._move_anchor = None
                    return True
                now = time.monotonic()
                if now < self._grace_until:
                    return True
                flags = int(getattr(data, "flags", 0))
                extra = int(getattr(data, "dwExtraInfo", 0) or 0)
                if (flags & LLMHF_INJECTED) or extra == AUTOFORGE_SYNTHETIC_TAG:
                    return True
                pt = getattr(data, "pt", None)
                px = int(pt.x) if pt else 0
                py = int(pt.y) if pt else 0
                if msg in (WM_LBUTTONDOWN, WM_RBUTTONDOWN, WM_MBUTTONDOWN):
                    if not self._is_point_on_overlay(px, py):
                        self._move_anchor = None
                        self._on_intervene("mouse_click", "检测到人工点击鼠标")
                elif msg == WM_MOUSEMOVE:
                    # Only react when mouse moves intentionally far outside overlay
                    if self._move_anchor is None or (now - self._move_anchor[2]) > 0.32:
                        self._move_anchor = (px, py, now)
                    else:
                        dist = math.hypot(px - self._move_anchor[0], py - self._move_anchor[1])
                        if dist >= self._move_threshold_px and not self._is_point_on_overlay(px, py):
                            self._move_anchor = None
                            self._on_intervene("mouse_move", "检测到人工移动鼠标")
                return True

            def _key_filter(msg: int, data) -> bool:
                flags = int(getattr(data, "flags", 0))
                extra = int(getattr(data, "dwExtraInfo", 0) or 0)
                vk = int(getattr(data, "vkCode", 0))
                if (flags & LLKHF_INJECTED) or extra == AUTOFORGE_SYNTHETIC_TAG:
                    return True
                if vk == VK_ESCAPE:
                    if msg in (WM_KEYUP, WM_SYSKEYUP):
                        esc_state["held"] = False
                        return True
                    if msg in (WM_KEYDOWN, WM_SYSKEYDOWN):
                        now = time.monotonic()
                        if esc_state["held"] and (now - esc_state["last_down"]) < 0.9:
                            return True
                        esc_state["held"] = True
                        prev = esc_state["last_down"]
                        esc_state["last_down"] = now
                        if prev > 0.0 and (now - prev) <= 0.38:
                            esc_state["last_down"] = 0.0
                            from app.core.hotkey_manager import hotkey_manager
                            hotkey_manager._on_emergency_stop(reason="double_esc")
                            return True
                if not self._active or self._is_paused_fn():
                    return True
                if time.monotonic() < self._grace_until:
                    return True
                if vk == VK_F12:
                    return True
                if msg in (WM_KEYDOWN, WM_SYSKEYDOWN):
                    self._on_intervene("key_press", "检测到人工键盘操作")
                return True

            self._m_listener = _ms.Listener(win32_event_filter=_mouse_filter)
            self._k_listener = _kb.Listener(win32_event_filter=_key_filter)
            self._m_listener.start()
            self._k_listener.start()
        except Exception:
            self._active = False

    def stop(self) -> None:
        self._active = False
        self._native_poll_stop.set()
        poll_t = self._native_poll_thread
        self._native_poll_thread = None
        if poll_t is not None and poll_t.is_alive():
            poll_t.join(timeout=0.3)
        native_g = self._native_guard
        self._native_guard = None
        if native_g is not None:
            try:
                native_g.stop()
            except Exception:
                pass
        for attr in ("_m_listener", "_k_listener"):
            lst = getattr(self, attr, None)
            if lst is not None:
                try:
                    lst.stop()
                except Exception:
                    pass
                setattr(self, attr, None)
