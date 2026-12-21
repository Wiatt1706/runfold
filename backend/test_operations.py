from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi import HTTPException

from app.api.pools import preview_import
from app.api.schedules import create_schedule, update_schedule
from app.core.approval_engine import ApprovalManager
from app.core.scheduler import cron_trigger
from app.database import Database
from app.models import ApprovalResolveRequest, DataPoolCreate, ScheduleCreate, ScheduleUpdate, WorkflowCreate


class TemporaryDB(Database):
    @contextmanager
    def _connect(self):
        with closing(super()._connect()) as conn, conn:
            yield conn


class OperationsTests(TestCase):
    def test_grid_sort_precedes_paging_without_changing_consumption_order(self):
        with TemporaryDirectory() as tmp, patch('app.database.DB_PATH', Path(tmp)/'test.db'):
            db = TemporaryDB()
            rows = [{"数量": n, "customer.city": "Paris" if n % 2 else "Bern"} for n in range(55)]
            pool = db.create_pool(DataPoolCreate(name="orders", initial_items=rows + ["extra"]))
            qty, city = pool["fields"]
            pid = pool["id"]
            second = db.get_pool(pid, page=2, sort_field=qty["id"], direction="desc")
            self.assertEqual([r["seq"] for r in second["items"]], [5, 4, 3, 2, 1, 56])
            first = db.get_pool(pid, page=1, sort_field=city["id"], direction="desc")
            self.assertEqual(first["items"][0]["seq"], 2)
            matches = db.get_pool(pid, page=1, query="Paris", sort_field=qty["id"], direction="desc")
            self.assertEqual(matches["items"][0]["seq"], 54)
            self.assertEqual(db.pop_pool_item(pid, "job")["id"], pool["items"][0]["id"])

    def test_pool_pages_and_scoped_delete(self):
        with TemporaryDirectory() as tmp, patch('app.database.DB_PATH', Path(tmp)/'test.db'):
            db = TemporaryDB()
            pool = db.create_pool(DataPoolCreate(name="orders", initial_items=["Café_50%"] + list(range(52))))
            pid = pool["id"]
            other = db.create_pool(DataPoolCreate(name="other", initial_items=["keep"]))["items"][0]
            taken = db.pop_pool_item(pid, "Job_1")
            first = db.get_pool(pid, page=1)
            self.assertEqual((first["matches"], first["pages"], len(first["items"])), (53, 2, 50))
            self.assertEqual(db.get_pool(pid, page=999)["items"][-1]["id"], taken["id"])
            self.assertEqual(db.get_pool(pid, page=2, status="available")["matches"], 52)
            for query in ["CAFÉ_50%", "job_1", "%"]:
                page = db.get_pool(pid, page=3, status="consumed", query=query)
                self.assertEqual((page["matches"], page["page"]), (1, 1))
                self.assertEqual(db.get_pool(pid, page=1, status="available", query=query)["matches"], 0)
            with self.assertRaises(ValueError):
                db.delete_pool_items(pid, [taken["id"], other["id"]])
            self.assertEqual(len(db.get_pool(pid)["items"]), 53)
            db.delete_pool_items(pid, [item["id"] for item in first["items"]])
            self.assertEqual(db.get_pool(pid, page=2)["page"], 1)
            self.assertEqual(db.get_pool("other")["total_count"], 1)

    def test_pool_edit_keeps_order_and_rejects_stale_or_consumed_records(self):
        with TemporaryDirectory() as tmp, patch('app.database.DB_PATH', Path(tmp)/'test.db'):
            db = TemporaryDB()
            pool = db.create_pool(DataPoolCreate(name="input", initial_items=["one", "two"]))
            pid, first = pool["id"], pool["items"][0]["id"]
            self.assertTrue(db.edit_pool_item(pid, first, "one", {"value": "changed"}))
            self.assertFalse(db.edit_pool_item(pid, first, "one", "stale edit"))
            taken = db.pop_pool_item(pid, "run")
            self.assertEqual((taken["id"], taken["value"]), (first, {"value": "changed"}))
            self.assertFalse(db.edit_pool_item(pid, first, taken["raw_text"], "used"))
            self.assertEqual(db.pop_pool_item(pid)["value"], "two")

    def test_weekdays(self):
        for expr, day in [('0 9 * * 1-5', 14), ('0 9 * * 0', 13), ('0 9 * * 7', 13), ('0 9 * * mon', 14)]:
            trigger = cron_trigger(expr)
            now = datetime(2026, 12, 12, tzinfo=trigger.timezone)
            self.assertEqual(trigger.get_next_fire_time(None, now).day, day)
        trigger = cron_trigger('*/5 * * * * *')
        now = datetime(2026, 12, 12, second=2, tzinfo=trigger.timezone)
        self.assertEqual(trigger.get_next_fire_time(None, now).second, 5)

    def test_csv(self):
        self.assertEqual(preview_import('\ufeffid,city\n001,"Paris, FR"\n002,"A\nB"', True),
                         [{'id': '001', 'city': 'Paris, FR'}, {'id': '002', 'city': 'A\nB'}])
        for text in ('a,a\nx,y', 'a,b\nx', 'a,\nx,y', 'a\n"x'):
            with self.assertRaises(HTTPException):
                preview_import(text, True)

    def test_schedule_validation(self):
        with TemporaryDirectory() as tmp, patch('app.database.DB_PATH', Path(tmp)/'test.db'):
            db = TemporaryDB()
            with patch('app.api.schedules.db', db):
                wf = db.create_workflow(WorkflowCreate(name='test'))
                s = create_schedule(ScheduleCreate(name='test', workflow_id=wf.id))
                for change in (dict(cron_expr='wrong'), dict(trigger_type='interval', interval_seconds=1),
                               dict(trigger_type='once', run_at='2001-01-01T01:00')):
                    with self.assertRaises(HTTPException):
                        update_schedule(s.id, ScheduleUpdate(**change))
                self.assertEqual(db.get_schedule(s.id).trigger_type, 'cron')
                self.assertFalse(update_schedule(s.id, ScheduleUpdate(enabled=False)).enabled)

    def test_simultaneous_approval(self):
        with TemporaryDirectory() as tmp, patch('app.database.DB_PATH', Path(tmp)/'test.db'):
            db = TemporaryDB()
            manager = ApprovalManager()
            key = db.create_approval('test', 'wf', 'test', 'test')['id']
            with patch('app.core.approval_engine.db', db), ThreadPoolExecutor(2) as executor:
                def answer(ok):
                    return manager.resolve_approval(key, ApprovalResolveRequest(approved=ok))['status']
                self.assertEqual(set(executor.map(answer, [True, False])), {db.get_approval(key)['status']})
