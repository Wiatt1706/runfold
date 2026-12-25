import * as Dialog from '@radix-ui/react-dialog'
import React, { useEffect, useMemo, useRef, useState } from 'react'
import { Clock, Laptop, Link2, LoaderCircle, Monitor, Plus, Smartphone, Trash2, X } from 'lucide-react'
import { peersApi } from '../../api/peers'
import { SimpleSelect } from '../ui/select'
import { DeviceIdentityBadge } from '../ui/DeviceIdentityMark'
import type { CanvasGroup, PeerHistoryItem, RemotePeer } from '../../types'
import { t } from '../../locale'

interface Props {
  open: boolean
  initialPeer?: RemotePeer
  existingPeers?: RemotePeer[]
  groups: CanvasGroup[]
  onClose: () => void
  onAdded: (peer: RemotePeer) => void
  onNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void
}

function formatConnectCode(code: string): string {
  const digits = code.replace(/\D+/g, '')
  if (digits.length === 9) {
    return `${digits.slice(0, 3)} ${digits.slice(3, 6)} ${digits.slice(6, 9)}`
  }
  return code
}

function formatShortAddress(item: PeerHistoryItem): string {
  if (item.connect_code) return formatConnectCode(item.connect_code)
  try {
    const u = new URL(item.base_url)
    return u.pathname && u.pathname !== '/' ? `${u.host}${u.pathname}` : u.host
  } catch {
    return item.base_url
  }
}

export const AddDeviceModal: React.FC<Props> = ({
  open,
  initialPeer,
  existingPeers = [],
  groups,
  onClose,
  onAdded,
  onNotify,
}) => {
  const [target, setTarget] = useState(initialPeer?.base_url || initialPeer?.connect_code || '')
  const [pin, setPin] = useState('')
  const [name, setName] = useState(initialPeer?.name || '')
  const [groupId, setGroupId] = useState(initialPeer?.group_id || '')
  const [history, setHistory] = useState<PeerHistoryItem[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [pending, setPending] = useState<{
    pending_id: string
    verify_code: string
    base_url: string
    name: string
    device_kind: 'desktop' | 'mobile'
    connect_code: string
  } | null>(null)
  const pollRef = useRef<AbortController | null>(null)

  const existingUrlSet = useMemo(
    () => new Set(existingPeers.map((p) => p.base_url.replace(/\/+$/, ''))),
    [existingPeers],
  )
  const groupIdSet = useMemo(() => new Set(groups.map((g) => g.id)), [groups])

  useEffect(() => {
    if (open) {
      setTarget(initialPeer?.connect_code || initialPeer?.base_url || '')
      setName(initialPeer?.name || '')
      setGroupId(initialPeer?.group_id || '')
      setPin('')
      setError('')
      const ctrl = new AbortController()
      void peersApi.listHistory(12, ctrl.signal)
        .then((res) => setHistory(res.items || []))
        .catch(() => {})
      return () => ctrl.abort()
    } else {
      pollRef.current?.abort()
      setPending(null)
      setError('')
      setBusy(false)
    }
  }, [open, initialPeer])

  useEffect(() => () => { pollRef.current?.abort() }, [])

  const cancelPending = async () => {
    pollRef.current?.abort()
    if (pending) {
      void peersApi.cancelPair(pending.base_url, pending.pending_id).catch(() => {})
    }
    setPending(null)
    setBusy(false)
  }

  const startConnect = async (override?: { target: string; name: string; groupId: string; pin?: string }) => {
    const useTarget = (override ? override.target : target).trim()
    const useName = (override ? override.name : name).trim()
    const useGroupId = override ? override.groupId : groupId
    const usePin = (override?.pin !== undefined ? override.pin : pin).trim()
    if (!useTarget || busy) return

    setBusy(true)
    setError('')
    const ctrl = new AbortController()
    pollRef.current = ctrl
    try {
      const res = await peersApi.initiatePair({
        target: useTarget,
        pin: usePin,
        name: useName,
        group_id: useGroupId,
      }, ctrl.signal)
      if (res.status === 'approved' && res.peer) {
        onAdded(res.peer)
        onNotify(t(`已连接「${res.peer.name}」`, `Connected to ${res.peer.name}`), 'success')
        onClose()
        return
      }
      if (res.status === 'pending' && res.pending_id && res.base_url) {
        const resolvedName = res.resolved?.name || useName || useTarget
        const resolvedKind: 'desktop' | 'mobile' = res.resolved?.device_kind === 'mobile' ? 'mobile' : 'desktop'
        const resolvedCode = res.resolved?.connect_code || ''
        setPending({
          pending_id: res.pending_id,
          verify_code: res.verify_code || '----',
          base_url: res.base_url,
          name: resolvedName,
          device_kind: resolvedKind,
          connect_code: resolvedCode,
        })
        const deadline = Date.now() + 180_000
        while (!ctrl.signal.aborted && Date.now() < deadline) {
          await new Promise(r => setTimeout(r, 1100))
          if (ctrl.signal.aborted) return
          const polled = await peersApi.pollPair({
            base_url: res.base_url,
            pending_id: res.pending_id,
            name: resolvedName,
            device_kind: resolvedKind,
            connect_code: resolvedCode,
            group_id: useGroupId,
          }, ctrl.signal)
          if (polled.status === 'approved' && polled.peer) {
            onAdded(polled.peer)
            onNotify(
              polled.peer.trust_mode === 'permanent'
                ? t(`已与「${polled.peer.name}」建立长期免问信任`, `Permanent trust granted for ${polled.peer.name}`)
                : t(`已连接「${polled.peer.name}」`, `Connected to ${polled.peer.name}`),
              'success',
            )
            onClose()
            return
          }
          if (polled.status === 'rejected') {
            setPending(null)
            setError(t('对方拒绝了本次连接申请', 'Connection request was rejected'))
            return
          }
          if (polled.status === 'expired') {
            setPending(null)
            setError(t('授权申请已超时，请重新发起', 'Request expired, please try again'))
            return
          }
        }
        if (!ctrl.signal.aborted) {
          setPending(null)
          setError(t('等待对方确认超时', 'Timed out waiting for approval'))
        }
      }
    } catch (err: any) {
      if (!ctrl.signal.aborted) {
        setError(err?.message || t('发起连接失败，请核对识别码或网络', 'Failed to connect'))
      }
    } finally {
      if (pollRef.current === ctrl) {
        setBusy(false)
      }
    }
  }

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    void startConnect()
  }

  const applyHistoryItem = (item: PeerHistoryItem, autoConnect = false) => {
    const nextTarget = item.connect_code || item.base_url
    const nextGroup = item.group_id && groupIdSet.has(item.group_id) ? item.group_id : ''
    setTarget(nextTarget)
    setName(item.name)
    setGroupId(nextGroup)
    setError('')
    if (autoConnect) {
      void startConnect({ target: nextTarget, name: item.name, groupId: nextGroup })
    }
  }

  const removeHistoryItem = async (e: React.MouseEvent, id: string) => {
    e.stopPropagation()
    setHistory((prev) => prev.filter((item) => item.id !== id))
    try {
      await peersApi.deleteHistory(id)
    } catch { /* ignore */ }
  }

  const clearAllHistory = async () => {
    setHistory([])
    try {
      await peersApi.clearHistory()
    } catch { /* ignore */ }
  }

  const addLocal = async () => {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      const peer = await peersApi.addLocal()
      onAdded(peer)
      onNotify(t('已将本机加入设备中控', 'Added this PC to Device Console'), 'success')
      onClose()
    } catch (e: any) {
      setError(e?.message || t('添加本机失败', 'Failed to add local PC'))
    } finally {
      setBusy(false)
    }
  }

  const groupOptions = [
    { value: '', label: t('未分组（自由画布）', 'Ungrouped') },
    ...groups.map((g) => ({ value: g.id, label: g.name })),
  ]

  return (
    <Dialog.Root open={open} onOpenChange={(v) => { if (!v) { void cancelPending(); onClose() } }}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[80] bg-slate-950/28 backdrop-blur-[6px] animate-in fade-in-0" />
        <Dialog.Content
          aria-describedby={undefined}
          className="fixed z-[81] top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 w-[min(468px,calc(100%-24px))] max-h-[calc(100vh-32px)] overflow-y-auto rounded-[24px] bg-white/95 backdrop-blur-2xl border border-white/90 shadow-[0_28px_70px_-14px_rgba(15,23,42,0.24),0_0_0_0.5px_rgba(15,23,42,0.08)]"
        >
          {/* Minimal Apple Header */}
          <div className="flex items-start justify-between px-6 pt-6 pb-3">
            <div className="flex items-center gap-3">
              <div className="size-10 rounded-[14px] bg-gradient-to-br from-[#0071e3] to-[#3b82f6] text-white grid place-items-center shadow-[0_6px_16px_rgba(0,113,227,0.28)]">
                <Link2 size={18} strokeWidth={2.2} />
              </div>
              <div>
                <Dialog.Title className="text-[17px] font-semibold tracking-[-0.02em] text-[#1d1d1f]">
                  {t('连接设备', 'Connect Device')}
                </Dialog.Title>
                <p className="text-[12px] text-[#6e6e73] mt-0.5">
                  {t('自动识别电脑与手机，授权方式由被连接方确认', 'Auto-detects PC or phone — trust policy is set by the host')}
                </p>
              </div>
            </div>
            <button
              type="button"
              aria-label={t('关闭', 'Close')}
              className="size-8 rounded-full bg-slate-100/80 hover:bg-slate-200/80 text-slate-500 hover:text-slate-800 grid place-items-center transition-colors"
              onClick={() => { void cancelPending(); onClose() }}
            >
              <X size={15} />
            </button>
          </div>

          {pending ? (
            <div className="px-6 pt-4 pb-7 text-center space-y-5">
              <div className="mx-auto size-12 rounded-2xl bg-[#0071e3]/10 text-[#0071e3] grid place-items-center">
                <LoaderCircle size={22} className="animate-spin" />
              </div>
              <div className="space-y-1">
                <div className="text-[15px] font-semibold text-[#1d1d1f]">
                  {t('等待对方设备确认授权', 'Waiting for approval')}
                </div>
                <p className="text-[12px] text-[#6e6e73]">
                  {t('请在对方设备的 Runfold 中核对以下 4 位码并选择授权方式', 'Verify this 4-digit code on the target device and approve')}
                </p>
              </div>
              <div className="inline-flex items-center gap-2">
                {pending.verify_code.split('').map((ch, i) => (
                  <span
                    key={i}
                    className="w-11 h-13 rounded-2xl bg-[#f5f5f7] border border-slate-200/80 text-[#1d1d1f] font-mono text-[24px] font-bold grid place-items-center shadow-inner"
                  >
                    {ch}
                  </span>
                ))}
              </div>
              <div className="pt-1">
                <button
                  type="button"
                  onClick={() => void cancelPending()}
                  className="h-9 px-5 rounded-full bg-[#f5f5f7] hover:bg-[#e8e8ed] text-[12.5px] font-medium text-[#1d1d1f] transition-colors"
                >
                  {t('取消申请', 'Cancel request')}
                </button>
              </div>
            </div>
          ) : (
            <form onSubmit={handleSubmit} className="px-6 pt-2 pb-6 space-y-3.5">
              {/* Primary Hero Input */}
              <div className="space-y-1.5">
                <label className="block text-[11.5px] font-medium text-[#6e6e73]">
                  {t('9 位识别码 / 局域网 IP / 连接链接', '9-digit ID / LAN IP / Link')}
                </label>
                <input
                  autoFocus
                  required
                  className="w-full h-11 px-4 rounded-2xl bg-[#f5f5f7] hover:bg-[#efeff2] focus:bg-white border border-transparent focus:border-[#0071e3]/40 focus:ring-4 focus:ring-[#0071e3]/10 outline-none font-mono text-[15px] font-medium tracking-[0.04em] text-[#1d1d1f] placeholder:text-[#98989d] placeholder:font-sans placeholder:text-[13px] placeholder:tracking-normal transition-all"
                  value={target}
                  onChange={(e) => setTarget(e.target.value)}
                  placeholder={t('例如 482 917 305 或 192.168.1.50', 'e.g. 482 917 305 or 192.168.1.50')}
                />
              </div>

              {/* Frequently Used Fields: Remark Name & Verification Code */}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                <div className="space-y-1">
                  <label className="block text-[11.5px] font-medium text-[#6e6e73]">
                    {t('备注名称', 'Display name')}
                  </label>
                  <input
                    className="w-full h-10 px-3.5 rounded-xl bg-[#f5f5f7] hover:bg-[#efeff2] focus:bg-white border border-transparent focus:border-[#0071e3]/40 focus:ring-4 focus:ring-[#0071e3]/10 outline-none text-[13px] text-[#1d1d1f] placeholder:text-[#98989d] transition-all"
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder={t('如：设计主机 / 直播测试机', 'e.g. Workstation-01')}
                  />
                </div>
                <div className="space-y-1">
                  <label className="block text-[11.5px] font-medium text-[#6e6e73]">
                    {t('访问验证码', 'Access PIN')}
                  </label>
                  <input
                    type="password"
                    autoComplete="off"
                    className="w-full h-10 px-3.5 rounded-xl bg-[#f5f5f7] hover:bg-[#efeff2] focus:bg-white border border-transparent focus:border-[#0071e3]/40 focus:ring-4 focus:ring-[#0071e3]/10 outline-none font-mono text-[13px] text-[#1d1d1f] placeholder:text-[#98989d] placeholder:font-sans transition-all"
                    value={pin}
                    onChange={(e) => setPin(e.target.value)}
                    placeholder={t('留空走对方弹窗确认', 'Optional PIN')}
                  />
                </div>
              </div>

              {groups.length > 0 && (
                <div className="space-y-1">
                  <label className="block text-[11.5px] font-medium text-[#6e6e73]">
                    {t('归属分组', 'Group')}
                  </label>
                  <SimpleSelect
                    ariaLabel={t('归属分组', 'Group')}
                    value={groupId}
                    onValueChange={setGroupId}
                    options={groupOptions}
                    placeholder={t('未分组（自由画布）', 'Ungrouped')}
                  />
                </div>
              )}

              {/* Recent Connection History for Quick Reconnect */}
              {history.length > 0 && (
                <div className="rounded-2xl border border-slate-200/75 bg-[#f8f9fb]/80 overflow-hidden">
                  <div className="flex items-center justify-between px-3.5 py-2 border-b border-slate-200/60">
                    <span className="inline-flex items-center gap-1.5 text-[11.5px] font-medium text-[#6e6e73]">
                      <Clock size={12} />
                      <span>{t('最近连接', 'Recent devices')}</span>
                    </span>
                    {history.length > 1 && (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void clearAllHistory()}
                        className="text-[11px] text-[#8e8e93] hover:text-red-600 transition-colors"
                      >
                        {t('清空记录', 'Clear')}
                      </button>
                    )}
                  </div>
                  <div className="max-h-[168px] overflow-y-auto divide-y divide-slate-200/50">
                    {history.map((item) => {
                      const onCanvas = existingUrlSet.has(item.base_url.replace(/\/+$/, ''))
                      return (
                        <div
                          key={item.id}
                          role="button"
                          tabIndex={0}
                          onClick={() => applyHistoryItem(item, false)}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter' || e.key === ' ') {
                              e.preventDefault()
                              applyHistoryItem(item, false)
                            }
                          }}
                          className="group flex items-center gap-2.5 px-3.5 py-2 hover:bg-white/90 transition-colors cursor-pointer"
                          title={t('点击填入表单，或点右侧快捷连接', 'Click to fill form, or use Quick Connect')}
                        >
                          <DeviceIdentityBadge logo={item.logo} color={item.color} size={22} />
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-1.5">
                              {item.device_kind === 'mobile'
                                ? <Smartphone size={11} className="shrink-0 text-slate-400" />
                                : <Monitor size={11} className="shrink-0 text-slate-400" />}
                              <span className="text-[12.5px] font-medium text-[#1d1d1f] truncate">{item.name}</span>
                              {onCanvas && (
                                <span className="shrink-0 px-1.5 py-0.5 rounded-full bg-emerald-500/10 text-emerald-700 text-[10px] font-medium leading-none">
                                  {t('已添加', 'Added')}
                                </span>
                              )}
                            </div>
                            <div className="text-[11px] font-mono text-[#8e8e93] truncate">
                              {formatShortAddress(item)}
                            </div>
                          </div>
                          <button
                            type="button"
                            disabled={busy}
                            onClick={(e) => {
                              e.stopPropagation()
                              applyHistoryItem(item, true)
                            }}
                            className="h-7 px-2.5 rounded-full bg-[#0071e3]/10 hover:bg-[#0071e3] text-[#0071e3] hover:text-white text-[11.5px] font-medium transition-colors shrink-0 disabled:opacity-50"
                          >
                            {t('快捷连接', 'Connect')}
                          </button>
                          <button
                            type="button"
                            disabled={busy}
                            aria-label={t('删除记录', 'Remove record')}
                            onClick={(e) => void removeHistoryItem(e, item.id)}
                            className="size-6 rounded-full text-slate-400 hover:text-red-600 hover:bg-red-50 grid place-items-center opacity-0 group-hover:opacity-100 focus:opacity-100 transition-all shrink-0"
                          >
                            <Trash2 size={12} />
                          </button>
                        </div>
                      )
                    })}
                  </div>
                </div>
              )}

              {error && (
                <div role="alert" className="rounded-xl bg-red-50/90 border border-red-200/80 px-3.5 py-2.5 text-[12px] text-red-700">
                  {error}
                </div>
              )}

              {/* Clean Action Footer */}
              <div className="flex items-center justify-between gap-2 pt-2">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void addLocal()}
                  className="h-10 px-3.5 rounded-full bg-[#f5f5f7] hover:bg-[#e8e8ed] text-[12.5px] font-medium text-[#1d1d1f] inline-flex items-center gap-1.5 transition-colors disabled:opacity-50"
                  title={t('将本机桌面添加为画布测试节点，立即预览实时画质与缩放流控', 'Add this local PC as a live node on the canvas')}
                >
                  <Laptop size={14} className="text-[#0071e3]" />
                  <span>{t('添加本机画面', 'Add this PC')}</span>
                </button>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={onClose}
                    className="h-10 px-4 rounded-full text-[12.5px] font-medium text-[#6e6e73] hover:bg-slate-100 hover:text-[#1d1d1f] transition-colors"
                  >
                    {t('取消', 'Cancel')}
                  </button>
                  <button
                    type="submit"
                    disabled={busy || !target.trim()}
                    className="cc-modal-submit-btn"
                  >
                    {busy ? <LoaderCircle size={14} className="animate-spin" /> : <Plus size={15} />}
                    <span>{busy ? t('连接中…', 'Connecting…') : t('发起连接', 'Connect')}</span>
                  </button>
                </div>
              </div>
            </form>
          )}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
