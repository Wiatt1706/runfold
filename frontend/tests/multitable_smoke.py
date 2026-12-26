"""Browser E2E smoke test for Multidimensional Tables (starter link tables, fields, views, kanban, add row)."""
import json
import os
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "frontend" / "dist"
sys.path.insert(0, str(ROOT / "backend"))


def check():
    os.environ["AUTOFORGE_DATA_DIR"] = tempfile.mkdtemp(prefix="runfold-mt-")
    from app.api import approvals, blueprints, pools, runs, schedules
    from app.models import DataFieldCreate, DataPoolCreate, WorkflowCreate, WorkflowStep
    from app.database import db
    from app.core.xlsx_engine import read_xlsx
    workflow = db.create_workflow(WorkflowCreate(name="Ship labels", steps=[
        WorkflowStep(type="pool_pop", name="Take shipment", params={"pool_name": "Shipments"}),
    ]))
    app = FastAPI()
    for module in (approvals, blueprints, pools, runs, schedules):
        app.include_router(module.router)

    errors = []

    def route(r):
        req = r.request
        u = urlsplit(req.url)
        if u.hostname != "studio.invalid":
            return r.abort()
        if u.path == "/api/runs/stats":
            return r.fulfill(json={})
        if u.path == "/api/workflows":
            return r.fulfill(json=[workflow.model_dump(mode="json")])
        if u.path.startswith(("/api/runs", "/api/pools", "/api/approvals", "/api/schedules", "/api/blueprints")):
            res = client.request(
                req.method,
                u.path,
                params=u.query,
                content=req.post_data,
                headers={"content-type": "application/json"},
            )
            if res.status_code >= 400:
                errors.append((u.path, res.status_code, res.text))
            return r.fulfill(status=res.status_code, body=res.content, content_type=res.headers["content-type"])
        if u.path == "/api/vault/variables":
            return r.fulfill(json=[{"key": "demo_secret", "is_secret": True}, {"key": "plain", "is_secret": False}])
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

        def click(label):
            page.get_by_role("button", name=label, exact=True).first.click()

        click("More tools")
        click("Data pools")

        # 1. One-click starter Account + Proxy linked tables
        click("More ways to create tables")
        click("Create linked example")
        page.locator(".pool-table .record-fields").get_by_text("alpha_shop_01", exact=True).wait_for()
        page.locator(".pool-table .record-fields").get_by_text("198.51.100.11", exact=True).wait_for()

        # 2. Add a typed Select field
        page.get_by_role("button", name="Add field", exact=True).first.click()
        page.get_by_placeholder("e.g. Proxy / Stage / Password").fill("EnvTag")
        page.get_by_role("button", name="Single select", exact=True).click()
        page.get_by_placeholder("待处理\n进行中\n已完成\n失败").fill("Prod\nStaging")
        page.get_by_role("button", name="Save", exact=True).click()
        page.locator(".pool-table thead").get_by_text("EnvTag", exact=True).wait_for()
        click("Add field")
        page.get_by_placeholder("e.g. Proxy / Stage / Password").fill("Regions")
        click("Multi select")
        page.get_by_placeholder("待处理\n进行中\n已完成\n失败").fill("East\nWest\nNorth")
        click("Save")
        page.locator(".pool-table thead").get_by_text("Regions", exact=True).wait_for()

        # 3. Add a Kanban view grouped by EnvTag
        click("All rows")
        click("New view")
        page.get_by_placeholder("e.g. Pending / Failed").fill("ByEnv")
        page.get_by_role("button", name="Kanban", exact=True).click()
        page.get_by_role("combobox", name="Group by").click()
        page.get_by_role("option", name="EnvTag").click()
        page.get_by_role("button", name="Save", exact=True).click()
        page.locator("span", has_text="Uncategorized").first.wait_for()

        # 4. Switch back to All rows and add a row inline from the draft row
        click("ByEnv")
        click("All rows")
        draft = page.get_by_role("textbox", name="账号名称", exact=True)
        draft.fill("gamma_shop_03")
        footer = page.locator(".pool-draft-row")
        picker = page.locator(".pool-choice-popup")

        def choose(scope, field, option):
            scope.get_by_role("button", name=field, exact=True).click()
            picker.get_by_text(option, exact=True).click()

        choose(footer, "分组标签", "主力号")
        choose(footer, "登录密码", "demo_secret")
        footer.get_by_role("button", name="绑定代理").click()
        picker.get_by_role("textbox").fill("203.0.113")
        picker.get_by_text("东京节点-02").click()
        expect(footer).to_contain_text("203.0.113.22")
        choose(footer, "代理IP(引用)", "198.51.100.11")
        expect(footer).to_contain_text("美西节点-01")
        expect(footer).to_contain_text("198.51.100.11")
        choose(footer, "代理IP(引用)", "203.0.113.22")
        choose(footer, "Regions", "East")
        picker.get_by_text("West").click()
        picker.get_by_role("button", name="Done · 2").click()
        draft.press("Enter")
        row = page.locator(".pool-table tbody tr").filter(has_text="gamma_shop_03")
        expect(row).to_contain_text("203.0.113.22")
        expect(row).to_contain_text("demo_secret")
        expect(row).to_contain_text("主力号")
        choose(row, "Regions", "East")
        picker.get_by_text("North").click()
        picker.get_by_role("button", name="Done · 2").click()
        expect(row).to_contain_text("West")
        choose(row, "代理IP(引用)", "198.51.100.11")
        expect(row).to_contain_text("美西节点-01")
        expect(row).to_contain_text("198.51.100.11")
        choose(row, "分组标签", "测试号")
        expect(row).to_contain_text("测试号")
        row.locator(".seq-btn").click()
        drawer = page.locator(".pool-drawer")
        expect(drawer).to_contain_text("North")
        expect(drawer).to_contain_text("West")
        choose(drawer, "代理IP(引用)", "203.0.113.22")
        expect(drawer).to_contain_text("东京节点-02")
        expect(drawer).to_contain_text("203.0.113.22")
        drawer.get_by_role("button", name="Save").click()
        expect(row).to_contain_text("203.0.113.22")

        click("Add row")
        drawer.get_by_role("button", name="登录密码").click()
        picker.get_by_text("demo_secret").wait_for()
        expect(picker.get_by_text("plain")).to_have_count(0)
        page.keyboard.press("Escape")
        expect(drawer).to_be_visible()
        db.push_pool_items("示例_代理节点库", [{"节点名称": f"Option {i}"} for i in range(55)])
        drawer.get_by_role("button", name="绑定代理").click()
        choices = picker.locator(".pool-choice-list")
        choices.get_by_text("Option 1", exact=True).wait_for()
        choices.hover()
        page.mouse.wheel(0, 400)
        page.wait_for_function("document.querySelector('.pool-choice-list').scrollTop > 0")
        choices.get_by_text("Load more").click()
        choices.get_by_text("Option 54", exact=True).wait_for()
        picker.get_by_role("textbox").fill("#1")
        choices.get_by_text("Option 54", exact=True).wait_for(state="hidden")
        choices.get_by_text("美西节点-01").click()
        expect(drawer).to_contain_text("198.51.100.11")
        choose(drawer, "分组标签", "测试号")
        drawer.get_by_role("button", name="Add", exact=True).click()
        expect(page.locator(".pool-table tbody tr")).to_have_count(4)

        # Plain-string options from older tables, multi-row links, and a live rollup.
        target = db.get_pool("示例_代理节点库")
        legacy = db.create_pool(DataPoolCreate(name="Shipments", fields=[
            DataFieldCreate(name="Batch", field_type="select", config={"options": ["Red", "Green"]}),
            DataFieldCreate(name="Nodes", field_type="link", config={"target_pool_id": target["id"], "allow_multiple": True}),
        ]))
        db.create_pool_field(legacy["id"], DataFieldCreate(name="Count", field_type="rollup", config={
            "agg": "count", "link_field_id": legacy["fields"][1]["id"],
        }))
        click("Refresh")
        page.locator(".pool-row").filter(has_text="Shipments").click()
        choose(footer, "Batch", "Green")
        choose(footer, "Nodes", "美西节点-01")
        picker.get_by_text("东京节点-02").click()
        picker.get_by_role("button", name="Done · 2").click()
        expect(footer.locator('[data-type=rollup]')).to_have_text("2")
        footer.get_by_role("button", name="Save").click()
        shipment = page.locator(".pool-table tbody tr").filter(has_text="Green")
        expect(shipment.locator('[data-type=rollup]')).to_have_text("2")
        choose(shipment, "Nodes", "美西节点-01")
        page.keyboard.press("Escape")
        expect(shipment.locator('[data-type=rollup]')).to_have_text("2")
        choose(shipment, "Nodes", "Clear")
        picker.get_by_role("button", name="Done · 0").click()
        expect(shipment.locator('[data-type=rollup]')).to_have_text("0")

        # Adding a field must not reset the row or hide the new heading behind frozen cells.
        wide = db.create_pool(DataPoolCreate(name="Wide grid", initial_items=[
            {f"Column {c}": f"R{r} item {c}" for c in range(15)} for r in range(80)
        ]))
        from app.storage.pool_engine import iso_to_ms, pool_table_name
        wide_tbl = pool_table_name(wide["id"])
        with db._pool_tx() as conn:
            conn.execute(f"""UPDATE {wide_tbl} SET updated_at =
                         CASE WHEN rid = 72 THEN ? ELSE ? END""", (
                iso_to_ms("2026-02-01 23:59:59"),
                iso_to_ms("2026-02-02 00:00:00"),
            ))
        click("Refresh")
        page.locator(".pool-row").filter(has_text="Wide grid").click()
        grid = page.locator(".pool-table")
        grid.locator("tbody tr").nth(39).wait_for()
        # Export the whole pool, then just the selected record. Read back the actual downloads.
        click("Export data")
        with page.expect_download() as download:
            click("Download")
        assert download.value.suggested_filename == "Wide grid.xlsx"
        records = read_xlsx(str(download.value.path()))
        assert len(records) == 80 and records[-1]["Column 0"] == "R79 item 0"
        grid.get_by_role("checkbox", name="Select record 3", exact=True).check()
        click("Export")
        click("JSON")
        with page.expect_download() as download:
            click("Download")
        assert download.value.suggested_filename == "Wide grid.json"
        records = json.loads(download.value.path().read_text(encoding="utf-8"))
        assert len(records) == 1 and records[0]["Column 0"] == "R2 item 0"
        grid.get_by_role("checkbox", name="Select record 3", exact=True).uncheck()
        search = page.get_by_label("Search records or run ID")
        search.fill("R71 item")
        expect(grid.locator("tbody tr")).to_have_count(1)
        click("Export data")
        expect(page.get_by_role("button", name="Current results · 1")).to_have_attribute("aria-pressed", "true")
        click("JSON")
        with page.expect_download() as download:
            click("Download")
        records = json.loads(download.value.path().read_text(encoding="utf-8"))
        assert len(records) == 1 and records[0]["Column 0"] == "R71 item 0"
        search.fill("")
        grid.locator("tbody tr").nth(39).wait_for()
        # Right-click and pencil actions must target the indicated pool without changing the active one.
        sidebar = page.locator(".pool-list-item").filter(has_text="Shipments")
        expect(sidebar.locator(".pool-links")).to_have_attribute("title", "Ship labels")
        page.locator(".pool-library h2").hover()
        expect(sidebar.locator(".pool-row-tools")).to_be_hidden()
        expect(page.locator(".pool-list-item[data-active=true] .pool-quick-edit")).to_be_visible()
        before = sidebar.bounding_box()
        counts = sidebar.locator(".pool-row-count")
        count_left = counts.bounding_box()["x"]
        sidebar.hover()
        expect(sidebar.locator(".pool-links")).to_be_visible()
        assert sidebar.bounding_box() == before
        assert abs(counts.bounding_box()["x"] - count_left) < 1
        page.locator(".pool-library h2").hover()
        expect(sidebar.locator(".pool-row-tools")).to_be_hidden()
        page.get_by_label("Find a pool").press("Tab")
        while not sidebar.locator(".pool-row").evaluate("el => el === document.activeElement"):
            if not page.locator(".pool-list-item :focus").count():
                raise AssertionError("Keyboard navigation skipped Shipments")
            page.keyboard.press("Tab")
        expect(sidebar.locator(".pool-quick-edit")).to_be_visible()
        sidebar.locator(".pool-row").click(button="right")
        menu = page.locator(".pool-context-menu")
        expect(menu).to_contain_text("Ship labels")
        menu.get_by_text("Edit pool").click()
        expect(page.locator("input[name=name]")).to_have_value("Shipments")
        page.locator("input[name=name]").fill("Renamed")
        expect(page.get_by_role("status")).to_contain_text("Ship labels")
        click("Cancel")
        sidebar.hover()
        click("Edit pool Shipments")
        expect(page.locator("input[name=name]")).to_have_value("Shipments")
        page.locator("input[name=description]").fill("Edited from the sidebar")
        page.get_by_role("dialog").get_by_role("button", name="Save", exact=True).click()
        expect(sidebar.locator(".pool-row")).to_have_attribute("title", "Shipments · Use once · Edited from the sidebar · Linked workflows · 1")
        assert db.get_pool("Shipments")["description"] == "Edited from the sidebar"
        expect(grid).to_have_attribute("aria-label", "Wide grid")
        click("Filter by date")
        click("Updated at")
        page.get_by_label("Start date", exact=True).fill("2026-02-01")
        page.get_by_label("End date", exact=True).fill("2026-02-01")
        page.get_by_label("Start time", exact=True).fill("23:59")
        page.get_by_label("End time", exact=True).fill("23:59")
        click("Apply filter")
        expect(grid.locator("tbody tr")).to_have_count(1)
        expect(grid.locator("tbody tr")).to_contain_text("R71 item")
        click("Export data")
        expect(page.get_by_role("button", name="Current results · 1")).to_have_attribute("aria-pressed", "true")
        with page.expect_download() as download:
            click("Download")
        records = read_xlsx(str(download.value.path()))
        assert len(records) == 1 and records[0]["Updated at"] == "2026-02-01 23:59:59"
        click("Filter by date")
        click("Consumed at")
        click("Apply filter")
        expect(grid.locator("tbody tr")).to_have_count(0)
        click("Export data")
        expect(page.get_by_role("button", name="Download", exact=True)).to_be_disabled()
        click("All rows · 80")
        click("JSON")
        with page.expect_download() as download:
            click("Download")
        assert len(json.loads(download.value.path().read_text(encoding="utf-8"))) == 80
        click("Clear dates")
        grid.locator("tbody tr").nth(39).wait_for()
        wrap = page.locator(".pool-table-wrap")
        wrap.evaluate("el => { el.scrollTop = 500; el.scrollLeft = 210 }")
        click("Add field")
        field = page.get_by_placeholder("e.g. Proxy / Stage / Password")
        field.fill("Column 1")
        expect(page.get_by_role("dialog").get_by_role("button", name="Save")).to_be_disabled()
        field.fill("Tracking number")
        click("Save")
        heading = grid.locator(".pool-heading").last
        expect(heading).to_contain_text("Tracking number")
        expect(heading).to_be_focused()
        assert wrap.evaluate("el => el.scrollTop") == 500
        assert heading.bounding_box()["x"] + heading.bounding_box()["width"] <= (
            grid.locator("thead .pool-status-cell").bounding_box()["x"] + 1)
        assert abs(grid.locator("thead th").first.bounding_box()["y"] - wrap.bounding_box()["y"]) <= 1
        grid.locator("tbody tr").nth(18).locator("td.record-fields").last.click()
        grid.locator(".pool-cell-input").fill("Parcel")
        grid.locator(".pool-cell-input").press("Enter")
        grid.get_by_text("Parcel", exact=True).wait_for()
        assert wrap.evaluate("el => el.scrollTop") == 500
        page.keyboard.press("Escape")
        click("Columns")
        page.locator(".pool-col-menu").get_by_role("button", name="Add field").click()
        page.get_by_role("dialog").wait_for()
        expect(page.locator(".pool-col-menu")).to_have_count(0)
        page.keyboard.press("Escape")
        click("Columns")
        page.locator(".pool-col-menu").get_by_text("Updated at", exact=True).click()
        page.keyboard.press("Escape")
        expect(grid.locator("tbody tr").first.locator(".pool-time")).to_have_text("2026-02-02 00:00:00")
        sidebar.hover()
        sidebar.locator(".pool-links").click()
        menu.get_by_text("Export entire table").click()
        click("JSON")
        with page.expect_download() as download:
            click("Download")
        assert download.value.suggested_filename == "Shipments.json"
        sidebar.hover()
        sidebar.locator(".pool-links").click()
        menu.get_by_text("Ship labels").click()
        page.locator(f'[data-step-id="{workflow.steps[0].id}"]').first.wait_for()

        # Exercise the real history API with tied timestamps and an older match.
        old = db.create_run("inventory", "Older record", "manual", 1, {"large": "payload"})
        db.update_run(old, status="failed", started_at="2025-01-01 11:59:59", error_message="Item_10%")
        db.add_run_logs_batch([dict(run_id=old, message=f"Event {i}", timestamp="12:34:56.123")
                               for i in range(221)])
        for i in range(61):
            rid = db.create_run("inventory", f"Recent {i}", "manual", 1, {})
            db.update_run(rid, status="completed", started_at="2026-01-01 00:00:00")
        click("Run history")
        click("Refresh")
        entries = page.locator(".runs-view .ops-row")
        expect(entries.first).to_contain_text("Recent 60")
        page.get_by_role("navigation", name="Run pages").get_by_role("button", name="Next page").click()
        expect(entries.first).to_contain_text("Recent 0")
        page.get_by_label("Search workflows, errors or IDs").fill("item_10%")
        expect(entries).to_have_count(1)
        expect(entries.first).to_contain_text("Older record")
        expect(page.locator(".run-log .log-line")).to_have_count(200)
        expect(page.locator(".log-line small").first).to_have_text("12:34:56.123")
        page.get_by_role("navigation", name="Log pages").get_by_role("button", name="Next page").click()
        page.get_by_text("Event 220", exact=True).wait_for()
        page.get_by_label("Search messages or steps").fill("Event 100")
        expect(page.locator(".log-line")).to_have_count(1)
        click("Hide run list")
        expect(page.locator(".runs-view .ops-list")).to_be_hidden()
        click("Show run list")
        click("Clear filters")
        click("Failures only")
        expect(entries).to_have_count(1)
        page.get_by_label("Run date").fill("2026-01-01")
        page.get_by_text("No matching runs", exact=True).wait_for()

        # Touch-generated hover must not put a workflow button under the first tap.
        touch = browser.new_page(has_touch=True, locale="en-US", viewport={"width": 1320, "height": 850})
        touch.set_default_timeout(5000)
        touch.route("**/*", route)
        touch.route_web_socket("**/*", lambda ws: None)
        touch.goto("http://studio.invalid/")
        touch.get_by_role("button", name="More tools", exact=True).tap()
        touch.get_by_role("button", name="Data pools", exact=True).tap()
        touch.locator(".pool-row").filter(has_text="Wide grid").tap()
        target = touch.locator(".pool-list-item").filter(has_text="Shipments")
        expect(target.locator(".pool-linked-dot")).to_be_visible()
        expect(target.locator(".pool-row-tools")).to_be_hidden()
        target.locator(".pool-row").tap()
        expect(target).to_have_attribute("data-active", "true")
        expect(target.locator(".pool-links")).to_be_visible()
        target.locator(".pool-quick-edit").tap()
        expect(touch.locator("input[name=name]")).to_have_value("Shipments")
        assert not errors, errors
        browser.close()
    print("Multitable browser smoke test passed!")


if __name__ == "__main__":
    check()
