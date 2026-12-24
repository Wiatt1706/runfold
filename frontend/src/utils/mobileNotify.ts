import { isCapacitorNative } from '../runtime'
import { req } from '../api/client'

/**
 * Unified Mobile Alerting Bridge:
 * 1. Native Capacitor LocalNotifications (when compiled as Android .apk / iOS .ipa)
 * 2. Service Worker Web Push + Web Notification API (PWA & Mobile Browser)
 * 3. Offline Web Audio dual-tone chime + Haptic vibration
 */

let audioCtx: AudioContext | null = null
let pushActive = false
let pushSync: Promise<boolean> | null = null

export { isCapacitorNative }

export function isPushActive(): boolean {
  return pushActive
}

export async function registerCompanionSW(): Promise<ServiceWorkerRegistration | null> {
  if (!('serviceWorker' in navigator) || isCapacitorNative()) return null
  try {
    return await navigator.serviceWorker.register('./sw.js')
  } catch {
    // ignore if served over non-https LAN without SW privilege
    return null
  }
}

function urlBase64ToBytes(value: string): Uint8Array {
  const raw = atob((value + '='.repeat((4 - (value.length % 4)) % 4)).replace(/-/g, '+').replace(/_/g, '/'))
  return Uint8Array.from(raw, ch => ch.charCodeAt(0))
}

function sameBytes(a: Uint8Array, b: Uint8Array): boolean {
  return a.length === b.length && a.every((item, index) => item === b[index])
}

export function ensurePushSubscription(hosts: { baseUrl: string; pin: string }[]): Promise<boolean> {
  if (pushSync) return pushSync
  pushSync = (async () => {
    try {
      if (isCapacitorNative() || !('serviceWorker' in navigator) || !('PushManager' in window)
          || !('Notification' in window) || Notification.permission !== 'granted') return false
      const registration = await registerCompanionSW()
      if (!registration) return false
      let key: { public_key: string } | null = null
      for (const host of hosts) {
        try {
          key = await req<{ public_key: string }>('/api/remote/push/key', undefined, host)
          if (key?.public_key) break
        } catch { /* try next computer */ }
      }
      if (!key?.public_key) return false
      const applicationServerKey = urlBase64ToBytes(key.public_key)
      let subscription = await registration.pushManager.getSubscription()
      const existingKey = subscription?.options.applicationServerKey
      if (!subscription || !existingKey || !sameBytes(new Uint8Array(existingKey), applicationServerKey)) {
        if (subscription) await subscription.unsubscribe().catch(() => {})
        subscription = await registration.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: applicationServerKey as BufferSource,
        })
      }
      const payload = subscription.toJSON()
      if (!payload.endpoint || !payload.keys?.p256dh || !payload.keys?.auth) return false
      const body = JSON.stringify({
        endpoint: payload.endpoint,
        p256dh: payload.keys.p256dh,
        auth: payload.keys.auth,
        label: navigator.platform || '',
        host: '',
      })
      let subscribed = false
      for (const host of hosts) {
        try {
          await req('/api/remote/push/subscribe', { method: 'POST', body }, host)
          subscribed = true
        } catch { /* one unreachable computer must not disable the rest */ }
      }
      pushActive = subscribed
      return subscribed
    } catch {
      return false
    }
  })().finally(() => { pushSync = null })
  return pushSync
}

export function playAlertChime(): void {
  try {
    const AudioCtx = window.AudioContext || (window as any).webkitAudioContext
    if (!AudioCtx) return
    if (!audioCtx) audioCtx = new AudioCtx()
    if (audioCtx.state === 'suspended') audioCtx.resume()

    const now = audioCtx.currentTime
    const notes = [880, 1174.66] // A5 -> D6 crisp alert
    notes.forEach((freq, idx) => {
      const osc = audioCtx!.createOscillator()
      const gain = audioCtx!.createGain()
      osc.type = 'sine'
      osc.frequency.setValueAtTime(freq, now + idx * 0.14)
      gain.gain.setValueAtTime(0.001, now + idx * 0.14)
      gain.gain.exponentialRampToValueAtTime(0.22, now + idx * 0.14 + 0.02)
      gain.gain.exponentialRampToValueAtTime(0.001, now + idx * 0.14 + 0.24)
      osc.connect(gain)
      gain.connect(audioCtx!.destination)
      osc.start(now + idx * 0.14)
      osc.stop(now + idx * 0.14 + 0.26)
    })
  } catch {
    // autoplay blocked until first user tap
  }
}

export async function requestAlertPermissions(): Promise<{ granted: boolean; channel: string }> {
  // Unlock Web Audio on user gesture
  playAlertChime()

  const cap = (window as any).Capacitor
  if (isCapacitorNative() && cap?.Plugins?.LocalNotifications) {
    try {
      const perm = await cap.Plugins.LocalNotifications.requestPermissions()
      return { granted: perm?.display === 'granted', channel: 'capacitor_native' }
    } catch {
      return { granted: false, channel: 'capacitor_native' }
    }
  }

  if ('Notification' in window) {
    if (Notification.permission === 'granted') {
      return { granted: true, channel: 'web_notification' }
    }
    try {
      const res = await Notification.requestPermission()
      return { granted: res === 'granted', channel: 'web_notification' }
    } catch {
      return { granted: false, channel: 'web_notification' }
    }
  }
  return { granted: false, channel: 'audio_only' }
}

type ApprovalTarget = {hostId:string; approvalId:string}
type TapPayload = {hostId?:string; approvalId?:string}
const tap = 'runfold:approval-tap'

export function onApprovalTap(open: (target:ApprovalTarget)=>void) {
  let alive = true
  const receive = (data?: TapPayload) => {
    if (alive && typeof data?.approvalId === 'string' && data.approvalId) {
      open({hostId: typeof data.hostId === 'string' ? data.hostId : '', approvalId: data.approvalId})
    }
  }
  const message = (e:MessageEvent) => {
    if (e.source && e.source === navigator.serviceWorker.controller && e.data?.type === tap) receive(e.data.target)
  }
  const local = (e:Event) => receive((e as CustomEvent).detail)
  const notifications = isCapacitorNative() && (window as any).Capacitor?.Plugins?.LocalNotifications
  const listener = notifications && notifications.addListener('localNotificationActionPerformed',
    (event:{notification:{extra?:ApprovalTarget}}) => receive(event.notification.extra))
  navigator.serviceWorker?.addEventListener('message',message)
  window.addEventListener(tap,local)
  return () => {
    alive = false
    if (listener) void Promise.resolve(listener).then(handle=>handle.remove()).catch(()=>{})
    navigator.serviceWorker?.removeEventListener('message',message)
    window.removeEventListener(tap,local)
  }
}

export async function triggerUrgentNotification(title: string, body: string, target?:ApprovalTarget): Promise<void> {
  // Web Push already wakes the device with an OS notification while hidden.
  if (typeof document !== 'undefined' && document.hidden && pushActive) return
  // 1. Vibration + crisp sound chime
  try {
    navigator.vibrate?.([180, 80, 220, 80, 180])
  } catch {}
  playAlertChime()

  // 2. Native Capacitor Local Notification (works even when screen locked!)
  const cap = (window as any).Capacitor
  if (isCapacitorNative() && cap?.Plugins?.LocalNotifications) {
    try {
      await cap.Plugins.LocalNotifications.schedule({
        notifications: [
          {
            id: Math.floor(Date.now() % 1000000),
            title,
            body,
            extra: target,
            schedule: { at: new Date(Date.now() + 100) },
          },
        ],
      })
      return
    } catch {}
  }

  // 3. Service Worker / Browser Notification API
  if ('Notification' in window && Notification.permission === 'granted') {
    try {
      const reg = 'serviceWorker' in navigator ? await navigator.serviceWorker.getRegistration() : null
      if (reg && reg.showNotification) {
        await reg.showNotification(title, {
          body,
          data: target,
          icon: new URL('./icon.svg', location.href).href,
          requireInteraction: true,
        })
      } else {
        const notification = new Notification(title, { body, icon: new URL('./icon.svg', location.href).href })
        notification.onclick = () => {
          window.focus()
          if (target) window.dispatchEvent(new CustomEvent(tap,{detail:target}))
        }
      }
    } catch {}
  }
}
