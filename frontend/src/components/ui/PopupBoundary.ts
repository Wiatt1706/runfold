import { createContext, type RefObject } from 'react'

// Portals are positioned against the viewport by default. A clipped desktop
// host can supply its smaller visible area to all nested Radix controls.
export const PopupBoundary = createContext<RefObject<HTMLElement> | null>(null)
