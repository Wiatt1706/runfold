/**
 * Hardware-Accelerated Browser WebCodecs H.264 Annex-B Decoder.
 * Decodes incoming H.264 NAL units asynchronously on the GPU with `optimizeForLatency: true`
 * and hands zero-copy GPU VideoFrames directly to the FrameCompositor.
 */

let cachedSupport: Promise<boolean> | null = null

export function supportsWebCodecsH264(): Promise<boolean> {
  if (cachedSupport) return cachedSupport
  cachedSupport = (async () => {
    if (typeof VideoDecoder === 'undefined' || typeof EncodedVideoChunk === 'undefined') {
      return false
    }
    try {
      const res = await VideoDecoder.isConfigSupported({
        codec: 'avc1.42e01f',
        hardwareAcceleration: 'prefer-hardware',
        optimizeForLatency: true,
      })
      return Boolean(res.supported)
    } catch {
      return false
    }
  })()
  return cachedSupport
}

export interface H264DecoderCallbacks {
  onFrame: (frame: VideoFrame) => void
  onNeedKeyframe: () => void
  onFallbackToJpeg?: () => void
}

export class WebCodecsH264Decoder {
  private decoder: VideoDecoder | null = null
  private configuredCodec = ''
  private configuredW = 0
  private configuredH = 0
  private needKeyframe = true
  private timestampUs = 0
  private errorCount = 0
  private preferSoftware = false
  private closed = false
  private readonly cb: H264DecoderCallbacks

  constructor(cb: H264DecoderCallbacks) {
    this.cb = cb
  }

  private createDecoder(): VideoDecoder | null {
    if (typeof VideoDecoder === 'undefined') return null
    try {
      return new VideoDecoder({
        output: (frame: VideoFrame) => {
          try {
            if (!this.closed) this.cb.onFrame(frame)
          } finally {
            frame.close()
          }
        },
        error: () => {
          if (this.closed) return
          this.errorCount++
          if (!this.preferSoftware) {
            this.preferSoftware = true
          }
          this.resetDecoder()
          if (this.errorCount >= 4) {
            this.cb.onFallbackToJpeg?.()
          } else {
            this.cb.onNeedKeyframe()
          }
        },
      })
    } catch {
      return null
    }
  }

  private resetDecoder(): void {
    if (this.decoder) {
      try {
        if (this.decoder.state !== 'closed') this.decoder.close()
      } catch { /* ignore */ }
      this.decoder = null
    }
    this.configuredCodec = ''
    this.configuredW = 0
    this.configuredH = 0
    this.needKeyframe = true
  }

  decode(
    annexB: Uint8Array,
    opts: { avc?: string; keyframe?: boolean; w?: number; h?: number },
  ): boolean {
    if (this.closed || !annexB.byteLength) return false
    const isKey = Boolean(opts.keyframe)
    const codec = opts.avc || this.configuredCodec || 'avc1.42e01f'
    const w = opts.w || 0
    const h = opts.h || 0

    if (!isKey && this.needKeyframe) {
      this.cb.onNeedKeyframe()
      return false
    }

    const needReconfig =
      !this.decoder ||
      this.decoder.state === 'closed' ||
      this.decoder.state === 'unconfigured' ||
      this.configuredCodec !== codec ||
      (w > 0 && h > 0 && (w !== this.configuredW || h !== this.configuredH))

    if (needReconfig) {
      if (!isKey) {
        this.needKeyframe = true
        this.cb.onNeedKeyframe()
        return false
      }
      const tryConfigure = (hw: HardwareAcceleration): boolean => {
        if (!this.decoder || this.decoder.state === 'closed') {
          this.decoder = this.createDecoder()
        }
        if (!this.decoder) return false
        try {
          this.decoder.configure({
            codec,
            hardwareAcceleration: hw,
            optimizeForLatency: true,
          })
          return true
        } catch {
          this.resetDecoder()
          return false
        }
      }

      const configured = this.preferSoftware
        ? tryConfigure('no-preference')
        : (tryConfigure('prefer-hardware') || ((this.preferSoftware = true), tryConfigure('no-preference')))

      if (!configured) {
        this.cb.onFallbackToJpeg?.()
        return false
      }
      this.configuredCodec = codec
      this.configuredW = w
      this.configuredH = h
      this.needKeyframe = false
    }

    if (!this.decoder || this.decoder.state !== 'configured') return false

    // Prevent decoder backlog under sudden CPU/GPU spike: drop non-key delta if > 4 queued
    if (!isKey && this.decoder.decodeQueueSize > 4) {
      this.needKeyframe = true
      this.cb.onNeedKeyframe()
      return false
    }

    try {
      const chunk = new EncodedVideoChunk({
        type: isKey ? 'key' : 'delta',
        timestamp: this.timestampUs,
        data: annexB,
      })
      this.timestampUs += 16_666
      this.decoder.decode(chunk)
      if (isKey) this.errorCount = 0
      return true
    } catch {
      this.resetDecoder()
      this.cb.onNeedKeyframe()
      return false
    }
  }

  close(): void {
    this.closed = true
    this.resetDecoder()
  }
}
