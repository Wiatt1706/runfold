import { useCallback, useEffect, useRef, useState } from 'react'
import { api, createEventSocket, voiceSocketUrl } from '../../api/client'
import type { AudioEngineCatalog, AudioEngineId, CopilotTask, GhostCursorState, SafetyGateTicket } from '../../types'

const PARALLEL_KEY = 'runfold.runo.parallel.v1'

function readParallelPref(): boolean {
  try {
    return localStorage.getItem(PARALLEL_KEY) === '1'
  } catch {
    return false
  }
}

export function useCopilot(options: {
  enabled: boolean
  onSafetyPrompt?: () => void
  onNotice?: (msg: string) => void
}) {
  const [parallelMode, setParallelState] = useState<boolean>(readParallelPref)
  const [ghost, setGhost] = useState<GhostCursorState>({
    active: false, x: 0, y: 0, label: '', window_title: '', updated_at: 0,
  })
  const [pendingGates, setPendingGates] = useState<SafetyGateTicket[]>([])
  const [tasks, setTasks] = useState<CopilotTask[]>([])
  const [pinnedWindow, setPinnedWindow] = useState('')
  const [audioCatalog, setAudioCatalog] = useState<AudioEngineCatalog | null>(null)

  const latestOpts = useRef(options)
  latestOpts.current = options
  const voiceWsRef = useRef<WebSocket | null>(null)

  const toggleParallel = useCallback((next?: boolean) => {
    setParallelState(prev => {
      const val = next ?? !prev
      try {
        localStorage.setItem(PARALLEL_KEY, val ? '1' : '0')
      } catch { /* ignore */ }
      return val
    })
  }, [])

  const applyCopilotEvent = useCallback((payload: Record<string, any>) => {
    const kind = payload?.type
    if (kind === 'ghost_cursor' && payload.ghost) {
      setGhost(payload.ghost as GhostCursorState)
    } else if (kind === 'safety_gate_pending' && payload.ticket) {
      const ticket = payload.ticket as SafetyGateTicket
      setPendingGates(prev => [...prev.filter(t => t.ticket_id !== ticket.ticket_id), ticket])
      latestOpts.current.onSafetyPrompt?.()
    } else if (kind === 'safety_gate_resolved' && payload.ticket) {
      const tid = payload.ticket.ticket_id
      setPendingGates(prev => prev.filter(t => t.ticket_id !== tid))
    } else if (
      (kind === 'copilot_task_started' || kind === 'copilot_task_updated' || kind === 'copilot_task_finished') &&
      payload.task
    ) {
      const task = payload.task as CopilotTask
      setTasks(prev => [task, ...prev.filter(t => t.task_id !== task.task_id)].slice(0, 10))
    } else if (kind === 'reflex_done') {
      if (payload.window?.title && payload.intent === 'pin_background') {
        setPinnedWindow(String(payload.window.title))
      }
      if (payload.task) {
        const task = payload.task as CopilotTask
        setTasks(prev => [task, ...prev.filter(t => t.task_id !== task.task_id)].slice(0, 10))
      }
    } else if (kind === 'copilot_aborted') {
      setPendingGates([])
      setGhost(g => ({ ...g, active: false }))
      setTasks(prev => prev.map(t => (
        t.status === 'running' || t.status === 'waiting_confirm'
          ? { ...t, status: 'stopped', summary: '已双击 Esc 紧急叫停' }
          : t
      )))
    }
  }, [])

  // Subscribe to backend real-time broadcaster events whenever Runo is active or parallel copilot is enabled.
  useEffect(() => {
    if (!options.enabled && !parallelMode) return
    let closed = false
    let ws: WebSocket | null = null
    try {
      ws = createEventSocket(evt => {
        if (closed || !evt) return
        if (evt.type === 'copilot_event' && evt.data) {
          applyCopilotEvent(evt.data)
        } else if (evt.type === 'emergency_stop') {
          applyCopilotEvent({ type: 'copilot_aborted' })
          latestOpts.current.onNotice?.(
            evt.data?.reason === 'double_esc' ? '已连按两下 Esc 立刻叫停后台操作' : '已触发全局急停',
          )
        }
      })
      ws.onerror = () => { /* Test harness without /ws/events ignores cleanly */ }
    } catch { /* ignore */ }
    return () => {
      closed = true
      try { ws?.close() } catch { /* ignore */ }
    }
  }, [options.enabled, parallelMode, applyCopilotEvent])

  // Maintain zero-overhead `/ws/voice` channel when parallel streaming mode is active for mid-sentence reflexes.
  useEffect(() => {
    if (!parallelMode) {
      try { voiceWsRef.current?.close() } catch { /* ignore */ }
      voiceWsRef.current = null
      return
    }
    let ws: WebSocket | null = null
    try {
      ws = new WebSocket(voiceSocketUrl(undefined, (audioCatalog?.active_engine as string) || 'hybrid_stream'))
      ws.onmessage = ev => {
        try {
          const msg = JSON.parse(ev.data)
          applyCopilotEvent(msg)
        } catch { /* ignore */ }
      }
      ws.onerror = () => { /* ignore */ }
      voiceWsRef.current = ws
    } catch { /* ignore */ }
    return () => {
      voiceWsRef.current = null
      try { ws?.close() } catch { /* ignore */ }
    }
  }, [parallelMode, audioCatalog?.active_engine, applyCopilotEvent])

  const streamInterim = useCallback((interim: string) => {
    if (!parallelMode || !interim.trim()) return
    const ws = voiceWsRef.current
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'partial_text', text: interim }))
    }
  }, [parallelMode])

  const resolveGate = useCallback(async (approved: boolean, ticketId = '') => {
    const ws = voiceWsRef.current
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'safety_resolve', approved, ticket_id: ticketId }))
      setPendingGates(prev => (ticketId ? prev.filter(t => t.ticket_id !== ticketId) : prev.slice(0, -1)))
      return
    }
    try {
      await api.resolveSafetyGate(approved, ticketId)
      setPendingGates(prev => (ticketId ? prev.filter(t => t.ticket_id !== ticketId) : prev.slice(0, -1)))
    } catch (err: any) {
      latestOpts.current.onNotice?.(err?.message || '确认操作失败')
    }
  }, [])

  const abortAll = useCallback(async () => {
    const ws = voiceWsRef.current
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'interrupt' }))
    }
    try {
      await api.abortCopilot()
    } catch { /* ignore */ }
    applyCopilotEvent({ type: 'copilot_aborted' })
  }, [applyCopilotEvent])

  const refreshAudioEngines = useCallback(async () => {
    try {
      const cat = await api.getAudioEngines()
      setAudioCatalog(cat)
    } catch { /* ignore */ }
  }, [])

  const updateAudioEngine = useCallback(async (patch: {
    engine?: AudioEngineId
    asr_provider?: 'inherit' | 'browser' | 'openai_compatible' | 'local_sherpa'
    tts_provider?: 'browser' | 'system_sapi' | 'openai_tts' | 'muted'
    speculative_clauses?: boolean
    zero_focus?: boolean
  }) => {
    try {
      const updated = await api.updateAudioEngines(patch)
      setAudioCatalog(updated)
    } catch (err: any) {
      latestOpts.current.onNotice?.(err?.message || '切换音频引擎失败')
    }
  }, [])

  const activeTasks = tasks.filter(t => t.status === 'running' || t.status === 'waiting_confirm')

  return {
    parallelMode,
    toggleParallel,
    ghost,
    pendingGates,
    tasks,
    activeTasks,
    pinnedWindow,
    audioCatalog,
    streamInterim,
    resolveGate,
    abortAll,
    refreshAudioEngines,
    updateAudioEngine,
  }
}
