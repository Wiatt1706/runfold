"""Facade composing Runfold's modular SQLite storage repositories."""
from __future__ import annotations

import sqlite3

from app.config import DB_PATH, SECRET_KEY_PATH
from app.models import DataPoolCreate, WorkflowCreate, new_id
from app.storage.connection import NETWORK_SECRETS, StorageBackend, VaultCipher as _BaseVaultCipher, utc_now_iso
from app.storage.ai_usage_repo import AiUsageRepositoryMixin
from app.storage.push_repo import PushRepositoryMixin
from app.storage.fleet_repo import FleetRepositoryMixin
from app.storage.memory_repo import MemoryRepositoryMixin
from app.storage.metrics_repo import MetricsRepositoryMixin
from app.storage.pool_repo import PoolRepositoryMixin
from app.storage.run_repo import RunRepositoryMixin
from app.storage.schedule_repo import ScheduleRepositoryMixin
from app.storage.trace_repo import TraceRepositoryMixin
from app.storage.vault_repo import VaultRepositoryMixin
from app.storage.workflow_repo import WorkflowRepositoryMixin
from app.storage.workflow_versions import WorkflowVersionRepositoryMixin


class VaultCipher(_BaseVaultCipher):
    def __init__(self) -> None:
        super().__init__(lambda: SECRET_KEY_PATH)


class DraftConflict(ValueError):
    """A reviewed object would shadow an existing name or identifier."""


class Database(
    WorkflowRepositoryMixin,
    WorkflowVersionRepositoryMixin,
    ScheduleRepositoryMixin,
    RunRepositoryMixin,
    MetricsRepositoryMixin,
    AiUsageRepositoryMixin,
    PushRepositoryMixin,
    PoolRepositoryMixin,
    VaultRepositoryMixin,
    MemoryRepositoryMixin,
    TraceRepositoryMixin,
    FleetRepositoryMixin,
    StorageBackend,
):
    """Backward-compatible facade delegating to modular repositories in `app.storage`."""

    def __init__(self) -> None:
        super().__init__(
            db_path_getter=lambda: DB_PATH,
            key_path_getter=lambda: SECRET_KEY_PATH,
            sqlite_connect_getter=lambda: sqlite3.connect,
            base_connect_fn=_ORIGINAL_DATABASE_CONNECT,
        )

    def _connect(self) -> sqlite3.Connection:
        return self._raw_connect()

    def reload_cipher(self) -> None:
        """Reload the Fernet key after restoring a backup whose vault key changed."""
        with self._lock:
            self._config_cache = None
            self._cipher = VaultCipher()

    def save_workspace_draft(self, pool: DataPoolCreate | None, workflow: WorkflowCreate | None) -> dict:
        """Commit reviewed objects together, with name checks on the same write snapshot."""
        with self._tx() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for table, label, item in (("data_pools", "数据表", pool), ("workflows", "流程", workflow)):
                if item is None:
                    continue
                name = item.name.strip().casefold()
                if any(name in (row["name"].strip().casefold(), row["id"].casefold())
                       for row in conn.execute(f"SELECT id, name FROM {table}")):
                    raise DraftConflict(f"{label}「{item.name}」已存在，请使用其他名称")
            # Repository helpers use this connection directly. Calling the public
            # create methods here would commit the first object independently.
            return {
                "table": {"id": self._insert_pool(conn, pool, schema="pools"), "name": pool.name} if pool else None,
                "workflow": {"id": self._insert_workflow(conn, workflow), "name": workflow.name} if workflow else None,
            }


_ORIGINAL_DATABASE_CONNECT = Database._connect

db = Database()
