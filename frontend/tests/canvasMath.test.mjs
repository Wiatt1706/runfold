import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'vite'

const server = await createServer({ configFile: false, optimizeDeps: { noDiscovery: true }, server: { middlewareMode: true, hmr: false } })
const math = await server.ssrLoadModule('/src/components/ControlCanvas/canvasMath.ts')
await server.close()

test('tidy uses the canvas aspect ratio and fits 100 devices on a narrow canvas', () => {
  const groups = Array.from({ length: 5 }, (_, i) => ({ id: String(i) }))
  const peers = Array.from({ length: 100 }, (_, i) => ({
    id: 'p' + i, device_kind: i % 3 ? 'desktop' : 'mobile', group_id: String(i % 5),
  }))
  const wide = math.autoTidyLayout(peers, groups, 2)
  const narrow = math.autoTidyLayout(peers, groups, 0.6)
  const columns = layout => new Set(layout.groups.map(g => g.x)).size
  assert.ok(columns(wide) > columns(narrow))
  const rects = narrow.groups.map(g => ({ ...g, w: g.width, h: g.height }))
  const transform = math.fitBoundsToViewport(rects, 380, 600)
  for (const g of rects) {
    const start = math.worldToScreen(g.x, g.y, transform)
    const end = math.worldToScreen(g.x + g.w, g.y + g.h, transform)
    assert.ok(start.x >= 0 && start.y >= 0 && end.x <= 380 && end.y <= 600)
  }
})

test('cursor-anchored zoom preserves exact world coordinates under pointer', () => {
  const vp = { x: 100, y: 50, zoom: 0.8 }
  const anchorX = 460
  const anchorY = 310
  const before = math.screenToWorld(anchorX, anchorY, vp)
  const zoomed = math.zoomAroundPoint(vp, 1.6, anchorX, anchorY)
  const after = math.screenToWorld(anchorX, anchorY, zoomed)
  assert.ok(Math.abs(before.x - after.x) < 1e-6)
  assert.ok(Math.abs(before.y - after.y) < 1e-6)
})

test('smart snapping aligns sibling edges, center lines, and 24px spacing gutters', () => {
  const sibling = { id: 'a', x: 100, y: 100, w: 360, h: 236 }
  // Near left edge alignment
  const s1 = math.computeSmartSnap({ id: 'b', x: 104, y: 400, w: 360, h: 236 }, [sibling], 1, true)
  assert.equal(s1.x, 100)
  assert.ok(s1.guides.some(g => g.orientation === 'v' && g.kind === 'edge'))

  // Near 24px right gutter spacing (100 + 360 + 24 = 484)
  const s2 = math.computeSmartSnap({ id: 'b', x: 487, y: 102, w: 360, h: 236 }, [sibling], 1, true)
  assert.equal(s2.x, 484)
  assert.equal(s2.y, 100)
  assert.ok(s2.guides.some(g => g.kind === 'spacing' && g.label === '24px'))
})

test('viewport culling + adaptive LOD aggressively saves bandwidth across 100 devices', () => {
  const peers = Array.from({ length: 100 }, (_, i) => ({
    id: `peer_${i}`,
    device_kind: i % 3 === 0 ? 'mobile' : 'desktop',
    group_id: '',
    canvas_x: 0,
    canvas_y: 0,
    canvas_w: i % 3 === 0 ? 184 : 360,
    canvas_h: i % 3 === 0 ? 348 : 236,
  }))
  const tidy = math.autoTidyLayout(peers, [])
  assert.equal(tidy.peers.length, 100)
  const rects = tidy.peers.map(p => ({ id: p.id, x: p.canvas_x, y: p.canvas_y, w: p.canvas_w, h: p.canvas_h }))

  // At 1.0x zoom on a 1280x800 screen, only a fraction of 100 devices are visible -> majority hibernated!
  const vis = math.computeVisibleIds(rects, { x: 0, y: 0, zoom: 1.0 }, 1280, 800, 120)
  assert.ok(vis.size > 0 && vis.size < 25, `Expected culled subset, got ${vis.size}`)

  // Off-screen or collapsed devices drop to paused (0 B/s)
  assert.equal(math.computeLodTier({ visible: false, collapsed: false, focused: false, hovered: false, renderedWidthPx: 360, bandwidthMode: 'auto', visibleCount: 10 }), 'paused')
  assert.equal(math.computeLodTier({ visible: true, collapsed: true, focused: false, hovered: false, renderedWidthPx: 360, bandwidthMode: 'auto', visibleCount: 10 }), 'paused')

  // Focused single-device expansion always gets 'clear'
  assert.equal(math.computeLodTier({ visible: false, collapsed: false, focused: true, hovered: false, renderedWidthPx: 1400, bandwidthMode: 'eco', visibleCount: 100 }), 'clear')

  // Zoomed-out dense 100-device overview automatically drops unhovered cards to ultra-lean 'micro'
  assert.equal(math.computeLodTier({ visible: true, collapsed: false, focused: false, hovered: false, renderedWidthPx: 120, bandwidthMode: 'auto', visibleCount: 80 }), 'micro')

  // Bandwidth savings estimate for 100 devices at ~450 KB/s total is > 95%
  assert.ok(math.estimateBandwidthSavingsPct(100, 450_000) >= 95)
})
