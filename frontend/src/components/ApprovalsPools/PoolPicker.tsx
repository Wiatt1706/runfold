import { useEffect, useRef, useState } from 'react'
import * as Popover from '@radix-ui/react-popover'
import { Check, ChevronDown, Eye, KeyRound, Link2, Search, X } from 'lucide-react'
import { api } from '../../api/client'
import { t } from '../../locale'
import type { DataField, DataPool } from '../../types'
import { optionToneClass, selectOptions } from './TableModals'

export function isChoice(field: DataField) {
  return ['select', 'multi_select', 'link', 'secret_ref'].includes(field.field_type)
}

export function lookupSource(pool: DataPool, field?: DataField) {
  if (field?.field_type !== 'lookup') return
  return pool.fields?.find(f => f.field_type === 'link' && f.id === field.config.link_field_id)
}

export function LookupLabel({ value }: { value: unknown }) {
  const text = computedText(value)
  return <>
    <Eye />
    <span className={'truncate grow' + (text ? '' : ' pool-choice-empty')} title={text}>
      {text || t('选择引用', 'Select reference')}
    </span>
    <ChevronDown className="pool-choice-arrow" />
  </>
}

function valuesOf(value: unknown): string[] {
  return (Array.isArray(value) ? value : [value]).map(v => String(v?.id ?? v ?? '')).filter(Boolean)
}

export function computedText(value: unknown): string {
  if (Array.isArray(value)) return value.map(computedText).filter(Boolean).join(', ')
  if (value && typeof value === 'object') {
    if ('label' in value) return String(value.label)
    if ('masked' in value && 'key' in value) return String(value.key)
    return JSON.stringify(value)
  }
  return String(value ?? '')
}

// Request only changed relationships. Never send other draft values to the preview endpoint.
export function useLinkPreview(pool: DataPool, values: Record<string, unknown>, baseline?: Record<string, unknown>) {
  const links: Record<string, string[]> = {}
  for (const field of pool.fields || []) {
    if (field.field_type !== 'link') continue
    const key = field.field_key
    const ids = valuesOf(values[key])
    if (JSON.stringify(ids) !== JSON.stringify(valuesOf(baseline?.[key]))) links[key] = ids
  }
  const payload = JSON.stringify(links)
  const [preview, setPreview] = useState<{ payload: string; result?: Record<string, unknown> }>()
  useEffect(() => {
    if (payload === '{}') return
    const controller = new AbortController()
    const timer = setTimeout(() => {
      api.previewPoolLinks(pool.id, JSON.parse(payload), controller.signal).then(result => {
        if (!controller.signal.aborted) setPreview({ payload, result })
      }).catch(() => {
        if (!controller.signal.aborted) setPreview({ payload })
      })
    }, 100)
    return () => { clearTimeout(timer); controller.abort() }
  }, [pool.id, payload])

  const previewResult = preview?.payload === payload ? preview.result : undefined
  return (field: DataField, original?: unknown) => {
    if (field.field_type === 'link') return links[field.field_key] ? previewResult?.[field.field_key] ?? original : original
    const link = pool.fields?.find(f => f.id === field.config?.link_field_id)
    if (!link || !links[link.field_key]) return computedText(original)
    if (preview?.payload !== payload) return t('计算中…', 'Calculating…')
    if (!preview.result) return t('保存后计算', 'Calculated on save')
    return computedText(preview.result[field.field_key])
  }
}

type Choice = { value: string; label: string; color?: string; seq?: number; display?: string }
type Selection = string | string[]

function choiceList(field: DataField): Choice[] {
  return selectOptions(field).map(o => ({ value: o.label, label: o.label, color: o.color }))
}

function Badge({ field, option }: { field: DataField; option: Choice }) {
  const link = field.field_type === 'link'
  const secret = field.field_type === 'secret_ref'
  return <span className={'pool-tag ' + optionToneClass(secret ? 'amber' : link ? 'blue' : option.color)}>
    {link ? <Link2 /> : secret ? <KeyRound /> : null}
    <span className="truncate">{option.label}</span>
  </span>
}

export function ChoiceLabel({ field, value, resolved, labels = {}, expanded = false }: {
  field: DataField
  value: unknown
  resolved?: unknown
  labels?: Record<string, string>
  expanded?: boolean
}) {
  const ids = valuesOf(value)
  const options = choiceList(field)
  const entries = Array.isArray(resolved) ? resolved : []
  const selected = ids.map(id => options.find(o => o.value === id) || {
    value: id, label: entries.find(e => e.id === id)?.label || labels[id] || id,
  })
  const visible = expanded ? selected : selected.slice(0, 1)
  return <>
    <span className="pool-choice-values" title={selected.map(o => o.label).join(', ')}>
      {visible.map(option => <Badge key={option.value} field={field} option={option} />)}
      {!selected.length && <span className="pool-choice-empty">
        {field.field_type === 'link' ? t('选择记录', 'Link row') : field.field_type === 'secret_ref'
          ? t('选择凭据', 'Select secret') : t('请选择', 'Select')}
      </span>}
    </span>
    {visible.length < selected.length && <span className="pool-choice-count">+{selected.length - visible.length}</span>}
    <ChevronDown className="pool-choice-arrow" />
  </>
}

function ChoiceMenu({ field, selected, onSelect, finish, clear, lookup }: {
  field: DataField
  lookup?: DataField
  selected: string[]
  onSelect: (option: Choice) => void
  finish: () => void
  clear: () => void
}) {
  const link = field.field_type === 'link'
  const secret = field.field_type === 'secret_ref'
  const multiple = field.field_type === 'multi_select' || (link && field.config.allow_multiple)
  const [query, setQuery] = useState('')
  const [offset, setOffset] = useState(0)
  const [retry, setRetry] = useState(0)
  const [loading, setLoading] = useState(link || secret)
  const [failed, setFailed] = useState(false)
  const [remote, setRemote] = useState<Choice[]>([])
  const [more, setMore] = useState(false)
  const target = field.config?.target_pool_id
  const displayField = lookup?.config.target_field_id
  const search = link ? query.trim() : ''
  const list = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!link && !secret) return
    const ctrl = new AbortController()
    setFailed(false)
    setLoading(true)
    if (!offset) setRemote([])
    const timer = setTimeout(async () => {
      try {
        const options = link
          ? (await api.getLinkOptions(target, search, offset, displayField, ctrl.signal)).map(o => ({
              value: o.id, label: o.label, seq: o.seq, display: computedText(o.display),
            }))
          : (await api.listVariables()).filter(v => v.is_secret).map(v => ({ value: v.key, label: v.key }))
        if (ctrl.signal.aborted) return
        setRemote(prev => offset ? [...prev, ...options] : options)
        setMore(link && options.length === 40)
      } catch {
        if (!ctrl.signal.aborted) setFailed(true)
      } finally {
        if (!ctrl.signal.aborted) setLoading(false)
      }
    }, search ? 150 : 0)
    return () => { clearTimeout(timer); ctrl.abort() }
  }, [link, secret, target, displayField, search, offset, retry])

  const options = link ? remote : (secret ? remote : choiceList(field))
    .filter(o => o.label.toLowerCase().includes(query.trim().toLowerCase()))
  const empty = query.trim() ? t('没有匹配项', 'No matches') : link ? t('目标表暂无记录', 'No rows in the target table')
    : secret ? t('请先在凭据库添加凭据', 'Add a secret to the vault first') : t('请先在字段设置中添加选项', 'Add options in field settings')
  return <div className="pool-choice-panel" onKeyDown={e => {
    e.stopPropagation()
    if (e.nativeEvent.isComposing) return
    const buttons = Array.from(list.current?.querySelectorAll<HTMLButtonElement>('button:not(:disabled)') || [])
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault()
      const i = buttons.indexOf(document.activeElement as HTMLButtonElement)
      if (!buttons.length) return
      const next = e.key === 'ArrowDown' ? (i + 1) % buttons.length : (i <= 0 ? buttons.length : i) - 1
      buttons[next].focus()
    } else if (e.key === 'Enter' && e.target instanceof HTMLInputElement) {
      e.preventDefault()
      if (options.length) onSelect(options[0])
    }
  }}>
    <div className="pool-choice-search">
      <Search />
      <input value={query} onChange={e => { setQuery(e.target.value); setOffset(0) }}
        placeholder={link ? t('搜索记录或 #序号', 'Search rows or #number') : t('搜索选项', 'Search options')}
        aria-label={t('搜索', 'Search ') + field.name} />
    </div>
    {lookup && <small className="pool-lookup-note">{t('将同步更新「' + field.name + '」', 'Also updates ' + field.name)}</small>}
    <div className="pool-choice-list" ref={list}>
      {options.map(option => {
        const active = selected.includes(option.value)
        return <button type="button" key={option.value} aria-pressed={active} title={option.label}
          onClick={() => onSelect(option)}>
          {option.seq != null && <small>#{option.seq}</small>}
          {option.display && option.display !== option.label
            ? <span className="pool-lookup-option"><span className="truncate">{option.display}</span><small className="truncate">{option.label}</small></span>
            : <Badge field={field} option={option} />}
          {active && <Check />}
        </button>
      })}
      {loading ? <small role="status">{t('加载中…', 'Loading…')}</small>
        : failed ? <button type="button" onClick={() => setRetry(n => n + 1)}>{t('加载失败，点击重试', 'Load failed. Retry')}</button>
        : !options.length ? <small role="status">{empty}</small>
        : more && <button type="button" onClick={() => setOffset(remote.length)}>{t('加载更多', 'Load more')}</button>}
    </div>
    <div className="pool-choice-footer">
      <button type="button" className="ghost" disabled={!selected.length} onClick={clear}><X />{t('清空', 'Clear')}</button>
      {multiple && <button type="button" className="primary" onClick={finish}>
        {t('完成', 'Done')} · {selected.length}
      </button>}
    </div>
  </div>
}

// Existing grid cells batch a multi-selection into one patch. Forms already have a local draft.
export function PoolPicker({ field, value, resolved, change, close, drawer, disabled, lookup }: {
  field: DataField
  lookup?: DataField
  value: unknown
  resolved?: unknown
  change: (value: Selection) => void
  close?: () => void
  drawer?: boolean
  disabled?: boolean
}) {
  const [open, setOpen] = useState(!!close)
  const [pending, setPending] = useState<string[]>()
  const [labels, setLabels] = useState<Record<string, string>>({})
  const multiple = field.field_type === 'multi_select' || (field.field_type === 'link' && field.config.allow_multiple)
  const selected = pending ?? valuesOf(value)
  const finish = () => {
    if (pending) change(pending)
    setOpen(false)
    close?.()
  }
  const update = (ids: string[]) => {
    if (multiple && close) setPending(ids)
    else change(multiple || field.field_type === 'link' ? ids : ids[0] || '')
    if (!multiple) finish()
  }
  return <Popover.Root open={open} onOpenChange={next => next ? setOpen(true) : finish()}>
    <Popover.Trigger type="button" className="pool-choice" aria-label={(lookup || field).name} disabled={disabled}
      data-draft-col={!drawer && !close ? (lookup || field).id : undefined}>
      {lookup ? <LookupLabel value={resolved} />
        : <ChoiceLabel field={field} value={selected} resolved={resolved} labels={labels} expanded={drawer} />}
    </Popover.Trigger>
    <Popover.Portal>
      <Popover.Content className="ops-ui pool-choice-popup" align="start" sideOffset={5} collisionPadding={10}
        aria-label={field.name} onPaste={e => e.stopPropagation()}
        onEscapeKeyDown={e => {
          e.preventDefault()
          setOpen(false)
          close?.()
        }}>
        <ChoiceMenu field={field} lookup={lookup} selected={selected} finish={finish} clear={() => update([])}
          onSelect={option => {
            const id = option.value
            if (field.field_type === 'link') setLabels(prev => ({ ...prev, [id]: option.label }))
            update(!multiple ? [id] : selected.includes(id) ? selected.filter(v => v !== id) : [...selected, id])
          }} />
      </Popover.Content>
    </Popover.Portal>
  </Popover.Root>
}
