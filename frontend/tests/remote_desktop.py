"""Real browser, HTTP signaling and WebRTC loopback. No desktop capture or OS input."""
from contextlib import ExitStack
import asyncio
import os
import base64
import re
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from av import VideoFrame
from fastapi import FastAPI
from playwright.sync_api import sync_playwright
import uvicorn

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))


def check():
    with ExitStack() as stack:
        data = stack.enter_context(tempfile.TemporaryDirectory())
        os.environ["AUTOFORGE_DATA_DIR"] = data
        for name in ("RUNFOLD_STUN_URL", "RUNFOLD_TURN_URLS", "RUNFOLD_TURN_SECRET"):
            os.environ.pop(name, None)
        from app.api import remote
        stack.callback(remote.db.close_pooled_connections)
        from app.core import remote_media as media
        from app.core.runner import ActiveRunHandle, runner
        from app.frontend import mount_frontend
        fake = Mock()
        stack.enter_context(patch.object(media, "HumanInterventionGuard"))
        indicator = stack.enter_context(patch.object(media, "RuntimeHUDProcess"))
        indicator.return_value.proc.poll.return_value = None
        # Optional screenshot of the isolated fixture studio. Never read the live desktop.
        sample = None
        if os.getenv("RUNFOLD_TEST_PREVIEW"):
            import cv2
            path = Path(os.environ["RUNFOLD_TEST_PREVIEW"])/"studio-sample.png"
            if path.is_file():
                sample = cv2.imdecode(np.frombuffer(path.read_bytes(),dtype=np.uint8),cv2.IMREAD_COLOR)
        show_tiles=False
        screen_blocked=False
        def capture(_size, _limit):
            if screen_blocked:
                raise media.DesktopUnavailable()
            if sample is not None:
                return VideoFrame.from_ndarray(sample,format="bgr24")
            frame = np.zeros((360, 640, 3), dtype=np.uint8)
            frame[:, :, 0] = 130
            frame[:, int(time.monotonic()*30) % 640, :] = 245
            if show_tiles:
                frame[:32,:32]=[255,0,255]
                frame[-32:,-32:]=[255,0,255]
            return VideoFrame.from_ndarray(frame, format="bgr24")
        stack.enter_context(patch.object(media.Screen, "read", side_effect=capture))
        stack.enter_context(patch.object(media, "desktop_size", return_value=(640,360)))
        stack.enter_context(patch.object(media, "interactive_desktop", return_value=True))
        system=stack.enter_context(patch.object(media, "user32"))
        system.GetClipboardSequenceNumber.return_value=12
        copied=stack.enter_context(patch.object(media, "get_clipboard_text", return_value="电脑文字 A"))
        clip_meta={"kind":"text"}
        stack.enter_context(patch.object(media, "inspect_clipboard", side_effect=lambda: dict(clip_meta)))
        pc_set_text=stack.enter_context(patch.object(media, "set_clipboard_text", return_value=True))
        pc_set_files=stack.enter_context(patch.object(media, "set_clipboard_files", return_value=True))
        stack.enter_context(patch.object(media, "get_clipboard_image_png", return_value=b"\x89PNG\r\n\x1a\nfake-png"))
        fake_windows=[
            {"hwnd":101,"title":"Chrome - 控制台","class_name":"Chrome_WidgetWin_1","process":"chrome.exe","minimized":False,"foreground":True},
            {"hwnd":202,"title":"微信","class_name":"WeChatMainWndForPC","process":"WeChat.exe","minimized":False,"foreground":False},
        ]
        stack.enter_context(patch("app.core.window_engine.list_windows", return_value=fake_windows))
        win_activate=stack.enter_context(patch("app.core.window_engine.activate_window", return_value=fake_windows[1]))
        recv_dir=Path(data)/"received"
        recv_dir.mkdir(exist_ok=True)
        stack.enter_context(patch.object(remote, "_receive_dir", return_value=recv_dir))
        host_cursor=[320,180]
        def move_to(x,y):
            host_cursor[:]=[x,y]
        fake.move_to.side_effect=move_to
        stack.enter_context(patch.object(media, "get_cursor_pos", side_effect=lambda:tuple(host_cursor)))
        stack.enter_context(patch.object(media, "target_window", return_value=(1, 2)))
        stack.enter_context(patch("app.core.remote_text.target_window", return_value=(1, 2)))
        remote_viewer=stack.enter_context(patch("app.core.remote_text.is_remote_desktop_foreground", return_value=False))
        clipboard=stack.enter_context(patch("app.core.remote_text.set_clipboard_text", return_value=True))
        virtual_keys=stack.enter_context(patch("app.core.remote_text.user32"))
        virtual_keys.GetClipboardSequenceNumber.return_value=3
        virtual_keys.GetKeyState.return_value=0
        virtual_keys.VkKeyScanW.side_effect=lambda ch:ord(ch.upper())
        class TestInputEngine:
            def __new__(cls, **kwargs):
                return fake
        stack.enter_context(patch("app.core.remote.InputEngine", TestInputEngine))
        stack.enter_context(patch.object(remote.db, "get_global_config", return_value=SimpleNamespace(mobile_pin="123456")))
        stack.enter_context(patch.object(runner,"_dispatch_next_locked"))
        app = FastAPI()
        frame_delay = 0
        @app.middleware("http")
        async def slow_frame_request(request, call_next):
            if frame_delay and request.url.path == "/api/remote/frame":
                await asyncio.sleep(frame_delay)
            if request.url.path == "/api/remote/stream":
                await asyncio.sleep(.25)
            return await call_next(request)

        app.include_router(remote.router)
        from app.api import approvals, pools, runs, workflows
        app.include_router(approvals.router)
        from app.models import ScheduleCreate, WorkflowCreate, WorkflowStep, WorkflowUpdate
        app.include_router(pools.router)
        app.get("/api/workflows/{workflow_id}/mobile-steps")(workflows.mobile_steps)
        template = runs.db.create_workflow(WorkflowCreate(name="版本演示", steps=[
            WorkflowStep(type="log_message", name="发布前的步骤", params={"message":"before"})]))
        published = runs.db.publish_workflow(template.id, runs.db.list_workflow_versions(template.id)["draft_revision"])
        runs.db.update_workflow(template.id, WorkflowUpdate(steps=[
            WorkflowStep(type="log_message", name="草稿中的新步骤", params={"message":"after"})]))
        for label, version in (("固定版本计划", published["id"]), ("跟随编辑计划", "")):
            runs.db.create_schedule(ScheduleCreate(name=label, workflow_id=template.id, version_id=version, enabled=False))
        pool = {"id":"sample", "name":"测试池", "mode":"consume_once", "review_count":1,
                "total_count":42, "available_count":42, "consumed_count":0}
        def preview_pool(pid, *, mobile_page):
            assert pid=="sample"
            items = [{"id":"item","status":"available","raw_text":"批次 "+str(mobile_page)}]
            if mobile_page == 1 and pool["review_count"]:
                items.append({"id":"row1", "seq":2, "status":"review", "review_id":"r1",
                              "raw_text":"unmasked-secret", "claim_run_id":"paused-123",
                              "summary_fields":[{"key":"pin", "name":"PIN", "text":"••••"}]})
            return {**pool,"pages":2,"page":mobile_page,"items":items}
        def confirm_row(pid, row_id, review_id, decision):
            assert (pid, row_id, review_id, decision) == ("sample", "row1", "r1", "complete")
            pool["review_count"] = 0
        resolve = stack.enter_context(patch.object(pools.db, "resolve_pool_claim", side_effect=confirm_row))
        stack.enter_context(patch.object(runs.db,"list_pools",return_value=[pool]))
        stack.enter_context(patch.object(runs.db,"get_pool",side_effect=preview_pool))
        stack.enter_context(patch.object(runs.db,"mobile_workflows",return_value=[
            {"id":"sample","name":"日常任务","description":"","step_count":2}]))
        app.include_router(runs.router)
        app.get("/api/health")(lambda: {"status":"ok","engine":"Runfold"})
        app.get("/api/{path:path}")(lambda path: [])
        mount_frontend(app,ROOT/"frontend/dist",frozen=True)
        sock = stack.enter_context(socket.socket())
        sock.bind(("127.0.0.1",0))
        base = "http://127.0.0.1:" + str(sock.getsockname()[1])
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="off"))
        thread = threading.Thread(target=server.run, kwargs={"sockets":[sock]}, daemon=True)
        thread.start()
        stack.callback(thread.join, 5)
        stack.callback(setattr,server,"should_exit",True)
        for _ in range(100):
            if server.started:
                break
            time.sleep(.05)
        assert server.started
        pw = stack.enter_context(sync_playwright())
        browser = pw.chromium.launch(channel="msedge", headless=True, chromium_sandbox=True)
        stack.callback(browser.close)
        page = browser.new_page(viewport={"width":390,"height":844},locale="zh-CN",has_touch=True,service_workers="block")
        page.route(re.compile(r"^https://"),lambda route:route.abort())
        phones, snapshots, heavy = [], [], []
        def watch_phone(ws):
            phones.append(ws)
            ws.on_message(lambda msg: ws.send('{"type":"pong"}') if msg=="ping" else None)
            ws.send('{"type":"hello","heartbeat":true}')
        page.route_web_socket("**/ws/events*",watch_phone)
        def record_request(req):
            if "/api/runs/mobile?" in req.url:
                snapshots.append(req.url)
            if "/api/workflows" in req.url:
                heavy.append(req.url)
        page.on("request",record_request)
        page.add_init_script("localStorage.setItem('autoforge_mobile_pin','123456')")
        page.add_init_script("""{
            window.copies=[]
            const query=navigator.permissions.query.bind(navigator.permissions)
            navigator.permissions.query=opts=>opts.name==='clipboard-read'?Promise.resolve({state:'granted'}):query(opts)
            window.phoneClip='手机快速粘贴内容'
            Object.defineProperty(navigator,'clipboard',{value:{
                writeText:async text=>{
                    if(window.denyWrite)throw Error('gesture required')
                    window.phoneClip=text
                    window.copies.push(text)
                },
                readText:async ()=>window.phoneClip,
            }})
        }""")
        page.add_init_script("""{
          const create = RTCPeerConnection.prototype.createDataChannel
          RTCPeerConnection.prototype.createDataChannel=function(...args) {
            window.testPeer=this
            const ch=create.apply(this,args)
            if(args[0]==='control')window.testControl=ch
            return ch
          }
        }""")
        page.set_default_timeout(8500)
        errors=[]
        page.on("pageerror",lambda err:errors.append(str(err)))
        def click(label):
            page.get_by_role("button",name=label,exact=True).first.click()
        def connect(label="连接电脑"):
            click(label)
            try:
                page.get_by_role("button",name="精细拖动",exact=True).wait_for(timeout=18000)
            except Exception:
                print(page.locator("body").inner_text()[:650],errors)
                raise
            page.wait_for_timeout(350)
            assert remote.access.busy
        def wait_closed():
            for _ in range(125):
                if not remote.access.busy:
                    break
                page.wait_for_timeout(100)
            assert not remote.access.busy and not runner._remote_end
        page.route("**/runs/mobile?view=monitor",lambda route:route.abort(),times=2)
        page.goto(base+"/mobile")
        page.get_by_text("在线",exact=True).wait_for()
        page.get_by_text("127.0.0.1",exact=True).click()
        def grant(action,keyboard=True):
            response=page.request.post(base+"/api/remote/local",data={"action":action,"keyboard":keyboard,"shortcuts":keyboard,
                                       "clipboard":keyboard},
                                       headers={"X-Runfold-Local":"studio","Origin":base})
            assert response.ok, response.text()
            return response.json()
        code=grant("pair")["code"]
        def preview(name):
            if os.getenv("RUNFOLD_TEST_PREVIEW"):
                page.screenshot(path=str(Path(os.environ["RUNFOLD_TEST_PREVIEW"])/(name+".png")))
        if "--takeover" in sys.argv:
            from takeover_flow import check_takeover
            try:
                check_takeover(page, base, code, fake, click, wait_closed, preview)
                assert not errors, errors
            except Exception:
                print(page.locator("body").inner_text()[:650], errors)
                preview("takeover-error")
                raise
            return
        page.get_by_text("远程桌面",exact=True).wait_for()
        page.locator(".rf-link-warning").get_by_text("正在恢复连接",exact=False).wait_for()
        click("重试")
        page.locator(".rf-link-warning").get_by_text("请检查服务和连接地址",exact=False).wait_for()
        click("重试")
        page.get_by_text("电脑在线",exact=False).first.wait_for()
        page.wait_for_timeout(250)
        before=len(snapshots)
        assert before and phones and not heavy
        for _ in range(30):
            phones[-1].send('{"type":"queue_updated","data":{}}')
        page.wait_for_timeout(800)
        requests=len(snapshots)-before
        assert 1<=requests<=2, snapshots
        print("Syncs after 30 events:", requests)
        # Simulate a late HTTP result despite cancellation. It must never
        # replace the snapshot of the tab we switched to.
        page.evaluate("""() => {
          const fetch0=window.fetch
          window.restoreFetch=()=>{window.fetch=fetch0}
          window.fetch=(url,init)=>String(url).includes('/runs/mobile?view=workers')
            ? new Promise(resolve=>{window.releaseOld=()=>resolve(Response.json({
                stats:{active_runs:[{run_id:'late',workflow_name:'expired',lane:'exclusive_desktop'}]},
                workflows:[]
              }))}) : fetch0(url,init)
        }""")
        click("自动化")
        page.wait_for_function("!!window.releaseOld")
        with page.expect_response("**/runs/mobile?view=approvals"):
            click("协助")
        page.evaluate("window.releaseOld(); window.restoreFetch()")
        page.wait_for_timeout(250)
        assert page.get_by_text("申请接管",exact=True).count()==0
        assert not heavy
        click("自动化")
        click("数据池")
        page.get_by_text("测试池",exact=True).click()
        page.get_by_text("批次 1",exact=True).wait_for()
        page.get_by_text("运行 ID · paused-123", exact=True).wait_for()
        assert page.get_by_text("unmasked-secret").count() == 0
        page.once("dialog", lambda dialog: dialog.dismiss())
        click("重新开放")
        resolve.assert_not_called()
        page.once("dialog", lambda dialog: dialog.accept())
        with page.expect_response("**/api/pools/sample/rows/row1/resolve") as ack:
            click("确认已完成")
        assert ack.value.ok
        resolve.assert_called_once()
        page.get_by_text("运行 ID · paused-123", exact=True).wait_for(state="hidden")
        click("下一页")
        page.get_by_text("批次 2",exact=True).wait_for()
        assert "pool_page=2" in snapshots[-1]
        click("返回列表")
        click("定时任务")
        page.get_by_text("v1 · 版本演示",exact=True).wait_for()
        page.get_by_text("跟随草稿 · 版本演示",exact=True).wait_for()
        assert not heavy
        # Load both outlines of the same workflow. A draft cached on this phone
        # must never replace the selected release, even if an older PC ignores version_id.
        outline = base + "/api/workflows/" + template.id + "/mobile-steps"
        pinned = outline + "?version_id=" + published["id"]
        with page.expect_response(outline) as draft_response:
            page.get_by_text("跟随编辑计划",exact=True).click()
        page.get_by_text("草稿中的新步骤",exact=True).wait_for()
        draft_outline = draft_response.value.json()
        click("返回列表")
        with page.expect_response(pinned) as pinned_response:
            page.get_by_text("固定版本计划",exact=True).click()
        assert pinned_response.value.json()["version_id"] == published["id"]
        page.get_by_text("发布前的步骤",exact=True).wait_for()
        assert not page.get_by_text("草稿中的新步骤",exact=True).count()
        assert not page.get_by_role("button",name="启动",exact=True).count()
        page.route(pinned, lambda route: route.fulfill(json=draft_outline), times=1)
        click("刷新")
        page.get_by_role("alert").filter(has_text="无法读取步骤").wait_for()
        assert heavy == [outline, pinned, pinned], heavy
        click("返回列表")
        click("工作流")
        # Delay only the write acknowledgment. The desktop must receive
        # one run request even if the user taps again before confirmation.
        page.evaluate("""() => {
          const fetch0=window.fetch
          window.posts=0
          window.fetch=(url,init)=>String(url).endsWith('/workflows/sample/run')
            ? new Promise(resolve=>{window.posts++;window.ack=()=>resolve(Response.json({run_id:'one'}))})
            : fetch0(url,init)
        }""")
        start=page.get_by_role("button",name="启动",exact=True).first
        start.wait_for()
        start.evaluate("el=>{el.click();el.click()}")
        page.get_by_text("提交中…",exact=True).wait_for()
        assert page.evaluate("window.posts")==1
        page.evaluate("window.ack();window.restoreFetch()")
        start.wait_for()
        click("协助")
        page.get_by_text("主动控制",exact=True).first.wait_for()
        # Background events are reconciled on foreground entry without
        # continuously downloading snapshots in a hidden WebView.
        page.evaluate("""() => {
          Object.defineProperty(document,'hidden',{configurable:true,value:true})
          document.dispatchEvent(new Event('visibilitychange'))
        }""")
        before=len(snapshots)
        phones[-1].send('{"type":"queue_updated","data":{}}')
        page.wait_for_timeout(350)
        assert len(snapshots)==before
        with page.expect_response("**/runs/mobile?view=approvals"):
            page.evaluate("delete document.hidden;document.dispatchEvent(new Event('visibilitychange'))")
        print("Pagination, late response, background resume and duplicate tap checks passed")
        page.context.set_offline(True)
        page.locator(".rf-link-warning").get_by_text("网络已断开",exact=False).wait_for()
        before=len(snapshots)
        pending=ActiveRunHandle("lost","wf","离线期间收到的任务")
        runner._active_runs["lost"]=pending
        runner._desktop_run_id="lost"
        page.wait_for_timeout(300)
        assert len(snapshots)==before
        page.context.set_offline(False)
        page.get_by_text("申请接管",exact=True).first.wait_for()
        runner._active_runs.pop("lost")
        runner._desktop_run_id=""
        phones[-1].send('{"type":"sync_required"}')
        page.get_by_text("主动控制",exact=True).first.wait_for()
        preview('inbox')
        for width,height in [(320,640),(844,390),(390,844)]:
            page.set_viewport_size({"width":width,"height":height})
            assert page.locator(".companion > main").evaluate("el=>el.scrollWidth<=el.clientWidth+1")
        page.route("**/api/remote/device",lambda route:route.abort(),times=2)
        page.get_by_text("远程桌面",exact=True).first.click()
        page.get_by_text("暂时无法获取电脑状态",exact=True).wait_for()
        # A temporary gateway failure should heal without another tap.
        page.get_by_role("button",name="重新检测").wait_for()
        page.get_by_text("暂时无法获取电脑状态",exact=True).wait_for(state="hidden")
        page.get_by_role("button",name="扫码填入").wait_for()
        preview('connect')
        page.set_viewport_size({"width":844,"height":390})
        preview('connect-wide')
        page.set_viewport_size({"width":390,"height":844})
        import cv2
        qr = cv2.QRCodeEncoder_create().encode("RFD1:"+code)
        pixels = cv2.resize(qr,None,fx=8,fy=8,interpolation=cv2.INTER_NEAREST)
        page.evaluate("Object.defineProperty(navigator,'mediaDevices',{value:undefined})")
        click("扫码填入")
        page.get_by_text("重试相机").wait_for()
        preview("scanner")
        page.locator('input[type=file]').last.set_input_files({"name":"desktop.png","mimeType":"image/png",
            "buffer":cv2.imencode(".png",pixels)[1].tobytes()})
        page.get_by_text("已识别授权码",exact=False).wait_for()
        assert page.get_by_label("一次性配对码").input_value()==code
        click("仅配对，暂不连接")
        page.get_by_text("本机已绑定",exact=False).wait_for()
        assert not remote.access.busy
        preview('bound')
        connect()
        assert remote.access.status()["paired"]
        page.locator('.rf-remote[data-expanded=true]').wait_for()
        assert not page.get_by_role("button",name="全屏",exact=True).count()
        if page.evaluate("document.fullscreenEnabled"):
            page.wait_for_function("document.fullscreenElement===document.querySelector('.rf-remote')")
        assert page.locator(".rf-remote-picture").bounding_box()["height"]>=843
        def lock_and_restore():
            nonlocal screen_blocked
            session=remote.access.session
            before=session.heartbeat
            screen_blocked=True
            page.get_by_text("电脑已锁屏或桌面暂不可用").wait_for()
            assert not page.locator(".rf-remote-auth,.rf-remote-pad").count()
            page.wait_for_timeout(1250)
            assert session.heartbeat>before and session.unavailable and not session.closed.is_set()
            if not session.stream:
                page.context.set_offline(True)
                page.wait_for_timeout(350)
                assert page.locator('.rf-remote-wait[data-private=true]').is_visible()
                page.context.set_offline(False)
                page.wait_for_timeout(750)
            screen_blocked=False
            page.locator(".rf-remote-pad").wait_for()
            assert remote.access.session is session and not session.unavailable
        lock_and_restore()
        assert not copied.called, "connecting must not read the pre-existing clipboard"
        # Auto-sync is ON by default: new PC copy arrives with zero extra clicks.
        system.GetClipboardSequenceNumber.return_value=13
        page.wait_for_function("window.copies.length===1")
        assert page.evaluate("copies[0]")=="电脑文字 A"
        assert not pc_set_text.called, "no phone history or echoed PC text"
        page.evaluate("window.phoneClip='连接后新复制';document.dispatchEvent(new Event('clipboardchange'))")
        page.wait_for_timeout(500)
        pc_set_text.assert_called_once_with("连接后新复制")
        assert not fake.key_down.called
        assert not page.get_by_text("手机已复制",exact=False).count()
        # A write that requires a user gesture may be retried without showing private text.
        page.evaluate("window.denyWrite=true")
        system.GetClipboardSequenceNumber.return_value=14
        page.get_by_text("点此写入手机剪贴板",exact=False).wait_for()
        page.evaluate("window.denyWrite=false")
        page.locator(".rf-clipboard-confirm button").first.click()
        assert page.evaluate("copies.length") == 2
        # PC copies a file -> phone immediately offers 1-tap download.
        sample_pc_file=Path(data)/"pc-note.txt"
        sample_pc_file.write_text("file-from-pc",encoding="utf-8")
        clip_meta.clear()
        clip_meta.update({"kind":"files","files":[{"path":str(sample_pc_file),"name":"pc-note.txt","size":sample_pc_file.stat().st_size}]})
        system.GetClipboardSequenceNumber.return_value=15
        page.get_by_text("电脑已复制 pc-note.txt",exact=False).wait_for()
        with page.expect_download() as dl_info:
            click("保存到手机")
        assert dl_info.value.suggested_filename=="pc-note.txt"
        clip_meta.clear()
        clip_meta.update({"kind":"text"})
        # Phone -> PC file upload from 1-tap Dock entry loads file onto PC clipboard.
        page.locator('input[aria-label="选择要传到电脑的文件"]').set_input_files({
            "name":"from-phone.txt","mimeType":"text/plain","buffer":b"hello-pc",
        })
        page.get_by_text("已传到电脑：from-phone.txt",exact=False).wait_for()
        assert (recv_dir/"from-phone.txt").read_bytes()==b"hello-pc"
        assert pc_set_files.called
        click("立即粘贴")
        page.wait_for_timeout(150)
        assert [c.args[0] for c in fake.key_down.call_args_list[-2:]]==["ctrl","v"]
        fake.reset_mock()
        print("RTC lock, default clipboard sync, PC/phone file transfer and gesture fallback passed")
        click("更多")
        click("适应屏幕")
        # Use the browser's multi-touch input path with a mocked host mouse.
        touch_session=page.context.new_cdp_session(page)
        def fingers(kind,*positions):
            touch_session.send("Input.dispatchTouchEvent",{"type":"touch"+kind,"touchPoints":[
                {"id":i+1,"x":x,"y":y} for i,(x,y) in enumerate(positions)]})
            page.wait_for_timeout(65)
        pad=page.locator(".rf-remote-pad")
        picture=page.locator(".rf-remote-picture")
        mouse_box=page.locator(".rf-mouse-shell")
        arrow=page.locator(".rf-pointer-arrow")
        def middle_of(el):
            r=el.bounding_box()
            return r["x"]+r["width"]/2,r["y"]+r["height"]/2
        def aligned():
            page.wait_for_timeout(180)
            tip=arrow.bounding_box()
            video=picture.bounding_box()
            shell=mouse_box.bounding_box()
            assert tip and shell,(tip,shell,host_cursor)
            assert abs(tip["x"]-video["x"]-video["width"]*host_cursor[0]/639)<1.6,(tip,video,host_cursor)
            assert abs(tip["y"]-video["y"]-video["height"]*host_cursor[1]/359)<1.6,(tip,video,host_cursor)
            side=112 if page.viewport_size["width"]<=360 or page.viewport_size["height"]<=420 else 124
            assert abs(shell["width"]-side)<.5 and abs(shell["height"]-side)<.5,shell
            assert abs(pad.bounding_box()["width"]-side*.42)<.5
            assert abs(tip["width"]-18)<.5 and abs(tip["height"]-26)<.5,tip
            return tip
        tip=aligned()
        shell=mouse_box.bounding_box()
        assert abs(shell["x"]-tip["x"]-5)<1 and abs(shell["y"]-tip["y"]-6)<1
        assert not page.locator(".rf-mouse-zone,.rf-remote-actual").count()
        px,py=middle_of(pad)
        fingers("Start",(px,py))
        fingers("Move",(px+42,py))
        # The tip moves locally before any host packet. Aiming sends a single
        # reliable final coordinate, never a trail of hover messages.
        assert abs(arrow.bounding_box()["x"]-tip["x"]-42)<1
        assert host_cursor==[320,180] and not fake.move_to.called
        fingers("End")
        after=aligned()
        assert abs(after["x"]-tip["x"]-42)<1,(tip,after)
        assert host_cursor[0]>320 and not fake.mouse_down.called
        # A delayed echo must not pull the pointer back, even after the old
        # 950 ms timeout, nor after a newer coordinate has already been seen.
        session=remote.access.session
        prior=session.sample()
        assert session.local_pointer and "x" not in prior and "y" not in prior
        with patch.object(session,"sample",side_effect=lambda:dict(prior,x=.1,y=.1,pointer_seq=-1,tick=int(time.monotonic()*1000))):
            page.wait_for_timeout(1250)
            aligned()
        px,py=middle_of(pad)
        fingers("Start",(px,py))
        fingers("End")
        assert fake.mouse_down.call_count==fake.mouse_up.call_count==1
        fingers("Start",(px,py))
        ring=middle_of(page.locator(".rf-hold-ring"))
        tip=arrow.bounding_box()
        assert abs(ring[0]-tip["x"])<1 and abs(ring[1]-tip["y"])<1
        page.wait_for_timeout(410)
        fingers("Move",(px-24,py))
        assert fake.mouse_down.call_count==2 and fake.mouse_up.call_count==1
        fingers("End")
        assert fake.mouse_up.call_count==2
        initial_tip=aligned()
        initial_shell=mouse_box.bounding_box()
        r=picture.bounding_box()
        mid=r["y"]+r["height"]/2-45
        before_cursor=host_cursor.copy()
        fingers("Start",(155,mid),(235,mid))
        fingers("Move",(115,mid),(275,mid))
        fingers("End")
        assert picture.bounding_box()["width"]>1.5*r["width"]
        assert before_cursor==host_cursor
        tip=aligned()
        for axis in ("x","y"):
            assert abs(tip[axis]-initial_tip[axis])<1.5,(initial_tip,tip)
            assert abs(mouse_box.bounding_box()[axis]-initial_shell[axis])<1.5
        # Zoom back out around a different point and ensure the finger target stays fixed.
        fingers("Start",(65,mid),(205,mid))
        fingers("Move",(100,mid),(170,mid))
        fingers("End")
        back=aligned()
        assert abs(picture.bounding_box()["width"]-r["width"])<1
        assert abs(back["x"]-tip["x"])<1.5 and abs(back["y"]-tip["y"])<1.5
        click("1×")
        scaled=aligned()
        assert abs(scaled["x"]-back["x"])<1.5
        click("2×")
        scaled=aligned()
        assert abs(scaled["x"]-back["x"])<1.5
        # Pan the cursor out of view. The return action changes only the view.
        fingers("Start",(340,mid))
        fingers("Move",(40,mid))
        fingers("End")
        click("回到指针")
        aligned()
        assert before_cursor==host_cursor
        click("更多")
        click("适应屏幕")
        fingers("Start",(70,mid),(150,mid))
        fingers("Move",(30,mid),(190,mid))
        fingers("End")
        assert before_cursor==host_cursor
        tip=aligned()
        px,py=middle_of(pad)
        fingers("Start",(px,py))
        fingers("Move",(px-42,py))
        fingers("End")
        after=aligned()
        assert abs(after["x"]-tip["x"]+42)<1.6,(tip,after)
        assert fake.mouse_down.call_count==fake.mouse_up.call_count==2
        page.evaluate("""() => {
            Object.defineProperty(testPeer,'connectionState',{configurable:true,value:'disconnected'})
            testPeer.dispatchEvent(new Event('connectionstatechange'))
        }""")
        page.get_by_text("画面已过期，暂停输入").wait_for()
        assert page.get_by_role("button",name="左键",exact=True).is_disabled()
        assert not pad.is_disabled(), "virtual mouse handle must stay freely movable during lag"
        assert page.locator(".rf-stale").bounding_box()["height"]<48
        # User can pre-aim virtual mouse freely during network lag; clicks stay safely blocked.
        stale_tip=arrow.bounding_box()
        stale_host=host_cursor.copy()
        px,py=middle_of(pad)
        fingers("Start",(px,py))
        fingers("Move",(px+28,py))
        fingers("End")
        assert abs(arrow.bounding_box()["x"]-stale_tip["x"]-28)<2
        assert host_cursor==stale_host and page.locator(".rf-pending-dot").is_visible()
        # Tapping Left while stale reacts visually without injecting a PC click.
        lx,ly=middle_of(page.locator(".rf-left"))
        fingers("Start",(lx,ly))
        fingers("End")
        assert fake.mouse_down.call_count==2
        page.wait_for_timeout(150)
        page.evaluate("delete testPeer.connectionState; testPeer.dispatchEvent(new Event('connectionstatechange'))")
        page.get_by_text("画面已过期，暂停输入").wait_for(state="hidden")
        # Once network recovers, the pre-aimed pointer auto-syncs to the PC without clicking.
        aligned()
        assert host_cursor[0]>stale_host[0] and remote.access.busy and fake.mouse_down.call_count==2
        before_cursor=host_cursor.copy()
        before_x=picture.bounding_box()["x"]
        fingers("Start",(146,mid))
        fingers("Move",(199,mid))
        fingers("End")
        assert abs(picture.bounding_box()["x"]-before_x-53)<2
        assert before_cursor==host_cursor
        aligned()
        grip=mouse_box.bounding_box()
        assert grip["x"]+grip["width"]<=page.viewport_size["width"]
        assert fake.mouse_down.call_count==fake.mouse_up.call_count==2
        click("右键")
        page.wait_for_timeout(100)
        assert fake.mouse_up.call_args.args==("right",)
        click("中键")
        page.wait_for_timeout(100)
        assert fake.mouse_up.call_args.args==("middle",)
        wheel=page.locator(".rf-wheel").bounding_box()
        wx,wy=wheel["x"]+wheel["width"]/2,wheel["y"]+wheel["height"]/2
        nscroll=fake.scroll.call_count
        fingers("Start",(wx,wy))
        fingers("Move",(wx,wy+40))
        fingers("End")
        assert fake.scroll.call_count>nscroll and fake.mouse_down.call_count==4
        click("更多")
        click("锁定触控")
        fingers("Start",(155,mid))
        fingers("End")
        assert fake.mouse_down.call_count==4
        click("解除触控锁定")
        click("更多")
        click("适应屏幕")
        click("更多")
        click("铺满画面")
        page.locator('.rf-remote[data-expanded=true]').wait_for()
        assert pad.is_visible()
        assert page.locator(".rf-remote-stage").bounding_box()["height"]>=page.viewport_size["height"]-1
        if page.evaluate("document.fullscreenEnabled"):
            page.wait_for_function("document.fullscreenElement===document.querySelector('.rf-remote')")
        click("隐藏工具栏")
        click("显示工具栏")
        tip=aligned()
        px,py=middle_of(pad)
        fingers("Start",(px,py))
        fingers("Move",(px+28,py-26))
        fingers("End")
        after=aligned()
        assert abs(after["x"]-tip["x"]-28)<2 and abs(after["y"]-tip["y"]+26)<2,(tip,after)
        assert picture.bounding_box()["height"]>=page.viewport_size["height"]-2
        preview("mouse-overlay")
        # The thumb reaches the bezel first. A stationary contact must keep
        # revealing desktop pixels, without generating a hover/click trail.
        px,py=middle_of(pad)
        start_cursor=host_cursor.copy()
        fingers("Start",(px,py))
        fingers("Move",(385,py))
        edge_x=picture.bounding_box()["x"]
        page.wait_for_timeout(280)
        assert picture.bounding_box()["x"]<edge_x-32
        assert host_cursor==start_cursor
        fingers("End")
        aligned()
        stopped=picture.bounding_box()["x"]
        page.wait_for_timeout(220)
        assert abs(picture.bounding_box()["x"]-stopped)<1
        assert host_cursor[0]>start_cursor[0] and fake.mouse_down.call_count==4
        click("更多")
        click("适应屏幕")
        click("更多")
        click("铺满画面")
        after=aligned()
        saved=middle_of(arrow)
        # Move the phone target near the bottom edge to exercise the dock.
        px,py=middle_of(pad)
        fingers("Start",(px,py))
        fingers("Move",(px,py+page.viewport_size["height"]-42-after["y"]))
        assert abs(middle_of(pad)[0]-px)<1, "grip must not flip during a slide"
        fingers("End")
        page.locator('.rf-remote[data-dock-top=true]').wait_for()
        assert page.locator(".rf-dock").bounding_box()["y"]<50
        aligned()
        page.touchscreen.tap(saved[0]-7,saved[1]-9)
        page.locator('.rf-remote[data-dock-top=false]').wait_for()
        aligned()
        assert fake.mouse_down.call_count==4
        click("更多")
        click("适应屏幕")
        assert picture.bounding_box()["width"]<=page.viewport_size["width"]+1
        aligned()
        pad.wait_for()
        # A touch on the screen aims without pressing. A slip on a side
        # button cancels the click. The first wake-up tap is consumed.
        rect=picture.bounding_box()
        page.touchscreen.tap(rect["x"]+rect["width"]*.23,rect["y"]+rect["height"]*.35)
        aligned()
        assert abs(host_cursor[0]-147)<3 and abs(host_cursor[1]-126)<3,host_cursor
        at_rest=host_cursor.copy()
        lx,ly=middle_of(page.locator(".rf-left"))
        fingers("Start",(lx,ly))
        fingers("Move",(lx-12,ly))
        fingers("End")
        assert fake.mouse_down.call_count==4
        click("更多")
        click("铺满画面")
        page.get_by_role("button",name="轻触恢复工具").wait_for(timeout=7500)
        page.wait_for_timeout(380)
        assert session.idle and not pad.is_visible() and not page.locator(".rf-dock").is_visible()
        assert arrow.is_visible() and not mouse_box.count()
        preview("idle")
        page.touchscreen.tap(160,420)
        pad.wait_for(timeout=2000)
        page.wait_for_timeout(350)
        assert not session.idle and host_cursor==at_rest and fake.mouse_down.call_count==4
        fingers("Start",(350,410))
        fingers("Move",(40,410))
        fingers("End")
        page.get_by_text("找回指针",exact=True).wait_for(timeout=7500)
        preview("idle-outside")
        page.touchscreen.tap(160,420)
        pad.wait_for(timeout=2000)
        aligned()
        assert host_cursor==at_rest and fake.mouse_down.call_count==4
        click("更多")
        page.get_by_text("画面约",exact=False).wait_for()
        preview("more-tools")
        click("省流模式")
        page.wait_for_timeout(400)
        assert session.track.profile=="economy"
        click("更多")
        click("自动画质")
        click("更多")
        click("适应屏幕")
        # Application warps and in-order host updates must not overwrite the
        # phone target. A click uses that exact target, even after a warp.
        target=host_cursor.copy()
        before=arrow.bounding_box()
        host_cursor[:]=[635,356]
        page.wait_for_timeout(350)
        assert arrow.bounding_box()==before
        click("左键")
        page.wait_for_timeout(250)
        assert host_cursor==target and fake.mouse_down.call_count==5
        aligned()
        rect=picture.bounding_box()
        assert abs(rect["x"])<1,rect
        page.touchscreen.tap(rect["x"]+rect["width"]-3,rect["y"]+rect["height"]-3)
        edge_tip=aligned()
        assert host_cursor[0]>630 and host_cursor[1]>350,host_cursor
        limits=mouse_box.bounding_box()
        assert limits["x"]>=0 and limits["x"]+limits["width"]<=390
        assert abs(limits["x"]-edge_tip["x"]-5)<1 and abs(limits["y"]-edge_tip["y"]-6)<1
        assert fake.mouse_down.call_count==5, fake.mock_calls[-8:]
        # A larger grip at the bottom-right edge may shift the view but never the PC target.
        corner=host_cursor.copy()
        for label,side in [("大号鼠标",140),("紧凑鼠标",106),("标准鼠标",124)]:
            click("更多")
            click(label)
            rect=mouse_box.bounding_box()
            assert rect and abs(rect["width"]-side)<.5 and rect["x"]+side<=390 and rect["y"]+side<=page.viewport_size["height"]
            assert host_cursor==corner and fake.mouse_down.call_count==5
            # Four sectors surround a continuous centre. The bottom of the pad must not scroll.
            assert mouse_box.evaluate("""el=>{
                const {left,top,width}=el.getBoundingClientRect()
                const at=(x,y)=>document.elementFromPoint(left+width*x,top+width*y)?.closest('[data-part]')?.dataset.part
                return at(.5,.69)==='pad' && at(.5,.85)==='wheel' && at(.5,.15)==='fine'
                  && at(.15,.5)==='left' && at(.85,.5)==='right'
            }""")
        edge_tip=aligned()
        limits=mouse_box.bounding_box()
        # A pinch away from the cursor must keep even a corner target fixed,
        # along with its grip, including the return through 1x.
        for start,end in [((140,220),(100,260)),((100,260),(140,220))]:
            fingers("Start",(start[0],300),(start[1],300))
            fingers("Move",(end[0],300),(end[1],300))
            fingers("End")
            again=aligned()
            for axis in ("x","y","width","height"):
                assert abs(again[axis]-edge_tip[axis])<1.5
                assert abs(mouse_box.bounding_box()[axis]-limits[axis])<1.5
        page.touchscreen.tap(*middle_of(picture))
        aligned()
        assert fake.mouse_down.call_count==5, fake.mock_calls[-8:]
        touch_session.detach()
        # A long media stall can switch routes while retaining the lease.
        page.locator(".rf-remote-picture video").evaluate("el=>el.pause()")
        page.wait_for_timeout(690)
        assert not page.locator(".rf-stale").count(), "brief video jitter with live control should not flap"
        page.get_by_text("画面已过期，暂停输入").wait_for()
        frozen_cursor=host_cursor.copy()
        frozen_x=picture.bounding_box()["x"]
        page.mouse.move(80,210)
        page.mouse.down()
        page.mouse.move(155,210,steps=4)
        page.mouse.up()
        page.wait_for_timeout(150)
        assert picture.bounding_box()["x"]>frozen_x+65 and host_cursor==frozen_cursor
        page.locator(".rf-remote-picture canvas:visible").wait_for(timeout=8500)
        page.get_by_text("画面已过期，暂停输入").wait_for(state="hidden",timeout=4500)
        assert remote.access.session is session and session.stream and fake.mouse_down.call_count==5
        print("Aim, slip cancellation, wake, data saver and same-session media recovery passed")
        print("Floating mouse motion, zoom, pan, local ownership, touch buttons and fullscreen passed")
        grant("disconnect")
        wait_closed()
        page.get_by_role("button",name="重新连接",exact=True).wait_for()
        assert not remote.access.busy
        fake.reset_mock()
        job=ActiveRunHandle("pause", "wf", "运行中的流程")
        runner._active_runs["pause"]=job
        runner._desktop_run_id="pause"
        page.reload()
        page.get_by_text("申请接管",exact=True).first.click()
        click("申请暂停流程")
        page.get_by_text("已申请接管，等待当前动作结束",exact=False).wait_for()
        assert job.manual_assist and not remote.access.busy
        runner._active_runs.pop("pause")
        runner._desktop_run_id=""
        page.reload()
        page.evaluate("window.nativeFullscreen=Element.prototype.requestFullscreen; Element.prototype.requestFullscreen=undefined")
        page.get_by_text("远程桌面",exact=True).first.click()
        pad.wait_for(timeout=18000)
        assert remote.access.busy
        for width,height in [(320,660),(844,390),(390,844)]:
            page.set_viewport_size({"width":width,"height":height})
            page.wait_for_timeout(150)
            assert page.locator(".rf-remote").evaluate("el=>el.scrollWidth <= el.clientWidth+1 && el.scrollHeight<=el.clientHeight+1")
            aligned()
            dock=page.locator(".rf-dock").bounding_box()
            assert dock["width"]<=297 and dock["height"]<=51,dock
            if width==320:
                preview("compact-narrow")
            if width==844:
                preview("connected-wide")
                # WebView fallback fills the stage without native fullscreen.
                assert page.locator(".rf-remote-stage").bounding_box()["height"]>=389
                preview("immersive-wide")
                page.evaluate("() => {Element.prototype.requestFullscreen=window.nativeFullscreen}")
                page.evaluate("""() => {
                    screen.orientation.lock=async value=>{window.orientationRequest=value}
                    screen.orientation.unlock=()=>{window.orientationRequest='auto'}
                }""")
                click("更多")
                click("横屏显示")
                page.wait_for_function("window.orientationRequest==='landscape'")
                click("更多")
                click("自动旋转")
                page.wait_for_function("window.orientationRequest==='auto'")
                page.evaluate("delete screen.orientation.lock;delete screen.orientation.unlock")
        click("更多")
        click("适应屏幕")
        box=page.locator(".rf-remote-picture").bounding_box()
        preview('connected')
        click("键盘")
        field=page.get_by_label("电脑输入",exact=True)
        assert field.evaluate("el=>document.activeElement===el")
        page.set_viewport_size({"width":390,"height":470})
        page.wait_for_timeout(150)
        preview("keyboard")
        assert field.bounding_box()["y"]+field.bounding_box()["height"] <= 470
        click("Ctrl")
        click("Shift")
        assert field.evaluate("el=>document.activeElement===el")
        field.press("A")
        page.wait_for_timeout(130)
        assert [c.args[0] for c in fake.key_down.call_args_list]==["ctrl","shift","a"],fake.mock_calls
        assert [c.args[0] for c in fake.key_up.call_args_list]==["a","shift","ctrl"]
        click("Alt")
        click("Tab")
        click("Win")
        click("Win 组合键")
        click("D")
        page.wait_for_timeout(100)
        assert [c.args[0] for c in fake.key_down.call_args_list[3:]]==["alt","tab","win","win","d"]
        assert not fake._send_unicode_char.called
        field.fill("文A")
        page.wait_for_function("!document.querySelector('.rf-type-input').value")
        assert fake._send_unicode_char.call_count==2
        # An interrupted text command is discarded and never auto-replayed.
        fake._send_unicode_char.return_value=False
        field.fill("保留")
        page.get_by_text("未能完成输入",exact=False).wait_for()
        assert field.input_value()==""
        fake._send_unicode_char.return_value=True
        fake.reset_mock()
        field.fill("")
        field.dispatch_event("compositionstart")
        field.fill("pin")
        page.wait_for_timeout(300)
        assert not fake._send_unicode_char.called
        field.fill("拼音")
        field.dispatch_event("compositionend")
        page.wait_for_function("!document.querySelector('.rf-type-input').value")
        assert [c.args[0] for c in fake._send_unicode_char.call_args_list]==list("拼音")
        field.fill("长"*150)
        page.wait_for_function("!document.querySelector('.rf-type-input').value")
        assert fake._send_unicode_char.call_count==152
        # A matching receipt must not clear characters typed in flight.
        fake._send_unicode_char.side_effect=lambda ch:time.sleep(.12) or True
        field.fill("原文")
        page.wait_for_timeout(60)
        field.fill("原文续写")
        page.wait_for_function("document.querySelector('.rf-type-input').value==='续写'")
        page.wait_for_function("!document.querySelector('.rf-type-input').value")
        fake._send_unicode_char.side_effect=None
        remote_viewer.return_value=True
        fake.reset_mock()
        field.fill("a1")
        page.wait_for_function("!document.querySelector('.rf-type-input').value")
        assert [c.args[0] for c in fake._send_vk_scancode.call_args_list]==[65,65,49,49]
        field.fill("远程中文")
        page.wait_for_function("!document.querySelector('.rf-type-input').value")
        clipboard.assert_called_once_with("远程中文")
        assert [c.args[0] for c in fake._send_vk_scancode.call_args_list[4:]]==[162,86,86,162]
        remote_viewer.return_value=False
        pc_set_text.reset_mock()
        fake.reset_mock()
        page.evaluate("window.phoneClip='刚刚复制'")
        click("粘贴 Ctrl+V")
        page.wait_for_timeout(350)
        pc_set_text.assert_called_once_with("刚刚复制")
        assert [c.args[0] for c in fake.key_down.call_args_list]==["ctrl","v"]
        # Quick local phrases panel replaces shortcut grid cleanly without growing height.
        pc_set_text.reset_mock()
        click("短语")
        click("已确认")
        page.wait_for_timeout(300)
        pc_set_text.assert_called_once_with("已确认")
        click("短语")
        fake.reset_mock()
        click("复制 Ctrl+C")
        click("粘贴 Ctrl+V")
        click("Ctrl")
        click("Shift")
        preview("keyboard-chord")
        click("S")
        click("Ctrl")
        click("更多按键")
        click("F5")
        click("更多按键")
        field.press("Control+c")
        page.wait_for_timeout(250)
        assert [c.args[0] for c in fake.key_down.call_args_list]==[
            "ctrl","c","ctrl","v","ctrl","shift","s","ctrl","f5","ctrl","c"],fake.mock_calls
        assert [c.args[0] for c in fake.key_up.call_args_list]==[
            "c","ctrl","v","ctrl","s","shift","ctrl","f5","ctrl","c","ctrl"]
        assert not fake._send_unicode_char.called
        click("收起键盘")
        page.set_viewport_size({"width":390,"height":844})
        page.wait_for_timeout(180)
        # Window switcher inside More cleanly lists and focuses PC windows.
        click("更多")
        click("切换窗口")
        page.get_by_text("微信",exact=True).wait_for()
        page.get_by_text("微信",exact=True).click()
        page.get_by_text("已切换至「微信」",exact=False).wait_for()
        assert win_activate.called
        # Left/right handedness toggle switches handle side cleanly and restores right hand.
        click("更多")
        click("左手手柄")
        assert page.locator(".rf-mouse-shell").get_attribute("data-hand")=="left"
        click("更多")
        click("右手手柄")
        assert page.locator(".rf-mouse-shell").get_attribute("data-hand")=="right"
        x,y=box["x"],box["y"]+box["height"]/2
        page.mouse.move(x+box["width"]*.25,y)
        page.mouse.down()
        page.mouse.move(x+box["width"]*.75,y,steps=10)
        page.mouse.up()
        page.wait_for_timeout(400)
        assert fake.mouse_down.call_count==fake.mouse_up.call_count==1, fake.mock_calls
        assert abs(fake.move_to.call_args.args[0]-479)<3, fake.mock_calls
        pc=remote.access.session
        pc._local_input()
        page.get_by_text("电脑端正在操作",exact=False).wait_for()
        assert page.get_by_role("button",name="左键",exact=True).is_disabled()
        page.get_by_text("电脑端正在操作",exact=False).wait_for(state="hidden")
        assert remote.access.session is pc and pc.heartbeat
        print("Local priority, text receipts, IME composition and failed-write replay prevention passed")
        # Keep real WebRTC data channels, replacing only the measurements.
        page.evaluate("""() => {
          window.rtt=.24
          window.sample=0
          window.lost=0
          RTCPeerConnection.prototype.getStats=async()=>new Map([
            ['pair',{id:'pair',type:'candidate-pair',state:'succeeded',nominated:true,
                currentRoundTripTime:window.rtt,localCandidateId:'a',remoteCandidateId:'b'}],
            ['a',{candidateType:'relay'}],['b',{candidateType:'host'}],
            ['v',{id:'v',type:'inbound-rtp',kind:'video',framesPerSecond:16,
               packetsReceived:100*++window.sample,packetsLost:window.lost,jitter:.01}]
          ])
        }""")
        def profile(name):
            for _ in range(95):
                if page.locator(".rf-wake").is_visible():
                    click("轻触恢复工具")
                if remote.access.session and remote.access.session.track.profile==name:
                    return
                page.wait_for_timeout(100)
            raise AssertionError((name,page.locator(".rf-remote-head").inner_text()))
        profile("balanced")
        click("精细拖动")
        page.locator(".rf-remote-pad").hover()
        page.mouse.down()
        page.wait_for_timeout(300)
        assert page.locator(".rf-loupe").is_visible(), "precision loupe should appear while fine dragging"
        assert page.locator(".rf-loupe").evaluate("""el=>{
            const r=el.getBoundingClientRect(), p=document.querySelector('.rf-mouse-shell').getBoundingClientRect()
            return r.left>=0 && r.right<=innerWidth && r.top>=0 && r.bottom<=innerHeight &&
              (r.right<=p.left || r.left>=p.right || r.bottom<=p.top || r.top>=p.bottom)
        }""")
        assert fake.mouse_down.call_count==2
        page.evaluate("window.rtt=.06;window.lost=25")
        page.wait_for_timeout(1900)
        assert remote.access.session.track.profile=="balanced" and fake.mouse_up.call_count==1
        page.mouse.up()
        assert not page.locator(".rf-loupe").count()
        profile("economy")
        assert fake.mouse_up.call_count==2
        profile("balanced")
        profile("clear")
        print("Real RTC profile changes passed with simulated RTT, packet loss and recovery")
        page.locator(".rf-remote-pad").hover()
        page.mouse.down()
        page.wait_for_timeout(250)
        page.locator(".rf-remote-picture video").evaluate("el=>el.pause()")
        page.get_by_text("画面已过期，暂停输入").wait_for()
        assert page.get_by_role("button",name="左键",exact=True).is_disabled()
        page.wait_for_timeout(2800)
        assert remote.access.busy and not remote.access.session.pointer.held
        page.locator(".rf-remote-picture video").evaluate("el=>el.play()")
        page.get_by_text("画面已过期，暂停输入").wait_for(state="hidden")
        page.mouse.up()
        page.wait_for_timeout(250)
        assert fake.mouse_down.call_count==fake.mouse_up.call_count==3, fake.mock_calls
        page.locator(".rf-remote-pad").hover()
        page.mouse.down()
        page.wait_for_timeout(300)
        assert fake.mouse_down.call_count==4
        page.context.set_offline(True)
        page.get_by_text("画面已过期，暂停输入").wait_for()
        page.wait_for_timeout(950)
        assert not remote.access.session.pointer.held
        page.context.set_offline(False)
        page.get_by_text("画面已过期，暂停输入").wait_for(state="hidden")
        assert remote.access.busy and fake.mouse_down.call_count==4
        page.context.set_offline(True)
        wait_closed()
        page.mouse.up()
        assert fake.mouse_up.call_count==4
        page.context.set_offline(False)
        pad.wait_for(timeout=16000)
        assert remote.access.busy and fake.mouse_down.call_count==4
        assert remote.access.session is not pc
        view=picture.evaluate("el=>el.style.transform")
        page.evaluate("""() => {
          window.oldStage=document.querySelector('.rf-remote-stage')
          Object.defineProperty(document,'hidden',{configurable:true,value:true})
          document.dispatchEvent(new Event('visibilitychange'))
          window.dispatchEvent(new Event('pagehide'))
        }""")
        wait_closed()
        assert not page.locator(".rf-remote-auth").count()
        page.route("**/api/remote/challenge",lambda route:route.abort(),times=2)
        page.evaluate("""() => {
          delete document.hidden
          document.dispatchEvent(new Event('visibilitychange'))
          window.dispatchEvent(new Event('pageshow'))
        }""")
        pad.wait_for(timeout=16000)
        assert picture.evaluate("el=>el.style.transform")==view
        assert page.evaluate("window.oldStage===document.querySelector('.rf-remote-stage')")
        assert fake.mouse_down.call_count==4 and fake.mouse_up.call_count==4
        print("Long offline and background return resumed the same viewport without replaying input")
        click("精细拖动")
        page.locator(".rf-remote-pad").hover()
        page.mouse.down()
        page.wait_for_timeout(300)
        assert fake.mouse_down.call_count==5
        # Closing SCTP during a drag must release the button immediately and
        # transfer the existing lease without replaying the held gesture.
        original=remote.access.session
        page.evaluate("testControl.close()")
        page.locator(".rf-stale").wait_for()
        page.wait_for_timeout(300)
        assert remote.access.session is original and not original.pointer.held
        page.locator(".rf-remote-picture canvas:visible").wait_for()
        page.locator(".rf-stale").wait_for(state="hidden")
        page.mouse.up()
        assert original.stream and remote.access.session is original
        assert fake.mouse_down.call_count==fake.mouse_up.call_count==5
        click("左键")
        page.wait_for_timeout(250)
        assert fake.mouse_down.call_count==fake.mouse_up.call_count==6
        page.locator(".rf-remote-pad").hover()
        page.mouse.down()
        page.wait_for_timeout(300)
        assert fake.mouse_down.call_count==7
        grant("revoke")
        wait_closed()
        page.mouse.up()
        assert fake.mouse_up.call_count==7
        page.reload()
        click("扫一扫")
        page.locator('input[type=file]').last.set_input_files({"name":"desktop.png","mimeType":"image/png",
            "buffer":cv2.imencode(".png",pixels)[1].tobytes()})
        page.get_by_text("已识别授权码",exact=False).wait_for()
        assert page.get_by_label("一次性配对码").input_value()==code and not remote.access.busy
        click("断开并关闭")
        handle=ActiveRunHandle("run","wf","测试")
        handle.assistance={"id":"ticket","message":"需要协助","retry":False,"expires_at":time.time()+180}
        runner._active_runs["run"]=handle
        runner._desktop_run_id="run"
        page.reload()
        page.get_by_role("button",name="远程接管",exact=True).wait_for()
        preview("assistance")
        page.get_by_role("button",name="远程接管",exact=True).click()
        click("使用旧版配对码")
        page.get_by_label("一次性配对码").fill(grant("pair", keyboard=False)["code"])
        connect()
        click("键盘")
        page.get_by_text("电脑未授权键盘输入",exact=False).wait_for()
        assert not page.get_by_label("电脑输入",exact=True).count()
        click("更多")
        assert not page.get_by_text("同步剪贴板",exact=True).count()
        click("关闭更多工具")
        page.get_by_role("button",name="交还并复查",exact=True).wait_for()
        assert not runner.request_recheck("run","ticket",False)
        click("交还并复查")
        wait_closed()
        page.wait_for_timeout(400)
        assert handle.assist_check.is_set()
        assert page.evaluate("!document.fullscreenElement")
        page.get_by_role("dialog",name="远程桌面").wait_for(state="hidden")
        runner._active_runs.pop("run")
        runner._desktop_run_id=""
        grant("revoke")

        # A new PC QR pairs both services through the worker in a single scan.
        # Lose the response *after* the server has committed the device key.
        token=grant("invite")["code"]
        link=base+"/mobile?name=Demo#pin=123456&desktop=RFD1%3A"+token
        full=cv2.QRCodeEncoder_create().encode(link)
        pixels=cv2.resize(full,None,fx=8,fy=8,interpolation=cv2.INTER_NEAREST)
        camera="data:image/png;base64,"+base64.b64encode(cv2.imencode(".png",pixels)[1]).decode()
        page.evaluate("""() => {
            const screen=document.createElement('canvas')
            screen.width=720; screen.height=640
            const ctx=screen.getContext('2d')
            ctx.fillStyle='#162f55';ctx.fillRect(0,0,720,640)
            const stream=screen.captureStream(20)
            Object.defineProperty(navigator,'mediaDevices',{value:{getUserMedia:async()=>stream}})
            Object.defineProperty(window,'BarcodeDetector',{value:undefined})
            window.camera=stream
            window.drawCode=async src=>{
                const img=new Image()
                img.src=src
                await img.decode()
                ctx.imageSmoothingEnabled=false
                ctx.fillStyle='#fff';ctx.fillRect(125,85,470,470)
                ctx.drawImage(img,150,110,420,420)
                // A real camera keeps supplying frames even on a static QR.
                const refresh=setInterval(()=>{
                    if(!stream.active){clearInterval(refresh);return}
                    ctx.drawImage(img,150,110,420,420)
                },120)
            }
        }""")
        calls=[]
        def accepted_but_lost(route):
            calls.append("pair")
            assert route.fetch().ok
            route.abort()
        page.route("**/api/remote/pair",accepted_but_lost)
        click("扫一扫")
        page.locator(".rf-scan-window[data-active=true]").wait_for()
        preview("scanner-open")
        try:
            page.evaluate("src=>window.drawCode(src)",camera)
            page.get_by_text("已绑定并连接至「Demo」",exact=True).wait_for(timeout=16000)
        except Exception:
            print("Scanner active:", page.locator(".rf-scan-window").count(), "pair attempts:", len(calls), errors)
            raise
        assert calls==["pair"] and remote.access.status()["paired"] and not remote.access.busy
        assert token not in page.evaluate("JSON.stringify(localStorage)")
        page.unroute("**/api/remote/pair")

        # Simulate ICE yielding no working path after a signed, successful
        # offer. Fallback must reuse the pending lease, never start a second one.
        page.evaluate("""() => {
            RTCPeerConnection.prototype.setRemoteDescription=async()=>{}
        }""")
        with page.expect_response("**/api/remote/offer"):
            page.get_by_text("远程桌面",exact=True).first.click()
        negotiating=remote.access.session
        page.locator(".rf-remote-picture canvas:visible").wait_for(timeout=14000)
        assert remote.access.session is negotiating and negotiating.stream
        click("更多")
        click("断开连接")
        wait_closed()
        page.get_by_role("dialog",name="远程桌面").wait_for(state="hidden")
        # Block WebRTC to exercise real encrypted WebSocket and HTTP fallback
        # with the same device. No external tunnel, actual input or screen.
        packet_sizes=[]
        def measure(ws):
            if ws.url.endswith("/remote/stream"):
                ws.on("framereceived",lambda data:packet_sizes.append(len(data)))
        page.on("websocket",measure)
        for use_socket in (True,False):
            page.evaluate("""blocked => {
                window.RTCPeerConnection=blocked?undefined:class {constructor(){throw Error('RTC unavailable')}}
                window.nativeReads=0
                window.clipStamp=1
                window.ownClip=false
                window.Capacitor={platform:'android',Plugins:{
                  ClipVersion:{current:async()=>({version:window.clipStamp||1,text:true,own:!!window.ownClip})},
                  Clipboard:{
                    read:async()=>{window.nativeReads++;return {value:window.phoneClip,type:'text/plain'}},
                    write:async ({string})=>{window.ownClip=true;window.clipStamp++;window.copies.push(string)}
                  },
                  App:{addListener(name,fn){
                    if(name==='appStateChange')window.appState=fn
                    return {remove(){window.appState=null}}
                  }}
                }}
                if(blocked){
                    const Native=window.WebSocket
                    window.WebSocket=class extends Native{
                        constructor(url,...rest){
                            if(url.endsWith('/remote/stream'))throw Error('blocked')
                            super(url,...rest)
                        }
                    }
                }
            }""",not use_socket)
            page.get_by_text("远程桌面",exact=True).first.click()
            page.locator(".rf-remote-picture canvas:visible").wait_for(timeout=12000)
            pad.wait_for()
            stream=remote.access.session.stream
            assert stream and stream.socket==use_socket
            page.wait_for_timeout(500)
            assert stream.session.local_pointer and "x" not in stream.session.sample()
            assert stream._partial, "signed partial updates must work on WS and HTTP"
            assert stream._pipeline == use_socket
            assert stream._atlas
            assert stream.ack>=2 and bool(stream.received)==use_socket,(stream.received,stream.ack)
            lock_and_restore()
            page.wait_for_timeout(300)
            assert page.evaluate("window.nativeReads")==0
            pc_set_text.reset_mock()
            page.evaluate("window.clipStamp++;window.phoneClip='安卓新复制';document.dispatchEvent(new Event('clipboardchange'))")
            page.wait_for_timeout(700)
            pc_set_text.assert_called_once_with("安卓新复制")
            copied.return_value="复制到手机 "+str(use_socket)
            page.evaluate("window.denyWrite=true")
            system.GetClipboardSequenceNumber.return_value+=1
            page.wait_for_function("text=>window.copies.at(-1)===text",arg=copied.return_value)
            page.evaluate("window.denyWrite=false")
            if sample is None:
                show_tiles=True
                page.wait_for_function("""()=>{
                    const c=document.querySelector('.rf-remote-picture canvas')
                    return [[16,16],[624,344]].every(([x,y])=>{
                        const [r,g,b]=c.getContext('2d').getImageData(x,y,1,1).data
                        return r>220 && b>220 && g<50
                    })
                }""")
                show_tiles=False
            # HTTPS acknowledgments travel on the polls, without a separate
            # input request until the user actually issues an input command.
            if use_socket and sample is not None:
                assert min(packet_sizes)<512<max(packet_sizes),packet_sizes
                print("Static fixture, encrypted WS bytes (full, unchanged):",max(packet_sizes),min(packet_sizes))
            if sample is not None:
                marker=sample[144:160,270:300].copy()
                try:
                    sample[144:160,270:300]=[255,0,255]
                    page.wait_for_function("""dimensions=>{
                        const c=document.querySelector('.rf-remote-picture canvas')
                        const [r,g,b]=c.getContext('2d').getImageData(281,151,1,1).data
                        return r>220 && b>220 && g<50 && c.width===dimensions[0] && c.height===dimensions[1]
                    }""", arg=[sample.shape[1],sample.shape[0]])
                finally:
                    sample[144:160,270:300]=marker
            click("更多")
            click("省流模式")
            page.wait_for_timeout(450)
            assert stream.session.track.profile=="economy"
            click("更多")
            click("自动画质")
            click("更多")
            click("文字优先")
            page.wait_for_timeout(420)
            assert stream.session.track.profile=="clear"
            click("更多")
            click("自动画质")
            fake.reset_mock()
            click("键盘")
            click("复制 Ctrl+C")
            page.wait_for_timeout(450)
            assert [c.args[0] for c in fake.key_down.call_args_list]==["ctrl","c"],fake.mock_calls
            assert stream.received
            click("收起键盘")
            if not use_socket:
                frame_delay = .23
                profile("economy")
                click("左键")
                click("键盘")
                page.get_by_label("电脑输入",exact=True).fill("弱网A")
                page.wait_for_timeout(650)
                assert fake.mouse_down.call_count==fake.mouse_up.call_count==1
                assert [c.args[0] for c in fake._send_unicode_char.call_args_list]==list("弱网A")
                assert remote.access.session is stream.session
                click("收起键盘")
                frame_delay = .65
                page.wait_for_function("!document.querySelector('.rf-stale')")
                page.wait_for_timeout(1300)
                assert stream.session.frame_ms == 850
                prior=stream.ack
                for _ in range(17):
                    page.wait_for_timeout(90)
                    assert not page.locator(".rf-stale").count()
                assert stream.ack>prior, "slow but confirmed frames should still advance"
                frame_delay = 0
                print("HTTP: automatic downshift, click and text with 230 ms added frame delay passed")
            # Brief background switch (<7s) resumes instantaneously on the same session.
            page.evaluate("window.appState({isActive:false})")
            page.wait_for_timeout(450)
            page.evaluate("window.appState({isActive:true})")
            page.wait_for_timeout(250)
            assert remote.access.session is stream.session, "brief background hop should keep session alive"
            # Extended background switch (>7s) closes cleanly and resumes on return.
            page.evaluate("window.appState({isActive:false})")
            wait_closed()
            screen_blocked=True
            page.evaluate("window.appState({isActive:true})")
            page.get_by_text("电脑已锁屏或桌面暂不可用").wait_for()
            assert remote.access.session is not stream.session
            if use_socket:
                screen_blocked=False
                pad.wait_for()
                click("更多")
                click("断开连接")
            else:
                page.evaluate("window.appState({isActive:false})")
                wait_closed()
                screen_blocked=False
                click("断开连接")
            wait_closed()
            page.get_by_role("dialog",name="远程桌面").wait_for(state="hidden")
            page.wait_for_function("!window.appState")
            page.evaluate("delete window.Capacitor")
        print("One-scan pairing, lost response recovery and encrypted WS/HTTP control passed")
        grant("revoke")
        # Browser QR launch consumes and removes the fragment before requests.
        token=grant("invite")["code"]
        page.goto(base+"/mobile?name=Demo#pin=123456&desktop=RFD1%3A"+token)
        page.get_by_text("已绑定电脑，可直接使用远程桌面").wait_for()
        assert remote.access.status()["paired"] and not remote.access.busy
        assert "#" not in page.url and token not in page.evaluate("JSON.stringify(localStorage)")
        # The PIN is sent only after a successful health probe. Retry a
        # transient tunnel error, but do not retry a rejected PIN.
        calls=[]
        def probe(route):
            calls.append("health")
            assert not route.request.headers.get("x-autoforge-pin")
            if len(calls)==1:
                return route.fulfill(status=503,body="retry")
            return route.fulfill(json={"status":"ok","engine":"Runfold"})
        def denied(route):
            calls.append("verify")
            return route.fulfill(status=401,body="unauthorized")
        page.route("**/api/health",probe)
        page.route("**/api/runs/mobile?view=monitor",denied)
        click("管理电脑")
        page.get_by_placeholder("粘贴配对链接",exact=True).fill(base+"/mobile?pin=123456")
        click("验证并添加电脑")
        page.get_by_text("已连上电脑，请核对手机访问口令").wait_for()
        assert calls==["health","health","verify"],calls
        click("关闭电脑管理")
        assert not errors, errors
        print("Remote desktop, drag, revoke, assist and recheck passed")


if __name__ == "__main__":
    check()
