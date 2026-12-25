import { useEffect, useMemo, useRef, useState } from 'react'
import { ArrowRight, Chrome, Command, Download, MessageSquare, Settings, Smartphone, Workflow as WorkflowIcon } from 'lucide-react'
import { api } from '../api/client'
import { t } from '../locale'
import type { UpdateCheckResult, Workflow } from '../types'
import { SECTIONS, type SettingsSection } from './settingsSections'
import { destinations, groups, type StudioTab } from './StudioNavigation'

export function CommandPalette({
  open,
  onClose,
  workflows,
  updateInfo,
  onNavigate,
  onSelectWorkflow,
  onInspect,
  onOpenSettings,
  onCheckUpdate,
  onOpenMobileModal,
  onNotify,
}: {
  open: boolean
  onClose: () => void
  workflows: Workflow[]
  updateInfo: UpdateCheckResult | null
  onNavigate: (tab: StudioTab) => void
  onSelectWorkflow: (id: string) => void
  onInspect: () => void
  onOpenSettings: (sec: SettingsSection) => void
  onCheckUpdate: (force?: boolean, openSettings?: boolean) => void
  onOpenMobileModal: () => void
  onNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void
}) {
  const [query, setQuery] = useState('')
  const [index, setIndex] = useState(0)
  const inputRef = useRef<HTMLInputElement | null>(null)

  useEffect(() => {
    if (open) {
      setQuery('')
      setIndex(0)
      const timer = setTimeout(() => inputRef.current?.focus(), 30)
      return () => clearTimeout(timer)
    }
  }, [open])

  const items = useMemo(() => {
    const list: {
      id: string
      group: string
      title: string
      sub: string
      icon: any
      keywords?: string
      action: () => void
    }[] = [
      ...groups.flatMap(g => g.items.map(id => ({
        id: 'nav_' + id,
        group: g.label,
        title: destinations[id].label,
        sub: destinations[id].desc,
        icon: destinations[id].icon,
        action: () => onNavigate(id),
      }))),
      {
        id: 'lab', group: destinations.editor.label, title: destinations.lab.label,
        sub: destinations.lab.desc, icon: destinations.lab.icon, keywords: '拾取工具 inspector OCR UIA CDP',
        action: onInspect,
      },
      {
        id: 'act_runo', group: t('快捷工具', 'Tools'),
        title: t('打开 Runo 网页版', 'Open Runo in browser'),
        sub: t('在新标签页中使用语音、对话和流程', 'Voice, chat and workflows in a new tab'),
        icon: MessageSquare,
        action: () => { window.open('/?runo=1', '_blank', 'noopener,noreferrer') },
      },
      {
        id: 'act_settings',
        keywords: SECTIONS[0].keywords,
        group: t('系统设置', 'Settings'),
        title: t('打开系统设置 (Ctrl+,)', 'Open settings (Ctrl+,)'),
        sub: t('环境自检 · 开机自启 · 手机远程 · 变量密码库 · AI 引擎 · 软件更新', 'General, phone access, vault, AI and updates'),
        icon: Settings,
        action: () => onOpenSettings('general'),
      },
      {
        id: 'act_updates',
        keywords: '版本 关于 升级 下载',
        group: t('系统设置', 'Settings'),
        title: updateInfo?.has_update ? `发现新版本 v${updateInfo.latest_version} — 检查与安装更新` : t('检查软件更新与关于', 'Check for updates'),
        sub: t('查看当前版本与一键增量升级', 'View version and install updates'),
        icon: Download,
        action: () => {
          onOpenSettings('updates')
          onCheckUpdate(true, false)
        },
      },
      {
        id: 'act_mobile',
        group: t('快捷工具', 'Tools'),
        title: t('远程互联与设备授权', 'Remote access & pairing'),
        sub: t('查看 9 位识别码、固定连接二维码及已授权设备权限', 'View 9-digit ID, QR pairing and authorized devices'),
        icon: Smartphone,
        action: onOpenMobileModal,
      },
      {
        id: 'act_cdp',
        group: t('快捷工具', 'Tools'),
        title: t('一键启动可接管 Chrome (CDP 9222)', 'Launch Chrome (CDP 9222)'),
        sub: t('保留登录态接管真实浏览器进行网页自动化', 'Open a dedicated browser for web automation'),
        icon: Chrome,
        action: () => {
          void api.launchCDP({ channel: 'chrome', port: 9222, use_dedicated_profile: true })
            .then(st => onNotify(st.connected ? 'Chrome CDP 已就绪' : 'Chrome 已启动', st.connected ? 'success' : 'info'))
            .catch((e: any) => onNotify(e.message, 'error'))
        },
      },
      ...SECTIONS.filter(s => s.id !== 'general' && s.id !== 'updates').map(s => ({
        id: 'settings_' + s.id,
        group: t('系统设置', 'Settings'),
        title: s.label,
        icon: s.icon,
        sub: t('打开系统设置 · ', 'Settings · ') + s.label,
        keywords: s.keywords,
        action: () => onOpenSettings(s.id),
      })),
      ...workflows.map(w => ({
        id: `wf_${w.id}`,
        group: t('我的流程', 'Workflows'),
        title: w.name,
        sub: `${w.steps.length} ${t('步骤', 'steps')} · ${w.description || w.category}`,
        icon: WorkflowIcon,
        action: () => {
          onSelectWorkflow(w.id)
          onNavigate('editor')
        },
      })),
    ]
    const q = query.trim().toLowerCase()
    if (!q) return list.slice(0, 14)
    return list
      .filter(x => x.title.toLowerCase().includes(q) || x.sub.toLowerCase().includes(q) || x.group.toLowerCase().includes(q) || x.keywords?.toLowerCase().includes(q))
      .slice(0, 16)
  }, [query, workflows, updateInfo, onNavigate, onSelectWorkflow, onInspect, onOpenSettings, onCheckUpdate, onOpenMobileModal, onNotify])

  useEffect(() => {
    if (open) document.querySelector('[data-command-active="true"]')?.scrollIntoView({ block: 'nearest' })
  }, [open, index, query])

  if (!open) return null

  const execute = (idx: number) => {
    const item = items[idx]
    if (!item) return
    onClose()
    item.action()
  }

  return (
    <div
      className="fixed inset-0 z-50 bg-slate-900/40 backdrop-blur-sm flex items-start justify-center pt-[12vh] px-4"
      onClick={onClose}
    >
      <div className="w-full max-w-xl bg-white rounded-2xl border border-[#e4e4e7] shadow-2xl overflow-hidden" onClick={e => e.stopPropagation()}>
        <div className="flex items-center gap-3 px-4 py-3 border-b border-[#e4e4e7]">
          <Command className="w-4 h-4 text-[#365ce5] shrink-0" />
          <input
            autoFocus
            ref={inputRef}
            value={query}
            onChange={e => { setQuery(e.target.value); setIndex(0) }}
            onKeyDown={e => {
              if (e.nativeEvent.isComposing) return
              if (e.key === 'ArrowDown') {
                e.preventDefault()
                setIndex(i => Math.max(0, Math.min(items.length - 1, i + 1)))
              } else if (e.key === 'ArrowUp') {
                e.preventDefault()
                setIndex(i => Math.max(0, i - 1))
              } else if (e.key === 'Enter') {
                e.preventDefault()
                execute(index)
              }
            }}
            placeholder={t('搜索页面、流程、设置或指令', 'Search pages, workflows, settings or commands')}
            className="flex-1 min-w-0 bg-transparent text-sm text-[#18181b] placeholder-[#a1a1aa] focus:outline-none"
          />
          <kbd className="af-kbd">ESC</kbd>
        </div>
        <div className="max-h-[55vh] overflow-y-auto p-2 space-y-0.5">
          {items.length === 0 ? (
            <div className="py-10 text-center text-xs text-[#71717a]">{t('没有匹配的页面、流程或指令', 'No results')}</div>
          ) : (
            items.map((it, idx) => {
              const Icon = it.icon
              const selected = idx === index
              return (
                <button
                  key={it.id}
                  data-command-active={selected}
                  onMouseMove={() => setIndex(idx)}
                  onClick={() => execute(idx)}
                  className={`w-full flex items-center gap-3 px-3 py-2.5 rounded-xl text-left transition ${
                    selected ? 'bg-[#ebf1ff] text-[#2542be]' : 'text-[#27272a] hover:bg-[#f4f4f5]'
                  }`}
                >
                  <div className={`w-7 h-7 rounded-lg flex items-center justify-center shrink-0 ${
                    selected ? 'bg-[#deeaff] text-[#2542be]' : 'bg-[#f4f4f5] text-[#52525b]'
                  }`}>
                    <Icon className="w-3.5 h-3.5" />
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="text-[13px] font-medium truncate">{it.title}</div>
                    <div className="text-[11px] text-[#71717a] truncate">{it.sub}</div>
                  </div>
                  <span className="text-[10px] px-2 py-0.5 rounded-md bg-[#f4f4f5] border border-[#e4e4e7] text-[#52525b] shrink-0">
                    {it.group}
                  </span>
                  {selected && <ArrowRight className="w-3.5 h-3.5 text-[#365ce5] shrink-0" />}
                </button>
              )
            })
          )}
        </div>
        <div className="px-4 py-2 border-t border-[#e4e4e7] bg-[#fafafa] flex items-center justify-between text-[11px] text-[#71717a]">
          <span>{t('↑↓ 选择 · Enter 执行', '↑↓ Select · Enter to open')}</span>
          <span>Runfold Search Everywhere</span>
        </div>
      </div>
    </div>
  )
}
