import React, { useMemo, useState } from 'react'
import {
  ChevronDown,
  ClipboardCopy,
  Keyboard,
  Monitor,
  MousePointer2,
  Search,
  ShieldCheck,
  SlidersHorizontal,
  Smartphone,
  Trash2,
  Unplug,
} from 'lucide-react'
import type { PairedDeviceInfo, ShareStatus } from '../../api/remote'
import { t } from '../../locale'
import { DeviceIdentityBadge } from '../ui/DeviceIdentityMark'
import type { PerformShareAction, UpdateDeviceField } from './types'

interface Props {
  share?: ShareStatus
  devices: PairedDeviceInfo[]
  paired: boolean
  live: boolean
  working: string
  syncError: string
  direct: boolean
  keyboard: boolean
  clipboard: boolean
  rightsSummary: string
  stateLabel: string
  onPerform: PerformShareAction
  onUpdateDevice: UpdateDeviceField
  onRetry: () => void
}

function DefaultPermissionSwitch({
  icon: Icon,
  title,
  hint,
  on,
  locked,
  change,
}: {
  icon: typeof Keyboard
  title: string
  hint: string
  on: boolean
  locked: boolean
  change: (v: boolean) => void
}) {
  return (
    <button
      type="button"
      className="dc-perm-row rp-permission"
      role="switch"
      aria-checked={on}
      disabled={locked}
      onClick={() => change(!on)}
      aria-label={title}
    >
      <Icon size={16} className="dc-perm-ico" />
      <span className="dc-perm-text">
        <strong>{title}</strong>
        <small>{hint}</small>
      </span>
      <span className="dc-switch rp-switch" aria-hidden="true" />
    </button>
  )
}

export const AuthorizedDevicesPanel: React.FC<Props> = ({
  share,
  devices,
  paired,
  live,
  working,
  syncError,
  direct,
  keyboard,
  clipboard,
  rightsSummary,
  stateLabel,
  onPerform,
  onUpdateDevice,
  onRetry,
}) => {
  const [expandedDevice, setExpandedDevice] = useState('')
  const [search, setSearch] = useState('')

  const visibleDevices = useMemo(() => {
    const q = search.trim().toLowerCase()
    if (!q) return devices
    return devices.filter(d =>
      `${d.label || ''} ${d.binding || ''}`.toLowerCase().includes(q),
    )
  }, [devices, search])

  return (
    <section className="dc-devices-pane" aria-label={t('已授权设备与权限管理', 'Authorized devices and permissions')}>
      <div className="dc-section-head">
        <div className="dc-section-title">
          <h3>{t('已授权设备', 'Authorized devices')}</h3>
          <span className="dc-pill-status" data-active={live || paired} data-live={live}>
            {stateLabel}
          </span>
        </div>
        {devices.length > 4 && (
          <div className="dc-search">
            <Search size={12} />
            <input
              aria-label={t('筛选设备', 'Filter devices')}
              placeholder={t('筛选…', 'Filter…')}
              value={search}
              onChange={e => setSearch(e.target.value)}
            />
          </div>
        )}
      </div>

      {devices.length > 0 ? (
        <div className="dc-device-table">
          {visibleDevices.map(dev => {
            const bid = String(dev.binding || '')
            const shortId = bid ? bid.slice(-6) : '------'
            const isExpanded = expandedDevice === bid
            const trustTag =
              dev.trust_mode === 'session'
                ? t('仅本次', 'Session')
                : dev.trust_mode === 'timed'
                  ? t('限时', 'Timed')
                  : t('长期免问', 'Permanent')
            return (
              <div key={bid || dev.label} className="dc-device-item" data-online={!!dev.online}>
                <div className="dc-device-row rp-device-row">
                  <div className="dc-device-avatar">
                    <DeviceIdentityBadge logo={dev.logo} color={dev.color} size={28} />
                    {dev.online && <span className="dc-avatar-live" aria-label={t('在线', 'Live')} />}
                  </div>
                  <div className="dc-device-meta">
                    <div className="dc-device-name-line">
                      {dev.device_kind === 'desktop'
                        ? <Monitor size={12} className="dc-kind-ico" />
                        : <Smartphone size={12} className="dc-kind-ico" />}
                      <strong className="dc-device-name" title={dev.label}>{dev.label}</strong>
                      <code className="dc-device-code">#{shortId}</code>
                    </div>
                    <div className="dc-device-sub" data-online={!!dev.online}>
                      {dev.online ? t('实时连接中', 'Live now') : t('已授权', 'Trusted')}
                      {' · '}
                      {trustTag}
                      {dev.control === false ? t(' · 仅观看', ' · View only') : ''}
                    </div>
                  </div>
                  <div className="dc-device-actions">
                    <button
                      type="button"
                      className="dc-row-btn"
                      data-active={isExpanded}
                      disabled={!!working}
                      aria-expanded={isExpanded}
                      onClick={() => setExpandedDevice(isExpanded ? '' : bid)}
                    >
                      <SlidersHorizontal size={12} />
                      <span>{t('权限', 'Rights')}</span>
                    </button>
                    {dev.online && (
                      <button
                        type="button"
                        className="dc-row-btn dc-row-warn"
                        disabled={!!working}
                        title={t('断开本次连接（保留长期信任）', 'Disconnect session (keep trust)')}
                        onClick={() => void onPerform('disconnect_device', { binding: bid })}
                      >
                        <Unplug size={12} />
                        <span>{t('断开', 'Drop')}</span>
                      </button>
                    )}
                    <button
                      type="button"
                      className="dc-row-btn dc-row-danger rp-device-del"
                      disabled={!!working}
                      title={t('解除该设备授权（立即断开并需重新授权）', 'Revoke device trust')}
                      aria-label={t('解除', 'Revoke') + ' ' + dev.label}
                      onClick={() => void onPerform('revoke_device', { binding: bid })}
                    >
                      <Trash2 size={12} />
                      <span>{t('解除', 'Revoke')}</span>
                    </button>
                  </div>
                </div>

                {isExpanded && (
                  <div className="dc-device-drawer">
                    <label className="dc-chip-check">
                      <input
                        type="checkbox"
                        checked={dev.trust_mode !== 'session'}
                        onChange={e => onUpdateDevice(dev, { trust_mode: e.target.checked ? 'permanent' : 'session' })}
                      />
                      <span>{t('长期持久信任', 'Permanent trust')}</span>
                    </label>
                    <label className="dc-chip-check">
                      <input
                        type="checkbox"
                        checked={dev.control !== false}
                        onChange={e => onUpdateDevice(dev, { control: e.target.checked })}
                      />
                      <span>{t('键鼠控制', 'Control')}</span>
                    </label>
                    <label className="dc-chip-check">
                      <input
                        type="checkbox"
                        checked={dev.keyboard !== false}
                        onChange={e => onUpdateDevice(dev, { keyboard: e.target.checked })}
                      />
                      <span>{t('键盘输入', 'Keyboard')}</span>
                    </label>
                    <label className="dc-chip-check">
                      <input
                        type="checkbox"
                        checked={dev.clipboard !== false}
                        onChange={e => onUpdateDevice(dev, { clipboard: e.target.checked })}
                      />
                      <span>{t('剪贴板/文件', 'Clipboard')}</span>
                    </label>
                  </div>
                )}
              </div>
            )
          })}
        </div>
      ) : (
        <div className="dc-empty-box">
          <ShieldCheck size={20} />
          <div>
            <strong>{t('尚未授权任何远端设备', 'No authorized devices yet')}</strong>
            <p>
              {t('用手机扫码或在另一台电脑输入左侧 9 位识别码即可接入。设为长期信任后，重启或更新均免重复确认。',
                'Scan the QR or enter the 9-digit ID from another PC or phone. Permanent trust survives restarts until revoked.')}
            </p>
          </div>
        </div>
      )}

      {/* Collapsible Default Permissions Policy */}
      <details className="dc-policy-box rp-rights">
        <summary>
          <ShieldCheck size={15} className="dc-policy-ico" />
          <span className="dc-policy-copy">
            <strong>{t('新设备默认权限', 'Default permissions')}</strong>
            <small>{rightsSummary}</small>
          </span>
          <ChevronDown size={15} className="dc-policy-chev" />
        </summary>
        <div className="dc-policy-body">
          <DefaultPermissionSwitch
            icon={MousePointer2}
            title={t('主动控制', 'Direct access')}
            hint={direct ? t('连接电脑后默认即可直接控制', 'Control anytime after pairing') : t('仅在流程请求协助时接管', 'Only assist a paused run')}
            on={direct}
            change={v => void onPerform('permissions', { direct: v })}
            locked={!share || live || !!working}
          />
          <DefaultPermissionSwitch
            icon={Keyboard}
            title={t('键盘输入', 'Keyboard')}
            hint={t('文字和 Win、Ctrl、Shift、Alt 组合键', 'Text and Win, Ctrl, Shift, Alt shortcuts')}
            on={keyboard}
            change={v => void onPerform('permissions', { keyboard: v })}
            locked={!share || live || !!working}
          />
          <DefaultPermissionSwitch
            icon={ClipboardCopy}
            title={t('剪贴板与文件互传', 'Clipboard & file transfer')}
            hint={t('远控期间自动双向同步文字，并支持图片和文件互传', 'Sync copied text and transfer images or files')}
            on={clipboard}
            change={v => void onPerform('permissions', { clipboard: v })}
            locked={!share || live || !!working}
          />
        </div>
      </details>

      {/* Bottom Fleet Controls + Safety Line */}
      <div className="dc-fleet-footer">
        <small className="dc-hotkey-hint">
          <ShieldCheck size={13} />
          <span>
            {share?.hotkey
              ? `${t('急停并撤销', 'Stop & revoke')} · ${share.hotkey.replace(/\+/g, ' + ').toUpperCase()}`
              : t('断开仅结束画面，解除授权后需重新验证', 'Disconnect ends view only; revoke requires re-approval')}
          </span>
        </small>
        <div className="dc-fleet-btns">
          {syncError ? (
            <button type="button" className="dc-btn-subtle" onClick={onRetry}>
              {t('重新检查', 'Retry')}
            </button>
          ) : (
            <>
              {live && (
                <button
                  type="button"
                  className="dc-btn-primary"
                  disabled={!!working}
                  onClick={() => void onPerform('disconnect')}
                >
                  <Unplug size={13} />
                  <span>{t('断开全部连接', 'Disconnect all')}</span>
                </button>
              )}
              {paired && (
                <button
                  type="button"
                  className="dc-btn-ghost-danger"
                  disabled={!!working}
                  onClick={() => void onPerform('revoke')}
                >
                  {t('清空全部授权', 'Revoke all')}
                </button>
              )}
            </>
          )}
        </div>
      </div>
    </section>
  )
}
