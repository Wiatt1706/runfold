import React from 'react'
import { AlertTriangle, CheckCircle2, Flame, Power, RefreshCw } from 'lucide-react'
import type { EnvCheckResult, GlobalConfig } from '../../types'
import { Button } from '../ui/button'
import { Switch } from '../ui/switch'
import { cn } from '../../lib/utils'

interface GeneralSectionProps {
  cfg: GlobalConfig | null
  setCfg: React.Dispatch<React.SetStateAction<GlobalConfig | null>>
  envInfo: EnvCheckResult | null
  envLoading: boolean
  loading: boolean
  onRefreshEnv: () => void
  onToggleAutostart: (next: boolean) => void
  onAllowFirewall: () => void
}

export const GeneralSection: React.FC<GeneralSectionProps> = ({
  cfg,
  setCfg,
  envInfo,
  envLoading,
  loading,
  onRefreshEnv,
  onToggleAutostart,
  onAllowFirewall,
}) => (
  <>
    {cfg && (
      <div className="space-y-3.5">
        <div className="text-[13.5px] font-semibold text-[#18181b]">执行引擎</div>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div>
            <label className="af-label">全局紧急停止热键</label>
            <input
              className="af-input font-mono text-xs"
              value={cfg.emergency_stop_hotkey}
              onChange={(e) => setCfg({ ...cfg, emergency_stop_hotkey: e.target.value })}
            />
          </div>
          <div>
            <label className="af-label">后台并发上限</label>
            <input
              type="number"
              min={1}
              max={16}
              className="af-input font-mono text-xs"
              value={cfg.max_background_workers ?? 4}
              onChange={(e) => setCfg({ ...cfg, max_background_workers: Number(e.target.value) })}
            />
          </div>
        </div>
        <div>
          <label className="af-label">浏览器调试地址（CDP）</label>
          <input
            className="af-input font-mono text-xs"
            value={cfg.default_cdp_url}
            onChange={(e) => setCfg({ ...cfg, default_cdp_url: e.target.value })}
          />
        </div>
      </div>
    )}
    {!envInfo && !loading && (
      <Button variant="outline" size="sm" onClick={onRefreshEnv} disabled={envLoading}>
        检查本机环境
      </Button>
    )}
    {envInfo && (
      <div className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="text-[13.5px] font-semibold text-[#18181b]">本机环境</div>
            <div className="text-xs text-[#71717a] mt-0.5">
              {envInfo.checks.filter((c) => c.ok).length} / {envInfo.checks.length} 项通过
            </div>
          </div>
          <div className="flex items-center gap-1.5">
            <Button variant="outline" size="xs" onClick={onAllowFirewall}>
              <Flame className="w-3.5 h-3.5 text-[#d97706]" /> 放行局域网端口
            </Button>
            <Button variant="ghost" size="xs" onClick={onRefreshEnv} disabled={envLoading}>
              <RefreshCw className={cn('w-3.5 h-3.5', envLoading && 'animate-spin')} /> 刷新
            </Button>
          </div>
        </div>

        <div className="p-3.5 rounded-xl bg-[#fafafa] border border-[#e4e4e7] flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <Power className={cn('w-4 h-4', envInfo.autostart_enabled ? 'text-[#16a34a]' : 'text-[#71717a]')} />
            <div>
              <div className="text-xs font-medium text-[#18181b]">开机时启动</div>
              <div className="text-[11px] text-[#71717a]">在系统托盘恢复定时任务与远程连接</div>
            </div>
          </div>
          <Switch checked={!!envInfo.autostart_enabled} onCheckedChange={onToggleAutostart} />
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
          {envInfo.checks.map((c) => (
            <div
              key={c.key}
              className={cn(
                'rounded-xl border px-3 py-2.5 text-xs flex items-start gap-2.5',
                c.ok ? 'border-slate-200' : 'bg-amber-50 border-amber-200',
              )}
            >
              {c.ok ? (
                <CheckCircle2 className="w-4 h-4 text-[#16a34a] shrink-0 mt-0.5" />
              ) : (
                <AlertTriangle className="w-4 h-4 text-[#d97706] shrink-0 mt-0.5" />
              )}
              <div className="min-w-0">
                <div className="font-medium text-[#18181b]">{c.label}</div>
                <div className="text-[11px] text-[#52525b] mt-0.5 leading-snug">{c.detail}</div>
              </div>
            </div>
          ))}
        </div>
      </div>
    )}
  </>
)
