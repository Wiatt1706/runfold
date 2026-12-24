import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { ChevronLeft, QrCode, Radio, RefreshCw, Settings2 } from 'lucide-react'
import {
  getBrowserPin, isRelayEndpoint, listSavedHosts, saveHostsList, setActiveHost, setBrowserPin, type SavedPCHost,
} from '../../api/connection'
import { t } from '../../locale'
import { clientRoute } from '../../runtime'
import type { ActiveRunInfo, ApprovalItem } from '../../types'
import { ensurePushSubscription, onApprovalTap, requestAlertPermissions, triggerUrgentNotification } from '../../utils/mobileNotify'
import { RunfoldIcon } from '../ui/BrandIcons'
import { ConsoleHome, deviceStatus, pendingCount } from './ConsoleHome'
import { DevicePin } from './DevicePin'
import { MobileInbox } from './MobileInbox'
import { DesktopEntry, MobileMonitor } from './MobileMonitor'
import { MobileAI } from './MobileAI'
import { MobilePools } from './MobilePools'
import { MobileSchedules, MobileWorkflows, WorkflowDetail, type Outline } from './MobileWorkflows'
import { AutomationNav, MobileContent, MobileNav, RemotePanel } from './MobileShell'
import { PageCache } from './pageCache'
import { useConnections } from './useConnections'
import { useDeviceActions } from './useDeviceActions'
import { initialDevice, useMobileSync, type DeviceAlert, type DevicePage, type DeviceTab } from './useMobileSync'
import { MobileHostPanel } from './MobileHostPanel'
import { useMobileHost } from './useMobileHost'
import { RemoteMultiplayerCursor } from '../ui/DeviceIdentityMark'
import './console.css'

// The browser connection has its own PIN and no saved-host ID. A direct
// connection and a saved copy of the same relay path share one stream.
function initialHosts() {
  const saved = listSavedHosts().map(host => ({
    ...host, baseUrl:host.baseUrl.replace(/\/+$/, '').replace(/\/mobile$/, ''),
  }))
  if (clientRoute.native) return saved
  const baseUrl = location.origin + clientRoute.relay
  if (saved.some(host => host.baseUrl === baseUrl)) return saved
  const name = new URLSearchParams(location.search).get('name') || location.hostname
  return [{id:'', baseUrl, name, pin:getBrowserPin()}, ...saved]
}

function pageFromHistory(hosts: SavedPCHost[]): DevicePage | null {
  const page = history.state?.mobilePage
  return page && hosts.some(host => host.id === page.id) ? page : null
}

export function MobileApp() {
  const [hosts, setHosts] = useState(initialHosts)
  const [page, setPage] = useState(() => pageFromHistory(hosts))
  const [remote, setRemote] = useState<{run?: ActiveRunInfo; approval?: ApprovalItem; code?: string} | null>(null)
  const [detailVersion, setDetailVersion] = useState(0)
  const [showHostPanel, setShowHostPanel] = useState(false)
  const mobileHost = useMobileHost()
  // Auto-inherit Cloud Relay URL from any saved relay-connected PC host so PC->Mobile control works out-of-the-box!
  useEffect(() => {
    if (mobileHost.identity.relayUrl) return
    const relayHost = hosts.find(h => isRelayEndpoint(h.baseUrl))
    if (!relayHost) return
    try {
      const u = new URL(relayHost.baseUrl)
      const wsProto = u.protocol === 'https:' ? 'wss:' : 'ws:'
      mobileHost.updateIdentity({ relayUrl: `${wsProto}//${u.host}/ws/device` })
    } catch { /* ignore */ }
  }, [hosts, mobileHost.identity.relayUrl])
  const [toast, setToast] = useState<{msg:string; ok:boolean} | null>(null)
  const timer = useRef<number>()
  const [alerts, setAlerts] = useState(() => typeof Notification !== 'undefined' && Notification.permission === 'granted')
  const showToast = useCallback((msg: string, ok = true) => {
    clearTimeout(timer.current)
    setToast({msg,ok})
    timer.current = window.setTimeout(() => setToast(null), 3200)
  }, [])
  useEffect(() => () => clearTimeout(timer.current), [])

  function save(next: SavedPCHost[]) {
    setHosts(next)
    saveHostsList(next.filter(host => host.id))
    const browser = next.find(host => !host.id)
    if (browser) setBrowserPin(browser.pin)
  }

  // A notification tap is a one-shot intent. Never restore it from browser history.
  const intent = useRef<DevicePage | null>(null)
  function navigate(next: DevicePage | null) {
    intent.current = next?.tab === 'approvals' && next.focus?.startsWith('approval:') ? next : null
    const wasDetail = !!(page?.poolId || page?.workflowId)
    const detail = !!(next?.poolId || next?.workflowId)
    const push = next && (!page || (detail && !wasDetail))
    const state = {...history.state, mobilePage:next}
    if (push) history.pushState(state, '')
    else history.replaceState(state, '')
    if (page?.id !== next?.id) setToast(null)
    setPage(next)
    setRemote(null)
  }

  // Back from an outline returns to the list that opened it. Switching tabs
  // replaces the device view so a second Back always reaches the console.
  useEffect(() => {
    const restore = () => {
      intent.current = null
      const next = pageFromHistory(hosts)
      setToast(null)
      setPage(next)
      setRemote(null)
    }
    window.addEventListener('popstate', restore)
    return () => window.removeEventListener('popstate', restore)
  }, [hosts])
  const host = hosts.find(item => item.id === page?.id)
  useLayoutEffect(() => { setActiveHost(host?.id || null, host) }, [host])

  const alert = useCallback<DeviceAlert>((source, type, data) => {
    const title = type === 'assist_created' ? t('协助请求','Help requested') : data.title || t('待审批','Approval')
    const message = source.name + ' · ' + title
    void triggerUrgentNotification(message, data.message || data.prompt || t('流程正在等待处理','Waiting for a decision'),
      type === 'approval_created' && data.id ? {hostId:source.id,approvalId:data.id} : undefined)
    showToast(message)
  }, [showToast])
  const {devices, refresh} = useMobileSync(hosts, page, !!remote, alert)
  const device = (host && devices[host.id]) || initialDevice
  const online = device.status === 'online'
  const locked = device.status === 'locked'
  useEffect(() => onApprovalTap(({hostId,approvalId}) => {
    if (remote) return
    const targetId = hosts.some(h => h.id === hostId) ? hostId
      : page && hosts.some(h => h.id === page.id) ? page.id : hosts[0]?.id
    if (targetId !== undefined) navigate({id:targetId,tab:'approvals',focus:'approval:'+approvalId})
  }),[hosts,page,remote])
  // Cold-start notification tap: the service worker forwards the target in the URL.
  useEffect(() => {
    const raw = new URLSearchParams(location.search).get('pushTarget')
    if (!raw) return
    try {
      const target = JSON.parse(raw)
      const url = new URL(location.href)
      url.searchParams.delete('pushTarget')
      history.replaceState(history.state, '', url.toString())
      if (target && typeof target.approvalId === 'string' && target.approvalId) {
        const targetId = hosts.some(h => h.id === target.hostId) ? target.hostId : hosts[0]?.id
        if (targetId !== undefined) navigate({id:targetId,tab:'approvals',focus:'approval:'+target.approvalId})
      } else navigate({id:hosts[0]?.id ?? '', tab:'monitor'})
    } catch { /* ignore malformed push target */ }
  },[])
  useEffect(() => {
    if (!alerts || !hosts.length) return
    void ensurePushSubscription(hosts)
  }, [alerts, hosts])
  useEffect(() => {
    if (!page || intent.current !== page) return
    if (remote || device.status === 'offline' || locked) {
      intent.current = null
      return
    }
    if (!online || !device.approvals) return
    intent.current = null
    const approval = device.approvals.find(item => 'approval:'+item.id === page.focus)
    if (approval?.status === 'pending' && approval.approval_type === 'remote_takeover'
        && !approval.image_meta?.local && approval.image_meta?.allow_takeover !== false) setRemote({approval})
  },[device.approvals,device.status,online,locked,page,remote])
  const outlines = useMemo(() => new PageCache<Outline>(6), [host, locked])
  const [search, setSearch] = useState('')
  useLayoutEffect(() => setSearch(''), [host, locked])
  const syncing = host ? device.syncing : Object.values(devices).some(item => item.syncing)
  const actions = useDeviceActions(host?.id, online, refresh, (msg, ok) =>
    showToast(host && hosts.length > 1 ? host.name + ' · ' + msg : msg, ok))
  const desktopJob = device.stats?.active_runs.find(run => run.lane === 'exclusive_desktop')
  const count = pendingCount(device)
  const connections = useConnections({
    hosts, save, showToast, activeHostId:host?.id,
    remove(id) {
      save(hosts.filter(h => h.id !== id))
      if (page?.id === id) navigate(null)
    },
    select: id => navigate({id, tab:'monitor'}),
    onCode: host && !locked ? code => setRemote({run:desktopJob,code}) : undefined,
  })
  async function enableAlerts() {
    const {granted} = await requestAlertPermissions()
    setAlerts(granted)
    const push = granted ? await ensurePushSubscription(hosts) : false
    showToast(granted ? (push ? t('已开启系统通知和后台推送','Alerts and background push enabled') :
      t('已开启系统通知和提示铃声','Alerts enabled')) :
      t('已开启提示铃声，可在系统设置中允许通知','Sound enabled. Allow notifications in system settings.'))
  }

  const feedback = toast && <div className="mc-toast" data-ok={toast.ok} role="status">{toast.msg}</div>
  if (connections.welcome) return <>{connections.welcome}{connections.overlays}{feedback}</>

  const detail = !!(page?.poolId || page?.workflowId)
  const navigation = host && page && !locked && !detail ? page : null
  const switchTab = (tab: DeviceTab, focus?: string) => {
    if (host) navigate({id:host.id,tab,focus})
  }
  const openWorkflow = (workflowId: string, workflowVersionId?: string) => {
    if (page) navigate({...page,workflowId,workflowVersionId})
  }
  const desktop = <DesktopEntry run={desktopJob} enabled={online} open={() => setRemote({run:desktopJob})}/>
  const retry = () => {
    refresh(host?.id)
    if (page?.workflowId) setDetailVersion(n => n+1)
  }

  function content() {
    if (!host || !page) return <ConsoleHome hosts={hosts} devices={devices} open={navigate}
      manage={connections.manage} alerts={alerts} enableAlerts={enableAlerts}/>
    if (locked) return <DevicePin host={host} scan={connections.scan} unlock={pin => {
      if (pin === host.pin) void refresh(host.id)
      else save(hosts.map(h => h.id === host.id ? {...h,pin} : h))
      showToast(t('口令验证通过','Connected'))
    }}/>
    if (page.workflowId) return <WorkflowDetail key={JSON.stringify([page.workflowId, page.workflowVersionId])}
      id={page.workflowId} versionId={page.workflowVersionId} version={detailVersion}
      host={host} cache={outlines}
      actions={page.tab === 'workers' ? actions : undefined}/>
    switch (page.tab) {
      case 'monitor': return <MobileMonitor desktop={desktop} device={device} actions={actions} open={openWorkflow}
          inbox={run => switchTab('approvals','assist:' + run.run_id)}/>
      case 'ai': return <MobileAI key={host.baseUrl} host={host} device={device} actions={actions}
          openWorkflow={openWorkflow} onTakeOver={() => setRemote({run:desktopJob})}/>
      case 'approvals': return <>
        <MobileInbox device={device} actions={actions} focus={page.focus}
          takeOver={run => setRemote({run})}
          takeOverApproval={approval => setRemote({approval})}/>
        {desktop}
      </>
      case 'pools': return (page.poolId || device.pools) && <MobilePools key={page.poolId} page={page} device={device} actions={actions} navigate={navigate}/>
      case 'schedules': return device.schedules && <MobileSchedules tasks={device.schedules} open={openWorkflow}/>
      case 'workers': return device.workflows && <MobileWorkflows workflows={device.workflows}
        search={search} onSearch={setSearch}
        hostName={host.name} open={openWorkflow} actions={actions}/>
    }
  }

  return <div className="companion mc-shell" data-device={!!host}>
    {remote && host && !locked && <RemotePanel host={host.name} run={remote.run} approval={remote.approval} logs={device.logs} initialCode={remote.code}
      onPair={raw => {
        setRemote(null)
        if (raw) connections.pair(raw)
        else connections.pair(host.baseUrl, host.name)
      }}
      exit={() => setRemote(null)}
      onResolved={(ok,message) => {
        void refresh(host.id)
        showToast(message || (ok ? t('已完成接管，电脑将继续执行', 'Resumed on computer') : t('已拒绝并通知电脑', 'Rejected')), ok)
      }}
      paused={() => {setRemote(null); showToast(t('已申请接管，等待当前动作结束','Takeover requested'))}}/>}
    <header className="mc-header">
      {host ? <>
        <button className="mc-icon" aria-label={detail ? t('返回列表','Back to list') : t('返回总控台','Back to console')}
          onClick={() => history.back()}><ChevronLeft/></button>
        <div className="mc-copy" data-state={device.status}>
          <strong>{host.name}</strong>
          <small className="mc-status">{deviceStatus(device,true)}</small>
        </div>
      </> : <>
        <RunfoldIcon className="w-9 h-9 shrink-0"/>
        <h1>{t('总控台','Console')}</h1>
      </>}
      <div className="mc-tools">
        <button className="mc-icon" aria-label={t('刷新','Refresh')} disabled={syncing} aria-busy={syncing} onClick={retry}>
          <RefreshCw className={syncing ? 'animate-spin' : ''}/>
        </button>
        {!detail && <>
          <button
            className="mc-icon relative"
            aria-label={t('本机被控与标识', 'Mobile host & identity')}
            title={t('本机被控与标识', 'Mobile host & identity')}
            onClick={() => setShowHostPanel(true)}
          >
            <Radio className={mobileHost.relayConnected ? 'text-emerald-600' : ''} />
            {mobileHost.pendingPairs.length > 0 && (
              <span className="absolute top-1 right-1 size-2 rounded-full bg-red-500" />
            )}
          </button>
          <button className="mc-icon" aria-label={t('扫一扫','Scan code')} onClick={connections.scan}><QrCode/></button>
          <button className="mc-icon" aria-label={t('管理电脑','Manage PCs')} onClick={connections.manage}><Settings2/></button>
        </>}
      </div>
    </header>
    {feedback}
    {mobileHost.activeSessions > 0 && !remote && (
      <button
        type="button"
        onClick={() => setShowHostPanel(true)}
        className="mx-3 mt-2 mb-1 px-3 py-1.5 rounded-full bg-emerald-50 border border-emerald-200 text-emerald-800 text-[12px] font-medium flex items-center justify-center gap-2 shadow-xs"
      >
        <span className="size-2 rounded-full bg-emerald-500 animate-pulse" />
        <span>{t(`电脑端正在远程连接本机（${mobileHost.activeSessions} 台）· 点击管理`, `PC connected (${mobileHost.activeSessions}) · Tap to manage`)}</span>
      </button>
    )}
    {host && device.status === 'offline' && !remote && <div className="rf-link-warning" role="status">
      <span>{!navigator.onLine ? t('网络已断开','No network') : device.unreachable
        ? isRelayEndpoint(host.baseUrl)
          ? t('无法通过云中继访问电脑，请检查电脑端中继状态或重新扫码。','PC unreachable. Check its cloud relay or scan a new code.')
          : t('无法访问电脑，请检查服务和连接地址。','Check the PC service and its address.')
        : device.lastSync ? t('正在恢复连接','Reconnecting') : t('暂未连上电脑，正在重试','PC unavailable. Retrying…')}
        {device.lastSync > 0 && ' · ' + t('上次同步 ','Last sync ') + new Date(device.lastSync).toLocaleTimeString()}</span>
      {device.unreachable && navigator.onLine && <button onClick={connections.scan}>{t('扫码','Scan')}</button>}
      <button onClick={retry} disabled={syncing || !navigator.onLine}>{t('重试','Retry')}</button>
    </div>}
    {navigation && <AutomationNav active={navigation.tab} select={switchTab}/>}
    <MobileContent key={JSON.stringify([host?.id, locked])} page={page}>
      {content()}
    </MobileContent>
    {navigation && <MobileNav key={navigation.id} active={navigation.tab} count={count} select={switchTab}/>}
    {showHostPanel && <MobileHostPanel host={mobileHost} onClose={() => setShowHostPanel(false)} />}
    {mobileHost.remoteCursors.length > 0 && (
      <div className="pointer-events-none fixed inset-0 z-[70] overflow-hidden">
        {mobileHost.remoteCursors.map(c => (
          <RemoteMultiplayerCursor key={c.id} cursor={c} />
        ))}
      </div>
    )}
    {connections.overlays}
  </div>
}
