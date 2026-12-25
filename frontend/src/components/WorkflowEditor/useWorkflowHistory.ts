import { useCallback, useState, type Dispatch, type MutableRefObject, type SetStateAction } from 'react'
import type { Workflow, WorkflowStep } from '../../types'
import type { EditorViewMode } from './WorkflowCommands'
import { findStepInTree } from './stepTree'

const MAX_HISTORY = 40

interface UseWorkflowHistoryOptions {
  draftRef: MutableRefObject<Workflow | null>
  recordingRef: MutableRefObject<boolean>
  viewModeRef: MutableRefObject<EditorViewMode>
  setDraft: Dispatch<SetStateAction<Workflow | null>>
  setDirty: Dispatch<SetStateAction<boolean>>
  setEditTick: Dispatch<SetStateAction<number>>
  setSelectedStepId: Dispatch<SetStateAction<string | null>>
  onBeforeCommit: () => void
  invalidatePending: () => void
  renderCodeForSteps: (steps: WorkflowStep[]) => Promise<unknown> | void
  scheduleCodeRefresh: (steps: WorkflowStep[]) => void
  onNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void
}

export function useWorkflowHistory({
  draftRef,
  recordingRef,
  viewModeRef,
  setDraft,
  setDirty,
  setEditTick,
  setSelectedStepId,
  onBeforeCommit,
  invalidatePending,
  renderCodeForSteps,
  scheduleCodeRefresh,
  onNotify,
}: UseWorkflowHistoryOptions) {
  const [undoStack, setUndoStack] = useState<WorkflowStep[][]>([])
  const [redoStack, setRedoStack] = useState<WorkflowStep[][]>([])

  const clearHistory = useCallback(() => {
    setUndoStack([])
    setRedoStack([])
  }, [])

  const pushUndoSnapshot = useCallback((snapshot: WorkflowStep[]) => {
    setUndoStack((prev) => [...prev.slice(-(MAX_HISTORY - 1)), snapshot])
  }, [])

  const commitSteps = useCallback(
    (nextSteps: WorkflowStep[], opts?: { pushHistory?: boolean; immediateCode?: boolean }) => {
      if (recordingRef.current) {
        onNotify('录制中已锁定步骤编辑，完成或放弃录制后再修改', 'warn')
        return
      }
      const cur = draftRef.current
      if (!cur) return
      if (cur.steps === nextSteps) return
      onBeforeCommit()
      invalidatePending()
      setRedoStack([])
      if (opts?.pushHistory !== false) {
        const snapshot = cur.steps
        setUndoStack((prev) => [...prev.slice(-(MAX_HISTORY - 1)), snapshot])
      }
      setDraft((prev) => (prev ? { ...prev, steps: nextSteps } : prev))
      setDirty(true)
      setEditTick((t) => t + 1)
      if (opts?.immediateCode) {
        if (viewModeRef.current === 'split' || viewModeRef.current === 'code') {
          void renderCodeForSteps(nextSteps)
        }
      } else {
        scheduleCodeRefresh(nextSteps)
      }
    },
    [
      draftRef,
      recordingRef,
      viewModeRef,
      setDraft,
      setDirty,
      setEditTick,
      onBeforeCommit,
      invalidatePending,
      renderCodeForSteps,
      scheduleCodeRefresh,
      onNotify,
    ],
  )

  const handleUndo = useCallback(() => {
    const cur = draftRef.current
    if (!cur || undoStack.length === 0) return
    const previous = undoStack[undoStack.length - 1]
    setUndoStack((prev) => prev.slice(0, -1))
    setRedoStack((prev) => [...prev, cur.steps])
    setDraft((prev) => (prev ? { ...prev, steps: previous } : prev))
    setDirty(true)
    setSelectedStepId((id) => (id && findStepInTree(previous, id) ? id : null))
    setEditTick((t) => t + 1)
    scheduleCodeRefresh(previous)
    onNotify('已撤销上一步流程修改', 'info')
  }, [draftRef, undoStack, setDraft, setDirty, setSelectedStepId, setEditTick, scheduleCodeRefresh, onNotify])

  const handleRedo = useCallback(() => {
    const cur = draftRef.current
    if (!cur || redoStack.length === 0) return
    const restored = redoStack[redoStack.length - 1]
    setRedoStack((prev) => prev.slice(0, -1))
    setUndoStack((prev) => [...prev, cur.steps])
    setDraft((prev) => (prev ? { ...prev, steps: restored } : prev))
    setDirty(true)
    setSelectedStepId((id) => (id && findStepInTree(restored, id) ? id : null))
    setEditTick((t) => t + 1)
    scheduleCodeRefresh(restored)
    onNotify('已重做流程修改', 'info')
  }, [draftRef, redoStack, setDraft, setDirty, setSelectedStepId, setEditTick, scheduleCodeRefresh, onNotify])

  return {
    undoStack,
    redoStack,
    canUndo: undoStack.length > 0,
    canRedo: redoStack.length > 0,
    clearHistory,
    pushUndoSnapshot,
    commitSteps,
    handleUndo,
    handleRedo,
  }
}
