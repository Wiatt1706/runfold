import type { DesktopSample } from '../desktopStream'
import { decodeEncryptedFramePacket } from '../remoteTransport'

export interface DecodedFrameResult {
  frameNo: number
  meta: DesktopSample
  bitmap: ImageBitmap | null
  h264Buf?: ArrayBuffer
  skipBitmap?: boolean
}

export interface SessionFrameDecoder {
  decode: (raw: ArrayBuffer, lastReceivedFrame: number, lastImage: number) => Promise<DecodedFrameResult | null>
  dispose: () => void
}

interface WorkerSlot {
  worker: Worker
  pending: Map<number, { resolve: (val: any) => void; reject: (err: any) => void }>
  nextReqId: number
  broken: boolean
}

const POOL_SIZE = 2
let pool: WorkerSlot[] | null = null
let poolRr = 0
let nextSessionSeq = 1

function canUseDecodeWorker(): boolean {
  return (
    typeof Worker !== 'undefined' &&
    typeof createImageBitmap === 'function' &&
    typeof crypto !== 'undefined' &&
    Boolean(crypto.subtle)
  )
}

function getWorkerSlot(): WorkerSlot | null {
  if (!canUseDecodeWorker()) return null
  if (!pool) {
    pool = []
    for (let i = 0; i < POOL_SIZE; i++) {
      try {
        const w = new Worker(new URL('./frameDecoder.worker.ts', import.meta.url), { type: 'module' })
        const slot: WorkerSlot = {
          worker: w,
          pending: new Map(),
          nextReqId: 1,
          broken: false,
        }
        w.onmessage = (ev: MessageEvent<any>) => {
          const data = ev.data
          if (!data || typeof data.id !== 'number') return
          const entry = slot.pending.get(data.id)
          if (!entry) {
            if (data.result?.bitmap && typeof data.result.bitmap.close === 'function') {
              data.result.bitmap.close()
            }
            return
          }
          slot.pending.delete(data.id)
          if (data.error) {
            const err = new Error(data.error)
            if (data.error === 'OperationError') err.name = 'OperationError'
            entry.reject(err)
          } else {
            entry.resolve(data)
          }
        }
        w.onerror = () => {
          slot.broken = true
          for (const entry of slot.pending.values()) entry.reject(new Error('worker_error'))
          slot.pending.clear()
        }
        pool.push(slot)
      } catch {
        break
      }
    }
  }
  const healthy = pool.filter((s) => !s.broken)
  if (!healthy.length) return null
  const chosen = healthy[poolRr % healthy.length]
  poolRr = (poolRr + 1) % healthy.length
  return chosen
}

function callWorker(slot: WorkerSlot, payload: Record<string, unknown>, transfer?: Transferable[]): Promise<any> {
  return new Promise((resolve, reject) => {
    if (slot.broken) {
      reject(new Error('worker_broken'))
      return
    }
    const id = slot.nextReqId++
    slot.pending.set(id, { resolve, reject })
    try {
      if (transfer?.length) slot.worker.postMessage({ ...payload, id }, transfer)
      else slot.worker.postMessage({ ...payload, id })
    } catch (err) {
      slot.pending.delete(id)
      reject(err)
    }
  })
}

async function decodeOnMainThread(
  videoKey: CryptoKey,
  raw: ArrayBuffer,
  lastReceivedFrame: number,
  lastImage: number,
): Promise<DecodedFrameResult | null> {
  const decoded = await decodeEncryptedFramePacket(raw, videoKey, lastReceivedFrame)
  if (!decoded) return null
  const { frameNo, meta, jpegBytes: jpg } = decoded
  if (meta.unavailable) return { frameNo, meta, bitmap: null }
  if (meta.codec === 'h264') {
    if (!jpg.byteLength) return { frameNo, meta, bitmap: null }
    const h264Buf = new ArrayBuffer(jpg.byteLength)
    new Uint8Array(h264Buf).set(jpg)
    return { frameNo, meta, bitmap: null, h264Buf }
  }
  const isDelta = Boolean(meta.patch || meta.tiles)
  if (!jpg.byteLength && (!lastImage || lastImage !== meta.image || isDelta)) {
    return { frameNo, meta, bitmap: null, skipBitmap: true }
  }
  if (jpg.byteLength && isDelta && (!lastImage || meta.base !== lastImage)) {
    return null
  }
  const bitmap = jpg.byteLength ? await createImageBitmap(new Blob([jpg], { type: 'image/jpeg' })) : null
  return { frameNo, meta, bitmap }
}

/**
 * Creates a per-session off-main-thread frame decoder backed by a shared Web Worker pool.
 * Transparently falls back to main-thread decode if Worker SubtleCrypto is unavailable.
 */
export function createSessionFrameDecoder(rawKeyHex: string, fallbackKey: CryptoKey): SessionFrameDecoder {
  const sessionId = `s_${nextSessionSeq++}`
  const slot = rawKeyHex ? getWorkerSlot() : null
  let disposed = false
  let workerReady: Promise<boolean> | null = slot
    ? callWorker(slot, { type: 'init', sessionId, rawKeyHex })
        .then((res) => Boolean(res?.ok))
        .catch(() => false)
    : null

  return {
    async decode(raw: ArrayBuffer, lastReceivedFrame: number, lastImage: number): Promise<DecodedFrameResult | null> {
      if (disposed) return null
      if (slot && workerReady && !slot.broken) {
        const ready = await workerReady
        if (disposed) return null
        if (ready && !slot.broken) {
          try {
            const resp = await callWorker(
              slot,
              { type: 'decode', sessionId, raw, lastReceivedFrame, lastImage },
              [raw],
            )
            const res = (resp?.result ?? null) as DecodedFrameResult | null
            if (disposed) {
              res?.bitmap?.close()
              return null
            }
            return res
          } catch (err: any) {
            if (err?.name === 'OperationError') throw err
            // Fall through only if buffer wasn't detached
            if (raw.byteLength === 0) return null
          }
        }
      }
      const res = await decodeOnMainThread(fallbackKey, raw, lastReceivedFrame, lastImage)
      if (disposed) {
        res?.bitmap?.close()
        return null
      }
      return res
    },

    dispose() {
      if (disposed) return
      disposed = true
      if (slot && !slot.broken) {
        try {
          slot.worker.postMessage({ type: 'dispose', sessionId })
        } catch { /* ignore */ }
      }
    },
  }
}
