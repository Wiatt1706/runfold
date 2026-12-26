from __future__ import annotations
import csv
import json
import fnmatch
import random
import re
import shlex
import shutil
import stat
import zipfile
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
import os
import subprocess
import time
from typing import Any, Callable, Optional
import httpx

from app.config import SCREENSHOTS_DIR
from app.core.ai_bridge import AIBridge
from app.core.approval_engine import approval_manager
from app.core.input_engine import (
    InputEngine,
    get_clipboard_image_png,
    get_clipboard_text,
    get_cursor_pos,
    inspect_clipboard,
    set_clipboard_files,
    set_clipboard_image,
    set_clipboard_text,
)
from app.core.vision_engine import VisionEngine, capture_to_file
from app.core.web_engine import WebSession
from app.core.window_engine import (
    UIAEngine,
    activate_window,
    control_window,
    fill_file_dialog,
    find_window,
    list_windows,
    resolve_coords,
    wait_window,
)
from app.database import db
from app.models import WorkflowSettings, WorkflowStep


class _MouseFacade:
    def __init__(self, inp: InputEngine, ctx_ref: Optional[Any] = None) -> None:
        self._inp = inp
        self._ctx = ctx_ref

    def pos(self) -> tuple[int, int]:
        return get_cursor_pos()

    def move(self, x: int, y: int, human_like: Optional[bool] = None, speed: Optional[float] = None) -> tuple[int, int]:
        return self._inp.move_to(x, y, human_like=human_like, speed=speed)

    def click(
        self,
        x: Optional[int] = None,
        y: Optional[int] = None,
        button: str = "left",
        clicks: int = 1,
        window_title: str = "",
        relative: bool = False,
        jitter_px: int = 0,
    ) -> tuple[int, int]:
        if x is not None and y is not None and relative and window_title:
            x, y = resolve_coords(x, y, window_title=window_title, relative_to_window=True)
        return self._inp.click(x, y, button=button, clicks=clicks, jitter_px=jitter_px)

    def click_card_offset(
        self,
        dx: int = 0,
        dy: int = 0,
        button: str = "left",
        clicks: int = 1,
        fallback_x: Optional[int] = None,
        fallback_y: Optional[int] = None,
    ) -> tuple[int, int]:
        """Click at offset `(dx, dy)` relative to the current active card inside `loop_list`!"""
        card = self._ctx.current_card if self._ctx else None
        if card and card.get("x") is not None and card.get("y") is not None:
            tx = int(card["x"]) + int(dx)
            ty = int(card["y"]) + int(dy)
            return self._inp.click(tx, ty, button=button, clicks=clicks)
        if fallback_x is not None and fallback_y is not None:
            return self._inp.click(int(fallback_x), int(fallback_y), button=button, clicks=clicks)
        raise RuntimeError("当前不在卡片循环内，无法按卡片相对偏移点击")

    def double_click(self, x: Optional[int] = None, y: Optional[int] = None) -> tuple[int, int]:
        return self._inp.click(x, y, button="left", clicks=2)

    def right_click(self, x: Optional[int] = None, y: Optional[int] = None) -> tuple[int, int]:
        return self._inp.click(x, y, button="right", clicks=1)

    def drag(self, x1: int, y1: int, x2: int, y2: int, button: str = "left", duration: float = 0.45) -> None:
        self._inp.drag(x1, y1, x2, y2, button=button, duration_sec=duration)

    def scroll(self, clicks: int = -3, x: Optional[int] = None, y: Optional[int] = None, horizontal: bool = False) -> None:
        self._inp.scroll(clicks=clicks, x=x, y=y, horizontal=horizontal)


class _KeyboardFacade:
    def __init__(self, inp: InputEngine) -> None:
        self._inp = inp

    def press(self, key: str, count: int = 1, hold_ms: int = 0) -> None:
        self._inp.key_press(key, count=count, hold_ms=hold_ms)

    def hotkey(self, keys: str | list[str]) -> None:
        self._inp.hotkey(keys)

    def down(self, key: str) -> None:
        self._inp.key_down(key)

    def up(self, key: str) -> None:
        self._inp.key_up(key)


class _InputFacade:
    def __init__(self, inp: InputEngine) -> None:
        self._inp = inp

    def type(
        self,
        text: str,
        mode: str = "unicode",
        x: Optional[int] = None,
        y: Optional[int] = None,
        clear_before: bool = False,
        press_enter: bool = False,
        char_delay_ms: int = 20,
    ) -> None:
        self._inp.smart_input(
            text=str(text),
            mode=mode,
            click_x=x,
            click_y=y,
            clear_before=clear_before,
            press_enter=press_enter,
            char_delay_ms=char_delay_ms,
        )

    def paste(self, text: str, restore_clipboard: bool = True) -> None:
        self._inp.paste_text(str(text), restore_clipboard=restore_clipboard)

    def get_clipboard(self, *, content_type: str = "text") -> Any:
        mode = (content_type or "text").strip().lower()
        if mode == "auto":
            info = inspect_clipboard()
            mode = info.get("kind", "text")
            if mode == "empty":
                return ""
        if mode == "files":
            info = inspect_clipboard()
            if info.get("kind") == "files":
                return [f["path"] for f in (info.get("files") or []) if f.get("path")]
            return []
        if mode == "image":
            png_bytes = get_clipboard_image_png()
            if not png_bytes:
                return ""
            SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
            out_path = SCREENSHOTS_DIR / f"clip_{int(time.time() * 1000)}.png"
            out_path.write_bytes(png_bytes)
            return str(out_path)
        return get_clipboard_text()

    def set_clipboard(self, text: Any = "", *, content_type: str = "text") -> bool:
        mode = (content_type or "text").strip().lower()
        if mode == "files":
            if isinstance(text, list):
                paths = [str(p).strip() for p in text if str(p).strip()]
            else:
                paths = [ln.strip() for ln in str(text or "").replace("\r\n", "\n").splitlines() if ln.strip()]
            existing = [os.path.abspath(os.path.expanduser(os.path.expandvars(p))) for p in paths]
            valid = [p for p in existing if os.path.exists(p)]
            if not valid:
                raise FileNotFoundError(f"剪贴板文件不存在: {', '.join(paths[:3]) or '(空)'}")
            return set_clipboard_files(valid)
        if mode == "image":
            return set_clipboard_image(str(text or "").strip())
        return set_clipboard_text("" if text is None else str(text))


class _WindowFacade:
    def __init__(self, ctx: Optional["ExecutionContext"] = None) -> None:
        self._ctx = ctx

    def list_windows(self) -> list[dict[str, Any]]:
        return list_windows()

    def find(self, title: str = "", process: str = "") -> Optional[dict[str, Any]]:
        return find_window(title_pattern=title, process_pattern=process)

    def activate(self, title: str = "", process: str = "", timeout: float = 5.0, maximize: bool = False) -> dict[str, Any]:
        return activate_window(title_pattern=title, process_pattern=process, timeout_sec=timeout, maximize=maximize)

    def wait(self, title: str = "", process: str = "", state: str = "appear", timeout: float = 15.0) -> Optional[dict[str, Any]]:
        return wait_window(title_pattern=title, process_pattern=process, state=state, timeout_sec=timeout)

    def control(
        self,
        action: str = "close",
        title_pattern: str = "",
        process_pattern: str = "",
        timeout_sec: float = 5.0,
        force_kill: bool = False,
    ) -> dict[str, Any]:
        return control_window(
            title_pattern=title_pattern,
            process_pattern=process_pattern,
            action=action,
            timeout_sec=timeout_sec,
            force_kill=force_kill,
        )

    def fill_file_dialog(self, file_path: str, dialog_title: str = "", timeout_sec: float = 10.0) -> dict[str, Any]:
        inp = getattr(self._ctx, "_input_engine", None) if self._ctx else None
        return fill_file_dialog(file_path=file_path, dialog_title=dialog_title, timeout_sec=timeout_sec, input_engine=inp)

    @staticmethod
    def _decode_bytes(raw: bytes | None) -> str:
        if not raw:
            return ""
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return raw.decode("gbk", errors="replace")

    def launch(
        self,
        target: str,
        args: str = "",
        *,
        use_shell: bool = False,
        cwd: str = "",
        wait_exit: bool = False,
        timeout_sec: float = 30.0,
    ) -> Any:
        target_clean = str(target or "").strip()
        if not target_clean:
            raise ValueError("启动程序/命令目标不能为空")
        args_clean = str(args or "").strip()
        work_dir = os.path.expanduser(os.path.expandvars(cwd.strip())) if str(cwd or "").strip() else None
        if work_dir and not os.path.isdir(work_dir):
            raise FileNotFoundError(f"工作目录不存在: {work_dir}")

        stdout_arg = subprocess.PIPE if wait_exit else None
        stderr_arg = subprocess.PIPE if wait_exit else None

        if use_shell:
            cmd = f'"{target_clean}" {args_clean}'.strip() if " " in target_clean and not target_clean.startswith('"') else f"{target_clean} {args_clean}".strip()
            proc = subprocess.Popen(cmd, shell=True, cwd=work_dir, stdout=stdout_arg, stderr=stderr_arg)
        else:
            # Remove outer matching quotes if user passed quoted executable path
            exe = target_clean[1:-1] if len(target_clean) >= 2 and target_clean[0] == target_clean[-1] == '"' else target_clean
            arg_tokens: list[str] = []
            if args_clean:
                raw_tokens = shlex.split(args_clean, posix=(os.name != "nt"))
                for tok in raw_tokens:
                    if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ('"', "'"):
                        tok = tok[1:-1]
                    arg_tokens.append(tok)
            try:
                proc = subprocess.Popen([exe, *arg_tokens], shell=False, cwd=work_dir, stdout=stdout_arg, stderr=stderr_arg)
            except OSError as exc:
                if (
                    not arg_tokens
                    and not wait_exit
                    and os.name == "nt"
                    and getattr(exc, "winerror", None) in (193, 216)
                    and os.path.exists(exe)
                ):
                    os.startfile(exe)  # type: ignore[attr-defined]
                    return 0
                raise

        if not wait_exit:
            return proc.pid

        deadline = time.monotonic() + max(0.2, float(timeout_sec or 30.0))
        while proc.poll() is None:
            if self._ctx:
                self._ctx.check_stop()
            if time.monotonic() >= deadline:
                proc.kill()
                proc.communicate(timeout=3)
                raise TimeoutError(f"等待进程退出超时（{timeout_sec}s）")
            time.sleep(0.1)
        out_b, err_b = proc.communicate()
        return {
            "pid": proc.pid,
            "returncode": proc.returncode,
            "stdout": self._decode_bytes(out_b),
            "stderr": self._decode_bytes(err_b),
        }


class _FileFacade:
    """Safe local filesystem, CSV/JSON document, ZIP archive & download-arrival watcher (`ctx.files`)."""

    _TEMP_SUFFIXES = (".crdownload", ".part", ".tmp", ".download")

    def __init__(self, ctx: "ExecutionContext") -> None:
        self._ctx = ctx

    @staticmethod
    def _norm(path: str) -> str:
        raw = str(path or "").strip()
        if not raw:
            raise ValueError("文件路径不能为空")
        return os.path.abspath(os.path.expanduser(os.path.expandvars(raw)))

    @staticmethod
    def _is_dangerous_delete_target(abs_path: str) -> bool:
        p = Path(abs_path).resolve()
        if p == p.parent:
            return True
        home = Path.home().resolve()
        if p == home:
            return True
        return False

    def sheets(self, path: str) -> list[str]:
        from app.core.xlsx_engine import list_xlsx_sheets
        abs_p = self._norm(path)
        return list_xlsx_sheets(abs_p)

    def read(
        self,
        path: str,
        *,
        encoding: str = "utf-8",
        parse_format: str = "raw",
        sheet: str = "",
        header_row: bool = True,
    ) -> Any:
        abs_p = self._norm(path)
        if not os.path.isfile(abs_p):
            raise FileNotFoundError(f"文件不存在: {abs_p}")
        fmt = (parse_format or "raw").strip().lower()
        if fmt == "xlsx" or (fmt == "auto" and abs_p.lower().endswith(".xlsx")):
            from app.core.xlsx_engine import read_xlsx
            return read_xlsx(abs_p, sheet=sheet or 0, header_row=header_row)
        encodings = [encoding or "utf-8"]
        for fb in ("utf-8-sig", "gbk"):
            if fb.lower() != encodings[0].lower():
                encodings.append(fb)
        text = ""
        last_err: Optional[Exception] = None
        for enc in encodings:
            try:
                text = Path(abs_p).read_text(encoding=enc)
                last_err = None
                break
            except UnicodeDecodeError as exc:
                last_err = exc
        if last_err is not None:
            text = Path(abs_p).read_text(encoding=encodings[0], errors="replace")

        if fmt == "json":
            return json.loads(text)
        if fmt == "csv":
            if text.startswith("\ufeff"):
                text = text[1:]
            reader = csv.DictReader(text.splitlines())
            return [dict(row) for row in reader]
        if fmt == "lines":
            return [ln.strip() for ln in text.replace("\r\n", "\n").splitlines() if ln.strip()]
        return text

    def write(
        self,
        path: str,
        content: Any = "",
        *,
        encoding: str = "utf-8",
        parse_format: str = "raw",
        append: bool = False,
        sheet: str = "",
    ) -> str:
        abs_p = self._norm(path)
        Path(abs_p).parent.mkdir(parents=True, exist_ok=True)
        fmt = (parse_format or "raw").strip().lower()
        if fmt == "xlsx" or (fmt == "auto" and abs_p.lower().endswith(".xlsx")):
            from app.core.xlsx_engine import write_xlsx
            payload = content
            if isinstance(content, str):
                s = content.strip()
                if s.startswith(("[", "{")):
                    try:
                        payload = json.loads(s)
                    except Exception:
                        payload = content
            return write_xlsx(abs_p, payload, sheet_name=sheet or "Sheet1", append=append)
        if fmt == "json":
            payload = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, indent=2)
            with open(abs_p, "a" if append else "w", encoding=encoding or "utf-8", newline="") as f:
                f.write(payload)
            return abs_p
        if fmt == "csv" and isinstance(content, list) and (not content or isinstance(content[0], dict)):
            csv_enc = "utf-8-sig" if (encoding or "").lower() in ("", "utf-8") else encoding
            rows = [r for r in content if isinstance(r, dict)]
            fieldnames: list[str] = []
            for r in rows:
                for k in r.keys():
                    sk = str(k)
                    if sk not in fieldnames:
                        fieldnames.append(sk)
            file_exists = os.path.isfile(abs_p) and os.path.getsize(abs_p) > 0
            with open(abs_p, "a" if append else "w", encoding=csv_enc, newline="") as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                if not (append and file_exists) and fieldnames:
                    writer.writeheader()
                for r in rows:
                    writer.writerow({k: "" if v is None else v for k, v in r.items()})
            return abs_p
        text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
        with open(abs_p, "a" if append else "w", encoding=encoding or "utf-8") as f:
            f.write(text)
        return abs_p

    def copy(self, src: str, dst: str) -> str:
        src_p = self._norm(src)
        dst_p = self._norm(dst)
        if not os.path.exists(src_p):
            raise FileNotFoundError(f"源路径不存在: {src_p}")
        Path(dst_p).parent.mkdir(parents=True, exist_ok=True)
        if os.path.isdir(src_p):
            shutil.copytree(src_p, dst_p, dirs_exist_ok=True)
        else:
            if os.path.isdir(dst_p):
                dst_p = os.path.join(dst_p, os.path.basename(src_p))
            shutil.copy2(src_p, dst_p)
        return dst_p

    def move(self, src: str, dst: str) -> str:
        src_p = self._norm(src)
        dst_p = self._norm(dst)
        if not os.path.exists(src_p):
            raise FileNotFoundError(f"源路径不存在: {src_p}")
        Path(dst_p).parent.mkdir(parents=True, exist_ok=True)
        moved = shutil.move(src_p, dst_p)
        return os.path.abspath(str(moved))

    def delete(self, path: str) -> bool:
        abs_p = self._norm(path)
        if self._is_dangerous_delete_target(abs_p):
            raise ValueError(f"安全拦截：禁止删除根目录或用户主目录 {abs_p}")
        if not os.path.lexists(abs_p):
            return False
        if os.path.isdir(abs_p) and not os.path.islink(abs_p):
            shutil.rmtree(abs_p)
        else:
            Path(abs_p).unlink(missing_ok=True)
        return True

    def mkdir(self, path: str) -> str:
        abs_p = self._norm(path)
        Path(abs_p).mkdir(parents=True, exist_ok=True)
        return abs_p

    def zip_archive(self, src: str, dst_zip: str) -> str:
        src_p = self._norm(src)
        if not os.path.exists(src_p):
            raise FileNotFoundError(f"待压缩路径不存在: {src_p}")
        out_zip = self._norm(dst_zip)
        if not out_zip.lower().endswith(".zip"):
            out_zip += ".zip"
        Path(out_zip).parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            if os.path.isfile(src_p):
                zf.write(src_p, arcname=os.path.basename(src_p))
            else:
                base = Path(src_p)
                for root_dir, _, files in os.walk(src_p):
                    for fn in files:
                        fp = Path(root_dir) / fn
                        zf.write(fp, arcname=str(fp.relative_to(base)))
        return out_zip

    def unzip_archive(self, zip_path: str, dst_dir: str) -> str:
        zp = self._norm(zip_path)
        if not os.path.isfile(zp):
            raise FileNotFoundError(f"压缩包不存在: {zp}")
        out_dir = self._norm(dst_dir)
        out_root = Path(out_dir).resolve()
        out_root.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zp, "r") as zf:
            for info in zf.infolist():
                target = (out_root / info.filename).resolve()
                if not str(target).startswith(str(out_root) + os.sep) and target != out_root:
                    raise ValueError(f"压缩包存在非法穿越路径，已拒绝解压: {info.filename}")
            zf.extractall(out_root)
        return str(out_root)

    def wait_new_file(self, directory: str, pattern: str = "*", timeout_sec: float = 30.0) -> str:
        dir_p = self._norm(directory)
        if not os.path.isdir(dir_p):
            raise FileNotFoundError(f"监听目录不存在: {dir_p}")
        pat = (pattern or "*").strip() or "*"

        def _snapshot() -> dict[str, int]:
            snap: dict[str, int] = {}
            try:
                with os.scandir(dir_p) as it:
                    for entry in it:
                        if not entry.is_file(follow_symlinks=False):
                            continue
                        try:
                            snap[entry.name] = entry.stat(follow_symlinks=False).st_mtime_ns
                        except OSError:
                            continue
            except OSError:
                pass
            return snap

        baseline = _snapshot()
        deadline = time.monotonic() + max(0.3, float(timeout_sec or 30.0))
        while time.monotonic() < deadline:
            self._ctx.check_stop()
            cur = _snapshot()
            candidates: list[tuple[int, str]] = []
            for name, mtime_ns in cur.items():
                if name.lower().endswith(self._TEMP_SUFFIXES):
                    continue
                if not fnmatch.fnmatch(name, pat):
                    continue
                if name not in baseline or mtime_ns > baseline[name]:
                    candidates.append((mtime_ns, os.path.join(dir_p, name)))
            if candidates:
                candidates.sort(reverse=True)
                fpath = candidates[0][1]
                try:
                    size1 = os.path.getsize(fpath)
                    self._ctx.sleep(0.25)
                    size2 = os.path.getsize(fpath)
                    if size1 == size2 and size2 >= 0:
                        with open(fpath, "rb") as _probe:
                            _probe.read(1)
                        return fpath
                except OSError:
                    pass
            self._ctx.sleep(0.25)
        raise TimeoutError(f"等待目录「{dir_p}」出现匹配「{pat}」的新文件超时（{timeout_sec}s）")

    def op(
        self,
        op: str,
        path: str = "",
        target_path: str = "",
        content: Any = "",
        *,
        encoding: str = "utf-8",
        parse_format: str = "raw",
        append: bool = False,
        pattern: str = "*",
        timeout_sec: float = 30.0,
        sheet: str = "",
        header_row: bool = True,
    ) -> Any:
        kind = (op or "read_text").strip().lower()
        if kind == "read_text":
            return self.read(path, encoding=encoding, parse_format=parse_format, sheet=sheet, header_row=header_row)
        if kind == "write_text":
            return self.write(path, content, encoding=encoding, parse_format=parse_format, append=append, sheet=sheet)
        if kind == "copy":
            return self.copy(path, target_path)
        if kind == "move":
            return self.move(path, target_path)
        if kind == "delete":
            return self.delete(path)
        if kind == "mkdir":
            return self.mkdir(path)
        if kind == "zip":
            return self.zip_archive(path, target_path)
        if kind == "unzip":
            return self.unzip_archive(path, target_path)
        if kind == "wait_new_file":
            return self.wait_new_file(path, pattern=pattern, timeout_sec=timeout_sec)
        raise ValueError(f"不支持的文件操作类型: {op}")


class _OCRFacade:
    def __init__(self, vision: VisionEngine) -> None:
        self._v = vision

    def scan_screen(self, region: Optional[dict[str, int]] = None, window_title: str = "", min_conf: float = 0.45) -> list[dict[str, Any]]:
        return self._v.scan_ocr(region=region, window_title=window_title, min_confidence=min_conf)

    def read(self, region: Optional[dict[str, int]] = None, window_title: str = "") -> str:
        return self._v.read_text(region=region, window_title=window_title)

    def find(self, text: str, timeout: float = 6.0, region: Optional[dict[str, int]] = None, window_title: str = "", exact: bool = False, regex: bool = False) -> Optional[dict[str, Any]]:
        return self._v.find_text(query=text, timeout_sec=timeout, region=region, window_title=window_title, exact=exact, use_regex=regex)

    def click_text(self, text: str, timeout: float = 8.0, region: Optional[dict[str, int]] = None, window_title: str = "", exact: bool = False, offset_x: int = 0, offset_y: int = 0) -> dict[str, Any]:
        return self._v.click_text(query=text, timeout_sec=timeout, region=region, window_title=window_title, exact=exact, offset_x=offset_x, offset_y=offset_y)


class _HTTPFacade:
    def __init__(self, ctx: "ExecutionContext") -> None:
        self._ctx = ctx

    def request(
        self,
        method: str,
        url: str,
        headers: Optional[dict[str, str]] = None,
        params: Optional[dict[str, Any]] = None,
        json_body: Any = None,
        timeout: float = 20.0,
    ) -> dict[str, Any]:
        with httpx.Client(timeout=timeout) as client:
            resp = client.request(method.upper(), url, headers=headers, params=params, json=json_body)
            try:
                body: Any = resp.json()
            except Exception:
                body = resp.text
            if not resp.is_success:
                self._ctx.pool.require_review()
            return {"status": resp.status_code, "ok": resp.is_success, "data": body, "headers": dict(resp.headers)}

    def get(self, url: str, **kwargs: Any) -> dict[str, Any]:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, json_body: Any = None, **kwargs: Any) -> dict[str, Any]:
        return self.request("POST", url, json_body=json_body, **kwargs)


@dataclass(eq=False, repr=False)
class _RowClaim:
    row_id: str
    token: str
    review: bool = False


class _PoolFacade:
    """Consumable / Cycle Data Pool & Multidimensional Table API for scripts (`ctx.pool.pop('accounts')`)."""

    def __init__(self, run_id: str) -> None:
        self._run_id = run_id

        # Each entry is scoped to one iteration, never to the process or the whole run.
        self._rows: list[dict[str, dict]] = []
        self._closed = False
        self._claims: list[_RowClaim] = []
        self.claim_count = 0
        self.review_count = 0

    @property
    def has_claim(self) -> bool:
        return bool(self._claims)

    def require_review(self) -> None:
        # An ignored failure inside a nested loop also affects the outer row.
        for claim in self._claims:
            claim.review = True

    @contextmanager
    def acquire(self, name: str, *, reliable: bool, view_id: str, step_id: str = "",
                check_stop: Optional[Callable[[], None]] = None,
                exclude_ids: Optional[set[str]] = None):
        """Share the dispatch boundary between visual loops and Python generators."""
        if self._closed:
            raise RuntimeError("运行已结束，不能继续领取数据")
        if not isinstance(reliable, bool):
            raise ValueError("reliable_consume 只能为布尔值")
        if not reliable:
            item = db.pop_pool_item(name, run_id=self._run_id, view_id=view_id, exclude_ids=exclude_ids)
            if item is not None and exclude_ids is not None and item.get("mode") == "cycle":
                exclude_ids.add(item["id"])
            yield item
            return
        item = db.claim_pool_item(name, self._run_id, view_id=view_id, step_id=step_id)
        if item is None:
            yield None
            return
        # The capability must never enter row snapshots, step results or variables.
        claim = _RowClaim(item["id"], item.pop("claim_token"))
        self._claims.append(claim)
        self.claim_count += 1
        outcome = "available"
        try:
            if check_stop:
                check_stop()
            db.start_pool_claim(claim.token)
            outcome = "review"
            yield item
            if check_stop:
                check_stop()
            if not claim.review:
                outcome = "consumed"
        finally:
            # A script can hold a suspended iterator past the end of its run.
            if claim in self._claims:
                db.finish_pool_claim(claim.token, outcome)
                self._claims.remove(claim)
                if outcome == "review":
                    self.review_count += 1
                    self.require_review()

    def close_claims(self) -> None:
        self._closed = True
        # Suspended generators may still own their stack frames and pop them on close.
        for rows in self._rows:
            rows.clear()
        if self._claims:
            recovered = db.recover_pool_claims(run_id=self._run_id)
            self.review_count += recovered["review"]
            self._claims.clear()

    def _remember(self, name: str, item: dict) -> None:
        if self._rows:
            snapshot = deepcopy(item)
            for key in (name, item.get("pool_id"), item.get("pool_name")):
                if key:
                    self._rows[-1][key] = snapshot

    def current_row_id(self, pool_name: str = "") -> str:
        """Return the active row ID for `pool_name` (or the innermost active pool row) in this iteration."""
        for rows in reversed(self._rows):
            if pool_name and pool_name in rows:
                return str(rows[pool_name].get("id") or "")
            if not pool_name and rows:
                first = next(iter(rows.values()))
                return str(first.get("id") or "")
        return ""

    @contextmanager
    def iteration(self, name: str = "", item: Optional[dict] = None):
        self._rows.append({})
        try:
            if item:
                self._remember(name, item)
            yield
        finally:
            self._rows.pop()

    def read_item(
        self,
        pool_name: str,
        *,
        fresh: bool = False,
        view_id: str = "",
        row_id: str = "",
    ) -> Optional[dict]:
        if self._closed:
            raise RuntimeError("运行已结束，不能继续取用数据")
        if not fresh and not row_id:
            for rows in reversed(self._rows):
                if pool_name in rows:
                    cached = rows[pool_name]
                    if cached.get("mode") == "consume_once":
                        return {**deepcopy(cached), "reused": True}
        item = db.pop_pool_item(pool_name, run_id=self._run_id, view_id=view_id, row_id=row_id)
        if item and not fresh:
            self._remember(pool_name, item)
        return item

    def pop(
        self,
        pool_name: str,
        default: Any = None,
        *,
        fresh: bool = False,
        view_id: str = "",
        row_id: str = "",
    ) -> Any:
        res = self.read_item(pool_name, fresh=fresh, view_id=view_id, row_id=row_id)
        return res["value"] if res else default

    def push(self, pool_name: str, item: Any) -> dict[str, Any]:
        items = item if isinstance(item, list) else [item]
        return db.push_pool_items(pool_name, items)

    def update(
        self,
        pool_name: str,
        cells: Optional[dict[str, Any]] = None,
        *,
        row_id: str = "",
        status: str = "",
        last_error: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        target_row_id = row_id or self.current_row_id(pool_name)
        if not target_row_id:
            raise ValueError(f"未找到数据表「{pool_name or '当前循环'}」对应的记录行 ID")
        if not pool_name:
            pool_name = next((item["pool_id"] for rows in reversed(self._rows)
                              for item in rows.values() if item.get("id") == target_row_id), "")
        claim = next((c for c in reversed(self._claims) if c.row_id == target_row_id), None)
        return db.patch_pool_row(
            pool_name,
            target_row_id,
            cells=cells,
            status=status or None,
            last_error=last_error,
            **({"claim_token": claim.token} if claim else {}),
        )

    def find(
        self,
        pool_name: str,
        field_key: str,
        value: Any = None,
        *,
        op: str = "eq",
        status: str = "",
    ) -> Any:
        rows = db.find_pool_rows(pool_name, field_ident=field_key, op=op, value=value, status=status, limit=1)
        if not rows:
            return None
        return rows[0].get("runtime_value", rows[0].get("value"))

    def remaining(self, pool_name: str) -> int:
        p = db.get_pool(pool_name, include_items=False)
        return int(p["available_count"]) if p else 0


class _ApprovalFacade:
    """Human-in-the-loop Mobile/Desktop approval & captcha helper (`ctx.approval.request(...)`)."""

    def __init__(self, run_id: str, workflow_id: str, workflow_name: str, web_session: WebSession, stop_checker: Callable[[], None],
                 ctx: Optional["ExecutionContext"] = None) -> None:
        self._ctx = ctx
        self._run_id = run_id
        self._workflow_id = workflow_id
        self._workflow_name = workflow_name
        self._web = web_session
        self._stop_checker = stop_checker

    def request(
        self,
        title: str,
        prompt: str = "",
        approval_type: str = "text_input",
        capture_mode: str = "full_screen",
        window_title: str = "",
        web_selector: str = "",
        image_file: str = "",
        region: Optional[dict[str, int]] = None,
        options: Optional[list[str]] = None,
        timeout_sec: int = 300,
        *,
        allow_takeover: bool = False,
        takeover_plan: Optional[dict[str, Any]] = None,
        settings: Optional[WorkflowSettings] = None,
        notify_webhook: str = "",
        step_id: str = "",
        step_name: str = "",
    ) -> dict[str, Any]:
        import importlib
        runner = importlib.import_module("app.core.runner").runner

        handle = runner._get(self._run_id) if self._run_id else None
        takeover = bool(handle and (approval_type == "remote_takeover" or allow_takeover))
        if handle:
            self._stop_checker()
            step_id = step_id or handle.current_step_id
            step_name = step_name or handle.current_step_name
            previous_state = handle.step_states.get(step_id)
            previous_reason = handle.paused_reason

        ticket: dict[str, Any] = {}

        def bind_ticket(record: dict[str, Any]) -> None:
            if not handle or handle.stop_event.is_set():
                return
            ticket.update({
                "id": record["id"], "title": record.get("title", ""),
                "prompt": record.get("prompt", ""), "approval_type": approval_type,
                "resume": review.plan.resume if review else "manual", "connected": False,
            })
            handle.approval_takeover = ticket
            handle.refresh_hud(detail="正在电脑上处理" if ticket.get("local") else f"等待手机处理 · {record.get('title') or step_name}")

        review = None
        if approval_type == "remote_takeover" and takeover_plan is not None:
            from app.core.takeover import TakeoverPlan, TakeoverReview
            from app.core.run_context import StopRequestedError

            if not handle:
                raise StopRequestedError("请通过流程运行器启动手机接管")
            try:
                plan = TakeoverPlan.model_validate(takeover_plan)
            except ValueError as exc:
                raise StopRequestedError("手机接管配置无效，请检查场景与完成条件") from exc
            review = TakeoverReview(
                plan, self._ctx, settings.interruption_rules if settings else [],
                settings.web_stop_text if settings else "",
                release=lambda: runner.finish_takeover(handle),
                restore=lambda: bind_ticket(ticket),
                local=lambda: bool(ticket.get("local")),
            )

        try:
            if handle:
                handle.paused_reason = "approval"
                if step_id:
                    handle.step_states[step_id] = {"status": "waiting_approval"}
                handle.refresh_hud(detail=title or step_name)
            result = approval_manager.request_approval(
                run_id=self._run_id,
                workflow_id=self._workflow_id,
                workflow_name=self._workflow_name,
                title=title,
                prompt=prompt,
                approval_type=approval_type,
                options=options,
                capture_mode=capture_mode,
                window_title=window_title,
                region=region,
                web_selector=web_selector,
                image_file=image_file,
                web_session=self._web,
                step_id=step_id,
                step_name=step_name,
                timeout_sec=timeout_sec,
                notify_webhook=notify_webhook,
                stop_checker=self._stop_checker,
                on_created=bind_ticket if takeover else None,
                takeover_active=(lambda: runner.is_remote_connected_for(self._run_id)) if takeover else None,
                review=review,
            )
            if self._ctx and result.get("approved") is False:
                self._ctx.pool.require_review()
            return result
        except TimeoutError as exc:
            if review:
                raise StopRequestedError(str(exc)) from exc
            raise
        finally:
            if handle:
                if takeover:
                    handle.approval_takeover = None
                    runner.disconnect_remote_for(self._run_id)
                if handle.human_guard:
                    handle.human_guard.arm_grace(0.75)
                if handle.paused_reason == "approval":
                    handle.paused_reason = previous_reason
                if step_id:
                    if previous_state is None:
                        handle.step_states.pop(step_id, None)
                    else:
                        handle.step_states[step_id] = previous_state
                handle.refresh_hud()


class _AIFacade:
    """Facade over AIBridge exposing single-turn LLM/Vision and bounded autonomous `ctx.ai.agent(...)`."""

    def __init__(self, bridge: AIBridge, ctx_ref: "ExecutionContext") -> None:
        self._bridge = bridge
        self._ctx = ctx_ref

    def ask(self, *args: Any, **kwargs: Any) -> Any:
        return self._bridge.ask(*args, **kwargs)

    def see(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return self._bridge.see(*args, **kwargs)

    def chat_with_tools(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return self._bridge.chat_with_tools(*args, **kwargs)

    def run_tool_loop(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return self._bridge.run_tool_loop(*args, **kwargs)

    def agent(
        self,
        goal: str,
        *,
        success_criteria: str = "",
        scope: str = "auto",
        max_steps: int = 12,
        stagnation_limit: int = 3,
        allow_human_fallback: bool = True,
        allow_pool_access: bool = True,
        use_skill_cache: bool = True,
        fail_if_unsuccessful: bool = False,
        vision_mode: str = "always",
        model: str = "",
        window_title: str = "",
    ) -> dict[str, Any]:
        from app.core.ai_agent import run_bounded_agent
        from app.core.run_context import AgentStepError
        import importlib
        runner = importlib.import_module("app.core.runner").runner

        handle = runner._get(self._ctx.run_id) if self._ctx.run_id else None
        namespace = self._ctx._workflow_id or self._ctx.run_id
        if getattr(handle, "version_id", ""):
            namespace = f"{handle.version_id}:{namespace}"
        result = run_bounded_agent(
            self._ctx,
            goal=goal,
            cache_namespace=f"sdk:{namespace}:{handle.current_step_id if handle else ''}",
            success_criteria=success_criteria,
            scope=scope,
            max_steps=max_steps,
            stagnation_limit=stagnation_limit,
            allow_human_fallback=allow_human_fallback,
            allow_pool_access=allow_pool_access,
            use_skill_cache=use_skill_cache,
            vision_mode=vision_mode,
            model=model,
            window_title=window_title,
            log_fn=self._ctx._log_fn,
            reserve_web_action=self._ctx._reserve_web_action,
        )
        if result.get("needs_review") or not result.get("success"):
            self._ctx.pool.require_review()
        if fail_if_unsuccessful and not result.get("success"):
            raise AgentStepError(result)
        return result


class ExecutionContext:
    """The unified `ctx` SDK injected into all Python dynamic scripts and embedded code steps."""

    def __init__(
        self,
        run_id: str,
        variables: dict[str, Any],
        secrets_map: dict[str, str],
        input_engine: InputEngine,
        vision_engine: VisionEngine,
        uia_engine: UIAEngine,
        web_session: WebSession,
        ai_bridge: AIBridge,
        log_fn: Callable[[str, str], None],
        stop_checker: Callable[[], None],
        call_workflow_fn: Optional[Callable[..., dict[str, Any]]] = None,
        workflow_id: str = "",
        workflow_name: str = "",
        card_stack: Optional[list[dict[str, Any]]] = None,
        last_window_title: str = "",
        call_stack: Optional[list[str]] = None,
        global_vars: Optional[dict[str, Any]] = None,
        reserve_web_action: Callable[[], None] | None = None,
    ) -> None:
        self.run_id = run_id
        self._workflow_id = workflow_id
        self._reserve_web_action = reserve_web_action
        self.vars = variables
        self.secrets = secrets_map
        self.env = dict(os.environ)
        # 全局变量 / 密钥始终跨流程可见（与父流程局部变量无关）
        self.globals: dict[str, Any] = dict(global_vars or {})

        self._input_engine = input_engine
        self._card_stack: list[dict[str, Any]] = card_stack if card_stack is not None else []
        self._last_window_title: str = last_window_title
        self._call_stack: list[str] = list(call_stack) if call_stack is not None else ([workflow_id] if workflow_id else [])
        self.mouse = _MouseFacade(input_engine, ctx_ref=self)
        self.keyboard = _KeyboardFacade(input_engine)
        self.input = _InputFacade(input_engine)
        self.window = _WindowFacade(ctx=self)
        self.files = _FileFacade(self)
        self.uia = uia_engine
        self.vision = vision_engine
        self.ocr = _OCRFacade(vision_engine)
        self.web = web_session
        self.ai = _AIFacade(ai_bridge, self)
        self.http = _HTTPFacade(self)
        self.pool = _PoolFacade(run_id)
        self.approval = _ApprovalFacade(run_id, workflow_id, workflow_name, web_session, stop_checker, self)

        self._log_fn = log_fn
        self._stop_checker = stop_checker
        self._call_workflow_fn = call_workflow_fn
        self._previous_entries: dict[str, int] = {}

    def find_file(self, directory: str, pattern: str, recursive: bool = True,
                  mode: str = "unique", open_result: bool = False, timeout_sec: float = 30) -> str | list[str]:
        """Search an explicit local directory, without following junctions or links."""
        root = os.path.expanduser(os.path.expandvars(directory.strip()))
        pattern = pattern.strip()
        if not os.path.isabs(root) or (os.name == "nt" and not os.path.splitdrive(root)[0]) or not os.path.isdir(root):
            raise ValueError("请填写存在的绝对目录路径")
        if not pattern or any(ch in pattern for ch in "/\\:"):
            raise ValueError("请填写文件名或通配符，目录请单独设置")
        if mode not in ("unique", "newest", "all") or (open_result and mode == "all"):
            raise ValueError("打开文件时请选择唯一匹配或最新文件")
        deadline = time.monotonic() + max(0.1, timeout_sec)
        pending = [root]
        matches: list[str] = []
        newest = -1
        skipped = 0

        def check() -> None:
            self.check_stop()
            if time.monotonic() >= deadline:
                raise TimeoutError("文件检索超时，请缩小搜索目录或增加超时时间")

        while pending:
            check()
            folder = pending.pop()
            try:
                with os.scandir(folder) as entries:
                    for i, entry in enumerate(entries):
                        if i % 64 == 0:
                            check()
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if recursive and not (getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
                                                  & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                                pending.append(entry.path)
                            continue
                        if not fnmatch.fnmatch(entry.name, pattern) or not entry.is_file(follow_symlinks=False):
                            continue
                        if mode == "newest":
                            stamp = entry.stat(follow_symlinks=False).st_mtime_ns
                            if not matches or stamp > newest or (stamp == newest and entry.path < matches[0]):
                                newest = stamp
                                matches = [entry.path]
                        else:
                            matches.append(entry.path)
                            if mode == "unique" and len(matches) > 1:
                                raise ValueError("匹配到多个文件，未打开。请缩小范围或选择最新文件")
                            if len(matches) > 500:
                                raise ValueError("匹配超过 500 个文件，请缩小检索范围")
            except (PermissionError, FileNotFoundError):
                skipped += 1
        check()
        if skipped:
            self.log(f"检索时跳过 {skipped} 个无法读取或已移动的目录", "warn")
        if not matches:
            raise FileNotFoundError(f"未找到匹配文件 {pattern}")
        if mode == "all":
            return sorted(matches, key=str.casefold)
        if open_result:
            os.startfile(matches[0])
        return matches[0]

    def choose_entry(self, entries: list[Optional[str]], key: str, avoid_repeat: bool = True,
                     save_to: str = "entry") -> int:
        indices = [i for i, name in enumerate(entries, 1) if name is not None]
        if not indices:
            raise ValueError("随机入口中没有已启用的候选步骤")
        previous = self._previous_entries.get(key)
        if avoid_repeat and len(indices) > 1 and previous in indices:
            indices.remove(previous)
        index = random.choice(indices)
        self._previous_entries[key] = index
        if save_to:
            self.vars[save_to] = {"index": index, "name": entries[index - 1]}
        return index

    @contextmanager
    def step_group(self):
        """A sequential group is a single candidate inside a random choice."""
        yield

    def log(self, message: Any, level: str = "info") -> None:
        self._log_fn(str(message), level)

    def check_stop(self) -> None:
        self._stop_checker()

    def wait_ready(self, **options: Any) -> dict[str, Any]:
        """Use the same readiness checks in a Python step and in the visual editor."""
        import importlib
        runner = importlib.import_module("app.core.runner").runner
        from app.models import WorkflowSettings
        step = WorkflowStep(type="wait", params={**options, "smart_wait": True})
        return runner._execute_step_core(step, self, WorkflowSettings(), None, 0)

    def sleep(self, seconds: float) -> None:
        end = time.perf_counter() + max(0.0, float(seconds))
        while True:
            self._stop_checker()
            rem = end - time.perf_counter()
            if rem <= 0:
                break
            time.sleep(min(0.05, rem))

    def screenshot(self, filename: Optional[str] = None, region: Optional[dict[str, int]] = None, window_title: str = "") -> dict[str, Any]:
        return capture_to_file(filename=filename, region=region, window_title=window_title)

    @property
    def current_card(self) -> Optional[dict[str, Any]]:
        return self._card_stack[-1] if self._card_stack else None

    def resolve_var_path(self, path: str) -> Any:
        """Resolve dotted variable path like `row.keyword`, `card_text`, or `{{row.price}}`."""
        key = str(path or "").strip()
        if key.startswith("{{") and key.endswith("}}"):
            key = key[2:-2].strip()
        if not key:
            return ""
        if key in self.vars:
            return self.vars[key]
        parts = key.split(".")
        cur: Any = self.vars
        for part in parts:
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            elif isinstance(cur, list) and part.isdigit() and 0 <= int(part) < len(cur):
                cur = cur[int(part)]
            else:
                return ""
        return cur

    def check_var(self, var_name: str, op: str = "contains", target: Any = "") -> bool:
        """Unified zero-code variable condition evaluator (identical in Steps Flow & Python Code)."""
        import re as _re

        val = self.resolve_var_path(var_name)
        sval = "" if val is None else str(val)
        stgt = "" if target is None else str(target)
        o = (op or "contains").strip().lower()

        if o == "not_empty":
            return bool(sval.strip())
        if o == "is_empty":
            return not bool(sval.strip())
        if o == "contains":
            return stgt in sval
        if o == "not_contains":
            return stgt not in sval
        if o == "contains_any":
            kws = [k.strip() for k in stgt.replace("，", ",").split(",") if k.strip()]
            return any(k in sval for k in kws)
        if o == "not_contains_any":
            kws = [k.strip() for k in stgt.replace("，", ",").split(",") if k.strip()]
            return not any(k in sval for k in kws)
        if o == "equals":
            return sval.strip() == stgt.strip()
        if o == "not_equals":
            return sval.strip() != stgt.strip()
        if o == "regex":
            try:
                return bool(_re.search(stgt, sval, _re.IGNORECASE))
            except Exception:
                return False
        if o in ("gt", "gte", "lt", "lte"):
            def _to_num(x: str) -> Optional[float]:
                m = _re.search(r"[-+]?\d+(?:\.\d+)?", x.replace(",", ""))
                return float(m.group(0)) if m else None

            n1, n2 = _to_num(sval), _to_num(stgt)
            if n1 is None or n2 is None:
                return False
            if o == "gt":
                return n1 > n2
            if o == "gte":
                return n1 >= n2
            if o == "lt":
                return n1 < n2
            return n1 <= n2
        return bool(val)

    def check_screen_text(
        self,
        query: str,
        match_mode: str = "exists",
        region: Optional[dict[str, int]] = None,
        current_card: bool = False,
        window_title: str = "",
        exact: bool = False,
    ) -> bool:
        """Live OCR text presence check (optionally scoped to the active loop card's bounding box!)."""
        eff_region = region
        if current_card and self.current_card and self.current_card.get("region"):
            eff_region = self.current_card["region"]
        txt = self.vision.read_text(region=eff_region, window_title="" if eff_region else window_title, clean_mode="single_line")
        kws = [k.strip() for k in str(query or "").replace("，", ",").split(",") if k.strip()]
        if not kws:
            matched = bool(txt.strip())
        elif exact:
            matched = any(txt.strip().lower() == k.lower() for k in kws)
        else:
            matched = any(k.lower() in txt.lower() for k in kws)
        return (not matched) if match_mode == "not_exists" else matched

    def check_image(
        self,
        template: str,
        confidence: float = 0.82,
        match_mode: str = "exists",
        region: Optional[dict[str, int]] = None,
        current_card: bool = False,
        window_title: str = "",
    ) -> bool:
        """Live OpenCV template check (optionally scoped to the active loop card's bounding box!)."""
        eff_region = region
        if current_card and self.current_card and self.current_card.get("region"):
            eff_region = self.current_card["region"]
        found = bool(
            self.vision.find_image(
                template=template,
                confidence=confidence,
                region=eff_region,
                window_title="" if eff_region else window_title,
                find_all=False,
            )
        )
        return (not found) if match_mode == "not_exists" else found

    def check_web(
        self,
        selector: str,
        match_mode: str = "exists",
        target: str = "",
        within_current_card: bool = False,
        wait_ms: int = 0,
    ) -> bool:
        """
        Live CDP DOM check (optionally scoped inside the active web card, with optional bounded `wait_ms` poll).
        Supports `match_mode`:
          - `visible` / `not_visible`: checks real rendered visibility (width/height > 0, not display:none/hidden)
          - `exists` / `not_exists`: checks DOM attachment count
          - `text_contains` / `text_not_contains`: checks inner_text (preferring visible matched node)
        """
        sel = str(selector or "").strip()
        if not sel:
            return False
        mm = str(match_mode or "exists").strip().lower()
        budget_s = max(0.0, min(30.0, int(wait_ms or 0) / 1000.0))
        deadline = time.monotonic() + budget_s

        def _probe_once() -> bool:
            try:
                page = self.web._ensure_page()
                card = self.current_card if within_current_card else None
                p_sel = str(card.get("selector", "")).strip() if card else ""
                p_idx = card.get("index") if card else None
                p_uid = str(card.get("uid", "")).strip() if card else ""

                if within_current_card and card and (p_uid or (p_sel and p_idx is not None)):
                    locs = [
                        self.web._locator_all(
                            page, sel, parent_selector=p_sel, parent_index=p_idx, parent_uid=p_uid
                        )
                    ]
                else:
                    main, frames = self.web._scopes_for(page, sel)
                    locs = [main[0]] + [fr[0] for fr in frames]

                total_cnt = 0
                first_vis = None
                first_any = None
                any_vis = False
                for loc in locs:
                    try:
                        cnt = loc.count()
                    except Exception:
                        continue
                    if cnt <= 0:
                        continue
                    total_cnt += cnt
                    if first_any is None:
                        first_any = loc.first
                    if mm in ("visible", "not_visible", "text_contains", "text_not_contains"):
                        vis, status = self.web._first_visible_with_status(loc)
                        if vis is not None:
                            any_vis = True
                            if first_vis is None:
                                first_vis = vis
                        elif status == "unknown":
                            any_vis = True
                            if first_vis is None:
                                first_vis = loc.first

                if mm == "not_exists":
                    return total_cnt == 0
                if mm == "exists":
                    return total_cnt > 0
                if mm == "visible":
                    return any_vis
                if mm == "not_visible":
                    return not any_vis
                if total_cnt == 0:
                    return False
                if mm in ("text_contains", "text_not_contains"):
                    node = first_vis if first_vis is not None else first_any
                    txt = ((node.inner_text(timeout=2000) if node is not None else "") or "").strip()
                    has = str(target or "") in txt
                    return (not has) if mm == "text_not_contains" else has
                return total_cnt > 0
            except Exception:
                return mm in ("not_exists", "not_visible")

        while True:
            self._stop_checker()
            if _probe_once():
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.12)

    def iter_pool(
        self,
        pool_name: str,
        max_items: int = 50,
        *,
        view_id: str = "",
        reliable_consume: bool = False,
        single_pass: bool = True,
        item_var: str = "row",
    ):
        """Yield parsed items from a Data Pool / Table up to `max_items` (0 = up to 500)."""
        from app.core.run_context import _LoopFrame

        cap = 500 if int(max_items or 0) <= 0 else max(1, min(500, int(max_items)))
        var_key = str(item_var or "row").strip() or "row"
        seen_cycle_ids: Optional[set[str]] = set() if single_pass else None
        frame = _LoopFrame(self, var_key)
        try:
            for idx in range(cap):
                self._stop_checker()
                with self.pool.acquire(
                    pool_name,
                    reliable=reliable_consume,
                    view_id=view_id,
                    check_stop=self._stop_checker,
                    exclude_ids=seen_cycle_ids,
                ) as item:
                    if item is None:
                        break
                    val = item["value"]
                    if isinstance(val, str):
                        s = val.strip()
                        if (s.startswith("{") and s.endswith("}")) or (s.startswith("[") and s.endswith("]")):
                            try:
                                val = json.loads(s)
                            except ValueError:
                                pass
                    self.vars["loop_index"] = idx
                    self.vars[var_key] = val
                    self.vars[f"{var_key}_id"] = item["id"]
                    self.vars[f"{var_key}_remaining"] = item["remaining"]
                    frame.sync()
                    with self.pool.iteration(pool_name, item):
                        yield val
        finally:
            frame.close()

    def iter_lines(self, items: Any, max_items: int = 50, *, item_var: str = "kw"):
        """Yield non-empty items from a list or newline/comma-separated text up to `max_items`."""
        from app.core.run_context import _LoopFrame

        cap = 500 if int(max_items or 0) <= 0 else max(1, min(500, int(max_items)))
        var_key = str(item_var or "kw").strip() or "kw"
        if isinstance(items, str):
            raw_list = [ln.strip() for ln in items.replace("\r\n", "\n").splitlines() if ln.strip()]
        elif isinstance(items, list):
            raw_list = list(items)
        else:
            raw_list = list(items) if items else []
        frame = _LoopFrame(self, var_key)
        try:
            for idx, it in enumerate(raw_list[:cap]):
                self._stop_checker()
                self.vars["loop_index"] = idx
                self.vars[var_key] = it
                frame.sync()
                with self.pool.iteration():
                    yield it
        finally:
            frame.close()

    def _probe_race_candidate(self, spec: dict[str, Any]) -> bool:
        kind = str(spec.get("kind") or "").strip().lower()
        try:
            if kind == "condition":
                ctype = str(spec.get("cond_type") or "expr").strip().lower()
                negate = bool(spec.get("negate", False))
                if ctype == "var_check":
                    ok = self.check_var(str(spec.get("var_name") or ""), str(spec.get("op") or "contains"), spec.get("target", ""))
                elif ctype == "screen_text":
                    ok = self.check_screen_text(
                        str(spec.get("query") or ""),
                        match_mode=str(spec.get("match_mode") or "exists"),
                        region=spec.get("region") if isinstance(spec.get("region"), dict) else None,
                        current_card=bool(spec.get("use_current_card_region", False)),
                        window_title=str(spec.get("window_title") or ""),
                    )
                elif ctype == "screen_image":
                    ok = self.check_image(
                        str(spec.get("template") or ""),
                        confidence=float(spec.get("confidence", 0.82) or 0.82),
                        match_mode=str(spec.get("match_mode") or "exists"),
                        region=spec.get("region") if isinstance(spec.get("region"), dict) else None,
                        current_card=bool(spec.get("use_current_card_region", False)),
                        window_title=str(spec.get("window_title") or ""),
                    )
                elif ctype == "web_element":
                    ok = self.check_web(
                        str(spec.get("selector") or ""),
                        match_mode=str(spec.get("match_mode") or "visible"),
                        target=str(spec.get("target") or ""),
                        within_current_card=bool(spec.get("within_current_card", False)),
                        wait_ms=0,
                    )
                else:
                    return False
                return (not ok) if negate else ok
            if kind == "web":
                sel = str(spec.get("selector") or "").strip()
                return bool(sel) and self.check_web(sel, match_mode=str(spec.get("match_mode") or "visible"), wait_ms=0)
            if kind == "uia":
                probe_fn = getattr(self.uia, "probe_control_exists", None)
                if not callable(probe_fn):
                    return False
                return bool(probe_fn(
                    window_title=str(spec.get("window_title") or getattr(self, "_last_window_title", "") or ""),
                    process_name=str(spec.get("process_name") or ""),
                    control_name=str(spec.get("control_name") or ""),
                    automation_id=str(spec.get("automation_id") or ""),
                    control_type=str(spec.get("control_type") or ""),
                ))
            if kind == "ocr":
                q = str(spec.get("query") or "").strip()
                if not q:
                    return False
                return bool(self.vision.find_all_texts(
                    query=q,
                    region=spec.get("region") if isinstance(spec.get("region"), dict) else None,
                    window_title=str(spec.get("window_title") or ""),
                    exact=bool(spec.get("exact", False)),
                    use_regex=bool(spec.get("use_regex", False)),
                ))
            if kind == "image":
                tpl = str(spec.get("template") or "").strip()
                if not tpl:
                    return False
                return bool(self.vision.find_image(
                    template=tpl,
                    confidence=float(spec.get("confidence", 0.82) or 0.82),
                    region=spec.get("region") if isinstance(spec.get("region"), dict) else None,
                    window_title=str(spec.get("window_title") or ""),
                    find_all=False,
                ))
            if kind == "window":
                tp = str(spec.get("title_pattern") or "").strip()
                pp = str(spec.get("process_pattern") or "").strip()
                if not (tp or pp):
                    return False
                found = bool(find_window(title_pattern=tp, process_pattern=pp))
                return (not found) if str(spec.get("state") or "appear") == "close" else found
        except Exception:
            return False
        return False

    def wait_any(
        self,
        candidates: list[Optional[dict[str, Any]]],
        *,
        timeout_sec: float = 15.0,
        poll_ms: int = 250,
        on_timeout: str = "fail",
        save_to: str = "race_winner",
    ) -> int:
        """Poll multiple visual/DOM/UIA/window candidates concurrently; return 1-based index of the first hit."""
        active = [(i, c) for i, c in enumerate(candidates, 1) if isinstance(c, dict) and c.get("kind")]
        if not active:
            raise ValueError("多画面竞态等待至少需要一个可探测的候选分支")
        deadline = time.monotonic() + max(0.1, float(timeout_sec or 15.0))
        step_s = max(0.05, min(2.0, float(poll_ms or 250) / 1000.0))

        while True:
            self._stop_checker()
            for idx, spec in active:
                if self._probe_race_candidate(spec):
                    if save_to:
                        self.vars[save_to] = {"index": idx, "name": str(spec.get("name") or ""), "matched": True}
                    return idx
            rem = deadline - time.monotonic()
            if rem <= 0:
                break
            self.sleep(min(step_s, rem))

        if save_to:
            self.vars[save_to] = {"index": 0, "name": "", "matched": False}
        if str(on_timeout or "fail").strip().lower() == "continue":
            return 0
        raise TimeoutError(f"多画面竞态等待超时（{timeout_sec}s，共 {len(active)} 个候选均未命中）")

    def switch_case(
        self,
        value: Any,
        cases: list[Optional[str]],
        *,
        op: str = "equals",
        save_to: str = "matched_case",
    ) -> int:
        """Evaluate `value` against ordered case patterns; return 1-based matching index or 0 for default."""
        mode = str(op or "equals").strip().lower()
        val_str = "" if value is None else str(value).strip()
        val_low = val_str.lower()
        matched_idx = 0
        matched_pattern = ""
        for idx, raw_pat in enumerate(cases or [], 1):
            if raw_pat is None:
                continue
            pat_str = str(raw_pat).strip()
            if not pat_str:
                continue
            hit = False
            if mode == "equals":
                hit = val_low == pat_str.lower()
            elif mode == "contains":
                hit = pat_str.lower() in val_low
            elif mode == "contains_any":
                tokens = [t.strip().lower() for t in re.split(r"[,，|/\n]+", pat_str) if t.strip()]
                hit = any(tok in val_low for tok in tokens)
            elif mode == "regex":
                try:
                    hit = bool(re.search(pat_str, val_str, re.IGNORECASE))
                except re.error:
                    hit = False
            else:
                hit = val_low == pat_str.lower()
            if hit:
                matched_idx = idx
                matched_pattern = pat_str
                break
        if save_to:
            self.vars[save_to] = {
                "index": matched_idx,
                "value": val_str,
                "case_value": matched_pattern,
                "matched": matched_idx > 0,
            }
        return matched_idx

    def iter_list(self, source_mode: str = "web_cards", **params: Any):
        """Generator version of `loop_list` for embedded/pure Python scripts (`for card in ctx.iter_list(...)`)."""
        from app.core.list_filter import normalize_filter, split_items
        from app.core.run_context import _LoopFrame, _restore_loop_scope_after_children

        item_var = str(params.get("item_var") or "card_text").strip() or "card_text"
        click_before = params.get("click_before_children", True) is not False
        click_inner = str(params.get("click_inner") or "").strip()
        after_wait_ms = max(0, int(params.get("after_click_wait_ms", 600) or 0))
        dedupe = params.get("dedupe", True) is not False
        auto_scroll = params.get("auto_scroll", True) is not False
        scroll_delta_y = int(params.get("scroll_delta_y", 650) or 650)
        scroll_clicks = int(params.get("scroll_clicks", -4) or -4)
        scroll_wait_ms = max(200, int(params.get("scroll_wait_ms", 900) or 900))
        raw_max = int(params.get("max_items", 30) if params.get("max_items") not in (None, "") else 30)
        cap = 500 if raw_max <= 0 else max(1, min(500, raw_max))
        return_mode = str(params.get("return_mode") or "none").strip()
        filter_spec = normalize_filter(params.get("filter"))

        if source_mode != "web_cards":
            from app.core.vision_engine import VisionEngine as _VE

            region = params.get("region") if isinstance(params.get("region"), dict) else None
            win_title = str(params.get("window_title") or getattr(self, "_last_window_title", "") or "").strip()
            ox, oy = int(params.get("offset_x", 0) or 0), int(params.get("offset_y", 0) or 0)
            frame = _LoopFrame(self, item_var)
            seen_fps: set[str] = set()
            empty_scrolls = 0
            processed = 0
            page_no = 0
            last_xy: Optional[tuple[int, int]] = None

            def _scan_desktop() -> list[dict[str, Any]]:
                if source_mode == "uia_items":
                    return self.uia.find_list_items(
                        window_title=win_title,
                        control_type=str(params.get("uia_control_type") or "ListItemControl,DataItemControl,TreeItemControl"),
                        control_name=str(params.get("uia_control_name") or ""),
                        region=region,
                        class_name=str(params.get("uia_class_name") or ""),
                        automation_id=str(params.get("uia_automation_id") or ""),
                        container=params.get("uia_container") if isinstance(params.get("uia_container"), dict) else None,
                        size=params.get("uia_size") if isinstance(params.get("uia_size"), dict) else None,
                        actionable=click_before,
                    )
                if source_mode == "ocr_items":
                    q = str(params.get("query") or "").strip()
                    if not q:
                        raise ValueError("ctx.iter_list(source_mode='ocr_items') 缺少 query 参数")
                    return self.vision.find_all_texts(
                        query=q, region=region, window_title=win_title, exact=bool(params.get("exact", False))
                    )
                if source_mode == "image_items":
                    tpl = str(params.get("template") or "").strip()
                    if not tpl:
                        raise ValueError("ctx.iter_list(source_mode='image_items') 缺少 template 参数")
                    return self.vision.find_image(
                        template=tpl,
                        confidence=float(params.get("confidence", 0.82) or 0.82),
                        region=region,
                        window_title=win_title,
                        find_all=True,
                    ) or []
                sx, sy = int(params.get("start_x", 0) or 0), int(params.get("start_y", 0) or 0)
                dx, dy = int(params.get("step_x", 0) or 0), int(params.get("step_y", 90) or 0)
                cnt = max(1, int(params.get("count", 6) or 6))
                return [
                    {"cx": sx + dx * i, "cy": sy + dy * i, "text": "", "fingerprint": f"grid_{page_no}_{sx + dx * i}_{sy + dy * i}"}
                    for i in range(cnt)
                ]

            try:
                while processed < cap:
                    self._stop_checker()
                    hits = _scan_desktop()
                    if not hits:
                        break
                    passed_hits, _ = split_items(hits, filter_spec)
                    picked: Optional[tuple[dict[str, Any], str, str]] = None
                    for i_h, h in enumerate(passed_hits):
                        cx, cy = int(h.get("cx", 0) or 0), int(h.get("cy", 0) or 0)
                        if source_mode == "uia_items":
                            txt = str(h.get("text") or h.get("name") or "")
                            fp = str(h.get("fingerprint") or txt[:90].lower())
                        elif source_mode in ("ocr_items", "image_items"):
                            if dedupe:
                                txt, fp = self.vision.card_fingerprint(cx, cy, region=region)
                                txt = txt or str(h.get("text") or "")
                            else:
                                txt, fp = str(h.get("text") or ""), f"nodup_{page_no}_{i_h}_{cx}_{cy}"
                        else:
                            if dedupe:
                                txt, fp = self.vision.card_fingerprint(cx, cy, region=region)
                            else:
                                txt, fp = "", f"grid_{page_no}_{cx}_{cy}"
                        if dedupe and _VE.is_fingerprint_seen(fp, seen_fps):
                            continue
                        if not dedupe and fp in seen_fps:
                            continue
                        picked = (h, txt, fp)
                        break

                    if picked is None:
                        if auto_scroll and empty_scrolls < 2:
                            empty_scrolls += 1
                            page_no += 1
                            self._input_engine.scroll(clicks=scroll_clicks, x=last_xy[0] if last_xy else None, y=last_xy[1] if last_xy else None)
                            self.sleep(scroll_wait_ms / 1000.0)
                            continue
                        break

                    h, txt, fp = picked
                    empty_scrolls = 0
                    seen_fps.add(fp)
                    tx, ty = int(h.get("cx", 0) or 0), int(h.get("cy", 0) or 0)
                    last_xy = (tx, ty)
                    self.vars["loop_index"] = processed
                    self.vars["card_index"] = processed + 1
                    self.vars["item_index"] = processed + 1
                    self.vars[item_var] = txt
                    card_rect = h.get("rect") if isinstance(h.get("rect"), dict) else {"left": tx - 100, "top": ty - 30, "width": 200, "height": 60}
                    self.vars["card_x"], self.vars["card_y"] = tx, ty
                    frame.sync()
                    self._card_stack.append({"x": tx, "y": ty, "region": card_rect, "text": txt})
                    pre_win = self._last_window_title
                    try:
                        if click_before:
                            self._input_engine.click(tx + ox, ty + oy)
                            if after_wait_ms > 0:
                                self.sleep(after_wait_ms / 1000.0)
                        with self.pool.iteration():
                            yield txt
                        processed += 1
                    finally:
                        if self._card_stack:
                            self._card_stack.pop()
                        _restore_loop_scope_after_children(self, getattr(self.web, "_page", None), pre_win)
            finally:
                frame.close()
            return

        selector = str(params.get("selector") or "").strip()
        if not selector:
            raise ValueError("ctx.iter_list 缺少 selector 参数")

        frame = _LoopFrame(self, item_var)
        list_page = self.web._ensure_page()
        seen_fps: set[str] = set()
        nodupe_keys: set[str] = set()
        epoch = 0
        empty_scrolls = 0
        processed = 0
        try:
            while processed < cap:
                self._stop_checker()
                if list_page and not list_page.is_closed():
                    self.web._page = list_page
                self.web.park_mouse_neutral()
                items = self.web.query_list_items(selector)
                if not items:
                    break
                passed_items, _ = split_items(items, filter_spec)
                target = None
                if dedupe:
                    for it in passed_items:
                        if it["fingerprint"] not in seen_fps:
                            target = it
                            break
                else:
                    for it in passed_items:
                        k = f"{epoch}:{it['index']}:{it['fingerprint']}"
                        if k not in nodupe_keys:
                            nodupe_keys.add(k)
                            target = it
                            break
                if target is None:
                    if auto_scroll and empty_scrolls < 2:
                        empty_scrolls += 1
                        epoch += 1
                        if self._reserve_web_action:
                            self._reserve_web_action()
                        moved = self.web.scroll_list_aligned(selector=selector, delta_y=scroll_delta_y)
                        self.sleep(scroll_wait_ms / 1000.0)
                        if not moved and empty_scrolls >= 2:
                            break
                        continue
                    break

                empty_scrolls = 0
                seen_fps.add(target["fingerprint"])
                self.vars["loop_index"] = processed
                self.vars["card_index"] = processed + 1
                self.vars[item_var] = target["text"]
                self.vars["item_index"] = processed + 1
                self.vars["item_href"] = target.get("href", "")
                self.vars["item_id"] = target.get("did", "")
                self.vars["item_attrs"] = target.get("attrs", {})
                frame.sync()

                known_pages = set(self.web._context.pages) if getattr(self.web, "_context", None) else set()
                list_url_before = ""
                try:
                    list_url_before = list_page.url if list_page else ""
                except Exception:
                    pass

                card_rect = {
                    "left": int(target.get("left", 0) or 0),
                    "top": int(target.get("top", 0) or 0),
                    "width": int(target.get("width", 0) or 0),
                    "height": int(target.get("height", 0) or 0),
                }
                self._card_stack.append({
                    "x": card_rect["left"] + card_rect["width"] // 2,
                    "y": card_rect["top"] + card_rect["height"] // 2,
                    "region": card_rect if card_rect["width"] > 0 else None,
                    "selector": selector,
                    "index": target.get("dom_index", target["index"]),
                    "uid": target.get("uid", ""),
                    "text": target["text"],
                    "href": target.get("href", ""),
                    "id": target.get("did", ""),
                    "attrs": target.get("attrs", {}),
                })
                pre_win = self._last_window_title
                try:
                    if click_before:
                        if self._reserve_web_action:
                            self._reserve_web_action()
                        self.web.click_nth(
                            selector, target.get("dom_index", target["index"]),
                            uid=target.get("uid", ""), inner=click_inner,
                        )
                        if after_wait_ms > 0:
                            self.sleep(after_wait_ms / 1000.0)
                    else:
                        self.web.center_nth(selector, target.get("dom_index", target["index"]), uid=target.get("uid", ""))
                    with self.pool.iteration():
                        yield target["text"]
                    processed += 1
                finally:
                    if self._card_stack:
                        self._card_stack.pop()
                    if return_mode in ("close_new_tab", "browser_back", "auto"):
                        self.web.return_to_list_page(
                            list_page,
                            return_mode=return_mode,
                            known_pages=known_pages,
                            list_url_before=list_url_before,
                        )
                    _restore_loop_scope_after_children(self, list_page, pre_win)
        finally:
            frame.close()

    def call_workflow(self, workflow_id: str, variables: Optional[dict[str, Any]] = None, save_to: str = "") -> dict[str, Any]:
        """调用子流程。声明了输入契约的子流程只接收自己声明的参数，返回值只含声明的输出。

        save_to 非空时，返回值整体存入该变量（不再平铺回当前作用域）。
        """
        if not self._call_workflow_fn:
            raise RuntimeError("当前上下文不支持调用子流程")
        return self._call_workflow_fn(workflow_id, variables or {}, save_to)


from app.core.code_sync import python_to_steps, steps_to_python  # noqa: E402,F401
