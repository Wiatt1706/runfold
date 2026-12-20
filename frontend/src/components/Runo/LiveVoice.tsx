import { SkipForward } from 'lucide-react'
import type { useVoice } from './useVoice'
import './liveVoice.css'

const labels = {
  idle: '', starting: '正在打开麦克风…', listening: '我在听', thinking: '正在思考…', speaking: '正在朗读',
}

export function LiveVoice({
  live,
  parallelMode,
  onToggleParallel,
}: {
  live: ReturnType<typeof useVoice>['live']
  parallelMode?: boolean
  onToggleParallel?: () => void
}) {
  return <div className="rn-live" data-grip="">
    <div className="rn-voice-text" dir="auto">{live.interim || (live.phase === 'listening'
      ? (parallelMode ? '边说边做已开启：试试说「下一页，然后搜联系人」' : '试试说「操作电脑，打开记事本」')
      : live.phase === 'speaking' ? '朗读结束后，可以接着说' : '按 Esc 结束语音对话 · 双击 Esc 急停')}</div>
    <div>
      <div className="rn-level" aria-hidden="true">{[1, 2, 3, 4, 5, 6, 7].map(n => <i key={n}/>)}</div>
      <strong role="status">{labels[live.phase]}</strong>
      {onToggleParallel && (
        <button
          className="rn-live-chip"
          aria-pressed={!!parallelMode}
          title="话没说完就开工 · 后台零抢占操作"
          onClick={onToggleParallel}
        >
          边说边做
        </button>
      )}
      {live.phase === 'speaking' && <button onClick={live.interrupt}><SkipForward/>跳过朗读</button>}
    </div>
  </div>
}
