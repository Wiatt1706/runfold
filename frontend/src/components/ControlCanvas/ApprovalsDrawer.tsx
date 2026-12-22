import React, { useEffect, useState } from 'react'
import {
  Bell,
  Check,
  CheckCheck,
  ChevronDown,
  Clock3,
  Crosshair,
  FlaskConical,
  Link2,
  Monitor,
  RefreshCw,
  ShieldAlert,
  Smartphone,
  Trash2,
  WifiOff,
  X,
} from 'lucide-react'
import { api } from '../../api/client'
import type { PeerStreamTelemetry } from '../../api/peers'
import { checkRun } from '../../api/remote'
import { t } from '../../locale'
import type { ActiveRunInfo, ApprovalItem, RemotePeer } from '../../types'

type Reply = {
  text?: string
  point?: { file: string; x: number; y: number }
}

export interface DeviceReminderItem {
  id: string
  peerId: string
  peerName: string
  deviceKind: 'desktop' | 'mobile'
  severity: 'action' | 'warn' | 'info'
  title: string
  detail: string
  timeLabel: string
  actionKind: 'pair' | 'reconnect' | 'approve-demo' | 'locate'
}

const kinds: Record<string, string> = {
  remote_takeover: t('远程接管', 'Takeover'),
  confirm: t('确认请求', 'Confirm'),
  choice: t('选项审批', 'Choice'),
  click_point: t('位置标记', 'Mark point'),
  text_input: t('文本输入', 'Text input'),
}

const states: Record<string, string> = {
  pending: t('待处理', 'Pending'),
  approved: t('已同意', 'Approved'),
  rejected: t('已拒绝', 'Rejected'),
  cancelled: t('已取消', 'Cancelled'),
  timeout: t('已超时', 'Timed out'),
}

interface Props {
  open: boolean
  approvals: ApprovalItem[]
  activeRuns: ActiveRunInfo[]
  peers: RemotePeer[]
  telemetryMap: Record<string, PeerStreamTelemetry>
  demoMode?: boolean
  onLocatePeer?: (peerId: string) => void
  onPairPeer?: (peer: RemotePeer) => void
  onReconnectPeer?: (peer: RemotePeer) => void
  onRefresh: () => Promise<void>
  onClose: () => void
  onNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void
}

export const ApprovalsDrawer: React.FC<Props> = ({
  open,
  approvals,
  activeRuns,
  peers,
  telemetryMap,
  demoMode = false,
  onLocatePeer,
  onPairPeer,
  onReconnectPeer,
  onRefresh,
  onClose,
  onNotify,
}) => {
  const [tab, setTab] = useState<'all' | 'devices' | 'approvals'>('all')
  const [showHistory, setShowHistory] = useState(false)
  const [expandedId, setExpandedId] = useState('')
  const [busy, setBusy] = useState(false)
  const [drafts, setDrafts] = useState<Record<string, Reply>>({})
  const [dismissedIds, setDismissedIds] = useState<Set<string>>(new Set())

  const assists = activeRuns.filter(run => run.assistance)
  const pendingApprovals = approvals.filter(a => a.status === 'pending')
  const historyApprovals = approvals.filter(a => a.status !== 'pending')

  const deviceReminders: DeviceReminderItem[] = []
  if (demoMode) {
    const demoSeeds: DeviceReminderItem[] = [
      {
        id: 'demo-rem-1',
        peerId: 'demo-m3',
        peerName: 'iPhone 16 Pro · AI 助手',
        deviceKind: 'mobile',
        severity: 'action',
        title: t('请求同步剪贴板与跨端粘贴', 'Clipboard sync request'),
        detail: t('来自移动端协作会话，确认后将同步至桌面工作站', 'Approve to sync clipboard across connected workstations'),
        timeLabel: t('刚刚', 'Just now'),
        actionKind: 'approve-demo',
      },
      {
        id: 'demo-rem-2',
        peerId: 'demo-d2',
        peerName: 'Windows 主机 · 自动化编排',
        deviceKind: 'desktop',
        severity: 'warn',
        title: t('流程步骤 #4 等待人工复核', 'Step #4 awaiting confirmation'),
        detail: t('已同步 6 台手机截图，等待确认继续执行批量发布', '6 mobile snapshots verified — awaiting confirmation'),
        timeLabel: t('2 分钟前', '2m ago'),
        actionKind: 'approve-demo',
      },
      {
        id: 'demo-rem-3',
        peerId: 'demo-d1',
        peerName: 'Mac Studio · 协同设计台',
        deviceKind: 'desktop',
        severity: 'info',
        title: t('设计师 Lin 正在协作预览画面', 'Designer Lin is collaborating'),
        detail: t('当前帧率 30fps · 延迟 11ms · 带宽节省 98%', 'Live 30fps · 11ms latency · 98% bandwidth saved'),
        timeLabel: t('5 分钟前', '5m ago'),
        actionKind: 'locate',
      },
    ]
    for (const item of demoSeeds) {
      if (!dismissedIds.has(item.id)) deviceReminders.push(item)
    }
  } else {
    for (const p of peers) {
      if (!p.has_key && !dismissedIds.has(`unpaired:${p.id}`)) {
        deviceReminders.push({
          id: `unpaired:${p.id}`,
          peerId: p.id,
          peerName: p.name,
          deviceKind: p.device_kind,
          severity: 'action',
          title: t('设备尚未完成配对授权', 'Device awaiting pairing'),
          detail: p.connect_code ? `${t('识别码', 'ID')}: ${p.connect_code}` : p.base_url,
          timeLabel: t('待配对', 'Unpaired'),
          actionKind: 'pair',
        })
      } else {
        const tel = telemetryMap[p.id]
        if ((tel?.status === 'offline' || tel?.status === 'error') && !dismissedIds.has(`offline:${p.id}`)) {
          deviceReminders.push({
            id: `offline:${p.id}`,
            peerId: p.id,
            peerName: p.name,
            deviceKind: p.device_kind,
            severity: 'warn',
            title: t('设备连接已断开', 'Device disconnected'),
            detail: tel.error || t('请检查目标设备网络或点击重连', 'Check device network or click Reconnect'),
            timeLabel: t('离线', 'Offline'),
            actionKind: 'reconnect',
          })
        }
      }
    }
  }

  const totalPending = pendingApprovals.length + assists.length + deviceReminders.length
  const visibleApprovals = showHistory ? historyApprovals : pendingApprovals

  useEffect(() => {
    setDrafts(prev => Object.fromEntries(Object.entries(prev).filter(([id]) =>
      approvals.some(a => a.id === id && a.status === 'pending'))))
  }, [approvals])

  if (!open) return null

  async function act(fn: () => Promise<unknown>) {
    if (busy) return
    setBusy(true)
    try {
      await fn()
      await onRefresh()
    } catch (e) {
      onNotify(String(e), 'error')
    } finally {
      setBusy(false)
    }
  }

  const dismissReminder = (id: string, msg?: string) => {
    setDismissedIds(prev => new Set(prev).add(id))
    if (msg) onNotify(msg, 'success')
  }

  const showDevicesSection = (tab === 'all' || tab === 'devices') && deviceReminders.length > 0
  const showAssistsSection = (tab === 'all' || tab === 'approvals') && assists.length > 0
  const showApprovalsSection = (tab === 'all' || tab === 'approvals') && (visibleApprovals.length > 0 || tab === 'approvals')
  const isCompletelyEmpty = !showDevicesSection && !showAssistsSection && visibleApprovals.length === 0

  return (
    <section
      className="cc-inbox-float"
      role="region"
      aria-label={t('中控提醒与待办', 'Control Center Reminders & Todos')}
      onPointerDown={(e) => e.stopPropagation()}
    >
      {/* Single Clean Header Row */}
      <div className="cc-inbox-head">
        <div className="flex items-center gap-2.5 min-w-0">
          <div className="size-8 rounded-xl bg-[#0071e3]/10 text-[#0071e3] grid place-items-center shrink-0">
            <Bell size={15} />
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <h2 className="text-[14px] font-semibold text-[#0f172a] tracking-[-0.01em]">{t('提醒待办', 'Reminders')}</h2>
              {totalPending > 0 && (
                <span className="px-1.5 py-0.5 rounded-full bg-[#0071e3]/10 text-[#0071e3] text-[10.5px] font-semibold leading-none">
                  {totalPending}
                </span>
              )}
            </div>
          </div>
        </div>

        {/* Centered Compact Tabs */}
        <div className="cc-inbox-tabs" role="tablist">
          {([
            ['all', t('全部', 'All')],
            ['devices', t('设备', 'Devices')],
            ['approvals', t('审批', 'Approvals')],
          ] as const).map(([key, label]) => (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={tab === key}
              onClick={() => setTab(key)}
            >
              {label}
            </button>
          ))}
        </div>

        {/* Quiet Utility Actions */}
        <div className="flex items-center gap-1 shrink-0">
          <button
            type="button"
            disabled={busy}
            className="cc-inbox-icon-btn"
            title={t('刷新待办', 'Refresh')}
            onClick={() => void act(async () => {})}
          >
            <RefreshCw size={13} className={busy ? 'animate-spin' : ''} />
          </button>
          <button
            type="button"
            disabled={busy}
            className="cc-inbox-icon-btn"
            title={t('生成一条测试审批待办', 'Create test approval')}
            onClick={() => void act(async () => {
              const item = await api.createDemoApproval()
              setTab('approvals')
              setShowHistory(false)
              setExpandedId(item.id)
            })}
          >
            <FlaskConical size={13} />
          </button>
          <button
            type="button"
            aria-label={t('收起待办面板', 'Close reminders panel')}
            className="cc-inbox-icon-btn"
            onClick={onClose}
          >
            <X size={15} />
          </button>
        </div>
      </div>

      {/* Unified Breathable Feed Body */}
      <div className="cc-inbox-body">
        {isCompletelyEmpty ? (
          <div className="py-12 px-6 text-center space-y-2">
            <div className="mx-auto size-11 rounded-2xl bg-emerald-50 text-emerald-600 grid place-items-center">
              <CheckCheck size={20} />
            </div>
            <div className="text-[13.5px] font-semibold text-[#0f172a]">{t('所有设备与待办均已就绪', 'All caught up')}</div>
            <p className="text-[12px] text-[#64748b] max-w-[300px] mx-auto leading-relaxed">
              {t('任何已连接设备的配对、断线、跨端协作或流程审批提醒都会实时汇总至此。', 'Device alerts, pairing requests, and workflow approvals appear here in real time.')}
            </p>
          </div>
        ) : (
          <div className="p-3.5 space-y-2.5">
            {/* 1. Active Run Assistance Cards */}
            {showAssistsSection && assists.map(run => (
              <div key={run.run_id} className="cc-inbox-card cc-inbox-card-warn">
                <div className="min-w-0 flex-1">
                  <div className="text-[11px] font-medium text-amber-700">{run.workflow_name} · {run.current_step_name}</div>
                  <div className="text-[12.5px] font-semibold text-[#0f172a] mt-0.5">{run.assistance?.message}</div>
                </div>
                <button
                  type="button"
                  disabled={busy}
                  className="cc-inbox-primary-btn shrink-0"
                  onClick={() => void act(() => checkRun(run))}
                >
                  {run.assistance?.retry ? t('确认重试', 'Retry') : t('处理复查', 'Verify')}
                </button>
              </div>
            ))}

            {/* 2. Connected Device Reminders */}
            {showDevicesSection && deviceReminders.map(rem => {
              const targetPeer = peers.find(p => p.id === rem.peerId)
              return (
                <div key={rem.id} className="cc-inbox-card">
                  <div className={`size-8 rounded-xl grid place-items-center shrink-0 mt-0.5 ${
                    rem.severity === 'action'
                      ? 'bg-[#0071e3]/10 text-[#0071e3]'
                      : rem.severity === 'warn'
                        ? 'bg-amber-50 text-amber-600'
                        : 'bg-emerald-50 text-emerald-600'
                  }`}>
                    {rem.actionKind === 'reconnect' ? <WifiOff size={14} /> : rem.actionKind === 'pair' ? <Link2 size={14} /> : <ShieldAlert size={14} />}
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-2">
                      <span className="inline-flex items-center gap-1 text-[11px] font-medium text-[#64748b] truncate">
                        {rem.deviceKind === 'mobile' ? <Smartphone size={11} /> : <Monitor size={11} />}
                        <span className="truncate">{rem.peerName}</span>
                      </span>
                      <span className="text-[10.5px] text-slate-400 shrink-0">{rem.timeLabel}</span>
                    </div>
                    <div className="text-[13px] font-semibold text-[#0f172a] mt-0.5">{rem.title}</div>
                    <div className="text-[11.5px] text-[#64748b] mt-0.5 leading-snug">{rem.detail}</div>
                    <div className="flex items-center gap-1.5 mt-2.5">
                      {rem.actionKind === 'pair' && targetPeer && onPairPeer && (
                        <button type="button" onClick={() => onPairPeer(targetPeer)} className="cc-inbox-primary-btn">
                          <Link2 size={11} />{t('立即配对', 'Pair')}
                        </button>
                      )}
                      {rem.actionKind === 'reconnect' && targetPeer && onReconnectPeer && (
                        <button type="button" onClick={() => onReconnectPeer(targetPeer)} className="cc-inbox-primary-btn">
                          <RefreshCw size={11} />{t('重连', 'Reconnect')}
                        </button>
                      )}
                      {rem.actionKind === 'approve-demo' && (
                        <button
                          type="button"
                          onClick={() => dismissReminder(rem.id, t(`已处理「${rem.peerName}」的待办提醒`, `Resolved alert for ${rem.peerName}`))}
                          className="cc-inbox-primary-btn"
                        >
                          <Check size={11} />{t('确认处理', 'Approve')}
                        </button>
                      )}
                      {onLocatePeer && (
                        <button type="button" onClick={() => onLocatePeer(rem.peerId)} className="cc-inbox-ghost-btn">
                          <Crosshair size={11} />{t('定位设备', 'Locate')}
                        </button>
                      )}
                      <button type="button" onClick={() => dismissReminder(rem.id)} className="cc-inbox-quiet-btn ml-auto">
                        {t('忽略', 'Dismiss')}
                      </button>
                    </div>
                  </div>
                </div>
              )
            })}

            {/* 3. Workflow Approvals Section */}
            {showApprovalsSection && (
              <div className="space-y-2 pt-1">
                {tab === 'approvals' && (
                  <div className="flex items-center justify-between px-1">
                    <span className="text-[11.5px] font-medium text-[#64748b]">
                      {showHistory
                        ? t(`历史记录 (${historyApprovals.length})`, `History (${historyApprovals.length})`)
                        : t(`待处理审批 (${pendingApprovals.length})`, `Pending (${pendingApprovals.length})`)}
                    </span>
                    <button
                      type="button"
                      className="text-[11.5px] font-medium text-[#0071e3] hover:underline"
                      onClick={() => setShowHistory(v => !v)}
                    >
                      {showHistory ? t('返回待处理', 'Show pending') : t(`查看历史 (${historyApprovals.length})`, `History (${historyApprovals.length})`)}
                    </button>
                  </div>
                )}

                {visibleApprovals.map(a => {
                  const isExpanded = expandedId === a.id
                  const isOpen = a.status === 'pending'
                  const draft = drafts[a.id] || {}
                  const text = draft.text || ''
                  const resolve = (approved: boolean) => {
                    const data = a.approval_type === 'choice' ? { choice: text }
                      : a.approval_type === 'remote_takeover' ? { text: 'remote_takeover_done' }
                        : { text }
                    void act(() => api.resolveApproval(a.id, { approved, ...(approved ? data : {}) }))
                  }

                  return (
                    <div key={a.id} className="cc-inbox-card flex-col !items-stretch">
                      <button
                        type="button"
                        className="flex items-start justify-between gap-2 text-left w-full"
                        onClick={() => setExpandedId(isExpanded ? '' : a.id)}
                      >
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5">
                            <span className={`px-1.5 py-0.5 rounded text-[10px] font-medium ${
                              isOpen ? 'bg-blue-50 text-[#0071e3]' : a.status === 'approved' ? 'bg-emerald-50 text-emerald-700' : 'bg-slate-100 text-slate-600'
                            }`}>
                              {isOpen ? (kinds[a.approval_type] || a.approval_type) : (states[a.status] || a.status)}
                            </span>
                            <span className="text-[11px] text-[#64748b] truncate">{a.workflow_name || a.run_id}</span>
                          </div>
                          <div className="text-[13px] font-semibold text-[#0f172a] mt-1">{a.title}</div>
                        </div>
                        <div className="flex items-center gap-1.5 text-[10.5px] text-slate-400 shrink-0 mt-0.5">
                          <Clock3 size={11} />
                          <span>{(a.resolved_at || a.created_at).slice(11, 16)}</span>
                          <ChevronDown size={13} className={`transition-transform ${isExpanded ? 'rotate-180' : ''}`} />
                        </div>
                      </button>

                      {isExpanded && (
                        <div className="pt-2.5 mt-2.5 border-t border-slate-100 space-y-2.5">
                          {a.prompt && <p className="text-[12px] text-[#475569] whitespace-pre-wrap leading-relaxed">{a.prompt}</p>}
                          {isOpen && a.approval_type === 'text_input' && (
                            <input
                              className="w-full h-9 px-3 rounded-xl bg-[#f5f5f7] text-[12px] text-[#0f172a] outline-none focus:bg-white focus:ring-2 focus:ring-[#0071e3]/20"
                              placeholder={t('输入回复内容…', 'Enter response…')}
                              value={text}
                              onChange={(e) => setDrafts(prev => ({ ...prev, [a.id]: { ...draft, text: e.target.value } }))}
                            />
                          )}
                          {isOpen && a.approval_type === 'choice' && a.options.length > 0 && (
                            <div className="flex flex-wrap gap-1.5">
                              {a.options.map(opt => (
                                <button
                                  key={opt}
                                  type="button"
                                  onClick={() => setDrafts(prev => ({ ...prev, [a.id]: { ...draft, text: opt } }))}
                                  className={`h-7 px-3 rounded-full text-[11.5px] font-medium border transition-colors ${
                                    text === opt ? 'border-[#0071e3] bg-[#0071e3]/10 text-[#0071e3]' : 'border-slate-200 text-slate-600 hover:bg-slate-50'
                                  }`}
                                >
                                  {opt}
                                </button>
                              ))}
                            </div>
                          )}
                          <div className="flex items-center justify-end gap-2">
                            {isOpen ? (
                              <>
                                <button type="button" disabled={busy} className="cc-inbox-ghost-btn text-red-600" onClick={() => resolve(false)}>
                                  {t('拒绝', 'Reject')}
                                </button>
                                <button type="button" disabled={busy} className="cc-inbox-primary-btn" onClick={() => resolve(true)}>
                                  <Check size={12} />{t('确认提交', 'Approve')}
                                </button>
                              </>
                            ) : (
                              <button
                                type="button"
                                disabled={busy}
                                className="cc-inbox-quiet-btn text-red-500 hover:text-red-700 inline-flex items-center gap-1"
                                onClick={() => void act(() => api.deleteApproval(a.id))}
                              >
                                <Trash2 size={11} />{t('删除记录', 'Delete')}
                              </button>
                            )}
                          </div>
                        </div>
                      )}
                    </div>
                  )
                })}
              </div>
            )}
          </div>
        )}
      </div>
    </section>
  )
}
