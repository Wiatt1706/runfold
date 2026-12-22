import { useEffect, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import { AppWindow, Camera, CheckCircle2, ChevronUp, Crosshair, Download, FileUp, Hand, Image as ImageIcon, LoaderCircle, LockKeyhole, Monitor, MonitorSmartphone, PhoneOff, RefreshCw, ScanLine, ShieldCheck, X, XCircle } from 'lucide-react'
import { api } from '../../api/client'
import { DesktopDock, TouchLock, type SignalLevel } from './DesktopDock'
import { DesktopKeyboard } from './DesktopKeyboard'
import { DesktopMouse, PointerArrow } from './DesktopMouse'
import { PointerLoupe } from './PointerLoupe'
import { AssistCapsule } from './AssistCapsule'
import { TakeoverControls, TakeoverHeader } from './TakeoverControls'
import { useTakeover } from './useTakeover'
import { takeoverView } from './takeoverView'
import { captureDesktopPng, WindowSwitcherSheet } from './RemotePanels'
import { mouseArea, useDesktopPointer, type GripSize, type Handedness } from './useDesktopPointer'
import { useDesktopText } from './useDesktopText'
import { formatBytes, useDesktopClipboard } from './useDesktopClipboard'
import { useDesktopForeground } from './useDesktopForeground'
import { useDesktopDisplay } from './useDesktopDisplay'
import { useDesktopGestures } from './useDesktopGestures'
import { QrScannerModal } from './QrScannerModal'
import { isRelayEndpoint, resolveApiBase } from '../../api/connection'
import { DesktopQuality, type VideoProfile } from './desktopQuality'
import { readDesktopQr } from '../../utils/pairing'
import { drawTiles, type DesktopSample } from '../../api/desktopStream'
import { t } from '../../locale'
import { checkRun, deviceState, pairDevice, forgetDevice, requestPause, connectDesktop, transientRemoteError, type DesktopLink } from '../../api/remote'
import type { ActiveRunInfo, ApprovalItem, RemoteCursorInfo, RunLogEntry } from '../../types'
import { RemoteMultiplayerCursor } from '../ui/DeviceIdentityMark'
import { loadMobileIdentity } from './useMobileHost'
import './remote.css'

const center = {x:.5,y:.5}
const retryDelays=[0,500,1200,2500,5000,8000,12000]
const BG_GRACE_MS = 7000
export function RemoteDesktop({host,run,approval,logs,exit,paused,onResolved,initialCode,onPair}:{onPair:(raw?:string)=>void;host:string; run?:ActiveRunInfo; approval?:ApprovalItem; logs?:RunLogEntry[]; exit:()=>void; paused:()=>void; onResolved?:(approved:boolean,message?:string)=>void; initialCode?:string}) {
  const canvas=useRef<HTMLCanvasElement>(null)
  const [streaming,setStreaming]=useState(false)
  const quick=useRef((!run&&!initialCode)||(!!approval&&!initialCode))
  const video = useRef<HTMLVideoElement>(null)
  const viewport = useRef<HTMLDivElement>(null)
  const stage = useRef<HTMLDivElement>(null)
  const link = useRef<DesktopLink>()
  const request = useRef<AbortController>()
  const resumeId=useRef('')
  const attempts=useRef(0)
  const hadPicture=useRef(false)
  const unavailable=useRef(false)
  const preferStream=useRef(false)
  const seq = useRef(0), gesture = useRef(0), tick = useRef(0), frame = useRef(0)
  const tickAt=useRef(0)
  const freshness=useRef({frame:1100,tick:1100})
  const pcBusy=useRef(false)
  const [localBusy,setLocalBusy]=useState(false)
  const offlineAt=useRef(0)
  const display=useDesktopDisplay(viewport)
  const [mouse,setMouse]=useState(!approval)
  const [handedness,setHandedness]=useState<Handedness>(()=>{
    try{return localStorage.getItem('runfold_mouse_hand')==='left'?'left':'right'}catch{return 'right'}
  })
  const [grip,setGrip]=useState<GripSize>(()=>{
    try{
      const saved=localStorage.getItem('runfold_mouse_size')
      return saved==='compact'||saved==='large'?saved:'standard'
    }catch{return 'standard'}
  })
  const [windowSheet,setWindowSheet]=useState(false)
  const [monitors,setMonitors]=useState(1)
  const [monitorIdx,setMonitorIdx]=useState(0)
  const [peerCursors,setPeerCursors]=useState<RemoteCursorInfo[]>([])
  const [desktop,setDesktop]=useState({width:0,height:0})
  const [collapsed,setCollapsed]=useState(false)
  const [menu,setMenu]=useState(false)
  const [resting,setResting]=useState(false)
  const [mode,setMode]=useState<'auto'|'clear'|'economy'>(()=>{
    try{
      const value=localStorage.getItem('runfold_desktop_saver')
      return value==='1'?'economy':value==='clear'?'clear':'auto'
    }catch{return 'auto'}
  })
  // The connection callbacks live for the entire session.
  const preferences=useRef({resting,mode})
  preferences.current={resting,mode}
  const lastTouch=useRef(0)
  const activity=()=>{lastTouch.current=performance.now()}
  const [locked,setLocked]=useState(false)
  const field=useRef<HTMLInputElement>(null)
  const fileInput=useRef<HTMLInputElement>(null)
  const lagRef=useRef(40)
  const [signal,setSignal]=useState<SignalLevel>('good')
  const bgTimer=useRef(0)
  const pendingPos=useRef(false)
  const [syncPending,setSyncPending]=useState(false)
  const [stageLabel,setStageLabel]=useState('')
  const [online,setOnline]=useState(navigator.onLine)
  const [probe,setProbe]=useState(0)
  const probeRetries=useRef(0)
  const [probeFailed,setProbeFailed]=useState(false)
  const [interrupted,setInterrupted]=useState(false)
  const [state,setState] = useState<'idle'|'connecting'|'live'|'stale'|'waiting'|'recovering'|'resuming'|'ending'>('idle')
  const recovering=state==='recovering'||state==='resuming'
  const waiting=state==='waiting'
  const pausedView=recovering||waiting
  const task=approval?.approval_type==='remote_takeover'?approval:undefined
  const plan=task?.image_meta?.takeover
  const [error,setError] = useState('')
  const [code,setCode] = useState(initialCode||'')
  const [scanning,setScanning]=useState(false)
  const [scanned,setScanned]=useState(!!initialCode)
  const [legacy,setLegacy]=useState(!!initialCode)
  const [device,setDevice] = useState<Awaited<ReturnType<typeof deviceState>>>()
  const binding = device?.known ? device.binding : ''
  const [relayOnly,setRelayOnly] = useState(false)
  const needsPause = !approval && !!run && !run.assistance
  const {foreground,active:foregroundRef}=useDesktopForeground(immediate=>{
    if(!request.current)return
    cancel()
    text.pause()
    clearTimeout(bgTimer.current)
    if(immediate){
      fail('手机已切到后台，请返回后重新连接',true)
      return
    }
    // Brief grace keep-alive (~7s) lets users hop to SMS/WeChat for a code and
    // return instantaneously without renegotiating the session.
    bgTimer.current=window.setTimeout(()=>{
      bgTimer.current=0
      if(!foregroundRef.current&&request.current)fail('手机已切到后台，请返回后重新连接',true)
    },BG_GRACE_MS)
  })
  useEffect(()=>{
    if(foreground){
      clearTimeout(bgTimer.current)
      bgTimer.current=0
      setOnline(navigator.onLine)
    }
  },[foreground])
  useEffect(()=>()=>clearTimeout(bgTimer.current),[])
  useEffect(()=>{
    if(state!=='idle'||!online||!foreground) return
    const ctrl=new AbortController()
    setProbeFailed(false)
    // Enter during the tap on the desktop card, before waiting for the PC.
    if(quick.current&&!probeRetries.current)queueMicrotask(()=>{if(!ctrl.signal.aborted)void display.enter()})
    let retry:number
    function failed(transient:boolean){
      setProbeFailed(true)
      if(quick.current&&transient&&probeRetries.current<2){
        retry=window.setTimeout(()=>setProbe(n=>n+1),1500*2**probeRetries.current)
        probeRetries.current++
      }else{
        quick.current=false
        display.leave()
      }
    }
    const timer=setTimeout(()=>{ctrl.abort();failed(true)},12000)
    deviceState(ctrl.signal).then(d=>{
      if (!ctrl.signal.aborted&&foregroundRef.current) {
        setDevice(d)
        if(!d.known)setInterrupted(false)
        if(!d.turn)setRelayOnly(false)
        if(quick.current){
          quick.current=false
          if(d.known&&(d.direct||!!approval))void join(false,true)
          else display.leave()
        }
      }
    }).catch(e=>{if(!ctrl.signal.aborted)failed(transientRemoteError(e))})
      .finally(()=>clearTimeout(timer))
    return ()=>{clearTimeout(timer);clearTimeout(retry);ctrl.abort()}
  },[state,online,probe,foreground])
  useEffect(()=>{
    if(state!=='recovering'||!online||!foreground)return
    const timer=window.setTimeout(()=>{
      if(resumeId.current&&foregroundRef.current&&!request.current&&navigator.onLine){
        attempts.current++
        void join(false,true,true)
      }
    },retryDelays[attempts.current])
    return ()=>clearTimeout(timer)
  },[state,online,foreground])
  const [scale,setZoom] = useState<number|null>(1)
  const [pan,setPan] = useState(center)
  const [shortcuts,setShortcuts]=useState(false)
  const [middle,setMiddle]=useState(false)
  const [smoothScroll,setSmoothScroll]=useState(false)
  const [drag,setDrag] = useState(false)
  const [keyboard,setKeyboard] = useState(false)
  const [batchText,setBatchText]=useState(false)
  const [typing,setTyping] = useState(false)
  const control=useTakeover(task,online&&foreground,(approved,message)=>{
    void detach()
    onResolved?.(approved,message)
    exit()
  })
  const focused=!!task && !control.expanded && !pausedView
  const taskPad=focused && control.pad!=='off' && !typing
  const [size,setSize] = useState({width:0,height:0,viewWidth:0,viewHeight:0})
  const [network,setNetwork] = useState('正在测速')
  const [usage,setUsage]=useState('')
  function showUsage(bytes:number){
    if(bytes>0)setUsage(bytes<1000000?Math.ceil(bytes/1000)+' KB':(bytes/1000000).toFixed(1)+' MB')
  }
  const live = state === 'live'
  const visible = live || state === 'stale' || recovering || waiting
  const text=useDesktopText((op,extra)=>send(op,extra)?seq.current:0)
  const clipboard=useDesktopClipboard(
    version=>send('clipboard',{version})?seq.current:0,
    display.explain,
    ()=>link.current?.transfer,
    fresh,
  )
  const cover=size.width&&size.height
    ? Math.min(5,Math.max(1,size.viewWidth/size.width,size.viewHeight/size.height)):1
  const target=takeoverView(task?.image_meta,{...desktop,monitor:monitorIdx},size)
  const zoom=scale??(focused ? target?.zoom??1 : cover)
  const enabled=live&&!locked&&!localBusy&&!text.sending&&!control.checking
  const netState:'live'|'stale'|'busy'=localBusy?'busy':!live?'stale':'live'
  const showMouse=mouse&&!typing&&!locked
  // Leave room beyond all four desktop edges for the unscaled mouse.
  // Only the view may overscroll. Input coordinates remain in [0, 1].
  const bound=(v:number,view:number,fit:number)=>{
    if(!fit)return .5
    const over=Math.max(0,view/2-8)/(fit*zoom)
    return Math.max(-over,Math.min(1+over,v))
  }
  const anchor=focused && scale===null ? target?.center??center : pan
  const origin={x:bound(anchor.x,size.viewWidth,size.width),y:bound(anchor.y,size.viewHeight,size.height)}
  const area=mouseArea(size.viewWidth,size.viewHeight,!!run||!!approval,handedness,grip)
  const pointer=useDesktopPointer({...size,origin,zoom,dock:!collapsed&&!typing&&!resting,area,mouse:showMouse,handedness})
  const {point,cursor,move}=pointer
  const gestures=useDesktopGestures({
    middleClick,area,canView:visible&&!waiting&&!recovering&&!locked&&!resting,togglePrecision:()=>setDrag(v=>!v),
    live:enabled&&!resting,aimOnly:showMouse||taskPad,directDrag:!showMouse&&!taskPad,smoothScroll,lagMs:()=>lagRef.current,
    taskPad,onAim:()=>control.setPad('ready'),maxZoom:focused?16:5,
    zoom,pan:origin,pinCursor:showMouse&&!pointer.outside,precision:drag||taskPad,...size,point:()=>point.current,fresh,move,send,
    onPendingMove(){pendingPos.current=true;setSyncPending(true)},
    onBlocked(){
      display.explain(localBusy?'电脑端正在操作，指针可先移动，稍候点击':
        text.sending?'正在确认文字输入，稍候点击':
        '网络同步中，指针已可自由移动，画面恢复后点击生效')
    },
    press(right=false){gesture.current++;return send('down',{right})},
    view(z,p){if(z!==zoom||focused)setZoom(z);setPan(p)},
  })
  const {handlers,cancel,holding,isPinching}=gestures

  const hasTransferOverlay=!!(clipboard.retry||clipboard.incoming||clipboard.progress||clipboard.uploaded)
  useEffect(()=>{
    if(!foreground||!live||!clipboard.allowed||!clipboard.fileTransfer||!clipboard.sync)return
    const check=()=>{if(fresh()&&!pcBusy.current)void clipboard.syncPhone()}
    check()
    const timer=window.setInterval(check,1000)
    document.addEventListener('clipboardchange',check)
    window.addEventListener('focus',check)
    return ()=>{
      clearInterval(timer)
      document.removeEventListener('clipboardchange',check)
      window.removeEventListener('focus',check)
    }
  },[foreground,live,clipboard.allowed,clipboard.fileTransfer,clipboard.sync])
  // Auto-follow cursor when the soft keyboard shrinks the viewport so the
  // focused PC input box is never hidden behind the mobile keyboard.
  useEffect(()=>{
    if(!typing||!size.height||!size.viewHeight)return
    const p=point.current
    const screenY=size.viewHeight/2+(p.y-origin.y)*size.height*zoom
    if(screenY>size.viewHeight*.68||screenY<size.viewHeight*.12){
      setPan(prev=>({...prev,y:p.y}))
    }
  },[typing,size.viewHeight])
  useEffect(()=>{
    if(!live||focused||typing||menu||windowSheet||locked||hasTransferOverlay){setResting(false);return}
    activity()
    const timer=window.setInterval(()=>{
      if(!gestures.busy() && performance.now()-lastTouch.current>=5000)setResting(true)
    },250)
    return ()=>clearInterval(timer)
  },[live,focused,typing,menu,windowSheet,locked,hasTransferOverlay])

  // Resize or swap hands at an edge by moving the view, never the PC pointer.
  function fitGrip(hand:Handedness,next:GripSize){
    if(!showMouse||!size.width||!size.height)return
    const bounds=mouseArea(size.viewWidth,size.viewHeight,!!run||!!approval,hand,next)
    const fitAxis=(p:number,center:number,span:number,view:number,min:number,max:number)=>{
      const tip=view/2+(p-center)*span
      return center+(tip-Math.max(min,Math.min(max,tip)))/span
    }
    setPan({
      x:fitAxis(point.current.x,origin.x,size.width*zoom,size.viewWidth,bounds.left,bounds.right),
      y:fitAxis(point.current.y,origin.y,size.height*zoom,size.viewHeight,bounds.top,bounds.bottom),
    })
  }
  function chooseGrip(next:GripSize){
    fitGrip(handedness,next)
    setGrip(next)
    try{localStorage.setItem('runfold_mouse_size',next)}catch{/* session only */}
  }
  function toggleHandedness(){
    const next:Handedness=handedness==='right'?'left':'right'
    fitGrip(next,grip)
    setHandedness(next)
    try{localStorage.setItem('runfold_mouse_hand',next)}catch{/* ignore */}
    display.explain(next==='left'?'已切换为左手手柄':'已切换为右手手柄')
  }
  async function nextMonitor(){
    const transfer=link.current?.transfer
    if(!transfer||monitors<=1)return
    const next=(monitorIdx+1)%monitors
    try{
      const res=await transfer.switchMonitor(next)
      setMonitorIdx(res.monitor)
      setMonitors(res.monitors)
      display.explain(`已切换到屏幕 ${res.monitor+1}/${res.monitors}`)
    }catch(e:any){
      display.explain(e?.message||'切换屏幕失败')
    }
  }

  function pickFiles(){
    if(!clipboard.fileTransfer){
      display.explain('请在电脑「连接手机」中开启「剪贴板与文件互传」，旧版电脑需先更新')
      return
    }
    if(fileInput.current){
      fileInput.current.value=''
      fileInput.current.click()
    }
  }

  function chooseMode(next:typeof mode){
    const value=next
    setMode(value)
    try{localStorage.setItem('runfold_desktop_saver',value==='economy'?'1':value)}catch{/* Session only */}
    display.explain(value==='auto'?'已恢复自动画质':value==='clear'?'文字优先 · 弱网下帧率可能降低':'已开启省流模式')
  }

  function toggleKeyboard(){
    if(!keyboard){display.explain('电脑未授权键盘输入，请断开后在电脑「连接手机」中开启');return}
    if(typing){setTyping(false);return}
    // Keep focus within this tap, including on mobile WebKit.
    flushSync(()=>setTyping(true))
    field.current?.focus({preventScroll:true})
  }
  function fillScreen(){
    setZoom(null)
    setPan(point.current)
    setDrag(false)
  }
  function showTask(expanded:boolean){
    cancel()
    setLocked(false)
    control.setPad('off')
    control.setExpanded(expanded)
    setMenu(false)
    setResting(false)
    setDrag(false)
    setMouse(expanded)
    setZoom(expanded?1:null)
    setPan(center)
  }
  function middleClick(){
    if(!enabled||!middle||!fresh())return false
    gesture.current++
    return send('middle')
  }
  useEffect(()=>{
    if(!visible)setTyping(false)
  },[visible])

  function markStale(){
    // A second interruption must not uncover the pre-lock desktop.
    setState(current=>current==='waiting'?'waiting':'stale')
  }
  function fresh(){
    const now=performance.now()
    return foregroundRef.current && navigator.onLine && !document.hidden && !unavailable.current && !offlineAt.current && !!frame.current && !!tickAt.current &&
      now-frame.current<=freshness.current.frame && now-tickAt.current<=freshness.current.tick
  }
  function send(op:string, extra:object={}) {
    const motion=op==='move'||op==='hover'
    const current=link.current
    const cancelOp=op==='cancel'||op==='cancel_text'||op==='mod_up'
    const waitingHeartbeat=op==='alive'&&unavailable.current&&foregroundRef.current&&!document.hidden&&navigator.onLine
    if(!current || !tick.current || (!cancelOp && !waitingHeartbeat && !fresh()))return false
    if(!cancelOp&&op!=='alive'&&(pcBusy.current||text.busy()))return false
    const data={op,seq:++seq.current,gesture:gesture.current,tick:tick.current,...point.current,...extra}
    try {
      if(current.kind==='stream'){
        if(!current.send(data))return false
      }else{
        const channel=motion?current.motion:current.control
        if(channel.readyState!=='open'||(motion && channel.bufferedAmount>1024))return false
        channel.send(JSON.stringify(data))
      }
      return true
    } catch {
      if(!cancelOp)fail('连接中断，已停止操作。请重新连接。',true)
      return false
    }
  }
  function detach(keepView=false) {
    cancel()
    text.disconnect()
    clipboard.pause(!keepView)
    if(!keepView){
      pendingPos.current=false
      setSyncPending(false)
    }
    pcBusy.current=false
    setLocalBusy(false)
    if(!keepView){
      resumeId.current=''
      hadPicture.current=false
      display.leave()
    }
    const prev=link.current
    link.current=undefined
    request.current?.abort()
    request.current=undefined
    const el=video.current, target=canvas.current
    if(target){
      if(!keepView||!foregroundRef.current||unavailable.current)target.width=0
      else if(prev?.kind==='rtc'&&el&&el.readyState>=2){
        // Freeze one local frame only for foreground network recovery.
        target.width=el.videoWidth
        target.height=el.videoHeight
        target.getContext('2d',{alpha:false})?.drawImage(el,0,0)
        setStreaming(true)
      }
    }
    if(el)el.srcObject=null
    unavailable.current=false
    offlineAt.current=0
    tick.current=0
    tickAt.current=0
    frame.current=0
    return prev?.close()
  }
  function fail(message:string,recover=false) {
    if(link.current)setInterrupted(true)
    const retry=recover&&!!resumeId.current&&attempts.current<retryDelays.length
    if(retry&&(link.current?.kind==='stream'||!hadPicture.current))preferStream.current=true
    void detach(retry)
    setTyping(false)
    setMenu(false)
    setWindowSheet(false)
    setResting(false)
    setState(retry?'recovering':'idle')
    setError(/failed to fetch|load failed|networkerror|network request failed/i.test(message)
      ? '无法连接电脑，请检查网络和电脑端的连接地址。' : message)
  }
  function resize() {
    const box=stage.current
    const compat=link.current?.kind==='stream'
    const width=compat?canvas.current?.width:video.current?.videoWidth
    const height=compat?canvas.current?.height:video.current?.videoHeight
    if(!width || !height || !box)return
    const fit=Math.min(box.clientWidth/width,box.clientHeight/height)
    const next={width:width*fit,height:height*fit,viewWidth:box.clientWidth,viewHeight:box.clientHeight}
    // Encoding changes can round an edge by one pixel. Keep the original
    // projection and the active gesture unless the actual viewport moves.
    setSize(old=>old.viewWidth===next.viewWidth&&old.viewHeight===next.viewHeight&&
      Math.abs(old.width-next.width)<1.5&&Math.abs(old.height-next.height)<1.5?old:next)
  }
  useEffect(()=>{
    const vv=window.visualViewport, root=viewport.current
    if(!vv||!root)return
    const fit=()=>{
      if(vv.scale!==1)return
      root.style.height=vv.height+'px'
      root.style.setProperty('--visible-height',vv.height+'px')
      root.style.top=vv.offsetTop+'px'
      // Native fullscreen may force height:100% even with the soft keyboard up.
      const inset=Math.max(0,window.innerHeight-vv.height-vv.offsetTop)
      root.style.setProperty('--keyboard-inset',inset+'px')
    }
    fit()
    vv.addEventListener('resize',fit)
    vv.addEventListener('scroll',fit)
    return ()=>{
      vv.removeEventListener('resize',fit)
      vv.removeEventListener('scroll',fit)
    }
  },[])
  useEffect(()=>{
    const obs=new ResizeObserver(()=>{if(!isPinching())cancel();resize()})
    obs.observe(stage.current!)
    function lost(){
      setOnline(false)
      if(!request.current)return
      if(!link.current||!tick.current){fail('网络已断开，请在恢复后重新连接',true);return}
      gestures.suspend()
      text.pause()
      clipboard.pause()
      if(!offlineAt.current)offlineAt.current=performance.now()
      markStale()
    }
    function resume(){
      if(offlineAt.current)frame.current=0
      setOnline(navigator.onLine)
      setProbe(n=>n+1)
    }
    window.addEventListener('offline',lost)
    window.addEventListener('online',resume)
    window.addEventListener('blur',cancel)
    return ()=>{
      obs.disconnect()
      window.removeEventListener('offline',lost)
      window.removeEventListener('online',resume)
      window.removeEventListener('blur',cancel)
      void detach()
    }
  },[])

  async function join(pairOnly=false,alreadyExpanded=false,resuming=false) {
    if(request.current || !navigator.onLine || document.hidden || !foregroundRef.current)return
    quick.current=false
    if(!pairOnly&&!needsPause&&!alreadyExpanded)void display.enter()
    const secret=resuming?'':code.replace(/\s/g,'').toUpperCase()
    const ctrl=new AbortController()
    request.current=ctrl
    const {signal}=ctrl
    setState(resuming?'resuming':'connecting')
    setStageLabel(needsPause?'正在申请暂停…':'正在验证设备…')
    if(!resuming){
      attempts.current=0
      preferStream.current=false
      setMouse(!approval)
      setLocked(false)
      setCollapsed(false)
      setZoom(null)
      setPan(center)
      move(center)
    }
    setMenu(false)
    setError('')
    setDrag(false)
    setTyping(false)
    setUsage('')
    setNetwork('正在测速')
    const quality=new DesktopQuality()
    let connected=false, checking=false, currentProfile:VideoProfile|undefined
    const first=setTimeout(()=>fail('连接超时，请检查电脑是否在线或重新扫描最新地址',true),35000)
    signal.addEventListener('abort',()=>clearTimeout(first))
    try {
      if(pairOnly){
        await pairDevice(secret,signal)
        const next=await deviceState(signal)
        if(!signal.aborted){
          setCode('')
          setDevice(next)
          ctrl.abort()
          request.current=undefined
          setState('idle')
        }
        return
      }
      if(run && needsPause) {
        await requestPause(run.run_id,secret,signal)
        if(!signal.aborted) paused()
        return
      }
      let interruptedAt=0,resumeAfter=0,routeLostAt=0,switching=false
      const watchdog=setInterval(()=>{
        if(!connected||!foregroundRef.current)return
        const now=performance.now()
        if(unavailable.current&&!offlineAt.current&&!interruptedAt&&now-tickAt.current<1800)return
        if(holding()&&now-Math.min(frame.current,tickAt.current)>550)cancel()
        if(offlineAt.current||interruptedAt||!fresh()){
          gestures.suspend()
          text.pause()
          setSignal('poor')
          markStale()
          const silence=now-(offlineAt.current||interruptedAt||(unavailable.current?tickAt.current:Math.min(tickAt.current,frame.current)))
          if(silence>12000)fail('长时间未收到画面，已停止控制。请重新连接。',true)
          // A closed data channel cannot recover. Give the last heartbeat
          // time to expire on the PC before claiming the signed fallback.
          else if((routeLostAt ? now-routeLostAt>1500 : silence>4300)&&navigator.onLine&&!document.hidden)fallback(true)
        }
      },100)
      signal.addEventListener('abort',()=>clearInterval(watchdog),{once:true})
      function sample(data:DesktopSample){
        if(signal.aborted||!foregroundRef.current||!navigator.onLine||document.hidden)return
        if(offlineAt.current){
          if(!data.unavailable&&frame.current<=offlineAt.current)return
          offlineAt.current=0
        }
        // An attached link can still be awaiting the signed session POST.
        // Resume only after the desktop has sent authenticated data.
        if(link.current)resumeId.current=link.current.resumeId
        tick.current=data.tick
        tickAt.current=performance.now()
        if(data.unavailable){
          if(!unavailable.current){
            unavailable.current=true
            frame.current=0
            cancel()
            text.disconnect()
            clipboard.pause()
            setTyping(false)
            setResting(false)
            setMenu(false)
          }
          interruptedAt=resumeAfter=0
          if(send('alive',{idle:true,profile:'balanced'})){
            clearTimeout(first)
            attempts.current=0
            connected=true
            setCode('')
            setState('waiting')
          }
          return
        }
        if(unavailable.current){
          unavailable.current=false
          // RTC video and control arrive independently. Wait for a rendered
          // video frame after the desktop reports it can capture again.
          if(link.current?.kind==='rtc'){
            interruptedAt=resumeAfter=tickAt.current
            frame.current=0
            return
          }
        }
        const limit=Math.max(900,Math.min(1400,data.frame_ms||900))
        freshness.current={frame:limit,tick:link.current?.kind==='stream'?limit:900}
        if(link.current?.kind==='stream'){
          lagRef.current=limit>=800?250:Math.max(90,lagRef.current)
        }
        text.ack(data.text_ack)
        if(pcBusy.current!==!!data.local_busy){
          pcBusy.current=!!data.local_busy
          setLocalBusy(pcBusy.current)
          if(pcBusy.current){cancel();text.pause()}
        }
        if(interruptedAt && frame.current<=resumeAfter){tickAt.current=0;return}
        if(!fresh())return
        interruptedAt=resumeAfter=0
        const {resting:idle,mode}=preferences.current
        const profile=mode==='auto'?quality.profile:mode
        const turnDelta=link.current?.kind==='rtc'?quality.takeTurnBytesDelta():0
        const mobId = loadMobileIdentity()
        const identity = { label: mobId.deviceName, color: mobId.color, logo: mobId.logo, device_kind: 'mobile' }
        if(!send('alive',turnDelta>0?{low:profile!=='clear',profile,idle,auto:mode==='auto',local_pointer:!!data.local_pointer,turn_bytes_delta:turnDelta,identity}:{low:profile!=='clear',profile,idle,auto:mode==='auto',local_pointer:!!data.local_pointer,identity}))return
        if(Array.isArray(data.remote_cursors)){
          setPeerCursors(data.remote_cursors.filter(c=>!c.self))
        }
        setKeyboard(!!data.keyboard)
        setBatchText(!!data.batch_text)
        setShortcuts(!!data.shortcuts)
        setMiddle(!!data.middle)
        setSmoothScroll(!!data.smooth_scroll)
        if(data.monitors!==undefined)setMonitors(data.monitors)
        if(data.monitor!==undefined)setMonitorIdx(data.monitor)
        if(task && data.desktop_width && data.desktop_height){
          const width=data.desktop_width,height=data.desktop_height
          setDesktop(prev=>prev.width===width&&prev.height===height?prev:{width,height})
        }
        setSignal(lagRef.current>=220?'poor':lagRef.current>=95?'fair':'good')
        currentProfile=(data.profile==='clear'||data.profile==='balanced'||data.profile==='economy')?data.profile:undefined
        if(!hadPicture.current){
          hadPicture.current=true
          pointer.seed(data)
          setPan(point.current)
        }
        if(!connected){
          clearTimeout(first)
          attempts.current=0
          connected=true
          setCode('')
          resize()
        }
        clipboard.sample(data,pcBusy.current||holding()||text.busy())
        setState('live')
        if(pendingPos.current&&!pcBusy.current&&!holding()&&!text.busy()){
          if(send('position')){
            pendingPos.current=false
            setSyncPending(false)
            gestures.emitPulse('synced')
          }
        }
        if(holding())send('hold')
      }
      function fallback(stalled=false){
        const current=link.current
        if(signal.aborted||switching||(connected&&!stalled)||current?.kind!=='rtc'||!current.fallback)return false
        const upgrade=current.fallback
        current.fallback=undefined
        switching=true
        text.pause()
        // Keep the original stall deadline while the HTTPS handshake is
        // in flight. Clearing tickAt alone would measure from page load.
        if(connected&&!interruptedAt)interruptedAt=unavailable.current?tickAt.current:Math.min(tickAt.current,frame.current)
        cancel()
        tickAt.current=0
        if(connected)markStale()
        void upgrade().catch(e=>{if(!signal.aborted)fail(e.message||'兼容通道连接失败',transientRemoteError(e))})
        return true
      }
      await connectDesktop(secret,run,signal,current=>{
        if(signal.aborted)return
        link.current=current
        const el=video.current!
        if(current.kind==='stream'){
          setStageLabel('正在连接加密兼容通道…')
          // Keep the last video frame visible until a decoded replacement
          // can be presented. Inputs remain paused while the route changes.
          const target=canvas.current!
          const ctx=target.getContext('2d',{alpha:false})!
          let lastReport=0, presented=false
          void current.start((image,data,network,bytes)=>{
            if(signal.aborted||link.current!==current)return
            if(image&&data.tiles){
              drawTiles(ctx,image,data.tiles)
            }else if(image&&data.patch){
              ctx.drawImage(image,data.patch[0],data.patch[1])
            }else if(image){
              if(target.width!==image.width||target.height!==image.height){
                target.width=image.width
                target.height=image.height
                resize()
              }
              ctx.drawImage(image,0,0)
              if(!presented){
                presented=true
                setStreaming(true)
                el.srcObject=null
              }
            }
            if(data.unavailable){
              sample(data)
              return
            }
            const prevFrame=frame.current
            frame.current=performance.now()
            if(prevFrame){
              const gap=frame.current-prevFrame
              if(gap>0&&gap<1200)lagRef.current=lagRef.current*.7+gap*.3
            }
            if(!lastReport||frame.current-lastReport>=750){
              lastReport=frame.current
              setNetwork(network)
              showUsage(quality.bytes+bytes)
            }
            sample(data)
          },(message,recover)=>{if(!signal.aborted&&link.current===current)fail(message,recover)})
          return
        }
        setStageLabel(relayOnly?'正在连接视频中继…':'正在建立视频连接…')
        const {pc,control,motion}=current
        if(!current.local)quality.profile='balanced'
        let frameId=0, lastTime=0
        const active=()=>!signal.aborted&&!switching&&!routeLostAt&&link.current===current
        const routeLost=()=>{
          if(!active())return
          if(!connected&&fallback())return
          if(!connected||!current.fallback){
            fail('视频连接已中断，请检查网络后重新连接',true)
            return
          }
          routeLostAt=performance.now()
          if(!interruptedAt)interruptedAt=routeLostAt
          tickAt.current=0
          cancel()
          markStale()
        }
        pc.ontrack=({track,receiver})=>{
          if(!active())return
          // Prefer a recent desktop frame over smoothing out playback.
          try{if('jitterBufferTarget' in receiver)receiver.jitterBufferTarget=0}catch{/* Older WebViews */}
          setStageLabel('正在接收首帧…')
          el.srcObject=new MediaStream([track])
          void el.play().catch(()=>{if(active()&&!fallback())fail('无法播放桌面画面，请检查浏览器权限')})
          const rendered=()=>{
            if(!active())return
            if(!frame.current)setStreaming(false)
            frame.current=performance.now()
            frameId=el.requestVideoFrameCallback(rendered)
          }
          if(typeof el.requestVideoFrameCallback==='function') frameId=el.requestVideoFrameCallback(rendered)
        }
        pc.onconnectionstatechange=()=>{
          if(!active())return
          if(pc.connectionState==='disconnected' && connected){
            gestures.suspend()
            text.pause()
            tickAt.current=0
            resumeAfter=0
            if(!interruptedAt)interruptedAt=performance.now()
            markStale()
          }else if(pc.connectionState==='connected' && interruptedAt){
            resumeAfter=performance.now()
          }else if(['failed','closed'].includes(pc.connectionState)){
            routeLost()
          }
        }
        pc.oniceconnectionstatechange=()=>{
          if(!active())return
          if(pc.iceConnectionState==='failed')routeLost()
        }
        control.onclose=motion.onclose=routeLost
        control.onmessage=event=>{
          if(!active()||pc.connectionState==='disconnected')return
          if(interruptedAt && (pc.connectionState!=='connected'||!resumeAfter))return
          if(!frameId && el.currentTime!==lastTime && el.readyState>=2){
            if(!frame.current)setStreaming(false)
            lastTime=el.currentTime
            frame.current=performance.now()
          }
          sample(JSON.parse(event.data))
        }
        const monitor=setInterval(async()=>{
          if(!connected || unavailable.current || !active() || checking || preferences.current.resting) return
          checking=true
          const stats=await pc.getStats().catch(()=>null)
          checking=false
          if(!stats || !active())return
          const label=quality.measure(stats,control.bufferedAmount+current.motion.bufferedAmount,currentProfile)
          const rttMatch=label.match(/(\d+)\s*ms/)
          if(rttMatch)lagRef.current=Math.max(25,Number(rttMatch[1]))
          else lagRef.current=current.local?30:110
          setNetwork(label)
          showUsage(quality.bytes)
        },1500)
        signal.addEventListener('abort',()=>{
          clearInterval(monitor)
          if(frameId)el.cancelVideoFrameCallback(frameId)
        })
      },relayOnly,resuming?resumeId.current:'',preferStream.current,approval)
      if(link.current?.kind==='rtc'&&link.current.fallback&&!signal.aborted){
        const rtcWaitMs=(!link.current.local && !device?.turn)?2200:3500
        const timer=setTimeout(fallback,rtcWaitMs)
        signal.addEventListener('abort',()=>clearTimeout(timer),{once:true})
      }
    } catch(e:any) {
      if(!signal.aborted)fail(e.message||'无法连接电脑',transientRemoteError(e))
    }
  }

  async function finish(recheck:boolean, rejectApproval=false) {
    if(task && (recheck||rejectApproval)){
      if(control.checking||holding()||text.busy())return
      if(recheck&&(!enabled||!fresh()))return
      if(recheck&&plan?.resume==='manual'&&!window.confirm('确认已处理？电脑将直接继续，不再复查。'))return
      cancel()
      setMenu(false)
      await control.resolve(recheck)
      return
    }
    if(recheck && !approval && (!live || !fresh()))return
    setState('ending')
    await detach()
    try {
      if(approval && (recheck || rejectApproval)) {
        await api.resolveApproval(approval.id, {
          approved: recheck && !rejectApproval,
          text: recheck ? 'remote_takeover_done' : '',
          extra_vars: recheck ? { taken_over: true } : {},
        })
        onResolved?.(recheck && !rejectApproval)
      } else if(recheck && run) {
        await checkRun(run)
      }
      exit()
    } catch(e:any){setState('idle');setError(e.message)}
  }

  const assist=!!approval || (!!run?.assistance && !run.assistance.manual)
  const onlyAssist=!!device && !device.direct && (device.pairing || !!binding) && !run?.assistance && !approval
  const unsupported=!globalThis.crypto?.subtle?'请用 HTTPS 连接码打开移动工作台，或使用手机应用进行授权。':
    !globalThis.indexedDB?'当前浏览器缺少视频连接或本地密钥存储能力，请更换浏览器。':''
  const viaRelay = isRelayEndpoint(resolveApiBase())
  const ready=online && !unsupported && (!!binding || /^[A-HJ-NP-Z2-9]{20}$/.test(code.replace(/\s/g,'').toUpperCase()))
  return <div role="dialog" ref={viewport} aria-modal="true" aria-label="远程桌面" className="rf-remote"
    data-resting={resting} onPointerDownCapture={activity} onPointerUpCapture={activity}
    onPointerCancelCapture={activity} onKeyDownCapture={activity} data-live={visible} data-expanded={visible} data-typing={typing} data-assist={!!run||!!approval} data-dock-top={pointer.dockTop}
    data-focused={visible&&focused}>
    {visible&&focused&&task&&!typing&&<TakeoverHeader host={host} task={task} live={live} leave={()=>void finish(false)}/>}
    <div className="rf-remote-head">
      <MonitorSmartphone size={20} className="text-blue-700 shrink-0"/>
      <div className="flex-1 min-w-0">
        <h2 className="text-sm font-semibold truncate">{approval ? approval.title : host + ' · 主屏幕'}</h2>
        <p className="text-xs text-slate-500 truncate">
          {live ? ((showMouse ? '鼠标模式 · ' : '直触滑屏 · ') + network) : approval?.workflow_name || run?.workflow_name || (viaRelay ? t('云中继','Cloud relay') : t('远程桌面','Remote desktop'))}
        </p>
      </div>
      {visible && task && control.expanded && <button type="button" className="af-btn-ghost text-xs" onClick={()=>showTask(false)}>回到目标</button>}
      {visible && approval && plan?.resume!=='auto' && (
        <button disabled={!enabled} className="af-btn-primary text-xs shrink-0" onClick={()=>void finish(true)}>
          <CheckCircle2 size={14}/>{plan?.resume==='verify'?'交还并复查':'完成并继续'}
        </button>
      )}
      {visible && !approval && run && <button disabled={!live} className="af-btn-primary text-xs shrink-0" onClick={()=>void finish(true)}>{run.assistance?.retry?'交还并确认':'交还并复查'}</button>}
      <button aria-label="断开并关闭" disabled={state==='ending'} className="af-btn-ghost shrink-0" onClick={()=>void finish(false)}><X size={20}/></button>
    </div>
    <div className="rf-remote-body" data-view={visible}>
      <div className="rf-remote-stage" ref={stage} data-fit={zoom===1}
        style={focused&&visible?{'--task-aspect':Math.min(2.2,Math.max(.6,target?.aspect || (desktop.width&&desktop.height?desktop.width/desktop.height:16/9)))} as React.CSSProperties:undefined}
        {...handlers()}>
        <div className="rf-remote-picture" style={{width:size.width,height:size.height,
          transform:'translate3d('+((.5-origin.x)*size.width*zoom)+'px,'+((.5-origin.y)*size.height*zoom)+'px,0) scale('+zoom+')'}}>
          <video autoPlay playsInline muted ref={video} onResize={resize} hidden={streaming}/>
          <canvas ref={canvas} hidden={!streaming}/>
          {peerCursors.map(c => <RemoteMultiplayerCursor key={c.id} cursor={c} />)}
        </div>
        <div ref={cursor} className="rf-remote-cursor" hidden={pointer.outside||pausedView}>
          <PointerArrow pulse={gestures.pulse} netState={netState} syncPending={syncPending} arming={!!gestures.arming}/>
          <PointerLoupe active={visible&&!pausedView&&(gestures.hint==='fine'||(focused&&gestures.hint==='direct'))} streaming={streaming}
            videoRef={video} canvasRef={canvas} pointRef={point} pictureWidth={size.width*zoom}/>
          {visible&&!pausedView&&showMouse&&!resting&&<DesktopMouse gestures={gestures} enabled={enabled} netState={netState} syncPending={syncPending} handedness={handedness} middle={middle} precision={drag}/>}
        </div>
        {visible&&!task&&!pausedView&&!resting&&(run||approval)&&<AssistCapsule run={run} approval={approval} logs={logs}/>}
        {visible&&!pausedView&&showMouse&&!resting&&pointer.outside&&<button className="rf-find-mouse"
          onPointerDown={e=>e.stopPropagation()} onClick={()=>{cancel();setPan(point.current)}}>
          <Crosshair size={16}/>回到指针</button>}
        {pausedView?<div className="rf-remote-wait" data-private={waiting||!foreground} role="status">
          {waiting?<LockKeyhole size={28}/>:<LoaderCircle className="animate-spin" size={28}/>}
          <strong>{waiting?'电脑已锁屏或桌面暂不可用':!online?'等待网络恢复':
            `正在恢复连接 · ${attempts.current+(state==='recovering'?1:0)}/${retryDelays.length}`}</strong>
          <span>{waiting?'请在电脑端解锁，画面恢复后即可继续操作。':'已暂停输入，连接后将回到原视图'}</span>
          <button type="button" onClick={()=>void finish(false)}><PhoneOff size={16}/>断开连接</button>
        </div>:state==='stale' ? <div role="alert" className="rf-stale">画面已过期，暂停输入 · 可自由移动指针预瞄</div>:
          localBusy&&<div role="status" className="rf-stale">电脑端正在操作，稍后恢复手机控制</div>}
      </div>
      {!visible ? <form className="rf-remote-auth" onSubmit={e=>{e.preventDefault();if(ready&&state==='idle'&&!(onlyAssist&&binding))void join(onlyAssist)}}>
        <div className="rf-remote-intro">
          <div className="rf-auth-icon"><MonitorSmartphone size={26}/></div>
          <h3>{approval?approval.title:assist?t('流程协助','Workflow assistance'):onlyAssist?t('绑定手机','Pair your phone'):t('主动控制电脑','Remote desktop')}</h3>
          <p>{approval?(approval.prompt||'连接后可直接点击或拖动画面。暂时离开后，可以从待办回来继续处理。'):
            needsPause?'「'+run.workflow_name+'」正在运行。申请后将在步骤边界暂停，等待接管。':
            run?.assistance?'处理「'+run.workflow_name+'」后，交还电脑并复查当前步骤。':binding ? t('连接后可操作主屏幕，随时断开。','Control the main display and disconnect anytime.') :
            t('首次连接需要电脑确认，授权后可直接重连。','Approve this phone on your PC once to reconnect anytime.')}</p>
        </div>
        <div className="rf-auth-body">
        {quick.current && !probeFailed && online ? <p role="status" className="rf-bound">正在验证设备…</p> :
         binding ? <p className="rf-bound"><ShieldCheck size={17}/>本机已绑定 · {binding.slice(-6)} · {device?.direct?'可主动控制':'仅流程协助'}</p> :
        <>
          {!legacy && <button className="rf-connect-btn" type="button" disabled={state!=='idle'||!online||!!unsupported}
            onClick={()=>onPair()}><ShieldCheck size={17}/>{t('请求电脑授权','Request access')}</button>}
          {legacy && <><p>{scanned?t('已识别授权码，请确认目标电脑。','Code scanned. Check the target PC.'):
            t('仅用于旧版电脑提供的授权码。','For codes from older desktop apps.')}</p>
          <input className="rf-code-input" aria-label="一次性配对码" type="password" autoComplete="off" autoCapitalize="characters" spellCheck={false}
            placeholder={t('输入 20 位配对码','20-character code')} value={code} onChange={e=>{setCode(e.target.value.replace(/\s/g,'').toUpperCase());setScanned(false)}} disabled={state!=='idle'}/></>}
          <div className="rf-auth-options">
            <button type="button" onClick={()=>{setScanning(true);setError('')}} disabled={state!=='idle'}><ScanLine size={16}/>{t('扫码填入','Scan code')}</button>
            <button type="button" disabled={state!=='idle'} onClick={()=>{setLegacy(v=>!v);setError('')}}>
              {legacy ? t('返回授权','Request access') : t('使用旧版配对码','Legacy code')}
            </button>
          </div>
        </>}
        {device?.turn && !needsPause && (error||relayOnly) && <label className="flex items-center gap-2 mb-3 text-xs text-slate-600">
          <input type="checkbox" checked={relayOnly} disabled={state!=='idle'} onChange={e=>setRelayOnly(e.target.checked)}/>仅用视频中继连接
        </label>}
        {unsupported?<p className="rf-probe-failed py-3" role="alert">{unsupported}</p>:online&&probeFailed&&state==='idle'?
          <div role="status" className="rf-probe-failed">
            <span>{t('暂时无法获取电脑状态','PC status unavailable')}</span>
            <button type="button" onClick={()=>setProbe(n=>n+1)}>{t('重新检测','Retry')}</button>
          </div>:
          (!online||error) && <p role="alert" className="text-xs text-red-700 mb-3">{!online?'网络已断开，恢复网络后可重新连接。':error}</p>}
        {!binding&&!legacy ? null : onlyAssist && binding ? <p className="text-sm">收到流程协助后，可从「待我协助」中接管。</p> :
        <button type="submit" className="rf-connect-btn" disabled={state!=='idle'||!ready}>{state==='idle'?(onlyAssist?'绑定手机':needsPause?'申请暂停流程':interrupted&&binding?'重新连接':t('连接电脑','Connect')):state==='ending'?'正在断开…':stageLabel}</button>}
        {!binding && legacy && !onlyAssist && state==='idle' && <button className="af-btn-ghost w-full text-sm" type="button" disabled={!ready} onClick={()=>void join(true)}>仅配对，暂不连接</button>}
        {binding && state==='idle' && <button className="af-btn-ghost w-full mt-2 text-xs" type="button" onClick={()=>{
          if(window.confirm('清除本机密钥后，需在电脑上撤销原绑定才能重新配对。确认清除？'))
            forgetDevice(binding).then(()=>setDevice(undefined)).catch(e=>setError(e.message))
        }}>清除本机密钥</button>}
        </div>
      </form> : null}
    </div>
    {visible&&!pausedView&&<>
      {resting ? <button type="button" aria-label="轻触恢复工具" className="rf-wake"
        onClick={()=>{activity();if(pointer.outside)setPan(point.current);setResting(false)}}>
        {pointer.outside&&<span><Crosshair size={15}/>找回指针</span>}
      </button> :
        typing&&!locked&&keyboard ? <DesktopKeyboard field={field} batchText={batchText} shortcuts={shortcuts} numeric={focused&&plan?.scene==='code'}
          fileTransfer={clipboard.fileTransfer} beforePaste={clipboard.syncPhone}
          onFastPaste={clipboard.pushToPc}
          onPickFiles={pickFiles}
          send={send} ready={live&&!localBusy} text={text} close={()=>{text.close();setTyping(false)}}/> :
        focused&&task ? <TakeoverControls task={task} control={control} gestures={gestures} ready={enabled} outside={pointer.outside}
          keyboard={toggleKeyboard} expand={()=>showTask(true)} reset={()=>showTask(false)} adjusted={scale!==null}
          finish={()=>void finish(true)}/> :
        locked ? <TouchLock unlock={()=>setLocked(false)}/> :
        collapsed ?
          <button className="rf-dock-reveal" aria-label="显示工具栏" onClick={()=>setCollapsed(false)}><ChevronUp size={20}/></button> :
          <DesktopDock usage={usage} open={menu} setOpen={setMenu} mode={mode} onMode={chooseMode} mouse={showMouse} keyboard={typing} network={network} signal={signal} zoom={zoom} landscape={display.landscape}
            canTransfer={clipboard.fileTransfer} onTransfer={pickFiles} grip={grip} onGrip={chooseGrip}
            primary={[
              {name:handedness==='left'?'右手手柄':'左手手柄',icon:Hand,action:toggleHandedness,selected:handedness==='left'},
              {name:'切换窗口',icon:AppWindow,disabled:!live,action:()=>setWindowSheet(true)},
              {name:'截屏保存',icon:Camera,action:()=>{
                const ok=captureDesktopPng(video.current,canvas.current,streaming)
                display.explain(ok?'已保存当前桌面截图':'画面尚未就绪，暂无法截屏')
              }},
              ...(monitors>1?[{name:`屏幕 ${monitorIdx+1}/${monitors}`,icon:Monitor,disabled:!live,action:()=>{void nextMonitor()}}]:[]),
            ]}
            extra={[
              ...(clipboard.allowed?[{name:'同步剪贴板',icon:RefreshCw,action:clipboard.toggle,selected:clipboard.sync,disabled:!live}]:[]),
              {name:'传文件到电脑',icon:FileUp,disabled:!live,action:pickFiles},
              {name:'断开连接',icon:PhoneOff,danger:true,action:()=>void finish(false)},
              ...(approval ? [{name:'拒绝协助',icon:XCircle,danger:true,action:()=>{
                if(window.confirm('拒绝本次协助？流程将按预设的拒绝方式处理。')) void finish(false,true)
              }}] : []),
            ]}
            onChange={cancel} onMouse={()=>{setDrag(false);setMouse(v=>!v);display.explain(mouse?'直触滑屏 · 单指轻点或拖动滑块，双指缩放':'点画面定位 · 滑动圆心移动，轻点单击，长按拖动')}}
            onKeyboard={()=>{if(live)toggleKeyboard()}} onFill={fillScreen}
            onZoom={gestures.zoomTo} onFit={()=>{setZoom(1);setPan(center)}}
            onRotate={()=>{fillScreen();void display.rotate()}}
            onLock={()=>{setDrag(false);setLocked(true)}}
            onCollapse={()=>{cancel();setCollapsed(true)}}/>}
      <WindowSwitcherSheet
        open={windowSheet&&live}
        shortcuts={shortcuts}
        loadWindows={async()=>(await link.current?.transfer.listWindows())?.windows||[]}
        onFocus={async(hwnd,showDesktop)=>{
          try{
            const res=await link.current?.transfer.focusWindow(hwnd,showDesktop)
            display.explain(showDesktop?'已显示桌面':res?.title?`已切换至「${res.title}」`:'已切换窗口')
          }catch(e:any){
            display.explain(e?.message||'切换窗口失败')
          }
        }}
        onClose={()=>setWindowSheet(false)}
      />
      <input ref={fileInput} type="file" multiple hidden aria-label="选择要传到电脑的文件"
        onChange={e=>{
          const picked=e.currentTarget.files
          if(picked&&picked.length)void clipboard.uploadFiles(picked, false)
          e.currentTarget.value=''
        }}/>
      {live&&clipboard.progress ? <div className="rf-tool-notice rf-transfer-pill" role="status">
        <LoaderCircle size={15} className="animate-spin shrink-0"/>
        <span>{clipboard.progress.kind==='upload'?'上传中':'保存中'} · {clipboard.progress.name} ({clipboard.progress.pct}%)</span>
        <i className="rf-transfer-bar" style={{width:clipboard.progress.pct+'%'}}/>
      </div> : live&&clipboard.retry ? <div className="rf-tool-notice rf-clipboard-confirm">
        <button type="button" onClick={()=>void clipboard.copy()}>
          点此写入手机剪贴板
        </button>
        <button type="button" aria-label="取消复制" onClick={clipboard.clear}><X size={16}/></button>
      </div> : live&&clipboard.incoming ? <div className="rf-tool-notice rf-transfer-offer" role="status">
        {clipboard.incoming.kind==='image' ? <>
          <ImageIcon size={16} className="shrink-0"/>
          <span>电脑已复制图片{clipboard.incoming.image.width?` (${clipboard.incoming.image.width}×${clipboard.incoming.image.height})`:''}</span>
          <button type="button" className="rf-offer-act" onClick={()=>void clipboard.downloadIncoming()}>
            <Download size={14}/>保存图片
          </button>
        </> : <>
          <Download size={16} className="shrink-0"/>
          <span>{clipboard.incoming.files.length>1
            ? `电脑已复制 ${clipboard.incoming.files.length} 个文件`
            : `电脑已复制 ${clipboard.incoming.files[0].name} (${formatBytes(clipboard.incoming.files[0].size)})`}</span>
          <button type="button" className="rf-offer-act" onClick={()=>void clipboard.downloadIncoming()}>
            保存到手机
          </button>
        </>}
        <button type="button" className="rf-offer-close" aria-label="忽略电脑文件" onClick={clipboard.dismissIncoming}><X size={15}/></button>
      </div> : live&&clipboard.uploaded ? <div className="rf-tool-notice rf-transfer-offer" role="status">
        <FileUp size={16} className="shrink-0"/>
        <span>已传到电脑{clipboard.uploaded.names.length>1?` (${clipboard.uploaded.names.length} 个文件)`:`：${clipboard.uploaded.names[0]}`}</span>
        {clipboard.uploaded.clipboardCopied&&shortcuts&&<button type="button" className="rf-offer-act" onClick={()=>{
          send('chord',{modifiers:['ctrl'],key:'v'})
          clipboard.dismissUploaded()
          display.explain('已粘贴文件到电脑当前窗口')
        }}>立即粘贴</button>}
        <button type="button" className="rf-offer-close" aria-label="关闭上传提示" onClick={clipboard.dismissUploaded}><X size={15}/></button>
      </div> : display.notice&&<div role="status" className="rf-tool-notice">{display.notice}</div>}
    </>}
    {visible&&control.expanded&&(control.error||control.checking)&&<div className="rf-tool-notice" role="status">{control.checking?'正在交还电脑…':control.error}</div>}
    {scanning && <QrScannerModal control onPaste={()=>{setScanning(false);setLegacy(true)}} onClose={()=>setScanning(false)} onDecoded={raw=>{
      setScanning(false)
      const value=readDesktopQr(raw)
      if(!value){onPair(raw);return}
      setLegacy(true)
      setCode(value)
      setScanned(true)
      setError('')
    }}/>}
  </div>
}
