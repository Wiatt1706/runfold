import { clientRoute } from '../../runtime'
import { ChatHistory, useChatHistory } from '../ui/ChatHistory'
import { useChatScroll } from '../ui/useChatScroll'
import { LiveReply, useReplyProgress } from '../ui/LiveReply'
import { UsageBadge } from '../ui/UsageBadge'
import type { AIUsageSummary, Workflow as WorkflowModel } from '../../types'
import { useEffect, useRef, useState } from 'react'
import { Activity, ArrowUpRight, Clock3, Database, Loader2, Play, Search, Sparkles, Square, Workflow } from 'lucide-react'
import { api, type ArchitectResult, type SavedPCHost } from '../../api/client'
import { t } from '../../locale'
import { FoldGlyph } from '../ui/FoldGlyph'
import { LiveVoiceBanner, LiveVoiceButton } from '../ui/LiveVoiceControls'
import { VoiceMicButton, useVoiceAutoSend, type VoiceState } from '../ui/VoiceMicButton'
import { useLiveVoice } from '../../hooks/useLiveVoice'
import type { DeviceActions } from './useDeviceActions'
import type { DeviceState } from './useMobileSync'

interface Props {
  host: SavedPCHost
  device: DeviceState
  actions: DeviceActions
  openWorkflow: (id: string) => void
  onTakeOver: () => void
}

type Turn = {
  user: string
  assistant: string
  usage?: AIUsageSummary
  result?: ArchitectResult
}

/** Mobile remote AI control & voice rehearsal composer for orchestrating the connected PC. */
export function MobileAI({ host, device, actions, openWorkflow, onTakeOver }: Props) {
  const stream = useReplyProgress()
  const [turns, setTurns] = useState<Turn[]>([])
  const [input, setInput] = useState('')
  const [pending, setPending] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [runningId, setRunningId] = useState('')
  const [voiceAutoSend, toggleVoiceAutoSend] = useVoiceAutoSend()
  const [voice, setVoice] = useState<VoiceState>('idle')
  const web = !clientRoute.native
  const history = useChatHistory(web ? 'remote/' + (host.id || clientRoute.relay || 'direct') : undefined)
  const scroll = useChatScroll(true, history.current.id, !!pending, '.mc-main')
  const locked = busy || !!runningId || (web && voice !== 'idle')
  function switchChat(messages: Turn[]) {
    setTurns(messages)
    setInput('')
    setError('')
  }
  const abortRef = useRef<AbortController | null>(null)
  const liveVoice = useLiveVoice({
    target: host,
    onControl: (evt) => {
      setError('')
      setTurns((prev) => [
        ...prev,
        {
          user: `[${t('语音控制', 'Voice control')}]`,
          assistant: evt.reply || t('已执行打断控制。', 'Voice control applied.'),
        },
      ])
    },
    onResult: (res, userText) => {
      setError('')
      setTurns((prev) => [
        ...prev,
        {
          user: userText || `[${t('持续语音', 'Live voice')}]`,
          assistant: res.reply,
          usage: res.usage,
          result: res,
        },
      ])
      void actions.refresh()
    },
    onError: (msg) => setError(msg),
  })

  useEffect(() => {
    setTurns([])
    setBusy(false)
    stream.clear()
    setInput('')
    setPending('')
    setError('')
    liveVoice.stop()
    return () => {
      abortRef.current?.abort()
      abortRef.current = null
      liveVoice.stop()
    }
  }, [host.id, liveVoice.stop])

  const send = async (preset?: string) => {
    const text = (preset ?? input).trim()
    if (!text || locked || !actions.enabled) return
    abortRef.current?.abort()
    const ctrl = new AbortController()
    abortRef.current = ctrl
    setError('')
    setPending(text)
    if (!preset) setInput('')
    setBusy(true)
    try {
      const res = await api.architectWorkspace(text, turns, ctrl.signal, true, { home: true }, host, stream.update)
      if (ctrl.signal.aborted) return
      if (web) history.append(text, res.reply, res.usage)
      setTurns((prev) => [...prev, { user: text, assistant: res.reply, usage: res.usage, result: res }])
      void actions.refresh()
    } catch (err) {
      if (!preset && abortRef.current === ctrl) setInput(text)
      if (!ctrl.signal.aborted) {
        setError(err instanceof Error ? err.message : t('指令执行失败', 'Failed to run command'))
      }
    } finally {
      if (abortRef.current === ctrl) {
        abortRef.current = null
        stream.clear()
        setPending('')
        setBusy(false)
      }
    }
  }

  const launchWorkflow = async (wfId: string, name: string) => {
    if (runningId || !actions.enabled) return
    setRunningId(wfId)
    try {
      await api.runWorkflow(wfId, {}, undefined, host)
      actions.toast(t(`已在电脑启动「${name}」`, `Started "${name}" on PC`))
      void actions.refresh()
    } catch (err) {
      actions.toast(err instanceof Error ? err.message : t('启动失败', 'Failed to start'), false)
    } finally {
      setRunningId('')
    }
  }

  const saveAndRunPlan = async (
    plan: NonNullable<ArchitectResult['workflow']> | NonNullable<ArchitectResult['persist_suggestion']>,
  ) => {
    if (runningId || !actions.enabled) return
    setRunningId('plan')
    try {
      const wfInputs = plan.inputs?.map((inp) =>
        'key' in inp
          ? inp
          : {
              key: inp.name,
              type: (inp.type === 'number' || inp.type === 'boolean' || inp.type === 'json' || inp.type === 'any' ? inp.type : 'string') as 'string' | 'number' | 'boolean' | 'json' | 'any',
              required: !!inp.required,
              default: inp.default,
              desc: inp.description || inp.label || '',
            },
      )
      const wfOutputs = 'outputs' in plan ? plan.outputs : undefined
      const wfSettings = 'settings' in plan ? plan.settings : undefined
      const created = await api.createWorkflow(
        {
          name: plan.name,
          description: plan.description,
          mode: 'steps',
          steps: plan.steps,
          script_code: plan.script_code,
          ...(plan.variables ? { variables: plan.variables } : {}),
          ...(wfInputs ? { inputs: wfInputs } : {}),
          ...(wfOutputs ? { outputs: wfOutputs } : {}),
          ...(wfSettings ? { settings: wfSettings as WorkflowModel['settings'] } : {}),
        },
        host
      )
      await api.runWorkflow(created.id, {}, undefined, host)
      actions.toast(t(`已保存并在电脑启动「${created.name}」`, `Saved & started "${created.name}" on PC`))
      void actions.refresh()
    } catch (err) {
      actions.toast(err instanceof Error ? err.message : t('保存或启动失败', 'Save or run failed'), false)
    } finally {
      setRunningId('')
    }
  }

  const examples = [
    {icon:Activity, text:t('汇总今天的运行情况', 'Summarize today’s runs')},
    {icon:Search, text:t('分析最近一次失败的原因', 'Explain the latest failure')},
    {icon:Workflow, text:t('规划一个每天生成报表的流程', 'Plan a daily reporting workflow')},
  ]

  return (
    <section ref={scroll.panel} className="flex flex-col gap-3 min-h-full pb-1">
      <div className="mc-heading">
        <h2><Sparkles size={18} className="text-blue-600"/>{t('AI 遥控', 'AI remote')}</h2>
        <button className="mc-link" type="button" onClick={onTakeOver} disabled={device.status !== 'online'}>
          {t('远程桌面', 'Remote desktop')}
          <ArrowUpRight size={14} />
        </button>
      </div>

      {web && <div className="flex items-center justify-between gap-2 text-xs text-slate-600">
        <ChatHistory history={history} disabled={locked} onSwitch={switchChat}/>
        {turns.length > 0 && <button className="mc-link" disabled={locked}
          onClick={() => { history.select(); switchChat([]) }}>{t('新对话','New chat')}</button>}
      </div>}
      {web && history.failed && <p role="status" className="text-xs text-amber-800">
        {t('部分对话可能未保存，请检查浏览器存储。','Check browser storage. Some chats may be unsaved.')}
      </p>}
      {!turns.length && !pending && (
        <div className="mc-card mc-list">
          {examples.map(({icon:Icon, text}) => (
            <button key={text} type="button" disabled={locked || !actions.enabled}
              onClick={() => void send(text)} className="mc-row">
              <Icon size={18} className="text-blue-600 shrink-0"/>
              {text}
              <ArrowUpRight size={16} className="ml-auto text-slate-400 shrink-0"/>
            </button>
          ))}
        </div>
      )}

      {(pending ? [...turns, { user: pending, assistant: '' }] : turns).map((turn: Turn, idx) => {
        const art = turn.result?.artifacts
        const exec = turn.result?.execution
        const plan = turn.result?.workflow || turn.result?.persist_suggestion
        const showPlanBtn = !!plan && !(art?.created_workflows?.length)
        return (
          <div key={history.current.id + idx} className="flex flex-col gap-2">
            <div className="self-end max-w-[88%] whitespace-pre-wrap break-words rounded-2xl rounded-br-sm bg-blue-100 text-blue-950 px-3.5 py-2 text-sm leading-relaxed">
              {turn.user}
            </div>
            <div className="mc-card p-3 flex flex-col gap-2 text-xs text-slate-700">
              <LiveReply progress={idx === turns.length ? stream.progress : undefined}
                answer={idx === turns.length ? undefined : turn.assistant}/>

              {idx < turns.length && (turn.usage || turn.result?.usage) && (
                <div><UsageBadge usage={turn.usage || turn.result?.usage} compact showZero /></div>
              )}

              {exec && (
                <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                  <span className={`px-2 py-0.5 rounded-full ${exec.success ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-800'}`}>
                    {exec.success ? t('电脑已执行', 'Executed') : t('需复核', 'Needs review')} · {exec.steps_used}{t('步', ' steps')}
                  </span>
                  <span className="text-slate-500">
                    {t(`结构${exec.structure_only_steps}/截图${exec.vision_frames_used}`, `${exec.structure_only_steps} struct / ${exec.vision_frames_used} img`)}
                  </span>
                </div>
              )}

              {!!art?.created_tables?.length && (
                <div className="flex flex-wrap gap-1.5">
                  {art.created_tables.map((tbl) => (
                    <span key={tbl.id} className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 text-[11px]">
                      <Database size={11} />
                      {tbl.name} ({tbl.row_count})
                    </span>
                  ))}
                </div>
              )}

              {!!art?.created_schedules?.length && (
                <div className="flex flex-wrap gap-1.5">
                  {art.created_schedules.map((sch, i) => (
                    <span key={`cs-${i}`} className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-blue-50 text-blue-700 text-[11px]">
                      <Clock3 size={11} />
                      {t('已建定时：', 'Schedule: ')}{sch.name}
                    </span>
                  ))}
                </div>
              )}

              {!!art?.planned_schedules?.length && (
                <div className="flex flex-wrap gap-1.5">
                  <p className="w-full text-[11px] text-amber-800">
                    {t('以下定时计划尚未启用，立即运行只执行一次。', 'Schedules are pending. Run starts a single execution.')}
                  </p>
                  {art.planned_schedules.map((sch, i) => (
                    <span key={i} className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-amber-50 text-amber-800 text-[11px]">
                      <Clock3 size={11} />
                      {sch.name}
                    </span>
                  ))}
                </div>
              )}

              {!!art?.created_workflows?.length && (
                <div className="flex flex-col gap-1.5 pt-1">
                  {art.created_workflows.map((wf) => (
                    <div key={wf.id} className="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-xl bg-slate-50 border border-slate-200">
                      <span className="inline-flex items-center gap-1.5 font-medium text-slate-800 truncate">
                        <Workflow size={13} className="text-blue-600 shrink-0" />
                        <span className="truncate">{wf.name}</span>
                        <small className="text-slate-400">({wf.step_count})</small>
                      </span>
                      <div className="flex items-center gap-1.5 shrink-0">
                        <button
                          type="button"
                          onClick={() => openWorkflow(wf.id)}
                          className="px-2 py-1 rounded-lg text-[11px] bg-white border border-slate-200 text-slate-700"
                        >
                          {t('详情', 'View')}
                        </button>
                        <button
                          type="button"
                          disabled={!!runningId || !actions.enabled}
                          onClick={() => void launchWorkflow(wf.id, wf.name)}
                          className="inline-flex items-center gap-1 px-2 py-1 rounded-lg text-[11px] bg-blue-600 text-white disabled:opacity-50"
                        >
                          <Play size={11} />
                          {t('执行', 'Run')}
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}

              {showPlanBtn && plan && (
                <div className="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-xl bg-blue-50/70 border border-blue-200">
                  <span className="font-medium text-blue-900 truncate">
                    {plan.name} · {plan.steps.length} {t('步', 'steps')}
                  </span>
                  <button
                    type="button"
                    disabled={!!runningId || !actions.enabled}
                    onClick={() => void saveAndRunPlan(plan)}
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-[11px] bg-blue-600 text-white shrink-0 disabled:opacity-50"
                  >
                    {runningId === 'plan' ? <Loader2 size={11} className="animate-spin" /> : <Play size={11} />}
                    {t('保存并立即运行', 'Save & run')}
                  </button>
                </div>
              )}
            </div>
          </div>
        )
      })}

      {error && (
        <div role="alert" className="rounded-xl bg-rose-50 border border-rose-200 px-3 py-2 text-xs text-rose-700">
          {error}
        </div>
      )}

      {!web && <LiveVoiceBanner live={liveVoice} compact />}
      {scroll.paused && <button className="sticky bottom-32 self-center rounded-full bg-white shadow px-3 py-2 text-blue-700 text-xs"
        onClick={scroll.latest}>{t('回到最新','Jump to latest')}</button>}
      <div className="mc-card p-3 mt-auto flex flex-col gap-2 focus-within:border-blue-400 sticky bottom-0">
        <textarea
          rows={2}
          maxLength={1600}
          disabled={busy || !actions.enabled}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault()
              void send()
            }
          }}
          aria-label={t('任务指令', 'Task instructions')}
          placeholder={t('想让电脑做什么？', 'What should your PC do?')}
          className="w-full resize-none bg-transparent text-xs text-slate-800 placeholder:text-slate-400 focus:outline-none px-1"
        />
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs text-slate-500">
            {device.workflows && t(`已同步 ${device.workflows.length} 个流程`, `${device.workflows.length} flows synced`)}
          </span>
          <div className="flex items-center gap-1.5">
            {!web && <>
              <LiveVoiceButton live={liveVoice} compact disabled={busy || !actions.enabled} />
              <button
                type="button"
                onClick={toggleVoiceAutoSend}
                aria-pressed={voiceAutoSend}
                className={`h-7 px-2 rounded-lg text-[11px] border transition ${
                  voiceAutoSend
                    ? 'bg-blue-50 text-blue-700 border-blue-200 font-medium'
                    : 'text-slate-500 border-transparent hover:bg-slate-100'
                }`}
              >
                {t('语音直发', 'Auto-send')}
              </button>
            </>}
            <VoiceMicButton
              onStateChange={setVoice}
              compact
              target={host}
              disabled={busy || !actions.enabled}
              onTranscript={(txt) => {
                const merged = input.trim() ? `${input.trim()} ${txt}` : txt
                if (!web && voiceAutoSend) {
                  void send(merged)
                } else {
                  setInput(prev => [prev.trim(), txt].filter(Boolean).join(' ').slice(0, 1600))
                }
              }}
              onError={(msg) => setError(msg)}
            />
            {busy ? (
              <button
                type="button"
                aria-label={t('取消', 'Cancel')}
                onClick={() => abortRef.current?.abort()}
                className="inline-flex items-center justify-center w-11 h-11 rounded-full bg-slate-800 text-white"
              >
                <Square size={12} fill="currentColor" />
              </button>
            ) : (
              <button
                type="button"
                aria-label={t('发送', 'Send')}
                disabled={locked || !actions.enabled || !input.trim()}
                onClick={() => void send()}
                className="inline-flex items-center justify-center w-11 h-11 rounded-full bg-blue-600 text-white disabled:opacity-40"
              >
                <FoldGlyph />
              </button>
            )}
          </div>
        </div>
      </div>
    </section>
  )
}
