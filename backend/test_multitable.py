"""Tests for multidimensional tables: typed fields, cross-table links, lookup/rollup, secret_ref, views & workflow steps."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import database
from app.api import pools as pools_api
from app.core.code_sync import python_to_steps, steps_to_python
from app.core.runner import WorkflowRunner
from app.core.script_sdk import ExecutionContext
from app.models import (
    DataFieldCreate,
    DataPoolCreate,
    DataViewCreate,
    ViewFilterRule,
    ViewSortRule,
    WorkflowSettings,
    WorkflowStep,
)


class MultiTableTests(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(database, "DB_PATH", tmp / "multi.db"))
        self.enterContext(patch.object(database, "SECRET_KEY_PATH", tmp / "key"))
        connect = database.Database._connect

        def tracked_connect(db_obj):
            conn = connect(db_obj)
            self.addCleanup(conn.close)
            return conn

        self.enterContext(patch.object(database.Database, "_connect", tracked_connect))
        self.db = database.Database()
        for module in ("runner", "step_executor", "script_sdk"):
            self.enterContext(patch(f"app.core.{module}.db", self.db))
        self.ctx = ExecutionContext("run_mt", {}, {}, Mock(), Mock(), Mock(), Mock(), Mock(), Mock(), Mock())
        self.ctx.sleep = Mock()

    def execute(self, *steps):
        logs = []

        def log(message, *_):
            logs.append(message)

        WorkflowRunner()._run_steps_list(list(steps), self.ctx, WorkflowSettings(default_delay_ms=0), None, log)
        return logs

    def test_cross_table_links_lookup_rollup_secret_and_traversal(self):
        self.db.upsert_variable("acc_pwd_1", "S3cr3t!Pass", is_secret=True)
        _, secrets_map = self.db.get_all_vars_and_secrets()
        self.ctx.secrets = secrets_map

        proxies = self.db.create_pool(
            DataPoolCreate(
                name="proxies",
                mode="cycle",
                fields=[
                    DataFieldCreate(name="标签", field_type="text"),
                    DataFieldCreate(name="ip", field_type="text"),
                    DataFieldCreate(name="latency", field_type="number"),
                ],
                initial_items=[
                    {"标签": "US-1", "ip": "198.51.100.1", "latency": 120},
                    {"标签": "JP-2", "ip": "203.0.113.2", "latency": 80},
                ],
            )
        )
        p1_id = proxies["items"][0]["id"]
        p2_id = proxies["items"][1]["id"]

        accounts = self.db.create_pool(
            DataPoolCreate(
                name="accounts",
                mode="consume_once",
                fields=[
                    DataFieldCreate(name="username", field_type="text"),
                    DataFieldCreate(name="password", field_type="secret_ref"),
                    DataFieldCreate(
                        name="proxy",
                        field_type="link",
                        config={"target_pool_id": proxies["id"], "allow_multiple": False},
                    ),
                ],
            )
        )
        link_fid = next(f["id"] for f in accounts["fields"] if f["field_key"] == "proxy")
        ip_fid = next(f["id"] for f in proxies["fields"] if f["field_key"] == "ip")
        self.db.create_pool_field(
            accounts["id"],
            DataFieldCreate(
                name="proxy_ip",
                field_type="lookup",
                config={"link_field_id": link_fid, "target_field_id": ip_fid},
            ),
        )
        # Symmetric reverse link was auto-created on proxies
        proxies_after = self.db.get_pool(proxies["id"])
        rev_link = next(f for f in proxies_after["fields"] if f["field_type"] == "link")
        self.db.create_pool_field(
            proxies["id"],
            DataFieldCreate(
                name="bound_count",
                field_type="rollup",
                config={"link_field_id": rev_link["id"], "agg": "count"},
            ),
        )

        acc1 = self.db.create_pool_row(
            accounts["id"],
            {"username": "alice", "password": "acc_pwd_1", "proxy": [p1_id]},
        )
        # API response masks secret_ref and resolves lookup & link label
        self.assertEqual(acc1["resolved"]["proxy"][0]["label"], "US-1")
        self.assertEqual(acc1["resolved"]["proxy_ip"], "198.51.100.1")
        self.assertEqual(acc1["resolved"]["password"]["masked"], "••••••••")

        # Rollup on proxies shows 1 bound account
        proxies_now = self.db.get_pool(proxies["id"])
        self.assertEqual(proxies_now["items"][0]["resolved"]["bound_count"], 1)
        self.assertEqual(proxies_now["items"][1]["resolved"]["bound_count"], 0)

        # Updating proxy IP automatically updates account lookup & runtime traversal
        self.db.patch_pool_row(proxies["id"], p1_id, cells={"ip": "198.51.100.99"})
        acc_refreshed = self.db.get_pool(accounts["id"])
        self.assertEqual(acc_refreshed["items"][0]["resolved"]["proxy_ip"], "198.51.100.99")

        # 3rd table tasks linking to accounts -> 2-hop traversal {{row.account.proxy.ip}} & secret decryption
        tasks = self.db.create_pool(
            DataPoolCreate(
                name="tasks",
                fields=[
                    DataFieldCreate(name="keyword", field_type="text"),
                    DataFieldCreate(
                        name="account",
                        field_type="link",
                        config={"target_pool_id": accounts["id"], "allow_multiple": False},
                    ),
                    DataFieldCreate(name="result", field_type="text"),
                ],
            )
        )
        self.db.create_pool_row(tasks["id"], {"keyword": "GPU", "account": [acc1["id"]], "result": ""})

        # Run workflow: loop tasks -> log 2-hop proxy IP & decrypted password -> pool_update result
        loop_step = WorkflowStep(
            type="loop",
            params={"loop_mode": "data_pool", "pool_name": "tasks", "item_var": "row", "on_item_error": "fail"},
            children=[
                WorkflowStep(
                    type="log_message",
                    params={"message": "OUT {{row.keyword}}|{{row.account.username}}|{{row.account.proxy.ip}}|{{row.account.password}}"},
                ),
                WorkflowStep(
                    type="pool_update",
                    params={"pool_name": "tasks", "cells": {"result": "done:{{row.account.proxy.ip}}"}},
                ),
            ],
        )
        logs = self.execute(loop_step)
        self.assertTrue(any("OUT GPU|alice|198.51.100.99|S3cr3t!Pass" in m for m in logs), logs)
        updated_task = self.db.get_pool(tasks["id"])["items"][0]
        self.assertEqual(updated_task["value"]["result"], "done:198.51.100.99")

        # Cascade deletion: deleting proxy p1 removes links cleanly
        self.db.delete_pool_items(proxies["id"], [p1_id])
        acc_after_del = self.db.get_pool(accounts["id"])["items"][0]
        self.assertEqual(acc_after_del["resolved"]["proxy"], [])
        self.assertIsNone(acc_after_del["resolved"]["proxy_ip"])

    def test_circular_link_guard_does_not_infinite_loop(self):
        t = self.db.create_pool(DataPoolCreate(name="nodes", fields=[DataFieldCreate(name="label", field_type="text")]))
        self.db.create_pool_field(
            t["id"],
            DataFieldCreate(name="next", field_type="link", config={"target_pool_id": t["id"], "allow_multiple": False}, create_reverse=False),
        )
        r1 = self.db.create_pool_row(t["id"], {"label": "A"})
        r2 = self.db.create_pool_row(t["id"], {"label": "B", "next": [r1["id"]]})
        self.db.patch_pool_row(t["id"], r1["id"], cells={"next": [r2["id"]]})
        popped = self.db.pop_pool_item(t["id"])
        self.ctx.vars["n"] = popped["value"]
        from app.core.run_context import render_template

        self.assertEqual(render_template("{{n.next.label}}", self.ctx.vars, {}), "B")
        self.assertEqual(render_template("{{n.next.next.label}}", self.ctx.vars, {}), "A")
        self.assertEqual(render_template("{{n.next.next.next.label}}", self.ctx.vars, {}), "")

    def test_views_pool_find_upsert_and_code_sync_roundtrip(self):
        tbl = self.db.create_pool(
            DataPoolCreate(
                name="pipeline",
                fields=[
                    DataFieldCreate(name="sku", field_type="text"),
                    DataFieldCreate(name="stage", field_type="text"),
                    DataFieldCreate(name="score", field_type="number"),
                ],
                initial_items=[
                    {"sku": "SKU-1", "stage": "skip", "score": 10},
                    {"sku": "SKU-2", "stage": "ready", "score": 90},
                    {"sku": "SKU-3", "stage": "ready", "score": 50},
                ],
            )
        )
        view = self.db.create_pool_view(
            tbl["id"],
            DataViewCreate(
                name="ReadyOnly",
                filters=[ViewFilterRule(field="stage", op="eq", value="ready")],
                sorts=[ViewSortRule(field="score", direction="desc")],
            ),
        )
        filtered = self.db.get_pool(tbl["id"], view_id=view["id"])
        self.assertEqual([it["value"]["sku"] for it in filtered["items"]], ["SKU-2", "SKU-3"])

        # Step execution using view_id + pool_find Upsert
        steps = [
            WorkflowStep(
                type="loop",
                params={"loop_mode": "data_pool", "pool_name": "pipeline", "view_id": view["id"], "item_var": "row", "on_item_error": "fail"},
                children=[
                    WorkflowStep(type="log_message", params={"message": "VIEW {{row.sku}}"}),
                ],
            ),
            WorkflowStep(
                type="pool_find",
                params={"pool_name": "pipeline", "field_key": "sku", "op": "eq", "value": "SKU-99", "save_to": "found", "create_if_missing": True},
            ),
            WorkflowStep(
                type="pool_update",
                params={"pool_name": "pipeline", "row_id": "{{found_id}}", "cells": {"stage": "created"}},
            ),
        ]
        logs = self.execute(*steps)
        view_logs = [m for m in logs if m.startswith("VIEW ")]
        self.assertEqual(view_logs, ["VIEW SKU-2", "VIEW SKU-3"])
        sku99 = self.db.find_pool_rows("pipeline", field_ident="sku", value="SKU-99")
        self.assertEqual(len(sku99), 1)
        self.assertEqual(sku99[0]["value"]["stage"], "created")

        # Code sync roundtrip for pool_update, pool_find, loop(view_id)
        py = steps_to_python(steps)
        ok, parsed, err, _ = python_to_steps(py, steps)
        self.assertTrue(ok, err)
        self.assertEqual(parsed[0].params.get("view_id"), view["id"])
        self.assertEqual(parsed[1].type, "pool_find")
        self.assertEqual(parsed[2].type, "pool_update")

    def test_api_routes_and_starter_template(self):
        app = FastAPI()
        app.include_router(pools_api.router)
        with patch.object(pools_api, "db", self.db), TestClient(app) as client:
            res = client.post("/api/pools/templates/account_proxy")
            self.assertEqual(res.status_code, 200, res.text)
            data = res.json()
            acc = client.get(f"/api/pools/{data['primary_id']}").json()
            self.assertEqual(acc["total_count"], 2)
            self.assertTrue(any(f["field_type"] == "lookup" for f in acc["fields"]))
            self.assertTrue(acc["items"][0]["resolved"]["代理IP"])

            opts = client.get(f"/api/pools/{data['created'][0]}/link-options").json()
            self.assertEqual(len(opts), 2)
            preview_url = f"/api/pools/{data['primary_id']}/preview-links"
            preview = client.post(preview_url, json={"绑定代理": [opts[1]["id"]]}).json()
            self.assertEqual(preview["代理IP"], "203.0.113.22")
            self.assertEqual(preview["绑定代理"][0]["label"], opts[1]["label"])
            invalid = client.post(preview_url, json={"绑定代理": [acc["items"][0]["id"]]}).json()
            self.assertEqual(invalid["绑定代理"], [])
            self.assertIsNone(invalid["代理IP"])
            self.assertEqual(client.get(f"/api/pools/{data['primary_id']}").json()["items"], acc["items"])

    def test_link_options_paginate_and_search_beyond_first_300(self):
        pid = self.db.create_pool(DataPoolCreate(name="Targets", initial_items=[
            f"Customer {n}" for n in range(1, 351)
        ]))["id"]
        page = self.db.get_link_options(pid, offset=40)
        self.assertEqual([r["seq"] for r in page], list(range(41, 81)))
        self.assertEqual(self.db.get_link_options(pid, "customer 345")[0]["seq"], 345)
        self.assertEqual(self.db.get_link_options(pid, "#345")[0]["seq"], 345)
