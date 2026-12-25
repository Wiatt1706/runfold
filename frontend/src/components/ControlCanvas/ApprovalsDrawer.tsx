import React, { useEffect, useState } from 'react'
import {
  Bell,
  CheckCheck,
  Crosshair,
  FlaskConical,
  Link2,
  Monitor,
  RefreshCw,
  ShieldAlert,
  Smartphone,
  WifiOff,
  X,
} from 'lucide-react'
import { api } from '../../api/client'
import type { PeerStreamTelemetry } from '../../api/peers'
import { t } from '../../locale'
import type { ActiveRunInfo, ApprovalItem, RemotePeer } from '../../types'
import { ApprovalCard, AssistanceCard, type ApprovalDraft } from '../Approvals/ApprovalCard'

export interface DeviceReminderItem {
  id: string
  peerId: string
  peerName: string
  deviceKind: 'desktop' | 'mobile'
  severity: 'action' | 'warn' | 'info'
  title: string
  detail: string
  timeLabel: string
  actionKind: 'pair' | 'reconnect' | 'locate'
}

interface Props {
  open: boolean
  approvals: ApprovalItem[]
  activeRuns: ActiveRunInfo[]
  peers: RemotePeer[]
  telemetryMap: Record<string, PeerStreamTelemetry>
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
  const [drafts, setDrafts] = useState<Record<string, ApprovalDraft>>({})
  const [dismissedIds, setDismissedIds] = useState<Set<string>>(new Set())

  const assists = activeRuns.filter(run => run.assistance)
  const pendingApprovals = approvals.filter(a => a.status === 'pending')
  const historyApprovals = approvals.filter(a => a.status !== 'pending')

  const deviceReminders: DeviceReminderItem[] = []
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

  const dismissReminder = (id: string) => {
    setDismissedIds(prev => new Set(prev).add(id))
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
      <div className="cc-inbox-head">
        <div className="flex items-center gap-2.5 min-w-0">
          <div className="size-8 rounded-xl bg-[#0071e3]/10 text-[#0071e3] grid place-items-center shrink-0">
            <Bell size={15} />
          </div>
          <div className="flex items-center gap-2 min-w-0">
            <h2 className="text-[14px] font-semibold text-[#0f172a] tracking-[-0.01em]">{t('提醒待办', 'Reminders')}</h2>
            {totalPending > 0 && (
              <span className="px-1.5 py-0.5 rounded-full bg-[#0071e3]/10 text-[#0071e3] text-[10.5px] font-semibold leading-none">
                {totalPending}
              </span>
            )}
          </div>
        </div>

        <div className="cc-inbox-tabs" role="tablist">
          {([
            ['all', t('全部', 'All')],
            ['devices', t('设备', 'Devices')],
            ['approvals', t('审批', 'Approvals')],
          ] as const).map(([key, label]) => (
            <button key={key} type="button" role="tab" aria-selected={tab === key} onClick={() => setTab(key)}>
              {label}
            </button>
          ))}
        </div>

        <div className="flex items-center gap-1 shrink-0">
          <button type="button" disabled={busy} className="cc-inbox-icon-btn" title={t('刷新待办', 'Refresh')} onClick={() => void act(async () => {})}>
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
          <button type="button" aria-label={t('收起待办面板', 'Close reminders panel')} className="cc-inbox-icon-btn" onClick={onClose}>
            <X size={15} />
          </button>
        </div>
      </div>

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
            {showAssistsSection && assists.map(run => (
              <AssistanceCard key={run.run_id} run={run} busy={busy} onAct={fn => void act(fn)} />
            ))}

            {showDevicesSection && deviceReminders.map(rem => {
              const targetPeer = peers.find(p => p.id === rem.peerId)
              return (
                <div key={rem.id} className="cc-inbox-card">
                  <div className={`size-8 rounded-xl grid place-items-center shrink-0 mt-0.5 ${
                    rem.severity === 'action' ? 'bg-[#0071e3]/10 text-[#0071e3]'
                      : rem.severity === 'warn' ? 'bg-amber-50 text-amber-600' : 'bg-emerald-50 text-emerald-600'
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

            {showApprovalsSection && (
              <div className="space-y-2 pt-1">
                {tab === 'approvals' && (
                  <div className="flex items-center justify-between px-1">
                    <span className="text-[11.5px] font-medium text-[#64748b]">
                      {showHistory
                        ? t(`历史记录 (${historyApprovals.length})`, `History (${historyApprovals.length})`)
                        : t(`待处理审批 (${pendingApprovals.length})`, `Pending (${pendingApprovals.length})`)}
                    </span>
                    <button type="button" className="text-[11.5px] font-medium text-[#0071e3] hover:underline" onClick={() => setShowHistory(v => !v)}>
                      {showHistory ? t('返回待处理', 'Show pending') : t(`查看历史 (${historyApprovals.length})`, `History (${historyApprovals.length})`)}
                    </button>
                  </div>
                )}
                {visibleApprovals.map(a => (
                  <ApprovalCard
                    key={a.id}
                    item={a}
                    expanded={expandedId === a.id}
                    onToggle={() => setExpandedId(expandedId === a.id ? '' : a.id)}
                    draft={drafts[a.id] || {}}
                    onDraftChange={next => setDrafts(prev => ({ ...prev, [a.id]: next }))}
                    busy={busy}
                    onAct={fn => void act(fn)}
                    compact
                  />
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    </section>
  )
}
