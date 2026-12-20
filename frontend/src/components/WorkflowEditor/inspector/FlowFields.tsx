import { t as tr } from '../../../locale'
import { useState } from 'react'
import { Zap, Clock } from 'lucide-react'
import { SimpleSelect } from '../../ui/select'
import { Switch } from '../../ui/switch'
import { cn } from '../../../lib/utils'
import type { StepFields } from './useStepFields'
import { ConditionFields } from './ConditionFields'

export function FlowFields(fields: StepFields) {
  const { step, p, form, updateParam, updateParams, readinessFields, pools } = fields
  const [showWaitTune, setShowWaitTune] = useState(false)
  return (
    <>
      {step.type === 'wait' && (
        <div className="space-y-3">
          {/* 方式二选一：一眼选定，不需要读说明 */}
          <div className="grid grid-cols-2 gap-2">
            {[
              { smart: true, icon: <Zap className="w-3.5 h-3.5" />, title: tr('智能等待', 'Smart wait'), sub: tr('就绪后继续', 'Until ready') },
              { smart: false, icon: <Clock className="w-3.5 h-3.5" />, title: tr('固定等待', 'Fixed wait'), sub: tr('按指定时长继续', 'Set duration') },
            ].map((m) => {
              const active = !!p.smart_wait === m.smart
              return (
                <button
                  key={String(m.smart)}
                  type="button"
                  onClick={() => !active && updateParams({ smart_wait: m.smart, min_ms: m.smart ? 240 : '', max_ms: '' })}
                  className={cn(
                    'flex items-start gap-2 p-2.5 rounded-xl border text-left transition',
                    active
                      ? 'border-[#2563eb] bg-[#eff6ff]/60 text-[#1d4ed8]'
                      : 'border-[#e4e4e7] bg-white text-[#52525b] hover:border-[#cbd5e1]'
                  )}
                >
                  <span className="mt-0.5 shrink-0">{m.icon}</span>
                  <span className="min-w-0">
                    <span className="block text-xs font-semibold">{m.title}</span>
                    <span className="block text-[11px] opacity-75">{m.sub}</span>
                  </span>
                </button>
              )
            })}
          </div>

          {p.smart_wait ? (
            <div className="space-y-2.5">
              <div className="flex flex-wrap gap-1.5">
                {[
                  { label: '快速', cap: '8s', min_ms: 180, idle_cap_ms: 800, max_wait_ms: 8000 },
                  { label: '常规', cap: '10s', min_ms: 240, idle_cap_ms: 1400, max_wait_ms: 10000 },
                  { label: '慢加载', cap: '15s', min_ms: 350, idle_cap_ms: 2500, max_wait_ms: 15000 },
                ].map((preset) => (
                  <button
                    key={preset.label}
                    type="button"
                    onClick={() => updateParams({ min_ms: preset.min_ms, idle_cap_ms: preset.idle_cap_ms, max_wait_ms: preset.max_wait_ms })}
                    className={cn(
                      'px-2.5 py-1 rounded-full text-[11px] border transition',
                      (p.max_wait_ms ?? 10000) === preset.max_wait_ms && (p.idle_cap_ms ?? 1400) === preset.idle_cap_ms
                        ? 'bg-[#eff6ff] border-[#2563eb] text-[#1d4ed8] font-medium'
                        : 'bg-white border-[#e4e4e7] text-[#52525b] hover:bg-[#f4f4f5]'
                    )}
                  >
                    {preset.label} · {preset.cap}
                  </button>
                ))}
              </div>
              {readinessFields}
              <button type="button" onClick={() => setShowWaitTune((v) => !v)} className="text-[11px] text-[#2563eb] hover:underline">
                {showWaitTune ? '收起微调' : '调整缓冲与静止观察时间'}
              </button>
              {showWaitTune && (
                <div className="grid grid-cols-2 gap-2">
                  <div><label className="af-label">最短缓冲 (ms)</label><input type="number" min={0} className="af-input font-mono text-xs" value={p.min_ms === '' ? 240 : p.min_ms ?? 240} onChange={(e) => updateParam('min_ms', Number(e.target.value))} /></div>
                  {form.number('idle_cap_ms', '静止观察上限 (ms)', 1400, { min: 0 })}
                </div>
              )}
            </div>
          ) : (
            <div className="space-y-2.5">
              <div className="flex flex-wrap gap-1.5">
                {[
                  { label: tr('0.5 秒','0.5 s'), ms: 500 },
                  { label: tr('1 秒','1 s'), ms: 1000 },
                  { label: tr('2 秒','2 s'), ms: 2000 },
                  { label: tr('5 秒','5 s'), ms: 5000 },
                ].map((chip) => (
                  <button
                    key={chip.ms}
                    type="button"
                    onClick={() => updateParam('ms', chip.ms)}
                    className={cn(
                      'px-3 py-1 rounded-full text-xs border transition',
                      Number(p.ms ?? 1000) === chip.ms
                        ? 'bg-[#eff6ff] border-[#2563eb] text-[#1d4ed8] font-medium'
                        : 'bg-white border-[#e4e4e7] text-[#52525b] hover:bg-[#f4f4f5]'
                    )}
                  >
                    {chip.label}
                  </button>
                ))}
              </div>
              <div><label className="af-label">{tr('自定义时长（毫秒）', 'Duration (ms)')}</label>{form.number('ms', null, 1000, { className: "af-input font-mono" })}</div>
            </div>
          )}

        </div>
      )}

      {step.type === 'set_var' && (
        <div className="space-y-3">
          {form.text('key', '变量名', '', { className: "af-input font-mono" })}
          {form.text('value', '变量值 / 表达式')}
          <label className="flex items-center gap-2 text-xs text-[#3c4043]">{form.checkbox('is_expression')} Python 表达式</label>
        </div>
      )}

      {step.type === 'random_choice' && (
        <div className="space-y-3">
          <div className="rounded-xl border border-violet-100 bg-violet-50/60 p-3 text-xs text-slate-700">
            <strong>每次只执行一个入口</strong>
            <p className="mt-1 leading-relaxed">每个直接子步骤都是候选。若一个入口需要多个动作，请先组成「步骤组」。</p>
            <ol className="mt-2 space-y-1">
              {step.children.map((child, i) => <li key={child.id} className={cn('truncate', !child.enabled && 'text-slate-400 line-through')}>{i + 1}. {child.name}</li>)}
            </ol>
            {step.children.filter(c => c.enabled).length < 2 && <p className="mt-2 text-amber-700">请添加至少两个可用入口才能随机切换。</p>}
          </div>
          <label className="flex items-center justify-between text-xs">本次运行避免连续选中同一入口<Switch checked={p.avoid_repeat !== false} onCheckedChange={v => updateParam('avoid_repeat', v)} /></label>
          {p.avoid_repeat !== false && step.children.filter(child => child.enabled).length === 2 &&
            <p className="text-xs text-slate-500">两个入口时，首次随机选择，之后交替执行。关闭上方开关可让每轮独立抽取，允许连续重复。</p>}
          <div><label className="af-label">选中结果存入变量（可留空）</label><input className="af-input font-mono text-xs" value={p.save_to ?? 'entry'} onChange={e => updateParam('save_to', e.target.value)} /></div>
          {p.save_to && <p className="text-xs text-slate-500">可引用 <code>{'{{' + p.save_to + '.name}}'}</code> 和 <code>{'{{' + p.save_to + '.index}}'}</code></p>}
        </div>
      )}
      {step.type === 'step_group' && <p className="text-xs leading-relaxed text-slate-600">依次执行组内步骤。放入「随机入口」后，整组作为一个候选。</p>}

      {step.type === 'loop' && (
        <div className="space-y-3">
          <div>
            <label className="af-label">循环方式</label>
            <SimpleSelect className="text-xs" value={p.loop_mode || 'times'}
              onValueChange={loop_mode => updateParams({ loop_mode, reliable_consume: false })}
              options={[
                { value: 'data_pool', label: '遍历动态数据池（批量搜索/填表推荐）' },
                { value: 'text_lines', label: '遍历多行文本清单（每行一条关键词）' },
                { value: 'for_each', label: '遍历流程列表变量 (for_each)' },
                { value: 'times', label: '固定重复次数' },
                { value: 'while', label: '满足条件持续循环 (While)' },
              ]} />
          </div>

          {p.loop_mode === 'data_pool' ? (() => {
            const chosenPool = pools.find(pl => pl.name === p.pool_name || pl.id === p.pool_name)
            const poolViews = chosenPool?.views || []
            return (
              <div className="space-y-2.5 p-3 rounded-xl bg-[#fafafa] border border-[#eceef2]">
                <div>
                  <label className="af-label">选择动态数据池</label>
                  <SimpleSelect className="text-xs" value={chosenPool?.name || p.pool_name || ''}
                    onValueChange={pool_name => updateParams({ pool_name, view_id: '', reliable_consume: false })}
                    options={[
                      { value: '', label: '-- 请选择数据池 --' },
                      ...pools.map(pl => ({ value: pl.name, label: `${pl.name} (余 ${pl.available_count} 条)` })),
                    ]} />
                </div>
                {(chosenPool?.mode === 'consume_once' || p.reliable_consume === true) && (
                  <div className="space-y-1 rounded-lg border border-[#eceef2] bg-white p-2.5">
                    <label className="flex items-center justify-between gap-2 text-xs font-medium">
                      {tr('可靠消费', 'Reliable consumption')}
                      <Switch checked={p.reliable_consume === true} onCheckedChange={v => updateParam('reliable_consume', v)} />
                    </label>
                    <p className="text-[11px] leading-relaxed text-slate-600">
                      {tr('每轮正常完成才标为已使用。处理期间暂停步骤自动重试。失败或中断后，请在数据池核实结果，再选择「确认已完成」或「重新开放」。',
                        'Rows are consumed after completion. Automatic step retries are paused while processing a row. If interrupted, check the result in Data pools before confirming or reopening it.')}
                    </p>
                    {chosenPool && chosenPool.mode !== 'consume_once' && <p role="alert" className="text-xs text-amber-700">
                      {tr('请选择一次性使用的数据池，或关闭可靠消费。', 'Choose a single-use pool or turn off reliable consumption.')}
                    </p>}
                  </div>
                )}
                {(chosenPool?.mode === 'cycle') && (
                  <div className="space-y-1 rounded-lg border border-[#eceef2] bg-white p-2.5">
                    <label className="flex items-center justify-between gap-2 text-xs font-medium text-[#18181b]">
                      <span>整表仅遍历一轮（每条配置执行 1 次即停）</span>
                      <Switch checked={p.single_pass !== false} onCheckedChange={v => updateParam('single_pass', v)} />
                    </label>
                    <p className="text-[11px] leading-relaxed text-slate-600">
                      适合「车型配置清单」等每日重复使用的配置表；关闭则按最大循环次数循环往复取值。
                    </p>
                  </div>
                )}
                {poolViews.length > 0 && form.select('view_id', '限定视图（仅遍历满足条件的行）', '', [
                  { value: '', label: '全部可用记录' },
                  ...poolViews.map(v => ({ value: v.id, label: `视图 · ${v.name}` })),
                ])}
                <div className="grid grid-cols-2 gap-2">
                  {form.text('item_var', '当前行变量名', 'row')}
                  {form.number('max_items', tr('最大循环次数（0 表示 500）', 'Maximum iterations (0 means 500)'), 50, { min: 0, max: 500 })}
                </div>
                <div className="text-[11px] text-[#52525b] bg-white p-2 rounded-lg border border-[#eceef2]">
                  本轮数据 <code className="text-blue-700">{'{{' + (p.item_var || 'row') + '}}'}</code>
                  {chosenPool?.fields?.length ? <span className="text-slate-400"> · 可用字段：{chosenPool.fields.slice(0, 4).map(f => f.field_key).join('、')}</span> : null}
                </div>
              </div>
            )
          })() : p.loop_mode === 'text_lines' ? (
            <div className="space-y-2.5 p-3 rounded-xl bg-[#fafafa] border border-[#eceef2]">
              <div>
                <label className="af-label">待遍历清单（每行一项）</label>
                <textarea rows={4} className="af-input font-mono text-xs" value={p.items_text ?? ''} onChange={(e) => updateParam('items_text', e.target.value)} placeholder={'关键词1\n关键词2\n关键词3'} />
              </div>
              <div className="grid grid-cols-2 gap-2">
                {form.text('item_var', '当前项变量名', 'kw')}
                {form.number('max_items', '最大循环次数', 50, { min: 0, max: 500 })}
              </div>
            </div>
          ) : p.loop_mode === 'for_each' ? (
            <div className="grid grid-cols-3 gap-2">
              {form.text('items', '列表变量')}
              {form.text('item_var', '项变量名', 'item')}
              {form.number('max_items', '上限次数', 50, { min: 0, max: 500 })}
            </div>
          ) : p.loop_mode === 'while' ? (
            <div className="space-y-2.5 p-3 rounded-xl bg-[#fafafa] border border-[#eceef2]">
              <ConditionFields {...fields} />
              <div>
                <label className="af-label">最大循环保护次数</label>
                <input
                  type="number"
                  min={1}
                  max={500}
                  className="af-input font-mono text-xs"
                  value={p.max_items ?? p.max_iterations ?? 50}
                  onChange={(e) => updateParams({ max_items: Number(e.target.value), max_iterations: Number(e.target.value) })}
                />
              </div>
            </div>
          ) : (
            form.number('times', '重复次数', 3, { min: 1, max: 500, className: "af-input font-mono" })
          )}

          <label className="flex items-center justify-between gap-2 p-2.5 rounded-xl bg-[#fafafa] border border-[#eceef2] text-xs text-[#27272a]">
            <span>单轮出错时跳过并继续下一轮</span>
            <Switch
              checked={(p.on_item_error || 'continue_item') === 'continue_item'}
              onCheckedChange={(v) => updateParam('on_item_error', v ? 'continue_item' : 'fail')}
            />
          </label>
        </div>
      )}

      {step.type === 'loop_control' && (
        <div className="space-y-3 p-3.5 rounded-2xl bg-[#f8fafd] border border-[#e4e4e7]">
          <label className="af-label">循环控制动作（作用于当前最近一层循环）</label>
          {form.select('action', null, 'continue', [
            { value: 'continue', label: '⏭ 跳过本轮剩余步骤，继续下一项 (continue)' },
            { value: 'break', label: '⏹ 提前结束并跳出当前循环 (break)' },
          ])}
        </div>
      )}

    </>
  )
}
