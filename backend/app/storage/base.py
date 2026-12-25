"""Shared low-level storage primitives (zero imports from sibling storage repos or core)."""
from __future__ import annotations

from datetime import datetime
import sqlite3
from typing import Any, Callable

from cryptography.fernet import Fernet

NETWORK_SECRETS = ("cloudflare_tunnel_token", "cloud_relay_secret")


def utc_now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class VaultCipher:
    def __init__(self, key_path_getter: Callable[[], Any]) -> None:
        key_path = key_path_getter()
        if key_path.exists():
            key = key_path.read_bytes().strip()
        else:
            key = Fernet.generate_key()
            key_path.write_bytes(key)
        self._fernet = Fernet(key)

    def encrypt(self, text: str) -> str:
        return self._fernet.encrypt(text.encode("utf-8")).decode("utf-8")

    def decrypt(self, token: str) -> str:
        try:
            return self._fernet.decrypt(token.encode("utf-8")).decode("utf-8")
        except Exception:
            return ""


def ensure_columns(conn: sqlite3.Connection, table: str, columns: dict[str, str]) -> None:
    """Lightweight forward migration: add missing columns to an existing table."""
    existing = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    for name, ddl in columns.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
