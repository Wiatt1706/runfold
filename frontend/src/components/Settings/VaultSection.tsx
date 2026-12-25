import React from 'react'
import { Copy, KeyRound, Plus, Trash2 } from 'lucide-react'
import { api } from '../../api/client'
import type { VariableItem } from '../../types'
import { Button } from '../ui/button'
import { Switch } from '../ui/switch'

interface VaultSectionProps {
  vars: VariableItem[]
  setVars: React.Dispatch<React.SetStateAction<VariableItem[]>>
  newKey: string
  setNewKey: (v: string) => void
  newVal: string
  setNewVal: (v: string) => void
  newDesc: string
  setNewDesc: (v: string) => void
  newSecret: boolean
  setNewSecret: (v: boolean) => void
  onAddVar: (e: React.FormEvent) => void
  onNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void
}

export const VaultSection: React.FC<VaultSectionProps> = ({
  vars,
  setVars,
  newKey,
  setNewKey,
  newVal,
  setNewVal,
  newDesc,
  setNewDesc,
  newSecret,
  setNewSecret,
  onAddVar,
  onNotify,
}) => (
  <div className="space-y-4">
    <p className="text-xs text-[#52525b] leading-relaxed">
      普通变量在步骤中用 <code className="px-1.5 py-0.5 rounded bg-[#eff6ff] text-[#1d4ed8] font-mono">{'{{变量名}}'}</code> 引用；加密凭据使用 Fernet 加密存储，通过{' '}
      <code className="px-1.5 py-0.5 rounded bg-[#f0fdf4] text-[#15803d] font-mono">{'{{secret.密钥名}}'}</code> 安全读取。
    </p>

    <form onSubmit={onAddVar} className="space-y-2.5 p-3.5 rounded-xl bg-[#fafafa] border border-[#e4e4e7]">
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
                <button
                  aria-label={'删除 ' + v.key}
                  onClick={async () => {
                    if (!window.confirm('删除「' + v.key + '」？引用它的步骤可能无法运行。')) return
                    try {
                      await api.deleteVariable(v.key)
                      setVars(await api.listVariables())
                    } catch (error: any) {
                      onNotify(error.message, 'error')
                    }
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
)
