import type { DesktopSample } from './desktopStream'

const textEncoder = new TextEncoder()
const textDecoder = new TextDecoder()

export const TILE_SIZE = 128

export function bytesToHex(bytes: Uint8Array): string {
  return [...bytes].map(b => b.toString(16).padStart(2, '0')).join('')
}

export async function sha256Hex(data: Uint8Array | string): Promise<string> {
  const bytes = typeof data === 'string' ? textEncoder.encode(data) : data
  const copy = new Uint8Array(bytes.byteLength)
  copy.set(bytes)
  return bytesToHex(new Uint8Array(await crypto.subtle.digest('SHA-256', copy.buffer)))
}

export function importHmacKey(secret: string): Promise<CryptoKey> {
  return crypto.subtle.importKey(
    'raw',
    textEncoder.encode(secret),
    { name: 'HMAC', hash: 'SHA-256' },
    false,
    ['sign'],
  )
}

export async function signHmacParts(key: CryptoKey, ...parts: string[]): Promise<string> {
  const bytes = await crypto.subtle.sign('HMAC', key, textEncoder.encode(parts.join('\n')))
  return bytesToHex(new Uint8Array(bytes))
}

export async function deriveAesGcmKeyFromSign(
  sign: (...parts: string[]) => Promise<string>,
  label: string,
  usage: KeyUsage,
): Promise<CryptoKey> {
  const hexDigest = await sign(label)
  const raw = Uint8Array.from(hexDigest.match(/../g)!, s => parseInt(s, 16))
  return crypto.subtle.importKey('raw', raw, 'AES-GCM', false, [usage])
}

export function deriveAesGcmKey(
  hmacKey: CryptoKey,
  nonce: string,
  label: string,
  usage: KeyUsage,
): Promise<CryptoKey> {
  return deriveAesGcmKeyFromSign((...parts) => signHmacParts(hmacKey, nonce, ...parts), label, usage)
}

export function validTiles(image: ImageBitmap, indices: number[], width: number, height: number): boolean {
  const count = Math.ceil(width / TILE_SIZE) * Math.ceil(height / TILE_SIZE)
  return (
    Array.isArray(indices) &&
    indices.length > 0 &&
    indices.length <= count &&
    image.width === Math.min(8, indices.length) * TILE_SIZE &&
    image.height === Math.ceil(indices.length / 8) * TILE_SIZE &&
    indices.every((i, n) => Number.isInteger(i) && i >= 0 && i < count && (!n || i > indices[n - 1]))
  )
}

export function drawTiles(ctx: CanvasRenderingContext2D, image: ImageBitmap, indices: number[]): void {
  const columns = Math.ceil(ctx.canvas.width / TILE_SIZE)
  indices.forEach((index, n) => {
    ctx.drawImage(
      image,
      (n % 8) * TILE_SIZE,
      Math.floor(n / 8) * TILE_SIZE,
      TILE_SIZE,
      TILE_SIZE,
      (index % columns) * TILE_SIZE,
      Math.floor(index / columns) * TILE_SIZE,
      TILE_SIZE,
      TILE_SIZE,
    )
  })
}

export async function decodeEncryptedFramePacket(
  raw: ArrayBuffer,
  videoKey: CryptoKey,
  lastReceivedFrame: number,
): Promise<{ frameNo: number; meta: DesktopSample; jpegBytes: Uint8Array<ArrayBuffer> } | null> {
  if (!(raw instanceof ArrayBuffer) || raw.byteLength < 29) return null
  const iv = new Uint8Array(raw, 0, 12)
  const frameNo = new DataView(raw).getUint32(8)
  if (frameNo <= lastReceivedFrame) return null
  const plain = await crypto.subtle.decrypt({ name: 'AES-GCM', iv }, videoKey, new Uint8Array(raw, 12))
  const bytesView = new Uint8Array(plain)
  const split = bytesView.indexOf(10)
  if (split <= 0) return null
  const meta: DesktopSample = JSON.parse(textDecoder.decode(bytesView.subarray(0, split)))
  return { frameNo, meta, jpegBytes: bytesView.subarray(split + 1) as Uint8Array<ArrayBuffer> }
}

export async function encryptInputBatch(
  inputKey: CryptoKey,
  seq: number,
  batch: ReadonlyArray<Record<string, unknown>>,
): Promise<Blob> {
  const iv = new Uint8Array(12)
  new DataView(iv.buffer).setUint32(8, seq)
  const cipher = await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, inputKey, textEncoder.encode(JSON.stringify(batch)))
  return new Blob([iv, cipher])
}

export function buildPollAckFields(ack?: {
  frame: number
  tick: number
  profile: string
  idle: boolean
  partial?: boolean
  local_pointer?: boolean
  atlas?: boolean
}): string[] {
  if (!ack) return []
  const fields = [String(ack.frame), String(ack.tick), String(ack.profile), ack.idle ? '1' : '0']
  if (ack.partial) fields.push('partial')
  if (ack.local_pointer) fields.push('local_pointer')
  if (ack.atlas) fields.push('atlas')
  return fields
}

export function createSignedRemoteActions(
  nonce: string,
  proof: (...parts: string[]) => Promise<string>,
  postJson: <T>(subpath: string, body: Record<string, unknown>) => Promise<T>,
) {
  return {
    async switchMonitor(index: number) {
      return postJson<{ ok: boolean; monitor: number; monitors: number }>('monitor', {
        nonce,
        index,
        proof: await proof('monitor', String(index)),
      })
    },
    async listWindows() {
      return postJson<{
        ok: boolean
        windows: Array<{ hwnd: number; title: string; process: string; minimized: boolean; foreground: boolean }>
      }>('windows', {
        nonce,
        proof: await proof('windows'),
      })
    },
    async focusWindow(hwnd: number, showDesktop = false) {
      return postJson<{ ok: boolean }>('windows/focus', {
        nonce,
        hwnd,
        show_desktop: showDesktop,
        proof: await proof('window-focus', String(hwnd), showDesktop ? '1' : '0'),
      })
    },
    async pushClipboard(text: string, seq: number, paste = false) {
      const digest = await sha256Hex(text)
      return postJson<{ ok: boolean; version?: number; pasted?: boolean }>('clipboard/push', {
        nonce,
        text,
        seq,
        paste,
        proof: await proof('clipboard-push', String(seq), paste ? '1' : '0', digest),
      })
    },
  }
}

export const DEFAULT_STUN_SERVERS: RTCIceServer[] = [
  { urls: 'stun:stun.l.google.com:19302' },
  { urls: 'stun:stun1.l.google.com:19302' },
  { urls: 'stun:stun.cloudflare.com:3478' },
]

export function waitForIceGathering(pc: RTCPeerConnection, timeoutMs: number): Promise<void> {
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

export function safeClosePeerConnection(pc: RTCPeerConnection | null | undefined): void {
  if (!pc) return
  pc.onconnectionstatechange = null
  pc.ontrack = null
  pc.onicecandidate = null
  try { pc.close() } catch { /* ignore */ }
}

export function safeCloseDataChannel(channel: RTCDataChannel | null | undefined): void {
  if (!channel) return
  channel.onopen = null
  channel.onclose = null
  channel.onerror = null
  channel.onmessage = null
  try { channel.close() } catch { /* ignore */ }
}
