"""Offline tunnel and relay regressions. Never launch a real tunnel or use a real phone."""
import asyncio
import io
import json
import os
from pathlib import Path
import runpy
import socket
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

import httpx
import uvicorn
from fastapi import HTTPException, Request, Response
from fastapi.testclient import TestClient

from app.core import tunnel_engine as tunnel
from app.core.relay_client import CloudRelayClient, DeviceTokenError, relay_endpoint
from app.core.mobile_events import MobileOutbox
from app.models import DataPoolCreate, GlobalConfig
from app.api import runs
from app.database import Database


class NetworkSettingsTests(unittest.TestCase):
    def test_migrate_mask_preserve_replace_and_clear_network_credentials(self):
        from app.api import vault

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        connect = sqlite3.connect

        def test_connection(*args, **kwargs):
            conn = connect(*args, **kwargs)
            self.addCleanup(conn.close)
            return conn

        self.enterContext(patch("app.database.sqlite3.connect", side_effect=test_connection))
        self.enterContext(patch("app.database.DB_PATH", root / "db.sqlite"))
        self.enterContext(patch("app.database.SECRET_KEY_PATH", root / ".key"))
        original = {"cloudflare_tunnel_token": "test-connector", "cloud_relay_secret": "test-relay"}
        with Database()._connect() as conn:
            conn.execute("INSERT OR REPLACE INTO global_config (key, value_text) VALUES ('settings', ?)",
                         (json.dumps(original),))
        store = Database()
        self.enterContext(patch.object(vault, "db", store))
        self.enterContext(patch.object(vault.hotkey_manager, "reload"))
        self.enterContext(patch("app.core.tunnel_engine.tunnel_manager"))
        self.enterContext(patch("app.core.relay_client.relay_client"))

        def raw_config():
            with store._connect() as conn:
                return conn.execute("SELECT value_text FROM global_config WHERE key = 'settings'").fetchone()[0]

        settings = vault.get_config()
        for name, value in original.items():
            self.assertNotIn(value, raw_config())
            self.assertEqual(settings[name], "••••••••")
            self.assertEqual(getattr(store.get_global_config(), name), value)
        settings["device_name"] = "office"
        updated = vault.save_config(GlobalConfig(**settings))
        self.assertEqual(updated, settings)
        self.assertEqual(store.get_global_config().cloudflare_tunnel_token, "test-connector")
        updated = vault.save_config(GlobalConfig(cloudflare_tunnel_token="new-connector"))
        self.assertNotIn("new-connector", raw_config())
        self.assertEqual(updated["cloudflare_tunnel_token"], "••••••••")
        self.assertEqual(store.get_global_config().cloudflare_tunnel_token, "new-connector")
        self.assertEqual(store.get_global_config().cloud_relay_secret, "test-relay")
        vault.save_config(GlobalConfig(cloudflare_tunnel_token="", cloud_relay_secret=""))
        self.assertEqual(store.get_global_config().cloudflare_tunnel_token, "")
        self.assertEqual(store.get_global_config().cloud_relay_secret, "")

        for key in ("sk-example-key", "short"):
            masked = vault.save_config(GlobalConfig(ai_api_key=key))
            self.assertNotIn(key, raw_config())
            self.assertTrue(masked["ai_api_key"].startswith("••••"))
            vault.save_config(GlobalConfig(**masked))
            vault.save_config(GlobalConfig(device_name="kitchen"))
            self.assertEqual(store.get_global_config().ai_api_key, key)
            self.assertEqual(vault.save_config(GlobalConfig(ai_api_key=""))["ai_api_key"], "")
            self.assertNotIn("ai_api_key_enc", raw_config())

    def test_clear_custom_relay_and_pin_keeps_runtime_defaults_out_of_settings(self):
        from app.api import vault

        cfg = GlobalConfig(device_name="office", device_id="pc_existing", mobile_pin="654321",
                           cloud_relay_url="wss://old.example/ws/device", cloud_relay_secret="old-key")
        store = self.enterContext(patch.object(vault, "db"))
        store.get_global_config.side_effect = lambda: cfg.model_copy()

        def save(values):
            nonlocal cfg
            cfg = values.model_copy()
            return cfg

        store.save_global_config.side_effect = save
        self.enterContext(patch("app.core.relay_client.db", store))
        self.enterContext(patch.object(vault.hotkey_manager, "reload"))
        self.enterContext(patch("app.core.tunnel_engine.tunnel_manager"))
        revoke = self.enterContext(patch("app.core.remote.access.revoke"))
        self.enterContext(patch("app.core.relay_client.official_relay_config",
                                return_value=("wss://default.example/ws/device", "bundled-key")))
        client = CloudRelayClient()
        self.enterContext(patch("app.core.relay_client.relay_client", client))
        worker = self.enterContext(patch("app.core.relay_client.threading.Thread"))
        saved = vault.save_config(GlobalConfig(device_name="", mobile_pin="", cloud_relay_url="", cloud_relay_secret=""))
        self.assertEqual(worker.call_args.kwargs["args"][3], "bundled-key")
        self.assertEqual(client.status()["relay_url"], "wss://default.example/ws/device")
        self.assertEqual(saved, vault.get_config())
        for field in ("device_name", "mobile_pin", "cloud_relay_url", "cloud_relay_secret"):
            self.assertEqual(saved[field], "")
        self.assertEqual(cfg.device_id, "pc_existing")
        self.assertRegex(cfg.mobile_pin, r"^\d{6}$")
        auto_pin = cfg.mobile_pin
        vault.save_config(GlobalConfig(**saved))
        self.assertEqual(cfg.mobile_pin, auto_pin)
        revoke.assert_called_once()

        edited = vault.save_config(GlobalConfig(cloud_relay_url=" https://Private.example/ ",
                                               cloud_relay_secret="  new-key  "))
        self.assertEqual(edited["cloud_relay_secret"], "••••••••")
        self.assertEqual(relay_endpoint(cfg), ("wss://private.example/ws/device", "new-key"))
        self.assertEqual(worker.call_args.kwargs["args"][3], "new-key")
        edited["cloud_relay_url"] = "other.example"
        vault.save_config(GlobalConfig(**edited))
        self.assertEqual(relay_endpoint(cfg), ("wss://other.example/ws/device", ""))
        self.assertEqual(worker.call_args.kwargs["args"][3], "")
        with self.assertRaises(HTTPException):
            vault.save_config(GlobalConfig(cloud_relay_url="wss://private.example?secret=invalid"))
        self.assertEqual(cfg.cloud_relay_url, "wss://other.example/ws/device")


class PhoneSnapshotTests(unittest.TestCase):
    def test_console_summary_and_schedule_are_scoped(self):
        from app.models import Schedule
        task = Schedule(id="s", workflow_id="w", name="Test", created_at="", updated_at="",
                        variables={"password": "private"})
        run = {"run_id":"r", "step_index":2, "step_total":5, "elapsed_sec":10, "variables":{"private":1}}
        with patch.object(runs, "db") as store, patch.object(runs.runner, "active_runs_info", return_value=[run]), \
             patch.object(runs.schedule_manager, "get_next_run_time", return_value="2026-12-15 09:00:00"):
            store.get_stats.return_value = {}
            store.list_approvals.return_value = [{"id":"a", "status":"pending", "title":"Check",
                                                 "response_text":"private", "screenshot_filename":"private"}]
            store.list_schedules.return_value = [task]
            summary = runs.mobile_snapshot(Response(), summary=True)
            self.assertEqual(summary["approvals"][0]["title"], "Check")
            self.assertNotIn("private", json.dumps(summary))
            store.list_approvals.assert_called_once_with(status="pending", limit=60)
            store.list_schedules.assert_not_called()
            jobs = runs.mobile_snapshot(Response(), "schedules")
            self.assertEqual(jobs["schedules"][0]["next_run_at"], "2026-12-15 09:00:00")
            self.assertNotIn("private", json.dumps(jobs))
            self.assertEqual(jobs["stats"]["active_runs"][0]["step_index"], 2)
            self.assertNotIn("approvals", jobs)

    def test_mobile_outline_keeps_branches_without_workflow_secrets(self):
        from app.api import workflows
        from app.models import Workflow
        wf = Workflow(id="w", name="Test", created_at="", updated_at="", webhook_token="private",
                      variables={"key":"private"}, script_code="private", steps=[{
                          "type":"condition_if", "children":[{"type":"wait", "thumbnail":"private"},
                              {"type":"python_script", "params":{"code":"private\nprivate"}}],
                          "else_children":[{"type":"log_message", "enabled":False, "params":{"message":"skip"}}],
                      }])
        with patch.object(workflows.db, "get_workflow", return_value=wf):
            response = Response()
            data = workflows.mobile_steps("w", response)
            self.assertIn("no-store", response.headers["cache-control"])
            self.assertNotIn("private", json.dumps(data))
            self.assertEqual(data["steps"][0]["children"][0]["type"], "wait")
            self.assertEqual(data["steps"][0]["children"][1]["params"], {"line_count":2})
            self.assertFalse(data["steps"][0]["else_children"][0]["enabled"])

    def test_launcher_does_not_send_scripts_secrets_or_step_payload(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        # sqlite's transaction context does not close handles on Windows.
        connect = sqlite3.connect
        def open_test_db(*args, **kwargs):
            connection = connect(*args, **kwargs)
            self.addCleanup(connection.close)
            return connection
        self.enterContext(patch("app.database.sqlite3.connect", side_effect=open_test_db))
        with patch("app.database.DB_PATH",root/"db.sqlite"), patch("app.database.SECRET_KEY_PATH",root/".key"):
            store = Database()
            with store._connect() as conn:
                conn.execute("""INSERT INTO workflows
                  (id,name,description,steps_json,script_code,variables_json,webhook_token,created_at,updated_at)
                  VALUES(?,?,?,?,?,?,?,?,?)""",("wf_demo_phone","Daily","Test",
                  json.dumps([{"type":"log_message","params":{"text":"sensitive"*5000}}]),
                  "secret-code","{}","secret-token","2025","2025"))
            with patch.object(runs,"db",store), patch.object(runs.runner,"active_runs_info",return_value=[
                    {"run_id":"r","assistance":{"id":"t1"},"step_states":{"key":"private-step"}}]):
                response=Response()
                snapshot=runs.mobile_snapshot(response, "workers")
                row=next(x for x in snapshot["workflows"] if x["id"]=="wf_demo_phone")
                self.assertEqual(row,{"id":"wf_demo_phone","name":"Daily","description":"Test","step_count":1})
                self.assertEqual(snapshot["stats"]["active_runs"],[{"run_id":"r","assistance":{"id":"t1"}}])
                self.assertIn("no-store",response.headers["cache-control"])
                inbox=runs.mobile_snapshot(response)
                self.assertNotIn("workflows",inbox)
                self.assertNotIn("pools",inbox)
                self.assertNotIn("queue",inbox["stats"])
                self.assertLess(len(json.dumps(row)),150)
                for i in range(7):
                    rid = store.create_run("wf_demo_phone", f"job-{i}", "manual", 1, {"key":"private"})
                    if i < 6:
                        store.update_run(rid, status="completed", result={"secret":"private"})
                recent = runs.mobile_snapshot(response, "monitor")["recent_runs"]
                self.assertEqual(len(recent), 5)
                self.assertEqual(recent[0]["workflow_name"], "job-5")
                self.assertNotIn("private", json.dumps(recent))
                pid = store.create_pool(DataPoolCreate(name="jobs"))["id"]
                pushed = store.push_pool_items(pid, [str(i) + "x"*500 for i in range(43)], summary=True)
                self.assertNotIn("items", pushed["pool"])
                first = runs.mobile_snapshot(response, "pools", pid)["pool"]
                last = runs.mobile_snapshot(response, "pools", pid, 100)["pool"]
                self.assertEqual((first["pages"], last["page"]), (2, 2))
                self.assertEqual((len(first["items"]), len(last["items"])), (40, 3))
                self.assertEqual(len(first["items"][0]["raw_text"]), 200)
                self.assertNotIn("value", first["items"][0])
                self.assertEqual(len(store.get_pool(pid)["items"]), 43)
                self.assertNotIn("items", store.reset_pool_items(pid, summary=True))

    def test_only_selected_pool_fetched(self):
        with patch.object(runs,"db") as store, patch.object(runs.runner,"active_runs_info",return_value=[]):
            store.get_stats.return_value = {}
            store.get_pool.return_value = {"id":"A"}
            self.assertEqual(runs.mobile_snapshot(Response(),"pools","A")["pool"],{"id":"A"})
            store.list_pools.assert_not_called()
            store.list_approvals.assert_not_called()
            store.mobile_workflows.assert_not_called()


class TunnelTests(unittest.TestCase):
    def setUp(self):
        self.cfg = GlobalConfig(mobile_pin="123456")
        self.enterContext(patch.object(tunnel.db,"get_global_config",return_value=self.cfg))
        self.enterContext(patch.object(tunnel.db,"save_global_config"))
        self.enterContext(patch.object(tunnel,"get_lan_ips",return_value=["192.168.1.20"]))
        self.enterContext(patch.object(tunnel,"find_cloudflared",return_value="test.exe"))
        self.manager = tunnel.TunnelManager()
        self.addCleanup(self.manager.stop,False)
        self.proc = Mock()
        self.proc.poll.return_value = None
        self.proc.stdout = io.StringIO("https://example.trycloudflare.com\nRegistered tunnel connection protocol=quic\n")
        self.popen = self.enterContext(patch.object(tunnel.subprocess,"Popen",return_value=self.proc))

    def until(self,phase):
        for _ in range(150):
            if self.manager.status()["phase"] == phase:
                return
            time.sleep(.01)
        self.fail(str(self.manager.status()))

    def test_tunnel_check_is_local_even_with_correct_pin(self):
        from main import app
        client = TestClient(app)
        self.addCleanup(client.close)
        with patch("app.api.tools.tunnel_manager.check_now") as check, patch("app.api.tools.mobile_info",return_value={}):
            response = client.post("/api/tools/tunnel/check",headers={
                "X-Forwarded-For":"mobile","X-AutoForge-Pin":"123456"})
            self.assertEqual(response.status_code,403)
            check.assert_not_called()
            self.assertEqual(client.post("/api/tools/tunnel/check").status_code,200)
            check.assert_called_once()

    def test_wait_for_registration_then_probe_and_ignore_old_reader(self):
        checking = threading.Event()
        def probe(url):
            return url.startswith("http://127.") or checking.wait(2)
        self.enterContext(patch.object(tunnel,"_reachable",side_effect=probe))
        self.manager.start()
        self.manager.start()
        self.until("verifying")
        self.assertEqual(self.manager.get_best_mobile_url()[1],"lan")
        self.assertFalse(self.manager.status()["ready"])
        checking.set()
        self.until("ready")
        self.assertEqual(self.manager.status()["protocol"],"quic")
        self.assertEqual(self.manager.get_best_mobile_url()[1],"tunnel")
        self.popen.assert_called_once()
        self.manager.stop()
        self.proc.stdout = io.StringIO("Registered tunnel connection\n")
        self.manager._watch_stream(self.proc,"https://wrong.example",threading.Event())
        self.assertFalse(self.manager.status()["public_url"])
        self.assertFalse(self.cfg.auto_start_tunnel)
        self.proc.terminate.assert_called_once()

    def test_hung_quick_url_is_not_ready_and_is_terminated(self):
        self.enterContext(patch.object(tunnel,"_reachable",return_value=True))
        self.proc.stdout = io.StringIO("https://example.trycloudflare.com\nERR DNS lookup failed\n")
        self.manager.start(timeout_sec=.05)
        self.until("retrying")
        self.assertIn("DNS",self.manager.status()["error"])
        self.assertFalse(self.manager.status()["ready"])
        self.proc.terminate.assert_called_once()
        self.assertEqual(self.manager.get_best_mobile_url()[1],"lan")

    def test_unprefixed_quick_limit_survives_exit_and_cannot_be_spammed(self):
        self.enterContext(patch.object(tunnel,"_reachable",return_value=True))
        self.proc.stdout = io.StringIO("quick tunnel provisioning failed with status 429\nERR exiting\n")
        self.proc.poll.return_value = 1
        self.manager.start()
        self.until("retrying")
        status = self.manager.status()
        self.assertTrue(status["rate_limited"])
        self.assertIn("429", status["error"])
        self.assertNotIn("7844", status["error"])
        # 退避秒数按 ceil 取整，CI 调度抖动可能多进一位，这里允许 ±1 秒误差
        self.assertTrue(59 <= status["retry_in"] <= 61, status["retry_in"])
        self.manager.check_now()
        self.manager.stop(False)
        self.manager.start()
        self.until("retrying")
        self.popen.assert_called_once()
        self.assertFalse(self.manager.status()["ready"])
        self.manager.stop(False)
        self.manager._limited_until = 0
        self.proc.stdout = io.StringIO("quick tunnel provisioning failed with status 429\n")
        self.manager.start()
        self.until("retrying")
        self.assertTrue(119 <= self.manager.status()["retry_in"] <= 121, self.manager.status()["retry_in"])
        self.assertIn("auto", self.popen.call_args.args[0])

    def test_quick_service_error_is_distinct_from_edge_connection(self):
        self.assertIn("503", tunnel._diagnose("quick tunnel provisioning failed with status 503"))
        self.assertIn("7844", tunnel._diagnose("ERR quic timeout"))
        self.assertIn("DNS", tunnel._diagnose("lookup api.trycloudflare.com failed"))

    def test_timeout_keeps_verified_link_but_mismatches_hide_it_immediately(self):
        probes = self.enterContext(patch.object(tunnel,"_reachable",side_effect=[
            True, True, None, True, False, None, True]))
        self.manager.start()
        self.until("ready")
        address = self.manager.status()["public_url"]
        self.manager.check_now()
        self.until("rechecking")
        self.assertEqual(self.manager.status()["public_url"],address)
        self.manager.check_now()
        self.until("ready")
        self.manager.check_now()
        self.until("verifying")
        self.assertFalse(self.manager.status()["public_url"])
        self.manager.check_now()
        for _ in range(100):
            if probes.call_count >= 6:
                break
            time.sleep(.01)
        self.assertEqual(self.manager.get_best_mobile_url()[1],"lan")
        self.manager.check_now()
        self.until("ready")
        self.assertEqual(self.manager.status()["public_url"],address)
        self.popen.assert_called_once()

    def test_retry_registration_switches_protocol_and_stays_on_working_route(self):
        self.enterContext(patch.object(tunnel,"_reachable",return_value=True))
        bad = Mock()
        bad.poll.return_value = 1
        bad.stdout = io.StringIO("ERR quic timeout\n")
        self.proc.stdout = io.StringIO("https://example.trycloudflare.com\nRegistered tunnel connection protocol=http2\n")
        self.popen.side_effect = [bad,self.proc]
        self.manager.start()
        self.until("retrying")
        self.manager.check_now()
        self.until("ready")
        self.assertIn("http2",self.popen.call_args.args[0])
        self.assertEqual(self.manager._preferred, "http2")
        self.manager.stop()
        self.manager.check_now()
        self.assertFalse(self.manager.status()["enabled"])

    def test_offline_on_boot_retries_and_can_be_stopped(self):
        self.cfg.auto_start_tunnel = True
        self.enterContext(patch.object(tunnel,"_reachable",return_value=False))
        self.manager.restore_on_boot()
        self.until("retrying")
        self.assertTrue(self.manager.status()["enabled"])
        self.manager.stop()
        self.assertFalse(self.manager.status()["enabled"])
        self.popen.assert_not_called()

    def test_fixed_token_does_not_override_explicit_stop(self):
        self.cfg.cloudflare_tunnel_token = "secret"
        self.cfg.public_base_url = "https://desktop.example"
        self.manager.restore_on_boot()
        self.assertFalse(self.manager.status()["enabled"])
        self.assertEqual(self.manager.get_best_mobile_url()[1],"lan")
        self.enterContext(patch.object(tunnel,"_reachable",return_value=True))
        self.manager.start()
        self.until("ready")
        self.assertNotIn("secret",self.popen.call_args.args[0])
        self.assertEqual(self.popen.call_args.kwargs["env"]["TUNNEL_TOKEN"],"secret")
        self.assertEqual(self.manager.status()["public_url"],self.cfg.public_base_url)

    def test_probe_rejects_other_pc_and_html_success(self):
        with patch.object(tunnel.httpx,"get") as get:
            response = get.return_value
            response.status_code = 200
            response.json.return_value = {"instance":"other"}
            self.assertFalse(tunnel._reachable("https://example.test"))
            response.json.return_value = {"instance":tunnel.PROBE_ID}
            self.assertTrue(tunnel._reachable("https://example.test"))
            response.json.side_effect = ValueError()
            self.assertFalse(tunnel._reachable("https://example.test"))
            response.status_code = 503
            self.assertIsNone(tunnel._reachable("https://example.test"))
            get.side_effect = httpx.ReadTimeout("slow")
            self.assertIsNone(tunnel._reachable("https://example.test"))


class DeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_slow_direct_subscriber_does_not_block_or_spawn_a_task_per_event(self):
        ready, blocked, sent = asyncio.Event(), asyncio.Event(), asyncio.Event()
        output = []
        async def write(frame):
            blocked.set()
            await ready.wait()
            output.append(json.loads(frame)["type"])
            if output[-1] == "assist_created":
                sent.set()

        disconnect = AsyncMock()
        feed = MobileOutbox(write, disconnect)
        self.addAsyncCleanup(feed.close)
        feed.post("recorder_finished", {"steps":["private"]})
        feed.post("run_started", {})
        await asyncio.wait_for(blocked.wait(), 2)
        def burst():
            for i in range(5000):
                feed.post("run_log", {"message":str(i)})
            feed.post("assist_created", {"run_id":"r"})
        await asyncio.to_thread(burst)
        self.assertLessEqual(len(feed._pending), feed.CAPACITY)
        ready.set()
        await asyncio.wait_for(sent.wait(), 2)
        self.assertEqual(output, ["run_started"] + ["run_log"] * 24 + ["assist_created"])
        disconnect.assert_not_called()

    async def test_old_backlog_is_replaced_with_snapshot_request_and_latest_event(self):
        feed = MobileOutbox(AsyncMock(), AsyncMock(), relayed=True)
        self.addAsyncCleanup(feed.close)
        for i in range(feed.CAPACITY + 1):
            feed.post("queue_updated", {"value":i})
        remaining = [json.loads(msg)["payload"] for msg in feed._pending]
        self.assertEqual(remaining, [{"type":"sync_required", "data":{}},
                                     {"type":"queue_updated", "data":{"value":feed.CAPACITY}}])
        await feed.close()
        feed.post("approval_created", {})
        self.assertFalse(feed._pending)


class RelayTests(unittest.TestCase):
    def test_token_file_failure_does_not_replace_existing_identity(self):
        relay = CloudRelayClient()
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        relay._token_path = root / "token"
        relay._token_path.write_text("unreadable", encoding="ascii")
        with self.assertRaises(DeviceTokenError):
            relay._ensure_device_token("pc_existing")
        self.assertEqual(relay._token_path.read_text("ascii"), "unreadable")
        relay._token_path = root / "token" / "unwritable"
        with self.assertRaises(DeviceTokenError):
            relay._ensure_device_token("pc_new")
        self.assertNotIn("pc_new", relay._device_tokens)

    def test_relay_auth_errors_and_explicit_registration_as_new_device(self):
        from app.api import vault

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"AUTOFORGE_RELAY_SECRET": "test-key",
                                                 "RUNFOLD_LICENSE_FILE": str(root / "licenses.json")}))
        hub = runpy.run_path(str(Path(__file__).resolve().parent.parent / "cloud-relay" / "server.py"))
        hub["verify_or_bind_device"]("pc_old", "Test", "original" * 6, "127.0.0.1")
        sock = self.enterContext(socket.socket())
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(hub["app"], log_level="error", lifespan="off"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(setattr, server, "should_exit", True)
        relay = CloudRelayClient()
        relay._token_path = root / "tokens"
        self.enterContext(patch("app.core.relay_client.relay_client", relay))
        self.enterContext(patch("app.core.tunnel_engine.tunnel_manager"))
        self.enterContext(patch.object(vault.hotkey_manager, "reload"))
        cfg = GlobalConfig(device_id="pc_old", mobile_pin="246810", cloud_relay_secret="wrong",
                           cloud_relay_url=f"ws://127.0.0.1:{sock.getsockname()[1]}/ws/device")

        def save(values):
            nonlocal cfg
            cfg = values.model_copy()
            return cfg

        self.enterContext(patch.object(vault.db, "get_global_config", side_effect=lambda: cfg.model_copy()))
        self.enterContext(patch.object(vault.db, "save_global_config", side_effect=save))

        def stop_relay():
            relay.stop()
            if relay._thread:
                relay._thread.join(timeout=4)
                self.assertFalse(relay._thread.is_alive())

        self.addCleanup(stop_relay)

        def wait_for(condition):
            for _ in range(1000):
                if condition():
                    return
                time.sleep(.01)
            self.fail("Expected relay state not reached: " + relay.status()["error"])

        wait_for(lambda: server.started)
        relay.start()
        wait_for(lambda: "密钥校验失败" in relay.status()["error"])
        self.assertFalse(relay.status()["device_token_mismatch"])
        vault.save_config(GlobalConfig(cloud_relay_secret=" test-key "))
        wait_for(lambda: relay.status()["device_token_mismatch"])
        self.assertEqual(cfg.device_id, "pc_old")
        previous = relay._ensure_device_token("pc_old")
        saved = vault.save_config(GlobalConfig(device_id=""))
        wait_for(lambda: relay.status()["connected"])
        self.assertFalse(relay.status()["device_token_mismatch"])
        self.assertNotEqual(saved["device_id"], "pc_old")
        self.assertEqual(saved["device_id"], relay.status()["device_id"])
        restored = CloudRelayClient()
        restored._token_path = relay._token_path
        self.assertEqual(restored._ensure_device_token("pc_old"), previous)
        self.assertEqual(restored._ensure_device_token(cfg.device_id), relay._ensure_device_token(cfg.device_id))

    def test_direct_mobile_subscription_checks_pin_and_detaches_hook(self):
        from main import ws_events, broadcaster
        from fastapi import FastAPI, WebSocketDisconnect
        api = FastAPI()
        api.websocket("/ws/events")(ws_events)
        config = GlobalConfig(mobile_pin="123456")
        before = len(broadcaster._hooks)
        with patch.object(tunnel.db, "get_global_config", return_value=config), TestClient(api) as client:
            with client.websocket_connect("/ws/events?client=mobile&pin=123456",
                                          headers={"X-Forwarded-For":"mobile"}) as ws:
                self.assertEqual(ws.receive_json()["type"], "hello")
                ws.send_text("ping")
                self.assertEqual(ws.receive_json()["type"], "pong")
                broadcaster.emit("assist_changed", {"run_id":"demo"})
                self.assertEqual(ws.receive_json()["type"], "assist_changed")
                config.mobile_pin = "654321"
                ws.send_text("ping")
                with self.assertRaises(WebSocketDisconnect) as close:
                    ws.receive_json()
                self.assertEqual(close.exception.code, 4401)
        self.assertEqual(len(broadcaster._hooks), before)

    def test_slow_mobile_queue_preserves_assistance_and_bounds_backlog(self):
        path=Path(__file__).resolve().parent.parent / "cloud-relay" / "server.py"
        feed=runpy.run_path(str(path))["MobileFeed"](Mock())
        for _ in range(5000):
            feed.enqueue("trace","run_log")
        self.assertEqual(feed.queue.qsize(),24)
        feed.enqueue("notify","assist_created")
        self.assertEqual(feed.queue.qsize(),25)
        for _ in range(8):
            feed.enqueue("change","pool_updated")
        self.assertEqual(feed.queue.qsize(),2)
        self.assertEqual(json.loads(feed.queue.get_nowait())["type"],"sync_required")

    def test_loopback_device_registration_http_forwarding_and_stop(self):
        # The test hub and fake PC API share an ephemeral loopback listener.
        path = Path(__file__).resolve().parent.parent / "cloud-relay" / "server.py"
        with patch.dict(os.environ,{"AUTOFORGE_RELAY_SECRET":"test-key","NO_PROXY":"127.0.0.1",
                                   "no_proxy":"127.0.0.1"}):
            hub = runpy.run_path(str(path))["app"]

            @hub.get("/assets/MobileApp-aB12_c-3.js")
            def mobile_bundle():
                return Response("bundle", headers={"Cache-Control":"public, max-age=31536000, immutable"})

            @hub.get("/api/runs/stats")
            def stats(request:Request):
                if request.headers.get("x-autoforge-pin") != "246810":
                    raise HTTPException(401,"invalid")
                return {"relayed":request.headers.get("x-runfold-relayed")}

            with socket.socket() as sock:
                sock.bind(("127.0.0.1",0))
                port = sock.getsockname()[1]
                server = uvicorn.Server(uvicorn.Config(hub,log_level="error",lifespan="off"))
                thread = threading.Thread(target=server.run,kwargs={"sockets":[sock]},daemon=True)
                thread.start()
                relay = CloudRelayClient()
                cfg = GlobalConfig(device_id="pc_test",device_name="Test",mobile_pin="246810",
                                   cloud_relay_url=f"ws://127.0.0.1:{port}/ws/device",cloud_relay_secret="test-key")
                try:
                    with patch("app.core.relay_client.SERVER_PORT",port), patch.object(
                            tunnel.db,"get_global_config",return_value=cfg):
                        for _ in range(500):
                            if server.started:
                                break
                            time.sleep(.01)
                        self.assertTrue(server.started)
                        relay.start()
                        for _ in range(1000):
                            if relay.status()["connected"]:
                                break
                            time.sleep(.01)
                        state = relay.status()
                        self.assertTrue(state["connected"],state["error"])
                        url = state["public_device_base"] + "/api/runs/stats"
                        self.assertEqual(httpx.get(url,trust_env=False).status_code,401)
                        res = httpx.get(url,headers={"X-AutoForge-Pin":"246810"},trust_env=False)
                        self.assertEqual(res.json(),{"relayed":"1"})
                        self.assertEqual(res.headers["cache-control"], "no-store")
                        bundle = httpx.get(state["public_device_base"] + "/assets/MobileApp-aB12_c-3.js", trust_env=False)
                        self.assertIn("immutable", bundle.headers["cache-control"])
                        from websockets.sync.client import connect
                        from websockets.exceptions import ConnectionClosed
                        stream=state["public_device_base"].replace("http://","ws://")+"/ws/events?pin=246810&client=mobile"
                        with connect(stream,open_timeout=5) as phone:
                            self.assertEqual(json.loads(phone.recv(timeout=4))["type"],"hello")
                            phone.send("ping")
                            self.assertEqual(json.loads(phone.recv(timeout=4))["type"],"pong")
                            relay.forward_event("assist_created",{"run_id":"example"})
                            self.assertEqual(json.loads(phone.recv(timeout=4))["type"],"assist_created")
                            self.assertFalse(relay.stop()["connected"])
                            with self.assertRaises(ConnectionClosed):
                                phone.recv(timeout=5)
                        relay._thread.join(timeout=4)
                        self.assertFalse(relay._thread.is_alive())
                finally:
                    with relay._lock:
                        relay._stop_locked()
                    server.should_exit = True
                    thread.join(timeout=5)

    def test_turn_credentials_from_authenticated_hub(self):
        path = Path(__file__).resolve().parent.parent / "cloud-relay" / "server.py"
        with patch.dict(os.environ,{"AUTOFORGE_RELAY_SECRET":"relay-test","RUNFOLD_TURN_SECRET":"example-signing-secret",
                                   "RUNFOLD_TURN_URLS":"turns:turn.example:443?transport=tcp"}):
            hub = runpy.run_path(str(path))
            with TestClient(hub["app"]) as client:
                with client.websocket_connect("/ws/device/pc_test",headers={"x-runfold-relay-key":"relay-test"}) as ws:
                    reg = ws.receive_json()
                    self.assertEqual(reg["type"],"registered")
                    self.assertNotIn("example-signing-secret",json.dumps(reg))
                    ws.send_json({"type":"ping"})
                    self.assertIn("turn",ws.receive_json())
            relay = CloudRelayClient()
            relay._connected = True
            relay._turn = relay._parse_turn(reg["turn"])
            self.assertIsNone(relay.media_server())
            relay._relay_ws_url = "wss://relay.example/ws/device"
            self.assertEqual(relay.media_server()["urls"],reg["turn"]["urls"])
            relay._turn["expires"] = 0
            self.assertIsNone(relay.media_server())

    def test_ws_handshake_without_registration_is_not_online(self):
        relay = CloudRelayClient()
        stop = threading.Event()
        async def recv():
            self.assertFalse(relay._connected)
            stop.set()
            return '{"type":"registered","device_id":"other"}'
        with patch("websockets.connect") as connect:
            connect.return_value.__aenter__ = AsyncMock(return_value=Mock(recv=recv))
            connect.return_value.__aexit__ = AsyncMock(return_value=False)
            asyncio.run(relay._connect_forever("wss://relay.example/ws/device","pc_test","PC","key",stop))
            self.assertFalse(relay._connected)
            self.assertNotIn("secret=",connect.call_args.args[0])

    def test_binary_stream_bridge_stun_broadcast_and_free_tier_soft_floor(self):
        from fastapi import WebSocket as FastApiWS
        path = Path(__file__).resolve().parent.parent / "cloud-relay" / "server.py"
        with patch.dict(os.environ, {
            "AUTOFORGE_RELAY_SECRET": "stream-key",
            "RUNFOLD_STUN_URLS": "stun:cn-east.example:3478,stun:global.example:3478",
            "RUNFOLD_TURN_SECRET": "turn-secret",
            "RUNFOLD_TURN_URLS": "turn:cn-east.example:3478?transport=udp",
            "RUNFOLD_RELAY_FREE_QUOTA_MB": "0.001",
            "RUNFOLD_RELAY_FLOOR_KBPS": "360",
            "NO_PROXY": "127.0.0.1",
            "no_proxy": "127.0.0.1",
        }):
            hub_mod = runpy.run_path(str(path))
            hub = hub_mod["app"]

            # Local PC mock endpoint for /api/remote/stream sharing the loopback test server
            @hub.websocket("/api/remote/stream")
            async def fake_local_stream(ws: FastApiWS):
                await ws.accept()
                handshake = await ws.receive_text()
                await ws.send_text("ack:" + handshake)
                payload = await ws.receive_bytes()
                await ws.send_bytes(b"frame:" + payload + (b"x" * 1600))
                await ws.close()

            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
                server = uvicorn.Server(uvicorn.Config(hub, log_level="error", lifespan="off"))
                thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
                thread.start()
                relay = CloudRelayClient()
                cfg = GlobalConfig(
                    device_id="pc_free",
                    device_name="FreePC",
                    mobile_pin="135790",
                    cloud_relay_url=f"ws://127.0.0.1:{port}/ws/device",
                    cloud_relay_secret="stream-key",
                )
                try:
                    with patch("app.core.relay_client.SERVER_PORT", port), patch.object(
                        tunnel.db, "get_global_config", return_value=cfg
                    ):
                        for _ in range(500):
                            if server.started:
                                break
                            time.sleep(.01)
                        self.assertTrue(server.started)
                        relay.start()
                        for _ in range(1000):
                            if relay.status()["connected"]:
                                break
                            time.sleep(.01)
                        st = relay.status()
                        self.assertTrue(st["connected"], st["error"])
                        self.assertTrue(st["stream_proxy"])
                        self.assertFalse(relay.relay_floor())
                        # Free users receive STUN servers for zero-cost P2P
                        self.assertEqual(
                            relay.stun_servers(),
                            [{"urls": ["stun:cn-east.example:3478", "stun:global.example:3478"]}],
                        )
                        from websockets.sync.client import connect
                        mobile_stream_url = f"ws://127.0.0.1:{port}/d/pc_free/api/remote/stream"
                        with connect(mobile_stream_url, open_timeout=5) as phone_ws:
                            phone_ws.send('{"nonce":"n1","proof":"p1"}')
                            self.assertEqual(phone_ws.recv(timeout=5), 'ack:{"nonce":"n1","proof":"p1"}')
                            phone_ws.send(b"input-bin")
                            reply = phone_ws.recv(timeout=5)
                            self.assertTrue(reply.startswith(b"frame:input-bin"))
                            self.assertGreater(len(reply), 1500)

                        # Metering should record bytes and enter soft-floor mode without disconnecting!
                        metrics_url = f"http://127.0.0.1:{port}/api/devices/pc_free/metrics"
                        self.assertEqual(httpx.get(metrics_url, trust_env=False).status_code, 403)
                        metrics = httpx.get(metrics_url, headers={"X-Runfold-Relay-Key": "stream-key"}, trust_env=False).json()
                        self.assertGreater(metrics["relay_bytes_out"], 1500)
                        self.assertEqual(metrics["stream_sessions"], 1)
                        self.assertTrue(metrics["quota"]["floor"])
                        self.assertEqual(metrics["quota"]["floor_kbps"], 360)
                        # Paid TURN credentials are withheld once free quota hits floor, while STUN stays available!
                        self.assertEqual(hub_mod["turn_config"]("pc_free"), {})
                        self.assertEqual(len(hub_mod["stun_config"]()), 2)
                        relay.stop()
                        relay._thread.join(timeout=4)
                finally:
                    with relay._lock:
                        relay._stop_locked()
                    server.should_exit = True
                    thread.join(timeout=5)

    def test_license_generate_redeem_unlock_quota_and_revoke(self):
        path = Path(__file__).resolve().parent.parent / "cloud-relay" / "server.py"
        temp_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        lic_file = temp_dir / "licenses.json"
        with patch.dict(os.environ, {
            "AUTOFORGE_RELAY_SECRET": "lic-relay-key",
            "RUNFOLD_ADMIN_SECRET": "lic-admin-key",
            "RUNFOLD_LICENSE_FILE": str(lic_file),
            "RUNFOLD_RELAY_FREE_QUOTA_MB": "0.001",
            "RUNFOLD_RELAY_PRO_QUOTA_MB": "20480",
        }):
            hub_mod = runpy.run_path(str(path))
            with TestClient(hub_mod["app"]) as client:
                # Unauthorized generate is rejected
                self.assertEqual(client.post("/api/admin/licenses/generate", json={"count": 1}).status_code, 403)
                # Generate 2 Pro 30-day keys (1 device max to test device limit)
                gen = client.post(
                    "/api/admin/licenses/generate",
                    headers={"X-Runfold-Admin-Key": "lic-admin-key"},
                    json={"count": 2, "tier": "pro", "days": 30, "max_devices": 1, "note": "闲鱼月卡"},
                )
                self.assertEqual(gen.status_code, 200)
                code = gen.json()["codes"][0]
                self.assertTrue(code.startswith("RF-PRO-"))
                self.assertTrue(lic_file.is_file())

                # Simulate free device exceeding 1KB quota -> hits floor
                hub_mod["record_relay_bytes"]("pc_buyer", bytes_out=5000)
                self.assertTrue(hub_mod["quota_status"]("pc_buyer")["floor"])

                # Redeem key -> immediately unlocks Pro tier & clears floor!
                red = client.post(
                    "/api/licenses/redeem",
                    headers={"X-Runfold-Relay-Key": "lic-relay-key"},
                    json={"code": code, "device_id": "pc_buyer", "device_name": "BuyerPC"},
                )
                self.assertEqual(red.status_code, 200, red.text)
                self.assertEqual(red.json()["license"]["tier"], "pro")
                self.assertTrue(red.json()["license"]["active"])
                self.assertFalse(red.json()["quota"]["floor"])

                # Second device on a 1-device key is rejected
                dup = client.post(
                    "/api/licenses/redeem",
                    headers={"X-Runfold-Relay-Key": "lic-relay-key"},
                    json={"code": code, "device_id": "pc_other"},
                )
                self.assertEqual(dup.status_code, 409)

                # Revoking key immediately drops buyer back to free floor
                rev = client.post(
                    "/api/admin/licenses/revoke",
                    headers={"X-Runfold-Admin-Key": "lic-admin-key"},
                    json={"code": code},
                )
                self.assertEqual(rev.status_code, 200)
                self.assertEqual(hub_mod["device_license"]("pc_buyer")["tier"], "free")
                self.assertTrue(hub_mod["quota_status"]("pc_buyer")["floor"])

                # Extend restores + extends license, unbind clears bound PCs, /admin & /api/admin/devices work
                ext = client.post(
                    "/api/admin/licenses/extend",
                    headers={"X-Runfold-Admin-Key": "lic-admin-key"},
                    json={"code": code, "add_days": 30},
                )
                self.assertEqual(ext.status_code, 200)
                self.assertTrue(hub_mod["device_license"]("pc_buyer")["active"])
                unb = client.post(
                    "/api/admin/licenses/unbind",
                    headers={"X-Runfold-Admin-Key": "lic-admin-key"},
                    json={"code": code, "device_id": ""},
                )
                self.assertEqual(unb.status_code, 200)
                self.assertEqual(unb.json()["license"]["devices"], [])
                devs = client.get("/api/admin/devices", headers={"X-Runfold-Admin-Key": "lic-admin-key"})
                self.assertEqual(devs.status_code, 200)
                self.assertTrue(any(d["device_id"] == "pc_buyer" for d in devs.json()["devices"]))
                admin_page = client.get("/admin")
                self.assertEqual(admin_page.status_code, 200)
                self.assertIn("Runfold", admin_page.text)

    def test_admin_secret_isolation_anti_spoofing_turn_gating_and_persistence(self):
        path = Path(__file__).resolve().parent.parent / "cloud-relay" / "server.py"
        temp_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        lic_file = temp_dir / "licenses.json"

        # 1. Equal RUNFOLD_ADMIN_SECRET and AUTOFORGE_RELAY_SECRET must be rejected (503)
        with patch.dict(os.environ, {
            "AUTOFORGE_RELAY_SECRET": "same-secret-123",
            "RUNFOLD_ADMIN_SECRET": "same-secret-123",
            "RUNFOLD_LICENSE_FILE": str(lic_file),
        }):
            bad_mod = runpy.run_path(str(path))
            with TestClient(bad_mod["app"]) as bad_client:
                self.assertEqual(
                    bad_client.get("/api/admin/licenses", headers={"X-Runfold-Admin-Key": "same-secret-123"}).status_code,
                    503,
                )

        # 2. Properly isolated secrets + brute-force lockout + device_token anti-spoofing + TURN gating + persistence
        with patch.dict(os.environ, {
            "AUTOFORGE_RELAY_SECRET": "bundled-client-secret",
            "RUNFOLD_ADMIN_SECRET": "isolated-owner-admin-secret",
            "RUNFOLD_TURN_SECRET": "gz-turn-secret",
            "RUNFOLD_TURN_URLS": "turn:43.139.223.159:3478?transport=udp",
            "RUNFOLD_LICENSE_FILE": str(lic_file),
            "RUNFOLD_RELAY_FREE_QUOTA_MB": "1024",
            "RUNFOLD_MAX_AUTH_FAILS": "3",
            "RUNFOLD_TRUSTED_PROXY_HOPS": "1",
        }):
            hub_mod = runpy.run_path(str(path))
            with TestClient(hub_mod["app"]) as client:
                # Client-bundled secret CANNOT log into /admin; 3 wrong tries triggers HTTP 429 lockout
                for _ in range(3):
                    r = client.get(
                        "/api/admin/licenses",
                        headers={"X-Runfold-Admin-Key": "bundled-client-secret", "X-Forwarded-For": "203.0.113.9"},
                    )
                    self.assertEqual(r.status_code, 403)
                locked = client.get(
                    "/api/admin/licenses",
                    headers={"X-Runfold-Admin-Key": "isolated-owner-admin-secret", "X-Forwarded-For": "203.0.113.9"},
                )
                self.assertEqual(locked.status_code, 429)

                # Legitimate admin IP succeeds
                admin_headers = {"X-Runfold-Admin-Key": "isolated-owner-admin-secret", "X-Forwarded-For": "198.51.100.1"}
                gen = client.post(
                    "/api/admin/licenses/generate",
                    headers=admin_headers,
                    json={"count": 1, "tier": "pro", "days": 30, "max_devices": 2, "note": "闲鱼买家A", "batch": "XY-01"},
                )
                self.assertEqual(gen.status_code, 200)
                self.assertEqual(gen.json()["batch"], "XY-01")
                code = gen.json()["codes"][0]

                # Update buyer note inline
                note_res = client.post(
                    "/api/admin/licenses/note",
                    headers=admin_headers,
                    json={"code": code, "note": "闲鱼买家A-已好评"},
                )
                self.assertEqual(note_res.status_code, 200)
                self.assertEqual(note_res.json()["license"]["note"], "闲鱼买家A-已好评")

                # Device connects with its device_token; in commercial mode, Free tier gets NO TURN credentials
                dev_token = "a" * 48
                with client.websocket_connect(
                    "/ws/device/pc_vip",
                    headers={"x-runfold-relay-key": "bundled-client-secret", "x-runfold-device-token": dev_token},
                ) as ws:
                    reg = ws.receive_json()
                    self.assertEqual(reg["type"], "registered")
                    self.assertEqual(reg["turn"], {})
                    # Report TURN bytes delta via ping
                    ws.send_json({"type": "ping", "turn_bytes_delta": 204800})
                    pong = ws.receive_json()
                    self.assertGreaterEqual(pong["quota"]["used_bytes"], 204800)

                # Spoofing pc_vip without matching X-Runfold-Device-Token is blocked on redeem & WS!
                spoof_redeem = client.post(
                    "/api/licenses/redeem",
                    headers={"X-Runfold-Relay-Key": "bundled-client-secret", "X-Runfold-Device-Token": "b" * 48},
                    json={"code": code, "device_id": "pc_vip"},
                )
                self.assertEqual(spoof_redeem.status_code, 403)

                # Legitimate pc_vip redeems Pro key -> immediately receives Guangzhou TURN credentials!
                ok_redeem = client.post(
                    "/api/licenses/redeem",
                    headers={"X-Runfold-Relay-Key": "bundled-client-secret", "X-Runfold-Device-Token": dev_token},
                    json={"code": code, "device_id": "pc_vip"},
                )
                self.assertEqual(ok_redeem.status_code, 200)
                self.assertIn("urls", hub_mod["turn_config"]("pc_vip"))

                # Admin ban blocks device immediately; unban restores access
                ban_res = client.post(
                    "/api/admin/devices/ban",
                    headers=admin_headers,
                    json={"device_id": "pc_vip", "banned": True},
                )
                self.assertEqual(ban_res.status_code, 200)
                allowed, _, _ = hub_mod["verify_or_bind_device"]("pc_vip", "VIP", dev_token, "127.0.0.1")
                self.assertFalse(allowed)

                client.post(
                    "/api/admin/devices/ban",
                    headers=admin_headers,
                    json={"device_id": "pc_vip", "banned": False},
                )
                allowed2, _, _ = hub_mod["verify_or_bind_device"]("pc_vip", "VIP", dev_token, "127.0.0.1")
                self.assertTrue(allowed2)

                # Full backup endpoint returns licenses, devices, and usage
                hub_mod["_save_usage"](force=True)
                bkp = client.get("/api/admin/backup", headers=admin_headers)
                self.assertEqual(bkp.status_code, 200)
                self.assertIn(code, bkp.json()["licenses"])
                self.assertIn("pc_vip", bkp.json()["devices"])
                self.assertEqual(bkp.json()["usage"]["pc_vip"]["turn_bytes"], 204800)

            # 3. Simulate container restart: reload module from disk and verify usage + licenses + device tokens persist!
            reloaded = runpy.run_path(str(path))
            self.assertEqual(reloaded["get_usage"]("pc_vip").turn_bytes, 204800)
            self.assertEqual(reloaded["device_license"]("pc_vip")["tier"], "pro")
            ok_reload, _, _ = reloaded["verify_or_bind_device"]("pc_vip", "VIP", "wrong-token", "127.0.0.1")
            self.assertFalse(ok_reload)

    def test_keep_awake_guard_lifecycle(self):
        from app.core.keep_awake import KeepAwakeGuard
        guard = KeepAwakeGuard()
        guard.start()
        time.sleep(0.05)
        guard.stop()
        self.assertFalse(guard.active)

    def test_multi_device_pairing_and_concurrent_sessions(self):
        from app.core.remote import DesktopAccess, signature
        temp_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store_path = temp_dir / ".remote-device"
        acc = DesktopAccess(store_path)
        code = acc.enable(keyboard=True, direct=True, shortcuts=True, clipboard=True)

        # Device A pairs using the QR code
        n1 = acc.challenge()
        c1 = "1" * 64
        b1, _ = acc.pair(n1, c1, signature(code, n1, "pair", c1))
        k1 = signature(code, n1, "device", c1)

        # Device B pairs using the SAME QR code without revoking Device A!
        n2 = acc.challenge()
        c2 = "2" * 64
        b2, _ = acc.pair(n2, c2, signature(code, n2, "pair", c2))
        k2 = signature(code, n2, "device", c2)

        self.assertNotEqual(b1, b2)
        self.assertEqual(acc.status()["device_count"], 2)
        self.assertTrue(acc.valid(k1))
        self.assertTrue(acc.valid(k2))

        # Both devices can authenticate independently after restart
        reloaded = DesktopAccess(store_path)
        self.assertEqual(reloaded.status()["device_count"], 2)
        self.assertTrue(reloaded.valid(k1))
        self.assertTrue(reloaded.valid(k2))
        vn1 = reloaded.challenge(b1)
        self.assertEqual(reloaded.verify(vn1, signature(k1, vn1, "offer", "sdp1"), "offer", "sdp1"), k1)
        vn2 = reloaded.challenge(b2)
        self.assertEqual(reloaded.verify(vn2, signature(k2, vn2, "offer", "sdp2"), "offer", "sdp2"), k2)

        # Concurrent sessions tracked cleanly
        s1, s2 = Mock(nonce="n1"), Mock(nonce="n2")
        reloaded.add_session("n1", s1)
        reloaded.add_session("n2", s2)
        self.assertEqual(reloaded.status()["active_sessions"], 2)
        self.assertIs(reloaded.get_session("n1"), s1)
        self.assertIs(reloaded.get_session("n2"), s2)
        self.assertFalse(reloaded.remove_session(s1))
        self.assertTrue(reloaded.remove_session(s2))

    def test_fixed_qr_decision_survives_studio_refresh(self):
        from app.api import remote
        from app.core.remote import DesktopAccess

        access = DesktopAccess()
        self.enterContext(patch.object(remote, "access", access))
        self.enterContext(patch.object(remote, "ice_servers", return_value=[]))
        self.enterContext(patch.object(remote.db, "get_global_config", return_value=GlobalConfig(mobile_pin="654321")))
        self.enterContext(patch.object(remote.broadcaster, "emit"))
        for action, expected, client_char in [
            ("approve_pair", "approved", "a"),
            ("reject_pair", "rejected", "b"),
        ]:
            phone = remote.PairRequest(client=client_char * 64, label="Android 手机")
            with self.subTest(action=action):
                request = remote.pair_request(phone)
                self.assertEqual(remote.pair_request(phone), request)
                pid = request["pending_id"]
                decision = remote.Grant(action=action, pending_id=pid)
                self.assertEqual(remote.grant(decision)["pending_pairs"], [])
                self.assertEqual(remote.status()["pending_pairs"], [])
                with self.assertRaises(HTTPException):
                    remote.grant(decision)
                result = remote.pair_status(pid)
                self.assertEqual(result["status"], expected)
                if expected == "approved":
                    self.assertEqual(result["pin"], "654321")
                    self.assertTrue(access.valid(result["key"]))
                else:
                    self.assertEqual(result, {"status": "rejected"})
                self.assertEqual(remote.pair_status(pid), {"status": "expired"})

    def test_pin_pair_and_relay_stream_negotiation(self):
        from fastapi import FastAPI
        from app.api import remote
        from app.core.remote import DesktopAccess, signature

        app = FastAPI()
        app.include_router(remote.router)
        client = self.enterContext(TestClient(app))
        access = DesktopAccess()
        self.enterContext(patch.object(remote, "access", access))
        self.enterContext(patch.object(remote, "ice_servers", return_value=[]))
        self.enterContext(patch.object(remote.db, "get_global_config", return_value=GlobalConfig(mobile_pin="654321")))
        self.enterContext(patch.object(remote.broadcaster, "emit"))
        url = "/api/remote/pair-request"
        phone = {"client": "phone-a"}
        pending = client.post(url, json=phone).json()["pending_id"]
        other = client.post(url, json={"client": "phone-b"}).json()["pending_id"]
        for pin in ("123456", "错误"):
            self.assertEqual(client.post(url, json={**phone, "pin": pin}).status_code, 403)
            self.assertFalse(access.status()["paired"])
        pair = client.post(url, json={**phone, "pin": "654321"}).json()
        self.assertEqual(pair["status"], "approved")
        self.assertEqual(access.poll_pair(pending), {"status": "expired"})
        self.assertEqual([p["pending_id"] for p in access.pending_pairs()], [other])
        with self.assertRaises(LookupError):
            access.approve_pair(pending)

        cancel_url = f"/api/remote/pair-status/{other}/cancel"
        client.post(cancel_url, json=phone)
        self.assertEqual(access.poll_pair(other)["status"], "pending")
        for _ in range(2):
            self.assertEqual(client.post(cancel_url, json={"client": "phone-b"}).status_code, 200)
        self.assertFalse(access.pending_pairs())
        self.assertTrue(access.has_binding(pair["binding"]))

        headers = {"X-AutoForge-Pin": pair["pin"]}
        challenge = client.post("/api/remote/challenge", json={}, headers=headers).json()
        self.assertTrue(challenge["stream_start"])
        nonce, key = challenge["nonce"], pair["key"]
        body = {"nonce": nonce, "proof": signature(key, nonce, "stream", "", "")}
        claim = self.enterContext(patch.object(remote, "claim", return_value=Mock(key=key, nonce=nonce)))
        start = "/api/remote/stream/start"
        self.assertEqual(client.post(start, json=body).status_code, 403)
        self.assertEqual(client.post(start, json=body, headers=headers).json(),
                         {"proof": signature(key, nonce, "stream-ready")})
        # Both routes use the same signed claim; replay on the other path must fail.
        self.assertEqual(client.post("/api/remote/stream", json=body, headers=headers).status_code, 403)
        claim.assert_called_once()

    def test_fixed_qr_first_approval_and_pin_honor_local_permissions(self):
        from app.core.remote import DesktopAccess

        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / ".remote-device"
        DesktopAccess(path).permissions("", direct=False, keyboard=False, shortcuts=True, clipboard=False)
        access = DesktopAccess(path)
        self.assertFalse(access.status()["paired"])
        self.assertFalse(any(access.status()["pair_defaults"].values()))
        first = access.request_pair("first")
        access.approve_pair(first["pending_id"])
        second = access.request_pair("second", pin="123456", expected_pin="123456")
        self.assertTrue(access.valid(second["key"]))
        self.assertEqual(access.status()["device_count"], 2)
        restored = DesktopAccess(path)
        for permission in ("direct", "keyboard", "shortcuts", "clipboard"):
            self.assertFalse(restored.status()[permission])
        self.assertFalse(any(device["direct"] for device in restored.list_devices()))

    def test_fixed_qr_rescan_and_revocation_before_collection(self):
        from app.core.remote import DesktopAccess

        access = DesktopAccess()

        def approve(client):
            pid = access.request_pair(client, "Android 手机")["pending_id"]
            access.approve_pair(pid)
            return pid

        old = approve("phone-a")
        access.permissions(access.binding, direct=False, keyboard=False, shortcuts=False, clipboard=False)
        current = approve("phone-a")
        state = access.status()
        self.assertEqual(state["device_count"], 1)
        for permission in ("direct", "keyboard", "shortcuts", "clipboard"):
            self.assertFalse(state[permission])
        self.assertEqual(access.poll_pair(old), {"status": "expired"})
        other = approve("phone-b")
        self.assertEqual(access.status()["device_count"], 2)
        access.revoke_device(access.binding)
        self.assertEqual(access.poll_pair(other), {"status": "expired"})
        self.assertTrue(access.valid(access.poll_pair(current)["key"]))
        last = approve("phone-a")
        access.revoke()
        self.assertEqual(access.poll_pair(last), {"status": "expired"})

    def test_fixed_qr_pair_request_approval_and_single_device_revoke(self):
        from app.core.remote import DesktopAccess
        temp_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        acc = DesktopAccess(temp_dir / ".remote-device")

        # 1. Phone A scans fixed QR -> pending with 4-digit verify code
        req_a = acc.request_pair("client_aaa", "iPhone", pin="", expected_pin="654321")
        self.assertEqual(req_a["status"], "pending")
        self.assertEqual(len(req_a["verify_code"]), 4)
        self.assertEqual(len(acc.pending_pairs()), 1)

        # 2. PC user clicks "同意连接" -> Phone A polls and receives binding + one-time key
        acc.approve_pair(req_a["pending_id"], approve=True)
        polled = acc.poll_pair(req_a["pending_id"])
        self.assertEqual(polled["status"], "approved")
        self.assertTrue(acc.valid(polled["key"]))
        # Second poll is expired (one-time key delivery)
        self.assertEqual(acc.poll_pair(req_a["pending_id"])["status"], "expired")

        # 3. Phone B pairs instantly using PIN
        req_b = acc.request_pair("client_bbb", "Android 手机", pin="654321", expected_pin="654321")
        self.assertEqual(req_b["status"], "approved")
        self.assertTrue(acc.valid(req_b["key"]))
        self.assertEqual(len(acc.list_devices()), 2)

        # 4. PC deletes ONLY Phone A -> Phone A must re-scan, Phone B remains valid!
        self.assertTrue(acc.revoke_device(polled["binding"]))
        self.assertFalse(acc.valid(polled["key"]))
        self.assertTrue(acc.valid(req_b["key"]))
        self.assertEqual(len(acc.list_devices()), 1)
        self.assertEqual(acc.list_devices()[0]["binding"], req_b["binding"])


class RelaySecurityTests(unittest.TestCase):
    def test_spoofed_forwarded_for_cannot_bypass_lockout_or_impersonate_legacy_device(self):
        path = Path(__file__).resolve().parent.parent / "cloud-relay" / "server.py"
        temp_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with patch.dict(os.environ, {
            "AUTOFORGE_RELAY_SECRET": "relay-secret",
            "RUNFOLD_ADMIN_SECRET": "admin-secret",
            "RUNFOLD_LICENSE_FILE": str(temp_dir / "licenses.json"),
            "RUNFOLD_MAX_AUTH_FAILS": "2",
            "RUNFOLD_TRUSTED_PROXY_HOPS": "",
            "RUNFOLD_RESOLVE_RATE_LIMIT": "2",
        }):
            hub = runpy.run_path(str(path))
            self.assertEqual(
                hub["_client_ip_from"]("127.0.0.1", {"x-forwarded-for": "1.2.3.4"}),
                "127.0.0.1",
            )
            with TestClient(hub["app"]) as client:
                # Rotating spoofed X-Forwarded-For headers must still share the real peer bucket.
                for spoof in ("203.0.113.1", "203.0.113.2"):
                    r = client.get(
                        "/api/admin/licenses",
                        headers={"X-Runfold-Admin-Key": "wrong", "X-Forwarded-For": spoof},
                    )
                    self.assertEqual(r.status_code, 403)
                locked = client.get(
                    "/api/admin/licenses",
                    headers={"X-Runfold-Admin-Key": "admin-secret", "X-Forwarded-For": "203.0.113.3"},
                )
                self.assertEqual(locked.status_code, 429)

                # Legacy device metadata without token_hash cannot be claimed by a new caller.
                hub["DEVICE_META"]["pc_legacy"] = {
                    "device_id": "pc_legacy", "name": "Old PC", "token_hash": "",
                    "created_at": 1, "last_ip": "127.0.0.1", "banned": False,
                }
                allowed, reason, issued = hub["verify_or_bind_device"](
                    "pc_legacy", "Attacker", "a" * 48, "127.0.0.1"
                )
                self.assertFalse(allowed)
                self.assertFalse(issued)
                self.assertIn("凭证", reason)

                # Connect-code lookups are rate limited even when resolving unknown codes.
                self.assertEqual(client.get("/api/resolve/770000001").status_code, 404)
                self.assertEqual(client.get("/api/resolve/770000001").status_code, 404)
                self.assertEqual(client.get("/api/resolve/770000001").status_code, 429)
