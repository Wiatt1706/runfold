"""Persistent fleet registry, encrypted peer credentials, and Control Canvas layout repository."""
from __future__ import annotations

from datetime import datetime
import json
import sqlite3
from typing import Any, Optional

from app.models import new_id


def utc_now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def init_fleet_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS canvas_groups (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            color TEXT DEFAULT '#365ce5',
            x REAL DEFAULT 0,
            y REAL DEFAULT 0,
            width REAL DEFAULT 780,
            height REAL DEFAULT 520,
            collapsed INTEGER DEFAULT 0,
            z_index INTEGER DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS remote_peers (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            device_kind TEXT DEFAULT 'desktop',
            connect_code TEXT DEFAULT '',
            base_url TEXT NOT NULL,
            pin_enc TEXT DEFAULT '',
            binding TEXT DEFAULT '',
            device_key_enc TEXT DEFAULT '',
            logo TEXT DEFAULT 'fold',
            color TEXT DEFAULT '#365ce5',
            group_id TEXT DEFAULT '',
            canvas_x REAL DEFAULT 80,
            canvas_y REAL DEFAULT 80,
            canvas_w REAL DEFAULT 360,
            canvas_h REAL DEFAULT 236,
            z_index INTEGER DEFAULT 1,
            trust_mode TEXT DEFAULT 'permanent',
            permissions_json TEXT DEFAULT '{}',
            notes TEXT DEFAULT '',
            last_seen_at TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_remote_peers_group ON remote_peers(group_id);
        CREATE INDEX IF NOT EXISTS idx_remote_peers_url ON remote_peers(base_url);

        CREATE TABLE IF NOT EXISTS peer_history (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            device_kind TEXT DEFAULT 'desktop',
            connect_code TEXT DEFAULT '',
            base_url TEXT NOT NULL UNIQUE,
            logo TEXT DEFAULT 'fold',
            color TEXT DEFAULT '#365ce5',
            group_id TEXT DEFAULT '',
            connect_count INTEGER DEFAULT 1,
            last_connected_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_peer_history_last ON peer_history(last_connected_at DESC);

        INSERT OR IGNORE INTO peer_history (
            id, name, device_kind, connect_code, base_url, logo, color, group_id,
            connect_count, last_connected_at, created_at
        )
        SELECT
            'hist_' || id, name, device_kind, connect_code, base_url, logo, color, group_id,
            1, COALESCE(NULLIF(last_seen_at, ''), updated_at, created_at), created_at
        FROM remote_peers
        WHERE base_url != '';
        """
    )


class FleetRepositoryMixin:
    def _decode_peer(self, row: sqlite3.Row, include_secrets: bool = False) -> dict[str, Any]:
        d = dict(row)
        pin_enc = d.pop("pin_enc", "") or ""
        key_enc = d.pop("device_key_enc", "") or ""
        perms_raw = d.pop("permissions_json", "{}") or "{}"
        try:
            perms = json.loads(perms_raw)
        except Exception:
            perms = {}
        d["permissions"] = perms if isinstance(perms, dict) else {}
        d["has_key"] = bool(key_enc and d.get("binding"))
        d["has_pin"] = bool(pin_enc)
        if include_secrets:
            d["pin"] = self._cipher.decrypt(pin_enc) if pin_enc else ""  # type: ignore[attr-defined]
            d["device_key"] = self._cipher.decrypt(key_enc) if key_enc else ""  # type: ignore[attr-defined]
        return d

    def _record_peer_history_locked(
        self,
        conn: sqlite3.Connection,
        *,
        name: str,
        base_url: str,
        device_kind: str,
        connect_code: str,
        logo: str,
        color: str,
        group_id: str,
        now: str,
    ) -> None:
        clean_url = (base_url or "").strip().rstrip("/")
        if not clean_url:
            return
        existing = conn.execute("SELECT * FROM peer_history WHERE base_url = ?", (clean_url,)).fetchone()
        if existing is not None:
            conn.execute(
                """
                UPDATE peer_history
                SET name = ?, device_kind = ?, connect_code = ?, logo = ?, color = ?,
                    group_id = ?, connect_count = connect_count + 1, last_connected_at = ?
                WHERE id = ?
                """,
                (
                    (name or existing["name"]).strip()[:60] or existing["name"],
                    device_kind if device_kind in ("desktop", "mobile") else existing["device_kind"],
                    connect_code or existing["connect_code"],
                    (logo or existing["logo"] or "fold")[:120],
                    (color or existing["color"] or "#365ce5")[:16],
                    group_id if group_id is not None else existing["group_id"],
                    now,
                    existing["id"],
                ),
            )
        else:
            hid = new_id("hist")
            conn.execute(
                """
                INSERT INTO peer_history (
                    id, name, device_kind, connect_code, base_url, logo, color, group_id,
                    connect_count, last_connected_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    hid,
                    (name or "远程设备").strip()[:60] or "远程设备",
                    device_kind if device_kind in ("desktop", "mobile") else "desktop",
                    connect_code or "",
                    clean_url,
                    (logo or "fold")[:120],
                    (color or "#365ce5")[:16],
                    group_id or "",
                    now,
                    now,
                ),
            )

    def list_peer_history(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._tx() as conn:  # type: ignore[attr-defined]
            rows = conn.execute(
                "SELECT * FROM peer_history ORDER BY last_connected_at DESC, created_at DESC LIMIT ?",
                (max(1, min(100, int(limit))),),
            ).fetchall()
            return [dict(r) for r in rows]

    def delete_peer_history(self, history_id: str) -> bool:
        with self._tx() as conn:  # type: ignore[attr-defined]
            cur = conn.execute("DELETE FROM peer_history WHERE id = ?", (history_id,))
            return cur.rowcount > 0

    def clear_peer_history(self) -> int:
        with self._tx() as conn:  # type: ignore[attr-defined]
            cur = conn.execute("DELETE FROM peer_history")
            return cur.rowcount

    def list_remote_peers(self, include_secrets: bool = False) -> list[dict[str, Any]]:
        with self._tx() as conn:  # type: ignore[attr-defined]
            rows = conn.execute("SELECT * FROM remote_peers ORDER BY z_index ASC, created_at ASC").fetchall()
            return [self._decode_peer(r, include_secrets=include_secrets) for r in rows]

    def get_remote_peer(self, peer_id: str, include_secrets: bool = False) -> Optional[dict[str, Any]]:
        with self._tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute("SELECT * FROM remote_peers WHERE id = ?", (peer_id,)).fetchone()
            return self._decode_peer(row, include_secrets=include_secrets) if row else None

    def find_remote_peer_by_url(self, base_url: str, include_secrets: bool = False) -> Optional[dict[str, Any]]:
        clean = (base_url or "").strip().rstrip("/")
        with self._tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute("SELECT * FROM remote_peers WHERE base_url = ?", (clean,)).fetchone()
            return self._decode_peer(row, include_secrets=include_secrets) if row else None

    def _next_canvas_slot(self, conn: sqlite3.Connection, device_kind: str) -> tuple[float, float, float, float]:
        w, h = (184.0, 348.0) if device_kind == "mobile" else (360.0, 236.0)
        rows = conn.execute("SELECT canvas_x, canvas_y, canvas_w, canvas_h FROM remote_peers").fetchall()
        idx = len(rows)
        cols = 4
        col = idx % cols
        row_idx = idx // cols
        x = 64.0 + col * 392.0
        y = 64.0 + row_idx * 372.0
        return x, y, w, h

    def upsert_remote_peer(
        self,
        *,
        peer_id: str = "",
        name: str,
        base_url: str,
        device_kind: str = "desktop",
        connect_code: str = "",
        pin: Optional[str] = None,
        binding: Optional[str] = None,
        device_key: Optional[str] = None,
        logo: str = "fold",
        color: str = "#365ce5",
        group_id: Optional[str] = None,
        canvas_x: Optional[float] = None,
        canvas_y: Optional[float] = None,
        canvas_w: Optional[float] = None,
        canvas_h: Optional[float] = None,
        trust_mode: str = "permanent",
        permissions: Optional[dict[str, Any]] = None,
        notes: Optional[str] = None,
    ) -> dict[str, Any]:
        clean_url = (base_url or "").strip().rstrip("/")
        kind = device_kind if device_kind in ("desktop", "mobile") else "desktop"
        now = utc_now_iso()
        with self._tx() as conn:  # type: ignore[attr-defined]
            existing = None
            if peer_id:
                existing = conn.execute("SELECT * FROM remote_peers WHERE id = ?", (peer_id,)).fetchone()
            if existing is None and clean_url:
                existing = conn.execute("SELECT * FROM remote_peers WHERE base_url = ?", (clean_url,)).fetchone()
            clean_code = (connect_code or "").strip()
            if existing is None and clean_code:
                existing = conn.execute("SELECT * FROM remote_peers WHERE connect_code = ?", (clean_code,)).fetchone()
            clean_binding = (binding or "").strip()
            if existing is None and clean_binding:
                existing = conn.execute("SELECT * FROM remote_peers WHERE binding = ?", (clean_binding,)).fetchone()

            if existing is not None:
                pid = existing["id"]
                pin_enc = existing["pin_enc"]
                if pin is not None:
                    pin_enc = self._cipher.encrypt(pin) if pin else ""  # type: ignore[attr-defined]
                key_enc = existing["device_key_enc"]
                if device_key is not None:
                    key_enc = self._cipher.encrypt(device_key) if device_key else ""  # type: ignore[attr-defined]
                conn.execute(
                    """
                    UPDATE remote_peers
                    SET name = ?, device_kind = ?, connect_code = ?, base_url = ?,
                        pin_enc = ?, binding = ?, device_key_enc = ?,
                        logo = ?, color = ?, group_id = ?,
                        canvas_x = ?, canvas_y = ?, canvas_w = ?, canvas_h = ?,
                        trust_mode = ?, permissions_json = ?, notes = ?,
                        last_seen_at = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        (name or existing["name"]).strip()[:60] or existing["name"],
                        kind,
                        connect_code or existing["connect_code"],
                        clean_url or existing["base_url"],
                        pin_enc,
                        binding if binding is not None else existing["binding"],
                        key_enc,
                        (logo or existing["logo"] or "fold")[:120],
                        (color or existing["color"] or "#365ce5")[:16],
                        group_id if group_id is not None else existing["group_id"],
                        float(canvas_x) if canvas_x is not None else existing["canvas_x"],
                        float(canvas_y) if canvas_y is not None else existing["canvas_y"],
                        float(canvas_w) if canvas_w is not None else existing["canvas_w"],
                        float(canvas_h) if canvas_h is not None else existing["canvas_h"],
                        trust_mode or existing["trust_mode"] or "permanent",
                        json.dumps(permissions, ensure_ascii=False) if permissions is not None else existing["permissions_json"],
                        notes if notes is not None else existing["notes"],
                        now,
                        now,
                        pid,
                    ),
                )
            else:
                pid = peer_id or new_id("peer")
                sx, sy, sw, sh = self._next_canvas_slot(conn, kind)
                pin_enc = self._cipher.encrypt(pin) if pin else ""  # type: ignore[attr-defined]
                key_enc = self._cipher.encrypt(device_key) if device_key else ""  # type: ignore[attr-defined]
                max_z = conn.execute("SELECT COALESCE(MAX(z_index), 0) FROM remote_peers").fetchone()[0]
                conn.execute(
                    """
                    INSERT INTO remote_peers (
                        id, name, device_kind, connect_code, base_url,
                        pin_enc, binding, device_key_enc, logo, color, group_id,
                        canvas_x, canvas_y, canvas_w, canvas_h, z_index,
                        trust_mode, permissions_json, notes, last_seen_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pid,
                        (name or "远程设备").strip()[:60] or "远程设备",
                        kind,
                        connect_code or "",
                        clean_url,
                        pin_enc,
                        binding or "",
                        key_enc,
                        (logo or "fold")[:120],
                        (color or "#365ce5")[:16],
                        group_id or "",
                        float(canvas_x) if canvas_x is not None else sx,
                        float(canvas_y) if canvas_y is not None else sy,
                        float(canvas_w) if canvas_w is not None else sw,
                        float(canvas_h) if canvas_h is not None else sh,
                        int(max_z) + 1,
                        trust_mode or "permanent",
                        json.dumps(permissions or {"direct": True, "control": True, "keyboard": True, "clipboard": True}, ensure_ascii=False),
                        notes or "",
                        now,
                        now,
                        now,
                    ),
                )
            row = conn.execute("SELECT * FROM remote_peers WHERE id = ?", (pid,)).fetchone()
            if row is not None:
                self._record_peer_history_locked(
                    conn,
                    name=row["name"],
                    base_url=row["base_url"],
                    device_kind=row["device_kind"],
                    connect_code=row["connect_code"],
                    logo=row["logo"],
                    color=row["color"],
                    group_id=row["group_id"],
                    now=now,
                )
            return self._decode_peer(row, include_secrets=False)

    def patch_remote_peer(self, peer_id: str, patch: dict[str, Any]) -> Optional[dict[str, Any]]:
        allowed = {
            "name", "device_kind", "connect_code", "base_url", "logo", "color",
            "group_id", "canvas_x", "canvas_y", "canvas_w", "canvas_h", "z_index",
            "trust_mode", "notes", "last_seen_at",
        }
        now = utc_now_iso()
        with self._tx() as conn:  # type: ignore[attr-defined]
            existing = conn.execute("SELECT * FROM remote_peers WHERE id = ?", (peer_id,)).fetchone()
            if not existing:
                return None
            sets: list[str] = ["updated_at = ?"]
            vals: list[Any] = [now]
            for k, v in patch.items():
                if k in allowed and v is not None:
                    sets.append(f"{k} = ?")
                    vals.append(v)
            if "permissions" in patch and isinstance(patch["permissions"], dict):
                sets.append("permissions_json = ?")
                vals.append(json.dumps(patch["permissions"], ensure_ascii=False))
            vals.append(peer_id)
            conn.execute(f"UPDATE remote_peers SET {', '.join(sets)} WHERE id = ?", vals)
            row = conn.execute("SELECT * FROM remote_peers WHERE id = ?", (peer_id,)).fetchone()
            if row is not None and any(k in patch for k in ("name", "device_kind", "logo", "color", "group_id")):
                conn.execute(
                    """
                    UPDATE peer_history
                    SET name = ?, device_kind = ?, logo = ?, color = ?, group_id = ?
                    WHERE base_url = ?
                    """,
                    (row["name"], row["device_kind"], row["logo"], row["color"], row["group_id"], row["base_url"]),
                )
            return self._decode_peer(row, include_secrets=False)

    def delete_remote_peer(self, peer_id: str) -> bool:
        with self._tx() as conn:  # type: ignore[attr-defined]
            cur = conn.execute("DELETE FROM remote_peers WHERE id = ?", (peer_id,))
            return cur.rowcount > 0

    def list_canvas_groups(self) -> list[dict[str, Any]]:
        with self._tx() as conn:  # type: ignore[attr-defined]
            rows = conn.execute("SELECT * FROM canvas_groups ORDER BY z_index ASC, created_at ASC").fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["collapsed"] = bool(d.get("collapsed"))
                out.append(d)
            return out

    def create_canvas_group(
        self,
        *,
        name: str,
        color: str = "#365ce5",
        x: float = 40.0,
        y: float = 40.0,
        width: float = 780.0,
        height: float = 520.0,
        member_ids: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        gid = new_id("grp")
        now = utc_now_iso()
        with self._tx() as conn:  # type: ignore[attr-defined]
            max_z = conn.execute("SELECT COALESCE(MAX(z_index), 0) FROM canvas_groups").fetchone()[0]
            conn.execute(
                """
                INSERT INTO canvas_groups (id, name, color, x, y, width, height, collapsed, z_index, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                """,
                (gid, (name or "新分组").strip()[:48] or "新分组", color[:16], float(x), float(y), max(220.0, float(width)), max(160.0, float(height)), int(max_z) + 1, now, now),
            )
            if member_ids:
                for pid in member_ids:
                    conn.execute("UPDATE remote_peers SET group_id = ?, updated_at = ? WHERE id = ?", (gid, now, pid))
            row = conn.execute("SELECT * FROM canvas_groups WHERE id = ?", (gid,)).fetchone()
            d = dict(row)
            d["collapsed"] = bool(d.get("collapsed"))
            return d

    def update_canvas_group(self, group_id: str, patch: dict[str, Any]) -> Optional[dict[str, Any]]:
        now = utc_now_iso()
        allowed = {"name", "color", "x", "y", "width", "height", "collapsed", "z_index"}
        with self._tx() as conn:  # type: ignore[attr-defined]
            existing = conn.execute("SELECT * FROM canvas_groups WHERE id = ?", (group_id,)).fetchone()
            if not existing:
                return None
            sets = ["updated_at = ?"]
            vals: list[Any] = [now]
            for k, v in patch.items():
                if k in allowed and v is not None:
                    sets.append(f"{k} = ?")
                    vals.append(1 if (k == "collapsed" and v) else 0 if k == "collapsed" else v)
            vals.append(group_id)
            conn.execute(f"UPDATE canvas_groups SET {', '.join(sets)} WHERE id = ?", vals)
            row = conn.execute("SELECT * FROM canvas_groups WHERE id = ?", (group_id,)).fetchone()
            d = dict(row)
            d["collapsed"] = bool(d.get("collapsed"))
            return d

    def delete_canvas_group(self, group_id: str) -> bool:
        now = utc_now_iso()
        with self._tx() as conn:  # type: ignore[attr-defined]
            conn.execute("UPDATE remote_peers SET group_id = '', updated_at = ? WHERE group_id = ?", (now, group_id))
            cur = conn.execute("DELETE FROM canvas_groups WHERE id = ?", (group_id,))
            return cur.rowcount > 0

    def get_canvas_prefs(self) -> dict[str, Any]:
        defaults = {
            "x": 0.0,
            "y": 0.0,
            "zoom": 0.9,
            "snap_enabled": True,
            "show_grid": True,
            "show_cursors": True,
            "bandwidth_mode": "auto",  # auto | eco | high
        }
        with self._tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute("SELECT value_text FROM global_config WHERE key = 'canvas_prefs'").fetchone()
            if not row:
                return defaults
            try:
                saved = json.loads(row["value_text"])
                if isinstance(saved, dict):
                    return {**defaults, **saved}
            except Exception:
                pass
            return defaults

    def save_canvas_layout(
        self,
        *,
        peers: Optional[list[dict[str, Any]]] = None,
        groups: Optional[list[dict[str, Any]]] = None,
        prefs: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self._tx() as conn:  # type: ignore[attr-defined]
            if peers:
                for p in peers:
                    pid = str(p.get("id") or "")
                    if not pid:
                        continue
                    sets = ["updated_at = ?"]
                    vals: list[Any] = [now]
                    for field in ("canvas_x", "canvas_y", "canvas_w", "canvas_h", "z_index", "group_id"):
                        if field in p and p[field] is not None:
                            sets.append(f"{field} = ?")
                            vals.append(p[field])
                    vals.append(pid)
                    conn.execute(f"UPDATE remote_peers SET {', '.join(sets)} WHERE id = ?", vals)
            if groups:
                for g in groups:
                    gid = str(g.get("id") or "")
                    if not gid:
                        continue
                    sets = ["updated_at = ?"]
                    vals = [now]
                    for field in ("x", "y", "width", "height", "z_index", "collapsed", "name", "color"):
                        if field in g and g[field] is not None:
                            sets.append(f"{field} = ?")
                            vals.append(1 if (field == "collapsed" and g[field]) else 0 if field == "collapsed" else g[field])
                    vals.append(gid)
                    conn.execute(f"UPDATE canvas_groups SET {', '.join(sets)} WHERE id = ?", vals)
            if prefs is not None:
                merged = {**self.get_canvas_prefs(), **prefs}
                conn.execute(
                    """
                    INSERT INTO global_config (key, value_text) VALUES ('canvas_prefs', ?)
                    ON CONFLICT(key) DO UPDATE SET value_text = excluded.value_text
                    """,
                    (json.dumps(merged, ensure_ascii=False),),
                )
        return {
            "ok": True,
            "peers": self.list_remote_peers(),
            "groups": self.list_canvas_groups(),
            "prefs": self.get_canvas_prefs(),
        }
