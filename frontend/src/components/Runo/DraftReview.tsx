import { useState } from 'react'
import { Check, CheckCircle2, Database, Pencil, Workflow, X } from 'lucide-react'
import type { Chat, useChats } from './useChats'
import './review.css'

const fields = {
  text: '文本', number: '数值', boolean: '是非', select: '单选', multi_select: '多选', json: 'JSON',
}
const modes = { consume_once: '逐条取用', cycle: '循环取用', random: '随机取用' }

function ReviewTitle({ title, table, disabled, change }: {
  title: string; table?: boolean; disabled: boolean; change: (value: string) => void
}) {
  const [editing, setEditing] = useState(false)
  const [name, setName] = useState(title)
  const label = table ? '数据池名称' : '流程名称'
  if (!editing) return <strong>
    {table ? <Database/> : <Workflow/>}{title}
    <button disabled={disabled} aria-label={'修改' + label} onClick={() => setEditing(true)}><Pencil/></button>
  </strong>
  return <form className="rn-rename" onSubmit={e => {
    e.preventDefault()
    if (!disabled && name.trim()) { change(name); setEditing(false) }
  }}>
    <input className="rn-field" aria-label={label} maxLength={64} autoFocus value={name}
      onChange={e => setName(e.target.value)}
      onKeyDown={e => {
        if (e.key === 'Escape' && !e.nativeEvent.isComposing) {
          e.preventDefault()
          setName(title)
          setEditing(false)
        }
      }}/>
    <button type="button" aria-label="取消改名" onClick={() => { setName(title); setEditing(false) }}><X/></button>
    <button aria-label="确认改名" disabled={disabled || !name.trim()}><Check/></button>
  </form>
}

export function DraftReview({ chats, pool, inspectWorkflow, runOnce }: {
  runOnce?: (goal: string, model: Chat['model']) => Promise<void>
  chats: ReturnType<typeof useChats>
  pool: (id: string) => void
  inspectWorkflow: (id: string) => void
}) {
  const [failure, setFailure] = useState('')
  const review = chats.review
  if (!review) return null
  if ('saved' in review) {
    const { workflow, table } = review.saved
    return <section className="rn-review" aria-label="已保存的草稿">
      <strong><CheckCircle2/>已保存{workflow && '，尚未运行'}</strong>
      {table && <p>数据池「{table.name}」已创建，可以添加记录。</p>}
      {workflow && <p>流程「{workflow.name}」已加入流程列表。</p>}
      <div className="rn-actions">
        {table && <button onClick={() => pool(table.id)}><Database/>查看数据池</button>}
        {workflow && <button className="rn-primary" onClick={() => inspectWorkflow(workflow.id)}><Workflow/>预演流程</button>}
      </div>
    </section>
  }
  const { workflow, table_draft: table } = review.draft
  const model = review.desktopModel
  const goal = workflow?.description
  const once = runOnce && model && goal ? async () => {
    setFailure('')
    try { await runOnce(goal, model) }
    catch (e) { setFailure(e instanceof Error ? e.message : '未收到运行结果，请先检查运行记录。') }
  } : undefined
  const label = table ? workflow ? '保存流程与数据池' : '创建数据池' : '另存为新流程'
  return <section className="rn-review" aria-label="待确认草稿">
    {table && <div>
      <ReviewTitle key={table.name} title={table.name} table disabled={chats.busy}
        change={name => chats.rename('table_draft', name)}/>
      <small>空数据池 · {modes[table.mode]} · {table.fields.length} 个字段</small>
      {table.description && <p>{table.description}</p>}
      <div className="rn-columns">
        {table.fields.map(f => <span key={f.field_key} title={f.field_key}>{f.name}<small>{fields[f.field_type]}</small></span>)}
      </div>
    </div>}
    {workflow && <div>
      <ReviewTitle key={workflow.name} title={workflow.name} disabled={chats.busy}
        change={name => chats.rename('workflow', name)}/>
      {workflow.description && <p>{workflow.description}</p>}
      <details>
        <summary>查看 {workflow.steps.length} 个主步骤</summary>
        <ol>{workflow.steps.map((step, i) => <li key={i}>{step.name || step.type}
          {step.type === 'ai_agent' && <small>目标为「{String(step.params.goal || '')}」，最多 {Number(step.params.max_steps) || 12} 步</small>}
        </li>)}</ol>
      </details>
      {workflow.steps.some(s => s.type === 'ai_agent' && s.params.scope !== 'web') &&
        <p>运行时，模型可以查看桌面截图、点击和输入文字。请先隐藏敏感内容。可按 F12 急停。</p>}
      <small>{once ? '仅执行一次不会保存流程，运行记录会保留。' : '保存后需单独确认运行。'}</small>
    </div>}
    {failure && <p role="alert">{failure}</p>}
    {review.error && <p role="alert">{review.error}</p>}
    <div className="rn-actions">
      <button onClick={chats.dismiss} disabled={chats.busy}>忽略</button>
      <button className={once ? undefined : "rn-primary"} disabled={chats.busy} onClick={chats.commit}>
        {chats.saving === chats.chat.id ? '正在保存…' : label}
      </button>
      {once && <button className="rn-primary" disabled={chats.busy} onClick={once}>确认执行一次</button>}
    </div>
  </section>
}
