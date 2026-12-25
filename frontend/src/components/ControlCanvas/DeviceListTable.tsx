import React from 'react'
import {
  Check,
  Maximize2,
  Monitor,
  Play,
  Power,
  RefreshCw,
  ShieldCheck,
  Smartphone,
  Trash2,
} from 'lucide-react'
import type { PeerStreamTelemetry } from '../../api/peers'
import { t } from '../../locale'
import type { CanvasGroup, RemotePeer } from '../../types'
import { DeviceIdentityBadge } from '../ui/DeviceIdentityMark'

interface Props {
  peers: RemotePeer[]
  groups: CanvasGroup[]
  telemetryMap: Record<string, PeerStreamTelemetry>
  selectedIds: Set<string>
  startedIds: Set<string>
  autoStartIds: Set<string>
  onToggleSelect: (peerId: string) => void
  onToggleSelectAll: () => void
  onExpand: (peer: RemotePeer) => void
  onPair: (peer: RemotePeer) => void
  onStartStream: (peer: RemotePeer) => void
  onStopStream: (peer: RemotePeer) => void
  onToggleAutoStart: (peer: RemotePeer) => void
  onReconnect: (peer: RemotePeer) => void
  onAssignGroup: (peerId: string, groupId: string) => void
  onRemove: (peer: RemotePeer) => void
}

function fmtKbps(bps: number): string {
  if (!bps || bps < 512) return '—'
  if (bps < 1024 * 1024) return `${Math.round(bps / 1024)} KB/s`
  return `${(bps / (1024 * 1024)).toFixed(1)} MB/s`
}

function shortAddr(peer: RemotePeer): string {
  if (peer.connect_code) {
    const d = peer.connect_code.replace(/\D+/g, '')
    if (d.length === 9) return `${d.slice(0, 3)} ${d.slice(3, 6)} ${d.slice(6, 9)}`
    return peer.connect_code
  }
  try {
    const u = new URL(peer.base_url)
    return u.pathname && u.pathname !== '/' ? `${u.host}${u.pathname}` : u.host
  } catch {
    return peer.base_url
  }
}

export const DeviceListTable: React.FC<Props> = ({
  peers,
  groups,
  telemetryMap,
  selectedIds,
  startedIds,
  autoStartIds,
  onToggleSelect,
  onToggleSelectAll,
  onExpand,
  onPair,
  onStartStream,
  onStopStream,
  onToggleAutoStart,
  onReconnect,
  onAssignGroup,
  onRemove,
}) => {
  const allSelected = peers.length > 0 && peers.every((p) => selectedIds.has(p.id))

  return (
    <div className="hub-table-wrap">
      <table className="hub-table">
        <thead>
          <tr>
            <th className="w-10">
              <button
                type="button"
                className="hub-check-btn"
                data-checked={allSelected}
                data-visible="true"
                aria-label={allSelected ? t('取消全选', 'Deselect all') : t('全选', 'Select all')}
                onClick={onToggleSelectAll}
              >
                {allSelected && <Check size={11} strokeWidth={3} />}
              </button>
            </th>
            <th>{t('设备', 'Device')}</th>
            <th className="w-24">{t('类型', 'Type')}</th>
            <th className="w-36">{t('分组', 'Group')}</th>
            <th className="w-36">{t('状态 / 实时流', 'Status / Stream')}</th>
            <th className="w-24">{t('授权', 'Trust')}</th>
            <th className="w-24">{t('自动启动', 'Auto-start')}</th>
            <th className="w-40 text-right">{t('操作', 'Actions')}</th>
          </tr>
        </thead>
        <tbody>
          {peers.map((peer) => {
            const started = startedIds.has(peer.id)
            const tel = telemetryMap[peer.id]
            const status = !peer.has_key ? 'unpaired' : !started ? 'idle' : (tel?.status || 'connecting')
            const isSelected = selectedIds.has(peer.id)
            const isAuto = autoStartIds.has(peer.id)

            return (
              <tr
                key={peer.id}
                data-selected={isSelected}
                onDoubleClick={() => onExpand(peer)}
              >
                <td>
                  <button
                    type="button"
                    className="hub-check-btn"
                    data-checked={isSelected}
                    data-visible="true"
                    aria-label={isSelected ? t('取消选择', 'Deselect') : t('选择设备', 'Select')}
                    onClick={() => onToggleSelect(peer.id)}
                  >
                    {isSelected && <Check size={11} strokeWidth={3} />}
                  </button>
                </td>
                <td>
                  <div className="flex items-center gap-2.5 min-w-0">
                    <DeviceIdentityBadge logo={peer.logo} color={peer.color} size={22} />
                    <div className="min-w-0">
                      <div className="text-[13px] font-semibold text-[#0f172a] truncate">{peer.name}</div>
                      <div className="text-[11px] font-mono text-[#64748b] truncate">{shortAddr(peer)}</div>
                    </div>
                  </div>
                </td>
                <td>
                  <span className="inline-flex items-center gap-1.5 text-[12px] text-[#475569]">
                    {peer.device_kind === 'mobile' ? <Smartphone size={13} /> : <Monitor size={13} />}
                    <span>{peer.device_kind === 'mobile' ? t('手机', 'Phone') : t('电脑', 'PC')}</span>
                  </span>
                </td>
                <td>
                  <select
                    aria-label={t('选择分组', 'Assign group')}
                    className="hub-table-select"
                    value={peer.group_id || ''}
                    onChange={(e) => onAssignGroup(peer.id, e.target.value)}
                  >
                    <option value="">{t('未分组', 'Ungrouped')}</option>
                    {groups.map((g) => (
                      <option key={g.id} value={g.id}>{g.name}</option>
                    ))}
                  </select>
                </td>
                <td>
                  <div className="flex items-center gap-2">
                    <span className="hub-status-dot" data-status={status} />
                    <span className="text-[12px] font-medium text-[#334155]">
                      {status === 'live'
                        ? `${tel?.fps || 0} FPS · ${fmtKbps(tel?.bytesPerSec || 0)}`
                        : status === 'idle'
                          ? t('待启动', 'Ready')
                          : status === 'connecting'
                            ? t('连接中…', 'Connecting…')
                            : status === 'unpaired'
                              ? t('待配对', 'Unpaired')
                              : t('离线', 'Offline')}
                    </span>
                  </div>
                </td>
                <td>
                  {peer.trust_mode === 'permanent' ? (
                    <span className="inline-flex items-center gap-1 text-[11.5px] font-medium text-emerald-700">
                      <ShieldCheck size={12} />
                      <span>{t('长期', 'Perm')}</span>
                    </span>
                  ) : (
                    <span className="text-[11.5px] text-slate-500">
                      {peer.trust_mode === 'timed' ? t('24小时', '24h') : t('单次', 'Session')}
                    </span>
                  )}
                </td>
                <td>
                  <label className="hub-switch">
                    <input
                      type="checkbox"
                      checked={isAuto}
                      onChange={() => onToggleAutoStart(peer)}
                    />
                    <span />
                  </label>
                </td>
                <td>
                  <div className="flex items-center justify-end gap-1">
                    {!peer.has_key ? (
                      <button type="button" className="hub-table-action" onClick={() => onPair(peer)}>
                        {t('配对', 'Pair')}
                      </button>
                    ) : status === 'offline' || status === 'error' ? (
                      <button type="button" className="hub-table-action" onClick={() => onReconnect(peer)}>
                        <RefreshCw size={12} />
                        <span>{t('重连', 'Retry')}</span>
                      </button>
                    ) : started ? (
                      <button
                        type="button"
                        className="hub-card-btn"
                        data-live="true"
                        title={t('断开画面', 'Stop stream')}
                        onClick={() => onStopStream(peer)}
                      >
                        <Power size={13} />
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="hub-card-btn"
                        title={t('启动画面', 'Start stream')}
                        onClick={() => onStartStream(peer)}
                      >
                        <Play size={12} fill="currentColor" />
                      </button>
                    )}
                    <button
                      type="button"
                      className="hub-table-action hub-action-primary"
                      onClick={() => onExpand(peer)}
                    >
                      <Maximize2 size={12} />
                      <span>{t('远控', 'Control')}</span>
                    </button>
                    <button
                      type="button"
                      className="hub-card-btn hub-btn-danger"
                      aria-label={t('移除设备', 'Remove') + ' ' + peer.name}
                      title={t('断开并移除', 'Remove')}
                      onClick={() => onRemove(peer)}
                    >
                      <Trash2 size={13} />
                    </button>
                  </div>
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
