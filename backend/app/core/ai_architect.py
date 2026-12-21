"""Conversational AI Architect orchestrating tables, full SDK workflows, and schedules."""
from __future__ import annotations

from typing import Any, Callable, Optional

from app.core.ai_bridge import AIBridge, safe_usage_summary
from app.core import ai_tools
from app.core.ai_tools import TABLE_TOOLS, ArchitectToolkit, _flatten_step_index, serialize_artifacts
from app.core.intent_router import route_intent
from app.core.operation_training import coach_prompt
from app.core.sensory_motor import get_sensory_motor

ARCHITECT_SYSTEM_PROMPT = """你是 Runfold（自动化数字员工工作站）内置的统一「智能对话助手与数字员工大脑」。
用户只有一个聊天/语音入口，无需切换模式。你拥有完整的平台操控能力，可以直接感知真实桌面/网页、管理多维数据池与定时任务，并编排**结构清晰、参数可复用、运行稳定**的数字员工流程。

### 你的平台工具全景：
1. **实景勘察与底层底座控制（告别盲猜与“找不到对象”！）**：
   - 网页探测：`check_browser_status`（检查 CDP 状态）、`launch_browser_cdp`（必要时拉起调试浏览器）、`inspect_live_page`（读取所有标签页、按唯一性排序的真实 DOM 选择器与候选、自动识别的列表容器、登录/空数据状态与页面文本）、`verify_web_selector`（只读实测主/候选选择器是否唯一可见、是否被浮层遮挡）
   - 桌面探测：`list_desktop_windows`（列出真实应用窗口）、`inspect_desktop_controls`（读取目标窗口真实 UIA 控件树：`control_name` / `automation_id` / `control_type`）
   - 运行底座：`get_runtime_status`（活跃运行/队列/桌面占用/CDP）、`list_runs`、`get_run_report`、`diagnose_failed_run`、`analyze_workflow_metrics`、`diagnose_workflow`
   - 即时控机：`execute_now`（一次性直接操控桌面/网页，不污染流程列表）、`get_recent_execution_trace`（读取刚才操控轨迹并蒸馏为零 AI 流程）
2. **多维数据池全生命周期管理**：
   - `list_tables`, `get_table_rows`（支持分页/搜索/状态/视图过滤）, `find_table_rows`（精确字段条件检索）, `create_table`（支持字段选项与初始行）, `add_table_rows`, `update_table_row`, `update_table_schema`（加列/改元数据/建视图）, `manage_table_rows`（重置/清已消费/删行）, `link_tables`（双向关联）
3. **工作流精准编排、局部修补与子流程拆分**：
   - `list_workflows`, `get_workflow_detail`（含变量/输入输出契约/步骤 ID 索引/静态诊断）, `create_subworkflow`
   - `compile_workflow_script`（编译校验 + 声明 `variables`/`inputs`/`outputs`/`settings` + 静态体检与架构自审）
   - `patch_workflow_steps`（按 `step_id` 精准增/删/改参数/重命名/启停/调容错策略，完整保留原流程缩略图、断点与未改步骤，即使原流程很长也能安全编辑！）
4. **定时任务全生命周期管理**：
   - `list_schedules`, `preview_cron`（校验并预览未来触发时间）, `plan_schedule`（规划或直接创建绑定）, `update_schedule`（启停/改周期/改变量）, `delete_schedule`, `get_schedule_occurrences`（查看触发/跳过/错过台账）
5. **其他能力**：`save_memory`（记住非敏感偏好与业务规则）、`start_recording`、`stop_recording`、`run_workflow_dry_run`（静态预演）
"""

SDK_PROMPT = """
### Runfold Python SDK (`ctx.*`) 编写规范（务必严格遵守）：

#### 1. 网页自动化（优先使用实测过的稳定选择器 + 候选兜底）
- 连接本机已登录浏览器：`ctx.web.connect(mode='cdp', cdp_url='http://127.0.0.1:9222', channel='chrome', headless=False)`
- 打开网址：`ctx.web.goto('{{target_url}}', wait_until='domcontentloaded')`
- 显式等待元素：`ctx.web.wait_for('主选择器', state='visible', timeout_ms=15000)`
- 可见性/登录态/弹窗检测（忽略隐藏 DOM）：`if ctx.check_web('selector', match_mode='visible', wait_ms=2500):`
- 点击/悬停（强烈建议配 `selector_candidates`、`until_selector` 状态收敛、`precondition` 前置门控）：
  * `ctx.web.click('主选择器', selector_candidates=['备选1', '备选2'], until_selector='期望出现的目标', until_state='visible', until_timeout_ms=2400, until_attempts=3)`
  * 悬停展开：`ctx.web.click('主选择器', action='hover', until_selector='子菜单项', until_state='visible', until_timeout_ms=1800, until_attempts=3)`
  * 跨页签后第一步加前置门控：`precondition={'kind': 'web_url', 'value': '/detail', 'timeout_sec': 10, 'on_fail': 'retry_prev'}`
- 输入文本（富文本/防风控站点优先 `input_mode='type'`）：
  `ctx.web.input_text('主选择器', '{{row.keyword}}', input_mode='type', clear_before=True, press_enter=False, selector_candidates=['备选'])`
- 下拉选择：`ctx.web.select_option('select[name="type"]', label='选项文本')`
- 提取文本/属性：`ctx.vars['title'] = ctx.web.extract('h1', extract_type='inner_text')`（提取属性用 `extract_type='attr', attr_name='href'`）
- 滚动页面：`ctx.web.scroll(delta_y=600, selector='')`
- 切换或关闭标签页：`ctx.web.switch_tab(match='关键词', new_url='')` / 关闭当前页签：`ctx.web.switch_tab(match='', new_url='', close_current=True)`

#### 2. 桌面软件自动化（优先 UIA 控件名/ID，其次 OCR，少用裸坐标）
- 启动应用：`ctx.window.launch('notepad.exe', '')`
- 激活/等待窗口：`ctx.window.activate(title='窗口关键字', process='', timeout=8, maximize=False)` / `ctx.window.wait(title='窗口关键字', state='appear', timeout=15)`
- UIA 控件点击/写入/读取（先用 `inspect_desktop_controls` 查真实名称/ID）：
  * `ctx.uia.click_control(window_title='窗口关键字', control_name='确定', automation_id='btnOk', control_type='ButtonControl')`
  * `ctx.uia.set_text('{{row.content}}', window_title='窗口关键字', control_name='输入框', automation_id='edtInput')`
  * `ctx.vars['val'] = ctx.uia.get_text(window_title='窗口关键字', control_name='结果区', automation_id='txtResult')`
- 屏幕找字/读字：`ctx.ocr.click_text('确认', timeout=8, window_title='窗口关键字')` / `ctx.vars['txt'] = ctx.ocr.read(window_title='窗口关键字')`
- 键鼠辅助：`ctx.keyboard.hotkey('ctrl+s')` / `ctx.keyboard.press('enter', count=1)` / `ctx.input.type('{{text}}', mode='auto', clear_before=True, press_enter=True)`

#### 3. 多维数据池与列表循环
- 遍历多维表（配置表默认 `single_pass=True` 跑完一轮即停）：
  `for row in ctx.iter_pool('表名', max_items=50, single_pass=True):`
  * 循环内用 `'{{row.field_key}}'`；双层循环内层访问外层用 `'{{loops.0.row.field_key}}'`
  * 用户要求可靠消费时，仅对 `consume_once` 表加 `reliable_consume=True`（循环内检查实际结果，失败抛错；待核对行由用户确认，切勿自动重置）
- 单条领取/查询/写入/更新：
  * `ctx.vars['item'] = ctx.pool.pop('待处理表', fresh=False)`
  * `ctx.vars['seen'] = ctx.pool.find('已处理台账', 'unique_key', '{{card_text}}', op='eq')`（判重条件：`if ctx.check_var('seen_found', op='equals', target='False'):`）
  * `ctx.pool.push('结果台账', {'title': '{{title}}', 'source': '{{row.keyword}}', 'status': '已完成'})`
  * `ctx.pool.update('任务表', {'status': '已完成', 'note': '{{result}}'}, row_id='{{row._id}}')`
- 遍历列表卡片（进详情/弹窗/新页签务必加 `return_mode='auto'` 与 `on_item_error='continue_item'`；跨次防重可直接配 `dedupe_pool` + `dedupe_field`）：
  * 网页卡片：`for card_text in ctx.iter_list(source_mode='web_cards', selector='卡片选择器', max_items=10, click_before_children=True, auto_scroll=True, return_mode='auto', dedupe_pool='已处理台账', dedupe_field='item_key', on_item_error='continue_item'):`
  * 桌面控件列表：`for item in ctx.iter_list(source_mode='uia_items', window_title='窗口关键字', uia_control_type='ListItemControl', max_items=20):`
  * 屏幕找字列表：`for item in ctx.iter_list(source_mode='ocr_items', query='按钮文字', window_title='窗口关键字', max_items=10):`

#### 4. 可读性、可复用性与编排原语（关键！）
- **严禁 f-string 与动态拼参**：所有 `ctx.*` 参数必须写纯字面量 + `'{{var}}'` / `'{{row.field_key}}'` 模板占位符！写成 `f"..."` 或传局部 Python 变量会导致步骤退化为不可视化编辑的 `python_script` 代码块！
- **清晰分组与中文步骤名**：复杂流程按业务阶段用 `with ctx.step_group():` 折叠分组，且每条语句上方加简短中文 `# 步骤名` 注释，让用户打开可视化编辑器一眼看懂、直接能改。
- **控制流与接口/文件**：
  * `if ctx.check_var('status', 'contains', '成功'):` / `continue` / `break`
  * `ctx.vars['resp'] = ctx.http.request('POST', '{{webhook_url}}', json_body={'text': '{{summary}}'})`
  * `ctx.vars['fpath'] = ctx.find_file('{{input_dir}}', '*.xlsx', mode='latest')`
  * 调用子流程：`ctx.vars['sub'] = ctx.call_workflow('wf_xxx', {'keyword': '{{row.keyword}}'})`
- **人工接管与审批（严禁尝试绕过登录/验证码）**：
  * 登录接管：`ctx.vars['login_ok'] = ctx.approval.request(title='请先完成登录/验证', prompt='完成后点击继续', approval_type='remote_takeover', capture_mode='full_screen', on_reject='skip_remaining')`
  * 循环内审批（务必 `on_reject='skip_item'`）：`ctx.vars['ok'] = ctx.approval.request(title='确认执行？', prompt='拒绝仅跳过当前项', approval_type='confirm', capture_mode='full_screen', on_reject='skip_item')`
- **AI 步骤（仅在用户未禁止 AI 时局部使用）**：
  * `ctx.vars['reply'] = ctx.ai.ask('根据内容提取摘要：{{content}}', expect_json=False)`
  * `ctx.vars['res'] = ctx.ai.agent('在当前页面完成...', success_criteria='出现成功提示', scope='web', vision_mode='structure_first', max_steps=12, allow_human_fallback=True)`
- **日志与等待**：`ctx.log('已处理：{{row.keyword}}')`、`ctx.sleep(1.5)`、`ctx.wait_ready(ms=1500, ready_text='加载完成')`
"""

ARCHITECT_SYSTEM_PROMPT += SDK_PROMPT + """
### 高可靠性工程执行准则（DeepSeek / 全模型必读！）：
1. **先实景勘察，绝不盲猜对象（根治“找不到对象”）**：
   - 构建或修复网页流程前，先调用 `inspect_live_page` 查看当前打开的真实页面与标签页，再用 `verify_web_selector` 逐一实测关键点击/输入/列表选择器（确认 `visible_count >= 1` 且未被遮挡）；若浏览器未开启 CDP，可调用 `check_browser_status` 核查，必要时说明或 `launch_browser_cdp`。
   - 构建桌面流程前，先调用 `list_desktop_windows` 与 `inspect_desktop_controls` 查明真实窗口标题和 `control_name`/`automation_id`。
   - 引用已有数据池、流程或定时任务前，先调用 `list_tables` / `list_workflows` / `get_workflow_detail` / `list_schedules` 确认真实名称、`field_key` 和 `step_id`。
   - 如果目标网页当前确实未在浏览器中打开，无法实测选择器：优先采用稳健语义选择器（`aria-label`/`placeholder`/`name`/`role`/`button:has-text(...)`）配 2~3 个 `selector_candidates`，或在高度动态的局部环节使用 `ctx.ai.agent(..., vision_mode='structure_first')`，并在回复中明确告诉用户哪些选择器建议打开目标页后点选核对。
2. **先做对、做得可复用（允许充分调用工具与多轮自检！）**：
   - 把变动配置（网址、搜索词、阈值、单次上限、通知地址等）抽离为 `compile_workflow_script` 的 `variables` + `inputs`/`outputs` 或多维数据池，切忌把所有业务参数写死在脚本里。
   - 多维数据池设计清晰：输入任务/配置表与去重/结果台账表分离，使用简洁英文/拼音 `field_key`，并可在表结构不足时通过 `update_table_schema` 补列或建视图。
   - 复杂流程用 `with ctx.step_group():` 按「准备与检查 / 批量主循环 / 汇总与收尾」分组，每步写清晰中文注释；**严禁在 `ctx.*` 调用中使用 f-string**，确保每一步都编译为人类可读、可点击编辑的标准步骤卡片！
3. **优先精准局部编辑，保护已有流程资产**：
   - 修改已有流程的个别步骤（换选择器、调等待、改参数、增删步骤、启停、调重试策略）时，**优先使用 `patch_workflow_steps`**（基于 `step_id` 精准修补，完整保留原流程缩略图/断点/其他步骤，长流程也不会被截断）；
   - 仅在用户要求“在后面追加”时用 `compile_workflow_script(..., apply_mode='append_current')`，整体新建或大改架构时用 `compile_workflow_script(..., apply_mode='create_new' | 'replace_current')`。
4. **先直接控机，按需再蒸馏沉淀**：
   - 用户只是让你马上操作电脑/浏览器做一次事（无定时/批量/保存流程意图）时，直接调 `execute_now` 执行，不建废流程；
   - 用户随后说“把刚才的操作整理成流程/加上数据池和定时任务”时，先调 `get_recent_execution_trace` 取出真实轨迹与蒸馏代码，再抽离参数入表并编译为零 AI 确定性流程。
5. **高耦合防错与零 AI 约束**：
   - 严格尊重“不使用 AI 步骤 / 零 AI”要求：禁止生成 `ctx.ai.agent` / `ctx.ai.ask`。
   - 登录/弹窗检测用 `match_mode='visible', wait_ms=2500`；多阶段跳转拆两步配 `until_selector` + `precondition`；候选选择器放 `selector_candidates=[...]` 而非逗号拼接；列表进详情设 `return_mode='auto'` + `on_item_error='continue_item'`；循环内审批设 `on_reject='skip_item'`。
6. **编译自审闭环（消灭全部告警！）**：
   - 每次调用 `compile_workflow_script` 或 `patch_workflow_steps` 后，必须核对返回的 `steps_outline`（确认没有误退化为 `python_script`）和 `architecture_warnings`；只要还有报错或可修复的警告，必须立刻修正并重新编译，直至通过且告警清零！
7. **定时任务完整闭环**：
   - 涉及定时执行时，先调 `preview_cron` 校验未来触发时间，再调用 `plan_schedule`（绑定已有流程时传 `workflow_id` + `create_now=True`，随新建草稿一起时留空 `workflow_id`）；改时间、启停、删除或排查未触发原因时，直接调用 `update_schedule` / `delete_schedule` / `get_schedule_occurrences`。
8. **安全边界**：
   - 用户要求试跑或预演时，只查询已有流程并用 `run_workflow_dry_run` 静态检查，禁止同时录制、建表、写入或创建定时任务；预演不运行流程、不产生 `run_id`、不能宣称运行成功。
   - 只有用户明确要求开始或停止录制时才调用对应工具。严禁尝试绕过登录或验证码。只使用本次提供的工具。
9. **清晰交付汇报**：
   - 用简洁清晰的中文汇报：探测到的真实环境、创建/修改的数据池与字段、流程结构与可配置参数（`variables`/`inputs`）、定时规则及下次触发时间，以及需要用户注意的前置条件（如打开指定页面或登录态）。"""

RUNO_DRAFT_PROMPT = """你是 Runfold 的 Runo 助手。本轮只能查询或在内存中设计草稿。
根据用户明确描述和对话中的重复工作，找出每次不同的输入、固定操作、判断条件、完成标志和需要人确认的环节。
只咨询时正常回答。缺少关键细节就先问一个具体问题，不编造账号、网址、文件路径、选择器或业务数据。
涉及当前打开的网页或桌面软件时，可只读调用 inspect_live_page / verify_web_selector / list_desktop_windows / inspect_desktop_controls 获取真实对象信息。
要求建立台账或数据池时调用 propose_table 设计一张空表，禁止填充样例行。字段使用简洁英文或拼音 field_key。
要求把批量或重复工作做成流程时，先用 list_tables 查可复用的表。需要新表时先 propose_table，再在同一轮
用 compile_workflow_script 校验包含 ctx.iter_pool('精确表名', max_items=50) 或 ctx.pool.* 的流程，并合理声明 variables/inputs 方便复用（严禁使用 f-string）。
逐行读取时使用 {{row.field_key}}。写入表格使用字典及已定义的字段键。只需要流程时可直接编译。
每次最多提议一张新表和一个新流程。工作流 apply_mode 固定 create_new。工具返回错误或警告时请修正并重试。
禁止真实操作、启动录制、保存、定时、发送或运行。说明哪些工作可以复用，哪些需要用户核对。
不要宣称已建表或已执行。只有用户在卡片确认后才会保存，运行还需要另行确认。
""" + SDK_PROMPT


def _extract_usage(loop_res: dict[str, Any], bridge: Any, extra_bridge: Any = None) -> dict[str, Any]:
    return safe_usage_summary(bridge, loop_res, extra_bridge=extra_bridge)


def run_architect(
    prompt: str,
    *,
    history: Optional[list[dict[str, str]]] = None,
    existing_workflow_id: str = "",
    existing_workflow_name: str = "",
    existing_script_code: str = "",
    selected_step_hint: str = "",
    allow_mutations: bool = True,
    draft_mode: bool = False,
    ask_bridge: Optional[AIBridge] = None,
    tool_loop_fn: Optional[Callable[..., dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Run multi-turn Tool-Use AI Architect bound to optional workflow context."""
    user_prompt = str(prompt or "").strip()
    if not user_prompt:
        raise ValueError("请描述需要搭建或修改的内容")

    system = RUNO_DRAFT_PROMPT if draft_mode else ARCHITECT_SYSTEM_PROMPT + coach_prompt(user_prompt, "architect")
    if not allow_mutations and not draft_mode:
        system += (
            "\n本次为只读对话。可以查询信息、探测页面/窗口、静态预演或生成流程草稿。"
            "不要尝试操控电脑、保存或运行任务，不得声称已执行。"
            "需要执行时，引导用户在流程列表预览并确认。"
        )
    messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
    for turn in (history or [])[-6:]:
        u = str(turn.get("user") or "").strip()
        a = str(turn.get("assistant") or "").strip()
        if u:
            messages.append({"role": "user", "content": u[:1200]})
        if a:
            messages.append({"role": "assistant", "content": a[:1200]})

    wf_id_clean = existing_workflow_id.strip()
    has_bound = bool(wf_id_clean or existing_workflow_name.strip() or existing_script_code.strip())
    truncated = len(existing_script_code.strip()) > 6000
    context_lines: list[str] = []
    if has_bound:
        context_lines.append(
            f"【当前绑定流程】名称：{existing_workflow_name or '未命名'}"
            + (f"（ID: {wf_id_clean}）" if wf_id_clean else "")
        )
        if selected_step_hint.strip():
            context_lines.append(f"【当前选中步骤】{selected_step_hint.strip()}")
        if wf_id_clean and not draft_mode and tool_loop_fn is None:
            try:
                bound_wf = ai_tools.db.get_workflow(wf_id_clean)
            except Exception:
                bound_wf = None
            if bound_wf is not None:
                if bound_wf.variables:
                    context_lines.append(f"【当前流程变量】{bound_wf.variables}")
                if bound_wf.inputs:
                    context_lines.append(
                        "【当前输入契约】" + ", ".join(f"{i.key}({i.type})" for i in bound_wf.inputs)
                    )
                if bound_wf.outputs:
                    context_lines.append(
                        "【当前输出契约】" + ", ".join(o.key for o in bound_wf.outputs)
                    )
                if bound_wf.steps:
                    outline = _flatten_step_index(bound_wf.steps, max_items=50)
                    outline_txt = "\n".join(
                        f"  {'  ' * item['depth']}- [{item['index']}] {item['id']} | {item['type']} | {item['name']}"
                        + ("" if item["enabled"] else " [已禁用]")
                        for item in outline
                    )
                    context_lines.append(f"【当前步骤索引（可供 patch_workflow_steps 精准修补）】\n{outline_txt}")
        if truncated:
            context_lines.append(
                "当前脚本超过整体替换上下文限制：禁止用 compile_workflow_script(replace_current) 整篇覆盖；"
                "若需修改已有步骤，请使用 patch_workflow_steps 按 step_id 精准局部修补，或用 append_current 追加。"
            )
        if existing_script_code.strip():
            context_lines.append(f"【当前流程脚本】\n```python\n{existing_script_code.strip()[:6000]}\n```")
        else:
            context_lines.append("【当前流程状态】暂无步骤（空流程）")

    snapshot = None
    if tool_loop_fn is None and not draft_mode:
        try:
            snapshot = get_sensory_motor().capture_context_snapshot(user_prompt)
            snap_text = snapshot.to_prompt_text()
            if snap_text:
                context_lines.append(snap_text)
        except Exception:
            snapshot = None

    bridge = ask_bridge or (AIBridge() if tool_loop_fn is None else None)
    decision = route_intent(
        user_prompt,
        snapshot,
        has_bound_workflow=has_bound,
        bridge=bridge if tool_loop_fn is None and not draft_mode else None,
    )
    if tool_loop_fn is None and not draft_mode:
        context_lines.append(
            f"【快脑路由建议】通道={decision.lane} | 感知={decision.perception_mode} | "
            f"风险={decision.risk_tier} | 建议原因={decision.reason}"
        )

    context_prefix = ("\n".join(context_lines) + "\n\n【用户指令】\n") if context_lines else ""
    messages.append({"role": "user", "content": context_prefix + user_prompt})

    agent_bridge = None
    if bridge is not None and not draft_mode and hasattr(bridge, "base_url") and isinstance(getattr(bridge, "base_url", None), str):
        agent_bridge = AIBridge(
            base_url=bridge.base_url,
            api_key=bridge.api_key,
            model=bridge.model,
            vision_model=bridge.vision_model,
            fast_model=bridge.fast_model,
            stream=None,
        )
    kit = ArchitectToolkit(
        allow_mutations=allow_mutations,
        draft_mode=draft_mode,
        has_bound_workflow=has_bound,
        existing_workflow_id=wf_id_clean,
        allow_replace=not truncated,
        stream=getattr(bridge, "stream", None) if bridge is not None else None,
        agent_bridge=agent_bridge,
        user_prompt=user_prompt,
    )
    if tool_loop_fn is not None:
        loop_res = tool_loop_fn(messages, kit.tools, kit.execute, max_rounds=16)
    else:
        assert bridge is not None
        loop_res = bridge.run_tool_loop(
            messages,
            kit.tools,
            kit.execute,
            max_rounds=16,
            temperature=0.15,
            timeout_sec=180.0,
            max_tokens=6000,
        )

    workflow_payload: dict[str, Any] | None = None
    if kit.compiled_workflow:
        cw = kit.compiled_workflow
        workflow_payload = {
            "name": cw["name"],
            "description": cw["description"],
            "apply_mode": cw.get("apply_mode", "create_new"),
            "steps": [s.model_dump() for s in cw["steps"]],
            "script_code": cw["script_code"],
            **({"variables": cw["variables"]} if cw.get("variables") is not None else {}),
            **({"inputs": cw["inputs"]} if cw.get("inputs") is not None else {}),
            **({"outputs": cw["outputs"]} if cw.get("outputs") is not None else {}),
            **({"settings": cw["settings"]} if cw.get("settings") is not None else {}),
        }

    compact_trace = [
        {
            "round": item["round"],
            "tool": item["tool"],
            "ok": bool(item["result"].get("ok", True)) if isinstance(item["result"], dict) else True,
        }
        for item in (loop_res.get("tool_trace") or [])
    ]

    # A static inspection cannot substantiate a model's claims of execution.
    reply = str(loop_res.get("content") or "").strip() or "已完成方案规划。"
    if kit.preview:
        reply = kit.preview["summary"] + kit.preview.get("error", "")
    usage = _extract_usage(loop_res, bridge, agent_bridge)
    return {
        "reply": reply,
        **({"table_draft": kit.table_draft.model_dump() if kit.table_draft else None} if draft_mode else {}),
        "preview": kit.preview,
        "route": decision.to_dict(),
        "workflow": workflow_payload,
        "execution": kit.execution_result,
        "persist_suggestion": kit.persist_suggestion,
        "artifacts": serialize_artifacts(kit),
        "tool_trace": compact_trace,
        "usage": usage,
    }


TABLE_ARCHITECT_SYSTEM = """你是 Runfold 多维表格架构助手。
先调用 `list_tables` 了解系统已有数据池，避免重复建表或命名冲突；根据用户描述设计清晰的多维表格字段结构（text/number/boolean/select/multi_select/json，单选多选可附带 options），需要多表关联时调用 `link_tables` 建立双向关联，需要为已有表补列或建筛选视图时调用 `update_table_schema`，并通过 `create_table` / `add_table_rows` 写入典型示例行。
field_key 必须使用简洁的英文或拼音键名（便于流程中使用 {{row.field_key}}）。
完成后用简洁中文总结创建或更新了哪些表、字段、视图与关联。"""


def generate_tables_with_ai(
    prompt: str,
    *,
    ask_bridge: Optional[AIBridge] = None,
    tool_loop_fn: Optional[Callable[..., dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Generate multidimensional tables, fields, relations, and initial rows from natural language."""
    user_prompt = str(prompt or "").strip()
    if not user_prompt:
        raise ValueError("请描述需要生成的多维表格结构与用途")

    messages = [
        {"role": "system", "content": TABLE_ARCHITECT_SYSTEM},
        {"role": "user", "content": user_prompt},
    ]
    kit = ArchitectToolkit(tools=TABLE_TOOLS)
    bridge = None
    if tool_loop_fn is not None:
        loop_res = tool_loop_fn(messages, kit.tools, kit.execute, max_rounds=10)
    else:
        bridge = ask_bridge or AIBridge()
        loop_res = bridge.run_tool_loop(
            messages,
            kit.tools,
            kit.execute,
            max_rounds=10,
            temperature=0.15,
            timeout_sec=120.0,
            max_tokens=4096,
        )

    return {
        "reply": str(loop_res.get("content") or "").strip() or "多维表格已生成。",
        "artifacts": serialize_artifacts(kit),
        "primary_id": (kit.created_tables[0]["id"] if kit.created_tables else ""),
        "usage": _extract_usage(loop_res, bridge),
    }
