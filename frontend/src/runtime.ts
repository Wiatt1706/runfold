export function resolveClientRoute(path: string, search: string, native: boolean) {
  const match = path.match(/^(\/d\/[^/]+)?\/mobile\/?$/)
  const qs = new URLSearchParams(search)
  const mobile = native || !!match || qs.get('client') === 'mobile'
  const relay = mobile ? path.match(/^\/d\/[^/]+(?=\/|$)/)?.[0] ?? '' : ''
  // Consolidated entry points: main desktop studio (default), lightweight Runo orb (?runo=1), and mobile companion.
  // Legacy ?spotlight=1 and ?hud=1 query flags resolve back to the unified desktop surface.
  const runo = !mobile && qs.get('runo') === '1'
  return { mobile, native, relay, runo }
}

export function isCapacitorNative(): boolean {
  const cap = (window as any).Capacitor
  return !!(cap?.isNativePlatform?.() || cap?.platform === 'android' || cap?.platform === 'ios')
}

export const clientRoute = resolveClientRoute(location.pathname, location.search, isCapacitorNative())
