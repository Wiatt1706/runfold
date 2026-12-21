import { memo, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { MessageSquare, Workflow } from 'lucide-react'
import { AssistantText } from '../ui/AssistantText'
import { LiveReply } from '../ui/LiveReply'
import { UsageBadge } from '../ui/UsageBadge'
import { DraftReview } from './DraftReview'
import type { Chat, Turn, useChats } from './useChats'

type Chats = ReturnType<typeof useChats>

export function History({ chats, open }: { chats: Chats; open: (id: string) => void }) {
  const [confirm, setConfirm] = useState('')
  return <>
    <h3>历史对话</h3>
    {chats.chats.map(c => <div className="rn-row" key={c.id}>
      <MessageSquare/>
      <div><strong>{c.turns[0]?.user.slice(0, 35) || '新对话'}</strong>
        <small>{c.turns.length} 轮{c.draft && ' · 有草稿'}{chats.pendingId === c.id && ' · 正在回复'}</small>
      </div>
      <button onClick={() => open(c.id)}>{c.id === chats.chat.id ? '当前' : '打开'}</button>
      <button className="rn-danger" disabled={chats.pendingId === c.id || chats.saving === c.id}
        onClick={() => confirm === c.id ? chats.remove(c.id) : setConfirm(c.id)}>
        {confirm === c.id ? '确认删除' : '删除'}
      </button>
    </div>)}
  </>
}

const Exchange = memo(function Exchange({ turn, flows, preview }: {
  turn: Turn; flows: (query: string) => void; preview?: ReactNode
}) {
  return <>
    <div className="rn-bubble">{turn.user}</div>
    <div className="rn-reply">
      <AssistantText value={turn.assistant}/>
      {turn.usage && <div className="mt-1.5"><UsageBadge usage={turn.usage} compact showZero/></div>}
      {preview ?? (turn.runName !== undefined && <button onClick={() => flows(turn.runName || '')}><Workflow/>查看流程</button>)}
    </div>
  </>
})

export function Conversation({ chats, flows, preview, pool, inspectWorkflow, runOnce }: {
  chats: Chats; flows: (query: string) => void; preview?: ReactNode
  runOnce?: (goal: string, model: Chat['model']) => Promise<void>
  pool: (id: string) => void; inspectWorkflow: (id: string) => void
}) {
  const { turns } = chats.chat
  const [limit, setLimit] = useState(30)
  const host = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const panel = host.current!.parentElement!
    panel.scrollTop = panel.scrollHeight
    // A restored thread may mount while the input is still growing into a
    // panel. Re-anchor once when the dock has settled at its final size.
    const dock = panel.closest('.rn-dock')!
    if (!dock.hasAttribute('data-moving')) return
    const observer = new MutationObserver(() => {
      if (!dock.hasAttribute('data-moving')) {
        panel.scrollTop = panel.scrollHeight
        observer.disconnect()
      }
    })
    observer.observe(dock, { attributes: true, attributeFilter: ['data-moving'] })
    return () => observer.disconnect()
  }, [turns, chats.question, chats.review])
  return <div className="rn-transcript" ref={host}>
    {turns.length > limit && <button onClick={() => setLimit(n => n + 30)}>显示更早消息</button>}
    {!turns.length && !chats.question && !chats.error && <div className="rn-empty rn-welcome">
      <div className="rn-flight" aria-hidden="true"><i/><i/><i/></div>
      <h2>今天想完成什么？</h2>
      <button onClick={() => flows('')}><Workflow/>查看流程</button>
    </div>}
    {turns.slice(-limit).map((turn, i) =>
      <Exchange key={Math.max(0, turns.length - limit) + i} turn={turn} flows={flows}
        preview={turn === turns[turns.length - 1] ? preview : undefined}/>)}
    {chats.review && <DraftReview runOnce={runOnce} chats={chats} pool={pool} inspectWorkflow={inspectWorkflow}/>}
    {chats.question && <><div className="rn-bubble">{chats.question}</div><LiveReply progress={chats.progress}/></>}
    {chats.error && <p role="alert">{chats.error}</p>}
  </div>
}
