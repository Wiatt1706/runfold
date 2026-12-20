import { stripMarkdownForSpeech } from '../../utils/speech'
import { getSpeechCtor } from '../ui/VoiceMicButton'

export type VoiceSubmit = (text: string, signal: AbortSignal) =>
  Promise<{ reply: string; review: boolean } | undefined>
type Phase = 'idle' | 'starting' | 'listening' | 'thinking' | 'speaking'
export interface VoiceSnapshot { phase: Phase; interim: string }
type Recognition = InstanceType<NonNullable<ReturnType<typeof getSpeechCtor>>>

const failures: Record<string, string> = {
  'not-allowed': '请允许麦克风权限后再开始语音对话。',
  'service-not-allowed': '当前环境不允许连续语音识别，请使用单次语音输入。',
  'audio-capture': '无法使用麦克风，请检查设备后重试。',
  network: '语音识别服务连接失败，请检查网络后重试。',
}
const silence = '暂时没有听到声音，语音对话已结束。'

// The recognizer, chat request and utterance own mutually exclusive turns.
// Detach callbacks before aborting; some hosts fire end/error synchronously.
export function createVoiceSession(
  submit: VoiceSubmit,
  publish: (state: VoiceSnapshot) => void,
  report: (reason: string, fallback?: boolean) => void,
  finishCommand?: (showChat: boolean) => void,
  onInterim?: (interim: string) => void,
) {
  let active = false
  let recognition: Recognition | undefined
  let pending: AbortController | undefined
  let speech: SpeechSynthesisUtterance | undefined
  let timer: ReturnType<typeof setTimeout>
  let quietEnds = 0
  let deadline = 0
  let review = false
  let command = false

  function phase(phase: Phase, interim = '') {
    publish({ phase, interim })
  }
  function schedule(ms: number, next: () => void) {
    clearTimeout(timer)
    timer = setTimeout(next, ms)
  }
  function closeMic() {
    const rec = recognition
    if (!rec) return
    recognition = undefined
    rec.onstart = rec.onend = rec.onresult = rec.onerror = null
    try { rec.abort() } catch { /* Already ended. */ }
  }
  function closeSpeaker() {
    if (!speech) return
    speech.onend = speech.onerror = null
    speech = undefined
    window.speechSynthesis.cancel()
  }
  function stop() {
    if (!active) return
    active = false
    clearTimeout(timer)
    closeMic()
    closeSpeaker()
    pending?.abort()
    pending = undefined
    phase('idle')
  }
  function fail(reason: string, fallback = false) {
    stop()
    report(reason, fallback)
  }
  function finish(showChat: boolean) {
    stop()
    if (command) finishCommand?.(showChat)
  }
  function nextTurn() {
    if (command) return finish(review)
    if (review) return stop()
    phase('starting')
    // Allow the speaker to drain before reopening the microphone.
    schedule(220, listen)
  }
  function interrupt() {
    if (!speech) return
    closeSpeaker()
    nextTurn()
  }
  function speak(reply: string) {
    const text = stripMarkdownForSpeech(reply)
    if (!window.speechSynthesis || typeof SpeechSynthesisUtterance !== 'function') return finish(true)
    if (!text) return nextTurn()
    try {
      const utterance = speech = new SpeechSynthesisUtterance(text)
      utterance.lang = /[\u4e00-\u9fff]/.test(text) ? 'zh-CN' : 'en-US'
      utterance.onend = () => {
        if (speech !== utterance) return
        speech = undefined
        nextTurn()
      }
      utterance.onerror = () => { if (speech === utterance) fail('无法朗读，请查看文字回复。') }
      phase('speaking')
      schedule(120000, () => fail('朗读超时，语音对话已结束。'))
      window.speechSynthesis.speak(utterance)
    } catch { fail('当前环境无法朗读，请查看文字回复。') }
  }
  async function ask(text: string) {
    closeMic()
    if (text.length > 2000) return fail('这段话超过 2000 字，未发送。请分段说。')
    const request = pending = new AbortController()
    phase('thinking')
    schedule(90000, () => fail('等待回复超时，语音对话已结束。'))
    try {
      const answer = await submit(text, request.signal)
      if (pending !== request) return
      pending = undefined
      if (!answer) return finish(true)
      review = answer.review
      if (command && review) return finish(true)
      speak(answer.reply)
    } catch {
      if (pending === request) fail('发送失败，语音对话已结束。')
    }
  }
  function listen() {
    if (!active) return
    if (!quietEnds) deadline = performance.now() + 30000
    const remaining = () => Math.max(0, deadline - performance.now())
    if (!remaining()) return fail(silence)
    const Ctor = getSpeechCtor()
    if (!Ctor) return fail('当前环境不支持实时语音识别，请使用单次语音输入。')
    try {
      const rec = recognition = new Ctor()
      rec.lang = 'zh-CN'
      rec.continuous = false
      rec.interimResults = true
      rec.onstart = () => {
        if (recognition !== rec) return
        phase('listening')
        schedule(remaining(), () => command ? finish(false) : fail('本轮收音超时，语音对话已结束。'))
      }
      rec.onresult = ({ results, resultIndex = 0 }) => {
        if (recognition !== rec || !results) return
        let final = '', interim = ''
        for (let i = resultIndex; i < results.length; i++) {
          const text = results[i][0]?.transcript || ''
          if (results[i].isFinal === false) interim += text
          else final += text
        }
        if (final.trim()) {
          quietEnds = 0
          void ask(final.trim())
        } else {
          const trimmedInterim = interim.trim().slice(0, 2000)
          phase('listening', trimmedInterim)
          if (trimmedInterim) onInterim?.(trimmedInterim)
        }
      }
      rec.onend = () => {
        if (recognition !== rec) return
        closeMic()
        if (command) return finish(false)
        if (++quietEnds >= 3) return fail(silence)
        nextTurn()
      }
      rec.onerror = ({ error }) => {
        if (recognition !== rec) return
        if (error === 'no-speech') rec.onend?.()
        else fail(failures[error || ''] || '语音识别中断，请重新开始。',
          error === 'network' || error === 'service-not-allowed' || error === 'audio-capture')
      }
      schedule(Math.min(15000, remaining()), () => fail('麦克风启动超时，请检查权限和设备。'))
      rec.start()
    } catch { fail('无法启动语音识别，请使用单次语音输入。', true) }
  }
  // A compact command gets one turn. An empty wake phrase needs a follow-up
  // capture, while a complete phrase has already released the standby mic.
  function start(initial?: string) {
    if (active) return
    active = true
    review = false
    quietEnds = 0
    command = initial !== undefined
    if (command) {
      if (window.speechSynthesis?.speaking || window.speechSynthesis?.pending) window.speechSynthesis.cancel()
      if (initial) void ask(initial)
      else {
        phase('starting')
        schedule(150, listen)
      }
    } else if (window.speechSynthesis.speaking || window.speechSynthesis.pending) {
      window.speechSynthesis.cancel()
      nextTurn()
    } else {
      phase('starting')
      listen()
    }
  }
  return { start, stop, interrupt }
}
