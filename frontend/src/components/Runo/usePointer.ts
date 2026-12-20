import { useEffect, useRef, type RefObject } from 'react'
import { native } from './desktop'

function center(button: HTMLButtonElement) {
  const { x, y, width, height } = button.getBoundingClientRect()
  return [x + width / 2, y + height / 2]
}

// The desktop shell draws a non-interactive pointer on its own thread. Send
// only lifecycle changes, optional background AI ghost target, and a lease renewal.
function followDesktop(button: HTMLButtonElement, reduced: boolean, ghostTarget?: [number, number] | null) {
  const update = (active: boolean) => {
    const origin = center(button).map(n => Math.round(n * devicePixelRatio))
    const payload: { active: boolean; origin: number[]; reduced: boolean; target?: number[] } = {
      origin,
      active,
      reduced,
    }
    if (ghostTarget) payload.target = [Math.round(ghostTarget[0]), Math.round(ghostTarget[1])]
    void native!.invoke('pointer', payload)
      .catch(error => console.warn('Runo pointer unavailable', error))
  }
  const release = () => update(false)
  // useRun must confirm ownership again on return to the foreground.
  const renew = () => { if (!document.hidden || ghostTarget) update(true) }
  const timer = setInterval(renew, 4000)
  window.addEventListener('pagehide', release)
  renew()
  return () => {
    clearInterval(timer)
    window.removeEventListener('pagehide', release)
    release()
  }
}

// A browser tab can dress its own pointer or render the AI Ghost Cursor directly at `ghostTarget`.
export function usePointer(
  active: boolean,
  orb: RefObject<HTMLButtonElement>,
  reduced: boolean,
  ghostTarget?: [number, number] | null,
) {
  const follower = useRef<HTMLDivElement>(null)
  const last = useRef<number[]>()
  const gx = ghostTarget?.[0]
  const gy = ghostTarget?.[1]
  useEffect(() => {
    if (native) return
    const node = follower.current!
    const icon = node.querySelector('img')!
    let raf = 0
    const paint = () => {
      raf = 0
      const pt = gx !== undefined && gy !== undefined ? [gx, gy] : last.current
      if (!pt || !active || !icon.naturalWidth) return
      const [x, y] = pt
      node.style.transform = `translate3d(${x}px,${y}px,0)`
      if (node.hidden) {
        node.hidden = false
        if (!reduced && orb.current) {
          const [a, b] = center(orb.current)
          const offset = (t: number, dy = 0) => `${(a - x) * t}px ${36 + (b - y) * t + dy}px`
          icon.animate([{ translate: offset(1), opacity: 0 }, { translate: offset(.5, -35), opacity: 1 },
            { translate: offset(0) }], { duration: 380, easing: 'cubic-bezier(.2,.72,.24,1)' })
        }
      }
    }
    const move = (e: PointerEvent) => {
      if (e.pointerType !== 'mouse') return
      last.current = [e.clientX, e.clientY]
      if (active && gx === undefined && !raf) raf = requestAnimationFrame(paint)
    }
    const leave = () => {
      if (gx !== undefined) return
      last.current = undefined
      node.hidden = true
    }
    const ctrl = new AbortController()
    const { signal } = ctrl
    document.addEventListener('pointermove', move, { signal, passive: true })
    document.addEventListener('pointerleave', leave, { signal })
    window.addEventListener('blur', leave, { signal })
    icon.addEventListener('load', paint, { signal })
    paint()
    return () => {
      ctrl.abort()
      cancelAnimationFrame(raf)
      node.hidden = true
      icon.getAnimations().forEach(animation => animation.cancel())
    }
  }, [active, orb, reduced, gx, gy])
  useEffect(() => {
    if (active && native && orb.current) {
      return followDesktop(orb.current, reduced, gx !== undefined && gy !== undefined ? [gx, gy] : null)
    }
  }, [active, orb, reduced, gx, gy])
  return follower
}
