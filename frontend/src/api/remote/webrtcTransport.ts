import {
  DEFAULT_STUN_SERVERS,
  safeCloseDataChannel,
  safeClosePeerConnection,
  signHmacParts,
} from '../remoteTransport'
import type { FrameCompositor } from './frameCompositor'

export interface WebRtcStatsSnapshot {
  width: number
  height: number
  fps: number
  bytesPerSec: number
  deltaBytes: number
  rttMs?: number
}

export interface WebRtcCallbacks {
  remoteFetch: (path: string, body: BodyInit, contentType?: string, timeoutMs?: number) => Promise<Response>
  compositor: FrameCompositor
  isPaused: () => boolean
  onSample: (sample: Record<string, any>) => void
  onControlChannelOpen: () => void
  onLive: (width: number, height: number) => void
  onStats: (snap: WebRtcStatsSnapshot) => void
  onFailed: (isDesktopHost: boolean) => void
}

function gatherPeerIceFast(pc: RTCPeerConnection, local: boolean, hasTurn: boolean, maxMs = 1400): Promise<void> {
  if (pc.iceGatheringState === 'complete') return Promise.resolve()
  return new Promise((resolve) => {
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
      if (local && hasHost) scheduleSettle(70)
      else if (hasSrflx && (!hasTurn || hasRelay)) scheduleSettle(100)
      else if (hasSrflx && hasTurn) scheduleSettle(240)
      else if (hasRelay) scheduleSettle(180)
    }
    const onState = () => { if (pc.iceGatheringState === 'complete') finish() }
    const hardTimer = window.setTimeout(finish, maxMs)
    pc.addEventListener('icegatheringstatechange', onState)
    pc.addEventListener('icecandidate', onCand)
  })
}

/**
 * Decoupled Low-Latency WebRTC Media & Dual-DataChannel Transport.
 * - Tunes jitter buffer down to ~15ms for snappy interactive desktop control
 * - Zero-copy GPU <video> path for focused stage; rAF canvas mirror for multi-device wall
 */
export class WebRtcTransport {
  private pc: RTCPeerConnection | null = null
  private controlChannel: RTCDataChannel | null = null
  private motionChannel: RTCDataChannel | null = null
  private offscreenVideo: HTMLVideoElement | null = null
  private targetVideo: HTMLVideoElement | null = null
  private stream: MediaStream | null = null
  private raf = 0
  private statsTimer = 0
  private watchTimer = 0
  private disconnectTimer = 0
  private bytesPrev = 0
  private decodedPrev = 0
  private reportedLive = false
  private closed = false

  live = false
  rttMs: number | undefined

  private readonly cb: WebRtcCallbacks

  constructor(cb: WebRtcCallbacks) {
    this.cb = cb
  }

  get active(): boolean {
    return Boolean(this.pc)
  }

  sendMotion(payloadJson: string): boolean {
    if (!this.motionChannel || this.motionChannel.readyState !== 'open') return false
    if (this.motionChannel.bufferedAmount > 8192) return false
    try {
      this.motionChannel.send(payloadJson)
      return true
    } catch {
      return false
    }
  }

  sendControl(payloadJson: string): boolean {
    if (!this.controlChannel || this.controlChannel.readyState !== 'open') return false
    try {
      this.controlChannel.send(payloadJson)
      return true
    } catch {
      return false
    }
  }

  attachVideo(video: HTMLVideoElement | null): void {
    if (this.targetVideo && this.targetVideo !== video && this.targetVideo.srcObject === this.stream) {
      try { this.targetVideo.pause() } catch { /* ignore */ }
      this.targetVideo.srcObject = null
    }
    this.targetVideo = video
    if (video && this.stream) {
      this.bindStreamToVideo(video)
    } else if (!video && this.stream && !this.offscreenVideo) {
      const el = document.createElement('video')
      el.muted = true
      el.autoplay = true
      el.playsInline = true
      el.srcObject = this.stream
      this.offscreenVideo = el
      void el.play().catch(() => {})
    }
  }

  private bindStreamToVideo(el: HTMLVideoElement | null): void {
    if (!el || !this.stream) return
    if (el.srcObject !== this.stream) {
      el.muted = true
      el.autoplay = true
      el.playsInline = true
      el.srcObject = this.stream
      const markReady = () => {
        if (this.closed || el.srcObject !== this.stream) return
        const vw = el.videoWidth || 0
        const vh = el.videoHeight || 0
        if (vw > 0 && vh > 0) {
          this.cb.compositor.width = vw
          this.cb.compositor.height = vh
          if (!this.live) {
            this.live = true
            window.clearTimeout(this.watchTimer)
            if (!this.reportedLive) {
              this.reportedLive = true
              this.cb.onLive(vw, vh)
            }
          }
        }
      }
      el.onloadeddata = markReady
      el.onplaying = markReady
      void el.play().catch(() => {})
    }
  }

  private startRenderLoop(): void {
    if (this.raf) return
    const step = () => {
      if (this.closed || !this.stream) {
        this.raf = 0
        return
      }
      this.raf = requestAnimationFrame(step)
      // Zero-copy GPU <video> rendering in FocusedRemoteStage
      if (this.targetVideo && this.targetVideo.srcObject === this.stream) {
        const vw = this.targetVideo.videoWidth || 0
        const vh = this.targetVideo.videoHeight || 0
        if (vw > 0 && vh > 0) {
          this.cb.compositor.width = vw
          this.cb.compositor.height = vh
          if (!this.live) {
            this.live = true
            window.clearTimeout(this.watchTimer)
            if (!this.reportedLive) {
              this.reportedLive = true
              this.cb.onLive(vw, vh)
            }
          }
        }
        return
      }
      if (this.offscreenVideo && this.cb.compositor.drawVideoFrame(this.offscreenVideo)) {
        if (!this.live) {
          this.live = true
          window.clearTimeout(this.watchTimer)
          if (!this.reportedLive) {
            this.reportedLive = true
            this.cb.onLive(this.cb.compositor.width, this.cb.compositor.height)
          }
        }
      }
    }
    this.raf = requestAnimationFrame(step)
  }

  private attachTrackHandler(pc: RTCPeerConnection): void {
    pc.ontrack = (ev) => {
      if (this.pc !== pc) return
      const rx = ev.receiver as (RTCRtpReceiver & { playoutDelayHint?: number; jitterBufferTarget?: number }) | undefined
      if (rx) {
        try { if ('playoutDelayHint' in rx) rx.playoutDelayHint = 0.015 } catch { /* ignore */ }
        try { if ('jitterBufferTarget' in rx) rx.jitterBufferTarget = 15 } catch { /* ignore */ }
      }
      const stream = ev.streams[0] || new MediaStream([ev.track])
      this.stream = stream
      if (this.targetVideo) {
        this.bindStreamToVideo(this.targetVideo)
      } else {
        const video = document.createElement('video')
        video.muted = true
        video.autoplay = true
        video.playsInline = true
        video.srcObject = stream
        this.offscreenVideo = video
        void video.play().catch(() => {})
      }
      this.startRenderLoop()
    }
  }

  private attachStatsLoop(pc: RTCPeerConnection): void {
    let lastAt = performance.now()
    this.statsTimer = window.setInterval(async () => {
      if (this.pc !== pc || this.closed) return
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
        const dt = Math.max(1, now - lastAt)
        lastAt = now
        if (pairRtt !== undefined) this.rttMs = pairRtt
        if (decoded > 0) {
          this.live = true
          window.clearTimeout(this.watchTimer)
          const w = frameW || this.cb.compositor.width
          const h = frameH || this.cb.compositor.height
          if (w && h) {
            this.cb.compositor.width = w
            this.cb.compositor.height = h
          }
          const deltaBytes = Math.max(0, bytes - this.bytesPrev)
          const bps = Math.round((deltaBytes * 1000) / dt)
          const fps = fpsNow >= 0 ? Math.round(fpsNow) : Math.round((Math.max(0, decoded - this.decodedPrev) * 1000) / dt)
          this.bytesPrev = bytes
          this.decodedPrev = decoded
          if (!this.reportedLive) {
            this.reportedLive = true
            this.cb.onLive(w, h)
          }
          this.cb.onStats({ width: w, height: h, fps, bytesPerSec: bps, deltaBytes, rttMs: this.rttMs })
        } else if (this.cb.isPaused()) {
          this.cb.onStats({
            width: this.cb.compositor.width,
            height: this.cb.compositor.height,
            fps: 0,
            bytesPerSec: 0,
            deltaBytes: 0,
            rttMs: this.rttMs,
          })
        }
      } catch { /* ignore */ }
    }, 1000)
  }

  async connectDesktop(
    sessionNonce: string,
    hmacKey: CryptoKey,
    iceServers: RTCIceServer[],
    isLocal: boolean,
    isCurrent: () => boolean,
  ): Promise<boolean> {
    if (typeof RTCPeerConnection === 'undefined') return false
    let pc: RTCPeerConnection
    try {
      pc = new RTCPeerConnection({ iceServers, bundlePolicy: 'max-bundle' })
    } catch {
      return false
    }
    this.pc = pc
    try {
      const control = pc.createDataChannel('control')
      const motion = pc.createDataChannel('motion', { ordered: false, maxRetransmits: 0 })
      pc.addTransceiver('video', { direction: 'recvonly' })

      control.onopen = () => {
        if (this.pc !== pc) return
        this.controlChannel = control
        this.cb.onControlChannelOpen()
      }
      control.onclose = () => { if (this.controlChannel === control) this.controlChannel = null }
      control.onmessage = (ev) => {
        if (this.closed || !isCurrent() || this.pc !== pc || typeof ev.data !== 'string') return
        try {
          this.cb.onSample(JSON.parse(ev.data))
        } catch { /* ignore */ }
      }
      motion.onopen = () => { if (this.pc === pc) this.motionChannel = motion }
      motion.onclose = () => { if (this.motionChannel === motion) this.motionChannel = null }

      this.attachTrackHandler(pc)
      pc.onconnectionstatechange = () => {
        if (this.closed || !isCurrent() || this.pc !== pc) return
        window.clearTimeout(this.disconnectTimer)
        if (pc.connectionState === 'failed') {
          this.cb.onFailed(true)
        } else if (pc.connectionState === 'disconnected') {
          this.disconnectTimer = window.setTimeout(() => {
            if (!this.closed && isCurrent() && this.pc === pc && pc.connectionState === 'disconnected') {
              this.cb.onFailed(true)
            }
          }, 2200)
        }
      }

      const offer = await pc.createOffer()
      await pc.setLocalDescription(offer)
      const hasTurn = iceServers.some((s) => Boolean(s.credential))
      await gatherPeerIceFast(pc, isLocal, hasTurn, 1400)
      if (this.closed || !isCurrent()) {
        if (this.pc === pc) this.teardown()
        return false
      }
      const sdp = pc.localDescription?.sdp || offer.sdp || ''
      if (!sdp || !sdp.includes('a=candidate:')) {
        if (this.pc === pc) this.teardown()
        return false
      }
      const offerProof = await signHmacParts(hmacKey, sessionNonce, 'offer', '', '', sdp)
      const res = await this.cb.remoteFetch(
        '/api/remote/offer',
        JSON.stringify({ nonce: sessionNonce, run_id: '', ticket: '', sdp, resume: '', proof: offerProof }),
        'application/json',
        8000,
      )
      const answer = await res.json()
      if (!answer?.sdp || answer.proof !== await signHmacParts(hmacKey, sessionNonce, 'answer', answer.sdp)) {
        throw new Error('WebRTC 应答校验失败')
      }
      await pc.setRemoteDescription({ type: 'answer', sdp: answer.sdp })
      if (this.closed || !isCurrent()) {
        if (this.pc === pc) this.teardown()
        return false
      }
      this.watchTimer = window.setTimeout(() => {
        if (!this.closed && isCurrent() && this.pc === pc && !this.live) this.cb.onFailed(true)
      }, 5000)
      this.attachStatsLoop(pc)
      return true
    } catch {
      if (this.pc === pc) this.teardown()
      return false
    }
  }

  async connectMobileHost(
    sessionNonce: string,
    isCurrent: () => boolean,
    onControlFlag?: (allowed: boolean) => void,
  ): Promise<boolean> {
    if (typeof RTCPeerConnection === 'undefined') return false
    let pc: RTCPeerConnection
    try {
      pc = new RTCPeerConnection({ iceServers: DEFAULT_STUN_SERVERS, bundlePolicy: 'max-bundle' })
    } catch {
      return false
    }
    this.pc = pc
    try {
      pc.addTransceiver('video', { direction: 'recvonly' })
      let channel: RTCDataChannel | null = null
      try { channel = pc.createDataChannel('runfold-control') } catch { channel = null }
      if (channel) {
        channel.onopen = () => {
          if (this.pc !== pc) return
          this.controlChannel = channel
          this.cb.onControlChannelOpen()
        }
        channel.onclose = () => { if (this.controlChannel === channel) this.controlChannel = null }
      }
      let motion: RTCDataChannel | null = null
      try { motion = pc.createDataChannel('runfold-motion', { ordered: false, maxRetransmits: 0 }) } catch { motion = null }
      if (motion) {
        motion.onopen = () => { if (this.pc === pc) this.motionChannel = motion }
        motion.onclose = () => { if (this.motionChannel === motion) this.motionChannel = null }
      }
      this.attachTrackHandler(pc)
      pc.onconnectionstatechange = () => {
        if (this.closed || !isCurrent() || this.pc !== pc) return
        window.clearTimeout(this.disconnectTimer)
        if (pc.connectionState === 'failed') {
          this.cb.onFailed(false)
        } else if (pc.connectionState === 'disconnected') {
          this.disconnectTimer = window.setTimeout(() => {
            if (!this.closed && isCurrent() && this.pc === pc && pc.connectionState === 'disconnected') {
              this.cb.onFailed(false)
            }
          }, 2500)
        }
      }
      const offer = await pc.createOffer()
      await pc.setLocalDescription(offer)
      await gatherPeerIceFast(pc, false, false, 1200)
      if (this.closed || !isCurrent()) {
        if (this.pc === pc) this.teardown()
        return false
      }
      const sdp = pc.localDescription?.sdp || offer.sdp || ''
      if (!sdp) {
        if (this.pc === pc) this.teardown()
        return false
      }
      const res = await this.cb.remoteFetch(
        '/api/remote/offer',
        JSON.stringify({ nonce: sessionNonce, sdp, servers: DEFAULT_STUN_SERVERS }),
        'application/json',
        9000,
      )
      const answer = await res.json()
      if (!answer?.sdp) throw new Error('empty answer')
      if (typeof answer.control === 'boolean') onControlFlag?.(answer.control)
      await pc.setRemoteDescription({ type: 'answer', sdp: answer.sdp })
      if (this.closed || !isCurrent()) {
        if (this.pc === pc) this.teardown()
        return false
      }
      this.watchTimer = window.setTimeout(() => {
        if (!this.closed && isCurrent() && this.pc === pc && !this.live) this.cb.onFailed(false)
      }, 4500)
      this.attachStatsLoop(pc)
      return true
    } catch {
      if (this.pc === pc) this.teardown()
      return false
    }
  }

  teardown(): void {
    window.clearTimeout(this.watchTimer)
    this.watchTimer = 0
    window.clearTimeout(this.disconnectTimer)
    this.disconnectTimer = 0
    if (this.statsTimer) {
      window.clearInterval(this.statsTimer)
      this.statsTimer = 0
    }
    if (this.raf) {
      window.cancelAnimationFrame(this.raf)
      this.raf = 0
    }
    safeCloseDataChannel(this.controlChannel)
    this.controlChannel = null
    safeCloseDataChannel(this.motionChannel)
    this.motionChannel = null
    safeClosePeerConnection(this.pc)
    this.pc = null
    if (this.targetVideo && this.targetVideo.srcObject === this.stream) {
      try { this.targetVideo.pause() } catch { /* ignore */ }
      this.targetVideo.srcObject = null
    }
    if (this.stream) {
      this.stream.getTracks().forEach((track) => { try { track.stop() } catch { /* ignore */ } })
      this.stream = null
    }
    if (this.offscreenVideo) {
      const v = this.offscreenVideo
      this.offscreenVideo = null
      try { v.pause() } catch { /* ignore */ }
      v.srcObject = null
    }
    this.live = false
    this.reportedLive = false
    this.bytesPrev = 0
    this.decodedPrev = 0
    this.rttMs = undefined
  }

  close(): void {
    this.closed = true
    this.teardown()
  }
}
