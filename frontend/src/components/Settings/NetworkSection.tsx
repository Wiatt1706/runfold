import React, { useEffect, useState } from 'react'
import { RefreshCw } from 'lucide-react'
import { t as tr } from '../../locale'
import { api } from '../../api/client'
import type { GlobalConfig, MobileInfo } from '../../types'
import { Button } from '../ui/button'
import { Badge } from '../ui/badge'
import { SimpleSelect } from '../ui/select'
import {
  DEVICE_COLOR_PRESETS,
  DEVICE_LOGO_PRESETS,
  DeviceLogoGlyph,
  RemoteMultiplayerCursor,
  formatConnectCode,
} from '../ui/DeviceIdentityMark'
import { cn } from '../../lib/utils'

function RelaySettings({
  cfg,
  baseline,
  saving,
  change,
}: {
  cfg: GlobalConfig
  baseline: GlobalConfig | null
  saving: boolean
  change: (cfg: GlobalConfig) => void
}) {
  const [status, setStatus] = useState<MobileInfo['relay']>()
  const [error, setError] = useState('')
  const [retrying, setRetrying] = useState(false)
  const newDevice = !!baseline?.device_id && !cfg.device_id
  const edited =
    newDevice ||
    cfg.cloud_relay_url !== baseline?.cloud_relay_url ||
    cfg.cloud_relay_secret !== baseline?.cloud_relay_secret

  useEffect(() => {
    if (saving || retrying) return
    const ctrl = new AbortController()
    let timer: number
    async function refresh() {
      try {
        const next = await api.relayStatus(ctrl.signal)
        if (ctrl.signal.aborted) return
        setStatus(next)
        setError('')
      } catch {
        if (!ctrl.signal.aborted) setError('无法读取云中继状态')
      }
      if (!ctrl.signal.aborted) timer = window.setTimeout(refresh, 2500)
    }
    void refresh()
    return () => {
      ctrl.abort()
      clearTimeout(timer)
    }
  }, [saving, retrying])

  async function reconnect() {
    setRetrying(true)
    try {
      setStatus(await api.relayConnect())
      setError('')
    } catch (e: any) {
      setError(e.message)
    } finally {
      setRetrying(false)
    }
  }

  const problem = error || status?.error
  const message = newDevice
    ? '保存后将按新设备注册'
    : edited
      ? '保存后将使用新配置连接'
      : saving || retrying
        ? '正在更新连接…'
        : problem ||
          (status?.connected
            ? '已连接'
            : status?.running
              ? '正在连接…'
              : !status
                ? '正在读取状态…'
                : status.relay_url
                  ? '尚未连接'
                  : '未配置中继地址')

  return (
    <div className="space-y-2.5 rounded-xl border border-[#e4e4e7] p-3.5 text-xs">
      <div className="flex items-center justify-between gap-2">
        <strong>云中继</strong>
        {cfg.device_id && <Badge variant="outline" className="font-mono">设备码 {cfg.device_id}</Badge>}
      </div>
      <div className="flex items-center justify-between gap-2">
        <span
          role="status"
          className={
            edited ? 'text-slate-500' : problem ? 'text-red-600' : status?.connected ? 'text-green-700' : 'text-slate-600'
          }
        >
          {message}
        </span>
        {!status?.connected && (
          <Button
            variant="outline"
            size="xs"
            disabled={edited || saving || retrying || !status?.relay_url}
            onClick={reconnect}
          >
            <RefreshCw size={13} />
            重新连接
          </Button>
        )}
      </div>
      {(newDevice || (status?.device_token_mismatch && status.device_id === cfg.device_id && !edited)) && (
        <div className="space-y-1 rounded-lg bg-amber-50 p-2.5 text-amber-900">
          <p>若无法恢复原凭证，可按新设备注册。手机需重新扫码，原设备的套餐不会自动迁移。</p>
          <button
            type="button"
            className="font-medium underline"
            disabled={saving || retrying}
            onClick={() => change({ ...cfg, device_id: newDevice ? baseline?.device_id : '' })}
          >
            {newDevice ? '保留原设备码' : '按新设备注册'}
          </button>
        </div>
      )}
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
        <label>
          <span className="af-label">中继地址</span>
          <input
            className="af-input font-mono text-xs"
            aria-label="中继地址"
            autoComplete="off"
            value={cfg.cloud_relay_url || ''}
            onChange={(e) => change({ ...cfg, cloud_relay_url: e.target.value })}
            placeholder={status?.official_available ? '留空使用内置节点' : 'wss://域名/ws/device'}
          />
        </label>
        <label>
          <span className="af-label">中继密钥</span>
          <input
            type="password"
            className="af-input font-mono text-xs"
            aria-label="中继密钥"
            autoComplete="off"
            value={cfg.cloud_relay_secret || ''}
            onFocus={(e) => e.target.select()}
            onChange={(e) => change({ ...cfg, cloud_relay_secret: e.target.value })}
            placeholder="节点的客户端密钥"
          />
        </label>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2 text-[#52525b]">
        <span>
          {status?.official_available ? '两项留空使用内置中继。' : '连接自建中继需填写地址。'}更换节点时请重新填写密钥。
        </span>
        <button
          type="button"
          className="text-blue-600 disabled:text-slate-400"
          disabled={saving || !(cfg.cloud_relay_url || cfg.cloud_relay_secret)}
          onClick={() => change({ ...cfg, cloud_relay_url: '', cloud_relay_secret: '' })}
        >
          清空中继配置
        </button>
      </div>
    </div>
  )
}

interface NetworkSectionProps {
  cfg: GlobalConfig
  baseline: GlobalConfig | null
  saving: boolean
  setCfg: React.Dispatch<React.SetStateAction<GlobalConfig | null>>
}

export const NetworkSection: React.FC<NetworkSectionProps> = ({ cfg, baseline, saving, setCfg }) => (
  <div className="space-y-4">
    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
      <div>
        <label className="af-label">设备名称</label>
        <input
          className="af-input text-xs"
          value={cfg.device_name || ''}
          onChange={(e) => setCfg({ ...cfg, device_name: e.target.value })}
          placeholder="留空使用本机名称"
        />
      </div>
      <div>
        <label className="af-label">访问验证码 / PIN（留空自动生成）</label>
        <input
          className="af-input font-mono text-xs"
          type="password"
          autoComplete="off"
          value={cfg.mobile_pin || ''}
          onChange={(e) => setCfg({ ...cfg, mobile_pin: e.target.value })}
          placeholder="6 位数字验证码"
        />
      </div>
    </div>

    <div className="rounded-xl border border-[#e4e4e7] bg-[#fafafa] p-3.5 space-y-3">
      <div className="flex items-center justify-between gap-2 flex-wrap">
        <div>
          <div className="text-xs font-semibold text-[#18181b]">
            {tr('设备标识与远程光标样式', 'Device identity & remote cursor')}
          </div>
          <div className="text-[11px] text-[#71717a]">
            {tr(
              '远程连接其他电脑或手机时，对方画面将按此 Logo 与配色渲染你的专属光标',
              'Shown on remote screens as your colored multiplayer cursor and badge',
            )}
          </div>
        </div>
        {cfg.connect_code && (
          <Badge variant="outline" className="font-mono text-[11px] bg-white">
            {tr('识别码', 'ID')} {formatConnectCode(cfg.connect_code)}
          </Badge>
        )}
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        <div className="space-y-1.5">
          <span className="af-label">{tr('本机 Logo 图标', 'Device logo')}</span>
          <div className="flex flex-wrap gap-1.5">
            {DEVICE_LOGO_PRESETS.map((preset) => {
              const active = (cfg.device_logo || 'fold') === preset.id
              const accent = cfg.device_color || '#365ce5'
              return (
                <button
                  key={preset.id}
                  type="button"
                  aria-label={preset.label}
                  aria-pressed={active}
                  onClick={() => setCfg({ ...cfg, device_logo: preset.id })}
                  className={cn(
                    'h-8 px-2 rounded-lg border text-[11px] inline-flex items-center gap-1.5 transition',
                    active
                      ? 'bg-white border-[#365ce5] text-[#18181b] shadow-sm font-medium'
                      : 'bg-white/70 border-[#e4e4e7] text-[#52525b] hover:border-[#cbd5e1]',
                  )}
                >
                  <DeviceLogoGlyph logo={preset.id} size={13} color={active ? accent : '#52525b'} />
                  <span>{preset.label}</span>
                </button>
              )
            })}
          </div>
        </div>

        <div className="space-y-1.5">
          <span className="af-label">{tr('专属主题与光标配色', 'Theme & cursor color')}</span>
          <div className="flex flex-wrap items-center gap-1.5">
            {DEVICE_COLOR_PRESETS.map((c) => {
              const active = (cfg.device_color || '#365ce5').toLowerCase() === c.hex
              return (
                <button
                  key={c.hex}
                  type="button"
                  aria-label={c.name}
                  aria-pressed={active}
                  title={c.name}
                  onClick={() => setCfg({ ...cfg, device_color: c.hex })}
                  className={cn(
                    'size-6 rounded-full transition-transform border-2',
                    active ? 'scale-110 border-slate-900 shadow-sm' : 'border-white shadow-xs hover:scale-105',
                  )}
                  style={{ backgroundColor: c.hex }}
                />
              )
            })}
            <label className="inline-flex items-center gap-1 ml-1 px-2 h-7 rounded-lg border border-[#e4e4e7] bg-white text-[11px] font-mono text-[#52525b] cursor-pointer">
              <input
                type="color"
                aria-label={tr('自定义颜色', 'Custom color')}
                className="size-4 border-0 p-0 bg-transparent cursor-pointer"
                value={/^#[0-9a-f]{6}$/i.test(cfg.device_color || '') ? cfg.device_color : '#365ce5'}
                onChange={(e) => setCfg({ ...cfg, device_color: e.target.value.toLowerCase() })}
              />
              <span>{(cfg.device_color || '#365ce5').toUpperCase()}</span>
            </label>
          </div>
        </div>
      </div>

      <div className="relative h-16 rounded-lg border border-dashed border-[#cbd5e1] bg-white overflow-hidden flex items-center px-3">
        <span className="text-[11px] text-[#94a3b8] select-none">
          {tr('远端实时光标预览', 'Live remote cursor preview')}
        </span>
        <RemoteMultiplayerCursor
          cursor={{
            id: 'preview',
            label: cfg.device_name?.trim() || tr('本机工作站', 'This Workstation'),
            color: cfg.device_color || '#365ce5',
            logo: cfg.device_logo || 'fold',
            x: 0.56,
            y: 0.18,
            clicking: false,
          }}
        />
      </div>
    </div>

    <RelaySettings cfg={cfg} baseline={baseline} saving={saving} change={setCfg} />

    <div className="pt-3 border-t border-[#f4f4f5] space-y-3">
      <div className="text-xs font-semibold text-[#18181b]">审批通知</div>
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
        <div>
          <label className="af-label">通道类型</label>
          <SimpleSelect
            className="h-9 text-xs"
            value={cfg.notify_webhook_type || 'generic'}
            onValueChange={(v) => setCfg({ ...cfg, notify_webhook_type: v as any })}
            options={[
              { value: 'bark', label: 'iOS Bark' },
              { value: 'feishu', label: '飞书机器人' },
              { value: 'dingtalk', label: '钉钉机器人' },
              { value: 'wecom', label: '企业微信' },
              { value: 'ntfy', label: 'ntfy.sh' },
              { value: 'generic', label: '通用 Webhook' },
            ]}
          />
        </div>
        <div className="sm:col-span-2">
          <label className="af-label">推送地址 URL</label>
          <input
            className="af-input font-mono text-xs"
            type="password"
            autoComplete="off"
            value={cfg.notify_webhook_url || ''}
            onChange={(e) => setCfg({ ...cfg, notify_webhook_url: e.target.value })}
            placeholder="https://api.day.app/你的Key/"
          />
        </div>
      </div>
      <label className="flex items-start gap-2 text-xs text-[#3f3f46]">
        <input
          type="checkbox"
          className="mt-0.5"
          checked={!!cfg.notify_on_run_failure}
          onChange={(e) => setCfg({ ...cfg, notify_on_run_failure: e.target.checked })}
        />
        <span>
          {tr(
            '流程执行失败时也通过此 Webhook 推送（定时任务由调度器在重试耗尽后推送，不重复通知）',
            'Also push manual/webhook workflow failures here (scheduled runs are notified by the scheduler after retries are exhausted).',
          )}
        </span>
      </label>
    </div>
  </div>
)
