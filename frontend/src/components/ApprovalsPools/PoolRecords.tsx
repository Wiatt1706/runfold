import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import * as Popover from '@radix-ui/react-popover'
import { Check, Columns3, Copy, Database, Eye, KeyRound, Link2, Plus, RotateCcw, Sigma, Trash2 } from 'lucide-react'
import { t } from '../../locale'
import type { DataField, DataFieldType, DataPool, DataPoolItem, DataView, PoolReviewDecision, SelectOption } from '../../types'
import { isPoolRowLocked, poolStates, reviewActions } from '../../utils/poolRows'
import { OpsDialog } from '../Operations'
import { FIELD_TYPE_META, LinkCellPicker, SecretPicker, optionToneClass } from './TableModals'

function keysOf(value: unknown) {
  return value && typeof value === 'object' && !Array.isArray(value) ? Object.keys(value) : []
}

function sharedFields(items: DataPoolItem[]) {
  const keys = keysOf(items[0]?.value)
  if (!keys.length || keys.length > 6 || keys.some(key => !key.trim())) return []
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
  text: 200,
  number: 108,
  boolean: 96,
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

function emptyCell(field: DataField) {
  if (field.field_type === 'boolean') return false
  if (field.field_type === 'link' || field.field_type === 'multi_select') return []
  return ''
}

function isEditableField(field?: DataField) {
  return !!field && !READONLY_TYPES.includes(field.field_type)
}

function cellText(field: DataField, value: any) {
  if (value === undefined || value === null) return ''
  if (field.field_type === 'json' || typeof value === 'object') {
    return typeof value === 'string' ? value : JSON.stringify(value)
  }
  return String(value)
}

function parseCell(field: DataField, text: string) {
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

function importCell(field: DataField, raw: string) {
  const text = raw.trim()
  if (!text) return undefined
  if (field.field_type === 'number') {
    const n = Number(text)
    return Number.isNaN(n) ? undefined : n
  }
  if (field.field_type === 'boolean') return /^(1|true|yes|y|on|是|✓)$/i.test(text)
  if (field.field_type === 'multi_select') return text.split(/[,;、]/).map(s => s.trim()).filter(Boolean)
  if (field.field_type === 'json') {
    try { return JSON.parse(text) } catch { return text }
  }
  return text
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
  onAddField: () => void
  onEditField: (field: DataField) => void
  onPatchRow: (itemId: string, patch: { cells?: Record<string, any>; status?: 'available' | 'consumed' }) => void
  onCreateRow: (cells: Record<string, any>) => Promise<boolean>
  onCreateRows: (cells: Record<string, any>[]) => void
  addSignal: number
}

function renderCellContent(item: DataPoolItem, field: DataField | undefined, fallbackKey: string) {
  const valObj = objectValue(item)
  if (!valObj) return '—'
  const key = field?.field_key || fallbackKey
  const rawVal = valObj[key]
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
  field: DataField
  initial: any
  commit: (next: any) => void
  cancel: () => void
  step: (row: number, col: number) => void
}) {
  const ref = useRef<HTMLInputElement & HTMLTextAreaElement>(null)
  const done = useRef(false)
  const [text, setText] = useState(() => cellText(field, initial))
  const [bad, setBad] = useState('')
  const multiline = field.field_type === 'json'
  useEffect(() => {
    ref.current?.focus()
    ref.current?.select()
  }, [])
  function submit(row: number, col: number) {
    if (done.current) return
    let next: any
    try {
      next = parseCell(field, text)
    } catch {
      setBad(t('JSON 格式不正确', 'Invalid JSON'))
      return
    }
    if (field.field_type === 'number' && typeof next === 'number' && Number.isNaN(next)) {
      setBad(t('请输入数字', 'Enter a number'))
      return
    }
    done.current = true
    commit(next)
    step(row, col)
  }
  function onKeyDown(event: React.KeyboardEvent) {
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
    autoFocus: true,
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
  pool, view, rows, busy, selected, select, inspect, remove,
  onAddField, onEditField, onPatchRow, onCreateRow, onCreateRows, addSignal,
}: TableProps) {
  const [wrapRef, width] = useElementWidth<HTMLDivElement>()
  const [layout, setLayout] = useState<ColumnLayout>(() => readColumnLayout(pool.id))
  const [colsOpen, setColsOpen] = useState(false)
  const [editing, setEditing] = useState<{ itemId: string; colId: string } | null>(null)
  const [draft, setDraft] = useState<Record<string, any>>({})

  useEffect(() => {
    try {
      localStorage.setItem(COLUMN_LAYOUT_PREFIX + pool.id, JSON.stringify(layout))
    } catch { /* storage may be unavailable */ }
  }, [pool.id, layout])

  useEffect(() => {
    setEditing(null)
    setDraft({})
  }, [pool.id, view?.id])

  const schemaFields = (pool.fields || []).filter(f => !(view?.hidden_fields || []).includes(f.id))
  const hasSchema = schemaFields.length > 0
  const visibleFields = schemaFields.filter(f => !layout.hidden.includes(f.id))
  const fallbackKeys = hasSchema ? [] : sharedFields(rows)
  const colDefs: ColumnDef[] = hasSchema
    ? visibleFields.map(f => ({ id: f.id, key: f.field_key, name: f.name, field: f }))
    : fallbackKeys.map(k => ({ id: k, key: k, name: k }))

  const widthKey = (col: ColumnDef) => col.field ? col.field.id : 'key:' + col.key
  const widthOf = (col: ColumnDef) => layout.widths[widthKey(col)]
    ?? (col.field ? DEFAULT_COLUMN_WIDTH[col.field.field_type] : 180)

  const compact = width > 0 && width < 560
  const tight = width > 0 && width < 440
  const renderedCols = compact ? colDefs.slice(0, 2) : colDefs
  const columns = {
    gridTemplateColumns: compact
      ? 'minmax(0,1fr)'
      : colDefs.map(col => `minmax(0,${widthOf(col)}px)`).join(' ') + ' minmax(0,1fr)',
  }

  const all = rows.length > 0 && rows.every(i => selected.includes(i.id))
  const draftCols = colDefs.filter(col => col.field && DRAFT_TYPES.includes(col.field.field_type))
  const activeEdit = editing && rows.some(row => row.id === editing.itemId) && colDefs.some(col => col.id === editing.colId)
    ? editing
    : null
  const editingField = activeEdit ? colDefs.find(col => col.id === activeEdit.colId)?.field : undefined

  function focusDraft(colId?: string) {
    requestAnimationFrame(() => {
      const scope = wrapRef.current
      if (!scope) return
      const first = () => scope.querySelector<HTMLElement>('.pool-draft-row input:not([type=checkbox]), .pool-draft-row select')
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

  useEffect(() => {
    if (addSignal) focusDraft()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [addSignal])

  function toggleField(fieldId: string) {
    setLayout(current => {
      const hidden = current.hidden.includes(fieldId)
        ? current.hidden.filter(key => key !== fieldId)
        : [...current.hidden, fieldId]
      if (!schemaFields.some(f => !hidden.includes(f.id))) return current
      return { ...current, hidden }
    })
  }

  function beginResize(event: React.PointerEvent, key: string, start: number) {
    event.preventDefault()
    event.stopPropagation()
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
    }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', stop)
  }

  function patchCell(item: DataPoolItem, col: ColumnDef, next: any) {
    if (!col.field) return
    const current = objectValue(item)?.[col.key]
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
    const nextRow = rowIndex + dRow
    const nextCol = colIndex + dCol
    if (nextCol < 0 || nextCol >= colDefs.length) {
      setEditing(null)
      return
    }
    if (nextRow >= rows.length) {
      setEditing(null)
      focusDraft(colDefs[nextCol].id)
      return
    }
    if (nextRow < 0) {
      setEditing(null)
      return
    }
    setEditing({ itemId: rows[nextRow].id, colId: colDefs[nextCol].id })
  }

  function renderCell(item: DataPoolItem, col: ColumnDef) {
    const field = col.field
    const locked = isPoolRowLocked(item)
    const editable = !!field && isEditableField(field) && !locked && !compact && !!objectValue(item)
    const value = objectValue(item)?.[col.key]
    if (activeEdit && activeEdit.itemId === item.id && activeEdit.colId === col.id && field) {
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
        title={editable ? t('点击直接编辑', 'Click to edit') : col.name}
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

  function draftCell(col: ColumnDef) {
    const field = col.field
    if (!field || !DRAFT_TYPES.includes(field.field_type)) return <span className="pool-draft-na">—</span>
    const value = draft[field.field_key]
    const onKeyDown = (event: React.KeyboardEvent) => {
      if (event.key === 'Enter') {
        event.preventDefault()
        void submitDraft(col.id)
      }
    }
    if (field.field_type === 'boolean') {
      return (
        <input
          type="checkbox"
          className="pool-draft-check"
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
        placeholder={first ? t('输入后回车新增，可直接粘贴多行', 'Type and press Enter, or paste rows') : ''}
        value={value ?? ''}
        onKeyDown={onKeyDown}
        onChange={event => setDraft({ ...draft, [field.field_key]: event.target.value })}
      />
    )
  }

  async function submitDraft(colId?: string) {
    const cells: Record<string, any> = {}
    for (const col of draftCols) {
      const field = col.field!
      const raw = draft[field.field_key]
      if (field.field_type === 'boolean') {
        if (raw === true) cells[field.field_key] = true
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
    if (!Object.keys(cells).length) return
    if (await onCreateRow(cells)) {
      setDraft({})
      focusDraft(colId)
    }
  }

  // 表格内直接粘贴多行（Tab 分列）即可批量追加，等同本地表格软件。
  function onPaste(event: React.ClipboardEvent) {
    if (!hasSchema || compact || editingField?.field_type === 'json') return
    const text = event.clipboardData.getData('text/plain')
    if (!text || !/[\n\t]/.test(text) || !draftCols.length) return
    event.preventDefault()
    const cells = text.split(/\r?\n/).map(line => line.replace(/\r$/, '')).filter(line => line.trim())
      .map(line => {
        const parts = line.includes('\t') ? line.split('\t') : [line]
        const row: Record<string, any> = {}
        parts.forEach((part, index) => {
          const field = draftCols[index]?.field
          if (!field) return
          const value = importCell(field, part)
          if (value !== undefined) row[field.field_key] = value
        })
        return row
      })
      .filter(row => Object.keys(row).length)
    if (cells.length) onCreateRows(cells)
  }

  const showSeq = !tight
  const showActions = !tight
  const addLabel = t('添加字段', 'Add field')

  return (
    <div className="pool-table-wrap" ref={wrapRef} onPaste={onPaste}>
      <table className="pool-table">
        <colgroup>
          <col style={{ width: 38 }} />
          {showSeq && <col style={{ width: 52 }} />}
          <col />
          <col style={{ width: compact ? 76 : 112 }} />
          {showActions && <col style={{ width: 46 }} />}
          {hasSchema && <col style={{ width: 72 }} />}
        </colgroup>
        <thead><tr>
          <th className="pool-check"><input type="checkbox" ref={el => { if (el) el.indeterminate = !!selected.length && !all }}
            aria-label={t('选择本页', 'Select page')} checked={all} onChange={() => select(all ? [] : rows.map(i => i.id))} /></th>
          {showSeq && <th className="pool-seq">#</th>}
          <th className="pool-data-head">
            {!colDefs.length ? (
              <div className="flex items-center justify-between gap-2">
                <span className="raw-cell">{t('数据内容', 'Content')}</span>
                <button type="button" onClick={onAddField}
                  className="ghost !px-1.5 !py-0.5 !min-h-0 text-[11px] text-blue-600"
                  title={addLabel}>
                  <Plus className="w-3 h-3" />{t('添加列', 'Add field')}
                </button>
              </div>
            ) : compact ? (
              <span className="pool-head-compact" title={colDefs[0]?.name}>{colDefs[0]?.name}</span>
            ) : (
              <div className="record-fields pool-head-grid" style={columns}>
                {colDefs.map(col => {
                  const Icon = col.field ? FIELD_TYPE_META[col.field.field_type]?.icon : null
                  return (
                    <div className="pool-col" key={col.id}>
                      {col.field ? (
                        <button type="button" className="pool-col-head"
                          title={`${col.name} (${FIELD_TYPE_META[col.field.field_type]?.label || col.field.field_type})`}
                          onClick={() => onEditField(col.field!)}>
                          {Icon && <Icon />}
                          <span>{col.name}</span>
                        </button>
                      ) : (
                        <span className="pool-col-head" title={col.name}><span>{col.name}</span></span>
                      )}
                      {col.field && <span className="pool-col-resize" role="separator" aria-orientation="vertical"
                        aria-label={t('调整列宽', 'Resize column')}
                        onPointerDown={event => beginResize(event, widthKey(col), widthOf(col))} />}
                    </div>
                  )
                })}
              </div>
            )}
          </th>
          <th className="pool-status-cell">{t('状态', 'Status')}</th>
          {showActions && <th className="pool-actions" aria-label={t('操作', 'Actions')} />}
          {hasSchema && <th className="pool-tail">
            <button type="button" className="ghost icon-btn pool-tail-btn" title={addLabel} aria-label={addLabel} onClick={onAddField}>
              <Plus />
            </button>
            <Popover.Root open={colsOpen} onOpenChange={setColsOpen}>
              <Popover.Trigger className="ghost icon-btn pool-tail-btn" title={t('列设置', 'Columns')} aria-label={t('列设置', 'Columns')}>
                <Columns3 />
              </Popover.Trigger>
              <Popover.Portal>
                <Popover.Content className="ops-ui pool-menu pool-col-menu" sideOffset={6} align="end">
                  <small className="px-2 py-1">{t('显示列', 'Visible columns')}</small>
                  {schemaFields.map(f => {
                    const visible = !layout.hidden.includes(f.id)
                    return (
                      <button key={f.id} type="button" className="ghost" aria-pressed={visible} onClick={() => toggleField(f.id)}>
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
          </th>}
        </tr></thead>
        <tbody>{rows.map(item => {
          const valObj = objectValue(item)
          const locked = isPoolRowLocked(item)
          const runId = item.claim_run_id || item.consumed_by_run_id
          return (
            <tr key={item.id} data-checked={selected.includes(item.id)}>
              <td className="pool-check"><input type="checkbox" aria-label={t('选择记录 ', 'Select record ') + item.seq} checked={selected.includes(item.id)}
                onChange={e => select(e.target.checked ? [...selected, item.id] : selected.filter(k => k !== item.id))} /></td>
              {showSeq && <td className="pool-seq">
                <button type="button" className="ghost seq-btn" title={t('查看记录详情', 'View record details')}
                  aria-label={t('记录详情 ', 'Record details ') + item.seq} onClick={() => inspect(item)}>{item.seq}</button>
              </td>}
              <td className="pool-data-cell">
                {colDefs.length && valObj ? (
                  <div className="record-fields" style={columns} data-compact={compact}>
                    {renderedCols.map(col => (
                      <span key={col.id} className="pool-cell" data-field={col.name}>
                        {renderCell(item, col)}
                      </span>
                    ))}
                  </div>
                ) : (
                  <button className="cell-value raw" title={t('查看记录', 'View record')} onClick={() => inspect(item)}>
                    <pre className="raw-cell">{item.raw_text}</pre>
                  </button>
                )}
              </td>
              <td className="pool-status-cell">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => locked ? inspect(item) : onPatchRow(item.id, { status: item.status === 'available' ? 'consumed' : 'available' })}
                  className="ghost !p-0 !min-h-0"
                  title={locked ? t('查看处理详情', 'View processing details') : t('点击切换可用/已使用状态', 'Click to toggle status')}
                >
                  <span className={'badge ' + ({ available: 'ok', consumed: '', claimed: 'info', review: 'warn' })[item.status]}>
                    {poolStates[item.status]}
                  </span>
                </button>
                {runId && <small title={item.consumed_at || runId}>{runId}</small>}
              </td>
              {showActions && <td className="pool-actions">
                {item.status === 'review' ? (
                  <button disabled={busy} className="ghost icon-btn" aria-label={t('核对记录 ', 'Review record ') + item.seq}
                    title={t('核对记录', 'Review record')} onClick={() => inspect(item)}><Eye /></button>
                ) : (
                  <button disabled={busy || locked} className="ghost icon-btn danger" aria-label={t('删除记录 ', 'Delete record ') + item.seq}
                    title={t('删除记录', 'Delete record')} onClick={() => remove([item])}><Trash2 /></button>
                )}
              </td>}
              {hasSchema && <td />}
            </tr>
          )
        })}
        </tbody>
        {hasSchema && !compact && (
          <tfoot>
            <tr className="pool-draft-row">
              <td className="pool-check"><Plus className="w-3.5 h-3.5" /></td>
              {showSeq && <td className="pool-seq">+</td>}
              <td className="pool-data-cell">
                <div className="record-fields" style={columns}>
                  {colDefs.map(col => (
                    <span key={col.id} className="pool-cell" data-field={col.name}>
                      {draftCell(col)}
                    </span>
                  ))}
                </div>
              </td>
              <td className="pool-status-cell"><small>{t('新增', 'New')}</small></td>
              {showActions && <td className="pool-actions" />}
              <td />
            </tr>
          </tfoot>
        )}
      </table>
    </div>
  )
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
  const locked = isPoolRowLocked(record)
  const valObj = objectValue(record)
  const useSchema = fields.length > 0 && (isNew || !!valObj)
  const keys = keysOf(record.value)
  const simpleFields = !useSchema && keys.length > 0 && keys.every(key => typeof record.value[key] === 'string')
  const rawSource = typeof record.value === 'string' ? record.raw_text : JSON.stringify(record.value, null, 2)
  const [source, setSource] = useState(rawSource)
  const [error, report] = useState('')
  const [baseline] = useState<Record<string, any>>(() => {
    if (useSchema) {
      const base: Record<string, any> = valObj ? { ...valObj } : {}
      for (const f of fields) if (!(f.field_key in base)) base[f.field_key] = emptyCell(f)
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
        if (READONLY_TYPES.includes(f.field_type)) continue
        let v = values[f.field_key]
        if (f.field_type === 'number') {
          v = v === '' || v === null || v === undefined ? '' : Number(v)
          if (typeof v === 'number' && Number.isNaN(v)) {
            report(t(`字段「${f.name}」必须是有效数字`, `${f.name} must be a number`))
            return
          }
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
      <div className="ops-body stack scroll">
        {!isNew && <small>{poolStates[record.status]} · {record.created_at}</small>}
        {record.consumed_at && <p>{record.consumed_at} · {record.consumed_by_run_id}</p>}
        {locked && (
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
            <textarea className="font-mono" rows={10} readOnly={locked} value={source} onChange={e => setSource(e.target.value)} />
          </label>
        )}
        {error && <p role="alert" className="note bad">{error}</p>}
      </div>
      <div className="ops-bottom bar">
        <div className="tools">
          {!isNew && <button onClick={copy}><Copy />{t('复制', 'Copy')}</button>}
          {!isNew && !locked && <button className="danger" disabled={busy} onClick={remove}><Trash2 />{t('删除', 'Delete')}</button>}
        </div>
        <div className="tools">
          {record.status === 'review' && <>
            <button disabled={busy || !record.review_id} onClick={() => resolveReview('release')}>{reviewActions.release.label}</button>
            <button className="primary" disabled={busy || !record.review_id} onClick={() => resolveReview('complete')}>{reviewActions.complete.label}</button>
          </>}
          {!locked && (
            <button className="primary" disabled={busy || !dirty} onClick={submit}>
              {isNew ? t('新增', 'Add') : t('保存', 'Save')}
            </button>
          )}
        </div>
      </div>
    </OpsDialog>
  )
}
