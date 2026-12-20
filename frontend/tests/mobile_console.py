"""Isolated multi-computer phone regression. Only simulated devices receive requests."""
import json
import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import sync_playwright, expect

DIST = Path(__file__).resolve().parents[1] / "dist"


def check():
    names = ["办公室主机", "设计工作站", "家用电脑", "财务电脑"]
    hosts = [dict(id=str(i), name=name, baseUrl=f"https://phone.invalid/d/pc{i}", pin=str(i+1)*6)
             for i, name in enumerate(names)]
    errors, writes, details, reads = [], [], [], []
    sockets = {}
    pending = {0, 1}
    task = dict(id="task", name="每日报表", workflow_id="wf", workflow_name="汇总并发送报表",
                trigger_type="cron", cron_expr="0 9 * * 1-5", next_run_at="2026-12-15 09:00:00", enabled=True)
    wf = dict(id="wf", name="汇总并发送报表", description="按区域生成日报", step_count=2)
    steps = [
        dict(id="start", name="打开数据看板", type="web_goto", params=dict(url="https://example.invalid/")),
        dict(id="branch", name="检查导出结果", type="condition_if", params=dict(cond_type="var_check", var_name="ready", op="equals", target="ok"),
             children=[dict(id="ok", name="发送成功通知", type="log_message", params=dict(message="导出完成"))],
             else_children=[dict(id="wait", name="稍后复查", type="wait", params=dict(ms=3000), enabled=False)]),
    ]

    def route(r):
        req = r.request
        u = urlsplit(req.url)
        if u.hostname != "phone.invalid":
            return r.abort()
        if "/api/" not in u.path:
            asset = "index.html" if u.path.endswith("/mobile") else u.path.removeprefix("/d/pc0").lstrip("/")
            file = (DIST / asset).resolve()
            return r.fulfill(path=file) if file.is_relative_to(DIST) and file.is_file() else r.abort()
        i = int(u.path.split("/")[2][-1])
        pin = req.headers.get("x-autoforge-pin")
        if u.path.endswith("/health"):
            assert not pin
            return r.fulfill(json={"status":"ok","engine":"Runfold"})
        if i == 2 and pin != "654321":
            return r.fulfill(status=401, json={"pin_required":True})
        if i == 3:
            return r.fulfill(status=503, body="offline")
        if pin != (hosts[i]["pin"] if i != 2 else "654321"):
            errors.append(("wrong pin", i))
            return r.abort()
        if u.path.endswith("/workflows/architect"):
            return r.fulfill(json={"reply": f"{names[i]}的回复", "workflow":None, "artifacts":{}})
        if req.method == "POST":
            writes.append((i, u.path))
            if u.path.endswith("/resolve"):
                pending.discard(i)
            return r.fulfill(json={"ok":True})
        # An older computer still exposes the ordinary workflow and schedule APIs.
        if i == 0 and u.path.endswith("/schedules"):
            return r.fulfill(json=[task])
        if i == 0 and u.path.endswith("/workflows/wf"):
            return r.fulfill(json=dict(wf, steps=steps))
        if u.path.endswith("/mobile-steps"):
            if i == 0:
                return r.fulfill(status=404, json={})
            details.append(i)
            return r.fulfill(json=dict(wf, steps=steps))
        if not u.path.endswith("/runs/mobile"):
            errors.append(u.path)
            return r.abort()
        query = parse_qs(u.query)
        view = query["view"][0]
        reads.append((i, view, query.get("pool_page", [""])[0]))
        active = [
            dict(run_id="run", workflow_id="wf", workflow_name="汇总并发送报表", step_index=2,
                 step_total=5, elapsed_sec=34, current_step_name="正在导出", lane="exclusive_desktop")
        ] if i < 2 else []
        if i == 0:
            active[0].update(paused=True, assistance={"id":"help","message":"请检查登录状态"})
        response = dict(stats=dict(active_runs=active, pending_approvals=int(i in pending), today_runs=14,
                                   total_runs=120, success_rate=98.2))
        if view == "monitor":
            response["recent_runs"] = [
                dict(id="last", workflow_name="同步库存", status="completed", duration_ms=23500, started_at="2026-12-14T10:30:45"),
                dict(id="prev", workflow_name="检查订单", status="failed", duration_ms=5040, started_at="2026-12-14T09:30:45"),
            ]
        if view == "approvals":
            item = dict(id="same", status="pending", title=["确认发货","核对日报"][i%2],
                        created_at="2026-12-14 11:24:54", workflow_name="生成入库单" if i==0 else wf["name"])
            if not query.get("summary"):
                item.update(prompt="报表已生成，确认后发送给项目组。", approval_type="confirm")
            response["approvals"] = [item] if i in pending else []
        if view == "workers":
            response["workflows"] = [wf] + [
                dict(wf, id=str(n), name=f"区域报表 {n}", description="每日汇总") for n in range(22)
            ]
        if view == "schedules":
            if i == 0:
                return r.fulfill(status=422, json={})
            response["schedules"] = [task, dict(task, id="pause", name="库存同步", enabled=False,
                                                trigger_type="interval", interval_seconds=600, next_run_at=None)]
        if view == "pools":
            pool = dict(id="p", name="库存池", available_count=8, total_count=10, mode="cycle")
            if query.get("pool_id"):
                number = int(query["pool_page"][0])
                response["pool"] = dict(pool, page=number, pages=2, items=[
                    dict(id="item", raw_text=f"第 {number} 批", status="available")
                ])
            else:
                response["pools"] = [pool]
        return r.fulfill(json=response)

    def socket(ws):
        url = urlsplit(ws.url)
        i = int(url.path.split("/")[2][-1])
        pin = parse_qs(url.query)["pin"][0]
        if pin != hosts[i]["pin"] and not (i == 2 and pin == "654321"):
            errors.append(("wrong socket pin", i))
        sockets[i] = ws
        ws.send('{"type":"hello","heartbeat":true}')
        ws.on_message(lambda msg: ws.send('{"type":"pong"}') if msg=="ping" else None)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True, chromium_sandbox=True)
        page = browser.new_page(viewport={"width":390,"height":844}, locale="zh-CN", has_touch=True)
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/*", route)
        page.route_web_socket("**/*", socket)
        page.add_init_script("window.Capacitor={platform:'android'};localStorage.setItem('autoforge_mobile_hosts'," +
                             json.dumps(json.dumps(hosts)) + ")")
        page.set_default_timeout(5500)

        def click(label):
            page.get_by_role("button", name=label, exact=True).click()

        def text(label):
            return page.get_by_text(label, exact=True)

        def preview(name):
            if os.getenv("RUNFOLD_TEST_PREVIEW"):
                page.screenshot(path=str(Path(os.environ["RUNFOLD_TEST_PREVIEW"])/(name+".png")))
            for width, height in [(320,640),(844,390),(390,844)]:
                page.set_viewport_size({"width":width, "height":height})
                assert page.locator(".mc-shell, .mc-main, .mc-nav, .mc-sections").evaluate_all(
                    "els => els.every(el=>el.scrollWidth <= el.clientWidth+1)"), (name,width)

        page.goto("https://phone.invalid/mobile")
        expect(page.locator(".mc-notice")).to_have_count(3)
        expect(page.locator(".mc-row[data-state=online]")).to_have_count(2)
        text("待验证").wait_for()
        assert not details and not text("报表已生成，确认后发送给项目组。").count()
        preview("console")
        click("查看全部 4 台电脑")
        text("离线").wait_for()
        click("审批")
        expect(page.locator(".mc-notice")).to_have_count(2)
        text("核对日报").click()
        text("报表已生成，确认后发送给项目组。").wait_for()
        expect(page.locator(".mc-nav .mc-badge")).to_have_text("1")
        preview("approval")
        expect(page.locator("header")).to_contain_text(names[1])
        # An independent PWA tab switches to computer 0 before we answer on computer 1.
        page.evaluate("localStorage.setItem('autoforge_active_host_id','0')")
        click("提交并继续")
        text("暂无待办").wait_for()
        expect(page.locator(".mc-nav .mc-badge")).to_have_count(0)
        assert writes == [(1, "/d/pc1/api/approvals/same/resolve")], writes
        click("返回总控台")
        expect(page.locator(".mc-notice")).to_have_count(2)
        text("请检查登录状态").click()
        text("远程接管").wait_for()
        click("自动化")
        click("定时任务")
        text("每日报表").click()
        text("检查导出结果").wait_for()
        click("返回列表")
        text("每日报表").wait_for()
        click("返回总控台")
        page.locator(".mc-pc").nth(1).click()
        text("运行监控").wait_for()
        expect(page.locator(".mc-nav button")).to_have_count(4)
        expect(page.locator(".mc-nav [aria-current]")).to_have_text("概览")
        text("同步库存").wait_for()
        sockets[1].send('{"type":"run_log","data":{"timestamp":"12:00:00.235","level":"info","message":"已连接到工作台"}}')
        preview("monitor")
        click("实时日志")
        page.get_by_text("已连接到工作台").wait_for()
        click("最近运行")
        text("同步库存").wait_for()
        click("自动化")
        click("数据池")
        text("库存池").click()
        text("第 1 批").wait_for()
        expect(page.locator(".mc-sections, .mc-nav")).to_have_count(0)
        click("下一页")
        text("第 2 批").wait_for()
        click("上一页")
        text("第 1 批").wait_for()
        click("返回列表")
        text("库存池").wait_for()
        expect(page.locator(".mc-sections [aria-current]")).to_have_text("数据池")
        click("定时任务")
        text("工作日 09:00").wait_for()
        click("数据池")
        text("库存池").wait_for()
        click("定时任务")
        text("工作日 09:00").wait_for()
        assert [p for i, view, p in reads if i == 1 and view == "pools"] == ["", "1", "2"], reads
        assert reads.count((1, "schedules", "")) == 1, reads
        # Invalidate a hidden tab. A slow replacement must not blank the list.
        with page.expect_response("**/pc1/api/runs/mobile?view=schedules"):
            sockets[1].send('{"type":"pool_updated"}')
        page.evaluate("""() => {
            const original = window.fetch
            window.fetch = (url, init) => String(url).endsWith('/runs/mobile?view=pools')
              ? new Promise(resolve => {
                  window.finishPools = () => {
                    window.fetch = original
                    resolve(Response.json({stats:{active_runs:[],pending_approvals:0},
                      pools:[{id:'p',name:'新库存池',mode:'cycle',available_count:7,total_count:10}]}))
                  }
                }) : original(url, init)
        }""")
        click("数据池")
        page.wait_for_function("!!window.finishPools")
        expect(text("库存池")).to_be_visible()
        expect(page.locator(".mc-skeleton")).to_have_count(0)
        page.evaluate("window.finishPools()")
        text("新库存池").wait_for()
        click("定时任务")
        text("工作日 09:00").wait_for()
        preview("schedules")
        sockets[0].send('{"type":"approval_created","data":{"title":"确认发货"}}')
        text("办公室主机 · 确认发货").wait_for()
        text("工作日 09:00").wait_for()
        expect(page.locator("header")).to_contain_text(names[1])
        text("办公室主机 · 确认发货").wait_for(state="hidden")
        assert not details
        text("每日报表").click()
        text("否则").wait_for()
        assert not text("启动").count()
        text("检查导出结果").click()
        expect(text("否则")).not_to_be_visible()
        click("返回列表")
        text("每日报表").wait_for()
        click("工作流")
        text(wf["name"]).wait_for()
        preview("workflows")
        search = page.get_by_placeholder("搜索流程名称或描述")
        search.fill("按区域")
        text(wf["name"]).click()
        text("已禁用").wait_for()
        preview("steps")
        assert details == [1] and len(writes) == 1, details
        with page.expect_response("**/pc1/api/workflows/wf/mobile-steps"):
            click("刷新")
        page.wait_for_function("document.querySelector('.mc-header button[aria-busy=false]')")
        assert details == [1, 1], details
        page.go_back()
        page.get_by_role("heading", name="工作流程").wait_for()
        expect(search).to_have_value("按区域")
        click("清除搜索")
        page.locator(".mc-main").evaluate("el => el.scrollTop = 420")
        page.wait_for_function("document.querySelector('.mc-main').scrollTop >= 400")
        click("概览")
        click("自动化")
        page.wait_for_function("document.querySelector('.mc-main').scrollTop >= 400")
        assert reads.count((1, "workers", "")) == 2, reads
        click("返回总控台")
        page.locator(".mc-pc").nth(1).click()
        click("自动化")
        text(wf["name"]).wait_for()
        assert reads.count((1, "workers", "")) == 2, reads
        click("返回总控台")
        text(names[2]).click()
        page.get_by_placeholder("输入 6 位访问口令").fill("654321")
        click("验证并解锁此主机")
        text("电脑在线").wait_for()
        click("AI 遥控")
        page.get_by_role("textbox", name="任务指令").wait_for()
        expect(page.get_by_role("button", name="远程桌面")).to_have_count(1)
        preview("ai")
        click("返回总控台")
        expect(page.locator(".mc-row[data-state=online]")).to_have_count(3)
        assert not errors, errors
        page.close()

        # Reopening a relay link in a browser must not create a duplicate
        # computer or use the PIN of the previously selected PC.
        page = browser.new_page(viewport={"width":320,"height":640}, locale="zh-CN", has_touch=True)
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/*", route)
        page.route_web_socket("**/*", socket)
        page.set_default_timeout(5500)
        saved = [dict(hosts[0], pin="expired"), hosts[1]]
        page.add_init_script("localStorage.setItem('autoforge_mobile_hosts'," + json.dumps(json.dumps(saved)) +
                             ");localStorage.setItem('autoforge_active_host_id/d/pc0','1')")
        page.goto("https://phone.invalid/d/pc0/mobile#pin=111111")
        expect(page.locator(".mc-pc")).to_have_count(2)
        expect(page.locator(".mc-row[data-state=online]")).to_have_count(2)
        assert "#" not in page.url
        page.locator(".mc-row[data-state=online]").filter(has_text=names[0]).click()
        click("AI 遥控")
        expect(page.get_by_role("button", name="语音输入")).to_have_count(1)
        expect(page.get_by_role("button", name="语音直发")).to_have_count(0)
        page.get_by_role("textbox", name="任务指令").fill("总结一下")
        click("发送")
        text(names[0] + "的回复").wait_for()
        preview("chat-remote")
        click("新对话")
        click("历史对话")
        page.locator(".rf-open-chat").click()
        text(names[0] + "的回复").wait_for()
        click("返回总控台")
        page.locator(".mc-row[data-state=online]").filter(has_text=names[1]).click()
        click("AI 遥控")
        click("历史对话")
        page.locator(".rf-history").wait_for()
        assert not page.locator(".rf-open-chat").count()
        assert not errors, errors
        browser.close()
        print("Multi-PC isolation, approvals, monitoring, schedules, workflow steps, PIN and layout passed")


if __name__ == "__main__":
    check()
