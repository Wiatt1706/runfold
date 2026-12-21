import { useMemo, useState } from 'react'
import { ClipboardPaste } from 'lucide-react'
import { t } from '../../locale'
import type { DataField } from '../../types'
import { OpsDialog } from '../Operations'

export type NewRows = (Record<string, unknown> | string)[]

// Spreadsheet cells may contain quoted tabs, double quotes and line breaks.
function readCells(text: string) {
  const rows: string[][] = []
  let row: string[] = []
  const cell = /(?:"((?:[^"]|"")*)"|([^\t\r\n]*))(\t|\r\n?|\n|$)/y
  while (cell.lastIndex < text.length) {
    const match = cell.exec(text)
    if (!match) throw new Error(t('无法读取粘贴内容', 'Could not read clipboard data'))
    const [, quoted, plain, end] = match
    row.push(quoted === undefined ? plain : quoted.replace(/""/g, '"'))
    if (end === '\t' && cell.lastIndex === text.length) row.push('')
    if (end !== '\t' || cell.lastIndex === text.length) {
      if (row.some(value => value.trim())) rows.push(row)
      row = []
    }
  }
  return rows
}

function parseValue(field: DataField, raw: string) {
  const text = raw.trim()
  switch (field.field_type) {
    case 'lookup': case 'rollup': case 'link':
      throw new Error(t('关联列和计算列不能直接粘贴', 'Cannot paste into linked or calculated columns'))
    case 'number':
      if (!Number.isFinite(Number(text))) throw new Error(t('请输入数字', 'Enter a number'))
      return Number(text)
    case 'boolean':
      if (/^(1|true|yes|y|on|是|✓)$/i.test(text)) return true
      if (/^(0|false|no|n|off|否|×)$/i.test(text)) return false
      throw new Error(t('请输入是或否', 'Enter yes or no'))
    case 'multi_select': return text.split(/[,;、]/).map(s => s.trim()).filter(Boolean)
    case 'json':
      try { return JSON.parse(text) }
      catch { throw new Error(t('JSON 格式不正确', 'Invalid JSON')) }
    default: return raw
  }
}

function mapRows(rows: string[][], fields: DataField[] | undefined, header: boolean): NewRows {
  if (!fields && rows.every(row => row.length === 1)) return rows.map(row => row[0])
  const names = header ? rows[0].map(v => v.trim()) : []
  if (header && (names.some(v => !v) || new Set(names).size !== names.length)) {
    throw new Error(t('首行列名不能为空或重复。', 'Column names must be unique and non-empty.'))
  }
  return rows.slice(header ? 1 : 0).map((values, i) => {
    const item: Record<string, unknown> = Object.create(null)
    values.forEach((value, index) => {
      const field = fields?.[index]
      const name = names[index] ?? t('列', 'Column ') + (index + 1)
      if (!value.trim() && fields) return
      if ((fields && !field) || (header && index >= names.length)) {
        throw new Error(t('粘贴内容超出可用列，请检查起始列和列数。', 'Check the starting column and number of columns.'))
      }
      if (!field) item[name] = value
      else {
        try { item[field.field_key] = parseValue(field, value) }
        catch (e) {
          throw new Error('#' + (i + 1) + ' · ' + field.name + ' · ' + (e as Error).message)
        }
      }
    })
    return item
  })
}

export function PasteRecords({ name, text, fields, create, close }: {
  name: string
  text: string
  fields?: DataField[]
  create: (items: NewRows) => Promise<boolean>
  close: () => void
}) {
  const [busy, setBusy] = useState(false)
  const [header, setHeader] = useState(false)
  const cells = useMemo(() => readCells(text), [text])
  const canUseHeader = !fields && cells.length > 1 && cells.some(row => row.length > 1)
  const { items, error } = useMemo(() => {
    try { return { items: mapRows(cells, fields, header) } }
    catch (e) { return { error: (e as Error).message } }
  }, [cells, fields, header])
  function label(key: string) {
    return fields?.find(f => f.field_key === key)?.name ?? key
  }
  return <OpsDialog icon={ClipboardPaste} title={t('追加到 ', 'Append to ') + name} busy={busy} close={close}>
    <div className="ops-body stack scroll">
      {canUseHeader && <label className="tools">
        <input type="checkbox" checked={header} disabled={busy} onChange={e => setHeader(e.target.checked)} />
        {t('首行用作列名', 'Use first row as column names')}
      </label>}
      {error && <p role="alert" className="note bad">{error}</p>}
      {items && <>
        <strong>{t('将新增 ', 'Add ')}{items.length}{t(' 行，预览前 3 行', ' rows · First 3 shown')}</strong>
        {items.slice(0, 3).map((row, i) => <div className="note code-block" key={i}>
          {typeof row === 'string' ? row : Object.entries(row).map(([k,v]) => (
            <div key={k}><small>{label(k)} · </small>{typeof v === 'object' ? JSON.stringify(v) : String(v)}</div>
          ))}
        </div>)}
      </>}
    </div>
    <div className="ops-bottom tools justify-end">
      <button disabled={busy} onClick={close}>{t('取消', 'Cancel')}</button>
      <button className="primary" disabled={busy || !items?.length} onClick={async () => {
        if (!items) return
        setBusy(true)
        if (await create(items)) close()
        setBusy(false)
      }}>{t('确认追加', 'Append rows')}</button>
    </div>
  </OpsDialog>
}
