import { useLayoutEffect, useMemo, useRef } from 'react'
import { ChevronDown, ChevronRight } from 'lucide-react'
import type { FlowRow } from './stepTree'

export const FLOW_GUTTER_W = 44
const TRUNK = '#bdcadc'

function getRailX(track: number) {
  // Leave room for the title even inside deeply nested groups.
  return 10 + Math.min(4, track) * 16 + Math.round(16 * Math.log2(1 + Math.max(0, track - 4)))
}

export function getRailIndent(depth: number) {
  return getRailX(depth) + 13
}

type Span = { header: Extract<FlowRow, { kind: 'branch_header' }>; start: number; end: number }

// Headers and footers are nested, even for an empty lane or an inline component preview.
function branchSpans(rows: FlowRow[]) {
  const spans: Span[] = []
  const stack: Span[] = []
  let turn = 0
  for (const row of rows) {
    if (row.kind === 'branch_header') {
      const span = { header: row, start: turn++, end: -1 }
      spans.push(span)
      stack.push(span)
    } else if (row.kind === 'branch_footer') {
      const span = stack.pop()
      if (span) span.end = turn++
    }
  }
  return spans
}

function branchPath(parent: number, child: number, fork: number, merge: number) {
  // Vertical tangents at both ends keep the return smooth across adjacent branches.
  const bend = Math.min(8, (merge - fork) / 3)
  return `M${parent} ${fork - bend} C${parent} ${fork + 2} ${child} ${fork - 2} ${child} ${fork + bend} ` +
    `V${merge - bend} C${child} ${merge + 2} ${parent} ${merge - 2} ${parent} ${merge + bend}`
}

export function branchTrail(rows: FlowRow[], id?: string | null) {
  const stack: string[] = []
  if (!id) return new Set<string>()
  for (const row of rows) {
    if (row.kind === 'step' && row.key === id) break
    if (row.kind === 'branch_header') stack.push(row.key)
    if (row.kind === 'branch_footer') stack.pop()
  }
  return new Set(stack)
}

/** One SVG path per branch. Resizing a card moves its joins without restarting any dashes. */
export function FlowRails({ rows, trail }: { rows: FlowRow[]; trail: Set<string> }) {
  const svgRef = useRef<SVGSVGElement>(null)
  const spans = useMemo(() => branchSpans(rows), [rows])
  const trunk = getRailX(0)
  const depth = spans.reduce((level, span) => Math.max(level, span.header.toTrack), 0)

  useLayoutEffect(() => {
    const svg = svgRef.current
    const host = svg?.parentElement
    if (!svg || !host || !spans.length) return
    const turns = host.querySelectorAll<HTMLElement>('[data-rail-turn]')
    const paths = svg.querySelectorAll<SVGPathElement>('path[data-branch]')
    const measure = () => {
      const positions = Array.from(turns, el => el.offsetTop + el.offsetHeight / 2)
      spans.forEach(({ header, start, end }, index) => {
        const d = branchPath(getRailX(header.fromTrack), getRailX(header.toTrack),
          positions[start], positions[end])
        if (paths[index].getAttribute('d') !== d) paths[index].setAttribute('d', d)
      })
    }
    measure()
    const observer = new ResizeObserver(measure)
    for (const row of host.children) if (row !== svg) observer.observe(row)
    return () => observer.disconnect()
  }, [spans])

  return <svg ref={svgRef} aria-hidden="true" className="af-flow-rails absolute top-0 pointer-events-none overflow-visible"
    style={{ left: FLOW_GUTTER_W, height: 'calc(100% - 20px)' }} width={getRailIndent(depth)} fill="none"
    strokeWidth={1.6} strokeLinecap="round">
    <line x1={trunk} x2={trunk} y1="14" y2="100%" stroke={TRUNK}/>
    {spans.map(({header}) => <path key={header.key} data-branch={header.branch}
      data-current={trail.has(header.key)} stroke={header.railColor} strokeDasharray={header.isDashed ? '3 5' : undefined}/>)}
    <circle cx={trunk} cy="100%" r={4} fill="#fff" stroke={TRUNK}/>
    <circle cx={trunk} cy={14} r={5} fill="#fff" stroke="#496bdf"/>
    <circle cx={trunk} cy={14} r={2} fill="#496bdf"/>
  </svg>
}

export function StepRailCell({ track, color, active, expanded, onToggle }: {
  track: number
  color: string
  active: boolean
  expanded?: boolean
  onToggle?: () => void
}) {
  const label = expanded ? '折叠嵌套步骤' : '展开嵌套步骤'
  return <div data-rail-cell data-current={active} className="relative shrink-0 select-none"
    style={{ width: getRailIndent(track), color }}>
    {onToggle ? <button type="button" aria-expanded={expanded} aria-label={label} title={label}
      className="af-rail-toggle"
      style={{ left: getRailX(track) }}
      onClick={event => { event.stopPropagation(); onToggle() }}>
      {expanded ? <ChevronDown size={13}/> : <ChevronRight size={13}/>}
    </button> : <span aria-hidden className="af-rail-pin" style={{ left: getRailX(track) }}/>}
  </div>
}
