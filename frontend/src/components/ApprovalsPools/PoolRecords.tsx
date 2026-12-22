import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import * as Popover from '@radix-ui/react-popover'
import { ArrowDown, ArrowUp, ArrowUpDown, Check, Columns3, Copy, Database, Eye, KeyRound, Link2, Pencil, Plus, RotateCcw, Sigma, Trash2 } from 'lucide-react'
import { t } from '../../locale'
import type { DataField, DataFieldType, DataPool, DataPoolItem, DataView, PoolReviewDecision, SelectOption, ViewSortRule } from '../../types'
import { isPoolRowLocked, poolStates, reviewActions } from '../../utils/poolRows'
import { PasteRecords, type NewRows } from './PasteRecords'
import { OpsDialog } from '../Operations'
import { FIELD_TYPE_META, LinkCellPicker, SecretPicker, optionToneClass } from './TableModals'

function keysOf(value: unknown) {
  return value && typeof value === 'object' && !Array.isArray(value) ? Object.keys(value) : []
}

function sharedFields(items: DataPoolItem[]) {
  const keys = keysOf(items[0]?.value)
  if (!keys.length || keys.some(key => !key.trim())) return []
  return items.every(item => keysOf(item.value).length === keys.length
    && keys.every(key => Object.prototype.hasOwnProperty.call(item.value, key))) ? keys : []
}

function objectValue(item: DataPoolItem): Record<string, any> | null {
  return item.value && typeof item.value === 'object' && !Array.isArray(item.value) ? item.value : null
}

type ColumnLayout = { widths: Record<string, number>; hidden: string[] }

type ColumnDef = { id: string; key: string; name: string; field?: DataField }

const COLUMN_LAYOUT_PREFIX = 'runfold.pool.columns.'

const DEFAULT_COLUMN_WIDTH: Record<DataFieldType, number> = {
  text: 84,
  number: 84,
  boolean: 88,
  select: 128,
  multi_select: 156,
  secret_ref: 148,
  link: 170,
  lookup: 150,
  rollup: 108,
  json: 210,
}

// 计算列与草稿行可录入的类型；其余类型在表格里只读，交给详情抽屉维护。
const READONLY_TYPES: DataFieldType[] = ['lookup', 'rollup']
const DRAFT_TYPES: DataFieldType[] = ['text', 'number', 'boolean', 'select', 'secret_ref']

function textWidth(value: string) {
  return Array.from(value.slice(0, 40)).reduce((sum, c) => sum + (c.charCodeAt(0) < 128 ? 7 : 13), 0)
}

// Keep user-set widths fixed. Share unused space between the remaining columns.
function sizeColumns(cols: ColumnDef[], rows: DataPoolItem[], layout: ColumnLayout, space: number) {
  const widths = cols.map(col => {
    if (Object.prototype.hasOwnProperty.call(layout.widths, col.id)) return layout.widths[col.id]
    const type = col.field?.field_type || 'text'
    const min = Math.max(DEFAULT_COLUMN_WIDTH[type], textWidth(col.name) + 56)
    const content = type === 'text' ? Math.max(0, ...rows.map(row =>
      textWidth(String(objectValue(row)?.[col.key] ?? '')) + 24)) : 0
    return Math.min(280, Math.max(min, content))
  })
  const extra = space - widths.reduce((a, b) => a + b, 0)
  const flexible = cols.filter(c => !Object.prototype.hasOwnProperty.call(layout.widths, c.id))
  if (extra > 0 && flexible.length) {
    const weight = (col: ColumnDef) => col.field?.field_type === 'text' ? 3 : 1
    const total = flexible.reduce((sum, col) => sum + weight(col), 0)
    return widths.map((w, i) => Object.prototype.hasOwnProperty.call(layout.widths, cols[i].id) ? w : w + extra * weight(cols[i]) / total)
  }
  return widths
}

function readColumnLayout(poolId: string): ColumnLayout {
  try {
    const raw = localStorage.getItem(COLUMN_LAYOUT_PREFIX + poolId)
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<ColumnLayout>
      return { widths: parsed.widths || {}, hidden: parsed.hidden || [] }
    }
  } catch { /* storage may be unavailable */ }
  return { widths: {}, hidden: [] }
}

function useElementWidth<T extends HTMLElement>() {
  const ref = useRef<T | null>(null)
  const [width, setWidth] = useState(0)
  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const update = () => setWidth(el.clientWidth)
    update()
    const observer = new ResizeObserver(update)
    observer.observe(el)
    return () => observer.disconnect()
  }, [])
  return [ref, width] as const
}

// Match patch_pool_row's conversion when a plain-text pool gains columns.
// The original value stays untouched in storage until the row is edited.
function asTableRow(pool: DataPool, item: DataPoolItem) {
  if (item.status !== 'available' || typeof item.value !== 'string' || !pool.primary_field_id) return item
  const primary = pool.fields?.find(f => f.id === pool.primary_field_id)
  return primary?.field_type === 'text' ? { ...item, value: { [primary.field_key]: item.value } } : item
}

function emptyCell(field: DataField) {
  if (field.field_type === 'boolean') return false
  if (field.field_type === 'link' || field.field_type === 'multi_select') return []
  return ''
}

function isEditableField(field?: DataField) {
  return !!field && !READONLY_TYPES.includes(field.field_type)
}

function cellText(field: Pick<DataField, 'field_type'>, value: any) {
  if (value === undefined || value === null) return ''
  if (field.field_type === 'json' || typeof value === 'object') {
    return typeof value === 'string' ? value : JSON.stringify(value)
  }
  return String(value)
}

function parseCell(field: Pick<DataField, 'field_type'>, text: string) {
  if (field.field_type === 'number') {
    const trimmed = text.trim()
    return trimmed === '' ? '' : Number(trimmed)
  }
  if (field.field_type === 'json') {
    const trimmed = text.trim()
    return trimmed === '' ? '' : JSON.parse(trimmed)
  }
  return text
}

function sameCell(a: unknown, b: unknown) {
  return JSON.stringify(a ?? null) === JSON.stringify(b ?? null)
}

type TableProps = {
  pool: DataPool
  view?: DataView
  rows: DataPoolItem[]
  busy: boolean
  selected: string[]
  select: (ids: string[]) => void
  inspect: (item: DataPoolItem) => void
  remove: (items: DataPoolItem[]) => void
  addedField?: string
  onFieldShown: () => void
  onAddField: () => void
  onEditField: (field: DataField) => void
  onPatchRow: (itemId: string, patch: { cells?: Record<string, any>; status?: 'available' | 'consumed' }) => void
  onCreateRows: (items: NewRows) => Promise<boolean>
  onEditText: (item: DataPoolItem, text: string) => void
  sort?: ViewSortRule
  onSort: (next?: ViewSortRule) => void
  loading: boolean
  empty: React.ReactNode
}

function renderCellContent(item: DataPoolItem, field: DataField | undefined, fallbackKey: string) {
  const valObj = objectValue(item)
  if (!valObj) return '—'
  const key = field?.field_key || fallbackKey
  const rawVal = Object.prototype.hasOwnProperty.call(valObj, key) ? valObj[key] : field && valObj[field.name]
  const resolved = item.resolved?.[key]

  if (field?.field_type === 'link') {
    const entries = Array.isArray(resolved) ? resolved : []
    if (!entries.length) return <span className="text-slate-400">—</span>
    return (
      <span className="inline-flex flex-wrap gap-1">
        {entries.slice(0, 2).map((e: any) => (
          <span key={e.id} className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-blue-50 text-blue-700 border border-blue-200 text-[11px] max-w-full truncate">
            <Link2 className="w-2.5 h-2.5 shrink-0" />
            <span className="truncate">{e.label}</span>
          </span>
        ))}
        {entries.length > 2 && <span className="text-[10px] text-slate-500">+{entries.length - 2}</span>}
      </span>
    )
  }

  if (field?.field_type === 'lookup') {
    const text = Array.isArray(resolved) ? resolved.filter(Boolean).join(', ') : resolved
    return text !== undefined && text !== null && text !== '' ? (
      <span className="inline-flex items-center gap-1 text-slate-700 truncate">
        <Eye className="w-3 h-3 text-slate-400 shrink-0" />
        <span className="truncate">{typeof text === 'object' ? JSON.stringify(text) : String(text)}</span>
      </span>
    ) : <span className="text-slate-400">—</span>
  }

  if (field?.field_type === 'rollup') {
    const text = resolved !== undefined && resolved !== null && resolved !== '' ? String(resolved) : '0'
    return (
      <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-violet-50 text-violet-700 text-[11px] font-mono">
        <Sigma className="w-2.5 h-2.5 shrink-0" />{text}
      </span>
    )
  }

  if (field?.field_type === 'secret_ref') {
    const skey = resolved?.key || rawVal
    return skey ? (
      <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-amber-50 text-amber-800 border border-amber-200 text-[11px]">
        <KeyRound className="w-2.5 h-2.5 shrink-0" />{String(skey)}
      </span>
    ) : <span className="text-slate-400">—</span>
  }

  if (field?.field_type === 'boolean') {
    return <span className={'pool-bool' + (rawVal ? ' on' : '')}>{rawVal ? '✓' : ''}</span>
  }

  if (field?.field_type === 'select' && rawVal) {
    const opt = ((field.config?.options || []) as SelectOption[]).find(o => o.label === String(rawVal))
    return (
      <span className={`inline-flex items-center px-1.5 py-0.5 rounded border text-[11px] font-medium truncate ${optionToneClass(opt?.color)}`}>
        {String(rawVal)}
      </span>
    )
  }

  if (field?.field_type === 'multi_select' && Array.isArray(rawVal) && rawVal.length) {
    return (
      <span className="inline-flex flex-wrap gap-1">
        {rawVal.slice(0, 2).map((tag: string) => (
          <span key={tag} className="inline-flex items-center px-1.5 py-0.5 rounded border text-[11px] bg-slate-100 text-slate-700 border-slate-200">
            {tag}
          </span>
        ))}
      </span>
    )
  }

  if (rawVal === undefined || rawVal === null || rawVal === '') return '—'
  return typeof rawVal === 'string' ? rawVal : JSON.stringify(rawVal)
}

function TextEditor({ field, initial, commit, cancel, step }: {
  field: Pick<DataField, 'field_type'>
  initial: any
  commit: (next: any) => void
  cancel: () => void
  step: (row: number, col: number) => void
}) {
  const ref = useRef<HTMLInputElement & HTMLTextAreaElement>(null)
  const done = useRef(false)
  const [text, setText] = useState(() => cellText(field, initial))
  const [bad, setBad] = useState('')
  const multiline = field.field_type === 'json' || (field.field_type === 'text' && text.includes('\n'))
  useEffect(() => {
    ref.current?.focus({ preventScroll: true })
    ref.current?.select()
  }, [])
  function submit(row: number, col: number) {
    if (done.current) return
    if (text === cellText(field, initial)) {
      done.current = true
      step(row, col)
      return
    }
    let next: any
    try {
      next = parseCell(field, text)
    } catch {
      setBad(t('JSON 格式不正确', 'Invalid JSON'))
      return
    }
    if (field.field_type === 'number' && typeof next === 'number' && !Number.isFinite(next)) {
      setBad(t('请输入数字', 'Enter a number'))
      return
    }
    done.current = true
    commit(next)
    step(row, col)
  }
  function onKeyDown(event: React.KeyboardEvent) {
    if (event.nativeEvent.isComposing) return
    if (event.key === 'Escape') {
      event.preventDefault()
      if (done.current) return
      done.current = true
      cancel()
      return
    }
    if (event.key === 'Tab') {
      event.preventDefault()
      submit(0, event.shiftKey ? -1 : 1)
      return
    }
    if (event.key === 'Enter' && !(multiline && event.shiftKey)) {
      event.preventDefault()
      submit(1, 0)
    }
  }
  const shared = {
    ref,
    value: text,
    'aria-invalid': !!bad,
    title: bad || undefined,
    className: 'pool-cell-input' + (bad ? ' bad' : ''),
    onChange: (event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => {
      setText(event.target.value)
      setBad('')
    },
    onKeyDown,
    onBlur: () => submit(0, 0),
  }
  return multiline ? <textarea rows={3} {...shared} /> : <input type={field.field_type === 'number' ? 'number' : 'text'} step="any" {...shared} />
}

function SelectEditor({ field, initial, commit, cancel }: {
  field: DataField
  initial: any
  commit: (next: any) => void
  cancel: () => void
}) {
  const options = (field.config?.options || []) as SelectOption[]
  return (
    <span className="pool-cell-editor">
      <select
        autoFocus
        value={String(initial ?? '')}
        onChange={event => commit(event.target.value)}
        onBlur={cancel}
        onKeyDown={event => {
          if (event.key === 'Escape') {
            event.preventDefault()
            cancel()
          }
        }}
      >
        <option value="">{t('-- 未选择 --', '-- None --')}</option>
        {options.map(option => <option key={option.id} value={option.label}>{option.label}</option>)}
      </select>
    </span>
  )
}

function SecretEditor({ initial, commit, cancel }: {
  initial: any
  commit: (next: any) => void
  cancel: () => void
}) {
  const ref = useRef<HTMLSpanElement>(null)
  useEffect(() => { ref.current?.querySelector('select')?.focus() }, [])
  return (
    <span
      ref={ref}
      className="pool-cell-editor"
      onKeyDown={event => {
        if (event.key === 'Escape') {
          event.preventDefault()
          cancel()
        }
      }}
    >
      <SecretPicker value={String(initial || '')} onChange={commit} />
    </span>
  )
}

function MultiSelectEditor({ field, initial, save, close }: {
  field: DataField
  initial: any
  save: (next: string[]) => void
  close: () => void
}) {
  const options = (field.config?.options || []) as SelectOption[]
  const values: string[] = Array.isArray(initial) ? initial : []
  const toggle = (label: string) => save(values.includes(label) ? values.filter(v => v !== label) : [...values, label])
  return (
    <Popover.Root open onOpenChange={open => { if (!open) close() }}>
      <Popover.Trigger asChild>
        <button type="button" className="cell-value" autoFocus>{renderCellContent({ value: { [field.field_key]: values } } as DataPoolItem, field, field.field_key)}</button>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content className="ops-ui pool-menu pool-cell-menu" sideOffset={4} align="start">
          {options.length ? options.map(option => (
            <button key={option.id} type="button" className="ghost" aria-pressed={values.includes(option.label)} onClick={() => toggle(option.label)}>
              <span className="pool-col-check">{values.includes(option.label) && <Check />}</span>
              <span>{option.label}</span>
            </button>
          )) : <small className="px-2 py-1">{t('该字段还没有选项', 'No options configured')}</small>}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  )
}

function LinkEditor({ field, initial, save, close }: {
  field: DataField
  initial: any
  save: (next: string[]) => void
  close: () => void
}) {
  const ids: string[] = Array.isArray(initial) ? initial : initial ? [String(initial)] : []
  const multiple = !!field.config?.allow_multiple
  return (
    <Popover.Root open onOpenChange={open => { if (!open) close() }}>
      <Popover.Trigger asChild>
        <button type="button" className="cell-value" autoFocus>{renderCellContent({ value: { [field.field_key]: ids } } as DataPoolItem, field, field.field_key)}</button>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content className="ops-ui pool-menu pool-cell-menu" sideOffset={4} align="start">
          <LinkCellPicker
            targetPoolId={String(field.config?.target_pool_id || '')}
            allowMultiple={multiple}
            valueIds={ids}
            onChange={next => {
              save(next)
              if (!multiple) close()
            }}
          />
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  )
}

export function PoolRecords({
  pool, view, rows: items, busy, selected, select, inspect, remove,
  addedField, onFieldShown, onAddField, onEditField, onPatchRow, onCreateRows, onEditText, sort, onSort, loading, empty,
}: TableProps) {
  const rows = useMemo(() => items.map(item => asTableRow(pool, item)), [items, pool])
  const [wrapRef, width] = useElementWidth<HTMLDivElement>()
  const [layout, setLayout] = useState<ColumnLayout>(() => readColumnLayout(pool.id))
  const [submitting, setSubmitting] = useState(false)
  const [rawDraft, setRawDraft] = useState('')
  const [pasting, setPasting] = useState<{ text: string; fields?: DataField[] }>()
  const [editing, setEditing] = useState<{ itemId: string; colId: string } | null>(null)
  const newHeading = useRef<HTMLTableCellElement>(null)
  const [draft, setDraft] = useState<Record<string, any>>({})

  useEffect(() => {
    try {
      localStorage.setItem(COLUMN_LAYOUT_PREFIX + pool.id, JSON.stringify(layout))
    } catch { /* storage may be unavailable */ }
  }, [pool.id, layout])

  useEffect(() => {
    setEditing(null)
    setDraft({})
    setRawDraft('')
  }, [pool.id, view?.id])

  useLayoutEffect(() => {
    if (wrapRef.current) wrapRef.current.scrollTop = 0
  }, [loading, sort, view?.id])

  const hasSchema = !!pool.fields?.length
  useEffect(() => {
    if (!rawDraft || !hasSchema) return
    const primary = pool.fields?.find(f => f.id === pool.primary_field_id)
    if (primary?.field_type === 'text') {
      setDraft(current => ({ [primary.field_key]: rawDraft, ...current }))
      setRawDraft('')
    }
  }, [rawDraft, hasSchema, pool.fields, pool.primary_field_id])
  const sideWidth = 36 + 46 + 96 + 38
  const { schemaFields, visibleFields, colDefs, widths } = useMemo(() => {
    const schemaFields = (pool.fields || []).filter(f => !view?.hidden_fields?.includes(f.id))
    const shown = schemaFields.filter(f => !layout.hidden.includes(f.id))
    const visibleFields = shown.length ? shown : schemaFields
    const colDefs: ColumnDef[] = hasSchema
      ? visibleFields.map(f => ({ id: f.id, key: f.field_key, name: f.name, field: f }))
      : sharedFields(rows).map(k => ({ id: k, key: k, name: k }))
    return { schemaFields, visibleFields, colDefs, widths: sizeColumns(colDefs, rows, layout, width - sideWidth) }
  }, [pool.fields, hasSchema, view?.hidden_fields, rows, layout, width])
  const gridWidth = sideWidth + (colDefs.length ? widths.reduce((a, b) => a + b, 0) : Math.max(144, width - sideWidth))
  const all = rows.length > 0 && rows.every(i => selected.includes(i.id))
  const draftCols = colDefs.filter(col => col.field && DRAFT_TYPES.includes(col.field.field_type))
  const activeEdit = editing && rows.some(row => row.id === editing.itemId) && colDefs.some(col => col.id === editing.colId)
    ? editing
    : null
  const editingField = activeEdit ? colDefs.find(col => col.id === activeEdit.colId)?.field : undefined

  function reveal(target: HTMLElement) {
    const wrap = wrapRef.current
    if (!wrap) return
    const rect = target.getBoundingClientRect()
    const { left, top } = wrap.getBoundingClientRect()
    const padding = getComputedStyle(wrap)
    const start = left + parseFloat(padding.scrollPaddingLeft)
    const end = left + wrap.clientWidth - parseFloat(padding.scrollPaddingRight)
    if (rect.left < start || rect.width > end - start) wrap.scrollLeft += Math.floor(rect.left - start)
    else if (rect.right > end) wrap.scrollLeft += Math.ceil(rect.right - end)
    if (!target.closest('tbody')) return
    const first = top + parseFloat(padding.scrollPaddingTop)
    const last = top + wrap.clientHeight - parseFloat(padding.scrollPaddingBottom)
    if (rect.top < first) wrap.scrollTop += Math.floor(rect.top - first)
    else if (rect.bottom > last) wrap.scrollTop += Math.ceil(rect.bottom - last)
  }

  useLayoutEffect(() => {
    const heading = newHeading.current
    if (!addedField || !heading || !width) return
    reveal(heading)
    heading.focus({ preventScroll: true })
    onFieldShown()
  }, [addedField, width, colDefs, wrapRef, onFieldShown])

  function focusDraft(colId?: string) {
    requestAnimationFrame(() => {
      const scope = wrapRef.current
      if (!scope) return
      const first = () => scope.querySelector<HTMLElement>('.pool-draft-row input, .pool-draft-row select')
      const target = (colId ? scope.querySelector<HTMLElement>('[data-draft-col="' + colId + '"]') : null) ?? first()
      if (!target) return
      if (target instanceof HTMLInputElement || target instanceof HTMLSelectElement || target instanceof HTMLTextAreaElement) {
        target.focus()
        return
      }
      const inner = target.querySelector<HTMLElement>('input,select,textarea')
      if (inner) inner.focus()
    })
  }

  function toggleField(fieldId: string) {
    if (sort?.field === fieldId && visibleFields.length > 1) onSort(undefined)
    setLayout(current => {
      const hidden = current.hidden.includes(fieldId)
        ? current.hidden.filter(key => key !== fieldId)
        : [...current.hidden, fieldId]
      if (!schemaFields.some(f => !hidden.includes(f.id))) return current
      return { ...current, hidden }
    })
  }

  const endResize = useRef<() => void>()
  useEffect(() => () => endResize.current?.(), [])

  function beginResize(event: React.PointerEvent, key: string, start: number) {
    event.preventDefault()
    event.stopPropagation()
    endResize.current?.()
    const origin = event.clientX
    document.body.classList.add('pool-col-resizing')
    const move = (e: PointerEvent) => {
      const next = Math.max(80, Math.min(680, start + e.clientX - origin))
      setLayout(current => ({ ...current, widths: { ...current.widths, [key]: next } }))
    }
    const stop = () => {
      document.body.classList.remove('pool-col-resizing')
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', stop)
      window.removeEventListener('pointercancel', stop)
      window.removeEventListener('blur', stop)
      endResize.current = undefined
    }
    endResize.current = stop
    window.addEventListener('blur', stop)
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', stop)
    window.addEventListener('pointercancel', stop)
  }

  function patchCell(item: DataPoolItem, col: ColumnDef, next: any) {
    if (!col.field) return
    const obj = objectValue(item)
    const current = obj && Object.prototype.hasOwnProperty.call(obj, col.key) ? obj[col.key] : obj?.[col.name]
    if (!sameCell(current, next)) onPatchRow(item.id, { cells: { [col.key]: next } })
  }

  // 提交后移动焦点：回车下移、Tab 右移；越界时停在草稿行继续录入。
  function step(from: { itemId: string; colId: string }, dRow: number, dCol: number) {
    const rowIndex = rows.findIndex(row => row.id === from.itemId)
    const colIndex = colDefs.findIndex(col => col.id === from.colId)
    if (!dRow && !dCol) {
      setEditing(null)
      return
    }
    if (rowIndex < 0 || colIndex < 0) {
      setEditing(null)
      return
    }
    let r = rowIndex + dRow
    let c = colIndex + dCol
    while (r >= 0 && r < rows.length && c >= 0 && c < colDefs.length) {
      const field = colDefs[c].field
      if (!isPoolRowLocked(rows[r]) && objectValue(rows[r]) && isEditableField(field) && field?.field_type !== 'boolean') {
        setEditing({ itemId: rows[r].id, colId: colDefs[c].id })
        return
      }
      r += dRow
      c += dCol
    }
    setEditing(null)
    if (r === rows.length) focusDraft(colDefs[c]?.id)
  }

  function renderCell(item: DataPoolItem, col: ColumnDef) {
    const field = col.field
    const locked = isPoolRowLocked(item)
    const editable = !!field && isEditableField(field) && !locked && !!objectValue(item)
    const obj = objectValue(item)
    const value = obj && Object.prototype.hasOwnProperty.call(obj, col.key) ? obj[col.key] : obj?.[col.name]
    if (editable && activeEdit && activeEdit.itemId === item.id && activeEdit.colId === col.id && field) {
      const from = { itemId: item.id, colId: col.id }
      const close = () => setEditing(null)
      if (field.field_type === 'select') {
        return <SelectEditor field={field} initial={value} commit={next => { patchCell(item, col, next); close() }} cancel={close} />
      }
      if (field.field_type === 'secret_ref') {
        return <SecretEditor initial={value} commit={next => { patchCell(item, col, next); close() }} cancel={close} />
      }
      if (field.field_type === 'multi_select') {
        return <MultiSelectEditor field={field} initial={value} save={next => patchCell(item, col, next)} close={close} />
      }
      if (field.field_type === 'link') {
        return <LinkEditor field={field} initial={value} save={next => patchCell(item, col, next)} close={close} />
      }
      return (
        <TextEditor
          field={field}
          initial={value}
          commit={next => patchCell(item, col, next)}
          cancel={close}
          step={(dRow, dCol) => step(from, dRow, dCol)}
        />
      )
    }
    return (
      <button
        type="button"
        className="cell-value"
        data-readonly={!editable}
        disabled={busy}
        title={field && value != null && typeof value !== 'object' ? String(value) : col.name}
        onClick={() => {
          if (!editable) {
            inspect(item)
            return
          }
          if (field!.field_type === 'boolean') {
            patchCell(item, col, !value)
            return
          }
          setEditing({ itemId: item.id, colId: col.id })
        }}
        onDoubleClick={() => inspect(item)}
      >
        {renderCellContent(item, field, col.key)}
      </button>
    )
  }

  function renderRaw(item: DataPoolItem, index: number) {
    const editable = item.status === 'available' && typeof item.value === 'string'
    if (editable && editing?.itemId === item.id && editing.colId === '') {
      return <TextEditor field={{ field_type: 'text' }} initial={item.value} cancel={() => setEditing(null)}
        commit={text => onEditText(item, text)}
        step={down => {
          const next = down && rows.slice(index + 1).find(r => r.status === 'available' && typeof r.value === 'string')
          setEditing(next ? { itemId: next.id, colId: '' } : null)
          if (down && !next) focusDraft()
        }} />
    }
    return <button className="cell-value raw" title={editable ? item.raw_text : t('查看记录', 'View record')} disabled={busy}
      onClick={() => editable ? setEditing({ itemId: item.id, colId: '' }) : inspect(item)}>
      <span className="truncate">{item.raw_text}</span>
    </button>
  }

  function draftCell(col: ColumnDef) {
    const field = col.field
    if (!field || !DRAFT_TYPES.includes(field.field_type)) return <span className="pool-draft-na">—</span>
    const value = draft[field.field_key]
    const onKeyDown = (event: React.KeyboardEvent) => {
      if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
        event.preventDefault()
        void submitDraft(col.id)
      }
    }
    if (field.field_type === 'boolean') {
      return (
        <input
          type="checkbox"
          className="pool-draft-check"
          onKeyDown={onKeyDown}
          data-draft-col={col.id}
          aria-label={field.name}
          checked={!!value}
          onChange={event => setDraft({ ...draft, [field.field_key]: event.target.checked })}
        />
      )
    }
    if (field.field_type === 'select') {
      const options = (field.config?.options || []) as SelectOption[]
      return (
        <select
          data-draft-col={col.id}
          aria-label={field.name}
          value={String(value ?? '')}
          onKeyDown={onKeyDown}
          onChange={event => setDraft({ ...draft, [field.field_key]: event.target.value })}
        >
          <option value="" />
          {options.map(option => <option key={option.id} value={option.label}>{option.label}</option>)}
        </select>
      )
    }
    if (field.field_type === 'secret_ref') {
      return (
        <span className="pool-cell-editor" data-draft-col={col.id}>
          <SecretPicker value={String(value || '')} onChange={key => setDraft({ ...draft, [field.field_key]: key })} />
        </span>
      )
    }
    const first = draftCols[0]?.id === col.id
    return (
      <input
        type={field.field_type === 'number' ? 'number' : 'text'}
        step="any"
        data-draft-col={col.id}
        aria-label={field.name}
        placeholder={first ? t('输入或粘贴', 'Type or paste') : ''}
        value={value ?? ''}
        onKeyDown={onKeyDown}
        onChange={event => setDraft({ ...draft, [field.field_key]: event.target.value })}
      />
    )
  }

  async function submitDraft(colId?: string) {
    if (busy || submitting) return
    const cells: Record<string, any> = {}
    for (const col of draftCols) {
      const field = col.field!
      const raw = draft[field.field_key]
      if (field.field_type === 'boolean') {
        if (raw !== undefined) cells[field.field_key] = raw
        continue
      }
      if (raw === undefined || raw === null || String(raw).trim() === '') continue
      if (field.field_type === 'number') {
        const parsed = Number(raw)
        if (!Number.isNaN(parsed)) cells[field.field_key] = parsed
        continue
      }
      cells[field.field_key] = raw
    }
    if (hasSchema ? !Object.keys(cells).length : !rawDraft.trim()) return
    setSubmitting(true)
    const added = await onCreateRows([hasSchema ? cells : rawDraft])
    setSubmitting(false)
    if (added) {
      setDraft({})
      setRawDraft('')
      focusDraft(colId)
    }
  }

  function onPaste(event: React.ClipboardEvent) {
    if (busy || submitting || editingField?.field_type === 'json') return
    const text = event.clipboardData.getData('text/plain')
    if (!text.trim() || !/[\n\t]/.test(text)) return
    event.preventDefault()
    const target = (event.target as HTMLElement).closest<HTMLElement>('[data-draft-col]')?.dataset.draftCol
    const start = Math.max(0, visibleFields.findIndex(f => f.id === (target ?? activeEdit?.colId)))
    setPasting({ text, fields: hasSchema ? visibleFields.slice(start) : undefined })
  }

  const addLabel = t('添加字段', 'Add field')
  const columnsLabel = t('列设置', 'Columns')
  const canDraft = draftCols.length > 0 || !hasSchema
  const canSave = hasSchema ? draftCols.some(col => String(draft[col.key] ?? '').trim()) : !!rawDraft.trim()
  return <>
    <div className="pool-table-wrap" ref={wrapRef} onPaste={onPaste} aria-busy={loading} data-overflow={gridWidth > width + 1}>
      <table className="pool-table" onFocus={e => {
        const cell = e.target.closest<HTMLElement>('.pool-cell')
        if (cell && (!e.target.matches('button') || e.target.matches(':focus-visible'))) reveal(cell)
      }} aria-label={pool.name} style={{width: gridWidth}}>
        <colgroup>
          <col style={{ width: 36 }} />
          <col style={{ width: 46 }} />
          {colDefs.length ? colDefs.map((col, i) => <col key={col.id} style={{ width: widths[i] }} />) : <col />}
          <col style={{ width: 96 }} />
          <col style={{ width: 38 }} />
        </colgroup>
        <thead><tr>
          <th className="pool-check"><input type="checkbox" ref={el => { if (el) el.indeterminate = !!selected.length && !all }}
            aria-label={t('选择本页', 'Select page')} disabled={!rows.length} checked={all} onChange={() => select(all ? [] : rows.map(i => i.id))} /></th>
          <th className="pool-seq">#</th>
          {!colDefs.length && <th>{t('数据内容', 'Content')}</th>}
          {colDefs.map((col, i) => {
            const field = col.field
            const Icon = field && FIELD_TYPE_META[field.field_type]?.icon
            const direction = sort?.field === col.id ? sort.direction : undefined
            const SortIcon = direction === 'asc' ? ArrowUp : direction === 'desc' ? ArrowDown : ArrowUpDown
            const sortLabel = direction === 'asc' ? t('降序', 'Sort descending') : direction === 'desc' ? t('取消排序', 'Clear sort') : t('升序', 'Sort ascending')
            return <th key={col.id} className="pool-heading" tabIndex={-1}
              ref={addedField === col.id ? newHeading : undefined} aria-sort={direction ? direction === 'asc' ? 'ascending' : 'descending' : 'none'}>
              <div className="pool-col">
                {field ? <>
                  <button type="button" className="pool-col-head" title={col.name + ' · ' + sortLabel}
                    aria-label={col.name + ' · ' + sortLabel}
                    onClick={() => onSort(direction === 'desc' ? undefined : { field: col.id, direction: direction ? 'desc' : 'asc' })}>
                    {Icon && !direction && <Icon className="pool-field-icon" />}
                    <SortIcon className={Icon && !direction ? 'pool-sort-icon' : ''} />
                    <span>{col.name}</span>
                  </button>
                  <button type="button" className="ghost icon-btn pool-field-edit" aria-label={t('编辑字段 ', 'Edit field ') + col.name}
                    title={t('编辑字段', 'Edit field')} onClick={() => onEditField(field)}><Pencil /></button>
                  <span className="pool-col-resize" role="separator" aria-orientation="vertical"
                    aria-label={t('调整列宽', 'Resize column')}
                    onPointerDown={event => beginResize(event, col.id, widths[i])} />
                </> : <span className="pool-col-head">{col.name}</span>}
              </div>
            </th>
          })}
          <th className="pool-status-cell">{t('状态', 'Status')}</th>
          <th className="pool-actions">
            <Popover.Root>
              <Popover.Trigger className="ghost icon-btn pool-tail-btn" title={columnsLabel} aria-label={columnsLabel}>
                <Columns3 />
              </Popover.Trigger>
              <Popover.Portal>
                <Popover.Content className="ops-ui pool-menu pool-col-menu" sideOffset={6} align="end"
                  onCloseAutoFocus={event => event.preventDefault()}>
                  <Popover.Close asChild><button className="ghost" onClick={onAddField}><Plus />{addLabel}</button></Popover.Close>
                  <small className="px-2 py-1">{t('显示列', 'Visible columns')}</small>
                  {schemaFields.map(f => {
                    const visible = visibleFields.includes(f)
                    return (
                      <button key={f.id} type="button" className="ghost" aria-pressed={visible} disabled={visible && visibleFields.length === 1}
                        onClick={() => toggleField(f.id)}>
                        <span className="pool-col-check">{visible && <Check />}</span>
                        <span>{f.name}</span>
                        <small>{FIELD_TYPE_META[f.field_type]?.label}</small>
                      </button>
                    )
                  })}
                  <span className="pool-menu-sep" />
                  <button type="button" className="ghost" onClick={() => setLayout(current => ({ ...current, widths: {} }))}>
                    <RotateCcw />{t('重置列宽', 'Reset widths')}
                  </button>
                </Popover.Content>
              </Popover.Portal>
            </Popover.Root>
          </th>
        </tr></thead>
        <tbody>{rows.map((item, index) => {
          const valObj = objectValue(item)
          const locked = isPoolRowLocked(item)
          const runId = item.claim_run_id || item.consumed_by_run_id
          return (
            <tr key={item.id} data-checked={selected.includes(item.id)}>
              <td className="pool-check"><input type="checkbox" aria-label={t('选择记录 ', 'Select record ') + item.seq} checked={selected.includes(item.id)}
                onChange={e => select(e.target.checked ? [...selected, item.id] : selected.filter(k => k !== item.id))} /></td>
              <td className="pool-seq">
                <button type="button" className="ghost seq-btn" title={t('查看记录详情', 'View record details')}
                  aria-label={t('记录详情 ', 'Record details ') + item.seq} onClick={() => inspect(item)}>{item.seq}</button>
              </td>
              {colDefs.length && valObj ? colDefs.map(col => (
                <td key={col.id} className="pool-cell record-fields" data-field={col.name} data-type={col.field?.field_type}>
                  {renderCell(item, col)}
                </td>
              )) : (
                <td className="pool-cell" colSpan={colDefs.length || 1}>
                  {renderRaw(item, index)}
                </td>
              )}
              <td className="pool-status-cell">
                <button type="button" disabled={busy} data-status={item.status}
                  onClick={() => locked ? inspect(item) : onPatchRow(item.id, { status: item.status === 'available' ? 'consumed' : 'available' })}
                  className="ghost"
                  title={locked ? t('查看处理详情', 'View processing details') : t('点击切换可用/已使用状态', 'Click to toggle status')}>
                  {poolStates[item.status]}
                </button>
                {runId && <small title={item.consumed_at || runId}>{runId}</small>}
              </td>
              <td className="pool-actions">
                {item.status === 'review' ? (
                  <button disabled={busy} className="ghost icon-btn" aria-label={t('核对记录 ', 'Review record ') + item.seq}
                    title={t('核对记录', 'Review record')} onClick={() => inspect(item)}><Eye /></button>
                ) : (
                  <button disabled={busy || locked} className="ghost icon-btn danger" aria-label={t('删除记录 ', 'Delete record ') + item.seq}
                    title={t('删除记录', 'Delete record')} onClick={() => remove([item])}><Trash2 /></button>
                )}
              </td>
            </tr>
          )
        })}</tbody>
        {canDraft && <tfoot>
          <tr className="pool-draft-row" {...((submitting || busy) && { inert: '' })}>
            <td className="pool-check"><Plus size={14} /></td>
            <td className="pool-seq">{t('新增', 'New')}</td>
            {hasSchema ? colDefs.map(col => <td key={col.id} className="pool-cell">{draftCell(col)}</td>) :
              <td className="pool-cell" colSpan={colDefs.length || 1}>
                <input value={rawDraft} onChange={e => setRawDraft(e.target.value)} aria-label={t('新行内容', 'New row content')}
                  placeholder={t('输入或粘贴，回车新增', 'Type or paste, then press Enter')}
                  onKeyDown={e => { if (e.key === 'Enter' && !e.nativeEvent.isComposing) void submitDraft() }} />
              </td>}
            <td className="pool-status-cell">
              <button type="button" className="ghost" disabled={!canSave || submitting || busy} onClick={() => void submitDraft()}>
                <Check />{t('保存', 'Save')}
              </button>
            </td>
            <td className="pool-actions" />
          </tr>
        </tfoot>}
      </table>
      {loading ? <p className="p-4" role="status">{t('加载中…', 'Loading…')}</p> : !rows.length && empty}
    </div>
    {pasting && <PasteRecords {...pasting} name={pool.name} create={onCreateRows} close={() => setPasting(undefined)} />}
  </>
}

export function RecordDrawer({ pool, record, busy, close, copy, remove, save, patchRow, resolveReview }: {
  pool: DataPool
  record: DataPoolItem
  busy: boolean
  close: () => void
  copy: () => void
  remove: () => void
  save: (value: unknown) => void
  patchRow: (cells: Record<string, any>, status?: 'available' | 'consumed') => void
  resolveReview: (decision: PoolReviewDecision) => void
}) {
  const isNew = record.id === '__new__'
  const fields = pool.fields || []
  const valObj = objectValue(asTableRow(pool, record))
  const useSchema = fields.length > 0 && (isNew || !!valObj)
  const locked = isPoolRowLocked(record) || (!useSchema && record.status === 'consumed')
  const keys = keysOf(record.value)
  const simpleFields = !useSchema && keys.length > 0 && keys.every(key => typeof record.value[key] === 'string')
  const rawSource = typeof record.value === 'string' ? record.raw_text : JSON.stringify(record.value, null, 2)
  const [source, setSource] = useState(rawSource)
  const [error, report] = useState('')
  const [baseline] = useState<Record<string, any>>(() => {
    if (useSchema) {
      const base: Record<string, any> = valObj ? { ...valObj } : {}
      for (const f of fields) if (!Object.prototype.hasOwnProperty.call(base, f.field_key)) base[f.field_key] = base[f.name] ?? emptyCell(f)
      return base
    }
    return simpleFields ? { ...record.value } : {}
  })
  const [values, setValues] = useState(baseline)
  const dirty = useSchema || simpleFields ? !sameCell(values, baseline) : source !== rawSource

  function submit() {
    if (useSchema) {
      const cleaned: Record<string, any> = {}
      for (const f of fields) {
        if (READONLY_TYPES.includes(f.field_type) || (!isNew && sameCell(values[f.field_key], baseline[f.field_key]))) continue
        let v = values[f.field_key]
        if (f.field_type === 'number') {
          v = v === '' || v === null || v === undefined ? '' : Number(v)
          if (typeof v === 'number' && Number.isNaN(v)) {
            report(t(`字段「${f.name}」必须是有效数字`, `${f.name} must be a number`))
            return
          }
        }
        if (f.field_type === 'json' && typeof v === 'string' && v.trim()) {
          try { v = JSON.parse(v) }
          catch { report(t(f.name + ' 的 JSON 格式不正确', 'Invalid JSON in ' + f.name)); return }
        }
        cleaned[f.field_key] = v
      }
      report('')
      patchRow(cleaned)
      return
    }
    let value: unknown
    try {
      value = simpleFields ? values : typeof record.value === 'string' ? source : JSON.parse(source)
    } catch {
      report(t('请检查 JSON 格式。', 'Check the JSON syntax.'))
      return
    }
    if (value == null || (typeof value === 'string' && !value.trim())) {
      report(t('记录不能为空。', 'Enter a non-empty value.'))
      return
    }
    report('')
    save(value)
  }

  return (
    <OpsDialog title={isNew ? t('新增记录', 'New record') : '#' + record.seq + ' · ' + poolStates[record.status]} icon={Database} busy={busy} close={close} variant="pool-drawer">
      <div className="ops-body stack scroll" onKeyDown={e => {
        if ((e.ctrlKey || e.metaKey) && e.key === 'Enter' && !e.nativeEvent.isComposing && dirty && !locked && !busy) submit()
      }}>
        {!isNew && <small>{poolStates[record.status]} · {record.created_at}</small>}
        {locked && record.status === 'consumed' && <small>{t('在表格中切换为可用后即可编辑。', 'Set the record to Available in the table to edit it.')}</small>}
        {record.consumed_at && <p>{record.consumed_at} · {record.consumed_by_run_id}</p>}
        {isPoolRowLocked(record) && (
          <div className={'note break-all ' + (record.status === 'review' ? 'warn' : 'info')}>
            <strong>{record.status === 'review'
              ? t('本轮未确认完成，请先检查实际操作结果。', 'Completion was not confirmed. Check the actual result first.')
              : t('流程正在处理这条记录，暂时只读。', 'A workflow is processing this row. It is read-only for now.')}</strong>
            {record.claim_run_id && <div>{t('运行 ID', 'Run ID')} · {record.claim_run_id}</div>}
            {record.claim_step_id && <div>{t('步骤 ID', 'Step ID')} · {record.claim_step_id}</div>}
            {record.last_error && <div>{record.last_error}</div>}
          </div>
        )}

        {useSchema ? (
          fields.map(f => {
            const val = values[f.field_key]
            const resolved = record.resolved?.[f.field_key]
            if (READONLY_TYPES.includes(f.field_type)) {
              const display = Array.isArray(resolved) ? resolved.join(', ') : (resolved ?? '—')
              return (
                <div key={f.id} className="field">
                  <span>{f.name} <small>({FIELD_TYPE_META[f.field_type].label})</small></span>
                  <div className="px-2.5 py-1.5 rounded-lg bg-slate-100 text-slate-600 text-xs">{String(display || '—')}</div>
                </div>
              )
            }
            if (f.field_type === 'link') {
              const ids: string[] = Array.isArray(val) ? val : val ? [String(val)] : []
              const resolvedList = Array.isArray(resolved) ? resolved : []
              return (
                <div key={f.id} className="field">
                  <span>{f.name} <small>({t('跨表关联', 'Link')})</small></span>
                  {locked ? (
                    <div className="flex flex-wrap gap-1.5">
                      {resolvedList.length ? resolvedList.map((entry: any) => (
                        <span key={entry.id} className="badge info">{entry.label}</span>
                      )) : <small>{t('未关联', 'Unlinked')}</small>}
                    </div>
                  ) : (
                    <LinkCellPicker
                      targetPoolId={String(f.config?.target_pool_id || '')}
                      allowMultiple={!!f.config?.allow_multiple}
                      valueIds={ids}
                      onChange={nextIds => setValues({ ...values, [f.field_key]: nextIds })}
                    />
                  )}
                </div>
              )
            }
            if (f.field_type === 'secret_ref') {
              return (
                <label key={f.id} className="field">
                  <span>{f.name} <small>({t('凭据引用', 'Secret')})</small></span>
                  {locked ? (
                    <span className="badge warn">{val ? `🔑 ${val}` : t('未绑定', 'Unbound')}</span>
                  ) : (
                    <SecretPicker value={String(val || '')} onChange={k => setValues({ ...values, [f.field_key]: k })} />
                  )}
                </label>
              )
            }
            if (f.field_type === 'boolean') {
              return (
                <label key={f.id} className="tools">
                  <input type="checkbox" disabled={locked} checked={!!val} onChange={e => setValues({ ...values, [f.field_key]: e.target.checked })} />
                  <span>{f.name}</span>
                </label>
              )
            }
            if (f.field_type === 'select') {
              const opts = (f.config?.options || []) as SelectOption[]
              return (
                <label key={f.id} className="field">
                  {f.name}
                  <select disabled={locked} value={String(val ?? '')} onChange={e => setValues({ ...values, [f.field_key]: e.target.value })}>
                    <option value="">{t('-- 未选择 --', '-- None --')}</option>
                    {opts.map(o => <option key={o.id} value={o.label}>{o.label}</option>)}
                  </select>
                </label>
              )
            }
            if (f.field_type === 'number') {
              return (
                <label key={f.id} className="field">
                  {f.name}
                  <input type="number" step="any" readOnly={locked} value={val ?? ''} onChange={e => setValues({ ...values, [f.field_key]: e.target.value })} />
                </label>
              )
            }
            if (f.field_type === 'multi_select') {
              const opts = (f.config?.options || []) as SelectOption[]
              const list: string[] = Array.isArray(val) ? val : []
              return (
                <div key={f.id} className="field">
                  {f.name}
                  <div className="flex flex-wrap gap-1.5">
                    {opts.map(o => (
                      <button key={o.id} type="button" disabled={locked} aria-pressed={list.includes(o.label)}
                        className={'!min-h-7 !px-2 !py-1 text-xs ' + (list.includes(o.label) ? 'primary' : '')}
                        onClick={() => setValues({ ...values, [f.field_key]: list.includes(o.label) ? list.filter(v => v !== o.label) : [...list, o.label] })}>
                        {o.label}
                      </button>
                    ))}
                    {!opts.length && <small>{t('该字段还没有选项', 'No options configured')}</small>}
                  </div>
                </div>
              )
            }
            const strVal = typeof val === 'string' ? val : val == null ? '' : JSON.stringify(val)
            return (
              <label key={f.id} className="field">
                {f.name}
                <textarea className={f.field_type === 'json' ? 'font-mono' : undefined} rows={strVal.includes('\n') || f.field_type === 'json' ? 3 : 1}
                  readOnly={locked} value={strVal} onChange={e => setValues({ ...values, [f.field_key]: e.target.value })} />
              </label>
            )
          })
        ) : simpleFields ? (
          keys.map(key => (
            <label key={key} className="field">{key}
              <textarea rows={String(values[key]).includes('\n') ? 3 : 1} readOnly={locked} value={values[key]}
                onChange={e => setValues({ ...values, [key]: e.target.value })} />
            </label>
          ))
        ) : (
          <label className="field">{typeof record.value === 'string' ? t('数据内容', 'Content') : 'JSON'}
            <textarea className="font-mono" rows={isNew ? 4 : 10} autoFocus readOnly={locked} value={source} onChange={e => setSource(e.target.value)} />
          </label>
        )}
        {error && <p role="alert" className="note bad">{error}</p>}
      </div>
      <div className="ops-bottom bar">
        <div className="tools">
          {!isNew && <button onClick={copy}><Copy />{t('复制', 'Copy')}</button>}
          {!isNew && !isPoolRowLocked(record) && <button className="danger" disabled={busy} onClick={remove}><Trash2 />{t('删除', 'Delete')}</button>}
        </div>
        <div className="tools">
          {record.status === 'review' && <>
            <button disabled={busy || !record.review_id} onClick={() => resolveReview('release')}>{reviewActions.release.label}</button>
            <button className="primary" disabled={busy || !record.review_id} onClick={() => resolveReview('complete')}>{reviewActions.complete.label}</button>
          </>}
          {!locked && (
            <button title="Ctrl + Enter" className="primary" disabled={busy || !dirty} onClick={submit}>
              {isNew ? t('新增', 'Add') : t('保存', 'Save')}
            </button>
          )}
        </div>
      </div>
    </OpsDialog>
  )
}
