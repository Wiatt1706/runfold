import { useEffect, useRef, useState } from 'react'
import { api, type WorkspaceDraft } from '../../api/client'
import type { AIUsageSummary } from '../../types'
import { useReplyProgress } from '../ui/LiveReply'
import type { VoiceSubmit } from './voiceSession'
import { renameDraft } from './drafts'

const key = 'runfold.runo.chats.v1'
type Model = 'default' | 'fast'
export interface Turn { user: string; assistant: string; runName?: string; usage?: AIUsageSummary }
export interface Chat { id: string; draft: string; model: Model; turns: Turn[] }
interface History { current: string; chats: Chat[] }
type Review = { draft: WorkspaceDraft; error?: string; desktopModel?: Model } | { saved: Awaited<ReturnType<typeof api.saveWorkspaceDraft>> }
const empty = (): Chat => ({
  id: crypto.getRandomValues(new Uint32Array(4)).join('-'), draft: '', model: 'default', turns: [],
})

function read(): History {
  try {
    const data = JSON.parse(localStorage.getItem(key) || 'null') as History | null
    if (data && Array.isArray(data.chats) && data.chats.some(c => c.id === data.current)
      && data.chats.every(c => typeof c.id === 'string' && typeof c.draft === 'string'
        && (c.model === 'default' || c.model === 'fast') && Array.isArray(c.turns)
        && c.turns.every(t => typeof t.user === 'string' && typeof t.assistant === 'string'
          && (t.runName === undefined || typeof t.runName === 'string')))) return data
  } catch { /* A private WebView can deny storage. Keep the session usable. */ }
  const chat = empty()
  return { current: chat.id, chats: [chat] }
}

export function useChats() {
  const [history, set] = useState(read)
  const [storageFailed, setStorageFailed] = useState(false)
  const [pending, setPending] = useState<{ id: string; user: string }>()
  // An old turn restored from storage must never reopen a confirmation.
  const [offer, setOffer] = useState<Turn>()
  const [reviews, setReviews] = useState<Record<string, Review>>({})
  const [saving, setSaving] = useState('')
  const committing = useRef(false)
  const [error, setError] = useState<{ id: string; message: string }>()
  const request = useRef<AbortController>()
  const stream = useReplyProgress()
  const chat = history.chats.find(c => c.id === history.current)!
  const latest = useRef(history)

  // Never serialize history in the input handler or on streaming deltas.
  useEffect(() => {
    latest.current = history
    const timer = setTimeout(save, 240)
    return () => clearTimeout(timer)
  }, [history])
  function save() {
    try {
      localStorage.setItem(key, JSON.stringify(latest.current))
      setStorageFailed(false)
    } catch { setStorageFailed(true) }
  }
  useEffect(() => {
    window.addEventListener('pagehide', save)
    return () => {
      request.current?.abort()
      window.removeEventListener('pagehide', save)
    }
  }, [])

  function update(change: (value: Chat) => Chat) {
    set(h => ({ ...h, chats: h.chats.map(c => c.id === chat.id ? change(c) : c) }))
  }
  function open(id?: string) {
    if (id) set(h => ({ ...h, current: id }))
    else {
      const fresh = empty()
      set(h => ({ chats: [fresh, ...h.chats], current: fresh.id }))
    }
  }
  function remove(id: string) {
    if (pending?.id === id || saving === id) return
    const chats = history.chats.filter(c => c.id !== id)
    if (!chats.length) chats.push(empty())
    set({ chats, current: history.current === id ? chats[0].id : history.current })
    dismiss(id)
  }
  function dismiss(id: string) {
    setReviews(previous => {
      const next = { ...previous }
      delete next[id]
      return next
    })
  }
  const review = reviews[chat.id]
  function rename(key: keyof WorkspaceDraft, name: string) {
    if (committing.current || request.current || !name.trim()) return
    setReviews(previous => {
      const current = previous[chat.id]
      if (!current || !('draft' in current)) return previous
      return { ...previous, [chat.id]: { draft: renameDraft(current.draft, key, name.trim()) } }
    })
  }
  async function commit() {
    if (!review || !('draft' in review) || committing.current || request.current) return
    committing.current = true
    setSaving(chat.id)
    try {
      const saved = await api.saveWorkspaceDraft(review.draft)
      setReviews(previous => ({ ...previous, [chat.id]: { saved } }))
    } catch (e) {
      const error = e instanceof Error && (e as Error & {status?: number}).status
        ? e.message : '没有收到保存结果。请先检查流程和数据池列表，避免重复保存。'
      setReviews(previous => ({ ...previous, [chat.id]: { ...review, error } }))
    } finally {
      committing.current = false
      setSaving('')
    }
  }
  async function send(utterance?: string, session?: AbortSignal) {
    const user = (utterance ?? chat.draft).trim()
    if (!user || request.current || committing.current || session?.aborted) return
    const ctrl = new AbortController()
    const signal = session ? AbortSignal.any([session, ctrl.signal]) : ctrl.signal
    request.current = ctrl
    setPending({ id: chat.id, user })
    setOffer(undefined)
    setError(undefined)
    try {
      const result = await api.architectWorkspace(user, chat.turns, signal, false,
        { home: true, modelRole: chat.model, draftMode: true }, undefined, stream.update)
      if (signal.aborted) return
      // Chinese speech recognition often adds final punctuation to names.
      const runName = session ? result.run_name?.replace(/[。！]+$/, '').trim() : result.run_name
      const assistant = result.reply || (runName ? `请核对「${runName}」的流程和操作范围后再运行。` : '请从流程列表选择。')
      const turn: Turn = { user, assistant, runName, ...(result.usage ? { usage: result.usage } : {}) }
      update(c => ({ ...c, draft: session || c.draft !== chat.draft ? c.draft : '', turns: [...c.turns, turn] }))
      const { workflow, table_draft } = result
      if (workflow || table_draft) {
        const draft = {
          table_draft: table_draft ?? null,
          workflow: workflow ? { name: workflow.name, description: workflow.description, steps: workflow.steps } : null,
        }
        const step = workflow?.steps[0]
        const desktopModel = result.source === 'local' && !table_draft && workflow?.steps.length === 1 &&
          step?.type === 'ai_agent' && step.params.scope === 'desktop' && step.params.goal === workflow.description
          ? chat.model : undefined
        setReviews(previous => ({ ...previous, [chat.id]: { draft, desktopModel } }))
      } else if (runName !== undefined) {
        dismiss(chat.id)
        setOffer(turn)
      }
      return { reply: assistant, review: runName !== undefined || !!workflow || !!table_draft }
    } catch (e) {
      if (!signal.aborted) setError({ id: chat.id, message: e instanceof Error ? e.message : '指令发送失败' })
    } finally {
      request.current = undefined
      stream.clear()
      setPending(undefined)
    }
  }
  const submit: VoiceSubmit = (text, signal) => send(text, signal)

  return {
    chat, chats: history.chats, open, remove, send, submit, storageFailed, save,
    runName: offer && chat.turns[chat.turns.length - 1] === offer ? offer.runName : undefined,
    clearOffer: () => setOffer(undefined),
    draft: (draft: string) => update(c => ({ ...c, draft })),
    model: (model: Model) => update(c => ({ ...c, model })),
    busy: !!pending || !!saving, pendingId: pending?.id, question: pending?.id === chat.id ? pending.user : undefined,
    progress: stream.progress, cancel: () => request.current?.abort(),
    error: error?.id === chat.id ? error.message : undefined,
    review, commit, rename, saving,
    dismiss: () => dismiss(chat.id),
  }
}
