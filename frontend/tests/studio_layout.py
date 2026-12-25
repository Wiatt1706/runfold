"""Run after building frontend with the backend Python environment and Chrome installed."""
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright


DIST = Path(__file__).resolve().parents[1] / "dist"
# Resolve the installed peer from @monaco-editor/react for both pnpm and flat node_modules.
MONACO = (DIST.parent / "node_modules/@monaco-editor/react").resolve().parents[1] / "monaco-editor/min/vs"


def check_chat(page, click, preview):
    composer = page.get_by_role("textbox", name="描述流程")
    assert page.get_by_role("button", name="语音输入").count() == 1
    assert not page.get_by_role("button", name="语音直发").count()
    assert not page.get_by_role("button", name="实时语音").count()
    page.reload()
    click("历史对话")
    history = page.locator(".rf-history")
    history.get_by_role("searchbox").fill("12 条订单")
    assert history.locator(".rf-open-chat").count() == 1
    click("重命名")
    page.get_by_label("对话标题").fill("每日订单汇总")
    click("保存标题")
    preview("chat-history")
    history.locator(".rf-open-chat").click()
    page.locator(".rf-markdown table").wait_for()
    assert page.locator(".exchange").count() == 2
    assert not page.locator(".match, .plan").count()
    page.locator(".exchange").last.hover()
    page.get_by_role("button", name="重新编辑问题").last.click()
    assert composer.input_value() == "展示同步结果"
    composer.fill("继续")
    with page.expect_request("**/api/workflows/architect") as followup:
        composer.press("Enter")
    turns = followup.value.post_data_json["history"]
    assert len(turns) == 2 and turns[1]["user"] == "展示同步结果"
    page.locator(".exchange").nth(2).locator(".rf-markdown").wait_for()
    click("新对话")
    page.emulate_media(reduced_motion="no-preference")
    # Give the real fetch reader a controllable NDJSON source, including a long pause
    # between tool rounds. No timers, real microphones or model accounts required.
    page.evaluate(r"""() => {
        const fetch = window.fetch
        window.fetch = (url, init) => {
            if (!url.endsWith('/api/workflows/architect')) return fetch(url, init)
            window.submitted = JSON.parse(init.body)
            return Promise.resolve(new Response(new ReadableStream({start(controller) {
                window.emit = event => controller.enqueue(new TextEncoder().encode(JSON.stringify(event) + '\n'))
                init.signal.addEventListener('abort', () => controller.error(init.signal.reason))
            }}), {headers: {'content-type': 'application/x-ndjson'}}))
        }
    }""")
    composer.fill("测试流式回复")
    composer.press("Enter")
    page.get_by_role("button", name="取消", exact=True).wait_for()
    assert page.evaluate("window.submitted.history") == []
    def emit(event):
        page.evaluate("event => window.emit(event)", event)

    emit({"type": "delta", "text": "核对中"})
    page.get_by_text("核对中", exact=True).wait_for()
    emit({"type": "tool", "name": "list_tables"})
    page.get_by_text("读取数据池列表", exact=True).wait_for()
    emit({"type": "reset"})
    page.get_by_text("正在回复…", exact=True).wait_for()
    assert page.get_by_text("核对中", exact=True).is_visible()
    answer = "## 同步进度\n\n" + "\n\n".join(f"第 {n} 批订单已核对" for n in range(40))
    emit({"type": "delta", "text": answer})
    page.get_by_text("第 39 批订单已核对", exact=True).wait_for()
    page.wait_for_function("""() => {
        const el = document.querySelector('.thread')
        return el.scrollHeight > el.clientHeight && el.scrollHeight - el.clientHeight - el.scrollTop < 2
    }""")
    panel = page.locator(".thread")
    panel.evaluate("el => el.scrollTop = 50")
    page.get_by_role("button", name="回到最新").wait_for()
    page.evaluate("window.firstHeading = document.querySelector('.rf-markdown h3')")
    emit({"type": "delta", "text": "\n\n**全部完成**"})
    page.get_by_text("全部完成", exact=True).wait_for()
    emit({"type": "result", "result": dict(reply=answer + "\n\n**全部完成**", workflow=None,
          artifacts=dict(created_tables=[], updated_tables=[], created_schedules=[], created_workflows=[], planned_schedules=[]))})
    page.get_by_role("button", name="复制回复", exact=True).wait_for()
    assert page.evaluate("window.firstHeading === document.querySelector('.rf-markdown h3')")
    assert panel.evaluate("el => el.scrollTop") == 50
    click("回到最新")
    assert panel.evaluate("el => el.scrollHeight - el.clientHeight - el.scrollTop < 2")
    composer.fill("中途取消")
    composer.press("Enter")
    click("取消")
    page.wait_for_function("document.querySelector('.composer textarea').value === '中途取消'")
    assert page.locator(".exchange").count() == 1
    click("历史对话")
    click("删除对话")
    click("确认删除")
    page.emulate_media(reduced_motion="reduce")
    page.reload()
    click("历史对话")
    assert history.locator(".rf-open-chat").count() == 1
    assert "每日订单汇总" in history.inner_text()
    click("关闭历史对话")
    page.evaluate("""() => {
        window.SpeechRecognition = class {
            start() {}
            stop() {
                this.onresult({results: [[{transcript: '补充说明'}]]})
                this.onend()
            }
            abort() {}
        }
        const write = Storage.prototype.setItem
        Storage.prototype.setItem = function(key, value) {
            if (key.startsWith('runfold.chat.')) throw new DOMException('Full', 'QuotaExceededError')
            write.call(this, key, value)
        }
    }""")
    composer.fill("开始")
    click("语音输入")
    composer.fill("编辑中")
    click("停止录音")
    assert composer.input_value() == "编辑中 补充说明"
    assert not page.locator(".exchange").count()
    composer.press("Enter")
    page.get_by_text("Welcome to Runfold").wait_for()
    page.locator(".chat-warning").wait_for()
    page.reload()
    composer.wait_for()


def check_step_canvas(page, workflows, common, click, preview):
    def step(id, name, kind, params, **other):
        return dict(common, id=id, name=name, type=kind, params=params, **other)

    steps = [
        step("start", "打开订单后台", "web_goto", {"url": "https://orders.example.com"}),
        step("batch", "遍历待处理订单", "loop", {"loop_mode": "data_pool", "pool_name": "本周订单",
             "item_var": "order"}, children=[
            step("lookup", "查询订单号", "text_input", {"text": "{{order.id}}", "press_enter": True}),
            step("check", "核对付款状态", "condition_if",
                 {"cond_type": "var_check", "var_name": "status", "op": "equals", "target": "已付款"},
                 breakpoint=True, children=[
                     step("group", "填写发货信息", "step_group", {}, children=[
                         step("ship", "写入物流单号", "text_input", {"text": "{{order.tracking}}"}),
                         step("submit", "确认发货", "key_press", {"key": "enter"}),
                     ]),
                 ], else_children=[step("skip", "等待状态更新", "wait", {"ms": 1200, "smart_wait": False})]),
        ]),
        step("export", "导出对账单", "call_workflow", {"workflow_id": "sub"}),
    ]
    workflows[0].update(name="订单发货与对账", steps=steps)
    workflows.append(dict(workflows[0], id="sub", name="对账单导出", steps=[
        step("subgroup", "导出报表", "step_group", {}, children=[]),
    ]))
    page.set_viewport_size({"width": 1440, "height": 960})
    page.reload()
    click("流程工坊")
    canvas = page.locator(".af-flow-list")
    canvas.wait_for()

    def row(id):
        return canvas.locator(f'[data-step-id="{id}"]')

    def rails(expected):
        geometry = canvas.evaluate("""host => {
            const rows = [...host.children].filter(el => !el.matches('.af-branch-guide, .af-branch-path'))
            const stack = [], spans = []
            for (const row of rows) {
                const rect = row.getBoundingClientRect()
                if (row.matches('.af-branch-header')) {
                    const toggle = row.querySelector('.af-branch-fold') ||
                        row.previousElementSibling.querySelector('.af-rail-toggle')
                    const button = toggle.getBoundingClientRect()
                    const span = {start: rect.top, x: button.left + button.width / 2, links: []}
                    spans.push(span)
                    stack.push(span)
                } else if (row.matches('.af-branch-footer')) {
                    const span = stack.pop()
                    span.end = rect
                } else if (stack.length) {
                    const link = row.querySelector('.af-branch-elbow').getBoundingClientRect()
                    stack.at(-1).links.push(link)
                }
            }
            const gutter = host.querySelector('.af-line').getBoundingClientRect()
            return [...host.querySelectorAll('.af-branch-guide')].map((guide, index) => {
                const {start, end, x, links} = spans[index]
                const {left, top, bottom} = guide.getBoundingClientRect()
                return left > gutter.right && Math.abs(left - x) < 1 && Math.abs(top - start) < 1
                    && bottom <= end.bottom + 1 && getComputedStyle(guide).pointerEvents === 'none'
                    && links.every(link => Math.abs(link.left - left) < 1 && link.top <= bottom + 1)
            })
        }""")
        assert len(geometry) == expected and all(geometry), geometry

    rails(4)
    preview("editor-branches")
    guides = canvas.locator(".af-branch-guide")
    colors = guides.evaluate_all("els => els.map(el => getComputedStyle(el).borderLeftColor)")
    assert colors[1] != colors[3]
    bp = row("check").locator(".af-line")
    assert bp.inner_text() == "" and bp.locator(".af-breakpoint").is_visible()
    bp.hover()
    assert not row("check").locator(".af-step-dock").count()
    assert row("check").locator(".af-breakpoint-highlight").is_visible()
    assert row("lookup").locator(".af-line").inner_text() == "3"
    assert row("group").locator(".af-line").inner_text() == "5"
    row("ship").locator(".af-step-body").click()
    assert canvas.locator('.af-branch-guide[data-current=true]').count() == 3
    assert row("ship").locator('.af-branch-elbow[data-current=true]').count() == 1
    assert not row("submit").locator('.af-branch-elbow[data-current=true]').count()
    assert not row("lookup").locator('.af-branch-elbow[data-current=true]').count()
    page.keyboard.press("ArrowLeft")
    row("group").locator(".af-line.is-selected").wait_for()
    page.keyboard.press("ArrowLeft")
    assert not row("ship").count()
    page.keyboard.press("ArrowRight")
    page.keyboard.press("ArrowRight")
    row("ship").locator(".af-line.is-selected").wait_for()
    canvas.get_by_role("button", name="满足条件", exact=True).click()
    assert row("check").locator(".af-line.is-selected").count() == 1
    assert row("check").locator(".af-breakpoint-highlight").is_visible()
    page.keyboard.press("Escape")
    page.mouse.move(0, 0)
    rails(4)
    params = canvas.locator(".af-step-chips").evaluate_all("nodes => nodes.map(n => n.getBoundingClientRect().left)")
    assert len(params) >= 4 and max(params) - min(params) < 1, params
    page.set_viewport_size({"width": 390, "height": 760})
    rails(4)
    preview("editor-branches-narrow")
    assert canvas.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    page.set_viewport_size({"width": 1440, "height": 960})
    row("export").locator("[data-rail-cell] button").click()
    rails(6)
    assert guides.evaluate_all("els => els.filter(el => getComputedStyle(el).borderLeftStyle === 'dashed').length") == 2
    preview("editor-component")
    row("batch").locator("[data-rail-cell] button").click()
    rails(2)
    row("batch").locator("[data-rail-cell] button").click()
    row("export").locator("[data-rail-cell] button").click()
    rails(4)
    assert bp.get_attribute("aria-pressed") == "true"
    # A single arm can be hidden without changing numbers or hiding the alternative.
    row("ship").locator(".af-line").click()
    click("折叠「满足条件」")
    assert not row("group").count() and row("skip").locator(".af-line").inner_text() == "8"
    rails(3)
    search = page.get_by_placeholder("筛选步骤 / 变量...")
    search.fill("写入物流单号")
    row("ship").wait_for()
    search.fill("")
    assert not row("ship").count()
    canvas.locator(".af-hidden-breakpoints").click()
    row("ship").locator(".af-line.is-selected").wait_for()
    page.keyboard.press("Escape")
    row("batch").locator("[data-rail-cell] button").click()
    assert row("batch").locator(".af-hidden-breakpoints").inner_text() == "2"
    row("batch").locator(".af-hidden-breakpoints").click()
    row("check").locator(".af-line.is-selected").wait_for()
    page.keyboard.press("Escape")
    row("ship").locator(".af-line").click()
    rail = canvas.get_by_role("button", name="返回「遍历待处理订单」 · 逐条执行")
    rail.hover()
    rail.locator(".af-branch-hint").wait_for()
    rail.click()
    row("batch").locator(".af-line.is-selected").wait_for()
    page.keyboard.press("Escape")
    click("折叠「否则」")
    assert not row("skip").count() and row("group").is_visible()
    click("展开「否则」")
    rails(4)
    wait_line = row("skip").locator(".af-line")
    before = wait_line.bounding_box()
    wait_line.click()
    assert wait_line.bounding_box() == before
    assert row("skip").locator(".af-breakpoint-highlight").is_visible()
    page.keyboard.press("F9")
    assert wait_line.inner_text() == "8" and not row("skip").locator(".af-breakpoint-highlight").count()
    click("多选")
    rails(4)

    def at(id, x=10):
        rect = row(id).bounding_box()
        return rect["x"] + x, rect["y"] + rect["height"] / 2

    def selected():
        return canvas.locator("[data-packed]").evaluate_all("rows => rows.map(row => row.dataset.stepId)")

    bp.click()
    assert selected() == ["check"], selected()
    page.keyboard.press("F9")
    page.mouse.move(*at("check"))
    page.mouse.down()
    page.mouse.move(*at("submit", 300), steps=6)
    page.locator(".af-marquee").wait_for()
    preview("editor-marquee")
    page.mouse.up()
    assert selected() == ["check", "group", "ship", "submit"], selected()
    page.mouse.move(*at("skip"))
    page.mouse.down()
    page.mouse.move(*at("lookup", 30), steps=6)
    page.mouse.up()
    assert selected() == ["lookup", "check", "group", "ship", "submit", "skip"], selected()
    preview("editor-selected")
    page.mouse.move(*at("start", 200))
    page.mouse.down()
    page.mouse.move(*at("check"), steps=6)
    page.keyboard.press("Escape")
    page.mouse.up()
    assert len(selected()) == 6
    page.keyboard.down("Shift")
    page.mouse.move(*at("start", 150))
    page.mouse.down()
    page.mouse.move(*at("batch"), steps=4)
    page.mouse.up()
    page.keyboard.up("Shift")
    assert len(selected()) == 8
    click("清空")
    page.set_viewport_size({"width": 840, "height": 430})
    scroll = page.locator(".af-selecting")
    scroll.evaluate("el => el.scrollTop = 0")
    viewport = scroll.bounding_box()
    page.mouse.move(*at("start"))
    page.mouse.down()
    page.mouse.move(viewport["x"] + 70, viewport["y"] + viewport["height"] - 6, steps=5)
    page.wait_for_function("""() => {
        const el = document.querySelector('.af-selecting')
        return el.scrollTop > 0 && el.scrollTop + el.clientHeight >= el.scrollHeight - 1
    }""")
    page.mouse.up()
    assert len(selected()) == 9, selected()
    page.set_viewport_size({"width": 1440, "height": 960})
    click("退出")
    assert bp.get_attribute("aria-pressed") == "true"
    bp.click()
    assert bp.get_attribute("aria-pressed") == "false"
    assert bp.inner_text() == "4" and not row("check").locator(".af-breakpoint-highlight").count()
    bp.click()
    assert bp.get_attribute("aria-pressed") == "true"
    click("多选")
    page.mouse.move(*at("ship"))
    page.mouse.down()
    page.mouse.move(*at("submit", 70), steps=4)
    page.mouse.up()
    assert selected() == ["ship", "submit"]
    page.mouse.move(*at("ship", 180))
    page.mouse.down()
    end = canvas.locator("[data-drop-end]").bounding_box()
    page.mouse.move(end["x"] + 180, end["y"] + 12, steps=10)
    page.mouse.up()
    order = canvas.locator("[data-step-id]").evaluate_all("rows => rows.map(r => r.dataset.stepId)")
    assert order[-2:] == ["ship", "submit"] and len(order) == 9, order
    assert row("ship").get_attribute("data-drop-parent") == ""
    rails(4)
    click("退出")
    row("group").get_by_role("button", name="折叠嵌套步骤").wait_for()
    canvas.get_by_role("button", name="向「填写发货信息」添加步骤").wait_for()

    # Parent-level insertion uses this group's own list, including after its last child moved away.
    for count in (1, 2):
        canvas.get_by_role("button", name="向「填写发货信息」添加步骤").click()
        page.get_by_role("dialog").get_by_role("button", name="等待 / 智能等待", exact=True).click()
        assert canvas.locator('[data-step-id][data-drop-parent="group"]').count() == count
        page.keyboard.press("Escape")

    # An empty alternative uses the existing footer as a drop target, without moving the other rows.
    def drag_to(id, target):
        page.mouse.move(*at(id, 120))
        page.mouse.down()
        page.mouse.move(target["x"] + 120, target["y"] + target["height"] / 2, steps=10)
        page.mouse.up()

    drag_to("skip", canvas.locator("[data-drop-end]").bounding_box())
    assert row("skip").get_attribute("data-drop-parent") == ""
    footer = canvas.get_by_role("button", name="添加否则分支").bounding_box()
    drag_to("skip", footer)
    assert row("skip").get_attribute("data-drop-parent") == "check"
    assert row("skip").get_attribute("data-drop-branch") == "else_children"
    rails(4)


def check():
    assert (DIST / "index.html").is_file(), "Build frontend before running this test"
    errors = []
    config = dict(emergency_stop_hotkey="F12", default_cdp_url="http://127.0.0.1:9222",
                  ai_base_url="", ai_model="", ai_vision_model="", ai_api_key="••••1234",
                  device_id="pc_example", cloud_relay_url="wss://relay.invalid/ws/device",
                  cloud_relay_secret="••••••••")
    relay = dict(running=True, connected=False, official_available=True, device_id="pc_example",
                 relay_url="wss://relay.invalid/ws/device", device_token_mismatch=True, error="设备令牌不匹配")
    run = dict(id="test", workflow_name="示例运行", status="completed", logs=[], variables={})
    workflows = []
    active_runs = []
    recorder = dict(recording=False)
    share = {"paired":False, "busy":False, "binding":"", "pairing":False, "turn":False, "hotkey":"f12"}
    network = {"mobile_url":"http://pc.invalid/mobile?pin=123456", "device_name":"Studio-PC",
               "pin_enabled":True,"mobile_pin":"123456","access_mode":"lan","lan_url":"http://pc.invalid/mobile?pin=123456"}

    def route(request_route):
        request = request_route.request
        url = urlsplit(request.url)
        if url.hostname == "cdn.jsdelivr.net" and url.path.startswith("/npm/monaco-editor@") and "/min/vs/" in url.path:
            file = (MONACO / url.path.split("/min/vs/", 1)[1]).resolve()
            if file.is_relative_to(MONACO.resolve()) and file.is_file():
                return request_route.fulfill(path=file, headers={"access-control-allow-origin": "*"})
        if url.hostname != "studio.invalid":
            return request_route.abort()
        if url.path.startswith("/api/"):
            if url.path.startswith("/api/tools/recorder/"):
                action = url.path.rsplit("/", 1)[1]
                if action == "start":
                    data = request.post_data_json
                    recorder.update(recording=True, paused=False, save_failed=False, step_count=0, recent_steps=[],
                                    target_workflow_id=data["target_workflow_id"], insert_after_step_id=data["insert_after_step_id"])
                elif action in ("pause", "resume"):
                    recorder.update(paused=action == "pause")
                elif action == "undo":
                    recorder.update(step_count=0, recent_steps=[])
                elif action == "stop":
                    recorder.update(recording=False)
                    return request_route.fulfill(json=dict(workflow=workflows[0], step_count=0))
                return request_route.fulfill(json=recorder)
            if url.path == "/api/workflows/demo" and request.method == "PUT":
                workflows[0].update(request.post_data_json)
                return request_route.fulfill(json=workflows[0])
            if url.path == "/api/vault/config" and request.method == "PUT":
                config.update(request.post_data_json)
            if url.path == "/api/remote/local" and request.method == "POST":
                data = request.post_data_json
                share.update(data)
                if data["action"] == "permissions":
                    share["pair_defaults"] = {key: data[key] for key in ("direct", "keyboard", "shortcuts", "clipboard")}
                if data["action"] == "approve_pair":
                    assert data["pending_id"] == "demo"
                    share.update(pending_pairs=[], paired=True, devices=[
                        dict(binding="example-device", label="测试手机", online=False)])
                elif data["action"] == "revoke_device":
                    assert data["binding"] == "example-device"
                    share.update(devices=[], paired=False)
            fixtures = {
                "/api/remote/local": share,
                "/api/workflows": workflows,
                "/api/workflows/render-code": {"code": ""},
                "/api/tools/mobile-info": network,
                "/api/tools/relay/status": relay,
                "/api/workflows/plan": {"reply": "Welcome to Runfold"},
                "/api/workflows/architect": {"reply":"Welcome to Runfold","workflow":None,
                    "artifacts":{"created_tables":[],"updated_tables":[],"created_workflows":[],"created_schedules":[],"planned_schedules":[]}},
                "/api/vault/config": config,
                "/api/tools/env-check": {"checks": []},
                "/api/runs": [run], "/api/runs/test": run,
                "/api/runs/stats": {"active_runs": active_runs}, "/api/health": {},
            }
            if url.path == "/api/workflows/from-trace" and request.method == "POST":
                body = request.post_data_json
                created = dict(
                    id="wf_trace_1", name=body["name"], description=body.get("description", ""),
                    steps=body.get("steps", []), script_code=body.get("script_code", ""),
                    variables=body.get("variables", {}), category="自定义", tags=[], mode="steps",
                    settings={"default_delay_ms": 120}, last_run_status=None,
                )
                return request_route.fulfill(json={
                    "workflow": created,
                    "version": {"id": "ver_1", "version_number": 1},
                    "schedule": {"id": "sch_1", "cron_expr": "0 9 * * *"} if body.get("schedule_preset") == "daily_9" else None,
                    "zero_ai": True,
                    "deterministic_steps": 2,
                })
            if url.path == "/api/workflows/architect" and request.post_data_json["prompt"] == "查一下订单 ORD-991":
                result = dict(
                    fixtures[url.path],
                    reply="已帮你在网页查好订单 ORD-991。",
                    execution=dict(
                        success=True, summary="已查好", steps_used=2, tokens_used=320,
                        cache_hit=False, needs_review=False, structure_only_steps=2,
                        vision_frames_used=0, timings={}, action_trace=[], data={},
                    ),
                    persist_suggestion=dict(
                        name="每日查询订单",
                        description="已自动转为 2 步确定性任务（后续 0 费用复跑）",
                        trace_id="exec_demo_1",
                        deterministic_steps=2,
                        zero_ai=True,
                        inputs=[dict(name="order_no", label="订单号", default="ORD-991")],
                        variables=dict(order_no="ORD-991"),
                        summary_steps=["填写「订单号」并回车", "点击「查询」"],
                        steps=[],
                        script_code="ctx.web.goto('https://orders.example.com')",
                    ),
                )
                events = [dict(type="delta", text=result["reply"]), dict(type="result", result=result)]
                return request_route.fulfill(content_type="application/x-ndjson",
                                             body="\n".join(json.dumps(event) for event in events))
            if url.path == "/api/workflows/architect" and request.post_data_json["prompt"] == "展示同步结果":
                assert request.post_data_json["stream"]
                reply = ("## 同步结果\n\n已写入 **12 条订单**。\n\n"
                         "| 来源 | 记录数 |\n| --- | ---: |\n| 上海 | 12 |\n\n"
                         "```python\nprint('已同步')\n```\n\n[不可信链接](javascript:alert)\n\n"
                         "<img src='https://invalid.example' onerror='throw 1'>")
                result = dict(fixtures[url.path], reply=reply)
                events = [dict(type="delta", text=reply), dict(type="result", result=result)]
                return request_route.fulfill(content_type="application/x-ndjson",
                                             body="\n".join(json.dumps(event) for event in events))
            return request_route.fulfill(json=fixtures.get(url.path, []))
        file = (DIST / (url.path.lstrip("/") or "index.html")).resolve()
        if file.is_relative_to(DIST) and file.is_file():
            return request_route.fulfill(path=file)
        return request_route.abort()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(locale="zh-CN", viewport={"width": 1280, "height": 800}, reduced_motion="reduce")
        page.set_default_timeout(4000)
        page.route("**/*", route)
        sockets = []
        page.route_web_socket("**/ws/events*", lambda ws: sockets.append(ws))
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto("http://studio.invalid/")

        def click(label):
            page.get_by_role("button", name=label, exact=True).first.click()

        def preview(name):
            if os.getenv("RUNFOLD_TEST_PREVIEW"):
                page.screenshot(path=str(Path(os.environ["RUNFOLD_TEST_PREVIEW"])/(name+".png")))
        composer=page.get_by_role("textbox", name="描述流程")
        send=page.get_by_role("button",name="发送",exact=True)
        page.get_by_text("还没有已保存的任务", exact=True).wait_for()
        page.get_by_role("button", name="演示录制", exact=True).wait_for()
        for width in (320, 390, 768, 1280):
            page.set_viewport_size({"width":width,"height":800})
            assert page.locator(".home-surface, .composer, .voice-tools").evaluate_all(
                "els => els.every(el => el.scrollWidth <= el.clientWidth + 1)"
            ), width
            page.get_by_role("button", name="模型设置", exact=True).click(trial=True)
            if width == 390:
                preview("studio-home-narrow")
        preview("studio-home")
        assert send.is_disabled()
        composer.fill("每天上午九点，把昨天的订单汇总成表格")
        assert send.is_enabled() and send.locator(".rf-fold-glyph").is_visible()
        if os.getenv("RUNFOLD_TEST_PREVIEW"):
            page.wait_for_timeout(250)
            preview("studio-send")
        with page.expect_request("**/api/workflows/architect") as submitted:
            send.click()
        assert submitted.value.post_data_json["prompt"]=="每天上午九点，把昨天的订单汇总成表格"
        page.get_by_text("Welcome to Runfold").wait_for()
        composer.fill("展示同步结果")
        send.click()
        rendered = page.locator(".rf-markdown").filter(has_text="同步结果")
        rendered.locator("h3").wait_for()
        assert rendered.locator("strong").inner_text() == "12 条订单"
        assert rendered.locator("table tbody tr").count() == 1
        assert rendered.locator("pre code").inner_text() == "print('已同步')"
        assert not rendered.locator("a, img, script").count()
        preview("chat-reply")
        click("新对话")
        assert send.is_disabled()
        check_chat(page, click, preview)
        composer.fill("查一下订单 ORD-991")
        send.click()
        page.get_by_text("可 0 费用自动复跑", exact=True).wait_for()
        page.get_by_text("填写「订单号」并回车", exact=True).wait_for()
        click("每天 09:00")
        with page.expect_request("**/api/workflows/from-trace") as saved_req:
            click("一键存为自动任务")
        assert saved_req.value.post_data_json["trace_id"] == "exec_demo_1"
        assert saved_req.value.post_data_json["schedule_preset"] == "daily_9"
        assert saved_req.value.post_data_json["variables"]["order_no"] == "ORD-991"
        page.get_by_text("已存为自动任务「每日查询订单」", exact=True).wait_for()
        page.get_by_role("button", name="立即再跑一次", exact=True).wait_for()
        click("新对话")
        click("收起导航")
        if os.getenv("RUNFOLD_TEST_PREVIEW"):
            page.set_viewport_size({"width":1280,"height":720})
            preview("studio-sample")
            page.set_viewport_size({"width":1280,"height":800})
        click("远程互联")
        page.locator(".rp-qr title").wait_for(state="attached")
        preview("desktop-pair")
        assert "123456" not in page.get_by_role("dialog").inner_text()
        click("查看口令")
        page.get_by_text("123456", exact=True).wait_for()
        click("隐藏口令")
        assert not page.get_by_role("switch").count()
        page.locator(".rp-rights summary").click()
        assert page.get_by_role("switch",name="主动控制").get_attribute("aria-checked")=="true"
        assert page.get_by_role("switch",name="键盘输入").get_attribute("aria-checked")=="true"
        clipboard=page.get_by_role("switch",name="剪贴板与文件互传")
        assert clipboard.get_attribute("aria-checked")=="true"
        clipboard.click()
        page.locator('.rp-permission[aria-checked="false"]').wait_for()
        assert not share["pair_defaults"]["clipboard"]
        page.locator(".rp-rights summary").click()
        # Fixed QR links must remain usable after a network change and never carry credentials.
        click("网络详情")
        link = page.get_by_label("配对链接", exact=True)
        local = urlsplit(link.input_value())
        assert local.hostname == "pc.invalid" and local.query == "name=Studio-PC" and not local.fragment
        click("云中继（4G/5G/异地）")
        page.locator(".rp-wait").wait_for()
        assert not page.get_by_role("button", name="复制固定连接").count()
        assert page.get_by_role("link",name="下载 Runfold 安卓版").get_attribute("href")=="https://runfold.top/#download"
        network.update(relay=dict(connected=False, running=True, error="暂时不可用"))
        page.locator(".rp-diagnostic").wait_for()
        page.get_by_text("云中继未连接", exact=True).wait_for()
        preview("desktop-limited")
        network.update(relay=dict(connected=True, running=True), access_mode="relay",
                       mobile_url="https://relay.invalid/mobile?pin=123456#desktop=sample")
        page.locator(".rp-qr title").wait_for(state="attached")
        remote = urlsplit(link.input_value())
        assert remote.hostname == "relay.invalid" and remote.query == "name=Studio-PC" and not remote.fragment
        preview("desktop-online")
        click("同一 Wi-Fi 直连")
        assert urlsplit(link.input_value()) == local
        click("网络详情")
        click("卡密升级 Pro")
        assert page.get_by_role("button", name="立即激活").is_disabled()
        page.get_by_label("卡密", exact=True).fill("RF-PRO-TEST")
        assert page.get_by_role("button", name="立即激活").is_enabled()
        page.locator(".rp-license-row button").click()
        for width,height in [(860,600),(390,720),(1280,800)]:
            page.set_viewport_size({"width":width,"height":height})
            assert page.locator(".rp-scroll").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
            if width==1280:
                assert page.locator(".rp-scroll").evaluate("e=>e.scrollHeight<=e.clientHeight+1")
        share.update(pending_pairs=[dict(pending_id="demo", label="测试手机", verify_code="3862")])
        page.get_by_text("3862", exact=True).wait_for()
        preview("desktop-code")
        click("同意连接")
        page.locator(".rp-device-row").wait_for()
        assert share["direct"] and share["keyboard"] and share["shortcuts"]
        assert not share["clipboard"]
        assert not page.get_by_text("授权时长").count()
        page.locator(".rp-device-del").click()
        page.locator(".rp-device-row").wait_for(state="detached")
        assert not share["paired"]
        page.keyboard.press("Escape")
        page.reload()
        click("展开导航")
        click("系统设置")
        hotkey = page.locator(".settings-pane input").first
        hotkey.fill("F11")
        click("AI 模型")
        click("关闭设置")
        click("继续编辑")
        click("常规与执行")
        assert hotkey.input_value() == "F11"
        click("远程与通知")
        page.get_by_text("设备令牌不匹配", exact=True).wait_for()
        click("按新设备注册")
        page.get_by_text("保存后将按新设备注册", exact=True).wait_for()
        click("保留原设备码")
        click("清空中继配置")
        assert page.get_by_label("中继地址", exact=True).input_value() == ""
        assert page.get_by_label("中继密钥", exact=True).input_value() == ""
        click("AI 模型")
        page.get_by_placeholder("sk-...").fill("")
        click("保存更改")
        click("关闭设置")
        assert config["emergency_stop_hotkey"] == "F11"
        assert config["device_id"] == "pc_example"
        assert config["cloud_relay_url"] == config["cloud_relay_secret"] == config["ai_api_key"] == ""

        page.set_viewport_size({"width": 830, "height": 640})
        click("展开导航")
        click("更多工具")
        click("中控画布")
        page.locator("header h1").get_by_text("中控画布").first.wait_for()
        page.keyboard.press("Control+k")
        page.get_by_placeholder("搜索页面、流程、设置或指令").fill("数据池")
        page.keyboard.press("Enter")
        page.get_by_text("新建数据池", exact=True).wait_for()

        page.set_viewport_size({"width": 390, "height": 780})
        click("展开导航")
        click("运行记录")
        page.get_by_text("示例运行", exact=True).first.click()
        page.get_by_text("运行时变量快照", exact=True).wait_for()
        click("← 返回运行记录")
        page.keyboard.press("Control+,")
        picker = page.get_by_role("combobox", name="设置分区")
        for section in ("general", "ai", "network", "vault", "updates"):
            picker.select_option(section)
            assert page.locator(".settings-pane").evaluate("el => el.scrollWidth <= el.clientWidth + 1"), section
            if section == "network":
                assert page.get_by_label("中继地址", exact=True).input_value() == ""
                assert page.get_by_label("中继密钥", exact=True).input_value() == ""
            if section == "ai":
                assert page.get_by_placeholder("sk-...").input_value() == ""
        page.keyboard.press("Escape")
        page.get_by_role("dialog").wait_for(state="hidden")
        page.set_viewport_size({"width": 1280, "height": 800})
        common = dict(enabled=True, delay_before_ms=0, retry_count=0, on_error="fail",
                      comment="", children=[], else_children=[])
        wait = dict(common, id="pause", type="wait", name="等待", params=dict(smart_wait=False, ms=1200))
        key = dict(common, id="next", type="key_press", name="确认", params=dict(key="enter"))
        loop = dict(common, id="cards", type="loop_list", name="订单列表", children=[wait, key],
                    params=dict(source_mode="uia_items", after_click_mode="smart"))
        workflows.append(dict(id="demo", name="加载测试", steps=[loop], last_run_status="failed", settings=dict(default_delay_ms=120),
                              variables={}, category="测试", tags=[], description="", mode="steps", script_code=""))
        page.reload()
        page.locator(".recent article").get_by_text("失败", exact=True).wait_for()
        page.get_by_role("button", name="运行 加载测试", exact=True).click(trial=True)
        click("流程工坊")
        bar = page.get_by_role("region", name="流程工具栏")
        bar.get_by_role("button", name="录制", exact=True).wait_for()
        assert bar.inner_text().split() == ["录制", "运行", "更多"], bar.inner_text()
        assert not page.get_by_role("complementary", name="辅助工具坞").count()
        preview("editor-toolbar")
        for width in (390, 840, 1280):
            page.set_viewport_size({"width": width, "height": 800})
            assert bar.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
            bar.get_by_role("button", name="运行", exact=True).click(trial=True)
            if width == 390:
                preview("editor-narrow")
        click("录制方式")
        assert not page.get_by_role("button", name="插在当前步之后").count()
        page.get_by_text("录制偏好", exact=True).click()
        page.get_by_role("switch", name="保留停顿").wait_for()
        preview("editor-record-options")
        page.keyboard.press("Escape")
        click("运行选项")
        page.get_by_role("button", name="调试运行").wait_for()
        page.get_by_role("button", name="流程体检").wait_for()
        page.keyboard.press("Escape")
        click("更多流程操作")
        preview("editor-more")
        click("隐藏流程列表")
        click("展开流程列表")
        click("更多流程操作")
        click("AI 编排")
        assistant = page.locator(".workflow-assistant")
        assistant.get_by_role("textbox", name="向 AI 助手描述需求").wait_for()
        submit = assistant.get_by_role("button", name="发送", exact=True)
        assert submit.is_disabled() and submit.locator(".rf-fold-glyph").is_visible()
        assistant.get_by_role("textbox").fill("增加等待步骤")
        assert submit.is_enabled()
        preview("editor-assistant")
        assert assistant.get_by_role("button", name="语音输入").count() == 1
        submit.click()
        assistant.get_by_text("Welcome to Runfold").wait_for()
        assistant.get_by_role("button", name="新对话").click()
        assistant.get_by_role("button", name="历史对话").click()
        page.locator(".rf-open-chat").wait_for()
        assert page.locator(".rf-open-chat").count() == 1
        page.locator(".rf-open-chat").click()
        assistant.get_by_text("Welcome to Runfold").wait_for()
        page.keyboard.press("Escape")
        click("更多流程操作")
        click("分屏")
        page.locator(".monaco-editor").first.wait_for()
        click("更多流程操作")
        click("代码")
        page.locator('[data-step-id="pause"]').wait_for(state="detached")
        click("返回步骤流")
        click("录制")
        session = page.get_by_role("region", name="录制工具栏")
        session.wait_for()
        assert not bar.count() and not session.get_by_role("button", name="撤销").count()
        assert recorder["insert_after_step_id"] is None and recorder["target_workflow_id"] == "demo"
        recorder.update(recent_steps=[dict(key, name="按下回车")], step_count=1)
        session.get_by_text("按下回车", exact=True).wait_for()
        preview("editor-recording")
        click("暂停")
        click("继续")
        session.get_by_role("button", name="暂停", exact=True).wait_for()
        click("撤销")
        session.get_by_text("按下回车", exact=True).wait_for(state="detached")
        click("更多录制操作")
        click("放弃录制")
        page.get_by_role("alertdialog").get_by_text("取消").click()
        assert recorder["recording"]
        click("完成并保存")
        bar.wait_for()
        click("更多流程操作")
        click("精简等待")
        page.get_by_role("button", name="合并固定等待").click()
        page.locator('[data-step-id="pause"]').wait_for(state="detached")
        page.get_by_text("订单列表", exact=True).first.click()
        page.get_by_text("处理规则", exact=False).first.click()
        page.get_by_text("点开后智能等待", exact=True).wait_for()
        page.get_by_placeholder("例如「加载完成」或订单号").fill("详情已加载")
        page.get_by_text("框选文字区域", exact=True).wait_for()
        click("录制方式")
        insert = page.get_by_role("button", name="插在当前步之后")
        insert.wait_for()
        assert "订单列表" in insert.inner_text()
        page.keyboard.press("Escape")
        page.get_by_placeholder("例如「加载完成」或订单号").wait_for()
        click("更多流程操作")
        click("流程设置")
        click("添加异常条件")
        page.get_by_label("检测目标", exact=True).last.fill("业务审批待确认")
        page.get_by_label("单次运行网页动作上限").fill("15")
        page.get_by_label("网页停止提示词").fill("请完成安全验证\n访问频繁")
        click("保存配置")
        page.locator("#web-action-limit").wait_for(state="detached")
        assert workflows[0]["settings"]["web_action_limit"] == 15
        assert workflows[0]["settings"]["interruption_rules"][0]["value"] == "业务审批待确认"
        assert workflows[0]["settings"]["web_stop_text"] == "请完成安全验证\n访问频繁"
        click("录制方式")
        preview("editor-insert")
        insert.click()
        session.wait_for()
        assert recorder["insert_after_step_id"] == "cards"
        session.get_by_text("插在「订单列表」之后", exact=False).wait_for()
        recorder.update(save_failed=True, paused=True)
        session.get_by_role("button", name="重试保存").wait_for()
        assert not session.get_by_role("button", name="继续").count()
        click("重试保存")
        bar.wait_for()
        search = dict(common, id="find", type="file_search", name="查找管理应用", params={})
        group = dict(common, id="branch", type="step_group", name="入口甲", params={}, children=[key])
        choice = dict(common, id="choice", type="random_choice", name="选择业务入口", params=dict(save_to="entry"),
                      children=[group, dict(key, id="second", name="入口乙")])
        workflows[0]["steps"] = [search, choice]
        active_runs.append(dict(run_id="other", workflow_id="other", workflow_name="后台任务", paused=False,
                                elapsed_sec=8, variables={"wrong": "其他流程的变量"}))
        active_runs.append(dict(run_id="live", workflow_id="demo", workflow_name="加载测试", paused=True,
                                paused_reason="error", current_step_id="next", current_step_name="等待虚拟机就绪",
                                last_error="指定文字未出现", elapsed_sec=78, step_index=2, step_total=2,
                                step_context="第 2 轮", variables={"entry": {"name": "入口甲"}, "result": "合格"}))
        page.reload()
        click("流程工坊")
        toolbar = page.get_by_role("region", name="运行工具栏")
        toolbar.get_by_text("指定文字未出现").wait_for()
        toolbar.get_by_text("等待虚拟机就绪", exact=True).click()
        toolbar.get_by_text("重试", exact=True).wait_for()
        assert toolbar.get_by_text("继续", exact=True).count() == 0
        assert "第 2 轮" in toolbar.inner_text() and "01:" in toolbar.inner_text()
        assert "加载测试" in page.locator("header").inner_text()
        follow = toolbar.get_by_role("button", name="跟随")
        follow.click()
        assert follow.get_attribute("aria-pressed") == "false"
        toolbar.get_by_role("button", name="变量 2").click()
        toolbar.get_by_text("合格", exact=True).wait_for()
        toolbar.get_by_label("筛选变量名").fill("entry")
        assert "合格" not in toolbar.inner_text() and "入口甲" in toolbar.inner_text()
        sockets[-1].send(json.dumps(dict(type="step_finished", data=dict(run_id="other", step_id="next",
                                     status="ok", variables={"wrong": "不应显示"}))))
        toolbar.get_by_label("筛选变量名").fill("")
        assert "不应显示" not in toolbar.inner_text()
        toolbar.get_by_label("筛选变量名").press("Escape")
        toolbar.get_by_label("筛选变量名").wait_for(state="detached")
        assert toolbar.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        page.get_by_text("查找管理应用", exact=True).first.click()
        page.get_by_text("找到后打开文件或启动程序", exact=True).wait_for()
        page.get_by_text("选择业务入口", exact=True).first.click()
        page.get_by_text("每次只执行一个入口", exact=True).wait_for()
        page.get_by_text("本次运行避免连续选中同一入口", exact=True).wait_for()
        live = active_runs[1]

        def progress(**updates):
            live.update(updates)
            sockets[-1].send(json.dumps({"type": "run_progress", "data": live}))

        progress(paused=False, paused_reason="", waiting=True, step_context="第 2 轮 · 入口 1 · 入口甲",
                 step_hint="等待窗口内的就绪文字 · 最长 120 秒", current_step_name="启动虚拟机 🍵" * 40)
        toolbar.get_by_text("等待就绪", exact=True).wait_for()
        assert "最长 120 秒" in toolbar.inner_text()
        for width in (840, 390):
            page.set_viewport_size({"width": width, "height": 760})
            assert toolbar.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
            assert toolbar.locator(".run-glass").evaluate("el => el.scrollWidth <= el.clientWidth + 1")
            toolbar.get_by_role("button", name="停止", exact=True).click(trial=True)
        page.set_viewport_size({"width": 1280, "height": 800})
        progress(waiting=False, paused_reason="approval")
        toolbar.get_by_text("查看审批", exact=True).wait_for()
        assert toolbar.get_by_text("暂停", exact=True).count() == 0
        progress(paused=True, paused_reason="assistance", assistance={"id":"test","retry":False,"message":"需要协助"})
        toolbar.get_by_text("处理后复查", exact=True).wait_for()
        assert not toolbar.get_by_text("继续", exact=True).count()
        progress(paused=True, paused_reason="manual", assistance=None)
        toolbar.get_by_text("继续", exact=True).wait_for()
        toolbar.get_by_text("单步", exact=True).wait_for()
        active_runs.clear()
        check_step_canvas(page, workflows, common, click, preview)
        workflows.clear()
        page.goto("http://studio.invalid/?lang=en")
        page.get_by_role("textbox", name="Describe a task").fill("Hello")
        click("Send")
        page.get_by_text("Welcome to Runfold").wait_for()
        more_tools = page.get_by_role("button", name="More tools", exact=True)
        if more_tools.count() and more_tools.first.get_attribute("aria-expanded") == "false":
            more_tools.first.click()
        click("Schedules")
        click("Home")
        page.get_by_text("Welcome to Runfold").wait_for()
        click("Remote access")
        page.get_by_role("dialog", name="Remote access").wait_for()
        click("Network details")
        click("Cloud relay")
        link = page.get_by_label("Connection URL", exact=True)
        assert urlsplit(link.input_value()).hostname == "relay.invalid"
        click("Same Wi-Fi")
        assert urlsplit(link.input_value()).hostname == "pc.invalid"
        page.add_init_script("window.Capacitor = {platform: 'android'}")
        page.set_viewport_size({"width": 390, "height": 844})
        page.goto("http://studio.invalid/?lang=zh")
        page.get_by_role("button", name="扫码连接电脑").wait_for()
        preview("phone-pair")
        page.set_viewport_size({"width": 320, "height": 568})
        click("更多连接选项")
        assert page.locator(".pair-screen").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    check()
