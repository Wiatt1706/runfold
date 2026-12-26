"""Tests for the Phase 2/3 `pools.db` Table-per-Pool storage engine."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app import database
from app.models import DataFieldCreate, DataFieldUpdate, DataPoolCreate
from app.storage.pool_engine import field_index_name, pool_table_name


class PoolEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.enterContext(patch.object(database, "DB_PATH", self.root / "autoforge.db"))
        self.enterContext(patch.object(database, "SECRET_KEY_PATH", self.root / ".vault.key"))
        self.db = database.Database()
        self.addCleanup(self.db.close_pooled_connections)

    def test_physical_table_separation_and_storage_stats(self) -> None:
        self.assertTrue((self.root / "autoforge.db").is_file())
        self.assertTrue((self.root / "pools.db").is_file())
        pool = self.db.create_pool(DataPoolCreate(
            name="Orders",
            fields=[
                DataFieldCreate(name="订单号", field_key="order_no", is_unique=True),
                DataFieldCreate(name="金额", field_key="amount", field_type="number", is_indexed=True),
            ],
            initial_items=[
                {"order_no": "ORD-001", "amount": 99.5},
                {"order_no": "ORD-002", "amount": 120},
            ],
        ))
        pid = pool["id"]
        tbl = pool_table_name(pid)
        # Main DB must NOT contain data_pool_items anymore
        with closing(sqlite3.connect(str(self.root / "autoforge.db"))) as raw_main:
            main_tables = {r[0] for r in raw_main.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertNotIn("data_pool_items", main_tables)
            self.assertNotIn("data_pools", main_tables)
        # pools.db contains dedicated physical table + indexes
        with self.db._pool_tx() as pconn:
            cols = {r["name"] for r in pconn.execute(f"PRAGMA table_info({tbl})")}
            self.assertIn("rid", cols)
            self.assertIn("row_uid", cols)
            self.assertIn("status", cols)
            self.assertNotIn("value_json", cols)
            self.assertNotIn("raw_text", cols)

            idx_name = field_index_name(pid, pool["fields"][0]["id"])
            plan = pconn.execute(
                f"EXPLAIN QUERY PLAN SELECT * FROM {tbl} WHERE {pool['fields'][0]['col_name']} = 'ORD-002' COLLATE NOCASE"
            ).fetchall()
            # Unique index (exact case) or column index exists on table
            indexes = {r["name"] for r in pconn.execute(f"PRAGMA index_list({tbl})")}
            self.assertIn(idx_name, indexes)
            self.assertTrue(plan)

        # Unique constraint rejects duplicate order_no
        with self.assertRaises(ValueError):
            self.db.create_pool_row(pid, {"order_no": "ORD-001", "amount": 50})
        # Find by indexed numeric column
        hits = self.db.find_pool_rows(pid, field_ident="amount", op="gt", value=100)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["value"]["order_no"], "ORD-002")

        stats = self.db.get_pool_storage_stats()
        self.assertEqual(stats["engine"], "sqlite-table-per-pool-v2")
        self.assertGreaterEqual(stats["total_rows"], 2)
        self.assertEqual(stats["page_size"], 8192)

    def test_column_index_upgrade_rejects_existing_duplicates(self) -> None:
        pool = self.db.create_pool(DataPoolCreate(
            name="DupCheck",
            fields=[DataFieldCreate(name="code", field_key="code")],
            initial_items=[{"code": "A"}, {"code": "A"}],
        ))
        fid = pool["fields"][0]["id"]
        with self.assertRaises(ValueError):
            self.db.update_pool_field(pool["id"], fid, DataFieldUpdate(is_unique=True))
        # Non-unique index succeeds and is recorded
        updated = self.db.update_pool_field(pool["id"], fid, DataFieldUpdate(is_indexed=True))
        self.assertTrue(updated["is_indexed"])
        self.assertFalse(updated["is_unique"])

    def test_fts5_trigram_search_and_sync_on_mutations(self) -> None:
        pool = self.db.create_pool(DataPoolCreate(
            name="Articles",
            fields=[DataFieldCreate(name="标题", field_key="title")],
            initial_items=[
                {"title": "自动化平台存储内核升级"},
                {"title": "普通日常任务清单"},
            ],
        ))
        pid = pool["id"]
        self.db.toggle_pool_fts(pid, True)
        res = self.db.get_pool(pid, page=1, query="存储内核")
        self.assertEqual(res["matches"], 1)
        self.assertEqual(res["items"][0]["value"]["title"], "自动化平台存储内核升级")

        # Insert new row after FTS enabled -> trigger keeps FTS in sync
        created = self.db.create_pool_row(pid, {"title": "全新高性能本地存储内核"})
        res2 = self.db.get_pool(pid, page=1, query="存储内核")
        self.assertEqual(res2["matches"], 2)

        # Delete row -> trigger removes from FTS
        self.db.delete_pool_items(pid, [created["id"]])
        res3 = self.db.get_pool(pid, page=1, query="存储内核")
        self.assertEqual(res3["matches"], 1)

        # Disable FTS cleanly
        self.db.toggle_pool_fts(pid, False)
        self.assertFalse(self.db.get_pool(pid, include_items=False)["fts_enabled"])

    def test_zero_knob_adaptive_fts_and_column_index(self) -> None:
        from app.storage import pool_repo

        pool = self.db.create_pool(DataPoolCreate(
            name="AutoTuned",
            fields=[
                DataFieldCreate(name="code", field_key="code"),
                DataFieldCreate(name="note", field_key="note"),
            ],
            initial_items=[{"code": f"K-{i:04d}", "note": f"备注内容_{i}"} for i in range(30)],
        ))
        pid = pool["id"]
        self.assertFalse(pool["fts_enabled"])
        self.assertFalse(pool["fields"][0]["is_indexed"])

        with patch.object(pool_repo, "_AUTO_FTS_THRESHOLD", 20), patch.object(pool_repo, "_AUTO_INDEX_THRESHOLD", 20):
            # 1. First keyword search on large table lazily enables FTS5 transparently
            res = self.db.get_pool(pid, page=1, query="备注内容_25")
            self.assertEqual(res["matches"], 1)
            self.assertTrue(res["fts_enabled"])
            # 2. First exact lookup on large table auto-creates physical column B-Tree index
            hits = self.db.find_pool_rows(pid, field_ident="code", op="eq", value="K-0028", limit=1)
            self.assertEqual(len(hits), 1)
            refreshed = self.db.get_pool(pid, include_items=False)
            self.assertTrue(refreshed["fields"][0]["is_indexed"])

    def test_keyset_cursor_pagination(self) -> None:
        pool = self.db.create_pool(DataPoolCreate(
            name="CursorPool",
            initial_items=[{"n": i} for i in range(120)],
        ))
        pid = pool["id"]
        seen: list[int] = []
        cursor = 0
        pages = 0
        while True:
            page = self.db.get_pool(pid, cursor_rid=cursor)
            seen.extend(it["value"]["n"] for it in page["items"])
            pages += 1
            if not page["has_more"]:
                break
            cursor = page["next_cursor_rid"]
        self.assertEqual(pages, 3)
        self.assertEqual(seen, list(range(120)))

    def test_large_cell_blob_externalization_and_dedup(self) -> None:
        huge_html = "<html>" + ("runfold-payload-" * 500) + "</html>"
        self.assertGreater(len(huge_html.encode("utf-8")), 4096)
        pool = self.db.create_pool(DataPoolCreate(
            name="Snapshots",
            fields=[DataFieldCreate(name="html", field_key="html")],
            initial_items=[{"html": huge_html}, {"html": huge_html}],
        ))
        pid = pool["id"]
        # Decoded transparently to exact original string
        fetched = self.db.get_pool(pid, page=1)
        self.assertEqual(fetched["items"][0]["value"]["html"], huge_html)
        self.assertEqual(fetched["items"][1]["value"]["html"], huge_html)
        # Deduplicated to a single compressed blob file on disk
        blob_stats = self.db._blob_store.stats()
        self.assertEqual(blob_stats["count"], 1)
        self.assertLess(blob_stats["disk_bytes"], len(huge_html.encode("utf-8")) // 5)

    def test_legacy_autoforge_db_migrates_losslessly_to_pools_db(self) -> None:
        self.db.close_pooled_connections()
        legacy_dir = Path(self.enterContext(TemporaryDirectory()))
        legacy_main = legacy_dir / "autoforge.db"
        legacy_key = legacy_dir / ".vault.key"

        # Construct a realistic legacy v1 autoforge.db containing data_pools + data_pool_items + data_fields + claims
        with closing(sqlite3.connect(str(legacy_main))) as conn:
            with conn:
                conn.executescript(
                    """
                    CREATE TABLE data_pools (
                        id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL, description TEXT DEFAULT '',
                        mode TEXT NOT NULL DEFAULT 'consume_once', cycle_cursor INTEGER DEFAULT 0,
                        primary_field_id TEXT DEFAULT '', default_view_id TEXT DEFAULT '',
                        created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                    );
                    CREATE TABLE data_fields (
                        id TEXT PRIMARY KEY, pool_id TEXT NOT NULL, name TEXT NOT NULL, field_key TEXT NOT NULL,
                        field_type TEXT NOT NULL DEFAULT 'text', config_json TEXT NOT NULL DEFAULT '{}',
                        order_index INTEGER NOT NULL DEFAULT 0, is_system INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                    );
                    CREATE TABLE data_pool_items (
                        id TEXT PRIMARY KEY, pool_id TEXT NOT NULL, seq INTEGER NOT NULL,
                        value_json TEXT NOT NULL, raw_text TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'available',
                        consumed_at TEXT, consumed_by_run_id TEXT, created_at TEXT NOT NULL,
                        updated_at TEXT DEFAULT '', last_error TEXT DEFAULT ''
                    );
                    CREATE TABLE data_pool_claims (
                        item_id TEXT PRIMARY KEY, token TEXT UNIQUE, review_id TEXT UNIQUE,
                        run_id TEXT NOT NULL, step_id TEXT NOT NULL, started INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL
                    );
                    """
                )
                conn.execute(
                    "INSERT INTO data_pools VALUES ('pool_legacy', 'LegacyTable', 'desc', 'consume_once', 0, 'fld_1', '', '2026-01-01 10:00:00', '2026-01-01 10:00:00')"
                )
                conn.execute(
                    "INSERT INTO data_fields VALUES ('fld_1', 'pool_legacy', 'SKU', 'sku', 'text', '{}', 0, 0, '2026-01-01 10:00:00', '2026-01-01 10:00:00')"
                )
                conn.execute(
                    "INSERT INTO data_pool_items VALUES ('itm_1', 'pool_legacy', 1, ?, ?, 'available', NULL, NULL, '2026-01-01 10:00:00', '2026-01-01 10:05:00', '')",
                    (json.dumps({"sku": "SKU-A"}), json.dumps({"sku": "SKU-A"})),
                )
                conn.execute(
                    "INSERT INTO data_pool_items VALUES ('itm_2', 'pool_legacy', 2, ?, ?, 'consumed', '2026-01-01 11:00:00', 'run_9', '2026-01-01 10:00:00', '2026-01-01 11:00:00', '')",
                    (json.dumps({"sku": "SKU-B"}), json.dumps({"sku": "SKU-B"})),
                )

        with patch.object(database, "DB_PATH", legacy_main), patch.object(database, "SECRET_KEY_PATH", legacy_key):
            migrated_db = database.Database()
            self.addCleanup(migrated_db.close_pooled_connections)
            pool = migrated_db.get_pool("LegacyTable")
            self.assertIsNotNone(pool)
            self.assertEqual((pool["total_count"], pool["available_count"], pool["consumed_count"]), (2, 1, 1))
            self.assertEqual([it["value"]["sku"] for it in pool["items"]], ["SKU-A", "SKU-B"])
            self.assertEqual(pool["items"][1]["consumed_at"], "2026-01-01 11:00:00")
            self.assertEqual(pool["items"][1]["consumed_by_run_id"], "run_9")
            # Legacy tables dropped from autoforge.db after verification
            with closing(sqlite3.connect(str(legacy_main))) as check:
                names = {r[0] for r in check.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertNotIn("data_pool_items", names)


if __name__ == "__main__":
    unittest.main()
