from __future__ import annotations

import asyncio
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

_ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT_DIR))
os.chdir(_ROOT_DIR)
os.environ["TURSO_DATABASE_URL"] = ""
os.environ["TURSO_AUTH_TOKEN"] = ""

from fastapi.testclient import TestClient

import app.database as db_mod
import app.main as main_mod
import app.routers.finance_extras as fin_extras_mod
import app.routers.health as health_mod
import app.routers.journal as journal_mod
import app.routers.location as location_mod
import app.routers.subscriptions as subs_mod
from app.ai import telegram_bot
from app.core.sync_helpers import exec_chunked_batch
from app.parsers.normalizer import (
    is_duplicate_transaction,
    parse_vietnamese_amount,
    parse_vietnamese_date,
)
from app.parsers.text_parser import parse_raw_text_statement
from app.turso_client import TursoConnection


def _make_isolated_db(tmp_dir: str) -> str:
    db_path = os.path.join(tmp_dir, "test_p0.db")
    orig_db_path = db_mod.DB_PATH
    try:
        db_mod.DB_PATH = db_path
        db_mod.init_db()
    finally:
        db_mod.DB_PATH = orig_db_path
    return db_path


def _conn_factory(db_path: str):
    def _connect():
        conn = sqlite3.connect(db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    return _connect


class TestP0Regressions(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._db_path = _make_isolated_db(self._tmp.name)
        self._conn_fn = _conn_factory(self._db_path)

    def tearDown(self):
        import gc

        gc.collect()
        self._tmp.cleanup()

    def test_p0_11_turso_atomic_and_chunked_batch(self):
        tc = TursoConnection("https://example.invalid", "tok")
        with patch.object(tc, "execute_transaction", return_value=[{"type": "ok"}]) as mock_tx:
            res = tc.execute_batch([("DELETE FROM t1", ()), ("DELETE FROM t2", ())], atomic=True)
            self.assertEqual(res, [{"type": "ok"}])
            mock_tx.assert_called_once()

        class FakeConn:
            def __init__(self):
                self.tx_calls = 0

            def execute_transaction(self, stmts):
                self.tx_calls += 1
                return []

        fc = FakeConn()
        n = exec_chunked_batch(fc, [("INSERT INTO a VALUES (?)", (i,)) for i in range(5)], chunk_size=2)
        self.assertEqual(n, 5)
        self.assertEqual(fc.tx_calls, 3)

    def test_p0_12_sqlite_row_key_lookup(self):
        conn = self._conn_fn()
        try:
            conn.execute(
                "INSERT INTO todos (title, due_date, recurrence, status) VALUES ('Pay rent', '2026-12-01', 'monthly', 'completed')"
            )
            row = conn.execute("SELECT * FROM todos WHERE title = 'Pay rent'").fetchone()
            main_mod._spawn_next_recurring_todo(conn, row)
            conn.commit()
            rows = conn.execute("SELECT due_date, status FROM todos WHERE title = 'Pay rent' ORDER BY id").fetchall()
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[1]["due_date"], "2027-01-01")

            conn.execute(
                "INSERT INTO english_sessions (id, date, topic, audio_url) VALUES ('s1', '2026-12-15', 'Test', 'https://example.com/a.m4a')"
            )
            erow = conn.execute("SELECT * FROM english_sessions WHERE id = 's1'").fetchone()
            fmt = main_mod._format_eng_session(erow)
            self.assertEqual(fmt["audio_url"], "https://example.com/a.m4a")
        finally:
            conn.close()

    def test_p0_13_sync_norm_ts_ref_no_and_tombstones(self):
        # LWW UTC normalization ('T'+07:00 vs UTC ' ')
        self.assertEqual(main_mod._norm_sync_ts("2026-12-15T15:30:00+07:00"), "2026-12-15 08:30:00")
        self.assertEqual(main_mod._norm_sync_ts("2026-12-15 08:31:00"), "2026-12-15 08:31:00")
        self.assertTrue(
            main_mod._norm_sync_ts("2026-12-15T15:30:00+07:00") < main_mod._norm_sync_ts("2026-12-15 08:31:00")
        )

        # ref_no match updates edited description instead of crashing IntegrityError, and deleted journal/debt stay deleted
        conn = self._conn_fn()
        try:
            conn.execute(
                """
                INSERT INTO transactions (date, month, week, type, amount, category, description, ref_no, is_manual_category, updated_at, created_at)
                VALUES ('2026-12-10', '2026-12', '2026-W50', 'expense', 50000, 'Food', 'Old Desc', 'FT999888', 0, '2026-12-10 01:00:00', '2026-12-10 01:00:00')
                """
            )
            conn.execute(
                "INSERT INTO journal_entries (date, title, content) VALUES ('2026-12-11', 'Day', 'Hello')"
            )
            jid = conn.execute("SELECT id FROM journal_entries WHERE date = '2026-12-11'").fetchone()["id"]
            conn.execute(
                "INSERT INTO debts (person, amount, direction, note, created_at) VALUES ('Nam', 100000, 'owed_to_me', 'Lunch', '2026-12-10 10:00:00')"
            )
            did = conn.execute("SELECT id FROM debts WHERE person = 'Nam'").fetchone()["id"]
            conn.commit()
        finally:
            conn.close()

        client = TestClient(main_mod.app)
        with (
            patch.object(main_mod, "get_db_connection", side_effect=self._conn_fn),
            patch.object(fin_extras_mod, "get_db_connection", side_effect=self._conn_fn),
            patch.object(journal_mod, "get_db_connection", side_effect=self._conn_fn),
            patch.dict(os.environ, {"APP_PIN": ""}, clear=False),
        ):
            main_mod.cache_invalidate("auth:")
            r_del_j = client.delete(f"/api/journal/{jid}")
            self.assertEqual(r_del_j.status_code, 200)
            r_del_d = client.delete(f"/api/debts/{did}")
            self.assertEqual(r_del_d.status_code, 200)

            sync_payload = {
                "transactions": [{
                    "date": "2026-12-10",
                    "month": "2026-12",
                    "week": "2026-W50",
                    "type": "expense",
                    "amount": 50000,
                    "category": "Beverage",
                    "description": "Updated Desc Across Devices",
                    "raw_description": "FT999888",
                    "ref_no": "FT999888",
                    "is_manual_category": 1,
                    "updated_at": "2026-12-15T16:00:00+07:00",
                    "created_at": "2026-12-10 01:00:00",
                }],
                "journal_entries": [{
                    "date": "2026-12-11",
                    "title": "Stale Ghost Journal",
                    "content": "Should stay deleted",
                    "updated_at": "2026-12-11 08:00:00",
                }],
                "debts": [{
                    "person": "Nam",
                    "amount": 100000,
                    "direction": "owed_to_me",
                    "note": "Lunch",
                    "created_at": "2026-12-10 10:00:00",
                    "updated_at": "2026-12-10 10:00:00",
                }],
            }
            r_imp = client.post("/api/sync/import-data", json=sync_payload)
            self.assertEqual(r_imp.status_code, 200, r_imp.text)

        conn2 = self._conn_fn()
        try:
            tx = conn2.execute("SELECT description, category FROM transactions WHERE ref_no = 'FT999888'").fetchone()
            self.assertEqual(tx["description"], "Updated Desc Across Devices")
            self.assertEqual(tx["category"], "Beverage")
            self.assertIsNone(conn2.execute("SELECT id FROM journal_entries WHERE date = '2026-12-11'").fetchone())
            self.assertIsNone(conn2.execute("SELECT id FROM debts WHERE person = 'Nam'").fetchone())
        finally:
            conn2.close()

    def test_p0_21_telegram_document_no_unboundlocal(self):
        sent = []

        async def fake_send(cid, text, **_kwargs):
            sent.append((cid, text))

        async def fake_doc_extract(_doc_obj):
            return "Lịch thi giữa kì Giải tích 1 ngày 20/12", ""

        async def fake_ai_msg(*_args, **_kwargs):
            return "Tóm tắt OK", False, [], []

        with (
            patch.object(telegram_bot, "get_db_connection", side_effect=self._conn_fn),
            patch.object(telegram_bot, "send_chat_action", return_value=None),
            patch.object(telegram_bot, "_extract_document_text", side_effect=fake_doc_extract),
            patch.object(telegram_bot, "_handle_ai_message", side_effect=fake_ai_msg),
            patch.object(telegram_bot, "send_telegram_message", side_effect=fake_send),
            patch.dict(os.environ, {"TELEGRAM_ALLOWED_CHAT_ID": "999"}, clear=False),
        ):
            res = asyncio.run(
                telegram_bot.handle_telegram_update({
                    "message": {
                        "chat": {"id": 999},
                        "document": {"file_id": "doc_1", "file_name": "schedule.pdf"},
                    }
                })
            )
            self.assertFalse(res)
            self.assertTrue(any("Tóm tắt OK" in msg for _, msg in sent))

    def test_p0_33_34_parsers_cr_sign_and_tk_stripping(self):
        self.assertEqual(parse_vietnamese_amount("150,000 CR"), 150000.0)
        self.assertEqual(parse_vietnamese_amount("-150,000"), -150000.0)
        self.assertEqual(parse_vietnamese_date(None, default_month="2026-10"), ("2026-10-01", "2026-10", "2026-W40"))

        self.assertFalse(
            is_duplicate_transaction(
                {"type": "expense", "amount": 50000, "description": "qr", "raw_description": "qr"},
                [{"type": "expense", "amount": 50000, "description": "qr highands", "raw_description": "qr highands"}],
            )
        )

        parsed = parse_raw_text_statement("12/12/2026 TK 1903999888 GD: -125,000 VND SD 5,000,000 Cafe Highlands")
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["amount"], 125000.0)
        self.assertEqual(parsed[0]["type"], "expense")
        self.assertEqual(parsed[0]["balance"], 5000000.0)

    def test_p0_40_subscriptions_idempotency_and_quarterly(self):
        import datetime as _dt
        self.assertEqual(subs_mod._advance_cycle_date(_dt.date(2026, 1, 31), "quarterly"), _dt.date(2026, 4, 30))

        conn = self._conn_fn()
        try:
            conn.execute(
                "INSERT INTO subscriptions (id, name, amount, billing_cycle, start_date, end_date, status, category) VALUES (10, 'iCloud+ 200GB', 89000, 'monthly', '2026-11-26', '2026-12-26', 'active', 'Bills & Utilities')"
            )
            r1 = subs_mod.confirm_subscription_renewal(conn, 10, "2026-12-26", amount=89000, tx_id=501)
            r2 = subs_mod.confirm_subscription_renewal(conn, 10, "2026-12-26", amount=89000, tx_id=501)
            self.assertFalse(r1.get("already_confirmed", False))
            self.assertTrue(r2.get("already_confirmed", False))
            sub = conn.execute("SELECT amount FROM subscriptions WHERE id = 10").fetchone()
            self.assertEqual(float(sub["amount"]), 89000.0)

            # Amount within 10% (e.g. 95000) without keyword must NOT false-positive match
            cands = subs_mod.find_subscription_renewal_candidates(
                conn,
                [{"id": 502, "date": "2026-12-26", "type": "expense", "amount": 95000, "description": "PHO BO", "category": "Food"}],
            )
            self.assertEqual(cands, [])
        finally:
            conn.close()

    def test_p0_41_42_security_ip_spoof_and_fail_closed_webhooks(self):
        req = MagicMock()
        req.headers = {"X-Forwarded-For": "1.2.3.4, 103.21.244.5"}
        req.client = MagicMock(host="10.0.0.1")
        self.assertEqual(main_mod._get_client_ip(req), "103.21.244.5")

        req_empty = MagicMock()
        req_empty.headers = {}
        req_empty.query_params = {"secret": "leaked"}
        with patch.object(location_mod, "get_or_create_owntracks_secret", return_value=""):
            self.assertFalse(location_mod._verify_owntracks_request(req_empty))
        with patch.object(location_mod, "get_or_create_owntracks_secret", return_value="leaked"):
            self.assertFalse(location_mod._verify_owntracks_request(req_empty))

        with patch.object(health_mod, "get_or_create_health_secret", return_value=""):
            self.assertFalse(health_mod._verify_health_request(req_empty))
        with patch.object(health_mod, "get_or_create_health_secret", return_value="leaked"):
            self.assertFalse(health_mod._verify_health_request(req_empty))

    def test_p0_frontend_static_guards(self):
        eng_js = (_ROOT_DIR / "static" / "js" / "english_tracker.js").read_text(encoding="utf-8")
        self.assertNotIn("renderEnglishFlashcard(", eng_js)
        self.assertIn("renderEnglishFlashcards()", eng_js)

        cal_js = (_ROOT_DIR / "static" / "js" / "calendar_budgets.js").read_text(encoding="utf-8")
        self.assertNotIn("onclick=\"editCategoryBudget", cal_js)
        self.assertIn("openAppModal('calendarEventModal')", cal_js)
        self.assertIn("openAppModal('aiMemoryModal')", cal_js)

        hust_js = (_ROOT_DIR / "static" / "js" / "hust_academic.js").read_text(encoding="utf-8")
        self.assertIn("openAppModal('hustCourseModal')", hust_js)

        life_js = (_ROOT_DIR / "static" / "js" / "life_hub.js").read_text(encoding="utf-8")
        self.assertIn("openAppModal('subscriptionModal')", life_js)
        self.assertIn("openAppModal('subRenewModal')", life_js)
