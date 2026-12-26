import type { WorkflowStep, Workflow } from '../../types'
import { ACTION_MAP, getStepPresentation, type StepAccentFamily, type StepPresentation } from '../../constants/actions'

export interface StepAccentTheme {
  family: StepAccentFamily
  railHex: string
  iconBg: string
  iconBorder: string
  iconText: string
}

export const ACCENT_THEMES: Record<StepAccentFamily, StepAccentTheme> = {
  blue: {
    family: 'blue',
    railHex: '#3b82f6',
    iconBg: 'bg-[#eff6ff]',
    iconBorder: 'border-[#dbeafe]',
    iconText: 'text-[#1d4ed8]',
  },
  indigo: {
    family: 'indigo',
    railHex: '#6366f1',
    iconBg: 'bg-[#eef2ff]',
    iconBorder: 'border-[#e0e7ff]',
    iconText: 'text-[#4338ca]',
  },
  cyan: {
    family: 'cyan',
    railHex: '#06b6d4',
    iconBg: 'bg-[#ecfeff]',
    iconBorder: 'border-[#cffafe]',
    iconText: 'text-[#0e7490]',
  },
  amber: {
    family: 'amber',
    railHex: '#f59e0b',
    iconBg: 'bg-[#fffbeb]',
    iconBorder: 'border-[#fef3c7]',
    iconText: 'text-[#b45309]',
  },
  emerald: {
    family: 'emerald',
    railHex: '#10b981',
    iconBg: 'bg-[#ecfdf5]',
    iconBorder: 'border-[#d1fae5]',
    iconText: 'text-[#047857]',
  },
  violet: {
    family: 'violet',
    railHex: '#8b5cf6',
    iconBg: 'bg-[#f5f3ff]',
    iconBorder: 'border-[#ede9fe]',
    iconText: 'text-[#6d28d9]',
  },
  fuchsia: {
    family: 'fuchsia',
    railHex: '#d946ef',
    iconBg: 'bg-[#fdf4ff]',
    iconBorder: 'border-[#fae8ff]',
    iconText: 'text-[#a21caf]',
  },
  rose: {
    family: 'rose',
    railHex: '#f43f5e',
    iconBg: 'bg-[#fff1f2]',
    iconBorder: 'border-[#ffe4e6]',
    iconText: 'text-[#be123c]',
  },
  slate: {
    family: 'slate',
    railHex: '#94a3b8',
    iconBg: 'bg-[#f4f5f7]',
    iconBorder: 'border-[#e6e8ee]',
    iconText: 'text-[#475569]',
  },
}

export function getStepAccent(type: string): StepAccentTheme {
  const family = ACTION_MAP[type]?.accent || 'slate'
  return ACCENT_THEMES[family]
}

/** Structured rich tokens shown on step cards so every step type reads cleanly at a glance */
export type StepChip =
  | { kind: 'coord'; label: string }
  | { kind: 'selector'; label: string; prefix?: string }
  | { kind: 'keycap'; keys: string[] }
  | { kind: 'text'; value: string; prefix?: string }
  | { kind: 'var_out'; name: string }
  | { kind: 'var_assign'; key: string; value: string; isExpr?: boolean }
  | { kind: 'method'; method: string; url: string }
  | { kind: 'condition'; negate?: boolean; left: string; op: string; right?: string }
  | { kind: 'flag'; label: string; tone?: 'neutral' | 'blue' | 'emerald' | 'amber' | 'violet' | 'rose' | 'fuchsia' }
  | { kind: 'template'; filename: string; confidence?: number }
  | { kind: 'code'; lines: string[]; totalLines: number }
  | { kind: 'target'; label: string; prefix?: string }

export interface StepVisualSummary {
  tier: StepPresentation
  accent: StepAccentTheme
  chips: StepChip[]
  /** Fallback / accessible plain text summary */
  plainText: string
  /** Optional code snippet preview (python_script / web_eval_js) */
  codePreview?: { lines: string[]; totalLines: number; lang: 'python' | 'js' }
  /** Optional template image filename to show mini preview */
  templatePreview?: string
  /** Variable produced by this step */
  outputVar?: string
}

const COND_OP_MAP: Record<string, string> = {
  contains: '包含',
  not_contains: '不包含',
  contains_any: '包含任一',
  not_contains_any: '均不含',
  equals: '=',
  not_equals: '≠',
  not_empty: '非空',
  is_empty: '为空',
  gt: '>',
  gte: '≥',
  lt: '<',
  lte: '≤',
  regex: '正则匹配',
}

export function formatDurationCompact(ms: number): string {
  if (!Number.isFinite(ms) || ms <= 0) return '0ms'
  if (ms >= 1000) return `${+(ms / 1000).toFixed(1)}s`
  return `${Math.round(ms)}ms`
}

function parseKeysForCap(raw: string): string[] {
  return String(raw || '')
    .split('+')
    .map((k) => k.trim())
    .filter(Boolean)
    .map((k) => {
      const low = k.toLowerCase()
      if (low === 'ctrl' || low === 'control') return 'Ctrl'
      if (low === 'alt') return 'Alt'
      if (low === 'shift') return 'Shift'
      if (low === 'win' || low === 'meta' || low === 'cmd') return 'Win'
      if (low === 'enter' || low === 'return') return '↵ Enter'
      if (low === 'esc' || low === 'escape') return 'Esc'
      if (low === 'tab') return 'Tab'
      if (low === 'space') return 'Space'
      if (low === 'backspace') return '⌫'
      if (low === 'delete' || low === 'del') return 'Del'
      return k.length === 1 ? k.toUpperCase() : k[0].toUpperCase() + k.slice(1)
    })
}

export function buildStepVisualSummary(
  step: WorkflowStep,
  allWorkflows?: Workflow[]
): StepVisualSummary {
  const p = step.params || {}
  const tier = getStepPresentation(step.type)
  const accent = getStepAccent(step.type)
  const chips: StepChip[] = []
  let plainText = ''
  let codePreview: StepVisualSummary['codePreview']
  let templatePreview: string | undefined
  let outputVar: string | undefined

  switch (step.type) {
    case 'mouse_click': {
      if (p.relative_to_card) {
        const dx = Number(p.card_offset_x || 0)
        const dy = Number(p.card_offset_y || 0)
        const label = `卡片偏移 Δ(${dx >= 0 ? '+' : ''}${dx}, ${dy >= 0 ? '+' : ''}${dy})`
        chips.push({ kind: 'flag', label, tone: 'emerald' })
        plainText = label
      } else if (p.tab_name) {
        chips.push({ kind: 'target', prefix: '页签', label: p.tab_name })
        plainText = `切换页签「${p.tab_name}」`
      } else if (p.relative_to_window) {
        if (p.window_title) chips.push({ kind: 'target', prefix: '窗口', label: String(p.window_title).slice(0, 18) })
        chips.push({ kind: 'coord', label: `相对 (${p.rel_x ?? 0}, ${p.rel_y ?? 0})` })
        plainText = `相对「${p.window_title || ''}」(${p.rel_x ?? 0}, ${p.rel_y ?? 0})`
      } else {
        chips.push({ kind: 'coord', label: `(${p.x ?? 0}, ${p.y ?? 0})` })
        plainText = `坐标 (${p.x ?? 0}, ${p.y ?? 0})`
      }
      if (p.button === 'right') chips.push({ kind: 'flag', label: '右键', tone: 'amber' })
      else if (p.button === 'middle') chips.push({ kind: 'flag', label: '中键', tone: 'neutral' })
      if (Number(p.clicks || 1) > 1) chips.push({ kind: 'flag', label: `×${p.clicks} 连击`, tone: 'blue' })
      if (p.jitter_px > 0) chips.push({ kind: 'flag', label: `±${p.jitter_px}px` })
      break
    }

    case 'mouse_move': {
      const label = p.relative_to_window
        ? `相对 (${p.rel_x ?? 0}, ${p.rel_y ?? 0})`
        : `(${p.x ?? 0}, ${p.y ?? 0})`
      chips.push({ kind: 'coord', label })
      plainText = `移动到 ${label}`
      break
    }

    case 'mouse_drag': {
      chips.push({ kind: 'coord', label: `(${p.x1 ?? 0}, ${p.y1 ?? 0}) → (${p.x2 ?? 0}, ${p.y2 ?? 0})` })
      if (p.duration_sec) chips.push({ kind: 'flag', label: `${p.duration_sec}s` })
      plainText = `拖拽 (${p.x1},${p.y1}) → (${p.x2},${p.y2})`
      break
    }

    case 'mouse_scroll': {
      const clicks = Number(p.clicks ?? -5)
      const dir = p.horizontal ? (clicks >= 0 ? '向右' : '向左') : clicks >= 0 ? '向上' : '向下'
      chips.push({ kind: 'flag', label: `${dir} ${Math.abs(clicks)} 格`, tone: 'blue' })
      if (p.x !== '' && p.x != null && p.y !== '' && p.y != null) {
        chips.push({ kind: 'coord', label: `(${p.x}, ${p.y})` })
      }
      plainText = `${dir}滚动 ${Math.abs(clicks)} 格`
      break
    }

    case 'key_press': {
      const keys = parseKeysForCap(p.key || 'enter')
      chips.push({ kind: 'keycap', keys })
      if (Number(p.count || 1) > 1) chips.push({ kind: 'flag', label: `×${p.count}` })
      plainText = `按键 ${p.key || 'enter'}`
      break
    }

    case 'hotkey': {
      const keys = parseKeysForCap(p.keys || 'ctrl+c')
      chips.push({ kind: 'keycap', keys })
      plainText = String(p.keys || '').toUpperCase()
      break
    }

    case 'text_input': {
      if (p.click_first) {
        chips.push({ kind: 'coord', label: `先点 (${p.x ?? 0}, ${p.y ?? 0})` })
      }
      if (p.text) {
        chips.push({ kind: 'text', value: String(p.text).slice(0, 60) })
      } else {
        chips.push({ kind: 'flag', label: '待填文本', tone: 'amber' })
      }
      if (p.clear_before) chips.push({ kind: 'flag', label: '先清空' })
      if (p.press_enter) chips.push({ kind: 'flag', label: '↵ 回车', tone: 'blue' })
      if (p.mode && p.mode !== 'auto') {
        const modeMap: Record<string, string> = {
          hardware_scancode: '硬件扫描码',
          remote_paste: '远程粘贴',
          human_unicode: '拟真输入',
          unicode: '极速输入',
          clipboard: '剪贴板',
        }
        chips.push({ kind: 'flag', label: modeMap[p.mode] || p.mode })
      }
      plainText = String(p.text || '')
      break
    }

    case 'clipboard_set': {
      const ct = p.content_type || 'text'
      if (ct === 'files') chips.push({ kind: 'flag', label: '文件列表 (CF_HDROP)', tone: 'blue' })
      else if (ct === 'image') chips.push({ kind: 'flag', label: '本地图片 (CF_DIB)', tone: 'amber' })
      chips.push({ kind: 'text', prefix: ct === 'text' ? '写入' : '路径', value: String(p.text || '').slice(0, 48) || '(空)' })
      plainText = `写入剪贴板 ${p.text || ''}`
      break
    }

    case 'clipboard_get': {
      const out = String(p.save_to || 'clip_text')
      const ct = p.content_type || 'text'
      outputVar = out
      const ctLabel: Record<string, string> = { text: '读取文本', files: '读取文件列表', image: '读取图片→PNG', auto: '自动识别' }
      chips.push({ kind: 'flag', label: ctLabel[ct] || '读取系统剪贴板' })
      if (ct === 'text' && p.clean_mode && p.clean_mode !== 'trim') chips.push({ kind: 'flag', label: p.clean_mode })
      chips.push({ kind: 'var_out', name: out })
      plainText = `剪贴板 → {{${out}}}`
      break
    }

    case 'file_search': {
      outputVar = String(p.save_to || 'file_path')
      chips.push({ kind: 'target', prefix: p.open_result ? '检索并打开' : '检索', label: p.pattern || '未填写文件名' })
      chips.push({ kind: 'var_out', name: outputVar })
      plainText = `检索 ${p.pattern || ''} → {{${outputVar}}}`
      break
    }
    case 'file_ops': {
      const opLabels: Record<string, string> = {
        read_text: '读取',
        write_text: '写入',
        copy: '复制',
        move: '移动',
        delete: '删除',
        mkdir: '建目录',
        zip: '压缩 ZIP',
        unzip: '解压 ZIP',
        wait_new_file: '等新文件',
      }
      const op = String(p.op || 'read_text')
      chips.push({ kind: 'flag', label: opLabels[op] || op, tone: op === 'delete' ? 'rose' : 'blue' })
      chips.push({ kind: 'selector', label: String(p.path || '未填路径').slice(0, 42) })
      if (p.parse_format && p.parse_format !== 'raw' && (op === 'read_text' || op === 'write_text')) {
        chips.push({ kind: 'flag', label: String(p.parse_format).toUpperCase(), tone: 'emerald' })
      }
      if (p.sheet && (p.parse_format === 'xlsx' || p.parse_format === 'auto') && (op === 'read_text' || op === 'write_text')) {
        chips.push({ kind: 'flag', label: `表:${String(p.sheet)}`, tone: 'blue' })
      }
      if (op === 'wait_new_file' && p.pattern) {
        chips.push({ kind: 'flag', label: String(p.pattern) })
      }
      if (p.save_to && ['read_text', 'wait_new_file', 'copy', 'move', 'zip', 'unzip'].includes(op)) {
        outputVar = String(p.save_to)
        chips.push({ kind: 'var_out', name: outputVar })
      }
      plainText = `${opLabels[op] || op} ${p.path || ''}`
      break
    }
    case 'window_control': {
      const act = String(p.action || 'file_dialog')
      const actMap: Record<string, string> = {
        file_dialog: '填写系统文件框',
        close: '关闭窗口',
        minimize: '最小化',
        restore: '还原窗口',
        maximize: '最大化',
        topmost: '置顶窗口',
        untopmost: '取消置顶',
      }
      chips.push({ kind: 'flag', label: actMap[act] || act, tone: act === 'close' ? 'rose' : 'blue' })
      if (act === 'file_dialog') {
        chips.push({ kind: 'selector', label: String(p.file_path || '未填文件路径').slice(0, 40) })
      } else {
        chips.push({ kind: 'target', label: String(p.title_pattern || p.process_pattern || '未指定窗口').slice(0, 32) })
      }
      plainText = act === 'file_dialog' ? `文件框 ${p.file_path || ''}` : `${actMap[act] || act}`
      break
    }
    case 'try_catch': {
      const catchCount = (step.else_children || []).filter(s => s.enabled).length
      chips.push({ kind: 'flag', label: `保护 ${(step.children || []).filter(s => s.enabled).length} 步`, tone: 'blue' })
      chips.push({ kind: 'flag', label: catchCount ? `补偿 ${catchCount} 步` : '忽略/未设补偿', tone: 'rose' })
      if (p.error_var) chips.push({ kind: 'var_out', name: String(p.error_var) })
      if (p.rethrow) chips.push({ kind: 'flag', label: '后继续抛错', tone: 'amber' })
      plainText = `Try/Catch → {{${p.error_var || 'last_error'}}}`
      break
    }
    case 'switch_case': {
      const opLabels: Record<string, string> = { equals: '精确', contains: '包含', contains_any: '任一词', regex: '正则' }
      const n = (step.children || []).filter(s => s.enabled).length
      chips.push({ kind: 'flag', label: String(p.value || '未填值').slice(0, 22), tone: 'blue' })
      chips.push({ kind: 'flag', label: `${opLabels[String(p.op || 'equals')] || '精确'} · ${n} 路` })
      if ((step.else_children || []).some(s => s.enabled)) {
        chips.push({ kind: 'flag', label: '含默认兜底', tone: 'amber' })
      }
      if (p.save_to) {
        outputVar = String(p.save_to)
        chips.push({ kind: 'var_out', name: outputVar })
      }
      plainText = `Switch ${p.value || ''} (${n} cases)`
      break
    }
    case 'wait_any': {
      const n = (step.children || []).filter(s => s.enabled).length
      chips.push({ kind: 'flag', label: `${n} 路竞态探测`, tone: 'amber' })
      chips.push({ kind: 'flag', label: `超时 ${p.timeout_sec ?? 15}s` })
      if (p.save_to) {
        outputVar = String(p.save_to)
        chips.push({ kind: 'var_out', name: outputVar })
      }
      plainText = `${n} 路竞态等待`
      break
    }
    case 'random_choice': {
      const n = step.children.filter(s => s.enabled).length
      plainText = n ? `${n} 个入口选 1 个` : '请添加候选步骤'
      chips.push({ kind: 'flag', label: plainText })
      if (n > 1 && p.avoid_repeat !== false) chips.push({ kind: 'flag', label: '避免连续重复' })
      if (p.save_to) chips.push({ kind: 'var_out', name: p.save_to })
      break
    }
    case 'step_group': {
      plainText = `顺序执行 ${step.children.filter(s => s.enabled).length} 步`
      chips.push({ kind: 'flag', label: plainText })
      break
    }
    case 'app_launch': {
      chips.push({ kind: 'selector', prefix: '运行', label: p.target || '未指定程序' })
      if (p.args) chips.push({ kind: 'flag', label: String(p.args).slice(0, 22) })
      if (p.wait_exit) chips.push({ kind: 'flag', label: '等待退出', tone: 'blue' })
      if (p.save_to) {
        outputVar = String(p.save_to)
        chips.push({ kind: 'var_out', name: outputVar })
      }
      plainText = `启动 ${p.target || ''}`
      break
    }

    case 'window_activate':
    case 'window_wait': {
      const target = p.title_pattern || p.process_pattern || '未指定窗口'
      chips.push({ kind: 'target', prefix: step.type === 'window_wait' ? (p.state === 'close' ? '等待关闭' : '等待出现') : '激活', label: target })
      if (p.maximize) chips.push({ kind: 'flag', label: '最大化', tone: 'blue' })
      plainText = `窗口「${target}」`
      break
    }

    case 'uia_click':
    case 'uia_set_text':
    case 'uia_get_text': {
      const ctrl = p.control_name || p.automation_id || p.control_type || '未拾取控件'
      chips.push({ kind: 'selector', prefix: 'UIA', label: ctrl })
      if (p.window_title) chips.push({ kind: 'flag', label: String(p.window_title).slice(0, 16) })
      if (step.type !== 'uia_get_text' && p.silent) chips.push({ kind: 'flag', label: '后台静默', tone: 'emerald' })
      if (step.type === 'uia_click' && (p.toggle_state === 'check' || p.toggle_state === 'uncheck')) {
        chips.push({ kind: 'flag', label: p.toggle_state === 'check' ? '幂等勾选' : '取消勾选', tone: 'blue' })
      }
      if (step.type === 'uia_set_text' && p.text) chips.push({ kind: 'text', value: String(p.text).slice(0, 32) })
      if (step.type === 'uia_get_text') {
        const out = String(p.save_to || 'ctrl_text')
        outputVar = out
        chips.push({ kind: 'var_out', name: out })
      }
      plainText = `控件 ${ctrl}`
      break
    }

    case 'image_click':
    case 'image_wait': {
      if (p.template) {
        templatePreview = p.template
        chips.push({ kind: 'template', filename: p.template, confidence: p.confidence ?? 0.82 })
      } else {
        chips.push({ kind: 'flag', label: '待框选找图模板', tone: 'amber' })
      }
      if (step.type === 'image_wait') {
        chips.push({ kind: 'flag', label: p.state === 'disappear' ? '等待消失' : '等待出现', tone: 'blue' })
      }
      if (p.save_to) {
        const out = String(p.save_to)
        outputVar = out
        chips.push({ kind: 'var_out', name: out })
      }
      plainText = `模板 ${p.template || '未选'}`
      break
    }

    case 'ocr_click': {
      chips.push({ kind: 'text', prefix: '找字', value: p.query || '待填文字' })
      if (p.exact) chips.push({ kind: 'flag', label: '精确' })
      if (p.window_title) chips.push({ kind: 'flag', label: String(p.window_title).slice(0, 16) })
      plainText = `点击文字「${p.query || ''}」`
      break
    }

    case 'ocr_read': {
      const out = String(p.save_to || 'screen_text')
      outputVar = out
      const scope = p.region
        ? `框选区域 ${p.region.width}×${p.region.height}`
        : p.window_title
        ? `窗口「${String(p.window_title).slice(0, 16)}」`
        : '全屏识别'
      chips.push({ kind: 'flag', label: scope, tone: 'blue' })
      chips.push({ kind: 'var_out', name: out })
      plainText = `${scope} → {{${out}}}`
      break
    }

    case 'screenshot': {
      const out = String(p.save_to || 'shot_path')
      outputVar = out
      chips.push({ kind: 'flag', label: p.window_title ? `窗口「${String(p.window_title).slice(0, 16)}」` : '全屏留档' })
      chips.push({ kind: 'var_out', name: out })
      plainText = `截图 → {{${out}}}`
      break
    }

    case 'web_connect': {
      if (p.window_state === 'fullscreen') chips.push({ kind: 'flag', label: '全屏' })
      chips.push({ kind: 'flag', label: p.mode === 'persistent' ? '独立浏览器' : 'CDP 接管', tone: 'blue' })
      if (p.mode !== 'persistent' && p.cdp_url) chips.push({ kind: 'selector', label: p.cdp_url })
      plainText = p.mode === 'persistent' ? '启动独立浏览器' : `CDP ${p.cdp_url || ''}`
      break
    }

    case 'web_goto': {
      if (p.window_state === 'fullscreen') chips.push({ kind: 'flag', label: '全屏' })
      chips.push({ kind: 'selector', prefix: 'URL', label: p.url || 'https://' })
      plainText = p.url || ''
      break
    }

    case 'web_click':
    case 'web_wait':
    case 'web_select': {
      if (step.type === 'web_click' && p.action === 'hover') chips.push({ kind: 'flag', label: '仅悬停', tone: 'violet' })
      if (step.type === 'web_click' && p.within_current_card) chips.push({ kind: 'flag', label: '卡片内', tone: 'emerald' })
      chips.push({ kind: 'selector', label: p.selector || '未拾取元素' })
      if (step.type === 'web_click' && p.until_selector) {
        chips.push({ kind: 'flag', label: `直至 ${String(p.until_selector).slice(0, 18)}`, tone: 'amber' })
      }
      if (step.type === 'web_wait' && p.state) chips.push({ kind: 'flag', label: p.state })
      if (step.type === 'web_select' && (p.label || p.value)) chips.push({ kind: 'text', value: p.label || p.value })
      if (step.type === 'web_click' && Number(p.clicks || 1) > 1) chips.push({ kind: 'flag', label: `×${p.clicks}`, tone: 'blue' })
      plainText = p.selector || ''
      break
    }

    case 'web_input': {
      if (p.within_current_card) chips.push({ kind: 'flag', label: '卡片内', tone: 'emerald' })
      chips.push({ kind: 'selector', label: p.selector || '未拾取输入框' })
      if (p.text) chips.push({ kind: 'text', value: String(p.text).slice(0, 42) })
      if (p.press_enter) chips.push({ kind: 'flag', label: '↵ 回车', tone: 'blue' })
      plainText = `${p.selector || ''} ← ${p.text || ''}`
      break
    }

    case 'web_extract': {
      const out = String(p.save_to || 'web_data')
      outputVar = out
      if (p.within_current_card) chips.push({ kind: 'flag', label: '卡片内', tone: 'emerald' })
      chips.push({ kind: 'selector', label: p.selector || '未拾取元素' })
      chips.push({ kind: 'var_out', name: out })
      plainText = `提取 ${p.selector || ''} → {{${out}}}`
      break
    }

    case 'web_eval_js': {
      const out = String(p.save_to || 'js_result')
      outputVar = out
      const rawLines = String(p.script || '').split('\n')
      codePreview = { lines: rawLines.slice(0, 2), totalLines: rawLines.length, lang: 'js' }
      chips.push({ kind: 'var_out', name: out })
      plainText = `JS → {{${out}}}`
      break
    }

    case 'web_switch_tab': {
      if (p.close_current) {
        chips.push({ kind: 'flag', label: '关闭当前页签', tone: 'rose' })
      }
      if (!p.close_current || p.new_url || p.match || p.index != null) {
        chips.push({ kind: 'target', prefix: p.new_url ? '新建页签' : '切换页签', label: p.new_url || p.match || `#${p.index || 0}` })
      }
      plainText = p.close_current ? '关闭当前标签页' : (p.new_url || p.match || '')
      break
    }

    case 'web_scroll': {
      chips.push(p.selector ? { kind: 'selector', prefix: '滚至', label: p.selector } : { kind: 'flag', label: `ΔY ${p.delta_y ?? 600}px`, tone: 'blue' })
      plainText = p.selector || `滚动 ${p.delta_y ?? 600}px`
      break
    }

    case 'web_upload_file': {
      if (p.within_current_card) chips.push({ kind: 'flag', label: '卡片内', tone: 'emerald' })
      chips.push({ kind: 'selector', label: p.selector || '未选择上传控件' })
      const files = String(p.file_path || '').split(/\r?\n/).filter(Boolean)
      if (files.length) chips.push({ kind: 'text', value: files.length > 1 ? `${files.length} 个文件` : files[0] })
      plainText = `${p.selector || ''} ⇧ ${p.file_path || ''}`
      break
    }

    case 'web_download': {
      const out = String(p.save_to || 'download_path')
      outputVar = out
      if (p.within_current_card) chips.push({ kind: 'flag', label: '卡片内', tone: 'emerald' })
      chips.push(p.selector
        ? { kind: 'selector', prefix: '下载', label: p.selector }
        : { kind: 'target', prefix: '下载', label: p.url || p.filename || '文件' })
      chips.push({ kind: 'var_out', name: out })
      plainText = `下载 ${p.filename || p.url || p.selector || ''} → {{${out}}}`
      break
    }

    case 'human_approval': {
      const out = String(p.save_to || 'client_feedback')
      outputVar = out
      const typeLabel =
        p.approval_type === 'remote_takeover'
          ? '手机接管屏幕'
          : p.approval_type === 'text_input'
          ? '回复反写'
          : p.approval_type === 'click_point'
          ? '点图回传'
          : p.approval_type === 'choice'
          ? '多选审批'
          : '确认审批'
      chips.push({ kind: 'flag', label: typeLabel, tone: 'fuchsia' })
      if (p.approval_type === 'remote_takeover') {
        const title = String(p.title || '').trim()
        if (title) chips.push({ kind: 'text', value: title })
        const mode = p.takeover_plan?.resume
        if (mode === 'verify' || mode === 'auto') {
          chips.push({ kind: 'flag', label: mode === 'verify' ? '交还后复查' : '自动检测' })
        }
        plainText = title ? `手机接管屏幕 · ${title}` : '手机接管屏幕'
        break
      }
      if (p.capture_mode && p.capture_mode !== 'none') {
        const capMap: Record<string, string> = {
          region: '区域截图',
          full_screen: '全屏截图',
          web_selector: '网页截图',
          window: '窗口截图',
        }
        chips.push({ kind: 'flag', label: capMap[p.capture_mode] || p.capture_mode })
      }
      chips.push({ kind: 'var_out', name: out })
      plainText = `${typeLabel} → {{${out}}}`
      break
    }

    case 'pool_pop': {
      if (p.fresh) chips.push({ kind: 'flag', label: '额外取一条' })
      const out = String(p.save_to || 'pool_item')
      outputVar = out
      chips.push({ kind: 'target', prefix: '数据池', label: p.pool_name || '未选数据池' })
      chips.push({ kind: 'var_out', name: out })
      plainText = `取数 ${p.pool_name || ''} → {{${out}}}`
      break
    }

    case 'pool_push': {
      chips.push({ kind: 'target', prefix: '写入池', label: p.pool_name || '未选数据池' })
      const cellCount = p.cells && typeof p.cells === 'object' ? Object.keys(p.cells).length : 0
      if (cellCount > 0) chips.push({ kind: 'flag', label: `${cellCount} 个字段`, tone: 'emerald' })
      else if (p.value) chips.push({ kind: 'text', value: String(p.value).slice(0, 32) })
      plainText = `写入 ${p.pool_name || ''}`
      break
    }

    case 'pool_update': {
      chips.push({ kind: 'target', prefix: '更新行', label: p.pool_name || '当前循环行' })
      const cellCount = p.cells && typeof p.cells === 'object' ? Object.keys(p.cells).length : 0
      if (cellCount > 0) chips.push({ kind: 'flag', label: `更新 ${cellCount} 列`, tone: 'emerald' })
      if (p.status) chips.push({ kind: 'flag', label: p.status === 'available' ? '恢复可用' : '标为已用' })
      plainText = `更新 ${p.pool_name || '当前行'}`
      break
    }

    case 'pool_find': {
      const out = String(p.save_to || 'found_row')
      outputVar = out
      chips.push({ kind: 'target', prefix: '查表', label: p.pool_name || '未选数据表' })
      if (p.field_key) chips.push({ kind: 'condition', left: p.field_key, op: p.op || '=', right: String(p.value ?? '') })
      chips.push({ kind: 'var_out', name: out })
      plainText = `查询 ${p.pool_name || ''} → {{${out}}}`
      break
    }

    case 'wait': {
      const waitLimitMs = Number(p.max_wait_ms ?? 10000)
      const ms = Number(p.ms ?? 1000)
      plainText = p.smart_wait ? `智能等待 ≤${formatDurationCompact(waitLimitMs)} (原 ${formatDurationCompact(ms)})` : `固定等待 ${formatDurationCompact(ms)}`
      break
    }

    case 'set_var': {
      const out = String(p.key || 'my_var')
      outputVar = out
      chips.push({
        kind: 'var_assign',
        key: out,
        value: String(p.value ?? '').slice(0, 42) || '""',
        isExpr: !!p.is_expression,
      })
      plainText = `{{${out}}} = ${p.value ?? ''}`
      break
    }

    case 'condition_if': {
      const ct = p.cond_type || 'expr'
      if (ct === 'var_check') {
        const opTxt = COND_OP_MAP[p.op || 'contains'] || p.op || '包含'
        const needsTgt = !['not_empty', 'is_empty'].includes(p.op || 'contains')
        chips.push({
          kind: 'condition',
          negate: !!p.negate,
          left: `{{${p.var_name || 'card_text'}}}`,
          op: opTxt,
          right: needsTgt ? String(p.target || '') : undefined,
        })
        plainText = `若 {{${p.var_name || 'card_text'}}} ${opTxt} ${p.target || ''}`
      } else if (ct === 'screen_text') {
        const scope = p.use_current_card_region ? '卡片内' : p.region ? '框选区' : '屏幕'
        chips.push({
          kind: 'condition',
          negate: !!p.negate,
          left: `${scope}文字`,
          op: p.match_mode === 'not_exists' ? '未出现' : '出现',
          right: p.query || '',
        })
        plainText = `${scope}${p.match_mode === 'not_exists' ? '未出现' : '出现'}「${p.query || ''}」`
      } else if (ct === 'screen_image') {
        if (p.template) templatePreview = p.template
        const scope = p.use_current_card_region ? '卡片内' : '屏幕'
        chips.push({
          kind: 'condition',
          negate: !!p.negate,
          left: `${scope}图像`,
          op: p.match_mode === 'not_exists' ? '未出现' : '出现',
          right: p.template || '未选模板',
        })
        plainText = `${scope}图像 ${p.template || ''}`
      } else if (ct === 'web_element') {
        chips.push({
          kind: 'condition',
          negate: !!p.negate,
          left: `${p.within_current_card ? '卡片内 ' : ''}${p.selector || '元素'}`,
          op: p.match_mode || 'exists',
          right: p.target || undefined,
        })
        plainText = `网页元素 ${p.selector || ''}`
      } else {
        const expr = String(p.expression || 'True')
        chips.push({ kind: 'condition', negate: !!p.negate, left: expr, op: '' })
        plainText = expr
      }
      break
    }

    case 'loop_list': {
      const out = String(p.item_var || 'card_text')
      outputVar = out
      const sm = p.source_mode || 'web_cards'
      const flt = p.filter && typeof p.filter === 'object' ? p.filter : null
      const fltCount = flt && flt.enabled && Array.isArray(flt.conditions) ? flt.conditions.length : 0
      if (sm === 'web_cards') {
        chips.push({ kind: 'selector', prefix: '网页元素', label: p.selector || '待选择元素' })
        if (p.tab_match) chips.push({ kind: 'flag', label: `标签页:${String(p.tab_match).slice(0, 12)}` })
        else if (p.tab_index !== null && p.tab_index !== undefined && p.tab_index !== '')
          chips.push({ kind: 'flag', label: `标签页#${Number(p.tab_index) + 1}` })
      } else if (sm === 'uia_items') {
        chips.push({ kind: 'target', prefix: '桌面控件', label: p.window_title || p.uia_control_type || '待选择元素' })
      } else if (sm === 'ocr_items') {
        chips.push({ kind: 'text', prefix: 'OCR卡片', value: p.query || '待填文字' })
      } else if (sm === 'image_items') {
        if (p.template) templatePreview = p.template
        chips.push({ kind: 'flag', label: `找图 ${p.template || '待框选'}`, tone: 'amber' })
      } else {
        chips.push({ kind: 'coord', label: `网格 Δ(${p.step_x || 0}, ${p.step_y || 90})` })
      }
      if (sm !== 'web_cards' && sm !== 'uia_items' && p.window_title) {
        chips.push({ kind: 'flag', label: String(p.window_title).slice(0, 14) })
      }
      if (fltCount > 0) chips.push({ kind: 'flag', label: `过滤×${fltCount}`, tone: 'amber' })
      chips.push({ kind: 'flag', label: p.click_before_children === false ? '卡内操作' : '点开卡片', tone: 'emerald' })
      if (p.max_items) chips.push({ kind: 'flag', label: `限${p.max_items}张` })
      if (p.dedupe !== false) chips.push({ kind: 'flag', label: '防重' })
      if (p.auto_scroll !== false) chips.push({ kind: 'flag', label: '滚屏' })
      chips.push({ kind: 'var_out', name: out })
      plainText = `遍历列表 → {{${out}}}`
      break
    }

    case 'loop': {
      const lm = p.loop_mode || 'times'
      if (lm === 'data_pool') {
        const out = String(p.item_var || 'row')
        outputVar = out
        chips.push({ kind: 'target', prefix: '数据池', label: p.pool_name || '未选' })
        chips.push({ kind: 'var_out', name: out })
        if (p.reliable_consume === true) chips.push({ kind: 'flag', label: '可靠消费', tone: 'violet' })
        if (p.max_items) chips.push({ kind: 'flag', label: `限${p.max_items}轮` })
      } else if (lm === 'text_lines') {
        const out = String(p.item_var || 'kw')
        outputVar = out
        const cnt = String(p.items_text || '')
          .split('\n')
          .filter((x) => x.trim()).length
        chips.push({ kind: 'flag', label: `文本清单 · ${cnt} 项`, tone: 'violet' })
        chips.push({ kind: 'var_out', name: out })
      } else if (lm === 'for_each') {
        const out = String(p.item_var || 'item')
        outputVar = out
        chips.push({ kind: 'flag', label: `遍历 {{${p.items || 'items'}}}`, tone: 'violet' })
        chips.push({ kind: 'var_out', name: out })
      } else if (lm === 'while') {
        chips.push({ kind: 'selector', prefix: 'while', label: p.expression || 'True' })
        chips.push({ kind: 'flag', label: `上限 ${p.max_items || p.max_iterations || 50} 轮` })
      } else {
        chips.push({ kind: 'flag', label: `重复 ${p.times ?? 3} 次`, tone: 'violet' })
      }
      plainText = `循环 ${lm}`
      break
    }

    case 'loop_control': {
      const isBreak = (p.action || 'continue') === 'break'
      chips.push({
        kind: 'flag',
        label: isBreak ? '⏹ 跳出当前循环 (break)' : '⏭ 跳过本轮继续下一项 (continue)',
        tone: isBreak ? 'rose' : 'amber',
      })
      plainText = isBreak ? 'break' : 'continue'
      break
    }

    case 'http_request': {
      const out = String(p.save_to || 'http_resp')
      outputVar = out
      chips.push({ kind: 'method', method: (p.method || 'GET').toUpperCase(), url: p.url || 'https://' })
      chips.push({ kind: 'var_out', name: out })
      plainText = `${p.method || 'GET'} ${p.url || ''}`
      break
    }

    case 'call_workflow': {
      const targetWf = allWorkflows?.find((w) => w.id === p.workflow_id)
      const wfName = targetWf?.name || p.workflow_id || '未选择子流程'
      chips.push({ kind: 'target', prefix: '组件', label: wfName })
      if (targetWf) {
        const subLen = (targetWf.steps || []).length
        chips.push({ kind: 'flag', label: `${subLen} 步`, tone: 'blue' })
      }
      let varsObj: Record<string, any> = {}
      if (typeof p.variables === 'string' && p.variables.trim()) {
        try {
          varsObj = JSON.parse(p.variables)
        } catch {
          varsObj = {}
        }
      } else if (p.variables && typeof p.variables === 'object') {
        varsObj = p.variables
      }
      const entries = Object.entries(varsObj).slice(0, 2)
      for (const [k, v] of entries) {
        chips.push({ kind: 'selector', label: `${k}=${String(v).slice(0, 16)}` })
      }
      const subInputs = targetWf?.inputs || []
      const subOutputs = targetWf?.outputs || []
      if (subInputs.length > 0 || subOutputs.length > 0) {
        chips.push({ kind: 'flag', label: `契约 入${subInputs.length}/出${subOutputs.length}`, tone: 'emerald' })
      } else if (targetWf) {
        chips.push({ kind: 'flag', label: '全量继承', tone: 'amber' })
      }
      if (p.save_to) {
        chips.push({ kind: 'var_out', name: String(p.save_to) })
        outputVar = String(p.save_to)
      }
      plainText = `调用子流程 ${wfName}`
      break
    }

    case 'log_message': {
      const lvl = p.level || 'info'
      chips.push({
        kind: 'flag',
        label: lvl.toUpperCase(),
        tone: lvl === 'success' ? 'emerald' : lvl === 'warn' ? 'amber' : 'blue',
      })
      chips.push({ kind: 'text', value: String(p.message || '').slice(0, 56) })
      plainText = String(p.message || '')
      break
    }

    case 'python_script': {
      const rawLines = String(p.code || '')
        .split('\n')
        .filter((l) => l.trim().length > 0)
      codePreview = {
        lines: rawLines.slice(0, 3),
        totalLines: String(p.code || '').split('\n').length,
        lang: 'python',
      }
      chips.push({ kind: 'flag', label: `${codePreview.totalLines} 行 Python`, tone: 'violet' })
      plainText = `${codePreview.totalLines} 行 Python`
      break
    }

    case 'ai_ask': {
      const out = String(p.save_to || 'ai_reply')
      outputVar = out
      chips.push({ kind: 'text', value: String(p.prompt || '').slice(0, 52) })
      if (p.expect_json) chips.push({ kind: 'flag', label: 'JSON', tone: 'violet' })
      chips.push({ kind: 'var_out', name: out })
      plainText = String(p.prompt || '')
      break
    }

    case 'ai_vision': {
      const out = String(p.save_to || 'ai_pos')
      outputVar = out
      chips.push({ kind: 'text', value: String(p.prompt || '').slice(0, 52) })
      if (p.auto_click) chips.push({ kind: 'flag', label: '自动点击', tone: 'violet' })
      chips.push({ kind: 'var_out', name: out })
      plainText = String(p.prompt || '')
      break
    }

    case 'ai_agent': {
      const out = String(p.save_to || 'agent_result')
      outputVar = out
      const scopeLabel = p.scope === 'web' ? '网页' : p.scope === 'desktop' ? '桌面' : '自动'
      chips.push({ kind: 'text', value: String(p.goal || '').slice(0, 48) })
      chips.push({ kind: 'flag', label: `${scopeLabel} · ≤${p.max_steps || 12}步`, tone: 'violet' })
      if (p.allow_human_fallback !== false) chips.push({ kind: 'flag', label: '可转人工', tone: 'blue' })
      chips.push({ kind: 'var_out', name: out })
      plainText = String(p.goal || '')
      break
    }

    default: {
      const def = ACTION_MAP[step.type]
      plainText = def?.desc || step.type
      break
    }
  }

  return {
    tier,
    accent,
    chips,
    plainText,
    codePreview,
    templatePreview,
    outputVar,
  }
}
