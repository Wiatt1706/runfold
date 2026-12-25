import { useCallback, useEffect, useRef, useState } from 'react'
import type { RemoteCursorInfo } from '../../types'
import { isCapacitorNative } from '../../runtime'
import { t } from '../../locale'
import { connectHostRelay, relayEndpoint, type HostRelayState } from './mobileHostRelay'

const STORAGE_KEY = 'runfold_mobile_host_identity_v1'
const TRUSTED_KEY = 'runfold_mobile_host_trusted_v1'

interface NativeCaptureResult {
  jpeg?: string
  h264?: string
  codec?: string
  keyframe?: boolean
  avc?: string
  w?: number
  h?: number
  width?: number
  height?: number
  enc?: string
  unchanged?: boolean
}

interface NativeScreenShare {
  start: (opts?: { control?: boolean }) => Promise<void>
  stop: () => Promise<void>
  status: () => Promise<{ sharing?: boolean; accessibility?: boolean; control?: boolean }>
  capture: (opts: { edge: number; quality: number; session?: string; force?: boolean; codec?: string; bitrate?: number }) => Promise<NativeCaptureResult>
  session?: (opts: Record<string, any>) => Promise<any>
  settings?: () => Promise<void>
}

function nativeScreenShare(): NativeScreenShare | null {
  if (!isCapacitorNative()) return null
  const plugin = (window as any).Capacitor?.Plugins?.ScreenShare
  if (!plugin || typeof plugin.start !== 'function' || typeof plugin.capture !== 'function') return null
  return plugin as NativeScreenShare
}

export interface MobileIdentity {
  deviceId: string
  connectCode: string
  deviceName: string
  pin: string
  logo: string
  color: string
  relayUrl: string
  relaySecret: string
}

export interface MobileTrustedPeer {
  binding: string
  key: string
  label: string
  device_kind: 'desktop' | 'mobile' | 'web'
  logo: string
  color: string
  control: boolean
  trust_mode: 'permanent' | 'session' | 'timed'
  paired_at: number
}

export interface MobilePendingPair {
  pending_id: string
  binding: string
  verify_code: string
  label: string
  device_kind: 'desktop' | 'mobile' | 'web'
  logo: string
  color: string
  want_permanent: boolean
  status: 'pending' | 'approved' | 'rejected'
  key: string
  created_at: number
}

const enc = new TextEncoder()
const dec = new TextDecoder()
const toHex = (arr: Uint8Array) => Array.from(arr, b => b.toString(16).padStart(2, '0')).join('')

function randomDigits(len: number): string {
  const buf = crypto.getRandomValues(new Uint32Array(len))
  let out = ''
  for (let i = 0; i < len; i++) {
    out += i === 0 ? String((buf[i] % 9) + 1) : String(buf[i] % 10)
  }
  return out
}

function randomHex(bytes: number): string {
  return toHex(crypto.getRandomValues(new Uint8Array(bytes)))
}

async function sha256Hex(str: string): Promise<string> {
  return toHex(new Uint8Array(await crypto.subtle.digest('SHA-256', enc.encode(str))))
}

async function hmacHex(secret: string, ...parts: string[]): Promise<string> {
  const key = await crypto.subtle.importKey('raw', enc.encode(secret), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign'])
  const sig = await crypto.subtle.sign('HMAC', key, enc.encode(parts.join('\n')))
  return toHex(new Uint8Array(sig))
}

async function deriveAesKey(secret: string, nonce: string, label: string, usage: KeyUsage): Promise<CryptoKey> {
  const digest = await hmacHex(secret, nonce, label)
  const raw = Uint8Array.from(digest.match(/../g)!, s => parseInt(s, 16))
  return crypto.subtle.importKey('raw', raw, 'AES-GCM', false, [usage])
}

export function loadMobileIdentity(): MobileIdentity {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (raw) {
      const parsed = JSON.parse(raw)
      if (parsed?.deviceId && parsed?.connectCode) return parsed
    }
  } catch { /* ignore */ }
  const ua = navigator.userAgent || ''
  const defaultName = /iPhone/i.test(ua) ? 'iPhone' : /iPad/i.test(ua) ? 'iPad' : /Android/i.test(ua) ? 'Android 手机' : '移动终端'
  const fresh: MobileIdentity = {
    deviceId: `mob_${randomHex(4)}`,
    connectCode: randomDigits(9),
    deviceName: defaultName,
    pin: randomDigits(6),
    logo: 'fold',
    color: '#059669',
    relayUrl: '',
    relaySecret: '',
  }
  try { localStorage.setItem(STORAGE_KEY, JSON.stringify(fresh)) } catch { /* ignore */ }
  return fresh
}

export function saveMobileIdentity(next: MobileIdentity) {
  try { localStorage.setItem(STORAGE_KEY, JSON.stringify(next)) } catch { /* ignore */ }
}

function loadTrustedPeers(): MobileTrustedPeer[] {
  try {
    const raw = localStorage.getItem(TRUSTED_KEY)
    if (!raw) return []
    const arr = JSON.parse(raw)
    if (!Array.isArray(arr)) return []
    return arr.filter((p: MobileTrustedPeer) => p && p.trust_mode !== 'session' && p.binding && p.key)
  } catch {
    return []
  }
}

function saveTrustedPeers(peers: MobileTrustedPeer[]) {
  try {
    localStorage.setItem(TRUSTED_KEY, JSON.stringify(peers.filter(p => p.trust_mode === 'permanent')))
  } catch { /* ignore */ }
}

/**
 * Bidirectional Mobile Host Engine:
 * Registers this phone on Cloud Relay as a connectable Runfold Host (`mob_xxxx` + 9-digit code),
 * accepts pairing & permanent trust approvals, streams encrypted AES-GCM screen frames,
 * executes remote pointer interactions, and renders incoming multiplayer colored cursors!
 */
export function useMobileHost() {
  const [identity, setIdentityState] = useState<MobileIdentity>(loadMobileIdentity)
  const [trusted, setTrusted] = useState<MobileTrustedPeer[]>(loadTrustedPeers)
  const [pendingPairs, setPendingPairs] = useState<MobilePendingPair[]>([])
  const [hosting, setHosting] = useState(false)
  const [relay, setRelay] = useState<HostRelayState>({ connected: false })
  const [activeSessions, setActiveSessions] = useState(0)
  const [remoteCursors, setRemoteCursors] = useState<RemoteCursorInfo[]>([])
  const [captureSource, setCaptureSource] = useState<'app' | 'screen'>('app')
  const [nativeAccessibility, setNativeAccessibility] = useState<boolean | null>(null)
  const screenShareRef = useRef<NativeScreenShare | null>(nativeScreenShare())
  const nativeCapture = Boolean(screenShareRef.current)
  const captureSourceRef = useRef<'app' | 'screen'>('app')
  const captureRequestRef = useRef(false)
  const browserCanCapture = typeof navigator !== 'undefined' && typeof navigator.mediaDevices?.getDisplayMedia === 'function'
  const screenCaptureAvailable = nativeCapture || browserCanCapture

  const identityRef = useRef(identity)
  identityRef.current = identity
  const trustedRef = useRef(trusted)
  trustedRef.current = trusted
  const pendingRef = useRef<Map<string, MobilePendingPair>>(new Map())
  const noncesRef = useRef<Map<string, number>>(new Map())
  const sessionsRef = useRef<Map<string, {
    nonce: string
    peer: MobileTrustedPeer
    videoKey: CryptoKey
    inputKey: CryptoKey
    sent: number
    lastImage: number
    lastCodec: 'h264' | 'jpeg'
    lastEnc: string
    profile: string
    paused: boolean
    closed: boolean
  }>>(new Map())
  const cursorsRef = useRef<Map<string, RemoteCursorInfo & { ts: number }>>(new Map())
  const mediaStreamRef = useRef<MediaStream | null>(null)
  const videoElRef = useRef<HTMLVideoElement | null>(null)

  const updateIdentity = useCallback((patch: Partial<MobileIdentity>) => {
    setIdentityState(prev => {
      const next = { ...prev, ...patch }
      saveMobileIdentity(next)
      return next
    })
  }, [])

  const syncPendingState = useCallback(() => {
    setPendingPairs(Array.from(pendingRef.current.values()).filter(p => p.status === 'pending'))
  }, [])

  const syncCursors = useCallback(() => {
    const now = performance.now()
    for (const [k, v] of cursorsRef.current.entries()) {
      if (now - v.ts > 4500) cursorsRef.current.delete(k)
    }
    setRemoteCursors(Array.from(cursorsRef.current.values()))
  }, [])

  const callNativeSession = useCallback((payload: Record<string, any>): Promise<any> => {
    const native = screenShareRef.current
    if (!native?.session) return Promise.resolve(null)
    return native.session(payload).catch(() => null)
  }, [])

  const syncNativeStatus = useCallback(async () => {
    const native = screenShareRef.current
    if (!native?.status) return
    try {
      const state = await native.status()
      const sharing = Boolean(state?.sharing)
      captureSourceRef.current = sharing ? 'screen' : 'app'
      setCaptureSource(sharing ? 'screen' : 'app')
      setNativeAccessibility(Boolean(state?.accessibility))
    } catch { /* The native service may be restarting. */ }
  }, [])

  const openAccessibilitySettings = useCallback(async () => {
    const native = screenShareRef.current
    if (!native?.settings) return
    try { await native.settings() } catch { /* ignore */ }
  }, [])

  const approvePending = useCallback((pendingId: string, approve: boolean, opts?: { control?: boolean; permanent?: boolean }) => {
    const req = pendingRef.current.get(pendingId)
    if (!req || req.status !== 'pending') return
    if (!approve) {
      req.status = 'rejected'
      syncPendingState()
      return
    }
    const key = randomHex(32)
    req.status = 'approved'
    req.key = key
    const peer: MobileTrustedPeer = {
      binding: req.binding,
      key,
      label: req.label,
      device_kind: req.device_kind,
      logo: req.logo,
      color: req.color,
      control: opts?.control ?? true,
      trust_mode: (opts?.permanent ?? req.want_permanent) ? 'permanent' : 'session',
      paired_at: Math.floor(Date.now() / 1000),
    }
    setTrusted(prev => {
      const next = [...prev.filter(p => p.binding !== peer.binding), peer]
      saveTrustedPeers(next)
      return next
    })
    syncPendingState()
  }, [syncPendingState])

  const revokeTrusted = useCallback((binding: string) => {
    setTrusted(prev => {
      const next = prev.filter(p => p.binding !== binding)
      saveTrustedPeers(next)
      return next
    })
    for (const [n, s] of sessionsRef.current.entries()) {
      if (s.peer.binding === binding) {
        s.closed = true
        sessionsRef.current.delete(n)
        void callNativeSession({ nonce: n, op: 'close' })
      }
    }
    setActiveSessions(sessionsRef.current.size)
  }, [callNativeSession])

  const startScreenCapture = useCallback(async () => {
    if (captureRequestRef.current) return false
    captureRequestRef.current = true
    try {
      const native = screenShareRef.current
      if (native) {
        const state = native.status ? await native.status().catch(() => null) : null
        if (!state?.sharing) await native.start({ control: true })
        captureSourceRef.current = 'screen'
        setCaptureSource('screen')
        return true
      }
      if (!navigator.mediaDevices?.getDisplayMedia) return false
      const stream = await navigator.mediaDevices.getDisplayMedia({ video: { frameRate: 30 }, audio: false })
      mediaStreamRef.current = stream
      const vid = document.createElement('video')
      vid.srcObject = stream
      vid.muted = true
      await vid.play()
      videoElRef.current = vid
      captureSourceRef.current = 'screen'
      setCaptureSource('screen')
      stream.getVideoTracks()[0]?.addEventListener('ended', () => {
        mediaStreamRef.current = null
        videoElRef.current = null
        captureSourceRef.current = 'app'
        setCaptureSource('app')
      })
      return true
    } catch {
      captureSourceRef.current = 'app'
      setCaptureSource('app')
      return false
    } finally {
      captureRequestRef.current = false
    }
  }, [])

  const stopScreenCapture = useCallback(async () => {
    const native = screenShareRef.current
    if (native?.stop) {
      try { await native.stop() } catch { /* Already stopped. */ }
    }
    mediaStreamRef.current?.getTracks().forEach(track => track.stop())
    mediaStreamRef.current = null
    videoElRef.current = null
    captureSourceRef.current = 'app'
    setCaptureSource('app')
  }, [])

  const renderMobileFrame = useCallback(async (
    maxEdge: number,
    quality: number,
    sessionId = '',
    force = false,
    wantH264 = false,
    bitrate = 1_800_000,
  ): Promise<{
    bytes: Uint8Array
    codec?: 'h264' | 'jpeg'
    keyframe?: boolean
    avc?: string
    w?: number
    h?: number
    enc?: string
    unchanged?: boolean
  }> => {
    const decodeB64 = (b64: string): Uint8Array => {
      const bin = atob(b64)
      const out = new Uint8Array(bin.length)
      for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i)
      return out
    }
    const native = screenShareRef.current
    if (native && captureSourceRef.current === 'screen') {
      try {
        const frame = await native.capture({
          edge: Math.round(maxEdge),
          quality: Math.round(quality * 100),
          session: sessionId,
          force,
          codec: wantH264 ? 'h264' : '',
          bitrate,
        })
        if (frame?.unchanged) {
          return { bytes: new Uint8Array(0), unchanged: true }
        }
        if (frame?.codec === 'h264' && frame.h264) {
          return {
            bytes: decodeB64(frame.h264),
            codec: 'h264',
            keyframe: Boolean(frame.keyframe),
            avc: frame.avc,
            w: frame.w || frame.width,
            h: frame.h || frame.height,
            enc: frame.enc || 'mc',
          }
        }
        if (frame?.jpeg) {
          return {
            bytes: decodeB64(frame.jpeg),
            codec: 'jpeg',
            w: frame.w || frame.width,
            h: frame.h || frame.height,
          }
        }
        return { bytes: new Uint8Array(0) }
      } catch {
        // The user may stop projection from the system notification.
        captureSourceRef.current = 'app'
        setCaptureSource('app')
      }
    }
    const canvas = document.createElement('canvas')
    const vid = videoElRef.current
    if (vid && vid.videoWidth > 0 && vid.videoHeight > 0) {
      const scale = Math.min(1, maxEdge / Math.max(vid.videoWidth, vid.videoHeight))
      canvas.width = Math.max(120, Math.round(vid.videoWidth * scale) & ~1)
      canvas.height = Math.max(180, Math.round(vid.videoHeight * scale) & ~1)
      const ctx = canvas.getContext('2d')
      ctx?.drawImage(vid, 0, 0, canvas.width, canvas.height)
    } else {
      // Synthesize a clean portrait live status frame of the phone UI when OS screen-share isn't active
      const w = Math.max(180, Math.round(Math.min(maxEdge, 360) * 0.56) & ~1)
      const h = Math.max(320, Math.round(w * 1.95) & ~1)
      canvas.width = w
      canvas.height = h
      const ctx = canvas.getContext('2d')
      if (ctx) {
        const id = identityRef.current
        ctx.fillStyle = '#f8fafc'
        ctx.fillRect(0, 0, w, h)
        ctx.fillStyle = id.color || '#059669'
        ctx.fillRect(0, 0, w, Math.round(h * 0.14))
        ctx.fillStyle = '#ffffff'
        ctx.font = `600 ${Math.max(11, Math.round(w * 0.075))}px system-ui, sans-serif`
        ctx.fillText(id.deviceName || 'Runfold Mobile', 12, Math.round(h * 0.085))
        ctx.fillStyle = '#0f172a'
        ctx.font = `600 ${Math.max(10, Math.round(w * 0.065))}px monospace`
        ctx.fillText(new Date().toLocaleTimeString(), 12, Math.round(h * 0.22))
        ctx.fillStyle = '#475569'
        ctx.font = `${Math.max(9, Math.round(w * 0.055))}px system-ui, sans-serif`
        ctx.fillText(`ID: ${id.connectCode}`, 12, Math.round(h * 0.29))
        ctx.fillText('Runfold Mobile Host · Live', 12, Math.round(h * 0.35))
        ctx.fillText(t('请在手机端开启屏幕共享', 'Enable screen sharing on phone'), 12, Math.round(h * 0.41))
        // Draw active remote cursor dots on fallback frame too
        for (const c of cursorsRef.current.values()) {
          ctx.beginPath()
          ctx.fillStyle = c.color || '#365ce5'
          ctx.arc(c.x * w, c.y * h, 5, 0, Math.PI * 2)
          ctx.fill()
        }
      }
    }
    const blob = await new Promise<Blob | null>(res => canvas.toBlob(res, 'image/jpeg', quality))
    if (!blob) return { bytes: new Uint8Array(0), codec: 'jpeg' }
    return { bytes: new Uint8Array(await blob.arrayBuffer()), codec: 'jpeg', w: canvas.width, h: canvas.height }
  }, [])

  const dispatchMobileInput = useCallback((op: string, data: Record<string, any>, sess: { peer: MobileTrustedPeer; nonce: string }) => {
    const x = typeof data.x === 'number' ? data.x : 0.5
    const y = typeof data.y === 'number' ? data.y : 0.5
    if (['hover', 'move', 'position', 'down', 'up', 'cursor'].includes(op)) {
      cursorsRef.current.set(sess.nonce, {
        id: sess.nonce.slice(0, 16),
        binding: sess.peer.binding,
        label: (data.identity?.label || sess.peer.label || '远程主机'),
        color: data.identity?.color || sess.peer.color || '#365ce5',
        logo: data.identity?.logo || sess.peer.logo || 'fold',
        device_kind: sess.peer.device_kind,
        x,
        y,
        clicking: op === 'down',
        ts: performance.now(),
      })
      syncCursors()
    }
    if (!sess.peer.control) return
    if (['down', 'move', 'up', 'scroll', 'key', 'chord'].includes(op)) {
      void callNativeSession({ nonce: sess.nonce, op: 'input', input: { ...data, op } })
    }
  }, [callNativeSession, syncCursors])

  const handleRelayedHttp = useCallback(async (msg: any): Promise<{ status: number; headers: Record<string, string>; body: Uint8Array }> => {
    const method = String(msg.method || 'GET').toUpperCase()
    const path = String(msg.path || '/')
    const headers: Record<string, string> = {}
    for (const [k, v] of Object.entries(msg.headers || {})) headers[k.toLowerCase()] = String(v)
    const rawBody = msg.body_b64 ? Uint8Array.from(atob(msg.body_b64), c => c.charCodeAt(0)) : new Uint8Array(0)
    const jsonRes = (status: number, data: unknown) => ({
      status,
      headers: { 'content-type': 'application/json' },
      body: enc.encode(JSON.stringify(data)),
    })
    const id = identityRef.current

    if (path === '/api/health') {
      return jsonRes(200, { status: 'ok', engine: 'Runfold-Mobile-Host', device_kind: 'mobile', device_id: id.deviceId })
    }

    if (path === '/api/remote/pair-request' && method === 'POST') {
      const body = JSON.parse(dec.decode(rawBody) || '{}')
      const rawClient = String(body.client || '')
      const binding = (await sha256Hex(rawClient || randomHex(16))).slice(0, 32)
      const label = String(body.label || '远程设备').slice(0, 40)
      const deviceKind = body.device_kind === 'desktop' ? 'desktop' : 'mobile'
      const logo = String(body.logo || 'fold').slice(0, 120)
      const color = /^#[0-9a-f]{6}$/i.test(body.color || '') ? body.color : '#365ce5'
      const wantPermanent = body.want_permanent !== false
      const hostMeta = {
        device_id: id.deviceId,
        device_name: id.deviceName,
        connect_code: id.connectCode,
        device_logo: id.logo,
        device_color: id.color,
        device_kind: 'mobile',
      }
      if (!body.pin && rawClient.length >= 32) {
        const existing = trustedRef.current.find(p => p.binding === binding && p.trust_mode === 'permanent' && p.key)
        if (existing) {
          const refreshed: MobileTrustedPeer = {
            ...existing,
            label: label || existing.label,
            device_kind: deviceKind,
            logo,
            color,
          }
          setTrusted(prev => {
            const next = [...prev.filter(p => p.binding !== binding), refreshed]
            saveTrustedPeers(next)
            return next
          })
          return jsonRes(200, {
            status: 'approved',
            binding,
            key: refreshed.key,
            pin: id.pin,
            trust_mode: refreshed.trust_mode,
            host: hostMeta,
          })
        }
      }
      if (body.pin) {
        if (String(body.pin).trim() !== id.pin) return jsonRes(403, { detail: '连接口令不正确，请核对手机验证码' })
        const key = randomHex(32)
        const peer: MobileTrustedPeer = {
          binding, key, label, device_kind: deviceKind, logo, color,
          control: true, trust_mode: wantPermanent ? 'permanent' : 'session',
          paired_at: Math.floor(Date.now() / 1000),
        }
        setTrusted(prev => {
          const next = [...prev.filter(p => p.binding !== binding), peer]
          saveTrustedPeers(next)
          return next
        })
        return jsonRes(200, { status: 'approved', binding, key, pin: id.pin, trust_mode: peer.trust_mode, host: hostMeta })
      }
      const pending_id = randomHex(12)
      const verify_code = randomDigits(4)
      pendingRef.current.set(pending_id, {
        pending_id, binding, verify_code, label, device_kind: deviceKind, logo, color,
        want_permanent: wantPermanent, status: 'pending', key: '', created_at: Math.floor(Date.now() / 1000),
      })
      syncPendingState()
      return jsonRes(200, { status: 'pending', pending_id, verify_code })
    }

    if (path.startsWith('/api/remote/pair-status/') && method === 'GET') {
      const pid = path.split('/').pop() || ''
      const p = pendingRef.current.get(pid)
      if (!p) return jsonRes(200, { status: 'expired' })
      if (p.status === 'approved') {
        pendingRef.current.delete(pid)
        return jsonRes(200, {
          status: 'approved',
          binding: p.binding,
          key: p.key,
          pin: id.pin,
          trust_mode: trustedRef.current.find(t => t.binding === p.binding)?.trust_mode || 'permanent',
          host: {
            device_id: id.deviceId,
            device_name: id.deviceName,
            connect_code: id.connectCode,
            device_logo: id.logo,
            device_color: id.color,
            device_kind: 'mobile',
          },
        })
      }
      if (p.status === 'rejected') {
        pendingRef.current.delete(pid)
        return jsonRes(200, { status: 'rejected' })
      }
      return jsonRes(200, { status: 'pending', verify_code: p.verify_code })
    }

    // Auth check for remaining /api/remote/* endpoints
    const reqPin = headers['x-autoforge-pin'] || ''
    const reqBinding = headers['x-runfold-binding'] || ''
    const hasValidBinding = Boolean(reqBinding && trustedRef.current.some(t => t.binding === reqBinding))
    if (reqPin !== id.pin && !hasValidBinding) {
      return jsonRes(403, { detail: '未授权访问' })
    }

    if (path === '/api/remote/challenge' && method === 'POST') {
      const nonce = randomHex(16)
      noncesRef.current.set(nonce, Date.now() + 45_000)
      const webrtc = Boolean(screenShareRef.current && captureSourceRef.current === 'screen')
      return jsonRes(200, { nonce, binding: reqBinding || trustedRef.current[0]?.binding || '', stream: true, stream_start: true, ice: false, resume: false, ws: false, webrtc })
    }

    if ((path === '/api/remote/stream' || path === '/api/remote/stream/start') && method === 'POST') {
      const body = JSON.parse(dec.decode(rawBody) || '{}')
      const nonce = String(body.nonce || '')
      const proof = String(body.proof || '')
      if (!nonce || (noncesRef.current.get(nonce) || 0) < Date.now()) return jsonRes(403, { detail: '挑战已过期' })
      noncesRef.current.delete(nonce)
      let matched: MobileTrustedPeer | undefined
      for (const peer of trustedRef.current) {
        if (await hmacHex(peer.key, nonce, 'stream', '', '') === proof) {
          matched = peer
          break
        }
      }
      if (!matched) return jsonRes(403, { detail: '设备密钥验证失败' })
      const [videoKey, inputKey] = await Promise.all([
        deriveAesKey(matched.key, nonce, 'frames', 'encrypt'),
        deriveAesKey(matched.key, nonce, 'inputs', 'decrypt'),
      ])
      const session = {
        nonce,
        peer: matched,
        videoKey,
        inputKey,
        sent: 0,
        lastImage: 0,
        lastCodec: 'jpeg' as const,
        lastEnc: '',
        profile: 'thumb',
        paused: false,
        closed: false,
      }
      sessionsRef.current.set(nonce, session)
      // Grants a native control slot keyed by the session nonce (used by touch input and WebRTC).
      await callNativeSession({ nonce, op: 'open', control: matched.control })
      setActiveSessions(sessionsRef.current.size)
      return jsonRes(200, { proof: await hmacHex(matched.key, nonce, 'stream-ready') })
    }

    if (path === '/api/remote/offer' && method === 'POST') {
      const body = JSON.parse(dec.decode(rawBody) || '{}')
      const nonce = String(body.nonce || '')
      const sdp = String(body.sdp || '')
      const sess = sessionsRef.current.get(nonce)
      if (!sess || sess.closed) return jsonRes(409, { detail: '会话已结束' })
      const native = screenShareRef.current
      if (!sdp || !native?.session) return jsonRes(503, { detail: '手机端不支持实时画面通道' })
      if (captureSourceRef.current !== 'screen') return jsonRes(409, { detail: '手机端尚未开启屏幕共享' })
      try {
        const reply = await native.session({
          nonce,
          op: 'answer',
          sdp,
          servers: Array.isArray(body.servers) ? body.servers : [],
        })
        if (!reply?.sdp) return jsonRes(503, { detail: '画面通道协商失败' })
        return jsonRes(200, { sdp: reply.sdp, control: sess.peer.control })
      } catch (e: any) {
        return jsonRes(503, { detail: e?.message || '画面通道协商失败' })
      }
    }

    if (path === '/api/remote/close' && method === 'POST') {
      const body = JSON.parse(dec.decode(rawBody) || '{}')
      const sess = sessionsRef.current.get(String(body.nonce || ''))
      if (sess) {
        sess.closed = true
        sessionsRef.current.delete(sess.nonce)
        cursorsRef.current.delete(sess.nonce)
        void callNativeSession({ nonce: sess.nonce, op: 'close' })
        setActiveSessions(sessionsRef.current.size)
        syncCursors()
      }
      return jsonRes(200, { ok: true })
    }

    if (path === '/api/remote/frame' && method === 'POST') {
      const body = JSON.parse(dec.decode(rawBody) || '{}')
      const sess = sessionsRef.current.get(String(body.nonce || ''))
      if (!sess || sess.closed) return jsonRes(409, { detail: '会话已结束' })
      sess.profile = body.profile || sess.profile
      sess.paused = Boolean(body.paused)
      const edges: Record<string, [number, number, number]> = {
        micro: [240, 0.5, 220_000],
        thumb: [380, 0.56, 520_000],
        preview: [560, 0.62, 1_100_000],
        economy: [720, 0.65, 1_800_000],
        balanced: [960, 0.7, 3_000_000],
        clear: [1280, 0.76, 4_500_000],
      }
      const [edge, q, bitrate] = edges[sess.profile] || edges.thumb
      const wantH264 = body.h264 === true && captureSourceRef.current === 'screen' && Boolean(screenShareRef.current)
      const forceKey = body.keyframe === true || sess.sent === 0
      const frame = sess.paused
        ? { bytes: new Uint8Array(0) }
        : await renderMobileFrame(edge, q, sess.nonce, forceKey, wantH264, bitrate)
      sess.sent += 1
      if (!frame.unchanged && frame.bytes.byteLength > 0) {
        sess.lastImage = sess.sent
        sess.lastCodec = frame.codec === 'h264' ? 'h264' : 'jpeg'
        sess.lastEnc = frame.enc || ''
      }
      const iv = new Uint8Array(12)
      new DataView(iv.buffer).setUint32(8, sess.sent)
      const meta: Record<string, any> = {
        tick: Math.round(performance.now()),
        control: sess.peer.control,
        keyboard: sess.peer.control,
        shortcuts: false,
        middle: false,
        file_transfer: false,
        trust_mode: sess.peer.trust_mode,
        paused: sess.paused,
        remote_cursors: Array.from(cursorsRef.current.values()).map(c => ({ ...c, self: c.id === sess.nonce.slice(0, 16) })),
        image: sess.lastImage || sess.sent,
        inline_ack: true,
        partial: false,
        atlas: false,
        profile: sess.profile,
      }
      if (frame.codec === 'h264' && frame.bytes.byteLength > 0) {
        meta.codec = 'h264'
        meta.keyframe = Boolean(frame.keyframe)
        if (frame.avc) meta.avc = frame.avc
        if (frame.w) meta.w = frame.w
        if (frame.h) meta.h = frame.h
        meta.enc = frame.enc || 'mc'
      } else if (frame.unchanged && sess.lastCodec === 'h264') {
        meta.codec = 'h264'
        if (sess.lastEnc) meta.enc = sess.lastEnc
      }
      const metaBytes = enc.encode(JSON.stringify(meta) + '\n')
      const plain = new Uint8Array(metaBytes.byteLength + frame.bytes.byteLength)
      plain.set(metaBytes, 0)
      plain.set(frame.bytes, metaBytes.byteLength)
      const cipher = new Uint8Array(await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, sess.videoKey, plain))
      const packet = new Uint8Array(12 + cipher.byteLength)
      packet.set(iv, 0)
      packet.set(cipher, 12)
      return { status: 200, headers: { 'content-type': 'application/octet-stream' }, body: packet }
    }

    if (path === '/api/remote/input' && method === 'POST') {
      const nonce = dec.decode(rawBody.subarray(0, 32))
      const sess = sessionsRef.current.get(nonce)
      if (!sess || sess.closed) return jsonRes(409, { detail: '会话已结束' })
      const iv = rawBody.subarray(32, 44)
      const plain = await crypto.subtle.decrypt({ name: 'AES-GCM', iv }, sess.inputKey, rawBody.subarray(44))
      const batch = JSON.parse(dec.decode(plain))
      if (Array.isArray(batch)) {
        for (const item of batch) {
          if (item?.op === 'alive') {
            if (item.profile) sess.profile = item.profile
            sess.paused = Boolean(item.paused)
          } else if (item?.op) {
            dispatchMobileInput(item.op, item, sess)
          }
        }
      }
      return jsonRes(200, { ok: true })
    }

    return jsonRes(404, { detail: 'Not found' })
  }, [callNativeSession, dispatchMobileInput, renderMobileFrame, syncCursors, syncPendingState])

  useEffect(() => {
    setRelay({ connected: false })
    if (!hosting) return
    return connectHostRelay(identity, handleRelayedHttp, setRelay)
  }, [hosting, identity, handleRelayedHttp])

  useEffect(() => {
    if (!hosting) {
      if (captureSourceRef.current === 'screen') void stopScreenCapture()
      return
    }
    if (nativeCapture && captureSourceRef.current !== 'screen') void startScreenCapture()
  }, [hosting, nativeCapture, startScreenCapture, stopScreenCapture])

  useEffect(() => {
    if (!hosting || !nativeCapture) return
    void syncNativeStatus()
    const timer = window.setInterval(() => { void syncNativeStatus() }, 2500)
    return () => window.clearInterval(timer)
  }, [hosting, nativeCapture, syncNativeStatus])

  const publicBase = relayEndpoint(identity.relayUrl).replace(/^ws/, 'http').replace(/\/ws\/device$/, '')
  const publicShareUrl = publicBase ? `${publicBase}/d/${identity.deviceId}` : ''

  return {
    identity,
    updateIdentity,
    trusted,
    pendingPairs,
    approvePending,
    revokeTrusted,
    hosting,
    setHosting,
    relayConnected: relay.connected,
    relayError: relay.error,
    registerNewDevice: relay.tokenMismatch ? () => updateIdentity({ deviceId: `mob_${randomHex(4)}` }) : undefined,
    activeSessions,
    remoteCursors,
    captureSource,
    nativeCapture,
    screenCaptureAvailable,
    nativeAccessibility,
    startScreenCapture,
    stopScreenCapture,
    openAccessibilitySettings,
    publicShareUrl,
  }
}
