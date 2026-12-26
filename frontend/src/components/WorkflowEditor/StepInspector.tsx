import { StepCheck, StepPrecondition } from './ScreenChecks'
import { t as tr } from '../../locale'
import React, { useEffect, useState } from 'react'
import Editor from '@monaco-editor/react'
import {
  Play, CheckCircle2, XCircle, Loader2, Sliders, FastForward, StepForward, CircleDot, X, Zap,
  Code2, ChevronRight, MoreHorizontal,
} from 'lucide-react'
import { ACTION_MAP } from '../../constants/actions'
import { api } from '../../api/client'
import type { StepExecState, Workflow, WorkflowSettings, WorkflowStep } from '../../types'
import { Button } from '../ui/button'
import { Popover, PopoverContent, PopoverTrigger } from '../ui/popover'
import { SimpleSelect } from '../ui/select'
import { getStepVisualMeta } from '../ui/BrandIcons'
import { getStepAccent } from './stepRegistry'
import { stepLinks } from './stepTree'
import { cn } from '../../lib/utils'
import { useStepFields } from './inspector/useStepFields'
import { useBoundText } from './inspector/useBoundText'
import { AssistanceFields } from './inspector/AssistanceFields'
import { DesktopFields } from './inspector/DesktopFields'
import { WebFields } from './inspector/WebFields'
import { FlowFields } from './inspector/FlowFields'
import { ConditionFields } from './inspector/ConditionFields'
import { ListFields } from './inspector/ListFields'
import { useSubWorkflowFields } from './inspector/useSubWorkflowFields'

export interface InspectorProps {
  step: WorkflowStep | null
  stepState?: StepExecState
  workflow: Workflow
  allWorkflows: Pick<Workflow, 'id' | 'name' | 'inputs' | 'outputs'>[]
  onClose?: () => void
  onLink: (steps: WorkflowStep[], focus: string) => void
  onChange: (updated: WorkflowStep) => void
  onSelectStep?: (stepId: string) => void
  onOpenCode?: (stepId: string) => void
  onOpenSubWorkflow?: (workflowId: string) => void
  onCreateSubWorkflow?: (stepId: string, suggestedName?: string) => void | Promise<void>
  onRunFromHere?: (stepId: string) => void
  onTestTakeover?: (stepId: string) => Promise<void>
  onRunToHere?: (stepId: string) => void
  onReplayThenRecordAfter?: (stepId: string) => void
  onInsertBefore?: (stepId: string, stepType: string, customParams?: Record<string, any>) => void
  onNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void
}

export function StepInspector(props: InspectorProps) {
  const { step, workflow, stepState, onNotify, onChange, onClose, onLink, onSelectStep,
    onOpenCode, onRunFromHere, onRunToHere, onReplayThenRecordAfter } = props
  const fields = useStepFields(props)
  const boundText = useBoundText(fields, props)
  const subWorkflow = useSubWorkflowFields(fields, props)
  const [testResult, setTestResult] = useState<{ ok: boolean; duration_ms: number; result?: any; error?: string } | null>(null)
  const [showAdvanced, setShowAdvanced] = useState(false)

  useEffect(() => {
    setShowAdvanced(false)
    setTestResult(null)
  }, [step?.id])

  if (!step || !fields) {
    return (
      <div className="h-full flex flex-col items-center justify-center p-7 text-center bg-[#fafbfd]">
        <div className="w-12 h-12 rounded-2xl bg-white border border-[#e4e6ed] shadow-xs flex items-center justify-center mb-3.5 text-[#94a3b8]">
          <Sliders className="w-5 h-5" />
        </div>
        <p className="text-[13.5px] font-semibold text-[#18181b]">选择左侧步骤以编辑属性</p>
        <p className="text-[11.5px] mt-1.5 text-[#64748b] leading-relaxed max-w-[240px]">
          支持屏幕拾取、单步试跑、断点调试、从此处运行与代码视图双向联动
        </p>
      </div>
    )
  }

  const def = ACTION_MAP[step.type]
  const { p, updateParam, renderWindowPicker, busyTool, setBusyTool, breadcrumb } = fields
  const visMeta = getStepVisualMeta(step.type)
  const accMeta = getStepAccent(step.type)
  const StepIconComp = visMeta.icon
  const links = stepLinks(workflow.steps, step, workflow.settings.default_delay_ms)

  const handleTestStep = async () => {
    setBusyTool('test')
    setTestResult(null)
    try {
      if (step.type === 'human_approval' && p.approval_type === 'remote_takeover' && props.onTestTakeover) {
        if (p.takeover_plan && p.takeover_plan.resume !== 'manual' && !p.takeover_plan.check?.value?.trim()) {
          onNotify('请先填写复查条件，或选择人工确认后继续', 'warn')
          return
        }
        if (p.capture_mode === 'region' && !p.region && p.takeover_plan) {
          onNotify('请框选操作区域，或在更多设置里改用完整桌面', 'warn')
          return
        }
        await props.onTestTakeover(step.id)
        return
      }
      const res = await api.testSingleStep(step, workflow.variables || {}, workflow.settings as WorkflowSettings)
      setTestResult(res)
      if (res.ok) onNotify(`单步调试成功 (${res.duration_ms}ms)`, 'success')
      else onNotify(`单步调试失败: ${res.error}`, 'error')
    } catch (e: any) {
      setTestResult({ ok: false, duration_ms: 0, error: e.message })
    } finally {
      setBusyTool('')
    }
  }

  return (
    <div className="af-inspector h-full flex flex-col bg-white">
      {/* Header */}
      <div className="px-4 py-3 border-b border-[#e5e7ef] space-y-2.5 bg-[#fafbfd]">
        {breadcrumb && breadcrumb.length > 1 && (
          <div className="flex items-center gap-1 text-[10.5px] text-[#64748b] flex-wrap">
            {breadcrumb.slice(0, -1).map((item, idx) => (
              <React.Fragment key={item.step.id}>
                {idx > 0 && <ChevronRight className="w-3 h-3 text-[#cbd5e1]" />}
                <button
                  type="button"
                  onClick={() => onSelectStep?.(item.step.id)}
                  className="hover:text-[#1d4ed8] hover:underline truncate max-w-[130px]"
                >
                  {item.step.name}
                </button>
              </React.Fragment>
            ))}
            <ChevronRight className="w-3 h-3 text-[#cbd5e1]" />
            <span className="font-medium text-[#1d4ed8]">
              {breadcrumb[breadcrumb.length - 1].branchFromParent === 'else_children'
                ? (breadcrumb[breadcrumb.length - 2]?.step.type === 'try_catch'
                    ? 'CATCH 补偿分支'
                    : breadcrumb[breadcrumb.length - 2]?.step.type === 'switch_case'
                    ? 'DEFAULT 默认分支'
                    : 'ELSE 分支')
                : (breadcrumb[breadcrumb.length - 2]?.step.type === 'switch_case' ? 'CASE 分支' : '嵌套步骤')}
            </span>
          </div>
        )}

        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 min-w-0 flex-1">
            <div className={cn('w-8 h-8 rounded-xl border flex items-center justify-center shrink-0 shadow-[inset_0_1px_0_rgba(255,255,255,0.8)]', accMeta.iconBg, accMeta.iconText, accMeta.iconBorder)}>
              <StepIconComp className="w-4 h-4" />
            </div>
            <div className="min-w-0 flex-1">
              <input
                aria-label="步骤名称"
                className="w-full bg-transparent text-[13.5px] font-semibold text-[#18181b] hover:bg-white focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#2563eb]/20 rounded-md px-1 -ml-1 py-0.5 truncate transition"
                value={step.name}
                onChange={(e) => onChange({ ...step, name: e.target.value })}
                title="点击可直接修改步骤名称"
              />
              <div className="text-[10.5px] text-[#71717a] truncate">{tr(def?.label || step.type, step.type.replace(/_/g, ' '))}</div>
            </div>
          </div>
          <div className="flex items-center gap-1 shrink-0">
            {onRunFromHere && onRunToHere && onReplayThenRecordAfter && <>
            <Button
              variant="outline"
              size="xs"
              onClick={handleTestStep}
              disabled={!!busyTool}
              title={tr('单独执行当前步骤', 'Test this step')}
            >
              {busyTool === 'test' ? <Loader2 className="w-3 h-3 animate-spin" /> : <Play className="w-3 h-3 text-[#16a34a]" />}
              {tr('试跑', 'Test')}
            </Button>
            <Popover>
              <PopoverTrigger asChild>
                <Button variant="ghost" size="iconSm" aria-label={tr('更多调试操作', 'More debug actions')} title={tr('调试、接录与代码定位', 'Debug, record & code')}>
                  <MoreHorizontal className="w-4 h-4" />
                </Button>
              </PopoverTrigger>
              <PopoverContent align="end" className="w-44 p-1.5 space-y-0.5 text-xs">
                <button type="button" onClick={() => onRunToHere(step.id)} className="w-full flex items-center gap-2 rounded-lg px-2.5 py-1.5 hover:bg-slate-100 text-left">
                  <StepForward className="w-3.5 h-3.5 text-[#0284c7]" /> 跑至此处
                </button>
                <button type="button" onClick={() => onRunFromHere(step.id)} className="w-full flex items-center gap-2 rounded-lg px-2.5 py-1.5 hover:bg-slate-100 text-left">
                  <FastForward className="w-3.5 h-3.5 text-[#2563eb]" /> 从此运行
                </button>
                <button type="button" onClick={() => onReplayThenRecordAfter(step.id)} className="w-full flex items-center gap-2 rounded-lg px-2.5 py-1.5 hover:bg-rose-50 text-left">
                  <CircleDot className="w-3.5 h-3.5 text-[#dc2626]" /> 跑完接录
                </button>
                {onOpenCode && (
                  <>
                    <div className="my-1 border-t border-slate-100" />
                    <button type="button" onClick={() => onOpenCode(step.id)} className="w-full flex items-center gap-2 rounded-lg px-2.5 py-1.5 hover:bg-slate-100 text-left">
                      <Code2 className="w-3.5 h-3.5 text-[#2563eb]" /> {tr('查看对应代码', 'View code')}
                    </button>
                  </>
                )}
              </PopoverContent>
            </Popover>
            </>}
            {onClose && (
              <Button variant="ghost" size="iconSm" onClick={onClose} title={tr('收起属性面板', 'Hide properties')}>
                <X className="w-4 h-4" />
              </Button>
            )}
          </div>
        </div>
      </div>

      {/* Scrollable Body */}
      <div key={step.id} className="flex-1 overflow-y-auto p-3.5 space-y-3.5">
        {links.map(link => <button key={link.label} type="button" onClick={() => onLink(link.apply(), link.focus)}
          className="flex items-center gap-2 w-full p-2.5 rounded-xl text-left bg-blue-50 hover:bg-blue-100 text-blue-700 text-xs">
          <Zap size={14}/>{tr(link.label,link.label.replace('合入下一步 · 执行前等待 ', 'Merge into next step · Wait '))}
        </button>)}
        {/* Live Step Error / Status Banner */}
        {stepState?.error && (
          <div className="p-3 rounded-xl bg-[#fce8e6] border border-[#f6aea9] text-xs text-[#c5221f]">
            <div className="font-semibold mb-0.5">本步最近报错：</div>
            <div className="font-mono text-[11px] break-all">{stepState.error}</div>
          </div>
        )}

        {/* Click Visual Thumbnail Preview */}
        {step.thumbnail && (
          <div className="p-2 rounded-xl bg-[#f8fafd] border border-slate-200 flex items-center gap-2.5">
            <img
              src={`/media/thumbnails/${step.thumbnail}`}
              alt="click anchor"
              className="w-20 h-12 object-cover rounded-lg border border-slate-200 shrink-0"
            />
            <div className="text-[11px] text-[#5f6368] min-w-0">
              <div className="font-semibold text-[#202124]">录制点击位置</div>
              <div className="mt-0.5 truncate">红圈标记操作锚点</div>
            </div>
          </div>
        )}

        <AssistanceFields {...fields} />
        {breadcrumb && breadcrumb.length > 1
          && breadcrumb[breadcrumb.length - 1].branchFromParent === 'children'
          && breadcrumb[breadcrumb.length - 2]?.step.type === 'switch_case' && (
          <div className="rounded-xl border border-indigo-200 bg-indigo-50/70 p-2.5 space-y-1.5">
            <label className="af-label text-indigo-900">Case 匹配值（匹配父级 Switch 的值时执行本分支）</label>
            <input
              className="af-input font-mono text-xs bg-white"
              placeholder="例如：已完成 或 已付款,待发货"
              value={p.case_value ?? ''}
              onChange={(e) => updateParam('case_value', e.target.value)}
            />
          </div>
        )}
        <DesktopFields {...fields} boundText={boundText} />
        <WebFields {...fields} boundText={boundText} />
        {step.type === 'condition_if' && <ConditionFields {...fields} />}
        {step.type === 'loop_list' && <ListFields {...fields} />}
        <FlowFields {...fields} />
        {subWorkflow}

        {step.type === 'http_request' && (
          <div className="space-y-3">
            <div className="grid grid-cols-3 gap-2">
              <SimpleSelect
                className="font-mono text-xs"
                value={p.method || 'GET'}
                onValueChange={(v) => updateParam('method', v)}
                options={[
                  { value: 'GET', label: 'GET' },
                  { value: 'POST', label: 'POST' },
                  { value: 'PUT', label: 'PUT' },
                  { value: 'DELETE', label: 'DELETE' },
                ]}
              />
              <input className="af-input col-span-2 font-mono text-xs" value={p.url ?? ''} onChange={(e) => updateParam('url', e.target.value)} />
            </div>
            <div><label className="af-label">Headers JSON</label><textarea rows={2} className="af-input font-mono text-xs" value={typeof p.headers === 'string' ? p.headers : JSON.stringify(p.headers || {})} onChange={(e) => updateParam('headers', e.target.value)} /></div>
            <div><label className="af-label">Body JSON</label><textarea rows={3} className="af-input font-mono text-xs" value={typeof p.body === 'string' ? p.body : JSON.stringify(p.body || '')} onChange={(e) => updateParam('body', e.target.value)} /></div>
            <div><label className="af-label">响应存入变量</label><input className="af-input font-mono" value={p.save_to ?? 'http_resp'} onChange={(e) => updateParam('save_to', e.target.value)} /></div>
          </div>
        )}

        {step.type === 'log_message' && (
          <div className="space-y-2">
            <div><label className="af-label">{tr('日志内容', 'Log message')}</label><input className="af-input" value={p.message ?? ''} onChange={(e) => updateParam('message', e.target.value)} /></div>
            <div>
              <label className="af-label">级别</label>
              <SimpleSelect
                className="text-xs"
                value={p.level || 'info'}
                onValueChange={(v) => updateParam('level', v)}
                options={[
                  { value: 'info', label: 'Info' },
                  { value: 'success', label: 'Success' },
                  { value: 'warn', label: 'Warning' },
                ]}
              />
            </div>
          </div>
        )}

        {step.type === 'python_script' && (
          <div>
            <label className="af-label">嵌入式 Python 代码</label>
            <div className="border border-slate-200 rounded-xl overflow-hidden h-64">
              <Editor height="100%" defaultLanguage="python" theme="light" value={p.code ?? ''} onChange={(v) => updateParam('code', v || '')} options={{ minimap: { enabled: false }, fontSize: 12, tabSize: 4, scrollBeyondLastLine: false, automaticLayout: true }} />
            </div>
          </div>
        )}

        {(step.type === 'ai_ask' || step.type === 'ai_vision') && (
          <div className="space-y-3">
            <div><label className="af-label">AI Prompt</label><textarea rows={4} className="af-input text-xs" value={p.prompt ?? ''} onChange={(e) => updateParam('prompt', e.target.value)} /></div>
            {step.type === 'ai_ask' ? (
              <label className="flex items-center gap-2 text-xs text-[#3f3f46]"><input type="checkbox" checked={!!p.expect_json} onChange={(e) => updateParam('expect_json', e.target.checked)} /> 结构化 JSON</label>
            ) : (
              <>
                {renderWindowPicker('window_title', '截图范围窗口')}
                <label className="flex items-center gap-2 text-xs text-[#3f3f46]"><input type="checkbox" checked={!!p.auto_click} onChange={(e) => updateParam('auto_click', e.target.checked)} /> 识别到坐标后自动点击</label>
              </>
            )}
            <div><label className="af-label">存入变量</label><input className="af-input font-mono" value={p.save_to ?? (step.type === 'ai_ask' ? 'ai_reply' : 'ai_pos')} onChange={(e) => updateParam('save_to', e.target.value)} /></div>
          </div>
        )}

        {step.type === 'ai_agent' && (
          <div className="space-y-3">
            <div>
              <label className="af-label">目标任务（支持 {'{{变量}}'}）</label>
              <textarea
                rows={4}
                className="af-input text-xs"
                value={p.goal ?? ''}
                onChange={(e) => updateParam('goal', e.target.value)}
                placeholder="例如：在抖音搜索 {{row.car_model}}，筛选今天发布的用户并进入私信发送话术"
              />
            </div>
            <div>
              <label className="af-label">完成判定标准（选填）</label>
              <input
                className="af-input text-xs"
                value={p.success_criteria ?? ''}
                onChange={(e) => updateParam('success_criteria', e.target.value)}
                placeholder="例如：出现私信已发送提示"
              />
            </div>
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="af-label">执行范围</label>
                <SimpleSelect
                  className="text-xs"
                  value={p.scope || 'auto'}
                  onValueChange={(v) => updateParam('scope', v)}
                  options={[
                    { value: 'auto', label: '自动识别（优先网页）' },
                    { value: 'web', label: '仅网页 (SoM 标注)' },
                    { value: 'desktop', label: '桌面屏幕截图' },
                  ]}
                />
              </div>
              <div>
                <label className="af-label">最大尝试步数</label>
                <input
                  type="number"
                  min={1}
                  max={30}
                  className="af-input font-mono text-xs"
                  value={p.max_steps ?? 12}
                  onChange={(e) => updateParam('max_steps', Math.max(1, Math.min(30, Number(e.target.value) || 12)))}
                />
              </div>
            </div>
            {p.scope === 'desktop' && renderWindowPicker('window_title', '桌面截图窗口（可选）')}
            <div className="space-y-2 rounded-xl bg-[#fafafa] border border-[#eceef2] p-2.5 text-xs text-[#3f3f46]">
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={p.allow_human_fallback !== false}
                  onChange={(e) => updateParam('allow_human_fallback', e.target.checked)}
                />
                遇到登录 / 验证码时暂停请求人工接管
              </label>
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={p.allow_pool_access !== false}
                  onChange={(e) => updateParam('allow_pool_access', e.target.checked)}
                />
                允许 AI 查询多维表格和追加记录
              </label>
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={p.use_skill_cache !== false}
                  onChange={(e) => updateParam('use_skill_cache', e.target.checked)}
                />
                仅缓存并复用结果可验证的网页操作
              </label>
              {p.use_skill_cache !== false && (p.scope === 'desktop' || String(p.success_criteria ?? '').trim()) && (
                <p className="pl-5 text-[#64748b]">
                  {p.scope === 'desktop' ? '桌面操作不使用缓存。' : '已填写完成判定标准，每次运行均由 AI 复核，不使用缓存。'}
                </p>
              )}
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={p.fail_if_unsuccessful !== false}
                  onChange={(e) => updateParam('fail_if_unsuccessful', e.target.checked)}
                />
                未达成目标时视为本步失败
              </label>
            </div>
            <div>
              <label className="af-label">结果存入变量</label>
              <input
                className="af-input font-mono text-xs"
                value={p.save_to ?? 'agent_result'}
                onChange={(e) => updateParam('save_to', e.target.value)}
              />
            </div>
          </div>
        )}

        {/* Unified Progressive-Disclosure Advanced Execution Settings */}
        <div className="pt-2.5 border-t border-[#f0f1f4] space-y-2">
          <button
            type="button"
            onClick={() => setShowAdvanced(!showAdvanced)}
            className="w-full text-xs text-[#64748b] hover:text-[#1d4ed8] flex items-center justify-between gap-2 py-1 transition"
          >
            <span className="flex items-center gap-1.5 font-medium">
              <Sliders className="w-3.5 h-3.5" />
              {showAdvanced ? tr('收起高级设置', 'Hide advanced') : tr('执行与容错（高级）', 'Advanced settings')}
            </span>
            {!showAdvanced && (
              <span className="text-[10.5px] text-[#94a3b8] truncate">
                {[
                  p.precondition && '前置门禁',
                  p.completion_check && '完成检查',
                  step.delay_before_ms > 0 && `停顿 ${step.delay_before_ms}ms`,
                  step.retry_count > 0 && `重试 ${step.retry_count}次`,
                  step.on_error !== 'fail' && (step.on_error === 'continue' ? '忽略错误' : '结束本轮'),
                  step.comment && '已备注',
                ].filter(Boolean).join(' · ') || '默认'}
              </span>
            )}
          </button>
          {showAdvanced && (
            <div className="space-y-3 p-3 rounded-xl bg-[#fafafa] border border-[#eceef2]">
              {step.type !== 'human_approval' && (
                <>
                  <StepPrecondition
                    rule={p.precondition}
                    web={step.type.startsWith('web_') || step.type === 'loop_list'}
                    cdp={workflow.settings.cdp_url}
                    change={(rule) => updateParam('precondition', rule)}
                  />
                  <StepCheck
                    rule={p.completion_check}
                    web={step.type.startsWith('web_')}
                    cdp={workflow.settings.cdp_url}
                    change={(rule) => updateParam('completion_check', rule)}
                  />
                </>
              )}
              <div className="grid grid-cols-2 gap-2">
                <div><label className="af-label">执行前停顿(ms)</label><input type="number" className="af-input font-mono text-xs" value={step.delay_before_ms} onChange={(e) => onChange({ ...step, delay_before_ms: Number(e.target.value) })} /></div>
                <div><label className="af-label">失败重试次数</label><input type="number" min={0} max={20} className="af-input font-mono text-xs" value={step.retry_count} onChange={(e) => onChange({ ...step, retry_count: Number(e.target.value) })} /></div>
              </div>
              <div>
                <label className="af-label">出错时策略</label>
                <SimpleSelect
                  className="text-xs"
                  value={step.on_error}
                  onValueChange={(v) => onChange({ ...step, on_error: v as any })}
                  options={[
                    { value: 'fail', label: '终止或调试暂停' },
                    { value: 'continue', label: '忽略错误继续' },
                    { value: 'skip_remaining', label: '优雅结束本轮' },
                  ]}
                />
              </div>
              <div>
                <label className="af-label">步骤备注（选填）</label>
                <textarea aria-label="备注" rows={2} className="af-input text-xs" placeholder="记录维护说明" value={step.comment || ''} onChange={e => onChange({...step, comment:e.target.value})}/>
              </div>
              {def?.desc && <p className="text-[11px] leading-relaxed text-[#64748b] pt-1 border-t border-[#eceef2]">{def.desc}</p>}
            </div>
          )}
        </div>

        {testResult && (
          <div className={`p-3 rounded-xl border text-xs ${testResult.ok ? 'bg-[#e6f4ea] border-[#a8dab5] text-[#137333]' : 'bg-[#fce8e6] border-[#f6aea9] text-[#c5221f]'}`}>
            <div className="flex items-center gap-1.5 font-semibold mb-1">
              {testResult.ok ? <CheckCircle2 className="w-4 h-4 text-[#1e8e3e]" /> : <XCircle className="w-4 h-4 text-[#d93025]" />}
              {testResult.ok ? `单步试跑通过 (${testResult.duration_ms}ms)` : `单步试跑失败 (${testResult.duration_ms}ms)`}
            </div>
            <pre className="font-mono text-[11px] whitespace-pre-wrap break-all max-h-36 overflow-y-auto opacity-90">
              {testResult.ok ? JSON.stringify(testResult.result, null, 2) : testResult.error}
            </pre>
          </div>
        )}
      </div>
    </div>
  )
}
