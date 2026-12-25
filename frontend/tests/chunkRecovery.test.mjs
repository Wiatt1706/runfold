import test from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'vite'

const store = new Map()
globalThis.sessionStorage = {
  getItem: key => store.get(key) ?? null,
  setItem: (key, value) => store.set(key, String(value)),
  removeItem: key => store.delete(key),
  clear: () => store.clear(),
}
globalThis.window = {
  location: { href: 'http://127.0.0.1:18766/', reload: () => {} },
  addEventListener: () => {},
}

const server = await createServer({
  configFile: false,
  optimizeDeps: { noDiscovery: true },
  server: { middlewareMode: true, hmr: false },
})
const {
  isChunkLoadError,
  extractEntryScriptSrc,
  hasNewerBuild,
  saveRecoveryTab,
  consumeRecoveryTab,
  onBeforeChunkReload,
  tryRecoverByReload,
  loadWithRetry,
} = await server.ssrLoadModule('/src/utils/chunkRecovery.ts')
await server.close()

test('isChunkLoadError detects dynamic import and CSS preload failures across browsers', () => {
  assert.equal(
    isChunkLoadError(new TypeError('Failed to fetch dynamically imported module: http://127.0.0.1:18766/assets/ControlCanvasView-B9QKCt-S.js')),
    true,
  )
  assert.equal(isChunkLoadError(new Error('Importing a module script failed.')), true)
  assert.equal(isChunkLoadError(new Error('error loading dynamically imported module')), true)
  assert.equal(isChunkLoadError(new Error('Unable to preload CSS for assets/ControlCanvasView-abc.css')), true)
  const chunkErr = new Error('Loading chunk 12 failed')
  chunkErr.name = 'ChunkLoadError'
  assert.equal(isChunkLoadError(chunkErr), true)

  assert.equal(isChunkLoadError(new TypeError("Cannot read properties of undefined (reading 'id')")), false)
  assert.equal(isChunkLoadError(new Error('Network request failed')), false)
  assert.equal(isChunkLoadError(null), false)
})

test('extractEntryScriptSrc and hasNewerBuild detect rebuilt entry hashes accurately', async () => {
  const oldHtml = '<head><script type="module" crossorigin src="./assets/index-1meH-Miy.js"></script></head>'
  const newHtml = '<head><script crossorigin src="/assets/index-9xyZ_AbC.js" type="module"></script></head>'
  const devHtml = '<head><script type="module" src="/src/main.tsx"></script></head>'

  assert.equal(extractEntryScriptSrc(oldHtml), 'assets/index-1meH-Miy.js')
  assert.equal(extractEntryScriptSrc(newHtml), 'assets/index-9xyZ_AbC.js')
  assert.equal(extractEntryScriptSrc(devHtml), 'src/main.tsx')

  const mockFetch = html => async () => ({ ok: true, text: async () => html })

  assert.equal(
    await hasNewerBuild(mockFetch(newHtml), 'assets/index-1meH-Miy.js', 'http://127.0.0.1:18766/'),
    true,
  )
  assert.equal(
    await hasNewerBuild(mockFetch(oldHtml), 'assets/index-1meH-Miy.js', 'http://127.0.0.1:18766/'),
    false,
  )
  // Dev entry script should not trigger false stale-build detection.
  assert.equal(
    await hasNewerBuild(mockFetch(newHtml), 'src/main.tsx', 'http://127.0.0.1:5173/'),
    false,
  )
})

test('saveRecoveryTab and consumeRecoveryTab restore once within TTL and validate allowed tabs', () => {
  store.clear()
  saveRecoveryTab('devices', 1000)
  assert.equal(consumeRecoveryTab(['dashboard', 'devices', 'runs'], 5000), 'devices')
  // Consumed once; second read returns null so manual reloads return to default tab.
  assert.equal(consumeRecoveryTab(['dashboard', 'devices', 'runs'], 5001), null)

  // Expired tab is ignored.
  saveRecoveryTab('devices', 1000)
  assert.equal(consumeRecoveryTab(['dashboard', 'devices'], 40_000), null)

  // Invalid tab is ignored.
  saveRecoveryTab('unknown', 1000)
  assert.equal(consumeRecoveryTab(['dashboard', 'devices'], 2000), null)
})

test('tryRecoverByReload runs beforeReload hooks and enforces cooldown against reload loops', () => {
  store.clear()
  let reloads = 0
  let saved = 0
  const unsub = onBeforeChunkReload(() => { saved += 1 })
  try {
    assert.equal(tryRecoverByReload({ now: 10_000, cooldownMs: 15_000, reload: () => { reloads += 1 } }), true)
    assert.equal(reloads, 1)
    assert.equal(saved, 1)

    // Within cooldown: refuses to reload again.
    assert.equal(tryRecoverByReload({ now: 20_000, cooldownMs: 15_000, reload: () => { reloads += 1 } }), false)
    assert.equal(reloads, 1)

    // After cooldown expires: allows recovery again.
    assert.equal(tryRecoverByReload({ now: 26_000, cooldownMs: 15_000, reload: () => { reloads += 1 } }), true)
    assert.equal(reloads, 2)
  } finally {
    unsub()
  }
})

test('loadWithRetry retries transient chunk failures and recovers without reload', async () => {
  let calls = 0
  let reloads = 0
  const mod = await loadWithRetry(async () => {
    calls += 1
    if (calls < 3) throw new TypeError('Failed to fetch dynamically imported module: http://127.0.0.1:18766/assets/ControlCanvasView-B9QKCt-S.js')
    return { default: 'ok' }
  }, {
    retryDelaysMs: [1, 1],
    wait: async () => {},
    checkNewerBuild: async () => false,
    triggerReload: () => { reloads += 1; return true },
  })
  assert.deepEqual(mod, { default: 'ok' })
  assert.equal(calls, 3)
  assert.equal(reloads, 0)
})

test('loadWithRetry triggers immediate reload on stale build without waiting for retries', async () => {
  let calls = 0
  let reloads = 0
  let waits = 0
  const pending = loadWithRetry(async () => {
    calls += 1
    throw new TypeError('Failed to fetch dynamically imported module: http://127.0.0.1:18766/assets/ControlCanvasView-B9QKCt-S.js')
  }, {
    retryDelaysMs: [300, 900],
    wait: async () => { waits += 1 },
    checkNewerBuild: async () => true,
    triggerReload: () => { reloads += 1; return true },
  })
  // Give microtasks a turn so loadWithRetry processes the rejection and triggers reload.
  await new Promise(resolve => setTimeout(resolve, 10))
  assert.equal(calls, 1)
  assert.equal(waits, 0)
  assert.equal(reloads, 1)
  assert.ok(pending instanceof Promise)
})

test('loadWithRetry calls onFinalFailure and rethrows when cooldown blocks reload or error is non-chunk', async () => {
  let finalFailures = 0
  await assert.rejects(
    loadWithRetry(async () => {
      throw new TypeError('Failed to fetch dynamically imported module: http://127.0.0.1:18766/assets/ControlCanvasView-B9QKCt-S.js')
    }, {
      retryDelaysMs: [1],
      wait: async () => {},
      checkNewerBuild: async () => true,
      triggerReload: () => false,
      onFinalFailure: () => { finalFailures += 1 },
    }),
    /Failed to fetch dynamically imported module/,
  )
  assert.equal(finalFailures, 1)

  let nonChunkCalls = 0
  await assert.rejects(
    loadWithRetry(async () => {
      nonChunkCalls += 1
      throw new ReferenceError('bug inside module')
    }, {
      retryDelaysMs: [1, 1],
      wait: async () => {},
      checkNewerBuild: async () => true,
      triggerReload: () => { throw new Error('must not reload for regular bugs') },
      onFinalFailure: () => { finalFailures += 1 },
    }),
    /bug inside module/,
  )
  assert.equal(nonChunkCalls, 1)
  assert.equal(finalFailures, 2)
})
