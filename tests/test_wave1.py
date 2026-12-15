from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT_DIR)
os.chdir(_ROOT_DIR)
os.environ["TURSO_DATABASE_URL"] = ""
os.environ["TURSO_AUTH_TOKEN"] = ""

from fastapi.testclient import TestClient

import app.database as db_mod
import app.main as main_mod
import app.routers.commute as commute_mod
import app.routers.health as health_mod
import app.ai.telegram_briefings as briefings_mod
from app.ai.places_search import is_place_search_query
from app.ai.telegram_bot import _format_speaking_telegram_reply


def _make_isolated_db(tmp_dir: str) -> str:
    db_path = os.path.join(tmp_dir, "test_wave1.db")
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


class TestWave1Regressions(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = _make_isolated_db(self._tmp.name)
        self._conn_fn = _connect_factory(self.db_path)

    def tearDown(self):
        self._tmp.cleanup()

    def test_health_webhook_missing_or_none_sleep_minutes_no_typeerror(self):
        client = TestClient(main_mod.app)
        with (
            patch.object(health_mod, "get_db_connection", side_effect=self._conn_fn),
            patch.object(health_mod, "_verify_health_request", return_value=True),
            patch.object(health_mod, "_generate_and_save_doctor_reviews", return_value=None),
        ):
            r1 = client.post(
                "/api/webhook/health",
                json={"date": "2026-12-12", "steps": 6500},
            )
            self.assertEqual(r1.status_code, 200, r1.text)
            self.assertEqual(r1.json().get("status"), "ok")

            r2 = client.post(
                "/api/webhook/health",
                json={"date": "2026-12-12", "steps": 7200, "sleep_minutes": None},
            )
            self.assertEqual(r2.status_code, 200, r2.text)
            self.assertEqual(r2.json().get("status"), "ok")

    def test_commute_router_has_re_and_history_no_nameerror(self):
        self.assertTrue(hasattr(commute_mod, "re"))
        conn = self._conn_fn()
        try:
            conn.execute(
                """
                INSERT INTO commute_sessions (
                    date, direction, status, total_duration_min, notes
                ) VALUES ('2026-12-12', 'to_school', 'completed', 42.0, 'bus_line:E03')
                """
            )
            conn.commit()
        finally:
            conn.close()

        client = TestClient(main_mod.app)
        with patch.object(commute_mod, "get_db_connection", side_effect=self._conn_fn):
            resp = client.get("/api/commute/history?limit=10")
        self.assertEqual(resp.status_code, 200, resp.text)
        items = resp.json().get("items", [])
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].get("bus_line"), "E03")

    def test_delete_statement_and_delete_rule_no_nameerror(self):
        conn = self._conn_fn()
        try:
            cur = conn.execute(
                "INSERT INTO statements (filename, bank_name, statement_month, transaction_count) VALUES ('demo.csv', 'VCB', '2026-12', 1)"
            )
            stmt_id = cur.lastrowid
            conn.execute(
                "INSERT INTO transactions (statement_id, date, month, week, amount, type, category, description) VALUES (?, '2026-12-12', '2026-12', '2026-W50', 50000, 'expense', 'Food', 'Lunch')",
                (stmt_id,),
            )
            cur_r = conn.execute(
                "INSERT INTO user_rules (pattern, category) VALUES ('coffee', 'Food')"
            )
            rule_id = cur_r.lastrowid
            conn.commit()
        finally:
            conn.close()

        with patch.object(main_mod, "get_db_connection", side_effect=self._conn_fn):
            res_stmt = main_mod.delete_statement(stmt_id)
            res_rule = main_mod.delete_rule(rule_id)

        self.assertEqual(res_stmt, {"status": "success"})
        self.assertEqual(res_rule, {"status": "success"})

        conn = self._conn_fn()
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM statements WHERE id = ?", (stmt_id,)).fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM transactions WHERE statement_id = ?", (stmt_id,)).fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM user_rules WHERE id = ?", (rule_id,)).fetchone()[0], 0)
        finally:
            conn.close()

    def test_sync_push_ssrf_guard_rejects_private_loopback_metadata(self):
        client = TestClient(main_mod.app)
        blocked_urls = [
            "http://127.0.0.1:8000",
            "http://169.254.169.254",
            "https://127.0.0.1:8443",
            "https://169.254.169.254/latest/meta-data/",
            "https://evil.example.com",
        ]
        for url in blocked_urls:
            resp = client.post("/api/sync/push", json={"cloud_url": url})
            self.assertEqual(resp.status_code, 400, f"Expected HTTP 400 for {url}, got {resp.status_code}: {resp.text}")

    def test_is_place_search_query_ignores_expense_log(self):
        self.assertFalse(is_place_search_query("ăn cơm quán gần nhà hết 45k"))
        self.assertTrue(is_place_search_query("Tìm quán cơm gần nhà"))

    def test_format_speaking_telegram_reply_reads_metrics_dict(self):
        res = {
            "scores": {
                "average": 7.5,
                "pronunciation": 7.5,
                "fluency": 7.0,
                "vocabulary": 8.0,
                "grammar": 7.5,
            },
            "metrics": {
                "wpm": 132,
                "hesitations": 2,
            },
            "transcript": "I enjoy learning English every day.",
            "feedback": "Good clarity and steady pace.",
        }
        reply = _format_speaking_telegram_reply(res, topic="Daily Routine", duration_str="45s")
        self.assertIn("132 WPM", reply)
        self.assertIn("2 ngập ngừng", reply)

    def test_extract_birthdays_from_notes_filters_non_birthdays(self):
        conn = self._conn_fn()
        try:
            conn.execute(
                "INSERT INTO notes (title, content) VALUES (?, ?)",
                (
                    "Ghi chú công việc",
                    "Hạn nộp báo cáo 15/12\nSinh nhật Minh 15/12\nHọp nhóm 20/12",
                ),
            )
            conn.commit()
        finally:
            conn.close()

        with patch.object(briefings_mod, "get_db_connection", side_effect=self._conn_fn):
            birthdays = briefings_mod._extract_birthdays_from_notes()

        self.assertEqual(len(birthdays), 1)
        self.assertIn("Minh", birthdays[0]["name"])
        self.assertEqual((birthdays[0]["day"], birthdays[0]["month"]), (15, 12))


if __name__ == "__main__":
    unittest.main()
