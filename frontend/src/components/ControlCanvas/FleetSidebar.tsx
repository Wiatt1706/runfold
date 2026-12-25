import React, { useState } from 'react'
import {
  Check,
  Folder,
  FolderPlus,
  Layers,
  Leaf,
  Monitor,
  Pencil,
  PowerOff,
  QrCode,
  Radio,
  Smartphone,
  Sparkles,
  Trash2,
  X,
  Zap,
} from 'lucide-react'
import { t } from '../../locale'
import type { CanvasGroup, CanvasPrefs } from '../../types'
import { DEVICE_COLOR_PRESETS } from '../ui/DeviceIdentityMark'

export type FleetScope =
  | { kind: 'all' }
  | { kind: 'live' }
  | { kind: 'inactive' }
  | { kind: 'ungrouped' }
  | { kind: 'group'; groupId: string }

interface Props {
  collapsed: boolean
  scope: FleetScope
  onScopeChange: (next: FleetScope) => void
  filterKind: 'all' | 'desktop' | 'mobile'
  onFilterKindChange: (next: 'all' | 'desktop' | 'mobile') => void
  groups: CanvasGroup[]
  counts: {
    total: number
    live: number
    inactive: number
    desktop: number
    mobile: number
    ungrouped: number
    byGroup: Record<string, { total: number; live: number }>
  }
  bandwidthMode: CanvasPrefs['bandwidth_mode']
  savingsPct: number
  totalBpsText: string
  onCycleBandwidth: () => void
  onCreateGroup: (name: string, color: string) => Promise<void>
  onRenameGroup: (groupId: string, name: string) => Promise<void>
  onDeleteGroup: (groupId: string) => Promise<void>
  onDropPeerToGroup: (peerId: string, groupId: string) => void
  onOpenMobileModal: () => void
}

export const FleetSidebar: React.FC<Props> = ({
  collapsed,
  scope,
  onScopeChange,
  filterKind,
  onFilterKindChange,
  groups,
  counts,
  bandwidthMode,
  savingsPct,
  totalBpsText,
  onCycleBandwidth,
  onCreateGroup,
  onRenameGroup,
  onDeleteGroup,
  onDropPeerToGroup,
  onOpenMobileModal,
}) => {
  const [creating, setCreating] = useState(false)
  const [newName, setNewName] = useState('')
  const [newColor, setNewColor] = useState<string>(DEVICE_COLOR_PRESETS[0].hex)
  const [editingGroupId, setEditingGroupId] = useState('')
  const [editName, setEditName] = useState('')
  const [dragOverTarget, setDragOverTarget] = useState<string | null>(null)

  if (collapsed) return null

  const submitNewGroup = async (e: React.FormEvent) => {
    e.preventDefault()
    const clean = newName.trim()
    if (!clean) return
    await onCreateGroup(clean, newColor)
    setNewName('')
    setNewColor(DEVICE_COLOR_PRESETS[(groups.length + 1) % DEVICE_COLOR_PRESETS.length].hex)
    setCreating(false)
  }

  const commitRename = async (gid: string) => {
    const clean = editName.trim()
    setEditingGroupId('')
    if (clean) await onRenameGroup(gid, clean)
  }

  const handleDragOver = (e: React.DragEvent, targetKey: string) => {
    if (!e.dataTransfer.types.includes('application/x-runfold-peer')) return
    e.preventDefault()
    e.dataTransfer.dropEffect = 'move'
    if (dragOverTarget !== targetKey) setDragOverTarget(targetKey)
  }

  const handleDrop = (e: React.DragEvent, groupId: string) => {
    e.preventDefault()
    setDragOverTarget(null)
    const peerId = e.dataTransfer.getData('application/x-runfold-peer')
    if (peerId) onDropPeerToGroup(peerId, groupId)
  }

  return (
    <aside className="hub-sidebar" aria-label={t('设备分组与视图导航', 'Device groups and views')}>
      <div className="hub-sidebar-scroll">
        {/* Status Scope Section */}
        <div className="hub-side-section">
          <div className="hub-side-heading">{t('设备视图', 'Fleet')}</div>
          <button
            type="button"
            className="hub-side-item"
            data-active={scope.kind === 'all'}
            onClick={() => onScopeChange({ kind: 'all' })}
          >
            <Layers size={14} className="shrink-0 opacity-70" />
            <span className="truncate">{t('全部设备', 'All devices')}</span>
            <span className="hub-side-count">{counts.total}</span>
          </button>
          <button
            type="button"
            className="hub-side-item"
            data-active={scope.kind === 'live'}
            onClick={() => onScopeChange({ kind: 'live' })}
          >
            <Radio size={14} className="shrink-0 text-emerald-600" />
            <span className="truncate">{t('在线运行', 'Live')}</span>
            <span className="hub-side-count" data-live={counts.live > 0}>{counts.live}</span>
          </button>
          <button
            type="button"
            className="hub-side-item"
            data-active={scope.kind === 'inactive'}
            onClick={() => onScopeChange({ kind: 'inactive' })}
          >
            <PowerOff size={14} className="shrink-0 opacity-60" />
            <span className="truncate">{t('待启动 / 离线', 'Idle / Offline')}</span>
            <span className="hub-side-count">{counts.inactive}</span>
          </button>
        </div>

        {/* Device Type Quick Filter */}
        <div className="hub-side-section">
          <div className="hub-side-heading">{t('终端类型', 'Device type')}</div>
          <div className="hub-type-seg" role="group" aria-label={t('按设备类型筛选', 'Filter by device type')}>
            <button
              type="button"
              aria-pressed={filterKind === 'all'}
              onClick={() => onFilterKindChange('all')}
            >
              {t('全部', 'All')}
            </button>
            <button
              type="button"
              aria-pressed={filterKind === 'desktop'}
              onClick={() => onFilterKindChange('desktop')}
            >
              <Monitor size={12} />
              <span>{t('电脑', 'PC')}</span>
              {counts.desktop > 0 && <em className="hub-seg-num">{counts.desktop}</em>}
            </button>
            <button
              type="button"
              aria-pressed={filterKind === 'mobile'}
              onClick={() => onFilterKindChange('mobile')}
            >
              <Smartphone size={12} />
              <span>{t('手机', 'Phone')}</span>
              {counts.mobile > 0 && <em className="hub-seg-num">{counts.mobile}</em>}
            </button>
          </div>
        </div>

        {/* Custom Groups Section */}
        <div className="hub-side-section">
          <div className="hub-side-heading-row">
            <span className="hub-side-heading">{t('设备分组', 'Groups')}</span>
            <button
              type="button"
              className="hub-side-add-btn"
              title={t('新建设备分组', 'New device group')}
              onClick={() => setCreating((v) => !v)}
            >
              <FolderPlus size={13} />
            </button>
          </div>

          {creating && (
            <form onSubmit={(e) => void submitNewGroup(e)} className="hub-group-create-form">
              <div className="flex items-center gap-1.5">
                <input
                  autoFocus
                  className="hub-group-input"
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                  placeholder={t('输入分组名称…', 'Group name…')}
                  maxLength={48}
                  onKeyDown={(e) => {
                    if (e.key === 'Escape') {
                      setCreating(false)
                      setNewName('')
                    }
                  }}
                />
                <button type="submit" className="hub-icon-mini text-[#0071e3]" aria-label={t('确认创建', 'Confirm')}>
                  <Check size={13} />
                </button>
                <button
                  type="button"
                  className="hub-icon-mini"
                  aria-label={t('取消', 'Cancel')}
                  onClick={() => { setCreating(false); setNewName('') }}
                >
                  <X size={13} />
                </button>
              </div>
              <div className="flex items-center gap-1.5 pt-1.5">
                {DEVICE_COLOR_PRESETS.slice(0, 6).map((c) => (
                  <button
                    key={c.hex}
                    type="button"
                    aria-label={c.name}
                    className="size-4 rounded-full transition-transform"
                    style={{
                      backgroundColor: c.hex,
                      boxShadow: newColor === c.hex ? `0 0 0 2px #fff, 0 0 0 3.5px ${c.hex}` : undefined,
                      transform: newColor === c.hex ? 'scale(1.1)' : undefined,
                    }}
                    onClick={() => setNewColor(c.hex)}
                  />
                ))}
              </div>
            </form>
          )}

          {groups.length === 0 && !creating ? (
            <p className="hub-side-empty-hint">
              {t('按业务线或机房创建分组，支持将设备拖入归类', 'Create groups by project or rack, then drag devices into them.')}
            </p>
          ) : (
            <>
              {groups.map((g) => {
                const stat = counts.byGroup[g.id] || { total: 0, live: 0 }
                const active = scope.kind === 'group' && scope.groupId === g.id
                const isEditing = editingGroupId === g.id
                return (
                  <div
                    key={g.id}
                    className="hub-side-group-row"
                    data-active={active}
                    data-drop-target={dragOverTarget === g.id}
                    onDragOver={(e) => handleDragOver(e, g.id)}
                    onDragLeave={() => setDragOverTarget((cur) => (cur === g.id ? null : cur))}
                    onDrop={(e) => handleDrop(e, g.id)}
                  >
                    {isEditing ? (
                      <input
                        autoFocus
                        className="hub-group-input flex-1"
                        value={editName}
                        onChange={(e) => setEditName(e.target.value)}
                        onBlur={() => void commitRename(g.id)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') void commitRename(g.id)
                          if (e.key === 'Escape') setEditingGroupId('')
                        }}
                      />
                    ) : (
                      <>
                        <button
                          type="button"
                          className="hub-side-group-btn"
                          onClick={() => onScopeChange({ kind: 'group', groupId: g.id })}
                        >
                          <span className="hub-group-dot" style={{ backgroundColor: g.color || '#365ce5' }} />
                          <span className="truncate">{g.name}</span>
                        </button>
                        <div className="hub-side-group-actions">
                          <button
                            type="button"
                            className="hub-icon-mini"
                            title={t('重命名分组', 'Rename group')}
                            onClick={(e) => {
                              e.stopPropagation()
                              setEditName(g.name)
                              setEditingGroupId(g.id)
                            }}
                          >
                            <Pencil size={11} />
                          </button>
                          <button
                            type="button"
                            className="hub-icon-mini hover:text-red-600"
                            title={t('解散分组（保留设备）', 'Delete group (keeps devices)')}
                            onClick={(e) => {
                              e.stopPropagation()
                              void onDeleteGroup(g.id)
                            }}
                          >
                            <Trash2 size={11} />
                          </button>
                        </div>
                        <span className="hub-side-count" title={t(`在线 ${stat.live} / 共 ${stat.total}`, `${stat.live} live / ${stat.total} total`)}>
                          {stat.live > 0 ? `${stat.live}/${stat.total}` : stat.total}
                        </span>
                      </>
                    )}
                  </div>
                )
              })}

              {counts.ungrouped > 0 && (
                <div
                  className="hub-side-group-row"
                  data-active={scope.kind === 'ungrouped'}
                  data-drop-target={dragOverTarget === '__ungrouped__'}
                  onDragOver={(e) => handleDragOver(e, '__ungrouped__')}
                  onDragLeave={() => setDragOverTarget((cur) => (cur === '__ungrouped__' ? null : cur))}
                  onDrop={(e) => handleDrop(e, '')}
                >
                  <button
                    type="button"
                    className="hub-side-group-btn"
                    onClick={() => onScopeChange({ kind: 'ungrouped' })}
                  >
                    <Folder size={13} className="shrink-0 opacity-50" />
                    <span className="truncate">{t('未分组', 'Ungrouped')}</span>
                  </button>
                  <span className="hub-side-count">{counts.ungrouped}</span>
                </div>
              )}
            </>
          )}
        </div>
      </div>

      {/* Sidebar Footer: Bandwidth Scheduler & Host Identity */}
      <div className="hub-sidebar-footer">
        <button
          type="button"
          className="hub-footer-card"
          data-testid="canvas-bandwidth-hud"
          onClick={onCycleBandwidth}
          title={t('点击切换多路流带宽调度策略', 'Click to cycle stream bandwidth mode')}
        >
          <div className="flex items-center gap-2 min-w-0">
            <span className="hub-footer-icon">
              {bandwidthMode === 'eco' ? (
                <Leaf size={13} className="text-emerald-600" />
              ) : bandwidthMode === 'high' ? (
                <Zap size={13} className="text-amber-500" />
              ) : (
                <Sparkles size={13} className="text-[#0071e3]" />
              )}
            </span>
            <div className="min-w-0 text-left">
              <div className="text-[12px] font-semibold text-[#0f172a] truncate">
                {bandwidthMode === 'eco'
                  ? t('极致省流', 'Eco stream')
                  : bandwidthMode === 'high'
                    ? t('高清优先', 'High quality')
                    : t('智能省流', 'Auto LOD')}
              </div>
              <div className="text-[10.5px] text-[#64748b] font-mono truncate">
                {totalBpsText} · {t(`省流 ${savingsPct}%`, `-${savingsPct}%`)}
              </div>
            </div>
          </div>
        </button>

        <button
          type="button"
          className="hub-host-btn"
          onClick={onOpenMobileModal}
          title={t('查看本机识别码与入站授权设置', 'Host ID & inbound permissions')}
        >
          <QrCode size={13} />
          <span>{t('本机被控与授权', 'Host ID & Access')}</span>
        </button>
      </div>
    </aside>
  )
}
