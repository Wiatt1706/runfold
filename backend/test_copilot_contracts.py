"""Tests for Rattle-inspired Action Contracts, Multi-Engine Audio Bus, and Zero-Focus Streaming Copilot."""
from __future__ import annotations

import importlib.util
import os
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.core.audio_engines import (
    AudioEngineProfile,
    list_audio_engines,
    register_audio_engine,
    synthesize_speech_flexible,
    transcribe_audio_flexible,
)
from app.core.streaming_copilot import (
    CopilotTaskRecord,
    IncrementalClauseSegmenter,
    RejectedByZeroFocusError,
    StreamingCopilotHub,
    ZeroFocusTaskContext,
    classify_fast_reflex,
)
from app.database import Database
from app.engine.action_contract import (
    SafetyGateBroker,
    evaluate_action_contract,
    safety_gate_broker,
    verify_postconditions,
)
from app.models import GlobalConfig
import main as server_main

LOCAL_HEADERS = {
    "X-Runfold-Local": "studio",
    "Origin": "http://testserver",
    "Host": "testserver",
}


class ActionContractTests(unittest.TestCase):
    def setUp(self):
        self.frame = {
            "signature": "sig_v1",
            "url": "https://mail.example.com/compose",
            "window": {
                "hwnd": 100200,
                "title": "撰写邮件 - Outlook",
                "rect": {"left": 960, "top": 40, "width": 920, "height": 980},
            },
            "elements": [
                {"id": 1, "name": "搜索联系人", "control_type": "EditControl", "cx": 1100, "cy": 90, "editable": True},
                {"id": 2, "name": "邮件正文", "control_type": "DocumentControl", "cx": 1280, "cy": 420, "editable": True},
                {"id": 3, "name": "发送邮件", "control_type": "ButtonControl", "cx": 1040, "cy": 860},
                {"id": 4, "name": "彻底删除", "control_type": "ButtonControl", "cx": 1160, "cy": 860},
                {"id": 5, "name": "立即支付", "control_type": "ButtonControl", "cx": 1280, "cy": 860},
                {"id": 6, "name": "登录口令", "control_type": "EditControl", "cx": 1200, "cy": 300, "is_password": True},
                {"id": 7, "name": "不可用按钮", "control_type": "ButtonControl", "cx": 1300, "cy": 860, "disabled": True},
            ],
        }

    def test_preconditions_reject_missing_or_disabled_elements(self):
        missing = evaluate_action_contract("desktop_uia_click", {"element_id": 99}, self.frame)
        self.assertFalse(missing.requires.satisfied)

        disabled = evaluate_action_contract("desktop_uia_click", {"element_id": 7}, self.frame)
        self.assertFalse(disabled.requires.satisfied)

    def test_search_with_enter_is_reversible_while_send_delete_pay_password_trigger_gate(self):
        # Search box + press_enter=True must NOT trigger annoying confirmation popup
        search = evaluate_action_contract(
            "desktop_uia_type",
            {"element_id": 1, "text": "张三", "press_enter": True},
            self.frame,
        )
        self.assertEqual(search.tier, "reversible_ui")
        self.assertFalse(search.requires_confirmation)
        self.assertEqual(search.requires.target_point, (1100, 90))

        # Drafting body without pressing Enter is reversible
        draft = evaluate_action_contract(
            "desktop_uia_type",
            {"element_id": 2, "text": "明天下午三点对齐方案", "press_enter": False},
            self.frame,
        )
        self.assertEqual(draft.tier, "reversible_ui")

        # Composer body with press_enter=True or clicking Send button triggers `send` gate
        composer_enter = evaluate_action_contract(
            "desktop_uia_type",
            {"element_id": 2, "text": "直接发出去", "press_enter": True},
            self.frame,
        )
        self.assertEqual(composer_enter.tier, "sensitive_gate")
        self.assertEqual(composer_enter.category, "send")

        send_btn = evaluate_action_contract("desktop_uia_click", {"element_id": 3}, self.frame)
        self.assertTrue(send_btn.requires_confirmation)
        self.assertEqual(send_btn.category, "send")

        delete_btn = evaluate_action_contract("desktop_uia_click", {"element_id": 4}, self.frame)
        self.assertTrue(delete_btn.requires_confirmation)
        self.assertEqual(delete_btn.category, "delete")

        pay_btn = evaluate_action_contract("desktop_uia_click", {"element_id": 5}, self.frame)
        self.assertTrue(pay_btn.requires_confirmation)
        self.assertEqual(pay_btn.category, "payment")

        pwd_input = evaluate_action_contract("desktop_uia_type", {"element_id": 6, "text": "123456"}, self.frame)
        self.assertTrue(pwd_input.requires_confirmation)
        self.assertEqual(pwd_input.category, "credential")

        hotkey_send = evaluate_action_contract("desktop_hotkey", {"keys": "Ctrl+Enter"}, self.frame)
        self.assertTrue(hotkey_send.requires_confirmation)
        self.assertEqual(hotkey_send.category, "send")

    def test_postcondition_ensures_detects_state_delta(self):
        post_same = dict(self.frame)
        v_unchanged = verify_postconditions("desktop_uia_click", self.frame, post_same, {"ok": True})
        self.assertFalse(v_unchanged.changed)
        self.assertFalse(v_unchanged.verified)

        post_next = {**self.frame, "signature": "sig_v2", "url": "https://mail.example.com/sent"}
        v_changed = verify_postconditions("web_click", self.frame, post_next, {"ok": True})
        self.assertTrue(v_changed.changed)
        self.assertTrue(v_changed.verified)

    def test_safety_gate_broker_pause_approve_and_double_esc_abort(self):
        broker = SafetyGateBroker()
        assessment = evaluate_action_contract("desktop_uia_click", {"element_id": 3}, self.frame)
        outcome: dict[str, object] = {}

        def _worker():
            approved, by = broker.request_confirmation(assessment, timeout_sec=5.0)
            outcome["approved"] = approved
            outcome["by"] = by

        t = threading.Thread(target=_worker)
        t.start()
        deadline = time.monotonic() + 2.0
        while not broker.list_pending() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(len(broker.list_pending()), 1)
        resolved = broker.resolve(approved=True, source="voice")
        self.assertIsNotNone(resolved)
        t.join(timeout=2.0)
        self.assertEqual(outcome, {"approved": True, "by": "voice"})

        # Double-Esc abort unblocks waiting gate with approved=False
        outcome.clear()
        t2 = threading.Thread(target=_worker)
        t2.start()
        deadline = time.monotonic() + 2.0
        while not broker.list_pending() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(broker.abort_all(reason="double_esc"), 1)
        t2.join(timeout=2.0)
        self.assertEqual(outcome, {"approved": False, "by": "double_esc"})


class MultiAudioEngineTests(unittest.TestCase):
    def test_decoupled_asr_tts_and_custom_plugin_registration(self):
        cfg = GlobalConfig(
            ai_base_url="https://api.anthropic.example/v1",
            ai_api_key="sk-claude-main",
            ai_model="claude-sonnet",
            ai_realtime_provider="modular_stream",
            audio_asr_provider="openai_compatible",
            audio_asr_base_url="http://127.0.0.1:18080/v1",
            audio_asr_api_key="local-sherpa-key",
            audio_asr_model="sensevoice-small",
            audio_tts_provider="muted",
        )
        cat = list_audio_engines(cfg)
        self.assertEqual(cat["active_engine"], "modular_stream")
        self.assertTrue(cat["asr_custom_endpoint"])
        self.assertGreaterEqual(len(cat["engines"]), 5)

        with patch("app.core.audio_engines.AIBridge.transcribe_audio", return_value="测试独立语音识别") as mock_stt:
            text = transcribe_audio_flexible(b"RIFF....WAVE", cfg=cfg)
            self.assertEqual(text, "测试独立语音识别")
            mock_stt.assert_called_once()
            self.assertEqual(mock_stt.call_args.kwargs["stt_model"], "sensevoice-small")

        muted = synthesize_speech_flexible("**已完成** [链接](https://runfold.top)", cfg=cfg)
        self.assertEqual(muted["mode"], "muted")
        self.assertEqual(muted["text"], "已完成 链接")

        # Custom plugin engine registration
        register_audio_engine(
            AudioEngineProfile(
                id="custom_cartesia",
                name="Cartesia Sonic Bus",
                tagline="Custom ultra-low-latency plugin",
                supports_interim_clauses=True,
                supports_full_duplex_ws=False,
            ),
            asr_handler=lambda _wav, _c: "来自自定义引擎转写",
            tts_handler=lambda txt, _c: {"mode": "custom_pcm", "text": txt},
        )
        custom_cfg = cfg.model_copy(update={"ai_realtime_provider": "pragmatic"})
        self.assertTrue(any(e["id"] == "custom_cartesia" for e in list_audio_engines(custom_cfg)["engines"]))

    def test_encrypted_asr_and_tts_keys_in_sqlite_vault(self):
        from app.database import db

        prior = db.get_global_config()
        self.addCleanup(lambda: db.save_global_config(prior))
        saved = db.save_global_config(
            prior.model_copy(
                update={
                    "ai_api_key": "sk-main-secret-1234",
                    "audio_asr_api_key": "sk-asr-secret-5678",
                    "audio_tts_api_key": "sk-tts-secret-9012",
                    "ai_realtime_provider": "hybrid_stream",
                }
            )
        )
        self.assertEqual(saved.audio_asr_api_key, "sk-asr-secret-5678")
        self.assertEqual(saved.audio_tts_api_key, "sk-tts-secret-9012")
        self.assertEqual(saved.ai_realtime_provider, "hybrid_stream")

        # Verify `/api/vault/config` masks all three API keys and never leaks plaintext
        client = TestClient(server_main.app)
        masked = client.get("/api/vault/config").json()
        self.assertTrue(masked["ai_api_key"].startswith("••••"))
        self.assertTrue(masked["audio_asr_api_key"].startswith("••••"))
        self.assertTrue(masked["audio_tts_api_key"].startswith("••••"))


class StreamingCopilotAndZeroFocusTests(unittest.TestCase):
    def test_mid_sentence_clause_segmenter_starts_early_without_duplicate_final(self):
        seg = IncrementalClauseSegmenter()
        # User starts speaking: "下一页，帮我在右边搜一下王总的邮箱，然后拟一封明天开会的邮件"
        self.assertEqual(seg.feed_partial("下一"), [])
        c1 = seg.feed_partial("下一页，帮我在右边")
        self.assertEqual(c1, ["下一页"])

        c2 = seg.feed_partial("下一页，帮我在右边搜一下王总的邮箱，然后拟一封")
        self.assertEqual(c2, ["帮我在右边搜一下王总的邮箱"])

        # Final transcript arrives: ONLY the uncommitted tail clause executes!
        c3 = seg.feed_final("下一页，帮我在右边搜一下王总的邮箱，然后拟一封明天开会的邮件。")
        self.assertEqual(c3, ["拟一封明天开会的邮件"])

    def test_zero_focus_context_blocks_physical_cursor_and_global_hotkey_hijack(self):
        ctx = ZeroFocusTaskContext(cancel_event=threading.Event(), bridge=MagicMock())
        with self.assertRaises(RejectedByZeroFocusError):
            ctx.mouse.click(500, 500)
        with self.assertRaises(RejectedByZeroFocusError):
            ctx.keyboard.hotkey("alt+tab")
        with self.assertRaises(RejectedByZeroFocusError):
            ctx.input.type("blind typing")

    def test_fast_reflex_and_chained_parallel_background_tasks(self):
        hub = StreamingCopilotHub(max_workers=2)
        fake_provider = MagicMock()
        fake_provider.find_parallel_window.return_value = {
            "hwnd": 889900,
            "title": "通讯录与邮箱 - Microsoft Edge",
            "process": "msedge.exe",
            "rect": {"left": 960, "top": 0, "width": 960, "height": 1040},
            "foreground": False,
        }
        fake_provider.background_key.return_value = True
        fake_provider.background_scroll.return_value = True

        events: list[dict] = []
        unsub = hub.subscribe(events.append)
        self.addCleanup(unsub)

        with patch("app.core.streaming_copilot.get_sensory_motor", return_value=fake_provider):
            # 1. Instant <35ms zero-focus page down
            reflex = classify_fast_reflex("往下翻页")
            self.assertIsNotNone(reflex)
            out = hub.execute_reflex("往下翻页", reflex)
            self.assertTrue(out["ok"])
            fake_provider.background_key.assert_called_once_with(889900, "PageDown")
            self.assertTrue(hub.snapshot()["ghost_cursor"]["active"])

            # 2. Chained mid-sentence background task -> context propagates to next clause
            seen_prior_facts: list[str] = []

            def _fake_runner(task: CopilotTaskRecord, prior: str) -> dict:
                seen_prior_facts.append(prior)
                return {"success": True, "steps_used": 2, "summary": f"已完成:{task.clause}"}

            spawn1 = hub.dispatch_clause("搜一下王总的邮箱", is_partial=True, agent_runner=_fake_runner)
            self.assertEqual(spawn1["type"], "copilot_task_spawned")
            deadline = time.monotonic() + 2.0
            while hub.snapshot()["active_count"] > 0 and time.monotonic() < deadline:
                time.sleep(0.02)

            spawn2 = hub.dispatch_clause("给他填好会议草稿", is_partial=False, agent_runner=_fake_runner)
            self.assertEqual(spawn2["type"], "copilot_task_spawned")
            deadline = time.monotonic() + 2.0
            while hub.snapshot()["active_count"] > 0 and time.monotonic() < deadline:
                time.sleep(0.02)

            self.assertEqual(len(seen_prior_facts), 2)
            self.assertIn("搜一下王总的邮箱", seen_prior_facts[1])

    def test_copilot_http_and_voice_ws_mid_sentence_and_safety_gate(self):
        client = TestClient(server_main.app)
        status_resp = client.get("/api/copilot/status")
        self.assertEqual(status_resp.status_code, 200)
        body = status_resp.json()
        self.assertTrue(body["double_esc_kill_switch"])
        self.assertIn("engines", body["audio"])

        fake_provider = MagicMock()
        fake_provider.find_parallel_window.return_value = {
            "hwnd": 776655,
            "title": "右侧浏览器",
            "rect": {"left": 900, "top": 20, "width": 900, "height": 900},
        }
        fake_provider.background_key.return_value = True

        with patch("app.core.streaming_copilot.get_sensory_motor", return_value=fake_provider):
            with client.websocket_connect("/ws/voice?mode=hybrid_stream") as ws:
                ready = ws.receive_json()
                self.assertEqual(ready["type"], "ready")
                ws.send_json({"type": "partial_text", "text": "下一页，"})
                evt = ws.receive_json()
                while evt.get("type") == "ghost_cursor":
                    evt = ws.receive_json()
                self.assertEqual(evt["type"], "reflex_done")
                self.assertTrue(evt["ok"])
                fake_provider.background_key.assert_called_with(776655, "PageDown")

        # Test safety gate voice/WS resolution
        safety_gate_broker.abort_all()
        assessment = evaluate_action_contract(
            "web_click",
            {"element_id": 1},
            {"elements": [{"id": 1, "name": "发送邮件", "cx": 400, "cy": 300}]},
        )
        gate_res: dict[str, object] = {}
        t = threading.Thread(
            target=lambda: gate_res.update(
                zip(("ok", "by"), safety_gate_broker.request_confirmation(assessment, timeout_sec=4.0))
            )
        )
        t.start()
        deadline = time.monotonic() + 2.0
        while not safety_gate_broker.list_pending() and time.monotonic() < deadline:
            time.sleep(0.02)
        with client.websocket_connect("/ws/voice") as ws:
            _ = ws.receive_json()
            ws.send_json({"type": "safety_resolve", "approved": False})
            ack = ws.receive_json()
            while ack.get("type") != "safety_resolved_ack":
                ack = ws.receive_json()
            self.assertTrue(ack["ok"])
        t.join(timeout=2.0)
        self.assertEqual(gate_res.get("ok"), False)

    @unittest.skipUnless(
        importlib.util.find_spec("runfold_native") is not None
        and os.environ.get("RUNFOLD_DISABLE_NATIVE") != "1",
        "runfold_native not compiled",
    )
    def test_compiled_rust_native_stop_reason_and_parallel_window_api(self):
        import runfold_native

        guard = runfold_native.NativeStopGuard()
        self.assertEqual(guard.stop_reason(), "")
        self.assertFalse(guard.is_stop_requested())

        motor = runfold_native.create_sensory_motor()
        obs = motor.observe_desktop(include_screenshot=False, prefer_background=True)
        self.assertIn("elements", obs)
        for el in obs["elements"][:3]:
            self.assertIn("is_password", el)
            self.assertIn("supports_scroll", el)


if __name__ == "__main__":
    unittest.main()
