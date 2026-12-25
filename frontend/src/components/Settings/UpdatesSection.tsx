import React, { useRef, useState } from 'react'
import { Database, Download, ExternalLink, Loader2, RefreshCw, ShieldCheck, Upload } from 'lucide-react'
import { api } from '../../api/client'
import { APP_VERSION, RELEASES_PAGE_URL } from '../../constants/release'
import type { UpdateCheckResult, UpdateDownloadProgress } from '../../types'
import { Button } from '../ui/button'
import { Badge } from '../ui/badge'
import { cn } from '../../lib/utils'

function fmtSize(bytes?: number): string {
  if (!bytes || bytes <= 0) return ''
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

function DataBackupPanel({
  onNotify,
}: {
  onNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void
}) {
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

interface UpdatesSectionProps {
  updateInfo: UpdateCheckResult | null
  checkingUpdate: boolean
  upgrading: boolean
  prog: UpdateDownloadProgress | null
  onCheckUpdate: () => void
  onStartUpgrade: () => void
  onNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void
}

export const UpdatesSection: React.FC<UpdatesSectionProps> = ({
  updateInfo,
  checkingUpdate,
  upgrading,
  prog,
  onCheckUpdate,
  onStartUpgrade,
  onNotify,
}) => (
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
        <div className="text-xs text-[#71717a]">Windows 桌面与网页自动化</div>
      </div>
      <Button variant="outline" size="sm" disabled={checkingUpdate || upgrading} onClick={onCheckUpdate}>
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
            <Button variant="brand" size="sm" disabled={upgrading} onClick={onStartUpgrade}>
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
        你的全部流程、数据池与加密凭据独立存放在数据目录（
        <span className="font-mono">{updateInfo?.data_dir || '本地 data 目录'}</span>
        ），升级覆盖安装不会丢失任何数据。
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
)
