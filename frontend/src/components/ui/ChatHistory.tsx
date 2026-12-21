import { useState } from 'react'
import { Check, History, MessageSquare, Pencil, Search, Trash2, X } from 'lucide-react'
import { t } from '../../locale'
import type { AIUsageSummary } from '../../types'
import { Popover, PopoverContent, PopoverTrigger } from './popover'
import './chat-history.css'

export type Turn = { user: string; assistant: string; usage?: AIUsageSummary }
type Chat = { id: string; title: string; updated: number; turns: Turn[] }
const fresh = (): Chat => ({
  id: crypto.getRandomValues(new Uint32Array(4)).join('-'), title: '', updated: 0, turns: [],
})

function readHistory(prefix: string) {
  const items: Chat[] = []
  try {
    for (const key of Object.keys(localStorage)) {
      if (!key.startsWith(prefix)) continue
      try {
        const chat: Chat = JSON.parse(localStorage.getItem(key) || 'null')
        if (typeof chat?.id === 'string' && prefix + chat.id === key && typeof chat.title === 'string'
          && Number.isFinite(chat.updated) && Array.isArray(chat.turns) && chat.turns.length
          && chat.turns.every(v => typeof v?.user === 'string' && typeof v.assistant === 'string')) {
          const { id, updated, title } = chat
          items.push({
            id, updated, title,
            turns: chat.turns.map(({ user, assistant, usage }) => (
              usage && typeof usage.total_tokens === 'number' ? { user, assistant, usage } : { user, assistant }
            )),
          })
        }
      } catch { /* A damaged entry should not hide other conversations. */ }
    }
  } catch { return { items, failed: true } }
  return { items: items.sort((a, b) => b.updated - a.updated), failed: false }
}

// The owner is keyed by workspace/workflow. Never restore executable plans or confirmations.
export function useChatHistory(scope?: string) {
  const prefix = scope && 'runfold.chat.v1.' + encodeURIComponent(scope) + ':'
  const [history, setHistory] = useState(() => prefix ? readHistory(prefix) : { items: [] as Chat[], failed: false })
  const [current, setCurrent] = useState(fresh)

  function save(chat: Chat) {
    let failed = false
    if (!prefix) { setCurrent(chat); return }
    try { localStorage.setItem(prefix + chat.id, JSON.stringify(chat)) }
    catch { failed = true }
    setHistory(old => ({
      items: [chat, ...old.items.filter(c => c.id !== chat.id)].sort((a, b) => b.updated - a.updated),
      failed: old.failed || failed,
    }))
    if (chat.id === current.id) setCurrent(chat)
  }
  function append(user: string, assistant: string, usage?: AIUsageSummary) {
    const turn: Turn = usage ? { user, assistant, usage } : { user, assistant }
    save({
      ...current, updated: Date.now(), title: current.title || user.replace(/\s+/g, ' ').slice(0, 64),
      turns: [...current.turns, turn],
    })
  }
  function remove(id: string) {
    try { if (prefix) localStorage.removeItem(prefix + id) }
    catch { setHistory(old => ({ ...old, failed: true })); return false }
    setHistory(old => ({ ...old, items: old.items.filter(chat => chat.id !== id) }))
    if (id === current.id) setCurrent(fresh())
    return true
  }
  return { ...history, current, append, remove, select: (chat?: Chat) => setCurrent(chat || fresh()),
    rename: (chat: Chat, title: string) => save({ ...chat, title }) }
}

type HistoryState = ReturnType<typeof useChatHistory>

export function ChatHistory({ history, disabled, onSwitch, compact }: {
  history: HistoryState; disabled: boolean; onSwitch: (turns: Turn[]) => void; compact?: boolean
}) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [editing, setEditing] = useState('')
  const [title, setTitle] = useState('')
  const [deleting, setDeleting] = useState('')
  const label = t('历史对话', 'Chat history')
  const search = query.trim().toLowerCase()
  const items = !open ? [] : history.items.filter(chat => !search || chat.title.toLowerCase().includes(search)
    || chat.turns.some(turn => turn.user.toLowerCase().includes(search) || turn.assistant.toLowerCase().includes(search)))

  function show(value: boolean) {
    setOpen(value)
    setEditing('')
    setDeleting('')
    setQuery('')
  }
  return <Popover open={open} onOpenChange={show}>
    <PopoverTrigger asChild>
      <button type="button" className="rf-history-trigger" disabled={disabled} aria-label={label} title={label}>
        <History size={16}/>{!compact && <span>{label}</span>}
      </button>
    </PopoverTrigger>
    <PopoverContent className="rf-history" aria-label={label} align={compact ? 'end' : 'start'}>
      <header><strong>{label}</strong>
        <button aria-label={t('关闭历史对话', 'Close history')} onClick={() => show(false)}><X/></button>
      </header>
      <label><Search/><input type="search" placeholder={t('搜索标题或对话内容', 'Search titles or messages')}
        value={query} onChange={e => { setQuery(e.target.value); setEditing(''); setDeleting('') }}/></label>
      <div className="rf-history-list">
        {!items.length && <p>{search ? t('没有匹配的对话', 'No matches') : t('完成第一轮对话后，记录会显示在这里。', 'Your conversations will appear here after the first reply.')}</p>}
        {items.map(chat => <div key={chat.id} aria-current={chat.id === history.current.id}>
          {editing === chat.id ? <form onSubmit={e => {
            e.preventDefault()
            if (title.trim()) { history.rename(chat, title.trim()); setEditing('') }
          }}>
            <input autoFocus maxLength={64} aria-label={t('对话标题','Chat title')} value={title} onChange={e => setTitle(e.target.value)}/>
            <button disabled={!title.trim()} aria-label={t('保存标题','Save title')}><Check/></button>
            <button type="button" aria-label={t('取消','Cancel')} onClick={() => setEditing('')}><X/></button>
          </form> : deleting === chat.id ? <>
            <span className="truncate">{chat.title}</span>
            <button className="danger" onClick={() => {
              if (history.remove(chat.id)) {
                if (chat.id === history.current.id) { onSwitch([]); show(false) }
                setDeleting('')
              }
            }}>{t('确认删除','Delete chat')}</button>
            <button onClick={() => setDeleting('')}>{t('取消','Cancel')}</button>
          </> : <>
            <button className="rf-open-chat" title={chat.title} onClick={() => {
              if (chat.id !== history.current.id) { history.select(chat); onSwitch(chat.turns) }
              show(false)
            }}>
              <MessageSquare/><span>{chat.title}<small>{new Date(chat.updated).toLocaleString(document.documentElement.lang, {
                month:'short', day:'numeric', hour:'2-digit', minute:'2-digit',
              })} · {chat.turns.length} {t('轮','turns')}</small></span>
            </button>
            <button aria-label={t('重命名','Rename')} onClick={() => {
              setDeleting(''); setEditing(chat.id); setTitle(chat.title)
            }}><Pencil/></button>
            <button className="danger" aria-label={t('删除对话','Delete')} onClick={() => {
              setEditing(''); setDeleting(chat.id)
            }}><Trash2/></button>
          </>}
        </div>)}
      </div>
      <footer>{history.failed ? t('本地存储不可用，部分更改可能未保存。', 'Local storage unavailable. Some changes may be unsaved.')
        : t('仅在此浏览器保存对话文字', 'Messages are saved only in this browser')}</footer>
    </PopoverContent>
  </Popover>
}
