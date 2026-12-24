import { readChat, type OnChatUpdate } from './chatStream'
import { getStoredPin, isRelayEndpoint, resolveApiBase } from './connection'
import type { VersionDiff, VersionList, VersionPerformanceReport, VersionRun, VersionSummary } from '../types/workflowVersions'
export * from './connection'

export interface WorkflowPlan {
  name: string
  steps: WorkflowStep[]
  draft: unknown[]
  source: 'local' | 'ai'
  usage?: AIUsageSummary
}

export interface TableDraft {
  name: string
  description: string
  mode: DataPool['mode']
  fields: Array<{
    name: string
    field_key: string
    field_type: 'text' | 'number' | 'boolean' | 'select' | 'multi_select' | 'json'
  }>
}

export interface WorkspaceDraft {
  table_draft: TableDraft | null
  workflow: Pick<Workflow, 'name' | 'description' | 'steps'> | null
}

export interface ArchitectResult {
  reply: string
  table_draft?: TableDraft | null
  source?: 'local' | 'ai'
  commands?: EditorCommand[]
  run_name?: string
  workflow: {
    name: string
    description: string
    apply_mode?: 'create_new' | 'replace_current' | 'append_current'
    steps: WorkflowStep[]
    script_code: string
    variables?: Record<string, any>
    inputs?: WorkflowInput[]
    outputs?: WorkflowOutput[]
    settings?: Partial<WorkflowSettings>
  } | null
  route?: {
    lane: 'immediate_action' | 'build_asset' | 'evolve_asset' | 'converse_query'
    perception_mode: 'none' | 'structure_first' | 'vision'
    risk_tier: 'read_only' | 'ui_safe' | 'state_mutating'
    suggest_persist: boolean
    source: string
    reason: string
  }
  execution?: {
    success: boolean
    summary: string
    steps_used: number
    tokens_used: number
    cache_hit: boolean
    needs_review: boolean
    structure_only_steps: number
    vision_frames_used: number
    timings: Record<string, number>
    action_trace: Array<{ step: number; tool: string; args: Record<string, unknown>; ok: boolean }>
    data: Record<string, unknown>
  } | null
  persist_suggestion?: {
    name: string
    description: string
    apply_mode?: 'create_new'
    steps: WorkflowStep[]
    script_code: string
    trace_id?: string
    deterministic_steps?: number
    zero_ai?: boolean
    inputs?: Array<{ name: string; label: string; type?: string; required?: boolean; default?: string; description?: string }>
    variables?: Record<string, unknown>
    summary_steps?: string[]
  } | null
  artifacts: {
    created_tables: Array<{ id: string; name: string; mode: string; row_count: number; fields: string[] }>
    updated_tables: Array<{
      id: string
      name: string
      added?: number
      updated_row?: string
      added_field?: string
      created_view?: string
      action?: string
      deleted?: number
    }>
    created_workflows: Array<{ id: string; name: string; step_count: number; inputs: string[]; outputs: string[] }>
    created_schedules: Array<Record<string, any>>
    updated_schedules?: Array<Record<string, any>>
    planned_schedules: Array<{
      name: string
      trigger_type: 'cron' | 'interval' | 'once'
      cron_expr?: string | null
      interval_seconds?: number | null
      run_at?: string | null
      enabled: boolean
      workflow_id?: string
      variables?: Record<string, any>
      prevent_overlap?: boolean
      max_retries?: number
      catch_up_missed?: boolean
      timezone?: string
    }>
  }
  tool_trace: Array<{ round: number; tool: string; ok: boolean }>
  usage?: AIUsageSummary
}

export interface WorkflowAbstractResult {
  reply: string
  original_count: number
  cleaned_count: number
  workflow: ArchitectResult['workflow']
  artifacts: ArchitectResult['artifacts']
  usage?: AIUsageSummary
}

export interface StepMetricAggregate {
  step_id: string
  step_name: string
  step_type: string
  executions: number
  success_count: number
  retries: number
  ai_tokens: number
  ai_steps: number
  cache_hits: number
  success_rate: number
  avg_ms: number
  p95_ms: number
}

export interface WorkflowMetricsResult {
  workflow_id: string
  sample_count: number
  overall_success_rate: number
  avg_step_ms: number
  p95_step_ms?: number
  total_ai_tokens?: number
  total_ai_steps: number
  total_cache_hits: number
  steps: StepMetricAggregate[]
}

export interface RunStepMetric {
  step_id: string
  step_name: string
  step_type: string
  status: string
  duration_ms: number
  retry_count: number
  ai_tokens: number
  ai_steps: number
  cache_hit: number | boolean
  error_message?: string
}

export interface RunMetricsResult {
  run_id: string
  steps: RunStepMetric[]
}

export interface ScheduleOccurrence {
  schedule_id: string
  version_id?: string
  version_number?: number | null
  scheduled_for: string
  created_at: string
  status: 'admitted' | 'skipped' | 'missed' | 'failed'
  reason: string
  run_id: string | null
  run_status: string | null
  retry_count?: number
}

export interface AudioInputDeviceInfo {
  index: number
  name: string
  channels: number
}

export interface SkillCacheEntry {
  id: string
  scope_key: string
  goal_key: string
  domain: string
  selector: string
  action_kind: string
  hit_count: number
  fail_count: number
  last_verified_at: string
  updated_at: string
  meta: Record<string, any>
}

export interface WorkflowBottleneck {
  step_id: string
  step_name: string
  step_type: string
  severity: 'high' | 'medium' | 'info'
  reason: string
  suggestion: string
}

export interface WorkflowOptimizeResult {
  workflow_id: string
  health_score: number
  summary: string
  bottlenecks: WorkflowBottleneck[]
  stale_skills: number
  reply?: string
  workflow?: ArchitectResult['workflow'] | null
  artifacts?: ArchitectResult['artifacts']
  usage?: AIUsageSummary
}

export type ProposalKind = 'abstract' | 'optimize'
export interface WorkflowProposal {
  reply: string
  report?: WorkflowOptimizeResult
  proposal: { steps: WorkflowStep[]; diff: VersionDiff; token: string } | null
  usage?: AIUsageSummary
}

import type {
  AIUsageSummary,
  ApprovalItem,
  AudioEngineCatalog,
  AudioEngineId,
  BlueprintCase,
  CDPStatus,
  AiUsageStatus,
  CopilotStatus,
  DashboardStats,
  DataField,
  DataFieldType,
  DataPool,
  DataPoolItem,
  DataView,
  EditorCommand,
  EnvCheckResult,
  ExecutionQueueInfo,
  GlobalConfig,
  MobileInfo,
  ParamPreset,
  PickPointResult,
  PoolReviewDecision,
  RunRecord,
  Schedule,
  TemplateAsset,
  UIANode,
  UpdateCheckResult,
  UpdateDownloadProgress,
  VariableItem,
  ViewFilterRule,
  ViewSortRule,
  WindowInfo,
  Workflow,
  WorkflowDiagnosis,
  WorkflowInput,
  WorkflowOutput,
  WorkflowSettings,
  WorkflowStep,
} from '../types'

export type Connection = { baseUrl:string; pin:string }

async function request(url: string, init?: RequestInit, target?: Connection) {
  const pin = target ? target.pin : getStoredPin()
  const base = target ? target.baseUrl : resolveApiBase()
  const fullUrl = url.startsWith('http') ? url : `${base}${url}`
  const isFormData = typeof FormData !== 'undefined' && init?.body instanceof FormData
  const headers: Record<string, string> = {
    ...(isFormData ? {} : { 'Content-Type': 'application/json' }),
    ...(pin ? { 'X-AutoForge-Pin': pin } : {}),
    ...((init?.headers as Record<string, string>) || {}),
  }
  const res = await fetch(fullUrl, { ...init, headers })
  if (!res.ok) {
    let msg = `请求失败 (${res.status})`
    let pinRequired = false
    const body = await res.text()
    try {
      const data = JSON.parse(body)
      msg = Array.isArray(data.detail)
        ? data.detail.map((item: { msg: string }) => item.msg).join(' · ')
        : data.detail || data.error || msg
      pinRequired = !!data.pin_required
    } catch {
      if (!body.trim().startsWith('<')) msg = body.slice(0, 240) || msg
    }
    const err: any = new Error(msg)
    err.status = res.status
    err.pinRequired = pinRequired
    throw err
  }
  return res
}

export async function req<T>(url: string, init?: RequestInit, target?: Connection, onUpdate?: OnChatUpdate): Promise<T> {
  const res = await request(url, init, target)
  if (!onUpdate) return res.json()
  return readChat<T>(res, onUpdate, init?.signal ?? undefined, (id, cancel) =>
    request(url + '/poll', {
      method: 'POST', body: JSON.stringify({ stream_id: id, cancel }),
      signal: cancel ? AbortSignal.timeout(5000) : init?.signal,
    }, target))
}

export interface RunOptions {
  expected_edit_revision?: string
  companion_hud?: boolean
  variables?: Record<string, any>
  step_ids?: string[]
  debug_mode?: boolean
  pause_on_error?: boolean
  start_from_step_id?: string | null
  stop_after_step_id?: string | null
  then_record?: boolean
  record_options?: Record<string, any>
}

export interface RecorderStartOptions {
  record_delays?: boolean
  min_delay_ms?: number
  delay_mode?: 'wait_step' | 'inline'
  auto_window_activate?: boolean
  use_relative_coords?: boolean
  capture_thumbnails?: boolean
  ignore_studio?: boolean
  show_pill?: boolean
  target_workflow_id?: string | null
  insert_after_step_id?: string | null
}

function versionPath(id: string, versionId?: string) {
  const base = `/api/workflows/${encodeURIComponent(id)}/versions`
  return versionId ? `${base}/${encodeURIComponent(versionId)}` : base
}

// HomeTurn accepts 500 characters per side. Keep late corrections and conclusions too.
function chatExcerpt(value: string) {
  if (value.length <= 500) return value
  const chars = Array.from(value)
  return chars.length <= 500 ? value : chars.slice(0, 297).join('') + '\n…\n' + chars.slice(-200).join('')
}

export const api = {
  // Workflows
  planEditorChange: (prompt: string, editor: { types: string[]; selected: number }, signal: AbortSignal) =>
    req<{ commands: EditorCommand[]; source: 'local' | 'ai' } | { question: string }>('/api/workflows/plan', {
      method: 'POST', body: JSON.stringify({ prompt, editor }), signal,
    }),
  planHome: (prompt: string, draft: unknown[] | undefined, signal: AbortSignal, history: { user: string; assistant: string }[]) =>
    req<WorkflowPlan | { reply: string } | { question: string } | { run_name: string }>('/api/workflows/plan', {
      method: 'POST', body: JSON.stringify({ prompt, draft, home: true, history }), signal,
    }),
  planWorkflow: (prompt: string, draft?: unknown[], signal?: AbortSignal) =>
    req<WorkflowPlan | { question: string }>('/api/workflows/plan', {
      method: 'POST', body: JSON.stringify({ prompt, draft }), signal,
    }),
  architectWorkspace: (
    prompt: string,
    history: { user: string; assistant: string }[],
    signal?: AbortSignal,
    allowMutations = true,
    ctx?: {
      home?: boolean
      draftMode?: boolean
      modelRole?: 'default' | 'fast'
      editor?: { types: string[]; selected: number }
      existingWorkflowId?: string
      existingWorkflowName?: string
      existingScriptCode?: string
      selectedStepHint?: string
    },
    target?: Connection,
    onUpdate?: OnChatUpdate,
  ) =>
    req<ArchitectResult>('/api/workflows/architect', {
      method: 'POST',
      body: JSON.stringify({
        prompt,
        stream: !!onUpdate,
        relay_stream: !!onUpdate && isRelayEndpoint(target?.baseUrl ?? resolveApiBase()),
        history: history.slice(-6).map(({ user, assistant }) => ({ user: chatExcerpt(user), assistant: chatExcerpt(assistant) })),
        allow_mutations: allowMutations,
        home: !!ctx?.home,
        draft_mode: ctx?.draftMode,
        model_role: ctx?.modelRole,
        editor: ctx?.editor ?? null,
        existing_workflow_id: ctx?.existingWorkflowId || '',
        existing_workflow_name: ctx?.existingWorkflowName || '',
        existing_script_code: ctx?.existingScriptCode || '',
        selected_step_hint: ctx?.selectedStepHint || '',
      }),
      signal,
    }, target, onUpdate),
  saveWorkspaceDraft: (draft: WorkspaceDraft) =>
    req<{ table: Pick<DataPool, 'id' | 'name'> | null; workflow: Pick<Workflow, 'id' | 'name'> | null }>(
      '/api/workflows/save-draft', { method: 'POST', body: JSON.stringify(draft), signal: AbortSignal.timeout(15000) }),
  listWorkflows: () => req<Workflow[]>('/api/workflows'),
  workflowSummaries: (signal: AbortSignal) =>
    req<Array<Pick<Workflow, 'id' | 'name' | 'description'> & { step_count: number }>>('/api/workflows/summaries', { signal }),
  assistantModels: (signal: AbortSignal) =>
    req<{ default: string; fast: string }>('/api/workflows/assistant-models', { signal }),
  previewWorkflow: (id: string, signal: AbortSignal) =>
    req<{ name: string; edit_revision: string; summary: string }>(`/api/workflows/${encodeURIComponent(id)}/preview`, { signal }),
  getWorkflow: (id: string, signal?: AbortSignal) => req<Workflow>(`/api/workflows/${id}`, { signal }),
  createWorkflow: (data: Partial<Workflow>, target?: Connection) =>
    req<Workflow>('/api/workflows', { method: 'POST', body: JSON.stringify(data) }, target),
  updateWorkflow: (id: string, data: Partial<Workflow> & { expected_edit_revision?: string }) =>
    req<Workflow>(`/api/workflows/${id}`, { method: 'PUT', body: JSON.stringify(data) }),
  deleteWorkflow: (id: string) => req<{ ok: boolean }>(`/api/workflows/${id}`, { method: 'DELETE' }),
  duplicateWorkflow: (id: string) => req<Workflow>(`/api/workflows/${id}/duplicate`, { method: 'POST' }),
  exportSystemBackup: async (): Promise<Blob> => {
    const res = await request('/api/tools/backup', { headers: { 'X-Runfold-Local': 'studio' } })
    return res.blob()
  },
  restoreSystemBackup: (file: File) => {
    const form = new FormData()
    form.append('file', file)
    return req<{ ok: boolean; restored_at: string; workflow_count: number; safety_backup: string }>('/api/tools/restore', {
      method: 'POST', body: form, headers: { 'X-Runfold-Local': 'studio' },
    })
  },
  exportRunBundle: async (id: string): Promise<Blob> => {
    const res = await request(`/api/runs/${encodeURIComponent(id)}/export`)
    return res.blob()
  },
  exportDiagnostics: async (): Promise<Blob> => {
    const res = await request('/api/tools/diagnostics/export', { headers: { 'X-Runfold-Local': 'studio' } })
    return res.blob()
  },
  exportWorkflowBundle: (id: string) =>
    req<{ schema: string; schema_version: number; exported_at: string; app_version: string; workflow: Partial<Workflow> }>(
      `/api/workflows/${id}/export`,
    ),
  importWorkflowBundle: (bundle: unknown) =>
    req<Workflow>('/api/workflows/import', { method: 'POST', body: JSON.stringify(bundle) }),
  listWorkflowVersions: (id: string, signal?: AbortSignal) =>
    req<VersionList>(versionPath(id), { signal }),
  publishWorkflowVersion: (id: string, expected_revision: string, note: string) =>
    req<VersionSummary>(versionPath(id), {
      method: 'POST', body: JSON.stringify({ expected_revision, note }),
    }),
  diffWorkflowVersion: (id: string, versionId: string, signal?: AbortSignal) =>
    req<VersionDiff>(`${versionPath(id, versionId)}/diff`, { signal }),
  versionPerformance: (id: string, versionId: string, baselineId: string, signal: AbortSignal) => {
    const query = baselineId ? '?baseline_id=' + encodeURIComponent(baselineId) : ''
    return req<VersionPerformanceReport>(`${versionPath(id, versionId)}/performance${query}`, { signal })
  },
  restoreWorkflowVersion: (id: string, versionId: string, expected_revision: string) =>
    req<Workflow>(`${versionPath(id, versionId)}/restore`, {
      method: 'POST', body: JSON.stringify({ expected_revision }),
    }),
  runWorkflowVersion: (id: string, versionId: string, variables?: Record<string, unknown>) =>
    req<VersionRun>(`${versionPath(id, versionId)}/run`, {
      method: 'POST', body: JSON.stringify({ variables }),
    }),
  proposeWorkflow: (id: string, kind: ProposalKind, expected_revision: string, signal: AbortSignal) =>
    req<WorkflowProposal>(`/api/workflows/${encodeURIComponent(id)}/proposals`, {
      method: 'POST', body: JSON.stringify({ kind, expected_revision }), signal,
    }),
  applyWorkflowProposal: (id: string, expected_revision: string, token: string) =>
    req<Workflow>(`/api/workflows/${encodeURIComponent(id)}/proposals/apply`, {
      method: 'POST', body: JSON.stringify({ expected_revision, token }),
    }),
  // 子流程传参预设（跨主流程复用同一份传参）
  listParamPresets: (targetWorkflowId = '') =>
    req<ParamPreset[]>(`/api/param-presets?target_workflow_id=${encodeURIComponent(targetWorkflowId)}`),
  createParamPreset: (data: Partial<ParamPreset>) =>
    req<ParamPreset>('/api/param-presets', { method: 'POST', body: JSON.stringify(data) }),
  updateParamPreset: (id: string, data: Partial<ParamPreset>) =>
    req<ParamPreset>(`/api/param-presets/${id}`, { method: 'PUT', body: JSON.stringify(data) }),
  deleteParamPreset: (id: string) => req<{ ok: boolean }>(`/api/param-presets/${id}`, { method: 'DELETE' }),
  listRecentTraces: (limit = 8) =>
    req<Array<{
      id: string; goal: string; scope: string; url: string; window_title: string;
      success: boolean; summary: string; steps_used: number; deterministic_steps: number;
      zero_ai: boolean; inputs: Array<{ name: string; label: string; default?: string }>;
      variables: Record<string, unknown>; summary_steps: string[]; created_at: string;
    }>>(`/api/workflows/traces/recent?limit=${limit}`),
  createWorkflowFromTrace: (data: {
    trace_id?: string
    name: string
    description?: string
    script_code?: string
    steps?: WorkflowStep[]
    inputs?: Array<{ name: string; label?: string; default?: unknown; description?: string }>
    variables?: Record<string, unknown>
    schedule_preset?: 'none' | 'daily_9' | 'weekday_9' | 'hourly' | 'custom_cron'
    cron_expr?: string
    auto_publish?: boolean
  }) =>
    req<{
      workflow: Workflow
      version?: { id: string; version_number: number } | null
      schedule?: Schedule | null
      zero_ai: boolean
      deterministic_steps: number
    }>('/api/workflows/from-trace', {
      method: 'POST',
      body: JSON.stringify(data),
    }),
  runDesktopOnce: (goal: string, modelRole: 'default' | 'fast', companion: boolean) =>
    req<{ run_id: string }>('/api/workflows/desktop-once', {
      method: 'POST', headers: { 'X-Runfold-Local': 'studio' },
      body: JSON.stringify({ goal, model_role: modelRole, companion_hud: companion }),
    }),
  runWorkflow: (id: string, opts: RunOptions = {}, signal?: AbortSignal, target?: Connection) =>
    req<{ run_id: string }>(`/api/workflows/${id}/run`, {
      method: 'POST', signal,
      body: JSON.stringify(opts),
    }, target),
  toPython: (id: string) => req<{ code: string }>(`/api/workflows/${id}/to-python`, { method: 'POST' }),
  renderCode: (steps: WorkflowStep[]) =>
    req<{ code: string }>('/api/workflows/render-code', {
      method: 'POST',
      body: JSON.stringify({ steps }),
    }),
  syncCode: (code: string, existing_steps: WorkflowStep[] = []) =>
    req<{ ok: boolean; steps: WorkflowStep[]; error?: string | null; line?: number | null }>('/api/workflows/sync-code', {
      method: 'POST',
      body: JSON.stringify({ code, existing_steps }),
    }),
  testSingleStep: (step: WorkflowStep, variables: Record<string, any>, settings: WorkflowSettings) =>
    req<{ ok: boolean; duration_ms: number; result?: any; error?: string; logs: any[] }>('/api/workflows/test-step', {
      method: 'POST',
      body: JSON.stringify({ step, variables, settings }),
    }),
  diagnoseDraft: (wf: Partial<Workflow>, workflowId = '') =>
    req<WorkflowDiagnosis>(`/api/workflows/diagnose?workflow_id=${encodeURIComponent(workflowId)}`, {
      method: 'POST',
      body: JSON.stringify({
        name: wf.name || 'draft',
        description: wf.description || '',
        category: wf.category || '自定义',
        tags: wf.tags || [],
        mode: wf.mode || 'steps',
        steps: wf.steps || [],
        script_code: wf.script_code || '',
        variables: wf.variables || {},
        settings: wf.settings,
      }),
    }),

  // Runs, Queue & Live Debugger Controls
  listRuns: (limit = 60, workflowId?: string) =>
    req<RunRecord[]>(`/api/runs?limit=${limit}${workflowId ? `&workflow_id=${workflowId}` : ''}`),
  runPage: (filters: Record<string, string>, signal: AbortSignal) =>
    req<Pick<RunRecord, 'id' | 'workflow_id' | 'workflow_name' | 'status' | 'started_at' | 'duration_ms' |
      'trigger_type' | 'error_message' | 'version_id' | 'version_number' | 'run_ai_tokens'>[]>(
      '/api/runs?' + new URLSearchParams({ ...filters, summary: 'true' }), { signal }),
  getRun: (id: string, signal?: AbortSignal) => req<RunRecord>(`/api/runs/${id}`, { signal }),
  runStatus: (id: string, signal: AbortSignal) =>
    req<Pick<RunRecord, 'id' | 'status' | 'error_message'> & {
      current_step_name?: string; paused?: boolean; paused_reason?: string; step_index?: number; step_total?: number
      approval_id?: string; current_step_id?: string; desktop_control?: boolean
    }>(`/api/runs/${encodeURIComponent(id)}/status`, { signal }),
  deleteRun: (id: string) => req<{ ok: boolean }>(`/api/runs/${id}`, { method: 'DELETE' }),
  stopRun: (id: string, signal?: AbortSignal) => req<{ ok: boolean }>(`/api/runs/${id}/stop`, { method: 'POST', signal }),
  pauseRun: (id: string) => req<{ ok: boolean }>(`/api/runs/${id}/pause`, { method: 'POST' }),
  resumeRun: (id: string) => req<{ ok: boolean }>(`/api/runs/${id}/resume`, { method: 'POST' }),
  stepOverRun: (id: string) => req<{ ok: boolean }>(`/api/runs/${id}/step-over`, { method: 'POST' }),
  retryStepRun: (id: string) => req<{ ok: boolean }>(`/api/runs/${id}/retry-step`, { method: 'POST' }),
  rerun: (id: string) => req<{ ok: boolean; run_id?: string }>(`/api/runs/${id}/rerun`, { method: 'POST' }),
  skipStepRun: (id: string) => req<{ ok: boolean }>(`/api/runs/${id}/skip-step`, { method: 'POST' }),
  takeoverRecordRun: (id: string) => req<{ ok: boolean }>(`/api/runs/${id}/takeover-record`, { method: 'POST' }),
  restoreStudioForRun: (id: string) => req<{ ok: boolean }>(`/api/runs/${id}/restore-studio`, { method: 'POST' }),
  getQueue: () => req<ExecutionQueueInfo>('/api/runs/queue'),
  cancelQueuedRun: (id: string) => req<{ ok: boolean }>(`/api/runs/${id}/cancel-queue`, { method: 'POST' }),
  boostQueuedRun: (id: string) => req<{ ok: boolean }>(`/api/runs/${id}/boost-priority`, { method: 'POST' }),
  stopAllRuns: (signal?: AbortSignal) => req<{ stopped: number }>('/api/runs/stop-all', { method: 'POST', signal }),
  getStats: () => req<DashboardStats>('/api/runs/stats'),

  // Human-in-the-Loop Approvals
  getApproval: (id: string, signal: AbortSignal) =>
    req<ApprovalItem>(`/api/approvals/${encodeURIComponent(id)}`, { signal }),
  listApprovals: (status?: string) => req<ApprovalItem[]>(`/api/approvals${status ? `?status=${status}` : ''}`),
  resolveApproval: (
    id: string,
    payload: {
      approved?: boolean
      text?: string
      choice?: string
      click_norm_x?: number
      click_norm_y?: number
      extra_vars?: Record<string, any>
    },
    signal?:AbortSignal
  ) => req<ApprovalItem>(`/api/approvals/${id}/resolve`, { method: 'POST', body: JSON.stringify(payload), signal }),
  refreshApprovalScreenshot: (id: string, signal?: AbortSignal) =>
    req<ApprovalItem>(`/api/approvals/${id}/refresh-screenshot`, { method: 'POST', signal }),
  deleteApproval: (id: string) => req<{ ok: boolean }>(`/api/approvals/${id}`, { method: 'DELETE' }),
  createDemoApproval: () => req<ApprovalItem>('/api/approvals/test-demo', { method: 'POST' }),

  // Consumable & Cycle Data Pools / Multidimensional Tables
  previewImport: (text: string, csv_file: boolean) =>
    req<unknown[]>('/api/pools/preview', {method: 'POST', body: JSON.stringify({text,csv_file})}),
  listPools: (signal?: AbortSignal) => req<DataPool[]>('/api/pools', { signal }),
  aiGenerateTables: (prompt: string, signal?: AbortSignal, onUpdate?: OnChatUpdate) =>
    req<{ reply: string; primary_id: string; artifacts: ArchitectResult['artifacts']; usage?: AIUsageSummary }>('/api/pools/ai-generate', {
      method: 'POST',
      body: JSON.stringify({ prompt, stream: !!onUpdate }), signal,
    }, undefined, onUpdate),
  getPool: (id: string) => req<DataPool>(`/api/pools/${encodeURIComponent(id)}`),
  poolPage: (id: string, page: number, query: string, status: string, signal: AbortSignal, viewId = '', sort?: ViewSortRule) =>
    req<DataPool & { page: number; pages: number; matches: number }>(
      `/api/pools/${encodeURIComponent(id)}?` + new URLSearchParams({
        page: String(page), query, status, ...(viewId ? { view_id: viewId } : {}),
        ...(sort ? { sort_field: sort.field, direction: sort.direction } : {}),
      }), { signal }),
  editPoolItem: (id: string, itemId: string, previous: string, value: unknown) =>
    req<{ ok: boolean }>(`/api/pools/${encodeURIComponent(id)}/items/${encodeURIComponent(itemId)}`, {
      method: 'PUT', body: JSON.stringify({ previous, value }),
    }),
  deletePoolItems: (id: string, item_ids: string[]) =>
    req<{ deleted: number }>(`/api/pools/${encodeURIComponent(id)}/delete-items`, {
      method: 'POST', body: JSON.stringify({ item_ids }),
    }),
  createPool: (data: { name: string; description?: string; mode?: string; initial_items?: any[]; fields?: Array<{ name: string; field_key?: string; field_type?: DataFieldType; config?: Record<string, any> }> }) =>
    req<DataPool>('/api/pools', { method: 'POST', body: JSON.stringify(data) }),
  updatePool: (id: string, data: { name?: string; description?: string; mode?: string; primary_field_id?: string; default_view_id?: string }) =>
    req<DataPool>(`/api/pools/${encodeURIComponent(id)}?summary=true`, { method: 'PUT', body: JSON.stringify(data) }),
  deletePool: (id: string) => req<{ ok: boolean }>(`/api/pools/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  pushPoolItems: (id: string, payload: { items?: any[]; bulk_text?: string; parse_json_lines?: boolean },
                  options?:{summary?:boolean;signal?:AbortSignal}) =>
    req<{ added: number; pool: DataPool }>(`/api/pools/${encodeURIComponent(id)}/push`+(options?.summary?'?summary=true':''), {
      method: 'POST', signal:options?.signal,
      body: JSON.stringify(payload),
    }),
  popPoolItem: (id: string) => req<{ empty: boolean; item: any }>(`/api/pools/${encodeURIComponent(id)}/pop`, { method: 'POST' }),
  resetPool: (id: string, options?:{summary?:boolean;signal?:AbortSignal}) =>
    req<DataPool>(`/api/pools/${encodeURIComponent(id)}/reset`+(options?.summary?'?summary=true':''), {method:'POST',signal:options?.signal}),
  clearPoolConsumed: (id: string) => req<DataPool>(`/api/pools/${encodeURIComponent(id)}/clear-consumed?summary=true`, { method: 'POST' }),
  deletePoolItem: (itemId: string) => req<{ ok: boolean }>(`/api/pools/items/${itemId}`, { method: 'DELETE' }),
  createTableTemplate: (templateKey: 'account_proxy' | 'task_pipeline') =>
    req<{ created: string[]; primary_id: string }>(`/api/pools/templates/${encodeURIComponent(templateKey)}`, { method: 'POST' }),
  createPoolField: (poolId: string, data: { name: string; field_key?: string; field_type: DataFieldType; config?: Record<string, any>; create_reverse?: boolean }) =>
    req<DataField>(`/api/pools/${encodeURIComponent(poolId)}/fields`, { method: 'POST', body: JSON.stringify(data) }),
  updatePoolField: (poolId: string, fieldId: string, data: { name?: string; field_key?: string; field_type?: DataFieldType; config?: Record<string, any>; order_index?: number }) =>
    req<DataField>(`/api/pools/${encodeURIComponent(poolId)}/fields/${encodeURIComponent(fieldId)}`, { method: 'PUT', body: JSON.stringify(data) }),
  deletePoolField: (poolId: string, fieldId: string) =>
    req<{ ok: boolean }>(`/api/pools/${encodeURIComponent(poolId)}/fields/${encodeURIComponent(fieldId)}`, { method: 'DELETE' }),
  createPoolView: (poolId: string, data: { name: string; view_type?: 'grid' | 'kanban'; filters?: ViewFilterRule[]; sorts?: ViewSortRule[]; hidden_fields?: string[]; group_by_field_id?: string }) =>
    req<DataView>(`/api/pools/${encodeURIComponent(poolId)}/views`, { method: 'POST', body: JSON.stringify(data) }),
  updatePoolView: (poolId: string, viewId: string, data: { name?: string; view_type?: 'grid' | 'kanban'; filters?: ViewFilterRule[]; sorts?: ViewSortRule[]; hidden_fields?: string[]; group_by_field_id?: string }) =>
    req<DataView>(`/api/pools/${encodeURIComponent(poolId)}/views/${encodeURIComponent(viewId)}`, { method: 'PUT', body: JSON.stringify(data) }),
  deletePoolView: (poolId: string, viewId: string) =>
    req<{ ok: boolean }>(`/api/pools/${encodeURIComponent(poolId)}/views/${encodeURIComponent(viewId)}`, { method: 'DELETE' }),
  createPoolRow: (poolId: string, cells: Record<string, any>, status: 'available' | 'consumed' = 'available') =>
    req<DataPoolItem>(`/api/pools/${encodeURIComponent(poolId)}/rows`, { method: 'POST', body: JSON.stringify({ cells, status }) }),
  patchPoolRow: (poolId: string, itemId: string, data: { cells?: Record<string, any>; status?: 'available' | 'consumed'; last_error?: string }) =>
    req<DataPoolItem>(`/api/pools/${encodeURIComponent(poolId)}/rows/${encodeURIComponent(itemId)}`, { method: 'PATCH', body: JSON.stringify(data) }),
  resolvePoolRow: (poolId: string, itemId: string, review_id: string, decision: PoolReviewDecision, signal?: AbortSignal) =>
    req<{ ok: boolean }>(`/api/pools/${encodeURIComponent(poolId)}/rows/${encodeURIComponent(itemId)}/resolve`, {
      method: 'POST', body: JSON.stringify({ review_id, decision }), signal,
    }),
  getLinkOptions: (poolId: string, query = '') =>
    req<Array<{ id: string; seq: number; label: string; status: string }>>(
      `/api/pools/${encodeURIComponent(poolId)}/link-options?` + new URLSearchParams({ query })
    ),

  // Schedules
  listSchedules: () => req<Schedule[]>('/api/schedules'),
  listScheduleOccurrences: (id: string, signal: AbortSignal) =>
    req<ScheduleOccurrence[]>(`/api/schedules/${encodeURIComponent(id)}/occurrences?limit=20`, { signal }),
  createSchedule: (data: Partial<Schedule>) =>
    req<Schedule>('/api/schedules', { method: 'POST', body: JSON.stringify(data) }),
  updateSchedule: (id: string, data: Partial<Schedule>) =>
    req<Schedule>(`/api/schedules/${id}`, { method: 'PUT', body: JSON.stringify(data) }),
  deleteSchedule: (id: string) => req<{ ok: boolean }>(`/api/schedules/${id}`, { method: 'DELETE' }),
  cronPreview: (cron_expr: string, count = 5, timezone = '') =>
    req<{ valid: boolean; next_times: string[]; error?: string }>('/api/schedules/cron-preview', {
      method: 'POST',
      body: JSON.stringify({ cron_expr, count, timezone }),
    }),

  // Native Tools, Recorder, Floating Toolbox & Mobile Info
  pickPoint: (opts?: { window_title?: string; hwnd?: number; process_pattern?: string; auto_hide_studio?: boolean }) =>
    req<PickPointResult>('/api/tools/pick-point', {
      method: 'POST',
      body: JSON.stringify(opts || {}),
    }),
  pickDesktopControl: (opts?: { window_title?: string; hwnd?: number; process_pattern?: string; auto_hide_studio?: boolean }) =>
    req<PickPointResult>('/api/tools/pick-control', {
      method: 'POST',
      body: JSON.stringify(opts || {}),
    }),
  cropRegion: (
    save_as_template = true,
    name = '',
    opts?: { window_title?: string; hwnd?: number; auto_hide_studio?: boolean }
  ) =>
    req<any>('/api/tools/crop-region', {
      method: 'POST',
      body: JSON.stringify({ save_as_template, name, ...(opts || {}) }),
    }),
  recorderStatus: () => req<any>('/api/tools/recorder/status?compact=true'),
  recorderUndo: () => req<any>('/api/tools/recorder/undo', { method: 'POST' }),
  recorderStart: (opts: RecorderStartOptions = {}) =>
    req<any>('/api/tools/recorder/start', { method: 'POST', body: JSON.stringify(opts) }),
  recorderPause: () => req<any>('/api/tools/recorder/pause', { method: 'POST' }),
  recorderResume: () => req<any>('/api/tools/recorder/resume', { method: 'POST' }),
  recorderScope: (branch: 'main' | 'then' | 'else' | 'pop', step_id = '', label = '') =>
    req<any>('/api/tools/recorder/scope', {
      method: 'POST',
      body: JSON.stringify({ branch, step_id, label }),
    }),
  recorderStop: (discard = false) =>
    req<{ recording: boolean; steps: WorkflowStep[]; step_count: number; workflow?: Workflow }>(
      `/api/tools/recorder/stop?discard=${discard}`,
      { method: 'POST' }
    ),
  health: () => req<{ status: string; version: string; desktop_interactive?: boolean; visible_windows?: number; is_admin?: boolean }>('/api/health'),
  toolboxOpen: (workflow_id = '') =>
    req<{ open: boolean }>('/api/tools/toolbox/open', { method: 'POST', body: JSON.stringify({ workflow_id }) }),
  toolboxClose: () => req<{ open: boolean }>('/api/tools/toolbox/close', { method: 'POST' }),
  mobileInfo: (signal?:AbortSignal) => req<MobileInfo>('/api/tools/mobile-info',{cache:'no-store', signal}),
  tunnelCheck: () => req<{mobile_info:MobileInfo}>('/api/tools/tunnel/check',{method:'POST'}),
  tunnelStart: () => req<{ running: boolean; public_url: string; mobile_info: MobileInfo }>('/api/tools/tunnel/start', { method: 'POST' }),
  tunnelStop: () => req<{ running: boolean; public_url: string; mobile_info: MobileInfo }>('/api/tools/tunnel/stop', { method: 'POST' }),
  relayStatus: (signal?: AbortSignal) =>
    req<NonNullable<MobileInfo['relay']>>('/api/tools/relay/status', { cache: 'no-store', signal }),
  relayConnect: (relay_url?: string, secret?: string) =>
    req<NonNullable<MobileInfo['relay']> & { mobile_info: MobileInfo }>('/api/tools/relay/connect', {
      method: 'POST', body: JSON.stringify({ relay_url, secret }),
    }),
  relayDisconnect: () => req<any>('/api/tools/relay/disconnect', { method: 'POST' }),

  listWindows: () => req<WindowInfo[]>('/api/tools/windows'),
  inspectUIATree: (hwnd: number, maxDepth = 4) => req<UIANode>(`/api/tools/uia/tree/${hwnd}?max_depth=${maxDepth}`),
  screenPreview: (windowTitle = '') =>
    req<{ data_url: string; orig_width: number; orig_height: number; offset_x: number; offset_y: number; scale: number }>(
      `/api/tools/screen-preview?window_title=${encodeURIComponent(windowTitle)}`
    ),
  testImageMatch: (payload: { template: string; confidence: number; window_title?: string; grayscale?: boolean; multi_scale?: boolean }) =>
    req<{ found: boolean; matches: any[] }>('/api/tools/vision/match-test', { method: 'POST', body: JSON.stringify(payload) }),
  ocrScan: (payload: { window_title?: string; min_confidence?: number }) =>
    req<{ count: number; items: any[] }>('/api/tools/vision/ocr-scan', { method: 'POST', body: JSON.stringify(payload) }),
  cdpStatus: (cdp_url = 'http://127.0.0.1:9222') =>
    req<CDPStatus>(`/api/tools/browser/cdp-status?cdp_url=${encodeURIComponent(cdp_url)}`),
  launchCDP: (payload: { fullscreen?: boolean; channel?: string; port?: number; use_dedicated_profile?: boolean; start_url?: string }) =>
    req<CDPStatus>('/api/tools/browser/launch-cdp', { method: 'POST', body: JSON.stringify(payload) }),
  pickWebElement: (cdp_url = 'http://127.0.0.1:9222', tab_index?: number) =>
    req<any>('/api/tools/browser/pick-element', { method: 'POST', body: JSON.stringify({ cdp_url, tab_index }) }),
  verifyWebSelector: (payload: {
    cdp_url?: string
    tab_index?: number | null
    selector: string
    parent_selector?: string
    parent_index?: number | null
  }) =>
    req<{
      ok: boolean
      reason?: string
      matched: number
      visible?: boolean
      clickable?: boolean
      in_viewport?: boolean
      occluder?: string
      tag?: string
      text?: string
      scope?: string
    }>('/api/tools/browser/verify-selector', { method: 'POST', body: JSON.stringify(payload) }),
  detectionReport: (cdp_url = 'http://127.0.0.1:9222', tab_index?: number) =>
    req<{
      score: number
      risks: string[]
      signals: Record<string, any>
      mode?: string
      human_level?: string
      stealth_level?: string
    }>('/api/tools/browser/detection-report', { method: 'POST', body: JSON.stringify({ cdp_url, tab_index }) }),
  pickSimilarWebElements: (cdp_url = 'http://127.0.0.1:9222', tab_index?: number) =>
    req<{
      cancelled: boolean
      selector?: string
      count?: number
      sample_texts?: string[]
      url?: string
      title?: string
    }>('/api/tools/browser/pick-similar', { method: 'POST', body: JSON.stringify({ cdp_url, tab_index }) }),
  previewListItems: (payload: Record<string, any>) =>
    req<{
      ok: boolean
      count: number
      pass_count?: number
      filtered_count?: number
      samples?: string[]
      first_xy?: number[] | null
      items?: Array<{
        index: number
        text?: string
        href?: string
        id?: string
        name?: string
        attrs?: Record<string, string>
        pass?: boolean
      }>
      highlighted?: boolean
      filter_desc?: string
      tab?: { index: number; url: string; title: string }
      detail?: string
    }>('/api/tools/list/preview', { method: 'POST', body: JSON.stringify(payload) }),

  listBrowserTabs: (cdp_url = 'http://127.0.0.1:9222') =>
    req<{ ok: boolean; tabs: Array<{ index: number; title: string; url: string; active: boolean }>; count: number; detail?: string }>(
      `/api/tools/browser/tabs?cdp_url=${encodeURIComponent(cdp_url)}`
    ),

  pickListWeb: (payload: {
    cdp_url?: string
    tab_index?: number | null
    tab_match?: string
    mode?: 'items' | 'inner'
    selector?: string
  }) =>
    req<{
      cancelled: boolean
      mode?: string
      selector?: string
      count?: number
      empty_count?: number
      inner_selector?: string
      inner_count?: number
      missing_count?: number
      sample_texts?: string[]
      items?: Array<{ index: number; text: string; href: string; did: string; attrs: Record<string, string> }>
      url?: string
      title?: string
      tab?: { index: number; url: string; title: string }
    }>('/api/tools/list/pick-web', { method: 'POST', body: JSON.stringify(payload) }),

  pickListDesktop: (payload: { window_title?: string; hwnd?: number; process_pattern?: string; auto_hide_studio?: boolean }) =>
    req<{
      cancelled: boolean
      error?: string
      control_type?: string
      class_name?: string
      automation_id?: string
      container?: { control_type?: string; class_name?: string; automation_id?: string }
      item_rect?: Record<string, number>
      count?: number
      samples?: Array<{ text: string; name: string; control_type: string; automation_id: string; rect: Record<string, number> }>
      rects?: Array<Record<string, number>>
      window?: { hwnd: number; title: string }
    }>('/api/tools/list/pick-desktop', { method: 'POST', body: JSON.stringify(payload) }),

  // Vault & Global Config
  listVariables: () => req<VariableItem[]>('/api/vault/variables'),

  // Standard Blueprint Cases Gallery
  listBlueprints: () => req<BlueprintCase[]>('/api/blueprints'),
  installBlueprint: (id: string) =>
    req<{ workflow: Workflow; pool_created: boolean; pool_name: string }>(`/api/blueprints/${encodeURIComponent(id)}/install`, {
      method: 'POST',
    }),
  installAllBlueprints: () =>
    req<{ installed: any[]; skipped: string[]; count: number }>('/api/blueprints/install-all', {
      method: 'POST',
    }),
  upsertVariable: (item: VariableItem) =>
    req<VariableItem>('/api/vault/variables', { method: 'POST', body: JSON.stringify(item) }),
  deleteVariable: (key: string) => req<{ ok: boolean }>(`/api/vault/variables/${encodeURIComponent(key)}`, { method: 'DELETE' }),
  listMemories: () => req<import('../types').AssistantMemory[]>('/api/vault/memories'),
  upsertMemory: (item: { key: string; content: string; kind?: string }) =>
    req<import('../types').AssistantMemory>('/api/vault/memories', { method: 'POST', body: JSON.stringify(item) }),
  deleteMemory: (id: string) => req<{ ok: boolean }>(`/api/vault/memories/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  listTemplates: () => req<TemplateAsset[]>('/api/vault/templates'),
  uploadTemplate: async (file: File, name: string) => {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('name', name)
    const res = await fetch('/api/vault/templates/upload', { method: 'POST', body: fd })
    if (!res.ok) throw new Error('上传失败')
    return res.json() as Promise<TemplateAsset>
  },
  deleteTemplate: (id: string) => req<{ ok: boolean }>(`/api/vault/templates/${id}`, { method: 'DELETE' }),
  getConfig: () => req<GlobalConfig>('/api/vault/config'),
  saveConfig: (cfg: GlobalConfig) => req<GlobalConfig>('/api/vault/config', { method: 'PUT', body: JSON.stringify(cfg) }),
  getAiUsage: () => req<AiUsageStatus>('/api/tools/ai-usage'),
  testAI: () => req<{ ok: boolean; reply?: string; supports_tools?: boolean; error?: string }>('/api/vault/config/test-ai', { method: 'POST' }),
  getWorkflowMetrics: (workflowId: string, limit = 500) =>
    req<WorkflowMetricsResult>(`/api/workflows/${encodeURIComponent(workflowId)}/metrics?limit=${limit}`),
  getRunMetrics: (runId: string, signal?: AbortSignal) =>
    req<RunMetricsResult>(`/api/runs/${encodeURIComponent(runId)}/metrics`, { signal }),
  abstractWorkflow: (payload: {
    workflow_id?: string
    workflow_name?: string
    steps: WorkflowStep[]
    hint?: string
    allow_mutations?: boolean
  }) => req<WorkflowAbstractResult>('/api/workflows/abstract', { method: 'POST', body: JSON.stringify(payload) }),
  transcribeAudio: async (blob: Blob, filename = 'voice.webm', target?: Connection, signal?: AbortSignal) => {
    const fd = new FormData()
    fd.append('file', blob, filename)
    return req<{ text: string }>('/api/workflows/transcribe', { method: 'POST', body: fd, signal }, target)
  },
  checkUpdate: (force = false) => req<UpdateCheckResult>(`/api/updates/check?force=${force ? 'true' : 'false'}`),
  updateProgress: () => req<UpdateDownloadProgress>('/api/updates/progress'),
  startUpdateInstall: (payload: { download_url?: string; filename?: string; sha256?: string; auto_launch?: boolean }) =>
    req<UpdateDownloadProgress>('/api/updates/download-and-install', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  envCheck: () => req<EnvCheckResult>('/api/tools/env-check'),
  getAudioDevices: (target?: Connection) =>
    req<{ platform: string; count: number; devices: AudioInputDeviceInfo[] }>('/api/tools/audio/devices', undefined, target),
  listSkillCache: (limit = 60) => req<{ skills: SkillCacheEntry[] }>(`/api/tools/skills?limit=${limit}`),
  deleteSkillCache: (id: string) => req<{ ok: boolean }>(`/api/tools/skills/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  optimizeWorkflowAI: (workflowId: string, payload: { hint?: string; allow_ai_rewrite?: boolean } = {}) =>
    req<WorkflowOptimizeResult>(`/api/workflows/${encodeURIComponent(workflowId)}/optimize`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  setAutostart: (enabled: boolean) =>
    req<{ enabled: boolean; command?: string }>('/api/tools/autostart', {
      method: 'POST',
      body: JSON.stringify({ enabled }),
    }),
  allowLanFirewall: () => req<{ ok: boolean; detail: string }>('/api/tools/firewall/allow-lan', { method: 'POST' }),
  // Next-Gen Zero-Focus Streaming Copilot & Pluggable Multi-Audio Bus
  copilotStatus: () => req<CopilotStatus>('/api/copilot/status'),
  getAudioEngines: () => req<AudioEngineCatalog>('/api/copilot/audio-engines'),
  updateAudioEngines: (payload: {
    engine?: AudioEngineId
    asr_provider?: 'inherit' | 'browser' | 'openai_compatible' | 'local_sherpa'
    asr_base_url?: string
    asr_model?: string
    tts_provider?: 'browser' | 'system_sapi' | 'openai_tts' | 'muted'
    tts_voice?: string
    speculative_clauses?: boolean
    zero_focus?: boolean
  }) =>
    req<AudioEngineCatalog>('/api/copilot/audio-engines', {
      method: 'PUT',
      headers: { 'X-Runfold-Local': 'studio' },
      body: JSON.stringify(payload),
    }),
  streamCopilotSpeech: (payload: { text: string; is_final: boolean; session_id?: string; reset?: boolean }) =>
    req<{
      committed: string[]
      dispatched: Array<Record<string, any>>
      reply: string
      status: CopilotStatus
    }>('/api/copilot/stream-speech', {
      method: 'POST',
      headers: { 'X-Runfold-Local': 'studio' },
      body: JSON.stringify(payload),
    }),
  resolveSafetyGate: (approved: boolean, ticketId = '') =>
    req<{ ok: boolean; ticket: Record<string, any> }>('/api/copilot/safety-gate/resolve', {
      method: 'POST',
      headers: { 'X-Runfold-Local': 'studio' },
      body: JSON.stringify({ approved, ticket_id: ticketId }),
    }),
  abortCopilot: () =>
    req<{ ok: boolean; stopped_copilot: number; stopped_runner: number }>('/api/copilot/abort', {
      method: 'POST',
      headers: { 'X-Runfold-Local': 'studio' },
    }),
}

export function buildWsUrl(path: string, extraParams?: Record<string, string>, target?: Connection): string {
  const pin = target ? target.pin : getStoredPin()
  const query = new URLSearchParams()
  if (pin) query.set('pin', pin)
  if (extraParams) {
    for (const [k, v] of Object.entries(extraParams)) {
      if (v) query.set(k, v)
    }
  }
  const qs = query.toString() ? '?' + query : ''
  const base = target ? target.baseUrl : resolveApiBase()
  if (base.startsWith('http://') || base.startsWith('https://')) {
    return base.replace(/^http/, 'ws') + `${path}${qs}`
  }
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${proto}//${window.location.host}${base}${path}${qs}`
}

export function voiceSocketUrl(target?: Connection, mode?: string): string {
  return buildWsUrl('/ws/voice', mode ? { mode } : undefined, target)
}

export function createEventSocket(onEvent: (evt: { type: string; data: any; heartbeat?: boolean }) => void, mobile=false, target?: Connection): WebSocket {
  const wsUrl = buildWsUrl('/ws/events', mobile ? { client: 'mobile' } : undefined, target)
  const ws = new WebSocket(wsUrl)
  ws.onmessage = (ev) => {
    try {
      const parsed = JSON.parse(ev.data)
      onEvent(parsed)
    } catch {
      // ignore
    }
  }
  return ws
}
