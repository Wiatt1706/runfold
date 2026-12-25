import { AlertTriangle, CheckCircle2, ChevronRight, Info, X, XCircle } from 'lucide-react'
import type { WorkflowDiagnosis } from '../../types'
import { Badge } from '../ui/badge'
import { cn } from '../../lib/utils'

interface DiagnosticsDrawerProps {
  diag: WorkflowDiagnosis
  onClose: () => void
  onSelectStep: (stepId: string) => void
}

export function DiagnosticsDrawer({ diag, onClose, onSelectStep }: DiagnosticsDrawerProps) {
  return (
    <div className="border-t border-[color:var(--rf-edge)] bg-white max-h-48 flex flex-col shrink-0 z-20">
      <div className="px-4 py-2 border-b border-[#f0f1f4] flex items-center justify-between gap-2 text-xs bg-[#fafbfd]">
        <div className="flex items-center gap-2 min-w-0">
          <span className="font-semibold text-[#18181b]">运行前静态体检</span>
          <Badge variant="blue" className="font-mono">
            {diag.lane_label}
          </Badge>
          <span className="font-mono text-[11px] text-[#64748b]">
            健康分 {diag.score} · {diag.summary.errors} 错 / {diag.summary.warnings} 警
          </span>
        </div>
        <button onClick={onClose} className="p-1 rounded-lg hover:bg-[#f4f5f8] text-[#71717a]">
          <X className="w-3.5 h-3.5" />
        </button>
      </div>
      <div className="flex-1 overflow-y-auto p-2.5 space-y-1.5">
        {diag.issues.length === 0 ? (
          <div className="py-3 text-center text-xs text-[#16a34a] flex items-center justify-center gap-1.5">
            <CheckCircle2 className="w-4 h-4" /> 未发现配置或语法问题，可放心运行
          </div>
        ) : (
          diag.issues.map((iss, idx) => (
            <div
              key={idx}
              onClick={() => {
                if (iss.step_id) onSelectStep(iss.step_id)
              }}
              className={cn(
                'px-3 py-2 rounded-xl border text-xs flex items-start gap-2.5 transition',
                iss.step_id && 'cursor-pointer hover:shadow-xs',
                iss.severity === 'error'
                  ? 'bg-[#fef2f2] border-[#fecaca] text-[#991b1b]'
                  : iss.severity === 'warning'
                    ? 'bg-[#fffbeb] border-[#fde68a] text-[#92400e]'
                    : 'bg-[#eff6ff] border-[#bfdbfe] text-[#1e40af]',
              )}
            >
              {iss.severity === 'error' ? (
                <XCircle className="w-3.5 h-3.5 text-[#dc2626] mt-0.5 shrink-0" />
              ) : iss.severity === 'warning' ? (
                <AlertTriangle className="w-3.5 h-3.5 text-[#d97706] mt-0.5 shrink-0" />
              ) : (
                <Info className="w-3.5 h-3.5 text-[#2563eb] mt-0.5 shrink-0" />
              )}
              <div className="min-w-0 flex-1">
                <div className="font-medium">
                  {iss.step_name ? `[${iss.step_name}] ` : ''}
                  {iss.message}
                </div>
                {iss.suggestion && <div className="text-[11px] opacity-80 mt-0.5">{iss.suggestion}</div>}
              </div>
              <ChevronRight className="w-3.5 h-3.5 opacity-40 shrink-0 mt-0.5" />
            </div>
          ))
        )}
      </div>
    </div>
  )
}
