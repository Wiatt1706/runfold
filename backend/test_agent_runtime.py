"""Deterministic checks for capability enforcement, interrupted actions and replay."""
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from app.core.ai_agent import run_bounded_agent
from app.core.runner import WorkflowRunner
from app.core.run_context import AgentStepError, StopRequestedError, TakeoverRecordError
from app.core.web_engine import WebAccessRestricted
from app.engine.agent_actions import AgentActions, RejectedAction
from app.models import WorkflowSettings, WorkflowStep


def call(name, **args):
    return {"tool_calls": [{"name": name, "arguments": args}], "usage": {"total_tokens": 24}}


class AgentRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.page = MagicMock(url="https://fixture.invalid/search")
        self.page.evaluate.return_value = True
        web = MagicMock()
        web._page = self.page
        web._ensure_page.return_value = self.page
        self.ctx = SimpleNamespace(
            web=web, vars={"row": {"word": "orange"}}, secrets={}, ai=MagicMock(), approval=MagicMock(),
            sleep=MagicMock(), _stop_checker=MagicMock(),
        )
        self.model = self.ctx.ai.chat_with_tools
        self.button = {"id": 1, "tag": "button", "text": "筛选", "selector_hint": "#filter"}
        self.frame = {"url": self.page.url, "title": "搜索", "elements": [self.button], "data_url": "", "signature": "one"}
        self.done = {**self.frame, "signature": "two", "elements": [{**self.button, "pressed": "true"}]}
        observe = patch("app.core.ai_agent.observe_web_som", return_value=self.frame)
        cache = patch("app.engine.skill_cache.db")
        self.observe = observe.start()
        self.addCleanup(observe.stop)
        self.cache = cache.start()
        self.addCleanup(cache.stop)
        self.cache.lookup_skill_cache.return_value = None

    def run_agent(self, **kw):
        return run_bounded_agent(self.ctx, goal="点击筛选", scope="web", **kw)

    def learn(self):
        self.model.side_effect = [call("web_click", element_id=1), call("finish", success=True, summary="已选中")]
        self.observe.side_effect = [self.frame, self.done]
        first = self.run_agent()
        self.assertTrue(first["success"])
        entry = dict(self.cache.save_skill_cache.call_args.kwargs, id="cached", hit_count=1, fail_count=0)
        self.cache.lookup_skill_cache.return_value = entry
        self.ctx.web.reset_mock()
        self.model.reset_mock(side_effect=True)
        self.observe.reset_mock(side_effect=True)
        return entry

    def test_dispatch_checks_declared_capabilities_and_types(self):
        gate = AgentActions(self.ctx, is_web=True, allow_human=False, allow_pool=False,
                            reserve_web_action=None, log=MagicMock())
        with patch("app.engine.agent_actions.db") as database:
            for name, args in [
                ("pool_push", {"table_name": "test", "row": {"id": 1}}),
                ("pool_find", {"table_name": "test", "field_key": "id", "value": "1"}),
                ("set_var", {"key": "flag", "value": "yes"}),
                ("desktop_click", {"x": 0, "y": 0}),
                ("ask_human", {"title": "a", "prompt": "b"}),
                ("web_click", {"element_id": True}),
                ("web_click", {"element_id": 1, "tool": "web_input"}),
                ("web_click", {"element_id": 99}),
                ("web_goto", {"url": "file:///local"}),
                ("finish", {"success": "false", "summary": "no"}),
            ]:
                with self.subTest(tool=name), self.assertRaises(RejectedAction):
                    gate.dispatch(name, args, {**self.frame, "page": self.page})
            self.assertFalse(database.mock_calls)
        self.assertNotIn("flag", self.ctx.vars)
        self.ctx.web.click.assert_not_called()
        self.ctx.approval.request.assert_not_called()

    def test_fast_model_depends_on_current_observation_and_progress(self):
        self.ctx.ai.fast_model = "fast"
        self.model.side_effect = [
            call("web_click", element_id=1),
            call("web_click", element_id=1),
            call("finish", success=True, summary="ok"),
        ]
        self.observe.side_effect = [self.frame, self.frame, {**self.done, "data_url": "data:image/jpeg;base64,AA=="}]
        self.run_agent(vision_mode="structure_first", use_skill_cache=False)
        self.assertEqual(
            [(c.kwargs["model"], c.kwargs["use_vision"]) for c in self.model.call_args_list],
            [("fast", False), ("", False), ("", True)],
        )

    def test_stop_during_model_call_prevents_dispatch(self):
        def stop(*a, **kw):
            self.ctx._stop_checker.side_effect = StopRequestedError("stop")
            return call("web_click", element_id=1)
        self.model.side_effect = stop
        with self.assertRaises(StopRequestedError):
            self.run_agent()
        self.ctx.web.click.assert_not_called()

    def test_human_refusal_cannot_be_overridden_by_planner(self):
        self.ctx.approval.request.return_value = {"approved": False}
        self.model.side_effect = [call("ask_human", title="协助", prompt="确认"), call("web_click", element_id=1)]
        with self.assertRaises(StopRequestedError):
            self.run_agent()
        self.ctx.web.click.assert_not_called()

    def test_control_signals_cross_live_and_replay_boundaries(self):
        self.learn()
        for cached in (True, False):
            for error in (WebAccessRestricted(429), StopRequestedError(), TakeoverRecordError()):
                with self.subTest(cached=cached, error=type(error)), self.assertRaises(type(error)):
                    self.model.return_value = call("web_click", element_id=1)
                    self.run_agent(use_skill_cache=cached, reserve_web_action=MagicMock(side_effect=error))
        self.ctx.web.click.assert_not_called()
        self.cache.record_skill_cache_outcome.assert_not_called()

    def test_before_dispatch_mismatch_replans_without_cache_data(self):
        entry = self.learn()
        entry["meta"]["sample_data"] = {"id": "old"}
        self.observe.side_effect = [{**self.frame, "truncated": True}, self.frame]
        self.model.return_value = call("finish", success=True, summary="fresh", data={"id": "new"})
        result = self.run_agent()
        self.assertFalse(result["cache_hit"])
        self.assertEqual(result["data"], {"id": "new"})
        self.ctx.web.click.assert_not_called()
        self.cache.save_skill_cache.assert_called_once()

    def test_final_mismatch_never_restarts_and_does_not_reuse_sample(self):
        self.learn()
        result = self.run_agent()
        self.assertFalse(result["success"])
        self.assertTrue(result["needs_review"])
        self.assertEqual(result["data"], {})
        self.model.assert_not_called()
        self.ctx.web.click.assert_called_once()
        self.cache.record_skill_cache_outcome.assert_called_once_with("cached", False)

    def test_cache_write_failure_cannot_repeat_effect_or_turn_success_into_failure(self):
        self.learn()
        self.cache.record_skill_cache_outcome.side_effect = RuntimeError("db busy")
        self.observe.side_effect = [self.frame, self.done]
        result = self.run_agent()
        self.assertTrue(result["cache_hit"])
        self.model.assert_not_called()
        self.ctx.web.click.assert_called_once()

    def test_explicit_criteria_and_structured_data_do_not_learn(self):
        for criteria, data in [("检验结果", {}), ("", {"result": "row-1"})]:
            self.model.side_effect = [
                call("web_click", element_id=1), call("finish", success=True, summary="ok", data=data)
            ]
            self.observe.side_effect = [self.frame, self.done]
            result = self.run_agent(success_criteria=criteria)
            self.assertEqual(result["data"], data)
            self.assertEqual(result["tokens_used"], 48)
            self.assertEqual(set(result["timings"]), {"observe_ms", "dispatch_ms", "model_ms", "replay_ms"})
        self.cache.lookup_skill_cache.assert_called_once()
        self.cache.save_skill_cache.assert_not_called()

    def test_unverified_action_disables_automatic_step_retry(self):
        self.learn()
        self.ctx.web.click.side_effect = TimeoutError("post-click timeout")
        step = WorkflowStep(type="ai_agent", params={"goal": "点击筛选", "scope": "web"}, retry_count=4)
        with self.assertRaises(AgentStepError), patch("app.core.runner.record_step_telemetry") as metric:
            WorkflowRunner()._run_steps_list([step], self.ctx, WorkflowSettings(), None, MagicMock())
        self.ctx.web.click.assert_called_once()
        self.model.assert_not_called()
        self.assertTrue(self.ctx.vars["agent_result"]["needs_review"])
        self.assertEqual(metric.call_args.kwargs["retry_count"], 0)

    def test_delayed_model_failure_after_input_preserves_uncertainty(self):
        self.model.side_effect = [call("web_click", element_id=1), TimeoutError("no response")]
        result = self.run_agent()
        self.assertFalse(result["success"])
        self.assertTrue(result["needs_review"])
        self.assertEqual(result["tokens_used"], 24)
        self.ctx.web.click.assert_called_once()

    def test_same_action_in_unchanged_frame_is_not_sent_twice(self):
        self.model.side_effect = [
            call("web_click", element_id=1, reason="点击"),
            call("web_click", element_id=1, reason="再尝试一次"),
            call("finish", success=False, summary="未生效"),
        ]
        self.assertTrue(self.run_agent()["needs_review"])
        self.ctx.web.click.assert_called_once()
        self.cache.save_skill_cache.assert_not_called()

    def test_desktop_patch_is_checked_at_physical_coordinates_before_click(self):
        import numpy as np

        self.ctx.mouse = MagicMock()
        full = np.zeros((100, 2880, 3), dtype=np.uint8)
        for changed in (True, False):
            with self.subTest(changed=changed):
                patch_pixels = np.full((25, 25, 3), 255 if changed else 0, dtype=np.uint8)
                self.model.side_effect = [call("desktop_click", x=45, y=10)]
                with patch("app.core.vision_engine.capture_screen", side_effect=[
                    (full, -100, 5), (patch_pixels, -22, 13),
                ]) as capture:
                    run_bounded_agent(self.ctx, goal="目标", scope="desktop", max_steps=1)
                self.assertEqual(capture.call_args.kwargs["region"],
                                 {"left": -22, "top": 13, "width": 25, "height": 25})
                if changed:
                    self.ctx.mouse.click.assert_not_called()
                else:
                    self.ctx.mouse.click.assert_called_once_with(-10, 25, button="left", clicks=1)

    def test_desktop_progress_uses_contents_and_guards_bounds(self):
        self.ctx.mouse = MagicMock()
        self.model.side_effect = [call("desktop_click", x=100, y=2)] * 4 + [call("finish", success=True, summary="ok")]
        snapshots = [dict(orig_width=200, orig_height=200, scale=.5, data_url=str(n)) for n in range(5)]
        with patch("app.core.ai_agent.capture_to_base64_jpeg", side_effect=snapshots):
            result = run_bounded_agent(self.ctx, goal="观察", scope="desktop", stagnation_limit=2)
        self.assertTrue(result["success"])
        self.ctx.mouse.click.assert_not_called()
