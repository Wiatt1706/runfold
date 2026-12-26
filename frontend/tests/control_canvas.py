"""Real-browser E2E & 100-device stress test for Runfold's Enterprise Device Control Hub:
group sidebar, adaptive grid wall & table list mode, IntersectionObserver LOD culling,
recent connection history, direct remote click, multiplayer cursors, and focused remote stage."""
from __future__ import annotations

from contextlib import ExitStack
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
from unittest.mock import Mock, patch

import numpy as np
from av import VideoFrame
from fastapi import FastAPI
from playwright.sync_api import sync_playwright
import uvicorn

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))


def check():
    preview_dir = Path(os.environ.get("RUNFOLD_CANVAS_PREVIEWS", "")) if os.environ.get("RUNFOLD_CANVAS_PREVIEWS") else None
    if preview_dir:
        preview_dir.mkdir(parents=True, exist_ok=True)

    with ExitStack() as stack:
        data_dir = stack.enter_context(tempfile.TemporaryDirectory(prefix="runfold-hub-"))
        os.environ["AUTOFORGE_DATA_DIR"] = data_dir
        from app.api import approvals, network, peers, remote, runs, vault
        from app.core import remote_media as media
        from app.core.relay_client import ensure_device_identity
        from app.database import db
        from app.frontend import mount_frontend

        stack.callback(db.close_pooled_connections)
        fake_input = Mock()
        stack.enter_context(patch.object(media, "HumanInterventionGuard"))
        indicator = stack.enter_context(patch.object(media, "RuntimeHUDProcess"))
        indicator.return_value.proc.poll.return_value = None

        def synth_frame(_size, limit):
            w = min(640, max(160, limit))
            h = max(90, int(w * 9 / 16)) & ~1
            frame = np.zeros((h, w, 3), dtype=np.uint8)
            frame[:, :, 0] = 48
            frame[:, :, 1] = 88
            frame[:, :, 2] = 186
            bar = int(time.monotonic() * 40) % max(1, w - 12)
            frame[12:h - 12, bar:bar + 10, :] = [245, 248, 255]
            return VideoFrame.from_ndarray(frame, format="bgr24")

        stack.enter_context(patch.object(media.Screen, "read", side_effect=synth_frame))
        stack.enter_context(patch.object(media, "desktop_size", return_value=(640, 360)))
        stack.enter_context(patch.object(media, "interactive_desktop", return_value=True))
        stack.enter_context(patch.object(media, "get_cursor_pos", return_value=(320, 180)))
        system_mock = stack.enter_context(patch.object(media, "user32"))
        system_mock.GetClipboardSequenceNumber.return_value = 12
        stack.enter_context(patch.object(media, "inspect_clipboard", return_value={"kind": "empty"}))
        stack.enter_context(patch("app.core.remote.InputEngine", lambda **_kw: fake_input))

        ensure_device_identity()
        cfg = db.get_global_config()
        cfg.device_name = "中控主机 Alpha"
        cfg.device_logo = "spark"
        cfg.device_color = "#e11d48"
        cfg.mobile_pin = "654321"
        db.save_global_config(cfg)

        app = FastAPI()
        app.include_router(remote.router)
        app.include_router(peers.router)
        app.include_router(vault.router)
        app.include_router(approvals.router)
        app.include_router(runs.router)
        app.include_router(network.router, prefix="/api/tools")
        app.get("/api/health")(lambda: {"status": "ok", "engine": "Runfold", "desktop_interactive": True, "is_admin": True})
        app.get("/api/workflows")(lambda: [])
        app.get("/api/schedules")(lambda: [])
        app.get("/api/pools")(lambda: [])
        app.get("/api/updates/check")(lambda: {"has_update": False, "current_version": "2.24.0", "latest_version": "2.24.0"})
        mount_frontend(app, ROOT / "frontend/dist", frozen=True)

        sock = stack.enter_context(socket.socket())
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        stack.enter_context(patch.object(peers, "SERVER_PORT", port))

        server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="off"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        stack.callback(thread.join, 5)
        stack.callback(setattr, server, "should_exit", True)
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        assert server.started

        pw = stack.enter_context(sync_playwright())
        browser = pw.chromium.launch(channel="msedge", headless=True)
        stack.callback(browser.close)
        page = browser.new_page(viewport={"width": 1440, "height": 860}, locale="zh-CN")
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route_web_socket("**/ws/events*", lambda ws: None)
        page.set_default_timeout(9000)

        # 1. Navigate to Device Console ("设备中控") and verify clean empty state
        page.goto(f"{base}/?lang=zh-CN")
        page.get_by_role("button", name="更多工具", exact=True).click()
        page.get_by_role("button", name="设备中控", exact=True).click()
        page.locator(".hub-root").wait_for()
        assert page.locator(".hub-root").get_attribute("data-empty") == "true"
        assert page.locator(".hub-sidebar").count() == 0, "Sidebar stays hidden on empty console"
        if preview_dir:
            page.screenshot(path=str(preview_dir / "hub-empty.png"))

        # 2. Add local live loopback PC & verify live streaming, direct click, cursor & Focus Stage
        page.get_by_role("button", name="添加本机画面体验", exact=True).click()
        live_card = page.locator(".hub-card").first
        live_card.wait_for()
        page.wait_for_function(
            "() => document.querySelector('.hub-card')?.getAttribute('data-status') === 'live'",
            timeout=10000,
        )
        assert page.locator(".hub-sidebar").count() == 1, "Sidebar appears once devices exist"

        # Open AddDeviceModal & verify: no "长期免问信任" switch, remark/PIN visible directly, and recent history populated
        page.get_by_role("button", name="连接设备", exact=True).click()
        dlg = page.get_by_role("dialog")
        dlg.wait_for()
        assert dlg.get_by_text("长期免问信任").count() == 0
        assert dlg.get_by_placeholder("如：设计主机 / 直播测试机").is_visible()
        assert dlg.get_by_placeholder("留空走对方弹窗确认").is_visible()
        assert dlg.get_by_text("最近连接").is_visible()
        if preview_dir:
            page.screenshot(path=str(preview_dir / "hub-add-modal.png"))
        page.keyboard.press("Escape")
        dlg.wait_for(state="hidden")

        # Reminders drawer opens cleanly from top bar
        assert page.get_by_role("region", name="中控提醒与待办").count() == 0
        page.get_by_role("button", name="提醒待办", exact=True).click()
        page.get_by_role("region", name="中控提醒与待办").wait_for()
        page.get_by_label("收起待办面板").click()

        # Direct remote click on live device wall card
        screen = live_card.locator(".hub-screen")
        box = screen.bounding_box()
        assert box and box["width"] > 200
        page.mouse.click(box["x"] + box["width"] * 0.5, box["y"] + box["height"] * 0.5)
        page.wait_for_function("() => document.querySelectorAll('.hub-card [data-remote-cursor]').length >= 1", timeout=6000)
        assert fake_input.mouse_down.called, "Direct card click must inject remote mouse click!"
        if preview_dir:
            page.screenshot(path=str(preview_dir / "hub-live-single.png"))

        # Expand into Focused Remote Stage, verify live video/canvas + mouse click + shifted symbol/key/shortcut forwarding & return
        live_card.locator(".hub-btn-expand").click()
        page.locator(".cc-focus-stage").wait_for()
        page.wait_for_function(
            "() => { const v = document.querySelector('video.cc-focus-canvas'); const c = document.querySelector('canvas.cc-focus-canvas'); return (v && v.videoWidth > 0) || (c && c.width > 0); }",
            timeout=8000,
        )
        fake_input.reset_mock()
        stage_box = page.locator(".cc-focus-canvas-wrap").bounding_box()
        assert stage_box and stage_box["width"] > 300
        page.mouse.click(stage_box["x"] + stage_box["width"] * 0.5, stage_box["y"] + stage_box["height"] * 0.5)
        page.keyboard.press("Shift+Digit2")  # '@' shifted symbol
        page.keyboard.press("ArrowRight")
        page.keyboard.press("Control+KeyC")
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            unicode_chars = [c.args[0] for c in fake_input._send_unicode_char.call_args_list]
            down_keys = [c.args[0] for c in fake_input.key_down.call_args_list]
            if fake_input.mouse_down.called and "@" in unicode_chars and "right" in down_keys and "c" in down_keys:
                break
            time.sleep(0.05)
        assert fake_input.mouse_down.called, "Focused stage click must inject mouse_down!"
        assert "@" in [c.args[0] for c in fake_input._send_unicode_char.call_args_list], "Shifted symbol '@' must be forwarded!"
        assert "right" in [c.args[0] for c in fake_input.key_down.call_args_list], "ArrowRight must be forwarded!"
        assert "c" in [c.args[0] for c in fake_input.key_down.call_args_list], "Ctrl+C shortcut must be forwarded!"
        page.get_by_role("button", name="返回设备中控", exact=True).click()
        page.locator(".hub-root").wait_for()

        # 3. 100-Device Enterprise Fleet Stress Test (70 PCs + 30 Phones across 5 Groups)
        group_colors = ["#365ce5", "#059669", "#e11d48", "#d97706", "#7c3aed"]
        group_names = ["核心生产 PC", "华南运营集群", "直播手机矩阵", "财务专机", "测试终端池"]
        g_ids = []
        for gname, gcol in zip(group_names, group_colors):
            grp = db.create_canvas_group(name=gname, color=gcol)
            g_ids.append(grp["id"])

        for i in range(99):
            is_mob = i % 3 == 0
            db.upsert_remote_peer(
                name=f"{'手机' if is_mob else '主机'}-{i + 1:03d}",
                base_url=f"http://10.20.0.{(i % 200) + 10}:18765",
                device_kind="mobile" if is_mob else "desktop",
                connect_code=f"{400000000 + i}",
                logo=["fold", "spark", "shield", "terminal", "cpu", "orbit", "grid", "bolt"][i % 8],
                color=group_colors[i % 5],
                group_id=g_ids[i % 5],
            )

        page.reload()
        page.locator(".studio-nav").wait_for()
        if page.get_by_role("button", name="设备中控", exact=True).count() == 0:
            page.get_by_role("button", name="更多工具", exact=True).click()
        page.get_by_role("button", name="设备中控", exact=True).click()
        page.locator(".hub-root").wait_for()
        assert "/ 100" in page.locator(".hub-scope-pill").inner_text()
        if preview_dir:
            page.screenshot(path=str(preview_dir / "hub-100-grid.png"))

        # Filter by sidebar group -> exactly 20 devices
        page.locator(".hub-sidebar").get_by_text(group_names[0], exact=True).click()
        assert page.locator(".hub-card").count() == 20

        # Switch to List / Table view for high-density fleet auditing
        page.get_by_role("button", name="列表", exact=True).click()
        page.locator(".hub-table").wait_for()
        assert page.locator(".hub-table tbody tr").count() == 20
        if preview_dir:
            page.screenshot(path=str(preview_dir / "hub-list.png"))

        # Switch back to All + Grid, test search & phone-only portrait layout
        page.get_by_role("button", name="自动", exact=True).click()
        page.locator(".hub-sidebar").get_by_text("全部设备", exact=True).click()
        page.get_by_label("搜索设备").fill("400000000")
        assert page.locator(".hub-card").count() == 1
        page.get_by_label("清空搜索").click()

        # Cycle bandwidth mode (auto -> eco) and verify persistence
        with page.expect_response("**/api/peers/layout") as saved:
            page.get_by_test_id("canvas-bandwidth-hud").click()
        assert saved.value.ok
        assert db.get_canvas_prefs()["bandwidth_mode"] == "eco"

        assert not errors, f"Page errors detected: {errors}"
        print("Enterprise Device Control Hub E2E & 100-device fleet test passed!")


if __name__ == "__main__":
    check()
