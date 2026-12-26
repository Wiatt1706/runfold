export interface ScreenCondition {
  kind: 'web_visible' | 'web_text' | 'web_url' | 'window' | 'screen_text' | 'screen_image'
  value: string
  window?: string
  timeout_sec?: number
  on_fail?: 'retry_prev' | 'assist' | 'fail'
}

export interface WorkflowSettings {
  interruption_rules?: ScreenCondition[]
  assist_timeout_sec?: number
  assist_on_error?: boolean
  human_like: boolean
  mouse_speed: number
  human_level?: 'off' | 'low' | 'medium' | 'high'
  stealth_level?: 'off' | 'balanced' | 'strict'
  default_delay_ms: number
  web_action_interval_ms?: number
  web_action_limit?: number
  web_stop_text?: string
  screenshot_on_error: boolean
  show_hud: boolean
  failsafe_corner: boolean
  timeout_sec: number
  browser_mode: 'cdp' | 'persistent'
  cdp_url: string
  browser_channel: 'chrome' | 'msedge'
  headless: boolean
  concurrency_mode?: 'auto' | 'exclusive_desktop' | 'parallel_background'
  priority?: number
  on_conflict?: 'queue' | 'skip'
  smart_pacing?: boolean
  step_coupling?: boolean
  step_coupling_retries?: number
  ai_token_budget?: number
}

export type EditorCommand =
  | ['undo' | 'redo' | 'expandAll' | 'collapseAll' | 'unbreakAll' | 'listWaits' | 'listDisabled' | 'listBreaks']
  | ['select' | 'expand' | 'collapse' | 'enable' | 'disable' | 'break' | 'unbreak' | 'delete' | 'duplicate', number]
  | ['wait' | 'times' | 'retry' | 'insertWait' | 'before' | 'after', number, number]
  | ['text' | 'log' | 'insertLog' | 'rename', number, string]

export interface WorkflowStep {
  id: string
  name: string
  type: string
  enabled: boolean
  breakpoint?: boolean
  thumbnail?: string | null
  delay_before_ms: number
  delay_after_ms?: number | null
  retry_count: number
  retry_interval_ms: number
  on_error: 'fail' | 'continue' | 'skip_remaining'
  comment: string
  params: Record<string, any>
  children: WorkflowStep[]
  else_children: WorkflowStep[]
}

export interface WorkflowInput {
  key: string
  type: 'string' | 'number' | 'boolean' | 'json' | 'any'
  required: boolean
  default?: any
  desc: string
}

export interface WorkflowOutput {
  key: string
  desc: string
}

export interface ParamPreset {
  id: string
  name: string
  description: string
  target_workflow_id: string
  values: Record<string, any>
  created_at?: string
  updated_at?: string
}

export interface Workflow {
  id: string
  name: string
  description: string
  category: string
  tags: string[]
  mode: 'steps' | 'script'
  steps: WorkflowStep[]
  script_code: string
  variables: Record<string, any>
  inputs?: WorkflowInput[]
  outputs?: WorkflowOutput[]
  settings: WorkflowSettings
  edit_revision?: string
  webhook_token: string
  hotkey?: string | null
  created_at: string
  updated_at: string
  last_run_at?: string | null
  last_run_status?: string | null
}

export interface WorkflowVersionRef {
  version_id?: string
  version_number?: number | null
}

export interface Schedule extends WorkflowVersionRef {
  id: string
  workflow_id: string
  workflow_name: string
  name: string
  enabled: boolean
  trigger_type: 'cron' | 'interval' | 'once' | 'file_watch' | 'window_watch'
  cron_expr?: string | null
  interval_seconds?: number | null
  run_at?: string | null
  event_config?: Record<string, any>
  variables: Record<string, any>
  prevent_overlap: boolean
  max_retries: number
  timezone?: string
  catch_up_missed?: boolean
  next_run_at?: string | null
  last_run_at?: string | null
  created_at: string
  updated_at: string
}

export interface RunLogEntry {
  id?: number
  run_id?: string
  timestamp: string
  level: 'info' | 'success' | 'warn' | 'error' | string
  step_id?: string | null
  step_name?: string | null
  message: string
  extra?: Record<string, any>
}

export interface AIUsageModelBreakdown {
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  cache_read_tokens?: number
  cache_creation_tokens?: number
  reasoning_tokens?: number
  calls: number
}

export interface AIUsageSummary {
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  cache_read_tokens: number
  cache_creation_tokens: number
  reasoning_tokens: number
  calls: number
  exact: boolean
  estimated: boolean
  models: string[]
  by_model?: Record<string, AIUsageModelBreakdown>
}

export interface RunRecord extends WorkflowVersionRef {
  id: string
  workflow_id: string
  workflow_name: string
  trigger_type: string
  status: 'running' | 'completed' | 'failed' | 'stopped' | string
  started_at: string
  finished_at?: string | null
  duration_ms: number
  current_step: string
  total_steps: number
  completed_steps: number
  run_ai_tokens?: number | null
  error_message?: string | null
  screenshot_path?: string | null
  variables: Record<string, any>
  result: Record<string, any>
  logs?: RunLogEntry[]
}

export interface StepExecState {
  status: 'pending' | 'running' | 'paused' | 'error_paused' | 'waiting_approval' | 'ok' | 'error' | 'skipped'
  duration_ms?: number
  error?: string
  reason?: string
}

export interface QueuedJobInfo extends WorkflowVersionRef {
  run_id: string
  workflow_id: string
  workflow_name: string
  lane: 'exclusive_desktop' | 'parallel_background'
  priority: number
  trigger_type: string
  wait_sec: number
}

export interface ExecutionQueueInfo {
  desktop_busy: boolean
  desktop_run_id?: string | null
  desktop_workflow_name?: string
  background_running: number
  max_background_workers: number
  queued_count: number
  queued: QueuedJobInfo[]
}

export interface DiagnosticIssue {
  severity: 'error' | 'warning' | 'info'
  code: string
  step_id: string
  step_name: string
  message: string
  suggestion: string
}

export interface WorkflowDiagnosis {
  concurrency_lane: 'exclusive_desktop' | 'parallel_background'
  lane_label: string
  ready: boolean
  score: number
  summary: { errors: number; warnings: number; infos: number }
  issues: DiagnosticIssue[]
}

export interface ActiveRunInfo extends WorkflowVersionRef {
  phone_task?: {id:string;resume:TakeoverPlan['resume'];connected:boolean;local?:boolean} | null
  assistance?: { id: string; message: string; expires_at: number | null; retry: boolean; manual?: boolean } | null
  run_id: string
  workflow_id: string
  workflow_name: string
  lane?: 'exclusive_desktop' | 'parallel_background'
  paused: boolean
  paused_reason?: string
  current_step_id?: string
  current_step_name?: string
  step_index?: number
  step_total?: number
  step_context?: string
  step_hint?: string
  waiting?: boolean
  last_error?: string
  debug_mode?: boolean
  step_states?: Record<string, StepExecState>
  variables?: Record<string, any>
  elapsed_sec: number
}

export interface DashboardStats {
  total_workflows: number
  active_schedules: number
  today_runs: number
  today_success: number
  total_runs: number
  success_rate: number
  templates_count: number
  pending_approvals: number
  pools_count: number
  active_runs: ActiveRunInfo[]
  queue?: ExecutionQueueInfo
}

export interface TakeoverPlan {
  scene: 'slide' | 'pick' | 'code' | 'login' | 'popup' | 'review' | 'desktop'
  resume: 'manual' | 'verify' | 'auto'
  check?: ScreenCondition
}

export interface ApprovalItem {
  id: string
  run_id: string
  workflow_id: string
  workflow_name: string
  step_id: string
  step_name: string
  title: string
  prompt: string
  approval_type: 'remote_takeover' | 'text_input' | 'confirm' | 'choice' | 'click_point'
  options: string[]
  screenshot_filename?: string | null
  image_meta: {
    orig_width?: number; orig_height?: number; offset_x?: number; offset_y?: number
    capture_mode?: string; is_web_viewport?: boolean; allow_takeover?: boolean; local?: boolean
    takeover?: Omit<TakeoverPlan, 'check'>
  }
  status: 'pending' | 'approved' | 'rejected' | 'timeout' | 'cancelled'
  response_text: string
  response_data: Record<string, any>
  timeout_sec: number
  created_at: string
  resolved_at?: string | null
}

export type DataFieldType =
  | 'text'
  | 'number'
  | 'boolean'
  | 'select'
  | 'multi_select'
  | 'secret_ref'
  | 'link'
  | 'lookup'
  | 'rollup'
  | 'json'

export interface SelectOption {
  id: string
  label: string
  color?: string
}

export interface DataField {
  id: string
  pool_id: string
  name: string
  field_key: string
  field_type: DataFieldType
  config: Record<string, any>
  order_index: number
  is_system?: boolean
  is_indexed?: boolean
  is_unique?: boolean
  created_at?: string
  updated_at?: string
}

export interface ViewFilterRule {
  field: string
  op: 'eq' | 'neq' | 'contains' | 'not_contains' | 'gt' | 'gte' | 'lt' | 'lte' | 'is_empty' | 'is_not_empty'
  value?: any
}

export interface ViewSortRule {
  field: string
  direction: 'asc' | 'desc'
}

export interface DataView {
  id: string
  pool_id: string
  name: string
  view_type: 'grid' | 'kanban'
  filters: ViewFilterRule[]
  sorts: ViewSortRule[]
  hidden_fields: string[]
  group_by_field_id?: string
  order_index: number
}

export type PoolReviewDecision = 'complete' | 'release'

export interface DataPoolItem {
  id: string
  seq: number
  value: any
  raw_text: string
  status: 'available' | 'consumed' | 'claimed' | 'review'
  claim_run_id?: string | null
  claim_step_id?: string | null
  review_id?: string | null
  consumed_at?: string | null
  consumed_by_run_id?: string | null
  created_at: string
  updated_at?: string
  last_error?: string
  resolved?: Record<string, any>
  summary_fields?: Array<{ name: string; key: string; type: string; text: string }>
}

export interface DataPool {
  id: string
  name: string
  description: string
  mode: 'consume_once' | 'cycle' | 'random'
  cycle_cursor: number
  primary_field_id?: string
  default_view_id?: string
  total_count: number
  available_count: number
  consumed_count: number
  claimed_count?: number
  review_count?: number
  created_at: string
  updated_at: string
  fields?: DataField[]
  views?: DataView[]
  items?: DataPoolItem[]
}

export interface MobileInfo {
  port: number
  lan_ips: string[]
  primary_ip: string
  mobile_url: string
  lan_url?: string
  base_mobile_url: string
  all_urls: string[]
  access_mode?: 'cloud_relay' | 'tunnel' | 'custom_public' | 'lan'
  public_base_url?: string
  pin_enabled: boolean
  mobile_pin?: string
  device_id?: string
  device_name?: string
  connect_code?: string
  device_logo?: string
  device_color?: string
  device_kind?: 'desktop' | 'mobile'
  tunnel?: {
    enabled: boolean
    ready: boolean
    phase: string
    protocol: string
    retry_in?: number
    rate_limited?: boolean
    running: boolean
    public_url: string
    cloudflared_installed: boolean
    error: string
    uptime_sec: number
  }
  relay?: {
    running: boolean
    connected: boolean
    device_id: string
    device_name: string
    relay_url: string
    official_available?: boolean
    device_token_mismatch?: boolean
    public_device_base: string
    mobile_url: string
    error: string
    uptime_sec: number
    stream_proxy?: boolean
    relay_floor?: boolean
    relay_quota?: {
      tier?: string
      month: string
      used_bytes: number
      limit_bytes: number
      floor: boolean
      floor_kbps: number
    } | null
    relay_license?: {
      tier: string
      active: boolean
      expires_at: number
      days_left: number
      max_devices: number
      bound_devices: number
      code_masked: string
    } | null
  }
  pending_approvals: number
}

export interface WindowInfo {
  hwnd: number
  title: string
  class_name: string
  pid: number
  process: string
  rect: { left: number; top: number; right: number; bottom: number; width: number; height: number }
  minimized: boolean
  foreground: boolean
}

export interface UIANode {
  name: string
  control_type: string
  automation_id: string
  class_name: string
  value: string
  rect: { left: number; top: number; right: number; bottom: number; width: number; height: number }
  cx: number
  cy: number
  is_enabled: boolean
  children?: UIANode[]
}

export interface TemplateAsset {
  id: string
  name: string
  filename: string
  width: number
  height: number
  source_window: string
  tags: string[]
  created_at: string
}

export interface VariableItem {
  key: string
  value: any
  description: string
  is_secret: boolean
  updated_at?: string
}

export interface AssistantMemory {
  id: string
  kind: 'preference' | 'rule' | 'env' | string
  key: string
  content: string
  hits: number
  created_at?: string
  updated_at?: string
}

export type AudioEngineId =
  | 'pragmatic'
  | 'hybrid_stream'
  | 'modular_stream'
  | 'openai_realtime'
  | 'gemini_live'
  | 'local_private'

export interface SafetyGateTicket {
  ticket_id: string
  category: 'none' | 'send' | 'delete' | 'payment' | 'credential' | 'system_danger'
  summary: string
  action: string
  target_label: string
  target_point: [number, number] | null
  window_title: string
  created_at: number
  approved: boolean | null
  resolved_by: string
}

export interface GhostCursorState {
  active: boolean
  x: number
  y: number
  label: string
  window_title: string
  updated_at: number
}

export interface CopilotTask {
  task_id: string
  clause: string
  lane: 'reflex' | 'background_agent'
  status: 'running' | 'waiting_confirm' | 'completed' | 'stopped' | 'failed'
  window_title: string
  window_hwnd: number
  ghost_point: [number, number] | null
  summary: string
  steps_used: number
  started_at: number
  finished_at: number | null
  elapsed_ms: number
}

export interface AudioEngineProfileInfo {
  id: AudioEngineId | string
  name: string
  tagline: string
  supports_interim_clauses: boolean
  supports_full_duplex_ws: boolean
  vendor_lock: boolean
  local_only: boolean
}

export interface AudioEngineCatalog {
  active_engine: AudioEngineId | string
  asr_provider: 'inherit' | 'browser' | 'openai_compatible' | 'local_sherpa'
  asr_model: string
  asr_custom_endpoint: boolean
  tts_provider: 'browser' | 'system_sapi' | 'openai_tts' | 'muted'
  tts_voice: string
  speculative_clauses: boolean
  zero_focus: boolean
  native_vad_available: boolean
  input_devices: number
  engines: AudioEngineProfileInfo[]
}

export interface CopilotStatus {
  pinned_window: string
  ghost_cursor: GhostCursorState
  pending_safety_gates: SafetyGateTicket[]
  active_count: number
  tasks: CopilotTask[]
  recent_facts: string[]
  audio?: AudioEngineCatalog
  double_esc_kill_switch?: boolean
}

export interface GlobalConfig {
  emergency_stop_hotkey: string
  ai_base_url: string
  ai_api_key: string
  ai_model: string
  ai_vision_model: string
  ai_fast_model?: string
  ai_fallback_model?: string
  ai_monthly_token_budget?: number
  ai_monthly_cost_budget?: number
  ai_input_price_per_m?: number
  ai_output_price_per_m?: number
  ai_budget_alert_percent?: number
  ai_realtime_provider?: AudioEngineId
  ai_realtime_model?: string
  ai_realtime_fps?: number
  audio_asr_provider?: 'inherit' | 'browser' | 'openai_compatible' | 'local_sherpa'
  audio_asr_base_url?: string
  audio_asr_api_key?: string
  audio_asr_model?: string
  audio_tts_provider?: 'browser' | 'system_sapi' | 'openai_tts' | 'muted'
  audio_tts_base_url?: string
  audio_tts_api_key?: string
  audio_tts_voice?: string
  copilot_speculative?: boolean
  copilot_zero_focus?: boolean
  default_cdp_url: string
  default_human_like: boolean
  default_mouse_speed: number
  default_show_hud: boolean
  mobile_pin: string
  public_base_url?: string
  auto_start_tunnel?: boolean
  cloudflare_tunnel_token?: string
  notify_webhook_url: string
  notify_webhook_type: 'generic' | 'bark' | 'feishu' | 'dingtalk' | 'wecom' | 'ntfy'
  notify_on_run_failure?: boolean
  max_background_workers?: number
  cloud_relay_url?: string
  cloud_relay_secret?: string
  device_id?: string
  device_name?: string
  connect_code?: string
  device_logo?: string
  device_color?: string
}

export interface AiUsageStatus {
  month: string
  calls: number
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  estimated_cost_usd: number
  token_budget: number
  cost_budget_usd: number
  token_percent: number
  cost_percent: number
  alert_percent: number
  by_model?: Record<string, { calls: number; prompt_tokens: number; completion_tokens: number; total_tokens: number }>
}

export type StreamLodTier = 'paused' | 'micro' | 'thumb' | 'preview' | 'economy' | 'balanced' | 'clear'

export interface RemoteCursorInfo {
  id: string
  binding?: string
  label: string
  color: string
  logo: string
  device_kind?: 'desktop' | 'mobile' | 'web'
  x: number
  y: number
  clicking?: boolean
  self?: boolean
}

export interface DeviceIdentity {
  device_id: string
  device_name: string
  connect_code: string
  device_logo: string
  device_color: string
  device_kind: 'desktop' | 'mobile'
  port?: number
}

export interface RemotePeer {
  id: string
  name: string
  device_kind: 'desktop' | 'mobile'
  connect_code: string
  base_url: string
  binding: string
  has_key: boolean
  has_pin: boolean
  logo: string
  color: string
  group_id: string
  canvas_x: number
  canvas_y: number
  canvas_w: number
  canvas_h: number
  z_index: number
  trust_mode: 'permanent' | 'session' | 'timed'
  permissions: {
    direct?: boolean
    control?: boolean
    keyboard?: boolean
    shortcuts?: boolean
    clipboard?: boolean
  }
  notes: string
  last_seen_at: string
  created_at: string
  updated_at: string
}

export interface PeerHistoryItem {
  id: string
  name: string
  device_kind: 'desktop' | 'mobile'
  connect_code: string
  base_url: string
  logo: string
  color: string
  group_id: string
  connect_count: number
  last_connected_at: string
  created_at: string
}

export interface CanvasGroup {
  id: string
  name: string
  color: string
  x: number
  y: number
  width: number
  height: number
  collapsed: boolean
  z_index: number
  created_at?: string
  updated_at?: string
}

export interface CanvasPrefs {
  x: number
  y: number
  zoom: number
  snap_enabled: boolean
  show_grid: boolean
  show_cursors: boolean
  bandwidth_mode: 'auto' | 'eco' | 'high'
}

export interface CDPStatus {
  connected: boolean
  cdp_url: string
  browser?: string
  error?: string
  tabs: { id: string; title: string; url: string; type: string }[]
}

export interface PickPointResult {
  cancelled: boolean
  x?: number
  y?: number
  rgb?: [number, number, number]
  hex?: string
  window?: WindowInfo
  rel_x?: number
  rel_y?: number
  uia?: Record<string, any>
}

export interface BlueprintCase {
  id: string
  name: string
  category: string
  difficulty: string
  mode: 'steps' | 'script'
  icon: string
  summary: string
  capabilities: string[]
  highlights: string[]
  usage_tips: string[]
  companion_pool?: {
    name: string
    description: string
    mode: string
    items: any[]
  } | null
  extra_pools?: Array<{
    name: string
    description: string
    mode: string
    items: any[]
  }>
  workflow: {
    name: string
    description: string
    category: string
    tags: string[]
    mode: 'steps' | 'script'
    variables: Record<string, any>
    settings: WorkflowSettings
    steps: WorkflowStep[]
    script_code?: string
  }
}

export interface UpdateCheckResult {
  current_version: string
  latest_version: string
  has_update: boolean
  released_at: string
  release_notes: string
  mandatory: boolean
  download_url: string
  filename: string
  sha256: string
  size_bytes: number
  android_url: string
  android_filename: string
  release_page: string
  repo: string
  is_frozen: boolean
  data_dir: string
  checked_at: number
  status: 'ok' | 'no_release' | 'offline'
  error: string
}

export interface UpdateDownloadProgress {
  status: 'idle' | 'downloading' | 'verifying' | 'launching' | 'error'
  percent: number
  downloaded_bytes: number
  total_bytes: number
  filename: string
  installer_path: string
  message: string
  error: string
}

export interface EnvCheckResult {
  version: string
  is_frozen: boolean
  is_admin: boolean
  autostart_enabled: boolean
  lan_url: string
  data_dir: string
  log_file: string
  checks: { key: string; label: string; ok: boolean; detail: string }[]
}
