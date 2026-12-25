from __future__ import annotations
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from fastapi.testclient import TestClient

from app.core.input_engine import get_cursor_pos, get_virtual_screen_bounds
from app.core.vision_engine import _get_ocr, _parse_ocr_entries
from app.core.web_engine import WebSession
from app.database import db
import main as server_main


def wait_run_done(client: TestClient, run_id: str, timeout: float = 10.0) -> dict:
    deadline = time.time() + timeout
    last = {}
    while time.time() < deadline:
        last = client.get(f"/api/runs/{run_id}").json()
        if last.get("status") != "running":
            return last
        time.sleep(0.08)
    return last


def main():
    print("1. Testing Win32 DPI, OpenCV Template Match & RapidOCR...")
    bounds = get_virtual_screen_bounds()
    assert bounds[2] > 0 and bounds[3] > 0
    canvas = Image.new("RGB", (640, 320), color=(15, 23, 42))
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((180, 120, 440, 190), radius=10, fill=(6, 182, 212), outline=(255, 255, 255), width=2)
    try:
        font = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 26)
    except Exception:
        font = ImageFont.load_default()
    draw.text((225, 138), "确认提交 Submit", fill=(255, 255, 255), font=font)
    scr_bgr = cv2.cvtColor(np.array(canvas), cv2.COLOR_RGB2BGR)
    tpl_bgr = scr_bgr[125:185, 190:430].copy()
    _, max_val, _, _ = cv2.minMaxLoc(cv2.matchTemplate(scr_bgr, tpl_bgr, cv2.TM_CCOEFF_NORMED))
    assert max_val > 0.99
    texts = [text for _, text, _ in _parse_ocr_entries(_get_ocr()(scr_bgr))]
    assert any("确认" in t or "Submit" in t for t in texts)
    print(f"   OK: OpenCV conf={max_val:.4f}, RapidOCR={texts}")

    print("2. Testing Playwright Real Chrome Headless Input/Click/Extract/JS...")
    ws = WebSession(default_mode="persistent", default_channel="chrome", default_headless=True)
    try:
        ws.connect(mode="persistent", channel="chrome", headless=True, profile_name="_verify")
        ws.goto(
            "data:text/html;charset=utf-8,"
            "<html><body><input id='box'/><button id='go' onclick=\"document.getElementById('out').innerText='OK:'+document.getElementById('box').value\">Go</button><div id='out'></div></body></html>"
        )
        ws.input_text("#box", "数字员工v2", input_mode="fill")
        ws.click("#go")
        assert ws.extract("#out") == "OK:数字员工v2"
        print("   OK: Playwright real Chrome DOM control verified!")
    finally:
        ws.close()

    with TestClient(server_main.app) as client:
        print("3. Testing Desktop SPA (/), Mobile PWA (/mobile), Widget State & Mobile QR Info...")
        from app.config import APP_VERSION
        assert str(client.get("/api/health").json()["version"]) == APP_VERSION
        assert "Runfold" in client.get("/").text
        assert "Runfold" in client.get("/mobile").text
        minfo = client.get("/api/tools/mobile-info").json()
        assert "/mobile" in minfo["mobile_url"]
        wstate = client.get("/api/tools/widget-state").json()
        assert "workflows" in wstate and "recorder" in wstate
        print("   OK: Mobile LAN URL verified")

        print("4. Testing Consumable Data Pool (consume_once) inside Loop Workflow...")
        pool = client.post(
            "/api/pools",
            json={"name": "_verify_pool_v2", "mode": "consume_once", "description": "test"},
        ).json()
        pid = pool["id"]
        push_res = client.post(
            f"/api/pools/{pid}/push",
            json={"bulk_text": '{"code":"A01"}\n{"code":"A02"}', "parse_json_lines": True},
        ).json()
        assert push_res["added"] == 2

        wf_pool = client.post(
            "/api/workflows",
            json={
                "name": "_verify_pool_wf",
                "mode": "steps",
                "variables": {"collected": []},
                "settings": {"show_hud": False, "screenshot_on_error": False, "default_delay_ms": 0},
                "steps": [
                    {
                        "id": "s_loop",
                        "name": "循环消费数据池",
                        "type": "loop",
                        "params": {"loop_mode": "times", "times": 5},
                        "children": [
                            {
                                "id": "s_pop",
                                "name": "取出下一条",
                                "type": "pool_pop",
                                "params": {"pool_name": "_verify_pool_v2", "save_to": "row", "on_empty": "skip_remaining"},
                            },
                            {
                                "id": "s_collect",
                                "name": "记录结果",
                                "type": "python_script",
                                "params": {"code": "ctx.vars['collected'].append(ctx.vars['row']['code'])"},
                            },
                        ],
                    }
                ],
            },
        ).json()
        r_pool = client.post(f"/api/workflows/{wf_pool['id']}/run", json={}).json()
        done_pool = wait_run_done(client, r_pool["run_id"])
        assert done_pool["status"] == "completed", done_pool
        assert done_pool["variables"]["collected"] == ["A01", "A02"], done_pool["variables"]
        p_after = client.get(f"/api/pools/{pid}").json()
        assert p_after["available_count"] == 0 and p_after["consumed_count"] == 2
        print("   OK: Consumable pool drained cleanly (A01 -> A02 -> auto skip_remaining)!")

        print("5. Testing Human-in-the-Loop Mobile Approval / Captcha Roundtrip...")
        wf_apr = client.post(
            "/api/workflows",
            json={
                "name": "_verify_approval_wf",
                "mode": "steps",
                "settings": {"show_hud": False, "screenshot_on_error": False, "default_delay_ms": 0},
                "steps": [
                    {
                        "id": "s_apr",
                        "name": "等待手机回传验证码",
                        "type": "human_approval",
                        "params": {
                            "title": "验证测试验证码",
                            "approval_type": "text_input",
                            "capture_mode": "none",
                            "save_to": "captcha_code",
                            "timeout_sec": 30,
                        },
                    },
                    {
                        "id": "s_check",
                        "name": "校验回传值",
                        "type": "python_script",
                        "params": {"code": "ctx.vars['final'] = 'GOT:' + str(ctx.vars['captcha_code'])"},
                    },
                ],
            },
        ).json()
        r_apr = client.post(f"/api/workflows/{wf_apr['id']}/run", json={}).json()
        # Wait until pending approval appears
        pending = []
        for _ in range(40):
            pending = [a for a in client.get("/api/approvals?status=pending").json() if a["run_id"] == r_apr["run_id"]]
            if pending:
                break
            time.sleep(0.08)
        assert pending, "Expected pending approval to be created!"
        apr_id = pending[0]["id"]
        # Simulate Mobile App user typing captcha & tapping Submit!
        client.post(f"/api/approvals/{apr_id}/resolve", json={"approved": True, "text": "9X7M"})
        done_apr = wait_run_done(client, r_apr["run_id"])
        assert done_apr["status"] == "completed" and done_apr["variables"]["final"] == "GOT:9X7M", done_apr
        print("   OK: Mobile Approval suspended workflow -> received '9X7M' -> resumed & completed!")

        print("6. Testing Live Breakpoint & Error-Pause Hot-Reload Retry Debugger...")
        wf_dbg = client.post(
            "/api/workflows",
            json={
                "name": "_verify_debug_wf",
                "mode": "steps",
                "settings": {"show_hud": False, "screenshot_on_error": False, "default_delay_ms": 0},
                "steps": [
                    {
                        "id": "d_step1",
                        "name": "准备上下文",
                        "type": "set_var",
                        "params": {"key": "ctx_alive", "value": "YES"},
                    },
                    {
                        "id": "d_step2",
                        "name": "故意出错步骤",
                        "type": "python_script",
                        "params": {"code": "raise ValueError('simulated_bug')"},
                    },
                ],
            },
        ).json()
        r_dbg = client.post(
            f"/api/workflows/{wf_dbg['id']}/run",
            json={"debug_mode": True, "pause_on_error": True},
        ).json()
        # Wait until paused on error
        paused_info = None
        for _ in range(40):
            act = [a for a in client.get("/api/runs/active").json() if a["run_id"] == r_dbg["run_id"]]
            if act and act[0]["paused"] and act[0]["paused_reason"] == "error":
                paused_info = act[0]
                break
            time.sleep(0.08)
        assert paused_info, "Expected debugger to pause on error!"
        # User fixes step 2 live and saves workflow, then clicks Retry Current Step!
        fixed_steps = wf_dbg["steps"]
        fixed_steps[1]["params"]["code"] = "ctx.vars['repaired'] = ctx.vars['ctx_alive'] + '_FIXED'"
        client.put(f"/api/workflows/{wf_dbg['id']}", json={"steps": fixed_steps})
        client.post(f"/api/runs/{r_dbg['run_id']}/retry-step")
        done_dbg = wait_run_done(client, r_dbg["run_id"])
        assert done_dbg["status"] == "completed" and done_dbg["variables"]["repaired"] == "YES_FIXED", done_dbg
        print("   OK: Error-Pause froze live context -> hot-reloaded fixed step -> Retry succeeded!")

        print("7. Testing Quantified Step Metrics, AI Optimizer & Voice Device Endpoint...")
        assert len(client.get(f"/api/runs/{r_pool['run_id']}/metrics").json()["steps"]) >= 1
        wf_metrics = client.get(f"/api/workflows/{wf_pool['id']}/metrics").json()
        assert wf_metrics["sample_count"] >= 1
        opt_res = client.post(f"/api/workflows/{wf_pool['id']}/optimize", json={"allow_ai_rewrite": False}).json()
        assert "health_score" in opt_res and opt_res["health_score"] >= 10
        assert client.get("/api/tools/audio/devices").status_code == 200
        assert "skills" in client.get("/api/tools/skills").json()
        print("   OK: Quantified telemetry, AI optimizer, audio probe & SkillCache endpoints verified!")

        print("8. Testing Built-in MCP Server, Continuous Voice WebSocket & Sensory Diagnostics...")
        health = client.get("/api/health").json()
        assert "sensory_motor" in health and "backend" in health["sensory_motor"]
        mcp_resp = client.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).json()
        tool_names = {t["name"] for t in mcp_resp["result"]["tools"]}
        assert {
            "runfold_list_workflows",
            "runfold_execute_now",
            "runfold_context_snapshot",
            "runfold_list_memories",
        }.issubset(tool_names), tool_names
        with client.websocket_connect("/ws/voice") as ws:
            ready_evt = ws.receive_json()
            assert ready_evt["type"] == "ready"
            ws.send_text("ping")
            assert ws.receive_json() == {"type": "pong"}
            ws.send_json({"type": "text", "text": "停下"})
            ctrl_evt = ws.receive_json()
            assert ctrl_evt["type"] == "control" and ctrl_evt["action"] == "stop"
        print(f"   OK: MCP ({len(tool_names)} tools), /ws/voice & sensory={health['sensory_motor']['backend']} verified!")

        # Cleanup all test records
        for rid in (r_pool["run_id"], r_apr["run_id"], r_dbg["run_id"]):
            client.delete(f"/api/runs/{rid}")
        client.delete(f"/api/approvals/{apr_id}")
        for wid in (wf_pool["id"], wf_apr["id"], wf_dbg["id"]):
            client.delete(f"/api/workflows/{wid}")
        client.delete(f"/api/pools/{pid}")

    print("\nALL V2.0 END-TO-END VERIFICATIONS PASSED 100%!")


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    main()
