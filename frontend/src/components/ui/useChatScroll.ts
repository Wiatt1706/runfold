import { useLayoutEffect, useRef, useState } from 'react'

/** Follow growth while pinned. Scrolling back pauses follow, including on the final result. */
export function useChatScroll(active: boolean, id: string, sending: boolean, outerPanel?: string) {
  const [host, panel] = useState<HTMLElement | null>(null)
  const el = outerPanel ? host?.closest<HTMLElement>(outerPanel) : host
  const content = useRef<HTMLDivElement>(null)
  const [paused, setPaused] = useState(false)
  const pinned = useRef(true)
  function latest() {
    pinned.current = true
    setPaused(false)
    if (el) el.scrollTop = el.scrollHeight
  }
  useLayoutEffect(() => {
    const body = outerPanel ? host : content.current
    if (!active || !el || !body) return
    latest()
    let previous = el.scrollTop
    let frame = 0
    const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches
    function scroll() {
      if (!el) return
      const distance = el.scrollHeight - el.clientHeight - el.scrollTop
      if (distance <= 8) pinned.current = true
      else if (el.scrollTop < previous) pinned.current = false
      previous = el.scrollTop
      setPaused(!pinned.current)
    }
    function follow() {
      frame = 0
      if (!el || !pinned.current || !el.clientHeight) return
      const distance = el.scrollHeight - el.clientHeight - el.scrollTop
      if (distance < 1) return
      if (reduced || distance < 3 || distance > el.clientHeight) el.scrollTop = el.scrollHeight
      else {
        el.scrollTop += Math.ceil(distance * .32)
        frame = requestAnimationFrame(follow)
      }
      previous = el.scrollTop
    }
    const observer = new ResizeObserver(() => {
      if (!frame && pinned.current) follow()
    })
    observer.observe(body)
    observer.observe(el)
    el.addEventListener('scroll', scroll, { passive: true })
    return () => {
      observer.disconnect()
      el.removeEventListener('scroll', scroll)
      cancelAnimationFrame(frame)
    }
  }, [active, id, el, outerPanel, host])
  useLayoutEffect(() => { if (sending) latest() }, [sending])
  return { panel, content, latest, paused }
}
