import { Cpu } from 'lucide-react'
import { t } from '../../locale'
import type { AIUsageSummary } from '../../types'

function fmt(n: number): string {
  return Math.max(0, Math.round(n)).toLocaleString()
}

export function sumAIUsage(items: Array<AIUsageSummary | undefined | null>): AIUsageSummary | null {
  let prompt = 0
  let completion = 0
  let total = 0
  let cacheRead = 0
  let cacheCreation = 0
  let reasoning = 0
  let calls = 0
  let exact = true
  let estimated = false
  const models = new Set<string>()
  const byModel: Record<string, {
    prompt_tokens: number
    completion_tokens: number
    total_tokens: number
    cache_read_tokens: number
    cache_creation_tokens: number
    reasoning_tokens: number
    calls: number
  }> = {}

  let hasAny = false
  for (const u of items) {
    if (!u || typeof u.total_tokens !== 'number') continue
    if (u.calls > 0 || u.total_tokens > 0) hasAny = true
    prompt += u.prompt_tokens || 0
    completion += u.completion_tokens || 0
    total += u.total_tokens || 0
    cacheRead += u.cache_read_tokens || 0
    cacheCreation += u.cache_creation_tokens || 0
    reasoning += u.reasoning_tokens || 0
    calls += u.calls || 0
    if (u.exact === false) exact = false
    if (u.estimated) estimated = true
    for (const m of u.models || []) {
      if (m) models.add(m)
    }
    if (u.by_model) {
      for (const [m, d] of Object.entries(u.by_model)) {
        const cur = byModel[m] || {
          prompt_tokens: 0, completion_tokens: 0, total_tokens: 0,
          cache_read_tokens: 0, cache_creation_tokens: 0, reasoning_tokens: 0, calls: 0,
        }
        cur.prompt_tokens += d.prompt_tokens || 0
        cur.completion_tokens += d.completion_tokens || 0
        cur.total_tokens += d.total_tokens || 0
        cur.cache_read_tokens += d.cache_read_tokens || 0
        cur.cache_creation_tokens += d.cache_creation_tokens || 0
        cur.reasoning_tokens += d.reasoning_tokens || 0
        cur.calls += d.calls || 0
        byModel[m] = cur
      }
    }
  }
  if (!hasAny) return null
  return {
    prompt_tokens: prompt,
    completion_tokens: completion,
    total_tokens: total,
    cache_read_tokens: cacheRead,
    cache_creation_tokens: cacheCreation,
    reasoning_tokens: reasoning,
    calls,
    exact,
    estimated,
    models: Array.from(models),
    by_model: byModel,
  }
}

export function UsageBadge({
  usage,
  compact = false,
  prefix,
  showZero = false,
  className = '',
}: {
  usage?: AIUsageSummary | null
  compact?: boolean
  prefix?: string
  showZero?: boolean
  className?: string
}) {
  if (!usage) return null
  const total = usage.total_tokens || 0
  const calls = usage.calls || 0
  if (total === 0 && calls === 0 && !showZero) return null

  if (total === 0 && calls === 0) {
    return (
      <span
        className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] bg-slate-100 text-slate-500 border border-slate-200/80 ${className}`}
        title={t('本次由本地规则处理，未调用大模型 API（0 tokens）', 'Handled locally without calling an AI model (0 tokens)')}
      >
        <Cpu size={11} className="shrink-0" />
        {t('本地执行 · 0 tokens', 'Local · 0 tokens')}
      </span>
    )
  }

  const approx = usage.estimated || !usage.exact ? '~' : ''
  const parts: string[] = []
  parts.push(`${t('输入', 'In')} ${fmt(usage.prompt_tokens)}`)
  parts.push(`${t('输出', 'Out')} ${fmt(usage.completion_tokens)}`)
  if ((usage.cache_read_tokens || 0) > 0) {
    parts.push(`${t('缓存命中', 'Cache')} ${fmt(usage.cache_read_tokens)}`)
  }
  if ((usage.reasoning_tokens || 0) > 0) {
    parts.push(`${t('思考', 'Think')} ${fmt(usage.reasoning_tokens)}`)
  }
  if (calls > 1) {
    parts.push(`${calls} ${t('次调用', 'calls')}`)
  }
  const modelLabel = usage.models?.length ? usage.models.join(', ') : ''

  const tooltipLines = [
    `${prefix ? `${prefix} · ` : ''}${t('Token 消耗明细', 'Token usage breakdown')}`,
    `${t('总计', 'Total')}: ${approx}${fmt(total)} tokens (${usage.estimated ? t('服务商未返回 usage，按字符估算', 'Estimated — provider omitted usage') : t('模型接口实测', 'Reported by provider')})`,
    `${t('输入 / 输出', 'Prompt / Completion')}: ${fmt(usage.prompt_tokens)} / ${fmt(usage.completion_tokens)}`,
    ...((usage.cache_read_tokens || 0) > 0 ? [`${t('提示词缓存命中', 'Cache read')}: ${fmt(usage.cache_read_tokens)}`] : []),
    ...((usage.cache_creation_tokens || 0) > 0 ? [`${t('缓存写入', 'Cache write')}: ${fmt(usage.cache_creation_tokens)}`] : []),
    ...((usage.reasoning_tokens || 0) > 0 ? [`${t('深度推理消耗', 'Reasoning')}: ${fmt(usage.reasoning_tokens)}`] : []),
    `${t('调用次数', 'API calls')}: ${calls}`,
    ...(modelLabel ? [`${t('模型', 'Models')}: ${modelLabel}`] : []),
  ]
  if (usage.by_model && Object.keys(usage.by_model).length > 1) {
    tooltipLines.push('---')
    for (const [m, d] of Object.entries(usage.by_model)) {
      tooltipLines.push(`${m}: ${fmt(d.total_tokens)} (${fmt(d.prompt_tokens)}/${fmt(d.completion_tokens)}, ${d.calls}x)`)
    }
  }

  return (
    <span
      className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] bg-indigo-50/80 text-indigo-700 border border-indigo-200/70 tabular-nums ${className}`}
      title={tooltipLines.join('\n')}
    >
      <Cpu size={11} className="shrink-0 opacity-80" />
      {prefix && <span className="text-indigo-500">{prefix}</span>}
      <strong>{approx}{fmt(total)}</strong>
      <span>tokens</span>
      {!compact && (
        <span className="text-indigo-600/80">
          （{parts.join(' · ')}{modelLabel ? ` · ${modelLabel}` : ''}{usage.estimated ? ` · ${t('估算', 'est.')}` : ''}）
        </span>
      )}
      {compact && usage.estimated && <span className="text-indigo-500/80">{t('估', 'est')}</span>}
    </span>
  )
}
