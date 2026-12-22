import React, { useMemo } from 'react'
import type { CanvasGroup, RemotePeer } from '../../types'
import { clampZoom, groupBounds, screenToWorld, type ViewportTransform } from './canvasMath'

interface Props {
  peers: RemotePeer[]
  groups: CanvasGroup[]
  viewport: ViewportTransform
  stageW: number
  stageH: number
  onPanTo: (nextX: number, nextY: number, commit?: boolean) => void
}

const MIN_THUMB_PX = 40

/**
 * Clean, responsive horizontal & vertical proportional scrollbars for the infinite Control Canvas.
 * Dragging a thumb pans 1:1 across the world; clicking a track jumps smoothly to that position.
 */
export const CanvasScrollbars: React.FC<Props> = ({
  peers,
  groups,
  viewport,
  stageW,
  stageH,
  onPanTo,
}) => {
  const model = useMemo(() => {
    if (stageW <= 0 || stageH <= 0) return null
    const zoom = clampZoom(viewport.zoom)
    const vpTL = screenToWorld(0, 0, viewport)
    const vpBR = screenToWorld(stageW, stageH, viewport)
    const vpW = Math.max(1, vpBR.x - vpTL.x)
    const vpH = Math.max(1, vpBR.y - vpTL.y)

    let cMinX = 0
    let cMinY = 0
    let cMaxX = Math.max(960, vpW)
    let cMaxY = Math.max(600, vpH)

    if (peers.length > 0 || groups.length > 0) {
      cMinX = Infinity
      cMinY = Infinity
      cMaxX = -Infinity
      cMaxY = -Infinity
      for (const p of peers) {
        if (!Number.isFinite(p.canvas_x) || !Number.isFinite(p.canvas_y)) continue
        if (p.canvas_x < cMinX) cMinX = p.canvas_x
        if (p.canvas_y < cMinY) cMinY = p.canvas_y
        if (p.canvas_x + p.canvas_w > cMaxX) cMaxX = p.canvas_x + p.canvas_w
        if (p.canvas_y + p.canvas_h > cMaxY) cMaxY = p.canvas_y + p.canvas_h
      }
      for (const g of groups) {
        const { w: gw, h: gh } = groupBounds(g, zoom)
        if (g.x < cMinX) cMinX = g.x
        if (g.y < cMinY) cMinY = g.y
        if (g.x + gw > cMaxX) cMaxX = g.x + gw
        if (g.y + gh > cMaxY) cMaxY = g.y + gh
      }
      if (!Number.isFinite(cMinX)) {
        cMinX = 0; cMinY = 0; cMaxX = 960; cMaxY = 600
      }
    }

    const pad = 220 / zoom
    const minX = Math.min(cMinX - pad, vpTL.x)
    const maxX = Math.max(cMaxX + pad, vpBR.x)
    const minY = Math.min(cMinY - pad, vpTL.y)
    const maxY = Math.max(cMaxY + pad, vpBR.y)

    const totalW = Math.max(vpW + 1, maxX - minX)
    const totalH = Math.max(vpH + 1, maxY - minY)

    const trackW = Math.max(80, stageW - 28)
    const trackH = Math.max(80, stageH - 28)

    const thumbW = Math.max(MIN_THUMB_PX, Math.min(trackW, (vpW / totalW) * trackW))
    const thumbH = Math.max(MIN_THUMB_PX, Math.min(trackH, (vpH / totalH) * trackH))

    const scrollRangeX = Math.max(1, totalW - vpW)
    const scrollRangeY = Math.max(1, totalH - vpH)
    const trackRangeX = Math.max(1, trackW - thumbW)
    const trackRangeY = Math.max(1, trackH - thumbH)

    const thumbLeft = Math.max(0, Math.min(trackRangeX, ((vpTL.x - minX) / scrollRangeX) * trackRangeX))
    const thumbTop = Math.max(0, Math.min(trackRangeY, ((vpTL.y - minY) / scrollRangeY) * trackRangeY))

    return {
      zoom,
      minX,
      minY,
      vpW,
      vpH,
      scrollRangeX,
      scrollRangeY,
      trackW,
      trackH,
      thumbW,
      thumbH,
      trackRangeX,
      trackRangeY,
      thumbLeft,
      thumbTop,
      hasOverflowX: totalW > vpW * 1.03,
      hasOverflowY: totalH > vpH * 1.03,
    }
  }, [peers, groups, viewport, stageW, stageH])

  if (!model) return null

  const startDragH = (e: React.PointerEvent) => {
    e.stopPropagation()
    e.preventDefault()
    const startClientX = e.clientX
    const startThumbLeft = model.thumbLeft
    const { minX, scrollRangeX, trackRangeX, zoom } = model
    const curY = viewport.y
    let lastX = viewport.x

    const onMove = (ev: PointerEvent) => {
      const nextThumb = Math.max(0, Math.min(trackRangeX, startThumbLeft + (ev.clientX - startClientX)))
      const worldLeft = minX + (nextThumb / trackRangeX) * scrollRangeX
      lastX = -worldLeft * zoom
      onPanTo(lastX, curY, false)
    }
    const onUp = () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
      onPanTo(lastX, curY, true)
    }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
  }

  const startDragV = (e: React.PointerEvent) => {
    e.stopPropagation()
    e.preventDefault()
    const startClientY = e.clientY
    const startThumbTop = model.thumbTop
    const { minY, scrollRangeY, trackRangeY, zoom } = model
    const curX = viewport.x
    let lastY = viewport.y

    const onMove = (ev: PointerEvent) => {
      const nextThumb = Math.max(0, Math.min(trackRangeY, startThumbTop + (ev.clientY - startClientY)))
      const worldTop = minY + (nextThumb / trackRangeY) * scrollRangeY
      lastY = -worldTop * zoom
      onPanTo(curX, lastY, false)
    }
    const onUp = () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
      onPanTo(curX, lastY, true)
    }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
  }

  const jumpH = (e: React.PointerEvent) => {
    if (e.target !== e.currentTarget) return
    e.stopPropagation()
    const rect = e.currentTarget.getBoundingClientRect()
    const clickPos = e.clientX - rect.left - model.thumbW / 2
    const ratio = Math.max(0, Math.min(1, clickPos / model.trackRangeX))
    const worldLeft = model.minX + ratio * model.scrollRangeX
    onPanTo(-worldLeft * model.zoom, viewport.y, true)
  }

  const jumpV = (e: React.PointerEvent) => {
    if (e.target !== e.currentTarget) return
    e.stopPropagation()
    const rect = e.currentTarget.getBoundingClientRect()
    const clickPos = e.clientY - rect.top - model.thumbH / 2
    const ratio = Math.max(0, Math.min(1, clickPos / model.trackRangeY))
    const worldTop = model.minY + ratio * model.scrollRangeY
    onPanTo(viewport.x, -worldTop * model.zoom, true)
  }

  return (
    <>
      <div
        className="cc-scrollbar cc-scrollbar-h"
        data-active={model.hasOverflowX}
        role="scrollbar"
        aria-orientation="horizontal"
        aria-label="画布水平滚动条"
        aria-valuenow={Math.round((model.thumbLeft / model.trackRangeX) * 100)}
        onPointerDown={jumpH}
      >
        <div
          className="cc-scrollbar-thumb"
          style={{
            width: model.thumbW,
            transform: `translate3d(${model.thumbLeft}px, 0, 0)`,
          }}
          onPointerDown={startDragH}
        />
      </div>

      <div
        className="cc-scrollbar cc-scrollbar-v"
        data-active={model.hasOverflowY}
        role="scrollbar"
        aria-orientation="vertical"
        aria-label="画布垂直滚动条"
        aria-valuenow={Math.round((model.thumbTop / model.trackRangeY) * 100)}
        onPointerDown={jumpV}
      >
        <div
          className="cc-scrollbar-thumb"
          style={{
            height: model.thumbH,
            transform: `translate3d(0, ${model.thumbTop}px, 0)`,
          }}
          onPointerDown={startDragV}
        />
      </div>
    </>
  )
}
