import React from 'react'
import { QRCodeSVG } from 'qrcode.react'
import {
  Check,
  Copy,
  ExternalLink,
  Globe2,
  KeyRound,
  Link2,
  LoaderCircle,
  QrCode,
  Smartphone,
  Wifi,
} from 'lucide-react'
import { t } from '../../locale'
import { DeviceIdentityBadge, formatConnectCode } from '../ui/DeviceIdentityMark'
import type { ConnectRouteMode } from './types'

interface Props {
  connectCode: string
  deviceLogo: string
  deviceColor: string
  endpoint: string
  localUrl: string
  useLan: boolean
  paired: boolean
  relayConnecting: boolean
  diagnostic?: string
  mobilePin?: string
  showPin: boolean
  copied: string
  onRouteChange: (route: ConnectRouteMode) => void
  onCopy: (key: string, value: string) => void
  onTogglePin: () => void
}

/**
 * Extensible left credential & pairing entry rail.
 * Unifies the 9-digit Sunlogin ID, network channel tabs, fixed QR, link & PIN into one calm surface.
 */
export const ConnectCredentialRail: React.FC<Props> = ({
  connectCode,
  deviceLogo,
  deviceColor,
  endpoint,
  localUrl,
  useLan,
  paired,
  relayConnecting,
  diagnostic,
  mobilePin,
  showPin,
  copied,
  onRouteChange,
  onCopy,
  onTogglePin,
}) => {
  return (
    <aside className="dc-rail" aria-label={t('本机接入凭据', 'Device access credentials')}>
      {connectCode && (
        <div className="dc-id-card">
          <div className="dc-id-head">
            <span className="dc-id-label">{t('本机识别码', 'Device ID')}</span>
            <button
              type="button"
              className="dc-ghost-btn"
              onClick={() => onCopy('code', connectCode)}
              aria-label={t('复制识别码', 'Copy ID')}
            >
              {copied === 'code' ? <Check size={13} /> : <Copy size={13} />}
              <span>{copied === 'code' ? t('已复制', 'Copied') : t('复制', 'Copy')}</span>
            </button>
          </div>
          <div className="dc-id-row">
            <DeviceIdentityBadge logo={deviceLogo} color={deviceColor} size={26} />
            <strong className="dc-id-digits">{formatConnectCode(connectCode)}</strong>
          </div>
        </div>
      )}

      <div className="dc-channel-box">
        <div className="dc-seg" role="group" aria-label={t('选择二维码网络', 'Connection route')}>
          <button
            type="button"
            aria-label={t('同一 Wi-Fi 直连', 'Same Wi-Fi')}
            aria-pressed={useLan}
            disabled={!localUrl}
            onClick={() => onRouteChange('lan')}
          >
            <Wifi size={14} />
            <span>{t('同一 Wi-Fi', 'Same Wi-Fi')}</span>
          </button>
          <button
            type="button"
            aria-label={t('云中继（4G/5G/异地）', 'Cloud relay')}
            aria-pressed={!useLan}
            onClick={() => onRouteChange('remote')}
          >
            <Globe2 size={14} />
            <span>{t('云中继', 'Cloud relay')}</span>
          </button>
        </div>

        <div className="dc-qr-stage rp-qr">
          {endpoint ? (
            <QRCodeSVG
              size={164}
              level="M"
              fgColor="#0f172a"
              title={t('电脑固定连接二维码', 'Connection QR')}
              value={endpoint}
            />
          ) : (
            <div className="dc-qr-wait rp-wait" role="status">
              {relayConnecting ? <LoaderCircle className="rp-spin" size={24} /> : <QrCode size={38} />}
              <strong>
                {diagnostic
                  ? t('云中继连接失败', 'Relay offline')
                  : relayConnecting
                    ? t('正在连接云中继…', 'Connecting relay…')
                    : t('等待网络就绪…', 'Waiting for network…')}
              </strong>
              <small>
                {relayConnecting ? t('正在建立跨网通道', 'Establishing relay tunnel') : t('可先切换同一 Wi-Fi', 'Switch to Same Wi-Fi')}
              </small>
            </div>
          )}
        </div>

        <div className="dc-rail-actions">
          {endpoint && (
            <button type="button" className="dc-text-btn" onClick={() => onCopy('url', endpoint)}>
              {copied === 'url' ? <Check size={14} /> : <Link2 size={14} />}
              <span>{copied === 'url' ? t('已复制', 'Copied') : t('复制固定连接', 'Copy link')}</span>
            </button>
          )}
          {endpoint && mobilePin && (
            <button
              type="button"
              className="dc-text-btn"
              aria-pressed={showPin}
              onClick={onTogglePin}
            >
              <KeyRound size={13} />
              <span>{showPin ? t('隐藏口令', 'Hide PIN') : t('查看口令', 'Show PIN')}</span>
            </button>
          )}
          {!paired && !endpoint && (
            <a className="dc-text-btn" href="https://runfold.top/#download" target="_blank" rel="noreferrer">
              <Smartphone size={13} />
              <span>{t('下载 Runfold 安卓版', 'Get Runfold for Android')}</span>
              <ExternalLink size={11} />
            </a>
          )}
        </div>

        {endpoint && (
          showPin && mobilePin ? (
            <div className="dc-pin-reveal">
              <small>{t('访问验证码', 'Access PIN')}</small>
              <output className="rp-pin" aria-live="polite">{mobilePin}</output>
            </div>
          ) : (
            <p className="dc-rail-hint">
              {t('手机扫码或电脑输入识别码即可互联，首次确认后支持长期免问。', 'Scan with Runfold mobile or enter the 9-digit ID from any PC.')}
            </p>
          )
        )}
      </div>
    </aside>
  )
}
