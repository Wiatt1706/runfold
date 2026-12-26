import { WorkflowStep } from '../types'

export type ActionCategoryId =
  | 'mouse_key'
  | 'input'
  | 'window_uia'
  | 'vision_ocr'
  | 'web'
  | 'human_pool'
  | 'control'
  | 'code_ai'

export type StepAccentFamily =
  | 'blue'
  | 'indigo'
  | 'cyan'
  | 'amber'
  | 'emerald'
  | 'violet'
  | 'fuchsia'
  | 'slate'
  | 'rose'

export interface ActionDef {
  type: string
  label: string
  category: ActionCategoryId
  accent: StepAccentFamily
  presentation: StepPresentation
  desc: string
  defaultParams: Record<string, any>
  hasChildren?: boolean
  hasElse?: boolean
  advanced?: boolean
}

/**
 * 步骤在列表中的呈现层级 —— 决定一个步骤"长什么样"，而不是"是什么"。
 * - action    核心操作节点：用户真实执行的鼠键/界面动作，卡片级视觉权重
 * - connector 间隙连接：操作与操作之间的中间产物（等待），退化为轨道上的小胶囊
 * - container 控制容器：判断/循环，渲染为带分支泳道的框架
 * - aux       辅助数据节点：变量、接口、日志等，单行紧凑行
 */
export type StepPresentation = 'action' | 'connector' | 'container' | 'aux'

export function getStepPresentation(type: string): StepPresentation {
  return ACTION_MAP[type]?.presentation || 'aux'
}

export const ACTION_CATEGORIES: {
  id: ActionCategoryId
  label: string
  badgeClass: string
  dotClass: string
}[] = [
  { id: 'mouse_key', label: '键鼠拟真操控', badgeClass: 'bg-cyan-500/15 text-cyan-300 border-cyan-500/30', dotClass: 'bg-cyan-400' },
  { id: 'input', label: '智能输入框控制', badgeClass: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30', dotClass: 'bg-emerald-400' },
  { id: 'window_uia', label: '窗口与桌面控件', badgeClass: 'bg-blue-500/15 text-blue-300 border-blue-500/30', dotClass: 'bg-blue-400' },
  { id: 'vision_ocr', label: '图像匹配与 OCR', badgeClass: 'bg-amber-500/15 text-amber-300 border-amber-500/30', dotClass: 'bg-amber-400' },
  { id: 'web', label: '真实网页自动化', badgeClass: 'bg-indigo-500/15 text-indigo-300 border-indigo-500/30', dotClass: 'bg-indigo-400' },
  { id: 'human_pool', label: '手机审批与数据池', badgeClass: 'bg-fuchsia-500/15 text-fuchsia-300 border-fuchsia-500/30', dotClass: 'bg-fuchsia-400' },
  { id: 'control', label: '逻辑流与数据', badgeClass: 'bg-slate-500/20 text-slate-300 border-slate-500/30', dotClass: 'bg-slate-400' },
  { id: 'code_ai', label: '动态脚本与 AI', badgeClass: 'bg-violet-500/15 text-violet-300 border-violet-500/30', dotClass: 'bg-violet-400' },
]

export const ACTION_DEFS: ActionDef[] = [
  // Mouse & Keyboard
  {
    type: 'mouse_click', label: '鼠标点击', category: 'mouse_key',
    accent: 'blue', presentation: 'action',
    desc: '拟真贝塞尔移动并点击（支持绝对/相对窗口坐标、单双击/右键）',
    defaultParams: { x: 500, y: 500, button: 'left', clicks: 1, relative_to_window: false, window_title: '', rel_x: 0, rel_y: 0, jitter_px: 0, activate_window: false },
  },
  {
    type: 'mouse_move', label: '移动鼠标', category: 'mouse_key',
    accent: 'blue', presentation: 'action',
    desc: '平滑移动鼠标到指定屏幕或窗口坐标',
    defaultParams: { x: 500, y: 500, relative_to_window: false, window_title: '', rel_x: 0, rel_y: 0, jitter_px: 0 },
    advanced: true,
  },
  {
    type: 'mouse_drag', label: '鼠标拖拽', category: 'mouse_key',
    accent: 'blue', presentation: 'action',
    desc: '从起点平滑拖拽到终点（滑块、框选、拖放文件）',
    defaultParams: { x1: 300, y1: 300, x2: 700, y2: 300, button: 'left', duration_sec: 0.45 },
  },
  {
    type: 'mouse_scroll', label: '滚轮滚动', category: 'mouse_key',
    accent: 'blue', presentation: 'action',
    desc: '向上/向下或水平滚动鼠标滚轮',
    defaultParams: { clicks: -5, x: '', y: '', horizontal: false },
  },
  {
    type: 'key_press', label: '按下按键', category: 'mouse_key',
    accent: 'slate', presentation: 'action',
    desc: '模拟硬件按键（Enter、Tab、Esc、F5、方向键等）',
    defaultParams: { key: 'enter', count: 1, hold_ms: 0 },
  },
  {
    type: 'hotkey', label: '组合快捷键', category: 'mouse_key',
    accent: 'slate', presentation: 'action',
    desc: '发送组合键（如 ctrl+c、ctrl+v、alt+tab、win+d）',
    defaultParams: { keys: 'ctrl+c' },
  },

  // Smart Input Control
  {
    type: 'text_input', label: '智能文本输入', category: 'input',
    accent: 'indigo', presentation: 'action',
    desc: '智能自适应：本地防输入法乱码 Unicode，向日葵/ToDesk/RDP 远程桌面自动切硬件扫描码与远程粘贴！',
    defaultParams: { text: '', mode: 'auto', click_first: false, x: 0, y: 0, relative_to_window: false, window_title: '', rel_x: 0, rel_y: 0, clear_before: false, press_enter: false, char_delay_ms: 22, restore_clipboard: true },
  },
  {
    type: 'clipboard_set', label: '写入剪贴板', category: 'input',
    accent: 'cyan', presentation: 'aux',
    desc: '将文本、本地文件列表或图片写入 Windows 系统剪贴板（便于 Ctrl+V 直发微信/企微/文档）',
    defaultParams: { text: '', content_type: 'text' },
    advanced: true,
  },
  {
    type: 'clipboard_get', label: '读取剪贴板', category: 'input',
    accent: 'cyan', presentation: 'aux',
    desc: '读取当前系统剪贴板文本、文件列表或图片（保存为 PNG 路径）并存入变量',
    defaultParams: { save_to: 'clip_text', content_type: 'text' },
    advanced: true,
  },

  // Window & UIA
  {
    type: 'file_search', label: '检索文件', category: 'window_uia',
    accent: 'slate', presentation: 'action',
    desc: '按文件名或通配符搜索指定目录，可打开匹配的程序或文档',
    defaultParams: { directory: '', pattern: '', recursive: true, mode: 'unique', open_result: false, timeout_sec: 30, save_to: 'file_path' },
  },
  {
    type: 'file_ops', label: '文件与文档操作', category: 'window_uia',
    accent: 'cyan', presentation: 'aux',
    desc: '免代码读写文本/JSON/CSV/Excel (.xlsx)、复制移动删除、创建目录、ZIP 压缩解压与监听下载目录新文件落地',
    defaultParams: { op: 'read_text', path: '', target_path: '', content: '', parse_format: 'raw', encoding: 'utf-8', append: false, pattern: '*', timeout_sec: 30, sheet: '', header_row: true, save_to: 'file_data' },
  },
  {
    type: 'app_launch', label: '启动程序 / 命令', category: 'window_uia',
    accent: 'slate', presentation: 'action',
    desc: '安全启动桌面软件、exe 路径或系统命令（默认参数数组隔离防注入，可选等待退出并捕获输出）',
    defaultParams: { target: 'notepad.exe', args: '', wait_ms: 800, use_shell: false, cwd: '', wait_exit: false, timeout_sec: 30, save_to: '' },
  },
  {
    type: 'window_control', label: '窗口控制与系统文件框', category: 'window_uia',
    accent: 'slate', presentation: 'action',
    desc: '自动填写 Windows 原生打开/保存文件对话框 (#32770)，或关闭/最小化/还原/置顶指定窗口',
    defaultParams: { action: 'file_dialog', file_path: '', title_pattern: '', process_pattern: '', timeout_sec: 10, force_kill: false },
  },
  {
    type: 'window_activate', label: '激活 / 置顶窗口', category: 'window_uia',
    accent: 'slate', presentation: 'action',
    desc: '按标题或进程名正则查找窗口并强力置顶聚焦',
    defaultParams: { title_pattern: '', process_pattern: '', timeout_sec: 5, maximize: false },
  },
  {
    type: 'window_wait', label: '等待窗口出现/关闭', category: 'window_uia',
    accent: 'slate', presentation: 'aux',
    desc: '阻塞等待目标窗口弹出或关闭',
    defaultParams: { title_pattern: '', process_pattern: '', state: 'appear', timeout_sec: 15 },
  },
  {
    type: 'uia_click', label: '点击桌面控件 (UIA)', category: 'window_uia',
    accent: 'cyan', presentation: 'action',
    desc: '通过 Windows UIA 精准定位按钮/菜单并点击（支持后台静默操作与复选框幂等勾选）',
    defaultParams: { window_title: '', control_name: '', automation_id: '', control_type: '', index: 0, timeout_sec: 5, use_invoke: false, silent: false, fallback_foreground: true, toggle_state: 'click', button: 'left', clicks: 1 },
  },
  {
    type: 'uia_set_text', label: '桌面输入框赋值 (UIA)', category: 'window_uia',
    accent: 'cyan', presentation: 'action',
    desc: '直接写入桌面软件 Edit/ComboBox 控件的值（支持后台静默 ValuePattern 或 Unicode 回退）',
    defaultParams: { window_title: '', control_name: '', automation_id: '', control_type: 'EditControl', text: '', method: 'auto', clear_before: true, press_enter: false, timeout_sec: 5, silent: false, fallback_foreground: true },
  },
  {
    type: 'uia_get_text', label: '读取桌面控件文本 (UIA)', category: 'window_uia',
    accent: 'cyan', presentation: 'aux',
    desc: '提取桌面软件控件内容存入变量',
    defaultParams: { window_title: '', control_name: '', automation_id: '', control_type: '', save_to: 'ctrl_text', timeout_sec: 5 },
    advanced: true,
  },

  // Vision & OCR
  {
    type: 'image_click', label: '找图并点击 (OpenCV)', category: 'vision_ocr',
    accent: 'amber', presentation: 'action',
    desc: '在屏幕或指定窗口内匹配模板图标并拟真点击中心',
    defaultParams: { template: '', confidence: 0.82, timeout_sec: 8, window_title: '', grayscale: false, multi_scale: false, offset_x: 0, offset_y: 0, button: 'left', clicks: 1, save_to: '' },
  },
  {
    type: 'image_wait', label: '等待图像出现 / 消失', category: 'vision_ocr',
    accent: 'amber', presentation: 'aux',
    desc: '轮询等待目标界面图像出现或消失',
    defaultParams: { template: '', state: 'appear', confidence: 0.82, timeout_sec: 10, window_title: '', fail_on_timeout: true, save_to: 'img_match' },
    advanced: true,
  },
  {
    type: 'ocr_click', label: 'OCR 找字并点击', category: 'vision_ocr',
    accent: 'cyan', presentation: 'action',
    desc: '离线 RapidOCR 识别中英文屏幕文字并精准点击文字中心',
    defaultParams: { query: '', exact: false, use_regex: false, timeout_sec: 8, window_title: '', index: 0, offset_x: 0, offset_y: 0, button: 'left', clicks: 1, save_to: '' },
  },
  {
    type: 'ocr_read', label: 'OCR 读屏巡检', category: 'vision_ocr',
    accent: 'cyan', presentation: 'aux',
    desc: '离线 RapidOCR 识别指定区域或窗口全部文字并存入变量，配合条件分支实现视觉巡检',
    defaultParams: { window_title: '', region: null, save_to: 'screen_text' },
  },
  {
    type: 'screenshot', label: '截取屏幕留档', category: 'vision_ocr',
    accent: 'amber', presentation: 'aux',
    desc: '截取全屏或指定窗口保存为 PNG 图片',
    defaultParams: { window_title: '', filename: '', save_to: 'shot_path' },
  },

  // Web Automation
  {
    type: 'web_connect', label: '连接 / 启动浏览器', category: 'web',
    accent: 'blue', presentation: 'aux',
    desc: '接管本机已登录 Chrome/Edge (CDP) 或启动独立持久化浏览器',
    defaultParams: { mode: 'cdp', cdp_url: 'http://127.0.0.1:9222', channel: 'chrome', headless: false, profile_name: 'default' },
  },
  {
    type: 'web_goto', label: '打开网址', category: 'web',
    accent: 'blue', presentation: 'aux',
    desc: '自动启动或复用浏览器，在当前标签页打开网址',
    defaultParams: { url: 'https://', wait_until: 'domcontentloaded', timeout_ms: 30000 },
  },
  {
    type: 'web_click', label: '点击网页元素', category: 'web',
    accent: 'blue', presentation: 'action',
    desc: '支持 CSS / XPath / text=文本 选择器精准点击',
    defaultParams: { selector: '', button: 'left', clicks: 1, force: false, timeout_ms: 10000 },
  },
  {
    type: 'web_input', label: '网页输入框填写', category: 'web',
    accent: 'indigo', presentation: 'action',
    desc: '脚本化控制网页输入框（fill 瞬间填值 / type 拟真敲击 / paste 粘贴）',
    defaultParams: { selector: '', text: '', input_mode: 'fill', clear_before: true, press_enter: false, delay_ms: 35, timeout_ms: 10000 },
  },
  {
    type: 'web_wait', label: '等待网页元素/加载', category: 'web',
    accent: 'blue', presentation: 'aux',
    desc: '等待 DOM 元素出现/可见/隐藏，留空则等待网络空闲',
    defaultParams: { selector: '', state: 'visible', timeout_ms: 15000 },
  },
  {
    type: 'web_extract', label: '提取网页内容', category: 'web',
    accent: 'cyan', presentation: 'aux',
    desc: '提取元素文本、表单值、HTML 或属性存入变量',
    defaultParams: { selector: '', extract_type: 'inner_text', attr_name: '', save_to: 'web_data', timeout_ms: 10000 },
  },
  {
    type: 'web_select', label: '网页下拉框选择', category: 'web',
    accent: 'blue', presentation: 'action',
    desc: '按值或显示文本选择 <select> 选项',
    defaultParams: { selector: '', value: '', label: '' },
    advanced: true,
  },
  {
    type: 'web_eval_js', label: '执行网页 JS 脚本', category: 'web',
    accent: 'violet', presentation: 'aux',
    desc: '在真实页面上下文注入运行 JavaScript 并获取返回值',
    defaultParams: { script: 'document.title', save_to: 'js_result' },
    advanced: true,
  },
  {
    type: 'web_switch_tab', label: '切换 / 新建标签页', category: 'web',
    accent: 'blue', presentation: 'aux',
    desc: '按标题/URL关键词切换标签页，或打开新标签页',
    defaultParams: { match: '', index: '', new_url: '' },
    advanced: true,
  },
  {
    type: 'web_scroll', label: '网页滚动', category: 'web',
    accent: 'blue', presentation: 'action',
    desc: '滚动页面像素或滚动到指定元素可见',
    defaultParams: { delta_y: 600, selector: '' },
    advanced: true,
  },
  {
    type: 'web_upload_file', label: '上传文件', category: 'web',
    accent: 'blue', presentation: 'action',
    desc: '向网页文件输入框选择本机文件，支持自定义上传按钮与多文件',
    defaultParams: { selector: '', file_path: '', timeout_ms: 10000 },
  },
  {
    type: 'web_download', label: '等待网页下载', category: 'web',
    accent: 'blue', presentation: 'action',
    desc: '点击下载按钮或访问文件链接，将文件保存到本地目录并记录路径',
    defaultParams: { selector: '', url: '', filename: '', save_dir: '', save_to: 'download_path', timeout_ms: 30000 },
  },

  // Human Approval & Consumable Data Pools
  {
    type: 'human_approval', label: '远程人工协助 / 截图反馈', category: 'human_pool',
    accent: 'fuchsia', presentation: 'action',
    desc: '手机接管屏幕、处理登录验证、回复文字、点图或审批。可在交还电脑时复查结果。',
    defaultParams: {
      title: '请查看截图并反馈内容',
      prompt: '请查看截图并在手机端回复内容（验证码/核对值/审批意见），提交后服务端将自动填入并继续',
      approval_type: 'text_input',
      capture_mode: 'region',
      window_title: '',
      web_selector: '',
      region: null,
      options: '',
      save_to: 'client_feedback',
      auto_input_selector: '',
      auto_type_desktop: true,
      target_x: null,
      target_y: null,
      clear_before: false,
      auto_click_point: true,
      press_enter: false,
      timeout_sec: 300,
      on_reject: 'fail',
      notify_webhook: '',
    },
  },
  {
    type: 'pool_pop', label: '数据池取值', category: 'human_pool',
    accent: 'emerald', presentation: 'aux',
    desc: '从配置数据池取出下一条数据（支持用完即消 / 循环 / 随机，可在手机端随时补充）',
    defaultParams: { pool_name: '示例_待处理任务队列', save_to: 'pool_item', on_empty: 'skip_remaining' },
  },
  {
    type: 'pool_push', label: '向数据池追加条目', category: 'human_pool',
    accent: 'emerald', presentation: 'aux',
    desc: '将脚本产出的数据按列写入指定数据表，支持自动建立跨表关联',
    defaultParams: { pool_name: '示例_待处理任务队列', value: '', cells: {} },
  },
  {
    type: 'pool_update', label: '更新数据行（写回本行）', category: 'human_pool',
    accent: 'emerald', presentation: 'aux',
    desc: '把采集结果或状态写回当前循环行（或指定行），实现单表多阶段接力',
    defaultParams: { pool_name: '', row_id: '', cells: {}, status: '' },
  },
  {
    type: 'pool_find', label: '查询数据表行', category: 'human_pool',
    accent: 'emerald', presentation: 'aux',
    desc: '按字段条件查询记录是否存在（支持找不到时自动新建 Upsert）',
    defaultParams: { pool_name: '', field_key: '', op: 'eq', value: '', save_to: 'found_row', create_if_missing: false },
  },

  // Control Flow & Data
  {
    type: 'wait', label: '等待 / 智能等待', category: 'control',
    accent: 'slate', presentation: 'connector',
    desc: '按就绪文字、下一步目标或画面稳定性等待，也可设置固定时长',
    defaultParams: { ms: 1000, smart_wait: false, min_ms: '', max_ms: '', idle_cap_ms: 1400, max_wait_ms: 10000 },
  },
  {
    type: 'set_var', label: '设置变量', category: 'control',
    accent: 'emerald', presentation: 'aux',
    desc: '赋值或通过 Python 表达式计算流程变量',
    defaultParams: { key: 'my_var', value: '', is_expression: false },
  },
  {
    type: 'random_choice', label: '随机入口', category: 'control',
    accent: 'violet', presentation: 'container',
    desc: '从已启用的子步骤中随机选一个执行。多个动作可以先组成步骤组。',
    defaultParams: { avoid_repeat: true, save_to: 'entry' },
    hasChildren: true,
  },
  {
    type: 'step_group', label: '步骤组', category: 'control',
    accent: 'indigo', presentation: 'container',
    desc: '按顺序执行内部步骤，可作为随机入口的一条完整路径',
    defaultParams: {},
    hasChildren: true,
  },
  {
    type: 'try_catch', label: '异常捕获与补偿 (Try/Catch)', category: 'control',
    accent: 'rose', presentation: 'container',
    desc: '保护一组步骤：一旦执行出错立即转入异常补偿分支（如关弹窗、写日志、记录错误原因），避免流程中途崩溃',
    defaultParams: { error_var: 'last_error', rethrow: false, on_claim_error: 'review' },
    hasChildren: true,
    hasElse: true,
  },
  {
    type: 'wait_any', label: '多画面竞态等待 (Wait Any)', category: 'control',
    accent: 'amber', presentation: 'container',
    desc: '同时轮询多个候选分支（条件/网页元素/UIA/OCR/找图/窗口），哪一个先出现就立即执行哪一路',
    defaultParams: { timeout_sec: 15, poll_ms: 250, on_timeout: 'fail', save_to: 'race_winner' },
    hasChildren: true,
  },
  {
    type: 'condition_if', label: '条件分支 (IF)', category: 'control',
    accent: 'amber', presentation: 'container',
    desc: '免写代码可视化判断（变量/当前卡片文字、屏幕文字、屏幕图片、网页元素或自定义表达式），满足走 THEN，否则走 ELSE',
    defaultParams: {
      cond_type: 'var_check',
      var_name: 'card_text',
      op: 'contains',
      target: '',
      query: '',
      match_mode: 'exists',
      use_current_card_region: false,
      template: '',
      confidence: 0.82,
      selector: '',
      within_current_card: false,
      negate: false,
      expression: "vars.get('found') == True",
    },
    hasChildren: true,
    hasElse: true,
  },
  {
    type: 'switch_case', label: '多路条件分支 (Switch/Case)', category: 'control',
    accent: 'indigo', presentation: 'container',
    desc: '按一个值或 {{变量}} 多路匹配多个 Case 子步骤（支持精确/包含/多词/正则），均未命中时走默认兜底分支 (Default)',
    defaultParams: { value: '', op: 'equals', save_to: 'matched_case' },
    hasChildren: true,
    hasElse: true,
  },
  {
    type: 'loop_list', label: '遍历列表卡片 (动态元素循环)', category: 'control',
    accent: 'emerald', presentation: 'container',
    desc: '自动识别并逐项处理页面动态列表/卡片（支持点开详情 OR 卡片内直接多处填值），自带防误触停泊、不等高聚类、去重与对齐滚动',
    defaultParams: {
      source_mode: 'web_cards',
      selector: '',
      cdp_url: 'http://127.0.0.1:9222',
      tab_index: null,
      tab_match: '',
      query: '',
      exact: false,
      template: '',
      confidence: 0.82,
      start_x: 0,
      start_y: 0,
      step_x: 0,
      step_y: 90,
      count: 6,
      region: null,
      window_title: '',
      window_hwnd: 0,
      offset_x: 0,
      offset_y: 0,
      item_var: 'card_text',
      click_before_children: true,
      click_inner: '',
      after_click_wait_ms: 600,
      after_click_mode: 'smart',
      max_wait_ms: 10000,
      dedupe: true,
      auto_scroll: true,
      scroll_clicks: -4,
      scroll_delta_y: 650,
      scroll_wait_ms: 900,
      max_items: 30,
      initial_wait_sec: 3.5,
      uia_control_type: 'ListItemControl,DataItemControl,TreeItemControl',
      uia_control_name: '',
      uia_class_name: '',
      uia_automation_id: '',
      uia_container: null,
      uia_size: null,
      filter: { enabled: false, logic: 'all', conditions: [] },
      on_item_error: 'continue_item',
      return_mode: 'none',
    },
    hasChildren: true,
  },
  {
    type: 'loop', label: '通用循环 (数据池 / 清单 / 次数 / 条件)', category: 'control',
    accent: 'violet', presentation: 'container',
    desc: '遍历动态数据池字段（如批量搜索）、多行清单、固定次数或 While 条件；支持任意多层嵌套循环与最大次数限制',
    defaultParams: {
      loop_mode: 'data_pool',
      pool_name: '',
      reliable_consume: false,
      items_text: '',
      items: '',
      item_var: 'row',
      times: 3,
      max_items: 50,
      max_iterations: 50,
      on_item_error: 'continue_item',
      cond_type: 'expr',
      expression: '',
    },
    hasChildren: true,
  },
  {
    type: 'loop_control', label: '循环控制 (跳过本项 / 跳出循环)', category: 'control',
    accent: 'amber', presentation: 'aux',
    desc: '配合条件判断使用：跳过当前项继续下一轮 (continue)，或提前结束本层循环 (break)',
    defaultParams: { action: 'continue' },
  },
  {
    type: 'http_request', label: 'HTTP / Webhook 请求', category: 'control',
    accent: 'emerald', presentation: 'aux',
    desc: '调用外部接口、推送飞书/企微/钉钉通知或拉取任务数据',
    defaultParams: { method: 'GET', url: 'https://', headers: '{}', body: '', save_to: 'http_resp' },
  },
  {
    type: 'call_workflow', label: '调用子流程（组件积木）', category: 'control',
    accent: 'indigo', presentation: 'aux',
    desc: '嵌套复用任意小组件流程，像搭积木一样组合复杂自动化（支持传参与变量回传）',
    defaultParams: { workflow_id: '', variables: '{}', save_to: '' },
  },
  {
    type: 'log_message', label: '输出日志', category: 'control',
    accent: 'slate', presentation: 'aux',
    desc: '向运行控制台输出带变量插值的状态信息',
    defaultParams: { message: '当前状态正常', level: 'info' },
  },

  // Dynamic Python & AI
  {
    type: 'python_script', label: '嵌入 Python 动态脚本', category: 'code_ai',
    accent: 'violet', presentation: 'aux',
    desc: '在步骤中自由编写 Python 代码，调用全套 ctx SDK（含审批、数据池、网页、OCR）',
    defaultParams: { code: "# 可使用 ctx.mouse / ctx.input / ctx.web / ctx.approval / ctx.pool / ctx.vars\nctx.log('执行自定义 Python 逻辑')\n" },
  },
  {
    type: 'ai_ask', label: 'AI 大模型决策节点', category: 'code_ai',
    accent: 'violet', presentation: 'aux',
    desc: '调用大模型分析数据、生成回复或输出结构化 JSON 供后续步骤使用',
    defaultParams: { prompt: '请根据以下内容提取关键信息：\n{{ocr_text}}', system: '你是精准的数字员工决策助手。', model: '', expect_json: false, save_to: 'ai_reply' },
  },
  {
    type: 'ai_vision', label: 'AI 视觉识图定位', category: 'code_ai',
    accent: 'violet', presentation: 'action',
    desc: '截取当前屏幕交给视觉大模型理解界面并定位元素坐标（可自动点击！）',
    defaultParams: { prompt: '请找到页面上的「提交」按钮位置', window_title: '', model: '', auto_click: true, save_to: 'ai_pos' },
  },
  {
    type: 'ai_agent', label: 'AI 自主代理执行', category: 'code_ai',
    accent: 'violet', presentation: 'action',
    desc: '在最大步数内持续观察页面元素与截图并自动尝试操作，直到达成目标或触发人工接管',
    defaultParams: {
      goal: '在当前页面找到目标入口并完成操作',
      success_criteria: '页面出现操作成功提示',
      scope: 'auto',
      max_steps: 12,
      stagnation_limit: 3,
      allow_human_fallback: true,
      allow_pool_access: true,
      use_skill_cache: true,
      fail_if_unsuccessful: true,
      window_title: '',
      model: '',
      save_to: 'agent_result',
    },
  },
]

export const ACTION_MAP: Record<string, ActionDef> = Object.fromEntries(ACTION_DEFS.map((a) => [a.type, a]))

export function createNewStep(type: string): WorkflowStep {
  const def = ACTION_MAP[type]
  return {
    id: `step_${Math.random().toString(36).slice(2, 10)}`,
    name: def ? def.label : type,
    type,
    enabled: true,
    breakpoint: false,
    thumbnail: null,
    delay_before_ms: 0,
    delay_after_ms: null,
    retry_count: 0,
    retry_interval_ms: 1000,
    on_error: 'fail',
    comment: '',
    params: def ? JSON.parse(JSON.stringify(def.defaultParams)) : {},
    children: [],
    else_children: [],
  }
}
