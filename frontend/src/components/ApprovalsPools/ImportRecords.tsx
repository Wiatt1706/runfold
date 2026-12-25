import { useRef, useState } from 'react'
import { FileUp, Upload } from 'lucide-react'
import { t } from '../../locale'
import { api } from '../../api/client'
import type { DataPool } from '../../types'
import { OpsDialog } from '../Operations'
import type { Act, PoolsProps } from './Pools'

export function ImportRecords({ pool, busy, act, notify, done, close }: {
  pool: DataPool
  busy: boolean
  act: Act
  notify: PoolsProps['onNotify']
  done: () => void
  close: () => void
}) {
  const fileInput = useRef<HTMLInputElement>(null)
  const [name, setName] = useState('')
  const [text, change] = useState('')
  const [csv, setCSV] = useState(false)
  const [preview, setPreview] = useState<unknown[]>()
  const [loading, wait] = useState(false)
  const [error, setError] = useState('')
  const [dragging, drag] = useState(false)
  function invalidate() {
    setPreview(undefined)
    setError('')
  }
  async function read(file?: File) {
    if (loading || busy) return
    wait(true)
    invalidate()
    try {
      if (file) {
        change(await file.text())
        setName(file.name)
        setCSV(/\.csv$/i.test(file.name))
      } else {
        const items = await api.previewImport(text, csv)
        const valid = items.filter(i => i != null && (typeof i !== 'string' || i.trim()))
        if (!valid.length) setError(t('没有可导入的记录，请检查内容。', 'No records found. Check the input.'))
        else setPreview(valid)
      }
    } catch (e) {
      setError(String(e))
    } finally { wait(false) }
  }
  return <OpsDialog icon={Upload} title={t('导入数据','Import data') + ' · ' + pool.name}
    busy={busy || loading} close={close} variant="pool-import">
    <fieldset className="ops-body stack scroll" disabled={busy || loading}>
      <input type="file" hidden ref={fileInput} accept=".csv,.txt,.json,.jsonl" onChange={e => {
        const file = e.target.files?.[0]
        e.target.value = ''
        if (file) void read(file)
      }}/>
      <button className="file-drop" data-drag={dragging} onClick={() => fileInput.current?.click()}
        onDragOver={e => { e.preventDefault(); drag(true) }} onDragLeave={() => drag(false)}
        onDrop={e => { e.preventDefault(); drag(false); if (e.dataTransfer.files[0]) void read(e.dataTransfer.files[0]) }}>
        <FileUp/>{name || t('拖放文件到这里，或点击选择','Drop a file or click to browse')}
        <small>CSV · TXT · JSON · JSONL</small>
      </button>
      <div className="bar">
        <strong>{t('数据内容','Records')}</strong>
        <label className="tools"><input type="checkbox" checked={csv}
          onChange={e => { setCSV(e.target.checked); invalidate() }}/>{t('CSV 首行为列名','CSV with headers')}</label>
      </div>
      <textarea rows={6} value={text} aria-label={t('数据内容','Records')} className="font-mono"
        onChange={e => { change(e.target.value); setName(''); invalidate() }}
        placeholder={t('粘贴多行文本、JSON 数组或 CSV','Paste lines of text, a JSON array or CSV')}/>
      {error && <div role="alert" className="note bad">{error}</div>}
      {preview && <div className="note info" role="status">
        <strong>{t('共 ','Records ')}{preview.length} · {t('预览前 3 条','First 3 shown')}</strong>
        <pre className="mt-2 max-h-32 overflow-auto">{preview.slice(0,3).map(v => JSON.stringify(v)).join('\n')}</pre>
      </div>}
    </fieldset>
    <div className="ops-bottom bar">
      <small>{t('追加到现有数据后','Append to existing records')}</small>
      <div className="tools">
        <button disabled={loading || busy || !text.trim()} onClick={() => read()}>{t('预览导入','Preview import')}</button>
        <button className="primary" disabled={loading || busy || !preview?.length}
          onClick={() => act(async () => {
            const r = await api.pushPoolItems(pool.id, { items: preview }, { summary: true })
            done()
            notify(t('已导入 ', 'Imported ') + r.added, 'success')
          })}>{t('确认导入','Confirm import')}</button>
      </div>
    </div>
  </OpsDialog>
}
