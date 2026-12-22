import { getStoredPin, isRelayEndpoint, req, resolveApiBase } from './client'
import { desktopStream } from './desktopStream'
import { clientRoute } from '../runtime'
import type { ActiveRunInfo, ApprovalItem } from '../types'

const local = { 'X-Runfold-Local': 'studio' }
export interface PairedDeviceInfo {
  binding: string
  label: string
  device_kind?: 'desktop' | 'mobile' | 'web'
  logo?: string
  color?: string
  trust_mode?: 'permanent' | 'session' | 'timed'
  expires_at?: number
  paired_at: number
  last_seen?: number
  online: boolean
  direct: boolean
  control?: boolean
  keyboard?: boolean
  shortcuts?: boolean
  clipboard?: boolean
}
export interface PendingPairInfo {
  pending_id: string
  verify_code: string
  label: string
  device_kind?: 'desktop' | 'mobile' | 'web'
  logo?: string
  color?: string
  want_permanent?: boolean
  created_at: number
}
export interface ActiveConnectionInfo {
  session_id: string
  binding: string
  label: string
  device_kind: 'desktop' | 'mobile' | 'web'
  logo: string
  color: string
  control: boolean
  trust_mode: 'permanent' | 'session' | 'timed'
}
export interface ShareStatus {
  pairing: boolean; paired: boolean; busy: boolean; code?: string; keyboard: boolean; shortcuts?: boolean
  direct: boolean; binding: string; turn: boolean; hotkey?: string; clipboard?:boolean
  device_count?: number; active_sessions?: number
  active_connections?: ActiveConnectionInfo[]
  device_id?: string; device_name?: string; connect_code?: string; device_logo?: string; device_color?: string
  devices?: PairedDeviceInfo[]
  pending_pairs?: PendingPairInfo[]
  pair_defaults?: Pick<ShareStatus, 'direct' | 'keyboard' | 'shortcuts' | 'clipboard'>
}
export const routeTakeover = (runId:string, ticket:string, onPC:boolean) =>
  req<{ok:boolean}>(`/api/remote/local/takeover/${encodeURIComponent(runId)}/${encodeURIComponent(ticket)}?local=${onPC}`,
    {method:'POST',headers:local,signal:AbortSignal.timeout(10000)})

export const localShare = (
  action?: 'invite'|'permissions'|'disconnect'|'revoke'|'approve_pair'|'reject_pair'|'revoke_device'|'update_device'|'disconnect_device',
  keyboard=true,
  direct=true,
  binding='',
  shortcuts=keyboard,
  clipboard=true,
  pending_id='',
  extra?: {
    control?: boolean
    trust_mode?: 'permanent' | 'session' | 'timed'
    ttl_hours?: number
    label?: string
  },
) => req<ShareStatus>('/api/remote/local', {
  headers: local, cache: 'no-store', signal:AbortSignal.timeout(10000),
  ...(action ? {method:'POST', body: JSON.stringify({action,binding,pending_id,keyboard,direct,shortcuts,clipboard,...extra})} : {}),
})

export const redeemLicense = (code: string) => req<{
  ok: boolean
  license?: { tier: string; active: boolean; days_left: number; code_masked: string }
  quota?: { used_bytes: number; limit_bytes: number; floor: boolean }
}>('/api/remote/local/license', {
  method: 'POST',
  headers: local,
  cache: 'no-store',
  signal: AbortSignal.timeout(12000),
  body: JSON.stringify({ code }),
})

export function checkRun(run: ActiveRunInfo, signal?:AbortSignal) {
  const ticket = run.assistance
  if (!ticket || (ticket.retry && !window.confirm('该操作可能已生效。已确认可以再次执行此步骤？'))) {
    return Promise.resolve({ok: true})
  }
  return req<{ok:boolean}>('/api/remote/recheck/' + run.run_id, {
    method:'POST', headers: clientRoute.mobile ? {} : local, signal:signal??AbortSignal.timeout(15000),
    body: JSON.stringify({ticket:ticket.id, retry:ticket.retry}),
  })
}

const hex = (data: Uint8Array) => Array.from(data, n => n.toString(16).padStart(2,'0')).join('')
const sha256Hex = async (data: Uint8Array | string) => {
  const bytes = typeof data === 'string' ? new TextEncoder().encode(data) : data
  const copy = new Uint8Array(bytes.byteLength)
  copy.set(bytes)
  return hex(new Uint8Array(await crypto.subtle.digest('SHA-256', copy.buffer)))
}
const importSecret = (secret:string) => crypto.subtle.importKey('raw',new TextEncoder().encode(secret),
  {name:'HMAC',hash:'SHA-256'},false,['sign'])

async function sign(key: CryptoKey, ...parts: string[]) {
  const bytes = await crypto.subtle.sign('HMAC', key, new TextEncoder().encode(parts.join('\n')))
  return hex(new Uint8Array(bytes))
}

// The native app keeps its origin when a PC switches between LAN and a public URL.
// IndexedDB can store a non-extractable CryptoKey without serializing it to JS.
function deviceStore(id:string, key?: CryptoKey | null): Promise<CryptoKey | undefined> {
  return new Promise((resolve,reject)=>{
    const open = indexedDB.open('runfold-remote',1)
    const fail = () => reject(new Error('当前浏览器无法保存设备密钥，请使用移动工作台或开启本地存储'))
    open.onerror = open.onblocked = fail
    open.onupgradeneeded = () => open.result.createObjectStore('devices')
    open.onsuccess = () => {
      const db = open.result
      try {
        const tx = db.transaction('devices',key===undefined?'readonly':'readwrite')
        const devices = tx.objectStore('devices')
        const read = key===undefined ? devices.get(id) : undefined
        if (key) devices.put(key,id)
        if (key===null) devices.delete(id)
        tx.oncomplete = () => resolve(read?.result)
        tx.onabort = tx.onerror = fail
      } catch { fail() }
      finally { db.close() }
    }
  })
}

type Target = {baseUrl:string;pin:string}
function post<T>(path:string, body:object, signal:AbortSignal, target?:Target) {
  return req<T>('/api/remote/'+path,{
    method:'POST',signal,body:JSON.stringify(body),cache:'no-store',redirect:'error',
  },target)
}

export function transientRemoteError(error:any){
  return error instanceof TypeError || error?.name==='TimeoutError' ||
    [408,423,502,503,504,520,522,523,524,530].includes(error?.status)
}

// Only device metadata, unused challenges and signed ICE configuration
// can be fetched again. Never replay a session claim, pair or input.
async function readRemote<T>(signal:AbortSignal, read:(attempt:AbortSignal)=>Promise<T>) {
  for(let i=0;;i++){
    signal.throwIfAborted()
    const ctrl=new AbortController()
    const cancel=()=>ctrl.abort()
    signal.addEventListener('abort',cancel,{once:true})
    const timer=setTimeout(cancel,i?5000:3500)
    try{
      return await read(ctrl.signal)
    }catch(e:any){
      if(signal.aborted||!navigator.onLine||i||(e.status&&!transientRemoteError(e))){
        if(!signal.aborted&&!e.status)throw new DOMException('电脑暂时没有响应，请检查网络或更新连接地址','TimeoutError')
        throw e
      }
    }finally{
      clearTimeout(timer)
      signal.removeEventListener('abort',cancel)
    }
    await new Promise(resolve=>setTimeout(resolve,200))
  }
}

const BINDING_STORAGE_KEY = 'runfold_remote_binding'
const bindingStorageKey = (baseUrl = resolveApiBase()) =>
  BINDING_STORAGE_KEY + ':' + new URL(baseUrl || '/', location.href).href.replace(/\/+$/, '')
const localBinding = (baseUrl?: string) => {
  try {
    return localStorage.getItem(bindingStorageKey(baseUrl)) || localStorage.getItem(BINDING_STORAGE_KEY) || ''
  } catch { return '' }
}
const saveLocalBinding = (binding: string, baseUrl?: string) => {
  try {
    if (binding) localStorage.setItem(bindingStorageKey(baseUrl), binding)
    else localStorage.removeItem(bindingStorageKey(baseUrl))
  } catch { /* ignore */ }
}

interface Challenge {
  nonce:string; binding:string; derive_binding?:boolean; stream?:boolean; stream_start?:boolean; ice?:boolean; resume?:boolean
  servers?:string; servers_proof?:string
}
const challenge = (signal:AbortSignal, target?:Target) => {
  const b = localBinding(target?.baseUrl)
  return readRemote(signal,s=>post<Challenge>('challenge',b?{binding:b}:{},s,target))
}

export async function deviceState(signal:AbortSignal) {
  const b = localBinding()
  const qs = b ? '?binding=' + encodeURIComponent(b) : ''
  const data=await readRemote(signal,s=>req<Pick<ShareStatus,'binding'|'turn'|'direct'|'pairing'>>('/api/remote/device'+qs,{
    signal:s,redirect:'error',cache:'no-store',
  }))
  return {...data,known:!!data.binding && !!await deviceStore(data.binding)}
}
export const forgetDevice = (binding:string, baseUrl?:string) => {
  if (localBinding(baseUrl) === binding) saveLocalBinding('',baseUrl)
  try {
    if(localStorage.getItem(BINDING_STORAGE_KEY)===binding)localStorage.removeItem(BINDING_STORAGE_KEY)
  } catch { /* storage unavailable */ }
  return deviceStore(binding,null)
}

export async function saveApprovedDevice(binding: string, rawKey: string, baseUrl: string) {
  if (!globalThis.crypto?.subtle || !globalThis.indexedDB)
    throw new Error('请用 Runfold 手机应用或 HTTPS 浏览器连接')
  const key = await importSecret(rawKey)
  await deviceStore(binding, key)
  saveLocalBinding(binding,baseUrl)
}

// The PC derives its binding from this value. Scope it to the full endpoint
// (including the relay path) so different PCs never overwrite each other's keys.
function pairingClient(baseUrl: string) {
  const storageKey = 'runfold_pair_client:' + baseUrl
  try {
    const saved = localStorage.getItem(storageKey)
    if (saved && /^[a-f0-9]{64}$/.test(saved)) return saved
    const client = hex(crypto.getRandomValues(new Uint8Array(32)))
    localStorage.setItem(storageKey, client)
    return client
  } catch {
    throw new Error('无法保存手机配对标识，请开启本地存储后重试')
  }
}

export async function requestPair(
  baseUrl: string,
  label: string,
  pin: string,
  signal: AbortSignal,
  meta?: { device_kind?: 'desktop' | 'mobile' | 'web'; logo?: string; color?: string; want_permanent?: boolean },
) {
  const target = {baseUrl: baseUrl.replace(/\/+$/, ''), pin: ''}
  const client = pairingClient(target.baseUrl)
  return req<{
    status: 'approved' | 'pending'
    pending_id?: string
    verify_code?: string
    binding?: string
    key?: string
    pin?: string
    trust_mode?: 'permanent' | 'session' | 'timed'
  }>('/api/remote/pair-request', {
    method: 'POST',
    signal,
    redirect: 'error',
    cache: 'no-store',
    body: JSON.stringify({
      client,
      label,
      pin,
      device_kind: meta?.device_kind ?? 'mobile',
      logo: meta?.logo ?? 'fold',
      color: meta?.color ?? '#365ce5',
      want_permanent: meta?.want_permanent ?? true,
    }),
  }, target)
}

// Older PCs expire the request automatically. Never retry a withdrawal on a different host.
export async function withdrawPair(baseUrl: string, pendingId: string) {
  return req('/api/remote/pair-status/' + encodeURIComponent(pendingId) + '/cancel', {
    method: 'POST', redirect: 'error', cache: 'no-store', signal: AbortSignal.timeout(5000),
    body: JSON.stringify({ client: pairingClient(baseUrl) }),
  }, {baseUrl, pin: ''})
}

export async function pollPair(baseUrl: string, pendingId: string, signal: AbortSignal) {
  return req<{
    status: 'approved' | 'pending' | 'rejected' | 'expired'
    verify_code?: string
    binding?: string
    key?: string
    pin?: string
  }>('/api/remote/pair-status/' + encodeURIComponent(pendingId), {
    method: 'GET',
    signal,
    redirect: 'error',
    cache: 'no-store',
  }, {baseUrl: baseUrl.replace(/\/+$/, ''), pin: ''})
}

export async function pairDevice(code:string, signal:AbortSignal, target?:Target) {
  if (!globalThis.crypto?.subtle || !globalThis.indexedDB)
    throw new Error('请用 Runfold 手机应用或 HTTPS 浏览器扫码连接')
  const {nonce,binding,derive_binding}=await challenge(signal,target)
  if(binding && await deviceStore(binding)) {
    saveLocalBinding(binding,target?.baseUrl)
    return
  }
  if(binding && !code) throw new Error('电脑已绑定其他设备，请扫描电脑上的连接二维码')
  if(!/^[A-HJ-NP-Z2-9]{20}$/.test(code))throw new Error('请扫描电脑上的连接二维码')
  const client = hex(crypto.getRandomValues(new Uint8Array(32)))
  const secret = await importSecret(code)
  const key = await importSecret(await sign(secret,nonce,'device',client))
  const id = (await sign(secret,nonce,'binding',client)).slice(0,32)
  if(derive_binding)await deviceStore(id,key)
  let result
  try{
    result=await post<{binding:string;proof:string}>('pair',{
      nonce,client,proof:await sign(secret,nonce,'pair',client),
    },signal,target)
  }catch(e:any){
    // Do not replay the grant. Check whether the first reply was lost.
    if(derive_binding && !signal.aborted && (!e.status||e.status>=500)){
      const state=await challenge(signal,target).catch(()=>null)
      if(state?.binding===id){
        saveLocalBinding(id,target?.baseUrl)
        return
      }
    }
    if(derive_binding && e.status>=400 && e.status<500)await forgetDevice(id,target?.baseUrl)
    throw e
  }
  if((derive_binding && id!==result.binding) || result.proof!==await sign(key,nonce,'paired',result.binding))
    throw new Error('电脑身份校验失败，请重新扫码')
  if(!derive_binding)await deviceStore(result.binding,key)
  saveLocalBinding(result.binding,target?.baseUrl)
}

async function credentials(code:string, signal:AbortSignal) {
  if(code)await pairDevice(code,signal)
  const {nonce,binding,stream,stream_start,ice,resume,servers,servers_proof}=await challenge(signal)
  if(!binding)throw new Error('请扫描电脑「连接手机」中的二维码')
  const key = await deviceStore(binding)
  if(!key) throw new Error('未找到这台电脑的设备密钥，请在电脑端核对绑定的手机')
  return {key,nonce,stream,stream_start,ice,resume,servers,servers_proof}
}

export async function requestPause(runId:string,code:string,signal:AbortSignal) {
  const {key,nonce} = await credentials(code,signal)
  await post('request/'+runId,{nonce,proof:await sign(key,nonce,'pause',runId)},signal)
}

export interface RemoteWindowItem {
  hwnd: number
  title: string
  process: string
  minimized: boolean
  foreground: boolean
}

export interface DesktopTransfer {
  pushClipboard: (text: string, paste?: boolean) => Promise<{ ok: boolean; version: number; pasted: boolean }>
  fetchClipboardText: (version: number) => Promise<{ ok: boolean; text: string; version: number }>
  downloadClipboardItem: (
    itemId: string,
    version: number,
    totalSize: number,
    fallbackName: string,
    onProgress?: (pct: number) => void,
  ) => Promise<{ blob: Blob; name: string }>
  uploadFiles: (
    files: File[],
    paste?: boolean,
    onProgress?: (pct: number, currentName: string) => void,
  ) => Promise<{ ok: boolean; files: { name: string; size: number }[]; folder: string; clipboard_copied: boolean; pasted: boolean; version: number }>
  switchMonitor: (index: number) => Promise<{ ok: boolean; monitor: number; monitors: number }>
  listWindows: () => Promise<{ ok: boolean; windows: RemoteWindowItem[] }>
  focusWindow: (hwnd: number, showDesktop?: boolean) => Promise<{ ok: boolean; title?: string }>
}

interface PeerLink {
  kind:'rtc'
  resumeId:string
  local:boolean
  fallback?:()=>Promise<void>
  pc: RTCPeerConnection
  control: RTCDataChannel
  motion: RTCDataChannel
  transfer: DesktopTransfer
  close: () => Promise<void>
}

export type DesktopLink=PeerLink | (Awaited<ReturnType<typeof desktopStream>> & {resumeId:string;transfer:DesktopTransfer;close:()=>Promise<void>})

function gather(pc: RTCPeerConnection, signal: AbortSignal, relayOnly:boolean, local=false, hasTurn=false): Promise<void> {
  if (pc.iceGatheringState === 'complete' || signal.aborted) return Promise.resolve()
  return new Promise(resolve => {
    // A non-trickle offer cannot acquire additional candidates after signing,
    // but waiting for every dead VPN/NIC interface to time out adds 4.5-7.5s.
    // Settle shortly after we observe the needed candidate class instead.
    let timer:ReturnType<typeof setTimeout>
    let settle:ReturnType<typeof setTimeout>|undefined
    let hasHost=false, hasSrflx=false, hasRelay=false
    const finish = () => {
      clearTimeout(timer)
      if (settle) clearTimeout(settle)
      pc.removeEventListener('icegatheringstatechange', change)
      pc.removeEventListener('icecandidate', onCandidate)
      signal.removeEventListener('abort', finish)
      resolve()
    }
    const scheduleSettle = (ms:number) => {
      if (settle) clearTimeout(settle)
      settle = setTimeout(finish, ms)
    }
    const onCandidate = (ev: RTCPeerConnectionIceEvent) => {
      const cand = ev.candidate?.candidate || ''
      if (!cand) { finish(); return }
      if (/\btyp host\b/.test(cand)) hasHost = true
      if (/\btyp (srflx|prflx)\b/.test(cand)) hasSrflx = true
      if (/\btyp relay\b/.test(cand)) hasRelay = true
      if (relayOnly) {
        if (hasRelay) scheduleSettle(120)
        return
      }
      if (local && hasHost) {
        scheduleSettle(80)
        return
      }
      if (hasSrflx && (!hasTurn || hasRelay)) {
        scheduleSettle(100)
      } else if (hasSrflx && hasTurn) {
        // Give TURN a brief grace window so relay fallback rides along in the signed SDP.
        scheduleSettle(240)
      } else if (hasRelay) {
        scheduleSettle(200)
      }
    }
    const change = () => { if (pc.iceGatheringState === 'complete') finish() }
    timer=setTimeout(()=>{
      const sdp=pc.localDescription?.sdp||''
      if(relayOnly ? / typ relay\b/.test(sdp) : (local ? / typ host\b/.test(sdp) : / typ (srflx|relay)\b/.test(sdp)))finish()
      else timer=setTimeout(finish,700)
    },1100)
    signal.addEventListener('abort', finish)
    pc.addEventListener('icegatheringstatechange', change)
    pc.addEventListener('icecandidate', onCandidate)
  })
}

export async function connectDesktop(code: string, run: ActiveRunInfo | undefined, signal: AbortSignal,
  attach: (link: DesktopLink) => void, relayOnly = false, resume='', preferStream=false, approval?: ApprovalItem) {
  const {key,nonce,stream,stream_start:separateStart,ice:configured,resume:supported,servers:preSignedServers,servers_proof:preSignedProof} = await credentials(code,signal)
  if(resume&&!supported)throw new Error('电脑端不支持恢复原连接，请手动重新连接')
  const resumeId=supported?(resume||nonce):''
  const continuity=resume?['resume',resume]:[]
  const run_id = approval?.run_id || run?.run_id || '', ticket = approval?.id || run?.assistance?.id || ''
  const proof=(...parts:string[])=>sign(key,nonce,...parts)
  let pushSeq = 0
  const CHUNK_BYTES = 3 * 1024 * 1024
  const transfer: DesktopTransfer = {
    async pushClipboard(text, paste = false) {
      const seq = ++pushSeq
      const digest = await sha256Hex(text)
      return post('clipboard/push', {
        nonce, text, seq, paste,
        proof: await proof('clipboard-push', String(seq), paste ? '1' : '0', digest),
      }, signal)
    },
    async fetchClipboardText(version) {
      return post('clipboard/text', {
        nonce, version,
        proof: await proof('clipboard-text', String(version)),
      }, signal)
    },
    async downloadClipboardItem(itemId, version, totalSize, fallbackName, onProgress) {
      const chunks: BlobPart[] = []
      let offset = 0
      let total = totalSize
      let name = fallbackName
      let mime = 'application/octet-stream'
      const baseUrl = resolveApiBase()
      const pin = getStoredPin()
      while (true) {
        signal.throwIfAborted()
        const body = JSON.stringify({
          nonce, item_id: itemId, version, offset, length: CHUNK_BYTES,
          proof: await proof('clipboard-download', itemId, String(version), String(offset)),
        })
        const res = await fetch(`${baseUrl}/api/remote/clipboard/download`, {
          method: 'POST', signal, cache: 'no-store', redirect: 'error',
          headers: { 'Content-Type': 'application/json', ...(pin ? { 'X-AutoForge-Pin': pin } : {}) },
          body,
        })
        if (!res.ok) {
          let detail = `下载失败 (${res.status})`
          try { const j = await res.json(); if (j?.detail) detail = j.detail } catch { /* ignore */ }
          throw new Error(detail)
        }
        const headerName = res.headers.get('X-File-Name')
        if (headerName) { try { name = decodeURIComponent(headerName) } catch { name = headerName } }
        const headerSize = Number(res.headers.get('X-File-Size') || '0')
        if (headerSize > 0) total = headerSize
        mime = res.headers.get('Content-Type') || mime
        const buf = await res.arrayBuffer()
        chunks.push(buf)
        offset += buf.byteLength
        if (total > 0) onProgress?.(Math.min(100, Math.round((offset / total) * 100)))
        if (!buf.byteLength || (total > 0 && offset >= total)) break
      }
      onProgress?.(100)
      return { blob: new Blob(chunks, { type: mime }), name }
    },
    async uploadFiles(files, paste = false, onProgress) {
      const baseUrl = resolveApiBase()
      const pin = getStoredPin()
      const totalAll = Math.max(1, files.reduce((s, f) => s + Math.max(1, f.size), 0))
      let sentAll = 0
      const uploadIds: string[] = []
      for (const file of files) {
        signal.throwIfAborted()
        const uploadId = hex(crypto.getRandomValues(new Uint8Array(10)))
        const total = file.size
        let offset = 0
        do {
          signal.throwIfAborted()
          const slice = file.slice(offset, offset + CHUNK_BYTES)
          const buf = new Uint8Array(await slice.arrayBuffer())
          const done = offset + buf.byteLength >= total
          const digest = await sha256Hex(buf)
          const p = await proof('file-upload', uploadId, String(offset), digest)
          const res = await fetch(`${baseUrl}/api/remote/files/upload`, {
            method: 'POST', signal, cache: 'no-store', redirect: 'error',
            headers: {
              'Content-Type': 'application/octet-stream',
              ...(pin ? { 'X-AutoForge-Pin': pin } : {}),
              'X-Remote-Nonce': nonce,
              'X-Remote-Proof': p,
              'X-Upload-Id': uploadId,
              'X-File-Name': encodeURIComponent(file.name || 'file'),
              'X-Upload-Offset': String(offset),
              'X-Upload-Total': String(total),
              'X-Upload-Done': done ? '1' : '0',
            },
            body: buf,
          })
          if (!res.ok) {
            let detail = `上传失败 (${res.status})`
            try { const j = await res.json(); if (j?.detail) detail = j.detail } catch { /* ignore */ }
            throw new Error(detail)
          }
          offset += buf.byteLength
          sentAll += Math.max(done && total === 0 ? 1 : 0, buf.byteLength)
          onProgress?.(Math.min(99, Math.round((sentAll / totalAll) * 100)), file.name)
        } while (offset < total)
        uploadIds.push(uploadId)
      }
      const res = await post<{ ok: boolean; files: { name: string; size: number }[]; folder: string; clipboard_copied: boolean; pasted: boolean; version: number }>(
        'files/finalize',
        {
          nonce, upload_ids: uploadIds, copy_to_clipboard: true, paste,
          proof: await proof('file-finalize', uploadIds.join(','), paste ? '1' : '0'),
        },
        signal,
      )
      onProgress?.(100, files[files.length - 1]?.name || '')
      return res
    },
    async switchMonitor(index) {
      return post('monitor', { nonce, index, proof: await proof('monitor', String(index)) }, signal)
    },
    async listWindows() {
      return post('windows', { nonce, proof: await proof('windows') }, signal)
    },
    async focusWindow(hwnd, showDesktop = false) {
      return post('windows/focus', {
        nonce, hwnd, show_desktop: showDesktop,
        proof: await proof('window-focus', String(hwnd), showDesktop ? '1' : '0'),
      }, signal)
    },
  }
  let servers:RTCIceServer[]=[]
  const canStream=!!stream && !relayOnly
  let directStream=canStream&&(preferStream||!globalThis.RTCPeerConnection)
  if(!directStream&&configured!==false){
    if(preSignedServers&&preSignedProof&&preSignedProof===await proof('servers',preSignedServers)){
      servers=JSON.parse(preSignedServers)
    }else{
      const body={nonce,proof:await proof('ice')}
      const ice=await readRemote(signal,s=>post<{payload:string;proof:string}>('ice',body,s)).catch(e=>{
        if(signal.aborted||!canStream||!transientRemoteError(e))throw e
        return null
      })
      if(ice){
        if(ice.proof!==await proof('servers',ice.payload))throw new Error('无法确认电脑身份')
        servers=JSON.parse(ice.payload)
      }else directStream=true
    }
  }
  signal.throwIfAborted()
  const endpoint=new URL(resolveApiBase()||'/',location.href)
  const relayed=isRelayEndpoint(endpoint.pathname)
  const local=!relayed && /^(localhost|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|\[::1\])/.test(endpoint.hostname)
  // Older Go hubs intercept HTTP requests to the socket path.
  const separatePath=relayed&&separateStart
  let pc:RTCPeerConnection|undefined
  let control:RTCDataChannel|undefined
  let motion:RTCDataChannel|undefined
  let closing: Promise<void> | null = null
  let switched=false
  const close = () => {
    if (!closing) {
      try {
        if (!switched && control?.readyState === 'open') control.send(JSON.stringify({op:'close'}))
      } catch { /* The signed close also works if the media route is gone. */ }
      pc?.close()
      closing = proof('close').then(proof => req<void>('/api/remote/close',{
        method:'POST', body:JSON.stringify({nonce,proof}), keepalive:true, redirect:'error',
        signal:AbortSignal.timeout(5000),
      })).catch(()=>{})
    }
    return closing
  }
  async function startStream(upgrade=false){
    if(switched||signal.aborted)return
    switched=true
    if(pc){
      pc.onconnectionstatechange=pc.ontrack=null
      if(control)control.onclose=control.onmessage=null
      if(motion)motion.onclose=null
    }
    const connection=await desktopStream(nonce,proof,signal)
    signal.throwIfAborted()
    attach({...connection,close,resumeId,transfer,async start(render,fail){
      let path=separatePath?'stream/start':'stream'
      try{
        const body={
          nonce,run_id,ticket,upgrade,resume,proof:upgrade?await proof('fallback'):await proof('stream',run_id,ticket,...continuity),
        }
        const claim=()=>post<{proof:string}>(path,body,signal)
        const response=await claim().catch(e=>{
          // Some proxies allow only the legacy route. Try it with the same
          // single-use proof only after an explicit route rejection.
          if(!separatePath||signal.aborted||![404,405].includes(e.status))throw e
          path='stream'
          return claim()
        })
        if(response.proof!==await proof('stream-ready'))throw new Error('无法确认电脑身份')
        pc?.close()
        if(!signal.aborted)await connection.start(render,fail)
      }catch(e:any){
        const message=relayed&&path==='stream'&&e instanceof TypeError
          ? '中继无法建立桌面连接，请检查网络并更新电脑端或云中继。'
          : e.message||'无法连接兼容通道'
        if(!signal.aborted)fail(message,transientRemoteError(e)||upgrade&&e.status===409)
      }
    }})
  }
  try {
    if(directStream||(canStream&&!local&&!servers.length)){
      await startStream()
      return
    }
    try{
      pc = new RTCPeerConnection({iceServers:servers,bundlePolicy:'max-bundle',
        iceTransportPolicy:relayOnly?'relay':'all'})
      control = pc.createDataChannel('control')
      motion = pc.createDataChannel('motion',{ordered:false,maxRetransmits:0})
      pc.addTransceiver('video',{direction:'recvonly'})
      await pc.setLocalDescription(await pc.createOffer())
    }catch(e){
      if(canStream&&!signal.aborted)return await startStream()
      throw e
    }
    signal.throwIfAborted()
    const current:PeerLink={kind:'rtc',pc,control,motion,transfer,close,local,resumeId}
    attach(current)
    const hasTurn = servers.some(s => Boolean(s.credential))
    await gather(pc,signal,relayOnly,local,hasTurn)
    signal.throwIfAborted()
    const sdp = pc.localDescription!.sdp
    if(relayOnly&&!/ typ relay\b/.test(sdp))throw new Error('未连上视频中继，请取消仅用中继，或检查电脑端 TURN 设置')
    if(!sdp.includes('a=candidate:')){
      if(canStream)return await startStream()
      throw new Error('未找到可用的视频连接，请检查网络后重试')
    }
    const answer = await post<{sdp:string; proof:string}>('offer',{
      nonce,run_id,ticket,sdp,resume,proof:await proof('offer',run_id,ticket,sdp,...continuity),
    },signal)
    if (answer.proof !== await proof('answer',answer.sdp)) throw new Error('连接应答校验失败')
    signal.throwIfAborted()
    if(canStream)current.fallback=()=>startStream(true)
    try{
      await pc.setRemoteDescription({type:'answer',sdp:answer.sdp})
    }catch(error){
      if(!canStream)throw error
      await startStream(true)
    }
  } catch (e) {
    void close()
    throw e
  }
}
