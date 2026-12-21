import { useEffect, useRef, useState } from 'react'
import { api } from '../../api/client'
import type { ApprovalItem } from '../../types'

type Result = (approved: boolean, message?: string) => void

/** Only a PC recall or a terminal state may dismiss the task. A closed media
 * channel could also mean that the PC is offline or the review failed. */
export function useTakeover(task: ApprovalItem | undefined, online: boolean, finish: Result) {
  const [checking,setChecking] = useState(false)
  const [error,setError] = useState('')
  const [expanded,setExpanded] = useState(false)
  const [pad,setPad] = useState<'off'|'aim'|'ready'>('off')
  const finished = useRef(false)
  const mounted = useRef(false)
  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false }
  },[])
  const submitting = useRef(false)
  const callback = useRef(finish)
  callback.current = finish

  function accept(result: ApprovalItem) {
    if (!mounted.current || finished.current || !task || result.id !== task.id) return
    if (result.status === 'pending' && !result.image_meta?.local) return
    finished.current = true
    if (result.status === 'pending') {
      callback.current(true,'电脑已接手，流程仍在等待处理')
      return
    }
    const ok = result.status === 'approved'
    const reviewed = task.image_meta?.takeover && task.image_meta.takeover.resume !== 'manual'
    const message = ok ? (reviewed ? '复查通过，已交还电脑' : '已确认，已交还电脑')
      : result.status === 'timeout' ? '等待响应超时' : result.status === 'rejected' ? '已拒绝本次协助' : '本次协助已结束'
    callback.current(ok,message)
  }

  useEffect(() => {
    if (!task || !online) return
    let timer: number
    const ctrl = new AbortController()
    async function refresh() {
      if (ctrl.signal.aborted || finished.current) return
      try {
        const result = await api.getApproval(task!.id,ctrl.signal)
        if (!ctrl.signal.aborted) accept(result)
      } catch { /* Connection recovery owns transient errors. Never replay a write. */ }
      if (!ctrl.signal.aborted && !finished.current) timer = window.setTimeout(refresh,1800)
    }
    void refresh()
    return () => { ctrl.abort(); clearTimeout(timer) }
  },[task?.id,online])

  async function resolve(approved: boolean) {
    if (!task || finished.current || submitting.current) return
    submitting.current = true
    setChecking(true)
    setError('')
    try {
      const result = await api.resolveApproval(task.id, {
        approved, text: approved ? 'remote_takeover_done' : '',
        extra_vars: approved ? {taken_over:true} : {},
      },AbortSignal.timeout(12000))
      if (result.status === 'pending') setError('尚未确认完成，请继续操作')
      else accept(result)
    } catch (e: any) {
      setError(e.status ? e.message : '未收到确认，请核对电脑状态')
    } finally {
      submitting.current = false
      setChecking(false)
    }
  }
  return {checking,error,expanded,setExpanded,pad,setPad,resolve}
}
