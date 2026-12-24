import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { ArrowDownToLine, ArrowUpToLine, Copy, Download, History, ListOrdered, Maximize2, PanelLeftClose, PanelLeftOpen, Pause, Play, RotateCcw, Square, Trash2, Workflow } from 'lucide-react'
import { api, type RunStepMetric } from '../../api/client'
import { t } from '../../locale'
import { Back, Empty, Operations, OpsDialog, Pager, Refresh, SearchBox, downloadText, useConfirmation } from '../Operations'
import type { ActiveRunInfo, ExecutionQueueInfo, RunRecord } from '../../types'

interface Props {
  runs: RunRecord[]
  queue?: ExecutionQueueInfo
  activeRuns: ActiveRunInfo[]
  selectedRunId: string | null
  onSelectRun: (id: string) => void
  onEdit: (id: string) => void
  onRefresh: () => Promise<void>
  onNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void
}

const states: Record<string, string> = {
  all: t('全部状态', 'All statuses'),
  completed: t('成功', 'Succeeded'),
  failed: t('失败', 'Failed'),
  running: t('运行中', 'Running'),
  stopped: t('已停止', 'Stopped'),
  queued: t('排队中', 'Queued'),
}
function badge(status: string) {
  const tone = status === 'completed' ? 'ok' : status === 'failed' ? 'bad' : status === 'running' ? 'info' : ''
  return <span className={'badge ' + tone}>{states[status] || status}</span>
}
function duration(ms: number) {
  if (!ms) return '—'
  return ms < 1000
    ? ms + ' ms'
    : ms < 60000
      ? (ms / 1000).toFixed(1) + ' s'
      : Math.floor(ms / 60000) + ' min ' + Math.floor((ms % 60000) / 1000) + ' s'
}

const pageSize = 60
const logPageSize = 200
type RunPage = Awaited<ReturnType<typeof api.runPage>>

// Reuse the studio snapshot for short histories. A full page needs a lookahead
// row so the last page can disable Next without a separate count query.
function useRunPage(runs: RunRecord[], state: string, day: string, query: string, revision: number) {
  const [page, setPage] = useState(1)
  const [result, setResult] = useState<{ key: string; rows: RunPage; error?: string }>()
  const key = JSON.stringify([state, day, query, page])
  const local = state === 'all' && !day && !query && page === 1 && runs.length < pageSize
  useEffect(() => {
    if (local) return
    const controller = new AbortController()
    const timer = window.setTimeout(async () => {
      try {
        const rows = await api.runPage({
          limit: String(pageSize + 1), offset: String((page - 1) * pageSize),
          status: state === 'all' ? '' : state, day, query,
        }, controller.signal)
        if (controller.signal.aborted) return
        if (!rows.length && page > 1) setPage(page - 1)
        else setResult({ key, rows })
      } catch (error) {
        if (!controller.signal.aborted) setResult({ key, rows: [], error: String(error) })
      }
    }, query ? 180 : 0)
    return () => { clearTimeout(timer); controller.abort() }
  }, [local, runs, state, day, query, page, key, revision])
  const current = local ? { rows: runs, error: '' } : result?.key === key ? result : undefined
  const rows = current?.rows ?? []
  return { page, setPage, key, shown: rows.slice(0, pageSize), more: rows.length > pageSize,
    loading: !current, error: current?.error }
}

export function RunsView({ runs, queue, activeRuns, selectedRunId, onSelectRun, onRefresh, onNotify, onEdit }: Props) {
  const [detailTab, setDetailTab] = useState<'logs' | 'vars' | 'metrics'>('logs')
  const [metrics, setMetrics] = useState<{ id: string; steps: RunStepMetric[]; error?: string }>()
  const [collapsed, fold] = useState(false)
  const [logPage, setLogPage] = useState(1)
  const [follow, setFollow] = useState(true)
  const logBox = useRef<HTMLDivElement>(null)
  const { ask, dialog } = useConfirmation()
  const [selected, select] = useState(selectedRunId)
  const [showDetail, show] = useState(false)
  const [detail, setDetail] = useState<RunRecord | null>(null)
  const [shot, setShot] = useState(false)
  const [state, setState] = useState('all')
  const [search, setSearch] = useState('')
  const [level, setLevel] = useState('all')
  const [query, setQuery] = useState('')
  const [date, setDate] = useState('')
  const [loadError, setLoadError] = useState('')
  const [busy, setBusy] = useState(false)
  const [revision, reload] = useState(0)
  const { page, setPage, key, shown, more, loading, error } = useRunPage(runs, state, date, search.trim(), revision)
  const current = shown.find((r) => r.id === selected) || shown[0]
  const id = current?.id
  useEffect(() => {
    if (id) select(id)
    setLogPage(1)
    setLevel('all')
    setQuery('')
    setShot(false)
    setDetailTab('logs')
    setFollow(true)
  }, [id])
  const run = detail?.id === id ? detail : null
  const metricsStatus = run?.status ?? current?.status
  const stepMetrics = metrics && metrics.id === id ? metrics.steps : []
  useEffect(() => {
    if (!id) return
    const controller = new AbortController()
    api.getRunMetrics(id, controller.signal)
      .then(res => { if (!controller.signal.aborted) setMetrics({ id, steps: res.steps || [] }) })
      .catch(e => { if (!controller.signal.aborted) setMetrics({ id, steps: [], error: String(e) }) })
    return () => controller.abort()
  }, [id, revision, metricsStatus])
  useEffect(() => {
    const controller = new AbortController()
    let timer: number
    async function load() {
      if (!id) return
      try {
        const data = await api.getRun(id, controller.signal)
        if (controller.signal.aborted) return
        setDetail(data)
        setLoadError('')
        if (data.status === 'running' || data.status === 'queued') timer = window.setTimeout(load, 1800)
      } catch (e: any) {
        if (!controller.signal.aborted) setLoadError(e.message)
      }
    }
    setLoadError('')
    void load()
    return () => {
      controller.abort()
      clearTimeout(timer)
    }
  }, [id, current?.status, revision])
  const needle = query.trim().toLowerCase()
  const logs = useMemo(() => (run?.logs || []).filter(
    (l) =>
      (level === 'all' || l.level === level || (level === 'warn' && l.level === 'error')) &&
      (!needle || [l.message, l.step_name, l.step_id].join(' ').toLowerCase().includes(needle)),
  ), [run?.logs, level, needle])
  const live = activeRuns.find(r => r.run_id === id)
  const running = run?.status === 'running' || run?.status === 'queued'
  const logPages = Math.max(1, Math.ceil(logs.length / logPageSize))
  const logIndex = running && follow ? logPages : Math.min(logPage, logPages)
  const visibleLogs = logs.slice((logIndex - 1) * logPageSize, logIndex * logPageSize)
  useLayoutEffect(() => {
    const box = logBox.current
    if (box && running && follow && detailTab === 'logs') {
      setLogPage(logPages)
      box.scrollTop = box.scrollHeight
    }
  }, [run, running, follow, detailTab, logs.length, logPages, showDetail])
  const logText = () =>
    logs.map((l) => [l.timestamp, l.level, l.step_name, l.message].filter(Boolean).join('  ')).join('\n')
  async function act(fn: () => Promise<unknown>) {
    if (busy) return
    setBusy(true)
    try {
      await fn()
      await onRefresh()
      reload((n) => n + 1)
    } catch (e: any) {
      onNotify(e.message, 'error')
    } finally {
      setBusy(false)
    }
  }
  async function exportBundle() {
    if (!run) return
    try {
      const blob = await api.exportRunBundle(run.id)
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = 'Runfold-run-' + run.id + '.json'
      a.click()
      URL.revokeObjectURL(url)
      onNotify(t('已导出完整记录','Full record exported'), 'success')
    } catch (e: any) {
      onNotify(e.message, 'error')
    }
  }
  const copyLabel = t('复制','Copy')
  const exportLabel = t('导出','Export')
  const editLabel = run?.version_id ? t('打开当前草稿','Open current draft') : t('打开流程','Open workflow')
  const followLabel = t('跟随','Follow')
  const screenshotLabel = t('失败截图','Failure screenshot')
  const content = () =>
    detailTab === 'vars'
      ? JSON.stringify(run?.variables || {}, null, 2)
      : detailTab === 'metrics'
        ? JSON.stringify(stepMetrics, null, 2)
        : logText()
  const canExport = detailTab === 'vars' || (detailTab === 'metrics' ? !!stepMetrics.length : !!logs.length)
  const step = live?.current_step_name || run?.current_step
  const clearFilters = () => { setDate(''); setState('all'); setSearch(''); setPage(1) }
  const filtered = !!(date || search || state !== 'all')
  const toggleLabel = collapsed ? t('展开运行列表','Show run list') : t('收起运行列表','Hide run list')
  return <Operations className="ops-workspace run-workspace" title={t('运行记录','Run history')} icon={History} actions={<>
    <button className="danger" aria-pressed={state === 'failed'} onClick={() => {
      setState(state === 'failed' ? 'all' : 'failed')
      setPage(1)
      show(false)
      fold(false)
    }}>{t('仅看失败','Failures only')}</button>
    <Refresh busy={busy} onClick={() => act(async () => {})}/>
  </>}>
    {queue && <details className="queue" open={queue.queued_count > 0}>
      <summary>
        <span className="inline-flex items-center gap-2"><ListOrdered size={15}/>{t('运行队列','Queue')} · {queue.queued_count}</span>
        <small>{t('桌面','Desktop')} · {queue.desktop_busy ? queue.desktop_workflow_name || t('占用','Busy') : t('空闲','Idle')}</small>
        <small>{t('后台','Workers')} · {queue.background_running}/{queue.max_background_workers}</small>
      </summary>
      {!queue.queued_count && <p className="pt-2">{t('暂无排队任务','No queued workflows')}</p>}
      {queue.queued?.map((job, i) => <div className="bar" key={job.run_id}>
        <span>{i + 1}. {job.workflow_name}{!!job.version_number && ' · v' + job.version_number} · {job.wait_sec}s · {job.lane === 'exclusive_desktop' ? t('桌面','Desktop') : t('后台','Background')}</span>
        <div className="tools">
          <button disabled={busy} onClick={() => act(() => api.boostQueuedRun(job.run_id))}>
            <ArrowUpToLine/>{t('优先执行','Prioritize')}
          </button>
          <button disabled={busy} onClick={() => act(() => api.cancelQueuedRun(job.run_id))}>{t('取消排队','Cancel')}</button>
        </div>
      </div>)}
    </details>}
    <div className="ops-panel ops-split runs-view" data-collapsed={collapsed && !!id} data-detail={showDetail && !!id}>
      <div className="ops-list">
        <div className="stack p-3">
          <SearchBox value={search} change={value => { setSearch(value); setPage(1) }} label={t('搜索流程、错误、来源或 ID','Search workflows, errors or IDs')}/>
          <div className="run-filters">
            <select aria-label={t('运行状态','Status')} value={state} onChange={e => { setState(e.target.value); setPage(1) }}>
              {Object.entries(states).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select>
            <input type="date" aria-label={t('执行日期','Run date')} value={date} onChange={e => { setDate(e.target.value); setPage(1) }}/>
          </div>
        </div>
        <div key={key} className="scroll list-rows" aria-busy={loading}>
          {shown.map(r => <button key={r.id} className="ops-row" aria-current={id === r.id}
            onClick={() => { select(r.id); onSelectRun(r.id); show(true) }}>
            <span className="row-text">
              <span className="flex gap-2 items-center justify-between">
                <strong className="truncate mr-auto" title={r.workflow_name}>{r.workflow_name}</strong>
                {!!r.version_number && <span className="badge info" title={r.version_id}>v{r.version_number}</span>}
                {badge(r.status)}
              </span>
              <small>
                <time className="truncate" title={r.started_at}>{r.started_at}</time>
                <span className="ml-auto flex items-center gap-1.5">
                  {typeof r.run_ai_tokens === 'number' && r.run_ai_tokens > 0 && (
                    <span className="px-1.5 py-0.5 rounded bg-indigo-50 text-indigo-700 text-[10px] font-mono">
                      {r.run_ai_tokens.toLocaleString()} tok
                    </span>
                  )}
                  <span>{duration(r.duration_ms)}</span>
                </span>
              </small>
              {r.error_message && <span className="truncate text-xs text-rose-700">{r.error_message}</span>}
            </span>
          </button>)}
          {loading ? <p className="ops-body" role="status">{t('加载中…','Loading…')}</p>
            : error ? <p className="note bad" role="alert">{error}</p>
            : !shown.length && <Empty icon={History} title={t('暂无匹配记录','No matching runs')}/>}
        </div>
        <div className="bar ops-bottom">
          <small>{loading ? '…' : page === 1 && !more ? t('共 ', 'Total ') + shown.length
            : ((page - 1) * pageSize + 1) + ' – ' + ((page - 1) * pageSize + shown.length)}</small>
          {filtered && <button className="ghost" onClick={clearFilters}>{t('清除筛选','Clear filters')}</button>}
          {(page > 1 || more) && <Pager page={page} pages={more ? undefined : page} change={setPage} label={t('运行记录分页','Run pages')}/>}
        </div>
      </div>
      <div className="ops-detail">
        <Back label={t('返回运行记录','Back to history')} onClick={() => show(false)}/>
        {collapsed && (!run || loadError) && <button className="ghost run-fold" onClick={() => fold(false)}><PanelLeftOpen/>{toggleLabel}</button>}
        {loadError ? <div role="alert" className="note bad bar">{loadError}
          <button onClick={() => reload(n => n + 1)}>{t('重试','Retry')}</button>
        </div> : !run ?
          <Empty icon={History} title={loading || id ? t('载入详情…','Loading details…') : t('请选择记录','Select a run')}/> :
          <>
            <div className="ops-section stack run-overview">
              <div className="bar">
                <div className="tools grow run-title">
                  <button className="ghost icon-btn run-fold" title={toggleLabel} aria-label={toggleLabel}
                    onClick={() => fold(!collapsed)}>{collapsed ? <PanelLeftOpen/> : <PanelLeftClose/>}</button>
                  <h3 className="truncate" title={run.workflow_name}>{run.workflow_name}</h3>
                  {!!run.version_number && <span className="badge info" title={run.version_id}>v{run.version_number}</span>}
                  {badge(run.status)}
                </div>
                <div className="tools">
                  {run.screenshot_path && <button className="run-action" aria-label={screenshotLabel} title={screenshotLabel}
                    onClick={() => setShot(true)}><Maximize2/><span>{screenshotLabel}</span></button>}
                  {run.status === 'running' && <>
                    {!['approval','error','assistance'].includes(live?.paused_reason || '') && <button disabled={busy}
                      onClick={() => act(() => live?.paused ? api.resumeRun(run.id) : api.pauseRun(run.id))}>
                      {live?.paused ? <Play/> : <Pause/>}{live?.paused ? t('继续','Resume') : t('暂停','Pause')}
                    </button>}
                    <button className="danger" disabled={busy} onClick={() => act(() => api.stopRun(run.id))}><Square/>{t('急停','Stop')}</button>
                  </>}
                  {!running && <button className="run-action" disabled={busy}
                    title={t('用相同版本和变量重新运行','Run again with the same version and variables')}
                    aria-label={t('重新运行','Rerun')}
                    onClick={() => ask(t('重新运行','Rerun'),
                      t('将使用相同版本与变量重新执行该流程，可能重复此前的操作。确认继续？','This reruns the workflow with the same version and variables and may repeat earlier actions. Continue?'),
                      () => act(async () => {
                        await api.rerun(run.id)
                        onNotify(t('已创建新的运行','New run created'), 'success')
                      }))}><RotateCcw/><span>{t('重新运行','Rerun')}</span></button>}
                  <button className="run-action" title={t('导出完整记录（含日志与步骤指标）','Export full record with logs and metrics')}
                    aria-label={t('导出完整记录','Export full record')} onClick={exportBundle}><Download/><span>{t('记录包','Record')}</span></button>
                  <button className="primary run-action" title={editLabel} aria-label={editLabel} onClick={() => onEdit(run.workflow_id)}>
                    <Workflow/><span>{editLabel}</span>
                  </button>
                  {!running && <button className="icon-btn ghost danger" disabled={busy} title={t('删除','Delete')} aria-label={t('删除','Delete')}
                    onClick={() => ask(t('删除','Delete'), t('永久删除这条记录和日志？','Permanently delete this run and its logs?') + ' ' + run.workflow_name,
                      () => act(async () => {
                        await api.deleteRun(run.id)
                        fold(false)
                        show(false)
                      }))}><Trash2/></button>}
                </div>
              </div>
              <div className="run-meta tools">
                <small>{run.started_at}</small>
                <span>{t('耗时','Duration')} <b>{live ? duration(live.elapsed_sec * 1000) : duration(run.duration_ms)}</b></span>
                <span>{t('步骤','Steps')} <b>{live?.step_index ?? run.completed_steps ?? 0}/{live?.step_total ?? run.total_steps ?? 0}</b></span>
                {typeof run.run_ai_tokens === 'number' && run.run_ai_tokens > 0 && (
                  <span className="text-indigo-700">
                    {t('AI 消耗', 'AI usage')} <b>{run.run_ai_tokens.toLocaleString()} tokens</b>
                  </span>
                )}
                {step && <span className="truncate" title={step}>{step}</span>}
              </div>
              <small className="run-id">{[run.trigger_type, run.id].filter(Boolean).join(' · ')}</small>
              {run.error_message && <div className="note bad max-h-24 overflow-auto">{run.error_message}</div>}
            </div>
            <div className="ops-section stack log-controls">
              <div className="bar">
                <div className="segments">
                  <button aria-pressed={detailTab === 'logs'} onClick={() => setDetailTab('logs')}>{t('执行日志','Logs')} · {logs.length}</button>
                  <button aria-pressed={detailTab === 'metrics'} onClick={() => setDetailTab('metrics')}>{t('步骤指标','Metrics')} · {stepMetrics.length}</button>
                  <button aria-pressed={detailTab === 'vars'} onClick={() => setDetailTab('vars')}>{t('运行时变量快照','Variable snapshot')}</button>
                </div>
                <div className="tools">
                  {detailTab === 'logs' && running && <button className="run-action" title={followLabel} aria-label={followLabel} aria-pressed={follow} onClick={() => setFollow(!follow)}>
                    <ArrowDownToLine/><span>{followLabel}</span>
                  </button>}
                  <button className="run-action" title={copyLabel} aria-label={copyLabel} disabled={!canExport} onClick={async () => {
                    try {
                      await navigator.clipboard.writeText(content())
                      onNotify(t('已复制','Copied'),'success')
                    } catch { onNotify(t('复制失败，请下载日志','Clipboard unavailable. Download the log instead.'),'warn') }
                  }}><Copy/><span>{copyLabel}</span></button>
                  <button className="run-action" title={exportLabel} aria-label={exportLabel} disabled={!canExport} onClick={() => downloadText(content(), 'Runfold-' + run.id + (detailTab === 'vars' ? '.json' : detailTab === 'metrics' ? '-metrics.json' : '.log'))}>
                    <Download/><span>{exportLabel}</span>
                  </button>
                </div>
              </div>
              {detailTab === 'logs' && <div className="tools log-filters">
                <SearchBox value={query} change={value => { setQuery(value); setLogPage(1) }} label={t('搜索日志内容或步骤','Search messages or steps')}/>
                <select value={level} aria-label={t('日志级别','Log level')} onChange={e => { setLevel(e.target.value); setLogPage(1) }}>
                  <option value="all">{t('全部','All levels')}</option>
                  <option value="warn">{t('警告和错误','Warnings & errors')}</option>
                  <option value="error">{t('仅错误','Errors only')}</option>
                </select>
                {logPages > 1 && <Pager page={logIndex} pages={logPages} change={next => { setFollow(false); setLogPage(next) }}
                  label={t('日志分页','Log pages')}/>}
              </div>}
            </div>
            <div ref={logBox} key={run.id + detailTab + logIndex} className="scroll run-log"
              onScroll={event => {
                const box = event.currentTarget
                if (running && follow && detailTab === 'logs' && box.scrollTop + box.clientHeight < box.scrollHeight - 8) setFollow(false)
              }}>
              {detailTab === 'vars' ? <pre className="code-block">{content()}</pre> : detailTab === 'metrics' ? (
                metrics?.id === id && metrics?.error ? <p role="alert" className="note bad">{metrics.error}</p> :
                stepMetrics.length ? (
                  <div className="p-2 flex flex-col gap-1.5 text-xs">
                    {stepMetrics.map((m, idx) => (
                      <div key={`${m.step_id}-${idx}`} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 rounded-lg bg-slate-50 border border-slate-200/80">
                        <div className="min-w-0 flex flex-wrap items-center gap-2">
                          <span className={'badge ' + (m.status === 'failed' ? 'bad' : 'ok')}>{m.status === 'failed' ? t('失败','Fail') : t('成功','OK')}</span>
                          <strong className="truncate text-slate-800">{m.step_name || m.step_id}</strong>
                          <span className="text-[11px] text-slate-400 shrink-0">{m.step_type}</span>
                          {m.cache_hit ? <span className="px-1.5 py-0.5 rounded bg-emerald-100 text-emerald-700 text-[10px] shrink-0">{t('缓存零成本','Cache hit')}</span> : null}
                          {m.ai_tokens > 0 && <span className="px-1.5 py-0.5 rounded bg-indigo-50 text-indigo-700 text-[10px] shrink-0">{m.ai_tokens} tok</span>}
                        </div>
                        <div className="flex items-center gap-3 shrink-0 text-slate-600">
                          {m.retry_count > 0 && <span className="text-amber-700">{t(`重试 ${m.retry_count}`, `Retry ${m.retry_count}`)}</span>}
                          <span className="font-mono">{m.duration_ms}ms</span>
                        </div>
                      </div>
                    ))}
                  </div>
                ) : <Empty icon={ListOrdered} title={t('暂无步骤量化指标','No step metrics recorded')}/>
              ) : visibleLogs.length ? visibleLogs.map((l,i) =>
                <div className="log-line" data-level={l.level} key={l.id ?? i}>
                  <small>{l.timestamp?.match(/\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?/)?.[0] ?? l.timestamp}</small>
                  <span className={'badge ' + (l.level === 'error' ? 'bad' : l.level === 'success' ? 'ok' : l.level === 'warn' ? 'warn' : '')}>
                    {l.level}
                  </span>
                  <div className="whitespace-pre-wrap">{l.step_name && <strong>{l.step_name} · </strong>}{l.message}</div>
                </div>) : <Empty icon={ListOrdered} title={t('暂无匹配日志','No matching logs')}/>}
            </div>
            {shot && run.screenshot_path && <OpsDialog title={screenshotLabel} icon={Maximize2} close={() => setShot(false)} variant="image-dialog">
              <div className="scroll p-4"><img className="mx-auto" src={'/media/screenshots/' + run.screenshot_path} alt={screenshotLabel}/></div>
            </OpsDialog>}
          </>}
      </div>
    </div>
    {dialog}
  </Operations>
}
