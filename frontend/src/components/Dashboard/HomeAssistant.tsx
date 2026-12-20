import { ChatHistory, useChatHistory } from '../ui/ChatHistory'
import { useChatScroll } from '../ui/useChatScroll'
import { CopyText } from '../ui/AssistantText'
import { LiveReply, useReplyProgress } from '../ui/LiveReply'
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { ArrowDown, ArrowUpRight, Loader2, Pencil, Plus, Square, Settings2, ListFilter, Globe, Timer, Sparkles, Database, Clock3 } from 'lucide-react'
import { FoldGlyph } from '../ui/FoldGlyph'
import { api, type ArchitectResult } from '../../api/client'
import type { Workflow, WorkflowStep } from '../../types'
import { t } from '../../locale'
import { VoiceMicButton, type VoiceState } from '../ui/VoiceMicButton'

type Props = {
  children: ReactNode
  workflows: Workflow[]
  configure: () => void
  refresh: () => Promise<void>
  open: (id: string) => void
  run: (workflow: Workflow) => Promise<boolean>
}
const labels: Record<string,string> = {
  web_connect:'Connect browser', web_goto:'Open page', web_click:'Click element', web_input:'Fill field', web_wait:'Wait for element',
  web_extract:'Read text', window_activate:'Focus window', uia_click:'Click control', uia_set_text:'Set text',
  uia_get_text:'Read control', text_input:'Type', log_message:'Log', set_var:'Set variable',
  wait:'Wait', loop:'Loop', loop_list:'Loop list', condition_if:'If', ai_ask:'AI ask', ai_vision:'AI vision', ai_agent:'AI agent',
  pool_pop:'Pool pop', pool_push:'Pool push', pool_update:'Pool update', pool_find:'Pool find', human_approval:'Human assist',
}

function Preview({ steps }: { steps: WorkflowStep[] }) {
  return <ol>
    {steps.map(step => <li key={step.id}>
      <strong>{t(step.name, labels[step.type] || step.name)}</strong>
      <span>{step.type === 'wait' ? step.params.ms + ' ms' :
        Object.entries(step.params).filter(([key]) => !['window_state','on_item_error','loop_mode','cond_type'].includes(key))
          .map(([,value]) => String(value)).join(' · ')}</span>
      {!!step.children.length && <Preview steps={step.children} />}
      {!!step.else_children.length && <>{t('否则','Otherwise')}<Preview steps={step.else_children} /></>}
    </li>)}
  </ol>
}

export function HomeAssistant({ children, workflows, refresh, open, run, configure }: Props) {
  const history = useChatHistory('home')
  const { id, turns, title } = history.current
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const input = drafts[id] || ''
  function setInput(value: string) {
    setDrafts(old => ({ ...old, [id]: value }))
  }
  const stream = useReplyProgress()
  const [architectRes, setArchitectRes] = useState<ArchitectResult>()
  const [matches, setMatches] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const [pending, setPending] = useState('')
  const [error, setError] = useState('')
  const [needsModel, setNeedsModel] = useState(false)
  const [voice, setVoice] = useState<VoiceState>('idle')
  const locked = busy || voice !== 'idle'
  const composer = useRef<HTMLTextAreaElement>(null)
  const request = useRef<AbortController>()
  const started = !!(turns.length || pending || architectRes)
  const scroll = useChatScroll(started, id, !!pending)
  useEffect(() => () => request.current?.abort(), [])
  useLayoutEffect(() => {
    const box = composer.current
    if (box) {
      box.style.height = 'auto'
      box.style.height = Math.min(140, box.scrollHeight) + 'px'
    }
  }, [input, started])

  function switchChat() {
    setArchitectRes(undefined)
    setMatches([])
    setError('')
    setNeedsModel(false)
    requestAnimationFrame(() => composer.current?.focus({ preventScroll: true }))
  }
  const historyButton = <ChatHistory history={history} disabled={locked} onSwitch={switchChat}/>
  const append = history.append

  async function send(text = input.trim()) {
    if (!text || locked || request.current) return
    setError('')
    setNeedsModel(false)
    setInput('')
    setPending(text)
    setBusy(true)
    const controller = new AbortController()
    request.current = controller
    try {
      const res = await api.architectWorkspace(text, turns, controller.signal, true, { home: true }, undefined, stream.update)
      if (controller.signal.aborted) { setInput(text); return }
      setMatches([])
      if (typeof res.run_name === 'string') {
        const term = res.run_name.toLowerCase()
        const exact = workflows.filter(w => w.name.toLowerCase() === term)
        const found = exact.length ? exact : workflows.filter(w => w.name.toLowerCase().includes(term))
        setMatches(found.map(w => w.id))
        setArchitectRes(undefined)
        append(text, found.length ? t('选择要打开或运行的流程。','Choose a workflow to open or run.') :
          t('没有匹配的流程，试试「运行流程」。','No matches. Try “List workflows”.'))
        return
      }
      setArchitectRes(res)
      append(text, res.reply)
      if (res.artifacts.created_tables.length || res.artifacts.created_workflows.length || res.artifacts.created_schedules.length) {
        void refresh().catch(() => setError(t('内容已创建，刷新列表失败。', 'Created successfully, but the list could not refresh.')))
      }
    } catch (e: any) {
      setInput(text)
      setNeedsModel(e.status === 409 || e.status === 502)
      if (!controller.signal.aborted) setError(e.status === 409 ? t(e.message,'Connect an AI model for this request, or try a local example.') :
        e.status === 502 ? t(e.message,'The model did not respond. Check your settings and try again.') : e.message)
    } finally {
      request.current = undefined
      stream.clear()
      setPending('')
      setBusy(false)
      requestAnimationFrame(() => composer.current?.focus({ preventScroll: true }))
    }
  }

  async function saveArchitectResult(target = architectRes?.workflow) {
    const wf = target
    if (!wf || busy || !wf.name.trim()) return
    setBusy(true)
    setError('')
    try {
      const created = await api.createWorkflow({
        name: wf.name.trim(),
        description: wf.description || '',
        steps: wf.steps,
        script_code: wf.script_code,
        mode: 'steps',
      })
      for (const sch of architectRes?.artifacts.planned_schedules || []) {
        await api.createSchedule({
          workflow_id: created.id,
          name: sch.name,
          trigger_type: sch.trigger_type,
          cron_expr: sch.cron_expr || undefined,
          interval_seconds: sch.interval_seconds || undefined,
          run_at: sch.run_at || undefined,
          enabled: !!sch.enabled,
        })
      }
      setArchitectRes(undefined)
      setMatches([created.id])
      append(t('保存方案并进入编辑器', 'Save workflow and open editor'), t('流程与关联配置已保存。', 'Workflow and schedules saved.'))
      await refresh()
      open(created.id)
    } catch (e: any) { setError(e.message) }
    finally { setBusy(false) }
  }

  async function launch(w: Workflow) {
    setBusy(true)
    try {
      if (await run(w)) {
        setMatches([])
        append(t('运行 ','Run ') + w.name, t('已启动，按 F12 停止。','Started. Press F12 to stop.'))
      }
    } finally { setBusy(false) }
  }

  return <section className="chat" data-started={started}>
    {started ? <div className="chat-top">
      <div className="thread-title"><img src="./icon.svg" alt="Runfold"/>
        <strong title={title || pending}>{title || pending}</strong>
      </div>
      {historyButton}
      <button className="new-chat" onClick={() => { history.select(); switchChat() }} disabled={locked}>
        <Plus/>{t('新对话','New chat')}
      </button>
    </div> :
      <div className="welcome">
        <div className="welcome-art" aria-hidden="true">
          <svg viewBox="0 0 356 120" fill="none">
            <path d="M0 97H62Q74 97 83 88L113 58Q122 49 134 49H247M93 7H144Q156 7 165 16L191 42Q198 49 209 49" stroke="currentColor"/>
            <path d="M42 72H69Q77 72 84 65L109 40Q116 33 128 33H253M117 108H164Q176 108 185 99L209 75Q218 66 230 66H331" stroke="currentColor" strokeDasharray="4 5"/>
            <g fill="white" stroke="#8db5fa" strokeWidth="1.5">
              <circle cx="142" cy="49" r="4"/><circle cx="164" cy="108" r="3"/><circle cx="91" cy="80" r="3"/>
            </g>
          </svg>
          <img src="./icon.svg" alt=""/>
        </div>
        <h1>{t('今天想自动化什么？','What would you like to automate?')}</h1>
        <p>{t('用一句话描述任务，生成可编辑的流程。','Describe a task to turn it into an editable workflow.')}</p>
      </div>}
    {started && <div className="thread-frame">
      <div className="thread" ref={scroll.panel} role="log" aria-label={t('对话内容','Conversation')}>
        <div ref={scroll.content} key={id}>
          {(pending ? [...turns, { user: pending, assistant: '' }] : turns).map(({user,assistant},i) => {
            const live = i === turns.length
            return <div className="exchange" key={i}>
              <div className="user-message">
                {!live && <button aria-label={t('重新编辑问题','Edit prompt')} title={t('重新编辑问题','Edit prompt')}
                  disabled={locked || !!input} onClick={() => {
                    setInput(user)
                    composer.current?.focus({ preventScroll: true })
                  }}><Pencil/></button>}
                <p className="bubble">{user}</p>
              </div>
              <div className="reply">
                <img src="./icon.svg" alt="Runfold"/>
                <div className="answer">
                  <LiveReply progress={live ? stream.progress : undefined} answer={live ? undefined : assistant}/>
                  {!live && <div className="answer-actions"><CopyText value={assistant} label={t('复制回复','Copy reply')}/></div>}
                </div>
              </div>
            </div>
          })}
          {!pending && architectRes && (architectRes.workflow || architectRes.execution || architectRes.persist_suggestion || architectRes.artifacts.created_tables.length > 0 || architectRes.artifacts.created_workflows.length > 0 || architectRes.artifacts.planned_schedules.length > 0) && (
            <div className="plan glass">
              <small>{architectRes.execution ? t('即时执行回执', 'Live execution') : architectRes.source === 'local' ? t('本地快速方案', 'Local plan') : t('AI 助手方案', 'AI plan')}</small>
              {architectRes.execution && (
                <div className="rounded-lg border border-slate-200 bg-white/80 p-2.5 text-xs space-y-1.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className={`px-2 py-0.5 rounded-full font-medium ${architectRes.execution.success ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-800'}`}>
                      {architectRes.execution.success ? t('执行完成', 'Completed') : architectRes.execution.needs_review ? t('结果待核对', 'Needs review') : t('未完成', 'Incomplete')}
                    </span>
                    <span className="text-slate-600">{architectRes.execution.steps_used} {t('步', 'steps')}</span>
                    <span className="text-slate-500">
                      {t(`结构直达 ${architectRes.execution.structure_only_steps} 步 / 视觉截图 ${architectRes.execution.vision_frames_used} 帧`,
                        `${architectRes.execution.structure_only_steps} structure-only / ${architectRes.execution.vision_frames_used} vision`)}
                    </span>
                  </div>
                  {architectRes.execution.action_trace.length > 0 && (
                    <div className="text-[11px] text-slate-600">
                      {architectRes.execution.action_trace.slice(-4).map(a => `${a.step}.${a.tool}${a.ok ? '' : '✕'}`).join(' → ')}
                    </div>
                  )}
                </div>
              )}
              {architectRes.artifacts.created_tables.length > 0 && (
                <div className="flex flex-wrap gap-1.5 text-xs">
                  {architectRes.artifacts.created_tables.map(tb => (
                    <span key={tb.id} className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-emerald-50 text-emerald-700 border border-emerald-200">
                      <Database size={12} />已建多维表：{tb.name} ({tb.row_count}行)
                    </span>
                  ))}
                </div>
              )}
              {architectRes.artifacts.created_workflows.length > 0 && (
                <div className="flex flex-wrap gap-1.5 text-xs">
                  {architectRes.artifacts.created_workflows.map(sw => (
                    <button key={sw.id} type="button" onClick={() => open(sw.id)}
                      className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-violet-50 text-violet-700 border border-violet-200 hover:bg-violet-100">
                      <Sparkles size={12} />子流程：{sw.name} ({sw.step_count}步)
                    </button>
                  ))}
                </div>
              )}
              {architectRes.artifacts.planned_schedules.length > 0 && (
                <div className="flex flex-wrap gap-1.5 text-xs">
                  {architectRes.artifacts.planned_schedules.map((sch, idx) => (
                    <span key={idx} className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-amber-50 text-amber-800 border border-amber-200">
                      <Clock3 size={12} />定时规则：{sch.name} ({sch.cron_expr || `${sch.interval_seconds}s`})
                    </span>
                  ))}
                </div>
              )}
              {architectRes.workflow && (
                <>
                  <input
                    aria-label={t('流程名称','Workflow name')}
                    maxLength={48}
                    value={architectRes.workflow.name}
                    onChange={e => setArchitectRes({ ...architectRes, workflow: { ...architectRes.workflow!, name: e.target.value } })}
                  />
                  <Preview steps={architectRes.workflow.steps} />
                  <button className="primary" disabled={locked || !architectRes.workflow.name.trim()} onClick={() => void saveArchitectResult()}>
                    {t('保存并进入编辑器','Save and open editor')}<ArrowUpRight/>
                  </button>
                </>
              )}
              {!architectRes.workflow && architectRes.persist_suggestion && (
                <div className="rounded-lg border border-blue-200 bg-blue-50/70 p-2.5 text-xs space-y-2">
                  <div className="text-blue-900 font-medium">
                    {t(`可将刚才的操作沉淀为「${architectRes.persist_suggestion.name}」以便以后复用或定时`,
                      `Save "${architectRes.persist_suggestion.name}" as a reusable workflow?`)}
                  </div>
                  <button className="primary" disabled={locked} onClick={() => void saveArchitectResult(architectRes.persist_suggestion)}>
                    {t('沉淀为可复用流程','Save as reusable workflow')}<ArrowUpRight/>
                  </button>
                </div>
              )}
            </div>
          )}
          {!pending && workflows.filter(w => matches.includes(w.id)).map(w => <div key={w.id} className="match glass">
            <button onClick={() => open(w.id)}>{w.name}<ArrowUpRight/></button>
            <button className="primary" disabled={locked} onClick={() => launch(w)}>{t('确认运行','Confirm run')}</button>
          </div>)}
          {!pending && busy && <div role="status" className="reply"><Loader2 className="animate-spin"/>{t('处理中…','Working…')}</div>}
        </div>
      </div>
      {scroll.paused && <button className="back-latest" onClick={scroll.latest}><ArrowDown/>{t('回到最新','Jump to latest')}</button>}
    </div>}
    {history.failed && <p role="status" className="chat-warning">{t('浏览器存储不可用，部分对话可能无法保存。','Browser storage unavailable. Some chats may not be saved.')}</p>}
    {error && <div role="alert" className="chat-error">
      <span>{error}</span>
      {needsModel && <button onClick={configure}>{t('配置 AI 模型','Configure AI')}</button>}
    </div>}
    <div className="composer glass">
      <textarea ref={composer} aria-label={t('描述流程','Describe a task')} rows={1} value={input} disabled={busy} maxLength={1600}
        placeholder={started ? t('继续提问或补充任务细节…', 'Ask a follow-up or add details…') : t('例如，每天上午 9 点把昨天的订单汇总成表格…','For example, summarize yesterday’s orders at 9 AM…')}
        onChange={e => setInput(e.target.value)} onKeyDown={e => {
          if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void send() }
        }}/>
      <div>
        <div className="chat-options">
          <button disabled={locked} className="model-settings" aria-label={t('模型设置','Model settings')} title={t('模型设置','Model settings')} onClick={configure}><Settings2/><span>{t('模型设置','Model settings')}</span></button>
          {!started && historyButton}
        </div>
        <div className="voice-tools">
          {input.length >= 1400 && <small>{input.length}/1600</small>}
          <VoiceMicButton
            compact
            disabled={busy}
            onStateChange={setVoice}
            onTranscript={text => {
              const merged = [composer.current?.value.trim(), text].filter(Boolean).join(' ')
              setInput(merged.slice(0, 1600))
              setError(merged.length > 1600 ? t('仅保留前 1600 字，请分段输入。', 'Only the first 1,600 characters fit. Please split the message.') : '')
              composer.current?.focus()
            }}
            onError={msg => { setError(msg); setNeedsModel(false) }}
          />
          {pending ? <button className="send" aria-label={t('取消','Cancel')} onClick={() => request.current?.abort()}><Square fill="currentColor"/></button> :
            <button className="send" aria-label={t('发送','Send')} title={t('发送 (Enter)','Send (Enter)')} onClick={() => send()} disabled={locked || !input.trim()}><FoldGlyph/></button>}
        </div>
      </div>
    </div>
    {!started && <>
      <div className="examples">
        <span>{t('试一试','Try')}</span>
        <button disabled={locked} onClick={() => send(t('打开 https://example.com 并记录第一个标题','Open https://example.com and log the first heading'))}><Globe/>{t('提取网页标题','Extract a heading')}</button>
        <button disabled={locked} onClick={() => send(t('等待 2 秒，然后输出日志：完成','Wait 2 seconds, then log: Done'))}><Timer/>{t('等待并记录结果','Wait and log')}</button>
        <button disabled={locked} onClick={() => send(t('设计一个每天上午 9 点汇总订单的流程，先列出需要确认的数据来源和字段','Plan a daily order summary at 9 AM. Ask about data sources and fields first.'))}><Sparkles/>{t('规划每日汇总','Plan a daily report')}</button>
        <button disabled={locked} onClick={() => send(t('运行流程','List workflows'))}><ListFilter/>{t('查找流程','Find a workflow')}</button>
      </div>
      {children}
    </>}
  </section>
}
