"""Tests for rich target trace distillation, SQLite persistence, and one-click trace-to-task API."""
from __future__ import annotations

import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import workflows as workflows_api
from app.core import trace_distiller
from app.core.code_sync import python_to_steps
from app.database import db


class TraceDistillerTests(unittest.TestCase):
    def test_distills_web_resolved_selectors_and_parameterizes_safely(self) -> None:
        from app.core.trace_distiller import distill_execution_trace

        trace = [
            {
                "step": 1,
                "tool": "web_input",
                "args": {"element_id": 2, "text": "小米SU7", "press_enter": True},
                "ok": True,
                "resolved": {
                    "selector": '[data-testid="search-input"]',
                    "selector_candidates": ['input[placeholder="搜索商品"]', '#kw'],
                    "element_placeholder": "搜索商品",
                    "url": "https://shop.example.com",
                },
            },
            {
                "step": 2,
                "tool": "request_screenshot",
                "args": {"reason": "check"},
                "ok": True,
                "resolved": {},
            },
            {
                "step": 3,
                "tool": "web_input",
                "args": {"element_id": 4, "text": "sk-secret1234567890abcdef"},
                "ok": True,
                "resolved": {
                    "selector": "#api-key",
                    "element_placeholder": "API Key 密钥",
                },
            },
            {
                "step": 4,
                "tool": "web_click",
                "args": {"element_id": 5, "reason": "筛选一天内"},
                "ok": True,
                "resolved": {
                    "selector": '[data-e2e="filter-day"]',
                    "selector_candidates": ['button:has-text("一天内")'],
                    "element_text": "一天内",
                },
            },
            {
                "step": 5,
                "tool": "web_click",
                "args": {"element_id": 99},
                "ok": False,
                "error": "stale",
                "resolved": {"selector": "#broken"},
            },
            {
                "step": 6,
                "tool": "wait_ms",
                "args": {"ms": 1500},
                "ok": True,
                "resolved": {"waited_ms": 1500},
            },
        ]

        compiled = distill_execution_trace(trace, url="https://shop.example.com", scope="web", parameterize=True)
        self.assertTrue(compiled["zero_ai"])
        self.assertEqual(compiled["deterministic_steps"], 3)  # goto + input + click (trailing wait & secret dropped)
        self.assertIn('[data-testid="search-input"]', compiled["script_code"])
        self.assertIn("selector_candidates=['input[placeholder=\"搜索商品\"]', '#kw']", compiled["script_code"])
        self.assertIn("{{keyword}}", compiled["script_code"])
        self.assertNotIn("sk-secret1234567890abcdef", compiled["script_code"])
        self.assertEqual(len(compiled["inputs"]), 1)
        self.assertEqual(compiled["inputs"][0]["name"], "keyword")
        self.assertEqual(compiled["variables"]["keyword"], "小米SU7")

        ok, steps, err, _ = python_to_steps(compiled["script_code"])
        self.assertTrue(ok, err)
        step_types = [s.type for s in steps]
        self.assertEqual(step_types, ["web_connect", "web_goto", "web_input", "web_click"])
        self.assertEqual(steps[2].params["selector"], '[data-testid="search-input"]')
        self.assertEqual(steps[2].params["text"], "{{keyword}}")
        self.assertEqual(steps[3].params["selector_candidates"], ['button:has-text("一天内")'])

    def test_distills_desktop_uia_hotkey_and_pool_steps(self) -> None:
        from app.core.code_sync import python_to_steps
        from app.core.trace_distiller import distill_execution_trace

        trace = [
            {
                "step": 1,
                "tool": "desktop_uia_type",
                "args": {"element_id": 1, "text": "ORD-2026-088", "press_enter": True},
                "ok": True,
                "resolved": {
                    "window_title": "订单管理系统",
                    "window_process": "erp.exe",
                    "control_name": "订单号输入框",
                    "automation_id": "txtOrderNo",
                    "control_type": "EditControl",
                },
            },
            {
                "step": 2,
                "tool": "desktop_uia_click",
                "args": {"element_id": 2},
                "ok": True,
                "resolved": {
                    "window_title": "订单管理系统",
                    "window_process": "erp.exe",
                    "control_name": "查询",
                    "automation_id": "btnQuery",
                    "control_type": "ButtonControl",
                },
            },
            {
                "step": 3,
                "tool": "desktop_hotkey",
                "args": {"keys": "ctrl+s"},
                "ok": True,
                "resolved": {"keys": "ctrl+s", "window_title": "订单管理系统", "window_process": "erp.exe"},
            },
            {
                "step": 4,
                "tool": "pool_push",
                "args": {"table_name": "已核对订单", "row": {"order_no": "ORD-2026-088"}},
                "ok": True,
                "resolved": {"table": "已核对订单"},
            },
        ]

        compiled = distill_execution_trace(trace, scope="desktop", parameterize=True)
        self.assertTrue(compiled["zero_ai"])
        self.assertIn("ctx.window.activate", compiled["script_code"])
        self.assertIn("ctx.uia.set_text('{{order_no}}'", compiled["script_code"])
        self.assertIn("ctx.uia.click_control", compiled["script_code"])
        self.assertIn("ctx.keyboard.hotkey('ctrl+s')", compiled["script_code"])
        self.assertIn("ctx.pool.push('已核对订单'", compiled["script_code"])
        self.assertEqual(compiled["variables"]["order_no"], "ORD-2026-088")

        ok, steps, err, _ = python_to_steps(compiled["script_code"])
        self.assertTrue(ok, err)
        self.assertEqual(
            [s.type for s in steps],
            ["window_activate", "uia_set_text", "key_press", "uia_click", "hotkey", "pool_push"],
        )

    def test_persists_trace_in_sqlite_and_creates_versioned_scheduled_task_in_one_call(self) -> None:
        from app.api import workflows as workflows_api
        from app.core import trace_distiller
        from app.database import db

        entry = trace_distiller.record_execution_trace(
            goal="查询订单状态",
            scope="web",
            url="https://orders.example.com",
            window_title="",
            res={
                "success": True,
                "summary": "已查询订单",
                "steps_used": 2,
                "action_trace": [
                    {
                        "step": 1,
                        "tool": "web_input",
                        "args": {"element_id": 1, "text": "ORD-991", "press_enter": True},
                        "ok": True,
                        "resolved": {
                            "selector": "#order-search",
                            "element_placeholder": "输入订单号",
                        },
                    },
                    {
                        "step": 2,
                        "tool": "web_click",
                        "args": {"element_id": 2},
                        "ok": True,
                        "resolved": {
                            "selector": "#btn-query",
                            "element_text": "查询",
                        },
                    },
                ],
            },
        )

        # Clear in-memory buffer to verify SQLite persistence survives restarts.
        with trace_distiller._TRACE_LOCK:
            trace_distiller._RECENT_TRACES.clear()

        loaded = trace_distiller.get_execution_trace_by_id(entry["id"])
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded["goal"], "查询订单状态")
        self.assertEqual(loaded["variables"].get("order_no"), "ORD-991")

        app = FastAPI()
        app.include_router(workflows_api.router)
        client = TestClient(app)

        recent = client.get("/api/workflows/traces/recent").json()
        self.assertTrue(any(item["id"] == entry["id"] for item in recent))

        with patch.object(workflows_api.schedule_manager, "sync_schedule"), \
                patch.object(workflows_api.schedule_manager, "get_next_run_time", return_value="2026-12-22 09:00:00"):
            resp = client.post(
                "/api/workflows/from-trace",
                json={
                    "trace_id": entry["id"],
                    "name": "每日查询订单",
                    "variables": {"order_no": "ORD-2027"},
                    "schedule_preset": "daily_9",
                    "auto_publish": True,
                },
            )
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertTrue(body["zero_ai"])
        self.assertEqual(body["workflow"]["name"], "每日查询订单")
        self.assertEqual(body["workflow"]["variables"]["order_no"], "ORD-2027")
        self.assertEqual(body["version"]["version_number"], 1)
        self.assertIsNotNone(body["schedule"])
        self.assertEqual(body["schedule"]["cron_expr"], "0 9 * * *")
        self.assertEqual(body["schedule"]["version_id"], body["version"]["id"])

        saved_wf = db.get_workflow(body["workflow"]["id"])
        self.assertIsNotNone(saved_wf)
        self.assertEqual(len(saved_wf.inputs), 1)
        self.assertEqual(saved_wf.inputs[0].key, "order_no")


if __name__ == "__main__":
    unittest.main()
