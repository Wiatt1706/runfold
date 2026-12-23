import React, { useCallback, useEffect, useState } from 'react'
import { ChevronDown, ClipboardPaste, Download, QrCode, Server, Trash2, Wifi, X } from 'lucide-react'
import { switchLanguage, t as tr } from '../../locale'
import { takeInvitation, type SavedPCHost } from '../../api/client'
import { pairDevice, pollPair, requestPair, saveApprovedDevice, withdrawPair } from '../../api/remote'
import { probeMobileHost } from '../../api/mobileProbe'
import { registerCompanionSW } from '../../utils/mobileNotify'
import { APP_VERSION, MOBILE_APP_VERSION } from '../../constants/release'
import { isCapacitorNative } from '../../runtime'
import {
  checkMobileAppUpdate,
  dismissVersion,
  getDismissedVersion,
  type MobileUpdateInfo,
} from '../../utils/appUpdater'
import { parsePairingString, readDesktopQr } from '../../utils/pairing'
import { QrScannerModal } from './QrScannerModal'
import { RunfoldIcon } from '../ui/BrandIcons'
import { loadMobileIdentity } from './useMobileHost'
import type { Toast } from './useDeviceActions'

const invitation=takeInvitation()
const launchPairing=invitation ? pairDevice(invitation,AbortSignal.timeout(16000))
  .then(()=>({ok:true,msg:'已绑定电脑，可直接使用远程桌面'}))
  .catch(e=>({ok:false,msg:e.message || '绑定失败，请重新扫码'})) : undefined
interface Props {
  hosts: SavedPCHost[]
  activeHostId?: string
  save: (hosts: SavedPCHost[]) => void
  select: (id: string) => void
  remove: (id: string) => void
  showToast: Toast
  onCode?: (code: string) => void
}

export function useConnections({hosts, activeHostId, save, select, remove, showToast, onCode}: Props) {
  const [showHostDrawer, setShowHostDrawer] = useState(false)
  const [hostName, setHostName] = useState('')
  const [hostUrl, setHostUrl] = useState('')
  const [hostPin, setHostPin] = useState('')
  const [pairMode, setPairMode] = useState<'url' | 'relay_code'>('url')
  const [relayDomain, setRelayDomain] = useState('')
  const [relayDevId, setRelayDevId] = useState('')
  const [testingHost, setTestingHost] = useState(false)
  const [pendingApproval, setPendingApproval] = useState<{ baseUrl: string; name: string; verifyCode: string } | null>(null)
  const [verifyPinInput, setVerifyPinInput] = useState('')
  const probing=React.useRef<AbortController>()
  useEffect(()=>()=>probing.current?.abort(),[])

  const detectPhoneLabel = () => {
    const ua = navigator.userAgent || ''
    if (/iPhone/i.test(ua)) return 'iPhone'
    if (/iPad/i.test(ua)) return 'iPad'
    if (/Android/i.test(ua)) return 'Android 手机'
    return '移动设备'
  }
  function closeHostDrawer(){
    cancelPairing()
    setShowHostDrawer(false)
  }
  const [pairError, setPairError] = useState('')
  const [mobileUpdate, setMobileUpdate] = useState<MobileUpdateInfo | null>(null)
  const [showUpdateModal, setShowUpdateModal] = useState(false)
  const [checkingUpdate, setCheckingUpdate] = useState(false)
  const [showQrScanner, setShowQrScanner] = useState(false)
  const [showAdvancedPair, setShowAdvancedPair] = useState(false)

  useEffect(()=>{
    let mounted=true
    launchPairing?.then(({msg,ok})=>{if(mounted)showToast(msg,ok)})
    return ()=>{mounted=false}
  },[showToast])

  const runMobileUpdateCheck = useCallback(
    async (manual = false) => {
      setCheckingUpdate(true)
      try {
        const res = await checkMobileAppUpdate()
        setMobileUpdate(res)
        if (res.hasUpdate && (manual || res.latestVersion !== getDismissedVersion())) {
          setShowUpdateModal(true)
        } else if (manual) {
          showToast(
            res.status === 'ok'
              ? `当前已是最新版 v${res.currentVersion}`
              : res.error || `当前版本 v${res.currentVersion}（暂未检测到新版本）`,
            true
          )
        }
      } finally {
        setCheckingUpdate(false)
      }
    },
    [showToast]
  )

  // Register PWA Service Worker + silent APK update check
  useEffect(() => {
    registerCompanionSW()
    const updT = setTimeout(() => {
      runMobileUpdateCheck(false)
    }, 2000)
    return () => clearTimeout(updT)
  }, [runMobileUpdateCheck])

  const connectWithRawString = async (rawStr: string, options: {
    name?: string; pin?: string; mode?: 'connect' | 'save' | 'authorize'
  } = {}) => {
    const { name: overrideName = '', pin = '', mode = 'connect' } = options
    if(readDesktopQr(rawStr)){
      setPairError('这是旧版桌面授权码，请扫描电脑「连接手机」中的连接二维码。')
      return
    }
    const parsed = parsePairingString(rawStr, overrideName)
    if (!parsed) {
      setPairError('未能识别配对内容，请扫描电脑端二维码或粘贴完整配对链接。')
      return
    }
    let finalPin = pin.trim() || parsed.pin
    const bind = !finalPin || mode === 'authorize' || !!parsed.grant
    setPairError('')

    if (mode !== 'save') {
      probing.current?.abort()
      const ctrl=new AbortController()
      probing.current=ctrl
      setTestingHost(true)
      try {
        // Only an explicit pairing action exchanges a PIN for a device key.
        // Manually adding a URL with a PIN still grants API access alone.
        if (bind && !parsed.grant) {
          const timeout = window.setTimeout(() => ctrl.abort('timeout'), 180_000)
          try {
            const mobId = loadMobileIdentity()
            const request = await requestPair(parsed.baseUrl, mobId.deviceName || detectPhoneLabel(), finalPin, ctrl.signal, {
              device_kind: 'mobile',
              logo: mobId.logo,
              color: mobId.color,
              want_permanent: true,
            })
            if (ctrl.signal.aborted) return
            let result: Awaited<ReturnType<typeof pollPair>> = request
            if (request.status === 'pending') {
              if (mode === 'authorize') throw new Error('连接口令不正确，请核对电脑端口令')
              const {pending_id, verify_code} = request
              if (!pending_id || !verify_code) throw new Error('电脑未返回有效的配对请求，请重试')
              ctrl.signal.addEventListener('abort', () => {
                void withdrawPair(parsed.baseUrl, pending_id).catch(() => {})
              }, { once: true })
              setPendingApproval({
                baseUrl: parsed.baseUrl,
                name: overrideName.trim() || parsed.name,
                verifyCode: verify_code,
              })
              while (result.status === 'pending') {
                await new Promise(r => setTimeout(r, 900))
                if (ctrl.signal.aborted) return
                result = await pollPair(parsed.baseUrl, pending_id, ctrl.signal)
                if (ctrl.signal.aborted) return
              }
            }
            if (result.status === 'rejected') throw new Error('电脑端已拒绝本次连接')
            if (result.status === 'expired') throw new Error('连接请求已超时，请重新扫码')
            if (result.status !== 'approved' || !result.binding || !result.key || !result.pin)
              throw new Error('电脑返回的授权信息不完整，请重新扫码')
            await saveApprovedDevice(result.binding, result.key, parsed.baseUrl)
            if (ctrl.signal.aborted) return
            finalPin = result.pin
          } finally {
            clearTimeout(timeout)
          }
        } else {
          await probeMobileHost(parsed.baseUrl,finalPin,ctrl.signal)
          if(ctrl.signal.aborted)return
          if(parsed.grant){
            const timeout=window.setTimeout(()=>ctrl.abort('timeout'),16000)
            try{
              await pairDevice(parsed.grant,ctrl.signal,{baseUrl:parsed.baseUrl,pin:finalPin})
            }finally{clearTimeout(timeout)}
            if(ctrl.signal.aborted)return
          }
        }
      } catch(e) {
        if(ctrl.signal.aborted)return
        setPairError(e instanceof Error && e.name==='Error'?e.message:'暂未连上电脑，请检查网络。使用临时公网地址时，请重新扫描电脑上的最新二维码。')
        return
      } finally {
        if(probing.current===ctrl){
          if(ctrl.signal.reason==='timeout')setPairError('连接请求已超时，请重新扫码')
          setPendingApproval(null)
          setVerifyPinInput('')
          probing.current=undefined
          setTestingHost(false)
        }
      }
    }

    const item: SavedPCHost = {
      id: hosts.find(h=>h.baseUrl===parsed.baseUrl)?.id ?? `pc_${Date.now().toString(36)}`,
      name: overrideName.trim() || parsed.name,
      baseUrl: parsed.baseUrl,
      pin: finalPin,
    }
    const next = hosts.some(host => host.id === item.id)
      ? hosts.map(host => host.id === item.id ? item : host)
      : [...hosts, item]
    save(next)
    select(item.id)
    setHostName('')
    setHostUrl('')
    setHostPin('')
    setRelayDevId('')
    setShowHostDrawer(false)
    showToast(mode === 'save' ? `已保存「${item.name}」的地址` :
      bind ? `已绑定并连接至「${item.name}」` : `已连接至「${item.name}」`, true)
  }

  const handleOneTapPasteConnect = async (fromScanner=false) => {
    setPairError('')
    let raw = fromScanner?'':hostUrl.trim()
    if (!raw && navigator.clipboard?.readText) {
      try {
        raw = (await navigator.clipboard.readText()).trim()
        if (raw) setHostUrl(raw)
      } catch {
        setPairError('请在上方输入框长按粘贴电脑端复制的配对链接，再点击连接。')
        return
      }
    }
    if (!raw) {
      setPairError('剪贴板为空，请先在电脑端点击「复制连接链接」。')
      return
    }
    await connectWithRawString(raw, fromScanner ? {} : { name: hostName, pin: hostPin })
  }

  const addPCHost = async () => {
    if (pairMode === 'relay_code') {
      const dom = relayDomain.trim().replace(/\/+$/, '')
      const dev = relayDevId.trim().replace(/^\/+|\/+$/g, '')
      if (!dom || !dev) return
      const protoDom = dom.startsWith('http://') || dom.startsWith('https://') ? dom : `https://${dom}`
      await connectWithRawString(`${protoDom}/d/${dev}`, { name: hostName || dev, pin: hostPin })
      return
    }
    await connectWithRawString(hostUrl, { name: hostName, pin: hostPin })
  }


  const firstPair = !hosts.length
  const cancelPairing = () => {
    probing.current?.abort()
    probing.current = undefined
    setTestingHost(false)
    setPendingApproval(null)
    setVerifyPinInput('')
    setPairError('')
  }
  const pairForm = <div className="pair-form">
    {pendingApproval ? (
      <div className="pair-confirm">
        <strong>{tr('在电脑端核对并同意连接', 'Check the code and approve on your PC')}</strong>
        <output aria-label={tr('核对码','Verification code')}>{pendingApproval.verifyCode}</output>
        <p>{tr('也可在电脑「连接手机」中查看口令，直接验证。', 'Or use the PIN under Connect mobile on your PC.')}</p>
        <form className="pair-row" onSubmit={e => {
          e.preventDefault()
          if (!verifyPinInput.trim()) return
          const {baseUrl, name} = pendingApproval
          cancelPairing()
          void connectWithRawString(baseUrl, { name, pin: verifyPinInput, mode: 'authorize' })
        }}>
          <input type="password" autoComplete="off" maxLength={16}
            value={verifyPinInput} placeholder={tr('默认 6 位口令','PC PIN (6 digits by default)')}
            onChange={e => setVerifyPinInput(e.target.value)}/>
          <button className="af-btn-primary" disabled={!verifyPinInput.trim()}>{tr('口令直连','Use PIN')}</button>
        </form>
        <button className="mc-link" onClick={cancelPairing}>{tr('取消连接','Cancel')}</button>
      </div>
    ) : <>
      <button disabled={testingHost} className="af-btn-primary" onClick={() => {
        setPairError('')
        setShowQrScanner(true)
      }}>
        <QrCode size={20}/>{firstPair ? tr('扫码连接电脑','Scan QR code') : tr('扫一扫电脑二维码','Scan pairing code')}
      </button>
      <div className="pair-divider">{tr('或使用配对链接', 'or use a pairing link')}</div>
      <form onSubmit={e => {e.preventDefault(); void handleOneTapPasteConnect()}}>
        <input type="text" inputMode="url" autoCorrect="off" autoCapitalize="off" autoComplete="off" spellCheck={false}
          disabled={testingHost} value={hostUrl}
          placeholder={firstPair ? tr('粘贴电脑端配对链接', 'Paste your pairing link') : tr('粘贴配对链接', 'Paste pairing link')}
          onChange={e => { setHostUrl(e.target.value); setPairMode('url'); setPairError('') }}/>
        <button disabled={testingHost} className="af-btn-secondary">
          {testingHost || hostUrl.trim() ? <Wifi size={16}/> : <ClipboardPaste size={16}/>}
          {testingHost ? tr('正在连接电脑...', 'Connecting…') : hostUrl.trim()
            ? firstPair ? tr('立即验证并连接','Connect') : tr('验证并添加电脑','Verify and add')
            : firstPair ? tr('粘贴并连接','Paste and connect') : tr('粘贴并添加','Paste and add')}
        </button>
      </form>
      {pairError && <div className="pair-error" role="alert">
        {pairError}
        {hostUrl.trim() && !parsePairingString(hostUrl)?.grant &&
          <button onClick={() => void connectWithRawString(hostUrl, { name: hostName, pin: hostPin, mode: 'save' })}>
            {tr('只保存地址，稍后连接', 'Save address for later')}
          </button>}
      </div>}
      {testingHost ? <button className="mc-link" onClick={cancelPairing}>{tr('取消连接','Cancel')}</button> :
        <button className="pair-more" aria-expanded={showAdvancedPair} onClick={() => setShowAdvancedPair(v => !v)}>
          {tr('更多连接选项','More connection options')}<ChevronDown size={16}/>
        </button>}
      {showAdvancedPair && !testingHost && <form onSubmit={e => {e.preventDefault(); void addPCHost()}}>
        <input value={hostName} onChange={e => setHostName(e.target.value)} placeholder={tr('电脑备注名（可选）','Computer name (optional)')}/>
        <input inputMode="url" value={relayDomain} onChange={e => {setRelayDomain(e.target.value); setPairMode('relay_code')}} placeholder={tr('中继域名','Relay domain')}/>
        <input value={relayDevId} onChange={e => {setRelayDevId(e.target.value); setPairMode('relay_code')}} placeholder={tr('设备码 pc_xxxx','Device ID pc_xxxx')}/>
        <input type="password" autoComplete="off" value={hostPin} onChange={e => setHostPin(e.target.value)} placeholder={tr('6 位口令 PIN（可选）','PIN (optional)')}/>
        <button className="af-btn-secondary" disabled={pairMode === 'url' ? !hostUrl.trim() : !relayDomain.trim() || !relayDevId.trim()}>
          {tr('连接自定义主机','Add custom host')}
        </button>
      </form>}
    </>}
  </div>

  const pairFooter = <footer className="pair-footer">
    <button onClick={switchLanguage}>v{isCapacitorNative() ? MOBILE_APP_VERSION : APP_VERSION} · {tr('English','中文')}</button>
    <button disabled={checkingUpdate} onClick={() => runMobileUpdateCheck(true)}>
      <Download size={14}/> {checkingUpdate ? tr('检查中...','Checking…') : mobileUpdate?.hasUpdate
        ? tr('更新到 ', 'Update to ') + mobileUpdate.latestVersion : tr('检查更新', 'Check for updates')}
    </button>
  </footer>

  const welcome = firstPair ? (
    <div className="pair-screen">
      <div className="pair-card">
        <header><RunfoldIcon className="size-8"/>Runfold</header>
        <h1>{pendingApproval ? tr('确认连接', 'Confirm pairing') : tr('连接电脑', 'Connect a PC')}</h1>
        {!pendingApproval && <p>{tr('打开电脑端「连接手机」，扫描二维码。', 'Open Connect mobile in Runfold on your PC and scan its QR code.')}</p>}
        {pairForm}
        {pairFooter}
      </div>
    </div>
  ) : null

  const overlays = <>
      {showHostDrawer && (
        <div className="fixed inset-0 z-50 bg-slate-900/40 backdrop-blur-sm flex items-end sm:items-center justify-center p-3" onClick={closeHostDrawer}>
          <div role="dialog" aria-modal="true" className="af-modal w-full max-w-md p-5 space-y-4 max-h-[85vh] overflow-y-auto" onClick={(e) => e.stopPropagation()}>
            <div className="flex items-center justify-between">
              <div className="text-sm font-semibold text-[#18181b] flex items-center gap-2">
                <Server className="w-4 h-4 text-[#365ce5]" /> {tr('管理电脑','Manage computers')}
              </div>
              <button aria-label={tr('关闭电脑管理','Close computers')} onClick={closeHostDrawer} className="af-btn-ghost p-1">
                <X className="w-4 h-4" />
              </button>
            </div>

            {pairForm}
            <div className="mc-list">
              {hosts.map(h => <div className="flex items-center" key={h.id}>
                <button className="mc-row" onClick={() => {closeHostDrawer(); select(h.id)}}>
                  <span className="mc-copy">
                    <strong>{h.name}</strong>
                    <small>{h.baseUrl}</small>
                  </span>
                  {activeHostId === h.id && <span className="mc-label">{tr('使用中','Active')}</span>}
                </button>
                {h.id && <button className="mc-icon" aria-label={tr('移除 ','Remove ') + h.name}
                  onClick={() => {
                    if (!window.confirm(tr('从手机移除这台电脑？','Remove this PC from your phone?') + ' ' + h.name)) return
                    remove(h.id)
                    closeHostDrawer()
                  }}><Trash2 size={17}/></button>}
              </div>)}
            </div>
            {pairFooter}
          </div>
        </div>
      )}

      {/* In-App QR Scanner Modal (works inside Host Drawer too!) */}
      {showQrScanner && (
        <QrScannerModal
          onClose={() => setShowQrScanner(false)}
          onPaste={()=>{setShowQrScanner(false);setShowHostDrawer(!!hosts.length);void handleOneTapPasteConnect(true)}}
          onDecoded={(decoded) => {
            setShowQrScanner(false)
            const code = readDesktopQr(decoded)
            if(code && onCode){
              setShowHostDrawer(false)
              onCode(code)
              return
            }
            if(!code)setHostUrl(decoded)
            setShowHostDrawer(!!hosts.length)
            void connectWithRawString(decoded)
          }}
        />
      )}

      {/* Mobile App Auto-Update Modal */}
      {showUpdateModal && mobileUpdate && (
        <div
          className="fixed inset-0 z-50 bg-slate-900/40 backdrop-blur-sm flex items-center justify-center p-4"
          onClick={() => setShowUpdateModal(false)}
        >
          <div
            className="af-modal w-full max-w-sm overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-5 py-4 border-b border-[#e4e4e7] flex items-center justify-between">
              <div className="flex items-center gap-2.5">
                <div className="w-8 h-8 rounded-xl bg-[#ebf1ff] border border-[#c2d3ff] flex items-center justify-center">
                  <Download className="w-4 h-4 text-[#2542be]" />
                </div>
                <div>
                  <div className="text-sm font-semibold text-[#18181b]">发现新版 Runfold</div>
                  <div className="text-[11px] font-mono text-[#2542be]">
                    v{mobileUpdate.currentVersion} → v{mobileUpdate.latestVersion}
                    {mobileUpdate.apkSizeBytes > 0 ? ` · ${(mobileUpdate.apkSizeBytes / (1024 * 1024)).toFixed(1)}MB` : ''}
                  </div>
                </div>
              </div>
              <button onClick={() => setShowUpdateModal(false)} className="af-btn-ghost p-1">
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="p-5 space-y-3">
              <div className="rounded-xl bg-[#fafafa] border border-[#e4e4e7] p-3 max-h-44 overflow-y-auto">
                <pre className="text-xs text-[#27272a] whitespace-pre-wrap font-sans leading-relaxed m-0">
                  {mobileUpdate.notes?.trim() || '包含连接稳定性提升、通知体验优化与问题修复。'}
                </pre>
              </div>
              <div className="text-[11px] text-[#71717a]">
                下载新安装包覆盖安装即可升级，已绑定的电脑主机与口令会自动保留。
              </div>
            </div>

            <div className="px-5 py-3.5 border-t border-[#e4e4e7] bg-[#fafafa] flex items-center justify-between gap-2">
              <button
                onClick={() => {
                  dismissVersion(mobileUpdate.latestVersion)
                  setShowUpdateModal(false)
                }}
                className="af-btn-ghost text-xs text-[#71717a]"
              >
                跳过此版本
              </button>
              <a
                href={mobileUpdate.apkUrl || mobileUpdate.releasePage}
                target="_blank"
                rel="noreferrer"
                className="af-btn-primary text-xs py-2 px-4"
              >
                <Download className="w-3.5 h-3.5" /> 立即下载更新 APK
              </a>
            </div>
          </div>
        </div>
      )}
  </>
  return {
    welcome, overlays,
    scan: () => { setPairError(''); setShowQrScanner(true) },
    manage: () => { setPairError(''); setShowHostDrawer(true) },
    pair: (raw: string, name?: string) => {
      setHostUrl(raw)
      setShowHostDrawer(true)
      void connectWithRawString(raw, { name })
    },
  }
}
