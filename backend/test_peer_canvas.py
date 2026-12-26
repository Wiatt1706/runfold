"""Comprehensive tests for peer-to-peer persistent trust, multi-controller cursors, LOD streaming,
Sunlogin connect codes, cloud-relay resolution, and Control Canvas fleet storage."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import runpy
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import httpx
import numpy as np
from av import VideoFrame
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.remote import DesktopAccess, signature
from app.database import Database
from app.models import GlobalConfig


class PeerTrustAndCursorTests(unittest.TestCase):
    def test_permanent_vs_session_vs_timed_persistence_and_single_revoke(self):
        temp_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store_path = temp_dir / ".remote-device"
        acc = DesktopAccess(store_path)

        # 1. Permanent desktop peer with custom logo/color & view-only control=False
        perm_client = "a" * 64
        p1 = acc.request_pair(
            perm_client, "设计主机",
            device_kind="desktop", logo="spark", color="#e11d48", want_permanent=True,
        )
        self.assertEqual(p1["status"], "pending")
        acc.approve_pair(
            p1["pending_id"], approve=True,
            direct=True, control=False, keyboard=False, clipboard=False, trust_mode="permanent",
        )
        res1 = acc.poll_pair(p1["pending_id"])
        self.assertEqual(res1["status"], "approved")
        self.assertEqual(res1["trust_mode"], "permanent")

        # 2. One-time session mobile peer
        p2 = acc.request_pair(
            "mobile-temp", "临时手机",
            device_kind="mobile", logo="terminal", color="#059669", want_permanent=False,
        )
        acc.approve_pair(p2["pending_id"], approve=True, trust_mode="session")
        res2 = acc.poll_pair(p2["pending_id"])
        self.assertEqual(res2["trust_mode"], "session")

        # 3. Timed 24h peer
        p3 = acc.request_pair("desktop-timed", "访客电脑", device_kind="desktop")
        acc.approve_pair(p3["pending_id"], approve=True, trust_mode="timed", ttl_hours=24)
        res3 = acc.poll_pair(p3["pending_id"])
        self.assertEqual(res3["trust_mode"], "timed")

        # Simulate full process restart / software upgrade (reload from disk!)
        reloaded = DesktopAccess(store_path)
        self.assertTrue(reloaded.valid(res1["key"]))
        self.assertFalse(reloaded.valid(res2["key"]))  # session grant does NOT survive restart
        self.assertTrue(reloaded.valid(res3["key"]))   # unexpired timed grant survives restart

        # Silent cryptographic re-authorization after update: same 64-char client auto-approves with zero duplicate!
        reauth = reloaded.request_pair(perm_client, "设计主机", device_kind="desktop", logo="spark", color="#e11d48")
        self.assertEqual(reauth["status"], "approved")
        self.assertEqual(reauth["binding"], res1["binding"])
        self.assertEqual(reauth["key"], res1["key"])
        self.assertEqual(len(reloaded.list_devices()), 2)  # p1 + p3 only, zero duplicate!

        dev1 = reloaded.device_for_binding(res1["binding"])
        self.assertIsNotNone(dev1)
        self.assertEqual(dev1["device_kind"], "desktop")
        self.assertEqual(dev1["logo"], "spark")
        self.assertEqual(dev1["color"], "#e11d48")
        self.assertFalse(dev1["control"])

        # Live permission update applies cleanly without dropping peer 3
        self.assertTrue(reloaded.update_device(res1["binding"], control=True, keyboard=True, clipboard=True))
        dev1_after = reloaded.device_for_binding(res1["binding"])
        self.assertTrue(dev1_after["control"])
        self.assertTrue(dev1_after["keyboard"])

        # Single-device revoke kicks ONLY target device's active session while keeping other devices alive
        s1 = Mock(key=res1["key"], binding=res1["binding"], nonce="n1", session_id="s1", closed=Mock(is_set=lambda: False))
        s1_closed = Mock(key=res1["key"], binding=res1["binding"], nonce="n1c", session_id="s1c", closed=Mock(is_set=lambda: True))
        s3 = Mock(key=res3["key"], binding=res3["binding"], nonce="n3", session_id="s3", closed=Mock(is_set=lambda: False))
        reloaded.add_session("n1", s1)
        reloaded.add_session("n1c", s1_closed)
        reloaded.add_session("n3", s3)
        # active_connections must ignore closed sessions and deduplicate by binding
        self.assertEqual(len(reloaded.active_connections()), 2)
        self.assertTrue(reloaded.revoke_device(res1["binding"]))
        s1.end.assert_called_once()
        s3.end.assert_not_called()
        self.assertFalse(reloaded.valid(res1["key"]))
        self.assertTrue(reloaded.valid(res3["key"]))
        # Once revoked, silent re-auth is rejected and falls back to pending manual approval
        self.assertEqual(reloaded.request_pair(perm_client, "设计主机")["status"], "pending")

    def test_multiplayer_cursors_and_per_session_control_enforcement(self):
        from app.core import remote_media as media
        from app.core.remote_stream import DesktopStream

        acc = DesktopAccess()
        r_view = acc.request_pair("viewer-a", "观摩主机", device_kind="desktop", logo="orbit", color="#7c3aed")
        acc.approve_pair(r_view["pending_id"], control=False, keyboard=False, clipboard=False, trust_mode="permanent")
        k_view = acc.poll_pair(r_view["pending_id"])["key"]

        r_ctrl = acc.request_pair("ctrl-b", "主控手机", device_kind="mobile", logo="bolt", color="#059669")
        acc.approve_pair(r_ctrl["pending_id"], control=True, keyboard=True, shortcuts=True, clipboard=True, trust_mode="permanent")
        k_ctrl = acc.poll_pair(r_ctrl["pending_id"])["key"]

        fake_engine = Mock()

        class FakeInput:
            def __new__(cls, **kwargs):
                return fake_engine

        async def run_check():
            with (
                patch.object(media, "access", acc),
                patch("app.core.remote_stream.access", acc),
                patch("app.core.remote.InputEngine", FakeInput),
                patch.object(media, "desktop_size", return_value=(640, 360)),
                patch.object(media, "interactive_desktop", return_value=True),
                patch.object(media, "get_cursor_pos", return_value=(100, 100)),
                patch.object(media.Screen, "read", return_value=VideoFrame.from_ndarray(np.zeros((360, 640, 3), dtype=np.uint8), format="bgr24")) as mock_read,
            ):
                s_view = media.Session(k_view, "", [])
                s_ctrl = media.Session(k_ctrl, "", [])
                s_view.session_id = "sv1"
                s_ctrl.session_id = "sc2"
                s_view.nonce = "a" * 32
                s_ctrl.nonce = "b" * 32
                acc.add_session(s_view.nonce, s_view)
                acc.add_session(s_ctrl.nonce, s_ctrl)

                now_ms = int(time.monotonic() * 1000)
                s_view.receive({"op": "alive", "tick": now_ms, "profile": "thumb", "local_pointer": True}, False)
                s_ctrl.receive({"op": "alive", "tick": now_ms, "profile": "micro", "local_pointer": True}, False)

                # View-only session CANNOT click or move the physical OS mouse!
                s_view.receive({"op": "down", "seq": 1, "gesture": 1, "tick": now_ms, "x": 0.25, "y": 0.25}, False)
                fake_engine.mouse_down.assert_not_called()

                # View-only session CAN emit its colored cursor indicator
                s_view.receive({"op": "cursor", "seq": 2, "gesture": 1, "tick": now_ms, "x": 0.2, "y": 0.3}, False)

                # Full-control session CAN click and broadcasts its colored cursor
                s_ctrl.receive({"op": "down", "seq": 1, "gesture": 1, "tick": now_ms, "x": 0.75, "y": 0.5}, False)
                fake_engine.mouse_down.assert_called_once_with("left")

                sample_for_view = s_view.sample()
                cursors = {c["id"]: c for c in sample_for_view["remote_cursors"]}
                self.assertIn("sv1", cursors)
                self.assertIn("sc2", cursors)
                self.assertTrue(cursors["sv1"]["self"])
                self.assertFalse(cursors["sc2"]["self"])
                self.assertEqual(cursors["sv1"]["color"], "#7c3aed")
                self.assertEqual(cursors["sv1"]["logo"], "orbit")
                self.assertEqual(cursors["sc2"]["color"], "#059669")
                self.assertEqual(cursors["sc2"]["logo"], "bolt")
                self.assertTrue(cursors["sc2"]["clicking"])

                # Test LOD profiles + paused zero-pixel hibernation on DesktopStream
                stream = DesktopStream(s_ctrl)
                s_ctrl.stream = stream
                self.assertEqual(s_ctrl.track.profile, "micro")
                s_ctrl.paused = True
                mock_read.reset_mock()
                paused_pkt = await stream.frame()
                self.assertGreater(len(paused_pkt), 28)
                self.assertLess(len(paused_pkt), 2048)
                mock_read.assert_not_called()  # Zero screen capture while paused!

                # Ending s_ctrl removes its cursor from active_cursors
                s_ctrl.end()
                remaining_ids = [c["id"] for c in acc.active_cursors()]
                self.assertNotIn("sc2", remaining_ids)
                s_view.end()
                await s_view.pc.close()
                await s_ctrl.pc.close()

        asyncio.run(run_check())

    def test_mouse_control_arbiter_prevents_fighting_and_supports_clean_takeover(self):
        from app.core import remote_media as media

        acc = DesktopAccess()
        r1 = acc.request_pair("op-a", "操作员A", device_kind="desktop", logo="fold", color="#2563eb")
        acc.approve_pair(r1["pending_id"], control=True, keyboard=True, shortcuts=True, clipboard=True, trust_mode="permanent")
        k1 = acc.poll_pair(r1["pending_id"])["key"]

        r2 = acc.request_pair("op-b", "操作员B", device_kind="desktop", logo="bolt", color="#16a34a")
        acc.approve_pair(r2["pending_id"], control=True, keyboard=True, shortcuts=True, clipboard=True, trust_mode="permanent")
        k2 = acc.poll_pair(r2["pending_id"])["key"]

        fake_engine = Mock()

        class FakeInput:
            def __new__(cls, **kwargs):
                return fake_engine

        async def run_check():
            with (
                patch.object(media, "access", acc),
                patch("app.core.remote.InputEngine", FakeInput),
                patch.object(media, "desktop_size", return_value=(1000, 500)),
                patch.object(media, "interactive_desktop", return_value=True),
            ):
                s1 = media.Session(k1, "", [])
                s2 = media.Session(k2, "", [])
                s1.session_id, s2.session_id = "op_a", "op_b"
                s1.nonce, s2.nonce = "c" * 32, "d" * 32
                acc.add_session(s1.nonce, s1)
                acc.add_session(s2.nonce, s2)

                now_ms = int(time.monotonic() * 1000)
                s1.receive({"op": "alive", "tick": now_ms, "profile": "clear", "local_pointer": True}, False)
                s2.receive({"op": "alive", "tick": now_ms, "profile": "clear", "local_pointer": True}, False)

                # Operator A clicks and begins dragging -> acquires control floor automatically
                s1.receive({"op": "down", "seq": 1, "gesture": 1, "tick": now_ms, "x": 0.2, "y": 0.2}, False)
                self.assertEqual(acc.control_status("op_a")["is_owner"], True)
                self.assertEqual(acc.control_status("op_b")["is_owner"], False)
                self.assertEqual(fake_engine.mouse_down.call_count, 1)

                # Operator B tries to hover and click while A is actively controlling -> blocked from hardware OS mouse,
                # but still updates B's collaborative ghost cursor!
                fake_engine.move_to.reset_mock()
                s2.receive({"op": "hover", "seq": 1, "gesture": 0, "tick": now_ms, "x": 0.8, "y": 0.8}, True)
                s2.receive({"op": "down", "seq": 2, "gesture": 1, "tick": now_ms, "x": 0.8, "y": 0.8}, False)
                fake_engine.move_to.assert_not_called()
                self.assertEqual(fake_engine.mouse_down.call_count, 1)
                cursors = {c["id"]: c for c in acc.active_cursors()}
                self.assertIn("op_b", cursors)
                self.assertFalse(cursors["op_b"]["clicking"])

                # Operator B explicitly claims control -> A's held mouse button is safely released first!
                s2.receive({"op": "control_claim", "seq": 3, "gesture": 1, "tick": now_ms}, False)
                fake_engine.mouse_up.assert_called_once_with("left")
                self.assertTrue(acc.control_status("op_b")["is_owner"])
                self.assertFalse(acc.control_status("op_a")["is_owner"])

                # Now Operator B drives hardware mouse cleanly
                s2.receive({"op": "down", "seq": 4, "gesture": 2, "tick": now_ms, "x": 0.6, "y": 0.4}, False)
                self.assertEqual(fake_engine.mouse_down.call_count, 2)

                s1.end()
                s2.end()
                await s1.pc.close()
                await s2.pc.close()

        asyncio.run(run_check())

    def test_binding_header_allows_permanent_peer_without_pin(self):
        from app.api import remote

        app = FastAPI()
        app.include_router(remote.router)
        acc = DesktopAccess()
        req = acc.request_pair("pc-perm", "总部主机", device_kind="desktop", logo="shield", color="#365ce5")
        acc.approve_pair(req["pending_id"], trust_mode="permanent")
        approved = acc.poll_pair(req["pending_id"])

        with (
            TestClient(app) as client,
            patch.object(remote, "access", acc),
            patch.object(remote, "ice_servers", return_value=[]),
            patch.object(remote.db, "get_global_config", return_value=GlobalConfig(mobile_pin="998877", connect_code="482917305")),
        ):
            # Anonymous without PIN or binding -> 403
            self.assertEqual(client.post("/api/remote/challenge", json={}).status_code, 403)
            # Permanent trusted binding header -> 200 without re-sending PIN!
            ch = client.post(
                "/api/remote/challenge",
                json={"binding": approved["binding"]},
                headers={"X-Runfold-Binding": approved["binding"]},
            )
            self.assertEqual(ch.status_code, 200, ch.text)
            self.assertEqual(ch.json()["binding"], approved["binding"])


class FleetStorageAndRelayResolutionTests(unittest.TestCase):
    def test_canvas_resolves_mobile_code_and_distinguishes_legacy_hubs(self):
        from app.api import peers

        app = FastAPI()
        app.include_router(peers.router)
        with (
            TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client,
            patch.object(peers.httpx.AsyncClient, "get") as lookup,
        ):
            def resolve(target="771 234 568"):
                return client.post("/api/peers/resolve", headers={"X-Runfold-Local": "studio"}, json={
                    "target": target, "relay_url": "https://relay.example/edge/ws/device/",
                })

            lookup.return_value = httpx.Response(200, json={
                "device_id": "mob_test", "device_name": "手机", "device_kind": "mobile",
                "base_path": "/d/mob_test", "connect_code": "771234568", "online": True,
            })
            result = resolve().json()
            lookup.assert_awaited_once_with("https://relay.example/edge/api/resolve/771234568")
            self.assertEqual(result["base_url"], "https://relay.example/edge/d/mob_test")
            self.assertEqual(result["device_kind"], "mobile")
            lookup.return_value = httpx.Response(404, text="404 page not found\n")
            self.assertIn("升级中继", resolve().json()["detail"])
            self.assertEqual(resolve("mob_test").json()["base_url"], result["base_url"])
            lookup.return_value = httpx.Response(404, json={"detail": "目标设备当前不在线或识别码无效"})
            self.assertIn("同一中继", resolve().json()["detail"])
            lookup.return_value = httpx.Response(409)
            self.assertIn("相同识别码", resolve().json()["detail"])
            lookup.reset_mock()
            self.assertEqual(resolve(result["base_url"]).json()["base_url"], result["base_url"])
            lookup.assert_not_awaited()

    def test_fleet_repo_encryption_groups_layout_and_peers_api(self):
        from app.api import peers

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        orig_connect = sqlite3.connect

        def test_conn(*args, **kwargs):
            c = orig_connect(*args, **kwargs)
            self.addCleanup(c.close)
            return c

        self.enterContext(patch("app.database.sqlite3.connect", side_effect=test_conn))
        self.enterContext(patch("app.database.DB_PATH", root / "db.sqlite"))
        self.enterContext(patch("app.database.SECRET_KEY_PATH", root / ".key"))
        store = Database()

        app = FastAPI()
        app.include_router(peers.router)
        local_headers = {"X-Runfold-Local": "studio"}
        with (
            TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client,
            patch.object(peers, "db", store),
            patch("app.core.relay_client.db", store),
        ):
            # Remote callers are blocked from /api/peers
            self.assertEqual(client.get("/api/peers/canvas", headers={"X-Forwarded-For": "8.8.8.8"}).status_code, 403)

            # Create group & 2 peers (1 desktop, 1 mobile) with encrypted credentials
            g = client.post("/api/peers/groups", headers=local_headers, json={"name": "运营矩阵", "color": "#059669"}).json()
            p_pc = client.post("/api/peers", headers=local_headers, json={
                "name": "主控 PC-01",
                "base_url": "http://192.168.1.50:18765",
                "device_kind": "desktop",
                "connect_code": "482917305",
                "pin": "654321",
                "binding": "b" * 32,
                "device_key": "f" * 64,
                "group_id": g["id"],
            }).json()
            p_mob = client.post("/api/peers", headers=local_headers, json={
                "name": "测试手机-01",
                "base_url": "https://relay.example/d/mob_1234",
                "device_kind": "mobile",
                "group_id": g["id"],
            }).json()

            # Verify secrets are NEVER leaked in canvas list or stored plaintext in SQLite!
            canvas = client.get("/api/peers/canvas", headers=local_headers).json()
            self.assertEqual(len(canvas["peers"]), 2)
            self.assertNotIn("654321", json.dumps(canvas))
            self.assertNotIn("f" * 64, json.dumps(canvas))
            with store._connect() as conn:
                raw_row = conn.execute("SELECT pin_enc, device_key_enc FROM remote_peers WHERE id = ?", (p_pc["id"],)).fetchone()
                self.assertNotIn("654321", raw_row["pin_enc"])
                self.assertNotIn("f" * 64, raw_row["device_key_enc"])

            # Local credentials endpoint decrypts cleanly for local Control Canvas
            creds = client.get(f"/api/peers/{p_pc['id']}/credentials", headers=local_headers).json()
            self.assertEqual(creds["pin"], "654321")
            self.assertEqual(creds["device_key"], "f" * 64)

            # Batch layout commit persists coordinates & preferences
            layout_res = client.post("/api/peers/layout", headers=local_headers, json={
                "peers": [{"id": p_pc["id"], "canvas_x": 120, "canvas_y": 240}],
                "groups": [{"id": g["id"], "collapsed": True}],
                "prefs": {"zoom": 0.65, "bandwidth_mode": "eco"},
            }).json()
            self.assertTrue(layout_res["ok"])
            self.assertEqual(layout_res["prefs"]["zoom"], 0.65)
            self.assertEqual(layout_res["prefs"]["bandwidth_mode"], "eco")
            self.assertTrue(layout_res["groups"][0]["collapsed"])
            self.assertEqual(next(p for p in layout_res["peers"] if p["id"] == p_pc["id"])["canvas_x"], 120.0)

            # Deleting group preserves member peers cleanly
            self.assertEqual(client.delete(f"/api/peers/groups/{g['id']}", headers=local_headers).status_code, 200)
            after_del = client.get("/api/peers/canvas", headers=local_headers).json()
            self.assertEqual(len(after_del["groups"]), 0)
            self.assertEqual(len(after_del["peers"]), 2)
            self.assertEqual(after_del["peers"][0]["group_id"], "")
            self.assertEqual(p_mob["device_kind"], "mobile")

            # Reconnecting the same device via a different URL (e.g. relay vs LAN) deduplicates by connect_code!
            p_pc_relay = client.post("/api/peers", headers=local_headers, json={
                "name": "主控 PC-01",
                "base_url": "https://relay.example/d/pc_office01",
                "device_kind": "desktop",
                "connect_code": "482917305",
                "binding": "b" * 32,
                "device_key": "f" * 64,
            }).json()
            self.assertEqual(p_pc_relay["id"], p_pc["id"])
            self.assertEqual(len(client.get("/api/peers/canvas", headers=local_headers).json()["peers"]), 2)
            # Restore LAN URL for history assertion below
            client.post("/api/peers", headers=local_headers, json={
                "id": p_pc["id"],
                "name": "主控 PC-01",
                "base_url": "http://192.168.1.50:18765",
                "device_kind": "desktop",
                "connect_code": "482917305",
            })

            # Connection history persists even after removing a peer from the canvas
            hist = client.get("/api/peers/history", headers=local_headers).json()["items"]
            self.assertGreaterEqual(len(hist), 2)
            self.assertEqual(client.delete(f"/api/peers/{p_pc['id']}", headers=local_headers).status_code, 200)
            hist_after_del = client.get("/api/peers/history", headers=local_headers).json()["items"]
            pc_hist = next(h for h in hist_after_del if h["base_url"] == "http://192.168.1.50:18765")
            self.assertEqual(pc_hist["name"], "主控 PC-01")
            self.assertEqual(pc_hist["connect_code"], "482917305")
            # Deleting a single history entry and clearing the rest works
            self.assertEqual(client.delete(f"/api/peers/history/{pc_hist['id']}", headers=local_headers).status_code, 200)
            self.assertEqual(client.delete("/api/peers/history", headers=local_headers).status_code, 200)
            self.assertEqual(len(client.get("/api/peers/history", headers=local_headers).json()["items"]), 0)

    def test_cloud_relay_sunlogin_code_resolution_for_pc_and_mobile(self):
        path = Path(__file__).resolve().parent.parent / "cloud-relay" / "server.py"
        with patch.dict(os.environ, {"AUTOFORGE_RELAY_SECRET": "mesh-secret", "RUNFOLD_ADMIN_SECRET": "mesh-admin"}):
            hub = runpy.run_path(str(path))
            with TestClient(hub["app"]) as client:
                with (
                    client.websocket_connect(
                        "/ws/device/pc_office01?name=办公主机&kind=desktop&code=482917305&logo=cpu&color=%23365ce5",
                        headers={"x-runfold-relay-key": "mesh-secret"},
                    ) as ws_pc,
                    client.websocket_connect(
                        "/ws/device/mob_pixel9?name=测试手机&kind=mobile&code=771234568&logo=bolt&color=%23059669",
                        headers={"x-runfold-relay-key": "mesh-secret"},
                    ) as ws_mob,
                ):
                    self.assertEqual(ws_pc.receive_json()["type"], "registered")
                    self.assertEqual(ws_mob.receive_json()["type"], "registered")

                    r_pc = client.get("/api/resolve/482917305")
                    self.assertEqual(r_pc.status_code, 200)
                    self.assertEqual(r_pc.json()["device_id"], "pc_office01")
                    self.assertEqual(r_pc.json()["device_kind"], "desktop")
                    self.assertEqual(r_pc.json()["logo"], "cpu")

                    r_mob = client.get("/api/resolve/771%20234%20568")
                    self.assertEqual(r_mob.status_code, 200)
                    self.assertEqual(r_mob.json()["device_id"], "mob_pixel9")
                    self.assertEqual(r_mob.json()["device_kind"], "mobile")
                    self.assertEqual(r_mob.json()["color"], "#059669")

                # Once disconnected, code resolution cleanly returns 404
                self.assertEqual(client.get("/api/resolve/482917305").status_code, 404)

    def test_h264_encoder_annex_b_and_stream_negotiation(self):
        from app.core.h264_encoder import RealtimeH264Encoder, extract_avc_codec_string

        enc = RealtimeH264Encoder()
        try:
            img = np.zeros((360, 640, 3), dtype=np.uint8)
            img[:, :, 2] = 140
            r1 = enc.encode(img, bitrate=1_500_000, fps=30, force_keyframe=True)
            self.assertIsNotNone(r1)
            raw1, key1, avc1, w1, h1 = r1
            self.assertTrue(key1)
            self.assertEqual((w1, h1), (640, 360))
            self.assertTrue(avc1.startswith("avc1."))
            self.assertEqual(extract_avc_codec_string(raw1), avc1)
            self.assertGreater(len(raw1), 32)

            # Second frame with small motion -> delta P-frame
            img[40:120, 80:200] = [255, 255, 255]
            r2 = enc.encode(img, bitrate=1_500_000, fps=30, force_keyframe=False)
            self.assertIsNotNone(r2)
            raw2, key2, _avc2, w2, h2 = r2
            self.assertFalse(key2)
            self.assertEqual((w2, h2), (640, 360))
            self.assertGreater(len(raw2), 0)

            # Resolution change automatically forces a fresh keyframe
            img2 = np.zeros((720, 1280, 3), dtype=np.uint8)
            r3 = enc.encode(img2, bitrate=2_400_000, fps=45, force_keyframe=False)
            self.assertIsNotNone(r3)
            _raw3, key3, _avc3, w3, h3 = r3
            self.assertTrue(key3)
            self.assertEqual((w3, h3), (1280, 720))

            # Non-mod-4 even heights (e.g. balanced 1440x810, preview 760x426, micro 240x134)
            # must NEVER crash NV12 plane slicing on Intel QSV / NVIDIA NVENC / AMD AMF!
            for (tw, th) in ((760, 426), (1440, 810), (240, 134)):
                img_odd_uv = np.zeros((th, tw, 3), dtype=np.uint8)
                img_odd_uv[:, :, 1] = 120
                r_odd = enc.encode(img_odd_uv, bitrate=900_000, fps=24, force_keyframe=True)
                self.assertIsNotNone(r_odd, f"H.264 encode failed for {tw}x{th}")
                raw_o, key_o, _avc_o, wo, ho = r_odd
                self.assertTrue(key_o)
                self.assertEqual((wo, ho), (tw, th))
                self.assertGreater(len(raw_o), 16)
        finally:
            enc.close()

    def test_pointer_special_keys_and_reliable_channel_motion_fallback(self):
        from app.core import remote_media as media
        from app.core.remote import Pointer

        # Basic keyboard permission allows ALL navigation/function keys & shifted symbols without shortcuts!
        engine = Mock()
        p = Pointer(1920, 1080, engine, keyboard=True, shortcuts=False)
        p.apply({"op": "key", "key": "left", "seq": 1, "gesture": 0})
        p.apply({"op": "key", "key": "delete", "seq": 2, "gesture": 0})
        p.apply({"op": "key", "key": "space", "seq": 3, "gesture": 0})
        p.apply({"op": "key", "key": "@", "seq": 4, "gesture": 0})
        self.assertEqual([c.args[0] for c in engine.key_down.call_args_list], ["left", "delete", "space"])
        self.assertEqual([c.args[0] for c in engine.key_up.call_args_list], ["left", "delete", "space"])
        engine._send_unicode_char.assert_called_once_with("@")

        # Session.receive accepts hover/move even when delivered over reliable control channel (motion=False)
        acc = DesktopAccess()
        req = acc.request_pair("op-fallback", "中控端", device_kind="desktop")
        acc.approve_pair(req["pending_id"], control=True, keyboard=True, shortcuts=True)
        dev_key = acc.poll_pair(req["pending_id"])["key"]
        fake_engine = Mock()

        async def run_check():
            with (
                patch.object(media, "access", acc),
                patch("app.core.remote.InputEngine", lambda **_kw: fake_engine),
                patch.object(media, "desktop_size", return_value=(1000, 500)),
                patch.object(media, "interactive_desktop", return_value=True),
            ):
                sess = media.Session(dev_key, "", [])
                sess.session_id = "fb_sess"
                sess.nonce = "e" * 32
                acc.add_session(sess.nonce, sess)
                now_ms = int(time.monotonic() * 1000)
                sess.receive({"op": "alive", "tick": now_ms, "profile": "clear", "local_pointer": True}, False)
                # Hover arriving over reliable control channel (motion=False) must still move OS cursor!
                sess.receive({"op": "hover", "seq": 1, "gesture": 0, "tick": now_ms, "x": 0.5, "y": 0.5}, False)
                fake_engine.move_to.assert_called_with(500, 250)
                # Drag move arriving over reliable control channel (motion=False) must also move OS cursor!
                sess.receive({"op": "down", "seq": 2, "gesture": 1, "tick": now_ms, "x": 0.5, "y": 0.5}, False)
                sess.receive({"op": "move", "seq": 3, "gesture": 1, "tick": now_ms, "x": 0.7, "y": 0.5}, False)
                fake_engine.move_to.assert_called_with(699, 250)
                sess.end()
                await sess.pc.close()

        asyncio.run(run_check())


if __name__ == "__main__":
    unittest.main()
