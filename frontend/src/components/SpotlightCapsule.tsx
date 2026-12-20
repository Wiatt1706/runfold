import { useEffect, useMemo, useRef, useState } from 'react'
import { ExternalLink, Loader2, OctagonX, Play, Sparkles, X } from 'lucide-react'
import { api, type ArchitectResult } from '../api/client'
import { t } from '../locale'
import type { Workflow } from '../types'
import { useLiveVoice, type LiveVoiceMode } from '../hooks/useLiveVoice'
import { LiveVoiceBanner, LiveVoiceButton } from './ui/LiveVoiceControls'
import { AssistantText } from './ui/AssistantText'
import { LiveReply, useReplyProgress } from './ui/LiveReply'
import { FoldGlyph } from './ui/FoldGlyph'
import { RunfoldIcon } from './ui/BrandIcons'

type Props = {
  standalone?: boolean
  workflows?: Workflow[]
  onOpenWorkflow?: (id: string) => void
  onRefresh?: () => Promise<void>
  onClose?: () => void
}

/** Global Spotlight & Continuous Voice Capsule (`Alt+Space` / `/?spotlight=1`). */
export function SpotlightCapsule({
  standalone = false,
  workflows: providedWorkflows,
  onOpenWorkflow,
  onRefresh,
  onClose,
}: Props) {
  const [workflows, setWorkflows] = useState<Workflow[]>(providedWorkflows || [])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [reply, setReply] = useState('')
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [mode, setMode] = useState<LiveVoiceMode>('pragmatic')
  const [lastResult, setLastResult] = useState<ArchitectResult | null>(null)
  const inputRef = useRef<HTMLInputElement>(null)
  const abortRef = useRef<AbortController | null>(null)
  const stream = useReplyProgress()

  useEffect(() => {
    if (providedWorkflows) {
      setWorkflows(providedWorkflows)
    } else {
      void api.listWorkflows().then(setWorkflows).catch(() => undefined)
    }
    void api.getConfig().then(cfg => {
      if (cfg.ai_realtime_provider) {
        setMode(cfg.ai_realtime_provider)
      }
    }).catch(() => undefined)
  }, [providedWorkflows])

  useEffect(() => {
    setTimeout(() => inputRef.current?.focus(), 20)
    return () => abortRef.current?.abort()
  }, [])

  const liveVoice = useLiveVoice({
    mode,
    onPartialReply: txt => setReply(txt),
    onNotice: msg => setNotice(msg),
    onControl: evt => {
      setError('')
      setReply(evt.reply || t('已执行语音控制指令。', 'Voice control executed.'))
    },
    onResult: res => {
      setError('')
      setNotice('')
      setReply(res.reply || '')
      setLastResult(res)
      if (
        res.artifacts?.created_tables?.length ||
        res.artifacts?.created_workflows?.length ||
        res.artifacts?.created_schedules?.length
      ) {
        void onRefresh?.()
      }
    },
    onError: msg => setError(msg),
  })

  const matchedFlows = useMemo(() => {
    const q = input.trim().toLowerCase()
    if (!q) return workflows.slice(0, 4)
    return workflows
      .filter(w => (w.name || '').toLowerCase().includes(q) || (w.description || '').toLowerCase().includes(q))
      .slice(0, 4)
  }, [input, workflows])

  async function submitPrompt(raw = input.trim()) {
    if (!raw || busy) return
    abortRef.current?.abort()
    const ctrl = new AbortController()
    abortRef.current = ctrl
    setBusy(true)
    setError('')
    setNotice('')
    setLastResult(null)
    setReply('')
    try {
      const res = await api.architectWorkspace(
        raw,
        [],
        ctrl.signal,
        true,
        { home: true },
        undefined,
        stream.update,
      )
      if (ctrl.signal.aborted) return
      setInput('')
      setReply(res.reply || '')
      setLastResult(res)
      if (
        res.artifacts?.created_tables?.length ||
        res.artifacts?.created_workflows?.length ||
        res.artifacts?.created_schedules?.length
      ) {
        void onRefresh?.()
      }
    } catch (err) {
      if (!ctrl.signal.aborted) {
        setError(err instanceof Error ? err.message : t('指令执行失败', 'Failed to execute'))
      }
    } finally {
      if (abortRef.current === ctrl) {
        stream.clear()
        setBusy(false)
      }
    }
  }

  async function handleRunFlow(wf: Workflow) {
    try {
      await api.runWorkflow(wf.id)
      setReply(t(`已启动流程「${wf.name}」`, `Started workflow "${wf.name}"`))
    } catch (err) {
      setError(err instanceof Error ? err.message : t('启动流程失败', 'Failed to run workflow'))
    }
  }

  async function handleStopAll() {
    const res = await api.stopAllRuns().catch(() => ({ stopped: 0 }))
    setReply(res.stopped > 0 ? t(`已紧急停止 ${res.stopped} 个任务`, `Stopped ${res.stopped} active runs`) : t('当前无运行任务', 'No active runs'))
  }

  const card = (
    <div
      className="w-full max-w-[600px] bg-white/95 backdrop-blur-xl border border-slate-200 rounded-2xl shadow-[0_24px_64px_rgba(15,23,42,0.20)] overflow-hidden"
      onClick={e => e.stopPropagation()}
    >
      <div className="flex items-center gap-2.5 px-4 py-3 border-b border-slate-200/80">
        <RunfoldIcon className="w-6 h-6 shrink-0" />
        <input
          ref={inputRef}
          value={input}
          disabled={busy}
          maxLength={1600}
          onChange={e => setInput(e.target.value)}
          onKeyDown={e => {
            if (e.key === 'Escape' && !standalone && onClose) {
              liveVoice.stop()
              onClose()
            } else if (e.key === 'Enter' && !e.nativeEvent.isComposing) {
              e.preventDefault()
              void submitPrompt()
            }
          }}
          placeholder={t('说一句话或输入指令：例如「打开桌面微信」「总结今日运行」…', 'Speak or type any desktop/workflow command…')}
          className="flex-1 min-w-0 bg-transparent text-sm text-slate-900 placeholder:text-slate-400 outline-none"
        />
        <select
          aria-label={t('Live 模式', 'Live mode')}
          value={mode}
          disabled={liveVoice.active}
          onChange={e => setMode(e.target.value as LiveVoiceMode)}
          className="h-7 px-2 rounded-lg border border-slate-200 bg-slate-50 text-[11px] text-slate-700 disabled:opacity-50"
        >
          <option value="pragmatic">{t('省钱流', 'Pragmatic')}</option>
          <option value="openai_realtime">OpenAI Live</option>
          <option value="gemini_live">Gemini Live</option>
        </select>
        <LiveVoiceButton live={liveVoice} compact />
        <button
          type="button"
          onClick={() => void submitPrompt()}
          disabled={busy || !input.trim()}
          aria-label={t('发送', 'Send')}
          className="h-7 w-7 rounded-lg bg-blue-600 text-white inline-flex items-center justify-center disabled:opacity-40"
        >
          {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <FoldGlyph />}
        </button>
        {!standalone && onClose && (
          <button
            type="button"
            onClick={() => {
              liveVoice.stop()
              onClose()
            }}
            aria-label={t('关闭', 'Close')}
            className="h-7 w-7 rounded-lg text-slate-400 hover:bg-slate-100 inline-flex items-center justify-center"
          >
            <X className="w-4 h-4" />
          </button>
        )}
      </div>

      <div className="p-3 space-y-2.5 max-h-[60vh] overflow-y-auto">
        <LiveVoiceBanner live={liveVoice} compact />
        {notice && (
          <div className="rounded-lg bg-amber-50 border border-amber-200 px-3 py-1.5 text-[11px] text-amber-800">
            {notice}
          </div>
        )}
        {error && (
          <div role="alert" className="rounded-lg bg-rose-50 border border-rose-200 px-3 py-1.5 text-xs text-rose-700">
            {error}
          </div>
        )}
        {busy && <div className="rounded-xl bg-slate-50 border border-slate-200 p-2.5 text-xs"><LiveReply progress={stream.progress} /></div>}
        {!busy && reply && (
          <div className="rounded-xl bg-slate-50 border border-slate-200/80 px-3 py-2 text-xs text-slate-800 space-y-1.5">
            <AssistantText value={reply} />
            {lastResult?.workflow && onOpenWorkflow && (
              <button
                type="button"
                onClick={async () => {
                  const created = await api.createWorkflow({
                    name: lastResult.workflow!.name,
                    description: lastResult.workflow!.description,
                    mode: 'steps',
                    steps: lastResult.workflow!.steps,
                    script_code: lastResult.workflow!.script_code,
                  })
                  await onRefresh?.()
                  onOpenWorkflow(created.id)
                  onClose?.()
                }}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-blue-600 text-white text-[11px]"
              >
                <Sparkles className="w-3 h-3" />
                {t('打开为流程', 'Open workflow')}
              </button>
            )}
          </div>
        )}

        {matchedFlows.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-[11px] text-slate-400 mr-1">{t('快捷触发：', 'Quick run:')}</span>
            {matchedFlows.map(wf => (
              <button
                key={wf.id}
                type="button"
                onClick={() => void handleRunFlow(wf)}
                className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-slate-100 hover:bg-blue-50 hover:text-blue-700 text-[11px] text-slate-700 transition"
              >
                <Play className="w-3 h-3" />
                {wf.name}
              </button>
            ))}
          </div>
        )}
      </div>

      <div className="px-4 py-2 bg-slate-50/90 border-t border-slate-200/80 flex items-center justify-between text-[11px] text-slate-500">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => void handleStopAll()}
            className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-white border border-rose-200 text-rose-600 hover:bg-rose-50"
          >
            <OctagonX className="w-3 h-3" />
            {t('急停全部 (F12)', 'Stop All (F12)')}
          </button>
          {standalone && (
            <a
              href="/"
              className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-white border border-slate-200 text-slate-700 hover:bg-slate-100"
            >
              <ExternalLink className="w-3 h-3" />
              {t('完整工作台', 'Open Studio')}
            </a>
          )}
        </div>
        <span>Runfold Spotlight</span>
      </div>
    </div>
  )

  if (standalone) {
    return (
      <div className="min-h-screen w-full bg-slate-100/90 flex items-start justify-center p-4">
        {card}
      </div>
    )
  }

  return (
    <div
      className="fixed inset-0 z-[85] bg-slate-950/35 backdrop-blur-[2px] flex items-start justify-center pt-[12vh] px-4"
      onClick={() => {
        liveVoice.stop()
        onClose?.()
      }}
    >
      {card}
    </div>
  )
}
