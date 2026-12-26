import React, { useEffect, useRef, useState } from 'react'
import {
  Check,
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
import type { CanvasGroup, RemotePeer, StreamLodTier } from '../../types'
import { DeviceIdentityBadge, RemoteMultiplayerCursor } from '../ui/DeviceIdentityMark'
import { t } from '../../locale'

interface Props {
  peer: RemotePeer
  group?: CanvasGroup
  lod: StreamLodTier
  telemetry?: PeerStreamTelemetry
  streamHandle?: PeerStreamHandle
  selected: boolean
  selectionMode: boolean
  started: boolean
  autoStart: boolean
  portraitStage?: boolean
  compact?: boolean
  showCursors: boolean
  onRegisterElement: (peerId: string, el: HTMLElement | null) => void
  onToggleSelect: (peerId: string, additive: boolean) => void
  onHoverChange: (peerId: string, hovered: boolean) => void
  onExpand: (peer: RemotePeer) => void
  onPair: (peer: RemotePeer) => void
  onStartStream: (peer: RemotePeer) => void
  onStopStream: (peer: RemotePeer) => void
  onToggleAutoStart: (peer: RemotePeer) => void
  onReconnect: (peer: RemotePeer) => void
  onRename: (peerId: string, nextName: string) => void
  onRemove: (peer: RemotePeer) => void
  onReorderDrop?: (sourcePeerId: string, targetPeerId: string) => void
  onContextMenu?: (e: React.MouseEvent, peer: RemotePeer) => void
}

function fmtKbps(bytesPerSec: number): string {
  if (!bytesPerSec || bytesPerSec < 512) return '0 KB/s'
  if (bytesPerSec < 1024 * 1024) return `${Math.round(bytesPerSec / 1024)} KB/s`
  return `${(bytesPerSec / (1024 * 1024)).toFixed(1)} MB/s`
}

/**
 * Pragmatic Enterprise Device Wall Card:
 * - Zero coordinate/zoom distortion, crisp 1:1 native GPU rendering
 * - Automatically reports viewport visibility for off-screen LOD hibernation
 * - Supports direct remote mouse control when live, clean status/start UI when idle
 * - Supports drag-and-drop reordering & dragging into sidebar groups
 */
export const DeviceWallCard: React.FC<Props> = React.memo(({
  peer,
  group,
  lod,
  telemetry,
  streamHandle,
  selected,
  selectionMode,
  started,
  autoStart,
  portraitStage = false,
  compact = false,
  showCursors,
  onRegisterElement,
  onToggleSelect,
  onHoverChange,
  onExpand,
  onPair,
  onStartStream,
  onStopStream,
  onToggleAutoStart,
  onReconnect,
  onRename,
  onRemove,
  onReorderDrop,
  onContextMenu,
}) => {
  const cardRef = useRef<HTMLElement | null>(null)
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const screenRef = useRef<HTMLDivElement | null>(null)
  const [editing, setEditing] = useState(false)
  const [draftName, setDraftName] = useState(peer.name)
  const [clickFlash, setClickFlash] = useState<{ x: number; y: number; id: number } | null>(null)
  const [dragOver, setDragOver] = useState(false)
  const draggingRemote = useRef(false)
  const dragHoldTimer = useRef(0)
  const lastHoverSent = useRef(0)
  const pendingMoveRef = useRef<{ x: number; y: number; drag: boolean; ctrl: boolean } | null>(null)
  const moveRafRef = useRef(0)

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
    onRegisterElement(peer.id, cardRef.current)
    return () => onRegisterElement(peer.id, null)
  }, [peer.id, onRegisterElement])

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
  const canControlRemote = isLive && Boolean(streamHandle) && controlAllowed

  const normCoords = (e: React.PointerEvent | React.WheelEvent) => {
    const el = canvasRef.current || screenRef.current
    if (!el) return null
    const rect = el.getBoundingClientRect()
    if (rect.width <= 0 || rect.height <= 0) return null
    const mediaW = canvasRef.current?.width || telemetry?.width || 0
    const mediaH = canvasRef.current?.height || telemetry?.height || 0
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

  const dispatchWallMove = (pt: { x: number; y: number }, drag: boolean, ctrl: boolean) => {
    if (!streamHandle) return
    if (drag && ctrl) {
      streamHandle.sendInput('move', { x: pt.x, y: pt.y })
    } else if (ctrl) {
      streamHandle.sendInput('hover', { x: pt.x, y: pt.y })
    } else {
      streamHandle.sendCursor(pt.x, pt.y, false)
    }
  }

  const handleScreenPointerDown = (e: React.PointerEvent) => {
    if ((e.target as HTMLElement).closest('button, input, label, a')) return
    if (e.button !== 0 && e.button !== 1 && e.button !== 2) return
    if (!canControlRemote || !streamHandle) {
      if (e.button === 0 && (e.ctrlKey || e.metaKey || e.shiftKey || selectionMode)) {
        onToggleSelect(peer.id, true)
      }
      return
    }
    e.preventDefault()
    cancelPendingMove()
    const pt = normCoords(e)
    if (!pt) return
    if (e.button === 1) {
      streamHandle.sendInput('middle', { x: pt.x, y: pt.y })
      setClickFlash({ x: pt.x, y: pt.y, id: Date.now() })
      return
    }
    draggingRemote.current = true
    try { (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId) } catch { /* ignore */ }
    streamHandle.sendInput('down', { x: pt.x, y: pt.y, right: e.button === 2 })
    stopDragHold()
    dragHoldTimer.current = window.setInterval(() => {
      if (draggingRemote.current) streamHandle.sendInput('hold', {})
      else stopDragHold()
    }, 250)
    setClickFlash({ x: pt.x, y: pt.y, id: Date.now() })
  }

  const handleScreenPointerMove = (e: React.PointerEvent) => {
    if (!isLive || !streamHandle) return
    const pt = normCoords(e)
    if (!pt) return
    const now = performance.now()
    const minInterval = draggingRemote.current ? 16 : 24
    if (now - lastHoverSent.current >= minInterval && !moveRafRef.current) {
      lastHoverSent.current = now
      pendingMoveRef.current = null
      dispatchWallMove(pt, draggingRemote.current, controlAllowed)
      return
    }
    pendingMoveRef.current = { x: pt.x, y: pt.y, drag: draggingRemote.current, ctrl: controlAllowed }
    if (!moveRafRef.current) {
      moveRafRef.current = window.requestAnimationFrame(() => {
        moveRafRef.current = 0
        const latest = pendingMoveRef.current
        pendingMoveRef.current = null
        if (!latest || !isLive) return
        lastHoverSent.current = performance.now()
        dispatchWallMove({ x: latest.x, y: latest.y }, latest.drag, latest.ctrl)
      })
    }
  }

  const handleScreenPointerUp = (e: React.PointerEvent) => {
    stopDragHold()
    cancelPendingMove()
    if (!draggingRemote.current) return
    draggingRemote.current = false
    try { (e.currentTarget as HTMLElement).releasePointerCapture(e.pointerId) } catch { /* ignore */ }
    const pt = normCoords(e)
    if (pt && streamHandle) {
      streamHandle.sendInput('up', { x: pt.x, y: pt.y })
    }
  }

  const handleScreenWheel = (e: React.WheelEvent) => {
    // Only capture wheel for remote scroll when selected or holding Shift;
    // regular wheel scrolls the device wall naturally without trapping the user!
    if (!canControlRemote || !streamHandle || (!selected && !e.shiftKey)) return
    e.stopPropagation()
    const pt = normCoords(e)
    if (!pt) return
    const raw = e.deltaMode === 1 ? e.deltaY * 32 : e.deltaMode === 2 ? e.deltaY * 240 : e.deltaY
    const delta = Math.max(-480, Math.min(480, Math.round(-raw)))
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

  const handleDragStart = (e: React.DragEvent) => {
    if (editing || (e.target as HTMLElement).closest('button, input, label')) {
      e.preventDefault()
      return
    }
    e.dataTransfer.setData('application/x-runfold-peer', peer.id)
    e.dataTransfer.effectAllowed = 'move'
  }

  const handleDragOver = (e: React.DragEvent) => {
    if (!e.dataTransfer.types.includes('application/x-runfold-peer')) return
    e.preventDefault()
    e.dataTransfer.dropEffect = 'move'
    if (!dragOver) setDragOver(true)
  }

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault()
    setDragOver(false)
    const srcId = e.dataTransfer.getData('application/x-runfold-peer')
    if (srcId && srcId !== peer.id && onReorderDrop) {
      onReorderDrop(srcId, peer.id)
    }
  }

  const lodLabel =
    lod === 'paused' ? t('休眠', 'Idle')
      : lod === 'micro' ? 'ECO'
        : lod === 'thumb' ? 'SD'
          : lod === 'preview' ? 'HD'
            : lod === 'clear' ? 'FHD'
              : 'BAL'

  return (
    <article
      ref={cardRef}
      className="hub-card cc-device-card"
      data-peer-id={peer.id}
      data-kind={peer.device_kind}
      data-status={status}
      data-selected={selected}
      data-compact={compact}
      data-drag-over={dragOver}
      draggable={!canControlRemote}
      onDragStart={handleDragStart}
      onDragOver={handleDragOver}
      onDragLeave={() => setDragOver(false)}
      onDrop={handleDrop}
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
      {/* Clean Enterprise Card Header (draggable handle for reorder / move to group) */}
      <header
        className="hub-card-head"
        draggable
        onDragStart={handleDragStart}
        onDoubleClick={(e) => {
          if ((e.target as HTMLElement).closest('button, input')) return
          onExpand(peer)
        }}
      >
        <button
          type="button"
          className="hub-check-btn"
          data-checked={selected}
          data-visible={selected || selectionMode}
          aria-label={selected ? t('取消选择', 'Deselect') : t('选择设备', 'Select device')}
          aria-pressed={selected}
          onClick={(e) => {
            e.stopPropagation()
            onToggleSelect(peer.id, true)
          }}
        >
          {selected && <Check size={11} strokeWidth={3} />}
        </button>

        <span className="hub-status-dot" data-status={status} title={status} />
        <DeviceIdentityBadge logo={peer.logo} color={peer.color} size={18} />

        {editing ? (
          <input
            autoFocus
            className="hub-name-input"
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
          <div
            className="hub-card-title-wrap"
            onDoubleClick={(e) => {
              e.stopPropagation()
              setDraftName(peer.name)
              setEditing(true)
            }}
            title={`${peer.name} · ${peer.connect_code || peer.base_url}`}
          >
            <span className="hub-card-title">{peer.name}</span>
            {!compact && group && (
              <span className="hub-group-chip" style={{ ['--chip-color' as string]: group.color || '#365ce5' }}>
                <i />
                <span>{group.name}</span>
              </span>
            )}
          </div>
        )}

        <div className="hub-card-tools">
          {!compact && peer.trust_mode === 'permanent' && (
            <span className="hub-mini-badge hub-badge-trust" title={t('长期持久信任', 'Permanent trust')}>
              <ShieldCheck size={11} />
            </span>
          )}
          {!compact && !controlAllowed && (
            <span className="hub-mini-badge" title={t('仅观看模式', 'View only')}>
              <Eye size={11} />
            </span>
          )}
          {!compact && isLive && (
            <span className="hub-telemetry-pill" title={`${lodLabel} · ${fmtKbps(telemetry?.bytesPerSec || 0)}`}>
              {telemetry?.fps ? `${telemetry.fps} FPS` : lodLabel}
            </span>
          )}
          {peer.has_key && (
            <button
              type="button"
              className="hub-card-btn"
              data-live={started}
              aria-label={started ? t('关闭连接', 'Stop connection') : t('启动连接', 'Start connection')}
              title={started ? t('断开画面', 'Stop stream') : t('启动画面', 'Start stream')}
              onClick={(e) => {
                e.stopPropagation()
                if (started) onStopStream(peer)
                else onStartStream(peer)
              }}
            >
              <Power size={12} />
            </button>
          )}
          <button
            type="button"
            className="hub-card-btn hub-btn-expand"
            aria-label={t('放大操控', 'Expand remote control') + ' ' + peer.name}
            title={t('进入单设备专注远控', 'Open focused remote control')}
            onClick={(e) => {
              e.stopPropagation()
              onExpand(peer)
            }}
          >
            <Maximize2 size={12} />
          </button>
          {!compact && (
            <button
              type="button"
              className="hub-card-btn hub-btn-danger"
              aria-label={t('移除设备', 'Remove device') + ' ' + peer.name}
              title={t('从工作台移除', 'Remove device')}
              onClick={(e) => {
                e.stopPropagation()
                onRemove(peer)
              }}
            >
              <Trash2 size={12} />
            </button>
          )}
        </div>
      </header>

      {/* Aspect-Locked Proportional Device Stage */}
      <div
        className="hub-stage"
        data-kind={peer.device_kind}
        data-portrait={portraitStage && isMobile}
        data-live={isLive}
        onDoubleClick={() => {
          if (!canControlRemote) onExpand(peer)
        }}
      >
        <div
          className="hub-device-frame"
          data-kind={peer.device_kind}
          data-portrait={portraitStage && isMobile}
          data-live={isLive}
        >
          <div
            ref={screenRef}
            className="hub-screen"
            data-interactive={canControlRemote}
            onPointerDown={handleScreenPointerDown}
            onPointerMove={handleScreenPointerMove}
            onPointerUp={handleScreenPointerUp}
            onPointerCancel={handleScreenPointerUp}
            onWheel={handleScreenWheel}
            onContextMenu={(e) => {
              if (isLive) e.preventDefault()
            }}
          >
            <canvas ref={canvasRef} className="hub-screen-canvas" />

            {clickFlash && (
              <span
                key={clickFlash.id}
                className="cc-click-ring"
                style={{ left: `${clickFlash.x * 100}%`, top: `${clickFlash.y * 100}%`, borderColor: peer.color }}
              />
            )}

            {showCursors && isLive && remoteCursors.length > 0 && (
              <div className="pointer-events-none absolute inset-0 overflow-hidden">
                {remoteCursors.map((c) => (
                  <RemoteMultiplayerCursor key={c.id} cursor={c} compact />
                ))}
              </div>
            )}
          </div>
        </div>

        {!isLive && (
          <div className="hub-screen-overlay" data-status={status}>
            {status === 'unpaired' ? (
              <>
                <div className="hub-overlay-icon">
                  {isMobile ? <Smartphone size={16} className="text-slate-500" /> : <WifiOff size={16} className="text-slate-500" />}
                </div>
                {!compact && <span className="hub-overlay-title">{t('待配对授权', 'Not paired')}</span>}
                <button
                  type="button"
                  className="hub-overlay-btn"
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
                <div className="hub-overlay-icon hub-icon-ready">
                  {isMobile ? <Smartphone size={16} className="text-[#0071e3]" /> : <Monitor size={16} className="text-[#0071e3]" />}
                </div>
                {!compact && <span className="hub-overlay-title">{t('已就绪 · 待启动', 'Ready')}</span>}
                <button
                  type="button"
                  className="hub-overlay-btn"
                  onClick={(e) => {
                    e.stopPropagation()
                    onStartStream(peer)
                  }}
                >
                  <Play size={11} fill="currentColor" />
                  <span>{t('启动连接', 'Start')}</span>
                </button>
                {!compact && (
                  <label
                    className="hub-autostart-toggle"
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
                {!compact && <span className="hub-overlay-sub">{t('视口外省流休眠', 'Hibernated')}</span>}
              </>
            ) : status === 'connecting' ? (
              <>
                <div className="hub-overlay-icon">
                  <DeviceIdentityBadge logo={peer.logo} color={peer.color} size={18} />
                </div>
                {!compact && <span className="hub-overlay-title">{t('正在建立加密画面…', 'Connecting…')}</span>}
                <div className="cc-loading-track" aria-hidden="true">
                  <div className="cc-loading-bar" />
                </div>
              </>
            ) : (
              <>
                <div className="hub-overlay-icon hub-icon-warn">
                  <WifiOff size={16} className="text-amber-600" />
                </div>
                {!compact && (
                  <span className="hub-overlay-sub truncate max-w-[88%]">
                    {telemetry?.error || t('设备暂未在线', 'Offline')}
                  </span>
                )}
                <button
                  type="button"
                  className="hub-overlay-btn"
                  onClick={(e) => {
                    e.stopPropagation()
                    onReconnect(peer)
                  }}
                >
                  <RefreshCw size={11} />
                  <span>{t('重新连接', 'Reconnect')}</span>
                </button>
              </>
            )}
          </div>
        )}
      </div>
    </article>
  )
})
