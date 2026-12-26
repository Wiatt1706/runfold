import { CheckSquare, Crosshair, Crop, Globe, MessageSquareText, MonitorSmartphone, Database } from 'lucide-react'
import { Switch } from '../../ui/switch'
import { SimpleSelect } from '../../ui/select'
import { cn } from '../../../lib/utils'
import type { StepFields } from './useStepFields'
import { TakeoverFields, startTakeover } from './TakeoverFields'

const ASSIST_MODES = [
  { id: 'remote_takeover', label: '手机接管屏幕', desc: '滑块 / 拼图 / 人工验证', icon: MonitorSmartphone },
  { id: 'text_input', label: '手机回复文字', desc: '图形验证码 / 文本反写', icon: MessageSquareText },
  { id: 'click_point', label: '手机点图定位', desc: '点击截图回传位置', icon: Crosshair },
  { id: 'confirm', label: '确认 / 多选', desc: '人工放行或分支选择', icon: CheckSquare },
] as const

export function AssistanceFields(fields: StepFields) {
  const { step, p, form, updateParam, updateParams, busyTool, handlePickPoint, handleCropTemplate,
    handlePickWebElement, renderWindowPicker, loadAuxData, pools, breadcrumb } = fields
  const activeMode = p.approval_type === 'choice' ? 'confirm' : (p.approval_type || 'text_input')
  if (step.type === 'human_approval' && activeMode === 'remote_takeover') {
    return <TakeoverFields key={step.id} fields={fields} modes={ASSIST_MODES}/>
  }
  return (
    <>
      {/* ---- Simplified Remote Human Assistance Inspector ---- */}
      {step.type === 'human_approval' && (
        <div className="space-y-3">
          {/* 4 Intuitive Visual Mode Cards */}
          <div>
            <label className="af-label">协助方式</label>
            <div className="grid grid-cols-2 gap-1.5">
              {ASSIST_MODES.map((m) => {
                const Icon = m.icon
                const selected = activeMode === m.id
                return (
                  <button
                    key={m.id}
                    type="button"
                    onClick={() => {
                      if (m.id === 'remote_takeover') {
                        updateParams(startTakeover(p))
                      } else if (m.id === 'confirm') {
                        updateParam('approval_type', p.approval_type === 'choice' ? 'choice' : 'confirm')
                      } else {
                        updateParam('approval_type', m.id)
                      }
                    }}
                    className={cn(
                      'flex items-start gap-2 p-2.5 rounded-xl border text-left transition',
                      selected
                        ? 'border-[#2563eb] bg-[#eff6ff]/70 text-[#1d4ed8] shadow-2xs'
                        : 'border-[#e4e4e7] bg-white text-[#52525b] hover:border-[#cbd5e1]'
                    )}
                  >
                    <Icon className="w-4 h-4 mt-0.5 shrink-0" />
                    <span className="min-w-0">
                      <span className="block text-xs font-semibold leading-tight">{m.label}</span>
                      <span className="block text-[10.5px] opacity-75 mt-0.5 leading-snug">{m.desc}</span>
                    </span>
                  </button>
                )
              })}
            </div>
          </div>

          {/* Core 1-2 Fields per Mode */}
          <label className="flex items-center justify-between gap-2 p-2.5 rounded-xl bg-[#fafafa] border border-[#eceef2] text-xs text-[#27272a]">
            <span>
              <span className="font-medium block">自动放行（跳过人工确认）</span>
              <span className="text-[10.5px] text-[#71717a]">开启后本步骤自动批准继续执行，无需在手机端点击确认</span>
            </span>
            <Switch checked={!!p.auto_approve} onCheckedChange={(v) => updateParam('auto_approve', v)} />
          </label>
          {form.text('title', '给手机端显示的提示标题', '', {
            className: 'af-input',
            placeholder: '如：请输入验证码 / 确认是否继续',
          })}

          <div>
            <label className="af-label">操作说明（选填）</label>
            <textarea
              rows={2}
              className="af-input text-xs"
              placeholder="补充给手机操作者的说明"
              value={p.prompt ?? ''}
              onChange={(e) => updateParam('prompt', e.target.value)}
            />
          </div>

          {activeMode === 'confirm' && (
            <div className="space-y-2">
              <label className="flex items-center justify-between text-xs text-[#3f3f46]">
                <span>使用自定义按钮选项</span>
                <Switch
                  checked={p.approval_type === 'choice'}
                  onCheckedChange={(v) => updateParam('approval_type', v ? 'choice' : 'confirm')}
                />
              </label>
              {p.approval_type === 'choice' && (
                <div>
                  <label className="af-label">按钮文字（逗号分隔）</label>
                  <input
                    className="af-input text-xs"
                    value={Array.isArray(p.options) ? p.options.join(', ') : p.options || ''}
                    onChange={(e) => updateParam('options', e.target.value)}
                    placeholder="继续提交, 跳过此单, 重新处理"
                  />
                </div>
              )}
            </div>
          )}

          {(activeMode === 'text_input' || activeMode === 'click_point') && (
            <div className="space-y-2 p-2.5 rounded-xl bg-[#fafafa] border border-[#eceef2]">
              <button type="button" onClick={() => handleCropTemplate(false)} disabled={!!busyTool} className="af-btn-secondary w-full text-xs">
                <Crop className="w-3.5 h-3.5 text-[#d97706]" />
                {p.region ? `重选截图区域 (${p.region.width}×${p.region.height})` : '框选发给手机的截图区域（默认全屏）'}
              </button>
              {activeMode === 'text_input' && (
                <>
                  <label className="flex items-center justify-between text-xs text-[#27272a]">
                    <span>回复后自动填入桌面输入框</span>
                    <Switch checked={!!p.auto_type_desktop} onCheckedChange={(v) => updateParam('auto_type_desktop', v)} />
                  </label>
                  {p.auto_type_desktop && (
                    <button
                      type="button"
                      onClick={() => handlePickPoint('approval_target')}
                      disabled={!!busyTool}
                      className="af-btn-secondary w-full text-xs"
                    >
                      <Crosshair className="w-3.5 h-3.5 text-[#0891b2]" />
                      {p.target_x != null && p.target_y != null
                        ? `重选输入框位置 (${p.target_x}, ${p.target_y})`
                        : '拾取目标输入框位置（留空则在当前光标输入）'}
                    </button>
                  )}
                </>
              )}
              {activeMode === 'click_point' && (
                <label className="flex items-center justify-between text-xs text-[#27272a]">
                  <span>收到标点后自动点击该位置</span>
                  <Switch checked={p.auto_click_point !== false} onCheckedChange={(v) => updateParam('auto_click_point', v)} />
                </label>
              )}
            </div>
          )}

          {/* Folded Advanced Settings */}
          <details className="af-fold space-y-2.5">
            <summary>
              截图范围、变量与超时（高级）· 超时 {p.timeout_sec ?? 300}秒
            </summary>
            {form.select('capture_mode', '发给手机的预览截图范围', 'region', [
              { value: 'full_screen', label: '整个桌面屏幕' },
              { value: 'region', label: '框选区域' },
              { value: 'web_selector', label: '网页元素选择器（CDP）' },
              { value: 'window', label: '指定桌面窗口' },
              { value: 'none', label: '不附带截图' },
            ])}
            {p.capture_mode === 'web_selector' && (
              <div className="space-y-1.5">
                <button type="button" onClick={() => handlePickWebElement('web_selector')} disabled={!!busyTool} className="af-btn-secondary w-full text-xs">
                  <Globe className="w-3.5 h-3.5 text-[#4f46e5]" /> 从浏览器拾取截图元素
                </button>
                {form.text('web_selector', null, '', { placeholder: '例如 img.captcha-img' })}
              </div>
            )}
            {p.capture_mode === 'window' && renderWindowPicker('window_title', '截图窗口标题')}
            {activeMode === 'text_input' && (
              <div className="space-y-2 pt-2 border-t border-[#eceef2]">
                <div className="flex flex-wrap gap-3 text-xs text-[#27272a]">
                  <label className="flex items-center gap-1.5">{form.checkbox('clear_before')} 写入前清空</label>
                  <label className="flex items-center gap-1.5">{form.checkbox('press_enter')} 写入后回车</label>
                </div>
                {p.auto_type_desktop && p.target_x != null && p.target_y != null && (
                  <div className="grid grid-cols-2 gap-2">
                    <input type="number" className="af-input font-mono text-xs" placeholder="目标 X" value={p.target_x ?? ''} onChange={(e) => updateParam('target_x', e.target.value === '' ? null : Number(e.target.value))} />
                    <input type="number" className="af-input font-mono text-xs" placeholder="目标 Y" value={p.target_y ?? ''} onChange={(e) => updateParam('target_y', e.target.value === '' ? null : Number(e.target.value))} />
                  </div>
                )}
                {form.text('auto_input_selector', '网页输入框选择器（可选）', '', { placeholder: '如 input.captcha' })}
              </div>
            )}
              <label className="flex items-center justify-between text-xs text-[#3f3f46]">
                <span>允许手机端临时切换为「接管屏幕」</span>
                <Switch checked={p.allow_takeover !== false} onCheckedChange={(v) => updateParam('allow_takeover', v)} />
              </label>
            <div className="grid grid-cols-2 gap-2">
              {form.number('timeout_sec', '等待超时(秒)', 300)}
              {form.select('on_reject', '拒绝时策略', 'fail', [
                { value: 'fail', label: '终止报错' },
                { value: 'skip_item', label: '跳过本条（循环内进入下一项）' },
                { value: 'skip_remaining', label: '结束整个流程' },
                { value: 'continue', label: '继续下一步' },
              ])}
            </div>
            {form.text('save_to', '结果存入变量名', 'client_feedback')}
          </details>
        </div>
      )}

      {/* ---- Consumable Data Pool & Multidimensional Table Inspector ---- */}
      {(step.type === 'pool_pop' || step.type === 'pool_push' || step.type === 'pool_update' || step.type === 'pool_find') && (() => {
        const selectedPool = pools.find(pl => (p.pool_id && pl.id === p.pool_id) || pl.name === p.pool_name || pl.id === p.pool_name)
        const writableFields = (selectedPool?.fields || []).filter(f => !['lookup', 'rollup'].includes(f.field_type))
        const poolViews = selectedPool?.views || []
        const cellsObj: Record<string, any> = p.cells && typeof p.cells === 'object' ? p.cells : {}
        const updateCell = (key: string, val: any) => {
          const next = { ...cellsObj }
          if (val === '' || val === undefined) delete next[key]
          else next[key] = val
          updateParam('cells', next)
        }
        return (
          <div className="space-y-3 p-3.5 rounded-xl bg-[#fafafa] border border-[#eceef2]">
            <div className="flex items-center justify-between">
              <span className="flex items-center gap-1.5 text-xs font-semibold text-[#1d4ed8]">
                <Database className="w-4 h-4" /> {step.type === 'pool_update' ? '更新数据行' : step.type === 'pool_find' ? '查询数据表' : '数据表'}
              </span>
              <button type="button" onClick={loadAuxData} className="text-[11px] text-[#2563eb] hover:underline">刷新</button>
            </div>
            <div>
              <label className="af-label">{step.type === 'pool_update' ? '目标数据表（留空默认取当前循环表）' : '选择数据表'}</label>
              <SimpleSelect
                className="text-xs"
                value={selectedPool?.name || p.pool_name || ''}
                onValueChange={(v) => {
                  const matched = pools.find(pl => pl.name === v || pl.id === v)
                  updateParams({ pool_id: matched?.id || '', pool_name: matched?.name || v })
                }}
                options={[
                  { value: '', label: step.type === 'pool_update' ? '-- 自动跟随当前循环数据表 --' : '-- 请选择数据表 --' },
                  ...pools.map((pl) => ({
                    value: pl.name,
                    label: `${pl.name} [${pl.mode === 'consume_once' ? '用完即消' : pl.mode === 'cycle' ? '循环' : '随机'} · 余 ${pl.available_count} 条]`,
                  })),
                ]}
              />
            </div>

            {step.type === 'pool_pop' && (
              <>
                {poolViews.length > 0 && form.select('view_id', '限定视图（选填）', '', [
                  { value: '', label: '全部可用记录' },
                  ...poolViews.map(v => ({ value: v.id, label: `视图 · ${v.name}` })),
                ])}
                {breadcrumb?.some(({ step: parent }) => ['loop', 'loop_list'].includes(parent.type)) &&
                  selectedPool?.mode === 'consume_once' && (
                  <label className="flex items-center justify-between gap-2 rounded-xl bg-blue-50 px-3 py-2 text-xs text-blue-800">
                    {p.fresh ? '额外消耗一条' : '同一轮复用同一条'}
                    <Switch checked={!p.fresh} onCheckedChange={v => updateParam('fresh', !v)} />
                  </label>
                )}
                <div className="grid grid-cols-2 gap-2.5">
                  {form.text('save_to', '存入变量', 'pool_item')}
                  {form.select('on_empty', '池空时动作', 'skip_remaining', [
                    { value: 'skip_remaining', label: '优雅结束流程' },
                    { value: 'continue', label: '置空继续' },
                    { value: 'fail', label: '报错终止' },
                  ])}
                </div>
                <div className="text-[11px] text-[#52525b] bg-white p-2.5 rounded-lg border border-[#eceef2] leading-relaxed">
                  引用结果 <code>{'{{' + (p.save_to || 'pool_item') + '}}'}</code> · 行 ID <code>{'{{' + (p.save_to || 'pool_item') + '_id}}'}</code>
                </div>
              </>
            )}

            {step.type === 'pool_push' && (
              <>
                {writableFields.length > 0 && (
                  <div className="space-y-2 rounded-lg border border-[#eceef2] bg-white p-2.5">
                    <div className="text-[11px] font-medium text-[#334155]">按字段映射写入（支持 {'{{变量}}'}，关联列填行 ID 如 {'{{row._id}}'}）</div>
                    {writableFields.map(f => (
                      <div key={f.id} className="space-y-0.5">
                        <label className="text-[10.5px] text-[#64748b]">{f.name} <span className="font-mono opacity-70">({f.field_type})</span></label>
                        <input
                          className="af-input font-mono text-xs h-7"
                          value={cellsObj[f.field_key] ?? ''}
                          onChange={e => updateCell(f.field_key, e.target.value)}
                          placeholder={f.field_type === 'link' ? '如 {{row._id}}' : `填入 ${f.name}`}
                        />
                      </div>
                    ))}
                  </div>
                )}
                <details open={!writableFields.length}>
                  <summary className="text-[11px] text-[#64748b] cursor-pointer">
                    {writableFields.length ? '或使用原始文本 / JSON 写入' : '要写入的值（文本或 JSON，支持 {{变量}}）'}
                  </summary>
                  <textarea rows={3} className="af-input font-mono text-xs mt-1.5" value={p.value ?? ''} onChange={(e) => updateParam('value', e.target.value)} />
                </details>
              </>
            )}

            {step.type === 'pool_update' && (
              <>
                {form.text('row_id', '指定行 ID（留空自动更新本轮循环行）', '', { placeholder: '留空自动关联本轮行，或填 {{row._id}}' })}
                {writableFields.length > 0 ? (
                  <div className="space-y-2 rounded-lg border border-[#eceef2] bg-white p-2.5">
                    <div className="text-[11px] font-medium text-[#334155]">要更新的字段（留空的字段保持原值不变）</div>
                    {writableFields.map(f => (
                      <div key={f.id} className="space-y-0.5">
                        <label className="text-[10.5px] text-[#64748b]">{f.name}</label>
                        <input
                          className="af-input font-mono text-xs h-7"
                          value={cellsObj[f.field_key] ?? ''}
                          onChange={e => updateCell(f.field_key, e.target.value)}
                          placeholder={`新值（支持 {{变量}}）`}
                        />
                      </div>
                    ))}
                  </div>
                ) : (
                  <div>
                    <label className="af-label">更新字段 JSON（如 {'{"结果":"{{ai_reply}}"}'}）</label>
                    <textarea
                      rows={3}
                      className="af-input font-mono text-xs"
                      value={typeof p.cells === 'string' ? p.cells : Object.keys(cellsObj).length ? JSON.stringify(cellsObj, null, 2) : ''}
                      onChange={e => updateParam('cells', e.target.value)}
                    />
                  </div>
                )}
                {form.select('status', '更新队列状态', '', [
                  { value: '', label: '保持原状态不变' },
                  { value: 'consumed', label: '标为已使用 (consumed)' },
                  { value: 'available', label: '恢复可用 (available)' },
                ])}
              </>
            )}

            {step.type === 'pool_find' && (
              <>
                <div className="grid grid-cols-2 gap-2">
                  {writableFields.length > 0 ? form.select('field_key', '匹配字段', writableFields[0]?.field_key || '', [
                    { value: '', label: '-- 选择字段 --' },
                    ...writableFields.map(f => ({ value: f.field_key, label: f.name })),
                  ]) : form.text('field_key', '匹配字段名', '')}
                  {form.select('op', '匹配条件', 'eq', [
                    { value: 'eq', label: '等于 (=)' },
                    { value: 'contains', label: '包含' },
                    { value: 'is_not_empty', label: '非空' },
                  ])}
                </div>
                {p.op !== 'is_not_empty' && form.text('value', '匹配值（支持 {{变量}}）', '')}
                {form.text('save_to', '结果存入变量', 'found_row')}
                <label className="flex items-center justify-between text-xs text-[#334155]">
                  <span>找不到时自动新增一行 (Upsert)</span>
                  <Switch checked={!!p.create_if_missing} onCheckedChange={v => updateParam('create_if_missing', v)} />
                </label>
                <div className="text-[11px] text-[#52525b] bg-white p-2 rounded-lg border border-[#eceef2]">
                  是否命中 <code>{'{{' + (p.save_to || 'found_row') + '_found}}'}</code> · 行 ID <code>{'{{' + (p.save_to || 'found_row') + '_id}}'}</code>
                </div>
              </>
            )}
          </div>
        )
      })()}
    </>
  )
}
