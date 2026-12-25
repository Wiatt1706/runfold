import React, { useState } from 'react'
import { CheckCircle2, Loader2, Plus, Trash2 } from 'lucide-react'
import { t as tr } from '../../locale'
import { api } from '../../api/client'
import type { AiUsageStatus, AssistantMemory, GlobalConfig } from '../../types'
import { Button } from '../ui/button'
import { Badge } from '../ui/badge'

const AI_PRESETS = [
  { label: 'OpenAI (GPT-4o)', base: 'https://api.openai.com/v1', model: 'gpt-4o', vision: 'gpt-4o' },
  { label: 'DeepSeek', base: 'https://api.deepseek.com/v1', model: 'deepseek-chat', vision: 'deepseek-chat' },
  {
    label: tr('Gemini 兼容', 'Gemini compatible'),
    base: 'https://generativelanguage.googleapis.com/v1beta/openai',
    model: 'gemini-2.5-flash',
    vision: 'gemini-2.5-flash',
  },
  {
    label: 'Claude (Anthropic)',
    base: 'https://api.anthropic.com/v1',
    model: 'claude-sonnet-4-20250514',
    vision: 'claude-sonnet-4-20250514',
  },
  { label: tr('本地 Ollama', 'Local Ollama'), base: 'http://127.0.0.1:11434/v1', model: 'qwen2.5:14b', vision: 'qwen2.5vl:7b' },
]

interface AiSectionProps {
  cfg: GlobalConfig
  setCfg: React.Dispatch<React.SetStateAction<GlobalConfig | null>>
  aiUsage: AiUsageStatus | null
  memories: AssistantMemory[]
  setMemories: React.Dispatch<React.SetStateAction<AssistantMemory[]>>
  saving: boolean
  testingAI: boolean
  onTestAI: () => void
  onNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void
}

export const AiSection: React.FC<AiSectionProps> = ({
  cfg,
  setCfg,
  aiUsage,
  memories,
  setMemories,
  saving,
  testingAI,
  onTestAI,
  onNotify,
}) => {
  const [memKey, setMemKey] = useState('')
  const [memContent, setMemContent] = useState('')

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-2 flex-wrap">
        <p className="text-xs text-[#52525b] min-w-0">
          {tr('选择服务商以填入默认参数', 'Choose a provider to fill in defaults')}
        </p>
        <Button variant="outline" size="xs" onClick={onTestAI} disabled={testingAI || saving}>
          {testingAI ? (
            <Loader2 className="w-3.5 h-3.5 animate-spin" />
          ) : (
            <CheckCircle2 className="w-3.5 h-3.5 text-[#16a34a]" />
          )}
          {tr('保存并测试', 'Save and test')}
        </Button>
      </div>

      <div className="flex flex-wrap gap-1.5">
        {AI_PRESETS.map((p) => (
          <button
            key={p.label}
            type="button"
            onClick={() => setCfg({ ...cfg, ai_base_url: p.base, ai_model: p.model, ai_vision_model: p.vision })}
            className="px-3 py-1 rounded-full border border-[#e4e4e7] bg-[#fafafa] hover:bg-[#eff6ff] hover:border-[#bfdbfe] hover:text-[#1d4ed8] text-xs text-[#3f3f46] transition"
          >
            {p.label}
          </button>
        ))}
      </div>

      <div className="space-y-3">
        <div>
          <label className="af-label">API Base URL</label>
          <input
            className="af-input font-mono text-xs"
            value={cfg.ai_base_url}
            onChange={(e) => setCfg({ ...cfg, ai_base_url: e.target.value })}
          />
        </div>
        <div>
          <label className="af-label">{tr('API Key（本地加密存储）', 'API key (encrypted locally)')}</label>
          <input
            type="password"
            className="af-input font-mono text-xs"
            value={cfg.ai_api_key}
            onFocus={(e) => e.target.select()}
            onChange={(e) => setCfg({ ...cfg, ai_api_key: e.target.value })}
            placeholder="sk-..."
          />
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div>
            <label className="af-label">{tr('文本推理模型', 'Text model')}</label>
            <input
              className="af-input font-mono text-xs"
              value={cfg.ai_model}
              onChange={(e) => setCfg({ ...cfg, ai_model: e.target.value })}
            />
          </div>
          <div>
            <label className="af-label">{tr('多模态视觉模型', 'Vision model')}</label>
            <input
              className="af-input font-mono text-xs"
              value={cfg.ai_vision_model}
              onChange={(e) => setCfg({ ...cfg, ai_vision_model: e.target.value })}
            />
          </div>
        </div>
        <div>
          <label className="af-label">{tr('快脑路由模型（可选，留空复用主模型）', 'Fast router model (optional)')}</label>
          <input
            className="af-input font-mono text-xs"
            value={cfg.ai_fast_model || ''}
            onChange={(e) => setCfg({ ...cfg, ai_fast_model: e.target.value })}
            placeholder={tr('如 gpt-4o-mini / gemini-flash-lite（零配置可留空）', 'e.g. gpt-4o-mini (leave empty to reuse main model)')}
          />
        </div>
        <div>
          <label className="af-label">
            {tr('备用降级模型（可选，主模型失败时自动切换）', 'Fallback model (optional, used when the primary model fails)')}
          </label>
          <input
            className="af-input font-mono text-xs"
            value={cfg.ai_fallback_model || ''}
            onChange={(e) => setCfg({ ...cfg, ai_fallback_model: e.target.value })}
            placeholder={tr('如 gpt-4o-mini / deepseek-chat', 'e.g. gpt-4o-mini / deepseek-chat')}
          />
        </div>
        <div className="p-3 rounded-xl bg-[#fafafa] border border-[#e4e4e7] space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-xs font-medium text-[#18181b]">
              {tr('月度 AI 预算与成本告警', 'Monthly AI budget & cost alerts')}
            </p>
            {aiUsage && typeof aiUsage.total_tokens === 'number' && (
              <span className="text-[11px] font-mono text-[#3f3f46]">
                {aiUsage.month} · {Number(aiUsage.total_tokens).toLocaleString()} tokens · $
                {Number(aiUsage.estimated_cost_usd ?? 0).toFixed(2)}
              </span>
            )}
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label className="af-label">{tr('月度 Token 上限（0 不限）', 'Monthly token cap (0 = off)')}</label>
              <input
                type="number"
                min={0}
                step={1000}
                className="af-input font-mono text-xs"
                value={cfg.ai_monthly_token_budget ?? 0}
                onChange={(e) => setCfg({ ...cfg, ai_monthly_token_budget: Math.max(0, Math.floor(Number(e.target.value) || 0)) })}
              />
            </div>
            <div>
              <label className="af-label">{tr('月度费用上限 USD（0 不限）', 'Monthly cost cap USD (0 = off)')}</label>
              <input
                type="number"
                min={0}
                step="0.01"
                className="af-input font-mono text-xs"
                value={cfg.ai_monthly_cost_budget ?? 0}
                onChange={(e) => setCfg({ ...cfg, ai_monthly_cost_budget: Math.max(0, Number(e.target.value) || 0) })}
              />
            </div>
            <div>
              <label className="af-label">{tr('输入价格（USD / 百万 tokens）', 'Input price (USD / 1M tokens)')}</label>
              <input
                type="number"
                min={0}
                step="0.01"
                className="af-input font-mono text-xs"
                value={cfg.ai_input_price_per_m ?? 0}
                onChange={(e) => setCfg({ ...cfg, ai_input_price_per_m: Math.max(0, Number(e.target.value) || 0) })}
              />
            </div>
            <div>
              <label className="af-label">{tr('输出价格（USD / 百万 tokens）', 'Output price (USD / 1M tokens)')}</label>
              <input
                type="number"
                min={0}
                step="0.01"
                className="af-input font-mono text-xs"
                value={cfg.ai_output_price_per_m ?? 0}
                onChange={(e) => setCfg({ ...cfg, ai_output_price_per_m: Math.max(0, Number(e.target.value) || 0) })}
              />
            </div>
            <div>
              <label className="af-label">{tr('提醒阈值（1–100%）', 'Alert threshold (1–100%)')}</label>
              <input
                type="number"
                min={1}
                max={100}
                step={1}
                className="af-input font-mono text-xs"
                value={cfg.ai_budget_alert_percent ?? 80}
                onChange={(e) =>
                  setCfg({
                    ...cfg,
                    ai_budget_alert_percent: Math.max(1, Math.min(100, Math.floor(Number(e.target.value) || 80))),
                  })
                }
              />
            </div>
          </div>
          <p className="text-[11px] text-[#71717a] leading-relaxed">
            {tr(
              '每次模型调用会累计到本月用量；达到提醒阈值时通过全局 Webhook 通知一次，达到上限后自动阻止新的 AI 调用。费用按输入/输出单价估算。',
              'Every model call updates this month’s usage. Threshold alerts use the global webhook; reaching a cap blocks new AI calls. Costs use the configured per-million prices.',
            )}
          </p>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3 pt-1">
          <div className="min-w-0">
            <label className="af-label">{tr('实时语音通路模式', 'Live Voice engine')}</label>
            <select
              className="af-input text-xs w-full min-w-0"
              value={cfg.ai_realtime_provider || 'pragmatic'}
              onChange={(e) =>
                setCfg({
                  ...cfg,
                  ai_realtime_provider: e.target.value as GlobalConfig['ai_realtime_provider'],
                })
              }
            >
              <option value="hybrid_stream">{tr('混合流式双速引擎（边说边做 · 推荐）', 'Hybrid Stream (Mid-sentence Reflex)')}</option>
              <option value="pragmatic">{tr('Pragmatic（本地 VAD + 省钱）', 'Pragmatic (Local VAD)')}</option>
              <option value="modular_stream">{tr('Rust VAD + 独立极速 ASR/TTS', 'Rust VAD + Independent ASR/TTS')}</option>
              <option value="openai_realtime">{tr('OpenAI Realtime（原生全双工）', 'OpenAI Realtime WS')}</option>
              <option value="gemini_live">{tr('Gemini Live（多模态双向流）', 'Gemini Live WS')}</option>
              <option value="local_private">{tr('纯本地离线隐私引擎（Ollama + 本地 ASR）', 'Local Private (Offline)')}</option>
            </select>
          </div>
          <div className="min-w-0">
            <label className="af-label">{tr('全双工 Live 模型（可选）', 'Realtime model (optional)')}</label>
            <input
              className="af-input font-mono text-xs w-full min-w-0"
              value={cfg.ai_realtime_model || ''}
              onChange={(e) => setCfg({ ...cfg, ai_realtime_model: e.target.value })}
              placeholder={tr('如 gpt-realtime / gemini-2.5-flash', 'e.g. gpt-realtime')}
            />
          </div>
          <div className="min-w-0">
            <label className="af-label">{tr('视觉伴随抽帧 FPS (0~10)', 'Screen stream FPS (0-10)')}</label>
            <input
              type="number"
              min={0}
              max={10}
              className="af-input font-mono text-xs w-full min-w-0"
              value={cfg.ai_realtime_fps ?? 2}
              onChange={(e) =>
                setCfg({
                  ...cfg,
                  ai_realtime_fps: Math.max(0, Math.min(10, Number(e.target.value) || 0)),
                })
              }
            />
          </div>
        </div>
      </div>

      <div className="pt-2 border-t border-[#e4e4e7] space-y-2.5">
        <div className="flex items-center justify-between">
          <div>
            <p className="text-xs font-medium text-[#18181b]">{tr('助手记忆与业务规则', 'Assistant memories & rules')}</p>
            <p className="text-[11px] text-[#71717a]">{tr('跨对话召回用户偏好与表规则（禁止存密钥）', 'Recalled across chats (never store secrets here)')}</p>
          </div>
          <Badge variant="outline" className="text-[11px]">{memories.length}</Badge>
        </div>
        <div className="flex flex-col sm:flex-row gap-2">
          <input
            className="af-input font-mono text-xs w-full sm:w-32 sm:shrink-0 min-w-0"
            value={memKey}
            onChange={(e) => setMemKey(e.target.value)}
            placeholder={tr('键名如 leads_tbl', 'Key e.g. leads_tbl')}
          />
          <div className="flex gap-2 min-w-0 flex-1">
            <input
              className="af-input text-xs flex-1 min-w-0"
              value={memContent}
              onChange={(e) => setMemContent(e.target.value)}
              placeholder={tr('规则内容，如：发私信前先在线索表去重', 'Rule, e.g. Deduplicate before messaging')}
            />
            <Button
              type="button"
              size="xs"
              variant="outline"
              disabled={!memKey.trim() || !memContent.trim()}
              onClick={async () => {
                try {
                  await api.upsertMemory({ key: memKey.trim(), content: memContent.trim(), kind: 'preference' })
                  setMemKey('')
                  setMemContent('')
                  setMemories(await api.listMemories())
                  onNotify(tr('已保存记忆规则', 'Memory saved'), 'success')
                } catch (err: any) {
                  onNotify(err.message, 'error')
                }
              }}
            >
              <Plus className="w-3.5 h-3.5" />
            </Button>
          </div>
        </div>
        {memories.length > 0 && (
          <div className="max-h-36 overflow-y-auto space-y-1.5">
            {memories.map((m) => (
              <div key={m.id} className="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg bg-[#fafafa] border border-[#e4e4e7] text-xs">
                <div className="min-w-0 flex-1">
                  <span className="font-mono text-[11px] text-[#2563eb] mr-1.5">{m.key}</span>
                  <span className="text-[#3f3f46] break-all">{m.content}</span>
                </div>
                <button
                  type="button"
                  aria-label={tr('删除记忆', 'Delete memory')}
                  className="text-[#a1a1aa] hover:text-[#dc2626] shrink-0"
                  onClick={async () => {
                    await api.deleteMemory(m.id)
                    setMemories(await api.listMemories())
                  }}
                >
                  <Trash2 className="w-3.5 h-3.5" />
                </button>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
