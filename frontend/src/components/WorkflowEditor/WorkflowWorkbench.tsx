import type { CreationOptions } from '../Blueprints/BlueprintsView'
import { WorkflowSidebar } from './WorkflowSidebar'
import { WorkflowSettingsModal } from './WorkflowSettingsModal'
import { defaultRecorderOptions, RecordButton, RecordingSession, type RecorderStatus } from './RecorderControls'
import { RunButton, WorkflowMenu, type EditorViewMode } from './WorkflowCommands'
import { t as tr } from '../../locale'
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  ArrowLeft,
  Check,
  CheckCircle2,
  ChevronRight,
  Download,
  History,
  Info,
  Layers,
  Loader2,
  PanelLeft,
  Plus,
  Save,
  ScanEye,
  Upload,
  Settings2,
  Sparkles,
  X,
  XCircle,
  Zap,
} from 'lucide-react'
import { api, type ProposalKind, type WorkflowMetricsResult, type WorkflowOptimizeResult } from '../../api/client'
import { useCodeSync } from './useCodeSync'
import { createNewStep } from '../../constants/actions'
import { APP_VERSION } from '../../constants/release'
import type { ActiveRunInfo, StepExecState, Workflow, WorkflowDiagnosis, WorkflowStep } from '../../types'
import { WorkflowAssistant } from './WorkflowAssistant'
import { RunToolbar } from './RunToolbar'
import { StepFlowCanvas } from './StepFlowCanvas'
import {
  applyDraft,
  collectAllStepIds,
  countAllSteps,
  deleteManyStepsInTree,
  deleteStepInTree,
  duplicateStepInTree,
  findStepInTree,
  findStepBreadcrumb,
  revealStepPath,
  findStepLocation,
  findCommonSelectionList,
  insertStepAtLocation,
  mapStepsInTree,
  moveStepRelative,
  moveStepsToLocation,
  moveStepToLocation,
  optimizeWaitSteps,
  updateStepInTree,
  type BranchKey,
} from './stepTree'
import { Button } from '../ui/button'
import { Badge } from '../ui/badge'
import { SimpleSelect } from '../ui/select'
import { cn } from '../../lib/utils'

const StepInspector = React.lazy(() => import('./StepInspector').then(m => ({ default: m.StepInspector })))

const WorkflowVersions = React.lazy(() => import('./WorkflowVersions').then(m => ({ default: m.WorkflowVersions })))

const ScriptModeEditor = React.lazy(() => import('./ScriptModeEditor').then(m => ({ default: m.ScriptModeEditor })))

interface Props {
  workflows: Workflow[]
  selectedId: string | null
  activeRun: ActiveRunInfo | null
  stepStates: Record<string, StepExecState>
  onClearRunStates?: () => void
  onOpenApprovals: () => void
  onOpenLogs?: () => void
  logsCount?: number
  recorderTick: number
  onSelect: (id: string) => void
  onRefresh: () => Promise<void>
  onInspect: () => void
  onNewWorkflow: (options: CreationOptions) => void
  onRunStarted: (runId: string) => void
  onNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void
}

const MAX_HISTORY = 40

export const WorkflowWorkbench: React.FC<Props> = ({
  workflows,
  selectedId,
  activeRun,
  stepStates,
  onOpenApprovals,
  onClearRunStates,
  onOpenLogs,
  logsCount,
  recorderTick,
  onSelect,
  onRefresh,
  onInspect, onNewWorkflow,
  onRunStarted,
  onNotify,
}) => {
  const [draft, setDraft] = useState<Workflow | null>(null)
  const savedDraft = useRef<Workflow | null>(null)
  const [review, setReview] = useState<{ kind: ProposalKind | 'versions'; saved: Workflow; tick: number }>()
  const [dirty, setDirty] = useState(false)
  const [saving, setSaving] = useState(false)
  const saveInFlight = useRef(false)
  const [conflictId, setConflictId] = useState<string>()
  // Auto-save: an edit tick restarts the debounce for every change (steps, params, code)
  const [editTick, setEditTick] = useState(0)
  const editVersion = useRef(0)
  editVersion.current = editTick
  const [autoSavedAt, setAutoSavedAt] = useState<string>('')
  const [selectedStepId, setSelectedStepId] = useState<string | null>(null)
  /** Breadcrumb stack when drilling into a sub-workflow component via "进入编辑" */
  const [parentNavStack, setParentNavStack] = useState<Array<{ id: string; name: string }>>([])
  const [showLeftList, setShowLeftList] = useState(true)
  const [leftWidth, setLeftWidth] = useState(240)
  const [inspectorWidth, setInspectorWidth] = useState(378)
  const moreButtonRef = useRef<HTMLButtonElement>(null)
  const [menu, setMenu] = useState<'more' | 'waits' | 'assistant' | null>(null)
  const [showInspector, setShowInspector] = useState(false)
  const [showSettings, setShowSettings] = useState(false)
  const [varsJsonText, setVarsJsonText] = useState('{}')
  const [diag, setDiag] = useState<WorkflowDiagnosis | null>(null)
  const [diagOpen, setDiagOpen] = useState(false)
  const [diagBusy, setDiagBusy] = useState(false)
  const [optResult, setOptResult] = useState<WorkflowOptimizeResult | null>(null)
  const [optOpen, setOptOpen] = useState(false)
  const [optBusy, setOptBusy] = useState(false)

  // Unified Steps <-> Split <-> Code single-entity synchronized view state
  const [viewMode, setViewMode] = useState<EditorViewMode>('steps')
  const [splitRatio, setSplitRatio] = useState(54) // % width for Steps canvas in Split mode
  const [hoveredFlowStepId, setHoveredFlowStepId] = useState<string | null>(null)
  const [hoveredCodeStepId, setHoveredCodeStepId] = useState<string | null>(null)
  const [codeFocusTick, setCodeFocusTick] = useState(0)
  const [collapsedIds, setCollapsedIds] = useState<Set<string>>(() => new Set())
  const [flowScrollTick, setFlowScrollTick] = useState(0)
  const [followRun, setFollowRun] = useState(true)

  const splitContainerRef = useRef<HTMLDivElement | null>(null)
  const draftRef = useRef<Workflow | null>(null)
  draftRef.current = draft
  const viewModeRef = useRef<EditorViewMode>(viewMode)
  viewModeRef.current = viewMode

  const {
    codeText,
    setCodeText,
    codeDirty,
    setCodeDirty,
    codeSyncError,
    setCodeSyncError,
    codeSyncing,
    renderCodeForSteps,
    scheduleCodeRefresh,
    syncCodeIntoDraft,
    handleSwitchView,
    handleCodeChange,
    resetForWorkflowChange,
    invalidatePending,
  } = useCodeSync({
    draftRef,
    viewMode,
    viewModeRef,
    setViewMode,
    setDraft,
    setDirty,
    setEditTick,
    setShowInspector,
    selectedStepId,
    setCodeFocusTick,
    onNotify,
  })

  // Undo / Redo stacks for steps editing
  const [undoStack, setUndoStack] = useState<WorkflowStep[][]>([])
  const [redoStack, setRedoStack] = useState<WorkflowStep[][]>([])

  // Multi-select batch orchestration mode (pack into loop / IF / toggle / delete)
  const [packMode, setPackMode] = useState(false)
  const [packIds, setPackIds] = useState<string[]>([])
  const packIdSet = useMemo(() => new Set(packIds), [packIds])

  // 快捷键：Ctrl/⌘+A 全选 · Delete/Backspace 删除选中 · Esc 逐级退出（清选择 → 退多选 → 取消步骤激活）
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.defaultPrevented || recordingRef.current || document.querySelector('.settings-shell, .studio-drawer, .ops-dialog')) return
      const el = document.activeElement as HTMLElement | null
      const typing = !!el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.isContentEditable)
      if (typing) return
      // 弹层/对话框打开时交给它们自己处理 Esc
      const layerOpen = !!document.querySelector('[data-radix-popper-content-wrapper], [role="dialog"]')
      if (e.key === 'Escape' && !layerOpen) {
        if (packIds.length > 0) {
          e.preventDefault()
          setPackIds([])
          return
        }
        if (packMode) {
          e.preventDefault()
          setPackMode(false)
          setPackIds([])
          return
        }
        if (selectedStepId) {
          e.preventDefault()
          setSelectedStepId(null)
          setShowInspector(false)
        }
        return
      }
      if (packMode && (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'a') {
        e.preventDefault()
        setPackIds(collectAllStepIds(draftRef.current?.steps || []))
        return
      }
      if (packIds.length > 0 && (e.key === 'Delete' || e.key === 'Backspace')) {
        e.preventDefault()
        handleBatchDelete()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [packMode, packIds, selectedStepId])

  const [recStatus, setRecStatus] = useState<RecorderStatus | null>(null)
  const [recBusy, setRecBusy] = useState(false)
  const recording = recStatus !== null
  const recordingRef = useRef(false)
  recordingRef.current = recording
  const [postRecordSummary, setPostRecordSummary] = useState<{ count: number; stepIds: Set<string> } | null>(null)
  const [wfMetrics, setWfMetrics] = useState<WorkflowMetricsResult | null>(null)
  const preRecordIdsRef = useRef<Set<string>>(new Set())
  const [recOpts, setRecOpts] = useState(defaultRecorderOptions)

  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const currentWf = workflows.find((w) => w.id === selectedId) || workflows[0] || null

  // A restored draft also resets pending code sync, selection and the old undo history.
  function loadDraft(workflow: Workflow) {
    savedDraft.current = workflow
    setConflictId(undefined)
    setReview(undefined)
    resetForWorkflowChange()
    setAutoSavedAt('')
    setCollapsedIds(new Set())
    const cloned: Workflow = JSON.parse(JSON.stringify(workflow))
    setDraft(cloned)
    setVarsJsonText(JSON.stringify(cloned.variables || {}, null, 2))
    setDirty(false)
    setSelectedStepId(null)
    setShowInspector(false)
    setMenu(null)
    setPostRecordSummary(null)
    setDiag(null)
    setDiagOpen(false)
    setOptResult(null)
    setOptOpen(false)
    setUndoStack([])
    setRedoStack([])
    setPackMode(false)
    setPackIds([])

    setCodeText(cloned.script_code || '')
    if ((!cloned.steps || cloned.steps.length === 0) && cloned.script_code?.trim()) {
      api
        .syncCode(cloned.script_code, [])
        .then((res) => {
          if (draftRef.current?.steps === cloned.steps && res.ok && res.steps.length) {
            setDraft((prev) => (prev && prev.id === cloned.id ? { ...prev, steps: res.steps } : prev))
          }
        })
        .catch(() => {})
    } else if (viewMode === 'code' || viewMode === 'split') {
      renderCodeForSteps(cloned.steps || [])
    }
  }

  useEffect(() => {
    if (currentWf && (!draft || draft.id !== currentWf.id)) loadDraft(currentWf)
  }, [currentWf?.id, workflows.length])

  // Reload fresh workflow directly from server after recorder finishes
  useEffect(() => {
    if (recorderTick > 0 && draft?.id) {
      const prevIds = preRecordIdsRef.current.size
        ? preRecordIdsRef.current
        : new Set(collectAllStepIds(draftRef.current?.steps || []))
      api
        .getWorkflow(draft.id)
        .then(async (fresh) => {
          if (draftRef.current?.id !== fresh.id) return
          savedDraft.current = fresh
          setReview(undefined)
          const allNewIds = collectAllStepIds(fresh.steps || []).filter((id) => !prevIds.has(id))
          preRecordIdsRef.current = new Set()
          setDraft(fresh)
          setDirty(false)
          setCodeDirty(false)
          setCodeSyncError(null)
          if (allNewIds.length > 0) {
            setPostRecordSummary({ count: allNewIds.length, stepIds: new Set(allNewIds) })
            setSelectedStepId(allNewIds[allNewIds.length - 1])
            setFlowScrollTick((t) => t + 1)
          } else if (fresh.steps?.length) {
            setSelectedStepId(fresh.steps[fresh.steps.length - 1].id)
          }
          if (viewModeRef.current === 'code' || viewModeRef.current === 'split') {
            await renderCodeForSteps(fresh.steps || [])
          } else {
            setCodeText(fresh.script_code || '')
          }
        })
        .catch(() => {})
    }
  }, [recorderTick, renderCodeForSteps])

  // An execution can hand off directly to recording, including from a debug pause.
  useEffect(() => {
    let disposed = false
    let pending = false
    const syncRec = async () => {
      if (pending) return
      pending = true
      try {
        const st = await api.recorderStatus()
        if (disposed) return
        setRecStatus(st.recording ? st : null)
      } catch {
        // Keep the last confirmed status during a transient disconnect.
      } finally {
        pending = false
      }
    }
    syncRec()
    const timer = recording ? setInterval(syncRec, 450) : undefined
    return () => {
      disposed = true
      clearInterval(timer)
    }
  }, [recording, recorderTick, activeRun?.run_id])

  useEffect(() => {
    const wfId = draft?.id
    if (!wfId) {
      setWfMetrics(null)
      return
    }
    let cancelled = false
    api
      .getWorkflowMetrics(wfId, 300)
      .then((res) => {
        if (!cancelled) setWfMetrics(res)
      })
      .catch(() => {
        if (!cancelled) setWfMetrics(null)
      })
    return () => {
      cancelled = true
    }
  }, [draft?.id, activeRun?.run_id, activeRun?.paused])

  const patchDraft = useCallback((patch: Partial<Workflow>) => {
    setDraft((prev) => (prev ? { ...prev, ...patch } : prev))
    setDirty(true)
    setEditTick((t) => t + 1)
  }, [])

  /** Commit a steps tree mutation with undo history + live code refresh in Split/Code views */
  const commitSteps = useCallback(
    (nextSteps: WorkflowStep[], opts?: { pushHistory?: boolean; immediateCode?: boolean }) => {
      if (recordingRef.current) {
        onNotify('录制中已锁定步骤编辑，完成或放弃录制后再修改', 'warn')
        return
      }
      const cur = draftRef.current
      if (!cur) return
      if (cur.steps === nextSteps) return
      setPostRecordSummary(null)
      invalidatePending()
      setRedoStack([])
      if (opts?.pushHistory !== false) {
        const snapshot = cur.steps
        setUndoStack((prev) => [...prev.slice(-(MAX_HISTORY - 1)), snapshot])
      }
      setDraft((prev) => (prev ? { ...prev, steps: nextSteps } : prev))
      setDirty(true)
      setEditTick((t) => t + 1)
      if (opts?.immediateCode) {
        if (viewModeRef.current === 'split' || viewModeRef.current === 'code') {
          renderCodeForSteps(nextSteps)
        }
      } else {
        scheduleCodeRefresh(nextSteps)
      }
    },
    [renderCodeForSteps, scheduleCodeRefresh]
  )

  const handleUndo = useCallback(() => {
    const cur = draftRef.current
    if (!cur || undoStack.length === 0) return
    const previous = undoStack[undoStack.length - 1]
    setUndoStack((prev) => prev.slice(0, -1))
    setRedoStack((prev) => [...prev, cur.steps])
    setDraft((prev) => (prev ? { ...prev, steps: previous } : prev))
    setDirty(true)
    setSelectedStepId(id => id && findStepInTree(previous, id) ? id : null)
    setEditTick(t => t + 1)
    scheduleCodeRefresh(previous)
    onNotify('已撤销上一步流程修改', 'info')
  }, [undoStack, scheduleCodeRefresh, onNotify])

  const handleRedo = useCallback(() => {
    const cur = draftRef.current
    if (!cur || redoStack.length === 0) return
    const restored = redoStack[redoStack.length - 1]
    setRedoStack((prev) => prev.slice(0, -1))
    setUndoStack((prev) => [...prev, cur.steps])
    setDraft((prev) => (prev ? { ...prev, steps: restored } : prev))
    setDirty(true)
    setSelectedStepId(id => id && findStepInTree(restored, id) ? id : null)
    setEditTick(t => t + 1)
    scheduleCodeRefresh(restored)
    onNotify('已重做流程修改', 'info')
  }, [redoStack, scheduleCodeRefresh, onNotify])

  const showMetrics = async () => {
    const target = draftRef.current
    if (!target || optBusy) return
    setOptBusy(true)
    try {
      const res = await api.optimizeWorkflowAI(target.id, { allow_ai_rewrite: false })
      if (draftRef.current?.id !== target.id) return
      setOptResult(res)
      setOptOpen(true)
    } catch (e: unknown) {
      onNotify(e instanceof Error ? e.message : tr('量化优化分析失败', 'Metric optimization failed'), 'error')
    } finally {
      setOptBusy(false)
    }
  }

  /** Jump straight to a step's exact code block (auto-opens Split view if in Steps-only mode!) */
  const handleOpenCodeForStep = useCallback(
    async (stepId: string) => {
      const cur = draftRef.current
      if (!cur) return
      setSelectedStepId(stepId)
      if (viewModeRef.current === 'steps') {
        await renderCodeForSteps(cur.steps)
        setShowInspector(false)
        setViewMode('split')
        setTimeout(() => setCodeFocusTick((t) => t + 1), 90)
      } else {
        setCodeFocusTick((t) => t + 1)
      }
    },
    [renderCodeForSteps]
  )

  // Ctrl+S shortcut
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (document.querySelector('.settings-shell, .studio-drawer, .ops-dialog')) return
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
        e.preventDefault()
        if (draft && !recordingRef.current) handleSave()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [draft, dirty, varsJsonText, viewMode, codeText, codeDirty, codeSyncError])

  const runDiagnosis = async () => {
    if (!draft) return
    const target = await syncCodeIntoDraft(false)
    if (!target) return
    setDiagBusy(true)
    try {
      const res = await api.diagnoseDraft({ ...target, mode: 'steps' }, target.id)
      setDiag(res)
      setDiagOpen(true)
      if (res.summary.errors === 0 && res.summary.warnings === 0) {
        onNotify(`体检通过（${res.score} 分 · ${res.lane_label}）`, 'success')
      } else {
        onNotify(
          `体检发现 ${res.summary.errors} 个错误、${res.summary.warnings} 个警告，点击下方列表即可定位`,
          res.summary.errors > 0 ? 'error' : 'warn'
        )
      }
    } catch (e: any) {
      onNotify(`诊断失败: ${e.message}`, 'error')
    } finally {
      setDiagBusy(false)
    }
  }

  const handleSave = async (opts?: { silent?: boolean; copy?: boolean }): Promise<Workflow | null> => {
    const base = savedDraft.current
    if (!draft || !base || base.id !== draft.id || saveInFlight.current) return null
    if (conflictId === draft.id && !opts?.copy) {
      onNotify(tr('草稿有冲突，请先另存副本或重新加载。', 'Save a copy or reload the changed draft first.'), 'warn')
      return null
    }
    saveInFlight.current = true
    setSaving(true)
    try {
      const synced = await syncCodeIntoDraft(false)
      if (!synced) return null

      let parsedVars = synced.variables
      try {
        parsedVars = JSON.parse(varsJsonText || '{}')
      } catch {
        onNotify('流程变量 JSON 格式有误，已保留上次有效变量', 'warn')
      }
      // Empty script_code asks the server to render in the same save request.
      const latestCode = viewMode === 'steps' ? '' : codeText
      if (base !== savedDraft.current || synced.id !== base.id) return null
      const payload: Partial<Workflow> = {
        name: synced.name,
        description: synced.description,
        category: synced.category,
        tags: synced.tags,
        mode: 'steps',
        steps: synced.steps,
        script_code: latestCode,
        variables: parsedVars,
        inputs: synced.inputs || [],
        outputs: synced.outputs || [],
        settings: synced.settings,
        hotkey: synced.hotkey || null,
      }
      if (opts?.copy) {
        const copy = await api.createWorkflow({ ...payload, name: synced.name + tr('（副本）', ' (copy)'), hotkey: null })
        await onRefresh()
        if (base === savedDraft.current && editVersion.current === editTick) {
          onSelect(copy.id)
          loadDraft(copy)
        }
        onNotify(tr('已另存为新流程。', 'Saved as a new workflow.'), 'success')
        return copy
      }
      const saved = await api.updateWorkflow(synced.id, { ...payload, expected_edit_revision: base.edit_revision })
      if (draftRef.current?.id !== synced.id || base !== savedDraft.current) return null
      // Keep our own latest successful revision even if typing continued during the request.
      savedDraft.current = saved
      if (editVersion.current !== editTick) return null
      if (viewModeRef.current === 'steps') setCodeText(saved.script_code)
      setDraft({ ...saved, steps: synced.steps })
      setDirty(false)
      setCodeDirty(false)
      setCodeSyncError(null)
      setAutoSavedAt(
        new Date().toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })
      )
      await onRefresh()
      if (!opts?.silent) onNotify(`已保存「${saved.name}」`, 'success')
      return saved
    } catch (e: any) {
      if (e.status === 409 && base === savedDraft.current) setConflictId(base.id)
      else onNotify(e.message, 'error')
      return null
    } finally {
      saveInFlight.current = false
      setSaving(false)
    }
  }

  // Latest save fn for the debounced auto-save (avoids re-arming on every render)
  const handleSaveRef = useRef(handleSave)
  useEffect(() => {
    handleSaveRef.current = handleSave
  })

  // Auto-save: debounce ~1.2s after the last edit, skip while saving/recording or on code syntax errors
  useEffect(() => {
    if (!draft || saving || recording || conflictId === draft.id) return
    if (!dirty && !codeDirty) return
    if (codeSyncError) return
    const timer = window.setTimeout(() => {
      void handleSaveRef.current({ silent: true })
    }, 1200)
    return () => window.clearTimeout(timer)
  }, [editTick, dirty, codeDirty, codeSyncError, draft?.id, saving, recording, conflictId])

  const launchRun = async (opts: {
    step_ids?: string[]
    debug_mode?: boolean
    pause_on_error?: boolean
    start_from_step_id?: string
    stop_after_step_id?: string
    then_record?: boolean
  }) => {
    if (!draft) return
    const target = dirty || codeDirty ? await handleSave() : draft
    if (!target) return
    try {
      const res = await api.runWorkflow(target.id, {
        ...opts,
        record_options: opts.then_record ? recOpts : undefined,
      })
      onRunStarted(res.run_id)
      if (opts.step_ids) {
        onNotify('已申请单独试跑手机接管，可在运行栏停止', 'info')
      } else if (opts.then_record) {
        onNotify('正在自动复现前置步骤，完成后将无缝进入后续追加录制（按 ESC 结束）', 'info')
      } else if (opts.debug_mode) {
        onNotify('已进入断点调试模式：遇断点或报错将冻结现场，修改保存后可原地重试', 'info')
      } else {
        onNotify(`已启动执行「${target.name}」（按 F12 急停）`, 'info')
      }
    } catch (e: any) {
      onNotify(`启动失败: ${e.message}`, 'error')
    }
  }

  const openCreation = async (options: CreationOptions = {}) => {
    if ((dirty || codeDirty) && !(await handleSave({ silent: true }))) return
    onNewWorkflow(options)
  }

  const openReview = async (kind: ProposalKind | 'versions') => {
    if (!draft || saving || recording) return
    try {
      JSON.parse(varsJsonText || '{}')
    } catch {
      onNotify(tr('请先在流程设置中修正变量 JSON。', 'Fix the variables JSON in workflow settings first.'), 'error')
      return
    }
    const source = dirty || codeDirty ? await handleSave({ silent: true }) : savedDraft.current
    if (source && source.id === draftRef.current?.id && editTick === editVersion.current) {
      setReview({ kind, saved: source, tick: editTick })
    }
  }

  function loadReviewedDraft(workflow: Workflow, keepUndo = false) {
    setReview(undefined)
    if (review && review.saved === savedDraft.current && workflow.id === draftRef.current?.id
        && review.tick === editVersion.current && !recordingRef.current) {
      const previous = draftRef.current.steps
      loadDraft(workflow)
      if (keepUndo) setUndoStack([...undoStack.slice(-(MAX_HISTORY - 1)), previous])
      onClearRunStates?.()
      onNotify(keepUndo ? tr('已应用并保存草稿，可用 Ctrl+Z 撤销', 'Draft saved. Press Ctrl+Z to undo.')
        : tr('已加载保存的草稿', 'Saved draft loaded'), 'success')
    } else {
      onNotify(tr('编辑器已变更，保留了本地修改。', 'The editor changed. Local edits were kept.'), 'warn')
    }
    void onRefresh()
  }

  const createComponent = async () => {
    try {
      const compCount = workflows.filter((w) => w.category === '组件流程').length
      const created = await api.createWorkflow({
        name: `组件 ${compCount + 1}`,
        description: '可复用积木组件流程，可在任意主流程中通过「调用子流程」嵌套组合',
        category: '组件流程',
        tags: ['组件'],
        mode: 'steps',
        steps: [],
        script_code: '',
      })
      await onRefresh()
      onSelect(created.id)
      savedDraft.current = created
      setDraft(created)
      setVarsJsonText('{}')
      setDirty(false)
      setCodeDirty(false)
      setCodeSyncError(null)
      setSelectedStepId(null)
      setUndoStack([])
      setRedoStack([])
      if (viewMode === 'code' || viewMode === 'split') {
        await renderCodeForSteps([])
      } else {
        setCodeText('')
      }
      onNotify(`已创建组件流程「${created.name}」`, 'success')
      return created
    } catch (e: any) {
      onNotify(e.message, 'error')
      return null
    }
  }

  /** Drill down into a referenced sub-workflow component (auto-saves pending changes if dirty) */
  const handleOpenSubWorkflow = useCallback(
    async (subWorkflowId: string) => {
      const cur = draftRef.current
      if (!subWorkflowId || (cur && subWorkflowId === cur.id)) return
      if (cur && (dirty || codeDirty)) {
        const saved = await handleSave()
        if (!saved) return
      }
      if (cur) {
        setParentNavStack((prev) => [...prev.filter((p) => p.id !== cur.id), { id: cur.id, name: cur.name }])
      }
      onSelect(subWorkflowId)
    },
    [dirty, codeDirty, onSelect]
  )

  /** Create a fresh component sub-workflow and bind it directly to a `call_workflow` step */
  const handleCreateAndBindComponent = useCallback(
    async (stepId: string, suggestedName?: string) => {
      const cur = draftRef.current
      if (!cur) return
      try {
        const compCount = workflows.filter((w) => w.category === '组件流程').length
        const created = await api.createWorkflow({
          name: suggestedName?.trim() || `组件 ${compCount + 1}`,
          description: `从「${cur.name}」创建的可复用子流程组件`,
          category: '组件流程',
          tags: ['组件'],
          mode: 'steps',
          steps: [],
          script_code: '',
        })
        await onRefresh()
        const nextSteps = updateStepInTree(cur.steps, stepId, (s) => ({
          ...s,
          name: `调用组件：${created.name}`,
          params: { ...s.params, workflow_id: created.id },
        }))
        commitSteps(nextSteps, { immediateCode: true })
        onNotify(`已新建组件「${created.name}」并绑定到当前步骤，点击「进入」即可编排其内部步骤`, 'success')
      } catch (e: any) {
        onNotify(`创建组件失败: ${e.message}`, 'error')
      }
    },
    [workflows, onRefresh, commitSteps, onNotify]
  )

  /** Extract selected steps in Multi-Select mode into a reusable Component Sub-Workflow! */
  const handleExtractSelectedAsComponent = async () => {
    if (!draft || packIds.length === 0) return
    const common = findCommonSelectionList(draft.steps, new Set(packIds))
    if (!common) {
      onNotify('所选步骤跨层级，无法抽离为组件；请只选择同一层级的步骤', 'warn')
      return
    }
    const firstIdx = common.indices[0]
    const lastIdx = common.indices[common.indices.length - 1]
    const block = common.list.slice(firstIdx, lastIdx + 1)
    const before = common.list.slice(0, firstIdx)
    const after = common.list.slice(lastIdx + 1)

    const compCount = workflows.filter((w) => w.category === '组件流程').length
    const defaultName = `组件 ${compCount + 1} · ${block.find((s) => s.type !== 'wait')?.name.slice(0, 12) || '子流程'}`
    try {
      const created = await api.createWorkflow({
        name: defaultName,
        description: `从「${draft.name}」抽离的可复用组件（含 ${countAllSteps(block)} 步）`,
        category: '组件流程',
        tags: ['组件'],
        mode: 'steps',
        steps: block,
        script_code: '',
        settings: draft.settings,
      })
      const callStep = createNewStep('call_workflow')
      callStep.name = `调用组件：${created.name}`
      callStep.params = { workflow_id: created.id, variables: '{}' }
      const nextList = [...before, callStep, ...after]
      const nextSteps = common.parentId
        ? updateStepInTree(draft.steps, common.parentId, (s) => ({
            ...s,
            [common.branch as BranchKey]: nextList,
          }))
        : nextList
      commitSteps(nextSteps, { immediateCode: true })
      await onRefresh()
      setPackMode(false)
      setPackIds([])
      setSelectedStepId(callStep.id)
      onNotify(`已将 ${block.length} 个步骤抽离为可复用组件「${created.name}」并原地替换`, 'success')
    } catch (e: any) {
      onNotify(`抽离组件失败: ${e.message}`, 'error')
    }
  }

  const handleExportJson = () => {
    if (!draft) return
    const bundle = {
      schema: 'runfold.workflow',
      schema_version: 1,
      exported_at: new Date().toISOString(),
      app_version: APP_VERSION,
      workflow: {
        name: draft.name,
        description: draft.description,
        category: draft.category,
        tags: draft.tags,
        mode: draft.mode,
        steps: draft.steps,
        script_code: draft.script_code,
        variables: draft.variables,
        inputs: draft.inputs,
        outputs: draft.outputs,
        settings: draft.settings,
      },
    }
    const blob = new Blob([JSON.stringify(bundle, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `${draft.name.replace(/[^\w\u4e00-\u9fa5-]+/g, '_')}.autoforge.json`
    a.click()
    URL.revokeObjectURL(url)
  }

  const handleImportJson = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return
    try {
      const parsed = JSON.parse(await file.text())
      const created = await api.importWorkflowBundle(parsed)
      await onRefresh()
      onSelect(created.id)
      onNotify(`已导入「${created.name}」`, 'success')
    } catch (err: any) {
      onNotify(`导入失败: ${err.message}`, 'error')
    } finally {
      if (fileInputRef.current) fileInputRef.current.value = ''
    }
  }

  const toggleRecording = async (discard = false, insertAfterStepId: string | null = null) => {
    if (!draft || recBusy) return
    setRecBusy(true)
    try {
      if (!recording) {
        const saved = dirty || codeDirty ? await handleSave() : draft
        if (!saved) return
        preRecordIdsRef.current = new Set(collectAllStepIds(saved.steps || []))
        setPostRecordSummary(null)
        setPackMode(false)
        setPackIds([])
        const status = await api.recorderStart({
          ...recOpts,
          ignore_studio: true,
          show_pill: true,
          target_workflow_id: saved.id,
          insert_after_step_id: insertAfterStepId,
        })
        setShowInspector(false)
        setDiagOpen(false)
        setRecStatus(status)
      } else {
        const prevIds = preRecordIdsRef.current.size
          ? preRecordIdsRef.current
          : new Set(collectAllStepIds(draft.steps || []))
        const res = await api.recorderStop(discard)
        setRecStatus(null)
        preRecordIdsRef.current = new Set()
        if (discard) {
          onNotify('已放弃本次录制', 'info')
          return
        }
        if (res.workflow && res.workflow.id !== draft.id) {
          await onRefresh()
          onSelect(res.workflow.id)
          return
        }
        if (res.workflow) {
          const allNewIds = collectAllStepIds(res.workflow.steps || []).filter((id) => !prevIds.has(id))
          savedDraft.current = res.workflow
          setDraft(res.workflow)
          setDirty(false)
          setCodeDirty(false)
          setCodeSyncError(null)
          if (allNewIds.length > 0) {
            setPostRecordSummary({ count: allNewIds.length, stepIds: new Set(allNewIds) })
            setSelectedStepId(allNewIds[allNewIds.length - 1])
            setFlowScrollTick((t) => t + 1)
          } else if (res.workflow.steps?.length) {
            setSelectedStepId(res.workflow.steps[res.workflow.steps.length - 1].id)
          }
          if (viewMode === 'code' || viewMode === 'split') {
            await renderCodeForSteps(res.workflow.steps || [])
          } else {
            setCodeText(res.workflow.script_code || '')
          }
          await onRefresh()
        } else if (res.steps?.length) {
          recordingRef.current = false
          const nextSteps = [...draft.steps, ...res.steps]
          commitSteps(nextSteps, { immediateCode: true })
          setPostRecordSummary({ count: res.steps.length, stepIds: new Set(res.steps.map((s) => s.id)) })
        }
        if (res.step_count > 0) {
          onNotify(`录制完成，已自动生成并保存 ${res.step_count} 个步骤`, 'success')
        } else {
          onNotify('本次未捕获到桌面点击或按键操作', 'warn')
        }
      }
    } catch (e: any) {
      onNotify(e.message, 'error')
    } finally {
      setRecBusy(false)
    }
  }

  /** Batch wrap selected steps into a Loop List / Generic Loop / IF Condition container (works inside any nesting level) */
  const handlePackSelectedIntoContainer = (containerType: 'loop_list' | 'loop' | 'condition_if' | 'random_choice' | 'step_group') => {
    if (!draft || packIds.length === 0) return
    // 支持嵌套层级：只要所选步骤同属一个父级/分支即可在原地打包
    const common = findCommonSelectionList(draft.steps, new Set(packIds))
    if (!common) {
      onNotify('所选步骤跨层级，无法打包；请只选择同一层级的步骤', 'warn')
      return
    }
    const firstIdx = common.indices[0]
    const lastIdx = common.indices[common.indices.length - 1]
    const block = common.list.slice(firstIdx, lastIdx + 1)
    if (block.some(s => !packIdSet.has(s.id) && (s.type !== 'wait' || containerType === 'random_choice'))) {
      onNotify('请选择同一分支内连续的步骤，避免带入未选中的操作', 'warn')
      return
    }
    const carriedWaits = block.filter((s) => s.type === 'wait').length
    const opCount = block.filter((s) => s.type !== 'wait').length

    const container = createNewStep(containerType)
    if (containerType === 'random_choice') {
      container.name = '随机入口'
    } else if (containerType === 'step_group') {
      container.name = '步骤组'
    } else if (containerType === 'loop_list') {
      container.name = `遍历列表卡片（含 ${opCount} 个操作${carriedWaits ? ` · ${carriedWaits} 个等待` : ''}）`
    } else if (containerType === 'loop') {
      container.name = `循环执行（含 ${opCount} 个操作）`
    } else {
      container.name = `条件分支（含 ${opCount} 个操作）`
    }
    container.children = block
    const nextList = [...common.list.slice(0, firstIdx), container, ...common.list.slice(lastIdx + 1)]
    const nextSteps = common.parentId
      ? updateStepInTree(draft.steps, common.parentId, (s) => ({
          ...s,
          [common.branch as BranchKey]: nextList,
        }))
      : nextList
    commitSteps(nextSteps, { immediateCode: true })
    setPackMode(false)
    setPackIds([])
    setSelectedStepId(container.id)
    setShowInspector(true)
    onNotify(`已打包 ${block.length} 个步骤进「${container.name}」`, 'success')
  }

  const handleBatchToggleEnabled = () => {
    if (!draft || packIds.length === 0) return
    const idSet = new Set(packIds)
    let shouldEnable = false
    mapStepsInTree(draft.steps, (s) => {
      if (idSet.has(s.id) && !s.enabled) shouldEnable = true
      return s
    })
    const nextSteps = mapStepsInTree(draft.steps, (s) =>
      idSet.has(s.id) ? { ...s, enabled: shouldEnable } : s
    )
    commitSteps(nextSteps, { immediateCode: true })
    onNotify(`已批量${shouldEnable ? '启用' : '禁用'} ${packIds.length} 个步骤`, 'info')
  }

  const handleBatchDelete = () => {
    if (!draft || packIds.length === 0) return
    const idSet = new Set(packIds)
    const nextSteps = deleteManyStepsInTree(draft.steps, idSet)
    commitSteps(nextSteps, { immediateCode: true })
    if (selectedStepId && idSet.has(selectedStepId)) setSelectedStepId(null)
    setPackMode(false)
    setPackIds([])
    onNotify(`已删除 ${idSet.size} 个选中步骤`, 'info')
  }

  // Draggable split pane divider handler
  const startSplitResize = (e: React.MouseEvent) => {
    e.preventDefault()
    const container = splitContainerRef.current
    if (!container) return
    const rect = container.getBoundingClientRect()
    const onMove = (ev: MouseEvent) => {
      const pct = ((ev.clientX - rect.left) / rect.width) * 100
      setSplitRatio(Math.min(72, Math.max(28, pct)))
    }
    const onUp = () => {
      window.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp)
      document.body.style.cursor = ''
      document.body.style.userSelect = ''
    }
    document.body.style.cursor = 'col-resize'
    document.body.style.userSelect = 'none'
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
  }

  // Unified StepFlowCanvas callbacks
  const flowCallbacks = useMemo(
    () => ({
      onSelectStep: (stepId: string) => {
        setSelectedStepId(stepId)
        if (viewModeRef.current === 'steps') {
          setShowInspector(true)
        } else {
          setCodeFocusTick((t) => t + 1)
        }
      },
      onHoverStep: (stepId: string | null) => {
        if (viewModeRef.current === 'split') {
          setHoveredFlowStepId(stepId)
        }
      },
      onOpenCodeForStep: handleOpenCodeForStep,
      onOpenSubWorkflow: handleOpenSubWorkflow,
      onToggleBreakpoint: (stepId: string) => {
        const cur = draftRef.current
        if (!cur) return
        const nextSteps = updateStepInTree(cur.steps, stepId, (s) => ({ ...s, breakpoint: !s.breakpoint }))
        commitSteps(nextSteps, { immediateCode: true })
      },
      onToggleEnabled: (stepId: string) => {
        const cur = draftRef.current
        if (!cur) return
        const nextSteps = updateStepInTree(cur.steps, stepId, (s) => ({ ...s, enabled: !s.enabled }))
        commitSteps(nextSteps, { immediateCode: true })
      },
      onDuplicateStep: (stepId: string) => {
        const cur = draftRef.current
        if (!cur) return
        const res = duplicateStepInTree(cur.steps, stepId)
        if (!res) return
        commitSteps(res.steps, { immediateCode: true })
        setSelectedStepId(res.newId)
      },
      onDeleteStep: (stepId: string) => {
        const cur = draftRef.current
        if (!cur) return
        const nextSteps = deleteStepInTree(cur.steps, stepId)
        commitSteps(nextSteps, { immediateCode: true })
        setSelectedStepId((prev) => (prev === stepId ? null : prev))
      },
      onMoveStep: (stepId: string, dir: -1 | 1) => {
        const cur = draftRef.current
        if (!cur) return
        const nextSteps = moveStepRelative(cur.steps, stepId, dir)
        commitSteps(nextSteps, { immediateCode: true })
      },
      onRenameStep: (stepId: string, newName: string) => {
        const cur = draftRef.current
        if (!cur) return
        const nextSteps = updateStepInTree(cur.steps, stepId, (s) => ({ ...s, name: newName }))
        commitSteps(nextSteps)
      },
      onToggleSmartWait: (stepId: string) => {
        const cur = draftRef.current
        if (!cur) return
        const nextSteps = updateStepInTree(cur.steps, stepId, (s) => {
          if (s.type !== 'wait') return s
          const nextSmart = !s.params?.smart_wait
          const raw = Number(s.params?.ms ?? 1000)
          return {
            ...s,
            params: {
              ...s.params,
              smart_wait: nextSmart,
              ...(nextSmart
                ? {
                    min_ms: s.params?.min_ms || 240,
                    idle_cap_ms: s.params?.idle_cap_ms || 1400,
                    max_wait_ms: Math.max(raw, Number(s.params?.max_wait_ms || 10000)),
                  }
                : { min_ms: '', max_ms: '' }),
            },
          }
        })
        commitSteps(nextSteps, { immediateCode: true })
      },
      onInsertAt: (parentId: string | null, branch: BranchKey | null, actionType: string, index?: number) => {
        const cur = draftRef.current
        if (!cur) return
        const ns = createNewStep(actionType)
        const nextSteps = insertStepAtLocation(cur.steps, parentId, branch, ns, index)
        commitSteps(nextSteps, { immediateCode: true })
        setSelectedStepId(ns.id)
        if (viewModeRef.current === 'steps') {
          setShowInspector(true)
        } else {
          setTimeout(() => setCodeFocusTick((t) => t + 1), 220)
        }
      },
      onTogglePackId: (stepId: string) => {
        setPackIds((prev) => (prev.includes(stepId) ? prev.filter((x) => x !== stepId) : [...prev, stepId]))
      },
      onAddPackId: (stepId: string) => {
        setPackIds((prev) => (prev.includes(stepId) ? prev : [...prev, stepId]))
      },
      onSetPackIds: (ids: string[]) => setPackIds(ids),
      onDropStep: (draggedId: string, targetParentId: string | null, targetBranch: BranchKey | null, targetIndex: number) => {
        const cur = draftRef.current
        if (!cur) return
        const nextSteps = moveStepToLocation(cur.steps, draggedId, targetParentId, targetBranch, targetIndex)
        if (nextSteps !== cur.steps) {
          commitSteps(nextSteps, { immediateCode: true })
        }
      },
      onDropSteps: (draggedIds: string[], targetParentId: string | null, targetBranch: BranchKey | null, targetIndex: number) => {
        const cur = draftRef.current
        if (!cur || draggedIds.length === 0) return
        if (draggedIds.length === 1) {
          const nextSteps = moveStepToLocation(cur.steps, draggedIds[0], targetParentId, targetBranch, targetIndex)
          if (nextSteps !== cur.steps) commitSteps(nextSteps, { immediateCode: true })
          return
        }
        const nextSteps = moveStepsToLocation(cur.steps, draggedIds, targetParentId, targetBranch, targetIndex)
        if (nextSteps !== cur.steps) commitSteps(nextSteps, { immediateCode: true })
      },
    }),
    [commitSteps, handleOpenCodeForStep, handleOpenSubWorkflow]
  )

  const selectedStep = draft && selectedStepId ? findStepInTree(draft.steps, selectedStepId) : null
  const isCurrentWfRunning = !!(activeRun && draft && activeRun.workflow_id === draft.id)
  const activeRunningStepId = isCurrentWfRunning ? activeRun?.current_step_id || null : null
  /** Drag the left sidebar or the right inspector edge to resize */
  const startPanelResize = (side: 'left' | 'right') => (e: React.MouseEvent) => {
    e.preventDefault()
    const startX = e.clientX
    const startW = side === 'left' ? leftWidth : inspectorWidth
    const [min, max] = side === 'left' ? [180, 420] : [300, 640]
    const onMove = (ev: MouseEvent) => {
      const delta = side === 'left' ? ev.clientX - startX : startX - ev.clientX
      const next = Math.min(max, Math.max(min, startW + delta))
      if (side === 'left') setLeftWidth(next)
      else setInspectorWidth(next)
    }
    const onUp = () => {
      window.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp)
    }
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
  }

  const totalStepCount = useMemo(() => draft ? countAllSteps(draft.steps) : 0, [draft?.steps])
  const inspectWaits = !!(menu || postRecordSummary)
  const waitPlans = useMemo(() => inspectWaits && draft ? [
    { label: tr('合并固定等待', 'Merge fixed waits'), hint: tr('合入下一动作，保留总时长', 'Keep total delay before the next action'),
      ...optimizeWaitSteps(draft.steps, draft.settings.default_delay_ms, 'merge') },
    { label: tr('改用智能等待', 'Use smart waits'), hint: tr('将至少 800 ms 的停顿改为就绪后继续', 'Optimize pauses of at least 800 ms'),
      ...optimizeWaitSteps(draft.steps, draft.settings.default_delay_ms, 'smart') },
  ] : [], [inspectWaits, draft?.steps, draft?.settings.default_delay_ms, tr])
  const canOptimize = !isCurrentWfRunning && !codeDirty && !codeSyncing && !codeSyncError && waitPlans.some(plan => plan.count)
  const firstStep = totalStepCount === 0 && viewMode !== 'code'
  const recordButton = draft && !isCurrentWfRunning && (
    <RecordButton first={totalStepCount === 0} selected={selectedStep} busy={recBusy || saving}
      recOpts={recOpts} setRecOpts={setRecOpts}
      start={after => toggleRecording(false, after)}
      replay={() => launchRun({
        stop_after_step_id: selectedStep?.id || draft.steps[draft.steps.length - 1]?.id,
        then_record: true,
      })}/>
  )

  // Shared Diagnostics Bottom Drawer (works identically across Steps, Split, and Code!)
  const diagnosticsDrawer = diagOpen && diag && (
    <div className="border-t border-[color:var(--rf-edge)] bg-white max-h-48 flex flex-col shrink-0 z-20">
      <div className="px-4 py-2 border-b border-[#f0f1f4] flex items-center justify-between gap-2 text-xs bg-[#fafbfd]">
        <div className="flex items-center gap-2 min-w-0">
          <span className="font-semibold text-[#18181b]">运行前静态体检</span>
          <Badge variant="blue" className="font-mono">
            {diag.lane_label}
          </Badge>
          <span className="font-mono text-[11px] text-[#64748b]">
            健康分 {diag.score} · {diag.summary.errors} 错 / {diag.summary.warnings} 警
          </span>
        </div>
        <button onClick={() => setDiagOpen(false)} className="p-1 rounded-lg hover:bg-[#f4f5f8] text-[#71717a]">
          <X className="w-3.5 h-3.5" />
        </button>
      </div>
      <div className="flex-1 overflow-y-auto p-2.5 space-y-1.5">
        {diag.issues.length === 0 ? (
          <div className="py-3 text-center text-xs text-[#16a34a] flex items-center justify-center gap-1.5">
            <CheckCircle2 className="w-4 h-4" /> 未发现配置或语法问题，可放心运行
          </div>
        ) : (
          diag.issues.map((iss, idx) => (
            <div
              key={idx}
              onClick={() => {
                if (iss.step_id) {
                  setSelectedStepId(iss.step_id)
                  setShowInspector(true)
                  setFlowScrollTick((t) => t + 1)
                  setCodeFocusTick((t) => t + 1)
                }
              }}
              className={cn(
                'px-3 py-2 rounded-xl border text-xs flex items-start gap-2.5 transition',
                iss.step_id && 'cursor-pointer hover:shadow-xs',
                iss.severity === 'error'
                  ? 'bg-[#fef2f2] border-[#fecaca] text-[#991b1b]'
                  : iss.severity === 'warning'
                  ? 'bg-[#fffbeb] border-[#fde68a] text-[#92400e]'
                  : 'bg-[#eff6ff] border-[#bfdbfe] text-[#1e40af]'
              )}
            >
              {iss.severity === 'error' ? (
                <XCircle className="w-3.5 h-3.5 text-[#dc2626] mt-0.5 shrink-0" />
              ) : iss.severity === 'warning' ? (
                <AlertTriangle className="w-3.5 h-3.5 text-[#d97706] mt-0.5 shrink-0" />
              ) : (
                <Info className="w-3.5 h-3.5 text-[#2563eb] mt-0.5 shrink-0" />
              )}
              <div className="min-w-0 flex-1">
                <div className="font-medium">
                  {iss.step_name ? `[${iss.step_name}] ` : ''}
                  {iss.message}
                </div>
                {iss.suggestion && <div className="text-[11px] opacity-80 mt-0.5">{iss.suggestion}</div>}
              </div>
              <ChevronRight className="w-3.5 h-3.5 opacity-40 shrink-0 mt-0.5" />
            </div>
          ))
        )}
      </div>
    </div>
  )

  return (
    <div className="h-full flex min-h-0 bg-[var(--rf-canvas)]">
      <input ref={fileInputRef} type="file" accept=".json" className="hidden" onChange={handleImportJson} />
      <WorkflowSidebar
        workflows={workflows} activeId={draft?.id} visible={showLeftList && !recording} width={leftWidth}
        onResize={startPanelResize('left')} onImport={() => fileInputRef.current?.click()}
        onCreate={openCreation} onSelect={onSelect}
        onNavigate={id => { setParentNavStack([]); onSelect(id) }} onDeleted={() => setDraft(null)}
        onRefresh={onRefresh} onNotify={onNotify}
      />

      {/* Main Editor Workspace */}
      {recStatus && draft ? (
        <RecordingSession status={recStatus} busy={recBusy}
          name={workflows.find(w => w.id === recStatus.target_workflow_id)?.name ?? draft.name}
          after={recStatus.insert_after_step_id ? findStepInTree(draft.steps, recStatus.insert_after_step_id)?.name : undefined}
          finish={discard => toggleRecording(discard)} onError={message => onNotify(message, 'error')}/>
      ) : !draft ? (
        <div className="flex-1 flex flex-col items-center justify-center text-[#64748b] gap-3 p-6 af-flow-canvas-bg">
          <Layers className="w-10 h-10 text-[#cbd5e1]" />
          <div className="text-sm font-medium text-[#18181b]">{tr('选择一个流程，或立即新建开始录制', 'Choose a workflow or create one to record')}</div>
          <Button variant="brand" onClick={() => openCreation()}>
            <Plus className="w-4 h-4" /> {tr('新建自动化流程', 'Create workflow')}
          </Button>
          <Button variant="outline" onClick={onInspect}><ScanEye size={14}/>{tr("拾取工具","Inspector")}</Button>
          <Button className="lg:hidden" variant="outline" onClick={() => fileInputRef.current?.click()}>{tr('导入流程', 'Import')}</Button>
        </div>
      ) : (
        <div className="flex-1 flex flex-col min-w-0 min-h-0">
          <div role="region" aria-label={tr('流程工具栏', 'Workflow toolbar')}
            className="px-2 sm:px-3 py-2 bg-white border-b border-slate-200 flex items-center justify-between gap-1.5 sm:gap-3">
            <div className="flex items-center gap-1.5 min-w-0 flex-1">
              {!showLeftList && (
                <Button variant="ghost" size="iconSm" className="hidden lg:inline-flex shrink-0"
                  aria-label={tr('展开流程列表', 'Show workflows')} title={tr('展开流程列表', 'Show workflows')}
                  onClick={() => setShowLeftList(true)}>
                  <PanelLeft size={16}/>
                </Button>
              )}

              <div className="lg:hidden min-w-0 flex-1 sm:max-w-48">
                <SimpleSelect
                  className="h-7 text-xs font-medium"
                  value={draft.id}
                  onValueChange={onSelect}
                  options={workflows.map((w) => ({ value: w.id, label: w.name }))}
                />
              </div>

              {parentNavStack.length > 0 && (
                <button
                  type="button"
                  onClick={async () => {
                    if (dirty || codeDirty) {
                      const saved = await handleSave()
                      if (!saved) return
                    }
                    const prev = parentNavStack[parentNavStack.length - 1]
                    setParentNavStack((s) => s.slice(0, -1))
                    onSelect(prev.id)
                  }}
                  className="inline-flex items-center gap-1 h-7 px-2 rounded-lg bg-[var(--rf-tint)] hover:bg-[#dfebff] border border-[#cbdcff] text-[11px] font-medium text-[color:var(--rf-hover)] shrink-0 transition"
                  title={`返回上级流程「${parentNavStack[parentNavStack.length - 1].name}」`}
                >
                  <ArrowLeft className="w-3 h-3" />
                  <span className="hidden md:block max-w-[100px] truncate">{parentNavStack[parentNavStack.length - 1].name}</span>
                </button>
              )}

              <input
                aria-label={tr('流程名称', 'Workflow name')}
                className="hidden lg:block bg-transparent text-[14px] font-semibold text-[#18181b] focus:outline-none hover:bg-slate-50 focus:bg-[#f4f5f8] rounded-lg px-2 py-1 min-w-0 flex-1 max-w-sm transition"
                title={draft.name}
                value={draft.name}
                onChange={(e) => patchDraft({ name: e.target.value })}
              />

              {viewMode !== 'steps' && (
                <Button size="xs" variant="tonalBlue" onClick={() => handleSwitchView('steps')}
                  className="max-sm:px-1.5" aria-label={tr('返回步骤流', 'Back to steps')} title={tr('返回步骤流', 'Back to steps')}>
                  <Layers size={14}/><span className="hidden sm:inline">{tr('返回步骤流', 'Back to steps')}</span>
                </Button>
              )}

              {conflictId === draft.id && <div className="tools text-xs" role="alert">
                <strong className="text-amber-700">{tr('草稿冲突，自动保存已暂停', 'Draft changed. Autosave paused.')}</strong>
                <button disabled={saving} onClick={() => void handleSave({ copy: true })}>{tr('另存副本', 'Save a copy')}</button>
                <button disabled={saving} onClick={async () => {
                  if (!confirm(tr('放弃本窗口未保存的修改并加载最新草稿？', 'Discard unsaved changes and reload the latest draft?'))) return
                  try {
                    const fresh = await api.getWorkflow(draft.id)
                    if (draftRef.current?.id === draft.id && editVersion.current === editTick) loadDraft(fresh)
                  } catch (e) {
                    onNotify(String(e), 'error')
                  }
                }}>{tr('重新加载草稿', 'Reload draft')}</button>
              </div>}
              {(saving || dirty || codeDirty || autoSavedAt) && (
                <span role="status" className="hidden sm:inline-flex shrink-0 text-xs items-center gap-1 text-slate-500"
                  title={autoSavedAt && !dirty && !codeDirty ? tr(`已保存 ${autoSavedAt}`, `Saved ${autoSavedAt}`) : undefined}>
                  {saving ? <Loader2 size={13} className="animate-spin" /> : dirty || codeDirty
                    ? tr('未保存', 'Unsaved') : <><Check size={13}/>{tr('已保存', 'Saved')}</>}
                </span>
              )}

              {wfMetrics && wfMetrics.sample_count > 0 && (
                <button
                  type="button"
                  onClick={() => void showMetrics()}
                  aria-label={tr('量化体检与优化', 'Workflow metrics & optimization')}
                  className="hidden xl:inline-flex shrink-0 items-center gap-1 px-2 py-0.5 rounded-full bg-slate-100 hover:bg-blue-50 hover:text-blue-700 text-[11px] font-medium text-slate-600 transition"
                  title={tr(
                    `步骤执行 ${wfMetrics.sample_count} 次 · P95 ${wfMetrics.p95_step_ms ?? '—'} ms · ${wfMetrics.total_ai_tokens ?? '—'} Token · 缓存命中 ${wfMetrics.total_cache_hits} 次`,
                    `${wfMetrics.sample_count} step executions · P95 ${wfMetrics.p95_step_ms ?? '—'} ms · ${wfMetrics.total_ai_tokens ?? '—'} tokens · ${wfMetrics.total_cache_hits} cache hits`
                  )}
                >
                  {Math.round(wfMetrics.overall_success_rate)}% · {(wfMetrics.avg_step_ms / 1000).toFixed(1)}s
                </button>
              )}
            </div>
            <div className="flex items-center gap-1 sm:gap-2 shrink-0">
              {!isCurrentWfRunning && (
                <WorkflowAssistant
                  key={draft.id}
                  workflowId={draft.id}
                  workflowName={draft.name}
                  scriptCode={draft.script_code}
                  target={selectedStep?.name}
                  side="bottom"
                  align="end"
                  launcher={{
                    anchor: moreButtonRef, open: menu === 'assistant',
                    setOpen: open => setMenu(open ? 'assistant' : null),
                  }}
                  editor={{
                    steps: draft.steps,
                    selectedId: selectedStep?.id ?? null,
                    apply(change) {
                      if (change.base !== draftRef.current?.steps) throw new Error('流程已更新，请重新发送指令')
                      if (change.history || change.steps !== change.base) {
                        if (codeDirty || codeSyncing || codeSyncError) throw new Error('请先完成代码同步')
                        if (isCurrentWfRunning) throw new Error('运行结束后可应用修改')
                        if (change.history === 'undo') {
                          if (!undoStack.length) throw new Error('暂无可撤销的操作')
                          handleUndo()
                          return
                        }
                        if (change.history === 'redo') {
                          if (!redoStack.length) throw new Error('暂无可重做的操作')
                          handleRedo()
                          return
                        }
                        commitSteps(change.steps, { immediateCode: true })
                      }
                      if (change.folds.size) setCollapsedIds(prev => {
                        const next = new Set(prev)
                        change.folds.forEach((fold, id) => { if (fold) next.add(id); else next.delete(id) })
                        return next
                      })
                      if (change.focus) {
                        setSelectedStepId(change.focus)
                        setFlowScrollTick(t => t + 1)
                        if (viewMode === 'split') setCodeFocusTick(t => t + 1)
                        if (change.inspect && viewMode === 'steps') setShowInspector(true)
                      } else if (selectedStepId && !findStepInTree(change.steps, selectedStepId)) {
                        setSelectedStepId(null)
                      }
                    },
                  }}
                  onRefreshWorkflows={onRefresh}
                  onOpenWorkflow={onSelect}
                  onReplaceAll={async (plan, res) => {
                    if (codeDirty || codeSyncError) throw new Error('请先同步代码修改')
                    commitSteps(plan.steps, { immediateCode: true })
                    const wfMeta = res?.workflow
                    if (wfMeta) {
                      const metaPatch: Partial<Workflow> = {}
                      if (wfMeta.variables && Object.keys(wfMeta.variables).length > 0) {
                        const mergedVars = { ...(draftRef.current?.variables || {}), ...wfMeta.variables }
                        metaPatch.variables = mergedVars
                        setVarsJsonText(JSON.stringify(mergedVars, null, 2))
                      }
                      if (wfMeta.inputs) metaPatch.inputs = wfMeta.inputs
                      if (wfMeta.outputs) metaPatch.outputs = wfMeta.outputs
                      if (wfMeta.settings && draftRef.current) {
                        metaPatch.settings = { ...draftRef.current.settings, ...wfMeta.settings }
                      }
                      if (Object.keys(metaPatch).length > 0) patchDraft(metaPatch)
                    }
                    const planned = res?.artifacts?.planned_schedules || []
                    if (planned.length > 0 && draftRef.current?.id) {
                      for (const sch of planned) {
                        await api.createSchedule({
                          workflow_id: draftRef.current.id,
                          name: sch.name,
                          trigger_type: sch.trigger_type,
                          cron_expr: sch.cron_expr || undefined,
                          interval_seconds: sch.interval_seconds || undefined,
                          run_at: sch.run_at || undefined,
                          enabled: !!sch.enabled,
                          ...(sch.variables ? { variables: sch.variables } : {}),
                          ...(sch.prevent_overlap !== undefined ? { prevent_overlap: sch.prevent_overlap } : {}),
                          ...(sch.max_retries !== undefined ? { max_retries: sch.max_retries } : {}),
                          ...(sch.timezone ? { timezone: sch.timezone } : {}),
                          ...(sch.catch_up_missed !== undefined ? { catch_up_missed: sch.catch_up_missed } : {}),
                        })
                      }
                    }
                    if (plan.steps[0]) setSelectedStepId(plan.steps[0].id)
                    setFlowScrollTick(t => t + 1)
                    onNotify(
                      planned.length > 0 ? `已更新当前流程并创建 ${planned.length} 条定时任务，可用 Ctrl+Z 撤销步骤` : '已更新当前流程，可用 Ctrl+Z 撤销',
                      'success',
                    )
                  }}
                  onCreateNew={async (res) => {
                    if (!res.workflow) return
                    const created = await api.createWorkflow({
                      name: res.workflow.name.trim(),
                      description: res.workflow.description || '',
                      steps: res.workflow.steps,
                      script_code: res.workflow.script_code,
                      mode: 'steps',
                      ...(res.workflow.variables ? { variables: res.workflow.variables } : {}),
                      ...(res.workflow.inputs ? { inputs: res.workflow.inputs } : {}),
                      ...(res.workflow.outputs ? { outputs: res.workflow.outputs } : {}),
                      ...(res.workflow.settings ? { settings: res.workflow.settings as Workflow['settings'] } : {}),
                    })
                    for (const sch of res.artifacts.planned_schedules || []) {
                      await api.createSchedule({
                        workflow_id: created.id,
                        name: sch.name,
                        trigger_type: sch.trigger_type,
                        cron_expr: sch.cron_expr || undefined,
                        interval_seconds: sch.interval_seconds || undefined,
                        run_at: sch.run_at || undefined,
                        enabled: !!sch.enabled,
                        ...(sch.variables ? { variables: sch.variables } : {}),
                        ...(sch.prevent_overlap !== undefined ? { prevent_overlap: sch.prevent_overlap } : {}),
                        ...(sch.max_retries !== undefined ? { max_retries: sch.max_retries } : {}),
                        ...(sch.timezone ? { timezone: sch.timezone } : {}),
                        ...(sch.catch_up_missed !== undefined ? { catch_up_missed: sch.catch_up_missed } : {}),
                      })
                    }
                    await onRefresh()
                    onSelect(created.id)
                    onNotify(`已创建新流程「${created.name}」`, 'success')
                  }}
                  onApply={async (plan, replace, res) => {
                    if (codeDirty || codeSyncError) throw new Error('请先同步代码修改')
                    const next = applyDraft(draft.steps, plan.steps, selectedStep?.id ?? null, replace)
                    commitSteps(next, { immediateCode: true })
                    const wfMeta = res?.workflow
                    if (wfMeta?.variables && Object.keys(wfMeta.variables).length > 0) {
                      const mergedVars = { ...(draftRef.current?.variables || {}), ...wfMeta.variables }
                      patchDraft({ variables: mergedVars })
                      setVarsJsonText(JSON.stringify(mergedVars, null, 2))
                    }
                    const planned = res?.artifacts?.planned_schedules || []
                    if (planned.length > 0 && draftRef.current?.id) {
                      for (const sch of planned) {
                        await api.createSchedule({
                          workflow_id: draftRef.current.id,
                          name: sch.name,
                          trigger_type: sch.trigger_type,
                          cron_expr: sch.cron_expr || undefined,
                          interval_seconds: sch.interval_seconds || undefined,
                          run_at: sch.run_at || undefined,
                          enabled: !!sch.enabled,
                          ...(sch.variables ? { variables: sch.variables } : {}),
                          ...(sch.prevent_overlap !== undefined ? { prevent_overlap: sch.prevent_overlap } : {}),
                          ...(sch.max_retries !== undefined ? { max_retries: sch.max_retries } : {}),
                          ...(sch.timezone ? { timezone: sch.timezone } : {}),
                          ...(sch.catch_up_missed !== undefined ? { catch_up_missed: sch.catch_up_missed } : {}),
                        })
                      }
                    }
                    setSelectedStepId(plan.steps[0].id)
                    setFlowScrollTick(t => t + 1)
                    onNotify('已应用草稿，可用 Ctrl+Z 撤销', 'success')
                  }}
                />
              )}
              {!firstStep && recordButton}
              {!isCurrentWfRunning && (totalStepCount > 0 || codeDirty) && (
                <RunButton run={() => launchRun({})} debug={() => launchRun({ debug_mode: true, pause_on_error: true })}
                  diagnose={runDiagnosis} diagnosing={diagBusy}
                  issues={diag ? diag.summary.errors + diag.summary.warnings : 0}/>
              )}
              <WorkflowMenu buttonRef={moreButtonRef} viewMode={viewMode} changeView={handleSwitchView}
                open={menu === 'more' || menu === 'waits'}
                setOpen={open => setMenu(open ? 'more' : null)}
                groups={[
                  [
                    { label: tr('流程设置', 'Workflow settings'), icon: Settings2, action: () => setShowSettings(true) },
                    showLeftList && { label: tr('隐藏流程列表', 'Hide workflows'), icon: PanelLeft, action: () => setShowLeftList(false), className: 'hidden lg:flex' },
                    !isCurrentWfRunning && { label: tr('AI 编排', 'AI assistant'), icon: Sparkles, action: () => setMenu('assistant') },
                    { label: tr('拾取工具', 'Inspector'), icon: ScanEye, action: onInspect },
                    canOptimize && { label: tr('精简等待', 'Optimize waits'), icon: Zap, action: () => setMenu('waits') },
                  ],
                  [
                    { label: tr('保存', 'Save'), icon: Save, action: () => handleSave(), disabled: saving, hint: 'Ctrl+S' },
                    { label: tr('发布与版本', 'Publish & versions'), icon: History, action: () => openReview('versions'), disabled: saving || codeSyncing || optBusy },
                    { label: tr('新建流程', 'New workflow'), icon: Plus, action: () => openCreation(), className: showLeftList ? 'lg:hidden' : '' },
                    { label: tr('新建组件', 'New component'), icon: Layers, action: createComponent },
                    { label: tr('导入流程', 'Import'), icon: Upload, action: () => fileInputRef.current?.click(), className: showLeftList ? 'lg:hidden' : '' },
                    { label: tr('导出流程 JSON', 'Export JSON'), icon: Download, action: handleExportJson },
                  ],
                ]}>
                {menu === 'waits' && <>
                  <Button variant="ghost" size="xs" onClick={() => setMenu('more')}>
                    <ArrowLeft size={13}/>{tr('精简等待', 'Optimize waits')}
                  </Button>
                  {waitPlans.map(plan => (
                    <button key={plan.label} type="button" disabled={!plan.count}
                      className="block text-left w-full rounded-lg px-3 py-2 hover:bg-blue-50 disabled:opacity-50 disabled:hover:bg-transparent"
                      onClick={() => {
                        commitSteps(plan.steps, { immediateCode: true })
                        if (selectedStepId) setSelectedStepId(plan.focus.get(selectedStepId) ?? selectedStepId)
                        setMenu(null)
                        onNotify(tr(`已更新 ${plan.count} 处等待，可撤销`, `Updated ${plan.count} waits. Undo is available.`), 'success')
                      }}>
                      <span className="flex justify-between text-xs font-semibold">{plan.label}<span>{plan.count}</span></span>
                      <span className="text-[11px] text-slate-500">{plan.hint}</span>
                    </button>
                  ))}
                  <p className="border-t px-3 pt-2 pb-1 text-[11px] text-slate-500">
                    {tr('包含循环和分支。跳过禁用、断点、注释和随机等待。', 'Includes loops and branches. Skips disabled steps, breakpoints, comments and random delays.')}
                  </p>
                </>}
              </WorkflowMenu>
            </div>
          </div>

          {isCurrentWfRunning && activeRun ? (
            <RunToolbar key={activeRun.run_id} run={activeRun} openApprovals={onOpenApprovals}
              onOpenLogs={onOpenLogs} logsCount={logsCount}
              dirty={dirty || codeDirty} save={handleSave} notify={onNotify}
              follow={followRun} setFollow={setFollowRun}
              locate={id => {
                const path = findStepBreadcrumb(draft.steps, id)
                if (viewMode !== 'steps' || window.innerWidth < 1280) setShowInspector(false)
                if (path) setCollapsedIds(prev => revealStepPath(prev, path))
                setSelectedStepId(id)
                setFlowScrollTick(t => t + 1)
                setCodeFocusTick(t => t + 1)
              }}
            />
          ) : null}

          <div className="flex-1 flex min-h-0 relative">
            <div ref={splitContainerRef} className="flex-1 flex flex-col min-w-0 min-h-0 relative">
              <div className="flex-1 flex min-w-0 min-h-0">
                {/* Step Flow Canvas (visible in 'steps' and 'split') */}
                {(viewMode === 'steps' || viewMode === 'split') && (
                  <div
                    className="flex flex-col min-w-0 min-h-0"
                    style={viewMode === 'split' ? { width: `${splitRatio}%` } : { flex: 1 }}
                  >
                    <StepFlowCanvas
                      collapsedIds={collapsedIds}
                      setCollapsedIds={setCollapsedIds}
                      key={draft.id}
                      workflow={draft}
                      allWorkflows={workflows}
                      selectedStepId={selectedStepId}
                      hoveredCodeStepId={viewMode === 'split' ? hoveredCodeStepId : null}
                      activeRunningStepId={activeRunningStepId} followRun={followRun}
                      scrollToStepTick={flowScrollTick}
                      stepStates={stepStates}
                      diagnostics={diag?.issues || []}
                      packMode={packMode}
                      packIds={packIdSet}
                      packActions={{
                        count: packIds.length,
                        onSelectAll: () => setPackIds(collectAllStepIds(draft.steps)),
                        onClear: () => setPackIds([]),
                        onExtractComponent: handleExtractSelectedAsComponent,
                        onPack: handlePackSelectedIntoContainer,
                        onToggleEnabled: handleBatchToggleEnabled,
                        onDelete: handleBatchDelete,
                        onExit: () => { setPackMode(false); setPackIds([]) },
                      }}
                      onTogglePackMode={() => {
                        setPackMode(true)
                        setPackIds([])
                        setShowInspector(false)
                      }}
                      recordButton={firstStep ? recordButton : null}
                      newlyRecordedIds={postRecordSummary?.stepIds}
                      totalStepCount={totalStepCount}
                      hasRunStates={!isCurrentWfRunning && Object.keys(stepStates).length > 0}
                      onClearRunStates={onClearRunStates}
                      canUndo={undoStack.length > 0}
                      canRedo={redoStack.length > 0}
                      isSplitView={viewMode === 'split'}
                      onUndo={handleUndo}
                      onRedo={handleRedo}
                      callbacks={flowCallbacks}
                    />
                  </div>
                )}

                {/* Draggable Resizer Handle in Split View */}
                {viewMode === 'split' && (
                  <div
                    onMouseDown={startSplitResize}
                    title="左右拖拽调整步骤流与代码面板宽度"
                    className="group/resizer relative w-1.5 shrink-0 cursor-col-resize bg-[var(--rf-edge)] hover:bg-[#3b82f6]/40 transition-colors flex items-center justify-center z-10"
                  >
                    <span className="w-[3px] h-9 rounded-full bg-[#cbd5e1] group-hover/resizer:bg-[#2563eb] transition-colors" />
                  </div>
                )}

                {/* Live Python Code Editor (visible in 'split' and 'code') */}
                {(viewMode === 'split' || viewMode === 'code') && (
                  <div className="flex-1 min-w-0 min-h-0 flex flex-col">
                    <React.Suspense fallback={<div className="p-4 text-xs text-slate-500">载入中…</div>}>
                      <ScriptModeEditor
                        code={codeText}
                        cdpUrl={draft.settings.cdp_url}
                        steps={draft.steps}
                        stepCount={totalStepCount}
                        selectedStepId={selectedStepId}
                        hoveredStepId={viewMode === 'split' ? hoveredFlowStepId : null}
                        activeRunningStepId={activeRunningStepId} followRun={followRun}
                        stepStates={stepStates}
                        focusStepTick={codeFocusTick}
                        compactToolbar={viewMode === 'split'}
                        syncError={codeSyncError}
                        syncing={codeSyncing}
                        onChange={handleCodeChange}
                        onSyncNow={() => {
                          syncCodeIntoDraft(true).then((ok) => {
                            if (ok) onNotify('代码已同步到步骤流并规范格式化', 'success')
                          })
                        }}
                        onToggleBreakpoint={async (sid) => {
                          const cur = draftRef.current
                          if (!cur) return
                          const nextSteps = updateStepInTree(cur.steps, sid, (s) => ({ ...s, breakpoint: !s.breakpoint }))
                          commitSteps(nextSteps, { immediateCode: !codeDirty })
                          setSelectedStepId(sid)
                        }}
                        onCursorStepChange={(sid) => {
                          if (!sid) return
                          setSelectedStepId(sid)
                          if (viewModeRef.current === 'split') {
                            setFlowScrollTick((t) => t + 1)
                          }
                        }}
                        onHoverStepChange={(sid) => {
                          if (viewModeRef.current === 'split') {
                            setHoveredCodeStepId(sid)
                          }
                        }}
                        onInspectStep={(sid) => {
                          setSelectedStepId(sid)
                          setShowInspector(true)
                        }}
                        onNotify={onNotify}
                      />
                    </React.Suspense>
                  </div>
                )}
              </div>

              {diagnosticsDrawer}

              {optOpen && optResult && (
                <div className="border-t border-[color:var(--rf-edge)] bg-white max-h-52 flex flex-col shrink-0 z-20">
                  <div className="px-4 py-2 border-b border-[#f0f1f4] flex items-center justify-between gap-2 text-xs bg-[#fafbfd]">
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="font-semibold text-[#18181b]">{tr('量化瓶颈分析', 'Quantitative Metrics Diagnosis')}</span>
                      <span className="px-2 py-0.5 rounded-full bg-blue-50 text-blue-700 font-mono text-[11px]">
                        {optResult.health_score}/100
                      </span>
                      <span className="text-slate-500 truncate">{optResult.summary}</span>
                    </div>
                    <div className="flex items-center gap-1.5 shrink-0">
                      <Button
                        size="xs"
                        variant="tonalBlue"
                        disabled={optBusy || isCurrentWfRunning || saving || codeSyncing}
                        onClick={() => void openReview('optimize')}
                      >
                        {optBusy ? <Loader2 size={12} className="animate-spin" /> : <Sparkles size={12} />}
                        {tr('AI 按指标优化', 'AI optimize')}
                      </Button>
                      <button type="button" onClick={() => setOptOpen(false)} className="p-1 rounded-lg hover:bg-[#f4f5f8] text-[#71717a]">
                        <X className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  </div>
                  <div className="flex-1 overflow-y-auto p-2.5 space-y-1.5">
                    {optResult.bottlenecks.length === 0 ? (
                      <div className="py-3 text-center text-xs text-[#16a34a] flex items-center justify-center gap-1.5">
                        <CheckCircle2 className="w-4 h-4" /> {tr('未发现显著性能瓶颈或脆弱步骤', 'No significant bottlenecks detected')}
                      </div>
                    ) : (
                      optResult.bottlenecks.map((b, idx) => (
                        <div
                          key={`${b.step_id}-${idx}`}
                          onClick={() => {
                            if (b.step_id) {
                              setSelectedStepId(b.step_id)
                              setShowInspector(true)
                              setFlowScrollTick((t) => t + 1)
                              setCodeFocusTick((t) => t + 1)
                            }
                          }}
                          className={cn(
                            'px-3 py-2 rounded-xl border text-xs flex items-start gap-2.5 cursor-pointer transition',
                            b.severity === 'high'
                              ? 'bg-[#fef2f2] border-[#fecaca] text-[#991b1b]'
                              : b.severity === 'medium'
                                ? 'bg-[#fffbeb] border-[#fde68a] text-[#92400e]'
                                : 'bg-[#eff6ff] border-[#bfdbfe] text-[#1e40af]'
                          )}
                        >
                          <div className="min-w-0 flex-1">
                            <div className="font-medium">[{b.step_name}] {b.reason}</div>
                            <div className="text-[11px] opacity-80 mt-0.5">{b.suggestion}</div>
                          </div>
                          <ChevronRight className="w-3.5 h-3.5 opacity-40 shrink-0 mt-0.5" />
                        </div>
                      ))
                    )}
                  </div>
                </div>
              )}

              {/* Post-Record Non-Intrusive Review Floating Pill */}
              {postRecordSummary && !isCurrentWfRunning && (
                <div className="absolute bottom-3 max-w-[95%] w-max left-1/2 -translate-x-1/2 z-20 flex flex-wrap justify-center items-center gap-2 px-3 py-1.5 rounded-xl bg-white/95 backdrop-blur-md border border-emerald-200 shadow-lg text-xs text-slate-700">
                  <span className="w-2 h-2 rounded-full bg-emerald-500 shrink-0" />
                  <span className="font-medium text-emerald-800 whitespace-nowrap">
                    {tr(`本次新录 ${postRecordSummary.count} 步`, `Recorded ${postRecordSummary.count} steps`)}
                  </span>
                  <button
                    type="button"
                    disabled={saving || codeSyncing || optBusy}
                    onClick={() => void openReview('abstract')}
                    className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-indigo-50 hover:bg-indigo-100 text-indigo-700 font-medium transition whitespace-nowrap disabled:opacity-50"
                  >
                    <Sparkles className="w-3 h-3" />
                    {tr('AI 清洗抽象', 'AI abstract')}
                  </button>
                  {canOptimize && <button
                    type="button"
                    onClick={() => { setMenu('waits'); setPostRecordSummary(null) }}
                    className="px-2 py-0.5 rounded-full bg-amber-50 hover:bg-amber-100 text-amber-800 font-medium transition whitespace-nowrap"
                  >
                    {tr('精简等待', 'Optimize waits')}
                  </button>}
                  <button
                    type="button"
                    onClick={() => { setPostRecordSummary(null); void launchRun({}) }}
                    className="px-2 py-0.5 rounded-full bg-blue-50 hover:bg-blue-100 text-blue-700 font-medium transition whitespace-nowrap"
                  >
                    {tr('立即试跑', 'Test run')}
                  </button>
                  <button
                    type="button"
                    aria-label="关闭录制提示"
                    onClick={() => setPostRecordSummary(null)}
                    className="p-0.5 rounded-full text-slate-400 hover:text-slate-700"
                  >
                    <X className="w-3.5 h-3.5" />
                  </button>
                </div>
              )}
            </div>

            {/* Right Step Inspector — Docked in Steps mode on xl+, clean slide-over drawer in Split/Code or narrow screens */}
            {showInspector && selectedStep && (
              <>
                <div
                  className={cn(
                    isCurrentWfRunning ? 'absolute' : 'fixed',
                    'inset-0 z-30 bg-slate-900/15 backdrop-blur-[1px]',
                    viewMode === 'steps' && 'xl:hidden'
                  )}
                  onClick={() => setShowInspector(false)}
                />
                <div
                  className={cn(
                    isCurrentWfRunning ? 'absolute top-0 max-w-[92%]' : 'fixed top-11 max-w-[92vw]',
                    'right-0 bottom-0 z-40 shrink-0 border-l border-[color:var(--rf-edge)] bg-white shadow-2xl flex flex-col',
                    // `relative` (not `static`) so the drag handle anchors to the panel itself
                    viewMode === 'steps' && 'xl:relative xl:top-0 xl:right-auto xl:bottom-auto xl:z-auto xl:shadow-none'
                  )}
                  style={{ width: inspectorWidth }}
                >
                  {/* Width drag handle, same look as the other resizers */}
                  <div
                    onMouseDown={startPanelResize('right')}
                    title="左右拖拽调整检查器宽度"
                    className="group/resizer absolute top-0 left-0 bottom-0 w-1.5 cursor-col-resize hover:bg-[#3b82f6]/40 transition-colors flex items-center justify-center z-10"
                  >
                    <span className="w-[3px] h-9 rounded-full bg-transparent group-hover/resizer:bg-[#2563eb] transition-colors" />
                  </div>
                  <React.Suspense fallback={<div className="p-4 text-xs text-slate-500">载入中…</div>}>
                    <StepInspector
                      step={selectedStep}
                      onLink={(steps, id) => {
                        commitSteps(steps)
                        setSelectedStepId(id)
                        setFlowScrollTick(t => t + 1)
                      }}
                      stepState={selectedStep ? stepStates[selectedStep.id] : undefined}
                      workflow={draft}
                      allWorkflows={workflows}
                      onClose={() => setShowInspector(false)}
                      onSelectStep={(sid) => {
                        setSelectedStepId(sid)
                        setFlowScrollTick((t) => t + 1)
                        setCodeFocusTick((t) => t + 1)
                      }}
                      onOpenCode={handleOpenCodeForStep}
                      onOpenSubWorkflow={handleOpenSubWorkflow}
                      onCreateSubWorkflow={handleCreateAndBindComponent}
                      onChange={(updated) => {
                        const nextSteps = updateStepInTree(draft.steps, updated.id, () => updated)
                        commitSteps(nextSteps, { pushHistory: false })
                      }}
                      onRunFromHere={(sid) => launchRun({ debug_mode: true, pause_on_error: true, start_from_step_id: sid })}
                      onTestTakeover={(sid) => launchRun({ step_ids: [sid] })}
                      onRunToHere={(sid) => launchRun({ debug_mode: true, pause_on_error: true, stop_after_step_id: sid })}
                      onReplayThenRecordAfter={(sid) => launchRun({ stop_after_step_id: sid, then_record: true })}
                      onInsertBefore={(sid, stepType, customParams) => {
                        const ns = createNewStep(stepType)
                        if (customParams) ns.params = { ...ns.params, ...customParams }
                        // 必须插到目标步骤真正所在的位置：嵌套在循环/条件里的输入框，
                        // 若插到主流程末尾，取数步骤会在循环之后才执行，变量永远取不到。
                        const loc = findStepLocation(draft.steps, sid)
                        const next = loc
                          ? insertStepAtLocation(draft.steps, loc.parentId, loc.branch, ns, loc.index)
                          : [...draft.steps, ns]
                        commitSteps(next, { immediateCode: true })
                        setSelectedStepId(ns.id)
                        onNotify(`已在当前步骤前插入「${ns.name}」`, 'success')
                      }}
                      onNotify={onNotify}
                    />
                  </React.Suspense>
                </div>
              </>
            )}
          </div>
        </div>
      )}

      {review && review.saved.id === draft?.id && review.tick === editTick && !recording && !dirty && !codeDirty && (
        <React.Suspense fallback={null}>
          <WorkflowVersions kind={review.kind} saved={review.saved} running={isCurrentWfRunning}
            close={() => setReview(undefined)} notify={onNotify} onRunStarted={onRunStarted} loadDraft={loadReviewedDraft}/>
        </React.Suspense>
      )}
      <WorkflowSettingsModal
        open={showSettings} draft={draft} patchDraft={patchDraft} varsJsonText={varsJsonText}
        onVariablesChange={value => {
          setVarsJsonText(value)
          setEditTick(t => t + 1)
          setDirty(true)
        }}
        onNotify={onNotify} onClose={() => setShowSettings(false)} onSave={handleSave}
      />
    </div>
  )
}
