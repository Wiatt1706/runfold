import React, { useEffect, useRef, useState } from 'react'
import {
  AppWindow,
  ArrowLeft,
  Camera,
  ClipboardPaste,
  Eye,
  Hand,
  Home,
  Keyboard,
  Layers,
  Link2,
  Lock,
  Maximize,
  Minimize,
  Monitor,
  MonitorUp,
  Play,
  Power,
  RefreshCw,
  ShieldCheck,
  Smartphone,
  Unlock,
  Users,
  WifiOff,
} from 'lucide-react'
import type { PeerStreamHandle, PeerStreamTelemetry } from '../../api/peers'
import type { RemotePeer, StreamLodTier } from '../../types'
import { DeviceIdentityBadge, RemoteMultiplayerCursor } from '../ui/DeviceIdentityMark'
import { t } from '../../locale'

interface Props {
  peer: RemotePeer
  streamHandle?: PeerStreamHandle
  telemetry?: PeerStreamTelemetry
  started: boolean
  onStartStream: (peer: RemotePeer) => void
  onStopStream: (peer: RemotePeer) => void
  onPair: (peer: RemotePeer) => void
  onExit: () => void
  onReconnect: (peer: RemotePeer) => void
  onQualityOverride: (tier: StreamLodTier) => void
  onNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void
}

const KEY_MAP: Record<string, string> = {
  Enter: 'enter',
  Tab: 'tab',
  Backspace: 'backspace',
  Escape: 'esc',
  Delete: 'delete',
  Insert: 'insert',
  Home: 'home',
  End: 'end',
  PageUp: 'pageup',
  PageDown: 'pagedown',
  ArrowLeft: 'left',
  ArrowRight: 'right',
  ArrowUp: 'up',
  ArrowDown: 'down',
  ' ': 'space',
}

const CODE_TO_KEY: Record<string, string> = {
  Minus: '-',
  Equal: '=',
  BracketLeft: '[',
  BracketRight: ']',
  Backslash: '\\',
  Semicolon: ';',
  Quote: "'",
  Comma: ',',
  Period: '.',
  Slash: '/',
  Backquote: '`',
  Space: 'space',
}

function resolveChordKey(e: KeyboardEvent): string {
  const mapped = KEY_MAP[e.key] || (/^F([1-9]|1[0-2])$/.test(e.key) ? e.key.toLowerCase() : '')
  if (mapped) return mapped
  if (/^Key([A-Z])$/.test(e.code)) return e.code.slice(3).toLowerCase()
  if (/^Digit([0-9])$/.test(e.code)) return e.code.slice(5)
  if (CODE_TO_KEY[e.code]) return CODE_TO_KEY[e.code]
  if (e.key.length === 1 && /^[a-zA-Z0-9\-=[\]\\;',./`]$/.test(e.key)) {
    return e.key.toLowerCase()
  }
  return ''
}

function modifierNameForKey(key: string): 'ctrl' | 'alt' | 'shift' | 'win' | null {
  if (key === 'Control') return 'ctrl'
  if (key === 'Alt') return 'alt'
  if (key === 'Shift') return 'shift'
  if (key === 'Meta') return 'win'
  return null
}

function normalizeWheelDelta(e: React.WheelEvent): number {
  const raw = e.deltaMode === 1 ? e.deltaY * 32 : e.deltaMode === 2 ? e.deltaY * 240 : e.deltaY
  return Math.max(-600, Math.min(600, Math.round(-raw)))
}

function fmtBitrate(bytesPerSec: number): string {
  if (!bytesPerSec) return '0 KB/s'
  if (bytesPerSec < 1024 * 1024) return `${Math.round(bytesPerSec / 1024)} KB/s`
  return `${(bytesPerSec / (1024 * 1024)).toFixed(1)} MB/s`
}

export const FocusedRemoteStage: React.FC<Props> = ({
  peer,
  streamHandle,
  telemetry,
  started,
  onStartStream,
  onStopStream,
  onPair,
  onExit,
  onReconnect,
  onQualityOverride,
  onNotify,
}) => {
  const rootRef = useRef<HTMLDivElement | null>(null)
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const videoRef = useRef<HTMLVideoElement | null>(null)
  const stageBoxRef = useRef<HTMLDivElement | null>(null)
  const imeInputRef = useRef<HTMLInputElement | null>(null)
  const [quality, setQuality] = useState<'clear' | 'balanced' | 'economy'>('clear')
  const [fullscreen, setFullscreen] = useState(false)
  const [fsBarExpanded, setFsBarExpanded] = useState(false)
  const fsHideTimer = useRef(0)
  const [clipOpen, setClipOpen] = useState(false)
  const [clipText, setClipText] = useState('')
  const [windowsOpen, setWindowsOpen] = useState(false)
  const [windowsList, setWindowsList] = useState<Array<{ hwnd: number; title: string; process: string; foreground: boolean }>>([])
  const [kbCaptured, setKbCaptured] = useState(true)
  const dragging = useRef(false)
  const dragHoldTimer = useRef(0)
  const lastMoveAt = useRef(0)
  const pendingMoveRef = useRef<{ x: number; y: number; drag: boolean; ctrl: boolean } | null>(null)
  const moveRafRef = useRef(0)
  const heldModsRef = useRef<Set<'ctrl' | 'alt' | 'shift' | 'win'>>(new Set())
  const metaUsedInComboRef = useRef(false)
  const composingRef = useRef(false)

  const stopDragHold = () => {
    if (dragHoldTimer.current) {
      window.clearInterval(dragHoldTimer.current)
      dragHoldTimer.current = 0
    }
  }

  const cancelPendingMove = () => {
    if (moveRafRef.current) {
      window.cancelAnimationFrame(moveRafRef.current)
      moveRafRef.current = 0
    }
    pendingMoveRef.current = null
  }

  useEffect(() => () => {
    stopDragHold()
    cancelPendingMove()
  }, [])

  useEffect(() => {
    onQualityOverride(quality)
  }, [quality, onQualityOverride])

  useEffect(() => {
    if (!streamHandle) return
    streamHandle.setFocused(true)
    if (canvasRef.current) streamHandle.attachCanvas(canvasRef.current)
    if (videoRef.current) streamHandle.attachVideo(videoRef.current)
    return () => {
      streamHandle.setFocused(false)
      streamHandle.attachCanvas(null)
      streamHandle.attachVideo(null)
    }
  }, [streamHandle])

  useEffect(() => {
    const onFs = () => {
      const active = Boolean(document.fullscreenElement)
      setFullscreen(active)
      if (!active) setFsBarExpanded(false)
    }
    document.addEventListener('fullscreenchange', onFs)
    return () => {
      document.removeEventListener('fullscreenchange', onFs)
      window.clearTimeout(fsHideTimer.current)
    }
  }, [])

  const openFsBar = () => {
    window.clearTimeout(fsHideTimer.current)
    setFsBarExpanded(true)
  }

  const scheduleHideFsBar = () => {
    window.clearTimeout(fsHideTimer.current)
    fsHideTimer.current = window.setTimeout(() => setFsBarExpanded(false), 420)
  }

  const status = !peer.has_key
    ? 'unpaired'
    : !started
      ? 'idle'
      : (telemetry?.status || 'connecting')
  const isLive = status === 'live'
  const isWebRtc = telemetry?.transport === 'webrtc'
  const controlAllowed = telemetry?.controlAllowed !== false
  const controlState = telemetry?.controlState
  const heldByOther = Boolean(controlAllowed && controlState?.owner_id && !controlState.is_owner)
  const isMobile = peer.device_kind === 'mobile'
  const remoteCursors = telemetry?.remoteCursors || []

  // Physical keyboard + modifier hold + IME forwarding while stage is active
  useEffect(() => {
    if (!kbCaptured || !isLive || !streamHandle || !controlAllowed) return

    const releaseAllHeld = () => {
      if (dragging.current) {
        dragging.current = false
        stopDragHold()
        cancelPendingMove()
        streamHandle.sendInput('cancel', {})
      }
      if (heldModsRef.current.size > 0) {
        const mods = Array.from(heldModsRef.current)
        heldModsRef.current.clear()
        for (const mod of mods.reverse()) {
          streamHandle.sendInput('mod_up', { mod })
        }
      }
      metaUsedInComboRef.current = false
      composingRef.current = false
    }

    const isExternalField = (target: HTMLElement | null) => {
      if (!target || target === imeInputRef.current) return false
      return ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName) || target.isContentEditable
    }

    const onKeyDown = (e: KeyboardEvent) => {
      if (isExternalField(e.target as HTMLElement | null)) return

      if (e.key === 'Escape' && e.shiftKey) {
        e.preventDefault()
        releaseAllHeld()
        onExit()
        return
      }

      const modName = modifierNameForKey(e.key)
      if (modName) {
        if (modName === 'win') {
          e.preventDefault()
          if (!e.repeat) metaUsedInComboRef.current = false
        }
        if (!e.repeat && !heldModsRef.current.has(modName)) {
          heldModsRef.current.add(modName)
          streamHandle.sendInput('mod_down', { mod: modName })
        }
        return
      }

      const hasSystemMod = e.ctrlKey || e.altKey || e.metaKey
      // Let the hidden IME input compose Chinese/CJK cleanly when no Ctrl/Alt/Win shortcut is held.
      if (!hasSystemMod && (composingRef.current || e.isComposing || e.key === 'Process' || e.keyCode === 229)) {
        return
      }

      if (hasSystemMod) {
        if (e.metaKey) metaUsedInComboRef.current = true
        const keyStr = resolveChordKey(e)
        if (!keyStr) return
        const mods: string[] = []
        if (e.ctrlKey) mods.push('ctrl')
        if (e.altKey) mods.push('alt')
        if (e.shiftKey) mods.push('shift')
        if (e.metaKey) mods.push('win')
        e.preventDefault()
        streamHandle.sendInput('chord', { modifiers: mods, key: keyStr })
        // Server _chord atomically releases involved modifiers; clear local mirror so subsequent chords re-press cleanly.
        for (const m of mods) heldModsRef.current.delete(m as 'ctrl' | 'alt' | 'shift' | 'win')
        return
      }

      const mapped = KEY_MAP[e.key] || (/^F([1-9]|1[0-2])$/.test(e.key) ? e.key.toLowerCase() : '')
      if (mapped) {
        e.preventDefault()
        if (e.shiftKey && mapped !== 'space') {
          streamHandle.sendInput('chord', { modifiers: ['shift'], key: mapped })
          heldModsRef.current.delete('shift')
        } else {
          streamHandle.sendInput('key', { key: mapped })
        }
        return
      }

      // Printable single characters (including uppercase A-Z and ALL shifted symbols !@#$%^&*()_+{}|:"<>?~)
      if (e.key.length === 1) {
        e.preventDefault()
        streamHandle.sendInput('key', { key: e.key })
      }
    }

    const onKeyUp = (e: KeyboardEvent) => {
      if (isExternalField(e.target as HTMLElement | null)) return
      const modName = modifierNameForKey(e.key)
      if (!modName) return
      const wasHeld = heldModsRef.current.delete(modName)
      if (modName === 'win') {
        e.preventDefault()
        if (wasHeld) streamHandle.sendInput('mod_up', { mod: 'win' })
        if (!metaUsedInComboRef.current) {
          streamHandle.sendInput('chord', { modifiers: [], key: 'win' })
        }
        metaUsedInComboRef.current = false
        return
      }
      if (wasHeld) {
        streamHandle.sendInput('mod_up', { mod: modName })
      }
    }

    const onVisibility = () => {
      if (document.hidden) releaseAllHeld()
    }

    window.addEventListener('keydown', onKeyDown)
    window.addEventListener('keyup', onKeyUp)
    window.addEventListener('blur', releaseAllHeld)
    document.addEventListener('visibilitychange', onVisibility)
    return () => {
      window.removeEventListener('keydown', onKeyDown)
      window.removeEventListener('keyup', onKeyUp)
      window.removeEventListener('blur', releaseAllHeld)
      document.removeEventListener('visibilitychange', onVisibility)
      releaseAllHeld()
    }
  }, [kbCaptured, isLive, streamHandle, controlAllowed, onExit])

  const normCoords = (e: React.PointerEvent | React.WheelEvent) => {
    const el = isWebRtc ? videoRef.current : canvasRef.current
    if (!el) return null
    const rect = el.getBoundingClientRect()
    if (rect.width <= 0 || rect.height <= 0) return null
    const mediaW = isWebRtc
      ? (videoRef.current?.videoWidth || telemetry?.width || 0)
      : (canvasRef.current?.width || telemetry?.width || 0)
    const mediaH = isWebRtc
      ? (videoRef.current?.videoHeight || telemetry?.height || 0)
      : (canvasRef.current?.height || telemetry?.height || 0)
    // Compute exact rendered content box under `object-fit: contain` so clicks
    // never drift when the viewport aspect ratio differs from the remote screen.
    let left = rect.left
    let top = rect.top
    let width = rect.width
    let height = rect.height
    if (mediaW > 0 && mediaH > 0) {
      const elemRatio = rect.width / rect.height
      const mediaRatio = mediaW / mediaH
      if (mediaRatio > elemRatio) {
        height = rect.width / mediaRatio
        top = rect.top + (rect.height - height) / 2
      } else {
        width = rect.height * mediaRatio
        left = rect.left + (rect.width - width) / 2
      }
    }
    return {
      x: Math.max(0, Math.min(1, (e.clientX - left) / width)),
      y: Math.max(0, Math.min(1, (e.clientY - top) / height)),
    }
  }

  const onPointerDown = (e: React.PointerEvent) => {
    if (!isLive || !streamHandle) return
    if (e.button !== 0 && e.button !== 1 && e.button !== 2) return
    e.preventDefault()
    cancelPendingMove()
    const pt = normCoords(e)
    if (!pt) return
    if (kbCaptured && controlAllowed && !clipOpen && !windowsOpen) {
      try { imeInputRef.current?.focus({ preventScroll: true }) } catch { /* ignore */ }
    }
    if (controlAllowed) {
      if (e.button === 1) {
        streamHandle.sendInput('middle', { x: pt.x, y: pt.y })
      } else {
        dragging.current = true
        try { (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId) } catch { /* ignore */ }
        streamHandle.sendInput('down', { x: pt.x, y: pt.y, right: e.button === 2 })
        // Keep the server's drag lease alive even when holding the mouse still > 0.8s.
        stopDragHold()
        dragHoldTimer.current = window.setInterval(() => {
          if (dragging.current) streamHandle.sendInput('hold', {})
          else stopDragHold()
        }, 250)
      }
    } else {
      streamHandle.sendCursor(pt.x, pt.y, true)
    }
  }

  const dispatchPointerPos = (pt: { x: number; y: number }, drag: boolean, ctrl: boolean) => {
    if (!streamHandle) return
    if (drag && ctrl) {
      streamHandle.sendInput('move', { x: pt.x, y: pt.y })
    } else if (ctrl) {
      streamHandle.sendInput('hover', { x: pt.x, y: pt.y })
    } else {
      streamHandle.sendCursor(pt.x, pt.y, false)
    }
  }

  const onPointerMove = (e: React.PointerEvent) => {
    if (!isLive || !streamHandle) return
    const pt = normCoords(e)
    if (!pt) return
    const now = performance.now()
    const minInterval = isWebRtc ? 10 : (dragging.current ? 12 : 16)
    // Leading-edge immediate send when idle; trailing rAF coalescer during rapid motion
    // so the final resting mouse position is NEVER dropped!
    if (now - lastMoveAt.current >= minInterval && !moveRafRef.current) {
      lastMoveAt.current = now
      pendingMoveRef.current = null
      dispatchPointerPos(pt, dragging.current, controlAllowed)
      return
    }
    pendingMoveRef.current = { x: pt.x, y: pt.y, drag: dragging.current, ctrl: controlAllowed }
    if (!moveRafRef.current) {
      moveRafRef.current = window.requestAnimationFrame(() => {
        moveRafRef.current = 0
        const latest = pendingMoveRef.current
        pendingMoveRef.current = null
        if (!latest || !isLive) return
        lastMoveAt.current = performance.now()
        dispatchPointerPos({ x: latest.x, y: latest.y }, latest.drag, latest.ctrl)
      })
    }
  }

  const onPointerUp = (e: React.PointerEvent) => {
    stopDragHold()
    cancelPendingMove()
    if (!dragging.current) return
    dragging.current = false
    try { (e.currentTarget as HTMLElement).releasePointerCapture(e.pointerId) } catch { /* ignore */ }
    const pt = normCoords(e)
    if (pt && streamHandle) {
      streamHandle.sendInput('up', { x: pt.x, y: pt.y })
    }
  }

  const onWheel = (e: React.WheelEvent) => {
    if (!isLive || !streamHandle || !controlAllowed) return
    e.preventDefault()
    const pt = normCoords(e)
    if (!pt) return
    const delta = normalizeWheelDelta(e)
    if (delta !== 0) {
      streamHandle.sendInput('scroll', { x: pt.x, y: pt.y, delta, horizontal: e.shiftKey })
    }
  }

  const toggleFullscreen = async () => {
    try {
      if (document.fullscreenElement) await document.exitFullscreen()
      else await rootRef.current?.requestFullscreen()
    } catch { /* ignore */ }
  }

  const saveScreenshot = () => {
    let sourceCanvas: HTMLCanvasElement | null = canvasRef.current
    if (isWebRtc && videoRef.current && videoRef.current.videoWidth > 0 && videoRef.current.videoHeight > 0) {
      const tmp = document.createElement('canvas')
      tmp.width = videoRef.current.videoWidth
      tmp.height = videoRef.current.videoHeight
      const ctx = tmp.getContext('2d')
      if (ctx) ctx.drawImage(videoRef.current, 0, 0)
      sourceCanvas = tmp
    }
    if (!sourceCanvas || !sourceCanvas.width || !sourceCanvas.height) return
    sourceCanvas.toBlob((blob) => {
      if (!blob) return
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `${peer.name.replace(/[^\w\u4e00-\u9fa5-]+/g, '_')}-${Date.now()}.png`
      a.click()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
      onNotify(t('已保存当前远端截图', 'Screenshot saved'), 'success')
    }, 'image/png')
  }

  const openWindows = async () => {
    if (!streamHandle) return
    if (windowsOpen) {
      setWindowsOpen(false)
      return
    }
    try {
      const res = await streamHandle.listWindows()
      setWindowsList(res.windows || [])
      setWindowsOpen(true)
    } catch (e: any) {
      onNotify(e?.message || t('无法读取远端窗口列表', 'Failed to list windows'), 'warn')
    }
  }

  const switchNextMonitor = async () => {
    if (!streamHandle || !telemetry || telemetry.monitors <= 1) return
    const next = (telemetry.monitor + 1) % telemetry.monitors
    try {
      const res = await streamHandle.switchMonitor(next)
      onNotify(t(`已切换至屏幕 ${res.monitor + 1}/${res.monitors}`, `Monitor ${res.monitor + 1}/${res.monitors}`), 'info')
    } catch (e: any) {
      onNotify(e?.message || t('切换显示器失败', 'Monitor switch failed'), 'error')
    }
  }

  const sendClip = async (paste: boolean) => {
    if (!streamHandle || !clipText.trim()) return
    try {
      await streamHandle.pushClipboard(clipText, paste)
      onNotify(paste ? t('已发送到远端并粘贴', 'Pasted to remote') : t('已写入远端剪贴板', 'Copied to remote clipboard'), 'success')
      setClipText('')
      setClipOpen(false)
    } catch (e: any) {
      onNotify(e?.message || t('发送失败', 'Clipboard push failed'), 'error')
    }
  }

  return (
    <div ref={rootRef} className="cc-focus-stage" data-fullscreen={fullscreen} role="region" aria-label={t('单设备远程操控', 'Single device remote control')}>
      {/* Fullscreen Top Hover Trigger Zone & Compact Auto-Retracting Handle Pill */}
      {fullscreen && !fsBarExpanded && (
        <div
          className="cc-fs-trigger-zone"
          onMouseEnter={openFsBar}
          onClick={openFsBar}
        >
          <div className="cc-fs-pill">
            <span className="cc-dot-live" />
            <span className="truncate max-w-[160px]">{peer.name}</span>
          </div>
        </div>
      )}

      {/* Crisp Pragmatic Control Bar (Auto-retracts into top pill in fullscreen!) */}
      <header
        className="cc-focus-bar"
        data-fullscreen={fullscreen}
        data-expanded={!fullscreen || fsBarExpanded}
        onMouseEnter={fullscreen ? openFsBar : undefined}
        onMouseLeave={fullscreen ? scheduleHideFsBar : undefined}
      >
        <div className="flex items-center gap-2.5 min-w-0">
          <button
            type="button"
            className="cc-focus-back"
            onClick={onExit}
            aria-label={t('返回设备中控', 'Back to device console')}
          >
            <ArrowLeft size={15} />
            <span>{t('返回中控', 'Back')}</span>
          </button>

          <span className="h-4 w-px bg-slate-200" />
          <DeviceIdentityBadge logo={peer.logo} color={peer.color} size={24} />
          <div className="min-w-0">
            <div className="cc-focus-title flex items-center gap-1.5 text-[13px] font-semibold truncate">
              {isMobile ? <Smartphone size={12} className="opacity-60" /> : <Monitor size={12} className="opacity-60" />}
              <span className="truncate">{peer.name}</span>
              {peer.trust_mode === 'permanent' && (
                <span className="inline-flex items-center gap-0.5 text-[10px] px-1.5 py-0.5 rounded-full bg-emerald-50 text-emerald-700 font-medium">
                  <ShieldCheck size={10} />{t('长期信任', 'Trusted')}
                </span>
              )}
              {!controlAllowed && (
                <span className="inline-flex items-center gap-0.5 text-[10px] px-1.5 py-0.5 rounded-full bg-amber-50 text-amber-700 font-medium shrink-0 whitespace-nowrap">
                  <Eye size={10} />{t('仅观看', 'View only')}
                </span>
              )}
              {isLive && !telemetry?.localBusy && heldByOther && (
                <button
                  type="button"
                  onClick={() => {
                    streamHandle?.claimControl()
                    onNotify(t('已接管远程鼠键控制权', 'Control floor claimed'), 'info')
                  }}
                  className="inline-flex items-center gap-1 text-[10px] px-2 py-0.5 rounded-full bg-amber-100 hover:bg-amber-200 text-amber-900 font-medium transition-colors"
                  title={t('点击接管当前电脑的鼠标键盘控制权', 'Click to take over mouse/keyboard control')}
                >
                  <Users size={10} />
                  <span>{t(`${controlState?.owner_label || '协作者'} 控制中 · 接管`, `${controlState?.owner_label || 'Peer'} in control · Take over`)}</span>
                </button>
              )}
              {isLive && !telemetry?.localBusy && controlAllowed && !heldByOther && (controlState?.active_viewers || 1) > 1 && (
                <button
                  type="button"
                  onClick={() => streamHandle?.setControlLock(!controlState?.locked)}
                  className="inline-flex items-center gap-1 text-[10px] px-2 py-0.5 rounded-full bg-emerald-50 hover:bg-emerald-100 text-emerald-700 font-medium transition-colors"
                  title={controlState?.locked ? t('已锁定控制权，点击解锁允许协作者接管', 'Control locked; click to unlock') : t('多人在线，点击锁定控制权防止误抢', 'Click to lock mouse control during sensitive actions')}
                >
                  {controlState?.locked ? <Lock size={10} /> : <Unlock size={10} />}
                  <span>{t(`掌控中 · ${controlState?.active_viewers}人`, `Controlling · ${controlState?.active_viewers}`)}</span>
                </button>
              )}
            </div>
            <div className="cc-focus-sub text-[10.5px] font-mono truncate">
              {isLive
                ? `${telemetry?.transport === 'webrtc' ? 'WebRTC' : telemetry?.transport === 'http' ? (telemetry?.codec === 'h264' ? `HTTP·H264${telemetry.encoder ? `(${telemetry.encoder.toUpperCase()})` : ''}` : 'HTTP') : telemetry?.codec === 'h264' ? `WS·H264${telemetry.encoder ? `(${telemetry.encoder.toUpperCase()})` : ''}` : 'WS'} · ${telemetry?.width || 0}×${telemetry?.height || 0} · ${telemetry?.fps || 0} fps${typeof telemetry?.rttMs === 'number' ? ` · ${telemetry.rttMs}ms` : ''} · ${fmtBitrate(telemetry?.bytesPerSec || 0)}`
                : status === 'idle'
                  ? t('已就绪 · 点击启动连接', 'Ready · click Start to connect')
                  : status === 'unpaired'
                    ? t('尚未完成配对', 'Not paired yet')
                    : telemetry?.error || t('正在建立高清会话…', 'Establishing clear stream…')}
            </div>
          </div>
        </div>

        {/* Center Minimal 3-Way Quality Selector */}
        <div className="cc-focus-seg" role="group" aria-label={t('画面清晰度', 'Stream quality')}>
          {(['clear', 'balanced', 'economy'] as const).map((tier) => (
            <button
              key={tier}
              type="button"
              aria-pressed={quality === tier}
              onClick={() => setQuality(tier)}
            >
              {tier === 'clear' ? t('高清', 'Clear') : tier === 'balanced' ? t('均衡', 'Bal') : t('省流', 'Eco')}
            </button>
          ))}
        </div>

        <div className="flex items-center gap-1.5 shrink-0">
          {peer.has_key && (
            <button
              type="button"
              className="cc-focus-tool"
              data-active={started}
              onClick={() => started ? onStopStream(peer) : onStartStream(peer)}
              title={started ? t('断开当前连接', 'Disconnect') : t('启动连接', 'Start connection')}
            >
              <Power size={14} className={started ? 'text-emerald-600' : ''} />
              <span className="hidden lg:inline">{started ? t('已连接', 'Connected') : t('启动', 'Start')}</span>
            </button>
          )}

          {!isMobile && (telemetry?.monitors || 1) > 1 && (
            <button type="button" className="cc-focus-tool" onClick={() => void switchNextMonitor()} title={t('切换显示器', 'Switch monitor')}>
              <MonitorUp size={14} />
              <span>{(telemetry?.monitor || 0) + 1}/{telemetry?.monitors}</span>
            </button>
          )}

          {!isMobile && isLive && (
            <button type="button" className="cc-focus-tool" onClick={() => void openWindows()} title={t('远端窗口列表', 'Remote windows')}>
              <AppWindow size={14} />
            </button>
          )}

          {!isMobile && (
            <>
              <button
                type="button"
                className="cc-focus-tool"
                data-active={kbCaptured}
                onClick={() => setKbCaptured(v => !v)}
                title={t('物理键盘透传开关（Shift+Esc 返回画布）', 'Keyboard forwarding')}
              >
                <Keyboard size={14} />
              </button>

              <button
                type="button"
                className="cc-focus-tool"
                data-active={clipOpen}
                onClick={() => setClipOpen(v => !v)}
                title={t('发送文字到远端剪贴板/粘贴', 'Push text to clipboard')}
              >
                <ClipboardPaste size={14} />
              </button>
            </>
          )}

          <button type="button" className="cc-focus-tool" onClick={saveScreenshot} title={t('保存远端截图', 'Save screenshot')}>
            <Camera size={14} />
          </button>

          <button type="button" className="cc-focus-tool" onClick={() => void toggleFullscreen()} title={fullscreen ? t('退出全屏', 'Exit fullscreen') : t('全屏', 'Fullscreen')}>
            {fullscreen ? <Minimize size={14} /> : <Maximize size={14} />}
          </button>
        </div>
      </header>

      {/* Popover: Remote Clipboard Text Push */}
      {!isMobile && clipOpen && (
        <div className="cc-focus-popover">
          <textarea
            rows={3}
            className="w-full rounded-xl border border-slate-200 bg-[#f5f5f7] focus:bg-white p-2.5 text-xs text-[#1d1d1f] focus:outline-none focus:ring-2 focus:ring-[#0071e3]/20"
            placeholder={t('输入或粘贴文字，一键写入远端剪贴板或直接粘贴…', 'Enter text to push or paste remotely…')}
            value={clipText}
            onChange={(e) => setClipText(e.target.value)}
          />
          <div className="flex justify-end gap-2 mt-2.5">
            <button type="button" className="cc-focus-tool" onClick={() => void sendClip(false)}>{t('写入剪贴板', 'Copy only')}</button>
            <button type="button" className="cc-focus-primary" onClick={() => void sendClip(true)}>{t('发送并粘贴', 'Send & paste')}</button>
          </div>
        </div>
      )}

      {/* Popover: Remote Window Switcher */}
      {windowsOpen && (
        <div className="cc-focus-popover">
          <div className="flex items-center justify-between mb-2">
            <span className="text-xs font-semibold text-[#1d1d1f]">{t('远端活动窗口', 'Remote windows')}</span>
            <button type="button" className="text-[11px] text-slate-400 hover:text-slate-700" onClick={() => setWindowsOpen(false)}>✕</button>
          </div>
          <div className="max-h-56 overflow-y-auto space-y-1">
            {windowsList.map((w) => (
              <button
                key={w.hwnd}
                type="button"
                className="w-full text-left px-2.5 py-1.5 rounded-lg hover:bg-slate-100 text-xs text-[#1d1d1f] flex items-center justify-between gap-2"
                onClick={async () => {
                  try {
                    await streamHandle?.focusWindow(w.hwnd)
                    setWindowsOpen(false)
                  } catch { /* ignore */ }
                }}
              >
                <span className="truncate">{w.title}</span>
                <span className="text-[10px] text-slate-400 font-mono shrink-0">{w.process}</span>
              </button>
            ))}
          </div>
        </div>
      )}

      {/* Main Light Studio Viewport Canvas */}
      <div ref={stageBoxRef} className="cc-focus-viewport">
        <div
          className="cc-focus-local-pill"
          data-visible={Boolean(isLive && telemetry?.localBusy)}
          aria-live="polite"
        >
          <Hand size={12} />
          <span>{t('本机操作优先，已暂停远端输入', 'Local input active — remote paused')}</span>
        </div>
        <div className="cc-focus-canvas-wrap" data-mobile={isMobile} data-live={isLive}>
          {/* Hidden IME catcher for native Chinese / CJK composition directly on the remote stage */}
          <input
            ref={imeInputRef}
            type="text"
            aria-hidden="true"
            tabIndex={-1}
            autoComplete="off"
            autoCorrect="off"
            autoCapitalize="off"
            spellCheck={false}
            style={{
              position: 'absolute',
              left: 0,
              bottom: 0,
              width: 1,
              height: 1,
              opacity: 0,
              pointerEvents: 'none',
              border: 0,
              padding: 0,
            }}
            onCompositionStart={() => {
              composingRef.current = true
            }}
            onCompositionEnd={(e) => {
              composingRef.current = false
              const text = (e.data || e.currentTarget.value || '').trim()
              e.currentTarget.value = ''
              if (text && kbCaptured && isLive && streamHandle && controlAllowed) {
                streamHandle.sendInput('text', { text, mode: 'auto' })
              }
            }}
            onInput={(e) => {
              if (composingRef.current) return
              const val = e.currentTarget.value
              if (val) {
                e.currentTarget.value = ''
                // Non-ASCII characters inserted outside composition (e.g. voice / emoji picker)
                if (/[^\x00-\x7f]/.test(val) && kbCaptured && isLive && streamHandle && controlAllowed) {
                  streamHandle.sendInput('text', { text: val, mode: 'auto' })
                }
              }
            }}
          />
          {/* Keep <video> rendered (opacity: 0 instead of display: none) when idle so Chromium never suspends WebRTC decode */}
          <video
            ref={videoRef}
            autoPlay
            playsInline
            muted
            className="cc-focus-canvas"
            style={
              isWebRtc
                ? { display: 'block', opacity: 1 }
                : { position: 'absolute', inset: 0, opacity: 0, pointerEvents: 'none' }
            }
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onPointerCancel={onPointerUp}
            onWheel={onWheel}
            onContextMenu={(e) => e.preventDefault()}
          />
          <canvas
            ref={canvasRef}
            className="cc-focus-canvas"
            style={{ display: isWebRtc ? 'none' : 'block' }}
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onPointerCancel={onPointerUp}
            onWheel={onWheel}
            onContextMenu={(e) => e.preventDefault()}
          />
          {/* Multiplayer Cursors Layer */}
          {isLive && remoteCursors.length > 0 && (
            <div className="pointer-events-none absolute inset-0 overflow-hidden">
              {remoteCursors.map((c) => (
                <RemoteMultiplayerCursor key={c.id} cursor={c} />
              ))}
            </div>
          )}

          {!isLive && (
            <div className="cc-focus-wait">
              {status === 'unpaired' ? (
                <>
                  <div className="cc-overlay-emblem"><Link2 size={20} className="text-[#0071e3]" /></div>
                  <div className="text-[15px] font-semibold text-[#1d1d1f]">{t('设备尚未完成配对', 'Device not paired yet')}</div>
                  <p className="text-[12px] text-[#6e6e73] max-w-[280px]">{t('完成一次安全配对后即可在此享受高清低延迟远程操控', 'Pair once to unlock clear low-latency remote control')}</p>
                  <button type="button" className="cc-focus-primary" onClick={() => onPair(peer)}>
                    <Link2 size={13} />{t('立即连接配对', 'Pair device')}
                  </button>
                </>
              ) : status === 'idle' ? (
                <>
                  <div className="cc-overlay-emblem cc-emblem-ready">
                    {isMobile ? <Smartphone size={20} className="text-[#0071e3]" /> : <Monitor size={20} className="text-[#0071e3]" />}
                  </div>
                  <div className="text-[15px] font-semibold text-[#1d1d1f]">{t('设备已就绪 · 待启动连接', 'Ready to connect')}</div>
                  <p className="text-[12px] text-[#6e6e73] max-w-[280px]">{t('启动后将保持高清实时画面与键鼠操控，随时可点击右上角断开', 'Start streaming to view and control this device in full detail')}</p>
                  <button type="button" className="cc-focus-primary" onClick={() => onStartStream(peer)}>
                    <Play size={13} fill="currentColor" />{t('启动连接', 'Start connection')}
                  </button>
                </>
              ) : status === 'connecting' ? (
                <>
                  <div className="cc-overlay-emblem cc-emblem-loading">
                    <DeviceIdentityBadge logo={peer.logo} color={peer.color} size={24} />
                  </div>
                  <div className="text-[14px] font-semibold text-[#1d1d1f]">{t('正在建立高清安全通道…', 'Establishing secure clear stream…')}</div>
                  <div className="cc-loading-track w-[180px]" aria-hidden="true">
                    <div className="cc-loading-bar" />
                  </div>
                </>
              ) : (
                <>
                  <div className="cc-overlay-emblem"><WifiOff size={20} className="text-amber-600" /></div>
                  <div className="text-[14px] font-semibold text-[#1d1d1f]">{telemetry?.error || t('设备暂未响应', 'Device unavailable')}</div>
                  <button type="button" className="cc-focus-primary" onClick={() => onReconnect(peer)}>
                    <RefreshCw size={13} />{t('重新连接', 'Reconnect')}
                  </button>
                </>
              )}
            </div>
          )}
        </div>

        {/* Mobile navigation dock when controlling a Phone */}
        {isMobile && isLive && controlAllowed && (
          <div className="cc-mobile-nav-dock">
            <button type="button" onClick={() => streamHandle?.sendInput('key', { key: 'esc' })} title={t('返回', 'Back')}>
              <ArrowLeft size={16} />
            </button>
            <button type="button" onClick={() => streamHandle?.sendInput('chord', { modifiers: [], key: 'home' })} title={t('主页', 'Home')}>
              <Home size={16} />
            </button>
            <button type="button" onClick={() => streamHandle?.sendInput('chord', { modifiers: ['alt'], key: 'tab' })} title={t('多任务', 'Recent apps')}>
              <Layers size={16} />
            </button>
          </div>
        )}
      </div>
    </div>
  )
}
