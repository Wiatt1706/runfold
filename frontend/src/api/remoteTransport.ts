const textEncoder = new TextEncoder()

export function bytesToHex(bytes: Uint8Array): string {
  return [...bytes].map(b => b.toString(16).padStart(2, '0')).join('')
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

export async function deriveAesGcmKey(
  hmacKey: CryptoKey,
  nonce: string,
  label: string,
  usage: KeyUsage,
): Promise<CryptoKey> {
  const hexDigest = await signHmacParts(hmacKey, nonce, label)
  const raw = Uint8Array.from(hexDigest.match(/../g)!, s => parseInt(s, 16))
  return crypto.subtle.importKey('raw', raw, 'AES-GCM', false, [usage])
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
