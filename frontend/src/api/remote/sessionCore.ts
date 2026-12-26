import type { RemoteCursorInfo, StreamLodTier } from '../../types'
import {
  buildPollAckFields,
  createSignedRemoteActions,
  deriveAesGcmKey,
  importHmacKey,
  signHmacParts,
} from '../remoteTransport'
import { FrameCompositor } from './frameCompositor'
import { createSessionFrameDecoder, type SessionFrameDecoder } from './frameDecoder'
import { supportsWebCodecsH264, WebCodecsH264Decoder } from './h264Decoder'
import { EncryptedInputPipeline } from './inputPipeline'
import { WebRtcTransport } from './webrtcTransport'

const LOD_ORDER: Array<'micro' | 'thumb' | 'preview' | 'economy' | 'balanced' | 'clear'> = [
  'micro', 'thumb', 'preview', 'economy', 'balanced', 'clear',
]

export interface RemoteSessionCredentials {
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
  codec?: 'h264' | 'jpeg'
  encoder?: string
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

/**
 * Unified, Decoupled Remote Session Core (React-free).
 * Composes:
 *  - Off-Main-Thread Web Worker AES-GCM + JPEG Frame Decoder
 *  - 1:1 Screen-Space Frame Compositor (tile/patch/video)
 *  - Dual-Channel WebRTC Transport (15ms jitter target, zero-copy <video>)
 *  - Prioritized Encrypted Input Pipeline (unreliable motion + reliable control)
 *  - Binary WebSocket with transparent HTTP-relay fallback & LOD hibernation
 */
export function openRemoteSession(options: {
  creds: RemoteSessionCredentials
  identity: { label: string; color: string; logo: string; device_kind: 'desktop' | 'mobile' }
  initialLod: StreamLodTier
  onTelemetry: (t: PeerStreamTelemetry) => void
  onFrameRendered?: (width: number, height: number) => void
}): PeerStreamHandle {
  const { creds, identity, onTelemetry, onFrameRendered } = options
  let lod: StreamLodTier = options.initialLod
  let focused = false
  let closed = false

  let ws: WebSocket | undefined
  let polling = false
  let useProxy = false
  let nonce = ''
  let hmacKey: CryptoKey | undefined
  let frameDecoder: SessionFrameDecoder | null = null

  let pollIdx = 0
  let recvFrame = 0
  let lastImage = 0
  let tick = 0
  let seq = 0
  let gesture = 0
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
  let rtcFailedOnce = false
  let rtcCanUpgrade = false
  let h264Enabled = false
  let h264NeedKey = false
  let activeCodec: 'h264' | 'jpeg' | undefined
  let activeEncoder = ''
  let h264Decoder: WebCodecsH264Decoder | null = null

  const compositor = new FrameCompositor()

  function peerHttpUrl(path: string): string {
    const cleanPath = path.startsWith('/') ? path : '/' + path
    if (useProxy) return `/api/peers/${encodeURIComponent(creds.id)}/proxy${cleanPath}`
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

  function effectiveProfile(): 'micro' | 'thumb' | 'preview' | 'economy' | 'balanced' | 'clear' {
    if (lod === 'paused') return 'micro'
    const base = Math.max(0, LOD_ORDER.indexOf(lod))
    const shift = pollSlow >= 3 && base > 0 ? 1 : 0
    return LOD_ORDER[Math.max(0, base - shift)]
  }

  function emitTelemetry(override?: Partial<PeerStreamTelemetry>) {
    onTelemetry({
      status: lastStatus,
      error: lastError || undefined,
      transport: webrtc.live ? 'webrtc' : polling ? 'http' : ws?.readyState === WebSocket.OPEN ? 'ws' : 'idle',
      codec: webrtc.live ? 'h264' : activeCodec,
      encoder: webrtc.live ? undefined : (activeEncoder || undefined),
      rttMs: webrtc.rttMs,
      profile: lod,
      width: compositor.width,
      height: compositor.height,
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

  function applySampleMeta(meta: Record<string, any>) {
    tick = meta.tick || tick
    controlAllowed = meta.control !== false
    keyboardAllowed = Boolean(meta.keyboard)
    shortcutsAllowed = Boolean(meta.shortcuts)
    clipboardAllowed = Boolean(meta.file_transfer)
    if (typeof meta.monitors === 'number') monitors = meta.monitors
    if (typeof meta.monitor === 'number') monitor = meta.monitor
    const prevBusy = localBusy
    localBusy = Boolean(meta.local_busy)
    if (Array.isArray(meta.remote_cursors)) remoteCursors = meta.remote_cursors
    let changed = prevBusy !== localBusy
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
        changed = true
      }
    }
    if (meta.unavailable) {
      lastStatus = 'paused'
      lastError = '目标桌面已锁定或暂不可用'
      changed = true
    }
    if (changed) emitTelemetry()
  }

  const webrtc = new WebRtcTransport({
    remoteFetch,
    compositor,
    isPaused: () => lod === 'paused' || lastStatus === 'paused',
    onSample: (sample) => {
      const firstTick = !tick
      applySampleMeta(sample)
      if (firstTick && tick) sendAlive(true)
    },
    onControlChannelOpen: () => {
      if (tick || webrtc.live || creds.device_kind === 'mobile') sendAlive(true)
    },
    onLive: (w, h) => {
      lastStatus = lod === 'paused' ? 'paused' : 'live'
      lastError = ''
      onFrameRendered?.(w, h)
      emitTelemetry()
    },
    onStats: (snap) => {
      totalBytes += snap.deltaBytes
      bytesPerSec = snap.bytesPerSec
      fps = snap.fps
      if (snap.fps > 0 || webrtc.live) {
        lastStatus = lod === 'paused' ? 'paused' : 'live'
        lastError = ''
      }
      emitTelemetry()
    },
    onFailed: (isDesktopHost) => {
      if (closed || polling) return
      rtcFailedOnce = true
      webrtc.teardown()
      lastStatus = 'connecting'
      lastError = ''
      if (isDesktopHost) void startSession()
      else fallbackToHttp()
    },
  })

  const inputPipeline = new EncryptedInputPipeline({
    sendRtcMotion: (json) => webrtc.sendMotion(json),
    sendRtcControl: (json) => webrtc.sendControl(json),
    isPolling: () => polling,
    isWsConnecting: () => !polling && ws?.readyState === WebSocket.CONNECTING,
    sendWsPacket: (packet) => {
      if (ws?.readyState === WebSocket.OPEN) {
        ws.send(packet)
        return true
      }
      return false
    },
    sendHttpPacket: async (n, packet) => {
      await remoteFetch('/api/remote/input', new Blob([n, packet]), 'application/octet-stream', 3500)
    },
    getLatestAck: () => latestAck,
    onAuthFatal: (msg) => handleFatal(msg, true),
    onTransportError: () => fallbackToHttp(),
  })

  function sendAlive(includeIdentity = false) {
    if (closed || (!tick && !webrtc.live && !(creds.device_kind === 'mobile' && webrtc.active))) return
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
      h264: !polling && h264Enabled,
      ...(h264NeedKey && !polling ? { keyframe: true } : {}),
      profile: prof,
      idle: prof === 'micro' || prof === 'thumb',
      paused: isPaused,
      local_pointer: true,
    }
    if (h264NeedKey && !polling) h264NeedKey = false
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
    inputPipeline.enqueue(msg)
  }

  async function handlePacket(raw: ArrayBuffer, fromSocket: boolean) {
    if (closed || !frameDecoder || (fromSocket && polling)) return
    if (!(raw instanceof ArrayBuffer) || raw.byteLength < 29) return
    const byteLen = raw.byteLength
    totalBytes += byteLen
    windowBytes += byteLen

    const decoded = await frameDecoder.decode(raw, recvFrame, lastImage)
    if (!decoded) return
    const { frameNo, meta, bitmap, h264Buf } = decoded

    try {
      if (closed || (fromSocket && polling) || frameNo <= recvFrame) return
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

      if (meta.codec === 'h264') {
        activeCodec = 'h264'
        if (meta.enc) activeEncoder = meta.enc
        if (h264Buf && h264Buf.byteLength && h264Decoder) {
          h264Decoder.decode(new Uint8Array(h264Buf), {
            avc: meta.avc,
            keyframe: meta.keyframe,
            w: meta.w,
            h: meta.h,
          })
          lastImage = meta.image || frameNo
        }
      } else {
        activeCodec = 'jpeg'
        activeEncoder = ''
        if (bitmap) {
          if (!compositor.apply(bitmap, meta, lastImage)) return
          lastImage = meta.image || frameNo
          onFrameRendered?.(compositor.width, compositor.height)
        }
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
      if (statusChanged || statsUpdated || (Array.isArray(meta.remote_cursors) && meta.remote_cursors.length > 0)) {
        emitTelemetry()
      }
      // Always refresh latestAck/heartbeatAck on EVERY received frame (including HTTP fallback!)
      // so HTTP polls & inputs carry a fresh server tick and delta-tile confirmation instead of going stale.
      if (inlineAck && tick) {
        const prof = effectiveProfile()
        const freshAck = {
          frame: recvFrame,
          tick,
          profile: prof,
          idle: prof === 'micro' || prof === 'thumb',
          paused: lod === 'paused',
          partial,
          atlas,
          local_pointer: true,
        }
        latestAck = freshAck
        if (polling) heartbeatAck = freshAck
      }
      if (!polling && lod !== 'paused') {
        sendAlive(false)
      }
    } finally {
      bitmap?.close()
    }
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
      const proof = await signHmacParts(hmacKey, nonce, 'poll', String(idx), ...fields)
      if (closed) return
      const wantMobileH264 = creds.device_kind === 'mobile' && h264Enabled
      const needMobileKey = wantMobileH264 && h264NeedKey
      if (needMobileKey) h264NeedKey = false
      const res = await remoteFetch(
        '/api/remote/frame',
        JSON.stringify({
          nonce,
          index: idx,
          proof,
          paused: false,
          profile: effectiveProfile(),
          ...(wantMobileH264 ? { h264: true, ...(needMobileKey ? { keyframe: true } : {}) } : {}),
          ...ack,
        }),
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

  function fallbackToHttp() {
    if (closed || polling) return
    polling = true
    window.clearTimeout(wsTimeout)
    try { ws?.close() } catch { /* ignore */ }
    ws = undefined
    if (webrtc.active) webrtc.teardown()
    heartbeatAck = latestAck
    emitTelemetry()
    inputPipeline.flushNow()
    void httpPullLoop()
  }

  function cleanupTransport() {
    window.clearInterval(aliveTimer)
    window.clearTimeout(httpTimer)
    window.clearTimeout(wsTimeout)
    webrtc.teardown()
    inputPipeline.clear()
    frameDecoder?.dispose()
    frameDecoder = null
    h264Decoder?.close()
    h264Decoder = null
    activeCodec = undefined
    activeEncoder = ''
    if (ws) {
      ws.onopen = ws.onmessage = ws.onclose = ws.onerror = null
      try { ws.close() } catch { /* ignore */ }
      ws = undefined
    }
    if (nonce && hmacKey) {
      const n = nonce
      const k = hmacKey
      void signHmacParts(k, n, 'close').then((proof) =>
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
    const isCurrent = () => !closed && gen === sessionGen
    window.clearTimeout(reconnectTimer)
    cleanupTransport()
    abortCtrl.abort()
    abortCtrl = new AbortController()
    polling = false
    pollSlow = 0
    pollIdx = 0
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
      hmacKey = await importHmacKey(creds.device_key)
      if (!isCurrent()) return
      let chResp: Response
      try {
        chResp = await remoteFetch('/api/remote/challenge', JSON.stringify({ binding: creds.binding }))
      } catch (directErr: any) {
        if (!isCurrent()) return
        if (!useProxy && !directErr?.status) {
          useProxy = true
          chResp = await remoteFetch('/api/remote/challenge', JSON.stringify({ binding: creds.binding }))
        } else {
          throw directErr
        }
      }
      if (!isCurrent()) return
      const ch = await chResp.json()
      nonce = ch.nonce
      if (!nonce) throw new Error('目标设备未返回会话挑战')

      const isDesktopHost = creds.device_kind === 'desktop' && (ch as { webrtc?: boolean }).webrtc !== true
      const isLocal = isLanPeerUrl(creds.base_url)
      let desktopIceServers: RTCIceServer[] = []
      if (ch.servers && ch.servers_proof && ch.servers_proof === await signHmacParts(hmacKey, nonce, 'servers', ch.servers)) {
        try { desktopIceServers = JSON.parse(ch.servers) } catch { desktopIceServers = [] }
      }
      rtcCanUpgrade = isDesktopHost && (isLocal || desktopIceServers.length > 0) && typeof RTCPeerConnection !== 'undefined'

      if (rtcCanUpgrade && !rtcFailedOnce && (focused || lod === 'clear' || lod === 'balanced')) {
        aliveTimer = window.setInterval(() => {
          if (isCurrent() && (tick || webrtc.live)) sendAlive(true)
        }, 350)
        const rtcOk = await webrtc.connectDesktop(nonce, hmacKey, desktopIceServers, isLocal, isCurrent)
        if (!isCurrent()) return
        if (rtcOk) {
          lastStatus = 'connecting'
          emitTelemetry()
          return
        }
        window.clearInterval(aliveTimer)
        const retryChResp = await remoteFetch('/api/remote/challenge', JSON.stringify({ binding: creds.binding }))
        if (!isCurrent()) return
        const retryCh = await retryChResp.json()
        nonce = retryCh.nonce
        if (!nonce) throw new Error('目标设备未返回会话挑战')
      }

      const [videoRawHex, vKey, iKey, webCodecsOk] = await Promise.all([
        signHmacParts(hmacKey, nonce, 'frames'),
        deriveAesGcmKey(hmacKey, nonce, 'frames', 'decrypt'),
        deriveAesGcmKey(hmacKey, nonce, 'inputs', 'encrypt'),
        supportsWebCodecsH264(),
      ])
      if (!isCurrent()) return
      h264Enabled = webCodecsOk && (creds.device_kind === 'desktop' || creds.device_kind === 'mobile')
      h264NeedKey = false
      if (h264Enabled) {
        h264Decoder = new WebCodecsH264Decoder({
          onFrame: (vf) => {
            if (!closed && compositor.drawVideoFrameObject(vf)) {
              onFrameRendered?.(compositor.width, compositor.height)
            }
          },
          onNeedKeyframe: () => {
            h264NeedKey = true
            if (!closed && tick) sendAlive(false)
          },
          onFallbackToJpeg: () => {
            h264Enabled = false
            activeCodec = 'jpeg'
            activeEncoder = ''
            if (!closed && tick) sendAlive(false)
          },
        })
      }
      frameDecoder = createSessionFrameDecoder(videoRawHex, vKey)
      inputPipeline.configure(nonce, iKey)

      const startProof = await signHmacParts(hmacKey, nonce, 'stream', '', '')
      const startPath = ch.stream_start ? '/api/remote/stream/start' : '/api/remote/stream'
      const stRes = await remoteFetch(startPath, JSON.stringify({ nonce, run_id: '', ticket: '', upgrade: false, resume: '', proof: startProof }))
      if (!isCurrent()) return
      const stData = await stRes.json()
      if (stData.proof !== await signHmacParts(hmacKey, nonce, 'stream-ready')) {
        throw new Error('目标设备身份校验失败')
      }

      aliveTimer = window.setInterval(() => {
        if (isCurrent() && (tick || webrtc.live)) sendAlive(true)
      }, 450)

      if ((ch as { webrtc?: boolean }).webrtc === true && typeof RTCPeerConnection !== 'undefined') {
        const rtcReady = await webrtc.connectMobileHost(nonce, isCurrent, (allowed) => { controlAllowed = allowed })
        if (!isCurrent()) return
        if (rtcReady) {
          lastStatus = 'connecting'
          emitTelemetry()
          return
        }
        if (polling) return
      }

      if ((ch as { ws?: boolean }).ws === false) {
        polling = true
        emitTelemetry()
        void httpPullLoop()
        return
      }

      const sockProof = await signHmacParts(hmacKey, nonce, 'socket')
      if (!isCurrent()) return
      let decodeChain = Promise.resolve()
      const socket = new WebSocket(peerWsUrl())
      socket.binaryType = 'arraybuffer'
      ws = socket
      socket.onopen = () => {
        if (!isCurrent()) {
          try { socket.close() } catch { /* ignore */ }
          return
        }
        socket.send(JSON.stringify({ nonce, proof: sockProof }))
        inputPipeline.flushNow()
      }
      socket.onmessage = (ev) => {
        if (!isCurrent() || polling) return
        window.clearTimeout(wsTimeout)
        if (lod !== 'paused') {
          wsTimeout = window.setTimeout(fallbackToHttp, 6000)
        }
        decodeChain = decodeChain
          .then(() => handlePacket(ev.data, true))
          .catch(() => { if (isCurrent()) fallbackToHttp() })
      }
      socket.onclose = () => {
        if (isCurrent() && !polling && ws === socket) fallbackToHttp()
      }
      socket.onerror = () => {
        if (isCurrent() && !polling && ws === socket) fallbackToHttp()
      }
      wsTimeout = window.setTimeout(() => {
        if (isCurrent()) fallbackToHttp()
      }, 6500)
    } catch (e: any) {
      if (isCurrent()) handleFatal(e?.message || '连接目标设备失败', true)
    }
  }

  if (lod !== 'paused') void startSession()
  else emitTelemetry()

  function signedActions() {
    if (!hmacKey || !nonce) throw new Error('尚未连接')
    const key = hmacKey
    const n = nonce
    return createSignedRemoteActions(
      n,
      (...parts) => signHmacParts(key, n, ...parts),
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
        window.clearTimeout(wsTimeout)
        if (tick || webrtc.live) sendAlive(false)
        emitTelemetry()
        return
      }
      if (!nonce || lastStatus === 'offline' || lastStatus === 'error') {
        void startSession()
        return
      }
      if (wasPaused && !polling && ws?.readyState === WebSocket.OPEN) {
        window.clearTimeout(wsTimeout)
        wsTimeout = window.setTimeout(fallbackToHttp, 6000)
      }
      if (wasPaused && polling) {
        window.clearTimeout(httpTimer)
        void httpPullLoop()
      }
      if (tick || webrtc.live) sendAlive(true)
      emitTelemetry()
    },

    setFocused(nextFocused) {
      if (focused === nextFocused || closed) return
      focused = nextFocused
      if (focused && rtcCanUpgrade && !rtcFailedOnce && !webrtc.active && nonce && lod !== 'paused') {
        void startSession()
      }
    },

    sendInput(op, payload = {}) {
      if (closed || (!tick && !webrtc.live) || !controlAllowed) return false
      if (op === 'down' || op === 'middle') gesture++
      return inputPipeline.enqueue({ op, seq: ++seq, gesture, tick, ...payload })
    },

    sendCursor(x, y, clicking = false) {
      if (closed || (!tick && !webrtc.live)) return false
      return inputPipeline.enqueue({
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
      return inputPipeline.enqueue({
        op: 'control_claim',
        seq: ++seq,
        gesture,
        tick,
        ...(lock !== undefined ? { lock } : {}),
      })
    },

    releaseControl() {
      if (closed || !tick) return false
      return inputPipeline.enqueue({ op: 'control_release', seq: ++seq, gesture, tick })
    },

    setControlLock(locked: boolean) {
      if (closed || !tick || !controlAllowed) return false
      return inputPipeline.enqueue({ op: 'control_lock', seq: ++seq, gesture, tick, locked })
    },

    switchMonitor(index) { return signedActions().switchMonitor(index) },
    listWindows() { return signedActions().listWindows() },
    focusWindow(hwnd, showDesktop = false) { return signedActions().focusWindow(hwnd, showDesktop) },
    pushClipboard(text, paste = false) { return signedActions().pushClipboard(text, ++seq, paste) },
    attachCanvas(canvas) { compositor.attachCanvas(canvas) },
    attachVideo(video) { webrtc.attachVideo(video) },

    close() {
      closed = true
      window.clearTimeout(reconnectTimer)
      abortCtrl.abort()
      cleanupTransport()
      inputPipeline.close()
      webrtc.close()
      compositor.reset()
    },
  }
}
