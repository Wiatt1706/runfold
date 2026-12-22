import { useEffect, useState } from 'react'
import {
  Check, Columns3, Eye, Filter, Hash, KeyRound, Link2, ListFilter, Plus, Sigma,
  Tag, ToggleLeft, Trash2, Type, X,
} from 'lucide-react'
import { api } from '../../api/client'
import { t } from '../../locale'
import { isPoolRowLocked, poolStates } from '../../utils/poolRows'
import type { DataField, DataFieldType, DataPool, DataPoolItem, DataView, SelectOption, VariableItem, ViewFilterRule } from '../../types'
import { OpsDialog } from '../Operations'

export const FIELD_TYPE_META: Record<DataFieldType, { label: string; icon: typeof Type; hint: string }> = {
  text: { label: t('文本', 'Text'), icon: Type, hint: t('普通字符串或多行文本', 'Plain or multi-line text') },
  number: { label: t('数字', 'Number'), icon: Hash, hint: t('整数或小数，支持聚合求和', 'Numeric values for rollup math') },
  boolean: { label: t('勾选框', 'Checkbox'), icon: ToggleLeft, hint: t('是 / 否 状态标记', 'True / false toggle') },
  select: { label: t('单选标签', 'Single select'), icon: Tag, hint: t('预定义选项，适合做阶段状态机', 'Predefined tags for stages') },
  multi_select: { label: t('多选标签', 'Multi select'), icon: Tag, hint: t('可同时选择多个标签', 'Multiple tags per row') },
  secret_ref: { label: t('凭据引用', 'Secret ref'), icon: KeyRound, hint: t('安全引用密钥库中的凭据，导出不泄密', 'Reference Vault secret safely') },
  link: { label: t('跨表关联', 'Link table'), icon: Link2, hint: t('关联另一张数据表，并自动建立反向关联', 'Link rows from another table') },
  lookup: { label: t('引用字段', 'Lookup'), icon: Eye, hint: t('沿关联字段自动带出目标表的某一列', 'Pull field from linked row') },
  rollup: { label: t('统计聚合', 'Rollup'), icon: Sigma, hint: t('对关联的多条记录计数、求和或拼接', 'Count, sum, avg or join linked rows') },
  json: { label: 'JSON', icon: Columns3, hint: t('任意嵌套 JSON 结构', 'Structured JSON') },
}

const OPTION_COLORS: Record<string, string> = {
  blue: 'bg-blue-50 text-blue-700 border-blue-200',
  emerald: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  amber: 'bg-amber-50 text-amber-800 border-amber-200',
  rose: 'bg-rose-50 text-rose-700 border-rose-200',
  violet: 'bg-violet-50 text-violet-700 border-violet-200',
  cyan: 'bg-cyan-50 text-cyan-800 border-cyan-200',
  slate: 'bg-slate-100 text-slate-700 border-slate-200',
}

export function optionToneClass(color?: string) {
  return OPTION_COLORS[color || 'blue'] || OPTION_COLORS.blue
}

export function FieldDialog({
  pool,
  allPools,
  field,
  busy,
  onSave,
  onDelete,
  close,
}: {
  pool: DataPool
  allPools: DataPool[]
  field: DataField | null
  busy: boolean
  onSave: (payload: {
    name: string
    field_key?: string
    field_type: DataFieldType
    config: Record<string, any>
    create_reverse?: boolean
  }) => void
  onDelete?: () => void
  close: () => void
}) {
  const existingFields = pool.fields || []
  const linkFields = existingFields.filter(f => f.field_type === 'link')
  const otherPools = allPools.filter(p => p.id !== pool.id)

  const [name, setName] = useState(field?.name || '')
  const [fieldType, setFieldType] = useState<DataFieldType>(field?.field_type || 'text')
  const [optionsText, setOptionsText] = useState(() => {
    const opts = (field?.config?.options || []) as SelectOption[]
    return opts.map(o => o.label).join('\n')
  })
  const [targetPoolId, setTargetPoolId] = useState<string>(field?.config?.target_pool_id || otherPools[0]?.id || '')
  const [allowMultiple, setAllowMultiple] = useState<boolean>(!!field?.config?.allow_multiple)
  const [createReverse, setCreateReverse] = useState<boolean>(true)
  const [linkFieldId, setLinkFieldId] = useState<string>(field?.config?.link_field_id || linkFields[0]?.id || '')
  const [targetFieldId, setTargetFieldId] = useState<string>(field?.config?.target_field_id || '')
  const [agg, setAgg] = useState<string>(field?.config?.agg || 'count')

  const selectedLinkField = linkFields.find(f => f.id === linkFieldId)
  const linkedPool = allPools.find(p => p.id === selectedLinkField?.config?.target_pool_id)
  const linkedPoolFields = linkedPool?.fields || []

  useEffect(() => {
    if ((fieldType === 'lookup' || fieldType === 'rollup') && linkedPoolFields.length && !linkedPoolFields.some(f => f.id === targetFieldId)) {
      setTargetFieldId(linkedPoolFields[0].id)
    }
  }, [fieldType, linkFieldId, linkedPoolFields, targetFieldId])

  const duplicate = existingFields.some(f => f.id !== field?.id &&
    (f.name === name.trim() || f.field_key === name.trim()))
  const options = optionsText.split(/\r?\n/).map(s => s.trim()).filter(Boolean)
  const needsOptions = fieldType === 'select' || fieldType === 'multi_select'
  const needsTarget = fieldType === 'lookup' || (fieldType === 'rollup' && agg !== 'count')
  const issue = duplicate ? t('字段名称已被使用，请换一个名称。', 'This field name is already in use.')
    : needsOptions && new Set(options).size !== options.length ? t('选项不能重复。', 'Option labels must be unique.')
    : fieldType === 'link' && !otherPools.length ? t('请先创建另一张数据表。', 'Create a second table to link to.')
    : needsTarget && selectedLinkField && !linkedPoolFields.length ? t('请先为目标表添加字段。', 'Add fields to the target table first.')
    : ''
  const disabled = busy || !name.trim() || !!issue || (needsOptions && !options.length)
    || (fieldType === 'link' && !targetPoolId)
    || ((fieldType === 'lookup' || fieldType === 'rollup') && !selectedLinkField)
    || (needsTarget && !linkedPoolFields.some(f => f.id === targetFieldId))

  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    if (disabled) return
    let config: Record<string, any> = {}
    if (fieldType === 'select' || fieldType === 'multi_select') {
      const palette = ['blue', 'emerald', 'amber', 'rose', 'violet', 'cyan']
      const prevOpts = (field?.config?.options || []) as SelectOption[]
      const ids = new Set(prevOpts.map(o => o.id))
      let serial = 1
      config.options = options.map((label, idx) => {
        const prev = prevOpts.find(o => o.label === label)
        if (prev) return prev
        while (ids.has('opt_' + serial)) serial++
        return { id: 'opt_' + serial++, label, color: palette[idx % palette.length] }
      })
    } else if (fieldType === 'link') {
      config = { target_pool_id: targetPoolId, allow_multiple: allowMultiple }
      if (field?.config?.reverse_field_id) config.reverse_field_id = field.config.reverse_field_id
    } else if (fieldType === 'lookup') {
      config = { link_field_id: linkFieldId, target_field_id: targetFieldId }
    } else if (fieldType === 'rollup') {
      config = { link_field_id: linkFieldId, target_field_id: agg === 'count' ? '' : targetFieldId, agg }
    }
    onSave({
      name: name.trim(),
      field_type: fieldType,
      config,
      create_reverse: !field && fieldType === 'link' ? createReverse : undefined,
    })
  }

  return (
    <OpsDialog variant="field-form" icon={Columns3} title={field ? t('编辑字段', 'Edit field') : t('添加字段', 'Add field')} busy={busy} close={close}>
      <form onSubmit={submit}>
        <div className="ops-body stack scroll">
          <label className="field">
            {t('字段名称', 'Field name')}
            <input
              autoFocus
              required
              value={name}
              onChange={e => setName(e.target.value)}
              placeholder={t('例如 绑定代理 / 阶段状态 / 密码', 'e.g. Proxy / Stage / Password')}
            />
          </label>
          {field && (
            <small>
              {t('模板变量路径：', 'Template key: ')}
              <code>{'{{row.' + field.field_key + '}}'}</code>
            </small>
          )}

          <div className="field">
            {t('字段类型', 'Field type')}
            <div className="field-types">
              {(Object.keys(FIELD_TYPE_META) as DataFieldType[]).map(k => {
                const meta = FIELD_TYPE_META[k]
                const Icon = meta.icon
                const disabled = !!field && ['link', 'lookup', 'rollup'].includes(field.field_type) !== ['link', 'lookup', 'rollup'].includes(k)
                return (
                  <button
                    key={k}
                    type="button"
                    disabled={disabled}
                    aria-pressed={fieldType === k}
                    onClick={() => setFieldType(k)}
                    className="!justify-start !px-2.5 !py-2 text-left"
                    title={meta.hint}
                  >
                    <Icon />
                    <span className="truncate">{meta.label}</span>
                  </button>
                )
              })}
            </div>
            <small>{FIELD_TYPE_META[fieldType].hint}</small>
          </div>

          {(fieldType === 'select' || fieldType === 'multi_select') && (
            <label className="field">
              {t('选项列表（每行一个）', 'Options (one per line)')}
              <textarea
                rows={4}
                value={optionsText}
                onChange={e => setOptionsText(e.target.value)}
                placeholder={'待处理\n进行中\n已完成\n失败'}
              />
            </label>
          )}

          {fieldType === 'link' && (
            <div className="stack">
              <label className="field">
                {t('关联目标数据表', 'Target table')}
                <select value={targetPoolId} onChange={e => setTargetPoolId(e.target.value)} disabled={!!field}>
                  <option value="">{t('-- 请选择目标表 --', '-- Select table --')}</option>
                  {otherPools.map(p => (
                    <option key={p.id} value={p.id}>
                      {p.name} ({p.total_count})
                    </option>
                  ))}
                </select>
              </label>
              <label className="tools">
                <input type="checkbox" checked={allowMultiple} onChange={e => setAllowMultiple(e.target.checked)} />
                <span>{t('允许每行关联多条记录（1对多）', 'Allow linking multiple rows')}</span>
              </label>
              {!field && (
                <label className="tools">
                  <input type="checkbox" checked={createReverse} onChange={e => setCreateReverse(e.target.checked)} />
                  <span>{t('自动在目标表创建反向关联列', 'Create reverse link field in target table')}</span>
                </label>
              )}
            </div>
          )}

          {(fieldType === 'lookup' || fieldType === 'rollup') && (
            <div className="stack">
              {!linkFields.length ? (
                <p className="note warn">{t('请先为当前表添加一个「跨表关联」字段，再引用或统计目标表数据。', 'Add a Link field first before creating a Lookup or Rollup.')}</p>
              ) : (
                <>
                  <label className="field">
                    {t('通过哪个关联字段', 'Via link field')}
                    <select value={linkFieldId} onChange={e => setLinkFieldId(e.target.value)}>
                      {linkFields.map(lf => (
                        <option key={lf.id} value={lf.id}>{lf.name}</option>
                      ))}
                    </select>
                  </label>
                  {fieldType === 'rollup' && (
                    <label className="field">
                      {t('聚合方式', 'Aggregation')}
                      <select value={agg} onChange={e => setAgg(e.target.value)}>
                        <option value="count">{t('计数（关联总行数）', 'Count linked rows')}</option>
                        <option value="count_non_empty">{t('非空计数', 'Count non-empty')}</option>
                        <option value="sum">{t('求和 (Sum)', 'Sum')}</option>
                        <option value="avg">{t('平均值 (Avg)', 'Average')}</option>
                        <option value="min">{t('最小值 (Min)', 'Min')}</option>
                        <option value="max">{t('最大值 (Max)', 'Max')}</option>
                        <option value="join">{t('文本拼接', 'Join text')}</option>
                      </select>
                    </label>
                  )}
                  {(fieldType === 'lookup' || agg !== 'count') && (
                    <label className="field">
                      {t('读取目标表字段', 'Target field')}
                      <select value={targetFieldId} onChange={e => setTargetFieldId(e.target.value)}>
                        <option value="">{t('-- 选择字段 --', '-- Select field --')}</option>
                        {linkedPoolFields.map(tf => (
                          <option key={tf.id} value={tf.id}>{tf.name}</option>
                        ))}
                      </select>
                    </label>
                  )}
                </>
              )}
            </div>
          )}
        </div>
        <div className="ops-bottom bar">
          {issue && <p className="field-issue" role="alert">{issue}</p>}
          {field && onDelete ? (
            <button type="button" className="danger" disabled={busy} onClick={onDelete}>
              <Trash2 />{t('删除字段', 'Delete field')}
            </button>
          ) : (
            <span />
          )}
          <div className="tools">
            <button type="button" disabled={busy} onClick={close}>{t('取消', 'Cancel')}</button>
            <button className="primary" disabled={disabled}>
              {t('保存', 'Save')}
            </button>
          </div>
        </div>
      </form>
    </OpsDialog>
  )
}

export function LinkCellPicker({
  targetPoolId,
  allowMultiple,
  valueIds,
  onChange,
}: {
  targetPoolId: string
  allowMultiple: boolean
  valueIds: string[]
  onChange: (nextIds: string[]) => void
}) {
  const [query, setQuery] = useState('')
  const [options, setOptions] = useState<Array<{ id: string; seq: number; label: string; status: string }>>([])
  const [loading, setLoading] = useState(false)

  useEffect(() => {
    if (!targetPoolId) return
    let cancelled = false
    setLoading(true)
    const timer = setTimeout(async () => {
      try {
        const list = await api.getLinkOptions(targetPoolId, query)
        if (!cancelled) setOptions(list)
      } catch {
        if (!cancelled) setOptions([])
      } finally {
        if (!cancelled) setLoading(false)
      }
    }, 120)
    return () => {
      cancelled = true
      clearTimeout(timer)
    }
  }, [targetPoolId, query])

  const toggle = (id: string) => {
    if (allowMultiple) {
      onChange(valueIds.includes(id) ? valueIds.filter(x => x !== id) : [...valueIds, id])
    } else {
      onChange(valueIds.includes(id) ? [] : [id])
    }
  }

  return (
    <div className="space-y-2 rounded-xl border border-slate-200 bg-slate-50/70 p-2.5">
      <input
        value={query}
        onChange={e => setQuery(e.target.value)}
        placeholder={t('搜索关联表的记录...', 'Search linked table rows...')}
        className="w-full"
      />
      <div className="max-h-36 overflow-y-auto space-y-1">
        {loading && !options.length ? (
          <small className="block py-2 text-center">{t('加载中…', 'Loading…')}</small>
        ) : !options.length ? (
          <small className="block py-2 text-center">{t('目标表暂无可选记录', 'No rows in target table')}</small>
        ) : (
          options.map(opt => {
            const active = valueIds.includes(opt.id)
            return (
              <button
                key={opt.id}
                type="button"
                aria-pressed={active}
                onClick={() => toggle(opt.id)}
                className="w-full !justify-between text-left"
              >
                <span className="truncate">#{opt.seq} · {opt.label}</span>
                {active && <Check className="text-blue-600" />}
              </button>
            )
          })
        )}
      </div>
    </div>
  )
}

export function SecretPicker({
  value,
  onChange,
}: {
  value: string
  onChange: (key: string) => void
}) {
  const [secrets, setSecrets] = useState<VariableItem[]>([])
  useEffect(() => {
    api.listVariables().then(list => setSecrets(list.filter(v => v.is_secret))).catch(() => {})
  }, [])
  return (
    <select value={value || ''} onChange={e => onChange(e.target.value)}>
      <option value="">{t('-- 未绑定凭据 --', '-- None --')}</option>
      {secrets.map(s => (
        <option key={s.key} value={s.key}>🔑 {s.key}</option>
      ))}
    </select>
  )
}

export function ViewDialog({
  pool,
  view,
  busy,
  onSave,
  onDelete,
  close,
}: {
  pool: DataPool
  view: DataView | null
  busy: boolean
  onSave: (payload: {
    name: string
    view_type: 'grid' | 'kanban'
    filters: ViewFilterRule[]
    group_by_field_id: string
  }) => void
  onDelete?: () => void
  close: () => void
}) {
  const fields = pool.fields || []
  const selectFields = fields.filter(f => f.field_type === 'select')
  const [name, setName] = useState(view?.name || '')
  const [viewType, setViewType] = useState<'grid' | 'kanban'>(view?.view_type || 'grid')
  const [groupBy, setGroupBy] = useState<string>(view?.group_by_field_id || selectFields[0]?.id || 'status')
  const [filters, setFilters] = useState<ViewFilterRule[]>(view?.filters || [])

  const addFilter = () => {
    setFilters([...filters, { field: fields[0]?.field_key || 'status', op: 'eq', value: '' }])
  }

  return (
    <OpsDialog icon={ListFilter} title={view ? t('编辑视图', 'Edit view') : t('新建视图', 'New view')} busy={busy} close={close}>
      <form
        onSubmit={e => {
          e.preventDefault()
          if (!name.trim()) return
          onSave({ name: name.trim(), view_type: viewType, filters, group_by_field_id: viewType === 'kanban' ? groupBy : '' })
        }}
      >
        <div className="ops-body stack scroll">
          <label className="field">
            {t('视图名称', 'View name')}
            <input autoFocus required value={name} onChange={e => setName(e.target.value)} placeholder={t('例如 待采集 / 失败重试', 'e.g. Pending / Failed')} />
          </label>
          <div className="field">
            {t('展示形态', 'Layout')}
            <div className="segments">
              <button type="button" aria-pressed={viewType === 'grid'} onClick={() => setViewType('grid')}>{t('表格视图', 'Grid')}</button>
              <button type="button" aria-pressed={viewType === 'kanban'} onClick={() => setViewType('kanban')}>{t('看板视图', 'Kanban')}</button>
            </div>
          </div>
          {viewType === 'kanban' && (
            <label className="field">
              {t('看板分组字段', 'Group by')}
              <select value={groupBy} onChange={e => setGroupBy(e.target.value)}>
                <option value="status">{t('队列状态', 'Queue status')}</option>
                {selectFields.map(f => (
                  <option key={f.id} value={f.id}>{f.name}</option>
                ))}
              </select>
            </label>
          )}
          <div className="field">
            <div className="bar">
              <span><Filter className="inline w-3.5 h-3.5 mr-1" />{t('筛选条件（满足全部）', 'Filter rules')}</span>
              <button type="button" onClick={addFilter}><Plus />{t('添加条件', 'Add rule')}</button>
            </div>
            {!filters.length && <small>{t('无筛选条件，显示全部记录', 'No filters; shows all rows.')}</small>}
            {filters.map((rule, idx) => (
              <div key={idx} className="flex items-center gap-1.5">
                <select
                  value={rule.field}
                  onChange={e => setFilters(filters.map((r, i) => (i === idx ? { ...r, field: e.target.value } : r)))}
                >
                  <option value="status">{t('队列状态', 'Queue status')}</option>
                  {fields.map(f => (
                    <option key={f.id} value={f.field_key}>{f.name}</option>
                  ))}
                </select>
                <select
                  value={rule.op}
                  onChange={e => setFilters(filters.map((r, i) => (i === idx ? { ...r, op: e.target.value as ViewFilterRule['op'] } : r)))}
                >
                  <option value="eq">=</option>
                  <option value="neq">!=</option>
                  <option value="contains">{t('包含', 'contains')}</option>
                  <option value="not_contains">{t('不包含', 'not contains')}</option>
                  <option value="is_empty">{t('为空', 'empty')}</option>
                  <option value="is_not_empty">{t('非空', 'not empty')}</option>
                </select>
                {!['is_empty', 'is_not_empty'].includes(rule.op) && (
                  <input
                    value={String(rule.value ?? '')}
                    onChange={e => setFilters(filters.map((r, i) => (i === idx ? { ...r, value: e.target.value } : r)))}
                    placeholder={t('匹配值', 'Value')}
                    className="flex-1"
                  />
                )}
                <button type="button" className="icon-btn danger" onClick={() => setFilters(filters.filter((_, i) => i !== idx))}>
                  <X />
                </button>
              </div>
            ))}
          </div>
        </div>
        <div className="ops-bottom bar">
          {view && onDelete ? (
            <button type="button" className="danger" disabled={busy} onClick={onDelete}>
              <Trash2 />{t('删除视图', 'Delete view')}
            </button>
          ) : (
            <span />
          )}
          <div className="tools">
            <button type="button" disabled={busy} onClick={close}>{t('取消', 'Cancel')}</button>
            <button className="primary" disabled={busy || !name.trim()}>{t('保存', 'Save')}</button>
          </div>
        </div>
      </form>
    </OpsDialog>
  )
}

export function KanbanBoard({
  pool,
  view,
  rows,
  busy,
  onInspect,
  onPatchRow,
}: {
  pool: DataPool
  view: DataView
  rows: DataPoolItem[]
  busy: boolean
  onInspect: (item: DataPoolItem) => void
  onPatchRow: (itemId: string, patch: { cells?: Record<string, any>; status?: 'available' | 'consumed' }) => void
}) {
  const fields = pool.fields || []
  const groupField = fields.find(f => f.id === view.group_by_field_id)
  const isQueueGroup = !groupField || view.group_by_field_id === 'status'

  const choices: Array<{ key: string; label: string; color?: string }> = isQueueGroup
    ? [
        { key: 'available', label: t('待取用', 'Available'), color: 'emerald' },
        { key: 'consumed', label: t('已使用', 'Consumed'), color: 'slate' },
      ]
    : [
        ...((groupField?.config?.options || []) as SelectOption[]).map(o => ({ key: o.label, label: o.label, color: o.color })),
        { key: '', label: t('未分类', 'Uncategorized'), color: 'slate' },
      ]

  const columns = isQueueGroup ? [
    ...(rows.some(row => row.status === 'review') ? [{ key: 'review', label: poolStates.review, color: 'amber' }] : []),
    ...(rows.some(row => row.status === 'claimed') ? [{ key: 'claimed', label: poolStates.claimed, color: 'blue' }] : []),
    ...choices,
  ] : choices
  const primaryField = fields.find(f => f.id === pool.primary_field_id) || fields[0]

  return (
    <div className="p-4 flex gap-3 overflow-x-auto h-full items-start">
      {columns.map(col => {
        const colRows = rows.filter(it => {
          if (isQueueGroup) return it.status === col.key
          const val = typeof it.value === 'object' && it.value ? it.value[groupField!.field_key] : ''
          return String(val ?? '') === col.key
        })
        return (
          <div key={col.key || '_empty'} className="w-64 shrink-0 rounded-xl border border-slate-200 bg-slate-50/80 p-2.5 space-y-2">
            <div className="flex items-center justify-between px-1">
              <span className={`px-2 py-0.5 rounded-md border text-xs font-medium ${optionToneClass(col.color)}`}>{col.label}</span>
              <small>{colRows.length}</small>
            </div>
            <div className="space-y-2 max-h-[60vh] overflow-y-auto">
              {colRows.map(item => {
                const val = typeof item.value === 'object' && item.value ? item.value : null
                const title = val && primaryField ? String(val[primaryField.field_key] ?? '') : item.raw_text
                return (
                  <div
                    key={item.id}
                    onClick={() => onInspect(item)}
                    className="rounded-lg border border-slate-200 bg-white p-2.5 cursor-pointer hover:border-blue-300 transition space-y-1.5"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <strong className="text-xs text-slate-800 line-clamp-2">{title || `#${item.seq}`}</strong>
                      <small className="shrink-0">#{item.seq}</small>
                    </div>
                    {val && fields.filter(f => f.id !== primaryField?.id && f.id !== groupField?.id).slice(0, 3).map(f => {
                      const rv = item.resolved?.[f.field_key]
                      let txt = ''
                      if (f.field_type === 'secret_ref') txt = rv?.key ? `🔑 ${rv.key}` : ''
                      else if (f.field_type === 'link' && Array.isArray(rv)) txt = rv.map((x: any) => x.label).join(', ')
                      else if (rv !== undefined && rv !== null) txt = String(rv)
                      else txt = val[f.field_key] !== undefined && val[f.field_key] !== null ? String(val[f.field_key]) : ''
                      if (!txt) return null
                      return (
                        <div key={f.id} className="text-[11px] text-slate-500 truncate">
                          <span className="text-slate-400">{f.name}: </span>{txt}
                        </div>
                      )
                    })}
                    <div className="flex items-center justify-end gap-1 pt-1" onClick={e => e.stopPropagation()}>
                      {isPoolRowLocked(item) ? (
                        <button type="button" className={'badge ' + (item.status === 'review' ? 'warn' : 'info')}
                          disabled={busy} onClick={() => onInspect(item)}>
                          <Eye />{poolStates[item.status]}
                        </button>
                      ) : <select
                        disabled={busy}
                        value={col.key}
                        onChange={e => {
                          if (isQueueGroup) {
                            onPatchRow(item.id, { status: e.target.value as 'available' | 'consumed' })
                          } else if (groupField) {
                            onPatchRow(item.id, { cells: { [groupField.field_key]: e.target.value } })
                          }
                        }}
                        className="!min-h-6 !py-0.5 !px-1.5 !text-[11px]"
                      >
                        {choices.map(c => (
                          <option key={c.key || '_empty'} value={c.key}>{c.label}</option>
                        ))}
                      </select>}
                    </div>
                  </div>
                )
              })}
              {!colRows.length && <small className="block py-4 text-center">{t('暂无记录', 'Empty')}</small>}
            </div>
          </div>
        )
      })}
    </div>
  )
}
