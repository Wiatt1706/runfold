from pathlib import Path
import os
import socket
import sys

APP_VERSION = "3.1.2"
RELEASE_REPO = os.environ.get("AUTOFORGE_RELEASE_REPO", "Wiatt1706/runfold").strip()
WEBSITE_UPDATE_API = os.environ.get(
    "AUTOFORGE_WEBSITE_UPDATE_URL",
    "https://runfold.top/api/latest",
).strip()
UPDATE_MANIFEST_URL = os.environ.get(
    "AUTOFORGE_UPDATE_URL",
    f"https://github.com/{RELEASE_REPO}/releases/latest/download/latest.json",
).strip()

IS_FROZEN = bool(getattr(sys, "frozen", False))
ENV_MODE = "prod" if IS_FROZEN else "dev"

if IS_FROZEN:
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    BACKEND_DIR = BUNDLE_DIR
    PROJECT_ROOT = Path(sys.executable).resolve().parent
    FRONTEND_DIST_DIR = BUNDLE_DIR / "frontend_dist"
    _default_data_dir = Path(os.environ.get("APPDATA") or str(Path.home())) / "AutoForgeStudio" / "data"
    DATA_DIR = Path(os.environ.get("AUTOFORGE_DATA_DIR") or _default_data_dir)
else:
    BACKEND_DIR = Path(__file__).resolve().parent.parent
    PROJECT_ROOT = BACKEND_DIR.parent
    BUNDLE_DIR = BACKEND_DIR
    FRONTEND_DIST_DIR = PROJECT_ROOT / "frontend" / "dist"
    DATA_DIR = Path(os.environ.get("AUTOFORGE_DATA_DIR") or (PROJECT_ROOT / "data"))

DB_PATH = DATA_DIR / "autoforge.db"
POOLS_DB_PATH = DATA_DIR / "pools.db"
BLOBS_DIR = DATA_DIR / "blobs"
TEMPLATES_DIR = DATA_DIR / "templates"
SCREENSHOTS_DIR = DATA_DIR / "screenshots"
APPROVALS_DIR = DATA_DIR / "approvals"
THUMBNAILS_DIR = DATA_DIR / "thumbnails"
BROWSER_PROFILE_DIR = DATA_DIR / "browser_profile"
SECRET_KEY_PATH = DATA_DIR / ".vault.key"

# Complete Prod (.exe -> :18765) vs Dev (source -> :18766) port isolation so both can coexist peacefully!
DEFAULT_SERVER_PORT = 18765 if IS_FROZEN else 18766
SERVER_HOST = os.environ.get("AUTOFORGE_HOST", "0.0.0.0")
SERVER_PORT = int(os.environ.get("AUTOFORGE_PORT", str(DEFAULT_SERVER_PORT)))

for _d in (DATA_DIR, TEMPLATES_DIR, SCREENSHOTS_DIR, APPROVALS_DIR, THUMBNAILS_DIR, BROWSER_PROFILE_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def get_lan_ips() -> list[str]:
    ips: list[str] = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        primary = s.getsockname()[0]
        s.close()
        if primary and not primary.startswith("127."):
            ips.append(primary)
    except Exception:
        pass
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    return ips or ["127.0.0.1"]
