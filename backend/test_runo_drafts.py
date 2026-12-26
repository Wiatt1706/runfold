"""Runo design and save are separate. No external model or desktop is needed."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import workflows
from app.core.ai_tools import ArchitectToolkit
from app.database import Database


TABLE = {"name": "待核对订单", "mode": "consume_once", "description": "每日核对订单",
         "fields": [{"name": "订单号", "field_key": "order_no", "field_type": "text"}]}
FLOW = {"name": "核对订单", "steps": [
    {"type": "loop", "params": {"loop_mode": "data_pool", "pool_name": TABLE["name"], "item_var": "row"},
     "children": [{"type": "log_message", "params": {"message": "{{row.order_no}}"}}]},
]}


class RunoDraftTests(TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("app.database.DB_PATH", directory / "test.db"))
        self.enterContext(patch("app.database.SECRET_KEY_PATH", directory / "key"))
        self.db = Database()
        self.addCleanup(self.db.close_pooled_connections)
        for module in ("app.api.workflows", "app.core.ai_tools", "app.core.ai_bridge", "app.core.desktop_draft"):
            self.enterContext(patch(module + ".db", self.db))
        self.emit = self.enterContext(patch.object(workflows.broadcaster, "emit"))
        self.start = self.enterContext(patch.object(workflows.runner, "start_workflow_async"))
        app = FastAPI()
        app.include_router(workflows.router)
        self.client = self.enterContext(TestClient(app))
        self.before = self.snapshot()

    def snapshot(self):
        with self.db._tx() as conn:
            counts = {table: conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in (
                "workflows", "runs", "data_pools", "data_fields", "schedules",
            )}
            counts["data_pool_items"] = conn.execute(
                "SELECT COALESCE(SUM(total_count), 0) FROM pool_stats"
            ).fetchone()[0]
            return counts

    def save(self, **body):
        return self.client.post("/api/workflows/save-draft", json=body)

    def ask(self, text):
        # Deliberately omit allow_mutations to exercise the server-side override.
        return self.client.post("/api/workflows/architect", json={"draft_mode": True, "home": True, "prompt": text})

    def test_bounded_generation_then_explicit_atomic_save(self):
        def model(messages, tools, dispatch, **_):
            names = {tool["function"]["name"] for tool in tools}
            self.assertIn("propose_table", names)
            self.assertIn("compile_workflow_script", names)
            self.assertIn("propose_table", messages[0]["content"])
            for forbidden in ("execute_now", "create_table", "add_table_rows", "link_tables", "start_recording",
                              "stop_recording", "save_memory", "plan_schedule", "create_subworkflow"):
                self.assertNotIn(forbidden, names)
                self.assertFalse(dispatch(forbidden, {})["ok"])
            self.assertFalse(dispatch("propose_table", {**TABLE, "initial_rows": [{}]})["ok"])
            self.assertTrue(dispatch("propose_table", TABLE)["ok"])
            self.assertFalse(dispatch("compile_workflow_script", {"python_code": "ctx.log('无关联')"})["ok"])
            result = dispatch("compile_workflow_script", {
                "name": FLOW["name"], "apply_mode": "replace_current",
                "python_code": "for row in ctx.iter_pool('待核对订单', max_items=10):\n    ctx.log('{{row.order_no}}')",
            })
            self.assertTrue(result["ok"], result)
            return {"content": "请核对草稿。"}

        with patch.object(workflows.AIBridge, "run_tool_loop", side_effect=model), \
             patch("app.core.ai_architect.get_sensory_motor") as capture:
            response = self.ask("每日重复核对订单，帮我建表并生成批量流程")
            capture.assert_not_called()
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["table_draft"], TABLE)
        self.assertEqual(result["workflow"]["apply_mode"], "create_new")
        self.assertFalse(any(result["artifacts"].values()))
        self.assertEqual(self.snapshot(), self.before)
        self.emit.assert_not_called()
        workflow = {key: result["workflow"][key] for key in ("name", "steps", "description")}
        response = self.save(table_draft=result["table_draft"], workflow=workflow)
        self.assertEqual(response.status_code, 200, response.text)
        saved = response.json()
        self.assertEqual(set(saved["workflow"]), {"name", "id"})
        pool = self.db.get_pool(saved["table"]["id"])
        self.assertEqual(pool["items"], [])
        self.assertEqual(pool["fields"][0]["field_key"], "order_no")
        self.assertIn("ctx.iter_pool('待核对订单'", self.db.get_workflow(saved["workflow"]["id"]).script_code)
        self.emit.assert_called_once()
        self.start.assert_not_called()
        self.assertEqual(self.snapshot(), {**self.before, "workflows": self.before["workflows"] + 1,
                                          "data_pools": self.before["data_pools"] + 1,
                                          "data_fields": self.before["data_fields"] + 1})

    def test_independent_table_and_desktop_drafts(self):
        def table_only(_, tools, dispatch, **kwargs):
            self.assertTrue(dispatch("propose_table", TABLE)["ok"])
            return {"content": "已设计空表"}

        with patch.object(workflows.AIBridge, "run_tool_loop", side_effect=table_only):
            result = self.ask("请设计订单数据池").json()
        self.assertIsNone(result["workflow"])
        self.assertIsNone(self.db.get_pool(TABLE["name"]))
        self.assertIsNone(self.save(table_draft=result["table_draft"]).json()["workflow"])
        proposal = self.ask("操作电脑，打开记事本").json()["workflow"]
        workflow = {key: proposal[key] for key in ("name", "description", "steps")}
        saved = self.save(workflow=workflow).json()
        self.assertIsNone(saved["table"])
        self.assertEqual(self.db.get_workflow(saved["workflow"]["id"]).steps[0].type, "ai_agent")
        self.start.assert_not_called()

    def test_desktop_once_requires_local_confirmation_and_rebuilds_the_step(self):
        endpoint = "/api/workflows/desktop-once"
        goal = "打开记事本"
        result = self.ask(goal).json()
        self.assertEqual(result["workflow"]["steps"][0]["params"]["goal"], goal)
        self.start.assert_not_called()
        app = FastAPI()
        app.include_router(workflows.router)
        with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 8000)) as client:
            self.assertEqual(client.post(endpoint, json={"goal": goal}).status_code, 403)
            client.headers["X-Runfold-Local"] = "studio"
            for headers in ({"Origin": "http://elsewhere.test"}, {"X-Runfold-Relayed": "1"}):
                self.assertEqual(client.post(endpoint, headers=headers, json={"goal": goal}).status_code, 403)
            for body in ({"goal": goal, "steps": []}, {"goal": "{{secret}}"}, {"goal": "每天打开记事本"}):
                self.assertEqual(client.post(endpoint, json=body).status_code, 422)
            self.start.assert_not_called()
            self.start.return_value = "run_once"
            result = client.post(endpoint, json={"goal": goal, "companion_hud": True})
            self.assertEqual(result.json(), {"run_id": "run_once"})
        self.start.assert_called_once()
        workflow, = self.start.call_args.args
        self.assertFalse(workflow.settings.show_hud)
        self.assertEqual(workflow.settings.on_conflict, "skip")
        self.assertEqual(workflow.settings.concurrency_mode, "exclusive_desktop")
        self.assertEqual(workflow.steps[0].params["goal"], goal)
        self.assertFalse(workflow.steps[0].params["allow_pool_access"])
        self.assertEqual(self.snapshot(), self.before)

    def test_existing_clients_and_control_commands(self):
        for writable in (True, False):
            kit = ArchitectToolkit(allow_mutations=writable)
            self.assertFalse(kit.execute("propose_table", TABLE)["ok"])
            self.assertEqual(writable, "create_table" in {t["function"]["name"] for t in kit.tools})
        with patch.object(workflows, "execute_control_command") as control:
            for text in ("暂停", "继续", "停止"):
                self.assertIn("未操作", self.ask(text).json()["reply"])
            control.assert_not_called()

    def test_read_only_lookups_use_page_and_summary_queries(self):
        kit = ArchitectToolkit(draft_mode=True)
        saved = self.save(table_draft=TABLE, workflow=FLOW).json()
        with patch.object(self.db, "list_workflows", side_effect=AssertionError("full workflow list")), \
             patch.object(self.db, "get_pool", wraps=self.db.get_pool) as load:
            self.assertIn(saved["workflow"]["id"], {w["id"] for w in kit.execute("list_workflows", {})["workflows"]})
            detail = kit.execute("get_workflow_detail", {"workflow_id_or_name": FLOW["name"]})
            self.assertEqual(detail["workflow"]["id"], saved["workflow"]["id"])
            result = kit.execute("get_table_rows", {"table_name": TABLE["name"]})
            self.assertEqual(result["rows"], [])
            load.assert_called_once_with(TABLE["name"], page=1)

    def test_rejects_invalid_or_unreviewed_data_before_writing(self):
        field = TABLE["fields"][0]
        for change in ({"name": " "}, {"name": "{{other}}"}, {"fields": []}, {"initial_items": ["注入"]},
                       {"fields": [field, {**field, "field_key": "second"}]},
                       {"fields": [field, {"name": "另一列", "field_key": "ORDER_NO"}]},
                       {"fields": [{**field, "field_type": "link"}]}, {"fields": [{**field, "config": {}}]},
                       *({"fields": [{**field, "field_key": key}]} for key in ("_id", "_pool_id", "a.b", "1"))):
            with self.subTest(change=change):
                self.assertEqual(self.save(table_draft={**TABLE, **change}).status_code, 422)
        for change in ({"hotkey": "F11"}, {"script_code": "pass"}, {"name": ""}, {"steps": []},
                       {"steps": [{"type": "wait"}]},
                       {"steps": [{"type": "pool_push", "params": {"pool_name": TABLE["name"], "cells": {"x": 0}}}]}):
            self.assertEqual(self.save(table_draft=TABLE, workflow={**FLOW, **change}).status_code, 422)
        self.assertEqual(self.save().status_code, 422)
        self.assertEqual(self.snapshot(), self.before)
        self.emit.assert_not_called()

    def test_conflicts_do_not_overwrite_and_an_insert_failure_rolls_back(self):
        self.assertEqual(self.save(workflow=FLOW).status_code, 200)
        before = self.snapshot()
        self.assertEqual(self.save(table_draft=TABLE, workflow=FLOW).status_code, 409)
        self.assertEqual(self.snapshot(), before)
        with self.db._tx() as conn:
            conn.execute("""CREATE TRIGGER reject_workflow BEFORE INSERT ON workflows
                            BEGIN SELECT RAISE(ABORT, 'blocked'); END""")
        self.assertEqual(self.save(table_draft=TABLE, workflow={**FLOW, "name": "其他流程"}).status_code, 409)
        self.assertEqual(self.snapshot(), before)
        self.emit.assert_not_called()

    def test_loop_fields_follow_the_declared_schema_and_nested_scope(self):
        loop = FLOW["steps"][0]
        child = {"type": "log_message", "params": {"message": "{{row.missing}}"}}
        bad = {**FLOW, "steps": [{**loop, "children": [child]}]}
        self.assertEqual(self.save(table_draft=TABLE, workflow=bad).status_code, 422)
        self.assertEqual(self.snapshot(), self.before)
        nested = {"type": "loop", "params": {"loop_mode": "for_each", "item_var": "row"},
                  "children": [child]}
        good = {**FLOW, "steps": [{**loop, "children": [nested]}]}
        self.assertEqual(self.save(table_draft=TABLE, workflow=good).status_code, 200)

    def test_concurrent_confirmation_only_creates_one_pair(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.save(table_draft=TABLE, workflow=FLOW).status_code, range(2)))
        self.assertEqual(sorted(results), [200, 409])
        self.emit.assert_called_once()
        self.assertEqual(self.save(table_draft={**TABLE, "name": "  待核对订单 "}).status_code, 409)
        self.assertEqual(self.snapshot()["workflows"], self.before["workflows"] + 1)
