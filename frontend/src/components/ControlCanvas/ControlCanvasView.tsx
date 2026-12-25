import * as Dialog from '@radix-ui/react-dialog'
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  Bell,
  CheckSquare,
  FolderInput,
  Grid2x2,
  Grid3x3,
  LayoutGrid,
  List,
  Monitor,
  PanelLeftClose,
  PanelLeftOpen,
  Play,
  Plus,
  Power,
  Search,
  Smartphone,
  Sparkles,
  Trash2,
  X,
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
import { ErrorBoundary } from '../ui/ErrorBoundary'
import { AddDeviceModal } from './AddDeviceModal'
import { ApprovalsDrawer } from './ApprovalsDrawer'
import { CanvasContextMenu, type CanvasContextMenuState } from './CanvasContextMenu'
import { computeLodTier, estimateBandwidthSavingsPct } from './canvasMath'
import { DeviceListTable } from './DeviceListTable'
import { DeviceWallCard } from './DeviceWallCard'
import { FleetSidebar, type FleetScope } from './FleetSidebar'
import { FocusedRemoteStage } from './FocusedRemoteStage'
import './control-canvas.css'

export interface ControlCanvasProps {
  approvals: ApprovalItem[]
  activeRuns: ActiveRunInfo[]
  onRefresh: () => Promise<void>
  onOpenMobileModal: () => void
  onNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void
}

type ViewDensity = 'auto' | 'large' | 'medium' | 'dense' | 'list'

const DEFAULT_PREFS: CanvasPrefs = {
  x: 0,
  y: 0,
  zoom: 0.9,
  snap_enabled: true,
  show_grid: true,
  show_cursors: true,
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
  const wallRef = useRef<HTMLDivElement | null>(null)
  const searchInputRef = useRef<HTMLInputElement | null>(null)
  const [wallWidth, setWallWidth] = useState(1080)

  const [peers, setPeers] = useState<RemotePeer[]>([])
  const [groups, setGroups] = useState<CanvasGroup[]>([])
  const [prefs, setPrefs] = useState<CanvasPrefs>(DEFAULT_PREFS)
  const [localId, setLocalId] = useState<DeviceIdentity | null>(null)
  const [loading, setLoading] = useState(true)

  const [sidebarCollapsed, setSidebarCollapsed] = useState(() => window.innerWidth < 960)
  const [scope, setScope] = useState<FleetScope>({ kind: 'all' })
  const [filterKind, setFilterKind] = useState<'all' | 'desktop' | 'mobile'>('all')
  const [query, setQuery] = useState('')
  const [density, setDensity] = useState<ViewDensity>(() => {
    try {
      const saved = window.localStorage.getItem('runfold.hub.density') as ViewDensity | null
      if (saved && ['auto', 'large', 'medium', 'dense', 'list'].includes(saved)) return saved
    } catch { /* ignore */ }
    return 'auto'
  })

  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set())
  const [hoveredPeerId, setHoveredPeerId] = useState('')
  const [focusedPeerId, setFocusedPeerId] = useState('')
  const [focusQuality, setFocusQuality] = useState<StreamLodTier>('clear')

  const [addModalOpen, setAddModalOpen] = useState(false)
  const [pairingPeer, setPairingPeer] = useState<RemotePeer | undefined>(undefined)
  const [approvalsOpen, setApprovalsOpen] = useState(false)
  const [batchMoveOpen, setBatchMoveOpen] = useState(false)
  const [contextMenu, setContextMenu] = useState<CanvasContextMenuState | null>(null)
  const [deleteConfirmPeers, setDeleteConfirmPeers] = useState<RemotePeer[] | null>(null)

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

  // Viewport culling via single shared IntersectionObserver
  const [visibleIds, setVisibleIds] = useState<Set<string>>(new Set())
  const cardElMapRef = useRef<Map<string, HTMLElement>>(new Map())
  const observerRef = useRef<IntersectionObserver | null>(null)

  // Live stream engine state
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

  const hasDevices = peers.length > 0
  const groupById = useMemo(() => new Map(groups.map((g) => [g.id, g])), [groups])

  const loadCanvas = useCallback(async () => {
    try {
      const data = await peersApi.getCanvas()
      setPeers((data.peers || []).map(sanitizePeer))
      setGroups(data.groups || [])
      if (data.prefs) setPrefs({ ...DEFAULT_PREFS, ...data.prefs })
      if (data.local_identity) setLocalId(data.local_identity)
    } catch {
      // Safe fallback
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadCanvas()
  }, [loadCanvas])

  // Track wall width for responsive column & LOD sizing
  useEffect(() => {
    if (focusedPeerId) return
    const el = wallRef.current
    if (!el) return
    const update = () => {
      if (el.clientWidth > 0) setWallWidth(el.clientWidth)
    }
    update()
    const obs = new ResizeObserver(update)
    obs.observe(el)
    return () => obs.disconnect()
  }, [focusedPeerId, sidebarCollapsed])

  // Setup shared IntersectionObserver for off-screen stream hibernation
  useEffect(() => {
    if (focusedPeerId || density === 'list') {
      observerRef.current?.disconnect()
      observerRef.current = null
      return
    }
    const root = wallRef.current
    if (!root) return
    const obs = new IntersectionObserver(
      (entries) => {
        setVisibleIds((prev) => {
          let changed = false
          const next = new Set(prev)
          for (const entry of entries) {
            const pid = (entry.target as HTMLElement).dataset.peerId
            if (!pid) continue
            if (entry.isIntersecting) {
              if (!next.has(pid)) {
                next.add(pid)
                changed = true
              }
            } else if (next.has(pid)) {
              next.delete(pid)
              changed = true
            }
          }
          return changed ? next : prev
        })
      },
      { root, rootMargin: '220px 0px', threshold: 0.01 },
    )
    observerRef.current = obs
    for (const el of cardElMapRef.current.values()) {
      obs.observe(el)
    }
    return () => {
      obs.disconnect()
      if (observerRef.current === obs) observerRef.current = null
    }
  }, [focusedPeerId, density])

  const handleRegisterCardEl = useCallback((peerId: string, el: HTMLElement | null) => {
    const prevEl = cardElMapRef.current.get(peerId)
    if (prevEl && observerRef.current) {
      observerRef.current.unobserve(prevEl)
    }
    if (el) {
      cardElMapRef.current.set(peerId, el)
      observerRef.current?.observe(el)
      setVisibleIds((prev) => (prev.has(peerId) ? prev : new Set(prev).add(peerId)))
    } else {
      cardElMapRef.current.delete(peerId)
      setVisibleIds((prev) => {
        if (!prev.has(peerId)) return prev
        const next = new Set(prev)
        next.delete(peerId)
        return next
      })
    }
  }, [])

  const updateDensity = useCallback((next: ViewDensity) => {
    setDensity(next)
    try { window.localStorage.setItem('runfold.hub.density', next) } catch { /* ignore */ }
  }, [])

  // Keyboard shortcuts: Ctrl+F search, Escape clear selection/popovers, Delete selected
  useEffect(() => {
    if (focusedPeerId) return
    const onKeyDown = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null
      const tag = el?.tagName
      const inField = Boolean(tag && ['INPUT', 'TEXTAREA', 'SELECT'].includes(tag)) || Boolean(el?.isContentEditable)
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'f') {
        if (hasDevices && searchInputRef.current) {
          e.preventDefault()
          searchInputRef.current.focus()
          searchInputRef.current.select()
        }
        return
      }
      if (inField || el?.closest('[role="dialog"]')) return
      if (e.key === 'Escape') {
        setSelectedIds(new Set())
        setContextMenu(null)
        setApprovalsOpen(false)
        setBatchMoveOpen(false)
      } else if ((e.key === 'Delete' || e.key === 'Backspace') && selectedIds.size > 0) {
        e.preventDefault()
        const targets = peersRef.current.filter((p) => selectedIds.has(p.id))
        if (targets.length) setDeleteConfirmPeers(targets)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [focusedPeerId, hasDevices, selectedIds])

  const isPeerRunning = useCallback((p: RemotePeer) => {
    if (!startedIds.has(p.id)) return false
    const st = telemetryMap[p.id]?.status
    return st !== 'offline' && st !== 'error'
  }, [startedIds, telemetryMap])

  // Fleet counts for sidebar
  const counts = useMemo(() => {
    let live = 0
    let desktop = 0
    let mobile = 0
    let ungrouped = 0
    const byGroup: Record<string, { total: number; live: number }> = {}
    for (const g of groups) byGroup[g.id] = { total: 0, live: 0 }

    for (const p of peers) {
      const running = isPeerRunning(p)
      if (running) live++
      if (p.device_kind === 'mobile') mobile++
      else desktop++
      if (p.group_id && byGroup[p.group_id]) {
        byGroup[p.group_id].total++
        if (running) byGroup[p.group_id].live++
      } else {
        ungrouped++
      }
    }
    return {
      total: peers.length,
      live,
      inactive: peers.length - live,
      desktop,
      mobile,
      ungrouped,
      byGroup,
    }
  }, [peers, groups, isPeerRunning])

  const filteredPeers = useMemo(() => {
    const q = query.trim().toLowerCase()
    return peers.filter((p) => {
      if (scope.kind === 'live') {
        if (!isPeerRunning(p)) return false
      } else if (scope.kind === 'inactive') {
        if (isPeerRunning(p)) return false
      } else if (scope.kind === 'group') {
        if (p.group_id !== scope.groupId) return false
      } else if (scope.kind === 'ungrouped') {
        if (p.group_id && groupById.has(p.group_id)) return false
      }
      if (filterKind !== 'all' && p.device_kind !== filterKind) return false
      if (q) {
        const hay = `${p.name} ${p.connect_code} ${p.base_url} ${p.notes}`.toLowerCase()
        if (!hay.includes(q)) return false
      }
      return true
    })
  }, [peers, scope, filterKind, query, isPeerRunning, groupById])

  const isMobileOnlyView =
    filterKind === 'mobile' ||
    (filteredPeers.length > 0 && filteredPeers.every((p) => p.device_kind === 'mobile'))

  // Effective grid column count for responsive auto mode & accurate LOD pixel-width budgeting
  const effectiveCols = useMemo(() => {
    if (density === 'list') return 1
    if (isMobileOnlyView) {
      if (density === 'large') return Math.max(1, Math.min(3, Math.floor(wallWidth / 280)))
      if (density === 'dense') return Math.max(2, Math.floor(wallWidth / 190))
      return Math.max(1, Math.min(filteredPeers.length || 1, Math.floor(wallWidth / 235)))
    }
    if (density === 'large') return wallWidth < 760 ? 1 : 2
    if (density === 'medium') return wallWidth < 640 ? 1 : wallWidth < 1040 ? 2 : 3
    if (density === 'dense') return wallWidth < 640 ? 2 : wallWidth < 1020 ? 3 : wallWidth < 1420 ? 4 : 5
    // Smart 'auto' mode
    const n = filteredPeers.length
    if (n <= 1) return 1
    if (n === 2) return wallWidth < 760 ? 1 : 2
    if (n <= 4) return wallWidth < 760 ? 1 : 2
    if (n <= 9) return wallWidth < 680 ? 1 : wallWidth < 1080 ? 2 : 3
    return wallWidth < 680 ? 2 : wallWidth < 1080 ? 3 : wallWidth < 1480 ? 4 : 5
  }, [density, isMobileOnlyView, wallWidth, filteredPeers.length])

  const approxCardWidth = Math.max(160, Math.round((wallWidth - 40 - (effectiveCols - 1) * 16) / Math.max(1, effectiveCols)))

  // Compute adaptive LOD tier per peer (off-screen or list-view -> 'paused' zero-bandwidth hibernation!)
  const lodByPeer = useMemo(() => {
    const map: Record<string, StreamLodTier> = {}
    const visCount = visibleIds.size
    const renderedIds = new Set(filteredPeers.map((p) => p.id))
    for (const p of peers) {
      if (focusedPeerId === p.id) {
        map[p.id] = focusQuality
        continue
      }
      if (density === 'list' || !renderedIds.has(p.id)) {
        map[p.id] = 'paused'
        continue
      }
      const isVis = visibleIds.has(p.id)
      map[p.id] = computeLodTier({
        visible: isVis,
        collapsed: false,
        focused: false,
        hovered: hoveredPeerId === p.id,
        renderedWidthPx: approxCardWidth,
        bandwidthMode: prefs.bandwidth_mode,
        visibleCount: visCount,
      })
    }
    return map
  }, [peers, filteredPeers, focusedPeerId, focusQuality, density, visibleIds, hoveredPeerId, approxCardWidth, prefs.bandwidth_mode])

  // Throttled telemetry state updates
  const recordTelemetry = useCallback((peerId: string, tel: PeerStreamTelemetry) => {
    telemetryPending.current[peerId] = tel
    if (!telemetryFlushTimer.current) {
      telemetryFlushTimer.current = window.setTimeout(() => {
        telemetryFlushTimer.current = 0
        const batch = telemetryPending.current
        telemetryPending.current = {}
        if (Object.keys(batch).length) {
          setTelemetryMap((prev) => ({ ...prev, ...batch }))
        }
      }, 120)
    }
  }, [])

  const ensurePeerStream = useCallback(async (peer: RemotePeer, tier: StreamLodTier) => {
    if (!peer.has_key || streamsRef.current.has(peer.id) || openingRef.current.has(peer.id) || failedOpeningRef.current.has(peer.id)) {
      return
    }
    if (openingRef.current.size >= 6) return
    openingRef.current.add(peer.id)
    try {
      const creds = await peersApi.credentials(peer.id)
      if (!peersRef.current.some((x) => x.id === peer.id)) return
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
      setStreamQueueTick((n) => n + 1)
    }
  }, [localId, recordTelemetry])

  // Synchronize active streams with startedIds + LOD tiers
  useEffect(() => {
    const timer = window.setTimeout(() => {
      const liveSet = new Set(peers.map((p) => p.id))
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
        const isStarted = startedIds.has(p.id)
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
  }, [peers, lodByPeer, focusedPeerId, hoveredPeerId, ensurePeerStream, streamQueueTick, startedIds])

  useEffect(() => {
    return () => {
      window.clearTimeout(telemetryFlushTimer.current)
      for (const h of streamsRef.current.values()) h.close()
      streamsRef.current.clear()
    }
  }, [])

  // Aggregate metrics
  const totalBytesPerSec = useMemo(
    () => Object.values(telemetryMap).reduce((sum, item) => sum + (item.bytesPerSec || 0), 0),
    [telemetryMap],
  )
  const savingsPct = useMemo(
    () => estimateBandwidthSavingsPct(peers.length, totalBytesPerSec),
    [peers.length, totalBytesPerSec],
  )
  const pendingApprovalsCount = useMemo(() => {
    const base = approvals.filter((a) => a.status === 'pending').length + activeRuns.filter((r) => r.assistance).length
    let deviceAlerts = 0
    for (const p of peers) {
      if (!p.has_key) deviceAlerts++
      else {
        const st = telemetryMap[p.id]?.status
        if (st === 'offline' || st === 'error') deviceAlerts++
      }
    }
    return base + deviceAlerts
  }, [approvals, activeRuns, peers, telemetryMap])

  // Stream & selection actions
  const handleStartPeers = useCallback((ids: string[]) => {
    if (!ids.length) return
    for (const id of ids) failedOpeningRef.current.delete(id)
    setStartedIds((prev) => {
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
    setStartedIds((prev) => {
      const next = new Set(prev)
      for (const id of ids) next.delete(id)
      return next
    })
    setTelemetryMap((prev) => {
      const next = { ...prev }
      for (const id of ids) delete next[id]
      return next
    })
  }, [])

  const handleToggleAutoStart = useCallback((ids: string[]) => {
    if (!ids.length) return
    setAutoStartIds((prev) => {
      const allOn = ids.every((id) => prev.has(id))
      const next = new Set(prev)
      for (const id of ids) {
        if (allOn) next.delete(id)
        else next.add(id)
      }
      try {
        window.localStorage.setItem('runfold.canvas.autostart', JSON.stringify(Array.from(next)))
      } catch { /* ignore */ }
      onNotify(
        allOn
          ? t('已关闭自动启动连接', 'Disabled auto-start')
          : t('已设为自动启动连接', 'Enabled auto-start'),
        'info',
      )
      return next
    })
  }, [onNotify])

  const handleReconnectPeer = useCallback((peer: RemotePeer) => {
    const old = streamsRef.current.get(peer.id)
    if (old) {
      old.close()
      streamsRef.current.delete(peer.id)
    }
    openingRef.current.delete(peer.id)
    failedOpeningRef.current.delete(peer.id)
    setStartedIds((prev) => new Set(prev).add(peer.id))
    void ensurePeerStream(peer, focusedPeerId === peer.id ? focusQuality : 'preview')
  }, [ensurePeerStream, focusedPeerId, focusQuality])

  const handlePeerAdded = useCallback((rawPeer: RemotePeer) => {
    const peer = sanitizePeer(rawPeer)
    const oldStream = streamsRef.current.get(peer.id)
    if (oldStream) {
      oldStream.close()
      streamsRef.current.delete(peer.id)
    }
    openingRef.current.delete(peer.id)
    failedOpeningRef.current.delete(peer.id)
    setStartedIds((prev) => new Set(prev).add(peer.id))
    setPeers((prev) => {
      const exists = prev.some((p) => p.id === peer.id)
      return exists ? prev.map((p) => (p.id === peer.id ? peer : p)) : [...prev, peer]
    })
  }, [])

  const handleToggleSelect = useCallback((peerId: string, additive = true) => {
    setSelectedIds((prev) => {
      const next = additive ? new Set(prev) : new Set<string>()
      if (prev.has(peerId)) next.delete(peerId)
      else next.add(peerId)
      return next
    })
  }, [])

  const handleToggleSelectAllVisible = useCallback(() => {
    const visiblePeerIds = filteredPeers.map((p) => p.id)
    const allSelected = visiblePeerIds.length > 0 && visiblePeerIds.every((id) => selectedIds.has(id))
    if (allSelected) {
      setSelectedIds(new Set())
    } else {
      setSelectedIds(new Set(visiblePeerIds))
    }
  }, [filteredPeers, selectedIds])

  const handleRenamePeer = useCallback(async (peerId: string, nextName: string) => {
    setPeers((prev) => prev.map((p) => (p.id === peerId ? { ...p, name: nextName } : p)))
    try {
      await peersApi.patchPeer(peerId, { name: nextName })
    } catch { /* ignore */ }
  }, [])

  const handleAssignPeersGroup = useCallback(async (peerIds: string[], groupId: string) => {
    if (!peerIds.length) return
    const idSet = new Set(peerIds)
    const nextPeers = peersRef.current.map((p) => (idSet.has(p.id) ? { ...p, group_id: groupId } : p))
    setPeers(nextPeers)
    setBatchMoveOpen(false)
    try {
      await peersApi.saveLayout({
        peers: peerIds.map((id) => ({ id, group_id: groupId })),
      })
      const gName = groupId ? (groupsRef.current.find((g) => g.id === groupId)?.name || '') : ''
      onNotify(
        groupId
          ? t(`已将 ${peerIds.length} 台设备移入「${gName}」`, `Moved ${peerIds.length} device(s) to ${gName}`)
          : t(`已将 ${peerIds.length} 台设备移出分组`, `Ungrouped ${peerIds.length} device(s)`),
        'success',
      )
    } catch (e: any) {
      onNotify(e?.message || t('更新分组失败', 'Failed to update group'), 'error')
    }
  }, [onNotify])

  const handleReorderPeers = useCallback((sourceId: string, targetId: string) => {
    setPeers((prev) => {
      const fromIdx = prev.findIndex((p) => p.id === sourceId)
      const toIdx = prev.findIndex((p) => p.id === targetId)
      if (fromIdx < 0 || toIdx < 0 || fromIdx === toIdx) return prev
      const next = [...prev]
      const [moved] = next.splice(fromIdx, 1)
      next.splice(toIdx, 0, moved)
      const reindexed = next.map((p, idx) => ({ ...p, z_index: idx + 1 }))
      void peersApi.saveLayout({
        peers: reindexed.map((p) => ({ id: p.id, z_index: p.z_index })),
      }).catch(() => {})
      return reindexed
    })
  }, [])

  const handleCreateGroup = useCallback(async (name: string, color: string, memberIds: string[] = []) => {
    try {
      const created = await peersApi.createGroup({
        name,
        color,
        member_ids: memberIds,
      })
      setGroups((prev) => [...prev, created])
      if (memberIds.length) {
        const mSet = new Set(memberIds)
        setPeers((prev) => prev.map((p) => (mSet.has(p.id) ? { ...p, group_id: created.id } : p)))
      }
      onNotify(t(`已创建分组「${created.name}」`, `Created group ${created.name}`), 'success')
    } catch (e: any) {
      onNotify(e?.message || t('创建分组失败', 'Failed to create group'), 'error')
    }
  }, [onNotify])

  const handleRenameGroup = useCallback(async (groupId: string, name: string) => {
    setGroups((prev) => prev.map((g) => (g.id === groupId ? { ...g, name } : g)))
    try {
      await peersApi.patchGroup(groupId, { name })
    } catch { /* ignore */ }
  }, [])

  const handleDeleteGroup = useCallback(async (groupId: string) => {
    setGroups((prev) => prev.filter((g) => g.id !== groupId))
    setPeers((prev) => prev.map((p) => (p.group_id === groupId ? { ...p, group_id: '' } : p)))
    setScope((cur) => (cur.kind === 'group' && cur.groupId === groupId ? { kind: 'all' } : cur))
    try {
      await peersApi.deleteGroup(groupId)
      onNotify(t('已解散分组（设备保留在工作台）', 'Deleted group (devices kept)'), 'info')
    } catch { /* ignore */ }
  }, [onNotify])

  const handleConfirmDeletePeers = useCallback(async (targets: RemotePeer[]) => {
    if (!targets.length) return
    const idSet = new Set(targets.map((p) => p.id))
    for (const p of targets) {
      const h = streamsRef.current.get(p.id)
      if (h) {
        h.close()
        streamsRef.current.delete(p.id)
      }
    }
    setStartedIds((prev) => {
      const next = new Set(prev)
      for (const id of idSet) next.delete(id)
      return next
    })
    setPeers((prev) => prev.filter((p) => !idSet.has(p.id)))
    setSelectedIds((prev) => {
      const next = new Set(prev)
      for (const id of idSet) next.delete(id)
      return next
    })
    if (focusedPeerId && idSet.has(focusedPeerId)) setFocusedPeerId('')
    setDeleteConfirmPeers(null)
    for (const p of targets) {
      try { await peersApi.deletePeer(p.id) } catch { /* ignore */ }
    }
    onNotify(
      targets.length === 1
        ? t(`已断开并移除「${targets[0].name}」`, `Removed ${targets[0].name}`)
        : t(`已断开并移除 ${targets.length} 台设备`, `Removed ${targets.length} devices`),
      'info',
    )
  }, [focusedPeerId, onNotify])

  const handleCycleBandwidth = useCallback(() => {
    const order: Array<CanvasPrefs['bandwidth_mode']> = ['auto', 'eco', 'high']
    const next = order[(order.indexOf(prefs.bandwidth_mode) + 1) % order.length]
    setPrefs((prev) => ({ ...prev, bandwidth_mode: next }))
    void peersApi.saveLayout({ prefs: { bandwidth_mode: next } }).catch(() => {})
    const msg =
      next === 'eco'
        ? t('已切换至「极致省流模式」：大幅降低带宽占用', 'Switched to Eco bandwidth mode')
        : next === 'high'
          ? t('已切换至「高清优先模式」：视口内更高清晰度', 'Switched to High quality mode')
          : t('已切换至「智能省流模式」：按卡片尺寸自动调度画质', 'Switched to Auto smart LOD mode')
    onNotify(msg, 'info')
  }, [prefs.bandwidth_mode, onNotify])

  const handleExpandPeer = useCallback((peer: RemotePeer) => {
    setFocusQuality('clear')
    setFocusedPeerId(peer.id)
    if (peer.has_key) {
      failedOpeningRef.current.delete(peer.id)
      setStartedIds((prev) => new Set(prev).add(peer.id))
      const handle = streamsRef.current.get(peer.id)
      if (handle) {
        handle.setFocused(true)
        handle.setLod('clear')
      }
    }
  }, [])

  const handleExitFocus = useCallback(() => {
    if (focusedPeerId) {
      const handle = streamsRef.current.get(focusedPeerId)
      handle?.setFocused(false)
    }
    setFocusedPeerId('')
  }, [focusedPeerId])

  const handleHoverChange = useCallback((id: string, hovered: boolean) => {
    setHoveredPeerId((prev) => (hovered ? id : prev === id ? '' : prev))
  }, [])

  // Single-device focused takeover view
  const focusedPeer = focusedPeerId ? peers.find((p) => p.id === focusedPeerId) : undefined
  if (focusedPeer) {
    return (
      <FocusedRemoteStage
        peer={focusedPeer}
        streamHandle={streamsRef.current.get(focusedPeer.id)}
        telemetry={telemetryMap[focusedPeer.id]}
        started={startedIds.has(focusedPeer.id)}
        onStartStream={(targetPeer) => handleStartPeers([targetPeer.id])}
        onStopStream={(targetPeer) => handleStopPeers([targetPeer.id])}
        onPair={(targetPeer) => {
          setFocusedPeerId('')
          setPairingPeer(targetPeer)
          setAddModalOpen(true)
        }}
        onExit={handleExitFocus}
        onReconnect={handleReconnectPeer}
        onQualityOverride={(tier) => {
          setFocusQuality(tier)
          streamsRef.current.get(focusedPeer.id)?.setLod(tier)
        }}
        onNotify={onNotify}
      />
    )
  }

  const scopeTitle =
    scope.kind === 'all'
      ? t('全部设备', 'All devices')
      : scope.kind === 'live'
        ? t('在线运行', 'Live devices')
        : scope.kind === 'inactive'
          ? t('待启动 / 离线', 'Idle & Offline')
          : scope.kind === 'ungrouped'
            ? t('未分组设备', 'Ungrouped')
            : (groupById.get(scope.groupId)?.name || t('分组设备', 'Group'))

  const allVisibleSelected = filteredPeers.length > 0 && filteredPeers.every((p) => selectedIds.has(p.id))

  return (
    <div
      className="hub-root cc-root"
      data-empty={!hasDevices}
      onClick={() => {
        if (contextMenu) setContextMenu(null)
        if (batchMoveOpen) setBatchMoveOpen(false)
      }}
    >
      {/* Left Enterprise Fleet & Group Navigation Rail */}
      {hasDevices && (
        <FleetSidebar
          collapsed={sidebarCollapsed}
          scope={scope}
          onScopeChange={(next) => {
            setScope(next)
            setSelectedIds(new Set())
          }}
          filterKind={filterKind}
          onFilterKindChange={setFilterKind}
          groups={groups}
          counts={counts}
          bandwidthMode={prefs.bandwidth_mode}
          savingsPct={savingsPct}
          totalBpsText={fmtTotalBitrate(totalBytesPerSec)}
          onCycleBandwidth={handleCycleBandwidth}
          onCreateGroup={(name, color) => handleCreateGroup(name, color)}
          onRenameGroup={handleRenameGroup}
          onDeleteGroup={handleDeleteGroup}
          onDropPeerToGroup={(peerId, gid) => void handleAssignPeersGroup([peerId], gid)}
          onOpenMobileModal={onOpenMobileModal}
        />
      )}

      {/* Main Workspace Area */}
      <div className="hub-main">
        {/* Clean Enterprise Top Operational Toolbar */}
        <header className="hub-topbar">
          <div className="hub-topbar-left">
            {hasDevices && (
              <button
                type="button"
                className="hub-bar-icon-btn"
                aria-label={sidebarCollapsed ? t('展开分组栏', 'Expand sidebar') : t('收起分组栏', 'Collapse sidebar')}
                title={sidebarCollapsed ? t('展开分组栏', 'Expand sidebar') : t('收起分组栏', 'Collapse sidebar')}
                onClick={() => setSidebarCollapsed((v) => !v)}
              >
                {sidebarCollapsed ? <PanelLeftOpen size={15} /> : <PanelLeftClose size={15} />}
              </button>
            )}
            <div className="hub-scope-heading">
              <span className="hub-scope-title">{hasDevices ? scopeTitle : t('设备中控台', 'Device Console')}</span>
              {hasDevices && (
                <span className="hub-scope-pill" role="status" title={t('在线 / 全部设备', 'Live / Total')}>
                  <span className="cc-dot-live" />
                  <strong>{counts.live}</strong>
                  <span className="opacity-55">/ {counts.total}</span>
                </span>
              )}
            </div>
          </div>

          {hasDevices && (
            <div className="hub-search-box">
              <Search size={13} className="text-slate-400 shrink-0" />
              <input
                ref={searchInputRef}
                aria-label={t('搜索设备', 'Search devices')}
                placeholder={t('搜索名称、识别码或地址…', 'Search name, ID, or address…')}
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Escape') {
                    setQuery('')
                    e.currentTarget.blur()
                  }
                }}
              />
              {query && (
                <button
                  type="button"
                  className="text-slate-400 hover:text-slate-700"
                  aria-label={t('清空搜索', 'Clear search')}
                  onClick={() => setQuery('')}
                >
                  <X size={13} />
                </button>
              )}
            </div>
          )}

          <div className="hub-topbar-right">
            {hasDevices && (
              <div className="hub-density-seg" role="group" aria-label={t('视图布局', 'View layout')}>
                {([
                  ['auto', t('自动', 'Auto'), Sparkles],
                  ['large', t('大图', 'Large'), Grid2x2],
                  ['medium', t('标准', 'Grid'), LayoutGrid],
                  ['dense', t('密集', 'Dense'), Grid3x3],
                  ['list', t('列表', 'List'), List],
                ] as const).map(([key, label, Icon]) => (
                  <button
                    key={key}
                    type="button"
                    aria-pressed={density === key}
                    title={label}
                    onClick={() => updateDensity(key)}
                  >
                    <Icon size={13} />
                    <span className="hidden xl:inline">{label}</span>
                  </button>
                ))}
              </div>
            )}

            <button
              type="button"
              className="hub-bar-btn"
              data-active={approvalsOpen}
              onClick={(e) => {
                e.stopPropagation()
                setApprovalsOpen((v) => !v)
              }}
              title={t('设备提醒与审批待办', 'Reminders & Approvals')}
            >
              <Bell size={14} />
              <span className="hidden md:inline">{t('提醒待办', 'Reminders')}</span>
              {pendingApprovalsCount > 0 && <span className="hub-alert-badge">{pendingApprovalsCount}</span>}
            </button>

            <button
              type="button"
              className="hub-primary-btn"
              onClick={() => {
                setPairingPeer(undefined)
                setAddModalOpen(true)
              }}
            >
              <Plus size={14} strokeWidth={2.4} />
              <span>{t('连接设备', 'Connect')}</span>
            </button>
          </div>
        </header>

        {/* Contextual Batch Action Bar (when 1+ devices selected) */}
        {hasDevices && selectedIds.size > 0 && (
          <div className="hub-batch-bar" onClick={(e) => e.stopPropagation()}>
            <div className="flex items-center gap-2.5">
              <button type="button" className="hub-batch-btn" onClick={handleToggleSelectAllVisible}>
                <CheckSquare size={13} />
                <span>{allVisibleSelected ? t('取消全选', 'Deselect all') : t('全选当前', 'Select all')}</span>
              </button>
              <span className="text-[12px] font-semibold text-[#0f172a]">
                {t(`已选 ${selectedIds.size} 台`, `${selectedIds.size} selected`)}
              </span>
            </div>

            <div className="flex items-center gap-1.5 flex-wrap">
              <button
                type="button"
                className="hub-batch-btn hub-batch-primary"
                onClick={() => handleStartPeers(Array.from(selectedIds))}
              >
                <Play size={12} fill="currentColor" />
                <span>{t('批量启动', 'Start')}</span>
              </button>
              <button
                type="button"
                className="hub-batch-btn"
                onClick={() => handleStopPeers(Array.from(selectedIds))}
              >
                <Power size={12} />
                <span>{t('批量断开', 'Stop')}</span>
              </button>
              <button
                type="button"
                className="hub-batch-btn"
                onClick={() => handleToggleAutoStart(Array.from(selectedIds))}
              >
                <Zap size={12} />
                <span>{t('自动启动', 'Auto-start')}</span>
              </button>

              <div className="relative">
                <button
                  type="button"
                  className="hub-batch-btn"
                  onClick={() => setBatchMoveOpen((v) => !v)}
                >
                  <FolderInput size={12} />
                  <span>{t('移至分组', 'Move group')}</span>
                </button>
                {batchMoveOpen && (
                  <div className="hub-dropdown-menu">
                    <button
                      type="button"
                      onClick={() => void handleAssignPeersGroup(Array.from(selectedIds), '')}
                    >
                      {t('移出分组（未分组）', 'Ungrouped')}
                    </button>
                    {groups.map((g) => (
                      <button
                        key={g.id}
                        type="button"
                        onClick={() => void handleAssignPeersGroup(Array.from(selectedIds), g.id)}
                      >
                        <span className="hub-group-dot" style={{ backgroundColor: g.color || '#365ce5' }} />
                        <span className="truncate">{g.name}</span>
                      </button>
                    ))}
                  </div>
                )}
              </div>

              <button
                type="button"
                className="hub-batch-btn hub-batch-danger"
                onClick={() => {
                  const targets = peersRef.current.filter((p) => selectedIds.has(p.id))
                  if (targets.length) setDeleteConfirmPeers(targets)
                }}
              >
                <Trash2 size={12} />
                <span>{t('移除', 'Remove')}</span>
              </button>

              <button
                type="button"
                className="hub-bar-icon-btn"
                aria-label={t('清空选择', 'Clear selection')}
                onClick={() => setSelectedIds(new Set())}
              >
                <X size={14} />
              </button>
            </div>
          </div>
        )}

        {/* Main Scrollable Device Wall / List / Empty State */}
        <div ref={wallRef} className="hub-wall-scroll">
          {!loading && !hasDevices && (
            <div className="hub-empty-wrap">
              <div className="cc-empty-minimal">
                <div className="cc-empty-glyph" aria-hidden="true">
                  <Monitor size={28} strokeWidth={1.6} className="text-[#0f172a]" />
                  <Smartphone size={22} strokeWidth={1.6} className="text-[#0071e3] -ml-1.5 mt-1.5" />
                </div>
                <h2>{t('多设备中控台', 'Device Control Console')}</h2>
                <p>{t('按分组统一管理所有电脑与手机，同屏低带宽监控，一键进入专注远控。', 'Organize every PC and phone by group, monitor live with adaptive LOD streaming, and jump into focused remote control in one click.')}</p>
                <div className="cc-empty-actions">
                  <button type="button" className="cc-modal-submit-btn" onClick={() => setAddModalOpen(true)}>
                    <Plus size={15} />
                    <span>{t('连接并添加设备', 'Connect device')}</span>
                  </button>
                </div>
                <div className="cc-empty-links">
                  <button
                    type="button"
                    className="cc-empty-link"
                    onClick={async () => {
                      try {
                        const peer = await peersApi.addLocal()
                        handlePeerAdded(peer)
                        onNotify(t('已添加本机实时画面到工作台', 'Added this PC to console'), 'success')
                      } catch (e: any) {
                        onNotify(e?.message || t('添加失败', 'Failed'), 'error')
                      }
                    }}
                  >
                    <Monitor size={13} />{t('添加本机画面体验', 'Add this PC')}
                  </button>
                  <button type="button" className="cc-empty-link" onClick={onOpenMobileModal}>
                    {t('查看本机被控码', 'Host ID')}
                  </button>
                </div>
              </div>
            </div>
          )}

          {!loading && hasDevices && filteredPeers.length === 0 && (
            <div className="hub-empty-wrap">
              <div className="cc-empty-minimal">
                <h2 className="!text-[17px]">{t('当前筛选下暂无设备', 'No matching devices')}</h2>
                <p className="!mb-4">{t('请调整搜索关键词、终端类型或切换左侧分组视图。', 'Try adjusting your search query, device filter, or active group.')}</p>
                <button
                  type="button"
                  className="hub-bar-btn"
                  onClick={() => {
                    setQuery('')
                    setFilterKind('all')
                    setScope({ kind: 'all' })
                  }}
                >
                  {t('查看全部设备', 'Show all devices')}
                </button>
              </div>
            </div>
          )}

          {hasDevices && filteredPeers.length > 0 && density === 'list' && (
            <DeviceListTable
              peers={filteredPeers}
              groups={groups}
              telemetryMap={telemetryMap}
              selectedIds={selectedIds}
              startedIds={startedIds}
              autoStartIds={autoStartIds}
              onToggleSelect={(id) => handleToggleSelect(id, true)}
              onToggleSelectAll={handleToggleSelectAllVisible}
              onExpand={handleExpandPeer}
              onPair={(p) => {
                setPairingPeer(p)
                setAddModalOpen(true)
              }}
              onStartStream={(p) => handleStartPeers([p.id])}
              onStopStream={(p) => handleStopPeers([p.id])}
              onToggleAutoStart={(p) => handleToggleAutoStart([p.id])}
              onReconnect={handleReconnectPeer}
              onAssignGroup={(pid, gid) => void handleAssignPeersGroup([pid], gid)}
              onRemove={(p) => setDeleteConfirmPeers([p])}
            />
          )}

          {hasDevices && filteredPeers.length > 0 && density !== 'list' && (
            <div
              className="hub-grid"
              data-single={filteredPeers.length === 1 && density === 'auto'}
              data-mobile-only={isMobileOnlyView}
              style={{
                gridTemplateColumns:
                  filteredPeers.length === 1 && density === 'auto'
                    ? (isMobileOnlyView ? 'minmax(260px, 340px)' : 'minmax(320px, 820px)')
                    : `repeat(${effectiveCols}, minmax(0, 1fr))`,
              }}
            >
              {filteredPeers.map((peer) => (
                <DeviceWallCard
                  key={peer.id}
                  peer={peer}
                  group={peer.group_id ? groupById.get(peer.group_id) : undefined}
                  lod={lodByPeer[peer.id] || 'paused'}
                  telemetry={telemetryMap[peer.id]}
                  streamHandle={streamsRef.current.get(peer.id)}
                  selected={selectedIds.has(peer.id)}
                  selectionMode={selectedIds.size > 0}
                  started={startedIds.has(peer.id)}
                  autoStart={autoStartIds.has(peer.id)}
                  portraitStage={isMobileOnlyView}
                  compact={density === 'dense' || effectiveCols >= 4}
                  showCursors={prefs.show_cursors}
                  onRegisterElement={handleRegisterCardEl}
                  onToggleSelect={handleToggleSelect}
                  onHoverChange={handleHoverChange}
                  onExpand={handleExpandPeer}
                  onPair={(targetPeer) => {
                    setPairingPeer(targetPeer)
                    setAddModalOpen(true)
                  }}
                  onStartStream={(targetPeer) => handleStartPeers([targetPeer.id])}
                  onStopStream={(targetPeer) => handleStopPeers([targetPeer.id])}
                  onToggleAutoStart={(targetPeer) => handleToggleAutoStart([targetPeer.id])}
                  onReconnect={handleReconnectPeer}
                  onRename={handleRenamePeer}
                  onRemove={(targetPeer) => setDeleteConfirmPeers([targetPeer])}
                  onReorderDrop={handleReorderPeers}
                  onContextMenu={(ev, targetPeer) => {
                    const isMulti = selectedIds.has(targetPeer.id) && selectedIds.size >= 2
                    if (!isMulti) setSelectedIds(new Set([targetPeer.id]))
                    setContextMenu({
                      x: Math.min(ev.clientX, Math.max(16, window.innerWidth - 228)),
                      y: Math.min(ev.clientY, Math.max(52, window.innerHeight - 280)),
                      mode: isMulti ? 'selection' : 'peer',
                      peer: targetPeer,
                    })
                  }}
                />
              ))}
            </div>
          )}
        </div>

        {/* Context Menu */}
        {contextMenu && (
          <CanvasContextMenu
            menu={contextMenu}
            selectedIds={selectedIds}
            startedIds={startedIds}
            autoStartIds={autoStartIds}
            onClose={() => setContextMenu(null)}
            onCreateGroup={() => {
              const ids = contextMenu.mode === 'selection'
                ? Array.from(selectedIds)
                : contextMenu.peer ? [contextMenu.peer.id] : []
              void handleCreateGroup(
                t(`设备组 ${groupsRef.current.length + 1}`, `Group ${groupsRef.current.length + 1}`),
                '#365ce5',
                ids,
              )
            }}
            onUngroupPeers={(ids) => void handleAssignPeersGroup(Array.from(ids), '')}
            onStartPeers={handleStartPeers}
            onStopPeers={handleStopPeers}
            onToggleAutoStart={handleToggleAutoStart}
            onRequestDeleteSelection={() => {
              const targets = peersRef.current.filter((p) => selectedIds.has(p.id))
              if (targets.length) setDeleteConfirmPeers(targets)
            }}
            onRequestDeletePeer={(target) => setDeleteConfirmPeers([target])}
            onExpandPeer={handleExpandPeer}
            onReconnectPeer={handleReconnectPeer}
            onAddDevice={() => {
              setPairingPeer(undefined)
              setAddModalOpen(true)
            }}
          />
        )}

        {/* Reminders & Approvals Popover */}
        <ApprovalsDrawer
          open={approvalsOpen}
          approvals={approvals}
          activeRuns={activeRuns}
          peers={peers}
          telemetryMap={telemetryMap}
          onLocatePeer={(peerId) => {
            setApprovalsOpen(false)
            setScope({ kind: 'all' })
            setFilterKind('all')
            setQuery('')
            setSelectedIds(new Set([peerId]))
            window.setTimeout(() => {
              cardElMapRef.current.get(peerId)?.scrollIntoView({ behavior: 'smooth', block: 'center' })
            }, 60)
          }}
          onPairPeer={(targetPeer) => {
            setApprovalsOpen(false)
            setPairingPeer(targetPeer)
            setAddModalOpen(true)
          }}
          onReconnectPeer={handleReconnectPeer}
          onRefresh={onRefresh}
          onClose={() => setApprovalsOpen(false)}
          onNotify={onNotify}
        />

        {/* Disconnect & Remove Confirmation Dialog */}
        <Dialog.Root open={Boolean(deleteConfirmPeers?.length)} onOpenChange={(v) => { if (!v) setDeleteConfirmPeers(null) }}>
          <Dialog.Portal>
            <Dialog.Overlay className="fixed inset-0 z-[85] bg-slate-950/24" />
            <Dialog.Content aria-describedby={undefined} className="cc-confirm-dialog">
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
                    {t('移除后将立即断开当前实时连接并从工作台删除，历史连接记录会保留以便随时快捷重连。', 'Active remote streams will disconnect immediately. Connection history is kept for quick reconnect.')}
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
        existingPeers={peers}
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
  <ErrorBoundary label={t('设备中控', 'Device Console')}>
    <ControlCanvasInner {...props} />
  </ErrorBoundary>
)
