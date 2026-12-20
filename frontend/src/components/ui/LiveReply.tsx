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
  propose_table: t('设计数据池', 'Designing a data pool'),
  list_tables: t('读取数据表', 'Reading tables'), list_workflows: t('查找流程', 'Finding workflows'),
  compile_workflow_script: t('检查流程步骤', 'Checking workflow steps'), create_table: t('创建数据表', 'Creating a table'),
  run_workflow_dry_run: t('预演流程', 'Previewing workflow'), plan_schedule: t('整理定时计划', 'Planning a schedule'),
  get_run_report: t('检查运行记录', 'Reviewing run history'), analyze_workflow_metrics: t('分析运行指标', 'Analyzing metrics'),
  execute_now: t('正在实时操作电脑…', 'Executing live action…'),
  save_memory: t('记录规则偏好', 'Saving preference'),
}

const subActionLabel: Record<string, string> = {
  web_click: t('点击网页元素', 'Clicking web element'),
  web_input: t('输入文本', 'Typing text'),
  web_goto: t('打开网页', 'Opening page'),
  web_scroll: t('滚动页面', 'Scrolling page'),
  desktop_uia_click: t('静默点击控件', 'Clicking control'),
  desktop_uia_type: t('写入控件内容', 'Typing into control'),
  desktop_click: t('点击桌面位置', 'Clicking screen'),
  desktop_type: t('输入文本', 'Typing text'),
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
