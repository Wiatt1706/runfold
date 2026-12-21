import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from app.core.approval_engine import ApprovalManager
from app.core.code_sync import python_to_steps, steps_to_python
from app.core.remote import DesktopAccess
from app.core.runner import StopRequestedError, WorkflowRunner
from app.core.takeover import TakeoverPlan, TakeoverReview
from app.database import Database
from app.models import ApprovalResolveRequest, ScreenCondition, WorkflowSettings, WorkflowStep


class TakeoverTests(unittest.TestCase):
    def setUp(self):
        self.ctx = Mock(vars={}, secrets={})
        self.release = Mock(return_value=True)
        self.restore = Mock()
        self.observe = self.enterContext(patch("app.core.takeover.observe", return_value="ready"))

    def review(self, mode):
        plan = TakeoverPlan(scene="slide", resume=mode, check=ScreenCondition(kind="window", value="账号"))
        review = TakeoverReview(plan, self.ctx, [], "", self.release, self.restore)
        review.interval = 0
        return review

    def manager(self):
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("app.database.DB_PATH", Path(directory) / "test.db"))
        db = Database()
        self.addCleanup(db.close_pooled_connections)
        self.enterContext(patch("app.core.approval_engine.db", db))
        manager = ApprovalManager()
        self.enterContext(patch.object(manager, "_send_push_notification"))
        return manager, db

    def test_explicit_check_stays_on_the_same_ticket_and_owner_thread(self):
        manager, db = self.manager()
        owner = threading.get_ident()
        threads = []
        def observe(*_):
            threads.append(threading.get_ident())
            return "pending" if len(threads) == 1 else "ready"
        self.observe.side_effect = observe
        created = threading.Event()
        with ThreadPoolExecutor(max_workers=1) as worker:
            wait = worker.submit(manager.request_approval, "run", "wf", "测试", "核对",
                                 approval_type="remote_takeover", capture_mode="none", timeout_sec=5,
                                 on_created=lambda _: created.set(), review=self.review("verify"))
            self.assertTrue(created.wait(2))
            ticket = manager.pending_id("run")
            meta = db.get_approval(ticket)["image_meta"]
            self.assertEqual(meta["takeover"], {"scene": "slide", "resume": "verify"})
            self.assertTrue(meta["allow_takeover"])
            request = ApprovalResolveRequest(approved=True, text="ignored")
            self.assertEqual(manager.resolve_approval(ticket, request)["status"], "pending")
            self.assertEqual(manager.pending_id("run"), ticket)
            self.assertEqual(manager.resolve_approval(ticket, request)["status"], "approved")
            self.assertEqual(wait.result(timeout=2)["text"], "remote_takeover_done")
            self.assertEqual(len(threads), 4)
            self.assertEqual(len(set(threads)), 1)
            self.assertNotIn(owner, threads)
            self.release.assert_called_once()

    def test_auto_rechecks_after_disconnect_and_reopens_on_change(self):
        review = self.review("auto")
        self.observe.side_effect = ["ready", "pending", "ready", "ready", "blocked"]
        self.assertIsNone(review.poll(False))
        self.assertFalse(review.poll(False))
        self.assertIsNone(review.poll(False))
        self.assertFalse(review.poll(False))
        self.restore.assert_called_once()

    def test_auto_completes_without_a_phone_when_pc_succeeds(self):
        manager, db = self.manager()
        result = manager.request_approval("run", "wf", "测试", "核对", approval_type="remote_takeover",
                                          capture_mode="none", timeout_sec=5, review=self.review("auto"))
        self.assertTrue(result["approved"])
        self.assertEqual(result["extra_vars"], {})
        self.assertEqual(db.get_approval(result["id"])["status"], "approved")
        self.assertEqual(self.observe.call_count, 3)

    def test_manual_never_auto_resumes_or_interrupts_a_drag(self):
        review = self.review("manual")
        self.assertIsNone(review.poll(False))
        self.release.side_effect = [False, True]
        self.assertFalse(review.poll(True))
        self.assertTrue(review.poll(True))
        self.observe.assert_not_called()

    def test_access_release_keeps_active_inputs(self):
        access = DesktopAccess()
        session = Mock(text_task=None, unavailable=False)
        session.pointer = Mock(lock=threading.RLock(), held=True, held_mods=[])
        access.session = session
        self.assertFalse(access.finish_takeover())
        session.pointer.held = False
        session.text_task = object()
        self.assertFalse(access.finish_takeover())
        session.text_task = None
        session.pointer.held_mods = ["ctrl"]
        self.assertFalse(access.finish_takeover())
        session.end.assert_not_called()
        session.pointer.held_mods = []
        self.assertTrue(access.finish_takeover())
        session.end.assert_called_once()

    def test_invalid_completion_never_becomes_manual(self):
        with self.assertRaises(StopRequestedError):
            TakeoverReview(TakeoverPlan(resume="verify"), self.ctx, [], "", self.release, self.restore)

    def test_orphaned_ticket_and_refresh_cannot_widen_capture(self):
        manager, db = self.manager()
        meta = {"takeover": self.review("verify").plan.public(), "capture_mode":"none"}
        aid = db.create_approval("run", "wf", "测试", "核对", image_meta=meta)["id"]
        with self.assertRaises(ValueError):
            manager.resolve_approval(aid, ApprovalResolveRequest(approved=True))
        with patch("app.core.approval_engine.capture_to_file") as capture:
            with self.assertRaises(ValueError):
                manager.refresh_screenshot(aid)
            capture.assert_not_called()
            meta.update(capture_mode="region", offset_x=12, offset_y=24, orig_width=200, orig_height=100)
            db.update_approval_screenshot(aid, "old.png", meta)
            region = dict(left=12, top=24, width=200, height=100)
            capture.return_value = dict(filename="new.png", **region)
            updated = manager.refresh_screenshot(aid)
            self.assertEqual(capture.call_args.kwargs["region"], region)
            self.assertEqual(updated["image_meta"], meta)

    def test_saved_text_input_settings_do_not_type_the_completion_marker(self):
        self.ctx.approval.request.return_value = dict(approved=True, text="remote_takeover_done")
        for kind in ("text_input", "remote_takeover"):
            step = WorkflowStep(type="human_approval", params={
                "approval_type":kind, "auto_type_desktop":True, "auto_input_selector":"#code"})
            WorkflowRunner()._execute_step_core(step, self.ctx, WorkflowSettings(), None, 0)
        self.ctx.web.input_text.assert_not_called()
        self.ctx._input_engine.smart_input.assert_not_called()

    def test_code_round_trip_preserves_region_plan_and_unlimited_wait(self):
        params = dict(approval_type="remote_takeover", timeout_sec=0, capture_mode="region",
                      region=dict(left=60, top=24, width=320, height=200),
                      takeover_plan=self.review("verify").plan.model_dump())
        step = WorkflowStep(type="human_approval", params=params)
        ok, steps, error, _ = python_to_steps(steps_to_python([step]))
        self.assertTrue(ok, error)
        self.assertEqual(steps[0].type, step.type)
        for key, value in params.items():
            self.assertEqual(steps[0].params[key], value)
