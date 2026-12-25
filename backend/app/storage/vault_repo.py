"""Variables, secrets vault, image templates, and global settings repository mixin."""
from __future__ import annotations

import json
from typing import Any, Optional

from app.models import GlobalConfig, new_id
from app.storage.base import NETWORK_SECRETS, utc_now_iso


class VaultRepositoryMixin:
    def list_variables(self, reveal_secrets: bool = False) -> list[dict[str, Any]]:
        with self._tx() as conn:  # type: ignore[attr-defined]
            rows = conn.execute("SELECT * FROM variables ORDER BY is_secret ASC, key ASC").fetchall()
            result = []
            for r in rows:
                is_sec = bool(r["is_secret"])
                if is_sec:
                    val = self._cipher.decrypt(r["value_json"]) if reveal_secrets else "••••••••"  # type: ignore[attr-defined]
                else:
                    val = json.loads(r["value_json"])
                result.append(
                    {
                        "key": r["key"],
                        "value": val,
                        "description": r["description"] or "",
                        "is_secret": is_sec,
                        "updated_at": r["updated_at"],
                    }
                )
            return result

    def get_all_vars_and_secrets(self) -> tuple[dict[str, Any], dict[str, str]]:
        plain: dict[str, Any] = {}
        sec: dict[str, str] = {}
        for item in self.list_variables(reveal_secrets=True):
            if item["is_secret"]:
                sec[item["key"]] = str(item["value"])
            else:
                plain[item["key"]] = item["value"]
        return plain, sec

    def get_secret_value(self, key: str) -> str:
        """Resolve one explicitly selected credential without decrypting the rest of the vault."""
        with self._tx() as conn:
            row = conn.execute("SELECT value_json FROM variables WHERE key = ? AND is_secret = 1", (key,)).fetchone()
            return self._cipher.decrypt(row["value_json"]) if row else ""

    def upsert_variable(self, key: str, value: Any, description: str = "", is_secret: bool = False) -> dict[str, Any]:
        now = utc_now_iso()
        stored = self._cipher.encrypt(str(value)) if is_secret else json.dumps(value, ensure_ascii=False)  # type: ignore[attr-defined]
        with self._tx() as conn:  # type: ignore[attr-defined]
            conn.execute(
                """
                INSERT INTO variables (key, value_json, description, is_secret, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    description = excluded.description,
                    is_secret = excluded.is_secret,
                    updated_at = excluded.updated_at
                """,
                (key, stored, description, 1 if is_secret else 0, now),
            )
        return {"key": key, "value": "••••••••" if is_secret else value, "description": description, "is_secret": is_secret, "updated_at": now}

    def delete_variable(self, key: str) -> bool:
        with self._tx() as conn:  # type: ignore[attr-defined]
            cur = conn.execute("DELETE FROM variables WHERE key = ?", (key,))
            return cur.rowcount > 0

    def create_template(self, name: str, filename: str, width: int, height: int, source_window: str = "", tags: Optional[list[str]] = None) -> dict[str, Any]:
        tid = new_id("tpl")
        now = utc_now_iso()
        with self._tx() as conn:  # type: ignore[attr-defined]
            conn.execute(
                """
                INSERT INTO templates (id, name, filename, width, height, source_window, tags_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (tid, name, filename, width, height, source_window, json.dumps(tags or [], ensure_ascii=False), now),
            )
        return self.get_template(tid)  # type: ignore

    def list_templates(self) -> list[dict[str, Any]]:
        with self._tx() as conn:  # type: ignore[attr-defined]
            rows = conn.execute("SELECT * FROM templates ORDER BY created_at DESC").fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["tags"] = json.loads(d.pop("tags_json", "[]") or "[]")
                out.append(d)
            return out

    def get_template(self, template_id: str) -> Optional[dict[str, Any]]:
        with self._tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute("SELECT * FROM templates WHERE id = ?", (template_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["tags"] = json.loads(d.pop("tags_json", "[]") or "[]")
            return d

    def delete_template(self, template_id: str) -> Optional[str]:
        tpl = self.get_template(template_id)
        if not tpl:
            return None
        with self._tx() as conn:  # type: ignore[attr-defined]
            conn.execute("DELETE FROM templates WHERE id = ?", (template_id,))
        return tpl["filename"]

    def get_global_config(self) -> GlobalConfig:
        use_cache = not self._is_connect_customized()  # type: ignore[attr-defined]
        cache_key = (str(self._db_path_getter()), id(self._cipher)) if use_cache else None  # type: ignore[attr-defined]
        if use_cache and self._config_cache is not None and self._config_cache[:2] == cache_key:  # type: ignore[attr-defined]
            return self._config_cache[2].model_copy(deep=True)  # type: ignore[attr-defined]
        with self._tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute("SELECT value_text FROM global_config WHERE key = 'settings'").fetchone()
            if not row:
                cfg = GlobalConfig()
            else:
                raw = json.loads(row["value_text"])
                for name in ("ai_api_key", "audio_asr_api_key", "audio_tts_api_key", *NETWORK_SECRETS):
                    if raw.get(name + "_enc"):
                        raw[name] = self._cipher.decrypt(raw.pop(name + "_enc"))  # type: ignore[attr-defined]
                cfg = GlobalConfig(**raw)
        if use_cache and cache_key is not None:
            self._config_cache = (cache_key[0], cache_key[1], cfg.model_copy(deep=True))  # type: ignore[attr-defined]
        return cfg

    def save_global_config(self, cfg: GlobalConfig) -> GlobalConfig:
        data = cfg.model_dump()
        self._encrypt_network_secrets(data)  # type: ignore[attr-defined]
        for key_name in ("ai_api_key", "audio_asr_api_key", "audio_tts_api_key"):
            secret_val = data.pop(key_name, "")
            if secret_val:
                data[key_name + "_enc"] = self._cipher.encrypt(secret_val)  # type: ignore[attr-defined]
        with self._tx() as conn:  # type: ignore[attr-defined]
            conn.execute(
                """
                INSERT INTO global_config (key, value_text) VALUES ('settings', ?)
                ON CONFLICT(key) DO UPDATE SET value_text = excluded.value_text
                """,
                (json.dumps(data, ensure_ascii=False),),
            )
        self._config_cache = None  # type: ignore[attr-defined]
        return self.get_global_config()
