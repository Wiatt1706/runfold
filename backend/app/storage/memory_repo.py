"""Persistent lightweight preference & workflow-rule memory repository mixin."""
from __future__ import annotations

from typing import Any

from app.models import new_id
from app.storage.base import utc_now_iso


class MemoryRepositoryMixin:
    def upsert_assistant_memory(
        self,
        key: str,
        content: str,
        *,
        kind: str = "preference",
    ) -> dict[str, Any]:
        clean_key = str(key or "").strip()[:80]
        clean_content = str(content or "").strip()[:400]
        clean_kind = str(kind or "preference").strip()[:32] or "preference"
        if not clean_key or not clean_content:
            raise ValueError("记忆 key 和 content 不能为空")
        now = utc_now_iso()
        mid = new_id("mem")
        with self._tx() as conn:  # type: ignore[attr-defined]
            conn.execute(
                """
                INSERT INTO assistant_memories (id, kind, key, content, hits, created_at, updated_at)
                VALUES (?, ?, ?, ?, 1, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    kind = excluded.kind,
                    content = excluded.content,
                    hits = assistant_memories.hits + 1,
                    updated_at = excluded.updated_at
                """,
                (mid, clean_kind, clean_key, clean_content, now, now),
            )
            row = conn.execute("SELECT * FROM assistant_memories WHERE key = ?", (clean_key,)).fetchone()
        return dict(row) if row else {"id": mid, "kind": clean_kind, "key": clean_key, "content": clean_content, "hits": 1}

    def list_assistant_memories(self, limit: int = 30) -> list[dict[str, Any]]:
        cap = max(1, min(100, int(limit or 30)))
        with self._tx() as conn:  # type: ignore[attr-defined]
            rows = conn.execute(
                "SELECT * FROM assistant_memories ORDER BY hits DESC, updated_at DESC LIMIT ?",
                (cap,),
            ).fetchall()
            return [dict(r) for r in rows]

    def delete_assistant_memory(self, memory_id: str) -> bool:
        with self._tx() as conn:  # type: ignore[attr-defined]
            cur = conn.execute("DELETE FROM assistant_memories WHERE id = ? OR key = ?", (memory_id, memory_id))
            return cur.rowcount > 0
