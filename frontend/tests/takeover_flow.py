"""Run with backend/.venv/Scripts/python.exe frontend/tests/remote_desktop.py --takeover."""
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch


def check_takeover(page, base, code, fake, click, wait_closed, preview):
    from app.core.approval_engine import approval_manager
    from app.core.runner import ActiveRunHandle, runner
    from app.core.script_sdk import _ApprovalFacade

    handle = ActiveRunHandle("takeover", "wf", "报表核对")
    runner._active_runs[handle.run_id] = handle
    runner._desktop_run_id = handle.run_id
    handle.refresh_hud = Mock()
    created = threading.Event()
    done = threading.Event()
    ctx = Mock()
    request = _ApprovalFacade(handle.run_id, "wf", "报表核对", ctx.web, handle.check_stop, ctx)
    region = dict(left=80, top=60, width=320, height=240)
    screen = page.locator(".rf-remote-stage")
    touch = page.context.new_cdp_session(page)

    def gesture(kind, points=()):
        touch.send("Input.dispatchTouchEvent", {"type":"touch"+kind, "touchPoints":[
            {"id":i+1,"x":x,"y":y} for i,(x,y) in enumerate(points)]})
        page.wait_for_timeout(80)

    def start(worker, scene, resume):
        created.clear()
        done.clear()
        result = worker.submit(request.request, "请核对当前内容", approval_type="remote_takeover",
                               capture_mode="region", region=region, timeout_sec=45,
                               takeover_plan=dict(scene=scene, resume=resume, check={"kind":"window", "value":"已完成"}))
        assert created.wait(3)
        click("返回总控台")
        page.get_by_role("button", name="返回总控台").wait_for(state="hidden")
        page.goto(base + "/mobile")
        page.locator(".mc-notice").filter(has_text="请核对当前内容").first.click()
        return result

    with patch.object(approval_manager, "_send_push_notification", side_effect=lambda *a, **kw: created.set()), \
         patch("app.core.approval_engine.capture_to_file", return_value=dict(filename="fake.png", **region)), \
         patch("app.core.takeover.observe", side_effect=lambda *_: "ready" if done.is_set() else "pending"), \
         ThreadPoolExecutor(max_workers=1) as worker:
        try:
            result = start(worker, "review", "verify")
            click("使用旧版配对码")
            page.get_by_label("一次性配对码").fill(code)
            click("连接电脑")
            page.locator(".rf-task-tools").wait_for(timeout=18000)
            page.wait_for_timeout(600)
            box = screen.bounding_box()
            assert box["width"] > 340 and abs(box["width"]/box["height"]-4/3) < .025, box
            preview("takeover-focused")
            x, y = box["x"]+box["width"]/2, box["y"]+box["height"]/2
            gesture("Start", [(x,y)])
            gesture("Move", [(x+70,y)])
            gesture("End")
            page.wait_for_timeout(180)
            assert fake.mouse_down.call_count == fake.mouse_up.call_count == 1
            end_x, end_y = fake.move_to.call_args.args
            assert abs(end_x - (240 + 70*320/box["width"])) <= 2 and abs(end_y - 180) <= 2, (end_x, end_y)
            click("精细操作")
            page.wait_for_timeout(350)
            preview("takeover-pad")
            page.locator(".rf-task-pad").tap()
            page.wait_for_timeout(100)
            assert fake.mouse_down.call_count == 1
            screen.tap()
            page.locator('.rf-task-pad[aria-disabled=false]').wait_for()
            assert fake.mouse_down.call_count == 1
            pad = page.locator(".rf-task-pad").bounding_box()
            x, y = pad["x"]+40, pad["y"]+38
            gesture("Start", [(x,y)])
            gesture("Move", [(x+100,y)])
            gesture("End")
            page.wait_for_timeout(200)
            assert fake.mouse_down.call_count == fake.mouse_up.call_count == 2
            fine_x, fine_y = fake.move_to.call_args.args
            assert abs(fine_x - (240 + 36*320/box["width"])) <= 2 and abs(fine_y - 180) <= 2, (fine_x, fine_y)
            page.set_viewport_size({"width":844, "height":390})
            page.wait_for_timeout(300)
            assert screen.bounding_box()["height"] > 150
            assert page.locator(".rf-task-submit").bounding_box()["y"] < 350
            preview("takeover-landscape")
            page.set_viewport_size({"width":390, "height":844})
            page.wait_for_timeout(300)
            click("完整桌面")
            page.locator(".rf-dock").wait_for()
            click("回到目标")
            click("交还并复查")
            page.locator('.rf-task-note[data-error=true]').wait_for()
            assert not result.done() and handle.approval_takeover
            preview("takeover-recheck")
            click("暂时离开，保留待办")
            wait_closed()
            page.wait_for_timeout(400)
            assert not result.done()
            click("立即接管")
            page.locator(".rf-task-tools").wait_for(timeout=18000)
            done.set()
            click("交还并复查")
            page.locator(".rf-remote").wait_for(state="hidden")
            wait_closed()
            assert result.result(timeout=4)["approved"]
            page.get_by_text("复查通过，已交还电脑", exact=False).wait_for()
            result = start(worker, "code", "auto")
            page.locator(".rf-task-tools").wait_for(timeout=18000)
            ticket = handle.approval_takeover["id"]
            assert handle.step_progress()["phone_task"]["connected"]
            def route(on_pc):
                response = page.request.post(base + f"/api/remote/local/takeover/takeover/{ticket}?local={on_pc}",
                                             headers={"X-Runfold-Local":"studio", "Origin":base})
                assert response.ok and response.json()["ok"]
            route("true")
            page.locator(".rf-remote").wait_for(state="hidden")
            wait_closed()
            assert not result.done()
            page.get_by_text("电脑正在处理，暂时无需操作").first.wait_for()
            route("false")
            click("刷新")
            click("立即接管")
            page.locator(".rf-task-tools").wait_for(timeout=18000)
            click("数字键盘")
            field = page.get_by_label("电脑输入",exact=True)
            assert field.get_attribute("inputmode") == "numeric"
            done.set()
            page.locator(".rf-remote").wait_for(state="hidden")
            wait_closed()
            assert result.result(timeout=4)["approved"]
            print("Touch mapping, precision, landscape, verification, re-entry, recall, keyboard and auto resume passed")
        finally:
            handle.stop_event.set()
            runner._active_runs.pop(handle.run_id)
            runner._desktop_run_id = ""
