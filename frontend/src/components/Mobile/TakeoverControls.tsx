import { ArrowLeftRight, CheckCircle2, Crosshair, Expand, Keyboard, LoaderCircle, Monitor, Scan, X } from 'lucide-react'
import type { ApprovalItem } from '../../types'
import type { useDesktopGestures } from './useDesktopGestures'
import type { useTakeover } from './useTakeover'
import './takeover.css'

export function TakeoverHeader({host,task,live,leave}: {host:string;task:ApprovalItem;live:boolean;leave:()=>void}) {
  return <header className="rf-task-head">
    <div><Monitor size={16}/><b>{host}</b>
      {live && <span className="rf-task-connected">已连接</span>}
      <button type="button" onClick={leave} aria-label="暂时离开，保留待办"><X size={19}/>暂时离开</button>
    </div>
    <h2>{task.title}</h2>
    <p>{[task.workflow_name, task.prompt || task.step_name].filter(Boolean).join(' · ')}</p>
  </header>
}

type Props = {
  task: ApprovalItem
  control: ReturnType<typeof useTakeover>
  gestures: ReturnType<typeof useDesktopGestures>
  ready: boolean
  outside: boolean
  keyboard: () => void
  expand: () => void
  reset: () => void
  adjusted: boolean
  finish: () => void
}
export function TakeoverControls({task,control,gestures,ready,outside,keyboard,expand,reset,adjusted,finish}:Props) {
  const {scene,resume} = task.image_meta?.takeover ?? {scene:'desktop',resume:'manual'}
  const {checking,error,pad,setPad} = control
  const fine = pad !== 'off'
  const aimed = pad === 'ready' && !outside && ready
  const input = scene==='login' || scene==='code'
  const note = checking ? '正在交还电脑…' : error || (fine ? (aimed ? '已定位，可在下方微调' : '轻点画面定位，不会点击电脑')
    : input ? '先点电脑输入框，再打开键盘' : resume==='auto' ? '电脑检测通过后自动继续'
    : resume==='verify' ? '处理后交还，复查通过才继续' : '单指点击或拖动，双指移动和缩放')
  return <footer className="rf-task-tools">
    <div role="status" className="rf-task-note" data-error={!!error}>
      {checking ? <LoaderCircle className="animate-spin" size={15}/> : <Scan size={15}/>}{note}
      {adjusted && <button type="button" onClick={reset}>回到目标</button>}
    </div>
    {fine && <div className="rf-task-pad" data-part="pad" aria-disabled={!aimed}
      {...(aimed || gestures.holding() ? gestures.handlers() : {})}>
      <ArrowLeftRight size={20}/>{aimed?'按住慢速拖动，松手放开鼠标':'先在画面上选择起点'}
    </div>}
    <div className="rf-task-actions">
      {input ? <button type="button" disabled={!ready} onClick={keyboard}><Keyboard size={18}/>{scene==='code'?'数字键盘':'键盘'}</button>
        : <button type="button" aria-pressed={fine} onClick={()=>{gestures.cancel();setPad(fine?'off':'aim')}}>
            <Crosshair size={17}/>{fine?'收起触控板':'精细操作'}
          </button>}
      <button type="button" onClick={expand}>
        <Expand size={16}/>完整桌面
      </button>
    </div>
    {resume!=='auto' && <button type="button" disabled={!ready} className="rf-task-submit" onClick={finish}>
      <CheckCircle2 size={17}/>{resume==='verify'?'交还并复查':'确认并继续'}
    </button>}
  </footer>
}
