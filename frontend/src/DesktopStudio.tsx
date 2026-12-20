import * as Dialog from '@radix-ui/react-dialog'
import './operations.css'
import { switchLanguage, t } from './locale'
import './studio.css'
import { StudioNavigation, destinations, groups, useNavigation, type StudioTab } from './components/StudioNavigation'
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Workflow as WorkflowIcon,
  Terminal,
  Settings,
  MessageSquare,
  OctagonX,
  ChevronDown,
  Pause,
  Play,
  Trash2,
  Smartphone,
  X,
  Search,
  Chrome,
  ArrowRight,
  Command,
  Download,
  Radio,
} from 'lucide-react'
import { api, createEventSocket } from './api/client'
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from './components/ui/tooltip'
import { Button } from './components/ui/button'
import type {
  ApprovalItem,
  DashboardStats,
  DataPool,
  MobileInfo,
  RunLogEntry,
  RunRecord,
  Schedule,
  StepExecState,
  UpdateCheckResult,
  Workflow,
} from './types'
import type { CreationOptions } from './components/Blueprints/BlueprintsView'
import { DashboardView } from './components/Dashboard/DashboardView'
import { SettingsModal, SECTIONS, type SettingsSection } from './components/SettingsModal'
import { APP_VERSION } from './constants/release'
import { DesktopShare } from './components/DesktopShare'
import { checkRun, localShare } from './api/remote'

const WorkflowWorkbench = React.lazy(() => import('./components/WorkflowEditor/WorkflowWorkbench').then(m => ({ default: m.WorkflowWorkbench })))
const ScreenToolsView = React.lazy(() => import('./components/ScreenTools/ScreenToolsView').then(m => ({ default: m.ScreenToolsView })))
const CreateWorkflowDialog = React.lazy(() => import('./components/Blueprints/BlueprintsView').then(m => ({ default: m.CreateWorkflowDialog })))
const ApprovalsPoolsView = React.lazy(() => import('./components/ApprovalsPools/ApprovalsPoolsView').then(m => ({ default: m.ApprovalsPoolsView })))
const SchedulerView = React.lazy(() => import('./components/Scheduler/SchedulerView').then(m => ({ default: m.SchedulerView })))
const RunsView = React.lazy(() => import('./components/Runs/RunsView').then(m => ({ default: m.RunsView })))
const SpotlightCapsule = React.lazy(() => import('./components/SpotlightCapsule').then(m => ({ default: m.SpotlightCapsule })))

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
  const [activeTab, setActiveTab] = useState<StudioTab>('dashboard')
  const navigation = useNavigation()
  const [workflows, setWorkflows] = useState<Workflow[]>([])
  const [creating, setCreating] = useState<CreationOptions | null>(null)
  const [schedules, setSchedules] = useState<Schedule[]>([])
  const [runs, setRuns] = useState<RunRecord[]>([])
  const [approvals, setApprovals] = useState<ApprovalItem[]>([])
  const [pools, setPools] = useState<DataPool[]>([])
  const [stats, setStats] = useState<DashboardStats | null>(null)
  const [selectedWorkflowId, setSelectedWorkflowId] = useState<string | null>(null)
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null)

  // Real-time telemetry & debugger state
  const [wsConnected, setWsConnected] = useState(false)
  const [desktopInteractive, setDesktopInteractive] = useState(true)
  const [isAdmin, setIsAdmin] = useState<boolean | null>(null)
  const [envInfo, setEnvInfo] = useState<{ mode: string; port?: number } | null>(null)
  const [deviceId, setDeviceId] = useState<string>('')
  const [stepStates, setStepStates] = useState<Record<string, StepExecState>>({})
  const [finishedWorkflowId, setFinishedWorkflowId] = useState('')
  const [recorderTick, setRecorderTick] = useState(0)
  const [liveLogs, setLiveLogs] = useState<RunLogEntry[]>([])
  const [consoleOpen, setConsoleOpen] = useState(false)
  const [consoleHeight, setConsoleHeight] = useState(176)
  const [toasts, setToasts] = useState<ToastItem[]>([])

  // Mobile QR Pairing Modal
  const [showMobileModal, setShowMobileModal] = useState(false)
  const [sharing, setSharing] = useState(false)
  const refreshShare = () => { void localShare().then(s=>setSharing(s.busy)).catch(()=>{}) }
  useEffect(()=>{refreshShare()},[])
  const [mobileInfo, setMobileInfo] = useState<MobileInfo | null>(null)
  // Command palette & Ctrl+, Settings Modal
  const [cmdOpen, setCmdOpen] = useState(false)
  const [spotlightOpen, setSpotlightOpen] = useState(false)
  const [cmdQuery, setCmdQuery] = useState('')
  const [cmdIndex, setCmdIndex] = useState(0)
  const cmdInputRef = useRef<HTMLInputElement | null>(null)
  const [updateInfo, setUpdateInfo] = useState<UpdateCheckResult | null>(null)
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [settingsSection, setSettingsSection] = useState<SettingsSection>('general')

  const openSettings = useCallback((sec: SettingsSection = 'general') => {
    setSettingsSection(sec)
    setSettingsOpen(true)
  }, [])

  const notify = useCallback((message: string, level: 'info' | 'success' | 'warn' | 'error' = 'info') => {
    const id = Date.now() + Math.random()
    setToasts((prev) => [...prev.slice(-3), { id, message, level }])
    setTimeout(() => setToasts((prev) => prev.filter((t) => t.id !== id)), 4200)
  }, [])

  const checkDesktopUpdate = useCallback(
    async (force = false, openSettingsOnResult = false) => {
      try {
        const res = await api.checkUpdate(force)
        setUpdateInfo(res)
        if (openSettingsOnResult) {
          openSettings('updates')
        } else if (force) {
          notify(
            res.has_update ? `发现新版本 v${res.latest_version}，可点击一键安装升级` : `当前 v${res.current_version} 已是最新版本`,
            res.has_update ? 'success' : 'info'
          )
        }
      } catch {
        if (force || openSettingsOnResult) notify('检查更新失败，请检查网络连接', 'warn')
      }
    },
    [notify, openSettings]
  )

  const refreshAll = useCallback(async () => {
    try {
      const [wfs, schs, rns, st, aprs, pls] = await Promise.all([
        api.listWorkflows(),
        api.listSchedules(),
        api.listRuns(60),
        api.getStats(),
        api.listApprovals(),
        api.listPools(),
      ])
      setWorkflows(wfs)
      setSchedules(schs)
      setRuns(rns)
      setStats(st)
      setApprovals(aprs)
      setPools(pls)
      if (!selectedWorkflowId && wfs.length > 0) setSelectedWorkflowId(wfs[0].id)
    } catch {
      // backend might be starting
    }
  }, [selectedWorkflowId])

  useEffect(() => {
    refreshAll()
    api
      .health()
      .then((h: any) => {
        setDesktopInteractive(h.desktop_interactive !== false)
        setIsAdmin(typeof h.is_admin === 'boolean' ? h.is_admin : null)
        if (h.env_mode) {
          setEnvInfo({ mode: String(h.env_mode), port: typeof h.port === 'number' ? h.port : undefined })
        }
      })
      .catch(() => {})
    api
      .mobileInfo()
      .then((m) => {
        if (m.device_id) setDeviceId(m.device_id)
      })
      .catch(() => {})
    const params = new URLSearchParams(window.location.search)
    if (params.get('settings') === 'ai') {
      openSettings('ai')
      params.delete('settings')
      window.history.replaceState({}, '', window.location.pathname + (params.size ? '?' + params : '') + location.hash)
    }
    const wantsUpd = params.get('check_update') === '1'
    if (wantsUpd) {
      window.history.replaceState({}, '', window.location.pathname)
      checkDesktopUpdate(true, true)
    }
    const updTimer = setTimeout(() => {
      if (!wantsUpd) checkDesktopUpdate(false, false)
    }, 2200)
    const poll = setInterval(() => {
      api
        .getStats()
        .then((st) => {
          setStats(st)
        })
        .catch(() => {})
    }, 2500)
    return () => {
      clearTimeout(updTimer)
      clearInterval(poll)
    }
  }, [])

  // Global shortcuts
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (showMobileModal && e.key === 'Escape') setShowMobileModal(false)
      if (settingsOpen || navigation.drawer || showMobileModal || document.querySelector('.ops-dialog')) return
      if (e.altKey && e.code === 'Space' && !e.ctrlKey && !e.metaKey) {
        e.preventDefault()
        setCmdOpen(false)
        setSpotlightOpen((prev) => !prev)
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setSpotlightOpen(false)
        setCmdOpen((prev) => !prev)
        setCmdQuery('')
        setCmdIndex(0)
      } else if ((e.ctrlKey || e.metaKey) && e.key === ',') {
        e.preventDefault()
        setSpotlightOpen(false)
        setCmdOpen(false)
        setSettingsSection('general')
        setSettingsOpen((prev) => !prev)
      } else if (e.key === 'Escape' && (cmdOpen || spotlightOpen)) {
        setCmdOpen(false)
        setSpotlightOpen(false)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [cmdOpen, spotlightOpen, settingsOpen, navigation.drawer, showMobileModal])

  useEffect(() => {
    if (cmdOpen) {
      setTimeout(() => cmdInputRef.current?.focus(), 30)
    }
  }, [cmdOpen])

  const openMobileModal = async () => {
    try {
      const info = await api.mobileInfo()
      if (!info.mobile_url) throw new Error('Missing pairing URL')
      setMobileInfo(info)
      setShowMobileModal(true)
    } catch {
      notify(t('无法获取配对地址，请检查电脑连接后重试。','Pairing link unavailable. Check your connection and retry.'), 'error')
    }
  }

  // Live WebSocket telemetry stream
  useEffect(() => {
    let ws: WebSocket | null = null
    let reconnectTimer: any = null

    const connect = () => {
      ws = createEventSocket((evt) => {
        if (evt.type === 'remote_changed') {
          setSharing(evt.data.busy)
        } else if (evt.type === 'run_started') {
          setSelectedRunId(evt.data.run_id)
          refreshAll()
        } else if (['run_progress', 'step_started', 'step_finished', 'debug_paused'].includes(evt.type)) {
          const data = evt.data
          const { run_id, step_id, variables } = data
          const state: StepExecState | null = evt.type === 'step_started' ? { status: 'running' }
            : evt.type === 'step_finished' ? { status: data.status, duration_ms: data.duration_ms, error: data.error }
            : evt.type === 'debug_paused' ? { status: data.reason === 'error' ? 'error_paused' : 'paused',
                reason: data.reason, error: data.error } : null
          // Multiple background runs may have the same template step IDs.
          setStats(prev => !prev?.active_runs ? prev : {
            ...prev,
            active_runs: prev.active_runs.map(run => {
              if (run.run_id !== run_id) return run
              const update = evt.type === 'run_progress' || evt.type === 'step_started' ? {
                current_step_id: data.current_step_id ?? step_id,
                current_step_name: data.current_step_name ?? data.step_name,
                step_index: data.step_index, step_total: data.step_total,
                step_context: data.step_context, step_hint: data.step_hint, waiting: data.waiting,
                paused: data.paused ?? false, paused_reason: data.paused_reason, last_error: data.last_error,
                assistance: data.assistance,
              } : {}
              return { ...run, ...update, variables: variables ?? run.variables,
                step_states: state ? { ...run.step_states, [step_id]: state } : run.step_states }
            }),
          })
          if (evt.type !== 'debug_paused') return
          refreshAll()
          notify(
            evt.data.reason === 'error'
              ? `步骤「${evt.data.step_name}」出错已冻结现场，可修改保存后原地重试`
              : evt.data.reason === 'human_intervention'
              ? `✋ 检测到人工操作，已停在「${evt.data.step_name}」，可继续或点「接管续录」`
              : `断点暂停于「${evt.data.step_name}」`,
            evt.data.reason === 'error' ? 'error' : 'warn'
          )
        } else if (evt.type === 'run_log') {
          setLiveLogs((prev) => [...prev.slice(-300), evt.data])
        } else if (evt.type === 'run_finished') {
          if (evt.data.step_states) {
            setFinishedWorkflowId(evt.data.workflow_id)
            if (evt.data.status === 'stopped') {
              // 手动停止：清掉耗时/进度，恢复画布原样；仅保留异常步骤标记，便于定位
              setStepStates(
                Object.fromEntries(
                  Object.entries(evt.data.step_states as Record<string, StepExecState>).filter(([, v]) => v.status === 'error' || v.status === 'error_paused')
                )
              )
            } else {
              setStepStates(evt.data.step_states)
            }
          }
          refreshAll()
          const st = evt.data.status
          notify(
            st === 'completed'
              ? `任务执行完成 (${evt.data.duration_ms}ms)`
              : st === 'stopped'
              ? '任务已停止'
              : `任务执行失败: ${evt.data.error_message || ''}`,
            st === 'completed' ? 'success' : st === 'stopped' ? 'warn' : 'error'
          )
        } else if (evt.type === 'replay_ready_for_record') {
          notify(`前置 ${evt.data.completed_steps} 步已复现，已自动开启衔接录制（按 ESC 结束）`, 'success')
        } else if (evt.type === 'recorder_finished') {
          if (evt.data.stitched) refreshAll().then(() => setRecorderTick((t) => t + 1))
          if (evt.data.stitched && evt.data.step_count > 0) {
            notify(`录制完成，已自动衔接保存 ${evt.data.step_count} 个步骤`, 'success')
          }
        } else if (evt.type === 'approval_created') {
          refreshAll()
          notify(`新远程协助请求：「${evt.data.title}」，已推送至手机客户端`, 'warn')
        } else if (evt.type === 'approval_resolved' || evt.type === 'pool_updated' || evt.type === 'queue_updated') {
          refreshAll()
        } else if (evt.type === 'toast') {
          notify(evt.data.message, evt.data.level || 'info')
        }
      })
      ws.onopen = () => setWsConnected(true)
      ws.onclose = () => {
        setWsConnected(false)
        reconnectTimer = setTimeout(connect, 2500)
      }
      ws.onerror = () => ws?.close()
    }
    connect()
    return () => {
      clearTimeout(reconnectTimer)
      if (ws) {
        ws.onopen = ws.onclose = ws.onerror = ws.onmessage = null
        ws.close()
      }
    }
  }, [notify, refreshAll])

  const activeRuns = stats?.active_runs || []
  const editorRun = activeRuns.find(run => run.workflow_id === selectedWorkflowId)
  const headerRun = (activeTab === 'editor' && editorRun) || activeRuns[0]
  const pendingApprovals = (stats?.pending_approvals ?? approvals.filter(a => a.status === 'pending').length)
    + activeRuns.filter(run => run.assistance).length

  const quickStartRecording = async () => {
    try {
      const existing = await api.recorderStatus()
      if (existing.recording || existing.save_failed) {
        notify(t('请先完成或保存当前录制。','Finish or save the current recording first.'), 'warn')
        return
      }
      const now = new Date()
      const hh = String(now.getHours()).padStart(2, '0')
      const mm = String(now.getMinutes()).padStart(2, '0')
      const wf = await api.createWorkflow({
        name: `${t('录制流程','Recording')} ${hh}:${mm}`,
        description: t('通过桌面录制生成','Created by recording'),
        steps: [],
      })
      await refreshAll()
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
      notify(t('已开启录制。点「步骤」查看最近动作，按 Esc 完成','Recording. Select Steps to review, Esc to finish.'), 'success')
    } catch (e: any) {
      notify(e.message || '启动录制失败', 'error')
    }
  }

  // Build Command Palette items
  const cmdItems = useMemo(() => {
    const list: {
      id: string
      group: string
      title: string
      sub: string
      icon: any
      keywords?: string
      action: () => void
    }[] = [
      ...groups.flatMap(g => g.items.map(id => ({
        id: 'nav_' + id,
        group: g.label,
        title: destinations[id].label,
        sub: destinations[id].desc,
        icon: destinations[id].icon,
        action: () => setActiveTab(id),
      }))),
      {
        id: 'lab', group: destinations.editor.label, title: destinations.lab.label,
        sub: destinations.lab.desc, icon: destinations.lab.icon, keywords: '拾取工具 inspector OCR UIA CDP',
        action: () => setInspecting(true),
      },
      {
        id: 'act_runo', group: t('快捷工具','Tools'),
        title: t('打开 Runo 网页版','Open Runo in browser'),
        sub: t('在新标签页中使用语音、对话和流程','Voice, chat and workflows in a new tab'),
        icon: MessageSquare,
        action: () => { window.open('/?runo=1', '_blank', 'noopener,noreferrer') },
      },
      {
        id: 'act_settings',
        keywords: SECTIONS[0].keywords,
        group: t('系统设置','Settings'),
        title: t('打开系统设置 (Ctrl+,)','Open settings (Ctrl+,)'),
        sub: t('环境自检 · 开机自启 · 手机远程 · 变量密码库 · AI 引擎 · 软件更新','General, phone access, vault, AI and updates'),
        icon: Settings,
        action: () => openSettings('general'),
      },
      {
        id: 'act_updates',
        keywords: '版本 关于 升级 下载',
        group: t('系统设置','Settings'),
        title: updateInfo?.has_update ? `发现新版本 v${updateInfo.latest_version} — 检查与安装更新` : t('检查软件更新与关于','Check for updates'),
        sub: t('查看当前版本与一键增量升级','View version and install updates'),
        icon: Download,
        action: () => {
          openSettings('updates')
          checkDesktopUpdate(true, false)
        },
      },
      {
        id: 'act_mobile',
        group: t('快捷工具','Tools'),
        title: t('扫码连接手机','Pair phone'),
        sub: t('随时在手机端回复截图反馈与补充数据池','Handle approvals and add data from your phone'),
        icon: Smartphone,
        action: () => openMobileModal(),
      },
      {
        id: 'act_cdp',
        group: t('快捷工具','Tools'),
        title: t('一键启动可接管 Chrome (CDP 9222)','Launch Chrome (CDP 9222)'),
        sub: t('保留登录态接管真实浏览器进行网页自动化','Open a dedicated browser for web automation'),
        icon: Chrome,
        action: async () => {
          try {
            const st = await api.launchCDP({ channel: 'chrome', port: 9222, use_dedicated_profile: true })
            notify(st.connected ? 'Chrome CDP 已就绪' : 'Chrome 已启动', st.connected ? 'success' : 'info')
          } catch (e: any) {
            notify(e.message, 'error')
          }
        },
      },
      ...SECTIONS.filter(s => s.id !== 'general' && s.id !== 'updates').map(s => ({
        id: 'settings_' + s.id,
        group: t('系统设置','Settings'),
        title: s.label,
        icon: s.icon,
        sub: t('打开系统设置 · ','Settings · ') + s.label,
        keywords: s.keywords,
        action: () => openSettings(s.id),
      })),
      ...workflows.map((w) => ({
        id: `wf_${w.id}`,
        group: t('我的流程','Workflows'),
        title: w.name,
        sub: `${w.steps.length} ${t("步骤","steps")} · ${w.description || w.category}`,
        icon: WorkflowIcon,
        action: () => {
          setSelectedWorkflowId(w.id)
          setActiveTab('editor')
        },
      })),
    ]
    const q = cmdQuery.trim().toLowerCase()
    if (!q) return list.slice(0, 14)
    return list
      .filter((x) => x.title.toLowerCase().includes(q) || x.sub.toLowerCase().includes(q) || x.group.toLowerCase().includes(q) || x.keywords?.toLowerCase().includes(q))
      .slice(0, 16)
  }, [cmdQuery, workflows, updateInfo, openSettings, checkDesktopUpdate])

  useEffect(() => {
    if (cmdOpen) document.querySelector('[data-command-active="true"]')?.scrollIntoView({block:'nearest'})
  }, [cmdOpen, cmdIndex, cmdQuery])

  const executeCmd = (idx: number) => {
    const item = cmdItems[idx]
    if (!item) return
    setCmdOpen(false)
    item.action()
  }

  const startConsoleResize = (e: React.MouseEvent) => {
    e.preventDefault()
    const startY = e.clientY
    const startH = consoleHeight
    const maxH = typeof window !== 'undefined' ? Math.round(window.innerHeight * 0.7) : 600
    const onMove = (ev: MouseEvent) => {
      setConsoleHeight(Math.min(maxH, Math.max(100, startH - (ev.clientY - startY))))
    }
    const onUp = () => {
      window.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp)
    }
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
  }

  return (
    <TooltipProvider delayDuration={250}>
    <div className="studio-frame h-dvh w-full flex overflow-hidden select-none">
      <StudioNavigation layout={navigation} active={activeTab} onSelect={setActiveTab}
        onSettings={() => openSettings()} pending={pendingApprovals} running={activeRuns.length}
        update={!!updateInfo?.has_update} />

      {/* Main Content Area */}
      <div className="flex-1 flex flex-col min-w-0 min-h-0">
        {sharing && <div className="flex items-center justify-center gap-4 bg-blue-700 text-white py-2 text-xs">
          手机正在控制主屏幕 · Ctrl + Shift + F12 急停
          <button className="rounded-full bg-white px-3 py-1 text-blue-800" onClick={()=>localShare('disconnect').then(refreshShare).catch(e=>notify(e.message,'error'))}>断开本次连接</button>
        </div>}
        {/* Top Global Header Bar — Slim Architectural Header */}
        <header className="studio-header h-[52px] shrink-0 px-2 sm:px-3.5 bg-white border-b border-slate-200 flex items-center justify-between gap-1 sm:gap-3">
          <div className="flex items-center gap-1 sm:gap-3 min-w-0">
            {navigation.trigger}
            {headerRun ? (
              <div className="flex items-center gap-2 min-w-0">
                <div className="flex min-w-0 items-center gap-2 px-3 py-1.5 rounded-full bg-[#e8f0fe] border border-[#c2e7ff] text-xs">
                  <span className={`w-2 h-2 rounded-full ${headerRun.paused ? 'bg-[#f9ab00]' : 'bg-[#365ce5] animate-pulse'}`} />
                  <span className="text-[#174ea6] font-medium truncate min-w-0 max-w-xs">
                    {headerRun.assistance ? '等待协助 · ' : headerRun.paused_reason === 'approval' ? '等待审批 · ' : headerRun.paused_reason === 'error' ? '执行出错 · '
                      : headerRun.paused ? '已暂停 · ' : headerRun.waiting ? '等待就绪 · ' : '执行中 · '}
                    {headerRun.workflow_name}
                  </span>
                  {headerRun.assistance && <button className="whitespace-nowrap text-blue-700" title={headerRun.assistance.message}
                    onClick={()=>checkRun(headerRun).catch(e=>notify(e.message,'error'))}>{headerRun.assistance.retry?'确认重试':'处理后复查'}</button>}
                  {!['error', 'approval','assistance'].includes(headerRun.paused_reason || '') && <button
                    onClick={() => (headerRun.paused ? api.resumeRun(headerRun.run_id) : api.pauseRun(headerRun.run_id))}
                    className="p-0.5 rounded hover:bg-[#d2e3fc] text-[#1967d2]"
                    title={headerRun.paused ? '继续执行' : '暂停'}
                  >
                    {headerRun.paused ? <Play className="w-3.5 h-3.5" /> : <Pause className="w-3.5 h-3.5" />}
                  </button>}
                </div>
                {(stats?.queue?.queued_count || 0) > 0 && (
                  <button
                    onClick={() => setActiveTab('runs')}
                    className="hidden sm:block shrink-0 px-2.5 py-1 rounded-full bg-[#fef7e0] border border-[#fdd663] text-[11px] text-[#b06000] font-mono hover:bg-[#feefc3] transition"
                    title="点击查看排队详情、插队或取消排队"
                  >
                    排队中 +{stats?.queue?.queued_count}
                  </button>
                )}
              </div>
            ) : (
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <span className="hidden sm:inline text-xs text-slate-500">{groups.find(g => g.items.includes(activeTab))?.label}</span>
                  <span className="hidden sm:inline text-slate-300">/</span>
                  <h1 className="text-sm font-semibold text-slate-900 truncate">{destinations[activeTab].label}</h1>
                </div>
              </div>
            )}
          </div>

          <div className="flex items-center gap-1 sm:gap-2 shrink-0">
            <button
              onClick={() => {
                setCmdOpen(true)
                setCmdQuery('')
                setCmdIndex(0)
              }}
              aria-label="全局搜索"
              className="flex items-center justify-center gap-2 h-8 w-8 md:px-3 rounded-lg md:bg-slate-50 hover:bg-slate-100 md:border border-slate-200 text-xs text-slate-500 md:w-52 lg:w-64"
              title="按 Ctrl+K 快速搜索流程、页面与工具"
            >
              <Search className="w-3.5 h-3.5 text-[#5f6368] shrink-0" />
              <span className="hidden md:inline truncate">{t('搜索流程、页面和指令','Search workflows')}</span>
              <span className="ml-auto hidden md:inline"><kbd className="af-kbd">Ctrl K</kbd></span>
            </button>

            <div className="flex items-center sm:gap-1 sm:ml-1 sm:border-l sm:border-slate-200 sm:pl-3">
              <button className="h-8 rounded-lg text-xs font-semibold px-2 text-slate-600 hover:bg-slate-100" title={t('切换至英文 · 刷新界面','Switch to Chinese · Reload')} onClick={switchLanguage}>{t('EN','中文')}</button>
              {activeTab !== 'dashboard' && activeTab !== 'editor' && (<Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label={t('极速语音胶囊 (Alt+Space)', 'Voice Spotlight (Alt+Space)')}
                    onClick={() => setSpotlightOpen((prev) => !prev)}
                    className={`h-8 w-8 rounded-lg ${spotlightOpen ? 'text-emerald-600 bg-emerald-50' : 'text-[#52525b] hover:text-[#18181b] hover:bg-[#f4f4f5]'}`}
                  >
                    <Radio className="w-4 h-4" />
                  </Button>
                </TooltipTrigger>
                <TooltipContent>{t('极速语音命令胶囊 (Alt+Space)', 'Voice Spotlight (Alt+Space)')}</TooltipContent>
              </Tooltip>)}
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label={t('连接手机','Pair phone')} onClick={openMobileModal}
                    className="relative h-8 w-8 rounded-lg text-[#52525b] hover:text-[#18181b] hover:bg-[#f4f4f5]"
                  >
                    <Smartphone className="w-4 h-4" />
                  </Button>
                </TooltipTrigger>
                <TooltipContent>{t('连接手机','Pair phone')}</TooltipContent>
              </Tooltip>

              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant={consoleOpen ? 'tonalBlue' : 'ghost'}
                    size="icon"
                    aria-label="实时日志" onClick={() => setConsoleOpen(!consoleOpen)}
                    className="relative h-8 w-8 rounded-lg"
                  >
                    <Terminal className="w-4 h-4" />
                    {liveLogs.length > 0 && !consoleOpen && (
                      <span className="absolute top-1.5 right-1.5 w-1.5 h-1.5 rounded-full bg-[#365ce5]" />
                    )}
                  </Button>
                </TooltipTrigger>
                <TooltipContent>{consoleOpen ? '收起实时日志终端' : `展开实时日志终端 (${liveLogs.length} 条)`}</TooltipContent>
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
                    aria-label="紧急停止" className="h-8 w-8 rounded-lg text-[#dc2626] hover:bg-[#fef2f2] hover:text-[#b91c1c]"
                  >
                    <OctagonX className="w-4 h-4" />
                  </Button>
                </TooltipTrigger>
                <TooltipContent>全局紧急停止全部任务 (F12)</TooltipContent>
              </Tooltip>
            </div>
          </div>
        </header>

        {/* Non-interactive Windows Session Warning Banner */}
        {!desktopInteractive && (
          <div className="px-5 py-2 bg-[#fef7e0] border-b border-[#fdd663] text-xs text-[#b06000] flex items-center justify-between gap-3">
            <span>
              当前后端运行在隔离桌面会话中（无法捕获真实键鼠）。请在 Windows 桌面双击{' '}
              <code className="px-1.5 py-0.5 rounded bg-white border border-[#fdd663] font-mono text-[#b06000]">启动_Runfold.bat</code> 启动服务。
            </span>
          </div>
        )}

        {/* Active View */}
        <main className="flex-1 min-h-0 overflow-hidden select-text">
          <React.Suspense fallback={<LoadingView />}>
            <div className="h-full" hidden={activeTab !== 'dashboard'}>
              <DashboardView
                onRefresh={refreshAll}
                stats={stats}
                workflows={workflows}
                runs={runs}
                onOpenWorkflow={(id) => {
                  setSelectedWorkflowId(id)
                  setActiveTab('editor')
                }}
                onNewWorkflow={() => setCreating({})}
                onQuickRecord={quickStartRecording}
                onNavigate={(tab) => {
                  if (tab === 'ai') {
                    openSettings('ai')
                  } else if (tab === 'vault') {
                    openSettings('general')
                  } else {
                    setActiveTab(tab as StudioTab)
                  }
                }}
                onRunStarted={(rid) => {
                  setSelectedRunId(rid)
                }}
                onNotify={notify}
              />
            </div>
            {activeTab === 'editor' && (
              <WorkflowWorkbench
                workflows={workflows}
                selectedId={selectedWorkflowId}
                activeRun={editorRun || null}
                stepStates={editorRun ? editorRun.step_states || {} : selectedWorkflowId === finishedWorkflowId ? stepStates : {}}
                onClearRunStates={() => setStepStates({})}
                onOpenApprovals={() => setActiveTab('approvals')}
                recorderTick={recorderTick}
                onSelect={setSelectedWorkflowId}
                onRefresh={refreshAll}
                onInspect={() => setInspecting(true)}
                onNewWorkflow={setCreating}
                onOpenLogs={() => setConsoleOpen(v => !v)}
                logsCount={liveLogs.length}
                onRunStarted={(rid) => {
                  setSelectedRunId(rid)
                }}
                onNotify={notify}
              />
            )}
            {creating && <React.Suspense fallback={null}>
              <CreateWorkflowDialog options={creating} workflows={workflows} onRefresh={refreshAll}
                onClose={() => setCreating(null)} onNotify={notify}
                onOpen={(id) => {
                  setCreating(null)
                  setSelectedWorkflowId(id)
                  setActiveTab('editor')
                }}
              />
            </React.Suspense>}
            {(activeTab === 'approvals' || activeTab === 'pools') && (
              <ApprovalsPoolsView subTab={activeTab}
                approvals={approvals}
                activeRuns={activeRuns}
                pools={pools}
                onRefresh={refreshAll}
                onOpenMobileModal={openMobileModal}
                onNotify={notify}
              />
            )}
            {activeTab === 'scheduler' && (
              <SchedulerView schedules={schedules} workflows={workflows} onRefresh={refreshAll} onNotify={notify} />
            )}
            <Dialog.Root open={inspecting} onOpenChange={setInspecting}>
              <Dialog.Portal>
                <Dialog.Overlay className="fixed inset-0 z-[65] bg-slate-950/25 backdrop-blur-sm"/>
                <Dialog.Content aria-describedby={undefined} className="inspection-dialog af-light-theme">
                  <div className="flex items-center justify-between px-5 pt-4">
                    <Dialog.Title className="font-semibold">{destinations.lab.label}</Dialog.Title>
                    <Dialog.Close aria-label={t('关闭','Close')}><X size={18}/></Dialog.Close>
                  </div>
                  <React.Suspense fallback={<LoadingView/>}><ScreenToolsView onNotify={notify}/></React.Suspense>
                </Dialog.Content>
              </Dialog.Portal>
            </Dialog.Root>
            {activeTab === 'runs' && (
              <RunsView
                onEdit={id => {
                  if (!workflows.some(w => w.id === id)) return notify(t('此流程已不存在','Workflow no longer exists'), 'warn')
                  setSelectedWorkflowId(id)
                  setActiveTab('editor')
                }}
                runs={runs}
                queue={stats?.queue}
                activeRuns={activeRuns}
                selectedRunId={selectedRunId}
                onSelectRun={setSelectedRunId}
                onRefresh={refreshAll}
                onNotify={notify}
              />
            )}
          </React.Suspense>
        </main>

        {/* Collapsible Live Log Terminal Drawer — Clean Google Console Drawer */}
        {consoleOpen && (
          <div
            className="relative shrink-0 border-t border-slate-200 bg-white flex flex-col select-text"
            style={{ height: consoleHeight }}
          >
            {/* Height drag handle — consistent look with the column resizers */}
            <div
              onMouseDown={startConsoleResize}
              title="上下拖拽调整日志高度"
              className="group/resizer absolute top-0 inset-x-0 h-1.5 cursor-row-resize hover:bg-[#3b82f6]/40 transition-colors flex items-center justify-center z-10"
            >
              <span className="w-9 h-[3px] rounded-full bg-transparent group-hover/resizer:bg-[#365ce5] transition-colors" />
            </div>
            <div className="px-4 py-1.5 border-b border-slate-100 bg-[#f8fafd] flex items-center justify-between text-xs">
              <span className="font-medium text-[#202124] flex items-center gap-1.5">
                <Terminal className="w-3.5 h-3.5 text-[#365ce5]" /> 实时运行日志
                <span className="font-mono text-[10px] text-[#5f6368]">({liveLogs.length})</span>
              </span>
              <div className="flex items-center gap-2">
                <button onClick={() => setLiveLogs([])} className="af-btn-ghost py-0.5 px-2 text-[11px]">
                  <Trash2 className="w-3 h-3" /> 清空
                </button>
                <button onClick={() => setConsoleOpen(false)} className="af-btn-ghost p-1">
                  <ChevronDown className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
            <div className="flex-1 overflow-y-auto px-4 py-2 font-mono text-[11.5px] space-y-0.5 bg-[#fcfdff]">
              {liveLogs.length === 0 ? (
                <div className="text-[#80868b]">等待任务执行输出...</div>
              ) : (
                liveLogs.map((l, i) => (
                  <div key={i} className="flex items-start gap-2.5 leading-relaxed">
                    <span className="text-[#80868b] shrink-0 tabular-nums">{l.timestamp}</span>
                    <span
                      className={
                        l.level === 'error'
                          ? 'text-[#c5221f]'
                          : l.level === 'warn'
                          ? 'text-[#b06000]'
                          : l.level === 'success'
                          ? 'text-[#137333]'
                          : 'text-[#202124]'
                      }
                    >
                      {l.message}
                    </span>
                  </div>
                ))
              )}
            </div>
          </div>
        )}

        {/* Structured Bottom Status Bar */}
        <footer className="studio-footer h-7 shrink-0 px-3 bg-white border-t border-slate-200 flex items-center justify-between gap-2 text-[11px] text-[#71717a] select-none">
          <div className="flex items-center gap-4 min-w-0">
            <span className={`flex items-center gap-1.5 ${wsConnected ? 'text-[#15803d]' : 'text-[#dc2626]'}`}>
              <span className={`w-1.5 h-1.5 rounded-full ${wsConnected ? 'bg-[#16a34a]' : 'bg-[#dc2626]'}`} />
              {wsConnected ? t('引擎在线','Connected') : t('引擎离线','Offline')}
              {envInfo?.mode === 'dev' && <span className="font-mono text-amber-700">DEV {envInfo.port}</span>}
            </span>
            {isAdmin !== null && (
              <span
                className={`hidden sm:inline ${isAdmin ? 'text-[#15803d]' : 'text-[#b45309]'}`}
                title={
                  isAdmin
                    ? '当前以管理员权限运行，可直接操控向日葵、ToDesk 等高权限窗口'
                    : '当前为标准用户权限；如需自动化向日葵等管理员软件，请右键「启动_Runfold.bat」以管理员身份运行'
                }
              >
                {isAdmin ? t('管理员','Admin') : t('标准权限','Standard')}
              </span>
            )}
            <button
              onClick={() => setActiveTab('runs')}
              className="hidden md:inline text-[#52525b] hover:text-[#18181b] transition tabular-nums"
              title="查看并发槽位与防撞车队列"
            >
              {t('桌面锁:','Desktop:')} {stats?.queue?.desktop_busy ? t('占用','Busy') : t('空闲','Idle')} · {t('后台:','Workers:')} {stats?.queue?.background_running ?? 0}/
              {stats?.queue?.max_background_workers ?? 4}
              {(stats?.queue?.queued_count || 0) > 0 ? ` · 排队 ${stats?.queue?.queued_count}` : ''}
            </button>
          </div>
          <div className="flex items-center gap-3 shrink-0">
            {deviceId && (
              <button onClick={openMobileModal} className="hidden xl:inline text-[#52525b] hover:text-[#365ce5] transition" title="扫码连接手机">
                {t('设备码:','Device:')} {deviceId}
              </button>
            )}
            <button
              onClick={() => openSettings('updates')}
              className={`inline-flex items-center gap-1.5 hover:text-[#365ce5] transition ${
                updateInfo?.has_update ? 'text-[#2542be] font-semibold' : 'text-[#71717a]'
              }`}
              title={updateInfo?.has_update ? `发现新版本 v${updateInfo.latest_version}，点击打开设置升级` : '点击查看软件版本与更新'}
            >
              {updateInfo?.has_update && <span className="w-1.5 h-1.5 rounded-full bg-[#365ce5] animate-pulse" />}
              v{updateInfo?.current_version || APP_VERSION}
              {updateInfo?.has_update ? ` → v${updateInfo.latest_version}` : ''}
            </button>
            <span className="hidden lg:inline text-[#a1a1aa]">{t('F12 急停','F12 Stop all')}</span>
          </div>
        </footer>
      </div>

      {/* System settings */}
      <SettingsModal
        open={settingsOpen}
        initialSection={settingsSection}
        updateInfo={updateInfo}
        onCheckUpdate={(force) => checkDesktopUpdate(Boolean(force), false)}
        onClose={() => setSettingsOpen(false)}
        onNotify={notify}
      />

      {/* Command palette */}
      {cmdOpen && (
        <div
          className="fixed inset-0 z-50 bg-slate-900/40 backdrop-blur-sm flex items-start justify-center pt-[12vh] px-4"
          onClick={() => setCmdOpen(false)}
        >
          <div className="w-full max-w-xl bg-white rounded-2xl border border-[#e4e4e7] shadow-2xl overflow-hidden" onClick={(e) => e.stopPropagation()}>
            <div className="flex items-center gap-3 px-4 py-3 border-b border-[#e4e4e7]">
              <Command className="w-4 h-4 text-[#365ce5] shrink-0" />
              <input
                autoFocus ref={cmdInputRef}
                value={cmdQuery}
                onChange={(e) => {
                  setCmdQuery(e.target.value)
                  setCmdIndex(0)
                }}
                onKeyDown={(e) => {
                  if (e.nativeEvent.isComposing) return
                  if (e.key === 'ArrowDown') {
                    e.preventDefault()
                    setCmdIndex((i) => Math.max(0, Math.min(cmdItems.length - 1, i + 1)))
                  } else if (e.key === 'ArrowUp') {
                    e.preventDefault()
                    setCmdIndex((i) => Math.max(0, i - 1))
                  } else if (e.key === 'Enter') {
                    e.preventDefault()
                    executeCmd(cmdIndex)
                  }
                }}
                placeholder={t('搜索页面、流程、设置或指令','Search pages, workflows, settings or commands')}
                className="flex-1 min-w-0 bg-transparent text-sm text-[#18181b] placeholder-[#a1a1aa] focus:outline-none"
              />
              <kbd className="af-kbd">ESC</kbd>
            </div>
            <div className="max-h-[55vh] overflow-y-auto p-2 space-y-0.5">
              {cmdItems.length === 0 ? (
                <div className="py-10 text-center text-xs text-[#71717a]">{t('没有匹配的页面、流程或指令','No results')}</div>
              ) : (
                cmdItems.map((it, idx) => {
                  const Icon = it.icon
                  const selected = idx === cmdIndex
                  return (
                    <button
                      key={it.id}
                      data-command-active={selected}
                      onMouseMove={() => setCmdIndex(idx)}
                      onClick={() => executeCmd(idx)}
                      className={`w-full flex items-center gap-3 px-3 py-2.5 rounded-xl text-left transition ${
                        selected ? 'bg-[#ebf1ff] text-[#2542be]' : 'text-[#27272a] hover:bg-[#f4f4f5]'
                      }`}
                    >
                      <div
                        className={`w-7 h-7 rounded-lg flex items-center justify-center shrink-0 ${
                          selected ? 'bg-[#deeaff] text-[#2542be]' : 'bg-[#f4f4f5] text-[#52525b]'
                        }`}
                      >
                        <Icon className="w-3.5 h-3.5" />
                      </div>
                      <div className="min-w-0 flex-1">
                        <div className="text-[13px] font-medium truncate">{it.title}</div>
                        <div className="text-[11px] text-[#71717a] truncate">{it.sub}</div>
                      </div>
                      <span className="text-[10px] px-2 py-0.5 rounded-md bg-[#f4f4f5] border border-[#e4e4e7] text-[#52525b] shrink-0">
                        {it.group}
                      </span>
                      {selected && <ArrowRight className="w-3.5 h-3.5 text-[#365ce5] shrink-0" />}
                    </button>
                  )
                })
              )}
            </div>
            <div className="px-4 py-2 border-t border-[#e4e4e7] bg-[#fafafa] flex items-center justify-between text-[11px] text-[#71717a]">
              <span>{t('↑↓ 选择 · Enter 执行','↑↓ Select · Enter to open')}</span>
              <span>Runfold Search Everywhere</span>
            </div>
          </div>
        </div>
      )}

      {spotlightOpen && (
        <React.Suspense fallback={null}>
          <SpotlightCapsule
            workflows={workflows}
            onRefresh={refreshAll}
            onOpenWorkflow={(id) => {
              setSelectedWorkflowId(id)
              setActiveTab('editor')
            }}
            onClose={() => setSpotlightOpen(false)}
          />
        </React.Suspense>
      )}

      {showMobileModal && mobileInfo && <DesktopShare initial={mobileInfo}
        close={()=>setShowMobileModal(false)} refresh={refreshShare}
        settings={()=>{setShowMobileModal(false);openSettings('network')}}
        test={async()=>{await api.createDemoApproval();await refreshAll();notify(t('已发送模拟协助请求','Test request sent'),'success')}}/>}

      {/* Google Material 3 Light Toast Stack */}
      <div className="fixed bottom-5 right-5 z-[90] space-y-2 max-w-[min(384px,90vw)] pointer-events-none">
        {toasts.map((t) => (
          <div
            key={t.id}
            className={`px-4 py-2.5 rounded-2xl border text-xs shadow-[0_8px_24px_rgba(32,33,36,0.14)] bg-white flex items-center gap-2.5 ${
              t.level === 'success'
                ? 'border-[#a8dab5] text-[#137333]'
                : t.level === 'error'
                ? 'border-[#f6aea9] text-[#c5221f]'
                : t.level === 'warn'
                ? 'border-[#fdd663] text-[#b06000]'
                : 'border-slate-200 text-[#202124]'
            }`}
          >
            <span
              className={`w-2 h-2 rounded-full shrink-0 ${
                t.level === 'success'
                  ? 'bg-[#1e8e3e]'
                  : t.level === 'error'
                  ? 'bg-[#d93025]'
                  : t.level === 'warn'
                  ? 'bg-[#f9ab00]'
                  : 'bg-[#365ce5]'
              }`}
            />
            <span className="font-medium">{t.message}</span>
          </div>
        ))}
      </div>
    </div>
    </TooltipProvider>
  )
}
