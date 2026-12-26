import * as Dialog from '@radix-ui/react-dialog'
import { useRef, useState, type ReactNode } from 'react'
import { ArrowLeft, ChevronLeft, ChevronRight, RefreshCw, Search, X, type LucideIcon } from 'lucide-react'
import { t } from '../locale'

type Children = { children: ReactNode }

export function Operations({ title, icon: Icon, actions, children, className = '' }: Children & {
  title: string
  icon: LucideIcon
  actions: ReactNode
  className?: string
}) {
  return <div className={'ops ops-ui ' + className}>
    <div className="ops-top bar">
      <h2><Icon />{title}</h2>
      <div className="tools">{actions}</div>
    </div>
    {children}
  </div>
}

export function SearchBox({ value, change, label }: {
  value: string
  change: (value: string) => void
  label: string
}) {
  return <label className="ops-search">
    <Search size={15}/>
    <input type="search" value={value} aria-label={label} placeholder={label} onChange={e => change(e.target.value)}/>
  </label>
}

export function Refresh({ busy, onClick }: { busy: boolean; onClick: () => void }) {
  const label = t('刷新', 'Refresh')
  return <button className="icon-btn" title={label} aria-label={label} disabled={busy} onClick={onClick}><RefreshCw/></button>
}

export function Pager({ page, pages, change, label, disabled }: {
  page: number
  pages?: number
  disabled?: boolean
  change: (page: number) => void
  label: string
}) {
  const prev = t('上一页', 'Previous page')
  const next = t('下一页', 'Next page')
  return <nav className="tools ops-pager" aria-label={label}>
    <button className="icon-btn" aria-label={prev} title={prev} disabled={disabled || page <= 1}
      onClick={() => change(page - 1)}><ChevronLeft /></button>
    <small>{page}{pages !== undefined && ' / ' + pages}</small>
    <button className="icon-btn" aria-label={next} title={next} disabled={disabled || (pages !== undefined && page >= pages)}
      onClick={() => change(page + 1)}><ChevronRight /></button>
  </nav>
}

export function Back({ label, onClick }: { label: string; onClick: () => void }) {
  return <button className="ops-back ghost" onClick={onClick} aria-label={'← ' + label}><ArrowLeft/>{label}</button>
}

export function Empty({ icon: Icon, title, children }: { icon: LucideIcon; title: string; children?: ReactNode }) {
  return <div className="ops-empty">
    <span><Icon size={24}/></span>
    <strong>{title}</strong>
    {children}
  </div>
}

export function OpsDialog({ title, icon: Icon, close, busy, variant = '', children }: Children & {
  title: string
  icon: LucideIcon
  close: () => void
  busy?: boolean
  variant?: string
}) {
  const opener = useRef(document.activeElement)
  return <Dialog.Root open onOpenChange={open => { if (!open && !busy) close() }}>
    <Dialog.Portal>
      <Dialog.Overlay className="ops-overlay"/>
      <Dialog.Content aria-describedby={undefined} className={'ops-ui ops-dialog ' + variant}
        onCloseAutoFocus={e => {
          e.preventDefault()
          if (opener.current instanceof HTMLElement && opener.current.isConnected) opener.current.focus({ preventScroll: true })
        }}>
        <div className="ops-dialog-title bar">
          <Dialog.Title><Icon/>{title}</Dialog.Title>
          <Dialog.Close className="icon-btn ghost" disabled={busy} aria-label={t('关闭','Close')}><X/></Dialog.Close>
        </div>
        {children}
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
}

export function useConfirmation() {
  const [pending, setPending] = useState<{ title: string; message: string; action: () => void; danger: boolean }>()
  function ask(title: string, message: string, action: () => void, danger = true) {
    setPending({ title, message, action, danger })
  }
  const dialog = pending && <Dialog.Root open onOpenChange={open => { if (!open) setPending(undefined) }}>
    <Dialog.Portal>
      <Dialog.Overlay className="ops-overlay"/>
      <Dialog.Content className="ops-ui ops-dialog ops-confirm" role="alertdialog">
        <div className="ops-body stack">
          <Dialog.Title>{pending.title}</Dialog.Title>
          <Dialog.Description>{pending.message}</Dialog.Description>
          <div className="tools justify-end">
            <Dialog.Close>{t('取消','Cancel')}</Dialog.Close>
            <button className={pending.danger ? 'destructive' : 'primary'} onClick={() => {
              setPending(undefined)
              pending.action()
            }}>{pending.title}</button>
          </div>
        </div>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
  return { ask, dialog }
}

export function downloadText(text: string, name: string) {
  downloadBlob(new Blob([text], { type: 'text/plain;charset=utf-8' }), name)
}

export function downloadBlob(blob: Blob, name: string) {
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = name
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 2000)
}
