import type { ApprovalItem } from '../../types'

type Screen = { width: number; height: number; monitor: number }
type View = { width: number; height: number; viewWidth: number; viewHeight: number }

// Capture coordinates are physical desktop pixels. Never divide by the compressed
// video width or treat a browser element's viewport box as desktop coordinates.
export function takeoverView(meta: ApprovalItem['image_meta'] | undefined, screen: Screen, view: View) {
  if (!meta || screen.monitor !== 0 || meta.is_web_viewport ||
      (meta.capture_mode !== 'region' && meta.capture_mode !== 'window')) return
  const {offset_x:x, offset_y:y, orig_width:w, orig_height:h} = meta
  if (x == null || y == null || !w || !h || ![x,y,w,h].every(Number.isFinite) ||
      !screen.width || !screen.height || x < 0 || y < 0 || w < 1 || h < 1 ||
      x+w > screen.width || y+h > screen.height) return
  const width = w/screen.width
  const height = h/screen.height
  const scale = view.width && view.height
    ? Math.min(view.viewWidth/(view.width*width), view.viewHeight/(view.height*height)) : 1
  return {
    center: {x:(x+w/2)/screen.width, y:(y+h/2)/screen.height},
    aspect: w/h,
    zoom: Math.max(1,Math.min(16,scale)),
  }
}
