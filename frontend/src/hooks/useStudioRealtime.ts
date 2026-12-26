import { useCallback, useEffect, useRef, useState } from 'react'
import { api, createEventSocket } from '../api/client'
import type {
  ApprovalItem,
  DashboardStats,
  DataPool,
  RunLogEntry,
  RunRecord,
  Schedule,
  StepExecState,
  Workflow,
} from '../types'

type NotifyFn = (message: string, level?: 'info' | 'success' | 'warn' | 'error') => void

export function useStudioRealtime({
  selectedWorkflowId,
  setSelectedWorkflowId,
  setSelectedRunId,
  notify,
}: {
  selectedWorkflowId: string | null
  setSelectedWorkflowId: (id: string) => void
  setSelectedRunId: (id: string) => void
  notify: NotifyFn
}) {
  const [workflows, setWorkflows] = useState<Workflow[]>([])
  const [schedules, setSchedules] = useState<Schedule[]>([])
  const [runs, setRuns] = useState<RunRecord[]>([])
  const [approvals, setApprovals] = useState<ApprovalItem[]>([])
  const [pools, setPools] = useState<DataPool[]>([])
  const [stats, setStats] = useState<DashboardStats | null>(null)
  const [wsConnected, setWsConnected] = useState(false)
  const [stepStates, setStepStates] = useState<Record<string, StepExecState>>({})
  const [finishedWorkflowId, setFinishedWorkflowId] = useState('')
  const [recorderTick, setRecorderTick] = useState(0)
  const [liveLogs, setLiveLogs] = useState<RunLogEntry[]>([])

  const wsConnectedRef = useRef(false)
  wsConnectedRef.current = wsConnected
  const selectedWfRef = useRef(selectedWorkflowId)
  selectedWfRef.current = selectedWorkflowId
  const poolRequest = useRef(0)
  const refreshTimerRef = useRef<number | null>(null)

  const refreshPools = useCallback(async () => {
    const request = ++poolRequest.current
    const latest = await api.listPools()
    if (request === poolRequest.current) setPools(latest)
  }, [])

  const refreshAll = useCallback(async () => {
    try {
      const [wfs, schs, rns, st, aprs] = await Promise.all([
        api.listWorkflows(),
        api.listSchedules(),
        api.listRuns(60),
        api.getStats(),
        api.listApprovals(),
        refreshPools(),
      ])
      setWorkflows(wfs)
      setSchedules(schs)
      setRuns(rns)
      setStats(st)
      setApprovals(aprs)
      if (!selectedWfRef.current && wfs.length > 0) setSelectedWorkflowId(wfs[0].id)
    } catch {
      // backend might be starting
    }
  }, [refreshPools, setSelectedWorkflowId])

  // Coalesce burst WebSocket events so simultaneous updates trigger one refresh batch.
  const scheduleRefresh = useCallback((after?: () => void) => {
    if (refreshTimerRef.current !== null) window.clearTimeout(refreshTimerRef.current)
    refreshTimerRef.current = window.setTimeout(() => {
      refreshTimerRef.current = null
      void refreshAll().then(() => after?.())
    }, 220)
  }, [refreshAll])

  // Initial load + fallback polling only when the WebSocket is disconnected.
  useEffect(() => {
    void refreshAll()
    const fallbackPoll = window.setInterval(() => {
      if (wsConnectedRef.current) return
      api.getStats().then(setStats).catch(() => {})
    }, 10_000)
    return () => {
      window.clearInterval(fallbackPoll)
      if (refreshTimerRef.current !== null) window.clearTimeout(refreshTimerRef.current)
    }
  }, [refreshAll])

  // Live WebSocket telemetry stream
  useEffect(() => {
    let ws: WebSocket | null = null
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null

    const connect = () => {
      ws = createEventSocket((evt) => {
        if (evt.type === 'pair_requested') {
          notify(
            `收到「${evt.data.label || '远程设备'}」连接申请（核对码 ${evt.data.verify_code || '----'}），请点右上角连接图标审批`,
            'info',
          )
        } else if (evt.type === 'run_started') {
          setSelectedRunId(evt.data.run_id)
          scheduleRefresh()
        } else if (['run_progress', 'step_started', 'step_finished', 'debug_paused'].includes(evt.type)) {
          const data = evt.data
          const { run_id, step_id, variables } = data
          const state: StepExecState | null = evt.type === 'step_started' ? { status: 'running' }
            : evt.type === 'step_finished' ? { status: data.status, duration_ms: data.duration_ms, error: data.error }
            : evt.type === 'debug_paused' ? {
                status: data.reason === 'error' ? 'error_paused' : 'paused',
                reason: data.reason,
                error: data.error,
              }
            : null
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
                phone_task: data.phone_task,
              } : {}
              return { ...run, ...update, variables: variables ?? run.variables,
                step_states: state ? { ...run.step_states, [step_id]: state } : run.step_states }
            }),
          })
          if (evt.type !== 'debug_paused') return
          scheduleRefresh()
          notify(
            evt.data.reason === 'error'
              ? `步骤「${evt.data.step_name}」出错已冻结现场，可修改保存后原地重试`
              : evt.data.reason === 'human_intervention'
                ? `✋ 检测到人工操作，已停在「${evt.data.step_name}」，可继续或点「接管续录」`
                : `断点暂停于「${evt.data.step_name}」`,
            evt.data.reason === 'error' ? 'error' : 'warn',
          )
        } else if (evt.type === 'run_log') {
          setLiveLogs((prev) => [...prev.slice(-300), evt.data])
        } else if (evt.type === 'run_finished') {
          if (evt.data.step_states) {
            setFinishedWorkflowId(evt.data.workflow_id)
            if (evt.data.status === 'stopped') {
              setStepStates(
                Object.fromEntries(
                  Object.entries(evt.data.step_states as Record<string, StepExecState>)
                    .filter(([, v]) => v.status === 'error' || v.status === 'error_paused'),
                ),
              )
            } else {
              setStepStates(evt.data.step_states)
            }
          }
          scheduleRefresh()
          const st = evt.data.status
          notify(
            st === 'completed'
              ? `任务执行完成 (${evt.data.duration_ms}ms)`
              : st === 'stopped'
                ? '任务已停止'
                : `任务执行失败: ${evt.data.error_message || ''}`,
            st === 'completed' ? 'success' : st === 'stopped' ? 'warn' : 'error',
          )
        } else if (evt.type === 'replay_ready_for_record') {
          notify(`前置 ${evt.data.completed_steps} 步已复现，已自动开启衔接录制（按 ESC 结束）`, 'success')
        } else if (evt.type === 'recorder_finished') {
          if (evt.data.stitched) scheduleRefresh(() => setRecorderTick((tick) => tick + 1))
          if (evt.data.stitched && evt.data.step_count > 0) {
            notify(`录制完成，已自动衔接保存 ${evt.data.step_count} 个步骤`, 'success')
          }
        } else if (evt.type === 'approval_created') {
          scheduleRefresh()
          notify(`新远程协助请求：「${evt.data.title}」，已推送至手机客户端`, 'warn')
        } else if (evt.type === 'pool_updated') {
          void refreshPools().catch(() => {})
          if (evt.data?.synced_workflows) scheduleRefresh()
        } else if (evt.type === 'approval_resolved' || evt.type === 'queue_updated') {
          scheduleRefresh()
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
      if (reconnectTimer) clearTimeout(reconnectTimer)
      if (ws) {
        ws.onopen = ws.onclose = ws.onerror = ws.onmessage = null
        ws.close()
      }
    }
  }, [notify, refreshPools, scheduleRefresh, setSelectedRunId])

  return {
    workflows,
    schedules,
    runs,
    approvals,
    pools,
    stats,
    wsConnected,
    stepStates,
    setStepStates,
    finishedWorkflowId,
    recorderTick,
    liveLogs,
    setLiveLogs,
    refreshAll,
    refreshPools,
  }
}
