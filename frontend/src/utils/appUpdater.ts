import {
  GITHUB_RELEASES_LIST_API,
  LATEST_MANIFEST_URL,
  MOBILE_APP_VERSION,
  RELEASES_PAGE_URL,
  EDGE_UPDATE_API,
} from '../constants/release'

const DISMISSED_KEY = 'autoforge_dismissed_update_ver'

export interface MobileUpdateInfo {
  currentVersion: string
  latestVersion: string
  hasUpdate: boolean
  notes: string
  releasedAt: string
  apkUrl: string
  apkFilename: string
  apkSizeBytes: number
  releasePage: string
  status: 'ok' | 'no_release' | 'offline'
  error?: string
}

export function parseSemver(v: string): [number, number, number] {
  const clean = (v || '').trim().replace(/^[vV]/, '')
  const m = clean.match(/^(\d+)(?:\.(\d+))?(?:\.(\d+))?/)
  if (!m) return [0, 0, 0]
  return [Number(m[1] || 0), Number(m[2] || 0), Number(m[3] || 0)]
}

export function isNewerVersion(remote: string, local: string = MOBILE_APP_VERSION): boolean {
  const r = parseSemver(remote)
  const l = parseSemver(local)
  for (let i = 0; i < 3; i++) {
    if (r[i] > l[i]) return true
    if (r[i] < l[i]) return false
  }
  return false
}

export function getDismissedVersion(): string {
  try {
    return localStorage.getItem(DISMISSED_KEY) || ''
  } catch {
    return ''
  }
}

export function dismissVersion(ver: string): void {
  try {
    localStorage.setItem(DISMISSED_KEY, ver)
  } catch {}
}

/** Release tags may be legacy `v2.3.0` or track-scoped `mobile-v2.4.0` / `desktop-v2.4.0`. */
export function tagVersion(tag: string): string {
  return (tag || '').trim().replace(/^(?:desktop-|mobile-)?[vV]?/i, '')
}

function extractManifestTrack(m: any): {
  version: string
  notes: string
  releasedAt: string
  url: string
  filename: string
  size: number
  releasePage: string
} | null {
  if (!m || typeof m !== 'object') return null
  const hasDesktop = m.desktop && typeof m.desktop === 'object'
  const mobile = m.mobile && typeof m.mobile === 'object' ? m.mobile : null
  // A split manifest without a mobile track carries no info for this app.
  if (!mobile && hasDesktop) return null
  const android = (mobile && mobile.android) || m.android || {}
  const version = tagVersion(String((mobile && mobile.version) || m.version || ''))
  if (!version) return null
  return {
    version,
    notes: String((mobile && mobile.notes) || m.notes || ''),
    releasedAt: String((mobile && mobile.released_at) || m.released_at || ''),
    url: String(android.url || ''),
    filename: String(android.filename || `Runfold-Mobile-${version}.apk`),
    size: Number(android.size_bytes || 0),
    releasePage: String(m.release_page || RELEASES_PAGE_URL),
  }
}

/**
 * Checks the mobile release track independently of the desktop version.
 * Works over 4G/5G/Wi-Fi even when the user's private PC is offline.
 */
export async function checkMobileAppUpdate(): Promise<MobileUpdateInfo> {
  const base: MobileUpdateInfo = {
    currentVersion: MOBILE_APP_VERSION,
    latestVersion: MOBILE_APP_VERSION,
    hasUpdate: false,
    notes: '',
    releasedAt: '',
    apkUrl: '',
    apkFilename: '',
    apkSizeBytes: 0,
    releasePage: RELEASES_PAGE_URL,
    status: 'no_release',
  }

  // 1. Primary: Vercel Edge cached /api/latest (fast in China, CORS-ready, zero GitHub 60/hr rate limit!)
  try {
    const res = await fetch(EDGE_UPDATE_API)
    if (res.ok) {
      const m = await res.json()
      if (m?.ready !== false) {
        const track = extractManifestTrack(m)
        if (track) {
          return {
            ...base,
            latestVersion: track.version,
            hasUpdate: isNewerVersion(track.version, MOBILE_APP_VERSION),
            notes: track.notes,
            releasedAt: track.releasedAt,
            apkUrl: track.url,
            apkFilename: track.filename,
            apkSizeBytes: track.size,
            releasePage: track.releasePage,
            status: 'ok',
          }
        }
      }
    }
  } catch {
    // Fallback below
  }

  // 2. Fallback: scan GitHub releases for the newest release that actually ships an APK.
  try {
    const res = await fetch(GITHUB_RELEASES_LIST_API, {
      headers: { Accept: 'application/vnd.github+json' },
    })
    if (res.ok) {
      const releases = await res.json()
      if (Array.isArray(releases)) {
        for (const rel of releases) {
          if (!rel || rel.draft || rel.prerelease) continue
          const assets: any[] = Array.isArray(rel.assets) ? rel.assets : []
          const apk = assets.find((a) => String(a?.name || '').toLowerCase().endsWith('.apk'))
          if (!apk) continue
          const version = tagVersion(String(rel.tag_name || ''))
          if (!version) continue
          return {
            ...base,
            latestVersion: version,
            hasUpdate: isNewerVersion(version, MOBILE_APP_VERSION),
            notes: String(rel.body || ''),
            releasedAt: String(rel.published_at || ''),
            apkUrl: String(apk.browser_download_url || ''),
            apkFilename: String(apk.name || `Runfold-Mobile-${version}.apk`),
            apkSizeBytes: Number(apk.size || 0),
            releasePage: String(rel.html_url || RELEASES_PAGE_URL),
            status: 'ok',
          }
        }
      }
    }
  } catch {
    // Fallback below
  }

  // 3. Fallback to latest.json manifest
  try {
    const res = await fetch(LATEST_MANIFEST_URL)
    if (res.ok) {
      const track = extractManifestTrack(await res.json())
      if (track) {
        return {
          ...base,
          latestVersion: track.version,
          hasUpdate: isNewerVersion(track.version, MOBILE_APP_VERSION),
          notes: track.notes,
          releasedAt: track.releasedAt,
          apkUrl: track.url,
          apkFilename: track.filename,
          apkSizeBytes: track.size,
          releasePage: track.releasePage,
          status: 'ok',
        }
      }
    }
  } catch (e: any) {
    return { ...base, status: 'offline', error: String(e?.message || '网络连接失败') }
  }

  return base
}
