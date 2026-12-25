/// <reference lib="webworker" />
/**
 * Dedicated Off-Main-Thread Remote Frame Decoder Worker.
 * Runs AES-GCM-256 decryption, JSON metadata parsing, and JPEG ImageBitmap decoding
 * completely off the UI main thread, transferring GPU-ready ImageBitmaps zero-copy.
 */

const textDecoder = new TextDecoder()
const keyMap = new Map<string, CryptoKey>()

interface InitMsg {
  type: 'init'
  id: number
  sessionId: string
  rawKeyHex: string
}

interface DecodeMsg {
  type: 'decode'
  id: number
  sessionId: string
  raw: ArrayBuffer
  lastReceivedFrame: number
  lastImage: number
}

interface DisposeMsg {
  type: 'dispose'
  sessionId: string
}

type WorkerRequest = InitMsg | DecodeMsg | DisposeMsg

function hexToBytes(hex: string): Uint8Array<ArrayBuffer> {
  const len = hex.length >> 1
  const out = new Uint8Array(new ArrayBuffer(len))
  for (let i = 0; i < len; i++) {
    out[i] = parseInt(hex.slice(i * 2, i * 2 + 2), 16)
  }
  return out
}

self.onmessage = async (ev: MessageEvent<WorkerRequest>) => {
  const msg = ev.data
  if (!msg) return

  if (msg.type === 'dispose') {
    keyMap.delete(msg.sessionId)
    return
  }

  if (msg.type === 'init') {
    try {
      const keyBytes = hexToBytes(msg.rawKeyHex)
      const cryptoKey = await crypto.subtle.importKey('raw', keyBytes, 'AES-GCM', false, ['decrypt'])
      keyMap.set(msg.sessionId, cryptoKey)
      self.postMessage({ id: msg.id, ok: true })
    } catch (err: any) {
      self.postMessage({ id: msg.id, ok: false, error: String(err?.message || err) })
    }
    return
  }

  if (msg.type === 'decode') {
    const { id, sessionId, raw, lastReceivedFrame, lastImage } = msg
    const videoKey = keyMap.get(sessionId)
    if (!videoKey || !(raw instanceof ArrayBuffer) || raw.byteLength < 29) {
      self.postMessage({ id, result: null })
      return
    }

    try {
      const iv = new Uint8Array(raw, 0, 12)
      const frameNo = new DataView(raw).getUint32(8)
      if (frameNo <= lastReceivedFrame) {
        self.postMessage({ id, result: null })
        return
      }
      const plain = new Uint8Array(
        await crypto.subtle.decrypt(
          { name: 'AES-GCM', iv },
          videoKey,
          new Uint8Array(raw, 12),
        ),
      )
      const split = plain.indexOf(10)
      if (split <= 0) {
        self.postMessage({ id, result: null })
        return
      }
      const meta = JSON.parse(textDecoder.decode(plain.subarray(0, split)))
      const jpg = plain.subarray(split + 1)

      if (meta.unavailable) {
        self.postMessage({ id, result: { frameNo, meta, bitmap: null } })
        return
      }

      // H.264 Annex-B video packet: transfer decrypted raw NAL unit buffer zero-copy to WebCodecs GPU decoder
      if (meta.codec === 'h264') {
        if (!jpg.byteLength) {
          self.postMessage({ id, result: { frameNo, meta, bitmap: null } })
          return
        }
        const h264Buf = new ArrayBuffer(jpg.byteLength)
        new Uint8Array(h264Buf).set(jpg)
        self.postMessage({ id, result: { frameNo, meta, bitmap: null, h264Buf } }, [h264Buf])
        return
      }

      const isDelta = Boolean(meta.patch || meta.tiles)
      if (!jpg.byteLength && (!lastImage || lastImage !== meta.image || isDelta)) {
        self.postMessage({ id, result: { frameNo, meta, bitmap: null, skipBitmap: true } })
        return
      }
      if (jpg.byteLength && isDelta && (!lastImage || meta.base !== lastImage)) {
        self.postMessage({ id, result: null })
        return
      }

      if (!jpg.byteLength) {
        self.postMessage({ id, result: { frameNo, meta, bitmap: null } })
        return
      }

      const copy = new Uint8Array(new ArrayBuffer(jpg.byteLength))
      copy.set(jpg)
      const bitmap = await createImageBitmap(new Blob([copy], { type: 'image/jpeg' }))
      self.postMessage({ id, result: { frameNo, meta, bitmap } }, [bitmap])
    } catch (err: any) {
      self.postMessage({ id, error: err?.name === 'OperationError' ? 'OperationError' : String(err?.message || err) })
    }
  }
}
