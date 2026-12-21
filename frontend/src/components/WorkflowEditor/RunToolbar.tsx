import { checkRun, routeTakeover } from '../../api/remote'
import { useEffect, useState } from 'react'
import {
  AlertCircle, CheckCircle2, CircleDot, Clock3, Crosshair, Hourglass, LocateFixed, Pause,
  Play, RotateCcw, Search, SkipForward, Square, StepForward, Terminal, Variable, X,
} from 'lucide-react'
import { api } from '../../api/client'
import { cn } from '../../lib/utils'
import { t as tr } from '../../locale'
import type { ActiveRunInfo } from '../../types'
import { Button } from '../ui/button'

type Props = {
  run: ActiveRunInfo
  follow: boolean
  setFollow: (enabled: boolean) => void
  openApprovals: () => void
  onOpenLogs?: () => void
  logsCount?: number
  dirty: boolean
  save: () => Promise<unknown>
  locate: (stepId: string) => void
  notify: (msg: string, level: 'error' | 'success') => void
}

function RunClock({ elapsed }: { elapsed: number }) {
  const [seconds, setSeconds] = useState(Math.floor(elapsed))
  useEffect(() => {
    const start = performance.now() - elapsed * 1000
    const update = () => setSeconds(Math.floor((performance.now() - start) / 1000))
    update()
    const timer = window.setInterval(update, 250)
    return () => window.clearInterval(timer)
  }, [elapsed])
  return <span className="inline-flex shrink-0 items-center gap-1 font-mono text-xs tabular-nums text-slate-600"
    title={tr('本次运行耗时', 'Elapsed time')}>
    <Clock3 size={13} />
    {[Math.floor(seconds / 60), seconds % 60].map(n => String(n).padStart(2, '0')).join(':')}
  </span>
}

function Variables({ values, close }: { values: Record<string, unknown>, close: () => void }) {
  const [filter, setFilter] = useState('')
  const entries = Object.entries(values).filter(([key]) => key.toLowerCase().includes(filter.trim().toLowerCase()))
  return <div className="mt-2 rounded-xl border border-white bg-white/70 p-2 shadow-sm"
    onKeyDown={event => {
      if (event.key === 'Escape') {
        event.stopPropagation()
        close()
      }
    }}>
    <div className="flex items-center gap-2 px-1 text-xs text-slate-500">
      <Search size={14} />
      <input className="min-w-0 flex-1 bg-transparent py-1 text-slate-800 outline-none"
        aria-label={tr('筛选变量名', 'Filter variable names')} placeholder={tr('筛选变量名', 'Filter variable names')}
        value={filter} onChange={e => setFilter(e.target.value)} />
      <Button size="iconSm" variant="ghost" onClick={close} aria-label={tr('关闭变量', 'Close variables')}><X size={14} /></Button>
    </div>
    <dl className="max-h-36 select-text overflow-auto overscroll-contain break-all font-mono text-xs">
      {entries.map(([key, value]) => <div key={key} className="grid grid-cols-[minmax(5rem,26%)_1fr] gap-3 border-t border-slate-200/70 px-1 py-1.5">
        <dt className="font-semibold text-blue-700">{key}</dt>
        <dd className="whitespace-pre-wrap text-slate-700">{typeof value === 'string' ? value || '""' : JSON.stringify(value, null, 2)}</dd>
      </div>)}
    </dl>
    {!entries.length && <p className="p-2 text-center text-xs text-slate-500">{filter ? tr('没有匹配的变量', 'No matching variables') : tr('当前没有变量', 'No variables yet')}</p>}
  </div>
}

export function RunToolbar({ run, follow, setFollow, openApprovals, onOpenLogs, logsCount, dirty, save, locate, notify }: Props) {
  const variables = run.variables ?? {}
  const [showVars, setShowVars] = useState(false)
  const [busy, setBusy] = useState(false)
  const [stopping, setStopping] = useState(false)
  const reason = run.paused_reason
  const error = reason === 'error'
  const assist = run.assistance
  const phone = reason === 'approval' && run.phone_task
  const approval = reason === 'approval' || !!assist
  const canSkip = error || reason === 'breakpoint' || reason === 'step_over'
  const status = phone ? phone.local ? tr('电脑处理中','On PC') : phone.connected ? tr('手机正在操作','On phone') : tr('等待手机处理','Waiting for phone')
    : assist ? tr('等待协助','Assistance') : error ? tr('执行出错', 'Failed') : approval ? tr('等待审批', 'Approval pending')
    : reason === 'human_intervention' ? tr('人工介入', 'Manual input')
    : reason === 'breakpoint' ? tr('断点暂停', 'Breakpoint')
    : reason === 'step_over' ? tr('单步暂停', 'Stepping')
    : run.paused ? tr('已暂停', 'Paused') : run.waiting ? tr('等待就绪', 'Waiting') : tr('运行中', 'Running')
  const name = run.current_step_name || tr('准备执行', 'Starting')
  const progress = run.step_total ? Math.min(100, (run.step_index || 0) * 100 / run.step_total) : 0
  const tone = error ? 'error' : run.paused || approval ? 'paused' : run.waiting ? 'waiting' : 'running'
  const StatusIcon = error ? AlertCircle : approval ? CheckCircle2 : run.paused ? Pause : run.waiting ? Hourglass : Play
  const description = [
    run.step_total && tr('步骤 ', 'Step ') + (run.step_index ?? 0) + '/' + run.step_total,
    run.step_context, run.waiting && !run.paused && run.step_hint,
  ].filter(Boolean).join('  ·  ')
  const blocked = busy || stopping

  async function send(action: (id: string) => Promise<{ ok: boolean }>) {
    const stop = action === api.stopRun
    if (stopping || (busy && !stop)) return
    const setPending = stop ? setStopping : setBusy
    setPending(true)
    try {
      if (action === api.retryStepRun && dirty && !(await save())) return
      const response = await action(run.run_id)
      if (!response.ok) throw new Error(tr('运行状态已变化，请检查当前步骤', 'Run state changed. Check the current step.'))
      if (action === api.takeoverRecordRun) notify(tr('已接管续录，按 Esc 完成', 'Recording. Press Esc to finish.'), 'success')
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), 'error')
    } finally {
      setPending(false)
    }
  }

  return <section aria-label={tr('运行工具栏', 'Run controls')} data-tone={tone} className="run-strip">
    <div className="run-glass">
      <div className="run-line">
        <button type="button" disabled={!run.current_step_id} onClick={() => run.current_step_id && locate(run.current_step_id)}
          title={tr('定位当前步骤', 'Locate step') + ' · ' + name + '\n' + description}
          className="flex min-w-0 items-center gap-2 rounded-lg text-left enabled:hover:bg-white/60">
          <span className="run-status" role="status"><StatusIcon size={12} strokeWidth={2.4} />{status}</span>
          <span className="flex min-w-0 items-center gap-1.5 truncate">
            <span className="flex items-center gap-1 text-[12.5px] font-semibold text-slate-900 min-w-0">
              <bdi className="truncate">{name}</bdi><Crosshair className="size-3 shrink-0 text-slate-400" />
            </span>
            {description && <span className="hidden sm:inline truncate text-[11px] tabular-nums text-slate-500" title={description}>· {description}</span>}
          </span>
        </button>
        <RunClock elapsed={run.elapsed_sec || 0} />
        <div className="run-controls">
          <Button size="xs" variant="ghost" aria-pressed={follow} onClick={() => setFollow(!follow)}
            title={tr('自动滚动到正在执行的步骤', 'Scroll to the running step')}
            className={cn('px-2', follow && 'bg-blue-100/70 text-blue-700 hover:bg-blue-100')}>
            <LocateFixed size={14} />{tr('跟随', 'Follow')}
          </Button>
          <Button size="xs" variant="ghost" aria-expanded={showVars} onClick={() => setShowVars(!showVars)}
            className={cn('px-1.5', showVars && 'bg-blue-100/70 text-blue-700')}>
            <Variable size={14} />{tr('变量', 'Variables')} {Object.keys(variables).length}
          </Button>
          {onOpenLogs && (
            <Button size="xs" variant="ghost" onClick={onOpenLogs} className="px-1.5" title={tr('查看实时日志', 'Toggle live logs')}>
              <Terminal size={13} />{logsCount ? logsCount : ''}
            </Button>
          )}
          <span className="mx-1 h-4 border-l border-slate-300/80" />
          {assist && <Button size="xs" variant="brand" disabled={blocked} onClick={()=>send(()=>checkRun(run))}>
            {assist.retry?'确认重试':'处理后复查'}</Button>}
          {phone && <Button size="xs" variant="outline" disabled={blocked}
            onClick={()=>send(id=>routeTakeover(id,phone.id,!phone.local))}>
            {phone.local?tr('交回手机','Return to phone'):tr('我在电脑处理','Handle on PC')}
          </Button>}
          {phone && phone.local && phone.resume!=='auto' && <Button size="xs" variant="brand" disabled={blocked}
            onClick={()=>send(async ()=>{
              const result = await api.resolveApproval(phone.id,{approved:true,text:'remote_takeover_done'})
              return {ok:result.status==='approved'}
            })}>{phone.resume==='verify'?tr('处理后复查','Verify'):tr('已处理，继续','Done, resume')}</Button>}
          {approval && !assist && !phone && <Button size="xs" variant="brand" onClick={async () => {
            if (!dirty || await save()) openApprovals()
          }}>{tr('查看审批', 'Review')}</Button>}
          {!approval && (error
            ? <Button size="xs" variant="brand" disabled={blocked} onClick={() => send(api.retryStepRun)}>
                <RotateCcw size={13} />{dirty ? tr('保存并重试', 'Save and retry') : tr('重试', 'Retry')}
              </Button>
            : run.paused
              ? <Button size="xs" variant="brand" disabled={blocked} onClick={() => send(api.resumeRun)}><Play size={13} />{tr('继续', 'Resume')}</Button>
              : <Button size="xs" variant="tonalBlue" disabled={blocked} onClick={() => send(api.pauseRun)}><Pause size={13} />{tr('暂停', 'Pause')}</Button>)}
          {run.paused && !error && !approval && <Button size="xs" variant="outline" disabled={blocked}
            onClick={() => send(api.stepOverRun)}><StepForward size={13} />{tr('单步', 'Step')}</Button>}
          {canSkip && <Button size="xs" variant="outline" disabled={blocked}
            onClick={() => send(api.skipStepRun)}><SkipForward size={13} />{tr('跳过本步', 'Skip step')}</Button>}
          {run.paused && !approval && <Button size="xs" variant="outline" disabled={blocked}
            onClick={() => send(api.takeoverRecordRun)}><CircleDot size={13} />{tr('接管续录', 'Take over')}</Button>}
          <Button size="xs" variant="destructive" disabled={stopping} onClick={() => send(api.stopRun)}>
            <Square size={12} className="fill-current" />{stopping ? tr('停止中', 'Stopping') : tr('停止', 'Stop')}
          </Button>
        </div>
      </div>
      {assist && <div className="run-message" role="status">{assist.message} · 可在移动工作台接管</div>}
      {(error || reason === 'human_intervention') && run.last_error &&
        <div className="run-message" role={error ? 'alert' : 'status'}>{run.last_error}</div>}
      {showVars && <Variables values={variables} close={() => setShowVars(false)} />}
      <div className="run-track" role="progressbar" aria-label={tr('顶层步骤位置', 'Top-level step')}
        aria-valuenow={run.step_index} aria-valuemax={run.step_total || 1}>
        <div style={{ width: progress + '%' }} />
      </div>
    </div>
  </section>
}
