import { parameterFields } from './parameterFields'
import { t as tr } from '../../../locale'
import { useEffect, useState } from 'react'
import { Crop, RefreshCw } from 'lucide-react'
import { api } from '../../../api/client'
import type { DataPool, TemplateAsset, WindowInfo } from '../../../types'
import { Switch } from '../../ui/switch'
import { findStepBreadcrumb } from '../stepTree'
import type { InspectorProps } from '../StepInspector'

export function useStepFields({ step, workflow, onChange, onNotify }: InspectorProps) {
  const [windows, setWindows] = useState<WindowInfo[]>([])
  const [templates, setTemplates] = useState<TemplateAsset[]>([])
  const [pools, setPools] = useState<DataPool[]>([])
  const [ctxData, setCtxData] = useState<{ pools: any[]; variables: any[] }>({ pools: [], variables: [] })
  const [busyTool, setBusyTool] = useState<string>('')

  const loadAuxData = async () => {
    try {
      const [wins, tpls, pls, cdata] = await Promise.all([
        api.listWindows(),
        api.listTemplates(),
        api.listPools(),
        fetch('/api/tools/recorder/context-data').then((r) => (r.ok ? r.json() : { pools: [], variables: [] })).catch(() => ({ pools: [], variables: [] })),
      ])
      setWindows(wins)
      setTemplates(tpls)
      setPools(pls)
      setCtxData(cdata)
    } catch {
      // ignore
    }
  }

  useEffect(() => {
    loadAuxData()
  }, [])

  if (!step) return null
  const p = step.params || {}
  const updateParams = (patch: Record<string, any>) => onChange({ ...step, params: { ...p, ...patch } })
  const updateParam = (key: string, value: any) => updateParams({ [key]: value })

  const handlePickPoint = async (mode: 'coord' | 'drag_start' | 'drag_end' | 'uia' | 'approval_target' | 'grid_p1' | 'grid_p2') => {
    setBusyTool(mode)
    onNotify(
      mode === 'grid_p1'
        ? '请左键点击【第 1 张卡片】位置（右键或 ESC 取消）'
        : mode === 'grid_p2'
        ? '请左键点击【第 2 张同类卡片】位置，自动计算卡片间距'
        : '屏幕取点器已开启：左键点击目标位置，右键或 ESC 取消',
      'info'
    )
    try {
      const res = await api.pickPoint()
      if (res.cancelled) {
        onNotify('已取消取点', 'info')
        return
      }
      if (mode === 'drag_start') {
        updateParams({ x1: res.x, y1: res.y })
      } else if (mode === 'drag_end') {
        updateParams({ x2: res.x, y2: res.y })
      } else if (mode === 'grid_p1') {
        updateParams({ start_x: res.x ?? 0, start_y: res.y ?? 0 })
      } else if (mode === 'grid_p2') {
        const sx = Number(p.start_x ?? 0)
        const sy = Number(p.start_y ?? 0)
        const dx = (res.x ?? 0) - sx
        const dy = (res.y ?? 0) - sy
        updateParams({ step_x: dx, step_y: dy })
        onNotify(`已自动算出卡片步进 Δ=(${dx}, ${dy})px`, 'success')
        return
      } else if (mode === 'approval_target') {
        updateParams({ target_x: res.x, target_y: res.y, auto_type_desktop: true })
      } else if (mode === 'uia') {
        const uia = res.uia || {}
        updateParams({
          window_title: res.window?.title || uia.window_title || p.window_title || '',
          control_name: uia.name || '',
          automation_id: uia.automation_id || '',
          control_type: uia.control_type || '',
        })
      } else {
        updateParams({
          x: res.x,
          y: res.y,
          window_title: res.window?.title || p.window_title || '',
          rel_x: res.rel_x ?? 0,
          rel_y: res.rel_y ?? 0,
          ...(step.type === 'text_input' ? { click_first: true } : {}),
        })
      }
      onNotify(`已拾取坐标 (${res.x}, ${res.y})${res.window?.title ? ` · 窗口「${res.window.title.slice(0, 18)}」` : ''}`, 'success')
    } catch (e: any) {
      onNotify(`取点失败: ${e.message}`, 'error')
    } finally {
      setBusyTool('')
    }
  }

  const handleCropTemplate = async (saveAsTemplate = true, regionKey = 'region') => {
    setBusyTool('crop')
    onNotify('区域框选已开启：拖拽框选目标区域，ESC 取消', 'info')
    try {
      const res = await api.cropRegion(saveAsTemplate, saveAsTemplate ? step.name || '' : '')
      if (res.cancelled) {
        onNotify('已取消框选', 'info')
        return
      }
      if (saveAsTemplate && res.filename) {
        updateParam('template', res.filename)
        await loadAuxData()
        onNotify(`模板已保存：${res.filename} (${res.width}×${res.height})`, 'success')
      } else if (!saveAsTemplate && res.region) {
        if (step.type === 'human_approval') {
          updateParams({ capture_mode: 'region', region: res.region })
        } else {
          updateParam(regionKey, res.region)
        }
        onNotify(`已设定框选区域 (${res.region.left},${res.region.top}) ${res.width}×${res.height}`, 'success')
      }
    } catch (e: any) {
      onNotify(`框选失败: ${e.message}`, 'error')
    } finally {
      setBusyTool('')
    }
  }

  const handlePickWebElement = async (targetField = 'selector') => {
    setBusyTool('webpick')
    onNotify('请在已连接的 Chrome/Edge 页面中点击目标网页元素（ESC 取消）', 'info')
    try {
      const res = await api.pickWebElement(workflow.settings.cdp_url || 'http://127.0.0.1:9222')
      if (res.cancelled) {
        onNotify('已取消网页拾取', 'info')
        return
      }
      // 选择器 + 候选指纹一起落盘：主选择器将来失效时，运行期可自动自愈
      updateParams({
        [targetField]: res.selector,
        ...(targetField === 'selector' ? { selector_candidates: res.candidates || [] } : {}),
      })
      if (res.verified) {
        onNotify(
          res.unique
            ? `已拾取并校验：唯一命中「${res.selector}」，可点击`
            : `已拾取并校验：命中 ${res.match_count} 个，已精确锁定被拾取的那个`,
          'success'
        )
      } else {
        onNotify(`已拾取选择器：${res.selector}（未能自动校验，建议点「验证」确认）`, 'warn')
      }
    } catch (e: any) {
      onNotify(`网页拾取失败: ${e.message}`, 'error')
    } finally {
      setBusyTool('')
    }
  }

  const handleVerifyWebSelector = async (field = 'selector') => {
    const sel = String(p[field] ?? '').trim()
    if (!sel) {
      onNotify('请先拾取或填写元素选择器', 'warn')
      return
    }
    setBusyTool('webverify')
    try {
      const res = await api.verifyWebSelector({
        cdp_url: p.cdp_url || workflow.settings.cdp_url || 'http://127.0.0.1:9222',
        tab_index: p.tab_index ?? null,
        selector: sel,
        parent_selector: p.parent_selector || '',
        parent_index: p.parent_index ?? null,
      })
      if (res.ok) {
        onNotify(`校验通过：命中 ${res.matched} 个，元素可见且可点击（页面已绿色高亮）`, 'success')
      } else if (res.reason === 'occluded') {
        onNotify(`命中了，但点击会落到浮层「${res.occluder}」上，建议调整选择器或用滚动/等待后重试`, 'warn')
      } else if (res.reason === 'not_found') {
        onNotify('页面上没有匹配元素：选择器可能已失效，请重新拾取', 'error')
      } else if (res.reason === 'invalid_selector') {
        onNotify('选择器语法无法解析，请检查 CSS/XPath 写法', 'error')
      } else {
        onNotify(`校验未通过：${res.reason || '元素当前不可见'}`, 'warn')
      }
    } catch (e: any) {
      onNotify(`校验失败: ${e.message}`, 'error')
    } finally {
      setBusyTool('')
    }
  }

  const renderWindowPicker = (field = 'window_title', label = '目标窗口标题（支持正则，留空表示全局）') => (
    <div>
      <div className="flex items-center justify-between mb-1">
        <label className="text-[11.5px] font-medium text-[#52525b]">{label}</label>
        <button type="button" onClick={loadAuxData} className="text-[11px] text-[#2563eb] hover:text-[#1d4ed8] flex items-center gap-0.5">
          <RefreshCw className="w-3 h-3" /> 刷新
        </button>
      </div>
      <input
        className="af-input font-mono text-xs"
        value={p[field] ?? ''}
        onChange={(e) => updateParam(field, e.target.value)}
        placeholder="例如：微信|记事本|Chrome"
        list="af-windows-datalist"
      />
      <datalist id="af-windows-datalist">
        {windows.map((w) => (
          <option key={w.hwnd} value={w.title}>
            [{w.process}] {w.title}
          </option>
        ))}
      </datalist>
    </div>
  )

  const breadcrumb = findStepBreadcrumb(workflow.steps, step.id)
  const readinessFields = (
    <div className="space-y-2">
      <label className="af-label">{tr('就绪标志文字（可选）', 'Ready text (optional)')}</label>
      <input className="af-input text-xs" value={p.ready_text ?? ''}
        onChange={e => updateParam('ready_text', e.target.value)}
        placeholder={tr('例如「加载完成」或订单号', 'For example, an order number')} />
      {String(p.ready_text ?? '').trim() ? (
        <>
          <label className="flex items-center justify-between gap-2 text-xs">
            {tr('整段文字精确匹配', 'Match the entire text block')}
            <Switch checked={!!p.ready_exact} onCheckedChange={v => updateParam('ready_exact', v)} />
          </label>
          {renderWindowPicker('ready_window_title', tr('仅在指定窗口置于前台后识别（可选）', 'Foreground window title (optional)'))}
          <div className="flex items-center gap-2">
            <button type="button" onClick={() => handleCropTemplate(false, 'ready_region')} disabled={!!busyTool} className="af-btn-secondary text-xs">
              <Crop size={14}/>{p.ready_region ? tr('重选识别区域', 'Change region') : tr('框选文字区域', 'Select text region')}
            </button>
            {p.ready_region && <button type="button" className="text-xs text-slate-500" onClick={() => updateParam('ready_region', null)}>{tr('清除', 'Clear')}</button>}
          </div>
          <p className="text-[11px] text-slate-500">{p.ready_region ? `${p.ready_region.width} × ${p.ready_region.height} · ` : p.ready_window_title ? tr('指定窗口 · ', 'Window · ') : tr('全屏 · ', 'Screen · ')}
            {p.ready_exact ? tr('匹配完整的文字识别结果，可区分“完成”和“未完成”。', 'An entire recognized text block must match.') : tr('按包含文字匹配，请选加载完成后才出现的内容。', 'Choose text that only appears when loading finishes. Matches substrings.')}</p>
        </>
      ) : (
        <p className="text-[11px] text-slate-500">{tr('优先等下一步的目标。控件、找图等动作使用自身超时。没有目标时根据画面稳定性判断。', 'Targeted actions use their own timeout. Otherwise, wait for a stable screen.')}</p>
      )}
      <div className="flex items-center justify-between gap-2">
        <label className="af-label">{tr('智能等待超时 (ms)', 'Wait timeout (ms)')}</label>
        <input type="number" min={1} className="af-input font-mono text-xs max-w-28" value={p.max_wait_ms ?? 10000}
          onChange={e => updateParam('max_wait_ms', Number(e.target.value))}/>
      </div>
    </div>
  )

  return {
    form: parameterFields(p, updateParam),
    step, workflow, p, onChange, updateParam, updateParams, onNotify,
    windows, templates, pools, ctxData, loadAuxData, busyTool, setBusyTool,
    handlePickPoint, handleCropTemplate, handlePickWebElement, handleVerifyWebSelector,
    renderWindowPicker, readinessFields, breadcrumb,
  }
}

export type StepFields = NonNullable<ReturnType<typeof useStepFields>>
