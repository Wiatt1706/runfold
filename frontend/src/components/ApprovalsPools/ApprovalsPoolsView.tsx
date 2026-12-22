import type { ActiveRunInfo, ApprovalItem, DataPool } from '../../types'
import { ControlCanvasView } from '../ControlCanvas/ControlCanvasView'
import { Pools } from './Pools'

export interface Props {
  subTab: 'approvals' | 'pools'
  approvals: ApprovalItem[]
  activeRuns: ActiveRunInfo[]
  pools: DataPool[]
  onRefresh: () => Promise<void>
  onOpenMobileModal: () => void
  onNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void
}

export function ApprovalsPoolsView(props: Props) {
  return props.subTab === 'pools' ? (
    <Pools {...props} />
  ) : (
    <ControlCanvasView
      approvals={props.approvals}
      activeRuns={props.activeRuns}
      onRefresh={props.onRefresh}
      onOpenMobileModal={props.onOpenMobileModal}
      onNotify={props.onNotify}
    />
  )
}
