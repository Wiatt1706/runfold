import unittest
from unittest.mock import Mock, patch

from app.core import diagnostics
from app.core.code_sync import python_to_steps, steps_to_python
from app.core.web_engine import WebSession
from app.core.workflow_planner import plan_workflow
from app.models import WorkflowCreate, WorkflowStep


class BrowserFlowTests(unittest.TestCase):
    def test_fullscreen_plan_and_round_trip(self):
        ask = Mock()
        first = plan_workflow("全屏打开 https://example.com", [], ask, home=True)
        ask.assert_not_called()
        self.assertEqual(first["steps"][0].params["window_state"], "fullscreen")
        steps = [WorkflowStep(type="web_connect", params={"window_state": "maximized"}), *first["steps"]]
        ok, result, error, _ = python_to_steps(steps_to_python(steps), [])
        self.assertTrue(ok, error)
        self.assertEqual([s.params["window_state"] for s in result], ["maximized", "fullscreen"])

    def test_run_suggestion_never_executes_or_accepts_a_model_id(self):
        ask = Mock(return_value={"run_name": "日报", "id": "fake"})
        self.assertEqual(plan_workflow("请帮我运行「日报」", [], ask, home=True), {"run_name": "日报"})
        ask.assert_not_called()
        self.assertEqual(plan_workflow("把日报跑一遍", [], ask, home=True), {"run_name": "日报"})
        with self.assertRaises(ValueError):
            plan_workflow("把日报跑一遍", [], ask)

    def test_same_session_reused_and_window_changes_are_idempotent(self):
        w = WebSession(stealth_level="off")
        w._context = Mock()
        w._page = Mock(url="about:blank")
        w._page.is_closed.return_value = False
        w._active_mode = "cdp"
        w._connection_key = ("cdp", w.default_cdp_url)
        session = w._context.new_cdp_session.return_value
        session.send.return_value = {"windowId": 1, "bounds": {"windowState": "fullscreen"}}
        w.connect(window_state="fullscreen")
        session.send.assert_called_once_with("Browser.getWindowForTarget")
        session.detach.assert_called_once()
        w.goto("example.com")
        w._page.goto.assert_called_once_with("https://example.com", wait_until="domcontentloaded", timeout=30000)
        w._context.close.assert_not_called()

    def test_external_close_event_processed_before_navigation(self):
        w = WebSession()
        old = w._page = Mock()
        old.is_closed.return_value = False
        old.wait_for_timeout.side_effect = lambda _: setattr(old.is_closed, "return_value", True)
        replacement = Mock()
        replacement.is_closed.return_value = False
        w._context = Mock(pages=[replacement])
        w.goto("example.com")
        old.goto.assert_not_called()
        replacement.goto.assert_called_once()

    def test_reopen_preserves_profile_and_mode(self):
        w = WebSession()
        w._page = Mock()
        w._page.is_closed.return_value = True
        w._context = Mock(pages=[])
        w._context.new_page.side_effect = RuntimeError("closed")
        w._connection = dict(mode="persistent", profile_name="alternate", window_state="fullscreen")
        with patch.object(w, "connect") as connect:
            w._ensure_page()
            connect.assert_called_once_with(**w._connection)

    def test_no_browser_side_effects_for_invalid_url_or_headless_window(self):
        w = WebSession(default_headless=True)
        with patch.object(w, "connect") as connect:
            with self.assertRaises(ValueError):
                w.goto("https://", window_state="fullscreen")
            connect.assert_not_called()
        w._set_window_state("fullscreen")

    @patch.object(diagnostics, "db")
    def test_branch_local_page_diagnostics(self, db):
        db.get_all_vars_and_secrets.return_value = ({}, {})
        db.list_workflows.return_value = db.list_pools.return_value = []
        goto = WorkflowStep(type="web_goto", params={"url": "example.com"})
        click = WorkflowStep(type="web_click", params={"selector": "#go"})
        wait = WorkflowStep(type="web_wait", params={"selector": "#go", "state": "hidden"})
        def codes(steps):
            wf = WorkflowCreate(name="demo", steps=steps)
            return [i["code"] for i in diagnostics.diagnose_workflow(wf)["issues"]]
        self.assertNotIn("CHECK_WEB_TARGET", codes([goto, click]))
        self.assertIn("HIDDEN_WEB_TARGET", codes([goto, wait, click]))
        branch = WorkflowStep(type="condition_if", children=[goto], else_children=[click])
        self.assertIn("CHECK_WEB_TARGET", codes([branch]))

    def test_resolve_target_prefers_visible_candidate_over_hidden_primary(self):
        import time as _time
        w = WebSession(stealth_level="off")
        hidden_loc = Mock()
        hidden_loc.count.return_value = 1
        hidden_loc.evaluate_all.return_value = -1  # all matches hidden

        visible_node = Mock()
        visible_loc = Mock()
        visible_loc.count.return_value = 2
        visible_loc.evaluate_all.return_value = 1
        visible_loc.nth.return_value = visible_node

        page = Mock()
        page.frames = []
        page.main_frame = Mock()
        page.locator.side_effect = lambda q: hidden_loc if q == "#hidden-btn" else visible_loc

        target, _scope, cnt, used = w._resolve_target(
            page, ["#hidden-btn", ".visible-btn"], deadline=_time.monotonic() + 0.5
        )
        self.assertIs(target, visible_node)
        self.assertEqual(cnt, 2)
        self.assertEqual(used, ".visible-btn")

    def test_goto_connection_closed_gives_actionable_diagnosis(self):
        w = WebSession(stealth_level="off")
        w._context = Mock()
        w._page = Mock(url="about:blank")
        w._page.is_closed.return_value = False
        w._page.goto.side_effect = RuntimeError("Page.goto: net::ERR_CONNECTION_CLOSED at https://www.douyin.com/")
        with self.assertRaises(RuntimeError) as ctx:
            w.goto("https://www.douyin.com/")
        self.assertIn("网页连接被关闭或重置", str(ctx.exception))

    def test_settle_after_action_waits_on_same_tab_url_or_xhr(self):
        w = WebSession(stealth_level="off")
        w._context = Mock(pages=[Mock()])
        page = Mock()
        page.url = "https://example.com/search?q=1"
        with patch.object(w, "wait_for_settled") as settle:
            w._settle_after_action(page, "https://example.com/", 1, 0, 0, 3000)
            settle.assert_called_once()

    def test_click_nth_supports_xpath_inner_and_verified_click(self):
        w = WebSession(stealth_level="off", human_level="off")
        w._context = Mock(pages=[Mock()])
        page = Mock(url="https://example.com/list")
        page.is_closed.return_value = False
        w._page = page

        inner_node = Mock()
        inner_loc = Mock()
        inner_loc.count.return_value = 1
        inner_loc.evaluate_all.return_value = 0
        inner_loc.nth.return_value = inner_node

        item_loc = Mock()
        item_loc.locator.return_value = inner_loc
        all_loc = Mock()
        all_loc.nth.return_value = item_loc
        page.locator.return_value = all_loc

        with patch.object(w, "_click_verified_locator", return_value="click") as cv:
            res = w.click_nth(".card", 0, inner="//button[1]")
            item_loc.locator.assert_called_once_with("xpath=//button[1]")
            cv.assert_called_once()
            self.assertTrue(res["inner"])

    def test_extract_within_current_card_uses_parent_uid(self):
        w = WebSession(stealth_level="off", human_level="off")
        page = Mock(url="https://cn.bing.com/search?q=test")
        page.is_closed.return_value = False
        page.frames = []
        page.main_frame = Mock()
        w._page = page

        uid_card = Mock()
        uid_card.count.return_value = 1
        uid_card.first = uid_card
        child_loc = Mock()
        child_loc.count.return_value = 1
        child_loc.evaluate_all.return_value = 0
        child_node = Mock()
        child_node.inner_text.return_value = "结果标题"
        child_loc.nth.return_value = child_node
        uid_card.locator.return_value = child_loc
        page.locator.return_value = uid_card

        val = w.extract("h2 a", parent_selector="li.b_algo", parent_index=2, parent_uid="af1_2")
        page.locator.assert_called_with('[data-af-uid="af1_2"]')
        uid_card.locator.assert_called_with("h2 a")
        self.assertEqual(val, "结果标题")

    def test_all_blueprints_are_valid_diagnostic_ready_and_compilable(self):
        import ast
        from app.api.blueprints import STANDARD_BLUEPRINTS, install_all_blueprints

        installed = install_all_blueprints()
        self.assertGreaterEqual(installed["count"], len(STANDARD_BLUEPRINTS))
        for item in installed["installed"]:
            wf_dict = item["workflow"]
            wf = WorkflowCreate(
                name=wf_dict["name"],
                description=wf_dict["description"],
                category=wf_dict["category"],
                tags=wf_dict["tags"],
                mode=wf_dict["mode"],
                steps=[WorkflowStep(**s) for s in wf_dict["steps"]],
                script_code=wf_dict["script_code"],
                variables=wf_dict["variables"],
                settings=wf_dict["settings"],
            )
            diag = diagnostics.diagnose_workflow(wf, wf_dict["id"])
            if wf.name.startswith("案例08"):
                unexpected = [i for i in diag["issues"] if i["severity"] == "error" and i["code"] != "FILE_SEARCH_MISSING"]
                self.assertEqual(unexpected, [], f"{wf.name}: {unexpected}")
            else:
                self.assertEqual(diag["summary"]["errors"], 0, f"{wf.name}: {diag['issues']}")
            if wf.mode == "steps":
                py_code = steps_to_python(wf.steps)
                ast.parse(py_code)
            else:
                ast.parse(wf.script_code)

    def test_click_until_selector_adapts_one_or_two_clicks_and_hover_roundtrips(self):
        w = WebSession(stealth_level="off", human_level="off")
        w._context = Mock(pages=[Mock()])
        page = Mock(url="https://www.douyin.com/user/u1")
        page.is_closed.return_value = False
        page.frames = []
        page.main_frame = Mock()
        w._page = page

        dm_btn = Mock()
        btn_loc = Mock()
        btn_loc.count.return_value = 1
        btn_loc.evaluate_all.return_value = 0
        btn_loc.nth.return_value = dm_btn

        # Scenario A: 1st click only opens message drawer (chat_input hidden = -1), 2nd click opens single chat (= 0)
        chat_loc = Mock()
        chat_loc.count.return_value = 1
        chat_loc.evaluate_all.side_effect = lambda _js: 0 if dm_btn.click.call_count >= 2 else -1
        chat_loc.nth.return_value = Mock()

        page.locator.side_effect = lambda q: btn_loc if "私信" in q else chat_loc

        res_two = w.click(
            'button:has-text("私信")',
            until_selector='div[contenteditable="true"]',
            until_state="visible",
            until_timeout_ms=260,
            until_attempts=3,
        )
        self.assertTrue(res_two["until_satisfied"])
        self.assertEqual(res_two["attempts_used"], 2)
        self.assertEqual(dm_btn.click.call_count, 2)

        # Scenario B: 1st click immediately opens single chat -> NEVER clicks a 2nd time!
        dm_btn.click.reset_mock()
        chat_loc.evaluate_all.side_effect = lambda _js: 0 if dm_btn.click.call_count >= 1 else -1
        res_one = w.click(
            'button:has-text("私信")',
            until_selector='div[contenteditable="true"]',
            until_state="visible",
            until_timeout_ms=300,
            until_attempts=3,
        )
        self.assertTrue(res_one["until_satisfied"])
        self.assertEqual(res_one["attempts_used"], 1)
        self.assertEqual(dm_btn.click.call_count, 1)

        # Round-trip code_sync for hover + until_selector + check_web(wait_ms) + close_current
        steps = [
            WorkflowStep(
                type="web_click",
                params={
                    "selector": 'span:text-is("筛选")',
                    "action": "hover",
                    "until_selector": 'span:text-is("一天内")',
                    "until_state": "visible",
                    "until_timeout_ms": 1800,
                    "until_attempts": 2,
                },
            ),
            WorkflowStep(
                type="condition_if",
                params={
                    "cond_type": "web_element",
                    "selector": "#login-full-panel",
                    "match_mode": "visible",
                    "wait_ms": 2500,
                },
                children=[
                    WorkflowStep(type="web_switch_tab", params={"close_current": True}),
                ],
            ),
        ]
        py = steps_to_python(steps)
        ok, parsed, err, _ = python_to_steps(py, [])
        self.assertTrue(ok, err)
        self.assertEqual(parsed[0].params["action"], "hover")
        self.assertEqual(parsed[0].params["until_selector"], 'span:text-is("一天内")')
        self.assertEqual(parsed[0].params["until_timeout_ms"], 1800)
        self.assertEqual(parsed[0].params["until_attempts"], 2)
        self.assertEqual(parsed[1].params["match_mode"], "visible")
        self.assertEqual(parsed[1].params["wait_ms"], 2500)
        self.assertTrue(parsed[1].children[0].params["close_current"])

    def test_contenteditable_input_uses_real_typing_instead_of_dom_fill(self):
        w = WebSession(stealth_level="balanced", human_level="off")
        page = Mock(url="https://www.douyin.com/user/u1")
        page.is_closed.return_value = False
        page.frames = []
        page.main_frame = Mock()
        w._page = page

        editor = Mock()
        editor.evaluate.side_effect = [True, True]  # focused=True, isContentEditable=True
        loc = Mock()
        loc.count.return_value = 1
        loc.evaluate_all.return_value = 0
        loc.nth.return_value = editor
        page.locator.return_value = loc

        res = w.input_text('div[contenteditable="true"]', "老板您好，思域还在吗？", input_mode="fill", clear_before=True)
        self.assertEqual(res["input_mode"], "type")
        editor.fill.assert_not_called()
        editor.press_sequentially.assert_called_once()

    def test_douyin_two_layer_loop_end_to_end_without_ai(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from app import database
        from app.core.runner import WorkflowRunner
        from app.core.script_sdk import ExecutionContext
        from app.models import DataPoolCreate, WorkflowSettings

        with TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            with (
                patch.object(database, "DB_PATH", tmp / "douyin.db"),
                patch.object(database, "SECRET_KEY_PATH", tmp / "key"),
            ):
                test_db = database.Database()
                try:
                    with (
                        patch("app.core.runner.db", test_db),
                        patch("app.core.step_executor.db", test_db),
                        patch("app.core.script_sdk.db", test_db),
                    ):
                        # 1) Cycle configuration table with 2 car models & matching scripts
                        test_db.create_pool(
                            DataPoolCreate(
                                name="车型配置清单",
                                mode="cycle",
                                initial_items=[
                                    {"车型": "22年本田思域", "话术": "思域老板您好，车还在吗？"},
                                    {"车型": "23年大众迈腾", "话术": "迈腾车主您好，诚心看车！"},
                                ],
                            )
                        )

                        # 2) Fake multi-tab Playwright browser simulating Douyin search -> video modal -> profile new tab -> DM
                        search_tab = Mock()
                        search_tab.is_closed.return_value = False
                        search_tab.url = "https://www.douyin.com/"
                        search_tab.title.return_value = "抖音"
                        search_tab.frames = []
                        search_tab.main_frame = Mock()

                        open_tabs = [search_tab]
                        w = WebSession(stealth_level="off", human_level="off")
                        w._verify_hit = Mock(return_value={"ok": True, "box": {"x": 10, "y": 10, "width": 80, "height": 30}})
                        w._active_mode = "cdp"
                        w._connection_key = ("cdp", w.default_cdp_url)
                        w._context = Mock()
                        type(w._context).pages = property(lambda _self: list(open_tabs))
                        w._page = search_tab

                        sent_messages: list[tuple[str, str, str]] = []
                        current_search_kw = {"kw": ""}
                        active_profile = {"user": "", "dm_clicks": 0, "draft": ""}

                        # Hidden login panel in DOM (must NOT trigger remote login takeover when match_mode='visible'!)
                        hidden_login_loc = Mock()
                        hidden_login_loc.count.return_value = 1
                        hidden_login_loc.evaluate_all.return_value = -1

                        def make_visible_loc(node):
                            loc = Mock()
                            loc.count.return_value = 1
                            loc.evaluate_all.return_value = 0
                            loc.nth.return_value = node
                            loc.first = node
                            return loc

                        search_input_node = Mock()
                        search_input_node.evaluate.side_effect = lambda js, *a: False if "isContentEditable" in js else True

                        def on_search_fill(val, **_kw):
                            current_search_kw["kw"] = val
                            search_tab.url = f"https://www.douyin.com/jingxuan/search/{val}"

                        search_input_node.press_sequentially.side_effect = lambda val, **_kw: on_search_fill(val)
                        filter_node = Mock()
                        today_node = Mock()

                        def open_author_tab(**_kw):
                            user_id = f"{current_search_kw['kw']}_user_{ctx.vars.get('card_index')}"
                            active_profile["user"] = user_id
                            active_profile["dm_clicks"] = 0
                            active_profile["draft"] = ""
                            prof_tab = Mock()
                            closed_state = {"v": False}
                            prof_tab.is_closed.side_effect = lambda: closed_state["v"]
                            prof_tab.close.side_effect = lambda: (
                                closed_state.__setitem__("v", True),
                                open_tabs.remove(prof_tab) if prof_tab in open_tabs else None,
                            )
                            prof_tab.url = f"https://www.douyin.com/user/{user_id}"
                            prof_tab.title.return_value = user_id
                            prof_tab.frames = []
                            prof_tab.main_frame = Mock()

                            dm_button = Mock()

                            def click_dm(**_k):
                                active_profile["dm_clicks"] += 1

                            dm_button.click.side_effect = click_dm

                            dm_editor = Mock()
                            dm_editor.evaluate.side_effect = lambda js, *a: True

                            def type_dm(txt, **_k):
                                if txt:
                                    active_profile["draft"] = txt

                            dm_editor.press_sequentially.side_effect = type_dm
                            prof_tab.keyboard.press.side_effect = lambda key: (
                                sent_messages.append((current_search_kw["kw"], active_profile["user"], active_profile["draft"]))
                                if key == "Enter" and active_profile["draft"]
                                else None
                            )

                            # Odd videos require 2 clicks on 私信 to open single chat; even videos open on 1st click!
                            need_clicks = 2 if (int(ctx.vars.get("card_index") or 1) % 2 == 1) else 1
                            dm_box_loc = Mock()
                            dm_box_loc.count.return_value = 1
                            dm_box_loc.evaluate_all.side_effect = (
                                lambda _js: 0 if active_profile["dm_clicks"] >= need_clicks else -1
                            )
                            dm_box_loc.nth.return_value = dm_editor

                            def prof_locator(sel):
                                if "私信" in sel:
                                    return make_visible_loc(dm_button)
                                return dm_box_loc

                            prof_tab.locator.side_effect = prof_locator
                            open_tabs.append(prof_tab)

                        author_link_node = Mock()
                        author_link_node.click.side_effect = open_author_tab

                        def search_locator(sel):
                            if "login" in sel:
                                return hidden_login_loc
                            if "searchbar-input" in sel:
                                return make_visible_loc(search_input_node)
                            if "筛选" in sel or "一天内" in sel:
                                return make_visible_loc(filter_node if "筛选" in sel else today_node)
                            if "/user/" in sel:
                                return make_visible_loc(author_link_node)
                            return make_visible_loc(Mock())

                        search_tab.locator.side_effect = search_locator
                        search_tab.goto.side_effect = lambda u, **_kw: setattr(search_tab, "url", u) or Mock(status=200)
                        search_tab.go_back.side_effect = lambda **_kw: setattr(
                            search_tab, "url", f"https://www.douyin.com/jingxuan/search/{current_search_kw['kw']}"
                        )

                        def fake_query_items(_sel):
                            kw = current_search_kw["kw"]
                            return [
                                {
                                    "index": i,
                                    "dom_index": i,
                                    "uid": f"uid_{kw}_{i}",
                                    "text": f"{kw}_视频{i + 1}",
                                    "href": "",
                                    "did": f"vid_{kw}_{i}",
                                    "attrs": {},
                                    "visible": True,
                                    "left": 100 + i * 200,
                                    "top": 220,
                                    "width": 180,
                                    "height": 300,
                                    "fingerprint": f"fp_{kw}_{i}",
                                }
                                for i in range(3)
                            ]

                        def fake_click_nth(_sel, index, **_kw):
                            # Clicking a video card on Douyin pushes ?modal_id=... onto search_tab!
                            search_tab.url = f"https://www.douyin.com/jingxuan/search/{current_search_kw['kw']}?modal_id={index}"
                            return {"index": index, "opened_new_tab": False, "url": search_tab.url}

                        w.query_list_items = Mock(side_effect=fake_query_items)
                        w.click_nth = Mock(side_effect=fake_click_nth)

                        ctx = ExecutionContext("run_dy", {}, {}, Mock(), Mock(), Mock(), w, Mock(), lambda *a: None, lambda: None)
                        ctx.sleep = Mock()

                        # Reject video #2 on each car model via mobile approval (`on_reject='skip_item'`), approve #1 and #3!
                        approval_decisions = [
                            {"approved": True},
                            {"approved": False},
                            {"approved": True},
                            {"approved": True},
                            {"approved": False},
                            {"approved": True},
                        ]

                        wf_steps = [
                            WorkflowStep(
                                type="condition_if",
                                params={"cond_type": "web_element", "selector": "#login-full-panel", "match_mode": "visible", "wait_ms": 300},
                                children=[WorkflowStep(type="human_approval", params={"title": "登录协助", "approval_type": "remote_takeover"})],
                            ),
                            WorkflowStep(
                                type="loop",
                                params={"loop_mode": "data_pool", "pool_name": "车型配置清单", "single_pass": True, "item_var": "row", "max_items": 50},
                                children=[
                                    WorkflowStep(type="web_goto", params={"url": "https://www.douyin.com/"}),
                                    WorkflowStep(
                                        type="web_input",
                                        params={"selector": '[data-e2e="searchbar-input"]', "text": "{{row.车型}}", "input_mode": "type", "press_enter": True},
                                    ),
                                    WorkflowStep(
                                        type="web_click",
                                        params={"selector": 'span:text-is("筛选")', "action": "hover", "until_selector": 'span:text-is("一天内")'},
                                    ),
                                    WorkflowStep(type="web_click", params={"selector": 'span:text-is("一天内")'}),
                                    WorkflowStep(
                                        type="loop_list",
                                        params={
                                            "source_mode": "web_cards",
                                            "selector": ".video-card",
                                            "max_items": 3,
                                            "dedupe": True,
                                            "auto_scroll": False,
                                            "return_mode": "auto",
                                        },
                                        children=[
                                            WorkflowStep(type="web_click", params={"selector": 'a[href*="/user/"]'}),
                                            WorkflowStep(
                                                type="web_click",
                                                params={
                                                    "selector": 'button:has-text("私信")',
                                                    "until_selector": 'div[contenteditable="true"]',
                                                    "until_timeout_ms": 300,
                                                    "until_attempts": 3,
                                                },
                                            ),
                                            WorkflowStep(
                                                type="web_input",
                                                params={
                                                    "selector": 'div[contenteditable="true"]',
                                                    "text": "{{loops.0.row.话术}}",
                                                    "input_mode": "type",
                                                    "press_enter": False,
                                                },
                                            ),
                                            WorkflowStep(
                                                type="human_approval",
                                                params={"title": "审批发送", "approval_type": "confirm", "on_reject": "skip_item"},
                                            ),
                                            WorkflowStep(
                                                type="web_input",
                                                params={
                                                    "selector": 'div[contenteditable="true"]',
                                                    "text": "",
                                                    "input_mode": "type",
                                                    "clear_before": False,
                                                    "press_enter": True,
                                                },
                                            ),
                                        ],
                                    ),
                                ],
                            ),
                        ]

                        with patch("app.core.script_sdk.approval_manager.request_approval", side_effect=approval_decisions) as apr_mock:
                            WorkflowRunner()._run_steps_list(wf_steps, ctx, WorkflowSettings(default_delay_ms=0), None, lambda *a: None)
                            # Hidden login modal was ignored -> only 6 DM approvals (2 car models * 3 videos), 0 login approvals!
                            self.assertEqual(apr_mock.call_count, 6)

                        # Exactly 4 DMs sent (videos #1 and #3 for each of the 2 car models; rejected #2 was skipped cleanly!)
                        self.assertEqual(
                            sent_messages,
                            [
                                ("22年本田思域", "22年本田思域_user_1", "思域老板您好，车还在吗？"),
                                ("22年本田思域", "22年本田思域_user_3", "思域老板您好，车还在吗？"),
                                ("23年大众迈腾", "23年大众迈腾_user_1", "迈腾车主您好，诚心看车！"),
                                ("23年大众迈腾", "23年大众迈腾_user_3", "迈腾车主您好，诚心看车！"),
                            ],
                        )
                        # Zero leaked profile tabs — only the original search_tab remains open and modal was closed via go_back!
                        self.assertEqual(open_tabs, [search_tab])
                        self.assertNotIn("modal_id=", search_tab.url)
                        # Cycle config pool still has all 2 rows available for tomorrow's run!
                        self.assertEqual(ctx.pool.remaining("车型配置清单"), 2)
                finally:
                    test_db.close_pooled_connections()

    def test_zero_config_step_coupling_retriggers_predecessor_when_next_target_missing(self):
        from app.core.runner import WorkflowRunner
        from app.core.script_sdk import ExecutionContext
        from app.models import WorkflowSettings

        w = WebSession(stealth_level="off", human_level="off")
        page = Mock(url="https://app.example.com/profile")
        page.is_closed.return_value = False
        page.frames = []
        page.main_frame = Mock()
        w._context = Mock(pages=[page])
        w._page = page

        trigger_btn = Mock()
        trigger_loc = Mock()
        trigger_loc.count.return_value = 1
        trigger_loc.evaluate_all.return_value = 0
        trigger_loc.nth.return_value = trigger_btn

        # 1st click on #open-panel does NOT reveal #panel-input; 2nd click (triggered by coupling!) reveals it.
        editor_node = Mock()
        editor_node.evaluate.side_effect = lambda js, *a: False if "isContentEditable" in js else True
        editor_loc = Mock()
        editor_loc.count.return_value = 1
        editor_loc.evaluate_all.side_effect = lambda _js: 0 if trigger_btn.click.call_count >= 2 else -1
        editor_loc.nth.return_value = editor_node

        page.locator.side_effect = lambda q: trigger_loc if "open-panel" in q else editor_loc

        ctx = ExecutionContext("run_coupling", {}, {}, Mock(), Mock(), Mock(), w, Mock(), lambda *a: None, lambda: None)
        ctx.sleep = Mock()

        # Notice: NO until_selector and NO explicit precondition — pure generic [web_click, web_input]!
        steps = [
            WorkflowStep(name="展开面板", type="web_click", params={"selector": "#open-panel"}),
            WorkflowStep(name="填写内容", type="web_input", params={"selector": "#panel-input", "text": "hello"}),
        ]
        WorkflowRunner()._run_steps_list(
            steps,
            ctx,
            WorkflowSettings(default_delay_ms=0, step_coupling=True, step_coupling_retries=2),
            None,
            lambda *a: None,
        )
        self.assertEqual(trigger_btn.click.call_count, 2)
        editor_node.fill.assert_called_once_with("hello", timeout=10000)

    def test_explicit_precondition_blocks_execution_and_commit_predecessor_never_retriggers(self):
        from app.core.runner import WorkflowRunner
        from app.core.script_sdk import ExecutionContext
        from app.models import WorkflowSettings

        w = WebSession(stealth_level="off", human_level="off")
        page = Mock(url="https://app.example.com/home")
        page.is_closed.return_value = False
        page.frames = []
        page.main_frame = Mock()
        w._context = Mock(pages=[page])
        w._page = page

        # 1) Explicit precondition (web_url) blocks execution before step runs
        btn = Mock()
        loc = Mock()
        loc.count.return_value = 1
        loc.evaluate_all.return_value = 0
        loc.nth.return_value = btn
        page.locator.return_value = loc

        ctx = ExecutionContext("run_pre", {}, {}, Mock(), Mock(), Mock(), w, Mock(), lambda *a: None, lambda: None)
        ctx.sleep = Mock()
        gated_step = WorkflowStep(
            name="详情页操作",
            type="web_click",
            params={
                "selector": "#act",
                "precondition": {"kind": "web_url", "value": "/detail", "timeout_sec": 0, "on_fail": "fail"},
            },
        )
        with self.assertRaisesRegex(RuntimeError, "前置条件未满足"):
            WorkflowRunner()._run_steps_list([gated_step], ctx, WorkflowSettings(default_delay_ms=0), None, lambda *a: None)
        btn.click.assert_not_called()

        # 2) Commit/send predecessor must NEVER be implicitly re-triggered (zero accidental double-send!)
        send_step = WorkflowStep(name="点击发送消息", type="web_click", params={"selector": "#send-btn"})
        self.assertFalse(
            WorkflowRunner._is_safe_predecessor(
                {"step": send_step, "opened_new_tab": False, "url_changed": False},
                WorkflowSettings(step_coupling=True),
                guarded=False,
            )
        )

    def test_resolve_target_prefers_unoccluded_foreground_modal_over_occluded_background(self):
        w = WebSession(stealth_level="off", human_level="off")
        page = Mock(url="https://www.douyin.com/jingxuan/search/demo?modal_id=123")
        page.is_closed.return_value = False
        page.frames = []
        page.main_frame = Mock()

        bg_loc = Mock()
        bg_loc.count.return_value = 1
        bg_loc.evaluate_all.return_value = {"idx": 0, "status": "occluded"}
        bg_node = Mock(name="bg_self_profile")
        bg_loc.nth.return_value = bg_node

        modal_loc = Mock()
        modal_loc.count.return_value = 1
        modal_loc.evaluate_all.return_value = {"idx": 0, "status": "top"}
        modal_node = Mock(name="modal_author_link")
        modal_loc.nth.return_value = modal_node

        page.locator.side_effect = lambda sel: bg_loc if "bg" in sel else modal_loc

        target, _label, _cnt, used_sel = w._resolve_target(
            page,
            ["a.bg-self", "a.modal-author"],
            deadline=0.0,
        )
        self.assertIs(target, modal_node)
        self.assertEqual(used_sel, "a.modal-author")

    def test_settle_after_action_catches_new_tab_even_when_tracking_xhr_fires_first(self):
        w = WebSession(stealth_level="off", human_level="off")
        old_page = Mock(url="https://www.douyin.com/jingxuan/search/demo?modal_id=123")
        old_page.is_closed.return_value = False
        new_page = Mock(url="https://www.douyin.com/user/MS4wLjABAAAA_author")
        new_page.is_closed.return_value = False

        ctx = Mock()
        call_no = {"n": 0}

        def _pages_prop():
            call_no["n"] += 1
            if call_no["n"] == 1:
                # Tracking XHR fires immediately before the new tab is spawned
                w._req_seq += 1
                return [old_page]
            if call_no["n"] >= 3:
                return [old_page, new_page]
            return [old_page]

        type(ctx).pages = property(lambda _self: _pages_prop())
        w._context = ctx
        w._page = old_page
        w.wait_for_settled = Mock()

        opened = w._settle_after_action(
            old_page,
            url_before=old_page.url,
            pages_before=1,
            events_before=0,
            req_seq_before=0,
            remaining_ms=3000,
        )
        self.assertTrue(opened)
        self.assertIs(w._page, new_page)

    def test_input_text_empty_string_with_press_enter_skips_typing_and_presses_enter(self):
        w = WebSession(stealth_level="balanced", human_level="off")
        page = Mock(url="https://www.douyin.com/user/MS4wLjABAAAA_author")
        page.is_closed.return_value = False
        page.frames = []
        page.main_frame = Mock()
        page.keyboard = Mock()

        editor_node = Mock()
        editor_node.evaluate.return_value = True
        loc = Mock()
        loc.count.return_value = 1
        loc.evaluate_all.return_value = {"idx": 0, "status": "top"}
        loc.nth.return_value = editor_node
        page.locator.return_value = loc

        w._context = Mock(pages=[page])
        w._page = page
        w._settle_after_action = Mock(return_value=False)

        res = w.input_text(
            '[contenteditable="true"]',
            "",
            input_mode="type",
            clear_before=False,
            press_enter=True,
        )
        self.assertEqual(res["length"], 0)
        editor_node.press_sequentially.assert_not_called()
        editor_node.fill.assert_not_called()
        page.keyboard.press.assert_called_with("Enter")

    def test_click_until_selector_is_idempotent_when_target_already_visible(self):
        w = WebSession(stealth_level="off", human_level="off")
        page = Mock(url="https://www.douyin.com/jingxuan/search/demo?modal_id=123")
        page.is_closed.return_value = False
        page.frames = []
        page.main_frame = Mock()

        avatar_btn = Mock()
        drawer_author = Mock()

        avatar_loc = Mock()
        avatar_loc.count.return_value = 1
        avatar_loc.evaluate_all.return_value = {"idx": 0, "status": "top"}
        avatar_loc.nth.return_value = avatar_btn

        drawer_loc = Mock()
        drawer_loc.count.return_value = 1
        drawer_loc.evaluate_all.return_value = {"idx": 0, "status": "top"}
        drawer_loc.nth.return_value = drawer_author

        page.locator.side_effect = lambda sel: drawer_loc if "粉丝" in sel else avatar_loc
        w._context = Mock(pages=[page])
        w._page = page

        res = w.click(
            '//a[contains(@href, "/user/MS4w") and .//img]',
            until_selector='//a[contains(@href, "/user/MS4w") and ancestor::*[contains(., "粉丝")]]',
            until_state="visible",
            until_timeout_ms=500,
            until_attempts=2,
        )
        self.assertTrue(res["until_satisfied"])
        self.assertTrue(res["already_satisfied"])
        self.assertEqual(res["attempts_used"], 0)
        avatar_btn.click.assert_not_called()
