// Runfold Mobile Service Worker — PWA installability & OS notification click focus
self.addEventListener('install', (event) => {
  self.skipWaiting()
})

self.addEventListener('activate', (event) => {
  event.waitUntil(self.clients.claim())
})

self.addEventListener('notificationclick', (event) => {
  event.notification.close()
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((clients) => {
      for (const client of clients) {
        const url = new URL(client.url)
        if ('focus' in client && (url.pathname === new URL('mobile', self.registration.scope).pathname || url.searchParams.get('client') === 'mobile')) {
          return client.focus().then(() => {
            if (event.notification.data) client.postMessage({type:'runfold:approval-tap', target:event.notification.data})
          })
        }
      }
      if (self.clients.openWindow) {
        return self.clients.openWindow(new URL('mobile', self.registration.scope).href)
      }
    })
  )
})

self.addEventListener('push', (event) => {
  let payload = self.navigator.language?.startsWith('zh') ? { title: 'Runfold 远程协助提醒', body: 'PC 端有新的截图反馈等待处理' } : { title: 'Runfold Mobile', body: 'A workflow needs your input.' }
  try {
    if (event.data) payload = Object.assign(payload, event.data.json())
  } catch {
    if (event.data) payload.body = event.data.text()
  }
  event.waitUntil(
    self.registration.showNotification(payload.title, {
      body: payload.body,
      icon: new URL('icon.svg', self.registration.scope).href,
      badge: new URL('icon.svg', self.registration.scope).href,
      vibrate: [180, 80, 220],
      requireInteraction: true,
    })
  )
})
