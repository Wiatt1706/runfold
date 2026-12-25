import { createElement, lazy, type ComponentProps, type ComponentType } from 'react'

const RELOAD_GUARD_KEY = 'runfold:chunk-reload-ts'
const RESTORE_TAB_KEY = 'runfold:chunk-restore-tab'
const DEFAULT_RELOAD_COOLDOWN_MS = 15_000
const RESTORE_TAB_TTL_MS = 30_000
const DEFAULT_RETRY_DELAYS_MS = [300, 900]

const CHUNK_ERROR_PATTERNS = [
  /Failed to fetch dynamically imported module/i,
  /Importing a module script failed/i,
  /error loading dynamically imported module/i,
  /Unable to preload CSS/i,
  /Loading (?:CSS )?chunk [\w-]+ failed/i,
  /ChunkLoadError/i,
  /Outdated Optimize Dep/i,
]

const beforeReloadListeners = new Set<() => void>()
let preloadListenerInstalled = false

export function isChunkLoadError(error: unknown): boolean {
  if (!error) return false
  const name = typeof error === 'object' && error !== null && 'name' in error
    ? String((error as { name?: unknown }).name || '')
    : ''
  const message = typeof error === 'string'
    ? error
    : typeof error === 'object' && error !== null && 'message' in error
      ? String((error as { message?: unknown }).message || '')
      : String(error)
  const combined = `${name} ${message}`
  return CHUNK_ERROR_PATTERNS.some(pattern => pattern.test(combined))
}

function normalizeScriptSrc(src: string): string {
  return src.trim().replace(/^\.\//, '').replace(/^\/+/, '')
}

export function extractEntryScriptSrc(html: string): string | null {
  const match =
    html.match(/<script\b[^>]*\btype=["']module["'][^>]*\bsrc=["']([^"']+)["']/i) ||
    html.match(/<script\b[^>]*\bsrc=["']([^"']+)["'][^>]*\btype=["']module["']/i)
  return match?.[1] ? normalizeScriptSrc(match[1]) : null
}

function isBuiltAssetScript(src: string | null): src is string {
  return Boolean(src && /^assets\/[^/]+-[\w-]{6,}\.(?:js|mjs)(?:\?.*)?$/i.test(src))
}

function currentEntryScriptSrc(): string | null {
  if (typeof document === 'undefined') return null
  const scripts = Array.from(document.querySelectorAll<HTMLScriptElement>('script[type="module"][src]'))
  for (const script of scripts) {
    const raw = script.getAttribute('src')
    const normalized = raw ? normalizeScriptSrc(raw) : null
    if (isBuiltAssetScript(normalized)) return normalized
  }
  return null
}

export async function hasNewerBuild(
  fetchImpl: typeof fetch | undefined = typeof fetch === 'function' ? fetch : undefined,
  currentSrc: string | null = currentEntryScriptSrc(),
  pageUrl: string | undefined = typeof window !== 'undefined' ? window.location?.href : undefined,
): Promise<boolean> {
  if (!fetchImpl || !pageUrl || !isBuiltAssetScript(currentSrc)) return false
  try {
    const res = await fetchImpl(pageUrl, {
      cache: 'no-store',
      headers: { Accept: 'text/html' },
    })
    if (!res.ok) return false
    const html = await res.text()
    const latestSrc = extractEntryScriptSrc(html)
    return isBuiltAssetScript(latestSrc) && latestSrc !== currentSrc
  } catch {
    return false
  }
}

export function onBeforeChunkReload(listener: () => void): () => void {
  beforeReloadListeners.add(listener)
  return () => {
    beforeReloadListeners.delete(listener)
  }
}

function readSessionStorage(key: string): string | null {
  try {
    return typeof sessionStorage !== 'undefined' ? sessionStorage.getItem(key) : null
  } catch {
    return null
  }
}

function writeSessionStorage(key: string, value: string): void {
  try {
    if (typeof sessionStorage !== 'undefined') sessionStorage.setItem(key, value)
  } catch {
    // Ignore storage quota or restricted-mode errors.
  }
}

function removeSessionStorage(key: string): void {
  try {
    if (typeof sessionStorage !== 'undefined') sessionStorage.removeItem(key)
  } catch {
    // Ignore storage errors.
  }
}

export function saveRecoveryTab(tab: string, now: number = Date.now()): void {
  if (!tab) return
  writeSessionStorage(RESTORE_TAB_KEY, JSON.stringify({ tab, ts: now }))
}

export function consumeRecoveryTab(
  validTabs: readonly string[],
  now: number = Date.now(),
): string | null {
  const raw = readSessionStorage(RESTORE_TAB_KEY)
  if (!raw) return null
  removeSessionStorage(RESTORE_TAB_KEY)
  try {
    const parsed = JSON.parse(raw) as { tab?: unknown; ts?: unknown }
    const tab = typeof parsed.tab === 'string' ? parsed.tab : ''
    const ts = typeof parsed.ts === 'number' ? parsed.ts : 0
    if (!tab || !validTabs.includes(tab)) return null
    if (now - ts < 0 || now - ts > RESTORE_TAB_TTL_MS) return null
    return tab
  } catch {
    return null
  }
}

export interface ReloadRecoveryOptions {
  cooldownMs?: number
  now?: number
  reload?: () => void
}

export function tryRecoverByReload(options: ReloadRecoveryOptions = {}): boolean {
  if (typeof window === 'undefined') return false
  const reloadFn = options.reload ?? (() => window.location?.reload?.())
  if (typeof reloadFn !== 'function') return false
  const now = options.now ?? Date.now()
  const cooldownMs = options.cooldownMs ?? DEFAULT_RELOAD_COOLDOWN_MS
  const lastRaw = readSessionStorage(RELOAD_GUARD_KEY)
  const lastTs = lastRaw ? Number(lastRaw) : 0
  if (Number.isFinite(lastTs) && lastTs > 0 && now - lastTs >= 0 && now - lastTs < cooldownMs) {
    return false
  }
  writeSessionStorage(RELOAD_GUARD_KEY, String(now))
  for (const listener of beforeReloadListeners) {
    try {
      listener()
    } catch {
      // Never block recovery reload because of a listener error.
    }
  }
  reloadFn()
  return true
}

export interface LoadWithRetryOptions {
  retryDelaysMs?: readonly number[]
  checkNewerBuild?: () => Promise<boolean>
  triggerReload?: () => boolean
  wait?: (ms: number) => Promise<void>
  onFinalFailure?: () => void
}

const defaultWait = (ms: number) => new Promise<void>(resolve => setTimeout(resolve, ms))

export async function loadWithRetry<T>(
  importer: () => Promise<T>,
  options: LoadWithRetryOptions = {},
): Promise<T> {
  const retryDelays = options.retryDelaysMs ?? DEFAULT_RETRY_DELAYS_MS
  const checkNewerBuild = options.checkNewerBuild ?? (() => hasNewerBuild())
  const triggerReload = options.triggerReload ?? (() => tryRecoverByReload())
  const wait = options.wait ?? defaultWait

  let lastError: unknown
  for (let attempt = 0; attempt <= retryDelays.length; attempt++) {
    try {
      return await importer()
    } catch (error) {
      lastError = error
      if (!isChunkLoadError(error)) {
        options.onFinalFailure?.()
        throw error
      }
      // If the server is already serving a newer build, reload immediately instead of
      // retrying a deleted hashed chunk URL.
      if (await checkNewerBuild()) {
        if (triggerReload()) return new Promise<T>(() => {})
        options.onFinalFailure?.()
        throw error
      }
      if (attempt < retryDelays.length) {
        await wait(retryDelays[attempt])
      }
    }
  }

  // Retries exhausted on a chunk load error (e.g. stale cache or Vite dep re-optimization).
  if (triggerReload()) return new Promise<T>(() => {})
  options.onFinalFailure?.()
  throw lastError
}

/**
 * Drop-in replacement for React.lazy that retries transient chunk fetch errors,
 * auto-reloads once on stale build hash mismatch, and resets React's internal lazy
 * cache after a final failure so ErrorBoundary retries can re-attempt the import.
 */
export function lazyWithRetry<T extends ComponentType<any>>(
  importer: () => Promise<{ default: T }>,
): ComponentType<ComponentProps<T>> {
  let LazyComponent: ComponentType<ComponentProps<T>>
  const reset = () => {
    LazyComponent = lazy(() => loadWithRetry(importer, { onFinalFailure: reset })) as unknown as ComponentType<ComponentProps<T>>
  }
  reset()
  return function LazyRetryWrapper(props: ComponentProps<T>) {
    return createElement(LazyComponent, props)
  }
}

/**
 * Handles Vite's `vite:preloadError` event (fired when dynamic chunk or CSS preloads fail
 * after a frontend rebuild while an older browser tab is still open).
 */
export function installChunkErrorRecovery(): void {
  if (preloadListenerInstalled || typeof window === 'undefined' || typeof window.addEventListener !== 'function') {
    return
  }
  preloadListenerInstalled = true
  window.addEventListener('vite:preloadError', (event) => {
    if (tryRecoverByReload()) {
      event.preventDefault()
    }
  })
}
