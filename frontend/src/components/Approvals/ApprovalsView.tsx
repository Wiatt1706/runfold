import { useEffect, useState } from 'react'
import { Bell, CheckCheck, FlaskConical, LayoutGrid, RefreshCw, Smartphone } from 'lucide-react'
import { api } from '../../api/client'
import { t } from '../../locale'
import type { ActiveRunInfo, ApprovalItem } from '../../types'
import { ApprovalCard, AssistanceCard, type ApprovalDraft } from './ApprovalCard'

export interface ApprovalsViewProps {
  approvals: ApprovalItem[]
  activeRuns: ActiveRunInfo[]
  onRefresh: () => Promise<void>
  onOpenMobileModal: () => void
  onOpenDevices: () => void
  onNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void
}

export function ApprovalsView({
  approvals,
  activeRuns,
  onRefresh,
  onOpenMobileModal,
  onOpenDevices,
  onNotify,
}: ApprovalsViewProps) {
  const [showHistory, setShowHistory] = useState(false)
  const [expandedId, setExpandedId] = useState('')
  const [busy, setBusy] = useState(false)
  const [drafts, setDrafts] = useState<Record<string, ApprovalDraft>>({})

  const assists = activeRuns.filter(r => r.assistance)
  const pending = approvals.filter(a => a.status === 'pending')
  const history = approvals.filter(a => a.status !== 'pending')
  const visible = showHistory ? history : pending

  useEffect(() => {
    setDrafts(prev => Object.fromEntries(
      Object.entries(prev).filter(([id]) => approvals.some(a => a.id === id && a.status === 'pending')),
    ))
  }, [approvals])

  async function act(fn: () => Promise<unknown>) {
    if (busy) return
    setBusy(true)
    try {
      await fn()
      await onRefresh()
    } catch (e: any) {
      onNotify(e?.message || String(e), 'error')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="h-full overflow-y-auto bg-[#f8fafc]">
      <div className="mx-auto max-w-4xl px-5 py-6 space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <div className="grid size-10 place-items-center rounded-2xl bg-[#ebf1ff] text-[#365ce5]">
              <Bell size={19} />
            </div>
            <div>
              <h2 className="text-lg font-semibold text-slate-900">
                {t('人工审批与协助', 'Approvals & Assistance')}
                {pending.length + assists.length > 0 && (
                  <span className="ml-2 rounded-full bg-[#365ce5]/10 px-2 py-0.5 text-xs font-semibold text-[#365ce5]">
                    {pending.length + assists.length}
                  </span>
                )}
              </h2>
              <p className="text-xs text-slate-500">
                {t('集中处理流程挂起的确认、验证码标点与人工协助请求', 'Review workflow confirmations, point-marking captchas, and live assistance requests')}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button type="button" disabled={busy} className="af-btn-ghost text-xs" onClick={() => void act(() => Promise.resolve())}>
              <RefreshCw size={13} className={busy ? 'animate-spin' : ''} /> {t('刷新', 'Refresh')}
            </button>
            <button
              type="button"
              disabled={busy}
              className="af-btn-ghost text-xs"
              onClick={() => void act(async () => {
                const item = await api.createDemoApproval()
                setShowHistory(false)
                setExpandedId(item.id)
              })}
            >
              <FlaskConical size={13} /> {t('模拟请求', 'Test request')}
            </button>
            <button type="button" className="af-btn-ghost text-xs" onClick={onOpenMobileModal}>
              <Smartphone size={13} /> {t('手机配对', 'Pair phone')}
            </button>
            <button type="button" className="af-btn-ghost text-xs" onClick={onOpenDevices}>
              <LayoutGrid size={13} /> {t('中控画布', 'Control Canvas')}
            </button>
          </div>
        </div>

        <div className="flex items-center gap-2 border-b border-slate-200 pb-2">
          <button
            type="button"
            className={`rounded-lg px-3 py-1.5 text-xs font-medium ${!showHistory ? 'bg-[#ebf1ff] text-[#2542be]' : 'text-slate-600 hover:bg-slate-100'}`}
            onClick={() => setShowHistory(false)}
          >
            {t(`待处理 (${pending.length + assists.length})`, `Pending (${pending.length + assists.length})`)}
          </button>
          <button
            type="button"
            className={`rounded-lg px-3 py-1.5 text-xs font-medium ${showHistory ? 'bg-[#ebf1ff] text-[#2542be]' : 'text-slate-600 hover:bg-slate-100'}`}
            onClick={() => setShowHistory(true)}
          >
            {t(`历史记录 · ${history.length}`, `Recent history · ${history.length}`)}
          </button>
        </div>

        {!showHistory && assists.length > 0 && (
          <div className="space-y-2.5">
            {assists.map(run => (
              <AssistanceCard key={run.run_id} run={run} busy={busy} onAct={fn => void act(fn)} />
            ))}
          </div>
        )}

        {visible.length === 0 && (showHistory || assists.length === 0) ? (
          <div className="rounded-2xl border border-dashed border-slate-200 bg-white py-16 text-center space-y-2">
            <div className="mx-auto grid size-12 place-items-center rounded-2xl bg-emerald-50 text-emerald-600">
              <CheckCheck size={22} />
            </div>
            <div className="text-sm font-semibold text-slate-900">
              {showHistory ? t('暂无审批历史记录', 'No approval history yet') : t('暂无待处理的审批请求', 'All caught up')}
            </div>
            <p className="text-xs text-slate-500">
              {t('流程运行遇到人工确认、输入验证码或远程协助时会自动出现在这里。', 'Workflow approval and assistance requests will appear here in real time.')}
            </p>
          </div>
        ) : (
          <div className="space-y-2.5">
            {visible.map(item => (
              <ApprovalCard
                key={item.id}
                item={item}
                expanded={showHistory ? expandedId === item.id : (expandedId === item.id || (!expandedId && pending.length === 1))}
                onToggle={() => setExpandedId(expandedId === item.id ? '' : item.id)}
                draft={drafts[item.id] || {}}
                onDraftChange={next => setDrafts(prev => ({ ...prev, [item.id]: next }))}
                busy={busy}
                onAct={fn => void act(fn)}
              />
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
