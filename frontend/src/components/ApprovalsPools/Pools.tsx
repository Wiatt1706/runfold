import { AssistantText } from '../ui/AssistantText'
import { LiveReply, useReplyProgress } from '../ui/LiveReply'
import { UsageBadge } from '../ui/UsageBadge'
import { useEffect, useMemo, useRef, useState } from 'react'
import * as Popover from '@radix-ui/react-popover'
import {
  Check, ChevronDown, Columns3, PanelLeftClose, PanelLeftOpen, Copy, Database, DatabaseZap, Download, Ellipsis, Link2,
  Kanban, ListFilter, ListRestart, Pencil, Plus, Search, Sparkles, Table2, Trash2, Upload, Workflow,
} from 'lucide-react'
import { t } from '../../locale'
import { api, type BoundWorkflow, type PoolDateRange } from '../../api/client'
import type { AIUsageSummary, DataField, DataFieldType, DataPool, DataPoolItem, DataView, PoolReviewDecision, ViewSortRule } from '../../types'
import { hasLockedPoolRows, isPoolRowLocked, poolStates, reviewActions } from '../../utils/poolRows'
import { Back, Empty, OpsDialog, Pager, Refresh, SearchBox, useConfirmation } from '../Operations'
import type { ActiveRunInfo, ApprovalItem } from '../../types'

export interface PoolsProps {
  approvals: ApprovalItem[]
  activeRuns: ActiveRunInfo[]
  pools: DataPool[]
  onOpenWorkflow: (id: string) => void
  onRefresh: () => Promise<void>
  onOpenMobileModal: () => void
  onNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void
}
type Props = PoolsProps
import { ImportRecords } from './ImportRecords'
import { ExportRecords } from './ExportRecords'
import { DateSummary, PoolDates } from './PoolDates'
import type { NewRows } from './PasteRecords'
import { PoolRecords, RecordDrawer } from './PoolRecords'
import { FieldDialog, KanbanBoard, ViewDialog } from './TableModals'

const modes = {
  consume_once: t('一次性使用', 'Use once'),
  cycle: t('循环复用', 'Round robin'),
  random: t('随机抽取', 'Random'),
}
const descriptions = {
  consume_once: t('按顺序取用，默认取出即标为已使用。可在循环步骤中开启可靠消费。', 'Rows are consumed on pickup by default. Enable reliable consumption in a loop to defer confirmation.'),
  cycle: t('按顺序取用，取到最后一条后从头开始。', 'Loop through available records in order.'),
  random: t('每次随机取一条，同一条数据可重复取用。', 'Pick a random available record with replacement.'),
}
const createLabel = t('新建数据池', 'New pool')
const importLabel = t('导入数据', 'Import data')
const exportLabel = t('导出数据', 'Export data')
export type Act = (fn: () => Promise<unknown>) => Promise<void>

const EMPTY_NEW_RECORD = (pool: DataPool): DataPoolItem => {
  const base: Record<string, any> = {}
  for (const f of pool.fields || []) {
    if (f.field_type === 'lookup' || f.field_type === 'rollup') continue
    base[f.field_key] = f.field_type === 'boolean' ? false : f.field_type === 'link' || f.field_type === 'multi_select' ? [] : ''
  }
  return {
    id: '__new__',
    seq: (pool.total_count || 0) + 1,
    value: pool.fields?.length ? base : '',
    raw_text: '',
    status: 'available',
    created_at: '',
  }
}

export function Pools({ pools, onRefresh, onNotify, onOpenWorkflow }: Props) {
  const [id, choose] = useState('')
  const [detail, show] = useState(false)
  const [search, find] = useState('')
  const [form, edit] = useState<DataPool | null>()
  const [templatesOpen, setTemplatesOpen] = useState(false)
  const [aiOpen, setAiOpen] = useState(false)
  const [aiPrompt, setAiPrompt] = useState('')
  const [aiReply, setAiReply] = useState('')
  const [aiUsage, setAiUsage] = useState<AIUsageSummary | null>(null)
  const aiRequest = useRef<AbortController>()
  const stream = useReplyProgress()
  useEffect(() => () => aiRequest.current?.abort(), [])
  function closeAI() {
    setAiReply('')
    setAiUsage(null)
    setAiOpen(false)
  }
  const [busy, setBusy] = useState(false)
  const [revision, refresh] = useState(0)
  const [collapsed, fold] = useState(false)
  const [menu, setMenu] = useState<{ id: string; x: number; y: number }>()
  const [wholePool, exportWhole] = useState<DataPool>()
  const [bindings, setBindings] = useState<BoundWorkflow[]>()
  const [bindingsFailed, setBindingsFailed] = useState(false)
  useEffect(() => {
    const controller = new AbortController()
    api.poolBindings(controller.signal).then(list => {
      if (!controller.signal.aborted) { setBindings(list); setBindingsFailed(false) }
    }).catch(() => {
      if (!controller.signal.aborted) setBindingsFailed(true)
    })
    return () => controller.abort()
  }, [revision])
  const byPool = useMemo(() => {
    const index = new Map<string, BoundWorkflow[]>()
    const names = new Map(pools.map(p => [p.name, p.id]))
    const ids = new Set(pools.map(p => p.id))
    for (const workflow of bindings || []) {
      const targets = new Set(workflow.refs.map(ref => ids.has(ref) ? ref : names.get(ref)))
      for (const target of targets) {
        if (!target) continue
        const list = index.get(target) || []
        list.push(workflow)
        index.set(target, list)
      }
    }
    return index
  }, [bindings, pools])
  const contextPool = pools.find(p => p.id === menu?.id)
  function openMenu(event: React.MouseEvent, pool: DataPool) {
    event.preventDefault()
    if (busy) return
    const rect = event.currentTarget.getBoundingClientRect()
    setMenu({ id: pool.id, x: event.clientX || rect.left, y: event.clientY || rect.bottom })
  }
  const list = pools.filter(p => (p.name + ' ' + p.description).toLowerCase().includes(search.trim().toLowerCase()))
  const active = pools.find(p => p.id === id) || pools[0]
  // Pin the visible pool when background runs reorder the list by update time.
  useEffect(() => {
    if (!busy && !search && active && !pools.some(p => p.id === id)) choose(active.id)
  }, [active, search, pools, id, busy])
  const act: Act = async fn => {
    if (busy) return
    setBusy(true)
    try {
      await fn()
      refresh(r => r + 1)
      await onRefresh()
    } catch (e) {
      onNotify(String(e), 'error')
    } finally { setBusy(false) }
  }
  const installTemplate = (key: 'account_proxy' | 'task_pipeline') => act(async () => {
    const res = await api.createTableTemplate(key)
    choose(res.primary_id)
    find('')
    show(true)
    onNotify(t('已创建多维示例数据表', 'Created multidimensional starter table'), 'success')
  })

  const runAIGenerate = () => act(async () => {
    const text = aiPrompt.trim()
    if (!text) return
    const ctrl = new AbortController()
    aiRequest.current = ctrl
    let res
    try {
      res = await api.aiGenerateTables(text, ctrl.signal, stream.update)
    } catch (error) {
      if (ctrl.signal.aborted) {
        onNotify(t('已停止接收，请检查是否已建表。', 'Stopped. Check for created tables before retrying.'), 'info')
        return
      }
      throw error
    } finally {
      aiRequest.current = undefined
      stream.clear()
    }
    if (res.primary_id) {
      choose(res.primary_id)
      find('')
      show(true)
    }
    setAiPrompt('')
    setAiUsage(res.usage || null)
    setAiReply(res.reply || t('AI 多维表已生成', 'Tables generated'))
  })

  const templates = <>
    <button disabled={busy} onClick={() => setAiOpen(true)}><Sparkles />{t('AI 建表', 'AI Table')}</button>
    <button disabled={busy} onClick={() => installTemplate('account_proxy')}><Link2 />{t('创建账号与代理关联示例', 'Create linked example')}</button>
  </>
  return <div className="ops ops-ui pool-workspace">
    {!pools.length ? <div className="ops-panel">
      <Empty icon={Database} title={t('还没有数据池', 'No pools yet')}>
        <p>{t('新建数据表后，可粘贴文本/CSV、添加跨表关联列与视图，供流程逐条取用与写回。', 'Create a table to paste records, import CSV/JSON, or link tables across workflows.')}</p>
        <div className="tools">
          <button className="primary" onClick={() => edit(null)}><Plus />{createLabel}</button>
          {templates}
          <Refresh busy={busy} onClick={() => act(async () => {})} />
        </div>
      </Empty>
    </div> : <div className="ops-panel ops-split pools-view" data-detail={detail && !!active} data-collapsed={collapsed}>
      <div className="ops-list">
        <div className="pool-library">
          <div className="bar">
            <h2><Database />{t('数据池', 'Pools')} <small>{pools.length}</small></h2>
            <div className="tools">
              <button className="ghost" disabled={busy} title={createLabel} aria-label={createLabel}
                onClick={() => edit(null)}><Plus />{t('新建', 'New')}</button>
              <Popover.Root open={templatesOpen} onOpenChange={setTemplatesOpen}>
                <Popover.Trigger className="ghost icon-btn" aria-label={t('更多建表方式', 'More ways to create tables')}><Ellipsis /></Popover.Trigger>
                <Popover.Portal>
                  <Popover.Content className="ops-ui pool-menu" sideOffset={4} align="end"
                    onClick={() => setTemplatesOpen(false)}>
                    {templates}
                  </Popover.Content>
                </Popover.Portal>
              </Popover.Root>
            </div>
          </div>
          <SearchBox label={t('搜索数据池', 'Find a pool')} value={search} change={find} />
          <div className="bar"><small>{t('数据表', 'Tables')}</small><small>{t('可用 / 总数', 'Available / total')}</small></div>
        </div>
        <div className="scroll list-rows">
          {!list.length && <Empty icon={Search} title={t('没有匹配的数据池', 'No matching pools')}>
            <button onClick={() => find('')}>{t('清除搜索', 'Clear search')}</button>
          </Empty>}
          {list.map(p => {
            const linked = byPool.get(p.id) || []
            const editLabel = t('编辑数据池 ', 'Edit pool ') + p.name
            const linksLabel = t('关联流程', 'Linked workflows') + ' · ' + linked.length
            return <div key={p.id} className="pool-list-item" data-active={active.id === p.id}
              onContextMenu={event => openMenu(event, p)}>
              <button aria-current={active.id === p.id} className="ops-row pool-row"
                title={[p.name, modes[p.mode], p.description, linked.length ? linksLabel : ''].filter(Boolean).join(' · ')}
                disabled={busy} onClick={() => { choose(p.id); show(true) }}>
                <span className="pool-row-name">
                  <span className="truncate">{p.name}</span>
                  {!!p.review_count && <span className="pool-alert" title={poolStates.review + ' ' + p.review_count}>!</span>}
                  {!!linked.length && <span className="pool-linked-dot" aria-label={linksLabel} />}
                </span>
                <span className="pool-row-count">{p.available_count}<span> / {p.total_count}</span></span>
              </button>
              <div className="pool-row-tools">
                {!!linked.length && <button className="ghost icon-btn pool-links" title={linked.map(w => w.name).join(' · ')}
                  aria-label={p.name + ' · ' + linksLabel} disabled={busy} onClick={event => openMenu(event, p)}>
                  <Workflow />
                </button>}
                <button className="ghost icon-btn pool-quick-edit" disabled={busy} title={editLabel}
                  aria-label={editLabel} onClick={() => edit(p)}><Pencil /></button>
              </div>
            </div>
          })}
          {bindingsFailed && <small role="alert">{t('流程关联加载失败，请刷新', 'Could not load workflows. Refresh to retry.')}</small>}
        </div>
      </div>
      {active && <PoolDetail key={active.id} pool={active} allPools={pools} revision={revision} busy={busy}
        contextMenu={event => openMenu(event, active)}
        act={act} edit={() => edit(active)} notify={onNotify} back={() => show(false)}
        collapsed={collapsed} fold={fold} reload={onRefresh} />}
    </div>}
    {menu && contextPool && <Popover.Root open onOpenChange={open => { if (!open) setMenu(undefined) }}>
      <Popover.Anchor style={{ position: 'fixed', left: menu.x, top: menu.y, pointerEvents: 'none' }} />
      <Popover.Portal>
        <Popover.Content className="ops-ui pool-menu pool-context-menu" align="start" collisionPadding={8}
          onCloseAutoFocus={e => e.preventDefault()} onClick={() => setMenu(undefined)}>
          <strong className="truncate">{contextPool.name}</strong>
          <button className="ghost" onClick={() => edit(contextPool)}><Pencil />{t('编辑数据池', 'Edit pool')}</button>
          <button className="ghost" onClick={() => { choose(contextPool.id); show(true) }}>
            <Table2 />{t('打开数据表', 'Open table')}
          </button>
          <button className="ghost" disabled={!contextPool.total_count} onClick={() => exportWhole(contextPool)}>
            <Download />{t('导出整表', 'Export entire table')}
          </button>
          <span className="pool-menu-sep" />
          <small>{bindingsFailed ? t('关联加载失败', 'Could not load workflows')
            : !bindings ? t('加载中…', 'Loading…') : byPool.has(contextPool.id)
            ? t('关联流程', 'Linked workflows') : t('未发现直接关联的流程', 'No direct workflow references')}</small>
          {byPool.get(contextPool.id)?.map(w => <button key={w.id} className="ghost" title={w.name}
            onClick={() => onOpenWorkflow(w.id)}><Workflow /><span className="truncate">{w.name}</span></button>)}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>}
    {wholePool && <ExportRecords pool={wholePool} close={() => exportWhole(undefined)} />}
    {form !== undefined && <PoolForm value={form} busy={busy} close={() => edit(undefined)}
      autoBindings={form ? byPool.get(form.id)?.filter(w =>
        (w.structured_refs || []).some(ref => ref === form.id || ref === form.name)
      ) : undefined}
      scriptBindings={form ? byPool.get(form.id)?.filter(w =>
        (w.script_refs || []).includes(form.name)
      ) : undefined}
      save={payload => act(async () => {
        if (form) {
          const updated = await api.updatePool(form.id, payload)
          const synced = updated.synced_workflows || 0
          onNotify(
            synced > 0
              ? t(`数据池已更新，已自动同步 ${synced} 个关联流程`, `Pool updated · Synced ${synced} linked workflow(s)`)
              : t('数据池已更新', 'Pool updated'),
            'success'
          )
        } else {
          const saved = await api.createPool(payload)
          choose(saved.id)
          find('')
          show(true)
        }
        edit(undefined)
      })} />}
    {aiOpen && <OpsDialog icon={Sparkles} title={t('AI 智能建表', 'Generate Tables with AI')} busy={busy} close={closeAI}>
      {aiReply ? <>
        <div className="ops-body scroll space-y-2">
          <AssistantText value={aiReply}/>
          {aiUsage && <UsageBadge usage={aiUsage} showZero />}
        </div>
        <div className="ops-bottom tools justify-end"><button className="primary" onClick={closeAI}>{t('完成', 'Done')}</button></div>
      </> :
      <form onSubmit={e => { e.preventDefault(); void runAIGenerate() }}>
        <div className="ops-body stack scroll" data-transcript>
          <label className="field">
            {t('描述需要的业务表结构与示例数据（支持多表自动关联）', 'Describe the tables, columns, links, and sample rows')}
            <textarea
              rows={4}
              required
              disabled={busy}
              value={aiPrompt}
              onChange={e => setAiPrompt(e.target.value)}
              placeholder={t(
                '例如：建一个「二手车目标车型与话术」表（含车型、最高预算、私信话术）和「今日已触达线索」台账表并互相关联，先生成 3 条常见车型示例',
                'e.g. Create a target car models & outreach scripts table linked to a contacted leads table with 3 sample rows'
              )}
            />
          </label>
          {busy && <LiveReply progress={stream.progress}/>}
        </div>
        <div className="ops-bottom tools justify-end">
          <button type="button" onClick={() => busy ? aiRequest.current?.abort() : closeAI()}>{t('取消', 'Cancel')}</button>
          <button disabled={busy || !aiPrompt.trim()} className="primary">
            {busy ? t('生成中…', 'Generating…') : t('开始生成', 'Generate')}
          </button>
        </div>
      </form>}
    </OpsDialog>}
  </div>
}

function PoolForm({ value, busy, save, close, autoBindings, scriptBindings }: {
  autoBindings?: BoundWorkflow[]
  scriptBindings?: BoundWorkflow[]
  value: DataPool | null
  busy: boolean
  save: (data: Pick<DataPool, 'name' | 'mode' | 'description'> & { fields?: Array<{ name: string; field_type: DataFieldType; config?: Record<string, any> }> }) => void
  close: () => void
}) {
  const [mode, setMode] = useState<DataPool['mode']>(value?.mode || 'consume_once')
  const [name, setName] = useState(value?.name || '')
  const [names, setNames] = useState('')
  const columns = names.split(/[,，、\t]/).map(name => name.trim()).filter(Boolean)
  const duplicate = new Set(columns).size !== columns.length
  const [preset, setPreset] = useState<'simple' | 'pipeline'>('simple')
  return <OpsDialog icon={Database} title={value ? t('编辑数据池', 'Edit pool') : createLabel} busy={busy} close={close}>
    <form onSubmit={e => {
      e.preventDefault()
      const data = new FormData(e.currentTarget)
      const base = { mode, name: String(data.get('name')).trim(), description: String(data.get('description')).trim() }
      if (!value && preset === 'pipeline') {
        save({
          ...base,
          fields: [
            { name: '任务内容', field_type: 'text' },
            {
              name: '阶段状态',
              field_type: 'select',
              config: {
                options: [
                  { id: 's1', label: '待处理', color: 'blue' },
                  { id: 's2', label: '已完成', color: 'emerald' },
                  { id: 's3', label: '失败', color: 'rose' },
                ],
              },
            },
            { name: '结果备注', field_type: 'text' },
          ],
        })
      } else if (!value && columns.length) {
        if (!duplicate) save({ ...base, fields: columns.map(name => ({ name, field_type: 'text' })) })
      } else {
        save(base)
      }
    }}>
      <div className="ops-body stack scroll">
        <label className="field">{t('名称', 'Name')}
          <input name="name" autoFocus required pattern=".*\S.*" value={name} onChange={e => setName(e.target.value)}
            placeholder={t('例如，待处理订单', 'e.g. Incoming orders')} />
        </label>
        {!!autoBindings?.length && name.trim() !== value?.name && <p className="note" role="status">
          {t('以下关联流程将自动同步新名称，无需手动重新绑定：', 'These linked workflows will update automatically on save:')}
          <br />{autoBindings.map(w => w.name).join(' · ')}
        </p>}
        {!!scriptBindings?.length && name.trim() !== value?.name && <p className="note warn" role="alert">
          {t('以下流程在手写脚本中按原名称引用此表，改名后请检查脚本中的表名：', 'These workflows reference this pool by name in custom scripts. Review those scripts after renaming:')}
          <br />{scriptBindings.map(w => w.name).join(' · ')}
        </p>}
        <label className="field">{t('说明', 'Description')}
          <input name="description" defaultValue={value?.description} placeholder={t('选填', 'Optional')} />
        </label>
        {!value && (
          <div className="field">{t('初始列结构', 'Initial structure')}
            <div className="segments">
              <button type="button" aria-pressed={preset === 'simple'} onClick={() => setPreset('simple')}>
                {t('空白表', 'Blank table')}
              </button>
              <button type="button" aria-pressed={preset === 'pipeline'} onClick={() => setPreset('pipeline')}>
                {t('任务清单', 'Task list')}
              </button>
            </div>
            {preset === 'simple' ? <label className="field">
              {t('列名（选填，用逗号分隔）', 'Columns (optional, comma-separated)')}
              <input value={names} onChange={e => setNames(e.target.value)} placeholder={t('订单号，客户，备注', 'Order, Customer, Notes')} />
              {duplicate ? <span role="alert" className="text-red-600">{t('列名不能重复', 'Column names must be unique')}</span>
                : <small>{t('留空可直接录入文本，也可从文件自动建列。', 'Leave blank to enter text or import columns from a file.')}</small>}
            </label> : <small>{t('包含任务内容、阶段状态和结果备注。', 'Includes task, stage and result columns.')}</small>}
          </div>
        )}
        <div className="field">{t('取用方式', 'Selection mode')}
          <div className="segments">
            {(Object.keys(modes) as Array<keyof typeof modes>).map(k => <button key={k} type="button"
              disabled={!!value && hasLockedPoolRows(value)}
              aria-pressed={mode === k} onClick={() => setMode(k)}>{modes[k]}</button>)}
          </div>
          <p>{descriptions[mode]}</p>
          {value && hasLockedPoolRows(value) && <p className="note warn">
            {t('请等待运行结束并核对所有待核对记录，再更改取用方式。', 'Finish all runs and review outstanding rows before changing the selection mode.')}
          </p>}
        </div>
      </div>
      <div className="ops-bottom tools justify-end">
        <button type="button" disabled={busy} onClick={close}>{t('取消', 'Cancel')}</button>
        <button disabled={busy || (preset === 'simple' && duplicate)} className="primary">{t('保存', 'Save')}</button>
      </div>
    </form>
  </OpsDialog>
}

type DetailProps = {
  contextMenu: (event: React.MouseEvent) => void
  pool: DataPool
  allPools: DataPool[]
  revision: number
  busy: boolean
  act: Act
  edit: () => void
  notify: Props['onNotify']
  back: () => void
  collapsed: boolean
  fold: (value: boolean) => void
  reload: Props['onRefresh']
}

function PoolDetail({ pool, allPools, revision, busy, act, edit, notify, back, collapsed, fold, reload, contextMenu }: DetailProps) {
  const [data, setData] = useState<Awaited<ReturnType<typeof api.poolPage>>>()
  const [error, report] = useState('')
  const [query, search] = useState('')
  const [status, filter] = useState('')
  const [dates, setDates] = useState<PoolDateRange | null>(null)
  const [viewId, setViewId] = useState('')
  const [page, go] = useState(1)
  const [selected, select] = useState<string[]>([])
  const [importing, toggle] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [record, inspect] = useState<DataPoolItem>()
  const [viewsOpen, setViewsOpen] = useState(false)
  const [sort, setSort] = useState<ViewSortRule>()
  const [saved, setSaved] = useState<{ message: string }>()
  useEffect(() => {
    if (!saved) return
    const timeout = setTimeout(() => setSaved(undefined), 2400)
    return () => clearTimeout(timeout)
  }, [saved])
  const [tick, bump] = useState(0)
  const [fieldModal, setFieldModal] = useState<DataField | null | undefined>(undefined)
  const [addedField, setAddedField] = useState<string>()
  const [viewModal, setViewModal] = useState<DataView | null | undefined>(undefined)
  const [result, setResult] = useState('')
  const [menu, setMenu] = useState(false)
  const { ask, dialog } = useConfirmation()
  const { id, updated_at, total_count, available_count, consumed_count, claimed_count, review_count } = pool
  const currentPool = data || pool
  const locked = hasLockedPoolRows(currentPool)
  const views = data?.views || pool.views || []
  const activeView = views.find(v => v.id === viewId)
  const filters = useMemo(() => ({
    query: query.trim(), status, view_id: viewId, ...dates,
    ...(sort ? { sort_field: sort.field, direction: sort.direction } : {}),
  }), [query, status, viewId, dates, sort])

  useEffect(() => {
    const controller = new AbortController()
    const timer = setTimeout(async () => {
      try {
        const next = await api.poolPage(id, page, filters, controller.signal)
        if (controller.signal.aborted) return
        setData(next)
        report('')
        go(next.page)
        select(ids => ids.filter(key => next.items?.some(item => item.id === key)))
      } catch (e) {
        if (!controller.signal.aborted) report(String(e))
      }
    }, query ? 180 : 0)
    return () => { clearTimeout(timer); controller.abort() }
  }, [id, updated_at, total_count, available_count, claimed_count, review_count, revision, tick, page, filters])

  function changeDates(range: PoolDateRange | null) {
    changePage(1, query, status, viewId, range)
  }
  function changePage(next: number, value = query, state = status, nextView = viewId, range = dates) {
    if (next === page && value === query && state === status && nextView === viewId && range === dates) return
    setDates(range)
    search(value)
    filter(state)
    if (nextView !== viewId) {
      setSort(undefined)
      setAddedField(undefined)
    }
    setViewId(nextView)
    go(next)
    select([])
    setData(undefined)
    report('')
  }
  const rows = data?.items || []
  const checked = rows.filter(item => selected.includes(item.id))
  async function copy(items: DataPoolItem[]) {
    try {
      await navigator.clipboard.writeText(items.map(i => i.raw_text).join('\n'))
      notify(t('已复制', 'Copied'), 'success')
    } catch { notify(t('无法访问剪贴板', 'Clipboard unavailable'), 'warn') }
  }
  function remove(items: DataPoolItem[]) {
    ask(t('删除记录', 'Delete records'), pool.name + ' · ' + t('永久删除选中的 ', 'Permanently delete ') + items.length
      + t(' 条记录？', ' selected records?'), () => act(async () => {
        await api.deletePoolItems(id, items.map(i => i.id))
        select([])
        inspect(undefined)
      }))
  }
  function resolveReview(decision: PoolReviewDecision) {
    const reviewId = record?.review_id
    if (record?.status !== 'review' || !reviewId) return
    const action = reviewActions[decision]
    ask(action.label, `${pool.name} #${record.seq} · ${action.warning}`, () => act(async () => {
      try {
        await api.resolvePoolRow(id, record.id, reviewId, decision)
        notify(action.success, 'success')
      } catch (e) {
        // Refresh even if someone else resolved this review or the reply was lost.
        notify(String(e), 'error')
      }
      inspect(undefined)
      select([])
    }), decision === 'release')
  }
  const actions = [
    {
      label: t('实际取用一条', 'Take one record'), icon: DatabaseZap, disabled: !available_count,
      warning: t('将实际消耗一条数据或推进游标，继续取用？', 'This may consume a record or advance the cursor. Continue?'),
      run: async () => {
        const r = await api.popPoolItem(id)
        setResult(r.empty ? t('数据已用完', 'Empty') : JSON.stringify(r.item, null, 2))
      },
    },
    {
      label: t('重置', 'Reset'), icon: ListRestart, disabled: !total_count || locked,
      warning: t('将所有记录恢复为可用，并重置游标？', 'Make all records available again and reset the cursor?'),
      run: () => api.resetPool(id, { summary: true }),
    },
    {
      label: t('清理已使用', 'Clear consumed'), icon: Trash2, disabled: !consumed_count, danger: true,
      warning: t('永久删除已使用的记录？', 'Permanently delete consumed records?') + ' (' + consumed_count + ')',
      run: () => api.clearPoolConsumed(id),
    },
    {
      label: t('删除数据池', 'Delete pool'), icon: Trash2, disabled: locked, danger: true,
      warning: t('永久删除该数据池和全部记录？', 'Permanently delete this pool and all records?'),
      run: () => api.deletePool(id),
    },
  ]
  const copyLabel = t('复制', 'Copy')
  const clearLabel = t('清除筛选', 'Clear filters')
  const more = t('取用与维护', 'Use and maintain')
  const listToggle = collapsed ? t('展开数据池列表', 'Show pool list') : t('收起数据池列表', 'Hide pool list')

  async function createRows(items: NewRows) {
    try {
      const result = await api.pushPoolItems(id, { items }, { summary: true })
      bump(n => n + 1)
      setSaved({ message: t('已新增 ', 'Added ') + result.added + t(' 条记录', ' records') })
      void reload().catch(e => notify(String(e), 'error'))
      return true
    } catch (e) {
      notify(String(e), 'error')
      return false
    }
  }
  // A failed refresh must never make a successful write look like it needs resubmitting.
  async function saveEdit(write: Promise<unknown>) {
    try {
      await write
      setSaved({ message: t('已保存', 'Saved') })
    } catch (e) {
      setSaved(undefined)
      notify(String(e), 'error')
    } finally {
      bump(n => n + 1)
      void reload().catch(e => notify(String(e), 'error'))
    }
  }
  function patchRow(itemId: string, patch: { cells?: Record<string, any>; status?: 'available' | 'consumed' }) {
    return saveEdit(api.patchPoolRow(id, itemId, patch))
  }

  return <div className="ops-detail">
    <div className="pool-detail-head" onContextMenu={contextMenu}>
      <Back label={t('返回数据池', 'Back to pools')} onClick={back} />
      <button className="icon-btn ghost pool-fold" title={listToggle} aria-label={listToggle} onClick={() => fold(!collapsed)}>
        {collapsed ? <PanelLeftOpen /> : <PanelLeftClose />}
      </button>
      <div className="pool-head-meta">
        <h3 className="truncate" title={[pool.name, pool.description].filter(Boolean).join(' · ')}>{pool.name}</h3>
        <span className="badge" title={descriptions[pool.mode]}>{modes[pool.mode]}</span>
      </div>
      <div className="tools">
          <Refresh busy={busy} onClick={() => act(async () => {})} />
          <button disabled={busy} onClick={() => toggle(true)} title={importLabel} aria-label={importLabel}><Upload /><span>{importLabel}</span></button>
          <button disabled={busy || !data || !total_count} onClick={() => setExporting(true)} title={exportLabel} aria-label={exportLabel}>
            <Download /><span>{t('导出', 'Export')}</span>
          </button>
          <button className="pool-add-field" title={t('添加字段', 'Add field')} aria-label={t('添加字段', 'Add field')}
            disabled={busy} onClick={() => setFieldModal(null)}><Columns3 /><span>{t('添加字段', 'Add field')}</span></button>
          <button className="primary" disabled={busy} onClick={() => inspect(EMPTY_NEW_RECORD(currentPool))}><Plus />{t('新增行', 'Add row')}</button>
          <Popover.Root open={menu} onOpenChange={setMenu}>
            <Popover.Trigger className="icon-btn" aria-label={more} title={more} disabled={busy}><Ellipsis /></Popover.Trigger>
            <Popover.Portal>
              <Popover.Content className="ops-ui pool-menu" sideOffset={5} align="end">
                <small className="px-2 py-1">{more}</small>
                <button className="ghost" disabled={busy} onClick={() => { setMenu(false); edit() }}>
                  <Pencil />{t('编辑数据池', 'Edit pool')}
                </button>
                <span className="pool-menu-sep" />
                {actions.map(({ label, icon: Icon, disabled, warning, danger, run }) =>
                  <button key={label} className={danger ? 'ghost danger' : 'ghost'} disabled={disabled || busy}
                    onClick={() => { setMenu(false); ask(label, pool.name + ' · ' + warning, () => act(run), !!danger) }}>
                    <Icon />{label}
                  </button>)}
              </Popover.Content>
            </Popover.Portal>
          </Popover.Root>
      </div>
    </div>

    <div className="pool-toolbar" hidden={!!checked.length}>
      <Popover.Root open={viewsOpen} onOpenChange={setViewsOpen}>
        <Popover.Trigger className="pool-view-trigger ghost" title={t('切换或创建视图', 'Switch or create views')}>
          {activeView?.view_type === 'kanban' ? <Kanban /> : activeView ? <ListFilter /> : <Table2 />}
          <span className="truncate">{activeView?.name ?? t('全部数据', 'All rows')}</span><ChevronDown />
        </Popover.Trigger>
        <Popover.Portal>
          <Popover.Content className="ops-ui pool-menu pool-view-menu" align="start" sideOffset={5}>
            <button className="ghost" aria-pressed={!viewId} onClick={() => { changePage(1, query, status, ''); setViewsOpen(false) }}>
              <Table2 />{t('全部数据', 'All rows')}{!viewId && <Check />}
            </button>
            {views.map(v => <div className="flex gap-1" key={v.id}>
              <button type="button" className="ghost min-w-0 flex-1" aria-pressed={viewId === v.id}
                onClick={() => { changePage(1, query, status, v.id); setViewsOpen(false) }}>
                {v.view_type === 'kanban' ? <Kanban /> : <ListFilter />}
                <span className="truncate">{v.name}</span>{viewId === v.id && <Check />}
              </button>
              <button className="ghost icon-btn" title={t('编辑视图', 'Edit view')} aria-label={t('编辑视图', 'Edit view') + ' ' + v.name}
                onClick={() => { setViewsOpen(false); setViewModal(v) }}><Pencil /></button>
            </div>)}
            <span className="pool-menu-sep" />
            <button className="ghost" onClick={() => { setViewsOpen(false); setViewModal(null) }}><Plus />{t('新建视图', 'New view')}</button>
          </Popover.Content>
        </Popover.Portal>
      </Popover.Root>
      <div className="segments pool-status">
        {[
          ['', t('全部', 'All'), currentPool.total_count],
          ['available', poolStates.available, currentPool.available_count],
          ['review', poolStates.review, currentPool.review_count ?? 0],
          ['claimed', poolStates.claimed, currentPool.claimed_count ?? 0],
          ['consumed', poolStates.consumed, currentPool.consumed_count],
        ].filter(([key, , n]) => n || key === status || (key !== 'claimed' && key !== 'review')).map(([key, label, n]) =>
          <button key={key} aria-pressed={key === status} onClick={() => changePage(1, query, String(key), viewId)}>
            {label} <span>{n}</span>
          </button>)}
      </div>
      <PoolDates value={dates} change={changeDates} />
      <SearchBox value={query} change={value => changePage(1, value)} label={t('搜索内容或运行 ID', 'Search records or run ID')} />
    </div>
    <DateSummary value={dates} change={changeDates} />
    {!!checked.length && <div className="bar ops-selection">
      <button className="ghost" onClick={() => select([])}>{t('取消选择', 'Deselect')} · {checked.length}</button>
      <div className="tools">
        <button onClick={() => copy(checked)}><Copy />{copyLabel}</button>
        <button disabled={busy} onClick={() => setExporting(true)}>
          <Download />{t('导出', 'Export')}
        </button>
        <button className="danger" disabled={busy || checked.some(isPoolRowLocked)} onClick={() => remove(checked)}><Trash2 />{t('删除', 'Delete')}</button>
      </div>
    </div>}
    {error ? <p role="alert" className="note bad">{error}</p>
      : activeView?.view_type === 'kanban' && rows.length ? (
        <div className="scroll">
          <KanbanBoard
            pool={currentPool}
            view={activeView}
            rows={rows}
            busy={busy}
            onInspect={inspect}
            onPatchRow={patchRow}
          />
        </div>
        ) : (
          <PoolRecords
            pool={currentPool}
            view={activeView}
            rows={rows}
            busy={busy}
            selected={selected}
            select={select}
            inspect={inspect}
            remove={remove}
            onAddField={() => setFieldModal(null)}
            addedField={addedField}
            onFieldShown={() => setAddedField(undefined)}
            onEditField={f => setFieldModal(f)}
            onPatchRow={patchRow}
            onCreateRows={createRows}
            sort={sort}
            onSort={next => { setSort(next); go(1); select([]) }}
            onEditText={(item, text) => {
              if (!text.trim()) return notify(t('记录不能为空', 'Enter a non-empty value'), 'warn')
              void saveEdit(api.editPoolItem(id, item.id, item.raw_text, text))
            }}
            loading={!data}
            empty={total_count || query || status || viewId || dates
              ? <Empty icon={Search} title={t('没有匹配的记录', 'No matches')}>
                  <button onClick={() => changePage(1, '', '', '', null)}>{clearLabel}</button>
                </Empty>
              : <Empty icon={Table2} title={t('从第一行开始', 'Enter your first row')}>
                  <p>{t('在上方输入并按回车保存，或从表格粘贴多行。', 'Type above and press Enter, or paste rows from a spreadsheet.')}</p>
                  <div className="tools">
                    <button onClick={() => toggle(true)}><Upload />{t('导入文件', 'Import file')}</button>
                    <button onClick={() => setFieldModal(null)}><Plus />{t('添加列', 'Add column')}</button>
                  </div>
                </Empty>}
          />
        )}
    {data && !error && <div className="ops-bottom bar">
      <small>{t('共 ', 'Total ')}{data.matches}{t(' 条', data.matches === 1 ? ' record' : ' records')}
        {saved ? <span className="pool-saved" role="status"><Check size={13}/>{saved.message}</span>
          : !!rows.length && <span className="record-hint">{t(' · 单击编辑 · Tab 换列 · 回车保存', ' · Click to edit · Tab across · Enter to save')}</span>}
      </small>
      <Pager page={data.page} pages={data.pages} change={changePage} disabled={busy} label={t('数据分页', 'Record pages')}/>
    </div>}
    {exporting && data && <ExportRecords pool={data} selected={checked.map(item => item.id)}
      filters={filters} close={() => setExporting(false)} />}
    {record && (
      <RecordDrawer
        pool={currentPool}
        record={record}
        busy={busy}
        close={() => inspect(undefined)}
        copy={() => copy([record])}
        remove={() => remove([record])}
        resolveReview={resolveReview}
        save={value => act(async () => {
          if (record.id === '__new__') {
            await api.pushPoolItems(id, { items: [value] }, { summary: true })
            inspect(undefined)
            notify(t('已新增记录', 'Row added'), 'success')
            return
          }
          await api.editPoolItem(id, record.id, record.raw_text, value)
          inspect(undefined)
          notify(t('记录已更新', 'Record updated'), 'success')
        })}
        patchRow={(cells, rowStatus) => act(async () => {
          if (record.id === '__new__') {
            await api.createPoolRow(id, cells, rowStatus || 'available')
            notify(t('已新增记录', 'Row added'), 'success')
          } else {
            await api.patchPoolRow(id, record.id, { cells, status: rowStatus })
            notify(t('记录已更新', 'Record updated'), 'success')
          }
          inspect(undefined)
        })}
      />
    )}
    {fieldModal !== undefined && (
      <FieldDialog
        pool={currentPool}
        allPools={allPools}
        field={fieldModal}
        busy={busy}
        close={() => setFieldModal(undefined)}
        onSave={payload => act(async () => {
          if (fieldModal) {
            await api.updatePoolField(id, fieldModal.id, payload)
            notify(t('字段已更新', 'Field updated'), 'success')
          } else {
            const created = await api.createPoolField(id, payload)
            setAddedField(created.id)
            notify(t('已添加字段', 'Field added'), 'success')
          }
          setFieldModal(undefined)
        })}
        onDelete={fieldModal ? () => ask(t('删除字段', 'Delete field'), t('确认删除字段「', 'Delete field "') + fieldModal.name + t('」？', '"?'), () => act(async () => {
          await api.deletePoolField(id, fieldModal.id)
          if (sort?.field === fieldModal.id) setSort(undefined)
          setFieldModal(undefined)
          notify(t('字段已删除', 'Field deleted'), 'info')
        }), true) : undefined}
      />
    )}
    {viewModal !== undefined && (
      <ViewDialog
        pool={currentPool}
        view={viewModal}
        busy={busy}
        close={() => setViewModal(undefined)}
        onSave={payload => act(async () => {
          if (viewModal) {
            await api.updatePoolView(id, viewModal.id, payload)
            notify(t('视图已更新', 'View updated'), 'success')
          } else {
            const created = await api.createPoolView(id, payload)
            changePage(1, query, status, created.id)
            notify(t('已创建视图', 'View created'), 'success')
          }
          setViewModal(undefined)
        })}
        onDelete={viewModal ? () => ask(t('删除视图', 'Delete view'), t('确认删除视图「', 'Delete view "') + viewModal.name + t('」？', '"?'), () => act(async () => {
          await api.deletePoolView(id, viewModal.id)
          if (viewId === viewModal.id) changePage(1, query, status, '')
          setViewModal(undefined)
        }), true) : undefined}
      />
    )}
    {result && <OpsDialog icon={DatabaseZap} title={t('取用结果', 'Taken record')} close={() => setResult('')}>
      <pre className="ops-body scroll">{result}</pre>
    </OpsDialog>}
    {importing && <ImportRecords pool={pool} busy={busy} act={act} notify={notify}
      close={() => toggle(false)} done={() => { toggle(false); select([]); changePage(1, '', '', viewId) }} />}
    {dialog}
  </div>
}
