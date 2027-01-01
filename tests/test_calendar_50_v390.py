"""Regression tests for the 50 Unified Calendar & Productivity Hub Upgrades (v3.9.0)."""
from __future__ import annotations

import os
import pathlib
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT_DIR not in sys.path:
    sys.path.insert(0, _ROOT_DIR)
os.environ["TURSO_DATABASE_URL"] = ""
os.environ["TURSO_AUTH_TOKEN"] = ""
os.environ["SKIP_INITIAL_SEED"] = "1"

from contextlib import ExitStack
from fastapi.testclient import TestClient

import app.cloud_persistence as cloud_mod
import app.database as db_mod
import app.main as main_mod
from app.ai import ai_tools as ai_tools_mod
from app.migrations.runner import MIGRATIONS
from app.routers import calendar as cal_mod
from app.routers import finance_accounts as fin_acc_mod
from app.routers import finance_extras as fin_ext_mod
from app.routers import hust_academic as hust_mod
from app.routers import planner as planner_mod


def _make_isolated_db(tmp_dir: str) -> str:
    db_path = os.path.join(tmp_dir, "cal_v390.db")
    orig_db = db_mod.DB_PATH
    try:
        db_mod.DB_PATH = db_path
        db_mod.init_db()
    finally:
        db_mod.DB_PATH = orig_db
    return db_path


def _connect_factory(db_path: str):
    def _connect():
        c = sqlite3.connect(db_path, check_same_thread=False)
        c.row_factory = sqlite3.Row
        return c

    return _connect


class TestCalendar50V390(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = _make_isolated_db(self._tmp.name)
        self._conn_fn = _connect_factory(self.db_path)

    def tearDown(self):
        import gc

        main_mod.cache_invalidate()
        gc.collect()
        self._tmp.cleanup()

    def _patched_client(self):
        return TestClient(main_mod.app)

    def test_00_version_and_migration_v13_contracts(self):
        version = (pathlib.Path(_ROOT_DIR) / "VERSION").read_text(encoding="utf-8").strip()
        self.assertRegex(version, r"^3\.\d+\.\d+$")
        index_html = (pathlib.Path(_ROOT_DIR) / "static" / "index.html").read_text(encoding="utf-8")
        sw_js = (pathlib.Path(_ROOT_DIR) / "static" / "sw.js").read_text(encoding="utf-8")
        self.assertIn(f"SW_VERSION = 'lifehub-v{version}'", sw_js)
        self.assertIn(f"/static/css/style.css?v={version}", index_html)

        self.assertEqual(db_mod.CURRENT_SCHEMA_VERSION, MIGRATIONS[-1][0])
        self.assertIn("2027-01-01-v13", [m[0] for m in MIGRATIONS])

        conn = self._conn_fn()
        try:
            cal_cols = {r[1] for r in conn.execute("PRAGMA table_info(calendar_events)").fetchall()}
            for col in ("end_date", "rrule", "recurrence_until", "exdates", "color", "deleted_at", "series_id"):
                self.assertIn(col, cal_cols)
            todo_cols = {r[1] for r in conn.execute("PRAGMA table_info(todos)").fetchall()}
            for col in ("start_time", "duration_min", "calendar_event_id"):
                self.assertIn(col, todo_cols)
        finally:
            conn.close()

    def _enter_offline_patches(self, stack: ExitStack) -> None:
        for mod in (db_mod, main_mod, cal_mod, hust_mod, planner_mod, fin_acc_mod, fin_ext_mod):
            if hasattr(mod, "get_db_connection"):
                stack.enter_context(patch.object(mod, "get_db_connection", side_effect=self._conn_fn))
            if hasattr(mod, "schedule_cloud_backup"):
                stack.enter_context(patch.object(mod, "schedule_cloud_backup", lambda *a, **kw: None))
            if hasattr(mod, "trigger_background_sync"):
                stack.enter_context(patch.object(mod, "trigger_background_sync", lambda *a, **kw: None))
        if hasattr(cal_mod, "_call_gworkspace"):
            stack.enter_context(patch.object(cal_mod, "_call_gworkspace", return_value={"ok": False, "error": "mocked"}))
        if hasattr(cloud_mod, "schedule_cloud_backup"):
            stack.enter_context(patch.object(cloud_mod, "schedule_cloud_backup", lambda *a, **kw: None))
        stack.enter_context(
            patch.dict(
                os.environ,
                {"APP_PIN": "", "GWORKSPACE_WEBHOOK_URL": "", "GITHUB_TOKEN": "", "CLOUD_SYNC_URL": ""},
                clear=False,
            )
        )

    def test_01_rrule_multiday_range_year_density_and_conflicts_free_slots(self):
        client = self._patched_client()
        with ExitStack() as stack:
            self._enter_offline_patches(stack)
            # Create a recurring weekly event
            r1 = client.post(
                "/api/calendar/events",
                json={
                    "title": "Weekly Standup",
                    "date": "2027-01-04",
                    "start_time": "09:00",
                    "end_time": "10:00",
                    "rrule": "FREQ=WEEKLY;COUNT=3",
                    "color": "#526F5D",
                },
            )
            self.assertEqual(r1.status_code, 200, r1.text)
            ev1_id = r1.json().get("id") or (r1.json().get("event") or {}).get("id")
            self.assertTrue(ev1_id)

            # Create overlapping event -> conflicts reported
            r2 = client.post(
                "/api/calendar/events",
                json={
                    "title": "Overlap Meeting",
                    "date": "2027-01-04",
                    "start_time": "09:30",
                    "end_time": "10:30",
                },
            )
            self.assertEqual(r2.status_code, 200, r2.text)
            self.assertTrue(len(r2.json().get("conflicts") or []) >= 1)

            # Create multi-day event
            r3 = client.post(
                "/api/calendar/events",
                json={
                    "title": "Hackathon",
                    "date": "2027-01-10",
                    "end_date": "2027-01-12",
                    "all_day": True,
                },
            )
            self.assertEqual(r3.status_code, 200, r3.text)

            # Range API expands RRULE + multi-day
            r_range = client.get("/api/calendar/range?start=2027-01-01&end=2027-01-31")
            self.assertEqual(r_range.status_code, 200, r_range.text)
            events = r_range.json().get("events") or []
            standups = [e for e in events if e.get("title") == "Weekly Standup"]
            self.assertGreaterEqual(len(standups), 3)

            # Year density API
            r_year = client.get("/api/calendar/year-density?year=2027")
            self.assertEqual(r_year.status_code, 200, r_year.text)
            self.assertIn("2027-01-04", str(r_year.json()))

            # Free slots API
            r_free = client.get("/api/calendar/free-slots?date=2027-01-04&min_minutes=30")
            self.assertEqual(r_free.status_code, 200, r_free.text)
            self.assertTrue(len(r_free.json().get("slots") or []) >= 1)

    def test_02_ics_export_import_soft_delete_restore_move_search_quickadd_reflect(self):
        client = self._patched_client()
        with ExitStack() as stack:
            self._enter_offline_patches(stack)
            # Quick-add NL event
            r_qa = client.post(
                "/api/calendar/quick-add",
                json={"text": "Họp nhóm 14:00-15:30 2027-01-06 tại D9", "create": True},
            )
            self.assertEqual(r_qa.status_code, 200, r_qa.text)
            ev_id = (r_qa.json().get("event") or {}).get("id") or r_qa.json().get("id")
            self.assertTrue(ev_id)

            # Search API
            r_search = client.get("/api/calendar/search?q=Họp")
            self.assertEqual(r_search.status_code, 200, r_search.text)
            self.assertGreaterEqual(len(r_search.json().get("items") or []), 1)

            # Move single event
            r_move = client.patch(
                f"/api/calendar/events/{ev_id}/move",
                json={"date": "2027-01-07", "start_time": "15:00", "end_time": "16:30"},
            )
            self.assertEqual(r_move.status_code, 200, r_move.text)

            # Batch move
            r_bm = client.post(
                "/api/calendar/events/batch-move",
                json={"event_ids": [ev_id], "delta_days": 1},
            )
            self.assertEqual(r_bm.status_code, 200, r_bm.text)

            # Reflect on event
            r_ref = client.post(
                f"/api/calendar/events/{ev_id}/reflect",
                json={"note": "Hoàn thành phân công slide", "create_todo_title": "Nộp slide nhóm"},
            )
            self.assertEqual(r_ref.status_code, 200, r_ref.text)

            # Export ICS & re-import ICS
            r_exp = client.get("/api/calendar/export.ics")
            self.assertEqual(r_exp.status_code, 200)
            self.assertIn("BEGIN:VCALENDAR", r_exp.text)
            r_imp = client.post(
                "/api/calendar/import.ics",
                files={"file": ("cal.ics", r_exp.text.encode("utf-8"), "text/calendar")},
            )
            self.assertEqual(r_imp.status_code, 200, r_imp.text)

            # Soft-delete & restore
            r_del = client.delete(f"/api/calendar/events/{ev_id}")
            self.assertEqual(r_del.status_code, 200, r_del.text)
            r_rest = client.post(f"/api/calendar/events/{ev_id}/restore")
            self.assertEqual(r_rest.status_code, 200, r_rest.text)

    def test_03_todos_timeblock_bulk_subtasks_recurrence_and_habit_freeze(self):
        client = self._patched_client()
        with ExitStack() as stack:
            self._enter_offline_patches(stack)
            # Create recurring weekday todo
            r_t1 = client.post(
                "/api/todos",
                json={"title": "Review PRs", "due_date": "2027-01-04", "priority": "high", "recurrence": "weekdays"},
            )
            self.assertEqual(r_t1.status_code, 200, r_t1.text)
            t1_id = r_t1.json()["id"]

            # Add subtask and verify subtask_count on GET /api/todos
            r_sub = client.post(f"/api/todos/{t1_id}/subtasks", json={"title": "Check CI"})
            self.assertEqual(r_sub.status_code, 200, r_sub.text)
            r_list = client.get("/api/todos")
            self.assertEqual(r_list.status_code, 200)
            t1_row = next(t for t in r_list.json() if t["id"] == t1_id)
            self.assertEqual(t1_row.get("subtask_count"), 1)
            self.assertEqual(t1_row.get("subtask_done_count"), 0)

            # Time-block todo onto calendar
            r_tb = client.post(
                f"/api/todos/{t1_id}/timeblock",
                json={"date": "2027-01-04", "start_time": "10:00", "duration_min": 45},
            )
            self.assertEqual(r_tb.status_code, 200, r_tb.text)

            # Bulk complete
            r_bulk = client.post("/api/todos/bulk", json={"ids": [t1_id], "action": "complete"})
            self.assertEqual(r_bulk.status_code, 200, r_bulk.text)

            # Habit freeze (status=2)
            r_hab = client.post("/api/habits", json={"name": "Morning Run", "target_days": 5})
            self.assertEqual(r_hab.status_code, 200, r_hab.text)
            hab_id = r_hab.json()["id"]
            r_frz = client.post(f"/api/habits/{hab_id}/toggle", json={"date": "2027-01-04", "status": 2})
            self.assertEqual(r_frz.status_code, 200, r_frz.text)

    def test_04_hust_exam_put_and_plan_task_time_blocks(self):
        client = self._patched_client()
        with ExitStack() as stack:
            self._enter_offline_patches(stack)
            r_create = client.post(
                "/api/hust/exams",
                json={
                    "course_code": "IT3020",
                    "course_name": "Toan roi rac",
                    "exam_type": "final",
                    "exam_date": "2027-01-15",
                    "start_time": "07:30",
                    "room": "D3-201",
                },
            )
            self.assertEqual(r_create.status_code, 200, r_create.text)
            exam_id = r_create.json().get("id") or (r_create.json().get("exam") or {}).get("id")
            self.assertTrue(exam_id)

            r_ex = client.put(
                f"/api/hust/exams/{exam_id}",
                json={"exam_date": "2027-01-16", "start_time": "09:30", "room": "D5-102"},
            )
            self.assertEqual(r_ex.status_code, 200, r_ex.text)

        conn = self._conn_fn()
        try:
            conn.execute(
                "INSERT INTO todos (title, due_date, status, priority, duration_min) "
                "VALUES ('On tap chuong 3', '2027-01-05', 'pending', 'high', 60)"
            )
            conn.commit()
            plan = ai_tools_mod.plan_task_time_blocks(conn, days_ahead=3)
            self.assertIsInstance(plan, dict)
            self.assertTrue("proposals" in plan or "blocks" in plan)
        finally:
            conn.close()

    def test_05_frontend_calendar_v390_css_and_html_contracts(self):
        css = (pathlib.Path(_ROOT_DIR) / "static" / "css" / "style.css").read_text(encoding="utf-8")
        self.assertEqual(css.count("{"), css.count("}"))
        for tok in (
            ".xcal-drag-ghost",
            ".xcal-resize-handle",
            ".xcal-travel-buffer",
            ".xcal-habit-strip",
            ".xcal-quickadd-bar",
            ".xcal-tasks-dock",
            ".is-sidebar-open",
        ):
            self.assertIn(tok, css, f"Missing CSS token {tok}")


if __name__ == "__main__":
    unittest.main()
