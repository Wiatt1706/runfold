import { useEffect, useRef, useState, type RefObject } from 'react'
import { Bookmark, ChevronDown, CornerDownLeft, Delete, FileUp, Grid2X2 } from 'lucide-react'
import { QuickPhrasesPanel } from './RemotePanels'
import type { useDesktopText } from './useDesktopText'

const modifiers=['Ctrl','Shift','Alt']
const shortcutsRow=[
  ['复制','Ctrl','C'],['粘贴','Ctrl','V'],['全选','Ctrl','A'],
  ['撤销','Ctrl','Z'],['剪切','Ctrl','X'],['切换','Alt','Tab'],
]
const special=[
  ['left','←'],['up','↑'],['down','↓'],['right','→'],['delete','Del'],['space','空格'],
  ['home','Home'],['end','End'],['pageup','PgUp'],['pagedown','PgDn'],['insert','Ins'],['enter','回车'],
  ...Array.from({length:12},(_,i)=>['f'+(i+1),'F'+(i+1)]),
]
const rows=['1234567890','QWERTYUIOP','ASDFGHJKL','ZXCVBNM']
const physical:Record<string,string>={
  Escape:'esc',ArrowLeft:'left',ArrowRight:'right',ArrowUp:'up',ArrowDown:'down',' ':'space',
}
const basic=['esc','tab','backspace','enter']
const symbols="-=[]\\;',./`"
const printable=(key:string)=>/^[a-z0-9]$/i.test(key)||(key.length===1&&symbols.includes(key))
type Props={
  numeric?:boolean
  field:RefObject<HTMLInputElement>
  shortcuts:boolean
  batchText:boolean
  fileTransfer:boolean
  beforePaste:()=>Promise<boolean>
  text:ReturnType<typeof useDesktopText>
  ready:boolean
  close:()=>void
  send:(op:string,extra:object)=>boolean
  onFastPaste:(value:string)=>Promise<boolean>
  onPickFiles:()=>void
}

export function DesktopKeyboard({
  field,shortcuts,batchText,fileTransfer,beforePaste,numeric,
  text,ready,close,send,onFastPaste,onPickFiles,
}:Props) {
  const {draft,composing,sending}=text
  const [mods,setMods]=useState<string[]>([])
  const [more,setMore]=useState(false)
  const [phrases,setPhrases]=useState(false)
  const [warning,setWarning]=useState('')
  const [selecting,setSelecting]=useState(false)
  const held=useRef<string[]>([])
  const mounted=useRef(false)
  function release(){
    [...held.current].reverse().forEach(mod=>send('mod_up',{mod}))
    held.current=[]
    setMods([])
  }
  useEffect(()=>{
    mounted.current=true
    const reset=()=>release()
    window.addEventListener('blur',reset)
    document.addEventListener('visibilitychange',reset)
    return ()=>{
      mounted.current=false
      window.removeEventListener('blur',reset)
      document.removeEventListener('visibilitychange',reset)
      release()
    }
  },[])
  useEffect(()=>{if(!ready)release()},[ready])
  const armed=mods.length>0
  const focus=()=>field.current?.focus({preventScroll:true})
  useEffect(()=>{
    if(ready&&!armed&&!selecting&&!sending&&draft)text.submit(batchText)
  },[ready,armed,selecting,sending,draft,batchText])
  function stroke(key:string,selected=mods){
    if(composing.current){setWarning('请先完成输入法选词');return}
    const run=async()=>{
      if(key==='v'&&selected.length===1&&selected[0]==='ctrl'&&!await beforePaste()){
        release()
        setWarning('剪贴板尚未同步，请重试')
        return
      }
      if(!mounted.current)return
      const ok=!selected.length&&basic.includes(key)
        ? send('key',{key})
        : shortcuts&&send('chord',{modifiers:selected,key})
      if(ok){held.current=[];setMods([])}
      else release()
      setWarning(ok?'':'画面未就绪，按键未发送')
    }
    text.afterText(()=>void run())
    focus()
  }
  function arm(mod:string){
    if(composing.current||sending||draft||!ready)return
    const down=!mods.includes(mod)
    if(!send(down?'mod_down':'mod_up',{mod})){release();return}
    held.current=down?[...mods,mod]:mods.filter(k=>k!==mod)
    setMods(held.current)
    setPhrases(false)
    setWarning('')
    focus()
  }

  return <section className="rf-typing" aria-label="电脑键盘">
    <div className="rf-transfer-strip" onMouseDown={e=>e.preventDefault()}>
      {shortcuts&&<button type="button" aria-label="Win 组合键" aria-pressed={mods.includes('win')}
        onClick={()=>arm('win')}>Win +</button>}
      {fileTransfer&&<button type="button" disabled={!ready}
        title="选择手机图片或文件传到电脑并加入剪贴板"
        onClick={()=>{release();setWarning('');onPickFiles()}}>
        <FileUp size={14}/><span>传文件</span>
      </button>}
      {shortcuts&&fileTransfer&&<button type="button" aria-pressed={phrases}
        title="仅保存在本机的常用短语，点一下直接粘贴"
        onClick={()=>{release();setPhrases(v=>!v);setMore(false);focus()}}>
        <Bookmark size={14}/><span>短语</span>
      </button>}
      <button type="button" aria-label="收起键盘" onClick={close}><ChevronDown size={20}/></button>
    </div>
    {shortcuts&&<div className="rf-key-panel" onMouseDown={e=>e.preventDefault()}>
      {phrases?<QuickPhrasesPanel disabled={!ready||sending} onSend={snippet=>{
        setWarning('')
        void onFastPaste(snippet).finally(focus)
      }}/>:more?<div className="rf-key-grid">
        {special.map(([key,label])=><button key={key} onClick={()=>stroke(key)}>{label}</button>)}
        {armed&&Array.from(symbols,key=><button key={key} onClick={()=>stroke(key)}>{key}</button>)}
      </div>:armed?<div className="rf-letters">
        {rows.map(row=><div key={row}>{Array.from(row,key=>
          <button key={key} onClick={()=>stroke(key.toLowerCase())}>{key}</button>)}</div>)}
      </div>:<div className="rf-key-grid rf-quick-keys">
        {shortcutsRow.map(([label,mod,key])=>
          <button key={key} aria-label={label+' '+mod+'+'+key}
            onClick={()=>stroke(key.toLowerCase(),[mod.toLowerCase()])}>
            <strong>{label}</strong><span>{mod}+{key}</span>
          </button>)}
      </div>}
    </div>}
    <div className="rf-key-strip" onMouseDown={e=>e.preventDefault()}>
      {shortcuts&&modifiers.map(label=>{
        const mod=label.toLowerCase()
        return <button key={mod} aria-pressed={mods.includes(mod)} onClick={()=>arm(mod)}>{label}</button>
      })}
      {shortcuts&&<button onClick={()=>{if(armed)release();stroke('win',[])}}>Win</button>}
      <button onClick={()=>stroke('esc')}>Esc</button>
      <button onClick={()=>stroke('tab')}>Tab</button>
      <button aria-label="退格" onClick={()=>stroke('backspace')}><Delete size={17}/></button>
      {shortcuts?<button aria-label="更多按键" aria-pressed={more} onClick={()=>{setMore(!more);setPhrases(false);focus()}}><Grid2X2 size={17}/></button>:
        <button aria-label="回车" onClick={()=>stroke('enter')}><CornerDownLeft size={17}/></button>}
    </div>
      <input ref={field} className="rf-type-input" inputMode={numeric?'numeric':'text'} autoComplete="off" autoCapitalize="off" autoCorrect="off"
        spellCheck={false} enterKeyHint="enter" aria-label="电脑输入"
        value={armed?'':draft}
        onPaste={e=>{
          if(armed||!shortcuts||!fileTransfer)return
          const clip=e.clipboardData?.getData('text/plain')||''
          if(clip&&(/[\r\n]/.test(clip)||Array.from(clip).length>128)){
            e.preventDefault()
            setWarning('')
            void onFastPaste(clip).finally(focus)
          }
        }}
        onCompositionStart={()=>{composing.current=true;setSelecting(true)}}
        onCompositionEnd={e=>{
          setSelecting(false)
          composing.current=false
          if(!armed)text.compositionEnd(e.currentTarget.value)
          if(armed && e.data && printable(e.data))stroke(e.data.toLowerCase())
        }}
        onKeyDown={e=>{
          if(e.nativeEvent.isComposing||composing.current||(e.keyCode===229&&e.key!=='Backspace'&&e.key!=='Enter'))return
          const held=shortcuts?[e.ctrlKey&&'ctrl',e.shiftKey&&'shift',e.altKey&&'alt',e.metaKey&&'win'].filter(Boolean) as string[]:[]
          const selected=[...new Set([...mods,...held])]
          const key=physical[e.key]||e.key.toLowerCase()
          const combo=armed||e.ctrlKey||e.altKey||e.metaKey||
            (e.shiftKey&&(basic.includes(key)||special.some(([k])=>key===k&&key!=='space')))
          if(shortcuts&&combo&&(printable(key)||basic.includes(key)||special.some(([k])=>key===k))){
            e.preventDefault()
            if(!e.repeat)stroke(key,selected)
          }else if(!combo&&(key==='enter'||(key==='backspace'&&sending))){
            e.preventDefault()
            stroke(key)
          }else if(!draft&&!combo&&(basic.includes(key)||(shortcuts&&special.some(([k])=>key===k&&key!=='space')))){
            e.preventDefault()
            stroke(key)
          }
        }}
        onChange={e=>{
          const value=e.target.value
          setWarning('')
          if(!armed)text.change(value)
          else if(!composing.current&&printable(value))stroke(value.toLowerCase())
          else if(value&&!composing.current)setWarning('请点上方字母键完成组合')
        }}/>
    {warning||text.warning?<p role="alert">{warning||text.warning}</p>:
      !shortcuts?<p>当前仅授权基础按键，可在电脑「连接手机」中开启组合键</p>:null}
  </section>
}
