import { t } from '../../locale'
import { isCapacitorNative } from '../../runtime'
import type { MobileIdentity } from './useMobileHost'

export interface HostRelayState {
  connected: boolean
  error?: string
  tokenMismatch?: boolean
}

type HttpHandler = (msg: any) => Promise<{ status: number; headers: Record<string, string>; body: Uint8Array }>

export function relayEndpoint(raw: string) {
  const value = raw.trim().replace(/\/+$/, '')
  if (!value || /[?#\\\s]/.test(value)) return ''
  try {
    const url = new URL(value.includes('://') ? value : 'wss://' + value)
    if (url.username || url.password || !/^(https?|wss?):$/.test(url.protocol)) return ''
    url.protocol = url.protocol.replace('http', 'ws')
    if (!url.pathname.endsWith('/ws/device')) url.pathname = url.pathname.replace(/\/+$/, '') + '/ws/device'
    return url.href
  } catch { return '' }
}

function rejected(reason: string): HostRelayState {
  if (reason.includes('凭证不匹配')) return {
    connected: false, tokenMismatch: true,
    error: t('本机凭证与中继记录不匹配。请恢复原凭证，或按新设备注册。', 'Device token mismatch. Restore the original token or register as a new device.'),
  }
  const error = reason === 'Invalid relay secret'
    ? t('中继密钥校验失败，请核对云中继配置。', 'Relay secret rejected. Check your relay settings.')
    : reason.includes('封禁') || reason === 'Device banned by admin'
      ? t('设备已被封禁，请联系中继管理员。', 'Device banned. Contact the relay administrator.')
      : reason.includes('注册') && reason.includes('上限')
        ? t('今日新增设备已达上限，请明日再试。', 'Daily registration limit reached. Try again tomorrow.')
        : t('中继拒绝连接，请检查设备授权。', 'Relay rejected the connection. Check device authorization.')
  return { connected: false, error }
}

export function connectHostRelay(id: MobileIdentity, handleHttp: HttpHandler, update: (state: HostRelayState) => void) {
  const endpoint = relayEndpoint(id.relayUrl)
  if (!endpoint) {
    update({ connected: false, error: t('请填写有效的云中继地址。', 'Enter a valid cloud relay URL.') })
    return
  }
  // Bind before dialing so even a lost first registration reply cannot lock this phone out.
  const key = `runfold_mobile_relay_token_v1:${endpoint}/${id.deviceId}`
  const storageError = t('无法保存设备凭证，请检查本机存储权限和剩余空间。', 'Cannot save device token. Check storage permissions and available space.')
  const params = new URLSearchParams({
    name: id.deviceName, kind: 'mobile', code: id.connectCode, logo: id.logo, color: id.color,
  })
  if (id.relaySecret.trim()) params.set('secret', id.relaySecret.trim())

  let socket: WebSocket | null = null
  let timer = 0
  let attempts = 0
  let stopped = false
  let registered = false
  let awaitingPong = false

  function disconnect() {
    window.clearTimeout(timer)
    const previous = socket
    socket = null
    registered = awaitingPong = false
    previous?.close()
  }

  function stop() {
    if (stopped) return
    stopped = true
    disconnect()
    window.removeEventListener('offline', retry)
    window.removeEventListener('online', resume)
    window.removeEventListener('pageshow', resume)
    document.removeEventListener('visibilitychange', resume)
    if (listener) void Promise.resolve(listener).then(handle => handle.remove()).catch(() => {})
  }

  function fail(state: HostRelayState) {
    stop()
    update(state)
  }

  function retry() {
    disconnect()
    if (stopped) return
    if (!navigator.onLine) {
      update({ connected: false, error: t('网络已断开，联网后将自动重连。', 'Offline. Will reconnect when online.') })
      return
    }
    update({ connected: false, error: t('中继连接中断，正在自动重连…', 'Relay disconnected. Reconnecting…') })
    timer = window.setTimeout(connect, Math.min(30_000, 1000 * 2 ** attempts++))
  }

  function ping() {
    if (!socket || !registered || awaitingPong) return
    window.clearTimeout(timer)
    awaitingPong = true
    timer = window.setTimeout(retry, 10_000)
    try { socket.send('{"type":"ping"}') } catch { retry() }
  }

  function resume() {
    if (stopped || document.hidden || !navigator.onLine) return
    if (socket) ping()
    else connect()
  }

  function connect() {
    if (stopped || socket) return
    window.clearTimeout(timer)
    if (!navigator.onLine) return retry()
    try {
      let token = localStorage.getItem(key)
      if (!token) {
        token = Array.from(crypto.getRandomValues(new Uint8Array(24)), b => b.toString(16).padStart(2, '0')).join('')
        localStorage.setItem(key, token)
      }
      params.set('token', token)
    } catch { return fail({ connected: false, error: storageError }) }
    let ws: WebSocket
    try {
      ws = new WebSocket(`${endpoint}/${encodeURIComponent(id.deviceId)}?${params}`)
    } catch {
      return fail({ connected: false, error: t('无法打开中继连接，请检查地址和协议。', 'Cannot open relay connection. Check the URL and protocol.') })
    }
    socket = ws
    timer = window.setTimeout(retry, 12_000)
    // Wait for close instead of retrying on error: only close carries the rejection reason.
    ws.onclose = event => {
      if (socket !== ws) return
      if (event.code === 4403) return fail(rejected(event.reason))
      if (event.code === 4000) return fail({
        connected: false, error: t('本机已在其他窗口上线。', 'This device connected in another window.'),
      })
      retry()
    }
    ws.onmessage = async event => {
      if (socket !== ws) return
      try {
        const msg = JSON.parse(String(event.data))
        if (!registered) {
          if (msg.type !== 'registered' || msg.device_id !== id.deviceId) {
            return fail({ connected: false, error: t('设备注册响应无效，请核对中继地址。', 'Invalid registration response. Check the relay URL.') })
          }
          if (typeof msg.device_token === 'string' && msg.device_token) {
            try { localStorage.setItem(key, msg.device_token) }
            catch { return fail({ connected: false, error: storageError }) }
          }
          registered = true
          attempts = 0
          update({ connected: true })
        } else if (msg.type === 'http_req') {
          const res = await handleHttp(msg)
          if (socket !== ws || ws.readyState !== WebSocket.OPEN) return
          let bin = ''
          for (const byte of res.body) bin += String.fromCharCode(byte)
          ws.send(JSON.stringify({
            type: 'http_res', req_id: msg.req_id, status: res.status,
            headers: res.headers, body_b64: btoa(bin),
          }))
          return
        } else if (msg.type !== 'pong') return
        awaitingPong = false
        window.clearTimeout(timer)
        timer = window.setTimeout(ping, 25_000)
      } catch { /* Ignore malformed messages. */ }
    }
  }

  const app = isCapacitorNative() && (window as any).Capacitor?.Plugins?.App
  const listener = app?.addListener?.('appStateChange', ({ isActive }: { isActive: boolean }) => {
    if (isActive) resume()
  })
  window.addEventListener('offline', retry)
  window.addEventListener('online', resume)
  window.addEventListener('pageshow', resume)
  document.addEventListener('visibilitychange', resume)
  connect()
  return stop
}
