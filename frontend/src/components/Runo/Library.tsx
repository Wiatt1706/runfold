import { useState } from 'react'
import { ArrowLeft, CalendarClock, ChevronLeft, ChevronRight, Database, Play, Workflow as Flow } from 'lucide-react'
import { api } from '../../api/client'
import type { DataPoolItem, Schedule } from '../../types'
import { message, Resource } from './Resource'
import { PoolEntry } from './PoolEntry'

type Summary = Awaited<ReturnType<typeof api.workflowSummaries>>[number]
type FlowsProps = {
  query: string
  initialPreview?: string
  active: boolean
  edit: (id: string, summaries: Summary[]) => void
  start: (id: string, name: string, revision: string, pauseOnError: boolean) => Promise<void>
}

// Only an unambiguous full name can skip the list. Always fetch a fresh
// preview and pass its revision through the same confirmation path.
export function RunPreview({ target, active, start, choose }: Pick<FlowsProps, 'active' | 'start'> & {
  target: { id: string } | { name: string }
  choose?: () => void
}) {
  const [error, setError] = useState('')
  const [pauseOnError, setPauseOnError] = useState(false)
  const browse = choose && <button onClick={choose}><Flow/>查看流程</button>
  async function load(signal: AbortSignal) {
    let id: string
    if ('id' in target) id = target.id
    else {
      const name = target.name.trim().toLowerCase()
      const matches = (await api.workflowSummaries(signal)).filter(w => w.name.trim().toLowerCase() === name)
      if (matches.length !== 1) return { report: null }
      id = matches[0].id
    }
    return { id, report: await api.previewWorkflow(id, signal) }
  }
  return <Resource load={load} fallback={browse}>{({ id, report }, reload) => report ?
    <div className="rn-preview">
      <h3>{report.name}</h3>
      <p>{report.summary}</p>
      <label className="rn-pause-option">
        <input type="checkbox" checked={pauseOnError} onChange={e => setPauseOnError(e.target.checked)}/>
        步骤出错时暂停，等我处理
      </label>
      {error && <p role="alert">{error}</p>}
      <div className="rn-actions">
        {browse}
        {error ? <button onClick={() => { setError(''); reload() }}>重新预览</button>
          : <button disabled={active || !report.edit_revision} className="rn-primary" onClick={async () => {
            try { await start(id, report.name, report.edit_revision, pauseOnError) }
            catch (e) { setError(message(e)) }
          }}><Play/>确认运行</button>}
      </div>
    </div> : browse
  }</Resource>
}

export function Flows({ query, edit, start, active, initialPreview = '' }: FlowsProps) {
  const [filter, setFilter] = useState(query)
  const [preview, setPreview] = useState(initialPreview)
  if (preview) return <>
    <button onClick={() => setPreview('')} disabled={active}><ArrowLeft/>返回流程</button>
    <RunPreview key={preview} target={{ id: preview }} active={active} start={start}/>
  </>
  return <Resource load={api.workflowSummaries}>{rows => {
    const matches = rows.filter(w => w.name.toLowerCase().includes(filter.trim().toLowerCase()))
    return <>
      <h3>我的流程</h3>
      {(rows.length > 6 || filter || query) && <input type="search" className="rn-field" placeholder="搜索流程"
        aria-label="搜索流程" value={filter} onChange={e => setFilter(e.target.value)} />}
      {!matches.length && <p>{filter ? '没有匹配的流程' : '暂时没有流程，可以在对话中描述需要的步骤。'}</p>}
      {matches.map(w => <div className="rn-row" key={w.id}>
        <Flow/><div><strong>{w.name}</strong><small>{w.step_count} 个主步骤{w.description && ' · ' + w.description}</small></div>
        <button onClick={() => edit(w.id, rows)}>编辑</button>
        <button disabled={active} title="预览后运行" aria-label={'运行' + w.name}
          onClick={() => setPreview(w.id)}><Play/></button>
      </div>)}
    </>
  }}</Resource>
}

function RecordEditor({ item, pool, saved }: { item: DataPoolItem; pool: string; saved: () => void }) {
  const [editing, setEditing] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const isText = typeof item.value === 'string'
  const display = isText ? item.value : JSON.stringify(item.value, null, 2)
  return <div className="rn-row"><div>
    <small>第 {item.seq} 条 · {({ available: '可用', consumed: '已取用', claimed: '使用中', review: '待核对' })[item.status]}</small>
    {editing ? <form onSubmit={async e => {
      e.preventDefault()
      const raw = String(new FormData(e.currentTarget).get('value'))
      setBusy(true)
      try {
        const value = isText ? raw : JSON.parse(raw)
        if (!isText && (typeof value !== typeof item.value || Array.isArray(value) !== Array.isArray(item.value))) {
          throw new Error('请保留原记录的数据类型')
        }
        await api.editPoolItem(pool, item.id, item.raw_text, value)
        saved()
      } catch (e) { setError(message(e)) }
      finally { setBusy(false) }
    }}>
      <textarea name="value" className="rn-field" aria-label="记录内容" rows={4} defaultValue={display} required/>
      {error && <p role="alert">{error}</p>}
      <div className="rn-actions">
        <button type="button" onClick={() => setEditing(false)} disabled={busy}>取消</button>
        <button className="rn-primary" disabled={busy}>保存记录</button>
      </div>
    </form> : <pre>{display}</pre>}
  </div>
    {!editing && item.status === 'available' && <button onClick={() => { setError(''); setEditing(true) }}>编辑</button>}
  </div>
}

export function Pools({ initialPool = '' }: { initialPool?: string }) {
  const [pool, setPool] = useState(initialPool)
  const [page, setPage] = useState(1)
  if (pool) return <>
    <button onClick={() => setPool('')}><ArrowLeft/>返回数据池</button>
    <Resource key={pool + '/' + page} load={signal => api.poolPage(pool, page, {}, signal)}>{(data, reload) => <>
      <h3>{data.name}</h3><small>共 {data.matches} 条记录</small>
      <PoolEntry pool={data} saved={() => page === 1 ? reload() : setPage(1)}/>
      {data.items?.map(item => <RecordEditor key={item.id} item={item} pool={pool} saved={reload}/>)}
      {data.pages > 1 && <div className="rn-actions">
        <button aria-label="上一页" disabled={page <= 1} onClick={() => setPage(page - 1)}><ChevronLeft/></button>
        {page} / {data.pages}
        <button aria-label="下一页" disabled={page >= data.pages} onClick={() => setPage(page + 1)}><ChevronRight/></button>
      </div>}
    </>}</Resource>
  </>
  return <Resource load={api.listPools}>{rows => <>
    <h3>数据池</h3>
    {!rows.length && <p>暂无数据池</p>}
    {rows.map(p => <div className="rn-row" key={p.id}>
      <Database/><div><strong>{p.name}</strong><small>共 {p.total_count} 条 · 可用 {p.available_count} 条</small></div>
      <button onClick={() => { setPage(1); setPool(p.id) }}>查看</button>
    </div>)}
  </>}</Resource>
}

function ScheduleRow({ initial }: { initial: Schedule }) {
  const [task, setTask] = useState(initial)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const cron = task.cron_expr?.match(/^(\d{1,2})\s+(\d{1,2})(\s+\S+\s+\S+\s+\S+)$/)
  const time = task.trigger_type === 'cron' && cron && `${cron[2].padStart(2, '0')}:${cron[1].padStart(2, '0')}`
  const trigger = task.trigger_type === 'interval' ? `每 ${task.interval_seconds} 秒`
    : task.trigger_type === 'once' ? task.run_at : task.cron_expr
  async function save(patch: Partial<Schedule>) {
    setBusy(true)
    setError('')
    try { setTask(await api.updateSchedule(task.id, patch)) }
    catch (e) { setError(message(e)) }
    finally { setBusy(false) }
  }
  return <div className="rn-row"><CalendarClock/><div>
    <strong>{task.name}</strong>
    <small>{task.enabled ? '已启用' : '已暂停'} · {trigger}</small>
    {time && cron && <form key={time} onSubmit={e => {
      e.preventDefault()
      const [h, m] = String(new FormData(e.currentTarget).get('time')).split(':')
      void save({ cron_expr: `${Number(m)} ${Number(h)}${cron[3]}` })
    }}>
      <input type="time" aria-label="执行时间" name="time" defaultValue={time} required disabled={busy}/>
      <button disabled={busy}>保存时间</button>
    </form>}
    {error && <p role="alert">{error}</p>}
  </div>
    <button disabled={busy} onClick={() => void save({ enabled: !task.enabled })}>{task.enabled ? '暂停' : '启用'}</button>
  </div>
}

export function Schedules() {
  return <Resource load={api.listSchedules}>{rows => <>
    <h3>定时任务</h3>
    {!rows.length && <p>暂无定时任务</p>}
    {rows.map(task => <ScheduleRow key={task.id} initial={task}/>)}
  </>}</Resource>
}
