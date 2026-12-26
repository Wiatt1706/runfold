"""Browser integration smoke test. Routes only test data to an isolated FastAPI instance."""
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from fastapi import FastAPI
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "frontend" / "dist"
sys.path.insert(0, str(ROOT / "backend"))


def check():
    with tempfile.TemporaryDirectory(prefix="runfold-ops-") as data, patch.dict(os.environ, AUTOFORGE_DATA_DIR=data):
        from app.database import db
        try:
            check_workspace(db)
        finally:
            db.close_pooled_connections()


def check_grid(page, db, click, preview):
    def paste(target, text):
        target.evaluate("""(el, value) => {
            const clipboardData = new DataTransfer()
            clipboardData.setData('text/plain', value)
            el.dispatchEvent(new ClipboardEvent('paste', {clipboardData, bubbles: true, cancelable: true}))
        }""", text)

    def create(name, columns=""):
        click("New pool")
        page.locator("[name=name]").fill(name)
        if columns:
            page.get_by_label("Columns (optional, comma-separated)").fill(columns)
        page.get_by_role("dialog").get_by_role("button", name="Save").click()
        page.get_by_role("table", name=name, exact=True).wait_for()

    grid = page.locator(".pool-table")
    create("Quick notes")
    click("Add row")
    page.get_by_role("dialog").locator("textarea").fill("First note")
    click("Add")
    grid.get_by_text("First note", exact=True).click()
    grid.locator(".pool-cell-input").fill("Updated")
    grid.locator(".pool-cell-input").press("Enter")
    grid.get_by_text("Updated", exact=True).wait_for()
    raw = page.get_by_label("New row content")
    raw.fill("Second note")
    raw.press("Enter")
    grid.get_by_text("Second note", exact=True).wait_for()
    assert [i["value"] for i in db.get_pool("Quick notes")["items"]] == ["Updated", "Second note"]

    create("Paste test")
    paste(raw, 'Name\tCity\nZara\t"New\nYork"\nAna\tParis')
    page.get_by_label("Use first row as column names").check()
    assert not db.get_pool("Paste test")["items"]
    click("Append rows")
    grid.get_by_text("Zara", exact=True).wait_for()
    assert db.get_pool("Paste test")["items"][0]["value"] == {"Name": "Zara", "City": "New\nYork"}
    click("Name · Sort ascending")
    expect(grid.locator("tbody tr").first).to_contain_text("Ana")
    click("Name · Sort descending")
    expect(grid.locator("tbody tr").first).to_contain_text("Zara")
    click("Name · Clear sort")

    create("Tracking", "Order, City, Product, Priority, Warehouse, Owner, Notes")
    draft = grid.locator("tfoot")
    draft.get_by_label("Order", exact=True).fill("001")
    draft.get_by_label("Order", exact=True).press("Tab")
    page.keyboard.type("Shanghai")
    page.keyboard.press("Enter")
    grid.get_by_text("Shanghai", exact=True).wait_for()
    paste(draft.get_by_label("City"), 'London\tTea\nBerlin\tCoffee')
    click("Append rows")
    grid.get_by_text("Coffee", exact=True).wait_for()
    assert db.get_pool("Tracking")["items"][1]["value"] == {"City": "London", "Product": "Tea"}
    page.set_viewport_size({"width": 390, "height": 720})
    assert grid.locator("thead .pool-heading").count() == 7
    grid.locator('tbody [data-field="Notes"] button').first.click()
    cell = grid.locator(".pool-cell-input")
    cell.fill("Verified")
    cell.press("Tab")
    grid.get_by_text("Verified", exact=True).wait_for()
    preview("pool-last-column")
    assert page.locator(".pool-table-wrap").evaluate("el => el.scrollLeft > 0")
    page.set_viewport_size({"width": 1320, "height": 800})


def check_workspace(db):
    from app.api import approvals, blueprints, pools, schedules, versions, workflows
    from app.core.workflow_proposals import AIBridge, MissingModelConfig
    from app.models import DataPoolCreate, WorkflowCreate, WorkflowStep, WorkflowUpdate
    app = FastAPI()
    for module in (approvals, blueprints, pools, schedules, workflows):
        app.include_router(module.router)
    wf = db.create_workflow(WorkflowCreate(name="Inventory check", steps=[
        WorkflowStep(type="log_message", params={"message": "Check stock"})]))
    inventory_v1 = db.publish_workflow(wf.id, db.list_workflow_versions(wf.id)["draft_revision"])
    wait_step = WorkflowStep(id="fixed-wait", name="Inventory delay", type="wait", params={"ms": 2000, "smart_wait": False})
    metrics = dict(sample_count=1, overall_success_rate=100, avg_step_ms=2000, p95_step_ms=2000, total_cache_hits=0,
                   steps=[dict(step_id=wait_step.id, executions=1, success_rate=100, p95_ms=2000)])
    db.create_approval("run1", wf.id, wf.name, "Restock?", approval_type="choice", options=["Yes", "No"])
    errors = []
    resolutions = []
    history_requests = []
    workflow_reads = []
    edit_conflicts = []
    run = dict(id="run1", workflow_name=wf.name, workflow_id=wf.id, status="failed", trigger_type="manual",
               version_id=inventory_v1["id"], version_number=1,
               duration_ms=2300, started_at="2026-12-14 09:00:00", current_step="Fetch inventory",
               completed_steps=2, total_steps=3, error_message="Request timed out", variables={"stock": 231},
               logs=[dict(timestamp="09:00:00", level="info", message="Checking stock"),
                     dict(timestamp="09:00:02", level="error", message="Timeout reading inventory")])

    def route(r):
        req = r.request
        u = urlsplit(req.url)
        if u.hostname != "studio.invalid":
            return r.abort()
        if u.path == "/media/approvals/mark.png":
            return r.fulfill(path=DIST / "icon-192.png")
        parts = u.path.strip("/").split("/")
        workflow_api = parts[:2] == ["api", "workflows"] and (
            (len(parts) == 3 and req.method in ("GET", "PUT"))
            or (len(parts) > 3 and parts[3] in ("versions", "metrics", "optimize", "proposals"))
        )
        if (u.path.startswith(("/api/pools", "/api/approvals", "/api/schedules", "/api/blueprints",
                              "/api/workflows/architect", "/api/workflows/render-code"))
                or workflow_api):
            res = client.request(req.method, u.path, params=u.query, content=req.post_data,
                                 headers={"content-type": "application/json"})
            if workflow_api and req.method == "GET":
                workflow_reads.append(u.path)
            if u.path.endswith("/occurrences"):
                history_requests.append((req.method, u.path, u.query))
            if u.path.endswith("/resolve"):
                resolutions.append((req.post_data_json, res.status_code))
            elif workflow_api and req.method == "PUT" and res.status_code == 409:
                edit_conflicts.append(u.path)
            elif res.status_code >= 400:
                errors.append((u.path, res.text))
            return r.fulfill(status=res.status_code, body=res.content, content_type=res.headers.get("content-type", "application/json"))
        if u.path.startswith("/api/"):
            if u.path == "/api/workflows" and req.method == "POST":
                return r.fulfill(json=db.create_workflow(WorkflowCreate(**req.post_data_json)).model_dump(mode="json"))
            return r.fulfill(json={"/api/workflows": [w.model_dump(mode="json") for w in db.list_workflows()],
                                   "/api/runs": [run], "/api/runs/run1": run,
                                   "/api/runs/stats": {}, "/api/vault/config": {}}.get(u.path, []))
        file = (DIST / (u.path.lstrip("/") or "index.html")).resolve()
        return r.fulfill(path=file) if file.is_relative_to(DIST) and file.is_file() else r.abort()

    # Exercise real routes without dispatching desktop operations or contacting a model.
    with (
        TestClient(app) as client, sync_playwright() as pw,
        patch.object(versions.runner, "start_workflow_async", return_value=run["id"]) as dispatch,
        patch.object(db, "get_run_status", return_value=run),
        patch.object(db, "get_workflow_metrics_summary", return_value=metrics),
        patch.object(AIBridge, "run_tool_loop", side_effect=MissingModelConfig) as offline,
    ):
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(locale="en-US", viewport={"width": 1320, "height": 850}, reduced_motion="reduce")
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.set_default_timeout(4500)
        page.route("**/*", route)
        page.route_web_socket("**/*", lambda ws: None)
        page.goto("http://studio.invalid/?settings=ai")
        expect(page.get_by_role("dialog")).to_contain_text("Choose a provider to fill in defaults")
        expect(page).to_have_url("http://studio.invalid/")
        page.keyboard.press("Escape")
        expect(page.get_by_role("dialog")).to_have_count(0)

        def click(label):
            page.get_by_role("button", name=label, exact=True).first.click()

        def widths():
            for width in (390, 768, 820, 1152, 1320):
                page.set_viewport_size({"width": width, "height": 800})
                page.evaluate("() => new Promise(requestAnimationFrame)")
                overflow = page.locator(".ops, .ops-dialog, .ops-detail, .ops-list, .ops-ui .scroll").evaluate_all(
                    "els => els.filter(el => el.clientWidth && el.scrollWidth > el.clientWidth+1).map(el => el.className)")
                assert not overflow, (width, overflow)

        def preview(name):
            if folder := os.environ.get("RUNFOLD_OPS_PREVIEWS"):
                page.screenshot(path=str(Path(folder)/(name + ".png")))

        assert page.get_by_role("button", name="Templates", exact=True).count() == 0
        click("New workflow")
        page.locator(".template-steps").first.wait_for()
        preview("templates")
        page.get_by_placeholder("Find templates or features").fill("no-such-template")
        assert not page.get_by_role("button", name="Use template").count()
        click("Clear filters")
        widths()
        page.keyboard.press("Escape")
        assert not page.get_by_role("dialog").count()

        click("More tools")
        click("Data pools")
        click("New pool")
        page.locator('[name=name]').fill("Orders")
        click("Save")
        click("Import data")
        page.locator(".ops-dialog textarea").fill('order,city\n001,"Paris, FR"')
        page.locator(".ops-dialog input[type=checkbox]").check()
        click("Preview import")
        page.locator(".ops-dialog pre").first.wait_for()
        preview("import")
        assert db.get_pool("Orders")["total_count"] == 0
        click("Confirm import")
        page.locator(".pool-table .record-fields").get_by_text("Paris, FR", exact=True).click()
        assert db.get_pool("Orders")["available_count"] == 1
        cell = page.locator(".pool-table .pool-cell-input")
        cell.wait_for()
        preview("record-edit")
        cell.fill("Paris, France")
        cell.press("Enter")
        page.locator(".pool-table .record-fields").get_by_text("Paris, France", exact=True).wait_for()
        item = db.get_pool("Orders")["items"][0]
        assert item["seq"] == 1 and item["value"] == {"order": "001", "city": "Paris, France"}
        db.push_pool_items("Orders", [f"Order #{i}" for i in range(55)])
        click("Refresh")
        page.get_by_text("1 / 2", exact=True).wait_for()
        click("All 56")
        page.locator(".pool-table").wait_for()
        preview("pool")
        widths()
        click("Next page")
        page.get_by_text("Order #54", exact=True).wait_for()
        page.get_by_placeholder("Search records or run ID").fill("Paris")
        page.locator(".pool-table .cell-value").filter(has_text="Paris").wait_for()
        assert page.locator(".pool-table tbody tr").count() == 1
        page.get_by_label("Select page").check()
        click("Delete")
        page.get_by_role("alertdialog").get_by_role("button", name="Delete records").click()
        page.get_by_text("No matches").wait_for()
        assert db.get_pool("Orders")["total_count"] == 55

        queue = db.create_pool(DataPoolCreate(name="Review queue", initial_items=[{"order": "A"}, {"order": "B"}]))
        pool_id = queue["id"]

        def claim(run_id):
            token = db.claim_pool_item(pool_id, run_id, step_id="loop-orders")["claim_token"]
            db.start_pool_claim(token)
            return token

        db.finish_pool_claim(claim("first-run"), "review")
        active_token = claim("still-running")
        click("Refresh")
        page.locator(".pool-row").filter(has_text="Review queue").click()
        click("In progress 1")
        table = page.locator(".pool-table")
        table.get_by_role("button", name="In progress", exact=True).click()
        dialog = page.get_by_role("dialog")
        dialog.get_by_text("still-running", exact=False).wait_for()
        assert not dialog.get_by_role("button", name="Edit record").count()
        assert not dialog.get_by_role("button", name="Reopen").count()
        page.keyboard.press("Escape")
        assert table.get_by_role("button", name="Delete record 2").is_disabled()
        click("Review 1")
        page.get_by_label("Select page").check()
        assert page.locator(".ops-selection").get_by_role("button", name="Delete").is_disabled()
        click("Review record 1")
        dialog.get_by_text("first-run", exact=False).wait_for()
        dialog.get_by_text("loop-orders", exact=False).wait_for()
        assert not dialog.get_by_role("button", name="Edit record").count()
        preview("pool-review")
        widths()
        alert = page.get_by_role("alertdialog")
        click("Reopen")
        alert.get_by_role("button", name="Cancel").click()
        assert not resolutions

        # Another device releases the row, then a new run needs review on that same row.
        click("Confirm completion")
        alert.wait_for()
        stale = db.get_pool(pool_id, status="review")["items"][0]
        endpoint = f"/api/pools/{pool_id}/rows/{stale['id']}/resolve"
        assert client.post(endpoint, json={"review_id": stale["review_id"], "decision": "release"}).status_code == 200
        db.finish_pool_claim(claim("replacement-run"), "review")
        alert.get_by_role("button", name="Confirm completion").click()
        table.get_by_text("replacement-run", exact=True).wait_for()
        assert resolutions == [({"review_id": stale["review_id"], "decision": "complete"}, 409)]
        fresh = db.get_pool(pool_id, status="review")["items"][0]
        assert fresh["id"] == stale["id"] and fresh["review_id"] != stale["review_id"]
        click("Review record 1")
        click("Confirm completion")
        alert.get_by_role("button", name="Confirm completion").click()
        page.get_by_text("No matches").wait_for()
        assert resolutions[-1] == ({"review_id": fresh["review_id"], "decision": "complete"}, 200)
        assert db.get_pool(pool_id, status="consumed")["items"][0]["consumed_by_run_id"] == "replacement-run"

        db.finish_pool_claim(active_token, "review")
        click("Refresh")
        click("Review record 2")
        click("Reopen")
        alert.get_by_role("button", name="Reopen").click()
        page.get_by_text("No matches").wait_for()
        assert len(resolutions) == 3 and resolutions[-1][0]["decision"] == "release" and resolutions[-1][1] == 200
        assert db.get_pool(pool_id, status="available")["items"][0]["seq"] == 2
        check_grid(page, db, click, preview)
        click("Approvals · 1")
        click("Yes")
        preview("approval")
        click("Approve")
        page.get_by_text("Recent history · 1").click()
        page.get_by_text("View response").click()
        page.get_by_text("Yes", exact=True).wait_for()
        widths()
        click("Schedules")
        click("New schedule")
        page.get_by_role("combobox", name="Workflow", exact=True).select_option(wf.id)
        version_picker = page.get_by_label("Execution version", exact=True)
        expect(version_picker).to_have_value(inventory_v1["id"])
        page.get_by_text("The latest release is selected by default.", exact=False).wait_for()
        page.get_by_placeholder("Defaults to workflow name").fill("Weekday stock")
        page.locator(".ops-dialog .note span").first.wait_for()
        preview("schedule-form")
        widths()
        click("Sa")
        page.locator(".time-preview span").first.wait_for()
        page.locator(".schedule-form summary").click()
        page.locator(".schedule-form textarea").fill('{"item": "A12"}')
        click("Save schedule")
        schedule_row = page.locator("article.schedule-row").filter(has_text="Weekday stock")
        schedule_row.get_by_text("v1", exact=True).wait_for()
        click("Pause")
        assert db.list_schedules()[0].cron_expr == "0 9 * * 1,2,3,4,5,6"
        db.update_workflow(wf.id, WorkflowUpdate(steps=[
            WorkflowStep(id=wf.steps[0].id, type="log_message", params={"message": "Changed stock check"})]))
        inventory_v2 = db.publish_workflow(wf.id, db.list_workflow_versions(wf.id)["draft_revision"])
        click("Edit")
        expect(version_picker).to_be_enabled()
        expect(version_picker).to_have_value(inventory_v1["id"])
        click("Interval")
        with page.expect_request(lambda req: req.method == "PUT" and "/api/schedules/" in req.url) as edited:
            click("Save schedule")
        assert "version_id" not in edited.value.post_data_json
        schedule_row.get_by_text("Every 5 min", exact=False).wait_for()
        assert not db.list_schedules()[0].enabled
        assert db.list_schedules()[0].version_id == inventory_v1["id"]
        click("Run now")
        alert.get_by_text("Weekday stock · v1", exact=False).wait_for()
        with page.expect_response(lambda res: res.url.endswith(f"/versions/{inventory_v1['id']}/run")) as started:
            alert.get_by_role("button", name="Run now").click()
        assert started.value.ok
        dispatch.assert_called_once()
        assert dispatch.call_args.kwargs["override_vars"] == {"item": "A12"}
        assert dispatch.call_args.kwargs["version_id"] == inventory_v1["id"]
        assert dispatch.call_args.args[0].steps[0].params["message"] == "Check stock"
        preview("schedules")
        widths()
        schedule_id = db.list_schedules()[0].id
        db.record_schedule_outcome(schedule_id, "2026-12-14T09:00:00+08:00", "skipped", "Workflow already queued")
        assert not history_requests
        click("Trigger history")
        history = page.get_by_role("dialog", name="Trigger history")
        history.get_by_text("Skipped", exact=True).wait_for()
        history.get_by_text("v1", exact=True).wait_for()
        history.get_by_text("Workflow already queued", exact=True).wait_for()
        planned = history.locator("time")
        assert planned.get_attribute("datetime") == "2026-12-14T01:00:00.000000+00:00"
        local_time = page.evaluate("new Date('2026-12-14T01:00:00Z').toLocaleString('en-US')")
        assert planned.text_content() == f"Scheduled · {local_time}"
        expected = ("GET", f"/api/schedules/{schedule_id}/occurrences", "limit=20")
        assert history_requests == [expected]
        db.record_schedule_outcome(schedule_id, "2026-12-14T09:05:00+08:00", "failed", "Workflow unavailable")
        history.get_by_role("button", name="Refresh").click()
        history.get_by_text("Trigger failed", exact=True).wait_for()
        history.get_by_text("Workflow unavailable", exact=True).wait_for()
        assert history_requests == [expected, expected]
        assert history.locator("time").count() == 2
        preview("schedule-history")
        page.keyboard.press("Escape")
        click("Edit")
        version_picker.select_option("")
        page.get_by_text("v1 → Follow draft", exact=False).wait_for()
        click("Save schedule")
        schedule_row.get_by_text("Follow draft", exact=True).wait_for()
        assert not db.list_schedules()[0].version_id
        click("Edit")
        expect(version_picker).to_be_enabled()
        expect(version_picker).to_have_value("")
        version_picker.select_option(inventory_v2["id"])
        click("Save schedule")
        schedule_row.get_by_text("v2", exact=True).wait_for()
        assert db.list_schedules()[0].version_id == inventory_v2["id"]
        click("Run history")
        page.get_by_text("Timeout reading inventory").wait_for()
        page.locator(".ops-list").get_by_text("v1", exact=True).wait_for()
        page.locator(".ops-detail").get_by_text("v1", exact=True).wait_for()
        page.get_by_role("button", name="Open current draft").wait_for()
        page.get_by_label("Log level").select_option("error")
        assert not page.get_by_text("Checking stock").count()
        preview("runs")
        click("Variable snapshot")
        assert "231" in page.locator(".run-log").inner_text()
        widths()
        page.keyboard.press("Control+k")
        page.get_by_placeholder("Search pages, workflows, settings or commands").fill("OCR")
        page.keyboard.press("Enter")
        page.locator(".inspection-dialog").wait_for()
        page.get_by_text("Pick a point", exact=True).wait_for()
        click("OCR")
        page.get_by_text("Scan with RapidOCR").wait_for()
        page.keyboard.press("Escape")
        page.locator(".inspection-dialog").wait_for(state="hidden")
        click("Home")
        click("New workflow")
        page.get_by_placeholder("Find templates or features").fill("卡片内局部抽取")
        click("Guide")
        page.get_by_text("案例_待搜索关键词", exact=False).first.wait_for()
        click("Use template")
        page.get_by_title("案例01 · 必应批量搜索与卡片内结果采集", exact=True).first.wait_for()
        before = db.get_pool("案例_待搜索关键词")
        assert before["available_count"] > 0
        click("More workflow actions")
        click("AI assistant")
        assistant = page.locator(".workflow-assistant")
        assistant.get_by_role("button", name="Preview current workflow").click()
        assistant.get_by_role("button", name="Send", exact=True).click()
        assistant.get_by_text("仅静态预演", exact=False).wait_for()
        assert db.get_pool("案例_待搜索关键词")["available_count"] == before["available_count"]
        assert not db.list_runs()
        page.keyboard.press("Escape")
        page.locator(".af-flow-list").get_by_text("遍历待搜索关键词池", exact=True).click()
        reliable = page.get_by_role("switch", name="Reliable consumption", exact=True)
        assert reliable.get_attribute("aria-checked") == "false"
        with page.expect_response(lambda res: res.request.method == "PUT" and "/api/workflows/" in res.url) as saved:
            reliable.click()
        assert saved.value.ok
        saved_loop = next(step for step in saved.value.json()["steps"] if step["type"] == "loop")
        assert saved_loop["params"]["reliable_consume"] is True
        template_id = saved.value.json()["id"]
        path = f"/api/workflows/{template_id}"
        click("More workflow actions")
        click("Publish & versions")
        releases = page.get_by_role("dialog", name="Publish & versions")
        releases.get_by_text("No versions published yet").wait_for()
        releases.get_by_label("Release note").fill("Keep reliable consumption enabled")
        with page.expect_response(lambda res: res.request.method == "POST" and res.url.endswith(path + "/versions")) as published:
            click("Publish version")
        assert published.value.ok
        version = published.value.json()
        assert version["version_number"] == 1 and version["note"] == "Keep reliable consumption enabled"
        releases.get_by_text("Current draft published as v1", exact=True).wait_for()
        releases.get_by_text("Matches the saved draft", exact=True).wait_for()
        assert not any(p.endswith("/performance") for p in workflow_reads)
        click("Performance")
        releases.get_by_text("No finished runs yet.", exact=False).wait_for()
        assert not releases.get_by_role("combobox", name="Compare with").count()
        click("Draft changes")
        releases.get_by_text("Matches the saved draft", exact=True).wait_for()
        page.keyboard.press("Escape")
        with page.expect_response(lambda res: res.request.method == "PUT" and res.url.endswith(path)) as changed:
            reliable.click()
        changed_loop = next(step for step in changed.value.json()["steps"] if step["id"] == saved_loop["id"])
        assert not changed_loop["params"].get("reliable_consume")
        click("More workflow actions")
        version_path = f"{path}/versions/{version['id']}"
        with page.expect_response(lambda res: res.url.endswith(version_path + "/diff")) as compared:
            click("Publish & versions")
        assert any(change["step_id"] == saved_loop["id"] and "params" in change["fields"]
                   for change in compared.value.json()["changes"])
        loop_change = releases.get_by_role("listitem").filter(has_text="遍历待搜索关键词池")
        loop_change.get_by_text("Changed", exact=True).wait_for()
        loop_change.get_by_text("Parameters", exact=False).wait_for()
        preview("version-comparison")
        click("Restore to draft")
        assert not next(step for step in db.get_workflow(template_id).steps if step.id == saved_loop["id"]).params.get("reliable_consume")
        with page.expect_response(lambda res: res.url.endswith(version_path + "/restore")) as restored:
            alert.get_by_role("button", name="Confirm restore").click()
        assert restored.value.ok
        releases.wait_for(state="hidden")
        page.locator(".af-flow-list").get_by_text("遍历待搜索关键词池", exact=True).click()
        expect(reliable).to_have_attribute("aria-checked", "true")
        assert db.list_workflow_versions(template_id)["versions"][0]["matches_draft"]

        # A second editor has added a wait. Reload its saved draft before generating proposals.
        original = db.get_workflow(template_id)
        updated = client.put(path, json={"expected_edit_revision": original.edit_revision,
                                         "steps": [s.model_dump(mode="json") for s in [*original.steps, wait_step]]})
        assert updated.is_success, updated.text
        pending = db.get_workflow(template_id)
        click("More workflow actions")
        click("Publish & versions")
        releases.get_by_text("The saved draft changed", exact=True).wait_for()
        click("Reload draft")
        releases.wait_for(state="hidden")
        wait_row = page.locator(f'.af-flow-list [data-step-id="{wait_step.id}"]')
        wait_row.wait_for()
        expect(wait_row).not_to_contain_text("≤")
        click("Workflow metrics & optimization")
        review = page.get_by_role("dialog", name="Review AI changes")

        def review_optimization():
            with page.expect_response(lambda res: res.url.endswith(path + "/proposals")) as response:
                click("AI optimize")
            assert response.value.ok, response.value.text()
            assert response.value.request.post_data_json["kind"] == "optimize"
            proposal = response.value.json()["proposal"]
            assert response.value.json()["report"]["metrics"]["sample_count"] == 1
            review.get_by_text("Current draft → AI proposal", exact=True).wait_for()
            change = review.get_by_role("listitem").filter(has_text=wait_step.name)
            change.get_by_text("2000 ms → Smart wait", exact=True).wait_for()
            assert db.get_workflow(template_id) == pending
            return proposal

        review_optimization()
        preview("ai-proposal")
        click("Proposed steps")
        proposed_steps = json.loads(review.locator("pre").inner_text())
        assert proposed_steps[-1]["id"] == wait_step.id and proposed_steps[-1]["params"]["smart_wait"] is True
        with page.expect_response(lambda res: res.url.endswith("/api/workflows/render-code")) as rendered:
            click("Proposed code")
        code = rendered.value.json()["code"]
        assert code
        expect(review.locator("pre")).to_have_text(code)
        review.get_by_role("button", name="Cancel", exact=True).click()
        review.wait_for(state="hidden")
        expect(wait_row).not_to_contain_text("≤")
        assert db.get_workflow(template_id) == pending
        proposal = review_optimization()
        with page.expect_response(lambda res: res.url.endswith(path + "/proposals/apply")) as applied:
            click("Apply to draft")
        assert applied.value.ok and applied.value.request.post_data_json == {
            "expected_revision": proposal["diff"]["draft_revision"], "token": proposal["token"]}
        review.wait_for(state="hidden")
        expect(wait_row).to_contain_text("≤")
        optimized = db.get_workflow(template_id)
        assert optimized.steps[-1].id == wait_step.id and optimized.steps[-1].params["smart_wait"] is True
        assert optimized.script_code == code
        frozen = db.get_workflow_bundle(template_id, version["id"])[template_id]
        assert frozen.steps == original.steps
        assert offline.call_count == 2
        assert db.get_pool("案例_待搜索关键词")["available_count"] == before["available_count"]
        assert not db.list_runs()
        dispatch.assert_called_once()

        # A concurrent rename must pause autosave, preserve local edits and require explicit discard.
        v2 = db.publish_workflow(template_id, db.list_workflow_versions(template_id)["draft_revision"])
        remote_name = "Saved in another editor"
        assert client.put(path, json={"name": remote_name, "expected_edit_revision": optimized.edit_revision}).is_success
        name = page.get_by_label("Workflow name", exact=True)
        with page.expect_response(lambda res: res.request.method == "PUT" and res.url.endswith(path)) as conflict:
            name.fill("Keep these local changes")
        assert conflict.value.status == 409 and edit_conflicts == [path]
        assert conflict.value.request.post_data_json["expected_edit_revision"] == optimized.edit_revision
        warning = page.get_by_role("alert").filter(has_text="Draft changed. Autosave paused.")
        warning.get_by_role("button", name="Save a copy").wait_for()
        page.once("dialog", lambda dialog: dialog.dismiss())
        click("Reload draft")
        expect(name).to_have_value("Keep these local changes")
        assert db.get_workflow(template_id).name == remote_name
        page.once("dialog", lambda dialog: dialog.accept())
        with page.expect_response(lambda res: res.request.method == "GET" and res.url.endswith(path)):
            click("Reload draft")
        expect(name).to_have_value(remote_name)
        warning.wait_for(state="hidden")
        assert edit_conflicts == [path]

        # Real version reports over synthetic terminal runs. No workflow is dispatched.
        v3 = db.publish_workflow(template_id, db.list_workflow_versions(template_id)["draft_revision"])

        def sample(release, status, ms, tokens, takeovers, dispatched=1):
            run_id = db.create_run(template_id, remote_name, "manual", 1, {},
                                   version_id=release["id"], version_number=release["version_number"])
            db.update_run(run_id, status=status, duration_ms=ms, run_ai_tokens=tokens, takeover_count=takeovers,
                          dispatched=dispatched, finished_at="2026-12-15 11:00:00")
            return run_id

        db.finish_pool_claim(claim(sample(v2, "completed", 750, 0, 0)), "review")
        sample(v3, "completed", 225, 120, 1)
        sample(v3, "failed", 450, 60, 0)
        sample(v3, "stopped", 0, None, None, dispatched=0)
        workflow_reads.clear()
        click("More workflow actions")
        click("Publish & versions")
        releases.get_by_text("Matches the saved draft", exact=True).wait_for()
        assert path not in workflow_reads  # The version list already includes the edit revision.
        click("Performance")
        baseline = releases.get_by_role("combobox", name="Compare with")
        expect(baseline).to_have_value(v2["id"])
        report = releases.get_by_role("table", name="Version performance")

        def metric(label, selected, compared):
            cells = report.get_by_role("row").filter(has_text=label).get_by_role("cell")
            expect(cells).to_have_text([selected, compared])

        metric("Dispatched / sampled", "2 / 3", "1 / 1")
        metric("Completion rate", "50%", "100%")
        metric("Duration P50 / P95", "225 / 450", "750 / 750")
        metric("Pending review", "0", "1")
        expect(report.get_by_role("row").filter(has_text="Tokens per run")).to_contain_text("180 / 2 runs")
        expect(report.get_by_role("row").filter(has_text="Takeovers per run")).to_contain_text("1 / 2 runs")
        preview("version-performance")
        click("View v3")  # Keep the detail pane visible at narrow widths.
        widths()
        baseline.select_option(version["id"])
        metric("Completion rate", "50%", "—")
        click("View v2")
        metric("Completion rate", "100%", "—")
        assert not any(p.endswith("/diff") for p in workflow_reads)
        with page.expect_response(lambda res: res.url.endswith(f"/versions/{v2['id']}/diff")):
            click("Draft changes")
        releases.get_by_text("Workflow changes", exact=False).wait_for()
        dispatch.assert_called_once()
        page.keyboard.press("Escape")
        click("New workflow")
        click("Create blank workflow")
        page.get_by_text("Add your first step", exact=True).wait_for()
        assert page.get_by_role("button", name="Start recording", exact=True).count() == 1
        assert not page.get_by_role("button", name="Create from template", exact=True).count()
        assert not page.get_by_role("region", name="Workflow toolbar").get_by_role("button", name="Run", exact=True).count()
        preview("editor-blank")
        click("Recording options")
        page.get_by_role("switch", name="Keep pauses").wait_for()
        assert not page.get_by_role("button", name="Run & record").count()
        page.keyboard.press("Escape")
        db.create_approval("run1", wf.id, wf.name, "输入单号", approval_type="text_input", timeout_sec=180)
        mark = db.create_approval("run1", wf.id, wf.name, "标记位置测试", approval_type="click_point",
                                  screenshot_filename="mark.png", image_meta={"orig_width": 192, "orig_height": 192})
        page.goto("http://studio.invalid/?lang=zh-CN")
        click("新建流程")
        page.locator(".template-steps").first.wait_for()
        preview("templates-zh")
        page.set_viewport_size({"width": 390, "height": 720})
        page.locator(".ops-row").filter(has_text="公开书店").click()
        page.get_by_role("button", name="使用此模板").click(trial=True)
        preview("template-preview-narrow")
        click("← 返回模板列表")
        page.keyboard.press("Escape")
        page.set_viewport_size({"width": 1320, "height": 800})
        click("人工审批 · 2")
        page.get_by_placeholder("输入回复").fill("T-001")
        page.locator(".ops-row").filter(has_text="标记位置测试").click()
        page.locator(".review-image img").click()
        preview("approval-zh")
        click("放大")
        page.locator(".image-dialog img").click()
        click("返回请求")
        click("确认提交")
        page.get_by_placeholder("输入回复").wait_for()
        assert page.get_by_placeholder("输入回复").input_value() == "T-001"
        point = db.get_approval(mark["id"])["response_data"]["point"]
        assert abs(point["x"]-96) <= 1 and abs(point["y"]-96) <= 1
        click("运行记录")
        page.get_by_text("Timeout reading inventory").wait_for()
        preview("runs-zh")
        click("定时任务")
        click("新建计划")
        page.locator(".time-preview span").first.wait_for()
        preview("schedule-zh")
        page.keyboard.press("Escape")
        click("数据池")
        page.locator(".ops-row").filter(has_text="案例_待搜索关键词").click()
        page.locator(".pool-table tbody tr").first.wait_for()
        preview("pool-zh")
        page.set_viewport_size({"width": 390, "height": 720})
        preview("pool-narrow")
        click("← 返回数据池")
        page.locator(".ops-row").filter(has_text="Orders").click()
        click("取用与维护")
        click("实际取用一条")
        page.get_by_role("alertdialog").get_by_role("button", name="实际取用一条").click()
        page.get_by_text("取用结果", exact=True).wait_for()
        assert db.get_pool("Orders")["consumed_count"] == 1
        page.keyboard.press("Escape")
        page.get_by_role("button", name="已使用 1").click()
        page.locator(".pool-table .cell-value").click()
        assert not page.get_by_role("button", name="编辑记录").count()
        page.keyboard.press("Escape")
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    check()
