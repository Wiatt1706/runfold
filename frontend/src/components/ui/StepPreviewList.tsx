import { t } from '../../locale'
import type { WorkflowStep } from '../../types'

const labels: Record<string, string> = {
  web_connect: 'Connect browser',
  web_goto: 'Open page',
  web_click: 'Click element',
  web_input: 'Fill field',
  web_wait: 'Wait for element',
  web_extract: 'Read text',
  window_activate: 'Focus window',
  uia_click: 'Click control',
  uia_set_text: 'Set text',
  uia_get_text: 'Read control',
  text_input: 'Type',
  log_message: 'Log',
  set_var: 'Set variable',
  wait: 'Wait',
  loop: 'Loop',
  loop_list: 'Loop list',
  condition_if: 'If',
  ai_ask: 'AI ask',
  ai_vision: 'AI vision',
  ai_agent: 'AI agent',
  pool_pop: 'Pool pop',
  pool_push: 'Pool push',
  pool_update: 'Pool update',
  pool_find: 'Pool find',
  human_approval: 'Human assist',
}

const operators: Record<string, string> = {
  equals: '等于',
  contains: '包含',
  gt: '大于',
  lt: '小于',
}

function describeStepDetailed({ type, params: p }: WorkflowStep): string {
  switch (type) {
    case 'condition_if': return `${p.var_name} ${operators[p.op] || p.op} ${p.target}`
    case 'loop': return p.loop_mode === 'data_pool' ? `遍历表 ${p.pool_name}` : `${p.times} 次`
    case 'loop_list': return `遍历列表 ${p.selector || p.source_mode}`
    case 'wait': return `${p.ms} 毫秒`
    case 'set_var': return `${p.key} = ${p.value}`
    case 'web_extract': return `${p.selector} → ${p.save_to}`
    case 'web_input': return `${p.selector} ← ${p.text}`
    case 'ai_agent': return String(p.goal || '').slice(0, 60)
    case 'call_workflow': return `调用子流程 ${p.workflow_id}`
    case 'uia_click': return `${p.window_title} / ${p.control_name}`
    case 'uia_set_text': return `${p.window_title} / ${p.control_name} ← ${p.text}`
    case 'uia_get_text': return `${p.window_title} / ${p.control_name} → ${p.save_to}`
    default: return Object.values(p).filter((v) => typeof v !== 'object').slice(0, 3).join(' · ')
  }
}

export function StepPreviewList({
  steps,
  variant = 'compact',
}: {
  steps: WorkflowStep[]
  variant?: 'compact' | 'detailed'
}) {
  if (variant === 'detailed') {
    return (
      <ol className="space-y-2 border-l border-slate-200 pl-3">
        {steps.map((step) => (
          <li key={step.id} className="space-y-1">
            <strong className="font-medium text-slate-800">{step.name}</strong>
            <div className="break-all whitespace-pre-wrap text-slate-600">{describeStepDetailed(step)}</div>
            {!!step.children.length && <StepPreviewList steps={step.children} variant="detailed" />}
            {!!step.else_children.length && (
              <>
                <div>否则</div>
                <StepPreviewList steps={step.else_children} variant="detailed" />
              </>
            )}
          </li>
        ))}
      </ol>
    )
  }

  return (
    <ol>
      {steps.map((step) => (
        <li key={step.id}>
          <strong>{t(step.name, labels[step.type] || step.name)}</strong>
          <span>
            {step.type === 'wait'
              ? step.params.ms + ' ms'
              : Object.entries(step.params)
                  .filter(([key]) => !['window_state', 'on_item_error', 'loop_mode', 'cond_type'].includes(key))
                  .map(([, value]) => String(value))
                  .join(' · ')}
          </span>
          {!!step.children.length && <StepPreviewList steps={step.children} variant="compact" />}
          {!!step.else_children.length && (
            <>
              {t('否则', 'Otherwise')}
              <StepPreviewList steps={step.else_children} variant="compact" />
            </>
          )}
        </li>
      ))}
    </ol>
  )
}
