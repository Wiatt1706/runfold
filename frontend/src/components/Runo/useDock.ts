import { useLayoutEffect, useRef, useState } from 'react'
import { clamp, defaultSize, dockFrame, dragAnchor, interpolate, physicalRect, resizeFrame, type Anchor, type DockSize, type Frame, type Stage } from './geometry'
import { native, type Native } from './desktop'

// Only one IPC call in flight. Replace any intermediate pending frame with the
// latest one, including the final frame if the animation has already stopped.
function clipper(bridge: Native) {
  let pending: { rect: number[]; shadow: boolean } | undefined
  let busy = false
  let last = ''
  return async (frame: Frame, shadow: boolean) => {
    pending = { rect: physicalRect(frame, window.devicePixelRatio), shadow }
    if (busy) return
    busy = true
    try {
      while (pending) {
        const args = pending
        pending = undefined
        const key = args.rect.join() + args.shadow
        if (key === last) continue
        await bridge.invoke('clip', args)
        last = key
      }
    } catch (error) {
      console.error('Runo window clipping failed', error)
      await bridge.invoke('quit')
    } finally {
      busy = false
    }
  }
}

const clip = native && clipper(native)
const positionKey = 'runfold.runo.position.v1'
const sizeKey = 'runfold.runo.size.v1'
function initialSize(): DockSize {
  try {
    const size = JSON.parse(localStorage.getItem(sizeKey) || 'null')
    if (Object.keys(defaultSize).every(k => Number.isFinite(size?.[k]) && size[k] > 0)) {
      return { width: size.width, height: size.height, editorWidth: size.editorWidth }
    }
  } catch { /* Use defaults. */ }
  return { ...defaultSize }
}

function initialPosition(): Anchor {
  try {
    const pos = JSON.parse(localStorage.getItem(positionKey) || 'null')
    if (Number.isFinite(pos?.x) && Number.isFinite(pos?.y) && pos.x >= 0 && pos.x <= 1 && pos.y >= 0 && pos.y <= 1) {
      return { x: pos.x * innerWidth, y: pos.y * innerHeight,
        side: pos.side === 'left' || pos.side === 'right' ? pos.side : undefined }
    }
  } catch { /* Storage may be disabled. */ }
  return { x: innerWidth / 2 + Math.min(484, innerWidth - 28) / 2 - 30, y: innerHeight * .75 }
}

export function useDock(stage: Stage, reduced: boolean) {
  const ref = useRef<HTMLDivElement>(null)
  const frame = useRef<Frame>()
  const [dragging, setDragging] = useState(false)
  const relayout = useRef<(stage: Stage, reduced: boolean, reset?: boolean) => void>()

  useLayoutEffect(() => {
    const dock = ref.current!
    const size = initialSize()
    let anchor = initialPosition()
    let raf = 0, dragFrame = 0
    let currentStage = stage
    let drag: { id: number; x: number; y: number; start: Frame; edge: string } | undefined
    let moved = false
    const draw = (f: Frame) => {
      const previous = frame.current
      frame.current = f
      const css = dock.style
      if (previous?.x !== f.x || previous?.y !== f.y) css.transform = `translate3d(${f.x}px, ${f.y}px, 0)`
      if (previous?.width !== f.width) css.width = f.width + 'px'
      if (previous?.height !== f.height) css.height = f.height + 'px'
      if (previous?.progress !== f.progress) css.setProperty('--p', String(f.progress))
      if (previous?.open !== f.open) css.setProperty('--open', String(f.open))
      if (previous?.extra !== f.extra) css.setProperty('--extra', f.extra + 'px')
      void clip?.(f, currentStage !== 'boot')
    }
    const layout = (animate = false) => {
      cancelAnimationFrame(raf)
      const from = frame.current
      const to = dockFrame(currentStage, anchor, innerWidth, innerHeight, size)
      const side = anchor.side ?? (anchor.x < innerWidth / 2 ? 'left' : 'right')
      if ((!from?.extra || to.extra) && dock.dataset.side !== side) dock.dataset.side = side
      const finish = () => {
        draw(to)
        delete dock.dataset.moving
        if (!to.extra && dock.dataset.side !== side) dock.dataset.side = side
      }
      if (!animate || !from ||
        (Object.keys(to) as (keyof Frame)[]).every(k => to[k] === from[k])) return finish()
      dock.dataset.moving = 'true'
      const duration = from.width === to.width && from.height !== to.height ? 330
        : from.progress || to.progress ? 510 : 460
      const start = performance.now()
      const tick = (now: number) => {
        const t = clamp((now - start) / duration, 0, 1)
        if (t === 1) return finish()
        draw(interpolate(from, to, t))
        raf = requestAnimationFrame(tick)
      }
      raf = requestAnimationFrame(tick)
    }
    const down = (e: PointerEvent) => {
      moved = false
      const target = e.target as HTMLElement
      const grip = target.closest<HTMLElement>('[data-grip],[data-resize]')
      if (e.button || !e.isPrimary || !grip ||
        target.closest('button:not([data-grip]),textarea,input')) return
      // The native hit region ends immediately at the orb. Capture before the
      // first movement so even a quick flick cannot fall through to the desktop.
      grip.setPointerCapture(e.pointerId)
      if (dock.dataset.moving) layout()
      drag = { id: e.pointerId, x: e.clientX, y: e.clientY, start: frame.current!, edge: grip.dataset.resize || '' }
      setDragging(true)
    }
    const move = (e: PointerEvent) => {
      if (!drag || e.pointerId !== drag.id) return
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y
      if (!moved && Math.hypot(dx, dy) < 4) return
      moved = true
      const right = dock.dataset.side === 'right'
      if (drag.edge) {
        const next = resizeFrame(drag.start, drag.edge, dx, dy, innerWidth, innerHeight)
        if (/[we]/.test(drag.edge)) size[next.extra ? 'editorWidth' : 'width'] = next.width
        if (/[ns]/.test(drag.edge)) size.height = next.height
        anchor = { x: next.x + (right ? next.width - 30 : 30), y: next.y + next.height - 30,
          side: right ? 'right' : 'left' }
      } else {
        anchor = dragAnchor(drag.start, dx, dy, innerWidth, innerHeight, right)
      }
      if (!dragFrame) dragFrame = requestAnimationFrame(() => { dragFrame = 0; layout() })
    }
    const end = (event: Event) => {
      if (!drag || event instanceof PointerEvent && event.pointerId !== drag.id) return
      drag = undefined
      setDragging(false)
      if (!moved) return
      try {
        localStorage.setItem(sizeKey, JSON.stringify(size))
        const { x, y, side } = anchor
        localStorage.setItem(positionKey, JSON.stringify({ x: x / innerWidth, y: y / innerHeight, side }))
      } catch { /* The current session still keeps its position. */ }
    }
    const click = (e: MouseEvent) => {
      if (moved && e.detail) {
        e.stopPropagation()
        e.preventDefault()
      }
      moved = false
    }
    const resize = () => layout()
    relayout.current = (nextStage, instant, reset) => {
      if (reset) {
        Object.assign(size, defaultSize)
        try { localStorage.removeItem(sizeKey) } catch { /* Keep defaults for this session. */ }
      }
      currentStage = nextStage
      layout(!drag && !instant)
    }
    const controller = new AbortController()
    const { signal } = controller
    dock.addEventListener('pointerdown', down, { signal })
    window.addEventListener('pointermove', move, { signal })
    window.addEventListener('pointerup', end, { signal })
    window.addEventListener('pointercancel', end, { signal })
    window.addEventListener('blur', end, { signal })
    dock.addEventListener('lostpointercapture', end, { signal })
    dock.addEventListener('click', click, { capture: true, signal })
    window.addEventListener('resize', resize, { signal })
    return () => {
      controller.abort()
      cancelAnimationFrame(raf)
      cancelAnimationFrame(dragFrame)
    }
  }, [])
  useLayoutEffect(() => relayout.current?.(stage, reduced), [stage, reduced])
  return { ref, dragging, resetSize: () => relayout.current?.(stage, reduced, true) }
}
