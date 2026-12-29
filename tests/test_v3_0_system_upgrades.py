from __future__ import annotations

import datetime
import gc
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import AsyncMock, patch

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT_DIR)
os.chdir(_ROOT_DIR)
os.environ["TURSO_DATABASE_URL"] = ""
os.environ["TURSO_AUTH_TOKEN"] = ""
os.environ["SKIP_INITIAL_SEED"] = "1"

from fastapi.testclient import TestClient

import app.config as config_mod
import app.database as db_mod
import app.main as main_mod
import app.maintenance as maint_mod
import app.turso_client as turso_mod
import app.ai.ai_tools as ai_tools_mod
import app.ai.telegram_bot as tg_bot_mod
import app.ai.telegram_briefings as tg_briefings_mod
import app.routers.commute as commute_mod
import app.routers.english as english_mod
import app.routers.finance_accounts as fin_acc_mod
import app.routers.finance_extras as fin_ext_mod
import app.routers.health as health_mod
import app.routers.hust_academic as hust_mod
import app.routers.location as loc_mod
import app.routers.subscriptions as subs_mod
import app.routers.system_health as sys_health_mod


def _make_isolated_db(tmp_dir: str) -> str:
    db_path = os.path.join(tmp_dir, "test_v3_0.db")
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


class TestV30SystemUpgrades(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = _make_isolated_db(self._tmp.name)
        self._conn_fn = _connect_factory(self.db_path)
        main_mod.cache_invalidate()
        config_mod.invalidate_setting_cache()

    def tearDown(self):
        main_mod.cache_invalidate()
        config_mod.invalidate_setting_cache()
        gc.collect()
        self._tmp.cleanup()

    def _patch_all_dbs(self, stack: ExitStack) -> None:
        modules = (
            db_mod,
            config_mod,
            main_mod,
            maint_mod,
            ai_tools_mod,
            tg_bot_mod,
            tg_briefings_mod,
            commute_mod,
            english_mod,
            fin_acc_mod,
            fin_ext_mod,
            health_mod,
            hust_mod,
            loc_mod,
            subs_mod,
            sys_health_mod,
        )
        for mod in modules:
            if hasattr(mod, "get_db_connection"):
                stack.enter_context(patch.object(mod, "get_db_connection", self._conn_fn))

    def test_migrations_indexes_compression_and_turso_circuit_breaker(self):
        conn = self._conn_fn()
        try:
            from app.migrations.runner import MIGRATIONS

            mig = conn.execute("SELECT version FROM schema_migrations").fetchall()
            self.assertGreaterEqual(len(mig), 1)
            self.assertEqual(db_mod.CURRENT_SCHEMA_VERSION, MIGRATIONS[-1][0])

            idx_names = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='index'"
                ).fetchall()
            }
            for idx in (
                "idx_tx_date_type_cat",
                "idx_loc_date_tst",
                "idx_todos_status_due",
                "idx_habit_logs_hid_date",
            ):
                self.assertIn(idx, idx_names, f"Missing composite index {idx}")

            seeded_acc = [r["name"] for r in conn.execute("SELECT name FROM accounts").fetchall()]
            self.assertIn("MB Bank", seeded_acc)
        finally:
            conn.close()

        sample = {"heart_rate": list(range(120)), "note": "Tiếng Việt nén zlib"}
        blob = db_mod.compress_json_blob(sample)
        self.assertTrue(blob.startswith("zlib:"))
        self.assertEqual(db_mod.decompress_json_blob(blob), sample)

        cb = turso_mod.get_turso_circuit_state()
        self.assertIn("state", cb)
        self.assertIn(cb["state"], ("closed", "open", "half_open"))

    def test_sync_trigger_skipped_and_delta_export(self):
        today = tg_bot_mod._get_vn_today().isoformat()
        conn = self._conn_fn()
        try:
            conn.execute(
                "INSERT INTO transactions (date, month, week, type, amount, category, description, updated_at) "
                "VALUES (?, ?, '2026-W51', 'expense', 55000, 'Food', 'Phở bò', '2026-12-20 08:00:00')",
                (today, today[:7]),
            )
            conn.commit()
        finally:
            conn.close()

        class _DummyResp:
            status_code = 401
            text = "mocked offline"

            def json(self):
                return {"detail": "mocked offline"}

        class _DummyAsyncClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, *args, **kwargs):
                return _DummyResp()

            async def get(self, *args, **kwargs):
                return _DummyResp()

        import httpx as _httpx

        with ExitStack() as stack:
            self._patch_all_dbs(stack)
            stack.enter_context(patch.object(main_mod, "_sync_auth_headers", return_value={}))
            stack.enter_context(patch.object(_httpx, "AsyncClient", _DummyAsyncClient))
            stack.enter_context(
                patch.dict(
                    os.environ,
                    {"CLOUD_SYNC_URL": "", "GITHUB_TOKEN": "", "GITHUB_GIST_ID": ""},
                    clear=False,
                )
            )
            client = TestClient(main_mod.app)

            trig = client.post("/api/sync/trigger", json={})
            self.assertEqual(trig.status_code, 200)
            self.assertEqual(trig.json().get("status"), "skipped")

            exp_future = client.get("/api/sync/export-data?since=2099-01-01T00:00:00")
            self.assertEqual(exp_future.status_code, 200)
            self.assertEqual(len(exp_future.json().get("transactions") or []), 0)

            exp_past = client.get("/api/sync/export-data?since=2020-01-01T00:00:00")
            self.assertEqual(exp_past.status_code, 200)
            self.assertGreaterEqual(len(exp_past.json().get("transactions") or []), 1)

    def test_modular_finance_accounts_subtasks_focus_backup_and_crypto(self):
        today = tg_bot_mod._get_vn_today().isoformat()
        conn = self._conn_fn()
        try:
            conn.execute(
                "INSERT INTO todos (title, due_date, status, priority) VALUES ('Hoàn thiện báo cáo', ?, 'pending', 'high')",
                (today,),
            )
            todo_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                "INSERT INTO transactions (date, month, week, type, amount, category, description) "
                "VALUES (?, ?, '2026-W51', 'expense', 42000, 'Beverage', 'Matcha Latte')",
                (today, today[:7]),
            )
            tx_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.commit()
        finally:
            conn.close()

        with ExitStack() as stack:
            self._patch_all_dbs(stack)
            client = TestClient(main_mod.app)

            # Accounts & Savings Goals
            acc_post = client.post("/api/accounts", json={"name": "Techcombank", "type": "bank", "balance": 1200000})
            self.assertEqual(acc_post.status_code, 200)
            accs = client.get("/api/accounts").json()
            self.assertTrue(any(a["name"] == "Techcombank" for a in accs.get("accounts") or accs.get("items") or []))

            goal_post = client.post("/api/savings-goals", json={"name": "Laptop mới", "target_amount": 20000000, "current_amount": 5000000})
            self.assertEqual(goal_post.status_code, 200)
            goals = client.get("/api/savings-goals").json()
            self.assertTrue(any(g["name"] == "Laptop mới" for g in goals.get("goals") or goals.get("items") or []))

            # Audit ledger & FX rates
            aud = client.post("/api/finance/audit-ledger", json={"bank_balance": 100000, "note": "Check morning"})
            self.assertEqual(aud.status_code, 200)
            aud_list = client.get("/api/finance/audit-ledger").json()
            self.assertGreaterEqual(len(aud_list.get("logs") or aud_list.get("items") or []), 1)

            fx = client.get("/api/finance/fx-rates")
            self.assertEqual(fx.status_code, 200)
            self.assertIn("rates", fx.json())

            # Receipt upload (valid 1x1 PNG magic bytes)
            png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
            rcpt = client.post(
                f"/api/transactions/{tx_id}/receipt",
                files={"file": ("receipt.png", png_bytes, "image/png")},
            )
            self.assertEqual(rcpt.status_code, 200)
            self.assertTrue(rcpt.json().get("receipt_url"))

            # Subtasks & Focus sessions
            sub_post = client.post(f"/api/todos/{todo_id}/subtasks", json={"title": "Viết tóm tắt", "done": False})
            self.assertEqual(sub_post.status_code, 200)
            sub_id = sub_post.json()["subtask"]["id"]
            self.assertEqual(client.put(f"/api/todos/{todo_id}/subtasks/{sub_id}", json={"done": True}).status_code, 200)
            subs = client.get(f"/api/todos/{todo_id}/subtasks").json()
            self.assertTrue(subs["subtasks"][0]["done"])

            foc = client.post("/api/focus/sessions", json={"todo_id": todo_id, "duration_minutes": 25, "mode": "pomodoro"})
            self.assertEqual(foc.status_code, 200)
            self.assertGreaterEqual(len(client.get("/api/focus/sessions").json().get("sessions") or []), 1)

            # Push key, Backup diff, Rotate secrets
            self.assertEqual(client.get("/api/push/public-key").status_code, 200)
            diff = client.get("/api/backup/preview-diff")
            self.assertEqual(diff.status_code, 200)
            self.assertIn("diffs", diff.json())
            rot = client.post("/api/settings/rotate-secrets", json={"new_key": "v3_secret_key"})
            self.assertEqual(rot.status_code, 200)

    def test_domain_routers_v30_features(self):
        now_vn = main_mod.get_vn_now()
        today = now_vn.date().isoformat()
        m1 = (now_vn.date() - datetime.timedelta(days=32)).isoformat()
        m2 = (now_vn.date() - datetime.timedelta(days=62)).isoformat()
        conn = self._conn_fn()
        try:
            # Recurring expense across 3 distinct months
            for dt in (today, m1, m2):
                conn.execute(
                    "INSERT INTO transactions (date, month, week, type, amount, category, description) "
                    "VALUES (?, ?, '2026-W50', 'expense', 99000, 'Bills & Utilities', 'iCloud Storage 200GB')",
                    (dt, dt[:7]),
                )
            # Health metrics with RHR spike + short sleep for anomalies & PRs
            for i in range(1, 8):
                d_s = (now_vn.date() - datetime.timedelta(days=i)).isoformat()
                conn.execute(
                    "INSERT OR REPLACE INTO health_metrics (date, steps, sleep_minutes, resting_hr) VALUES (?, ?, ?, ?)",
                    (d_s, 11000 if i == 1 else 6000, 310 if i <= 3 else 460, 58),
                )
            conn.execute(
                "INSERT OR REPLACE INTO health_metrics (date, steps, sleep_minutes, resting_hr) VALUES (?, 2500, 300, 74)",
                (today,),
            )
            # Commute completed session
            conn.execute(
                "INSERT INTO commute_sessions (date, direction, status, board_time, bus_duration_min, total_duration_min) "
                "VALUES (?, 'to_hust', 'arrived', '07:15', 32.0, 42.0)",
                (today,),
            )
            # HUST course & English vocab
            conn.execute(
                "INSERT OR REPLACE INTO hust_courses (code, name, credits, module_group, status, qt_score, exam_score, qt_weight, ck_weight) "
                "VALUES ('IT4409', 'Công nghệ Web', 3, 'CSN', 'in_progress', 8.5, NULL, 40, 60)"
            )
            cid = conn.execute("SELECT id FROM hust_courses WHERE code = 'IT4409'").fetchone()[0]
            conn.execute(
                "INSERT INTO english_vocab (id, word, phonetic, meaning, status, date_added) VALUES ('voc_resilient_1', 'resilient', '/rɪˈzɪliənt/', 'kiên cường', 'new', ?)",
                (today,),
            )
            vid = "voc_resilient_1"
            conn.commit()
        finally:
            conn.close()

        with ExitStack() as stack:
            self._patch_all_dbs(stack)
            client = TestClient(main_mod.app)

            rec = client.get("/api/subscriptions/detect-recurring").json()
            self.assertTrue(any("iCloud" in c["name"] for c in rec.get("items") or []))

            csv_rep = client.get(f"/api/finance/export-report?month={today[:7]}&format=csv")
            self.assertEqual(csv_rep.status_code, 200)
            self.assertIn("text/csv", csv_rep.headers.get("content-type", ""))
            html_rep = client.get(f"/api/finance/export-report?month={today[:7]}&format=html")
            self.assertEqual(html_rep.status_code, 200)
            self.assertIn("text/html", html_rep.headers.get("content-type", ""))

            # Health Connect + quick-log + anomalies + prs
            hc_sec = health_mod.get_or_create_health_secret()
            hc = client.post(
                "/api/webhook/health-connect",
                headers={"X-Health-Secret": hc_sec},
                json={"date": today, "steps": 3200, "spo2": 98, "vo2max": 44.5, "moving_time": 1800},
            )
            self.assertEqual(hc.status_code, 200)
            ql = client.post("/api/health/quick-log", json={"date": today, "water_ml": 500, "weight_kg": 64.5})
            self.assertEqual(ql.status_code, 200)
            anom = client.get("/api/health/anomalies").json()
            self.assertTrue(anom.get("anomalies"))
            prs = client.get("/api/health/prs").json()
            self.assertIsNotNone(prs.get("best_day_steps"))

            # OwnTracks config & Commute analytics
            otrc = client.get("/api/location/owntracks-config")
            self.assertEqual(otrc.status_code, 200)
            otrc_body = otrc.json()
            otrc_cfg = otrc_body.get("config") if isinstance(otrc_body.get("config"), dict) else otrc_body
            self.assertIn("url", otrc_cfg)
            ca = client.get("/api/commute/analytics")
            self.assertEqual(ca.status_code, 200)
            self.assertIn("by_weekday", ca.json())

            # HUST qt_weight & import-csv
            upd_c = client.put(f"/api/hust/courses/{cid}", json={"status": "in_progress", "qt_weight": 40, "ck_weight": 60})
            self.assertEqual(upd_c.status_code, 200)
            imp = client.post("/api/hust/import-csv", json={"csv_text": "code,name,credits,qt_score\nIT4409,Công nghệ Web,3,9.0"})
            self.assertEqual(imp.status_code, 200)

            # English SM-2 due + review
            due = client.get("/api/english/vocab/due").json()
            self.assertGreaterEqual(due["due_count"], 1)
            rev = client.post(f"/api/english/vocab/{vid}/review", json={"quality": 5})
            self.assertEqual(rev.status_code, 200)
            self.assertGreaterEqual(rev.json()["sm2_reps"], 1)

            # System health alerts
            sh = client.get("/api/system/health")
            self.assertEqual(sh.status_code, 200)
            self.assertIn("alerts", sh.json())

    def test_ai_v30_tools_system_alerts_and_frontend_ci_contracts(self):
        conn = self._conn_fn()
        try:
            conn.execute("INSERT INTO savings_goals (name, target_amount, current_amount) VALUES ('Quỹ dự phòng', 10000000, 2500000)")
            conn.execute(
                "INSERT INTO english_vocab (id, word, meaning, status, date_added) VALUES ('voc_cadence_1', 'cadence', 'nhịp độ', 'new', ?)",
                (tg_bot_mod._get_vn_today().isoformat(),),
            )
            conn.commit()

            ag = ai_tools_mod.query_accounts_and_goals(conn)
            self.assertGreaterEqual(len(ag.get("accounts") or []), 1)
            self.assertGreaterEqual(len(ag.get("savings_goals") or []), 1)

            rc = ai_tools_mod.query_recurring_candidates(conn)
            self.assertIn("candidates", rc)
            ha = ai_tools_mod.query_health_anomalies_and_prs(conn)
            self.assertIn("anomalies", ha)
            cm = ai_tools_mod.query_commute_analytics(conn)
            self.assertIn("by_weekday", cm)
            vd = ai_tools_mod.query_vocab_due(conn)
            self.assertGreaterEqual(vd.get("due_count", 0), 1)

            alerts = maint_mod.compute_system_alerts(conn)
            self.assertIsInstance(alerts, list)
        finally:
            conn.close()

        # Check frontend v3.x & CI workflow artifacts
        ver = Path(_ROOT_DIR, "VERSION").read_text(encoding="utf-8").strip()
        self.assertRegex(ver, r"^3\.\d+\.\d+$")
        self.assertIn(f"SW_VERSION = 'lifehub-v{ver}'", Path(_ROOT_DIR, "static", "sw.js").read_text(encoding="utf-8"))
        self.assertTrue(Path(_ROOT_DIR, "static", "js", "offline_sync.js").is_file())
        manifest = json.loads(Path(_ROOT_DIR, "static", "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(len(manifest.get("shortcuts") or []), 4)
        ci_yml = Path(_ROOT_DIR, ".github", "workflows", "ci.yml").read_text(encoding="utf-8")
        self.assertIn("golden_assistant_eval", ci_yml)
        self.assertTrue("node --check" in ci_yml or "scripts/check_assets.py" in ci_yml)


if __name__ == "__main__":
    unittest.main()
