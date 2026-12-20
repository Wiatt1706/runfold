export type Stage = 'boot' | 'orb' | 'input' | 'panel' | 'editor' | 'task'
export interface Point { x: number; y: number }
export interface Anchor extends Point { side?: 'left' | 'right' }
export interface Frame extends Point {
  width: number
  height: number
  open: number
  progress: number
  extra: number
}

export const clamp = (n: number, min: number, max: number) => Math.min(Math.max(n, min), max)

export function dragAnchor(frame: Frame, dx: number, dy: number, width: number, height: number, keepRight: boolean): Anchor {
  const x = clamp(frame.x + dx, 14, width - frame.width - 14)
  const y = clamp(frame.y + dy, 14, height - frame.height - 14)
  // Flipping sides mid-drag would swap the editor and composer under the hand.
  const right = frame.extra ? keepRight : x + frame.width / 2 >= width / 2
  return { x: x + (right ? frame.width - 30 : 30), y: y + frame.height - 30,
    side: right ? 'right' : 'left' }
}

export const defaultSize = { width: 484, height: 680, editorWidth: 1180 }
export type DockSize = typeof defaultSize
const minPanelWidth = 380, minEditorWidth = 822, minHeight = 450
export const wideEditor = (width: number) => width >= minEditorWidth + 28

export function resizeFrame(start: Frame, edge: string, dx: number, dy: number, width: number, height: number) {
  let { x, y } = start
  let right = x + start.width, bottom = y + start.height
  const minWidth = Math.min(start.extra ? minEditorWidth : minPanelWidth, width - 28)
  const minimum = Math.min(minHeight, height - 28)
  if (edge.includes('w')) x = clamp(x + dx, 14, right - minWidth)
  if (edge.includes('e')) right = clamp(right + dx, x + minWidth, width - 14)
  if (edge.includes('n')) y = clamp(y + dy, 14, bottom - minimum)
  if (edge.includes('s')) bottom = clamp(bottom + dy, y + minimum, height - 14)
  return { ...start, x, y, width: right - x, height: bottom - y }
}

export function dockFrame(stage: Stage, anchor: Anchor, width: number, height: number, size = defaultSize): Frame {
  const space = width - 28
  const bar = Math.min(stage === 'task' ? 328 : 484, space)
  const right = anchor.side ? anchor.side === 'right' : anchor.x >= width / 2
  const x = clamp(anchor.x, 44, width - 44)
  const y = clamp(anchor.y, 44, height - 44)
  const left = clamp(x - (right ? bar - 30 : 30), 14, width - bar - 14)
  if (stage === 'boot' || stage === 'orb' || stage === 'input' || stage === 'task') {
    const open = stage === 'input' || stage === 'task'
    return { x: open ? left : x - 30, y: y - 30, width: open ? bar : 60, height: 60,
      open: Number(open), progress: 0, extra: 0 }
  }
  const editing = stage === 'editor' && wideEditor(width)
  const w = Math.min(space, editing ? Math.max(minEditorWidth, size.editorWidth) : Math.max(minPanelWidth, size.width))
  const chat = editing ? clamp(size.width, minPanelWidth, Math.min(defaultSize.width, w - 424)) : w
  const h = Math.min(Math.max(minHeight, size.height), height - 28)
  return {
    x: clamp(x - (right ? w - 30 : 30), 14, width - w - 14),
    y: clamp(y + 30 - h, 14, height - h - 14),
    width: w, height: h, open: 1, progress: 1, extra: w - chat,
  }
}

export function interpolate(from: Frame, to: Frame, t: number): Frame {
  const ease = 1 - (1 - t) ** 4 * (1 + 3 * t)
  const mix = (key: keyof Frame) => from[key] + (to[key] - from[key]) * ease
  return {
    x: mix('x'), y: mix('y'), width: mix('width'), height: mix('height'),
    open: mix('open'), progress: mix('progress'), extra: mix('extra'),
  }
}

// Build the physical hit region from the same geometry as the CSS, without
// measuring the DOM after changing it. The collapsed dock has a 6px inset.
export function physicalRect(frame: Frame, scale: number) {
  const { x, y, width, height, open, progress } = frame
  const inset = 6 * (1 - open)
  return [x + inset, y + inset, x + width - inset, y + height - inset, 60 - 24 * progress - 2 * inset]
    .map(value => Math.round(value * scale))
}
