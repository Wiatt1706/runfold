import * as Dialog from '@radix-ui/react-dialog'
import { useEffect, useRef, useState } from 'react'
import { Monitor, X } from 'lucide-react'
import { api } from '../api/client'
import { localShare, redeemLicense, type PairedDeviceInfo, type ShareStatus } from '../api/remote'
import { t } from '../locale'
import type { MobileInfo } from '../types'
import { DeviceIdentityBadge } from './ui/DeviceIdentityMark'
import { AuthorizedDevicesPanel } from './DeviceConnect/AuthorizedDevicesPanel'
import { ConnectCredentialRail } from './DeviceConnect/ConnectCredentialRail'
import { ConnectionStatusFooter } from './DeviceConnect/ConnectionStatusFooter'
import { PendingApprovalStack } from './DeviceConnect/PendingApprovalStack'
import type {
  ConnectRouteMode,
  PendingPolicyDraft,
  PerformShareAction,
  ShareActionOptions,
  TrustDurationMode,
} from './DeviceConnect/types'
import './desktop-share.css'

type Props = {
  initial: MobileInfo
  close: () => void
  settings: () => void
  refresh: () => void
  test: () => Promise<void>
}

function stripPinAndGrant(rawUrl: string, deviceName?: string): string {
  if (!rawUrl) return ''
  try {
    const u = new URL(rawUrl)
    if (!['http:', 'https:'].includes(u.protocol) || u.username || u.password) return ''
    const name = deviceName || u.searchParams.get('name')
    u.search = ''
    u.hash = ''
    if (name) u.searchParams.set('name', name)
    return u.toString()
  } catch {
    return ''
  }
}

export function DesktopShare({ initial, close, settings, refresh, test }: Props) {
  const [info, setInfo] = useState(initial)
  const [share, setShare] = useState<ShareStatus>()
  const [working, setWorking] = useState('')
  const [error, setError] = useState('')
  const [syncError, setSyncError] = useState('')
  const [copied, setCopied] = useState('')
  const [showPin, setShowPin] = useState(false)
  const [manual, setManual] = useState(false)
  const [route, setRoute] = useState<ConnectRouteMode>('auto')
  const [retry, setRetry] = useState(0)
  const [licenseOpen, setLicenseOpen] = useState(false)
  const [licenseKey, setLicenseKey] = useState('')
  const [licenseMsg, setLicenseMsg] = useState('')
  const [pendingPolicies, setPendingPolicies] = useState<Record<string, PendingPolicyDraft>>({})
  const copyTimer = useRef<number>()
  useEffect(() => () => clearTimeout(copyTimer.current), [])

  useEffect(() => {
    if (working) return
    let closed = false
    let timer: number
    async function sync() {
      let delay = 1500
      try {
        const [state, network] = await Promise.all([localShare(), api.mobileInfo(AbortSignal.timeout(8000))])
        if (closed) return
        if (state.pending_pairs?.length || (network.relay?.running && !network.relay.connected)) delay = 1000
        else if (state.busy) delay = 2000
        else delay = 2500
        setInfo(network)
        setShare(state)
        setSyncError('')
      } catch (e: any) {
        if (!closed) {
          setSyncError(
            e.status === 403
              ? t('请在这台电脑上通过 127.0.0.1 打开工作台，再管理授权。', 'Open Studio on this PC at 127.0.0.1 to manage access.')
              : t('暂时无法获取设备状态，请检查电脑服务。', 'Cannot reach the PC service.'),
          )
        }
      }
      if (!closed) timer = window.setTimeout(sync, delay)
    }
    void sync()
    return () => { closed = true; clearTimeout(timer) }
  }, [working, retry])

  const paired = !!share?.paired
  const live = !!share?.busy
  const relayConnected = !!info.relay?.connected
  const diagnostic = !relayConnected ? info.relay?.error : undefined
  const relayConnecting = !!info.relay?.running && !relayConnected && !diagnostic
  const publicRoute = info.access_mode === 'tunnel' || info.access_mode === 'custom_public'
  const online = publicRoute || (relayConnected && !!info.access_mode && info.access_mode !== 'lan')
  const localUrl = info.lan_url || (!info.access_mode || info.access_mode === 'lan' ? info.mobile_url : '')
  const useLan = !!localUrl && (route === 'lan' || (route === 'auto' && !online))
  const rights = paired ? share : share?.pair_defaults
  const { direct = true, keyboard = true, clipboard = true, shortcuts = keyboard } = rights || {}
  const rightsSummary = [
    direct ? t('主动控制', 'Direct access') : t('仅流程协助', 'Assistance only'),
    keyboard && t('键盘', 'Keyboard'),
    clipboard && t('剪贴板与文件', 'Clipboard & files'),
  ].filter(Boolean).join(' · ')

  const rawEndpoint = !share || (!useLan && !online) ? '' : (useLan ? localUrl : info.mobile_url)
  const endpoint = stripPinAndGrant(rawEndpoint, info.device_name)
  const host = info.device_name || info.primary_ip || t('当前电脑', 'This PC')
  const devices = share?.devices || []
  const pendingPairs = share?.pending_pairs || []
  const deviceCount = share?.device_count ?? devices.length
  const activeSessions = share?.active_sessions || (live ? 1 : 0)
  const connectCode = share?.connect_code || info.connect_code || ''
  const deviceLogo = share?.device_logo || info.device_logo || 'fold'
  const deviceColor = share?.device_color || info.device_color || '#365ce5'

  const stateLabel = live
    ? t(`${activeSessions} 台在线 · 共 ${deviceCount} 台`, `${activeSessions} live · ${deviceCount} total`)
    : paired
      ? t(`已授权 ${deviceCount} 台`, `${deviceCount} paired`)
      : t('暂无设备', 'No devices')

  async function activateLicense() {
    const code = licenseKey.trim()
    if (!code) return
    setWorking('license')
    setError('')
    setLicenseMsg('')
    try {
      const res = await redeemLicense(code)
      setLicenseKey('')
      setLicenseOpen(false)
      setLicenseMsg(
        t(
          `已激活 ${res.license?.tier === 'ultra' ? 'Ultra 尊享版' : 'Pro 极速版'}（剩余 ${res.license?.days_left || 0} 天）`,
          `Activated ${res.license?.tier || 'pro'} (${res.license?.days_left || 0}d left)`,
        ),
      )
      setInfo(await api.mobileInfo(AbortSignal.timeout(8000)))
    } catch (e: any) {
      setError(e.message || t('卡密激活失败', 'Activation failed'))
    } finally {
      setWorking('')
    }
  }

  const perform: PerformShareAction = async (key, opts?: ShareActionOptions) => {
    setWorking(key)
    setError('')
    try {
      if (key === 'test') {
        await test()
      } else {
        const extra =
          opts && (opts.control !== undefined || opts.trust_mode !== undefined || opts.ttl_hours !== undefined)
            ? { control: opts.control, trust_mode: opts.trust_mode, ttl_hours: opts.ttl_hours }
            : undefined
        const state = await localShare(
          key,
          opts?.keyboard ?? keyboard,
          opts?.direct ?? direct,
          opts?.binding ?? share?.binding ?? '',
          opts?.shortcuts ?? opts?.keyboard ?? shortcuts,
          opts?.clipboard ?? clipboard,
          opts?.pendingId ?? '',
          extra,
        )
        setShare(state)
        refresh()
      }
    } catch (e: any) {
      setError(e.status === 403 ? t('授权请求被拒绝。请通过本机地址重新打开工作台。', 'Please reopen Studio locally.') : e.message)
    } finally {
      setWorking('')
    }
  }

  function policyFor(pendingId: string, wantPermanent = true): PendingPolicyDraft {
    return (
      pendingPolicies[pendingId] || {
        trust_mode: wantPermanent ? 'permanent' : 'session',
        control: true,
        keyboard,
        clipboard,
      }
    )
  }

  function setPolicy(pendingId: string, patch: Partial<PendingPolicyDraft>) {
    setPendingPolicies(prev => ({ ...prev, [pendingId]: { ...policyFor(pendingId), ...patch } }))
  }

  function toggleDeviceField(dev: PairedDeviceInfo, patch: Partial<PairedDeviceInfo>) {
    const nextControl = patch.control ?? dev.control !== false
    const nextKeyboard = patch.keyboard ?? dev.keyboard !== false
    const nextTrust = (patch.trust_mode ?? dev.trust_mode ?? 'permanent') as TrustDurationMode
    void perform('update_device', {
      binding: dev.binding,
      direct: patch.direct ?? dev.direct,
      control: nextControl,
      keyboard: nextKeyboard,
      shortcuts: nextKeyboard,
      clipboard: patch.clipboard ?? dev.clipboard !== false,
      trust_mode: nextTrust,
      ttl_hours: nextTrust === 'timed' ? 24 : 0,
    })
  }

  async function copy(key: string, value: string) {
    try {
      await navigator.clipboard.writeText(value)
      setCopied(key)
      clearTimeout(copyTimer.current)
      copyTimer.current = window.setTimeout(() => setCopied(''), 2000)
    } catch {
      setManual(true)
      setError(t('请手动选中并复制。', 'Select the text to copy.'))
    }
  }

  return (
    <Dialog.Root open onOpenChange={v => { if (!v) close() }}>
      <Dialog.Portal>
        <Dialog.Overlay className="dc-overlay rp-overlay" />
        <Dialog.Content
          className="dc-dialog rp-dialog"
          onOpenAutoFocus={e => {
            e.preventDefault()
            if (e.currentTarget) (e.currentTarget as HTMLElement).focus()
          }}
        >
          {/* Minimalist Architectural Header */}
          <header className="dc-header">
            <DeviceIdentityBadge logo={deviceLogo} color={deviceColor} size={36} />
            <div className="dc-head-copy">
              <div className="dc-head-title-row">
                <Dialog.Title>{t('远程互联与授权', 'Remote access')}</Dialog.Title>
                {live && (
                  <span className="dc-live-chip">
                    <span className="dc-live-dot" />
                    {t(`${activeSessions} 台接入中`, `${activeSessions} live`)}
                  </span>
                )}
              </div>
              <Dialog.Description>
                <Monitor size={12} />
                <span>{host}</span>
              </Dialog.Description>
            </div>
            <Dialog.Close aria-label={t('关闭', 'Close')} className="dc-close-btn">
              <X size={18} />
            </Dialog.Close>
          </header>

          {/* Main Scrollable Content Grid */}
          <div className="dc-body rp-scroll">
            <PendingApprovalStack
              pendingPairs={pendingPairs}
              working={working}
              getPolicy={policyFor}
              setPolicy={setPolicy}
              onPerform={perform}
            />

            <div className="dc-grid">
              <ConnectCredentialRail
                connectCode={connectCode}
                deviceLogo={deviceLogo}
                deviceColor={deviceColor}
                endpoint={endpoint}
                localUrl={localUrl}
                useLan={useLan}
                paired={paired}
                relayConnecting={relayConnecting}
                diagnostic={diagnostic}
                mobilePin={info.mobile_pin}
                showPin={showPin}
                copied={copied}
                onRouteChange={setRoute}
                onCopy={(k, v) => void copy(k, v)}
                onTogglePin={() => setShowPin(v => !v)}
              />

              <AuthorizedDevicesPanel
                share={share}
                devices={devices}
                paired={paired}
                live={live}
                working={working}
                syncError={syncError}
                direct={direct}
                keyboard={keyboard}
                clipboard={clipboard}
                rightsSummary={rightsSummary}
                stateLabel={stateLabel}
                onPerform={perform}
                onUpdateDevice={toggleDeviceField}
                onRetry={() => setRetry(v => v + 1)}
              />
            </div>

            {(error || syncError) && (
              <p className="dc-error-bar" role="alert">
                {error || syncError}
              </p>
            )}
          </div>

          {/* Unified Architectural Status & Quota Footer */}
          <ConnectionStatusFooter
            info={info}
            share={share}
            endpoint={endpoint}
            useLan={useLan}
            online={online}
            relayConnected={relayConnected}
            relayConnecting={relayConnecting}
            diagnostic={diagnostic}
            manual={manual}
            working={working}
            licenseOpen={licenseOpen}
            licenseKey={licenseKey}
            licenseMsg={licenseMsg}
            onToggleManual={() => setManual(v => !v)}
            onToggleLicense={() => setLicenseOpen(v => !v)}
            onLicenseKeyChange={setLicenseKey}
            onActivateLicense={() => void activateLicense()}
            onOpenSettings={settings}
            onTestAssist={() => void perform('test')}
          />
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
