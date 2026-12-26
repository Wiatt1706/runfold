"""Declarative OpenAI function-calling tool schemas for ArchitectToolkit."""
from __future__ import annotations

from typing import Any

from app.engine.tool_schema import array_prop, obj_schema, openai_tool, prop

VALID_FIELD_TYPES: set[str] = {
    'boolean', 'json', 'link', 'lookup', 'multi_select', 'number', 'rollup', 'secret_ref', 'select', 'text',
}

ARCHITECT_TOOLS: list[dict[str, Any]] = [
    openai_tool('list_tables', '查看当前系统已有的所有多维表格/数据池名称、模式、行数和字段结构（Schema）。在创建新表或引用表前优先调用。'),
    openai_tool(
        'get_table_rows',
        '查看指定多维表格的行数据，支持按关键词、状态、视图、分页筛选，便于了解真实字段值与剩余任务。',
        {
            'table_name': prop('string', '多维表名称或 ID'),
            'limit': prop('integer', '返回前几条，默认 5，最多 20'),
            'page': prop('integer', '页码，从 1 开始'),
            'query': prop('string', '可选：全文检索关键字'),
            'status': prop('string', '可选：按行状态筛选', enum=['available', 'consumed', 'claimed', 'review']),
            'view_id': prop('string', '可选：按指定视图 ID 过滤'),
        },
        ['table_name'],
    ),
    openai_tool(
        'find_table_rows',
        '按精确字段条件检索多维数据池记录（支持 eq/neq/contains/gt/lt/is_empty 等操作符），适合核查去重台账或查找特定行 ID。',
        {
            'table_name': prop('string', '多维表名称或 ID'),
            'field_key': prop('string', '字段 field_key 或列名'),
            'value': prop('string', '匹配值（is_empty/not_empty 时可留空）'),
            'op': prop('string', '比较操作符，默认 eq', enum=['eq', 'neq', 'contains', 'not_contains', 'gt', 'lt', 'is_empty', 'not_empty']),
            'status': prop('string', '可选：状态过滤', enum=['available', 'consumed', 'claimed', 'review']),
            'limit': prop('integer', '最多返回条数，默认 10，最多 20'),
        },
        ['table_name', 'field_key'],
    ),
    openai_tool(
        'create_table',
        '创建一个新的多维表格（支持字段 Schema、单选/多选选项与初始行数据）。适合存储任务队列（如目标关键词+话术）或去重/线索台账。',
        {
            'name': prop('string', '数据表名称，简洁清晰'),
            'description': prop('string', '用途说明'),
            'mode': prop('string', 'consume_once=用完即消(适合待处理任务/黑名单台账)，cycle=循环复用(适合配置/账号列表)，random=随机抽取', enum=['consume_once', 'cycle', 'random']),
            'fields': array_prop(obj_schema({'name': prop('string', '显示列名，如 关键词'), 'field_key': prop('string', '英文/拼音模板引用键，如 keyword（供 {{row.keyword}} 使用）'), 'field_type': prop('string', enum=['text', 'number', 'boolean', 'select', 'multi_select', 'json']), 'options': array_prop(prop('string'), '可选：select / multi_select 的候选选项列表（字符串数组）')}, ['name', 'field_key']), '字段列定义列表'),
            'initial_rows': array_prop(prop('object'), '初始行对象列表，key 使用对应 field_key'),
        },
        ['name', 'mode', 'fields'],
    ),
    openai_tool(
        'add_table_rows',
        '向已有或刚创建的多维表格追加多行数据（key 请严格匹配表的 field_key）。',
        {
            'table_name': prop('string', '目标多维表名称或 ID'),
            'rows': array_prop(prop('object'), '待追加的行对象数组'),
        },
        ['table_name', 'rows'],
    ),
    openai_tool(
        'update_table_row',
        '修改多维数据池中指定行的单元格值或状态（available/consumed）。先用 get_table_rows 或 find_table_rows 获取 row_id。',
        {
            'table_name': prop('string', '目标多维表名称或 ID'),
            'row_id': prop('string', '行 ID（item_...）'),
            'cells': prop('object', '可选：要更新的字段字典 {field_key: value}'),
            'status': prop('string', '可选：变更行消费状态', enum=['available', 'consumed']),
        },
        ['table_name', 'row_id'],
    ),
    openai_tool(
        'update_table_schema',
        '演进已有多维数据池结构：新增字段列（add_field）、修改表名/描述/消费模式（update_meta）或创建筛选排序视图（create_view）。',
        {
            'table_name': prop('string', '目标多维表名称或 ID'),
            'action': prop('string', enum=['add_field', 'update_meta', 'create_view']),
            'field_name': prop('string', 'add_field 时的显示列名'),
            'field_key': prop('string', 'add_field 时的英文/拼音 field_key'),
            'field_type': prop('string', enum=['text', 'number', 'boolean', 'select', 'multi_select', 'json']),
            'options': array_prop(prop('string'), 'select/multi_select 选项'),
            'new_name': prop('string', 'update_meta 时的新表名'),
            'description': prop('string', 'update_meta 时的新描述'),
            'mode': prop('string', 'update_meta 时的消费模式', enum=['consume_once', 'cycle', 'random']),
            'view_name': prop('string', 'create_view 时的视图名称'),
            'view_type': prop('string', '视图类型，默认 grid', enum=['grid', 'kanban']),
            'filters': array_prop(obj_schema({'field': prop('string'), 'op': prop('string', enum=['eq', 'neq', 'contains', 'not_contains', 'gt', 'lt', 'is_empty', 'not_empty']), 'value': prop('string')}, ['field']), '筛选条件 [{field, op, value}]'),
            'sorts': array_prop(obj_schema({'field': prop('string'), 'direction': prop('string', enum=['asc', 'desc'])}, ['field']), '排序规则 [{field, direction}]'),
        },
        ['table_name', 'action'],
    ),
    openai_tool(
        'manage_table_rows',
        '批量维护数据池行：重置全部已消费为可用（reset_all）、清理已消费行（clear_consumed）或删除指定 row_ids（delete_rows）。',
        {
            'table_name': prop('string', '目标多维表名称或 ID'),
            'action': prop('string', enum=['reset_all', 'clear_consumed', 'delete_rows']),
            'row_ids': array_prop(prop('string'), 'delete_rows 时的行 ID 列表'),
        },
        ['table_name', 'action'],
    ),
    openai_tool(
        'link_tables',
        '在两个多维表格之间建立双向关联列（Relation/Link），实现跨表关联与引用（例如：线索台账关联车型话术表、账号表关联代理IP表）。',
        {
            'src_table': prop('string', '源数据表名称或 ID'),
            'field_name': prop('string', '关联列显示名称，如 关联车型'),
            'field_key': prop('string', '关联列键名，如 car_ref'),
            'target_table': prop('string', '目标关联表名称或 ID'),
            'allow_multiple': prop('boolean', '是否允许多选关联，默认 false'),
        },
        ['src_table', 'field_name', 'target_table'],
    ),
    openai_tool('list_workflows', '列出已有工作流名称、ID 和简介，便于判断是新建、复用还是调用子流程。'),
    openai_tool(
        'get_workflow_detail',
        '读取指定已有工作流的完整 Python SDK 代码与步骤概况，便于在此基础上改造或升级流程。',
        {
            'workflow_id_or_name': prop('string', '工作流 ID 或精确名称'),
        },
        ['workflow_id_or_name'],
    ),
    openai_tool('list_schedules', '列出当前已配置的定时任务。'),
    openai_tool(
        'create_subworkflow',
        "创建一个独立、可复用的子流程并保存到系统，返回其 workflow_id。当需要把复杂逻辑拆分为子流程（或用户要求生成子流程并供当前流程调用）时先调用此工具，随后在主流程脚本里用 `ctx.call_workflow('<workflow_id>', {...})` 调用它。",
        {
            'name': prop('string', '子流程名称'),
            'description': prop('string', '子流程功能说明'),
            'python_code': prop('string', '子流程的 ctx.* Python SDK 代码'),
            'inputs': array_prop(obj_schema({'key': prop('string'), 'type': prop('string', enum=['string', 'number', 'boolean', 'json', 'any']), 'required': prop('boolean'), 'desc': prop('string')}, ['key']), '可选：输入参数契约 [{key, type, required, desc}]'),
            'outputs': array_prop(obj_schema({'key': prop('string'), 'desc': prop('string')}, ['key']), '可选：输出变量契约 [{key, desc}]'),
        },
        ['name', 'python_code'],
    ),
    openai_tool(
        'compile_workflow_script',
        '把使用 Runfold Python SDK (ctx.*) 编写的自动化脚本编译校验为可视化步骤树，并运行静态诊断与架构自审。支持一并声明 variables（默认参数）、inputs/outputs（复用契约）和 settings（防风控/节奏设置），让生成的流程无需改代码即可直接复用。apply_mode：append_current=仅追加新步骤到当前绑定流程末尾/选中位置；replace_current=替换当前绑定流程（保留已有步骤元信息）；create_new=新建独立流程。',
        {
            'name': prop('string', '工作流名称（最多48字）'),
            'description': prop('string', '工作流简述（说明用途、前提与产出）'),
            'python_code': prop('string', 'ctx.* Python SDK 代码（每步前加简短中文 `# 步骤名` 注释便于用户阅读）'),
            'apply_mode': prop('string', 'auto=有绑定流程时默认更新当前流程，无绑定流程时新建', enum=['auto', 'replace_current', 'append_current', 'create_new']),
            'variables': prop('object', "可选：工作流默认变量字典（如 {'target_url': '...', 'keyword': '...', 'max_count': 20}），让用户可在面板直接改参复用"),
            'inputs': array_prop(obj_schema({'key': prop('string'), 'type': prop('string', enum=['string', 'number', 'boolean', 'json', 'any']), 'required': prop('boolean'), 'default': {}, 'desc': prop('string')}, ['key']), '可选：输入参数契约 [{key, type, required, default, desc}]'),
            'outputs': array_prop(obj_schema({'key': prop('string'), 'desc': prop('string')}, ['key']), '可选：输出变量契约 [{key, desc}]'),
            'settings': prop('object', '可选：运行设置片段（如 stealth_level, human_level, web_action_interval_ms, web_action_limit, web_stop_text, assist_on_error）'),
        },
        ['name', 'python_code'],
    ),
    openai_tool(
        'patch_workflow_steps',
        '对已有工作流进行精准局部修补（增/删/改参数/重命名/启停/重试策略/插入步骤），无需整篇重写源码，完整保留未改动步骤的 ID、截图缩略图、断点与配置；即使原流程很长也可安全编辑。先通过 get_workflow_detail 或上下文确认 step_id。',
        {
            'workflow_id': prop('string', '可选：目标工作流 ID 或精确名称；留空时默认当前绑定流程或本轮已编译草稿'),
            'operations': array_prop(obj_schema({'op': prop('string', enum=['update_params', 'rename', 'enable', 'disable', 'set_error_policy', 'delete', 'replace_step', 'insert_before', 'insert_after', 'append_child', 'append_end']), 'step_id': prop('string', '目标步骤 ID（除 append_end 外必填）'), 'params': prop('object', 'update_params 时要合并的新参数键值对'), 'name': prop('string', 'rename 时的新步骤名称'), 'python_code': prop('string', 'replace_step/insert_before/insert_after/append_child/append_end 时的 ctx.* 代码片段'), 'branch': prop('string', 'append_child 对 condition_if 有效，默认 then', enum=['then', 'else']), 'on_error': prop('string', enum=['fail', 'continue', 'skip_remaining']), 'retry_count': prop('integer'), 'retry_interval_ms': prop('integer'), 'delay_before_ms': prop('integer'), 'delay_after_ms': prop('integer')}, ['op']), '按顺序执行的原子修补操作列表'),
            'name': prop('string', '可选：更新工作流名称'),
            'description': prop('string', '可选：更新工作流描述'),
            'variables': prop('object', '可选：合并/更新默认变量'),
            'inputs': array_prop(prop('object'), '可选：更新输入契约'),
            'outputs': array_prop(prop('object'), '可选：更新输出契约'),
            'settings': prop('object', '可选：合并运行设置'),
        },
        ['operations'],
    ),
    openai_tool(
        'plan_schedule',
        '根据用户语境规划或创建定时任务。当用户提到每天/每小时/工作日/定时执行时调用。若同时生成了新工作流草稿尚未保存，workflow_id 可留空，系统会在保存工作流时自动创建；若指定已有工作流 ID 或精确名称且 create_now=true，则直接落库创建并启用/同步调度器。',
        {
            'name': prop('string', '定时任务名称'),
            'trigger_type': prop('string', enum=['cron', 'interval', 'once', 'file_watch', 'window_watch']),
            'cron_expr': prop('string', "5位标准 Cron，如 '0 9 * * *' 表示每天9点，'0 9 * * 1-5' 表示工作日9点"),
            'interval_seconds': prop('integer', 'interval 模式下的间隔秒数（>=5）'),
            'run_at': prop('string', 'once 模式下的 ISO 时间（需为未来时间）'),
            'event_config': prop('object', 'file_watch/window_watch 配置（directory/pattern/title_pattern/process_pattern/cooldown_sec/var_name）'),
            'enabled': prop('boolean', '是否立即启用，默认 false（明确要求立即开启时可传 true）'),
            'workflow_id': prop('string', '要绑定的已有工作流 ID 或精确名称，新建草稿可留空'),
            'variables': prop('object', '可选：该定时任务触发时覆盖的工作流变量'),
            'prevent_overlap': prop('boolean', '防重叠运行，默认 true'),
            'max_retries': prop('integer', '失败自动重试次数，默认 0'),
            'timezone': prop('string', '可选：IANA 时区名（如 Asia/Shanghai），留空使用本机时区'),
            'catch_up_missed': prop('boolean', '可选：应用启动时若错过最近一次触发，则自动补跑一次（最多 24 小时内）'),
            'create_now': prop('boolean', '绑定已有工作流时传 true 立即落库创建'),
        },
        ['name', 'trigger_type'],
    ),
    openai_tool(
        'update_schedule',
        '修改已有定时任务：开启/暂停（enabled）、调整 Cron/间隔/一次性时间、修改防重叠或运行覆盖变量，并立即同步调度器。',
        {
            'schedule_id_or_name': prop('string', '定时任务 ID 或精确名称'),
            'name': prop('string'),
            'enabled': prop('boolean'),
            'trigger_type': prop('string', enum=['cron', 'interval', 'once', 'file_watch', 'window_watch']),
            'cron_expr': prop('string'),
            'interval_seconds': prop('integer'),
            'run_at': prop('string'),
            'event_config': prop('object'),
            'variables': prop('object'),
            'prevent_overlap': prop('boolean'),
            'max_retries': prop('integer'),
            'timezone': prop('string'),
            'catch_up_missed': prop('boolean'),
        },
        ['schedule_id_or_name'],
    ),
    openai_tool(
        'delete_schedule',
        '删除指定的定时任务并从调度器移除。',
        {
            'schedule_id_or_name': prop('string', '定时任务 ID 或精确名称'),
        },
        ['schedule_id_or_name'],
    ),
    openai_tool(
        'preview_cron',
        '校验 5 位或 6 位 Cron 表达式并计算未来数次触发时间，确保定时时间符合用户预期。',
        {
            'cron_expr': prop('string', "Cron 表达式，如 '30 9 * * 1-5'"),
            'count': prop('integer', '预览未来几次，默认 5，最多 10'),
        },
        ['cron_expr'],
    ),
    openai_tool(
        'get_schedule_occurrences',
        '查看指定定时任务的近期触发台账（是否按时派发、跳过原因、错过或失败详情）。',
        {
            'schedule_id_or_name': prop('string', '定时任务 ID 或精确名称'),
            'limit': prop('integer', '返回最近几条，默认 10，最多 20'),
        },
        ['schedule_id_or_name'],
    ),
    openai_tool(
        'start_recording',
        '当用户要求“开始录制/我来演练一遍”时，在本机桌面启动操作录制器并弹出悬浮控制条。',
        {
            'target_workflow_id': prop('string', '可选：录制完成后自动追加到的工作流 ID'),
        },
    ),
    openai_tool('stop_recording', '停止当前正在进行的桌面录制，返回录制到的步骤数与 Python SDK 源码供后续抽象优化。'),
    openai_tool(
        'run_workflow_dry_run',
        '静态预演已保存工作流的步骤、循环上限和潜在影响。仅检查结构，不运行、排队或生成运行记录。不得将预演描述为执行或验证成功。',
        {
            'workflow_id': prop('string', '要预览的工作流 ID'),
            'max_items': prop('integer', '预览循环项数，默认 1。不会修改实际运行上限。', minimum=1, maximum=3),
        },
        ['workflow_id'],
    ),
    openai_tool(
        'get_run_report',
        '查询指定运行记录的状态、各步骤量化耗时（step_metrics）、错误日志与失败截图路径，用于自我诊断修复流程。',
        {
            'run_id': prop('string', '运行记录 ID'),
        },
        ['run_id'],
    ),
    openai_tool(
        'analyze_workflow_metrics',
        '查看指定工作流的历史量化执行统计（每步平均耗时、P95、成功率、重试次数、AI 步数与经验缓存命中率），找出瓶颈并做针对性优化。',
        {
            'workflow_id': prop('string', '工作流 ID'),
        },
        ['workflow_id'],
    ),
    openai_tool(
        'execute_now',
        '立即在本机网页或桌面执行一次性操作任务（不保存废流程）。当用户要求马上打开页面、查个信息、点击操作或临时完成某件事，且无需建定时/批量任务时优先使用。',
        {
            'goal': prop('string', '本次要立即完成的目标描述'),
            'scope': prop('string', '执行范围，默认 auto', enum=['auto', 'web', 'desktop']),
            'url': prop('string', '可选：先打开的 HTTP/HTTPS 网址'),
            'window_title': prop('string', '可选：目标桌面窗口标题关键字'),
            'max_steps': prop('integer', '最大步数预算 (1-20)，默认 10'),
            'silent_desktop': prop('boolean', '桌面操作是否优先后台静默触发，默认 true'),
            'vision_mode': prop('string', '结构优先省成本模式或始终截图，默认 structure_first', enum=['structure_first', 'always']),
            'suggest_name': prop('string', '若后续用户想保存为流程时的建议名称'),
        },
        ['goal'],
    ),
    openai_tool(
        'inspect_live_page',
        '只读探测本机浏览器当前打开网页的真实结构（全部标签页列表、URL、标题、按唯一性排序的真实 DOM 选择器与候选列表、自动发现的重复列表卡片、登录态/空数据提示及页面文本摘要）。编写网页流程或排查「找不到对象」前必须优先调用，切忌凭空猜测选择器。',
        {
            'cdp_url': prop('string', '可选：本机浏览器调试地址，默认 http://127.0.0.1:9222'),
            'tab_index': prop('integer', '可选：指定第几个标签页（从 0 开始）'),
            'tab_match': prop('string', '可选：按标题或 URL 关键字匹配要探测的标签页'),
            'search_text': prop('string', '可选：仅筛出文字/placeholder/aria 包含该关键字的控件'),
            'max_controls': prop('integer', '最多返回多少个控件，默认 72'),
        },
    ),
    openai_tool(
        'verify_web_selector',
        '在真实打开的本机浏览器里只读试匹配主选择器和候选选择器，返回命中总数、可见数量、是否唯一命中、是否被浮层遮挡及示例文本。在写入关键 web_click / web_input / loop_list 步骤前调用，彻底杜绝运行时「找不到对象」或误点隐藏元素。',
        {
            'selector': prop('string', '主 CSS / Playwright / XPath 选择器'),
            'selector_candidates': array_prop(prop('string'), '可选：候选兜底选择器数组，将逐一实测并推荐最优唯一命中项'),
            'tab_index': prop('integer', '可选：指定标签页索引'),
            'tab_match': prop('string', '可选：按标题/URL 匹配标签页'),
            'cdp_url': prop('string', '可选：CDP 地址'),
        },
        ['selector'],
    ),
    openai_tool(
        'check_browser_status',
        '检测本机 Chrome/Edge 远程调试端口（CDP）是否已连接、可用浏览器路径及当前打开状态。',
        {
            'cdp_url': prop('string', '可选：默认 http://127.0.0.1:9222'),
        },
    ),
    openai_tool(
        'launch_browser_cdp',
        '以远程调试（CDP）模式拉起本机 Chrome 或 Edge 并打开指定网址，便于后续探测真实 DOM 或保留登录态执行网页自动化。',
        {
            'start_url': prop('string', '可选：启动后打开的 HTTP/HTTPS 网址'),
            'channel': prop('string', '浏览器类型，默认 chrome', enum=['chrome', 'msedge']),
            'cdp_url': prop('string', '可选：CDP 地址，默认 http://127.0.0.1:9222'),
        },
    ),
    openai_tool('list_desktop_windows', '列出本机当前打开的非 Runfold 桌面应用窗口（hwnd、标题、进程名、是否前景、尺寸），编写桌面自动化或窗体切换前调用。'),
    openai_tool(
        'inspect_desktop_controls',
        '只读探测指定桌面应用窗口内的真实 Windows UIA 控件树（返回真实的 control_name、automation_id、control_type、是否可编辑及坐标），编写 ctx.uia.click_control / ctx.uia.set_text 前调用，避免猜错控件名导致「找不到对象」。',
        {
            'window_title': prop('string', '可选：目标窗口标题关键字；留空时探测当前前景应用窗口'),
            'hwnd': prop('integer', '可选：精确窗口句柄（从 list_desktop_windows 获取）'),
            'control_type': prop('string', '可选：按控件类型过滤，如 ButtonControl / EditControl'),
            'search_text': prop('string', '可选：按控件名称或 automation_id 关键字过滤'),
            'max_elements': prop('integer', '最多返回控件数，默认 60'),
        },
    ),
    openai_tool('get_runtime_status', '查看 Runfold 底座实时状态：正在运行的任务、排队队列、桌面占用情况、CDP 浏览器状态与最近 5 次运行概况。'),
    openai_tool(
        'list_runs',
        '查询最近的工作流运行记录（含状态、耗时、触发来源、步骤进度、AI Token 消耗与错误摘要）。',
        {
            'workflow_id': prop('string', '可选：按工作流 ID 筛选'),
            'status': prop('string', '可选：按状态筛选', enum=['queued', 'running', 'completed', 'failed', 'stopped']),
            'limit': prop('integer', '返回条数，默认 10，最多 30'),
        },
    ),
    openai_tool(
        'diagnose_workflow',
        '对指定已保存工作流或当前已编译草稿执行完整静态体检（检测缺表、缺子流程、空选择器、无效参数、并发通道与健康评分）。',
        {
            'workflow_id_or_name': prop('string', '可选：工作流 ID 或名称；留空时优先检查本轮编译草稿或当前绑定流程'),
        },
    ),
    openai_tool(
        'get_recent_execution_trace',
        '读取最近通过语音/悬浮输入框直接操控电脑（execute_now）留下的真实操作轨迹及自动蒸馏后的零 AI 确定性 Python 脚本。当用户先让你直接干活，随后说“把刚才的操作整理成流程 / 沉淀成自动化 / 加上数据池和定时任务”时调用。',
        {
            'limit': prop('integer', '返回最近几条执行记录，默认 3'),
        },
    ),
    openai_tool(
        'diagnose_failed_run',
        '一键深度诊断最近一次或指定的失败运行记录：自动汇总报错信息、失败步骤、日志尾部、步骤耗时、当前流程源码，并给出结构化根因分类与确定性修复建议，便于直接调用 compile_workflow_script 热修复。',
        {
            'run_id': prop('string', '可选：运行记录 ID；留空时自动取最近一次失败记录'),
            'workflow_id': prop('string', '可选：按工作流 ID 筛选最近一次失败记录'),
        },
    ),
    openai_tool(
        'save_memory',
        '保存用户长期习惯、业务规则或常用默认配置到记忆库（严禁保存密码、密钥或完整表行数据）。',
        {
            'key': prop('string', '简短英文或拼音记忆键，如 default_leads_table'),
            'content': prop('string', '记忆规则内容'),
            'kind': prop('string', '记忆类型，默认 preference', enum=['preference', 'rule', 'env']),
        },
        ['key', 'content'],
    ),
]
