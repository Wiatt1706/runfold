import React, { useState } from 'react'
import { ChevronDown, Terminal, Trash2 } from 'lucide-react'
import type { RunLogEntry } from '../types'

export function LiveConsoleDrawer({
  logs,
  onClear,
  onClose,
}: {
  logs: RunLogEntry[]
  onClear: () => void
  onClose: () => void
}) {
  const [height, setHeight] = useState(176)

  const startResize = (e: React.MouseEvent) => {
    e.preventDefault()
    const startY = e.clientY
    const startH = height
    const maxH = typeof window !== 'undefined' ? Math.round(window.innerHeight * 0.7) : 600
    const onMove = (ev: MouseEvent) => {
      setHeight(Math.min(maxH, Math.max(100, startH - (ev.clientY - startY))))
    }
    const onUp = () => {
      window.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp)
    }
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
  }

  return (
    <div
      className="relative shrink-0 border-t border-slate-200 bg-white flex flex-col select-text"
      style={{ height }}
    >
      <div
        onMouseDown={startResize}
        title="上下拖拽调整日志高度"
        className="group/resizer absolute top-0 inset-x-0 h-1.5 cursor-row-resize hover:bg-[#3b82f6]/40 transition-colors flex items-center justify-center z-10"
      >
        <span className="w-9 h-[3px] rounded-full bg-transparent group-hover/resizer:bg-[#365ce5] transition-colors" />
      </div>
      <div className="px-4 py-1.5 border-b border-slate-100 bg-[#f8fafd] flex items-center justify-between text-xs">
        <span className="font-medium text-[#202124] flex items-center gap-1.5">
          <Terminal className="w-3.5 h-3.5 text-[#365ce5]" /> 实时运行日志
          <span className="font-mono text-[10px] text-[#5f6368]">({logs.length})</span>
        </span>
        <div className="flex items-center gap-2">
          <button onClick={onClear} className="af-btn-ghost py-0.5 px-2 text-[11px]">
            <Trash2 className="w-3 h-3" /> 清空
          </button>
          <button onClick={onClose} className="af-btn-ghost p-1">
            <ChevronDown className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>
      <div className="flex-1 overflow-y-auto px-4 py-2 font-mono text-[11.5px] space-y-0.5 bg-[#fcfdff]">
        {logs.length === 0 ? (
          <div className="text-[#80868b]">等待任务执行输出...</div>
        ) : (
          logs.map((l, i) => (
            <div key={i} className="live-log-line flex items-start gap-2.5 leading-relaxed">
              <span className="text-[#80868b] shrink-0 tabular-nums">{l.timestamp}</span>
              <span
                className={
                  l.level === 'error'
                    ? 'text-[#c5221f]'
                    : l.level === 'warn'
                      ? 'text-[#b06000]'
                      : l.level === 'success'
                        ? 'text-[#137333]'
                        : 'text-[#202124]'
                }
              >
                {l.message}
              </span>
            </div>
          ))
        )}
      </div>
    </div>
  )
}
