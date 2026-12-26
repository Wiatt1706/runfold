import { lazy, memo, Suspense, useEffect, useMemo, useRef, useState } from 'react'
import { CalendarClock, ChevronDown, ChevronRight, GitFork, Play, Search, Workflow as WorkflowIcon, X } from 'lucide-react'
import { api, req, type SavedPCHost } from '../../api/client'
import { ACTION_MAP } from '../../constants/actions'
import { t } from '../../locale'
import type { Workflow, WorkflowStep, WorkflowVersionRef } from '../../types'
import { buildStepVisualSummary } from '../WorkflowEditor/stepRegistry'
import { PageSkeleton } from './MobileShell'
import type { PageCache } from './pageCache'
import type { Launcher, Task } from './useMobileSync'
import type { DeviceActions } from './useDeviceActions'
import { loadWithRetry } from '../../utils/chunkRecovery'

const WorkflowAssistant = lazy(() => loadWithRetry(() => import('../WorkflowEditor/WorkflowAssistant'))
  .then(module => ({default: module.WorkflowAssistant}))
  .catch(() => ({default: () => <p className="mc-empty" role="status">
    {t('流程助手暂时不可用，请检查网络或重新打开应用','Assistant unavailable. Check your network or reopen the app.')}
  </p>})))

export type Outline = Pick<Workflow, 'id' | 'name' | 'description' | 'mode' | 'steps'> & WorkflowVersionRef
type OpenWorkflow = (id: string, versionId?: string) => void

function trigger(task: Task) {
  if (task.trigger_type === 'file_watch') {
    const cfg = task.event_config || {}
    return t('目录监听 ', 'File watch ') + (cfg.pattern || '*') + ' @ ' + (cfg.directory || '—')
  }
  if (task.trigger_type === 'window_watch') {
    const cfg = task.event_config || {}
    return t('窗口监听 ', 'Window watch ') + ([cfg.title_pattern, cfg.process_pattern].filter(Boolean).join(' · ') || '—')
  }
  if (task.trigger_type === 'once') return t('单次 ', 'Once ') + (task.run_at?.replace('T', ' ') || '—')
  if (task.trigger_type === 'cron') {
    const daily = /^(\d+) (\d+) \* \* (\*|1-5)$/.exec(task.cron_expr || '')
    if (!daily) return 'Cron · ' + task.cron_expr
    return (daily[3] === '*' ? t('每天 ', 'Daily ') : t('工作日 ', 'Weekdays ')) +
      daily[2].padStart(2, '0') + ':' + daily[1].padStart(2, '0')
  }
  const seconds = task.interval_seconds ?? 0
  if (!seconds) return t('固定间隔','Interval')
  if (seconds % 3600 === 0) return t('每 ', 'Every ') + seconds / 3600 + t(' 小时', ' h')
  if (seconds % 60 === 0) return t('每 ', 'Every ') + seconds / 60 + t(' 分钟', ' min')
  return t('每 ', 'Every ') + seconds + t(' 秒', ' s')
}

export function MobileSchedules({tasks, open}: {tasks: Task[]; open: OpenWorkflow}) {
  const ordered = useMemo(() => [...tasks].sort((a,b) => Number(!!b.next_run_at) - Number(!!a.next_run_at) ||
    (a.next_run_at ?? '').localeCompare(b.next_run_at ?? '')), [tasks])
  return <section>
    <div className="mc-heading">
      <h2>{t('定时任务','Schedules')}</h2>
      <span>{t('启用 ', 'Enabled ')}{tasks.filter(row => row.enabled).length} / {tasks.length}</span>
    </div>
    <div className="mc-card mc-list">
      {ordered.map(task => <button key={task.id} className="mc-row mc-task" onClick={() => open(task.workflow_id, task.version_id)}>
        <span className="mc-tile"><CalendarClock/></span>
        <span className="mc-copy">
          <span className="flex items-center gap-2">
            <strong className="flex-1">{task.name}</strong>
            <span className={'mc-label' + (task.enabled && (task.next_run_at || task.trigger_type === 'file_watch' || task.trigger_type === 'window_watch') ? ' is-green' : '')}>
              {!task.enabled ? t('已暂停','Paused')
                : (task.trigger_type === 'file_watch' || task.trigger_type === 'window_watch') ? t('监听中','Watching')
                : task.next_run_at ? t('已启用','Enabled') : t('无下次运行','No next run')}
            </span>
          </span>
          <small>{task.version_number ? 'v' + task.version_number
            : task.version_id ? t('已绑定版本', 'Pinned version') : t('跟随草稿', 'Follow draft')}
            {' · '}{task.workflow_name || t('关联流程已移除', 'Missing workflow')}</small>
          <span className="mc-rule">{trigger(task)}</span>
          {task.next_run_at && <small>{t('下次 ', 'Next ')}{task.next_run_at.replace('T',' ')}</small>}
          {!task.next_run_at && task.last_run_at && <small>{t('上次 ', 'Last ')}{task.last_run_at.replace('T',' ')}</small>}
        </span>
        <ChevronRight className="mc-next"/>
      </button>)}
      {!tasks.length && <div className="mc-empty"><CalendarClock/>{t('这台电脑还没有定时任务','No scheduled tasks on this PC')}</div>}
    </div>
  </section>
}

function RunButton({workflow, actions}: {workflow: Pick<Workflow,'id'|'name'>; actions: DeviceActions}) {
  const key = 'run:' + workflow.id
  const {enabled, sending, submit, toast} = actions
  return <button className="mc-play" disabled={!enabled || sending.has(key)}
    onClick={() => submit(key, async signal => {
      await api.runWorkflow(workflow.id, {}, signal)
      toast(t('已提交 ', 'Submitted ') + workflow.name)
    })}>
    <Play size={14} fill="currentColor"/>{sending.has(key) ? t('提交中…','Sending…') : t('启动','Run')}
  </button>
}

interface ListProps {
  workflows: Launcher[]
  search: string
  onSearch: (value: string) => void
  hostName: string
  open: OpenWorkflow
  actions: DeviceActions
}

export function MobileWorkflows({workflows, hostName, open, actions, search:query, onSearch}: ListProps) {
  const rows = useMemo(() => {
    const term = query.trim().toLowerCase()
    return term ? workflows.filter(w => [w.name, w.description].join(' ').toLowerCase().includes(term)) : workflows
  }, [workflows, query])
  return <section>
    <div className="mc-heading">
      <h2>{t('工作流程','Workflows')} <span>{workflows.length}</span></h2>
    </div>
    {(workflows.length > 5 || query) && <label className="mc-search">
      <Search size={18}/>
      <input placeholder={t('搜索流程名称或描述','Search workflows')} value={query} onChange={event => onSearch(event.target.value)}/>
      {query && <button aria-label={t('清除搜索','Clear search')} onClick={() => onSearch('')}><X size={16}/></button>}
    </label>}
    <div className="mc-card mc-list">
      {rows.map(w => <div key={w.id} className="mc-workflow">
        <button className="mc-row" onClick={() => open(w.id)}>
          <span className="mc-tile"><WorkflowIcon/></span>
          <span className="mc-copy">
            <strong>{w.name}</strong>
            <small>{w.step_count}{t(' 步',' steps')}{w.description && ' · ' + w.description}</small>
          </span>
          <ChevronRight className="mc-next"/>
        </button>
        <RunButton workflow={w} actions={actions}/>
      </div>)}
      {!rows.length && <div className="mc-empty"><WorkflowIcon/>
        {query ? t('没有匹配的流程','No matching workflows') : t('这台电脑还没有工作流程','No workflows on this PC')}
      </div>}
    </div>
    {actions.enabled && <Suspense fallback={<div className="mt-3 h-11"/>}><div className="mt-3">
      <WorkflowAssistant mobile target={hostName} onApply={async plan => {
        await api.createWorkflow({ name: plan.name, steps: plan.steps })
        actions.refresh()
        actions.toast(t('流程已保存，确认后可点启动','Workflow saved. Tap Run when ready.'))
      }}/>
    </div></Suspense>}
  </section>
}

function stepDescription(step: WorkflowStep, fallback: string) {
  const params = step.params || {}
  if (step.type === 'python_script' && params.line_count) return params.line_count + t(' 行 Python',' lines of Python')
  if (step.type !== 'loop') return fallback
  switch (params.loop_mode) {
    case 'data_pool': return t('遍历数据池 ', 'Data pool ') + (params.pool_name ?? '')
    case 'text_lines': return t('逐行处理文本','Process each line')
    case 'for_each': return t('遍历 ', 'For each ') + (params.items || 'items')
    case 'while': return 'while ' + (params.expression || 'True')
    default: return t('重复 ', 'Repeat ') + (params.times ?? 3) + t(' 次',' times')
  }
}

function Steps({steps, masked, depth = 0}: {steps: WorkflowStep[]; masked: boolean; depth?: number}) {
  return <ol className="mc-steps" data-nested={depth > 0 && depth < 5}>
    {steps.map((step, index) => {
      const summary = buildStepVisualSummary(step)
      const label = ACTION_MAP[step.type]?.label ?? step.type
      // Published outlines hide parameters. Defaults such as “Repeat 3 times” would be misleading.
      const detail = masked && !step.params?.line_count ? '' : stepDescription(step, summary.plainText)
      const nested = !!(step.children?.length || step.else_children?.length)
      const info = <>
        <span className="mc-number" style={{color:summary.accent.railHex}}>{index+1}</span>
        <span className="mc-step-copy">
          <strong>{step.name || label}</strong>
          {step.enabled === false && <span className="mc-label">{t('已禁用','Disabled')}</span>}
          <small>{[step.name !== label && label, detail].filter(Boolean).join(' · ')}</small>
          {step.comment && <p>{step.comment}</p>}
        </span>
        {nested && <ChevronDown size={16}/>}
      </>
      return <li key={step.id} data-disabled={step.enabled === false}>
        {nested ? <details open>
          <summary>{info}</summary>
          {!!step.children?.length && <>
            {(step.type === 'condition_if' || !!step.else_children?.length) && <div className="mc-branch"><GitFork size={13}/>{t('条件成立','Then')}</div>}
            <Steps steps={step.children} masked={masked} depth={depth+1}/>
          </>}
          {!!step.else_children?.length && <>
            <div className="mc-branch"><GitFork size={13}/>{t('否则','Else')}</div>
            <Steps steps={step.else_children} masked={masked} depth={depth+1}/>
          </>}
        </details> : <div>{info}</div>}
      </li>
    })}
  </ol>
}

const OutlineSteps = memo(Steps)

export function WorkflowDetail({id, host, cache, actions, version, versionId}: {
  id: string; host: SavedPCHost; cache: PageCache<Outline>; actions?: DeviceActions; version: number; versionId?: string
}) {
  const cacheKey = JSON.stringify([id, versionId || ''])
  const [workflow, setWorkflow] = useState(() => cache.read(cacheKey)?.data)
  const previousVersion = useRef(version)
  const [failed, setFailed] = useState(false)
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    const manual = previousVersion.current !== version || retry > 0
    previousVersion.current = version
    if (!manual && (cache.read(cacheKey)?.age ?? Infinity) < 30_000) return
    const controller = new AbortController()
    const timeout = window.setTimeout(() => controller.abort(), 12000)
    let active = true
    const path = '/api/workflows/' + encodeURIComponent(id)
    const read = (url: string) => req<Outline>(url, {signal:controller.signal, cache:'no-store', redirect:'error'}, host)
    let legacy = false
    setFailed(false)
    read(path + '/mobile-steps' + (versionId ? '?version_id=' + encodeURIComponent(versionId) : '')).catch(error => {
      if (versionId || error.status !== 404 || !active) throw error
      legacy = true
      return read(path)
    }).then(data => {
      if (!active) return
      if (data.id !== id || (data.version_id || '') !== (versionId || '') || !Array.isArray(data.steps)) throw new Error()
      // Older PCs return the complete workflow, including private parameters.
      if (!legacy) cache.put(cacheKey, data)
      setWorkflow(data)
    }).catch(() => {
      if (active) {
        cache.clear()
        setFailed(true)
      }
    }).finally(() => clearTimeout(timeout))
    return () => {
      active = false
      clearTimeout(timeout)
      controller.abort()
    }
  }, [id, host, cache, cacheKey, retry, version, versionId])
  if (failed) return <div className="mc-card mc-empty" role="alert">
    {t('无法读取步骤，请检查电脑连接和流程是否存在','Could not load steps. Check the connection and workflow.')}
    <button className="mc-link" onClick={() => setRetry(retry+1)}>{t('重试','Retry')}</button>
  </div>
  if (!workflow) return <PageSkeleton label={t('正在读取步骤…','Loading steps…')}/>
  return <section>
    <div className="mc-heading mc-detail">
      <h2>{workflow.name}</h2>
      {!!workflow.version_number && <span className="mc-label">v{workflow.version_number}</span>}
      {actions && !versionId && <RunButton workflow={workflow} actions={actions}/>}
    </div>
    {workflow.description && <p className="mc-description">{workflow.description}</p>}
    <div className="mc-card">
      {workflow.steps.length ? <OutlineSteps steps={workflow.steps} masked={!!versionId}/> :
        <div className="mc-empty">{workflow.mode === 'script' ? t('这是脚本流程，没有可展示的步骤','Script workflow without a step list') : t('此流程暂无步骤','No steps yet')}</div>}
    </div>
  </section>
}
