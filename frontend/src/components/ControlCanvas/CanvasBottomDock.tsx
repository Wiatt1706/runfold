import { Bell, Hand, Maximize2, MousePointer2, Plus } from 'lucide-react'
import { t } from '../../locale'

interface CanvasBottomDockProps {
  tool: 'select' | 'hand'
  spacePan: boolean
  approvalsOpen: boolean
  pendingApprovalsCount: number
  onSetTool: (tool: 'select' | 'hand') => void
  onAddDevice: () => void
  onFitAll: () => void
  onToggleApprovals: () => void
}

export function CanvasBottomDock({
  tool,
  spacePan,
  approvalsOpen,
  pendingApprovalsCount,
  onSetTool,
  onAddDevice,
  onFitAll,
  onToggleApprovals,
}: CanvasBottomDockProps) {
  return (
    <div className="cc-dock-wrap" onPointerDown={(e) => e.stopPropagation()}>
      <div className="cc-dock" role="toolbar" aria-label={t('画布工具组', 'Canvas tools')}>
        <div className="cc-tool-pair" data-active={spacePan || tool === 'hand' ? 'hand' : 'select'}>
          <span className="cc-tool-slider" aria-hidden="true" />
          <button
            type="button"
            className="cc-dock-icon-btn"
            aria-label={t('选择工具', 'Select tool')}
            aria-pressed={!spacePan && tool === 'select'}
            title={t('选择与框选多设备 (V)', 'Select & marquee (V)')}
            onClick={() => onSetTool('select')}
          >
            <MousePointer2 size={16} />
          </button>
          <button
            type="button"
            className="cc-dock-icon-btn"
            aria-label={t('抓手工具', 'Hand tool')}
            aria-pressed={spacePan || tool === 'hand'}
            title={t('抓手平移画布 (H / 按住空格)', 'Hand pan (H / Space)')}
            onClick={() => onSetTool('hand')}
          >
            <Hand size={16} />
          </button>
        </div>

        <span className="cc-dock-sep" />

        <button
          type="button"
          className="cc-dock-add-btn"
          aria-label={t('添加设备', 'Add device')}
          title={t('连接并添加新设备', 'Connect & add new device')}
          onClick={onAddDevice}
        >
          <Plus size={19} strokeWidth={2.4} />
        </button>

        <span className="cc-dock-sep" />

        <div className="cc-dock-wing">
          <button
            type="button"
            className="cc-dock-icon-btn"
            aria-label={t('适应全部设备', 'Fit all devices')}
            onClick={onFitAll}
            title={t('适应全部设备 (0)', 'Fit all (0)')}
          >
            <Maximize2 size={15} />
          </button>
          <button
            type="button"
            className="cc-dock-icon-btn relative"
            aria-label={t('提醒待办', 'Reminders & Inbox')}
            aria-pressed={approvalsOpen}
            onClick={onToggleApprovals}
            title={t('查看所有连接设备的提醒与待办', 'All connected device reminders & todos')}
          >
            <Bell size={16} />
            {pendingApprovalsCount > 0 && (
              <span className="cc-dock-badge">{pendingApprovalsCount > 99 ? '99+' : pendingApprovalsCount}</span>
            )}
          </button>
        </div>
      </div>
    </div>
  )
}
