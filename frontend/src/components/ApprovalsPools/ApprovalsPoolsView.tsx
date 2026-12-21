import { useEffect, useState } from 'react'
import { Check, CheckCheck, Clock3, FlaskConical, Inbox as InboxIcon, Maximize2, Smartphone, Trash2 } from 'lucide-react'
import { api } from '../../api/client'
import { checkRun } from '../../api/remote'
import { t } from '../../locale'
import type { ActiveRunInfo, ApprovalItem, DataPool } from '../../types'
import { Back, Empty, Operations, OpsDialog, Refresh, SearchBox, useConfirmation } from '../Operations'
import { Pools } from './Pools'

export interface Props {
  subTab: 'approvals' | 'pools'
  approvals: ApprovalItem[]
  activeRuns: ActiveRunInfo[]
  pools: DataPool[]
  onRefresh: () => Promise<void>
  onOpenMobileModal: () => void
  onNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void
}
const kinds = {
  remote_takeover: t('手机接管屏幕', 'Screen takeover'),
  confirm: t('确认', 'Confirmation'),
  choice: t('选择', 'Choice'),
  click_point: t('标记位置', 'Mark location'),
  text_input: t('输入', 'Text input'),
}
const states = {
  pending: t('待处理', 'Pending'),
  approved: t('已提交', 'Approved'),
  rejected: t('已拒绝', 'Rejected'),
  cancelled: t('已取消', 'Cancelled'),
  timeout: t('已超时', 'Timed out'),
}
const due = (a: ApprovalItem) =>
  !a.image_meta?.takeover && a.timeout_sec > 0 ? Date.parse(a.created_at.replace(' ', 'T')) + a.timeout_sec * 1000 : Infinity

type Reply = {
  text?: string
  point?: { file: string; x: number; y: number }
}

export function ApprovalsPoolsView(props: Props) {
  return props.subTab === 'pools' ? <Pools {...props}/> : <Inbox {...props}/>
}

function Inbox({ approvals, activeRuns, onOpenMobileModal, onRefresh, onNotify }: Props) {
  const [history, setHistory] = useState(false)
  const [query, search] = useState('')
  const [kind, filter] = useState('')
  const [busy, setBusy] = useState(false)
  const [selected, select] = useState('')
  const [detail, show] = useState(false)
  const [drafts, setDrafts] = useState<Record<string, Reply>>({})
  const assists = activeRuns.filter(run => run.assistance)
  const pending = approvals.filter(a => a.status === 'pending').length
  const rows = approvals.filter(a => (a.status === 'pending') !== history
    && (!kind || kind === a.approval_type)
    && [a.title, a.workflow_name, a.step_name, a.prompt, a.run_id].join(' ').toLowerCase().includes(query.trim().toLowerCase()))
  if (!history) rows.sort((a,b) => due(a) - due(b))
  const current = rows.find(a => a.id === selected) || rows[0]
  useEffect(() => {
    if (current) select(current.id)
  }, [current?.id])
  useEffect(() => {
    setDrafts(prev => Object.fromEntries(Object.entries(prev).filter(([id]) =>
      approvals.some(a => a.id === id && a.status === 'pending'))))
  }, [approvals])
  function reset() {
    search('')
    filter('')
    show(false)
  }
  async function act(fn: () => Promise<unknown>) {
    if (busy) return
    setBusy(true)
    try {
      await fn()
      await onRefresh()
    } catch (e) {
      onNotify(String(e), 'error')
    } finally { setBusy(false) }
  }
  return <Operations title={t('人工协助','Human review')} icon={InboxIcon} actions={<>
    <Refresh busy={busy} onClick={() => act(async () => {})}/>
    <button disabled={busy} onClick={() => act(async () => {
      const item = await api.createDemoApproval()
      setHistory(false)
      reset()
      select(item.id)
      show(true)
    })}><FlaskConical/>{t('创建测试请求','Create test request')}</button>
    <button className="primary" onClick={onOpenMobileModal}><Smartphone/>{t('配对手机','Pair phone')}</button>
  </>}>
    {!!assists.length && <div className="assist-requests stack">
      {assists.map(run => <div className="note warn bar" key={run.run_id}>
        <div><strong>{run.workflow_name} · {run.current_step_name}</strong><div>{run.assistance?.message}</div></div>
        <button disabled={busy} onClick={() => act(() => checkRun(run))}>
          {run.assistance?.retry ? t('确认重试','Retry step') : t('处理后复查','Check again')}
        </button>
      </div>)}
    </div>}
    <div className="ops-panel">
      <div className="ops-section bar">
        <div className="segments">
          <button aria-pressed={!history} onClick={() => { setHistory(false); reset() }}>{states.pending} · {pending}</button>
          <button aria-pressed={history} onClick={() => { setHistory(true); reset() }}>
            {t('最近处理','Recent history')} · {approvals.length - pending}
          </button>
        </div>
        <div className="tools grow justify-end">
          <SearchBox value={query} change={v => { search(v); show(false) }} label={t('搜索流程、步骤、内容或运行 ID','Search workflow, step, prompt or run ID')}/>
          <select aria-label={t('请求类型','Request type')} value={kind} onChange={e => { filter(e.target.value); show(false) }}>
            <option value="">{t('全部类型','All types')}</option>
            {Object.entries(kinds).map(([k,v]) => <option value={k} key={k}>{v}</option>)}
          </select>
        </div>
      </div>
      {!current ? <Empty icon={CheckCheck} title={query || kind ? t('没有匹配的请求','No matching requests')
        : history ? t('暂无处理记录','No recent history') : t('暂无待处理的请求','All caught up')}>
        {query || kind ? <button onClick={reset}>{t('清除筛选','Clear filters')}</button>
          : !history && <p>{t('流程需要你确认时，请求会出现在这里。电脑和手机同步处理结果。','Requests appear here when workflows need you. Responses sync with your phone.')}</p>}
      </Empty> : <div className="ops-split" data-detail={detail}>
        <div className="ops-list">
          <div className="scroll list-rows py-2">
            {rows.map(a => <button key={a.id} className="ops-row" aria-current={current.id === a.id}
              onClick={() => { select(a.id); show(true) }}>
              <span className="row-text">
                <span className="bar">
                  <span className={'badge ' + (history ? (a.status === 'approved' ? 'ok' : '') : 'info')}>
                    {history ? states[a.status] : kinds[a.approval_type]}
                  </span>
                  <small>{!history && isFinite(due(a))
                    ? t('预计截止 ','Due ') + new Date(due(a)).toTimeString().slice(0,8)
                    : (a.resolved_at || a.created_at).slice(5,16)}</small>
                </span>
                <strong>{a.title}</strong>
                <small className="truncate">{a.workflow_name || a.run_id}</small>
              </span>
            </button>)}
          </div>
        </div>
        <div className="ops-detail">
          <Back label={t('返回请求列表','Back to requests')} onClick={() => show(false)}/>
          <Review key={current.id} a={current} disabled={busy} submit={act}
            draft={drafts[current.id] || {}} update={draft => setDrafts(prev => ({ ...prev, [current.id]: draft }))}/>
        </div>
      </div>}
    </div>
  </Operations>
}

function Review({ a, disabled, submit, draft, update }: {
  a: ApprovalItem
  disabled: boolean
  submit: (fn: () => Promise<unknown>) => void
  draft: Reply
  update: (draft: Reply) => void
}) {
  const [zoom, setZoom] = useState(false)
  const { ask, dialog } = useConfirmation()
  const kind = a.approval_type
  const open = a.status === 'pending'
  const marking = open && kind === 'click_point'
  const takeover = kind === 'remote_takeover'
  const resume = a.image_meta?.takeover?.resume
  const file = a.screenshot_filename
  const point = draft.point?.file === file ? draft.point : undefined
  const text = draft.text || ''
  const ready = marking ? !!point : kind === 'confirm' || takeover || !!text.trim()
  function resolve(approved: boolean) {
    const data = kind === 'choice' ? { choice: text } : takeover ? { text: 'remote_takeover_done' }
      : point ? { click_norm_x: point.x, click_norm_y: point.y } : { text }
    submit(() => api.resolveApproval(a.id, { approved, ...(approved ? data : {}) }))
  }
  const image = file && <div className="review-image">
    <img key={file} alt={a.title} style={{ cursor: marking ? 'crosshair' : 'default' }}
      src={'/media/approvals/' + encodeURIComponent(file)} onClick={e => {
        if (!marking || !e.currentTarget.naturalWidth) return
        const r = e.currentTarget.getBoundingClientRect()
        update({ point: { file, x: (e.clientX - r.left) / r.width, y: (e.clientY - r.top) / r.height } })
      }}/>
    {point && <span style={{ top: point.y * 100 + '%', left: point.x * 100 + '%' }}/>}
  </div>
  return <>
    <div className="ops-body scroll stack review-body">
      <div className="bar">
        <div className="tools">
          <span className="badge info">{kinds[kind]}</span>
          <small>{[a.workflow_name, a.step_name].filter(Boolean).join(' / ')}</small>
        </div>
        <small className="tools"><Clock3 size={14}/>{open && isFinite(due(a))
          ? t('预计截止 ', 'Due ') + new Date(due(a)).toLocaleString() : a.resolved_at || a.created_at}</small>
      </div>
      <h3>{a.title}</h3>
      {a.prompt && <p className="whitespace-pre-wrap">{a.prompt}</p>}
      {open && takeover && <small>{resume==='auto' ? t('在电脑或手机上处理，检测通过后自动继续。','Complete on PC or phone. Resumes after verification.')
        : t('可在配对手机上接管，也可直接在电脑处理后确认。','Take over by phone or finish on the PC and confirm.')}</small>}
      {open && image && <>
        <div className="bar">
          <small>{marking ? t('点击截图标记位置，再确认提交。','Click the screenshot to mark a point, then submit.') : t('请求截图','Screenshot')}</small>
          <button onClick={() => setZoom(true)}><Maximize2/>{t('放大','Enlarge')}</button>
        </div>
        {image}
      </>}
      {marking && !file && <p className="note warn">{t('缺少截图，无法标记位置。','Screenshot unavailable for marking.')}</p>}
      {open && kind === 'text_input' && <label className="field">{t('回复内容','Response')}
        <input value={text} placeholder={t('输入回复','Enter a response')} onChange={e => update({ text: e.target.value })}/>
      </label>}
      {open && kind === 'choice' && <div className="tools">
        {a.options.map(o => <button key={o} aria-pressed={text === o} onClick={() => update({ text: o })}>
          {text === o && <Check/>}{o}
        </button>)}
      </div>}
      {!open && a.response_text && a.response_text!=='remote_takeover_done' && <details className="note info">
        <summary>{t('查看回复','View response')}</summary>
        <pre className="mt-2">{a.response_text}</pre>
      </details>}
      <small>{t('运行 ID','Run ID')} · {a.run_id}</small>
    </div>
    <div className="ops-bottom bar">
      <span className={'badge ' + (open ? 'warn' : a.status === 'approved' ? 'ok' : '')}>{states[a.status]}</span>
      {open ? <div className="tools">
        <button className="danger" disabled={disabled} onClick={() => ask(t('拒绝','Reject'), a.title + ' · ' +
          t('拒绝这条请求？','Reject this request?'), () => resolve(false))}>{t('拒绝','Reject')}</button>
        {resume!=='auto' && <button className="primary" disabled={disabled || !ready} onClick={() => resolve(true)}>
          <Check/>{resume==='verify' ? t('已处理，开始复查','Done, verify') : takeover ? t('已处理，继续运行','Done, resume') : t('确认提交','Approve')}
        </button>}
      </div> : <button className="danger" disabled={disabled} onClick={() => ask(t('删除','Delete'),
        a.title + ' · ' + t('删除这条记录？','Delete this record?'), () => submit(() => api.deleteApproval(a.id)))}>
        <Trash2/>{t('删除','Delete')}
      </button>}
    </div>
    {zoom && <OpsDialog icon={Maximize2} title={a.title} close={() => setZoom(false)} variant="image-dialog">
      <div className="scroll p-4">{image}</div>
      <div className="ops-bottom tools justify-end">
        <button onClick={() => setZoom(false)}>{t('返回请求','Back to request')}</button>
      </div>
    </OpsDialog>}
    {dialog}
  </>
}
