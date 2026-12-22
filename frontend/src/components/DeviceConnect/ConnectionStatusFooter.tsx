import React from 'react'
import {
  BellRing,
  ChevronDown,
  ExternalLink,
  Globe2,
  KeyRound,
  LoaderCircle,
  Settings2,
  Sparkles,
  Wifi,
} from 'lucide-react'
import type { ShareStatus } from '../../api/remote'
import type { MobileInfo } from '../../types'
import { t } from '../../locale'

interface Props {
  info: MobileInfo
  share?: ShareStatus
  endpoint: string
  useLan: boolean
  online: boolean
  relayConnected: boolean
  relayConnecting: boolean
  diagnostic?: string
  manual: boolean
  working: string
  licenseOpen: boolean
  licenseKey: string
  licenseMsg: string
  onToggleManual: () => void
  onToggleLicense: () => void
  onLicenseKeyChange: (val: string) => void
  onActivateLicense: () => void
  onOpenSettings: () => void
  onTestAssist: () => void
}

export const ConnectionStatusFooter: React.FC<Props> = ({
  info,
  share,
  endpoint,
  useLan,
  online,
  relayConnected,
  relayConnecting,
  diagnostic,
  manual,
  working,
  licenseOpen,
  licenseKey,
  licenseMsg,
  onToggleManual,
  onToggleLicense,
  onLicenseKeyChange,
  onActivateLicense,
  onOpenSettings,
  onTestAssist,
}) => {
  const relayLic = info.relay?.relay_license
  const relayQuota = info.relay?.relay_quota
  const tierLabel = relayLic?.active
    ? relayLic.tier === 'ultra' ? 'Ultra 尊享版' : 'Pro 极速版'
    : t('免费版', 'Free')
  const usedMb = relayQuota ? Math.round(relayQuota.used_bytes / 1048576) : 0
  const limitMb = relayQuota && relayQuota.limit_bytes > 0 ? Math.round(relayQuota.limit_bytes / 1048576) : 0

  const netTitle = useLan
    ? t('同一 Wi-Fi 直连', 'Same Wi-Fi')
    : relayConnected
      ? t('Runfold 云中继已就绪', 'Cloud relay ready')
      : online
        ? t('公网连接已就绪', 'Public route ready')
        : relayConnecting
          ? t('正在连接云中继…', 'Connecting relay…')
          : t('云中继未连接', 'Cloud relay offline')

  return (
    <footer className="dc-footer-wrap">
      <div className="dc-footer-bar">
        <div className="dc-net-pill" data-online={online && !useLan} data-lan={useLan}>
          {useLan ? <Wifi size={14} /> : relayConnecting ? <LoaderCircle size={14} className="rp-spin" /> : <Globe2 size={14} />}
          <span className="dc-net-title">{netTitle}</span>
          <button
            type="button"
            className="dc-details-btn"
            aria-label={t('网络详情', 'Network details')}
            aria-expanded={manual}
            onClick={onToggleManual}
          >
            <span>{t('详情', 'Details')}</span>
            <ChevronDown size={13} />
          </button>
        </div>

        {info.relay?.connected && (
          <div className="dc-quota-inline rp-license-row">
            <KeyRound size={13} className="dc-quota-ico" />
            <strong className="dc-tier-tag">
              {tierLabel}
              {relayLic?.active && relayLic.days_left > 0 && relayLic.days_left < 9000
                ? ` · 剩 ${relayLic.days_left} 天`
                : ''}
            </strong>
            {relayQuota && (
              <span className="dc-quota-num">
                {usedMb}{limitMb > 0 ? ` / ${limitMb}` : ''} MB
              </span>
            )}
            {limitMb > 0 && (
              <progress
                className="dc-quota-bar"
                aria-label={t('本月中继流量', 'Monthly relay traffic')}
                value={usedMb}
                max={limitMb}
              />
            )}
            <button
              type="button"
              className="dc-text-btn dc-license-toggle"
              disabled={!!working}
              onClick={onToggleLicense}
            >
              <Sparkles size={12} />
              <span>{licenseOpen ? t('收起', 'Close') : relayLic?.active ? t('续费/换绑', 'Renew') : t('卡密升级 Pro', 'Activate key')}</span>
            </button>
          </div>
        )}
      </div>

      {licenseMsg && <div className="dc-banner-ok">{licenseMsg}</div>}

      {licenseOpen && info.relay?.connected && (
        <div className="dc-license-drawer">
          <input
            value={licenseKey}
            onChange={e => onLicenseKeyChange(e.target.value)}
            aria-label={t('卡密', 'License key')}
            placeholder="RF-PRO-XXXX-XXXX-XXXX"
            onKeyDown={e => { if (e.key === 'Enter') onActivateLicense() }}
          />
          <button
            type="button"
            className="dc-btn-primary"
            disabled={!!working || !licenseKey.trim()}
            onClick={onActivateLicense}
          >
            {working === 'license' ? t('激活中…', 'Activating…') : t('立即激活', 'Activate')}
          </button>
        </div>
      )}

      {diagnostic && (!useLan || manual) && (
        <div role="status" className="dc-banner-warn rp-diagnostic">
          <span>{diagnostic}</span>
        </div>
      )}

      {manual && (
        <div className="dc-details-drawer">
          {endpoint && (
            <div className="dc-url-field">
              <input
                readOnly
                aria-label={t('配对链接', 'Connection URL')}
                onFocus={e => e.target.select()}
                value={endpoint}
              />
            </div>
          )}
          <div className="dc-details-links">
            <span className="dc-details-note">
              {relayConnected
                ? (share?.turn ? t('已启用广州 TURN 极速专线中继（Pro）', 'Pro TURN relay active') : t('已连接云中继，支持跨网直连。', 'Cloud relay active.'))
                : t('局域网直连模式下请确保两端在同一 Wi-Fi', 'Ensure both devices share the same Wi-Fi.')}
            </span>
            <div className="dc-details-actions">
              <button type="button" onClick={onOpenSettings}>
                <Settings2 size={13} />{t('远程与通知', 'Network settings')}
              </button>
              <button type="button" disabled={!!working} onClick={onTestAssist}>
                <BellRing size={13} />{t('测试协助', 'Test request')}
              </button>
              <a href="/mobile" target="_blank" rel="noreferrer">
                <ExternalLink size={13} />{t('预览手机端', 'Preview mobile')}
              </a>
            </div>
          </div>
        </div>
      )}
    </footer>
  )
}
