import { memo, useLayoutEffect, useRef, useState } from 'react'
import { Loader2 } from 'lucide-react'
import { t } from '../../locale'
import type { OnChatUpdate } from '../../api/chatStream'
import { AssistantText } from './AssistantText'

interface Progress { text: string; tool: string }
const empty: Progress = { text: '', tool: '' }

// Only the active reply subscribes. Token arrivals never re-render the whole workspace.
export function createReplyStream() {
  let value = empty
  let reset = false
  const listeners = new Set<() => void>()
  const update: OnChatUpdate = event => {
    // Tool rounds can be seconds apart. Keep the old preview until replacement text arrives.
    if (event.type === 'reset') {
      reset = true
      value = { text: value.text, tool: '' }
    } else if (event.type === 'tool') value = { ...value, tool: event.name }
    else if (event.text) {
      value = { text: (reset ? '' : value.text) + event.text, tool: '' }
      reset = false
    }
    listeners.forEach(notify => notify())
  }
  const progress = {
    read: () => value,
    subscribe(notify: () => void) {
      listeners.add(notify)
      return () => { listeners.delete(notify) }
    },
  }
  return { progress, update, clear() { value = empty; reset = false } }
}

export function useReplyProgress() {
  return useState(createReplyStream)[0]
}

type Source = ReturnType<typeof createReplyStream>['progress']

// A short, bounded catch-up for batched network packets. Never split a surrogate pair.
export function advanceText(shown: string, target: string, elapsed: number, budget = 160) {
  const start = target.startsWith(shown) ? shown.length : 0
  const remaining = target.length - start
  const count = Math.max(1, Math.ceil(remaining * elapsed / Math.max(1, budget)))
  let end = start + count
  if (target.charCodeAt(end) >= 0xdc00 && target.charCodeAt(end) <= 0xdfff) end++
  return target.slice(0, end)
}

function useDisplay(source?: Source, answer?: string) {
  const [display, set] = useState<Progress>(() => ({ text: answer ?? '', tool: '' }))
  const shown = useRef(display.text)
  useLayoutEffect(() => {
    if (!source && shown.current === answer) return
    let frame: number | undefined
    let last = 0
    let deadline = 0
    const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches
    function draw(now: number) {
      frame = undefined
      const target = source?.read() ?? { text: answer ?? '', tool: '' }
      const elapsed = last ? Math.max(8, Math.min(now - last, 48)) : 16
      if (!last || now - last > 100) deadline = now + 144
      const budget = deadline - now + elapsed
      shown.current = reduce || target.tool || !target.text.startsWith(shown.current)
        ? target.text : advanceText(shown.current, target.text, elapsed, budget)
      last = shown.current === target.text ? 0 : now
      set({ text: shown.current, tool: target.tool })
      if (shown.current !== target.text) schedule()
    }
    function schedule() {
      if (frame === undefined) frame = requestAnimationFrame(draw)
    }
    const unsubscribe = source?.subscribe(schedule)
    if (source) schedule()
    else draw(performance.now())
    return () => {
      unsubscribe?.()
      if (frame !== undefined) cancelAnimationFrame(frame)
    }
  }, [source, answer])
  return display
}

const activity: Record<string, string> = {
  propose_table: t('设计数据池草稿', 'Designing a data pool'),
  list_tables: t('读取数据池列表', 'Reading data pools'),
  get_table_rows: t('查看数据池记录', 'Reading pool rows'),
  find_table_rows: t('条件检索数据池', 'Querying pool rows'),
  create_table: t('创建多维数据池', 'Creating data pool'),
  add_table_rows: t('写入数据池记录', 'Adding pool rows'),
  update_table_row: t('更新数据池行', 'Updating pool row'),
  update_table_schema: t('调整数据池字段与视图', 'Updating pool schema'),
  manage_table_rows: t('批量维护数据池行', 'Managing pool rows'),
  link_tables: t('关联多维数据池', 'Linking data pools'),
  list_workflows: t('查找已有流程', 'Finding workflows'),
  get_workflow_detail: t('读取流程源码与步骤索引', 'Inspecting workflow details'),
  create_subworkflow: t('创建可复用子流程', 'Creating sub-workflow'),
  compile_workflow_script: t('编译并自审流程步骤', 'Compiling & auditing workflow'),
  patch_workflow_steps: t('精准修补流程步骤', 'Patching workflow steps'),
  diagnose_workflow: t('静态体检流程健康度', 'Diagnosing workflow'),
  run_workflow_dry_run: t('静态预演流程结构', 'Previewing workflow'),
  list_schedules: t('查看定时任务列表', 'Listing schedules'),
  plan_schedule: t('规划或创建定时任务', 'Planning schedule'),
  update_schedule: t('调整定时任务配置', 'Updating schedule'),
  delete_schedule: t('移除定时任务', 'Deleting schedule'),
  preview_cron: t('校验 Cron 触发时间', 'Previewing cron times'),
  get_schedule_occurrences: t('查看定时触发记录', 'Reading schedule occurrences'),
  get_run_report: t('检查运行记录与指标', 'Reviewing run report'),
  list_runs: t('查看历史运行记录', 'Listing recent runs'),
  get_runtime_status: t('检测底座运行与队列状态', 'Checking runtime status'),
  analyze_workflow_metrics: t('分析步骤耗时与成功率', 'Analyzing workflow metrics'),
  diagnose_failed_run: t('深度诊断失败根因', 'Diagnosing failed run'),
  inspect_live_page: t('探测浏览器真实页面结构', 'Inspecting live browser DOM'),
  verify_web_selector: t('在真实页面实测选择器', 'Verifying web selector'),
  check_browser_status: t('检查浏览器 CDP 状态', 'Checking browser CDP status'),
  launch_browser_cdp: t('启动调试模式浏览器', 'Launching CDP browser'),
  list_desktop_windows: t('扫描当前桌面应用窗口', 'Listing desktop windows'),
  inspect_desktop_controls: t('探测桌面窗口真实 UIA 控件', 'Inspecting desktop UIA controls'),
  get_recent_execution_trace: t('读取近期操作轨迹', 'Reading execution trace'),
  execute_now: t('正在实时操作电脑…', 'Executing live action…'),
  save_memory: t('记录规则偏好', 'Saving preference'),
}

const subActionLabel: Record<string, string> = {
  web_click: t('点击网页元素', 'Clicking web element'),
  web_click_selector: t('按选择器点击网页元素', 'Clicking selector'),
  web_input: t('输入文本', 'Typing text'),
  web_goto: t('打开网页', 'Opening page'),
  web_scroll: t('滚动页面', 'Scrolling page'),
  web_extract: t('提取网页内容', 'Extracting web content'),
  web_list_tabs: t('查看标签页', 'Listing tabs'),
  web_switch_tab: t('切换或关闭标签页', 'Switching tab'),
  desktop_list_windows: t('列出桌面窗口', 'Listing windows'),
  desktop_activate_window: t('切换目标窗口', 'Activating window'),
  desktop_ocr_click: t('屏幕识字点击', 'Clicking OCR text'),
  desktop_uia_click: t('静默点击控件', 'Clicking control'),
  desktop_uia_type: t('写入控件内容', 'Typing into control'),
  desktop_click: t('点击桌面位置', 'Clicking screen'),
  desktop_type: t('输入文本', 'Typing text'),
  pool_list: t('查看数据池', 'Listing pools'),
  pool_find: t('检索数据池', 'Querying pool'),
  pool_pop: t('领取数据池任务', 'Popping pool row'),
  pool_push: t('写入数据池', 'Writing to pool'),
  pool_update: t('更新数据池行', 'Updating pool row'),
  request_screenshot: t('升级视觉截图确认', 'Capturing screenshot'),
  finish: t('核对执行结果', 'Finalizing result'),
}

function describeTool(tool: string): string {
  if (tool.startsWith('execute_now:')) {
    const sub = tool.slice('execute_now:'.length)
    return `${t('实时执行', 'Live action')} · ${subActionLabel[sub] || sub}`
  }
  return activity[tool] || t('正在处理工具结果…', 'Processing tool results…')
}

export const LiveReply = memo(function LiveReply({ progress, answer }: { progress?: Source; answer?: string }) {
  const { text, tool } = useDisplay(progress, answer)
  const ref = useRef<HTMLDivElement>(null)
  const follow = useRef(true)
  useLayoutEffect(() => {
    const panel = ref.current?.closest('[data-transcript]:not([data-follow])')
    if (!panel) return
    const onScroll = () => { follow.current = panel.scrollHeight - panel.clientHeight - panel.scrollTop < 64 }
    panel.addEventListener('scroll', onScroll)
    return () => panel.removeEventListener('scroll', onScroll)
  }, [])
  useLayoutEffect(() => {
    const panel = ref.current?.closest('[data-transcript]:not([data-follow])')
    if (panel && follow.current) panel.scrollTop = panel.scrollHeight
  }, [text, tool])

  return <div ref={ref} className="rf-live-answer" aria-busy={!!progress}>
    {text && <AssistantText value={text} streaming={!!progress || text !== answer}/>}
    {progress && <span role="status"><Loader2 size={14} className="animate-spin"/>
      {tool ? describeTool(tool)
        : text ? t('正在回复…', 'Responding…') : t('正在分析任务…', 'Working on your request…')}
    </span>}
  </div>
})
