/**
 * Interactive Apple-Keynote Showcase Demo Mode for Control Canvas.
 * Renders 60fps prototype screens (inspired by iOS & macOS product mockups)
 * with live animated multiplayer cursors and click interactivity—zero backend mutation.
 */
import type { PeerStreamHandle, PeerStreamTelemetry } from '../../api/peers'
import type { CanvasGroup, RemoteCursorInfo, RemotePeer, StreamLodTier } from '../../types'

export type DemoSceneKind =
  | 'ios-cards'
  | 'ios-pip'
  | 'ios-chat'
  | 'ios-particles'
  | 'ios-thinking'
  | 'ios-widget'
  | 'mac-studio'
  | 'win-ops'

export interface DemoFleetBundle {
  groups: CanvasGroup[]
  peers: RemotePeer[]
  sceneByPeer: Record<string, DemoSceneKind>
}

export function buildDemoFleet(): DemoFleetBundle {
  const gMobile: CanvasGroup = {
    id: 'demo-grp-mobile',
    name: '移动体验矩阵',
    color: '#0071e3',
    x: 48,
    y: 48,
    width: 672,
    height: 824,
    collapsed: false,
    z_index: 1,
  }
  const gDesktop: CanvasGroup = {
    id: 'demo-grp-desktop',
    name: '桌面协同工作站',
    color: '#10b981',
    x: 768,
    y: 48,
    width: 456,
    height: 824,
    collapsed: false,
    z_index: 1,
  }

  const now = new Date().toISOString()
  const basePeer = (
    id: string,
    name: string,
    kind: 'mobile' | 'desktop',
    groupId: string,
    x: number,
    y: number,
    w: number,
    h: number,
    color: string,
    logo: string,
    code: string,
  ): RemotePeer => ({
    id,
    name,
    base_url: `demo://${id}`,
    device_kind: kind,
    connect_code: code,
    logo,
    color,
    trust_mode: 'permanent',
    group_id: groupId,
    canvas_x: x,
    canvas_y: y,
    canvas_w: w,
    canvas_h: h,
    z_index: 2,
    notes: 'Demo showcase device',
    binding: `demo-bind-${id}`,
    has_key: true,
    has_pin: false,
    permissions: { direct: true, control: true, keyboard: true, shortcuts: true, clipboard: true },
    last_seen_at: now,
    created_at: now,
    updated_at: now,
  })

  // 3×2 iPhone prototype showcase grid (clean, airy, uniform!)
  const mw = 192
  const mh = 360
  const mx0 = 72
  const my0 = 112
  const mgap = 24

  // 1×2 Desktop workstation stack aligned cleanly to the right
  const dw = 408
  const dh = 264
  const dx0 = 792
  const dy0 = 112

  const peers: RemotePeer[] = [
    basePeer('demo-m1', 'iPhone 16 Pro · 发现流', 'mobile', gMobile.id, mx0, my0, mw, mh, '#0071e3', 'spark', '801001001'),
    basePeer('demo-m2', 'iPhone 16 Pro · Pip 习惯', 'mobile', gMobile.id, mx0 + (mw + mgap), my0, mw, mh, '#f59e0b', 'orbit', '801001002'),
    basePeer('demo-m3', 'iPhone 16 Pro · AI 助手', 'mobile', gMobile.id, mx0 + (mw + mgap) * 2, my0, mw, mh, '#6366f1', 'bolt', '801001003'),
    basePeer('demo-m4', 'iPhone 16 · 粒子可视化', 'mobile', gMobile.id, mx0, my0 + mh + mgap, mw, mh, '#e11d48', 'grid', '801001004'),
    basePeer('demo-m5', 'iPhone 16 · 深度思考', 'mobile', gMobile.id, mx0 + (mw + mgap), my0 + mh + mgap, mw, mh, '#0f172a', 'cpu', '801001005'),
    basePeer('demo-m6', 'iPhone 16 · 组件面板', 'mobile', gMobile.id, mx0 + (mw + mgap) * 2, my0 + mh + mgap, mw, mh, '#8b5cf6', 'shield', '801001006'),
    basePeer('demo-d1', 'Mac Studio · 协同设计台', 'desktop', gDesktop.id, dx0, dy0, dw, dh, '#10b981', 'fold', '802002001'),
    basePeer('demo-d2', 'Windows 主机 · 自动化编排', 'desktop', gDesktop.id, dx0, dy0 + dh + mgap, dw, dh, '#0071e3', 'terminal', '802002002'),
  ]

  const sceneByPeer: Record<string, DemoSceneKind> = {
    'demo-m1': 'ios-cards',
    'demo-m2': 'ios-pip',
    'demo-m3': 'ios-chat',
    'demo-m4': 'ios-particles',
    'demo-m5': 'ios-thinking',
    'demo-m6': 'ios-widget',
    'demo-d1': 'mac-studio',
    'demo-d2': 'win-ops',
  }

  return { groups: [gMobile, gDesktop], peers, sceneByPeer }
}

function drawRoundedRect(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number) {
  ctx.beginPath()
  ctx.roundRect(x, y, w, h, r)
}

function drawIosStatusBar(ctx: CanvasRenderingContext2D, w: number, darkText = true) {
  ctx.save()
  ctx.fillStyle = darkText ? '#1d1d1f' : '#ffffff'
  ctx.font = '600 11px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif'
  ctx.textBaseline = 'middle'
  ctx.fillText('9:41', 18, 18)

  // Dynamic Island pill
  ctx.fillStyle = '#09090b'
  drawRoundedRect(ctx, w / 2 - 30, 9, 60, 17, 9)
  ctx.fill()

  // Signal + Battery
  const bx = w - 34
  ctx.fillStyle = darkText ? '#1d1d1f' : '#ffffff'
  ctx.fillRect(bx - 16, 17, 2.5, 5)
  ctx.fillRect(bx - 12, 15, 2.5, 7)
  ctx.fillRect(bx - 8, 13, 2.5, 9)
  ctx.strokeStyle = darkText ? 'rgba(29,29,31,0.45)' : 'rgba(255,255,255,0.55)'
  ctx.lineWidth = 1.2
  drawRoundedRect(ctx, bx, 13, 18, 9.5, 2.5)
  ctx.stroke()
  ctx.fillStyle = '#34c759'
  drawRoundedRect(ctx, bx + 1.8, 14.8, 13, 6, 1.5)
  ctx.fill()
  ctx.restore()
}

function renderDemoScene(
  ctx: CanvasRenderingContext2D,
  w: number,
  h: number,
  scene: DemoSceneKind,
  tSec: number,
  ripples: Array<{ x: number; y: number; born: number }>,
) {
  ctx.clearRect(0, 0, w, h)

  if (scene === 'ios-cards') {
    const bg = ctx.createLinearGradient(0, 0, 0, h)
    bg.addColorStop(0, '#f5f6ff')
    bg.addColorStop(0.55, '#ffffff')
    bg.addColorStop(1, '#f8fafc')
    ctx.fillStyle = bg
    ctx.fillRect(0, 0, w, h)
    drawIosStatusBar(ctx, w, true)

    // Perspective stack of colorful pastel app tiles
    const colors = ['#60a5fa', '#f472b6', '#fbbf24', '#34d399', '#a78bfa', '#fb7185', '#38bdf8', '#fb923c']
    for (let row = 0; row < 5; row++) {
      const p = ((row + (tSec * 0.28) % 1) / 5)
      const scale = 0.45 + p * 0.6
      const y = 52 + p * 168
      const cols = 3
      const cardW = 54 * scale
      const cardH = 44 * scale
      const gap = 10 * scale
      const totalW = cols * cardW + (cols - 1) * gap
      const startX = (w - totalW) / 2
      ctx.globalAlpha = Math.min(1, p * 1.4) * (1 - Math.max(0, p - 0.78) * 3.5)
      for (let c = 0; c < cols; c++) {
        const col = colors[(row * 3 + c) % colors.length]
        ctx.fillStyle = col
        drawRoundedRect(ctx, startX + c * (cardW + gap), y, cardW, cardH, 10 * scale)
        ctx.fill()
        ctx.fillStyle = 'rgba(255,255,255,0.45)'
        drawRoundedRect(ctx, startX + c * (cardW + gap) + 6 * scale, y + 6 * scale, cardW * 0.45, 7 * scale, 3 * scale)
        ctx.fill()
      }
    }
    ctx.globalAlpha = 1

    // Soft floating character orb
    const bob = Math.sin(tSec * 2.4) * 4
    const orbG = ctx.createRadialGradient(w / 2 - 6, 266 + bob, 4, w / 2, 274 + bob, 32)
    orbG.addColorStop(0, '#c4b5fd')
    orbG.addColorStop(1, '#818cf8')
    ctx.fillStyle = orbG
    ctx.beginPath()
    ctx.arc(w / 2, 274 + bob, 26, 0, Math.PI * 2)
    ctx.fill()

    ctx.fillStyle = '#1d1d1f'
    ctx.font = '600 13px -apple-system, sans-serif'
    ctx.textAlign = 'center'
    ctx.fillText('Discover Apps', w / 2, 324)
    ctx.fillStyle = '#86868b'
    ctx.font = '400 10.5px -apple-system, sans-serif'
    ctx.fillText('Live synced across fleet', w / 2, 342)
    ctx.textAlign = 'left'
  } else if (scene === 'ios-pip') {
    const bg = ctx.createLinearGradient(0, 0, 0, h)
    bg.addColorStop(0, '#fed7aa')
    bg.addColorStop(0.42, '#ffedd5')
    bg.addColorStop(0.76, '#ffffff')
    bg.addColorStop(1, '#ffffff')
    ctx.fillStyle = bg
    ctx.fillRect(0, 0, w, h)
    drawIosStatusBar(ctx, w, true)

    ctx.fillStyle = '#1d1d1f'
    ctx.font = '700 32px -apple-system, BlinkMacSystemFont, sans-serif'
    ctx.textAlign = 'center'
    ctx.fillText('Pip', w / 2, 108)
    ctx.fillStyle = '#7c2d12'
    ctx.font = '500 11.5px -apple-system, sans-serif'
    ctx.fillText('Daily habits', w / 2, 130)
    ctx.fillStyle = '#a16207'
    ctx.globalAlpha = 0.72
    ctx.font = '400 10px -apple-system, sans-serif'
    ctx.fillText('One gentle step at a time', w / 2, 166)
    ctx.globalAlpha = 1

    // Animated habit progress bars
    const habits = [
      { label: 'Morning Focus', pct: 0.78 + Math.sin(tSec * 1.1) * 0.08, col: '#f97316' },
      { label: 'Design Review', pct: 0.62 + Math.cos(tSec * 0.9) * 0.1, col: '#fb923c' },
      { label: 'Deep Work', pct: 0.88, col: '#ea580c' },
    ]
    ctx.textAlign = 'left'
    habits.forEach((hb, i) => {
      const y = 216 + i * 52
      ctx.fillStyle = 'rgba(255,255,255,0.88)'
      drawRoundedRect(ctx, 20, y, w - 40, 40, 12)
      ctx.fill()
      ctx.fillStyle = '#1d1d1f'
      ctx.font = '500 11px -apple-system, sans-serif'
      ctx.fillText(hb.label, 32, y + 16)
      ctx.fillStyle = '#f3f4f6'
      drawRoundedRect(ctx, 32, y + 25, w - 64, 5, 3)
      ctx.fill()
      ctx.fillStyle = hb.col
      drawRoundedRect(ctx, 32, y + 25, (w - 64) * Math.min(1, hb.pct), 5, 3)
      ctx.fill()
    })
  } else if (scene === 'ios-chat') {
    ctx.fillStyle = '#fbfbfd'
    ctx.fillRect(0, 0, w, h)
    drawIosStatusBar(ctx, w, true)

    // 3 pastel avatars
    const avCols = ['#93c5fd', '#818cf8', '#fdba74']
    avCols.forEach((c, idx) => {
      const cx = w / 2 + (idx - 1) * 44
      const r = idx === 1 ? 18 : 13
      ctx.fillStyle = c
      ctx.beginPath()
      ctx.arc(cx, 66, r, 0, Math.PI * 2)
      ctx.fill()
    })
    ctx.fillStyle = '#1d1d1f'
    ctx.font = '600 11px -apple-system, sans-serif'
    ctx.textAlign = 'center'
    ctx.fillText('Small Works', w / 2, 98)
    ctx.textAlign = 'left'

    // Chat bubbles
    ctx.fillStyle = '#f1f5f9'
    drawRoundedRect(ctx, 18, 122, w - 48, 56, 14)
    ctx.fill()
    ctx.fillStyle = '#475569'
    ctx.font = '400 10.5px -apple-system, sans-serif'
    ctx.fillText('Ask me anything — I can sync', 28, 144)
    ctx.fillText('all 8 devices in one click.', 28, 160)

    ctx.fillStyle = '#0071e3'
    drawRoundedRect(ctx, 48, 196, w - 66, 36, 14)
    ctx.fill()
    ctx.fillStyle = '#ffffff'
    ctx.fillText('Run UI regression flow', 60, 218)

    // Live pulsing response card
    ctx.fillStyle = '#ffffff'
    ctx.strokeStyle = '#e2e8f0'
    ctx.lineWidth = 1
    drawRoundedRect(ctx, 18, 250, w - 36, 72, 14)
    ctx.fill()
    ctx.stroke()
    ctx.fillStyle = '#10b981'
    ctx.beginPath()
    ctx.arc(32, 270, 4, 0, Math.PI * 2)
    ctx.fill()
    ctx.fillStyle = '#1d1d1f'
    ctx.font = '600 10.5px -apple-system, sans-serif'
    ctx.fillText('Coordinating 6 iPhones…', 42, 273)
    const prog = (tSec * 0.25) % 1
    ctx.fillStyle = '#e2e8f0'
    drawRoundedRect(ctx, 30, 294, w - 60, 6, 3)
    ctx.fill()
    ctx.fillStyle = '#0071e3'
    drawRoundedRect(ctx, 30, 294, (w - 60) * prog, 6, 3)
    ctx.fill()
  } else if (scene === 'ios-particles') {
    ctx.fillStyle = '#ffffff'
    ctx.fillRect(0, 0, w, h)
    drawIosStatusBar(ctx, w, true)

    // Swirling magenta-rose particle cloud (inspired by bottom-left of reference)
    const cx = w / 2
    const cy = h * 0.52
    for (let i = 0; i < 160; i++) {
      const a = i * 2.39996 + tSec * (0.22 + (i % 5) * 0.04)
      const rad = Math.sqrt(i / 160) * (w * 0.43) * (0.9 + 0.1 * Math.sin(tSec * 1.5 + i))
      const px = cx + Math.cos(a) * rad
      const py = cy + Math.sin(a) * rad * 1.18
      ctx.fillStyle = i % 3 === 0 ? '#be185d' : i % 3 === 1 ? '#ec4899' : '#831843'
      ctx.globalAlpha = 0.28 + 0.65 * (1 - rad / (w * 0.48))
      ctx.beginPath()
      ctx.arc(px, py, i % 4 === 0 ? 2.1 : 1.35, 0, Math.PI * 2)
      ctx.fill()
    }
    ctx.globalAlpha = 1
  } else if (scene === 'ios-thinking') {
    ctx.fillStyle = '#fbfbfd'
    ctx.fillRect(0, 0, w, h)
    drawIosStatusBar(ctx, w, true)

    // Cancel pill
    ctx.fillStyle = '#ffffff'
    ctx.strokeStyle = '#e5e7eb'
    drawRoundedRect(ctx, 16, 42, 52, 24, 12)
    ctx.fill()
    ctx.stroke()
    ctx.fillStyle = '#1d1d1f'
    ctx.font = '500 10.5px -apple-system, sans-serif'
    ctx.fillText('Cancel', 26, 58)

    // Dot-matrix ring loader (inspired by bottom-center of reference)
    const cx = w / 2
    const cy = h * 0.49
    const grid = 11
    const step = 11
    const startX = cx - ((grid - 1) * step) / 2
    const startY = cy - ((grid - 1) * step) / 2
    for (let gx = 0; gx < grid; gx++) {
      for (let gy = 0; gy < grid; gy++) {
        const x = startX + gx * step
        const y = startY + gy * step
        const dist = Math.hypot(x - cx, y - cy)
        const ang = Math.atan2(y - cy, x - cx)
        const ring = Math.exp(-Math.pow((dist - 34) / 11, 2))
        const wave = 0.5 + 0.5 * Math.cos(ang - tSec * 3.1)
        const alpha = 0.08 + ring * wave * 0.85
        ctx.fillStyle = `rgba(24, 24, 27, ${alpha.toFixed(2)})`
        ctx.beginPath()
        ctx.arc(x, y, 1.3 + ring * wave * 1.4, 0, Math.PI * 2)
        ctx.fill()
      }
    }
    ctx.fillStyle = '#6e6e73'
    ctx.font = '500 11px -apple-system, sans-serif'
    ctx.textAlign = 'center'
    ctx.fillText('Thinking it through', cx, cy + 84)
    ctx.textAlign = 'left'
  } else if (scene === 'ios-widget') {
    // Blurred dark wallpaper top peeking behind frosted white sheet
    const topG = ctx.createLinearGradient(0, 0, w, 90)
    topG.addColorStop(0, '#3f342c')
    topG.addColorStop(1, '#1e293b')
    ctx.fillStyle = topG
    ctx.fillRect(0, 0, w, 92)
    drawIosStatusBar(ctx, w, false)

    // Peeking app icons
    const peekCols = ['#22c55e', '#f59e0b', '#38bdf8', '#a855f7']
    peekCols.forEach((c, i) => {
      ctx.fillStyle = c
      drawRoundedRect(ctx, 22 + i * 44, 42, 32, 32, 8)
      ctx.fill()
    })

    // Crisp white iOS sheet
    ctx.fillStyle = '#ffffff'
    drawRoundedRect(ctx, 0, 74, w, h - 74, 20)
    ctx.fill()
    ctx.fillStyle = '#1d1d1f'
    ctx.font = '700 18px -apple-system, sans-serif'
    ctx.textAlign = 'center'
    ctx.fillText('Your widget', w / 2, 136)
    ctx.fillStyle = '#86868b'
    ctx.font = '400 10.5px -apple-system, sans-serif'
    ctx.fillText('Live multi-device sync preview', w / 2, 156)
    ctx.textAlign = 'left'

    // Interactive widget preview tiles
    ctx.fillStyle = '#f5f5f7'
    drawRoundedRect(ctx, 18, 182, w - 36, 76, 16)
    ctx.fill()
    ctx.fillStyle = '#0071e3'
    ctx.font = '600 11px -apple-system, sans-serif'
    ctx.fillText('Active Fleet', 32, 208)
    ctx.fillStyle = '#1d1d1f'
    ctx.font = '700 22px -apple-system, sans-serif'
    ctx.fillText('8 / 8 Online', 32, 238)

    ctx.fillStyle = '#f5f5f7'
    drawRoundedRect(ctx, 18, 272, w - 36, 58, 16)
    ctx.fill()
    ctx.fillStyle = '#10b981'
    ctx.font = '600 11px -apple-system, sans-serif'
    ctx.fillText('Bandwidth Saved · 94%', 32, 305)
  } else if (scene === 'mac-studio') {
    const bg = ctx.createLinearGradient(0, 0, w, h)
    bg.addColorStop(0, '#eef4ff')
    bg.addColorStop(0.5, '#f8fafc')
    bg.addColorStop(1, '#ecfdf5')
    ctx.fillStyle = bg
    ctx.fillRect(0, 0, w, h)

    // macOS top menu bar
    ctx.fillStyle = 'rgba(255,255,255,0.82)'
    ctx.fillRect(0, 0, w, 24)
    ctx.fillStyle = '#1d1d1f'
    ctx.font = '600 10.5px -apple-system, sans-serif'
    ctx.fillText('Runfold Studio   File   Edit   Canvas   Fleet', 14, 15)

    // Floating macOS window
    ctx.fillStyle = '#ffffff'
    ctx.shadowColor = 'rgba(15,23,42,0.08)'
    ctx.shadowBlur = 18
    drawRoundedRect(ctx, 24, 40, w - 48, h - 64, 14)
    ctx.fill()
    ctx.shadowBlur = 0

    // Traffic lights
    ;['#ff5f57', '#febc2e', '#28c840'].forEach((c, i) => {
      ctx.fillStyle = c
      ctx.beginPath()
      ctx.arc(40 + i * 14, 56, 4.2, 0, Math.PI * 2)
      ctx.fill()
    })

    // Live animated waveform telemetry inside Mac Studio window
    ctx.strokeStyle = '#0071e3'
    ctx.lineWidth = 2
    ctx.beginPath()
    for (let x = 44; x < w - 44; x += 6) {
      const y = 138 + Math.sin(x * 0.045 + tSec * 2.5) * 18 + Math.cos(x * 0.02 - tSec) * 10
      if (x === 44) ctx.moveTo(x, y)
      else ctx.lineTo(x, y)
    }
    ctx.stroke()

    // Status pills
    ctx.fillStyle = '#f1f5f9'
    drawRoundedRect(ctx, 44, 184, 150, 44, 10)
    ctx.fill()
    drawRoundedRect(ctx, 206, 184, 150, 44, 10)
    ctx.fill()
    ctx.fillStyle = '#64748b'
    ctx.font = '500 10px -apple-system, sans-serif'
    ctx.fillText('Sync Latency', 56, 200)
    ctx.fillText('Connected Nodes', 218, 200)
    ctx.fillStyle = '#0f172a'
    ctx.font = '700 14px -apple-system, sans-serif'
    ctx.fillText('11 ms · LAN', 56, 218)
    ctx.fillText('6 iOS + 2 PC', 218, 218)
  } else {
    // win-ops
    ctx.fillStyle = '#0f172a'
    ctx.fillRect(0, 0, w, h)
    ctx.fillStyle = '#1e293b'
    drawRoundedRect(ctx, 18, 18, w - 36, h - 36, 14)
    ctx.fill()

    ctx.fillStyle = '#e2e8f0'
    ctx.font = '600 12px -apple-system, sans-serif'
    ctx.fillText('Runfold Orchestrator · Multi-Device Runner', 34, 46)

    const steps = ['1. Sync UI Snapshots (6 Phones)', '2. Verify Touch & Gesture Parity', '3. Stream Telemetry to Canvas', '4. Auto-Hibernate Offscreen Nodes']
    const activeIdx = Math.floor(tSec * 0.7) % steps.length
    steps.forEach((st, i) => {
      const y = 70 + i * 38
      ctx.fillStyle = i === activeIdx ? 'rgba(0, 113, 227, 0.25)' : 'rgba(255,255,255,0.04)'
      drawRoundedRect(ctx, 32, y, w - 64, 30, 8)
      ctx.fill()
      ctx.fillStyle = i <= activeIdx ? '#34d399' : '#64748b'
      ctx.beginPath()
      ctx.arc(46, y + 15, 4, 0, Math.PI * 2)
      ctx.fill()
      ctx.fillStyle = i === activeIdx ? '#ffffff' : '#cbd5e1'
      ctx.font = '500 11px -apple-system, sans-serif'
      ctx.fillText(st, 58, y + 19)
    })
  }

  // Interactive click ripples
  for (const r of ripples) {
    const age = (performance.now() - r.born) / 650
    if (age >= 0 && age < 1) {
      ctx.strokeStyle = `rgba(0, 113, 227, ${(1 - age) * 0.75})`
      ctx.lineWidth = 2
      ctx.beginPath()
      ctx.arc(r.x * w, r.y * h, 6 + age * 26, 0, Math.PI * 2)
      ctx.stroke()
    }
  }
}

export function createDemoStreamHandle(
  peer: RemotePeer,
  scene: DemoSceneKind,
  onTelemetry: (t: PeerStreamTelemetry) => void,
): PeerStreamHandle {
  let canvas: HTMLCanvasElement | null = null
  let lod: StreamLodTier = 'preview'
  let closed = false
  let rafId = 0
  let lastFrame = 0
  let lastTel = 0
  const seed = peer.id.split('').reduce((a, c) => a + c.charCodeAt(0), 0)
  const ripples: Array<{ x: number; y: number; born: number }> = []
  let userCursor: { x: number; y: number; ts: number } | null = null

  const baseW = peer.device_kind === 'mobile' ? 288 : 540
  const baseH = peer.device_kind === 'mobile' ? 498 : 308

  const emitTelemetry = (tSec: number) => {
    const cursors: RemoteCursorInfo[] = []
    if (scene === 'ios-chat' || scene === 'mac-studio' || scene === 'ios-cards') {
      cursors.push({
        id: 'collab-lin',
        label: '设计师 Lin',
        color: '#0071e3',
        logo: 'spark',
        device_kind: 'desktop',
        x: 0.5 + Math.cos(tSec * 0.9 + seed) * 0.28,
        y: 0.52 + Math.sin(tSec * 1.2 + seed) * 0.22,
        clicking: Math.sin(tSec * 2.2 + seed) > 0.88,
      })
    }
    if (scene === 'win-ops' || scene === 'ios-widget') {
      cursors.push({
        id: 'collab-kai',
        label: '测试员 Kai',
        color: '#10b981',
        logo: 'bolt',
        device_kind: 'mobile',
        x: 0.48 + Math.sin(tSec * 0.8 + seed) * 0.26,
        y: 0.46 + Math.cos(tSec * 1.1 + seed) * 0.24,
        clicking: false,
      })
    }
    if (userCursor && performance.now() - userCursor.ts < 3000) {
      cursors.push({
        id: 'collab-me',
        label: '本机演示',
        color: '#e11d48',
        logo: 'fold',
        device_kind: 'desktop',
        x: userCursor.x,
        y: userCursor.y,
        clicking: false,
      })
    }
    onTelemetry({
      status: lod === 'paused' ? 'paused' : 'live',
      transport: 'ws',
      profile: lod,
      width: baseW,
      height: baseH,
      fps: lod === 'paused' ? 0 : lod === 'micro' ? 8 : 30,
      bytesPerSec: lod === 'paused' ? 0 : lod === 'micro' ? 14_000 : 42_000,
      totalBytes: 0,
      controlAllowed: true,
      keyboardAllowed: true,
      shortcutsAllowed: true,
      clipboardAllowed: true,
      monitors: 1,
      monitor: 0,
      localBusy: false,
      remoteCursors: cursors,
    })
  }

  const loop = (now: number) => {
    if (closed) return
    const minInterval = lod === 'micro' ? 140 : 33
    if (lod !== 'paused' && now - lastFrame >= minInterval) {
      lastFrame = now
      const tSec = now / 1000
      if (canvas) {
        if (canvas.width !== baseW || canvas.height !== baseH) {
          canvas.width = baseW
          canvas.height = baseH
        }
        const ctx = canvas.getContext('2d')
        if (ctx) {
          renderDemoScene(ctx, baseW, baseH, scene, tSec, ripples)
        }
      }
      if (now - lastTel >= 180) {
        lastTel = now
        emitTelemetry(tSec)
      }
    }
    rafId = requestAnimationFrame(loop)
  }

  emitTelemetry(performance.now() / 1000)
  rafId = requestAnimationFrame(loop)

  return {
    attachCanvas: (el) => {
      canvas = el
      if (canvas && lod !== 'paused') {
        canvas.width = baseW
        canvas.height = baseH
        const ctx = canvas.getContext('2d')
        if (ctx) renderDemoScene(ctx, baseW, baseH, scene, performance.now() / 1000, ripples)
      }
    },
    setLod: (next) => {
      lod = next
      emitTelemetry(performance.now() / 1000)
    },
    sendInput: (action, payload) => {
      if (payload && (action === 'down' || action === 'move' || action === 'hover') && typeof payload.x === 'number' && typeof payload.y === 'number') {
        userCursor = { x: payload.x, y: payload.y, ts: performance.now() }
        if (action === 'down') {
          ripples.push({ x: payload.x, y: payload.y, born: performance.now() })
          if (ripples.length > 6) ripples.shift()
        }
      }
      return true
    },
    sendCursor: (x, y) => {
      userCursor = { x, y, ts: performance.now() }
      return true
    },
    switchMonitor: async (index) => ({ ok: true, monitor: index, monitors: 1 }),
    listWindows: async () => ({ ok: true, windows: [] }),
    focusWindow: async () => ({ ok: true }),
    pushClipboard: async () => ({ ok: true }),
    close: () => {
      closed = true
      cancelAnimationFrame(rafId)
    },
  }
}
