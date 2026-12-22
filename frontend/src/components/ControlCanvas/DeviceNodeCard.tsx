import React, { useEffect, useRef, useState } from 'react'
import {
  Eye,
  Maximize2,
  Monitor,
  PauseCircle,
  Play,
  Power,
  RefreshCw,
  ShieldCheck,
  Smartphone,
  Trash2,
  WifiOff,
} from 'lucide-react'
import type { PeerStreamHandle, PeerStreamTelemetry } from '../../api/peers'
import type { RemotePeer, StreamLodTier } from '../../types'
import { DeviceIdentityBadge, RemoteMultiplayerCursor } from '../ui/DeviceIdentityMark'
import { t } from '../../locale'

interface Props {
  peer: RemotePeer
  screenX: number
  screenY: number
  screenW: number
  screenH: number
  zoom: number
  lod: StreamLodTier
  telemetry?: PeerStreamTelemetry
  streamHandle?: PeerStreamHandle
  selected: boolean
  started: boolean
  autoStart: boolean
  searchMatched?: boolean
  searchActive?: boolean
  interactiveMode: boolean
  showCursors: boolean
  onSelect: (peerId: string, additive: boolean) => void
  onStartDrag: (e: React.PointerEvent, peer: RemotePeer) => void
  onHoverChange: (peerId: string, hovered: boolean) => void
  onExpand: (peer: RemotePeer) => void
  onPair: (peer: RemotePeer) => void
  onStartStream: (peer: RemotePeer) => void
  onStopStream: (peer: RemotePeer) => void
  onToggleAutoStart: (peer: RemotePeer) => void
  onReconnect: (peer: RemotePeer) => void
  onRename: (peerId: string, nextName: string) => void
  onRemove: (peer: RemotePeer) => void
  onContextMenu?: (e: React.MouseEvent, peer: RemotePeer) => void
}

function fmtKbps(bytesPerSec: number): string {
  if (!bytesPerSec || bytesPerSec < 512) return '0 KB/s'
  if (bytesPerSec < 1024 * 1024) return `${Math.round(bytesPerSec / 1024)} KB/s`
  return `${(bytesPerSec / (1024 * 1024)).toFixed(1)} MB/s`
}

/**
 * 1:1 Retina Screen-Space Device Node Card (zero CSS-scale bitmap blur at any zoom!).
 * Automatically adapts chrome density (`full` / `compact` / `micro`) to rendered pixel width.
 */
export const DeviceNodeCard: React.FC<Props> = React.memo(({
  peer,
  screenX,
  screenY,
  screenW,
  screenH,
  zoom,
  lod,
  telemetry,
  streamHandle,
  selected,
  started,
  autoStart,
  searchMatched = false,
  searchActive = false,
  interactiveMode,
  showCursors,
  onSelect,
  onStartDrag,
  onHoverChange,
  onExpand,
  onPair,
  onStartStream,
  onStopStream,
  onToggleAutoStart,
  onReconnect,
  onRename,
  onRemove,
  onContextMenu,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const screenRef = useRef<HTMLDivElement | null>(null)
  const [editing, setEditing] = useState(false)
  const [draftName, setDraftName] = useState(peer.name)
  const [clickFlash, setClickFlash] = useState<{ x: number; y: number; id: number } | null>(null)
  const draggingRemote = useRef(false)
  const lastHoverSent = useRef(0)

  useEffect(() => {
    if (streamHandle && canvasRef.current) {
      streamHandle.attachCanvas(canvasRef.current)
    }
    return () => {
      streamHandle?.attachCanvas(null)
    }
  }, [streamHandle])

  const status = !peer.has_key
    ? 'unpaired'
    : !started
      ? 'idle'
      : (telemetry?.status || (lod === 'paused' ? 'paused' : 'connecting'))
  const isLive = status === 'live'
  const isMobile = peer.device_kind === 'mobile'
  const controlAllowed = telemetry?.controlAllowed !== false
  const remoteCursors = telemetry?.remoteCursors || []

  // Proportional hardware bezel & corner radius: stays true to physical device proportions at any zoom!
  const bezelPx = Math.max(2, Math.min(6, Math.round((isMobile ? 5 : 6) * zoom)))
  const innerRadiusPx = Math.max(4, Math.min(isMobile ? 22 : 10, Math.round((isMobile ? 22 : 10) * zoom)))
  const outerRadiusPx = innerRadiusPx + bezelPx

  // True responsive chrome density based on actual crisp screen-space width
  const density: 'micro' | 'compact' | 'full' =
    screenW < 118 ? 'micro' : screenW < 232 ? 'compact' : 'full'

  const normCoords = (e: React.PointerEvent | React.WheelEvent) => {
    const box = screenRef.current?.getBoundingClientRect()
    if (!box || box.width <= 0 || box.height <= 0) return null
    return {
      x: Math.max(0, Math.min(1, (e.clientX - box.left) / box.width)),
      y: Math.max(0, Math.min(1, (e.clientY - box.top) / box.height)),
    }
  }

  const handleScreenPointerDown = (e: React.PointerEvent) => {
    if (!interactiveMode) return
    e.stopPropagation()
    onSelect(peer.id, e.shiftKey)
    if (e.shiftKey) return
    if (density === 'micro') {
      // At zoomed-out overview scale, dragging anywhere on the micro card moves it smoothly
      onStartDrag(e, peer)
      return
    }
    if (!isLive || !streamHandle) return
    const pt = normCoords(e)
    if (!pt) return
    if (controlAllowed) {
      draggingRemote.current = true
      ;(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
      streamHandle.sendInput('down', { x: pt.x, y: pt.y, right: e.button === 2 })
      setClickFlash({ x: pt.x, y: pt.y, id: Date.now() })
    } else {
      streamHandle.sendCursor(pt.x, pt.y, true)
    }
  }

  const handleScreenPointerMove = (e: React.PointerEvent) => {
    if (!interactiveMode || density === 'micro' || !isLive || !streamHandle) return
    const now = performance.now()
    if (now - lastHoverSent.current < 40) return
    lastHoverSent.current = now
    const pt = normCoords(e)
    if (!pt) return
    if (draggingRemote.current && controlAllowed) {
      streamHandle.sendInput('move', { x: pt.x, y: pt.y })
    } else if (controlAllowed) {
      streamHandle.sendInput('hover', { x: pt.x, y: pt.y })
    } else {
      streamHandle.sendCursor(pt.x, pt.y, false)
    }
  }

  const handleScreenPointerUp = (e: React.PointerEvent) => {
    if (!draggingRemote.current) return
    draggingRemote.current = false
    try { (e.currentTarget as HTMLElement).releasePointerCapture(e.pointerId) } catch { /* ignore */ }
    const pt = normCoords(e)
    if (pt && streamHandle) {
      streamHandle.sendInput('up', { x: pt.x, y: pt.y })
    }
  }

  const handleScreenWheel = (e: React.WheelEvent) => {
    if (e.ctrlKey || e.metaKey || density === 'micro' || !selected || !interactiveMode || !isLive || !streamHandle || !controlAllowed) return
    e.stopPropagation()
    const pt = normCoords(e)
    if (!pt) return
    const delta = Math.max(-360, Math.min(360, Math.round(-e.deltaY)))
    if (delta !== 0) {
      streamHandle.sendInput('scroll', { x: pt.x, y: pt.y, delta, horizontal: e.shiftKey })
    }
  }

  const commitName = () => {
    setEditing(false)
    const clean = draftName.trim()
    if (clean && clean !== peer.name) onRename(peer.id, clean)
    else setDraftName(peer.name)
  }

  const lodLabel =
    lod === 'paused' ? t('休眠', 'Idle')
      : lod === 'micro' ? 'MICRO'
        : lod === 'thumb' ? 'THUMB'
          : lod === 'preview' ? 'HD'
            : lod === 'clear' ? 'CLEAR'
              : 'BAL'

  return (
    <article
      className="cc-device-card"
      data-peer-id={peer.id}
      data-kind={peer.device_kind}
      data-density={density}
      data-selected={selected}
      data-search-match={searchMatched}
      data-search-active={searchActive}
      data-status={status}
      data-lod={lod}
      style={{
        transform: `translate3d(${Math.round(screenX)}px, ${Math.round(screenY)}px, 0)`,
        width: Math.max(24, Math.round(screenW)),
        height: Math.max(20, Math.round(screenH)),
        ['--cc-bezel' as string]: `${bezelPx}px`,
        ['--cc-inner-r' as string]: `${innerRadiusPx}px`,
        ['--cc-outer-r' as string]: `${outerRadiusPx}px`,
      }}
      onMouseEnter={() => onHoverChange(peer.id, true)}
      onMouseLeave={() => onHoverChange(peer.id, false)}
      onContextMenu={(e) => {
        if (onContextMenu) {
          e.preventDefault()
          e.stopPropagation()
          onContextMenu(e, peer)
        }
      }}
    >
      {/* Floating Architectural Device Label (sits cleanly above the hardware bezel — zero visual clash with the screen!) */}
      {density !== 'micro' && (
        <header
          className="cc-device-head"
          onPointerDown={(e) => {
            if ((e.target as HTMLElement).closest('button, input')) return
            onSelect(peer.id, e.shiftKey)
            onStartDrag(e, peer)
          }}
          onDoubleClick={(e) => {
            if ((e.target as HTMLElement).closest('button, input')) return
            onExpand(peer)
          }}
        >
          <span className="cc-status-dot" data-status={status} title={status} />
          <DeviceIdentityBadge logo={peer.logo} color={peer.color} size={density === 'full' ? 16 : 14} />

          {editing && density === 'full' ? (
            <input
              autoFocus
              className="cc-device-name-input"
              value={draftName}
              onChange={(e) => setDraftName(e.target.value)}
              onBlur={commitName}
              onKeyDown={(e) => {
                if (e.key === 'Enter') commitName()
                if (e.key === 'Escape') {
                  setDraftName(peer.name)
                  setEditing(false)
                }
              }}
            />
          ) : (
            <span
              className="cc-device-title"
              onDoubleClick={(e) => {
                if (density !== 'full') return
                e.stopPropagation()
                setDraftName(peer.name)
                setEditing(true)
              }}
              title={`${peer.name} (${isMobile ? '手机' : '电脑'})`}
            >
              {density === 'full' && (
                isMobile ? <Smartphone size={11} className="shrink-0 opacity-55" /> : <Monitor size={11} className="shrink-0 opacity-55" />
              )}
              <span className="truncate">{peer.name}</span>
            </span>
          )}

          <div className="cc-device-tools">
            {density === 'full' && peer.trust_mode === 'permanent' && (
              <span className="cc-mini-pill cc-pill-trust" title={t('长期持久免确认信任', 'Permanent trust')}>
                <ShieldCheck size={10} />
              </span>
            )}
            {density === 'full' && !controlAllowed && (
              <span className="cc-mini-pill" title={t('仅观看模式', 'View only')}>
                <Eye size={10} />
              </span>
            )}
            {density === 'full' && (
              <span className="cc-lod-tag" data-lod={lod} title={`${lodLabel} · ${fmtKbps(telemetry?.bytesPerSec || 0)}`}>
                {lodLabel}{isLive && telemetry?.fps ? ` ${telemetry.fps}` : ''}
              </span>
            )}
            {density === 'full' && peer.has_key && (
              <button
                type="button"
                className="cc-card-btn"
                aria-label={started ? t('关闭连接', 'Stop connection') : t('启动连接', 'Start connection')}
                title={started ? t('关闭当前设备连接', 'Disconnect device') : t('启动连接', 'Start device stream')}
                onClick={(e) => {
                  e.stopPropagation()
                  if (started) onStopStream(peer)
                  else onStartStream(peer)
                }}
              >
                <Power size={11} className={started ? 'text-emerald-600' : 'text-slate-400'} />
              </button>
            )}
            <button
              type="button"
              className="cc-card-btn cc-expand-btn"
              aria-label={t('放大操控', 'Expand remote control') + ' ' + peer.name}
              title={t('展开单设备专注远控', 'Expand to full single-device control')}
              onClick={(e) => {
                e.stopPropagation()
                onExpand(peer)
              }}
            >
              <Maximize2 size={11} />
            </button>
            {density === 'full' && (
              <button
                type="button"
                className="cc-card-btn cc-del-btn"
                aria-label={t('移除设备', 'Remove device') + ' ' + peer.name}
                title={t('从画布移除', 'Remove from canvas')}
                onClick={(e) => {
                  e.stopPropagation()
                  onRemove(peer)
                }}
              >
                <Trash2 size={11} />
              </button>
            )}
          </div>
        </header>
      )}

      {/* Realistic Industrial Hardware Shell (Titanium iPhone 16 Pro / Anodized Aluminum Studio Display) */}
      <div className="cc-hw-shell" data-kind={peer.device_kind} data-density={density}>
        {density !== 'micro' && !isMobile && <span className="cc-hw-cam" aria-hidden="true" />}
        {density !== 'micro' && isMobile && (
          <>
            <span className="cc-hw-btn-vol-up" aria-hidden="true" />
            <span className="cc-hw-btn-vol-dn" aria-hidden="true" />
            <span className="cc-hw-btn-pwr" aria-hidden="true" />
          </>
        )}

        {/* Live Remote Screen Area */}
        <div
          ref={screenRef}
          className="cc-device-screen"
          data-interactive={interactiveMode && density !== 'micro' && isLive && controlAllowed}
          onPointerDown={handleScreenPointerDown}
          onPointerMove={handleScreenPointerMove}
          onPointerUp={handleScreenPointerUp}
          onPointerCancel={handleScreenPointerUp}
          onDoubleClick={() => {
            if (density === 'micro') onExpand(peer)
          }}
          onWheel={handleScreenWheel}
          onContextMenu={(e) => {
            if (interactiveMode && isLive) e.preventDefault()
          }}
        >
          <canvas ref={canvasRef} className="cc-screen-canvas" />

        {clickFlash && (
          <span
            key={clickFlash.id}
            className="cc-click-ring"
            style={{ left: `${clickFlash.x * 100}%`, top: `${clickFlash.y * 100}%`, borderColor: peer.color }}
          />
        )}

        {showCursors && isLive && density !== 'micro' && remoteCursors.length > 0 && (
          <div className="pointer-events-none absolute inset-0 overflow-hidden">
            {remoteCursors.map((c) => (
              <RemoteMultiplayerCursor key={c.id} cursor={c} compact />
            ))}
          </div>
        )}

        {!isLive && density !== 'micro' && (
          <div className="cc-screen-overlay" data-status={status}>
            {status === 'unpaired' ? (
              <>
                <div className="cc-overlay-emblem">
                  <WifiOff size={16} className="text-slate-500" />
                </div>
                {density === 'full' && <span className="cc-overlay-title">{t('尚未完成配对', 'Not paired yet')}</span>}
                <button
                  type="button"
                  className="cc-overlay-primary-btn"
                  onPointerDown={(e) => e.stopPropagation()}
                  onClick={(e) => {
                    e.stopPropagation()
                    onPair(peer)
                  }}
                >
                  {t('连接设备', 'Connect')}
                </button>
              </>
            ) : status === 'idle' ? (
              <>
                <div className="cc-overlay-emblem cc-emblem-ready">
                  {isMobile ? <Smartphone size={17} className="text-[#0071e3]" /> : <Monitor size={17} className="text-[#0071e3]" />}
                </div>
                {density === 'full' && <span className="cc-overlay-title">{t('已就绪 · 待启动', 'Ready to connect')}</span>}
                <button
                  type="button"
                  className="cc-overlay-primary-btn"
                  onPointerDown={(e) => e.stopPropagation()}
                  onClick={(e) => {
                    e.stopPropagation()
                    onStartStream(peer)
                  }}
                >
                  <Play size={11} fill="currentColor" />{t('启动连接', 'Start')}
                </button>
                {density === 'full' && (
                  <label
                    className="cc-autostart-chip"
                    onPointerDown={(e) => e.stopPropagation()}
                    onClick={(e) => e.stopPropagation()}
                  >
                    <input
                      type="checkbox"
                      checked={autoStart}
                      onChange={() => onToggleAutoStart(peer)}
                    />
                    <span>{t('自动启动', 'Auto-start')}</span>
                  </label>
                )}
              </>
            ) : status === 'paused' ? (
              <>
                <PauseCircle size={18} className="text-slate-400" />
                {density === 'full' && <span className="cc-overlay-sub">{t('视口外省流休眠', 'Stream hibernated')}</span>}
              </>
            ) : status === 'connecting' ? (
              <>
                <div className="cc-overlay-emblem cc-emblem-loading">
                  <DeviceIdentityBadge logo={peer.logo} color={peer.color} size={20} />
                </div>
                {density === 'full' && <span className="cc-overlay-title">{t('正在连接安全画面…', 'Connecting live view…')}</span>}
                <div className="cc-loading-track" aria-hidden="true">
                  <div className="cc-loading-bar" />
                </div>
              </>
            ) : (
              <>
                <div className="cc-overlay-emblem cc-emblem-warn">
                  <WifiOff size={16} className="text-amber-600" />
                </div>
                {density === 'full' && (
                  <span className="cc-overlay-sub truncate max-w-[88%]">{telemetry?.error || t('设备暂未在线', 'Device offline')}</span>
                )}
                {density === 'full' && (
                  <button
                    type="button"
                    className="cc-overlay-primary-btn"
                    onPointerDown={(e) => e.stopPropagation()}
                    onClick={(e) => {
                      e.stopPropagation()
                      onReconnect(peer)
                    }}
                  >
                    <RefreshCw size={11} />{t('重新连接', 'Reconnect')}
                  </button>
                )}
              </>
            )}
          </div>
        )}
        </div>
        {density !== 'micro' && !isMobile && <div className="cc-hw-chin" aria-hidden="true" />}
      </div>
    </article>
  )
})
