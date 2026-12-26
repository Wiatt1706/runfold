import { t as tr } from '../../locale'
import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  ArrowUpRight,
  Blocks,
  Check,
  ChevronDown,
  ChevronRight,
  CornerDownRight,
  ChevronsDownUp,
  ChevronsUpDown,
  GitBranch,
  GripVertical,
  Layers,
  Play,
  Plus,
  Power,
  Redo2,
  Repeat,
  RotateCcw,
  RotateCw,
  Search,
  Trash2,
  Undo2,
  X,
} from 'lucide-react'
import type { DiagnosticIssue, StepExecState, Workflow, WorkflowStep } from '../../types'
import { Button } from '../ui/button'
import { Popover, PopoverContent, PopoverTrigger } from '../ui/popover'
import { Tooltip, TooltipContent, TooltipTrigger } from '../ui/tooltip'
import { ActionPickerPopover } from './ActionPickerPopover'
import { branchLeft, branchTrail, BranchGuides, flowInset, HiddenBreakpoints } from './BranchGuides'
import { DRAG_THRESHOLD, scrollAtEdge, useMarquee } from './useMarquee'
import { StepNodeCard, type StepFlowCallbacks } from './StepNodeCard'
import {
  branchKey,
  buildFlattenedFlowRows,
  collectBreakpoints,
  collectAllStepIds,
  collectContainerIds,
  findStepInTree,
  findStepLocation,
  findStepBreadcrumb,
  revealStepPath,
  isDescendantOf,
  stepMatchesQuery,
  subtreeHasMatch,
  type BranchKey,
} from './stepTree'
import { cn } from '../../lib/utils'

export interface PackActions {
  count: number
  onSelectAll: () => void
  onClear: () => void
  onExtractComponent: () => void
  onPack: (containerType: 'loop_list' | 'loop' | 'condition_if' | 'switch_case' | 'try_catch' | 'wait_any' | 'random_choice' | 'step_group') => void
  onToggleEnabled: () => void
  onDelete: () => void
  onExit: () => void
}

interface StepFlowCanvasProps {
  collapsedIds: Set<string>
  setCollapsedIds: React.Dispatch<React.SetStateAction<Set<string>>>
  workflow: Workflow
  allWorkflows: Workflow[]
  selectedStepId: string | null
  hoveredCodeStepId?: string | null
  activeRunningStepId?: string | null
  followRun?: boolean
  scrollToStepTick?: number
  stepStates: Record<string, StepExecState>
  diagnostics?: DiagnosticIssue[]
  packMode: boolean
  packIds: Set<string>
  packActions?: PackActions
  onTogglePackMode?: () => void
  recordButton?: React.ReactNode
  newlyRecordedIds?: Set<string>
  totalStepCount?: number
  hasRunStates?: boolean
  onClearRunStates?: () => void
  canUndo: boolean
  canRedo: boolean
  isSplitView?: boolean
  onUndo: () => void
  onRedo: () => void
  callbacks: Omit<StepFlowCallbacks, 'onToggleCollapse' | 'onToggleExpandSubWorkflow'>
}

// ---- 统一拖拽模型：把画布上每个可落点抽象成「内容坐标系」里的几何槽位 ----
type DropEntryKind = 'row' | 'lane' | 'end'

interface DropEntry {
  kind: DropEntryKind
  /** 内容坐标系（随滚动稳定，不需逐帧重测） */
  top: number
  bottom: number
  left: number
  width: number
  parentId: string | null
  branch: BranchKey | null
  index: number
  laneKey?: string
  stepId?: string
}

interface DropIndicator {
  key: string
  parentId: string | null
  branch: BranchKey | null
  index: number
  laneKey?: string
  y: number
  left: number
  width: number
}

interface DragSession {
  /** 被拖动的步骤 id（首个为抓手所在步骤） */
  ids: string[]
  /** 实际参与移动的顶层步骤（与 moveStepsToLocation 的 picked 一致：命中祖先后不再深入） */
  pickedIds: string[]
  draggedSet: Set<string>
  /** 列表 key -> 被移动项在该列表中的原始下标（升序） */
  sourceByList: Map<string, number[]>
}

/** 悬停折叠容器多久后自动展开，方便把步骤拖进去 */
const AUTO_EXPAND_DELAY = 550

const listKeyOf = (parentId: string | null, branch: BranchKey | null) => `${parentId ?? '__root__'}|${branch ?? ''}`

export const StepFlowCanvas: React.FC<StepFlowCanvasProps> = ({
  workflow,
  allWorkflows,
  selectedStepId,
  hoveredCodeStepId,
  activeRunningStepId,
  followRun = true,
  scrollToStepTick = 0,
  collapsedIds,
  setCollapsedIds,
  stepStates,
  diagnostics = [],
  packMode,
  packIds,
  packActions,
  onTogglePackMode,
  recordButton,
  newlyRecordedIds,
  totalStepCount,
  hasRunStates = false,
  onClearRunStates,
  canUndo,
  canRedo,
  isSplitView = false,
  onUndo,
  onRedo,
  callbacks,
}) => {
  const scrollContainerRef = useRef<HTMLDivElement | null>(null)
  const [searchQuery, setSearchQuery] = useState('')
  const compact = true
  const [expandedSubWfStepIds, setExpandedSubWfStepIds] = useState<Set<string>>(() => new Set())
  // ---- 统一拖拽会话（单选 / 多选同一套）----
  const [dragging, setDragging] = useState(false)
  const [draggedStepIds, setDraggedStepIds] = useState<string[]>([])
  /** 需要置灰的步骤：被拖动步骤 + 其全部子孙（整棵子树一起淡出） */
  const [dimmedStepIds, setDimmedStepIds] = useState<string[]>([])
  const dimmed = useMemo(() => new Set(dimmedStepIds), [dimmedStepIds])
  const [dropTarget, setDropTarget] = useState<DropIndicator | null>(null)
  const dragPendingRef = useRef<{ ids: string[]; x: number; y: number } | null>(null)
  const dragSessionRef = useRef<DragSession | null>(null)
  const dragEntriesRef = useRef<DropEntry[]>([])
  const pointerRef = useRef<{ x: number; y: number }>({ x: 0, y: 0 })
  const ghostRef = useRef<HTMLDivElement | null>(null)
  const rafRef = useRef<number | null>(null)
  const lastTargetRef = useRef<DropIndicator | null>(null)
  const hoverExpandRef = useRef<{ id: string; since: number } | null>(null)
  const suppressClickRef = useRef(false)
  const stepsRef = useRef(workflow.steps)
  stepsRef.current = workflow.steps
  const collapsedIdsRef = useRef(collapsedIds)
  collapsedIdsRef.current = collapsedIds
  const callbacksRef = useRef(callbacks)
  callbacksRef.current = callbacks
  const toggleCollapseRef = useRef<(stepId: string) => void>(() => {})
  const dragApiRef = useRef<{
    measure: () => void
    resolve: (clientY: number) => DropIndicator | null
    start: (ids: string[]) => void
    end: (commit: boolean, target: DropIndicator | null) => void
    schedule: () => void
  } | null>(null)
  const marquee = useMarquee(packMode, packIds, callbacks.onSetPackIds)

  const breakpointIds = useMemo(() => collectBreakpoints(workflow.steps), [workflow.steps])
  const [hoveredBranch, setHoveredBranch] = useState<string>()
  const allContainerIds = useMemo(() => collectContainerIds(workflow.steps), [workflow.steps])
  const allCollapsed = allContainerIds.length > 0 && allContainerIds.every((id) => collapsedIds.has(id))

  const diagnosticsByStep = useMemo(() => {
    const map: Record<string, DiagnosticIssue[]> = {}
    for (const iss of diagnostics) {
      if (!iss.step_id) continue
      if (!map[iss.step_id]) map[iss.step_id] = []
      map[iss.step_id].push(iss)
    }
    return map
  }, [diagnostics])

  // Auto-expand containers whose subtree matches search query
  const effectiveCollapsedIds = useMemo(() => {
    if (!searchQuery.trim()) return collapsedIds
    const next = new Set(collapsedIds)
    const walk = (list: WorkflowStep[]) => {
      for (const s of list) {
        if (next.has(s.id) && subtreeHasMatch(s, searchQuery)) {
          next.delete(s.id)
        }
        for (const key of ['children', 'else_children'] as const) {
          const items = s[key]
          if (!items?.length) continue
          const fold = branchKey(s.id, key)
          if (next.has(fold) && items.some(item => subtreeHasMatch(item, searchQuery))) next.delete(fold)
          walk(items)
        }
      }
    }
    walk(workflow.steps)
    return next
  }, [collapsedIds, searchQuery, workflow.steps])

  // 搜索命中列表（文档顺序），用于 Enter / Shift+Enter 逐条定位
  const searchMatches = useMemo(() => {
    const q = searchQuery.trim()
    if (!q) return []
    const ids: string[] = []
    const walk = (list: WorkflowStep[]) => {
      for (const s of list) {
        if (stepMatchesQuery(s, q)) ids.push(s.id)
        if (s.children?.length) walk(s.children)
        if (s.else_children?.length) walk(s.else_children)
      }
    }
    walk(workflow.steps)
    return ids
  }, [workflow.steps, searchQuery])
  const matchCount = searchMatches.length
  const [activeMatchIdx, setActiveMatchIdx] = useState(0)
  const activeMatchId =
    matchCount > 0 ? searchMatches[Math.min(activeMatchIdx, matchCount - 1)] : null

  const scrollToMatch = (id: string) => {
    const el = scrollContainerRef.current?.querySelector<HTMLElement>(`[data-step-id="${CSS.escape(id)}"]`)
    el?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  }

  // 搜索时自动滚动定位到当前命中项
  useEffect(() => {
    if (!activeMatchId) return
    scrollToMatch(activeMatchId)
  }, [activeMatchId, searchQuery])

  const { rows: flowRows } = useMemo(
    () =>
      buildFlattenedFlowRows({
        steps: workflow.steps,
        collapsedIds: effectiveCollapsedIds,
        expandedSubWfStepIds,
        allWorkflows,
        currentWorkflowId: workflow.id,
      }),
    [workflow.steps, effectiveCollapsedIds, expandedSubWfStepIds, allWorkflows, workflow.id]
  )

  const focusId = activeRunningStepId || activeMatchId || (packMode ? null : selectedStepId)
  const trail = useMemo(() => branchTrail(flowRows, focusId), [flowRows, focusId])
  const activeBranch = dragging && dropTarget?.parentId && dropTarget.branch
    ? branchKey(dropTarget.parentId, dropTarget.branch) : hoveredBranch
  const connected = (key: string) => key === activeBranch || trail.has(key)

  // Scroll selected step into view smoothly when triggered from Code mode or diagnostics
  useEffect(() => {
    if (!selectedStepId || scrollToStepTick === 0) return
    revealAncestors(selectedStepId)
    const frame = requestAnimationFrame(() => scrollToMatch(selectedStepId))
    return () => cancelAnimationFrame(frame)
  }, [selectedStepId, scrollToStepTick])

  function revealAncestors(id: string) {
    if (!collapsedIds.size) return
    const path = findStepBreadcrumb(workflow.steps, id)
    if (!path) return
    setCollapsedIds(prev => revealStepPath(prev, path))
  }

  useEffect(() => {
    if (followRun && activeRunningStepId) revealAncestors(activeRunningStepId)
  }, [activeRunningStepId, followRun])

  // Auto-scroll active running step into view
  useEffect(() => {
    if (!followRun || !activeRunningStepId) return
    const container = scrollContainerRef.current
    if (!container) return
    const el = container.querySelector<HTMLElement>(`[data-step-id="${CSS.escape(activeRunningStepId)}"]`)
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  }, [activeRunningStepId, collapsedIds, followRun])

  // 新增/选中的步骤若落在可视区外（窗口较小、或追加到末尾超出底部），自动滚动到可见位置
  useEffect(() => {
    if (!selectedStepId) return
    const container = scrollContainerRef.current
    if (!container) return
    const el = container.querySelector<HTMLElement>(`[data-step-id="${CSS.escape(selectedStepId)}"]`)
    if (!el) return
    const view = container.getBoundingClientRect()
    const rect = el.getBoundingClientRect()
    if (rect.top < view.top || rect.bottom > view.bottom) {
      el.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
    }
  }, [selectedStepId])

  // Keyboard shortcuts scoped to canvas navigation
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null
      const isEditable =
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable ||
          target.closest('.monaco-editor'))
      if (isEditable || target?.closest('[role="dialog"], [role="alertdialog"]')) return

      // 搜索状态优先：Esc 只退出搜索，不触发步骤取消选中/退出多选
      if (e.key === 'Escape' && searchQuery.trim()) {
        if (document.querySelector('[data-radix-popper-content-wrapper], [role="dialog"]')) return
        e.preventDefault()
        e.stopImmediatePropagation()
        setSearchQuery('')
        return
      }

      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') {
        e.preventDefault()
        if (e.shiftKey) onRedo()
        else onUndo()
        return
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'y') {
        e.preventDefault()
        onRedo()
        return
      }

      if (packMode) return
      if (e.key === 'F9') {
        const focused = target?.closest('.af-line')?.closest<HTMLElement>('[data-step-id]')
        const id = focused?.dataset.stepId || selectedStepId
        if (id) {
          e.preventDefault()
          callbacks.onToggleBreakpoint(id)
        }
        return
      }

      if (!selectedStepId) return

      // Follow the same parent/child navigation as a file tree.
      if ((e.key === 'ArrowLeft' || e.key === 'ArrowRight') && !searchQuery.trim() &&
        !e.ctrlKey && !e.metaKey && !e.shiftKey && !e.altKey &&
        (target === document.body || (target && scrollContainerRef.current?.contains(target)))) {
        const current = flowRows.find(row => row.kind === 'step' && row.key === selectedStepId)
        if (current?.kind !== 'step') return
        const left = e.key === 'ArrowLeft'
        if (allContainerIds.includes(selectedStepId) && left === current.hasChildrenOpen) {
          e.preventDefault()
          toggleCollapseRef.current(selectedStepId)
          return
        }
        const firstChild = flowRows.find(row => row.kind === 'step' && row.parentId === selectedStepId && !row.isReadOnlySubWf)
        if (!left && !firstChild && current.body?.folded) {
          e.preventDefault()
          toggleCollapseRef.current(current.body.key)
          return
        }
        const nextId = left ? current.parentId : firstChild?.key
        if (nextId) {
          e.preventDefault()
          callbacks.onSelectStep(nextId)
        }
        return
      }

      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        const visible = flowRows.filter(row => row.kind === 'step' && !row.isReadOnlySubWf).map(row => row.key)
        const idx = visible.indexOf(selectedStepId)
        if (idx < 0) return
        const nextIdx = e.key === 'ArrowDown' ? idx + 1 : idx - 1
        if (nextIdx >= 0 && nextIdx < visible.length) {
          e.preventDefault()
          callbacks.onSelectStep(visible[nextIdx])
          const el = scrollContainerRef.current?.querySelector<HTMLElement>(
            `[data-step-id="${CSS.escape(visible[nextIdx])}"]`
          )
          el?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
        }
        return
      }

      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'd') {
        e.preventDefault()
        callbacks.onDuplicateStep(selectedStepId)
        return
      }

      if (e.key === 'Delete' && !packMode) {
        e.preventDefault()
        callbacks.onDeleteStep(selectedStepId)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [workflow.steps, flowRows, allContainerIds, selectedStepId, effectiveCollapsedIds, callbacks, onUndo, onRedo, packMode, searchQuery])

  const handleToggleCollapse = (stepId: string) => {
    setCollapsedIds((prev) => {
      const next = new Set(prev)
      if (next.has(stepId)) next.delete(stepId)
      else next.add(stepId)
      return next
    })
  }

  const handleToggleExpandSubWorkflow = (stepId: string) => {
    setExpandedSubWfStepIds((prev) => {
      const next = new Set(prev)
      if (next.has(stepId)) next.delete(stepId)
      else next.add(stepId)
      return next
    })
  }

  const handleToggleCollapseAll = () => {
    if (allCollapsed) setCollapsedIds(new Set())
    else setCollapsedIds(new Set(allContainerIds))
  }

  const locateStep = (id: string) => {
    revealAncestors(id)
    callbacks.onSelectStep(id)
    requestAnimationFrame(() => scrollToMatch(id))
  }

  const jumpToNextBreakpoint = () => {
    if (!breakpointIds.length) return
    const curIdx = selectedStepId ? breakpointIds.indexOf(selectedStepId) : -1
    locateStep(breakpointIds[(curIdx + 1) % breakpointIds.length])
  }

  const fullCallbacks: StepFlowCallbacks = useMemo(
    () => ({
      ...callbacks,
      onLocateStep: locateStep,
      onToggleCollapse: handleToggleCollapse,
      onToggleExpandSubWorkflow: handleToggleExpandSubWorkflow,
    }),
    [callbacks, workflow.steps, collapsedIds]
  )

  // ---- 统一拖拽控制器：单选/多选同一套，几何槽位 + rAF 解析，指针事件驱动 ----
  toggleCollapseRef.current = handleToggleCollapse

  /** 一次性把画布上所有可落点测成「内容坐标系」槽位，拖拽期间不再逐帧读 DOM */
  const measureDropEntries = () => {
    const container = scrollContainerRef.current
    if (!container) {
      dragEntriesRef.current = []
      return
    }
    const cr = container.getBoundingClientRect()
    const sy = container.scrollTop
    const sx = container.scrollLeft
    const entries: DropEntry[] = []
    const pushEntry = (
      el: HTMLElement,
      kind: DropEntryKind,
      extra: Pick<DropEntry, 'parentId' | 'branch' | 'index'> & { laneKey?: string; stepId?: string }
    ) => {
      const r = el.getBoundingClientRect()
      const body = el.querySelector<HTMLElement>('[data-drop-body]')
      const br = body ? body.getBoundingClientRect() : r
      entries.push({
        kind,
        top: r.top - cr.top + sy,
        bottom: r.bottom - cr.top + sy,
        left: br.left - cr.left + sx,
        width: br.width,
        ...extra,
      })
    }
    container.querySelectorAll<HTMLElement>('[data-drop-row]').forEach((el) => {
      pushEntry(el, 'row', {
        parentId: el.dataset.dropParent || null,
        branch: (el.dataset.dropBranch as BranchKey) || null,
        index: Number(el.dataset.dropIndex ?? 0),
        stepId: el.dataset.stepId,
      })
    })
    container.querySelectorAll<HTMLElement>('[data-drop-lane]').forEach((el) => {
      pushEntry(el, 'lane', {
        parentId: el.dataset.dropParent || null,
        branch: (el.dataset.dropBranch as BranchKey) || null,
        index: 0,
        laneKey: el.dataset.dropLane,
      })
    })
    container.querySelectorAll<HTMLElement>('[data-drop-end]').forEach((el) => {
      pushEntry(el, 'end', { parentId: null, branch: null, index: stepsRef.current.length })
    })
    dragEntriesRef.current = entries
  }

  /** 落点合法性：不能拖进自己的子树；同列表内原地不动视为无效（不显示指示线） */
  const isDropTargetValid = (
    session: DragSession,
    parentId: string | null,
    branch: BranchKey | null,
    index: number
  ) => {
    const steps = stepsRef.current
    if (parentId) {
      for (const id of session.ids) {
        if (parentId === id || isDescendantOf(steps, id, parentId)) return false
      }
    }
    const idxs = session.sourceByList.get(listKeyOf(parentId, branch))
    if (idxs && idxs.length === session.pickedIds.length) {
      const min = idxs[0]
      const max = idxs[idxs.length - 1]
      // 只有连续块内的落点才是「原地不动」；非连续选择落进去会真实改变顺序
      const contiguous = max - min + 1 === idxs.length
      if (contiguous && index >= min && index <= max + 1) return false
    }
    return true
  }

  const resolveDropIndicator = (clientY: number): DropIndicator | null => {
    const container = scrollContainerRef.current
    const session = dragSessionRef.current
    if (!container || !session) return null
    const entries = dragEntriesRef.current
    if (!entries.length) return null
    const cr = container.getBoundingClientRect()
    const y = clientY - cr.top + container.scrollTop

    const build = (e: DropEntry, index: number, lineY: number): DropIndicator | null => {
      if (!isDropTargetValid(session, e.parentId, e.branch, index)) return null
      return {
        key: `${e.parentId ?? ''}|${e.branch ?? ''}|${index}|${e.laneKey ?? ''}`,
        parentId: e.parentId,
        branch: e.branch,
        index,
        laneKey: e.kind === 'lane' ? e.laneKey : undefined,
        y: lineY,
        left: e.left,
        width: e.width,
      }
    }

    // 1) 区域优先：分支头 / 空分支 / 流程末尾
    for (const e of entries) {
      if (e.kind === 'row') continue
      if (y >= e.top && y <= e.bottom) return build(e, e.index, e.top)
    }
    // 2) 命中步骤行：按行中点精确判断「之前 / 之后」
    for (const e of entries) {
      if (e.kind !== 'row') continue
      if (y >= e.top && y <= e.bottom) {
        const before = y < (e.top + e.bottom) / 2
        return build(e, before ? e.index : e.index + 1, before ? e.top : e.bottom)
      }
    }
    // 3) 行间空隙：取最近的边界
    let best: { e: DropEntry; index: number; y: number; dist: number } | null = null
    for (const e of entries) {
      if (e.kind !== 'row') continue
      const dTop = Math.abs(y - e.top)
      if (!best || dTop < best.dist) best = { e, index: e.index, y: e.top, dist: dTop }
      const dBottom = Math.abs(y - e.bottom)
      if (dBottom < best.dist) best = { e, index: e.index + 1, y: e.bottom, dist: dBottom }
    }
    return best ? build(best.e, best.index, best.y) : null
  }

  const updateGhostPosition = () => {
    const el = ghostRef.current
    if (!el) return
    const { x, y } = pointerRef.current
    el.style.transform = `translate3d(${Math.round(x + 14)}px, ${Math.round(y + 12)}px, 0)`
  }

  const scheduleDragFrame = () => {
    if (rafRef.current !== null) return
    rafRef.current = requestAnimationFrame(runDragFrame)
  }

  const runDragFrame = () => {
    rafRef.current = null
    const session = dragSessionRef.current
    const container = scrollContainerRef.current
    if (!session || !container) return
    const { y } = pointerRef.current
    const cr = container.getBoundingClientRect()

    const scrolled = scrollAtEdge(container, cr, y)

    const target = resolveDropIndicator(y)
    if ((target?.key ?? null) !== (lastTargetRef.current?.key ?? null)) {
      lastTargetRef.current = target
      setDropTarget(target)
    }

    // 悬停在折叠容器上超过阈值后自动展开，方便把步骤拖进分支
    const cy = y - cr.top + container.scrollTop
    const hovered = dragEntriesRef.current.find((e) => e.kind === 'row' && cy >= e.top && cy <= e.bottom)
    const hid = hovered?.stepId
    if (hid && !session.draggedSet.has(hid) && collapsedIdsRef.current.has(hid)) {
      const h = hoverExpandRef.current
      if (!h || h.id !== hid) hoverExpandRef.current = { id: hid, since: performance.now() }
      else if (performance.now() - h.since > AUTO_EXPAND_DELAY) {
        hoverExpandRef.current = null
        toggleCollapseRef.current(hid)
      }
    } else {
      hoverExpandRef.current = null
    }

    updateGhostPosition()
    // 边缘滚动或等待自动展开期间保持帧循环，静止悬停也能触发
    if (scrolled || hoverExpandRef.current) scheduleDragFrame()
  }

  const startDragSession = (ids: string[]) => {
    const steps = stepsRef.current
    const draggedSet = new Set(ids)
    // 与 stepTree.moveStepsToLocation 保持一致：祖先已被拖动时，其后代不重复参与移动
    const pickedIds = ids.filter(
      (id) => !ids.some((other) => other !== id && isDescendantOf(steps, other, id))
    )
    const sourceByList = new Map<string, number[]>()
    for (const id of pickedIds) {
      const loc = findStepLocation(steps, id)
      if (!loc) continue
      const k = listKeyOf(loc.parentId, loc.branch)
      const arr = sourceByList.get(k)
      if (arr) arr.push(loc.index)
      else sourceByList.set(k, [loc.index])
    }
    sourceByList.forEach((arr) => arr.sort((a, b) => a - b))
    dragSessionRef.current = { ids, pickedIds, draggedSet, sourceByList }
    lastTargetRef.current = null
    hoverExpandRef.current = null
    suppressClickRef.current = true
    setDraggedStepIds(ids)
    // 整棵子树一起置灰：容器被拖走时，展开的子步骤视觉上要跟着一起淡出
    const dimSeen = new Set<string>()
    const dimIds: string[] = []
    for (const id of ids) {
      const node = findStepInTree(steps, id)
      if (!node) continue
      for (const subId of collectAllStepIds([node])) {
        if (dimSeen.has(subId)) continue
        dimSeen.add(subId)
        dimIds.push(subId)
      }
    }
    setDimmedStepIds(dimIds)
    setDragging(true)
    // 清掉按下瞬间可能已经产生的文字选区，避免拖拽时出现选中高亮
    window.getSelection()?.removeAllRanges()
    document.body.style.userSelect = 'none'
    document.body.style.cursor = 'grabbing'
    measureDropEntries()
  }

  const endDragSession = (commit: boolean, target: DropIndicator | null) => {
    const session = dragSessionRef.current
    if (!session) return
    dragSessionRef.current = null
    if (rafRef.current !== null) {
      cancelAnimationFrame(rafRef.current)
      rafRef.current = null
    }
    lastTargetRef.current = null
    hoverExpandRef.current = null
    dragEntriesRef.current = []
    document.body.style.userSelect = ''
    document.body.style.cursor = ''
    setDragging(false)
    setDraggedStepIds([])
    setDimmedStepIds([])
    setDropTarget(null)
    // 紧跟 pointerup 的 click 会被捕获拦截；延后复位，避免取消拖拽后吞掉下一次正常点击
    window.setTimeout(() => {
      suppressClickRef.current = false
    }, 0)
    if (commit && target) {
      if (target.parentId && target.branch) {
        const fold = branchKey(target.parentId, target.branch)
        if (collapsedIdsRef.current.has(fold)) toggleCollapseRef.current(fold)
      }
      const cb = callbacksRef.current
      if (cb.onDropSteps) cb.onDropSteps(session.ids, target.parentId, target.branch, target.index)
      else cb.onDropStep(session.ids[0], target.parentId, target.branch, target.index)
    }
  }

  // 每次渲染后刷新控制器引用，保证全局监听始终调用最新实现
  useEffect(() => {
    dragApiRef.current = {
      measure: measureDropEntries,
      resolve: resolveDropIndicator,
      start: startDragSession,
      end: endDragSession,
      schedule: scheduleDragFrame,
    }
  })

  // 行结构变化（拖拽中自动展开分支等）后重新测量槽位
  useEffect(() => {
    if (dragSessionRef.current) measureDropEntries()
  }, [flowRows, dragging])

  // 全局指针 / 键盘监听：拖拽会话期间接管移动、落下、取消
  useEffect(() => {
    const onPointerMove = (e: PointerEvent) => {
      pointerRef.current = { x: e.clientX, y: e.clientY }
      const api = dragApiRef.current
      if (!api) return
      const pending = dragPendingRef.current
      if (pending && !dragSessionRef.current) {
        const dx = e.clientX - pending.x
        const dy = e.clientY - pending.y
        if (dx * dx + dy * dy < DRAG_THRESHOLD * DRAG_THRESHOLD) return
        dragPendingRef.current = null
        api.start(pending.ids)
      }
      if (dragSessionRef.current) api.schedule()
    }
    const onPointerUp = (e: PointerEvent) => {
      dragPendingRef.current = null
      const api = dragApiRef.current
      if (!api || !dragSessionRef.current) return
      pointerRef.current = { x: e.clientX, y: e.clientY }
      const target = api.resolve(e.clientY)
      api.end(true, target)
    }
    const onPointerCancel = () => {
      dragPendingRef.current = null
      dragApiRef.current?.end(false, null)
    }
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || !dragSessionRef.current) return
      e.preventDefault()
      e.stopPropagation()
      dragPendingRef.current = null
      dragApiRef.current?.end(false, null)
    }
    // 拦截浏览器原生拖拽（图片/文字），避免与指针拖拽打架
    const onNativeDragStart = (e: Event) => {
      if (dragSessionRef.current || dragPendingRef.current) e.preventDefault()
    }
    // 拖拽结束后紧跟的 click 不应触发选中/勾选
    const onClickCapture = (e: MouseEvent) => {
      if (!suppressClickRef.current) return
      suppressClickRef.current = false
      e.preventDefault()
      e.stopPropagation()
    }
    const onResize = () => {
      if (dragSessionRef.current) dragApiRef.current?.measure()
    }
    // 任何新的按下都作废上一次未升级为拖拽的待定手势
    const onPointerDownCapture = () => {
      dragPendingRef.current = null
    }
    window.addEventListener('pointerdown', onPointerDownCapture, true)
    window.addEventListener('pointermove', onPointerMove)
    window.addEventListener('pointerup', onPointerUp)
    window.addEventListener('pointercancel', onPointerCancel)
    window.addEventListener('keydown', onKeyDown, true)
    window.addEventListener('dragstart', onNativeDragStart, true)
    window.addEventListener('click', onClickCapture, true)
    window.addEventListener('resize', onResize)
    window.addEventListener('blur', onPointerCancel)
    return () => {
      window.removeEventListener('pointerdown', onPointerDownCapture, true)
      window.removeEventListener('pointermove', onPointerMove)
      window.removeEventListener('pointerup', onPointerUp)
      window.removeEventListener('pointercancel', onPointerCancel)
      window.removeEventListener('keydown', onKeyDown, true)
      window.removeEventListener('dragstart', onNativeDragStart, true)
      window.removeEventListener('click', onClickCapture, true)
      window.removeEventListener('resize', onResize)
      window.removeEventListener('blur', onPointerCancel)
      dragApiRef.current?.end(false, null)
      document.body.style.userSelect = ''
      document.body.style.cursor = ''
    }
  }, [])

  // In multi-select, only the body of an already selected step starts a move.
  // Its gutter always selects, so a gesture can start on a breakpoint or run across one.
  const handleCanvasPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0 || !e.isPrimary || dragSessionRef.current) return
    const target = e.target as HTMLElement
    const line = target.closest('[data-select-line]')
    if (!line && target.closest('button, input, textarea, select, a, [role="button"], [contenteditable="true"], [data-no-drag]')) return
    if (target.closest('[data-readonly-subwf], [data-no-marquee]')) return
    const id = target.closest<HTMLElement>('[data-step-id]')?.dataset.stepId
    if (packMode && (!id || !packIds.has(id) || line || target.closest('[data-rail-cell]') ||
      e.shiftKey || e.ctrlKey || e.metaKey)) {
      marquee.begin(e, id)
      return
    }
    if (!id) return
    const ids = packMode ? [id, ...Array.from(packIds).filter(x => x !== id)] : [id]
    dragPendingRef.current = { ids, x: e.clientX, y: e.clientY }
    pointerRef.current = { x: e.clientX, y: e.clientY }
  }

  // 拖拽跟随浮标上的标题（抓手所在步骤）
  const dragPrimaryName = useMemo(() => {
    if (!draggedStepIds.length) return ''
    return findStepInTree(workflow.steps, draggedStepIds[0])?.name || '步骤'
  }, [draggedStepIds, workflow.steps])

  return (
    <div className="flex-1 flex flex-col min-w-0 min-h-0 af-flow-canvas-bg">
      {/* Sticky Single-Row Minimal Canvas Step-Operations Strip (in-place switch for Multi-Select, zero vertical jump!) */}
      {workflow.steps.length > 0 && (
        <div className={cn(
          'af-canvas-tools shrink-0 px-3 py-1.5 border-b border-slate-200 flex items-center justify-between gap-2 z-10',
          packMode ? 'bg-[#eff6ff]/95 border-[#bfdbfe]' : 'bg-white/95'
        )}>
          {packMode && packActions ? (
            <div className="af-pack-tools flex items-center justify-between gap-2 w-full min-w-0 flex-wrap text-xs">
              <div className="flex items-center gap-2 min-w-0">
                <span className="text-blue-800 font-medium whitespace-nowrap" role="status" title="拖动框选 · Shift 加选 · 拖动已选步骤排序">
                  {tr('已选', 'Selected')} <strong ref={marquee.count} className="font-mono tabular-nums">{packActions.count}</strong>
                </span>
              </div>
              <div className="flex items-center gap-1 flex-wrap">
                <Button variant="outline" size="xs" onClick={packActions.onSelectAll} title="全选 (Ctrl/⌘+A)">
                  <Check className="w-3 h-3 text-[#2563eb]" /> 全选
                </Button>
                <Button variant="ghost" size="xs" disabled={packActions.count === 0} onClick={packActions.onClear}>
                  清空
                </Button>
                <Popover>
                  <PopoverTrigger asChild>
                    <Button variant="outline" size="xs" disabled={packActions.count === 0}>
                      <Repeat className="w-3 h-3 text-[#059669]" /> 打包为 <ChevronDown className="w-3 h-3 opacity-60" />
                    </Button>
                  </PopoverTrigger>
                  <PopoverContent align="end" className="w-48 p-1.5 space-y-0.5">
                    <button type="button" className="w-full flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs hover:bg-slate-100 text-left" onClick={() => packActions.onPack('loop_list')}>
                      <Repeat className="w-3.5 h-3.5 text-[#059669]" /> 遍历卡片循环
                    </button>
                    <button type="button" className="w-full flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs hover:bg-slate-100 text-left" onClick={() => packActions.onPack('loop')}>
                      <Repeat className="w-3.5 h-3.5 text-[#6d28d9]" /> 通用循环
                    </button>
                    <button type="button" className="w-full flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs hover:bg-slate-100 text-left" onClick={() => packActions.onPack('condition_if')}>
                      <GitBranch className="w-3.5 h-3.5 text-[#d97706]" /> 条件分支 IF
                    </button>
                    <button type="button" className="w-full flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs hover:bg-indigo-50 text-left" onClick={() => packActions.onPack('switch_case')}>
                      <GitBranch className="w-3.5 h-3.5 text-[#4338ca]" /> 多路分支 Switch/Case
                    </button>
                    <button type="button" className="w-full flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs hover:bg-rose-50 text-left" onClick={() => packActions.onPack('try_catch')}>
                      <GitBranch className="w-3.5 h-3.5 text-[#be123c]" /> 异常捕获 Try/Catch
                    </button>
                    <button type="button" className="w-full flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs hover:bg-amber-50 text-left" onClick={() => packActions.onPack('wait_any')}>
                      <GitBranch className="w-3.5 h-3.5 text-[#b45309]" /> 多画面竞态等待
                    </button>
                    <button type="button" className="w-full flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs hover:bg-slate-100 text-left" onClick={() => packActions.onPack('step_group')}>
                      <Layers className="w-3.5 h-3.5 text-[#2563eb]" /> 组成步骤组
                    </button>
                    <button type="button" className="w-full flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs hover:bg-slate-100 text-left" onClick={() => packActions.onPack('random_choice')}>
                      <Repeat className="w-3.5 h-3.5 text-[#7c3aed]" /> 随机入口
                    </button>
                    <div className="my-1 border-t border-slate-100" />
                    <button type="button" className="w-full flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs hover:bg-indigo-50 text-[#4338ca] text-left" onClick={packActions.onExtractComponent}>
                      <Blocks className="w-3.5 h-3.5" /> 抽离为复用组件
                    </button>
                  </PopoverContent>
                </Popover>
                <Button variant="outline" size="xs" aria-label="启用或禁用" title="启用或禁用" disabled={packActions.count === 0} onClick={packActions.onToggleEnabled}>
                  <Power className="w-3.5 h-3.5" /><span>启用 / 禁用</span>
                </Button>
                <Button variant="destructive" size="xs" aria-label={tr('删除', 'Delete')} title={tr('删除', 'Delete')} disabled={packActions.count === 0} onClick={packActions.onDelete}>
                  <Trash2 size={14}/><span>{tr('删除', 'Delete')}</span>
                </Button>
                <Button variant="ghost" size="xs" onClick={packActions.onExit}>
                  退出
                </Button>
              </div>
            </div>
          ) : (
            <>
              <div className="flex items-center gap-1.5 min-w-0 flex-1">
                <ActionPickerPopover
                  title="向流程末尾插入步骤"
                  onSelect={(t) => callbacks.onInsertAt(null, null, t)}
                  trigger={
                    <Button variant="outline" size="xs" className="h-7 px-2 shrink-0" aria-label={tr('插入步骤', 'Add step')}>
                      <Plus className="w-3.5 h-3.5 text-[#2563eb]" />
                      <span className="af-tool-text hidden sm:inline">{tr('插入步骤', 'Add step')}</span>
                    </Button>
                  }
                />
                <div className={cn('relative min-w-[76px]', isSplitView ? 'flex-1 max-w-[170px]' : 'flex-1 max-w-[210px]')}>
                  <Search className="w-3.5 h-3.5 text-[#94a3b8] absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
                  <input
                    value={searchQuery}
                    onChange={(e) => {
                      setSearchQuery(e.target.value)
                      setActiveMatchIdx(0)
                    }}
                    onKeyDown={(e) => {
                      if (e.key === 'Escape') {
                        e.preventDefault()
                        e.stopPropagation()
                        e.nativeEvent.stopImmediatePropagation()
                        setSearchQuery('')
                        setActiveMatchIdx(0)
                        e.currentTarget.blur()
                        return
                      }
                      if (e.key === 'Enter' && matchCount > 0) {
                        e.preventDefault()
                        const dir = e.shiftKey ? -1 : 1
                        setActiveMatchIdx((prev) => (prev + dir + matchCount) % matchCount)
                      }
                    }}
                    placeholder={tr('筛选步骤 / 变量...', 'Find step or variable…')}
                    title="Enter 下一个命中 · Shift+Enter 上一个 · Esc 退出搜索"
                    className="w-full h-7 pl-8 pr-6 rounded-lg bg-[#f4f5f8] border border-transparent focus:border-[#2563eb]/45 focus:bg-white text-[11.5px] text-[#18181b] placeholder:text-[#94a3b8] focus:outline-none focus:ring-2 focus:ring-[#2563eb]/12 transition"
                  />
                  {searchQuery && (
                    <button
                      type="button"
                      onClick={() => {
                        setSearchQuery('')
                        setActiveMatchIdx(0)
                      }}
                      className="absolute right-1.5 top-1/2 -translate-y-1/2 p-0.5 rounded text-[#94a3b8] hover:text-[#18181b]"
                    >
                      <X className="w-3 h-3" />
                    </button>
                  )}
                </div>

                {searchQuery && (
                  <span
                    className="text-[10.5px] font-mono text-[#b45309] bg-[#fffbeb] border border-[#fde68a] px-1.5 py-0.5 rounded whitespace-nowrap shrink-0"
                    title="Enter 下一个 / Shift+Enter 上一个"
                  >
                    {matchCount > 0 ? `${activeMatchIdx + 1}/${matchCount}` : 0} 命中
                  </span>
                )}

                {/* Undo / Redo */}
                {(canUndo || canRedo) && (
                  <div className="inline-flex items-center rounded-lg bg-[#f4f5f8] border border-[#e6e8ef] p-0.5 shrink-0">
                    <Tooltip>
                      <TooltipTrigger asChild>
                        <button
                          type="button"
                          aria-label={tr('撤销', 'Undo')} disabled={!canUndo}
                          onClick={onUndo}
                          className="p-1 rounded-md text-[#52525b] hover:bg-white hover:text-[#18181b] disabled:opacity-30 transition"
                        >
                          <Undo2 className="w-3.5 h-3.5" />
                        </button>
                      </TooltipTrigger>
                      <TooltipContent>撤销 (Ctrl+Z)</TooltipContent>
                    </Tooltip>
                    <Tooltip>
                      <TooltipTrigger asChild>
                        <button
                          type="button"
                          aria-label={tr('重做', 'Redo')} disabled={!canRedo}
                          onClick={onRedo}
                          className="p-1 rounded-md text-[#52525b] hover:bg-white hover:text-[#18181b] disabled:opacity-30 transition"
                        >
                          <Redo2 className="w-3.5 h-3.5" />
                        </button>
                      </TooltipTrigger>
                      <TooltipContent>重做 (Ctrl+Y)</TooltipContent>
                    </Tooltip>
                  </div>
                )}

                {/* Expand / Collapse All Containers */}
                {allContainerIds.length > 0 && (
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <button
                        type="button"
                        aria-label={allCollapsed ? '展开分支' : '折叠分支'}
                        onClick={handleToggleCollapseAll}
                        className="inline-flex items-center gap-1 h-7 px-2 rounded-lg bg-white border border-[#e4e6ed] text-[11px] font-medium text-[#52525b] hover:bg-[#f8f9fc] whitespace-nowrap shrink-0 transition"
                      >
                        {allCollapsed ? <ChevronsUpDown className="w-3 h-3 shrink-0" /> : <ChevronsDownUp className="w-3 h-3 shrink-0" />}
                        {!isSplitView && <span className="af-tool-text hidden md:inline">{allCollapsed ? '展开分支' : '折叠分支'}</span>}
                      </button>
                    </TooltipTrigger>
                    <TooltipContent>{allCollapsed ? '展开全部循环与条件分支' : '折叠全部循环与条件分支'}</TooltipContent>
                  </Tooltip>
                )}
              </div>

              <div className="flex items-center gap-1.5 text-[11px] text-[#64748b] select-none shrink-0">
                {hasRunStates && onClearRunStates && (
                  <button
                    type="button"
                    aria-label="清除标记" onClick={onClearRunStates}
                    className="inline-flex items-center gap-1 h-6 px-2 rounded-md text-[11px] text-[#64748b] hover:text-[#18181b] hover:bg-[#f1f5f9] transition"
                    title="清除上次运行的耗时与状态标记"
                  >
                    <RotateCcw className="w-3 h-3" />
                    <span className="af-tool-text hidden md:inline">清除标记</span>
                  </button>
                )}
                {breakpointIds.length > 0 && (
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <button
                        type="button"
                        onClick={jumpToNextBreakpoint}
                        className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-[#fef2f2] border border-[#fecaca] text-[#dc2626] font-mono text-[10.5px] font-semibold hover:bg-[#fee2e2] whitespace-nowrap transition"
                      >
                        <span className="w-1.5 h-1.5 rounded-full bg-[#dc2626]" />
                        {breakpointIds.length} 断点
                      </button>
                    </TooltipTrigger>
                    <TooltipContent>定位到下一个断点</TooltipContent>
                  </Tooltip>
                )}
                {onTogglePackMode && (
                  <Button
                    variant="outline"
                    size="xs"
                    className="h-7 px-2"
                    aria-label={tr('多选', 'Select')} onClick={onTogglePackMode}
                    title="多选步骤，批量打包进循环/条件或启停/删除"
                  >
                    <Repeat className="w-3 h-3 text-[#059669]" />
                    <span className="af-tool-text hidden sm:inline">{tr('多选', 'Select')}</span>
                  </Button>
                )}
                {typeof totalStepCount === 'number' && (
                  <span className="af-step-count text-[11px] font-mono text-slate-500 tabular-nums hidden sm:inline">
                    {totalStepCount} {tr('步', 'steps')}
                  </span>
                )}
              </div>
            </>
          )}
        </div>
      )}

      {/* Scrollable step outline */}
      <div className="relative flex-1 min-h-0 flex">
        <div
          ref={scrollContainerRef}
          className={cn(
            'relative flex-1 overflow-y-auto pr-3 py-2 bg-white',
            packMode && !dragging && 'cursor-crosshair',
            (packMode || dragging) && 'select-none',
            packMode && 'af-selecting'
          )}
          onPointerDown={handleCanvasPointerDown}
          {...marquee.handlers}
        >
          <div>
          {workflow.steps.length === 0 ? (
            <div className="mx-auto flex flex-col items-center px-4 py-[clamp(36px,16vh,160px)] text-center">
              <div className="mb-4 rounded-2xl bg-blue-50 p-3 text-blue-600"><Layers size={23}/></div>
              <h3 className="text-base font-semibold text-slate-900">{tr('添加第一个步骤', 'Add your first step')}</h3>
              <p className="mt-1.5 text-[13px] text-slate-500">
                {tr('录制一次实际操作，或从动作列表中选择。', 'Record what you do or choose an action from the list.')}
              </p>
              <div className="mt-5 flex flex-wrap items-center justify-center gap-2.5">
                {recordButton}
                <ActionPickerPopover
                  title={tr('选择第一步动作', 'Choose the first action')}
                  onSelect={(t) => callbacks.onInsertAt(null, null, t)}
                  trigger={
                    <Button variant="outline">
                      <Plus size={15}/>{tr('手动添加步骤', 'Add a step manually')}
                    </Button>
                  }
                />
              </div>
              {(canUndo || canRedo) && <div className="flex gap-1 mt-4">
                {canUndo && <Button variant="ghost" size="sm" onClick={onUndo}><Undo2 size={14}/>{tr('撤销', 'Undo')}</Button>}
                {canRedo && <Button variant="ghost" size="sm" onClick={onRedo}><Redo2 size={14}/>{tr('重做', 'Redo')}</Button>}
              </div>}
            </div>
          ) : (
            <div className="af-flow-list relative isolate mb-8" data-pack-mode={packMode || undefined}>
              <BranchGuides rows={flowRows} trail={trail} hovered={activeBranch} interactive={!dragging && !packMode}
                onHover={setHoveredBranch} onLocate={locateStep}/>
              <div className="af-flow-start select-none" style={{ paddingLeft: flowInset(0) }}>
                <Play size={11} fill="currentColor" strokeWidth={1.5}/>{tr('开始', 'Start')}
              </div>

              {flowRows.map((row) => {
                if (row.kind === 'step') {
                  const isFresh = newlyRecordedIds?.has(row.step.id)
                  return (
                    <div key={row.key} className={cn(isFresh && 'af-new-step')}>
                    <StepNodeCard
                      rowKey={row.key}
                      step={row.step}
                      index={row.index}
                      siblingCount={row.siblingCount}
                      depth={row.depth}
                      scope={row.scope}
                      body={row.body}
                      onPath={!!row.body && connected(row.body.key)}
                      connected={!!row.scope && (activeBranch === row.scope.key || trail.get(row.scope.key)?.child === row.key)}
                      lineNumber={row.lineNumber}
                      parentId={row.parentId}
                      branch={row.branch}
                      hasChildrenOpen={row.hasChildrenOpen}
                      isReadOnlySubWf={row.isReadOnlySubWf}
                      subWorkflowId={row.subWorkflowId}
                      subWorkflowName={row.subWorkflowName}
                      isCollapsed={effectiveCollapsedIds.has(row.key)}
                      selected={selectedStepId === row.step.id}
                      codeHovered={hoveredCodeStepId === row.step.id}
                      st={stepStates[row.step.id]}
                      diagnostics={diagnosticsByStep[row.step.id]}
                      allWorkflows={allWorkflows}
                      compact={compact}
                      searchQuery={searchQuery}
                      searchActive={activeMatchId === row.step.id}
                      packMode={packMode}
                      packed={packIds.has(row.step.id)}
                      dragging={dragging}
                      dimmed={dimmed.has(row.step.id)}
                      callbacks={fullCallbacks}
                    />
                    </div>
                  )
                }

                if (row.kind === 'branch_header') {
                  if (row.inline) return <div key={row.key} className="af-branch-header is-inline" aria-hidden />
                  const laneKey = `${row.parentStep.id}:${row.branch}`
                  const isLaneDrop = !row.isDashed && dropTarget?.laneKey === laneKey
                  const isDimmed = dimmed.has(row.parentStep.id)
                  return (
                    <div key={row.key} data-current={connected(row.key)}
                      className={cn('af-branch-header flex items-center select-none', isDimmed && 'opacity-40')}
                      style={{ paddingLeft: branchLeft(row.depth), color: row.railColor }}
                      data-drop-lane={!row.isDashed ? laneKey : undefined}
                      data-drop-parent={!row.isDashed ? row.parentStep.id : undefined}
                      data-drop-branch={!row.isDashed ? row.branch : undefined}>
                      <div className={cn('af-branch-bar flex items-center gap-1.5 min-w-0 rounded-md',
                        isLaneDrop && 'bg-blue-50 ring-1 ring-blue-300')}>
                        {!row.isDashed && row.count > 0 && !packMode && !dragging ? (
                          <button type="button" className="af-branch-fold" aria-expanded={!row.folded}
                            title={`${row.folded ? '展开' : '折叠'}「${row.label}」`}
                            aria-label={`${row.folded ? '展开' : '折叠'}「${row.label}」`}
                            onClick={() => {
                              if (!row.folded && selectedStepId && branchTrail(flowRows, selectedStepId).has(row.key)) callbacks.onSelectStep(row.parentStep.id)
                              handleToggleCollapse(row.key)
                            }}>
                            {row.folded ? <ChevronRight size={14}/> : <ChevronDown size={14}/>}
                          </button>
                        ) : <span className="af-branch-fold"><CornerDownRight size={13}/></span>}
                        {!row.isDashed && row.count > 0 && !packMode && !dragging && (row.branch === 'children' ? <Check size={13}/> : <CornerDownRight size={13}/>)}
                        {row.isDashed || packMode || dragging
                          ? <span className="af-branch-label truncate">{row.label}</span>
                          : <button type="button" className="af-branch-label truncate"
                            title={`定位到「${row.parentStep.name}」`}
                            onClick={() => locateStep(row.parentStep.id)}>
                            {row.label}
                          </button>}
                        {row.count > 0 && <span className="af-branch-count tabular-nums whitespace-nowrap">{row.count} {tr('步', 'steps')}</span>}
                        {row.folded && !packMode && <HiddenBreakpoints ids={collectBreakpoints(row.parentStep[row.branch])}
                          onJump={locateStep} />}
                        {row.isDashed && row.subWorkflowId && !packMode ? (
                          <button type="button" onClick={() => callbacks.onOpenSubWorkflow?.(row.subWorkflowId!)}
                            className="af-branch-action" title={`进入编辑「${row.subWorkflowName}」`} aria-label="进入组件">
                            <ArrowUpRight size={14}/>
                          </button>
                        ) : !row.isDashed && !packMode && row.count > 0 ? (
                          <ActionPickerPopover
                            title={`向「${row.label}」添加步骤`}
                            onSelect={t => {
                              if (collapsedIds.has(row.key)) handleToggleCollapse(row.key)
                              callbacks.onInsertAt(row.parentStep.id, row.branch, t)
                            }}
                            trigger={<button type="button" className="af-branch-action"
                              title={`向「${row.label}」添加步骤`} aria-label={`向「${row.label}」添加步骤`}>
                              <Plus size={14}/>
                            </button>}
                          />
                        ) : null}
                      </div>
                    </div>
                  )
                }

                if (row.kind === 'branch_empty') {
                  const laneKey = `${row.parentStep.id}:${row.branch}:empty`
                  const isLaneDrop = !row.isDashed && dropTarget?.laneKey === laneKey
                  return (
                    <div key={row.key} className={cn('relative flex items-center h-9', dimmed.has(row.parentStep.id) && 'opacity-40')}
                      style={{ paddingLeft: flowInset(row.depth) }}
                      data-drop-lane={!row.isDashed ? laneKey : undefined}
                      data-drop-parent={!row.isDashed ? row.parentStep.id : undefined}
                      data-drop-branch={!row.isDashed ? row.branch : undefined}>
                      <span className="af-branch-elbow" aria-hidden style={{ left: branchLeft(row.depth), width: 22, color: row.railColor }}/>
                      {row.isDashed || packMode || dragging ? (
                        <span className={cn('flex-1 border border-dashed rounded-md text-[11px] px-2 py-1.5',
                          isLaneDrop ? 'border-blue-400 text-blue-700 bg-blue-50' : 'border-slate-200 text-slate-500')}>
                          {isLaneDrop ? '松开放入' : dragging && !row.isDashed ? '拖入步骤' : '暂无步骤'}
                        </span>
                      ) : (
                        <ActionPickerPopover title="添加分支步骤"
                          onSelect={t => callbacks.onInsertAt(row.parentStep.id, row.branch, t)}
                          trigger={<button type="button" className="af-add-step" aria-label={`向「${row.parentStep.name}」添加步骤`}>
                            <Plus size={14}/>{row.label}
                          </button>}/>
                      )}
                    </div>
                  )
                }

                const elseTarget = row.showAddElse && dragging ? `${row.parentStep.id}:else_children` : undefined
                return (
                  <div key={row.key} data-drop-lane={elseTarget}
                    data-drop-parent={elseTarget && row.parentStep.id}
                    data-drop-branch={elseTarget && 'else_children'}
                    className={cn('af-branch-footer relative flex items-center select-none', row.showAddElse || row.isLoop ? 'h-6' : 'h-1')}
                    style={{ paddingLeft: `calc(${branchLeft(row.depth)} + 26px)`, color: row.railColor }}>
                    {(row.isLoop || row.showAddElse) && <span aria-hidden className="af-branch-elbow"
                      style={{ left: branchLeft(row.depth), width: 22, color: row.railColor }}/>}
                    {row.isLoop && <button type="button" disabled={row.isDashed || packMode}
                      className="af-loop-return" title={`返回「${row.parentStep.name}」`} onClick={() => locateStep(row.parentStep.id)}>
                      <RotateCw size={12}/>{tr('下一轮', 'Next iteration')}</button>}
                    {elseTarget ? (
                      <span className={cn('text-[11px] px-1.5 py-0.5 rounded-md',
                        dropTarget?.laneKey === elseTarget ? 'bg-blue-50 text-blue-700 ring-1 ring-blue-300' : 'text-slate-500')}>
                        {row.parentStep.type === 'try_catch'
                          ? (dropTarget?.laneKey === elseTarget ? '松开放入异常补偿分支' : '拖入异常补偿分支')
                          : row.parentStep.type === 'switch_case'
                          ? (dropTarget?.laneKey === elseTarget ? '松开放入默认兜底分支' : '拖入默认兜底分支')
                          : (dropTarget?.laneKey === elseTarget ? '松开放入否则分支' : '拖入否则分支')}
                      </span>
                    ) : row.showAddElse && !packMode && (
                      <ActionPickerPopover
                        title={row.parentStep.type === 'try_catch' ? '添加异常补偿分支' : row.parentStep.type === 'switch_case' ? '添加默认兜底分支' : '添加否则分支'}
                        onSelect={t => callbacks.onInsertAt(row.parentStep.id, 'else_children', t)}
                        trigger={<button type="button" className={cn('inline-flex gap-1 items-center rounded-md px-1 py-0.5 text-[11px] text-slate-500',
                          row.parentStep.type === 'try_catch' ? 'hover:bg-rose-50 hover:text-rose-800'
                          : row.parentStep.type === 'switch_case' ? 'hover:bg-slate-100 hover:text-slate-800'
                          : 'hover:bg-amber-50 hover:text-amber-800')}
                          aria-label={row.parentStep.type === 'try_catch' ? '添加异常补偿分支' : row.parentStep.type === 'switch_case' ? '添加默认兜底分支' : '添加否则分支'}>
                          <Plus size={12}/>{row.parentStep.type === 'try_catch' ? '异常补偿' : row.parentStep.type === 'switch_case' ? '默认兜底' : '否则'}
                        </button>}/>
                    )}
                  </div>
                )
              })}

              <div className="flex items-center h-10" data-drop-end="1"
                style={{ paddingLeft: flowInset(0) }}>
                <div className="flex-1 flex items-center gap-1.5 flex-wrap" data-drop-body>
                  {!packMode && <ActionPickerPopover
                    title={tr('在流程末尾追加新步骤', 'Append a step')}
                    onSelect={t => callbacks.onInsertAt(null, null, t)}
                    trigger={<button type="button" className="af-add-step">
                      <Plus size={14}/>{tr('追加步骤', 'Add a step')}
                    </button>}/>
                  }
                </div>
              </div>
            </div>
          )}
          </div>

          {/* 统一插入指示线：单选/多选同一套，位置来自几何槽位（内容坐标系，随滚动稳定） */}
          {dropTarget && !dropTarget.laneKey && (
            <div
              className="pointer-events-none absolute z-30 flex items-center"
              style={{ top: dropTarget.y - 1, left: dropTarget.left, width: dropTarget.width }}
            >
              <span className="w-2 h-2 rounded-full bg-[#2563eb] ring-2 ring-white -ml-1 shrink-0" />
              <span className="flex-1 h-[2px] rounded-full bg-[#2563eb] shadow-[0_0_0_1px_rgba(37,99,235,0.18)]" />
            </div>
          )}

          <div ref={marquee.box} hidden aria-hidden className="af-marquee pointer-events-none absolute top-0 left-0 z-30 rounded border border-blue-500/70 bg-blue-500/[.06]"/>
        </div>
      </div>

      {/* 跟随指针的轻量拖拽浮标：浅色卡片 + 多选堆叠层（rAF 直接改 transform，不触发重渲染） */}
      {dragging && (
        <div
          ref={ghostRef}
          className="pointer-events-none fixed left-0 top-0 z-50 will-change-transform"
          style={{
            transform: `translate3d(${Math.round(pointerRef.current.x + 14)}px, ${Math.round(
              pointerRef.current.y + 12
            )}px, 0)`,
          }}
        >
          <div className="relative">
            {draggedStepIds.length > 2 && (
              <span className="absolute left-0 top-0 h-8 w-full translate-x-[6px] translate-y-[6px] rounded-lg bg-white/70 border border-[#e6e8ef]" />
            )}
            {draggedStepIds.length > 1 && (
              <span className="absolute left-0 top-0 h-8 w-full translate-x-[3px] translate-y-[3px] rounded-lg bg-white/90 border border-[#e2e5ee]" />
            )}
            <div className="relative inline-flex items-center gap-1.5 h-8 px-2.5 rounded-lg bg-white border border-[#dfe3ec] shadow-[0_12px_28px_-14px_rgba(15,23,42,0.35)]">
              <GripVertical className="w-3.5 h-3.5 text-[#94a3b8] shrink-0" />
              <span className="max-w-[220px] truncate text-[11.5px] font-medium text-[#18181b]">
                {dragPrimaryName}
              </span>
              {draggedStepIds.length > 1 && (
                <span className="ml-0.5 inline-flex items-center justify-center min-w-[18px] h-[18px] px-1 rounded-full bg-[#f4f5f8] border border-[#e6e8ef] font-mono text-[10px] font-semibold text-[#52525b] leading-none shrink-0">
                  {draggedStepIds.length}
                </span>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
