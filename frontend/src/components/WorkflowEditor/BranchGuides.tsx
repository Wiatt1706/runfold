import { Fragment, useMemo } from 'react'
import { ArrowUpLeft, ChevronDown, ChevronRight } from 'lucide-react'
import type { FlowBranch, FlowRow } from './stepTree'

// A fold button and its outgoing line share the same horizontal center.
export function getRailIndent(depth: number) {
  return 24 + Math.min(3, depth) * 26 + Math.round(18 * Math.log2(1 + Math.max(0, depth - 3)))
}

export function flowInset(depth: number) {
  return `calc(var(--flow-gutter) + ${getRailIndent(depth) + 5}px)`
}

export function branchLeft(depth: number) {
  return `calc(var(--flow-gutter) + ${getRailIndent(depth - 1) - 13}px)`
}

type Span = { header: FlowBranch; start: number; end: number }

function branchSpans(rows: FlowRow[]) {
  const spans: Span[] = []
  const stack: Span[] = []
  // Row one holds the start label. Stop at the last direct child's elbow,
  // even if that child is itself an expanded container.
  rows.forEach((row, index) => {
    const line = index + 2
    if (row.kind === 'branch_header') {
      const span = { header: row, start: line, end: line }
      spans.push(span)
      stack.push(span)
    } else if (row.kind === 'branch_footer') {
      const span = stack.pop()
      if (span?.header.continues) span.end = line + (row.isLoop || row.showAddElse ? 0 : 1)
    } else if (stack.length) {
      stack[stack.length - 1].end = line
    }
  })
  return spans
}

// Each entry points at the direct child on the path to the focused row.
export function branchTrail(rows: FlowRow[], id?: string | null) {
  const path = new Map<string, { child: string; line: number }>()
  for (let i = rows.length - 1; i >= 0 && id; i--) {
    const row = rows[i]
    if (row.kind !== 'step' || row.key !== id || row.isReadOnlySubWf) continue
    if (!row.scope) break
    path.set(row.scope.key, { child: row.key, line: i + 2 })
    id = row.parentId
  }
  return path
}

export function BranchGuides({ rows, trail, hovered, interactive, onHover, onLocate }: {
  rows: FlowRow[]
  trail: ReturnType<typeof branchTrail>
  hovered?: string
  interactive: boolean
  onHover: (key?: string) => void
  onLocate: (id: string) => void
}) {
  const spans = useMemo(() => branchSpans(rows), [rows])
  return spans.map(({ header, start, end }) => {
    const target = trail.get(header.key)
    const left = branchLeft(header.depth)
    return <Fragment key={header.key}>
      <span className="af-branch-guide"
        data-current={!!target} data-hovered={hovered === header.key}
        data-preview-branch={header.isDashed || undefined}
        style={{
          gridRow: `${start} / ${Math.max(end, start + 1)}`,
          height: start === end ? '50%' : undefined,
          left, color: header.railColor,
        }}>
        {interactive && !header.isDashed && !header.folded && (
          <button type="button" tabIndex={-1} className="af-branch-jump"
            aria-label={`返回「${header.parentStep.name}」 · ${header.label}`}
            onMouseMove={event => event.currentTarget.style.setProperty('--pointer-y', `${event.nativeEvent.offsetY}px`)}
            onMouseEnter={() => onHover(header.key)} onMouseLeave={() => onHover()}
            onClick={() => { onHover(); onLocate(header.parentStep.id) }}>
            {hovered === header.key && <span aria-hidden className="af-branch-hint">
              <ArrowUpLeft size={13}/><span className="truncate">返回「{header.parentStep.name}」</span>
            </span>}
          </button>
        )}
      </span>
      {target && <span aria-hidden className="af-branch-path"
        style={{ gridRow: `${start} / ${target.line}`, left, color: header.railColor }} />}
    </Fragment>
  })
}

export function HiddenBreakpoints({ ids, onJump }: { ids: string[]; onJump?: (id: string) => void }) {
  if (!ids.length || !onJump) return null
  const label = `定位到折叠的断点（${ids.length} 个）`
  return <button type="button" title={label} aria-label={label} className="af-hidden-breakpoints"
    onClick={event => { event.stopPropagation(); onJump(ids[0]) }}>
    {ids.length}
  </button>
}

export function StepRailCell({ scope, body, active, connected, onPath, expanded, onToggle }: {
  scope?: FlowBranch
  body?: FlowBranch
  active: boolean
  connected: boolean
  onPath: boolean
  expanded: boolean
  onToggle?: () => void
}) {
  const label = expanded ? '折叠嵌套步骤' : '展开嵌套步骤'
  return <div data-rail-cell data-current={active} className="relative flex shrink-0 items-center justify-end select-none">
    {scope && <span aria-hidden className="af-branch-elbow" data-current={connected}
      data-preview-branch={scope.isDashed || undefined}
      style={{ left: getRailIndent(scope.depth - 1) - 13, right: onToggle ? 13 : 0, color: scope.railColor }} />}
    {body && <span aria-hidden className="af-branch-stem" data-current={onPath} data-preview-branch={body.isDashed || undefined}
      style={{ color: body.railColor }}/>}
    {onToggle && <button type="button" aria-expanded={expanded} aria-label={label} title={label}
      className="af-rail-toggle"
      onClick={event => { event.stopPropagation(); onToggle() }}>
      {expanded ? <ChevronDown size={14}/> : <ChevronRight size={14}/>}
    </button>}
  </div>
}
