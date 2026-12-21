"""Browser E2E smoke test for Multidimensional Tables (starter link tables, fields, views, kanban, add row)."""
import os
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "frontend" / "dist"
sys.path.insert(0, str(ROOT / "backend"))


def check():
    os.environ["AUTOFORGE_DATA_DIR"] = tempfile.mkdtemp(prefix="runfold-mt-")
    from app.api import approvals, blueprints, pools, schedules
    from app.database import db
    app = FastAPI()
    for module in (approvals, blueprints, pools, schedules):
        app.include_router(module.router)

    errors = []

    def route(r):
        req = r.request
        u = urlsplit(req.url)
        if u.hostname != "studio.invalid":
            return r.abort()
        if u.path.startswith(("/api/pools", "/api/approvals", "/api/schedules", "/api/blueprints")):
            res = client.request(
                req.method,
                u.path,
                params=u.query,
                content=req.post_data,
                headers={"content-type": "application/json"},
            )
            if res.status_code >= 400:
                errors.append((u.path, res.status_code, res.text))
            return r.fulfill(status=res.status_code, body=res.content, content_type="application/json")
        if u.path.startswith("/api/"):
            return r.fulfill(json={"/api/runs/stats": {}, "/api/vault/config": {}}.get(u.path, []))
        file = (DIST / (u.path.lstrip("/") or "index.html")).resolve()
        return r.fulfill(path=file) if file.is_relative_to(DIST) and file.is_file() else r.abort()

    with TestClient(app) as client, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(locale="en-US", viewport={"width": 1320, "height": 850}, reduced_motion="reduce")
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.set_default_timeout(5000)
        page.route("**/*", route)
        page.route_web_socket("**/*", lambda ws: None)
        page.goto("http://studio.invalid/")

        page.get_by_role("button", name="Data pools", exact=True).first.click()

        # 1. One-click starter Account + Proxy linked tables
        page.get_by_role("button", name="Starter link", exact=True).first.click()
        page.locator(".pool-table .record-fields").get_by_text("alpha_shop_01", exact=True).wait_for()
        page.locator(".pool-table .record-fields").get_by_text("198.51.100.11", exact=True).wait_for()

        # 2. Add a typed Select field
        page.get_by_role("button", name="Add field", exact=True).first.click()
        page.get_by_placeholder("e.g. Proxy / Stage / Password").fill("EnvTag")
        page.get_by_role("button", name="Single select", exact=True).click()
        page.get_by_placeholder("待处理\n进行中\n已完成\n失败").fill("Prod\nStaging")
        page.get_by_role("button", name="Save", exact=True).click()
        page.locator(".pool-table thead").get_by_text("EnvTag", exact=True).wait_for()

        # 3. Add a Kanban view grouped by EnvTag
        page.get_by_role("button", name="View", exact=True).click()
        page.get_by_placeholder("e.g. Pending / Failed").fill("ByEnv")
        page.get_by_role("button", name="Kanban", exact=True).click()
        page.get_by_role("button", name="Save", exact=True).click()
        page.locator("span", has_text="Uncategorized").first.wait_for()

        # 4. Switch back to All rows and add a row inline from the draft row
        page.get_by_role("button", name="All rows", exact=True).click()
        page.get_by_role("button", name="Add row", exact=True).first.click()
        draft = page.get_by_role("textbox", name="账号名称", exact=True)
        draft.fill("gamma_shop_03")
        draft.press("Enter")
        page.locator(".pool-table .record-fields").get_by_text("gamma_shop_03", exact=True).wait_for()

        assert not errors, errors
        browser.close()
    print("Multitable browser smoke test passed!")


if __name__ == "__main__":
    check()
