import { Sparkles, X } from 'lucide-react'
import { t as tr } from '../../locale'

interface PostRecordBannerProps {
  count: number
  disabled: boolean
  canOptimize: boolean
  onAbstract: () => void
  onOptimizeWaits: () => void
  onTestRun: () => void
  onDismiss: () => void
}

export function PostRecordBanner({
  count,
  disabled,
  canOptimize,
  onAbstract,
  onOptimizeWaits,
  onTestRun,
  onDismiss,
}: PostRecordBannerProps) {
  return (
    <div className="absolute bottom-3 max-w-[95%] w-max left-1/2 -translate-x-1/2 z-20 flex flex-wrap justify-center items-center gap-2 px-3 py-1.5 rounded-xl bg-white/95 backdrop-blur-md border border-emerald-200 shadow-lg text-xs text-slate-700">
      <span className="w-2 h-2 rounded-full bg-emerald-500 shrink-0" />
      <span className="font-medium text-emerald-800 whitespace-nowrap">
        {tr(`本次新录 ${count} 步`, `Recorded ${count} steps`)}
      </span>
      <button
        type="button"
        disabled={disabled}
        onClick={onAbstract}
        className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-indigo-50 hover:bg-indigo-100 text-indigo-700 font-medium transition whitespace-nowrap disabled:opacity-50"
      >
        <Sparkles className="w-3 h-3" />
        {tr('AI 清洗抽象', 'AI abstract')}
      </button>
      {canOptimize && (
        <button
          type="button"
          onClick={onOptimizeWaits}
          className="px-2 py-0.5 rounded-full bg-amber-50 hover:bg-amber-100 text-amber-800 font-medium transition whitespace-nowrap"
        >
          {tr('精简等待', 'Optimize waits')}
        </button>
      )}
      <button
        type="button"
        onClick={onTestRun}
        className="px-2 py-0.5 rounded-full bg-blue-50 hover:bg-blue-100 text-blue-700 font-medium transition whitespace-nowrap"
      >
        {tr('立即试跑', 'Test run')}
      </button>
      <button
        type="button"
        aria-label="关闭录制提示"
        onClick={onDismiss}
        className="p-0.5 rounded-full text-slate-400 hover:text-slate-700"
      >
        <X className="w-3.5 h-3.5" />
      </button>
    </div>
  )
}
