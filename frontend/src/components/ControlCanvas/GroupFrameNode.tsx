import React, { useState } from 'react'
import { ChevronDown, ChevronRight, LayoutGrid, Trash2 } from 'lucide-react'
import type { CanvasGroup } from '../../types'
import { DEVICE_COLOR_PRESETS } from '../ui/DeviceIdentityMark'
import { t } from '../../locale'

interface Props {
  group: CanvasGroup
  screenX: number
  screenY: number
  screenW: number
  screenH: number
  memberCount: number
  onlineCount: number
  isDropTarget: boolean
  isSelected: boolean
  onPointerDownMove: (e: React.PointerEvent, group: CanvasGroup) => void
  onPointerDownResize: (e: React.PointerEvent, group: CanvasGroup) => void
  onUpdate: (groupId: string, patch: Partial<CanvasGroup>) => void
  onTidyGroup: (groupId: string) => void
  onDelete: (groupId: string) => void
}

/**
 * 1:1 Retina Screen-Space Group Frame (Figma / Apple Freeform section style).
 * Group title & controls stay razor-sharp at every zoom level (12%–250%).
 */
export const GroupFrameNode: React.FC<Props> = React.memo(({
  group,
  screenX,
  screenY,
  screenW,
  screenH,
  memberCount,
  onlineCount,
  isDropTarget,
  isSelected,
  onPointerDownMove,
  onPointerDownResize,
  onUpdate,
  onTidyGroup,
  onDelete,
}) => {
  const [editing, setEditing] = useState(false)
  const [draftName, setDraftName] = useState(group.name)
  const [paletteOpen, setPaletteOpen] = useState(false)
  const accent = /^#[0-9a-f]{6}$/i.test(group.color || '') ? group.color : '#365ce5'

  const w = group.collapsed ? 240 : Math.max(120, Math.round(screenW))
  const h = group.collapsed ? 40 : Math.max(56, Math.round(screenH))
  const compact = w < 190
  const floatingTab = !group.collapsed && h < 300

  const commitName = () => {
    setEditing(false)
    const clean = draftName.trim()
    if (clean && clean !== group.name) {
      onUpdate(group.id, { name: clean })
    } else {
      setDraftName(group.name)
    }
  }

  return (
    <div
      className="cc-group-frame"
      data-group-id={group.id}
      data-collapsed={group.collapsed}
      data-floating-tab={floatingTab}
      data-drop={isDropTarget}
      data-selected={isSelected}
      style={{
        transform: `translate3d(${Math.round(screenX)}px, ${Math.round(screenY)}px, 0)`,
        width: w,
        height: h,
        ['--cc-group-accent' as string]: accent,
      }}
      onPointerDown={(e) => {
        if (e.button !== 0) return
        if ((e.target as HTMLElement).closest('button, input, .cc-group-resize')) return
        onPointerDownMove(e, group)
      }}
    >
      <div className="cc-group-header">
        <button
          type="button"
          className="cc-group-btn"
          aria-label={group.collapsed ? t('展开分组', 'Expand group') : t('折叠分组（暂停组内拉流省带宽）', 'Collapse group')}
          title={group.collapsed ? t('展开分组', 'Expand group') : t('折叠分组以休眠省流', 'Collapse & pause streams')}
          onClick={() => onUpdate(group.id, { collapsed: !group.collapsed })}
        >
          {group.collapsed ? <ChevronRight size={13} /> : <ChevronDown size={13} />}
        </button>

        <button
          type="button"
          className="cc-group-dot"
          aria-label={t('更改分组颜色', 'Change group color')}
          style={{ backgroundColor: accent }}
          onClick={() => setPaletteOpen(v => !v)}
        />

        {editing ? (
          <input
            autoFocus
            className="cc-group-input"
            value={draftName}
            onChange={(e) => setDraftName(e.target.value)}
            onBlur={commitName}
            onKeyDown={(e) => {
              if (e.key === 'Enter') commitName()
              if (e.key === 'Escape') {
                setDraftName(group.name)
                setEditing(false)
              }
            }}
          />
        ) : (
          <span
            className="cc-group-title"
            onDoubleClick={() => {
              setDraftName(group.name)
              setEditing(true)
            }}
            title={t('双击重命名分组', 'Double-click to rename group')}
          >
            {group.name}
          </span>
        )}

        <span className="cc-group-badge">
          {onlineCount}/{memberCount}
        </span>

        {!compact && (
          <div className="cc-group-actions">
            {!group.collapsed && memberCount > 0 && (
              <button
                type="button"
                className="cc-group-btn"
                title={t('整齐排布组内设备', 'Tidy devices in group')}
                aria-label={t('整齐排布组内设备', 'Tidy group')}
                onClick={() => onTidyGroup(group.id)}
              >
                <LayoutGrid size={12} />
              </button>
            )}
            <button
              type="button"
              className="cc-group-btn cc-group-del"
              title={t('解散分组（保留设备）', 'Ungroup (keep devices)')}
              aria-label={t('解散分组', 'Delete group')}
              onClick={() => onDelete(group.id)}
            >
              <Trash2 size={12} />
            </button>
          </div>
        )}

        {paletteOpen && (
          <div className="cc-group-palette" onPointerDown={(e) => e.stopPropagation()}>
            {DEVICE_COLOR_PRESETS.map((c) => (
              <button
                key={c.hex}
                type="button"
                className="cc-palette-swatch"
                style={{ backgroundColor: c.hex }}
                title={c.name}
                onClick={() => {
                  onUpdate(group.id, { color: c.hex })
                  setPaletteOpen(false)
                }}
              />
            ))}
          </div>
        )}
      </div>

      {!group.collapsed && !compact && (
        <div
          className="cc-group-resize"
          title={t('拖拽调整分组尺寸', 'Resize group frame')}
          onPointerDown={(e) => {
            e.stopPropagation()
            onPointerDownResize(e, group)
          }}
        />
      )}
    </div>
  )
})
