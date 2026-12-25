import { memo, Suspense, useState } from 'react'
import { ArrowLeft, ChevronRight, ListOrdered, Plus, Save, Trash2 } from 'lucide-react'
import { api } from '../../api/client'
import { createNewStep } from '../../constants/actions'
import type { Workflow, WorkflowStep } from '../../types'
import { findStepInTree, updateStepInTree, deleteStepInTree } from '../WorkflowEditor/stepTree'
import { buildStepVisualSummary } from '../WorkflowEditor/stepRegistry'
import { getStepVisualMeta } from '../ui/BrandIcons'
import { ActionPickerPopover } from '../WorkflowEditor/ActionPickerPopover'
import { Resource, message } from './Resource'
import { lazyWithRetry } from '../../utils/chunkRecovery'

const Inspector = lazyWithRetry(() => import('../WorkflowEditor/StepInspector').then(m => ({ default: m.StepInspector })))

type Summaries = Awaited<ReturnType<typeof api.workflowSummaries>>
export type Selection = { id: string; summaries?: Summaries; repairStepId?: string }
type Props = {
  selection: Selection
  leave: () => void
  saved: () => void
  changed: (state: 'dirty' | 'saving') => void
}

function Outline({ steps, selected, select }: {
  steps: WorkflowStep[]; selected: string; select: (id: string) => void
}) {
  return <ol>{steps.map((step, index) => {
    const { icon: Icon } = getStepVisualMeta(step.type)
    const { accent, plainText } = buildStepVisualSummary(step)
    return <li key={step.id}>
      <button className="rn-node" aria-pressed={selected === step.id} onClick={() => select(step.id)}>
        <span className="rn-index">{String(index + 1).padStart(2, '0')}</span>
        <span className={`rn-action-icon ${accent.iconBg} ${accent.iconText}`}><Icon/></span>
        <div><strong>{step.name}{!step.enabled && ' · 已禁用'}</strong>
          <small title={plainText}>{plainText || step.type}</small>
        </div><ChevronRight/>
      </button>
      {!!step.children?.length && <Outline steps={step.children} selected={selected} select={select}/>}
      {!!step.else_children?.length && <><small>否则</small><Outline steps={step.else_children} selected={selected} select={select}/></>}
    </li>
  })}</ol>
}

function Draft({ initial, selection, summaries, leave, saved, changed }: Props & {
  initial: Workflow; summaries: Summaries
}) {
  const [draft, setDraft] = useState(initial)
  const [selected, select] = useState(selection.repairStepId || '')
  const [saving, setSaving] = useState(false)
  const [notice, notify] = useState('')
  const step = findStepInTree(draft.steps, selected)
  const scriptOnly = !initial.steps.length && !!initial.script_code.trim()
  function update(patch: Partial<Workflow>) {
    changed('dirty')
    setDraft(d => ({ ...d, ...patch }))
  }
  async function save() {
    if (saving || !draft.name.trim()) return
    if (draft === initial) return leave()
    changed('saving')
    setSaving(true)
    notify('')
    try {
      await api.updateWorkflow(initial.id, {
        expected_edit_revision: initial.edit_revision,
        name: draft.name.trim(),
        ...(draft.steps !== initial.steps ? { steps: draft.steps } : {}),
      })
      saved()
    } catch (e) {
      notify(message(e))
      setSaving(false)
      changed('dirty')
    }
  }
  return <>
    <div className="rn-bar">
      <button aria-label={selection.repairStepId ? '返回任务' : '返回流程'} disabled={saving} onClick={leave}><ArrowLeft/></button>
      <input aria-label="流程名称" value={draft.name} disabled={saving} onChange={e => update({ name: e.target.value })}/>
      {draft !== initial && <small>未保存</small>}
      <button className="rn-primary" onClick={save} disabled={saving || !draft.name.trim()}><Save/>{saving ? '保存中' : '保存'}</button>
    </div>
    {notice && <button className="rn-notice" role="alert" onClick={() => notify('')}>{notice}</button>}
    <div className="rn-editor-body" ref={node => { if (node) node.inert = saving }}>
      <div className="rn-canvas">
        {scriptOnly ? <><p>此流程仅含脚本，请在完整工作台中修改代码。</p><pre>{draft.script_code}</pre></> : <>
          <div className="rn-outline-head">
            <strong><ListOrdered/>主步骤 · {draft.steps.length}</strong>
            <ActionPickerPopover title="添加步骤" align="end" trigger={<button><Plus/>添加步骤</button>}
              onSelect={type => {
                const next = createNewStep(type)
                update({ steps: [...draft.steps, next] })
                select(next.id)
              }}/>
          </div>
          <Outline steps={draft.steps} selected={selected} select={select}/>
          {!draft.steps.length && <p className="rn-empty">添加第一个步骤，开始编排流程</p>}
        </>}
      </div>
      {step && <div className="rn-detail">
        <div className="rn-bar">
          <button onClick={() => select('')}><ArrowLeft/>步骤列表</button>
          <button className="rn-danger" onClick={() => {
            if (window.confirm('删除此步骤及其所有子步骤？保存后生效。')) {
              update({ steps: deleteStepInTree(draft.steps, step.id) })
              select('')
            }
          }}><Trash2/>删除步骤</button>
        </div>
        <div className="rn-properties"><Suspense fallback="正在加载属性…">
          <Inspector step={step} workflow={draft} allWorkflows={summaries}
            onNotify={notify} onSelectStep={select}
            onLink={(steps, focus) => { update({ steps }); select(focus) }}
            onChange={next => update({ steps: updateStepInTree(draft.steps, step.id, () => next) })}/>
        </Suspense></div>
      </div>}
    </div>
  </>
}

export default memo(function Editor(props: Props) {
  const { id, repairStepId, summaries } = props.selection
  return <Resource load={async signal => {
    const [initial, rows] = await Promise.all([api.getWorkflow(id, signal), summaries ?? api.workflowSummaries(signal)])
    if (repairStepId && !findStepInTree(initial.steps, repairStepId)) {
      throw new Error('当前主流程中找不到这一步，请在工作台核对流程版本和子流程。')
    }
    return { initial, rows }
  }}
    fallback={<button onClick={props.leave}>返回流程</button>}>
    {({ initial, rows }) => <Draft {...props} initial={initial} summaries={rows}/>}
  </Resource>
})
