import React from 'react'
import { AlertTriangle, RefreshCw } from 'lucide-react'
import { t } from '../../locale'
import { isChunkLoadError } from '../../utils/chunkRecovery'

interface Props {
  children: React.ReactNode
  label?: string
  onReset?: () => void
}

interface State {
  error: Error | null
}

/**
 * Pragmatic React ErrorBoundary that prevents any unexpected render or chunk error
 * from turning the app into an unrecoverable white screen.
 */
export class ErrorBoundary extends React.Component<Props, State> {
  state: State = { error: null }

  static getDerivedStateFromError(error: Error): State {
    return { error }
  }

  componentDidCatch(error: Error, info: React.ErrorInfo) {
    console.error('[Runfold ErrorBoundary]', this.props.label || 'view', error, info.componentStack)
  }

  handleRetry = () => {
    this.setState({ error: null })
    this.props.onReset?.()
  }

  render() {
    if (this.state.error) {
      const chunkError = isChunkLoadError(this.state.error)
      const rawMsg = this.state.error.message || t('界面渲染遇到临时异常', 'Temporary UI render error')
      const summary = chunkError
        ? t('界面资源已更新或服务暂时中断，刷新页面即可同步最新版本。', 'App assets were updated or the service was briefly interrupted. Reload to sync the latest version.')
        : rawMsg
      return (
        <div
          role="alert"
          className="h-full w-full min-h-[240px] flex items-center justify-center p-6 bg-[#edf0f5] text-slate-800"
        >
          <div className="max-w-md w-full rounded-2xl bg-white border border-slate-200 shadow-lg p-6 text-center space-y-3">
            <div className="mx-auto size-11 rounded-xl bg-amber-50 border border-amber-200 text-amber-600 grid place-items-center">
              <AlertTriangle size={20} />
            </div>
            <div className="space-y-1.5">
              <h2 className="text-sm font-semibold text-slate-900">
                {chunkError
                  ? t('检测到页面资源更新', 'Page resources updated')
                  : this.props.label
                    ? t(`${this.props.label}暂时中断`, `${this.props.label} interrupted`)
                    : t('视图渲染暂时中断', 'View interrupted')}
              </h2>
              <p className="text-xs text-slate-600 break-words">{summary}</p>
              {chunkError && rawMsg && (
                <p className="text-[11px] font-mono text-slate-400 break-all">{rawMsg}</p>
              )}
            </div>
            <div className="flex items-center justify-center gap-2 pt-1">
              {chunkError ? (
                <>
                  <button
                    type="button"
                    onClick={() => window.location.reload()}
                    className="h-8 px-3.5 rounded-lg bg-[#365ce5] hover:bg-[#2542be] text-white text-xs font-medium inline-flex items-center gap-1.5"
                  >
                    <RefreshCw size={13} />
                    {t('刷新加载新版', 'Reload latest')}
                  </button>
                  <button
                    type="button"
                    onClick={this.handleRetry}
                    className="h-8 px-3.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-slate-700 text-xs font-medium"
                  >
                    {t('重试载入', 'Retry')}
                  </button>
                </>
              ) : (
                <>
                  <button
                    type="button"
                    onClick={this.handleRetry}
                    className="h-8 px-3.5 rounded-lg bg-[#365ce5] hover:bg-[#2542be] text-white text-xs font-medium inline-flex items-center gap-1.5"
                  >
                    <RefreshCw size={13} />
                    {t('立即恢复视图', 'Recover view')}
                  </button>
                  <button
                    type="button"
                    onClick={() => window.location.reload()}
                    className="h-8 px-3.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-slate-700 text-xs font-medium"
                  >
                    {t('刷新页面', 'Reload')}
                  </button>
                </>
              )}
            </div>
          </div>
        </div>
      )
    }
    return this.props.children
  }
}
