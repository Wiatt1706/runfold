import { isCapacitorNative, clientRoute } from '../runtime'

/**
 * Unified Mobile Alerting Bridge:
 * 1. Native Capacitor LocalNotifications (when compiled as Android .apk / iOS .ipa)
 * 2. Service Worker / Web Notification API (PWA & Mobile Browser)
 * 3. Offline Web Audio dual-tone chime + Haptic vibration
 */

let audioCtx: AudioContext | null = null

export { isCapacitorNative }

export async function registerCompanionSW(): Promise<void> {
  if ('serviceWorker' in navigator && !isCapacitorNative() && !clientRoute.relay) {
    try {
      await navigator.serviceWorker.register('./sw.js')
    } catch {
      // ignore if served over non-https LAN without SW privilege
    }
  }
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
const tap = 'runfold:approval-tap'

export function onApprovalTap(open: (target:ApprovalTarget)=>void) {
  let alive = true
  const receive = (data?: ApprovalTarget) => {
    if (alive && typeof data?.hostId === 'string' && typeof data.approvalId === 'string') open(data)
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
