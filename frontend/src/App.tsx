import { t } from './locale'
import { lazy, Suspense } from 'react'
import { readDesktopQr } from './utils/pairing'
import { clientRoute } from './runtime'
import { listSavedHosts, setActiveHost, setBrowserPin, setInvitation, setStoredPin } from './api/connection'

const Client = clientRoute.mobile
  ? lazy(() => import('./components/Mobile/MobileApp').then(({ MobileApp }) => ({ default: MobileApp })))
  : clientRoute.spotlight
    ? lazy(() => import('./components/SpotlightCapsule').then(({ SpotlightCapsule }) => ({
        default: () => <SpotlightCapsule standalone />,
      })))
    : clientRoute.hud
      ? lazy(() => import('./components/RuntimeHudView').then(({ RuntimeHudView }) => ({ default: RuntimeHudView })))
      : clientRoute.runo
        ? lazy(() => import('./components/Runo/RunoApp'))
        : lazy(() => import('./DesktopStudio'))

if (clientRoute.spotlight) document.title = t('Runfold · 语音胶囊', 'Runfold · Spotlight')

// Resolve pairing before the first API request, even under StrictMode.
if (clientRoute.mobile) {
  document.title = 'Runfold'
  const manifest = document.createElement('link')
  manifest.rel = 'manifest'
  manifest.href = 'manifest.json'
  document.head.appendChild(manifest)
  const url = new URL(window.location.href)
  const fragment = new URLSearchParams(url.hash.slice(1))
  const pin = fragment.get('pin') || url.searchParams.get('pin')
  if (pin || fragment.has('desktop')) {
    if (!clientRoute.native) {
      const base = location.origin + clientRoute.relay
      const saved = listSavedHosts().find(h => h.baseUrl.replace(/\/+$/, '').replace(/\/mobile$/, '') === base)
      setActiveHost(saved?.id ?? null)
      if (pin && saved) setBrowserPin(pin)
    }
    if (pin) setStoredPin(pin)
    if (!clientRoute.native && pin) setInvitation(readDesktopQr(fragment.get('desktop') || '') || '')
    if (fragment.has('pin') || fragment.has('desktop')) url.hash = ''
    url.searchParams.delete('pin')
    window.history.replaceState(window.history.state, '', url)
  }
}

export default function App() {
  return (
    <Suspense fallback={clientRoute.runo ? null : <div role="status" className="grid place-content-center justify-items-center h-full gap-2 text-sm text-slate-500"><img src="./icon.svg" alt="Runfold" width="58" height="58"/>{t('正在载入…','Loading…')}</div>}>
      <Client />
    </Suspense>
  )
}
