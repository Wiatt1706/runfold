import { useState } from 'react'
import { Check, Copy, Loader2, Plus, ShieldCheck, Trash2, Webhook, X } from 'lucide-react'
import { api } from '../../api/client'
import { t as tr } from '../../locale'
import type { Workflow, WorkflowInput, WorkflowOutput } from '../../types'
import { Button } from '../ui/button'
import { SimpleSelect } from '../ui/select'
import { Switch } from '../ui/switch'
import { WorkflowChecks } from './ScreenChecks'

interface Props {
  open: boolean
  draft: Workflow | null
  patchDraft: (patch: Partial<Workflow>) => void
  varsJsonText: string
  onVariablesChange: (value: string) => void
  onNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void
  onClose: () => void
  onSave: () => Promise<Workflow | null>
}

const switches = [
  ['human_like', '贝塞尔拟真轨迹'],
  ['smart_pacing', tr('录制目标检查与自动等待', 'Recorded targets and auto waits')],
  ['step_coupling', '步骤间状态耦合（前置未就绪自动补触发上一步）'],
  ['show_hud', '运行监控浮窗'],
  ['screenshot_on_error', '失败自动截屏'],
  ['failsafe_corner', '左上角急停'],
] as const

export function WorkflowSettingsModal({
  open, draft, patchDraft, varsJsonText, onVariablesChange, onNotify, onClose, onSave,
}: Props) {
  const [copiedWebhook, setCopiedWebhook] = useState(false)
  const [detectBusy, setDetectBusy] = useState(false)
  if (!open || !draft) return null

  const webhookUrl = `${window.location.origin}/api/webhooks/${draft.id}?token=${draft.webhook_token}`
  const updateSettings = (patch: Partial<Workflow['settings']>) =>
    patchDraft({ settings: { ...draft.settings, ...patch } })
  const updateInput = (index: number, patch: Partial<WorkflowInput>) =>
    patchDraft({ inputs: (draft.inputs || []).map((row, i) => i === index ? { ...row, ...patch } : row) })
  const updateOutput = (index: number, patch: Partial<WorkflowOutput>) =>
    patchDraft({ outputs: (draft.outputs || []).map((row, i) => i === index ? { ...row, ...patch } : row) })

  return (
    <div
      className="fixed inset-0 z-50 bg-slate-900/35 backdrop-blur-sm flex items-center justify-center p-4"
      onClick={onClose}
    >
      <div className="af-modal w-full max-w-2xl max-h-[88vh] flex flex-col overflow-hidden" onClick={(e) => e.stopPropagation()}>
        <div className="px-5 py-3.5 border-b border-[#f0f1f5] flex items-center justify-between">
          <h3 className="text-[15px] font-semibold text-[#18181b]">流程运行参数与触发配置</h3>
          <button onClick={onClose} className="p-1.5 rounded-lg hover:bg-[#f4f5f8] text-[#71717a]">
            <X className="w-4 h-4" />
          </button>
        </div>
        <div className="p-5 overflow-y-auto space-y-5 text-sm">
          <label className="block lg:hidden">
            <span className="af-label">{tr('流程名称', 'Workflow name')}</span>
            <input className="af-input" value={draft.name} onChange={e => patchDraft({ name: e.target.value })} />
          </label>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="af-label">分类</label>
              <input className="af-input" value={draft.category} onChange={(e) => patchDraft({ category: e.target.value })} />
            </div>
            <div>
              <label className="af-label">全局启动快捷键（如 ctrl+alt+1）</label>
              <input className="af-input font-mono" value={draft.hotkey || ''} onChange={(e) => patchDraft({ hotkey: e.target.value })} />
            </div>
          </div>
          <div>
            <label className="af-label">流程说明</label>
            <input className="af-input" value={draft.description} onChange={(e) => patchDraft({ description: e.target.value })} />
          </div>

          <div className="p-4 rounded-xl bg-[#fafafa] border border-[#e4e4e7] space-y-3.5">
            <div className="text-xs font-semibold text-[#18181b]">拟真操控与稳定性保护</div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="af-label">鼠标移动速度 ({draft.settings.mouse_speed}x)</label>
                <input
                  type="range"
                  min={0}
                  max={3}
                  step={0.1}
                  className="w-full accent-[#1a73e8]"
                  value={draft.settings.mouse_speed}
                  onChange={(e) => updateSettings({ mouse_speed: Number(e.target.value) })}
                />
              </div>
              <div>
                <label className="af-label">步间默认延迟 (ms)</label>
                <input
                  type="number"
                  className="af-input font-mono"
                  value={draft.settings.default_delay_ms}
                  onChange={(e) => updateSettings({ default_delay_ms: Number(e.target.value) })}
                />
              </div>
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-3 gap-3 pt-1 text-xs">
              {switches.map(([key, label]) => (
                <label key={key} className="flex items-center justify-between gap-2 p-2 rounded-lg bg-white border border-[#e4e4e7]">
                  <span>{label}</span>
                  <Switch checked={(key === 'smart_pacing' || key === 'step_coupling') ? draft.settings[key] !== false : draft.settings[key]}
                    onCheckedChange={value => updateSettings({ [key]: value })} />
                </label>
              ))}
            </div>

            <div className="grid grid-cols-2 gap-3 pt-1">
              <div>
                <label className="af-label">默认浏览器模式</label>
                <SimpleSelect
                  className="text-xs"
                  value={draft.settings.browser_mode}
                  onValueChange={(v) => updateSettings({ browser_mode: v as any })}
                  options={[
                    { value: 'cdp', label: 'CDP 智能接管本机浏览器' },
                    { value: 'persistent', label: '独立持久化浏览器' },
                  ]}
                />
              </div>
              <div>
                <label className="af-label">CDP 调试地址</label>
                <input
                  className="af-input font-mono text-xs"
                  value={draft.settings.cdp_url}
                  onChange={(e) => updateSettings({ cdp_url: e.target.value })}
                />
              </div>
            </div>

            <div className="grid grid-cols-3 gap-3 pt-3">
              <div>
                <label className="af-label">并发通道（防撞车）</label>
                <SimpleSelect
                  className="text-xs"
                  value={draft.settings.concurrency_mode || 'auto'}
                  onValueChange={(v) => updateSettings({ concurrency_mode: v as any })}
                  options={[
                    { value: 'auto', label: '智能识别（推荐）' },
                    { value: 'exclusive_desktop', label: '独占桌面键鼠' },
                    { value: 'parallel_background', label: '后台安全并发' },
                  ]}
                />
              </div>
              <div>
                <label className="af-label">排队优先级</label>
                <SimpleSelect
                  className="text-xs"
                  value={String(draft.settings.priority ?? 5)}
                  onValueChange={(v) => updateSettings({ priority: Number(v) })}
                  options={[
                    { value: '1', label: 'P1 紧急最高优' },
                    { value: '3', label: 'P3 高优先级' },
                    { value: '5', label: 'P5 普通（默认）' },
                    { value: '8', label: 'P8 低优后台' },
                  ]}
                />
              </div>
              <div>
                <label className="af-label">桌面繁忙策略</label>
                <SimpleSelect
                  className="text-xs"
                  value={draft.settings.on_conflict || 'queue'}
                  onValueChange={(v) => updateSettings({ on_conflict: v as any })}
                  options={[
                    { value: 'queue', label: '自动排队等待接力' },
                    { value: 'skip', label: '冲突直接跳过' },
                  ]}
                />
              </div>
            </div>
          </div>

          <div className="p-4 rounded-xl bg-[#fafafa] border border-[#e4e4e7] space-y-3">
            <div className="flex items-center justify-between">
              <div className="text-xs font-semibold text-[#18181b]">网页交互与访问保护</div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="text-[11px] h-7"
                disabled={detectBusy}
                onClick={async () => {
                  setDetectBusy(true)
                  try {
                    const r = await api.detectionReport(draft.settings.cdp_url || 'http://127.0.0.1:9222')
                    if (!r.risks.length) {
                      onNotify(`环境体检通过（得分 ${r.score}）：此结果不能保证平台允许自动化访问`, 'success')
                    } else {
                      onNotify(`环境体检得分 ${r.score}：${r.risks.slice(0, 2).join('；')}${r.risks.length > 2 ? ` 等 ${r.risks.length} 项` : ''}`, 'warn')
                    }
                  } catch (e: any) {
                    onNotify(`体检失败: ${e.message}`, 'error')
                  } finally {
                    setDetectBusy(false)
                  }
                }}
              >
                {detectBusy ? <Loader2 className="w-3 h-3 animate-spin" /> : <ShieldCheck className="w-3 h-3" />} 环境体检
              </Button>
            </div>
            <div>
              <WorkflowChecks settings={draft.settings} change={settings=>patchDraft({settings})}/>
              <label className="af-label mt-3" htmlFor="web-action-interval">网页动作最小间隔 (ms)</label>
              <input id="web-action-interval" type="number" min={0} step={1} className="af-input font-mono text-xs"
                value={draft.settings.web_action_interval_ms ?? 0}
                onChange={e => updateSettings({ web_action_interval_ms: Math.max(0, Math.round(Number(e.target.value))) })}/>
              <p className="mt-1 text-[11px] text-slate-500">按平台允许的频率设置，0 表示不额外等待。按相邻动作开始时间计算，包含加载耗时。</p>
            </div>
            <div>
              <label className="af-label" htmlFor="web-action-limit">单次运行网页动作上限</label>
              <input id="web-action-limit" type="number" min={0} step={1} className="af-input font-mono text-xs"
                value={draft.settings.web_action_limit ?? 0}
                onChange={e => updateSettings({ web_action_limit: Math.max(0, Math.round(Number(e.target.value))) })}/>
              <p className="mt-1 text-[11px] text-slate-500">0 表示不限。网页操作和 HTTP 请求步骤共用次数，含循环、重试与子流程。单个动作可能发出多个请求。</p>
            </div>
            <div>
              <label className="af-label" htmlFor="ai-token-budget">单次运行 AI Token 预算上限</label>
              <input id="ai-token-budget" type="number" min={0} step={1000} className="af-input font-mono text-xs"
                value={draft.settings.ai_token_budget ?? 0}
                onChange={e => updateSettings({ ai_token_budget: Math.max(0, Math.round(Number(e.target.value))) })}/>
              <p className="mt-1 text-[11px] text-slate-500">0 表示不限。超出预算立即熔断停止 AI 调用，防止循环失控产生意外模型费用。</p>
            </div>
            <div>
              <label className="af-label" htmlFor="web-stop-text">网页停止提示词</label>
              <textarea id="web-stop-text" rows={3} className="af-input text-xs"
                placeholder={'请完成安全验证\n访问过于频繁'} value={draft.settings.web_stop_text || ''}
                onChange={e => updateSettings({ web_stop_text: e.target.value })}/>
              <p className="mt-1 text-[11px] text-slate-500">每行一条，留空关闭。步骤间检查当前网页正文，命中任一条即停止本次运行，不自动重试。请使用完整提示，避免误匹配。图片和内嵌页面可能无法识别。</p>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="af-label">拟人感档位（行为判定）</label>
                <SimpleSelect
                  className="text-xs"
                  value={draft.settings.human_level || (draft.settings.human_like ? 'medium' : 'off')}
                  onValueChange={v => updateSettings({ human_level: v as any, human_like: v !== 'off' })}
                  options={[
                    { value: 'off', label: '关闭 · 内网/自建系统' },
                    { value: 'low', label: '低 · 有轨迹有停留' },
                    { value: 'medium', label: '中 · 默认（普通站点）' },
                    { value: 'high', label: '高 · 较慢' },
                  ]}
                />
              </div>
              <div>
                <label className="af-label">反检测档位（环境判定）</label>
                <SimpleSelect
                  className="text-xs"
                  value={draft.settings.stealth_level || 'balanced'}
                  onValueChange={(v) => updateSettings({ stealth_level: v as any })}
                  options={[
                    { value: 'off', label: '关闭 · 不加固' },
                    { value: 'balanced', label: '普通站点 · 指纹加固' },
                    { value: 'strict', label: '严格 · 禁用未受信事件' },
                  ]}
                />
              </div>
            </div>
            <div className="text-[11px] text-[#71717a] leading-relaxed">
              请只操作获授权的页面，优先使用平台开放接口。环境体检无法预测账号限制。
              当前页面或同源接口返回 HTTP 403 / 429 时，本次运行会停止。遇到验证请暂停并人工处理。
            </div>
          </div>

          <div>
            <label className="af-label">默认流程变量 JSON</label>
            <textarea
              rows={3}
              className="af-input font-mono text-xs"
              value={varsJsonText}
              onChange={e => onVariablesChange(e.target.value)}
            />
          </div>

          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <label className="af-label">输入契约（被其他流程调用时只接收这些参数）</label>
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  const next: WorkflowInput[] = [
                    ...(draft.inputs || []),
                    { key: '', type: 'string', required: false, default: null, desc: '' },
                  ]
                  patchDraft({ inputs: next })
                }}
              >
                <Plus className="w-3.5 h-3.5" /> 添加参数
              </Button>
            </div>
            <div className="text-[11px] text-[#64748b] leading-relaxed">
              声明后，本流程被调用时<b>只接收这里声明的参数</b>（不再继承父流程变量），在步骤里用{' '}
              <code className="font-mono">{'{{in.参数名}}'}</code> 读取；必填缺失会在运行时直接报错，未声明的传参会被忽略并告警。
            </div>
            {(draft.inputs || []).map((inp, idx) => (
              <div key={idx} className="p-2 rounded-lg border border-[#e4e6ed] space-y-1.5">
                <div className="grid grid-cols-12 gap-1.5 items-center">
                  <input
                    className="af-input col-span-4 font-mono text-xs"
                    placeholder="参数名"
                    value={inp.key}
                    onChange={(e) => updateInput(idx, { key: e.target.value })}
                  />
                  <SimpleSelect
                    className="col-span-3 text-xs"
                    value={inp.type || 'string'}
                    onValueChange={(v) => updateInput(idx, { type: v as WorkflowInput['type'] })}
                    options={[
                      { value: 'string', label: '文本' },
                      { value: 'number', label: '数字' },
                      { value: 'boolean', label: '布尔' },
                      { value: 'json', label: 'JSON' },
                      { value: 'any', label: '任意' },
                    ]}
                  />
                  <label className="col-span-3 flex items-center gap-1 text-[11px] text-[#64748b]">
                    <input
                      type="checkbox"
                      checked={!!inp.required}
                      onChange={(e) => updateInput(idx, { required: e.target.checked })}
                    />
                    必填
                  </label>
                  <button
                    type="button"
                    className="col-span-2 flex justify-end"
                    onClick={() => patchDraft({ inputs: (draft.inputs || []).filter((_, i) => i !== idx) })}
                  >
                    <Trash2 className="w-3.5 h-3.5 text-rose-500" />
                  </button>
                </div>
                <div className="grid grid-cols-12 gap-1.5">
                  <input
                    className="af-input col-span-5 font-mono text-xs"
                    placeholder="默认值（可留空）"
                    value={
                      inp.default === null || inp.default === undefined
                        ? ''
                        : typeof inp.default === 'object'
                          ? JSON.stringify(inp.default)
                          : String(inp.default)
                    }
                    onChange={(e) => updateInput(idx, { default: e.target.value === '' ? null : e.target.value })}
                  />
                  <input
                    className="af-input col-span-7 text-xs"
                    placeholder="说明（给调用方看）"
                    value={inp.desc || ''}
                    onChange={(e) => updateInput(idx, { desc: e.target.value })}
                  />
                </div>
              </div>
            ))}
          </div>

          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <label className="af-label">输出契约（只有声明的变量会回传调用方）</label>
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  const next: WorkflowOutput[] = [...(draft.outputs || []), { key: '', desc: '' }]
                  patchDraft({ outputs: next })
                }}
              >
                <Plus className="w-3.5 h-3.5" /> 添加输出
              </Button>
            </div>
            <div className="text-[11px] text-[#64748b] leading-relaxed">
              声明输入或输出契约后，本流程的内部变量<b>不会</b>再全量回写父流程，只有这里列出的变量会回传（也可用{' '}
              <code className="font-mono">out.变量名</code> 写入）。
            </div>
            {(draft.outputs || []).map((out, idx) => (
              <div key={idx} className="grid grid-cols-12 gap-1.5 items-center">
                <input
                  className="af-input col-span-4 font-mono text-xs"
                  placeholder="变量名"
                  value={out.key}
                  onChange={(e) => updateOutput(idx, { key: e.target.value })}
                />
                <input
                  className="af-input col-span-7 text-xs"
                  placeholder="说明"
                  value={out.desc || ''}
                  onChange={(e) => updateOutput(idx, { desc: e.target.value })}
                />
                <button
                  type="button"
                  className="col-span-1 flex justify-end"
                  onClick={() => patchDraft({ outputs: (draft.outputs || []).filter((_, i) => i !== idx) })}
                >
                  <Trash2 className="w-3.5 h-3.5 text-rose-500" />
                </button>
              </div>
            ))}
          </div>

          <div className="p-4 rounded-xl bg-[#f5f3ff] border border-[#ddd6fe] space-y-2">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-[#6d28d9]">
              <Webhook className="w-4 h-4" /> 外部 Webhook 唤醒地址
            </div>
            <div className="flex items-center gap-2">
              <input readOnly className="af-input font-mono text-xs" value={webhookUrl} />
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  navigator.clipboard.writeText(webhookUrl)
                  setCopiedWebhook(true)
                  setTimeout(() => setCopiedWebhook(false), 1800)
                }}
              >
                {copiedWebhook ? <Check className="w-3.5 h-3.5 text-[#16a34a]" /> : <Copy className="w-3.5 h-3.5" />} 复制
              </Button>
            </div>
          </div>
        </div>
        <div className="px-5 py-3 border-t border-[#f0f1f5] flex justify-end gap-2 bg-[#fafbfd]">
          <Button variant="outline" size="sm" onClick={onClose}>
            关闭
          </Button>
          <Button
            variant="brand"
            size="sm"
            onClick={async () => {
              await onSave()
              onClose()
            }}
          >
            保存配置
          </Button>
        </div>
      </div>
    </div>
  )
}
