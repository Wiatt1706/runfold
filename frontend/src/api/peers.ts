import { req } from './client'
import type { ShareStatus } from './remote'
import {
  DEFAULT_STUN_SERVERS,
  buildPollAckFields,
  createSignedRemoteActions,
  decodeEncryptedFramePacket,
  deriveAesGcmKey,
  drawTiles,
  encryptInputBatch,
  importHmacKey,
  safeCloseDataChannel,
  safeClosePeerConnection,
  signHmacParts,
  waitForIceGathering,
} from './remoteTransport'
import type {
  CanvasGroup,
  CanvasPrefs,
  DeviceIdentity,
  MobileInfo,
  RemoteCursorInfo,
  RemotePeer,
  StreamLodTier,
} from '../types'

const localHeaders = { 'X-Runfold-Local': 'studio' }

export interface CanvasStateResponse {
  peers: RemotePeer[]
  groups: CanvasGroup[]
  prefs: CanvasPrefs
  local_identity: DeviceIdentity
  inbound: ShareStatus
  relay: MobileInfo['relay']
}

export interface PeerCredentials {
  id: string
  name: string
  device_kind: 'desktop' | 'mobile'
  base_url: string
  pin: string
  binding: string
  device_key: string
  trust_mode: 'permanent' | 'session' | 'timed'
  logo: string
  color: string
}

export const peersApi = {
  getCanvas: (signal?: AbortSignal) =>
    req<CanvasStateResponse>('/api/peers/canvas', { headers: localHeaders, cache: 'no-store', signal }),

  upsertPeer: (payload: Partial<RemotePeer> & { name: string; base_url: string; pin?: string; device_key?: string }) =>
    req<RemotePeer>('/api/peers', { method: 'POST', headers: localHeaders, body: JSON.stringify(payload) }),

  patchPeer: (peerId: string, patch: Partial<RemotePeer>) =>
    req<RemotePeer>(`/api/peers/${encodeURIComponent(peerId)}`, {
      method: 'PATCH',
      headers: localHeaders,
      body: JSON.stringify(patch),
    }),

  deletePeer: (peerId: string) =>
    req<{ ok: boolean }>(`/api/peers/${encodeURIComponent(peerId)}`, { method: 'DELETE', headers: localHeaders }),

  credentials: (peerId: string, signal?: AbortSignal) =>
    req<PeerCredentials>(`/api/peers/${encodeURIComponent(peerId)}/credentials`, {
      headers: localHeaders,
      cache: 'no-store',
      signal,
    }),

  addLocal: () =>
    req<RemotePeer>('/api/peers/add-local', { method: 'POST', headers: localHeaders }),

  createGroup: (payload: {
    name: string
    color?: string
    x?: number
    y?: number
    width?: number
    height?: number
    member_ids?: string[]
  }) =>
    req<CanvasGroup>('/api/peers/groups', { method: 'POST', headers: localHeaders, body: JSON.stringify(payload) }),

  patchGroup: (groupId: string, patch: Partial<CanvasGroup>) =>
    req<CanvasGroup>(`/api/peers/groups/${encodeURIComponent(groupId)}`, {
      method: 'PATCH',
      headers: localHeaders,
      body: JSON.stringify(patch),
    }),

  deleteGroup: (groupId: string) =>
    req<{ ok: boolean }>(`/api/peers/groups/${encodeURIComponent(groupId)}`, { method: 'DELETE', headers: localHeaders }),

  saveLayout: (payload: {
    peers?: Array<Partial<RemotePeer> & { id: string }>
    groups?: Array<Partial<CanvasGroup> & { id: string }>
    prefs?: Partial<CanvasPrefs>
  }) =>
    req<{ ok: boolean; peers: RemotePeer[]; groups: CanvasGroup[]; prefs: CanvasPrefs }>('/api/peers/layout', {
      method: 'POST',
      headers: localHeaders,
      body: JSON.stringify(payload),
    }),

  initiatePair: (payload: {
    target: string
    name?: string
    pin?: string
    device_kind?: 'desktop' | 'mobile'
    group_id?: string
    want_permanent?: boolean
    relay_url?: string
  }, signal?: AbortSignal) =>
    req<{
      status: 'approved' | 'pending'
      peer?: RemotePeer
      pending_id?: string
      verify_code?: string
      base_url?: string
      resolved?: { name?: string; device_kind?: 'desktop' | 'mobile'; connect_code?: string; base_url: string }
    }>('/api/peers/pair', { method: 'POST', headers: localHeaders, body: JSON.stringify(payload), signal }),

  pollPair: (payload: {
    base_url: string
    pending_id: string
    name?: string
    device_kind?: 'desktop' | 'mobile'
    connect_code?: string
    group_id?: string
  }, signal?: AbortSignal) =>
    req<{ status: 'approved' | 'pending' | 'rejected' | 'expired'; peer?: RemotePeer; verify_code?: string }>(
      '/api/peers/pair/poll',
      { method: 'POST', headers: localHeaders, body: JSON.stringify(payload), signal },
    ),

  cancelPair: (base_url: string, pending_id: string) =>
    req<{ ok: boolean }>('/api/peers/pair/cancel', {
      method: 'POST',
      headers: localHeaders,
      body: JSON.stringify({ base_url, pending_id }),
    }),
}

const LOD_ORDER: Array<'micro' | 'thumb' | 'preview' | 'economy' | 'balanced' | 'clear'> = [
  'micro', 'thumb', 'preview', 'economy', 'balanced', 'clear',
]
const RTC_ICE_SERVERS: RTCIceServer[] = DEFAULT_STUN_SERVERS
const importHmac = importHmacKey
const hmacSign = signHmacParts
const deriveAes = deriveAesGcmKey

export interface ControlFloorState {
  owner_id: string
  owner_label: string
  owner_color: string
  is_owner: boolean
  locked: boolean
  active_viewers: number
}

export interface PeerStreamTelemetry {
  status: 'connecting' | 'live' | 'paused' | 'offline' | 'error'
  error?: string
  transport: 'webrtc' | 'ws' | 'http' | 'idle'
  rttMs?: number
  profile: StreamLodTier
  width: number
  height: number
  fps: number
  bytesPerSec: number
  totalBytes: number
  controlAllowed: boolean
  keyboardAllowed: boolean
  shortcutsAllowed: boolean
  clipboardAllowed: boolean
  monitors: number
  monitor: number
  localBusy: boolean
  remoteCursors: RemoteCursorInfo[]
  controlState?: ControlFloorState
}

export interface PeerStreamHandle {
  setLod: (tier: StreamLodTier) => void
  setFocused: (focused: boolean) => void
  sendInput: (op: string, payload?: Record<string, unknown>) => boolean
  sendCursor: (x: number, y: number, clicking?: boolean) => boolean
  claimControl: (lock?: boolean) => boolean
  releaseControl: () => boolean
  setControlLock: (locked: boolean) => boolean
  switchMonitor: (index: number) => Promise<{ ok: boolean; monitor: number; monitors: number }>
  listWindows: () => Promise<{ ok: boolean; windows: Array<{ hwnd: number; title: string; process: string; minimized: boolean; foreground: boolean }> }>
  focusWindow: (hwnd: number, showDesktop?: boolean) => Promise<{ ok: boolean }>
  pushClipboard: (text: string, paste?: boolean) => Promise<{ ok: boolean }>
  attachCanvas: (canvas: HTMLCanvasElement | null) => void
  attachVideo: (video: HTMLVideoElement | null) => void
  close: () => void
}

function isLanPeerUrl(rawUrl: string): boolean {
  try {
    const u = new URL(rawUrl, location.href)
    if (u.pathname.includes('/d/')) return false
    return /^(localhost|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|\[::1\])/.test(u.hostname)
  } catch {
    return false
  }
}

function gatherPeerIceFast(pc: RTCPeerConnection, local: boolean, hasTurn: boolean, maxMs = 1400): Promise<void> {
  if (pc.iceGatheringState === 'complete') return Promise.resolve()
  return new Promise(resolve => {
    let done = false
    let settleTimer = 0
    let hasHost = false
    let hasSrflx = false
    let hasRelay = false
    const finish = () => {
      if (done) return
      done = true
      window.clearTimeout(hardTimer)
      window.clearTimeout(settleTimer)
      pc.removeEventListener('icegatheringstatechange', onState)
      pc.removeEventListener('icecandidate', onCand)
      resolve()
    }
    const scheduleSettle = (ms: number) => {
      window.clearTimeout(settleTimer)
      settleTimer = window.setTimeout(finish, ms)
    }
    const onCand = (ev: RTCPeerConnectionIceEvent) => {
      const c = ev.candidate?.candidate || ''
      if (!c) { finish(); return }
      if (/\btyp host\b/.test(c)) hasHost = true
      if (/\btyp (srflx|prflx)\b/.test(c)) hasSrflx = true
      if (/\btyp relay\b/.test(c)) hasRelay = true
      if (local && hasHost) {
        scheduleSettle(70)
      } else if (hasSrflx && (!hasTurn || hasRelay)) {
        scheduleSettle(100)
      } else if (hasSrflx && hasTurn) {
        scheduleSettle(240)
      } else if (hasRelay) {
        scheduleSettle(180)
      }
    }
    const onState = () => { if (pc.iceGatheringState === 'complete') finish() }
    const hardTimer = window.setTimeout(finish, maxMs)
    pc.addEventListener('icegatheringstatechange', onState)
    pc.addEventListener('icecandidate', onCand)
  })
}

/**
 * Multi-peer encrypted adaptive LOD stream engine designed for 100-device Control Canvas.
 * Authenticates silently via persisted permanent binding + 256-bit HMAC key (zero re-prompts).
 * Supports instant off-screen hibernation (`paused`) and dynamic LOD scaling (`micro` -> `clear`).
 */
export function openPeerStream(options: {
  creds: PeerCredentials
  identity: { label: string; color: string; logo: string; device_kind: 'desktop' | 'mobile' }
  initialLod: StreamLodTier
  onTelemetry: (t: PeerStreamTelemetry) => void
  onFrameRendered?: (width: number, height: number) => void
}): PeerStreamHandle {
  const { creds, identity, onTelemetry, onFrameRendered } = options
  let lod: StreamLodTier = options.initialLod
  let focused = false
  let closed = false
  let targetCanvas: HTMLCanvasElement | null = null
  let targetCtx: CanvasRenderingContext2D | null = null
  let targetVideo: HTMLVideoElement | null = null
  let backingCanvas: HTMLCanvasElement | null = null
  let backingCtx: CanvasRenderingContext2D | null = null

  let ws: WebSocket | undefined
  let polling = false
  let sending = false
  let useProxy = false
  let nonce = ''
  let hmacKey: CryptoKey | undefined
  let videoKey: CryptoKey | undefined
  let inputKey: CryptoKey | undefined

  let pollIdx = 0
  let sentSeq = 0
  let recvFrame = 0
  let lastImage = 0
  let tick = 0
  let seq = 0
  let gesture = 0
  let width = 0
  let height = 0
  let partial = false
  let atlas = false
  let inlineAck = false
  let controlAllowed = true
  let keyboardAllowed = true
  let shortcutsAllowed = true
  let clipboardAllowed = true
  let monitors = 1
  let monitor = 0
  let localBusy = false
  let remoteCursors: RemoteCursorInfo[] = []
  let controlState: ControlFloorState | undefined
  let queue: Array<Record<string, unknown>> = []
  let latestAck: Record<string, unknown> | undefined
  let heartbeatAck: Record<string, unknown> | undefined

  let frameCounter = 0
  let fps = 0
  let totalBytes = 0
  let windowBytes = 0
  let bytesPerSec = 0
  let lastStatAt = performance.now()
  let lastStatus: PeerStreamTelemetry['status'] = lod === 'paused' ? 'paused' : 'connecting'
  let lastError = ''
  let aliveTimer = 0
  let httpTimer = 0
  let wsTimeout = 0
  let reconnectTimer = 0
  let abortCtrl = new AbortController()
  let sessionGen = 0
  let pollSlow = 0
  let inputFlushTimer = 0

  let rtc: RTCPeerConnection | null = null
  let rtcChannel: RTCDataChannel | null = null
  let rtcMotionChannel: RTCDataChannel | null = null
  let rtcVideo: HTMLVideoElement | null = null
  let rtcStream: MediaStream | null = null
  let rtcRaf = 0
  let rtcStatsTimer = 0
  let rtcWatchTimer = 0
  let rtcLive = false
  let rtcReported = false
  let rtcBytesPrev = 0
  let rtcDecodedPrev = 0
  let rtcFailedOnce = false
  let rtcCanUpgrade = false
  let rttMs: number | undefined

  function emitTelemetry(override?: Partial<PeerStreamTelemetry>) {
    onTelemetry({
      status: lastStatus,
      error: lastError || undefined,
      transport: rtcLive ? 'webrtc' : polling ? 'http' : ws?.readyState === WebSocket.OPEN ? 'ws' : 'idle',
      rttMs,
      profile: lod,
      width,
      height,
      fps: lod === 'paused' ? 0 : fps,
      bytesPerSec: lod === 'paused' ? 0 : bytesPerSec,
      totalBytes,
      controlAllowed,
      keyboardAllowed,
      shortcutsAllowed,
      clipboardAllowed,
      monitors,
      monitor,
      localBusy,
      remoteCursors,
      controlState,
      ...override,
    })
  }

  function effectiveProfile(): 'micro' | 'thumb' | 'preview' | 'economy' | 'balanced' | 'clear' {
    if (lod === 'paused') return 'micro'
    const base = Math.max(0, LOD_ORDER.indexOf(lod))
    const shift = pollSlow >= 3 && base > 0 ? 1 : 0
    return LOD_ORDER[Math.max(0, base - shift)]
  }

  function peerHttpUrl(path: string): string {
    const cleanPath = path.startsWith('/') ? path : '/' + path
    if (useProxy) {
      return `/api/peers/${encodeURIComponent(creds.id)}/proxy${cleanPath}`
    }
    return `${creds.base_url.replace(/\/+$/, '')}${cleanPath}`
  }

  function peerWsUrl(): string {
    if (useProxy) {
      const proto = location.protocol === 'https:' ? 'wss:' : 'ws:'
      return `${proto}//${location.host}/api/peers/${encodeURIComponent(creds.id)}/ws/stream`
    }
    const base = new URL(`${creds.base_url.replace(/\/+$/, '')}/api/remote/stream`, location.href)
    base.protocol = base.protocol === 'https:' ? 'wss:' : 'ws:'
    return base.toString()
  }

  function peerHeaders(contentType = 'application/json'): Record<string, string> {
    const h: Record<string, string> = { 'Content-Type': contentType }
    if (useProxy) {
      h['X-Runfold-Local'] = 'studio'
    } else {
      if (creds.pin) h['X-AutoForge-Pin'] = creds.pin
      if (creds.binding) h['X-Runfold-Binding'] = creds.binding
    }
    return h
  }

  async function remoteFetch(path: string, body: BodyInit, contentType = 'application/json', timeoutMs = 4500) {
    const ctrl = new AbortController()
    const cancel = () => ctrl.abort()
    abortCtrl.signal.addEventListener('abort', cancel, { once: true })
    const timer = window.setTimeout(cancel, timeoutMs)
    try {
      const res = await fetch(peerHttpUrl(path), {
        method: 'POST',
        headers: peerHeaders(contentType),
        body,
        cache: 'no-store',
        signal: ctrl.signal,
      })
      if (!res.ok) {
        let msg = `HTTP ${res.status}`
        try {
          const j = await res.json()
          if (j?.detail) msg = j.detail
        } catch { /* ignore */ }
        const err = new Error(msg) as Error & { status?: number }
        err.status = res.status
        throw err
      }
      return res
    } finally {
      window.clearTimeout(timer)
      abortCtrl.signal.removeEventListener('abort', cancel)
    }
  }

  function ensureBacking(w: number, h: number) {
    if (!backingCanvas) {
      backingCanvas = document.createElement('canvas')
      backingCtx = backingCanvas.getContext('2d', { alpha: false })
    }
    if (backingCanvas.width !== w || backingCanvas.height !== h) {
      backingCanvas.width = w
      backingCanvas.height = h
      backingCtx = backingCanvas.getContext('2d', { alpha: false })
    }
  }

  function paintToTarget() {
    if (!targetCanvas || !backingCanvas || !width || !height) return
    if (targetCanvas.width !== width || targetCanvas.height !== height) {
      targetCanvas.width = width
      targetCanvas.height = height
      targetCtx = targetCanvas.getContext('2d', { alpha: false })
    }
    if (!targetCtx) targetCtx = targetCanvas.getContext('2d', { alpha: false })
    if (targetCtx) targetCtx.drawImage(backingCanvas, 0, 0)
  }

  function applySampleMeta(meta: Record<string, any>) {
    tick = meta.tick || tick
    controlAllowed = meta.control !== false
    keyboardAllowed = Boolean(meta.keyboard)
    shortcutsAllowed = Boolean(meta.shortcuts)
    clipboardAllowed = Boolean(meta.file_transfer)
    if (typeof meta.monitors === 'number') monitors = meta.monitors
    if (typeof meta.monitor === 'number') monitor = meta.monitor
    localBusy = Boolean(meta.local_busy)
    if (Array.isArray(meta.remote_cursors)) remoteCursors = meta.remote_cursors
    if (meta.control_state && typeof meta.control_state === 'object') {
      const prev = controlState
      const next = meta.control_state as ControlFloorState
      controlState = next
      if (
        !prev ||
        prev.owner_id !== next.owner_id ||
        prev.is_owner !== next.is_owner ||
        prev.locked !== next.locked ||
        prev.active_viewers !== next.active_viewers
      ) {
        emitTelemetry()
      }
    }
    if (meta.unavailable) {
      lastStatus = 'paused'
      lastError = '目标桌面已锁定或暂不可用'
    }
  }

  async function handlePacket(raw: ArrayBuffer, fromSocket: boolean) {
    if (closed || !videoKey || (fromSocket && polling)) return
    if (!(raw instanceof ArrayBuffer) || raw.byteLength < 29) return
    totalBytes += raw.byteLength
    windowBytes += raw.byteLength
    const decoded = await decodeEncryptedFramePacket(raw, videoKey, recvFrame)
    if (!decoded) return
    const { frameNo, meta, jpegBytes: jpg } = decoded

    applySampleMeta(meta)
    inlineAck = Boolean(meta.inline_ack)
    partial = Boolean(meta.partial)
    atlas = partial && Boolean(meta.atlas)

    if (meta.unavailable) {
      recvFrame = frameNo
      lastImage = 0
      emitTelemetry()
      return
    }

    const isDelta = Boolean(meta.patch || meta.tiles)
    if (jpg.byteLength && isDelta && (!lastImage || meta.base !== lastImage)) {
      return
    }
    const bitmap = jpg.byteLength ? await createImageBitmap(new Blob([jpg], { type: 'image/jpeg' })) : null
    try {
      if (closed || (fromSocket && polling) || frameNo <= recvFrame) return
      if (bitmap) {
        if (meta.tiles && backingCtx && width && height) {
          drawTiles(backingCtx, bitmap, meta.tiles)
          if (targetCanvas) {
            if (targetCanvas.width !== width || targetCanvas.height !== height) {
              paintToTarget()
            } else {
              if (!targetCtx) targetCtx = targetCanvas.getContext('2d', { alpha: false })
              if (targetCtx) drawTiles(targetCtx, bitmap, meta.tiles)
            }
          }
        } else if (meta.patch && backingCtx && width && height) {
          backingCtx.drawImage(bitmap, meta.patch[0], meta.patch[1])
          if (targetCanvas) {
            if (targetCanvas.width !== width || targetCanvas.height !== height) {
              paintToTarget()
            } else {
              if (!targetCtx) targetCtx = targetCanvas.getContext('2d', { alpha: false })
              if (targetCtx) targetCtx.drawImage(bitmap, meta.patch[0], meta.patch[1])
            }
          }
        } else {
          width = bitmap.width
          height = bitmap.height
          ensureBacking(width, height)
          backingCtx?.drawImage(bitmap, 0, 0)
          paintToTarget()
        }
        lastImage = meta.image || frameNo
        onFrameRendered?.(width, height)
      }
      recvFrame = frameNo
      frameCounter++
      const now = performance.now()
      const dt = now - lastStatAt
      let statsUpdated = false
      if (dt >= 1000) {
        fps = Math.round((frameCounter * 1000) / dt)
        bytesPerSec = Math.round((windowBytes * 1000) / dt)
        frameCounter = 0
        windowBytes = 0
        lastStatAt = now
        statsUpdated = true
      }
      const nextStatus = lod === 'paused' ? 'paused' : 'live'
      const statusChanged = lastStatus !== nextStatus || Boolean(lastError)
      lastError = ''
      lastStatus = nextStatus
      // Only emit telemetry when stats/status actually change (avoid 30Hz React re-renders).
      if (statusChanged || statsUpdated || (Array.isArray(meta.remote_cursors) && meta.remote_cursors.length > 0)) {
        emitTelemetry()
      }
      // Always ACK WS frames immediately so the server's 2-frame pipeline never stalls.
      if (!polling && lod !== 'paused') {
        sendAlive(false)
      }
    } finally {
      bitmap?.close()
    }
  }

  async function flushQueue() {
    if (sending || closed || !queue.length || !inputKey) return
    sending = true
    const batch = queue
    queue = []
    if (polling && latestAck && batch[0].op !== 'alive') {
      batch.unshift({ op: 'alive', reuse: true, ...latestAck })
    }
    try {
      const packet = await encryptInputBatch(inputKey, ++sentSeq, batch)
      if (closed) return
      if (!polling && ws?.readyState === WebSocket.OPEN) {
        ws.send(packet)
      } else {
        await remoteFetch('/api/remote/input', new Blob([nonce, packet]), 'application/octet-stream', 3000)
      }
    } catch (e: any) {
      queue = []
      if (!closed) {
        if (e?.status === 403 || e?.status === 409) {
          handleFatal(e.message || '远程会话已断开', true)
        } else {
          fallbackToHttp()
        }
      }
    } finally {
      sending = false
      if (queue.length && !closed) void flushQueue()
    }
  }

  function enqueue(msg: Record<string, unknown>): boolean {
    if (closed || queue.length >= 96) return false
    const op = String(msg.op || '')
    const isMotionOp = op === 'hover' || op === 'move' || op === 'cursor'
    if (isMotionOp && rtcMotionChannel && rtcMotionChannel.readyState === 'open') {
      if (rtcMotionChannel.bufferedAmount > 8192) return false
      try {
        rtcMotionChannel.send(JSON.stringify(msg))
        return true
      } catch { /* Fall back to control channel or encrypted queue. */ }
    }
    if (rtcChannel && rtcChannel.readyState === 'open') {
      try {
        rtcChannel.send(JSON.stringify(msg))
        return true
      } catch { /* Fall back to the encrypted queue. */ }
    }
    if (!inputKey) return false
    if (['hover', 'move', 'alive', 'cursor'].includes(op) && queue[queue.length - 1]?.op === op) {
      queue.pop()
    }
    // Discrete clicks/keys never wait behind a trailing hover packet.
    if ((op === 'down' || op === 'up' || op === 'middle' || op === 'key' || op === 'chord') && queue[queue.length - 1]?.op === 'hover') {
      queue.pop()
    }
    queue.push(msg)
    if (polling && ['hover', 'move', 'scroll', 'cursor'].includes(op)) {
      if (!inputFlushTimer) {
        inputFlushTimer = window.setTimeout(() => {
          inputFlushTimer = 0
          void flushQueue()
        }, 40)
      }
      return true
    }
    if (polling) {
      window.clearTimeout(inputFlushTimer)
      inputFlushTimer = 0
    }
    queueMicrotask(() => { void flushQueue() })
    return true
  }

  function sendAlive(includeIdentity = false) {
    if (closed || (!tick && !rtcLive)) return
    const prof = effectiveProfile()
    const isPaused = lod === 'paused'
    const msg: Record<string, unknown> = {
      op: 'alive',
      seq: ++seq,
      gesture,
      tick,
      frame: recvFrame,
      reuse: true,
      partial,
      atlas,
      pipeline: !polling,
      profile: prof,
      idle: prof === 'micro' || prof === 'thumb',
      paused: isPaused,
      local_pointer: true,
    }
    if (includeIdentity) {
      msg.identity = {
        label: identity.label,
        color: identity.color,
        logo: identity.logo,
        device_kind: identity.device_kind,
      }
    }
    if (inlineAck) {
      latestAck = {
        frame: recvFrame,
        tick,
        profile: prof,
        idle: Boolean(msg.idle),
        paused: isPaused,
        partial,
        atlas,
        local_pointer: true,
      }
      if (polling) {
        heartbeatAck = latestAck
        return
      }
    }
    enqueue(msg)
  }

  async function httpPullLoop() {
    if (closed || !hmacKey || !nonce) return
    if (lod === 'paused') {
      httpTimer = window.setTimeout(() => { void httpPullLoop() }, 1000)
      return
    }
    const idx = ++pollIdx
    const startedAt = performance.now()
    try {
      const ack = heartbeatAck as any
      heartbeatAck = undefined
      const fields = buildPollAckFields(ack)
      const proof = await hmacSign(hmacKey, nonce, 'poll', String(idx), ...fields)
      if (closed) return
      const res = await remoteFetch(
        '/api/remote/frame',
        JSON.stringify({ nonce, index: idx, proof, paused: false, profile: effectiveProfile(), ...ack }),
        'application/json',
        5500,
      )
      await handlePacket(await res.arrayBuffer(), false)
      if (!closed) {
        const elapsed = performance.now() - startedAt
        if (elapsed > 170) pollSlow = Math.min(3, pollSlow + 1)
        else if (elapsed < 80) pollSlow = Math.max(0, pollSlow - 1)
        const base = lod === 'micro' ? 380 : lod === 'thumb' ? 70 : 12
        const delay = Math.round(base * (1 + pollSlow * 0.5))
        httpTimer = window.setTimeout(() => { void httpPullLoop() }, delay)
      }
    } catch (e: any) {
      if (closed) return
      if (e?.status === 403 || e?.status === 409) {
        handleFatal(e.message || '设备授权已变更', true)
      } else {
        pollSlow = Math.min(3, pollSlow + 1)
        httpTimer = window.setTimeout(() => { void httpPullLoop() }, 900)
      }
    }
  }

  function teardownRtc() {
    window.clearTimeout(rtcWatchTimer)
    rtcWatchTimer = 0
    if (rtcStatsTimer) {
      window.clearInterval(rtcStatsTimer)
      rtcStatsTimer = 0
    }
    if (rtcRaf) {
      window.cancelAnimationFrame(rtcRaf)
      rtcRaf = 0
    }
    safeCloseDataChannel(rtcChannel)
    rtcChannel = null
    safeCloseDataChannel(rtcMotionChannel)
    rtcMotionChannel = null
    safeClosePeerConnection(rtc)
    rtc = null
    if (targetVideo && targetVideo.srcObject === rtcStream) {
      try { targetVideo.pause() } catch { /* ignore */ }
      targetVideo.srcObject = null
    }
    if (rtcStream) {
      rtcStream.getTracks().forEach(track => { try { track.stop() } catch { /* ignore */ } })
      rtcStream = null
    }
    if (rtcVideo) {
      const video = rtcVideo
      rtcVideo = null
      try { video.pause() } catch { /* ignore */ }
      video.srcObject = null
    }
    rtcLive = false
    rtcReported = false
    rtcBytesPrev = 0
    rtcDecodedPrev = 0
    rttMs = undefined
  }

  function bindRtcStreamToVideo(el: HTMLVideoElement | null) {
    if (!el || !rtcStream) return
    if (el.srcObject !== rtcStream) {
      el.muted = true
      el.autoplay = true
      el.playsInline = true
      el.srcObject = rtcStream
      void el.play().catch(() => {})
    }
  }

  function rtcStartRender() {
    if (rtcRaf) return
    const step = () => {
      if (closed || !rtcStream) {
        rtcRaf = 0
        return
      }
      rtcRaf = requestAnimationFrame(step)
      // When a dedicated hardware <video> element is attached (FocusedRemoteStage),
      // skip 2D canvas drawImage completely for zero-copy 30-60fps GPU rendering!
      if (targetVideo && targetVideo.srcObject === rtcStream) {
        const vw = targetVideo.videoWidth || 0
        const vh = targetVideo.videoHeight || 0
        if (vw > 0 && vh > 0) {
          if (width !== vw || height !== vh) {
            width = vw
            height = vh
          }
          if (!rtcLive) {
            rtcLive = true
            window.clearTimeout(rtcWatchTimer)
            lastStatus = lod === 'paused' ? 'paused' : 'live'
            lastError = ''
            if (!rtcReported) {
              rtcReported = true
              onFrameRendered?.(width, height)
            }
            emitTelemetry()
          }
        }
        return
      }
      const video = rtcVideo
      const vw = video?.videoWidth || 0
      const vh = video?.videoHeight || 0
      if (!video || vw <= 0 || vh <= 0) return
      if (width !== vw || height !== vh) {
        width = vw
        height = vh
      }
      const canvas = targetCanvas
      if (canvas) {
        if (canvas.width !== vw || canvas.height !== vh) {
          canvas.width = vw
          canvas.height = vh
          targetCtx = canvas.getContext('2d', { alpha: false })
        }
        if (!targetCtx) targetCtx = canvas.getContext('2d', { alpha: false })
        if (targetCtx) targetCtx.drawImage(video, 0, 0, vw, vh)
      }
      rtcLive = true
    }
    rtcRaf = requestAnimationFrame(step)
  }

  function attachRtcStatsLoop(pc: RTCPeerConnection) {
    let lastRtcStatsAt = performance.now()
    rtcStatsTimer = window.setInterval(async () => {
      if (rtc !== pc || closed) return
      try {
        const stats = await pc.getStats()
        let decoded = 0
        let bytes = 0
        let fpsNow = -1
        let frameW = 0
        let frameH = 0
        let pairRtt: number | undefined
        stats.forEach((report: any) => {
          if (report?.type === 'candidate-pair' && report.state === 'succeeded' && typeof report.currentRoundTripTime === 'number') {
            pairRtt = Math.round(report.currentRoundTripTime * 1000)
          }
          if (report?.type !== 'inbound-rtp') return
          if (report.kind !== 'video' && report.mediaType !== 'video') return
          decoded = Math.max(decoded, Number(report.framesDecoded) || 0)
          bytes += Number(report.bytesReceived) || 0
          if (typeof report.framesPerSecond === 'number') fpsNow = report.framesPerSecond
          if (report.frameWidth) frameW = report.frameWidth
          if (report.frameHeight) frameH = report.frameHeight
        })
        const now = performance.now()
        const dt = Math.max(1, now - lastRtcStatsAt)
        lastRtcStatsAt = now
        if (pairRtt !== undefined) rttMs = pairRtt
        if (decoded > 0) {
          rtcLive = true
          window.clearTimeout(rtcWatchTimer)
          if (frameW && frameH) {
            width = frameW
            height = frameH
          }
          const deltaBytes = Math.max(0, bytes - rtcBytesPrev)
          totalBytes += deltaBytes
          bytesPerSec = Math.round((deltaBytes * 1000) / dt)
          fps = fpsNow >= 0
            ? Math.round(fpsNow)
            : Math.round((Math.max(0, decoded - rtcDecodedPrev) * 1000) / dt)
          rtcBytesPrev = bytes
          rtcDecodedPrev = decoded
          lastStatus = lod === 'paused' ? 'paused' : 'live'
          lastError = ''
          if (!rtcReported) {
            rtcReported = true
            onFrameRendered?.(width, height)
          }
          emitTelemetry()
        } else if (lod === 'paused' || lastStatus === 'paused') {
          fps = 0
          bytesPerSec = 0
          emitTelemetry()
        }
      } catch { /* ignore */ }
    }, 1000)
  }

  function rtcFailed(isDesktopHost = false) {
    if (closed || polling) return
    rtcFailedOnce = true
    teardownRtc()
    lastStatus = 'connecting'
    lastError = ''
    if (isDesktopHost) {
      // Desktop host falls back to full-duplex encrypted binary WebSocket (not HTTP!)
      void startSession()
    } else {
      fallbackToHttp()
    }
  }

  async function tryDesktopWebrtc(
    gen: number,
    sessionNonce: string,
    key: CryptoKey,
    iceServers: RTCIceServer[],
    isLocal: boolean,
  ): Promise<boolean> {
    if (typeof RTCPeerConnection === 'undefined') return false
    let pc: RTCPeerConnection
    try {
      pc = new RTCPeerConnection({ iceServers, bundlePolicy: 'max-bundle' })
    } catch {
      return false
    }
    rtc = pc
    try {
      const control = pc.createDataChannel('control')
      const motion = pc.createDataChannel('motion', { ordered: false, maxRetransmits: 0 })
      pc.addTransceiver('video', { direction: 'recvonly' })

      control.onopen = () => {
        if (rtc !== pc) return
        rtcChannel = control
        if (tick) sendAlive(true)
      }
      control.onclose = () => { if (rtcChannel === control) rtcChannel = null }
      control.onmessage = ev => {
        if (closed || gen !== sessionGen || rtc !== pc || typeof ev.data !== 'string') return
        try {
          const sample = JSON.parse(ev.data)
          const firstTick = !tick
          applySampleMeta(sample)
          if (firstTick && tick) {
            sendAlive(true)
          }
        } catch { /* ignore */ }
      }
      motion.onopen = () => { if (rtc === pc) rtcMotionChannel = motion }
      motion.onclose = () => { if (rtcMotionChannel === motion) rtcMotionChannel = null }

      pc.ontrack = ev => {
        if (rtc !== pc) return
        // Minimize Chrome/Edge WebRTC video jitter buffer (default 100-250ms -> ~15ms)
        // for ultra-snappy interactive remote desktop feedback.
        const rx = ev.receiver as (RTCRtpReceiver & { playoutDelayHint?: number; jitterBufferTarget?: number }) | undefined
        if (rx) {
          try { if ('playoutDelayHint' in rx) rx.playoutDelayHint = 0.015 } catch { /* ignore */ }
          try { if ('jitterBufferTarget' in rx) rx.jitterBufferTarget = 15 } catch { /* ignore */ }
        }
        const stream = ev.streams[0] || new MediaStream([ev.track])
        rtcStream = stream
        if (targetVideo) {
          bindRtcStreamToVideo(targetVideo)
        } else {
          const video = document.createElement('video')
          video.muted = true
          video.autoplay = true
          video.playsInline = true
          video.srcObject = stream
          rtcVideo = video
          void video.play().catch(() => {})
        }
        rtcStartRender()
      }

      let disconnectTimer = 0
      pc.onconnectionstatechange = () => {
        if (closed || gen !== sessionGen || rtc !== pc) return
        window.clearTimeout(disconnectTimer)
        if (pc.connectionState === 'failed') {
          rtcFailed(true)
        } else if (pc.connectionState === 'disconnected') {
          disconnectTimer = window.setTimeout(() => {
            if (!closed && gen === sessionGen && rtc === pc && pc.connectionState === 'disconnected') rtcFailed(true)
          }, 2200)
        } else if (pc.connectionState === 'connected') {
          lastError = ''
        }
      }

      const offer = await pc.createOffer()
      await pc.setLocalDescription(offer)
      const hasTurn = iceServers.some(s => Boolean(s.credential))
      await gatherPeerIceFast(pc, isLocal, hasTurn, 1400)
      if (closed || gen !== sessionGen) {
        if (rtc === pc) teardownRtc()
        return false
      }
      const sdp = pc.localDescription?.sdp || offer.sdp || ''
      if (!sdp || !sdp.includes('a=candidate:')) {
        if (rtc === pc) teardownRtc()
        return false
      }
      const offerProof = await hmacSign(key, sessionNonce, 'offer', '', '', sdp)
      const res = await remoteFetch(
        '/api/remote/offer',
        JSON.stringify({ nonce: sessionNonce, run_id: '', ticket: '', sdp, resume: '', proof: offerProof }),
        'application/json',
        8000,
      )
      const answer = await res.json()
      if (!answer?.sdp || answer.proof !== await hmacSign(key, sessionNonce, 'answer', answer.sdp)) {
        throw new Error('WebRTC 应答校验失败')
      }
      await pc.setRemoteDescription({ type: 'answer', sdp: answer.sdp })
      if (closed || gen !== sessionGen) {
        if (rtc === pc) teardownRtc()
        return false
      }
      lastStatus = 'connecting'
      emitTelemetry()
      rtcWatchTimer = window.setTimeout(() => {
        if (!closed && gen === sessionGen && rtc === pc && !rtcLive) rtcFailed(true)
      }, 3600)
      attachRtcStatsLoop(pc)
      return true
    } catch {
      if (rtc === pc) teardownRtc()
      return false
    }
  }

  async function tryWebrtc(gen: number, sessionNonce: string): Promise<boolean> {
    if (typeof RTCPeerConnection === 'undefined') return false
    let pc: RTCPeerConnection
    try {
      pc = new RTCPeerConnection({ iceServers: RTC_ICE_SERVERS, bundlePolicy: 'max-bundle' })
    } catch {
      return false
    }
    rtc = pc
    try {
      pc.addTransceiver('video', { direction: 'recvonly' })
      let channel: RTCDataChannel | null = null
      try { channel = pc.createDataChannel('runfold-control') } catch { channel = null }
      if (channel) {
        channel.onopen = () => { if (rtc === pc) rtcChannel = channel }
        channel.onclose = () => { if (rtcChannel === channel) rtcChannel = null }
      }
      pc.ontrack = ev => {
        if (rtc !== pc) return
        // Minimize Chrome/Edge WebRTC video jitter buffer (default 100-250ms -> ~15ms)
        // for ultra-snappy interactive remote desktop feedback.
        const rx = ev.receiver as (RTCRtpReceiver & { playoutDelayHint?: number; jitterBufferTarget?: number }) | undefined
        if (rx) {
          try { if ('playoutDelayHint' in rx) rx.playoutDelayHint = 0.015 } catch { /* ignore */ }
          try { if ('jitterBufferTarget' in rx) rx.jitterBufferTarget = 15 } catch { /* ignore */ }
        }
        const stream = ev.streams[0] || new MediaStream([ev.track])
        rtcStream = stream
        if (targetVideo) {
          bindRtcStreamToVideo(targetVideo)
        } else {
          const video = document.createElement('video')
          video.muted = true
          video.autoplay = true
          video.playsInline = true
          video.srcObject = stream
          rtcVideo = video
          void video.play().catch(() => {})
        }
        rtcStartRender()
      }
      let disconnectTimer = 0
      pc.onconnectionstatechange = () => {
        if (closed || gen !== sessionGen || rtc !== pc) return
        window.clearTimeout(disconnectTimer)
        if (pc.connectionState === 'failed') {
          rtcFailed(false)
        } else if (pc.connectionState === 'disconnected') {
          disconnectTimer = window.setTimeout(() => {
            if (!closed && gen === sessionGen && rtc === pc && pc.connectionState === 'disconnected') rtcFailed(false)
          }, 2500)
        } else if (pc.connectionState === 'connected') {
          lastError = ''
        }
      }
      const offer = await pc.createOffer()
      await pc.setLocalDescription(offer)
      await waitForIceGathering(pc, 1800)
      if (closed || gen !== sessionGen) {
        if (rtc === pc) teardownRtc()
        return false
      }
      const sdp = pc.localDescription?.sdp || offer.sdp || ''
      if (!sdp) {
        if (rtc === pc) teardownRtc()
        return false
      }
      const res = await remoteFetch(
        '/api/remote/offer',
        JSON.stringify({ nonce: sessionNonce, sdp, servers: RTC_ICE_SERVERS }),
        'application/json',
        9000,
      )
      const answer = await res.json()
      if (!answer?.sdp) throw new Error('empty answer')
      if (typeof answer.control === 'boolean') controlAllowed = answer.control
      await pc.setRemoteDescription({ type: 'answer', sdp: answer.sdp })
      if (closed || gen !== sessionGen) {
        if (rtc === pc) teardownRtc()
        return false
      }
      lastStatus = 'connecting'
      emitTelemetry()
      rtcWatchTimer = window.setTimeout(() => {
        if (!closed && gen === sessionGen && rtc === pc && !rtcLive) rtcFailed(false)
      }, 4500)
      attachRtcStatsLoop(pc)
      return true
    } catch {
      if (rtc === pc) teardownRtc()
      return false
    }
  }

  function fallbackToHttp() {
    if (closed || polling) return
    polling = true
    window.clearTimeout(wsTimeout)
    try { ws?.close() } catch { /* ignore */ }
    ws = undefined
    if (rtc) teardownRtc()
    heartbeatAck = latestAck
    emitTelemetry()
    void httpPullLoop()
  }

  function cleanupTransport() {
    window.clearInterval(aliveTimer)
    window.clearTimeout(httpTimer)
    window.clearTimeout(wsTimeout)
    window.clearTimeout(inputFlushTimer)
    inputFlushTimer = 0
    teardownRtc()
    queue = []
    if (ws) {
      ws.onopen = ws.onmessage = ws.onclose = ws.onerror = null
      try { ws.close() } catch { /* ignore */ }
      ws = undefined
    }
    if (nonce && hmacKey) {
      const n = nonce
      const k = hmacKey
      void hmacSign(k, n, 'close').then(proof =>
        fetch(peerHttpUrl('/api/remote/close'), {
          method: 'POST',
          headers: peerHeaders(),
          body: JSON.stringify({ nonce: n, proof }),
          keepalive: true,
        }),
      ).catch(() => {})
    }
    nonce = ''
  }

  function handleFatal(message: string, retryLater: boolean) {
    cleanupTransport()
    lastStatus = 'offline'
    lastError = message
    fps = 0
    bytesPerSec = 0
    emitTelemetry()
    if (retryLater && !closed && lod !== 'paused') {
      window.clearTimeout(reconnectTimer)
      reconnectTimer = window.setTimeout(() => {
        if (!closed && lod !== 'paused') void startSession()
      }, 4500)
    }
  }

  async function startSession() {
    if (closed || !creds.device_key || !creds.binding) {
      lastStatus = 'offline'
      lastError = '尚未完成持久密钥配对'
      emitTelemetry()
      return
    }
    const gen = ++sessionGen
    window.clearTimeout(reconnectTimer)
    cleanupTransport()
    abortCtrl.abort()
    abortCtrl = new AbortController()
    polling = false
    pollSlow = 0
    pollIdx = 0
    sentSeq = 0
    recvFrame = 0
    lastImage = 0
    tick = 0
    inlineAck = false
    latestAck = undefined
    heartbeatAck = undefined
    lastStatus = 'connecting'
    lastError = ''
    emitTelemetry()

    try {
      hmacKey = await importHmac(creds.device_key)
      if (closed || gen !== sessionGen) return
      let chResp: Response
      try {
        chResp = await remoteFetch('/api/remote/challenge', JSON.stringify({ binding: creds.binding }))
      } catch (directErr: any) {
        if (closed || gen !== sessionGen) return
        if (!useProxy && !directErr?.status) {
          // Direct LAN/CORS blocked -> transparently switch to local backend proxy bridge!
          useProxy = true
          chResp = await remoteFetch('/api/remote/challenge', JSON.stringify({ binding: creds.binding }))
        } else {
          throw directErr
        }
      }
      if (closed || gen !== sessionGen) return
      const ch = await chResp.json()
      nonce = ch.nonce
      if (!nonce) throw new Error('目标设备未返回会话挑战')

      // Desktop PC hosts support native WebRTC H.264/VP8 + UDP motion/control DataChannels!
      // Use it automatically when operating a PC in focused/HD mode on LAN or with ICE servers.
      const isDesktopHost = creds.device_kind === 'desktop' && (ch as { webrtc?: boolean }).webrtc !== true
      const isLocal = isLanPeerUrl(creds.base_url)
      let desktopIceServers: RTCIceServer[] = []
      if (ch.servers && ch.servers_proof && ch.servers_proof === await hmacSign(hmacKey, nonce, 'servers', ch.servers)) {
        try { desktopIceServers = JSON.parse(ch.servers) } catch { desktopIceServers = [] }
      }
      rtcCanUpgrade = isDesktopHost && (isLocal || desktopIceServers.length > 0) && typeof RTCPeerConnection !== 'undefined'

      if (rtcCanUpgrade && !rtcFailedOnce && (focused || lod === 'clear' || lod === 'balanced')) {
        aliveTimer = window.setInterval(() => {
          if (!closed && gen === sessionGen && (tick || rtcLive)) sendAlive(true)
        }, 350)
        const rtcOk = await tryDesktopWebrtc(gen, nonce, hmacKey, desktopIceServers, isLocal)
        if (closed || gen !== sessionGen) return
        if (rtcOk) return
        window.clearInterval(aliveTimer)
        // Fresh nonce is required because /api/remote/offer may have consumed the challenge nonce
        const retryChResp = await remoteFetch('/api/remote/challenge', JSON.stringify({ binding: creds.binding }))
        if (closed || gen !== sessionGen) return
        const retryCh = await retryChResp.json()
        nonce = retryCh.nonce
        if (!nonce) throw new Error('目标设备未返回会话挑战')
      }

      const [vKey, iKey] = await Promise.all([
        deriveAes(hmacKey, nonce, 'frames', 'decrypt'),
        deriveAes(hmacKey, nonce, 'inputs', 'encrypt'),
      ])
      if (closed || gen !== sessionGen) return
      videoKey = vKey
      inputKey = iKey
      const startProof = await hmacSign(hmacKey, nonce, 'stream', '', '')
      const startPath = ch.stream_start ? '/api/remote/stream/start' : '/api/remote/stream'
      const stRes = await remoteFetch(startPath, JSON.stringify({ nonce, run_id: '', ticket: '', upgrade: false, resume: '', proof: startProof }))
      if (closed || gen !== sessionGen) return
      const stData = await stRes.json()
      if (stData.proof !== await hmacSign(hmacKey, nonce, 'stream-ready')) {
        throw new Error('目标设备身份校验失败')
      }

      aliveTimer = window.setInterval(() => {
        if (!closed && gen === sessionGen && (tick || rtcLive)) sendAlive(true)
      }, 1200)

      // Phone hosts advertise a peer-to-peer media channel; fall back to encrypted HTTP pulls.
      if ((ch as { webrtc?: boolean }).webrtc === true && typeof RTCPeerConnection !== 'undefined') {
        const rtcReady = await tryWebrtc(gen, nonce)
        if (closed || gen !== sessionGen) return
        if (rtcReady) return
        if (polling) return
      }

      // Mobile hosts only expose the HTTP frame pull path; skip a doomed WS handshake.
      if ((ch as { ws?: boolean }).ws === false) {
        polling = true
        emitTelemetry()
        void httpPullLoop()
        return
      }

      // Open full-duplex encrypted binary WebSocket with automatic HTTP fallback
      const sockProof = await hmacSign(hmacKey, nonce, 'socket')
      if (closed || gen !== sessionGen) return
      let decodeChain = Promise.resolve()
      const socket = new WebSocket(peerWsUrl())
      socket.binaryType = 'arraybuffer'
      ws = socket
      socket.onopen = () => {
        if (closed || gen !== sessionGen) {
          try { socket.close() } catch { /* ignore */ }
          return
        }
        socket.send(JSON.stringify({ nonce, proof: sockProof }))
      }
      socket.onmessage = ev => {
        if (closed || gen !== sessionGen || polling) return
        window.clearTimeout(wsTimeout)
        wsTimeout = window.setTimeout(fallbackToHttp, 3200)
        decodeChain = decodeChain
          .then(() => handlePacket(ev.data, true))
          .catch(() => { if (!closed && gen === sessionGen) fallbackToHttp() })
      }
      socket.onclose = () => {
        if (!closed && gen === sessionGen && !polling && ws === socket) fallbackToHttp()
      }
      socket.onerror = () => {
        if (!closed && gen === sessionGen && !polling && ws === socket) fallbackToHttp()
      }
      wsTimeout = window.setTimeout(() => {
        if (!closed && gen === sessionGen) fallbackToHttp()
      }, 2600)
    } catch (e: any) {
      if (!closed && gen === sessionGen) handleFatal(e?.message || '连接目标设备失败', true)
    }
  }

  if (lod !== 'paused') {
    void startSession()
  } else {
    emitTelemetry()
  }

  function signedActions() {
    if (!hmacKey || !nonce) throw new Error('尚未连接')
    const key = hmacKey
    const n = nonce
    return createSignedRemoteActions(
      n,
      (...parts) => hmacSign(key, n, ...parts),
      async (subpath, body) => (await remoteFetch(`/api/remote/${subpath}`, JSON.stringify(body))).json(),
    )
  }

  return {
    setLod(nextTier) {
      if (lod === nextTier || closed) return
      const wasPaused = lod === 'paused'
      lod = nextTier
      pollSlow = 0
      if (nextTier === 'paused') {
        lastStatus = 'paused'
        fps = 0
        bytesPerSec = 0
        if (tick || rtcLive) sendAlive(false)
        emitTelemetry()
        return
      }
      if (!nonce || lastStatus === 'offline' || lastStatus === 'error') {
        void startSession()
        return
      }
      if (wasPaused && polling) {
        window.clearTimeout(httpTimer)
        void httpPullLoop()
      }
      if (tick || rtcLive) sendAlive(true)
      emitTelemetry()
    },

    setFocused(nextFocused) {
      if (focused === nextFocused || closed) return
      focused = nextFocused
      // Automatically upgrade an active WS overview stream to native WebRTC H.264/VP8
      // when entering full-screen focused PC control!
      if (focused && rtcCanUpgrade && !rtcFailedOnce && !rtc && nonce && lod !== 'paused') {
        void startSession()
      }
    },

    sendInput(op, payload = {}) {
      if (closed || !tick || !controlAllowed) return false
      if (op === 'down' || op === 'middle') gesture++
      return enqueue({
        op,
        seq: ++seq,
        gesture,
        tick,
        ...payload,
      })
    },

    sendCursor(x, y, clicking = false) {
      if (closed || !tick) return false
      return enqueue({
        op: 'cursor',
        seq: ++seq,
        gesture,
        tick,
        x: Math.max(0, Math.min(1, x)),
        y: Math.max(0, Math.min(1, y)),
        clicking,
      })
    },

    claimControl(lock?: boolean) {
      if (closed || !tick || !controlAllowed) return false
      return enqueue({
        op: 'control_claim',
        seq: ++seq,
        gesture,
        tick,
        ...(lock !== undefined ? { lock } : {}),
      })
    },

    releaseControl() {
      if (closed || !tick) return false
      return enqueue({
        op: 'control_release',
        seq: ++seq,
        gesture,
        tick,
      })
    },

    setControlLock(locked: boolean) {
      if (closed || !tick || !controlAllowed) return false
      return enqueue({
        op: 'control_lock',
        seq: ++seq,
        gesture,
        tick,
        locked,
      })
    },

    switchMonitor(index) {
      return signedActions().switchMonitor(index)
    },

    listWindows() {
      return signedActions().listWindows()
    },

    focusWindow(hwnd, showDesktop = false) {
      return signedActions().focusWindow(hwnd, showDesktop)
    },

    pushClipboard(text, paste = false) {
      return signedActions().pushClipboard(text, ++seq, paste)
    },

    attachCanvas(canvas) {
      targetCanvas = canvas
      targetCtx = canvas ? canvas.getContext('2d', { alpha: false }) : null
      paintToTarget()
    },

    attachVideo(video) {
      if (targetVideo && targetVideo !== video && targetVideo.srcObject === rtcStream) {
        try { targetVideo.pause() } catch { /* ignore */ }
        targetVideo.srcObject = null
      }
      targetVideo = video
      if (video && rtcStream) {
        bindRtcStreamToVideo(video)
      } else if (!video && rtcStream && !rtcVideo) {
        const offscreen = document.createElement('video')
        offscreen.muted = true
        offscreen.autoplay = true
        offscreen.playsInline = true
        offscreen.srcObject = rtcStream
        rtcVideo = offscreen
        void offscreen.play().catch(() => {})
      }
    },

    close() {
      closed = true
      window.clearTimeout(reconnectTimer)
      abortCtrl.abort()
      cleanupTransport()
      targetCanvas = null
      targetCtx = null
      targetVideo = null
      backingCanvas = null
      backingCtx = null
    },
  }
}
