import { Suspense, useCallback, useEffect, useRef, useState } from 'react'
import {
  ArrowLeft, AudioLines, CalendarClock, Check, ChevronDown, Database, ExternalLink, GripVertical, History as Clock,
  MessageSquare, MicOff, Minus, MousePointer2, PanelTopOpen, Plus, RotateCcw, Settings, Square, Workflow, X,
} from 'lucide-react'
import { api } from '../../api/client'
import { PopupBoundary } from '../ui/PopupBoundary'
import { VoiceMicButton } from '../ui/VoiceMicButton'
import { Conversation, History } from './Conversation'
import { Resource } from './Resource'
import { native, openStudio } from './desktop'
import { useMotion } from './useMotion'
import { useDock } from './useDock'
import { wideEditor } from './geometry'
import { useChats } from './useChats'
import { useRun } from './useRun'
import { usePointer } from './usePointer'
import { useCopilot } from './useCopilot'
import { AudioEngineSettings, CopilotActivityStrip, SafetyGateBanner } from './CopilotDeck'
import { useVoice } from './useVoice'
import { LiveVoice } from './LiveVoice'
import { WakeSettings } from './WakeSettings'
import type { Selection } from './Editor'
import './runo.css'
import { lazyWithRetry } from '../../utils/chunkRecovery'

const Editor = lazyWithRetry(() => import('./Editor'))
const Flows = lazyWithRetry(() => import('./Library').then(m => ({ default: m.Flows })))
const RunPreview = lazyWithRetry(() => import('./Library').then(m => ({ default: m.RunPreview })))
const RunDetails = lazyWithRetry(() => import('./RunDetails'))
const Pools = lazyWithRetry(() => import('./Library').then(m => ({ default: m.Pools })))
const Schedules = lazyWithRetry(() => import('./Library').then(m => ({ default: m.Schedules })))
const app = new URL('./App.svg', import.meta.url).href
const mark = new URL('./Runfold.svg', import.meta.url).href
const tabs = [
  ['chat', MessageSquare, '对话'],
  ['flows', Workflow, '流程'], ['data', Database, '数据'], ['schedules', CalendarClock, '定时任务'],
] as const
type View = typeof tabs[number][0] | 'history' | 'settings' | 'run'
type Level = 'boot' | 'orb' | 'input' | 'panel' | 'task'
type Menu = 'session' | 'tools' | 'model' | null

export default function RunoApp() {
  const [view, setView] = useState<View>('chat')
  const motion = useMotion()
  const run = useRun(() => show('run'), view === 'run')
  const standby = native ? 'orb' : 'input'
  const [level, setLevel] = useState<Level>(() => run.active ? 'task'
    : motion.reduced ? standby : 'boot')
  const [menu, setMenu] = useState<Menu>(null)
  const [selection, setSelection] = useState<Selection>()
  const [editState, changed] = useState<'clean' | 'dirty' | 'saving'>('clean')
  const [query, setQuery] = useState('')
  const [assetId, setAssetId] = useState('')
  const [focused, setFocused] = useState(false)
  const [voiceError, setVoiceError] = useState('')
  const lastEscRef = useRef(0)
  const orb = useRef<HTMLButtonElement>(null)
  const copilot = useCopilot({
    enabled: level === 'panel' || level === 'task',
    onSafetyPrompt: () => {
      setLevel('panel')
      setView('chat')
    },
    onNotice: msg => setVoiceError(msg),
  })
  const ghostTarget: [number, number] | null =
    !run.desktopControl && copilot.ghost.active ? [copilot.ghost.x, copilot.ghost.y] : null
  const follower = usePointer(run.desktopControl || copilot.ghost.active, orb, motion.reduced, ghostTarget)
  const input = useRef<HTMLTextAreaElement>(null)
  const panel = level === 'panel'
  const task = level === 'task'
  const open = panel || task || level === 'input'
  const chats = useChats()
  const { draft, model } = chats.chat
  const stage = selection ? 'editor' : level
  const { ref: dock, dragging, resetSize } = useDock(stage, motion.reduced)
  const voice = useVoice({
    standby: level === 'orb' && !run.active && !chats.busy && !dragging,
    inChat: panel && view === 'chat' && !run.active, chat: chats.chat,
    submit: chats.submit,
    open: () => { if (!panel) setLevel('input'); setVoiceError('') },
    finish: showChat => {
      if (showChat || panel) show('chat')
      else setLevel('orb')
    },
    report: reason => { setVoiceError(reason); setLevel('panel'); setView('chat') },
    onInterim: copilot.streamInterim,
  })
  const { wake, recording, live, cancel: cancelVoice } = voice

  useEffect(() => {
    document.title = 'Runfold · Runo'
    document.documentElement.classList.toggle('runo-native', !!native)
    document.documentElement.lang = 'zh-CN'
  }, [])
  useEffect(() => {
    if (level !== 'boot') return
    if (motion.reduced) return setLevel(standby)
    const timer = setTimeout(() => setLevel(standby), 1100)
    return () => clearTimeout(timer)
  }, [level, motion.reduced, standby])
  useEffect(() => {
    if (!menu) return
    const close = (e: PointerEvent) => {
      if (!(e.target as Element).closest('[aria-expanded],.rn-picker')) setMenu(null)
    }
    window.addEventListener('pointerdown', close)
    return () => window.removeEventListener('pointerdown', close)
  }, [menu])
  useEffect(() => {
    if (view === 'run' && !run.run) setView('chat')
  }, [view, run.run])
  useEffect(() => {
    if (!task || run.active) return
    const timer = setTimeout(() => setLevel(wake.enabled ? 'orb' : 'input'), 4200)
    return () => clearTimeout(timer)
  }, [task, run.active, wake.enabled])
  useEffect(() => {
    if (level !== 'input' || live.active || draft.trim() || focused || dragging || recording || run.active || chats.busy) return
    const timer = setTimeout(() => setLevel('orb'), 12000)
    return () => clearTimeout(timer)
  }, [level, draft, focused, dragging, recording, live.active, run.active, chats.busy])
  useEffect(() => {
    // WebView2 can keep the textarea as activeElement after a desktop app
    // takes focus. Let an untouched capsule go back to standby in that case.
    const blur = () => setFocused(false)
    const focus = () => setFocused(document.activeElement === input.current)
    window.addEventListener('blur', blur)
    window.addEventListener('focus', focus)
    return () => {
      window.removeEventListener('blur', blur)
      window.removeEventListener('focus', focus)
    }
  }, [])
  useEffect(() => {
    if (editState === 'clean') return
    const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = true }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [editState])

  function releaseEditor() {
    if (editState === 'saving' || (editState === 'dirty' && !window.confirm('流程修改尚未保存，确定放弃修改？'))) return false
    setSelection(undefined)
    changed('clean')
    return true
  }
  function studio(models = false) {
    setMenu(null)
    void openStudio(models).catch(() => setVoiceError('无法打开网页工作台，请检查浏览器设置。'))
  }
  function shrink(next: 'orb' | 'input') {
    if (!releaseEditor()) return
    setMenu(null)
    cancelVoice()
    input.current?.blur()
    setVoiceError('')
    setLevel(next === 'input' && run.active ? 'task' : next)
  }
  function show(next: View, asset = '') {
    setMenu(null)
    if (selection && (next !== 'chat' || !wideEditor(innerWidth)) && !releaseEditor()) return
    setQuery('')
    setAssetId(asset)
    setLevel('panel')
    setView(next)
  }
  const flows = useCallback((filter: string) => {
    setMenu(null)
    if (selection && !releaseEditor()) return
    setQuery(filter)
    setAssetId('')
    setLevel('panel')
    setView('flows')
  }, [selection, editState])
  function openChat(id?: string) {
    setMenu(null)
    if (selection && !wideEditor(innerWidth) && !releaseEditor()) return
    cancelVoice()
    chats.open(id)
    setView('chat')
    setLevel('panel')
    input.current?.focus()
  }
  function send() {
    if (live.active || recording || chats.busy || !draft.trim()) return
    if (selection && !wideEditor(innerWidth) && !releaseEditor()) return
    setVoiceError('')
    setMenu(null)
    setLevel('panel')
    setView('chat')
    void chats.send()
  }
  async function start(id: string, name: string, revision: string, pauseOnError: boolean) {
    cancelVoice()
    await run.start(id, name, revision, pauseOnError)
    chats.clearOffer()
    setMenu(null)
    setLevel('task')
  }
  useEffect(() => {
    function key(e: KeyboardEvent) {
      if (e.isComposing || e.defaultPrevented || e.key !== 'Escape' || e.repeat) return
      const now = performance.now()
      const isDoubleEsc = now - lastEscRef.current <= 380
      lastEscRef.current = now
      if (isDoubleEsc) {
        lastEscRef.current = 0
        const hadWork = copilot.activeTasks.length > 0 || copilot.pendingGates.length > 0 || run.active
        if (hadWork) {
          void copilot.abortAll()
          if (run.active) run.stop()
          if (recording || live.active) cancelVoice()
          if (chats.busy) chats.cancel()
          setVoiceError('已双击 Esc 立刻叫停全部操作')
          return
        }
      }
      if (run.active) return run.stop()
      if (menu) return setMenu(null)
      if (recording || live.active) {
        cancelVoice()
        if (!panel && wake.enabled) setLevel('orb')
        return
      }
      if (chats.busy) return chats.cancel()
      if (document.querySelector('[data-radix-popper-content-wrapper], [role="dialog"]')) return
      if (selection) return flows('')
      if (panel && view !== 'chat') return show('chat')
      shrink(panel ? 'input' : 'orb')
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  })

  const sending = !!chats.question
  const action = !open ? '展开输入框' : task ? run.active ? '停止任务' : '查看运行结果'
    : live.active ? '结束语音对话'
    : voice.state === 'transcribing' ? '取消转写' : voice.state === 'starting' ? '取消收音' : recording ? '结束收音'
    : sending ? '停止回复' : draft.trim() || panel ? '发送指令' : '收回悬浮球'
  const choices = <><Resource load={api.assistantModels}>{models => <>
    {(['default', 'fast'] as const).map(role => <button className="rn-row rn-choice" key={role}
      disabled={!models[role]} aria-pressed={model === role} onClick={() => {
        chats.model(role)
        if (menu) setMenu(null)
        else show('chat')
      }}>
      <MessageSquare/><div><strong>{role === 'default' ? '默认模型' : '快速模型'}</strong>
        <small>{models[role] || '请先在工作台配置快速模型'}</small></div>{model === role && <Check/>}
    </button>)}
  </>}</Resource>
    <button className="rn-link" onClick={() => studio(true)}><ExternalLink/>在工作台配置模型</button>
  </>
  return <main className="rn-stage" data-native={!!native} data-reduced={motion.reduced}>
    {!native && <div ref={follower} className="rn-follower" hidden aria-hidden="true"><img src={mark} alt=""/></div>}
    <div ref={dock} className="rn-dock" role="region" aria-label="Runo 助手"
      data-level={level} data-view={view} data-editing={!!selection} data-voice={voice.state} data-active={run.active}
      data-wake={wake.listening} data-control={run.desktopControl} data-live={live.phase}>
      <div className="rn-surface"/>
      {panel && ['n', 'e', 's', 'w', 'ne', 'se', 'sw', 'nw'].map(edge =>
        <div key={edge} className="rn-resize" data-resize={edge} title="拖动调整窗口大小"/>)}

      <header data-grip="" ref={node => { if (node) node.inert = !panel }}>
        {view !== 'chat' && <button aria-label="返回对话" onClick={() => show('chat')}><ArrowLeft/></button>}
        <button className="rn-title" aria-label="对话菜单" aria-expanded={menu === 'session'}
          onClick={() => setMenu(menu === 'session' ? null : 'session')}>
          <img src={mark} alt=""/><strong>Runo</strong><ChevronDown/>
        </button>
        <div>
          <button title="新建对话" aria-label="新建对话" onClick={() => openChat()}><Plus/></button>
          <button title="历史对话" aria-label="历史对话" onClick={() => show('history')}><Clock/></button>
          <button title="设置" aria-label="设置" onClick={() => show('settings')}><Settings/></button>
          <button title="收回输入框" aria-label="收回输入框" onClick={() => shrink('input')}><Minus/></button>
          <button title="收回悬浮球" aria-label="收回悬浮球" onClick={() => shrink('orb')}><X/></button>
        </div>
      </header>
      {menu === 'session' && <div className="rn-picker rn-session">
        <button onClick={() => studio()}><ExternalLink/>网页工作台</button>
        <button onClick={() => show('settings')}><Settings/>助手设置</button>
        <button onClick={() => { setMenu(null); resetSize() }}><RotateCcw/>恢复默认尺寸</button>
        {native && <button onClick={() => {
          if (releaseEditor()) { chats.save(); void native?.invoke('quit') }
        }}><X/>隐藏到托盘</button>}
      </div>}
      {selection && <section className="rn-studio" aria-label="流程工作台">
        <PopupBoundary.Provider value={dock}><Suspense fallback="正在加载工作台…">
          <Editor selection={selection} changed={changed}
            leave={() => selection.repairStepId ? releaseEditor() && setView('run') : flows('')}
            saved={() => {
              changed('clean'); setSelection(undefined)
              setView(selection.repairStepId ? 'run' : 'flows')
            }}/>
        </Suspense></PopupBoundary.Provider>
      </section>}
      <div className="rn-side">
        <div className="rn-content" ref={node => { if (node) node.inert = !panel }}>
          {panel && <nav className="rn-tabs" aria-label="助手功能">
            {tabs.map(([key, Icon, label]) => <button key={key} aria-pressed={view === key}
              onClick={() => show(key)}><Icon/>{label}</button>)}
          </nav>}
          {panel && <SafetyGateBanner copilot={copilot}/>}
          {panel && <CopilotActivityStrip copilot={copilot}/>}
          {panel && run.banner}
          {chats.storageFailed && <p role="alert">本地保存失败，关闭后可能丢失本次修改</p>}
          <section key={view} className="rn-panel" data-transcript="" aria-label="助手内容">
            {panel && <Suspense fallback="加载中…">
              {view === 'chat' && <Conversation key={chats.chat.id} chats={chats} flows={flows}
                runOnce={run.active || selection ? undefined : async (goal, role) => {
                  cancelVoice()
                  await run.once(goal, role)
                  chats.dismiss()
                  chats.clearOffer()
                  setMenu(null)
                  setLevel('task')
                }}
                pool={id => show('data', id)} inspectWorkflow={id => show('flows', id)}
                preview={chats.runName && !selection ? <Suspense fallback="正在查找流程…">
                  <RunPreview target={{ name: chats.runName }} active={run.active} start={start}
                    choose={() => flows(chats.runName || '')}/>
                </Suspense> : undefined}/>}
              {view === 'history' && <History chats={chats} open={openChat}/>}
              {view === 'run' && <RunDetails key={run.run?.id} monitor={run} start={start} editing={!!selection}
                repair={(id, repairStepId) => setSelection({ id, repairStepId })}/>}
              {view === 'flows' && <Flows key={assetId} query={query} initialPreview={assetId} active={run.active} start={start}
                edit={(id, summaries) => { setSelection({ id, summaries }); setView('chat') }}/>}
              {view === 'data' && <Pools key={assetId} initialPool={assetId}/>}
              {view === 'schedules' && <Schedules/>}
              {view === 'settings' && <>
                <h3>并行副驾与多音频引擎</h3>
                <AudioEngineSettings copilot={copilot}/>
                <h3>当前会话模型</h3>
                {choices}
                <WakeSettings wake={wake} read={voice.read} standby={() => shrink('orb')}
                  toggleRead={voice.supported ? voice.toggleRead : undefined}/>
                <label className="rn-motion">窗口动效
                  <select value={motion.mode} onChange={e => motion.choose(e.target.value)}>
                    <option value="system">跟随系统 · {motion.systemReduced ? '减少' : '完整'}</option>
                    <option value="full">完整动效</option>
                    <option value="reduced">减少动效</option>
                  </select>
                </label>
                <p>对话和草稿保存在本机，可在历史对话中逐条删除。</p>
                <button onClick={() => studio()}><ExternalLink/>打开网页工作台</button>
                {native && <button className="rn-danger" onClick={() => {
                  if (releaseEditor()) { chats.save(); void native?.invoke('quit') }
                }}>隐藏到托盘</button>}
              </>}
            </Suspense>}
          </section>
        </div>
        <div className="rn-capsule">
          <div className="rn-controls" data-grip="" ref={node => { if (node) node.inert = !open || task || live.active }}>
            <span data-grip="" title="拖动"><GripVertical/></span>
            <button className="rn-expand" aria-label="展开当前对话" title="展开当前对话" onClick={() => show('chat')}><PanelTopOpen/></button>
            <textarea ref={input} rows={1} aria-label="指令" autoComplete="off" maxLength={2000}
              placeholder={recording ? voice.state === 'listening' ? '正在听，说完点声波结束'
                : voice.state === 'transcribing' ? '正在转写…' : '正在打开麦克风…'
                : panel ? '输入消息，或用语音下达指令' : '想让 Runo 做什么？'}
              value={sending ? '' : draft} readOnly={recording || sending || live.active}
              onChange={e => chats.draft(e.target.value)}
              onClick={() => { if (!panel) show('chat') }}
              onFocus={() => setFocused(true)} onBlur={() => setFocused(false)}
              onKeyDown={e => {
                if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing && e.keyCode !== 229) {
                  e.preventDefault()
                  if (!e.repeat) send()
                }
              }}/>
            <button className="rn-plus" aria-label="常用工具" title="常用工具"
              aria-expanded={menu === 'tools'} onClick={() => setMenu(menu === 'tools' ? null : 'tools')}><Plus/></button>
            <button className="rn-model" aria-label="切换模型" aria-expanded={menu === 'model'} onClick={() => {
              if (!panel) show('chat')
              setMenu(menu === 'model' ? null : 'model')
            }}>
              {model === 'default' ? '自动' : '快速'}<ChevronDown/>
            </button>
            {live.supported ? <button className="rn-mic" aria-label="语音指令" title="语音指令 · 说完自动发送"
              disabled={chats.busy || run.active} onClick={() => { setMenu(null); setVoiceError(''); live.start() }}>
              <AudioLines/>
            </button> : <VoiceMicButton key={voice.key} {...voice.micProps} className="rn-mic" compact disabled={chats.busy || run.active || live.active}/>}
          </div>
          {live.active && <LiveVoice live={live} parallelMode={copilot.parallelMode} onToggleParallel={() => copilot.toggleParallel()}/>}
          {task && run.compact}
          {voiceError && <button role="alert" className="rn-notice" onClick={() => setVoiceError('')}>{voiceError}</button>}
          <button ref={orb} className="rn-orb" data-grip={!panel ? '' : undefined} aria-label={action}
            title={open || run.active || chats.busy ? action : wake.error || (wake.listening
              ? '正在听，试试说「你好，' + wake.name + '」' : '单击展开，右键说话')}
            onContextMenu={e => {
              if (open || run.active || chats.busy) return
              e.preventDefault()
              voice.activate()
            }}
            disabled={panel && !recording && !live.active && !sending && (!draft.trim() || chats.busy)}
            onClick={e => {
              if (!open && run.active) setLevel('task')
              else if (!open) { setLevel('input'); requestAnimationFrame(() => input.current?.focus()) }
              else if (task) run.active ? run.stop() : show('run')
              else if (live.active) { live.stop(); if (!panel && wake.enabled) setLevel('orb') }
              else if (recording) voice.finish()
              else if (sending) { if (e.detail < 2) chats.cancel() }
              else if (draft.trim()) send()
              else shrink('orb')
            }}>
            <img className="rn-logo" src={app} alt=""/>
            {level === 'boot' && <><MousePointer2 className="rn-cursor"/><img className="rn-mark" src={mark} alt=""/></>}
            {!open && wake.error && <MicOff/>}
            {open && ((task && run.active) || sending || live.active) ? <Square/> : recording && <span className="rn-wave"><i/><i/><i/><i/><i/></span>}
          </button>
        </div>
        {menu === 'model' && <div className="rn-picker" aria-label="当前会话模型">{choices}</div>}
        {menu === 'tools' && <nav className="rn-picker rn-tools" aria-label="常用工具">
          <button onClick={() => flows('')}><Workflow/>查看流程</button>
          <button onClick={() => studio()}><ExternalLink/>网页工作台</button>
          <button onClick={() => show('settings')}><Settings/>助手设置</button>
        </nav>}
      </div>
    </div>
  </main>
}
