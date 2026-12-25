import { t as tr } from '../locale'
import * as Dialog from '@radix-ui/react-dialog'
import React, { useEffect, useMemo, useState } from 'react'
import { Loader2, Save, Search, Sliders, X } from 'lucide-react'
import { api } from '../api/client'
import type {
  AiUsageStatus,
  AssistantMemory,
  EnvCheckResult,
  GlobalConfig,
  UpdateCheckResult,
  UpdateDownloadProgress,
  VariableItem,
} from '../types'
import { Button } from './ui/button'
import { SECTIONS, type SettingsSection } from './settingsSections'
import { GeneralSection } from './Settings/GeneralSection'
import { NetworkSection } from './Settings/NetworkSection'
import { VaultSection } from './Settings/VaultSection'
import { AiSection } from './Settings/AiSection'
import { UpdatesSection } from './Settings/UpdatesSection'

interface Props {
  open: boolean
  initialSection?: SettingsSection
  updateInfo: UpdateCheckResult | null
  onCheckUpdate: (force?: boolean) => Promise<void>
  onClose: () => void
  onNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void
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
    api
      .getConfig()
      .then((config) => {
        if (!current) return
        setCfg(config)
        setBaseline(config)
      })
      .catch((e) => current && setLoadError(e.message))
      .finally(() => current && setLoading(false))
    api.listVariables().then((rows) => current && setVars(rows)).catch((e) => current && onNotify(e.message, 'error'))
    api.listMemories().then((rows) => current && setMemories(rows)).catch(() => {})
    api.envCheck().then((env) => current && setEnvInfo(env)).catch(() => {})
    setAiUsage(null)
    api.getAiUsage().then((usage) => current && setAiUsage(usage)).catch(() => {})
    return () => {
      current = false
    }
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
      setCfg((current) => (current === cfg ? saved : current))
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
        const toolBadge = res.supports_tools
          ? ' · 支持 Tool Calling（架构师/自主代理就绪）'
          : ' · 仅基础对话（建议换用支持工具调用的模型）'
        onNotify(`大模型连通成功！返回：${res.reply}${toolBadge}`, res.supports_tools ? 'success' : 'warn')
      } else onNotify(`连通失败: ${res.error}`, 'error')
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

  const handleCheckUpdate = async () => {
    setCheckingUpdate(true)
    try {
      await onCheckUpdate(true)
    } finally {
      setCheckingUpdate(false)
    }
  }

  const activeSecMeta = SECTIONS.find((s) => s.id === section) || SECTIONS[0]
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
    <Dialog.Root open={open} onOpenChange={(next) => { if (!next) requestClose() }}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[68] bg-slate-950/35 backdrop-blur-[3px]" />
        <Dialog.Content
          className="settings-shell"
          aria-describedby={undefined}
          onOpenAutoFocus={(e) => {
            e.preventDefault()
            if (e.currentTarget instanceof HTMLElement) e.currentTarget.focus()
          }}
          onEscapeKeyDown={(e) => {
            if (discard || query) {
              e.preventDefault()
              setDiscard(false)
              setQuery('')
            }
          }}
        >
          <aside className="settings-sidebar">
            <Dialog.Title className="flex items-center gap-2 px-2 py-1 font-semibold text-[16px] text-slate-900">
              <Sliders size={17} className="text-blue-600" />
              {tr('系统设置', 'Settings')}
            </Dialog.Title>
            <div className="relative mx-1 mt-4 mb-5">
              <Search size={14} className="absolute left-2.5 top-2.5 text-slate-400" />
              <input
                aria-label={tr('搜索设置', 'Search settings')}
                placeholder={tr('搜索设置', 'Search settings')}
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && visibleSections[0]) selectSection(visibleSections[0].id)
                }}
                className="w-full border border-slate-200 rounded-lg pl-8 pr-2 h-[34px] bg-white text-xs focus:outline-blue-500"
              />
            </div>
            <nav aria-label="设置目录" className="space-y-1">
              {visibleSections.map(({ id, label, icon: Icon }) => (
                <button
                  key={id}
                  onClick={() => selectSection(id)}
                  aria-current={section === id ? 'page' : undefined}
                  className="settings-item"
                >
                  <Icon className="size-4" />
                  {label}
                  {id === 'updates' && updateInfo?.has_update && (
                    <span className="ml-auto size-2 rounded-full bg-blue-500" />
                  )}
                </button>
              ))}
              {!visibleSections.length && <p className="p-2 text-xs text-slate-500">没有匹配的设置</p>}
            </nav>
          </aside>

          <div className="min-h-0 min-w-0 flex flex-1 flex-col">
            <header className="flex justify-between items-center gap-2 px-4 sm:px-6 py-4 border-b border-slate-100">
              <h2 className="hidden md:block text-[17px] font-semibold tracking-tight">{activeSecMeta.label}</h2>
              <select
                className="md:hidden bg-slate-50 rounded-lg p-2 font-semibold text-sm"
                aria-label={tr('设置分区', 'Settings section')}
                value={section}
                onChange={(e) => selectSection(e.target.value as SettingsSection)}
              >
                {SECTIONS.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.label}
                  </option>
                ))}
              </select>
              <button
                type="button"
                aria-label={tr('关闭设置', 'Close settings')}
                disabled={upgrading || saving}
                onClick={requestClose}
                className="p-1.5 rounded-lg text-slate-500 hover:bg-slate-100"
              >
                <X size={17} />
              </button>
            </header>

            <div key={section} className="settings-pane flex-1 min-h-0 overflow-y-auto px-4 sm:px-6 py-5 space-y-5">
              {section !== 'updates' &&
                section !== 'vault' &&
                (loading ? (
                  <p role="status" className="text-xs text-slate-500">正在读取设置…</p>
                ) : (
                  loadError && (
                    <p role="alert" className="text-xs text-red-600">
                      {loadError} <button onClick={() => setReload((v) => v + 1)}>重试</button>
                    </p>
                  )
                ))}

              {section === 'general' && (
                <GeneralSection
                  cfg={cfg}
                  setCfg={setCfg}
                  envInfo={envInfo}
                  envLoading={envLoading}
                  loading={loading}
                  onRefreshEnv={refreshEnv}
                  onToggleAutostart={toggleAutostart}
                  onAllowFirewall={allowFirewall}
                />
              )}

              {section === 'network' && cfg && (
                <NetworkSection cfg={cfg} baseline={baseline} saving={saving} setCfg={setCfg} />
              )}

              {section === 'vault' && (
                <VaultSection
                  vars={vars}
                  setVars={setVars}
                  newKey={newKey}
                  setNewKey={setNewKey}
                  newVal={newVal}
                  setNewVal={setNewVal}
                  newDesc={newDesc}
                  setNewDesc={setNewDesc}
                  newSecret={newSecret}
                  setNewSecret={setNewSecret}
                  onAddVar={addVar}
                  onNotify={onNotify}
                />
              )}

              {section === 'ai' && cfg && (
                <AiSection
                  cfg={cfg}
                  setCfg={setCfg}
                  aiUsage={aiUsage}
                  memories={memories}
                  setMemories={setMemories}
                  saving={saving}
                  testingAI={testingAI}
                  onTestAI={testAI}
                  onNotify={onNotify}
                />
              )}

              {section === 'updates' && (
                <UpdatesSection
                  updateInfo={updateInfo}
                  checkingUpdate={checkingUpdate}
                  upgrading={upgrading}
                  prog={prog}
                  onCheckUpdate={handleCheckUpdate}
                  onStartUpgrade={startUpgrade}
                  onNotify={onNotify}
                />
              )}
            </div>

            <footer className="flex items-center flex-wrap justify-end gap-2 border-t border-slate-200 px-4 sm:px-6 py-3">
              {discard ? (
                <>
                  <span role="alert" className="mr-auto text-xs text-amber-700">放弃未保存的内容？</span>
                  <Button variant="outline" size="sm" onClick={() => setDiscard(false)}>
                    {tr('继续编辑', 'Keep editing')}
                  </Button>
                  <Button variant="outline" size="sm" className="text-red-600" onClick={onClose}>
                    {tr('放弃更改', 'Discard changes')}
                  </Button>
                </>
              ) : (
                <>
                  <span role="status" className="mr-auto text-xs text-slate-500">
                    {dirty
                      ? tr('更改尚未保存', 'Unsaved changes')
                      : unfinished
                        ? '变量尚未添加'
                        : section === 'vault'
                          ? '变量操作即时生效'
                          : ''}
                  </span>
                  <Button variant="outline" size="sm" disabled={upgrading || saving} onClick={requestClose}>
                    {tr('关闭', 'Close')}
                  </Button>
                  {(dirty || !['updates', 'vault'].includes(section)) && (
                    <Button
                      variant="brand"
                      size="sm"
                      disabled={saving || !dirty || upgrading}
                      onClick={() => saveGlobalCfg()}
                    >
                      {saving ? <Loader2 size={14} className="animate-spin" /> : <Save size={14} />}
                      {tr('保存更改', 'Save changes')}
                    </Button>
                  )}
                </>
              )}
            </footer>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
