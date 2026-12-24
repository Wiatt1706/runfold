// Runfold Mobile Service Worker — PWA installability, Web Push & deep-link focus
self.addEventListener('install', (event) => {
  self.skipWaiting()
})

self.addEventListener('activate', (event) => {
  event.waitUntil(self.clients.claim())
})

function mobileClient(client) {
  try {
    const url = new URL(client.url)
    return url.pathname.endsWith('/mobile') || url.searchParams.get('client') === 'mobile'
  } catch {
    return false
  }
}

function tapType(target) {
  return target && typeof target.approvalId === 'string' && target.approvalId
    ? 'runfold:approval-tap' : 'runfold:mobile-tap'
}

self.addEventListener('notificationclick', (event) => {
  event.notification.close()
  const target = event.notification.data || null
  event.waitUntil((async () => {
    const clients = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
    for (const client of clients) {
      if (mobileClient(client) && 'focus' in client) {
        await client.focus()
        if (target) client.postMessage({ type: tapType(target), target })
        return
      }
    }
    if (self.clients.openWindow) {
      const url = new URL('mobile', self.registration.scope)
      if (target) url.searchParams.set('pushTarget', JSON.stringify(target))
      await self.clients.openWindow(url.href)
    }
  })())
})

self.addEventListener('push', (event) => {
  event.waitUntil((async () => {
    let payload = self.navigator.language?.startsWith('zh')
      ? { title: 'Runfold 远程协助提醒', body: 'PC 端有新的截图反馈等待处理' }
      : { title: 'Runfold Mobile', body: 'A workflow needs your input.' }
    try {
      if (event.data) payload = Object.assign(payload, event.data.json())
    } catch {
      if (event.data) payload.body = event.data.text()
    }
    // The foreground app receives the same event over WebSocket and handles it locally.
    const windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
    if (windows.some(client => client.visibilityState === 'visible' || client.focused)) return
    await self.registration.showNotification(payload.title, {
      body: payload.body,
      data: payload.data || null,
      tag: payload.tag || 'runfold-mobile',
      renotify: true,
      icon: new URL('icon.svg', self.registration.scope).href,
      badge: new URL('icon.svg', self.registration.scope).href,
      vibrate: [180, 80, 220],
      requireInteraction: true,
    })
  })())
})
