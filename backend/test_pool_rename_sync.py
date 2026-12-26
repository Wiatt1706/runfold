"""Unit tests for Phase 1: immutable pool_id binding and cascade rename synchronization."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from unittest.mock import Mock, patch

from app.core.pool_bindings import pool_bindings
from app.core.runner import WorkflowRunner
from app.core.script_sdk import ExecutionContext
from app.database import Database
from app.models import DataPoolCreate, DataPoolUpdate, WorkflowCreate, WorkflowSettings, WorkflowStep


class TestPoolRenameSync(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._prev_data_dir = os.environ.get("AUTOFORGE_DATA_DIR")
        os.environ["AUTOFORGE_DATA_DIR"] = self._tmp.name
        import app.config as cfg
        import app.database as db_mod
        import app.core.script_sdk as sdk_mod

        self._orig_db_path = cfg.DB_PATH
        self._orig_db_mod_path = db_mod.DB_PATH
        self._orig_key_path = cfg.SECRET_KEY_PATH
        self._orig_db_mod_key = db_mod.SECRET_KEY_PATH
        self._orig_sdk_db = sdk_mod.db

        new_db_path = Path(self._tmp.name) / "autoforge.db"
        new_key_path = Path(self._tmp.name) / ".vault.key"
        cfg.DB_PATH = new_db_path
        db_mod.DB_PATH = new_db_path
        cfg.SECRET_KEY_PATH = new_key_path
        db_mod.SECRET_KEY_PATH = new_key_path

        self.db = Database()
        sdk_mod.db = self.db

    def tearDown(self) -> None:
        import app.config as cfg
        import app.database as db_mod
        import app.core.script_sdk as sdk_mod

        self.db.close_pooled_connections()
        cfg.DB_PATH = self._orig_db_path
        db_mod.DB_PATH = self._orig_db_mod_path
        cfg.SECRET_KEY_PATH = self._orig_key_path
        db_mod.SECRET_KEY_PATH = self._orig_db_mod_key
        sdk_mod.db = self._orig_sdk_db
        if self._prev_data_dir is None:
            os.environ.pop("AUTOFORGE_DATA_DIR", None)
        else:
            os.environ["AUTOFORGE_DATA_DIR"] = self._prev_data_dir
        self._tmp.cleanup()

    def test_rename_cascades_to_structured_steps_and_script_mirror(self) -> None:
        pool = self.db.create_pool(DataPoolCreate(name="OldOrders", initial_items=["A-001", "A-002"]))
        wf = self.db.create_workflow(WorkflowCreate(
            name="OrderFlow",
            mode="steps",
            script_code="ctx.vars['item'] = ctx.pool.pop('OldOrders')",
            steps=[
                WorkflowStep(
                    type="loop",
                    name="Loop orders",
                    params={"loop_mode": "data_pool", "pool_name": "OldOrders", "item_var": "row"},
                    children=[
                        WorkflowStep(type="pool_update", name="Mark done", params={"pool_name": "OldOrders", "status": "consumed"}),
                    ],
                ),
                WorkflowStep(type="pool_find", name="Find order", params={"pool_name": "OldOrders", "field_key": "code", "value": "A-001"}),
                WorkflowStep(type="python_script", name="Custom check", params={"code": "ctx.pool.remaining('OldOrders')"}),
            ],
        ))

        # Before rename: structured_refs vs script_refs are cleanly separated
        bindings = pool_bindings(self.db.list_workflows())
        self.assertEqual(len(bindings), 1)
        self.assertEqual(bindings[0]["structured_refs"], ["OldOrders"])
        self.assertEqual(bindings[0]["script_refs"], ["OldOrders"])

        # Rename the pool -> structured steps auto-update & record pool_id
        updated = self.db.update_pool(pool["id"], DataPoolUpdate(name="NewOrders"), summary=True)
        self.assertIsNotNone(updated)
        self.assertEqual(updated["name"], "NewOrders")
        self.assertEqual(updated.get("synced_workflows"), 1)

        reloaded = self.db.get_workflow(wf.id)
        self.assertIsNotNone(reloaded)
        loop_step = reloaded.steps[0]
        self.assertEqual(loop_step.params["pool_id"], pool["id"])
        self.assertEqual(loop_step.params["pool_name"], "NewOrders")
        self.assertEqual(loop_step.children[0].params["pool_id"], pool["id"])
        self.assertEqual(loop_step.children[0].params["pool_name"], "NewOrders")
        self.assertEqual(reloaded.steps[1].params["pool_id"], pool["id"])
        self.assertEqual(reloaded.steps[1].params["pool_name"], "NewOrders")
        # Generated script mirror updated, custom python_script step untouched
        self.assertIn("NewOrders", reloaded.script_code)
        self.assertEqual(reloaded.steps[2].params["code"], "ctx.pool.remaining('OldOrders')")

        # Second rename works via pool_id too
        updated2 = self.db.update_pool(pool["id"], DataPoolUpdate(name="FinalOrders"), summary=True)
        self.assertEqual(updated2.get("synced_workflows"), 1)
        reloaded2 = self.db.get_workflow(wf.id)
        self.assertEqual(reloaded2.steps[0].params["pool_name"], "FinalOrders")
        self.assertEqual(reloaded2.steps[0].params["pool_id"], pool["id"])

    def test_step_executor_resolves_by_pool_id_even_with_stale_pool_name(self) -> None:
        pool = self.db.create_pool(DataPoolCreate(name="RenamedPool", initial_items=["hello-world"]))
        step = WorkflowStep(
            type="pool_pop",
            name="Pop by ID",
            params={"pool_id": pool["id"], "pool_name": "StaleOldName", "save_to": "picked"},
        )
        ctx = ExecutionContext("run_test_id", {}, {}, Mock(), Mock(), Mock(), Mock(), Mock(), Mock(), Mock())
        ctx.sleep = Mock()
        logs: list[str] = []
        with patch("app.core.runner.db", self.db), patch("app.core.step_executor.db", self.db), patch("app.core.script_sdk.db", self.db):
            WorkflowRunner()._run_steps_list([step], ctx, WorkflowSettings(default_delay_ms=0), None, lambda msg, *_: logs.append(msg))
        self.assertEqual(ctx.vars["picked"], "hello-world")
        self.assertTrue(any("RenamedPool" in m for m in logs))


if __name__ == "__main__":
    unittest.main()
