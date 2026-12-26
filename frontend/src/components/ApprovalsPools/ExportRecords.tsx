import { useState } from 'react'
import { Check, Download, FileJson, FileSpreadsheet } from 'lucide-react'
import { api, type PoolFilters } from '../../api/client'
import { t } from '../../locale'
import type { DataPool } from '../../types'
import { dateLabel } from './PoolDates'
import { downloadBlob, OpsDialog } from '../Operations'

const formats = [
  { id: 'xlsx', label: 'Excel', icon: FileSpreadsheet,
    hint: t('含关联名称、计算结果和队列状态', 'Includes linked labels, computed values and queue status') },
  { id: 'json', label: 'JSON', icon: FileJson,
    hint: t('保留原始值和关联 ID，可再次导入', 'Original values and link IDs for re-import') },
] as const

export function ExportRecords({ pool, selected = [], filters = {}, close }: {
  pool: DataPool & { matches?: number }
  selected?: string[]
  filters?: PoolFilters
  close: () => void
}) {
  const filtered = !!(filters.query || filters.status || filters.view_id || filters.date_field)
  const [scope, setScope] = useState(selected.length ? 'selected' : filtered ? 'filtered' : 'all')
  const [format, setFormat] = useState<'xlsx' | 'json'>('xlsx')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const count = scope === 'selected' ? selected.length : scope === 'filtered' ? pool.matches : pool.total_count
  const filename = (pool.name.replace(/[<>:"/\\|?*\x00-\x1f]/g, '_').trim() || 'Runfold') + '.' + format

  async function download() {
    if (busy || !count) return
    setBusy(true)
    setError('')
    try {
      const file = await api.exportPool(pool.id, {
        format, language: t('zh', 'en'),
        ...(scope === 'selected' ? { item_ids: selected } : {}),
        ...(scope !== 'all' ? filters : { sort_field: filters.sort_field, direction: filters.direction }),
      })
      downloadBlob(file, filename)
      close()
    } catch (e) {
      setError(String(e))
      setBusy(false)
    }
  }

  return <OpsDialog icon={Download} title={t('导出数据', 'Export data')} busy={busy} close={close} variant="pool-export">
    <fieldset className="ops-body stack scroll" disabled={busy}>
      <div className="field">
        {t('导出范围', 'Records')}
        <div className="segments">
          <button aria-pressed={scope === 'all'} onClick={() => setScope('all')}>{t('全部记录', 'All rows')} · {pool.total_count}</button>
          {filtered && <button disabled={!pool.matches} aria-pressed={scope === 'filtered'} onClick={() => setScope('filtered')}>
            {t('当前结果', 'Current results')} · {pool.matches}
          </button>}
          {!!selected.length && <button aria-pressed={scope === 'selected'} onClick={() => setScope('selected')}>
            {t('已选记录', 'Selected')} · {selected.length}
          </button>}
        </div>
        {filters.date_field && scope !== 'all' && <small>{dateLabel({ ...filters, date_field: filters.date_field })}</small>}
        {filtered && scope === 'all' && <small>{t('包含所有分页，忽略当前筛选条件。', 'Includes every page, ignoring current filters.')}</small>}
      </div>
      <div className="field">
        {t('文件格式', 'File format')}
        {formats.map(({ id, label, icon: Icon, hint }) => (
          <button key={id} className="pool-format" aria-label={label} aria-pressed={format === id}
            onClick={() => { setFormat(id); setError('') }}>
            <Icon />
            <span><strong>{label}</strong> · .{id}<small>{hint}</small></span>
            {format === id && <Check />}
          </button>
        ))}
      </div>
      <small>{t('包含隐藏列。凭据仅导出引用名称。', 'Includes hidden columns. Only credential names are exported.')}</small>
      {error && <p className="note bad" role="alert">{error}</p>}
    </fieldset>
    <div className="ops-bottom bar">
      <small className="grow truncate" title={filename}>{filename}</small>
      <div className="tools">
        <button disabled={busy} onClick={close}>{t('取消', 'Cancel')}</button>
        <button className="primary" disabled={busy || !count} onClick={download}>
          <Download />{busy ? t('准备中…', 'Preparing…') : t('下载', 'Download')}
        </button>
      </div>
    </div>
  </OpsDialog>
}
