"""Phase 2 comprehensive verification tests:
- Compiled Rust `runfold_native` deep UIA lookup & Python bridge
- Zero-dependency stdlib `.xlsx` reader/writer engine & `file_ops` integration
- `switch_case` multi-branch container, handler, AST round-trip & diagnostics
- OS event triggers (`file_watch` & `window_watch`) & legacy `schedule_revision` hash invariance
"""
from __future__ import annotations

import ast
import hashlib
import importlib.util
import inspect
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import zipfile

from app.core.code_sync import python_to_steps, steps_to_python
from app.core.diagnostics import diagnose_workflow
from app.core.runner import runner
from app.core.scheduler import ScheduleManager, validate_schedule
from app.core.script_sdk import ExecutionContext
from app.core.window_engine import UIAEngine
from app.core.xlsx_engine import list_xlsx_sheets, read_xlsx, write_xlsx
from app.database import db
from app.models import (
    Schedule,
    ScheduleCreate,
    Workflow,
    WorkflowCreate,
    WorkflowSettings,
    WorkflowStep,
)
from app.storage.schedule_schema import schedule_revision


HAS_NATIVE = importlib.util.find_spec("runfold_native") is not None


class Phase2NativeUiaTests(unittest.TestCase):
    @unittest.skipUnless(HAS_NATIVE, "runfold_native Rust extension is not compiled in this environment")
    def test_compiled_extension_exposes_deep_uia_symbols_and_signatures(self):
        import runfold_native

        self.assertTrue(callable(getattr(runfold_native, "uia_probe_control", None)))
        self.assertTrue(callable(getattr(runfold_native, "uia_get_text", None)))

        click_params = list(inspect.signature(runfold_native.NativeSensoryMotor.click_control).parameters)
        for name in ("class_name", "index", "toggle_state"):
            self.assertIn(name, click_params)

        set_params = list(inspect.signature(runfold_native.NativeSensoryMotor.set_control_text).parameters)
        for name in ("class_name", "index"):
            self.assertIn(name, set_params)

    def test_uia_engine_routes_plain_filters_to_native_and_skips_regex(self):
        self.assertTrue(UIAEngine._is_plain_uia_filter("确定保存"))
        self.assertFalse(UIAEngine._is_plain_uia_filter("^确定.*$"))
        self.assertFalse(UIAEngine._is_plain_uia_filter("a|b"))

        eng = UIAEngine()
        fake_native = MagicMock()
        fake_native.uia_probe_control.return_value = True
        with patch.object(UIAEngine, "_load_native_uia", return_value=fake_native):
            ok = eng.probe_control_exists(
                window_title="记事本",
                control_name="保存",
                automation_id="btnSave",
                class_name="Button",
                index=1,
            )
        self.assertTrue(ok)
        fake_native.uia_probe_control.assert_called_once_with(
            window_title="记事本",
            process_name="",
            control_name="保存",
            automation_id="btnSave",
            control_type="",
            class_name="Button",
            index=1,
        )


def _make_ctx(initial_vars: dict | None = None) -> ExecutionContext:
    return ExecutionContext(
        run_id="run_test",
        variables=dict(initial_vars or {}),
        secrets_map={},
        input_engine=MagicMock(),
        vision_engine=MagicMock(),
        uia_engine=MagicMock(),
        web_session=MagicMock(),
        ai_bridge=MagicMock(),
        log_fn=lambda *a, **k: None,
        stop_checker=lambda: None,
    )


class Phase2XlsxEngineTests(unittest.TestCase):
    def test_write_read_append_preserves_sheets_and_aligns_columns(self):
        with tempfile.TemporaryDirectory() as tmp:
            xlsx = os.path.join(tmp, "orders.xlsx")
            write_xlsx(
                xlsx,
                [
                    {"订单号": "A001", "金额": 120.5, "已支付": True, "备注": "  含前导空格\x00\x07"},
                    {"订单号": "A002", "金额": 300, "已支付": False, "备注": float("nan")},
                ],
                sheet_name="订单表",
            )
            # Add a second sheet via append=True
            write_xlsx(
                xlsx,
                [["SKU", "库存"], ["X1", 42]],
                sheet_name="库存表",
                append=True,
            )
            # Append a dict with a brand-new column to existing sheet
            write_xlsx(
                xlsx,
                [{"订单号": "A003", "金额": 88, "渠道": "抖音"}],
                sheet_name="订单表",
                append=True,
            )

            self.assertEqual(list_xlsx_sheets(xlsx), ["订单表", "库存表"])
            rows = read_xlsx(xlsx, sheet="订单表", header_row=True)
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[0]["订单号"], "A001")
            self.assertEqual(rows[0]["金额"], 120.5)
            self.assertIs(rows[0]["已支付"], True)
            self.assertEqual(rows[0]["备注"], "  含前导空格")
            self.assertIsNone(rows[0]["渠道"])
            self.assertEqual(rows[1]["金额"], 300)
            self.assertIs(rows[1]["已支付"], False)
            self.assertEqual(rows[2]["订单号"], "A003")
            self.assertEqual(rows[2]["渠道"], "抖音")
            self.assertIsNone(rows[2]["已支付"])

            stock = read_xlsx(xlsx, sheet="库存表", header_row=False)
            self.assertEqual(stock, [["SKU", "库存"], ["X1", 42]])

    def test_sparse_columns_rich_strings_abs_target_and_date_serials(self):
        with tempfile.TemporaryDirectory() as tmp:
            xlsx = os.path.join(tmp, "custom.xlsx")
            with zipfile.ZipFile(xlsx, "w") as zf:
                zf.writestr(
                    "xl/workbook.xml",
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                    '<sheets><sheet name="Data" sheetId="1" r:id="rId1"/></sheets></workbook>',
                )
                zf.writestr(
                    "xl/_rels/workbook.xml.rels",
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                    'Target="/xl/worksheets/sheet1.xml"/>'
                    "</Relationships>",
                )
                zf.writestr(
                    "xl/sharedStrings.xml",
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                    "<si><r><t>富文</t></r><r><t>本标题</t></r></si>"
                    "</sst>",
                )
                zf.writestr(
                    "xl/styles.xml",
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                    '<numFmts count="1"><numFmt numFmtId="164" formatCode="yyyy-mm-dd hh:mm"/></numFmts>'
                    '<cellXfs count="3">'
                    '<xf numFmtId="0"/>'
                    '<xf numFmtId="14"/>'
                    '<xf numFmtId="164"/>'
                    "</cellXfs></styleSheet>",
                )
                zf.writestr(
                    "xl/worksheets/sheet1.xml",
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
                    '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="D1" t="inlineStr"><is><t>日期</t></is></c>'
                    '<c r="AA1" t="inlineStr"><is><t>时间</t></is></c></row>'
                    '<row r="2"><c r="A2" t="str"><v>行1</v></c><c r="D2" s="1"><v>45658</v></c>'
                    '<c r="AA2" s="2"><v>45658.5</v></c></row>'
                    "</sheetData></worksheet>",
                )

            rows = read_xlsx(xlsx, sheet="Data", header_row=True)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["富文本标题"], "行1")
            self.assertEqual(rows[0]["日期"], "2025-01-01")
            self.assertEqual(rows[0]["时间"], "2025-01-01 12:00:00")

    def test_file_ops_sdk_xlsx_round_trip(self):
        ctx = _make_ctx()
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "report.xlsx")
            ctx.files.op(
                "write_text",
                path=p,
                content=json.dumps([{"k": "alpha", "v": 10}], ensure_ascii=False),
                parse_format="xlsx",
                sheet="汇总",
            )
            self.assertEqual(ctx.files.sheets(p), ["汇总"])
            data = ctx.files.op("read_text", path=p, parse_format="auto", sheet="汇总")
            self.assertEqual(data, [{"k": "alpha", "v": 10}])


class Phase2SwitchCaseTests(unittest.TestCase):
    def _run_switch(self, value: str, op: str, cases: list[tuple[str, str, bool]], default_val: str = "fallback") -> tuple[str, dict]:
        children = [
            WorkflowStep(
                type="set_var",
                name=f"分支{i}",
                enabled=enabled,
                params={"key": "out", "value": out_val, "case_value": pat},
            )
            for i, (pat, out_val, enabled) in enumerate(cases, 1)
        ]
        sw = WorkflowStep(
            type="switch_case",
            name="状态分流",
            params={"value": value, "op": op, "save_to": "sw_hit"},
            children=children,
            else_children=[WorkflowStep(type="set_var", name="默认", params={"key": "out", "value": default_val})],
        )
        ctx = _make_ctx({"status": "ERR-404"})
        settings = WorkflowSettings(step_delay_ms=0, default_step_delay_ms=0)
        runner._run_steps_list([sw], ctx, settings, None, lambda *a, **k: None)
        return ctx.vars["out"], ctx.vars["sw_hit"]

    def test_switch_case_modes_default_and_disabled_skip(self):
        out, hit = self._run_switch("{{status}}", "equals", [("OK", "ok", True), ("ERR-404", "not_found", True)])
        self.assertEqual(out, "not_found")
        self.assertEqual(hit["index"], 2)

        out, hit = self._run_switch("{{status}}", "contains_any", [("TIMEOUT, 500", "retry", True), ("404|410", "gone", True)])
        self.assertEqual(out, "gone")
        self.assertEqual(hit["index"], 2)

        out, hit = self._run_switch("{{status}}", "regex", [(r"^ERR-\d{3}$", "err_disabled", False), (r"40\d$", "err_40x", True)])
        self.assertEqual(out, "err_40x")
        self.assertEqual(hit["index"], 2)

        out, hit = self._run_switch("UNKNOWN", "equals", [("OK", "ok", True)], default_val="defaulted")
        self.assertEqual(out, "defaulted")
        self.assertFalse(hit["matched"])
        self.assertEqual(hit["index"], 0)

    def test_switch_case_code_sync_round_trip_and_diagnostics(self):
        sw = WorkflowStep(
            type="switch_case",
            name="订单状态分流",
            params={"value": "{{order_status}}", "op": "contains", "save_to": "sw_res"},
            children=[
                WorkflowStep(type="log_message", name="已付款", params={"message": "发货", "level": "info", "case_value": "已付款"}),
                WorkflowStep(type="log_message", name="已取消", enabled=False, params={"message": "忽略", "level": "warn", "case_value": "取消"}),
            ],
            else_children=[
                WorkflowStep(type="log_message", name="默认", params={"message": "待人工", "level": "warn"}),
            ],
        )
        code = steps_to_python([sw])
        self.assertIn("match ctx.switch_case('{{order_status}}'", code)
        self.assertIn("case 1:", code)
        self.assertIn("case _:", code)

        ok, parsed, err, err_line = python_to_steps(code, [sw])
        self.assertTrue(ok, msg=f"parse failed at line {err_line}: {err}")
        self.assertEqual(len(parsed), 1)
        p_sw = parsed[0]
        self.assertEqual(p_sw.type, "switch_case")
        self.assertEqual(p_sw.params["value"], "{{order_status}}")
        self.assertEqual(p_sw.params["op"], "contains")
        self.assertEqual(p_sw.params["save_to"], "sw_res")
        self.assertEqual(p_sw.children[0].params["case_value"], "已付款")
        self.assertEqual(len(p_sw.else_children), 1)

        wf_empty = Workflow(
            id="wf_sw_empty",
            name="EmptySwitch",
            steps=[WorkflowStep(type="switch_case", name="空分支", params={"value": ""})],
            webhook_token="tok_test",
            created_at="2026-01-01 00:00:00",
            updated_at="2026-01-01 00:00:00",
        )
        diag = diagnose_workflow(wf_empty)
        codes = {it["code"] for it in diag["issues"]}
        self.assertIn("SWITCH_EMPTY_VALUE", codes)
        self.assertIn("SWITCH_EMPTY_CASES", codes)


class Phase2EventTriggerTests(unittest.TestCase):
    def test_legacy_schedule_revision_digest_unchanged(self):
        sch = Schedule(
            id="sch_legacy",
            workflow_id="wf_1",
            name="OldCron",
            enabled=True,
            trigger_type="cron",
            cron_expr="0 9 * * *",
            interval_seconds=None,
            run_at=None,
            variables={},
            prevent_overlap=True,
            max_retries=0,
            timezone="",
            catch_up_missed=False,
            version_id="",
            created_at="2026-01-01 00:00:00",
            updated_at="2026-01-01 00:00:00",
        )
        legacy_fields = {
            "workflow_id", "name", "enabled", "trigger_type", "cron_expr",
            "interval_seconds", "run_at", "variables", "prevent_overlap",
            "max_retries", "updated_at",
        }
        expected_payload = sch.model_dump(mode="json", include=legacy_fields)
        expected_hash = hashlib.sha256(
            json.dumps(expected_payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        self.assertEqual(schedule_revision(sch), expected_hash)

    def test_validate_event_schedules(self):
        with self.assertRaises(ValueError):
            validate_schedule(ScheduleCreate(workflow_id="wf", name="fw", trigger_type="file_watch", event_config={"directory": "relative/dir"}))
        with self.assertRaises(ValueError):
            validate_schedule(ScheduleCreate(workflow_id="wf", name="ww", trigger_type="window_watch", event_config={}))
        with tempfile.TemporaryDirectory() as tmp:
            validate_schedule(
                ScheduleCreate(
                    workflow_id="wf", name="fw", trigger_type="file_watch",
                    event_config={"directory": tmp, "pattern": "*.xlsx", "cooldown_sec": 2},
                )
            )
            validate_schedule(
                ScheduleCreate(
                    workflow_id="wf", name="ww", trigger_type="window_watch",
                    event_config={"title_pattern": "Save As", "cooldown_sec": 3},
                )
            )

    def test_file_watch_baseline_temp_filter_stability_and_ledger(self):
        wf = db.create_workflow(WorkflowCreate(name="文件监听测试流程", steps=[]))
        with tempfile.TemporaryDirectory() as tmp:
            existing = Path(tmp) / "already_here.csv"
            existing.write_text("old", encoding="utf-8")

            sch = db.create_schedule(
                ScheduleCreate(
                    workflow_id=wf.id,
                    name="目录落地监听",
                    enabled=True,
                    trigger_type="file_watch",
                    event_config={"directory": tmp, "pattern": "*.csv", "cooldown_sec": 1, "var_name": "csv_path"},
                )
            )
            mgr = ScheduleManager()
            captured: list[dict] = []

            def _fake_start(workflow, override_vars=None, trigger_type="", schedule_occurrence=None, **_kwargs):
                run_id = db.create_scheduled_run(
                    schedule_occurrence[0],
                    schedule_occurrence[1],
                    schedule_occurrence[2],
                    schedule_occurrence[3],
                    workflow.id,
                    workflow.name,
                    trigger_type,
                    0,
                    dict(override_vars or {}),
                )
                captured.append({"run_id": run_id, "vars": dict(override_vars or {}), "trigger": trigger_type})
                return run_id

            with patch("app.core.scheduler.runner.start_workflow_async", side_effect=_fake_start):
                mgr._register_event_watch(sch)
                # Baseline must NOT trigger on existing file
                self.assertEqual(mgr._poll_event_watches_once(), [])
                self.assertEqual(len(captured), 0)

                # Temp download files must be ignored
                (Path(tmp) / "report.csv.crdownload").write_text("partial", encoding="utf-8")
                (Path(tmp) / "~$report.csv").write_text("lock", encoding="utf-8")
                mgr._poll_event_watches_once()
                mgr._poll_event_watches_once()
                self.assertEqual(len(captured), 0)

                # Real new file: 1st poll stages pending, 2nd stable poll fires
                target = Path(tmp) / "orders.csv"
                target.write_text("id,name\n1,test\n", encoding="utf-8")
                self.assertEqual(mgr._poll_event_watches_once(), [])
                fired = mgr._poll_event_watches_once()
                self.assertEqual(len(fired), 1)
                self.assertEqual(captured[0]["vars"]["trigger_filename"], "orders.csv")
                self.assertEqual(captured[0]["vars"]["csv_path"], str(target.resolve()))
                self.assertTrue(captured[0]["trigger"].startswith("event:file_watch:"))

                # Recovery check ignores dynamic trigger_* and custom var_name keys
                recs = db.list_recoverable_scheduled_runs()
                mine = [r for r in recs if r["run_id"] == fired[0]]
                self.assertEqual(len(mine), 1)
                self.assertEqual(mine[0]["recovery_error"], "")

    def test_window_watch_edge_triggered_refire(self):
        wf = db.create_workflow(WorkflowCreate(name="窗口弹出测试流程", steps=[]))
        sch = db.create_schedule(
            ScheduleCreate(
                workflow_id=wf.id,
                name="弹窗监听",
                enabled=True,
                trigger_type="window_watch",
                event_config={"title_pattern": "审批提醒", "cooldown_sec": 2, "var_name": "alert_win"},
            )
        )
        mgr = ScheduleManager()
        captured: list[dict] = []

        def _fake_start(_wf, override_vars=None, trigger_type="", **_kwargs):
            captured.append({"vars": dict(override_vars or {}), "trigger": trigger_type})
            return f"run_{len(captured)}"

        win_seq = iter([
            [{"hwnd": 1001, "title": "审批提醒 - 系统", "process": "erp.exe"}],  # seed baseline (suppressed)
            [{"hwnd": 1001, "title": "审批提醒 - 系统", "process": "erp.exe"}],  # still open
            [{"hwnd": 1002, "title": "审批提醒 - 新窗口", "process": "erp.exe"}],  # new hwnd fires
            [{"hwnd": 1002, "title": "审批提醒 - 新窗口", "process": "erp.exe"}],  # still open, no duplicate
            [],  # closed
            [{"hwnd": 1002, "title": "审批提醒 - 再次弹出", "process": "erp.exe"}],  # re-opened after cooldown fires
        ])
        with (
            patch("app.core.scheduler._list_windows_for_watch", side_effect=lambda *_, **__: next(win_seq)),
            patch("app.core.scheduler.runner.start_workflow_async", side_effect=_fake_start),
            patch("app.core.scheduler.time.monotonic", side_effect=[0.0, 1.0, 2.0, 3.0, 4.0, 10.0]),
        ):
            mgr._register_event_watch(sch)
            self.assertEqual(len(captured), 0)
            mgr._poll_event_watches_once()
            self.assertEqual(len(captured), 0)
            mgr._poll_event_watches_once()
            self.assertEqual(len(captured), 1)
            self.assertEqual(captured[0]["vars"]["trigger_window_hwnd"], 1002)
            self.assertEqual(captured[0]["vars"]["alert_win"], "审批提醒 - 新窗口")
            mgr._poll_event_watches_once()
            self.assertEqual(len(captured), 1)
            mgr._poll_event_watches_once()
            self.assertEqual(len(captured), 1)
            mgr._poll_event_watches_once()
            self.assertEqual(len(captured), 2)
            self.assertEqual(captured[1]["vars"]["trigger_window_title"], "审批提醒 - 再次弹出")

    def test_window_watch_fire_if_present_is_deferred_off_registration(self):
        wf = db.create_workflow(WorkflowCreate(name="窗口现存触发延迟测试", steps=[]))
        sch = db.create_schedule(
            ScheduleCreate(
                workflow_id=wf.id,
                name="现存窗口触发",
                enabled=True,
                trigger_type="window_watch",
                event_config={"title_pattern": "目标弹窗", "fire_if_present": True, "cooldown_sec": 2},
            )
        )
        mgr = ScheduleManager()
        captured: list[dict] = []

        def _fake_start(_wf, override_vars=None, trigger_type="", **_kwargs):
            captured.append({"vars": dict(override_vars or {}), "trigger": trigger_type})
            return f"run_{len(captured)}"

        with (
            patch("app.core.scheduler._list_windows_for_watch", return_value=[{"hwnd": 2001, "title": "目标弹窗", "process": "app.exe"}]),
            patch("app.core.scheduler.runner.start_workflow_async", side_effect=_fake_start),
            patch.object(mgr, "_ensure_event_thread"),
        ):
            mgr._register_event_watch(sch)
            # Must NOT fire synchronously during registration (HTTP POST/PUT path)
            self.assertEqual(len(captured), 0)
            # Fires cleanly on first background poll tick
            fired = mgr._poll_event_watches_once()
            self.assertEqual(len(fired), 1)
            self.assertEqual(len(captured), 1)
            self.assertEqual(captured[0]["vars"]["trigger_window_hwnd"], 2001)


class Phase2AuditRegressionTests(unittest.TestCase):
    def test_disabled_try_and_switch_default_emit_valid_python_and_round_trip(self):
        try_step = WorkflowStep(
            type="try_catch",
            name="全禁用Try",
            params={"error_var": "err"},
            children=[WorkflowStep(type="log_message", name="停用日志", enabled=False, params={"message": "skip"})],
            else_children=[WorkflowStep(type="log_message", name="补偿", params={"message": "recover"})],
        )
        sw_step = WorkflowStep(
            type="switch_case",
            name="全禁用Default",
            params={"value": "{{x}}", "op": "equals", "save_to": "sw"},
            children=[WorkflowStep(type="log_message", name="命中", params={"message": "ok", "case_value": "1"})],
            else_children=[WorkflowStep(type="log_message", name="停用兜底", enabled=False, params={"message": "none"})],
        )
        for original in (try_step, sw_step):
            code = steps_to_python([original])
            ast.parse(code)
            ok, parsed, err, err_line = python_to_steps(code, [original])
            self.assertTrue(ok, msg=f"{original.type} parse failed at {err_line}: {err}\n{code}")
            self.assertEqual(len(parsed), 1)
            self.assertEqual(parsed[0].type, original.type)

    def test_rehearsal_classifies_file_ops_and_phase2_containers(self):
        from app.core.rehearsal import preview_workflow

        wf = WorkflowCreate(
            name="预演分类测试",
            steps=[
                WorkflowStep(type="file_ops", name="读表", params={"op": "read_text", "path": "a.xlsx"}),
                WorkflowStep(type="switch_case", name="分流", params={"value": "{{x}}"}),
                WorkflowStep(type="try_catch", name="容错", params={"error_var": "e"}),
                WorkflowStep(type="wait_any", name="竞态", params={"timeout_sec": 5}),
                WorkflowStep(type="window_control", name="文件框", params={"action": "file_dialog", "file_path": "a.txt"}),
            ],
        )
        preview = preview_workflow(wf)
        effect_keys = set(preview["effects"].keys())
        self.assertIn("files", effect_keys)
        self.assertNotIn("unknown", effect_keys)

    def test_uia_probe_skips_native_when_no_window_filter(self):
        eng = UIAEngine()
        fake_native = MagicMock()
        fake_native.uia_probe_control.return_value = True
        with (
            patch.object(UIAEngine, "_load_native_uia", return_value=fake_native),
            patch.object(UIAEngine, "_find_control_in_thread", return_value=MagicMock()),
        ):
            ok = eng.probe_control_exists(control_name="确定")
        fake_native.uia_probe_control.assert_not_called()
        self.assertTrue(ok)


if __name__ == "__main__":
    unittest.main()
