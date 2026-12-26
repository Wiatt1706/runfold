import { t as tr } from '../../../locale'
import React from 'react'
import { Crosshair, Crop, Loader2 } from 'lucide-react'
import { Switch } from '../../ui/switch'
import { SimpleSelect } from '../../ui/select'
import type { StepFields } from './useStepFields'
import { CleanFields } from './CleanFields'

export function DesktopFields({
  step, workflow, p, form, updateParam, updateParams, busyTool, handlePickPoint, handleCropTemplate,
  renderWindowPicker, templates, boundText,
}: StepFields & { boundText: React.ReactNode }) {
  return (
    <>
      {/* Mouse & Keyboard */}
      {(step.type === 'mouse_click' || step.type === 'mouse_move') && (
        <div className="space-y-3">
          <button onClick={() => handlePickPoint('coord')} disabled={!!busyTool} className="w-full af-btn-primary py-2 text-xs">
            {busyTool === 'coord' ? <Loader2 className="w-4 h-4 animate-spin" /> : <Crosshair className="w-4 h-4" />}
            屏幕取点
          </button>
          <div className="px-3 py-2 rounded-xl bg-[#f8fafd] border border-[#e6ebf2] text-xs text-[#334155] flex items-center justify-between gap-2">
            <span className="truncate">
              {p.relative_to_card && step.type === 'mouse_click'
                ? `卡片偏移 Δ(${p.card_offset_x ?? 0}, ${p.card_offset_y ?? 0})`
                : p.relative_to_window
                ? `窗口相对 (${p.rel_x ?? 0}, ${p.rel_y ?? 0})${p.window_title ? ` · ${p.window_title}` : ''}`
                : `屏幕坐标 (${p.x ?? 0}, ${p.y ?? 0})`}
            </span>
          </div>
          {step.type === 'mouse_click' && (
            <div className="flex gap-1 rounded-xl bg-slate-100 p-1">
              {[
                { key: 'left1', label: '左键单击', button: 'left', clicks: 1 },
                { key: 'left2', label: '左键双击', button: 'left', clicks: 2 },
                { key: 'right1', label: '右键单击', button: 'right', clicks: 1 },
              ].map((preset) => {
                const active = (p.button || 'left') === preset.button && Number(p.clicks ?? 1) === preset.clicks
                return (
                  <button
                    key={preset.key}
                    type="button"
                    aria-pressed={active}
                    onClick={() => updateParams({ button: preset.button, clicks: preset.clicks })}
                    className="flex-1 rounded-lg py-1.5 text-xs text-slate-600 hover:text-blue-700 aria-pressed:bg-white aria-pressed:text-blue-700 aria-pressed:shadow-xs transition"
                  >
                    {preset.label}
                  </button>
                )
              })}
            </div>
          )}
          <details className="af-fold space-y-2.5">
            <summary>坐标与定位微调（高级）</summary>
            <div className="flex flex-wrap gap-3 text-xs text-[#3f3f46]">
              <label className="flex items-center gap-1.5 cursor-pointer">
                <input type="checkbox" checked={!!p.relative_to_window} onChange={(e) => updateParams({ relative_to_window: e.target.checked, ...(e.target.checked ? { relative_to_card: false } : {}) })} />
                相对窗口坐标
              </label>
              {step.type === 'mouse_click' && (
                <label className="flex items-center gap-1.5 cursor-pointer text-[#15803d] font-medium">
                  <input type="checkbox" checked={!!p.relative_to_card} onChange={(e) => updateParams({ relative_to_card: e.target.checked, ...(e.target.checked ? { relative_to_window: false } : {}) })} />
                  相对当前循环卡片偏移
                </label>
              )}
            </div>
            {p.relative_to_card && step.type === 'mouse_click' ? (
              <div className="grid grid-cols-2 gap-2">
                {form.number('card_offset_x', '卡片偏移 ΔX', 0)}
                {form.number('card_offset_y', '卡片偏移 ΔY', 0)}
              </div>
            ) : p.relative_to_window ? (
              <>
                {renderWindowPicker('window_title', '基准窗口标题')}
                <div className="grid grid-cols-2 gap-2">
                  {form.number('rel_x', '相对 X', 0, { className: "af-input font-mono" })}
                  {form.number('rel_y', '相对 Y', 0, { className: "af-input font-mono" })}
                </div>
              </>
            ) : (
              <div className="grid grid-cols-2 gap-2">
                {form.number('x', '屏幕 X', 0, { className: "af-input font-mono" })}
                {form.number('y', '屏幕 Y', 0, { className: "af-input font-mono" })}
              </div>
            )}
            {step.type === 'mouse_click' && (
              <div className="grid grid-cols-3 gap-2">
                {form.select('button', '按键', 'left', [
                  { value: 'left', label: '左键' },
                  { value: 'right', label: '右键' },
                  { value: 'middle', label: '中键' },
                ])}
                {form.number('clicks', '次数', 1, { min: 1, max: 5, className: "af-input font-mono" })}
                {form.number('jitter_px', '抖动(px)', 0, { min: 0, max: 30, className: "af-input font-mono" })}
              </div>
            )}
          </details>
        </div>
      )}

      {step.type === 'mouse_click' && p.ready_patch && workflow.settings.smart_pacing !== false && (
        <label className="flex items-center justify-between gap-2 text-xs">
          {tr('点击前核对录制图像', 'Check recorded image before clicking')}
          <Switch checked={p.check_ready !== false} onCheckedChange={v => updateParam('check_ready', v)}/>
        </label>
      )}

      {step.type === 'mouse_drag' && (
        <div className="space-y-3">
          <div className="grid grid-cols-2 gap-2">
            <button onClick={() => handlePickPoint('drag_start')} className="af-btn-secondary text-xs"><Crosshair className="w-3.5 h-3.5 text-[#0891b2]" /> 取起点 ({p.x1},{p.y1})</button>
            <button onClick={() => handlePickPoint('drag_end')} className="af-btn-secondary text-xs"><Crosshair className="w-3.5 h-3.5 text-[#059669]" /> 取终点 ({p.x2},{p.y2})</button>
          </div>
          <div className="grid grid-cols-2 gap-2">
            {form.number('x1', '起点 X1', 0, { className: "af-input font-mono" })}
            {form.number('y1', '起点 Y1', 0, { className: "af-input font-mono" })}
            {form.number('x2', '终点 X2', 0, { className: "af-input font-mono" })}
            {form.number('y2', '终点 Y2', 0, { className: "af-input font-mono" })}
          </div>
          {form.number('duration_sec', '拖拽耗时（秒）', 0.45, { step: "0.05", className: "af-input font-mono" })}
        </div>
      )}

      {step.type === 'mouse_scroll' && (
        <div className="space-y-3">
          <div className="grid grid-cols-2 gap-2">
            {form.number('clicks', '滚动刻度（负向下）', -5, { className: "af-input font-mono" })}
            <div className="flex items-end pb-1.5"><label className="flex items-center gap-2 text-xs text-[#3f3f46]">{form.checkbox('horizontal')} 水平滚轮</label></div>
          </div>
          <div className="grid grid-cols-2 gap-2">
            {form.text('x', '目标 X（留空原地滚）', '', { className: "af-input font-mono" })}
            {form.text('y', '目标 Y', '', { className: "af-input font-mono" })}
          </div>
        </div>
      )}

      {step.type === 'key_press' && (
        <div className="grid grid-cols-2 gap-2">
          {form.text('key', '按键名', 'enter', { className: "af-input font-mono" })}
          {form.number('count', '次数', 1, { min: 1, className: "af-input font-mono" })}
        </div>
      )}

      {step.type === 'hotkey' && (
        <div>
          <label className="af-label">组合键</label>
          {form.text('keys', null, 'ctrl+c', { className: "af-input font-mono" })}
          <div className="flex flex-wrap gap-1.5 mt-2">
            {['ctrl+a', 'ctrl+c', 'ctrl+v', 'ctrl+s', 'alt+tab', 'alt+f4', 'win+d'].map((hk) => (
              <button key={hk} type="button" onClick={() => updateParam('keys', hk)} className="px-2 py-0.5 text-[11px] font-mono bg-[#f4f4f5] hover:bg-[#e4e4e7] text-[#1d4ed8] border border-[#e4e4e7] rounded">{hk}</button>
            ))}
          </div>
        </div>
      )}

      {step.type === 'text_input' && (
        <div className="space-y-3">
          {boundText}
          <details className="af-fold"><summary>输入方式与速度</summary>
          <div className="grid grid-cols-2 gap-2">
            {form.select('mode', '输入方式', 'auto', [
              { value: 'auto', label: '自动选择' },
              { value: 'hardware_scancode', label: '硬件扫描码' },
              { value: 'remote_paste', label: '远程粘贴' },
              { value: 'human_unicode', label: '模拟键入' },
              { value: 'unicode', label: '快速键入' },
              { value: 'clipboard', label: '粘贴' },
            ])}
            {form.number('char_delay_ms', '字符间隔(ms)', 22, { className: "af-input font-mono" })}
          </div>
          </details>
          <div className="flex flex-wrap gap-4 text-xs text-[#3f3f46]">
            <label className="flex items-center gap-1.5">{form.checkbox('clear_before')} 先清空</label>
            <label className="flex items-center gap-1.5">{form.checkbox('press_enter')} 回车</label>
            <label className="flex items-center gap-1.5">{form.checkbox('click_first')} 先点击聚焦</label>
          </div>
          {p.click_first && (
            <div className="p-2.5 rounded-xl bg-[#fafafa] border border-[#eceef2] space-y-2">
              <button onClick={() => handlePickPoint('coord')} className="af-btn-secondary w-full text-xs"><Crosshair className="w-3.5 h-3.5 text-[#2563eb]" /> 取输入框坐标 ({p.x},{p.y})</button>
              <div className="grid grid-cols-2 gap-2">
                {form.number('x', null, 0)}
                {form.number('y', null, 0)}
              </div>
            </div>
          )}
        </div>
      )}

      {step.type === 'clipboard_set' && (
        <div className="space-y-3">
          {form.select('content_type', '写入类型', 'text', [
            { value: 'text', label: '纯文本' },
            { value: 'files', label: '本地文件列表 (CF_HDROP · 可 Ctrl+V 发送文件)' },
            { value: 'image', label: '本地图片 (CF_DIB · 可 Ctrl+V 发送图片)' },
          ])}
          <div>
            <label className="af-label">
              {p.content_type === 'files'
                ? '本地文件路径（每行一个）'
                : p.content_type === 'image'
                ? '本地图片路径'
                : '写入剪贴板内容'}
            </label>
            <textarea
              rows={3}
              className="af-input font-mono text-xs"
              value={p.text ?? ''}
              onChange={(e) => updateParam('text', e.target.value)}
              placeholder={p.content_type === 'files' ? 'D:\\报表\\今日汇总.xlsx' : p.content_type === 'image' ? 'D:\\截图\\宣传图.png' : ''}
            />
          </div>
        </div>
      )}
      {step.type === 'clipboard_get' && (
        <div className="space-y-3">
          {form.select('content_type', '读取类型', 'text', [
            { value: 'text', label: '纯文本' },
            { value: 'files', label: '文件列表（返回路径数组）' },
            { value: 'image', label: '剪贴板图片（保存为 PNG 路径）' },
            { value: 'auto', label: '自动识别' },
          ])}
          {form.text('save_to', '保存到变量名', 'clip_text', { className: "af-input font-mono" })}
          {(p.content_type || 'text') === 'text' && <CleanFields p={p} updateParam={updateParam} />}
        </div>
      )}

      {step.type === 'file_search' && (
        <div className="space-y-3">
          <div>
            <label className="af-label">搜索目录</label>
            <input className="af-input font-mono text-xs" value={p.directory ?? ''} placeholder="例如 D:\工作目录" onChange={e => updateParam('directory', e.target.value)} />
          </div>
          <div>
            <label className="af-label">文件名或通配符</label>
            <input className="af-input font-mono text-xs" value={p.pattern ?? ''} placeholder="例如 管理器.exe 或 报表*.xlsx" onChange={e => updateParam('pattern', e.target.value)} />
          </div>
          <SimpleSelect value={p.mode || 'unique'} onValueChange={v => updateParams({ mode: v, open_result: v !== 'all' && !!p.open_result })}
            options={[{ value: 'unique', label: '唯一匹配 · 多个结果时报错' }, { value: 'newest', label: '最近修改的文件' }, { value: 'all', label: '全部路径 · 用于遍历列表' }]} />
          <label className="flex items-center justify-between text-xs">包含子目录<Switch checked={p.recursive !== false} onCheckedChange={v => updateParam('recursive', v)} /></label>
          {p.mode !== 'all' && <label className="flex items-center justify-between text-xs">找到后打开文件或启动程序<Switch checked={!!p.open_result} onCheckedChange={v => updateParam('open_result', v)} /></label>}
          <div className="grid grid-cols-2 gap-2">
            <div><label className="af-label">存入变量</label><input className="af-input font-mono text-xs" value={p.save_to ?? 'file_path'} onChange={e => updateParam('save_to', e.target.value)} /></div>
            <div><label className="af-label">超时（秒）</label><input type="number" min={1} className="af-input text-xs" value={p.timeout_sec ?? 30} onChange={e => updateParam('timeout_sec', Number(e.target.value))} /></div>
          </div>
          <p className="text-[11px] leading-relaxed text-slate-500">{p.mode === 'all' ? '最多返回 500 条路径。下一步可添加通用循环，遍历该变量。' : p.open_result ? '请指定可信目录。打开后可用「激活窗口」等待应用出现。' : '只保存匹配到的完整路径。'}</p>
        </div>
      )}

      {step.type === 'file_ops' && (
        <div className="space-y-3">
          {form.select('op', '操作类型', 'read_text', [
            { value: 'read_text', label: '读取文件（文本 / JSON / CSV / 行列表）' },
            { value: 'write_text', label: '写入文件（文本 / JSON / CSV）' },
            { value: 'copy', label: '复制文件 / 目录' },
            { value: 'move', label: '移动 / 重命名' },
            { value: 'delete', label: '删除文件 / 目录' },
            { value: 'mkdir', label: '创建目录' },
            { value: 'zip', label: '打包压缩为 ZIP' },
            { value: 'unzip', label: '解压 ZIP 压缩包' },
            { value: 'wait_new_file', label: '等待目录新文件落地（过滤临时下载）' },
          ])}
          {form.text('path', p.op === 'wait_new_file' ? '监听目录路径' : '源路径 / 文件路径', '', {
            className: 'af-input font-mono text-xs',
            placeholder: 'D:\\工作目录\\数据.csv',
          })}
          {['copy', 'move', 'zip', 'unzip'].includes(String(p.op || '')) &&
            form.text('target_path', '目标路径', '', { className: 'af-input font-mono text-xs' })}
          {['read_text', 'write_text'].includes(String(p.op || 'read_text')) && (
            <>
              <div className="grid grid-cols-2 gap-2">
                {form.select('parse_format', '数据格式', 'raw', [
                  { value: 'raw', label: '纯文本 (raw)' },
                  { value: 'auto', label: '自动识别 (.xlsx)' },
                  { value: 'xlsx', label: 'Excel (.xlsx)' },
                  { value: 'json', label: 'JSON 对象' },
                  { value: 'csv', label: 'CSV 表格行' },
                  ...(p.op === 'read_text' ? [{ value: 'lines', label: '按行列表' }] : []),
                ])}
                {form.text('encoding', '编码', 'utf-8', { className: 'af-input font-mono text-xs' })}
              </div>
              {(p.parse_format === 'xlsx' || p.parse_format === 'auto') && (
                <div className="grid grid-cols-2 gap-2 items-end">
                  {form.text('sheet', '工作表名称 / 索引', '', {
                    className: 'af-input font-mono text-xs',
                    placeholder: '留空为 Sheet1 / 第1张',
                  })}
                  {p.op === 'read_text' && (
                    <label className="flex items-center justify-between text-xs pb-1.5">
                      首行作为表头
                      <Switch checked={p.header_row !== false} onCheckedChange={(v) => updateParam('header_row', v)} />
                    </label>
                  )}
                </div>
              )}
            </>
          )}
          {p.op === 'write_text' && (
            <>
              <div>
                <label className="af-label">写入内容（支持 {'{{变量}}'}）</label>
                <textarea rows={3} className="af-input font-mono text-xs" value={p.content ?? ''} onChange={(e) => updateParam('content', e.target.value)} />
              </div>
              <label className="flex items-center justify-between text-xs">追加写入（不覆盖原文件）<Switch checked={!!p.append} onCheckedChange={(v) => updateParam('append', v)} /></label>
            </>
          )}
          {p.op === 'wait_new_file' && (
            <div className="grid grid-cols-2 gap-2">
              {form.text('pattern', '文件名通配符', '*', { className: 'af-input font-mono text-xs' })}
              {form.number('timeout_sec', '超时（秒）', 30, { min: 1, className: 'af-input font-mono text-xs' })}
            </div>
          )}
          {['read_text', 'wait_new_file', 'copy', 'move', 'zip', 'unzip'].includes(String(p.op || 'read_text')) &&
            form.text('save_to', '结果存入变量', 'file_data', { className: 'af-input font-mono text-xs' })}
        </div>
      )}

      {step.type === 'app_launch' && (
        <div className="space-y-3">
          {form.text('target', '程序路径或命令')}
          {form.text('args', '启动参数')}
          {form.number('wait_ms', '启动后等待(ms)', 800, { className: "af-input font-mono" })}
          <details className="af-fold space-y-2.5">
            <summary>输出捕获与启动策略（高级）</summary>
            <label className="flex items-center justify-between text-xs">
              等待进程结束并捕获输出
              <Switch checked={!!p.wait_exit} onCheckedChange={(v) => updateParam('wait_exit', v)} />
            </label>
            {p.wait_exit && (
              <div className="grid grid-cols-2 gap-2">
                {form.number('timeout_sec', '等待超时（秒）', 30, { min: 1, className: 'af-input font-mono text-xs' })}
                {form.text('save_to', '结果存入变量', 'cmd_result', { className: 'af-input font-mono text-xs' })}
              </div>
            )}
            {form.text('cwd', '工作目录（可选）', '', { className: 'af-input font-mono text-xs' })}
            <label className="flex items-center justify-between text-xs">
              使用 Shell 解释执行（仅可信命令开启）
              <Switch checked={!!p.use_shell} onCheckedChange={(v) => updateParam('use_shell', v)} />
            </label>
          </details>
        </div>
      )}

      {step.type === 'window_control' && (
        <div className="space-y-3">
          {form.select('action', '控制动作', 'file_dialog', [
            { value: 'file_dialog', label: '填写系统打开 / 保存文件框 (#32770)' },
            { value: 'close', label: '优雅关闭窗口 (WM_CLOSE)' },
            { value: 'minimize', label: '最小化窗口' },
            { value: 'restore', label: '还原窗口' },
            { value: 'maximize', label: '最大化窗口' },
            { value: 'topmost', label: '设为置顶' },
            { value: 'untopmost', label: '取消置顶' },
          ])}
          {(p.action || 'file_dialog') === 'file_dialog' ? (
            <>
              {form.text('file_path', '要填入的本地完整路径', '', {
                className: 'af-input font-mono text-xs',
                placeholder: 'D:\\导入文件\\名单.xlsx 或 {{file_path}}',
              })}
              {renderWindowPicker('title_pattern', '对话框标题（留空自动识别系统文件框）')}
              {form.number('timeout_sec', '等待对话框超时（秒）', 10, { min: 1, className: 'af-input font-mono text-xs' })}
            </>
          ) : (
            <>
              {renderWindowPicker('title_pattern', '目标窗口标题正则')}
              {form.text('process_pattern', '进程名正则（可选）')}
              {form.number('timeout_sec', '超时（秒）', 5, { min: 1, className: 'af-input font-mono text-xs' })}
              {p.action === 'close' && (
                <label className="flex items-center justify-between text-xs">
                  未响应时强制结束进程
                  <Switch checked={!!p.force_kill} onCheckedChange={(v) => updateParam('force_kill', v)} />
                </label>
              )}
            </>
          )}
        </div>
      )}

      {(step.type === 'window_activate' || step.type === 'window_wait') && (
        <div className="space-y-3">
          {renderWindowPicker('title_pattern', '窗口标题正则')}
          {form.text('process_pattern', '进程名正则（可选）')}
          <div className="grid grid-cols-2 gap-2">
            {form.number('timeout_sec', '超时（秒）', 5, { className: "af-input font-mono" })}
            {step.type === 'window_activate' ? (
              <div className="flex items-end pb-1.5"><label className="flex items-center gap-2 text-xs text-[#3f3f46]">{form.checkbox('maximize')} 最大化</label></div>
            ) : (
              form.select('state', '等待状态', 'appear', [
                { value: 'appear', label: '出现' },
                { value: 'close', label: '关闭' },
              ])
            )}
          </div>
        </div>
      )}

      {(step.type === 'uia_click' || step.type === 'uia_set_text' || step.type === 'uia_get_text') && (
        <div className="space-y-3">
          <button onClick={() => handlePickPoint('uia')} disabled={!!busyTool} className="w-full af-btn-primary py-2 text-xs"><Crosshair className="w-4 h-4" /> 拾取桌面控件</button>
          {(p.control_name || p.automation_id || p.window_title) && (
            <div className="px-3 py-2 rounded-xl bg-[#f8fafd] border border-[#e6ebf2] text-xs text-[#334155] space-y-0.5">
              <div className="font-medium truncate">{p.control_name || p.automation_id || '已绑定控件'}</div>
              {p.window_title && <div className="text-[11px] text-[#64748b] truncate">窗口：{p.window_title}</div>}
            </div>
          )}
          {step.type === 'uia_set_text' && <div><label className="af-label">写入文本</label><textarea rows={3} className="af-input font-mono text-xs" value={p.text ?? ''} onChange={(e) => updateParam('text', e.target.value)} /></div>}
          {step.type === 'uia_get_text' && form.text('save_to', '保存到变量', 'ctrl_text', { className: "af-input font-mono" })}
          {step.type !== 'uia_get_text' && (
            <div className="space-y-2 p-2.5 rounded-xl bg-[#fafafa] border border-[#eceef2]">
              <label className="flex items-center justify-between text-xs">
                <span>后台静默执行（不抢焦点与鼠标）</span>
                <Switch checked={!!p.silent} onCheckedChange={(v) => updateParam('silent', v)} />
              </label>
              {p.silent && (
                <label className="flex items-center justify-between text-xs text-slate-600">
                  <span>控件不支持时自动回退前台</span>
                  <Switch checked={p.fallback_foreground !== false} onCheckedChange={(v) => updateParam('fallback_foreground', v)} />
                </label>
              )}
              {step.type === 'uia_click' && form.select('toggle_state', '复选框/开关模式', 'click', [
                { value: 'click', label: '常规点击' },
                { value: 'check', label: '幂等设为已勾选' },
                { value: 'uncheck', label: '幂等设为未勾选' },
              ])}
            </div>
          )}
          <details className="af-fold space-y-2.5">
            <summary>控件属性与超时（高级）</summary>
            {renderWindowPicker('window_title', '所属窗口标题')}
            <div className="grid grid-cols-2 gap-2">
              {form.text('control_name', '控件名称 Name')}
              {form.text('automation_id', 'AutomationId')}
            </div>
            <div className="grid grid-cols-2 gap-2">
              {form.text('control_type', '控件类型')}
              {form.number('timeout_sec', '超时（秒）', 5, { className: "af-input font-mono" })}
            </div>
          </details>
        </div>
      )}

      {(step.type === 'image_click' || step.type === 'image_wait') && (
        <div className="space-y-3">
          <button onClick={() => handleCropTemplate(true)} disabled={!!busyTool} className="w-full af-btn-primary py-2 text-xs"><Crop className="w-4 h-4" /> 框选屏幕图像作为目标</button>
          <div>
            <label className="af-label">目标图像模板</label>
            {form.select('template', null, '', [
              { value: '', label: '-- 请选择或框选新建模板 --' },
              ...templates.map((t) => ({ value: t.filename, label: `${t.name} (${t.width}×${t.height})` })),
            ])}
            {p.template && <div className="mt-2 p-2 bg-[#f4f5f7] rounded-xl flex justify-center"><img src={`/media/templates/${p.template}`} alt="template" className="max-h-24 object-contain rounded" /></div>}
          </div>
          <details className="af-fold space-y-2.5">
            <summary>相似度、超时与窗口（高级）· 相似度 {p.confidence ?? 0.82}</summary>
            <div className="grid grid-cols-2 gap-2">
              {form.number('confidence', '相似度', 0.82, { step: "0.02", min: 0.4, max: 0.99, className: "af-input font-mono" })}
              {form.number('timeout_sec', '超时（秒）', 8, { className: "af-input font-mono" })}
            </div>
            {renderWindowPicker('window_title', '限定窗口（留空全屏）')}
          </details>
        </div>
      )}

      {(step.type === 'ocr_click' || step.type === 'ocr_read') && (
        <div className="space-y-3">
          {step.type === 'ocr_click' && form.text('query', '查找并点击的屏幕文字', '', { className: "af-input", placeholder: "输入屏幕上显示的文字" })}
          {step.type === 'ocr_read' && (
            <div className="space-y-2.5">
              <button type="button" onClick={() => handleCropTemplate(false)} disabled={!!busyTool} className="af-btn-secondary w-full text-xs">
                <Crop className="w-3.5 h-3.5 text-[#d97706]" />
                {p.region ? `重选识别区域 (${p.region.width}×${p.region.height})` : '框选识别区域（默认全屏）'}
              </button>
              {form.text('save_to', '识别文字存入变量', 'screen_text', { className: "af-input font-mono" })}
            </div>
          )}
          <details className="af-fold space-y-2.5">
            <summary>识别范围与匹配规则（高级）</summary>
            {step.type === 'ocr_click' && (
              <div className="grid grid-cols-2 gap-2">
                {form.number('timeout_sec', '超时（秒）', 8, { className: "af-input font-mono" })}
                <div className="flex items-end gap-3 pb-1.5 text-xs text-[#3f3f46]">
                  <label className="flex items-center gap-1">{form.checkbox('exact')} 精确</label>
                  <label className="flex items-center gap-1">{form.checkbox('use_regex')} 正则</label>
                </div>
              </div>
            )}
            {renderWindowPicker('window_title', '限定窗口（留空全屏）')}
            {step.type === 'ocr_read' && p.region && (
              <button type="button" onClick={() => updateParam('region', null)} className="text-xs text-[#dc2626] hover:underline">清除区域框选</button>
            )}
            {step.type === 'ocr_read' && <CleanFields p={p} updateParam={updateParam} clipboard />}
          </details>
        </div>
      )}

      {step.type === 'screenshot' && (
        <div className="space-y-3">
          {renderWindowPicker('window_title', '截取窗口（留空截全屏）')}
          {form.text('filename', '文件名（可选）')}
          {form.text('save_to', '路径存入变量', 'shot_path', { className: "af-input font-mono" })}
        </div>
      )}
    </>
  )
}
