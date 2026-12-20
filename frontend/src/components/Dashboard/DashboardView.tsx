import { useState } from 'react'
import { ArrowUpRight, ChevronRight, Bell, CircleDot, CalendarClock, Workflow as FlowIcon, Plus, Play } from 'lucide-react'
import { api } from '../../api/client'
import { t } from '../../locale'
import type { DashboardStats, RunRecord, Workflow } from '../../types'
import { HomeAssistant } from './HomeAssistant'

const runLabels: Record<string, string> = {
  completed: t('已完成','Completed'), failed: t('失败','Failed'), stopped: t('已停止','Stopped'),
  running: t('运行中','Running'), queued: t('排队中','Queued'), paused: t('已暂停','Paused'),
}

interface Props {
  onRefresh: () => Promise<void>
  stats: DashboardStats | null
  workflows: Workflow[]
  runs: RunRecord[]
  onOpenWorkflow: (id: string) => void
  onNewWorkflow: () => void
  onQuickRecord: () => Promise<void>
  onNavigate: (tab: string) => void
  onRunStarted: (runId: string) => void
  onNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void
}

export function DashboardView({ onRefresh, stats, workflows, runs, onOpenWorkflow,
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
    <HomeAssistant workflows={workflows} open={onOpenWorkflow} refresh={onRefresh} run={run}
      configure={() => onNavigate('ai')}>
      <div className="home-actions">
        <button onClick={start} disabled={recording}>
          <CircleDot/><span>{t('开始录制','Start recording')}<small aria-hidden="true">{t('将操作录成流程','Capture your actions')}</small></span><ChevronRight/>
        </button>
        <button onClick={onNewWorkflow}>
          <Plus/><span>{t('新建流程','New workflow')}<small aria-hidden="true">{t('从空白或模板开始','Start fresh or use a template')}</small></span><ChevronRight/>
        </button>
        <button onClick={() => onNavigate('scheduler')}>
          <CalendarClock/><span>{t('定时任务','Schedules')}<small aria-hidden="true">{t('安排流程自动运行','Schedule a workflow')}</small></span><ChevronRight/>
        </button>
        {!!stats?.pending_approvals && <button onClick={() => onNavigate('approvals')}><Bell/>{t('待审批','Approvals')} · {stats.pending_approvals}<ChevronRight aria-hidden="true"/></button>}
      </div>
      <section className="recent">
        <div><h2>{t('我的流程','My workflows')}{workflows.length > 0 && <span>{workflows.length}</span>}</h2>
          <button onClick={() => onNavigate('editor')}>{t('打开编辑器','Open editor')}<ArrowUpRight/></button>
        </div>
        {(all ? workflows : workflows.slice(0, 4)).map(w => {
          const status = runs.find(r => r.workflow_id === w.id)?.status || w.last_run_status
          return <article key={w.id}>
            <button onClick={() => onOpenWorkflow(w.id)} title={t('打开流程「' + w.name + '」', 'Open workflow “' + w.name + '”')}><FlowIcon/><strong>{w.name}</strong></button>
            <small data-result={status}>{status ? runLabels[status] || status : t('未运行','Not run')}</small>
            <button aria-label={t('运行 ','Run ') + w.name} onClick={() => run(w)}><Play/></button>
          </article>
        })}
        {workflows.length > 4 && <button onClick={() => setAll(!all)}>{all ? t('收起','Show less') : t('全部流程','Show all') + ' (' + workflows.length + ')'}</button>}
        {!workflows.length && <div className="workflow-empty">
          <FlowIcon aria-hidden="true"/>
          <p><strong>{t('还没有流程','No workflows yet')}</strong>
            {t('描述任务、录制操作或新建流程，保存后就能在这里运行。','Describe a task, record your actions or create a workflow. Run it here once saved.')}
          </p>
        </div>}
      </section>
    </HomeAssistant>
  </div>
}
