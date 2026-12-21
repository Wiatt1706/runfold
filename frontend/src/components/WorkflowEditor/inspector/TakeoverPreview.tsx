import { useEffect, useRef, useState, type PointerEvent } from 'react'
import { X, Scan, Smartphone } from 'lucide-react'
import { api } from '../../../api/client'

type Region = { left: number; top: number; width: number; height: number }
type Snapshot = Awaited<ReturnType<typeof api.screenPreview>>
type Props = {
  title: string
  region?: Region
  close: () => void
  apply: (region: Region) => void
}

function relativeBox(shot: Snapshot, box: Region) {
  return {
    left: (box.left - shot.offset_x) / shot.orig_width,
    top: (box.top - shot.offset_y) / shot.orig_height,
    width: box.width / shot.orig_width,
    height: box.height / shot.orig_height,
  }
}

const percent = (n: number) => n * 100 + '%'
const clamp = (v: number, max: number) => Math.max(0, Math.min(max, v))

/** One local frame, never stored in the workflow or published as an approval. */
export function TakeoverPreview({title, region, close, apply}: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [shot,setShot] = useState<Snapshot>()
  const [error,setError] = useState('')
  const [box,setBox] = useState(region)
  const drag = useRef<{id: number; x: number; y: number; start?: Region; moving: boolean}>()
  useEffect(() => {
    dialog.current?.showModal()
    let active = true
    api.screenPreview().then(s => {
      if (!active) return
      setShot(s)
      if (region) {
        const r = relativeBox(s,region)
        if (r.width <= 0 || r.height <= 0 || r.left < 0 || r.top < 0 || r.left+r.width > 1 || r.top+r.height > 1) setBox(undefined)
      }
    }).catch(e => { if (active) setError(e.message) })
    return () => { active = false }
  }, [])

  function point(e: PointerEvent<HTMLDivElement>) {
    const bounds = e.currentTarget.getBoundingClientRect()
    return {
      x: shot!.offset_x + Math.round(clamp((e.clientX - bounds.left) / bounds.width, 1) * shot!.orig_width),
      y: shot!.offset_y + Math.round(clamp((e.clientY - bounds.top) / bounds.height, 1) * shot!.orig_height),
    }
  }
  function begin(e: PointerEvent<HTMLDivElement>) {
    if (!e.isPrimary || e.button !== 0 || !shot) return
    e.currentTarget.setPointerCapture(e.pointerId)
    const {x,y} = point(e)
    const moving = !!box && x >= box.left && x <= box.left+box.width && y >= box.top && y <= box.top+box.height
    drag.current = {id:e.pointerId, x,y, moving, start:box}
  }
  function move(e: PointerEvent<HTMLDivElement>) {
    const d = drag.current
    if (!d || d.id !== e.pointerId || !shot) return
    const {x,y} = point(e)
    if (d.moving && d.start) {
      const b = d.start
      setBox({...b,
        left: shot.offset_x + clamp(b.left - shot.offset_x + x-d.x, shot.orig_width-b.width),
        top: shot.offset_y + clamp(b.top - shot.offset_y + y-d.y, shot.orig_height-b.height),
      })
    } else {
      setBox({left:Math.min(x,d.x),top:Math.min(y,d.y),width:Math.abs(x-d.x),height:Math.abs(y-d.y)})
    }
  }
  const rect = shot && box && box.width && box.height ? relativeBox(shot, box) : null
  return <dialog ref={dialog} onCancel={close} aria-label="手机画面预览"
    className="m-auto w-[min(920px,95vw)] max-h-[90vh] overflow-auto rounded-2xl border border-slate-200 p-5 bg-white shadow-xl backdrop:bg-slate-900/40">
    <div className="flex items-center justify-between mb-4">
      <h3 className="text-base font-semibold">手机画面预览</h3>
      <button type="button" className="p-2" onClick={close} aria-label="关闭预览"><X size={16}/></button>
    </div>
    {!shot ? <p role="status">{error || '正在读取当前画面…'}</p> :
      <div className="grid sm:grid-cols-[minmax(0,1fr)_240px] gap-5 items-center">
        <div>
          <div className="relative overflow-hidden rounded-xl touch-none select-none cursor-crosshair"
            onPointerDown={begin} onPointerMove={move} onPointerUp={e=>{move(e);drag.current=undefined}}
            onPointerCancel={()=>{setBox(drag.current?.start);drag.current=undefined}}>
            <img src={shot.data_url} draggable={false} className="w-full" alt="电脑当前桌面"/>
            {rect && <div className="absolute border-2 border-blue-500 cursor-move shadow-[0_0_0_2000px_#0f172a55]"
              style={{left:percent(rect.left),top:percent(rect.top),width:percent(rect.width),height:percent(rect.height)}}/>}
          </div>
          <div className="flex items-center justify-between gap-2 mt-3 text-xs text-slate-600">
            <span>拖动选框移动，在框外拖动重选。</span>
            <button type="button" className="af-btn-secondary" onClick={()=>setBox(undefined)}><Scan size={14}/>重选</button>
          </div>
        </div>
        <div className="border-[5px] border-slate-800 rounded-[26px] p-3 min-h-[338px] flex flex-col gap-3">
          <span className="flex items-center gap-1 text-xs text-slate-500"><Smartphone size={14}/>手机预览</span>
          <strong className="text-base break-all">{title}</strong>
          <div className="flex-1 grid place-items-center">
            {rect && box ? <div className="relative overflow-hidden rounded-lg"
              style={{aspectRatio:box.width/box.height,width:Math.min(200,205*box.width/box.height)}}>
              <img src={shot.data_url} draggable={false} alt="选区放大预览" className="absolute max-w-none"
                style={{width:percent(1/rect.width),left:percent(-rect.left/rect.width),top:percent(-rect.top/rect.height)}}/>
            </div> : <span className="text-xs text-slate-500">请在桌面画面框选操作区域</span>}
          </div>
          <span className="text-center text-xs text-slate-500">{box && `${box.width} × ${box.height}`}</span>
        </div>
      </div>}
    <div className="flex justify-end items-center gap-3 mt-4">
      <span className="mr-auto text-xs text-slate-500">仅调整取景，已授权手机仍可展开桌面。</span>
      <button type="button" className="af-btn-secondary" onClick={close}>取消</button>
      <button type="button" className="af-btn-primary" disabled={!shot || !box || box.width < 16 || box.height < 16}
        onClick={()=>box && apply(box)}>使用此区域</button>
    </div>
  </dialog>
}
