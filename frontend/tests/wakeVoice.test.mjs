import test from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'vite'

globalThis.window = {}
globalThis.location = new URL('http://localhost/?runo=1&lang=zh-CN')
globalThis.document = { documentElement: {} }

const server = await createServer({
  configFile: false,
  esbuild: { jsx: 'automatic' },
  optimizeDeps: { noDiscovery: true },
  server: { middlewareMode: true, hmr: false },
})
const { listenForWake, validWakeName, wakePhrase } =
  await server.ssrLoadModule('/src/components/Runo/useWakeVoice.ts')
const { createVoiceSession } = await server.ssrLoadModule('/src/components/Runo/voiceSession.ts')
await server.close()

function session(t, started = true) {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const events = [], instances = []
  class Recognition {
    start() {
      instances.push(this)
      if (started) this.onstart()
    }
    abort() {
      events.push('abort')
      this.onend?.()
    }
  }
  const release = listenForWake(Recognition, '小爱同学', {
    listening: value => events.push(value),
    fail: message => events.push(message),
    wake: text => events.push({ text }),
  })
  return { release, instances, events }
}

test('a validated name addresses the assistant at the start of a sentence', () => {
  for (const invalid of ['', '爱', '你好，', '12345678901', '.*', '[a-z]']) {
    assert.equal(validWakeName(invalid), false)
  }
  assert.equal(wakePhrase('如诺').test('你好，如诺。'), true)
  assert.equal(wakePhrase('如诺').test('我想请如诺帮忙'), false)
  assert.equal(wakePhrase('Runo').test('Runoff'), false)
  assert.equal(wakePhrase('Runo').test('你好，RUNO！'), true)
})

test('only new final results can wake, once, after the microphone is released', t => {
  const { instances: [rec], events, release } = session(t)
  assert.equal(rec.lang, 'zh-CN')
  assert.equal(rec.continuous, true)
  assert.equal(rec.interimResults, false)
  const result = rec.onresult
  const wake = [{ transcript: '小爱同学' }]
  result({ resultIndex: 1, results: [wake, [{ transcript: '普通说话' }]] })
  result({ results: [Object.assign([...wake], { isFinal: false })] })
  assert.deepEqual(events, [true])
  result({ results: [[{ transcript: '你好，小爱 同学，运行' }], [{ transcript: '订单 42。' }]] })
  result({ results: [wake] })
  release()
  assert.deepEqual(events, [true, 'abort', false, { text: '运行订单 42。' }])
})

test('a bare wake phrase leaves the command empty for follow-up voice input', t => {
  const { instances: [rec], events } = session(t)
  rec.onresult({ results: [[{ transcript: '小爱同学！' }]] })
  assert.deepEqual(events, [true, 'abort', false, { text: '' }])
})

test('silence can restart the recognizer but pausing cancels pending restarts', t => {
  const { instances, release } = session(t)
  instances[0].onerror({ error: 'no-speech' })
  t.mock.timers.tick(1000)
  assert.equal(instances.length, 2)
  instances[1].onend()
  release()
  t.mock.timers.tick(60000)
  assert.equal(instances.length, 2)
})

test('permission denial stops listening without another prompt or recorder fallback', t => {
  const { events, instances } = session(t)
  const late = instances[0].onend
  instances[0].onerror({ error: 'not-allowed' })
  late()
  t.mock.timers.tick(60000)
  assert.equal(instances.length, 1)
  assert.match(events.at(-1), /麦克风权限/)
})

test('repeated immediate disconnects stop after three attempts', t => {
  const { events, instances } = session(t)
  for (let i = 0; i < 3; i++) {
    instances[i].onend()
    t.mock.timers.tick(2000)
  }
  assert.equal(instances.length, 3)
  assert.match(events.at(-1), /已停止/)
})

test('a stalled startup times out without falsely indicating an active microphone', t => {
  const { instances, events } = session(t, false)
  assert.deepEqual(events, [])
  t.mock.timers.tick(16000)
  assert.equal(instances.length, 1)
  assert.equal(events.includes(true), false)
  assert.match(events.at(-1), /已停止/)
})

function conversation(t, answer) {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const mics = [], submissions = [], spoken = [], snapshots = [], errors = []
  window.SpeechRecognition = class {
    start() { mics.push(this); this.onstart() }
    abort() { this.closed = true; this.onend?.() }
  }
  globalThis.SpeechSynthesisUtterance = class {
    constructor(text) { this.text = text }
  }
  window.speechSynthesis = {
    speak: utterance => spoken.push(utterance),
    cancel() { spoken.at(-1).cancelled = true; spoken.at(-1).onerror?.() },
  }
  const session = createVoiceSession((text, signal) => {
    submissions.push({ text, signal, micClosed: mics.at(-1).closed })
    return Promise.resolve(answer)
  }, value => snapshots.push(value), error => errors.push(error))
  t.after(() => {
    session.stop()
    delete window.SpeechRecognition
    delete globalThis.SpeechSynthesisUtterance
    delete window.speechSynthesis
  })
  return { ...session, mics, submissions, spoken, snapshots, errors }
}

const speech = (transcript, isFinal = true) => ({ results: [Object.assign([{ transcript }], { isFinal })] })

test('live conversation submits a final once, releases the mic before sending and resumes only after playback', async t => {
  const live = conversation(t, { reply: '**好的**', review: false })
  assert.equal(live.mics.length, 0)
  live.start()
  live.start()
  assert.equal(live.mics.length, 1)
  const first = live.mics[0].onresult
  first(speech('一段', false))
  assert.deepEqual(live.snapshots.at(-1), { phase: 'listening', interim: '一段' })
  assert.equal(live.submissions.length, 0)
  first(speech('一段话'))
  first(speech('一段话'))
  assert.equal(live.submissions.length, 1)
  assert.equal(live.submissions[0].text, '一段话')
  assert.equal(live.submissions[0].micClosed, true)
  assert.equal(live.snapshots.at(-1).phase, 'thinking')
  await Promise.resolve()
  assert.equal(live.snapshots.at(-1).phase, 'speaking')
  assert.equal(live.spoken[0].text, '好的')
  t.mock.timers.tick(10000)
  assert.equal(live.mics.length, 1)
  live.spoken[0].onend()
  t.mock.timers.tick(300)
  assert.equal(live.mics.length, 2)
  live.mics[1].onresult(speech('第二句'))
  await Promise.resolve()
  const staleEnd = live.spoken[1].onend
  live.interrupt()
  staleEnd()
  assert.equal(live.spoken[1].cancelled, true)
  assert.equal(live.mics.length, 2)
  t.mock.timers.tick(300)
  assert.equal(live.mics.length, 3)
  assert.deepEqual(live.errors, [])
})

test('a proposed operation returns control for manual review after playback or interruption', async t => {
  const live = conversation(t, { reply: '请检查', review: true })
  for (const interrupt of [false, true]) {
    live.start()
    live.mics.at(-1).onresult(speech('运行等待测试'))
    await Promise.resolve()
    if (interrupt) live.interrupt()
    else live.spoken.at(-1).onend()
    t.mock.timers.tick(500)
    assert.equal(live.snapshots.at(-1).phase, 'idle')
  }
  assert.equal(live.mics.length, 2)
  assert.equal(live.submissions.length, 2)
})

test('stopping a live request aborts it and its late reply cannot disturb a new session', async t => {
  const live = conversation(t, { reply: '已取消', review: false })
  live.start()
  live.mics[0].onresult(speech('你好'))
  live.stop()
  live.start()
  await Promise.resolve()
  assert.equal(live.submissions[0].signal.aborted, true)
  assert.equal(live.spoken.length, 0)
  assert.equal(live.snapshots.at(-1).phase, 'listening')
  live.mics[1].onresult(speech('再试'))
  t.mock.timers.tick(90001)
  await Promise.resolve()
  assert.equal(live.submissions[1].signal.aborted, true)
  assert.equal(live.spoken.length, 0)
  assert.match(live.errors.at(-1), /回复超时/)
})

test('no automatic restart after missing reply, device denial or idle timeout', async t => {
  const live = conversation(t, undefined)
  live.start()
  live.mics[0].onresult(speech('第一句'))
  await Promise.resolve()
  assert.equal(live.snapshots.at(-1).phase, 'idle')
  live.start()
  live.mics[1].onerror({ error: 'not-allowed' })
  t.mock.timers.tick(40000)
  assert.equal(live.mics.length, 2)
  assert.match(live.errors.at(-1), /权限/)
  live.start()
  t.mock.timers.tick(31000)
  assert.equal(live.snapshots.at(-1).phase, 'idle')
  assert.equal(live.mics[2].closed, true)
})

test('live playback failures stop the session without opening the mic', async t => {
  const live = conversation(t, { reply: '文字回复', review: false })
  live.start()
  live.mics[0].onresult(speech('你好'))
  await Promise.resolve()
  live.spoken[0].onerror()
  t.mock.timers.tick(1000)
  assert.equal(live.mics.length, 1)
  assert.match(live.errors.at(-1), /朗读/)
})
