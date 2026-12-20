"""
Runfold — Production Windows Desktop Launcher (Frozen .exe & Source Safe)
================================================================================
1. Fast-path CLI dispatcher: `--overlay <mode> [args...]` runs Tk DPI overlays
   (Recording Bar, Point Picker, Region Cropper, HUD, Toolbox) without booting FastAPI!
2. Reuse the local service and open Studio in the browser, or launch Runo with --desktop.
3. Windowed-mode safe Uvicorn logging (never crashes when sys.stdout is None in PyInstaller).
4. Native Windows System Tray with Admin Relaunch (for Sunlogin/ToDesk), Data Folder, and graceful shutdown.
"""
from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes
import os
import sys
import threading
import time
import webbrowser
from pathlib import Path

# Guarantee sys.stdout/stderr exist in PyInstaller console=False windowed builds (log to DATA_DIR/logs/desktop.log!)
if sys.stdout is None or sys.stderr is None:
    try:
        _base_data = Path(os.environ.get("AUTOFORGE_DATA_DIR") or (Path(os.environ.get("APPDATA") or str(Path.home())) / "AutoForgeStudio" / "data"))
        _log_dir = _base_data / "logs"
        _log_dir.mkdir(parents=True, exist_ok=True)
        _log_file = _log_dir / "desktop.log"
        if _log_file.exists() and _log_file.stat().st_size > 512 * 1024:
            _log_file.write_text("", encoding="utf-8")
        _fh = open(_log_file, "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = _fh
        if sys.stderr is None:
            sys.stderr = _fh
    except Exception:
        if sys.stdout is None:
            sys.stdout = open(os.devnull, "w", encoding="utf-8")
        if sys.stderr is None:
            sys.stderr = open(os.devnull, "w", encoding="utf-8")

# 0. FAST-PATH OVERLAY SUBPROCESS DISPATCHER (before importing FastAPI/Uvicorn!)
if len(sys.argv) >= 3 and sys.argv[1] == "--overlay":
    if not getattr(sys, "frozen", False):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
    from app.core.overlay_tools import run_overlay_cli

    run_overlay_cli(sys.argv[2:])
    sys.exit(0)

# 0b. PACKAGING SELF-TEST (--self-test verifies frozen bundle integrity in CI!)
if "--self-test" in sys.argv:
    out_file = ""
    if "--self-test-out" in sys.argv:
        idx = sys.argv.index("--self-test-out")
        if idx + 1 < len(sys.argv):
            out_file = sys.argv[idx + 1]
    try:
        if not getattr(sys, "frozen", False):
            sys.path.insert(0, str(Path(__file__).resolve().parent))
        from app.config import APP_VERSION, DATA_DIR, FRONTEND_DIST_DIR, IS_FROZEN
        from app.core.vision_engine import _get_ocr
        from app.core import ai_abstractor, ai_optimizer  # noqa: F401
        from app.storage.metrics_repo import MetricsRepositoryMixin  # noqa: F401
        from app.engine.step_registry import step_registry
        import main as server_main
        from fastapi.testclient import TestClient
        from app.core import remote_media, tunnel_engine
        import websockets

        assert callable(websockets.connect) and callable(remote_media.Session)
        for req_step in ("ai_agent", "pool_pop", "web_click"):
            assert step_registry.get(req_step) is not None, f"Missing registered handler: {req_step}"
        if IS_FROZEN:
            import subprocess
            from app.config import BUNDLE_DIR
            assert (BUNDLE_DIR / "bin/runo/runfold-runo.exe").is_file(), "Missing bundled Runo"
            connector = tunnel_engine.find_cloudflared()
            assert connector, "Missing bundled tunnel connector"
            subprocess.run([connector, "--version"], check=True, timeout=10,
                           capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)

        assert (FRONTEND_DIST_DIR / "index.html").is_file(), f"Missing bundled frontend at {FRONTEND_DIST_DIR}"
        assert DATA_DIR.is_dir(), f"Data dir not created: {DATA_DIR}"
        ocr = _get_ocr()
        assert ocr is not None, "RapidOCR failed to initialize in frozen bundle"
        client = TestClient(server_main.app)
        r_health = client.get("/api/health")
        assert client.get("/api/health/tunnel").json() == {"instance": tunnel_engine.PROBE_ID}
        assert r_health.status_code == 200 and r_health.json().get("version") == APP_VERSION, r_health.text
        r_spa = client.get("/")
        assert r_spa.status_code == 200 and "Runfold" in r_spa.text, f"SPA failed: {r_spa.status_code}"
        r_upd = client.get("/api/updates/info")
        assert r_upd.status_code == 200, r_upd.text
        assert client.get("/api/tools/audio/devices").status_code == 200
        assert client.get("/api/tools/skills").status_code == 200
        msg = f"AUTOFORGE_EXE_SELF_TEST_PASSED v{APP_VERSION} frozen={IS_FROZEN} data={DATA_DIR}"
        if out_file:
            Path(out_file).write_text(msg, encoding="utf-8")
        print(msg)
        sys.exit(0)
    except Exception:
        import traceback
        tb = traceback.format_exc()
        if out_file:
            Path(out_file).write_text(tb, encoding="utf-8")
        print(tb)
        sys.exit(1)

# Ensure backend directory is on sys.path in source mode
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import httpx
import uvicorn
from app.config import APP_VERSION, BUNDLE_DIR, DATA_DIR, IS_FROZEN, SERVER_HOST, SERVER_PORT
from app.desktop_client import DesktopClient
from app.core.input_engine import is_running_as_admin

# Private bindings keep pointer-sized handles intact on 64-bit Windows.
user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
user32.CreateWindowExW.restype = user32.FindWindowW.restype = wintypes.HWND
user32.CreatePopupMenu.restype = wintypes.HMENU
user32.LoadImageW.restype = user32.LoadIconW.restype = wintypes.HICON
user32.DefWindowProcW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.AppendMenuW.argtypes = (wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR)
user32.TrackPopupMenu.argtypes = (wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int,
                                 wintypes.UINT, wintypes.HWND, ctypes.c_void_p)
user32.DestroyMenu.argtypes = (wintypes.HMENU,)
user32.SetMenuDefaultItem.argtypes = (wintypes.HMENU, wintypes.UINT, wintypes.UINT)
user32.DispatchMessageW.restype = ctypes.c_ssize_t

WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_COMMAND = 0x0111
WM_TIMER = 0x0113
WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20
WM_HOTKEY = 0x0312
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
MOD_ALT = 0x0001
MOD_NOREPEAT = 0x4000
VK_SPACE = 0x20

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
TPM_LEFTALIGN = 0x0000
TPM_BOTTOMALIGN = 0x0020
IDI_APPLICATION = 32512
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040

ID_OPEN_STUDIO = 1001
ID_OPEN_TOOLBOX = 1002
ID_OPEN_MOBILE = 1003
ID_OPEN_DATA = 1004
ID_RELAUNCH_ADMIN = 1005
ID_STOP_ALL = 1006
ID_CHECK_UPDATE = 1008
ID_OPEN_SPOTLIGHT = 1009
ID_OPEN_RUNO = 1010
ID_HOTKEY_SPOTLIGHT = 9001
ID_EXIT = 1007

WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", ctypes.c_byte * 16),
        ("hBalloonIcon", wintypes.HICON),
    ]


def _load_tray_icon() -> int:
    candidates = [
        BUNDLE_DIR / "autoforge.ico",
        Path(__file__).resolve().parent.parent / "packaging" / "autoforge.ico",
    ]
    for p in candidates:
        if p.is_file():
            h = user32.LoadImageW(None, str(p), IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE)
            if h:
                return h
    return user32.LoadIconW(None, ctypes.c_wchar_p(IDI_APPLICATION))


def _open_spotlight_window(base_url: str) -> None:
    """Open the lightweight Alt+Space Spotlight voice capsule in chromeless browser app mode."""
    target = f"{base_url}/?spotlight=1"
    import shutil
    import subprocess

    candidates = [
        shutil.which("msedge"),
        shutil.which("chrome"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    ]
    for browser in candidates:
        if browser and Path(browser).is_file():
            try:
                subprocess.Popen(
                    [browser, f"--app={target}", "--window-size=660,500"],
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                return
            except Exception:
                pass
    webbrowser.open(target)


def _relaunch_as_admin() -> bool:
    try:
        if IS_FROZEN:
            exe = sys.executable
            params = " ".join(f'"{a}"' for a in sys.argv[1:])
        else:
            exe = sys.executable
            params = f'"{Path(__file__).resolve()}" ' + " ".join(f'"{a}"' for a in sys.argv[1:])
        ret = shell32.ShellExecuteW(None, "runas", exe, params, None, 1)
        return int(ret) > 32
    except Exception:
        return False


def _desktop_client():
    runo_dir = BUNDLE_DIR / "bin/runo" if IS_FROZEN else BUNDLE_DIR.parent / "build/runo-target/release"
    return DesktopClient(SERVER_PORT, runo_dir / "runfold-runo.exe")


def _window_identity():
    cls_name = "AutoForgeStudioDesktopTrayClass" if IS_FROZEN else "AutoForgeStudioDevTrayClass"
    tray_title = f"Runfold :{SERVER_PORT}"
    return cls_name, tray_title


def main() -> None:
    os.environ.pop("RUNFOLD_SERVICE_TRAY", None)
    no_browser = "--no-browser" in sys.argv
    studio = "--desktop" not in sys.argv or "--studio" in sys.argv
    client = _desktop_client()
    url = client.url
    cls_name, tray_title = _window_identity()

    # Route a second launch to the tray that owns the service, including an
    # instance started silently at login. Never create a second queue.
    owner = user32.FindWindowW(cls_name, tray_title)
    if "--stop-owner" in sys.argv:
        pid = wintypes.DWORD()
        if owner:
            user32.GetWindowThreadProcessId(owner, ctypes.byref(pid))
        allowed = sys.argv[sys.argv.index("--stop-owner") + 1:]
        if owner and str(pid.value) in allowed and user32.PostMessageW(owner, WM_COMMAND, ID_EXIT, 0):
            return
        raise SystemExit(1)
    if "--show-orb" in sys.argv:
        # The launcher already checked the service profile and built Runo.
        # Let the tray own the child so exiting the service closes it too.
        for _ in range(20):
            if owner and user32.PostMessageW(owner, WM_COMMAND, ID_OPEN_RUNO, 0):
                return
            time.sleep(0.05)
            owner = user32.FindWindowW(cls_name, tray_title)
        raise SystemExit(1)
    command = ID_OPEN_STUDIO if studio else ID_OPEN_RUNO
    if owner and (no_browser or user32.PostMessageW(owner, WM_COMMAND, command, 0)):
        return
    try:
        with httpx.Client(trust_env=False, timeout=httpx.Timeout(4, connect=0.65)) as _hc:
            r = _hc.get(f"{url}/api/health")
    except (httpx.ConnectError, httpx.ConnectTimeout):
        pass
    except httpx.HTTPError as exc:
        print(f"Port {SERVER_PORT} is occupied, cannot check the local service ({exc}).")
        return
    else:
        try:
            health = r.json() if r.status_code == 200 else {}
        except ValueError:
            health = {}
        if not client.accepts(health):
            print(f"Port {SERVER_PORT} does not belong to this Runfold profile.")
            return
        if not no_browser:
            client.open(health, studio=studio)
        return

    from main import app as fastapi_app

    config = uvicorn.Config(
        fastapi_app,
        host=SERVER_HOST,
        port=SERVER_PORT,
        log_level="warning",
        log_config=None,
    )
    server = uvicorn.Server(config)

    # Register graceful exit hook so in-app auto-updater can cleanly exit before Inno Setup overwrites .exe
    tray_hwnd_holder: dict[str, int] = {"hwnd": 0}

    def _request_shutdown():
        server.should_exit = True
        hwnd = tray_hwnd_holder.get("hwnd")
        if hwnd:
            try:
                user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass

    try:
        from app.core.updater import register_shutdown_hook

        register_shutdown_hook(_request_shutdown)
    except Exception:
        pass

    def _run_server():
        try:
            server.run()
        finally:
            # A simultaneous launch can lose the bind race. Do not leave a
            # second tray or an orphaned WebView behind if this service exits.
            if not server.should_exit or not server.started:
                _request_shutdown()

    def ready(hwnd):
        tray_hwnd_holder["hwnd"] = hwnd
        threading.Thread(target=_run_server, daemon=True, name="AutoForgeUvicorn").start()
        if not no_browser:
            _open_client(client, studio)

    try:
        _run_tray(client, ready, _request_shutdown, standalone=True)
    finally:
        tray_hwnd_holder["hwnd"] = 0
        server.should_exit = True
        client.close()


def start_service_tray(request_exit):
    """Attach to the existing Uvicorn lifespan without starting another server."""
    client = _desktop_client()
    closing = threading.Event()
    windows = []

    def ready(hwnd):
        windows.append(hwnd)
        if closing.is_set():
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)

    thread = threading.Thread(target=_run_tray, args=(client, ready, request_exit),
                              name="RunfoldTray", daemon=True)
    thread.start()

    def close():
        closing.set()
        if windows and thread.is_alive():
            user32.PostMessageW(windows[0], WM_CLOSE, 0, 0)
        thread.join(timeout=2)
        client.close()

    return close


def _open_client(client, use_studio=True):
    def _auto_open():
        with httpx.Client(trust_env=False, timeout=0.8) as _hc:
            for _ in range(45):
                if client.closed:
                    return
                try:
                    response = _hc.get(f"{client.url}/api/health")
                    if response.status_code == 200:
                        client.open(response.json(), studio=use_studio)
                        return
                except (httpx.HTTPError, ValueError):
                    pass
                time.sleep(0.25)

    threading.Thread(target=_auto_open, name="RunfoldClient", daemon=True).start()


def _menu_items(hotkey, standalone):
    yield ID_OPEN_STUDIO, "打开 Runfold 网页工作台"
    yield ID_OPEN_RUNO, "打开 Runo 悬浮助手"
    yield 0, None
    yield ID_OPEN_SPOTLIGHT, "语音胶囊" + ("\tAlt+Space" if hotkey else "")
    yield ID_OPEN_TOOLBOX, "桌面调试工具箱"
    yield ID_OPEN_MOBILE, "预览手机端"
    yield ID_OPEN_DATA, "打开数据目录"
    if IS_FROZEN:
        yield ID_CHECK_UPDATE, "检查更新…"
    yield 0, None
    if standalone and not is_running_as_admin():
        yield ID_RELAUNCH_ADMIN, "以管理员身份重启"
    yield ID_STOP_ALL, "紧急停止所有任务和录制"
    yield ID_EXIT, "退出 Runfold 后台服务"


def _run_tray(client, ready, request_exit, standalone=False):
    cls_name, tray_title = _window_identity()
    url = client.url
    taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
    hotkey = False

    def add_icon():
        if (shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))
                or shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))):
            user32.KillTimer(hwnd, 1)
        else:
            logging.warning("Runfold tray registration failed, retrying")
            user32.SetTimer(hwnd, 1, 3000, None)

    hinst = kernel32.GetModuleHandleW(None)
    env_tag = "" if IS_FROZEN else " [DEV]"
    admin_badge = " · 管理员" if is_running_as_admin() else ""

    def _call_bg(path: str):
        def _go():
            try:
                with httpx.Client(trust_env=False, timeout=5.0) as _hc:
                    _hc.post(f"{url}{path}", json={}).raise_for_status()
            except Exception:
                logging.exception("Tray action failed: %s", path)

        threading.Thread(target=_go, daemon=True).start()

    def wnd_proc(hwnd, msg, wparam, lparam):
        if (taskbar_created and msg == taskbar_created) or (msg == WM_TIMER and wparam == 1):
            add_icon()
            return 0
        if msg == WM_TRAYICON:
            if lparam == WM_LBUTTONDBLCLK:
                webbrowser.open(url)
            elif lparam == WM_RBUTTONUP:
                menu = user32.CreatePopupMenu()
                for command, label in _menu_items(hotkey, standalone):
                    user32.AppendMenuW(menu, MF_STRING if command else MF_SEPARATOR, command, label)
                user32.SetMenuDefaultItem(menu, ID_OPEN_STUDIO, False)
                pt = wintypes.POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                user32.SetForegroundWindow(hwnd)
                user32.TrackPopupMenu(menu, TPM_LEFTALIGN | TPM_BOTTOMALIGN, pt.x, pt.y, 0, hwnd, None)
                user32.DestroyMenu(menu)
                user32.PostMessageW(hwnd, 0, 0, 0)
            return 0
        elif msg == WM_HOTKEY:
            if wparam == ID_HOTKEY_SPOTLIGHT:
                _open_spotlight_window(url)
            return 0
        elif msg == WM_COMMAND:
            cmd = wparam & 0xFFFF
            if cmd == ID_OPEN_RUNO:
                _open_client(client, use_studio=False)
            elif cmd == ID_OPEN_STUDIO:
                webbrowser.open(url)
            elif cmd == ID_OPEN_SPOTLIGHT:
                _open_spotlight_window(url)
            elif cmd == ID_OPEN_TOOLBOX:
                _call_bg("/api/tools/toolbox/open")
            elif cmd == ID_OPEN_MOBILE:
                webbrowser.open(f"{url}/mobile")
            elif cmd == ID_OPEN_DATA:
                try:
                    os.startfile(str(DATA_DIR))
                except Exception:
                    pass
            elif cmd == ID_RELAUNCH_ADMIN and standalone:
                if _relaunch_as_admin():
                    user32.DestroyWindow(hwnd)
            elif cmd == ID_STOP_ALL:
                _call_bg("/api/runs/stop-all")
            elif cmd == ID_CHECK_UPDATE:
                webbrowser.open(f"{url}/?check_update=1")
            elif cmd == ID_EXIT:
                request_exit()
            return 0
        elif msg == WM_CLOSE:
            user32.DestroyWindow(hwnd)
            return 0
        elif msg == WM_DESTROY:
            if hotkey:
                user32.UnregisterHotKey(hwnd, ID_HOTKEY_SPOTLIGHT)
            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    proc_ref = WNDPROC(wnd_proc)
    wc = WNDCLASSW()
    wc.lpfnWndProc = proc_ref
    wc.hInstance = hinst
    wc.lpszClassName = cls_name
    if not user32.RegisterClassW(ctypes.byref(wc)):
        raise ctypes.WinError(ctypes.get_last_error())

    hwnd = user32.CreateWindowExW(0, cls_name, tray_title, 0, 0, 0, 0, 0, None, None, wintypes.HINSTANCE(hinst), None)
    if not hwnd:
        raise ctypes.WinError(ctypes.get_last_error())

    nid = NOTIFYICONDATAW()
    nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
    nid.hWnd = hwnd
    nid.uID = 1
    nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
    nid.uCallbackMessage = WM_TRAYICON
    nid.hIcon = _load_tray_icon()
    nid.szTip = f"Runfold{env_tag} v{APP_VERSION}{admin_badge} (:{SERVER_PORT})"
    add_icon()
    hotkey = user32.RegisterHotKey(hwnd, ID_HOTKEY_SPOTLIGHT, MOD_ALT | MOD_NOREPEAT, VK_SPACE)
    ready(hwnd)

    msg = wintypes.MSG()
    try:
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
    finally:
        if user32.IsWindow(hwnd):
            user32.DestroyWindow(hwnd)
        user32.UnregisterClassW(cls_name, wintypes.HINSTANCE(hinst))


if __name__ == "__main__":
    main()
