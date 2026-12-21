import { useState, type ReactNode } from 'react'
import { Check, Code2, List, Loader2 } from 'lucide-react'
import { api, type WorkflowProposal } from '../../api/client'
import { t } from '../../locale'
import type { WorkflowStep } from '../../types'
import { UsageBadge } from '../ui/UsageBadge'

function ProposalSource({ steps }: { steps: WorkflowStep[] }) {
  const [view, setView] = useState<'steps' | 'code'>()
  const [code, setCode] = useState<string>()
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  async function showCode() {
    if (view === 'code') return setView(undefined)
    setView('code')
    if (loading || code !== undefined) return
    setLoading(true)
    setError('')
    try {
      const result = await api.renderCode(steps)
      setCode(result.code)
    } catch (e) {
      setError(String(e))
    } finally {
      setLoading(false)
    }
  }
  return <section className="space-y-2 border-t border-slate-200 pt-3">
    <small>{t('展开的步骤和代码可能包含敏感数据。', 'Step details and code may contain sensitive data.')}</small>
    <div className="tools">
      <button aria-pressed={view === 'steps'} onClick={() => setView(view === 'steps' ? undefined : 'steps')}>
        <List/>{t('建议步骤', 'Proposed steps')}
      </button>
      <button aria-pressed={view === 'code'} onClick={showCode}>
        <Code2/>{t('建议代码', 'Proposed code')}
      </button>
    </div>
    {view === 'steps' && <pre className="code-block">{JSON.stringify(steps, null, 2)}</pre>}
    {view === 'code' && (error ? <p role="alert" className="note bad">{error}</p>
      : <pre className="code-block">{code ?? t('正在生成代码…', 'Rendering code…')}</pre>)}
  </section>
}

export function ProposalPreview({ result, busy, running, locked, apply, close, children }: {
  result: WorkflowProposal
  busy: boolean
  running: boolean
  locked: boolean
  apply: () => void
  close: () => void
  children: ReactNode
}) {
  const { reply, proposal, report, usage } = result
  return <>
    <div className="ops-body scroll space-y-3">
      {report?.summary && <p>{report.summary}</p>}
      <p className="note info">{reply || t('没有建议修改。', 'No changes suggested.')}</p>
      {usage && <UsageBadge usage={usage} showZero />}
      {proposal && <>
        <div className="bar">
          <strong>{t('当前草稿 → AI 建议', 'Current draft → AI proposal')}</strong>
          <span className="badge">{t(`${proposal.diff.total_changes} 处变更`, `${proposal.diff.total_changes} changes`)}</span>
        </div>
        {children}
        <ProposalSource steps={proposal.steps}/>
      </>}
    </div>
    <div className="ops-bottom bar">
      {proposal && <small className="grow">
        {running ? t('运行结束后可以应用修改。', 'Apply changes after the run finishes.')
          : t('应用后会保存草稿。跟随草稿的计划将使用新内容，已发布版本保持不变。',
            'Applying saves the draft. Schedules following it will use the changes. Published versions stay unchanged.')}
      </small>}
      <div className="tools ml-auto">
        <button onClick={close} disabled={busy}>{t('取消', 'Cancel')}</button>
        {proposal && <button className="primary" disabled={busy || running || locked || !proposal.diff.total_changes} onClick={apply}>
          {busy ? <Loader2 className="animate-spin"/> : <Check/>}{t('应用到草稿', 'Apply to draft')}
        </button>}
      </div>
    </div>
  </>
}
