"""Real-browser E2E & 100-device stress test for Runfold's upgraded Control Canvas,
Sunlogin pairing, persistent trust, multiplayer colored cursors, LOD bandwidth culling,
and seamless single-device remote focus stage."""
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
        data_dir = stack.enter_context(tempfile.TemporaryDirectory(prefix="runfold-canvas-"))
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

        # Configure custom device Logo + Color + Sunlogin code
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

        # 1. Verify Settings custom Logo & Color & Live Remote Cursor Preview
        page.goto(f"{base}/?lang=zh-CN")
        page.get_by_role("button", name="系统设置", exact=True).click()
        page.get_by_role("button", name="远程与通知", exact=True).click()
        page.get_by_text("设备标识与远程光标样式", exact=True).wait_for()
        page.locator("[data-remote-cursor='preview']").wait_for()
        if preview_dir:
            page.screenshot(path=str(preview_dir / "settings-identity.png"))
        page.keyboard.press("Escape")

        # 2. Navigate to upgraded Control Canvas ("中控画布")
        page.get_by_role("button", name="中控画布", exact=True).click()
        page.locator(".cc-root").wait_for()
        # Verify empty-state lock: minimap gone, dock hidden, scrollbars hidden, canvas locked while 0 devices!
        assert page.locator(".cc-minimap").count() == 0, "Minimap must be removed!"
        assert page.locator(".cc-dock").count() == 0, "Bottom tool dock must be hidden on empty canvas!"
        assert page.locator(".cc-scrollbar-h").count() == 0 and page.locator(".cc-scrollbar-v").count() == 0, (
            "Scrollbars must be hidden when 0 devices are connected!"
        )
        assert page.locator(".cc-root").get_attribute("data-empty") == "true"
        if preview_dir:
            page.screenshot(path=str(preview_dir / "canvas-empty.png"))

        # 2b. Test Interactive Showcase Demo Mode ("体验演示模式") & capture screenshot!
        page.get_by_role("button", name="体验演示模式", exact=True).click()
        page.wait_for_function(
            "() => document.querySelectorAll('.cc-device-card[data-status=\"live\"]').length >= 6",
            timeout=8000,
        )
        page.wait_for_timeout(450)
        if preview_dir:
            page.screenshot(path=str(preview_dir / "canvas-demo.png"))
        # Verify canvas pan drag & release never triggers origX null crash!
        stage_box = page.locator(".cc-stage").bounding_box()
        assert stage_box
        page.mouse.move(stage_box["x"] + 80, stage_box["y"] + 160)
        page.mouse.down()
        page.mouse.move(stage_box["x"] + 180, stage_box["y"] + 210, steps=6)
        page.mouse.up()
        page.wait_for_timeout(120)
        # Verify Reminders Inbox ("提醒待办") slides out cleanly with NO blurred backdrop when clicked!
        assert page.get_by_role("region", name="中控提醒与待办").count() == 0, "Inbox must never auto-open!"
        page.get_by_role("button", name="提醒待办", exact=True).click()
        page.get_by_role("region", name="中控提醒与待办").wait_for()
        page.wait_for_timeout(260)
        if preview_dir:
            page.screenshot(path=str(preview_dir / "canvas-inbox.png"))
        page.get_by_label("收起待办面板").click()
        # Verify Space hold smoothly slides dock tool to Hand and release returns to Select!
        page.keyboard.down("Space")
        page.wait_for_function("() => document.querySelector('.cc-tool-pair')?.getAttribute('data-active') === 'hand'", timeout=3000)
        page.keyboard.up("Space")
        page.wait_for_function("() => document.querySelector('.cc-tool-pair')?.getAttribute('data-active') === 'select'", timeout=3000)
        # Exit Demo Mode cleanly back to real empty canvas
        page.get_by_title("退出多机协同演示模式").click()
        page.wait_for_function("() => document.querySelector('.cc-root')?.getAttribute('data-empty') === 'true'", timeout=4000)

        # 3. Add local live loopback PC via one-click button & verify real live streaming + click + cursor + focus stage!
        page.get_by_role("button", name="添加本机画面体验", exact=True).click()
        live_card = page.locator(".cc-device-card").first
        live_card.wait_for()
        page.wait_for_function(
            "() => document.querySelector('.cc-device-card')?.getAttribute('data-status') === 'live'",
            timeout=10000,
        )
        # Verify NO top blue banner and NO duplicate web floating pill exist (unified Windows native HUD handles presence)
        assert page.get_by_text("远端设备正在控制主屏幕").count() == 0, "Top blue banner must be removed!"
        assert page.get_by_test_id("remote-presence-pill").count() == 0, "Duplicate web presence pill must be removed!"
        # Verify Apple HIG bottom dock, subtle scrollbars, zero bulky zoom bar, and 1:1 non-scaled .cc-world (zero blurry text!)
        assert page.locator(".cc-dock").count() == 1, "Bottom tool dock must appear when devices exist!"
        assert page.locator(".cc-scrollbar-h").count() == 1 and page.locator(".cc-scrollbar-v").count() == 1
        assert page.locator(".cc-zoom-val").count() == 0, "Bulky zoom widget must be removed!"
        world_transform = page.locator(".cc-world").evaluate("el => getComputedStyle(el).transform")
        assert world_transform == "none", f"1:1 screen-space world must never CSS-scale text, got: {world_transform}"

        # Re-add self via redesigned AddDeviceModal from bottom dock '+' button & verify zero white-screen crash!
        page.locator(".cc-dock-add-btn").click()
        page.get_by_role("dialog").wait_for()
        # Verify no redundant manual device-type selector exists in redesigned modal
        assert page.get_by_role("dialog").get_by_text("终端类型", exact=True).count() == 0
        if preview_dir:
            page.screenshot(path=str(preview_dir / "add-device-modal.png"))
        page.get_by_role("button", name="添加本机画面", exact=True).click()
        page.wait_for_function(
            "() => document.querySelector('.cc-device-card')?.getAttribute('data-status') === 'live'",
            timeout=10000,
        )

        # Open redesigned Remote Access modal ("远程互联与授权") and capture preview screenshot!
        page.get_by_role("button", name="远程互联", exact=True).click()
        page.get_by_role("dialog", name="远程互联与授权").wait_for()
        page.locator(".dc-device-row").first.wait_for()
        if preview_dir:
            page.screenshot(path=str(preview_dir / "device-connect-modal.png"))
        page.keyboard.press("Escape")
        page.get_by_role("dialog").wait_for(state="hidden")

        # Click directly on the live device screen inside the canvas!
        screen = live_card.locator(".cc-device-screen")
        box = screen.bounding_box()
        assert box and box["width"] > 100
        page.mouse.click(box["x"] + box["width"] * 0.5, box["y"] + box["height"] * 0.5)
        page.wait_for_function("() => document.querySelectorAll('.cc-device-card [data-remote-cursor]').length >= 1", timeout=6000)
        assert fake_input.mouse_down.called, "Direct canvas click must inject remote mouse click!"
        clicks = fake_input.mouse_down.call_count
        page.keyboard.down("Shift")
        page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.keyboard.up("Shift")
        page.wait_for_timeout(200)
        assert fake_input.mouse_down.call_count == clicks, "Shift selection must not click the remote desktop"
        if preview_dir:
            page.screenshot(path=str(preview_dir / "canvas-live.png"))

        # Expand into Single-Device Focused Remote Stage
        live_card.locator(".cc-expand-btn").click()
        page.locator(".cc-focus-stage").wait_for()
        page.wait_for_function(
            "() => { const c = document.querySelector('.cc-focus-canvas'); return c && c.width > 0 && c.height > 0; }",
            timeout=8000,
        )
        if preview_dir:
            page.screenshot(path=str(preview_dir / "canvas-focus.png"))
        page.get_by_role("button", name="返回中控画布", exact=True).click()
        page.locator(".cc-root").wait_for()

        # 4. 100-Device Stress Test (70 PCs + 30 Phones across 5 Groups)
        group_colors = ["#365ce5", "#059669", "#e11d48", "#d97706", "#7c3aed"]
        group_names = ["核心生产 PC", "华南运营集群", "直播手机矩阵", "财务专机", "测试终端池"]
        g_ids = []
        for idx, (gname, gcol) in enumerate(zip(group_names, group_colors)):
            grp = db.create_canvas_group(name=gname, color=gcol, x=48 + (idx % 2) * 1680, y=48 + (idx // 2) * 920)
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
        page.get_by_role("button", name="中控画布", exact=True).click()
        page.locator(".cc-root").wait_for()
        # Right-click canvas -> "整理全部画布排布" so all 100 devices + 5 groups pack neatly!
        page.locator(".cc-stage").click(button="right", position={"x": 90, "y": 140})
        page.get_by_role("menuitem", name="整理全部画布排布", exact=True).click()
        page.wait_for_timeout(300)

        # Verify all 100 devices are counted and viewport culling works!
        stats_text = page.locator(".cc-fleet-pills").inner_text()
        assert "/ 100" in stats_text, f"Expected 100 devices in fleet pills, got: {stats_text}"
        # Zoom in to 100% via shortcut '1' so only a subset is visible -> majority of 100 nodes placeholder-culled!
        page.keyboard.press("1")
        page.wait_for_timeout(350)
        placeholders = page.locator(".cc-device-placeholder").count()
        assert placeholders > 40, f"Expected viewport DOM culling (>40 placeholders out of 100), got {placeholders}"

        # Fit all 100 devices cleanly into view and capture screenshot!
        page.get_by_title("适应全部设备 (0)").click()
        page.wait_for_timeout(350)
        if preview_dir:
            page.screenshot(path=str(preview_dir / "canvas-100.png"))

        # Test collapsing a group hides its member cards and shrinks group header cleanly
        first_group = page.locator(".cc-group-frame").first
        first_group.locator("button").first.click()
        page.wait_for_timeout(200)
        assert first_group.get_attribute("data-collapsed") == "true"

        # Test Search-as-Locate: highlights match without hiding other devices, supports Esc to exit!
        search = page.get_by_label("搜索画布设备")
        search.fill("400 000 000")
        match = page.locator(".cc-device-card[data-search-active='true']")
        match.get_by_text("手机-001", exact=True).wait_for()
        assert match.count() == 1 and match.get_attribute("data-status") == "unpaired"
        assert match.bounding_box()["width"] > 120
        match.get_by_role("button", name="连接设备", exact=True).click()
        assert page.get_by_role("dialog").get_by_placeholder("如：设计主机 / 直播测试机").input_value() == "手机-001"
        page.keyboard.press("Escape")
        page.get_by_role("dialog").wait_for(state="hidden")
        search.focus()
        page.keyboard.press("Escape")
        assert search.input_value() == ""

        # Open unified compact Filter Popover next to centered search
        page.get_by_label("筛选设备").click()
        page.get_by_label("按分组筛选").click()
        page.get_by_role("option", name=group_names[0], exact=True).click()
        assert page.locator(".cc-device-card").count() == 20
        if preview_dir:
            page.screenshot(path=str(preview_dir / "canvas-filter.png"))
        page.get_by_role("button", name="清除筛选", exact=True).click()
        page.set_viewport_size({"width": 830, "height": 640})
        page.get_by_title("适应全部设备 (0)").click()
        assert page.locator(".cc-dock").evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        if preview_dir:
            page.screenshot(path=str(preview_dir / "canvas-small.png"))

        # Leaving the tab inside the debounce window must flush the latest view and preferences.
        page.set_viewport_size({"width": 1440, "height": 860})
        page.keyboard.press("1")
        # Click icon-only Stream Mode button once (auto -> eco)
        page.get_by_label("带宽调度模式").click()
        with page.expect_response("**/api/peers/layout") as saved:
            page.get_by_role("button", name="首页", exact=True).click()
        assert saved.value.ok
        prefs = db.get_canvas_prefs()
        assert prefs["zoom"] == 1 and prefs["bandwidth_mode"] == "eco", prefs
        assert not saved.value.request.post_data_json.get("peers"), "View changes must not rewrite the fleet"

        # Verify paired peers start cleanly in 'idle' standby (non-black luminous UI) until started!
        def mock_fleet(route):
            data = route.fetch().json()
            data["groups"] = []
            data["peers"] = data["peers"][:10]
            for i, peer in enumerate(data["peers"]):
                peer.update(has_key=True, group_id="", canvas_x=(i % 5) * 400, canvas_y=(i // 5) * 260)
            data["prefs"].update(x=0, y=0, zoom=0.9)
            route.fulfill(json=data)

        page.route("**/api/peers/canvas", mock_fleet)
        page.route("**/api/peers/*/credentials", lambda route: route.fulfill(status=404, json={"detail": "mock"}))
        page.reload()
        page.get_by_role("button", name="中控画布", exact=True).click()
        page.wait_for_function("document.querySelectorAll('.cc-device-card[data-status=idle]').length === 10")
        if preview_dir:
            page.screenshot(path=str(preview_dir / "canvas-standby.png"))

        assert not errors, f"Page errors detected: {errors}"
        print("Control Canvas 100-device stress, live streaming, direct click, multiplayer cursor, focus stage & grouping verified!")


if __name__ == "__main__":
    check()
