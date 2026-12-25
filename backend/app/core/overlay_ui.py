"""Runtime HUD, recorder toolbar and toolbox. Panel implementations live in overlays/."""
from __future__ import annotations

import ctypes
import json
import re
import sys
import threading
import time
from typing import Any, Callable, Optional

from PIL import Image, ImageDraw, ImageTk

from app.core.input_engine import ensure_dpi_aware
from app.core.overlays.recorder import LocalHttp as _LocalHttp
from app.core.runtime_display import display_text as _hud_text
from app.core.overlays.inline import open_inline_cropper
from app.core.overlays.widgets import (
    C_AMBER_BORDER, C_AMBER_INK, C_AMBER_TINT, C_BG, C_BLUE, C_BLUE_BORDER, C_BLUE_HOVER,
    C_BLUE_INK, C_BLUE_TINT, C_BORDER, C_BORDER_STRONG, C_GREEN_BORDER, C_GREEN_INK, C_GREEN_TINT,
    C_HOVER, C_INK, C_MUTED, C_MUTED_BG, C_RED, C_RED_BORDER, C_RED_INK, C_RED_TINT, C_SEC, C_SUB,
    C_VIOLET_INK, C_VIOLET_TINT, CanvasPillButton, ENGLISH, MONO_FONT, UI_FONT,
    _apply_google_light_glass, _hex_rgba,
)


def _snap_window_coords(
    x: int,
    y: int,
    w: int,
    h: int,
    sw: int,
    sh: int,
    margin: int = 14,
    snap_dist: int = 26,
    taskbar_h: int = 56,
) -> tuple[int, int, bool]:
    """
    Magnetic Edge & Center Snapping for floating bars:
    - Clamps cleanly inside visible screen bounds (never escapes off-screen or behind taskbar)
    - Magnetically snaps to top, bottom, left, right, and horizontal center within `snap_dist` px!
    """
    min_x = margin
    max_x = max(min_x, sw - w - margin)
    min_y = 12
    max_y = max(min_y, sh - h - taskbar_h)

    nx = max(min_x, min(max_x, int(x)))
    ny = max(min_y, min(max_y, int(y)))
    snapped = False

    cx = (sw - w) // 2
    if abs(nx - min_x) <= snap_dist:
        nx = min_x
        snapped = True
    elif abs(nx - max_x) <= snap_dist:
        nx = max_x
        snapped = True
    elif abs(nx - cx) <= snap_dist:
        nx = cx
        snapped = True

    if abs(ny - min_y) <= snap_dist:
        ny = min_y
        snapped = True
    elif abs(ny - max_y) <= snap_dist:
        ny = max_y
        snapped = True

    return nx, ny, snapped


def _hud_stream():
    """Windowed PyInstaller can leave sys.stdin unset even when Windows inherited a pipe."""
    if sys.stdin is not None:
        return getattr(sys.stdin, "buffer", sys.stdin)
    import msvcrt
    import os

    get_handle = ctypes.windll.kernel32.GetStdHandle
    get_handle.restype = ctypes.c_void_p
    handle = get_handle(-10)  # STD_INPUT_HANDLE
    if not handle or handle == ctypes.c_void_p(-1).value:
        return ()
    return os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY), "rb")


def _hud_messages(stream):
    for raw in stream:
        if isinstance(raw, bytes):
            try:
                raw = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                try:
                    raw = raw.decode("gb18030")
                except UnicodeDecodeError:
                    continue  # Keep the last good status on a broken frame.
        if raw.strip() == "__CLOSE__":
            break
        try:
            msg = json.loads(raw)
        except ValueError:
            continue
        if isinstance(msg, dict):
            yield msg


def _fit_hud_text(font: Any, text: str, width: int) -> str:
    if width < font.measure("…"):
        return ""
    if font.measure(text) <= width:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if font.measure(text[:mid] + "…") <= width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + "…"


def main_hud_light(workflow_name: str, api_base: str, run_id: str) -> None:
    """Non-activating runtime strip. Tk work stays on the UI thread."""
    from collections import deque
    import tkinter as tk
    import tkinter.font as tkfont

    ensure_dpi_aware()
    root = tk.Tk()
    root.title("Runfold 运行中")
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.configure(bg=C_BG)
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    scale = min(1.8, max(1, root.winfo_fpixels("1i") / 96))

    def px(size):
        return round(size * scale)

    # The strip uses Chinese captions even on English Windows installations.
    families = set(tkfont.families(root))
    face = next((f for f in ("Microsoft YaHei UI", "Microsoft YaHei", "Noto Sans CJK SC",
                              "DengXian", "SimSun") if f in families), UI_FONT)
    body_font = tkfont.Font(family=face, size=-px(14), weight="bold")
    small = tkfont.Font(family=face, size=-px(12))
    badge_font = tkfont.Font(family=face, size=-px(12), weight="bold")
    if run_id == "remote-desktop":
        # Unified Windows native floating presence card (matches Runfold's minimalist web pill design):
        # draggable, magnetic 4-corner docking (persisted), live controller count + colored dots,
        # expandable roster with per-device disconnect, disconnect-all, and emergency revoke exit.
        from app.config import DATA_DIR

        root.title("Runfold 远程接入")
        root.configure(bg=C_BG)
        remote_http = _LocalHttp(api_base)
        corner_file = DATA_DIR / "remote_hud_corner.json"

        def _load_corner() -> str:
            try:
                saved = json.loads(corner_file.read_text("utf-8")).get("corner", "tr")
                if saved in ("tl", "tr", "bl", "br"):
                    return saved
            except Exception:
                pass
            return "tr"

        def _save_corner(c: str) -> None:
            try:
                corner_file.write_text(json.dumps({"corner": c}), encoding="utf-8")
            except Exception:
                pass

        remote_state: dict[str, Any] = {
            "count": 1,
            "devices": [],
            "expanded": False,
            "corner": _load_corner(),
        }
        pending_updates = deque(maxlen=6)

        outer = tk.Frame(root, bg=C_BG, highlightbackground="#D5DDE8", highlightthickness=1)
        outer.pack(fill="both", expand=True)

        # --- Compact Pill Bar (always visible) ---
        bar = tk.Frame(outer, bg=C_BG, padx=px(8), pady=px(6))
        bar.pack(fill="x")

        grip = tk.Canvas(bar, width=px(10), height=px(20), bg=C_BG, highlightthickness=0, cursor="fleur")
        grip.pack(side="left", padx=(0, px(5)))
        for gx in (2, 6):
            for gy in (4, 9, 14):
                grip.create_oval(px(gx), px(gy), px(gx + 2), px(gy + 2), fill="#94A3B8", outline="")

        pulse = tk.Canvas(bar, width=px(14), height=px(14), bg=C_BG, highlightthickness=0, cursor="fleur")
        pulse.pack(side="left", padx=(0, px(5)))
        pulse.create_oval(px(1), px(1), px(13), px(13), fill="#D1FAE5", outline="")
        pulse.create_oval(px(3.5), px(3.5), px(10.5), px(10.5), fill="#10B981", outline="")

        count_lbl = tk.Label(
            bar, text="1 台远端接入", font=badge_font, bg=C_BG, fg=C_INK,
            padx=px(2), pady=0, cursor="hand2",
        )
        count_lbl.pack(side="left")

        dots_canvas = tk.Canvas(bar, width=px(18), height=px(16), bg=C_BG, highlightthickness=0, cursor="hand2")
        dots_canvas.pack(side="left", padx=(px(5), px(2)))

        chev_lbl = tk.Label(bar, text="▾", font=small, bg=C_BG, fg=C_MUTED, padx=px(3), cursor="hand2")
        chev_lbl.pack(side="left")

        def _post_local(payload: dict[str, Any]) -> None:
            def _do() -> None:
                try:
                    remote_http.post_json("/api/remote/local", payload, timeout=4)
                except Exception:
                    pass
            threading.Thread(target=_do, daemon=True).start()

        quick_drop_btn = CanvasPillButton(
            bar, "断开", lambda: _post_local({"action": "disconnect"}),
            height=px(24), radius=px(12), padx=px(9), font_size=9,
            bg="#F1F5F9", hover_bg="#FEF2F2", fg="#475569",
            border="#E2E8F0", hover_border="#FECACA", parent_bg=C_BG, bold=True,
        )
        quick_drop_btn.pack(side="left", padx=(px(4), 0))

        # --- Expandable Live Controllers Roster Drawer ---
        drawer = tk.Frame(outer, bg=C_BG)
        tk.Frame(drawer, bg="#E6EBF2", height=1).pack(fill="x")

        drawer_head = tk.Frame(drawer, bg="#F8FAFC", padx=px(12), pady=px(7))
        drawer_head.pack(fill="x")
        drawer_title = tk.Label(
            drawer_head, text="正在连接本机（主屏幕）· 1 台", font=badge_font,
            bg="#F8FAFC", fg=C_INK, anchor="w",
        )
        drawer_title.pack(side="left")
        tk.Label(
            drawer_head, text="Ctrl+Shift+F12 急停", font=(MONO_FONT, -px(10)),
            bg="#F8FAFC", fg="#94A3B8", anchor="e",
        ).pack(side="right", padx=(px(10), 0))

        tk.Frame(drawer, bg="#EEF2F7", height=1).pack(fill="x")
        roster_box = tk.Frame(drawer, bg=C_BG)
        roster_box.pack(fill="x")

        tk.Frame(drawer, bg="#EEF2F7", height=1).pack(fill="x")
        drawer_foot = tk.Frame(drawer, bg="#F8FAFC", padx=px(10), pady=px(7))
        drawer_foot.pack(fill="x")

        CanvasPillButton(
            drawer_foot, "断开全部", lambda: _post_local({"action": "disconnect"}),
            height=px(26), radius=px(8), padx=px(10), font_size=9,
            bg="#EEF2FF", hover_bg="#DBEAFE", fg="#2542BE",
            border="#C7D2FE", hover_border="#93C5FD", parent_bg="#F8FAFC", bold=True,
        ).pack(side="left")

        CanvasPillButton(
            drawer_foot, "断开并撤销", root.quit,
            height=px(26), radius=px(8), padx=px(10), font_size=9,
            bg="#FEF2F2", hover_bg="#FEE2E2", fg="#DC2626",
            border="#FECACA", hover_border="#FCA5A5", parent_bg="#F8FAFC", bold=True,
        ).pack(side="right")

        def _safe_color(raw: Any) -> str:
            s = str(raw or "").strip()
            return s if re.fullmatch(r"#[0-9a-fA-F]{6}", s) else "#365CE5"

        def _dock_to_corner(corner: str, persist: bool = False) -> None:
            remote_state["corner"] = corner
            if persist:
                _save_corner(corner)
            root.update_idletasks()
            w = max(root.winfo_reqwidth(), px(196))
            h = max(root.winfo_reqheight(), px(36))
            mx, my, taskbar_h = px(16), px(14), px(58)
            x = mx if corner in ("tl", "bl") else max(mx, sw - w - mx)
            y = my if corner in ("tl", "tr") else max(my, sh - h - taskbar_h)
            root.geometry(f"{w}x{h}+{x}+{y}")

        def _render_dots() -> None:
            dots_canvas.delete("all")
            devs = remote_state["devices"] or [{"color": "#365CE5"}]
            shown = devs[:3]
            d = px(12)
            step = px(9)
            total_w = max(px(14), d + step * (len(shown) - 1) + px(2))
            dots_canvas.configure(width=total_w)
            for idx, dev in enumerate(shown):
                ox = idx * step + 1
                oy = px(2)
                col = _safe_color(dev.get("color"))
                dots_canvas.create_oval(ox, oy, ox + d, oy + d, fill=col, outline="#FFFFFF", width=max(1, px(1.5)))

        def _render_roster() -> None:
            for child in list(roster_box.winfo_children()):
                child.destroy()
            devs: list[dict[str, Any]] = remote_state["devices"]
            if not devs:
                tk.Label(
                    roster_box, text="远端会话正在控制当前主屏幕", font=small,
                    bg=C_BG, fg=C_MUTED, padx=px(12), pady=px(10), anchor="w",
                ).pack(fill="x")
                return
            for idx, dev in enumerate(devs[:6]):
                if idx > 0:
                    tk.Frame(roster_box, bg="#F1F5F9", height=1).pack(fill="x")
                row = tk.Frame(roster_box, bg=C_BG, padx=px(11), pady=px(7))
                row.pack(fill="x")
                col = _safe_color(dev.get("color"))
                av = tk.Canvas(row, width=px(24), height=px(24), bg=C_BG, highlightthickness=0)
                av.pack(side="left", padx=(0, px(8)))
                av.create_oval(1, 1, px(23), px(23), fill=col, outline="")
                kind_glyph = "PC" if dev.get("device_kind") == "desktop" else "M"
                av.create_text(px(12), px(12), text=kind_glyph, fill="#FFFFFF", font=(MONO_FONT, -px(9), "bold"))

                info_col = tk.Frame(row, bg=C_BG)
                info_col.pack(side="left", fill="x", expand=True)
                raw_name = str(dev.get("label") or "远程设备")
                tk.Label(
                    info_col, text=_fit_hud_text(badge_font, raw_name, px(150)),
                    font=badge_font, bg=C_BG, fg=C_INK, anchor="w",
                ).pack(anchor="w")
                ctrl_on = dev.get("control", True) is not False
                trust_txt = "长期信任" if dev.get("trust_mode", "permanent") == "permanent" else "临时授权"
                sub_txt = f"{'键鼠控制中' if ctrl_on else '仅观看'} · {trust_txt}"
                tk.Label(
                    info_col, text=sub_txt, font=(face, -px(10)),
                    bg=C_BG, fg="#059669" if ctrl_on else "#D97706", anchor="w",
                ).pack(anchor="w")

                binding = str(dev.get("binding") or "")
                if binding:
                    CanvasPillButton(
                        row, "断开", lambda b=binding: _post_local({"action": "disconnect_device", "binding": b}),
                        height=px(22), radius=px(6), padx=px(8), font_size=8,
                        bg="#FFFFFF", hover_bg="#FEF2F2", fg="#475569",
                        border="#E2E8F0", hover_border="#FECACA", parent_bg=C_BG,
                    ).pack(side="right", padx=(px(6), 0))

        def _render_remote_hud() -> None:
            devs = remote_state["devices"] or []
            cnt = len(devs) if isinstance(devs, list) else max(0, int(remote_state["count"]))
            count_lbl.configure(text=f"{cnt} 台远端接入" if cnt > 0 else "无远端接入")
            drawer_title.configure(text=f"正在连接本机（主屏幕）· {cnt} 台")
            chev_lbl.configure(text="▴" if remote_state["expanded"] else "▾")
            _render_dots()
            _render_roster()
            if remote_state["expanded"]:
                drawer.pack_forget()
                if remote_state["corner"] in ("bl", "br"):
                    drawer.pack(fill="x", before=bar)
                else:
                    drawer.pack(fill="x", after=bar)
            else:
                drawer.pack_forget()
            _dock_to_corner(remote_state["corner"])

        def _toggle_expand() -> None:
            remote_state["expanded"] = not remote_state["expanded"]
            _render_remote_hud()

        drag_ctx: dict[str, int] = {}

        def _drag_start(e) -> None:
            drag_ctx.update(
                sx=e.x_root, sy=e.y_root,
                ox=e.x_root - root.winfo_x(), oy=e.y_root - root.winfo_y(),
                moved=0,
            )

        def _drag_move(e) -> None:
            if not drag_ctx:
                return
            if abs(e.x_root - drag_ctx["sx"]) > 4 or abs(e.y_root - drag_ctx["sy"]) > 4:
                drag_ctx["moved"] = 1
            if not drag_ctx["moved"]:
                return
            w = max(root.winfo_reqwidth(), root.winfo_width())
            h = max(root.winfo_reqheight(), root.winfo_height())
            nx, ny, _ = _snap_window_coords(
                e.x_root - drag_ctx["ox"], e.y_root - drag_ctx["oy"], w, h, sw, sh,
                margin=px(14), snap_dist=px(28), taskbar_h=px(58),
            )
            root.geometry(f"+{nx}+{ny}")

        def _drag_end(_e, allow_toggle: bool = False) -> None:
            if not drag_ctx:
                return
            moved = drag_ctx.get("moved", 0)
            drag_ctx.clear()
            if moved:
                cx = root.winfo_x() + root.winfo_width() / 2
                cy = root.winfo_y() + root.winfo_height() / 2
                horiz = "l" if cx < sw / 2 else "r"
                vert = "t" if cy < sh / 2 else "b"
                remote_state["corner"] = vert + horiz
                _save_corner(remote_state["corner"])
                _render_remote_hud()
            elif allow_toggle:
                _toggle_expand()

        for w_drag, can_toggle in (
            (bar, True), (grip, False), (pulse, True), (count_lbl, True),
            (dots_canvas, True), (chev_lbl, True), (drawer_head, False), (drawer_title, False),
        ):
            w_drag.bind("<Button-1>", _drag_start)
            w_drag.bind("<B1-Motion>", _drag_move)
            w_drag.bind("<ButtonRelease-1>", lambda ev, tgl=can_toggle: _drag_end(ev, allow_toggle=tgl))

        _render_remote_hud()
        _apply_google_light_glass(root, no_activate=True)
        ended = threading.Event()

        def listen_for_exit() -> None:
            try:
                for msg in _hud_messages(_hud_stream()):
                    pending_updates.append(msg)
            finally:
                ended.set()

        def check_connection() -> None:
            while pending_updates:
                msg = pending_updates.popleft()
                detail_raw = msg.get("detail") or ""
                if isinstance(detail_raw, str) and detail_raw.startswith("{"):
                    try:
                        parsed = json.loads(detail_raw)
                        if isinstance(parsed.get("count"), int):
                            remote_state["count"] = max(1, parsed["count"])
                        devs = parsed.get("devices")
                        if isinstance(devs, list):
                            remote_state["devices"] = [d for d in devs if isinstance(d, dict)]
                        _render_remote_hud()
                    except Exception:
                        pass
            if ended.is_set():
                root.quit()
            else:
                root.after(220, check_connection)

        threading.Thread(target=listen_for_exit, daemon=True).start()
        check_connection()
        root.mainloop()
        root.destroy()
        return
    http = _LocalHttp(api_base)
    latest = deque(maxlen=1)
    replies = deque()
    pending = set()
    start = time.monotonic()
    current = {"step": "准备执行", "reason": "running"}
    expanded = False
    compact = True
    notice = ""
    notice_until = 0.0
    last_style = None

    outer = tk.Frame(root, bg=C_BG, highlightbackground=C_BORDER_STRONG, highlightthickness=1)
    outer.pack(fill="both", expand=True)
    rail = tk.Frame(outer, bg=C_BLUE, width=px(4))
    rail.pack(side="left", fill="y")
    bar = tk.Frame(outer, bg=C_BG, padx=px(9), pady=px(6))
    bar.pack(fill="x")
    grip = tk.Canvas(bar, width=px(10), height=px(24), bg=C_BG, highlightthickness=0)
    grip.pack(side="left", padx=(0, px(9)))
    for x in (2, 7):
        for y in (5, 11, 17):
            grip.create_oval(px(x), px(y), px(x+2), px(y+2), fill="#95A5C2", outline="")

    info = tk.Frame(bar, bg=C_BG)
    info.pack(side="left", fill="x", expand=True)
    heading = tk.Frame(info, bg=C_BG)
    heading.pack(anchor="w")
    badge = tk.Label(heading, font=badge_font, padx=px(6), pady=1, bd=0)
    badge.pack(side="left", padx=(0, px(7)))
    title = tk.Label(heading, anchor="w", bg=C_BG, fg=C_INK, font=body_font, padx=0, pady=0)
    title.pack(side="left")
    meta = tk.Label(info, anchor="w", bg=C_BG, fg=C_MUTED, font=small, padx=0, pady=0)
    meta.pack(anchor="w", pady=(px(3), 0))

    actions = tk.Frame(bar, bg=C_BG)
    actions.pack(side="right", before=info)
    timer = tk.Label(actions, bg=C_BG, fg=C_SEC, font=(MONO_FONT, -px(13), "bold"), width=6, padx=0)
    timer.pack(side="left")
    divider = tk.Frame(actions, bg=C_BORDER, width=1, height=px(24))
    divider.pack(side="left", padx=(px(7), px(4)))
    progress = tk.Canvas(outer, height=px(3), bg=C_BORDER, highlightthickness=0)
    progress.pack(side="bottom", fill="x")

    drawer = tk.Frame(outer, bg=C_BG, padx=px(14), pady=px(7))
    tk.Frame(drawer, bg=C_BORDER, height=1).pack(fill="x", pady=(0, px(7)))
    full_name = tk.Label(drawer, anchor="w", justify="left", fg=C_INK, bg=C_BG, font=small, padx=0)
    full_name.pack(fill="x")
    detail = tk.Label(drawer, anchor="w", justify="left", fg=C_SEC, bg=C_BG, font=small, padx=0)
    detail.pack(fill="x", pady=(0, px(7)))
    tools = tk.Frame(drawer, bg=C_BG)
    tools.pack(fill="x")
    drag = {}

    def begin(e):
        drag.update(x=e.x_root - root.winfo_x(), y=e.y_root - root.winfo_y())

    def move(e):
        if drag:
            x, y, _ = _snap_window_coords(e.x_root - drag["x"], e.y_root - drag["y"],
                                          root.winfo_width(), root.winfo_height(), sw, sh)
            root.geometry(f"+{x}+{y}")

    for widget in (bar, info, grip, badge, heading, title, meta, timer, full_name, detail):
        widget.configure(cursor="fleur")
        widget.bind("<Button-1>", begin)
        widget.bind("<B1-Motion>", move)

    def send(action):
        if action in pending or ("stop" in pending and action != "stop"):
            return
        if pending and action != "stop":
            return
        pending.add(action)

        def request():
            try:
                response = http.post_json(f"/api/runs/{run_id}/{action}", timeout=4)
                ok = bool(response.get("ok"))
            except Exception:
                ok = False
            replies.append((action, ok))

        threading.Thread(target=request, daemon=True).start()

    def toggle():
        nonlocal expanded, compact
        if compact:
            compact = False
            expanded = True
        else:
            expanded = not expanded
        render()

    def minimize():
        nonlocal expanded, compact
        expanded, compact = False, True
        render()

    grip.bind("<Double-Button-1>", lambda _: toggle() if compact else minimize())

    def primary_action():
        if current.get("reason") == "error":
            send("retry-step")
        elif current.get("reason") in ("approval", "assistance"):
            send("restore-studio")
        else:
            send("resume" if current.get("paused") else "pause")

    def button(parent, text, command, **style):
        return CanvasPillButton(parent, text, command, height=px(27), radius=px(13),
                                padx=px(9), font_size=9, **style)

    more = button(actions, "更多", toggle, fg=C_SEC, border=C_BORDER)
    more.pack(side="left", padx=px(4))
    primary = button(actions, "暂停", primary_action, icon="pause", bg=C_BLUE, fg="#FFFFFF",
                     hover_bg=C_BLUE_HOVER, border=C_BLUE, min_width=px(78), bold=True)
    primary.pack(side="left", padx=px(3))
    button(actions, "停止", lambda: send("stop"), icon="stop", fg=C_RED_INK, border=C_RED_BORDER,
           bg=C_RED_TINT, hover_bg="#FEE2E2", bold=True).pack(side="left", padx=(px(4), 0))

    studio = button(tools, "返回主窗", lambda: send("restore-studio"), fg=C_SEC, border=C_BORDER)
    step = button(tools, "单步", lambda: send("step-over"), fg=C_BLUE_INK, border=C_BLUE_BORDER, bg=C_BLUE_TINT)
    skip = button(tools, "跳过本步", lambda: send("skip-step"), fg=C_AMBER_INK, border=C_AMBER_BORDER, bg=C_AMBER_TINT)
    takeover = button(tools, "接管续录", lambda: send("takeover-record"), fg=C_INK, border=C_BORDER)
    mini = button(tools, "精简", minimize, fg=C_SEC, border=C_BORDER)
    mini.pack(side="right")
    hint = tk.Label(tools, text="F12  紧急停止", font=small, bg=C_BG, fg=C_MUTED, padx=px(9))
    hint.pack(side="right")

    root.update_idletasks()
    width = min(sw - 28, px(440))
    root.geometry(f"{width}x{px(44)}+{(sw - width)//2}+12")
    hwnd = _apply_google_light_glass(root, alpha=0.95, no_activate=True)
    if hwnd:
        try:
            # Native transient backdrop where supported. Retain the tinted overlay on older systems.
            backdrop = ctypes.c_int(3)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 38, ctypes.byref(backdrop), 4)
        except OSError:
            pass

    def render():
        nonlocal last_style, width
        reason = current.get("reason") or ("manual" if current.get("paused") else "running")
        paused = bool(current.get("paused"))
        status = {
            "error": "执行出错", "manual": "已暂停", "human_intervention": "人工介入",
            "breakpoint": "断点暂停", "step_over": "单步暂停", "approval": "等待审批",
            "waiting": "等待就绪", "assistance": "等待协助",
        }.get(reason, "已暂停" if paused else "运行中")
        ink, tint, accent = (C_BLUE_INK, C_SUB, C_BLUE)
        if reason == "error":
            ink, tint, accent = C_RED_INK, C_RED_TINT, C_RED
        elif paused or reason == "approval":
            ink, tint, accent = C_AMBER_INK, C_AMBER_TINT, "#D97706"
        elif reason == "waiting":
            ink, tint, accent = C_VIOLET_INK, C_VIOLET_TINT, "#8B5CF6"

        style = (reason, paused, expanded, compact)
        if style != last_style:
            last_style = style
            badge.configure(text=status, fg=ink, bg=tint)
            rail.configure(bg=accent)
            more.configure_style(text="展开" if compact else "收起" if expanded else "更多")
            if compact:
                meta.pack_forget()
                timer.pack_forget()
            else:
                meta.pack(anchor="w", pady=(px(3), 0))
                timer.pack(side="left", before=divider)
            width = min(sw - 28, px(440 if compact else 640))
            caption, icon = ("继续", "play") if paused else ("暂停", "pause")
            if reason == "error":
                caption, icon = "重试", "undo"
            elif reason in ("approval", "assistance"):
                caption, icon = "主窗", ""
            primary.configure_style(text=caption, icon=icon)
            for control in (studio, step, skip, takeover):
                control.pack_forget()
            if reason in ("error", "breakpoint", "step_over"):
                skip.pack(side="left", padx=(0, px(6)))
            if paused and reason not in ("approval", "error", "assistance"):
                step.pack(side="left", padx=(0, px(6)))
            if paused and reason not in ("approval", "assistance"):
                takeover.pack(side="left", padx=(0, px(6)))
            if reason not in ("approval", "assistance"):
                studio.pack(side="left")
            if expanded:
                drawer.pack(fill="x")
            else:
                drawer.pack_forget()
            root.update_idletasks()

        text = _hud_text(current.get("step") or current.get("text") or workflow_name)
        budget = width - actions.winfo_reqwidth() - grip.winfo_reqwidth() - px(50)
        title.configure(text=_fit_hud_text(body_font, text, budget - badge.winfo_reqwidth() - px(8)))
        prog = _hud_text(current.get("progress"))
        context = _hud_text(current.get("context"))
        note = _hud_text(current.get("detail"))
        parts = [f"步骤 {prog}" if prog else "", context, note if reason == "waiting" else "", _hud_text(workflow_name)]
        subtitle = notice or " · ".join(part for part in parts if part)
        meta.configure(text=_fit_hud_text(small, subtitle, budget), fg=C_RED_INK if notice else C_MUTED)
        fraction = 0
        if re.fullmatch(r"\d+/\d+", prog):
            idx, total = map(int, prog.split("/"))
            fraction = min(1, idx / max(1, total))
        progress.delete("all")
        progress.create_rectangle(0, 0, round(width * fraction), px(3), fill=accent, outline="")
        if expanded:
            wrap = width - px(42)
            full_name.configure(text=_fit_hud_text(small, text, wrap * 2), wraplength=wrap)
            detail.configure(text=_fit_hud_text(small, note or subtitle, wrap * 3), wraplength=wrap,
                             fg=ink if note else C_SEC)
        root.update_idletasks()
        height = outer.winfo_reqheight()
        if height != root.winfo_height() or width != root.winfo_width():
            x = root.winfo_x() + (root.winfo_width() - width) // 2
            x, y, _ = _snap_window_coords(x, root.winfo_y(), width, height, sw, sh)
            root.geometry(f"{width}x{height}+{x}+{y}")

    def receive():
        try:
            for msg in _hud_messages(_hud_stream()):
                latest.append(msg)
        finally:
            latest.append(None)

    def tick():
        nonlocal current, expanded, compact, notice, notice_until
        now = time.monotonic()
        dirty = False
        if latest:
            msg = latest.popleft()
            if msg is None:
                root.quit()
                return
            if msg.get("reason") == "error" and current.get("reason") != "error":
                expanded, compact = True, False
            current = msg
            dirty = True
        while replies:
            action, ok = replies.popleft()
            pending.discard(action)
            if not ok:
                compact = False
                notice, notice_until = "操作未完成，请检查运行状态后重试", now + 3
                dirty = True
        if notice and now >= notice_until:
            notice = ""
            dirty = True
        if dirty:
            render()
        seconds = int(now - start)
        label = f"{seconds // 60:02d}:{seconds % 60:02d}"
        if timer.cget("text") != label:
            timer.configure(text=label)
        root.after(60, tick)

    render()
    threading.Thread(target=receive, daemon=True).start()
    root.after(60, tick)
    try:
        root.mainloop()
    finally:
        http.close()
        root.destroy()


# ============================================================================
# 2. Floating Recording Director Bar (Anti-Aliased Capsule + Extract Result!)
# ============================================================================

def main_recorder_pill_light(api_base: str) -> None:
    """Keep the recording bar visible without taking focus from the target app."""
    ensure_dpi_aware()
    import tkinter as tk
    from functools import partial

    from app.core.overlays import conditions, extract, loop, phone, variables
    from app.core.overlays.recorder import RecorderPanel

    def tr(zh, en):
        return en if ENGLISH else zh

    def status_text(paused, count):
        if ENGLISH:
            return f"{'Paused' if paused else 'Recording'} · {count} {'step' if count == 1 else 'steps'}"
        return f"{'已暂停' if paused else '录制中'} · {count} 步"

    root = tk.Tk()
    root.title("Runfold 录制悬浮条")
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.configure(bg=C_BG)

    sw = root.winfo_screenwidth()
    sh = root.winfo_screenheight()
    # Starts as a slim single-row pill; tools row unfolds on demand so it never blocks target apps.
    root.geometry(f"+{max(12, (sw - 520) // 2)}+12")

    outer = tk.Frame(root, bg=C_BG, highlightbackground=C_BORDER, highlightthickness=1)
    outer.pack(fill="both", expand=True)

    bar = tk.Frame(outer, bg=C_BG, padx=10, pady=6)
    bar.pack(fill="x")
    tools_sep = tk.Frame(outer, height=1, bg=C_BORDER)
    tools = tk.Frame(outer, bg=C_BG, padx=8, pady=5)
    tools_open = {"value": False}

    # Magnetic edge-snapping drag handle (glides attached docked tab drawer smoothly along with toolbar!)
    drag = {"x": 0, "y": 0}
    active_drawer: dict[str, Any] = {"kind": None, "win": None, "close_fn": None, "width": 520, "height": 340}
    tab_buttons: dict[str, tuple[Any, dict[str, Any]]] = {}

    def sync_drawer_pos():
        dw = active_drawer.get("win")
        if not dw:
            return
        try:
            if not dw.winfo_exists():
                return
            root.update_idletasks()
            bx = root.winfo_x()
            by_top = root.winfo_y()
            bw = root.winfo_width()
            bh = root.winfo_height()
            w = int(active_drawer.get("width") or 520)
            dh = int(active_drawer.get("height") or dw.winfo_height() or 320)
            px = max(14, min(sw - w - 14, bx + (bw - w) // 2))
            # Flip flush ABOVE bar if bar is docked near bottom of screen; flush BELOW when at top!
            if by_top + bh + dh > sh - 52 and by_top - dh >= 12:
                py = by_top - dh + 1
            else:
                py = min(sh - dh - 48, by_top + bh - 1)
            dw.geometry(f"+{px}+{max(12, py)}")
        except Exception:
            pass

    def start_drag(e):
        drag["x"], drag["y"] = e.x, e.y

    def do_drag(e):
        nx, ny, snapped = _snap_window_coords(
            root.winfo_x() + e.x - drag["x"],
            root.winfo_y() + e.y - drag["y"],
            root.winfo_width(),
            root.winfo_height(),
            sw,
            sh,
        )
        outer.config(highlightbackground=C_BLUE if snapped else C_BORDER)
        root.geometry(f"+{nx}+{ny}")
        sync_drawer_pos()

    def end_drag(_e):
        outer.config(highlightbackground=C_BORDER)

    brand = tk.Label(bar, text="Runfold", font=(UI_FONT, 11, "bold"), fg=C_BLUE_INK, bg=C_BG, cursor="fleur")
    brand.pack(side="left", padx=(2, 12))
    for event, handler in [("<Button-1>", start_drag), ("<B1-Motion>", do_drag), ("<ButtonRelease-1>", end_drag)]:
        brand.bind(event, handler)
    tk.Frame(bar, bg=C_BORDER, width=1, height=18).pack(side="left", padx=(0, 9))

    # Left status cluster: recording dot + step counter + live step preview
    left_box = tk.Frame(bar, bg=C_BG, cursor="fleur")
    left_box.pack(side="left")
    left_box.bind("<Button-1>", start_drag)
    left_box.bind("<B1-Motion>", do_drag)
    left_box.bind("<ButtonRelease-1>", end_drag)

    # Smooth 2x recording indicator dot
    dot_canvas = tk.Canvas(left_box, width=16, height=16, bg=C_BG, highlightthickness=0, bd=0, cursor="fleur")
    dot_canvas.pack(side="left", padx=(2, 4))
    dot_canvas.bind("<Button-1>", start_drag)
    dot_canvas.bind("<B1-Motion>", do_drag)
    dot_canvas.bind("<ButtonRelease-1>", end_drag)

    def _make_dot_img(inner_hex: str, halo_hex: str) -> ImageTk.PhotoImage:
        img = Image.new("RGBA", (32, 32), _hex_rgba(C_BG))
        d = ImageDraw.Draw(img)
        d.ellipse([2, 2, 30, 30], fill=_hex_rgba(halo_hex))
        d.ellipse([8, 8, 24, 24], fill=_hex_rgba(inner_hex))
        return ImageTk.PhotoImage(img.resize((16, 16), Image.Resampling.LANCZOS), master=dot_canvas)

    dot_imgs = {
        "rec_on": _make_dot_img("#DC2626", "#FEE2E2"),
        "rec_dim": _make_dot_img("#EF4444", "#FEF2F2"),
        "paused": _make_dot_img("#D97706", "#FEF3C7"),
    }
    dot_canvas.create_image(0, 0, anchor="nw", image=dot_imgs["rec_on"])

    count_lbl = tk.Label(left_box, text=status_text(False, 0), fg=C_INK, bg=C_BG, font=(UI_FONT, 9, "bold"), cursor="fleur")
    count_lbl.pack(side="left", padx=(0, 6))
    count_lbl.bind("<Button-1>", start_drag)
    count_lbl.bind("<B1-Motion>", do_drag)
    count_lbl.bind("<ButtonRelease-1>", end_drag)

    step_lbl = tk.Label(left_box, text=tr("请操作目标窗口", "Switch to target app"), fg=C_MUTED, bg=C_BG, font=(UI_FONT, 8), width=16, anchor="w", cursor="fleur")
    step_lbl.pack(side="left")
    step_lbl.bind("<Button-1>", start_drag)
    step_lbl.bind("<B1-Motion>", do_drag)
    step_lbl.bind("<ButtonRelease-1>", end_drag)

    http = _LocalHttp(api_base)

    state: dict[str, Any] = {
        "paused": False,
        "modal_open": False,
        "stopping": False,
        "polling": False,
        "blink": True,
        "last_pause_icon": "pause",
        "last_branch_key": "",
        "last_switch_key": "",
        "last_var_cnt": 0,
        "active_scope": None,
        "scope_stack": [],
        "live_vars": {},
        "extract_seq": 0,
    }

    def notice(message):
        state["notice_until"] = time.monotonic() + 4
        step_lbl.config(text=message, fg=C_RED_INK)

    def post_bg(path: str, payload=None, cb=None, timeout=15.0):
        cancel = path.endswith("/cancel-live-approval")
        if not cancel:
            if state.get("busy"):
                return
            state["busy"] = True

        def complete(result):
            if cancel or state["stopping"]:
                return
            state["busy"] = False
            if result is None:
                if not active_drawer["win"]:
                    state["modal_open"] = False
                notice("操作失败，请核对步骤")
            elif cb:
                cb(result)

        def send():
            try:
                result = http.post_json(path, payload or {}, timeout=timeout)
            except Exception:
                result = None
            if not state["stopping"]:
                root.after(0, complete, result)
        threading.Thread(target=send, daemon=True).start()

    def open_tool(command):
        if state.get("busy") or state["stopping"] or state.get("save_failed"):
            return
        if state["modal_open"]:
            if active_drawer["win"]:
                command()
            return

        def ready(status):
            if not status.get("paused"):
                notice("未能暂停录制")
                return
            state.update(modal_open=True, paused=True, branch_count=status.get("branch_count", 0), restore_pause=status.get("was_paused", False),
                         recent_steps=status.get("recent_steps", []), scope_stack=status.get("scope_stack", []),
                         active_scope=status.get("active_scope"), live_vars=status.get("live_vars", {}))
            step_lbl.config(text="正在编辑步骤", fg=C_MUTED)
            command()
        post_bg("/api/tools/recorder/pause", cb=ready)

    def resume_after_modal():
        if not state["modal_open"] or active_drawer.get("win"):
            return
        state["modal_open"] = False
        if not state["stopping"] and not state.get("restore_pause"):
            post_bg("/api/tools/recorder/resume", cb=lambda st: state.update(paused=st["paused"]))

    def finish_recording():
        if state["stopping"] or state.get("busy"):
            return
        if state["modal_open"]:
            notice("请先关闭工具面板")
            return
        state["stopping"] = True
        step_lbl.config(text="正在保存…", fg=C_MUTED)

        def retry():
            state["stopping"] = False
            notice("保存未确认，请重试")
            poll_status()

        def stop():
            try:
                http.post_json("/api/tools/recorder/stop", timeout=20)
            except Exception:
                root.after(0, retry)
                return
            root.after(0, root.quit)

        threading.Thread(target=stop, daemon=True).start()

    def exit_branch():
        if state["modal_open"]:
            notice("请先关闭工具面板")
            return
        def _after_pop(res):
            depth_now = len((res or {}).get("scope_stack") or [])
            msg = f"已返回第 {depth_now} 层" if depth_now > 0 else "已退回主流程"
            step_lbl.config(text=msg, fg=C_GREEN_INK)
        post_bg("/api/tools/recorder/scope", {"action": "pop"}, _after_pop)

    def switch_if_branch():
        if state["modal_open"]:
            notice("请先关闭工具面板")
            return
        def _after_sw(res):
            sc = (res or {}).get("active_scope") or {}
            br = sc.get("branch", "")
            step_lbl.config(text=("已切到「否则」分支" if br == "else" else "已切到「满足」分支"), fg=C_AMBER_INK if br == "else" else C_BLUE_INK)
        post_bg("/api/tools/recorder/scope", {"action": "switch_branch"}, _after_sw)

    # Dynamic nested scope exit pill (pops 1 layer at a time for nested Loop / If!)
    branch_pill = CanvasPillButton(
        bar,
        text="L1·循环 · 退出本层",
        command=exit_branch,
        bg=C_GREEN_TINT,
        hover_bg="#DCFCE7",
        fg=C_GREEN_INK,
        border=C_GREEN_BORDER,
        height=28,
        radius=14,
        padx=10,
        bold=True,
    )

    # Dynamic THEN <-> ELSE toggle pill (appears ONLY when top of scope_stack is condition_if!)
    switch_branch_pill = CanvasPillButton(
        bar,
        text="切否则",
        command=switch_if_branch,
        bg=C_AMBER_TINT,
        hover_bg="#FEF3C7",
        fg=C_AMBER_INK,
        border=C_AMBER_BORDER,
        height=28,
        radius=14,
        padx=9,
        bold=True,
    )

    # ---- Tab-Docked Auto-Switching Topmost Popover Drawer Factory ----
    def _highlight_tab(active_kind: Optional[str]):
        for k, (btn, rest_style) in tab_buttons.items():
            if k == active_kind:
                btn.configure_style(
                    bg=C_BLUE_TINT,
                    hover_bg="#DBEAFE",
                    fg=C_BLUE_INK,
                    border=C_BLUE,
                    bold=True,
                )
            else:
                btn.configure_style(**rest_style)

    def close_active_drawer(resume: bool = True):
        close = active_drawer.get("close_fn")
        if close:
            close(resume)
        elif resume:
            resume_after_modal()

    def create_popover_sheet(kind: str, title: str, subtitle: str, width: int = 520,
                             accent_color: str = C_BLUE, on_close: Optional[Callable] = None):
        """Switch panels without briefly resuming the recorder between them."""
        close_active_drawer(resume=False)

        dlg = tk.Toplevel(root)
        dlg.title(f"Runfold 调试面板 · {title}")
        dlg.overrideredirect(True)
        dlg.attributes("-topmost", True)
        dlg.configure(bg=C_BG)

        root.update_idletasks()
        bx = root.winfo_x()
        bw = root.winfo_width()
        by = root.winfo_y() + root.winfo_height() - 1
        px = max(12, min(sw - width - 12, bx + (bw - width) // 2))
        dlg.geometry(f"{width}x420+{px}+{by}")

        card = tk.Frame(dlg, bg=C_BG, highlightbackground=C_BORDER_STRONG, highlightthickness=1)
        card.pack(fill="both", expand=True)

        # Seamless 2px colored top tab connector line flush with toolbar
        tk.Frame(card, bg=accent_color, height=2).pack(fill="x")

        # Clean compact header (dragging moves BOTH bar + docked drawer together!)
        hdr = tk.Frame(card, bg=C_SUB, padx=16, pady=8)
        hdr.pack(fill="x")

        tcol = tk.Frame(hdr, bg=C_SUB)
        tcol.pack(side="left", fill="x", expand=True)
        tk.Label(tcol, text=title, fg=C_INK, bg=C_SUB, font=(UI_FONT, 10, "bold"), anchor="w").pack(fill="x")
        if subtitle:
            tk.Label(tcol, text=subtitle, fg=C_MUTED, bg=C_SUB, font=(UI_FONT, 8), anchor="w").pack(fill="x", pady=(1, 0))

        def close_me(resume: bool = True):
            if active_drawer.get("win") is not dlg:
                return
            active_drawer.update(kind=None, win=None, close_fn=None)
            _highlight_tab(None)
            if on_close:
                on_close()
            if dlg.winfo_exists():
                dlg.destroy()
            if resume:
                resume_after_modal()

        dlg.bind("<Escape>", lambda _e: close_me())
        CanvasPillButton(
            hdr,
            text="",
            icon="close",
            command=close_me,
            bg=C_SUB,
            hover_bg=C_HOVER,
            fg=C_SEC,
            parent_bg=C_SUB,
            height=24,
            radius=12,
            padx=4,
            min_width=24,
        ).pack(side="right")

        tk.Frame(card, bg=C_BORDER, height=1).pack(fill="x")
        body = tk.Frame(card, bg=C_BG, padx=16, pady=12)
        body.pack(fill="both", expand=True)
        tk.Frame(card, bg=C_BORDER, height=1).pack(fill="x")
        footer = tk.Frame(card, bg=C_SUB, padx=16, pady=9)
        footer.pack(fill="x")

        active_drawer.update(kind=kind, win=dlg, width=width, close_fn=close_me)
        _highlight_tab(kind)

        def finalize_size():
            if not dlg.winfo_exists():
                return
            dlg.update_idletasks()
            req_h = min(640, max(210, card.winfo_reqheight() + 4))
            active_drawer["height"] = req_h
            root.update_idletasks()
            bx_now = root.winfo_x()
            by_top = root.winfo_y()
            bw_now = root.winfo_width()
            bh_now = root.winfo_height()
            px_now = max(14, min(sw - width - 14, bx_now + (bw_now - width) // 2))
            if by_top + bh_now + req_h > sh - 52 and by_top - req_h >= 12:
                fy = by_top - req_h + 1
            else:
                fy = min(sh - req_h - 48, by_top + bh_now - 1)
            dlg.geometry(f"{width}x{req_h}+{px_now}+{max(12, fy)}")
            _apply_google_light_glass(dlg, alpha=0.99, no_activate=False)
            dlg.lift()
            dlg.focus_force()

        return dlg, body, footer, close_me, finalize_size

    panel = RecorderPanel(
        root=root, step_lbl=step_lbl, state=state, active_drawer=active_drawer, http=http,
        create_sheet=create_popover_sheet, close_drawer=close_active_drawer,
        resume=resume_after_modal, post_bg=post_bg, notice=notice,
    )
    open_extract_popover = partial(extract.open_panel, panel)
    open_loop_list_popover = partial(loop.open_panel, panel)
    open_vision_popover = partial(conditions.open_panel, panel)
    open_data_var_popover = partial(variables.open_panel, panel)
    open_mobile_popover = partial(phone.open_panel, panel)

    def quick_image_click():
        close_active_drawer(resume=False)
        root.withdraw()

        def _on_cropped(res: dict[str, Any]):
            if res.get("cancelled") or not res.get("filename"):
                root.deiconify()
                resume_after_modal()
                return
            fname = res["filename"]
            rg = res.get("region") or {}
            cx = int(rg.get("left", 0)) + int(rg.get("width", 0)) // 2
            cy = int(rg.get("top", 0)) + int(rg.get("height", 0)) // 2
            step = {
                "name": f"找图点击「{fname.replace('.png', '')}」",
                "type": "image_click",
                "params": {"template": fname, "confidence": 0.82, "timeout_sec": 8, "button": "left", "clicks": 1},
            }

            def _commit():
                try:
                    http.post_json(
                        "/api/tools/recorder/insert-step",
                        {"steps": [step], "live_click_only": True, "live_click_x": cx, "live_click_y": cy},
                        timeout=10.0,
                    )
                    root.after(0, lambda fn=fname: step_lbl.config(text=f"已点「{fn[:12]}」", fg=C_GREEN_INK))
                except Exception as err:
                    root.after(0, lambda e=str(err): step_lbl.config(text=f"找图失败: {e[:14]}", fg=C_RED_INK))
                finally:
                    root.after(0, lambda: (root.deiconify(), resume_after_modal()))

            threading.Thread(target=_commit, daemon=True).start()

        open_inline_cropper(root, _on_cropped, save_name=f"btn_{int(time.time()) % 10000}")

    def open_steps():
        if active_drawer["kind"] == "steps":
            close_active_drawer()
            return
        stack = state["scope_stack"]
        branch = {"loop": "循环内", "then": "条件满足", "else": "否则"}
        path = "  /  ".join(["主流程"] + [branch.get(f["branch"], "子步骤") for f in stack])
        _dlg, body, footer, _close, resize = create_popover_sheet(
            "steps", "最近步骤", path, width=480)
        recent = state["recent_steps"]
        if not recent:
            tk.Label(body, bg=C_BG, fg=C_MUTED, text="切到目标窗口，点击或输入即可录制", pady=14).pack()
        for index, step in enumerate(recent, max(1, state["branch_count"] - len(recent) + 1)):
            selected = step is recent[-1]
            bg = C_BLUE_TINT if selected else C_BG
            row = tk.Frame(body, bg=bg, padx=8, pady=4)
            row.pack(fill="x", pady=1)
            tk.Label(row, text=f"{index:02}", font=("Consolas", 10), fg=C_BLUE_INK if selected else C_MUTED, bg=bg).pack(side="left")
            tk.Label(row, text=step["name"].replace("\n", " ")[:31], font=(UI_FONT, 9),
                     bg=bg, fg=C_INK, anchor="w").pack(side="left", padx=12)

        def insert(name, kind, params):
            close_active_drawer(resume=False)
            if kind == "wait":
                name = f"等待 {name}"
            post_bg("/api/tools/recorder/insert-step",
                    {"steps": [{"name": name, "type": kind, "params": params}]},
                    lambda _: resume_after_modal())

        def choices(label, options):
            row = tk.Frame(body, bg=C_BG)
            row.pack(fill="x", pady=(10, 0))
            tk.Label(row, text=label, font=(UI_FONT, 8), fg=C_SEC, bg=C_BG, width=9, anchor="w").pack(side="left")
            for name, kind, params in options:
                CanvasPillButton(row, text=name, bg=C_SUB, border=C_BORDER, radius=8,
                                 command=lambda n=name, k=kind, p=params: insert(n, k, p)).pack(side="left", padx=3)

        tk.Frame(body, bg=C_BORDER, height=1).pack(fill="x", pady=(10, 0))
        choices("插入等待", [(f"{ms / 1000:g} 秒", "wait", {"ms": ms, "smart_wait": False})
                             for ms in (500, 1000, 2000, 5000)])
        if any(f["branch"] == "loop" for f in stack):
            choices("循环控制", [("跳过本轮", "loop_control", {"action": "continue"}),
                                 ("结束循环", "loop_control", {"action": "break"})])
        tk.Label(footer, text="插入后仅在回放时执行", bg=C_SUB, fg=C_MUTED, font=(UI_FONT, 8)).pack(side="left")
        if state["live_vars"]:
            suggest, action = "填入变量", lambda: open_data_var_popover(True)
        elif recent and recent[-1]["type"] == "mouse_click":
            suggest, action = "提取结果", open_extract_popover
        else:
            suggest, action = "添加条件", open_vision_popover
        CanvasPillButton(footer, text=suggest, icon="spark", command=action, bg=C_BLUE_TINT,
                         fg=C_BLUE_INK, parent_bg=C_SUB, radius=8).pack(side="right")
        resize()

    def toggle_pause():
        if state.get("save_failed"):
            return
        if state["modal_open"]:
            notice("请先关闭工具面板")
            return
        path = "resume" if state["paused"] else "pause"
        post_bg("/api/tools/recorder/" + path, cb=lambda st: state.update(paused=st["paused"]))

    def undo():
        if state["modal_open"]:
            notice("请先关闭工具面板")
            return
        post_bg("/api/tools/recorder/undo")

    def sync_pill_size():
        root.update_idletasks()
        nw = outer.winfo_reqwidth()
        nh = outer.winfo_reqheight()
        if nw != root.winfo_width() or nh != root.winfo_height():
            nx = min(root.winfo_x(), max(0, sw - nw - 8))
            ny = min(root.winfo_y(), max(0, sh - nh - 48))
            root.geometry(f"{nw}x{nh}+{nx}+{ny}")
            sync_drawer_pos()

    def toggle_tools(force=None):
        want = (not tools_open["value"]) if force is None else bool(force)
        if want == tools_open["value"]:
            return
        tools_open["value"] = want
        if want:
            tools_sep.pack(fill="x", padx=10)
            tools.pack(fill="x")
            tools_toggle_btn.configure_style(text=tr("收起", "Hide"), bg=C_BLUE_TINT, fg=C_BLUE_INK, border=C_BLUE_BORDER)
        else:
            if active_drawer.get("win"):
                close_active_drawer(resume=True)
            tools.pack_forget()
            tools_sep.pack_forget()
            tools_toggle_btn.configure_style(text=tr("工具 ▾", "Tools ▾"), bg=C_SUB, fg=C_SEC, border=C_BORDER)
        sync_pill_size()

    CanvasPillButton(bar, text=tr("完成", "Finish"), icon="check", command=finish_recording, height=27, radius=13,
                     padx=10, bg=C_BLUE, hover_bg=C_BLUE_HOVER, fg="#FFFFFF", bold=True).pack(side="right")
    pause_btn = CanvasPillButton(bar, text=tr("暂停", "Pause"), icon="pause", command=toggle_pause,
                                 fg=C_SEC, height=27, radius=13, padx=9)
    pause_btn.pack(side="right", padx=3)
    CanvasPillButton(bar, text=tr("撤销", "Undo"), icon="undo", command=undo, height=27, radius=8,
                     fg=C_SEC, padx=7).pack(side="right")
    tools_toggle_btn = CanvasPillButton(
        bar, text=tr("工具 ▾", "Tools ▾"), command=toggle_tools, height=27, radius=10,
        bg=C_SUB, hover_bg=C_HOVER, fg=C_SEC, border=C_BORDER, padx=9,
    )
    tools_toggle_btn.pack(side="right", padx=(6, 4))

    def tool(kind, text, icon, command):
        style = dict(bg=C_BG, hover_bg=C_MUTED_BG, fg=C_SEC, border=C_BG, bold=False)
        btn = CanvasPillButton(tools, text=text, icon=icon, command=lambda: open_tool(command),
                               icon_color=C_BLUE_INK, height=26, radius=10, padx=8, **style)
        btn.pack(side="left", expand=True)
        tab_buttons[kind] = (btn, style)
        return btn

    tool("steps", tr("步骤", "Steps"), "spark", open_steps)
    tk.Frame(tools, height=17, width=1, bg=C_BORDER).pack(side="left", padx=4)
    tool("extract", tr("提取", "Extract"), "extract", open_extract_popover)
    vars_btn = tool("vars", tr("变量", "Variables"), "pool", lambda: open_data_var_popover(bool(state["live_vars"])))
    tool("crop", tr("找图点击", "Image click"), "crop", quick_image_click)
    tool("loop_list", tr("循环", "Loop"), "loop", open_loop_list_popover)
    tool("vision", tr("条件", "Condition"), "eye", open_vision_popover)
    tool("mobile", tr("手机协助", "Phone"), "phone", open_mobile_popover)

    # Apply Win11 rounded shadow + true WS_EX_NOACTIVATE (never closes target popups!)
    root.update_idletasks()
    w0 = outer.winfo_reqwidth()
    h0 = outer.winfo_reqheight()
    root.geometry(f"{w0}x{h0}+{max(12, (sw - w0) // 2)}+12")
    _apply_google_light_glass(root, alpha=0.96, no_activate=True)

    # Keep only one status request in flight.
    def poll_status():
        if state["stopping"]:
            return
        if not state["polling"]:
            state["polling"] = True

            def _fetch():
                try:
                    st = http.get_json("/api/tools/recorder/status?compact=true", timeout=2.5)
                    if not st.get("recording"):
                        state["stopping"] = True
                        root.after(0, root.quit)
                        return

                    def _apply():
                        if state["stopping"]:
                            return
                        if st.get("save_failed"):
                            count_lbl.config(text=f"待保存 · {st['step_count']} 步")
                            notice(tr("保存失败，点完成重试", "Save failed. Retry Finish."))
                            state["save_failed"] = True
                            return
                        p = bool(st.get("paused"))
                        state["paused"] = p
                        state["blink"] = not state["blink"]
                        cnt = int(st.get("step_count", 0))
                        last = str(st.get("last_step", "") or tr("请操作目标窗口", "Switch to target app"))
                        scope = st.get("active_scope")
                        sstack = st.get("scope_stack") or ([] if not scope else [scope])
                        lvars = st.get("live_vars") or {}
                        state["active_scope"] = scope
                        state["scope_stack"] = sstack
                        state["live_vars"] = lvars

                        count_lbl.config(text=status_text(p, cnt))
                        if not state["modal_open"] and time.monotonic() >= state.get("notice_until", 0):
                            step_lbl.config(text=last[:21 if ENGLISH else 14], fg=C_AMBER_INK if p else C_MUTED)

                        dot_canvas.delete("all")
                        if p:
                            dot_canvas.create_image(0, 0, anchor="nw", image=dot_imgs["paused"])
                        else:
                            dot_canvas.create_image(0, 0, anchor="nw", image=dot_imgs["rec_on" if state["blink"] else "rec_dim"])

                        want_icon = "play" if p else "pause"
                        if state["last_pause_icon"] != want_icon:
                            state["last_pause_icon"] = want_icon
                            pause_btn.configure_style(icon=want_icon, text=tr("继续", "Resume") if p else tr("暂停", "Pause"))

                        # Dynamic nested scope breadcrumb + exit-1-layer pill (redraw ONLY when changed!)
                        sdepth = len(sstack)
                        top_br = str(scope.get("branch", "")) if scope else ""
                        top_lbl = str(scope.get("label", ""))[:10] if scope else ""
                        bkey = f"{sdepth}:{top_br}:{top_lbl}" if sdepth > 0 else ""
                        if bkey != state["last_branch_key"]:
                            state["last_branch_key"] = bkey
                            if bkey:
                                exit_word = "退出本层" if sdepth > 1 else "退出"
                                if top_br == "loop":
                                    branch_pill.configure_style(
                                        text=f"L{sdepth}·{top_lbl or '循环'} {exit_word}",
                                        bg=C_GREEN_TINT,
                                        hover_bg="#DCFCE7",
                                        fg=C_GREEN_INK,
                                        border=C_GREEN_BORDER,
                                    )
                                else:
                                    is_else = top_br == "else"
                                    branch_pill.configure_style(
                                        text=f"L{sdepth}·{'否则' if is_else else '满足'} {exit_word}",
                                        bg=C_AMBER_TINT if is_else else C_BLUE_TINT,
                                        hover_bg="#FEF3C7" if is_else else "#DBEAFE",
                                        fg=C_AMBER_INK if is_else else C_BLUE_INK,
                                        border=C_AMBER_BORDER if is_else else C_BLUE_BORDER,
                                    )
                                if not branch_pill.canvas.winfo_ismapped():
                                    branch_pill.pack(side="left", after=left_box, padx=(4, 0))
                            elif branch_pill.canvas.winfo_ismapped():
                                branch_pill.pack_forget()

                        # Dynamic THEN <-> ELSE 1-click toggle pill when top frame is `condition_if`!
                        sw_key = top_br if top_br in ("then", "else") else ""
                        if sw_key != state["last_switch_key"]:
                            state["last_switch_key"] = sw_key
                            if sw_key:
                                switch_branch_pill.configure_style(
                                    text=("切满足" if sw_key == "else" else "切否则"),
                                    bg=C_BLUE_TINT if sw_key == "else" else C_AMBER_TINT,
                                    hover_bg="#DBEAFE" if sw_key == "else" else "#FEF3C7",
                                    fg=C_BLUE_INK if sw_key == "else" else C_AMBER_INK,
                                    border=C_BLUE_BORDER if sw_key == "else" else C_AMBER_BORDER,
                                )
                                if not switch_branch_pill.canvas.winfo_ismapped():
                                    anchor_w = branch_pill.canvas if branch_pill.canvas.winfo_ismapped() else left_box
                                    switch_branch_pill.pack(side="left", after=anchor_w, padx=(3, 0))
                            elif switch_branch_pill.canvas.winfo_ismapped():
                                switch_branch_pill.pack_forget()

                        # Dynamic extracted-vars pill (redraw ONLY when count changed!)
                        vcnt = len(lvars)
                        if vcnt != state["last_var_cnt"]:
                            state["last_var_cnt"] = vcnt
                            vars_btn.configure_style(text=tr("变量", "Variables") + (f" {vcnt}" if vcnt else ""))

                        sync_pill_size()

                    root.after(0, _apply)
                except Exception:
                    pass
                finally:
                    state["polling"] = False

            threading.Thread(target=_fetch, daemon=True).start()
        if not state["stopping"]:
            state["poll_timer"] = root.after(450, poll_status)

    state["poll_timer"] = root.after(300, poll_status)
    try:
        root.mainloop()
    finally:
        state["stopping"] = True
        try:
            root.after_cancel(state["poll_timer"])
        except (tk.TclError, ValueError):
            pass
        http.close()
        try:
            root.destroy()
        except Exception:
            pass


# ============================================================================
# 3. Always-On-Top Floating Debug Toolbox (Anti-Aliased White Card)
# ============================================================================

def main_toolbox_light(api_base: str, initial_workflow_id: str = "") -> None:
    """Clean white anti-aliased floating debug & quick-record toolbox."""
    ensure_dpi_aware()
    import tkinter as tk

    root = tk.Tk()
    root.title("Runfold 悬浮工具")
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.configure(bg=C_BG)

    sw = root.winfo_screenwidth()
    sh = root.winfo_screenheight()
    tw, th = 316, 178
    root.geometry(f"{tw}x{th}+{sw - tw - 24}+{sh - th - 96}")

    outer = tk.Frame(root, bg=C_BG, highlightbackground=C_BORDER, highlightthickness=1)
    outer.pack(fill="both", expand=True)

    hdr = tk.Frame(outer, bg=C_SUB, padx=12, pady=8, cursor="fleur")
    hdr.pack(fill="x")
    drag = {"x": 0, "y": 0}
    hdr.bind("<Button-1>", lambda e: drag.update(x=e.x, y=e.y))
    hdr.bind("<B1-Motion>", lambda e: root.geometry(f"+{root.winfo_x() + e.x - drag['x']}+{root.winfo_y() + e.y - drag['y']}"))

    tk.Label(hdr, text="Runfold 悬浮调试", fg=C_INK, bg=C_SUB, font=(UI_FONT, 9, "bold"), cursor="fleur").pack(side="left")
    CanvasPillButton(hdr, "", root.quit, icon="close", bg=C_SUB, hover_bg=C_HOVER, fg=C_SEC, parent_bg=C_SUB, height=22, radius=11, padx=4, min_width=22).pack(side="right")

    tk.Frame(outer, bg=C_BORDER, height=1).pack(fill="x")
    body = tk.Frame(outer, bg=C_BG, padx=12, pady=10)
    body.pack(fill="both", expand=True)

    st_lbl = tk.Label(body, text="状态：就绪", fg=C_SEC, bg=C_BG, font=(UI_FONT, 8), anchor="w")
    st_lbl.pack(fill="x", pady=(0, 8))

    state = {"wf_id": initial_workflow_id, "run_id": "", "recording": False}

    http = _LocalHttp(api_base)

    def post_bg(path: str, payload: Optional[dict] = None):
        def _go():
            try:
                http.post_json(path, payload or {}, timeout=4.0)
            except Exception:
                pass
        threading.Thread(target=_go, daemon=True).start()

    row1 = tk.Frame(body, bg=C_BG)
    row1.pack(fill="x", pady=(0, 6))

    CanvasPillButton(
        row1,
        "运行流程",
        icon="play",
        command=lambda: state["wf_id"] and post_bg(f"/api/workflows/{state['wf_id']}/run", {}),
        bg=C_BLUE,
        hover_bg=C_BLUE_HOVER,
        fg="#FFFFFF",
        height=30,
        radius=15,
        padx=14,
        bold=True,
    ).pack(side="left", padx=(0, 6))

    CanvasPillButton(
        row1,
        "急停 F12",
        icon="stop",
        command=lambda: post_bg("/api/runs/stop-all"),
        bg=C_RED_TINT,
        hover_bg="#FEE2E2",
        fg=C_RED_INK,
        border=C_RED_BORDER,
        height=30,
        radius=15,
        padx=12,
        bold=True,
    ).pack(side="left")

    row2 = tk.Frame(body, bg=C_BG)
    row2.pack(fill="x")

    rec_btn = CanvasPillButton(
        row2,
        "开始录制",
        command=lambda: post_bg(
            "/api/tools/recorder/stop" if state["recording"] else "/api/tools/recorder/start",
            {} if state["recording"] else {"target_workflow_id": state["wf_id"], "show_pill": True},
        ),
        bg=C_SUB,
        hover_bg=C_MUTED_BG,
        fg=C_INK,
        border=C_BORDER,
        height=28,
        radius=14,
        padx=12,
    )
    rec_btn.pack(side="left", padx=(0, 6))

    CanvasPillButton(
        row2,
        "单步",
        command=lambda: state["run_id"] and post_bg(f"/api/runs/{state['run_id']}/step-over"),
        bg=C_SUB,
        hover_bg=C_MUTED_BG,
        fg=C_SEC,
        border=C_BORDER,
        height=28,
        radius=14,
        padx=12,
    ).pack(side="left")

    _apply_google_light_glass(root, alpha=0.97, no_activate=True)

    def poll():
        def _f():
            try:
                ws = http.get_json("/api/tools/widget-state", timeout=2.5)
                wfs = ws.get("workflows") or []
                if not state["wf_id"] and wfs:
                    state["wf_id"] = wfs[0]["id"]
                runs = ws.get("active_runs") or []
                rec = ws.get("recorder") or {}
                state["run_id"] = runs[0]["run_id"] if runs else ""
                state["recording"] = bool(rec.get("recording"))

                def _u():
                    if runs:
                        st_lbl.config(text=f"执行中：{runs[0].get('current_step_name', '')[:20]}", fg=C_BLUE_INK)
                    elif state["recording"]:
                        st_lbl.config(text=f"录制中：{rec.get('step_count', 0)} 步", fg=C_RED_INK)
                    else:
                        st_lbl.config(text="状态：就绪 · 随时运行或录制", fg=C_SEC)
                    rec_btn.configure_style(text="完成录制" if state["recording"] else "开始录制")

                root.after(0, _u)
            except Exception:
                pass

        threading.Thread(target=_f, daemon=True).start()
        root.after(650, poll)

    root.after(200, poll)
    try:
        root.mainloop()
    finally:
        http.close()
        try:
            root.destroy()
        except Exception:
            pass
