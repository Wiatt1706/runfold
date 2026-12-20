import test from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'vite'

const storage = new Map()
globalThis.localStorage = {
  getItem: key => storage.get(key) ?? null,
  setItem: (key, value) => storage.set(key, value),
  removeItem: key => storage.delete(key),
}
globalThis.window = {}
globalThis.location = new URL('http://localhost/')
const server = await createServer({ configFile: false, optimizeDeps: { noDiscovery: true }, server: { middlewareMode: true, hmr: false } })
const { resolveClientRoute, clientRoute } = await server.ssrLoadModule('/src/runtime.ts')
const { dockFrame, dragAnchor, interpolate, physicalRect, defaultSize, resizeFrame } = await server.ssrLoadModule('/src/components/Runo/geometry.ts')
const { renameDraft } = await server.ssrLoadModule('/src/components/Runo/drafts.ts')
const {
  stripMarkdownForSpeech,
  decodePcm16Base64ToFloat32,
  parseSampleRateFromMime,
} = await server.ssrLoadModule('/src/utils/speech.ts')
const connection = await server.ssrLoadModule('/src/api/connection.ts')
const remote = await server.ssrLoadModule('/src/api/remote.ts')
await server.close()

test('renaming a proposed table updates only its structured references, including nested branches', () => {
  const step = (type, params) => ({ type, params, children: [], else_children: [] })
  const loop = step('loop', { loop_mode: 'data_pool', pool_name: '订单' })
  loop.children = [step('pool_find', { pool_name: '订单' }), step('pool_push', { pool_name: '明细' })]
  loop.else_children = [step('log_message', { message: '订单', pool_name: '订单' })]
  const original = { table_draft: { name: '订单' }, workflow: { name: '整理', steps: [loop] } }
  const result = renameDraft(original, 'table_draft', '每日订单')
  const [updated] = result.workflow.steps
  assert.equal(updated.params.pool_name, '每日订单')
  assert.equal(updated.children[0].params.pool_name, '每日订单')
  assert.equal(updated.children[1].params.pool_name, '明细')
  assert.deepEqual(updated.else_children, loop.else_children)
  assert.equal(loop.params.pool_name, '订单')
  assert.equal(renameDraft(result, 'workflow', '归档').workflow.name, '归档')
})

test('exact routes, native shell and legacy query select the correct client', () => {
  for (const path of ['/', '/mobile-tools', '/help/mobile', '/d/abc/mobile-old']) {
    assert.equal(resolveClientRoute(path, '', false).mobile, false)
  }
  for (const path of ['/mobile', '/mobile/', '/d/pc_42/mobile']) {
    assert.equal(resolveClientRoute(path, '', false).mobile, true)
  }
  assert.equal(resolveClientRoute('/d/pc_42/mobile', '', false).relay, '/d/pc_42')
  assert.equal(resolveClientRoute('/', '?client=mobile', false).mobile, true)
  assert.equal(resolveClientRoute('/', '', true).mobile, true)
  assert.equal(resolveClientRoute('/', '?spotlight=1', false).spotlight, true)
  assert.equal(resolveClientRoute('/mobile', '?spotlight=1', false).spotlight, false)
  assert.equal(resolveClientRoute('/', '?hud=1', false).hud, true)
  assert.equal(resolveClientRoute('/', '?spotlight=1&hud=1', false).hud, false)
  assert.equal(resolveClientRoute('/mobile', '?hud=1', false).hud, false)
  assert.equal(resolveClientRoute('/', '?runo=1', false).runo, true)
  for (const query of ['', '?hud=1&runo=1', '?spotlight=1&runo=1', '?client=mobile&runo=1']) {
    assert.equal(resolveClientRoute('/', query, false).runo, false)
  }
  assert.equal(resolveClientRoute('/mobile', '?runo=1', false).runo, false)
  assert.equal(resolveClientRoute('/', '?runo=1', true).runo, false)
})

test('Runo keeps the anchor through interruptions, mirrored expansion and DPI conversion', () => {
  for (const x of [90, 1700]) {
    const get = stage => dockFrame(stage, { x, y: 800 }, 1800, 960)
    const start = get('orb'), end = get('input'), chat = get('panel'), studio = get('editor')
    const mid = interpolate(start, end, .4)
    assert.deepEqual(interpolate(mid, start, 0), mid)
    assert.deepEqual(interpolate(mid, start, 1), start)
    assert.equal(end.x + end.width - start.x - start.width, x === 90 ? 424 : 0)
    assert.equal(studio.x + (x === 90 ? 0 : studio.extra), chat.x)
    for (const scale of [1, 1.25, 1.5, 2]) {
      assert.deepEqual(physicalRect(start, scale), [x - 24, 776, x + 24, 824, 48].map(n => Math.round(n * scale)))
    }
  }
})

test('Runo preserves the dragged bottom edge when content grows and the editor returns to chat', () => {
  for (const right of [true, false]) {
    const frame = stage => dockFrame(stage, { x: right ? 1450 : 150, y: 800 }, 1600, 960, { ...defaultSize, height: 450 })
    for (const stage of ['input', 'panel', 'editor']) {
      const start = frame(stage)
      const dx = right ? -100 : 100
      const anchor = dragAnchor(start, dx, 60, 1600, 960, right)
      const after = dockFrame(stage, anchor, 1600, 960, { ...defaultSize, height: 450 })
      assert.equal(after.x, start.x + dx)
      assert.equal(after.y, start.y + 60)
      for (const next of ['panel', 'orb', 'input', 'task']) {
        const f = dockFrame(next, anchor, 1600, 960, { ...defaultSize, height: 650 })
        assert.equal(f.y + f.height, after.y + after.height)
        assert.equal(f.x + (right ? f.width : 0), after.x + (right ? after.width : 0))
      }
    }
  }
})

test('Runo resizes from all edges without moving the opposite edge or losing size preferences', () => {
  const size = { width: 540, editorWidth: 1020, height: 615 }
  for (const stage of ['panel', 'editor']) {
    const layout = w => dockFrame(stage, { x: 1300, y: 800 }, w, 1024, size)
    const frame = layout(1600)
    for (const edge of ['n', 'ne', 'e', 'se', 's', 'sw', 'w', 'nw']) {
      const f = resizeFrame(frame, edge, 40, 30, 1600, 1024)
      assert.equal(f.x - frame.x, edge.includes('w') ? 40 : 0)
      assert.equal(f.y - frame.y, edge.includes('n') ? 30 : 0)
      assert.equal(f.x + f.width - frame.x - frame.width, edge.includes('e') ? 40 : 0)
      assert.equal(f.y + f.height - frame.y - frame.height, edge.includes('s') ? 30 : 0)
    }
    const min = resizeFrame(frame, 'se', -3000, -3000, 1600, 1024)
    assert.equal(min.height, 450)
    assert.equal(min.width, stage === 'editor' ? 822 : 380)
    assert.equal(layout(390).width, 362)
    assert.deepEqual(layout(1600), frame)
  }
})

test('Runo clamps all stages to the work area and switches editor layout at 850px', () => {
  for (const width of [360, 390, 849, 850, 930, 1280]) {
    for (const stage of ['orb', 'input', 'panel', 'editor', 'task']) {
      for (const x of [-600, width / 2, width + 800]) {
        const f = dockFrame(stage, { x, y: x }, width, 590)
        assert.ok(f.x >= 14 && f.y >= 14 && f.x + f.width <= width - 14 && f.y + f.height <= 576)
        assert.equal(f.extra > 0, stage === 'editor' && width >= 850)
      }
    }
  }
})

test('stripMarkdownForSpeech cleans markdown syntax for live voice TTS', () => {
  const input = '## 完成\n已执行 **点击** 与 `run_flow`，详情见[日志](https://example.com)\n```py\nprint(1)\n```'
  const out = stripMarkdownForSpeech(input)
  assert.equal(out, '完成 已执行 点击 与 run_flow，详情见日志')
  assert.ok(stripMarkdownForSpeech('a'.repeat(500), 20).endsWith('…'))
})

test('decodePcm16Base64ToFloat32 and parseSampleRateFromMime decode audio_delta payloads safely', () => {
  assert.equal(parseSampleRateFromMime('audio/pcm;rate=24000'), 24000)
  assert.equal(parseSampleRateFromMime('audio/pcm', 16000), 16000)
  // Int16 little-endian: [0, 32767, -32768] -> bytes [0,0, 0xff,0x7f, 0x00,0x80]
  const raw = new Uint8Array([0x00, 0x00, 0xff, 0x7f, 0x00, 0x80])
  const b64 = Buffer.from(raw).toString('base64')
  const pcm = decodePcm16Base64ToFloat32(b64)
  assert.equal(pcm.length, 3)
  assert.equal(pcm[0], 0)
  assert.ok(Math.abs(pcm[1] - 1) < 1e-4)
  assert.ok(Math.abs(pcm[2] + 1) < 1e-4)
  assert.equal(decodePcm16Base64ToFloat32('not-valid-b64!!!').length, 0)
})

test('mobile host and PIN never change the desktop API or media target', () => {
  clientRoute.mobile = true
  connection.setStoredPin('direct')
  connection.saveHostsList([{ id: 'a', baseUrl: 'https://remote/mobile/', pin: '' }])
  connection.setActiveHost('a')
  assert.equal(connection.getStoredPin(), '')
  connection.setStoredPin('paired')
  assert.equal(connection.resolveMediaUrl('/media/test'), 'https://remote/media/test?pin=paired')
  clientRoute.mobile = false
  assert.equal(connection.getStoredPin(), '')
  assert.equal(connection.resolveApiBase(), '')
  assert.equal(connection.resolveMediaUrl('/media/test'), '/media/test')
  clientRoute.mobile = true
  connection.setActiveHost(null)
  assert.equal(connection.getStoredPin(), 'direct')
})

test('fixed QR retries reuse a phone identity only for the same PC and never forward another PIN', async t => {
  const requests = []
  t.mock.method(globalThis, 'fetch', async (url, init) => {
    requests.push({url, headers: init.headers, client: JSON.parse(init.body || '{}').client})
    return Response.json({status: 'pending'})
  })
  clientRoute.mobile = true
  connection.setStoredPin('another-pc')
  const signal = new AbortController().signal
  const scan = base => remote.requestPair(base, 'Android 手机', '', signal)
  const base = 'https://relay.example/d/pc1'
  await scan(base)
  await scan(base + '/')
  await scan('https://relay.example/d/pc2')
  await remote.pollPair(base, 'ticket', signal)
  assert.match(requests[0].client, /^[a-f0-9]{64}$/)
  assert.equal(requests[0].client, requests[1].client)
  assert.notEqual(requests[0].client, requests[2].client)
  assert.equal(requests[3].url, base + '/api/remote/pair-status/ticket')
  for (const request of requests) assert.equal(request.headers['X-AutoForge-Pin'], undefined)
})
