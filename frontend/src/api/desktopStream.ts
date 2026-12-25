import { getStoredPin, resolveApiBase } from './connection'
import {
  buildPollAckFields,
  deriveAesGcmKeyFromSign,
  drawTiles,
  encryptInputBatch,
  validTiles,
} from './remoteTransport'
import { createSessionFrameDecoder } from './remote/frameDecoder'
import { supportsWebCodecsH264, WebCodecsH264Decoder } from './remote/h264Decoder'
import type { RemoteCursorInfo } from '../types'

export { drawTiles }

export type ClipboardFileItem = { id:string; name:string; size:number }
export type ClipboardImageItem = { id:string; width:number; height:number }
export type DesktopSample = {
  tick:number; control?:boolean; keyboard:boolean; batch_text?:boolean; shortcuts:boolean; middle:boolean
  smooth_scroll?:boolean; file_transfer?:boolean; monitors?:number; monitor?:number
  trust_mode?:'permanent'|'session'|'timed'; paused?:boolean
  remote_cursors?:RemoteCursorInfo[]
  desktop_width?:number; desktop_height?:number
  x?:number; y?:number; local_pointer?:boolean; pointer_seq?:number
  image?:number; inline_ack?:boolean; profile?:'clear'|'balanced'|'economy'|'preview'|'thumb'|'micro'
  partial?:boolean; base?:number; patch?:[number,number]; atlas?:boolean; tiles?:number[]
  codec?:'h264'; avc?:string; keyframe?:boolean; w?:number; h?:number; enc?:string
  frame_ms?:number; local_busy?:boolean; text_ack?:{seq:number;status:string}
  unavailable?:boolean; floor?:boolean
  clipboard_version?:number; clipboard_self?:boolean
  clipboard_kind?:'empty'|'text'|'files'|'image'
  clipboard_files?:ClipboardFileItem[]
  clipboard_image?:ClipboardImageItem
  clipboard_result?:{seq:number;status:string;text?:string}
}
type Ack={frame:number;tick:number;profile:string;idle:boolean;partial:boolean;local_pointer:boolean;atlas?:boolean}
type Message=Partial<Ack>&{op:string;reuse?:boolean;auto?:boolean;pipeline?:boolean;h264?:boolean;keyframe?:boolean}
type Receive=(bitmap:ImageBitmap|null,data:DesktopSample,network:string,bytes:number)=>void
type Fail=(message:string,recover?:boolean)=>void
type Sign=(...parts:string[])=>Promise<string>
// Authenticated binary frames use a distinct key for each direction. Counters
// never reset when a proxy drops the WebSocket and the session resumes on HTTP.
export async function desktopStream(nonce:string,sign:Sign,signal:AbortSignal) {
  const [videoRawHex,video,input,h264Ok]=await Promise.all([
    sign('frames'),
    deriveAesGcmKeyFromSign(sign,'frames','decrypt'),
    deriveAesGcmKeyFromSign(sign,'inputs','encrypt'),
    supportsWebCodecsH264(),
  ])
  signal.throwIfAborted()
  const decoder = createSessionFrameDecoder(videoRawHex, video)
  let h264Enabled = h264Ok
  let needKeyframe = false
  let pendingH264Meta: { meta: DesktopSample; encTag: string } | null = null
  const h264Decoder = h264Ok
    ? new WebCodecsH264Decoder({
        onFrame(vf) {
          if (closed || polling) return
          const w = vf.displayWidth || vf.codedWidth || width
          const h = vf.displayHeight || vf.codedHeight || height
          if (w && h) { width = w; height = h }
          const snap = pendingH264Meta
          if (!snap) return
          const cloned = vf.clone()
          void createImageBitmap(cloned).then((bmp) => {
            try {
              if (!closed && !polling) {
                render(bmp, { ...snap.meta, patch: undefined, tiles: undefined }, snap.encTag, bytes)
              }
            } finally {
              bmp.close()
            }
          }).catch(() => {}).finally(() => cloned.close())
        },
        onNeedKeyframe() { needKeyframe = true },
        onFallbackToJpeg() { h264Enabled = false },
      })
    : null
  const base=new URL(resolveApiBase()+'/api/remote/',location.href)
  const pin=getStoredPin()
  let ws:WebSocket|undefined
  let closed=false, polling=false, sending=false
  let index=0, sent=0, received=0, count=0, fps=0, measured=0
  let profile='balanced', lastImage=0, idle=false, inlineAck=false, partial=false, atlas=false, bytes=0
  let width=0, height=0, slow=0, lastDisplay=0, healthySince=0
  let heartbeat:Ack|undefined
  let latestAck:Ack|undefined
  let retry=0, timeout=0
  let render:Receive, fail:Fail
  let queue:Message[]=[]
  const stop=()=>{
    closed=true
    clearTimeout(timeout)
    clearTimeout(retry)
    queue=[]
    decoder.dispose()
    h264Decoder?.close()
    ws?.close()
  }
  const discard=()=>{queue=[];heartbeat=latestAck=undefined}
  window.addEventListener('offline',discard)
  signal.addEventListener('abort',()=>{
    window.removeEventListener('offline',discard)
    stop()
  },{once:true})

  async function post(path:string,body:BodyInit,type:string){
    const controller=new AbortController()
    const cancel=()=>controller.abort()
    const limit=setTimeout(cancel,2500)
    signal.addEventListener('abort',cancel,{once:true})
    try{
      const response=await fetch(new URL(path,base),{
        method:'POST',body,signal:controller.signal,cache:'no-store',redirect:'error',
        headers:{'Content-Type':type,'X-AutoForge-Pin':pin},
      })
      if(response.status===409)throw new Error('ended')
      if([401,403].includes(response.status))throw new Error('denied')
      if(!response.ok)throw new Error('network')
      return await response.arrayBuffer()
    }finally{
      clearTimeout(limit)
      signal.removeEventListener('abort',cancel)
    }
  }

  async function display(raw:ArrayBuffer,socket=false){
    if(closed||(socket&&polling))return
    bytes+=raw.byteLength
    const decoded=await decoder.decode(raw,received,lastImage)
    if(!decoded)return
    const {frameNo:frame,meta,bitmap:image,h264Buf,skipBitmap}=decoded
    try{
      if(meta.unavailable){
        if(closed||(socket&&polling)||frame<=received)return
        received=frame
        lastImage=0
        lastDisplay=healthySince=0
        inlineAck=!!meta.inline_ack
        render(null,meta,'等待电脑桌面',bytes)
        return
      }
      if(meta.codec==='h264'){
        if(closed||(socket&&polling)||frame<=received)return
        inlineAck=!!meta.inline_ack
        partial=!!meta.partial
        atlas=partial&&!!meta.atlas
        received=frame
        if(meta.w&&meta.h){width=meta.w;height=meta.h}
        if(h264Buf&&h264Buf.byteLength){
          lastImage=meta.image||frame
          count++
          const now=performance.now()
          const elapsed=now-measured
          lastDisplay=now
          if(elapsed>=1500){
            fps=Math.round(1000*count/elapsed)
            measured=now
            count=0
          }
          const encSuffix = meta.enc ? `(${meta.enc.toUpperCase()})` : ''
          const tag = meta.floor ? ' · 省流保底' : ''
          const encTag = `WS·H264${encSuffix} · ${width}×${height}${fps ? ' · ' + fps + ' fps' : ''}${tag}`
          pendingH264Meta = { meta, encTag }
          h264Decoder?.decode(new Uint8Array(h264Buf), { avc: meta.avc, keyframe: meta.keyframe, w: meta.w, h: meta.h })
        }else{
          const tag = meta.floor ? ' · 省流保底' : ''
          render(null, meta, `WS·H264 · ${width}×${height}${fps ? ' · ' + fps + ' fps' : ''}${tag}`, bytes)
        }
        return
      }
      if(skipBitmap)return
      if(closed||(socket&&polling)||frame<=received)return
      // Decrypt and decode ran off-main-thread in Web Worker. Re-check exact base
      // at presentation time, including after a WebSocket-to-HTTP switch.
      if(meta.tiles){
        if(!image||meta.patch||!meta.image||meta.base!==lastImage||!validTiles(image,meta.tiles,width,height))return
      }else if(meta.patch){
        const [x,y]=meta.patch
        if(!image||!meta.image||meta.base!==lastImage||!Number.isInteger(x)||!Number.isInteger(y)
          ||x<0||y<0||x+image.width>width||y+image.height>height)return
      }else if(image){
        width=image.width
        height=image.height
      }else if(lastImage!==meta.image)return
      inlineAck=!!meta.inline_ack
      partial=!!meta.partial
      atlas=partial&&!!meta.atlas
      if(image)lastImage=meta.image||0
      received=frame
      count++
      const now=performance.now()
      const elapsed=now-measured
      const gap=lastDisplay?now-lastDisplay:0
      lastDisplay=now
      // React before the 550 ms input pause. A single long download can
      // consume the whole frame budget, even with a good average fps.
      if(!idle&&gap){
        if(gap>215){
          healthySince=0
          if(gap>=420||++slow>=2){
            profile=gap<420&&profile==='clear'?'balanced':'economy'
            slow=0
          }
        }else{
          slow=0
          if(gap>145||meta.profile!==profile)healthySince=0
          else if(!healthySince)healthySince=now
          else if(now-healthySince>=4000){
            profile=profile==='economy'?'balanced':'clear'
            healthySince=0
          }
        }
      }
      if(elapsed>=1500){
        fps=Math.round(1000*count/elapsed)
        measured=now
        count=0
      }
      const tag = meta.floor ? ' · 省流保底' : ''
      render(image,meta,(polling?'HTTP':'WebSocket')+' · '+width+'×'+height+(fps?' · '+fps+' fps':'')+tag,bytes)
    }finally{image?.close()}
  }

  async function pull(){
    if(closed)return
    if(!navigator.onLine){retry=window.setTimeout(pull,350);return}
    const current=++index
    try{
      // Send only authenticated frame/quality metadata on the next pull.
      // Gestures, keys and pointer coordinates stay on the encrypted path.
      const ack=heartbeat
      heartbeat=undefined
      const fields=buildPollAckFields(ack)
      const proof=await sign('poll',String(current),...fields)
      if(closed)return
      const raw=await post('frame',JSON.stringify({nonce,index:current,proof,...ack}),'application/json')
      await display(raw)
      if(!closed)void pull()
    }catch(e:any){
      if(closed)return
      if(e.message==='ended')fail('电脑已结束连接，请检查设备授权',true)
      else if(e.message==='denied')fail('设备授权已失效，请检查绑定和访问口令')
      else if(e.name==='OperationError')fail('画面校验失败，已停止控制')
      else retry=window.setTimeout(pull,350)
    }
  }

  function useHttp(){
    if(closed||polling)return
    polling=true
    heartbeat=latestAck
    clearTimeout(timeout)
    ws?.close()
    void pull()
  }

  async function flush(){
    if(sending||closed||!queue.length)return
    sending=true
    const batch=queue
    queue=[]
    // POST /input may overtake the next /frame acknowledgement. Carry
    // the matching authenticated sample with the command, never re-date it.
    if(polling&&latestAck&&batch[0].tick===latestAck.tick&&batch[0].op!=='alive'){
      batch.unshift({op:'alive',reuse:true,...latestAck})
    }
    try{
      const packet=await encryptInputBatch(input,++sent,batch)
      if(closed)return
      if(!polling && ws?.readyState===WebSocket.OPEN)ws.send(packet)
      else await post('input',new Blob([nonce,packet]),'application/octet-stream')
    }catch(e:any){
      // A write may already have reached the desktop. Discard the whole
      // batch, including any pending motion. Never replay a key or click.
      queue=[]
      if(!closed && e.message==='ended')fail('电脑已结束连接，请检查设备授权',true)
      else if(!closed && e.message==='denied')fail('设备授权已失效，请检查绑定和访问口令')
      else if(!closed)useHttp()
    }finally{
      sending=false
      if(queue.length)void flush()
    }
  }
  function send(message:Message){
    if(closed||!navigator.onLine||queue.length>=112)return false
    const op=message.op
    if(op==='alive'){
      message.frame=received
      message.reuse=true
      message.partial=partial
      message.atlas=atlas
      message.pipeline=!polling
      if(!polling && h264Enabled) message.h264 = true
      if(!polling && needKeyframe){
        message.keyframe = true
        needKeyframe = false
      }
      message.profile=message.auto?profile:message.profile||'balanced'
      if(idle!==!!message.idle){
        idle=!!message.idle
        count=healthySince=slow=0
        measured=lastDisplay=performance.now()
      }
      if(inlineAck&&message.tick){
        latestAck={frame:received,tick:message.tick,profile:message.profile,idle,partial,atlas,local_pointer:!!message.local_pointer}
        if(polling){
          heartbeat=latestAck
          return true
        }
      }
    }
    if(['hover','move','alive','hold'].includes(op) && queue[queue.length-1]?.op===op)queue.pop()
    if(!polling && (ws?.bufferedAmount||0)>4096 && (op==='hover'||op==='move'))return false
    queue.push(message)
    queueMicrotask(flush)
    return true
  }
  async function start(onFrame:Receive,onError:Fail){
    render=onFrame
    fail=onError
    if(closed)return
    measured=lastDisplay=performance.now()
    // Try full-duplex binary WebSocket first, including over /d/{device_id} cloud relays.
    // Older relays without /api/remote/stream WS support gracefully fall back to HTTP via onclose/timeout.
    try{
      const proof=await sign('socket')
      if(closed)return
      const url=new URL('stream',base)
      url.protocol=base.protocol==='https:'?'wss:':'ws:'
      ws=new WebSocket(url)
      ws.binaryType='arraybuffer'
      ws.onopen=()=>ws?.send(JSON.stringify({nonce,proof}))
      // Patches can depend on the immediately preceding WS frame. Preserve
      // wire order across async decrypt/decode as well as presentation.
      let decoding=Promise.resolve()
      ws.onmessage=event=>{
        clearTimeout(timeout)
        if(!closed&&!polling){
          timeout=window.setTimeout(useHttp,2200)
          decoding=decoding.then(()=>display(event.data,true))
            .catch(()=>{if(!closed&&!polling)fail('桌面画面解码或校验失败')})
        }
      }
      ws.onclose=useHttp
      timeout=window.setTimeout(useHttp,2200)
    }catch{useHttp()}
  }
  return {kind:'stream' as const,send,start}
}
