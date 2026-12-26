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

    def test_return_to_list_page_dismisses_same_path_modal_via_escape_and_guards_replace_state_overshoot(self):
        # Case 1: Same-path modal (?modal_id=...) closed in-place by Escape without calling go_back()
        w = WebSession(stealth_level="off", human_level="off")
        list_url = "https://www.douyin.com/jingxuan/search/22%E5%B9%B4%E6%9C%AC%E7%94%B0%E6%80%9D%E5%9F%9F?type=general"
        modal_url = list_url + "&modal_id=7302303701010500873"
        list_page = Mock(url=modal_url)
        list_page.is_closed.return_value = False
        list_page.keyboard = Mock()
        list_page.keyboard.press.side_effect = lambda key: setattr(list_page, "url", list_url) if key == "Escape" else None
        extra_tab = Mock(url="https://www.douyin.com/user/MS4w_author")
        extra_tab.is_closed.return_value = False

        w._context = Mock(pages=[list_page, extra_tab])
        w._page = extra_tab
        w.wait_for_settled = Mock()

        res = w.return_to_list_page(
            list_page,
            return_mode="auto",
            known_pages={list_page},
            list_url_before=list_url,
        )
        self.assertEqual(res["closed_tabs"], 1)
        self.assertTrue(res["dismissed_modal"])
        self.assertFalse(res["went_back"])
        list_page.go_back.assert_not_called()
        self.assertEqual(list_page.url, list_url)

        # Case 2: If Escape doesn't dismiss and go_back() overshoots to homepage (replaceState), auto-recover to list_url
        list_page2 = Mock(url=modal_url)
        list_page2.is_closed.return_value = False
        list_page2.keyboard = Mock()
        list_page2.go_back.side_effect = lambda **_kw: setattr(list_page2, "url", "https://www.douyin.com/")
        list_page2.goto.side_effect = lambda u, **_kw: setattr(list_page2, "url", u)
        w._context = Mock(pages=[list_page2])
        w._page = list_page2

        res2 = w.return_to_list_page(
            list_page2,
            return_mode="auto",
            known_pages={list_page2},
            list_url_before=list_url,
        )
        self.assertTrue(res2["went_back"])
        list_page2.goto.assert_called_once_with(list_url, wait_until="domcontentloaded", timeout=15000)
        self.assertEqual(list_page2.url, list_url)

    def test_code_sync_roundtrips_precondition_input_candidates_and_approval_on_reject(self):
        steps = [
            WorkflowStep(
                type="web_click",
                params={
                    "selector": 'button:has-text("私信")',
                    "selector_candidates": ['span:text-is("私信")'],
                    "until_selector": 'div[contenteditable="true"]',
                    "until_state": "visible",
                    "until_timeout_ms": 2400,
                    "until_attempts": 3,
                    "precondition": {"kind": "web_url", "value": "/user/MS4w", "timeout_sec": 10, "on_fail": "retry_prev"},
                },
            ),
            WorkflowStep(
                type="web_input",
                params={
                    "selector": '[data-e2e="im-input"] [contenteditable="true"]',
                    "selector_candidates": ['div[contenteditable="true"]'],
                    "text": "{{loops.0.row.script}}",
                    "input_mode": "type",
                    "clear_before": True,
                    "press_enter": False,
                    "precondition": {"kind": "web_url", "value": "/user/MS4w", "timeout_sec": 6, "on_fail": "fail"},
                },
            ),
            WorkflowStep(
                type="human_approval",
                params={
                    "title": "确认发送？",
                    "prompt": "拒绝跳过",
                    "approval_type": "confirm",
                    "capture_mode": "full_screen",
                    "on_reject": "skip_item",
                    "save_to": "dm_ok",
                },
            ),
        ]
        py = steps_to_python(steps)
        ok, parsed, err, _ = python_to_steps(py, [])
        self.assertTrue(ok, err)
        self.assertEqual(parsed[0].params["precondition"]["value"], "/user/MS4w")
        self.assertEqual(parsed[1].params["selector_candidates"], ['div[contenteditable="true"]'])
        self.assertEqual(parsed[1].params["precondition"]["on_fail"], "fail")
        self.assertEqual(parsed[2].params["on_reject"], "skip_item")

    def test_architect_compile_audit_enforces_no_ai_and_flags_weak_patterns(self):
        from app.core.ai_tools import ArchitectToolkit

        # 1) Explicit no-AI user request must reject compiled workflow containing ctx.ai.agent
        kit_no_ai = ArchitectToolkit(allow_mutations=False, user_prompt="希望不使用AI步骤完成抖音双层循环私信")
        bad_ai = kit_no_ai.execute(
            "compile_workflow_script",
            {
                "name": "错误含AI流程",
                "python_code": "ctx.web.connect(mode='cdp')\nctx.vars['r'] = ctx.ai.agent('去私信', scope='web')\n",
            },
        )
        self.assertFalse(bad_ai["ok"])
        self.assertIn("不使用 AI 步骤", bad_ai["error"])

        # 2) Weak deterministic draft triggers actionable architecture_warnings
        weak_code = (
            "ctx.web.connect(mode='cdp')\n"
            "if ctx.check_web('#login-panel'):\n"
            "    ctx.vars['ok'] = ctx.approval.request(title='登录', approval_type='remote_takeover')\n"
            "for card in ctx.iter_list(source_mode='web_cards', selector='.card', max_items=5):\n"
            "    ctx.web.click('a.one, a.two, a.three')\n"
            "    ctx.vars['dm'] = ctx.approval.request(title='确认发送', approval_type='confirm')\n"
        )
        weak_res = kit_no_ai.execute("compile_workflow_script", {"name": "待加固流程", "python_code": weak_code})
        self.assertTrue(weak_res["ok"])
        warns = "\n".join(weak_res.get("architecture_warnings") or [])
        self.assertIn("return_mode='auto'", warns)
        self.assertIn("match_mode='visible'", warns)
        self.assertIn("selector_candidates", warns)
        self.assertIn("on_reject='skip_item'", warns)

        # 3) Clean high-coupling deterministic workflow passes with zero warnings
        clean_code = (
            "ctx.web.connect(mode='cdp')\n"
            "if ctx.check_web('#login-panel', match_mode='visible', wait_ms=2500):\n"
            "    ctx.vars['ok'] = ctx.approval.request(title='登录', approval_type='remote_takeover', on_reject='skip_remaining')\n"
            "for card in ctx.iter_list(source_mode='web_cards', selector='.card', max_items=5, return_mode='auto'):\n"
            "    ctx.web.click('a.author', selector_candidates=['a.author-fallback'], until_selector='div[contenteditable=\"true\"]')\n"
            "    ctx.vars['dm'] = ctx.approval.request(title='确认发送', approval_type='confirm', on_reject='skip_item')\n"
        )
        clean_res = kit_no_ai.execute("compile_workflow_script", {"name": "高耦合零AI流程", "python_code": clean_code})
        self.assertTrue(clean_res["ok"])
        self.assertNotIn("architecture_warnings", clean_res)

    def test_execute_trace_distillation_and_live_inspect_available_in_draft_mode(self):
        from app.core.ai_tools import ArchitectToolkit
        from app.core.trace_distiller import record_execution_trace

        # 1) Direct control trace is distilled to pure deterministic zero-AI SDK steps
        entry = record_execution_trace(
            goal="在抖音搜索22年本田思域并点开第一条",
            scope="web",
            url="https://www.douyin.com/",
            window_title="Chrome",
            res={
                "success": True,
                "steps_used": 3,
                "action_trace": [
                    {"tool": "web_input", "args": {"selector": '[data-e2e="searchbar-input"]', "text": "22年本田思域", "press_enter": True}},
                    {"tool": "web_click", "args": {"selector": 'span:text-is("筛选")', "action": "hover", "until_selector": 'span:text-is("一天内")'}},
                    {"tool": "web_click", "args": {"selector": 'span:text-is("一天内")'}},
                ],
            },
        )
        self.assertEqual(entry["deterministic_steps"], 4)
        self.assertNotIn("ctx.ai.agent", entry["distilled_python"])
        self.assertIn("until_selector", entry["distilled_python"])

        # 2) Both `inspect_live_page` and `get_recent_execution_trace` are available in read-only Runo draft_mode
        kit_draft = ArchitectToolkit(allow_mutations=False, draft_mode=True)
        tool_names = {t["function"]["name"] for t in kit_draft.tools}
        self.assertIn("inspect_live_page", tool_names)
        self.assertIn("get_recent_execution_trace", tool_names)

        tr = kit_draft.execute("get_recent_execution_trace", {"limit": 2})
        self.assertTrue(tr["ok"])
        self.assertGreaterEqual(tr["count"], 1)
        self.assertEqual(tr["traces"][0]["id"], entry["id"])

        # 3) Distilled code compiles cleanly to deterministic visual steps
        comp = kit_draft.execute(
            "compile_workflow_script",
            {"name": "蒸馏确定性流程", "python_code": entry["distilled_python"]},
        )
        self.assertTrue(comp["ok"], comp.get("error"))
        self.assertNotIn("ai_agent", comp["step_types"])

    def test_empty_search_result_avoids_duplicate_queries_within_run_and_cooldown(self):
        from pathlib import Path
        import tempfile
        from unittest.mock import patch
        from app import database
        from app.core.runner import WorkflowRunner
        from app.core.script_sdk import ExecutionContext
        from app.core.trace_distiller import clear_empty_query_cache
        from app.models import DataPoolCreate, WorkflowSettings

        clear_empty_query_cache()
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            with (
                patch.object(database, "DB_PATH", tmp / "empty_avoid.db"),
                patch.object(database, "SECRET_KEY_PATH", tmp / "key"),
            ):
                test_db = database.Database()
                try:
                    test_db.create_pool(
                        DataPoolCreate(
                            name="冷门车型清单",
                            mode="cycle",
                            initial_items=[
                                {"car_model": "不存在的冷门车A"},
                                {"car_model": "不存在的冷门车A"},  # duplicate empty keyword in same run
                                {"car_model": "有结果的车型B"},
                            ],
                        )
                    )
                    with patch("app.core.script_sdk.db", test_db):
                        searched: list[str] = []
                        page = Mock(url="https://www.douyin.com/jingxuan/search/demo")
                        page.is_closed.return_value = False
                        page.frames = []
                        page.main_frame = Mock()
                        w = WebSession(stealth_level="off", human_level="off")
                        w._page = page
                        w._context = Mock(pages=[page])
                        w.park_mouse_neutral = Mock()

                        def fake_query_items(_sel):
                            kw = searched[-1] if searched else ""
                            if "不存在" in kw:
                                return []  # empty search result!
                            return [
                                {
                                    "index": 0, "dom_index": 0, "uid": "u0", "text": "视频1",
                                    "href": "", "did": "v1", "attrs": {}, "visible": True,
                                    "left": 10, "top": 10, "width": 100, "height": 100, "fingerprint": "fp_v1",
                                }
                            ]

                        w.query_list_items = Mock(side_effect=fake_query_items)
                        w.click_nth = Mock(return_value={"index": 0, "opened_new_tab": False, "url": page.url})
                        w.goto = Mock(side_effect=lambda url="", **_k: searched.append(url) or {"url": url, "title": ""})

                        steps = [
                            WorkflowStep(
                                type="loop",
                                params={
                                    "loop_mode": "data_pool",
                                    "pool_name": "冷门车型清单",
                                    "single_pass": True,
                                    "empty_cooldown_min": 30,
                                    "item_var": "row",
                                    "max_items": 10,
                                },
                                children=[
                                    WorkflowStep(type="web_goto", params={"url": "https://www.douyin.com/search/{{row.car_model}}"}),
                                    WorkflowStep(
                                        type="loop_list",
                                        params={"source_mode": "web_cards", "selector": ".card", "max_items": 2, "auto_scroll": False},
                                        children=[],
                                    ),
                                ],
                            )
                        ]
                        ctx = ExecutionContext("run_empty_1", {}, {}, Mock(), Mock(), Mock(), w, Mock(), lambda *a: None, lambda: None)
                        ctx.sleep = Mock()
                        WorkflowRunner()._run_steps_list(steps, ctx, WorkflowSettings(default_delay_ms=0), None, lambda *a: None, workflow_id="wf_empty_demo")
                        # Duplicate empty keyword A was queried ONLY ONCE; keyword B ran normally!
                        self.assertEqual(len(searched), 2)
                        self.assertIn("不存在的冷门车A", searched[0])
                        self.assertIn("有结果的车型B", searched[1])

                        # Second run within 30-min cooldown: empty keyword A is skipped completely (0 queries for A)!
                        searched.clear()
                        ctx2 = ExecutionContext("run_empty_2", {}, {}, Mock(), Mock(), Mock(), w, Mock(), lambda *a: None, lambda: None)
                        ctx2.sleep = Mock()
                        WorkflowRunner()._run_steps_list(steps, ctx2, WorkflowSettings(default_delay_ms=0), None, lambda *a: None, workflow_id="wf_empty_demo")
                        self.assertEqual(len(searched), 1)
                        self.assertIn("有结果的车型B", searched[0])
                finally:
                    clear_empty_query_cache()
                    test_db.close_pooled_connections()

    def test_token_budget_circuit_breaker_and_native_dedupe_ledger_and_diagnose_tool(self):
        from pathlib import Path
        import tempfile
        from unittest.mock import patch
        from app import database
        from app.core.ai_bridge import AIBridge
        from app.core.ai_tools import ArchitectToolkit
        from app.core.runner import WorkflowRunner
        from app.core.script_sdk import ExecutionContext
        from app.models import DataPoolCreate, WorkflowSettings

        # 1) Token budget hard circuit breaker prevents runaway LLM spend
        bridge = AIBridge(base_url="http://127.0.0.1:9999/v1", api_key="k", model="m", token_budget=500)
        bridge.reported_tokens = 520
        with self.assertRaisesRegex(RuntimeError, "Token 预算熔断"):
            bridge._check_token_budget()

        # 2) Native cross-day deduplication ledger (`dedupe_pool` + `dedupe_field`) on `loop_list`
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            with (
                patch.object(database, "DB_PATH", tmp / "ledger.db"),
                patch.object(database, "SECRET_KEY_PATH", tmp / "key"),
            ):
                test_db = database.Database()
                try:
                    test_db.create_pool(DataPoolCreate(name="已触达台账", mode="consume_once", initial_items=[]))
                    with (
                        patch("app.core.script_sdk.db", test_db),
                        patch("app.core.ai_tools.db", test_db),
                    ):
                        page = Mock(url="https://www.douyin.com/search/demo")
                        page.is_closed.return_value = False
                        page.frames = []
                        page.main_frame = Mock()
                        w = WebSession(stealth_level="off", human_level="off")
                        w._page = page
                        w._context = Mock(pages=[page])
                        w.park_mouse_neutral = Mock()

                        clicked_ids: list[str] = []
                        batch = {
                            "items": [
                                {"index": 0, "dom_index": 0, "uid": "u0", "text": "视频A", "href": "", "did": "vid_A", "attrs": {}, "visible": True, "left": 10, "top": 10, "width": 100, "height": 100, "fingerprint": "fp_A"},
                                {"index": 1, "dom_index": 1, "uid": "u1", "text": "视频B", "href": "", "did": "vid_B", "attrs": {}, "visible": True, "left": 120, "top": 10, "width": 100, "height": 100, "fingerprint": "fp_B"},
                            ]
                        }
                        w.query_list_items = Mock(side_effect=lambda _s: list(batch["items"]))
                        w.click_nth = Mock(side_effect=lambda _s, idx, **_k: clicked_ids.append(batch["items"][idx]["did"]) or {"index": idx})

                        ll_step = WorkflowStep(
                            type="loop_list",
                            params={
                                "source_mode": "web_cards",
                                "selector": ".card",
                                "max_items": 5,
                                "auto_scroll": False,
                                "dedupe_pool": "已触达台账",
                                "dedupe_field": "item_key",
                            },
                            children=[],
                        )
                        # Run 1: processes vid_A and vid_B and records both in ledger
                        ctx1 = ExecutionContext("run_l1", {}, {}, Mock(), Mock(), Mock(), w, Mock(), lambda *a: None, lambda: None)
                        ctx1.sleep = Mock()
                        WorkflowRunner()._run_steps_list([ll_step], ctx1, WorkflowSettings(default_delay_ms=0), None, lambda *a: None)
                        self.assertEqual(clicked_ids, ["vid_A", "vid_B"])

                        # Run 2 (next day): vid_A & vid_B skipped via ledger; ONLY new vid_C is clicked!
                        clicked_ids.clear()
                        batch["items"].append(
                            {"index": 2, "dom_index": 2, "uid": "u2", "text": "视频C", "href": "", "did": "vid_C", "attrs": {}, "visible": True, "left": 230, "top": 10, "width": 100, "height": 100, "fingerprint": "fp_C"}
                        )
                        ctx2 = ExecutionContext("run_l2", {}, {}, Mock(), Mock(), Mock(), w, Mock(), lambda *a: None, lambda: None)
                        ctx2.sleep = Mock()
                        WorkflowRunner()._run_steps_list([ll_step], ctx2, WorkflowSettings(default_delay_ms=0), None, lambda *a: None)
                        self.assertEqual(clicked_ids, ["vid_C"])

                        # 3) `diagnose_failed_run` classifies failure root cause & returns actionable hints
                        rid = test_db.create_run("wf_missing", "测试流程", "manual", 3, {})
                        test_db.update_run(rid, status="failed", error_message="前置条件未满足（web_url: /user/MS4w 超时）")
                        kit = ArchitectToolkit(allow_mutations=False, draft_mode=True)
                        diag = kit.execute("diagnose_failed_run", {"run_id": rid})
                        self.assertTrue(diag["ok"])
                        self.assertTrue(any("前置页面/URL" in h for h in diag["diagnosis_hints"]))
                finally:
                    test_db.close_pooled_connections()

    def test_list_filter_any_or_keywords_ignores_blank_rows_and_approval_auto_approve_and_saved_image(self):
        from app.core.list_filter import split_items
        from app.core.runner import WorkflowRunner
        from app.core.script_sdk import ExecutionContext
        from app.models import WorkflowSettings

        # 1) Filter: "精品" OR "原版原漆", even if user left a blank 3rd condition row in UI!
        spec = {
            "enabled": True,
            "logic": "any",
            "conditions": [
                {"field": "text", "op": "contains", "value": "精品"},
                {"field": "text", "op": "contains", "value": "原版原漆"},
                {"field": "text", "op": "contains", "value": "   "},  # unfinished blank row must NOT match everything!
            ],
        }
        cards = [
            {"index": 0, "text": "22款思域 个人一手 精品车况", "fingerprint": "c1"},
            {"index": 1, "text": "22款思域 事故特价车 便宜出", "fingerprint": "c2"},
            {"index": 2, "text": "23年迈腾330\n全车原版原漆 无换件", "fingerprint": "c3"},
            {"index": 3, "text": "普通二手车 练手代步", "fingerprint": "c4"},
        ]
        passed, rejected = split_items(cards, spec)
        self.assertEqual([c["fingerprint"] for c in passed], ["c1", "c3"])
        self.assertEqual([c["fingerprint"] for c in rejected], ["c2", "c4"])

        # 2) `contains_any` supports Chinese顿号 / pipe / comma separators
        passed2, _ = split_items(cards, {"enabled": True, "logic": "all", "conditions": [{"field": "text", "op": "contains_any", "value": "精品、原版原漆"}]})
        self.assertEqual([c["fingerprint"] for c in passed2], ["c1", "c3"])

        # 2b) Combined global `card_keywords` (contains_any) + Data Pool `row.filter_keywords` (contains_all — ALL words must match!)
        from app.core.run_context import render_template

        combo_raw = {
            "enabled": True,
            "logic": "all",
            "conditions": [
                {"field": "text", "op": "contains_any", "value": "{{card_keywords}}"},
                {"field": "text", "op": "contains_all", "value": "{{row.filter_keywords}}"},
            ],
        }
        # Only c1 has BOTH "思域" AND "22" (plus "精品")
        rendered_civic = render_template(combo_raw, {"card_keywords": "精品,原版原漆", "row": {"filter_keywords": "思域,22"}}, {})
        passed_civic, _ = split_items(cards, rendered_civic)
        self.assertEqual([c["fingerprint"] for c in passed_civic], ["c1"])

        # Missing one required word ("燃动") rejects c1 cleanly!
        rendered_strict = render_template(combo_raw, {"card_keywords": "精品,原版原漆", "row": {"filter_keywords": "思域,燃动"}}, {})
        passed_strict, _ = split_items(cards, rendered_strict)
        self.assertEqual(passed_strict, [])

        rendered_no_pool_kw = render_template(combo_raw, {"card_keywords": "精品,原版原漆", "row": {"car_model": "思域"}}, {})
        passed_fallback, _ = split_items(cards, rendered_no_pool_kw)
        self.assertEqual([c["fingerprint"] for c in passed_fallback], ["c1", "c3"])

        # 3) `human_approval` with `auto_approve=True` passes immediately without blocking
        ctx = ExecutionContext("run_auto_apr", {}, {}, Mock(), Mock(), Mock(), WebSession(stealth_level="off", human_level="off"), Mock(), lambda *a: None, lambda: None)
        step = WorkflowStep(
            type="human_approval",
            params={"title": "确认发送", "approval_type": "confirm", "auto_approve": True, "save_to": "dm_ok"},
        )
        WorkflowRunner()._run_steps_list([step], ctx, WorkflowSettings(default_delay_ms=0), None, lambda *a: None)
        self.assertTrue(ctx.vars["dm_ok_approved"])

    def test_input_text_on_placeholder_routes_typing_to_focused_active_element_keyboard(self):
        w = WebSession(stealth_level="balanced", human_level="off")
        page = Mock(url="https://www.douyin.com/jingxuan/search/demo?modal_id=123")
        page.is_closed.return_value = False
        page.frames = []
        page.main_frame = Mock()
        page.keyboard = Mock()

        placeholder_node = Mock()
        # 1st evaluate: focused check -> True; 2nd evaluate: placeholder is not editable, activeElement IS contenteditable!
        placeholder_node.evaluate.side_effect = [True, {"isCe": True, "useActiveKb": True}]
        loc = Mock()
        loc.count.return_value = 1
        loc.evaluate_all.return_value = {"idx": 0, "status": "top"}
        loc.nth.return_value = placeholder_node
        page.locator.return_value = loc

        w._context = Mock(pages=[page])
        w._page = page
        w._settle_after_action = Mock(return_value=False)

        w.input_text(
            ':text("留下你的精彩评论吧")',
            "私聊了",
            input_mode="type",
            clear_before=False,
            press_enter=True,
        )
        placeholder_node.press_sequentially.assert_not_called()
        page.keyboard.type.assert_called_once_with("私聊了", delay=35)
        page.keyboard.press.assert_called_with("Enter")

    def test_input_text_self_heals_swallowed_keystrokes_and_click_recovers_from_detached_dom(self):
        # 1) Input self-heal: if editor swallowed keystrokes (landed == ""), re-focus & insert_text before Enter!
        w = WebSession(stealth_level="balanced", human_level="off")
        page = Mock(url="https://www.douyin.com/jingxuan/search/demo?modal_id=123")
        page.is_closed.return_value = False
        page.frames = []
        page.main_frame = Mock()
        page.keyboard = Mock()
        page.evaluate.return_value = ""  # editor is still empty after typing!

        editor_node = Mock()
        editor_node.evaluate.side_effect = [True, {"isCe": True, "useActiveKb": False}]
        loc = Mock()
        loc.count.return_value = 1
        loc.evaluate_all.return_value = {"idx": 0, "status": "top"}
        loc.nth.return_value = editor_node
        page.locator.return_value = loc

        w._context = Mock(pages=[page])
        w._page = page
        w._settle_after_action = Mock(return_value=False)

        w.input_text('div[contenteditable="true"]', "私聊了", input_mode="type", clear_before=False, press_enter=True)
        page.keyboard.insert_text.assert_called_once_with("私聊了")
        page.keyboard.press.assert_called_with("Enter")

        # 1b) Partial first-char drop ("私聊了" -> "聊了"): clears garbled partial text, atomically inserts full text!
        page.keyboard.reset_mock()
        page.evaluate.return_value = "聊了"
        editor_node.evaluate.side_effect = [True, {"isCe": True, "useActiveKb": False}]
        w.input_text('div[contenteditable="true"]', "私聊了", input_mode="type", clear_before=False, press_enter=True)
        press_keys = [c.args[0] for c in page.keyboard.press.call_args_list]
        self.assertEqual(press_keys, ["Control+A", "Backspace", "Enter"])
        page.keyboard.insert_text.assert_called_once_with("私聊了")

        # 2) Click detached-DOM recovery: 1st click throws "not attached", auto re-resolves & clicks fresh node!
        stale_node = Mock(name="stale_btn")
        fresh_node = Mock(name="fresh_btn")
        call_seq = {"n": 0}

        def fake_click_locator(t, *_a, **_k):
            call_seq["n"] += 1
            if call_seq["n"] == 1:
                raise RuntimeError("Element is not attached to the DOM")
            return "click"

        w._click_locator = Mock(side_effect=fake_click_locator)
        w._verify_hit = Mock(return_value={"ok": True, "box": {"x": 10, "y": 10, "width": 50, "height": 20}})
        loc.nth.side_effect = [stale_node, fresh_node]

        res = w.click('button:has-text("评论")')
        self.assertEqual(res["click_method"], "click")
        self.assertEqual(w._click_locator.call_count, 2)
        self.assertIs(w._click_locator.call_args_list[1][0][0], fresh_node)

    def test_hover_menu_vanish_before_click_never_clicks_underneath_and_retriggers_hover_plus_page_path_extract(self):
        from app.core.runner import WorkflowRunner
        from app.core.script_sdk import ExecutionContext
        from app.core.stealth import human_click
        from app.models import WorkflowSettings

        # 1) `human_click` aborts BEFORE mouse.down() if `before_down` sees the hover menu collapsed!
        mock_page = Mock()
        mock_page.mouse = Mock()
        with self.assertRaisesRegex(RuntimeError, "target_vanished_before_click"):
            human_click(
                mock_page,
                {"x": 100, "y": 200, "width": 80, "height": 30},
                {"enabled": True, "margin": 0.2, "max_steps": 2, "settle_pause": False},
                before_down=lambda _x, _y: False,
            )
        mock_page.mouse.down.assert_not_called()
        mock_page.mouse.up.assert_not_called()

        # 2) `runner._run_steps_list` catches `target_vanished_before_click` and automatically re-triggers safe hover predecessor!
        w = WebSession(stealth_level="off", human_level="off")
        page = Mock(url="https://www.douyin.com/user/MS4wLjABAAAA_author/?from_tab_name=main&vid=999")
        page.is_closed.return_value = False
        page.frames = []
        page.main_frame = Mock()
        w._context = Mock(pages=[page])
        w._page = page

        # Verify `extract(extract_type="page_path")` strips query params cleanly for author deduplication
        self.assertEqual(w.extract("", extract_type="page_path"), "/user/MS4wLjABAAAA_author")

        # Simulate: step 1 hovers 筛选, step 2 fails once with target_vanished_before_click, runner re-hovers step 1 & retries step 2!
        calls: list[str] = []
        original_exec = WorkflowRunner._execute_step_core
        attempts_c5 = {"n": 0}

        def fake_exec(self_r, st, *_a, **_k):
            calls.append(st.name)
            if st.name == "点击一天内":
                attempts_c5["n"] += 1
                if attempts_c5["n"] == 1:
                    raise RuntimeError("点击前目标元素消失或浮层已收起（target_vanished_before_click）")
            return {"ok": True, "opened_new_tab": False}

        ctx = ExecutionContext("run_hover_guard", {}, {}, Mock(), Mock(), Mock(), w, Mock(), lambda *a: None, lambda: None)
        ctx.sleep = Mock()
        runner_inst = WorkflowRunner()
        runner_inst._execute_step_core = fake_exec.__get__(runner_inst, WorkflowRunner)
        runner_inst._probe_implicit_target_ready = lambda *_a, **_k: True
        steps = [
            WorkflowStep(name="悬停筛选", type="web_click", params={"selector": 'span:text-is("筛选")', "action": "hover"}),
            WorkflowStep(name="点击一天内", type="web_click", params={"selector": 'span:text-is("一天内")'}),
        ]
        runner_inst._run_steps_list(steps, ctx, WorkflowSettings(default_delay_ms=0, step_coupling=True), None, lambda *a: None)
        self.assertEqual(calls, ["悬停筛选", "点击一天内", "悬停筛选", "点击一天内"])
        self.assertIsNotNone(original_exec)

    def test_loop_list_dedupe_ledger_excludes_both_approved_and_rejected_cards_on_future_runs(self):
        from pathlib import Path
        import tempfile
        from unittest.mock import patch
        from app import database
        from app.core.runner import WorkflowRunner
        from app.core.script_sdk import ExecutionContext
        from app.models import DataPoolCreate, WorkflowSettings

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            with (
                patch.object(database, "DB_PATH", tmp / "reviewed_ledger.db"),
                patch.object(database, "SECRET_KEY_PATH", tmp / "key"),
            ):
                test_db = database.Database()
                try:
                    test_db.create_pool(DataPoolCreate(name="已审批卡片台账", mode="consume_once", initial_items=[]))
                    with patch("app.core.script_sdk.db", test_db):
                        page = Mock(url="https://www.douyin.com/search/demo")
                        page.is_closed.return_value = False
                        page.frames = []
                        page.main_frame = Mock()
                        w = WebSession(stealth_level="off", human_level="off")
                        w._page = page
                        w._context = Mock(pages=[page])
                        w.park_mouse_neutral = Mock()

                        clicked_ids: list[str] = []
                        cards = [
                            {"index": 0, "dom_index": 0, "uid": "u0", "text": "视频A", "href": "", "did": "vid_A", "attrs": {}, "visible": True, "left": 10, "top": 10, "width": 100, "height": 100, "fingerprint": "fp_A"},
                            {"index": 1, "dom_index": 1, "uid": "u1", "text": "视频B", "href": "", "did": "vid_B", "attrs": {}, "visible": True, "left": 120, "top": 10, "width": 100, "height": 100, "fingerprint": "fp_B"},
                            {"index": 2, "dom_index": 2, "uid": "u2", "text": "视频C", "href": "", "did": "vid_C", "attrs": {}, "visible": True, "left": 230, "top": 10, "width": 100, "height": 100, "fingerprint": "fp_C"},
                        ]
                        w.query_list_items = Mock(side_effect=lambda _s: list(cards))
                        w.click_nth = Mock(side_effect=lambda _s, idx, **_k: clicked_ids.append(cards[idx]["did"]) or {"index": idx})

                        ll_step = WorkflowStep(
                            type="loop_list",
                            params={
                                "source_mode": "web_cards",
                                "selector": ".card",
                                "max_items": 5,
                                "auto_scroll": False,
                                "dedupe_pool": "已审批卡片台账",
                                "dedupe_field": "item_key",
                                "on_item_error": "continue_item",
                            },
                            children=[
                                WorkflowStep(
                                    type="human_approval",
                                    params={
                                        "title": "审批 {{item_id}}",
                                        "approval_type": "confirm",
                                        "on_reject": "skip_item",
                                        "save_to": "dm_ok",
                                    },
                                ),
                            ],
                        )

                        # Run 1: vid_A approved, vid_B rejected (skip_item), vid_C errors BEFORE approval completes!
                        def fake_apr(**kw):
                            if "vid_A" in kw.get("title", ""):
                                return {"approved": True, "text": ""}
                            if "vid_B" in kw.get("title", ""):
                                return {"approved": False, "text": ""}
                            raise RuntimeError("transient error before human decision")

                        ctx1 = ExecutionContext("run_rev_1", {}, {}, Mock(), Mock(), Mock(), w, Mock(), lambda *a: None, lambda: None)
                        ctx1.sleep = Mock()
                        with patch("app.core.script_sdk.approval_manager.request_approval", side_effect=fake_apr):
                            WorkflowRunner()._run_steps_list([ll_step], ctx1, WorkflowSettings(default_delay_ms=0), None, lambda *a: None)
                        self.assertEqual(clicked_ids, ["vid_A", "vid_B", "vid_C"])

                        # Run 2: BOTH vid_A (approved) and vid_B (rejected) are excluded! ONLY unreviewed vid_C runs!
                        clicked_ids.clear()
                        ctx2 = ExecutionContext("run_rev_2", {}, {}, Mock(), Mock(), Mock(), w, Mock(), lambda *a: None, lambda: None)
                        ctx2.sleep = Mock()
                        with patch("app.core.script_sdk.approval_manager.request_approval", return_value={"approved": True, "text": ""}):
                            WorkflowRunner()._run_steps_list([ll_step], ctx2, WorkflowSettings(default_delay_ms=0), None, lambda *a: None)
                        self.assertEqual(clicked_ids, ["vid_C"])
                finally:
                    test_db.close_pooled_connections()
