"""Persistent Web Push subscriptions and encrypted VAPID key material."""
from __future__ import annotations

from typing import Any

from app.storage.connection import utc_now_iso


class PushRepositoryMixin:
    def get_push_vapid_private(self) -> str:
        with self._tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute(
                "SELECT value_text FROM global_config WHERE key = 'push_vapid_private'"
            ).fetchone()
        if not row:
            return ""
        return self._cipher.decrypt(row["value_text"])  # type: ignore[attr-defined]

    def save_push_vapid_private(self, pem: str) -> None:
        token = self._cipher.encrypt(pem)  # type: ignore[attr-defined]
        with self._tx() as conn:  # type: ignore[attr-defined]
            conn.execute(
                """
                INSERT INTO global_config (key, value_text) VALUES ('push_vapid_private', ?)
                ON CONFLICT(key) DO UPDATE SET value_text = excluded.value_text
                """,
                (token,),
            )

    def upsert_push_subscription(
        self, endpoint: str, p256dh: str, auth: str, *, label: str = "", host_label: str = "",
    ) -> None:
        now = utc_now_iso()
        with self._tx() as conn:  # type: ignore[attr-defined]
            conn.execute(
                """
                INSERT INTO push_subscriptions
                    (endpoint, p256dh, auth, label, host_label, created_at, updated_at, failure_count, disabled)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0)
                ON CONFLICT(endpoint) DO UPDATE SET
                    p256dh = excluded.p256dh,
                    auth = excluded.auth,
                    label = excluded.label,
                    host_label = excluded.host_label,
                    updated_at = excluded.updated_at,
                    failure_count = 0,
                    disabled = 0
                """,
                (endpoint, p256dh, auth, label[:80], host_label[:80], now, now),
            )

    def delete_push_subscription(self, endpoint: str) -> bool:
        with self._tx() as conn:  # type: ignore[attr-defined]
            cur = conn.execute("DELETE FROM push_subscriptions WHERE endpoint = ?", (endpoint,))
            return bool(cur.rowcount)

    def list_push_subscriptions(self, *, include_disabled: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT endpoint, p256dh, auth, label, host_label, updated_at, last_success_at, failure_count, disabled FROM push_subscriptions"
        params: tuple[Any, ...] = ()
        if not include_disabled:
            sql += " WHERE disabled = 0"
        sql += " ORDER BY updated_at DESC"
        with self._tx() as conn:  # type: ignore[attr-defined]
            rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    def mark_push_result(self, endpoint: str, ok: bool, *, remove: bool = False) -> None:
        with self._tx() as conn:  # type: ignore[attr-defined]
            if remove:
                conn.execute("DELETE FROM push_subscriptions WHERE endpoint = ?", (endpoint,))
                return
            if ok:
                conn.execute(
                    """UPDATE push_subscriptions
                       SET last_success_at = ?, failure_count = 0, disabled = 0
                       WHERE endpoint = ?""",
                    (utc_now_iso(), endpoint),
                )
            else:
                conn.execute(
                    """UPDATE push_subscriptions
                       SET failure_count = failure_count + 1,
                           disabled = CASE WHEN failure_count + 1 >= 5 THEN 1 ELSE disabled END
                       WHERE endpoint = ?""",
                    (endpoint,),
                )

    def count_push_subscriptions(self) -> int:
        with self._tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM push_subscriptions WHERE disabled = 0"
            ).fetchone()
        return int(row["n"] or 0) if row else 0
