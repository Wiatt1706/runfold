import { useEffect } from 'react'
import { Check, OctagonX, ShieldAlert, Sparkles } from 'lucide-react'
import type { AudioEngineId } from '../../types'
import type { useCopilot } from './useCopilot'
import './copilot.css'

const CATEGORY_LABELS: Record<string, string> = {
  send: '发送确认',
  delete: '删除拦截',
  payment: '付款确认',
  credential: '密码凭据保护',
  system_danger: '高危确认',
  none: '安全确认',
}

export function SafetyGateBanner({ copilot }: { copilot: ReturnType<typeof useCopilot> }) {
  const ticket = copilot.pendingGates[copilot.pendingGates.length - 1]
  if (!ticket) return null
  return (
    <div className="rn-safety-card" role="region" aria-label="敏感操作安全确认">
      <div className="rn-safety-head">
        <ShieldAlert />
        <span>关键时刻安全闸门</span>
        <span className="rn-safety-badge">{CATEGORY_LABELS[ticket.category] || '安全确认'}</span>
      </div>
      <div className="rn-safety-body">
        <strong>{ticket.summary}</strong>
        {ticket.window_title && <small style={{ display: 'block', marginTop: 2 }}>目标窗口：{ticket.window_title}</small>}
      </div>
      <div className="rn-safety-actions">
        <button className="rn-primary" onClick={() => void copilot.resolveGate(true, ticket.ticket_id)}>
          <Check />允许执行
        </button>
        <button className="rn-danger" onClick={() => void copilot.resolveGate(false, ticket.ticket_id)}>
          <OctagonX />拦截取消
        </button>
        <small>可语音说「确认/取消」或双击 Esc</small>
      </div>
    </div>
  )
}

export function CopilotActivityStrip({ copilot }: { copilot: ReturnType<typeof useCopilot> }) {
  const running = copilot.activeTasks[0] || copilot.tasks[0]
  if (!running && !copilot.pinnedWindow) return null
  const isBusy = running && (running.status === 'running' || running.status === 'waiting_confirm')
  return (
    <div className="rn-copilot-strip" aria-live="polite">
      {isBusy ? <span className="rn-copilot-dot" aria-hidden="true" /> : <Sparkles />}
      <div className="rn-copilot-info">
        {running ? `${running.summary || running.clause}` : `后台锁定：${copilot.pinnedWindow}`}
      </div>
      <span className="rn-copilot-tag">不抢鼠标 · Esc×2 急停</span>
      {isBusy && (
        <button className="rn-danger" style={{ padding: '3px 7px', fontSize: 11 }} onClick={() => void copilot.abortAll()}>
          叫停
        </button>
      )}
    </div>
  )
}

export function AudioEngineSettings({ copilot }: { copilot: ReturnType<typeof useCopilot> }) {
  useEffect(() => {
    void copilot.refreshAudioEngines()
  }, [copilot.refreshAudioEngines])

  const cat = copilot.audioCatalog
  return (
    <div className="rn-audio-box" aria-label="多音频引擎与并行副驾配置">
      <label className="rn-toggle-row">
        <span>边说边做（话没说完就开工）</span>
        <input
          type="checkbox"
          checked={copilot.parallelMode}
          onChange={e => {
            copilot.toggleParallel(e.target.checked)
            void copilot.updateAudioEngine({ speculative_clauses: e.target.checked })
          }}
        />
      </label>
      <label className="rn-toggle-row">
        <span>零光标抢占（后台静默并行操控）</span>
        <input
          type="checkbox"
          checked={cat?.zero_focus ?? true}
          onChange={e => void copilot.updateAudioEngine({ zero_focus: e.target.checked })}
        />
      </label>
      <label>
        音频流引擎（不绑定单一厂商）
        <select
          value={(cat?.active_engine as string) || 'hybrid_stream'}
          onChange={e => void copilot.updateAudioEngine({ engine: e.target.value as AudioEngineId })}
        >
          {(cat?.engines || [
            { id: 'hybrid_stream', name: '混合流式双速引擎（推荐）' },
            { id: 'modular_stream', name: 'Rust 原生 VAD + 独立极速 ASR/TTS' },
            { id: 'gemini_live', name: 'Gemini Live 原生多模态全双工' },
            { id: 'openai_realtime', name: 'OpenAI Realtime 原生全双工' },
            { id: 'local_private', name: '纯本地离线隐私引擎' },
          ]).map(eng => (
            <option key={eng.id} value={eng.id}>{eng.name}</option>
          ))}
        </select>
      </label>
      <label>
        语音播报引擎（TTS）
        <select
          value={cat?.tts_provider || 'browser'}
          onChange={e => void copilot.updateAudioEngine({ tts_provider: e.target.value as any })}
        >
          <option value="browser">浏览器零延迟朗读</option>
          <option value="system_sapi">Windows 系统原生 SAPI</option>
          <option value="openai_tts">OpenAI / 本地 Kokoro TTS</option>
          <option value="muted">静音（仅文字气泡反馈）</option>
        </select>
      </label>
      <small>安全保护：发送、删除、付款、填密码自动停住确认；连按两下 Esc 毫秒级叫停。</small>
    </div>
  )
}
