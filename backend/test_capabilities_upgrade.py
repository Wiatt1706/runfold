"""Regression tests for template filters, try_catch, wait_any, desktop iter_list,
file_ops, safe app_launch, rich clipboard, desktop step coupling, silent UIA, and UIPI diagnostics."""
from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import MagicMock, Mock, patch
import zipfile

from app import database
from app.core.code_sync import python_to_steps, steps_to_python
from app.core.diagnostics import diagnose_workflow
from app.core.execution_policy import classify_workflow_concurrency
from app.core.run_context import _LoopBreakSignal, StopRequestedError, render_template
from app.core.runner import WorkflowRunner
from app.core.script_sdk import ExecutionContext
from app.core.vision_engine import VisionEngine
from app.core.window_engine import UIAEngine
from app.models import DataPoolCreate, WorkflowCreate, WorkflowSettings, WorkflowStep


class TemplateFilterTests(unittest.TestCase):
    def test_builtin_time_tokens_and_pipeline_filters(self):
        v = {
            "raw": "  Hello World  ",
            "price": "¥1,299.50元",
            "count_str": "42",
            "empty": "",
            "json_str": '{"a": 1, "b": [2, 3]}',
            "multi": "line1\n  line2\tline3",
            "order": "订单号: ORD-2026-998 已完成",
        }
        self.assertRegex(render_template("{{$today}}", {}, {}), r"^\d{4}-\d{2}-\d{2}$")
        self.assertRegex(render_template("{{$now}}", {}, {}), r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
        self.assertIsInstance(render_template("{{$timestamp}}", {}, {}), int)
        # Explicit variable overrides pseudo-token
        self.assertEqual(render_template("{{$today}}", {"$today": "custom"}, {}), "custom")

        self.assertEqual(render_template("{{raw | trim | lower}}", v, {}), "hello world")
        self.assertEqual(render_template("{{raw | trim | upper}}", v, {}), "HELLO WORLD")
        self.assertEqual(render_template("{{multi | single_line}}", v, {}), "line1 line2 line3")
        self.assertEqual(render_template("{{empty | default('未知')}}", v, {}), "未知")
        self.assertEqual(render_template("{{missing | default('a|b')}}", v, {}), "a|b")

        # Native type preservation on fullmatch
        self.assertEqual(render_template("{{price | number}}", v, {}), 1299.5)
        self.assertEqual(render_template("{{price | int}}", v, {}), 1300)
        self.assertEqual(render_template("{{count_str | number}}", v, {}), 42)
        self.assertIsInstance(render_template("{{count_str | number}}", v, {}), int)
        self.assertEqual(render_template("{{json_str | json}}", v, {}), {"a": 1, "b": [2, 3]})
        self.assertEqual(render_template("{{raw | trim | len}}", v, {}), 11)
        self.assertEqual(render_template("{{raw | trim | replace('World', 'Runfold')}}", v, {}), "Hello Runfold")
        self.assertEqual(render_template("{{raw | trim | slice(0, 5)}}", v, {}), "Hello")
        self.assertEqual(render_template("{{order | regex('ORD-[0-9-]+')}}", v, {}), "ORD-2026-998")
        self.assertEqual(render_template("{{order | regex('ORD-([0-9-]+)')}}", v, {}), "2026-998")
        # Mixed interpolation yields string
        self.assertEqual(render_template("合计:{{price | number}}元", v, {}), "合计:1299.5元")


class CapabilitiesUpgradeTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.root = root
        self.enterContext(patch.object(database, "DB_PATH", root / "cap.db"))
        self.enterContext(patch.object(database, "SECRET_KEY_PATH", root / ".vault.key"))
        self.db = database.Database()
        self.addCleanup(self.db.close_pooled_connections)
        for mod in ("runner", "step_executor", "script_sdk", "diagnostics"):
            self.enterContext(patch(f"app.core.{mod}.db", self.db))
        self.enterContext(patch("app.core.runner.broadcaster"))
        self.runner = WorkflowRunner()
        self.settings = WorkflowSettings(show_hud=False, default_delay_ms=0, screenshot_on_error=False)
        self.ctx = ExecutionContext("run_cap", {}, {}, Mock(), Mock(), Mock(), Mock(), Mock(), Mock(), Mock())
        self.ctx.sleep = Mock()

    def execute(self, *steps):
        self.runner._run_steps_list(list(steps), self.ctx, self.settings, None, Mock())

    def test_try_catch_execution_rethrow_signals_and_round_trip(self):
        step = WorkflowStep(
            id="tc1",
            name="容错保护",
            type="try_catch",
            params={"error_var": "err_info", "rethrow": False},
            children=[
                WorkflowStep(id="t1", name="会出错", type="python_script", params={"code": "raise ValueError('boom')"}),
                WorkflowStep(id="t2", name="不该执行", type="set_var", params={"key": "after_boom", "value": "1"}),
            ],
            else_children=[
                WorkflowStep(id="c1", name="补偿赋值", type="set_var", params={"key": "recovered", "value": "{{err_info.message}}"}),
            ],
        )
        self.execute(step)
        self.assertEqual(self.ctx.vars.get("recovered"), "boom")
        self.assertNotIn("after_boom", self.ctx.vars)

        # Control-flow signals must not be swallowed
        for sig in (StopRequestedError("halt"), _LoopBreakSignal()):
            with self.subTest(sig=type(sig).__name__):
                with patch.object(self.runner, "_execute_step_core", side_effect=sig):
                    sig_step = WorkflowStep(
                        type="try_catch",
                        children=[WorkflowStep(type="log_message", params={"message": "x"})],
                    )
                    from app.engine.handlers.flow_handlers import handle_try_catch
                    with self.assertRaises(type(sig)):
                        handle_try_catch(
                            self.runner, sig_step, sig_step.params, sig_step.params,
                            self.ctx, self.settings, None, Mock(),
                        )

        # Rethrow=True runs catch then re-raises
        step_rethrow = step.model_copy(deep=True)
        step_rethrow.params["rethrow"] = True
        with self.assertRaisesRegex(ValueError, "boom"):
            self.execute(step_rethrow)

        # Bidirectional Python round-trip
        code = steps_to_python([step])
        self.assertIn("try:", code)
        self.assertIn("except Exception as _af_err:", code)
        ok, parsed, err, _ = python_to_steps(code, [step])
        self.assertTrue(ok, err)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0].type, "try_catch")
        self.assertEqual(parsed[0].id, "tc1")
        self.assertEqual(parsed[0].params["error_var"], "err_info")
        self.assertEqual(len(parsed[0].children), 2)
        self.assertEqual(len(parsed[0].else_children), 1)

    def test_try_catch_reliable_pool_claim_policy(self):
        self.db.create_pool(DataPoolCreate(name="jobs_tc", initial_items=[{"name": "r1"}, {"name": "r2"}]))

        def make_loop(policy: str):
            return WorkflowStep(
                type="loop",
                params={"loop_mode": "data_pool", "pool_name": "jobs_tc", "max_items": 1, "reliable_consume": True, "on_item_error": "fail"},
                children=[
                    WorkflowStep(
                        type="try_catch",
                        params={"error_var": "last_error", "on_claim_error": policy},
                        children=[WorkflowStep(type="python_script", params={"code": "raise RuntimeError('transient')"})],
                        else_children=[WorkflowStep(type="log_message", params={"message": "compensated"})],
                    )
                ],
            )

        self.execute(make_loop("review"))
        self.execute(make_loop("handled"))
        rows = sorted(self.db.get_pool("jobs_tc")["items"], key=lambda it: it["seq"])
        self.assertEqual([r["status"] for r in rows], ["review", "consumed"])

    def test_wait_any_first_match_timeout_and_round_trip(self):
        self.ctx.vars["flag"] = "ready"
        race = WorkflowStep(
            id="wa1",
            name="竞态等待",
            type="wait_any",
            params={"timeout_sec": 2, "poll_ms": 50, "on_timeout": "fail", "save_to": "winner"},
            children=[
                WorkflowStep(
                    id="wb1", name="未命中分支", type="condition_if",
                    params={"cond_type": "var_check", "var_name": "flag", "op": "equals", "target": "nope"},
                    children=[WorkflowStep(id="wba", name="no", type="set_var", params={"key": "hit", "value": "A"})],
                ),
                WorkflowStep(
                    id="wb2", name="命中分支", type="condition_if",
                    params={"cond_type": "var_check", "var_name": "flag", "op": "equals", "target": "ready"},
                    children=[WorkflowStep(id="wbb", name="yes", type="set_var", params={"key": "hit", "value": "B"})],
                ),
            ],
        )
        self.execute(race)
        self.assertEqual(self.ctx.vars["hit"], "B")
        self.assertEqual(self.ctx.vars["winner"]["index"], 2)

        # Timeout continue vs fail
        self.ctx.vars["flag"] = "other"
        race_cont = race.model_copy(deep=True)
        race_cont.params.update(timeout_sec=0.15, on_timeout="continue")
        self.execute(race_cont)
        self.assertEqual(self.ctx.vars["winner"]["matched"], False)

        # Bidirectional Python AST round-trip
        code = steps_to_python([race])
        self.assertIn("match ctx.wait_any(", code)
        ok, parsed, err, _ = python_to_steps(code, [race])
        self.assertTrue(ok, err)
        self.assertEqual(parsed[0].type, "wait_any")
        self.assertEqual(parsed[0].id, "wa1")
        self.assertEqual(len(parsed[0].children), 2)

    def test_iter_list_supports_desktop_modes(self):
        self.ctx.uia.find_list_items.side_effect = [
            [{"cx": 100, "cy": 100, "rect": {"left": 80, "top": 80, "width": 40, "height": 40}, "text": "客户A", "fingerprint": "客户a"}],
            [{"cx": 100, "cy": 100, "rect": {"left": 80, "top": 80, "width": 40, "height": 40}, "text": "客户A", "fingerprint": "客户a"}],
        ]
        got = list(self.ctx.iter_list(source_mode="uia_items", auto_scroll=False, max_items=5))
        self.assertEqual(got, ["客户A"])
        self.ctx._input_engine.click.assert_called_once_with(100, 100)

        self.ctx._input_engine.click.reset_mock()
        self.ctx.vision.find_all_texts.return_value = [{"cx": 200, "cy": 150, "text": "沟通"}]
        self.ctx.vision.card_fingerprint.return_value = ("卡片甲", "card_a")
        got_ocr = list(self.ctx.iter_list(source_mode="ocr_items", query="沟通", auto_scroll=False, max_items=3))
        self.assertEqual(got_ocr, ["卡片甲"])

    def test_file_ops_json_csv_zip_and_wait_new_file(self):
        data_rows = [{"姓名": "张三", "金额": "120"}, {"姓名": "李四", "金额": "300"}]
        csv_file = str(self.root / "sub" / "orders.csv")
        self.ctx.files.op("write_text", path=csv_file, content=data_rows, parse_format="csv")
        loaded = self.ctx.files.op("read_text", path=csv_file, parse_format="csv")
        self.assertEqual(loaded, data_rows)

        json_file = str(self.root / "cfg.json")
        self.ctx.files.op("write_text", path=json_file, content={"ok": True, "n": 3}, parse_format="json")
        self.assertEqual(self.ctx.files.op("read_text", path=json_file, parse_format="json"), {"ok": True, "n": 3})

        copied = str(self.root / "copied.json")
        moved = str(self.root / "moved.json")
        self.ctx.files.op("copy", path=json_file, target_path=copied)
        self.ctx.files.op("move", path=copied, target_path=moved)
        self.assertTrue(os.path.isfile(moved))

        zip_path = str(self.root / "pack.zip")
        self.ctx.files.op("zip", path=str(self.root / "sub"), target_path=zip_path)
        unzip_dir = str(self.root / "unpacked")
        self.ctx.files.op("unzip", path=zip_path, target_path=unzip_dir)
        self.assertTrue(os.path.isfile(os.path.join(unzip_dir, "orders.csv")))

        # ZipSlip protection
        bad_zip = self.root / "evil.zip"
        with zipfile.ZipFile(bad_zip, "w") as zf:
            zf.writestr("../escape.txt", "bad")
        with self.assertRaisesRegex(ValueError, "穿越"):
            self.ctx.files.op("unzip", path=str(bad_zip), target_path=unzip_dir)

        # Dangerous delete protection
        with self.assertRaisesRegex(ValueError, "安全拦截"):
            self.ctx.files.op("delete", path=str(Path.home()))

        # wait_new_file ignores .crdownload and picks completed file
        watch_dir = self.root / "dl"
        watch_dir.mkdir()
        real_ctx = ExecutionContext("dl", {}, {}, Mock(), Mock(), Mock(), Mock(), Mock(), Mock(), Mock())
        import threading

        def _drop_files():
            time.sleep(0.1)
            (watch_dir / "report.csv.crdownload").write_text("partial", encoding="utf-8")
            time.sleep(0.1)
            (watch_dir / "report.csv").write_text("done", encoding="utf-8")

        t = threading.Thread(target=_drop_files, daemon=True)
        t.start()
        picked = real_ctx.files.op("wait_new_file", path=str(watch_dir), pattern="*.csv", timeout_sec=5)
        self.assertEqual(Path(picked).name, "report.csv")

    def test_safe_app_launch_and_stdout_capture(self):
        import sys
        marker = self.root / "injected.txt"
        # `& echo boom > marker` must stay a literal argument when use_shell=False
        res = self.ctx.window.launch(
            sys.executable,
            f'-c "import sys; print(sys.argv[1])" "ok & echo boom > {marker}"',
            wait_exit=True,
            timeout_sec=10,
        )
        self.assertEqual(res["returncode"], 0)
        self.assertIn("ok & echo boom", res["stdout"])
        self.assertFalse(marker.exists())

    def test_desktop_step_coupling_retriggers_safe_predecessor(self):
        uia = UIAEngine()
        vis = VisionEngine(input_engine=Mock())
        ctx = ExecutionContext("coup", {}, {}, Mock(), vis, uia, Mock(), Mock(), Mock(), Mock())
        ctx.sleep = Mock()

        prev = WorkflowStep(id="p1", name="点击展开菜单", type="uia_click", params={"control_name": "菜单"})
        curr = WorkflowStep(id="c1", name="点击子项", type="uia_click", params={"control_name": "导出"})

        # First check returns False (initial probe), poll returns False (0.5 -> <1.8),
        # poll returns False (2.0 -> >=1.8 triggers backtrack!), next poll returns True!
        states = iter([False, False, False, True])

        with patch.object(uia, "probe_control_exists", side_effect=lambda **_: next(states, True)), \
             patch.object(self.runner, "_execute_step_core") as exec_core, \
             patch.object(self.runner, "_monotonic_fn", side_effect=[0.0, 0.5, 2.0, 2.1, 2.2, 2.3]):
            prev_info = {"step": prev, "result": {}, "opened_new_tab": False, "url_changed": False}
            self.runner._ensure_step_precondition(
                curr, prev_info, ctx, WorkflowSettings(step_coupling=True, step_coupling_retries=1),
                None, 0, Mock(), "wf1", False,
            )
            exec_core.assert_called_once()
            self.assertEqual(exec_core.call_args.args[0].id, "p1")

    def test_silent_uia_concurrency_and_uipi_diagnostics(self):
        wf_silent = WorkflowCreate(
            name="后台静默UIA",
            steps=[
                WorkflowStep(type="uia_click", params={"control_name": "确定", "silent": True, "fallback_foreground": False}),
                WorkflowStep(type="file_ops", params={"op": "read_text", "path": "a.txt"}),
            ],
        )
        self.assertEqual(classify_workflow_concurrency(wf_silent), "parallel_background")

        wf_fallback = WorkflowCreate(
            name="静默可回退",
            steps=[WorkflowStep(type="uia_click", params={"control_name": "确定", "silent": True, "fallback_foreground": True})],
        )
        self.assertEqual(classify_workflow_concurrency(wf_fallback), "exclusive_desktop")

        # UIPI warning in diagnostics when target window is elevated
        wf_elev = WorkflowCreate(
            name="高权限软件",
            steps=[WorkflowStep(type="window_activate", params={"title_pattern": "AdminTool"})],
        )
        with patch("app.core.diagnostics.is_running_as_admin", return_value=False), \
             patch("app.core.diagnostics.find_window", return_value={"title": "AdminTool", "process": "admin.exe", "elevated": True}):
            diag = diagnose_workflow(wf_elev, db_override=self.db)
        codes = [i["code"] for i in diag["issues"]]
        self.assertIn("UIPI_ELEVATION_WARN", codes)


if __name__ == "__main__":
    unittest.main()
