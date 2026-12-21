import { useState } from 'react'
import { ArrowUpRight, Bell, CalendarClock, ChevronRight, Play, Plus, Workflow as FlowIcon } from 'lucide-react'
import { api } from '../../api/client'
import { t } from '../../locale'
import type { DashboardStats, RunRecord, Schedule, Workflow } from '../../types'
import { HomeAssistant } from './HomeAssistant'

const runLabels: Record<string, string> = {
  completed: t('已完成','Completed'), failed: t('失败','Failed'), stopped: t('已停止','Stopped'),
  running: t('运行中','Running'), queued: t('排队中','Queued'), paused: t('已暂停','Paused'),
}

function formatScheduleTag(schedule: Schedule | undefined): string {
  if (!schedule || !schedule.enabled) return ''
  if (schedule.trigger_type === 'cron' && schedule.cron_expr) {
    const c = schedule.cron_expr.trim()
    if (c === '0 9 * * *') return t('每天 09:00', 'Daily 09:00')
    if (c === '0 9 * * 1-5') return t('工作日 09:00', 'Weekdays 09:00')
    return t('定时 · ', 'Cron · ') + c
  }
  if (schedule.trigger_type === 'interval' && schedule.interval_seconds) {
    const sec = schedule.interval_seconds
    if (sec % 3600 === 0) return t(`每 ${sec / 3600} 小时`, `Every ${sec / 3600}h`)
    if (sec % 60 === 0) return t(`每 ${sec / 60} 分钟`, `Every ${sec / 60}m`)
    return t(`每 ${sec} 秒`, `Every ${sec}s`)
  }
  return t('定时运行', 'Scheduled')
}

interface Props {
  onRefresh: () => Promise<void>
  stats: DashboardStats | null
  workflows: Workflow[]
  schedules: Schedule[]
  runs: RunRecord[]
  onOpenWorkflow: (id: string) => void
  onNewWorkflow: () => void
  onQuickRecord: () => Promise<void>
  onNavigate: (tab: string) => void
  onRunStarted: (runId: string) => void
  onNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void
}

export function DashboardView({ onRefresh, stats, workflows, schedules, runs, onOpenWorkflow,
  onNewWorkflow, onQuickRecord, onNavigate, onRunStarted, onNotify }: Props) {
  const [recording, setRecording] = useState(false)
  const [all, setAll] = useState(false)
  async function start() {
    setRecording(true)
    try { await onQuickRecord() } finally { setRecording(false) }
  }
  async function run(w: Workflow) {
    try {
      const result = await api.runWorkflow(w.id, {})
      onRunStarted(result.run_id)
      onNotify(w.name + t(' 已启动，按 F12 停止',' started. Press F12 to stop.'), 'info')
      return true
    } catch (e: any) {
      onNotify(e.message, 'error')
      return false
    }
  }
  return <div className="home-surface">
    <HomeAssistant
      workflows={workflows}
      open={onOpenWorkflow}
      refresh={onRefresh}
      run={run}
      configure={() => onNavigate('ai')}
      onQuickRecord={start}
      recording={recording}
    >
      {!!stats?.pending_approvals && (
        <button type="button" className="home-alert" onClick={() => onNavigate('approvals')}>
          <Bell size={15}/>
          <span>{t(`有 ${stats.pending_approvals} 项操作等待你确认或接管`, `${stats.pending_approvals} item(s) waiting for your review`)}</span>
          <ChevronRight size={15} className="ml-auto"/>
        </button>
      )}
      <section className="recent">
        <div>
          <h2>{t('我的任务','My tasks')}{workflows.length > 0 && <span>{workflows.length}</span>}</h2>
          <div className="recent-head-actions">
            <button type="button" onClick={onNewWorkflow}><Plus size={14}/>{t('新建流程','New workflow')}</button>
            {workflows.length > 0 && (
              <button type="button" onClick={() => onNavigate('editor')}>{t('步骤编辑','Edit steps')}<ArrowUpRight size={14}/></button>
            )}
          </div>
        </div>
        {(all ? workflows : workflows.slice(0, 5)).map(w => {
          const status = runs.find(r => r.workflow_id === w.id)?.status || w.last_run_status
          const scheduleTag = formatScheduleTag(schedules.find(s => s.workflow_id === w.id && s.enabled))
          return <article key={w.id}>
            <button onClick={() => onOpenWorkflow(w.id)} title={t('查看任务「' + w.name + '」', 'Open task “' + w.name + '”')}>
              <FlowIcon/><strong>{w.name}</strong>
              {scheduleTag && <span className="task-schedule-tag"><CalendarClock size={12}/>{scheduleTag}</span>}
            </button>
            <small data-result={status}>{status ? runLabels[status] || status : t('未运行','Not run')}</small>
            <button aria-label={t('运行 ','Run ') + w.name} onClick={() => run(w)}><Play/></button>
          </article>
        })}
        {workflows.length > 5 && (
          <button onClick={() => setAll(!all)}>{all ? t('收起','Show less') : t('全部任务','Show all') + ' (' + workflows.length + ')'}</button>
        )}
        {!workflows.length && <div className="workflow-empty">
          <FlowIcon aria-hidden="true"/>
          <p><strong>{t('还没有已保存的任务','No saved tasks yet')}</strong>
            {t('在上方说一句话让电脑执行一次，跑通后即可一键存为可重复的自动任务，或点「演示录制」亲自操作一遍。',
              'Describe a task above to run it once, then save it as a repeatable automation in one click, or click Record to demonstrate.')}
          </p>
        </div>}
      </section>
    </HomeAssistant>
  </div>
}
