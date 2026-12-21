import type { Workflow, WorkflowStep } from '../../types'
import { ACTION_MAP, getStepPresentation } from '../../constants/actions'
import { getStepAccent } from './stepRegistry'

export type BranchKey = 'children' | 'else_children'

export interface StepLocation {
  parentId: string | null
  branch: BranchKey | null
  index: number
}

export interface CodeStepRange {
  stepId: string
  headerLine: number
  startLine: number
  endLine: number
  indent: number
  seq: number
  hasBreakpoint: boolean
  isDisabled: boolean
  title: string
}

/** Matches `# [1] [断点] [已禁用] 名称  @af:step_xxx` emitted by backend code_sync.py */
export const STEP_HEADER_RE = /^(\s*)#\s*\[(\d+)\]\s*((?:\[(?:断点|已禁用)\]\s*)*)(.*?)\s+@af:([A-Za-z0-9_-]+)\s*$/

export function makeStepId(): string {
  return `step_${Math.random().toString(36).slice(2, 10)}`
}

export function cloneStepDeep(step: WorkflowStep, renameRoot = false): WorkflowStep {
  const cloned: WorkflowStep = JSON.parse(JSON.stringify(step))
  const assignFreshIds = (node: WorkflowStep, isRoot: boolean): WorkflowStep => ({
    ...node,
    id: makeStepId(),
    name: isRoot && renameRoot ? `${node.name} (副本)` : node.name,
    children: (node.children || []).map((c) => assignFreshIds(c, false)),
    else_children: (node.else_children || []).map((c) => assignFreshIds(c, false)),
  })
  return assignFreshIds(cloned, true)
}

export function updateStepInTree(
  steps: WorkflowStep[],
  targetId: string,
  updater: (s: WorkflowStep) => WorkflowStep
): WorkflowStep[] {
  for (let i = 0; i < steps.length; i++) {
    const step = steps[i]
    let next = step
    if (step.id === targetId) {
      next = updater(step)
    } else {
      for (const key of ['children', 'else_children'] as const) {
        const branch = step[key]
        if (!branch?.length) continue
        const updated = updateStepInTree(branch, targetId, updater)
        if (updated !== branch) {
          next = { ...step, [key]: updated }
          break
        }
      }
    }
    if (next !== step) {
      const result = steps.slice()
      result[i] = next
      return result
    }
  }
  return steps
}

export function deleteStepInTree(steps: WorkflowStep[], targetId: string): WorkflowStep[] {
  return deleteManyStepsInTree(steps, new Set([targetId]))
}

export function deleteManyStepsInTree(steps: WorkflowStep[], idSet: Set<string>): WorkflowStep[] {
  return steps
    .filter((s) => !idSet.has(s.id))
    .map((s) => ({
      ...s,
      children: s.children?.length ? deleteManyStepsInTree(s.children, idSet) : [],
      else_children: s.else_children?.length ? deleteManyStepsInTree(s.else_children, idSet) : [],
    }))
}

/** Visit both branches in document order. Return false to skip an entire subtree. */
function visitSteps(steps: WorkflowStep[], visit: (step: WorkflowStep) => boolean | void): number {
  let count = 0
  for (const step of steps) {
    count++
    if (visit(step) === false) continue
    if (step.children?.length) count += visitSteps(step.children, visit)
    if (step.else_children?.length) count += visitSteps(step.else_children, visit)
  }
  return count
}

function collectIds(steps: WorkflowStep[], include: (step: WorkflowStep) => boolean): string[] {
  const ids: string[] = []
  visitSteps(steps, step => {
    if (include(step)) ids.push(step.id)
  })
  return ids
}

export function collectAllStepIds(steps: WorkflowStep[]): string[] {
  return collectIds(steps, () => true)
}

/** 对树中每个步骤（含任意嵌套层级）应用更新 */
export function mapStepsInTree(
  steps: WorkflowStep[],
  updater: (s: WorkflowStep) => WorkflowStep
): WorkflowStep[] {
  return steps.map((s) => {
    const next = updater(s)
    return {
      ...next,
      children: next.children?.length ? mapStepsInTree(next.children, updater) : next.children,
      else_children: next.else_children?.length ? mapStepsInTree(next.else_children, updater) : next.else_children,
    }
  })
}

/**
 * 找到同时包含所有选中步骤的那一层列表（同一父级/分支）。
 * 选中步骤跨层级时返回 null —— 打包只能在同级内完成。
 */
export function findCommonSelectionList(
  steps: WorkflowStep[],
  idSet: Set<string>
): { list: WorkflowStep[]; parentId: string | null; branch: BranchKey | null; indices: number[] } | null {
  if (idSet.size === 0) return null
  const examine = (
    list: WorkflowStep[],
    parentId: string | null,
    branch: BranchKey | null
  ): { list: WorkflowStep[]; parentId: string | null; branch: BranchKey | null; indices: number[] } | null => {
    const indices = list.reduce<number[]>((acc, s, i) => {
      if (idSet.has(s.id)) acc.push(i)
      return acc
    }, [])
    if (indices.length === idSet.size) return { list, parentId, branch, indices }
    for (const s of list) {
      if (s.children?.length) {
        const found = examine(s.children, s.id, 'children')
        if (found) return found
      }
      if (s.else_children?.length) {
        const found = examine(s.else_children, s.id, 'else_children')
        if (found) return found
      }
    }
    return null
  }
  return examine(steps, null, null)
}

export function findStepInTree(steps: WorkflowStep[], targetId: string): WorkflowStep | null {
  for (const s of steps) {
    if (s.id === targetId) return s
    if (s.children?.length) {
      const c1 = findStepInTree(s.children, targetId)
      if (c1) return c1
    }
    if (s.else_children?.length) {
      const c2 = findStepInTree(s.else_children, targetId)
      if (c2) return c2
    }
  }
  return null
}

export function findStepLocation(
  steps: WorkflowStep[],
  targetId: string,
  parentId: string | null = null,
  branch: BranchKey | null = null
): StepLocation | null {
  for (let i = 0; i < steps.length; i++) {
    const s = steps[i]
    if (s.id === targetId) return { parentId, branch, index: i }
    if (s.children?.length) {
      const loc = findStepLocation(s.children, targetId, s.id, 'children')
      if (loc) return loc
    }
    if (s.else_children?.length) {
      const loc = findStepLocation(s.else_children, targetId, s.id, 'else_children')
      if (loc) return loc
    }
  }
  return null
}

export interface BreadcrumbItem {
  step: WorkflowStep
  branchFromParent?: BranchKey | null
}

export function findStepBreadcrumb(
  steps: WorkflowStep[],
  targetId: string,
  branchFromParent: BranchKey | null = null
): BreadcrumbItem[] | null {
  for (const s of steps) {
    if (s.id === targetId) return [{ step: s, branchFromParent }]
    if (s.children?.length) {
      const sub = findStepBreadcrumb(s.children, targetId, 'children')
      if (sub) return [{ step: s, branchFromParent }, ...sub]
    }
    if (s.else_children?.length) {
      const sub = findStepBreadcrumb(s.else_children, targetId, 'else_children')
      if (sub) return [{ step: s, branchFromParent }, ...sub]
    }
  }
  return null
}

export function isDescendantOf(steps: WorkflowStep[], ancestorId: string, candidateId: string): boolean {
  if (ancestorId === candidateId) return true
  const ancestor = findStepInTree(steps, ancestorId)
  if (!ancestor) return false
  return !!findStepInTree([...(ancestor.children || []), ...(ancestor.else_children || [])], candidateId)
}

export function addChildStepInTree(
  steps: WorkflowStep[],
  parentId: string,
  branch: BranchKey,
  newStep: WorkflowStep,
  index?: number
): WorkflowStep[] {
  return steps.map((s) => {
    if (s.id === parentId) {
      const list = [...(s[branch] || [])]
      if (index !== undefined && index >= 0 && index <= list.length) {
        list.splice(index, 0, newStep)
      } else {
        list.push(newStep)
      }
      return { ...s, [branch]: list }
    }
    return {
      ...s,
      children: s.children?.length ? addChildStepInTree(s.children, parentId, branch, newStep, index) : [],
      else_children: s.else_children?.length ? addChildStepInTree(s.else_children, parentId, branch, newStep, index) : [],
    }
  })
}

export function insertStepAtLocation(
  steps: WorkflowStep[],
  parentId: string | null,
  branch: BranchKey | null,
  newStep: WorkflowStep,
  index?: number
): WorkflowStep[] {
  if (!parentId || !branch) {
    const arr = [...steps]
    if (index !== undefined && index >= 0 && index <= arr.length) {
      arr.splice(index, 0, newStep)
    } else {
      arr.push(newStep)
    }
    return arr
  }
  return addChildStepInTree(steps, parentId, branch, newStep, index)
}

/**
 * Unified tree drag-and-drop relocation: moves `draggedId` to `(targetParentId, targetBranch, targetIndex)`.
 * Safely rejects drops onto self or own descendants, and adjusts index when moving within the same list.
 */
export function moveStepToLocation(
  steps: WorkflowStep[],
  draggedId: string,
  targetParentId: string | null,
  targetBranch: BranchKey | null,
  targetIndex: number
): WorkflowStep[] {
  if (targetParentId && isDescendantOf(steps, draggedId, targetParentId)) {
    return steps
  }
  const sourceLoc = findStepLocation(steps, draggedId)
  const draggedStep = findStepInTree(steps, draggedId)
  if (!sourceLoc || !draggedStep) return steps

  const sameList = sourceLoc.parentId === targetParentId && sourceLoc.branch === targetBranch
  let insertIdx = targetIndex
  if (sameList) {
    if (sourceLoc.index === targetIndex || sourceLoc.index + 1 === targetIndex) {
      return steps
    }
    if (sourceLoc.index < targetIndex) {
      insertIdx = targetIndex - 1
    }
  }

  const withoutDragged = deleteStepInTree(steps, draggedId)
  return insertStepAtLocation(withoutDragged, targetParentId, targetBranch, draggedStep, insertIdx)
}

/** 批量移动：把多个步骤（含跨父级）整体搬到目标位置，保持相对顺序 */
export function moveStepsToLocation(
  steps: WorkflowStep[],
  draggedIds: string[],
  targetParentId: string | null,
  targetBranch: BranchKey | null,
  targetIndex: number
): WorkflowStep[] {
  const idSet = new Set(draggedIds)
  if (idSet.size === 0) return steps
  // 目标位于被拖动的子树内 → 非法
  for (const id of draggedIds) {
    if (targetParentId && (targetParentId === id || isDescendantOf(steps, id, targetParentId))) {
      return steps
    }
  }
  // 文档顺序收集；命中祖先时不再深入，避免父子重复移动
  const picked: WorkflowStep[] = []
  visitSteps(steps, step => {
    if (!idSet.has(step.id)) return
    picked.push(step)
    return false
  })
  if (picked.length === 0) return steps

  // 同列表内移动时修正插入位置（原位置在目标之前的元素被移除后整体前移）
  let insertIdx = targetIndex
  for (const p of picked) {
    const loc = findStepLocation(steps, p.id)
    if (loc && loc.parentId === targetParentId && loc.branch === targetBranch && loc.index < targetIndex) {
      insertIdx--
    }
  }
  insertIdx = Math.max(0, insertIdx)

  let next = deleteManyStepsInTree(steps, new Set(picked.map((p) => p.id)))
  for (const p of picked) {
    next = insertStepAtLocation(next, targetParentId, targetBranch, p, insertIdx)
    insertIdx++
  }
  return next
}

export function moveStepRelative(steps: WorkflowStep[], targetId: string, dir: -1 | 1): WorkflowStep[] {  const loc = findStepLocation(steps, targetId)
  if (!loc) return steps
  const list =
    !loc.parentId || !loc.branch
      ? steps
      : findStepInTree(steps, loc.parentId)?.[loc.branch] || []
  const next = loc.index + dir
  if (next < 0 || next >= list.length) return steps

  const reorder = (arr: WorkflowStep[]) => {
    const copy = [...arr]
    const [item] = copy.splice(loc.index, 1)
    copy.splice(next, 0, item)
    return copy
  }

  if (!loc.parentId || !loc.branch) return reorder(steps)
  return updateStepInTree(steps, loc.parentId, (s) => ({
    ...s,
    [loc.branch!]: reorder(s[loc.branch!] || []),
  }))
}

export function duplicateStepInTree(steps: WorkflowStep[], targetId: string): { steps: WorkflowStep[]; newId: string } | null {
  const loc = findStepLocation(steps, targetId)
  const found = findStepInTree(steps, targetId)
  if (!loc || !found) return null
  const cloned = cloneStepDeep(found, true)
  const nextSteps = insertStepAtLocation(steps, loc.parentId, loc.branch, cloned, loc.index + 1)
  return { steps: nextSteps, newId: cloned.id }
}

export function countAllSteps(steps: WorkflowStep[]): number {
  return visitSteps(steps, () => {})
}

export function collectContainerIds(steps: WorkflowStep[]): string[] {
  return collectIds(steps, step => getStepPresentation(step.type) === 'container')
}

export function flattenVisibleStepIds(
  steps: WorkflowStep[],
  collapsedIds: Set<string>,
  hideWaits: boolean
): string[] {
  const out: string[] = []
  visitSteps(steps, step => {
    const tier = getStepPresentation(step.type)
    if (!hideWaits || tier !== 'connector') out.push(step.id)
    return tier === 'container' && !collapsedIds.has(step.id)
  })
  return out
}

export function stepMatchesQuery(step: WorkflowStep, query: string): boolean {
  const q = query.trim().toLowerCase()
  if (!q) return true
  if (step.name.toLowerCase().includes(q)) return true
  if (step.type.toLowerCase().includes(q)) return true
  if (step.comment && step.comment.toLowerCase().includes(q)) return true
  const paramsStr = JSON.stringify(step.params || {}).toLowerCase()
  if (paramsStr.includes(q)) return true
  return false
}

export function subtreeHasMatch(step: WorkflowStep, query: string): boolean {
  if (stepMatchesQuery(step, query)) return true
  if (step.children?.some((c) => subtreeHasMatch(c, query))) return true
  if (step.else_children?.some((c) => subtreeHasMatch(c, query))) return true
  return false
}

/**
 * Parses rendered AutoForge Python code into precise line ranges for every `@af:<step_id>` block.
 * Enables bidirectional Steps <-> Code cursor/selection/execution highlighting and scrolling.
 */
export function parseCodeStepRanges(code: string): Map<string, CodeStepRange> {
  const lines = code.split('\n')
  const headers: Array<{
    stepId: string
    lineIdx: number
    indent: number
    seq: number
    hasBreakpoint: boolean
    isDisabled: boolean
    title: string
  }> = []

  for (let i = 0; i < lines.length; i++) {
    const m = lines[i].match(STEP_HEADER_RE)
    if (!m) continue
    const indent = m[1].length
    const seq = Number(m[2])
    const flags = m[3] || ''
    const title = (m[4] || '').trim()
    const stepId = m[5]
    headers.push({
      stepId,
      lineIdx: i,
      indent,
      seq,
      hasBreakpoint: flags.includes('断点'),
      isDisabled: flags.includes('已禁用'),
      title,
    })
  }

  const map = new Map<string, CodeStepRange>()

  for (let h = 0; h < headers.length; h++) {
    const cur = headers[h]
    const startIdx = cur.lineIdx
    let endIdx = startIdx

    // Scan forward until another statement/header at indent <= cur.indent (allowing `else:` at same indent)
    let seenCodeAtIndent = false
    for (let j = startIdx + 1; j < lines.length; j++) {
      const raw = lines[j]
      const trimmed = raw.trim()
      if (!trimmed) {
        continue
      }
      const lineIndent = raw.length - raw.trimStart().length

      // Another step header at same or outer indentation terminates this block
      if (STEP_HEADER_RE.test(raw) && lineIndent <= cur.indent) {
        break
      }

      if (lineIndent < cur.indent) {
        break
      }

      if (lineIndent === cur.indent) {
        if (cur.isDisabled) {
          // Disabled step renders commented lines directly below header
          if (trimmed.startsWith('#')) {
            endIdx = j
            continue
          }
          break
        }
        if (trimmed.startsWith('else:') || trimmed.startsWith('elif ')) {
          endIdx = j
          continue
        }
        // First top-level statement belonging to this step (or multi-line statements before next blank/header)
        if (!seenCodeAtIndent) {
          seenCodeAtIndent = true
          endIdx = j
          continue
        }
        // If there was a blank line before this same-indent line and it's not part of a chained stmt,
        // check if another header didn't appear — keep contiguous lines belonging to this step (e.g. `python_script`).
        endIdx = j
        continue
      }

      // Deeper indentation belongs to this block (nested children / multiline body)
      endIdx = j
    }

    map.set(cur.stepId, {
      stepId: cur.stepId,
      headerLine: startIdx + 1,
      startLine: startIdx + 1,
      endLine: endIdx + 1,
      indent: cur.indent,
      seq: cur.seq,
      hasBreakpoint: cur.hasBreakpoint,
      isDisabled: cur.isDisabled,
      title: cur.title,
    })
  }

  return map
}

/**
 * Given a 1-based cursor line in Monaco, returns the innermost (deepest) owning `CodeStepRange`.
 */
export function findStepAtCodeLine(ranges: Map<string, CodeStepRange>, lineNumber: number): CodeStepRange | null {
  let best: CodeStepRange | null = null
  for (const r of ranges.values()) {
    if (lineNumber >= r.startLine && lineNumber <= r.endLine) {
      if (
        !best ||
        r.indent > best.indent ||
        (r.indent === best.indent && r.endLine - r.startLine < best.endLine - best.startLine)
      ) {
        best = r
      }
    }
  }
  return best
}

// =========================================================================
// Flat Git-Branch Graph Model (Zero Nested Card Width Shrinkage!)
// =========================================================================

/** Simplified ancestor descriptor used by the sticky parent-chain header */
export interface FlowAncestor {
  id: string
  name: string
  type: string
  track: number
  color: string
}

export type FlowRow =
  | {
      kind: 'step'
      key: string
      step: WorkflowStep
      index: number
      siblingCount: number
      depth: number
      track: number
      parentId: string | null
      branch: BranchKey | null
      lineNumber?: number
      railColor: string
      hasChildrenOpen: boolean
      ancestors: FlowAncestor[]
      isReadOnlySubWf?: boolean
      subWorkflowId?: string
      subWorkflowName?: string
      isDashed?: boolean
    }
  | {
      kind: 'branch_header'
      key: string
      parentStep: WorkflowStep
      branch: BranchKey
      label: string
      count: number
      depth: number
      fromTrack: number
      toTrack: number
      railColor: string
      isDashed?: boolean
      subWorkflowId?: string
      subWorkflowName?: string
    }
  | {
      kind: 'branch_empty'
      key: string
      parentStep: WorkflowStep
      branch: BranchKey
      label: string
      depth: number
      track: number
      railColor: string
      isDashed?: boolean
    }
  | {
      kind: 'branch_footer'
      key: string
      parentStep: WorkflowStep
      branch: BranchKey
      isLoop: boolean
      showAddElse?: boolean
      depth: number
      fromTrack: number
      toTrack: number
      railColor: string
      isDashed?: boolean
      subWorkflowId?: string
      subWorkflowName?: string
    }

export interface FoldedChildSummary {
  total: number
  thenCount: number
  elseCount: number
  nestedContainers: number
  dotColors: string[]
}

export function collectFoldedSummary(step: WorkflowStep): FoldedChildSummary {
  let nestedContainers = 0
  const dotColors: string[] = []
  const summarize = (step: WorkflowStep) => {
    const tier = getStepPresentation(step.type)
    if (tier === 'container') nestedContainers++
    if (tier !== 'connector' && dotColors.length < 6) dotColors.push(getStepAccent(step.type).railHex)
  }
  const thenCount = visitSteps(step.children || [], summarize)
  const elseCount = visitSteps(step.else_children || [], summarize)
  return { total: thenCount + elseCount, thenCount, elseCount, nestedContainers, dotColors }
}

export function countWorkflowReferences(workflows: Workflow[]): Record<string, number> {
  const counts: Record<string, number> = {}
  for (const wf of workflows) {
    visitSteps(wf.steps || [], step => {
      if (step.type !== 'call_workflow' || !step.params?.workflow_id) return
      const id = String(step.params.workflow_id)
      counts[id] = (counts[id] || 0) + 1
    })
  }
  return counts
}

export interface BuildFlowRowsOptions {
  steps: WorkflowStep[]
  collapsedIds: Set<string>
  expandedSubWfStepIds: Set<string>
  allWorkflows: Workflow[]
  currentWorkflowId: string
  dragging: boolean
}

export function buildFlattenedFlowRows({
  steps,
  collapsedIds,
  expandedSubWfStepIds,
  allWorkflows,
  currentWorkflowId,
  dragging,
}: BuildFlowRowsOptions): { rows: FlowRow[] } {
  const rows: FlowRow[] = []
  const wfById = new Map(allWorkflows.map((w) => [w.id, w]))

  // One track per nesting level — no clamping, so every ancestor keeps its own rail.
  const lineNumbers = new Map(collectAllStepIds(steps).map((id, i) => [id, i + 1]))
  const trackForDepth = (d: number) => d

  const walkList = (
    list: WorkflowStep[],
    depth: number,
    parentId: string | null,
    branch: BranchKey | null,
    railColor: string,
    ancestors: FlowAncestor[],
    readOnlyCtx?: { subWorkflowId: string; subWorkflowName: string; callerId: string }
  ) => {
    const ownTrack = trackForDepth(depth)


    for (let i = 0; i < list.length; i++) {
      const step = list[i]
      const tier = getStepPresentation(step.type)
      const def = ACTION_MAP[step.type]
      const isContainer = tier === 'container'
      const rowKey = readOnlyCtx ? `ro:${readOnlyCtx.callerId}:${step.id}:${i}` : step.id
      const isCollapsed = collapsedIds.has(rowKey)

      // Check inline sub-workflow peek expansion
      const targetSubWfId = step.type === 'call_workflow' ? String(step.params?.workflow_id || '') : ''
      const targetSubWf = targetSubWfId ? wfById.get(targetSubWfId) : undefined
      const isSubWfExpanded =
        step.type === 'call_workflow' &&
        !readOnlyCtx &&
        !!targetSubWf &&
        targetSubWf.id !== currentWorkflowId &&
        expandedSubWfStepIds.has(step.id)

      const hasChildrenOpen = (isContainer && !isCollapsed) || isSubWfExpanded

      rows.push({
        kind: 'step',
        key: rowKey,
        step,
        index: i,
        siblingCount: list.length,
        depth,
        track: ownTrack,
        parentId,
        branch,
        lineNumber: readOnlyCtx ? undefined : lineNumbers.get(step.id),
        railColor,
        hasChildrenOpen,
        ancestors,
        isReadOnlySubWf: !!readOnlyCtx,
        subWorkflowId: readOnlyCtx?.subWorkflowId,
        subWorkflowName: readOnlyCtx?.subWorkflowName,
        isDashed: !!readOnlyCtx,
      })

      // Unfurl container branches along crisp Git side-tracks
      if (isContainer && !isCollapsed && def?.hasChildren) {
        const childTrack = trackForDepth(depth + 1)

        const isIf = step.type === 'condition_if'
        const isLoop = step.type === 'loop' || step.type === 'loop_list'
        const primaryColor = isIf ? '#108168' : isLoop ? '#7956c7' : '#4e71bf'
        const primaryLabel = step.type === 'random_choice' ? '随机选择'
          : step.type === 'step_group' ? '顺序执行'
          : isIf ? '满足条件'
          : step.type === 'loop_list' ? (step.params?.click_before_children === false ? '卡内操作' : '逐项执行')
          : step.params?.loop_mode === 'data_pool' ? '逐条执行'
          : '每轮执行'

        const thenSteps = step.children || []
        const elseSteps = step.else_children || []
        const shouldRenderElse = !!def.hasElse && (elseSteps.length > 0 || (dragging && !readOnlyCtx))

        // Branch 1: THEN or Loop Body

        rows.push({
          kind: 'branch_header',
          key: `${step.id}:hdr:children:${readOnlyCtx?.callerId || ''}`,
          parentStep: step,
          branch: 'children',
          label: primaryLabel,
          count: thenSteps.length,
          depth: depth + 1,
          fromTrack: ownTrack,
          toTrack: childTrack,
          railColor: primaryColor,
          isDashed: !!readOnlyCtx,
        })

        if (thenSteps.length === 0) {
          rows.push({
            kind: 'branch_empty',
            key: `${step.id}:empty:children:${readOnlyCtx?.callerId || ''}`,
            parentStep: step,
            branch: 'children',
            label: readOnlyCtx ? '暂无步骤' : '添加步骤',
            depth: depth + 1,
            track: childTrack,
            railColor: primaryColor,
            isDashed: !!readOnlyCtx,
          })
        } else {
          walkList(
            thenSteps,
            depth + 1,
            step.id,
            'children',
            primaryColor,
            [...ancestors, { id: step.id, name: step.name, type: step.type, track: ownTrack, color: primaryColor }],
            readOnlyCtx
          )
        }

        rows.push({
          kind: 'branch_footer',
          key: `${step.id}:ftr:children:${readOnlyCtx?.callerId || ''}`,
          parentStep: step,
          branch: 'children',
          isLoop,
          showAddElse: !!def.hasElse && !shouldRenderElse && !readOnlyCtx,
          depth: depth + 1,
          fromTrack: childTrack,
          toTrack: ownTrack,
          railColor: primaryColor,
          isDashed: !!readOnlyCtx,
        })

        // Branch 2: ELSE (rendered cleanly when populated or dragging!)
        if (shouldRenderElse) {
          const elseColor = '#b46717'

          rows.push({
            kind: 'branch_header',
            key: `${step.id}:hdr:else:${readOnlyCtx?.callerId || ''}`,
            parentStep: step,
            branch: 'else_children',
            label: '否则',
            count: elseSteps.length,
            depth: depth + 1,
            fromTrack: ownTrack,
            toTrack: childTrack,
            railColor: elseColor,
            isDashed: !!readOnlyCtx,
          })

          if (elseSteps.length === 0) {
            rows.push({
              kind: 'branch_empty',
              key: `${step.id}:empty:else:${readOnlyCtx?.callerId || ''}`,
              parentStep: step,
              branch: 'else_children',
              label: '拖入步骤',
              depth: depth + 1,
              track: childTrack,
              railColor: elseColor,
              isDashed: !!readOnlyCtx,
            })
          } else {
            walkList(
              elseSteps,
              depth + 1,
              step.id,
              'else_children',
              elseColor,
              [...ancestors, { id: step.id, name: step.name, type: step.type, track: ownTrack, color: elseColor }],
              readOnlyCtx
            )
          }

          rows.push({
            kind: 'branch_footer',
            key: `${step.id}:ftr:else:${readOnlyCtx?.callerId || ''}`,
            parentStep: step,
            branch: 'else_children',
            isLoop: false,
            depth: depth + 1,
            fromTrack: childTrack,
            toTrack: ownTrack,
            railColor: elseColor,
            isDashed: !!readOnlyCtx,
          })
        }
      }

      // Unfurl inline Sub-Workflow Peek along a crisp dashed indigo Git branch!
      if (isSubWfExpanded && targetSubWf) {
        const subTrack = trackForDepth(depth + 1)
        const subColor = '#526bc0'
        const subSteps = targetSubWf.steps || []

        rows.push({
          kind: 'branch_header',
          key: `${step.id}:subwf:hdr`,
          parentStep: step,
          branch: 'children',
          label: `组件预览 · ${targetSubWf.name}`,
          count: countAllSteps(subSteps),
          depth: depth + 1,
          fromTrack: ownTrack,
          toTrack: subTrack,
          railColor: subColor,
          isDashed: true,
          subWorkflowId: targetSubWf.id,
          subWorkflowName: targetSubWf.name,
        })

        if (subSteps.length === 0) {
          rows.push({
            kind: 'branch_empty',
            key: `${step.id}:subwf:empty`,
            parentStep: step,
            branch: 'children',
            label: '暂无步骤',
            depth: depth + 1,
            track: subTrack,
            railColor: subColor,
            isDashed: true,
          })
        } else {
          walkList(
            subSteps,
            depth + 1,
            null,
            null,
            subColor,
            [...ancestors, { id: step.id, name: step.name, type: step.type, track: ownTrack, color: subColor }],
            {
              subWorkflowId: targetSubWf.id,
              subWorkflowName: targetSubWf.name,
              callerId: step.id,
            }
          )
        }

        rows.push({
          kind: 'branch_footer',
          key: `${step.id}:subwf:ftr`,
          parentStep: step,
          branch: 'children',
          isLoop: false,
          depth: depth + 1,
          fromTrack: subTrack,
          toTrack: ownTrack,
          railColor: subColor,
          isDashed: true,
          subWorkflowId: targetSubWf.id,
          subWorkflowName: targetSubWf.name,
        })
      }
    }
  }

  walkList(steps, 0, null, null, '#c5cede', [])
  return { rows }
}

export function applyDraft(
  steps: WorkflowStep[], draft: WorkflowStep[], targetId: string | null, replace: boolean
): WorkflowStep[] {
  if (!targetId && !replace) return [...steps, ...draft]
  const location = targetId && findStepLocation(steps, targetId)
  if (!location) throw new Error('选中步骤已变更，请重新选择')
  const { parentId, branch, index } = location
  const splice = (list: WorkflowStep[]) => [
    ...list.slice(0, replace ? index : index + 1), ...draft, ...list.slice(index + 1),
  ]
  if (!parentId || !branch) return splice(steps)
  return updateStepInTree(steps, parentId, parent => ({ ...parent, [branch]: splice(parent[branch]) }))
}

function plainFixedWait(step: WorkflowStep) {
  const p = step.params
  return step.enabled && step.type === 'wait' && p.smart_wait === false &&
    [p.min_ms, p.max_ms].every(v => v == null || v === '') &&
    Number.isSafeInteger(p.ms) && p.ms > 0 &&
    !step.comment && !step.breakpoint && !step.retry_count && !step.thumbnail &&
    (!step.on_error || step.on_error === 'fail') && !step.children.length && !step.else_children.length
}

function mergedDelay(step: WorkflowStep, next: WorkflowStep | undefined, defaultDelay: number) {
  if (!plainFixedWait(step) || !next?.enabled || next.breakpoint ||
      ['wait','loop','loop_list','condition_if','loop_control','random_choice','step_group'].includes(next.type)) return null
  const times = [step.delay_before_ms, step.params.ms, step.delay_after_ms ?? defaultDelay, next.delay_before_ms]
  if (!times.every(t => Number.isSafeInteger(t) && t >= 0)) return null
  const total = times.reduce((sum, t) => sum + t, 0)
  return Number.isSafeInteger(total) ? total : null
}

/** Plan a single undoable edit. Only copy branches that actually change. */
export function optimizeWaitSteps(steps: WorkflowStep[], defaultDelay: number, mode: 'merge' | 'smart') {
  let count = 0
  const focus = new Map<string, string>()
  function visit(list: WorkflowStep[]): WorkflowStep[] {
    const startCount = count
    const result: WorkflowStep[] = []
    // A smart wait looks ahead to its next enabled step. Removing a wait from
    // that chain would change the target it probes, even across disabled rows.
    const protectedWaits = new Set<string>()
    if (mode === 'merge') {
      let followsSmart = false
      for (const s of list) {
        if (!s.enabled) continue
        if (followsSmart && s.type === 'wait') protectedWaits.add(s.id)
        followsSmart = s.type === 'wait' && s.params.smart_wait !== false
      }
    }
    for (let i = list.length - 1; i >= 0; i--) {
      let step = list[i]
      if (step.enabled) {
        // Each candidate is independent. Only merge consecutive steps inside its own group.
        const children = !step.children.length ? step.children : step.type === 'random_choice'
          ? step.children.map(candidate => visit([candidate])[0])
          : visit(step.children)
        const else_children = step.else_children.length ? visit(step.else_children) : step.else_children
        if (children !== step.children || else_children !== step.else_children)
          step = { ...step, children, else_children }
        const next = result[result.length - 1]
        if (mode === 'merge') {
          const delay = protectedWaits.has(step.id) ? null : mergedDelay(step, next, defaultDelay)
          if (delay !== null) {
            count++
            focus.set(step.id, next.id)
            result[result.length - 1] = { ...next, delay_before_ms: delay }
            continue
          }
        } else if (plainFixedWait(step) && step.params.ms >= 800 && next?.enabled && next.type !== 'wait') {
          count++
          step = { ...step, params: {
            ...step.params, smart_wait: true, min_ms: 240, idle_cap_ms: 1400,
            max_wait_ms: Math.max(step.params.ms, 10000),
          } }
        }
      }
      result.push(step)
    }
    return startCount === count ? list : result.reverse()
  }
  const updated = visit(steps)
  return { steps: updated, count, focus }
}

/** Only reason about neighbours in the same branch. */
export function stepLinks(steps: WorkflowStep[], step: WorkflowStep, defaultDelay: number) {
  const loc = findStepLocation(steps, step.id)
  const siblings = loc?.parentId && loc.branch
    ? findStepInTree(steps, loc.parentId)?.[loc.branch] ?? [] : steps
  const index = loc?.index ?? -1
  const before = siblings[index - 1]
  const next = siblings[index + 1]
  const p = step.params
  const links: { label: string; apply: () => WorkflowStep[]; focus: string }[] = []
  const suggest = (label: string, patch: Record<string, string>) => links.push({
    label, focus: step.id,
    apply: () => updateStepInTree(steps, step.id, s => ({ ...s, params: { ...s.params, ...patch } })),
  })
  if (!loc || !step.enabled) return links
  if (loc.parentId && findStepInTree(steps, loc.parentId)?.type === 'random_choice') return links
  if (before?.enabled) {
    if (before.type === 'web_wait' && before.params.selector && !p.selector &&
        ['visible', 'attached'].includes(before.params.state || 'visible') &&
        ['web_click','web_input','web_select','web_extract'].includes(step.type)) {
      suggest('使用上一步等待的元素', {selector: before.params.selector})
    }
    const key = before.type === 'set_var' ? before.params.key : before.params.save_to
    if (typeof key === 'string' && /^[a-zA-Z_]\w*$/.test(key)) {
      const value = '{{' + key + '}}'
      if (['web_input','text_input','uia_set_text','clipboard_set'].includes(step.type) && !p.text)
        suggest('填入上一步结果 ' + value, {text: value})
      if (step.type === 'log_message' && !p.message) suggest('记录上一步结果 ' + value, {message: value})
    }
    if (before.type === 'window_activate' && before.params.title_pattern && !p.window_title &&
        ['uia_click','uia_set_text','uia_get_text','screenshot'].includes(step.type))
      suggest('沿用上一步窗口', {window_title: before.params.title_pattern})
  }
  let prevEnabled = index - 1
  while (prevEnabled >= 0 && !siblings[prevEnabled].enabled) prevEnabled--
  const previous = siblings[prevEnabled]
  const delay = previous?.type === 'wait' && previous.params.smart_wait !== false
    ? null : mergedDelay(step, next, defaultDelay)
  if (delay !== null) {
    links.push({
      label: '合入下一步 · 执行前等待 ' + delay + ' ms', focus: next.id,
      apply: () => updateStepInTree(deleteStepInTree(steps, step.id), next.id, s => ({...s, delay_before_ms: delay})),
    })
  }
  return links
}

/** Resolve only ancestors and preceding siblings, never a different branch's last pop. */
export function poolBinding(steps: WorkflowStep[], id: string, pool: {name: string; id: string}) {
  const trail = findStepBreadcrumb(steps, id) || []
  const loops = trail.slice(0, -1).filter(({step}) => ['loop', 'loop_list'].includes(step.type))
  const matches = (s: WorkflowStep) => s.enabled && !!s.params.pool_name &&
    [pool.name, pool.id].includes(s.params.pool_name)
  for (let i = loops.length - 1; i >= 0; i--) {
    const s = loops[i].step
    if (matches(s) && s.params.loop_mode === 'data_pool') {
      const key = s.params.item_var || 'row'
      return i === loops.length - 1 ? key : 'loops.' + i + '.' + key
    }
  }
  let siblings = steps
  let result = ''
  for (const [i, {step}] of trail.entries()) {
    for (const prev of siblings) {
      if (prev.id === step.id) break
      if (prev.enabled && prev.type === 'pool_pop') {
        const name = prev.params.save_to || 'pool_item'
        if (matches(prev)) result = name
        else if (name === result) result = ''
      }
    }
    const branch = trail[i + 1]?.branchFromParent
    if (branch) siblings = step[branch]
  }
  return result
}
