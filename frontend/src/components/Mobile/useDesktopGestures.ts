import { useEffect, useRef, useState, type PointerEvent } from 'react'
import type { mouseArea } from './useDesktopPointer'
import { hapticBlocked, hapticLock, hapticTap, hapticTick } from './haptics'

type Point = { x:number; y:number }
type Part = 'left'|'right'|'pad'|'wheel'|'fine'
type Mode = 'direct'|'direct_wait'|'pan'|'point'|'hold'|'fine'|'wheel'|'pinch'|'toggle'|'left'|'right'
export type ClickPulse = { id:number; kind:'left'|'right'|'middle'|'blocked'|'synced' }
export type WheelHud = {
  active:boolean
  coasting:boolean
  dir:-1|0|1
  level:0|1|2|3
  autoHold:boolean
  waiting:boolean
}
type WheelTrack = {
  accum:number
  visual:number
  tickDebt:number
  velY:number
  lastTs:number
  lastFlush:number
  edgeSince:number
  lastAutoFrame:number
  autoHold:boolean
  dir:-1|0|1
  level:0|1|2|3
  waiting:boolean
}
type Contact = {
  id:number; target:Element; mode:Mode; part?:Part; start:Point; last:Point; origin:Point; moved:boolean; time:number
  pending?:Point
  bounds?:DOMRect
  edge?:Point & {at:number}
  wheel?:WheelTrack
  viewOnly?:boolean
  second?:{id:number; last:Point; distance:number; anchor:Point; offset:Point; zoom:number}
}
type Options = {
  live:boolean; canView:boolean; zoom:number; pan:Point; width:number; height:number
  viewWidth:number; viewHeight:number; precision:boolean; pinCursor:boolean; aimOnly:boolean; directDrag?:boolean
  smoothScroll?:boolean; lagMs?:()=>number; area:ReturnType<typeof mouseArea>
  taskPad?:boolean; onAim?:()=>void; maxZoom?:number
  point:()=>Point; fresh:()=>boolean
  send:(op:string, extra?:object)=>boolean; press:(right?:boolean)=>boolean
  togglePrecision:()=>void; middleClick:()=>boolean
  onPendingMove?:()=>void; onBlocked?:(part:Part)=>void
  move:(pt:Point,pan?:Point)=>void; view:(zoom:number, pan:Point)=>void
}
const IDLE_WHEEL:WheelHud={active:false,coasting:false,dir:0,level:0,autoHold:false,waiting:false}
const clamp=(v:number)=>Math.max(0,Math.min(1,v))
const xy=(e:PointerEvent)=>({x:e.clientX,y:e.clientY})
const distance=(a:Point,b:Point)=>Math.hypot(a.x-b.x,a.y-b.y)
const midpoint=(a:Point,b:Point)=>({x:(a.x+b.x)/2,y:(a.y+b.y)/2})
// Stage gestures also work in the letterbox. Only taps inside the picture click.
const picture=(stage:Element)=>stage.firstElementChild!.getBoundingClientRect()
const relative=(p:Point,stage:Element)=>{
  const r=picture(stage)
  return {x:clamp((p.x-r.left)/r.width),y:clamp((p.y-r.top)/r.height)}
}

function wheelCadence(lag:number){
  if(lag>=220)return {interval:105,unit:120,cap:480}
  if(lag>=95)return {interval:64,unit:60,cap:420}
  return {interval:34,unit:40,cap:360}
}

function wheelGain(pxPerMs:number){
  // Precision at slow thumb travel, smooth non-linear boost on fast flicks.
  if(pxPerMs<=.24)return 7.5
  if(pxPerMs<=.85)return 7.5+((pxPerMs-.24)/.61)*9.5
  return Math.min(26,17+(pxPerMs-.85)*10)
}

function speedLevel(pxPerMs:number):0|1|2|3{
  if(pxPerMs<.08)return 0
  if(pxPerMs<.35)return 1
  if(pxPerMs<.85)return 2
  return 3
}

// Both the thumb and the arrow have to fit. The desktop coordinate stops
// at the last pixel, but the picture can move past the viewport edge.
function followEdge(value:number,origin:number,extent:number,view:number,finger:number,
  delta:number,speed:number,seconds:number,low:number,high:number){
  const tip=view/2+(value-origin)*extent
  const direction=Math.sign(delta||speed)
  const dist=direction>0?Math.min(view-finger,high-tip):Math.min(finger,tip-low)
  if(!direction||dist>24||(direction>0?value>=1:value<=0))speed=0
  else if(delta)speed=direction*(100+260*clamp(1-dist/24))
  const next=clamp(value+speed*seconds/extent)
  const visible=Math.max(low,Math.min(tip,high))
  return {value:next,origin:origin+(tip-visible)/extent+(next-value),speed}
}

function aim(o:Options,p:Point,finger:Point,dx=0,dy=0,edge?:Contact['edge'],seconds=0){
  const a=o.area
  const x=followEdge(p.x,o.pan.x,o.width*o.zoom,o.viewWidth,finger.x,dx,edge?.x||0,seconds,a.left,a.right)
  const y=followEdge(p.y,o.pan.y,o.height*o.zoom,o.viewHeight,finger.y,dy,edge?.y||0,seconds,a.top,a.bottom)
  const pan={x:x.origin,y:y.origin}
  if(x.origin!==o.pan.x||y.origin!==o.pan.y)o.view(o.zoom,pan)
  // Paint against the same projection that React is about to commit.
  o.move({x:x.value,y:y.value},pan)
  return {x:x.speed,y:y.speed}
}

// Track contacts by pointer ID, never by event order. A late pointerup after
// blur, loss of capture, a stale frame or a two-finger gesture is inert.
export function useDesktopGestures(options:Options) {
  const opt=useRef(options)
  opt.current=options
  const contact=useRef<Contact>()
  const timer=useRef(0), raf=useRef(0)
  const wheelRaf=useRef(0), coastRaf=useRef(0), pulseTimer=useRef(0), pulseSeq=useRef(0)
  const wheelEl=useRef<HTMLButtonElement>(null)
  const hudRef=useRef<WheelHud>(IDLE_WHEEL)
  const [hint,setHint]=useState<Mode>()
  const [arming,setArming]=useState<'pad'|'left'|'right'|null>(null)
  const [pulse,setPulse]=useState<ClickPulse|null>(null)
  const [blockedPart,setBlockedPart]=useState<Part|null>(null)
  const blockedTimer=useRef(0)
  const lastTap=useRef({time:0,x:0,y:0})
  const [wheelHud,setWheelHud]=useState<WheelHud>(IDLE_WHEEL)

  const syncHud=(next:WheelHud)=>{
    const cur=hudRef.current
    if(cur.active===next.active&&cur.coasting===next.coasting&&cur.dir===next.dir&&
      cur.level===next.level&&cur.autoHold===next.autoHold&&cur.waiting===next.waiting)return
    hudRef.current=next
    setWheelHud(next)
  }

  const paintWheelShift=(visual:number)=>{
    const el=wheelEl.current
    if(!el)return
    const mod=((visual%6)+6)%6
    el.style.setProperty('--wheel-shift',mod.toFixed(2)+'px')
  }

  const emitPulse=(kind:ClickPulse['kind'])=>{
    window.clearTimeout(pulseTimer.current)
    setPulse({id:++pulseSeq.current,kind})
    pulseTimer.current=window.setTimeout(()=>setPulse(null),420)
  }

  const signalBlocked=(part:Part)=>{
    hapticBlocked()
    emitPulse('blocked')
    window.clearTimeout(blockedTimer.current)
    setBlockedPart(part)
    blockedTimer.current=window.setTimeout(()=>setBlockedPart(null),320)
    opt.current.onBlocked?.(part)
  }

  const stopCoast=()=>{
    if(coastRaf.current){
      cancelAnimationFrame(coastRaf.current)
      coastRaf.current=0
    }
    if(hudRef.current.coasting)syncHud(IDLE_WHEEL)
  }

  const stopWheelLoop=()=>{
    if(wheelRaf.current){
      cancelAnimationFrame(wheelRaf.current)
      wheelRaf.current=0
    }
  }

  const holding=()=>['direct','fine','hold'].includes(contact.current?.mode||'')

  const clear=()=>{
    window.clearTimeout(timer.current)
    if(raf.current)cancelAnimationFrame(raf.current)
    raf.current=0
    stopWheelLoop()
    contact.current=undefined
    setHint(undefined)
    setArming(null)
    if(!coastRaf.current)syncHud(IDLE_WHEEL)
  }

  const flushWheel=(w:WheelTrack,now:number,force=false)=>{
    const o=opt.current
    const lag=o.lagMs?o.lagMs():40
    const {interval,unit,cap}=wheelCadence(lag)
    if(!o.live||!o.fresh()){
      // Pause cleanly under transient frame stalls instead of aborting the wheel
      // grip; cap unsent delta tightly so recovery never causes scroll runaway.
      w.accum=Math.max(-120,Math.min(120,w.accum))
      w.waiting=true
      return false
    }
    w.waiting=false
    if(!force && w.lastFlush && now-w.lastFlush<interval)return false
    const effectiveUnit=o.smoothScroll?unit:120
    const minTrigger=force?Math.min(effectiveUnit,40):effectiveUnit
    if(Math.abs(w.accum)<minTrigger)return false
    let sendDelta=Math.trunc(w.accum/effectiveUnit)*effectiveUnit
    if(!sendDelta&&force)sendDelta=Math.sign(w.accum)*effectiveUnit
    sendDelta=Math.max(-cap,Math.min(cap,sendDelta))
    if(!sendDelta)return false
    const payload=o.smoothScroll
      ? {delta:sendDelta}
      : {amount:Math.max(-6,Math.min(6,Math.round(sendDelta/120)||Math.sign(sendDelta)))}
    if(o.send('scroll',payload)){
      w.accum-=sendDelta
      w.lastFlush=now
      w.tickDebt+=Math.abs(sendDelta)
      if(w.tickDebt>=115){
        w.tickDebt%=120
        hapticTick()
      }
      return true
    }
    return false
  }

  const startCoast=(initialVel:number,startVisual:number)=>{
    stopCoast()
    let vel=Math.max(-2.2,Math.min(2.2,initialVel))
    let visual=startVisual
    let last=performance.now()
    const w:WheelTrack={
      accum:0,visual,tickDebt:0,velY:vel,lastTs:last,lastFlush:0,
      edgeSince:0,lastAutoFrame:0,autoHold:false,
      dir:vel>0?1:-1,level:speedLevel(Math.abs(vel)),waiting:false,
    }
    syncHud({active:true,coasting:true,dir:w.dir,level:w.level,autoHold:false,waiting:false})
    const step=(now:number)=>{
      coastRaf.current=0
      const o=opt.current
      if(contact.current||!o.live||!o.fresh()){
        syncHud(IDLE_WHEEL)
        return
      }
      const dt=Math.min(40,Math.max(4,now-last))
      last=now
      vel*=Math.exp(-dt/185)
      if(Math.abs(vel)<.06){
        flushWheel(w,now,true)
        syncHud(IDLE_WHEEL)
        return
      }
      const dy=vel*dt
      visual-=dy
      paintWheelShift(visual)
      w.accum+=dy*wheelGain(Math.abs(vel))*.85
      flushWheel(w,now,false)
      syncHud({
        active:true,coasting:true,dir:vel>0?1:-1,
        level:speedLevel(Math.abs(vel)),autoHold:false,waiting:w.waiting,
      })
      coastRaf.current=requestAnimationFrame(step)
    }
    coastRaf.current=requestAnimationFrame(step)
  }

  // Local pointer aiming and wheel grip never abort on transient lag so the
  // user can always pre-aim smoothly. Real drags stop immediately when stale.
  const aiming=()=>contact.current?.mode==='point'
  const scrolling=()=>contact.current?.mode==='wheel'
  const suspend=()=>{
    stopCoast()
    const c=contact.current
    if(c&&(c.mode==='pan'||c.mode==='pinch'))c.viewOnly=true
    else if(c&&c.mode==='point'){
      window.clearTimeout(timer.current)
      setArming(null)
    }else if(scrolling()&&c?.wheel){
      c.wheel.accum=Math.max(-120,Math.min(120,c.wheel.accum))
      c.wheel.waiting=true
      syncHud({active:true,coasting:false,dir:c.wheel.dir,level:c.wheel.level,autoHold:c.wheel.autoHold,waiting:true})
    }else if(!aiming())cancel()
  }
  const cancel=()=>{
    stopCoast()
    const release=holding()
    clear()
    if(release)opt.current.send('cancel')
  }
  function click(right=false) {
    const o=opt.current
    if(contact.current)return
    if(!o.live||!o.fresh()){
      signalBlocked(right?'right':'left')
      return
    }
    if(o.press(right)){
      if(!o.send('up'))o.send('cancel')
      else{
        hapticTap()
        emitPulse(right?'right':'left')
      }
    }
  }
  function activate(part:Part){
    const o=opt.current
    if(contact.current)return
    if(part==='fine'){hapticTap();o.togglePrecision();return}
    if(!o.live||!o.fresh()){
      signalBlocked(part)
      return
    }
    if(part==='wheel'){
      if(o.middleClick()){hapticTap();emitPulse('middle')}
    }
    else click(part==='right')
  }
  function press(c:Contact,mode:'direct'|'hold'|'fine'){
    const o=opt.current
    if(contact.current!==c)return
    window.clearTimeout(timer.current)
    setArming(null)
    if(!o.live||!o.fresh()){cancel();return}
    if(mode==='direct')o.move(relative(c.start,c.target))
    if(!o.press(c.part==='right')){clear();return}
    c.mode=mode
    setHint(mode)
    if(mode==='hold'||mode==='fine')hapticLock()
  }
  function startWheelLoop(c:Contact){
    stopWheelLoop()
    const tick=(now:number)=>{
      wheelRaf.current=0
      if(contact.current!==c||c.mode!=='wheel'||!c.wheel)return
      const w=c.wheel
      const totalDy=c.start.y-c.last.y
      const absOff=Math.abs(totalDy)
      if(absOff>=34){
        if(!w.edgeSince)w.edgeSince=now
        if(now-w.edgeSince>=150){
          w.autoHold=true
          const dt=w.lastAutoFrame?Math.min(50,Math.max(8,now-w.lastAutoFrame)):16
          w.lastAutoFrame=now
          const ratio=clamp((absOff-34)/52)
          const dir:1|-1=totalDy>0?1:-1
          w.dir=dir
          w.level=ratio>.66?3:ratio>.25?2:1
          // Continuous ergonomic auto-scroll: smooth, speed proportional to pull distance
          const unitsPerSec=260+700*ratio
          w.accum+=dir*unitsPerSec*(dt/1000)
          w.visual-=dir*(18+52*ratio)*(dt/1000)
          paintWheelShift(w.visual)
        }
      }else{
        w.edgeSince=0
        w.lastAutoFrame=0
        if(w.autoHold)w.autoHold=false
      }
      flushWheel(w,now,false)
      syncHud({active:true,coasting:false,dir:w.dir,level:w.level,autoHold:w.autoHold,waiting:w.waiting})
      if(w.autoHold||Math.abs(w.accum)>=40||absOff>=34||w.waiting){
        wheelRaf.current=requestAnimationFrame(tick)
      }
    }
    wheelRaf.current=requestAnimationFrame(tick)
  }

  function down(e:PointerEvent) {
    stopCoast()
    const o=opt.current
    if(!o.canView||!o.width||!o.height||e.button!==0)return
    const viewOnly=!o.live||!o.fresh()
    const p=xy(e), current=contact.current
    if(current){
      if(current.target!==e.currentTarget || current.id===e.pointerId)return
      if(current.second || holding() || current.mode==='wheel'){cancel();return}
      window.clearTimeout(timer.current)
      setArming(null)
      if(raf.current)cancelAnimationFrame(raf.current)
      raf.current=0
      e.currentTarget.setPointerCapture(e.pointerId)
      current.mode='pinch'
      current.start=midpoint(current.last,p)
      // With the floating mouse visible, zoom about its tip. In direct touch
      // mode use the fingers' midpoint instead. A two-finger translation
      // still pans the image in either mode without moving the desktop mouse.
      const anchor=o.pinCursor?o.point():relative(current.start,current.target)
      const offset={x:(anchor.x-o.pan.x)*o.width*o.zoom,y:(anchor.y-o.pan.y)*o.height*o.zoom}
      current.second={id:e.pointerId,last:p,distance:Math.max(5,distance(current.last,p)),
        anchor,offset,zoom:o.zoom}
      setHint(current.mode)
      return
    }
    if(!e.isPrimary)return
    e.currentTarget.setPointerCapture(e.pointerId)
    // Capture on the fixed stage, never on a button that moves under the finger.
    const part=(e.target as Element).closest<HTMLElement>('[data-part]')?.dataset.part as Part|undefined
    const touchDirect = !part && !viewOnly && !!o.directDrag
    // The virtual mouse handle stays free to move, aim, toggle precision, and
    // give honest feedback even when the network lags (viewOnly).
    const mode:Mode=part==='pad'?(o.precision&&!viewOnly?'fine':'point'):
      part==='fine'?'toggle':
      part??(viewOnly||o.taskPad?'pan':touchDirect?(e.pointerType==='touch'?'direct_wait':'direct'):((o.zoom>1||e.pointerType==='touch')?'pan':'direct'))
    if(mode==='direct'||mode==='direct_wait'){
      const r=picture(e.currentTarget)
      if(p.x<r.left||p.x>r.right||p.y<r.top||p.y>r.bottom)return
    }
    const c:Contact={id:e.pointerId,target:e.currentTarget,mode,part,viewOnly,start:p,last:p,
      origin:mode==='pan'?o.pan:o.point(),moved:false,time:e.timeStamp}
    if(part&&!o.taskPad)c.bounds=e.currentTarget.getBoundingClientRect()
    contact.current=c
    if(mode==='fine')press(c,'fine')
    else if(mode==='point'||mode==='left'||mode==='right'){
      if(mode!=='point')setHint(mode)
      if(!viewOnly){
        setArming(mode==='point'?'pad':mode)
        timer.current=window.setTimeout(()=>press(c,'hold'),380)
      }
    }else if(mode==='direct_wait'){
      // Brief 55ms pinch-grace so 2-finger zoom/pan never triggers a stray press; moving immediately starts slider drag.
      timer.current=window.setTimeout(()=>press(c,'direct'),55)
    }else if(mode==='direct')press(c,'direct')
    else if(mode==='wheel'){
      c.wheel={accum:0,visual:0,tickDebt:0,velY:0,lastTs:e.timeStamp,lastFlush:0,edgeSince:0,lastAutoFrame:0,autoHold:false,dir:0,level:0,waiting:viewOnly}
      setHint(mode)
      syncHud({active:true,coasting:false,dir:0,level:0,autoHold:false,waiting:viewOnly})
    }
  }
  function zoomTo(zoom:number) {
    const o=opt.current
    const p=o.point()
    const ratio=o.zoom/zoom
    o.view(zoom,o.pinCursor?{
      x:p.x-(p.x-o.pan.x)*ratio,
      y:p.y-(p.y-o.pan.y)*ratio,
    }:p)
  }
  function twoFinger(c:Contact) {
    const s=c.second!, o=opt.current
    const mid=midpoint(c.last,s.last)
    const zoom=Math.min(o.maxZoom??5,Math.max(1,s.zoom*distance(c.last,s.last)/s.distance))
    o.view(zoom,{
      x:s.anchor.x-(s.offset.x+mid.x-c.start.x)/(o.width*zoom),
      y:s.anchor.y-(s.offset.y+mid.y-c.start.y)/(o.height*zoom),
    })
  }
  function update(e:PointerEvent,final=false) {
    const c=contact.current, o=opt.current
    if(!c || (e.pointerId!==c.id && e.pointerId!==c.second?.id))return
    if(!o.canView){cancel();return}
    const localSafe=c.mode==='pan'||c.mode==='pinch'||c.mode==='point'||c.mode==='wheel'||c.mode==='toggle'||c.mode==='left'||c.mode==='right'
    if(!localSafe&&(!o.live||!o.fresh())){
      cancel()
      return
    }
    if(!o.live||!o.fresh()){
      if(c.mode==='pan'||c.mode==='pinch')c.viewOnly=true
      if(c.mode==='point'&&arming){window.clearTimeout(timer.current);setArming(null)}
    }
    const p=xy(e)
    if(c.second){
      if(final){
        if(raf.current)twoFinger(c)
        clear()
        return
      }
      if(e.pointerId===c.id)c.last=p
      else c.second.last=p
      if(!raf.current)raf.current=requestAnimationFrame(()=>{
        raf.current=0
        if(contact.current===c && opt.current.canView)twoFinger(c)
      })
      return
    }
    if(c.mode==='wheel'||c.mode==='toggle'){
      if(distance(c.start,p)>6)c.moved=true
      if(c.mode==='wheel'&&c.wheel){
        const w=c.wheel
        const now=performance.now()
        const dy=c.last.y-p.y
        const dt=Math.max(4,e.timeStamp-w.lastTs)
        c.last=p
        w.lastTs=e.timeStamp
        if(dy){
          const instVel=dy/dt
          w.velY=w.velY*.45+instVel*.55
          w.dir=dy>0?1:-1
          w.level=speedLevel(Math.abs(w.velY))
          w.visual-=dy
          paintWheelShift(w.visual)
          if(c.moved){
            w.accum+=dy*wheelGain(Math.abs(instVel))
          }
        }
        if(final){
          const moved=c.moved
          const autoHeld=w.autoHold
          const vel=w.velY
          const vis=w.visual
          if(moved)flushWheel(w,now,true)
          clear()
          if(!moved){
            activate(c.part!)
          }else if(!autoHeld&&Math.abs(vel)>.35&&o.live&&o.fresh()){
            startCoast(vel,vis)
          }
          return
        }
        if(c.moved){
          flushWheel(w,now,false)
          syncHud({active:true,coasting:false,dir:w.dir,level:w.level,autoHold:w.autoHold,waiting:w.waiting})
          if(!wheelRaf.current)startWheelLoop(c)
        }
        return
      }
      if(final){
        clear()
        if(!c.moved)activate(c.part!)
      }
      return
    }
    // A thumb drifting well off a side button cancels the tap; allow natural
    // thumb roll (10px) while ensuring deliberate slides still cancel safely.
    if((c.mode==='left'||c.mode==='right')&&distance(c.start,p)>10){cancel();return}
    if(!c.moved && distance(c.start,p)>(c.mode==='point'?4:6)){
      c.moved=true
      window.clearTimeout(timer.current)
      setArming(null)
      if(c.mode==='point')setHint('point')
    }
    if(contact.current!==c)return
    if((c.mode==='point'&&!c.moved)||c.mode==='left'||c.mode==='right'){
      if(final){
        clear()
        activate(c.part!)
      }
      return
    }
    if(c.mode==='direct_wait'){
      if(final){
        clear()
        if(!c.viewOnly&&o.live&&o.fresh()){
          const r=picture(c.target)
          if(p.x>=r.left&&p.x<=r.right&&p.y>=r.top&&p.y<=r.bottom){
            o.move(relative(p,c.target))
            click()
          }
        }
        return
      }
      if(distance(c.start,p)>3){
        c.moved=true
        press(c,'direct')
        if(contact.current!==c)return
      }else{
        return
      }
    }
    if(c.mode==='pan'){
      c.last=p
      if(c.moved&&(o.zoom>1||o.aimOnly||c.viewOnly)){
        const pan=()=>{
          raf.current=0
          if(contact.current===c&&o.canView)o.view(o.zoom,{
            x:c.origin.x-(c.last.x-c.start.x)/(o.width*o.zoom),
            y:c.origin.y-(c.last.y-c.start.y)/(o.height*o.zoom),
          })
        }
        if(final){cancelAnimationFrame(raf.current);pan()}
        else if(!raf.current)raf.current=requestAnimationFrame(pan)
      }
      if(final){
        clear()
        if(!c.moved && e.timeStamp-c.time<450){
          const r=picture(c.target)
          if(p.x>=r.left&&p.x<=r.right&&p.y>=r.top&&p.y<=r.bottom){
            const target=relative(p,c.target)
            if(o.taskPad){
              o.move(target)
              if(o.live&&o.fresh()&&o.send('position'))o.onAim?.()
            }else if(o.aimOnly&&e.pointerType==='touch'){
              const prev=lastTap.current
              const isDouble=e.timeStamp-prev.time<280&&Math.hypot(p.x-prev.x,p.y-prev.y)<28
              if(isDouble){
                lastTap.current={time:0,x:0,y:0}
                hapticTap()
                const nextZoom=o.zoom>1.35?1:2.4
                o.move(target)
                o.view(nextZoom,nextZoom===1?{x:.5,y:.5}:target)
              }else{
                lastTap.current={time:e.timeStamp,x:p.x,y:p.y}
                aim(o,target,p)
              }
              if(o.live&&o.fresh())o.send('position')
              else o.onPendingMove?.()
            }else if(!c.viewOnly&&o.live&&o.fresh()){
              o.move(target)
              click()
            }else if(!o.aimOnly){
              signalBlocked('pad')
            }
          }
        }
      }
      return
    }
    // Coalesce high-rate touch events to the display cadence. A pointerup
    // always commits its own coordinates synchronously, even before rAF.
    const project=(p:Point,now=0)=>{
      const o=opt.current
      if(c.mode==='direct'){
        const target=relative(c.moved?p:c.start,c.target)
        if(final&&o.aimOnly)aim(o,target,p)
        else o.move(target)
      }else{
        // One CSS pixel of finger travel moves the visible arrow one CSS pixel,
        // at any zoom. Fine dragging is the only intentionally slower mode.
        const gain=c.mode==='fine' ? .36 : 1
        const last=o.point()
        const dx=p.x-c.last.x,dy=p.y-c.last.y
        const w=o.width*o.zoom,h=o.height*o.zoom
        const next={x:clamp(last.x+dx*gain/w),y:clamp(last.y+dy*gain/h)}
        if(c.bounds){
          const edge=c.edge
          const seconds=edge&&now?Math.min(.04,Math.max(0,now-edge.at)/1000)*gain:0
          const speed=aim(o,next,{x:p.x-c.bounds.left,y:p.y-c.bounds.top},dx,dy,edge,seconds)
          c.edge=now&&(speed.x||speed.y)?{...speed,at:now}:undefined
        }else o.move(next)
        c.last=p
      }
    }
    if(final){
      project(p)
      const held=holding()
      clear()
      if(held){if(!o.send('up'))o.send('cancel')}
      else if(!o.send('position'))o.onPendingMove?.()
    }else{
      c.pending=p
      const draw=(now:number)=>{
        raf.current=0
        if(contact.current!==c||!c.pending)return
        const active=opt.current.live&&opt.current.fresh()
        if(!active&&!aiming()){cancel();return}
        // Keep 60fps local edge-panning smooth even while network is lagging.
        project(c.pending,aiming()||active?now:0)
        if(holding())opt.current.send('move')
        if(c.edge)raf.current=requestAnimationFrame(draw)
      }
      if(!raf.current)raf.current=requestAnimationFrame(draw)
    }
  }
  function interrupted(e:PointerEvent) {
    const c=contact.current
    if(c && (e.pointerId===c.id || e.pointerId===c.second?.id))cancel()
  }
  function handlers(){
    return {onPointerDown:down,onPointerMove:(e:PointerEvent)=>update(e),
      onPointerUp:(e:PointerEvent)=>update(e,true),onPointerCancel:interrupted,onLostPointerCapture:interrupted,
      onContextMenu:(e:React.MouseEvent)=>e.preventDefault()}
  }
  useEffect(()=>()=>{
    window.clearTimeout(pulseTimer.current)
    window.clearTimeout(blockedTimer.current)
    stopCoast()
    clear()
  },[])
  return {
    handlers,cancel,suspend,activate,holding,hint,arming,pulse,emitPulse,blockedPart,wheelHud,wheelEl,zoomTo,
    busy:()=>!!contact.current||!!coastRaf.current,
    isPinching:()=>contact.current?.mode==='pinch',
  }
}
