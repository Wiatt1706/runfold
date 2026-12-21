import { Plus, ShieldCheck, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { api } from '../../api/client'
import type { ScreenCondition, WorkflowSettings } from '../../types'

const kinds = {
  web_visible: ['网页可见元素', '填写 CSS 或 XPath 选择器'],
  web_text: ['网页可见文字', '例如 发送消息'],
  web_url: ['网页网址包含', '例如 /user/ 或 search'],
  window: ['桌面窗口标题', '填写窗口标题关键词'],
  screen_text: ['桌面文字识别', '填写屏幕上的文字'],
  screen_image: ['桌面图片', '填写模板文件名'],
}
export function Rule({rule, change, cdp}: {rule:ScreenCondition; change:(next:ScreenCondition)=>void;cdp?:string}) {
  const [busy,setBusy]=useState(false)
  const [message,setMessage]=useState('')
  async function pick(){
    setBusy(true)
    setMessage('')
    try {
      const web=rule.kind==='web_visible'
      const result=web?await api.pickWebElement(cdp):await api.cropRegion(true,'检测条件',{auto_hide_studio:true})
      if(!result.cancelled){
        const value=web?result.selector:result.filename
        if(value)change({...rule,value})
        else setMessage('未能取得目标，请重新选择')
      }
    }catch(e:any){setMessage(e.message)}
    finally{setBusy(false)}
  }
  return <div className="grid gap-2 min-w-0 flex-1">
    <select className="af-input text-xs" aria-label="检测方式" value={rule.kind}
      onChange={e=>change({...rule,kind:e.target.value as ScreenCondition['kind'],value:'',window:''})}>
      {Object.entries(kinds).map(([value,[label]])=><option key={value} value={value}>{label}</option>)}
    </select>
    <input className="af-input text-xs" aria-label="检测目标" required placeholder={kinds[rule.kind][1]}
      value={rule.value} onChange={e=>change({...rule,value:e.target.value})}/>
    {(rule.kind==='web_visible'||rule.kind==='screen_image') && <button type="button" className="af-btn-secondary text-xs"
      disabled={busy} onClick={pick}>{busy?'正在拾取…':rule.kind==='web_visible'?'从浏览器拾取元素':'框选桌面图片'}</button>}
    {message && <p role="alert" className="text-red-700">{message}</p>}
    {rule.kind.startsWith('screen_') && <input className="af-input text-xs" value={rule.window || ''}
      placeholder="限定窗口名称（可选）" aria-label="限定窗口名称" onChange={e=>change({...rule,window:e.target.value})}/>}
  </div>
}

export function WorkflowChecks({settings, change}:{settings:WorkflowSettings; change:(s:WorkflowSettings)=>void}) {
  const rules = settings.interruption_rules || []
  const setRules = (newRules:ScreenCondition[])=>change({...settings,interruption_rules:newRules})
  return <div className="rounded-2xl border border-blue-100 bg-blue-50/40 p-3.5 space-y-3 text-xs">
    <div className="flex items-center gap-2 font-semibold text-blue-800"><ShieldCheck size={16}/>异常与人工接管</div>
    <p className="text-slate-600 leading-relaxed">步骤前后发现任一提示就暂停，并通知手机。处理后复查，确认提示消失再继续。网页停止规则优先。</p>
    {rules.map((r,i)=><div key={i} className="flex items-start gap-1.5">
      <Rule rule={r} cdp={settings.cdp_url} change={next=>setRules(rules.map((v,k)=>i===k?next:v))}/>
      <button type="button" aria-label="删除异常条件" className="p-2 text-slate-500 hover:text-red-600"
        onClick={()=>setRules(rules.filter((_,k)=>i!==k))}><Trash2 size={15}/></button>
    </div>)}
    <button type="button" className="af-btn-secondary text-xs" disabled={rules.length>=12}
      onClick={()=>setRules([...rules,{kind:'web_text',value:''}])}><Plus size={14}/>添加异常条件</button>
    <label className="flex items-start gap-2"><input type="checkbox" className="mt-0.5" checked={settings.assist_on_error || false}
      onChange={e=>change({...settings,assist_on_error:e.target.checked})}/>步骤出错时先请人处理，暂停自动重试和跳过</label>
    <label className="flex items-center gap-3 justify-between">等待人工响应（秒）
      <input type="number" className="af-input text-xs max-w-24" min={0} max={3600} value={settings.assist_timeout_sec ?? 180}
        onChange={e=>change({...settings,assist_timeout_sec:Math.min(3600,Math.max(0,Math.round(+e.target.value)))})}/>
    </label>
    <p className="text-slate-500">填 0 可一直等。接管中不限时，断开后重新等待响应，超时将停止流程。</p>
    <p className="text-slate-500">关键操作还可在步骤属性里设置完成条件。桌面识字较慢，优先选网页元素或窗口标题。</p>
  </div>
}

export function StepPrecondition({rule,web,change,cdp}:{rule?:ScreenCondition;web:boolean;change:(r?:ScreenCondition)=>void;cdp?:string}) {
  return <div className="rounded-xl bg-slate-50 border border-slate-200 p-3 text-xs">
    <label className="flex gap-2 items-center font-medium"><input type="checkbox" checked={!!rule}
      onChange={e=>change(e.target.checked?{kind:web?'web_visible':'window',value:'',timeout_sec:8,on_fail:'retry_prev'}:undefined)}/>
      执行前检查前置条件（步骤门禁）</label>
    {rule && <div className="space-y-2.5 mt-2.5">
      <Rule rule={rule} change={change} cdp={cdp}/>
      <div className="grid grid-cols-2 gap-2">
        <label className="block">等待上限（秒）
          <input className="af-input text-xs mt-1" type="number" min={0} max={120} value={rule.timeout_sec ?? 8}
            onChange={e=>change({...rule,timeout_sec:Math.max(0,Math.min(120,Math.round(+e.target.value)))})}/></label>
        <label className="block">未满足时策略
          <select className="af-input text-xs mt-1" value={rule.on_fail || 'retry_prev'}
            onChange={e=>change({...rule,on_fail:e.target.value as ScreenCondition['on_fail']})}>
            <option value="retry_prev">自动补触发上一步</option>
            <option value="assist">暂停通知手机协助</option>
            <option value="fail">直接报错阻止执行</option>
          </select>
        </label>
      </div>
      <p className="text-slate-600 leading-relaxed">确保上一步效果已真实生效且满足本步执行前提，未就绪时自动回溯重触发上一步或拦截，绝不盲目执行。</p>
    </div>}
  </div>
}

export function StepCheck({rule,web,change,cdp}:{rule?:ScreenCondition;web:boolean;change:(r?:ScreenCondition)=>void;cdp?:string}) {
  return <div className="rounded-xl bg-slate-50 border border-slate-200 p-3 text-xs">
    <label className="flex gap-2 items-center font-medium"><input type="checkbox" checked={!!rule}
      onChange={e=>change(e.target.checked?{kind:web?'web_text':'window',value:'',timeout_sec:15}:undefined)}/>
      执行后检查完成条件</label>
    {rule && <div className="space-y-2.5 mt-2.5">
      <Rule rule={rule} change={change} cdp={cdp}/>
      <label className="flex justify-between items-center">等待上限（秒）
        <input className="af-input text-xs max-w-24" type="number" min={0} max={120} value={rule.timeout_sec ?? 15}
          onChange={e=>change({...rule,timeout_sec:Math.max(0,Math.min(120,Math.round(+e.target.value)))})}/></label>
      <p className="text-slate-600 leading-relaxed">选择只有成功后才出现的标记。超时通知手机，复查通过才继续，不重复执行这一步。</p>
    </div>}
  </div>
}
