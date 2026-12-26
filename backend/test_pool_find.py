"""Streaming searches used by workflow steps, scripts and the AI agent."""
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app import database
from app.models import DataFieldCreate, DataPoolCreate
from app.storage import pool_repo


class PoolFindTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        paths = patch.multiple(database, DB_PATH=root / "tables.db", SECRET_KEY_PATH=root / "key")
        paths.start()
        self.addCleanup(paths.stop)
        self.db = database.Database()
        self.addCleanup(self.db.close_pooled_connections)

    def test_first_match_stops_reading_and_preserves_runtime_row(self):
        pool = self.db.create_pool(DataPoolCreate(
            name="customers",
            fields=[DataFieldCreate(name="客户", field_key="customer")],
            initial_items=[{"customer": "Straße"}] + [{"customer": str(i)} for i in range(500)],
        ))
        first = self.db.pop_pool_item(pool["id"])
        read_ids = []

        def count_rows(cursor, values):
            row = sqlite3.Row(cursor, values)
            if "row_uid" in row.keys():
                read_ids.append(row["row_uid"])
            return row

        with self.db._pool_tx() as conn:
            conn.row_factory = count_rows
        found = self.db.find_pool_rows("customers", field_ident="客户", value="STRASSE", limit=1)
        self.assertEqual(read_ids, [first["id"]])
        self.assertEqual(found[0]["runtime_value"].ref("_id"), first["id"])
        self.assertEqual(found[0]["consumed_by_run_id"], "")
        self.assertEqual(found[0]["status"], "consumed")
        self.assertEqual(self.db.find_pool_rows(
            pool["id"], field_ident="customer", value="STRASSE", status="available", limit=1,
        ), [])

    def test_filter_by_field_id_raw_value_and_status_in_sequence_order(self):
        pool = self.db.create_pool(DataPoolCreate(
            name="orders",
            fields=[DataFieldCreate(name="数量", field_key="qty", field_type="number")],
            initial_items=[{"qty": 3}, {"qty": "3"}, {"qty": None}, "legacy", {"qty": 4}],
        ))
        self.db.pop_pool_item(pool["id"])

        def seqs(**kwargs):
            return [row["seq"] for row in self.db.find_pool_rows("orders", **kwargs)]

        self.assertEqual(seqs(field_ident=pool["fields"][0]["id"], value=3), [1, 2])
        self.assertEqual(seqs(field_ident="qty", op="gte", value=3, status="available"), [2, 5])
        self.assertEqual(seqs(field_ident="qty", op="is_empty"), [3, 4])
        self.assertEqual(seqs(field_ident="status", value="consumed"), [1])
        self.assertEqual(seqs(limit=2), [1, 2])

    def test_late_hit_resolves_only_matches_for_raw_fields_and_batches_for_lookups(self):
        teams = self.db.create_pool(DataPoolCreate(name="teams", initial_items=[{"name": "西区"}]))
        assignments = self.db.create_pool(DataPoolCreate(
            name="assignments",
            fields=[
                DataFieldCreate(name="code"),
                DataFieldCreate(name="team", field_type="link", create_reverse=False,
                                config={"target_pool_id": teams["id"], "allow_multiple": False}),
            ],
            initial_items=[{"code": str(i)} for i in range(300)] +
                          [{"code": "target", "team": [teams["items"][0]["id"]]}],
        ))
        link = next(f for f in assignments["fields"] if f["field_key"] == "team")
        lookup = self.db.create_pool_field(assignments["id"], DataFieldCreate(
            name="region", field_type="lookup",
            config={"link_field_id": link["id"], "target_field_id": teams["fields"][0]["id"]},
        ))
        with patch.object(pool_repo, "resolve_pool_rows", wraps=pool_repo.resolve_pool_rows) as resolve:
            row, = self.db.find_pool_rows("assignments", field_ident="code", value="target", limit=1)
            self.assertEqual(row["resolved"]["region"], "西区")
            self.assertEqual([len(call.args[2]) for call in resolve.call_args_list], [1])
            resolve.reset_mock()
            result, = self.db.find_pool_rows("assignments", field_ident=lookup["id"], value="西区", limit=1)
            self.assertEqual(result, row)
            sizes = [len(call.args[2]) for call in resolve.call_args_list]
            self.assertEqual(sum(sizes), 301)
            self.assertLessEqual(max(sizes), 128)
        self.assertEqual(self.db.find_pool_rows("assignments", field_ident="team", value="西区"), [row])

    def test_existing_database_gains_ordered_index_without_rewriting_rows(self):
        from app.storage.pool_engine import ensure_pool_physical_table, pool_table_name
        pool = self.db.create_pool(DataPoolCreate(name="existing", initial_items=["sample"]))
        pid = pool["id"]
        tbl = pool_table_name(pid)
        idx_avail = f"idx_{pid}_avail"
        with self.db._pool_tx() as conn:
            plan = conn.execute(
                f"EXPLAIN QUERY PLAN SELECT * FROM {tbl} WHERE status = 0 ORDER BY rid ASC LIMIT 1"
            ).fetchall()
            self.assertTrue(any(idx_avail in row["detail"] for row in plan))
            ensure_pool_physical_table(conn, pid)
        row, = self.db.find_pool_rows("existing")
        self.assertEqual(row["id"], pool["items"][0]["id"])
        self.assertEqual(row["runtime_value"], "sample")
