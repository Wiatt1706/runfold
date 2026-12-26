import { t as tr } from '../../../locale'
import { useState } from 'react'
import { Crosshair, Crop, Globe, Play, RefreshCw, Loader2, X, Plus } from 'lucide-react'
import { api } from '../../../api/client'
import { Switch } from '../../ui/switch'
import { SimpleSelect } from '../../ui/select'
import type { StepFields } from './useStepFields'

/** Filterable fields per loop_list source mode — mirrors backend `list_filter.FIELDS_BY_MODE` */
const LIST_FILTER_FIELDS: Record<string, { value: string; label: string }[]> = {
  web_cards: [
    { value: 'text', label: '卡片文本' },
    { value: 'href', label: '链接 href' },
    { value: 'id', label: '元素标识 (id/data-id)' },
    { value: 'index', label: '序号 (从 1 开始)' },
    { value: 'attr:data-status', label: '自定义属性 attr:data-status' },
  ],
  uia_items: [
    { value: 'text', label: '控件文本' },
    { value: 'name', label: '控件名称 Name' },
    { value: 'automation_id', label: 'AutomationId' },
    { value: 'control_type', label: '控件类型' },
    { value: 'class_name', label: '类名 ClassName' },
    { value: 'index', label: '序号 (从 1 开始)' },
  ],
  ocr_items: [
    { value: 'text', label: '命中文字' },
    { value: 'card_text', label: '卡片摘要文字' },
    { value: 'index', label: '序号 (从 1 开始)' },
  ],
  image_items: [
    { value: 'card_text', label: '卡片摘要文字' },
    { value: 'index', label: '序号 (从 1 开始)' },
  ],
  grid_step: [
    { value: 'card_text', label: '卡片摘要文字' },
    { value: 'index', label: '序号 (从 1 开始)' },
  ],
}

const LIST_FILTER_OPS = [
  { value: 'contains', label: '包含' },
  { value: 'not_contains', label: '不包含' },
  { value: 'equals', label: '等于' },
  { value: 'not_equals', label: '不等于' },
  { value: 'starts_with', label: '开头是' },
  { value: 'ends_with', label: '结尾是' },
  { value: 'contains_any', label: '包含任一词 (逗号分隔)' },
  { value: 'contains_all', label: '同时包含全部词 (逗号分隔)' },
  { value: 'not_contains_any', label: '均不包含 (逗号分隔)' },
  { value: 'regex', label: '匹配正则' },
  { value: 'not_empty', label: '非空' },
  { value: 'is_empty', label: '为空' },
  { value: 'gt', label: '数值 >' },
  { value: 'gte', label: '数值 ≥' },
  { value: 'lt', label: '数值 <' },
  { value: 'lte', label: '数值 ≤' },
]
const LIST_FILTER_NO_VALUE_OPS = ['not_empty', 'is_empty']

export function ListFields({
  p, form, updateParam, updateParams, workflow, onNotify, loadAuxData, busyTool, setBusyTool,
  handlePickPoint, handleCropTemplate, windows, templates, readinessFields,
}: StepFields) {
  // loop_list: target tabs / pick result / preview result
  const [listTabs, setListTabs] = useState<Array<{ index: number; title: string; url: string; active: boolean }>>([])
  const [listTabsDetail, setListTabsDetail] = useState('')
  const [listPick, setListPick] = useState<any>(null)
  const [listPreview, setListPreview] = useState<any>(null)

  const listCdpUrl = () => p.cdp_url || workflow.settings.cdp_url || 'http://127.0.0.1:9222'

  const handleRefreshTabs = async () => {
    setBusyTool('tabs')
    try {
      const res = await api.listBrowserTabs(listCdpUrl())
      setListTabs(res.tabs || [])
      setListTabsDetail(res.ok ? '' : res.detail || '无法连接浏览器调试端口')
      if (!res.ok) onNotify(res.detail || '无法连接浏览器调试端口', 'warn')
    } catch (e: any) {
      if (e?.status === 404) {
        setListTabsDetail('后端尚未加载「标签页列表」接口（404），请重启后端服务后重试')
        onNotify('后端尚未加载新接口，请重启后端服务后重试', 'error')
      } else {
        setListTabsDetail(e.message)
        onNotify(`读取标签页失败：${e.message}`, 'error')
      }
    } finally {
      setBusyTool('')
    }
  }

  const handlePickListWeb = async () => {
    setBusyTool('picklistweb')
    onNotify(
      '已切换到目标窗口：把鼠标移到要循环的元素上，绿色高亮 = 将被循环并点击的全部元素；↑/↓ 调整层级，左键确认，Esc 取消',
      'info'
    )
    try {
      const res = await api.pickListWeb({
        cdp_url: listCdpUrl(),
        tab_index: p.tab_index ?? null,
        tab_match: p.tab_match || '',
        mode: 'items',
      })
      if (res.cancelled) {
        onNotify('已取消列表拾取', 'info')
        return
      }
      setListPick({
        mode: 'web_cards',
        count: res.count || 0,
        samples: res.sample_texts || [],
        selector: res.selector || '',
        empty: res.empty_count || 0,
        innerSelector: res.inner_selector || '',
        innerCount: res.inner_count || 0,
      })
      setListPreview(null)
      updateParams({
        source_mode: 'web_cards',
        selector: res.selector || '',
        click_inner: res.inner_selector || '',
        tab_index: p.tab_index ?? null,
      })
      if ((res.empty_count || 0) > 0) {
        onNotify(
          `已识别 ${res.count || 0} 项，但其中 ${res.empty_count} 项没有任何文字（可能是纯图标元素）；如需按文字过滤请按 ↑/↓ 换一层`,
          'warn'
        )
      } else {
        onNotify(`已识别 ${res.count || 0} 个列表项：${res.selector || ''}`, 'success')
      }
    } catch (e: any) {
      if (e?.status === 404) {
        onNotify('后端尚未加载「网页列表拾取」接口（404），请重启后端服务后重试', 'error')
      } else {
        onNotify(`网页列表拾取失败：${e.message}`, 'error')
      }
    } finally {
      setBusyTool('')
    }
  }

  /** 在已保存的循环项内部再选一个「点击目标」：鼠标指哪就点哪，不用用户手写选择器 */
  const handlePickInnerTarget = async () => {
    const selector = String(p.selector || '').trim()
    if (!selector) {
      onNotify('请先完成「选择元素」，再选择项内点击目标', 'warn')
      return
    }
    setBusyTool('pickinner')
    onNotify('已切换到目标窗口：把鼠标移到任意一个循环项里要点击的元素上，绿色 = 每一项里将被点击的元素；左键确认，Esc 取消', 'info')
    try {
      const res = await api.pickListWeb({
        cdp_url: listCdpUrl(),
        tab_index: p.tab_index ?? null,
        tab_match: p.tab_match || '',
        mode: 'inner',
        selector,
      })
      if (res.cancelled) {
        onNotify('已取消点击目标选择', 'info')
        return
      }
      const inner = res.inner_selector || ''
      const hit = res.inner_count || 0
      const total = res.count || 0
      setListPick((prev: any) => ({
        ...(prev || { mode: 'web_cards', count: total, samples: [], selector, empty: 0 }),
        innerSelector: inner,
        innerCount: hit,
      }))
      updateParam('click_inner', inner)
      if (hit < total) {
        onNotify(`点击目标只在 ${hit}/${total} 项里存在，其余 ${total - hit} 项会退回点击整项`, 'warn')
      } else {
        onNotify(inner ? `已设置项内点击目标（${hit}/${total} 项命中）` : '已设置为点击循环项本身', 'success')
      }
    } catch (e: any) {
      onNotify(`选择点击目标失败：${e.message}`, 'error')
    } finally {
      setBusyTool('')
    }
  }

  const handlePickListDesktop = async () => {
    setBusyTool('picklistdesk')
    onNotify(
      '已置顶目标窗口：把鼠标移到任意一行上，绿色高亮 = 将被循环的全部元素；↑/↓ 调整层级，左键确认，右键 / Esc 取消',
      'info'
    )
    try {
      const res = await api.pickListDesktop({
        window_title: p.window_title || '',
        hwnd: Number(p.window_hwnd || 0),
        auto_hide_studio: true,
      })
      if (res.cancelled) {
        onNotify(res.error || '已取消列表拾取', res.error ? 'error' : 'info')
        return
      }
      const item = res.item_rect || {}
      setListPick({
        mode: 'uia_items',
        count: res.count || 0,
        samples: (res.samples || []).map((s) => s.text || s.name || ''),
        selector: `${res.control_type || ''}${res.class_name ? ` · ${res.class_name}` : ''}`,
      })
      setListPreview(null)
      updateParams({
        source_mode: 'uia_items',
        uia_control_type: res.control_type || 'ListItemControl',
        uia_class_name: res.class_name || '',
        uia_automation_id: res.automation_id || '',
        uia_container: res.container || null,
        uia_size: item.width && item.height ? { width: Number(item.width), height: Number(item.height) } : null,
        window_hwnd: res.window?.hwnd || Number(p.window_hwnd || 0),
        window_title: res.window?.title || p.window_title || '',
      })
      onNotify(`已识别 ${res.count || 0} 个同类列表项（${res.control_type || '控件'}）`, 'success')
    } catch (e: any) {
      if (e?.status === 404) {
        onNotify('后端尚未加载「桌面列表拾取」接口（404），请重启后端服务后重试', 'error')
      } else {
        onNotify(`桌面列表拾取失败：${e.message}`, 'error')
      }
    } finally {
      setBusyTool('')
    }
  }

  const handlePreviewList = async (highlight = false) => {
    setBusyTool(highlight ? 'listhl' : 'listprev')
    try {
      const res = await api.previewListItems({
        source_mode: p.source_mode || 'web_cards',
        selector: p.selector || '',
        cdp_url: listCdpUrl(),
        tab_index: p.tab_index ?? null,
        tab_match: p.tab_match || '',
        query: p.query || '',
        exact: !!p.exact,
        template: p.template || '',
        confidence: p.confidence ?? 0.82,
        region: p.region || null,
        window_title: p.window_title || '',
        window_hwnd: Number(p.window_hwnd || 0),
        uia_control_type: p.uia_control_type || 'ListItemControl,DataItemControl,TreeItemControl',
        uia_control_name: p.uia_control_name || '',
        uia_class_name: p.uia_class_name || '',
        uia_automation_id: p.uia_automation_id || '',
        uia_container: p.uia_container || null,
        uia_size: p.uia_size || null,
        start_x: p.start_x ?? 0,
        start_y: p.start_y ?? 0,
        step_x: p.step_x ?? 0,
        step_y: p.step_y ?? 90,
        count: p.count ?? 6,
        filter: p.filter || null,
        highlight,
        highlight_ms: 6000,
      })
      setListPreview(res)
      if (res.ok) {
        const pass = res.pass_count ?? res.count
        const filtered = res.filtered_count ?? 0
        onNotify(
          `扫描到 ${res.count} 项：进入循环 ${pass} 项${filtered ? `，条件过滤掉 ${filtered} 项` : ''}${
            highlight ? '（已在目标窗口高亮）' : ''
          }`,
          pass > 0 ? 'success' : 'warn'
        )
      } else {
        onNotify(res.detail || '未命中任何列表项', 'warn')
      }
    } catch (e: any) {
      onNotify(`预览失败: ${e.message}`, 'error')
    } finally {
      setBusyTool('')
    }
  }

  // ── loop_list filter builder ─────────────────────────────────────────────────────────
  const listFilter = (p.filter && typeof p.filter === 'object' ? p.filter : {}) as {
    enabled?: boolean
    logic?: string
    conditions?: Array<{ field?: string; op?: string; value?: string }>
  }
  const listFilterConditions = Array.isArray(listFilter.conditions) ? listFilter.conditions : []
  const listFieldOptions = LIST_FILTER_FIELDS[p.source_mode || 'web_cards'] || LIST_FILTER_FIELDS.web_cards
  const setListFilter = (patch: { enabled?: boolean; logic?: string; conditions?: Array<any> }) =>
    updateParam('filter', {
      enabled: !!listFilter.enabled,
      logic: listFilter.logic === 'any' ? 'any' : 'all',
      conditions: listFilterConditions,
      ...patch,
    })
  const updateListCondition = (idx: number, patch: { field?: string; op?: string; value?: string }) =>
    setListFilter({ conditions: listFilterConditions.map((c, i) => (i === idx ? { ...c, ...patch } : c)) })
  const addListCondition = () =>
    setListFilter({
      enabled: true,
      conditions: [...listFilterConditions, { field: listFieldOptions[0]?.value || 'text', op: 'contains', value: '' }],
    })
  const removeListCondition = (idx: number) => {
    const next = listFilterConditions.filter((_, i) => i !== idx)
    setListFilter({ conditions: next, enabled: next.length > 0 ? !!listFilter.enabled : false })
  }

  return (
    <div className="space-y-3.5">
      <details className="af-fold">
        <summary>当前项 · {'{{' + (p.item_var || 'card_text') + '}}'}</summary>
        <div className="mt-1.5 pt-1.5 border-t border-[#bbf7d0]">
          <strong>循环嵌套</strong>：每一层有独立变量作用域，内层结束会自动还原外层的当前项；内层读取外层用{' '}
          <code className="px-1 py-0.5 rounded bg-white border border-[#bbf7d0] font-mono text-[10.5px]">{`{{outer.${p.item_var || 'card_text'}}}`}</code>
          （上一层）或 <code className="px-1 py-0.5 rounded bg-white border border-[#bbf7d0] font-mono text-[10.5px]">{`{{loops.0.${p.item_var || 'card_text'}}}`}</code>
          （0 = 最外层）。
        </div>
      </details>

      {/* ① 列表来源 */}
      <div>
        <label className="af-label">① 列表来源</label>
        <SimpleSelect
          className="text-xs"
          value={p.source_mode || 'web_cards'}
          onValueChange={(v) => {
            updateParam('source_mode', v)
            setListPick(null)
            setListPreview(null)
          }}
          options={[
            { value: 'web_cards', label: '网页同类元素 (DOM 精确识别 · 推荐)' },
            { value: 'uia_items', label: '桌面控件列表 (原生 UIA · 微信/钉钉/ERP 等)' },
            { value: 'ocr_items', label: '屏幕找字按钮 (零 CDP · 网页/桌面/远控通用)' },
            { value: 'image_items', label: '屏幕找图图标 (零 CDP · 网页/桌面/远控通用)' },
            { value: 'grid_step', label: '两点等距步进坐标 (无按钮卡片兜底)' },
          ]}
        />
      </div>

      {/* ② 目标窗口（默认折叠，仅显示当前目标摘要） */}
      <details className="af-fold space-y-2">
        <summary>
          目标{(p.source_mode || 'web_cards') === 'web_cards' ? '标签页' : '窗口'} ·{' '}
          {(p.source_mode || 'web_cards') === 'web_cards'
            ? (p.tab_match || (p.tab_index != null ? `标签 #${Number(p.tab_index) + 1}` : '自动当前页'))
            : (p.window_title || '当前屏幕')}
        </summary>
        {(p.source_mode || 'web_cards') === 'web_cards' ? (
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-medium text-[#52525b]">指定浏览器标签页</span>
              <button
                type="button"
                onClick={handleRefreshTabs}
                disabled={!!busyTool}
                className="text-[10.5px] text-[#2563eb] hover:underline flex items-center gap-1"
              >
                {busyTool === 'tabs' ? <Loader2 className="w-3 h-3 animate-spin" /> : <RefreshCw className="w-3 h-3" />}
                刷新标签页
              </button>
            </div>
            <SimpleSelect
              className="text-xs"
              value={p.tab_index === null || p.tab_index === undefined ? '' : String(p.tab_index)}
              onValueChange={(v) => updateParam('tab_index', v === '' ? null : Number(v))}
              options={[
                { value: '', label: '自动（运行时取当前活动标签页）' },
                ...listTabs.map((t) => ({
                  value: String(t.index),
                  label: `#${t.index + 1} ${t.title || '(无标题)'} · ${(t.url || '').slice(0, 40)}`,
                })),
              ]}
            />
            {listTabsDetail && (
              <div className="text-[10.5px] text-[#dc2626] leading-snug">
                {listTabsDetail}
              </div>
            )}
            {form.text('tab_match', '标题或网址关键词', '', { className: "af-input text-xs", placeholder: "例如：BOSS直聘 或 zhipin.com" })}
            <button
              type="button"
              onClick={async () => {
                setBusyTool('launchcdp')
                try {
                  await api.launchCDP({})
                  onNotify('已启动调试浏览器，请打开目标网页后重新读取标签页', 'success')
                } catch (e: any) {
                  onNotify(`启动失败：${e.message}`, 'error')
                } finally {
                  setBusyTool('')
                }
              }}
              disabled={!!busyTool}
              className="af-btn-secondary w-full py-1.5 text-xs"
            >
              <Globe className="w-3.5 h-3.5 text-[#2563eb]" /> 启动调试浏览器
            </button>
          </div>
        ) : (
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-medium text-[#52525b]">指定桌面窗口</span>
              <button
                type="button"
                onClick={loadAuxData}
                className="text-[10.5px] text-[#2563eb] hover:underline flex items-center gap-1"
              >
                <RefreshCw className="w-3 h-3" /> 刷新窗口
              </button>
            </div>
            <SimpleSelect
              className="text-xs"
              value={p.window_title ?? ''}
              onValueChange={(v) => {
                const w = windows.find((x) => x.title === v)
                updateParams({ window_title: v, window_hwnd: w ? w.hwnd : 0 })
              }}
              options={[
                { value: '', label: '不指定（当前屏幕 / 任意窗口）' },
                ...windows.map((w) => ({ value: w.title, label: `${w.title}${w.process ? ` · ${w.process}` : ''}` })),
              ]}
            />
            {form.text('window_title', '或填写窗口标题关键字', '', { className: "af-input text-xs", placeholder: "例如：微信 / 钉钉 / 用友 U8" })}
          </div>
        )}
      </details>

      {(p.source_mode || 'web_cards') === 'web_cards' && (
        <div className="space-y-2.5 p-3 rounded-xl bg-[#fafafa] border border-[#eceef2]">
          <div className="text-[11px] font-semibold text-[#52525b]">③ 匹配列表项</div>
          <button
            type="button"
            onClick={handlePickListWeb}
            disabled={!!busyTool}
            className="af-btn-primary w-full py-2 text-xs"
          >
            {busyTool === 'picklistweb' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Crosshair className="w-3.5 h-3.5" />}
            选择同类元素
          </button>
          <div className="text-[10.5px] text-[#71717a] leading-snug">
            绿框标记同类元素，↑ ↓ 调整范围，点击确认。
          </div>
          {listPick?.mode === 'web_cards' && (
            <div className="p-2 rounded-lg bg-[#f0fdf4] border border-[#bbf7d0] text-[11px] text-[#166534] space-y-1">
              <div className="font-medium">已识别 {listPick.count} 个列表项</div>
              {listPick.samples?.length > 0 && (
                <div className="text-[10.5px] text-[#15803d] leading-snug">
                  示例：{listPick.samples.slice(0, 3).filter(Boolean).join(' / ') || '(无文本)'}
                </div>
              )}
              {listPick.empty > 0 && (
                <div className="text-[10.5px] text-amber-700 bg-amber-50 border border-amber-200 rounded px-1.5 py-1 leading-snug">
                  ⚠ 其中 {listPick.empty} 项没有任何文字（多为纯图标元素）。若这不是你要循环的对象，请重新「选择元素」并按 ↑/↓ 换一层。
                </div>
              )}
            </div>
          )}
          <details className="af-fold space-y-2">
            <summary>选择器、项内点击与返回方式（高级）</summary>
            {form.text('selector', '列表项选择器', '', { placeholder: "点上方「选择元素」自动生成，例如 .job-card-item" })}
            <div className="p-2 rounded-lg bg-white border border-[#e4e6ed] space-y-1.5">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] font-semibold text-[#52525b]">每轮点击哪里</span>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={handlePickInnerTarget}
                    disabled={!!busyTool}
                    className="af-btn-secondary py-1 px-2 text-[10.5px]"
                  >
                    {busyTool === 'pickinner' ? <Loader2 className="w-3 h-3 animate-spin" /> : <Crosshair className="w-3 h-3" />}
                    选择项内目标
                  </button>
                  {p.click_inner && (
                    <button
                      type="button"
                      onClick={() => updateParam('click_inner', '')}
                      className="text-[10.5px] text-[#71717a] hover:text-[#dc2626] flex items-center gap-0.5"
                    >
                      <X className="w-3 h-3" /> 恢复整项
                    </button>
                  )}
                </div>
              </div>
              <div className="text-[10.5px] text-[#52525b] leading-snug">
                {p.click_inner ? `点击项内 ${p.click_inner}` : '默认点击高亮的循环项本身'}
              </div>
            </div>
            {form.select('return_mode', '返回列表方式', 'none', [
              { value: 'auto', label: '智能恢复列表（自动关新开标签页 + 弹窗/详情自动后退 · 推荐）' },
              { value: 'none', label: '使用循环体内录好的返回步骤（默认）' },
              { value: 'close_new_tab', label: '自动关闭本轮新开的标签页并返回列表页' },
              { value: 'browser_back', label: '自动执行浏览器后退返回列表页' },
            ])}
          </details>
        </div>
      )}

      {p.source_mode === 'uia_items' && (
        <div className="space-y-2.5 p-3 rounded-xl bg-[#fafafa] border border-[#eceef2]">
          <div className="text-[11px] font-semibold text-[#52525b]">③ 匹配列表项</div>
          <button
            type="button"
            onClick={handlePickListDesktop}
            disabled={!!busyTool}
            className="af-btn-primary w-full py-2 text-xs"
          >
            {busyTool === 'picklistdesk' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Crosshair className="w-3.5 h-3.5" />}
            选择元素（鼠标悬停即高亮全部同类控件）
          </button>
          <div className="text-[10.5px] text-[#71717a] leading-snug">
            绿框标记同类元素，↑ ↓ 调整范围，点击确认。
          </div>
          {listPick?.mode === 'uia_items' && (
            <div className="p-2 rounded-lg bg-[#f0fdf4] border border-[#bbf7d0] text-[11px] text-[#166534] space-y-1">
              <div className="font-medium">已识别 {listPick.count} 个同类列表项</div>
              <div className="text-[10.5px] text-[#15803d]">匹配特征：{listPick.selector || '控件类型'}</div>
              {listPick.samples?.length > 0 && (
                <div className="text-[10.5px] text-[#15803d] leading-snug">
                  示例：{listPick.samples.slice(0, 3).filter(Boolean).join(' / ') || '(无文本)'}
                </div>
              )}
            </div>
          )}
          <details className="af-fold space-y-2">
            <summary>控件匹配属性（高级）</summary>
            <div className="grid grid-cols-2 gap-2">
              {form.text('uia_control_type', '控件类型 (可多选)', '', { placeholder: "ListItemControl,DataItemControl" })}
              {form.text('uia_class_name', '类名 ClassName', '', { placeholder: "拾取后自动填写" })}
            </div>
            {form.text('uia_control_name', '名称正则（选填）', '', { placeholder: "留空 = 不过滤名称" })}
          </details>
        </div>
      )}

      {p.source_mode === 'ocr_items' && (
        <div className="space-y-2.5 p-3 rounded-xl bg-[#fafafa] border border-[#eceef2]">
          <div className="flex items-end gap-2">
            <div className="flex-1">
              <label className="af-label">每张卡片上的入口按钮文字</label>
              {form.text('query', null, '', { className: "af-input text-xs", placeholder: "例如：立即沟通、打招呼、查看详情" })}
            </div>
            <button
              type="button"
              onClick={() => handlePreviewList(false)}
              disabled={!!busyTool}
              className="af-btn-secondary h-9 px-3 text-xs shrink-0"
            >
              {busyTool === 'listprev' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : '扫描'}
            </button>
          </div>
          <label className="flex items-center gap-2 text-xs text-[#3f3f46]">
            {form.checkbox('exact')}
            精确匹配按钮文字
          </label>
        </div>
      )}

      {p.source_mode === 'image_items' && (
        <div className="space-y-2.5 p-3 rounded-xl bg-[#fafafa] border border-[#eceef2]">
          <div className="grid grid-cols-2 gap-2">
            <button type="button" onClick={() => handleCropTemplate(true)} disabled={!!busyTool} className="af-btn-primary py-1.5 text-xs">
              <Crop className="w-3.5 h-3.5" /> 框选卡片图标
            </button>
            <button type="button" onClick={() => handlePreviewList(false)} disabled={!!busyTool} className="af-btn-secondary py-1.5 text-xs">
              测试命中数
            </button>
          </div>
          {form.select('template', '卡片特征模板', '', [
            { value: '', label: '-- 请框选或选择模板 --' },
            ...templates.map((t) => ({ value: t.filename, label: `${t.name} (${t.width}×${t.height})` })),
          ])}
          {form.number('confidence', '匹配相似度', 0.82, { step: "0.02", min: 0.5, max: 0.98 })}
        </div>
      )}

      {p.source_mode === 'grid_step' && (
        <div className="space-y-2.5 p-3 rounded-xl bg-[#fafafa] border border-[#eceef2]">
          <div className="grid grid-cols-2 gap-2">
            <button type="button" onClick={() => handlePickPoint('grid_p1')} disabled={!!busyTool} className="af-btn-secondary py-1.5 text-xs">
              <Crosshair className="w-3.5 h-3.5 text-[#2563eb]" /> 取第 1 张卡
            </button>
            <button type="button" onClick={() => handlePickPoint('grid_p2')} disabled={!!busyTool} className="af-btn-secondary py-1.5 text-xs">
              <Crosshair className="w-3.5 h-3.5 text-[#16a34a]" /> 取第 2 张卡
            </button>
          </div>
          <div className="grid grid-cols-2 gap-2">
            {form.number('start_x', '首卡 X', 0)}
            {form.number('start_y', '首卡 Y', 0)}
            {form.number('step_x', '步进 ΔX', 0)}
            {form.number('step_y', '步进 ΔY', 90)}
          </div>
          {form.number('count', '每屏卡片数量（滚屏前）', 6, { min: 1, max: 30 })}
        </div>
      )}

      {/* ④ 过滤条件 */}
      <div className="space-y-2 p-3 rounded-xl bg-[#fafafa] border border-[#eceef2]">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[11px] font-semibold text-[#52525b]">④ 筛选项目</span>
          <Switch
            checked={!!listFilter.enabled && listFilterConditions.length > 0}
            onCheckedChange={(v) => {
              if (v && listFilterConditions.length === 0) addListCondition()
              else setListFilter({ enabled: v })
            }}
          />
        </div>
        {listFilter.enabled && listFilterConditions.length > 0 ? (
          <>
            <SimpleSelect
              className="text-xs"
              value={listFilter.logic === 'any' ? 'any' : 'all'}
              onValueChange={(v) => setListFilter({ logic: v })}
              options={[
                { value: 'all', label: '全部条件都要满足（且）' },
                { value: 'any', label: '满足任一条件即可（或）' },
              ]}
            />
            <div className="space-y-1.5">
              {listFilterConditions.map((c, idx) => (
                <div key={idx} className="space-y-1">
                  <div className="flex items-start gap-1.5">
                    <div className="w-[40%]">
                      <SimpleSelect
                        className="text-xs"
                        value={c.field || 'text'}
                        onValueChange={(v) => updateListCondition(idx, { field: v })}
                        options={listFieldOptions}
                      />
                    </div>
                    <div className="w-[34%]">
                      <SimpleSelect
                        className="text-xs"
                        value={c.op || 'contains'}
                        onValueChange={(v) => updateListCondition(idx, { op: v })}
                        options={LIST_FILTER_OPS}
                      />
                    </div>
                    <button
                      type="button"
                      onClick={() => removeListCondition(idx)}
                      className="text-[#a1a1aa] hover:text-[#dc2626] px-1 pt-1.5"
                      title="删除条件"
                    >
                      <X className="w-3.5 h-3.5" />
                    </button>
                  </div>
                  {LIST_FILTER_NO_VALUE_OPS.includes(c.op || '') ? null : (
                    <input
                      className="af-input text-xs"
                      value={c.value ?? ''}
                      onChange={(e) => updateListCondition(idx, { value: e.target.value })}
                      placeholder="对比值，可写 {{变量}}；多词用逗号分隔"
                    />
                  )}
                  {String(c.field || '').startsWith('attr:') && (
                    <input
                      className="af-input font-mono text-xs"
                      value={String(c.field || '').slice(5)}
                      onChange={(e) => updateListCondition(idx, { field: `attr:${e.target.value}` })}
                      placeholder="属性名，如 data-status"
                    />
                  )}
                </div>
              ))}
            </div>
            <button type="button" onClick={addListCondition} className="af-btn-secondary w-full py-1.5 text-xs">
              <Plus className="w-3.5 h-3.5" /> 添加条件
            </button>
          </>
        ) : (
          <div className="text-[10.5px] text-[#71717a] leading-snug">
            未筛选，将处理全部项目。
          </div>
        )}
      </div>

      {/* ⑤ 预览与高亮 */}
      <div className="space-y-2 p-3 rounded-xl bg-[#fafafa] border border-[#eceef2]">
        <div className="text-[11px] font-semibold text-[#52525b]">⑤ 预览结果</div>
        <div className="grid grid-cols-2 gap-2">
          <button
            type="button"
            onClick={() => handlePreviewList(false)}
            disabled={!!busyTool}
            className="af-btn-secondary py-1.5 text-xs"
          >
            {busyTool === 'listprev' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5 text-[#16a34a]" />}
            扫描命中数
          </button>
          <button
            type="button"
            onClick={() => handlePreviewList(true)}
            disabled={!!busyTool}
            className="af-btn-primary py-1.5 text-xs"
          >
            {busyTool === 'listhl' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Crosshair className="w-3.5 h-3.5" />}
            在目标窗口高亮
          </button>
        </div>
        <div className="text-[10.5px] text-[#71717a] leading-snug">
          高亮预览会直接打开目标窗口并标出：<span className="text-[#16a34a] font-medium">绿色 = 进入循环</span>
          {listFilter.enabled ? '，灰色 = 被条件过滤掉' : ''}。
        </div>
        {listPreview?.ok && (
          <div className="p-2 rounded-lg bg-white border border-[#eceef2] space-y-1">
            <div className="text-[11px] text-[#27272a]">
              共识别 <span className="font-semibold">{listPreview.count}</span> 项 · 进入循环{' '}
              <span className="font-semibold text-[#16a34a]">{listPreview.pass_count ?? listPreview.count}</span> 项
              {(listPreview.filtered_count ?? 0) > 0 && (
                <>
                  {' '}· 被过滤 <span className="font-semibold text-[#71717a]">{listPreview.filtered_count}</span> 项
                </>
              )}
            </div>
            {Array.isArray(listPreview.items) &&
              listPreview.items.filter((it: any) => !(it.text || it.name || it.href)).length > 0 && (
                <div className="text-[10.5px] text-amber-700 bg-amber-50 border border-amber-200 rounded px-1.5 py-1 leading-snug">
                  其中 {listPreview.items.filter((it: any) => !(it.text || it.name || it.href)).length} 项无文本，
                  通常是表头 / 占位行 / 纯图标元素；请确认选择器是否命中了你真正要循环的对象。
                </div>
              )}
            {Array.isArray(listPreview.items) && listPreview.items.length > 0 && (
              <div className="max-h-32 overflow-auto space-y-0.5 pt-1 border-t border-[#f0f1f4]">
                {listPreview.items.slice(0, 12).map((it: any, i: number) => (
                  <div
                    key={i}
                    className={`text-[10.5px] truncate ${it.pass === false ? 'text-[#a1a1aa] line-through' : 'text-[#3f3f46]'}`}
                  >
                    {it.pass === false ? '✕' : '✓'} #{i + 1} {it.text || it.name || it.href || '(无文本)'}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Shared List Region Clamp (for screen modes) */}
      {(p.source_mode || 'web_cards') !== 'web_cards' && (
        <div className="p-2.5 rounded-xl bg-[#fafafa] border border-[#eceef2] space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-medium text-[#52525b]">限定列表区域（避免误点导航栏）</span>
            {p.region && (
              <button type="button" onClick={() => updateParam('region', null)} className="text-[10.5px] text-[#71717a] hover:text-[#dc2626]">
                清除区域
              </button>
            )}
          </div>
          <button type="button" onClick={() => handleCropTemplate(false)} disabled={!!busyTool} className="af-btn-secondary w-full text-xs">
            <Crop className="w-3.5 h-3.5 text-[#d97706]" />
            {p.region ? `重选列表区 (${p.region.left},${p.region.top} · ${p.region.width}×${p.region.height})` : '框选列表区域（推荐）'}
          </button>
        </div>
      )}

      {/* Safety & Anti-Duplicate Switches */}
      <details className="af-fold space-y-2">
        <summary>处理规则 · {p.max_items === 0 ? '最多 500 项' : '最多 ' + (p.max_items ?? 30) + ' 项'}</summary>
        <label className="flex items-center justify-between gap-2 p-2.5 rounded-xl bg-[#fafafa] border border-[#eceef2] text-xs text-[#27272a]">
          <span>先打开当前项</span>
          <Switch checked={p.click_before_children !== false} onCheckedChange={(v) => updateParam('click_before_children', v)} />
        </label>
        <label className="flex items-center justify-between gap-2 p-2.5 rounded-xl bg-[#fafafa] border border-[#eceef2] text-xs text-[#27272a]">
          <span>跳过已处理项</span>
          <Switch checked={p.dedupe !== false} onCheckedChange={(v) => updateParam('dedupe', v)} />
        </label>
        <label className="flex items-center justify-between gap-2 p-2.5 rounded-xl bg-[#fafafa] border border-[#eceef2] text-xs text-[#27272a]">
          <span>自动滚动加载</span>
          <Switch checked={p.auto_scroll !== false} onCheckedChange={(v) => updateParam('auto_scroll', v)} />
        </label>
        <label className="flex items-center justify-between gap-2 p-2.5 rounded-xl bg-[#fafafa] border border-[#eceef2] text-xs text-[#27272a]">
          <span>出错时跳过当前项</span>
          <Switch
            checked={(p.on_item_error || 'continue_item') === 'continue_item'}
            onCheckedChange={(v) => updateParam('on_item_error', v ? 'continue_item' : 'fail')}
          />
        </label>
        {p.click_before_children !== false && (
          <div className="space-y-2 rounded-xl border p-2.5">
            {p.source_mode !== 'web_cards' && (
              <label className="flex items-center justify-between gap-2 text-xs">
                {tr('点开后智能等待', 'Wait until ready after opening')}
                <Switch checked={p.after_click_mode === 'smart'} onCheckedChange={v => updateParam('after_click_mode', v ? 'smart' : 'fixed')}/>
              </label>
            )}
            {p.source_mode !== 'web_cards' && p.after_click_mode === 'smart' ? readinessFields : (
              form.number('after_click_wait_ms', '点开后固定等待 (ms)', 600, { min: 0 })
            )}
          </div>
        )}
        <div className="grid grid-cols-2 gap-2 pt-1">
          {p.source_mode !== 'grid_step' && <div>
            <label className="af-label">等列表出现 (秒)</label>
            <input type="number" min={0} max={30} step={0.5} className="af-input font-mono text-xs" value={p.initial_wait_sec ?? 3.5} onChange={e => updateParam('initial_wait_sec', Number(e.target.value))}/>
          </div>}
          {p.auto_scroll !== false && <div>
            <label className="af-label">{p.source_mode === 'web_cards' ? '滚动后等待 (ms)' : '滚动超时 (ms)'}</label>
            <input type="number" min={200} className="af-input font-mono text-xs" value={p.scroll_wait_ms ?? 900} onChange={e => updateParam('scroll_wait_ms', Number(e.target.value))}/>
          </div>}
          {form.number('max_items', '最多处理 (含失败)', 30, { min: 0, max: 500 })}
          {form.text('item_var', '摘要变量名', 'card_text')}
        </div>
        {(p.source_mode || 'web_cards') === 'web_cards' && (
          <div className="p-2.5 rounded-xl bg-[#fafafa] border border-[#eceef2] space-y-2">
            <div className="text-[11px] font-medium text-[#52525b]">跨日去重台账（可选 · 定时防重复触达）</div>
            <div className="grid grid-cols-2 gap-2">
              {form.text('dedupe_pool', '去重数据池名称', '', { placeholder: '如：已触达线索' })}
              {form.text('dedupe_field', '唯一键字段', 'item_key', { placeholder: 'item_key' })}
            </div>
          </div>
        )}
      </details>
    </div>
  )
}
