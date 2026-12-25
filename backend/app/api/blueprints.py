from __future__ import annotations
from typing import Any
from fastapi import APIRouter, HTTPException

from app.database import db
from app.models import DataPoolCreate, WorkflowCreate, WorkflowSettings, WorkflowStep

router = APIRouter(prefix="/api/blueprints", tags=["blueprints"])


_DEFAULT_SETTINGS = {
    "human_like": True,
    "human_level": "medium",
    "stealth_level": "balanced",
    "mouse_speed": 1.0,
    "default_delay_ms": 180,
    "web_action_interval_ms": 800,
    "smart_pacing": True,
    "screenshot_on_error": True,
    "show_hud": True,
    "failsafe_corner": False,
    "timeout_sec": 300,
    "browser_mode": "cdp",
    "cdp_url": "http://127.0.0.1:9222",
    "browser_channel": "chrome",
    "headless": False,
}


def _step(step_id: str, kind: str, name: str, params: dict[str, Any], **options: Any) -> dict[str, Any]:
    return {"id": step_id, "name": name, "type": kind, "params": params, **options}


STANDARD_BLUEPRINTS: list[dict[str, Any]] = [
    {
        "id": "bp_bing_batch_search_collect",
        "name": "必应多关键词搜索 → 卡片内抽取 → 数据池归档",
        "category": "网页自动化",
        "difficulty": "入门必学 · 可直接运行",
        "mode": "steps",
        "icon": "globe",
        "summary": "最典型的「批量查询并回写结果」实战范本：从输入数据池逐条取出关键词，在真实必应搜索页拟真输入并回车，等待结果加载后遍历结果卡片（不点开详情页，直接限定卡片内抽取标题与链接）并归档到输出数据池。",
        "capabilities": ["数据池循环", "拟真键入回车", "卡片内局部抽取", "网络收敛等待"],
        "highlights": [
            "完整展示 loop(data_pool) 消费输入池、完成后继续执行循环外收尾日志的标准写法",
            "在 loop_list（click_before_children=false）内配合「限定当前卡片内」精确抽取每条标题与 href",
            "默认配置 1200ms 网页动作间隔 + 均衡防检测 + 备用选择器自愈，适合长期定时查询临摹",
        ],
        "usage_tips": [
            "可直接点击「运行」体验（无需登录、国内外网络均可直接访问 cn.bing.com）",
            "可在「审批与数据池 → 案例_待搜索关键词」增删你要定时查询的关键词，结果会写入「案例_必应搜索结果池」",
            "临摹改造为其他网站查询时，只需替换网址以及输入框 / 列表项 / 标题的选择器即可",
        ],
        "companion_pool": {
            "name": "案例_待搜索关键词",
            "description": "输入数据池：每条为待查询关键词，支持用完即消或改为循环复用",
            "mode": "consume_once",
            "items": [
                "Python 自动化脚本",
                "Playwright 选择器教程",
                "FastAPI 接口文档",
            ],
        },
        "extra_pools": [
            {
                "name": "案例_必应搜索结果池",
                "description": "输出数据池：存放必应搜索卡片内抽取的关键词、标题与链接",
                "mode": "consume_once",
                "items": [],
            },
        ],
        "workflow": {
            "name": "案例01 · 必应批量搜索与卡片内结果采集",
            "description": "标准范例：数据池循环驱动真实网页搜索 + 卡片内局部提取标题/链接 + 写入结果池",
            "category": "标准案例",
            "tags": ["标准案例", "网页自动化", "批量查询"],
            "mode": "steps",
            "variables": {
                "search_home": "https://cn.bing.com/",
            },
            "settings": {**_DEFAULT_SETTINGS, "web_action_interval_ms": 1200},
            "steps": [
                _step(
                    "bp1_s1",
                    "web_connect",
                    "连接或启动真实 Chrome (CDP)",
                    {
                        "mode": "cdp",
                        "cdp_url": "http://127.0.0.1:9222",
                        "channel": "chrome",
                        "headless": False,
                        "profile_name": "default",
                    },
                    comment="优先接管本机已开启 9222 的 Chrome，保留真实登录态与 Cookie；未启动时自动拉起",
                ),
                _step(
                    "bp1_s2",
                    "loop",
                    "遍历待搜索关键词池",
                    {
                        "loop_mode": "data_pool",
                        "pool_name": "案例_待搜索关键词",
                        "item_var": "kw",
                        "max_items": 20,
                        "on_item_error": "continue_item",
                    },
                    comment="使用 data_pool 模式遍历输入池，池空后正常结束循环并继续后续收尾步骤",
                    children=[
                        _step(
                            "bp1_c1",
                            "web_goto",
                            "打开必应首页",
                            {"url": "{{search_home}}", "wait_until": "domcontentloaded", "timeout_ms": 30000},
                            comment="加载完成后会自动等待页面初始请求与 DOM 渲染收敛",
                        ),
                        _step(
                            "bp1_c2",
                            "web_input",
                            "拟真输入关键词并回车搜索",
                            {
                                "selector": "#sb_form_q",
                                "selector_candidates": ["input[name='q']", "textarea[name='q']"],
                                "text": "{{kw}}",
                                "input_mode": "type",
                                "clear_before": True,
                                "press_enter": True,
                                "delay_ms": 40,
                                "timeout_ms": 10000,
                            },
                            comment="采用拟真逐字键入，回车后自动等待搜索页跳转与结果请求落定",
                        ),
                        _step(
                            "bp1_c3",
                            "web_wait",
                            "等待搜索结果列表出现",
                            {"selector": "li.b_algo h2 a", "state": "visible", "timeout_ms": 15000},
                            comment="显式锚定结果标题出现后再进入列表遍历，防止网络慢时抓空",
                        ),
                        _step(
                            "bp1_c4",
                            "loop_list",
                            "遍历前 3 条搜索结果卡片（卡片内模式）",
                            {
                                "source_mode": "web_cards",
                                "selector": "li.b_algo",
                                "click_before_children": False,
                                "dedupe": True,
                                "auto_scroll": False,
                                "max_items": 3,
                                "on_item_error": "continue_item",
                                "return_mode": "none",
                            },
                            comment="关闭「点击后再执行子步骤」，直接在当前列表页逐卡提取内部字段",
                            children=[
                                _step(
                                    "bp1_l1",
                                    "web_extract",
                                    "提取卡片内结果标题",
                                    {
                                        "selector": "h2 a",
                                        "extract_type": "inner_text",
                                        "save_to": "result_title",
                                        "within_current_card": True,
                                        "timeout_ms": 6000,
                                    },
                                    comment="开启 within_current_card 后仅在当前 li.b_algo 卡片内查找 h2 a",
                                ),
                                _step(
                                    "bp1_l2",
                                    "web_extract",
                                    "提取卡片内跳转链接 href",
                                    {
                                        "selector": "h2 a",
                                        "extract_type": "attr",
                                        "attr_name": "href",
                                        "save_to": "result_url",
                                        "within_current_card": True,
                                        "timeout_ms": 6000,
                                    },
                                ),
                                _step(
                                    "bp1_l3",
                                    "condition_if",
                                    "过滤空标题后写入结果池",
                                    {
                                        "cond_type": "var_check",
                                        "var_name": "result_title",
                                        "op": "not_empty",
                                        "target": "",
                                    },
                                    children=[
                                        _step(
                                            "bp1_t1",
                                            "pool_push",
                                            "追加结构化结果到输出数据池",
                                            {
                                                "pool_name": "案例_必应搜索结果池",
                                                "value": '{"keyword":"{{kw}}","title":"{{result_title}}","url":"{{result_url}}"}',
                                            },
                                        ),
                                    ],
                                ),
                            ],
                        ),
                    ],
                ),
                _step(
                    "bp1_s3",
                    "log_message",
                    "输出批量检索完成汇总",
                    {"message": "全部关键词检索与结果入池已完成，可前往「审批与数据池 → 案例_必应搜索结果池」查看结果", "level": "success"},
                ),
            ],
        },
    },
    {
        "id": "bp_books_list_detail_crawl",
        "name": "公开书店 · 点击列表子链接进详情 → 抓取 → 返回",
        "category": "网页列表与详情",
        "difficulty": "核心实用 · 可直接运行",
        "mode": "steps",
        "icon": "database",
        "summary": "演示「列表页 → 点击每张卡片里的标题链接进详情 → 抓取完整详情字段 → 条件校验入池 → 浏览器后退列表继续下一项」的标准闭环，目标站点为永久在线的公开书店沙盒 books.toscrape.com。",
        "capabilities": ["项内精准点击", "详情页采集", "网页元素条件判断", "后退恢复列表"],
        "highlights": [
            "loop_list 使用 click_inner='h3 a' 精准点击卡片内的标题链接，避免点到卡片空白区无效",
            "return_mode='browser_back' 在处理完详情页后自动退回列表并等待列表恢复",
            "演示 cond_type='web_element' 免写代码直接判断详情页元素文本（是否 In stock）",
        ],
        "usage_tips": [
            "books.toscrape.com 为专门的公开自动化练习站点，选择器长期稳定、可直接点击运行",
            "在你的实际业务中，可将 article.product_pod 与 h3 a 用「智能列表拾取」替换为任意列表与操作按钮",
        ],
        "companion_pool": {
            "name": "案例_书目详情采集池",
            "description": "存放从 books.toscrape.com 详情页采集到的有货书目信息",
            "mode": "consume_once",
            "items": [],
        },
        "workflow": {
            "name": "案例02 · 网页列表进详情抓取与自动返回",
            "description": "标准范例：项内子元素点击进详情 + 多字段抽取 + 网页元素条件过滤 + browser_back 自动回退",
            "category": "标准案例",
            "tags": ["标准案例", "列表循环", "详情采集"],
            "mode": "steps",
            "variables": {
                "catalog_url": "https://books.toscrape.com/",
            },
            "settings": {**_DEFAULT_SETTINGS, "web_action_interval_ms": 900},
            "steps": [
                _step(
                    "bp2_s1",
                    "web_connect",
                    "连接浏览器 (CDP)",
                    {"mode": "cdp", "cdp_url": "http://127.0.0.1:9222", "channel": "chrome", "headless": False},
                ),
                _step(
                    "bp2_s2",
                    "web_goto",
                    "打开公开书店列表页",
                    {"url": "{{catalog_url}}", "wait_until": "domcontentloaded", "timeout_ms": 30000},
                ),
                _step(
                    "bp2_s3",
                    "loop_list",
                    "逐本点开图书详情页并采集",
                    {
                        "source_mode": "web_cards",
                        "selector": "article.product_pod",
                        "click_before_children": True,
                        "click_inner": "h3 a",
                        "after_click_wait_ms": 350,
                        "dedupe": True,
                        "auto_scroll": True,
                        "scroll_delta_y": 600,
                        "scroll_wait_ms": 900,
                        "max_items": 4,
                        "on_item_error": "continue_item",
                        "return_mode": "browser_back",
                    },
                    comment="click_inner 指向每张卡片内的书名链接；每本处理完后自动 browser_back 回到列表",
                    children=[
                        _step(
                            "bp2_c1",
                            "web_wait",
                            "确认详情页主标题已加载",
                            {"selector": "div.product_main h1", "state": "visible", "timeout_ms": 10000},
                        ),
                        _step(
                            "bp2_c2",
                            "web_extract",
                            "提取书名",
                            {"selector": "div.product_main h1", "extract_type": "inner_text", "save_to": "book_title", "timeout_ms": 8000},
                        ),
                        _step(
                            "bp2_c3",
                            "web_extract",
                            "提取价格",
                            {"selector": "div.product_main p.price_color", "extract_type": "inner_text", "save_to": "book_price", "timeout_ms": 8000},
                        ),
                        _step(
                            "bp2_c4",
                            "condition_if",
                            "校验是否有现货 (In stock)",
                            {
                                "cond_type": "web_element",
                                "selector": "div.product_main p.instock",
                                "match_mode": "text_contains",
                                "target": "In stock",
                                "within_current_card": False,
                            },
                            children=[
                                _step(
                                    "bp2_t1",
                                    "pool_push",
                                    "有现货则写入书目采集池",
                                    {
                                        "pool_name": "案例_书目详情采集池",
                                        "value": '{"title":"{{book_title}}","price":"{{book_price}}","status":"In stock"}',
                                    },
                                ),
                            ],
                            else_children=[
                                _step(
                                    "bp2_e1",
                                    "log_message",
                                    "无库存书目跳过入池",
                                    {"message": "跳过无库存书籍：{{book_title}}", "level": "warn"},
                                ),
                            ],
                        ),
                    ],
                ),
                _step(
                    "bp2_s4",
                    "log_message",
                    "书目遍历采集结束",
                    {"message": "已完成公开书店前 4 本书的详情采集与库存校验", "level": "success"},
                ),
            ],
        },
    },
    {
        "id": "bp_quotes_login_mobile_assist",
        "name": "真实表单登录 + 登录态校验 + 手机验证插槽",
        "category": "网页自动化",
        "difficulty": "进阶实用 · 可直接运行",
        "mode": "steps",
        "icon": "globe",
        "summary": "基于真实可访问的 quotes.toscrape.com/login 演示完整登录闭环：填写账号密码、预留「手机端截图反馈反写验证码」节点（默认禁用便于直接实跑，需要时一键开启）、提交后自动检测退出按钮判断是否登录成功并抓取内容。",
        "capabilities": ["真实表单登录", "手机验证码插槽", "登录态分支校验", "拟真键入"],
        "highlights": [
            "完全可实跑的真实登录表单，不再使用 404 假地址",
            "预置 human_approval 网页元素截图反写步骤，遇到真实图形验证码只需启用该步并填入选择器",
            "登录后用 web_element 检查退出按钮 a[href='/logout'] 存在性，成功则抽取数据，失败则截屏留证",
        ],
        "usage_tips": [
            "直接点击「运行」即可观察登录 quotes.toscrape.com 并抽取首条名言的完整过程",
            "正式业务站点建议在「系统设置 → 变量与凭据」配置加密键，把 {{demo_pass}} 替换为 {{secret.你的密码键}}",
        ],
        "companion_pool": None,
        "workflow": {
            "name": "案例03 · 网页登录闭环与手机验证协同",
            "description": "标准范例：真实表单填写 + 可选手机验证码反写 + 登录后 DOM 状态校验",
            "category": "标准案例",
            "tags": ["标准案例", "网页登录", "手机协助"],
            "mode": "steps",
            "variables": {
                "login_url": "https://quotes.toscrape.com/login",
                "username": "runfold_demo",
                "demo_pass": "demo_pass_2026",
            },
            "settings": {**_DEFAULT_SETTINGS, "stealth_level": "balanced"},
            "steps": [
                _step(
                    "bp3_s1",
                    "web_connect",
                    "连接浏览器 (CDP)",
                    {"mode": "cdp", "cdp_url": "http://127.0.0.1:9222", "channel": "chrome", "headless": False},
                ),
                _step(
                    "bp3_s2",
                    "web_goto",
                    "打开真实登录页面",
                    {"url": "{{login_url}}", "wait_until": "domcontentloaded", "timeout_ms": 30000},
                ),
                _step(
                    "bp3_s3",
                    "web_input",
                    "填写用户名",
                    {
                        "selector": "#username",
                        "selector_candidates": ["input[name='username']"],
                        "text": "{{username}}",
                        "input_mode": "type",
                        "clear_before": True,
                        "press_enter": False,
                        "delay_ms": 35,
                        "timeout_ms": 10000,
                    },
                ),
                _step(
                    "bp3_s4",
                    "web_input",
                    "填写密码（正式环境建议改用 {{secret.xxx}}）",
                    {
                        "selector": "#password",
                        "selector_candidates": ["input[name='password']", "input[type='password']"],
                        "text": "{{demo_pass}}",
                        "input_mode": "type",
                        "clear_before": True,
                        "press_enter": False,
                        "delay_ms": 35,
                        "timeout_ms": 10000,
                    },
                    comment="真实项目请在「系统设置 → 凭据库」保存密钥，并填入 {{secret.xxx}}",
                ),
                _step(
                    "bp3_s5",
                    "human_approval",
                    "📱 截取验证码发手机并反写（演练站无验证码，默认禁用）",
                    {
                        "title": "请查看登录验证码并回复",
                        "prompt": "在手机查看截取的验证区域后回复验证码，服务端将自动填入并提交",
                        "approval_type": "text_input",
                        "capture_mode": "web_selector",
                        "web_selector": "form",
                        "save_to": "captcha_code",
                        "auto_input_selector": "",
                        "auto_type_desktop": False,
                        "clear_before": True,
                        "press_enter": False,
                        "timeout_sec": 300,
                        "on_reject": "fail",
                    },
                    enabled=False,
                    comment="目标站点存在图形验证码时启用此步，并把 web_selector 与 auto_input_selector 拾取为验证码图片与输入框",
                ),
                _step(
                    "bp3_s6",
                    "web_click",
                    "点击 Login 提交登录",
                    {
                        "selector": "input[type='submit']",
                        "selector_candidates": ["button[type='submit']", ".btn-primary"],
                        "button": "left",
                        "clicks": 1,
                        "force": False,
                        "timeout_ms": 10000,
                    },
                ),
                _step(
                    "bp3_s7",
                    "condition_if",
                    "校验是否出现 Logout 退出入口",
                    {
                        "cond_type": "web_element",
                        "selector": "a[href='/logout']",
                        "match_mode": "exists",
                    },
                    children=[
                        _step(
                            "bp3_t1",
                            "web_extract",
                            "提取登录后首条名言正文",
                            {"selector": ".quote span.text", "extract_type": "inner_text", "save_to": "first_quote", "timeout_ms": 8000},
                        ),
                        _step(
                            "bp3_t2",
                            "log_message",
                            "记录登录成功与抓取结果",
                            {"message": "登录成功（已确认 Logout 入口），首条内容：{{first_quote}}", "level": "success"},
                        ),
                    ],
                    else_children=[
                        _step(
                            "bp3_e1",
                            "screenshot",
                            "登录未生效 · 截屏留证",
                            {"window_title": "", "filename": "", "save_to": "login_fail_shot"},
                        ),
                        _step(
                            "bp3_e2",
                            "log_message",
                            "登录校验未通过",
                            {"message": "未检测到退出入口，请查看截图：{{login_fail_shot}}", "level": "error"},
                        ),
                    ],
                ),
            ],
        },
    },
    {
        "id": "bp_desktop_notepad_uia_verify",
        "name": "Windows 记事本 · 动态写入 + OCR 回读闭环校验",
        "category": "桌面自动化",
        "difficulty": "零依赖 · 开箱即跑",
        "mode": "steps",
        "icon": "monitor",
        "summary": "零网络依赖的桌面自动化标杆：动态生成时间戳变量 → 启动记事本并置顶 → Ctrl+N 新建干净标签页（兼容 Win11 多标签记事本）→ 防输入法乱码写入中文内容 → 用 RapidOCR 回读窗口文字并校验是否成功落地。",
        "capabilities": ["动态表达式", "窗口激活与快捷键", "防乱码 Unicode", "OCR 回读校验"],
        "highlights": [
            "不依赖任何外网，点击「运行」即可在你的 Windows 桌面上完整跑通",
            "专门使用 Ctrl+N 新建页签，避免 Win11 记事本恢复旧会话导致内容混杂",
            "写入后用 ocr_read + condition_if(var_check) 做真正的结果闭环核验，而非只写入不管结果",
        ],
        "usage_tips": [
            "直接点击「运行」即可完整观看启动、写入与 OCR 回读核验流程",
            "适配企业微信/ERP/财税软件时，可把文本输入与校验替换为对应软件的控件树 (UIA) 操作",
        ],
        "companion_pool": None,
        "workflow": {
            "name": "案例04 · 桌面软件动态写入与 OCR 闭环核验",
            "description": "标准范例：启动记事本 + Ctrl+N 干净标签 + Unicode 中文写入 + RapidOCR 回读核验",
            "category": "标准案例",
            "tags": ["标准案例", "桌面自动化", "开箱即跑"],
            "mode": "steps",
            "variables": {
                "author": "Runfold",
                "department": "运营自动化组",
            },
            "settings": {**_DEFAULT_SETTINGS, "mouse_speed": 1.15, "default_delay_ms": 150, "timeout_sec": 120},
            "steps": [
                _step(
                    "bp4_s1",
                    "set_var",
                    "生成当前时间戳变量",
                    {
                        "key": "today_str",
                        "value": "__import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M')",
                        "is_expression": True,
                    },
                    comment="勾选 Python 表达式可计算日期、拼接字符串或处理变量",
                ),
                _step(
                    "bp4_s2",
                    "app_launch",
                    "启动 Windows 记事本",
                    {"target": "notepad.exe", "args": "", "wait_ms": 900},
                ),
                _step(
                    "bp4_s3",
                    "window_activate",
                    "等待记事本窗口出现并置顶",
                    {"title_pattern": "记事本|Notepad", "process_pattern": "Notepad", "timeout_sec": 8, "maximize": False},
                ),
                _step(
                    "bp4_s4",
                    "hotkey",
                    "新建空白标签页 (Ctrl+N)",
                    {"keys": "ctrl+n"},
                    delay_after_ms=260,
                    comment="兼容 Windows 11 多标签记事本，确保在全新空白页输入",
                ),
                _step(
                    "bp4_s5",
                    "text_input",
                    "Unicode 防乱码写入中文巡检单",
                    {
                        "text": "【Runfold 自动报告】\n时间：{{today_str}}\n执行人：{{author}}（{{department}}）\n状态：写入完成并待 OCR 核验\n",
                        "mode": "human_unicode",
                        "click_first": False,
                        "x": 0,
                        "y": 0,
                        "clear_before": False,
                        "press_enter": False,
                        "char_delay_ms": 16,
                        "restore_clipboard": True,
                    },
                    comment="使用 KEYEVENTF_UNICODE 引擎，无论当前中英文输入法都可稳定输入中文",
                ),
                _step(
                    "bp4_s6",
                    "wait",
                    "等待画面稳定后回读",
                    {"ms": 400, "smart_wait": False},
                ),
                _step(
                    "bp4_s7",
                    "ocr_read",
                    "RapidOCR 回读记事本窗口文字",
                    {"window_title": "记事本|Notepad", "save_to": "verify_text"},
                    comment="将当前记事本窗口内的文字识别出来用于结果核验",
                ),
                _step(
                    "bp4_s8",
                    "condition_if",
                    "校验是否包含已写入标识",
                    {
                        "cond_type": "var_check",
                        "var_name": "verify_text",
                        "op": "contains",
                        "target": "Runfold",
                    },
                    children=[
                        _step(
                            "bp4_t1",
                            "log_message",
                            "核验通过 · 记录成功日志",
                            {"message": "记事本写入与 OCR 闭环核验通过（{{today_str}}）", "level": "success"},
                        ),
                    ],
                    else_children=[
                        _step(
                            "bp4_e1",
                            "screenshot",
                            "未检测到预期内容 · 截屏留证",
                            {"window_title": "记事本|Notepad", "filename": "", "save_to": "notepad_err_shot"},
                        ),
                        _step(
                            "bp4_e2",
                            "log_message",
                            "回读校验未命中",
                            {"message": "OCR 回读结果未匹配预期关键字，截图：{{notepad_err_shot}}", "level": "warn"},
                        ),
                    ],
                ),
            ],
        },
    },
    {
        "id": "bp_http_health_patrol_alert",
        "name": "接口健康巡检 → 条件分支 → 异常手机端决策",
        "category": "巡检与告警",
        "difficulty": "零依赖 · 开箱即跑",
        "mode": "steps",
        "icon": "eye",
        "summary": "完整的无人值守服务巡检样板：调用 HTTP 接口探测状态 → 通过点号路径变量判断返回字段是否为 ok → 正常记录日志，异常时立即截屏并推送到手机端多选处置（重新刷新 / 人工接管 / 忽略）。",
        "capabilities": ["HTTP JSON 探测", "点号字段判断", "手机多选处置", "定时无人巡检"],
        "highlights": [
            "默认探测 Runfold 本地健康接口 http://127.0.0.1:18766/api/health，无需配置外网即可实跑",
            "示范 health_resp.status 点号路径取值 + 可视化 var_check 条件分支（告别手写复杂表达式）",
            "可直接在「定时触发」中设置每 10 分钟执行一次，遇异常才打扰手机",
        ],
        "usage_tips": [
            "把流程变量 health_url 改为你自己的业务接口地址即可直接用于生产巡检",
            "如要演示异常分支触发手机确认，可暂时把校验目标值 ok 改为 fail 后点击运行",
        ],
        "companion_pool": None,
        "workflow": {
            "name": "案例05 · 接口巡检与异常手机决策闭环",
            "description": "标准范例：HTTP 请求探测 + 点号字段校验 + 正常放行 / 异常截屏推手机多选",
            "category": "标准案例",
            "tags": ["标准案例", "接口巡检", "手机决策"],
            "mode": "steps",
            "variables": {
                "health_url": "http://127.0.0.1:18766/api/health",
            },
            "settings": {**_DEFAULT_SETTINGS, "show_hud": False},
            "steps": [
                _step(
                    "bp5_s1",
                    "http_request",
                    "请求目标健康检查接口",
                    {
                        "method": "GET",
                        "url": "{{health_url}}",
                        "headers": "{}",
                        "body": "",
                        "save_to": "health_resp",
                    },
                    comment="返回 JSON 会自动解析，后续可通过 {{health_resp.字段}} 直接引用",
                ),
                _step(
                    "bp5_s2",
                    "condition_if",
                    "校验接口返回 status 是否为 ok",
                    {
                        "cond_type": "var_check",
                        "var_name": "health_resp.status",
                        "op": "equals",
                        "target": "ok",
                    },
                    children=[
                        _step(
                            "bp5_t1",
                            "log_message",
                            "状态正常 · 记录巡检绿灯",
                            {"message": "巡检正常：{{health_url}} 返回 status={{health_resp.status}}", "level": "success"},
                        ),
                    ],
                    else_children=[
                        _step(
                            "bp5_e1",
                            "screenshot",
                            "截取当前异常现场画面",
                            {"window_title": "", "filename": "", "save_to": "alert_shot"},
                        ),
                        _step(
                            "bp5_e2",
                            "human_approval",
                            "📱 推送异常给手机端选择处置方式",
                            {
                                "title": "⚠ 接口巡检异常，请选择处置动作",
                                "prompt": "目标 {{health_url}} 返回异常（响应：{{health_resp}}），请点击处理选项",
                                "approval_type": "choice",
                                "capture_mode": "full_screen",
                                "options": ["重新尝试探测", "人工已接管排查", "忽略本次告警"],
                                "save_to": "patrol_decision",
                                "timeout_sec": 300,
                                "on_reject": "skip_remaining",
                            },
                        ),
                        _step(
                            "bp5_e3",
                            "log_message",
                            "记录手机端处置决定",
                            {"message": "异常已由手机端决策：{{patrol_decision}}（现场截图：{{alert_shot}}）", "level": "warn"},
                        ),
                    ],
                ),
            ],
        },
    },
    {
        "id": "bp_python_books_collector",
        "name": "Python 脚本实战：书店列表批量抽取 → 价格过滤 → 入池",
        "category": "Python 脚本",
        "difficulty": "开发者推荐 · 可直接运行",
        "mode": "script",
        "icon": "code",
        "summary": "真正具有工程参考价值的 Python 数字员工脚本：使用可见的 CDP 浏览器打开 books.toscrape.com，一次性注入 JS 提取当页全部书目价格与星级，在 Python 中按价格上限过滤后批量写入数据池。",
        "capabilities": ["可见 CDP 操控", "JS 批量结构化抽取", "Python 过滤清洗", "批量写入数据池"],
        "highlights": [
            "不再隐藏无头跑空壳，默认使用可见 CDP 真实浏览器方便调试与观察",
            "展示 eval_js 一次往返提取整页结构化数据，再结合 Python 逻辑过滤的高效范式",
            "采集结果直接 ctx.pool.push 写入「案例_脚本图书采集池」，供下游步骤流消费",
        ],
        "usage_tips": [
            "可直接点击「运行」测试脚本，几秒内即可看到过滤后的平价书目写入数据池",
            "在代码编辑器中可用右侧「网页拾取 / 取点」直接生成代码片段插入当前光标处",
        ],
        "companion_pool": {
            "name": "案例_脚本图书采集池",
            "description": "由 Python 脚本从 books.toscrape.com 抽取并按价格过滤后写入的数据池",
            "mode": "consume_once",
            "items": [],
        },
        "workflow": {
            "name": "案例06 · Python SDK 真实列表采集与过滤入池",
            "description": "标准范例：ctx.web 可见采集 + JS 批量结构化提取 + Python 价格过滤 + ctx.pool 批量写入",
            "category": "标准案例",
            "tags": ["标准案例", "Python脚本", "批量采集"],
            "mode": "script",
            "variables": {
                "target_url": "https://books.toscrape.com/",
                "max_price": 35.0,
                "output_pool": "案例_脚本图书采集池",
            },
            "settings": {**_DEFAULT_SETTINGS, "default_delay_ms": 120},
            "steps": [],
            "script_code": r'''# Runfold Python SDK 实战：网页批量结构化提取 + 清洗过滤 + 数据池沉淀
import datetime
import re

TARGET_URL = ctx.vars.get("target_url", "https://books.toscrape.com/")
MAX_PRICE = float(ctx.vars.get("max_price", 35.0))
OUTPUT_POOL = ctx.vars.get("output_pool", "案例_脚本图书采集池")

ctx.log(f"🚀 启动书目采集任务：{TARGET_URL}（筛选价格 <= £{MAX_PRICE}）")

# 1. 连接本机真实 Chrome (CDP)；若未启动会自动打开 9222 调试浏览器
ctx.web.connect(mode="cdp", channel="chrome", headless=False)
ctx.web.goto(TARGET_URL, wait_until="domcontentloaded")

# 2. 一次页面 JS 往返提取整页全部书籍卡片结构化数据（比逐个元素往返快得多）
books = ctx.web.eval_js("""
() => Array.from(document.querySelectorAll('article.product_pod')).map(card => {
    const a = card.querySelector('h3 a');
    const p = card.querySelector('p.price_color');
    const stock = card.querySelector('p.instock');
    return {
        title: a ? (a.getAttribute('title') || a.innerText || '').trim() : '',
        url: a ? a.href : '',
        price_text: p ? p.innerText.trim() : '',
        in_stock: stock ? /in stock/i.test(stock.innerText || '') : false,
    };
})
""") or []

ctx.log(f"📄 本页共扫描到 {len(books)} 本书，开始清洗并按价格筛选...")

# 3. Python 清洗与条件过滤
now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
matched = []
for b in books:
    m = re.search(r"([0-9]+(?:\.[0-9]+)?)", b.get("price_text", ""))
    price_val = float(m.group(1)) if m else 9999.0
    if b.get("in_stock") and price_val <= MAX_PRICE:
        matched.append({
            "title": b["title"],
            "price": price_val,
            "price_text": b["price_text"],
            "url": b["url"],
            "captured_at": now_str,
        })

# 4. 写入下游数据池
if matched:
    ctx.pool.push(OUTPUT_POOL, matched[:10])
    ctx.vars["collected_count"] = len(matched[:10])
    ctx.log(f"✅ 已筛选并写入 {len(matched[:10])} 条平价有货书籍至「{OUTPUT_POOL}」", level="success")
else:
    ctx.vars["collected_count"] = 0
    ctx.log("⚠ 未筛选到符合价格条件的书籍", level="warn")
''',
        },
    },
    {
        "id": "bp_ai_web_summary_pool",
        "name": "网页文本提取 → AI 大模型结构化摘要 → 数据池",
        "category": "AI 智能体",
        "difficulty": "高阶扩展 · 需配模型",
        "mode": "steps",
        "icon": "sparkles",
        "summary": "先通过网页自动化精准打开目标页面并提取正文文本，再交给 AI 大模型按严格 JSON Schema 提炼主题、要点与标签，最后自动归档至数据池，替代盲目全屏 OCR。",
        "capabilities": ["网页正文提取", "AI JSON 结构化", "数据池归档", "多模型兼容"],
        "highlights": [
            "OpenAI / DeepSeek / Gemini / 本地 Ollama 全协议兼容",
            "使用 web_extract 提取干净网页文本再喂给 ai_ask(expect_json=true)，准确率远高于全屏乱扫",
            "产出的 JSON 自动存入 {{ai_summary}} 并写入「案例_AI结构化提取库」",
        ],
        "usage_tips": [
            "运行前先在「系统设置 → AI 模型」填入 API Key（或配置本地 Ollama 地址）并测试连通性",
            "把 target_url 替换为你的目标文章/公告/查询结果页，即可一键结构化摘要并入库",
        ],
        "companion_pool": {
            "name": "案例_AI结构化提取库",
            "description": "存放 AI 大模型从网页正文中自动提炼出的 JSON 结构化摘要",
            "mode": "consume_once",
            "items": [],
        },
        "workflow": {
            "name": "案例07 · 网页正文采集与 AI 结构化入池",
            "description": "标准范例：打开目标网页 + 提取正文 + AI 大模型 JSON 结构化解析 + 写入数据池",
            "category": "标准案例",
            "tags": ["标准案例", "AI决策", "网页摘要"],
            "mode": "steps",
            "variables": {
                "target_url": "https://quotes.toscrape.com/",
            },
            "settings": {**_DEFAULT_SETTINGS},
            "steps": [
                _step(
                    "bp7_s1",
                    "web_connect",
                    "连接浏览器 (CDP)",
                    {"mode": "cdp", "cdp_url": "http://127.0.0.1:9222", "channel": "chrome", "headless": False},
                ),
                _step(
                    "bp7_s2",
                    "web_goto",
                    "打开待分析网页",
                    {"url": "{{target_url}}", "wait_until": "domcontentloaded", "timeout_ms": 30000},
                ),
                _step(
                    "bp7_s3",
                    "web_extract",
                    "提取页面主体文本内容",
                    {"selector": "body", "extract_type": "inner_text", "clean_mode": "trim", "save_to": "page_text", "timeout_ms": 10000},
                ),
                _step(
                    "bp7_s4",
                    "ai_ask",
                    "AI 大模型提炼结构化 JSON 摘要",
                    {
                        "prompt": "请阅读以下网页内容，提炼核心主题、3条关键摘要与分类标签，严格返回 JSON：{\"topic\": \"...\", \"summary\": [\"...\"], \"tags\": [\"...\"]}\n\n网页正文：\n{{page_text}}",
                        "system": "你是严谨的信息结构化抽取助手，只返回合法 JSON。",
                        "model": "",
                        "expect_json": True,
                        "save_to": "ai_summary",
                    },
                    comment="开启 expect_json 后，返回值自动解析为字典存入 {{ai_summary}}",
                ),
                _step(
                    "bp7_s5",
                    "pool_push",
                    "将结构化 JSON 写入数据池",
                    {"pool_name": "案例_AI结构化提取库", "value": "{{ai_summary}}"},
                ),
                _step(
                    "bp7_s6",
                    "log_message",
                    "输出 AI 结构化归档结果",
                    {"message": "已完成网页分析并入池：{{ai_summary}}", "level": "success"},
                ),
            ],
        },
    },
    {
        "id": "bp_vm_list_collection",
        "name": "桌面列表 · 虚拟机随机入口与条件采集",
        "category": "桌面自动化",
        "difficulty": "进阶定制",
        "mode": "steps",
        "icon": "monitor",
        "summary": "检索并打开桌面管理应用，逐项点击列表等待虚拟机就绪，随机切换业务入口后用智能等待与 OCR 读取结果，仅当符合正则条件时保存至数据池。",
        "capabilities": ["文件检索", "桌面列表 (UIA)", "随机入口", "条件正则入池"],
        "highlights": ["按界面就绪文字判断虚拟机是否加载完成", "随机入口支持防连续重复，交替覆盖多个入口", "正则校验结果合格后再入池，避免脏数据"],
        "usage_tips": [
            "在第一步填入真实管理软件目录与文件名，在流程变量中填写 vm_window，初次将 max_items 设为 1 试跑",
            "替换就绪文字、入口名称与返回按钮文字，并框选虚拟机内识别区域",
            "单条验证通过后再调大遍历上限",
        ],
        "companion_pool": {"name": "虚拟机采集结果", "description": "符合条件的列表项及入口和结果文本", "items": []},
        "workflow": {
            "name": "案例08 · 虚拟机入口与条件采集",
            "variables": {"vm_window": "虚拟机窗口"},
            "description": "按实际应用修改检索目录、窗口、列表、就绪文字和入口，验证后再批量运行。",
            "tags": ["标准案例", "桌面自动化", "条件采集"],
            "steps": [
                {"id": "bp8_find", "type": "file_search", "name": "检索并打开管理应用",
                 "params": {"directory": "", "pattern": "", "recursive": True, "mode": "unique",
                            "open_result": True, "timeout_sec": 30, "save_to": "file_path"}},
                {"id": "bp8_app", "type": "window_activate", "name": "等待管理应用并置顶",
                 "params": {"title_pattern": "管理应用窗口", "timeout_sec": 30}},
                {
                    "id": "bp8_list", "type": "loop_list", "name": "逐项打开虚拟机",
                    "comment": "请拾取目标列表，在处理规则中设置虚拟机加载后出现的文字及区域。",
                    "params": {"source_mode": "uia_items", "item_var": "source_row", "click_before_children": True,
                               "initial_wait_sec": 10, "after_click_mode": "smart", "ready_text": "选择入口",
                               "ready_window_title": "{{vm_window}}", "ready_exact": True,
                               "max_wait_ms": 120000, "max_items": 1, "dedupe": True, "auto_scroll": True, "on_item_error": "fail"},
                    "children": [
                        {"id": "bp8_choice", "type": "random_choice", "name": "选择业务入口",
                         "params": {"avoid_repeat": True, "save_to": "entry"},
                         "children": [
                             {"id": "bp8_a", "type": "ocr_click", "name": "入口一",
                              "params": {"query": "入口一", "window_title": "{{vm_window}}", "exact": True, "timeout_sec": 10}},
                             {"id": "bp8_b", "type": "ocr_click", "name": "入口二",
                              "params": {"query": "入口二", "window_title": "{{vm_window}}", "exact": True, "timeout_sec": 10}},
                         ]},
                        {"id": "bp8_wait", "type": "wait", "name": "等待结果页就绪",
                         "params": {"smart_wait": True, "ready_text": "处理完成", "ready_window_title": "{{vm_window}}",
                                    "ready_exact": True, "max_wait_ms": 60000}},
                        {"id": "bp8_read", "type": "ocr_read", "name": "识别本轮结果",
                         "comment": "建议框选结果区域，避免读入其他窗口或浮窗文字。",
                         "params": {"window_title": "{{vm_window}}", "save_to": "result_text", "clean_mode": "trim"}},
                        {"id": "bp8_if", "type": "condition_if", "name": "检查结果状态",
                         "params": {"cond_type": "var_check", "var_name": "result_text", "op": "regex", "target": r"状态\s*[:：]\s*合格"},
                         "children": [
                             {"id": "bp8_push", "type": "pool_push", "name": "保存符合条件的记录",
                              "params": {"pool_name": "虚拟机采集结果",
                                         "value": '{"来源":"{{source_row}}","入口":"{{entry.name}}","结果":"{{result_text}}"}'}},
                         ]},
                        {"id": "bp8_back", "type": "ocr_click", "name": "回到管理应用",
                         "comment": "替换为实际退出详情、返回列表的步骤。",
                         "params": {"query": "返回列表", "window_title": "{{vm_window}}", "exact": True, "timeout_sec": 10}},
                    ],
                },
            ],
        },
    },
    {
        "id": "bp_douyin_usedcar_ai_dm",
        "name": "抖音二手车线索搜寻 + 车型话术表 + AI 自主私信（混合范例）",
        "category": "AI 实战",
        "difficulty": "进阶 · AI 混合实战",
        "mode": "steps",
        "icon": "sparkles",
        "summary": "多维表驱动车型话术 + AI 视觉自主搜索今日发布用户并私信触达 + 人工扫码/滑块兜底 + 线索台账留档。",
        "capabilities": ["多维表格驱动", "AI 视觉探索", "话术微调", "风控人工兜底"],
        "highlights": [
            "多维表格与 AI 自主探索紧密联动：按目标车型循环查找今日发布用户并匹配专属话术",
            "ai_ask 结合每辆车型润色自然开场白，减少模板化风控风险",
            "内建登录与滑块验证码人工接管兜底，遇到风控安全暂停等待用户确认",
        ],
        "featured": False,
        "badge": "AI Agent + 多维表",
        "requires_real_network": True,
        "usage_tips": [
            "请先在「系统设置 → AI 模型」中配置支持视觉与工具调用的多模态模型（如 GPT-4o / Gemini）",
            "启动浏览器调试端口并提前扫码登录抖音网页版，再运行本流程",
            "风控提示：控制每日私信数量并保持较长等待间隔，遇到滑块/登录会通过人工接管兜底",
        ],
        "companion_pool": {
            "name": "案例_二手车目标车型与话术",
            "description": "维护要搜索的二手车目标车型与对应推销话术，支持循环复用",
            "mode": "cycle",
            "items": [
                {
                    "car_model": "二手思域",
                    "script": "你好，看到你今天刚发的思域车源信息，我们专收/置换高性价比精品思域，支持上门检测和当天打款，方便聊下车况和心理价位吗？",
                },
                {
                    "car_model": "二手雅阁",
                    "script": "你好，关注到你发布的雅阁车源，我们在本地收售中高端日系车，全程透明检测不压价，感兴趣的话可以发我个年份和公里数帮您估价。",
                },
            ],
        },
        "extra_pools": [
            {
                "name": "案例_抖音已触达线索台账",
                "description": "记录已尝试/已发送私信的用户与结果，避免重复打扰",
                "mode": "consume_once",
                "items": [],
            }
        ],
        "workflow": {
            "name": "案例09 · 抖音二手车 AI 自主搜索与话术私信",
            "description": "确定性骨架（CDP 浏览器 + 多维车型话术表 + 线索台账）结合 ai_ask 话术微调与 ai_agent 自主页面探索执行",
            "category": "AI 实战范例",
            "tags": ["AI Agent", "多维表格", "混合编排", "风控兜底"],
            "mode": "steps",
            "variables": {},
            "settings": {
                **_DEFAULT_SETTINGS,
                "human_level": "high",
                "stealth_level": "strict",
                "web_action_interval_ms": 1800,
                "web_action_limit": 80,
            },
            "steps": [
                _step(
                    "bp9_conn",
                    "web_connect",
                    "连接已登录的本机 Chrome",
                    {"mode": "cdp", "cdp_url": "http://127.0.0.1:9222", "channel": "chrome", "headless": False},
                ),
                _step(
                    "bp9_goto",
                    "web_goto",
                    "打开抖音搜索首页",
                    {"url": "https://www.douyin.com", "wait_until": "domcontentloaded", "timeout_ms": 30000},
                ),
                _step(
                    "bp9_loop",
                    "loop",
                    "遍历「二手车目标车型与话术」",
                    {"loop_mode": "data_pool", "pool_name": "案例_二手车目标车型与话术", "item_var": "row", "max_items": 10, "on_item_error": "continue_item"},
                    children=[
                        _step(
                            "bp9_ai_polish",
                            "ai_ask",
                            "微调自然口吻的车型话术",
                            {
                                "prompt": "请将下面这条二手车联系话术稍微润色成更像真实车主/车商的自然开场白（不超过60字，保留核心意思，不要生硬）：\n车型：{{row.car_model}}\n原话术：{{row.script}}",
                                "expect_json": False,
                                "save_to": "dm_text",
                            },
                        ),
                        _step(
                            "bp9_agent",
                            "ai_agent",
                            "AI 自主搜索今日用户并发送私信",
                            {
                                "goal": "1. 在抖音搜索「{{row.car_model}}」；2. 切换筛选为最新发布/一天内；3. 找到一条今天发布的真实车源视频，进入作者主页并打开私信窗口发送：{{dm_text}}；4. 如遇未登录或滑块验证码，请调用 ask_human 交由人工完成。",
                                "success_criteria": "已成功发出私信（或确认找到目标用户并完成私信发送状态），并在 data 中返回 target_user 字段",
                                "scope": "web",
                                "max_steps": 18,
                                "stagnation_limit": 3,
                                "allow_human_fallback": True,
                                "fail_if_unsuccessful": False,
                                "save_to": "agent_result",
                            },
                        ),
                        _step(
                            "bp9_log_pool",
                            "pool_push",
                            "记录触达结果到线索台账",
                            {
                                "pool_name": "案例_抖音已触达线索台账",
                                "value": '{"car_model":"{{row.car_model}}","success":"{{agent_result.success}}","summary":"{{agent_result.summary}}"}',
                            },
                        ),
                        _step(
                            "bp9_wait",
                            "wait",
                            "发送后拟人冷却间隔",
                            {"ms": 5000, "smart_wait": False},
                        ),
                    ],
                ),
            ],
        },
    },
    {
        "id": "bp_douyin_usedcar_deterministic_dm",
        "name": "抖音多车型搜索 → 筛选一天内 → 进主页私信审批发送（零 AI 双层循环）",
        "category": "网页自动化",
        "difficulty": "高阶实战 · 零 AI 确定性闭环",
        "mode": "steps",
        "icon": "globe",
        "summary": "纯确定性非 AI 实战范本：打开抖音自动检测是否需要登录（需登录则远程推送手机接管），无需登录则单轮遍历「车型配置清单」（车型 + 专属话术），搜索并悬停展开「筛选 → 一天内」，内层遍历前 5 条视频点进作者主页，自适应 1~2 次点击「私信」直至单人聊天输入框就绪，填入对应话术并支持手机审批放行发送，每条结束自动关闭主页新页签并退回视频列表。",
        "capabilities": ["登录态异步检测", "配置表整表一轮遍历", "双层循环自动清页签", "私信 1~2 次点击自适应"],
        "highlights": [
            "外层 loop(data_pool) 开启 single_pass 整表仅遍历一轮，每天重复运行不丢配置、不死循环",
            "内层 loop_list 使用 return_mode='auto' 自动关闭作者主页新标签页并退回搜索列表弹窗前状态，配合多列瀑布流视觉阅读顺序扫描前 5 条",
            "点击「私信」配置 until_selector 锁定单人聊天输入框：点 1 下直接出聊天框则立即放行，若第 1 下仅滑出消息列表则自动补点第 2 下",
            "富文本 contenteditable 私信框自动走真实按键序列激活发送态，配合 human_approval(on_reject='skip_item') 实现审批发送或拒绝跳过单人",
        ],
        "featured": True,
        "badge": "零 AI · 双层循环",
        "requires_real_network": True,
        "usage_tips": [
            "全程无需配置任何大模型 API Key，100% 依靠确定性 DOM 与状态收敛引擎执行",
            "在流程顶部「变量」里可直接修改：time_filter（一天内/一周内）、card_keywords（筛选词，逗号分隔，留空则不筛选）、comment_text（评论内容），无需逐个改步骤",
            "可在「审批与数据池 → 案例_车型配置清单」中自由维护搜索车型与对应车型话术（循环复用模式）",
            "默认在发送前推送当前视频页截图与文本供审批；后续无需确认时，在审批步骤开启「自动放行」即可全自动运行",
        ],
        "companion_pool": {
            "name": "案例_车型配置清单",
            "description": "配置型数据池（循环复用）：每行包含搜索车型关键词与该车型对应的私信话术",
            "mode": "cycle",
            "items": [
                {
                    "car_model": "22年本田思域原版原漆",
                    "script": "老板您好，看到您今天刚发的22款思域视频，车还在吗？方便发下具体公里数和底价吗？合适我直接过去看车。",
                },
                {
                    "car_model": "23年大众迈腾330豪华",
                    "script": "您好，刷到您今天发布的23年迈腾330车源，请问是个人一手原版原漆吗？诚心收/买，方便私聊下车况吗？",
                },
            ],
        },
        "extra_pools": [
            {
                "name": "案例_已私信用户台账",
                "description": "跨视频/跨车型/跨天作者去重台账：自动记录已私信过的作者主页路径（/user/MS4w...），彻底防止重复私信同一账号",
                "mode": "consume_once",
                "items": [],
            },
            {
                "name": "案例_已审批卡片台账",
                "description": "卡片级去重台账：凡是经过人工审批（无论批准或拒绝）或已处理的视频卡片均自动记入，后续运行直接跳过不再重复点开与审批",
                "mode": "consume_once",
                "items": [],
            },
        ],
        "workflow": {
            "name": "案例10 · 抖音多车型搜索与今日视频私信（零 AI 双层循环）",
            "description": "不使用任何 AI 步骤：异步登录态检测与远程接管 + 配置池单轮遍历 + 悬停筛选一天内 + 前5条视频进主页自适应点开单人私信并审批发送",
            "category": "标准案例",
            "tags": ["标准案例", "零AI", "双层循环", "抖音实战"],
            "mode": "steps",
            "variables": {
                "douyin_home": "https://www.douyin.com/",
                "time_filter": "一天内",
                "card_keywords": "精品,原版原漆",
                "comment_text": "私聊了",
            },
            "settings": {
                **_DEFAULT_SETTINGS,
                "human_level": "high",
                "stealth_level": "balanced",
                "web_action_interval_ms": 1200,
                "interruption_rules": [
                    {"kind": "web_text", "value": "请完成下列验证后继续", "window": ""},
                    {"kind": "web_text", "value": "接收短信验证码", "window": ""},
                    {"kind": "web_text", "value": "为确保是本人操作", "window": ""},
                    {"kind": "web_text", "value": "请进行安全验证", "window": ""},
                ],
            },
            "steps": [
                _step(
                    "bp10_s1",
                    "web_connect",
                    "连接本机真实浏览器 (CDP)",
                    {
                        "mode": "cdp",
                        "cdp_url": "http://127.0.0.1:9222",
                        "channel": "chrome",
                        "headless": False,
                        "window_state": "maximized",
                    },
                    comment="复用本机浏览器 Cookie 与真实指纹；未启动调试端口时自动拉起持久化实例",
                ),
                _step(
                    "bp10_s2",
                    "web_goto",
                    "打开抖音首页",
                    {"url": "{{douyin_home}}", "wait_until": "domcontentloaded", "timeout_ms": 30000},
                ),
                _step(
                    "bp10_s3",
                    "condition_if",
                    "检测是否弹出登录框或处于未登录态（观察 2.5 秒）",
                    {
                        "cond_type": "web_element",
                        "selector": '#login-full-panel, .dy-account-close, [id*="login-panel"], header button:has-text("登录")',
                        "match_mode": "visible",
                        "wait_ms": 2500,
                        "within_current_card": False,
                        "negate": False,
                    },
                    comment="仅当登录框/登录按钮真实可见时才触发远程协助，忽略页面隐藏的登录模板 DOM",
                    children=[
                        _step(
                            "bp10_login_assist",
                            "human_approval",
                            "推送远程协助：请扫码或验证码登录抖音",
                            {
                                "title": "抖音需要登录，请接管屏幕完成登录",
                                "prompt": "请在手机端点击「立即接管当前屏幕」完成扫码或短信登录，登录成功后点「完成并继续」",
                                "approval_type": "remote_takeover",
                                "capture_mode": "full_screen",
                                "allow_takeover": True,
                                "timeout_sec": 600,
                                "on_reject": "skip_remaining",
                                "save_to": "login_assist",
                            },
                        ),
                    ],
                ),
                _step(
                    "bp10_s4",
                    "loop",
                    "外层循环：遍历「案例_车型配置清单」（整表一轮）",
                    {
                        "loop_mode": "data_pool",
                        "pool_name": "案例_车型配置清单",
                        "single_pass": True,
                        "item_var": "row",
                        "max_items": 50,
                        "on_item_error": "continue_item",
                    },
                    comment="single_pass=True 确保循环复用表里的每个车型在本轮运行中恰好执行一次即停",
                    children=[
                        _step(
                            "bp10_c1",
                            "web_goto",
                            "回到抖音首页准备搜索当前车型",
                            {"url": "{{douyin_home}}", "wait_until": "domcontentloaded", "timeout_ms": 30000},
                        ),
                        _step(
                            "bp10_c2",
                            "web_input",
                            "输入搜索车型并回车",
                            {
                                "selector": '[data-e2e="searchbar-input"]',
                                "selector_candidates": [
                                    'input[placeholder*="搜索你感兴趣的内容"]',
                                    'header input[type="text"]',
                                ],
                                "text": "{{row.car_model}}",
                                "input_mode": "type",
                                "clear_before": True,
                                "press_enter": True,
                                "delay_ms": 40,
                                "timeout_ms": 12000,
                            },
                        ),
                        _step(
                            "bp10_c3",
                            "web_wait",
                            "等待搜索结果页筛选栏就绪",
                            {
                                "selector": 'span:text-is("筛选"), [data-e2e="search-filter-btn"]',
                                "state": "visible",
                                "timeout_ms": 15000,
                            },
                        ),
                        _step(
                            "bp10_c4",
                            "web_click",
                            "悬停展开「筛选」面板（直至「{{time_filter}}」可见）",
                            {
                                "selector": 'span:text-is("筛选")',
                                "selector_candidates": ['[data-e2e="search-filter-btn"]', 'div:has-text("筛选") >> nth=-1'],
                                "action": "hover",
                                "until_selector": 'span:text-is("{{time_filter}}")',
                                "until_state": "visible",
                                "until_timeout_ms": 1800,
                                "until_attempts": 3,
                                "timeout_ms": 10000,
                            },
                            comment="采用悬停展开避免点击二次收起，并轮询确认筛选选项已渲染可见；修改变量 time_filter 即可切换一周内/半年内",
                        ),
                        _step(
                            "bp10_c5",
                            "web_click",
                            "点击筛选「{{time_filter}}」数据",
                            {
                                "selector": 'span:text-is("{{time_filter}}")',
                                "timeout_ms": 8000,
                            },
                        ),
                        _step(
                            "bp10_c6",
                            "wait",
                            "等待今日筛选结果列表重新加载落定",
                            {"ms": 1500, "smart_wait": False},
                            comment="留出前端筛选防抖与新卡片替换窗口，避免扫到未筛选前的旧卡片",
                        ),
                        _step(
                            "bp10_c7",
                            "loop_list",
                            "内层循环：筛选「精品/原版原漆」并遍历前 5 条视频卡片",
                            {
                                "source_mode": "web_cards",
                                "selector": 'div[id^="waterfall_item_"]:has(img), div[id^="waterfall_item_"]:has(video), [data-e2e="scroll-list"] > li:has(img), ul[data-e2e*="search"] > li:has(img)',
                                "item_var": "video_card",
                                "click_before_children": True,
                                "after_click_wait_ms": 900,
                                "save_snapshot_to": "video_snapshot",
                                "filter": {
                                    "enabled": True,
                                    "logic": "all",
                                    "conditions": [
                                        {"field": "text", "op": "contains_any", "value": "{{card_keywords}}"},
                                    ],
                                },
                                "dedupe": True,
                                "dedupe_pool": "案例_已审批卡片台账",
                                "dedupe_field": "item_key",
                                "auto_scroll": True,
                                "scroll_delta_y": 650,
                                "scroll_wait_ms": 1100,
                                "max_items": 5,
                                "on_item_error": "continue_item",
                                "return_mode": "auto",
                            },
                            comment="仅命中标题/文本包含「精品」或「原版原漆」的卡片；点开视频弹窗后自动截取视频页画面到 video_snapshot 供审批展示；每条结束后自动关闭弹窗退回搜索网格",
                            children=[
                                _step(
                                    "bp10_v1a",
                                    "web_click",
                                    "点击右侧作者头像展开「TA的作品」（已展开则自动跳过）",
                                    {
                                        "selector": '//a[contains(@href, "/user/MS4w") and .//img]',
                                        "selector_candidates": [
                                            '[data-e2e="feed-video-avatar"]',
                                            '[data-e2e="video-player-avatar"]',
                                            'span:text-is("TA的作品")',
                                        ],
                                        "action": "click",
                                        "until_selector": '//a[contains(@href, "/user/MS4w") and not(.//img) and ancestor::*[position()<=5][contains(., "粉丝") and contains(., "获赞")]]',
                                        "until_state": "visible",
                                        "until_timeout_ms": 2500,
                                        "until_attempts": 2,
                                        "timeout_ms": 10000,
                                    },
                                    comment="视频弹窗中点击作者头像会展开右侧「TA的作品」抽屉；若抽屉本来已展开，until_selector 幂等校验会直接放行，不会误点收起",
                                ),
                                _step(
                                    "bp10_v1b",
                                    "web_click",
                                    "点击「TA的作品」顶部作者名称进入用户主页（自动切新页签）",
                                    {
                                        "selector": '//a[contains(@href, "/user/MS4w") and not(.//img) and ancestor::*[position()<=5][contains(., "粉丝") and contains(., "获赞")]]',
                                        "selector_candidates": [
                                            '//a[contains(@href, "/user/MS4w") and contains(., "@") and ancestor::*[position()<=5][contains(., "粉丝")]]',
                                            '[data-e2e="video-detail-author"] a[href*="/user/MS4w"]',
                                            'a[href*="/user/MS4w"]:has-text("@") >> nth=-1',
                                        ],
                                        "timeout_ms": 10000,
                                    },
                                    comment="精准命中右侧「TA的作品」顶部的作者名称链接（位于粉丝/获赞上方），点击后弹出作者主页新标签页并自动切换",
                                ),
                                _step(
                                    "bp10_v1c",
                                    "web_extract",
                                    "提取作者唯一主页标识（用于跨视频/跨车型去重）",
                                    {
                                        "selector": "",
                                        "extract_type": "page_path",
                                        "save_to": "author_key",
                                        "precondition": {
                                            "kind": "web_url",
                                            "value": "/user/MS4w",
                                            "timeout_sec": 10,
                                            "on_fail": "retry_prev",
                                        },
                                    },
                                    comment="自动提取去掉参数后的规范作者路径（/user/MS4w...），同一作者发多条视频也能精准识别",
                                ),
                                _step(
                                    "bp10_v1d",
                                    "pool_find",
                                    "查询「案例_已私信用户台账」判重",
                                    {
                                        "pool_name": "案例_已私信用户台账",
                                        "field_key": "author_url",
                                        "op": "eq",
                                        "value": "{{author_key}}",
                                        "save_to": "already_dmed",
                                    },
                                ),
                                _step(
                                    "bp10_v1e",
                                    "condition_if",
                                    "若该作者已私信过则直接跳过（杜绝重复私信）",
                                    {
                                        "cond_type": "var_check",
                                        "var_name": "already_dmed_found",
                                        "op": "equals",
                                        "target": "True",
                                    },
                                    children=[
                                        _step(
                                            "bp10_v1e_log",
                                            "log_message",
                                            "记录跳过已私信作者",
                                            {"message": "⏭ 作者 {{author_key}} 已在台账中，跳过避免重复私信", "level": "info"},
                                        ),
                                        _step(
                                            "bp10_v1e_skip",
                                            "loop_control",
                                            "跳过当前视频继续下一条",
                                            {"action": "continue"},
                                        ),
                                    ],
                                ),
                                _step(
                                    "bp10_v2",
                                    "web_click",
                                    "点击用户主页「私信」（直至单人聊天输入框出现，未出现自动补点）",
                                    {
                                        "selector": 'button:has-text("私信")',
                                        "selector_candidates": [
                                            '[data-e2e="user-detail"] button:has-text("私信")',
                                            'span:text-is("私信")',
                                        ],
                                        "action": "click",
                                        "until_selector": '[data-e2e="im-input"] [contenteditable="true"], .public-DraftEditor-content[contenteditable="true"], [role="textbox"][contenteditable="true"], div[contenteditable="true"], textarea[placeholder*="发送消息"]',
                                        "until_state": "visible",
                                        "until_timeout_ms": 2400,
                                        "until_attempts": 3,
                                        "timeout_ms": 12000,
                                        "precondition": {
                                            "kind": "web_url",
                                            "value": "/user/MS4w",
                                            "timeout_sec": 10,
                                            "on_fail": "retry_prev",
                                        },
                                    },
                                    comment="前置条件锁定已进入目标作者主页（/user/MS4w）；自适应 1~2 次点击「私信」直至单人聊天输入框就绪",
                                ),
                                _step(
                                    "bp10_v3",
                                    "web_input",
                                    "填入当前车型专属话术（暂不回车发送）",
                                    {
                                        "selector": '[data-e2e="im-input"] [contenteditable="true"]',
                                        "selector_candidates": [
                                            '.public-DraftEditor-content[contenteditable="true"]',
                                            '[role="textbox"][contenteditable="true"]',
                                            'div[contenteditable="true"]',
                                            'textarea[placeholder*="发送消息"]',
                                        ],
                                        "text": "{{loops.0.row.script}}",
                                        "input_mode": "type",
                                        "clear_before": True,
                                        "press_enter": False,
                                        "delay_ms": 28,
                                        "timeout_ms": 10000,
                                        "precondition": {
                                            "kind": "web_url",
                                            "value": "/user/MS4w",
                                            "timeout_sec": 6,
                                            "on_fail": "fail",
                                        },
                                    },
                                    comment="通过 {{loops.0.row.script}} 安全读取外层车型循环的专属话术，富文本编辑器自动以真实按键输入激活发送按钮",
                                ),
                                _step(
                                    "bp10_v4",
                                    "human_approval",
                                    "私信与评论前审批确认（附当前视频页截图与文本，可切换自动放行）",
                                    {
                                        "title": "确认发送私信并评论？（车型：{{loops.0.row.car_model}}）",
                                        "prompt": "【当前视频内容】\n{{video_card}}\n\n【待发送私信话术】\n{{loops.0.row.script}}\n\n确认无误点「批准」即发送私信并回视频页评论「私聊了」；若无需联系点「拒绝」跳过此人。后续可直接开启「自动放行」或禁用本步骤实现全自动运行。",
                                        "approval_type": "confirm",
                                        "capture_mode": "saved_image",
                                        "image_file": "{{video_snapshot}}",
                                        "allow_takeover": True,
                                        "auto_approve": False,
                                        "timeout_sec": 300,
                                        "on_reject": "skip_item",
                                        "save_to": "dm_confirm",
                                    },
                                ),
                                _step(
                                    "bp10_v5",
                                    "web_input",
                                    "审批通过：在私信框回车发送话术",
                                    {
                                        "selector": '[data-e2e="im-input"] [contenteditable="true"]',
                                        "selector_candidates": [
                                            '.public-DraftEditor-content[contenteditable="true"]',
                                            '[role="textbox"][contenteditable="true"]',
                                            'div[contenteditable="true"]',
                                            'textarea[placeholder*="发送消息"]',
                                        ],
                                        "text": "",
                                        "input_mode": "type",
                                        "clear_before": False,
                                        "press_enter": True,
                                        "timeout_ms": 8000,
                                    },
                                    comment="若实测期仅希望验证到填好话术而不真实发出，将此步骤设为「禁用」即可",
                                ),
                                _step(
                                    "bp10_v5b",
                                    "pool_push",
                                    "写入「案例_已私信用户台账」（永久防重复私信）",
                                    {
                                        "pool_name": "案例_已私信用户台账",
                                        "cells": {
                                            "author_url": "{{author_key}}",
                                            "car_model": "{{loops.0.row.car_model}}",
                                            "video_title": "{{video_card}}",
                                            "status": "已私信",
                                        },
                                    },
                                    comment="发送私信后立即登记作者唯一路径，跨视频、跨车型与跨天定时运行绝不重复私信",
                                ),
                                _step(
                                    "bp10_v6",
                                    "wait",
                                    "私信发送后拟人停留",
                                    {"ms": 1200, "smart_wait": False},
                                ),
                                _step(
                                    "bp10_v7",
                                    "web_switch_tab",
                                    "关闭作者主页标签页，回到当前视频页",
                                    {"match": "", "new_url": "", "close_current": True},
                                    delay_after_ms=450,
                                    comment="关闭私信页签后自动切回原视频弹窗页，准备发表评论",
                                ),
                                _step(
                                    "bp10_v8",
                                    "web_click",
                                    "切换到视频「评论」面板（直至「留下你的精彩评论吧」可见）",
                                    {
                                        "selector": 'span:text-is("评论")',
                                        "selector_candidates": [
                                            'div[role="tab"]:has-text("评论")',
                                            '[data-e2e="feed-comment-icon"]',
                                            'div:text-is("评论")',
                                        ],
                                        "action": "click",
                                        "until_selector": '[data-e2e="comment-input"], .comment-input-inner-container, :text("留下你的精彩评论吧"), :text("全部评论")',
                                        "until_state": "visible",
                                        "until_timeout_ms": 2200,
                                        "until_attempts": 3,
                                        "timeout_ms": 10000,
                                    },
                                    comment="仅以右侧评论区专属特征（留下你的精彩评论吧 / 全部评论）判就绪，绝不会误匹配左下角弹幕输入框而跳过切换",
                                ),
                                _step(
                                    "bp10_v9",
                                    "web_input",
                                    "在当前视频评论区发送「{{comment_text}}」",
                                    {
                                        "selector": '[data-e2e="comment-input"] [contenteditable="true"]',
                                        "selector_candidates": [
                                            '.comment-input-inner-container [contenteditable="true"]',
                                            '//div[contains(., "留下你的精彩评论吧") and not(contains(., "发一条友好的弹幕"))]//div[@contenteditable="true"]',
                                            ':text("留下你的精彩评论吧")',
                                            '//div[contains(., "全部评论")]//div[@contenteditable="true"]',
                                        ],
                                        "text": "{{comment_text}}",
                                        "input_mode": "type",
                                        "clear_before": False,
                                        "press_enter": True,
                                        "delay_ms": 35,
                                        "timeout_ms": 10000,
                                    },
                                    comment="严格限定右侧评论输入框（排除左下角弹幕框），点击后向焦点富文本编辑器真实键入并完整性自检后回车发送",
                                ),
                                _step(
                                    "bp10_v9b",
                                    "condition_if",
                                    "检测评论后是否弹出短信/安全验证（观察 1.8 秒）",
                                    {
                                        "cond_type": "web_element",
                                        "selector": ':text("接收短信验证码"), :text("为确保是本人操作"), :text("请完成下列验证后继续"), input[placeholder*="请输入验证码"]',
                                        "match_mode": "visible",
                                        "wait_ms": 1800,
                                        "within_current_card": False,
                                        "negate": False,
                                    },
                                    comment="评论发送后若触发「接收短信验证码」等安全验证弹窗，立即推送远程接管屏幕供人工完成验证",
                                    children=[
                                        _step(
                                            "bp10_v9b_takeover",
                                            "human_approval",
                                            "评论触发短信/安全验证：请人工接管屏幕完成验证",
                                            {
                                                "title": "评论触发短信验证码，请接管屏幕完成验证",
                                                "prompt": "请在手机端点击「立即接管当前屏幕」完成短信验证码或安全验证（确认评论发出后点「完成并继续」）",
                                                "approval_type": "remote_takeover",
                                                "capture_mode": "full_screen",
                                                "allow_takeover": True,
                                                "timeout_sec": 600,
                                                "on_reject": "skip_item",
                                                "save_to": "comment_verify_assist",
                                            },
                                        ),
                                    ],
                                ),
                                _step(
                                    "bp10_v10",
                                    "wait",
                                    "评论发送后拟人停留（随后自动关闭视频弹窗进下一条）",
                                    {"ms": 1200, "smart_wait": False},
                                ),
                            ],
                        ),
                    ],
                ),
                _step(
                    "bp10_s5",
                    "log_message",
                    "全部车型搜索与私信流程完成",
                    {"message": "「案例_车型配置清单」所有车型的前 5 条今日视频私信触达已执行完毕", "level": "success"},
                ),
            ],
        },
    },
]


def _ensure_pool(cp: dict[str, Any]) -> tuple[bool, str]:
    pool_name = cp["name"]
    existing_pool = db.get_pool(pool_name, include_items=False)
    if existing_pool:
        return False, pool_name
    db.create_pool(
        DataPoolCreate(
            name=pool_name,
            description=cp.get("description", ""),
            mode=cp.get("mode", "consume_once"),
            initial_items=cp.get("items") or [],
        )
    )
    return True, pool_name


def _install_one(bp: dict[str, Any]) -> dict[str, Any]:
    pool_created = False
    pool_name = ""
    cp = bp.get("companion_pool")
    if cp:
        pool_created, pool_name = _ensure_pool(cp)
    for ep in bp.get("extra_pools") or []:
        _ensure_pool(ep)

    wf_spec = bp["workflow"]
    wf_create = WorkflowCreate(
        name=wf_spec["name"],
        description=wf_spec.get("description", ""),
        category=wf_spec.get("category", "标准案例"),
        tags=wf_spec.get("tags", []),
        mode=wf_spec.get("mode", "steps"),
        steps=[WorkflowStep(**s) for s in (wf_spec.get("steps") or [])],
        script_code=wf_spec.get("script_code", ""),
        variables=wf_spec.get("variables") or {},
        settings=WorkflowSettings(**(wf_spec.get("settings") or {})),
    )
    created = db.create_workflow(wf_create)
    return {
        "workflow": created.model_dump(),
        "pool_created": pool_created,
        "pool_name": pool_name,
    }


@router.get("")
def list_blueprints():
    return STANDARD_BLUEPRINTS


@router.post("/install-all")
def install_all_blueprints():
    existing_names = {w.name for w in db.list_workflows()}
    installed = []
    skipped = []
    for bp in STANDARD_BLUEPRINTS:
        if bp["workflow"]["name"] in existing_names:
            skipped.append(bp["workflow"]["name"])
            continue
        installed.append(_install_one(bp))
    return {"installed": installed, "skipped": skipped, "count": len(installed)}


@router.post("/{blueprint_id}/install")
def install_blueprint(blueprint_id: str):
    bp = next((b for b in STANDARD_BLUEPRINTS if b["id"] == blueprint_id), None)
    if not bp:
        raise HTTPException(status_code=404, detail="标准案例不存在")
    return _install_one(bp)
