import { useEffect, useMemo, useState } from 'react'
import { Empty, Operations, OpsDialog, Pager, Refresh, SearchBox, useConfirmation } from '../Operations'
import { AppWindow, ArrowDown, ArrowUp, ArrowUpDown, CalendarClock, CalendarDays, Clock3, FolderSearch, History, Pause, Pencil, Play, Plus, Timer, Trash2 } from 'lucide-react'
import { api, type ScheduleOccurrence } from '../../api/client'
import { t } from '../../locale'
import type { Schedule, Workflow, WorkflowVersionRef } from '../../types'
import type { VersionSummary } from '../../types/workflowVersions'

interface Props {
  schedules: Schedule[]
  workflows: Workflow[]
  onRefresh: () => Promise<void>
  onNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void
}
const presets = [
  ['0 9 * * 1-5', t('工作日 09:00', 'Weekdays 09:00')],
  ['0 9 * * *', t('每天 09:00', 'Daily 09:00')],
  ['30 8 * * 1', t('周一 08:30', 'Mondays 08:30')],
  ['0 18 * * 1-5', t('工作日 18:00', 'Weekdays 18:00')],
  ['0 * * * *', t('每小时', 'Hourly')],
  ['*/5 * * * *', t('每 5 分钟', 'Every 5 minutes')],
]
const modes = {
  cron: t('周期计划', 'Recurring'),
  interval: t('固定间隔', 'Interval'),
  once: t('单次执行', 'Once'),
  file_watch: t('目录新文件', 'File watch'),
  window_watch: t('窗口弹出', 'Window watch'),
}
const filters = {
  all: t('全部', 'All'),
  active: t('已启用', 'Active'),
  paused: t('已暂停', 'Paused'),
  inactive: t('无下次运行', 'No upcoming run'),
}
const days = [t('一','Mo'), t('二','Tu'), t('三','We'), t('四','Th'), t('五','Fr'), t('六','Sa'), t('日','Su')]
const modeIcons = { interval: Timer, cron: CalendarDays, once: Clock3, file_watch: FolderSearch, window_watch: AppWindow }
const historyLabel = t('触发记录', 'Trigger history')
const followDraft = t('跟随草稿', 'Follow draft')

function versionLabel(item: WorkflowVersionRef) {
  if (item.version_number) return 'v' + item.version_number
  return item.version_id ? t('已绑定版本', 'Pinned version') : followDraft
}

function weekly(expr: string) {
  const match = /^(\d{1,2}) (\d{1,2}) \* \* (\*|1-5|[1-7](?:,[1-7])*)$/.exec(expr)
  if (!match || +match[1] > 59 || +match[2] > 23) return
  const time = match[2].padStart(2, '0') + ':' + match[1].padStart(2, '0')
  const selected = match[3] === '*' ? [1,2,3,4,5,6,7] : match[3] === '1-5' ? [1,2,3,4,5] : match[3].split(',').map(Number)
  return { time, selected }
}

function weeklyCron(time: string, selected: number[]) {
  const [hour, minute] = time.split(':').map(Number)
  const values = [...selected].sort().join(',')
  const weekdays = values === '1,2,3,4,5,6,7' ? '*' : values === '1,2,3,4,5' ? '1-5' : values
  return [minute, hour, '*', '*', weekdays].join(' ')
}

const pageSize = 50
const orderLabels = {
  next_run_at: t('下次执行', 'Next run'),
  name: t('计划名称', 'Schedule name'),
  last_run_at: t('上次执行', 'Last run'),
}
type Order = keyof typeof orderLabels

function isEventTrigger(type: Schedule['trigger_type']) {
  return type === 'file_watch' || type === 'window_watch'
}
function status(s: Schedule) {
  if (!s.enabled) return 'paused'
  if (isEventTrigger(s.trigger_type)) return 'active'
  return s.next_run_at ? 'active' : 'inactive'
}
function rule(s: Schedule) {
  if (s.trigger_type === 'file_watch') {
    const cfg = s.event_config || {}
    return `${cfg.pattern || '*'} @ ${cfg.directory || '—'}`
  }
  if (s.trigger_type === 'window_watch') {
    const cfg = s.event_config || {}
    const parts = [cfg.title_pattern, cfg.process_pattern].filter(Boolean)
    return parts.join(' · ') || t('未配置窗口规则', 'No window pattern')
  }
  if (s.trigger_type === 'interval') return t('每 ', 'Every ') + s.interval_seconds + ' s'
  if (s.trigger_type === 'once') return s.run_at?.replace('T', ' ')
  const pattern = weekly(s.cron_expr || '')
  if (!pattern) return presets.find(([v]) => v === s.cron_expr)?.[1] || s.cron_expr
  const labels = pattern.selected.join(',') === '1,2,3,4,5,6,7' ? t('每天','Daily')
    : pattern.selected.join(',') === '1,2,3,4,5' ? t('工作日','Weekdays')
      : t('周','') + pattern.selected.map(d => days[d - 1]).join(t('、',', '))
  return labels + ' ' + pattern.time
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
      if (needle && ![s.name, s.workflow_name, s.cron_expr, versionLabel(s), rule(s)]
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
            {Object.entries(modes).map(([key,label]) => <option key={key} value={key}>{label}</option>)}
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
            : <p>{t('新建计划，让已保存的流程按时运行。','Add a schedule for a saved workflow.')}</p>}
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
                <div title={s.cron_expr || ''}>{rule(s)}</div>
                <small>{modes[s.trigger_type]}{s.timezone && ' · ' + s.timezone}{s.prevent_overlap && t(' · 防重叠',' · Skip overlaps')}{s.max_retries > 0 && t(` · 重试 ${s.max_retries} 次`, ` · ${s.max_retries} retries`)}{s.catch_up_missed && t(' · 错过补跑',' · Catch up missed')}</small>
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

function useVersionOptions(workflowId: string | undefined) {
  const [result, setResult] = useState<{ workflowId: string; versions: VersionSummary[]; failed?: boolean }>()
  const [revision, refresh] = useState(0)
  useEffect(() => {
    if (!workflowId) return
    let active = true
    const controller = new AbortController()
    const timer = window.setTimeout(async () => {
      const timeout = window.setTimeout(() => controller.abort(), 12000)
      try {
        const data = await api.listWorkflowVersions(workflowId, controller.signal)
        if (active) setResult({ workflowId, versions: data.versions ?? [] })
      } catch {
        if (active) setResult({ workflowId, versions: [], failed: true })
      } finally {
        clearTimeout(timeout)
      }
    }, 0)
    return () => {
      active = false
      clearTimeout(timer)
      controller.abort()
    }
  }, [workflowId, revision])
  return {
    result: result?.workflowId === workflowId ? result : undefined,
    retry: () => { setResult(undefined); refresh(n => n + 1) },
  }
}

function ScheduleForm({
  value,
  workflows,
  save,
  busy,
  close,
}: {
  value: Schedule | null
  workflows: Workflow[]
  save: (data: Partial<Schedule>) => Promise<void>
  busy: boolean
  close: () => void
}) {
  const [workflow, setWorkflow] = useState(value?.workflow_id || workflows[0]?.id || '')
  const [choice, setChoice] = useState(value ? value.version_id ?? '' : undefined)
  const [name, setName] = useState(value?.name || '')
  const [mode, setMode] = useState<Schedule['trigger_type']>(value?.trigger_type || 'cron')
  const [cron, setCron] = useState(value?.cron_expr || presets[0][0])
  const [interval, setIntervalValue] = useState(value?.interval_seconds ?? 5)
  const [unit, setUnit] = useState(value?.interval_seconds ? 1 : 60)
  const [once, setOnce] = useState(value?.run_at?.replace(' ', 'T') || '')
  const [eventCfg, setEventCfg] = useState<Record<string, any>>(value?.event_config || {})
  const [overlap, setOverlap] = useState(value?.prevent_overlap ?? true)
  const [timezone, setTimezone] = useState(value?.timezone || '')
  const [retries, setRetries] = useState(value?.max_retries ?? 0)
  const [catchUp, setCatchUp] = useState(value?.catch_up_missed ?? false)
  const [vars, setVars] = useState(JSON.stringify(value?.variables || {}, null, 2))
  const [error, setError] = useState('')
  const [preview, setPreview] = useState<{ expr: string; next_times: string[]; valid: boolean }>()
  const id = workflow || workflows[0]?.id
  const { result, retry } = useVersionOptions(id)
  // An explicit empty choice means draft, even if a newer version is available.
  const versionId = choice ?? (result && !result.failed ? result.versions[0]?.id ?? '' : undefined)
  const selected = result?.versions.find(item => item.id === versionId)
  const changed = value && versionId !== (value.version_id ?? '')
  const versionReady = !!result && versionId !== undefined
  useEffect(() => {
    if (mode !== 'cron') return
    let valid = true
    setPreview(undefined)
    const timer = setTimeout(async () => {
      try {
        const data = await api.cronPreview(cron, 5, timezone.trim())
        if (valid) setPreview({ ...data, expr: cron })
      } catch {
        if (valid) setPreview({ expr: cron, valid: false, next_times: [] })
      }
    }, 220)
    return () => {
      valid = false
      clearTimeout(timer)
    }
  }, [cron, mode, timezone])
  const pattern = weekly(cron)
  const eventReady = mode === 'file_watch'
    ? !!(String(eventCfg.directory || '').trim())
    : mode === 'window_watch'
    ? !!(String(eventCfg.title_pattern || '').trim() || String(eventCfg.process_pattern || '').trim())
    : true
  const ready = (mode !== 'cron' || (preview?.valid && preview.expr === cron)) && eventReady
  return (
    <OpsDialog title={value ? t('编辑计划','Edit schedule') : t('新建计划','New schedule')}
      icon={CalendarClock} close={close} busy={busy} variant="schedule-form">
    <form
      onSubmit={(e) => {
        e.preventDefault()
        if (!id || busy || !ready || !versionReady) return
        let variables
        try {
          variables = JSON.parse(vars || '{}')
          if (!variables || Array.isArray(variables) || typeof variables !== 'object') throw Error()
        } catch {
          setError(t('变量必须是 JSON 对象', 'Enter a JSON object for variables'))
          return
        }
        setError('')
        void save({
          ...(value ? {} : { workflow_id: id }),
          ...(!value || changed ? { version_id: versionId } : {}),
          name: name.trim() || workflows.find((w) => w.id === id)?.name || 'Schedule',
          enabled: value?.enabled ?? true,
          trigger_type: mode,
          variables,
          prevent_overlap: overlap,
          max_retries: Math.max(0, Math.min(5, Math.floor(retries || 0))),
          timezone: isEventTrigger(mode) ? '' : timezone.trim(),
          catch_up_missed: isEventTrigger(mode) ? false : catchUp,
          cron_expr: mode === 'cron' ? cron.trim() : null,
          interval_seconds: mode === 'interval' ? interval * unit : null,
          run_at: mode === 'once' ? once : null,
          event_config: isEventTrigger(mode) ? {
            ...eventCfg,
            ...(mode === 'file_watch' ? { pattern: String(eventCfg.pattern || '*').trim() || '*', cooldown_sec: Number(eventCfg.cooldown_sec || 3) } : {}),
            ...(mode === 'window_watch' ? { cooldown_sec: Number(eventCfg.cooldown_sec || 5) } : {}),
          } : {},
        })
      }}
    >
      <div className="ops-body stack scroll">
      <div className="two">
        <label className="field">
          {t('执行流程', 'Workflow')}
          <select required disabled={!!value || busy} value={id || ''} onChange={(e) => {
            setWorkflow(e.target.value)
            setChoice(undefined)
          }}>
            {!workflows.length && <option value="">{t('请先创建流程', 'Create a workflow first')}</option>}
            {workflows.map((w) => (
              <option key={w.id} value={w.id}>
                {w.name}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          {t('计划名称', 'Schedule name')}
          <input
            value={name}
            placeholder={t('默认使用流程名称', 'Defaults to workflow name')}
            onChange={(e) => setName(e.target.value)}
          />
        </label>
      </div>
      {id && <div className="space-y-1.5">
        <label className="field">
          {t('执行版本', 'Execution version')}
          <select aria-label={t('执行版本', 'Execution version')} aria-describedby="schedule-version-help"
            disabled={busy || !result} value={versionId ?? 'pending'} onChange={e => setChoice(e.target.value)}>
            {versionId === undefined && <option disabled value="pending">{result?.failed
              ? t('请选择执行版本', 'Choose a version') : t('加载版本中…', 'Loading versions…')}</option>}
            {value?.version_id && !result?.versions.some(v => v.id === value.version_id) &&
              <option value={value.version_id}>{versionLabel(value)} · {t('当前绑定', 'Current')}</option>}
            {result?.versions.map((item, index) => <option key={item.id} value={item.id}>
              {versionLabel(item)}{index === 0 && t('（最新）', ' (latest)')} · {item.created_at}
              {item.note && ' · ' + item.note.slice(0, 72)}
            </option>)}
            <option value="">{followDraft}</option>
          </select>
        </label>
        <div id="schedule-version-help" aria-live="polite">
          {result?.failed && <div className="tools">
            <small role="alert">{t('无法加载版本，请重试或使用当前选项。', 'Could not load versions. Retry or use the available option.')}</small>
            <button type="button" className="ghost" onClick={retry} disabled={busy}>{t('重试', 'Retry')}</button>
          </div>}
          {versionReady && <small className="block break-words">
            {changed && <b>{versionLabel(value)} → {selected ? versionLabel(selected) : followDraft} · </b>}
            {versionId
              ? choice === undefined
                ? t('默认固定到最新发布的版本。后续发布不会自动切换。', 'The latest release is selected by default. Future releases will not change this schedule.')
                : t('保存后，计划只运行所选版本。编辑草稿或发布新版本不会改变绑定。', 'This schedule will stay on the selected release across edits and new releases.')
              : t('每次触发都会读取最新保存的草稿，后续编辑将影响计划。', 'Each run uses the latest saved draft. Future edits will affect this schedule.')}
          </small>}
        </div>
      </div>}
      <div className="segments">
        {(Object.keys(modes) as Array<keyof typeof modes>).map((k) => (
          <button key={k} type="button" aria-pressed={k === mode} onClick={() => setMode(k)}>
            {modes[k]}
          </button>
        ))}
      </div>
      {mode === 'cron' ? (
        <>
          <div className="tools schedule-presets">
            {presets.map(([v, l]) => (
              <button type="button" key={v} aria-pressed={cron === v} onClick={() => setCron(v)}>
                {l}
              </button>
            ))}
          </div>
          {pattern && <div className="tools">
            <input aria-label={t('每天执行时间','Time of day')} type="time" value={pattern.time}
              onChange={e => { if (e.target.value) setCron(weeklyCron(e.target.value, pattern.selected)) }}/>
            <div className="tools weekdays">
              {days.map((day,index) => {
                const n = index + 1
                const picked = pattern.selected.includes(n)
                return <button key={n} type="button" aria-pressed={picked} aria-label={t('周','') + day}
                  disabled={picked && pattern.selected.length === 1}
                  onClick={() => setCron(weeklyCron(pattern.time, picked ? pattern.selected.filter(d => d !== n) : [...pattern.selected,n]))}>{day}</button>
              })}
            </div>
          </div>}
          <label className="field">
            {t(
              'Cron 表达式 · 分 时 日 月 周（可在开头加秒）',
              'Cron · minute hour day month weekday (optional seconds first)',
            )}
            <input required value={cron} onChange={(e) => setCron(e.target.value)} />
          </label>
          <div className={'note ' + (preview && !ready ? 'bad' : 'info')}>
            <strong>{t('未来 5 次执行', 'Next 5 runs')}{timezone.trim() && ' · ' + timezone.trim()}</strong>
            <div className="time-preview">
              {!preview
                ? '…'
                : ready
                  ? preview.next_times.map(time => <span key={time}>{time.slice(0,10)}<b>{time.slice(11)}</b></span>)
                  : t('无法生成执行时间，请检查规则', 'Unable to preview this rule')}
            </div>
          </div>
        </>
      ) : mode === 'once' ? (
        <label className="field">
          {t('执行时间', 'Run at')}
          <input type="datetime-local" required step="1" value={once} onChange={(e) => setOnce(e.target.value)} />
        </label>
      ) : mode === 'file_watch' ? (
        <div className="stack">
          <label className="field">
            {t('监听目录绝对路径', 'Directory absolute path')}
            <input required placeholder="D:\\Downloads" value={eventCfg.directory ?? ''}
              onChange={(e) => setEventCfg({ ...eventCfg, directory: e.target.value })} />
          </label>
          <div className="two">
            <label className="field">
              {t('文件名通配符（自动过滤临时下载文件）', 'Filename glob (temp files ignored)')}
              <input placeholder="*.xlsx" value={eventCfg.pattern ?? '*'}
                onChange={(e) => setEventCfg({ ...eventCfg, pattern: e.target.value })} />
            </label>
            <label className="field">
              {t('触发冷却时间（秒，1–3600）', 'Cooldown seconds (1–3600)')}
              <input type="number" min={1} max={3600} value={eventCfg.cooldown_sec ?? 3}
                onChange={(e) => setEventCfg({ ...eventCfg, cooldown_sec: Number(e.target.value) || 3 })} />
            </label>
          </div>
          <label className="field">
            {t('额外写入变量名（可选，默认已注入 trigger_file / trigger_filename / trigger_dir）', 'Custom variable name (optional)')}
            <input placeholder="new_file_path" value={eventCfg.var_name ?? ''}
              onChange={(e) => setEventCfg({ ...eventCfg, var_name: e.target.value })} />
          </label>
        </div>
      ) : mode === 'window_watch' ? (
        <div className="stack">
          <div className="two">
            <label className="field">
              {t('窗口标题关键字 / 正则', 'Window title pattern / regex')}
              <input placeholder={t('例如：保存|错误提示', 'e.g. Save|Error')} value={eventCfg.title_pattern ?? ''}
                onChange={(e) => setEventCfg({ ...eventCfg, title_pattern: e.target.value })} />
            </label>
            <label className="field">
              {t('进程名（可选）', 'Process name (optional)')}
              <input placeholder="notepad.exe" value={eventCfg.process_pattern ?? ''}
                onChange={(e) => setEventCfg({ ...eventCfg, process_pattern: e.target.value })} />
            </label>
          </div>
          <div className="two">
            <label className="field">
              {t('触发冷却时间（秒，2–3600）', 'Cooldown seconds (2–3600)')}
              <input type="number" min={2} max={3600} value={eventCfg.cooldown_sec ?? 5}
                onChange={(e) => setEventCfg({ ...eventCfg, cooldown_sec: Number(e.target.value) || 5 })} />
            </label>
            <label className="field">
              {t('额外写入变量名（可选，默认注入 trigger_window_title 等）', 'Custom variable name (optional)')}
              <input placeholder="popup_title" value={eventCfg.var_name ?? ''}
                onChange={(e) => setEventCfg({ ...eventCfg, var_name: e.target.value })} />
            </label>
          </div>
          <label className="tools">
            <input type="checkbox" checked={!!eventCfg.fire_if_present}
              onChange={(e) => setEventCfg({ ...eventCfg, fire_if_present: e.target.checked })} />
            {t('启用时若目标窗口已打开也立即触发一次', 'Fire once on enable if window is already open')}
          </label>
        </div>
      ) : (
        <div className="two">
          <label className="field">
            {t('执行间隔（至少 5 秒）', 'Interval (minimum 5 seconds)')}
            <input type="number" min={unit === 1 ? 5 : 1} required step="1" value={interval || ''}
              onChange={e => setIntervalValue(Number(e.target.value))} />
          </label>
          <label className="field">
            {t('时间单位', 'Unit')}
            <select value={unit} onChange={e => setUnit(Number(e.target.value))}>
              <option value={1}>{t('秒','Seconds')}</option>
              <option value={60}>{t('分钟','Minutes')}</option>
              <option value={3600}>{t('小时','Hours')}</option>
            </select>
          </label>
        </div>
      )}
      {!isEventTrigger(mode) && (
        <label className="field">
          {t('时区（可选，IANA 名称，例如 Asia/Shanghai）', 'Timezone (optional IANA name, e.g. Asia/Shanghai)')}
          <input value={timezone} placeholder="Asia/Shanghai" onChange={(e) => setTimezone(e.target.value)} />
        </label>
      )}
      <div className="two">
        <label className="tools">
          <input type="checkbox" checked={overlap} onChange={(e) => setOverlap(e.target.checked)} />
          {t('流程仍在运行时跳过本次执行', 'Skip if the workflow is already running')}
        </label>
        <label className="field">
          {t('失败自动重试次数（0–5）', 'Automatic retries on failure (0–5)')}
          <input type="number" min={0} max={5} step={1} value={retries}
            onChange={(e) => setRetries(Math.max(0, Math.min(5, Number(e.target.value) || 0)))} />
        </label>
      </div>
      {!isEventTrigger(mode) && (
        <label className="tools">
          <input type="checkbox" checked={catchUp} onChange={(e) => setCatchUp(e.target.checked)} />
          {t('启动时若错过最近一次计划，自动补跑一次（最多 24 小时内）', 'Catch up the latest missed run once after startup (within 24 hours)')}
        </label>
      )}
      <details>
        <summary>{t('运行变量', 'Run variables')} · JSON</summary>
        <textarea className="wide font-mono" rows={5} value={vars} onChange={(e) => setVars(e.target.value)} />
      </details>
      {error && <p role="alert" className="note bad">{error}</p>}
      </div>
      <div className="ops-bottom tools justify-end">
        <button type="button" disabled={busy} onClick={close}>
          {t('取消', 'Cancel')}
        </button>
        <button className="primary" disabled={!id || busy || !ready || !versionReady}>
          {t('保存计划', 'Save schedule')}
        </button>
      </div>
    </form>
    </OpsDialog>
  )
}
