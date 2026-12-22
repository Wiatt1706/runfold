import type { PairedDeviceInfo } from '../../api/remote'

export type ConnectRouteMode = 'auto' | 'lan' | 'remote'
export type TrustDurationMode = 'permanent' | 'session' | 'timed'

export interface PendingPolicyDraft {
  trust_mode: TrustDurationMode
  control: boolean
  keyboard: boolean
  clipboard: boolean
}

export type ShareActionName =
  | 'permissions'
  | 'disconnect'
  | 'revoke'
  | 'test'
  | 'approve_pair'
  | 'reject_pair'
  | 'revoke_device'
  | 'update_device'
  | 'disconnect_device'

export interface ShareActionOptions {
  keyboard?: boolean
  direct?: boolean
  control?: boolean
  shortcuts?: boolean
  clipboard?: boolean
  trust_mode?: TrustDurationMode
  ttl_hours?: number
  binding?: string
  pendingId?: string
}

export type PerformShareAction = (key: ShareActionName, opts?: ShareActionOptions) => Promise<void>
export type UpdateDeviceField = (dev: PairedDeviceInfo, patch: Partial<PairedDeviceInfo>) => void
