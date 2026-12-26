import React from 'react'
import {
  MousePointerClick,
  Type,
  Keyboard,
  Command,
  Clock,
  ScanText,
  Image as ImageIcon,
  Globe,
  GitBranch,
  Repeat,
  Smartphone,
  Database,
  Variable,
  Code2,
  Sparkles,
  ClipboardCopy,
  ClipboardPaste,
  AppWindow,
  Crosshair,
  Camera,
  Send,
  FileText,
  Layers,
  Move,
  ArrowDownUp,
  Blocks,
  ShieldAlert,
  Zap,
} from 'lucide-react'

export const RunfoldIcon: React.FC<{ className?: string }> = ({ className = 'w-9 h-9' }) => (
  <img alt="" src="./icon.svg" className={className} />
)

/** Crisp custom geometric icon for Extract / Capture Result action */
export const ExtractResultIcon: React.FC<{ className?: string }> = ({ className = 'w-4 h-4' }) => (
  <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
    <path d="M4 8V6a2 2 0 0 1 2-2h2" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" />
    <path d="M16 4h2a2 2 0 0 1 2 2v2" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" />
    <path d="M20 16v2a2 2 0 0 1-2 2h-2" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" />
    <path d="M8 20H6a2 2 0 0 1-2-2v-2" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" />
    <path d="M12 8v7m0 0l-2.5-2.5M12 15l2.5-2.5" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
)

export interface StepVisualMeta {
  icon: React.ComponentType<{ className?: string }>
  iconBg: string
  iconColor: string
  accentBorder: string
  tagLabel: string
}

function stepTagWindow(type: string): string {
  if (type === 'window_control') return '窗口/文件框'
  if (type === 'file_search') return '检索'
  if (type === 'app_launch') return '启动'
  return '窗口'
}

export function getStepVisualMeta(type: string): StepVisualMeta {
  switch (type) {
    case 'mouse_click':
    case 'mouse_move':
      return { icon: MousePointerClick, iconBg: 'bg-[#eff6ff]', iconColor: 'text-[#1d4ed8]', accentBorder: 'border-[#bfdbfe]', tagLabel: '点击' }
    case 'mouse_drag':
      return { icon: Move, iconBg: 'bg-[#eff6ff]', iconColor: 'text-[#1d4ed8]', accentBorder: 'border-[#bfdbfe]', tagLabel: '拖拽' }
    case 'mouse_scroll':
      return { icon: ArrowDownUp, iconBg: 'bg-[#eff6ff]', iconColor: 'text-[#1d4ed8]', accentBorder: 'border-[#bfdbfe]', tagLabel: '滚轮' }
    case 'text_input':
      return { icon: Type, iconBg: 'bg-[#eef2ff]', iconColor: 'text-[#4338ca]', accentBorder: 'border-[#c7d2fe]', tagLabel: '输入' }
    case 'key_press':
      return { icon: Keyboard, iconBg: 'bg-[#f4f4f5]', iconColor: 'text-[#3f3f46]', accentBorder: 'border-[#e4e4e7]', tagLabel: '按键' }
    case 'hotkey':
      return { icon: Command, iconBg: 'bg-[#f4f4f5]', iconColor: 'text-[#3f3f46]', accentBorder: 'border-[#e4e4e7]', tagLabel: '快捷键' }
    case 'clipboard_get':
      return { icon: ClipboardCopy, iconBg: 'bg-[#ecfeff]', iconColor: 'text-[#0e7490]', accentBorder: 'border-[#a5f3fc]', tagLabel: '读取剪贴板' }
    case 'clipboard_set':
      return { icon: ClipboardPaste, iconBg: 'bg-[#ecfeff]', iconColor: 'text-[#0e7490]', accentBorder: 'border-[#a5f3fc]', tagLabel: '写入剪贴板' }
    case 'wait':
      return { icon: Clock, iconBg: 'bg-[#fafafa]', iconColor: 'text-[#52525b]', accentBorder: 'border-[#e4e4e7]', tagLabel: '等待' }
    case 'window_activate':
    case 'window_wait':
    case 'window_control':
    case 'file_search':
    case 'app_launch':
      return { icon: AppWindow, iconBg: 'bg-[#f4f4f5]', iconColor: 'text-[#3f3f46]', accentBorder: 'border-[#e4e4e7]', tagLabel: stepTagWindow(type) }
    case 'file_ops':
      return { icon: FileText, iconBg: 'bg-[#ecfeff]', iconColor: 'text-[#0e7490]', accentBorder: 'border-[#a5f3fc]', tagLabel: '文件' }
    case 'try_catch':
      return { icon: ShieldAlert, iconBg: 'bg-[#fff1f2]', iconColor: 'text-[#be123c]', accentBorder: 'border-[#fecdd3]', tagLabel: '容错' }
    case 'switch_case':
      return { icon: GitBranch, iconBg: 'bg-[#eef2ff]', iconColor: 'text-[#4338ca]', accentBorder: 'border-[#c7d2fe]', tagLabel: '多路' }
    case 'wait_any':
      return { icon: Zap, iconBg: 'bg-[#fffbeb]', iconColor: 'text-[#b45309]', accentBorder: 'border-[#fde68a]', tagLabel: '竞态' }
    case 'uia_click':
    case 'uia_set_text':
    case 'uia_get_text':
      return { icon: Crosshair, iconBg: 'bg-[#ecfeff]', iconColor: 'text-[#0e7490]', accentBorder: 'border-[#a5f3fc]', tagLabel: '控件' }
    case 'image_click':
    case 'image_wait':
      return { icon: ImageIcon, iconBg: 'bg-[#fffbeb]', iconColor: 'text-[#b45309]', accentBorder: 'border-[#fde68a]', tagLabel: '找图' }
    case 'ocr_click':
    case 'ocr_read':
      return { icon: ScanText, iconBg: 'bg-[#ecfeff]', iconColor: 'text-[#0e7490]', accentBorder: 'border-[#a5f3fc]', tagLabel: type === 'ocr_read' ? '识字取数' : '找字点' }
    case 'screenshot':
      return { icon: Camera, iconBg: 'bg-[#fffbeb]', iconColor: 'text-[#b45309]', accentBorder: 'border-[#fde68a]', tagLabel: '截图' }
    case 'web_connect':
    case 'web_goto':
    case 'web_click':
    case 'web_input':
    case 'web_wait':
    case 'web_select':
    case 'web_scroll':
    case 'web_switch_tab':
    case 'web_eval_js':
      return { icon: Globe, iconBg: 'bg-[#eff6ff]', iconColor: 'text-[#1d4ed8]', accentBorder: 'border-[#bfdbfe]', tagLabel: '网页' }
    case 'web_extract':
      return { icon: ExtractResultIcon, iconBg: 'bg-[#ecfeff]', iconColor: 'text-[#0e7490]', accentBorder: 'border-[#a5f3fc]', tagLabel: '网页取数' }
    case 'random_choice':
      return { icon: GitBranch, iconBg: 'bg-violet-50', iconColor: 'text-violet-700', accentBorder: 'border-violet-200', tagLabel: '随机入口' }
    case 'step_group':
      return { icon: Layers, iconBg: 'bg-indigo-50', iconColor: 'text-indigo-700', accentBorder: 'border-indigo-200', tagLabel: '步骤组' }
    case 'condition_if':
      return { icon: GitBranch, iconBg: 'bg-[#fffbeb]', iconColor: 'text-[#b45309]', accentBorder: 'border-[#fde68a]', tagLabel: '条件分支' }
    case 'loop_list':
      return { icon: Repeat, iconBg: 'bg-[#f0fdf4]', iconColor: 'text-[#15803d]', accentBorder: 'border-[#bbf7d0]', tagLabel: '遍历卡片' }
    case 'loop':
      return { icon: Repeat, iconBg: 'bg-[#f5f3ff]', iconColor: 'text-[#6d28d9]', accentBorder: 'border-[#ddd6fe]', tagLabel: '循环' }
    case 'loop_control':
      return { icon: GitBranch, iconBg: 'bg-[#fffbeb]', iconColor: 'text-[#b45309]', accentBorder: 'border-[#fde68a]', tagLabel: '跳过/跳出' }
    case 'human_approval':
      return { icon: Smartphone, iconBg: 'bg-[#fdf4ff]', iconColor: 'text-[#a21caf]', accentBorder: 'border-[#f5d0fe]', tagLabel: '手机协助' }
    case 'pool_pop':
    case 'pool_push':
    case 'pool_update':
    case 'pool_find':
      return {
        icon: Database,
        iconBg: 'bg-[#f0fdf4]',
        iconColor: 'text-[#15803d]',
        accentBorder: 'border-[#bbf7d0]',
        tagLabel:
          type === 'pool_pop'
            ? '数据池取数'
            : type === 'pool_push'
            ? '写入数据表'
            : type === 'pool_update'
            ? '更新数据行'
            : '查询数据表',
      }
    case 'set_var':
      return { icon: Variable, iconBg: 'bg-[#f0fdf4]', iconColor: 'text-[#15803d]', accentBorder: 'border-[#bbf7d0]', tagLabel: '变量' }
    case 'python_script':
      return { icon: Code2, iconBg: 'bg-[#f5f3ff]', iconColor: 'text-[#6d28d9]', accentBorder: 'border-[#ddd6fe]', tagLabel: '脚本' }
    case 'ai_ask':
    case 'ai_vision':
    case 'ai_agent':
      return { icon: Sparkles, iconBg: 'bg-[#f5f3ff]', iconColor: 'text-[#6d28d9]', accentBorder: 'border-[#ddd6fe]', tagLabel: 'AI' }
    case 'http_request':
      return { icon: Send, iconBg: 'bg-[#f0fdf4]', iconColor: 'text-[#15803d]', accentBorder: 'border-[#bbf7d0]', tagLabel: '接口' }
    case 'call_workflow':
      return { icon: Blocks, iconBg: 'bg-[#eef2ff]', iconColor: 'text-[#4338ca]', accentBorder: 'border-[#c7d2fe]', tagLabel: '子流程' }
    case 'log_message':
      return { icon: FileText, iconBg: 'bg-[#fafafa]', iconColor: 'text-[#52525b]', accentBorder: 'border-[#e4e4e7]', tagLabel: '日志' }
    default:
      return { icon: Layers, iconBg: 'bg-[#f4f4f5]', iconColor: 'text-[#52525b]', accentBorder: 'border-[#e4e4e7]', tagLabel: '步骤' }
  }
}
