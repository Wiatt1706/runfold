import { req } from './client'
import { drawTiles, type DesktopSample } from './desktopStream'
import type { ShareStatus } from './remote'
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

const encoder = new TextEncoder()
const decoder = new TextDecoder()
const toHex = (data: Uint8Array) => Array.from(data, n => n.toString(16).padStart(2, '0')).join('')
const LOD_ORDER: Array<'micro' | 'thumb' | 'preview' | 'economy' | 'balanced' | 'clear'> = [
  'micro', 'thumb', 'preview', 'economy', 'balanced', 'clear',
]
const RTC_ICE_SERVERS: RTCIceServer[] = [
  { urls: 'stun:stun.l.google.com:19302' },
  { urls: 'stun:stun1.l.google.com:19302' },
  { urls: 'stun:stun.cloudflare.com:3478' },
]

async function importHmac(secret: string): Promise<CryptoKey> {
  return crypto.subtle.importKey('raw', encoder.encode(secret), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign'])
}

async function hmacSign(key: CryptoKey, ...parts: string[]): Promise<string> {
  const bytes = await crypto.subtle.sign('HMAC', key, encoder.encode(parts.join('\n')))
  return toHex(new Uint8Array(bytes))
}

async function deriveAes(hmacKey: CryptoKey, nonce: string, label: string, usage: KeyUsage): Promise<CryptoKey> {
  const hexDigest = await hmacSign(hmacKey, nonce, label)
  const raw = Uint8Array.from(hexDigest.match(/../g)!, s => parseInt(s, 16))
  return crypto.subtle.importKey('raw', raw, 'AES-GCM', false, [usage])
}

export interface PeerStreamTelemetry {
  status: 'connecting' | 'live' | 'paused' | 'offline' | 'error'
  error?: string
  transport: 'ws' | 'http' | 'idle'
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
}

export interface PeerStreamHandle {
  setLod: (tier: StreamLodTier) => void
  sendInput: (op: string, payload?: Record<string, unknown>) => boolean
  sendCursor: (x: number, y: number, clicking?: boolean) => boolean
  switchMonitor: (index: number) => Promise<{ ok: boolean; monitor: number; monitors: number }>
  listWindows: () => Promise<{ ok: boolean; windows: Array<{ hwnd: number; title: string; process: string; minimized: boolean; foreground: boolean }> }>
  focusWindow: (hwnd: number, showDesktop?: boolean) => Promise<{ ok: boolean }>
  pushClipboard: (text: string, paste?: boolean) => Promise<{ ok: boolean }>
  attachCanvas: (canvas: HTMLCanvasElement | null) => void
  close: () => void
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
  let closed = false
  let targetCanvas: HTMLCanvasElement | null = null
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
  let rtcVideo: HTMLVideoElement | null = null
  let rtcStream: MediaStream | null = null
  let rtcRaf = 0
  let rtcStatsTimer = 0
  let rtcWatchTimer = 0
  let rtcLive = false
  let rtcReported = false
  let rtcBytesPrev = 0
  let rtcDecodedPrev = 0

  function emitTelemetry(override?: Partial<PeerStreamTelemetry>) {
    onTelemetry({
      status: lastStatus,
      error: lastError || undefined,
      transport: polling ? 'http' : ws?.readyState === WebSocket.OPEN ? 'ws' : 'idle',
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
    }
    const ctx = targetCanvas.getContext('2d', { alpha: false })
    if (ctx) ctx.drawImage(backingCanvas, 0, 0)
  }

  async function handlePacket(raw: ArrayBuffer, fromSocket: boolean) {
    if (closed || !videoKey || (fromSocket && polling)) return
    if (!(raw instanceof ArrayBuffer) || raw.byteLength < 29) return
    totalBytes += raw.byteLength
    windowBytes += raw.byteLength
    const iv = new Uint8Array(raw, 0, 12)
    const frameNo = new DataView(raw).getUint32(8)
    if (frameNo <= recvFrame) return
    const plain = await crypto.subtle.decrypt({ name: 'AES-GCM', iv }, videoKey, new Uint8Array(raw, 12))
    const bytesView = new Uint8Array(plain)
    const split = bytesView.indexOf(10)
    if (split <= 0) return
    const meta: DesktopSample = JSON.parse(decoder.decode(bytesView.subarray(0, split)))
    const jpg = bytesView.subarray(split + 1)

    tick = meta.tick || tick
    controlAllowed = meta.control !== false
    keyboardAllowed = Boolean(meta.keyboard)
    shortcutsAllowed = Boolean(meta.shortcuts)
    clipboardAllowed = Boolean(meta.file_transfer)
    if (typeof meta.monitors === 'number') monitors = meta.monitors
    if (typeof meta.monitor === 'number') monitor = meta.monitor
    localBusy = Boolean(meta.local_busy)
    if (Array.isArray(meta.remote_cursors)) remoteCursors = meta.remote_cursors
    inlineAck = Boolean(meta.inline_ack)
    partial = Boolean(meta.partial)
    atlas = partial && Boolean(meta.atlas)

    if (meta.unavailable) {
      recvFrame = frameNo
      lastImage = 0
      lastStatus = 'paused'
      lastError = '目标桌面已锁定或暂不可用'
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
        } else if (meta.patch && backingCtx && width && height) {
          backingCtx.drawImage(bitmap, meta.patch[0], meta.patch[1])
        } else {
          width = bitmap.width
          height = bitmap.height
          ensureBacking(width, height)
          backingCtx?.drawImage(bitmap, 0, 0)
        }
        lastImage = meta.image || frameNo
        paintToTarget()
        onFrameRendered?.(width, height)
      }
      recvFrame = frameNo
      frameCounter++
      const now = performance.now()
      const dt = now - lastStatAt
      if (dt >= 1000) {
        fps = Math.round((frameCounter * 1000) / dt)
        bytesPerSec = Math.round((windowBytes * 1000) / dt)
        frameCounter = 0
        windowBytes = 0
        lastStatAt = now
      }
      lastError = ''
      lastStatus = lod === 'paused' ? 'paused' : 'live'
      emitTelemetry()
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
    const iv = new Uint8Array(12)
    new DataView(iv.buffer).setUint32(8, ++sentSeq)
    try {
      const cipher = await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, inputKey, encoder.encode(JSON.stringify(batch)))
      if (closed) return
      const packet = new Blob([iv, cipher])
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
    if (closed || !inputKey || queue.length >= 96) return false
    const op = String(msg.op || '')
    if (rtcChannel && rtcChannel.readyState === 'open') {
      try {
        rtcChannel.send(JSON.stringify(msg))
        return true
      } catch { /* Fall back to the encrypted queue. */ }
    }
    if (['hover', 'move', 'alive', 'cursor'].includes(op) && queue[queue.length - 1]?.op === op) {
      queue.pop()
    }
    queue.push(msg)
    if (polling && ['hover', 'move', 'scroll', 'cursor'].includes(op)) {
      if (!inputFlushTimer) {
        inputFlushTimer = window.setTimeout(() => {
          inputFlushTimer = 0
          void flushQueue()
        }, 55)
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
      const fields = ack ? [String(ack.frame), String(ack.tick), String(ack.profile), ack.idle ? '1' : '0'] : []
      if (ack?.partial) fields.push('partial')
      if (ack?.local_pointer) fields.push('local_pointer')
      if (ack?.atlas) fields.push('atlas')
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
    if (rtcChannel) {
      const channel = rtcChannel
      rtcChannel = null
      channel.onopen = channel.onclose = channel.onerror = channel.onmessage = null
      try { channel.close() } catch { /* ignore */ }
    }
    if (rtc) {
      const pc = rtc
      rtc = null
      pc.onconnectionstatechange = null
      pc.ontrack = null
      pc.onicecandidate = null
      try { pc.close() } catch { /* ignore */ }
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
  }

  function waitIce(pc: RTCPeerConnection, timeoutMs: number): Promise<void> {
    if (pc.iceGatheringState === 'complete') return Promise.resolve()
    return new Promise(resolve => {
      let done = false
      const finish = () => {
        if (done) return
        done = true
        pc.removeEventListener('icegatheringstatechange', onChange)
        window.clearTimeout(timer)
        resolve()
      }
      const onChange = () => { if (pc.iceGatheringState === 'complete') finish() }
      const timer = window.setTimeout(finish, timeoutMs)
      pc.addEventListener('icegatheringstatechange', onChange)
    })
  }

  function rtcStartRender() {
    if (rtcRaf) return
    const step = () => {
      if (closed) {
        rtcRaf = 0
        return
      }
      rtcRaf = requestAnimationFrame(step)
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
        }
        const ctx = canvas.getContext('2d', { alpha: false })
        if (ctx) ctx.drawImage(video, 0, 0, vw, vh)
      }
      tick = Math.round(performance.now())
      rtcLive = true
    }
    rtcRaf = requestAnimationFrame(step)
  }

  function rtcFailed() {
    if (closed || polling) return
    teardownRtc()
    lastStatus = 'connecting'
    lastError = ''
    fallbackToHttp()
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
        const stream = ev.streams[0] || new MediaStream([ev.track])
        rtcStream = stream
        const video = document.createElement('video')
        video.muted = true
        video.autoplay = true
        video.playsInline = true
        video.srcObject = stream
        rtcVideo = video
        void video.play().catch(() => {})
        rtcStartRender()
      }
      let disconnectTimer = 0
      pc.onconnectionstatechange = () => {
        if (closed || gen !== sessionGen || rtc !== pc) return
        window.clearTimeout(disconnectTimer)
        if (pc.connectionState === 'failed') {
          rtcFailed()
        } else if (pc.connectionState === 'disconnected') {
          disconnectTimer = window.setTimeout(() => {
            if (!closed && gen === sessionGen && rtc === pc && pc.connectionState === 'disconnected') rtcFailed()
          }, 2500)
        } else if (pc.connectionState === 'connected') {
          lastError = ''
        }
      }
      const offer = await pc.createOffer()
      await pc.setLocalDescription(offer)
      await waitIce(pc, 1800)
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
        if (!closed && gen === sessionGen && rtc === pc && !rtcLive) rtcFailed()
      }, 4500)
      let lastStatsAt = performance.now()
      rtcStatsTimer = window.setInterval(async () => {
        if (rtc !== pc || closed) return
        try {
          const stats = await pc.getStats()
          let decoded = 0
          let bytes = 0
          let fpsNow = -1
          let frameW = 0
          let frameH = 0
          stats.forEach((report: any) => {
            if (report?.type !== 'inbound-rtp') return
            if (report.kind !== 'video' && report.mediaType !== 'video') return
            decoded = Math.max(decoded, Number(report.framesDecoded) || 0)
            bytes += Number(report.bytesReceived) || 0
            if (typeof report.framesPerSecond === 'number') fpsNow = report.framesPerSecond
            if (report.frameWidth) frameW = report.frameWidth
            if (report.frameHeight) frameH = report.frameHeight
          })
          const now = performance.now()
          const dt = Math.max(1, now - lastStatsAt)
          lastStatsAt = now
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
      }, 1500)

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

    async switchMonitor(index) {
      if (!hmacKey || !nonce) throw new Error('尚未连接')
      const proof = await hmacSign(hmacKey, nonce, 'monitor', String(index))
      const res = await remoteFetch('/api/remote/monitor', JSON.stringify({ nonce, index, proof }))
      return res.json()
    },

    async listWindows() {
      if (!hmacKey || !nonce) throw new Error('尚未连接')
      const proof = await hmacSign(hmacKey, nonce, 'windows')
      const res = await remoteFetch('/api/remote/windows', JSON.stringify({ nonce, proof }))
      return res.json()
    },

    async focusWindow(hwnd, showDesktop = false) {
      if (!hmacKey || !nonce) throw new Error('尚未连接')
      const proof = await hmacSign(hmacKey, nonce, 'window-focus', String(hwnd), showDesktop ? '1' : '0')
      const res = await remoteFetch('/api/remote/windows/focus', JSON.stringify({ nonce, hwnd, show_desktop: showDesktop, proof }))
      return res.json()
    },

    async pushClipboard(text, paste = false) {
      if (!hmacKey || !nonce) throw new Error('尚未连接')
      const clipSeq = ++seq
      const digest = toHex(new Uint8Array(await crypto.subtle.digest('SHA-256', encoder.encode(text))))
      const proof = await hmacSign(hmacKey, nonce, 'clipboard-push', String(clipSeq), paste ? '1' : '0', digest)
      const res = await remoteFetch('/api/remote/clipboard/push', JSON.stringify({ nonce, text, seq: clipSeq, paste, proof }))
      return res.json()
    },

    attachCanvas(canvas) {
      targetCanvas = canvas
      paintToTarget()
    },

    close() {
      closed = true
      window.clearTimeout(reconnectTimer)
      abortCtrl.abort()
      cleanupTransport()
      targetCanvas = null
      backingCanvas = null
      backingCtx = null
    },
  }
}
