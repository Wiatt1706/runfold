import { Crop, Globe, CheckCircle2, Loader2 } from 'lucide-react'
import { SimpleSelect } from '../../ui/select'
import type { StepFields } from './useStepFields'

export function ConditionFields({
  p, form, updateParam, handleCropTemplate, handlePickWebElement, handleVerifyWebSelector, templates, busyTool,
}: StepFields) {
  const condType = (p.cond_type || 'expr') as 'var_check' | 'screen_text' | 'screen_image' | 'web_element' | 'expr'
  return (
    <div className="space-y-3">
      <div>
        <label className="af-label">判断依据（成立走「满足」，不成立走「否则」）</label>
        <SimpleSelect
          className="text-xs"
          value={condType}
          onValueChange={(v) => updateParam('cond_type', v)}
          options={[
            { value: 'var_check', label: '变量或当前卡片文字' },
            { value: 'screen_text', label: '屏幕出现指定文字 (OCR)' },
            { value: 'screen_image', label: '屏幕出现指定图标/图片' },
            { value: 'web_element', label: '网页元素存在或包含文字' },
            { value: 'expr', label: 'Python 条件表达式（高级）' },
          ]}
        />
      </div>

      {condType === 'var_check' && (
        <div className="space-y-2.5">
          <div className="grid grid-cols-2 gap-2">
            {form.text('var_name', '变量名（支持点路径）', 'card_text', { placeholder: "card_text / row.status" })}
            {form.select('op', '比较方式', 'contains', [
              { value: 'contains', label: '包含' },
              { value: 'not_contains', label: '不包含' },
              { value: 'contains_any', label: '包含任一词 (逗号隔开)' },
              { value: 'not_contains_any', label: '均不包含 (逗号隔开)' },
              { value: 'equals', label: '完全等于' },
              { value: 'not_equals', label: '不等于' },
              { value: 'not_empty', label: '非空' },
              { value: 'is_empty', label: '为空' },
              { value: 'gt', label: '数值 >' },
              { value: 'gte', label: '数值 ≥' },
              { value: 'lt', label: '数值 <' },
              { value: 'lte', label: '数值 ≤' },
              { value: 'regex', label: '正则匹配' },
            ])}
          </div>
          {!['not_empty', 'is_empty'].includes(p.op || 'contains') && (
            <div>
              <label className="af-label">目标内容（支持 {'{{变量}}'}）</label>
              {form.text('target', null, '', { className: "af-input text-xs", placeholder: "例如：在线, 活跃 或 已沟通" })}
            </div>
          )}
        </div>
      )}

      {condType === 'screen_text' && (
        <div className="space-y-2.5">
          {form.text('query', '检测关键词（逗号隔开，命中任一即成立）', '', { className: "af-input text-xs", placeholder: "例如：已沟通, 立即沟通, 验证码" })}
          <div className="grid grid-cols-2 gap-2">
            {form.select('match_mode', '判断条件', 'exists', [
              { value: 'exists', label: '出现该文字' },
              { value: 'not_exists', label: '未出现该文字' },
            ])}
            <div className="flex items-end pb-1.5">
              <label className="flex items-center gap-1.5 text-xs text-[#15803d] font-medium cursor-pointer">
                <input
                  type="checkbox"
                  checked={!!p.use_current_card_region}
                  onChange={(e) => updateParam('use_current_card_region', e.target.checked)}
                />
                仅查当前循环卡片内
              </label>
            </div>
          </div>
        </div>
      )}

      {condType === 'screen_image' && (
        <div className="space-y-2.5">
          <div className="flex items-center gap-2">
            <button type="button" onClick={() => handleCropTemplate(true)} disabled={!!busyTool} className="af-btn-primary py-1.5 px-3 text-xs">
              <Crop className="w-3.5 h-3.5" /> 框选判断模板
            </button>
            <label className="flex items-center gap-1.5 text-xs text-[#15803d] font-medium cursor-pointer">
              <input
                type="checkbox"
                checked={!!p.use_current_card_region}
                onChange={(e) => updateParam('use_current_card_region', e.target.checked)}
              />
              仅查当前卡片内
            </label>
          </div>
          {form.select('template', '图标/图片模板', '', [
            { value: '', label: '-- 选择或框选模板 --' },
            ...templates.map((t) => ({ value: t.filename, label: `${t.name} (${t.width}×${t.height})` })),
          ])}
          <div className="grid grid-cols-2 gap-2">
            {form.select('match_mode', null, 'exists', [
              { value: 'exists', label: '画面出现该图' },
              { value: 'not_exists', label: '画面未出现该图' },
            ])}
            {form.number('confidence', null, 0.82, { step: "0.02", min: 0.5, max: 0.98 })}
          </div>
        </div>
      )}

      {condType === 'web_element' && (
        <div className="space-y-2.5">
          <div className="grid grid-cols-2 gap-2">
            <button type="button" onClick={() => handlePickWebElement('selector')} disabled={!!busyTool} className="w-full af-btn-secondary border-[#c7d2fe] bg-[#eef2ff]/60 text-[#4338ca] hover:bg-[#e0e7ff] py-1.5 text-xs">
              {busyTool === 'webpick' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Globe className="w-3.5 h-3.5" />}
              拾取网页元素
            </button>
            <button type="button" onClick={() => handleVerifyWebSelector('selector')} disabled={!!busyTool} className="w-full af-btn-secondary border-[#bbf7d0] bg-[#f0fdf4]/70 text-[#15803d] hover:bg-[#dcfce7] py-1.5 text-xs">
              {busyTool === 'webverify' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <CheckCircle2 className="w-3.5 h-3.5" />}
              验证元素
            </button>
          </div>
          {form.text('selector', '网页元素选择器 (CSS / XPath)', '', { placeholder: "如 #login-full-panel 或 button:has-text(\"登录\")" })}
          <div className="grid grid-cols-2 gap-2">
            {form.select('match_mode', '判断条件', 'visible', [
              { value: 'visible', label: '元素可见（推荐 · 忽略隐藏节点）' },
              { value: 'not_visible', label: '元素不可见或不存在' },
              { value: 'exists', label: 'DOM 中存在（含隐藏）' },
              { value: 'not_exists', label: 'DOM 中不存在' },
              { value: 'text_contains', label: '元素文字包含' },
              { value: 'text_not_contains', label: '元素文字不含' },
            ])}
            {form.number('wait_ms', '观察等待 (ms)', 0, { min: 0, max: 30000, step: 500 })}
          </div>
          <label className="flex items-center gap-1.5 text-xs text-[#15803d] font-medium cursor-pointer">
            <input
              type="checkbox"
              checked={!!p.within_current_card}
              onChange={(e) => updateParam('within_current_card', e.target.checked)}
            />
            限定当前卡片内
          </label>
          {(p.match_mode === 'text_contains' || p.match_mode === 'text_not_contains') && (
            form.text('target', null, '', { className: "af-input text-xs", placeholder: "匹配文字内容" })
          )}
        </div>
      )}

      {condType === 'expr' && (
        form.text('expression', 'Python 条件表达式', '', { placeholder: "any(k in str(vars.get('card_text', '')) for k in ['在线'])" })
      )}

      <details className="af-fold">
        <summary>取反与附加设置（高级）{p.negate ? ' · 已取反' : ''}</summary>
        <label className="flex items-center gap-2 text-xs text-[#3f3f46] cursor-pointer">
          {form.checkbox('negate')}
          条件结果取反 (NOT)
        </label>
      </details>
    </div>
  )
}
