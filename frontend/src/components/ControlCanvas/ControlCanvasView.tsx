import * as Dialog from '@radix-ui/react-dialog'
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  Bell,
  FolderMinus,
  FolderPlus,
  Hand,
  LayoutGrid,
  Leaf,
  Maximize2,
  Monitor,
  MousePointer2,
  Play,
  Plus,
  Power,
  QrCode,
  Redo2,
  RefreshCw,
  Search,
  SlidersHorizontal,
  Smartphone,
  Sparkles,
  Trash2,
  Undo2,
  Zap,
} from 'lucide-react'
import { openPeerStream, peersApi, type PeerStreamHandle, type PeerStreamTelemetry } from '../../api/peers'
import { t } from '../../locale'
import type {
  ActiveRunInfo,
  ApprovalItem,
  CanvasGroup,
  CanvasPrefs,
  DeviceIdentity,
  RemotePeer,
  StreamLodTier,
} from '../../types'
import { DEVICE_COLOR_PRESETS } from '../ui/DeviceIdentityMark'
import { ErrorBoundary } from '../ui/ErrorBoundary'
import { SimpleSelect } from '../ui/select'
import { AddDeviceModal } from './AddDeviceModal'
import { ApprovalsDrawer } from './ApprovalsDrawer'
import { CanvasScrollbars } from './CanvasScrollbars'
import { buildDemoFleet, createDemoStreamHandle, type DemoSceneKind } from './demoFleet'
import {
  autoTidyLayout,
  clampZoom,
  computeLodTier,
  computeSmartSnap,
  computeVisibleIds,
  estimateBandwidthSavingsPct,
  findNextCleanSlot,
  fitBoundsToViewport,
  GRID_STEP,
  screenToWorld,
  tidySelectedPeers,
  zoomAroundPoint,
  type SnapGuide,
  type ViewportTransform,
  type WorldRect,
} from './canvasMath'
import { DeviceNodeCard } from './DeviceNodeCard'
import { FocusedRemoteStage } from './FocusedRemoteStage'
import { GroupFrameNode } from './GroupFrameNode'
import './control-canvas.css'

export interface ControlCanvasProps {
  approvals: ApprovalItem[]
  activeRuns: ActiveRunInfo[]
  onRefresh: () => Promise<void>
  onOpenMobileModal: () => void
  onNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void
}

const DEFAULT_PREFS: CanvasPrefs = {
  x: 0,
  y: 0,
  zoom: 0.9,
  snap_enabled: true,
  show_grid: true,
  show_cursors: true,
  show_minimap: false,
  bandwidth_mode: 'auto',
}

function sanitizePeer(raw: RemotePeer): RemotePeer {
  const isMob = raw.device_kind === 'mobile'
  return {
    ...raw,
    name: String(raw.name || '远程设备'),
    device_kind: isMob ? 'mobile' : 'desktop',
    canvas_x: Number.isFinite(raw.canvas_x) ? raw.canvas_x : 72,
    canvas_y: Number.isFinite(raw.canvas_y) ? raw.canvas_y : 72,
    canvas_w: Number.isFinite(raw.canvas_w) && raw.canvas_w > 60 ? raw.canvas_w : (isMob ? 184 : 360),
    canvas_h: Number.isFinite(raw.canvas_h) && raw.canvas_h > 60 ? raw.canvas_h : (isMob ? 348 : 236),
    group_id: String(raw.group_id || ''),
    logo: String(raw.logo || 'fold'),
    color: String(raw.color || '#365ce5'),
  }
}

function fmtTotalBitrate(bps: number): string {
  if (!Number.isFinite(bps) || bps < 512) return '0 KB/s'
  if (bps < 1024 * 1024) return `${Math.round(bps / 1024)} KB/s`
  return `${(bps / (1024 * 1024)).toFixed(2)} MB/s`
}

const ControlCanvasInner: React.FC<ControlCanvasProps> = ({
  approvals,
  activeRuns,
  onRefresh,
  onOpenMobileModal,
  onNotify,
}) => {
  const stageRef = useRef<HTMLDivElement | null>(null)
  const [stageSize, setStageSize] = useState({ w: 1200, h: 720 })

  const [peers, setPeers] = useState<RemotePeer[]>([])
  const [groups, setGroups] = useState<CanvasGroup[]>([])
  const [prefs, setPrefs] = useState<CanvasPrefs>(DEFAULT_PREFS)
  const [localId, setLocalId] = useState<DeviceIdentity | null>(null)
  const [loading, setLoading] = useState(true)

  const [viewport, setViewport] = useState<ViewportTransform>({ x: 32, y: 32, zoom: 0.9 })
  const viewportRef = useRef(viewport)
  viewportRef.current = viewport

  const [tool, setTool] = useState<'select' | 'hand'>('select')
  const [spacePan, setSpacePan] = useState(false)
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set())
  const [hoveredPeerId, setHoveredPeerId] = useState('')
  const [focusedPeerId, setFocusedPeerId] = useState('')
  const [focusQuality, setFocusQuality] = useState<StreamLodTier>('clear')

  const [query, setQuery] = useState('')
  const [searchIdx, setSearchIdx] = useState(0)
  const searchInputRef = useRef<HTMLInputElement | null>(null)
  const [filterKind, setFilterKind] = useState<'all' | 'desktop' | 'mobile'>('all')
  const [filterGroup, setFilterGroup] = useState('')

  const [snapGuides, setSnapGuides] = useState<SnapGuide[]>([])
  const [dropGroupId, setDropGroupId] = useState('')
  const [addModalOpen, setAddModalOpen] = useState(false)
  const [pairingPeer, setPairingPeer] = useState<RemotePeer | undefined>(undefined)
  const [approvalsOpen, setApprovalsOpen] = useState(false)
  const [filterOpen, setFilterOpen] = useState(false)
  const [marquee, setMarquee] = useState<{ x: number; y: number; w: number; h: number } | null>(null)
  const [contextMenu, setContextMenu] = useState<{ x: number; y: number; mode: 'canvas' | 'peer' | 'selection'; peer?: RemotePeer } | null>(null)
  const [deleteConfirmPeers, setDeleteConfirmPeers] = useState<RemotePeer[] | null>(null)
  const [demoMode, setDemoMode] = useState(false)
  const demoModeRef = useRef(false)
  demoModeRef.current = demoMode
  const demoScenesRef = useRef<Record<string, DemoSceneKind>>({})
  const realSnapshotRef = useRef<{ peers: RemotePeer[]; groups: CanvasGroup[]; viewport: ViewportTransform } | null>(null)

  // Manual start + persistent per-device Auto-Start preferences
  const [autoStartIds, setAutoStartIds] = useState<Set<string>>(() => {
    try {
      const raw = window.localStorage.getItem('runfold.canvas.autostart')
      if (raw) return new Set(JSON.parse(raw) as string[])
    } catch { /* ignore */ }
    return new Set()
  })
  const [startedIds, setStartedIds] = useState<Set<string>>(() => {
    try {
      const raw = window.localStorage.getItem('runfold.canvas.autostart')
      if (raw) return new Set(JSON.parse(raw) as string[])
    } catch { /* ignore */ }
    return new Set()
  })

  // Undo / Redo History Stack
  const undoStackRef = useRef<Array<{ peers: RemotePeer[]; groups: CanvasGroup[] }>>([])
  const redoStackRef = useRef<Array<{ peers: RemotePeer[]; groups: CanvasGroup[] }>>([])
  const [historyTick, setHistoryTick] = useState(0)

  const streamsRef = useRef<Map<string, PeerStreamHandle>>(new Map())
  const openingRef = useRef<Set<string>>(new Set())
  const failedOpeningRef = useRef<Set<string>>(new Set())
  const [streamQueueTick, setStreamQueueTick] = useState(0)
  const [telemetryMap, setTelemetryMap] = useState<Record<string, PeerStreamTelemetry>>({})
  const telemetryPending = useRef<Record<string, PeerStreamTelemetry>>({})
  const telemetryFlushTimer = useRef(0)

  const peersRef = useRef(peers)
  peersRef.current = peers
  const groupsRef = useRef(groups)
  groupsRef.current = groups
  const saveTimerRef = useRef(0)
  const pendingPersistRef = useRef<{
    peers?: RemotePeer[]
    groups?: CanvasGroup[]
    prefs?: Partial<CanvasPrefs>
  } | null>(null)
  const preFilterViewportRef = useRef<ViewportTransform | null>(null)
  const fitOnceRef = useRef(false)

  const hasDevices = peers.length > 0

  const pendingApprovalsCount = useMemo(() => {
    const base = approvals.filter(a => a.status === 'pending').length + activeRuns.filter(r => r.assistance).length
    if (demoMode) return base + 3
    let deviceAlerts = 0
    for (const p of peers) {
      if (!p.has_key) deviceAlerts++
      else {
        const st = telemetryMap[p.id]?.status
        if (st === 'offline' || st === 'error') deviceAlerts++
      }
    }
    return base + deviceAlerts
  }, [approvals, activeRuns, demoMode, peers, telemetryMap])

  const loadCanvas = useCallback(async () => {
    try {
      const data = await peersApi.getCanvas()
      setPeers((data.peers || []).map(sanitizePeer))
      setGroups(data.groups || [])
      if (data.prefs) {
        setPrefs({ ...DEFAULT_PREFS, ...data.prefs })
        if (!fitOnceRef.current) {
          const px = Number(data.prefs.x)
          const py = Number(data.prefs.y)
          const pz = clampZoom(Number(data.prefs.zoom))
          if (Number.isFinite(px) && Number.isFinite(py) && (px !== 0 || py !== 0 || pz !== 0.9)) {
            setViewport({ x: px, y: py, zoom: pz })
            fitOnceRef.current = true
          }
        }
      }
      if (data.local_identity) setLocalId(data.local_identity)
    } catch {
      // Safe fallback in isolated mock environments
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadCanvas()
  }, [loadCanvas])

  useEffect(() => {
    if (focusedPeerId) return
    const el = stageRef.current
    if (!el) return
    const update = () => {
      if (el.clientWidth > 0 && el.clientHeight > 0) {
        setStageSize({ w: el.clientWidth, h: el.clientHeight })
      }
    }
    update()
    const obs = new ResizeObserver(update)
    obs.observe(el)
    return () => obs.disconnect()
  }, [focusedPeerId])

  // Auto-fit once on initial load if peers exist and no saved viewport offset
  useEffect(() => {
    if (loading || fitOnceRef.current || !peers.length || stageSize.w <= 0) return
    fitOnceRef.current = true
    const rects: WorldRect[] = [
      ...peers.map(p => ({ id: p.id, x: p.canvas_x, y: p.canvas_y, w: p.canvas_w, h: p.canvas_h })),
      ...groups.map(g => ({ id: g.id, x: g.x, y: g.y, w: g.collapsed ? 240 : g.width, h: g.collapsed ? 42 : g.height })),
    ]
    setViewport(fitBoundsToViewport(rects, stageSize.w, stageSize.h, 88))
  }, [loading, peers, groups, stageSize.w, stageSize.h])

  const flushPersist = useCallback(() => {
    window.clearTimeout(saveTimerRef.current)
    saveTimerRef.current = 0
    const pending = pendingPersistRef.current
    if (!pending) return
    pendingPersistRef.current = null
    const payload: {
      peers?: Array<{ id: string; canvas_x: number; canvas_y: number; canvas_w: number; canvas_h: number; z_index: number; group_id: string }>
      groups?: Array<{ id: string; x: number; y: number; width: number; height: number; collapsed: boolean; z_index: number }>
      prefs?: Partial<CanvasPrefs>
    } = {}
    if (pending.peers) {
      payload.peers = pending.peers.map(p => ({
        id: p.id,
        canvas_x: p.canvas_x,
        canvas_y: p.canvas_y,
        canvas_w: p.canvas_w,
        canvas_h: p.canvas_h,
        z_index: p.z_index,
        group_id: p.group_id,
      }))
    }
    if (pending.groups) {
      payload.groups = pending.groups.map(g => ({
        id: g.id,
        x: g.x,
        y: g.y,
        width: g.width,
        height: g.height,
        collapsed: g.collapsed,
        z_index: g.z_index,
      }))
    }
    if (pending.prefs) {
      payload.prefs = pending.prefs
    }
    if (payload.peers || payload.groups || payload.prefs) {
      void peersApi.saveLayout(payload).catch(() => {})
    }
  }, [])

  const schedulePersist = useCallback((
    peerList?: RemotePeer[],
    groupList?: CanvasGroup[],
    nextPrefs?: Partial<CanvasPrefs>,
  ) => {
    if (demoModeRef.current) return
    const prev = pendingPersistRef.current || {}
    pendingPersistRef.current = {
      peers: peerList ?? prev.peers,
      groups: groupList ?? prev.groups,
      prefs: nextPrefs ? { ...(prev.prefs || {}), ...nextPrefs } : prev.prefs,
    }
    window.clearTimeout(saveTimerRef.current)
    saveTimerRef.current = window.setTimeout(flushPersist, 380)
  }, [flushPersist])

  useEffect(() => () => flushPersist(), [flushPersist])

  const collapsedGroupIds = useMemo(() => new Set(groups.filter(g => g.collapsed).map(g => g.id)), [groups])
  const hasActiveFilter = Boolean(filterKind !== 'all' || filterGroup)

  const filteredPeers = useMemo(() => {
    return peers.filter(p => {
      if (filterKind !== 'all' && p.device_kind !== filterKind) return false
      if (filterGroup && p.group_id !== filterGroup) return false
      return true
    })
  }, [peers, filterKind, filterGroup])

  // Search-as-Locate: highlights & pans to matches without hiding other devices!
  const searchMatches = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return []
    const qCompact = q.replace(/\s+/g, '')
    return filteredPeers.filter(p => {
      const hay = [p.name, p.connect_code, p.base_url, p.notes].join(' ').toLowerCase()
      const codeCompact = (p.connect_code || '').replace(/\s+/g, '').toLowerCase()
      return hay.includes(q) || (Boolean(qCompact) && codeCompact.includes(qCompact))
    })
  }, [filteredPeers, query])

  const searchMatchIdSet = useMemo(() => new Set(searchMatches.map(p => p.id)), [searchMatches])
  const activeSearchPeer = searchMatches.length > 0 ? searchMatches[searchIdx % searchMatches.length] : undefined

  const renderablePeers = useMemo(
    () => (hasActiveFilter
      ? filteredPeers
      : filteredPeers.filter(p => !p.group_id || !collapsedGroupIds.has(p.group_id) || searchMatchIdSet.has(p.id))),
    [filteredPeers, collapsedGroupIds, hasActiveFilter, searchMatchIdSet],
  )

  // Center viewport smoothly on active search match when query or searchIdx changes
  useEffect(() => {
    if (!activeSearchPeer || stageSize.w <= 0) return
    const nextZoom = Math.max(viewportRef.current.zoom, 0.85)
    setViewport({
      zoom: nextZoom,
      x: stageSize.w / 2 - (activeSearchPeer.canvas_x + activeSearchPeer.canvas_w / 2) * nextZoom,
      y: stageSize.h / 2 - (activeSearchPeer.canvas_y + activeSearchPeer.canvas_h / 2) * nextZoom,
    })
  }, [activeSearchPeer?.id, searchIdx, stageSize.w, stageSize.h])

  // Auto-frame filtered group/kind results and restore original view when filter clears
  useEffect(() => {
    if (hasActiveFilter) {
      if (!preFilterViewportRef.current) {
        preFilterViewportRef.current = { ...viewportRef.current }
      }
      if (filteredPeers.length > 0 && stageSize.w > 0) {
        const rects: WorldRect[] = filteredPeers.map(p => ({
          id: p.id,
          x: p.canvas_x,
          y: p.canvas_y,
          w: p.canvas_w,
          h: p.canvas_h,
        }))
        setViewport(fitBoundsToViewport(rects, stageSize.w, stageSize.h, 96))
      }
    } else if (preFilterViewportRef.current) {
      setViewport(preFilterViewportRef.current)
      preFilterViewportRef.current = null
    }
  }, [hasActiveFilter, filteredPeers, stageSize.w, stageSize.h])

  // Spatial viewport culling (100-device 60fps foundation)
  const visiblePeerIds = useMemo(() => {
    const rects: WorldRect[] = renderablePeers.map(p => ({
      id: p.id,
      x: p.canvas_x,
      y: p.canvas_y,
      w: p.canvas_w,
      h: p.canvas_h,
    }))
    return computeVisibleIds(rects, viewport, stageSize.w, stageSize.h, 180)
  }, [renderablePeers, viewport, stageSize.w, stageSize.h])

  // Adaptive LOD tier per peer with smart overview stream-budget cap
  const lodByPeer = useMemo(() => {
    const map: Record<string, StreamLodTier> = {}
    const visCount = visiblePeerIds.size
    const streamCap = prefs.bandwidth_mode === 'eco' ? 16 : prefs.bandwidth_mode === 'high' ? 48 : 24
    const centerW = screenToWorld(stageSize.w / 2, stageSize.h / 2, viewport)
    const rankedVisible = peers
      .filter(p => !focusedPeerId && visiblePeerIds.has(p.id) && !(p.group_id && collapsedGroupIds.has(p.group_id)))
      .sort((a, b) => {
        if (a.id === hoveredPeerId) return -1
        if (b.id === hoveredPeerId) return 1
        const aSel = selectedIds.has(a.id) ? 1 : 0
        const bSel = selectedIds.has(b.id) ? 1 : 0
        if (aSel !== bSel) return bSel - aSel
        const aKey = a.has_key ? 1 : 0
        const bKey = b.has_key ? 1 : 0
        if (aKey !== bKey) return bKey - aKey
        const da = Math.hypot((a.canvas_x + a.canvas_w / 2) - centerW.x, (a.canvas_y + a.canvas_h / 2) - centerW.y)
        const db = Math.hypot((b.canvas_x + b.canvas_w / 2) - centerW.x, (b.canvas_y + b.canvas_h / 2) - centerW.y)
        return da - db
      })
    const activeBudgetIds = new Set(rankedVisible.slice(0, streamCap).map(p => p.id))

    for (const p of peers) {
      const isFocused = focusedPeerId === p.id
      const isCollapsed = Boolean(p.group_id && collapsedGroupIds.has(p.group_id))
      const isVisible = !focusedPeerId && activeBudgetIds.has(p.id)
      map[p.id] = isFocused
        ? focusQuality
        : computeLodTier({
            visible: isVisible,
            collapsed: isCollapsed,
            focused: false,
            hovered: hoveredPeerId === p.id,
            renderedWidthPx: p.canvas_w * viewport.zoom,
            bandwidthMode: prefs.bandwidth_mode,
            visibleCount: Math.min(visCount, streamCap),
          })
    }
    return map
  }, [peers, focusedPeerId, focusQuality, collapsedGroupIds, visiblePeerIds, hoveredPeerId, selectedIds, viewport, stageSize.w, stageSize.h, prefs.bandwidth_mode])

  const recordTelemetry = useCallback((peerId: string, data: PeerStreamTelemetry) => {
    telemetryPending.current[peerId] = data
    if (!telemetryFlushTimer.current) {
      telemetryFlushTimer.current = window.setTimeout(() => {
        telemetryFlushTimer.current = 0
        const batch = telemetryPending.current
        telemetryPending.current = {}
        setTelemetryMap(prev => ({ ...prev, ...batch }))
      }, 180)
    }
  }, [])

  const ensurePeerStream = useCallback(async (peer: RemotePeer, tier: StreamLodTier) => {
    const existing = streamsRef.current.get(peer.id)
    if (existing) {
      existing.setLod(tier)
      return
    }
    if (tier === 'paused' || openingRef.current.has(peer.id) || failedOpeningRef.current.has(peer.id) || !peer.has_key) return
    const demoScene = demoScenesRef.current[peer.id]
    if (demoModeRef.current && demoScene) {
      const handle = createDemoStreamHandle(peer, demoScene, (tel) => recordTelemetry(peer.id, tel))
      handle.setLod(tier)
      streamsRef.current.set(peer.id, handle)
      return
    }
    if (openingRef.current.size >= 6) return
    openingRef.current.add(peer.id)
    try {
      const creds = await peersApi.credentials(peer.id)
      if (!peersRef.current.some(x => x.id === peer.id)) return
      const ident = {
        label: localId?.device_name || 'Runfold 中控台',
        color: localId?.device_color || '#365ce5',
        logo: localId?.device_logo || 'fold',
        device_kind: 'desktop' as const,
      }
      const handle = openPeerStream({
        creds,
        identity: ident,
        initialLod: tier,
        onTelemetry: (tel) => recordTelemetry(peer.id, tel),
      })
      streamsRef.current.set(peer.id, handle)
      recordTelemetry(peer.id, {
        status: 'connecting',
        transport: 'idle',
        profile: tier,
        width: 0,
        height: 0,
        fps: 0,
        bytesPerSec: 0,
        totalBytes: 0,
        controlAllowed: true,
        keyboardAllowed: true,
        shortcutsAllowed: true,
        clipboardAllowed: true,
        monitors: 1,
        monitor: 0,
        localBusy: false,
        remoteCursors: [],
      })
    } catch (e: any) {
      failedOpeningRef.current.add(peer.id)
      recordTelemetry(peer.id, {
        status: 'offline',
        error: e?.message || '读取凭据失败',
        transport: 'idle',
        profile: tier,
        width: 0,
        height: 0,
        fps: 0,
        bytesPerSec: 0,
        totalBytes: 0,
        controlAllowed: true,
        keyboardAllowed: false,
        shortcutsAllowed: false,
        clipboardAllowed: false,
        monitors: 1,
        monitor: 0,
        localBusy: false,
        remoteCursors: [],
      })
    } finally {
      openingRef.current.delete(peer.id)
      setStreamQueueTick(t => t + 1)
    }
  }, [localId, recordTelemetry])

  useEffect(() => {
    const timer = window.setTimeout(() => {
      const liveSet = new Set(peers.map(p => p.id))
      for (const [pid, handle] of streamsRef.current.entries()) {
        if (!liveSet.has(pid)) {
          handle.close()
          streamsRef.current.delete(pid)
        }
      }
      const ordered = [...peers].sort((a, b) => {
        if (a.id === focusedPeerId) return -1
        if (b.id === focusedPeerId) return 1
        if (a.id === hoveredPeerId) return -1
        if (b.id === hoveredPeerId) return 1
        return Number(lodByPeer[b.id] !== 'paused') - Number(lodByPeer[a.id] !== 'paused')
      })
      for (const p of ordered) {
        const tier = lodByPeer[p.id] || 'paused'
        const isStarted = demoMode || startedIds.has(p.id)
        const handle = streamsRef.current.get(p.id)
        if (!isStarted) {
          if (handle) {
            handle.close()
            streamsRef.current.delete(p.id)
          }
          continue
        }
        if (handle) {
          handle.setLod(tier)
        } else if (tier !== 'paused' && p.has_key) {
          void ensurePeerStream(p, tier)
        }
      }
    }, 80)
    return () => window.clearTimeout(timer)
  }, [peers, lodByPeer, focusedPeerId, hoveredPeerId, ensurePeerStream, streamQueueTick, startedIds, demoMode])

  useEffect(() => {
    return () => {
      window.clearTimeout(telemetryFlushTimer.current)
      for (const h of streamsRef.current.values()) h.close()
      streamsRef.current.clear()
    }
  }, [])

  const fitAll = useCallback(() => {
    if (!renderablePeers.length && !groups.length) return
    const rects: WorldRect[] = [
      ...renderablePeers.map(p => ({ id: p.id, x: p.canvas_x, y: p.canvas_y, w: p.canvas_w, h: p.canvas_h })),
      ...groups.map(g => ({ id: g.id, x: g.x, y: g.y, w: g.collapsed ? 240 : g.width, h: g.collapsed ? 42 : g.height })),
    ]
    const next = fitBoundsToViewport(rects, stageSize.w, stageSize.h, 88)
    setViewport(next)
    schedulePersist(undefined, undefined, { x: next.x, y: next.y, zoom: next.zoom })
  }, [renderablePeers, groups, stageSize.w, stageSize.h, schedulePersist])

  const pushHistory = useCallback(() => {
    undoStackRef.current.push({
      peers: peersRef.current.map(p => ({ ...p })),
      groups: groupsRef.current.map(g => ({ ...g })),
    })
    if (undoStackRef.current.length > 40) undoStackRef.current.shift()
    redoStackRef.current = []
    setHistoryTick(n => n + 1)
  }, [])

  const handleUndo = useCallback(() => {
    const snap = undoStackRef.current.pop()
    if (!snap) return
    redoStackRef.current.push({
      peers: peersRef.current.map(p => ({ ...p })),
      groups: groupsRef.current.map(g => ({ ...g })),
    })
    setPeers(snap.peers)
    setGroups(snap.groups)
    schedulePersist(snap.peers, snap.groups)
    setHistoryTick(n => n + 1)
    onNotify(t('已撤销上一步画布操作', 'Undid last canvas action'), 'info')
  }, [schedulePersist, onNotify])

  const handleRedo = useCallback(() => {
    const snap = redoStackRef.current.pop()
    if (!snap) return
    undoStackRef.current.push({
      peers: peersRef.current.map(p => ({ ...p })),
      groups: groupsRef.current.map(g => ({ ...g })),
    })
    setPeers(snap.peers)
    setGroups(snap.groups)
    schedulePersist(snap.peers, snap.groups)
    setHistoryTick(n => n + 1)
    onNotify(t('已重做画布操作', 'Redid canvas action'), 'info')
  }, [schedulePersist, onNotify])

  const handleStartPeers = useCallback((ids: string[]) => {
    if (!ids.length) return
    for (const id of ids) failedOpeningRef.current.delete(id)
    setStartedIds(prev => {
      const next = new Set(prev)
      for (const id of ids) next.add(id)
      return next
    })
  }, [])

  const handleStopPeers = useCallback((ids: string[]) => {
    if (!ids.length) return
    for (const id of ids) {
      const h = streamsRef.current.get(id)
      if (h) {
        h.close()
        streamsRef.current.delete(id)
      }
    }
    setStartedIds(prev => {
      const next = new Set(prev)
      for (const id of ids) next.delete(id)
      return next
    })
  }, [])

  const handleToggleAutoStart = useCallback((ids: string[], force?: boolean) => {
    if (!ids.length) return
    setAutoStartIds(prev => {
      const next = new Set(prev)
      const shouldEnable = force ?? !ids.every(id => prev.has(id))
      for (const id of ids) {
        if (shouldEnable) next.add(id)
        else next.delete(id)
      }
      try {
        window.localStorage.setItem('runfold.canvas.autostart', JSON.stringify(Array.from(next)))
      } catch { /* ignore */ }
      return next
    })
  }, [])

  const handlePeerAdded = useCallback((rawPeer: RemotePeer) => {
    const basePeer = sanitizePeer(rawPeer)
    const exists = peersRef.current.some(p => p.id === basePeer.id)
    const slot = exists
      ? { x: basePeer.canvas_x, y: basePeer.canvas_y }
      : findNextCleanSlot(basePeer.canvas_w, basePeer.canvas_h, peersRef.current, groupsRef.current)
    const peer: RemotePeer = { ...basePeer, canvas_x: slot.x, canvas_y: slot.y }
    const oldStream = streamsRef.current.get(peer.id)
    if (oldStream) {
      oldStream.close()
      streamsRef.current.delete(peer.id)
    }
    openingRef.current.delete(peer.id)
    failedOpeningRef.current.delete(peer.id)
    // Newly added device starts immediately so the user sees its live screen right away
    setStartedIds(prev => new Set(prev).add(peer.id))
    const nextPeers = exists
      ? peersRef.current.map(p => p.id === peer.id ? peer : p)
      : [...peersRef.current, peer]
    setPeers(nextPeers)
    if (!exists) schedulePersist(nextPeers)
    if (stageSize.w > 0 && stageSize.h > 0) {
      const targetZoom = Math.max(viewportRef.current.zoom, 0.9)
      const nextVp: ViewportTransform = {
        zoom: targetZoom,
        x: stageSize.w / 2 - (peer.canvas_x + peer.canvas_w / 2) * targetZoom,
        y: stageSize.h / 2 - (peer.canvas_y + peer.canvas_h / 2) * targetZoom,
      }
      setViewport(nextVp)
      schedulePersist(undefined, undefined, { x: nextVp.x, y: nextVp.y, zoom: nextVp.zoom })
    }
    setSelectedIds(new Set([peer.id]))
  }, [stageSize.w, stageSize.h, schedulePersist])

  // Capture-phase highest-priority keyboard handler: Space NEVER clicks focused buttons!
  useEffect(() => {
    if (focusedPeerId || !hasDevices) return
    const onKeyDown = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null
      const tag = el?.tagName
      if (tag && ['INPUT', 'TEXTAREA', 'SELECT'].includes(tag)) return
      if (el?.isContentEditable || el?.closest('[role="dialog"]')) return

      if (e.key === 'Escape') {
        setSelectedIds(new Set())
        setContextMenu(null)
        setFilterOpen(false)
        setApprovalsOpen(false)
        setQuery('')
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') {
        e.preventDefault()
        e.stopPropagation()
        if (e.shiftKey) handleRedo()
        else handleUndo()
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'y') {
        e.preventDefault()
        e.stopPropagation()
        handleRedo()
      } else if ((e.ctrlKey || e.metaKey) && (e.key === '=' || e.key === '+' || e.key === '-' || e.key === '0')) {
        e.preventDefault()
        e.stopPropagation()
        if (e.key === '0') fitAll()
        else {
          const factor = e.key === '-' ? 1 / 1.18 : 1.18
          const next = zoomAroundPoint(viewportRef.current, viewportRef.current.zoom * factor, stageSize.w / 2, stageSize.h / 2)
          setViewport(next)
          schedulePersist(undefined, undefined, { x: next.x, y: next.y, zoom: next.zoom })
        }
      } else if (e.code === 'Space') {
        e.preventDefault()
        e.stopPropagation()
        if (document.activeElement instanceof HTMLElement && document.activeElement.tagName === 'BUTTON') {
          document.activeElement.blur()
        }
        setSpacePan(true)
      } else if ((e.key === 'Delete' || e.key === 'Backspace') && selectedIds.size > 0) {
        e.preventDefault()
        e.stopPropagation()
        const targets = peersRef.current.filter(p => selectedIds.has(p.id))
        if (targets.length) setDeleteConfirmPeers(targets)
      } else if (e.key === 'v' || e.key === 'V') {
        setTool('select')
      } else if (e.key === 'h' || e.key === 'H') {
        setTool('hand')
      } else if (e.key === '0' || (e.shiftKey && e.key === '!')) {
        e.preventDefault()
        fitAll()
      } else if (e.key === '1') {
        const next = zoomAroundPoint(viewportRef.current, 1, stageSize.w / 2, stageSize.h / 2)
        setViewport(next)
        schedulePersist(undefined, undefined, { x: next.x, y: next.y, zoom: next.zoom })
      } else if (e.key === '=' || e.key === '+') {
        const next = zoomAroundPoint(viewportRef.current, viewportRef.current.zoom * 1.18, stageSize.w / 2, stageSize.h / 2)
        setViewport(next)
        schedulePersist(undefined, undefined, { x: next.x, y: next.y, zoom: next.zoom })
      } else if (e.key === '-') {
        const next = zoomAroundPoint(viewportRef.current, viewportRef.current.zoom / 1.18, stageSize.w / 2, stageSize.h / 2)
        setViewport(next)
        schedulePersist(undefined, undefined, { x: next.x, y: next.y, zoom: next.zoom })
      }
    }
    const onKeyUp = (e: KeyboardEvent) => {
      if (e.code === 'Space') {
        e.preventDefault()
        setSpacePan(false)
      }
    }
    window.addEventListener('keydown', onKeyDown, { capture: true })
    window.addEventListener('keyup', onKeyUp, { capture: true })
    return () => {
      window.removeEventListener('keydown', onKeyDown, { capture: true })
      window.removeEventListener('keyup', onKeyUp, { capture: true })
    }
  }, [focusedPeerId, hasDevices, stageSize.w, stageSize.h, fitAll, handleUndo, handleRedo, selectedIds, schedulePersist])

  // Native non-passive wheel listener: GUARANTEES zooming/pinching the canvas NEVER zooms the browser page!
  useEffect(() => {
    const el = stageRef.current
    if (!el || focusedPeerId) return
    const onWheel = (e: WheelEvent) => {
      // Always block browser Ctrl+wheel / trackpad pinch zoom anywhere over the canvas stage
      if (e.ctrlKey || e.metaKey) {
        e.preventDefault()
      }
      if (!hasDevices) return
      e.preventDefault()
      if (e.shiftKey && !e.ctrlKey && !e.metaKey) {
        setViewport(vp => {
          const next = { ...vp, x: vp.x - (e.deltaY || e.deltaX) }
          schedulePersist(undefined, undefined, { x: next.x, y: next.y, zoom: next.zoom })
          return next
        })
        return
      }
      const box = el.getBoundingClientRect()
      const sx = e.clientX - box.left
      const sy = e.clientY - box.top
      const factor = Math.exp(-e.deltaY * (e.ctrlKey || e.metaKey ? 0.006 : 0.00145))
      setViewport(vp => {
        const next = zoomAroundPoint(vp, vp.zoom * factor, sx, sy)
        schedulePersist(undefined, undefined, { x: next.x, y: next.y, zoom: next.zoom })
        return next
      })
    }
    el.addEventListener('wheel', onWheel, { passive: false })
    return () => el.removeEventListener('wheel', onWheel)
  }, [focusedPeerId, hasDevices, schedulePersist])

  const handleScrollbarPan = useCallback((nextX: number, nextY: number, commit = false) => {
    if (!hasDevices || !Number.isFinite(nextX) || !Number.isFinite(nextY)) return
    setViewport(vp => {
      const next = { ...vp, x: nextX, y: nextY }
      if (commit) schedulePersist(undefined, undefined, { x: next.x, y: next.y, zoom: next.zoom })
      return next
    })
  }, [hasDevices, schedulePersist])

  // Background panning (Hand / Space / Middle-click) + Marquee Multi-Selection (Select tool drag on empty bg)
  const panDragRef = useRef<{ startX: number; startY: number; origX: number; origY: number } | null>(null)
  const marqueeRef = useRef<{ startX: number; startY: number; boxLeft: number; boxTop: number } | null>(null)
  const handleStagePointerDown = (e: React.PointerEvent) => {
    setContextMenu(null)
    setApprovalsOpen(false)
    if (!hasDevices) return
    const isMiddle = e.button === 1
    const isHand = tool === 'hand' || spacePan
    const onBg = e.target === e.currentTarget || (e.target as HTMLElement).classList.contains('cc-world')
    if (isMiddle || isHand) {
      e.preventDefault()
      panDragRef.current = {
        startX: e.clientX,
        startY: e.clientY,
        origX: viewportRef.current.x,
        origY: viewportRef.current.y,
      }
      ;(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
    } else if (e.button === 0 && onBg) {
      e.preventDefault()
      if (!e.shiftKey) setSelectedIds(new Set())
      const rect = (e.currentTarget as HTMLElement).getBoundingClientRect()
      marqueeRef.current = {
        startX: e.clientX - rect.left,
        startY: e.clientY - rect.top,
        boxLeft: rect.left,
        boxTop: rect.top,
      }
      ;(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
    }
  }

  const handleToggleDemoMode = useCallback(() => {
    setFocusedPeerId('')
    setSelectedIds(new Set())
    setQuery('')
    setFilterKind('all')
    setFilterGroup('')
    if (!demoModeRef.current) {
      realSnapshotRef.current = {
        peers: peersRef.current,
        groups: groupsRef.current,
        viewport: { ...viewportRef.current },
      }
      for (const h of streamsRef.current.values()) h.close()
      streamsRef.current.clear()
      openingRef.current.clear()
      failedOpeningRef.current.clear()
      setTelemetryMap({})

      const bundle = buildDemoFleet()
      demoScenesRef.current = bundle.sceneByPeer
      demoModeRef.current = true
      setDemoMode(true)
      setGroups(bundle.groups)
      setPeers(bundle.peers)
      if (stageSize.w > 0 && stageSize.h > 0) {
        const rects: WorldRect[] = [
          ...bundle.peers.map(p => ({ id: p.id, x: p.canvas_x, y: p.canvas_y, w: p.canvas_w, h: p.canvas_h })),
          ...bundle.groups.map(g => ({ id: g.id, x: g.x, y: g.y, w: g.width, h: g.height })),
        ]
        setViewport(fitBoundsToViewport(rects, stageSize.w, stageSize.h, 88))
      }
      onNotify(t('已进入多机协同演示模式（可自由点击、拖拽、分组与放大体验）', 'Entered interactive multi-device Demo Mode'), 'info')
    } else {
      for (const h of streamsRef.current.values()) h.close()
      streamsRef.current.clear()
      openingRef.current.clear()
      failedOpeningRef.current.clear()
      demoScenesRef.current = {}
      setTelemetryMap({})
      demoModeRef.current = false
      setDemoMode(false)
      const snap = realSnapshotRef.current
      realSnapshotRef.current = null
      if (snap) {
        setGroups(snap.groups)
        setPeers(snap.peers)
        setViewport(snap.viewport)
      } else {
        void loadCanvas()
      }
      onNotify(t('已退出演示模式', 'Exited Demo Mode'), 'info')
    }
  }, [stageSize.w, stageSize.h, loadCanvas, onNotify])

  const handleStagePointerMove = (e: React.PointerEvent) => {
    const drag = panDragRef.current
    if (drag) {
      const nextX = drag.origX + (e.clientX - drag.startX)
      const nextY = drag.origY + (e.clientY - drag.startY)
      setViewport(vp => ({ ...vp, x: nextX, y: nextY }))
      return
    }
    const mq = marqueeRef.current
    if (mq) {
      const curX = e.clientX - mq.boxLeft
      const curY = e.clientY - mq.boxTop
      const x = Math.min(mq.startX, curX)
      const y = Math.min(mq.startY, curY)
      const w = Math.abs(curX - mq.startX)
      const h = Math.abs(curY - mq.startY)
      setMarquee({ x, y, w, h })
      if (w > 4 || h > 4) {
        const vp = viewportRef.current
        const hit = new Set<string>()
        for (const p of peersRef.current) {
          const px = p.canvas_x * vp.zoom + vp.x
          const py = p.canvas_y * vp.zoom + vp.y
          const pw = p.canvas_w * vp.zoom
          const ph = p.canvas_h * vp.zoom
          if (px < x + w && px + pw > x && py < y + h && py + ph > y) {
            hit.add(p.id)
          }
        }
        setSelectedIds(hit)
      }
    }
  }

  const handleStagePointerUp = () => {
    if (marqueeRef.current) {
      marqueeRef.current = null
      setMarquee(null)
    }
    if (!panDragRef.current) return
    panDragRef.current = null
    const vp = viewportRef.current
    schedulePersist(undefined, undefined, { x: vp.x, y: vp.y, zoom: vp.zoom })
  }

  const handleLocatePeer = useCallback((peerId: string) => {
    const p = peersRef.current.find(x => x.id === peerId)
    if (!p || stageSize.w <= 0) return
    const nextZoom = Math.max(viewportRef.current.zoom, 0.85)
    const nextVp: ViewportTransform = {
      zoom: nextZoom,
      x: stageSize.w / 2 - (p.canvas_x + p.canvas_w / 2) * nextZoom,
      y: stageSize.h / 2 - (p.canvas_y + p.canvas_h / 2) * nextZoom,
    }
    setViewport(nextVp)
    setSelectedIds(new Set([p.id]))
  }, [stageSize.w, stageSize.h])

  const handleUngroupPeers = useCallback((ids: Set<string>) => {
    if (!ids.size) return
    pushHistory()
    const next = peersRef.current.map(p => ids.has(p.id) ? { ...p, group_id: '' } : p)
    setPeers(next)
    schedulePersist(next)
    onNotify(t(`已将 ${ids.size} 台设备移出分组`, `Ungrouped ${ids.size} device(s)`), 'info')
  }, [pushHistory, schedulePersist, onNotify])

  const handleTidySelected = useCallback((ids: Set<string>) => {
    const targets = peersRef.current.filter(p => ids.has(p.id))
    if (targets.length < 2) return
    pushHistory()
    const updates = tidySelectedPeers(targets)
    const uMap = new Map(updates.map(u => [u.id, u]))
    const next = peersRef.current.map(p => {
      const u = uMap.get(p.id)
      return u ? { ...p, canvas_x: u.canvas_x, canvas_y: u.canvas_y } : p
    })
    setPeers(next)
    schedulePersist(next)
    onNotify(t(`已整齐排列所选 ${targets.length} 台设备`, `Tidied ${targets.length} selected devices`), 'success')
  }, [pushHistory, schedulePersist, onNotify])

  const handleConfirmDeletePeers = useCallback(async (targets: RemotePeer[]) => {
    if (!targets.length) return
    pushHistory()
    const idSet = new Set(targets.map(p => p.id))
    for (const p of targets) {
      const h = streamsRef.current.get(p.id)
      if (h) {
        h.close()
        streamsRef.current.delete(p.id)
      }
    }
    setStartedIds(prev => {
      const next = new Set(prev)
      for (const id of idSet) next.delete(id)
      return next
    })
    setPeers(prev => prev.filter(p => !idSet.has(p.id)))
    setSelectedIds(prev => {
      const next = new Set(prev)
      for (const id of idSet) next.delete(id)
      return next
    })
    if (focusedPeerId && idSet.has(focusedPeerId)) setFocusedPeerId('')
    setDeleteConfirmPeers(null)
    if (!demoModeRef.current) {
      for (const p of targets) {
        try { await peersApi.deletePeer(p.id) } catch { /* ignore */ }
      }
    }
    onNotify(
      targets.length === 1
        ? t(`已断开并移除「${targets[0].name}」`, `Disconnected & removed ${targets[0].name}`)
        : t(`已断开并移除 ${targets.length} 台设备`, `Disconnected & removed ${targets.length} devices`),
      'info',
    )
  }, [pushHistory, focusedPeerId, onNotify])

  // Smooth Single & Multi-Select Batch Dragging with Natural Sibling Alignment
  const handleStartPeerDrag = useCallback((e: React.PointerEvent, peer: RemotePeer) => {
    if (tool === 'hand' || spacePan) return
    e.stopPropagation()
    const startClientX = e.clientX
    const startClientY = e.clientY
    const origX = peer.canvas_x
    const origY = peer.canvas_y

    const isBatch = selectedIds.has(peer.id) && selectedIds.size >= 2
    const movingIds = isBatch ? new Set(selectedIds) : new Set([peer.id])
    const batchOrigins = new Map<string, { x: number; y: number }>()
    for (const p of peersRef.current) {
      if (movingIds.has(p.id)) batchOrigins.set(p.id, { x: p.canvas_x, y: p.canvas_y })
    }

    const siblings: WorldRect[] = [
      ...peersRef.current.filter(p => !movingIds.has(p.id) && (!p.group_id || !collapsedGroupIds.has(p.group_id))).map(p => ({
        id: p.id, x: p.canvas_x, y: p.canvas_y, w: p.canvas_w, h: p.canvas_h,
      })),
      ...groupsRef.current.map(g => ({
        id: g.id, x: g.x, y: g.y, w: g.collapsed ? 240 : g.width, h: g.collapsed ? 40 : g.height,
      })),
    ]

    let latestX = origX
    let latestY = origY
    let latestGroupId = peer.group_id
    let historySaved = false
    let lastClientX = startClientX
    let lastClientY = startClientY
    let panOffsetX = 0
    let panOffsetY = 0
    let autoPanRaf = 0

    const applyDragAt = (clientX: number, clientY: number, altKey: boolean) => {
      const z = viewportRef.current.zoom
      const rawX = origX + (clientX - startClientX - panOffsetX) / z
      const rawY = origY + (clientY - startClientY - panOffsetY) / z
      const snapped = computeSmartSnap(
        { id: peer.id, x: rawX, y: rawY, w: peer.canvas_w, h: peer.canvas_h },
        siblings,
        z,
        !altKey,
        0,
      )
      latestX = snapped.x
      latestY = snapped.y
      const dx = latestX - origX
      const dy = latestY - origY
      setSnapGuides(snapped.guides)

      if (!isBatch) {
        const cx = latestX + peer.canvas_w / 2
        const cy = latestY + peer.canvas_h / 2
        const hitGroup = groupsRef.current.find(g =>
          !g.collapsed && cx >= g.x && cx <= g.x + g.width && cy >= g.y && cy <= g.y + g.height,
        )
        latestGroupId = hitGroup ? hitGroup.id : ''
        setDropGroupId(latestGroupId)
        setPeers(prev => prev.map(p => p.id === peer.id ? { ...p, canvas_x: latestX, canvas_y: latestY, group_id: latestGroupId } : p))
      } else {
        setPeers(prev => prev.map(p => {
          const orig = batchOrigins.get(p.id)
          return orig ? { ...p, canvas_x: orig.x + dx, canvas_y: orig.y + dy } : p
        }))
      }
    }

    const tickAutoPan = () => {
      const box = stageRef.current?.getBoundingClientRect()
      if (box) {
        const margin = 56
        const maxSpeed = 14
        let vx = 0
        let vy = 0
        if (lastClientX < box.left + margin) vx = Math.min(maxSpeed, ((box.left + margin - lastClientX) / margin) * maxSpeed)
        else if (lastClientX > box.right - margin) vx = -Math.min(maxSpeed, ((lastClientX - (box.right - margin)) / margin) * maxSpeed)
        if (lastClientY < box.top + 44 + margin) vy = Math.min(maxSpeed, ((box.top + 44 + margin - lastClientY) / margin) * maxSpeed)
        else if (lastClientY > box.bottom - margin) vy = -Math.min(maxSpeed, ((lastClientY - (box.bottom - margin)) / margin) * maxSpeed)

        if (vx !== 0 || vy !== 0) {
          panOffsetX += vx
          panOffsetY += vy
          setViewport(vp => ({ ...vp, x: vp.x + vx, y: vp.y + vy }))
          applyDragAt(lastClientX, lastClientY, false)
        }
      }
      autoPanRaf = requestAnimationFrame(tickAutoPan)
    }

    const onMove = (ev: PointerEvent) => {
      if (!historySaved) {
        pushHistory()
        historySaved = true
        autoPanRaf = requestAnimationFrame(tickAutoPan)
      }
      lastClientX = ev.clientX
      lastClientY = ev.clientY
      applyDragAt(ev.clientX, ev.clientY, ev.altKey)
    }

    const onUp = () => {
      cancelAnimationFrame(autoPanRaf)
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
      setSnapGuides([])
      setDropGroupId('')
      if (latestX !== origX || latestY !== origY || (!isBatch && latestGroupId !== peer.group_id)) {
        schedulePersist(peersRef.current)
      }
    }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
  }, [tool, spacePan, selectedIds, collapsedGroupIds, pushHistory, schedulePersist])

  const handleStartGroupDrag = useCallback((e: React.PointerEvent, group: CanvasGroup) => {
    if (tool === 'hand' || spacePan) return
    e.stopPropagation()
    const startX = e.clientX
    const startY = e.clientY
    const origGx = group.x
    const origGy = group.y
    const memberOrigins = new Map<string, { x: number; y: number }>()
    for (const p of peersRef.current) {
      if (p.group_id === group.id) memberOrigins.set(p.id, { x: p.canvas_x, y: p.canvas_y })
    }
    const siblingGroups: WorldRect[] = groupsRef.current
      .filter(g => g.id !== group.id)
      .map(g => ({ id: g.id, x: g.x, y: g.y, w: g.collapsed ? 240 : g.width, h: g.collapsed ? 42 : g.height }))

    let dxWorld = 0
    let dyWorld = 0
    const onMove = (ev: PointerEvent) => {
      const z = viewportRef.current.zoom
      const rawX = origGx + (ev.clientX - startX) / z
      const rawY = origGy + (ev.clientY - startY) / z
      const snapped = computeSmartSnap(
        { id: group.id, x: rawX, y: rawY, w: group.collapsed ? 240 : group.width, h: group.collapsed ? 42 : group.height },
        siblingGroups,
        z,
        !ev.altKey,
        0,
      )
      dxWorld = snapped.x - origGx
      dyWorld = snapped.y - origGy
      setSnapGuides(snapped.guides)
      setGroups(prev => prev.map(g => g.id === group.id ? { ...g, x: origGx + dxWorld, y: origGy + dyWorld } : g))
      if (memberOrigins.size) {
        setPeers(prev => prev.map(p => {
          const orig = memberOrigins.get(p.id)
          return orig ? { ...p, canvas_x: orig.x + dxWorld, canvas_y: orig.y + dyWorld } : p
        }))
      }
    }
    const onUp = () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
      setSnapGuides([])
      if (dxWorld || dyWorld) schedulePersist()
    }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
  }, [tool, spacePan, prefs.snap_enabled, schedulePersist])

  const handleStartGroupResize = useCallback((e: React.PointerEvent, group: CanvasGroup) => {
    const startX = e.clientX
    const startY = e.clientY
    const origW = group.width
    const origH = group.height
    const onMove = (ev: PointerEvent) => {
      const z = viewportRef.current.zoom
      const rawW = Math.max(264, origW + (ev.clientX - startX) / z)
      const rawH = Math.max(216, origH + (ev.clientY - startY) / z)
      const nextW = prefs.snap_enabled && !ev.altKey ? Math.round(rawW / GRID_STEP) * GRID_STEP : Math.round(rawW)
      const nextH = prefs.snap_enabled && !ev.altKey ? Math.round(rawH / GRID_STEP) * GRID_STEP : Math.round(rawH)
      setGroups(prev => prev.map(g => g.id === group.id ? { ...g, width: nextW, height: nextH } : g))
    }
    const onUp = () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
      schedulePersist()
    }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
  }, [prefs.snap_enabled, schedulePersist])

  const handleCreateGroup = async () => {
    const selPeers = peers.filter(p => selectedIds.has(p.id))
    let gx = 48
    let gy = 48
    let gw = 792
    let gh = 528
    if (selPeers.length > 0) {
      const minX = Math.min(...selPeers.map(p => p.canvas_x))
      const minY = Math.min(...selPeers.map(p => p.canvas_y))
      const maxX = Math.max(...selPeers.map(p => p.canvas_x + p.canvas_w))
      const maxY = Math.max(...selPeers.map(p => p.canvas_y + p.canvas_h))
      gx = Math.round((minX - 24) / GRID_STEP) * GRID_STEP
      gy = Math.round((minY - 48) / GRID_STEP) * GRID_STEP
      gw = Math.max(384, Math.round((maxX - minX + 48) / GRID_STEP) * GRID_STEP)
      gh = Math.max(264, Math.round((maxY - minY + 72) / GRID_STEP) * GRID_STEP)
    } else {
      const centerW = screenToWorld(stageSize.w / 2, stageSize.h / 2, viewportRef.current)
      gx = Math.round((centerW.x - gw / 2) / GRID_STEP) * GRID_STEP
      gy = Math.round((centerW.y - gh / 2) / GRID_STEP) * GRID_STEP
    }
    const color = DEVICE_COLOR_PRESETS[groups.length % DEVICE_COLOR_PRESETS.length].hex
    const name = t(`设备分组 ${groups.length + 1}`, `Group ${groups.length + 1}`)
    if (demoModeRef.current) {
      const created: CanvasGroup = {
        id: `demo-grp-${Date.now()}`,
        name, color, x: gx, y: gy, width: gw, height: gh, collapsed: false, z_index: 1,
      }
      setGroups(prev => [...prev, created])
      if (selPeers.length) {
        setPeers(prev => prev.map(p => selectedIds.has(p.id) ? { ...p, group_id: created.id } : p))
      }
      onNotify(t(`已在演示中创建分组「${created.name}」`, `Created demo group ${created.name}`), 'success')
      return
    }
    try {
      const created = await peersApi.createGroup({
        name, color, x: gx, y: gy, width: gw, height: gh,
        member_ids: selPeers.map(p => p.id),
      })
      setGroups(prev => [...prev, created])
      if (selPeers.length) {
        setPeers(prev => prev.map(p => selectedIds.has(p.id) ? { ...p, group_id: created.id } : p))
      }
      onNotify(t(`已创建分组「${created.name}」`, `Created group ${created.name}`), 'success')
    } catch (e: any) {
      onNotify(e?.message || t('创建分组失败', 'Failed to create group'), 'error')
    }
  }

  const handleUpdateGroup = useCallback(async (groupId: string, patch: Partial<CanvasGroup>) => {
    setGroups(prev => prev.map(g => g.id === groupId ? { ...g, ...patch } : g))
    if (demoModeRef.current) return
    try { await peersApi.patchGroup(groupId, patch) } catch { /* ignore */ }
  }, [])

  const handleDeleteGroup = useCallback(async (groupId: string) => {
    setGroups(prev => prev.filter(g => g.id !== groupId))
    setPeers(prev => prev.map(p => p.group_id === groupId ? { ...p, group_id: '' } : p))
    if (filterGroup === groupId) setFilterGroup('')
    if (demoModeRef.current) return
    try {
      await peersApi.deleteGroup(groupId)
      onNotify(t('已解散分组（组内设备已保留）', 'Group removed (devices kept)'), 'info')
    } catch { /* ignore */ }
  }, [filterGroup, onNotify])

  const handleTidyAll = useCallback(() => {
    pushHistory()
    const aspect = stageSize.h > 0 ? stageSize.w / stageSize.h : 16 / 9
    const plan = autoTidyLayout(peersRef.current, groupsRef.current, aspect)
    const pMap = new Map(plan.peers.map(p => [p.id, p]))
    const gMap = new Map(plan.groups.map(g => [g.id, g]))
    const nextPeers = peersRef.current.map(p => {
      const u = pMap.get(p.id)
      return u ? { ...p, canvas_x: u.canvas_x, canvas_y: u.canvas_y, canvas_w: u.canvas_w, canvas_h: u.canvas_h } : p
    })
    const nextGroups = groupsRef.current.map(g => {
      const u = gMap.get(g.id)
      return u ? { ...g, x: u.x, y: u.y, width: u.width, height: u.height } : g
    })
    setPeers(nextPeers)
    setGroups(nextGroups)
    schedulePersist(nextPeers, nextGroups)
    const rects: WorldRect[] = [
      ...nextPeers.map(p => ({ id: p.id, x: p.canvas_x, y: p.canvas_y, w: p.canvas_w, h: p.canvas_h })),
      ...nextGroups.map(g => ({ id: g.id, x: g.x, y: g.y, w: g.width, h: g.height })),
    ]
    setViewport(fitBoundsToViewport(rects, stageSize.w, stageSize.h, 88))
    onNotify(t('已按像素步位整齐排布画布', 'Canvas neatly arranged'), 'success')
  }, [stageSize.w, stageSize.h, schedulePersist, onNotify])

  const handleTidySingleGroup = useCallback((groupId: string) => {
    const g = groupsRef.current.find(item => item.id === groupId)
    if (!g) return
    const members = peersRef.current.filter(p => p.group_id === groupId)
    if (!members.length) return
    const desktops = members.filter(m => m.device_kind !== 'mobile').sort((a, b) => a.name.localeCompare(b.name))
    const mobiles = members.filter(m => m.device_kind === 'mobile').sort((a, b) => a.name.localeCompare(b.name))
    let cursorY = g.y + 48
    let maxR = g.x + 24
    const updates = new Map<string, { x: number; y: number }>()
    const packRows = (items: RemotePeer[], maxCols: number) => {
      if (!items.length) return
      let cx = g.x + 24
      let rowH = 0
      let col = 0
      for (const m of items) {
        if (col >= maxCols) {
          cx = g.x + 24
          cursorY += rowH + 24
          rowH = 0
          col = 0
        }
        updates.set(m.id, { x: cx, y: cursorY })
        maxR = Math.max(maxR, cx + m.canvas_w)
        cx += m.canvas_w + 24
        rowH = Math.max(rowH, m.canvas_h)
        col++
      }
      cursorY += rowH + 24
    }
    packRows(desktops, desktops.length <= 2 ? Math.max(1, desktops.length) : desktops.length <= 6 ? 3 : 4)
    packRows(mobiles, mobiles.length <= 3 ? Math.max(1, mobiles.length) : 6)
    const nextPeers = peersRef.current.map(p => {
      const u = updates.get(p.id)
      return u ? { ...p, canvas_x: u.x, canvas_y: u.y } : p
    })
    const nextGroups = groupsRef.current.map(gr =>
      gr.id === groupId ? { ...gr, width: Math.max(320, maxR - g.x + 24), height: Math.max(220, cursorY - g.y) } : gr,
    )
    setPeers(nextPeers)
    setGroups(nextGroups)
    schedulePersist(nextPeers, nextGroups)
  }, [schedulePersist])

  const handleSelectPeer = useCallback((peerId: string, additive: boolean) => {
    setSelectedIds(prev => {
      const next = new Set(additive ? prev : [])
      if (additive && next.has(peerId)) next.delete(peerId)
      else next.add(peerId)
      return next
    })
  }, [])

  const handleReconnectPeer = useCallback((peer: RemotePeer) => {
    const old = streamsRef.current.get(peer.id)
    if (old) {
      old.close()
      streamsRef.current.delete(peer.id)
    }
    const tier = focusedPeerId === peer.id ? focusQuality : (lodByPeer[peer.id] || 'thumb')
    void ensurePeerStream(peer, tier === 'paused' ? 'thumb' : tier)
  }, [focusedPeerId, focusQuality, lodByPeer, ensurePeerStream])

  const handleRenamePeer = useCallback(async (peerId: string, nextName: string) => {
    setPeers(prev => prev.map(p => p.id === peerId ? { ...p, name: nextName } : p))
    try { await peersApi.patchPeer(peerId, { name: nextName }) } catch { /* ignore */ }
  }, [])

  const handleRemovePeer = useCallback((peer: RemotePeer) => {
    setDeleteConfirmPeers([peer])
  }, [])

  const handleHoverChange = useCallback((id: string, hov: boolean) => {
    setHoveredPeerId(prev => (hov ? id : prev === id ? '' : prev))
  }, [])

  const handleExpandPeer = useCallback((p: RemotePeer) => {
    setFocusQuality('clear')
    setFocusedPeerId(p.id)
  }, [])

  const togglePref = <K extends keyof CanvasPrefs>(key: K, val: CanvasPrefs[K]) => {
    setPrefs(prev => {
      const next = { ...prev, [key]: val }
      schedulePersist(undefined, undefined, { [key]: val })
      return next
    })
  }

  const fleetStats = useMemo(() => {
    let pcCount = 0
    let mobileCount = 0
    let liveCount = 0
    let pausedCount = 0
    let unpairedCount = 0
    let totalBps = 0
    for (const p of peers) {
      if (p.device_kind === 'mobile') mobileCount++
      else pcCount++
      if (!p.has_key) {
        unpairedCount++
        continue
      }
      const lod = lodByPeer[p.id] || 'paused'
      const tel = telemetryMap[p.id]
      if (lod === 'paused') {
        pausedCount++
      } else if (tel?.status === 'live') {
        liveCount++
        totalBps += tel.bytesPerSec || 0
      }
    }
    const activeStreams = Math.max(0, peers.length - unpairedCount - pausedCount)
    return {
      total: peers.length,
      pcCount,
      mobileCount,
      liveCount,
      pausedCount,
      unpairedCount,
      activeStreams,
      totalBps,
      savingsPct: estimateBandwidthSavingsPct(peers.length, totalBps),
    }
  }, [peers, lodByPeer, telemetryMap])

  const focusedPeer = focusedPeerId ? peers.find(p => p.id === focusedPeerId) : undefined
  if (focusedPeer) {
    return (
      <FocusedRemoteStage
        peer={focusedPeer}
        streamHandle={streamsRef.current.get(focusedPeer.id)}
        telemetry={telemetryMap[focusedPeer.id]}
        started={demoMode || startedIds.has(focusedPeer.id)}
        onStartStream={(p) => handleStartPeers([p.id])}
        onStopStream={(p) => handleStopPeers([p.id])}
        onPair={(p) => {
          setFocusedPeerId('')
          setPairingPeer(p)
          setAddModalOpen(true)
        }}
        onExit={() => setFocusedPeerId('')}
        onReconnect={(p) => {
          failedOpeningRef.current.delete(p.id)
          handleStartPeers([p.id])
          handleReconnectPeer(p)
        }}
        onQualityOverride={setFocusQuality}
        onNotify={onNotify}
      />
    )
  }

  // Adaptive pixel-block tile rhythm: stays crisp 24px world unit, scales cleanly to 48/96px macro blocks at low zoom
  const rawBlockPx = GRID_STEP * viewport.zoom
  const tilePx = rawBlockPx < 10 ? rawBlockPx * 4 : rawBlockPx < 18 ? rawBlockPx * 2 : rawBlockPx
  const isPanningTool = hasDevices && (tool === 'hand' || spacePan)

  return (
    <div className="cc-root" data-panning={isPanningTool} data-empty={!hasDevices}>
      <div className="cc-workspace">
        <div
          ref={stageRef}
          className="cc-stage"
          style={hasDevices ? {
            ['--cc-tile' as string]: `${Math.max(16, Math.round(tilePx))}px`,
            ['--cc-ox' as string]: `${Math.round(viewport.x)}px`,
            ['--cc-oy' as string]: `${Math.round(viewport.y)}px`,
          } : {
            ['--cc-tile' as string]: '28px',
            ['--cc-ox' as string]: '0px',
            ['--cc-oy' as string]: '0px',
          }}
          onPointerDown={handleStagePointerDown}
          onPointerMove={handleStagePointerMove}
          onPointerUp={handleStagePointerUp}
          onPointerCancel={handleStagePointerUp}
          onContextMenu={(e) => {
            if (!hasDevices) return
            e.preventDefault()
            const rect = (e.currentTarget as HTMLElement).getBoundingClientRect()
            setContextMenu({
              x: Math.min(e.clientX - rect.left, Math.max(16, rect.width - 216)),
              y: Math.min(e.clientY - rect.top, Math.max(52, rect.height - 240)),
              mode: 'canvas',
            })
          }}
        >
          {/* Minimalist Flush 3-Column Top Bar: Left Compact Status+Mode Icon · Dead-Center Search-Locate · Right Quiet Demo+Host ID */}
          <div className="cc-top-bar" onPointerDown={(e) => e.stopPropagation()}>
            <div className="cc-top-section cc-top-left">
              {hasDevices ? (
                <>
                  <div className="cc-fleet-pills" role="status">
                    <span className="cc-metric-item" title={t('在线实时 / 全部设备', 'Live / Total')}>
                      <span className="cc-dot-live" />
                      <strong>{fleetStats.liveCount}</strong>
                      <span className="cc-metric-muted">/ {fleetStats.total}</span>
                    </span>
                  </div>

                  <span className="cc-bar-sep" />

                  {/* Single Compact Icon Button for Stream Quality / Bandwidth Mode (Zero complex text clutter!) */}
                  <button
                    type="button"
                    className="cc-bar-icon-btn"
                    data-testid="canvas-bandwidth-hud"
                    aria-label={t('带宽调度模式', 'Bandwidth scheduling mode')}
                    title={
                      prefs.bandwidth_mode === 'eco'
                        ? t(`极致省流模式 · 省流 ${fleetStats.savingsPct}%（点击切换）`, `Eco mode · -${fleetStats.savingsPct}%`)
                        : prefs.bandwidth_mode === 'high'
                          ? t(`高清优先模式 · ${fmtTotalBitrate(fleetStats.totalBps)}（点击切换）`, `High quality mode`)
                          : t(`智能省流模式 · 省流 ${fleetStats.savingsPct}%（点击切换）`, `Auto mode · -${fleetStats.savingsPct}%`)
                    }
                    onClick={() => {
                      const order: Array<CanvasPrefs['bandwidth_mode']> = ['auto', 'eco', 'high']
                      const next = order[(order.indexOf(prefs.bandwidth_mode) + 1) % order.length]
                      togglePref('bandwidth_mode', next)
                      onNotify(
                        next === 'eco' ? t('已切换至极致省流模式', 'Switched to Eco mode')
                          : next === 'high' ? t('已切换至高清优先模式', 'Switched to High quality mode')
                            : t('已切换至智能省流模式', 'Switched to Auto mode'),
                        'info',
                      )
                    }}
                  >
                    {prefs.bandwidth_mode === 'eco'
                      ? <Leaf size={14} className="text-emerald-600" />
                      : prefs.bandwidth_mode === 'high'
                        ? <Zap size={14} className="text-amber-500" />
                        : <Sparkles size={14} className="text-[#0071e3]" />}
                  </button>
                </>
              ) : (
                <span className="cc-bar-brand-hint">{t('多设备实时中控台', 'Multi-Device Control Canvas')}</span>
              )}
            </div>

            {/* Dead-Center Search-as-Locate + ArrowUp/ArrowDown + Esc + Unified Filter Popover Icon */}
            <div className="cc-top-center">
              {hasDevices && (
                <div className="cc-search-center-wrap">
                  <Search size={13} className="text-slate-400 shrink-0" />
                  <input
                    ref={searchInputRef}
                    aria-label={t('搜索画布设备', 'Search canvas devices')}
                    placeholder={t('定位设备名称或识别码…', 'Locate device or ID…')}
                    value={query}
                    onChange={(e) => {
                      setQuery(e.target.value)
                      setSearchIdx(0)
                    }}
                    onKeyDown={(e) => {
                      if (e.key === 'Escape') {
                        e.preventDefault()
                        setQuery('')
                        setSearchIdx(0)
                        e.currentTarget.blur()
                      } else if ((e.key === 'ArrowDown' || e.key === 'Enter') && searchMatches.length > 0) {
                        e.preventDefault()
                        setSearchIdx(i => (i + 1) % searchMatches.length)
                      } else if (e.key === 'ArrowUp' && searchMatches.length > 0) {
                        e.preventDefault()
                        setSearchIdx(i => (i - 1 + searchMatches.length) % searchMatches.length)
                      }
                    }}
                  />
                  {query.trim() && (
                    <div className="cc-search-nav">
                      <span className="cc-search-count">
                        {searchMatches.length > 0 ? `${(searchIdx % searchMatches.length) + 1}/${searchMatches.length}` : '0'}
                      </span>
                      {searchMatches.length > 1 && (
                        <>
                          <button
                            type="button"
                            className="cc-search-step-btn"
                            aria-label={t('上一个匹配', 'Previous match')}
                            onClick={() => setSearchIdx(i => (i - 1 + searchMatches.length) % searchMatches.length)}
                          >
                            <ArrowUp size={11} />
                          </button>
                          <button
                            type="button"
                            className="cc-search-step-btn"
                            aria-label={t('下一个匹配', 'Next match')}
                            onClick={() => setSearchIdx(i => (i + 1) % searchMatches.length)}
                          >
                            <ArrowDown size={11} />
                          </button>
                        </>
                      )}
                    </div>
                  )}
                  <div className="relative">
                    <button
                      type="button"
                      className="cc-filter-icon-btn"
                      aria-label={t('筛选设备', 'Filter devices')}
                      aria-expanded={filterOpen}
                      data-active={filterKind !== 'all' || Boolean(filterGroup)}
                      onClick={() => setFilterOpen(v => !v)}
                      title={t('按类型与分组筛选', 'Filter by type & group')}
                    >
                      <SlidersHorizontal size={13} />
                      {(filterKind !== 'all' || Boolean(filterGroup)) && <span className="cc-filter-dot" />}
                    </button>

                    {filterOpen && (
                      <div className="cc-filter-popover" role="dialog" aria-label={t('筛选条件', 'Filter options')}>
                        <div className="cc-filter-row">
                          <span className="cc-filter-label">{t('设备类型', 'Device type')}</span>
                          <div className="cc-kind-flat flex" role="group" aria-label={t('设备类型筛选', 'Device type filter')}>
                            {(['all', 'desktop', 'mobile'] as const).map(k => (
                              <button
                                key={k}
                                type="button"
                                aria-pressed={filterKind === k}
                                onClick={() => setFilterKind(k)}
                              >
                                {k === 'all' ? t('全部', 'All') : k === 'desktop' ? t('电脑', 'PC') : t('手机', 'Phone')}
                              </button>
                            ))}
                          </div>
                        </div>

                        {groups.length > 0 && (
                          <div className="cc-filter-row">
                            <span className="cc-filter-label">{t('所属分组', 'Group')}</span>
                            <SimpleSelect
                              ariaLabel={t('按分组筛选', 'Filter by group')}
                              value={filterGroup}
                              onValueChange={setFilterGroup}
                              className="h-8 w-full text-xs"
                              options={[
                                { value: '', label: t('全部分组', 'All groups') },
                                ...groups.map(g => ({ value: g.id, label: g.name })),
                              ]}
                            />
                          </div>
                        )}

                        {hasActiveFilter && (
                          <div className="pt-1 border-t border-slate-100 flex justify-end">
                            <button
                              type="button"
                              className="cc-clear-filter-btn"
                              onClick={() => {
                                setFilterKind('all')
                                setFilterGroup('')
                                setFilterOpen(false)
                              }}
                            >
                              {t('清除筛选', 'Clear')}
                            </button>
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                </div>
              )}
            </div>

            {/* Right: Quiet Demo Toggle · Host ID (Reminders Inbox moved cleanly to Bottom Dock!) */}
            <div className="cc-top-section cc-top-right">
              <button
                type="button"
                className="cc-bar-btn cc-bar-btn-quiet"
                aria-pressed={demoMode}
                onClick={handleToggleDemoMode}
                title={demoMode ? t('退出多机协同演示模式', 'Exit Demo Mode') : t('开启多机协同演示模式', 'Try interactive Demo Mode')}
              >
                <Sparkles size={13} />
                <span className="hidden xl:inline">{demoMode ? t('退出演示', 'Exit') : t('演示', 'Demo')}</span>
              </button>

              <span className="cc-bar-sep" />

              <button
                type="button"
                className="cc-bar-btn"
                onClick={onOpenMobileModal}
                title={t('查看本机识别码与入站授权设置', 'Host ID & inbound permissions')}
              >
                <QrCode size={14} />
                <span className="hidden sm:inline">{t('本机被控', 'Host ID')}</span>
              </button>
            </div>
          </div>

          {/* 1:1 Native Retina Screen-Space World Layer (Zero CSS-scale blur!) */}
          {hasDevices && (
            <div className="cc-world">
              {/* 1. Group Frames Layer */}
              {groups.map((g) => {
                const members = peers.filter(p => p.group_id === g.id)
                const online = members.filter(m => telemetryMap[m.id]?.status === 'live').length
                return (
                  <GroupFrameNode
                    key={g.id}
                    group={g}
                    screenX={g.x * viewport.zoom + viewport.x}
                    screenY={g.y * viewport.zoom + viewport.y}
                    screenW={g.width * viewport.zoom}
                    screenH={g.height * viewport.zoom}
                    memberCount={members.length}
                    onlineCount={online}
                    isDropTarget={dropGroupId === g.id}
                    isSelected={filterGroup === g.id}
                    onPointerDownMove={handleStartGroupDrag}
                    onPointerDownResize={handleStartGroupResize}
                    onUpdate={handleUpdateGroup}
                    onTidyGroup={handleTidySingleGroup}
                    onDelete={handleDeleteGroup}
                  />
                )
              })}

              {/* 2. Virtualized / Culled Device Cards Layer */}
              {renderablePeers.map((peer) => {
                const isVisible = visiblePeerIds.has(peer.id)
                const lod = lodByPeer[peer.id] || 'paused'
                const sx = peer.canvas_x * viewport.zoom + viewport.x
                const sy = peer.canvas_y * viewport.zoom + viewport.y
                const sw = peer.canvas_w * viewport.zoom
                const sh = peer.canvas_h * viewport.zoom

                if (!isVisible && peers.length > 24) {
                  return (
                    <div
                      key={peer.id}
                      className="cc-device-placeholder"
                      data-peer-id={peer.id}
                      style={{
                        transform: `translate3d(${Math.round(sx)}px, ${Math.round(sy)}px, 0)`,
                        width: Math.max(16, Math.round(sw)),
                        height: Math.max(12, Math.round(sh)),
                      }}
                    />
                  )
                }
                return (
                  <DeviceNodeCard
                    key={peer.id}
                    peer={peer}
                    screenX={sx}
                    screenY={sy}
                    screenW={sw}
                    screenH={sh}
                    zoom={viewport.zoom}
                    lod={lod}
                    telemetry={telemetryMap[peer.id]}
                    streamHandle={streamsRef.current.get(peer.id)}
                    selected={selectedIds.has(peer.id)}
                    started={demoMode || startedIds.has(peer.id)}
                    autoStart={autoStartIds.has(peer.id)}
                    searchMatched={searchMatchIdSet.has(peer.id)}
                    searchActive={activeSearchPeer?.id === peer.id}
                    interactiveMode={tool === 'select' && !spacePan}
                    showCursors={prefs.show_cursors}
                    onSelect={handleSelectPeer}
                    onStartDrag={handleStartPeerDrag}
                    onHoverChange={handleHoverChange}
                    onExpand={handleExpandPeer}
                    onPair={(targetPeer) => {
                      setPairingPeer(targetPeer)
                      setAddModalOpen(true)
                    }}
                    onStartStream={(targetPeer) => handleStartPeers([targetPeer.id])}
                    onStopStream={(targetPeer) => handleStopPeers([targetPeer.id])}
                    onToggleAutoStart={(targetPeer) => handleToggleAutoStart([targetPeer.id])}
                    onReconnect={(targetPeer) => {
                      failedOpeningRef.current.delete(targetPeer.id)
                      handleStartPeers([targetPeer.id])
                      handleReconnectPeer(targetPeer)
                    }}
                    onRename={handleRenamePeer}
                    onRemove={handleRemovePeer}
                    onContextMenu={(ev, targetPeer) => {
                      const isMulti = selectedIds.has(targetPeer.id) && selectedIds.size >= 2
                      if (!isMulti) {
                        setSelectedIds(new Set([targetPeer.id]))
                      }
                      const rect = stageRef.current?.getBoundingClientRect()
                      if (!rect) return
                      setContextMenu({
                        x: Math.min(ev.clientX - rect.left, Math.max(16, rect.width - 224)),
                        y: Math.min(ev.clientY - rect.top, Math.max(52, rect.height - 260)),
                        mode: isMulti ? 'selection' : 'peer',
                        peer: targetPeer,
                      })
                    }}
                  />
                )
              })}

              {/* 3. Crisp 1:1 Screen-Space Snap Guides Layer */}
              {snapGuides.length > 0 && (
                <svg className="cc-guides-svg" aria-hidden="true">
                  {snapGuides.map((g, idx) => {
                    const posS = g.orientation === 'v'
                      ? g.pos * viewport.zoom + viewport.x
                      : g.pos * viewport.zoom + viewport.y
                    const fromS = g.orientation === 'v'
                      ? g.from * viewport.zoom + viewport.y
                      : g.from * viewport.zoom + viewport.x
                    const toS = g.orientation === 'v'
                      ? g.to * viewport.zoom + viewport.y
                      : g.to * viewport.zoom + viewport.x
                    return (
                      <g key={idx}>
                        {g.orientation === 'v' ? (
                          <>
                            <line
                              x1={posS} y1={fromS} x2={posS} y2={toS}
                              stroke={g.kind === 'spacing' ? '#e11d48' : '#0071e3'}
                              strokeWidth={1.25}
                              strokeDasharray={g.kind === 'center' ? '4 3' : undefined}
                            />
                            {g.label && (
                              <text x={posS + 5} y={(fromS + toS) / 2} fill="#e11d48" fontSize={10.5} fontFamily="monospace" fontWeight="600">
                                {g.label}
                              </text>
                            )}
                          </>
                        ) : (
                          <>
                            <line
                              x1={fromS} y1={posS} x2={toS} y2={posS}
                              stroke={g.kind === 'spacing' ? '#e11d48' : '#0071e3'}
                              strokeWidth={1.25}
                              strokeDasharray={g.kind === 'center' ? '4 3' : undefined}
                            />
                            {g.label && (
                              <text x={(fromS + toS) / 2} y={posS - 5} fill="#e11d48" fontSize={10.5} fontFamily="monospace" fontWeight="600">
                                {g.label}
                              </text>
                            )}
                          </>
                        )}
                      </g>
                    )
                  })}
                </svg>
              )}
            </div>
          )}

          {/* No-Match Filter State */}
          {!loading && hasDevices && filteredPeers.length === 0 && (
            <div className="cc-empty-overlay">
              <div className="cc-empty-card cc-empty-filter-card">
                <h2>{t('没有匹配的设备', 'No matching devices')}</h2>
                <p>{t('当前筛选条件下没有找到设备，请尝试调整关键词或分组筛选。', 'Try clearing or adjusting your search and filters.')}</p>
                <div className="cc-empty-actions">
                  <button
                    type="button"
                    className="cc-primary-btn cc-hero-btn"
                    onClick={() => {
                      setQuery('')
                      setFilterKind('all')
                      setFilterGroup('')
                    }}
                  >
                    {t('显示全部设备', 'Show all devices')}
                  </button>
                </div>
              </div>
            </div>
          )}

          {/* Ultra-Minimal Flat Empty State (Zero nested card layers, pure Apple calm!) */}
          {!loading && !hasDevices && (
            <div className="cc-empty-overlay">
              <div className="cc-empty-minimal">
                <div className="cc-empty-glyph" aria-hidden="true">
                  <Monitor size={28} strokeWidth={1.6} className="text-[#0f172a]" />
                  <Smartphone size={22} strokeWidth={1.6} className="text-[#0071e3] -ml-1.5 mt-1.5" />
                </div>
                <h2>{t('多设备中控画布', 'Control Canvas')}</h2>
                <p>{t('同屏实时预览、自由排布并跨端操控所有电脑与手机。', 'Preview, organize, and control every PC and phone on one unified canvas.')}</p>
                <div className="cc-empty-actions">
                  <button type="button" className="cc-modal-submit-btn" onClick={() => setAddModalOpen(true)}>
                    <Plus size={15} />
                    <span>{t('连接并添加设备', 'Add device')}</span>
                  </button>
                </div>
                <div className="cc-empty-links">
                  <button type="button" className="cc-empty-link" onClick={handleToggleDemoMode}>
                    <Sparkles size={13} />{t('体验演示模式', 'Try Demo Mode')}
                  </button>
                  <span className="cc-empty-dot" aria-hidden="true">·</span>
                  <button
                    type="button"
                    className="cc-empty-link"
                    onClick={async () => {
                      try {
                        const peer = await peersApi.addLocal()
                        handlePeerAdded(peer)
                        onNotify(t('已添加本机实时画面到画布', 'Added this PC live view'), 'success')
                      } catch (e: any) {
                        onNotify(e?.message || t('添加失败', 'Failed'), 'error')
                      }
                    }}
                  >
                    <Monitor size={13} />{t('添加本机画面体验', 'Add this PC')}
                  </button>
                </div>
              </div>
            </div>
          )}

          {/* Subtle Apple macOS-Style Proportional Scrollbars (only when devices exist!) */}
          {hasDevices && (
            <CanvasScrollbars
              peers={renderablePeers}
              groups={groups}
              viewport={viewport}
              stageW={stageSize.w}
              stageH={stageSize.h}
              onPanTo={handleScrollbarPan}
            />
          )}

          {/* Marquee Multi-Selection Rectangle */}
          {marquee && (marquee.w > 4 || marquee.h > 4) && (
            <div
              className="cc-marquee-box"
              style={{ left: marquee.x, top: marquee.y, width: marquee.w, height: marquee.h }}
            />
          )}

          {/* Contextual Multi-Select Action Pill (Select 2+ devices -> Batch Group / Tidy / Start / Delete!) */}
          {hasDevices && selectedIds.size >= 2 && (
            <div className="cc-selection-bar" onPointerDown={(e) => e.stopPropagation()}>
              <span className="text-[12px] font-medium text-[#1d1d1f]">
                {t(`已选 ${selectedIds.size} 台`, `${selectedIds.size} selected`)}
              </span>
              <span className="cc-bar-sep" />
              <button
                type="button"
                className="cc-sel-action-primary"
                onClick={() => {
                  pushHistory()
                  void handleCreateGroup()
                  setSelectedIds(new Set())
                }}
              >
                <FolderPlus size={13} />{t('编为分组', 'Group')}
              </button>
              <button
                type="button"
                className="cc-sel-action"
                onClick={() => handleTidySelected(selectedIds)}
              >
                <LayoutGrid size={13} />{t('整齐排列', 'Tidy')}
              </button>
              <button
                type="button"
                className="cc-sel-action"
                onClick={() => handleStartPeers(Array.from(selectedIds))}
              >
                <Play size={12} />{t('批量启动', 'Start')}
              </button>
              <button
                type="button"
                className="cc-sel-action text-red-600 hover:bg-red-50"
                onClick={() => {
                  const targets = peersRef.current.filter(p => selectedIds.has(p.id))
                  if (targets.length) setDeleteConfirmPeers(targets)
                }}
              >
                <Trash2 size={13} />{t('移除', 'Remove')}
              </button>
            </div>
          )}

          {/* Separated 3-Mode Context Menu: Multi-Selection vs Single Device vs Empty Canvas */}
          {contextMenu && (
            <div
              className="cc-ctx-menu"
              role="menu"
              style={{ left: contextMenu.x, top: contextMenu.y }}
              onPointerDown={(e) => e.stopPropagation()}
            >
              {contextMenu.mode === 'selection' ? (
                <>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      pushHistory()
                      void handleCreateGroup()
                      setContextMenu(null)
                    }}
                  >
                    <FolderPlus size={14} />
                    <span>{t(`将所选 ${selectedIds.size} 台编为分组`, `Group ${selectedIds.size} selected`)}</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      handleTidySelected(selectedIds)
                      setContextMenu(null)
                    }}
                  >
                    <LayoutGrid size={14} />
                    <span>{t('整齐排列所选设备', 'Tidy selected devices')}</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      handleUngroupPeers(selectedIds)
                      setContextMenu(null)
                    }}
                  >
                    <FolderMinus size={14} />
                    <span>{t('批量移出分组', 'Ungroup selected')}</span>
                  </button>
                  <div className="cc-ctx-sep" />
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      handleStartPeers(Array.from(selectedIds))
                      setContextMenu(null)
                    }}
                  >
                    <Play size={14} />
                    <span>{t('批量启动连接', 'Start all selected')}</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      handleStopPeers(Array.from(selectedIds))
                      setContextMenu(null)
                    }}
                  >
                    <Power size={14} />
                    <span>{t('批量关闭连接', 'Stop all selected')}</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      handleToggleAutoStart(Array.from(selectedIds))
                      setContextMenu(null)
                    }}
                  >
                    <Zap size={14} />
                    <span>{t('切换批量自动启动', 'Toggle auto-start for selected')}</span>
                  </button>
                  <div className="cc-ctx-sep" />
                  <button
                    type="button"
                    role="menuitem"
                    className="cc-ctx-danger"
                    onClick={() => {
                      const targets = peersRef.current.filter(p => selectedIds.has(p.id))
                      setContextMenu(null)
                      if (targets.length) setDeleteConfirmPeers(targets)
                    }}
                  >
                    <Trash2 size={14} />
                    <span>{t(`断开并移除所选 (${selectedIds.size})`, `Disconnect & remove (${selectedIds.size})`)}</span>
                  </button>
                </>
              ) : contextMenu.mode === 'peer' && contextMenu.peer ? (
                <>
                  {contextMenu.peer.has_key && (
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        if (startedIds.has(contextMenu.peer!.id)) handleStopPeers([contextMenu.peer!.id])
                        else handleStartPeers([contextMenu.peer!.id])
                        setContextMenu(null)
                      }}
                    >
                      <Power size={14} />
                      <span>{startedIds.has(contextMenu.peer.id) ? t('关闭当前连接', 'Stop connection') : t('启动连接', 'Start connection')}</span>
                    </button>
                  )}
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      handleToggleAutoStart([contextMenu.peer!.id])
                      setContextMenu(null)
                    }}
                  >
                    <Zap size={14} />
                    <span>{autoStartIds.has(contextMenu.peer.id) ? t('取消自动启动', 'Disable auto-start') : t('设为自动启动', 'Enable auto-start')}</span>
                  </button>
                  <div className="cc-ctx-sep" />
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      pushHistory()
                      void handleCreateGroup()
                      setContextMenu(null)
                    }}
                  >
                    <FolderPlus size={14} />
                    <span>{t('以此设备创建分组', 'Group this device')}</span>
                  </button>
                  {contextMenu.peer.group_id && (
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        handleUngroupPeers(new Set([contextMenu.peer!.id]))
                        setContextMenu(null)
                      }}
                    >
                      <FolderMinus size={14} />
                      <span>{t('移出当前分组', 'Remove from group')}</span>
                    </button>
                  )}
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      handleExpandPeer(contextMenu.peer!)
                      setContextMenu(null)
                    }}
                  >
                    <Maximize2 size={14} />
                    <span>{t('放大专注操控', 'Focus remote control')}</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      failedOpeningRef.current.delete(contextMenu.peer!.id)
                      handleStartPeers([contextMenu.peer!.id])
                      handleReconnectPeer(contextMenu.peer!)
                      setContextMenu(null)
                    }}
                  >
                    <RefreshCw size={14} />
                    <span>{t('重新连接画面', 'Reconnect stream')}</span>
                  </button>
                  <div className="cc-ctx-sep" />
                  <button
                    type="button"
                    role="menuitem"
                    className="cc-ctx-danger"
                    onClick={() => {
                      const target = contextMenu.peer!
                      setContextMenu(null)
                      setDeleteConfirmPeers([target])
                    }}
                  >
                    <Trash2 size={14} />
                    <span>{t('断开并移除', 'Disconnect & remove')}</span>
                  </button>
                </>
              ) : (
                <>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setContextMenu(null)
                      if (demoMode) handleToggleDemoMode()
                      setPairingPeer(undefined)
                      setAddModalOpen(true)
                    }}
                  >
                    <Plus size={14} />
                    <span>{t('连接并添加设备', 'Connect & add device')}</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      handleTidyAll()
                      setContextMenu(null)
                    }}
                  >
                    <LayoutGrid size={14} />
                    <span>{t('整理全部画布排布', 'Auto-tidy all')}</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      fitAll()
                      setContextMenu(null)
                    }}
                  >
                    <Maximize2 size={14} />
                    <span>{t('适应全部设备', 'Fit all devices')}</span>
                  </button>
                  <div className="cc-ctx-sep" />
                  <button
                    type="button"
                    role="menuitem"
                    disabled={undoStackRef.current.length === 0 && historyTick >= 0}
                    onClick={() => {
                      handleUndo()
                      setContextMenu(null)
                    }}
                  >
                    <Undo2 size={14} />
                    <span>{t('撤销 (Ctrl+Z)', 'Undo (Ctrl+Z)')}</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    disabled={redoStackRef.current.length === 0 && historyTick >= 0}
                    onClick={() => {
                      handleRedo()
                      setContextMenu(null)
                    }}
                  >
                    <Redo2 size={14} />
                    <span>{t('重做 (Ctrl+Shift+Z)', 'Redo (Ctrl+Shift+Z)')}</span>
                  </button>
                  <div className="cc-ctx-sep" />
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      handleToggleDemoMode()
                      setContextMenu(null)
                    }}
                  >
                    <Sparkles size={14} />
                    <span>{demoMode ? t('退出演示模式', 'Exit Demo Mode') : t('开启演示模式', 'Enter Demo Mode')}</span>
                  </button>
                </>
              )}
            </div>
          )}

          {/* Pure Minimalist 2 + [ + ] + 2 Bottom Dock with Animated Space-Hold Slider & Reminders Inbox Icon */}
          {hasDevices && (
            <div className="cc-dock-wrap" onPointerDown={(e) => e.stopPropagation()}>
              <div className="cc-dock" role="toolbar" aria-label={t('画布工具组', 'Canvas tools')}>
                {/* Left 2: Animated Sliding Select ↔ Hand Pill (slides smoothly when holding Space!) */}
                <div className="cc-tool-pair" data-active={spacePan || tool === 'hand' ? 'hand' : 'select'}>
                  <span className="cc-tool-slider" aria-hidden="true" />
                  <button
                    type="button"
                    className="cc-dock-icon-btn"
                    aria-label={t('选择工具', 'Select tool')}
                    aria-pressed={!spacePan && tool === 'select'}
                    title={t('选择与框选多设备 (V)', 'Select & marquee (V)')}
                    onClick={() => setTool('select')}
                  >
                    <MousePointer2 size={16} />
                  </button>
                  <button
                    type="button"
                    className="cc-dock-icon-btn"
                    aria-label={t('抓手工具', 'Hand tool')}
                    aria-pressed={spacePan || tool === 'hand'}
                    title={t('抓手平移画布 (H / 按住空格)', 'Hand pan (H / Space)')}
                    onClick={() => setTool('hand')}
                  >
                    <Hand size={16} />
                  </button>
                </div>

                <span className="cc-dock-sep" />

                {/* Dead-Center Focal Add Device Button */}
                <button
                  type="button"
                  className="cc-dock-add-btn"
                  aria-label={t('添加设备', 'Add device')}
                  title={t('连接并添加新设备', 'Connect & add new device')}
                  onClick={() => {
                    if (demoMode) handleToggleDemoMode()
                    setPairingPeer(undefined)
                    setAddModalOpen(true)
                  }}
                >
                  <Plus size={19} strokeWidth={2.4} />
                </button>

                <span className="cc-dock-sep" />

                {/* Right 2: Fit All · Reminders Inbox Modal Trigger */}
                <div className="cc-dock-wing">
                  <button
                    type="button"
                    className="cc-dock-icon-btn"
                    aria-label={t('适应全部设备', 'Fit all devices')}
                    onClick={fitAll}
                    title={t('适应全部设备 (0)', 'Fit all (0)')}
                  >
                    <Maximize2 size={15} />
                  </button>
                  <button
                    type="button"
                    className="cc-dock-icon-btn relative"
                    aria-label={t('提醒待办', 'Reminders & Inbox')}
                    aria-pressed={approvalsOpen}
                    onClick={() => setApprovalsOpen(v => !v)}
                    title={t('查看所有连接设备的提醒与待办', 'All connected device reminders & todos')}
                  >
                    <Bell size={16} />
                    {pendingApprovalsCount > 0 && (
                      <span className="cc-dock-badge">{pendingApprovalsCount > 99 ? '99+' : pendingApprovalsCount}</span>
                    )}
                  </button>
                </div>
              </div>
            </div>
          )}
        </div>

        {/* Centered Modal Multi-Device Reminders & Approvals Inbox */}
        <ApprovalsDrawer
          open={approvalsOpen}
          approvals={approvals}
          activeRuns={activeRuns}
          peers={peers}
          telemetryMap={telemetryMap}
          demoMode={demoMode}
          onLocatePeer={(peerId) => {
            setApprovalsOpen(false)
            handleLocatePeer(peerId)
          }}
          onPairPeer={(targetPeer) => {
            setApprovalsOpen(false)
            setPairingPeer(targetPeer)
            setAddModalOpen(true)
          }}
          onReconnectPeer={(targetPeer) => {
            failedOpeningRef.current.delete(targetPeer.id)
            handleStartPeers([targetPeer.id])
            handleReconnectPeer(targetPeer)
          }}
          onRefresh={onRefresh}
          onClose={() => setApprovalsOpen(false)}
          onNotify={onNotify}
        />

        {/* Crisp Solid White Disconnect & Remove Confirmation Dialog */}
        <Dialog.Root open={Boolean(deleteConfirmPeers?.length)} onOpenChange={(v) => { if (!v) setDeleteConfirmPeers(null) }}>
          <Dialog.Portal>
            <Dialog.Overlay className="fixed inset-0 z-[85] bg-slate-950/24" />
            <Dialog.Content
              aria-describedby={undefined}
              className="cc-confirm-dialog"
            >
              <div className="flex items-start gap-3.5">
                <div className="size-10 rounded-2xl bg-red-50 border border-red-100 text-red-600 grid place-items-center shrink-0">
                  <AlertTriangle size={19} />
                </div>
                <div className="min-w-0">
                  <Dialog.Title className="cc-confirm-title">
                    {deleteConfirmPeers && deleteConfirmPeers.length > 1
                      ? t(`断开并移除 ${deleteConfirmPeers.length} 台设备？`, `Disconnect & remove ${deleteConfirmPeers.length} devices?`)
                      : t(`断开并移除「${deleteConfirmPeers?.[0]?.name || ''}」？`, `Disconnect & remove ${deleteConfirmPeers?.[0]?.name || ''}?`)}
                  </Dialog.Title>
                  <p className="cc-confirm-desc">
                    {t('移除后将立即断开当前实时连接并从画布中删除，后续可随时通过识别码重新连接。', 'Active remote connections will be disconnected immediately. You can reconnect anytime using the device ID.')}
                  </p>
                </div>
              </div>
              <div className="flex items-center justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setDeleteConfirmPeers(null)}
                  className="cc-confirm-cancel-btn"
                >
                  {t('取消', 'Cancel')}
                </button>
                <button
                  type="button"
                  onClick={() => deleteConfirmPeers && void handleConfirmDeletePeers(deleteConfirmPeers)}
                  className="cc-danger-submit-btn"
                >
                  {t('断开并移除', 'Disconnect & remove')}
                </button>
              </div>
            </Dialog.Content>
          </Dialog.Portal>
        </Dialog.Root>
      </div>

      {/* Add Device Modal */}
      <AddDeviceModal
        open={addModalOpen}
        initialPeer={pairingPeer}
        groups={groups}
        onClose={() => {
          setAddModalOpen(false)
          setPairingPeer(undefined)
        }}
        onAdded={handlePeerAdded}
        onNotify={onNotify}
      />
    </div>
  )
}

export const ControlCanvasView: React.FC<ControlCanvasProps> = (props) => (
  <ErrorBoundary label={t('中控画布', 'Control Canvas')}>
    <ControlCanvasInner {...props} />
  </ErrorBoundary>
)
