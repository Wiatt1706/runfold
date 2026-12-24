import { ChatHistory, useChatHistory } from '../ui/ChatHistory'
import { useChatScroll } from '../ui/useChatScroll'
import { CopyText } from '../ui/AssistantText'
import { LiveReply, useReplyProgress } from '../ui/LiveReply'
import { UsageBadge, sumAIUsage } from '../ui/UsageBadge'
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import {
  ArrowDown, ArrowUpRight, CheckCircle2, CircleDot, Clock3, Database, Globe,
  Loader2, Pencil, Play, Plus, Settings2, Sparkles, Square, Timer, Zap,
} from 'lucide-react'
import { FoldGlyph } from '../ui/FoldGlyph'
import { api, type ArchitectResult } from '../../api/client'
import type { Workflow, WorkflowStep } from '../../types'
import { t } from '../../locale'
import { VoiceMicButton, type VoiceState } from '../ui/VoiceMicButton'

type SchedulePreset = 'none' | 'daily_9' | 'weekday_9' | 'hourly'

const SCHEDULE_PRESETS: Array<{ id: SchedulePreset; label: string }> = [
  { id: 'none', label: t('仅保存（手动跑）', 'Manual only') },
  { id: 'daily_9', label: t('每天 09:00', 'Daily 09:00') },
  { id: 'weekday_9', label: t('工作日 09:00', 'Weekdays 09:00') },
  { id: 'hourly', label: t('每小时', 'Every hour') },
]

type Props = {
  children: ReactNode
  workflows: Workflow[]
  configure: () => void
  refresh: () => Promise<void>
  open: (id: string) => void
  run: (workflow: Workflow) => Promise<boolean>
  onQuickRecord?: () => Promise<void>
  recording?: boolean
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

export function HomeAssistant({ children, workflows, refresh, open, run, configure, onQuickRecord, recording }: Props) {
  const history = useChatHistory('home')
  const { id, turns, title } = history.current
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const input = drafts[id] || ''
  function setInput(value: string) {
    setDrafts(old => ({ ...old, [id]: value }))
  }
  const stream = useReplyProgress()
  const [architectRes, setArchitectRes] = useState<ArchitectResult>()
  const [persistName, setPersistName] = useState('')
  const [persistVars, setPersistVars] = useState<Record<string, string>>({})
  const [schedulePreset, setSchedulePreset] = useState<SchedulePreset>('none')
  const [savedTask, setSavedTask] = useState<{ workflow: Workflow; scheduleLabel: string; zeroAi: boolean } | null>(null)
  const [matches, setMatches] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const [pending, setPending] = useState('')
  const [error, setError] = useState('')
  const [needsModel, setNeedsModel] = useState(false)
  const [voice, setVoice] = useState<VoiceState>('idle')
  const locked = busy || voice !== 'idle'
  const composer = useRef<HTMLTextAreaElement>(null)
  const request = useRef<AbortController>()
  const started = !!(turns.length || pending || architectRes || savedTask)
  const scroll = useChatScroll(started, id, !!pending)
  useEffect(() => () => request.current?.abort(), [])
  useLayoutEffect(() => {
    const box = composer.current
    if (box) {
      box.style.height = 'auto'
      box.style.height = Math.min(140, box.scrollHeight) + 'px'
    }
  }, [input, started])

  function hydrateSuggestion(res: ArchitectResult) {
    setSavedTask(null)
    setSchedulePreset('none')
    const ps = res.persist_suggestion
    if (ps) {
      setPersistName(ps.name || '')
      const nextVars: Record<string, string> = {}
      for (const inp of ps.inputs || []) {
        nextVars[inp.name] = String((ps.variables && ps.variables[inp.name]) ?? inp.default ?? '')
      }
      setPersistVars(nextVars)
    } else {
      setPersistName('')
      setPersistVars({})
    }
  }

  function switchChat() {
    setArchitectRes(undefined)
    setSavedTask(null)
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
    setSavedTask(null)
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
        append(text, found.length ? t('选择要打开或运行的任务。','Choose a task to open or run.') :
          t('没有匹配的任务，试试「运行流程」。','No matches. Try “List workflows”.'))
        return
      }
      setArchitectRes(res)
      hydrateSuggestion(res)
      append(text, res.reply, res.usage)
      if (
        res.artifacts.created_tables.length ||
        res.artifacts.updated_tables.length ||
        res.artifacts.created_workflows.length ||
        res.artifacts.created_schedules.length ||
        (res.artifacts.updated_schedules?.length || 0) > 0
      ) {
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

  async function saveFromTrace(openAfter = false) {
    const ps = architectRes?.persist_suggestion
    if (!ps || busy) return
    const name = (persistName || ps.name || '').trim()
    if (!name) return
    setBusy(true)
    setError('')
    try {
      const saved = await api.createWorkflowFromTrace({
        trace_id: ps.trace_id || '',
        name,
        description: ps.description || '',
        script_code: ps.script_code,
        steps: ps.steps,
        inputs: ps.inputs || [],
        variables: persistVars,
        schedule_preset: schedulePreset,
        auto_publish: true,
      })
      const presetLabel = schedulePreset === 'none'
        ? ''
        : (SCHEDULE_PRESETS.find(p => p.id === schedulePreset)?.label || '')
      setArchitectRes(undefined)
      setSavedTask({ workflow: saved.workflow, scheduleLabel: presetLabel, zeroAi: saved.zero_ai })
      await refresh()
      if (openAfter) open(saved.workflow.id)
    } catch (e: any) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  async function saveArchitectResult(openAfter = false) {
    const wf = architectRes?.workflow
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
        ...(wf.variables ? { variables: wf.variables } : {}),
        ...(wf.inputs ? { inputs: wf.inputs } : {}),
        ...(wf.outputs ? { outputs: wf.outputs } : {}),
        ...(wf.settings ? { settings: wf.settings as Workflow['settings'] } : {}),
      })
      let scheduleLabel = ''
      const planned = architectRes?.artifacts.planned_schedules || []
      if (planned.length > 0) {
        for (const sch of planned) {
          await api.createSchedule({
            workflow_id: created.id,
            name: sch.name,
            trigger_type: sch.trigger_type,
            cron_expr: sch.cron_expr || undefined,
            interval_seconds: sch.interval_seconds || undefined,
            run_at: sch.run_at || undefined,
            enabled: !!sch.enabled,
            ...(sch.variables ? { variables: sch.variables } : {}),
            ...(sch.prevent_overlap !== undefined ? { prevent_overlap: sch.prevent_overlap } : {}),
            ...(sch.max_retries !== undefined ? { max_retries: sch.max_retries } : {}),
            ...(sch.timezone ? { timezone: sch.timezone } : {}),
            ...(sch.catch_up_missed !== undefined ? { catch_up_missed: sch.catch_up_missed } : {}),
          })
        }
        scheduleLabel = planned[0].cron_expr || t('已配置定时', 'Scheduled')
      } else if (schedulePreset !== 'none') {
        const cronMap: Record<Exclude<SchedulePreset, 'none'>, { trigger_type: 'cron' | 'interval'; cron_expr?: string; interval_seconds?: number }> = {
          daily_9: { trigger_type: 'cron', cron_expr: '0 9 * * *' },
          weekday_9: { trigger_type: 'cron', cron_expr: '0 9 * * 1-5' },
          hourly: { trigger_type: 'interval', interval_seconds: 3600 },
        }
        const cfg = cronMap[schedulePreset]
        const presetText = SCHEDULE_PRESETS.find(p => p.id === schedulePreset)?.label || ''
        await api.createSchedule({
          workflow_id: created.id,
          name: `${created.name} · ${presetText}`,
          ...cfg,
          enabled: true,
        })
        scheduleLabel = presetText
      }
      setArchitectRes(undefined)
      setSavedTask({ workflow: created, scheduleLabel, zeroAi: !wf.steps.some(s => s.type === 'ai_agent') })
      await refresh()
      if (openAfter) open(created.id)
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

  const sessionUsage = sumAIUsage(turns.map(x => x.usage))

  return <section className="chat" data-started={started}>
    {started ? <div className="chat-top">
      <div className="thread-title"><img src="./icon.svg" alt="Runfold"/>
        <strong title={title || pending}>{title || pending || savedTask?.workflow.name}</strong>
      </div>
      {turns.length > 1 && sessionUsage && (
        <UsageBadge usage={sessionUsage} compact prefix={t('本对话累计', 'Session')} className="shrink-0" />
      )}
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
        <h1>{t('想让电脑帮你做什么？','What should your computer do?')}</h1>
        <p>{t('说一句话立即执行，跑通后一键变成自动任务。','Describe a task to run it now, then turn it into a repeatable automation in one click.')}</p>
      </div>}
    {started && <div className="thread-frame">
      <div className="thread" ref={scroll.panel} role="log" aria-label={t('对话内容','Conversation')}>
        <div ref={scroll.content} key={id}>
          {(pending ? [...turns, { user: pending, assistant: '', usage: undefined }] : turns).map(({user,assistant,usage},i) => {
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
                  {!live && <div className="answer-actions flex flex-wrap items-center gap-2">
                    <CopyText value={assistant} label={t('复制回复','Copy reply')}/>
                    <UsageBadge usage={usage} showZero={!!usage} />
                  </div>}
                </div>
              </div>
            </div>
          })}

          {!pending && savedTask && (
            <div className="plan glass persist-saved">
              <div className="persist-saved-head">
                <CheckCircle2 size={18} className="text-emerald-600 shrink-0"/>
                <div>
                  <strong>{t(`已存为自动任务「${savedTask.workflow.name}」`, `Saved as "${savedTask.workflow.name}"`)}</strong>
                  <div className="persist-saved-meta">
                    {savedTask.zeroAi && <span className="persist-pill-green"><Zap size={12}/>{t('0 费用确定性复跑', 'Zero-AI replay')}</span>}
                    {savedTask.scheduleLabel && <span className="persist-pill-blue"><Clock3 size={12}/>{savedTask.scheduleLabel}</span>}
                  </div>
                </div>
              </div>
              <div className="persist-actions">
                <button type="button" className="primary" disabled={locked} onClick={() => void launch(savedTask.workflow)}>
                  <Play size={14}/>{t('立即再跑一次', 'Run again now')}
                </button>
                <button type="button" className="secondary-link" onClick={() => open(savedTask.workflow.id)}>
                  {t('查看步骤细节', 'Inspect steps')}<ArrowUpRight size={14}/>
                </button>
              </div>
            </div>
          )}

          {!pending && architectRes && (
            architectRes.workflow ||
            architectRes.execution ||
            architectRes.persist_suggestion ||
            architectRes.artifacts.created_tables.length > 0 ||
            architectRes.artifacts.updated_tables.length > 0 ||
            architectRes.artifacts.created_workflows.length > 0 ||
            architectRes.artifacts.created_schedules.length > 0 ||
            (architectRes.artifacts.updated_schedules?.length || 0) > 0 ||
            architectRes.artifacts.planned_schedules.length > 0
          ) && (
            <div className="plan glass persist-card">
              {architectRes.execution && (
                <div className="persist-exec-strip">
                  <span className={`px-2 py-0.5 rounded-full font-medium text-xs ${architectRes.execution.success ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-800'}`}>
                    {architectRes.execution.success ? t('已跑通', 'Completed') : architectRes.execution.needs_review ? t('结果待核对', 'Needs review') : t('未完成', 'Incomplete')}
                  </span>
                  <span className="text-xs text-slate-600">{architectRes.execution.steps_used} {t('步操作', 'steps')}</span>
                  {architectRes.persist_suggestion?.zero_ai && (
                    <span className="persist-pill-green"><Zap size={12}/>{t('可 0 费用自动复跑', 'Zero-AI repeatable')}</span>
                  )}
                </div>
              )}
              {architectRes.artifacts.created_tables.length > 0 && (
                <div className="flex flex-wrap gap-1.5 text-xs mb-2">
                  {architectRes.artifacts.created_tables.map(tb => (
                    <span key={tb.id} className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-emerald-50 text-emerald-700 border border-emerald-200">
                      <Database size={12} />{t('已建数据表：', 'Table: ')}{tb.name} ({tb.row_count})
                    </span>
                  ))}
                </div>
              )}
              {architectRes.artifacts.updated_tables.length > 0 && (
                <div className="flex flex-wrap gap-1.5 text-xs mb-2">
                  {architectRes.artifacts.updated_tables.map((tb, idx) => (
                    <span key={`${tb.id}-${idx}`} className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-teal-50 text-teal-700 border border-teal-200">
                      <Database size={12} />{t('已更新数据表：', 'Updated table: ')}{tb.name}
                      {tb.added ? ` (+${tb.added})` : tb.added_field ? ` (+列 ${tb.added_field})` : tb.created_view ? ` (+视图 ${tb.created_view})` : ''}
                    </span>
                  ))}
                </div>
              )}
              {architectRes.artifacts.created_workflows.length > 0 && (
                <div className="flex flex-wrap gap-1.5 text-xs mb-2">
                  {architectRes.artifacts.created_workflows.map(sw => (
                    <button key={sw.id} type="button" onClick={() => open(sw.id)}
                      className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-violet-50 text-violet-700 border border-violet-200 hover:bg-violet-100">
                      <Sparkles size={12} />{t('子任务：', 'Sub-task: ')}{sw.name} ({sw.step_count})
                    </button>
                  ))}
                </div>
              )}
              {(architectRes.artifacts.created_schedules.length > 0 || (architectRes.artifacts.updated_schedules?.length || 0) > 0) && (
                <div className="flex flex-wrap gap-1.5 text-xs mb-2">
                  {architectRes.artifacts.created_schedules.map((sch, idx) => (
                    <span key={`cs-${idx}`} className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-blue-50 text-blue-800 border border-blue-200">
                      <Clock3 size={12} />{t('已建定时：', 'Schedule: ')}{sch.name} ({sch.cron_expr || (sch.interval_seconds ? `${sch.interval_seconds}s` : sch.run_at || '')})
                    </span>
                  ))}
                  {(architectRes.artifacts.updated_schedules || []).map((sch, idx) => (
                    <span key={`us-${idx}`} className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-sky-50 text-sky-800 border border-sky-200">
                      <Clock3 size={12} />{sch.deleted ? t('已删定时：', 'Deleted: ') : t('已更新定时：', 'Updated: ')}{sch.name}
                    </span>
                  ))}
                </div>
              )}
              {architectRes.artifacts.planned_schedules.length > 0 && (
                <div className="flex flex-wrap gap-1.5 text-xs mb-2">
                  {architectRes.artifacts.planned_schedules.map((sch, idx) => (
                    <span key={idx} className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-amber-50 text-amber-800 border border-amber-200">
                      <Clock3 size={12} />{sch.name} ({sch.cron_expr || `${sch.interval_seconds}s`})
                    </span>
                  ))}
                </div>
              )}

              {!architectRes.workflow && architectRes.persist_suggestion && (
                <div className="persist-body">
                  <small>{t('把刚才的操作存成可重复任务', 'Save as repeatable task')}</small>
                  <input
                    aria-label={t('任务名称', 'Task name')}
                    maxLength={48}
                    value={persistName}
                    onChange={e => setPersistName(e.target.value)}
                    placeholder={t('给任务起个名字', 'Name this task')}
                  />
                  {(architectRes.persist_suggestion.summary_steps?.length || 0) > 0 && (
                    <ol className="persist-steps">
                      {(architectRes.persist_suggestion.summary_steps || []).slice(0, 6).map((label, idx) => (
                        <li key={idx}><strong>{label}</strong></li>
                      ))}
                    </ol>
                  )}
                  {(architectRes.persist_suggestion.inputs?.length || 0) > 0 && (
                    <div className="persist-inputs">
                      <span>{t('自动识别的可复用参数', 'Auto-detected inputs')}</span>
                      <div className="persist-input-grid">
                        {(architectRes.persist_suggestion.inputs || []).map(inp => (
                          <label key={inp.name}>
                            <small>{inp.label || inp.name}</small>
                            <input
                              value={persistVars[inp.name] ?? ''}
                              onChange={e => setPersistVars(old => ({ ...old, [inp.name]: e.target.value }))}
                            />
                          </label>
                        ))}
                      </div>
                    </div>
                  )}
                  <div className="persist-presets" role="group" aria-label={t('定时运行方式', 'Schedule preset')}>
                    {SCHEDULE_PRESETS.map(p => (
                      <button
                        key={p.id}
                        type="button"
                        aria-pressed={schedulePreset === p.id}
                        className="preset-chip"
                        onClick={() => setSchedulePreset(p.id)}
                      >
                        {p.label}
                      </button>
                    ))}
                  </div>
                  <div className="persist-actions">
                    <button type="button" className="primary" disabled={locked || !persistName.trim()} onClick={() => void saveFromTrace(false)}>
                      {t('一键存为自动任务', 'Save as repeatable task')}
                    </button>
                    <button type="button" className="secondary-link" disabled={locked || !persistName.trim()} onClick={() => void saveFromTrace(true)}>
                      {t('保存并编辑步骤', 'Save & edit steps')}<ArrowUpRight size={14}/>
                    </button>
                  </div>
                </div>
              )}

              {architectRes.workflow && (
                <>
                  <small>{architectRes.source === 'local' ? t('快速方案', 'Quick plan') : t('任务方案', 'Task plan')}</small>
                  <input
                    aria-label={t('流程名称','Workflow name')}
                    maxLength={48}
                    value={architectRes.workflow.name}
                    onChange={e => setArchitectRes({ ...architectRes, workflow: { ...architectRes.workflow!, name: e.target.value } })}
                  />
                  <Preview steps={architectRes.workflow.steps} />
                  {architectRes.artifacts.planned_schedules.length === 0 && (
                    <div className="persist-presets" role="group" aria-label={t('定时运行方式', 'Schedule preset')}>
                      {SCHEDULE_PRESETS.map(p => (
                        <button
                          key={p.id}
                          type="button"
                          aria-pressed={schedulePreset === p.id}
                          className="preset-chip"
                          onClick={() => setSchedulePreset(p.id)}
                        >
                          {p.label}
                        </button>
                      ))}
                    </div>
                  )}
                  <div className="persist-actions">
                    <button type="button" className="primary" disabled={locked || !architectRes.workflow.name.trim()} onClick={() => void saveArchitectResult(false)}>
                      {t('保存任务','Save task')}
                    </button>
                    <button type="button" className="secondary-link" disabled={locked || !architectRes.workflow.name.trim()} onClick={() => void saveArchitectResult(true)}>
                      {t('保存并进入编辑器','Save and open editor')}<ArrowUpRight size={14}/>
                    </button>
                  </div>
                </>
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
        placeholder={started ? t('继续说，或补充下一步细节…', 'Follow up or add details…') : t('例如：打开某网页查今天订单，或“每天上午 9 点汇总订单”','For example: check today’s orders on a site, or “summarize orders at 9 AM daily”')}
        onChange={e => setInput(e.target.value)} onKeyDown={e => {
          if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void send() }
        }}/>
      <div>
        <div className="chat-options">
          {onQuickRecord && (
            <button type="button" disabled={locked || recording} className="record-inline" onClick={() => void onQuickRecord()}>
              <CircleDot/><span>{recording ? t('启动录制中…', 'Starting…') : t('演示录制', 'Record')}</span>
            </button>
          )}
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
              setVoice('idle')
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
        <button disabled={locked} onClick={() => send(t('等待 2 秒，然后输出日志：完成','Wait 2 seconds, then log: Done'))}><Timer/>{t('快速试跑','Quick test')}</button>
        <button disabled={locked} onClick={() => send(t('设计一个每天上午 9 点汇总订单的流程，先列出需要确认的数据来源和字段','Plan a daily order summary at 9 AM. Ask about data sources and fields first.'))}><Sparkles/>{t('规划定时任务','Plan a schedule')}</button>
      </div>
      {children}
    </>}
  </section>
}
