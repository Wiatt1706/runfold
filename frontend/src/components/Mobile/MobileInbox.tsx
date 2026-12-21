import { useState } from 'react'
import { FoldGlyph } from '../ui/FoldGlyph'
import { BellRing, CheckCheck, CheckCircle2, MonitorSmartphone, RefreshCw, XCircle } from 'lucide-react'
import { api, resolveMediaUrl } from '../../api/client'
import { checkRun } from '../../api/remote'
import { t } from '../../locale'
import type { ActiveRunInfo, ApprovalItem } from '../../types'
import { ZoomablePickImage } from './ZoomablePickImage'
import { PageSkeleton } from './MobileShell'
import type { DeviceActions } from './useDeviceActions'
import type { DeviceState } from './useMobileSync'

interface Props {
  device: DeviceState
  actions: DeviceActions
  focus?: string
  takeOver: (run: ActiveRunInfo) => void
  takeOverApproval: (item: ApprovalItem) => void
}

function Approval({item, actions, takeOverApproval}: {item: ApprovalItem; actions: DeviceActions; takeOverApproval: (item: ApprovalItem) => void}) {
  const [text, setText] = useState('')
  const [point, setPoint] = useState<{x:number; y:number}>()
  const [shotFile, setShotFile] = useState(item.screenshot_filename || '')
  const [shotTick, setShotTick] = useState(0)
  const key = 'approval:' + item.id
  const takeover = item.approval_type === 'remote_takeover'
  const resume = item.image_meta?.takeover?.resume
  const pick = item.approval_type === 'click_point'
  const enter = item.approval_type === 'text_input'
  const valid = (!pick || point) && (!enter || text.trim())
  const resolve = (approved: boolean, choice = '') => {
    if (approved && !valid) return
    if (approved && takeover && (!resume || resume === 'manual') &&
        !window.confirm(t('已在电脑处理完毕？确认后流程将直接继续。','Finished on the PC? The workflow will resume immediately.'))) return
    void actions.submit(key, async signal => {
      await api.resolveApproval(item.id, {
        approved, text: approved ? (takeover ? 'remote_takeover_done' : text) : '', choice,
        click_norm_x: approved ? point?.x : undefined, click_norm_y: approved ? point?.y : undefined,
      },signal)
      actions.toast(approved ? t('已提交，电脑将继续处理','Sent to the computer') : t('已拒绝并通知电脑','Rejected'))
    })
  }
  const refreshShot = () => {
    void actions.submit('shot:' + item.id, async signal => {
      const updated = await api.refreshApprovalScreenshot(item.id, signal)
      if (updated.screenshot_filename) {
        setShotFile(updated.screenshot_filename)
        setShotTick(n => n + 1)
      }
    })
  }
  const activeShot = shotFile || item.screenshot_filename

  return <fieldset disabled={!actions.enabled || actions.sending.has(key)} className="mc-card mc-approval">
    <div className="mc-source">
      <b>{takeover ? t('远程接管屏幕','Screen takeover') : enter ? t('文字反馈','Text request') : pick ? t('点击截图选取位置','Pick a point') : t('人工审批','Approval')}</b>
      <div className="flex items-center gap-2">
        {activeShot && ['region','full_screen'].includes(item.image_meta?.capture_mode || '') &&
        <button type="button" className="text-xs text-blue-700 inline-flex items-center gap-1"
          disabled={!actions.enabled || actions.sending.has('shot:' + item.id)} onClick={refreshShot} title={t('刷新最新屏幕截图','Refresh screenshot')}>
          <RefreshCw size={12} className={actions.sending.has('shot:' + item.id) ? 'animate-spin' : ''}/>{t('刷新图','Refresh')}
        </button>}
        <time>{item.created_at.slice(11,16)}</time>
      </div>
    </div>
    <h3>{item.title}</h3>
    <small>{[item.workflow_name,item.step_name].filter(Boolean).join(' · ')}</small>
    {item.prompt && <p>{item.prompt}</p>}
    {activeShot && (pick ? (
      <ZoomablePickImage
        src={resolveMediaUrl('/media/approvals/' + activeShot + (shotTick ? '?v=' + shotTick : ''))}
        alt={t('电脑端截图','Computer screenshot')}
        enabled={actions.enabled}
        point={point}
        onPick={setPoint}
      />
    ) : (
      <div className="relative w-fit mx-auto">
        <img src={resolveMediaUrl('/media/approvals/' + activeShot + (shotTick ? '?v=' + shotTick : ''))}
          alt={t('电脑端截图','Computer screenshot')} className="max-h-72 rounded-lg"/>
      </div>
    ))}
    {takeover && item.image_meta?.local ? <p role="status">{t('电脑正在处理，暂时无需操作','Being handled on PC')}</p> : takeover ? (
      <div className="space-y-2">
        <button type="button" className="af-btn-primary w-full" disabled={item.image_meta?.allow_takeover===false} onClick={() => takeOverApproval(item)}>
          <MonitorSmartphone size={16}/>{t('立即接管','Take over now')}
        </button>
        {resume==='auto' && <p className="text-xs text-slate-500">{t('电脑检测通过后自动继续','Resumes automatically once verified')}</p>}
        <div className="flex gap-2">
          {resume!=='auto' && <button type="button" className="af-btn-secondary flex-1 text-xs" onClick={() => resolve(true)}>
            <CheckCircle2 size={14}/>{resume==='verify'?t('已在电脑处理，复查','Done on PC · Verify'):t('已处理，直接继续','Already done · Resume')}
          </button>}
          <button type="button" className="af-btn-danger text-xs" onClick={() => resolve(false)}>
            <XCircle size={14}/>{t('拒绝','Reject')}
          </button>
        </div>
      </div>
    ) : (
      <>
        {enter && <input className="af-input" placeholder={t('输入反馈内容或验证码','Enter a response or code')}
          value={text} onChange={e => setText(e.target.value)}
          onKeyDown={e => { if (e.key === 'Enter' && !e.nativeEvent.isComposing) resolve(true) }}/>}
        {item.approval_type === 'choice' && item.options?.length ? <div className="grid grid-cols-2 gap-2">
          {item.options.map(opt => <button key={opt} className="af-btn-primary" onClick={() => resolve(true, opt)}>{opt}</button>)}
        </div> : <div className="flex gap-2">
          <button className="af-btn-danger" onClick={() => resolve(false)}><XCircle size={16}/>{t('拒绝','Reject')}</button>
          <button className="af-btn-primary flex-1" disabled={!valid} onClick={() => resolve(true)}>
            <span className="w-4" aria-hidden="true"><FoldGlyph/></span>{pick ? t('提交点击位置','Send location') : t('提交并继续','Approve and resume')}
          </button>
        </div>}
        {item.run_id && item.run_id !== 'demo_run' && item.image_meta?.allow_takeover!==false && (
          <button type="button" className="af-btn-ghost w-full text-xs text-blue-700" onClick={() => takeOverApproval(item)}>
            <MonitorSmartphone size={14}/>{t('需要滑块或复杂操作？接管当前屏幕','Need to drag/verify? Take over screen')}
          </button>
        )}
      </>
    )}
  </fieldset>
}

export function MobileInbox({device, actions, focus, takeOver, takeOverApproval}: Props) {
  const {enabled, sending, submit} = actions
  const assists = (device.stats?.active_runs ?? []).filter(run => run.assistance)
  const history = device.approvals?.filter(a => a.status !== 'pending').slice(0,15) ?? []
  const requests = [
    ...assists.map(run => ({
      key:'assist:' + run.run_id,
      content:<div className="rf-request">
        <div className="rf-request-tag"><BellRing size={15}/>{run.assistance?.manual ? t('主动接管','Takeover') : t('流程协助','Workflow assistance')}</div>
        <h3>{run.workflow_name}</h3>
        <p>{[run.current_step_name, run.assistance?.message].filter(Boolean).join(' · ')}</p>
        <div className="flex flex-wrap gap-2">
          <button className="af-btn-primary text-xs" disabled={!enabled} onClick={() => takeOver(run)}>{t('远程接管','Take over')}</button>
          <button className="af-btn-secondary text-xs" disabled={!enabled || sending.has('check:'+run.run_id)}
            onClick={() => submit('check:'+run.run_id,async signal => { await checkRun(run,signal) })}>
            {run.assistance?.retry ? t('确认重试','Retry') : t('处理后复查','Recheck')}</button>
          <button className="af-btn-ghost text-xs text-red-700" disabled={!enabled || sending.has('stop:'+run.run_id)}
            onClick={() => submit('stop:'+run.run_id,async signal => { await api.stopRun(run.run_id,signal) })}>{t('停止任务','Stop task')}</button>
        </div>
      </div>,
    })),
    ...(device.approvals ?? []).filter(a => a.status === 'pending').map(item => ({
      key:'approval:' + item.id, content:<Approval item={item} actions={actions} takeOverApproval={takeOverApproval}/>,
    })),
  ]
  // A notification opens its own request first, including when IDs repeat on other PCs.
  requests.sort((a,b) => Number(b.key === focus) - Number(a.key === focus))
  return <section>
    <div className="mc-heading"><h2>{t('待我协助','Inbox')}</h2></div>
    <div className="space-y-3">
      {requests.map(item => <div key={item.key}>{item.content}</div>)}
      {!requests.length && (device.approvals ? <div className="mc-card mc-empty"><CheckCheck/>
        {t('暂无待办','All caught up')}
      </div> : <PageSkeleton/>)}
    </div>
    {!!history.length && <>
      <div className="mc-heading"><h2>{t('最近已处理','Recent decisions')}</h2></div>
      <div className="mc-card mc-list">
        {history.map(item => <div className="mc-row" key={item.id}>
          <div className="mc-copy"><strong>{item.title}</strong><small>{item.response_text==='remote_takeover_done'?t('已处理','Done'):item.response_text || item.status}</small></div>
          <time>{item.resolved_at?.slice(11,16)}</time>
        </div>)}
      </div>
    </>}
  </section>
}
