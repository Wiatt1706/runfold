"""Exercise the built mobile host against an isolated, token-enforcing relay."""
from contextlib import ExitStack
import os
import runpy
from unittest.mock import patch

from fastapi import WebSocket
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from playwright.sync_api import expect, sync_playwright

from relay_desktop import ROOT, serve


def check():
    with ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, {
            "AUTOFORGE_RELAY_SECRET": "test-only", "RUNFOLD_USAGE_FILE": "",
            "RUNFOLD_DEVICES_FILE": "", "RUNFOLD_LICENSE_FILE": "",
        }))
        relay = runpy.run_path(str(ROOT / "cloud-relay/server.py"))
        app = relay["app"]
        dist = ROOT / "frontend/dist"
        app.get("/mobile")(lambda: FileResponse(dist / "index.html"))

        @app.post("/test/drop/{device_id}")
        async def drop(device_id: str):
            await relay["DEVICES"][device_id].ws.close(code=1012)

        # A separate endpoint exercises a relay that issues its own initial token.
        tokens = []

        @app.websocket("/alternate/ws/device/{device_id}")
        async def alternate(websocket: WebSocket, device_id: str):
            await websocket.accept()
            tokens.append(websocket.query_params.get("token"))
            await websocket.send_json({"type": "registered", "device_id": device_id, "device_token": "a" * 48})
            await websocket.receive()

        app.mount("/", StaticFiles(directory=dist))
        base = f"http://127.0.0.1:{serve(stack, app)}"
        pw = stack.enter_context(sync_playwright())
        browser = pw.chromium.launch(channel="msedge", headless=True, chromium_sandbox=True)
        stack.callback(browser.close)
        page = browser.new_page(viewport={"width": 390, "height": 844}, locale="zh-CN",
                                has_touch=True, service_workers="block")
        page.add_init_script("""
            window.appListeners = new Set()
            window.Capacitor = {platform:'android', Plugins:{App:{addListener(event, callback) {
                if (event === 'appStateChange') appListeners.add(callback)
                return Promise.resolve({remove: () => appListeners.delete(callback)})
            }}}}
            localStorage.autoforge_mobile_hosts = JSON.stringify([{id:'pc', name:'PC', baseUrl:location.origin}])
        """)
        page.route_web_socket("**/ws/events*", lambda ws: ws.send('{"type":"hello"}'))
        page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base + "/") else route.abort())
        errors = []
        connections = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("websocket", lambda ws: connections.append(ws) if "/ws/device/" in ws.url else None)
        page.set_default_timeout(6000)
        assert page.goto(base + "/mobile").ok

        def panel():
            page.get_by_role("button", name="本机被控与标识").click()

        def toggle():
            page.get_by_text("开启手机被控服务", exact=True).click()

        def identity():
            return page.evaluate("JSON.parse(localStorage.runfold_mobile_host_identity_v1)")

        def online():
            expect(page.get_by_text("已上线，电脑输入下方 9 位码即可直连操控")).to_be_visible()
            phone = identity()
            info = page.request.get(f"{base}/api/resolve/{phone['connectCode']}").json()
            assert info["device_kind"] == "mobile" and info["device_id"] == phone["deviceId"]
            address = base + info["base_path"]
            expect(page.get_by_text(address, exact=True)).to_be_visible()
            assert page.request.get(address + "/api/health").json()["device_id"] == phone["deviceId"]
            return address

        panel()
        page.get_by_placeholder("云中继地址", exact=False).fill(base)
        page.get_by_placeholder("中继密钥", exact=False).fill("test-only")
        toggle()
        address = online()
        original = identity()
        pair = page.request.post(address + "/api/remote/pair-request", data={
            "client": "local-test", "device_kind": "desktop", "pin": original["pin"], "want_permanent": True,
        }).json()
        assert pair["status"] == "approved"
        toggle()
        toggle()
        online()
        page.reload()
        panel()
        toggle()
        online()
        assert identity() == original
        challenge = page.request.post(address + "/api/remote/challenge", headers={"X-Runfold-Binding": pair["binding"]})
        assert challenge.ok and challenge.json()["binding"] == pair["binding"]
        with connections[-1].expect_event("framereceived", predicate=lambda frame: '"pong"' in frame):
            page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        with connections[-1].expect_event("framereceived", predicate=lambda frame: '"pong"' in frame):
            page.evaluate("appListeners.forEach(fn => fn({isActive:true}))")

        # A relay restart and a network change must not require another toggle.
        with page.expect_websocket(lambda ws: "/ws/device/" in ws.url):
            assert page.request.post(base + "/test/drop/" + original["deviceId"]).ok
        online()
        page.context.set_offline(True)
        expect(page.get_by_role("alert")).to_contain_text("网络已断开")
        page.context.set_offline(False)
        online()

        page.get_by_text("云中继配置（跨网直连必填）").click()
        secret = page.get_by_placeholder("中继密钥", exact=False)
        secret.fill("incorrect")
        expect(page.get_by_role("alert")).to_contain_text("密钥校验失败")
        register = page.get_by_role("button", name="按新设备注册")
        expect(register).to_have_count(0)
        secret.fill("test-only")
        online()
        assert identity() == original

        # Old builds kept the device ID but discarded the issued token.
        toggle()
        page.evaluate("""Object.keys(localStorage).filter(k => k.startsWith('runfold_mobile_relay_token_'))
            .forEach(k => localStorage.removeItem(k))""")
        toggle()
        expect(page.get_by_role("alert")).to_contain_text("凭证与中继记录不匹配")
        page.once("dialog", lambda dialog: dialog.dismiss())
        register.click()
        assert identity() == original
        page.once("dialog", lambda dialog: dialog.accept())
        register.click()
        online()
        updated = identity()
        assert updated["deviceId"] != original["deviceId"]
        assert updated == dict(original, deviceId=updated["deviceId"])
        toggle()
        toggle()
        online()
        toggle()
        page.context.set_offline(True)
        page.context.set_offline(False)
        expect(page.get_by_role("alert")).to_have_count(0)
        assert page.evaluate("appListeners.size") == 0
        assert page.request.get(base + "/api/resolve/" + original["connectCode"]).status == 404

        # Tokens are scoped to the endpoint. Switching back retains the original credential.
        url = page.get_by_placeholder("云中继地址", exact=False)
        url.fill(base + "/alternate")
        alternate_address = page.get_by_text(base + "/alternate/d/" + updated["deviceId"], exact=True)
        toggle()
        expect(alternate_address).to_be_visible()
        toggle()
        toggle()
        expect(alternate_address).to_be_visible()
        assert len(tokens[0]) >= 24 and tokens[1] == "a" * 48
        url.fill(base)
        url.press("Enter")
        online()
        assert identity() == updated
        assert not errors, errors
        print("Mobile host relay regression passed")


if __name__ == "__main__":
    check()
