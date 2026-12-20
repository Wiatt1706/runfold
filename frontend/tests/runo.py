"""Built UI and real local APIs on a disposable database. No desktop operations."""
import argparse
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from fastapi import FastAPI
import uvicorn

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))


def exercise_motion(browser, url, shots):
    """Measure rendered frames, keeping hardware-dependent timings diagnostic."""
    from playwright.sync_api import expect
    page = browser.new_page(locale="zh-CN", viewport={"width": 1280, "height": 860})
    page.set_default_timeout(5000)
    try:
        page.goto(url + "/?runo=1")
        dock = page.locator(".rn-dock")
        page.wait_for_selector('.rn-dock[data-level=input]:not([data-moving])')
        if shots:
            page.screenshot(path=shots / "desktop-input.png")
        field = page.get_by_label("指令", exact=True)
        field.fill("拖动测试")
        start = dock.bounding_box()
        # Drag the empty padding of the input bar without taking text selection.
        page.mouse.move(start["x"] + 160, start["y"] + 10)
        page.mouse.down()
        page.mouse.move(start["x"] - 80, start["y"] + 90, steps=10)
        page.mouse.up()
        expect(field).to_have_value("拖动测试")
        page.wait_for_function("x => Math.abs(document.querySelector('.rn-dock').getBoundingClientRect().x - x) < 1",
                               arg=start["x"] - 240)
        before = dock.bounding_box()
        page.reload()
        page.wait_for_selector('.rn-dock[data-level=input]:not([data-moving])')
        for key in ("x", "y"):
            assert abs(dock.bounding_box()[key] - before[key]) < 1
        expect(field).to_have_value("拖动测试")
        field.fill("")
        page.evaluate("""() => {
          window.gaps = []
          let last
          const dock = document.querySelector('.rn-dock')
          function sample(now) {
            if (dock.hasAttribute('data-moving')) {
              if (last) gaps.push(now - last)
              last = now
            } else last = 0
            window.frameSample = requestAnimationFrame(sample)
          }
          sample()
        }""")
        for i in range(3):
            page.get_by_role("button", name="展开当前对话").click()
            page.wait_for_selector('.rn-dock[data-level=panel]:not([data-moving])')
            if shots and i == 0:
                page.wait_for_timeout(650)
                page.screenshot(path=shots / "desktop-chat.png")
            page.get_by_role("button", name="收回输入框").click()
            page.wait_for_selector('.rn-dock[data-level=input]:not([data-moving])')
        gaps = sorted(page.evaluate("() => { cancelAnimationFrame(frameSample); return gaps }"))
        assert gaps, "no animated frames"
        print(f"Chrome dock motion: {len(gaps)} intervals, p50 {gaps[len(gaps)//2]:.1f} ms, "
              f"p95 {gaps[int(len(gaps)*.95)]:.1f} ms, max {max(gaps):.1f} ms")
    finally:
        page.close()


def exercise_pointer(browser, url, native):
    """Replay ownership changes without granting a test workflow desktop access."""
    from playwright.sync_api import expect
    page = browser.new_page(locale="zh-CN", reduced_motion="reduce", device_scale_factor=1.5)
    page.set_default_timeout(4500)
    if native:
        page.add_init_script("""window.pointer = []
          window.__TAURI__ = {core: {invoke: async (cmd, args) => {
            if (cmd === 'pointer') pointer.push(args)
          }}}""")
    storage = 'localStorage' if native else 'sessionStorage'
    page.add_init_script(f"""{storage}.setItem('runfold.runo.active', JSON.stringify({{
          id: 'run_test', name: '模拟桌面状态', workflowId: 'test'
        }}))""")
    status = {"id": "run_test", "status": "running", "desktop_control": False}
    page.route("**/api/runs/run_test/status", lambda route: route.fulfill(json=status))
    try:
        page.goto(url + "/?runo=1")
        dock = page.locator(".rn-dock")
        expect(dock).to_have_attribute("data-level", "task")
        expect(dock).to_have_attribute("data-control", "false")
        page.mouse.move(120, 80)
        status.update(desktop_control=True)
        expect(dock).to_have_attribute("data-control", "true")
        if native:
            page.wait_for_function("pointer.length > 0")
            expected = page.locator(".rn-orb").evaluate("""el => {
              const box = el.getBoundingClientRect()
              return [box.x + box.width / 2, box.y + box.height / 2].map(n => Math.round(n * devicePixelRatio))
            }""")
            assert page.evaluate("pointer[0]") == {"active": True, "origin": expected, "reduced": True}
        else:
            expect(page.locator(".rn-follower")).to_be_visible()
        status.update(paused=True)
        if native:
            # A successful pause is followed by a fresh ownership read. Hold
            # that read to expose any accidental reuse of the previous frame.
            waiting = []
            pattern = "**/api/runs/run_test/status"
            hold = lambda route: waiting.append(route)
            page.route(pattern, hold)
            page.route("**/api/runs/run_test/pause", lambda route: route.fulfill(json={"ok": True}))
            with page.expect_request(pattern):
                page.get_by_role("button", name="暂停任务").click()
            page.wait_for_function("pointer.at(-1)?.active === false")
            page.wait_for_timeout(120)
            assert page.evaluate("pointer.map(p => p.active)") == [True, False]
            page.unroute(pattern, hold)
            waiting[-1].fulfill(json=status)
        expect(dock).to_have_attribute("data-control", "false")
        if native:
            page.wait_for_function("pointer.at(-1)?.active === false")
        else:
            expect(page.locator(".rn-follower")).to_be_hidden()
        status.update(paused=False)
        expect(dock).to_have_attribute("data-control", "true")
        status.update(status="completed")
        expect(dock).to_have_attribute("data-control", "false")
    finally:
        page.close()


def exercise(url, shots):
    from playwright.sync_api import sync_playwright, expect
    from runo_wake import exercise_wake
    from runo_dialog import exercise_dialog

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        exercise_dialog(browser, url, shots)
        page = browser.new_page(viewport={"width": 1280, "height": 860}, locale="zh-CN")
        page.set_default_timeout(4500)
        errors, requests, prompts = [], [], []
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.on("request", lambda req: requests.append(req.url))
        page.on("request", lambda req: prompts.append(req.post_data_json)
                if req.url.endswith("/architect") else None)
        page.add_init_script("""window.clips = []; window.commands = []; window.busy = false;
          window.spoken = []
          window.speechSynthesis.speak = speech => spoken.push(speech.text)
          window.SpeechRecognition = class {
            start() { this.onstart?.() }
            stop() {
              this.onresult({results: [[{transcript: '语音草稿'}]]})
              this.onend()
            }
            abort() {}
          };
          window.__TAURI__ = { core: { invoke: async (cmd, args) => {
            if (cmd !== 'clip') { window.commands.push([cmd, args]); return }
            if (window.busy) throw Error('Concurrent clipping requests')
            window.busy = true
            window.clips.push(args.rect)
            await new Promise(resolve => setTimeout(resolve, 32))
            window.busy = false
          } } }""")
        page.goto(url + "/?runo=1")
        dock = page.locator(".rn-dock")
        orb = page.locator(".rn-orb")
        field = page.get_by_label("指令", exact=True)
        panel = page.locator(".rn-panel")

        def click(label):
            container = page
            if label == "编辑" and dock.get_attribute("data-view") == "flows":
                container = panel.locator(".rn-row").filter(has_text="等待测试")
            if label == "查看":
                container = panel.locator(".rn-row").filter(has_text="示例数据")
            container.get_by_role("button", name=label, exact=True).first.click()

        def settle(level="panel"):
            page.wait_for_selector(f'.rn-dock[data-level="{level}"]:not([data-moving])')

        def shot(name):
            if shots:
                dock.screenshot(path=shots / (name + ".png"))

        def inside():
            frame = dock.bounding_box()
            for locator in (field, orb, page.locator(".rn-studio"), panel):
                box = locator.bounding_box() if locator.is_visible() else None
                if box:
                    for pos, size in [("x", "width"), ("y", "height")]:
                        assert frame[pos] - 1 <= box[pos] <= frame[pos]+frame[size]-box[size]+1, (frame, box)

        def expand_from_standby():
            settle("orb")
            expect(orb).to_have_accessible_name("展开输入框")
            orb.click()
            settle("input")

        expand_from_standby()
        assert not [r for r in requests if "/api/" in r or "StepInspector-" in r or "Editor-" in r], requests
        assert dock.bounding_box()["width"] == 484
        shot("input")
        field.click()
        settle()
        inside()
        initial = dock.bounding_box()
        assert initial["width"] == 484 and initial["height"] == 680
        expect(page.locator(".rn-tabs button")).to_have_text(["对话", "流程", "数据", "定时任务"])
        page.wait_for_timeout(700)
        shot("empty")
        expect(page.get_by_role("button", name="语音指令")).to_have_count(1)
        field.fill("语音草稿")
        click("切换模型")
        expect(page.locator(".rn-picker")).to_contain_text("默认模型")
        click("在工作台配置模型")
        click("设置")
        settle()
        page.get_by_role("switch", name="朗读文字对话").check()
        shot("settings")
        motion = page.get_by_role("combobox", name="窗口动效")
        expect(motion).to_have_value("system")
        motion.select_option("reduced")
        expect(page.locator(".rn-stage")).to_have_attribute("data-reduced", "true")
        motion.select_option("full")
        expect(page.locator(".rn-stage")).to_have_attribute("data-reduced", "false")
        motion.select_option("system")
        click("打开网页工作台")
        assert page.evaluate("commands") == [["open_studio", {"models": True}], ["open_studio", {"models": False}]]
        click("返回对话")
        expect(field).to_have_value("语音草稿")
        field.fill("你好")
        field.dispatch_event("keydown", {"key": "Enter", "isComposing": True})
        field.press("Shift+Enter")
        assert not prompts
        field.evaluate("""el => {
          for(let i=0; i<2; i++) el.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles:true}))
        }""")
        expect(panel).to_contain_text("直接生成")
        page.wait_for_function("spoken.length === 1")
        assert "直接生成" in page.evaluate("spoken[0]")
        click("设置")
        page.get_by_role("switch", name="朗读文字对话").uncheck()
        click("返回对话")
        field.fill("如何录制流程")
        field.press("Enter")
        expect(panel).to_contain_text("开始录制")
        assert len(page.evaluate("spoken")) == 1
        assert len(prompts) == 2 and prompts[1]["history"][0]["user"] == "你好"
        assert all(p["allow_mutations"] is False for p in prompts)
        field.fill("保留我的草稿")
        settle()
        page.wait_for_timeout(550)
        assert dock.bounding_box() == initial
        shot("chat")
        click("常用工具")
        page.wait_for_timeout(300)
        shot("tools")
        page.keyboard.press("Escape")
        click("新建对话")
        field.fill("临时草稿")
        page.reload()
        expand_from_standby()
        expect(field).to_have_value("临时草稿")
        field.click()
        settle()
        click("历史对话")
        assert dock.bounding_box() == initial
        click("打开")
        expect(field).to_have_value("保留我的草稿")
        expect(panel).to_contain_text("开始录制")
        logo = orb.element_handle()
        prompt = field.element_handle()
        click("流程")
        click("编辑")
        settle()
        expect(page.locator(".rn-node")).to_contain_text("等待")
        editor = dock.bounding_box()
        assert editor["width"] == 1180 and editor["height"] == initial["height"]
        inside()
        shot("editor")
        click("添加步骤")
        picker = page.get_by_role("dialog")
        expect(picker).to_be_visible()
        picker.locator("input").fill("wait")
        expect(picker).to_contain_text("等待")
        shot("picker")
        page.keyboard.press("Escape")
        expect(picker).not_to_be_visible()
        expect(page.locator(".rn-studio")).to_be_visible()
        assert len(page.context.pages) == 1
        assert logo.evaluate("el => el === document.querySelector('.rn-orb')")
        assert prompt.evaluate("el => el === document.querySelector('.rn-controls textarea')")
        page.locator(".rn-node").click()
        page.get_by_label("步骤名称").fill("短暂等待")
        settle()
        assert dock.bounding_box() == editor
        expect(page.locator(".rn-node")).to_be_visible()
        shot("inspector")
        page.once("dialog", lambda dialog: dialog.dismiss())
        click("返回流程")
        expect(page.locator(".rn-studio")).to_be_visible()
        click("保存")
        expect(panel).to_contain_text("等待测试")
        settle()
        click("编辑")
        expect(page.locator(".rn-node")).to_contain_text("短暂等待")
        page.keyboard.press("Escape")
        settle()
        click("运行等待测试")
        expect(panel).to_contain_text("静态预演")
        assert not [r for r in requests if r.endswith("/run")]
        click("确认运行")
        settle("task")
        expect(page.locator(".rn-task")).to_contain_text("运行中")
        assert dock.bounding_box()["width"] == 328 and dock.bounding_box()["height"] == 60
        shot("task")
        click("暂停任务")
        expect(page.locator(".rn-task")).to_contain_text("已暂停")
        page.reload()
        settle("task")
        expect(page.locator(".rn-task")).to_contain_text("已暂停")
        click("继续任务")
        expect(page.locator(".rn-task")).to_contain_text("运行中")
        assert len([r for r in requests if r.endswith("/run")]) == 1
        click("展开任务详情")
        settle()
        click("收回悬浮球")
        settle("orb")
        assert not [r for r in requests if r.endswith("/stop")]
        orb.click()
        settle("task")
        page.keyboard.press("Escape")
        expect(page.locator(".rn-task")).to_contain_text("已停止")
        click("查看运行结果")
        expect(page.locator(".rn-run")).to_contain_text("已停止")
        assert len([r for r in requests if r.endswith("/stop")]) == 1
        click("关闭运行结果")
        click("数据")
        click("查看")
        click("编辑")
        page.get_by_label("记录内容").fill("已更新")
        click("保存记录")
        expect(panel.locator("pre")).to_have_text("已更新")
        click("定时任务")
        click("暂停")
        expect(panel).to_contain_text("已暂停")
        page.get_by_label("执行时间").fill("14:37")
        click("保存时间")
        expect(panel).to_contain_text("37 14 * * 1-5")
        click("返回对话")
        expect(field).to_have_value("保留我的草稿")
        # A partial name still needs a choice. A unique name can be confirmed
        # in-place, with no navigation and no run before the user's click.
        click("新建对话")
        field.fill("运行等待")
        field.press("Enter")
        expect(panel.locator(".rn-reply")).to_contain_text("查看流程")
        expect(panel.locator(".rn-preview")).to_have_count(0)
        field.fill("运行短等待")
        field.press("Enter")
        expect(panel.locator(".rn-preview")).to_contain_text("静态预演")
        expect(dock).to_have_attribute("data-view", "chat")
        assert len([r for r in requests if r.endswith("/run")]) == 1
        settle()
        expect(panel.get_by_role("button", name="确认运行")).to_be_in_viewport()
        click("确认运行")
        settle("task")
        expect(page.locator(".rn-task")).to_contain_text("已完成")
        assert len([r for r in requests if r.endswith("/run")]) == 2
        page.wait_for_selector('.rn-dock[data-level="input"]:not([data-moving])', timeout=6500)
        field.click()
        settle()
        expect(panel.locator(".rn-preview")).to_have_count(0)

        def request_run(name, recover=False):
            field.fill("运行" + name)
            field.press("Enter")
            expect(panel.locator(".rn-preview")).to_contain_text("静态预演")
            if recover:
                page.get_by_role("checkbox", name="步骤出错时暂停，等我处理").check()
            click("确认运行")
            settle("task")

        request_run("选择确认")
        expect(page.locator(".rn-task")).to_contain_text("等待你确认")
        expect(page.get_by_role("button", name="继续任务")).to_have_count(0)
        click("展开任务详情")
        settle()
        expect(panel).to_contain_text("选择下一步")
        expect(page.get_by_role("button", name="确认提交")).to_be_disabled()
        click("完成")
        shot("approval")
        click("确认提交")
        expect(page.locator(".rn-run")).to_contain_text("已完成")
        click("关闭运行结果")
        request_run("恢复测试", recover=True)
        expect(page.locator(".rn-task")).to_contain_text("步骤出错")
        click("展开任务详情")
        settle()
        expect(panel).to_contain_text("重试这一步")
        shot("recovery")
        click("修改这一步")
        settle()
        expect(page.get_by_label("步骤名称")).to_have_value("需要调整等待时间")
        click("0.5 秒")
        click("保存")
        expect(panel).to_contain_text("重试这一步")
        assert not [r for r in requests if r.endswith("/retry-step")]
        click("重试这一步")
        expect(page.locator(".rn-run")).to_contain_text("已完成")
        assert len([r for r in requests if r.endswith("/run")]) == 4
        assert len([r for r in requests if r.endswith("/retry-step")]) == 1
        click("关闭运行结果")
        click("收回悬浮球")
        settle("orb")
        for x in (90, 1200):
            box = orb.bounding_box()
            page.mouse.move(box["x"]+24, box["y"]+24)
            page.mouse.down()
            page.mouse.move(x, 560, steps=8)
            page.mouse.up()
            page.wait_for_timeout(80)
            start = orb.bounding_box()["x"]
            assert abs(start + 24 - x) < 1
            orb.click()
            settle("input")
            assert abs(orb.bounding_box()["x"] - start - (424 if x == 90 else 0)) < 1
            click("展开当前对话")
            settle()
            click("流程")
            click("编辑")
            settle()
            inside()
            click("返回流程")
            settle()
            click("收回悬浮球")
            settle("orb")
            assert abs(orb.bounding_box()["x"] - start) < 1
        page.wait_for_timeout(150)
        count = page.evaluate("clips.length")
        assert page.evaluate("clips.at(-1)") == [1176, 536, 1224, 584, 48]
        page.wait_for_timeout(200)
        assert count == page.evaluate("clips.length"), "idle IPC"
        assert not page.evaluate("commands.some(([cmd]) => cmd === 'pointer')"), "no pointer for waits or approvals"
        orb.click(button="right")
        settle("input")
        expect(dock).to_have_attribute("data-live", "listening")
        page.keyboard.press("Escape")
        expect(dock).to_have_attribute("data-live", "idle")
        page.keyboard.press("Escape")
        settle("orb")
        # Interrupt the first expansion mid-frame, preserving the same control.
        orb.click()
        page.wait_for_function("document.querySelector('.rn-dock').clientWidth > 80")
        page.keyboard.press("Escape")
        settle("orb")
        assert abs(orb.bounding_box()["x"] - start) < 1
        page.emulate_media(reduced_motion="reduce")
        orb.click()
        field.click()
        for width, height in ((930, 720), (390, 740), (360, 590)):
            page.set_viewport_size({"width": width, "height": height})
            click("流程")
            click("编辑")
            expect(page.locator(".rn-node")).to_be_visible()
            inside()
            shot(f"editor-{width}")
            click("添加步骤")
            expect(picker).to_be_visible()
            picker.locator("input").focus()
            box, bounds = picker.bounding_box(), dock.bounding_box()
            for pos, size in [("x", "width"), ("y", "height")]:
                assert bounds[pos] <= box[pos] <= bounds[pos] + bounds[size] - box[size], (bounds, box)
            page.keyboard.press("Escape")
            expect(picker).not_to_be_visible()
            click("返回流程")
            assert not dock.get_attribute("data-moving")
        page.set_viewport_size({"width": 1280, "height": 860})
        settle()
        before = dock.bounding_box()
        corner = page.locator('[data-resize="se"]').bounding_box()
        x, y = corner["x"] + 8, corner["y"] + 8
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x - 56, y - 70, steps=7)
        page.mouse.up()
        page.wait_for_function("w => document.querySelector('.rn-dock').clientWidth === w", arg=before["width"] - 56)
        resized = dock.bounding_box()
        assert resized == {**before, "width": before["width"] - 56, "height": before["height"] - 70}
        click("数据")
        assert dock.bounding_box() == resized
        click("返回对话")
        # Restore a long transcript without mounting the whole history.
        page.add_init_script("""(() => {
          const key = 'runfold.runo.chats.v1'
          const history = JSON.parse(localStorage.getItem(key))
          const active = history.chats.find(c => c.id === history.current)
          active.draft = ''
          active.turns = Array.from({length: 150}, (_, i) => ({user: '问题'+i, assistant: '回复'+i}))
          localStorage.setItem(key, JSON.stringify(history))
        })()""")
        page.reload()
        expand_from_standby()
        field.click()
        expect(panel.locator(".rn-bubble")).to_have_count(30)
        assert dock.bounding_box() == resized
        click("对话菜单")
        click("恢复默认尺寸")
        assert dock.bounding_box()["width"] == 484 and dock.bounding_box()["height"] == 680
        expect(panel.get_by_text("回复149", exact=True)).to_be_in_viewport()
        click("显示更早消息")
        expect(panel.locator(".rn-bubble")).to_have_count(60)
        page.clock.install()
        click("收回输入框")
        field.focus()
        page.clock.fast_forward(13000)
        settle("input")
        field.fill("草稿")
        field.blur()
        page.clock.fast_forward(13000)
        settle("input")
        field.fill("")
        field.blur()
        page.clock.fast_forward(12100)
        settle("orb")
        expand_from_standby()
        click("展开当前对话")
        click("对话菜单")
        click("隐藏到托盘")
        assert page.evaluate("commands.at(-1)[0] === 'quit'")
        assert not errors, errors
        exercise_motion(browser, url, shots)
        exercise_wake(page)
        for native in (True, False):
            exercise_pointer(browser, url, native)
        browser.close()
        print("Runo browser regression passed")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--native", type=Path)
    parser.add_argument("--shots", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as sock:
        os.environ["AUTOFORGE_DATA_DIR"] = tmp
        from app.frontend import mount_frontend

        app = FastAPI()
        if not args.native:
            from app.api import approvals, pools, runs, schedules, workflows
            from app.database import db
            from app.models import DataPoolCreate, ScheduleCreate, WorkflowCreate, WorkflowSettings, WorkflowStep
            for router in (workflows, pools, runs, schedules, approvals):
                app.include_router(router.router)
            wf = db.create_workflow(WorkflowCreate(
                name="等待测试", steps=[WorkflowStep(name="等待", type="wait", params={"ms": 12000, "smart_wait": False})],
                settings=WorkflowSettings(show_hud=False, screenshot_on_error=False),
            ))
            db.create_workflow(WorkflowCreate(
                name="短等待", steps=[WorkflowStep(name="稍候", type="wait", params={"ms": 240, "smart_wait": False})],
                settings=WorkflowSettings(show_hud=False, screenshot_on_error=False),
            ))
            db.create_workflow(WorkflowCreate(
                name="选择确认", steps=[WorkflowStep(name="确认", type="human_approval", params={
                    "title": "选择下一步", "options": ["继续", "完成"], "approval_type": "choice",
                    "capture_mode": "none", "allow_takeover": False, "timeout_sec": 35,
                })], settings=WorkflowSettings(show_hud=False, screenshot_on_error=False),
            ))
            db.create_workflow(WorkflowCreate(
                name="恢复测试", steps=[WorkflowStep(name="需要调整等待时间", type="wait", params={"ms": "invalid"})],
                settings=WorkflowSettings(show_hud=False, screenshot_on_error=False),
            ))
            db.create_pool(DataPoolCreate(name="示例数据", initial_items=["示例记录"]))
            db.create_schedule(ScheduleCreate(workflow_id=wf.id, name="工作日", cron_expr="0 9 * * 1-5"))
        mount_frontend(app, ROOT / "frontend/dist", frozen=True)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="off"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(300):
                if server.started:
                    break
                time.sleep(.05)
            assert server.started
            if args.native:
                subprocess.run([args.native, "--smoke-test"], check=True, timeout=26,
                               env={**os.environ, "AUTOFORGE_PORT": str(port)})
                print("Runo native smoke passed")
            else:
                exercise(f"http://127.0.0.1:{port}", args.shots)
        finally:
            server.should_exit = True
            thread.join(4)
            if not args.native:
                runs.runner.stop_all()
                db.close_pooled_connections()


if __name__ == "__main__":
    main()
