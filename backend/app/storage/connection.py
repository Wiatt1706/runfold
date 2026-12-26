"""Thread-local SQLite connection pooling, schema migrations, and cipher helpers."""
from __future__ import annotations

from contextlib import closing, contextmanager
import json
from pathlib import Path
import secrets
import sqlite3
import threading
from typing import Any, Callable, Iterator

from app.models import WorkflowCreate, WorkflowSettings, WorkflowStep, new_id
from app.storage.base import NETWORK_SECRETS, VaultCipher, ensure_columns, utc_now_iso
from app.storage.fleet_repo import init_fleet_schema
from app.storage.pool_claims import init_claim_schema
from app.storage.pool_engine import (
    BlobStore,
    STATUS_AVAILABLE,
    apply_pool_pragmas,
    encode_row_values,
    ensure_pool_physical_table,
    field_col_name,
    init_pools_db_schema,
    iso_to_ms,
    migrate_legacy_pools,
    pool_table_name,
)
from app.storage.schedule_schema import init_schedule_schema
from app.storage.workflow_versions import init_workflow_version_schema

_ORIGINAL_SQLITE_CONNECT = sqlite3.connect

__all__ = ["NETWORK_SECRETS", "VaultCipher", "ensure_columns", "utc_now_iso", "StorageBackend"]


class StorageBackend:
    """Thread-safe connection manager supporting pooled WAL connections and test overrides."""

    def __init__(
        self,
        *,
        db_path_getter: Callable[[], Any],
        key_path_getter: Callable[[], Any],
        sqlite_connect_getter: Callable[..., Any],
        base_connect_fn: Callable[[Any], Any],
    ) -> None:
        self._lock = threading.RLock()
        self._db_path_getter = db_path_getter
        self._key_path_getter = key_path_getter
        self._sqlite_connect_getter = sqlite_connect_getter
        self._base_connect_fn = base_connect_fn
        self._pool_local = threading.local()
        self._pooled_conns: list[sqlite3.Connection] = []
        self._pool_db_local = threading.local()
        self._pooled_pool_conns: list[sqlite3.Connection] = []
        self._pools_ready = False
        self._config_cache: tuple[str, int, Any] | None = None
        self._cipher = VaultCipher(key_path_getter)
        self._blob_store = BlobStore(self._blobs_dir)
        self._init_db()

    def _pools_db_path(self) -> Path:
        main_path = Path(self._db_path_getter())
        if main_path.name == "autoforge.db":
            return main_path.parent / "pools.db"
        return main_path.parent / f"{main_path.stem}.pools.db"

    def _blobs_dir(self) -> Path:
        return Path(self._db_path_getter()).parent / "blobs"

    def _raw_pool_connect(self, *, init_file: bool = False) -> sqlite3.Connection:
        pools_path = self._pools_db_path()
        pools_path.parent.mkdir(parents=True, exist_ok=True)
        conn = self._sqlite_connect_getter()(str(pools_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.create_function("casefold", 1, lambda s: str(s).casefold() if s is not None else "")
        apply_pool_pragmas(conn, init_file=init_file)
        return conn

    def _raw_connect(self) -> sqlite3.Connection:
        conn = self._sqlite_connect_getter()(str(self._db_path_getter()), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("PRAGMA foreign_keys=ON;")
        if self._pools_ready:
            conn.execute("ATTACH DATABASE ? AS pools", (str(self._pools_db_path()),))
        return conn

    def _get_pooled_pool_conn(self, db_path_str: str) -> sqlite3.Connection:
        cache: dict[str, sqlite3.Connection] = getattr(self._pool_db_local, "conns", None)
        if cache is None:
            cache = {}
            self._pool_db_local.conns = cache
        conn = cache.get(db_path_str)
        if conn is not None:
            return conn
        conn = self._raw_pool_connect()
        cache[db_path_str] = conn
        with self._lock:
            self._pooled_pool_conns.append(conn)
        return conn

    @contextmanager
    def _pool_tx(self) -> Iterator[sqlite3.Connection]:
        """Yield a dedicated `pools.db` connection isolated from `autoforge.db` write locks."""
        if self._is_connect_customized():
            with self._lock, closing(self._raw_pool_connect()) as conn:
                with conn:
                    yield conn
            return

        db_path_str = str(self._pools_db_path())
        conn = self._get_pooled_pool_conn(db_path_str)
        entered = False
        try:
            with conn:
                entered = True
                yield conn
        except sqlite3.ProgrammingError:
            if entered:
                raise
            cache: dict[str, sqlite3.Connection] = getattr(self._pool_db_local, "conns", {})
            cache.pop(db_path_str, None)
            conn = self._get_pooled_pool_conn(db_path_str)
            with conn:
                yield conn

    def _is_connect_customized(self) -> bool:
        cls_connect = getattr(type(self), "_connect", None)
        inst_has_connect = "_connect" in getattr(self, "__dict__", {})
        sqlite_patched = self._sqlite_connect_getter() is not _ORIGINAL_SQLITE_CONNECT
        return inst_has_connect or cls_connect is not self._base_connect_fn or sqlite_patched

    def _get_pooled_conn(self, db_path_str: str) -> sqlite3.Connection:
        cache: dict[str, sqlite3.Connection] = getattr(self._pool_local, "conns", None)
        if cache is None:
            cache = {}
            self._pool_local.conns = cache
        conn = cache.get(db_path_str)
        if conn is not None:
            return conn
        conn = self._raw_connect()
        cache[db_path_str] = conn
        with self._lock:
            self._pooled_conns.append(conn)
        return conn

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        """Yield a transactional SQLite connection with true WAL concurrent reads per thread."""
        if self._is_connect_customized():
            with self._lock, self._connect() as conn:  # type: ignore[attr-defined]
                yield conn
            return

        db_path_str = str(self._db_path_getter())
        conn = self._get_pooled_conn(db_path_str)
        entered = False
        try:
            with conn:
                entered = True
                yield conn
        except sqlite3.ProgrammingError:
            if entered:
                raise
            # Handle was closed externally (e.g., reset/restore); drop and reconnect once.
            cache: dict[str, sqlite3.Connection] = getattr(self._pool_local, "conns", {})
            cache.pop(db_path_str, None)
            conn = self._get_pooled_conn(db_path_str)
            with conn:
                yield conn

    def close_pooled_connections(self) -> None:
        """Close all cached SQLite connections held by this instance."""
        with self._lock:
            self._config_cache = None
            for c in (*self._pooled_conns, *self._pooled_pool_conns):
                try:
                    c.close()
                except Exception:
                    pass
            self._pooled_conns.clear()
            self._pooled_pool_conns.clear()
            if hasattr(self._pool_local, "conns"):
                self._pool_local.conns.clear()
            if hasattr(self._pool_db_local, "conns"):
                self._pool_db_local.conns.clear()

    def _init_db(self) -> None:
        with self._lock, self._tx() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS workflows (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    category TEXT DEFAULT '自定义',
                    tags_json TEXT DEFAULT '[]',
                    mode TEXT DEFAULT 'steps',
                    steps_json TEXT DEFAULT '[]',
                    script_code TEXT DEFAULT '',
                    variables_json TEXT DEFAULT '{}',
                    settings_json TEXT DEFAULT '{}',
                    webhook_token TEXT NOT NULL,
                    hotkey TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_run_at TEXT,
                    last_run_status TEXT
                );

                CREATE TABLE IF NOT EXISTS schedules (
                    id TEXT PRIMARY KEY,
                    workflow_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    enabled INTEGER DEFAULT 1,
                    trigger_type TEXT NOT NULL,
                    cron_expr TEXT,
                    interval_seconds INTEGER,
                    run_at TEXT,
                    variables_json TEXT DEFAULT '{}',
                    prevent_overlap INTEGER DEFAULT 1,
                    max_retries INTEGER DEFAULT 0,
                    timezone TEXT DEFAULT '',
                    catch_up_missed INTEGER DEFAULT 0,
                    last_run_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (workflow_id) REFERENCES workflows(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY,
                    workflow_id TEXT NOT NULL,
                    workflow_name TEXT NOT NULL,
                    trigger_type TEXT DEFAULT 'manual',
                    status TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    duration_ms INTEGER DEFAULT 0,
                    current_step TEXT DEFAULT '',
                    total_steps INTEGER DEFAULT 0,
                    completed_steps INTEGER DEFAULT 0,
                    error_message TEXT,
                    screenshot_path TEXT,
                    variables_json TEXT DEFAULT '{}',
                    result_json TEXT DEFAULT '{}'
                );

                CREATE TABLE IF NOT EXISTS run_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    level TEXT NOT NULL,
                    step_id TEXT,
                    step_name TEXT,
                    message TEXT NOT NULL,
                    extra_json TEXT DEFAULT '{}',
                    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_run_logs_run_id
                    ON run_logs(run_id, id);

                CREATE TABLE IF NOT EXISTS step_metrics (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    workflow_id TEXT NOT NULL,
                    step_id TEXT NOT NULL,
                    step_name TEXT DEFAULT '',
                    step_type TEXT NOT NULL,
                    status TEXT NOT NULL,
                    duration_ms INTEGER DEFAULT 0,
                    retry_count INTEGER DEFAULT 0,
                    ai_tokens INTEGER DEFAULT 0,
                    ai_steps INTEGER DEFAULT 0,
                    cache_hit INTEGER DEFAULT 0,
                    error_message TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
                );

                -- SQLite implicitly orders equal workflow keys by the integer rowid (step id).
                CREATE INDEX IF NOT EXISTS idx_step_metrics_recent ON step_metrics(workflow_id);
                DROP INDEX IF EXISTS idx_step_metrics_wf;
                CREATE INDEX IF NOT EXISTS idx_step_metrics_run
                    ON step_metrics(run_id);

                CREATE TABLE IF NOT EXISTS ai_skill_cache (
                    id TEXT PRIMARY KEY,
                    scope_key TEXT NOT NULL,
                    goal_key TEXT NOT NULL,
                    domain TEXT DEFAULT '',
                    selector TEXT DEFAULT '',
                    action_kind TEXT DEFAULT 'web_click',
                    meta_json TEXT DEFAULT '{}',
                    hit_count INTEGER DEFAULT 0,
                    fail_count INTEGER DEFAULT 0,
                    last_verified_at TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(scope_key, goal_key)
                );

                CREATE TABLE IF NOT EXISTS variables (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    is_secret INTEGER DEFAULT 0,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS templates (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    width INTEGER DEFAULT 0,
                    height INTEGER DEFAULT 0,
                    source_window TEXT DEFAULT '',
                    tags_json TEXT DEFAULT '[]',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS global_config (
                    key TEXT PRIMARY KEY,
                    value_text TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ai_usage_daily (
                    day TEXT NOT NULL,
                    model TEXT NOT NULL,
                    calls INTEGER NOT NULL DEFAULT 0,
                    prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    completion_tokens INTEGER NOT NULL DEFAULT 0,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(day, model)
                );

                CREATE TABLE IF NOT EXISTS ai_budget_alerts (
                    month TEXT NOT NULL,
                    level TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY(month, level)
                );

                CREATE TABLE IF NOT EXISTS push_subscriptions (
                    endpoint TEXT PRIMARY KEY,
                    p256dh TEXT NOT NULL,
                    auth TEXT NOT NULL,
                    label TEXT NOT NULL DEFAULT '',
                    host_label TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_success_at TEXT,
                    failure_count INTEGER NOT NULL DEFAULT 0,
                    disabled INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS assistant_memories (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL DEFAULT 'preference',
                    key TEXT UNIQUE NOT NULL,
                    content TEXT NOT NULL,
                    hits INTEGER DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS execution_traces (
                    id TEXT PRIMARY KEY,
                    goal TEXT NOT NULL DEFAULT '',
                    scope TEXT NOT NULL DEFAULT 'auto',
                    url TEXT DEFAULT '',
                    window_title TEXT DEFAULT '',
                    success INTEGER NOT NULL DEFAULT 0,
                    summary TEXT DEFAULT '',
                    steps_used INTEGER DEFAULT 0,
                    deterministic_steps INTEGER DEFAULT 0,
                    distilled_python TEXT DEFAULT '',
                    meta_json TEXT DEFAULT '{}',
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_execution_traces_created
                    ON execution_traces(created_at DESC);

                CREATE TABLE IF NOT EXISTS approvals (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    workflow_id TEXT NOT NULL,
                    workflow_name TEXT NOT NULL,
                    step_id TEXT DEFAULT '',
                    step_name TEXT DEFAULT '',
                    title TEXT NOT NULL,
                    prompt TEXT DEFAULT '',
                    approval_type TEXT DEFAULT 'text_input',
                    options_json TEXT DEFAULT '[]',
                    screenshot_filename TEXT,
                    image_meta_json TEXT DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'pending',
                    response_text TEXT DEFAULT '',
                    response_data_json TEXT DEFAULT '{}',
                    timeout_sec INTEGER DEFAULT 300,
                    created_at TEXT NOT NULL,
                    resolved_at TEXT
                );

                CREATE TABLE IF NOT EXISTS param_presets (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    target_workflow_id TEXT DEFAULT '',
                    values_json TEXT DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            ensure_columns(
                conn,
                "workflows",
                {
                    "inputs_json": "TEXT DEFAULT '[]'",
                    "outputs_json": "TEXT DEFAULT '[]'",
                },
            )
            self._seed_defaults_if_empty(conn)

            # Initialize dedicated `pools.db` data plane and migrate any legacy pool tables out of `autoforge.db`.
            with closing(self._raw_pool_connect(init_file=True)) as pconn:
                init_pools_db_schema(pconn)
                migrate_legacy_pools(conn, pconn, self._blob_store)
                self._seed_default_pool_if_empty(pconn)
                pconn.commit()

            self._pools_ready = True
            attached_names = {r[1] for r in conn.execute("PRAGMA database_list").fetchall()}
            if "pools" not in attached_names:
                conn.execute("ATTACH DATABASE ? AS pools", (str(self._pools_db_path()),))

            init_claim_schema(conn)
            # Legacy rows have no reliable evidence of dispatch or remote participation.
            ensure_columns(conn, "runs", {
                "version_id": "TEXT NOT NULL DEFAULT ''", "version_number": "INTEGER",
                "dispatched": "INTEGER", "takeover_count": "INTEGER", "run_ai_tokens": "INTEGER",
            })
            conn.execute("CREATE INDEX IF NOT EXISTS idx_runs_started ON runs(started_at)")
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_runs_version_finished
                ON runs(workflow_id, version_id, started_at)
                WHERE status IN ('completed', 'failed', 'stopped')
            """)
            init_workflow_version_schema(conn)
            init_schedule_schema(conn)
            init_fleet_schema(conn)
            row = conn.execute("SELECT value_text FROM global_config WHERE key = 'settings'").fetchone()
            if row:
                data = json.loads(row["value_text"])
                if any(data.get(name) for name in NETWORK_SECRETS):
                    self._encrypt_network_secrets(data)
                    conn.execute(
                        "UPDATE global_config SET value_text = ? WHERE key = 'settings'",
                        (json.dumps(data, ensure_ascii=False),),
                    )

    @staticmethod
    def _ensure_columns(conn: sqlite3.Connection, table: str, columns: dict[str, str]) -> None:
        ensure_columns(conn, table, columns)

    def _encrypt_network_secrets(self, data: dict) -> None:
        for name in NETWORK_SECRETS:
            value = data.pop(name, "")
            if value:
                data[name + "_enc"] = self._cipher.encrypt(value)

    def _seed_default_pool_if_empty(self, conn: sqlite3.Connection) -> None:
        c = conn.execute("SELECT COUNT(*) FROM data_pools").fetchone()[0]
        if c > 0:
            return
        now = utc_now_iso()
        now_ms = iso_to_ms(now) or 0
        pid = new_id("pool")
        tbl = pool_table_name(pid)
        conn.execute(
            """
            INSERT INTO data_pools (
                id, name, description, mode, cycle_cursor, storage_table, schema_version, fts_enabled, created_at, updated_at
            ) VALUES (?, ?, ?, ?, 0, ?, 2, 0, ?, ?)
            """,
            (
                pid,
                "示例_待处理任务队列",
                "演示用完即消（consume_once）配置池：每次取一条填入输入框，用完自动标记已消费，可在手机客户端随时补充。",
                "consume_once",
                tbl,
                now,
                now,
            ),
        )
        seed_fields = [
            {"id": new_id("fld"), "name": "account", "field_key": "account", "field_type": "text", "order_index": 0},
            {"id": new_id("fld"), "name": "note", "field_key": "note", "field_type": "text", "order_index": 1},
        ]
        for f in seed_fields:
            f["col_name"] = field_col_name(f["id"])
            conn.execute(
                """
                INSERT INTO data_fields (
                    id, pool_id, name, field_key, field_type, config_json, order_index, is_system, col_name, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, '{}', ?, 0, ?, ?, ?)
                """,
                (f["id"], pid, f["name"], f["field_key"], f["field_type"], f["order_index"], f["col_name"], now, now),
            )
        conn.execute("UPDATE data_pools SET primary_field_id = ? WHERE id = ?", (seed_fields[0]["id"], pid))
        ensure_pool_physical_table(conn, pid, seed_fields)
        samples = [
            {"account": "demo_user_01", "note": "第一批待录入数据"},
            {"account": "demo_user_02", "note": "第二批待录入数据"},
            {"account": "demo_user_03", "note": "第三批待录入数据"},
        ]
        col_names = [f["col_name"] for f in seed_fields]
        for idx, item in enumerate(samples, 1):
            col_vals, raw_scalar, extra_json = encode_row_values(item, seed_fields, self._blob_store)
            conn.execute(
                f"""
                INSERT INTO {tbl} (rid, row_uid, status, created_at, updated_at, raw_scalar, extra_json, {", ".join(col_names)})
                VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?)
                """,
                (idx, new_id("itm"), STATUS_AVAILABLE, now_ms, raw_scalar, extra_json, *(col_vals.get(c) for c in col_names)),
            )

    def _seed_defaults_if_empty(self, conn: sqlite3.Connection) -> None:
        count = conn.execute("SELECT COUNT(*) FROM workflows").fetchone()[0]
        if count > 0:
            return
        now = utc_now_iso()
        starters = [
            WorkflowCreate(
                name="示例 1：桌面记事本智能输入演示",
                description="打开 Windows 记事本，激活窗口，用防输入法乱码的 Unicode 引擎自动输入中文与日期变量，演示桌面真实操控。",
                category="桌面办公",
                tags=["入门", "桌面操控", "智能输入"],
                mode="steps",
                variables={"user_name": "数字员工一号", "greeting": "你好！这是由 Runfold 自动输入的中文内容，完全不受输入法中英文切换影响。"},
                steps=[
                    WorkflowStep(
                        id=new_id("step"),
                        name="启动 Windows 记事本",
                        type="app_launch",
                        params={"target": "notepad.exe", "args": "", "wait_ms": 800},
                    ),
                    WorkflowStep(
                        id=new_id("step"),
                        name="等待记事本窗口出现并激活",
                        type="window_activate",
                        params={"title_pattern": "记事本|Notepad", "timeout_sec": 8, "maximize": False},
                    ),
                    WorkflowStep(
                        id=new_id("step"),
                        name="用 Python 动态计算当前时间",
                        type="python_script",
                        params={
                            "code": (
                                "from datetime import datetime\n"
                                "ctx.vars['now_str'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')\n"
                                "ctx.log(f\"已生成时间戳: {ctx.vars['now_str']}\")\n"
                            )
                        },
                    ),
                    WorkflowStep(
                        id=new_id("step"),
                        name="拟真防乱码输入内容",
                        type="text_input",
                        params={
                            "text": "【{{user_name}} 汇报 - {{now_str}}】\n{{greeting}}\n",
                            "mode": "human_unicode",
                            "clear_before": False,
                            "press_enter": True,
                            "char_delay_ms": 22,
                        },
                    ),
                ],
            ),
            WorkflowCreate(
                name="示例 2：网页自动搜索与数据提取",
                description="使用持久化浏览器或接管当前 Chrome 打开必应搜索，脚本化精准控制搜索输入框，等待结果加载并提取前 5 条标题。",
                category="网页自动化",
                tags=["网页", "Playwright", "数据提取"],
                mode="steps",
                variables={"keyword": "RPA 数字员工 自动化"},
                settings=WorkflowSettings(browser_mode="persistent"),
                steps=[
                    WorkflowStep(
                        id=new_id("step"),
                        name="连接/启动浏览器",
                        type="web_connect",
                        params={"mode": "persistent", "channel": "chrome", "cdp_url": "http://127.0.0.1:9222", "headless": False},
                    ),
                    WorkflowStep(
                        id=new_id("step"),
                        name="打开必应搜索",
                        type="web_goto",
                        params={"url": "https://cn.bing.com", "wait_until": "domcontentloaded"},
                    ),
                    WorkflowStep(
                        id=new_id("step"),
                        name="脚本化填入搜索框并回车",
                        type="web_input",
                        params={
                            "selector": "#sb_form_q",
                            "text": "{{keyword}}",
                            "input_mode": "type",
                            "clear_before": True,
                            "press_enter": True,
                            "delay_ms": 45,
                        },
                    ),
                    WorkflowStep(
                        id=new_id("step"),
                        name="等待搜索结果加载",
                        type="web_wait",
                        params={"selector": "#b_results h2 a", "state": "visible", "timeout_ms": 10000},
                    ),
                    WorkflowStep(
                        id=new_id("step"),
                        name="JS 提取前 5 条搜索标题",
                        type="web_eval_js",
                        params={
                            "script": "Array.from(document.querySelectorAll('#b_results h2 a')).slice(0, 5).map(a => ({title: a.innerText.trim(), href: a.href}))",
                            "save_to": "search_results",
                        },
                    ),
                    WorkflowStep(
                        id=new_id("step"),
                        name="打印提取结果",
                        type="python_script",
                        params={
                            "code": (
                                "results = ctx.vars.get('search_results') or []\n"
                                "ctx.log(f'共提取到 {len(results)} 条结果:')\n"
                                "for idx, item in enumerate(results, 1):\n"
                                "    ctx.log(f\"  {idx}. {item['title']} -> {item['href']}\")\n"
                            )
                        },
                    ),
                ],
            ),
            WorkflowCreate(
                name="示例 3：动态 Python 数字员工脚本模板",
                description="完整代码模式模板：展示如何混合调用屏幕 OCR、窗口 UIA、消费型数据池、人工审批验证码与大模型决策接口。",
                category="数字员工",
                tags=["Python脚本", "OCR", "手机审批"],
                mode="script",
                variables={"target_text": "确定"},
                script_code=(
                    "# Runfold 动态数字员工脚本\n"
                    "# 内置 ctx 对象提供全套能力：\n"
                    "#   ctx.mouse / ctx.keyboard / ctx.input  - 拟真键鼠与防输入法乱码输入\n"
                    "#   ctx.window / ctx.uia                  - 窗口控制与 Windows UIA 控件树\n"
                    "#   ctx.vision / ctx.ocr                  - OpenCV 找图与 RapidOCR 中英文找字\n"
                    "#   ctx.web                               - Playwright CDP 接管 / 独立浏览器\n"
                    "#   ctx.approval.request(...)             - 截图推送手机客户端人工识别验证码/审批！\n"
                    "#   ctx.pool.pop('池名') / push(...)      - 消费型配置队列（用完即消 / 循环）\n"
                    "#   ctx.ai / ctx.http / ctx.vars / ctx.secrets\n\n"
                    "ctx.log('数字员工启动，正在扫描当前可见窗口...')\n"
                    "windows = ctx.window.list_windows()\n"
                    "ctx.log(f'当前共有 {len(windows)} 个可见桌面窗口')\n"
                    "for w in windows[:5]:\n"
                    "    ctx.log(f\"  - [{w['process']}] {w['title']} ({w['rect']['width']}x{w['rect']['height']})\")\n"
                    "ctx.vars['window_count'] = len(windows)\n"
                ),
            ),
        ]
        for wf in starters:
            wf_id = new_id("wf")
            conn.execute(
                """
                INSERT INTO workflows (
                    id, name, description, category, tags_json, mode, steps_json,
                    script_code, variables_json, settings_json, webhook_token, hotkey,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    wf_id,
                    wf.name,
                    wf.description,
                    wf.category,
                    json.dumps(wf.tags, ensure_ascii=False),
                    wf.mode,
                    json.dumps([s.model_dump() for s in wf.steps], ensure_ascii=False),
                    wf.script_code,
                    json.dumps(wf.variables, ensure_ascii=False),
                    wf.settings.model_dump_json(),
                    secrets.token_urlsafe(18),
                    wf.hotkey,
                    now,
                    now,
                ),
            )
