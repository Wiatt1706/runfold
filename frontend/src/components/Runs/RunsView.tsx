import { useEffect, useRef, useState } from 'react'
import { ArrowDownToLine, ArrowUpToLine, Copy, Download, History, ListOrdered, Maximize2, Pause, Play, Square, Trash2, Workflow } from 'lucide-react'
import { api, type RunStepMetric } from '../../api/client'
import { t } from '../../locale'
import { Back, Empty, Operations, OpsDialog, Refresh, SearchBox, downloadText, useConfirmation } from '../Operations'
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

export function RunsView({ runs, queue, activeRuns, selectedRunId, onSelectRun, onRefresh, onNotify, onEdit }: Props) {
  const [detailTab, setDetailTab] = useState<'logs' | 'vars' | 'metrics'>('logs')
  const [stepMetrics, setStepMetrics] = useState<RunStepMetric[]>([])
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
  const [limit, setLimit] = useState(60)
  const [older, setOlder] = useState<RunRecord[]>([])
  const [revision, reload] = useState(0)
  useEffect(() => {
    let alive = true
    if (limit > 60)
      api
        .listRuns(limit)
        .then((data) => {
          if (alive) setOlder(data)
        })
        .catch((e) => {
          if (alive) onNotify(e.message, 'error')
        })
    return () => {
      alive = false
    }
  }, [limit, runs, onNotify])
  const ids = new Set(runs.map((r) => r.id))
  const records = [...runs, ...older.filter((r) => !ids.has(r.id))]
  const shown = records.filter(
    (r) =>
      (state === 'all' || r.status === state) &&
      (!date || r.started_at?.startsWith(date)) &&
      [r.workflow_name, r.id, r.trigger_type, r.error_message, r.version_id, r.version_number && 'v' + r.version_number]
        .join(' ')
        .toLowerCase()
        .includes(search.trim().toLowerCase()),
  )
  const current = shown.find((r) => r.id === selected) || shown[0]
  const id = current?.id
  useEffect(() => {
    setLevel('all')
    setQuery('')
    setShot(false)
    setDetailTab('logs')
    setFollow(true)
  }, [id])
  useEffect(() => {
    let alive = true
    if (!id) {
      setStepMetrics([])
      return
    }
    api.getRunMetrics(id)
      .then((res) => { if (alive) setStepMetrics(res.steps || []) })
      .catch(() => { if (alive) setStepMetrics([]) })
    return () => { alive = false }
  }, [id, revision, detail?.status])
  useEffect(() => {
    let alive = true
    let timer: number
    async function load() {
      if (!id) return
      try {
        const data = await api.getRun(id)
        if (!alive) return
        setDetail(data)
        setLoadError('')
        if (data.status === 'running' || data.status === 'queued') timer = window.setTimeout(load, 1800)
      } catch (e: any) {
        if (alive) setLoadError(e.message)
      }
    }
    setLoadError('')
    void load()
    return () => {
      alive = false
      clearTimeout(timer)
    }
  }, [id, current?.status, revision])
  const run = detail?.id === id ? detail : null
  const logs = (run?.logs || []).filter(
    (l) =>
      (level === 'all' || l.level === level || (level === 'warn' && l.level === 'error')) &&
      [l.message, l.step_name, l.step_id].join(' ').toLowerCase().includes(query.trim().toLowerCase()),
  )
  const live = activeRuns.find(r => r.run_id === id)
  const running = run?.status === 'running' || run?.status === 'queued'
  useEffect(() => {
    const box = logBox.current
    if (box && running && follow && detailTab === 'logs') box.scrollTop = box.scrollHeight
  }, [run, running, follow, detailTab, logs.length, showDetail])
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
  const failed = t('失败','Failed')
  const copyLabel = t('复制','Copy')
  const exportLabel = t('导出','Export')
  const screenshotLabel = t('失败截图','Failure screenshot')
  const content = () =>
    detailTab === 'vars'
      ? JSON.stringify(run?.variables || {}, null, 2)
      : detailTab === 'metrics'
        ? JSON.stringify(stepMetrics, null, 2)
        : logText()
  const canExport = detailTab === 'vars' || (detailTab === 'metrics' ? !!stepMetrics.length : !!logs.length)
  const step = live?.current_step_name || run?.current_step
  const clearFilters = () => { setDate(''); setState('all'); setSearch('') }
  return <Operations title={t('运行记录','Run history')} icon={History} actions={<>
    <small>{t('最近 ','Latest ')}{records.length}</small>
    <button className="danger" aria-pressed={state === 'failed'} onClick={() => {
      setState(state === 'failed' ? 'all' : 'failed')
      show(false)
    }}>{failed} · {records.filter(r => r.status === 'failed').length}</button>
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
    <div className="ops-panel ops-split runs-view" data-detail={showDetail && !!id}>
      <div className="ops-list">
        <div className="stack p-3">
          <SearchBox value={search} change={setSearch} label={t('搜索流程、错误、来源或 ID','Search workflows, errors or IDs')}/>
          <div className="run-filters">
            <select aria-label={t('运行状态','Status')} value={state} onChange={e => setState(e.target.value)}>
              {Object.entries(states).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select>
            <input type="date" aria-label={t('执行日期','Run date')} value={date} onChange={e => setDate(e.target.value)}/>
          </div>
        </div>
        <div className="scroll list-rows">
          {shown.map(r => <button key={r.id} className="ops-row" aria-current={id === r.id}
            onClick={() => { select(r.id); onSelectRun(r.id); show(true) }}>
            <span className="row-text">
              <span className="flex gap-2 items-center justify-between">
                <strong className="truncate mr-auto" title={r.workflow_name}>{r.workflow_name}</strong>
                {!!r.version_number && <span className="badge info" title={r.version_id}>v{r.version_number}</span>}
                {badge(r.status)}
              </span>
              <small>
                {r.started_at}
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
          {!shown.length && <Empty icon={History} title={t('暂无匹配记录','No matching runs')}>
            {(date || search || state !== 'all') && <button onClick={clearFilters}>{t('清除筛选','Clear filters')}</button>}
          </Empty>}
          {records.length >= limit && <button className="w-full" onClick={() => setLimit(n => n + 60)}>{t('加载更多','Load more')}</button>}
        </div>
      </div>
      <div className="ops-detail">
        <Back label={t('返回运行记录','Back to history')} onClick={() => show(false)}/>
        {loadError ? <div role="alert" className="note bad">{loadError}</div> : !run ?
          <Empty icon={History} title={id ? t('载入详情…','Loading details…') : t('请选择记录','Select a run')}/> :
          <>
            <div className="ops-section stack">
              <div className="bar">
                <div className="tools grow"><h3>{run.workflow_name}</h3>
                  {!!run.version_number && <span className="badge info" title={run.version_id}>v{run.version_number}</span>}
                  {badge(run.status)}
                </div>
                <div className="tools">
                  {run.screenshot_path && <button onClick={() => setShot(true)}><Maximize2/>{screenshotLabel}</button>}
                  {run.status === 'running' && <>
                    {!['approval','error','assistance'].includes(live?.paused_reason || '') && <button disabled={busy}
                      onClick={() => act(() => live?.paused ? api.resumeRun(run.id) : api.pauseRun(run.id))}>
                      {live?.paused ? <Play/> : <Pause/>}{live?.paused ? t('继续','Resume') : t('暂停','Pause')}
                    </button>}
                    <button className="danger" disabled={busy} onClick={() => act(() => api.stopRun(run.id))}><Square/>{t('急停','Stop')}</button>
                  </>}
                  <button className="primary" onClick={() => onEdit(run.workflow_id)}><Workflow/>
                    {run.version_id ? t('打开当前草稿','Open current draft') : t('打开流程','Open workflow')}
                  </button>
                  {!running && <button className="icon-btn ghost danger" disabled={busy} title={t('删除','Delete')} aria-label={t('删除','Delete')}
                    onClick={() => ask(t('删除','Delete'), t('永久删除这条记录和日志？','Permanently delete this run and its logs?') + ' ' + run.workflow_name,
                      () => act(async () => {
                        await api.deleteRun(run.id)
                        setOlder(old => old.filter(r => r.id !== run.id))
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
              <small>{[run.trigger_type, run.id].filter(Boolean).join(' · ')}</small>
              {run.error_message && <div className="note bad max-h-24 overflow-auto">{run.error_message}</div>}
            </div>
            <div className="ops-section stack">
              <div className="bar">
                <div className="segments">
                  <button aria-pressed={detailTab === 'logs'} onClick={() => setDetailTab('logs')}>{t('执行日志','Logs')} · {logs.length}</button>
                  <button aria-pressed={detailTab === 'metrics'} onClick={() => setDetailTab('metrics')}>{t('步骤指标','Metrics')} · {stepMetrics.length}</button>
                  <button aria-pressed={detailTab === 'vars'} onClick={() => setDetailTab('vars')}>{t('运行时变量快照','Variable snapshot')}</button>
                </div>
                <div className="tools">
                  {detailTab === 'logs' && running && <button aria-pressed={follow} onClick={() => setFollow(!follow)}>
                    <ArrowDownToLine/>{t('跟随','Follow')}
                  </button>}
                  <button disabled={!canExport} onClick={async () => {
                    try {
                      await navigator.clipboard.writeText(content())
                      onNotify(t('已复制','Copied'),'success')
                    } catch { onNotify(t('复制失败，请下载日志','Clipboard unavailable. Download the log instead.'),'warn') }
                  }}><Copy/>{copyLabel}</button>
                  <button disabled={!canExport} onClick={() => downloadText(content(), 'Runfold-' + run.id + (detailTab === 'vars' ? '.json' : detailTab === 'metrics' ? '-metrics.json' : '.log'))}>
                    <Download/>{exportLabel}
                  </button>
                </div>
              </div>
              {detailTab === 'logs' && <div className="tools">
                <SearchBox value={query} change={setQuery} label={t('搜索日志内容或步骤','Search messages or steps')}/>
                <select value={level} aria-label={t('日志级别','Log level')} onChange={e => setLevel(e.target.value)}>
                  <option value="all">{t('全部','All levels')}</option>
                  <option value="warn">{t('警告和错误','Warnings & errors')}</option>
                  <option value="error">{t('仅错误','Errors only')}</option>
                </select>
              </div>}
            </div>
            <div ref={logBox} key={run.id + detailTab} className="scroll run-log">
              {detailTab === 'vars' ? <pre className="code-block">{content()}</pre> : detailTab === 'metrics' ? (
                stepMetrics.length ? (
                  <div className="p-2 flex flex-col gap-1.5 text-xs">
                    {stepMetrics.map((m, idx) => (
                      <div key={`${m.step_id}-${idx}`} className="flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-slate-50 border border-slate-200/80">
                        <div className="min-w-0 flex items-center gap-2">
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
              ) : logs.length ? logs.map((l,i) =>
                <div className="log-line" key={l.id ?? i}>
                  <small>{l.timestamp?.slice(-8)}</small>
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
