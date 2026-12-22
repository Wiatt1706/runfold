import type { CanvasGroup, RemotePeer, StreamLodTier } from '../../types'

export interface ViewportTransform {
  x: number
  y: number
  zoom: number
}

export interface WorldRect {
  id: string
  x: number
  y: number
  w: number
  h: number
}

export interface SnapGuide {
  orientation: 'v' | 'h'
  pos: number
  from: number
  to: number
  kind: 'edge' | 'center' | 'spacing'
  label?: string
}

export const MIN_ZOOM = 0.04
export const MAX_ZOOM = 2.5
export const DEFAULT_GAP = 24
export const GRID_STEP = 24
export const OVERVIEW_ZOOM = 0.65

export function groupBounds(group: CanvasGroup, zoom: number, headerRoom = 112) {
  const compact = zoom < OVERVIEW_ZOOM
  const room = group.collapsed ? 112 : headerRoom
  const headerScale = compact ? Math.max(1, Math.min(0.9 / zoom, group.width / 276, (room - 2) / 23)) : 1
  return {
    id: group.id, x: group.x, y: group.y,
    w: group.collapsed ? 276 * headerScale : group.width,
    h: group.collapsed ? (compact ? 23 * headerScale + 2 : 46) : group.height,
    headerScale,
  }
}

export function clampZoom(z: number): number {
  return Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, Number.isFinite(z) ? z : 0.9))
}

export function screenToWorld(sx: number, sy: number, vp: ViewportTransform): { x: number; y: number } {
  return {
    x: (sx - vp.x) / vp.zoom,
    y: (sy - vp.y) / vp.zoom,
  }
}

export function worldToScreen(wx: number, wy: number, vp: ViewportTransform): { x: number; y: number } {
  return {
    x: wx * vp.zoom + vp.x,
    y: wy * vp.zoom + vp.y,
  }
}

export function zoomAroundPoint(
  vp: ViewportTransform,
  nextZoomRaw: number,
  anchorScreenX: number,
  anchorScreenY: number,
): ViewportTransform {
  const nextZoom = clampZoom(nextZoomRaw)
  const world = screenToWorld(anchorScreenX, anchorScreenY, vp)
  return {
    zoom: nextZoom,
    x: anchorScreenX - world.x * nextZoom,
    y: anchorScreenY - world.y * nextZoom,
  }
}

export function fitBoundsToViewport(
  rects: WorldRect[],
  viewW: number,
  viewH: number,
  padding = 64,
): ViewportTransform {
  if (!rects.length || viewW <= 0 || viewH <= 0) {
    return { x: 40, y: 40, zoom: 0.9 }
  }
  let minX = Infinity
  let minY = Infinity
  let maxX = -Infinity
  let maxY = -Infinity
  for (const r of rects) {
    if (r.x < minX) minX = r.x
    if (r.y < minY) minY = r.y
    if (r.x + r.w > maxX) maxX = r.x + r.w
    if (r.y + r.h > maxY) maxY = r.y + r.h
  }
  const contentW = Math.max(120, maxX - minX)
  const contentH = Math.max(120, maxY - minY)
  const availW = Math.max(100, viewW - padding * 2)
  const availH = Math.max(100, viewH - padding * 2)
  const zoom = clampZoom(Math.min(rects.length === 1 ? 1.75 : 1.15, availW / contentW, availH / contentH))
  const cx = minX + contentW / 2
  const cy = minY + contentH / 2
  return {
    zoom,
    x: viewW / 2 - cx * zoom,
    y: viewH / 2 - cy * zoom,
  }
}

/**
 * Figma-grade smart snapping engine:
 * - Aligns left / centerX / right and top / centerY / bottom edges against sibling rects
 * - Snaps standard 24px spacing gutters between adjacent aligned cards
 * - Falls back to subtle 16px grid snap when no stronger sibling match exists
 */
export function computeSmartSnap(
  moving: WorldRect,
  siblings: WorldRect[],
  zoom: number,
  enabled = true,
  gridStep = 0,
): { x: number; y: number; guides: SnapGuide[] } {
  if (!enabled) return { x: moving.x, y: moving.y, guides: [] }

  const threshold = Math.max(5, Math.min(18, 9 / Math.max(0.2, zoom)))
  let bestDx = Infinity
  let bestDy = Infinity
  let snapX = moving.x
  let snapY = moving.y
  let guideX: SnapGuide | null = null
  let guideY: SnapGuide | null = null

  const mLeft = moving.x
  const mRight = moving.x + moving.w
  const mTop = moving.y
  const mBottom = moving.y + moving.h

  for (const s of siblings) {
    if (s.id === moving.id) continue
    const sLeft = s.x
    const sRight = s.x + s.w
    const sCx = s.x + s.w / 2
    const sTop = s.y
    const sBottom = s.y + s.h
    const sCy = s.y + s.h / 2

    const vSpanFrom = Math.min(mTop, sTop) - 10
    const vSpanTo = Math.max(mBottom, sBottom) + 10
    const hSpanFrom = Math.min(mLeft, sLeft) - 10
    const hSpanTo = Math.max(mRight, sRight) + 10

    // X-axis edge & center alignments
    const xCandidates: Array<{ targetX: number; guidePos: number; kind: SnapGuide['kind']; label?: string }> = [
      { targetX: sLeft, guidePos: sLeft, kind: 'edge' },
      { targetX: sRight - moving.w, guidePos: sRight, kind: 'edge' },
      { targetX: sRight, guidePos: sRight, kind: 'edge' },
      { targetX: sLeft - moving.w, guidePos: sLeft, kind: 'edge' },
      { targetX: sCx - moving.w / 2, guidePos: sCx, kind: 'center' },
      // Standard 24px spacing gutters
      { targetX: sRight + DEFAULT_GAP, guidePos: sRight + DEFAULT_GAP / 2, kind: 'spacing', label: `${DEFAULT_GAP}px` },
      { targetX: sLeft - DEFAULT_GAP - moving.w, guidePos: sLeft - DEFAULT_GAP / 2, kind: 'spacing', label: `${DEFAULT_GAP}px` },
    ]
    for (const c of xCandidates) {
      const diff = Math.abs(moving.x - c.targetX)
      if (diff <= threshold && diff < bestDx) {
        bestDx = diff
        snapX = c.targetX
        guideX = {
          orientation: 'v',
          pos: c.guidePos,
          from: vSpanFrom,
          to: vSpanTo,
          kind: c.kind,
          label: c.label,
        }
      }
    }

    // Y-axis edge & center alignments
    const yCandidates: Array<{ targetY: number; guidePos: number; kind: SnapGuide['kind']; label?: string }> = [
      { targetY: sTop, guidePos: sTop, kind: 'edge' },
      { targetY: sBottom - moving.h, guidePos: sBottom, kind: 'edge' },
      { targetY: sBottom, guidePos: sBottom, kind: 'edge' },
      { targetY: sTop - moving.h, guidePos: sTop, kind: 'edge' },
      { targetY: sCy - moving.h / 2, guidePos: sCy, kind: 'center' },
      { targetY: sBottom + DEFAULT_GAP, guidePos: sBottom + DEFAULT_GAP / 2, kind: 'spacing', label: `${DEFAULT_GAP}px` },
      { targetY: sTop - DEFAULT_GAP - moving.h, guidePos: sTop - DEFAULT_GAP / 2, kind: 'spacing', label: `${DEFAULT_GAP}px` },
    ]
    for (const c of yCandidates) {
      const diff = Math.abs(moving.y - c.targetY)
      if (diff <= threshold && diff < bestDy) {
        bestDy = diff
        snapY = c.targetY
        guideY = {
          orientation: 'h',
          pos: c.guidePos,
          from: hSpanFrom,
          to: hSpanTo,
          kind: c.kind,
          label: c.label,
        }
      }
    }
  }

  // Quantize freehand drag cleanly to the 24px pixel-block rhythm when no sibling edge/gutter caught
  if (bestDx === Infinity && gridStep > 1) {
    snapX = Math.round(moving.x / gridStep) * gridStep
  }
  if (bestDy === Infinity && gridStep > 1) {
    snapY = Math.round(moving.y / gridStep) * gridStep
  }

  const guides: SnapGuide[] = []
  if (guideX) guides.push(guideX)
  if (guideY) guides.push(guideY)
  return { x: Math.round(snapX), y: Math.round(snapY), guides }
}

/**
 * Spatial viewport culling: returns IDs of nodes intersecting the visible screen + overscan margin.
 */
export function computeVisibleIds(
  rects: WorldRect[],
  vp: ViewportTransform,
  viewW: number,
  viewH: number,
  overscanPx = 180,
): Set<string> {
  const visible = new Set<string>()
  if (viewW <= 0 || viewH <= 0) return visible
  const minW = screenToWorld(-overscanPx, -overscanPx, vp)
  const maxW = screenToWorld(viewW + overscanPx, viewH + overscanPx, vp)
  for (const r of rects) {
    if (r.x + r.w >= minW.x && r.x <= maxW.x && r.y + r.h >= minW.y && r.y <= maxW.y) {
      visible.add(r.id)
    }
  }
  return visible
}

/**
 * Adaptive LOD stream tier calculator:
 * Scales bitrate & FPS strictly by on-screen rendered size + fleet density + focus state
 * so 100 simultaneous devices stay ultra-responsive with minimal network spend.
 */
export function computeLodTier(params: {
  visible: boolean
  collapsed: boolean
  focused: boolean
  hovered: boolean
  renderedWidthPx: number
  bandwidthMode: 'auto' | 'eco' | 'high'
  visibleCount: number
}): StreamLodTier {
  const { visible, collapsed, focused, hovered, renderedWidthPx, bandwidthMode, visibleCount } = params
  if (focused) return 'clear'
  if (!visible || collapsed) return 'paused'

  if (bandwidthMode === 'eco') {
    if (hovered && renderedWidthPx >= 240) return 'thumb'
    return renderedWidthPx >= 420 ? 'thumb' : 'micro'
  }

  // Dense fleet view (e.g., 30-100 devices visible simultaneously at zoomed-out scale):
  // automatically throttle unhovered cards to ultra-lean `micro` (<=18 KB/s, 0 B/s static).
  if (visibleCount >= 28 && !hovered && renderedWidthPx < 240) {
    return 'micro'
  }

  if (bandwidthMode === 'high') {
    if (renderedWidthPx < 140) return 'micro'
    if (renderedWidthPx < 280) return 'thumb'
    if (renderedWidthPx < 520) return 'preview'
    return 'balanced'
  }

  // Default 'auto' smart cost-effective tiering
  if (hovered && renderedWidthPx >= 260) {
    return renderedWidthPx >= 520 ? 'balanced' : 'preview'
  }
  if (renderedWidthPx < 175) return 'micro'
  if (renderedWidthPx < 360) return 'thumb'
  if (renderedWidthPx < 640) return 'preview'
  return 'balanced'
}

/**
 * Clean Figma-like tidy layout arranging grouped devices neatly inside their frames
 * and ungrouped devices in aligned rows with uniform 24px gutters.
 */
export function autoTidyLayout(
  peers: RemotePeer[],
  groups: CanvasGroup[],
  aspect = 1.6,
): {
  peers: Array<{ id: string; canvas_x: number; canvas_y: number; canvas_w: number; canvas_h: number; group_id: string }>
  groups: Array<{ id: string; x: number; y: number; width: number; height: number }>
} {
  const peerUpdates: Array<{ id: string; canvas_x: number; canvas_y: number; canvas_w: number; canvas_h: number; group_id: string }> = []
  const groupUpdates: Array<{ id: string; x: number; y: number; width: number; height: number }> = []

  const groupPadX = 24
  const groupHeaderH = peers.length >= 36 ? 112 : 52
  const groupPadBottom = 24
  const gap = DEFAULT_GAP

  const packCards = (items: RemotePeer[], startX: number, startY: number, maxCols: number) => {
    // Sort desktops before mobiles so every row has uniform height & crisp visual alignment!
    const desktops = items.filter(p => p.device_kind !== 'mobile')
    const mobiles = items.filter(p => p.device_kind === 'mobile')
    const batches = [
      { list: desktops, cols: maxCols, w: 360, h: 236 },
      { list: mobiles, cols: Math.max(maxCols, Math.round(maxCols * 1.85)), w: 184, h: 348 },
    ]
    let cursorY = startY
    let maxRight = startX
    let any = false
    for (const batch of batches) {
      if (!batch.list.length) continue
      if (any) cursorY += gap
      any = true
      let cursorX = startX
      let col = 0
      for (const p of batch.list) {
        if (col >= batch.cols) {
          cursorX = startX
          cursorY += batch.h + gap
          col = 0
        }
        peerUpdates.push({ id: p.id, canvas_x: cursorX, canvas_y: cursorY, canvas_w: batch.w, canvas_h: batch.h, group_id: p.group_id })
        maxRight = Math.max(maxRight, cursorX + batch.w)
        cursorX += batch.w + gap
        col++
      }
      cursorY += batch.h
    }
    return {
      width: Math.max(320, maxRight - startX),
      height: Math.max(180, cursorY - startY),
    }
  }

  // Match the row length to the available canvas, including narrow split views.
  let groupCols = 1
  let bestFit = Infinity
  for (let cols = 1; cols <= groups.length; cols++) {
    const extent = Math.max(cols * 1.55 / aspect, Math.ceil(groups.length / cols))
    if (extent < bestFit) {
      bestFit = extent
      groupCols = cols
    }
  }
  let nextGroupX = 56
  let nextGroupY = 56
  let rowGroupMaxH = 0
  let groupCol = 0

  for (const g of groups) {
    const members = peers.filter(p => p.group_id === g.id)
    const cols = members.length <= 2 ? Math.max(1, members.length) : members.length <= 6 ? 3 : members.length <= 12 ? 4 : 5
    const inner = packCards(members, nextGroupX + groupPadX, nextGroupY + groupHeaderH, cols)
    const gw = inner.width + groupPadX * 2
    const gh = inner.height + groupHeaderH + groupPadBottom
    groupUpdates.push({ id: g.id, x: nextGroupX, y: nextGroupY, width: gw, height: gh })
    nextGroupX += gw + 48
    rowGroupMaxH = Math.max(rowGroupMaxH, gh)
    groupCol++
    if (groupCol >= groupCols) {
      nextGroupX = 56
      nextGroupY += rowGroupMaxH + 144
      rowGroupMaxH = 0
      groupCol = 0
    }
  }

  const ungrouped = peers.filter(p => !p.group_id || !groups.some(g => g.id === p.group_id))
  if (ungrouped.length) {
    const useLastRow = groupCol > 0 && ungrouped.length <= 4
    const weightedCount = ungrouped.reduce((n, p) => n + (p.device_kind === 'mobile' ? 0.77 : 1), 0)
    const cols = Math.max(1, Math.ceil(Math.sqrt(weightedCount * aspect * 260 / 384)))
    packCards(ungrouped, useLastRow ? nextGroupX : 56,
      useLastRow || !groupCol ? nextGroupY : nextGroupY + rowGroupMaxH + 48, cols)
  }

  return { peers: peerUpdates, groups: groupUpdates }
}

export function estimateBandwidthSavingsPct(totalDevices: number, activeBytesPerSec: number): number {
  if (totalDevices <= 0) return 0
  // Unoptimized baseline: every device continuously streaming clear 1080p (~1.1 MB/s)
  const naiveBaseline = totalDevices * 1_100_000
  const ratio = 1 - activeBytesPerSec / naiveBaseline
  return Math.max(0, Math.min(99, Math.round(ratio * 100)))
}

/**
 * Find a clean, non-overlapping grid slot for a newly added device so it lands
 * neatly alongside existing devices/groups without ever stacking on top of them.
 */
export function findNextCleanSlot(
  w: number,
  h: number,
  existingPeers: RemotePeer[],
  existingGroups: CanvasGroup[],
): { x: number; y: number } {
  const occupied: Array<{ x: number; y: number; w: number; h: number }> = [
    ...existingPeers.map(p => ({ x: p.canvas_x, y: p.canvas_y, w: p.canvas_w, h: p.canvas_h })),
    ...existingGroups.map(g => ({ x: g.x, y: g.y, w: g.collapsed ? 240 : g.width, h: g.collapsed ? 40 : g.height })),
  ]
  if (!occupied.length) return { x: 72, y: 84 }

  const gap = DEFAULT_GAP
  const minX = Math.min(...occupied.map(r => r.x))
  const minY = Math.min(...occupied.map(r => r.y))
  const overlaps = (cx: number, cy: number) =>
    occupied.some(r => cx < r.x + r.w + gap - 4 && cx + w + gap - 4 > r.x && cy < r.y + r.h + gap - 4 && cy + h + gap - 4 > r.y)

  const stepX = Math.max(w + gap, 216)
  const stepY = Math.max(h + gap, 260)
  for (let row = 0; row < 20; row++) {
    for (let col = 0; col < 5; col++) {
      const cx = Math.round(minX + col * stepX)
      const cy = Math.round(minY + row * stepY)
      if (!overlaps(cx, cy)) return { x: cx, y: cy }
    }
  }
  const maxY = Math.max(...occupied.map(r => r.y + r.h))
  return { x: Math.round(minX), y: Math.round(maxY + gap * 2) }
}

/**
 * Neatly arrange ONLY a selected subset of devices starting from their top-left bounding box.
 */
export function tidySelectedPeers(
  selectedPeers: RemotePeer[],
): Array<{ id: string; canvas_x: number; canvas_y: number }> {
  if (selectedPeers.length < 2) return []
  const originX = Math.round(Math.min(...selectedPeers.map(p => p.canvas_x)))
  const originY = Math.round(Math.min(...selectedPeers.map(p => p.canvas_y)))
  const cols = Math.min(4, Math.max(2, Math.ceil(Math.sqrt(selectedPeers.length))))
  const gap = DEFAULT_GAP

  const sorted = [...selectedPeers].sort((a, b) =>
    a.device_kind === b.device_kind ? a.name.localeCompare(b.name) : a.device_kind === 'desktop' ? -1 : 1,
  )
  const updates: Array<{ id: string; canvas_x: number; canvas_y: number }> = []
  let cx = originX
  let cy = originY
  let rowH = 0
  let col = 0
  for (const p of sorted) {
    if (col >= cols) {
      cx = originX
      cy += rowH + gap
      rowH = 0
      col = 0
    }
    updates.push({ id: p.id, canvas_x: cx, canvas_y: cy })
    cx += p.canvas_w + gap
    rowH = Math.max(rowH, p.canvas_h)
    col++
  }
  return updates
}
