import * as Dialog from '@radix-ui/react-dialog'
import React, { useEffect, useRef, useState } from 'react'
import { ChevronDown, Laptop, Link2, LoaderCircle, Plus, ShieldCheck, X } from 'lucide-react'
import { peersApi } from '../../api/peers'
import { SimpleSelect } from '../ui/select'
import type { CanvasGroup, RemotePeer } from '../../types'
import { t } from '../../locale'

interface Props {
  open: boolean
  initialPeer?: RemotePeer
  groups: CanvasGroup[]
  onClose: () => void
  onAdded: (peer: RemotePeer) => void
  onNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void
}

export const AddDeviceModal: React.FC<Props> = ({ open, initialPeer, groups, onClose, onAdded, onNotify }) => {
  const [target, setTarget] = useState(initialPeer?.base_url || initialPeer?.connect_code || '')
  const [pin, setPin] = useState('')
  const [name, setName] = useState(initialPeer?.name || '')
  const [groupId, setGroupId] = useState(initialPeer?.group_id || '')
  const [wantPermanent, setWantPermanent] = useState(true)
  const [moreOpen, setMoreOpen] = useState(false)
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

  useEffect(() => {
    if (open) {
      setTarget(initialPeer?.base_url || initialPeer?.connect_code || '')
      setName(initialPeer?.name || '')
      setGroupId(initialPeer?.group_id || '')
      setMoreOpen(Boolean(initialPeer?.name || initialPeer?.group_id))
      setPin('')
      setError('')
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

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!target.trim() || busy) return
    setBusy(true)
    setError('')
    const ctrl = new AbortController()
    pollRef.current = ctrl
    try {
      const res = await peersApi.initiatePair({
        target: target.trim(),
        pin: pin.trim(),
        name: name.trim(),
        group_id: groupId,
        want_permanent: wantPermanent,
      }, ctrl.signal)
      if (res.status === 'approved' && res.peer) {
        onAdded(res.peer)
        onNotify(t(`已连接「${res.peer.name}」`, `Connected to ${res.peer.name}`), 'success')
        onClose()
        return
      }
      if (res.status === 'pending' && res.pending_id && res.base_url) {
        const resolvedName = res.resolved?.name || name.trim() || target.trim()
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
            group_id: groupId,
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

  const addLocal = async () => {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      const peer = await peersApi.addLocal()
      onAdded(peer)
      onNotify(t('已将本机加入中控画布', 'Added this PC to Control Canvas'), 'success')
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
          className="fixed z-[81] top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 w-[min(448px,calc(100%-24px))] rounded-[24px] bg-white/95 backdrop-blur-2xl border border-white/90 shadow-[0_28px_70px_-14px_rgba(15,23,42,0.24),0_0_0_0.5px_rgba(15,23,42,0.08)] overflow-hidden"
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
                  {t('自动识别电脑与手机，输入识别码或地址即可直连', 'Auto-detects PC or phone — just enter an ID or address')}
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
                  {t('请在对方设备的 Runfold 中核对以下 4 位码并点击同意', 'Verify this 4-digit code on the target device')}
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
            <form onSubmit={handleSubmit} className="px-6 pt-2 pb-6 space-y-4">
              {/* Primary Hero Input */}
              <div className="space-y-1.5">
                <label className="block text-[11.5px] font-medium text-[#6e6e73]">
                  {t('9 位识别码 / 局域网 IP / 连接链接', '9-digit ID / LAN IP / Link')}
                </label>
                <input
                  autoFocus
                  required
                  className="w-full h-12 px-4 rounded-2xl bg-[#f5f5f7] hover:bg-[#efeff2] focus:bg-white border border-transparent focus:border-[#0071e3]/40 focus:ring-4 focus:ring-[#0071e3]/10 outline-none font-mono text-[15px] font-medium tracking-[0.04em] text-[#1d1d1f] placeholder:text-[#98989d] placeholder:font-sans placeholder:text-[13px] placeholder:tracking-normal transition-all"
                  value={target}
                  onChange={(e) => setTarget(e.target.value)}
                  placeholder={t('例如 482 917 305 或 192.168.1.50', 'e.g. 482 917 305 or 192.168.1.50')}
                />
              </div>

              {/* Clean Permanent Trust Switch Card */}
              <label className="flex items-center justify-between gap-3 px-4 py-3 rounded-2xl bg-[#f5f5f7]/90 hover:bg-[#efeff2] transition-colors cursor-pointer select-none">
                <div className="flex items-center gap-2.5 min-w-0">
                  <div className={`size-8 rounded-xl grid place-items-center shrink-0 transition-colors ${
                    wantPermanent ? 'bg-emerald-500/12 text-emerald-600' : 'bg-slate-200/80 text-slate-400'
                  }`}>
                    <ShieldCheck size={16} />
                  </div>
                  <div className="min-w-0">
                    <div className="text-[13px] font-medium text-[#1d1d1f]">
                      {t('长期免问信任', 'Permanent trust')}
                    </div>
                    <div className="text-[11px] text-[#6e6e73] truncate">
                      {t('一次授权后直连免确认，对方可随时解除', 'Reconnect silently until revoked by host')}
                    </div>
                  </div>
                </div>
                <span className={`relative inline-flex h-6 w-10 shrink-0 items-center rounded-full transition-colors ${
                  wantPermanent ? 'bg-[#34c759]' : 'bg-slate-300'
                }`}>
                  <input
                    type="checkbox"
                    checked={wantPermanent}
                    onChange={(e) => setWantPermanent(e.target.checked)}
                    className="sr-only"
                  />
                  <span className={`inline-block size-5 rounded-full bg-white shadow-sm transition-transform ${
                    wantPermanent ? 'translate-x-[18px]' : 'translate-x-[2px]'
                  }`} />
                </span>
              </label>

              {/* Optional Collapsible Advanced Settings (Name, Group, PIN) */}
              <div className="rounded-2xl border border-slate-200/70 bg-white overflow-hidden">
                <button
                  type="button"
                  onClick={() => setMoreOpen(v => !v)}
                  className="w-full flex items-center justify-between px-4 py-2.5 text-[12px] font-medium text-[#6e6e73] hover:text-[#1d1d1f] transition-colors"
                >
                  <span>{t('更多选项（备注名、分组、验证码）', 'More options (name, group, PIN)')}</span>
                  <ChevronDown size={14} className={`transition-transform duration-200 ${moreOpen ? 'rotate-180' : ''}`} />
                </button>
                {moreOpen && (
                  <div className="px-4 pb-4 pt-1 space-y-3 border-t border-slate-100">
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                      <div className="space-y-1">
                        <label className="block text-[11px] font-medium text-[#6e6e73]">
                          {t('备注名称', 'Display name')}
                        </label>
                        <input
                          className="w-full h-9 px-3 rounded-xl bg-[#f4f5f7] hover:bg-[#eceef2] focus:bg-white focus:ring-2 focus:ring-[#0071e3]/20 outline-none text-[12.5px] text-[#1d1d1f] placeholder:text-[#a1a1aa]"
                          value={name}
                          onChange={(e) => setName(e.target.value)}
                          placeholder={t('如：设计主机 / 直播测试机', 'e.g. Workstation-01')}
                        />
                      </div>
                      <div className="space-y-1">
                        <label className="block text-[11px] font-medium text-[#6e6e73]">
                          {t('访问验证码', 'Access PIN')}
                        </label>
                        <input
                          type="password"
                          autoComplete="off"
                          className="w-full h-9 px-3 rounded-xl bg-[#f4f5f7] hover:bg-[#eceef2] focus:bg-white focus:ring-2 focus:ring-[#0071e3]/20 outline-none font-mono text-[12.5px] text-[#1d1d1f] placeholder:text-[#a1a1aa] placeholder:font-sans"
                          value={pin}
                          onChange={(e) => setPin(e.target.value)}
                          placeholder={t('留空走弹窗确认', 'Optional 6-digit PIN')}
                        />
                      </div>
                    </div>

                    {groups.length > 0 && (
                      <div className="space-y-1">
                        <label className="block text-[11px] font-medium text-[#6e6e73]">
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
                  </div>
                )}
              </div>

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
