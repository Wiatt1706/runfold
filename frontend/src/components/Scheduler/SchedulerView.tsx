import { useEffect, useMemo, useState } from 'react'
import { Empty, Operations, OpsDialog, Pager, Refresh, SearchBox, useConfirmation } from '../Operations'
import { AppWindow, ArrowDown, ArrowUp, ArrowUpDown, CalendarClock, CalendarDays, Clock3, FolderSearch, History, Pause, Pencil, Play, Plus, Timer, Trash2 } from 'lucide-react'
import { api, type ScheduleOccurrence } from '../../api/client'
import { t } from '../../locale'
import type { Schedule, Workflow } from '../../types'
import { ScheduleForm, versionLabel } from './ScheduleForm'
import { TRIGGER_MODES, formatScheduleRule, isEventTrigger } from './scheduleRules'

interface Props {
  schedules: Schedule[]
  workflows: Workflow[]
  onRefresh: () => Promise<void>
  onNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void
}

const filters = {
  all: t('全部', 'All'),
  active: t('已启用', 'Active'),
  paused: t('已暂停', 'Paused'),
  inactive: t('无下次运行', 'No upcoming run'),
}
const modeIcons = { interval: Timer, cron: CalendarDays, once: Clock3, file_watch: FolderSearch, window_watch: AppWindow }
const historyLabel = t('触发记录', 'Trigger history')

const pageSize = 50
const orderLabels = {
  next_run_at: t('下次执行', 'Next run'),
  name: t('计划名称', 'Schedule name'),
  last_run_at: t('上次执行', 'Last run'),
}
type Order = keyof typeof orderLabels

function status(s: Schedule) {
  if (!s.enabled) return 'paused'
  if (isEventTrigger(s.trigger_type)) return 'active'
  return s.next_run_at ? 'active' : 'inactive'
}

export function SchedulerView({ schedules, workflows, onRefresh, onNotify }: Props) {
  const { ask, dialog } = useConfirmation()
  const [mode, setMode] = useState('')
  const [filter, setFilter] = useState('all')
  const [query, setQuery] = useState('')
  const [editing, setEditing] = useState<Schedule | null | undefined>()
  const [history, setHistory] = useState<Schedule>()
  const [busy, setBusy] = useState(false)
  const [sort, setSort] = useState<Order>('next_run_at')
  const [descending, setDescending] = useState(false)
  const [page, setPage] = useState(1)
  const needle = query.trim().toLowerCase()
  const { visible, counts } = useMemo(() => {
    const counts = { all: 0, active: 0, paused: 0, inactive: 0 }
    const visible = schedules.filter(s => {
      if (mode && s.trigger_type !== mode) return false
      if (needle && ![s.name, s.workflow_name, s.cron_expr, versionLabel(s), formatScheduleRule(s)]
        .join(' ').toLowerCase().includes(needle)) return false
      counts.all++
      counts[status(s)]++
      return filter === 'all' || status(s) === filter
    })
    visible.sort((a, b) => {
      const left = a[sort]
      const right = b[sort]
      if (!left || !right) return Number(!!right) - Number(!!left)
      return (descending ? -1 : 1) * left.localeCompare(right)
    })
    return { visible, counts }
  }, [schedules, needle, mode, filter, sort, descending])
  const pages = Math.max(1, Math.ceil(visible.length / pageSize))
  const currentPage = Math.min(page, pages)
  const pageRows = visible.slice((currentPage - 1) * pageSize, currentPage * pageSize)
  const filtered = !!(needle || mode || filter !== 'all')
  function orderBy(key: Order) {
    setDescending(key === sort ? !descending : key === 'last_run_at')
    setSort(key)
    setPage(1)
  }
  const Direction = descending ? ArrowDown : ArrowUp
  async function act(fn: () => Promise<unknown>, message: string) {
    if (busy) return
    setBusy(true)
    try {
      await fn()
      await onRefresh()
      onNotify(message, 'success')
      return true
    } catch (e: any) {
      onNotify(e.message, 'error')
    } finally {
      setBusy(false)
    }
  }
  const reset = () => { setFilter('all'); setQuery(''); setMode(''); setPage(1) }
  const remove = t('删除计划','Delete schedule')
  const run = t('立即运行','Run now')
  const newLabel = t('新建计划','New schedule')
  return <Operations className="ops-workspace scheduler-workspace" title={t('定时任务','Schedules')} icon={CalendarClock} actions={<>
    <Refresh busy={busy} onClick={() => act(async () => {}, t('已刷新','Refreshed'))}/>
    <button className="primary" disabled={busy} onClick={() => setEditing(null)}><Plus/>{newLabel}</button>
  </>}>
    <div className="ops-panel schedules">
      <div className="ops-section bar schedule-controls">
        <div className="segments">
          {Object.entries(filters).map(([key,label]) => <button key={key} aria-pressed={filter === key}
            onClick={() => { setFilter(key); setPage(1) }}>{label} <span>{counts[key as keyof typeof counts]}</span></button>)}
        </div>
        <div className="tools grow justify-end">
          <SearchBox label={t('搜索计划、流程或 Cron 表达式','Search schedule, workflow or cron')} value={query} change={text => { setQuery(text); setPage(1) }}/>
          <select aria-label={t('计划类型','Schedule type')} value={mode} onChange={e => { setMode(e.target.value); setPage(1) }}>
            <option value="">{t('全部类型','All types')}</option>
            {Object.entries(TRIGGER_MODES).map(([key,label]) => <option key={key} value={key}>{label}</option>)}
          </select>
          <select className="schedule-sort" aria-label={t('排序依据','Sort by')} value={sort}
            onChange={e => orderBy(e.target.value as Order)}>
            {Object.entries(orderLabels).map(([key,label]) => <option key={key} value={key}>{label}</option>)}
          </select>
          <button className="schedule-sort icon-btn" aria-label={t('切换排序方向', 'Reverse sort')}
            onClick={() => orderBy(sort)}><Direction /></button>
        </div>
      </div>
      <div className="scroll" key={JSON.stringify([currentPage, mode, filter, needle, sort, descending])}>
        {!visible.length ? <Empty icon={CalendarClock} title={schedules.length ? t('没有匹配的计划','No matches') : t('还没有定时任务','No schedules yet')}>
          {schedules.length ? <button onClick={reset}>{t('清除筛选','Clear filters')}</button>
            : <>
              <p>{t('按时间定期运行流程，或在出现新文件、弹出窗口时自动触发。','Run a workflow on a schedule, or trigger it automatically when a new file or window appears.')}</p>
              <button className="primary" disabled={busy} onClick={() => setEditing(null)}><Plus/>{newLabel}</button>
            </>}
        </Empty> : <>
          <div className="schedule-row schedule-heading">
            {(['name', 'rule', 'next_run_at', 'last_run_at'] as const).map(key => {
              if (key === 'rule') return <span key={key}>{t('触发规则','Rule')}</span>
              const Icon = sort === key ? Direction : ArrowUpDown
              return <button key={key} className="ghost" aria-pressed={sort === key} onClick={() => orderBy(key)}>
                {orderLabels[key]}<Icon/>
              </button>
            })}
            <span>{t('操作','Actions')}</span>
          </div>
          {pageRows.map(s => {
            const Icon = modeIcons[s.trigger_type]
            return <article key={s.id} className="schedule-row">
              <div className="flex items-center gap-3 min-w-0">
                <span className="tile" data-icon={s.trigger_type}><Icon size={17}/></span>
                <div className="min-w-0">
                  <strong title={s.name} className="block truncate">{s.name}</strong>
                  <div className="flex items-center gap-1.5 mt-1">
                    <span className={'badge ' + (s.version_id ? 'info' : '')}>{versionLabel(s)}</span>
                    <small className="truncate" title={s.workflow_name}>{s.workflow_name}</small>
                  </div>
                </div>
              </div>
              <div className="schedule-rule">
                <div title={s.cron_expr || ''}>{formatScheduleRule(s)}</div>
                <small>{TRIGGER_MODES[s.trigger_type]}{s.timezone && ' · ' + s.timezone}{s.prevent_overlap && t(' · 防重叠',' · Skip overlaps')}{s.max_retries > 0 && t(` · 重试 ${s.max_retries} 次`, ` · ${s.max_retries} retries`)}{s.catch_up_missed && t(' · 错过补跑',' · Catch up missed')}</small>
              </div>
              <div className="schedule-next">
                {s.enabled && isEventTrigger(s.trigger_type) ? (
                  <span className="badge ok">{t('实时监听中', 'Watching live')}</span>
                ) : s.enabled && s.next_run_at ? (
                  <strong className="next-run" title={filters.active}><span className="next-label">{t('下次执行 ','Next run ')}</span>{s.next_run_at}</strong>
                ) : (
                  <span className={'badge ' + (s.enabled ? 'warn' : '')}>{filters[status(s)]}</span>
                )}
                {s.last_run_at && <small className="compact-last">{t('上次 ', 'Last ')}{s.last_run_at}</small>}
              </div>
              <div className="schedule-last">{s.last_run_at || '—'}</div>
              <div className="tools schedule-actions">
                <button className="ghost icon-btn" disabled={busy} title={historyLabel} aria-label={historyLabel}
                  onClick={() => setHistory(s)}><History/></button>
                <button className="ghost icon-btn" title={t('编辑','Edit')} aria-label={t('编辑','Edit')}
                  disabled={busy} onClick={() => setEditing(s)}><Pencil/></button>
                <button className="schedule-toggle" disabled={busy} onClick={() => act(() => api.updateSchedule(s.id, { enabled: !s.enabled }),
                  s.enabled ? t('计划已暂停','Paused') : t('计划已启用','Enabled'))}>
                  {s.enabled ? <Pause/> : <CalendarClock/>}{s.enabled ? t('暂停','Pause') : t('启用','Enable')}
                </button>
                <button title={run} aria-label={run} className="icon-btn ghost schedule-run" disabled={busy || (!!s.version_number && !s.version_id)}
                  onClick={() => ask(run, s.name + ' · ' + versionLabel(s) + ' · ' + t('立即执行此流程？','Run this workflow now?'),
                    () => act(() => s.version_id
                      ? api.runWorkflowVersion(s.workflow_id, s.version_id, s.variables)
                      : api.runWorkflow(s.workflow_id, { variables: s.variables }), t('已提交执行','Run requested')), false)}>
                  <Play/>
                </button>
                <button className="icon-btn ghost danger" title={remove} aria-label={remove} disabled={busy}
                  onClick={() => ask(remove, t('删除计划？ ','Delete schedule? ') + s.name,
                    () => act(() => api.deleteSchedule(s.id), t('已删除','Deleted')))}><Trash2/></button>
              </div>
            </article>
          })}
        </>}
      </div>
      <div className="ops-bottom bar"><small className="tools"><Clock3 size={14}/>
        {t('默认按工作台电脑本地时间执行，可为每个计划指定时区；请保持开机。','Schedules default to the host PC’s local time and support a per-schedule timezone. Keep it awake.')}
      </small>
        <div className="tools">
          {filtered && !!visible.length && <button className="ghost" onClick={reset}>{t('清除筛选','Clear filters')}</button>}
          <small>{t('共 ','Total ')}{visible.length}</small>
          {pages > 1 && <Pager page={currentPage} pages={pages} change={setPage} label={t('计划分页','Schedule pages')}/>}
        </div>
      </div>
    </div>
    {history && <ScheduleHistory schedule={history} close={() => setHistory(undefined)}/>}
    {editing !== undefined && <ScheduleForm value={editing} workflows={workflows} busy={busy} close={() => setEditing(undefined)}
      save={async data => {
        const ok = await act(() => editing ? api.updateSchedule(editing.id, data) : api.createSchedule(data),
          t('计划已保存','Schedule saved'))
        if (ok) {
          if (!editing) reset()
          setEditing(undefined)
        }
      }}/>}
    {dialog}
  </Operations>
}

const outcomes = {
  admitted: { label: t('已接纳', 'Admitted'), tone: 'info' },
  skipped: { label: t('已跳过', 'Skipped'), tone: 'warn' },
  missed: { label: t('已错过', 'Missed'), tone: 'warn' },
  failed: { label: t('触发失败', 'Trigger failed'), tone: 'bad' },
}
const runLabels: Record<string, string> = {
  queued: t('排队中', 'Queued'),
  running: t('运行中', 'Running'),
  completed: t('成功', 'Succeeded'),
  failed: t('失败', 'Failed'),
  stopped: t('已停止', 'Stopped'),
}

function ScheduleHistory({ schedule, close }: { schedule: Schedule; close: () => void }) {
  const [rows, setRows] = useState<ScheduleOccurrence[]>()
  const [error, setError] = useState('')
  const [revision, refresh] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    const timer = window.setTimeout(async () => {
      try {
        const data = await api.listScheduleOccurrences(schedule.id, controller.signal)
        if (!controller.signal.aborted) setRows(data)
      } catch (e) {
        if (!controller.signal.aborted) setError(String(e))
      }
    }, 0)
    return () => { window.clearTimeout(timer); controller.abort() }
  }, [schedule.id, revision])
  const loading = !rows && !error
  return <OpsDialog title={historyLabel} icon={History} close={close}>
    <div className="ops-section bar">
      <div className="min-w-0 flex-1">
        <strong className="block truncate" title={schedule.name}>{schedule.name}</strong>
        <small>{t('最近 20 次触发', 'Latest 20 triggers')} · {schedule.timezone || t('本地时间', 'Local time')}</small>
      </div>
      <Refresh busy={loading} onClick={() => { setRows(undefined); setError(''); refresh(n => n + 1) }}/>
    </div>
    <div className="ops-body scroll">
      {loading && <p role="status">{t('加载中…', 'Loading…')}</p>}
      {error && <p role="alert" className="note bad break-words">{error}</p>}
      {rows?.length === 0 && <Empty icon={History} title={t('暂无触发记录', 'No triggers yet')}/>}
      {rows?.map(row => {
        const outcome = outcomes[row.status]
        return <article key={row.scheduled_for} className="border-b border-slate-100 py-3 first:pt-0 last:border-0 last:pb-0 space-y-1">
          <div className="bar">
            <time dateTime={row.scheduled_for} title={row.scheduled_for}>
              {t('计划时间', 'Scheduled')} · {new Date(row.scheduled_for).toLocaleString(t('zh-CN', 'en-US'))}
            </time>
            <div className="tools">
              {!!row.retry_count && <span className="badge warn">{t(`重试 ${row.retry_count} 次`, `Retry ${row.retry_count}`)}</span>}
              {!!(row.version_id || row.version_number) && <span className="badge info">{versionLabel(row)}</span>}
              <span className={'badge ' + outcome.tone}>{outcome.label}</span>
            </div>
          </div>
          {row.run_id && <div className="bar">
            <small className="break-all select-text">{t('运行 ID', 'Run ID')} · {row.run_id}</small>
            <span className={'badge ' + (row.run_status === 'completed' ? 'ok' : row.run_status === 'failed' ? 'bad' : '')}>
              {row.run_status ? runLabels[row.run_status] || row.run_status : t('运行记录不可用', 'Run unavailable')}
            </span>
          </div>}
          {row.reason && <p className="break-words">{row.reason}</p>}
        </article>
      })}
    </div>
  </OpsDialog>
}
