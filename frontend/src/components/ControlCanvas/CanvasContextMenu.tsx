import {
  FolderMinus,
  FolderPlus,
  LayoutGrid,
  Maximize2,
  Play,
  Plus,
  Power,
  Redo2,
  RefreshCw,
  Trash2,
  Undo2,
  Zap,
} from 'lucide-react'
import { t } from '../../locale'
import type { RemotePeer } from '../../types'

export type CanvasContextMenuState = {
  x: number
  y: number
  mode: 'canvas' | 'peer' | 'selection'
  peer?: RemotePeer
}

interface CanvasContextMenuProps {
  menu: CanvasContextMenuState
  selectedIds: Set<string>
  startedIds: Set<string>
  autoStartIds: Set<string>
  canUndo: boolean
  canRedo: boolean
  onClose: () => void
  onCreateGroup: () => void
  onTidySelected: (ids: Set<string>) => void
  onUngroupPeers: (ids: Set<string>) => void
  onStartPeers: (ids: string[]) => void
  onStopPeers: (ids: string[]) => void
  onToggleAutoStart: (ids: string[]) => void
  onRequestDeleteSelection: () => void
  onRequestDeletePeer: (peer: RemotePeer) => void
  onExpandPeer: (peer: RemotePeer) => void
  onReconnectPeer: (peer: RemotePeer) => void
  onAddDevice: () => void
  onTidyAll: () => void
  onFitAll: () => void
  onUndo: () => void
  onRedo: () => void
}

export function CanvasContextMenu({
  menu,
  selectedIds,
  startedIds,
  autoStartIds,
  canUndo,
  canRedo,
  onClose,
  onCreateGroup,
  onTidySelected,
  onUngroupPeers,
  onStartPeers,
  onStopPeers,
  onToggleAutoStart,
  onRequestDeleteSelection,
  onRequestDeletePeer,
  onExpandPeer,
  onReconnectPeer,
  onAddDevice,
  onTidyAll,
  onFitAll,
  onUndo,
  onRedo,
}: CanvasContextMenuProps) {
  return (
    <div
      className="cc-ctx-menu"
      role="menu"
      style={{ left: menu.x, top: menu.y }}
      onPointerDown={(e) => e.stopPropagation()}
    >
      {menu.mode === 'selection' ? (
        <>
          <button type="button" role="menuitem" onClick={() => { onCreateGroup(); onClose() }}>
            <FolderPlus size={14} />
            <span>{t(`将所选 ${selectedIds.size} 台编为分组`, `Group ${selectedIds.size} selected`)}</span>
          </button>
          <button type="button" role="menuitem" onClick={() => { onTidySelected(selectedIds); onClose() }}>
            <LayoutGrid size={14} />
            <span>{t('整齐排列所选设备', 'Tidy selected devices')}</span>
          </button>
          <button type="button" role="menuitem" onClick={() => { onUngroupPeers(selectedIds); onClose() }}>
            <FolderMinus size={14} />
            <span>{t('批量移出分组', 'Ungroup selected')}</span>
          </button>
          <div className="cc-ctx-sep" />
          <button type="button" role="menuitem" onClick={() => { onStartPeers(Array.from(selectedIds)); onClose() }}>
            <Play size={14} />
            <span>{t('批量启动连接', 'Start all selected')}</span>
          </button>
          <button type="button" role="menuitem" onClick={() => { onStopPeers(Array.from(selectedIds)); onClose() }}>
            <Power size={14} />
            <span>{t('批量关闭连接', 'Stop all selected')}</span>
          </button>
          <button type="button" role="menuitem" onClick={() => { onToggleAutoStart(Array.from(selectedIds)); onClose() }}>
            <Zap size={14} />
            <span>{t('切换批量自动启动', 'Toggle auto-start for selected')}</span>
          </button>
          <div className="cc-ctx-sep" />
          <button type="button" role="menuitem" className="cc-ctx-danger" onClick={() => { onClose(); onRequestDeleteSelection() }}>
            <Trash2 size={14} />
            <span>{t(`断开并移除所选 (${selectedIds.size})`, `Disconnect & remove (${selectedIds.size})`)}</span>
          </button>
        </>
      ) : menu.mode === 'peer' && menu.peer ? (
        <>
          {menu.peer.has_key && (
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                if (startedIds.has(menu.peer!.id)) onStopPeers([menu.peer!.id])
                else onStartPeers([menu.peer!.id])
                onClose()
              }}
            >
              <Power size={14} />
              <span>{startedIds.has(menu.peer.id) ? t('关闭当前连接', 'Stop connection') : t('启动连接', 'Start connection')}</span>
            </button>
          )}
          <button type="button" role="menuitem" onClick={() => { onToggleAutoStart([menu.peer!.id]); onClose() }}>
            <Zap size={14} />
            <span>{autoStartIds.has(menu.peer.id) ? t('取消自动启动', 'Disable auto-start') : t('设为自动启动', 'Enable auto-start')}</span>
          </button>
          <div className="cc-ctx-sep" />
          <button type="button" role="menuitem" onClick={() => { onCreateGroup(); onClose() }}>
            <FolderPlus size={14} />
            <span>{t('以此设备创建分组', 'Group this device')}</span>
          </button>
          {menu.peer.group_id && (
            <button type="button" role="menuitem" onClick={() => { onUngroupPeers(new Set([menu.peer!.id])); onClose() }}>
              <FolderMinus size={14} />
              <span>{t('移出当前分组', 'Remove from group')}</span>
            </button>
          )}
          <button type="button" role="menuitem" onClick={() => { onExpandPeer(menu.peer!); onClose() }}>
            <Maximize2 size={14} />
            <span>{t('放大专注操控', 'Focus remote control')}</span>
          </button>
          <button type="button" role="menuitem" onClick={() => { onReconnectPeer(menu.peer!); onClose() }}>
            <RefreshCw size={14} />
            <span>{t('重新连接画面', 'Reconnect stream')}</span>
          </button>
          <div className="cc-ctx-sep" />
          <button type="button" role="menuitem" className="cc-ctx-danger" onClick={() => { const target = menu.peer!; onClose(); onRequestDeletePeer(target) }}>
            <Trash2 size={14} />
            <span>{t('断开并移除', 'Disconnect & remove')}</span>
          </button>
        </>
      ) : (
        <>
          <button type="button" role="menuitem" onClick={() => { onClose(); onAddDevice() }}>
            <Plus size={14} />
            <span>{t('连接并添加设备', 'Connect & add device')}</span>
          </button>
          <button type="button" role="menuitem" onClick={() => { onTidyAll(); onClose() }}>
            <LayoutGrid size={14} />
            <span>{t('整理全部画布排布', 'Auto-tidy all')}</span>
          </button>
          <button type="button" role="menuitem" onClick={() => { onFitAll(); onClose() }}>
            <Maximize2 size={14} />
            <span>{t('适应全部设备', 'Fit all devices')}</span>
          </button>
          <div className="cc-ctx-sep" />
          <button type="button" role="menuitem" disabled={!canUndo} onClick={() => { onUndo(); onClose() }}>
            <Undo2 size={14} />
            <span>{t('撤销 (Ctrl+Z)', 'Undo (Ctrl+Z)')}</span>
          </button>
          <button type="button" role="menuitem" disabled={!canRedo} onClick={() => { onRedo(); onClose() }}>
            <Redo2 size={14} />
            <span>{t('重做 (Ctrl+Shift+Z)', 'Redo (Ctrl+Shift+Z)')}</span>
          </button>
        </>
      )}
    </div>
  )
}
