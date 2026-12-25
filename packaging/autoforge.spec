# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller production spec for Runfold (Windows onedir distribution).
Run from repository root:
  ./scripts/build-runo.ps1 -Force
  pyinstaller --clean --noconfirm packaging/autoforge.spec
"""
from pathlib import Path
import os
import sys
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve().parent
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
FRONTEND_DIST = ROOT / "frontend" / "dist"
ICON_PATH = ROOT / "packaging" / "autoforge.ico"
VERSION_FILE = ROOT / "packaging" / "version_info.txt"
CLOUDFLARED_BIN = ROOT / "packaging" / "bin" / "cloudflared.exe"
RUNO_DIR = Path(os.environ.get("RUNFOLD_RUNO_DIR") or ROOT / "build" / "runo-target" / "release")

datas = []
binaries = []
hiddenimports = [
    "main",
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.http.httptools_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.protocols.websockets.websockets_impl",
    "uvicorn.protocols.websockets.wsproto_impl",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "uvicorn.lifespan.off",
    "websockets",
    "websockets.asyncio",
    "websockets.asyncio.client",
    "websockets.asyncio.server",
    "websockets.legacy",
    "websockets.legacy.server",
    "websockets.legacy.client",
    "pynput.keyboard._win32",
    "pynput.mouse._win32",
    "uiautomation",
    "comtypes",
    "comtypes.stream",
    "apscheduler.triggers.cron",
    "apscheduler.triggers.interval",
    "apscheduler.triggers.date",
    "apscheduler.executors.pool",
    "apscheduler.jobstores.memory",
    "PIL._tkinter_finder",
    "tkinter",
    "tkinter.ttk",
    "tkinter.filedialog",
    "tkinter.messagebox",
    "cryptography.fernet",
    "httpx",
    "httpcore",
    "h11",
    "anyio",
    "anyio._backends._asyncio",
    "starlette.responses",
    "starlette.staticfiles",
    "starlette.middleware.cors",
    "starlette.testclient",
    "fastapi.testclient",
    "multipart",
    "python_multipart",
    "psutil",
    "mss",
    "cv2",
    "numpy",
]

# Collect all backend app submodules
hiddenimports += collect_submodules("app")

# Bundle built React SPA -> _internal/frontend_dist
if FRONTEND_DIST.is_dir():
    datas.append((str(FRONTEND_DIST), "frontend_dist"))

# Bundle externalized blueprint templates & data assets -> _internal/app/data
BACKEND_DATA = BACKEND / "app" / "data"
if BACKEND_DATA.is_dir():
    datas.append((str(BACKEND_DATA), "app/data"))

# Bundle brand tray icon
if ICON_PATH.is_file():
    datas.append((str(ICON_PATH), "."))

# Include the verified connector even on PCs without a system installation.
if CLOUDFLARED_BIN.is_file():
    binaries.append((str(CLOUDFLARED_BIN), "bin"))

# Ship the independently linked Tauri client intact and keep its DLL next to
# it. The MSVC toolchain can statically link WebView2Loader instead.
runo = RUNO_DIR / "runfold-runo.exe"
loader = RUNO_DIR / "WebView2Loader.dll"
if not runo.is_file():
    raise FileNotFoundError("Build Runo with ./scripts/build-runo.ps1 -Force before packaging")
datas.append((str(runo), "bin/runo"))
if loader.is_file():
    datas.append((str(loader), "bin/runo"))

# Explicitly bundle MSVC 2015-2022 Runtime DLLs so barebones Windows 10/11 PCs NEVER crash loading ONNX/OpenCV!
import os as _os
import sys as _sys
_dll_dirs = [
    Path(_os.environ.get("SystemRoot", r"C:\Windows")) / "System32",
    Path(_sys.base_prefix),
]
for _dll_name in ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll", "msvcp140_1.dll", "concrt140.dll"):
    for _d in _dll_dirs:
        _cand = _d / _dll_name
        if _cand.is_file():
            binaries.append((str(_cand), "."))
            break

# Collect RapidOCR (both modern unified `rapidocr` and legacy `rapidocr_onnxruntime`) + ONNX Runtime + WebRTC + DXGI capture
for pkg_name in ("rapidocr", "rapidocr_onnxruntime", "onnxruntime", "aiortc", "av", "pylibsrtp", "aioice", "dxcam"):
    try:
        d, b, h = collect_all(pkg_name)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception:
        pass

# Collect Playwright driver (uses user's installed Chrome/Edge via channel/CDP)
try:
    datas += collect_data_files("playwright")
    hiddenimports += collect_submodules("playwright")
except Exception:
    pass

# Collect uiautomation DLLs/data and optional Rust native extension if installed
for pkg_name in ("uiautomation", "runfold_native"):
    try:
        d, b, h = collect_all(pkg_name)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception:
        pass

a = Analysis(
    [str(BACKEND / "desktop_entry.py")],
    pathex=[str(BACKEND)],
    binaries=binaries,
    datas=datas,
    hiddenimports=list(dict.fromkeys(hiddenimports)),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["matplotlib", "scipy", "pandas", "pytest", "IPython", "notebook"],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="AutoForgeStudio",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ICON_PATH) if ICON_PATH.is_file() else None,
    version=str(VERSION_FILE) if VERSION_FILE.is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="AutoForgeStudio",
)
