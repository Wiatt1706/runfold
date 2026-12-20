import { useCallback, useEffect, useRef, useState } from 'react'
import { voiceSocketUrl, type ArchitectResult, type Connection } from '../api/client'
import { t } from '../locale'
import {
  decodePcm16Base64ToFloat32,
  parseSampleRateFromMime,
  resampleFloat32ToPcm16,
  stripMarkdownForSpeech,
} from '../utils/speech'

export {
  decodePcm16Base64ToFloat32,
  parseSampleRateFromMime,
  resampleFloat32ToPcm16,
  stripMarkdownForSpeech,
}

export type LiveVoicePhase = 'idle' | 'connecting' | 'listening' | 'speaking' | 'processing'

export type LiveVoiceContext = {
  existing_workflow_id?: string
  existing_workflow_name?: string
  existing_script_code?: string
  selected_step_hint?: string
  allow_mutations?: boolean
}

export type LiveVoiceControlEvent = {
  type: 'control'
  action: 'stop' | 'pause' | 'resume' | 'interrupt'
  stopped?: number
  affected?: number
  reply?: string
}

export type LiveVoiceMode =
  | 'pragmatic'
  | 'hybrid_stream'
  | 'modular_stream'
  | 'openai_realtime'
  | 'gemini_live'
  | 'local_private'

export type LiveVoiceOptions = {
  target?: Connection
  mode?: LiveVoiceMode
  context?: LiveVoiceContext
  onTranscript?: (text: string) => void
  onPartialReply?: (text: string) => void
  onSpeechStart?: () => void
  onControl?: (evt: LiveVoiceControlEvent) => void
  onResult?: (res: ArchitectResult, userText: string) => void
  onNotice?: (message: string) => void
  onError?: (message: string) => void
}

const LIVE_SPEAK_STORAGE_KEY = 'runfold_live_speak'

function readAutoSpeakPref(): boolean {
  try {
    return typeof localStorage !== 'undefined' && localStorage.getItem(LIVE_SPEAK_STORAGE_KEY) !== '0'
  } catch {
    return true
  }
}

export function useLiveVoice(options: LiveVoiceOptions) {
  const [active, setActive] = useState(false)
  const [phase, setPhase] = useState<LiveVoicePhase>('idle')
  const [vadBackend, setVadBackend] = useState('')
  const [lastTranscript, setLastTranscript] = useState('')
  const [autoSpeak, setAutoSpeak] = useState<boolean>(readAutoSpeakPref)

  const optsRef = useRef(options)
  optsRef.current = options
  const autoSpeakRef = useRef(autoSpeak)
  autoSpeakRef.current = autoSpeak
  const wsRef = useRef<WebSocket | null>(null)
  const streamRef = useRef<MediaStream | null>(null)
  const audioCtxRef = useRef<AudioContext | null>(null)
  const procRef = useRef<ScriptProcessorNode | null>(null)
  const pingTimerRef = useRef<number | null>(null)
  const lastTranscriptRef = useRef('')
  const hadUpstreamAudioRef = useRef(false)
  const pcmQueueNextTimeRef = useRef(0)
  const activeAudioSourcesRef = useRef<Set<AudioBufferSourceNode>>(new Set())

  const cancelSpeech = useCallback(() => {
    pcmQueueNextTimeRef.current = 0
    for (const src of activeAudioSourcesRef.current) {
      try {
        src.stop()
        src.disconnect()
      } catch {
        // ignore stopped source
      }
    }
    activeAudioSourcesRef.current.clear()
    if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
      try {
        window.speechSynthesis.cancel()
      } catch {
        // ignore speech synthesis cancellation errors
      }
    }
  }, [])

  const enqueuePcmAudio = useCallback((base64Data: string, mimeType: string) => {
    if (!autoSpeakRef.current) return
    const ctx = audioCtxRef.current
    if (!ctx) return
    const samples = decodePcm16Base64ToFloat32(base64Data)
    if (!samples.length) return
    try {
      if (ctx.state === 'suspended') {
        void ctx.resume().catch(() => undefined)
      }
      const sampleRate = parseSampleRateFromMime(mimeType, 24000)
      const buffer = ctx.createBuffer(1, samples.length, sampleRate)
      buffer.getChannelData(0).set(samples)
      const source = ctx.createBufferSource()
      source.buffer = buffer
      source.connect(ctx.destination)
      const startAt = Math.max(ctx.currentTime, pcmQueueNextTimeRef.current)
      pcmQueueNextTimeRef.current = startAt + buffer.duration
      activeAudioSourcesRef.current.add(source)
      source.onended = () => {
        activeAudioSourcesRef.current.delete(source)
        try {
          source.disconnect()
        } catch {
          // ignore disconnect errors
        }
      }
      source.start(startAt)
    } catch {
      // ignore unsupported WebAudio scheduling errors
    }
  }, [])

  const speakText = useCallback((rawText: string) => {
    if (!autoSpeakRef.current) return
    if (typeof window === 'undefined' || !('speechSynthesis' in window)) return
    const spoken = stripMarkdownForSpeech(rawText)
    if (!spoken) return
    try {
      window.speechSynthesis.cancel()
      const utter = new SpeechSynthesisUtterance(spoken)
      utter.lang = /[\u4e00-\u9fff]/.test(spoken) ? 'zh-CN' : 'en-US'
      utter.rate = 1.08
      window.speechSynthesis.speak(utter)
    } catch {
      // ignore unsupported TTS environments
    }
  }, [])

  const toggleAutoSpeak = useCallback(() => {
    setAutoSpeak(prev => {
      const next = !prev
      autoSpeakRef.current = next
      try {
        localStorage.setItem(LIVE_SPEAK_STORAGE_KEY, next ? '1' : '0')
      } catch {
        // ignore storage quota errors
      }
      if (!next) {
        cancelSpeech()
      }
      return next
    })
  }, [cancelSpeech])

  const cleanupMedia = useCallback(() => {
    cancelSpeech()
    if (pingTimerRef.current !== null) {
      window.clearInterval(pingTimerRef.current)
      pingTimerRef.current = null
    }
    try {
      procRef.current?.disconnect()
    } catch {
      // ignore teardown errors
    }
    procRef.current = null
    if (audioCtxRef.current) {
      void audioCtxRef.current.close().catch(() => undefined)
      audioCtxRef.current = null
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach(track => track.stop())
      streamRef.current = null
    }
    if (wsRef.current) {
      try {
        wsRef.current.close()
      } catch {
        // ignore
      }
      wsRef.current = null
    }
    setActive(false)
    setPhase('idle')
  }, [cancelSpeech])

  useEffect(() => cleanupMedia, [cleanupMedia])

  const start = useCallback(async () => {
    if (active) return
    if (typeof navigator === 'undefined' || !navigator.mediaDevices?.getUserMedia) {
      optsRef.current.onError?.(t('当前浏览器不支持持续麦克风采集。', 'Continuous microphone capture is unavailable in this browser.'))
      return
    }
    setPhase('connecting')
    setLastTranscript('')
    lastTranscriptRef.current = ''

    let mediaStream: MediaStream
    try {
      mediaStream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      })
    } catch {
      setPhase('idle')
      optsRef.current.onError?.(t('无法访问麦克风，请检查浏览器权限。', 'Microphone access denied or unavailable.'))
      return
    }

    const ws = new WebSocket(voiceSocketUrl(optsRef.current.target, optsRef.current.mode))
    ws.binaryType = 'arraybuffer'
    wsRef.current = ws
    streamRef.current = mediaStream

    ws.onopen = () => {
      setActive(true)
      setPhase('listening')
      if (optsRef.current.context) {
        ws.send(JSON.stringify({ type: 'context', ...optsRef.current.context }))
      }
      try {
        const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext
        const ctx = new AudioCtx()
        audioCtxRef.current = ctx
        const source = ctx.createMediaStreamSource(mediaStream)
        const processor = ctx.createScriptProcessor(1024, 1, 1)
        const sink = ctx.createGain()
        sink.gain.value = 0
        procRef.current = processor
        processor.onaudioprocess = ev => {
          if (ws.readyState !== WebSocket.OPEN) return
          const mono = ev.inputBuffer.getChannelData(0)
          const pcm16 = resampleFloat32ToPcm16(mono, ctx.sampleRate, 16000)
          if (pcm16.length > 0) {
            ws.send(pcm16.buffer)
          }
        }
        source.connect(processor)
        processor.connect(sink)
        sink.connect(ctx.destination)
        pingTimerRef.current = window.setInterval(() => {
          if (ws.readyState === WebSocket.OPEN) {
            ws.send('ping')
          }
        }, 15000)
      } catch {
        cleanupMedia()
        optsRef.current.onError?.(t('初始化音频处理管线失败。', 'Failed to initialize live audio pipeline.'))
      }
    }

    ws.onmessage = ev => {
      try {
        const msg = JSON.parse(String(ev.data))
        if (!msg || typeof msg !== 'object') return
        if (msg.type === 'ready') {
          setVadBackend(String(msg.vad_backend || ''))
          setPhase('listening')
        } else if (msg.type === 'speech_start') {
          hadUpstreamAudioRef.current = false
          cancelSpeech()
          setPhase('speaking')
          optsRef.current.onSpeechStart?.()
        } else if (msg.type === 'processing') {
          setPhase('processing')
        } else if (msg.type === 'audio_delta') {
          hadUpstreamAudioRef.current = true
          if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
            try {
              window.speechSynthesis.cancel()
            } catch {
              // ignore
            }
          }
          enqueuePcmAudio(String(msg.data || ''), String(msg.mime_type || 'audio/pcm;rate=24000'))
        } else if (msg.type === 'partial_transcript') {
          const partial = String(msg.text || '').trim()
          if (partial) {
            setLastTranscript(partial)
          }
        } else if (msg.type === 'partial_reply') {
          optsRef.current.onPartialReply?.(String(msg.text || ''))
        } else if (msg.type === 'notice') {
          optsRef.current.onNotice?.(String(msg.message || ''))
        } else if (msg.type === 'transcript') {
          const text = String(msg.text || '').trim()
          if (text) {
            lastTranscriptRef.current = text
            setLastTranscript(text)
            optsRef.current.onTranscript?.(text)
          }
        } else if (msg.type === 'control') {
          setPhase('listening')
          const ctrl = msg as LiveVoiceControlEvent
          const useLocalTts = !hadUpstreamAudioRef.current
          hadUpstreamAudioRef.current = false
          if (useLocalTts && ctrl.reply) {
            speakText(ctrl.reply)
          }
          optsRef.current.onControl?.(ctrl)
        } else if (msg.type === 'result') {
          setPhase('listening')
          const res = msg as ArchitectResult
          const useLocalTts = !hadUpstreamAudioRef.current
          hadUpstreamAudioRef.current = false
          if (useLocalTts && res.reply) {
            speakText(res.reply)
          }
          optsRef.current.onResult?.(res, lastTranscriptRef.current)
        } else if (msg.type === 'error') {
          setPhase('listening')
          optsRef.current.onError?.(String(msg.message || t('语音会话发生错误', 'Live voice error')))
        }
      } catch {
        // ignore malformed frames
      }
    }

    ws.onerror = () => {
      optsRef.current.onError?.(t('实时语音连接异常。', 'Live voice connection failed.'))
    }
    ws.onclose = () => {
      cleanupMedia()
    }
  }, [active, cancelSpeech, cleanupMedia, enqueuePcmAudio, speakText])

  useEffect(() => {
    const ws = wsRef.current
    if (active && ws && ws.readyState === WebSocket.OPEN && options.context) {
      ws.send(JSON.stringify({ type: 'context', ...options.context }))
    }
  }, [
    active,
    options.context?.existing_workflow_id,
    options.context?.existing_workflow_name,
    options.context?.existing_script_code,
    options.context?.selected_step_hint,
    options.context?.allow_mutations,
  ])

  const stop = useCallback(() => {
    cleanupMedia()
  }, [cleanupMedia])

  const toggle = useCallback(() => {
    if (active) {
      stop()
    } else {
      void start()
    }
  }, [active, start, stop])

  const interrupt = useCallback(() => {
    cancelSpeech()
    const ws = wsRef.current
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'interrupt' }))
    }
  }, [cancelSpeech])

  return {
    active,
    phase,
    vadBackend,
    lastTranscript,
    autoSpeak,
    toggleAutoSpeak,
    start,
    stop,
    toggle,
    interrupt,
  }
}
