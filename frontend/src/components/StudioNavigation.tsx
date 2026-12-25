import { t } from '../locale'
import { useEffect, useState } from 'react'
import * as Dialog from '@radix-ui/react-dialog'
import {
  Bell, LayoutDashboard, LayoutGrid, Workflow, CalendarClock, ScanEye, History,
  Database, Settings, X, PanelLeftClose, PanelLeftOpen, Menu, ChevronDown, ChevronRight, type LucideIcon,
} from 'lucide-react'
import { Tooltip, TooltipContent, TooltipTrigger } from './ui/tooltip'
import { RunfoldIcon } from './ui/BrandIcons'

export const destinations = {
  dashboard: { label: t('首页', 'Home'), icon: LayoutDashboard, desc: t('对话执行、演示录制与我的任务', 'Chat, record and run tasks') },
  editor: { label: t('流程工坊', 'Workflow editor'), icon: Workflow, desc: t('查看与精细编辑步骤流程', 'Inspect and edit workflow steps') },
  approvals: { label: t('人工审批', 'Approvals'), icon: Bell, desc: t('待确认审批、人工协助与远程接管', 'Pending approvals and remote takeover') },
  pools: { label: t('数据池', 'Data pools'), icon: Database, desc: t('批量数据与多维表格', 'Manage workflow input tables') },
  devices: { label: t('设备中控', 'Device Console'), icon: LayoutGrid, desc: t('多设备分组监控与远程操控工作台', 'Multi-device control console and remote operations') },
  scheduler: { label: t('定时任务', 'Schedules'), icon: CalendarClock, desc: t('自动运行计划与触发记录', 'Manage scheduled runs') },
  runs: { label: t('运行记录', 'Run history'), icon: History, desc: t('执行历史、队列与日志', 'Inspect queue, errors and logs') },
  lab: { label: t('拾取工具', 'Inspector'), icon: ScanEye, desc: t('屏幕取点、控件定位和浏览器调试', 'Inspect controls, images, OCR and the browser') },
} satisfies Record<string, { label: string; icon: LucideIcon; desc: string }>
export type StudioTab = keyof typeof destinations

export const primaryItems: StudioTab[] = ['dashboard', 'editor', 'approvals', 'pools']
export const secondaryItems: StudioTab[] = ['devices', 'scheduler', 'runs']

export const groups: { label: string; items: StudioTab[] }[] = [
  { label: t('常用', 'Core'), items: primaryItems },
  { label: t('更多工具', 'More tools'), items: secondaryItems },
]

function useMatch(query: string) {
  const [matches, setMatches] = useState(() => matchMedia(query).matches)
  useEffect(() => {
    const media = matchMedia(query)
    const update = () => setMatches(media.matches)
    update()
    media.addEventListener('change', update)
    return () => media.removeEventListener('change', update)
  }, [query])
  return matches
}

export function useNavigation() {
  const mobile = useMatch('(max-width: 767px)')
  const compact = useMatch('(max-width: 1151px)')
  const [drawer, setDrawer] = useState(false)
  const [preference, setPreference] = useState(() => {
    try { return localStorage.getItem('af.nav.layout') } catch { return null }
  })
  const collapsed = compact || preference === 'compact'
  useEffect(() => setDrawer(false), [mobile, compact])
  function toggle() {
    if (compact) return setDrawer(v => !v)
    const next = collapsed ? 'expanded' : 'compact'
    setPreference(next)
    try { localStorage.setItem('af.nav.layout', next) } catch { /* use session state */ }
  }
  const ToggleIcon = mobile ? Menu : collapsed ? PanelLeftOpen : PanelLeftClose
  const label = compact || collapsed ? t('展开导航', 'Expand navigation') : t('收起导航', 'Collapse navigation')
  const trigger = (
    <button type="button" data-nav-toggle aria-label={label} title={label}
      aria-expanded={drawer || !collapsed} onClick={toggle}
      className="grid size-8 shrink-0 place-items-center rounded-lg text-slate-500 hover:bg-slate-100 hover:text-slate-900">
      <ToggleIcon size={17} />
    </button>
  )
  return { mobile, collapsed, drawer, setDrawer, trigger, toggle }
}

type Props = {
  layout: ReturnType<typeof useNavigation>
  active: StudioTab
  onSelect: (id: StudioTab) => void
  onPrefetch?: (id: StudioTab | 'settings') => void
  onInspect?: () => void
  onSettings: () => void
  pending: number
  running: number
  update: boolean
}

export function StudioNavigation({ layout, active, onSelect, onPrefetch, onInspect, onSettings, pending, running, update }: Props) {
  const counts: Partial<Record<StudioTab, number>> = { approvals: pending, runs: running }
  const [toolsOpen, setToolsOpen] = useState(() => {
    try { return localStorage.getItem('af.nav.tools') === 'open' } catch { return false }
  })
  const showTools = toolsOpen || secondaryItems.includes(active)
  function toggleTools() {
    const next = !showTools
    setToolsOpen(next)
    try { localStorage.setItem('af.nav.tools', next ? 'open' : 'closed') } catch { /* ignore */ }
  }
  const close = () => layout.setDrawer(false)
  function contents(small: boolean, overlay = false) {
    function row(id: StudioTab | 'settings') {
      const { label, icon: Icon } = id === 'settings' ? { label: t('系统设置', 'Settings'), icon: Settings } : destinations[id]
      const count = id === 'settings' ? 0 : counts[id] || 0
      const tag = id === 'settings' && update ? t('新版', 'Update') : count ? String(count) : ''
      const name = label + (tag ? ' · ' + tag : '')
      return (
        <Tooltip key={id}>
          <TooltipTrigger asChild>
            <button type="button" className="studio-link" aria-label={name} aria-current={active === id ? 'page' : undefined}
              onMouseEnter={() => onPrefetch?.(id)}
              onFocus={() => onPrefetch?.(id)}
              onClick={() => {
                close()
                if (id === 'settings') onSettings()
                else if (id === 'lab' && onInspect) onInspect()
                else onSelect(id)
              }}>
              <Icon size={17} strokeWidth={1.8} />
              <span className="studio-label">{label}</span>
              {tag ? <span className="studio-count" data-alert={id === 'approvals'}>{tag}</span> :
                id === 'settings' && <kbd className="studio-label ml-auto text-[11px] text-slate-400">Ctrl ,</kbd>}
            </button>
          </TooltipTrigger>
          {small && <TooltipContent side="right" sideOffset={10}>{name}</TooltipContent>}
        </Tooltip>
      )
    }
    return (
      <div className="studio-nav" data-small={small}>
        <div className="studio-brand">
          <RunfoldIcon className="size-8 shrink-0" />
          <img className="studio-label studio-wordmark" src="./wordmark.svg" alt="Runfold" />
          {overlay && <Dialog.Close aria-label={t('收起导航', 'Close navigation')} className="ml-auto p-1"><X size={17} /></Dialog.Close>}
        </div>
        <nav aria-label={t('主导航', 'Main navigation')} className="flex-1 overflow-y-auto overflow-x-hidden px-3 pt-4 pb-2">
          <section aria-label={t('常用', 'Core')}>
            {primaryItems.map(row)}
          </section>
          <section aria-label={t('更多工具', 'More tools')} className="studio-tools-section">
            {!small && (
              <button type="button" className="studio-tools-toggle" aria-expanded={showTools} onClick={toggleTools}>
                <span className="studio-label">{t('更多工具', 'More tools')}</span>
                {!showTools && running > 0 && <span className="studio-count">{running}</span>}
                {showTools ? <ChevronDown size={14} className="ml-auto shrink-0" /> : <ChevronRight size={14} className="ml-auto shrink-0" />}
              </button>
            )}
            {(small || showTools) && <>
              {secondaryItems.map(row)}
              {onInspect && row('lab')}
            </>}
          </section>
        </nav>
        <div className="mx-3 border-t border-slate-200 py-3">{row('settings')}</div>
      </div>
    )
  }
  return <>
    {!layout.mobile && <aside className="hidden md:block shrink-0">{contents(layout.collapsed)}</aside>}
    <Dialog.Root open={layout.drawer} onOpenChange={layout.setDrawer}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[65] bg-slate-950/30" />
        <Dialog.Content aria-describedby={undefined} className="studio-drawer fixed inset-y-0 left-0 z-[66] shadow-2xl"
          onCloseAutoFocus={e => { e.preventDefault(); document.querySelector<HTMLElement>('[data-nav-toggle]')?.focus() }}>
          <Dialog.Title className="sr-only">{t('工作区导航', 'Workspace navigation')}</Dialog.Title>
          {contents(false, true)}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  </>
}
