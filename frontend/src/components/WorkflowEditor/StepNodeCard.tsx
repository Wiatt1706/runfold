import { t as tr } from '../../locale'
import React, { useMemo, useState } from 'react'
import {
  AlertTriangle,
  ArrowDown,
  ArrowRight,
  ArrowUp,
  ArrowUpRight,
  Check,
  CheckCircle2,
  Clock,
  Code2,
  Copy,
  Crosshair,
  Ellipsis,
  GripVertical,
  Loader2,
  MessageSquare,
  Plus,
  Power,
  Smartphone,
  Trash2,
  XCircle,
  Zap,
} from 'lucide-react'
import type { DiagnosticIssue, StepExecState, Workflow, WorkflowStep } from '../../types'
import { getStepVisualMeta } from '../ui/BrandIcons'
import { Tooltip, TooltipContent, TooltipTrigger } from '../ui/tooltip'
import { Popover, PopoverContent, PopoverTrigger } from '../ui/popover'
import { ActionPickerPopover } from './ActionPickerPopover'
import { getRailIndent, HiddenBreakpoints, StepRailCell } from './BranchGuides'
import {
  buildStepVisualSummary,
  formatDurationCompact,
  type StepChip,
} from './stepRegistry'
import {
  collectBreakpoints,
  collectFoldedSummary,
  type FlowBranch,
  stepMatchesQuery,
  type BranchKey,
} from './stepTree'
import { cn } from '../../lib/utils'

export interface StepFlowCallbacks {
  onSelectStep: (stepId: string) => void
  onLocateStep?: (id: string) => void
  onHoverStep?: (stepId: string | null) => void
  onOpenCodeForStep?: (stepId: string) => void
  onOpenSubWorkflow?: (workflowId: string) => void
  onToggleExpandSubWorkflow?: (stepId: string) => void
  onToggleBreakpoint: (stepId: string) => void
  onToggleEnabled: (stepId: string) => void
  onDuplicateStep: (stepId: string) => void
  onDeleteStep: (stepId: string) => void
  onMoveStep: (stepId: string, dir: -1 | 1) => void
  onRenameStep: (stepId: string, newName: string) => void
  onToggleSmartWait: (stepId: string) => void
  onInsertAt: (parentId: string | null, branch: BranchKey | null, actionType: string, index?: number) => void
  onTogglePackId: (stepId: string) => void
  onAddPackId?: (stepId: string) => void
  onSetPackIds?: (ids: string[]) => void
  onToggleCollapse: (stepId: string) => void
  onDropStep: (draggedId: string, targetParentId: string | null, targetBranch: BranchKey | null, targetIndex: number) => void
  onDropSteps?: (draggedIds: string[], targetParentId: string | null, targetBranch: BranchKey | null, targetIndex: number) => void
}

interface FlatStepRowProps {
  rowKey: string
  step: WorkflowStep
  index: number
  siblingCount: number
  depth: number
  scope?: FlowBranch
  body?: FlowBranch
  connected: boolean
  onPath: boolean
  lineNumber?: number
  parentId: string | null
  branch: BranchKey | null
  hasChildrenOpen: boolean
  isReadOnlySubWf?: boolean
  subWorkflowId?: string
  subWorkflowName?: string
  isCollapsed: boolean
  selected: boolean
  codeHovered: boolean
  st?: StepExecState
  diagnostics?: DiagnosticIssue[]
  allWorkflows: Workflow[]
  compact: boolean
  searchQuery: string
  searchActive: boolean
  packMode: boolean
  packed: boolean
  /** 拖拽会话进行中：隐藏悬浮操作条与插入按钮，避免干扰落点判断 */
  dragging?: boolean
  /** 需要置灰的步骤 id：被拖动的步骤及其全部子孙（整棵子树一起淡出） */
  dimmed: boolean
  callbacks: StepFlowCallbacks
}

/** Renders inline text with crisp restrained sapphire {{variable}} tokens */
function HighlightedVars({ text }: { text: string }) {
  if (!text) return null
  const parts = text.split(/(\{\{[^}]+\}\})/g)
  return (
    <>
      {parts.map((part, i) =>
        part.startsWith('{{') && part.endsWith('}}') ? (
          <span
            key={i}
            className="af-variable font-mono"
          >
            {part}
          </span>
        ) : (
          <span key={i}>{part}</span>
        )
      )}
    </>
  )
}

const FLAG_TONES: Record<string, string> = {
  neutral: 'bg-[#f4f5f7] text-[#52525b] border-[#e7e9ef]',
  blue: 'bg-[#f2f7ff] text-[#1d4ed8] border-[#dbeafe]',
  emerald: 'bg-[#f0fdf7] text-[#047857] border-[#d1fae5]',
  amber: 'bg-[#fffbeb] text-[#b45309] border-[#fde68a]',
  violet: 'bg-[#f7f4ff] text-[#6d28d9] border-[#ede9fe]',
  rose: 'bg-[#fff5f6] text-[#be123c] border-[#fecdd3]',
  fuchsia: 'bg-[#fdf4ff] text-[#a21caf] border-[#f5d0fe]',
}

const HTTP_METHOD_STYLES: Record<string, string> = {
  GET: 'bg-[#f0fdf7] text-[#047857] border-[#a7f3d0]',
  POST: 'bg-[#f2f7ff] text-[#1d4ed8] border-[#bfdbfe]',
  PUT: 'bg-[#fffbeb] text-[#b45309] border-[#fde68a]',
  PATCH: 'bg-[#f7f4ff] text-[#6d28d9] border-[#ddd6fe]',
  DELETE: 'bg-[#fff5f6] text-[#be123c] border-[#fecdd3]',
}

function StepChipsRow({ chips }: { chips: StepChip[] }) {
  if (!chips.length) return null
  return (
    <div className="af-step-chips flex items-center flex-wrap gap-x-2 gap-y-1 mt-0.5 min-w-0">
      {chips.map((chip, idx) => {
        switch (chip.kind) {
          case 'coord':
            return (
              <span
                key={idx}
                data-chip={chip.kind}
                className="inline-flex items-center font-mono tabular-nums max-w-full truncate"
              >
                <Crosshair className="w-2.5 h-2.5 text-[#3b82f6] shrink-0" />
                <span className="truncate">{chip.label}</span>
              </span>
            )

          case 'selector':
            return (
              <span
                key={idx}
                data-chip={chip.kind}
                className="inline-flex items-center font-mono max-w-[300px] truncate"
                title={chip.label}
              >
                {chip.prefix && <span className="text-[#8b92a2] font-sans font-medium shrink-0">{chip.prefix}</span>}
                <span className="truncate">
                  <HighlightedVars text={chip.label} />
                </span>
              </span>
            )

          case 'keycap':
            return (
              <span key={idx} className="inline-flex items-center gap-1">
                {chip.keys.map((k, ki) => (
                  <React.Fragment key={ki}>
                    {ki > 0 && <span className="text-[10px] text-[#a1a1aa] font-medium">+</span>}
                    <kbd className="inline-flex items-center justify-center min-w-[20px] h-[19px] px-1.5 rounded-[5px] bg-[#fbfcfd] border border-[#d6dae2] shadow-[0_1px_0_#d6dae2] font-mono text-[10px] font-semibold text-[#27272a] leading-none">
                      {k}
                    </kbd>
                  </React.Fragment>
                ))}
              </span>
            )

          case 'text':
            return (
              <span
                key={idx}
                data-chip={chip.kind}
                className="inline-flex items-center max-w-[340px] truncate"
                title={chip.value}
              >
                {chip.prefix && <span className="text-[#71717a] text-[10.5px] shrink-0">{chip.prefix}</span>}
                <span className="truncate">
                  <HighlightedVars text={chip.value} />
                </span>
              </span>
            )

          case 'var_out':
            return (
              <span
                key={idx}
                data-chip={chip.kind}
                className="inline-flex items-center font-mono font-medium shrink-0"
              >
                <ArrowRight className="w-2.5 h-2.5 text-[#10b981]" />
                {`{{${chip.name}}}`}
              </span>
            )

          case 'var_assign':
            return (
              <span
                key={idx}
                className="inline-flex items-center gap-1.5 px-1.5 py-[1.5px] rounded bg-[#f5f8f6] border border-[#dcece2] font-mono text-[10.5px] text-[#1e293b] max-w-[380px] truncate"
              >
                <span className="text-[#047857] font-semibold shrink-0">{`{{${chip.key}}}`}</span>
                <span className="text-[#94a3b8]">=</span>
                <span className="truncate text-[#475569]">
                  <HighlightedVars text={chip.value} />
                </span>
                {chip.isExpr && (
                  <span className="px-1 rounded bg-[#ede9fe] text-[#6d28d9] text-[9.5px] font-sans shrink-0">Py</span>
                )}
              </span>
            )

          case 'method':
            return (
              <span key={idx} className="inline-flex items-center gap-1.5 max-w-[340px] min-w-0">
                <span
                  className={cn(
                    'px-1.5 py-[1px] rounded border font-mono text-[10px] font-bold tracking-wide shrink-0',
                    HTTP_METHOD_STYLES[chip.method] || HTTP_METHOD_STYLES.GET
                  )}
                >
                  {chip.method}
                </span>
                <span className="font-mono text-[10.5px] text-[#52525b] truncate" title={chip.url}>
                  <HighlightedVars text={chip.url} />
                </span>
              </span>
            )

          case 'condition':
            return (
              <span
                key={idx}
                data-chip={chip.kind}
                className="inline-flex items-center max-w-full overflow-hidden"
              >
                {chip.negate && (
                  <span className="px-1 py-0 rounded bg-[#fef2f2] text-[#dc2626] font-mono text-[9.5px] font-bold shrink-0">
                    NOT
                  </span>
                )}
                <span className="font-mono text-[10.5px] truncate max-w-[180px]">
                  <HighlightedVars text={chip.left} />
                </span>
                {chip.op && (
                  <span className="px-1 font-mono text-slate-500 text-xs shrink-0">
                    {chip.op}
                  </span>
                )}
                {chip.right !== undefined && (
                  <span className="font-medium text-[#18181b] truncate max-w-[160px]">
                    「<HighlightedVars text={chip.right} />」
                  </span>
                )}
              </span>
            )

          case 'template':
            return (
              <span
                key={idx}
                className="inline-flex items-center gap-1.5 px-1.5 py-[1.5px] rounded bg-[#fffbeb] border border-[#fde68a] text-[10.5px] text-[#92400e]"
              >
                <span className="font-mono truncate max-w-[150px]">{chip.filename}</span>
                {chip.confidence !== undefined && (
                  <span className="px-1 rounded bg-white/80 text-[#b45309] font-mono text-[9.5px] tabular-nums">
                    {Math.round(chip.confidence * 100)}%
                  </span>
                )}
              </span>
            )

          case 'target':
            return (
              <span
                key={idx}
                data-chip={chip.kind}
                className="inline-flex items-center max-w-[260px] truncate"
              >
                {chip.prefix && <span className="text-[#71717a] text-[10px] shrink-0">{chip.prefix}</span>}
                <span className="font-medium truncate">
                  <HighlightedVars text={chip.label} />
                </span>
              </span>
            )

          case 'flag':
            return (
              <span
                key={idx}
                className={cn(
                  'inline-flex items-center px-1.5 py-[1px] rounded border text-[10px] font-medium leading-[15px] whitespace-nowrap shrink-0',
                  FLAG_TONES[chip.tone || 'neutral']
                )}
              >
                {chip.label}
              </span>
            )

          default:
            return null
        }
      })}
    </div>
  )
}

export const StepNodeCard = React.memo(function StepNodeCard({
  rowKey,
  step,
  index,
  siblingCount,
  depth,
  scope,
  body,
  connected,
  onPath,
  lineNumber,
  parentId,
  branch,
  hasChildrenOpen,
  isReadOnlySubWf = false,
  subWorkflowId,
  subWorkflowName,
  isCollapsed,
  selected,
  codeHovered,
  st,
  diagnostics,
  allWorkflows,
  compact,
  searchQuery,
  searchActive,
  packMode,
  packed,
  dragging = false,
  dimmed,
  callbacks,
}: FlatStepRowProps) {
  const [editingName, setEditingName] = useState(false)
  const [nameDraft, setNameDraft] = useState(step.name)

  const vis = getStepVisualMeta(step.type)
  const Icon = vis.icon
  const summary = useMemo(() => buildStepVisualSummary(step, allWorkflows), [step, allWorkflows])
  const tier = summary.tier
  const accent = summary.accent
  const p = step.params || {}

  const isSelected = !isReadOnlySubWf && !packMode && selected
  const highlightBreakpoint = !isReadOnlySubWf && !packMode && step.breakpoint
  const isPacked = !isReadOnlySubWf && packMode && packed
  const [isHoveredSelf, setHoveredSelf] = useState(false)
  const isCodeHovered = !isReadOnlySubWf && codeHovered && !isSelected
  const isDraggingSelf = !isReadOnlySubWf && dimmed
  const stName = st?.status
  const issues = !isReadOnlySubWf ? diagnostics || [] : []
  const errorIssue = issues.find((i) => i.severity === 'error')
  const warnIssue = issues.find((i) => i.severity === 'warning')
  const isSearchMatch = searchQuery.trim().length > 0 && stepMatchesQuery(step, searchQuery)
  const isSearchActive = !isReadOnlySubWf && searchActive
  const isLast = index === siblingCount - 1
  const isContainer = tier === 'container'
  const isCallWorkflow = step.type === 'call_workflow' && !isReadOnlySubWf
  const targetSubWf = isCallWorkflow && p.workflow_id ? allWorkflows.find((w) => w.id === p.workflow_id) : undefined

  const foldedInfo = useMemo(
    () => (isContainer && isCollapsed ? collectFoldedSummary(step) : null),
    [isContainer, isCollapsed, step]
  )

  const hiddenBreakpoints = useMemo(() => foldedInfo && !isReadOnlySubWf
    ? collectBreakpoints([...(step.children || []), ...(step.else_children || [])]) : [],
    [foldedInfo, isReadOnlySubWf, step])

  const selectThis = (e: React.MouseEvent) => {
    e.stopPropagation()
    if (isReadOnlySubWf) {
      if (!packMode && subWorkflowId) callbacks.onOpenSubWorkflow?.(subWorkflowId)
      return
    }
    if (packMode) {
      // 任意嵌套层级都可勾选；子流程预览卡片已在上面拦截
      // Shift + 点击 = 加入选择（不取消），普通点击 = 切换
      if (e.shiftKey && callbacks.onAddPackId) callbacks.onAddPackId(step.id)
      else callbacks.onTogglePackId(step.id)
      return
    }
    callbacks.onSelectStep(step.id)
  }

  const commitInlineName = () => {
    const trimmed = nameDraft.trim()
    setEditingName(false)
    if (trimmed && trimmed !== step.name) {
      callbacks.onRenameStep(step.id, trimmed)
    } else {
      setNameDraft(step.name)
    }
  }

  const renderStateIcon = (cls: string) => {
    if (stName === 'running') return <Loader2 className={cn(cls, 'text-[#2563eb] animate-spin')} />
    if (stName === 'ok') return <CheckCircle2 className={cn(cls, 'text-[#16a34a]')} />
    if (stName === 'error' || stName === 'error_paused') return <XCircle className={cn(cls, 'text-[#dc2626]')} />
    if (stName === 'waiting_approval') return <Smartphone className={cn(cls, 'text-[#a21caf]')} />
    return <Icon className={cls} />
  }

  const unifiedGutter = isReadOnlySubWf ? (
    <span className="grid w-[var(--flow-gutter)] shrink-0 place-items-center text-xs text-indigo-400">↳</span>
  ) : packMode ? (
    <button type="button" className="af-line af-select-line" role="checkbox" data-select-line
      aria-checked={isPacked} data-breakpoint={step.breakpoint || undefined}
      aria-label={`选择第 ${lineNumber} 行${step.breakpoint ? '，有断点' : ''}`} onClick={selectThis}>
      <span className="af-select-mark"><Check size={11} strokeWidth={3}/></span>
      {lineNumber}
    </button>
  ) : (
    <button type="button" aria-label={`第 ${lineNumber} 行断点`} aria-pressed={!!step.breakpoint}
      title={`第 ${lineNumber} 行 · ${step.breakpoint ? '取消' : '设置'}断点 (F9)`}
      className={cn('af-line', isSelected && 'is-selected')}
      onClick={(event) => { event.stopPropagation(); callbacks.onToggleBreakpoint(step.id) }}>
      {step.breakpoint ? <span className="af-breakpoint" aria-hidden /> : lineNumber}
    </button>
  )
  const rail = (
    <StepRailCell scope={scope} body={body} connected={connected} onPath={onPath} active={isSelected || isPacked || stName === 'running' || isSearchActive}
      expanded={hasChildrenOpen}
      onToggle={isContainer ? () => callbacks.onToggleCollapse(isReadOnlySubWf ? rowKey : step.id)
        : targetSubWf ? () => callbacks.onToggleExpandSubWorkflow?.(step.id) : undefined} />
  )

  // ---- Floating Glass Action Dock (Strictly per hovered card!) ----
  const floatingDock = (isHoveredSelf || isSelected) && !isReadOnlySubWf && !packMode && !dragging && (
    <div
      data-no-drag="1"
      onClick={(e) => e.stopPropagation()}
      className={cn(
        'af-step-dock absolute top-1/2 -translate-y-1/2 right-1 z-30 inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded-lg bg-white/95 border border-[#dfe3ec] shadow-sm transition-opacity duration-150',
        isHoveredSelf
          ? 'opacity-100 pointer-events-auto'
          : 'opacity-0 pointer-events-none focus-within:opacity-100 focus-within:pointer-events-auto'
      )}
    >
      <Tooltip>
        <TooltipTrigger asChild>
          <button
            type="button"
            aria-label={tr('上移', 'Move up')}
            disabled={index === 0}
            onClick={() => callbacks.onMoveStep(step.id, -1)}
            className="p-1 rounded-md text-[#64748b] hover:bg-[#f4f5f7] hover:text-[#18181b] disabled:opacity-30 transition"
          >
            <ArrowUp className="w-3.5 h-3.5" />
          </button>
        </TooltipTrigger>
        <TooltipContent>上移</TooltipContent>
      </Tooltip>
      <Tooltip>
        <TooltipTrigger asChild>
          <button
            type="button"
            aria-label={tr('下移', 'Move down')}
            disabled={isLast}
            onClick={() => callbacks.onMoveStep(step.id, 1)}
            className="p-1 rounded-md text-[#64748b] hover:bg-[#f4f5f7] hover:text-[#18181b] disabled:opacity-30 transition"
          >
            <ArrowDown className="w-3.5 h-3.5" />
          </button>
        </TooltipTrigger>
        <TooltipContent>下移</TooltipContent>
      </Tooltip>
      <Tooltip>
        <TooltipTrigger asChild>
          <button
            type="button"
            aria-label={tr('复制步骤', 'Duplicate step')}
            onClick={() => callbacks.onDuplicateStep(step.id)}
            className="p-1 rounded-md text-[#64748b] hover:bg-[#f4f5f7] hover:text-[#18181b] transition"
          >
            <Copy className="w-3.5 h-3.5" />
          </button>
        </TooltipTrigger>
        <TooltipContent>复制 (Ctrl+D)</TooltipContent>
      </Tooltip>
      <Tooltip>
        <TooltipTrigger asChild>
          <button
            type="button"
            aria-label={step.enabled ? tr('禁用此步', 'Disable step') : tr('启用此步', 'Enable step')}
            onClick={() => callbacks.onToggleEnabled(step.id)}
            className={cn('p-1 rounded-md hover:bg-[#f4f5f7] transition', step.enabled ? 'text-[#16a34a]' : 'text-[#a1a1aa]')}
          >
            <Power className="w-3.5 h-3.5" />
          </button>
        </TooltipTrigger>
        <TooltipContent>{step.enabled ? '禁用此步' : '启用此步'}</TooltipContent>
      </Tooltip>
      <Tooltip>
        <TooltipTrigger asChild>
          <button
            type="button"
            aria-label={tr('删除步骤', 'Delete step')}
            onClick={() => callbacks.onDeleteStep(step.id)}
            className="p-1 rounded-md text-[#64748b] hover:bg-[#fef2f2] hover:text-[#dc2626] transition"
          >
            <Trash2 className="w-3.5 h-3.5" />
          </button>
        </TooltipTrigger>
        <TooltipContent>删除 (Del)</TooltipContent>
      </Tooltip>
      <Ellipsis aria-hidden className="af-dock-more" size={16} />
    </div>
  )

  const diagnosticBadge = (errorIssue || warnIssue) && (
    <Tooltip>
      <TooltipTrigger asChild>
        <span
          className={cn(
            'inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-medium whitespace-nowrap shrink-0 border',
            errorIssue
              ? 'bg-[#fef2f2] border-[#fecaca] text-[#dc2626]'
              : 'bg-[#fffbeb] border-[#fde68a] text-[#b45309]'
          )}
        >
          {errorIssue ? <XCircle className="w-3 h-3" /> : <AlertTriangle className="w-3 h-3" />}
          {issues.length > 1 ? `${issues.length} 问题` : errorIssue ? '缺配置' : '注意'}
        </span>
      </TooltipTrigger>
      <TooltipContent className="max-w-xs leading-relaxed">
        {(errorIssue || warnIssue)!.message}
        {(errorIssue || warnIssue)!.suggestion ? ` — ${(errorIssue || warnIssue)!.suggestion}` : ''}
      </TooltipContent>
    </Tooltip>
  )

  const timingBadge =
    step.delay_before_ms > 0 || (st?.duration_ms !== undefined && stName === 'ok') || stName === 'running' ? (
      <span className="shrink-0 inline-flex items-center gap-1 font-mono text-[10px] tabular-nums">
        {step.delay_before_ms > 0 && (
          <span className="px-1.5 py-0.5 rounded bg-[#fffbeb] text-[#b45309] border border-[#fde68a]/80">
            +{step.delay_before_ms}ms
          </span>
        )}
        {stName === 'running' && (
          <span className="px-1.5 py-0.5 rounded bg-[#eff6ff] text-[#1d4ed8] border border-[#bfdbfe] font-sans font-medium">
            执行中
          </span>
        )}
        {st?.duration_ms !== undefined && stName === 'ok' && (
          <span className="px-1.5 py-0.5 rounded bg-[#f0fdf7] text-[#047857] border border-[#bbf7d0]">
            {st.duration_ms}ms
          </span>
        )}
      </span>
    ) : null

  const mediaThumb = step.thumbnail ? (
    <Popover>
      <PopoverTrigger asChild>
        <button
          type="button"
          onClick={(e) => e.stopPropagation()}
          className="relative w-12 h-8 rounded-md overflow-hidden border border-[#e2e5ed] bg-[#f8fafc] shrink-0 hover:border-[#2563eb] transition"
          title="点击放大查看录制锚点"
        >
          <img src={`/media/thumbnails/${step.thumbnail}`} alt="anchor" loading="lazy" draggable={false} className="w-full h-full object-cover" />
        </button>
      </PopoverTrigger>
      <PopoverContent side="top" className="w-64 p-2 space-y-1.5">
        <img src={`/media/thumbnails/${step.thumbnail}`} alt="anchor preview" className="w-full rounded-lg border border-[#e4e4e7]" />
        <div className="text-[11px] text-[#52525b] px-1">录制抓拍点击锚点（红圈为目标位置）</div>
      </PopoverContent>
    </Popover>
  ) : summary.templatePreview ? (
    <Popover>
      <PopoverTrigger asChild>
        <button
          type="button"
          onClick={(e) => e.stopPropagation()}
          className="relative w-11 h-8 rounded-md overflow-hidden border border-[#fde68a] bg-[#fffbeb] p-0.5 shrink-0 hover:border-[#d97706] transition flex items-center justify-center"
          title="点击放大查看找图模板"
        >
          <img src={`/media/templates/${summary.templatePreview}`} alt="template" loading="lazy" draggable={false} className="max-w-full max-h-full object-contain rounded-[3px]" />
        </button>
      </PopoverTrigger>
      <PopoverContent side="top" className="w-56 p-2 space-y-1.5">
        <div className="bg-[#f8fafc] rounded-lg border border-[#e4e4e7] p-2 flex items-center justify-center">
          <img src={`/media/templates/${summary.templatePreview}`} alt="template preview" className="max-h-36 object-contain rounded" />
        </div>
        <div className="text-[11px] font-mono text-[#52525b] truncate px-1">{summary.templatePreview}</div>
      </PopoverContent>
    </Popover>
  ) : null

  const renderEditableTitle = () =>
    editingName && !isReadOnlySubWf ? (
      <input
        autoFocus
        value={nameDraft}
        onClick={(e) => e.stopPropagation()}
        onChange={(e) => setNameDraft(e.target.value)}
        onBlur={commitInlineName}
        onKeyDown={(e) => {
          e.stopPropagation()
          if (e.key === 'Enter') commitInlineName()
          if (e.key === 'Escape') {
            setNameDraft(step.name)
            setEditingName(false)
          }
        }}
        className="flex-1 min-w-[120px] max-w-[320px] h-6 px-2 rounded bg-[#f8fafc] border border-[#2563eb] text-[12.5px] font-medium text-[#18181b] focus:outline-none"
      />
    ) : (
      <span
        onDoubleClick={(e) => {
          if (packMode || isReadOnlySubWf) return
          e.stopPropagation()
          setNameDraft(step.name)
          setEditingName(true)
        }}
        title={packMode ? undefined : isReadOnlySubWf ? `来自组件「${subWorkflowName}」` : `${step.name}（双击可快速重命名）`}
        className={cn(
          'text-[13px] leading-5 text-[#202c42] truncate',
          isContainer || isCallWorkflow ? 'font-semibold' : 'font-medium',
          !isReadOnlySubWf && !packMode && 'cursor-text',
          !step.enabled && 'line-through text-[#94a3b8]'
        )}
      >
        {tr(step.name, ({'输出日志':'Log','等待':'Wait','打开网页':'Open webpage','全屏打开网页':'Open in full screen'} as Record<string,string>)[step.name] || step.name)}
      </span>
    )

  const rowProps = {
    'data-step-id': isReadOnlySubWf ? undefined : step.id,
    'data-readonly-subwf': isReadOnlySubWf ? '1' : undefined,
    'data-flow-key': rowKey,
    'data-row-kind': 'step',
    'data-on-path': onPath || undefined,
    style: { '--rail-inset': `${getRailIndent(depth)}px` } as React.CSSProperties,
    'data-packed': isPacked || undefined,
    'data-drop-row': isReadOnlySubWf ? undefined : '1',
    'data-drop-parent': isReadOnlySubWf ? undefined : parentId ?? '',
    'data-drop-branch': isReadOnlySubWf ? undefined : branch ?? '',
    'data-drop-index': isReadOnlySubWf ? undefined : index,
    onMouseEnter(e: React.MouseEvent) {
      e.stopPropagation()
      if (!packMode && !isReadOnlySubWf) callbacks.onHoverStep?.(step.id)
    },
    onMouseLeave() {
      if (!packMode && !isReadOnlySubWf) callbacks.onHoverStep?.(null)
    },
  }

  // Moving down the breakpoint column should not open each row's action dock.
  const bodyProps = {
    'data-drop-body': true,
    onMouseEnter: () => { if (!packMode) setHoveredSelf(true) },
    onMouseLeave: () => setHoveredSelf(false),
  }

  // ---- WAIT CONNECTOR ROW ----
  if (tier === 'connector') {
    const recordedMs = Number(p.ms ?? 1000)
    const waitLimitMs = Number(p.max_wait_ms ?? 10000)
    return (
      <div
        {...rowProps}
        className={cn('relative flex items-stretch', isDraggingSelf && 'opacity-40 saturate-50')}
      >
        {unifiedGutter}
        {rail}
        <div {...bodyProps} className={cn('flex-1 min-w-0 pl-[5px] py-1 flex items-center gap-1.5',
          highlightBreakpoint && 'af-breakpoint-highlight rounded-lg')}>
          <div
            onClick={selectThis}
            className={cn(
              'inline-flex items-center gap-1.5 h-6 pl-1.5 pr-2.5 rounded-full border text-[11px] leading-none cursor-pointer transition select-none',
              stName === 'running'
                ? 'border-[#2563eb] bg-[#eff6ff] text-[#1d4ed8]'
                : isSelected || isPacked
                ? 'border-[#2563eb] bg-[#eff6ff] text-[#1d4ed8] ring-2 ring-[#2563eb]/12'
                : isCodeHovered
                ? 'border-[#6366f1] bg-[#eef2ff] text-[#4338ca]'
                : p.smart_wait
                ? 'border-[#fde68a] bg-white text-[#52525b] hover:border-[#f59e0b]'
                : 'border-[#e2e5ed] border-dashed bg-white/90 text-[#64748b] hover:border-[#94a3b8]',
              !step.enabled && 'opacity-45 line-through'
            )}
          >
            {!isReadOnlySubWf && !packMode ? (
              <Tooltip>
                <TooltipTrigger asChild>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation()
                      callbacks.onToggleSmartWait(step.id)
                    }}
                    className={cn(
                      'w-4 h-4 rounded-full flex items-center justify-center transition',
                      p.smart_wait ? 'bg-[#fef3c7] text-[#d97706] hover:bg-[#fde68a]' : 'bg-[#f1f5f9] text-[#64748b] hover:bg-[#e2e8f0]'
                    )}
                  >
                    {stName === 'running' ? (
                      <Loader2 className="w-2.5 h-2.5 animate-spin text-[#2563eb]" />
                    ) : p.smart_wait ? (
                      <Zap className="w-2.5 h-2.5" />
                    ) : (
                      <Clock className="w-2.5 h-2.5" />
                    )}
                  </button>
                </TooltipTrigger>
                <TooltipContent>{p.smart_wait ? '智能等待（点击切固定等待）' : '固定等待（点击升级智能等待）'}</TooltipContent>
              </Tooltip>
            ) : (
              p.smart_wait ? <Zap size={12}/> : <Clock size={12}/>
            )}
            {p.smart_wait ? (
              <>
                <span className="font-medium text-[#b45309] text-[10.5px]">智能</span>
                <span className="font-mono tabular-nums font-medium text-[#27272a]">≤{formatDurationCompact(waitLimitMs)}</span>

              </>
            ) : (
              <span className="font-mono tabular-nums font-medium">{formatDurationCompact(recordedMs)}</span>
            )}
          </div>

          {!/^(等待|wait)$/i.test(step.name) && <button type="button" onClick={selectThis}
            title={step.name} className="truncate text-xs text-slate-600">{step.name}</button>}
          {!isReadOnlySubWf && !packMode && (
            <div className={cn('inline-flex items-center gap-0.5 transition-opacity', isHoveredSelf || isSelected ? 'opacity-100' : 'opacity-0')}>
              {callbacks.onOpenCodeForStep && (
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation()
                    callbacks.onOpenCodeForStep?.(step.id)
                  }}
                  className="p-1 rounded hover:bg-white text-[#94a3b8] hover:text-[#2563eb]"
                  title="定位代码"
                >
                  <Code2 className="w-3 h-3" />
                </button>
              )}
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation()
                  callbacks.onToggleEnabled(step.id)
                }}
                className={cn('p-1 rounded hover:bg-white', step.enabled ? 'text-[#16a34a]' : 'text-[#a1a1aa]')}
                title={step.enabled ? '禁用' : '启用'}
              >
                <Power className="w-3 h-3" />
              </button>
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation()
                  callbacks.onDeleteStep(step.id)
                }}
                className="p-1 rounded hover:bg-[#fef2f2] text-[#94a3b8] hover:text-[#dc2626]"
                title="删除"
              >
                <Trash2 className="w-3 h-3" />
              </button>
            </div>
          )}
        </div>
      </div>
    )
  }

  // ---- MAIN UNIFIED FLAT CARD (Action / Aux / Container Header / Sub-Workflow Block) ----
  const isFoldedContainer = isContainer && isCollapsed

  return (
    <div
      {...rowProps}
      className="relative flex items-stretch"
    >
      {unifiedGutter}
      {rail}

      <div {...bodyProps} className={cn('flex-1 min-w-0 relative', compact ? 'py-0.5' : 'py-[5px]')}>
        <div
          onClick={selectThis}
          className={cn(
            'af-step-body relative w-full rounded-lg border cursor-pointer transition-colors',
            compact ? 'pl-1.5 pr-2 py-[5px]' : 'px-3 py-2',
            isReadOnlySubWf
              ? 'bg-[#fafbff] border-dashed border-[#c7d2fe] hover:border-[#818cf8]'
              : stName === 'running'
              ? 'bg-[#f5f9ff] border-[#2563eb]/75 ring-2 ring-[#2563eb]/15'
              : stName === 'error' || stName === 'error_paused'
              ? 'bg-[#fff8f8] border-[#f87171] ring-2 ring-[#fecaca]/60'
              : stName === 'paused'
              ? 'bg-[#fffcf0] border-[#f59e0b] ring-2 ring-[#fde68a]/60'
              : stName === 'waiting_approval'
              ? 'bg-[#fdf7ff] border-[#c084fc]'
              : isSelected && highlightBreakpoint
              ? 'af-breakpoint-highlight af-step-selected border-[#90b6fa]'
              : isSelected
              ? 'af-step-selected bg-[#eff5ff] border-[#b4cffb]'
              : isCodeHovered
              ? 'bg-[#f8faff] border-[#6366f1]/55 ring-1 ring-[#6366f1]/20'
              : isSearchActive
              ? 'bg-[#fffbeb] border-[#f59e0b] ring-2 ring-[#f59e0b]/45'
              : isSearchMatch
              ? 'bg-[#fffef5] border-[#f59e0b]/70 ring-1 ring-[#fde68a]'
              : highlightBreakpoint
              ? 'af-breakpoint-highlight border-transparent hover:border-[#f8cbd1]'
              : 'border-transparent hover:bg-slate-50 hover:border-slate-200/70',
            (isContainer || isCallWorkflow) && 'af-container-step',
            !step.enabled && 'opacity-45 grayscale-[35%]',
            isDraggingSelf && 'opacity-40 saturate-50 scale-[0.99]'
          )}
        >
          {floatingDock}

          <div className="flex items-center min-w-0 gap-2.5">
            <div className="flex items-center shrink-0">
              {isPacked && (
                <span
                  className="absolute right-2 top-1/2 -translate-y-1/2 text-blue-500 cursor-grab"
                  title="拖动已选步骤"
                >
                  <GripVertical className="w-3.5 h-3.5" />
                </span>
              )}

              <div
                className={cn(
                  'af-step-icon flex items-center justify-center shrink-0',
                  compact ? 'size-[26px]' : 'size-7',
                  accent.iconText
                )}
              >
                {renderStateIcon('size-4')}
              </div>
            </div>

            <div className="af-step-summary flex-1 min-w-0">
              <div className="flex items-center gap-1.5 min-w-0">
                {renderEditableTitle()}
                {isFoldedContainer && foldedInfo && (
                  <span className="shrink-0 rounded bg-slate-100 px-1.5 text-[11px] leading-5 tabular-nums text-slate-600"
                    title={`已折叠 ${foldedInfo.total} 步，含 ${foldedInfo.nestedContainers} 个嵌套`}>
                    {foldedInfo.total} {tr('步', 'steps')}
                  </span>
                )}
                {!packMode && <HiddenBreakpoints ids={hiddenBreakpoints} onJump={callbacks.onLocateStep} />}
                {diagnosticBadge}
                {timingBadge}

                <div className="ml-auto flex items-center gap-1.5 shrink-0">
                  {/* Inline Sub-Workflow Component Controls: Preview & Jump-to-Edit */}
                  {!packMode && isCallWorkflow && targetSubWf && (
                    <>
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation()
                          callbacks.onOpenSubWorkflow?.(targetSubWf.id)
                        }}
                        className="inline-flex items-center gap-0.5 px-1.5 py-[1.5px] rounded-md bg-[#eef2ff] hover:bg-[#e0e7ff] border border-[#c7d2fe] text-[10.5px] font-medium text-[#4338ca] transition"
                        title={`进入编辑组件流程「${targetSubWf.name}」`}
                      >
                        <span>进入</span>
                        <ArrowUpRight className="w-3 h-3" />
                      </button>
                    </>
                  )}

                  {step.comment && (
                    <Tooltip>
                      <TooltipTrigger asChild>
                        <span className="text-[#a1a1aa] hover:text-[#52525b]">
                          <MessageSquare className="w-3 h-3" />
                        </span>
                      </TooltipTrigger>
                      <TooltipContent className="max-w-xs">{step.comment}</TooltipContent>
                    </Tooltip>
                  )}


                </div>
              </div>

              {(step.type !== 'step_group' || step.children.some(child => !child.enabled)) &&
                <StepChipsRow chips={summary.chips} />}

              {/* Syntax-Tinted Mini Code Preview for Python Script / Eval JS */}
              {summary.codePreview && summary.codePreview.lines.length > 0 && !compact && (
                <div className="mt-1.5 rounded-lg bg-[#f8f9fb] border border-[#e6e8ef] px-2.5 py-1 font-mono text-[10.5px] leading-[16px] text-[#334155] overflow-hidden">
                  {summary.codePreview.lines.map((ln, i) => (
                    <div key={i} className="truncate">
                      <span className="text-[#94a3b8] select-none mr-2">{i + 1}</span>
                      <span>{ln}</span>
                    </div>
                  ))}
                </div>
              )}

              {!compact && step.comment && !isFoldedContainer && (
                <div className="mt-1 text-[10.5px] text-[#94a3b8] truncate">{step.comment}</div>
              )}

              {st?.error && (
                <div className="mt-1.5 px-2 py-1 rounded-md bg-[#fef2f2] border border-[#fecaca] font-mono text-[10.5px] text-[#dc2626] truncate">
                  {st.error}
                </div>
              )}
            </div>

            {body?.inline && body.count > 0 && (
              <div className="af-inline-branch">
                <span className="af-inline-label">{body.label}</span>
                <span className="af-inline-count tabular-nums">{body.count} {tr('步', 'steps')}</span>
                {!packMode && <span className="inline-flex" onClick={e => e.stopPropagation()}>
                  <ActionPickerPopover align="end" title={`向「${step.name}」添加步骤`}
                    onSelect={t => callbacks.onInsertAt(step.id, body.branch, t)}
                    trigger={<button type="button" className="af-branch-action"
                      title={`向「${step.name}」添加步骤`} aria-label={`向「${step.name}」添加步骤`}>
                      <Plus size={14}/>
                    </button>} />
                </span>}
              </div>
            )}
            {mediaThumb && <div className="pt-0.5 shrink-0">{mediaThumb}</div>}
          </div>
        </div>

        {/* Clean Between-Step Micro Insert Button (Top Seam) */}
        {!isReadOnlySubWf && !packMode && !dragging && (
          <div
            className={cn(
              'pointer-events-none absolute -top-2 inset-x-0 z-10 flex items-center justify-center transition-opacity duration-150',
              isHoveredSelf ? 'opacity-100' : 'opacity-0'
            )}
          >
            <ActionPickerPopover
              title={parentId ? `在此分支第 ${index + 1} 步前插入` : `在第 ${index + 1} 步前插入新步骤`}
              align="center"
              onSelect={(t) => callbacks.onInsertAt(parentId, branch, t, index)}
              trigger={
                <button
                  type="button"
                  aria-label="在此步之前插入"
                  className="pointer-events-auto inline-flex items-center gap-0.5 h-4 px-2 rounded-full bg-white border border-[#dce1eb] shadow-[0_1px_4px_rgba(15,23,42,0.08)] text-[10px] font-medium text-[#64748b] hover:bg-[#2563eb] hover:border-[#2563eb] hover:text-white transition"
                >
                  <Plus className="w-2.5 h-2.5" />

                </button>
              }
            />
          </div>
        )}
      </div>
    </div>
  )
})
