"""Exercise Runo with fake audio and model, real streaming, database and safe log-only workflow."""
from unittest.mock import patch


def exercise_dialog(browser, url, shots):
    from playwright.sync_api import expect
    from app.api import workflows

    def model(messages, tools, dispatch, **kwargs):
        assert "订单" in messages[-1]["content"]
        assert dispatch("propose_table", {
            "name": "待审核订单", "description": "逐条核对订单信息",
            "fields": [
                {"name": "订单号", "field_key": "order_no"},
                {"name": "金额", "field_key": "amount", "field_type": "number"},
                {"name": "加急", "field_key": "urgent", "field_type": "boolean"},
            ],
        })["ok"]
        result = dispatch("compile_workflow_script", {
            "name": "核对订单", "description": "逐条读取数据池，在日志中记录订单号。",
            "python_code": "for row in ctx.iter_pool('待审核订单', max_items=10):\n    ctx.log('{{row.order_no}}')",
        })
        assert result["ok"], result
        return {"content": "我把每次变化的订单信息放进数据池，流程可以逐条读取。"}

    page = browser.new_page(locale="zh-CN", reduced_motion="reduce", viewport={"width": 1260, "height": 850})
    page.set_default_timeout(6000)
    errors, writes, prompts = [], [], []
    page.on("pageerror", lambda e: errors.append(str(e)))

    def trace(request):
        if request.url.endswith("/architect"):
            prompts.append(request.post_data_json)
        elif request.method == "POST":
            writes.append(request.url.rsplit("/", 1)[-1])

    page.on("request", trace)
    page.add_init_script("""window.__TAURI__ = { core: { invoke: async () => {} } }
      window.speechSynthesis.speak = item => { window.utterance = item }
      window.SpeechRecognition = class {
        start() { window.rec = this; this.onstart() }
        abort() { window.rec = null }
      }
      window.say = (text, final=true) => {
        const item = Object.assign([{transcript:text}], {isFinal:final})
        window.rec.onresult({results:[item]})
      }
    """)
    dock = page.locator(".rn-dock")
    field = page.get_by_label("指令", exact=True)

    def click(label):
        page.get_by_role("button", name=label, exact=True).click()

    def shot(name):
        if shots:
            dock.screenshot(path=shots / (name + ".png"))

    def listen():
        click("语音指令")
        expect(dock).to_have_attribute("data-live", "listening")

    try:
        page.goto(url + "/?runo=1")
        expect(dock).to_have_attribute("data-level", "orb")
        click("展开输入框")
        field.click()
        field.fill("保留这段文字")
        listen()
        page.evaluate("say('你好', false)")
        expect(page.locator(".rn-live")).to_contain_text("你好")
        assert not prompts
        shot("listening")
        page.evaluate("say('你好。')")
        expect(dock).to_have_attribute("data-live", "speaking")
        assert page.evaluate("window.rec === null")
        click("跳过朗读")
        expect(dock).to_have_attribute("data-live", "listening")
        page.evaluate("say('操作电脑，打开记事本')")
        expect(dock).to_have_attribute("data-live", "speaking")
        page.evaluate("utterance.onend()")
        expect(dock).to_have_attribute("data-live", "idle")
        expect(field).to_have_value("保留这段文字")
        assert len(prompts) == 2 and len(prompts[-1]["history"]) == 1
        assert all(p["draft_mode"] and not p["allow_mutations"] for p in prompts)
        assert not writes
        expect(page.locator(".rn-review")).to_contain_text("桌面截图")
        page.wait_for_timeout(150)
        shot("desktop-review")
        expect(page.get_by_role("button", name="确认执行一次")).to_be_enabled()
        click("忽略")
        listen()
        click("流程")
        expect(dock).to_have_attribute("data-live", "idle")
        assert page.evaluate("window.rec === null")
        click("返回对话")
        listen()
        page.evaluate("say('运行短等待。')")
        expect(dock).to_have_attribute("data-live", "speaking")
        click("跳过朗读")
        expect(dock).to_have_attribute("data-live", "idle")
        expect(page.locator(".rn-preview")).to_contain_text("静态预演")
        click("新建对话")
        with patch.object(workflows.AIBridge, "run_tool_loop", side_effect=model):
            field.fill("把每天核对订单的工作做成流程，配一个数据池")
            field.press("Enter")
            expect(page.locator(".rn-columns")).to_contain_text("订单号")
        assert not writes
        click("修改数据池名称")
        page.get_by_label("数据池名称", exact=True).fill("本月待审核订单")
        click("确认改名")
        click("修改流程名称")
        page.get_by_label("流程名称", exact=True).fill("核对当月订单")
        click("确认改名")
        page.wait_for_timeout(150)
        shot("bundle")
        click("保存流程与数据池")
        click("查看数据池")
        expect(page.locator(".rn-panel")).to_contain_text("共 0 条记录")
        expect(page.locator(".rn-panel")).to_contain_text("本月待审核订单")
        assert writes == ["save-draft"]
        click("添加记录")
        click("保存新记录")
        expect(page.get_by_role("alert")).to_contain_text("请至少填写一个字段")
        page.get_by_label("订单号", exact=True).fill("RF-2026-01")
        page.get_by_label("金额", exact=True).fill("9.5")
        page.get_by_label("加急", exact=True).select_option("false")
        expect(page.get_by_role("alert")).to_have_count(0)
        shot("pool-entry")
        click("保存新记录")
        expect(page.locator(".rn-row pre")).to_contain_text("RF-2026-01")
        expect(page.locator(".rn-row pre")).to_contain_text("false")
        click("返回对话")
        click("预演流程")
        expect(page.locator(".rn-preview")).to_contain_text("静态预演")
        expect(page.locator(".rn-preview")).to_contain_text("核对当月订单")
        assert writes == ["save-draft", "rows"]
        click("确认运行")
        expect(page.locator(".rn-task")).to_contain_text("已完成")
        assert writes == ["save-draft", "rows", "run"]
        assert not errors, errors
        print("Runo voice, desktop draft, linked pool and workflow passed")
    finally:
        page.close()
