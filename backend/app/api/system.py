"""System environment check, OS autostart, LAN firewall, and data backup/restore endpoints."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import io
import json
import os
from pathlib import Path
import platform
import shutil
import sqlite3
import tempfile
import time
from typing import Any
import zipfile

from cryptography.fernet import Fernet
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

from app.api.local import local_only
from app.config import APP_VERSION, DB_PATH, DATA_DIR, SECRET_KEY_PATH, TEMPLATES_DIR
from app.database import db

router = APIRouter()


class AutostartReq(BaseModel):
    enabled: bool


def probe_windows_audio_inputs() -> list[dict[str, Any]]:
    """Enumerate active OS waveIn recording devices on Windows without external dependencies."""
    if platform.system() != "Windows":
        return []
    try:
        class WAVEINCAPSW(ctypes.Structure):
            _fields_ = [
                ("wMid", wintypes.WORD),
                ("wPid", wintypes.WORD),
                ("vDriverVersion", wintypes.UINT),
                ("szPname", wintypes.WCHAR * 32),
                ("dwFormats", wintypes.DWORD),
                ("wChannels", wintypes.WORD),
                ("wReserved1", wintypes.WORD),
            ]

        winmm = ctypes.windll.winmm
        count = int(winmm.waveInGetNumDevs())
        devices: list[dict[str, Any]] = []
        for idx in range(min(count, 16)):
            caps = WAVEINCAPSW()
            if winmm.waveInGetDevCapsW(idx, ctypes.byref(caps), ctypes.sizeof(caps)) == 0:
                devices.append({
                    "index": idx,
                    "name": str(caps.szPname or "").strip(),
                    "channels": int(caps.wChannels or 1),
                })
        return devices
    except Exception:
        return []


@router.get("/audio/devices")
def list_audio_devices():
    """Diagnostic check for OS-level microphone availability when browser voice capture fails."""
    devices = probe_windows_audio_inputs()
    return {"platform": platform.system(), "count": len(devices), "devices": devices}


@router.get("/skills")
def list_cached_skills(domain: str = "", limit: int = 80):
    """Inspect learned zero-token AI SkillCache selectors."""
    from app.database import db
    return {"skills": db.list_skill_cache(domain=domain, limit=limit)}


@router.delete("/skills/{cache_id}")
def delete_cached_skill(cache_id: str):
    """Invalidate a stale or broken SkillCache entry so next run re-learns it fresh."""
    from app.database import db
    return {"ok": True, "deleted": db.delete_skill_cache(cache_id)}


@router.get("/env-check")
def env_check():
    from app.core.env_check import check_system_environment
    return check_system_environment()


@router.get("/autostart")
def get_autostart():
    from app.core.env_check import get_autostart_enabled
    return {"enabled": get_autostart_enabled()}


@router.post("/autostart")
def toggle_autostart(req: AutostartReq):
    from app.core.env_check import set_autostart_enabled
    try:
        return set_autostart_enabled(req.enabled)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/firewall/allow-lan")
def allow_lan_firewall():
    from app.core.env_check import add_lan_firewall_rule
    return add_lan_firewall_rule()


_BACKUP_KIND = "runfold.backup"
_BACKUP_SCHEMA_VERSION = 1
_BACKUP_MAX_UPLOAD_BYTES = 300 * 1024 * 1024
_BACKUP_MAX_UNCOMPRESSED_BYTES = 600 * 1024 * 1024


def _sqlite_snapshot(destination: Path, source_path: Path | None = None) -> None:
    src = source_path or DB_PATH
    source = sqlite3.connect(str(src), timeout=10)
    target = sqlite3.connect(str(destination))
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()


@router.get("/backup", dependencies=[Depends(local_only)])
def download_backup():
    """Export a consistent snapshot of the local databases (control + pools), blobs, vault key and templates."""
    if not DB_PATH.is_file():
        raise HTTPException(status_code=404, detail="未找到可备份的数据")
    tmp_dir = Path(tempfile.mkdtemp(prefix="runfold-backup-"))
    zip_path = tmp_dir / "runfold-backup.zip"
    pools_db_path = db._pools_db_path()
    blobs_dir = db._blobs_dir()
    try:
        snapshot = tmp_dir / "autoforge.db"
        _sqlite_snapshot(snapshot, DB_PATH)
        pools_snapshot = tmp_dir / "pools.db"
        has_pools_db = pools_db_path.is_file()
        if has_pools_db:
            _sqlite_snapshot(pools_snapshot, pools_db_path)
        template_count = 0
        blob_count = 0
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(snapshot, "autoforge.db")
            if has_pools_db:
                zf.write(pools_snapshot, "pools.db")
            if SECRET_KEY_PATH.is_file():
                zf.write(SECRET_KEY_PATH, ".vault.key")
            if TEMPLATES_DIR.is_dir():
                for path in sorted(TEMPLATES_DIR.rglob("*")):
                    if path.is_file():
                        zf.write(path, "templates/" + path.relative_to(TEMPLATES_DIR).as_posix())
                        template_count += 1
            if blobs_dir.is_dir():
                for path in sorted(blobs_dir.rglob("*")):
                    if path.is_file():
                        zf.write(path, "blobs/" + path.relative_to(blobs_dir).as_posix())
                        blob_count += 1
            manifest = {
                "kind": _BACKUP_KIND,
                "schema_version": _BACKUP_SCHEMA_VERSION,
                "app_version": APP_VERSION,
                "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "db_file": "autoforge.db",
                "pools_db_file": "pools.db" if has_pools_db else "",
                "has_vault_key": SECRET_KEY_PATH.is_file(),
                "template_count": template_count,
                "blob_count": blob_count,
                "contains_secrets": True,
            }
            zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        # Move out of the temp folder so the background cleanup cannot delete it mid-response.
        fd, saved_name = tempfile.mkstemp(prefix="runfold-backup-", suffix=".zip")
        os.close(fd)
        saved_path = Path(saved_name)
        shutil.move(str(zip_path), str(saved_path))
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    filename = f"runfold-backup-{time.strftime('%Y%m%d-%H%M%S')}.zip"
    return FileResponse(
        str(saved_path),
        media_type="application/zip",
        filename=filename,
        background=BackgroundTask(lambda: saved_path.unlink(missing_ok=True)),
    )


@router.get("/ai-usage")
def get_ai_usage():
    from app.core.ai_budget import monthly_usage_status
    return monthly_usage_status(db)


@router.get("/diagnostics/export", dependencies=[Depends(local_only)])
def export_diagnostics():
    """Bundle sanitized environment info, recent failures and desktop logs for support."""
    import sys
    from app.core.runner import runner

    tmp_dir = Path(tempfile.mkdtemp(prefix="runfold-diag-"))
    zip_path = tmp_dir / "runfold-diagnostics.zip"
    try:
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            manifest = {
                "kind": "runfold.diagnostics",
                "schema_version": 1,
                "app_version": APP_VERSION,
                "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "platform": platform.system(),
                "platform_release": platform.release(),
                "platform_version": platform.version(),
                "machine": platform.machine(),
                "python_version": sys.version.split()[0],
                "db_present": DB_PATH.is_file(),
                "db_size_bytes": DB_PATH.stat().st_size if DB_PATH.is_file() else 0,
                "templates_present": TEMPLATES_DIR.is_dir(),
            }
            zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
            system: dict[str, Any] = {}
            try:
                cfg = db.get_global_config()
                system["ai_model"] = getattr(cfg, "ai_model", "")
                system["ai_vision_model"] = getattr(cfg, "ai_vision_model", "")
                system["ai_fast_model"] = getattr(cfg, "ai_fast_model", "")
                system["ai_fallback_model"] = getattr(cfg, "ai_fallback_model", "")
                system["ai_monthly_token_budget"] = getattr(cfg, "ai_monthly_token_budget", 0)
                system["ai_monthly_cost_budget"] = getattr(cfg, "ai_monthly_cost_budget", 0)
                system["notify_webhook_configured"] = bool(getattr(cfg, "notify_webhook_url", ""))
                system["notify_webhook_type"] = getattr(cfg, "notify_webhook_type", "generic")
                system["notify_on_run_failure"] = bool(getattr(cfg, "notify_on_run_failure", False))
            except Exception:
                pass
            try:
                stats = db.get_stats()
                system["stats"] = {
                    key: stats.get(key) for key in (
                        "total_workflows", "active_schedules", "total_runs", "today_runs",
                        "success_rate", "pending_approvals",
                    ) if key in stats
                }
            except Exception:
                pass
            try:
                system["active_runs"] = len(runner.active_runs_info())
                queue = runner.queue_snapshot()
                system["queued_runs"] = queue.get("queued_count", 0)
            except Exception:
                pass
            try:
                system["schedules"] = [
                    {
                        "id": s.id, "name": s.name, "workflow_name": s.workflow_name,
                        "trigger_type": s.trigger_type, "cron_expr": s.cron_expr,
                        "interval_seconds": s.interval_seconds, "event_config": s.event_config,
                        "timezone": s.timezone,
                        "enabled": s.enabled, "max_retries": s.max_retries,
                        "catch_up_missed": s.catch_up_missed,
                        "last_run_at": s.last_run_at, "version_number": s.version_number,
                    }
                    for s in db.list_schedules()[:100]
                ]
            except Exception:
                pass
            zf.writestr("system.json", json.dumps(system, ensure_ascii=False, indent=2, default=str))
            try:
                failures = []
                for item in db.list_runs(limit=30, status="failed", summary=True):
                    failures.append({
                        key: (str(item.get(key))[:300] if key == "error_message" and item.get(key) else item.get(key))
                        for key in (
                            "id", "workflow_id", "workflow_name", "trigger_type", "status",
                            "started_at", "finished_at", "duration_ms", "error_message",
                            "version_number",
                        )
                    })
                zf.writestr("recent_failures.json", json.dumps(failures, ensure_ascii=False, indent=2, default=str))
            except Exception:
                pass
            log_dir = DATA_DIR / "logs"
            for name in ("desktop.log", "desktop.log.1"):
                log_path = log_dir / name
                if log_path.is_file():
                    try:
                        raw = log_path.read_bytes()
                        if len(raw) > 512 * 1024:
                            raw = raw[-512 * 1024:]
                        zf.writestr("logs/" + name, raw)
                    except OSError:
                        pass
        fd, saved_name = tempfile.mkstemp(prefix="runfold-diagnostics-", suffix=".zip")
        os.close(fd)
        saved_path = Path(saved_name)
        shutil.move(str(zip_path), str(saved_path))
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    filename = f"runfold-diagnostics-{time.strftime('%Y%m%d-%H%M%S')}.zip"
    return FileResponse(
        str(saved_path),
        media_type="application/zip",
        filename=filename,
        background=BackgroundTask(lambda: saved_path.unlink(missing_ok=True)),
    )


def _prune_pre_restore_backups(keep: int = 3) -> None:
    root = DATA_DIR / "backups"
    if not root.is_dir():
        return
    items = sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.name, reverse=True)
    for stale in items[keep:]:
        shutil.rmtree(stale, ignore_errors=True)


def _apply_restore(
    staged_db: Path,
    key_bytes: bytes,
    staged_templates: Path,
    staged_pools_db: Path | None = None,
    staged_blobs: Path | None = None,
) -> str:
    from app.core.hotkey_manager import hotkey_manager
    from app.core.runner import broadcaster
    from app.core.scheduler import schedule_manager

    stamp = time.strftime("%Y%m%d-%H%M%S")
    safety_dir = DATA_DIR / "backups" / f"pre-restore-{stamp}"
    safety_dir.mkdir(parents=True, exist_ok=True)
    pools_db_path = db._pools_db_path()
    blobs_dir = db._blobs_dir()

    db.close_pooled_connections()
    if DB_PATH.is_file():
        _sqlite_snapshot(safety_dir / DB_PATH.name, DB_PATH)
    if pools_db_path.is_file():
        _sqlite_snapshot(safety_dir / pools_db_path.name, pools_db_path)
    if SECRET_KEY_PATH.is_file():
        shutil.copy2(SECRET_KEY_PATH, safety_dir / "vault.key")
    if TEMPLATES_DIR.is_dir():
        shutil.copytree(TEMPLATES_DIR, safety_dir / "templates")
    if blobs_dir.is_dir():
        shutil.copytree(blobs_dir, safety_dir / "blobs")

    def _replace_db_file(src_file: Path, dst_file: Path) -> None:
        dst_file.parent.mkdir(parents=True, exist_ok=True)
        staged_copy = dst_file.with_suffix(".restore.tmp")
        shutil.copy2(src_file, staged_copy)
        for suffix in ("-wal", "-shm"):
            extra = Path(str(dst_file) + suffix)
            if extra.exists():
                try:
                    extra.unlink()
                except OSError:
                    pass
        os.replace(staged_copy, dst_file)

    _replace_db_file(staged_db, DB_PATH)
    if staged_pools_db and staged_pools_db.is_file():
        _replace_db_file(staged_pools_db, pools_db_path)
    else:
        # Legacy v1 backup: remove stale pools.db so _init_db cleanly migrates legacy tables from autoforge.db.
        for suffix in ("", "-wal", "-shm"):
            extra = Path(str(pools_db_path) + suffix)
            if extra.exists():
                try:
                    extra.unlink()
                except OSError:
                    pass
    if key_bytes:
        key_tmp = SECRET_KEY_PATH.with_suffix(".restore.tmp")
        key_tmp.write_bytes(key_bytes)
        os.replace(key_tmp, SECRET_KEY_PATH)
        db.reload_cipher()
    try:
        db._init_db()
    except Exception:
        pass
    if TEMPLATES_DIR.exists():
        shutil.rmtree(TEMPLATES_DIR, ignore_errors=True)
    shutil.copytree(staged_templates, TEMPLATES_DIR)
    if blobs_dir.exists():
        shutil.rmtree(blobs_dir, ignore_errors=True)
    if staged_blobs and staged_blobs.is_dir():
        shutil.copytree(staged_blobs, blobs_dir)
    _prune_pre_restore_backups()

    try:
        schedule_manager.reload_all()
    except Exception:
        pass
    try:
        hotkey_manager.reload()
    except Exception:
        pass
    try:
        broadcaster.emit("toast", {"level": "success", "message": "数据备份已恢复，请刷新页面"})
    except Exception:
        pass
    return str(safety_dir)


@router.post("/restore", dependencies=[Depends(local_only)])
async def restore_backup(file: UploadFile = File(...)):
    """Restore a previously exported backup. Rejects unsafe archives and active runs."""
    from app.core.runner import runner

    if runner.active_runs_info() or runner.queue_snapshot().get("queued_count"):
        raise HTTPException(status_code=409, detail="有正在运行或排队的任务，请先停止后再恢复备份")
    raw = await file.read()
    if len(raw) > _BACKUP_MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="备份文件过大")
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as exc:
        raise HTTPException(status_code=422, detail="备份文件不是有效的 ZIP 压缩包") from exc
    with zf:
        names = set(zf.namelist())
        if "manifest.json" not in names or "autoforge.db" not in names:
            raise HTTPException(status_code=422, detail="备份文件缺少必要内容")
        try:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        except Exception as exc:
            raise HTTPException(status_code=422, detail="备份清单格式无效") from exc
        if manifest.get("kind") != _BACKUP_KIND or int(manifest.get("schema_version") or 0) != _BACKUP_SCHEMA_VERSION:
            raise HTTPException(status_code=422, detail="不支持的备份格式或版本")
        total_size = sum(info.file_size for info in zf.infolist())
        if total_size > _BACKUP_MAX_UNCOMPRESSED_BYTES:
            raise HTTPException(status_code=413, detail="备份解压后体积过大")
        with tempfile.TemporaryDirectory(prefix="runfold-restore-") as td:
            root = Path(td)
            staged_db = root / "autoforge.db"
            staged_db.write_bytes(zf.read("autoforge.db"))
            check = sqlite3.connect(str(staged_db))
            try:
                integrity = check.execute("PRAGMA integrity_check").fetchone()[0]
                tables = {row[0] for row in check.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            except sqlite3.DatabaseError as exc:
                raise HTTPException(status_code=422, detail="备份数据库文件损坏") from exc
            finally:
                check.close()
            if integrity != "ok" or "workflows" not in tables:
                raise HTTPException(status_code=422, detail="备份数据库完整性校验失败")
            key_bytes = b""
            if ".vault.key" in names:
                key_bytes = zf.read(".vault.key").strip()
                try:
                    Fernet(key_bytes)
                except Exception as exc:
                    raise HTTPException(status_code=422, detail="备份中的加密密钥无效") from exc
            staged_pools_db: Path | None = None
            if "pools.db" in names:
                staged_pools_db = root / "pools.db"
                staged_pools_db.write_bytes(zf.read("pools.db"))
                pcheck = sqlite3.connect(str(staged_pools_db))
                try:
                    p_integrity = pcheck.execute("PRAGMA integrity_check").fetchone()[0]
                except sqlite3.DatabaseError as exc:
                    raise HTTPException(status_code=422, detail="备份数据池数据库文件损坏") from exc
                finally:
                    pcheck.close()
                if p_integrity != "ok":
                    raise HTTPException(status_code=422, detail="备份数据池完整性校验失败")
            staged_templates = root / "templates"
            staged_templates.mkdir()
            staged_blobs = root / "blobs"
            has_blobs = False
            for info in zf.infolist():
                if info.is_dir():
                    continue
                if info.filename.startswith("templates/"):
                    rel = info.filename[len("templates/"):]
                    base = staged_templates
                elif info.filename.startswith("blobs/"):
                    rel = info.filename[len("blobs/"):]
                    base = staged_blobs
                    has_blobs = True
                else:
                    continue
                parts = Path(rel).parts
                if not rel or rel.startswith("/") or ".." in parts or ":" in rel:
                    raise HTTPException(status_code=422, detail="备份中包含不安全的文件路径")
                dest = base.joinpath(*parts)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(zf.read(info))
            safety_dir = _apply_restore(
                staged_db,
                key_bytes,
                staged_templates,
                staged_pools_db=staged_pools_db,
                staged_blobs=staged_blobs if has_blobs else None,
            )
    workflow_count = len(db.list_workflows())
    return {
        "ok": True,
        "restored_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "app_version": manifest.get("app_version") or "",
        "workflow_count": workflow_count,
        "safety_backup": safety_dir,
    }
