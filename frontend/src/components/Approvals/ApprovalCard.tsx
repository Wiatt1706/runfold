import React, { useState } from 'react'
import * as Dialog from '@radix-ui/react-dialog'
import { Check, ChevronDown, Clock3, Crosshair, Maximize2, Trash2, X } from 'lucide-react'
import { api } from '../../api/client'
import { checkRun } from '../../api/remote'
import { t } from '../../locale'
import type { ActiveRunInfo, ApprovalItem } from '../../types'

export type ApprovalDraft = {
  text?: string
  point?: { file: string; x: number; y: number }
}

export const APPROVAL_KINDS: Record<string, string> = {
  remote_takeover: t('远程接管', 'Takeover'),
  confirm: t('确认请求', 'Confirm'),
  choice: t('选项审批', 'Choice'),
  click_point: t('位置标记', 'Mark point'),
  text_input: t('文本输入', 'Text input'),
}

export const APPROVAL_STATES: Record<string, string> = {
  pending: t('待处理', 'Pending'),
  approved: t('已同意', 'Approved'),
  rejected: t('已拒绝', 'Rejected'),
  cancelled: t('已取消', 'Cancelled'),
  timeout: t('已超时', 'Timed out'),
}

export function AssistanceCard({
  run,
  busy,
  onAct,
}: {
  run: ActiveRunInfo
  busy: boolean
  onAct: (fn: () => Promise<unknown>) => void
}) {
  return (
    <div className="cc-inbox-card cc-inbox-card-warn">
      <div className="min-w-0 flex-1">
        <div className="text-[11px] font-medium text-amber-700">{run.workflow_name} · {run.current_step_name}</div>
        <div className="text-[12.5px] font-semibold text-[#0f172a] mt-0.5">{run.assistance?.message}</div>
      </div>
      <button
        type="button"
        disabled={busy}
        className="cc-inbox-primary-btn shrink-0"
        onClick={() => onAct(() => checkRun(run))}
      >
        {run.assistance?.retry ? t('确认重试', 'Retry') : t('处理复查', 'Verify')}
      </button>
    </div>
  )
}

export function ApprovalCard({
  item: a,
  expanded,
  onToggle,
  draft,
  onDraftChange,
  busy,
  onAct,
  compact = false,
}: {
  item: ApprovalItem
  expanded: boolean
  onToggle: () => void
  draft: ApprovalDraft
  onDraftChange: (next: ApprovalDraft) => void
  busy: boolean
  onAct: (fn: () => Promise<unknown>) => void
  compact?: boolean
}) {
  const [zoomed, setZoomed] = useState(false)
  const isOpen = a.status === 'pending'
  const text = draft.text || ''
  const imgFile = a.screenshot_filename || ''
  const imgUrl = imgFile ? `/media/approvals/${imgFile}` : ''
  const origW = Number(a.image_meta?.orig_width || 0)
  const origH = Number(a.image_meta?.orig_height || 0)
  const point = draft.point && draft.point.file === imgFile ? draft.point : undefined

  const pickPoint = (e: React.MouseEvent<HTMLImageElement>) => {
    if (!isOpen || a.approval_type !== 'click_point' || !imgFile) return
    const rect = e.currentTarget.getBoundingClientRect()
    if (rect.width <= 0 || rect.height <= 0) return
    const nx = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width))
    const ny = Math.max(0, Math.min(1, (e.clientY - rect.top) / rect.height))
    onDraftChange({ ...draft, point: { file: imgFile, x: nx, y: ny } })
  }

  const resolve = (approved: boolean) => {
    const payload = a.approval_type === 'choice'
      ? { choice: text }
      : a.approval_type === 'remote_takeover'
        ? { text: 'remote_takeover_done' }
        : a.approval_type === 'click_point' && point
          ? { click_norm_x: point.x, click_norm_y: point.y }
          : { text }
    onAct(() => api.resolveApproval(a.id, { approved, ...(approved ? payload : {}) }))
  }

  const pointLabel = point && origW > 0 && origH > 0
    ? `(${Math.round(point.x * origW)}, ${Math.round(point.y * origH)})`
    : point
      ? `(${Math.round(point.x * 100)}%, ${Math.round(point.y * 100)}%)`
      : ''

  return (
    <div className="ops-row rounded-2xl border border-slate-200 bg-white p-3.5 shadow-[0_1px_2px_rgba(15,23,42,0.03)]">
      <button
        type="button"
        className="flex items-start justify-between gap-2 text-left w-full"
        onClick={onToggle}
      >
        <div className="min-w-0">
          <div className="flex items-center gap-1.5">
            <span className={`px-1.5 py-0.5 rounded text-[10px] font-medium ${
              isOpen ? 'bg-blue-50 text-[#0071e3]' : a.status === 'approved' ? 'bg-emerald-50 text-emerald-700' : 'bg-slate-100 text-slate-600'
            }`}>
              {isOpen ? (APPROVAL_KINDS[a.approval_type] || a.approval_type) : (APPROVAL_STATES[a.status] || a.status)}
            </span>
            <span className="text-[11px] text-[#64748b] truncate">{a.workflow_name || a.run_id}</span>
          </div>
          <div className="text-[13px] font-semibold text-[#0f172a] mt-1">{a.title}</div>
        </div>
        <div className="flex items-center gap-1.5 text-[10.5px] text-slate-400 shrink-0 mt-0.5">
          <Clock3 size={11} />
          <span>{(a.resolved_at || a.created_at).slice(11, 16)}</span>
          <ChevronDown size={13} className={`transition-transform ${expanded ? 'rotate-180' : ''}`} />
        </div>
      </button>

      {!isOpen && (a.response_text || a.response_data?.choice || a.response_data?.point) && (
        <details className="mt-2 pt-2 border-t border-slate-100 text-[12px] text-slate-600">
          <summary className="cursor-pointer select-none text-[11.5px] font-medium text-slate-500 hover:text-slate-800">
            {t('查看回复', 'View response')}
          </summary>
          <div className="mt-1.5 rounded-lg bg-slate-50 px-2.5 py-1.5 text-slate-800 break-all">
            {a.response_data?.choice || a.response_text || (
              a.response_data?.point
                ? `(${Math.round(Number(a.response_data.point.x || 0))}, ${Math.round(Number(a.response_data.point.y || 0))})`
                : ''
            )}
          </div>
        </details>
      )}

      {(expanded || (!compact && isOpen && a.approval_type === 'text_input')) && (
        <div className="pt-2.5 mt-2.5 border-t border-slate-100 space-y-2.5">
          {a.prompt && <p className="text-[12px] text-[#475569] whitespace-pre-wrap leading-relaxed">{a.prompt}</p>}

          {imgUrl && expanded && (
            <div className="review-image relative inline-block max-w-full rounded-xl overflow-hidden border border-slate-200 bg-slate-50">
              <img
                src={imgUrl}
                alt={a.title}
                onClick={pickPoint}
                className={`block max-h-[300px] w-auto object-contain ${isOpen && a.approval_type === 'click_point' ? 'cursor-crosshair' : ''}`}
              />
              {point && (
                <span
                  aria-hidden="true"
                  className="pointer-events-none absolute size-5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-red-500 bg-red-500/25 shadow"
                  style={{ left: `${point.x * 100}%`, top: `${point.y * 100}%` }}
                />
              )}
              <button
                type="button"
                className="absolute right-2 top-2 inline-flex items-center gap-1 rounded-lg bg-slate-900/75 px-2 py-1 text-[11px] font-medium text-white hover:bg-slate-900"
                onClick={() => setZoomed(true)}
              >
                <Maximize2 size={11} />{t('放大', 'Zoom')}
              </button>
            </div>
          )}

          {isOpen && a.approval_type === 'click_point' && expanded && (
            <div className="flex items-center gap-1.5 text-[11.5px] text-slate-600">
              <Crosshair size={13} className="text-[#0071e3]" />
              <span>{point ? `${t('已标记位置', 'Marked')} ${pointLabel}` : t('点击图片标定目标位置', 'Click on the image to mark a target point')}</span>
            </div>
          )}

          {isOpen && a.approval_type === 'text_input' && (
            <input
              className="w-full h-9 px-3 rounded-xl bg-[#f5f5f7] text-[12px] text-[#0f172a] outline-none focus:bg-white focus:ring-2 focus:ring-[#0071e3]/20"
              placeholder={t('输入回复', 'Enter response')}
              value={text}
              onChange={(e) => onDraftChange({ ...draft, text: e.target.value })}
            />
          )}

          {isOpen && a.approval_type === 'choice' && a.options.length > 0 && expanded && (
            <div className="flex flex-wrap gap-1.5">
              {a.options.map(opt => (
                <button
                  key={opt}
                  type="button"
                  onClick={() => onDraftChange({ ...draft, text: opt })}
                  className={`h-7 px-3 rounded-full text-[11.5px] font-medium border transition-colors ${
                    text === opt ? 'border-[#0071e3] bg-[#0071e3]/10 text-[#0071e3]' : 'border-slate-200 text-slate-600 hover:bg-slate-50'
                  }`}
                >
                  {opt}
                </button>
              ))}
            </div>
          )}

          {expanded && (
            <div className="flex items-center justify-end gap-2">
              {isOpen ? (
                <>
                  <button type="button" disabled={busy} className="cc-inbox-ghost-btn text-red-600" onClick={() => resolve(false)}>
                    {t('拒绝', 'Reject')}
                  </button>
                  <button type="button" disabled={busy} className="cc-inbox-primary-btn" onClick={() => resolve(true)}>
                    <Check size={12} />{t('确认提交', 'Approve')}
                  </button>
                </>
              ) : (
                <button
                  type="button"
                  disabled={busy}
                  className="cc-inbox-quiet-btn text-red-500 hover:text-red-700 inline-flex items-center gap-1"
                  onClick={() => onAct(() => api.deleteApproval(a.id))}
                >
                  <Trash2 size={11} />{t('删除记录', 'Delete')}
                </button>
              )}
            </div>
          )}
        </div>
      )}

      {imgUrl && (
        <Dialog.Root open={zoomed} onOpenChange={setZoomed}>
          <Dialog.Portal>
            <Dialog.Overlay className="fixed inset-0 z-[80] bg-slate-950/65 backdrop-blur-sm" />
            <Dialog.Content aria-describedby={undefined} className="image-dialog fixed inset-4 z-[81] m-auto flex max-w-5xl flex-col overflow-hidden rounded-2xl bg-white shadow-2xl">
              <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3">
                <Dialog.Title className="text-sm font-semibold text-slate-900">{a.title}</Dialog.Title>
                <div className="flex items-center gap-2">
                  <button type="button" className="h-8 rounded-lg border border-slate-200 px-3 text-xs font-medium text-slate-700 hover:bg-slate-50" onClick={() => setZoomed(false)}>
                    {t('返回请求', 'Back')}
                  </button>
                  <Dialog.Close aria-label={t('关闭', 'Close')} className="p-1 text-slate-500 hover:text-slate-900"><X size={16} /></Dialog.Close>
                </div>
              </div>
              <div className="flex-1 overflow-auto bg-slate-100 p-4 flex items-center justify-center">
                <div className="relative inline-block">
                  <img src={imgUrl} alt={a.title} onClick={pickPoint} className={`block max-w-full max-h-[75vh] object-contain ${isOpen && a.approval_type === 'click_point' ? 'cursor-crosshair' : ''}`} />
                  {point && (
                    <span
                      aria-hidden="true"
                      className="pointer-events-none absolute size-6 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-red-500 bg-red-500/25 shadow"
                      style={{ left: `${point.x * 100}%`, top: `${point.y * 100}%` }}
                    />
                  )}
                </div>
              </div>
            </Dialog.Content>
          </Dialog.Portal>
        </Dialog.Root>
      )}
    </div>
  )
}
