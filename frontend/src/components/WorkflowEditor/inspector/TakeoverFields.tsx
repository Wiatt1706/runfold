import { useState } from 'react'
import { Check, Crop, Globe, Grid2X2, Hand, Image, Keyboard, LogIn, Monitor, PanelTop, Smartphone, SquareCheck, type LucideIcon } from 'lucide-react'
import type { TakeoverPlan } from '../../../types'
import { ACTION_MAP } from '../../../constants/actions'
import { cn } from '../../../lib/utils'
import { Rule } from '../ScreenChecks'
import { Popover, PopoverContent, PopoverTrigger } from '../../ui/popover'
import { TakeoverPreview } from './TakeoverPreview'
import type { StepFields } from './useStepFields'

type Scene = TakeoverPlan['scene']
const scenes: Record<Scene, [string, string, LucideIcon]> = {
  slide: ['滑块验证', '请完成滑块验证', Hand],
  pick: ['图片点选', '请按提示点选图片', Image],
  code: ['数字输入', '请输入验证码', Keyboard],
  login: ['账号登录', '请完成账号登录', LogIn],
  popup: ['处理弹窗', '请处理当前弹窗', PanelTop],
  review: ['人工核对', '请核对当前内容', SquareCheck],
  desktop: ['自由操作', '请接管电脑处理', Monitor],
}
const common: Scene[] = ['slide','pick','code']
const more = (Object.keys(scenes) as Scene[]).filter(key => !common.includes(key))
const defaultPlan: TakeoverPlan = {scene:'slide',resume:'manual'}
const defaults = ACTION_MAP.human_approval.defaultParams
const isPreset = (title: string) => !title || title === defaults.title || Object.values(scenes).some(([,s])=>s === title)

export function startTakeover(p: StepFields['p']) {
  const plan: TakeoverPlan = p.takeover_plan || defaultPlan
  return {
    approval_type: 'remote_takeover',
    takeover_plan: plan,
    title: isPreset(p.title) ? (scenes[plan.scene] || scenes.desktop)[1] : p.title,
    prompt: p.prompt === defaults.prompt ? '' : p.prompt,
    capture_mode: p.capture_mode === 'region' && !p.region ? 'none' : p.capture_mode || 'none',
  }
}

type Props = { fields: StepFields; modes: readonly {id: string; label: string}[] }
export function TakeoverFields({fields, modes}: Props) {
  const {p,form,workflow,updateParam,updateParams,busyTool,handleCropTemplate,handlePickWebElement,renderWindowPicker} = fields
  const [preview,setPreview] = useState(false)
  const [open,setOpen] = useState(false)
  // Saved requests without a plan keep the original manual handoff.
  const plan: TakeoverPlan = p.takeover_plan || {scene:'desktop',resume:'manual'}
  const scene = scenes[plan.scene] || scenes.desktop
  const region = p.capture_mode === 'region' ? p.region : null
  function choose(key: Scene) {
    setOpen(false)
    updateParams({
      takeover_plan:{...plan,scene:key},
      title:isPreset(p.title) ? scenes[key][1] : p.title,
    })
  }
  function tile(active: boolean) {
    return cn('relative min-w-0 flex flex-col items-center justify-center h-16 gap-1.5 border rounded-xl text-[11px] font-medium transition-colors',
      active ? 'text-blue-700 bg-blue-50 border-blue-500' : 'text-slate-600 bg-white border-slate-200 hover:bg-slate-50')
  }
  const moreSelected = more.includes(plan.scene)
  const MoreIcon = moreSelected ? scene[2] : Grid2X2
  return <div className="space-y-3.5 text-xs">
    <div className="flex items-center justify-between gap-3">
      <label className="af-label shrink-0" htmlFor="assist-mode">协助方式</label>
      <select id="assist-mode" className="af-input text-xs" value="remote_takeover"
        onChange={e => updateParams({approval_type:e.target.value,
          title:isPreset(p.title) ? (e.target.value==='text_input' ? defaults.title : '') : p.title})}>
        {modes.map(m=><option key={m.id} value={m.id}>{m.label}</option>)}
      </select>
    </div>
    <div>
      <div className="af-label">操作场景</div>
      <div className="grid grid-cols-4 gap-1.5">
        {common.map(key=>{
          const [label,,Icon] = scenes[key]
          return <button key={key} type="button" aria-pressed={key===plan.scene} className={tile(key===plan.scene)} onClick={()=>choose(key)}>
            <Icon size={18}/>{label}
            {key===plan.scene && <Check size={12} className="absolute top-1 right-1"/>}
          </button>
        })}
        <Popover open={open} onOpenChange={setOpen}>
          <PopoverTrigger asChild>
            <button className={tile(moreSelected)} aria-label="更多场景" type="button">
              <MoreIcon size={18}/>{moreSelected?scene[0]:'更多场景'}
            </button>
          </PopoverTrigger>
          <PopoverContent className="w-40 p-1" align="end">
            {more.map(key=>{
              const [label,,Icon] = scenes[key]
              return <button key={key} type="button" onClick={()=>choose(key)}
                className="flex w-full items-center gap-2 rounded-md px-3 py-2 text-xs hover:bg-slate-100">
                <Icon size={15}/>{label}{key===plan.scene && <Check className="ml-auto" size={14}/>}
              </button>
            })}
          </PopoverContent>
        </Popover>
      </div>
    </div>
    {form.text('title','手机提示','',{className:'af-input text-xs',placeholder:scene[1]})}
    <div>
      <div className="flex items-center justify-between gap-2 mb-1">
        <span className="font-medium text-slate-700">手机初始画面</span>
        <button type="button" className="inline-flex items-center gap-1 text-blue-700" disabled={!!busyTool}
          onClick={()=>handleCropTemplate(false)}><Crop size={14}/>{region?'重选区域':'框选区域'}</button>
      </div>
      <button type="button" className="w-full flex items-center gap-2 px-3 py-3 rounded-xl border border-blue-100 bg-blue-50/50 hover:bg-blue-50"
        onClick={()=>setPreview(true)} disabled={!!busyTool}>
        <Smartphone size={18} className="shrink-0 text-blue-600"/>
        <span className="text-left flex-1 min-w-0 text-slate-700">
          {region ? `区域 ${region.width} × ${region.height}` : p.capture_mode==='window' ? '指定窗口' : '完整桌面'}
        </span>
        <span className="text-blue-700">预览与调整</span>
      </button>
      <p className="text-[11px] leading-relaxed text-slate-500 mt-1.5">取景不会限制控制权限。已授权手机可展开完整桌面。</p>
      {preview && <TakeoverPreview title={p.title || scene[1]} region={region} close={()=>setPreview(false)}
        apply={next=>{updateParams({capture_mode:'region',region:next});setPreview(false)}}/>}
    </div>
    <label className="block">
      <span className="af-label">交还方式</span>
      <select className="af-input text-xs" value={plan.resume} onChange={e=>{
        const resume=e.target.value as TakeoverPlan['resume']
        updateParam('takeover_plan',{...plan,resume,check:plan.check || {kind:'window',value:''}})
      }}>
        <option value="auto">检测通过后自动继续</option>
        <option value="verify">手动交还，电脑复查</option>
        <option value="manual">人工确认后直接继续</option>
      </select>
    </label>
    {plan.resume!=='manual' && <div className="space-y-2 p-3 bg-slate-50 rounded-xl border border-slate-200">
      <span className="font-medium">复查条件</span>
      <Rule rule={plan.check || {kind:'window',value:''}} cdp={workflow.settings.cdp_url}
        change={check=>updateParam('takeover_plan',{...plan,check})}/>
      <p className="text-slate-500 leading-relaxed">{plan.check?.kind?.startsWith('web_')
        ? '网页检测需在流程中先连接网页。单步试跑可改用桌面文字或图片。'
        : '选一个仅在成功后出现的标记，例如登录后的账号菜单。'}</p>
    </div>}
    <details className="af-fold space-y-2.5">
      <summary>更多设置 · {p.timeout_sec===0 && p.takeover_plan ? '一直等待' : `等待 ${p.timeout_sec ?? 300} 秒`}</summary>
      {form.text('prompt','操作说明（选填）','',{className:'af-input text-xs'})}
      {form.select('capture_mode','待办截图与取景','full_screen',[
        {value:'none',label:'不附截图 · 完整桌面'},
        {value:'region',label:'框选区域'},
        {value:'window',label:'指定窗口'},
        {value:'full_screen',label:'附桌面截图'},
        {value:'web_selector',label:'网页元素截图 · 远控显示桌面'},
      ])}
      {p.capture_mode==='region'&&!region && <p className="text-amber-700">请先框选操作区域。</p>}
      {p.capture_mode==='window' && renderWindowPicker('window_title','截图窗口标题')}
      {p.capture_mode==='web_selector' && <>
        <button type="button" className="af-btn-secondary w-full" disabled={!!busyTool} onClick={()=>handlePickWebElement('web_selector')}>
          <Globe size={14}/>拾取网页元素
        </button>
        {form.text('web_selector',null,'',{placeholder:'CSS 或 XPath 选择器'})}
      </>}
      {form.number('timeout_sec','等待响应（秒）',300,{min:0})}
      <p className="text-slate-500">接管时暂停计时，离开后重新计算。{p.takeover_plan && '填 0 一直等待。'}</p>
      {form.select('on_reject','拒绝时','fail',[
        {value:'fail',label:'终止报错'},{value:'skip_item',label:'跳过本条'},{value:'skip_remaining',label:'结束流程'},{value:'continue',label:'继续下一步'},
      ])}
      {form.text('save_to','结果存入变量名','client_feedback')}
    </details>
  </div>
}
