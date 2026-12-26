import React, { useEffect, useRef, useState } from 'react'
import { Loader2, Database, X, Zap, ChevronDown, Search, Plus, RotateCcw } from 'lucide-react'
import { createNewStep } from '../../../constants/actions'
import { api } from '../../../api/client'
import type { WorkflowStep } from '../../../types'
import { Button } from '../../ui/button'
import { SimpleSelect } from '../../ui/select'
import { findStepLocation, insertStepAtLocation, poolBinding, updateStepInTree } from '../stepTree'
import { cn } from '../../../lib/utils'
import { hasLockedPoolRows } from '../../../utils/poolRows'
import type { InspectorProps } from '../StepInspector'
import type { StepFields } from './useStepFields'

/** Dot colour per binding source — adding a source only needs one entry here + one group descriptor */
const BINDING_DOTS = {
  pool: 'bg-[#4285f4]',
  feedback: 'bg-[#a142f4]',
  vars: 'bg-[#34a853]',
  secrets: 'bg-[#f9ab00]',
} as const

export function useBoundText(
  fields: StepFields | null, { onLink, onInsertBefore }: InspectorProps,
) {
  // Binding picker: a compact popover (one trigger row) instead of an always-expanded panel
  const [bindingQuery, setBindingQuery] = useState('')
  const [bindingOpen, setBindingOpen] = useState(false)
  const [bindingTab, setBindingTab] = useState<'pool' | 'feedback' | 'vars' | 'secrets'>('pool')
  const [bindingAnchor, setBindingAnchor] = useState<{ top: number; left: number; width: number } | null>(null)
  const bindingPopRef = useRef<HTMLDivElement | null>(null)
  const bindingTriggerRef = useRef<HTMLButtonElement | null>(null)
  const bindingSearchRef = useRef<HTMLInputElement | null>(null)

  // Data-pool dialog: create a pool or edit an existing one's content, right from the inspector
  const [poolDialogOpen, setPoolDialogOpen] = useState(false)
  const [poolDialogId, setPoolDialogId] = useState('')
  const [poolDraftText, setPoolDraftText] = useState('')
  const [poolBusy, setPoolBusy] = useState('')
  const [poolCreating, setPoolCreating] = useState(false)
  const [poolNewName, setPoolNewName] = useState('')
  const [poolNewMode, setPoolNewMode] = useState<'consume_once' | 'cycle' | 'random'>('consume_once')
  const input = useRef<HTMLTextAreaElement | null>(null)

  // Dismiss the binding picker on outside click / Esc, and focus its search when opened
  useEffect(() => {
    if (!bindingOpen) return
    const onDown = (e: MouseEvent) => {
      const t = e.target as Node
      if (bindingPopRef.current?.contains(t) || bindingTriggerRef.current?.contains(t)) return
      setBindingOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setBindingOpen(false)
    }
    window.addEventListener('mousedown', onDown)
    window.addEventListener('keydown', onKey)
    const focusTimer = window.setTimeout(() => bindingSearchRef.current?.focus(), 30)
    return () => {
      window.removeEventListener('mousedown', onDown)
      window.removeEventListener('keydown', onKey)
      window.clearTimeout(focusTimer)
    }
  }, [bindingOpen])

  if (!fields || !['text_input', 'web_input'].includes(fields.step.type)) return null
  const { step, workflow, p, updateParam, onNotify, loadAuxData, ctxData } = fields
  const poolLocked = fields.pools.some(pl => pl.id === poolDialogId && hasLockedPoolRows(pl))
  const desktop = step.type === 'text_input'

  /** Insert a token at the caret of the bound field; fall back to appending when unfocused */
  const insertToken = (expr: string, source?: string) => {
    const el = input.current
    const cur = String(p.text ?? '')
    let start = el ? el.selectionStart : cur.length
    let end = el ? el.selectionEnd : cur.length
    if (start == null || start < 0 || start > cur.length) start = cur.length
    if (end == null || end < start) end = start
    const value = cur.slice(0, start) + expr + cur.slice(end)
    if (source) {
      const loc = findStepLocation(workflow.steps, step.id)
      if (!loc) return
      const read = createNewStep('pool_pop')
      const matched = fields.pools.find(pl => pl.name === source || pl.id === source)
      read.params = {...read.params, pool_id: matched?.id || '', pool_name: matched?.name || source, save_to: expr.slice(2, -2).split('.')[0]}
      const updated = updateStepInTree(workflow.steps, step.id, s => ({...s, params:{...s.params, text: value}}))
      onLink(insertStepAtLocation(updated, loc.parentId, loc.branch, read, loc.index), step.id)
    } else {
      updateParam('text', value)
    }
    requestAnimationFrame(() => {
      if (!el) return
      el.focus()
      const pos = start + expr.length
      el.setSelectionRange(pos, pos)
    })
  }

  const collectExtracted = (list: WorkflowStep[]): string[] => {
    const out: string[] = []
    for (const s of list) {
      if (s.type === 'random_choice' && s.params?.save_to) {
        out.push(s.params.save_to + '.name', s.params.save_to + '.index')
      } else if (['file_search', 'ocr_read', 'web_extract', 'clipboard_get', 'uia_get_text', 'web_eval_js'].includes(s.type) && s.params?.save_to) {
        out.push(String(s.params.save_to))
      } else if (s.type === 'set_var' && s.params?.key) {
        out.push(String(s.params.key))
      } else if ((s.type === 'loop_list' || s.type === 'loop') && s.params?.item_var) {
        out.push(String(s.params.item_var))
      }
      if (s.children?.length) out.push(...collectExtracted(s.children))
      if (s.else_children?.length) out.push(...collectExtracted(s.else_children))
    }
    return Array.from(new Set(out))
  }

  /** Append rows to the selected pool */
  const handlePoolAppend = async () => {
    if (!poolDialogId || !poolDraftText.trim()) return
    setPoolBusy('push')
    try {
      const res = await api.pushPoolItems(poolDialogId, { bulk_text: poolDraftText, parse_json_lines: true })
      onNotify(`已追加 ${res.added} 条到「${res.pool?.name || '数据池'}」`, 'success')
      setPoolDraftText('')
      await loadAuxData()
    } catch (e: any) {
      onNotify(`追加失败: ${e.message}`, 'error')
    } finally {
      setPoolBusy('')
    }
  }

  const handlePoolReset = async () => {
    if (!poolDialogId) return
    setPoolBusy('reset')
    try {
      const pl = await api.resetPool(poolDialogId)
      onNotify(`已重置「${pl.name}」，全部条目恢复可用`, 'info')
      await loadAuxData()
    } catch (e: any) {
      onNotify(`重置失败: ${e.message}`, 'error')
    } finally {
      setPoolBusy('')
    }
  }

  /** Create a real data pool (same as the Data Pool page) and optionally seed it immediately */
  const handleCreatePool = async () => {
    const name = poolNewName.trim()
    if (!name) {
      onNotify('请先填写数据池名称', 'warn')
      return
    }
    setPoolBusy('create')
    try {
      const created = await api.createPool({
        name,
        description: '在步骤属性中创建',
        mode: poolNewMode,
        initial_items: [],
      })
      onNotify(`已创建数据池「${created.name}」`, 'success')
      setPoolDialogId(created.id)
      setPoolCreating(false)
      setPoolNewName('')
      await loadAuxData()
      if (poolDraftText.trim()) {
        const res = await api.pushPoolItems(created.id, { bulk_text: poolDraftText, parse_json_lines: true })
        setPoolDraftText('')
        onNotify(`已写入 ${res.added} 条数据`, 'success')
        await loadAuxData()
      }
    } catch (e: any) {
      onNotify(`创建失败: ${e.message}`, 'error')
    } finally {
      setPoolBusy('')
    }
  }

  const extractedVars = collectExtracted(workflow.steps)
  const approvalVars = workflow.steps
    .filter((s) => s.type === 'human_approval')
    .map((s) => s.params?.save_to || 'client_feedback')

  const poolChips: { label: string; expr: string; source?: string }[] = []
  for (const pl of ctxData.pools || []) {
    const binding = poolBinding(workflow.steps, step.id, pl)
    const poolVarName = binding || 'pool_' + pl.id.replace(/^pool_/, '').replace(/[^a-zA-Z0-9_]/g, '_').slice(-12)
    const source = binding ? undefined : pl.name
    if (pl.fields?.length) {
      for (const f of pl.fields) {
        poolChips.push({ source, label: `${pl.name}.${f}`, expr: `{{${poolVarName}.${f}}}` })
      }
      poolChips.push({ source, label: `${pl.name} · 行ID`, expr: `{{${poolVarName}._id}}` })
    } else {
      poolChips.push({ source, label: pl.name, expr: `{{${poolVarName}}}` })
    }
  }
  const feedbackChips = (approvalVars.length ? approvalVars : ['client_feedback']).map((v) => ({
    label: `📱 {{${v}}}`,
    expr: `{{${v}}}`,
  }))
  // 嵌套循环：外层当前项在运行时通过 {{loops.N.变量}} / {{outer.变量}} 读取（各层互不覆盖）
  const ancestorLoopVars = (() => {
    const trail: WorkflowStep[] = []
    const locate = (list: WorkflowStep[], path: WorkflowStep[]): boolean => {
      for (const s of list) {
        if (s.id === step.id) {
          trail.push(...path)
          return true
        }
        if (s.children?.length && locate(s.children, [...path, s])) return true
        if (s.else_children?.length && locate(s.else_children, [...path, s])) return true
      }
      return false
    }
    locate(workflow.steps, [])
    return trail
      .filter((s) => s.type === 'loop_list' || s.type === 'loop')
      .map((s) => String(s.params?.item_var || (s.type === 'loop_list' ? 'card_text' : 'item')))
  })()
  const outerLoopChips = [
    ...ancestorLoopVars.map((v, i) => ({ label: `外层#${i} · ${v}`, expr: `{{loops.${i}.${v}}}` })),
    ...(ancestorLoopVars.length > 0
      ? [{ label: `上一层 · ${ancestorLoopVars[ancestorLoopVars.length - 1]}`, expr: `{{outer.${ancestorLoopVars[ancestorLoopVars.length - 1]}}}` }]
      : []),
  ]
  const varChips = [
    ...outerLoopChips,
    ...(workflow.inputs || []).map((i) => ({ label: `入参 · ${i.key}`, expr: `{{in.${i.key}}}` })),
    ...extractedVars.map((k) => ({ label: `提取 · ${k}`, expr: `{{${k}}}` })),
    ...Object.keys(workflow.variables || {}).map((k) => ({ label: k, expr: `{{${k}}}` })),
    ...(ctxData.variables || [])
      .filter((v: any) => !v.is_secret)
      .map((v: any) => ({ label: v.key, expr: `{{${v.key}}}` })),
  ]
  const secretChips = (ctxData.variables || [])
    .filter((v: any) => v.is_secret)
    .map((v: any) => ({ label: `🔑 ${v.key}`, expr: `{{secret.${v.key}}}` }))

  // One descriptor per source: adding a new binding source is a single entry here.
  const groups: Array<{
    key: 'pool' | 'feedback' | 'vars' | 'secrets'
    label: string
    empty: string
    items: Array<{ label: string; expr: string; source?: string }>
  }> = [
    { key: 'pool', label: '数据池', empty: '尚未创建数据池', items: poolChips },
    { key: 'feedback', label: '手机反馈', empty: '流程中暂无人工协助步骤', items: feedbackChips },
    { key: 'vars', label: '流程变量 / 提取结果', empty: '暂无变量', items: varChips },
    { key: 'secrets', label: '凭据', empty: '尚未配置凭据', items: secretChips },
  ]

  const q = bindingQuery.trim().toLowerCase()
  const activeGroup = groups.find((g) => g.key === bindingTab) || groups[0]
  const activeItems = q
    ? activeGroup.items.filter((c) => c.label.toLowerCase().includes(q) || c.expr.toLowerCase().includes(q))
    : activeGroup.items
  const openPicker = (e: React.MouseEvent) => {
    if (bindingOpen) {
      setBindingOpen(false)
      return
    }
    const r = (e.currentTarget as HTMLElement).getBoundingClientRect()
    const width = Math.min(344, window.innerWidth - 24)
    const left = Math.max(8, Math.min(r.right - width, window.innerWidth - width - 8))
    const height = 348
    const top = Math.max(8, Math.min(r.bottom + 6, window.innerHeight - height - 8))
    setBindingAnchor({ top, left, width })
    setBindingQuery('')
    setBindingOpen(true)
  }

  return (
    <>
      {/* One compact row — the heavy UI only appears when asked for */}
      <div className="flex items-center gap-1.5">
        <button
          ref={bindingTriggerRef}
          type="button"
          onClick={openPicker}
          className={cn(
            'flex-1 h-8 inline-flex items-center gap-1.5 px-2.5 rounded-lg border text-[11.5px] transition',
            bindingOpen
              ? 'bg-[#f8fbff] border-[#bfdbfe] text-[#1d4ed8]'
              : 'bg-white border-[#e4e6ed] text-[#475569] hover:border-[#bfdbfe] hover:bg-[#f8fbff]'
          )}
        >
          <Zap className="w-3.5 h-3.5 text-[#2563eb] shrink-0" />
          <span className="font-medium">插入动态数据</span>
          <span className="ml-auto text-[9.5px] text-[#a1a1aa] font-mono tabular-nums">
            {groups.reduce((n, g) => n + g.items.length, 0)}
          </span>
          <ChevronDown className={cn('w-3 h-3 text-[#94a3b8] shrink-0 transition-transform', bindingOpen && 'rotate-180')} />
        </button>
        <button
          type="button"
          onClick={() => {
            const first = ctxData.pools?.[0]?.id || ''
            if (!poolDialogId) setPoolDialogId(first)
            setPoolCreating((ctxData.pools || []).length === 0)
            setPoolDialogOpen(true)
          }}
          title="新建 / 管理数据池"
          className="h-8 shrink-0 inline-flex items-center gap-1 px-2 rounded-lg border border-[#e4e6ed] bg-white text-[11px] text-[#475569] hover:text-[#1d4ed8] hover:border-[#bfdbfe] transition"
        >
          <Database className="w-3.5 h-3.5" />
          数据池
        </button>
      </div>

      {onInsertBefore && (
        <div className="flex items-center gap-2 pt-0.5 pl-1">
          <span className="text-[9.5px] text-[#a1a1aa]">取数前置</span>
          <button
            type="button"
            onClick={() => onInsertBefore(step.id, 'human_approval')}
            className="text-[10px] text-[#6d28d9] hover:underline"
            title="在此输入框步骤之前插入一个「远程人工协助 / 区域截图反馈」步骤"
          >
            远程协助
          </button>
          <span className="text-[#e4e6ed]">·</span>
          <button
            type="button"
            onClick={e => { setBindingTab('pool'); openPicker(e) }}
            className="text-[10px] text-[#1d4ed8] hover:underline"
            title="从数据池选择字段，优先引用已有数据"
          >
            选择池字段
          </button>
        </div>
      )}

      {/* Floating picker (fixed, so the inspector's scroll area can never clip it) */}
      {bindingOpen && bindingAnchor && (
        <div
          ref={bindingPopRef}
          className="fixed z-[70] rounded-xl border border-[#e4e6ed] bg-white shadow-[0_18px_50px_-20px_rgba(15,23,42,0.4)] overflow-hidden"
          style={{ top: bindingAnchor.top, left: bindingAnchor.left, width: bindingAnchor.width }}
        >
          <div className="p-2 border-b border-[#f0f2f7]">
            <div className="relative">
              <Search className="w-3 h-3 text-[#94a3b8] absolute left-2 top-1/2 -translate-y-1/2" />
              <input
                ref={bindingSearchRef}
                value={bindingQuery}
                onChange={(e) => setBindingQuery(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && activeItems[0]) {
                    insertToken(activeItems[0].expr, activeItems[0].source)
                    setBindingOpen(false)
                  }
                }}
                placeholder="搜索数据池 / 变量 / 凭据，回车插入首条"
                className="w-full h-7 pl-7 pr-2 rounded-lg bg-[#f5f6f8] border border-transparent focus:border-[#2563eb]/40 focus:bg-white text-[11px] placeholder:text-[#a1a1aa] focus:outline-none transition"
              />
            </div>
          </div>

          <div className="flex items-center gap-0.5 px-1.5 pt-1.5">
            {groups.map((g) => (
              <button
                key={g.key}
                type="button"
                onClick={() => setBindingTab(g.key)}
                className={cn(
                  'flex-1 min-w-0 px-1.5 py-1 rounded-md text-[10.5px] font-medium transition truncate',
                  bindingTab === g.key ? 'bg-[#eff6ff] text-[#1d4ed8]' : 'text-[#64748b] hover:bg-[#f5f6f8]'
                )}
                title={g.label}
              >
                {g.label}
                <span className="ml-1 text-[9px] font-mono opacity-60 tabular-nums">{g.items.length}</span>
              </button>
            ))}
          </div>

          <div className="max-h-[236px] overflow-y-auto p-1.5 space-y-0.5">
            {activeItems.length === 0 ? (
              <div className="px-2 py-7 text-center text-[10.5px] text-[#a1a1aa] leading-relaxed">
                {q ? '没有匹配项' : activeGroup.empty}
                {!q && bindingTab === 'pool' && (
                  <button
                    type="button"
                    onClick={() => {
                      setBindingOpen(false)
                      setPoolCreating(true)
                      setPoolDialogOpen(true)
                    }}
                    className="block mx-auto mt-1.5 text-[10.5px] text-[#2563eb] hover:underline"
                  >
                    新建数据池
                  </button>
                )}
              </div>
            ) : (
              activeItems.map((c) => (
                <button
                  key={c.label + c.expr}
                  type="button"
                  onClick={() => {
                    insertToken(c.expr, c.source)
                    setBindingOpen(false)
                  }}
                  className="group w-full flex items-center gap-2 px-2 py-1.5 rounded-lg text-left hover:bg-[#f4f6fa] transition-colors"
                >
                  <span className={cn('w-1.5 h-1.5 rounded-full shrink-0', BINDING_DOTS[bindingTab])} />
                  <span className="flex-1 min-w-0 truncate text-[11.5px] text-[#334155]">{c.label}</span>
                  <span className="shrink-0 max-w-[46%] truncate font-mono text-[9.5px] text-[#a1a1aa] group-hover:text-[#2563eb]">
                    {c.source ? '＋取数并引用' : c.expr}
                  </span>
                </button>
              ))
            )}
          </div>

          <div className="flex items-center justify-between px-2.5 py-1.5 border-t border-[#f0f2f7] text-[9.5px] text-[#a1a1aa]">
            {bindingTab === 'pool' ? (
              <button
                type="button"
                onClick={() => {
                  setBindingOpen(false)
                  setPoolCreating((ctxData.pools || []).length === 0)
                  if (!poolDialogId) setPoolDialogId(ctxData.pools?.[0]?.id || '')
                  setPoolDialogOpen(true)
                }}
                className="text-[10px] text-[#2563eb] hover:underline"
              >
                ＋ 新建 / 管理数据池
              </button>
            ) : (
              <span>插入到光标处</span>
            )}
            <span>Esc 关闭</span>
          </div>
        </div>
      )}

      {/* Data-pool dialog: create a real pool, or add data to an existing one */}
      {poolDialogOpen && (
        <div className="fixed inset-0 z-[80] flex items-center justify-center p-4" onClick={() => setPoolDialogOpen(false)}>
          <div className="absolute inset-0 bg-slate-900/25 backdrop-blur-[2px]" />
          <div
            className="relative w-[460px] max-w-full rounded-2xl border border-[#e5e7ef] bg-white shadow-2xl p-4 space-y-3"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center gap-2">
              <div className="w-7 h-7 rounded-lg bg-[#eff6ff] flex items-center justify-center">
                <Database className="w-3.5 h-3.5 text-[#1d4ed8]" />
              </div>
              <div className="min-w-0">
                <div className="text-[12.5px] font-semibold text-[#18181b]">{poolCreating ? '新建数据池' : '数据池内容'}</div>
                <div className="text-[10px] text-[#94a3b8]">
                  {poolCreating ? '创建后可立即写入数据并被流程引用' : '追加/重置数据，与数据池页面完全一致'}
                </div>
              </div>
              <button
                type="button"
                onClick={() => setPoolDialogOpen(false)}
                className="ml-auto p-1 rounded-md text-[#94a3b8] hover:bg-[#f4f5f8] hover:text-[#18181b] transition"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>

            {poolCreating ? (
              <>
                <div className="space-y-1">
                  <label className="af-label">数据池名称</label>
                  <input
                    autoFocus
                    value={poolNewName}
                    onChange={(e) => setPoolNewName(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && poolNewName.trim() && !poolBusy) handleCreatePool()
                    }}
                    placeholder="例如 待处理订单队列"
                    className="af-input text-[12px]"
                  />
                </div>
                <div className="space-y-1">
                  <label className="af-label">消费模式</label>
                  <SimpleSelect
                    className="text-[11.5px] h-8"
                    value={poolNewMode}
                    onValueChange={(v) => setPoolNewMode(v as typeof poolNewMode)}
                    options={[
                      { value: 'consume_once', label: '用完即消（每条只取一次）' },
                      { value: 'cycle', label: '循环复用（取完回到第一条）' },
                      { value: 'random', label: '随机取一条' },
                    ]}
                  />
                </div>
              </>
            ) : (
              <div className="flex items-center gap-1.5">
                <SimpleSelect
                  className="text-[11.5px] h-8 flex-1"
                  value={poolDialogId || ctxData.pools?.[0]?.id || ''}
                  onValueChange={(v) => setPoolDialogId(v)}
                  options={(ctxData.pools || []).map((pl: any) => ({
                    value: pl.id,
                    label: `${pl.name}（可用 ${pl.available_count ?? 0}）`,
                  }))}
                  placeholder="暂无数据池"
                />
                <button
                  type="button"
                  onClick={handlePoolReset}
                  disabled={!poolDialogId || !!poolBusy || poolLocked}
                  className="inline-flex items-center gap-1 px-2 h-8 rounded-lg border border-[#e4e6ed] bg-white text-[11px] text-[#64748b] hover:text-[#b45309] hover:border-[#fde68a] transition disabled:opacity-40"
                  title={poolLocked ? '数据池有处理中或待核对记录，暂时无法重置' : '把所有条目恢复为可用'}
                >
                  {poolBusy === 'reset' ? <Loader2 className="w-3 h-3 animate-spin" /> : <RotateCcw className="w-3 h-3" />}
                  重置
                </button>
              </div>
            )}

            <div className="space-y-1">
              <label className="af-label">{poolCreating ? '初始数据（可选）' : '追加数据'}</label>
              <textarea
                rows={6}
                value={poolDraftText}
                onChange={(e) => setPoolDraftText(e.target.value)}
                placeholder={'每行一条；JSON 行会自动解析成字段，例如\n{"订单号":"A001","金额":"99.00"}\n{"订单号":"A002","金额":"128.00"}'}
                className="af-input font-mono text-[11.5px] resize-y"
              />
              <p className="text-[10px] text-[#94a3b8] leading-tight">
                JSON 行里的字段会成为绑定标签，例如 <code className="font-mono">{'{{pool_item.订单号}}'}</code>
              </p>
            </div>

            <div className="flex items-center justify-between gap-2">
              <button
                type="button"
                onClick={() => setPoolCreating((v) => !v)}
                className="text-[10.5px] text-[#2563eb] hover:underline disabled:opacity-40"
                disabled={!!poolBusy}
              >
                {poolCreating ? '← 选择已有数据池' : '＋ 新建数据池'}
              </button>
              <div className="flex items-center gap-1.5">
                <Button variant="secondary" size="xs" onClick={() => setPoolDialogOpen(false)}>
                  关闭
                </Button>
                {poolCreating ? (
                  <Button
                    variant="brand"
                    size="xs"
                    onClick={handleCreatePool}
                    disabled={!poolNewName.trim() || !!poolBusy}
                  >
                    {poolBusy === 'create' ? <Loader2 className="w-3 h-3 animate-spin" /> : <Plus className="w-3 h-3" />}
                    创建数据池
                  </Button>
                ) : (
                  <Button
                    variant="tonalBlue"
                    size="xs"
                    onClick={handlePoolAppend}
                    disabled={!poolDialogId || !poolDraftText.trim() || !!poolBusy}
                  >
                    {poolBusy === 'push' ? <Loader2 className="w-3 h-3 animate-spin" /> : <Plus className="w-3 h-3" />}
                    追加数据
                  </Button>
                )}
              </div>
            </div>
          </div>
        </div>
      )}
      <div>
        <label className="af-label">{desktop ? '输入文本' : '填写内容'}</label>
        <textarea rows={desktop ? 4 : 3} ref={input} className="af-input font-mono text-xs"
          value={p.text ?? ''} onChange={e => updateParam('text', e.target.value)} />
      </div>
    </>
  )
}
