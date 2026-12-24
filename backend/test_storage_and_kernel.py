"""Unit tests for Wave 1 & Wave 2: modular storage, EventBus, StepRegistry, Telemetry, and SkillCache."""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.core.ai_agent import run_bounded_agent
from app.core.runner import ActiveRunHandle, WorkflowRunner
from app.database import db
from app.engine.event_bus import EventBus
from app.engine.step_registry import step_registry
from app.models import DataFieldCreate, DataPoolCreate, WorkflowCreate, WorkflowSettings, WorkflowStep


class StorageAndKernelTests(unittest.TestCase):
    def test_event_bus_topic_subscriptions(self):
        bus = EventBus()
        seen = []
        bus.subscribe("step_", lambda evt, data: seen.append((evt, data["id"])))
        bus.emit("step_started", {"id": 1})
        bus.emit("pool_updated", {"id": 2})
        bus.emit("step_finished", {"id": 3})
        self.assertEqual(seen, [("step_started", 1), ("step_finished", 3)])

    def test_step_registry_registers_ai_and_pool_handlers(self):
        registered = step_registry.registered_types()
        for expected in ("ai_ask", "ai_vision", "ai_agent", "pool_pop", "pool_push", "pool_update", "pool_find"):
            self.assertIn(expected, registered)

    def test_pool_list_uses_batch_aggregation_accurately(self):
        p1 = db.create_pool(DataPoolCreate(
            name="批量统计测试表A",
            mode="consume_once",
            fields=[DataFieldCreate(name="名称", field_key="name", field_type="text")],
            initial_items=[{"name": "a1"}, {"name": "a2"}],
        ))
        db.pop_pool_item(p1["id"], run_id="r_test")
        pools = {p["id"]: p for p in db.list_pools()}
        self.assertEqual(pools[p1["id"]]["total_count"], 2)
        self.assertEqual(pools[p1["id"]]["available_count"], 1)
        self.assertEqual(pools[p1["id"]]["consumed_count"], 1)
        self.assertEqual(len(pools[p1["id"]]["fields"]), 1)

    def test_step_telemetry_and_metrics_endpoints(self):
        from main import app

        wf = db.create_workflow(WorkflowCreate(
            name="量化测试流程",
            steps=[
                WorkflowStep(id="s_var", name="设置变量", type="set_var", params={"key": "k", "value": "v"}),
                WorkflowStep(id="s_log", name="打印日志", type="log_message", params={"message": "{{k}}", "level": "info"}),
            ],
        ))
        run_id = db.create_run(wf.id, wf.name, "manual", 2, {})
        handle = ActiveRunHandle(run_id, wf.id, wf.name)
        ctx = SimpleNamespace(
            vars={},
            secrets={},
            web=SimpleNamespace(check_access=lambda **kw: None),
            sleep=lambda s: None,
        )
        runner = WorkflowRunner()
        runner._run_steps_list(wf.steps, ctx, WorkflowSettings(default_delay_ms=0), handle, lambda *a, **kw: None, workflow_id=wf.id)

        client = TestClient(app)
        rm = client.get(f"/api/runs/{run_id}/metrics")
        self.assertEqual(rm.status_code, 200)
        self.assertEqual(len(rm.json()["steps"]), 2)

        wm = client.get(f"/api/workflows/{wf.id}/metrics")
        self.assertEqual(wm.status_code, 200)
        body = wm.json()
        self.assertEqual(body["sample_count"], 2)
        self.assertEqual(body["overall_success_rate"], 100.0)
        self.assertEqual(len(body["steps"]), 2)

    def test_skill_cache_learns_parameterized_actions_and_replays_zero_tokens(self):
        fake_page = MagicMock()
        fake_page.url = "https://www.douyin.com/search"
        fake_page.evaluate.return_value = True
        fake_web = MagicMock()
        fake_web._page = fake_page
        fake_web._ensure_page.return_value = fake_page
        fake_ai = MagicMock()
        fake_ai.chat_with_tools.side_effect = [
            {
                "content": "",
                "usage": {"total_tokens": 350},
                "tool_calls": [{"id": "t1", "name": "web_input", "arguments": {"element_id": 1, "text": "二手思域", "press_enter": True}}],
            },
            {
                "content": "",
                "usage": {"total_tokens": 250},
                "tool_calls": [{"id": "t2", "name": "web_click", "arguments": {"element_id": 2}}],
            },
            {
                "content": "",
                "usage": {"total_tokens": 120},
                "tool_calls": [{"id": "t3", "name": "finish", "arguments": {"success": True, "summary": "已筛选"}}],
            },
        ]

        ctx1 = SimpleNamespace(
            vars={"row": {"car_model": "二手思域"}},
            web=fake_web,
            ai=fake_ai,
            approval=MagicMock(),
            mouse=MagicMock(),
            input=MagicMock(),
            keyboard=MagicMock(),
            sleep=lambda s: None,
            _stop_checker=lambda: None,
        )
        raw_goal = "搜索 {{row.car_model}} 并点筛选"
        obs1 = {
            "url": "https://www.douyin.com/search",
            "title": "抖音搜索",
            "elements": [
                {"id": 1, "tag": "input", "type": "search", "selector_hint": "input[placeholder=\"搜索\"]"},
                {"id": 2, "tag": "button", "text": "筛选", "selector_hint": "button:has-text(\"筛选\")"},
            ],
            "signature": "s1",
            "data_url": "data:image/jpeg;base64,AA==",
        }
        frames = [obs1, {**obs1, "signature": "s2"}, {**obs1, "signature": "s3", "title": "筛选结果"}]
        with patch("app.core.ai_agent.observe_web_som", side_effect=frames):
            r1 = run_bounded_agent(
                ctx1,
                goal="搜索 二手思域 并点筛选",
                raw_goal=raw_goal,
                scope="web",
                max_steps=6,
                use_skill_cache=True,
            )
        self.assertTrue(r1["success"])
        self.assertFalse(r1["cache_hit"])
        self.assertEqual(r1["tokens_used"], 720)

        # Second iteration with a DIFFERENT car_model should replay cached selectors with ZERO AI calls!
        fake_web.reset_mock()
        fake_ai.reset_mock()
        ctx2 = SimpleNamespace(
            vars={"row": {"car_model": "二手雅阁"}},
            web=fake_web,
            ai=fake_ai,
            approval=MagicMock(),
            mouse=MagicMock(),
            input=MagicMock(),
            keyboard=MagicMock(),
            sleep=lambda s: None,
            _stop_checker=lambda: None,
        )
        with patch("app.core.ai_agent.observe_web_som", side_effect=frames) as observe:
            r2 = run_bounded_agent(
                ctx2,
                goal="搜索 二手雅阁 并点筛选",
                raw_goal=raw_goal,
                scope="web",
                max_steps=6,
                use_skill_cache=True,
            )
        self.assertTrue(all(not c.kwargs["include_screenshot"] for c in observe.call_args_list))
        self.assertTrue(r2["success"])
        self.assertTrue(r2["cache_hit"])
        self.assertEqual(r2["tokens_used"], 0)
        fake_ai.chat_with_tools.assert_not_called()
        fake_web.input_text.assert_called_once()
        self.assertEqual(fake_web.input_text.call_args.args[1], "二手雅阁")
        fake_web.click.assert_called_once_with('[data-af-som="2"]', timeout_ms=6000)


class RehearsalAndVoiceTests(unittest.TestCase):
    def test_clean_recorded_steps_merges_waits_and_dedupes_window_activate(self):
        from app.core.ai_abstractor import clean_recorded_steps

        raw = [
            WorkflowStep(id="w1", name="微等待", type="wait", params={"ms": 60}),
            WorkflowStep(id="a1", name="激活窗口", type="window_activate", params={"title_pattern": "抖音"}),
            WorkflowStep(id="a2", name="重复激活", type="window_activate", params={"title_pattern": "抖音"}),
            WorkflowStep(id="w2", name="等200ms", type="wait", params={"ms": 200}),
            WorkflowStep(id="w3", name="等350ms", type="wait", params={"ms": 350}),
            WorkflowStep(id="w4", name="智能等", type="wait", params={"ms": 500, "smart_wait": True}),
            WorkflowStep(
                id="grp",
                name="组合",
                type="loop",
                params={"loop_mode": "times", "times": 1},
                children=[
                    WorkflowStep(id="cw1", name="微等", type="wait", params={"ms": 50}),
                    WorkflowStep(id="cw2", name="等300ms", type="wait", params={"ms": 300}),
                ],
            ),
        ]
        cleaned = clean_recorded_steps(raw)
        self.assertEqual([s.id for s in cleaned], ["a1", "w2", "w4", "grp"])
        self.assertEqual(cleaned[1].params["ms"], 550)
        self.assertEqual([s.id for s in cleaned[3].children], ["cw2"])

    def test_abstract_workflow_and_endpoint_compile_with_mock_tool_loop(self):
        from main import app
        from app.core.ai_abstractor import abstract_workflow_with_ai

        raw = [
            WorkflowStep(id="w0", name="微等待", type="wait", params={"ms": 40}),
            WorkflowStep(id="log1", name="记日志", type="log_message", params={"message": "思域"}),
        ]

        def fake_tool_loop(_messages, _tools, exec_fn, **_kw):
            r_tbl = exec_fn("create_table", {
                "name": "演练线索表",
                "mode": "consume_once",
                "fields": [{"name": "关键词", "field_key": "kw", "field_type": "text"}],
                "rows": [{"kw": "思域"}],
            })
            self.assertTrue(r_tbl["ok"])
            r_cmp = exec_fn("compile_workflow_script", {
                "name": "演练抽象流程",
                "apply_mode": "replace_current",
                "python_code": (
                    "for row in ctx.iter_pool('演练线索表', max_items=10):\n"
                    "    ctx.log('{{row.kw}}')\n"
                ),
            })
            self.assertTrue(r_cmp["ok"])
            return {"content": "已提取关键字入表并参数化", "tool_calls": []}

        res = abstract_workflow_with_ai(raw, workflow_name="录制脚本", tool_loop_fn=fake_tool_loop)
        self.assertEqual(res["original_count"], 2)
        self.assertEqual(res["cleaned_count"], 1)
        self.assertIsNotNone(res["workflow"])
        self.assertEqual(res["workflow"]["apply_mode"], "replace_current")
        self.assertEqual(len(res["artifacts"]["created_tables"]), 1)

        with patch("app.api.workflows.abstract_workflow_with_ai", return_value=res):
            client = TestClient(app)
            resp = client.post("/api/workflows/abstract", json={
                "workflow_name": "录制脚本",
                "steps": [s.model_dump() for s in raw],
                "hint": "参数化关键词",
            })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["cleaned_count"], 1)

    def test_architect_toolkit_rehearsal_dry_run_clamping_and_reports(self):
        from app.core.ai_tools import ArchitectToolkit

        wf = db.create_workflow(WorkflowCreate(
            name="批量外呼演练",
            steps=[
                WorkflowStep(
                    id="lp1",
                    name="大循环",
                    type="loop_list",
                    params={"pool_id": "p_x", "max_items": 500},
                    children=[
                        WorkflowStep(id="lp2", name="内循环", type="loop", params={"loop_mode": "times", "times": 20}),
                    ],
                )
            ],
        ))
        run_id = db.create_run(wf.id, wf.name, "manual", 1, {})
        db.add_run_log(run_id, "info", "测试运行日志", step_id="lp1", step_name="大循环")
        db.record_step_metric(
            run_id=run_id,
            workflow_id=wf.id,
            step_id="lp1",
            step_name="大循环",
            step_type="loop_list",
            status="success",
            duration_ms=120,
        )

        kit_ro = ArchitectToolkit(allow_mutations=False)
        self.assertFalse(kit_ro.execute("start_recording", {})["ok"])

        kit = ArchitectToolkit(allow_mutations=True)
        with patch("app.core.runner.runner.start_workflow_async") as start:
            self.assertTrue(kit_ro.execute("run_workflow_dry_run", {"workflow_id": wf.id})["ok"])
            dry_res = kit.execute("run_workflow_dry_run", {"workflow_id": wf.id, "max_items": 99})
            start.assert_not_called()
        self.assertTrue(dry_res["ok"])
        self.assertEqual(dry_res["clamped_max_items"], 3)
        self.assertEqual(dry_res["mode"], "static_preview")
        self.assertFalse(dry_res["executed"])
        self.assertIsNone(dry_res["run_id"])
        self.assertEqual([item["preview_limit"] for item in dry_res["loops"]], [3, 3])
        self.assertEqual([item["runtime_limit"] for item in dry_res["loops"]], [500, 20])
        # Saved DB workflow must remain untouched at 500
        self.assertEqual(db.get_workflow(wf.id).steps[0].params["max_items"], 500)

        rep = kit.execute("get_run_report", {"run_id": run_id})
        self.assertTrue(rep["ok"])
        self.assertEqual(len(rep["step_metrics"]), 1)
        self.assertEqual(rep["recent_logs"][0]["msg"], "测试运行日志")

        ana = kit.execute("analyze_workflow_metrics", {"workflow_id": wf.id})
        self.assertTrue(ana["ok"])
        self.assertEqual(ana["sample_count"], 1)

        class FakeRecorder:
            def __init__(self):
                self.is_recording = False

            def start(self, **kw):
                self.is_recording = True
                return {"recording": True, **kw}

            def stop(self):
                self.is_recording = False
                return {"steps": [{"id": "rs1", "name": "输入", "type": "type_text", "params": {"text": "hi"}}]}

        fake_rec = FakeRecorder()
        # An explicit recording request receives a separate toolkit from a rehearsal.
        kit = ArchitectToolkit(allow_mutations=True)
        fake_tb = SimpleNamespace(open_recorder_pill=lambda *a, **kw: None, close_recorder_pill=lambda: None)
        with (
            patch("app.core.recorder.recorder", fake_rec),
            patch("app.core.overlay_tools.toolbox_manager", fake_tb),
            patch("app.core.window_engine.list_windows", return_value=[{"hwnd": 1, "title": "Chrome"}]),
        ):
            r_start = kit.execute("start_recording", {"target_workflow_id": wf.id})
            self.assertTrue(r_start["ok"])
            r_stop = kit.execute("stop_recording", {})
            self.assertTrue(r_stop["ok"])
            self.assertEqual(r_stop["step_count"], 1)

    def test_voice_transcription_bridge_and_endpoint(self):
        from main import app
        from app.core.ai_bridge import AIBridge, MissingModelConfig

        bridge = AIBridge(
            base_url="https://api.example.com/v1",
            api_key="sk-test",
            model="gpt-4o",
        )
        fake_resp = SimpleNamespace(status_code=200, json=lambda: {"text": "每天九点自动在抖音搜二手思域"}, text="ok")
        fake_http = MagicMock()
        fake_http.__enter__.return_value = fake_http
        fake_http.post.return_value = fake_resp
        with patch("app.core.ai_bridge.httpx.Client", return_value=fake_http):
            txt = bridge.transcribe_audio(b"RIFF....", filename="voice.webm")
        self.assertEqual(txt, "每天九点自动在抖音搜二手思域")
        self.assertTrue(fake_http.post.call_args.args[0].endswith("/audio/transcriptions"))

        client = TestClient(app)
        with patch("app.api.workflows.AIBridge.transcribe_audio", return_value="打开抖音并检索车型"):
            resp = client.post("/api/workflows/transcribe", files={"file": ("voice.webm", b"abc", "audio/webm")})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["text"], "打开抖音并检索车型")

        with patch("app.api.workflows.AIBridge.transcribe_audio", side_effect=MissingModelConfig("missing")):
            resp409 = client.post("/api/workflows/transcribe", files={"file": ("voice.webm", b"abc", "audio/webm")})
        self.assertEqual(resp409.status_code, 409)


class Wave4AndHardeningTests(unittest.TestCase):
    def test_tools_api_split_routers_and_facade_exports(self):
        from fastapi.testclient import TestClient
        from main import app
        from app.api import tools

        for attr in ("recorder_status", "pick_screen_point", "mobile_info", "env_check", "tunnel_manager", "relay_client"):
            self.assertTrue(hasattr(tools, attr), f"Missing facade export: {attr}")

        client = TestClient(app)
        with (
            patch("app.api.inspector.list_windows", return_value=[]),
            patch("app.core.env_check.check_system_environment", return_value={"ok": True}),
            patch("app.core.env_check.get_autostart_enabled", return_value=False),
        ):
            for path in (
                "/api/tools/recorder/status",
                "/api/tools/widget-state",
                "/api/tools/windows",
                "/api/tools/relay/status",
                "/api/tools/tunnel/status",
                "/api/tools/env-check",
                "/api/tools/autostart",
            ):
                resp = client.get(path)
                self.assertEqual(resp.status_code, 200, f"{path} failed: {resp.text}")

    def test_architect_toolkit_readonly_blocks_all_mutations(self):
        from app.core.ai_tools import ArchitectToolkit

        kit = ArchitectToolkit(allow_mutations=False)
        before_pools = len(db.list_pools())
        before_wfs = len(db.list_workflows())

        for tool_name, payload in (
            ("create_table", {"name": "禁止建表", "mode": "consume_once", "fields": [{"name": "a", "field_key": "a", "field_type": "text"}]}),
            ("append_table_rows", {"pool_name_or_id": "missing", "rows": [{"a": "1"}]}),
            ("create_subworkflow", {"name": "禁止子流程", "python_code": "ctx.log('x')"}),
            ("create_schedule", {"name": "禁止定时", "workflow_id": "wf_x", "trigger_type": "interval", "interval_seconds": 60}),
            ("start_recording", {}),
            ("stop_recording", {}),
            ("run_workflow_dry_run", {"workflow_id": "wf_x"}),
        ):
            res = kit.execute(tool_name, payload)
            self.assertFalse(res.get("ok"), f"{tool_name} should fail in readonly mode")

        self.assertEqual(len(db.list_pools()), before_pools)
        self.assertEqual(len(db.list_workflows()), before_wfs)

    def test_sqlite_pool_concurrent_metric_writes_and_reads(self):
        import concurrent.futures

        wf = db.create_workflow(WorkflowCreate(
            name="并发压力测试",
            steps=[WorkflowStep(id="s1", name="日志", type="log_message", params={"message": "ok"})],
        ))
        run_id = db.create_run(wf.id, wf.name, "manual", 1, {})

        def worker(idx: int):
            db.record_step_metric(
                run_id=run_id,
                workflow_id=wf.id,
                step_id=f"s_{idx % 3}",
                step_name="步骤",
                step_type="log_message",
                status="success",
                duration_ms=10 + idx,
            )
            _ = db.list_workflows()
            _ = db.list_pools()
            return idx

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
            results = list(ex.map(worker, range(24)))
        self.assertEqual(len(results), 24)
        summary = db.get_workflow_metrics_summary(wf.id)
        self.assertEqual(summary["sample_count"], 24)


class Wave6OptimizationTests(unittest.TestCase):
    def test_audio_devices_and_multimodal_transcribe_fallback(self):
        from main import app
        from app.core.ai_bridge import AIBridge

        client = TestClient(app)
        dev_resp = client.get("/api/tools/audio/devices")
        self.assertEqual(dev_resp.status_code, 200)
        self.assertIn("devices", dev_resp.json())

        bridge = AIBridge(base_url="https://api.example.com/v1", api_key="sk-test", model="gemini-2.5-flash")
        whisper_404 = SimpleNamespace(status_code=404, text="not implemented", json=lambda: {})
        chat_200 = SimpleNamespace(
            status_code=200,
            text="ok",
            json=lambda: {"choices": [{"message": {"content": "打开抖音并私信最新车主"}}]},
        )
        fake_http = MagicMock()
        fake_http.__enter__.return_value = fake_http
        fake_http.post.side_effect = [whisper_404, chat_200]
        with patch("app.core.ai_bridge.httpx.Client", return_value=fake_http):
            txt = bridge.transcribe_audio(b"WEBM....", filename="voice.webm", mime_type="audio/webm")
        self.assertEqual(txt, "打开抖音并私信最新车主")
        self.assertTrue(fake_http.post.call_args_list[1].args[0].endswith("/chat/completions"))

    def test_skill_cache_scroll_key_embedded_template_and_crud(self):
        from main import app

        fake_page = MagicMock()
        fake_page.url = "https://www.douyin.com/search"
        fake_page.evaluate.return_value = True
        fake_web = MagicMock()
        fake_web._page = fake_page
        fake_web._ensure_page.return_value = fake_page
        fake_ai = MagicMock()
        fake_ai.chat_with_tools.side_effect = [
            {"content": "", "usage": {"total_tokens": 180}, "tool_calls": [{"id": "a1", "name": "web_input", "arguments": {"element_id": 1, "text": "最新 二手思域", "press_enter": False}}]},
            {"content": "", "usage": {"total_tokens": 90}, "tool_calls": [{"id": "a2", "name": "web_press_key", "arguments": {"key": "Enter"}}]},
            {"content": "", "usage": {"total_tokens": 90}, "tool_calls": [{"id": "a3", "name": "web_scroll", "arguments": {"direction": "down", "amount": 600}}]},
            {"content": "", "usage": {"total_tokens": 60}, "tool_calls": [{"id": "a4", "name": "finish", "arguments": {"success": True, "summary": "done"}}]},
        ]
        raw_goal = "检索 最新 {{row.car_model}} 车源并翻页"
        obs1 = {
            "url": "https://www.douyin.com/search",
            "title": "Douyin",
            "elements": [{"id": 1, "tag": "input", "selector_hint": "input.search", "type": "search"}],
            "signature": "obs1",
            "data_url": "data:image/jpeg;base64,AA==",
        }
        ctx1 = SimpleNamespace(
            vars={"row": {"car_model": "二手思域"}},
            web=fake_web,
            ai=fake_ai,
            approval=MagicMock(),
            mouse=MagicMock(),
            input=MagicMock(),
            keyboard=MagicMock(),
            sleep=lambda s: None,
            _stop_checker=lambda: None,
        )
        frames = [
            obs1,
            {**obs1, "signature": "obs2", "elements": [{**obs1["elements"][0], "focused": True}]},
            {**obs1, "signature": "obs3"},
            {**obs1, "signature": "obs4", "scrollY": 600},
        ]
        with patch("app.core.ai_agent.observe_web_som", side_effect=frames):
            r1 = run_bounded_agent(ctx1, goal="检索 最新 二手思域 车源并翻页", raw_goal=raw_goal, scope="web", max_steps=6, use_skill_cache=True)
        self.assertTrue(r1["success"])

        fake_web.reset_mock()
        fake_page.reset_mock()
        fake_ai.reset_mock()
        ctx2 = SimpleNamespace(
            vars={"row": {"car_model": "二手宝马"}},
            web=fake_web,
            ai=fake_ai,
            approval=MagicMock(),
            mouse=MagicMock(),
            input=MagicMock(),
            keyboard=MagicMock(),
            sleep=lambda s: None,
            _stop_checker=lambda: None,
        )
        with patch("app.core.ai_agent.observe_web_som", side_effect=frames):
            r2 = run_bounded_agent(ctx2, goal="检索 最新 二手宝马 车源并翻页", raw_goal=raw_goal, scope="web", max_steps=6, use_skill_cache=True)
        self.assertTrue(r2["cache_hit"])
        fake_ai.chat_with_tools.assert_not_called()
        self.assertEqual(fake_web.input_text.call_args.args[1], "最新 二手宝马")
        fake_page.keyboard.press.assert_called_once_with("Enter")
        fake_web.scroll.assert_called_once_with(delta_y=600)

        client = TestClient(app)
        sk_list = client.get("/api/tools/skills").json()["skills"]
        self.assertTrue(len(sk_list) >= 1)
        sk_id = sk_list[0]["id"]
        self.assertTrue(client.delete(f"/api/tools/skills/{sk_id}").json()["deleted"])

    def test_optimizer_diagnosis_rewrite_and_retention_pruning(self):
        from main import app
        from app.core.ai_optimizer import build_quantitative_diagnosis, optimize_workflow_with_metrics

        wf = db.create_workflow(WorkflowCreate(
            name="待优化流程",
            steps=[
                WorkflowStep(id="st_bad", name="脆弱点击", type="mouse_click", params={"x": 100, "y": 200}),
                WorkflowStep(id="st_wait", name="长等待", type="wait", params={"ms": 3000, "smart_wait": False}),
            ],
        ))
        for _ in range(3):
            r_id = db.create_run(wf.id, wf.name, "manual", 2, {})
            db.add_run_log(r_id, "info", "测试日志")
            db.record_step_metric(run_id=r_id, workflow_id=wf.id, step_id="st_bad", step_name="脆弱点击", step_type="mouse_click", status="failed", duration_ms=6500, retry_count=2)
            db.update_run(r_id, status="failed")

        rep = build_quantitative_diagnosis(wf.id, wf.steps)
        self.assertLess(rep["health_score"], 90)
        self.assertTrue(any(b["step_id"] == "st_bad" for b in rep["bottlenecks"]))
        self.assertTrue(any(b["step_id"] == "st_wait" for b in rep["bottlenecks"]))

        def fake_loop(_msgs, _tools, exec_fn, **_kw):
            r = exec_fn("compile_workflow_script", {"name": "优化版", "apply_mode": "replace_current", "python_code": "ctx.log('optimized')\n"})
            self.assertTrue(r["ok"])
            return {"content": "已消除固定等待并加固点击", "tool_calls": []}

        opt = optimize_workflow_with_metrics(
            workflow_id=wf.id,
            workflow_name=wf.name,
            steps=wf.steps,
            allow_ai_rewrite=True,
            tool_loop_fn=fake_loop,
        )
        self.assertIsNotNone(opt["workflow"])
        client = TestClient(app)
        resp = client.post(f"/api/workflows/{wf.id}/optimize", json={"allow_ai_rewrite": False})
        self.assertEqual(resp.status_code, 200)
        self.assertLess(resp.json()["health_score"], 90)

        # Web handlers registered cleanly in step_registry
        for wt in ("web_connect", "web_goto", "web_click", "web_input", "web_wait", "web_extract", "web_select", "web_eval_js", "web_switch_tab", "web_scroll"):
            self.assertIn(wt, step_registry.registered_types())

        # Retention pruning keeps newest finished runs and metrics cleanly
        for i in range(25):
            rid = db.create_run(wf.id, wf.name, "manual", 1, {})
            db.update_run(rid, status="completed")
        pruned_runs = db.prune_old_runs(max_runs=20)
        self.assertGreaterEqual(pruned_runs, 5)
        self.assertLessEqual(len(db.list_runs(limit=200)), 25)

    def test_lan_pin_guard_protects_remote_ai_and_recorder_routes(self):
        from fastapi.testclient import TestClient
        from main import app

        client = TestClient(app)
        orig_cfg = db.get_global_config()
        try:
            db.save_global_config(orig_cfg.model_copy(update={"mobile_pin": ""}))
            remote_hdr = {"x-forwarded-for": "203.0.113.5"}
            for method, path, kwargs in (
                ("POST", "/api/workflows/architect", {"json": {"prompt": "hi"}}),
                ("POST", "/api/workflows/abstract", {"json": {"steps": []}}),
                ("POST", "/api/workflows/transcribe", {"files": {"file": ("v.webm", b"x", "audio/webm")}}),
                ("POST", "/api/workflows/wf_none/optimize", {"json": {"allow_ai_rewrite": False}}),
                ("GET", "/api/tools/recorder/status", {}),
                ("DELETE", "/api/tools/skills/skc_missing", {}),
            ):
                res = client.request(method, path, headers=remote_hdr, **kwargs)
                self.assertEqual(res.status_code, 403, f"Expected 403 for {method} {path}: {res.text}")

            db.save_global_config(orig_cfg.model_copy(update={"mobile_pin": "998877"}))
            res_bad = client.get("/api/tools/recorder/status", headers=remote_hdr)
            self.assertEqual(res_bad.status_code, 401)
            res_ok = client.get("/api/tools/recorder/status", headers={**remote_hdr, "X-AutoForge-Pin": "998877"})
            self.assertEqual(res_ok.status_code, 200)
        finally:
            db.save_global_config(orig_cfg)

    def test_local_api_rejects_cross_site_browser_requests_and_default_denies_lan(self):
        from fastapi import FastAPI, WebSocketDisconnect
        from main import app, ws_events

        with TestClient(app, base_url="http://127.0.0.1:18765", client=("127.0.0.1", 50000)) as local:
            evil = local.get(
                "/api/workflows",
                headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
            )
            self.assertEqual(evil.status_code, 403)
            self.assertIsNone(evil.headers.get("access-control-allow-origin"))
            self.assertEqual(
                local.get("/api/workflows", headers={"Sec-Fetch-Site": "same-site"}).status_code,
                403,
            )
            same = local.get(
                "/api/workflows",
                headers={"Origin": "http://127.0.0.1:18765", "Sec-Fetch-Site": "same-origin"},
            )
            self.assertEqual(same.status_code, 200)
            self.assertEqual(same.headers.get("access-control-allow-origin"), "http://127.0.0.1:18765")

        ws_app = FastAPI()
        ws_app.websocket("/ws/events")(ws_events)
        with TestClient(ws_app, base_url="http://127.0.0.1:18765") as ws_client:
            with self.assertRaises(WebSocketDisconnect) as closed:
                with ws_client.websocket_connect("/ws/events", headers={"Origin": "https://evil.example"}):
                    pass
            self.assertEqual(closed.exception.code, 4403)

        orig_cfg = db.get_global_config()
        try:
            db.save_global_config(orig_cfg.model_copy(update={"mobile_pin": ""}))
            with TestClient(app, client=("192.168.1.50", 51000)) as lan:
                self.assertEqual(lan.get("/api/workflows").status_code, 403)
                self.assertEqual(lan.get("/api/health").status_code, 200)
        finally:
            db.save_global_config(orig_cfg)


class UpdaterSecurityTests(unittest.TestCase):
    def test_install_requires_valid_sha256(self):
        from app.core.updater import DesktopUpdater

        updater = DesktopUpdater()
        for bad in ("", "abc", "z" * 64):
            with self.assertRaises(ValueError):
                updater.start_download_and_install(
                    "https://example.com/Runfold-Setup.exe", "Runfold-Setup.exe", bad
                )
        self.assertIsNone(updater._dl_thread)

    def test_github_api_extracts_asset_sha256_digest(self):
        from app.core.updater import DesktopUpdater

        digest = "sha256:" + "a" * 64
        response = MagicMock(status_code=200)
        response.json.return_value = [{
            "draft": False,
            "prerelease": False,
            "tag_name": "desktop-v2.26.0",
            "html_url": "https://github.com/runfold/runfold/releases/tag/desktop-v2.26.0",
            "assets": [{
                "name": "Runfold-Setup-2.26.0.exe",
                "browser_download_url": "https://github.com/runfold/runfold/releases/download/desktop-v2.26.0/Runfold-Setup-2.26.0.exe",
                "size": 123,
                "digest": digest,
            }],
        }]
        client = MagicMock()
        client.get.return_value = response
        info = DesktopUpdater()._fetch_from_github_api(client)
        self.assertEqual(info["latest_version"], "2.26.0")
        self.assertEqual(info["sha256"], "a" * 64)


class FeatureOptimizationTests(unittest.TestCase):
    LOCAL_HEADERS = {
        "X-Runfold-Local": "studio",
        "Origin": "http://127.0.0.1:18765",
        "Sec-Fetch-Site": "same-origin",
    }

    def _local_client(self):
        from main import app
        return TestClient(app, base_url="http://127.0.0.1:18765", client=("127.0.0.1", 50000))

    def test_workflow_export_import_bundle_and_validation(self):
        with self._local_client() as client:
            created = client.post("/api/workflows", json={
                "name": "导出测试流程",
                "description": "desc",
                "mode": "steps",
                "steps": [{"type": "log_message", "name": "记录", "params": {"message": "hi"}}],
                "variables": {"a": "1"},
            })
            self.assertEqual(created.status_code, 200)
            wf = created.json()
            exported = client.get(f"/api/workflows/{wf['id']}/export")
            self.assertEqual(exported.status_code, 200)
            bundle = exported.json()
            self.assertEqual(bundle["schema"], "runfold.workflow")
            self.assertEqual(bundle["workflow"]["name"], "导出测试流程")
            self.assertNotIn("webhook_token", bundle["workflow"])
            self.assertNotIn("hotkey", bundle["workflow"])
            self.assertTrue(bundle["workflow"]["script_code"])

            imported = client.post("/api/workflows/import", json=bundle)
            self.assertEqual(imported.status_code, 200)
            copy = imported.json()
            self.assertNotEqual(copy["id"], wf["id"])
            self.assertEqual(copy["name"], "导出测试流程 (导入)")
            self.assertEqual(len(copy["steps"]), 1)
            self.assertEqual(copy["variables"], {"a": "1"})
            self.assertTrue(copy["webhook_token"])

            # Legacy raw draft format still imports and conflict suffixes keep incrementing.
            raw = {"name": "导出测试流程", "steps": [], "mode": "steps"}
            again = client.post("/api/workflows/import", json=raw)
            self.assertEqual(again.status_code, 200)
            self.assertEqual(again.json()["name"], "导出测试流程 (导入 2)")

            bad = client.post("/api/workflows/import", json={"name": "", "steps": []})
            self.assertEqual(bad.status_code, 422)
            bad_steps = client.post("/api/workflows/import", json={"name": "x", "steps": [{}] * 2001})
            self.assertEqual(bad_steps.status_code, 422)
            for wid in (wf["id"], copy["id"], again.json()["id"]):
                db.delete_workflow(wid)

    def test_backup_and_restore_roundtrip_with_safety_snapshot(self):
        import io
        import zipfile
        from pathlib import Path
        from app.config import DATA_DIR, TEMPLATES_DIR

        marker = TEMPLATES_DIR / "backup-test-template.txt"
        marker.write_text("template-v1", encoding="utf-8")
        created_ids = []
        try:
            with self._local_client() as client:
                created = client.post("/api/workflows", json={"name": "备份内流程", "steps": []})
                self.assertEqual(created.status_code, 200)
                created_ids.append(created.json()["id"])
                res = client.get("/api/tools/backup", headers=self.LOCAL_HEADERS)
                self.assertEqual(res.status_code, 200)
                archive = res.content
                with zipfile.ZipFile(io.BytesIO(archive)) as zf:
                    names = set(zf.namelist())
                    self.assertIn("manifest.json", names)
                    self.assertIn("autoforge.db", names)
                    self.assertIn(".vault.key", names)
                    self.assertIn("templates/backup-test-template.txt", names)
                    manifest = __import__("json").loads(zf.read("manifest.json"))
                    self.assertEqual(manifest["kind"], "runfold.backup")

                extra = client.post("/api/workflows", json={"name": "备份后新增流程", "steps": []})
                self.assertEqual(extra.status_code, 200)
                extra_id = extra.json()["id"]
                marker.write_text("changed-after-backup", encoding="utf-8")

                restore = client.post(
                    "/api/tools/restore",
                    headers=self.LOCAL_HEADERS,
                    files={"file": ("backup.zip", archive, "application/zip")},
                )
                self.assertEqual(restore.status_code, 200, restore.text)
                self.assertTrue(restore.json()["ok"])
                self.assertIsNone(db.get_workflow(extra_id))
                self.assertIsNotNone(db.get_workflow(created_id := created_ids[0]))
                self.assertEqual(marker.read_text(encoding="utf-8"), "template-v1")
                self.assertTrue(Path(restore.json()["safety_backup"]).is_dir())
                self.assertTrue(any((DATA_DIR / "backups").iterdir()))

                broken = client.post(
                    "/api/tools/restore",
                    headers=self.LOCAL_HEADERS,
                    files={"file": ("bad.zip", b"not-a-zip", "application/zip")},
                )
                self.assertEqual(broken.status_code, 422)
        finally:
            marker.unlink(missing_ok=True)
            for wid in created_ids:
                db.delete_workflow(wid)

    def test_media_retention_prunes_only_aged_generated_images(self):
        import os
        import tempfile
        import time
        from pathlib import Path
        from app.core import maintenance

        now = time.time()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            shots, approvals, thumbs = root / "screenshots", root / "approvals", root / "thumbnails"
            for d in (shots, approvals, thumbs):
                d.mkdir()
            old_png = shots / "old.png"
            new_png = shots / "new.png"
            old_txt = shots / "note.txt"
            old_thumb = thumbs / "old.jpg"
            old_approval = approvals / "old.png"
            for path in (old_png, new_png, old_txt, old_thumb, old_approval):
                path.write_bytes(b"x")
            for path in (old_png, old_txt, old_thumb, old_approval):
                os.utime(path, (now - 45 * 86400, now - 45 * 86400))
            with patch.object(maintenance, "SCREENSHOTS_DIR", shots), \
                 patch.object(maintenance, "APPROVALS_DIR", approvals), \
                 patch.object(maintenance, "THUMBNAILS_DIR", thumbs):
                removed = maintenance.prune_media_files(days=30, now=now)
            self.assertEqual(removed, {"screenshots": 1, "approvals": 1, "thumbnails": 1})
            self.assertFalse(old_png.exists())
            self.assertFalse(old_thumb.exists())
            self.assertFalse(old_approval.exists())
            self.assertTrue(new_png.exists())
            self.assertTrue(old_txt.exists())

    def test_web_upload_download_helpers_and_code_sync_roundtrip(self):
        import tempfile
        from pathlib import Path
        from app.core import web_engine
        from app.core.code_sync import python_to_steps, steps_to_python
        from app.models import WorkflowStep

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sample = root / "report.txt"
            sample.write_text("x", encoding="utf-8")
            with patch.object(web_engine, "DATA_DIR", root):
                self.assertEqual(web_engine._resolve_local_upload_path("report.txt"), sample.resolve())
                with self.assertRaises(RuntimeError):
                    web_engine._resolve_local_upload_path("missing.txt")
                self.assertEqual(web_engine._download_dir("out"), root / "out")
                self.assertEqual(web_engine._download_dir(""), root / "downloads")
            self.assertEqual(web_engine._safe_download_name("../../evil/a?:b.txt"), "a__b.txt")
            self.assertEqual(web_engine._safe_download_name(""), "download")
            a = root / "f.txt"
            b = root / "f (1).txt"
            a.write_text("1", encoding="utf-8")
            b.write_text("2", encoding="utf-8")
            self.assertEqual(web_engine._unique_download_path(a).name, "f (2).txt")

        steps = [
            WorkflowStep(type="web_upload_file", name="上传附件", params={
                "selector": "input[type=file]", "file_path": "C:/tmp/a.pdf", "timeout_ms": 12000,
            }),
            WorkflowStep(type="web_download", name="下载报表", params={
                "selector": "#export", "url": "", "filename": "", "save_dir": "",
                "save_to": "download_path", "timeout_ms": 25000,
            }),
        ]
        script = steps_to_python(steps)
        self.assertIn("ctx.web.upload_file('input[type=file]', 'C:/tmp/a.pdf'", script)
        self.assertIn("ctx.web.download(selector='#export'", script)
        ok, parsed, err, _ = python_to_steps(script, steps)
        self.assertTrue(ok, err)
        self.assertEqual([s.type for s in parsed], ["web_upload_file", "web_download"])
        self.assertEqual(parsed[0].params["file_path"], "C:/tmp/a.pdf")
        self.assertEqual(parsed[0].params["timeout_ms"], 12000)
        self.assertEqual(parsed[1].params["save_to"], "download_path")
        self.assertEqual(parsed[1].params["timeout_ms"], 25000)

    def test_run_export_and_diagnostics_bundle(self):
        import io
        import json
        import zipfile

        wf = db.create_workflow(WorkflowCreate(name="记录导出流程", steps=[]))
        run_id = db.create_run(wf.id, wf.name, "manual", 1, {"input": "value"})
        db.update_run(run_id, status="failed", finished_at="2026-01-01T00:00:00", error_message="boom")
        db.add_run_log(run_id, "error", "失败详情", step_id="st1", step_name="步骤一")
        try:
            with self._local_client() as client:
                exported = client.get(f"/api/runs/{run_id}/export")
                self.assertEqual(exported.status_code, 200)
                body = exported.json()
                self.assertEqual(body["schema"], "runfold.run")
                self.assertEqual(body["run"]["id"], run_id)
                self.assertEqual(body["run"]["logs"][0]["message"], "失败详情")
                text = client.get(f"/api/runs/{run_id}/export?format=text")
                self.assertEqual(text.status_code, 200)
                self.assertIn("失败详情", text.text)
                self.assertIn("Error: boom", text.text)

                diag = client.get("/api/tools/diagnostics/export", headers=self.LOCAL_HEADERS)
                self.assertEqual(diag.status_code, 200)
                with zipfile.ZipFile(io.BytesIO(diag.content)) as zf:
                    names = set(zf.namelist())
                    self.assertIn("manifest.json", names)
                    self.assertIn("system.json", names)
                    manifest = json.loads(zf.read("manifest.json"))
                    self.assertEqual(manifest["kind"], "runfold.diagnostics")
                    failures = json.loads(zf.read("recent_failures.json"))
                    self.assertTrue(any(item["id"] == run_id for item in failures))
                    system = json.loads(zf.read("system.json"))
                    self.assertNotIn("ai_api_key", system)
                    self.assertNotIn("notify_webhook_url", system)
        finally:
            db.delete_run(run_id)
            db.delete_workflow(wf.id)

    def test_ai_retry_backoff_and_fallback_model(self):
        from types import SimpleNamespace
        from app.core.ai_bridge import AIBridge

        bridge = AIBridge(base_url="https://api.example.com/v1", api_key="sk-test", model="primary-model")
        responses = [
            SimpleNamespace(status_code=429, headers={"Retry-After": "0"}, text="rate limited", json=lambda: {}),
            SimpleNamespace(
                status_code=200, headers={}, text="ok",
                json=lambda: {"choices": [{"message": {"content": "recovered"}}], "usage": {"total_tokens": 3}},
            ),
        ]
        fake_http = MagicMock()
        fake_http.__enter__.return_value = fake_http
        fake_http.post.side_effect = responses
        sleeps = []
        with patch("app.core.ai_bridge.httpx.Client", return_value=fake_http), \
             patch("app.core.ai_bridge.time.sleep", side_effect=sleeps.append):
            result = bridge.chat_with_tools([{"role": "user", "content": "hi"}])
        self.assertEqual(result["content"], "recovered")
        self.assertEqual(fake_http.post.call_count, 2)
        self.assertEqual(sleeps, [0.0])

        errors = [SimpleNamespace(status_code=503, headers={}, text="down", json=lambda: {}) for _ in range(3)]
        fallback_ok = SimpleNamespace(
            status_code=200, headers={}, text="ok",
            json=lambda: {"choices": [{"message": {"content": "from fallback"}}], "usage": {"total_tokens": 2}},
        )
        fake_fallback = MagicMock()
        fake_fallback.__enter__.return_value = fake_fallback
        fake_fallback.post.side_effect = [*errors, fallback_ok]
        bridge2 = AIBridge(
            base_url="https://api.example.com/v1", api_key="sk-test",
            model="primary-model", fallback_model="fallback-model",
        )
        with patch("app.core.ai_bridge.httpx.Client", return_value=fake_fallback), \
             patch("app.core.ai_bridge.time.sleep"):
            result2 = bridge2.chat_with_tools([{"role": "user", "content": "hi"}])
        self.assertEqual(result2["content"], "from fallback")
        models = [call.kwargs["json"]["model"] for call in fake_fallback.post.call_args_list]
        self.assertEqual(models, ["primary-model", "primary-model", "primary-model", "fallback-model"])

    def test_global_ai_monthly_budget_ledger_and_alerts(self):
        from app.core import ai_budget
        from app.core.ai_bridge import AIBridge

        orig = db.get_global_config()
        baseline = ai_budget.monthly_usage_status(db)["total_tokens"]
        budget = baseline + 100
        updated = orig.model_copy(update={
            "ai_monthly_token_budget": budget,
            "ai_monthly_cost_budget": 0.0,
            "ai_budget_alert_percent": 1,
            "ai_input_price_per_m": 2.0,
            "ai_output_price_per_m": 8.0,
            "notify_on_run_failure": True,
        })
        sent = []
        try:
            with db._tx() as conn:
                conn.execute("DELETE FROM ai_budget_alerts")
            db.save_global_config(updated)
            self.assertTrue(db.get_global_config().notify_on_run_failure)
            bridge = AIBridge(base_url="https://api.example.com/v1", api_key="sk-test", model="budget-model")
            response_body = {
                "model": "budget-model",
                "usage": {"prompt_tokens": 30, "completion_tokens": 20, "total_tokens": 50},
            }
            with patch.object(ai_budget, "send_webhook_notification", side_effect=lambda **kw: sent.append(kw)):
                bridge._record_usage(response_body, {"model": "budget-model"})
                status = ai_budget.monthly_usage_status(db)
                self.assertEqual(status["total_tokens"], baseline + 50)
                self.assertEqual(status["estimated_cost_usd"] > 0, True)
                ai_budget.enforce_ai_budget(db)
                warnings = [item for item in sent if item.get("extra", {}).get("level") == "warning"]
                self.assertEqual(len(warnings), 1)

                bridge._record_usage(response_body, {"model": "budget-model"})
                self.assertEqual(ai_budget.monthly_usage_status(db)["total_tokens"], baseline + 100)
                with self.assertRaisesRegex(RuntimeError, "Token 预算"):
                    ai_budget.enforce_ai_budget(db)
                with self.assertRaisesRegex(RuntimeError, "Token 预算"):
                    ai_budget.enforce_ai_budget(db)
            levels = [item["extra"]["level"] for item in sent if "extra" in item]
            self.assertEqual(levels.count("warning"), 1)
            self.assertEqual(levels.count("exceeded"), 1)
            cost = ai_budget.estimate_cost({"prompt_tokens": 500_000, "completion_tokens": 250_000}, updated)
            self.assertAlmostEqual(cost, 3.0)
            with self._local_client() as client:
                usage = client.get("/api/tools/ai-usage")
                self.assertEqual(usage.status_code, 200)
                self.assertGreaterEqual(usage.json()["total_tokens"], baseline + 100)
        finally:
            db.save_global_config(orig)
            with db._tx() as conn:
                conn.execute("DELETE FROM ai_usage_daily")
                conn.execute("DELETE FROM ai_budget_alerts")

    def test_web_push_crypto_subscriptions_and_api(self):
        import base64
        import json
        import os
        import time
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from app.core import push_service

        ua_private = ec.generate_private_key(ec.SECP256R1())
        ua_public = ua_private.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint,
        )
        auth_secret = os.urandom(16)
        def b64(data: bytes) -> str:
            return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")
        p256dh = b64(ua_public)
        auth = b64(auth_secret)

        # RFC 8291 encryption round-trip.
        payload = json.dumps({"title": "后台提醒", "body": "审批等待处理"}, ensure_ascii=False).encode()
        encrypted = push_service.encrypt_payload(payload, p256dh, auth)
        salt, record_size, id_len = encrypted[:16], int.from_bytes(encrypted[16:20], "big"), encrypted[20]
        as_public = encrypted[21:21 + id_len]
        ciphertext = encrypted[21 + id_len:]
        self.assertEqual(record_size, 4096)
        self.assertEqual(len(as_public), 65)
        as_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_public)
        shared = ua_private.exchange(ec.ECDH(), as_key)
        ikm = push_service._hkdf(shared, auth_secret, b"WebPush: info\x00" + ua_public + as_public, 32)
        cek = push_service._hkdf(ikm, salt, b"Content-Encoding: aes128gcm\x00", 16)
        nonce = push_service._hkdf(ikm, salt, b"Content-Encoding: nonce\x00", 12)
        plain = AESGCM(cek).decrypt(nonce, ciphertext, None)
        self.assertEqual(plain[:-1], payload)
        self.assertEqual(plain[-1], 2)

        # VAPID key is stable, stored encrypted and signs valid ES256 tokens.
        public_key = push_service.public_key(db)
        self.assertEqual(public_key, push_service.public_key(db))
        with db._tx() as conn:
            stored = conn.execute("SELECT value_text FROM global_config WHERE key = 'push_vapid_private'").fetchone()
        self.assertTrue(stored)
        self.assertNotIn("BEGIN PRIVATE KEY", stored["value_text"])
        endpoint = "https://fcm.googleapis.com/fcm/send/runfold-test"
        auth_header = push_service.build_vapid_authorization(endpoint, db)
        self.assertTrue(auth_header.startswith("vapid t="))
        token = auth_header[len("vapid t="):].split(", k=", 1)[0]
        header_b64, claims_b64, sig_b64 = token.split(".")
        claims = json.loads(push_service.decode_b64url(claims_b64))
        self.assertEqual(claims["aud"], "https://fcm.googleapis.com")
        self.assertGreater(claims["exp"], int(time.time()))
        raw_sig = push_service.decode_b64url(sig_b64)
        r = int.from_bytes(raw_sig[:32], "big")
        s = int.from_bytes(raw_sig[32:], "big")
        pub_key = ec.EllipticCurvePublicKey.from_encoded_point(
            ec.SECP256R1(), push_service.decode_b64url(public_key),
        )
        pub_key.verify(
            encode_dss_signature(r, s), f"{header_b64}.{claims_b64}".encode("ascii"),
            ec.ECDSA(hashes.SHA256()),
        )

        # Subscription lifecycle and failure auto-disable.
        db.upsert_push_subscription(endpoint, p256dh, auth, label="phone", host_label="pc")
        self.assertEqual(db.count_push_subscriptions(), 1)
        for _ in range(5):
            db.mark_push_result(endpoint, False)
        self.assertEqual(db.count_push_subscriptions(), 0)
        disabled = db.list_push_subscriptions(include_disabled=True)
        self.assertTrue(any(row["endpoint"] == endpoint and row["disabled"] == 1 for row in disabled))
        db.upsert_push_subscription(endpoint, p256dh, auth, label="phone", host_label="pc")
        self.assertEqual(db.count_push_subscriptions(), 1)
        db.mark_push_result(endpoint, True)
        db.delete_push_subscription(endpoint)
        self.assertEqual(db.count_push_subscriptions(), 0)

        # Event bridge respects approval and failure notification semantics.
        with patch.object(push_service, "notify_mobile") as notify:
            push_service.on_event("approval_created", {
                "id": "apr_test", "title": "确认提交", "workflow_name": "日报流程", "prompt": "请检查截图",
            }, database=db)
            notify.assert_called_once()
            self.assertEqual(notify.call_args.args[2], {"approvalId": "apr_test"})

        orig = db.get_global_config()
        try:
            db.save_global_config(orig.model_copy(update={"mobile_pin": "2468"}))
            with self._local_client() as client:
                headers = {"X-AutoForge-Pin": "2468"}
                key_resp = client.get("/api/remote/push/key", headers=headers)
                self.assertEqual(key_resp.status_code, 200)
                self.assertEqual(key_resp.json()["public_key"], public_key)
                bad = client.post("/api/remote/push/subscribe", headers=headers, json={
                    "endpoint": "http://127.0.0.1/push", "p256dh": p256dh, "auth": auth,
                })
                self.assertEqual(bad.status_code, 422)
                subscribed = client.post("/api/remote/push/subscribe", headers=headers, json={
                    "endpoint": endpoint, "p256dh": p256dh, "auth": auth, "label": "phone", "host": "pc",
                })
                self.assertEqual(subscribed.status_code, 200)
                self.assertGreaterEqual(subscribed.json()["count"], 1)
                removed = client.post("/api/remote/push/unsubscribe", headers=headers, json={"endpoint": endpoint})
                self.assertEqual(removed.status_code, 200)
                self.assertEqual(removed.json()["count"], 0)
        finally:
            db.save_global_config(orig)
            db.delete_push_subscription(endpoint)

    def test_rerun_completed_run_reuses_version_variables_and_rejects_active(self):
        from app.api import runs as runs_api
        from app.database import utc_now_iso

        wf = db.create_workflow(WorkflowCreate(name="重跑验证流程", steps=[]))
        run_id = db.create_run(wf.id, wf.name, "manual", 0, {"order": "A-1"}, queued=False)
        db.update_run(run_id, status="failed", finished_at=utc_now_iso(), error_message="boom")
        active_id = ""
        missing_version_id = db.create_run(
            wf.id, wf.name, "manual", 0, {}, queued=False, version_id="ver_missing",
        )
        db.update_run(missing_version_id, status="completed", finished_at=utc_now_iso())
        try:
            with self._local_client() as client:
                active_id = db.create_run(wf.id, wf.name, "manual", 0, {}, queued=True)
                with patch.object(runs_api.runner, "start_workflow_async", return_value="run_rerun") as start:
                    resp = client.post(f"/api/runs/{run_id}/rerun")
                    self.assertEqual(resp.status_code, 200)
                    self.assertEqual(resp.json(), {"ok": True, "run_id": "run_rerun"})
                    kwargs = start.call_args.kwargs
                    self.assertEqual(kwargs["override_vars"], {"order": "A-1"})
                    self.assertEqual(kwargs["trigger_type"], "rerun")
                    self.assertEqual(kwargs["version_id"], "")
                    self.assertIsNone(kwargs["frozen_workflows"])
                active = client.post(f"/api/runs/{active_id}/rerun")
                self.assertEqual(active.status_code, 409)
                missing = client.post(f"/api/runs/{missing_version_id}/rerun")
                self.assertEqual(missing.status_code, 409)
                self.assertEqual(client.post("/api/runs/run_not_exist/rerun").status_code, 404)
                deleted_wf = db.create_workflow(WorkflowCreate(name="待删除", steps=[]))
                orphan_id = db.create_run(deleted_wf.id, deleted_wf.name, "manual", 0, {}, queued=False)
                db.update_run(orphan_id, status="completed", finished_at=utc_now_iso())
                db.delete_workflow(deleted_wf.id)
                orphan = client.post(f"/api/runs/{orphan_id}/rerun")
                self.assertEqual(orphan.status_code, 404)
                db.delete_run(orphan_id)
        finally:
            for rid in (run_id, active_id, missing_version_id):
                db.update_run(rid, status="stopped")
                db.delete_run(rid)
            db.delete_workflow(wf.id)

    def test_schedule_catch_up_missed_on_startup_and_late_dispatch(self):
        from datetime import datetime, timedelta, timezone
        from app.core import scheduler as scheduler_module
        from app.models import ScheduleCreate, ScheduleUpdate
        from app.storage.schedule_schema import schedule_revision, scheduled_instant, workflow_revision

        wf = db.create_workflow(WorkflowCreate(name="重启补跑流程", steps=[]))
        sch = db.create_schedule(ScheduleCreate(
            workflow_id=wf.id, name="每分钟补跑计划", trigger_type="cron",
            cron_expr="* * * * *", enabled=True, catch_up_missed=True,
        ))
        self.assertTrue(sch.catch_up_missed)
        updated = db.update_schedule(sch.id, ScheduleUpdate(prevent_overlap=False))
        self.assertTrue(updated.catch_up_missed)

        now = datetime.now(timezone.utc)
        old_iso = (now - timedelta(minutes=10)).isoformat()
        with db._tx() as conn:
            conn.execute(
                "UPDATE schedules SET updated_at = ?, last_run_at = NULL WHERE id = ?",
                (old_iso, sch.id),
            )
        sch = db.get_schedule(sch.id)
        missed = scheduler_module.latest_missed_fire_time(sch, now)
        self.assertIsNotNone(missed)
        self.assertGreater(missed, now - timedelta(seconds=90))
        self.assertLessEqual(missed, now)
        self.assertIsNone(
            scheduler_module.latest_missed_fire_time(sch.model_copy(update={"catch_up_missed": False}), now)
        )
        interval_sch = sch.model_copy(update={
            "trigger_type": "interval", "cron_expr": None, "interval_seconds": 60,
        })
        self.assertIsNotNone(scheduler_module.latest_missed_fire_time(interval_sch, now))

        manager = scheduler_module.ScheduleManager()
        calls = []

        def fake_start(workflow, **kwargs):
            calls.append((workflow, kwargs))
            return f"catchup-{len(calls)}"

        created_run_ids = []
        try:
            with patch.object(scheduler_module.runner, "start_workflow_async", side_effect=fake_start):
                manager._add_job(sch, catch_up=True)
            self.assertEqual(len(calls), 1)
            self.assertTrue(calls[0][1]["schedule_allow_late"])
            self.assertEqual(calls[0][1]["schedule_occurrence"][0], sch.id)
            self.assertEqual(calls[0][1]["schedule_occurrence"][1], scheduled_instant(missed))

            # Late ticks are rejected normally and accepted only with explicit catch-up permission.
            late_denied = scheduled_instant(now - timedelta(minutes=5))
            denied = db.create_scheduled_run(
                sch.id, late_denied, schedule_revision(sch), workflow_revision(wf),
                wf.id, wf.name, "schedule:补跑", 0, {},
            )
            self.assertEqual(denied, "")
            occurrences = db.list_schedule_occurrences(sch.id, 10)
            self.assertTrue(any(row["scheduled_for"] == late_denied and row["status"] == "missed" for row in occurrences))

            late_allowed = scheduled_instant(now - timedelta(minutes=6))
            allowed = db.create_scheduled_run(
                sch.id, late_allowed, schedule_revision(sch), workflow_revision(wf),
                wf.id, wf.name, "schedule:补跑", 0, {}, allow_late=True,
            )
            self.assertTrue(allowed)
            created_run_ids.append(allowed)
            occurrences = db.list_schedule_occurrences(sch.id, 10)
            row = next(item for item in occurrences if item["scheduled_for"] == late_allowed)
            self.assertEqual(row["run_id"], allowed)
            self.assertIn("补跑", row["reason"])

            # An already executed once schedule must not be replayed.
            past_once = db.create_schedule(ScheduleCreate(
                workflow_id=wf.id, name="单次补跑计划", trigger_type="once",
                run_at=(now + timedelta(minutes=5)).astimezone().strftime("%Y-%m-%d %H:%M:%S"),
                enabled=True, catch_up_missed=True,
            ))
            past_local = (now - timedelta(minutes=5)).astimezone().strftime("%Y-%m-%d %H:%M:%S")
            with db._tx() as conn:
                conn.execute("UPDATE schedules SET run_at = ? WHERE id = ?", (past_local, past_once.id))
            once_sch = db.get_schedule(past_once.id)
            calls.clear()
            with patch.object(scheduler_module.runner, "start_workflow_async", side_effect=fake_start):
                manager._add_job(once_sch, catch_up=True)
            self.assertEqual(len(calls), 1)
            self.assertTrue(calls[0][1]["schedule_allow_late"])
            done = db.get_schedule(past_once.id)
            with db._tx() as conn:
                conn.execute("UPDATE schedules SET last_run_at = ? WHERE id = ?", (now.isoformat(), past_once.id))
            done = db.get_schedule(past_once.id)
            calls.clear()
            with patch.object(scheduler_module.runner, "start_workflow_async", side_effect=fake_start):
                manager._add_job(done, catch_up=True)
            self.assertEqual(calls, [])
            db.delete_schedule(past_once.id)
        finally:
            manager._scheduler.remove_all_jobs()
            for run_id in created_run_ids:
                db.update_run(run_id, status="stopped")
                db.delete_run(run_id)
            with db._tx() as conn:
                conn.execute("DELETE FROM schedule_occurrences WHERE schedule_id = ?", (sch.id,))
            db.delete_schedule(sch.id)
            db.delete_workflow(wf.id)

    def test_schedule_timezone_persistence_and_retry_notification(self):
        from datetime import datetime, timezone
        import os
        from app.core import scheduler as scheduler_module
        from app.storage.schedule_schema import schedule_revision, scheduled_instant, workflow_revision
        from app.models import ScheduleCreate

        with self.assertRaises(ValueError):
            scheduler_module.preview_cron_times("0 9 * * *", 1, "Invalid/Zone")
        times = scheduler_module.preview_cron_times("0 9 * * *", 2, "Asia/Shanghai")
        self.assertEqual(len(times), 2)
        self.assertTrue(times[0].endswith("09:00:00"))
        trigger = scheduler_module.cron_trigger("0 9 * * *", "Asia/Shanghai")
        self.assertEqual(str(trigger.timezone), "Asia/Shanghai")

        wf = db.create_workflow(WorkflowCreate(name="时区重试流程", steps=[]))
        sch = db.create_schedule(ScheduleCreate(
            workflow_id=wf.id, name="时区计划", trigger_type="interval",
            interval_seconds=3600, enabled=True, max_retries=1, timezone="Asia/Shanghai",
        ))
        self.assertEqual(sch.timezone, "Asia/Shanghai")
        updated = db.update_schedule(sch.id, __import__("app.models", fromlist=["ScheduleUpdate"]).ScheduleUpdate(timezone="UTC"))
        self.assertEqual(updated.timezone, "UTC")
        sch = updated
        with self.assertRaises(ValueError):
            scheduler_module.validate_schedule(ScheduleCreate(
                workflow_id=wf.id, name="坏时区", trigger_type="cron",
                cron_expr="0 9 * * *", timezone="Not/AZone",
            ))

        instant = scheduled_instant(datetime.now(timezone.utc))
        run_id = db.create_scheduled_run(
            sch.id, instant, schedule_revision(sch), workflow_revision(wf),
            wf.id, wf.name, "schedule:时区计划", 0, {},
        )
        self.assertTrue(run_id)
        db.update_run(run_id, status="failed", error_message="boom")
        manager = scheduler_module.ScheduleManager()
        manager._started = True
        retry_run_id = f"retry-{sch.id}"

        class ImmediateTimer:
            def __init__(self, delay, fn):
                self.delay = delay
                self.fn = fn
                self.daemon = False

            def start(self):
                self.fn()

            def cancel(self):
                pass

        sent = []
        try:
            with patch.object(scheduler_module.threading, "Timer", ImmediateTimer), \
                 patch.dict(os.environ, {"RUNFOLD_SCHEDULE_RETRY_DELAY_SEC": "0"}), \
                 patch.object(scheduler_module.runner, "start_workflow_async", return_value=retry_run_id), \
                 patch.object(scheduler_module, "send_webhook_notification", side_effect=lambda **kw: sent.append(kw)):
                manager._on_bus_event("run_finished", {"run_id": run_id, "status": "failed", "error_message": "boom"})
                linked = db.get_schedule_occurrence_by_run(retry_run_id)
                self.assertIsNotNone(linked)
                self.assertEqual(linked["retry_count"], 1)
                self.assertEqual(sent, [])
                manager._on_bus_event("run_finished", {"run_id": retry_run_id, "status": "failed", "error_message": "second"})
                self.assertEqual(len(sent), 1)
                self.assertEqual(sent[0]["event"], "schedule_failed")
                self.assertEqual(sent[0]["extra"]["attempts"], 1)
        finally:
            with db._tx() as conn:
                conn.execute("DELETE FROM schedule_occurrences WHERE schedule_id = ?", (sch.id,))
            db.delete_schedule(sch.id)
            db.delete_run(run_id)
            db.delete_workflow(wf.id)
