"""Tests for AI usage telemetry, DeepSeek compatibility, agent recovery, platform tools, and workflow patching."""
from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

import httpx

from app.core.ai_agent import run_bounded_agent
from app.core.ai_architect import generate_tables_with_ai, run_architect
from app.core.ai_bridge import AIBridge, extract_usage_details
from app.core.ai_tools import ArchitectToolkit
from app.core.chat_stream import ChatStream, _openai
from app.core.mcp_server import RunfoldMCPServer
from app.database import Database
from app.engine.agent_actions import AgentActions
from app.models import DataFieldCreate, DataPoolCreate, WorkflowCreate, WorkflowStep


class TestUsageTrackingAndDeepSeekCompat(unittest.TestCase):
    def test_extract_usage_details_openai_deepseek_and_anthropic(self):
        ds = extract_usage_details({
            "prompt_tokens": 1200,
            "completion_tokens": 350,
            "total_tokens": 1550,
            "prompt_cache_hit_tokens": 800,
            "completion_tokens_details": {"reasoning_tokens": 140},
        })
        self.assertIsNotNone(ds)
        assert ds is not None
        self.assertEqual(ds["prompt_tokens"], 1200)
        self.assertEqual(ds["completion_tokens"], 350)
        self.assertEqual(ds["total_tokens"], 1550)
        self.assertEqual(ds["cache_read_tokens"], 800)
        self.assertEqual(ds["reasoning_tokens"], 140)

        anth = extract_usage_details({
            "input_tokens": 500,
            "output_tokens": 200,
            "cache_read_input_tokens": 300,
            "cache_creation_input_tokens": 100,
        })
        self.assertIsNotNone(anth)
        assert anth is not None
        self.assertEqual(anth["total_tokens"], 1100)
        self.assertEqual(anth["cache_read_tokens"], 300)
        self.assertEqual(anth["cache_creation_tokens"], 100)

    def test_bridge_usage_summary_merge_and_estimated_fallback(self):
        b1 = AIBridge(base_url="https://api.deepseek.com/v1", api_key="sk-test", model="deepseek-chat")
        b2 = AIBridge(base_url="https://api.deepseek.com/v1", api_key="sk-test", model="deepseek-reasoner")
        b1._record_usage(
            {"usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150, "prompt_cache_hit_tokens": 40}},
            {"model": "deepseek-chat"},
        )
        b2._record_usage(
            {"usage": {"prompt_tokens": 200, "completion_tokens": 80, "total_tokens": 280,
                       "completion_tokens_details": {"reasoning_tokens": 60}}},
            {"model": "deepseek-reasoner"},
        )
        b1.merge_usage(b2)
        summary = b1.usage_summary()
        self.assertEqual(summary["total_tokens"], 430)
        self.assertEqual(summary["prompt_tokens"], 300)
        self.assertEqual(summary["completion_tokens"], 130)
        self.assertEqual(summary["cache_read_tokens"], 40)
        self.assertEqual(summary["reasoning_tokens"], 60)
        self.assertEqual(summary["calls"], 2)
        self.assertTrue(summary["exact"])
        self.assertFalse(summary["estimated"])
        self.assertEqual(sorted(summary["models"]), ["deepseek-chat", "deepseek-reasoner"])
        self.assertEqual(b1.reported_tokens, 430)

        # Missing provider usage keeps reported_tokens=None while providing estimated total
        b1._record_usage(
            {"choices": [{"message": {"content": "好的"}}]},
            {"model": "deepseek-chat", "messages": [{"role": "user", "content": "你好世界" * 20}]},
        )
        self.assertIsNone(b1.reported_tokens)
        est = b1.usage_summary()
        self.assertTrue(est["estimated"])
        self.assertFalse(est["exact"])
        self.assertGreater(est["total_tokens"], 430)

    def test_chat_stream_accumulates_reasoning_and_trailing_usage_without_leaking(self):
        emitted: list[str] = []
        events = [
            {"choices": [{"delta": {"reasoning_content": "思考1"}}]},
            {"choices": [{"delta": {"reasoning_content": "思考2", "content": "你好"}}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
            {"choices": [], "usage": {"prompt_tokens": 88, "completion_tokens": 22, "total_tokens": 110}},
        ]
        data = _openai(iter(events), emitted.append)
        msg = data["choices"][0]["message"]
        self.assertEqual(msg["content"], "你好")
        self.assertEqual(msg["reasoning_content"], "思考1思考2")
        self.assertEqual(data["usage"]["total_tokens"], 110)
        self.assertEqual("".join(emitted), "你好")
        self.assertNotIn("思考", "".join(emitted))

    def test_deepseek_reasoner_preserves_reasoning_content_and_synthesizes_after_max_rounds(self):
        bridge = AIBridge(base_url="https://api.deepseek.com/v1", api_key="sk-test", model="deepseek-reasoner")
        seen_messages: list[list[dict]] = []

        def fake_chat(messages, tools, **kwargs):
            seen_messages.append(json.loads(json.dumps(messages)))
            if len(seen_messages) == 1:
                bridge._record_usage(
                    {"usage": {"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70}},
                    {"model": "deepseek-reasoner"},
                )
                return {
                    "content": "",
                    "reasoning_content": "先检查表再汇总",
                    "tool_calls": [{"id": "c1", "name": "ping", "arguments": {}, "raw_arguments": "{}"}],
                    "tokens": 70,
                }
            # Final summary turn (tools=[])
            bridge._record_usage(
                {"usage": {"prompt_tokens": 60, "completion_tokens": 15, "total_tokens": 75}},
                {"model": "deepseek-reasoner"},
            )
            return {"content": "已完成检查。", "tool_calls": [], "tokens": 75}

        with patch.object(bridge, "chat_with_tools", side_effect=fake_chat):
            out = bridge.run_tool_loop(
                [{"role": "user", "content": "检查一下"}],
                [{"type": "function", "function": {"name": "ping", "parameters": {"type": "object", "properties": {}}}}],
                lambda name, args: {"ok": True},
                max_rounds=1,
            )
        self.assertEqual(out["content"], "已完成检查。")
        self.assertEqual(out["usage"]["total_tokens"], 145)
        self.assertEqual(len(seen_messages), 2)
        assistant_msg = seen_messages[1][1]
        self.assertEqual(assistant_msg["reasoning_content"], "先检查表再汇总")

    def test_text_only_vision_fallback_strips_images_and_preserves_reported_tokens(self):
        bridge = AIBridge(base_url="https://api.deepseek.com/v1", api_key="sk-test", model="deepseek-chat")
        calls: list[dict] = []

        class _Resp:
            def __init__(self, status_code: int, body: dict):
                self.status_code = status_code
                self._body = body
                self.text = json.dumps(body)

            def json(self):
                return self._body

        def fake_post(self_client, url, headers=None, json=None):
            calls.append(json)
            if len(calls) == 1:
                return _Resp(400, {"error": {"message": "unknown variant `image_url`, expected `text`"}})
            return _Resp(200, {
                "choices": [{"message": {"content": "好的", "tool_calls": []}}],
                "usage": {"prompt_tokens": 40, "completion_tokens": 10, "total_tokens": 50},
            })

        with patch.object(httpx.Client, "post", new=fake_post):
            res = bridge.chat_with_tools(
                [{"role": "user", "content": [{"type": "text", "text": "看页面"}, {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AA"}}]}],
                [],
            )
        self.assertTrue(bridge._vision_unsupported)
        self.assertEqual(res["content"], "好的")
        self.assertEqual(bridge.reported_tokens, 50)
        self.assertEqual(calls[1]["messages"][0]["content"], "看页面")


class TestAgentRecoveryAndTools(unittest.TestCase):
    def setUp(self):
        self._dir = TemporaryDirectory()
        root = Path(self._dir.name)
        self._p1 = patch("app.database.DB_PATH", root / "test.db")
        self._p2 = patch("app.database.SECRET_KEY_PATH", root / "key")
        self._p1.start()
        self._p2.start()
        self.db = Database()
        self._p3 = patch("app.engine.agent_actions.db", self.db)
        self._p3.start()

    def tearDown(self):
        self.db.close_pooled_connections()
        self._p3.stop()
        self._p2.stop()
        self._p1.stop()
        self._dir.cleanup()

    def _make_ctx(self, click_side_effect):
        ctx = MagicMock()
        ctx.run_id = "run_test"
        ctx._stop_checker = lambda: None
        ctx.vars = {}
        ctx.ai._bridge.fast_model = ""
        ctx.ai._bridge.last_call_tokens = 30
        ctx.web._page = MagicMock()
        ctx.web._page.url = "https://example.com"
        ctx.web._page.evaluate.return_value = True
        ctx.web._ensure_page.return_value = ctx.web._page
        ctx.web.click.side_effect = click_side_effect
        ctx.pool = MagicMock()
        return ctx

    def test_pre_action_not_found_recovers_while_post_click_timeout_aborts(self):
        fake_frame = {
            "url": "https://example.com",
            "title": "Example",
            "signature": "sig1",
            "elements": [{"id": 1, "tag": "button", "text": "提交", "selector": "#submit"}],
            "elements_by_id": {1: {"id": 1, "tag": "button", "text": "提交", "selector": "#submit", "selector_candidates": ["#submit"]}},
            "data_url": "",
            "page_text": "示例页面",
        }
        # 1. Pre-action element not found -> recoverable, agent completes on step 2
        ctx1 = self._make_ctx(RuntimeError("未找到匹配元素: #submit"))
        step_calls = {"n": 0}

        def model_recover(messages, tools, **kwargs):
            step_calls["n"] += 1
            if step_calls["n"] == 1:
                return {"tool_calls": [{"id": "1", "name": "web_click", "arguments": {"element_id": 1}, "raw_arguments": '{"element_id": 1}'}], "tokens": 30}
            return {"tool_calls": [{"id": "2", "name": "finish", "arguments": {"success": True, "summary": "已改用替代路径完成"}, "raw_arguments": '{}'}], "tokens": 25}

        ctx1.ai.chat_with_tools.side_effect = model_recover
        with patch("app.core.ai_agent.observe_web_som", return_value=fake_frame):
            res1 = run_bounded_agent(ctx1, goal="点击提交", scope="web", vision_mode="structure_first", use_skill_cache=False)
        self.assertTrue(res1["success"])
        self.assertEqual(res1["steps_used"], 2)

        # 2. Ambiguous post-action timeout -> must abort & mark needs_review
        ctx2 = self._make_ctx(TimeoutError("post-click timeout"))
        ctx2.ai.chat_with_tools.return_value = {
            "tool_calls": [{"id": "1", "name": "web_click", "arguments": {"element_id": 1}, "raw_arguments": '{"element_id": 1}'}], "tokens": 30
        }
        with patch("app.core.ai_agent.observe_web_som", return_value=fake_frame):
            res2 = run_bounded_agent(ctx2, goal="点击提交", scope="web", vision_mode="structure_first", use_skill_cache=False)
        self.assertFalse(res2["success"])
        self.assertTrue(res2.get("needs_review"))

    def test_agent_pool_list_pop_update_tools(self):
        pool = self.db.create_pool(DataPoolCreate(
            name="测试池",
            mode="consume_once",
            fields=[DataFieldCreate(name="标题", field_key="title", field_type="text"),
                    DataFieldCreate(name="状态", field_key="status", field_type="text")],
            initial_items=[{"title": "任务A", "status": "待处理"}],
        ))
        ctx = MagicMock()
        ctx.run_id = "run_test"
        ctx.pool.pop.return_value = {"title": "任务A", "status": "待处理"}
        ctx.pool.update.return_value = {"id": pool["items"][0]["id"], "value": {"title": "任务A", "status": "已完成"}}
        acts = AgentActions(
            ctx, is_web=True, allow_human=False, allow_pool=True,
            reserve_web_action=None, log=lambda m, l="info": None,
        )
        listed = acts.dispatch("pool_list", {}, {})
        self.assertTrue(listed["ok"])
        self.assertIn("测试池", {t["name"] for t in listed["tables"]})
        popped = acts.dispatch("pool_pop", {"table_name": "测试池"}, {})
        self.assertTrue(popped["ok"])
        self.assertEqual(popped["value"]["title"], "任务A")
        updated = acts.dispatch("pool_update", {"table_name": "测试池", "row_id": pool["items"][0]["id"], "cells": {"status": "已完成"}}, {})
        self.assertTrue(updated["ok"])


class TestArchitectPlatformToolsAndPatching(unittest.TestCase):
    def setUp(self):
        self._dir = TemporaryDirectory()
        root = Path(self._dir.name)
        self._p1 = patch("app.database.DB_PATH", root / "test.db")
        self._p2 = patch("app.database.SECRET_KEY_PATH", root / "key")
        self._p1.start()
        self._p2.start()
        self.db = Database()
        self._patches = [
            patch("app.core.ai_tools.db", self.db),
            patch("app.core.mcp_server.db", self.db),
            patch("app.core.diagnostics.db", self.db),
            patch("app.core.ai_tools.schedule_manager", MagicMock(get_next_run_time=MagicMock(return_value="2026-12-22 09:00:00"))),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        self.db.close_pooled_connections()
        self._p2.stop()
        self._p1.stop()
        self._dir.cleanup()

    def test_data_pool_full_crud_and_schema_evolution(self):
        kit = ArchitectToolkit(allow_mutations=True)
        created = kit.execute("create_table", {
            "name": "客户跟进池",
            "mode": "consume_once",
            "fields": [
                {"name": "客户名", "field_key": "customer", "field_type": "text"},
                {"name": "阶段", "field_key": "stage", "field_type": "select", "options": ["待联系", "已联系"]},
            ],
            "initial_rows": [{"customer": "张三", "stage": "待联系"}, {"customer": "李四", "stage": "已联系"}],
        })
        self.assertTrue(created["ok"], created)

        listed = kit.execute("list_tables", {})
        self.assertTrue(listed["ok"])
        tbl = next(t for t in listed["tables"] if t["name"] == "客户跟进池")
        stage_field = next(f for f in tbl["fields"] if f["field_key"] == "stage")
        self.assertEqual(stage_field["options"], ["待联系", "已联系"])

        found = kit.execute("find_table_rows", {"table_name": "客户跟进池", "field_key": "customer", "value": "张三"})
        self.assertTrue(found["ok"] and found["found"])
        row_id = found["rows"][0]["id"]

        upd_row = kit.execute("update_table_row", {
            "table_name": "客户跟进池", "row_id": row_id, "cells": {"stage": "已联系"}, "status": "consumed",
        })
        self.assertTrue(upd_row["ok"], upd_row)
        self.assertEqual(upd_row["row"]["status"], "consumed")

        add_col = kit.execute("update_table_schema", {
            "table_name": "客户跟进池", "action": "add_field", "field_name": "备注", "field_key": "note", "field_type": "text",
        })
        self.assertTrue(add_col["ok"], add_col)

        add_view = kit.execute("update_table_schema", {
            "table_name": "客户跟进池", "action": "create_view", "view_name": "已联系视图",
            "filters": [{"field": "stage", "op": "eq", "value": "已联系"}],
        })
        self.assertTrue(add_view["ok"], add_view)

        reset = kit.execute("manage_table_rows", {"table_name": "客户跟进池", "action": "reset_all"})
        self.assertTrue(reset["ok"])
        self.assertEqual(reset["available_count"], 2)

        del_res = kit.execute("manage_table_rows", {"table_name": "客户跟进池", "action": "delete_rows", "row_ids": [row_id]})
        self.assertTrue(del_res["ok"])
        self.assertEqual(del_res["deleted_count"], 1)

    def test_schedule_full_lifecycle(self):
        wf = self.db.create_workflow(WorkflowCreate(name="每日巡检", steps=[WorkflowStep(type="log_message", name="日志", params={"message": "ok"})]))
        kit = ArchitectToolkit(allow_mutations=True)

        prev = kit.execute("preview_cron", {"cron_expr": "0 9 * * 1-5", "count": 3})
        self.assertTrue(prev["ok"])
        self.assertEqual(len(prev["next_run_times"]), 3)

        # Resolve by exact workflow name!
        planned = kit.execute("plan_schedule", {
            "name": "早报任务",
            "trigger_type": "cron",
            "cron_expr": "0 9 * * *",
            "workflow_id": "每日巡检",
            "variables": {"region": "华东"},
            "enabled": True,
            "create_now": True,
        })
        self.assertTrue(planned["ok"] and planned["created"], planned)
        sch_id = planned["schedule"]["id"]
        self.assertEqual(planned["schedule"]["workflow_id"], wf.id)

        listed = kit.execute("list_schedules", {})
        self.assertEqual(len(listed["schedules"]), 1)
        self.assertEqual(listed["schedules"][0]["variables"], {"region": "华东"})

        updated = kit.execute("update_schedule", {"schedule_id_or_name": "早报任务", "enabled": False, "cron_expr": "30 10 * * *"})
        self.assertTrue(updated["ok"], updated)
        self.assertFalse(updated["schedule"]["enabled"])
        self.assertEqual(updated["schedule"]["cron_expr"], "30 10 * * *")

        occs = kit.execute("get_schedule_occurrences", {"schedule_id_or_name": sch_id})
        self.assertTrue(occs["ok"])

        deleted = kit.execute("delete_schedule", {"schedule_id_or_name": "早报任务"})
        self.assertTrue(deleted["ok"])
        self.assertEqual(len(self.db.list_schedules()), 0)

    def test_patch_workflow_steps_preserves_metadata_and_works_with_truncated_context(self):
        wf = self.db.create_workflow(WorkflowCreate(
            name="长流程测试",
            variables={"target_url": "https://example.com"},
            steps=[
                WorkflowStep(id="st_conn", type="web_connect", name="连接浏览器", thumbnail="thumb_a.png", breakpoint=True,
                             params={"mode": "cdp", "cdp_url": "http://127.0.0.1:9222"}),
                WorkflowStep(id="st_goto", type="web_goto", name="打开页面", params={"url": "{{target_url}}"}),
                WorkflowStep(id="st_click", type="web_click", name="点击按钮", params={"selector": "#old-btn"}),
            ],
        ))
        kit = ArchitectToolkit(allow_mutations=True, has_bound_workflow=True, existing_workflow_id=wf.id, allow_replace=False)
        detail = kit.execute("get_workflow_detail", {"workflow_id_or_name": wf.id})
        self.assertTrue(detail["ok"])
        self.assertEqual([s["id"] for s in detail["workflow"]["step_index"]], ["st_conn", "st_goto", "st_click"])
        self.assertIn("diagnosis", detail["workflow"])

        patched = kit.execute("patch_workflow_steps", {
            "operations": [
                {"op": "update_params", "step_id": "st_click", "params": {"selector": "button[data-testid='go']", "selector_candidates": ["button:has-text('提交')"]}},
                {"op": "rename", "step_id": "st_click", "name": "点击提交按钮"},
                {"op": "set_error_policy", "step_id": "st_click", "retry_count": 2, "on_error": "continue"},
                {"op": "insert_after", "step_id": "st_click", "python_code": "# 记录完成\nctx.log('提交成功')"},
            ],
            "variables": {"keyword": "默认关键词"},
        })
        self.assertTrue(patched["ok"], patched)
        steps = kit.compiled_workflow["steps"]
        self.assertEqual(len(steps), 4)
        self.assertEqual(steps[0].id, "st_conn")
        self.assertEqual(steps[0].thumbnail, "thumb_a.png")
        self.assertTrue(steps[0].breakpoint)
        self.assertEqual(steps[2].name, "点击提交按钮")
        self.assertEqual(steps[2].retry_count, 2)
        self.assertEqual(steps[2].on_error, "continue")
        self.assertEqual(kit.compiled_workflow["variables"]["target_url"], "https://example.com")
        self.assertEqual(kit.compiled_workflow["variables"]["keyword"], "默认关键词")

    def test_compile_audit_warns_opaque_python_script_brittle_selector_and_bad_pool_key(self):
        self.db.create_pool(DataPoolCreate(
            name="词库表",
            mode="cycle",
            fields=[DataFieldCreate(name="关键词", field_key="keyword", field_type="text")],
        ))
        kit = ArchitectToolkit(allow_mutations=True)
        # 1. Pool field mismatch + brittle CSS-in-JS selector + missing web_connect
        bad_pool = kit.execute("compile_workflow_script", {
            "name": "字段与脆弱选择器检测",
            "python_code": (
                "for row in ctx.iter_pool('词库表', max_items=10):\n"
                "    ctx.web.input_text('.css-9ab12cd', '{{row.wrong_key}}')\n"
            ),
        })
        self.assertTrue(bad_pool["ok"], bad_pool)
        warns1 = "\n".join(bad_pool.get("architecture_warnings") or [])
        self.assertIn("wrong_key", warns1)
        self.assertIn("keyword", warns1)
        self.assertIn("哈希类名", warns1)
        self.assertIn("ctx.web.connect", warns1)

        # 2. Opaque python_script collapse caused by f-string inside ctx.* call
        bad_fstr = kit.execute("compile_workflow_script", {
            "name": "退化脚本检测",
            "python_code": (
                "ctx.web.connect(mode='cdp')\n"
                "kw = 'test'\n"
                "ctx.web.click(f'button#{kw}')\n"
            ),
        })
        self.assertTrue(bad_fstr["ok"], bad_fstr)
        warns2 = "\n".join(bad_fstr.get("architecture_warnings") or [])
        self.assertIn("python_script", warns2)

    def test_draft_mode_blocks_all_new_mutating_tools_and_allows_read_only(self):
        kit = ArchitectToolkit(draft_mode=True)
        names = {t["function"]["name"] for t in kit.tools}
        for blocked in (
            "update_table_row", "update_table_schema", "manage_table_rows",
            "update_schedule", "delete_schedule", "launch_browser_cdp", "patch_workflow_steps",
        ):
            self.assertNotIn(blocked, names)
            self.assertFalse(kit.execute(blocked, {})["ok"])
        for allowed in ("find_table_rows", "preview_cron", "verify_web_selector", "list_desktop_windows", "diagnose_workflow"):
            self.assertIn(allowed, names)

    def test_mcp_server_read_only_and_new_tools(self):
        ro = RunfoldMCPServer(read_only=True)
        ro_names = {t["name"] for t in ro.list_tools()}
        self.assertIn("runfold_list_schedules", ro_names)
        self.assertIn("runfold_inspect_live_page", ro_names)
        self.assertIn("runfold_verify_web_selector", ro_names)
        self.assertIn("runfold_diagnose_workflow", ro_names)
        for mut in ("runfold_create_table", "runfold_create_schedule", "runfold_update_schedule"):
            self.assertNotIn(mut, ro_names)
            _, is_err = ro.call_tool(mut, {})
            self.assertTrue(is_err)

    def test_run_architect_and_generate_tables_return_usage_and_metadata(self):
        def fake_loop(messages, tools, dispatch, **kwargs):
            r = dispatch("compile_workflow_script", {
                "name": "可复用采集",
                "description": "参数化采集示例",
                "python_code": "ctx.web.connect(mode='cdp')\nctx.web.goto('{{target_url}}')\nctx.log('{{keyword}}')",
                "variables": {"target_url": "https://example.com", "keyword": "AI"},
                "inputs": [{"key": "keyword", "type": "string", "required": True, "desc": "搜索词"}],
                "outputs": [{"key": "result_count", "desc": "采集条数"}],
            })
            self.assertTrue(r["ok"], r)
            return {
                "content": "已生成参数化流程。",
                "tool_trace": [],
                "usage": {
                    "prompt_tokens": 500, "completion_tokens": 180, "total_tokens": 680,
                    "cache_read_tokens": 200, "cache_creation_tokens": 0, "reasoning_tokens": 0,
                    "calls": 2, "exact": True, "estimated": False, "models": ["deepseek-chat"], "by_model": {},
                },
            }

        res = run_architect("帮我做个采集流程", tool_loop_fn=fake_loop)
        self.assertEqual(res["usage"]["total_tokens"], 680)
        self.assertEqual(res["workflow"]["variables"], {"target_url": "https://example.com", "keyword": "AI"})
        self.assertEqual(res["workflow"]["inputs"][0]["key"], "keyword")
        self.assertEqual(res["workflow"]["outputs"][0]["key"], "result_count")

        tbl_res = generate_tables_with_ai(
            "建个表",
            tool_loop_fn=lambda m, t, d, **k: {"content": "已建表", "usage": res["usage"]},
        )
        self.assertEqual(tbl_res["usage"]["total_tokens"], 680)


if __name__ == "__main__":
    unittest.main()
