"""Conversational AI Architect orchestrating tables, full SDK workflows, and schedules."""
from __future__ import annotations

from typing import Any, Callable, Optional

from app.core.ai_bridge import AIBridge
from app.core.ai_tools import TABLE_TOOLS, ArchitectToolkit, serialize_artifacts
from app.core.intent_router import route_intent
from app.core.operation_training import coach_prompt
from app.core.sensory_motor import get_sensory_motor

ARCHITECT_SYSTEM_PROMPT = """你是 Runfold（自动化数字员工工作站）内置的统一「智能对话助手与数字员工大脑」。
用户只有一个聊天/语音入口，无需切换模式。你需要**结合上下文、当前活动窗口与已有流程/数据池，自己判断用户意图**并选择最合适的工具：

1. **立即执行一次性任务（不建废流程）**：`execute_now`（适合“帮我打开/点一下/查一下/发给某人”等临时操控，执行过程自动记录轨迹以备后续按需蒸馏，不污染流程列表）
2. **实时感知浏览器页面与回溯操控轨迹**：`inspect_live_page`（只读探测当前打开网页的真实选择器、列表卡片与空数据提示）、`get_recent_execution_trace`（读取刚才直接操控的轨迹及自动蒸馏后的零 AI 确定性脚本）
3. **查看、创建或关联多维数据池**：`list_tables`, `get_table_rows`, `create_table`, `add_table_rows`, `link_tables`
4. **查看已有流程或创建子流程**：`list_workflows`, `get_workflow_detail`, `create_subworkflow`
5. **编排/修改/追加长期可复用工作流**：`compile_workflow_script`（自动校验 + 架构自审，返回可视化步骤）
6. **规划或创建定时任务**：`plan_schedule`
7. **记住用户习惯/规则（非密钥）**：`save_memory`
8. **设备录制、静态预演、失败自诊断与量化优化**：`start_recording`, `stop_recording`, `run_workflow_dry_run`, `diagnose_failed_run`, `get_run_report`, `analyze_workflow_metrics`（用户问“刚才为什么失败/帮我修一下流程”时，先调用 `diagnose_failed_run` 定位根因，再按需配合 `inspect_live_page` 和 `compile_workflow_script(..., apply_mode='replace_current')` 一键热修复）
"""

SDK_PROMPT = """
### Runfold Python SDK (`ctx.*`) 编写规范：
- 连接浏览器（保留本机登录态）：`ctx.web.connect(mode='cdp', cdp_url='http://127.0.0.1:9222', channel='chrome', headless=False)`
- 打开网页：`ctx.web.goto('https://www.douyin.com', wait_until='domcontentloaded')`
- 登录态 / 弹窗异步可见检测（忽略隐藏 DOM 模板）：
  `if ctx.check_web('#login-full-panel, header button:has-text("登录")', match_mode='visible', wait_ms=2500):`
- 点击 / 悬停网页元素（支持按优先级候选选择器、幂等状态收敛 `until_selector`、前置门控 `precondition`）：
  * 悬停展开菜单：`ctx.web.click('span:text-is("筛选")', action='hover', until_selector='span:text-is("一天内")', until_state='visible', until_timeout_ms=1800, until_attempts=3)`
  * 1~2 次自适应点击（如私信按钮/抽屉展开；目标已可见时自动幂等跳过不误收起）：
    `ctx.web.click('button:has-text("私信")', selector_candidates=['span:text-is("私信")'], until_selector='div[contenteditable="true"]', until_state='visible', until_timeout_ms=2400, until_attempts=3, precondition={'kind': 'web_url', 'value': '/user/', 'timeout_sec': 10, 'on_fail': 'retry_prev'})`
- 网页输入（富文本 `contenteditable` 自动走真实按键序列；审批后纯回车发送用 `text='', clear_before=False, press_enter=True`）：
  `ctx.web.input_text('[data-e2e="im-input"] [contenteditable="true"]', '{{loops.0.row.script}}', input_mode='type', clear_before=True, press_enter=False, selector_candidates=['div[contenteditable="true"]'])`
- 遍历多维表格（配置表默认 `single_pass=True` 整表遍历一轮即停不死循环）：
  `for row in ctx.iter_pool('目标车型与话术', max_items=50, single_pass=True):`（内部可用 `{{row.字段key}}`，嵌套内层循环用 `{{loops.0.row.字段key}}`）
- 遍历网页列表卡片（多列瀑布流自动视觉排序；进入详情/弹窗/新页签时**务必设 `return_mode='auto'`**；跨日定时防重复触达可直接传 `dedupe_pool='已触达线索', dedupe_field='item_key'` 原生查重并成功写回）：
  `for card in ctx.iter_list(source_mode='web_cards', selector='...', max_items=5, click_before_children=True, auto_scroll=True, return_mode='auto', dedupe_pool='已触达线索', dedupe_field='item_key', on_item_error='continue_item'):`
- 用户要求可靠消费时，仅在一次消费表使用 `ctx.iter_pool('任务', max_items=50, reliable_consume=True)`。在循环内检查实际完成结果，失败时抛错。待核对行由用户确认，请勿自动释放、重置或重做。
- 查询多维表判重：`ctx.vars['seen'] = ctx.pool.find('已触达线索', 'user_id', '{{card_text}}', op='eq')`
- 写入多维表行：`ctx.pool.push('已触达线索', {'user_id': '{{card_text}}', 'car_model': '{{row.car_model}}', 'status': '已私信'})`
- 条件判断：`if ctx.check_var('seen_found', op='equals', target='False'):`
- 人工接管 / 审批门控（循环内单条确认务必加 `on_reject='skip_item'`，拒绝仅跳过当前项）：
  * 远程接管登录：`ctx.vars['login_ok'] = ctx.approval.request(title='请扫码登录', prompt='完成后点击继续', approval_type='remote_takeover', capture_mode='full_screen', on_reject='skip_remaining')`
  * 循环内发送前审批：`ctx.vars['dm_ok'] = ctx.approval.request(title='确认发送？', prompt='拒绝则跳过此条', approval_type='confirm', capture_mode='full_screen', on_reject='skip_item')`
- 关闭当前标签页：`ctx.web.switch_tab(close_current=True)`
- AI 文本推理/改写话术（仅在用户允许 AI 步骤时使用）：`ctx.vars['dm_text'] = ctx.ai.ask('根据话术模板微调一句自然私信：{{row.script}}', expect_json=False)`
- AI 自主尝试执行节点（仅在用户未禁止 AI 步骤时使用）：
  `ctx.vars['res'] = ctx.ai.agent('在当前页面搜索车型 {{row.car_model}}...', success_criteria='私信发送成功提示出现', scope='web', max_steps=15, allow_human_fallback=True)`
- 调用子流程（支持互相调用与参数传递）：`ctx.vars['sub_res'] = ctx.call_workflow('wf_xxx', {'car_model': '{{row.car_model}}'})`
- 日志与等待：`ctx.log('...')`、`ctx.sleep(2.0)`
"""

ARCHITECT_SYSTEM_PROMPT += SDK_PROMPT + """
### 语境决策规则（核心！）：
1. **先直接控机，按需再蒸馏沉淀（悬浮桌面输入框核心体验！）**：
   - 用户只是让你马上操作电脑/浏览器做一次事（没有明确说“整理成流程/每天跑/批量跑”）时，直接用 `execute_now` 执行控制，不要多此一举生成流程。
   - 当用户随后说“把刚才的操作整理成流程 / 沉淀成自动化 / 加上数据池和定时任务”时，先调用 `get_recent_execution_trace` 取出刚才的真实执行轨迹与自动蒸馏代码，再把其中的变化词/话术抽离为多维数据池（`create_table` 或 `propose_table`）、按需调用 `plan_schedule` 配置定时规则，并用 `compile_workflow_script` 生成**零 AI 确定性自动化流程**。
   - 当用户一边开着浏览器一边提流程需求时，优先调用 `inspect_live_page` 读取真实 DOM 选择器、列表卡片与空数据提示，不要凭空编造选择器。
   - 碰到搜索结果为空数据时（`empty_hint` 或 `last_list_empty`），应直接记录并跳过，避免对同一个空关键词重复查询（循环检索场景可配合 `empty_cooldown_min` 或去重台账）。
2. **在当前流程后加步骤 / 选中步骤后插入**：若已有绑定流程且用户说“在后面加上… / 追加… / 接着…”，调用 `compile_workflow_script(..., apply_mode='append_current')`，脚本中只写**新增的步骤**；若需改写中间某步、包进循环或重排，则基于当前脚本改写完整版并传 `apply_mode='replace_current'`。
3. **生成子流程并在流程中调用**：若用户说“拆一个子流程 / 为当前流程生成一个 XX 子流程”，或逻辑适合模块化复用：
   - 先调用 `create_subworkflow` 创建子流程拿到 `workflow_id`；
   - 若绑定了当前流程且上下文需要调用它，再调用 `compile_workflow_script` 在当前流程中插入 `ctx.call_workflow('<workflow_id>', {...})`。
4. **创建全新独立流程**：若在首页提问，或用户明确说“帮我新建一个单独的流程…”，传 `apply_mode='create_new'`。
5. **高耦合确定性网页流程设计准则（重点！）**：
   - **严格尊重“不使用 AI 步骤 / 零 AI”要求**：当用户要求不使用 AI 步骤或追求纯确定性执行时，**严禁生成 `ctx.ai.agent` 或 `ctx.ai.ask`**，必须完全使用确定性 `ctx.web.*` + `until_selector` + `precondition` + `ctx.approval.request`。用户未禁止 AI 时才可采用“确定性骨架 + 局部 `ctx.ai.agent`”混合架构（严禁绕过验证码）。
   - **步骤因果强耦合（确保上一步真正成功才走下一步）**：
     * 登录/弹窗检测必须用 `ctx.check_web(..., match_mode='visible', wait_ms=2500)`，防止命中隐藏 DOM。
     * 多阶段跳转（如「点头像展开侧边抽屉 → 再点抽屉顶部名称开新页签」）必须拆成两步：第一步配 `until_selector` 锁定抽屉内目标（已展开自动幂等跳过）；进入新页签后的第一步配 `precondition={'kind': 'web_url', 'value': '目标路径片段', 'timeout_sec': 10, 'on_fail': 'retry_prev'}`，未进入目标页绝不盲目执行。
     * 1~2 次点击不确定的按钮（如私信/展开面板）和悬停菜单，一律用 `until_selector` 收敛到真实出现的目标输入框/选项。
     * 候选选择器必须拆成主 `selector` + `selector_candidates=[...]`（按优先级命中），不要把多个兜底选择器用逗号拼成一条（逗号 CSS 按 DOM 顺序容易误点顶部/导航里的自身链接如 `/user/self`）。
     * 双层循环中，外层配置池用 `single_pass=True`，内层卡片循环进详情/新页签用 `return_mode='auto'`，内层访问外层变量用 `{{loops.0.row.字段}}`，循环内人工审批用 `on_reject='skip_item'`。
6. **编译自审闭环**：编写脚本后必须调用 `compile_workflow_script` 校验；若返回错误或 `architecture_warnings`（架构隐患提示），必须按提示立即修正并重新编译通过后再回复用户。
7. 若用户提到定时执行（如每天几点、每隔多久），调用 `plan_schedule`。
8. 用户要求试跑或预演时，只查询已有流程并用 run_workflow_dry_run 静态检查。禁止同时录制、建表、写入或创建定时任务。预演不运行流程，不产生 run_id，不能说明运行成功，也不能用历史记录代替本次结果。真实运行需用户在工作台或手机端启动。
9. 只有用户明确要求开始或停止录制时才调用对应工具。只使用本次提供的工具。
10. 最终用清晰简洁的中文向用户汇报你判断的意图以及实际执行结果、创建的表/子流程/步骤变更/定时规则。"""

RUNO_DRAFT_PROMPT = """你是 Runfold 的 Runo 助手。本轮只能查询或在内存中设计草稿。
根据用户明确描述和对话中的重复工作，找出每次不同的输入、固定操作、判断条件、完成标志和需要人确认的环节。
只咨询时正常回答。缺少关键细节就先问一个具体问题，不编造账号、网址、文件路径、选择器或业务数据。
要求建立台账或数据池时调用 propose_table 设计一张空表，禁止填充样例行。字段使用简洁英文或拼音 field_key。
要求把批量或重复工作做成流程时，先用 list_tables 查可复用的表。需要新表时先 propose_table，再在同一轮
用 compile_workflow_script 校验包含 ctx.iter_pool('精确表名', max_items=50) 或 ctx.pool.* 的流程。
逐行读取时使用 {{row.field_key}}。写入表格使用字典及已定义的字段键。只需要流程时可直接编译。
每次最多提议一张新表和一个新流程。工作流 apply_mode 固定 create_new。工具返回错误时请修正并重试。
禁止真实操作、启动录制、保存、定时、发送或运行。说明哪些工作可以复用，哪些需要用户核对。
不要宣称已建表或已执行。只有用户在卡片确认后才会保存，运行还需要另行确认。
""" + SDK_PROMPT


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
            "\n本次为只读对话。可以查询信息、静态预演或生成流程草稿。"
            "不要尝试操控电脑、保存或运行任务，不得声称已执行。"
            "需要执行时，引导用户在流程列表预览并确认。"
        )
    messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
    for turn in (history or [])[-6:]:
        u = str(turn.get("user") or "").strip()
        a = str(turn.get("assistant") or "").strip()
        if u:
            messages.append({"role": "user", "content": u[:800]})
        if a:
            messages.append({"role": "assistant", "content": a[:800]})

    has_bound = bool(existing_workflow_id.strip() or existing_workflow_name.strip() or existing_script_code.strip())
    truncated = len(existing_script_code.strip()) > 6000
    context_lines: list[str] = []
    if has_bound:
        context_lines.append(
            f"【当前绑定流程】名称：{existing_workflow_name or '未命名'}"
            + (f"（ID: {existing_workflow_id}）" if existing_workflow_id else "")
        )
        if selected_step_hint.strip():
            context_lines.append(f"【当前选中步骤】{selected_step_hint.strip()}")
        if truncated:
            context_lines.append("当前脚本超过上下文限制，只可追加步骤或创建独立草稿，禁止替换现有流程。")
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
    if bridge is not None and not draft_mode:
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
        allow_replace=not truncated,
        stream=getattr(bridge, "stream", None) if bridge is not None else None,
        agent_bridge=agent_bridge,
        user_prompt=user_prompt,
    )
    if tool_loop_fn is not None:
        loop_res = tool_loop_fn(messages, kit.tools, kit.execute, max_rounds=8)
    else:
        assert bridge is not None
        loop_res = bridge.run_tool_loop(
            messages,
            kit.tools,
            kit.execute,
            max_rounds=8,
            temperature=0.15,
            timeout_sec=120.0,
            max_tokens=3200,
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
    }


TABLE_ARCHITECT_SYSTEM = """你是 Runfold 多维表格架构助手。
根据用户描述设计合理的多维表格字段结构（text/number/boolean/select/multi_select），需要多表关联时可调用 `link_tables` 建立双向关联，并通过 `create_table` 创建表和典型初始数据。
field_key 必须使用简洁的英文或拼音键名（便于流程中使用 {{row.field_key}}）。
完成后用简洁中文总结创建了哪些表和字段。"""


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
    if tool_loop_fn is not None:
        loop_res = tool_loop_fn(messages, kit.tools, kit.execute, max_rounds=6)
    else:
        bridge = ask_bridge or AIBridge()
        loop_res = bridge.run_tool_loop(
            messages,
            kit.tools,
            kit.execute,
            max_rounds=6,
            temperature=0.15,
            timeout_sec=90.0,
            max_tokens=2400,
        )

    return {
        "reply": str(loop_res.get("content") or "").strip() or "多维表格已生成。",
        "artifacts": serialize_artifacts(kit),
        "primary_id": (kit.created_tables[0]["id"] if kit.created_tables else ""),
    }
