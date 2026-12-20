import { useState } from 'react'
import { AudioLines, Volume2 } from 'lucide-react'
import { type useWakeVoice, validWakeName } from './useWakeVoice'
import './wake.css'

export function WakeSettings({ wake, read, toggleRead, standby }: {
  wake: ReturnType<typeof useWakeVoice>
  read: boolean
  toggleRead?: () => void
  standby: () => void
}) {
  const [draft, setDraft] = useState(wake.name)
  const name = draft.trim()
  const valid = validWakeName(name)
  const sample = valid ? name : wake.name

  return <section className="rn-wake" aria-label="语音唤醒设置">
    <div className="rn-row">
      <AudioLines/>
      <div>
        <strong>语音唤醒</strong>
        <small>{!wake.supported ? '当前环境不支持唤醒，可用输入框的麦克风'
          : wake.error ? '已停止，重新开启可重试'
          : wake.enabled ? '收球待命时说「你好，' + sample + '」'
          : '仅本次开启，退出后自动关闭'}</small>
      </div>
      <input type="checkbox" role="switch" aria-label="语音唤醒" aria-describedby="rn-wake-policy"
        checked={wake.enabled} onChange={wake.toggle}
        disabled={!wake.supported || (!valid && !wake.enabled)}/>
    </div>
    <label className="rn-wake-name">唤醒名称
      <input type="text" value={draft} maxLength={10} autoComplete="off" spellCheck={false}
        aria-invalid={!valid} placeholder="例如小爱同学"
        onChange={e => setDraft(e.target.value)}
        onBlur={() => { wake.rename(name); setDraft(name) }}
        onKeyDown={e => {
          if (e.key === 'Enter' && !e.nativeEvent.isComposing && e.keyCode !== 229) e.currentTarget.blur()
        }}/>
    </label>
    {!valid && <small role="alert">请填写 2 至 10 个汉字、字母或数字。当前名称仍为「{wake.name}」。</small>}
    {wake.unsaved && <small role="alert">本机存储不可用，名称仅在本次生效。</small>}
    {wake.error && <small role="alert">{wake.error}</small>}
    <small id="rn-wake-policy">开启后，收球待命时持续使用麦克风。浏览器可能将音频发送给在线识别服务。唤醒后的指令自动发送，操作桌面前需确认。请在可信环境下使用。</small>
    {wake.enabled && <button className="rn-primary" onClick={standby} disabled={!valid}>收球待命</button>}
    {toggleRead && <label className="rn-row">
      <Volume2/><div><strong>朗读文字对话</strong><small>语音指令会自动播报回复</small></div>
      <input type="checkbox" role="switch" aria-label="朗读文字对话" checked={read} onChange={toggleRead}/>
    </label>}
  </section>
}
