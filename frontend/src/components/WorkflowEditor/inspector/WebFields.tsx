import { t as tr } from '../../../locale'
import React from 'react'
import Editor from '@monaco-editor/react'
import { Globe, CheckCircle2, Loader2, Crosshair, X } from 'lucide-react'
import { SimpleSelect } from '../../ui/select'
import { Switch } from '../../ui/switch'
import type { StepFields } from './useStepFields'
import { CleanFields } from './CleanFields'

export function WebFields({
  step, p, form, updateParam, busyTool, handlePickWebElement, handleVerifyWebSelector, boundText,
}: StepFields & { boundText: React.ReactNode }) {
  const windowMode = (
    <div>
      <label className="af-label">浏览器窗口</label>
      <div className="flex gap-1 rounded-xl bg-slate-100 p-1">
        {[['keep', '默认'], ['normal','普通'], ['maximized', '最大化'], ['fullscreen', '全屏']].map(([value, label]) =>
          <button key={value} type="button" aria-pressed={(p.window_state || 'keep') === value}
            onClick={() => updateParam('window_state', value)}
            className="flex-1 rounded-lg py-1.5 text-xs text-slate-600 hover:text-blue-700 aria-pressed:bg-white aria-pressed:text-blue-700 aria-pressed:shadow-sm">{label}</button>)}
      </div>
    </div>
  )

  return (
    <>
      {['web_connect', 'web_goto', 'http_request'].includes(step.type) && (
        <p className="text-xs text-slate-500">{tr('访问被拒绝或限流（HTTP 403 / 429）时停止本次运行，不自动重试。', 'A 403 or 429 stops this run without retries.')}</p>
      )}

      {step.type === 'web_connect' && (
        <div className="space-y-3">
          {form.select('mode', '浏览器控制模式', 'cdp', [
            { value: 'cdp', label: '接管本机浏览器' },
            { value: 'persistent', label: '独立浏览器' },
          ])}
          {(p.mode !== 'persistent' || !p.headless) && windowMode}
          {(p.mode || 'cdp') === 'cdp' ? (
            <details className="af-fold"><summary>连接设置</summary>
            <SimpleSelect value={p.channel || 'chrome'} onValueChange={v => updateParam('channel',v)}
              options={[{value:'chrome',label:'Chrome'},{value:'msedge',label:'Edge'}]}/>
            <div className="mt-2"><label className="af-label">CDP 调试地址</label>{form.text('cdp_url', null, 'http://127.0.0.1:9222')}</div></details>
          ) : (
            <div className="grid grid-cols-2 gap-2.5">
              {form.select('channel', '内核', 'chrome', [
                { value: 'chrome', label: 'Chrome' },
                { value: 'msedge', label: 'Edge' },
              ])}
              <div className="flex items-end pb-1.5"><label className="flex items-center gap-2 text-xs text-[#3f3f46]">{form.checkbox('headless')} 无头模式</label></div>
            </div>
          )}
        </div>
      )}

      {step.type === 'web_goto' && (
        <div className="space-y-3">
          {form.text('url', '网址')}
          <div>
            <p className="text-xs text-slate-500 mb-3">优先使用当前浏览器，未连接时自动启动。</p>
            {windowMode}
          </div>
          <details className="af-fold">
            <summary>加载设置</summary>
            <label className="af-label">等待条件</label>
            {form.select('wait_until', null, 'domcontentloaded', [
              { value: 'domcontentloaded', label: 'DOM 就绪' },
              { value: 'load', label: '完全加载' },
              { value: 'networkidle', label: '网络空闲' },
            ])}
            <label className="af-label mt-3">超时（毫秒）</label>
            <input className="af-input" type="number" min={0} value={p.timeout_ms ?? 30000} onChange={e => updateParam('timeout_ms',Number(e.target.value))}/>
          </details>
        </div>
      )}

      {(step.type === 'web_click' || step.type === 'web_input' || step.type === 'web_wait' || step.type === 'web_extract' || step.type === 'web_select' || step.type === 'web_upload_file' || step.type === 'web_download') && (
        <div className="space-y-3">
          <div className="grid grid-cols-2 gap-2">
            <button onClick={() => handlePickWebElement('selector')} disabled={!!busyTool} className="w-full af-btn-secondary border-[#c7d2fe] bg-[#eef2ff]/60 text-[#4338ca] hover:bg-[#e0e7ff] py-2 text-xs">
              {busyTool === 'webpick' ? <Loader2 className="w-4 h-4 animate-spin" /> : <Globe className="w-4 h-4" />}
              拾取元素
            </button>
            <button onClick={() => handleVerifyWebSelector('selector')} disabled={!!busyTool} className="w-full af-btn-secondary border-[#bbf7d0] bg-[#f0fdf4]/70 text-[#15803d] hover:bg-[#dcfce7] py-2 text-xs">
              {busyTool === 'webverify' ? <Loader2 className="w-4 h-4 animate-spin" /> : <CheckCircle2 className="w-4 h-4" />}
              验证能否点到
            </button>
          </div>
          {!p.selector && form.text('selector', '元素选择器', '', { placeholder: '点击上方「拾取元素」自动生成' })}
          {step.type === 'web_click' && (
            <div className="space-y-2.5">
              {form.select('action', '触发动作', 'click', [
                { value: 'click', label: '点击元素（默认）' },
                { value: 'hover', label: '仅鼠标悬停（展开「筛选」等悬停下拉菜单）' },
              ])}
              <div className="p-2.5 rounded-xl bg-[#fafafa] border border-[#eceef2] space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[11px] font-semibold text-[#334155]">点击后确认目标状态（未出现自动补点）</span>
                  {p.until_selector ? (
                    <button
                      type="button"
                      onClick={() => updateParam('until_selector', '')}
                      className="text-[10.5px] text-[#71717a] hover:text-[#dc2626] flex items-center gap-0.5"
                    >
                      <X className="w-3 h-3" /> 关闭
                    </button>
                  ) : null}
                </div>
                <div className="flex items-center gap-1.5">
                  <input
                    className="af-input font-mono text-xs flex-1"
                    value={p.until_selector ?? ''}
                    onChange={(e) => updateParam('until_selector', e.target.value)}
                    placeholder="选填：期待出现的目标选择器（如单人私信输入框）"
                  />
                  <button
                    type="button"
                    onClick={() => handlePickWebElement('until_selector')}
                    disabled={!!busyTool}
                    className="af-btn-secondary px-2.5 py-1.5 text-xs shrink-0"
                    title="从页面拾取期待出现的目标元素"
                  >
                    <Crosshair className="w-3.5 h-3.5 text-[#2563eb]" /> 拾取
                  </button>
                </div>
                {String(p.until_selector || '').trim() ? (
                  <div className="grid grid-cols-3 gap-1.5">
                    {form.select('until_state', '目标状态', 'visible', [
                      { value: 'visible', label: '变为可见' },
                      { value: 'hidden', label: '变为隐藏' },
                      { value: 'attached', label: '已挂载' },
                    ])}
                    {form.number('until_timeout_ms', '单次等待(ms)', 2200, { min: 300, max: 15000, step: 200 })}
                    {form.number('until_attempts', '最多尝试(次)', 3, { min: 1, max: 10 })}
                  </div>
                ) : (
                  <p className="text-[10.5px] text-[#71717a] leading-snug">
                    适合「点第 1 下只弹列表、再点第 2 下才出聊天框（有时 1 下直接出）」等场景：已出现立即放行，未出现自动补点。
                  </p>
                )}
              </div>
            </div>
          )}
          {step.type === 'web_wait' && (p.selector
            ? <SimpleSelect value={p.state || 'visible'} onValueChange={v => updateParam('state',v)}
                options={[{value:'visible',label:'等待可见'},{value:'hidden',label:'等待隐藏'},{value:'attached',label:'等待出现'},{value:'detached',label:'等待移除'}]} />
            : <p className="text-xs text-slate-500">留空时等待网络空闲</p>)}
          {step.type === 'web_input' && (
            <>
              {boundText}
              <div className="flex gap-4 text-xs text-[#3f3f46]">
                <label className="flex items-center gap-1.5">{form.checkbox('clear_before')} 先清空</label>
                <label className="flex items-center gap-1.5">{form.checkbox('press_enter')} 输入后回车</label>
              </div>
            </>
          )}
          {step.type === 'web_extract' && (
            <>
              <div className="grid grid-cols-2 gap-2">
                {form.select('extract_type', '提取类型', 'inner_text', [
                  { value: 'inner_text', label: '元素文本' },
                  { value: 'all_texts', label: '全部列表' },
                  { value: 'value', label: '输入框值' },
                  { value: 'attr', label: '元素属性' },
                  { value: 'html', label: 'HTML' },
                ])}
                {form.text('save_to', '存入变量', 'web_data')}
              </div>
              {p.extract_type === 'attr' && form.text('attr_name', '属性名 (如 href / src / data-id)', 'href', { className: "af-input font-mono text-xs" })}
            </>
          )}
          {(step.type === 'web_click' || step.type === 'web_input' || step.type === 'web_extract') && (
            <label className="flex items-center gap-1.5 text-xs text-[#15803d] font-medium cursor-pointer">
              {form.checkbox('within_current_card')}
              限定当前循环卡片内（卡片循环内部推荐使用）
            </label>
          )}
          {step.type === 'web_select' && (
            <div className="grid grid-cols-2 gap-2">
              {form.text('label', '选项文字 Label', '', { className: "af-input text-xs" })}
              {form.text('value', '或 Value')}
            </div>
          )}
          {step.type === 'web_upload_file' && (
            <>
              <label className="af-label">要上传的文件路径（每行一个，可为绝对路径或相对 data 目录）</label>
              <textarea
                className="af-input font-mono text-xs min-h-[72px]"
                value={p.file_path ?? ''}
                onChange={e => updateParam('file_path', e.target.value)}
                placeholder={'C:\\Users\\me\\Documents\\report.pdf\n多个文件可每行填写一个路径'}
              />
              <div className="grid grid-cols-2 gap-2">
                {form.number('timeout_ms', '超时（毫秒）', 10000, { min: 1000, step: 1000 })}
              </div>
              <label className="flex items-center gap-1.5 text-xs text-[#15803d] font-medium cursor-pointer">
                {form.checkbox('within_current_card')}
                限定当前循环卡片内（卡片循环内部推荐使用）
              </label>
            </>
          )}
          {step.type === 'web_download' && (
            <>
              <p className="text-[11px] text-[#71717a] leading-snug">
                填写下载按钮选择器，或直接填写文件 URL；两者同时填写时优先点击按钮并等待浏览器下载。
              </p>
              {form.text('url', '直接下载 URL（选填）', '', { placeholder: 'https://example.com/export.xlsx' })}
              <div className="grid grid-cols-2 gap-2">
                {form.text('filename', '保存文件名（选填）', '', { placeholder: '留空使用站点文件名' })}
                {form.text('save_dir', '保存目录（选填）', '', { placeholder: '默认 data/downloads' })}
              </div>
              <div className="grid grid-cols-2 gap-2">
                {form.text('save_to', '文件路径存入变量', 'download_path')}
                {form.number('timeout_ms', '超时（毫秒）', 30000, { min: 1000, step: 1000 })}
              </div>
              <label className="flex items-center gap-1.5 text-xs text-[#15803d] font-medium cursor-pointer">
                {form.checkbox('within_current_card')}
                限定当前循环卡片内（卡片循环内部推荐使用）
              </label>
            </>
          )}
          <details className="af-fold space-y-2.5">
            <summary>
              选择器与输入细节（高级）{p.selector ? ` · ${String(p.selector).slice(0, 22)}` : ''}
            </summary>
            {form.text('selector', 'CSS / XPath 选择器')}
            {Array.isArray(p.selector_candidates) && p.selector_candidates.length > 1 && (
              <div className="text-[11px] text-[#52525b] bg-[#fafafa] border border-[#e4e4e7] rounded-lg px-2.5 py-1.5">
                已保存 {p.selector_candidates.length - 1} 个备用自愈选择器
              </div>
            )}
            {step.type === 'web_input' && (
              <div className="grid grid-cols-2 gap-2">
                {form.select('input_mode', '输入方式', 'fill', [
                  { value: 'fill', label: 'Fill 直接填值' },
                  { value: 'type', label: 'Type 拟真逐字' },
                  { value: 'paste', label: 'Paste 粘贴' },
                ])}
                {form.number('delay_ms', '间隔(ms)', 35, { className: "af-input font-mono" })}
              </div>
            )}
            {step.type === 'web_extract' && <CleanFields p={p} updateParam={updateParam} clipboard />}
          </details>
        </div>
      )}

      {step.type === 'web_eval_js' && (
        <div className="space-y-3">
          <div className="border border-slate-200 rounded-xl overflow-hidden h-44">
            <Editor height="100%" defaultLanguage="javascript" theme="light" value={p.script ?? ''} onChange={(v) => updateParam('script', v || '')} options={{ minimap: { enabled: false }, fontSize: 12, lineNumbers: 'off', scrollBeyondLastLine: false }} />
          </div>
          {form.text('save_to', '返回值存入变量', 'js_result', { className: "af-input font-mono" })}
        </div>
      )}

      {step.type === 'web_switch_tab' && (
        <div className="space-y-3">
          <label className="flex items-center justify-between gap-2 p-2.5 rounded-xl bg-[#fafafa] border border-[#eceef2] text-xs text-[#27272a]">
            <span>关闭当前活动标签页（自动切回上一页签）</span>
            <Switch checked={!!p.close_current} onCheckedChange={(v) => updateParam('close_current', v)} />
          </label>
          {form.text('match', '切换至标题/URL关键词（选填）', '', { className: "af-input" })}
          {form.text('new_url', '或打开新标签页 URL（选填）')}
        </div>
      )}

      {step.type === 'web_scroll' && (
        <div className="space-y-3">
          {form.number('delta_y', '垂直滚动像素', 600, { className: "af-input font-mono" })}
          {form.text('selector', '或滚动到元素选择器')}
        </div>
      )}
    </>
  )
}
