from __future__ import annotations

import gc
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT_DIR)
os.chdir(_ROOT_DIR)
os.environ["TURSO_DATABASE_URL"] = ""
os.environ["TURSO_AUTH_TOKEN"] = ""

from fastapi.testclient import TestClient

import app.database as db_mod
import app.main as main_mod
import app.ai.ai_tools as ai_tools_mod
import app.ai.categorizer as categorizer_mod
import app.ai.telegram_actions as tg_actions_mod
import app.ai.telegram_bot as tg_bot_mod
import app.routers.budgets as budgets_mod
import app.routers.finance_extras as finance_extras_mod
import app.routers.hust_academic as hust_mod
import app.routers.planner as planner_mod
import app.routers.strava_sync as strava_mod


def _make_isolated_db(tmp_dir: str) -> str:
    db_path = os.path.join(tmp_dir, "test_audit.db")
    orig_db_path = db_mod.DB_PATH
    try:
        db_mod.DB_PATH = db_path
        db_mod.init_db()
    finally:
        db_mod.DB_PATH = orig_db_path
    return db_path


def _connect_factory(db_path: str):
    def _connect():
        conn = sqlite3.connect(db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    return _connect


class TestSystemAuditFixes(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = _make_isolated_db(self._tmp.name)
        self._conn_fn = _connect_factory(self.db_path)

    def tearDown(self):
        main_mod.cache_invalidate()
        gc.collect()
        self._tmp.cleanup()

    def test_pin_fail_closed_503_on_db_error_and_open_when_no_pin(self):
        client = TestClient(main_mod.app)
        main_mod.cache_invalidate("auth:app_pin")

        with (
            patch.dict(os.environ, {"APP_PIN": ""}, clear=False),
            patch.object(main_mod, "get_db_connection", side_effect=RuntimeError("db down")),
        ):
            with self.assertRaises(main_mod.PinCheckUnavailableError):
                main_mod._get_configured_pin()
            r_err = client.get("/api/settings")
            self.assertEqual(r_err.status_code, 503, r_err.text)

        main_mod.cache_invalidate("auth:app_pin")
        with (
            patch.dict(os.environ, {"APP_PIN": ""}, clear=False),
            patch.object(main_mod, "get_db_connection", side_effect=self._conn_fn),
        ):
            pin, src = main_mod._get_configured_pin()
            self.assertEqual((pin, src), ("", "none"))
            r_ok = client.get("/api/settings")
            self.assertEqual(r_ok.status_code, 200, r_ok.text)

    def test_sync_secret_auth_and_is_cloud_instance(self):
        client = TestClient(main_mod.app)
        with (
            patch.object(main_mod, "get_db_connection", side_effect=self._conn_fn),
            patch.dict(
                os.environ,
                {"APP_PIN": "9988", "APP_SESSION_SECRET": "test-sec", "SYNC_API_SECRET": "sync-tok-123"},
                clear=False,
            ),
        ):
            r_unauth = client.get("/api/sync/export-data")
            self.assertEqual(r_unauth.status_code, 401)

            r_bad = client.get("/api/sync/export-data", headers={"X-Sync-Secret": "wrong"})
            self.assertEqual(r_bad.status_code, 401)

            r_ok = client.get("/api/sync/export-data", headers={"X-Sync-Secret": "sync-tok-123"})
            self.assertEqual(r_ok.status_code, 200, r_ok.text)

        clean_env = {
            "RENDER": "",
            "IS_CLOUD": "",
            "FLY_APP_NAME": "",
            "K_SERVICE": "",
            "DB_PATH": self.db_path,
        }
        with patch.dict(os.environ, clean_env, clear=False):
            self.assertFalse(main_mod.is_cloud_instance())

    def test_import_sync_data_note_calendar_tombstone_and_orphan_commute_samples(self):
        conn = self._conn_fn()
        try:
            conn.execute(
                "INSERT INTO calendar_events (id, date, start_time, end_time, title) "
                "VALUES ('cal-del-1', '2026-12-20', '09:00', '10:00', 'Old Meeting')"
            )
            conn.commit()
        finally:
            conn.close()

        payload = {
            "transactions": [
                {
                    "date": "2026-12-19",
                    "month": "2026-12",
                    "week": "2026-W51",
                    "type": "expense",
                    "amount": 45000,
                    "category": "Food & Beverage",
                    "description": "Pho Bo",
                    "raw_description": "PHO BO",
                    "note": "an trua cung team",
                    "ref_no": "REF_NOTE_001",
                    "is_manual_category": 1,
                }
            ],
            "deleted_records": [
                {"table_name": "calendar_events", "record_uid": "cal-del-1", "deleted_at": "2026-12-19T10:00:00Z"}
            ],
            "commute_sessions": [],
            "commute_samples": [
                {
                    "session_id": 99999,
                    "phase": "on_bus",
                    "tst": 1766130000,
                    "time": "08:00",
                    "lat": 21.0,
                    "lon": 105.8,
                }
            ],
        }

        with (
            patch.object(main_mod, "get_db_connection", side_effect=self._conn_fn),
            patch("app.core.sync_helpers.import_extra_sync_tables", wraps=__import__("app.core.sync_helpers", fromlist=["import_extra_sync_tables"]).import_extra_sync_tables),
        ):
            res = main_mod.import_sync_data(payload)
            self.assertTrue(res.get("success"))

        conn = self._conn_fn()
        try:
            tx = conn.execute("SELECT note FROM transactions WHERE ref_no = 'REF_NOTE_001'").fetchone()
            self.assertIsNotNone(tx)
            self.assertEqual(tx["note"], "an trua cung team")

            cal = conn.execute("SELECT id FROM calendar_events WHERE id = 'cal-del-1'").fetchone()
            self.assertIsNone(cal)

            smps = conn.execute("SELECT COUNT(*) AS cnt FROM commute_samples").fetchone()
            self.assertEqual(smps["cnt"], 0)
        finally:
            conn.close()

    def test_ai_tools_categorizer_drift_and_exact_habit_tombstone(self):
        cat, _ = categorizer_mod.categorize_single_transaction(
            {"description": "HOAN TIEN GRAB", "raw_description": "", "type": "income"},
            {},
        )
        self.assertEqual(cat, "Refund / Excluded")

        conn = self._conn_fn()
        try:
            conn.execute("DELETE FROM transactions")
            conn.execute(
                "INSERT INTO health_workouts (strava_id, date, start_time, sport_type, name, duration_sec, distance_m, calories, source) "
                "VALUES ('123456', '2026-12-19', '07:00', 'Run', 'Morning Run', 1800, 5000, 320, 'strava')"
            )
            conn.execute(
                "INSERT INTO transactions (date, month, week, type, amount, category, description, balance) "
                "VALUES ('2026-12-19', '2026-12', '2026-W51', 'income', 1000000, 'Salary & Income', 'Topup', 1000000)"
            )
            conn.execute(
                "INSERT INTO transactions (date, month, week, type, amount, category, description, balance) "
                "VALUES ('2026-12-19', '2026-12', '2026-W51', 'transfer', 300000, 'Internal Transfer', 'Move wallet', 1000000)"
            )
            conn.execute("INSERT INTO habits (id, name, streak, best_streak) VALUES (1, 'Doc sach', 0, 0)")
            conn.execute("INSERT INTO habits (id, name, streak, best_streak) VALUES (2, 'Tap gym', 0, 0)")
            today_iso = tg_bot_mod._get_vn_today().isoformat()
            conn.execute(
                "INSERT INTO deleted_records (table_name, record_uid) VALUES ('habit_logs', ?)",
                (f"1||{today_iso}",),
            )
            conn.execute(
                "INSERT INTO deleted_records (table_name, record_uid) VALUES ('habit_logs', ?)",
                (f"2||{today_iso}",),
            )
            conn.commit()

            h_res = ai_tools_mod.query_health_tool(conn, "2026-12-19", "2026-12-19")
            self.assertEqual(len(h_res["workouts"]), 1)
            self.assertEqual(h_res["workouts"][0]["activity_type"], "Run")
            self.assertEqual(h_res["workouts"][0]["duration_min"], 30)

            drift = ai_tools_mod.detect_balance_drift_and_refund_pairs(conn, "2026-12-19")
            self.assertEqual(drift["balance_audit"]["ledger_net"], 1000000)
            self.assertFalse(drift["balance_audit"]["has_drift"])
        finally:
            conn.close()

        with patch.object(tg_bot_mod, "get_db_connection", side_effect=self._conn_fn):
            mutated, _ = tg_actions_mod._execute_bot_actions([{"type": "checkin_habit", "habit_id": 1}])
            self.assertTrue(mutated)

        conn = self._conn_fn()
        try:
            rem1 = conn.execute(
                "SELECT record_uid FROM deleted_records WHERE table_name = 'habit_logs' AND record_uid = ?",
                (f"1||{today_iso}",),
            ).fetchone()
            rem2 = conn.execute(
                "SELECT record_uid FROM deleted_records WHERE table_name = 'habit_logs' AND record_uid = ?",
                (f"2||{today_iso}",),
            ).fetchone()
            self.assertIsNone(rem1)
            self.assertIsNotNone(rem2)
        finally:
            conn.close()

    def test_routers_exam_mirror_bounds_streams_notes_and_excel_escape(self):
        client = TestClient(main_mod.app)
        with (
            patch.object(main_mod, "get_db_connection", side_effect=self._conn_fn),
            patch.object(hust_mod, "get_db_connection", side_effect=self._conn_fn),
            patch.object(finance_extras_mod, "get_db_connection", side_effect=self._conn_fn),
            patch.object(budgets_mod, "get_db_connection", side_effect=self._conn_fn),
            patch.object(planner_mod, "get_db_connection", side_effect=self._conn_fn),
            patch.object(strava_mod, "get_db_connection", side_effect=self._conn_fn),
        ):
            r_exam = client.post(
                "/api/hust/exams",
                json={
                    "course_name": "Giai tich 1",
                    "course_code": "MI1111",
                    "exam_type": "final",
                    "date": "2026-12-28",
                    "start_time": "07:30",
                    "end_time": "09:30",
                    "location": "D3-201",
                },
            )
            self.assertEqual(r_exam.status_code, 200, r_exam.text)

            conn = self._conn_fn()
            try:
                cal = conn.execute(
                    "SELECT id, title, date FROM calendar_events WHERE date = '2026-12-28'"
                ).fetchone()
                self.assertIsNotNone(cal)
                self.assertIn("Giai tich 1", cal["title"])
            finally:
                conn.close()

            r_debt_nan = client.post(
                "/api/debts",
                content='{"person": "An", "amount": NaN, "direction": "owed_to_me"}',
                headers={"Content-Type": "application/json"},
            )
            self.assertIn(r_debt_nan.status_code, (400, 422))

            r_bud_inf = client.put(
                "/api/budgets/Food%20%26%20Beverage",
                content='{"monthly_limit": Infinity}',
                headers={"Content-Type": "application/json"},
            )
            self.assertIn(r_bud_inf.status_code, (400, 422))

            r_stream = client.get("/api/health/workouts/not-a-digit/streams")
            self.assertEqual(r_stream.status_code, 200)
            self.assertFalse(r_stream.json().get("available"))

            r_note_404 = client.put("/api/notes/999999", json={"title": "Ghost"})
            self.assertEqual(r_note_404.status_code, 404)

        self.assertEqual(finance_extras_mod._safe_excel_cell("=SUM(A1:A2)"), "'=SUM(A1:A2)")

    def test_frontend_audit_contracts(self):
        root = Path(_ROOT_DIR)
        html = (root / "static" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("journal_timeline.js", html)
        self.assertFalse((root / "static" / "js" / "journal_timeline.js").exists())

        js_texts = {p.name: p.read_text(encoding="utf-8") for p in (root / "static" / "js").glob("*.js")}
        for name, content in js_texts.items():
            self.assertNotIn("_appendTyping(", content, f"Undefined _appendTyping in {name}")
            self.assertNotIn(r"[^\s&lt;]+", content, f"Broken URL regex in {name}")
            self.assertNotIn("subListContainer", content, f"Orphaned #subListContainer in {name}")
            self.assertNotIn("quickTodoTitle", content, f"Orphaned #quickTodoTitle in {name}")


if __name__ == "__main__":
    unittest.main()
