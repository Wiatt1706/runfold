import React from 'react'
import { Check, Monitor, Smartphone } from 'lucide-react'
import type { PendingPairInfo } from '../../api/remote'
import { t } from '../../locale'
import { DeviceIdentityBadge } from '../ui/DeviceIdentityMark'
import type { PendingPolicyDraft, PerformShareAction, TrustDurationMode } from './types'

interface Props {
  pendingPairs: PendingPairInfo[]
  working: string
  getPolicy: (pendingId: string, wantPermanent?: boolean) => PendingPolicyDraft
  setPolicy: (pendingId: string, patch: Partial<PendingPolicyDraft>) => void
  onPerform: PerformShareAction
}

export const PendingApprovalStack: React.FC<Props> = ({
  pendingPairs,
  working,
  getPolicy,
  setPolicy,
  onPerform,
}) => {
  if (!pendingPairs.length) return null

  return (
    <div className="dc-pending-stack" role="region" aria-label={t('待确认连接申请', 'Pending connection requests')}>
      {pendingPairs.map(req => {
        const pol = getPolicy(req.pending_id, req.want_permanent !== false)
        const isDesktop = req.device_kind === 'desktop'
        return (
          <div key={req.pending_id} className="dc-pending-card">
            <div className="dc-pending-head">
              <div className="dc-pending-who">
                <DeviceIdentityBadge logo={req.logo} color={req.color} size={28} />
                <div className="min-w-0">
                  <div className="dc-pending-title">
                    {isDesktop ? <Monitor size={13} /> : <Smartphone size={13} />}
                    <strong className="truncate">{req.label}</strong>
                    <span className="dc-pending-sub">{t('请求接入本机', 'wants to connect')}</span>
                  </div>
                  <div className="dc-pending-code-row">
                    <span>{t('核对四位码', 'Verify code')}</span>
                    <span className="dc-code-badge">{req.verify_code}</span>
                  </div>
                </div>
              </div>
              <div className="dc-pending-btns">
                <button
                  type="button"
                  className="dc-btn-primary"
                  disabled={!!working}
                  onClick={() => void onPerform('approve_pair', {
                    pendingId: req.pending_id,
                    direct: true,
                    control: pol.control,
                    keyboard: pol.keyboard,
                    shortcuts: pol.keyboard,
                    clipboard: pol.clipboard,
                    trust_mode: pol.trust_mode,
                    ttl_hours: pol.trust_mode === 'timed' ? 24 : 0,
                  })}
                >
                  <Check size={14} />
                  <span>{t('同意连接', 'Approve')}</span>
                </button>
                <button
                  type="button"
                  className="dc-btn-subtle"
                  disabled={!!working}
                  onClick={() => void onPerform('reject_pair', { pendingId: req.pending_id })}
                >
                  {t('拒绝', 'Reject')}
                </button>
              </div>
            </div>

            <div className="dc-pending-policy">
              <select
                aria-label={t('授权时效', 'Trust duration')}
                className="dc-select"
                value={pol.trust_mode}
                onChange={e => setPolicy(req.pending_id, { trust_mode: e.target.value as TrustDurationMode })}
              >
                <option value="permanent">{t('长期持久信任（重启/更新免重复询问）', 'Permanent trust (persists across restarts)')}</option>
                <option value="timed">{t('临时授权 24 小时', '24-hour temporary')}</option>
                <option value="session">{t('仅本次会话有效', 'This session only')}</option>
              </select>
              <label className="dc-chip-check">
                <input
                  type="checkbox"
                  checked={pol.control}
                  onChange={e => setPolicy(req.pending_id, { control: e.target.checked })}
                />
                <span>{t('键鼠控制', 'Control')}</span>
              </label>
              <label className="dc-chip-check">
                <input
                  type="checkbox"
                  checked={pol.keyboard}
                  onChange={e => setPolicy(req.pending_id, { keyboard: e.target.checked })}
                />
                <span>{t('键盘', 'Keyboard')}</span>
              </label>
              <label className="dc-chip-check">
                <input
                  type="checkbox"
                  checked={pol.clipboard}
                  onChange={e => setPolicy(req.pending_id, { clipboard: e.target.checked })}
                />
                <span>{t('剪贴板/文件', 'Clipboard')}</span>
              </label>
            </div>
          </div>
        )
      })}
    </div>
  )
}
