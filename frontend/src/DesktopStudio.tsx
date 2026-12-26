import * as Dialog from '@radix-ui/react-dialog'
import './operations.css'
import { switchLanguage, t } from './locale'
import './studio.css'
import { StudioNavigation, destinations, groups, useNavigation, type StudioTab } from './components/StudioNavigation'
import { CommandPalette } from './components/CommandPalette'
import { LiveConsoleDrawer } from './components/LiveConsoleDrawer'
import { useStudioRealtime } from './hooks/useStudioRealtime'
import React, { useCallback, useEffect, useRef, useState } from 'react'
import { OctagonX, Pause, Play, Search, Smartphone, Terminal, X } from 'lucide-react'
import { api } from './api/client'
import { checkRun, localShare } from './api/remote'
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from './components/ui/tooltip'
import { Button } from './components/ui/button'
import { ErrorBoundary } from './components/ui/ErrorBoundary'
import type { MobileInfo, UpdateCheckResult } from './types'
import type { CreationOptions } from './components/Blueprints/BlueprintsView'
import { DashboardView } from './components/Dashboard/DashboardView'
import type { SettingsSection } from './components/settingsSections'
import { APP_VERSION } from './constants/release'
import { consumeRecoveryTab, lazyWithRetry, onBeforeChunkReload, saveRecoveryTab } from './utils/chunkRecovery'

const tabImporters: Partial<Record<StudioTab | 'settings', () => Promise<unknown>>> = {
  editor: () => import('./components/WorkflowEditor/WorkflowWorkbench'),
  approvals: () => import('./components/Approvals/ApprovalsView'),
  pools: () => import('./components/ApprovalsPools/Pools'),
  devices: () => import('./components/ControlCanvas/ControlCanvasView'),
  scheduler: () => import('./components/Scheduler/SchedulerView'),
  runs: () => import('./components/Runs/RunsView'),
  lab: () => import('./components/ScreenTools/ScreenToolsView'),
  settings: () => import('./components/SettingsModal'),
}

const SettingsModal = lazyWithRetry(() => import('./components/SettingsModal').then(m => ({ default: m.SettingsModal })))
const DesktopShare = lazyWithRetry(() => import('./components/DesktopShare').then(m => ({ default: m.DesktopShare })))
const WorkflowWorkbench = lazyWithRetry(() => import('./components/WorkflowEditor/WorkflowWorkbench').then(m => ({ default: m.WorkflowWorkbench })))
const ScreenToolsView = lazyWithRetry(() => import('./components/ScreenTools/ScreenToolsView').then(m => ({ default: m.ScreenToolsView })))
const CreateWorkflowDialog = lazyWithRetry(() => import('./components/Blueprints/BlueprintsView').then(m => ({ default: m.CreateWorkflowDialog })))
const ApprovalsView = lazyWithRetry(() => import('./components/Approvals/ApprovalsView').then(m => ({ default: m.ApprovalsView })))
const ControlCanvasView = lazyWithRetry(() => import('./components/ControlCanvas/ControlCanvasView').then(m => ({ default: m.ControlCanvasView })))
const PoolsView = lazyWithRetry(() => import('./components/ApprovalsPools/Pools').then(m => ({ default: m.Pools })))
const SchedulerView = lazyWithRetry(() => import('./components/Scheduler/SchedulerView').then(m => ({ default: m.SchedulerView })))
const RunsView = lazyWithRetry(() => import('./components/Runs/RunsView').then(m => ({ default: m.RunsView })))

function LoadingView() {
  return <div role="status" className="p-6 text-sm text-slate-500">正在载入…</div>
}

interface ToastItem {
  id: number
  message: string
  level: 'info' | 'success' | 'warn' | 'error'
}

export type { StudioTab } from './components/StudioNavigation'

export default function DesktopStudioApp() {
  const [inspecting, setInspecting] = useState(false)
  const [activeTab, setActiveTab] = useState<StudioTab>(() => {
    const restored = consumeRecoveryTab(Object.keys(destinations).filter(k => k !== 'lab'))
    return (restored as StudioTab) || 'dashboard'
  })
  const activeTabRef = useRef<StudioTab>(activeTab)
  activeTabRef.current = activeTab

  useEffect(() => onBeforeChunkReload(() => {
    saveRecoveryTab(activeTabRef.current)
  }), [])

  const prefetchTab = useCallback((id: StudioTab | 'settings') => {
    const loader = tabImporters[id]
    if (loader) void loader().catch(() => {})
  }, [])
  const navigation = useNavigation()
  const [creating, setCreating] = useState<CreationOptions | null>(null)
  const [selectedWorkflowId, setSelectedWorkflowId] = useState<string | null>(null)
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null)

  const [desktopInteractive, setDesktopInteractive] = useState(true)
  const [isAdmin, setIsAdmin] = useState<boolean | null>(null)
  const [envInfo, setEnvInfo] = useState<{ mode: string; port?: number } | null>(null)
  const [deviceId, setDeviceId] = useState('')
  const [consoleOpen, setConsoleOpen] = useState(false)
  const [toasts, setToasts] = useState<ToastItem[]>([])
  const [showMobileModal, setShowMobileModal] = useState(false)
  const [mobileInfo, setMobileInfo] = useState<MobileInfo | null>(null)
  const [cmdOpen, setCmdOpen] = useState(false)
  const [updateInfo, setUpdateInfo] = useState<UpdateCheckResult | null>(null)
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [settingsSection, setSettingsSection] = useState<SettingsSection>('general')

  const refreshShare = useCallback(() => {
    void localShare().catch(() => {})
  }, [])

  const openSettings = useCallback((sec: SettingsSection = 'general') => {
    void import('./components/SettingsModal')
    setSettingsSection(sec)
    setSettingsOpen(true)
  }, [])

  const notify = useCallback((message: string, level: 'info' | 'success' | 'warn' | 'error' = 'info') => {
    const id = Date.now() + Math.random()
    setToasts(prev => [...prev.slice(-3), { id, message, level }])
    setTimeout(() => setToasts(prev => prev.filter(item => item.id !== id)), 4200)
  }, [])

  const checkDesktopUpdate = useCallback(async (force = false, openSettingsOnResult = false) => {
    try {
      const res = await api.checkUpdate(force)
      setUpdateInfo(res)
      if (openSettingsOnResult) {
        openSettings('updates')
      } else if (force) {
        notify(
          res.has_update ? `发现新版本 v${res.latest_version}，可点击一键安装升级` : `当前 v${res.current_version} 已是最新版本`,
          res.has_update ? 'success' : 'info',
        )
      }
    } catch {
      if (force || openSettingsOnResult) notify('检查更新失败，请检查网络连接', 'warn')
    }
  }, [notify, openSettings])

  const rt = useStudioRealtime({
    selectedWorkflowId,
    setSelectedWorkflowId,
    setSelectedRunId,
    notify,
  })

  useEffect(() => {
    api.health().then((h: any) => {
      setDesktopInteractive(h.desktop_interactive !== false)
      setIsAdmin(typeof h.is_admin === 'boolean' ? h.is_admin : null)
      if (h.env_mode) setEnvInfo({ mode: String(h.env_mode), port: typeof h.port === 'number' ? h.port : undefined })
    }).catch(() => {})
    api.mobileInfo().then(m => { if (m.device_id) setDeviceId(m.device_id) }).catch(() => {})
    const params = new URLSearchParams(window.location.search)
    if (params.get('settings') === 'ai') {
      openSettings('ai')
      params.delete('settings')
      window.history.replaceState({}, '', window.location.pathname + (params.size ? '?' + params : '') + location.hash)
    }
    const wantsUpd = params.get('check_update') === '1'
    if (wantsUpd) {
      window.history.replaceState({}, '', window.location.pathname)
      void checkDesktopUpdate(true, true)
    }
    const updTimer = setTimeout(() => { if (!wantsUpd) void checkDesktopUpdate(false, false) }, 2200)
    return () => clearTimeout(updTimer)
  }, [])

  // Global shortcuts
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (showMobileModal && e.key === 'Escape') setShowMobileModal(false)
      if (settingsOpen || navigation.drawer || showMobileModal || document.querySelector('.ops-dialog')) return
      if (e.altKey && e.code === 'Space' && !e.ctrlKey && !e.metaKey) {
        e.preventDefault()
        setCmdOpen(false)
        setActiveTab('dashboard')
        requestAnimationFrame(() => document.querySelector<HTMLTextAreaElement>('.home-surface .composer textarea')?.focus())
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setCmdOpen(prev => !prev)
      } else if ((e.ctrlKey || e.metaKey) && e.key === ',') {
        e.preventDefault()
        setCmdOpen(false)
        setSettingsSection('general')
        setSettingsOpen(prev => !prev)
      } else if (e.key === 'Escape' && cmdOpen) {
        setCmdOpen(false)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [cmdOpen, settingsOpen, navigation.drawer, showMobileModal])

  const openMobileModal = async () => {
    try {
      const info = await api.mobileInfo()
      if (!info.mobile_url) throw new Error('Missing pairing URL')
      setMobileInfo(info)
      setShowMobileModal(true)
    } catch {
      notify(t('无法获取配对地址，请检查电脑连接后重试。', 'Pairing link unavailable. Check your connection and retry.'), 'error')
    }
  }

  const quickStartRecording = async () => {
    try {
      const existing = await api.recorderStatus()
      if (existing.recording || existing.save_failed) {
        notify(t('请先完成或保存当前录制。', 'Finish or save the current recording first.'), 'warn')
        return
      }
      const now = new Date()
      const hh = String(now.getHours()).padStart(2, '0')
      const mm = String(now.getMinutes()).padStart(2, '0')
      const wf = await api.createWorkflow({
        name: `${t('录制流程', 'Recording')} ${hh}:${mm}`,
        description: t('通过桌面录制生成', 'Created by recording'),
        steps: [],
      })
      await rt.refreshAll()
      setSelectedWorkflowId(wf.id)
      await api.recorderStart({
        record_delays: true,
        min_delay_ms: 400,
        delay_mode: 'inline',
        auto_window_activate: true,
        capture_thumbnails: true,
        ignore_studio: true,
        target_workflow_id: wf.id,
        show_pill: true,
      })
      setActiveTab('editor')
      notify(t('已开启录制。点「步骤」查看最近动作，按 Esc 完成', 'Recording. Select Steps to review, Esc to finish.'), 'success')
    } catch (e: any) {
      notify(e.message || '启动录制失败', 'error')
    }
  }

  const activeRuns = rt.stats?.active_runs || []
  const editorRun = activeRuns.find(run => run.workflow_id === selectedWorkflowId)
  const headerRun = (activeTab === 'editor' && editorRun) || activeRuns[0]
  const pendingApprovals = (rt.stats?.pending_approvals ?? rt.approvals.filter(a => a.status === 'pending').length)
    + activeRuns.filter(run => run.assistance).length

  return (
    <TooltipProvider delayDuration={250}>
      <div className="studio-frame h-dvh w-full flex overflow-hidden select-none">
        <StudioNavigation
          layout={navigation}
          active={activeTab}
          onSelect={setActiveTab}
          onPrefetch={prefetchTab}
          onInspect={() => setInspecting(true)}
          onSettings={() => openSettings()}
          pending={pendingApprovals}
          running={activeRuns.length}
          update={!!updateInfo?.has_update}
        />

        <div className="flex-1 flex flex-col min-w-0 min-h-0">
          <header className="studio-header h-[52px] shrink-0 px-2 sm:px-3.5 bg-white border-b border-slate-200 flex items-center justify-between gap-1 sm:gap-3">
            <div className="flex items-center gap-1 sm:gap-3 min-w-0">
              {navigation.trigger}
              {headerRun ? (
                <div className="flex items-center gap-2 min-w-0">
                  <div className="flex min-w-0 items-center gap-2 px-3 py-1.5 rounded-full bg-[#e8f0fe] border border-[#c2e7ff] text-xs">
                    <span className={`w-2 h-2 rounded-full ${headerRun.paused ? 'bg-[#f9ab00]' : 'bg-[#365ce5] animate-pulse'}`} />
                    <span className="text-[#174ea6] font-medium truncate min-w-0 max-w-xs">
                      {headerRun.phone_task ? (headerRun.phone_task.local ? '电脑处理中 · ' : headerRun.phone_task.connected ? '手机正在操作 · ' : '等待手机处理 · ')
                        : headerRun.assistance ? '等待协助 · ' : headerRun.paused_reason === 'approval' ? '等待审批 · ' : headerRun.paused_reason === 'error' ? '执行出错 · '
                          : headerRun.paused ? '已暂停 · ' : headerRun.waiting ? '等待就绪 · ' : '执行中 · '}
                      {headerRun.workflow_name}
                    </span>
                    {headerRun.assistance && (
                      <button className="whitespace-nowrap text-blue-700" title={headerRun.assistance.message}
                        onClick={() => checkRun(headerRun).catch(e => notify(e.message, 'error'))}>
                        {headerRun.assistance.retry ? '确认重试' : '处理后复查'}
                      </button>
                    )}
                    {!['error', 'approval', 'assistance'].includes(headerRun.paused_reason || '') && (
                      <button
                        onClick={() => (headerRun.paused ? api.resumeRun(headerRun.run_id) : api.pauseRun(headerRun.run_id))}
                        className="p-0.5 rounded hover:bg-[#d2e3fc] text-[#1967d2]"
                        title={headerRun.paused ? '继续执行' : '暂停'}
                      >
                        {headerRun.paused ? <Play className="w-3.5 h-3.5" /> : <Pause className="w-3.5 h-3.5" />}
                      </button>
                    )}
                  </div>
                  {(rt.stats?.queue?.queued_count || 0) > 0 && (
                    <button
                      onClick={() => setActiveTab('runs')}
                      className="hidden sm:block shrink-0 px-2.5 py-1 rounded-full bg-[#fef7e0] border border-[#fdd663] text-[11px] text-[#b06000] font-mono hover:bg-[#feefc3] transition"
                      title="点击查看排队详情、插队或取消排队"
                    >
                      排队中 +{rt.stats?.queue?.queued_count}
                    </button>
                  )}
                </div>
              ) : (
                <div className="flex items-center gap-2 min-w-0">
                  <span className="hidden sm:inline text-xs text-slate-500">{groups.find(g => g.items.includes(activeTab))?.label}</span>
                  <span className="hidden sm:inline text-slate-300">/</span>
                  <h1 className="text-sm font-semibold text-slate-900 truncate">{destinations[activeTab].label}</h1>
                </div>
              )}
            </div>

            <div className="flex items-center gap-1 sm:gap-2 shrink-0">
              <button
                onClick={() => setCmdOpen(true)}
                aria-label="全局搜索"
                className="flex items-center justify-center gap-2 h-8 w-8 md:px-3 rounded-lg md:bg-slate-50 hover:bg-slate-100 md:border border-slate-200 text-xs text-slate-500 md:w-52 lg:w-64"
                title="按 Ctrl+K 快速搜索流程、页面与工具"
              >
                <Search className="w-3.5 h-3.5 text-[#5f6368] shrink-0" />
                <span className="hidden md:inline truncate">{t('搜索流程、页面和指令', 'Search workflows')}</span>
                <span className="ml-auto hidden md:inline"><kbd className="af-kbd">Ctrl K</kbd></span>
              </button>

              <div className="flex items-center sm:gap-1 sm:ml-1 sm:border-l sm:border-slate-200 sm:pl-3">
                <button className="h-8 rounded-lg text-xs font-semibold px-2 text-slate-600 hover:bg-slate-100" title={t('切换至英文 · 刷新界面', 'Switch to Chinese · Reload')} onClick={switchLanguage}>{t('EN', '中文')}</button>
                <Tooltip>
                  <TooltipTrigger asChild>
                    <Button variant="ghost" size="icon" aria-label={t('远程互联', 'Remote access')} onClick={openMobileModal} className="relative h-8 w-8 rounded-lg text-[#52525b] hover:text-[#18181b] hover:bg-[#f4f4f5]">
                      <Smartphone className="w-4 h-4" />
                    </Button>
                  </TooltipTrigger>
                  <TooltipContent>{t('远程互联与授权', 'Remote access')}</TooltipContent>
                </Tooltip>
                <Tooltip>
                  <TooltipTrigger asChild>
                    <Button variant={consoleOpen ? 'tonalBlue' : 'ghost'} size="icon" aria-label="实时日志" onClick={() => setConsoleOpen(!consoleOpen)} className="relative h-8 w-8 rounded-lg">
                      <Terminal className="w-4 h-4" />
                      {rt.liveLogs.length > 0 && !consoleOpen && <span className="absolute top-1.5 right-1.5 w-1.5 h-1.5 rounded-full bg-[#365ce5]" />}
                    </Button>
                  </TooltipTrigger>
                  <TooltipContent>{consoleOpen ? '收起实时日志终端' : `展开实时日志终端 (${rt.liveLogs.length} 条)`}</TooltipContent>
                </Tooltip>
                <Tooltip>
                  <TooltipTrigger asChild>
                    <Button
                      variant="ghost"
                      size="icon"
                      onClick={async () => {
                        const res = await api.stopAllRuns()
                        notify(res.stopped > 0 ? `已紧急停止 ${res.stopped} 个运行中任务` : '当前没有运行中的任务', res.stopped > 0 ? 'warn' : 'info')
                      }}
                      aria-label="紧急停止"
                      className="h-8 w-8 rounded-lg text-[#dc2626] hover:bg-[#fef2f2] hover:text-[#b91c1c]"
                    >
                      <OctagonX className="w-4 h-4" />
                    </Button>
                  </TooltipTrigger>
                  <TooltipContent>全局紧急停止全部任务 (F12)</TooltipContent>
                </Tooltip>
              </div>
            </div>
          </header>

          {!desktopInteractive && (
            <div className="px-5 py-2 bg-[#fef7e0] border-b border-[#fdd663] text-xs text-[#b06000] flex items-center justify-between gap-3">
              <span>
                当前后端运行在隔离桌面会话中（无法捕获真实键鼠）。请在 Windows 桌面双击{' '}
                <code className="px-1.5 py-0.5 rounded bg-white border border-[#fdd663] font-mono text-[#b06000]">启动_Runfold.bat</code> 启动服务。
              </span>
            </div>
          )}

          <main className="flex-1 min-h-0 overflow-hidden select-text">
            <div className="h-full" hidden={activeTab !== 'dashboard'}>
              <ErrorBoundary label={destinations.dashboard.label}>
                <DashboardView
                  onRefresh={rt.refreshAll}
                  stats={rt.stats}
                  workflows={rt.workflows}
                  schedules={rt.schedules}
                  runs={rt.runs}
                  onOpenWorkflow={id => { setSelectedWorkflowId(id); setActiveTab('editor') }}
                  onNewWorkflow={() => setCreating({})}
                  onQuickRecord={quickStartRecording}
                  onNavigate={tab => {
                    if (tab === 'ai') openSettings('ai')
                    else if (tab === 'vault') openSettings('general')
                    else setActiveTab(tab as StudioTab)
                  }}
                  onRunStarted={rid => setSelectedRunId(rid)}
                  onNotify={notify}
                />
              </ErrorBoundary>
            </div>
            {activeTab !== 'dashboard' && (
              <ErrorBoundary key={activeTab} label={destinations[activeTab].label}>
                <React.Suspense fallback={<LoadingView />}>
                  {activeTab === 'editor' && (
                    <WorkflowWorkbench
                      workflows={rt.workflows}
                      selectedId={selectedWorkflowId}
                      activeRun={editorRun || null}
                      stepStates={editorRun ? editorRun.step_states || {} : selectedWorkflowId === rt.finishedWorkflowId ? rt.stepStates : {}}
                      onClearRunStates={() => rt.setStepStates({})}
                      onOpenApprovals={() => setActiveTab('approvals')}
                      recorderTick={rt.recorderTick}
                      onSelect={setSelectedWorkflowId}
                      onRefresh={rt.refreshAll}
                      onInspect={() => setInspecting(true)}
                      onNewWorkflow={setCreating}
                      onOpenLogs={() => setConsoleOpen(v => !v)}
                      logsCount={rt.liveLogs.length}
                      onRunStarted={rid => setSelectedRunId(rid)}
                      onNotify={notify}
                    />
                  )}
                  {activeTab === 'approvals' && (
                    <ApprovalsView
                      approvals={rt.approvals}
                      activeRuns={activeRuns}
                      onRefresh={rt.refreshAll}
                      onOpenMobileModal={openMobileModal}
                      onOpenDevices={() => setActiveTab('devices')}
                      onNotify={notify}
                    />
                  )}
                  {activeTab === 'pools' && (
                    <PoolsView
                      onOpenWorkflow={id => { setSelectedWorkflowId(id); setActiveTab('editor') }}
                      approvals={rt.approvals}
                      activeRuns={activeRuns}
                      pools={rt.pools}
                      onRefresh={rt.refreshPools}
                      onOpenMobileModal={openMobileModal}
                      onNotify={notify}
                    />
                  )}
                  {activeTab === 'devices' && (
                    <ControlCanvasView
                      approvals={rt.approvals}
                      activeRuns={activeRuns}
                      onRefresh={rt.refreshAll}
                      onOpenMobileModal={openMobileModal}
                      onNotify={notify}
                    />
                  )}
                  {activeTab === 'scheduler' && (
                    <SchedulerView schedules={rt.schedules} workflows={rt.workflows} onRefresh={rt.refreshAll} onNotify={notify} />
                  )}
                  {activeTab === 'runs' && (
                    <RunsView
                      onEdit={id => {
                        if (!rt.workflows.some(w => w.id === id)) return notify(t('此流程已不存在', 'Workflow no longer exists'), 'warn')
                        setSelectedWorkflowId(id)
                        setActiveTab('editor')
                      }}
                      runs={rt.runs}
                      queue={rt.stats?.queue}
                      activeRuns={activeRuns}
                      selectedRunId={selectedRunId}
                      onSelectRun={setSelectedRunId}
                      onRefresh={rt.refreshAll}
                      onNotify={notify}
                    />
                  )}
                </React.Suspense>
              </ErrorBoundary>
            )}
            {creating && (
              <ErrorBoundary label={t('新建流程', 'Create workflow')} onReset={() => setCreating(null)}>
                <React.Suspense fallback={null}>
                  <CreateWorkflowDialog
                    options={creating}
                    workflows={rt.workflows}
                    onRefresh={rt.refreshAll}
                    onClose={() => setCreating(null)}
                    onNotify={notify}
                    onOpen={id => { setCreating(null); setSelectedWorkflowId(id); setActiveTab('editor') }}
                  />
                </React.Suspense>
              </ErrorBoundary>
            )}
            <Dialog.Root open={inspecting} onOpenChange={setInspecting}>
              <Dialog.Portal>
                <Dialog.Overlay className="fixed inset-0 z-[65] bg-slate-950/25 backdrop-blur-sm" />
                <Dialog.Content aria-describedby={undefined} className="inspection-dialog af-light-theme">
                  <div className="flex items-center justify-between px-5 pt-4">
                    <Dialog.Title className="font-semibold">{destinations.lab.label}</Dialog.Title>
                    <Dialog.Close aria-label={t('关闭', 'Close')}><X size={18} /></Dialog.Close>
                  </div>
                  <ErrorBoundary label={destinations.lab.label}>
                    <React.Suspense fallback={<LoadingView />}><ScreenToolsView onNotify={notify} /></React.Suspense>
                  </ErrorBoundary>
                </Dialog.Content>
              </Dialog.Portal>
            </Dialog.Root>
          </main>

          {consoleOpen && (
            <LiveConsoleDrawer logs={rt.liveLogs} onClear={() => rt.setLiveLogs([])} onClose={() => setConsoleOpen(false)} />
          )}

          <footer className="studio-footer h-7 shrink-0 px-3 bg-white border-t border-slate-200 flex items-center justify-between gap-2 text-[11px] text-[#71717a] select-none">
            <div className="flex items-center gap-4 min-w-0">
              <span className={`flex items-center gap-1.5 ${rt.wsConnected ? 'text-[#15803d]' : 'text-[#dc2626]'}`}>
                <span className={`w-1.5 h-1.5 rounded-full ${rt.wsConnected ? 'bg-[#16a34a]' : 'bg-[#dc2626]'}`} />
                {rt.wsConnected ? t('引擎在线', 'Connected') : t('引擎离线', 'Offline')}
                {envInfo?.mode === 'dev' && <span className="font-mono text-amber-700">DEV {envInfo.port}</span>}
              </span>
              {isAdmin !== null && (
                <span className={`hidden sm:inline ${isAdmin ? 'text-[#15803d]' : 'text-[#b45309]'}`}>
                  {isAdmin ? t('管理员', 'Admin') : t('标准权限', 'Standard')}
                </span>
              )}
              <button onClick={() => setActiveTab('runs')} className="hidden md:inline text-[#52525b] hover:text-[#18181b] transition tabular-nums" title="查看并发槽位与防撞车队列">
                {t('桌面锁:', 'Desktop:')} {rt.stats?.queue?.desktop_busy ? t('占用', 'Busy') : t('空闲', 'Idle')} · {t('后台:', 'Workers:')} {rt.stats?.queue?.background_running ?? 0}/
                {rt.stats?.queue?.max_background_workers ?? 4}
                {(rt.stats?.queue?.queued_count || 0) > 0 ? ` · 排队 ${rt.stats?.queue?.queued_count}` : ''}
              </button>
            </div>
            <div className="flex items-center gap-3 shrink-0">
              {deviceId && (
                <button onClick={openMobileModal} className="hidden xl:inline text-[#52525b] hover:text-[#365ce5] transition" title="扫码连接手机">
                  {t('设备码:', 'Device:')} {deviceId}
                </button>
              )}
              <button
                onClick={() => openSettings('updates')}
                className={`inline-flex items-center gap-1.5 hover:text-[#365ce5] transition ${updateInfo?.has_update ? 'text-[#2542be] font-semibold' : 'text-[#71717a]'}`}
              >
                {updateInfo?.has_update && <span className="w-1.5 h-1.5 rounded-full bg-[#365ce5] animate-pulse" />}
                v{updateInfo?.current_version || APP_VERSION}
                {updateInfo?.has_update ? ` → v${updateInfo.latest_version}` : ''}
              </button>
              <span className="hidden lg:inline text-[#a1a1aa]">{t('F12 急停', 'F12 Stop all')}</span>
            </div>
          </footer>
        </div>

        {settingsOpen && (
          <ErrorBoundary label={t('系统设置', 'Settings')} onReset={() => setSettingsOpen(false)}>
            <React.Suspense fallback={null}>
              <SettingsModal
                open={settingsOpen}
                initialSection={settingsSection}
                updateInfo={updateInfo}
                onCheckUpdate={force => checkDesktopUpdate(Boolean(force), false)}
                onClose={() => setSettingsOpen(false)}
                onNotify={notify}
              />
            </React.Suspense>
          </ErrorBoundary>
        )}

        <CommandPalette
          open={cmdOpen}
          onClose={() => setCmdOpen(false)}
          workflows={rt.workflows}
          updateInfo={updateInfo}
          onNavigate={setActiveTab}
          onSelectWorkflow={setSelectedWorkflowId}
          onInspect={() => setInspecting(true)}
          onOpenSettings={openSettings}
          onCheckUpdate={checkDesktopUpdate}
          onOpenMobileModal={openMobileModal}
          onNotify={notify}
        />

        {showMobileModal && mobileInfo && (
          <ErrorBoundary label={t('远程互联', 'Remote access')} onReset={() => setShowMobileModal(false)}>
            <React.Suspense fallback={null}>
              <DesktopShare
                initial={mobileInfo}
                close={() => setShowMobileModal(false)}
                refresh={refreshShare}
                settings={() => { setShowMobileModal(false); openSettings('network') }}
                test={async () => { await api.createDemoApproval(); await rt.refreshAll(); notify(t('已发送模拟协助请求', 'Test request sent'), 'success') }}
              />
            </React.Suspense>
          </ErrorBoundary>
        )}

        <div className="fixed bottom-5 right-5 z-[90] space-y-2 max-w-[min(384px,90vw)] pointer-events-none">
          {toasts.map(item => (
            <div
              key={item.id}
              className={`px-4 py-2.5 rounded-2xl border text-xs shadow-[0_8px_24px_rgba(32,33,36,0.14)] bg-white flex items-center gap-2.5 ${
                item.level === 'success' ? 'border-[#a8dab5] text-[#137333]'
                  : item.level === 'error' ? 'border-[#f6aea9] text-[#c5221f]'
                    : item.level === 'warn' ? 'border-[#fdd663] text-[#b06000]' : 'border-slate-200 text-[#202124]'
              }`}
            >
              <span className={`w-2 h-2 rounded-full shrink-0 ${
                item.level === 'success' ? 'bg-[#1e8e3e]' : item.level === 'error' ? 'bg-[#d93025]' : item.level === 'warn' ? 'bg-[#f9ab00]' : 'bg-[#365ce5]'
              }`} />
              <span className="font-medium">{item.message}</span>
            </div>
          ))}
        </div>
      </div>
    </TooltipProvider>
  )
}
