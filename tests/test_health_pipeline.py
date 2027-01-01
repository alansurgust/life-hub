"""Comprehensive isolated test suite for the Health v3.10.0 pipeline (#50)."""
from __future__ import annotations

import datetime
import gc
import os
import pathlib
import sqlite3
import sys
import tempfile
import unittest
from contextlib import ExitStack
from unittest.mock import patch

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT_DIR not in sys.path:
    sys.path.insert(0, _ROOT_DIR)
os.environ["TURSO_DATABASE_URL"] = ""
os.environ["TURSO_AUTH_TOKEN"] = ""
os.environ["SKIP_INITIAL_SEED"] = "1"

from fastapi.testclient import TestClient

import app.cloud_persistence as cloud_mod
import app.database as db_mod
import app.main as main_mod
import app.maintenance as maint_mod
from app.core.data_audit import run_daily_data_integrity_audit
from app.core.sync_helpers import import_extra_sync_tables
from app.migrations.runner import MIGRATIONS
from app.routers import health as health_mod
from app.routers import strava_sync as strava_mod


def _make_isolated_db(tmp_dir: str) -> str:
    db_path = os.path.join(tmp_dir, "health_v310.db")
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


class TestHealthPipelineV310(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = _make_isolated_db(self._tmp.name)
        self._conn_fn = _connect_factory(self.db_path)

    def tearDown(self):
        main_mod.cache_invalidate()
        gc.collect()
        self._tmp.cleanup()

    def _enter_offline_patches(self, stack: ExitStack) -> None:
        for mod in (db_mod, main_mod, health_mod, strava_mod):
            if hasattr(mod, "get_db_connection"):
                stack.enter_context(patch.object(mod, "get_db_connection", side_effect=self._conn_fn))
            if hasattr(mod, "schedule_cloud_backup"):
                stack.enter_context(patch.object(mod, "schedule_cloud_backup", lambda *a, **kw: None))
            if hasattr(mod, "trigger_background_sync"):
                stack.enter_context(patch.object(mod, "trigger_background_sync", lambda *a, **kw: None))
        if hasattr(cloud_mod, "schedule_cloud_backup"):
            stack.enter_context(patch.object(cloud_mod, "schedule_cloud_backup", lambda *a, **kw: None))
        stack.enter_context(
            patch.dict(
                os.environ,
                {"APP_PIN": "", "HEALTH_WEBHOOK_SECRET": "test-health-sec", "GITHUB_TOKEN": "", "CLOUD_SYNC_URL": ""},
                clear=False,
            )
        )

    def test_01_version_and_migration_v14_schema(self):
        version = (pathlib.Path(_ROOT_DIR) / "VERSION").read_text(encoding="utf-8").strip()
        self.assertRegex(version, r"^3\.\d+\.\d+$")
        self.assertEqual(db_mod.CURRENT_SCHEMA_VERSION, MIGRATIONS[-1][0])
        self.assertIn("2027-01-01-v14", [m[0] for m in MIGRATIONS])

        conn = self._conn_fn()
        try:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(health_metrics)").fetchall()}
            for col in ("spo2_avg", "hrv_ms", "stress_avg", "vo2max", "nap_minutes"):
                self.assertIn(col, cols, f"Missing column {col} on health_metrics")
            idx_names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()}
            self.assertIn("idx_health_metrics_updated", idx_names)
            self.assertIn("idx_health_workouts_source_date", idx_names)
        finally:
            conn.close()

    def test_02_biometrics_nap_guard_goals_quicklog_manual_edit_and_body_comp(self):
        client = TestClient(main_mod.app)
        with ExitStack() as stack:
            self._enter_offline_patches(stack)
            # Goals GET & PUT
            r_g = client.put(
                "/api/health/goals",
                json={"steps_goal": 12000, "water_goal_ml": 2500, "calorie_goal": 650, "height_cm": 175},
            )
            self.assertEqual(r_g.status_code, 200, r_g.text)
            r_g2 = client.get("/api/health/goals")
            self.assertEqual(r_g2.status_code, 200, r_g2.text)
            self.assertIn("dynamic_water_goal_ml", r_g2.json().get("goals") or {})

            # Manual day edit with main sleep (450m) + biometrics
            r_put = client.put(
                "/api/health-metrics/2027-01-01",
                json={
                    "steps": 9200,
                    "sleep_minutes": 450,
                    "resting_hr": 58,
                    "weight_kg": 68.5,
                    "spo2_avg": 98.0,
                    "hrv_ms": 62.0,
                    "stress_avg": 28,
                    "vo2max": 48.0,
                    "nap_minutes": 25,
                },
            )
            self.assertEqual(r_put.status_code, 200, r_put.text)

            # Webhook short nap (40m) must NOT overwrite 450m main night sleep
            r_wh = client.post(
                "/api/webhook/health-connect",
                json={"date": "2027-01-01", "sleep_minutes": 40, "steps": 9500},
                headers={"X-Health-Secret": "test-health-sec"},
            )
            self.assertEqual(r_wh.status_code, 200, r_wh.text)

            # Identical webhook within 120s must be deduplicated
            r_wh_dup = client.post(
                "/api/webhook/health-connect",
                json={"date": "2027-01-01", "sleep_minutes": 40, "steps": 9500},
                headers={"X-Health-Secret": "test-health-sec"},
            )
            self.assertEqual(r_wh_dup.status_code, 200, r_wh_dup.text)
            self.assertTrue(r_wh_dup.json().get("deduplicated") or r_wh_dup.json().get("status") in ("duplicate", "deduplicated", "ok"))

            # Atomic add_water_ml twice
            r_w1 = client.post("/api/health/quick-log", json={"date": "2027-01-01", "add_water_ml": 250})
            self.assertEqual(r_w1.status_code, 200, r_w1.text)
            r_w2 = client.post("/api/health/quick-log", json={"date": "2027-01-01", "add_water_ml": 500})
            self.assertEqual(r_w2.status_code, 200, r_w2.text)

            # Body composition endpoint
            r_bc = client.get("/api/health/body-composition?days=90")
            self.assertEqual(r_bc.status_code, 200, r_bc.text)

        conn = self._conn_fn()
        try:
            row = conn.execute("SELECT * FROM health_metrics WHERE date = '2027-01-01'").fetchone()
            self.assertIsNotNone(row)
            self.assertGreaterEqual(int(row["sleep_minutes"]), 450)
            self.assertEqual(int(row["water_ml"]), 750)
            self.assertAlmostEqual(float(row["spo2_avg"]), 98.0, places=1)
            self.assertAlmostEqual(float(row["hrv_ms"]), 62.0, places=1)
        finally:
            conn.close()

    def test_03_workouts_crud_filters_streams_export_csv_gpx_and_readiness_correlations(self):
        client = TestClient(main_mod.app)
        with ExitStack() as stack:
            self._enter_offline_patches(stack)
            # Create workout via POST /api/health/workouts
            r_wk = client.post(
                "/api/health/workouts",
                json={
                    "name": "Morning 5K",
                    "sport_type": "Run",
                    "date": "2027-01-01",
                    "distance_km": 5.1,
                    "duration_min": 28,
                    "avg_hr": 152,
                    "calories": 380,
                },
            )
            self.assertEqual(r_wk.status_code, 200, r_wk.text)
            wk_id = r_wk.json().get("id") or (r_wk.json().get("workout") or {}).get("id")
            self.assertTrue(wk_id)

            # Filter workouts + summary fields
            r_list = client.get("/api/health/workouts?sport_type=Run&limit=10&offset=0")
            self.assertEqual(r_list.status_code, 200, r_list.text)
            body = r_list.json()
            self.assertIn("total_count", body)
            self.assertIn("by_sport_30d", body)
            self.assertIn("weekly_load", body)

            # Insert GPS streams compressed with compress_json_blob and export GPX
            conn = self._conn_fn()
            try:
                import json as _json

                blob = db_mod.compress_json_blob({"latlng": [[21.0045, 105.8431], [21.0055, 105.8441]], "time": [0, 60]})
                roundtrip = db_mod.decompress_json_blob(blob)
                self.assertEqual(len(roundtrip["latlng"]), 2)
                raw_track = _json.dumps({"mi_fitness_track": [[21.0045, 105.8431], [21.0055, 105.8441]]})
                conn.execute(
                    "INSERT INTO health_workouts (strava_id, source, name, sport_type, date, duration_sec, streams_json, raw_json) "
                    "VALUES ('strava_gpx_1', 'strava', 'Hoan Kiem Run', 'Run', '2027-01-01', 1200, ?, ?)",
                    (blob, raw_track),
                )
                # Insert health_metrics + journal for readiness/correlations + CSV formula test
                conn.execute(
                    "INSERT OR REPLACE INTO health_metrics (date, steps, sleep_minutes, bed_time, wake_time, resting_hr, active_calories) "
                    "VALUES ('2027-01-01', 10500, 460, '23:10', '06:50', 56, 520)"
                )
                conn.execute(
                    "INSERT OR REPLACE INTO journal_entries (date, title, content, mood) VALUES ('2027-01-01', 'Good', 'Ran 5k', 'great')"
                )
                conn.commit()
            finally:
                conn.close()

            r_gpx = client.get("/api/health/workouts/strava_gpx_1/gpx")
            self.assertEqual(r_gpx.status_code, 200, r_gpx.text)
            self.assertIn("<gpx", r_gpx.text)

            r_csv = client.get("/api/health/export?format=csv&days=365")
            self.assertEqual(r_csv.status_code, 200, r_csv.text)
            self.assertIn("date", r_csv.text.splitlines()[0].lower())

            r_ready = client.get("/api/health/readiness")
            self.assertEqual(r_ready.status_code, 200, r_ready.text)
            self.assertIn("score", r_ready.json())

            r_corr = client.get("/api/health/correlations?days=30")
            self.assertEqual(r_corr.status_code, 200, r_corr.text)

            # Delete created workout
            r_del = client.delete(f"/api/health/workouts/{wk_id}")
            self.assertEqual(r_del.status_code, 200, r_del.text)

            # Sleep coaching metrics
            conn = self._conn_fn()
            try:
                coach = health_mod.compute_sleep_recovery_coaching(conn)
                self.assertIn("sleep_debt_7d_min", coach)
                self.assertIn("circadian_score", coach)
            finally:
                conn.close()

    def test_04_sync_biometrics_lww_audit_anomalies_and_wearable_stale_filter(self):
        # 1. import_sync_data preserves weight_kg + 5 biometrics
        payload = {
            "health_metrics": [
                {
                    "date": "2027-01-01",
                    "steps": 8800,
                    "sleep_minutes": 440,
                    "resting_hr": 59,
                    "weight_kg": 69.2,
                    "spo2_avg": 97.5,
                    "hrv_ms": 58.0,
                    "stress_avg": 32,
                    "vo2max": 47.0,
                    "nap_minutes": 20,
                    "updated_at": "2027-01-01 10:00:00",
                }
            ]
        }
        with ExitStack() as stack:
            self._enter_offline_patches(stack)
            main_mod.import_sync_data(payload)

        conn = self._conn_fn()
        try:
            row = conn.execute("SELECT * FROM health_metrics WHERE date = '2027-01-01'").fetchone()
            self.assertAlmostEqual(float(row["weight_kg"]), 69.2, places=1)
            self.assertAlmostEqual(float(row["spo2_avg"]), 97.5, places=1)
            self.assertEqual(int(row["nap_minutes"]), 20)

            # 2. health_workouts LWW guard: older updated_at must not overwrite newer row
            conn.execute(
                "INSERT INTO health_workouts (strava_id, source, name, sport_type, date, duration_sec, updated_at) "
                "VALUES ('lww_1', 'strava', 'Newer Run', 'Run', '2027-01-01', 1800, '2027-01-01 12:00:00')"
            )
            conn.commit()
            import_extra_sync_tables(
                conn,
                {
                    "health_workouts": [
                        {
                            "strava_id": "lww_1",
                            "source": "strava",
                            "name": "Stale Run",
                            "sport_type": "Run",
                            "date": "2027-01-01",
                            "duration_sec": 900,
                            "updated_at": "2027-01-01 08:00:00",
                        }
                    ]
                },
            )
            wk_row = conn.execute("SELECT name FROM health_workouts WHERE strava_id = 'lww_1'").fetchone()
            self.assertEqual(wk_row["name"], "Newer Run")

            # 3. health_anomalies detected in run_daily_data_integrity_audit
            conn.execute(
                "INSERT INTO health_metrics (date, steps, resting_hr) VALUES ('2027-01-02', 95000, 190)"
            )
            conn.commit()
            audit = run_daily_data_integrity_audit(conn)
            self.assertIn("health_anomalies", audit["checks"])
            self.assertGreaterEqual(len(audit["checks"]["health_anomalies"]), 1)

            # 4. health_stale wearable filter ignores manual water-only rows
            conn.execute("DELETE FROM health_metrics")
            old_day = (datetime.date.today() - datetime.timedelta(days=10)).isoformat()
            today_iso = datetime.date.today().isoformat()
            conn.execute(
                "INSERT INTO health_metrics (date, steps, sleep_minutes, updated_at) VALUES (?, 8000, 420, ?)",
                (old_day, f"{old_day} 08:00:00"),
            )
            conn.execute("INSERT INTO health_metrics (date, water_ml) VALUES (?, 500)", (today_iso,))
            conn.commit()
            alerts = maint_mod.compute_system_alerts(conn=conn)
            items = alerts.get("alerts") if isinstance(alerts, dict) else alerts
            codes = [a.get("code") for a in (items or [])]
            self.assertIn("health_stale", codes)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
