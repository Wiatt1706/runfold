import { encryptInputBatch } from '../remoteTransport'

export interface InputTransportSink {
  sendRtcMotion: (payloadJson: string) => boolean
  sendRtcControl: (payloadJson: string) => boolean
  isPolling: () => boolean
  isWsConnecting?: () => boolean
  sendWsPacket: (packet: Blob) => boolean
  sendHttpPacket: (nonce: string, packet: Blob) => Promise<void>
  getLatestAck: () => Record<string, unknown> | undefined
  onAuthFatal: (message: string) => void
  onTransportError: () => void
}

const COALESCE_OPS = new Set(['hover', 'move', 'alive', 'cursor', 'hold'])
const DISCRETE_OPS = new Set(['down', 'up', 'middle', 'key', 'chord'])
const MOTION_OPS = new Set(['hover', 'move', 'cursor'])
const HTTP_COALESCE_OPS = new Set(['hover', 'move', 'scroll', 'cursor'])

/**
 * Decoupled Encrypted & Prioritized Remote Input Pipeline.
 * - Routes high-frequency pointer motion over unreliable WebRTC DataChannel (zero HoL blocking)
 * - Prioritizes discrete clicks/keys over trailing hover events
 * - Encrypts WS/HTTP batches with monotonic AES-GCM sequence counters
 */
export class EncryptedInputPipeline {
  private inputKey: CryptoKey | undefined
  private nonce = ''
  private sentSeq = 0
  private queue: Array<Record<string, unknown>> = []
  private sending = false
  private closed = false
  private httpFlushTimer = 0
  private readonly sink: InputTransportSink

  constructor(sink: InputTransportSink) {
    this.sink = sink
  }

  configure(nonce: string, inputKey: CryptoKey | undefined): void {
    this.nonce = nonce
    this.inputKey = inputKey
    this.sentSeq = 0
    this.clear()
  }

  clear(): void {
    window.clearTimeout(this.httpFlushTimer)
    this.httpFlushTimer = 0
    this.queue = []
  }

  close(): void {
    this.closed = true
    this.clear()
  }

  flushNow(): void {
    if (this.closed || !this.queue.length || this.sending) return
    window.clearTimeout(this.httpFlushTimer)
    this.httpFlushTimer = 0
    void this.flush()
  }

  enqueue(msg: Record<string, unknown>): boolean {
    if (this.closed || this.queue.length >= 96) return false
    const op = String(msg.op || '')

    // 1. Fast path: WebRTC DataChannels (unreliable motion channel avoids TCP/SCTP head-of-line lag)
    if (MOTION_OPS.has(op) && this.sink.sendRtcMotion(JSON.stringify(msg))) {
      return true
    }
    if (this.sink.sendRtcControl(JSON.stringify(msg))) {
      return true
    }

    // 2. Encrypted WS / HTTP batch path
    if (!this.inputKey) return false
    if (COALESCE_OPS.has(op) && this.queue[this.queue.length - 1]?.op === op) {
      this.queue.pop()
    }
    if (DISCRETE_OPS.has(op) && this.queue[this.queue.length - 1]?.op === 'hover') {
      this.queue.pop()
    }
    this.queue.push(msg)

    const polling = this.sink.isPolling()
    if (polling && HTTP_COALESCE_OPS.has(op)) {
      if (!this.httpFlushTimer) {
        this.httpFlushTimer = window.setTimeout(() => {
          this.httpFlushTimer = 0
          void this.flush()
        }, 22)
      }
      return true
    }
    if (polling) {
      window.clearTimeout(this.httpFlushTimer)
      this.httpFlushTimer = 0
    }
    queueMicrotask(() => { void this.flush() })
    return true
  }

  private async flush(): Promise<void> {
    if (this.sending || this.closed || !this.queue.length || !this.inputKey) return
    const polling = this.sink.isPolling()
    // Never race HTTP /api/remote/input against a still-connecting WebSocket on the shared AES-GCM seq counter.
    if (!polling && this.sink.isWsConnecting?.()) return
    this.sending = true
    const batch = this.queue
    this.queue = []

    const latestAck = this.sink.getLatestAck()
    if (polling && latestAck && batch[0].op !== 'alive') {
      batch.unshift({ op: 'alive', reuse: true, ...latestAck })
    }

    try {
      const packet = await encryptInputBatch(this.inputKey, ++this.sentSeq, batch)
      if (this.closed) return
      if (!polling && this.sink.sendWsPacket(packet)) {
        return
      }
      if (!this.sink.isPolling() && this.sink.isWsConnecting?.()) {
        return
      }
      await this.sink.sendHttpPacket(this.nonce, packet)
    } catch (e: any) {
      this.queue = []
      if (!this.closed) {
        if (e?.status === 403 || e?.status === 409) {
          this.sink.onAuthFatal(e.message || '远程会话已断开')
        } else {
          this.sink.onTransportError()
        }
      }
    } finally {
      this.sending = false
      if (this.queue.length && !this.closed) void this.flush()
    }
  }
}
