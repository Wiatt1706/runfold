import { AssistantText } from '../ui/AssistantText'
import { LiveReply, useReplyProgress } from '../ui/LiveReply'
import { UsageBadge } from '../ui/UsageBadge'
import { useEffect, useRef, useState } from 'react'
import * as Popover from '@radix-ui/react-popover'
import {
  ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight, Copy, Database, DatabaseZap, Download, Ellipsis, FileUp,
  Kanban, ListFilter, ListRestart, Pencil, Plus, Search, Sparkles, Table2, Trash2, Upload,
} from 'lucide-react'
import { t } from '../../locale'
import { api } from '../../api/client'
import type { AIUsageSummary, DataField, DataFieldType, DataPool, DataPoolItem, DataView, PoolReviewDecision } from '../../types'
import { hasLockedPoolRows, isPoolRowLocked, poolStates, reviewActions } from '../../utils/poolRows'
import { Back, Empty, Operations, OpsDialog, Refresh, SearchBox, downloadText, useConfirmation } from '../Operations'
import type { Props } from './ApprovalsPoolsView'
import { ImportRecords } from './ImportRecords'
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
    value: base,
    raw_text: '',
    status: 'available',
    created_at: '',
  }
}

export function Pools({ pools, onRefresh, onNotify }: Props) {
  const [id, choose] = useState('')
  const [detail, show] = useState(false)
  const [search, find] = useState('')
  const [form, edit] = useState<DataPool | null>()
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
  const list = pools.filter(p => (p.name + ' ' + p.description).toLowerCase().includes(search.trim().toLowerCase()))
  const active = list.find(p => p.id === id) || list[0]
  // Pin the visible pool when background runs reorder the list by update time.
  useEffect(() => {
    if (!busy && !search && active && !pools.some(p => p.id === id)) choose(active.id)
  }, [active, search, pools, id, busy])
  const act: Act = async fn => {
    if (busy) return
    setBusy(true)
    try {
      await fn()
      await onRefresh()
      refresh(r => r + 1)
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

  return <Operations title={t('数据池', 'Data pools')} icon={Database} actions={<>
    <Refresh busy={busy} onClick={() => act(async () => {})} />
    <button disabled={busy} onClick={() => setAiOpen(true)} title={t('用自然语言让 AI 自动设计表结构、关联列和示例行', 'Generate multidimensional tables with AI')}>
      <Sparkles />{t('AI 建表', 'AI Table')}
    </button>
    <button disabled={busy} onClick={() => installTemplate('account_proxy')} title={t('一键创建「账号资产库 + 代理节点库」跨表关联示例', 'Create linked Account + Proxy starter tables')}>
      <Sparkles />{t('关联示例', 'Starter link')}
    </button>
    <button className="primary" disabled={busy} onClick={() => edit(null)}><Plus />{createLabel}</button>
  </>}>
    {!pools.length ? <div className="ops-panel">
      <Empty icon={Database} title={t('还没有数据池', 'No pools yet')}>
        <p>{t('新建数据表后，可粘贴文本/CSV、添加跨表关联列与视图，供流程逐条取用与写回。', 'Create a table to paste records, import CSV/JSON, or link tables across workflows.')}</p>
        <div className="tools">
          <button className="primary" onClick={() => edit(null)}><Plus />{t('创建第一个数据池', 'Create your first pool')}</button>
          <button onClick={() => setAiOpen(true)}><Sparkles />{t('AI 智能建表', 'Create with AI')}</button>
          <button onClick={() => installTemplate('account_proxy')}><Sparkles />{t('生成账号+代理关联示例', 'Account + Proxy template')}</button>
        </div>
      </Empty>
    </div> : <div className="ops-panel ops-split pools-view" data-detail={detail && !!active} data-collapsed={collapsed}>
      <div className="ops-list">
        <div className="stack p-3">
          <div className="bar"><strong>{t('我的数据池', 'My pools')} · {list.length}</strong>
            <small>{t('可用 / 总数', 'Available / total')}</small>
          </div>
          <SearchBox label={t('搜索数据池', 'Find a pool')} value={search} change={find} />
        </div>
        <div className="scroll list-rows">
          {!list.length && <Empty icon={Search} title={t('没有匹配的数据池', 'No matching pools')}>
            <button onClick={() => find('')}>{t('清除搜索', 'Clear search')}</button>
          </Empty>}
          {list.map(p => {
            const colCount = p.fields?.length || 0
            return <button key={p.id} aria-current={active.id === p.id} className="ops-row pool-row"
              disabled={busy} onClick={() => { choose(p.id); show(true) }}>
              <span className="pool-row-icon"><Database /></span>
              <span className="row-text">
                <span className="pool-row-title">
                  <strong className="truncate" title={p.name}>{p.name}</strong>
                  <span className="pool-row-count" title={`${t('可用', 'Available')} ${p.available_count} / ${t('总计', 'Total')} ${p.total_count}`}>
                    {p.available_count}<small> / {p.total_count}</small>
                  </span>
                </span>
                <span className="meter"><i style={{ width: (100 * p.available_count) / (p.total_count || 1) + '%' }} /></span>
                <span className="pool-row-meta">
                  <span className="pool-chip">{modes[p.mode]}</span>
                  {colCount > 0 && <span className="pool-chip">{colCount}{t(' 列', ' cols')}</span>}
                  {!!p.review_count && <span className="badge warn">{poolStates.review} {p.review_count}</span>}
                  {!!p.claimed_count && <span className="badge info">{poolStates.claimed} {p.claimed_count}</span>}
                  {!p.available_count && !hasLockedPoolRows(p) && <span className="badge warn">
                    {p.total_count ? t('已用完', 'Depleted') : t('暂无数据', 'Empty')}
                  </span>}
                </span>
              </span>
            </button>
          })}
        </div>
      </div>
      {active && <PoolDetail key={active.id} pool={active} allPools={pools} revision={revision} busy={busy}
        act={act} edit={() => edit(active)} notify={onNotify} back={() => show(false)}
        collapsed={collapsed} fold={fold} reload={onRefresh} />}
    </div>}
    {form !== undefined && <PoolForm value={form} busy={busy} close={() => edit(undefined)}
      save={payload => act(async () => {
        const saved = form ? await api.updatePool(form.id, payload) : await api.createPool(payload)
        choose(saved.id)
        find('')
        edit(undefined)
        show(true)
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
  </Operations>
}

function PoolForm({ value, busy, save, close }: {
  value: DataPool | null
  busy: boolean
  save: (data: Pick<DataPool, 'name' | 'mode' | 'description'> & { fields?: Array<{ name: string; field_type: DataFieldType; config?: Record<string, any> }> }) => void
  close: () => void
}) {
  const [mode, setMode] = useState<DataPool['mode']>(value?.mode || 'consume_once')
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
      } else {
        save(base)
      }
    }}>
      <div className="ops-body stack scroll">
        <label className="field">{t('名称', 'Name')}
          <input name="name" required pattern=".*\S.*" defaultValue={value?.name} placeholder={t('例如，待处理订单', 'e.g. Incoming orders')} />
        </label>
        <label className="field">{t('说明', 'Description')}
          <input name="description" defaultValue={value?.description} placeholder={t('选填', 'Optional')} />
        </label>
        {!value && (
          <div className="field">{t('初始列结构', 'Initial structure')}
            <div className="segments">
              <button type="button" aria-pressed={preset === 'simple'} onClick={() => setPreset('simple')}>
                {t('极简队列（导入自动建列）', 'Simple / Auto-infer')}
              </button>
              <button type="button" aria-pressed={preset === 'pipeline'} onClick={() => setPreset('pipeline')}>
                {t('多维任务表（含状态与结果列）', 'Multi-column task table')}
              </button>
            </div>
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
        <button disabled={busy} className="primary">{t('保存', 'Save')}</button>
      </div>
    </form>
  </OpsDialog>
}

type DetailProps = {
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

function PoolDetail({ pool, allPools, revision, busy, act, edit, notify, back, collapsed, fold, reload }: DetailProps) {
  const [data, setData] = useState<Awaited<ReturnType<typeof api.poolPage>>>()
  const [error, report] = useState('')
  const [query, search] = useState('')
  const [status, filter] = useState('')
  const [viewId, setViewId] = useState('')
  const [page, go] = useState(1)
  const [selected, select] = useState<string[]>([])
  const [importing, toggle] = useState(false)
  const [record, inspect] = useState<DataPoolItem>()
  const [addTick, setAddTick] = useState(0)
  const [tick, bump] = useState(0)
  const [fieldModal, setFieldModal] = useState<DataField | null | undefined>(undefined)
  const [viewModal, setViewModal] = useState<DataView | null | undefined>(undefined)
  const [result, setResult] = useState('')
  const [menu, setMenu] = useState(false)
  const { ask, dialog } = useConfirmation()
  const { id, updated_at, total_count, available_count, consumed_count, claimed_count, review_count } = pool
  const currentPool = data || pool
  const locked = hasLockedPoolRows(currentPool)
  const views = data?.views || pool.views || []
  const activeView = views.find(v => v.id === viewId)

  useEffect(() => {
    const controller = new AbortController()
    const timer = setTimeout(async () => {
      try {
        const next = await api.poolPage(id, page, query.trim(), status, controller.signal, viewId)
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
  }, [id, updated_at, total_count, available_count, claimed_count, review_count, revision, tick, page, status, query, viewId])

  function changePage(next: number, value = query, state = status, nextView = viewId) {
    if (next === page && value === query && state === status && nextView === viewId) return
    search(value)
    filter(state)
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

  function addRow() {
    if (activeView?.view_type === 'kanban' || !(currentPool.fields?.length)) {
      inspect(EMPTY_NEW_RECORD(currentPool))
      return
    }
    setAddTick(n => n + 1)
  }
  async function createRow(cells: Record<string, any>) {
    try {
      await api.createPoolRow(id, cells)
      bump(n => n + 1)
      await reload()
      notify(t('已新增记录', 'Row added'), 'success')
      return true
    } catch (e) {
      notify(String(e), 'error')
      return false
    }
  }
  async function createRows(cells: Record<string, any>[]) {
    try {
      const result = await api.pushPoolItems(id, { items: cells }, { summary: true })
      bump(n => n + 1)
      await reload()
      notify(t('已新增 ', 'Added ') + result.added + t(' 条记录', ' records'), 'success')
    } catch (e) {
      notify(String(e), 'error')
    }
  }
  // 内联编辑不锁 busy，连续回车录入时不能丢改动。
  async function patchRow(itemId: string, patch: { cells?: Record<string, any>; status?: 'available' | 'consumed' }) {
    try {
      await api.patchPoolRow(id, itemId, patch)
      bump(n => n + 1)
      await reload()
    } catch (e) {
      notify(String(e), 'error')
    }
  }

  return <div className="ops-detail">
    <Back label={t('返回数据池', 'Back to pools')} onClick={back} />
    <div className="ops-section pool-detail-head">
      <div className="bar">
        <div className="grow min-w-0">
          <div className="pool-head-meta">
            <h3 className="truncate" title={pool.name}>{pool.name}</h3>
            <span className="badge" title={descriptions[pool.mode]}>{modes[pool.mode]}</span>
          </div>
          {pool.description && <p className="line-clamp-2 mt-1" title={pool.description}>{pool.description}</p>}
        </div>
        <div className="tools">
          <button className="icon-btn ghost" title={listToggle} aria-label={listToggle} onClick={() => fold(!collapsed)}>
            {collapsed ? <ChevronsRight /> : <ChevronsLeft />}
          </button>
          <button className="primary" disabled={busy} onClick={addRow}><Plus />{t('新增行', 'Add row')}</button>
          <button disabled={busy} onClick={() => toggle(true)}><Upload />{importLabel}</button>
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
    </div>

    <div className="pool-toolbar">
      <div className="pool-views">
        <button type="button" aria-pressed={!viewId} onClick={() => changePage(1, query, status, '')}>
          <Table2 />{t('全部数据', 'All rows')}
        </button>
        {views.map(v => (
          <span className="pool-view" key={v.id}>
            <button type="button" aria-pressed={viewId === v.id} onClick={() => changePage(1, query, status, v.id)}>
              {v.view_type === 'kanban' ? <Kanban /> : <ListFilter />}
              <span className="truncate">{v.name}</span>
            </button>
            {viewId === v.id && (
              <button type="button" className="ghost icon-btn pool-view-edit" aria-label={t('编辑视图', 'Edit view')}
                title={t('编辑视图', 'Edit view')} onClick={() => setViewModal(v)}><Pencil /></button>
            )}
          </span>
        ))}
        <button type="button" className="ghost pool-view-new" onClick={() => setViewModal(null)}>
          <Plus />{t('视图', 'View')}
        </button>
      </div>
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
      <SearchBox value={query} change={value => changePage(1, value)} label={t('搜索内容或运行 ID', 'Search records or run ID')} />
    </div>
    {!!checked.length && <div className="bar ops-selection">
      <strong>{t('已选择 ', 'Selected ')}{checked.length}</strong>
      <div className="tools">
        <button onClick={() => copy(checked)}><Copy />{copyLabel}</button>
        <button onClick={() => downloadText(JSON.stringify(checked.map(i => i.value), null, 2), pool.name + '.json')}>
          <Download />{t('导出', 'Export')}
        </button>
        <button className="danger" disabled={busy || checked.some(isPoolRowLocked)} onClick={() => remove(checked)}><Trash2 />{t('删除', 'Delete')}</button>
      </div>
    </div>}
    <div className="scroll" key={page + status + query + viewId}>
      {error ? <p role="alert" className="note bad">{error}</p>
        : !data ? <p role="status" className="p-5">{t('加载中…', 'Loading…')}</p>
        : !rows.length ? <Empty icon={total_count || viewId ? Search : FileUp}
          title={total_count || viewId ? t('没有匹配的记录', 'No matches') : t('这个数据池还没有记录', 'No records yet')}>
          {total_count || viewId ? <button onClick={() => changePage(1, '', '', '')}>{clearLabel}</button> :
            <div className="tools">
              <button onClick={() => toggle(true)}><FileUp />{t('粘贴数据或选择文件', 'Paste data or choose a file')}</button>
              {(currentPool.fields?.length || 0) > 0 && (
                <button className="primary" onClick={() => inspect(EMPTY_NEW_RECORD(currentPool))}><Plus />{t('直接新增一行', 'Add row')}</button>
              )}
            </div>}
        </Empty>
        : activeView?.view_type === 'kanban' ? (
          <KanbanBoard
            pool={currentPool}
            view={activeView}
            rows={rows}
            busy={busy}
            onInspect={inspect}
            onPatchRow={patchRow}
          />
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
            onEditField={f => setFieldModal(f)}
            onPatchRow={patchRow}
            onCreateRow={createRow}
            onCreateRows={createRows}
            addSignal={addTick}
          />
        )}
    </div>
    {data && !error && <div className="ops-bottom bar">
      <small>{t('共 ', 'Total ')}{data.matches}{t(' 条', data.matches === 1 ? ' record' : ' records')}
        {!!rows.length && <span className="record-hint">{t(' · 单击单元格直接编辑，回车保存；可直接粘贴多行数据', ' · Click a cell to edit, Enter to save, paste rows to bulk add')}</span>}
      </small>
      <div className="tools">
        <button className="icon-btn" aria-label={t('上一页', 'Previous page')} disabled={busy || data.page <= 1} onClick={() => changePage(data.page - 1)}><ChevronLeft /></button>
        <small>{data.page} / {data.pages}</small>
        <button className="icon-btn" aria-label={t('下一页', 'Next page')} disabled={busy || data.page >= data.pages} onClick={() => changePage(data.page + 1)}><ChevronRight /></button>
      </div>
    </div>}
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
            await api.createPoolField(id, payload)
            notify(t('已添加字段', 'Field added'), 'success')
          }
          setFieldModal(undefined)
        })}
        onDelete={fieldModal ? () => ask(t('删除字段', 'Delete field'), t('确认删除字段「', 'Delete field "') + fieldModal.name + t('」？', '"?'), () => act(async () => {
          await api.deletePoolField(id, fieldModal.id)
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
            setViewId(created.id)
            notify(t('已创建视图', 'View created'), 'success')
          }
          setViewModal(undefined)
        })}
        onDelete={viewModal ? () => ask(t('删除视图', 'Delete view'), t('确认删除视图「', 'Delete view "') + viewModal.name + t('」？', '"?'), () => act(async () => {
          await api.deletePoolView(id, viewModal.id)
          if (viewId === viewModal.id) setViewId('')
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
