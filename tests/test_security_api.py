from __future__ import annotations

import datetime
import gc
import os
import sqlite3
import sys
import tempfile
import time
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
import app.maintenance as maint_mod
from app.ai.life_score import compute_weekly_life_score


def _make_isolated_db(tmp_dir: str) -> str:
    db_path = os.path.join(tmp_dir, "test_security.db")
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


class TestSecurityAndApi(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = _make_isolated_db(self._tmp.name)
        self._conn_fn = _connect_factory(self.db_path)

    def tearDown(self):
        main_mod.cache_invalidate()
        gc.collect()
        self._tmp.cleanup()

    def test_pin_middleware_and_auth_login_logout(self):
        client = TestClient(main_mod.app)
        main_mod._PIN_FAIL_LOG.clear()
        with (
            patch.object(main_mod, "get_db_connection", side_effect=self._conn_fn),
            patch.dict(os.environ, {"APP_PIN": "2468", "APP_SESSION_SECRET": "unit-test-secret"}, clear=False),
        ):
            r_unauth = client.get("/api/settings")
            self.assertEqual(r_unauth.status_code, 401, r_unauth.text)

            r_bad = client.post("/api/auth/login", json={"pin": "0000"})
            self.assertEqual(r_bad.status_code, 401)

            r_login = client.post("/api/auth/login", json={"pin": "2468"})
            self.assertEqual(r_login.status_code, 200, r_login.text)
            self.assertTrue(r_login.json().get("authenticated"))
            cookie_val = r_login.cookies.get(main_mod.PIN_COOKIE_NAME)
            self.assertTrue(cookie_val and "." in cookie_val)

            r_ok = client.get("/api/settings", cookies={main_mod.PIN_COOKIE_NAME: cookie_val})
            self.assertEqual(r_ok.status_code, 200, r_ok.text)

            r_logout = client.post("/api/auth/logout")
            self.assertEqual(r_logout.status_code, 200)
            self.assertFalse(r_logout.json().get("authenticated"))

    def test_webhooks_fail_closed_on_cloud_without_secrets(self):
        client = TestClient(main_mod.app)
        with (
            patch.object(main_mod, "get_db_connection", side_effect=self._conn_fn),
            patch.object(main_mod, "is_cloud_instance", return_value=True),
            patch.dict(
                os.environ,
                {"SEPAY_WEBHOOK_API_KEY": "", "TELEGRAM_WEBHOOK_SECRET": ""},
                clear=False,
            ),
        ):
            r_sepay = client.post("/api/webhook/sepay", json={"id": 1})
            self.assertEqual(r_sepay.status_code, 503, r_sepay.text)

            r_tg = client.post("/api/webhook/telegram", json={"update_id": 1})
            self.assertIn(r_tg.status_code, (401, 503), r_tg.text)

    def test_sync_push_ssrf_guard(self):
        client = TestClient(main_mod.app)
        with (
            patch.object(main_mod, "get_db_connection", side_effect=self._conn_fn),
            patch.dict(os.environ, {"APP_PIN": ""}, clear=False),
        ):
            main_mod.cache_invalidate("auth:")
            for url in ("http://127.0.0.1:8000", "http://10.0.0.5/api", "http://169.254.169.254/latest"):
                r = client.post("/api/sync/push", json={"cloud_url": url})
                self.assertEqual(r.status_code, 400, f"Expected 400 for {url}, got {r.status_code}: {r.text}")

    def test_settings_pattern_masking(self):
        conn = self._conn_fn()
        try:
            secrets = [
                ("gemini_api_key", "AIzaSyTestSecretKey123456"),
                ("sepay_api_token", "sepay_tok_abcdef123456"),
                ("webhook_secret", "whsec_9876543210"),
                ("discord_webhook_url", "https://discord.com/api/webhooks/12345/secret"),
                ("app_pin", "1234"),
                ("currency", "VND"),
            ]
            for k, v in secrets:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (k, v),
                )
            conn.commit()
        finally:
            conn.close()

        client = TestClient(main_mod.app)
        with (
            patch.object(main_mod, "get_db_connection", side_effect=self._conn_fn),
            patch.dict(os.environ, {"APP_PIN": ""}, clear=False),
        ):
            # Bypass PIN middleware for settings read test by using valid cookie
            cookie_val = main_mod._make_pin_token("1234")
            r = client.get("/api/settings", cookies={main_mod.PIN_COOKIE_NAME: cookie_val})
            self.assertEqual(r.status_code, 200, r.text)
            data = r.json()
            for raw_k, _ in secrets[:-1]:
                self.assertNotIn(raw_k, data)
                self.assertIn(f"{raw_k}_masked", data)
            self.assertEqual(data.get("currency"), "VND")

    def test_delete_statement_endpoint_returns_200(self):
        conn = self._conn_fn()
        try:
            cur = conn.execute(
                "INSERT INTO statements (filename, bank_name, statement_month, transaction_count) VALUES ('s.csv', 'VCB', '2026-12', 1)"
            )
            stmt_id = cur.lastrowid
            conn.execute(
                "INSERT INTO transactions (statement_id, date, month, week, amount, type, category, description) VALUES (?, '2026-12-12', '2026-12', '2026-W50', 25000, 'expense', 'Food', 'Tea')",
                (stmt_id,),
            )
            conn.commit()
        finally:
            conn.close()

        client = TestClient(main_mod.app)
        with (
            patch.object(main_mod, "get_db_connection", side_effect=self._conn_fn),
            patch.dict(os.environ, {"APP_PIN": ""}, clear=False),
        ):
            main_mod.cache_invalidate("auth:")
            r = client.delete(f"/api/statements/{stmt_id}")
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json().get("status"), "success")

    def test_maintenance_prune_old_records_smoke(self):
        conn = self._conn_fn()
        try:
            old_ts = time.time() - 3600
            old_dt = "2020-01-01 00:00:00"
            old_date = "2020-01-01"
            conn.execute(
                "INSERT INTO pending_actions (token, kind, chat_id, payload_json, expires_at) VALUES ('t1', 'test', 'c1', '{}', ?)",
                (old_ts,),
            )
            conn.execute(
                "INSERT INTO telegram_chat_history (chat_id, user_text, bot_reply, created_at) VALUES ('c1', 'hi', 'hello', ?)",
                (old_dt,),
            )
            conn.execute(
                "INSERT INTO health_metrics (date, steps, raw_json) VALUES (?, 5000, '{\"big\":1}')",
                (old_date,),
            )
            conn.execute(
                "INSERT INTO deleted_records (table_name, record_uid, deleted_at) VALUES ('todos', '1', ?)",
                (old_dt,),
            )
            conn.commit()

            res = maint_mod.prune_old_records(conn=conn, retention_days=90)
            self.assertEqual(res["status"], "ok")
            self.assertGreaterEqual(res["pruned"]["pending_actions"], 1)
            self.assertGreaterEqual(res["pruned"]["telegram_chat_history"], 1)
            self.assertGreaterEqual(res["pruned"]["health_metrics_raw_json"], 1)
            self.assertGreaterEqual(res["pruned"]["deleted_records"], 1)
        finally:
            conn.close()

    def test_life_score_health_and_sleep_pillar_smoke(self):
        conn = self._conn_fn()
        try:
            today = datetime.date(2026, 12, 12)
            for d_off in range(3):
                d_iso = (today - datetime.timedelta(days=d_off)).isoformat()
                conn.execute(
                    "INSERT INTO health_metrics (date, steps, sleep_minutes, resting_hr, bed_time) VALUES (?, 8500, 450, 60, '23:15')",
                    (d_iso,),
                )
            conn.commit()
            score = compute_weekly_life_score(conn, today_vn=today)
            self.assertIn("total_score", score)
            self.assertIn("pillars", score)
            pillars = score["pillars"]
            self.assertIn("health", pillars)
            self.assertEqual(pillars["health"]["max"], 18)
            self.assertEqual(sum(p["max"] for p in pillars.values()), 100)
        finally:
            conn.close()

    def test_security_boundaries_413_expired_cookie_referer_csrf_and_concurrent_wal(self):
        import hashlib
        import hmac
        from concurrent.futures import ThreadPoolExecutor

        client = TestClient(main_mod.app)
        secret = "unit-test-secret"
        main_mod._PIN_FAIL_LOG.clear()

        with (
            patch.object(main_mod, "get_db_connection", side_effect=self._conn_fn),
            patch.dict(os.environ, {"APP_PIN": "2468", "APP_SESSION_SECRET": secret}, clear=False),
        ):
            # 1. Expired PIN session cookie must be rejected with 401
            expired_exp = str(int(time.time()) - 120)
            sig = hmac.new(secret.encode("utf-8"), f"pin:{expired_exp}".encode("utf-8"), hashlib.sha256).hexdigest()
            r_exp = client.get("/api/settings", cookies={main_mod.PIN_COOKIE_NAME: f"{expired_exp}.{sig}"})
            self.assertEqual(r_exp.status_code, 401, r_exp.text)

            # 2. Cross-origin Referer on cookie-authenticated POST must be blocked with 403
            r_login = client.post("/api/auth/login", json={"pin": "2468"})
            self.assertEqual(r_login.status_code, 200)
            valid_cookie = r_login.cookies.get(main_mod.PIN_COOKIE_NAME)
            r_csrf = client.post(
                "/api/todos",
                json={"title": "CSRF test"},
                cookies={main_mod.PIN_COOKIE_NAME: valid_cookie},
                headers={"Referer": "https://evil.example/phish"},
            )
            self.assertEqual(r_csrf.status_code, 403, r_csrf.text)

            # 3. Oversized statement upload (> _MAX_STATEMENT_BYTES) returns 413
            with patch.object(main_mod, "_MAX_STATEMENT_BYTES", 64):
                r_big = client.post(
                    "/api/upload/statement",
                    files={"file": ("big.txt", b"A" * 128, "text/plain")},
                    cookies={main_mod.PIN_COOKIE_NAME: valid_cookie},
                )
                self.assertEqual(r_big.status_code, 413, r_big.text)

        # 4. Concurrent SQLite WAL writes via ThreadPoolExecutor succeed cleanly
        def _write_todo(idx: int) -> bool:
            c = self._conn_fn()
            try:
                c.execute("PRAGMA busy_timeout = 5000")
                c.execute(
                    "INSERT INTO todos (title, due_date, status, priority) VALUES (?, '2026-12-27', 'pending', 'normal')",
                    (f"Concurrent {idx}",),
                )
                c.commit()
                return True
            finally:
                c.close()

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(_write_todo, range(6)))
        self.assertEqual(results, [True] * 6)


if __name__ == "__main__":
    unittest.main()
