import type { DesktopSample } from '../desktopStream'
import { drawTiles, validTiles } from '../remoteTransport'

/**
 * Decoupled 1:1 Screen-Space Frame Compositor.
 * Maintains a persistent backing buffer for lossless delta tiles/patches and
 * mirrors cleanly to any attached UI <canvas> without coupling to transport or crypto.
 */
export class FrameCompositor {
  private backingCanvas: HTMLCanvasElement | null = null
  private backingCtx: CanvasRenderingContext2D | null = null
  private targetCanvas: HTMLCanvasElement | null = null
  private targetCtx: CanvasRenderingContext2D | null = null
  width = 0
  height = 0

  attachCanvas(canvas: HTMLCanvasElement | null): void {
    this.targetCanvas = canvas
    this.targetCtx = canvas ? canvas.getContext('2d', { alpha: false }) : null
    this.paintToTarget()
  }

  private ensureBacking(w: number, h: number): void {
    if (!this.backingCanvas) {
      this.backingCanvas = document.createElement('canvas')
      this.backingCtx = this.backingCanvas.getContext('2d', { alpha: false })
    }
    if (this.backingCanvas.width !== w || this.backingCanvas.height !== h) {
      this.backingCanvas.width = w
      this.backingCanvas.height = h
      this.backingCtx = this.backingCanvas.getContext('2d', { alpha: false })
    }
  }

  paintToTarget(): void {
    if (!this.targetCanvas || !this.backingCanvas || !this.width || !this.height) return
    if (this.targetCanvas.width !== this.width || this.targetCanvas.height !== this.height) {
      this.targetCanvas.width = this.width
      this.targetCanvas.height = this.height
      this.targetCtx = this.targetCanvas.getContext('2d', { alpha: false })
    }
    if (!this.targetCtx) this.targetCtx = this.targetCanvas.getContext('2d', { alpha: false })
    if (this.targetCtx) this.targetCtx.drawImage(this.backingCanvas, 0, 0)
  }

  /**
   * Apply a full keyframe, rectangular patch, or tile atlas update.
   * Returns true if the frame was valid and applied.
   */
  apply(bitmap: ImageBitmap | null, meta: DesktopSample, lastImage: number): boolean {
    if (!bitmap) return true

    if (meta.tiles) {
      if (
        meta.patch ||
        !meta.image ||
        meta.base !== lastImage ||
        !this.backingCtx ||
        !this.width ||
        !this.height ||
        !validTiles(bitmap, meta.tiles, this.width, this.height)
      ) {
        return false
      }
      drawTiles(this.backingCtx, bitmap, meta.tiles)
      if (this.targetCanvas) {
        if (this.targetCanvas.width !== this.width || this.targetCanvas.height !== this.height) {
          this.paintToTarget()
        } else {
          if (!this.targetCtx) this.targetCtx = this.targetCanvas.getContext('2d', { alpha: false })
          if (this.targetCtx) drawTiles(this.targetCtx, bitmap, meta.tiles)
        }
      }
      return true
    }

    if (meta.patch) {
      const [px, py] = meta.patch
      if (
        !meta.image ||
        meta.base !== lastImage ||
        !this.backingCtx ||
        !this.width ||
        !this.height ||
        !Number.isInteger(px) ||
        !Number.isInteger(py) ||
        px < 0 ||
        py < 0 ||
        px + bitmap.width > this.width ||
        py + bitmap.height > this.height
      ) {
        return false
      }
      this.backingCtx.drawImage(bitmap, px, py)
      if (this.targetCanvas) {
        if (this.targetCanvas.width !== this.width || this.targetCanvas.height !== this.height) {
          this.paintToTarget()
        } else {
          if (!this.targetCtx) this.targetCtx = this.targetCanvas.getContext('2d', { alpha: false })
          if (this.targetCtx) this.targetCtx.drawImage(bitmap, px, py)
        }
      }
      return true
    }

    // Full keyframe
    this.width = bitmap.width
    this.height = bitmap.height
    this.ensureBacking(this.width, this.height)
    this.backingCtx?.drawImage(bitmap, 0, 0)
    this.paintToTarget()
    return true
  }

  /** Render a GPU-decoded WebCodecs VideoFrame directly onto backing & target canvases. */
  drawVideoFrameObject(frame: VideoFrame): boolean {
    const vw = frame.displayWidth || frame.codedWidth || 0
    const vh = frame.displayHeight || frame.codedHeight || 0
    if (vw <= 0 || vh <= 0) return false
    this.width = vw
    this.height = vh
    this.ensureBacking(vw, vh)
    this.backingCtx?.drawImage(frame, 0, 0, vw, vh)
    if (this.targetCanvas) {
      if (this.targetCanvas.width !== vw || this.targetCanvas.height !== vh) {
        this.targetCanvas.width = vw
        this.targetCanvas.height = vh
        this.targetCtx = this.targetCanvas.getContext('2d', { alpha: false })
      }
      if (!this.targetCtx) this.targetCtx = this.targetCanvas.getContext('2d', { alpha: false })
      if (this.targetCtx) this.targetCtx.drawImage(frame, 0, 0, vw, vh)
    }
    return true
  }

  /** Mirror a live HTMLVideoElement frame onto the attached target canvas (grid wall mode). */
  drawVideoFrame(video: HTMLVideoElement): boolean {
    const vw = video.videoWidth || 0
    const vh = video.videoHeight || 0
    if (vw <= 0 || vh <= 0) return false
    this.width = vw
    this.height = vh
    if (this.targetCanvas) {
      if (this.targetCanvas.width !== vw || this.targetCanvas.height !== vh) {
        this.targetCanvas.width = vw
        this.targetCanvas.height = vh
        this.targetCtx = this.targetCanvas.getContext('2d', { alpha: false })
      }
      if (!this.targetCtx) this.targetCtx = this.targetCanvas.getContext('2d', { alpha: false })
      if (this.targetCtx) this.targetCtx.drawImage(video, 0, 0, vw, vh)
    }
    return true
  }

  reset(): void {
    this.width = 0
    this.height = 0
    this.targetCanvas = null
    this.targetCtx = null
    this.backingCanvas = null
    this.backingCtx = null
  }
}
