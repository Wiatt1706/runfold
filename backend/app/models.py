from __future__ import annotations
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field
import uuid


def new_id(prefix: str = "") -> str:
    uid = uuid.uuid4().hex[:12]
    return f"{prefix}_{uid}" if prefix else uid


class ScreenCondition(BaseModel):
    kind: Literal["web_visible", "web_text", "web_url", "window", "screen_text", "screen_image"]
    value: str = Field(max_length=1024)
    window: str = Field(default="", max_length=200)


class WorkflowSettings(BaseModel):
    human_like: bool = True
    mouse_speed: float = 1.0  # 0.3 slow -> 3.0 fast; <=0 means instant
    # 拟人感档位：只作用于真实可采集的行为判定点（悬停/落点/按键节奏/轨迹连续性）
    human_level: Literal["off", "low", "medium", "high"] = "medium"
    # 反检测档位：balanced=普通站点（指纹加固，允许兜底派发）；strict=风控站点（禁用未受信事件、键入优先）
    stealth_level: Literal["off", "balanced", "strict"] = "balanced"
    default_delay_ms: int = 120
    web_action_interval_ms: int = Field(default=0, ge=0)
    web_action_limit: int = Field(default=0, ge=0)
    web_stop_text: str = ""
    interruption_rules: list[ScreenCondition] = Field(default_factory=list, max_length=12)
    assist_timeout_sec: int = Field(default=180, ge=0, le=3600)
    assist_on_error: bool = False
    screenshot_on_error: bool = True
    show_hud: bool = True
    failsafe_corner: bool = False
    timeout_sec: int = 0
    browser_mode: Literal["cdp", "persistent"] = "cdp"
    cdp_url: str = "http://127.0.0.1:9222"
    browser_channel: Literal["chrome", "msedge"] = "chrome"
    headless: bool = False
    # Concurrency & Anti-Collision Queueing
    concurrency_mode: Literal["auto", "exclusive_desktop", "parallel_background"] = "auto"
    priority: int = 5  # 1 (highest) -> 9 (lowest)
    on_conflict: Literal["queue", "skip"] = "queue"
    # Smart Adaptive Pacing (auto-condense redundant human daydreaming while patiently waiting for slow loading!)
    smart_pacing: bool = True
    # General-purpose Step-to-Step Causal Coupling: verify current step's precondition/target readiness
    # before running, and safely re-trigger an idempotent UI predecessor if its effect hasn't materialized yet.
    step_coupling: bool = True
    step_coupling_retries: int = Field(default=2, ge=0, le=5)
    # Hard per-run AI token budget (0 = unlimited). Prevents runaway LLM spend in loops.
    ai_token_budget: int = Field(default=0, ge=0, le=5_000_000)

    def with_parent_web_limits(self, parent: WorkflowSettings) -> WorkflowSettings:
        limits = (parent.web_action_limit, self.web_action_limit)
        budgets = (parent.ai_token_budget, self.ai_token_budget)
        return self.model_copy(update={
            "web_action_interval_ms": max(parent.web_action_interval_ms, self.web_action_interval_ms),
            "web_action_limit": min((n for n in limits if n), default=0),
            "ai_token_budget": min((n for n in budgets if n), default=0),
            "web_stop_text": "\n".join(filter(None, (parent.web_stop_text, self.web_stop_text))),
            "interruption_rules": [*parent.interruption_rules, *self.interruption_rules],
            "assist_on_error": parent.assist_on_error or self.assist_on_error,
            "assist_timeout_sec": min(filter(bool, [parent.assist_timeout_sec, self.assist_timeout_sec]), default=0),
        })


class WorkflowStep(BaseModel):
    id: str = Field(default_factory=lambda: new_id("step"))
    name: str = "未命名步骤"
    type: str
    enabled: bool = True
    breakpoint: bool = False
    thumbnail: Optional[str] = None
    delay_before_ms: int = 0
    delay_after_ms: Optional[int] = None
    retry_count: int = 0
    retry_interval_ms: int = 1000
    on_error: Literal["fail", "continue", "skip_remaining"] = "fail"
    comment: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    children: list["WorkflowStep"] = Field(default_factory=list)
    else_children: list["WorkflowStep"] = Field(default_factory=list)


WorkflowStep.model_rebuild()


class WorkflowInput(BaseModel):
    """子流程输入契约：声明后只接收该参数，与父流程变量彻底解耦。"""

    key: str
    type: Literal["string", "number", "boolean", "json", "any"] = "string"
    required: bool = False
    default: Any = None
    desc: str = ""


class WorkflowOutput(BaseModel):
    """子流程输出契约：只有声明的变量才会回写父流程。"""

    key: str
    desc: str = ""


class WorkflowCreate(BaseModel):
    name: str
    description: str = ""
    category: str = "自定义"
    tags: list[str] = Field(default_factory=list)
    mode: Literal["steps", "script"] = "steps"
    steps: list[WorkflowStep] = Field(default_factory=list)
    script_code: str = ""
    variables: dict[str, Any] = Field(default_factory=dict)
    inputs: list[WorkflowInput] = Field(default_factory=list)
    outputs: list[WorkflowOutput] = Field(default_factory=list)
    settings: WorkflowSettings = Field(default_factory=WorkflowSettings)
    hotkey: Optional[str] = None


class WorkflowUpdate(BaseModel):
    expected_edit_revision: Optional[str] = Field(default=None, min_length=64, max_length=64)
    name: Optional[str] = None
    description: Optional[str] = None
    category: Optional[str] = None
    tags: Optional[list[str]] = None
    mode: Optional[Literal["steps", "script"]] = None
    steps: Optional[list[WorkflowStep]] = None
    script_code: Optional[str] = None
    variables: Optional[dict[str, Any]] = None
    inputs: Optional[list[WorkflowInput]] = None
    outputs: Optional[list[WorkflowOutput]] = None
    settings: Optional[WorkflowSettings] = None
    hotkey: Optional[str] = None


class Workflow(WorkflowCreate):
    edit_revision: str = ""
    id: str
    webhook_token: str
    created_at: str
    updated_at: str
    last_run_at: Optional[str] = None
    last_run_status: Optional[str] = None


class RunRequest(BaseModel):
    expected_edit_revision: Optional[str] = Field(default=None, min_length=64, max_length=64)
    companion_hud: bool = False
    variables: dict[str, Any] = Field(default_factory=dict)
    step_ids: Optional[list[str]] = None
    trigger_type: str = "manual"
    # Advanced debugging & replay-then-record controls
    debug_mode: bool = False
    pause_on_error: bool = False
    start_from_step_id: Optional[str] = None
    stop_after_step_id: Optional[str] = None
    then_record: bool = False
    record_options: dict[str, Any] = Field(default_factory=dict)
    priority: Optional[int] = None
    on_conflict: Optional[Literal["queue", "skip"]] = None


class SingleStepTestRequest(BaseModel):
    step: WorkflowStep
    variables: dict[str, Any] = Field(default_factory=dict)
    settings: WorkflowSettings = Field(default_factory=WorkflowSettings)


class ScheduleCreate(BaseModel):
    workflow_id: str
    version_id: str = Field(default="", max_length=128)
    name: str
    enabled: bool = True
    trigger_type: Literal["cron", "interval", "once", "file_watch", "window_watch"] = "cron"
    cron_expr: Optional[str] = "0 9 * * 1-5"
    interval_seconds: Optional[int] = None
    run_at: Optional[str] = None
    event_config: dict[str, Any] = Field(default_factory=dict)
    variables: dict[str, Any] = Field(default_factory=dict)
    prevent_overlap: bool = True
    max_retries: int = 0
    timezone: str = Field(default="", max_length=64)
    catch_up_missed: bool = False


class ScheduleUpdate(BaseModel):
    # Omission preserves the current binding. Only an explicit empty string unpins it.
    version_id: str = Field(default="", max_length=128)
    name: Optional[str] = None
    enabled: Optional[bool] = None
    trigger_type: Optional[Literal["cron", "interval", "once", "file_watch", "window_watch"]] = None
    cron_expr: Optional[str] = None
    interval_seconds: Optional[int] = None
    run_at: Optional[str] = None
    event_config: Optional[dict[str, Any]] = None
    variables: Optional[dict[str, Any]] = None
    prevent_overlap: Optional[bool] = None
    max_retries: Optional[int] = None
    timezone: Optional[str] = Field(default=None, max_length=64)
    catch_up_missed: Optional[bool] = None


class Schedule(ScheduleCreate):
    id: str
    version_number: Optional[int] = None
    workflow_name: str = ""
    next_run_at: Optional[str] = None
    last_run_at: Optional[str] = None
    created_at: str
    updated_at: str


class VariableItem(BaseModel):
    key: str
    value: Any
    description: str = ""
    is_secret: bool = False


class GlobalConfig(BaseModel):
    emergency_stop_hotkey: str = "f12"
    ai_base_url: str = "https://api.openai.com/v1"
    ai_api_key: str = ""
    ai_model: str = "gpt-4o"
    ai_vision_model: str = "gpt-4o"
    ai_fast_model: str = ""  # Optional low-latency model for fast L2 intent routing & simple checks
    ai_fallback_model: str = ""  # Optional fallback model used when the primary model call fails
    # Global monthly AI guardrails (0 = unlimited). Costs use user-supplied per-million prices.
    ai_monthly_token_budget: int = Field(default=0, ge=0, le=100_000_000)
    ai_monthly_cost_budget: float = Field(default=0.0, ge=0, le=1_000_000)
    ai_input_price_per_m: float = Field(default=0.0, ge=0, le=10_000)
    ai_output_price_per_m: float = Field(default=0.0, ge=0, le=10_000)
    ai_budget_alert_percent: int = Field(default=80, ge=0, le=100)
    ai_realtime_provider: Literal[
        "pragmatic",
        "hybrid_stream",
        "modular_stream",
        "openai_realtime",
        "gemini_live",
        "local_private",
    ] = "pragmatic"
    ai_realtime_model: str = ""  # Optional native WebSocket multimodal model (OpenAI Realtime / Gemini Live)
    ai_realtime_fps: int = 2  # Throttled dirty-frame FPS when Realtime Live vision stream is active
    # Pluggable Multi-Engine Audio Bus (decouples ASR & TTS from main reasoning LLM)
    audio_asr_provider: Literal["inherit", "browser", "openai_compatible", "local_sherpa"] = "inherit"
    audio_asr_base_url: str = ""
    audio_asr_api_key: str = ""
    audio_asr_model: str = "whisper-1"
    audio_tts_provider: Literal["browser", "system_sapi", "openai_tts", "muted"] = "browser"
    audio_tts_base_url: str = ""
    audio_tts_api_key: str = ""
    audio_tts_voice: str = "alloy"
    copilot_speculative: bool = True  # Execute reflex & read/draft clauses mid-sentence
    copilot_zero_focus: bool = True  # Operate background windows/tabs without stealing physical cursor
    default_cdp_url: str = "http://127.0.0.1:9222"
    default_human_like: bool = True
    default_mouse_speed: float = 1.0
    default_show_hud: bool = True
    # Runfold Mobile, Public Tunnel & Push Notifications
    mobile_pin: str = ""
    mobile_pin_auto: bool = False  # Generated for public access, not a user override.
    public_base_url: str = ""  # Optional fixed public domain (FRP / Cloudflare named tunnel / Tailscale)
    auto_start_tunnel: bool = False  # Persist 4G/5G public tunnel across PC reboots & sleep/wake
    cloudflare_tunnel_token: str = ""  # Optional Cloudflare named tunnel token
    notify_webhook_url: str = ""
    notify_webhook_type: Literal["generic", "bark", "feishu", "dingtalk", "wecom", "ntfy"] = "generic"
    notify_on_run_failure: bool = False  # Push manual/webhook workflow failures through the global webhook
    # Multi-task Concurrency & Multi-user Cloud Relay Hub
    max_background_workers: int = 4
    cloud_relay_url: str = ""  # e.g. wss://relay.autoforge.app/ws/device
    cloud_relay_secret: str = ""
    device_id: str = ""
    device_name: str = ""
    connect_code: str = ""  # Persistent 9-digit Sunlogin-style identification code
    device_logo: str = "fold"  # Built-in vector preset or custom short badge glyph
    device_color: str = "#365ce5"  # Custom theme & multiplayer remote cursor hex color


# ---- Human-in-the-Loop Approval Models ----
class ApprovalResolveRequest(BaseModel):
    approved: bool = True
    text: str = ""
    choice: str = ""
    # Normalized 0.0~1.0 click coordinates on screenshot (mapped back to real desktop pixels!)
    click_norm_x: Optional[float] = None
    click_norm_y: Optional[float] = None
    extra_vars: dict[str, Any] = Field(default_factory=dict)


# ---- Consumable Data Pool / Multidimensional Table Models ----
FieldType = Literal[
    "text",
    "number",
    "boolean",
    "select",
    "multi_select",
    "secret_ref",
    "link",
    "lookup",
    "rollup",
    "json",
]

FilterOp = Literal[
    "eq",
    "neq",
    "contains",
    "not_contains",
    "gt",
    "gte",
    "lt",
    "lte",
    "is_empty",
    "is_not_empty",
]


class DataFieldCreate(BaseModel):
    name: str
    field_key: str = ""
    field_type: FieldType = "text"
    config: dict[str, Any] = Field(default_factory=dict)
    create_reverse: bool = True
    is_indexed: bool = False
    is_unique: bool = False


class DataFieldUpdate(BaseModel):
    name: Optional[str] = None
    field_key: Optional[str] = None
    field_type: Optional[FieldType] = None
    config: Optional[dict[str, Any]] = None
    order_index: Optional[int] = None
    is_indexed: Optional[bool] = None
    is_unique: Optional[bool] = None


class ViewFilterRule(BaseModel):
    field: str
    op: FilterOp = "eq"
    value: Any = ""


class ViewSortRule(BaseModel):
    field: str
    direction: Literal["asc", "desc"] = "asc"


class DataViewCreate(BaseModel):
    name: str
    view_type: Literal["grid", "kanban"] = "grid"
    filters: list[ViewFilterRule] = Field(default_factory=list)
    sorts: list[ViewSortRule] = Field(default_factory=list)
    hidden_fields: list[str] = Field(default_factory=list)
    group_by_field_id: str = ""


class DataViewUpdate(BaseModel):
    name: Optional[str] = None
    view_type: Optional[Literal["grid", "kanban"]] = None
    filters: Optional[list[ViewFilterRule]] = None
    sorts: Optional[list[ViewSortRule]] = None
    hidden_fields: Optional[list[str]] = None
    group_by_field_id: Optional[str] = None


class DataPoolCreate(BaseModel):
    name: str
    description: str = ""
    mode: Literal["consume_once", "cycle", "random"] = "consume_once"
    initial_items: list[Any] = Field(default_factory=list)
    fields: list[DataFieldCreate] = Field(default_factory=list)


class DataPoolUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    mode: Optional[Literal["consume_once", "cycle", "random"]] = None
    primary_field_id: Optional[str] = None
    default_view_id: Optional[str] = None


class DataPoolPushRequest(BaseModel):
    items: list[Any] = Field(default_factory=list)
    bulk_text: str = ""  # Optional multiline text or JSON lines!
    parse_json_lines: bool = True


class DataRowCreate(BaseModel):
    cells: dict[str, Any] = Field(default_factory=dict)
    status: Literal["available", "consumed"] = "available"


class DataRowPatch(BaseModel):
    cells: Optional[dict[str, Any]] = None
    status: Optional[Literal["available", "consumed"]] = None
    last_error: Optional[str] = None


# ---- 子流程传参预设（跨主流程复用同一份传参 JSON） ----
class ParamPresetCreate(BaseModel):
    name: str
    description: str = ""
    target_workflow_id: str = ""  # 为哪个子流程准备；留空表示通用预设
    values: dict[str, Any] = Field(default_factory=dict)


class ParamPresetUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    target_workflow_id: Optional[str] = None
    values: Optional[dict[str, Any]] = None


class ParamPreset(ParamPresetCreate):
    id: str = Field(default_factory=lambda: new_id("preset"))
    created_at: str = ""
    updated_at: str = ""
