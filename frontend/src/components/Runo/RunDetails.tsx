import { useState } from 'react'
import { Check, RotateCcw } from 'lucide-react'
import { api } from '../../api/client'
import type { ApprovalItem } from '../../types'
import type { useRun } from './useRun'
import { message, Resource } from './Resource'
import { RunPreview } from './Library'

type Monitor = ReturnType<typeof useRun>

function Approval({ item, refresh }: { item: ApprovalItem; refresh: () => void }) {
  const [text, setText] = useState('')
  const [point, setPoint] = useState<{x: number; y: number}>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const kind = item.approval_type
  const marking = kind === 'click_point'
  const takeover = kind === 'remote_takeover'
  const resume = item.image_meta?.takeover?.resume
  const ready = marking ? !!point : kind === 'confirm' || takeover || !!text.trim()
  const file = item.screenshot_filename
  async function submit(approved: boolean) {
    if (busy || (approved && !ready) || (!approved && !window.confirm('拒绝这次请求？流程将按预设的拒绝方式处理。'))) return
    setBusy(true)
    setError('')
    try {
      const answer = kind === 'choice' ? { choice: text } : marking ? { click_norm_x: point?.x, click_norm_y: point?.y }
        : { text: takeover ? 'remote_takeover_done' : text }
      await api.resolveApproval(item.id, { approved, ...(approved ? answer : {}) })
      refresh()
    } catch (e) { setError(message(e)); setBusy(false) }
  }
  return <div className="rn-approval">
    <h3>{item.title}</h3>
    {item.prompt && <p>{item.prompt}</p>}
    {file && <div className="rn-shot">
      <img src={'/media/approvals/' + encodeURIComponent(file)} alt="请求截图" draggable={false}
        style={{ cursor: marking ? 'crosshair' : 'default' }} onClick={e => {
          if (!marking || busy || !e.currentTarget.naturalWidth) return
          const r = e.currentTarget.getBoundingClientRect()
          setPoint({ x: (e.clientX - r.x) / r.width, y: (e.clientY - r.y) / r.height })
        }}/>
      {point && <span style={{ left: point.x * 100 + '%', top: point.y * 100 + '%' }}/>}
    </div>}
    {marking && <p>{file ? '请在截图上标记位置。提交后流程可能自动点击该位置。' : '没有可标记的截图，请在工作台检查任务。'}</p>}
    {takeover && <p>请在电脑或已配对的手机上处理。{resume==='auto' && '检测通过后自动继续。'}</p>}
    {kind === 'text_input' && <input className="rn-field" aria-label="回复内容" placeholder="输入回复" autoComplete="off"
      value={text} onChange={e => setText(e.target.value)} disabled={busy}/>}
    {kind === 'choice' && <div className="rn-options">{item.options.map(option =>
      <button key={option} disabled={busy} aria-pressed={text === option} onClick={() => setText(option)}>
        {text === option && <Check/>}{option}
      </button>)}</div>}
    {error && <p role="alert">{error}</p>}
    <div className="rn-actions">
      <button disabled={busy} className="rn-danger" onClick={() => void submit(false)}>拒绝</button>
      {resume!=='auto' && <button disabled={busy || !ready} className="rn-primary" onClick={() => void submit(true)}>
        <Check/>{resume==='verify' ? '已处理，开始复查' : takeover ? '已处理，继续运行' : '确认提交'}
      </button>}
    </div>
  </div>
}

export default function RunDetails({ monitor, start, repair, editing }: {
  monitor: Monitor; start: Monitor['start']; repair: (id: string, stepId: string) => void; editing: boolean
}) {
  const { run, status, active, offline, control, controlling, refresh } = monitor
  const [repeat, setRepeat] = useState(false)
  if (!run) return null
  if (offline) return <p>暂时无法连接本机服务。正在重新连接，不会重复启动任务。</p>
  if (!status) return <p>正在同步任务进度…</p>
  if (editing) return <p>保存后回到任务详情，再确认是否重试。保存不会自动继续执行。</p>
  const reason = status.paused_reason
  const ticket = status.approval_id
  if (reason === 'approval') return ticket ?
    <Resource key={ticket} load={signal => api.getApproval(ticket, signal)}>{item =>
      item.run_id === run.id && item.status === 'pending' ? <Approval item={item} refresh={refresh}/>
        : <p>请求状态已变化，正在同步…</p>}
    </Resource> : <p>正在准备确认请求…</p>
  if (reason === 'error') return <>
    <h3>{status.current_step_name || '步骤出错'}</h3>
    <p role="alert">{status.error_message || '这一步未能完成。'}</p>
    <p>重试会重新读取已保存的步骤，可能重复之前的操作。请先核对执行现场。</p>
    <div className="rn-actions">
      {run.workflowId && status.current_step_id &&
        <button disabled={controlling} onClick={() => repair(run.workflowId, status.current_step_id!)}>修改这一步</button>}
      <button disabled={controlling} onClick={() => {
        if (window.confirm('跳过出错步骤并继续执行后续步骤？')) void control('skipStepRun')
      }}>跳过这一步</button>
      <button className="rn-primary" disabled={controlling} onClick={() => void control('retryStepRun')}>
        <RotateCcw/>重试这一步
      </button>
    </div>
  </>
  if (reason === 'assistance') return <p>请在已配对的手机上接管，处理完后由流程复查。</p>
  if (status.status === 'queued') return <p>任务正在排队，轮到它时会自动开始。</p>
  if (status.status === 'running') return <>
    <h3>{status.current_step_name || '准备执行'}</h3>
    {!!status.step_total && <progress value={status.step_index || 0} max={status.step_total}/>}
    <p>{status.paused ? '任务已暂停。你可以手动处理当前步骤，准备好后点继续。'
      : '需要手动操作时，请先暂停任务。收起窗口后任务仍会继续。'}</p>
  </>
  return <>
    {status.error_message && <p role="alert">{status.error_message}</p>}
    {run.workflowId && (repeat ? <RunPreview target={{ id: run.workflowId }} start={start} active={active}/>
      : <button onClick={() => setRepeat(true)}><RotateCcw/>重新预览，从头运行</button>)}
  </>
}
