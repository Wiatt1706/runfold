import { useEffect, useState } from 'react'
import {
  Columns3, Eye, Filter, Hash, KeyRound, Link2, ListFilter, Plus, Sigma,
  Tag, ToggleLeft, Trash2, Type, X,
} from 'lucide-react'
import { SimpleSelect } from '../ui/select'
import { t } from '../../locale'
import { isPoolRowLocked, poolStates } from '../../utils/poolRows'
import type { DataField, DataFieldType, DataPool, DataPoolItem, DataView, SelectOption, ViewFilterRule } from '../../types'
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

const palette = ['blue', 'emerald', 'amber', 'rose', 'violet', 'cyan']

// Older tables and API-created fields may use plain strings instead of option objects.
export function selectOptions(field?: DataField | null): SelectOption[] {
  const raw = field?.config?.options
  if (!Array.isArray(raw)) return []
  const options = new Map<string, SelectOption>()
  raw.forEach((entry, i) => {
    const label = typeof entry === 'string' ? entry : entry?.label
    if (typeof label !== 'string' || !label.trim() || options.has(label)) return
    options.set(label, { label, id: entry.id || 'label_' + i, color: entry.color || palette[i % palette.length] })
  })
  return Array.from(options.values())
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
    is_indexed?: boolean
    is_unique?: boolean
  }) => void
  onDelete?: () => void
  close: () => void
}) {
  const existingFields = pool.fields || []
  const linkFields = existingFields.filter(f => f.field_type === 'link')
  const otherPools = allPools.filter(p => p.id !== pool.id)

  const [name, setName] = useState(field?.name || '')
  const [fieldType, setFieldType] = useState<DataFieldType>(field?.field_type || 'text')
  const [optionsText, setOptionsText] = useState(() => selectOptions(field).map(o => o.label).join('\n'))
  const [targetPoolId, setTargetPoolId] = useState<string>(field?.config?.target_pool_id || otherPools[0]?.id || '')
  const [allowMultiple, setAllowMultiple] = useState<boolean>(!!field?.config?.allow_multiple)
  const [createReverse, setCreateReverse] = useState<boolean>(true)
  const [linkFieldId, setLinkFieldId] = useState<string>(field?.config?.link_field_id || linkFields[0]?.id || '')
  const [targetFieldId, setTargetFieldId] = useState<string>(field?.config?.target_field_id || '')
  const [agg, setAgg] = useState<string>(field?.config?.agg || 'count')
  const [isUnique, setIsUnique] = useState<boolean>(!!field?.is_unique)
  const supportsUnique = ['text', 'number', 'select'].includes(fieldType)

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
    || (fieldType === 'link' && !otherPools.some(p => p.id === targetPoolId))
    || ((fieldType === 'lookup' || fieldType === 'rollup') && !selectedLinkField)
    || (needsTarget && !linkedPoolFields.some(f => f.id === targetFieldId))

  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    if (disabled) return
    let config: Record<string, any> = {}
    if (fieldType === 'select' || fieldType === 'multi_select') {
      const prevOpts = selectOptions(field)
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
      is_unique: supportsUnique ? isUnique : false,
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
                const disabled = !!field && (field.field_type === 'link' || k === 'link'
                  ? field.field_type !== k
                  : ['lookup', 'rollup'].includes(field.field_type) !== ['lookup', 'rollup'].includes(k))
                return (
                  <button
                    key={k}
                    type="button"
                    disabled={disabled}
                    aria-pressed={fieldType === k}
                    onClick={() => setFieldType(k)}
                    className="pool-type-button"
                    title={meta.hint}
                  >
                    <Icon />
                    <span className="truncate">{meta.label}</span>
                  </button>
                )
              })}
            </div>
            <small>{FIELD_TYPE_META[fieldType].hint}</small>
            {field?.field_type === 'link' && <small>{t('已有的关联列固定使用原目标表。如需更换，请新建关联列。', 'To link a different table, add a new link field.')}</small>}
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

          {supportsUnique && (
            <label className="tools">
              <input
                type="checkbox"
                checked={isUnique}
                onChange={e => setIsUnique(e.target.checked)}
              />
              <span>{t('不允许重复值（例如订单号、手机号防重）', 'Disallow duplicate values')}</span>
            </label>
          )}

          {fieldType === 'link' && (
            <div className="stack">
              <label className="field">
                {t('关联目标数据表', 'Target table')}
                <SimpleSelect className="pool-select" ariaLabel={t('关联目标数据表', 'Target table')} value={targetPoolId}
                  onValueChange={setTargetPoolId} disabled={!!field} placeholder={t('选择目标表', 'Select table')}
                  options={otherPools.map(p => ({ value: p.id, label: p.name + ' (' + p.total_count + ')' }))} />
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
                    <SimpleSelect className="pool-select" ariaLabel={t('通过哪个关联字段', 'Via link field')} value={linkFieldId}
                      onValueChange={setLinkFieldId}
                      options={linkFields.map(f => ({ value: f.id, label: f.name }))} />
                  </label>
                  {fieldType === 'rollup' && (
                    <label className="field">
                      {t('聚合方式', 'Aggregation')}
                      <SimpleSelect className="pool-select" ariaLabel={t('聚合方式', 'Aggregation')} value={agg}
                        onValueChange={setAgg}
                        options={[
                        { value: 'count', label: t('计数（关联总行数）', 'Count linked rows') },
                        { value: 'count_non_empty', label: t('非空计数', 'Count non-empty') },
                        { value: 'sum', label: t('求和', 'Sum') },
                        { value: 'avg', label: t('平均值', 'Average') },
                        { value: 'min', label: t('最小值', 'Min') },
                        { value: 'max', label: t('最大值', 'Max') },
                        { value: 'join', label: t('文本拼接', 'Join text') },
                      ]} />
                    </label>
                  )}
                  {(fieldType === 'lookup' || agg !== 'count') && (
                    <label className="field">
                      {t('读取目标表字段', 'Target field')}
                      <SimpleSelect className="pool-select" ariaLabel={t('读取目标表字段', 'Target field')} value={targetFieldId}
                        onValueChange={setTargetFieldId} placeholder={t('选择字段', 'Select field')}
                        options={linkedPoolFields.map(f => ({ value: f.id, label: f.name }))} />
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

  function updateFilter(index: number, patch: Partial<ViewFilterRule>) {
    setFilters(current => current.map((rule, i) => i === index ? { ...rule, ...patch } : rule))
  }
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
              <SimpleSelect className="pool-select" ariaLabel={t('看板分组字段', 'Group by')} value={groupBy}
                onValueChange={setGroupBy}
                options={[{ value: 'status', label: t('队列状态', 'Queue status') },
                  ...selectFields.map(f => ({ value: f.id, label: f.name }))]} />
            </label>
          )}
          <div className="field">
            <div className="bar">
              <span><Filter className="inline w-3.5 h-3.5 mr-1" />{t('筛选条件（满足全部）', 'Filter rules')}</span>
              <button type="button" onClick={addFilter}><Plus />{t('添加条件', 'Add rule')}</button>
            </div>
            {!filters.length && <small>{t('无筛选条件，显示全部记录', 'No filters; shows all rows.')}</small>}
            {filters.map((rule, idx) => {
              const field = fields.find(f => f.field_key === rule.field)
              const options = rule.field === 'status'
                ? Object.entries(poolStates).map(([value, label]) => ({ value, label }))
                : field?.field_type === 'select'
                  ? selectOptions(field).map(o => ({ value: o.label, label: o.label }))
                  : []
              return <div key={idx} className="pool-filter-row">
                <SimpleSelect className="pool-select" ariaLabel={t('筛选字段', 'Filter field')} value={rule.field}
                  onValueChange={field => updateFilter(idx, { field, value: '' })}
                  options={[{ value: 'status', label: t('队列状态', 'Queue status') },
                    ...fields.filter(f => f.field_key !== 'status').map(f => ({ value: f.field_key, label: f.name }))]} />
                <SimpleSelect className="pool-select" ariaLabel={t('条件', 'Operator')} value={rule.op}
                  onValueChange={op => updateFilter(idx, { op: op as ViewFilterRule['op'] })}
                  options={[
                    { value: 'eq', label: t('等于', 'Equals') },
                    { value: 'neq', label: t('不等于', 'Not equal') },
                    { value: 'contains', label: t('包含', 'Contains') },
                    { value: 'not_contains', label: t('不包含', 'Excludes') },
                    { value: 'is_empty', label: t('为空', 'Empty') },
                    { value: 'is_not_empty', label: t('非空', 'Not empty') },
                  ]} />
                {['is_empty', 'is_not_empty'].includes(rule.op) ? <span />
                  : options.length && ['eq', 'neq'].includes(rule.op)
                    ? <SimpleSelect className="pool-select" ariaLabel={t('匹配值', 'Value')} value={String(rule.value ?? '')}
                        placeholder={t('匹配值', 'Value')} onValueChange={value => updateFilter(idx, { value })}
                        options={options} />
                    : <input value={String(rule.value ?? '')} onChange={e => updateFilter(idx, { value: e.target.value })}
                        placeholder={t('匹配值', 'Value')} />}
                <button type="button" className="icon-btn danger" aria-label={t('移除条件', 'Remove rule')}
                  onClick={() => setFilters(filters.filter((_, i) => i !== idx))}><X /></button>
              </div>
            })}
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
        ...selectOptions(groupField).map(o => ({ key: o.label, label: o.label, color: o.color })),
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
          const label = String(val ?? '')
          return col.key ? label === col.key : !choices.some(choice => choice.key && choice.key === label)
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
                      ) : <SimpleSelect className="pool-select pool-kanban-select" ariaLabel={t('移动到', 'Move to')}
                        disabled={busy} value={col.key} options={choices.map(c => ({ value: c.key, label: c.label }))}
                        onValueChange={value => {
                          if (isQueueGroup) {
                            onPatchRow(item.id, { status: value as 'available' | 'consumed' })
                          } else if (groupField) {
                            onPatchRow(item.id, { cells: { [groupField.field_key]: value } })
                          }
                        }} />}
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
