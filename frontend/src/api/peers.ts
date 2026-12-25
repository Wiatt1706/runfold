import { req } from './client'
import type { ShareStatus } from './remote'
import {
  openRemoteSession,
  type ControlFloorState,
  type PeerStreamHandle,
  type PeerStreamTelemetry,
  type RemoteSessionCredentials,
} from './remote/sessionCore'
import type {
  CanvasGroup,
  CanvasPrefs,
  DeviceIdentity,
  MobileInfo,
  PeerHistoryItem,
  RemotePeer,
} from '../types'

export type { ControlFloorState, PeerStreamHandle, PeerStreamTelemetry }
export type PeerCredentials = RemoteSessionCredentials
export { openRemoteSession as openPeerStream }

const localHeaders = { 'X-Runfold-Local': 'studio' }

export interface CanvasStateResponse {
  peers: RemotePeer[]
  groups: CanvasGroup[]
  prefs: CanvasPrefs
  local_identity: DeviceIdentity
  inbound: ShareStatus
  relay: MobileInfo['relay']
}

export const peersApi = {
  getCanvas: (signal?: AbortSignal) =>
    req<CanvasStateResponse>('/api/peers/canvas', { headers: localHeaders, cache: 'no-store', signal }),

  listHistory: (limit = 20, signal?: AbortSignal) =>
    req<{ items: PeerHistoryItem[] }>(`/api/peers/history?limit=${limit}`, { headers: localHeaders, cache: 'no-store', signal }),

  deleteHistory: (historyId: string) =>
    req<{ ok: boolean }>(`/api/peers/history/${encodeURIComponent(historyId)}`, { method: 'DELETE', headers: localHeaders }),

  clearHistory: () =>
    req<{ ok: boolean; deleted: number }>('/api/peers/history', { method: 'DELETE', headers: localHeaders }),

  upsertPeer: (payload: Partial<RemotePeer> & { name: string; base_url: string; pin?: string; device_key?: string }) =>
    req<RemotePeer>('/api/peers', { method: 'POST', headers: localHeaders, body: JSON.stringify(payload) }),

  patchPeer: (peerId: string, patch: Partial<RemotePeer>) =>
    req<RemotePeer>(`/api/peers/${encodeURIComponent(peerId)}`, {
      method: 'PATCH',
      headers: localHeaders,
      body: JSON.stringify(patch),
    }),

  deletePeer: (peerId: string) =>
    req<{ ok: boolean }>(`/api/peers/${encodeURIComponent(peerId)}`, { method: 'DELETE', headers: localHeaders }),

  credentials: (peerId: string, signal?: AbortSignal) =>
    req<PeerCredentials>(`/api/peers/${encodeURIComponent(peerId)}/credentials`, {
      headers: localHeaders,
      cache: 'no-store',
      signal,
    }),

  addLocal: () =>
    req<RemotePeer>('/api/peers/add-local', { method: 'POST', headers: localHeaders }),

  createGroup: (payload: {
    name: string
    color?: string
    x?: number
    y?: number
    width?: number
    height?: number
    member_ids?: string[]
  }) =>
    req<CanvasGroup>('/api/peers/groups', { method: 'POST', headers: localHeaders, body: JSON.stringify(payload) }),

  patchGroup: (groupId: string, patch: Partial<CanvasGroup>) =>
    req<CanvasGroup>(`/api/peers/groups/${encodeURIComponent(groupId)}`, {
      method: 'PATCH',
      headers: localHeaders,
      body: JSON.stringify(patch),
    }),

  deleteGroup: (groupId: string) =>
    req<{ ok: boolean }>(`/api/peers/groups/${encodeURIComponent(groupId)}`, { method: 'DELETE', headers: localHeaders }),

  saveLayout: (payload: {
    peers?: Array<Partial<RemotePeer> & { id: string }>
    groups?: Array<Partial<CanvasGroup> & { id: string }>
    prefs?: Partial<CanvasPrefs>
  }) =>
    req<{ ok: boolean; peers: RemotePeer[]; groups: CanvasGroup[]; prefs: CanvasPrefs }>('/api/peers/layout', {
      method: 'POST',
      headers: localHeaders,
      body: JSON.stringify(payload),
    }),

  initiatePair: (payload: {
    target: string
    name?: string
    pin?: string
    device_kind?: 'desktop' | 'mobile'
    group_id?: string
    want_permanent?: boolean
    relay_url?: string
  }, signal?: AbortSignal) =>
    req<{
      status: 'approved' | 'pending'
      peer?: RemotePeer
      pending_id?: string
      verify_code?: string
      base_url?: string
      resolved?: { name?: string; device_kind?: 'desktop' | 'mobile'; connect_code?: string; base_url: string }
    }>('/api/peers/pair', { method: 'POST', headers: localHeaders, body: JSON.stringify(payload), signal }),

  pollPair: (payload: {
    base_url: string
    pending_id: string
    name?: string
    device_kind?: 'desktop' | 'mobile'
    connect_code?: string
    group_id?: string
  }, signal?: AbortSignal) =>
    req<{ status: 'approved' | 'pending' | 'rejected' | 'expired'; peer?: RemotePeer; verify_code?: string }>(
      '/api/peers/pair/poll',
      { method: 'POST', headers: localHeaders, body: JSON.stringify(payload), signal },
    ),

  cancelPair: (base_url: string, pending_id: string) =>
    req<{ ok: boolean }>('/api/peers/pair/cancel', {
      method: 'POST',
      headers: localHeaders,
      body: JSON.stringify({ base_url, pending_id }),
    }),
}
