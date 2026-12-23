import { t as tr } from '../locale'
import * as Dialog from '@radix-ui/react-dialog'
import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  KeyRound,
  Plus,
  Trash2,
  Sparkles,
  Save,
  CheckCircle2,
  Loader2,
  Copy,
  AlertTriangle,
  RefreshCw,
  Power,
  Flame,
  Smartphone,
  Download,
  ExternalLink,
  Search,
  X,
  ShieldCheck,
  Sliders,
  Database,
  Upload,
} from 'lucide-react'
import { api } from '../api/client'
import { APP_VERSION, RELEASES_PAGE_URL } from '../constants/release'
import type {
  AiUsageStatus,
  AssistantMemory,
  EnvCheckResult,
  GlobalConfig,
  MobileInfo,
  UpdateCheckResult,
  UpdateDownloadProgress,
  VariableItem,
} from '../types'
import { Button } from './ui/button'
import { Badge } from './ui/badge'
import { Switch } from './ui/switch'
import { SimpleSelect } from './ui/select'
import {
  DEVICE_COLOR_PRESETS,
  DEVICE_LOGO_PRESETS,
  DeviceLogoGlyph,
  RemoteMultiplayerCursor,
  formatConnectCode,
} from './ui/DeviceIdentityMark'
import { cn } from '../lib/utils'

export type SettingsSection = 'general' | 'network' | 'vault' | 'ai' | 'updates'

interface Props {
  open: boolean
  initialSection?: SettingsSection
  updateInfo: UpdateCheckResult | null
  onCheckUpdate: (force?: boolean) => Promise<void>
  onClose: () => void
  onNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void
}

const AI_PRESETS = [
  { label: 'OpenAI (GPT-4o)', base: 'https://api.openai.com/v1', model: 'gpt-4o', vision: 'gpt-4o' },
  { label: 'DeepSeek', base: 'https://api.deepseek.com/v1', model: 'deepseek-chat', vision: 'deepseek-chat' },
  { label: tr('Gemini 兼容', 'Gemini compatible'), base: 'https://generativelanguage.googleapis.com/v1beta/openai', model: 'gemini-2.5-flash', vision: 'gemini-2.5-flash' },
  { label: 'Claude (Anthropic)', base: 'https://api.anthropic.com/v1', model: 'claude-sonnet-4-20250514', vision: 'claude-sonnet-4-20250514' },
  { label: tr('本地 Ollama', 'Local Ollama'), base: 'http://127.0.0.1:11434/v1', model: 'qwen2.5:14b', vision: 'qwen2.5vl:7b' },
]

export const SECTIONS: { id: SettingsSection; label: string; keywords: string; icon: React.ComponentType<{ className?: string }> }[] = [
  { id: 'general', label: tr('常规与执行', 'General'), keywords: '环境 自检 开机自启 防火墙 热键 浏览器 cdp 并发', icon: Sliders },
  { id: 'ai', label: tr('AI 模型', 'AI models'), keywords: 'ai 大模型 openai deepseek gemini ollama 视觉 api key', icon: Sparkles },
  { id: 'vault', label: tr('变量与凭据', 'Variables and credentials'), keywords: '变量 密钥 secret 密码 加密 fernet', icon: KeyRound },
  { id: 'network', label: tr('远程与通知', 'Remote and notifications'), keywords: '手机 pin 4g 5g 穿透 tunnel token 域名 中继 bark 飞书 钉钉 推送 webhook', icon: Smartphone },
  { id: 'updates', label: tr('版本与更新', 'Updates'), keywords: '更新 升级 版本 下载 关于', icon: Download },
]

function fmtSize(bytes?: number): string {
  if (!bytes || bytes <= 0) return ''
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

function DataBackupPanel({ onNotify }: { onNotify: Props['onNotify'] }) {
  const [busy, setBusy] = useState<'backup' | 'restore' | 'diagnostics' | ''>('')
  const fileRef = useRef<HTMLInputElement>(null)

  const handleBackup = async () => {
    setBusy('backup')
    try {
      const blob = await api.exportSystemBackup()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `runfold-backup-${new Date().toISOString().slice(0, 10)}.zip`
      a.click()
      URL.revokeObjectURL(url)
      onNotify('备份已导出（包含数据库、模板与加密凭据密钥，请妥善保管）', 'success')
    } catch (e: any) {
      onNotify(`导出备份失败: ${e.message}`, 'error')
    } finally {
      setBusy('')
    }
  }

  const handleRestore = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return
    if (!window.confirm('恢复备份会覆盖当前数据库、模板和加密密钥，并自动保存一份恢复前快照。确认继续？')) {
      if (fileRef.current) fileRef.current.value = ''
      return
    }
    setBusy('restore')
    try {
      const result = await api.restoreSystemBackup(file)
      onNotify(`备份已恢复（${result.workflow_count} 个流程），请刷新页面查看`, 'success')
    } catch (err: any) {
      onNotify(`恢复备份失败: ${err.message}`, 'error')
    } finally {
      setBusy('')
      if (fileRef.current) fileRef.current.value = ''
    }
  }

  const handleDiagnostics = async () => {
    setBusy('diagnostics')
    try {
      const blob = await api.exportDiagnostics()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `runfold-diagnostics-${new Date().toISOString().slice(0, 10)}.zip`
      a.click()
      URL.revokeObjectURL(url)
      onNotify('诊断包已导出（不含密钥与通知地址）', 'success')
    } catch (e: any) {
      onNotify(`导出诊断包失败: ${e.message}`, 'error')
    } finally {
      setBusy('')
    }
  }

  return (
    <div className="p-4 rounded-xl bg-[#fafafa] border border-[#e4e4e7] space-y-2.5">
      <div className="flex items-center gap-2 text-sm font-semibold text-[#18181b]">
        <Database className="w-4 h-4 text-[#1d4ed8]" /> 数据备份与恢复
      </div>
      <p className="text-xs text-[#71717a] leading-relaxed">
        导出完整数据快照（流程、数据池、运行记录、模板与密钥）；恢复前会自动保留一份当前数据快照，正在运行的任务需先停止。
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="outline" size="sm" disabled={!!busy} onClick={handleBackup}>
          {busy === 'backup' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Download className="w-3.5 h-3.5" />}
          导出数据备份
        </Button>
        <Button variant="outline" size="sm" disabled={!!busy} onClick={() => fileRef.current?.click()}>
          {busy === 'restore' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Upload className="w-3.5 h-3.5" />}
          从备份恢复
        </Button>
        <Button variant="outline" size="sm" disabled={!!busy} onClick={handleDiagnostics}>
          {busy === 'diagnostics' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Download className="w-3.5 h-3.5" />}
          导出诊断包
        </Button>
        <input ref={fileRef} type="file" accept=".zip,application/zip" className="hidden" onChange={handleRestore} />
      </div>
    </div>
  )
}

function RelaySettings({ cfg, baseline, saving, change }: {
  cfg: GlobalConfig
  baseline: GlobalConfig | null
  saving: boolean
  change: (cfg: GlobalConfig) => void
}) {
  const [status, setStatus] = useState<MobileInfo['relay']>()
  const [error, setError] = useState('')
  const [retrying, setRetrying] = useState(false)
  const newDevice = !!baseline?.device_id && !cfg.device_id
  const edited = newDevice || cfg.cloud_relay_url !== baseline?.cloud_relay_url || cfg.cloud_relay_secret !== baseline?.cloud_relay_secret
  useEffect(() => {
    if (saving || retrying) return
    const ctrl = new AbortController()
    let timer: number
    async function refresh() {
      try {
        const next = await api.relayStatus(ctrl.signal)
        if (ctrl.signal.aborted) return
        setStatus(next)
        setError('')
      } catch {
        if (!ctrl.signal.aborted) setError('无法读取云中继状态')
      }
      if (!ctrl.signal.aborted) timer = window.setTimeout(refresh, 2500)
    }
    void refresh()
    return () => { ctrl.abort(); clearTimeout(timer) }
  }, [saving, retrying])

  async function reconnect() {
    setRetrying(true)
    try {
      setStatus(await api.relayConnect())
      setError('')
    } catch (e: any) {
      setError(e.message)
    } finally {
      setRetrying(false)
    }
  }

  const problem = error || status?.error
  const message = newDevice ? '保存后将按新设备注册' : edited ? '保存后将使用新配置连接' : saving || retrying ? '正在更新连接…'
    : problem || (status?.connected ? '已连接' : status?.running ? '正在连接…'
      : !status ? '正在读取状态…' : status.relay_url ? '尚未连接' : '未配置中继地址')
  return (
    <div className="space-y-2.5 rounded-xl border border-[#e4e4e7] p-3.5 text-xs">
      <div className="flex items-center justify-between gap-2">
        <strong>云中继</strong>
        {cfg.device_id && <Badge variant="outline" className="font-mono">设备码 {cfg.device_id}</Badge>}
      </div>
      <div className="flex items-center justify-between gap-2">
        <span role="status" className={edited ? 'text-slate-500' : problem ? 'text-red-600' : status?.connected ? 'text-green-700' : 'text-slate-600'}>{message}</span>
        {!status?.connected && <Button variant="outline" size="xs" disabled={edited || saving || retrying || !status?.relay_url}
          onClick={reconnect}><RefreshCw size={13} />重新连接</Button>}
      </div>
      {(newDevice || (status?.device_token_mismatch && status.device_id === cfg.device_id && !edited)) && (
        <div className="space-y-1 rounded-lg bg-amber-50 p-2.5 text-amber-900">
          <p>若无法恢复原凭证，可按新设备注册。手机需重新扫码，原设备的套餐不会自动迁移。</p>
          <button type="button" className="font-medium underline" disabled={saving || retrying}
            onClick={() => change({ ...cfg, device_id: newDevice ? baseline?.device_id : '' })}>
            {newDevice ? '保留原设备码' : '按新设备注册'}
          </button>
        </div>
      )}
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
        <label>
          <span className="af-label">中继地址</span>
          <input className="af-input font-mono text-xs" aria-label="中继地址" autoComplete="off"
            value={cfg.cloud_relay_url || ''}
            onChange={e => change({ ...cfg, cloud_relay_url: e.target.value })}
            placeholder={status?.official_available ? '留空使用内置节点' : 'wss://域名/ws/device'} />
        </label>
        <label>
          <span className="af-label">中继密钥</span>
          <input type="password" className="af-input font-mono text-xs" aria-label="中继密钥" autoComplete="off"
            value={cfg.cloud_relay_secret || ''}
            onFocus={e => e.target.select()}
            onChange={e => change({ ...cfg, cloud_relay_secret: e.target.value })}
            placeholder="节点的客户端密钥" />
        </label>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2 text-[#52525b]">
        <span>{status?.official_available ? '两项留空使用内置中继。' : '连接自建中继需填写地址。'}更换节点时请重新填写密钥。</span>
        <button type="button" className="text-blue-600 disabled:text-slate-400" disabled={saving || !(cfg.cloud_relay_url || cfg.cloud_relay_secret)}
          onClick={() => change({ ...cfg, cloud_relay_url: '', cloud_relay_secret: '' })}>清空中继配置</button>
      </div>
    </div>
  )
}

export const SettingsModal: React.FC<Props> = ({
  open,
  initialSection = 'general',
  updateInfo,
  onCheckUpdate,
  onClose,
  onNotify,
}) => {
  const [section, setSection] = useState<SettingsSection>(initialSection)
  const [query, setQuery] = useState('')

  const [vars, setVars] = useState<VariableItem[]>([])
  const [memories, setMemories] = useState<AssistantMemory[]>([])
  const [memKey, setMemKey] = useState('')
  const [memContent, setMemContent] = useState('')
  const [newKey, setNewKey] = useState('')
  const [newVal, setNewVal] = useState('')
  const [newDesc, setNewDesc] = useState('')
  const [newSecret, setNewSecret] = useState(false)

  const [cfg, setCfg] = useState<GlobalConfig | null>(null)
  const [baseline, setBaseline] = useState<GlobalConfig | null>(null)
  const [discard, setDiscard] = useState(false)
  const [loading, setLoading] = useState(false)
  const [loadError, setLoadError] = useState('')
  const [saving, setSaving] = useState(false)
  const [testingAI, setTestingAI] = useState(false)
  const [envInfo, setEnvInfo] = useState<EnvCheckResult | null>(null)
  const [envLoading, setEnvLoading] = useState(false)
  const [aiUsage, setAiUsage] = useState<AiUsageStatus | null>(null)

  // Software update live download progress
  const [checkingUpdate, setCheckingUpdate] = useState(false)
  const [prog, setProg] = useState<UpdateDownloadProgress | null>(null)
  const [upgrading, setUpgrading] = useState(false)

  useEffect(() => {
    if (open) {
      setSection(initialSection)
      setQuery('')
      setDiscard(false)
      setNewKey('')
      setNewVal('')
      setNewDesc('')
      setNewSecret(false)
    }
  }, [open, initialSection])

  const [reload, setReload] = useState(0)
  useEffect(() => {
    if (!open) return
    let current = true
    setLoading(true)
    setLoadError('')
    setCfg(null)
    setBaseline(null)
    setVars([])
    setEnvInfo(null)
    api.getConfig().then(config => {
      if (!current) return
      setCfg(config)
      setBaseline(config)
    }).catch(e => current && setLoadError(e.message)).finally(() => current && setLoading(false))
    api.listVariables().then(rows => current && setVars(rows)).catch(e => current && onNotify(e.message, 'error'))
    api.listMemories().then(rows => current && setMemories(rows)).catch(() => {})
    api.envCheck().then(env => current && setEnvInfo(env)).catch(() => {})
    setAiUsage(null)
    api.getAiUsage().then(usage => current && setAiUsage(usage)).catch(() => {})
    return () => { current = false }
  }, [open, reload])

  useEffect(() => {
    if (!prog || !['downloading', 'verifying', 'launching'].includes(prog.status)) return
    const timer = setInterval(() => {
      api
        .updateProgress()
        .then((p) => {
          setProg(p)
          if (p.status === 'error' || p.status === 'idle') setUpgrading(false)
        })
        .catch(() => {})
    }, 550)
    return () => clearInterval(timer)
  }, [prog?.status])

  const visibleSections = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return SECTIONS
    return SECTIONS.filter((s) => s.label.toLowerCase().includes(q) || s.keywords.includes(q))
  }, [query])

  if (!open) return null

  const refreshEnv = async () => {
    setEnvLoading(true)
    try {
      setEnvInfo(await api.envCheck())
    } catch (error: any) {
      onNotify(error.message, 'error')
    } finally {
      setEnvLoading(false)
    }
  }

  const toggleAutostart = async (next: boolean) => {
    try {
      const res = await api.setAutostart(next)
      onNotify(res.enabled ? '已开启开机托盘静默自启' : '已关闭开机自启', 'success')
      await refreshEnv()
    } catch (e: any) {
      onNotify(e.message, 'error')
    }
  }

  const allowFirewall = async () => {
    try {
      const res = await api.allowLanFirewall()
      onNotify(res.detail, res.ok ? 'success' : 'warn')
    } catch (e: any) {
      onNotify(e.message, 'error')
    }
  }

  const addVar = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!newKey.trim()) return
    try {
      await api.upsertVariable({ key: newKey.trim(), value: newVal, description: newDesc, is_secret: newSecret })
      setNewKey('')
      setNewVal('')
      setNewDesc('')
      setVars(await api.listVariables())
      onNotify(`已保存${newSecret ? '加密凭据' : '全局变量'}：${newKey}`, 'success')
    } catch (err: any) {
      onNotify(err.message, 'error')
    }
  }

  const saveGlobalCfg = async () => {
    if (!cfg || saving) return false
    setSaving(true)
    try {
      const saved = await api.saveConfig(cfg)
      setCfg(current => current === cfg ? saved : current)
      setBaseline(saved)
      onNotify(tr('系统设置已保存', 'Settings saved'), 'success')
      return true
    } catch (e: any) {
      onNotify(e.message, 'error')
    } finally {
      setSaving(false)
    }
  }

  const testAI = async () => {
    if (!cfg) return
    if (!(await saveGlobalCfg())) return
    setTestingAI(true)
    try {
      const res = await api.testAI()
      if (res.ok) {
        const toolBadge = res.supports_tools ? ' · 支持 Tool Calling（架构师/自主代理就绪）' : ' · 仅基础对话（建议换用支持工具调用的模型）'
        onNotify(`大模型连通成功！返回：${res.reply}${toolBadge}`, res.supports_tools ? 'success' : 'warn')
      }
      else onNotify(`连通失败: ${res.error}`, 'error')
    } catch (e: any) {
      onNotify(e.message, 'error')
    } finally {
      setTestingAI(false)
    }
  }

  const startUpgrade = async () => {
    if (!updateInfo?.download_url) return
    setUpgrading(true)
    try {
      const p = await api.startUpdateInstall({
        download_url: updateInfo.download_url,
        filename: updateInfo.filename,
        sha256: updateInfo.sha256,
        auto_launch: true,
      })
      setProg(p)
    } catch (e: any) {
      setProg({
        status: 'error',
        percent: 0,
        downloaded_bytes: 0,
        total_bytes: 0,
        filename: updateInfo.filename || '',
        installer_path: '',
        message: '下载启动失败',
        error: e?.message || '未知错误',
      })
      setUpgrading(false)
    }
  }

  const activeSecMeta = SECTIONS.find(s => s.id === section) || SECTIONS[0]
  const dirty = JSON.stringify(baseline) !== JSON.stringify(cfg)
  const unfinished = !!(newKey || newVal || newDesc)
  const requestClose = () => {
    if (upgrading || saving) return
    if (dirty || unfinished) setDiscard(true)
    else onClose()
  }
  const selectSection = (id: SettingsSection) => {
    setSection(id)
    setQuery('')
    setDiscard(false)
  }

  return (
    <Dialog.Root open={open} onOpenChange={next => { if (!next) requestClose() }}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[68] bg-slate-950/35 backdrop-blur-[3px]" />
        <Dialog.Content className="settings-shell" aria-describedby={undefined}
          onOpenAutoFocus={e => {e.preventDefault(); e.currentTarget instanceof HTMLElement && e.currentTarget.focus()}}
          onEscapeKeyDown={e => {
            if (discard || query) {e.preventDefault(); setDiscard(false); setQuery('')}
          }}>
          <aside className="settings-sidebar">
            <Dialog.Title className="flex items-center gap-2 px-2 py-1 font-semibold text-[16px] text-slate-900">
              <Sliders size={17} className="text-blue-600"/>{tr('系统设置', 'Settings')}
            </Dialog.Title>
            <div className="relative mx-1 mt-4 mb-5">
              <Search size={14} className="absolute left-2.5 top-2.5 text-slate-400"/>
              <input aria-label={tr('搜索设置', 'Search settings')} placeholder={tr('搜索设置', 'Search settings')} type="search" value={query}
                onChange={e => setQuery(e.target.value)}
                onKeyDown={e => {if(e.key==='Enter' && visibleSections[0]) selectSection(visibleSections[0].id)}}
                className="w-full border border-slate-200 rounded-lg pl-8 pr-2 h-[34px] bg-white text-xs focus:outline-blue-500"/>
            </div>
            <nav aria-label="设置目录" className="space-y-1">
              {visibleSections.map(({id,label,icon:Icon}) =>
                <button key={id} onClick={() => selectSection(id)} aria-current={section === id ? 'page' : undefined}
                  className="settings-item">
                  <Icon className="size-4"/>{label}
                  {id === 'updates' && updateInfo?.has_update && <span className="ml-auto size-2 rounded-full bg-blue-500"/>}
                </button>)}
              {!visibleSections.length && <p className="p-2 text-xs text-slate-500">没有匹配的设置</p>}
            </nav>
          </aside>
          <div className="min-h-0 min-w-0 flex flex-1 flex-col">
            <header className="flex justify-between items-center gap-2 px-4 sm:px-6 py-4 border-b border-slate-100">
              <h2 className="hidden md:block text-[17px] font-semibold tracking-tight">{activeSecMeta.label}</h2>
              <select className="md:hidden bg-slate-50 rounded-lg p-2 font-semibold text-sm" aria-label={tr('设置分区', 'Settings section')}
                value={section} onChange={e => selectSection(e.target.value as SettingsSection)}>
                {SECTIONS.map(s => <option key={s.id} value={s.id}>{s.label}</option>)}
              </select>
              <button type="button" aria-label={tr('关闭设置', 'Close settings')} disabled={upgrading || saving} onClick={requestClose}
                className="p-1.5 rounded-lg text-slate-500 hover:bg-slate-100"><X size={17}/></button>
            </header>
            <div key={section} className="settings-pane flex-1 min-h-0 overflow-y-auto px-4 sm:px-6 py-5 space-y-5">
              {section !== 'updates' && section !== 'vault' && (loading ?
                <p role="status" className="text-xs text-slate-500">正在读取设置…</p> :
                loadError && <p role="alert" className="text-xs text-red-600">{loadError} <button onClick={() => setReload(v => v+1)}>重试</button></p>)}
              {/* Execution and device */}
              {section === 'general' && (
                <>
                  {cfg && (
                    <div className="space-y-3.5">
                      <div className="text-[13.5px] font-semibold text-[#18181b]">执行引擎</div>
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                        <div>
                          <label className="af-label">全局紧急停止热键</label>
                          <input
                            className="af-input font-mono text-xs"
                            value={cfg.emergency_stop_hotkey}
                            onChange={(e) => setCfg({ ...cfg, emergency_stop_hotkey: e.target.value })}
                          />
                        </div>
                        <div>
                          <label className="af-label">后台并发上限</label>
                          <input
                            type="number"
                            min={1}
                            max={16}
                            className="af-input font-mono text-xs"
                            value={cfg.max_background_workers ?? 4}
                            onChange={(e) => setCfg({ ...cfg, max_background_workers: Number(e.target.value) })}
                          />
                        </div>
                      </div>
                      <div>
                        <label className="af-label">浏览器调试地址（CDP）</label>
                        <input
                          className="af-input font-mono text-xs"
                          value={cfg.default_cdp_url}
                          onChange={(e) => setCfg({ ...cfg, default_cdp_url: e.target.value })}
                        />
                      </div>
                    </div>
                  )}
                  {!envInfo && !loading && <Button variant="outline" size="sm" onClick={refreshEnv} disabled={envLoading}>检查本机环境</Button>}
                  {envInfo && (
                    <div className="space-y-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div>
                          <div className="text-[13.5px] font-semibold text-[#18181b]">本机环境</div>
                          <div className="text-xs text-[#71717a] mt-0.5">{envInfo.checks.filter(c => c.ok).length} / {envInfo.checks.length} 项通过</div>
                        </div>
                        <div className="flex items-center gap-1.5">
                          <Button variant="outline" size="xs" onClick={allowFirewall}>
                            <Flame className="w-3.5 h-3.5 text-[#d97706]" /> 放行局域网端口
                          </Button>
                          <Button variant="ghost" size="xs" onClick={refreshEnv} disabled={envLoading}>
                            <RefreshCw className={cn('w-3.5 h-3.5', envLoading && 'animate-spin')} /> 刷新
                          </Button>
                        </div>
                      </div>

                      <div className="p-3.5 rounded-xl bg-[#fafafa] border border-[#e4e4e7] flex items-center justify-between gap-3">
                        <div className="flex items-center gap-2.5">
                          <Power className={cn('w-4 h-4', envInfo.autostart_enabled ? 'text-[#16a34a]' : 'text-[#71717a]')} />
                          <div>
                            <div className="text-xs font-medium text-[#18181b]">开机时启动</div>
                            <div className="text-[11px] text-[#71717a]">在系统托盘恢复定时任务与远程连接</div>
                          </div>
                        </div>
                        <Switch checked={!!envInfo.autostart_enabled} onCheckedChange={toggleAutostart} />
                      </div>

                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                        {envInfo.checks.map((c) => (
                          <div
                            key={c.key}
                            className={cn(
                              'rounded-xl border px-3 py-2.5 text-xs flex items-start gap-2.5',
                              c.ok ? 'border-slate-200' : 'bg-amber-50 border-amber-200'
                            )}
                          >
                            {c.ok ? (
                              <CheckCircle2 className="w-4 h-4 text-[#16a34a] shrink-0 mt-0.5" />
                            ) : (
                              <AlertTriangle className="w-4 h-4 text-[#d97706] shrink-0 mt-0.5" />
                            )}
                            <div className="min-w-0">
                              <div className="font-medium text-[#18181b]">{c.label}</div>
                              <div className="text-[11px] text-[#52525b] mt-0.5 leading-snug">{c.detail}</div>
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                </>
              )}

              {/* SECTION 2: Mobile Network & Push */}
              {section === 'network' && cfg && (
                <div className="space-y-4">
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div>
                      <label className="af-label">设备名称</label>
                      <input
                        className="af-input text-xs"
                        value={cfg.device_name || ''}
                        onChange={(e) => setCfg({ ...cfg, device_name: e.target.value })}
                        placeholder="留空使用本机名称"
                      />
                    </div>
                    <div>
                      <label className="af-label">访问验证码 / PIN（留空自动生成）</label>
                      <input
                        className="af-input font-mono text-xs"
                        type="password" autoComplete="off" value={cfg.mobile_pin || ''}
                        onChange={(e) => setCfg({ ...cfg, mobile_pin: e.target.value })}
                        placeholder="6 位数字验证码"
                      />
                    </div>
                  </div>

                  {/* Custom Device Logo & Remote Multiplayer Cursor Color */}
                  <div className="rounded-xl border border-[#e4e4e7] bg-[#fafafa] p-3.5 space-y-3">
                    <div className="flex items-center justify-between gap-2 flex-wrap">
                      <div>
                        <div className="text-xs font-semibold text-[#18181b]">{tr('设备标识与远程光标样式', 'Device identity & remote cursor')}</div>
                        <div className="text-[11px] text-[#71717a]">
                          {tr('远程连接其他电脑或手机时，对方画面将按此 Logo 与配色渲染你的专属光标', 'Shown on remote screens as your colored multiplayer cursor and badge')}
                        </div>
                      </div>
                      {cfg.connect_code && (
                        <Badge variant="outline" className="font-mono text-[11px] bg-white">
                          {tr('识别码', 'ID')} {formatConnectCode(cfg.connect_code)}
                        </Badge>
                      )}
                    </div>

                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                      <div className="space-y-1.5">
                        <span className="af-label">{tr('本机 Logo 图标', 'Device logo')}</span>
                        <div className="flex flex-wrap gap-1.5">
                          {DEVICE_LOGO_PRESETS.map((preset) => {
                            const active = (cfg.device_logo || 'fold') === preset.id
                            const accent = cfg.device_color || '#365ce5'
                            return (
                              <button
                                key={preset.id}
                                type="button"
                                aria-label={preset.label}
                                aria-pressed={active}
                                onClick={() => setCfg({ ...cfg, device_logo: preset.id })}
                                className={cn(
                                  'h-8 px-2 rounded-lg border text-[11px] inline-flex items-center gap-1.5 transition',
                                  active
                                    ? 'bg-white border-[#365ce5] text-[#18181b] shadow-sm font-medium'
                                    : 'bg-white/70 border-[#e4e4e7] text-[#52525b] hover:border-[#cbd5e1]',
                                )}
                              >
                                <DeviceLogoGlyph logo={preset.id} size={13} color={active ? accent : '#52525b'} />
                                <span>{preset.label}</span>
                              </button>
                            )
                          })}
                        </div>
                      </div>

                      <div className="space-y-1.5">
                        <span className="af-label">{tr('专属主题与光标配色', 'Theme & cursor color')}</span>
                        <div className="flex flex-wrap items-center gap-1.5">
                          {DEVICE_COLOR_PRESETS.map((c) => {
                            const active = (cfg.device_color || '#365ce5').toLowerCase() === c.hex
                            return (
                              <button
                                key={c.hex}
                                type="button"
                                aria-label={c.name}
                                aria-pressed={active}
                                title={c.name}
                                onClick={() => setCfg({ ...cfg, device_color: c.hex })}
                                className={cn(
                                  'size-6 rounded-full transition-transform border-2',
                                  active ? 'scale-110 border-slate-900 shadow-sm' : 'border-white shadow-xs hover:scale-105',
                                )}
                                style={{ backgroundColor: c.hex }}
                              />
                            )
                          })}
                          <label className="inline-flex items-center gap-1 ml-1 px-2 h-7 rounded-lg border border-[#e4e4e7] bg-white text-[11px] font-mono text-[#52525b] cursor-pointer">
                            <input
                              type="color"
                              aria-label={tr('自定义颜色', 'Custom color')}
                              className="size-4 border-0 p-0 bg-transparent cursor-pointer"
                              value={/^#[0-9a-f]{6}$/i.test(cfg.device_color || '') ? cfg.device_color : '#365ce5'}
                              onChange={(e) => setCfg({ ...cfg, device_color: e.target.value.toLowerCase() })}
                            />
                            <span>{(cfg.device_color || '#365ce5').toUpperCase()}</span>
                          </label>
                        </div>
                      </div>
                    </div>

                    {/* Live Remote Cursor Preview */}
                    <div className="relative h-16 rounded-lg border border-dashed border-[#cbd5e1] bg-white overflow-hidden flex items-center px-3">
                      <span className="text-[11px] text-[#94a3b8] select-none">{tr('远端实时光标预览', 'Live remote cursor preview')}</span>
                      <RemoteMultiplayerCursor
                        cursor={{
                          id: 'preview',
                          label: cfg.device_name?.trim() || tr('本机工作站', 'This Workstation'),
                          color: cfg.device_color || '#365ce5',
                          logo: cfg.device_logo || 'fold',
                          x: 0.56,
                          y: 0.18,
                          clicking: false,
                        }}
                      />
                    </div>
                  </div>

                  <RelaySettings cfg={cfg} baseline={baseline} saving={saving} change={setCfg} />

                  <div className="pt-3 border-t border-[#f4f4f5] space-y-3">
                    <div className="text-xs font-semibold text-[#18181b]">审批通知</div>
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                      <div>
                        <label className="af-label">通道类型</label>
                        <SimpleSelect
                          className="h-9 text-xs"
                          value={cfg.notify_webhook_type || 'generic'}
                          onValueChange={(v) => setCfg({ ...cfg, notify_webhook_type: v as any })}
                          options={[
                            { value: 'bark', label: 'iOS Bark' },
                            { value: 'feishu', label: '飞书机器人' },
                            { value: 'dingtalk', label: '钉钉机器人' },
                            { value: 'wecom', label: '企业微信' },
                            { value: 'ntfy', label: 'ntfy.sh' },
                            { value: 'generic', label: '通用 Webhook' },
                          ]}
                        />
                      </div>
                      <div className="sm:col-span-2">
                        <label className="af-label">推送地址 URL</label>
                        <input
                          className="af-input font-mono text-xs"
                          type="password" autoComplete="off" value={cfg.notify_webhook_url || ''}
                          onChange={(e) => setCfg({ ...cfg, notify_webhook_url: e.target.value })}
                          placeholder="https://api.day.app/你的Key/"
                        />
                      </div>
                    </div>
                    <label className="flex items-start gap-2 text-xs text-[#3f3f46]">
                      <input
                        type="checkbox"
                        className="mt-0.5"
                        checked={!!cfg.notify_on_run_failure}
                        onChange={(e) => setCfg({ ...cfg, notify_on_run_failure: e.target.checked })}
                      />
                      <span>
                        {tr(
                          '流程执行失败时也通过此 Webhook 推送（定时任务由调度器在重试耗尽后推送，不重复通知）',
                          'Also push manual/webhook workflow failures here (scheduled runs are notified by the scheduler after retries are exhausted).',
                        )}
                      </span>
                    </label>
                  </div>
                </div>
              )}

              {/* SECTION 3: Vault Variables & Secrets */}
              {section === 'vault' && (
                <div className="space-y-4">
                  <p className="text-xs text-[#52525b] leading-relaxed">
                    普通变量在步骤中用 <code className="px-1.5 py-0.5 rounded bg-[#eff6ff] text-[#1d4ed8] font-mono">{'{{变量名}}'}</code> 引用；加密凭据使用 Fernet 加密存储，通过{' '}
                    <code className="px-1.5 py-0.5 rounded bg-[#f0fdf4] text-[#15803d] font-mono">{'{{secret.密钥名}}'}</code> 安全读取。
                  </p>

                  <form onSubmit={addVar} className="space-y-2.5 p-3.5 rounded-xl bg-[#fafafa] border border-[#e4e4e7]">
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                      <input
                        className="af-input font-mono text-xs"
                        placeholder="变量名，如 erp_password"
                        value={newKey}
                        onChange={(e) => setNewKey(e.target.value)}
                        required
                      />
                      <input
                        type={newSecret ? 'password' : 'text'}
                        className="af-input font-mono text-xs"
                        placeholder="变量值"
                        value={newVal}
                        onChange={(e) => setNewVal(e.target.value)}
                        required
                      />
                    </div>
                    <div className="flex items-center justify-between gap-2">
                      <input
                        className="af-input text-xs flex-1"
                        placeholder="备注说明（选填）"
                        value={newDesc}
                        onChange={(e) => setNewDesc(e.target.value)}
                      />
                      <label className="flex items-center gap-2 text-xs text-[#15803d] shrink-0 cursor-pointer px-1">
                        <Switch checked={newSecret} onCheckedChange={setNewSecret} /> 加密存储
                      </label>
                      <Button type="submit" variant="brand" size="sm">
                        <Plus className="w-3.5 h-3.5" /> 添加
                      </Button>
                    </div>
                  </form>

                  <div className="space-y-1.5">
                    {vars.length === 0 ? (
                      <div className="text-xs text-[#a1a1aa] text-center py-8 border border-dashed border-[#e4e4e7] rounded-xl">
                        暂无全局变量或加密凭据
                      </div>
                    ) : (
                      vars.map((v) => {
                        const refExpr = v.is_secret ? `{{secret.${v.key}}}` : `{{${v.key}}}`
                        return (
                          <div
                            key={v.key}
                            className="p-2.5 rounded-xl bg-[#fafafa] border border-[#e4e4e7] flex items-center justify-between gap-3 text-xs"
                          >
                            <div className="min-w-0">
                              <div className="flex items-center gap-1.5">
                                {v.is_secret && <KeyRound className="w-3.5 h-3.5 text-[#16a34a] shrink-0" />}
                                <span className="font-mono font-semibold text-[#1d4ed8]">
                                  {v.is_secret ? `secret.${v.key}` : v.key}
                                </span>
                                <span className="font-mono text-[#52525b] truncate">= {String(v.value)}</span>
                              </div>
                              {v.description && <div className="text-[11px] text-[#71717a] mt-0.5">{v.description}</div>}
                            </div>
                            <div className="flex items-center gap-1 shrink-0">
                              <Button
                                variant="ghost"
                                size="xs"
                                onClick={() => {
                                  navigator.clipboard.writeText(refExpr)
                                  onNotify(`已复制引用 ${refExpr}`, 'success')
                                }}
                              >
                                <Copy className="w-3 h-3" /> 复制引用
                              </Button>
                              <button aria-label={'删除 ' + v.key}
                                onClick={async () => {
                                  if (!window.confirm('删除「' + v.key + '」？引用它的步骤可能无法运行。')) return
                                  try {
                                    await api.deleteVariable(v.key)
                                    setVars(await api.listVariables())
                                  } catch (error: any) { onNotify(error.message, 'error') }
                                }}
                                className="p-1.5 rounded-md text-[#71717a] hover:text-[#dc2626] hover:bg-[#fef2f2]"
                              >
                                <Trash2 className="w-3.5 h-3.5" />
                              </button>
                            </div>
                          </div>
                        )
                      })
                    )}
                  </div>
                </div>
              )}

              {/* SECTION 4: AI Engine */}
              {section === 'ai' && cfg && (
                <div className="space-y-4">
                  <div className="flex items-center justify-between gap-2 flex-wrap">
                    <p className="text-xs text-[#52525b] min-w-0">{tr('选择服务商以填入默认参数', 'Choose a provider to fill in defaults')}</p>
                    <Button variant="outline" size="xs" onClick={testAI} disabled={testingAI || saving}>
                      {testingAI ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <CheckCircle2 className="w-3.5 h-3.5 text-[#16a34a]" />}
                      {tr('保存并测试', 'Save and test')}
                    </Button>
                  </div>

                  <div className="flex flex-wrap gap-1.5">
                    {AI_PRESETS.map((p) => (
                      <button
                        key={p.label}
                        type="button"
                        onClick={() => setCfg({ ...cfg, ai_base_url: p.base, ai_model: p.model, ai_vision_model: p.vision })}
                        className="px-3 py-1 rounded-full border border-[#e4e4e7] bg-[#fafafa] hover:bg-[#eff6ff] hover:border-[#bfdbfe] hover:text-[#1d4ed8] text-xs text-[#3f3f46] transition"
                      >
                        {p.label}
                      </button>
                    ))}
                  </div>

                  <div className="space-y-3">
                    <div>
                      <label className="af-label">API Base URL</label>
                      <input
                        className="af-input font-mono text-xs"
                        value={cfg.ai_base_url}
                        onChange={(e) => setCfg({ ...cfg, ai_base_url: e.target.value })}
                      />
                    </div>
                    <div>
                      <label className="af-label">{tr('API Key（本地加密存储）', 'API key (encrypted locally)')}</label>
                      <input
                        type="password"
                        className="af-input font-mono text-xs"
                        value={cfg.ai_api_key}
                        onFocus={e => e.target.select()}
                        onChange={(e) => setCfg({ ...cfg, ai_api_key: e.target.value })}
                        placeholder="sk-..."
                      />
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                      <div>
                        <label className="af-label">{tr('文本推理模型', 'Text model')}</label>
                        <input
                          className="af-input font-mono text-xs"
                          value={cfg.ai_model}
                          onChange={(e) => setCfg({ ...cfg, ai_model: e.target.value })}
                        />
                      </div>
                      <div>
                        <label className="af-label">{tr('多模态视觉模型', 'Vision model')}</label>
                        <input
                          className="af-input font-mono text-xs"
                          value={cfg.ai_vision_model}
                          onChange={(e) => setCfg({ ...cfg, ai_vision_model: e.target.value })}
                        />
                      </div>
                    </div>
                    <div>
                      <label className="af-label">{tr('快脑路由模型（可选，留空复用主模型）', 'Fast router model (optional)')}</label>
                      <input
                        className="af-input font-mono text-xs"
                        value={cfg.ai_fast_model || ''}
                        onChange={(e) => setCfg({ ...cfg, ai_fast_model: e.target.value })}
                        placeholder={tr('如 gpt-4o-mini / gemini-flash-lite（零配置可留空）', 'e.g. gpt-4o-mini (leave empty to reuse main model)')}
                      />
                    </div>
                    <div>
                      <label className="af-label">{tr('备用降级模型（可选，主模型失败时自动切换）', 'Fallback model (optional, used when the primary model fails)')}</label>
                      <input
                        className="af-input font-mono text-xs"
                        value={cfg.ai_fallback_model || ''}
                        onChange={(e) => setCfg({ ...cfg, ai_fallback_model: e.target.value })}
                        placeholder={tr('如 gpt-4o-mini / deepseek-chat', 'e.g. gpt-4o-mini / deepseek-chat')}
                      />
                    </div>
                    <div className="p-3 rounded-xl bg-[#fafafa] border border-[#e4e4e7] space-y-2.5">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <p className="text-xs font-medium text-[#18181b]">
                          {tr('月度 AI 预算与成本告警', 'Monthly AI budget & cost alerts')}
                        </p>
                        {aiUsage && (
                          <span className="text-[11px] font-mono text-[#3f3f46]">
                            {aiUsage.month} · {aiUsage.total_tokens.toLocaleString()} tokens · ${aiUsage.estimated_cost_usd.toFixed(2)}
                          </span>
                        )}
                      </div>
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                        <div>
                          <label className="af-label">{tr('月度 Token 上限（0 不限）', 'Monthly token cap (0 = off)')}</label>
                          <input
                            type="number" min={0} step={1000} className="af-input font-mono text-xs"
                            value={cfg.ai_monthly_token_budget ?? 0}
                            onChange={(e) => setCfg({ ...cfg, ai_monthly_token_budget: Math.max(0, Math.floor(Number(e.target.value) || 0)) })}
                          />
                        </div>
                        <div>
                          <label className="af-label">{tr('月度费用上限 USD（0 不限）', 'Monthly cost cap USD (0 = off)')}</label>
                          <input
                            type="number" min={0} step="0.01" className="af-input font-mono text-xs"
                            value={cfg.ai_monthly_cost_budget ?? 0}
                            onChange={(e) => setCfg({ ...cfg, ai_monthly_cost_budget: Math.max(0, Number(e.target.value) || 0) })}
                          />
                        </div>
                        <div>
                          <label className="af-label">{tr('输入价格（USD / 百万 tokens）', 'Input price (USD / 1M tokens)')}</label>
                          <input
                            type="number" min={0} step="0.01" className="af-input font-mono text-xs"
                            value={cfg.ai_input_price_per_m ?? 0}
                            onChange={(e) => setCfg({ ...cfg, ai_input_price_per_m: Math.max(0, Number(e.target.value) || 0) })}
                          />
                        </div>
                        <div>
                          <label className="af-label">{tr('输出价格（USD / 百万 tokens）', 'Output price (USD / 1M tokens)')}</label>
                          <input
                            type="number" min={0} step="0.01" className="af-input font-mono text-xs"
                            value={cfg.ai_output_price_per_m ?? 0}
                            onChange={(e) => setCfg({ ...cfg, ai_output_price_per_m: Math.max(0, Number(e.target.value) || 0) })}
                          />
                        </div>
                        <div>
                          <label className="af-label">{tr('提醒阈值（1–100%）', 'Alert threshold (1–100%)')}</label>
                          <input
                            type="number" min={1} max={100} step={1} className="af-input font-mono text-xs"
                            value={cfg.ai_budget_alert_percent ?? 80}
                            onChange={(e) => setCfg({ ...cfg, ai_budget_alert_percent: Math.max(1, Math.min(100, Math.floor(Number(e.target.value) || 80))) })}
                          />
                        </div>
                      </div>
                      <p className="text-[11px] text-[#71717a] leading-relaxed">
                        {tr(
                          '每次模型调用会累计到本月用量；达到提醒阈值时通过全局 Webhook 通知一次，达到上限后自动阻止新的 AI 调用。费用按输入/输出单价估算。',
                          'Every model call updates this month’s usage. Threshold alerts use the global webhook; reaching a cap blocks new AI calls. Costs use the configured per-million prices.',
                        )}
                      </p>
                    </div>
                    <div className="grid grid-cols-1 md:grid-cols-3 gap-3 pt-1">
                      <div className="min-w-0">
                        <label className="af-label">{tr('实时语音通路模式', 'Live Voice engine')}</label>
                        <select
                          className="af-input text-xs w-full min-w-0"
                          value={cfg.ai_realtime_provider || 'pragmatic'}
                          onChange={(e) =>
                            setCfg({
                              ...cfg,
                              ai_realtime_provider: e.target.value as GlobalConfig['ai_realtime_provider'],
                            })
                          }
                        >
                          <option value="hybrid_stream">{tr('混合流式双速引擎（边说边做 · 推荐）', 'Hybrid Stream (Mid-sentence Reflex)')}</option>
                          <option value="pragmatic">{tr('Pragmatic（本地 VAD + 省钱）', 'Pragmatic (Local VAD)')}</option>
                          <option value="modular_stream">{tr('Rust VAD + 独立极速 ASR/TTS', 'Rust VAD + Independent ASR/TTS')}</option>
                          <option value="openai_realtime">{tr('OpenAI Realtime（原生全双工）', 'OpenAI Realtime WS')}</option>
                          <option value="gemini_live">{tr('Gemini Live（多模态双向流）', 'Gemini Live WS')}</option>
                          <option value="local_private">{tr('纯本地离线隐私引擎（Ollama + 本地 ASR）', 'Local Private (Offline)')}</option>
                        </select>
                      </div>
                      <div className="min-w-0">
                        <label className="af-label">{tr('全双工 Live 模型（可选）', 'Realtime model (optional)')}</label>
                        <input
                          className="af-input font-mono text-xs w-full min-w-0"
                          value={cfg.ai_realtime_model || ''}
                          onChange={(e) => setCfg({ ...cfg, ai_realtime_model: e.target.value })}
                          placeholder={tr('如 gpt-realtime / gemini-2.5-flash', 'e.g. gpt-realtime')}
                        />
                      </div>
                      <div className="min-w-0">
                        <label className="af-label">{tr('视觉伴随抽帧 FPS (0~10)', 'Screen stream FPS (0-10)')}</label>
                        <input
                          type="number"
                          min={0}
                          max={10}
                          className="af-input font-mono text-xs w-full min-w-0"
                          value={cfg.ai_realtime_fps ?? 2}
                          onChange={(e) =>
                            setCfg({
                              ...cfg,
                              ai_realtime_fps: Math.max(0, Math.min(10, Number(e.target.value) || 0)),
                            })
                          }
                        />
                      </div>
                    </div>
                  </div>

                  <div className="pt-2 border-t border-[#e4e4e7] space-y-2.5">
                    <div className="flex items-center justify-between">
                      <div>
                        <p className="text-xs font-medium text-[#18181b]">{tr('助手记忆与业务规则', 'Assistant memories & rules')}</p>
                        <p className="text-[11px] text-[#71717a]">{tr('跨对话召回用户偏好与表规则（禁止存密钥）', 'Recalled across chats (never store secrets here)')}</p>
                      </div>
                      <Badge variant="outline" className="text-[11px]">{memories.length}</Badge>
                    </div>
                    <div className="flex flex-col sm:flex-row gap-2">
                      <input
                        className="af-input font-mono text-xs w-full sm:w-32 sm:shrink-0 min-w-0"
                        value={memKey}
                        onChange={(e) => setMemKey(e.target.value)}
                        placeholder={tr('键名如 leads_tbl', 'Key e.g. leads_tbl')}
                      />
                      <div className="flex gap-2 min-w-0 flex-1">
                        <input
                          className="af-input text-xs flex-1 min-w-0"
                          value={memContent}
                          onChange={(e) => setMemContent(e.target.value)}
                          placeholder={tr('规则内容，如：发私信前先在线索表去重', 'Rule, e.g. Deduplicate before messaging')}
                        />
                        <Button
                        type="button"
                        size="xs"
                        variant="outline"
                        disabled={!memKey.trim() || !memContent.trim()}
                        onClick={async () => {
                          try {
                            await api.upsertMemory({ key: memKey.trim(), content: memContent.trim(), kind: 'preference' })
                            setMemKey('')
                            setMemContent('')
                            setMemories(await api.listMemories())
                            onNotify(tr('已保存记忆规则', 'Memory saved'), 'success')
                          } catch (err: any) {
                            onNotify(err.message, 'error')
                          }
                        }}
                      >
                        <Plus className="w-3.5 h-3.5" />
                      </Button>
                      </div>
                    </div>
                    {memories.length > 0 && (
                      <div className="max-h-36 overflow-y-auto space-y-1.5">
                        {memories.map((m) => (
                          <div key={m.id} className="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg bg-[#fafafa] border border-[#e4e4e7] text-xs">
                            <div className="min-w-0 flex-1">
                              <span className="font-mono text-[11px] text-[#2563eb] mr-1.5">{m.key}</span>
                              <span className="text-[#3f3f46] break-all">{m.content}</span>
                            </div>
                            <button
                              type="button"
                              aria-label={tr('删除记忆', 'Delete memory')}
                              className="text-[#a1a1aa] hover:text-[#dc2626] shrink-0"
                              onClick={async () => {
                                await api.deleteMemory(m.id)
                                setMemories(await api.listMemories())
                              }}
                            >
                              <Trash2 className="w-3.5 h-3.5" />
                            </button>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              )}

              {/* SECTION 5: Software Updates & About (moved cleanly out of top bar!) */}
              {section === 'updates' && (
                <div className="space-y-4">
                  <div className="p-4 rounded-xl bg-[#fafafa] border border-[#e4e4e7] flex items-center justify-between gap-3">
                    <div className="space-y-1">
                      <div className="flex items-center gap-2">
                        <span className="text-sm font-semibold text-[#18181b]">Runfold</span>
                        <Badge variant="blue" className="font-mono">v{updateInfo?.current_version || APP_VERSION}</Badge>
                        {updateInfo?.has_update ? (
                          <Badge variant="emerald">发现新版 v{updateInfo.latest_version}</Badge>
                        ) : (
                          <Badge variant="outline">{updateInfo ? '已是最新' : '尚未检查'}</Badge>
                        )}
                      </div>
                      <div className="text-xs text-[#71717a]">
                        Windows 桌面与网页自动化
                      </div>
                    </div>
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={checkingUpdate || upgrading}
                      onClick={async () => {
                        setCheckingUpdate(true)
                        try {
                          await onCheckUpdate(true)
                        } finally {
                          setCheckingUpdate(false)
                        }
                      }}
                    >
                      <RefreshCw className={cn('w-3.5 h-3.5', checkingUpdate && 'animate-spin')} />
                      {checkingUpdate ? '检测中...' : '检查更新'}
                    </Button>
                  </div>

                  {updateInfo?.has_update && (
                    <div className="p-4 rounded-xl border border-[#bfdbfe] bg-[#eff6ff]/50 space-y-3">
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-semibold text-[#1d4ed8]">
                          新版本 v{updateInfo.latest_version} 更新内容
                          {updateInfo.size_bytes ? ` · ${fmtSize(updateInfo.size_bytes)}` : ''}
                        </span>
                        {updateInfo.download_url && (
                          <Button variant="brand" size="sm" disabled={upgrading} onClick={startUpgrade}>
                            <Download className="w-3.5 h-3.5" />
                            {upgrading ? '升级处理中...' : '一键下载并安装升级'}
                          </Button>
                        )}
                      </div>
                      <pre className="text-xs text-[#27272a] whitespace-pre-wrap font-sans leading-relaxed bg-white p-3 rounded-lg border border-[#e4e4e7] max-h-40 overflow-y-auto m-0">
                        {updateInfo.release_notes?.trim() || '包含录制能力优化、稳定性改进与问题修复。'}
                      </pre>
                    </div>
                  )}

                  {prog && prog.status !== 'idle' && (
                    <div className="rounded-xl bg-[#fafafa] border border-[#e4e4e7] p-3.5 space-y-2">
                      <div className="flex items-center justify-between text-xs">
                        <span className={prog.status === 'error' ? 'text-[#dc2626]' : 'text-[#1d4ed8]'}>
                          {prog.message || prog.status}
                        </span>
                        <span className="font-mono text-[#71717a] tabular-nums">{prog.percent}%</span>
                      </div>
                      <div className="h-1.5 rounded-full bg-[#e4e4e7] overflow-hidden">
                        <div
                          className={cn('h-full transition-all duration-300', prog.status === 'error' ? 'bg-[#dc2626]' : 'bg-[#1a73e8]')}
                          style={{ width: `${Math.max(4, Math.min(100, prog.percent || 0))}%` }}
                        />
                      </div>
                      {prog.error && <div className="text-[11px] text-[#dc2626]">{prog.error}</div>}
                    </div>
                  )}

                  <DataBackupPanel onNotify={onNotify} />

                  <div className="flex items-start gap-2.5 rounded-xl bg-[#f0fdf4] border border-[#bbf7d0] px-3.5 py-2.5 text-xs text-[#15803d]">
                    <ShieldCheck className="w-4 h-4 text-[#16a34a] shrink-0 mt-0.5" />
                    <div>
                      你的全部流程、数据池与加密凭据独立存放在数据目录（<span className="font-mono">{updateInfo?.data_dir || '本地 data 目录'}</span>），升级覆盖安装不会丢失任何数据。
                    </div>
                  </div>

                  <div className="flex items-center gap-3 text-xs pt-1">
                    <a
                      href={updateInfo?.release_page || RELEASES_PAGE_URL}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1 text-[#1d4ed8] hover:underline"
                    >
                      <ExternalLink className="w-3.5 h-3.5" /> 前往 GitHub Releases 手动下载
                    </a>
                    <a
                      href="https://runfold.top"
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1 text-[#52525b] hover:text-[#18181b] hover:underline"
                    >
                      <ExternalLink className="w-3.5 h-3.5" /> 访问官方网站
                    </a>
                  </div>
                </div>
              )}
            </div>

            <footer className="flex items-center flex-wrap justify-end gap-2 border-t border-slate-200 px-4 sm:px-6 py-3">
              {discard ? <>
                <span role="alert" className="mr-auto text-xs text-amber-700">放弃未保存的内容？</span>
                <Button variant="outline" size="sm" onClick={() => setDiscard(false)}>{tr('继续编辑', 'Keep editing')}</Button>
                <Button variant="outline" size="sm" className="text-red-600" onClick={onClose}>{tr('放弃更改', 'Discard changes')}</Button>
              </> : <>
                <span role="status" className="mr-auto text-xs text-slate-500">
                  {dirty ? tr('更改尚未保存', 'Unsaved changes') : unfinished ? '变量尚未添加' : section === 'vault' ? '变量操作即时生效' : ''}
                </span>
                <Button variant="outline" size="sm" disabled={upgrading || saving} onClick={requestClose}>{tr('关闭', 'Close')}</Button>
                {(dirty || !['updates','vault'].includes(section)) &&
                  <Button variant="brand" size="sm" disabled={saving || !dirty || upgrading} onClick={() => saveGlobalCfg()}>
                    {saving ? <Loader2 size={14} className="animate-spin"/> : <Save size={14}/>}{tr('保存更改','Save changes')}
                  </Button>}
              </>}
            </footer>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
