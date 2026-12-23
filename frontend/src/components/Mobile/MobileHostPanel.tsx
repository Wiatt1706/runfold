import { useState } from 'react'
import { Check, ChevronDown, Copy, Eye, EyeOff, Monitor, Radio, ShieldCheck, Smartphone, Trash2, X } from 'lucide-react'
import { t } from '../../locale'
import {
  DEVICE_COLOR_PRESETS,
  DEVICE_LOGO_PRESETS,
  DeviceIdentityBadge,
  DeviceLogoGlyph,
  formatConnectCode,
} from '../ui/DeviceIdentityMark'
import type { useMobileHost } from './useMobileHost'

export function MobileHostPanel({
  host,
  onClose,
}: {
  host: ReturnType<typeof useMobileHost>
  onClose: () => void
}) {
  const [showPin, setShowPin] = useState(false)
  const [copied, setCopied] = useState('')
  const [allowControl, setAllowControl] = useState(true)
  const [permanentTrust, setPermanentTrust] = useState(true)
  const [advancedOpen, setAdvancedOpen] = useState(!host.identity.relayUrl)
  const [styleOpen, setStyleOpen] = useState(false)
  const status = !host.hosting
    ? t('开启后电脑中控画布可实时查看并操控此手机', 'Enable so Runfold PC Canvas can view & control this phone')
    : host.relayConnected
      ? t('已上线，电脑输入下方 9 位码即可直连操控', 'Online — connect from PC using the 9-digit code')
      : host.relayError ? t('本机尚未上线', 'Device offline') : t('正在连接云中继…', 'Connecting to relay…')

  async function copy(key: string, val: string) {
    try {
      await navigator.clipboard.writeText(val)
      setCopied(key)
      setTimeout(() => setCopied(''), 1800)
    } catch { /* ignore */ }
  }

  return (
    <div
      className="fixed inset-0 z-50 bg-slate-950/32 flex items-end sm:items-center justify-center p-3"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={t('本机被控与外观标识', 'Mobile host & identity')}
        className="w-full max-w-md rounded-[24px] bg-white border border-slate-200/80 shadow-[0_24px_64px_-14px_rgba(15,23,42,0.28)] max-h-[88vh] flex flex-col overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Clean Apple Header */}
        <div className="flex items-center justify-between px-5 py-4 border-b border-slate-100">
          <div className="flex items-center gap-3">
            <DeviceIdentityBadge logo={host.identity.logo} color={host.identity.color} size={34} />
            <div>
              <h2 className="text-[15px] font-semibold text-[#1d1d1f] tracking-[-0.01em]">{t('允许电脑连接本机', 'Allow PC Remote Control')}</h2>
              <p role="status" className="text-[11.5px] text-[#6e6e73]">{status}</p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label={t('关闭', 'Close')}
            className="size-8 rounded-full bg-slate-100 hover:bg-slate-200/80 text-slate-500 grid place-items-center"
          >
            <X size={16} />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto px-5 py-4 space-y-4 text-xs">
          {/* Pending Inbound PC Connection Requests */}
          {host.pendingPairs.length > 0 && (
            <div className="space-y-2.5">
              {host.pendingPairs.map(req => (
                <div key={req.pending_id} className="rounded-2xl border border-[#0071e3]/25 bg-[#f0f7ff] p-3.5 space-y-3">
                  <div className="flex items-center gap-2.5">
                    <DeviceIdentityBadge logo={req.logo} color={req.color} size={28} />
                    <div className="min-w-0">
                      <div className="font-semibold text-[13px] text-[#1d1d1f] truncate">{req.label}</div>
                      <div className="text-[11px] text-[#6e6e73]">
                        {t('请求连接并操控本机 · 核对码 ', 'Requesting control · Code ')}
                        <span className="font-mono font-bold text-[#0071e3]">{req.verify_code}</span>
                      </div>
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-3 text-[11.5px] text-[#1d1d1f]">
                    <label className="inline-flex items-center gap-1.5 cursor-pointer">
                      <input type="checkbox" checked={permanentTrust} onChange={e => setPermanentTrust(e.target.checked)} className="accent-[#0071e3]" />
                      {t('长期免问信任', 'Permanent trust')}
                    </label>
                    <label className="inline-flex items-center gap-1.5 cursor-pointer">
                      <input type="checkbox" checked={allowControl} onChange={e => setAllowControl(e.target.checked)} className="accent-[#0071e3]" />
                      {t('允许触控操作', 'Allow touch control')}
                    </label>
                  </div>
                  <div className="flex gap-2">
                    <button
                      type="button"
                      style={{ color: '#ffffff' }}
                      className="flex-1 h-9 rounded-full bg-[#0071e3] hover:bg-[#0077ed] font-medium text-[12.5px]"
                      onClick={() => host.approvePending(req.pending_id, true, { control: allowControl, permanent: permanentTrust })}
                    >
                      {t('同意连接', 'Approve')}
                    </button>
                    <button
                      type="button"
                      className="px-4 h-9 rounded-full bg-white border border-slate-200 text-slate-700 font-medium"
                      onClick={() => host.approvePending(req.pending_id, false)}
                    >
                      {t('拒绝', 'Reject')}
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}

          {/* Master iOS Toggle Switch */}
          <label className="flex items-center justify-between gap-3 px-4 py-3.5 rounded-2xl bg-[#f5f5f7] cursor-pointer select-none">
            <div className="flex items-center gap-2.5">
              <div className={`size-9 rounded-xl grid place-items-center ${host.relayConnected ? 'bg-emerald-500/12 text-emerald-600' : 'bg-white text-slate-400'}`}>
                <Radio size={17} />
              </div>
              <div>
                <div className="text-[13.5px] font-semibold text-[#1d1d1f]">{t('开启手机被控服务', 'Enable Mobile Host')}</div>
                <div className="text-[11px] text-[#6e6e73]">
                  {host.activeSessions > 0
                    ? t(`当前有 ${host.activeSessions} 台主控设备正在连接`, `${host.activeSessions} controller(s) connected`)
                    : t('随时可一键关闭，确保隐私安全', 'Turn off anytime to disconnect all controllers')}
                </div>
              </div>
            </div>
            <span className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors ${host.hosting ? 'bg-[#34c759]' : 'bg-slate-300'}`}>
              <input type="checkbox" checked={host.hosting} onChange={() => host.setHosting(!host.hosting)} className="sr-only" />
              <span className={`inline-block size-5 rounded-full bg-white shadow-sm transition-transform ${host.hosting ? 'translate-x-[22px]' : 'translate-x-[2px]'}`} />
            </span>
          </label>

          {/* Hero 9-Digit Connect Code Card */}
          <div className="rounded-2xl border border-slate-200/80 bg-white p-4 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <div>
                <div className="text-[11px] font-medium text-[#6e6e73]">{t('本机 9 位识别码（在电脑中控画布输入即可连接）', '9-digit Device ID (enter on PC Canvas)')}</div>
                <div className="font-mono text-[22px] font-bold tracking-[0.08em] text-[#1d1d1f] mt-0.5">
                  {formatConnectCode(host.identity.connectCode)}
                </div>
              </div>
              <button
                type="button"
                className="h-9 px-3.5 rounded-full bg-[#f5f5f7] hover:bg-[#e8e8ed] text-[#1d1d1f] font-medium inline-flex items-center gap-1.5 shrink-0"
                onClick={() => void copy('code', host.identity.connectCode)}
              >
                {copied === 'code' ? <Check size={13} className="text-emerald-600" /> : <Copy size={13} />}
                {copied === 'code' ? t('已复制', 'Copied') : t('复制', 'Copy')}
              </button>
            </div>

            <div className="flex items-center justify-between pt-2.5 border-t border-slate-100">
              <div className="flex items-center gap-2">
                <span className="text-[11.5px] text-[#6e6e73]">{t('访问验证码', 'Access PIN')}</span>
                <span className="font-mono text-[13px] font-semibold text-[#1d1d1f]">{showPin ? host.identity.pin : '••••••'}</span>
              </div>
              <div className="flex items-center gap-1">
                <button type="button" className="p-1.5 rounded-lg hover:bg-slate-100 text-slate-500" onClick={() => setShowPin(v => !v)}>
                  {showPin ? <EyeOff size={14} /> : <Eye size={14} />}
                </button>
                <button type="button" className="p-1.5 rounded-lg hover:bg-slate-100 text-slate-500" onClick={() => void copy('pin', host.identity.pin)}>
                  {copied === 'pin' ? <Check size={14} className="text-emerald-600" /> : <Copy size={14} />}
                </button>
              </div>
            </div>

            {host.relayConnected && host.publicShareUrl && (
              <div className="flex items-center justify-between gap-2 pt-2.5 border-t border-slate-100">
                <div className="min-w-0">
                  <div className="text-[11px] text-[#6e6e73]">{t('中控画布连接地址', 'Control Canvas address')}</div>
                  <div className="break-all select-all font-mono text-[11.5px]">{host.publicShareUrl}</div>
                </div>
                <button type="button" className="p-1.5 rounded-lg hover:bg-slate-100 text-slate-500"
                  aria-label={t('复制连接地址', 'Copy connection address')} onClick={() => void copy('address', host.publicShareUrl)}>
                  {copied === 'address' ? <Check size={14} className="text-emerald-600" /> : <Copy size={14} />}
                </button>
              </div>
            )}
            {host.hosting && host.screenCaptureAvailable && (
              <div className="flex items-center justify-between pt-2.5 border-t border-slate-100">
                <span className="text-[11.5px] text-[#6e6e73]">
                  {host.captureSource === 'screen'
                    ? t('正在共享整机系统屏幕', 'Sharing full system screen')
                    : t('尚未开启屏幕共享，电脑仅看到状态画面', 'Screen sharing is off')}
                </span>
                {host.captureSource === 'screen' ? (
                  <button
                    type="button"
                    className="h-7 px-3 rounded-full bg-slate-100 text-slate-600 font-medium text-[11px]"
                    onClick={() => void host.stopScreenCapture()}
                  >
                    {t('停止共享', 'Stop sharing')}
                  </button>
                ) : (
                  <button
                    type="button"
                    className="h-7 px-3 rounded-full bg-[#0071e3]/10 text-[#0071e3] font-medium text-[11px]"
                    onClick={() => void host.startScreenCapture()}
                  >
                    {t('开启屏幕共享', 'Share screen')}
                  </button>
                )}
              </div>
            )}
            {host.hosting && host.nativeCapture && host.nativeAccessibility === false && (
              <div className="flex items-center justify-between gap-2 pt-2.5 border-t border-slate-100">
                <span className="text-[11.5px] text-amber-700">
                  {t('需开启无障碍服务才能远程触控本机', 'Enable accessibility service for remote touch')}
                </span>
                <button
                  type="button"
                  className="h-7 px-3 rounded-full bg-amber-50 text-amber-700 font-medium text-[11px] shrink-0"
                  onClick={() => void host.openAccessibilitySettings()}
                >
                  {t('去开启', 'Enable')}
                </button>
              </div>
            )}
            {host.relayError && (
              <div role="alert" className="text-[11.5px] text-red-600 bg-red-50 rounded-xl px-3 py-2">
                {host.relayError}
                {host.registerNewDevice && (
                  <button type="button" className="block mt-2 font-medium underline" onClick={() => {
                    if (window.confirm(t(
                      '将更换中继设备 ID，保留 9 位识别码和访问验证码。电脑需重新添加本机，原设备套餐不会自动迁移。确认继续？',
                      'Change the relay device ID and keep the 9-digit code and PIN? Add this phone again on the PC. The previous plan will not transfer automatically.',
                    ))) host.registerNewDevice?.()
                  }}>
                    {t('按新设备注册', 'Register as new device')}
                  </button>
                )}
              </div>
            )}
          </div>

          {/* Trusted Controllers List */}
          <div className="space-y-2">
            <div className="font-semibold text-[12.5px] text-[#1d1d1f] flex items-center gap-1.5">
              <ShieldCheck size={14} className="text-emerald-600" />
              {t('已授权的主控电脑 / 设备', 'Authorized controllers')} ({host.trusted.length})
            </div>
            {host.trusted.length === 0 ? (
              <div className="text-[11.5px] text-[#8e8e93] py-4 text-center bg-[#f5f5f7]/70 rounded-2xl">
                {t('暂无已授权设备，同意连接后可设为长期免问', 'No authorized devices yet')}
              </div>
            ) : (
              host.trusted.map(peer => (
                <div key={peer.binding} className="flex items-center justify-between gap-2.5 rounded-2xl border border-slate-200/80 px-3 py-2.5">
                  <div className="flex items-center gap-2.5 min-w-0">
                    <DeviceIdentityBadge logo={peer.logo} color={peer.color} size={26} />
                    <div className="min-w-0">
                      <div className="font-semibold text-[12.5px] text-[#1d1d1f] truncate flex items-center gap-1">
                        {peer.device_kind === 'desktop' ? <Monitor size={12} className="opacity-60" /> : <Smartphone size={12} className="opacity-60" />}
                        {peer.label}
                      </div>
                      <div className="text-[10.5px] text-[#6e6e73]">
                        {peer.trust_mode === 'permanent' ? t('长期免问', 'Permanent') : t('仅本次', 'Session')}
                        {' · '}
                        {peer.control ? t('允许操控', 'Control') : t('仅观看', 'View only')}
                      </div>
                    </div>
                  </div>
                  <button
                    type="button"
                    className="p-2 rounded-xl text-slate-400 hover:text-red-600 hover:bg-red-50"
                    onClick={() => host.revokeTrusted(peer.binding)}
                  >
                    <Trash2 size={14} />
                  </button>
                </div>
              ))
            )}
          </div>

          {/* Collapsible Device Name & Cursor Style */}
          <div className="rounded-2xl border border-slate-200/80 overflow-hidden">
            <button
              type="button"
              onClick={() => setStyleOpen(v => !v)}
              className="w-full flex items-center justify-between px-4 py-2.5 text-[12px] font-medium text-[#6e6e73] hover:text-[#1d1d1f]"
            >
              <span>{t('手机名称与远程光标样式', 'Phone name & cursor appearance')}</span>
              <ChevronDown size={14} className={`transition-transform ${styleOpen ? 'rotate-180' : ''}`} />
            </button>
            {styleOpen && (
              <div className="px-4 pb-3.5 pt-1 space-y-2.5 border-t border-slate-100">
                <input
                  className="w-full h-9 px-3 rounded-xl bg-[#f5f5f7] text-xs text-[#1d1d1f] outline-none"
                  value={host.identity.deviceName}
                  onChange={e => host.updateIdentity({ deviceName: e.target.value })}
                  placeholder={t('设备名称', 'Device name')}
                />
                <div className="flex flex-wrap gap-1.5">
                  {DEVICE_LOGO_PRESETS.map(p => {
                    const active = host.identity.logo === p.id
                    return (
                      <button
                        key={p.id}
                        type="button"
                        onClick={() => host.updateIdentity({ logo: p.id })}
                        className={`h-7 px-2.5 rounded-lg border inline-flex items-center gap-1 ${
                          active ? 'border-[#0071e3] bg-[#0071e3]/8 text-[#1d1d1f] font-medium' : 'border-slate-200 text-slate-600'
                        }`}
                      >
                        <DeviceLogoGlyph logo={p.id} size={12} color={active ? host.identity.color : '#64748b'} />
                        {p.label}
                      </button>
                    )
                  })}
                </div>
                <div className="flex flex-wrap items-center gap-2 pt-0.5">
                  {DEVICE_COLOR_PRESETS.map(c => (
                    <button
                      key={c.hex}
                      type="button"
                      title={c.name}
                      onClick={() => host.updateIdentity({ color: c.hex })}
                      className={`size-5 rounded-full border-2 ${host.identity.color === c.hex ? 'border-slate-900 scale-110' : 'border-white'}`}
                      style={{ backgroundColor: c.hex }}
                    />
                  ))}
                </div>
              </div>
            )}
          </div>

          {/* Collapsible Cloud Relay Configuration */}
          <div className="rounded-2xl border border-slate-200/80 overflow-hidden">
            <button
              type="button"
              onClick={() => setAdvancedOpen(v => !v)}
              className="w-full flex items-center justify-between px-4 py-2.5 text-[12px] font-medium text-[#6e6e73] hover:text-[#1d1d1f]"
            >
              <span>{t('云中继配置（跨网直连必填）', 'Cloud relay settings')}</span>
              <ChevronDown size={14} className={`transition-transform ${advancedOpen ? 'rotate-180' : ''}`} />
            </button>
            {advancedOpen && (
              <div className="px-4 pb-3.5 pt-1 space-y-2 border-t border-slate-100">
                <input
                  className="w-full h-9 px-3 rounded-xl bg-[#f5f5f7] font-mono text-xs text-[#1d1d1f] outline-none"
                  placeholder={t('云中继地址，如 wss://relay.example.com/ws/device', 'Cloud relay URL')}
                  key={host.identity.relayUrl}
                  defaultValue={host.identity.relayUrl}
                  onKeyDown={e => { if (e.key === 'Enter') e.currentTarget.blur() }}
                  onBlur={e => {
                    // Never send the saved secret to a partially typed domain.
                    const relayUrl = e.currentTarget.value.trim()
                    if (relayUrl !== host.identity.relayUrl) host.updateIdentity({ relayUrl })
                  }}
                />
                <input
                  type="password"
                  className="w-full h-9 px-3 rounded-xl bg-[#f5f5f7] font-mono text-xs text-[#1d1d1f] outline-none"
                  placeholder={t('中继密钥（可选）', 'Relay secret (optional)')}
                  value={host.identity.relaySecret}
                  onChange={e => host.updateIdentity({ relaySecret: e.target.value })}
                />
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}
