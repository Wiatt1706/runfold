import { useEffect, useLayoutEffect, useRef, useState, type ComponentProps, type ReactNode } from 'react'
import { Activity, Bell, Blocks, CalendarClock, Database, Sparkles, Workflow, type LucideIcon } from 'lucide-react'
import { t } from '../../locale'
import { loadWithRetry } from '../../utils/chunkRecovery'
import type { DevicePage, DeviceTab } from './useMobileSync'
import type { RemoteDesktop } from './RemoteDesktop'

// Only top-level destinations occupy bottom bar space. Child pages keep their
// existing history, scroll and sync keys even when their grouping changes.
const automation = {
  workers: { label:t('工作流','Flows'), icon:Workflow },
  schedules: { label:t('定时任务','Schedules'), icon:CalendarClock },
  pools: { label:t('数据池','Pools'), icon:Database },
} satisfies Partial<Record<DeviceTab, {label:string; icon:LucideIcon}>>

type AutomationTab = keyof typeof automation
const isAutomation = (tab: DeviceTab): tab is AutomationTab => Object.prototype.hasOwnProperty.call(automation, tab)
const destinations = {
  monitor: { label:t('概览','Overview'), icon:Activity },
  automation: { label:t('自动化','Automation'), icon:Blocks },
  ai: { label:t('AI 遥控','AI remote'), icon:Sparkles },
  approvals: { label:t('协助','Inbox'), icon:Bell },
} satisfies Record<Exclude<DeviceTab, AutomationTab> | 'automation', {label:string; icon:LucideIcon}>

type NavigationProps = {active: DeviceTab; select: (tab: DeviceTab) => void}

export function AutomationNav({active, select}: NavigationProps) {
  if (!isAutomation(active)) return null
  return <nav className="mc-sections" aria-label={t('自动化功能','Automation tools')}>
    {(Object.keys(automation) as AutomationTab[]).map(id => {
      const {label, icon:Icon} = automation[id]
      return <button key={id} aria-current={active === id ? 'page' : undefined} onClick={() => select(id)}>
        <Icon size={16}/>{label}
      </button>
    })}
  </nav>
}

export function MobileNav({active, count, select}: NavigationProps & {count:number}) {
  const [lastTool, setLastTool] = useState<AutomationTab>('workers')
  useEffect(() => {
    if (isAutomation(active)) setLastTool(active)
  }, [active])
  const current = isAutomation(active) ? 'automation' : active
  return <nav className="mc-nav" aria-label={t('电脑工作台','Computer workspace')}>
    {(Object.keys(destinations) as (keyof typeof destinations)[]).map(id => {
      const {label, icon:Icon} = destinations[id]
      return <button key={id} aria-current={current === id ? 'page' : undefined}
        onClick={() => select(id === 'automation' ? lastTool : id)}>
        <span><Icon size={22}/>{id === 'approvals' && count > 0 && <b className="mc-badge">{count > 99 ? '99+' : count}</b>}</span>
        {label}
      </button>
    })}
  </nav>
}

export function PageSkeleton({label = t('正在同步','Syncing')}: {label?:string}) {
  return <div role="status" className="mc-card mc-skeleton">
    <span className="sr-only">{label}</span>
    {[0,1,2].map(i => <div key={i} aria-hidden="true"><i/><span/><span/></div>)}
  </div>
}

// Restore only list positions. Opening a detail or a specific notification
// always starts at the top. The scroll container itself stays mounted.
export function MobileContent({page, children}: {
  page: DevicePage | null; children: ReactNode
}) {
  const ready = children != null
  const main = useRef<HTMLElement>(null)
  const positions = useRef(new Map<DeviceTab, number>())
  const tab = page?.tab
  const list = !page?.workflowId && !page?.poolId && !page?.focus
  useLayoutEffect(() => {
    const el = main.current!
    el.scrollTop = ready && list && tab ? positions.current.get(tab) ?? 0 : 0
  }, [list, tab, ready, page?.workflowId, page?.poolId, page?.focus])
  return <main className="mc-main" ref={main} data-tab={tab}
    onScroll={event => {
      if (ready && list && tab) positions.current.set(tab, event.currentTarget.scrollTop)
    }}>
    {children ?? <PageSkeleton/>}
  </main>
}

// Keep the console interactive if an older open tab can no longer download
// its remote-control bundle after a desktop update.
export function RemotePanel(props: ComponentProps<typeof RemoteDesktop>) {
  const [Desktop, setDesktop] = useState<typeof RemoteDesktop>()
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let active = true
    loadWithRetry(() => import('./RemoteDesktop')).then(module => {
      if (active) setDesktop(() => module.RemoteDesktop)
    }).catch(() => { if (active) setFailed(true) })
    return () => { active = false }
  }, [])
  if (Desktop) return <Desktop {...props}/>
  return <div className="mc-opening" role="dialog" aria-modal="true">
    <div role="status">{failed ? t('无法载入远程桌面，请检查网络或重新打开应用','Could not load remote desktop. Check your network or reopen the app.') :
      t('正在打开远程桌面…','Opening remote desktop…')}</div>
    <button className="mc-link" onClick={props.exit}>{failed ? t('返回','Back') : t('取消','Cancel')}</button>
  </div>
}
