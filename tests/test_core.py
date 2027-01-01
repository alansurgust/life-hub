import ast
import builtins
import os
import pathlib
import sqlite3
import sys
import unittest

_ROOT_DIR = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT_DIR))
os.chdir(_ROOT_DIR)
os.environ["TURSO_DATABASE_URL"] = ""
os.environ["TURSO_AUTH_TOKEN"] = ""

from fastapi import HTTPException

from app.ai.life_score import compute_weekly_life_score, format_weekly_life_score_text
from app.ai.places_search import is_place_search_query, parse_place_query
from app.ai.telegram_bot import _format_duration_vi
from app.ai.voice_stt import is_whisper_hallucination
from app.config import get_setting, invalidate_setting_cache
from app.main import _check_pin_rate_limit, _clear_pin_failures, _record_pin_failure
from app.routers.backup import decrypt_payload, encrypt_payload
from app.routers.budgets import compute_monthly_forecast
from app.routers.location import _haversine_m, compute_day_route_summary


class TestLifeHubCore(unittest.TestCase):
    def test_config_env_precedence(self):
        invalidate_setting_cache()
        os.environ["__TEST_LIFEHUB_CFG__"] = "env_val"
        try:
            self.assertEqual(get_setting("__TEST_LIFEHUB_CFG__", "", "fallback"), "env_val")
        finally:
            os.environ.pop("__TEST_LIFEHUB_CFG__", None)
        self.assertEqual(get_setting("__TEST_LIFEHUB_CFG__", "", "fallback"), "fallback")

    def test_duration_formatting_vi(self):
        self.assertEqual(_format_duration_vi(10), "10 phút")
        self.assertEqual(_format_duration_vi(120), "2 giờ")
        self.assertEqual(_format_duration_vi(204), "3 giờ 24 phút")
        self.assertEqual(_format_duration_vi(582), "9 giờ 42 phút")
        self.assertEqual(_format_duration_vi(1440), "1 ngày")
        self.assertEqual(_format_duration_vi(1505), "1 ngày 1 giờ 5 phút")

    def test_whisper_hallucination_filter(self):
        self.assertTrue(is_whisper_hallucination("Hãy subscribe cho kênh Ghiền Mì Gõ."))
        self.assertTrue(is_whisper_hallucination("   "))
        self.assertFalse(is_whisper_hallucination("Kiểm tra lịch thi cho tôi"))

    def test_place_search_parser(self):
        self.assertTrue(is_place_search_query("Tìm quán ăn ở gần tôi"))
        self.assertTrue(is_place_search_query("Gần Bách Khoa có quán cafe nào không?"))
        self.assertFalse(is_place_search_query("Hôm nay tôi chi bao nhiêu tiền?"))

        what1, near1 = parse_place_query("Tìm quán ăn ở gần tôi")
        self.assertEqual(what1.lower(), "quán ăn")
        self.assertEqual(near1, "")

        what2, near2 = parse_place_query("Tìm quán bún chả gần Bách Khoa")
        self.assertIn("bún chả", what2.lower())
        self.assertEqual(near2, "Bách Khoa")

    def test_backup_encryption_roundtrip_and_tamper(self):
        secret = "test-secret-key"
        raw = b'{"hello": "Life Hub OS"}'
        blob = encrypt_payload(raw, secret)
        self.assertEqual(decrypt_payload(blob, secret), raw)
        tampered = blob[:-1] + bytes([blob[-1] ^ 0xFF])
        with self.assertRaises(ValueError):
            decrypt_payload(tampered, secret)

    def test_pin_rate_limit(self):
        ip = "127.0.0.99"
        _clear_pin_failures(ip)
        for _ in range(5):
            _check_pin_rate_limit(ip)
            _record_pin_failure(ip)
        with self.assertRaises(HTTPException) as ctx:
            _check_pin_rate_limit(ip)
        self.assertEqual(ctx.exception.status_code, 429)
        _clear_pin_failures(ip)

    def test_location_jitter_and_overnight_stitching(self):
        conn = sqlite3.connect(":memory:", check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute(
            """
            CREATE TABLE saved_places (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                lat REAL NOT NULL,
                lon REAL NOT NULL,
                radius_m INTEGER DEFAULT 150
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE location_points (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tst INTEGER NOT NULL,
                date TEXT NOT NULL,
                time TEXT NOT NULL,
                lat REAL NOT NULL,
                lon REAL NOT NULL,
                acc INTEGER DEFAULT 0,
                alt INTEGER DEFAULT 0,
                vel INTEGER DEFAULT 0,
                batt INTEGER DEFAULT -1,
                tid TEXT DEFAULT '',
                device TEXT DEFAULT '',
                trigger TEXT DEFAULT '',
                place_name TEXT DEFAULT ''
            )
            """
        )
        conn.execute("INSERT INTO saved_places (name, lat, lon, radius_m) VALUES ('Home', 20.9951, 105.9453, 300)")
        # Previous night at unfamiliar place -> Overnight
        conn.execute(
            "INSERT INTO location_points (tst, date, time, lat, lon, acc, vel, batt, place_name) "
            "VALUES (1796655600, '2026-12-07', '23:00', 21.0500, 105.8000, 10, 0, 85, '')"
        )
        # Morning jitter at same unfamiliar place (<= 120m, vel=0 -> should filter km!)
        conn.execute(
            "INSERT INTO location_points (tst, date, time, lat, lon, acc, vel, batt, place_name) "
            "VALUES (1796659200, '2026-12-08', '00:00', 21.0500, 105.8000, 10, 0, 84, '')"
        )
        conn.execute(
            "INSERT INTO location_points (tst, date, time, lat, lon, acc, vel, batt, place_name) "
            "VALUES (1796680800, '2026-12-08', '06:00', 21.0505, 105.8003, 10, 0, 80, '')"
        )
        conn.commit()

        summary = compute_day_route_summary(conn, "2026-12-08")
        self.assertEqual(summary["total_km"], 0.0)
        self.assertEqual(len(summary["stops"]), 1)
        self.assertTrue(summary["stops"][0]["place_name"].startswith("Overnight"))
        self.assertIn("(07/12)", summary["stops"][0]["start_time"])
        self.assertEqual(summary["stops"][0]["duration_min"], 420)
        conn.close()

    def test_python311_annotation_imports(self):
        """Ensure all eager type annotations in app/ are defined (Render uses Python 3.11)."""
        builtin_names = set(dir(builtins))
        app_root = _ROOT_DIR / "app"
        missing = []
        for path in sorted(app_root.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            if any(
                isinstance(n, ast.ImportFrom)
                and n.module == "__future__"
                and any(a.name == "annotations" for a in n.names)
                for n in tree.body
            ):
                continue
            defined = set(builtin_names)
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    defined.add(node.name)
                elif isinstance(node, ast.Import):
                    for a in node.names:
                        defined.add(a.asname or a.name.split(".")[0])
                elif isinstance(node, ast.ImportFrom):
                    for a in node.names:
                        defined.add(a.asname or a.name)
                elif isinstance(node, ast.Assign):
                    for t in node.targets:
                        if isinstance(t, ast.Name):
                            defined.add(t.id)
                elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                    defined.add(node.target.id)

            def check_ann(ann, lineno, p=path, d=defined):
                if ann is None:
                    return
                for sub in ast.walk(ann):
                    if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Load) and sub.id not in d:
                        missing.append(f"{p.name}:{lineno} -> {sub.id}")

            for node in tree.body:
                if isinstance(node, ast.AnnAssign):
                    check_ann(node.annotation, node.lineno)
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for arg in node.args.posonlyargs + node.args.args + node.args.kwonlyargs:
                        check_ann(arg.annotation, node.lineno)
                    check_ann(node.returns, node.lineno)
                elif isinstance(node, ast.ClassDef):
                    for item in node.body:
                        if isinstance(item, ast.AnnAssign):
                            check_ann(item.annotation, item.lineno)
                        elif isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            for arg in item.args.posonlyargs + item.args.args + item.args.kwonlyargs:
                                check_ann(arg.annotation, item.lineno)
                            check_ann(item.returns, item.lineno)
        self.assertEqual(missing, [], f"Missing typing imports for Python 3.11: {missing}")

    def test_monthly_forecast_and_weekly_life_score(self):
        conn = sqlite3.connect(":memory:", check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE transactions (id INTEGER PRIMARY KEY, date TEXT, month TEXT, type TEXT, amount REAL, category TEXT);
            CREATE TABLE category_budgets (category TEXT PRIMARY KEY, monthly_limit REAL);
            CREATE TABLE habits (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE habit_logs (id INTEGER PRIMARY KEY, habit_id INTEGER, date TEXT, status INTEGER);
            CREATE TABLE todos (id INTEGER PRIMARY KEY, status TEXT, completed_at TEXT, due_date TEXT);
            CREATE TABLE english_sessions (id TEXT PRIMARY KEY, date TEXT);
            CREATE TABLE english_vocab (id TEXT PRIMARY KEY, date_added TEXT);
            CREATE TABLE journal_entries (id INTEGER PRIMARY KEY, date TEXT);
            CREATE TABLE daily_activity_logs (id INTEGER PRIMARY KEY, date TEXT);
            CREATE TABLE location_points (id INTEGER PRIMARY KEY, date TEXT);

            INSERT INTO category_budgets VALUES ('Food', 1000000);
            INSERT INTO transactions VALUES (1, '2026-12-08', '2026-12', 'expense', 850000, 'Food');
            INSERT INTO habits VALUES (1, 'Exercise');
            INSERT INTO habit_logs VALUES (1, 1, '2026-12-08', 1);
            INSERT INTO todos VALUES (1, 'completed', '2026-12-08', '2026-12-08');
            INSERT INTO english_sessions VALUES ('s1', '2026-12-08');
            INSERT INTO journal_entries VALUES (1, '2026-12-08');
            INSERT INTO location_points VALUES (1, '2026-12-08');
            """
        )
        fc = compute_monthly_forecast(conn, "2026-12")
        self.assertEqual(fc["net_spent"], 850000)
        self.assertEqual(len(fc["warning_categories"]), 1)
        self.assertEqual(fc["warning_categories"][0]["category"], "Food")

        import datetime
        ls = compute_weekly_life_score(conn, today_vn=datetime.date(2026, 12, 8))
        self.assertGreater(ls["total_score"], 0.0)
        self.assertLessEqual(ls["total_score"], 100.0)
        txt = format_weekly_life_score_text(ls)
        self.assertIn("Weekly Life Score", txt)
        self.assertNotIn("**", txt)
        conn.close()

    def test_health_parsers(self):
        from app.routers.health import _parse_float, _parse_int, _parse_hhmm, _format_sleep_vn, _normalize_date, _parse_hr_series, _parse_hr_pairs

        self.assertEqual(_parse_int("10,245 bước"), 10245)
        self.assertEqual(_parse_float("420.5 kcal"), 420.5)
        self.assertIsNone(_parse_int(""))
        self.assertEqual(_parse_hhmm("05:48"), "05:48")
        self.assertEqual(_parse_hhmm("2026-12-08 05:48:00"), "05:48")
        self.assertEqual(_parse_hhmm("5:48 AM"), "05:48")
        self.assertEqual(_parse_hhmm("10:30 PM"), "22:30")
        self.assertEqual(_format_sleep_vn(450), "7 giờ 30 phút")
        self.assertEqual(_format_sleep_vn(420), "7 giờ")
        self.assertEqual(_format_sleep_vn(45), "45 phút")
        self.assertEqual(_format_sleep_vn(0), "--")
        self.assertEqual(_normalize_date("7/12/26, 12:00"), "2026-12-07")

        pts = _parse_hr_series("08:30=74\n07:00=62\n14:15 95 bpm\n00:00=0")
        self.assertEqual(
            pts,
            [
                {"t": "07:00", "min": 62, "max": 62, "bpm": 62},
                {"t": "08:30", "min": 74, "max": 74, "bpm": 74},
                {"t": "14:15", "min": 95, "max": 95, "bpm": 95},
            ],
        )

        pairs = _parse_hr_pairs("07:05\n07:45\n08:15", "60\n80\n78 bpm")
        self.assertEqual(
            pairs,
            [
                {"t": "07:00", "min": 60, "max": 80, "bpm": 70},
                {"t": "08:00", "min": 78, "max": 78, "bpm": 78},
            ],
        )

    def test_health_upsert_and_autotick(self):
        from app.routers.health import upsert_health_metrics

        conn = sqlite3.connect(":memory:", check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE health_metrics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT NOT NULL UNIQUE,
                steps INTEGER DEFAULT 0,
                sleep_minutes INTEGER DEFAULT 0,
                bed_time TEXT DEFAULT '',
                wake_time TEXT DEFAULT '',
                resting_hr INTEGER DEFAULT 0,
                avg_hr INTEGER DEFAULT 0,
                active_calories REAL DEFAULT 0,
                distance_km REAL DEFAULT 0,
                workout_minutes INTEGER DEFAULT 0,
                water_ml INTEGER DEFAULT 0,
                hr_series TEXT DEFAULT '',
                steps_series TEXT DEFAULT '',
                calories_series TEXT DEFAULT '',
                sleep_stages TEXT DEFAULT '',
                ai_review TEXT DEFAULT '',
                source TEXT DEFAULT 'apple_health',
                raw_json TEXT DEFAULT '',
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE habits (
                id INTEGER PRIMARY KEY,
                name TEXT,
                streak INTEGER DEFAULT 0,
                best_streak INTEGER DEFAULT 0,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE habit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                habit_id INTEGER,
                date TEXT,
                status INTEGER,
                UNIQUE(habit_id, date)
            );
            CREATE TABLE deleted_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                table_name TEXT,
                record_uid TEXT
            );
            INSERT INTO habits (id, name) VALUES (1, 'wake up before 6am');
            INSERT INTO habits (id, name) VALUES (2, '10.000 steps (previous day)');
            INSERT INTO habits (id, name) VALUES (3, 'keep diary');
            """
        )

        # Morning sync: sleep & wake time
        m1, ticked1 = upsert_health_metrics(
            conn,
            {"date": "2026-12-07", "sleep_minutes": 440, "wake_time": "05:45", "source": "mi_band"},
        )
        self.assertEqual(m1["sleep_minutes"], 440)
        self.assertEqual(ticked1, ["wake up before 6am"])

        # Evening/next-day sync: steps >= 10k for previous day -> ticks today's checklist for (previous day)
        m2, ticked2 = upsert_health_metrics(
            conn,
            {"date": "2026-12-07", "steps": "10,500 bước", "active_calories": 410},
        )
        self.assertEqual(m2["sleep_minutes"], 440)
        self.assertEqual(m2["steps"], 10500)
        self.assertEqual(ticked2, ["10.000 steps (previous day)"])
        log_row = conn.execute("SELECT date FROM habit_logs WHERE habit_id = 2").fetchone()
        self.assertEqual(log_row["date"], "2026-12-08")

        from app.ai.daily_journal import auto_tick_diary_habit
        d_ticked = auto_tick_diary_habit(conn, "2026-12-08")
        self.assertEqual(d_ticked, ["keep diary"])

        # Daily score (700 kcal target) & Doctor Review check
        from app.routers.health import compute_daily_health_score, _build_period_analytics, _build_deterministic_doctor_review
        sc = compute_daily_health_score({"steps": 10000, "sleep_minutes": 450, "active_calories": 700, "resting_hr": 62})
        self.assertEqual(sc["total"], 100)
        self.assertEqual(sc["label_en"], "Excellent")
        sc_half = compute_daily_health_score({"steps": 0, "sleep_minutes": 0, "active_calories": 350, "resting_hr": 0})
        self.assertEqual(sc_half["breakdown"]["calories"], 8)
        rev = _build_deterministic_doctor_review({"date": "2026-12-08", "steps": 10406, "sleep_minutes": 390, "bed_time": "22:31", "wake_time": "05:01", "active_calories": 781, "avg_hr": 75})
        self.assertTrue(rev["overview"] and rev["steps"] and rev["sleep"] and rev["heart_rate"] and rev["calories"])
        self.assertGreater(len(rev["recommendations"]), 0)
        ana = _build_period_analytics([{"date": "2026-12-07", "steps": 7500, "sleep_minutes": 420, "active_calories": 400, "bed_time": "22:30", "wake_time": "05:30"}], "2026-12-07")
        self.assertEqual(len(ana["steps"]["week"]["values"]), 7)
        self.assertEqual(len(ana["steps"]["year"]["values"]), 12)
        self.assertEqual(len(ana["sleep_schedule"]), 1)

        from app.routers.health import _parse_hourly_metric_series
        hs_arr = _parse_hourly_metric_series([0, 0, 0, 0, 0, 0, 400, 1200])
        self.assertEqual(len(hs_arr), 8)
        self.assertEqual(hs_arr[7], {"hour": 7, "time": "07:00", "value": 1200.0})
        hs_str = _parse_hourly_metric_series("0\n120\n350.5")
        self.assertEqual(hs_str[2]["value"], 350.5)

        m_hourly, _ = upsert_health_metrics(
            conn,
            {
                "date": "2026-12-09",
                "steps_series": [0, 0, 0, 0, 0, 0, 0, 500, 1500],
                "calories_series": [{"time": "07:00", "value": 45}, {"time": "08:00", "value": 120}],
            },
        )
        self.assertEqual(m_hourly["steps"], 2000)
        self.assertEqual(m_hourly["active_calories"], 165.0)
        ana_y = _build_period_analytics(
            [
                {"date": "2026-12-07", "steps": 7500, "active_calories": 400},
                {"date": "2026-12-08", "steps": 10000, "active_calories": 600},
            ],
            "2026-12-08",
        )
        self.assertEqual(ana_y["steps"]["year"]["values"][-1], 17500.0)
        self.assertEqual(ana_y["active_calories"]["year"]["values"][-1], 1000.0)
        conn.close()

    def test_sleep_window_and_garbage_activity_log_filter(self):
        from app.routers.health import _calc_sleep_minutes_from_window
        from app.ai.telegram_bot import is_garbage_activity_log

        self.assertEqual(_calc_sleep_minutes_from_window("22:31", "05:01"), 390)
        self.assertTrue(is_garbage_activity_log("User asked for today's route. Logged GPS data."))
        self.assertFalse(is_garbage_activity_log("Đang đi ăn trưa cùng bạn"))

    def test_hust_exams_table_and_telegram_add_exam(self):
        import tempfile
        from unittest.mock import patch
        from app.ai import telegram_bot
        from app.routers.hust_academic import _load_upcoming_hust_exams

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "test_exams.db")

            def _make_conn():
                c = sqlite3.connect(db_path)
                c.row_factory = sqlite3.Row
                return c

            c_init = _make_conn()
            c_init.executescript(
                """
                CREATE TABLE hust_exams (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    course_code TEXT DEFAULT '',
                    course_name TEXT NOT NULL,
                    exam_type TEXT DEFAULT 'midterm',
                    date TEXT DEFAULT '',
                    start_time TEXT DEFAULT '',
                    end_time TEXT DEFAULT '',
                    location TEXT DEFAULT '',
                    topics TEXT DEFAULT '',
                    notes TEXT DEFAULT '',
                    source TEXT DEFAULT 'telegram',
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE calendar_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    date TEXT NOT NULL,
                    start_time TEXT DEFAULT '',
                    end_time TEXT DEFAULT '',
                    location TEXT DEFAULT '',
                    category TEXT DEFAULT 'Personal',
                    color TEXT DEFAULT '#6F7C6B',
                    is_all_day INTEGER DEFAULT 0,
                    reminder_minutes INTEGER DEFAULT 30
                );
                """
            )
            c_init.commit()
            c_init.close()

            with patch.object(telegram_bot, "get_db_connection", side_effect=_make_conn):
                mutated, notes = telegram_bot._execute_bot_actions([
                    {
                        "type": "add_exam",
                        "course_name": "Giải tích 3",
                        "course_code": "MI1131",
                        "exam_type": "midterm",
                        "date": "2027-01-15",
                        "start_time": "09:00",
                        "location": "D9-301",
                        "topics": "Chương 1-3: Chuỗi số, chuỗi lũy thừa, tích phân bội",
                    }
                ])
                self.assertTrue(mutated)
                self.assertTrue(any("Giữa kì" in n and "Giải tích 3" in n for n in notes))

            c_chk = _make_conn()
            exams = _load_upcoming_hust_exams(c_chk)
            self.assertEqual(len(exams), 1)
            self.assertEqual(exams[0]["exam_type"], "midterm")
            self.assertEqual(exams[0]["exam_type_label"], "Giữa kì")
            self.assertEqual(exams[0]["course_code"], "MI1131")
            self.assertIn("Chuỗi số", exams[0]["topics"])
            self.assertIsNotNone(exams[0]["days_until"])

            cal_row = c_chk.execute("SELECT title, location FROM calendar_events").fetchone()
            self.assertIsNotNone(cal_row)
            self.assertIn("Thi Giữa kì: Giải tích 3", cal_row["title"])
            self.assertEqual(cal_row["location"], "D9-301")
            c_chk.close()

    def test_subscription_renewal_history_and_sepay_match(self):
        from app.routers.subscriptions import find_subscription_renewal_candidates, confirm_subscription_renewal

        conn = sqlite3.connect(":memory:", check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE subscriptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                amount REAL NOT NULL,
                billing_cycle TEXT NOT NULL DEFAULT 'monthly',
                start_date TEXT NOT NULL,
                end_date TEXT NOT NULL,
                category TEXT DEFAULT 'Bills & Utilities',
                status TEXT DEFAULT 'active',
                notes TEXT DEFAULT '',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE subscription_renewals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                subscription_id INTEGER NOT NULL,
                renewed_date TEXT NOT NULL,
                amount REAL NOT NULL,
                tx_id INTEGER,
                note TEXT DEFAULT '',
                source TEXT DEFAULT 'manual',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            INSERT INTO subscriptions (id, name, amount, billing_cycle, start_date, end_date, status)
            VALUES (1, 'ElevenLabs Starter', 175000, 'monthly', '2026-11-09', '2026-12-09', 'active');
            """
        )

        cands = find_subscription_renewal_candidates(
            conn,
            [
                {"id": 101, "type": "expense", "amount": 182000, "date": "2026-12-09", "description": "ELEVENLABS.IO CARD 1234", "raw_description": "MB ELEVENLABS.IO"},
                {"id": 102, "type": "expense", "amount": 35000, "date": "2026-12-09", "description": "HIGHLANDS COFFEE", "raw_description": ""},
            ],
        )
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0]["subscription_id"], 1)
        self.assertEqual(cands[0]["tx_amount"], 182000.0)
        self.assertEqual(cands[0]["new_end_date"], "2027-01-09")

        res = confirm_subscription_renewal(
            conn, 1, renewed_date="2026-12-09", amount=182000, tx_id=101, note="ELEVENLABS.IO", source="sepay_confirmed"
        )
        conn.commit()
        self.assertTrue(res["price_changed"])
        self.assertEqual(res["new_amount"], 182000.0)
        sub_row = conn.execute("SELECT amount, start_date, end_date FROM subscriptions WHERE id = 1").fetchone()
        self.assertEqual(float(sub_row["amount"]), 182000.0)
        self.assertEqual(sub_row["end_date"], "2027-01-09")
        ren_row = conn.execute("SELECT renewed_date, amount, source FROM subscription_renewals WHERE subscription_id = 1").fetchone()
        self.assertEqual(ren_row["renewed_date"], "2026-12-09")
        self.assertEqual(float(ren_row["amount"]), 182000.0)
        self.assertEqual(ren_row["source"], "sepay_confirmed")

        # Same-day split fee charge (+5500) merges into existing renewal without advancing cycle again
        fee_res = confirm_subscription_renewal(
            conn, 1, renewed_date="2026-12-09", amount=5500, tx_id=103, note="ELEVENLABS.IO", source="sepay_confirmed"
        )
        conn.commit()
        self.assertTrue(fee_res["merged_fee"])
        self.assertEqual(fee_res["new_amount"], 187500.0)
        self.assertEqual(fee_res["end_date"], "2027-01-09")
        all_rens = conn.execute("SELECT amount FROM subscription_renewals WHERE subscription_id = 1").fetchall()
        self.assertEqual(len(all_rens), 1)
        self.assertEqual(float(all_rens[0]["amount"]), 187500.0)

        # Batch grouping of split base + fee transactions
        conn.execute("UPDATE subscriptions SET start_date = '2026-12-09', end_date = '2027-01-09', amount = 175000 WHERE id = 1")
        conn.execute("DELETE FROM subscription_renewals")
        batch_cands = find_subscription_renewal_candidates(
            conn,
            [
                {"id": 201, "type": "expense", "amount": 122546, "date": "2027-01-09", "description": "ELEVENLABS.IO CARD", "raw_description": ""},
                {"id": 202, "type": "expense", "amount": 5500, "date": "2027-01-09", "description": "ELEVENLABS.IO CARD", "raw_description": ""},
            ],
        )
        self.assertEqual(len(batch_cands), 1)
        self.assertEqual(batch_cands[0]["tx_amount"], 128046.0)
        conn.close()

    def test_live_eta_calculation(self):
        import datetime
        from app.routers.location import compute_live_eta_to_places

        conn = sqlite3.connect(":memory:", check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE saved_places (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                lat REAL NOT NULL,
                lon REAL NOT NULL,
                radius_m INTEGER DEFAULT 150
            );
            CREATE TABLE location_points (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tst INTEGER NOT NULL,
                date TEXT NOT NULL,
                time TEXT NOT NULL,
                lat REAL NOT NULL,
                lon REAL NOT NULL,
                vel INTEGER DEFAULT 0,
                place_name TEXT DEFAULT ''
            );
            INSERT INTO saved_places (name, lat, lon, radius_m) VALUES ('HUST', 21.0045, 105.8431, 350);
            INSERT INTO saved_places (name, lat, lon, radius_m) VALUES ('Test Dest', 21.0500, 105.8800, 150);
            """
        )
        vn_tz = datetime.timezone(datetime.timedelta(hours=7))
        now_vn = datetime.datetime(2026, 12, 9, 15, 0, tzinfo=vn_tz)
        conn.execute(
            "INSERT INTO location_points (tst, date, time, lat, lon, place_name) VALUES (?, ?, ?, ?, ?, ?)",
            (int(now_vn.timestamp()), "2026-12-09", "15:00", 21.0045, 105.8431, "HUST"),
        )
        eta = compute_live_eta_to_places(conn, now_vn=now_vn)
        self.assertEqual(eta["now_time"], "15:00")
        dest_item = next(x for x in eta["eta_to_places"] if x["place"] == "Test Dest")
        self.assertFalse(dest_item["already_there"])
        self.assertGreater(dest_item["road_km_est"], 5.0)
        self.assertGreater(dest_item["eta_minutes"], 10)
        self.assertNotEqual(dest_item["eta_time"], "15:00")
        conn.close()

    def test_ai_context_academic_and_free_hours(self):
        import datetime
        from unittest.mock import patch
        from app.ai import telegram_bot

        # 1. Test _compute_weekly_free_hours directly
        events = [
            {"date": "2026-12-10", "start_time": "08:00", "end_time": "10:00", "title": "Math"},
            {"date": "2026-12-10", "start_time": "09:30", "end_time": "11:00", "title": "Overlap"},
            {"date": "2026-12-11", "start_time": "06:00", "end_time": "08:00", "title": "Early"},
        ]
        free_res = telegram_bot._compute_weekly_free_hours(
            events, "2026-12-10", days=7, wake_hour=7, sleep_hour=23
        )
        self.assertEqual(free_res["days"], 7)
        self.assertEqual(len(free_res["daily"]), 7)
        day0 = free_res["daily"][0]
        self.assertEqual(day0["date"], "2026-12-10")
        self.assertEqual(day0["busy_hours"], 3.0)
        self.assertEqual(day0["free_hours"], 13.0)
        self.assertEqual(day0["free_slots"], ["07:00-08:00", "11:00-23:00"])
        day1 = free_res["daily"][1]
        self.assertEqual(day1["busy_hours"], 1.0)
        self.assertEqual(day1["free_hours"], 15.0)
        self.assertEqual(free_res["total_free_hours"], round(13.0 + 15.0 + 5 * 16.0, 2))

        # 2. Test _load_ai_context with in-memory DB
        raw_conn = sqlite3.connect(":memory:")
        raw_conn.row_factory = sqlite3.Row
        raw_conn.executescript(
            """
            CREATE TABLE todos (id INTEGER PRIMARY KEY, title TEXT, due_date TEXT, priority TEXT, category TEXT, status TEXT, completed_at TEXT);
            CREATE TABLE habits (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE habit_logs (id INTEGER PRIMARY KEY, habit_id INTEGER, date TEXT, status INTEGER);
            CREATE TABLE notes (id INTEGER PRIMARY KEY, title TEXT, content TEXT, category TEXT, is_pinned INTEGER DEFAULT 0, updated_at TEXT);
            CREATE TABLE hust_profile (id INTEGER PRIMARY KEY, student_name TEXT, student_id TEXT, class_name TEXT, cohort TEXT, program_name TEXT, school_name TEXT, student_email TEXT, admission_year TEXT, high_school TEXT, hometown TEXT, current_semester TEXT, selected_module TEXT, target_cpa REAL, total_required_credits INTEGER);
            CREATE TABLE hust_courses (id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT, credits INTEGER, module_group TEXT, module_tags TEXT DEFAULT '', recommended_term INTEGER DEFAULT 1, is_elective INTEGER DEFAULT 0, status TEXT, semester TEXT, qt_score REAL, exam_score REAL, letter_grade TEXT, grade_point REAL, class_code TEXT DEFAULT '', schedule_info TEXT DEFAULT '', notes TEXT DEFAULT '');
            CREATE TABLE hust_exams (id INTEGER PRIMARY KEY, course_code TEXT, course_name TEXT, exam_type TEXT, date TEXT, start_time TEXT, end_time TEXT, location TEXT, topics TEXT, notes TEXT);
            CREATE TABLE daily_activity_logs (id INTEGER PRIMARY KEY, date TEXT, time TEXT, content TEXT);
            CREATE TABLE health_metrics (id INTEGER PRIMARY KEY, date TEXT, steps INTEGER, sleep_minutes INTEGER, bed_time TEXT, wake_time TEXT, resting_hr INTEGER, active_calories INTEGER, distance_km REAL, workout_minutes INTEGER, source TEXT);
            CREATE TABLE transactions (id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, month TEXT, week TEXT, type TEXT, amount REAL, category TEXT, description TEXT);
            CREATE TABLE english_sessions (id INTEGER PRIMARY KEY, date TEXT);
            CREATE TABLE calendar_events (id INTEGER PRIMARY KEY, date TEXT, start_time TEXT, end_time TEXT, title TEXT, location TEXT, description TEXT);
            CREATE TABLE subscriptions (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, amount REAL, billing_cycle TEXT, start_date TEXT, end_date TEXT, category TEXT, status TEXT, notes TEXT);
            CREATE TABLE location_points (id INTEGER PRIMARY KEY, tst INTEGER, date TEXT, time TEXT, lat REAL, lon REAL, vel INTEGER DEFAULT 0, place_name TEXT DEFAULT '');
            CREATE TABLE saved_places (id INTEGER PRIMARY KEY, name TEXT, lat REAL, lon REAL, radius_m INTEGER DEFAULT 150);
            CREATE TABLE category_budgets (id INTEGER PRIMARY KEY, category TEXT, monthly_limit REAL);
            """
        )

        today = datetime.date(2026, 12, 9)
        today_str = today.isoformat()
        month_str = "2026-12"
        tomorrow_str = "2026-12-10"

        raw_conn.execute(
            "INSERT INTO hust_profile (id, student_name, cohort, program_name, current_semester, selected_module, target_cpa, total_required_credits) VALUES (1, 'Test', 'K70', 'Mechatronics', '20261', 'MOD1', 3.2, 132)"
        )
        # 1 completed course (3 cr, C = 2.0) and 1 in-progress course (3 cr)
        raw_conn.execute(
            "INSERT INTO hust_courses (code, name, credits, module_group, status, semester, letter_grade, grade_point) VALUES ('MI1111', 'Giai tich 1', 3, 'DC', 'completed', '20251', 'C', 2.0)"
        )
        raw_conn.execute(
            "INSERT INTO hust_courses (code, name, credits, module_group, status, semester) VALUES ('MI1121', 'Giai tich 2', 3, 'DC', 'in_progress', '20261')"
        )
        # 18 transactions in month_str (17 expense + 1 refund)
        for i in range(17):
            raw_conn.execute(
                "INSERT INTO transactions (date, month, week, type, amount, category, description) VALUES (?, ?, ?, 'expense', ?, 'Food', ?)",
                (today_str, month_str, "2026-W50", 10000.0, f"Meal {i}"),
            )
        raw_conn.execute(
            "INSERT INTO transactions (date, month, week, type, amount, category, description) VALUES (?, ?, ?, 'income', ?, 'Refund / Excluded', 'Refund meal')",
            (today_str, month_str, "2026-W50", 10000.0),
        )
        # Subscriptions: Monthly 100k, Quarterly 300k (=100k/mo), Yearly 1.2M (=100k/mo), Paused 500k (excluded)
        raw_conn.executemany(
            "INSERT INTO subscriptions (name, amount, billing_cycle, start_date, end_date, category, status, notes) VALUES (?, ?, ?, ?, ?, ?, ?, '')",
            [
                ("Sub M", 100000, "Monthly", "2026-01-01", "2026-12-31", "Bills", "Active"),
                ("Sub Q", 300000, "Quarterly", "2026-01-01", "2026-12-31", "Bills", "active"),
                ("Sub Y", 1200000, "Yearly", "2026-01-01", "2026-12-31", "Bills", "Active"),
                ("Sub Paused", 500000, "Monthly", "2026-01-01", "2026-12-31", "Bills", "Paused"),
            ],
        )
        raw_conn.execute(
            "INSERT INTO calendar_events (date, start_time, end_time, title, location, description) VALUES (?, '08:00', '10:00', 'Class', 'D3', '')",
            (tomorrow_str,),
        )
        raw_conn.commit()

        class _NoCloseConn:
            def __init__(self, inner):
                self._inner = inner

            def __getattr__(self, name):
                return getattr(self._inner, name)

            def close(self):
                pass

        with (
            patch.object(telegram_bot, "get_db_connection", return_value=_NoCloseConn(raw_conn)),
            patch.object(telegram_bot, "_get_vn_today", return_value=today),
            patch.object(telegram_bot, "_fetch_hanoi_weather_cached", return_value={"temp_c": 22.0, "condition": "Ít mây"}),
            patch("app.routers.hust_academic.ensure_hust_seeded"),
            patch.object(telegram_bot, "_build_finance_summary", return_value="Mock summary"),
        ):
            ctx = telegram_bot._load_ai_context()

        raw_conn.close()

        self.assertIn("hust_academic", ctx)
        ha = ctx["hust_academic"]
        self.assertEqual(ha["cpa"], 2.0)
        self.assertEqual(ha["earned_credits"], 3)
        self.assertEqual(ha["in_progress_credits"], 3)
        self.assertEqual(ha["max_possible_cpa_this_term"], 3.0)
        self.assertEqual(len(ha["completed_courses"]), 1)
        self.assertEqual(len(ha["retake_suggestions"]), 1)

        self.assertEqual(len(ctx["month_transactions"]), 18)
        self.assertEqual(len(ctx["recent_transactions"]), 15)
        self.assertTrue(any(tx.get("is_refund") == 1 for tx in ctx["month_transactions"]))

        self.assertEqual(ctx["active_subscriptions_monthly_total"], 300000)
        self.assertEqual(len(ctx["active_subscriptions"]), 3)

        self.assertIn("weekly_free_hours", ctx)
        self.assertEqual(ctx["weekly_free_hours"]["daily"][0]["date"], tomorrow_str)
        self.assertEqual(ctx["weekly_free_hours"]["daily"][0]["free_hours"], 14.0)

    def test_commute_lifecycle_and_eta(self):
        import datetime
        from unittest.mock import patch
        from app.routers import commute

        conn = sqlite3.connect(":memory:", check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE saved_places (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                lat REAL NOT NULL,
                lon REAL NOT NULL,
                radius_m INTEGER DEFAULT 150
            );
            CREATE TABLE location_points (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tst INTEGER NOT NULL,
                date TEXT NOT NULL,
                time TEXT NOT NULL,
                lat REAL NOT NULL,
                lon REAL NOT NULL,
                acc INTEGER DEFAULT 0,
                vel INTEGER DEFAULT 0,
                place_name TEXT DEFAULT ''
            );
            CREATE TABLE commute_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT NOT NULL,
                direction TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'on_bus',
                board_time TEXT DEFAULT '',
                board_tst INTEGER DEFAULT 0,
                board_lat REAL DEFAULT 0,
                board_lon REAL DEFAULT 0,
                board_place TEXT DEFAULT '',
                alight_time TEXT DEFAULT '',
                alight_tst INTEGER DEFAULT 0,
                alight_lat REAL DEFAULT 0,
                alight_lon REAL DEFAULT 0,
                alight_place TEXT DEFAULT '',
                arrive_time TEXT DEFAULT '',
                arrive_tst INTEGER DEFAULT 0,
                arrive_lat REAL DEFAULT 0,
                arrive_lon REAL DEFAULT 0,
                arrive_place TEXT DEFAULT '',
                bus_duration_min REAL DEFAULT 0,
                bus_distance_km REAL DEFAULT 0,
                bus_avg_speed_kmh REAL DEFAULT 0,
                jam_minutes REAL DEFAULT 0,
                traffic_level TEXT DEFAULT 'unknown',
                traffic_delay_min REAL DEFAULT 0,
                traffic_summary TEXT DEFAULT '',
                walk_duration_min REAL DEFAULT 0,
                walk_distance_m REAL DEFAULT 0,
                walk_avg_speed_kmh REAL DEFAULT 0,
                total_duration_min REAL DEFAULT 0,
                day_of_week INTEGER DEFAULT 0,
                hour_slot TEXT DEFAULT '',
                sample_count INTEGER DEFAULT 0,
                notes TEXT DEFAULT '',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE commute_samples (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id INTEGER NOT NULL,
                phase TEXT NOT NULL DEFAULT 'on_bus',
                tst INTEGER NOT NULL,
                time TEXT DEFAULT '',
                lat REAL NOT NULL,
                lon REAL NOT NULL,
                vel_kmh REAL DEFAULT 0,
                acc INTEGER DEFAULT 0,
                dist_to_dest_m REAL DEFAULT 0,
                traffic_level TEXT DEFAULT 'clear',
                traffic_delay_min REAL DEFAULT 0,
                map_eta_min REAL DEFAULT 0,
                road_name TEXT DEFAULT '',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE commute_stops (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                direction TEXT NOT NULL,
                stop_type TEXT NOT NULL,
                name TEXT DEFAULT '',
                lat REAL NOT NULL,
                lon REAL NOT NULL,
                sample_count INTEGER DEFAULT 1,
                avg_walk_m REAL DEFAULT 0,
                avg_walk_min REAL DEFAULT 0,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(direction, stop_type)
            );
            INSERT INTO saved_places (name, lat, lon, radius_m) VALUES ('Đại học Bách khoa Hà Nội (HUST)', 21.0045, 105.8431, 350);
            INSERT INTO saved_places (name, lat, lon, radius_m) VALUES ('Home', 20.9951, 105.9453, 300);
            """
        )

        vn_tz = datetime.timezone(datetime.timedelta(hours=7))
        t0 = datetime.datetime(2026, 12, 9, 17, 0, tzinfo=vn_tz)
        conn.execute(
            "INSERT INTO location_points (tst, date, time, lat, lon, acc, vel, place_name) VALUES (?, ?, ?, ?, ?, 8, 0, 'Đại học Bách khoa Hà Nội (HUST)')",
            (int(t0.timestamp()), "2026-12-09", "17:00", 21.0045, 105.8431),
        )
        conn.commit()

        mock_route = {"distance_m": 5000.0, "duration_min": 18.0, "no_traffic_min": 14.0, "traffic_delay_min": 4.0, "traffic_level": "heavy", "provider": "osrm"}
        with (
            patch.object(commute, "query_route_traffic", return_value=mock_route),
            patch.object(commute, "_reverse_road_name", return_value="Giải Phóng, Hai Bà Trưng"),
        ):
            start_res = commute.start_bus_trip(conn, now_vn=t0)
            self.assertTrue(start_res["ok"])
            self.assertEqual(start_res["direction"], "hust_to_home")
            sid = start_res["session_id"]

            # Simulate 2 GPS points on bus: fast 28 km/h then jammed 2 km/h
            t1 = t0 + datetime.timedelta(minutes=5)
            commute.process_location_point_for_commute(conn, {"tst": int(t1.timestamp()), "time": "17:05", "lat": 21.0010, "lon": 105.8800, "acc": 8, "vel": 28}, now_vn=t1)
            t2 = t0 + datetime.timedelta(minutes=10)
            res2 = commute.process_location_point_for_commute(conn, {"tst": int(t2.timestamp()), "time": "17:10", "lat": 21.0005, "lon": 105.8810, "acc": 8, "vel": 2}, now_vn=t2)
            self.assertTrue(res2["active"])

            eta_mid = commute.compute_commute_eta(conn, now_vn=t2)
            self.assertEqual(eta_mid["active_status"], "on_bus")
            self.assertGreater(eta_mid["total_eta_min"], 0)

            # Alight bus ~900m from Home
            t3 = t0 + datetime.timedelta(minutes=25)
            conn.execute(
                "INSERT INTO location_points (tst, date, time, lat, lon, acc, vel, place_name) VALUES (?, ?, ?, ?, ?, 8, 4, '')",
                (int(t3.timestamp()), "2026-12-09", "17:25", 20.9951, 105.9366),
            )
            conn.commit()
            al_res = commute.alight_bus_trip(conn, now_vn=t3)
            self.assertTrue(al_res["ok"])
            self.assertGreater(al_res["jam_minutes"], 0)

            stop_row = conn.execute("SELECT * FROM commute_stops WHERE direction = 'hust_to_home' AND stop_type = 'alight'").fetchone()
            self.assertIsNotNone(stop_row)

            # Walk halfway and then arrive inside Home radius (300m)
            t4 = t3 + datetime.timedelta(minutes=5)
            commute.process_location_point_for_commute(conn, {"tst": int(t4.timestamp()), "time": "17:30", "lat": 20.9951, "lon": 105.9410, "acc": 7, "vel": 5}, now_vn=t4)
            t5 = t3 + datetime.timedelta(minutes=11)
            fin_res = commute.process_location_point_for_commute(conn, {"tst": int(t5.timestamp()), "time": "17:36", "lat": 20.9951, "lon": 105.9453, "acc": 6, "vel": 4}, now_vn=t5)
            self.assertTrue(fin_res.get("auto_completed"))
            self.assertIn("Home", fin_res.get("summary_text", ""))

            sess_row = conn.execute("SELECT status, walk_distance_m, walk_duration_min, total_duration_min FROM commute_sessions WHERE id = ?", (sid,)).fetchone()
            self.assertEqual(sess_row["status"], "completed")
            self.assertGreater(float(sess_row["walk_distance_m"]), 700.0)
            self.assertEqual(float(sess_row["walk_duration_min"]), 11.0)
            self.assertEqual(float(sess_row["total_duration_min"]), 36.0)
        conn.close()

    def test_commute_cache_weighted_eta_and_forgot_alight(self):
        import datetime
        from unittest.mock import patch
        from app.routers import commute

        commute._ROUTE_TRAFFIC_CACHE.clear()
        calls = {"n": 0}

        class _FakeResp:
            status_code = 200
            def json(self):
                return {"routes": [{"distance": 9500.0, "duration": 1500.0}]}

        class _FakeClient:
            def __init__(self, *a, **kw): pass
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def get(self, *a, **kw):
                calls["n"] += 1
                return _FakeResp()

        with patch.object(commute.httpx, "Client", _FakeClient):
            r1 = commute.query_route_traffic(21.0045, 105.8431, 20.9951, 105.9453, mode="bus")
            r2 = commute.query_route_traffic(21.00451, 105.84312, 20.99511, 105.94531, mode="bus")
        self.assertEqual(calls["n"], 1)
        self.assertEqual(r1["distance_m"], r2["distance_m"])

        # Weighted time-of-day + weekday/weekend ETA & forgot-alight detection
        conn = sqlite3.connect(":memory:", check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE saved_places (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, lat REAL NOT NULL, lon REAL NOT NULL, radius_m INTEGER DEFAULT 150);
            CREATE TABLE location_points (id INTEGER PRIMARY KEY AUTOINCREMENT, tst INTEGER NOT NULL, date TEXT NOT NULL, time TEXT NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL, acc INTEGER DEFAULT 0, vel INTEGER DEFAULT 0, place_name TEXT DEFAULT '');
            CREATE TABLE commute_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT NOT NULL, direction TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'on_bus',
                board_time TEXT DEFAULT '', board_tst INTEGER DEFAULT 0, board_lat REAL DEFAULT 0, board_lon REAL DEFAULT 0, board_place TEXT DEFAULT '',
                alight_time TEXT DEFAULT '', alight_tst INTEGER DEFAULT 0, alight_lat REAL DEFAULT 0, alight_lon REAL DEFAULT 0, alight_place TEXT DEFAULT '',
                arrive_time TEXT DEFAULT '', arrive_tst INTEGER DEFAULT 0, arrive_lat REAL DEFAULT 0, arrive_lon REAL DEFAULT 0, arrive_place TEXT DEFAULT '',
                bus_duration_min REAL DEFAULT 0, bus_distance_km REAL DEFAULT 0, bus_avg_speed_kmh REAL DEFAULT 0, jam_minutes REAL DEFAULT 0,
                traffic_level TEXT DEFAULT 'unknown', traffic_delay_min REAL DEFAULT 0, traffic_summary TEXT DEFAULT '',
                walk_duration_min REAL DEFAULT 0, walk_distance_m REAL DEFAULT 0, walk_avg_speed_kmh REAL DEFAULT 0, total_duration_min REAL DEFAULT 0,
                day_of_week INTEGER DEFAULT 0, hour_slot TEXT DEFAULT '', sample_count INTEGER DEFAULT 0, notes TEXT DEFAULT '',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE commute_samples (
                id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER NOT NULL, phase TEXT NOT NULL DEFAULT 'on_bus',
                tst INTEGER NOT NULL, time TEXT DEFAULT '', lat REAL NOT NULL, lon REAL NOT NULL, vel_kmh REAL DEFAULT 0, acc INTEGER DEFAULT 0,
                dist_to_dest_m REAL DEFAULT 0, traffic_level TEXT DEFAULT 'clear', traffic_delay_min REAL DEFAULT 0, map_eta_min REAL DEFAULT 0,
                road_name TEXT DEFAULT '', created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE commute_stops (
                id INTEGER PRIMARY KEY AUTOINCREMENT, direction TEXT NOT NULL, stop_type TEXT NOT NULL, name TEXT DEFAULT '',
                lat REAL NOT NULL, lon REAL NOT NULL, sample_count INTEGER DEFAULT 1, avg_walk_m REAL DEFAULT 0, avg_walk_min REAL DEFAULT 0,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP, UNIQUE(direction, stop_type)
            );
            INSERT INTO saved_places (name, lat, lon, radius_m) VALUES ('Đại học Bách khoa Hà Nội (HUST)', 21.0045, 105.8431, 350);
            INSERT INTO saved_places (name, lat, lon, radius_m) VALUES ('Home', 20.9951, 105.9453, 300);
            INSERT INTO commute_stops (direction, stop_type, lat, lon, sample_count, avg_walk_m, avg_walk_min) VALUES ('hust_to_home', 'alight', 20.9951, 105.9366, 3, 900, 11);
            """
        )
        # Seed 2 weekday 17:00 trips (~40m bus) and 1 weekend 09:00 trip (~20m bus)
        for dow, hr, bmin in [(2, "17:00", 40.0), (2, "17:00", 42.0), (6, "09:00", 20.0)]:
            conn.execute(
                "INSERT INTO commute_sessions (date, direction, status, bus_duration_min, total_duration_min, day_of_week, hour_slot) VALUES ('2026-12-08', 'hust_to_home', 'completed', ?, ?, ?, ?)",
                (bmin, bmin + 11.0, dow, hr),
            )
        vn_tz = datetime.timezone(datetime.timedelta(hours=7))
        t_wed = datetime.datetime(2026, 12, 9, 17, 15, tzinfo=vn_tz)  # Wednesday 17:15
        conn.execute("INSERT INTO location_points (tst, date, time, lat, lon, vel, place_name) VALUES (?, '2026-12-09', '17:00', 21.0045, 105.8431, 0, 'Đại học Bách khoa Hà Nội (HUST)')", (int(t_wed.timestamp()),))
        conn.commit()

        eta_idle = commute.compute_commute_eta(conn, target_direction="hust_to_home", now_vn=t_wed)
        self.assertEqual(eta_idle["matched_slot_trips"], 2)
        self.assertEqual(eta_idle["eta_confidence"], "medium")
        self.assertGreater(eta_idle["bus_eta_min"], 35.0)

        # Now start active on_bus session & simulate 2 walking-speed points near learned stop (>= 120s apart)
        with (
            patch.object(commute, "query_route_traffic", return_value={"distance_m": 9000.0, "duration_min": 25.0, "traffic_delay_min": 0.0, "traffic_level": "clear", "provider": "osrm"}),
            patch.object(commute, "_reverse_road_name", return_value="Đường Lý Thánh Tông"),
        ):
            st = commute.start_bus_trip(conn, now_vn=t_wed, direction_override="hust_to_home")
            self.assertTrue(st["ok"])
            t_w1 = t_wed + datetime.timedelta(minutes=20)
            commute.process_location_point_for_commute(conn, {"tst": int(t_w1.timestamp()), "time": "17:35", "lat": 20.9951, "lon": 105.9368, "acc": 6, "vel": 5}, now_vn=t_w1)
            t_w2 = t_w1 + datetime.timedelta(minutes=3)
            res_w2 = commute.process_location_point_for_commute(conn, {"tst": int(t_w2.timestamp()), "time": "17:38", "lat": 20.9951, "lon": 105.9390, "acc": 6, "vel": 5}, now_vn=t_w2)
            self.assertTrue(res_w2.get("suggest_alight"))
        conn.close()

    def test_location_compaction_old_stationary_points(self):
        import datetime
        from unittest.mock import patch
        from app.routers import location

        conn = sqlite3.connect(":memory:", check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE location_points (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tst INTEGER NOT NULL,
                date TEXT NOT NULL,
                time TEXT NOT NULL,
                lat REAL NOT NULL,
                lon REAL NOT NULL,
                vel INTEGER DEFAULT 0,
                place_name TEXT DEFAULT ''
            );
            """
        )
        # 40 days old: 5 stationary points at Home + 1 moved point, plus 1 recent point (2 days old)
        for i, (lat, lon, vel) in enumerate([
            (20.99510, 105.94530, 0),
            (20.99511, 105.94531, 0),
            (20.99512, 105.94531, 0),
            (21.00100, 105.94000, 25),
            (20.99510, 105.94530, 0),
        ]):
            conn.execute(
                "INSERT INTO location_points (tst, date, time, lat, lon, vel, place_name) VALUES (?, '2026-10-20', '10:00', ?, ?, ?, 'Home')",
                (1760000000 + i * 60, lat, lon, vel),
            )
        conn.execute(
            "INSERT INTO location_points (tst, date, time, lat, lon, vel, place_name) VALUES (1796600000, '2026-12-07', '10:00', 20.9951, 105.9453, 0, 'Home')"
        )
        conn.commit()

        with patch.object(location, "_get_vn_today", return_value=datetime.date(2026, 12, 9)):
            res = location.compact_old_location_points(conn, retention_days=30, min_dist_m=20.0)
        self.assertEqual(res["compacted_dates"], 1)
        self.assertEqual(res["deleted_points"], 2)
        rem_old = conn.execute("SELECT COUNT(*) FROM location_points WHERE date = '2026-10-20'").fetchone()[0]
        self.assertEqual(rem_old, 3)
        rem_new = conn.execute("SELECT COUNT(*) FROM location_points WHERE date = '2026-12-07'").fetchone()[0]
        self.assertEqual(rem_new, 1)
        conn.close()

    def test_telegram_and_owntracks_commute_webhook_e2e(self):
        import asyncio
        from unittest.mock import AsyncMock, patch
        from fastapi.testclient import TestClient
        from app.main import app
        from app.ai import telegram_bot
        from app.routers import commute

        conn = sqlite3.connect(":memory:", check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE saved_places (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, lat REAL NOT NULL, lon REAL NOT NULL, radius_m INTEGER DEFAULT 150);
            CREATE TABLE location_points (id INTEGER PRIMARY KEY AUTOINCREMENT, tst INTEGER NOT NULL, date TEXT NOT NULL, time TEXT NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL, acc INTEGER DEFAULT 0, alt INTEGER DEFAULT 0, vel INTEGER DEFAULT 0, batt INTEGER DEFAULT -1, tid TEXT DEFAULT '', device TEXT DEFAULT '', trigger TEXT DEFAULT '', place_name TEXT DEFAULT '', UNIQUE(tst, lat, lon));
            CREATE TABLE commute_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT NOT NULL, direction TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'on_bus',
                board_time TEXT DEFAULT '', board_tst INTEGER DEFAULT 0, board_lat REAL DEFAULT 0, board_lon REAL DEFAULT 0, board_place TEXT DEFAULT '',
                alight_time TEXT DEFAULT '', alight_tst INTEGER DEFAULT 0, alight_lat REAL DEFAULT 0, alight_lon REAL DEFAULT 0, alight_place TEXT DEFAULT '',
                arrive_time TEXT DEFAULT '', arrive_tst INTEGER DEFAULT 0, arrive_lat REAL DEFAULT 0, arrive_lon REAL DEFAULT 0, arrive_place TEXT DEFAULT '',
                bus_duration_min REAL DEFAULT 0, bus_distance_km REAL DEFAULT 0, bus_avg_speed_kmh REAL DEFAULT 0, jam_minutes REAL DEFAULT 0,
                traffic_level TEXT DEFAULT 'unknown', traffic_delay_min REAL DEFAULT 0, traffic_summary TEXT DEFAULT '',
                walk_duration_min REAL DEFAULT 0, walk_distance_m REAL DEFAULT 0, walk_avg_speed_kmh REAL DEFAULT 0, total_duration_min REAL DEFAULT 0,
                day_of_week INTEGER DEFAULT 0, hour_slot TEXT DEFAULT '', sample_count INTEGER DEFAULT 0, notes TEXT DEFAULT '',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE commute_samples (
                id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER NOT NULL, phase TEXT NOT NULL DEFAULT 'on_bus',
                tst INTEGER NOT NULL, time TEXT DEFAULT '', lat REAL NOT NULL, lon REAL NOT NULL, vel_kmh REAL DEFAULT 0, acc INTEGER DEFAULT 0,
                dist_to_dest_m REAL DEFAULT 0, traffic_level TEXT DEFAULT 'clear', traffic_delay_min REAL DEFAULT 0, map_eta_min REAL DEFAULT 0,
                road_name TEXT DEFAULT '', created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE commute_stops (
                id INTEGER PRIMARY KEY AUTOINCREMENT, direction TEXT NOT NULL, stop_type TEXT NOT NULL, name TEXT DEFAULT '',
                lat REAL NOT NULL, lon REAL NOT NULL, sample_count INTEGER DEFAULT 1, avg_walk_m REAL DEFAULT 0, avg_walk_min REAL DEFAULT 0,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP, UNIQUE(direction, stop_type)
            );
            INSERT INTO settings (key, value) VALUES ('owntracks_secret', 'testsec');
            INSERT INTO saved_places (name, lat, lon, radius_m) VALUES ('Đại học Bách khoa Hà Nội (HUST)', 21.0045, 105.8431, 350);
            INSERT INTO saved_places (name, lat, lon, radius_m) VALUES ('Home', 20.9951, 105.9453, 300);
            INSERT INTO location_points (tst, date, time, lat, lon, vel, place_name) VALUES (1796810000, '2026-12-09', '17:00', 21.0045, 105.8431, 0, 'Đại học Bách khoa Hà Nội (HUST)');
            """
        )

        class _NoClose:
            def __init__(self, inner): self._inner = inner
            def __getattr__(self, name): return getattr(self._inner, name)
            def close(self): pass

        sent_msgs = []
        async def _fake_send(cid, txt, reply_markup=None):
            sent_msgs.append((cid, txt))
            return True

        from app.routers import location as loc_mod
        try:
            with (
                patch.object(telegram_bot, "get_db_connection", side_effect=lambda: _NoClose(conn)),
                patch.object(telegram_bot, "_get_allowed_chat_ids", return_value=["999"]),
                patch.object(telegram_bot, "send_telegram_message", side_effect=_fake_send),
                patch.object(loc_mod, "get_db_connection", side_effect=lambda: _NoClose(conn)),
                patch.object(loc_mod, "is_turso_enabled", return_value=False),
                patch.object(commute, "is_turso_enabled", return_value=False),
                patch.object(commute, "_reverse_road_name", return_value=""),
                patch.object(commute, "query_route_traffic", return_value={"distance_m": 8000.0, "duration_min": 22.0, "traffic_delay_min": 0.0, "traffic_level": "clear", "provider": "osrm"}),
            ):
                ok_board = asyncio.run(telegram_bot.handle_telegram_update({"message": {"chat": {"id": 999}, "text": "lên bus"}}))
                self.assertTrue(ok_board)
                self.assertIn("Đã ghi nhận lên xe buýt", sent_msgs[-1][1])

                client = TestClient(app)
                resp = client.post(
                    "/api/webhook/location",
                    headers={"X-OwnTracks-Secret": "testsec"},
                    json={"_type": "location", "lat": 21.001, "lon": 105.89, "tst": 1796810300, "vel": 25, "acc": 8},
                )
                self.assertEqual(resp.status_code, 200)

                ok_alight = asyncio.run(telegram_bot.handle_telegram_update({"message": {"chat": {"id": 999}, "text": "xuống xe"}}))
                self.assertTrue(ok_alight)
                self.assertIn("Đã ghi nhận xuống", sent_msgs[-1][1])

                ok_cancel = asyncio.run(telegram_bot.handle_telegram_update({"message": {"chat": {"id": 999}, "text": "hủy bus"}}))
                self.assertTrue(ok_cancel)
                self.assertIn("Đã hủy chuyến", sent_msgs[-1][1])
        finally:
            conn.close()

    def test_route_planner_parse_confirm_and_bus_transfer(self):
        import asyncio
        from unittest.mock import patch
        from app.ai import route_planner, telegram_bot

        # 1. Parser checks for car, motorbike, bus (and false-positive exclusions)
        self.assertTrue(route_planner.is_route_query("Đi từ Bách Khoa đến Hồ Gươm bằng xe buýt"))
        self.assertFalse(route_planner.is_route_query("lên bus"))
        self.assertFalse(route_planner.is_route_query("từ đầu tháng đến giờ t tiêu bao nhiêu tiền và cho những khoản nào"))
        self.assertFalse(route_planner.is_route_query("lưu lại để tôi về tôi sửa, lúc đi là tôi đi xe e03 từ điểm A đến điểm B"))
        p_bus = route_planner.parse_route_query("Đi từ Bách Khoa đến Hồ Gươm bằng xe buýt")
        self.assertEqual(p_bus["mode"], "bus")
        self.assertEqual(p_bus["origin_raw"], "Bách Khoa")
        self.assertEqual(p_bus["dest_raw"], "Hồ Gươm")

        p_car = route_planner.parse_route_query("Tìm đường từ nhà tới Aeon Mall Long Biên bằng ô tô")
        self.assertEqual(p_car["mode"], "car")
        p_moto = route_planner.parse_route_query("Đi từ Cầu Giấy sang Hoàn Kiếm bằng xe máy")
        self.assertEqual(p_moto["mode"], "motorbike")

        # 2. Direct & 1-transfer bus matching
        routes_a = {"08A": {"ref": "08A", "stop_name": "Cổng Parabol Bách Khoa", "walk_m": 180}}
        routes_b = {"09A": {"ref": "09A", "stop_name": "Bờ Hồ", "walk_m": 120}}
        stops_by_route = {
            "08A": [{"id": 1, "name": "Trạm Bách Khoa", "lat": 21.005, "lon": 105.845}, {"id": 2, "name": "Ga Hà Nội", "lat": 21.024, "lon": 105.841}],
            "09A": [{"id": 2, "name": "Ga Hà Nội", "lat": 21.024, "lon": 105.841}, {"id": 3, "name": "Bờ Hồ", "lat": 21.028, "lon": 105.852}],
        }
        matched = route_planner._match_bus_transfers_from_sets(routes_a, routes_b, stops_by_route)
        self.assertEqual(len(matched["direct"]), 0)
        self.assertEqual(len(matched["transfers"]), 1)
        self.assertEqual(matched["transfers"][0]["ref1"], "08A")
        self.assertEqual(matched["transfers"][0]["ref2"], "09A")
        self.assertEqual(matched["transfers"][0]["transfer_stop"], "Ga Hà Nội")

        # 3. Two-step Telegram flow: confirm A & B -> route_ok callback
        sent = []
        edited = []

        async def _fake_send(cid, txt, reply_markup=None):
            sent.append((cid, txt, reply_markup))
            return True

        async def _fake_edit(cid, mid, txt, reply_markup=None):
            edited.append((cid, mid, txt))
            return True

        async def _fake_ans(cbid, txt=""):
            return None

        def _fake_resolve(q):
            if "bách khoa" in q.lower():
                return {"name": "Đại học Bách khoa Hà Nội (HUST)", "lat": 21.0045, "lon": 105.8431, "source": "saved_place"}
            return {"name": "Hồ Hoàn Kiếm (Hồ Gươm)", "lat": 21.0285, "lon": 105.8525, "source": "nominatim"}

        route_conn = sqlite3.connect(":memory:", check_same_thread=False)
        route_conn.row_factory = sqlite3.Row
        route_conn.execute(
            """
            CREATE TABLE pending_actions (
                token TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                chat_id TEXT DEFAULT '',
                payload_json TEXT NOT NULL,
                expires_at REAL NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        class _NoCloseRoute:
            def __init__(self, inner):
                self._inner = inner

            def __getattr__(self, name):
                return getattr(self._inner, name)

            def close(self):
                pass

        try:
            with (
                patch.object(route_planner, "get_db_connection", side_effect=lambda: _NoCloseRoute(route_conn)),
                patch.object(telegram_bot, "_get_allowed_chat_ids", return_value=["999"]),
                patch.object(telegram_bot, "send_telegram_message", side_effect=_fake_send),
                patch.object(telegram_bot, "edit_telegram_message", side_effect=_fake_edit),
                patch.object(telegram_bot, "answer_callback_query", side_effect=_fake_ans),
                patch.object(route_planner, "resolve_place_location", side_effect=_fake_resolve),
                patch.object(route_planner, "_query_road_route", return_value={"distance_km": 4.2, "duration_min": 22, "delay_min": 0, "provider": "osrm"}),
                patch.object(route_planner, "find_hanoi_bus_routes_overpass", return_value=matched),
            ):
                asyncio.run(telegram_bot.handle_telegram_update({"message": {"chat": {"id": 999}, "text": "Đi từ Bách Khoa đến Hồ Gươm"}}))
                self.assertEqual(len(sent), 1)
                self.assertIn("Điểm đi (A)", sent[0][1])
                self.assertIn("Điểm đến (B)", sent[0][1])
                row_modes = sent[0][2]["inline_keyboard"][0]
                self.assertEqual(len(row_modes), 3)
                self.assertTrue(row_modes[0]["callback_data"].endswith(":motorbike"))
                self.assertTrue(row_modes[1]["callback_data"].endswith(":car"))
                self.assertTrue(row_modes[2]["callback_data"].endswith(":bus"))
                cb_data = row_modes[2]["callback_data"]

                asyncio.run(
                    telegram_bot.handle_telegram_update({
                        "callback_query": {
                            "id": "cb1",
                            "data": cb_data,
                            "message": {"message_id": 77, "chat": {"id": 999}},
                        }
                    })
                )
                self.assertEqual(len(edited), 1)
                self.assertIn("Tuyến 08A -> Tuyến 09A", edited[0][2])
                self.assertIn("Ga Hà Nội", edited[0][2])
                self.assertIn("travelmode=transit", edited[0][2])
        finally:
            route_conn.close()

    def test_system_health_bootstrap_hotspots_dedup_and_pending_actions(self):
        import asyncio
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        from app import main as main_mod
        from app.ai import route_planner, telegram_bot
        from app.routers import commute, system_health

        conn = sqlite3.connect(":memory:", check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE pending_actions (
                token TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                chat_id TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                expires_at REAL NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE todos (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, due_date TEXT, priority TEXT, status TEXT, category TEXT, completed_at DATETIME);
            CREATE TABLE habits (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, streak INTEGER DEFAULT 0, best_streak INTEGER DEFAULT 0);
            CREATE TABLE habit_logs (id INTEGER PRIMARY KEY AUTOINCREMENT, habit_id INTEGER, date TEXT, status INTEGER);
            CREATE TABLE health_metrics (id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT UNIQUE, steps INTEGER DEFAULT 0, sleep_minutes INTEGER DEFAULT 0, bed_time TEXT DEFAULT '', wake_time TEXT DEFAULT '', resting_hr INTEGER DEFAULT 0, avg_hr INTEGER DEFAULT 0, active_calories REAL DEFAULT 0, distance_km REAL DEFAULT 0, workout_minutes INTEGER DEFAULT 0, water_ml INTEGER DEFAULT 0, weight_kg REAL DEFAULT 0, updated_at TEXT DEFAULT '');
            CREATE TABLE hust_exams (id INTEGER PRIMARY KEY AUTOINCREMENT, course_code TEXT, course_name TEXT, exam_type TEXT, date TEXT, start_time TEXT, end_time TEXT, location TEXT);
            CREATE TABLE transactions (id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, month TEXT, type TEXT, amount REAL, category TEXT, description TEXT);
            CREATE TABLE location_points (id INTEGER PRIMARY KEY AUTOINCREMENT, tst INTEGER, date TEXT, time TEXT, lat REAL, lon REAL, vel INTEGER DEFAULT 0, batt INTEGER DEFAULT 80, place_name TEXT DEFAULT '');
            CREATE TABLE commute_sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, direction TEXT, status TEXT, board_time TEXT DEFAULT '', board_tst INTEGER DEFAULT 0, board_lat REAL DEFAULT 0, board_lon REAL DEFAULT 0, board_place TEXT DEFAULT '', alight_time TEXT DEFAULT '', alight_tst INTEGER DEFAULT 0, alight_lat REAL DEFAULT 0, alight_lon REAL DEFAULT 0, alight_place TEXT DEFAULT '', arrive_time TEXT DEFAULT '', arrive_tst INTEGER DEFAULT 0, arrive_lat REAL DEFAULT 0, arrive_lon REAL DEFAULT 0, arrive_place TEXT DEFAULT '', bus_duration_min REAL DEFAULT 0, bus_distance_km REAL DEFAULT 0, bus_avg_speed_kmh REAL DEFAULT 0, jam_minutes REAL DEFAULT 0, traffic_level TEXT DEFAULT 'unknown', traffic_delay_min REAL DEFAULT 0, traffic_summary TEXT DEFAULT '', walk_duration_min REAL DEFAULT 0, walk_distance_m REAL DEFAULT 0, walk_avg_speed_kmh REAL DEFAULT 0, total_duration_min REAL DEFAULT 0, day_of_week INTEGER DEFAULT 0, hour_slot TEXT DEFAULT '', sample_count INTEGER DEFAULT 0, notes TEXT DEFAULT '');
            CREATE TABLE commute_samples (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER, phase TEXT, tst INTEGER, time TEXT, lat REAL, lon REAL, vel_kmh REAL, acc INTEGER, dist_to_dest_m REAL, traffic_level TEXT, traffic_delay_min REAL, map_eta_min REAL, road_name TEXT);
            CREATE TABLE saved_places (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, lat REAL, lon REAL, radius_m INTEGER DEFAULT 150);
            INSERT INTO commute_samples (session_id, phase, tst, time, lat, lon, vel_kmh, acc, dist_to_dest_m, traffic_level, traffic_delay_min, map_eta_min, road_name)
            VALUES (1, 'on_bus', 1796810000, '17:30', 21.0012, 105.8911, 6.5, 8, 2000, 'jam', 8.0, 20.0, 'Cầu Vĩnh Tuy');
            INSERT INTO commute_samples (session_id, phase, tst, time, lat, lon, vel_kmh, acc, dist_to_dest_m, traffic_level, traffic_delay_min, map_eta_min, road_name)
            VALUES (1, 'on_bus', 1796810120, '17:32', 21.0013, 105.8912, 8.5, 8, 1900, 'heavy', 5.0, 18.0, 'Cầu Vĩnh Tuy');
            """
        )

        class _NoClose:
            def __init__(self, inner):
                self._inner = inner

            def __getattr__(self, name):
                return getattr(self._inner, name)

            def close(self):
                pass

        client = TestClient(main_mod.app)
        client = TestClient(main_mod.app)
        try:
            with (
                patch.object(system_health, "get_db_connection", side_effect=lambda: _NoClose(conn)),
                patch.object(main_mod, "get_db_connection", side_effect=lambda: _NoClose(conn)),
                patch.object(commute, "get_db_connection", side_effect=lambda: _NoClose(conn)),
                patch.object(main_mod, "_get_configured_pin", return_value=("", "")),
            ):
                r_health = client.get("/api/system/health")
                self.assertEqual(r_health.status_code, 200)
                h_data = r_health.json()
                self.assertIn("backend", h_data)
                self.assertIn("row_counts", h_data)

                r_boot = client.get("/api/bootstrap")
                self.assertEqual(r_boot.status_code, 200)
                b_data = r_boot.json()
                for key in ("today", "todos", "habits", "health_today", "hust_exams", "commute_active", "finance_month_summary", "finance_summary", "upcoming_exams"):
                    self.assertIn(key, b_data)

                r_hot = client.get("/api/commute/hotspots")
                self.assertEqual(r_hot.status_code, 200)
                hotspots = r_hot.json().get("hotspots") or []
                self.assertEqual(len(hotspots), 1)
                self.assertEqual(hotspots[0]["road_name"], "Cầu Vĩnh Tuy")
                self.assertEqual(hotspots[0]["count"], 2)

                r_jams = client.get("/api/commute/jams")
                self.assertEqual(r_jams.status_code, 200)
                j_data = r_jams.json()
                jams = j_data.get("jams") or []
                self.assertEqual(j_data.get("count"), 1)
                self.assertEqual(len(jams), 1)
                self.assertEqual(jams[0]["road_name"], "Cầu Vĩnh Tuy")
                self.assertIn("lat", jams[0])
                self.assertIn("lon", jams[0])
                self.assertIn("vel_kmh", jams[0])

            # Verify update_id deduplication in handle_telegram_update
            sent = []

            async def _fake_send(cid, txt, reply_markup=None):
                sent.append((cid, txt))
                return True

            telegram_bot._PROCESSED_UPDATE_IDS.clear()
            telegram_bot._PROCESSED_UPDATE_IDS_LOADED = False
            with (
                patch.object(telegram_bot, "get_db_connection", side_effect=lambda: _NoClose(conn)),
                patch.object(telegram_bot, "_get_allowed_chat_ids", return_value=["999"]),
                patch.object(telegram_bot, "send_telegram_message", side_effect=_fake_send),
            ):
                upd = {"update_id": 888001, "message": {"chat": {"id": 999}, "text": "/help"}}
                asyncio.run(telegram_bot.handle_telegram_update(upd))
                asyncio.run(telegram_bot.handle_telegram_update(upd))
                self.assertEqual(len(sent), 1)
                asyncio.run(telegram_bot.handle_telegram_update({"update_id": 888002, "message": {"chat": {"id": 999}, "text": "/help"}}))
                self.assertEqual(len(sent), 2)

            # Verify pending_actions persistence in route_planner across in-memory cache clear
            def _fake_resolve(q):
                if "hust" in q.lower() or "bách khoa" in q.lower():
                    return {"name": "HUST", "lat": 21.0045, "lon": 105.8431, "source": "saved_place"}
                return {"name": "Home", "lat": 20.9951, "lon": 105.9453, "source": "saved_place"}

            with (
                patch.object(route_planner, "get_db_connection", side_effect=lambda: _NoClose(conn)),
                patch.object(route_planner, "resolve_place_location", side_effect=_fake_resolve),
            ):
                created = route_planner.create_pending_route("999", "Đi từ HUST đến Home")
                self.assertTrue(created.get("ok"))
                tok = created["token"]
                route_planner._PENDING_ROUTE_QUERIES.clear()
                loaded = route_planner._load_pending_route_from_db(tok)
                self.assertIsNotNone(loaded)
                self.assertEqual(loaded["origin"]["name"], "HUST")
                by_chat = route_planner.get_pending_route_for_chat("999")
                self.assertIsNotNone(by_chat)
                self.assertEqual(by_chat[0], tok)
        finally:
            conn.close()

    def test_init_db_schema_version_skip_and_pending_actions_table(self):
        from unittest.mock import patch
        from app import database

        mem = sqlite3.connect(":memory:")
        mem.row_factory = sqlite3.Row

        class _NoCloseMem:
            def __init__(self, inner):
                self._inner = inner

            def __getattr__(self, name):
                return getattr(self._inner, name)

            def close(self):
                pass

        try:
            with (
                patch.object(database, "get_db_connection", side_effect=lambda: _NoCloseMem(mem)),
                patch.object(database, "is_turso_enabled", return_value=False),
            ):
                database.init_db()

            tbl = mem.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='pending_actions'").fetchone()
            self.assertIsNotNone(tbl)
            idx = mem.execute("SELECT name FROM sqlite_master WHERE type='index' AND name='idx_pending_actions_expires'").fetchone()
            self.assertIsNotNone(idx)
        finally:
            mem.close()

        # Verify Turso schema_version fast-skip path using a non-sqlite3 proxy connection
        turso_mem = sqlite3.connect(":memory:")
        turso_mem.row_factory = sqlite3.Row

        class _FakeTursoCursor:
            def __init__(self, inner_cur, log_list):
                self._cur = inner_cur
                self._log = log_list

            def execute(self, sql, params=()):
                self._log.append(sql.strip())
                return self._cur.execute(sql, params)

            def fetchone(self):
                return self._cur.fetchone()

            def fetchall(self):
                return self._cur.fetchall()

            @property
            def lastrowid(self):
                return self._cur.lastrowid

        class _FakeTursoConn:
            def __init__(self, inner):
                self._inner = inner
                self.executed_sql = []

            def cursor(self):
                return _FakeTursoCursor(self._inner.cursor(), self.executed_sql)

            def commit(self):
                self._inner.commit()

            def close(self):
                pass

        fake_turso = _FakeTursoConn(turso_mem)
        try:
            with (
                patch.object(database, "get_db_connection", return_value=fake_turso),
                patch.object(database, "is_turso_enabled", return_value=True),
            ):
                database.init_db()
                ver_row = turso_mem.execute("SELECT value FROM settings WHERE key = 'schema_version'").fetchone()
                self.assertIsNotNone(ver_row)
                self.assertEqual(ver_row[0], database.CURRENT_SCHEMA_VERSION)
                first_pass_count = len(fake_turso.executed_sql)
                self.assertGreater(first_pass_count, 5)

                fake_turso.executed_sql.clear()
                database.init_db()
                self.assertEqual(len(fake_turso.executed_sql), 1)
                self.assertIn("schema_version", fake_turso.executed_sql[0])
        finally:
            turso_mem.close()

    def test_intent_based_load_ai_context(self):
        import datetime
        from unittest.mock import patch
        from app.ai import telegram_bot

        conn = sqlite3.connect(":memory:", check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE todos (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, due_date TEXT, priority TEXT, status TEXT, category TEXT, completed_at DATETIME);
            CREATE TABLE habits (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, streak INTEGER DEFAULT 0, best_streak INTEGER DEFAULT 0);
            CREATE TABLE habit_logs (id INTEGER PRIMARY KEY AUTOINCREMENT, habit_id INTEGER, date TEXT, status INTEGER);
            CREATE TABLE notes (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, content TEXT, category TEXT, is_pinned INTEGER DEFAULT 0, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE transactions (id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, month TEXT, type TEXT, amount REAL, category TEXT, description TEXT);
            CREATE TABLE category_budgets (category TEXT PRIMARY KEY, monthly_limit REAL);
            CREATE TABLE subscriptions (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, amount REAL, billing_cycle TEXT, end_date TEXT, status TEXT);
            CREATE TABLE debts (id INTEGER PRIMARY KEY AUTOINCREMENT, person TEXT, amount REAL, direction TEXT, note TEXT, due_date TEXT, status TEXT);
            CREATE TABLE calendar_events (id TEXT PRIMARY KEY, date TEXT, start_time TEXT, end_time TEXT, title TEXT, location TEXT DEFAULT '', description TEXT DEFAULT '');
            CREATE TABLE health_metrics (id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT UNIQUE, steps INTEGER DEFAULT 0, sleep_minutes INTEGER DEFAULT 0, bed_time TEXT DEFAULT '', wake_time TEXT DEFAULT '', resting_hr INTEGER DEFAULT 0, active_calories REAL DEFAULT 0);
            CREATE TABLE hust_exams (id INTEGER PRIMARY KEY AUTOINCREMENT, course_code TEXT, course_name TEXT, exam_type TEXT, date TEXT, start_time TEXT, end_time TEXT, location TEXT);
            CREATE TABLE hust_courses (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT, credits INTEGER DEFAULT 3, status TEXT DEFAULT 'completed', letter_grade TEXT DEFAULT 'A', grade_point REAL DEFAULT 4.0, semester TEXT DEFAULT '20251');
            CREATE TABLE hust_profile (id INTEGER PRIMARY KEY, student_name TEXT DEFAULT 'Test', student_id TEXT DEFAULT '1', class_name TEXT DEFAULT 'A', cohort TEXT DEFAULT 'K70', program_name TEXT DEFAULT 'ME', school_name TEXT DEFAULT 'SME', target_cpa REAL DEFAULT 3.6, total_required_credits INTEGER DEFAULT 132);
            CREATE TABLE english_sessions (id TEXT PRIMARY KEY, date TEXT, topic TEXT DEFAULT '');
            CREATE TABLE daily_activity_logs (id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, time TEXT, content TEXT, source TEXT DEFAULT 'telegram');
            CREATE TABLE saved_places (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, lat REAL, lon REAL, radius_m INTEGER DEFAULT 150);
            CREATE TABLE location_points (id INTEGER PRIMARY KEY AUTOINCREMENT, tst INTEGER, date TEXT, time TEXT, lat REAL, lon REAL, acc INTEGER DEFAULT 0, vel INTEGER DEFAULT 0, place_name TEXT DEFAULT '');
            CREATE TABLE commute_sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, direction TEXT, status TEXT, board_time TEXT DEFAULT '', board_tst INTEGER DEFAULT 0, board_lat REAL DEFAULT 0, board_lon REAL DEFAULT 0, board_place TEXT DEFAULT '', alight_time TEXT DEFAULT '', alight_tst INTEGER DEFAULT 0, alight_lat REAL DEFAULT 0, alight_lon REAL DEFAULT 0, alight_place TEXT DEFAULT '', arrive_time TEXT DEFAULT '', arrive_tst INTEGER DEFAULT 0, arrive_lat REAL DEFAULT 0, arrive_lon REAL DEFAULT 0, arrive_place TEXT DEFAULT '', bus_duration_min REAL DEFAULT 0, bus_distance_km REAL DEFAULT 0, bus_avg_speed_kmh REAL DEFAULT 0, jam_minutes REAL DEFAULT 0, traffic_level TEXT DEFAULT 'unknown', traffic_delay_min REAL DEFAULT 0, traffic_summary TEXT DEFAULT '', walk_duration_min REAL DEFAULT 0, walk_distance_m REAL DEFAULT 0, walk_avg_speed_kmh REAL DEFAULT 0, total_duration_min REAL DEFAULT 0, day_of_week INTEGER DEFAULT 0, hour_slot TEXT DEFAULT '', sample_count INTEGER DEFAULT 0, notes TEXT DEFAULT '');
            CREATE TABLE commute_stops (id INTEGER PRIMARY KEY AUTOINCREMENT, direction TEXT, stop_type TEXT, name TEXT DEFAULT '', lat REAL, lon REAL, sample_count INTEGER DEFAULT 1, avg_walk_m REAL DEFAULT 0, avg_walk_min REAL DEFAULT 0);
            """
        )
        conn.execute("INSERT INTO hust_profile (id) VALUES (1)")
        conn.execute("INSERT INTO transactions (date, month, type, amount, category, description) VALUES ('2026-12-09', '2026-12', 'expense', 50000, 'Food', 'Bún chả')")
        conn.execute("INSERT INTO calendar_events (id, date, start_time, end_time, title) VALUES ('c1', '2026-12-10', '08:00', '10:00', 'Học sáng')")
        conn.execute("INSERT INTO calendar_events (id, date, start_time, end_time, title) VALUES ('c2', '2026-12-16', '08:00', '10:00', 'Thi cuối kỳ')")
        conn.commit()

        class _NoCloseCtx:
            def __init__(self, inner):
                self._inner = inner

            def __getattr__(self, name):
                return getattr(self._inner, name)

            def close(self):
                pass

        today = datetime.date(2026, 12, 9)
        try:
            with (
                patch.object(telegram_bot, "get_db_connection", side_effect=lambda: _NoCloseCtx(conn)),
                patch.object(telegram_bot, "_get_vn_today", return_value=today),
                patch.object(telegram_bot, "_fetch_hanoi_weather_cached", return_value={"temp_c": 22.0, "condition": "Ít mây"}),
                patch.object(telegram_bot, "_build_finance_summary", return_value="Mock summary"),
                patch("app.routers.hust_academic.ensure_hust_seeded"),
            ):
                ctx_default = telegram_bot._load_ai_context()
                self.assertEqual(len(ctx_default["month_transactions"]), 1)
                self.assertEqual(len(ctx_default["upcoming_calendar_14d"]), 2)

                ctx_fin = telegram_bot._load_ai_context(user_text="Hôm nay tôi chi bao nhiêu tiền?")
                self.assertEqual(len(ctx_fin["month_transactions"]), 1)
                self.assertEqual([e["title"] for e in ctx_fin["upcoming_calendar_14d"]], ["Học sáng"])

                ctx_sched = telegram_bot._load_ai_context(user_text="Tuần này có lịch thi gì không?")
                self.assertEqual(ctx_sched["month_transactions"], [])
                self.assertEqual(len(ctx_sched["upcoming_calendar_14d"]), 2)
        finally:
            conn.close()

    def test_commute_multi_leg_transfer_and_line_boarding(self):
        import asyncio
        import datetime
        from unittest.mock import patch
        from app.ai import telegram_bot
        from app.routers import commute

        conn = sqlite3.connect(":memory:", check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE saved_places (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, lat REAL NOT NULL, lon REAL NOT NULL, radius_m INTEGER DEFAULT 150);
            CREATE TABLE location_points (id INTEGER PRIMARY KEY AUTOINCREMENT, tst INTEGER NOT NULL, date TEXT NOT NULL, time TEXT NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL, acc INTEGER DEFAULT 0, vel INTEGER DEFAULT 0, place_name TEXT DEFAULT '');
            CREATE TABLE commute_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT NOT NULL, direction TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'on_bus',
                board_time TEXT DEFAULT '', board_tst INTEGER DEFAULT 0, board_lat REAL DEFAULT 0, board_lon REAL DEFAULT 0, board_place TEXT DEFAULT '',
                alight_time TEXT DEFAULT '', alight_tst INTEGER DEFAULT 0, alight_lat REAL DEFAULT 0, alight_lon REAL DEFAULT 0, alight_place TEXT DEFAULT '',
                arrive_time TEXT DEFAULT '', arrive_tst INTEGER DEFAULT 0, arrive_lat REAL DEFAULT 0, arrive_lon REAL DEFAULT 0, arrive_place TEXT DEFAULT '',
                bus_duration_min REAL DEFAULT 0, bus_distance_km REAL DEFAULT 0, bus_avg_speed_kmh REAL DEFAULT 0, jam_minutes REAL DEFAULT 0,
                traffic_level TEXT DEFAULT 'unknown', traffic_delay_min REAL DEFAULT 0, traffic_summary TEXT DEFAULT '',
                walk_duration_min REAL DEFAULT 0, walk_distance_m REAL DEFAULT 0, walk_avg_speed_kmh REAL DEFAULT 0, total_duration_min REAL DEFAULT 0,
                day_of_week INTEGER DEFAULT 0, hour_slot TEXT DEFAULT '', sample_count INTEGER DEFAULT 0, notes TEXT DEFAULT '',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE commute_samples (
                id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER NOT NULL, phase TEXT NOT NULL DEFAULT 'on_bus',
                tst INTEGER NOT NULL, time TEXT DEFAULT '', lat REAL NOT NULL, lon REAL NOT NULL, vel_kmh REAL DEFAULT 0, acc INTEGER DEFAULT 0,
                dist_to_dest_m REAL DEFAULT 0, traffic_level TEXT DEFAULT 'clear', traffic_delay_min REAL DEFAULT 0, map_eta_min REAL DEFAULT 0,
                road_name TEXT DEFAULT '', created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE commute_stops (
                id INTEGER PRIMARY KEY AUTOINCREMENT, direction TEXT NOT NULL, stop_type TEXT NOT NULL, name TEXT DEFAULT '',
                lat REAL NOT NULL, lon REAL NOT NULL, sample_count INTEGER DEFAULT 1, avg_walk_m REAL DEFAULT 0, avg_walk_min REAL DEFAULT 0,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP, UNIQUE(direction, stop_type)
            );
            INSERT INTO saved_places (name, lat, lon, radius_m) VALUES ('Đại học Bách khoa Hà Nội (HUST)', 21.0045, 105.8431, 350);
            INSERT INTO saved_places (name, lat, lon, radius_m) VALUES ('Home', 20.9951, 105.9453, 300);
            """
        )

        class _NoClose:
            def __init__(self, inner): self._inner = inner
            def __getattr__(self, name): return getattr(self._inner, name)
            def close(self): pass

        vn_tz = datetime.timezone(datetime.timedelta(hours=7))
        t0 = datetime.datetime.now(vn_tz) - datetime.timedelta(minutes=35)
        conn.execute(
            "INSERT INTO location_points (tst, date, time, lat, lon, acc, vel, place_name) VALUES (?, ?, ?, 21.0045, 105.8431, 8, 0, 'Đại học Bách khoa Hà Nội (HUST)')",
            (int(t0.timestamp()), t0.date().isoformat(), t0.strftime("%H:%M")),
        )
        conn.commit()

        sent_msgs = []
        async def _fake_send(cid, txt, reply_markup=None):
            sent_msgs.append(txt)
            return True

        mock_route = {"distance_m": 6800.0, "duration_min": 20.0, "traffic_delay_min": 0.0, "traffic_level": "clear", "provider": "osrm"}
        try:
            with (
                patch.object(telegram_bot, "get_db_connection", side_effect=lambda: _NoClose(conn)),
                patch.object(telegram_bot, "_get_allowed_chat_ids", return_value=["999"]),
                patch.object(telegram_bot, "send_telegram_message", side_effect=_fake_send),
                patch.object(commute, "is_turso_enabled", return_value=False),
                patch.object(commute, "query_route_traffic", return_value=mock_route),
                patch.object(commute, "_reverse_road_name", return_value="Phố Lê Thanh Nghị, Hai Bà Trưng"),
            ):
                # Leg 1: board at HUST
                self.assertTrue(asyncio.run(telegram_bot.handle_telegram_update({"message": {"chat": {"id": 999}, "text": "lên bus"}})))

                # Transfer stop ~6.8km from Home (Aeon Mall Long Bien) -> should NOT show 85-min walk or corrupt commute_stops
                t_xfer = t0 + datetime.timedelta(minutes=27)
                conn.execute(
                    "INSERT INTO location_points (tst, date, time, lat, lon, acc, vel, place_name) VALUES (?, ?, ?, 21.0265, 105.8990, 8, 5, '')",
                    (int(t_xfer.timestamp()), t_xfer.date().isoformat(), t_xfer.strftime("%H:%M")),
                )
                conn.commit()
                res_al1 = commute.alight_bus_trip(conn, now_vn=t_xfer)
                self.assertTrue(res_al1["ok"])
                self.assertIn("điểm chuyển tuyến", res_al1["reply_text"])
                self.assertNotIn("85.5", res_al1["reply_text"])
                self.assertIsNone(conn.execute("SELECT * FROM commute_stops WHERE stop_type = 'alight'").fetchone())

                # Leg 2: natural "tôi vừa lên e01" resumes the same session seamlessly
                self.assertTrue(asyncio.run(telegram_bot.handle_telegram_update({"message": {"chat": {"id": 999}, "text": "tôi vừa lên e01"}})))
                self.assertIn("chặng xe buýt tiếp theo (E01)", sent_msgs[-1])
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM commute_sessions").fetchone()[0], 1)
                self.assertEqual(conn.execute("SELECT status FROM commute_sessions").fetchone()[0], "on_bus")
        finally:
            conn.close()

    def test_telegram_15_upgrades_and_hanoi_bus_directory(self):
        import asyncio
        import collections
        import sqlite3
        from unittest.mock import patch
        from app.ai import telegram_bot, telegram_actions, telegram_briefings, hanoi_bus_data
        from app.routers import commute
        from app import database

        conn = sqlite3.connect(":memory:", check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE todos (
                id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, description TEXT DEFAULT '', due_date TEXT DEFAULT '',
                priority TEXT DEFAULT 'normal', status TEXT DEFAULT 'pending', category TEXT DEFAULT 'Personal',
                pomodoro_est INTEGER DEFAULT 1, completed_at DATETIME, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE telegram_chat_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT NOT NULL, user_text TEXT NOT NULL, bot_reply TEXT NOT NULL
            );
            CREATE TABLE telegram_reminders (
                id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT DEFAULT '', content TEXT NOT NULL,
                remind_at_tst INTEGER NOT NULL, remind_time_str TEXT DEFAULT '', status TEXT DEFAULT 'pending',
                sent_at DATETIME DEFAULT NULL, created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE pending_actions (
                kind TEXT NOT NULL, key TEXT NOT NULL, payload TEXT NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(kind, key)
            );
            CREATE TABLE saved_places (
                id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL, radius_m REAL DEFAULT 250
            );
            CREATE TABLE location_points (
                id INTEGER PRIMARY KEY AUTOINCREMENT, tst INTEGER NOT NULL, date TEXT NOT NULL, time TEXT NOT NULL,
                lat REAL NOT NULL, lon REAL NOT NULL, acc INTEGER DEFAULT 0, vel REAL DEFAULT 0, place_name TEXT DEFAULT ''
            );
            CREATE TABLE commute_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT NOT NULL, direction TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'on_bus',
                board_time TEXT DEFAULT '', board_tst INTEGER DEFAULT 0, board_lat REAL DEFAULT 0, board_lon REAL DEFAULT 0, board_place TEXT DEFAULT '',
                alight_time TEXT DEFAULT '', alight_tst INTEGER DEFAULT 0, alight_lat REAL DEFAULT 0, alight_lon REAL DEFAULT 0, alight_place TEXT DEFAULT '',
                arrive_time TEXT DEFAULT '', arrive_tst INTEGER DEFAULT 0, arrive_lat REAL DEFAULT 0, arrive_lon REAL DEFAULT 0, arrive_place TEXT DEFAULT '',
                bus_duration_min REAL DEFAULT 0, bus_distance_km REAL DEFAULT 0, bus_avg_speed_kmh REAL DEFAULT 0, jam_minutes REAL DEFAULT 0,
                traffic_level TEXT DEFAULT 'unknown', traffic_delay_min REAL DEFAULT 0, traffic_summary TEXT DEFAULT '',
                walk_duration_min REAL DEFAULT 0, walk_distance_m REAL DEFAULT 0, walk_avg_speed_kmh REAL DEFAULT 0, total_duration_min REAL DEFAULT 0,
                day_of_week INTEGER DEFAULT 0, hour_slot TEXT DEFAULT '', sample_count INTEGER DEFAULT 0, notes TEXT DEFAULT '',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE commute_legs (
                id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER NOT NULL, leg_order INTEGER NOT NULL DEFAULT 1,
                mode TEXT NOT NULL DEFAULT 'bus', bus_line TEXT DEFAULT '', started_at INTEGER NOT NULL, ended_at INTEGER DEFAULT NULL,
                duration_min REAL DEFAULT NULL, start_lat REAL DEFAULT NULL, start_lon REAL DEFAULT NULL,
                end_lat REAL DEFAULT NULL, end_lon REAL DEFAULT NULL, distance_m REAL DEFAULT NULL,
                traffic_level TEXT DEFAULT 'clear', notes TEXT DEFAULT ''
            );
            CREATE TABLE commute_samples (
                id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER NOT NULL, phase TEXT NOT NULL DEFAULT 'on_bus',
                tst INTEGER NOT NULL, time TEXT DEFAULT '', lat REAL NOT NULL, lon REAL NOT NULL, vel_kmh REAL DEFAULT 0, acc INTEGER DEFAULT 0,
                dist_to_dest_m REAL DEFAULT 0, traffic_level TEXT DEFAULT 'clear', traffic_delay_min REAL DEFAULT 0, map_eta_min REAL DEFAULT 0,
                road_name TEXT DEFAULT '', created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE commute_stops (
                id INTEGER PRIMARY KEY AUTOINCREMENT, direction TEXT NOT NULL, stop_type TEXT NOT NULL, name TEXT DEFAULT '',
                lat REAL NOT NULL, lon REAL NOT NULL, sample_count INTEGER DEFAULT 1, avg_walk_m REAL DEFAULT 0, avg_walk_min REAL DEFAULT 0,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP, UNIQUE(direction, stop_type)
            );
            INSERT INTO saved_places (name, lat, lon, radius_m) VALUES ('Đại học Bách khoa Hà Nội (HUST)', 21.0045, 105.8431, 350);
            INSERT INTO saved_places (name, lat, lon, radius_m) VALUES ('Home', 20.9951, 105.9453, 300);
            """
        )

        class _NoClose:
            def __init__(self, inner): self._inner = inner
            def __getattr__(self, name): return getattr(self._inner, name)
            def close(self): pass

        try:
            # 1. Long message chunking <= 4000 chars
            long_msg = ("Dòng thông tin kiểm tra hệ thống.\n" * 200).strip()
            chunks = telegram_bot._split_telegram_text(long_msg, limit=4000)
            self.assertGreaterEqual(len(chunks), 2)
            self.assertTrue(all(len(c) <= 4000 for c in chunks))

            # 2. Spare-change auto-rounding detection
            self.assertTrue(telegram_bot._is_spare_change_rounding_tx("MBVCB.12345.CHUYEN TIEN LE LAM TRON"))
            self.assertFalse(telegram_bot._is_spare_change_rounding_tx("MBVCB.12345.HIGHLANDS COFFEE"))

            # 3. Hanoi Bus Route Directory lookup (47B)
            bus_info = hanoi_bus_data.get_bus_line_info("47B", fetch_live_stops=False)
            self.assertTrue(bus_info.get("found"))
            self.assertEqual(bus_info.get("line"), "47B")
            summary = hanoi_bus_data.format_bus_line_summary("47B", compact=True)
            self.assertIn("47B", summary)

            sent_msgs = []
            sent_markups = []

            async def fake_send_msg(cid, text, reply_markup=None, **kwargs):
                sent_msgs.append(text)
                sent_markups.append(reply_markup)
                return True

            async def fake_chat_action(*args, **kwargs):
                return True

            captured_prompts = []

            def fake_llm(sys_p, user_p, api_key):
                captured_prompts.append(user_p)
                return {"reply": "Đã hiểu ngữ cảnh reply và forward.", "actions": []}

            with (
                patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"}),
                patch.object(database, "get_db_connection", side_effect=lambda: _NoClose(conn)),
                patch.object(telegram_briefings, "get_db_connection", side_effect=lambda: _NoClose(conn)),
                patch.object(telegram_briefings, "_get_bot_token", return_value="test-token"),
                patch.object(telegram_briefings, "send_telegram_message", side_effect=fake_send_msg),
                patch.object(telegram_bot, "get_db_connection", side_effect=lambda: _NoClose(conn)),
                patch.object(telegram_bot, "_get_allowed_chat_ids", return_value=["999"]),
                patch.object(telegram_bot, "send_telegram_message", side_effect=fake_send_msg),
                patch.object(telegram_bot, "send_chat_action", side_effect=fake_chat_action),
                patch.object(telegram_bot, "_load_ai_context", return_value=collections.defaultdict(list, {
                    "today": "2026-12-09", "weekday_vn": "Thứ Tư", "now_vn_time": "12:00", "month": "2026-12",
                    "today_income": 0, "today_expense": 0, "month_income": 0, "month_expense": 0, "balance": 0,
                    "active_subscriptions_monthly_total": 0, "finance_summary": "Mock summary",
                })),
                patch.object(telegram_bot, "_call_gworkspace", return_value={"status": "ok", "items": []}),
                patch("app.ai.speaking_assessor._call_openrouter_json", side_effect=fake_llm),
                patch.object(commute, "is_turso_enabled", return_value=False),
                patch.object(commute, "query_route_traffic", return_value={"distance_m": 6800.0, "duration_min": 20.0, "traffic_delay_min": 0.0, "traffic_level": "clear", "provider": "osrm"}),
                patch.object(commute, "_reverse_road_name", return_value="Phố Lê Thanh Nghị"),
            ):
                # 4. Undo ops for add_todo + add_reminder + execute_undo_ops
                undo_ops = []
                mutated, notes = telegram_bot._execute_bot_actions(
                    [
                        {"type": "add_todo", "title": "Mua ve thang xe buyt", "category": "Personal", "priority": "High"},
                        {"type": "add_reminder", "content": "Nop bai tap HUST", "remind_at": "2026-12-01T08:00:00"},
                    ],
                    undo_ops_out=undo_ops,
                    chat_id="999",
                )
                self.assertTrue(mutated)
                self.assertTrue(any("Mua ve thang xe buyt" in n for n in notes))
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM todos WHERE title='Mua ve thang xe buyt'").fetchone()[0], 1)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM telegram_reminders WHERE content='Nop bai tap HUST'").fetchone()[0], 1)

                # 5. Quick reminders due check
                due_count = asyncio.run(telegram_bot.check_and_send_quick_reminders())
                self.assertEqual(due_count, 1)
                self.assertIn("Nop bai tap HUST", sent_msgs[-1])

                # Undo created todo & reminder
                undo_msg = telegram_actions.execute_undo_ops(undo_ops)
                self.assertIn("Đã hoàn tác", undo_msg)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM todos WHERE title='Mua ve thang xe buyt'").fetchone()[0], 0)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM telegram_reminders WHERE content='Nop bai tap HUST'").fetchone()[0], 0)

                # 6. Boarding "tôi vừa lên bus 47b" shows bus directory info + inline buttons
                self.assertTrue(asyncio.run(telegram_bot.handle_telegram_update({"message": {"chat": {"id": 999}, "text": "tôi vừa lên bus 47b"}})))
                self.assertIn("47B", sent_msgs[-1])
                self.assertIsNotNone(sent_markups[-1])

                # 7. Reply-to & Forwarded origin context extraction
                self.assertFalse(asyncio.run(telegram_bot.handle_telegram_update({
                    "message": {
                        "chat": {"id": 999},
                        "text": "Ghi nhớ giúp tôi",
                        "reply_to_message": {"text": "Lịch thi Giải tích 1 ngày 10/01"},
                        "forward_origin": {"type": "chat", "sender_chat": {"title": "Phòng Đào tạo HUST"}},
                    }
                })))
                self.assertTrue(any("Lịch thi Giải tích 1 ngày 10/01" in p and "Phòng Đào tạo HUST" in p for p in captured_prompts))
        finally:
            conn.close()

    def test_strava_workouts_sync_api_and_telegram_context(self):
        import datetime
        import os
        import sqlite3
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        from test_assistant_persona import _build_full_test_db
        from app import config, database, main
        from app.ai import telegram_bot
        from app.routers import health, strava_sync

        conn = _build_full_test_db()
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS health_workouts (
                id INTEGER PRIMARY KEY AUTOINCREMENT, strava_id TEXT UNIQUE NOT NULL,
                date TEXT NOT NULL, start_time TEXT DEFAULT '', sport_type TEXT DEFAULT 'Workout',
                name TEXT DEFAULT '', duration_sec INTEGER DEFAULT 0, distance_m REAL DEFAULT 0,
                calories REAL DEFAULT 0, avg_hr REAL DEFAULT 0, max_hr REAL DEFAULT 0,
                source TEXT DEFAULT 'strava', raw_json TEXT DEFAULT '{}', streams_json TEXT DEFAULT '',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            """
        )
        today_iso = datetime.datetime.now(strava_sync.VN_TZ).date().isoformat()
        conn.execute(
            "INSERT OR REPLACE INTO health_metrics (date, steps, sleep_minutes, resting_hr, active_calories, source) VALUES (?, 9500, 440, 58, 520, 'mi_band')",
            (today_iso,),
        )
        conn.commit()

        class _NoClose:
            def __init__(self, inner): self._inner = inner
            def __getattr__(self, name): return getattr(self._inner, name)
            def close(self): pass

        class _FakeResp:
            def __init__(self, code, data):
                self.status_code = code
                self._data = data
                self.text = str(data)
            def json(self):
                return self._data

        class _FakeHttpxClient:
            def __init__(self, *args, **kwargs): pass
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def post(self, url, **kwargs):
                return _FakeResp(200, {
                    "access_token": "strava_access_123",
                    "refresh_token": "strava_refresh_new",
                    "expires_at": 9999999999,
                })
            def get(self, url, **kwargs):
                if url.endswith("/athlete/activities"):
                    return _FakeResp(200, [
                        {
                            "id": 1001,
                            "name": "Morning Run",
                            "sport_type": "Run",
                            "start_date_local": f"{today_iso}T06:30:00Z",
                            "moving_time": 1800,
                            "distance": 5120.0,
                            "average_heartrate": 148.0,
                            "max_heartrate": 169.0,
                        }
                    ])
                if url.endswith("/activities/1001/streams"):
                    return _FakeResp(200, {
                        "time": {"data": [0, 300, 600, 900]},
                        "distance": {"data": [0.0, 500.0, 1050.0, 1500.0]},
                        "velocity_smooth": {"data": [2.5, 2.8, 3.0, 2.7]},
                        "altitude": {"data": [10.0, 12.0, 15.0, 13.5]},
                        "heartrate": {"data": [135, 148, 155, 150]},
                    })
                if url.endswith("/activities/1001"):
                    return _FakeResp(200, {
                        "id": 1001,
                        "name": "Morning Run",
                        "sport_type": "Run",
                        "start_date_local": f"{today_iso}T06:30:00Z",
                        "moving_time": 1800,
                        "distance": 5120.0,
                        "average_heartrate": 148.0,
                        "max_heartrate": 169.0,
                        "calories": 365.0,
                    })
                return _FakeResp(404, {})

        strava_sync._TOKEN_CACHE["access_token"] = ""
        strava_sync._TOKEN_CACHE["expires_at"] = 0

        try:
            with (
                patch.dict(os.environ, {
                    "STRAVA_CLIENT_ID": "305702",
                    "STRAVA_CLIENT_SECRET": "sec",
                    "STRAVA_REFRESH_TOKEN": "ref_tok",
                    "OPENROUTER_API_KEY": "or_key",
                }),
                patch.object(database, "get_db_connection", side_effect=lambda: _NoClose(conn)),
                patch.object(config, "get_db_connection", side_effect=lambda: _NoClose(conn)),
                patch.object(strava_sync, "get_db_connection", side_effect=lambda: _NoClose(conn)),
                patch.object(health, "get_db_connection", side_effect=lambda: _NoClose(conn)),
                patch.object(strava_sync.httpx, "Client", _FakeHttpxClient),
            ):
                # 1. Sync + deduplication
                res1 = strava_sync.sync_strava_workouts(per_page=10)
                self.assertEqual(res1["status"], "ok")
                self.assertEqual(res1["inserted"], 1)
                self.assertEqual(res1["detail_enriched"], 1)

                res2 = strava_sync.sync_strava_workouts(per_page=10)
                self.assertEqual(res2["updated"], 1)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM health_workouts").fetchone()[0], 1)

                # 2. FastAPI endpoints
                client = TestClient(main.app)
                g_resp = client.get("/api/health/workouts")
                self.assertEqual(g_resp.status_code, 200)
                g_data = g_resp.json()
                self.assertTrue(g_data["configured"])
                self.assertEqual(len(g_data["workouts"]), 1)
                self.assertEqual(g_data["workouts"][0]["calories"], 365)
                self.assertEqual(g_data["workouts"][0]["elapsed_sec"], 1800)
                self.assertTrue(bool(g_data["workouts"][0]["pace_label"]))
                self.assertIn("strava.com/activities/1001", g_data["workouts"][0]["strava_url"])
                self.assertTrue(g_data["workouts"][0]["has_heartrate"])
                self.assertEqual(g_data["week_summary"]["count"], 1)

                p_resp = client.post("/api/health/workouts/sync")
                self.assertEqual(p_resp.status_code, 200)
                self.assertEqual(p_resp.json()["sync"]["status"], "ok")

                s_resp = client.get("/api/health/workouts/1001/streams")
                self.assertEqual(s_resp.status_code, 200)
                s_data = s_resp.json()
                self.assertTrue(s_data["available"])
                self.assertGreaterEqual(len(s_data["speed_kmh"]), 4)
                self.assertGreaterEqual(len(s_data["altitude"]), 4)
                self.assertGreaterEqual(len(s_data["heartrate"]), 4)
                self.assertGreaterEqual(len(s_data["splits_km"]), 1)
                from app.database import decompress_json_blob
                cached_sj = conn.execute("SELECT streams_json FROM health_workouts WHERE strava_id='1001'").fetchone()[0]
                cached_obj = decompress_json_blob(cached_sj)
                self.assertIn("splits_km", cached_obj)

                # 3. Telegram /health summary includes Strava workouts
                tg_health = health.format_health_summary_for_telegram(conn)
                self.assertIn("Morning Run", tg_health)
                self.assertIn("Strava", tg_health)

                # 4. AI Doctor review receives workouts
                captured_up = {}
                def _fake_doc_llm(sp, up, key):
                    captured_up["up"] = up
                    return {"overview": "Great morning run.", "steps": "Good", "sleep": "Good", "heart_rate": "Good", "calories": "Good", "recommendations": ["Hydrate"]}

                with patch("app.ai.speaking_assessor._call_openrouter_json", side_effect=_fake_doc_llm):
                    doc_rev = health.generate_doctor_health_review(
                        {"date": today_iso, "steps": 9500, "sleep_minutes": 440, "resting_hr": 58, "active_calories": 520},
                        workouts_today=[{"name": "Morning Run", "sport_type": "Run", "duration_min": 30}],
                    )
                self.assertEqual(doc_rev["overview"], "Great morning run.")
                self.assertIn("Morning Run", captured_up["up"])

                # 5. Telegram AI context includes recent_workouts
                with patch.object(telegram_bot, "get_db_connection", side_effect=lambda: _NoClose(conn)):
                    ctx = telegram_bot._load_ai_context("workouts")
                self.assertEqual(len(ctx["recent_workouts"]), 1)
                self.assertEqual(ctx["recent_workouts"][0]["name"], "Morning Run")
        finally:
            conn.close()

    def test_mifitness_zip_import_and_deduplication(self):
        import datetime
        import io
        import json
        import sqlite3
        import zipfile
        from app.routers.mifitness_import import import_mifitness_zip

        conn = sqlite3.connect(":memory:", check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE health_metrics (
                id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT NOT NULL UNIQUE, steps INTEGER DEFAULT 0,
                sleep_minutes INTEGER DEFAULT 0, bed_time TEXT DEFAULT '', wake_time TEXT DEFAULT '',
                resting_hr INTEGER DEFAULT 0, avg_hr INTEGER DEFAULT 0, active_calories REAL DEFAULT 0,
                distance_km REAL DEFAULT 0, workout_minutes INTEGER DEFAULT 0, water_ml INTEGER DEFAULT 0,
                hr_series TEXT DEFAULT '', steps_series TEXT DEFAULT '', calories_series TEXT DEFAULT '',
                sleep_stages TEXT DEFAULT '', ai_review TEXT DEFAULT '', source TEXT DEFAULT 'apple_health',
                raw_json TEXT DEFAULT '', updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE health_workouts (
                id INTEGER PRIMARY KEY AUTOINCREMENT, strava_id TEXT UNIQUE NOT NULL, date TEXT NOT NULL,
                start_time TEXT DEFAULT '', sport_type TEXT DEFAULT 'Workout', name TEXT DEFAULT '',
                duration_sec INTEGER DEFAULT 0, distance_m REAL DEFAULT 0, calories REAL DEFAULT 0,
                avg_hr REAL DEFAULT 0, max_hr REAL DEFAULT 0, source TEXT DEFAULT 'strava',
                raw_json TEXT DEFAULT '{}', streams_json TEXT DEFAULT '',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            """
        )

        vn_tz = datetime.timezone(datetime.timedelta(hours=7))
        dt_day = datetime.datetime(2026, 12, 8, 8, 0, tzinfo=vn_tz)
        ts_day = int(dt_day.timestamp())
        bed_ts = int(datetime.datetime(2026, 12, 7, 23, 0, tzinfo=vn_tz).timestamp())
        wake_ts = int(datetime.datetime(2026, 12, 8, 6, 30, tzinfo=vn_tz).timestamp())
        w1_ts = int(datetime.datetime(2026, 12, 8, 17, 30, tzinfo=vn_tz).timestamp())
        w2_ts = int(datetime.datetime(2026, 12, 8, 19, 0, tzinfo=vn_tz).timestamp())

        # Pre-seed a Strava workout matching w1_ts (17:32, 1800s) with missing calories & HR
        conn.execute(
            "INSERT INTO health_workouts (strava_id, date, start_time, sport_type, name, duration_sec, distance_m, calories, avg_hr, max_hr, source) "
            "VALUES ('999001', '2026-12-08', '17:32', 'Run', 'Afternoon Run', 1800, 4200, 0, 0, 0, 'strava')"
        )
        conn.commit()

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            fitness_rows = [
                "Uid,Sid,Key,Time,Value,UpdateTime",
                f'1,1,heart_rate,{ts_day},"{json.dumps({"time": ts_day, "bpm": 72}).replace(chr(34), chr(34)*2)}",{ts_day}',
                f'1,1,resting_heart_rate,{ts_day},"{json.dumps({"date_time": ts_day, "bpm": 56}).replace(chr(34), chr(34)*2)}",{ts_day}',
                f'1,1,steps,{ts_day},"{json.dumps({"time": ts_day, "steps": 1200, "distance": 900, "calories": 45}).replace(chr(34), chr(34)*2)}",{ts_day}',
                f'1,1,calories,{ts_day},"{json.dumps({"time": ts_day, "calories": 50}).replace(chr(34), chr(34)*2)}",{ts_day}',
                f'1,1,sleep,{wake_ts},"{json.dumps({"bedtime": bed_ts, "wake_up_time": wake_ts, "duration": 450, "has_stage": True, "sleep_deep_duration": 110, "sleep_light_duration": 230, "sleep_rem_duration": 95, "sleep_awake_duration": 15}).replace(chr(34), chr(34)*2)}",{wake_ts}',
            ]
            zf.writestr("20261210_1_MiFitness_hlth_center_fitness_data.csv", "\n".join(fitness_rows))

            agg_rows = [
                "Uid,Sid,Tag,Key,Time,Value,UpdateTime",
                f'1,1,daily_report,steps,{ts_day},"{json.dumps({"steps": 9876, "distance": 7100}).replace(chr(34), chr(34)*2)}",{ts_day}',
                f'1,1,daily_report,calories,{ts_day},"{json.dumps({"calories": 610}).replace(chr(34), chr(34)*2)}",{ts_day}',
                f'1,1,daily_report,heart_rate,{ts_day},"{json.dumps({"avg_hr": 74, "avg_rhr": 56}).replace(chr(34), chr(34)*2)}",{ts_day}',
            ]
            zf.writestr("20261210_1_MiFitness_hlth_center_aggregated_fitness_data.csv", "\n".join(agg_rows))

            sport_rows = [
                "Uid,Sid,Key,Time,Category,Value,UpdateTime",
                f'1,1,outdoor_running,{w1_ts},run,"{json.dumps({"start_time": w1_ts, "duration": 1820, "distance": 4250, "calories": 320, "avg_hrm": 152, "max_hrm": 175}).replace(chr(34), chr(34)*2)}",{w1_ts}',
                f'1,1,badminton,{w2_ts},other,"{json.dumps({"start_time": w2_ts, "duration": 3600, "distance": 0, "calories": 480, "avg_hrm": 141, "max_hrm": 168}).replace(chr(34), chr(34)*2)}",{w2_ts}',
            ]
            zf.writestr("20261210_1_MiFitness_hlth_center_sport_record.csv", "\n".join(sport_rows))

        zip_bytes = buf.getvalue()
        try:
            res1 = import_mifitness_zip(zip_bytes, conn=conn)
            self.assertEqual(res1["days_inserted"], 1)
            self.assertEqual(res1["days_with_sleep_stages"], 1)
            self.assertEqual(res1["workouts_enriched_strava"], 1)
            self.assertEqual(res1["workouts_inserted"], 1)

            hm = conn.execute("SELECT * FROM health_metrics WHERE date = '2026-12-08'").fetchone()
            self.assertEqual(hm["steps"], 9876)
            self.assertEqual(hm["sleep_minutes"], 450)
            self.assertEqual(hm["bed_time"], "23:00")
            self.assertEqual(hm["wake_time"], "06:30")
            stages = json.loads(hm["sleep_stages"])
            self.assertEqual(stages["deep"], 110)
            self.assertEqual(stages["rem"], 95)

            # Should have 2 workouts total (enriched Strava + 1 new badminton), NOT 3
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM health_workouts").fetchone()[0], 2)
            strava_row = conn.execute("SELECT calories, avg_hr, source, raw_json FROM health_workouts WHERE strava_id = '999001'").fetchone()
            self.assertEqual(strava_row["calories"], 320.0)
            self.assertEqual(strava_row["avg_hr"], 152.0)
            self.assertEqual(strava_row["source"], "strava+mi_fitness")
            self.assertIn("mi_fitness", json.loads(strava_row["raw_json"]))

            # Second import of the exact same archive must skip everything cleanly
            res2 = import_mifitness_zip(zip_bytes, conn=conn)
            self.assertEqual(res2["days_inserted"], 0)
            self.assertEqual(res2["days_updated"], 0)
            self.assertEqual(res2["days_skipped_unchanged"], 1)
            self.assertEqual(res2["workouts_inserted"], 0)
            self.assertEqual(res2["workouts_enriched_strava"], 0)
            self.assertEqual(res2["workouts_skipped_unchanged"], 2)
        finally:
            conn.close()

    def test_mi_fitness_bulk_import_and_sleep_stages(self):
        import datetime
        import io
        import json
        import sqlite3
        import zipfile
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        from app import main
        from app.routers import health

        conn = sqlite3.connect(":memory:", check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE habits (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, streak INTEGER DEFAULT 0, best_streak INTEGER DEFAULT 0, updated_at DATETIME);
            CREATE TABLE habit_logs (id INTEGER PRIMARY KEY AUTOINCREMENT, habit_id INTEGER, date TEXT, status INTEGER DEFAULT 1, UNIQUE(habit_id, date));
            CREATE TABLE health_metrics (
                id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT UNIQUE NOT NULL,
                steps INTEGER DEFAULT 0, sleep_minutes INTEGER DEFAULT 0,
                bed_time TEXT DEFAULT '', wake_time TEXT DEFAULT '',
                resting_hr INTEGER DEFAULT 0, avg_hr INTEGER DEFAULT 0,
                active_calories REAL DEFAULT 0, distance_km REAL DEFAULT 0,
                workout_minutes INTEGER DEFAULT 0, water_ml INTEGER DEFAULT 0,
                hr_series TEXT DEFAULT '', steps_series TEXT DEFAULT '', calories_series TEXT DEFAULT '',
                sleep_stages TEXT DEFAULT '', ai_review TEXT DEFAULT '', source TEXT DEFAULT '', raw_json TEXT DEFAULT '{}',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            """
        )
        conn.execute(
            "INSERT INTO health_metrics (date, steps, sleep_minutes, active_calories, source) VALUES ('2026-12-09', 10500, 390, 500, 'apple_health')"
        )
        conn.commit()

        dt_09_wake = int(datetime.datetime(2026, 12, 9, 5, 1, tzinfo=health.VN_TZ).timestamp())
        dt_09_bed = int(datetime.datetime(2026, 12, 8, 22, 31, tzinfo=health.VN_TZ).timestamp())
        dt_08_day = int(datetime.datetime(2026, 12, 8, 0, 0, tzinfo=health.VN_TZ).timestamp())
        dt_09_day = int(datetime.datetime(2026, 12, 9, 0, 0, tzinfo=health.VN_TZ).timestamp())

        agg_csv = (
            "Uid,Sid,Tag,Key,Time,Value,UpdateTime\n"
            f"1,1,daily_report,steps,{dt_09_day},\"{json.dumps({'steps': 9123, 'distance': 6200}).replace('\"', '\"\"')}\",1\n"
            f"1,1,daily_report,steps,{dt_08_day},\"{json.dumps({'steps': 8400, 'distance': 5800}).replace('\"', '\"\"')}\",1\n"
            f"1,1,daily_report,calories,{dt_08_day},\"{json.dumps({'calories': 420}).replace('\"', '\"\"')}\",1\n"
            f"1,1,daily_report,heart_rate,{dt_08_day},\"{json.dumps({'avg_rhr': 57, 'avg_hr': 72}).replace('\"', '\"\"')}\",1\n"
        )
        sleep_payload = {
            "bedtime": dt_09_bed,
            "wake_up_time": dt_09_wake,
            "duration": 390,
            "sleep_deep_duration": 120,
            "sleep_light_duration": 200,
            "sleep_rem_duration": 70,
            "sleep_awake_duration": 0,
            "items": [
                {"start_time": dt_09_bed, "end_time": dt_09_bed + 7200, "state": 2},
                {"start_time": dt_09_bed + 7200, "end_time": dt_09_bed + 19200, "state": 3},
                {"start_time": dt_09_bed + 19200, "end_time": dt_09_wake, "state": 4},
            ],
        }
        fit_csv = (
            "Uid,Sid,Key,Time,Value,UpdateTime\n"
            f"1,1,sleep,{dt_09_wake},\"{json.dumps(sleep_payload).replace('\"', '\"\"')}\",1\n"
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("20261210_1_MiFitness_hlth_center_aggregated_fitness_data.csv", agg_csv)
            zf.writestr("20261210_1_MiFitness_hlth_center_fitness_data.csv", fit_csv)
        zip_bytes = buf.getvalue()

        class _NoClose:
            def __init__(self, inner): self._inner = inner
            def __getattr__(self, name): return getattr(self._inner, name)
            def close(self): pass

        try:
            with patch.object(health, "get_db_connection", side_effect=lambda: _NoClose(conn)):
                client = TestClient(main.app)
                resp = client.post(
                    "/api/health-metrics/import-bulk",
                    files={"file": ("export.zip", zip_bytes, "application/zip")},
                    data={"password": ""},
                )
                self.assertEqual(resp.status_code, 200)
                res = resp.json()
                self.assertEqual(res["status"], "ok")
                self.assertEqual(res["days_inserted"], 1)
                self.assertEqual(res["days_filled"], 1)
                self.assertEqual(res["sleep_stages_backfilled"], 1)

                r09 = conn.execute("SELECT steps, bed_time, wake_time, sleep_stages FROM health_metrics WHERE date='2026-12-09'").fetchone()
                self.assertEqual(r09["steps"], 10500)
                self.assertEqual(r09["bed_time"], "22:31")
                self.assertEqual(r09["wake_time"], "05:01")
                st = json.loads(r09["sleep_stages"])
                self.assertEqual(st["deep"], 120)
                self.assertEqual(st["light"], 200)
                self.assertEqual(st["rem"], 70)
                self.assertEqual(len(st["segments"]), 3)
                self.assertEqual([s["stage"] for s in st["segments"]], ["deep", "light", "rem"])

                r08 = conn.execute("SELECT steps, active_calories, resting_hr FROM health_metrics WHERE date='2026-12-08'").fetchone()
                self.assertEqual(r08["steps"], 8400)
                self.assertEqual(r08["active_calories"], 420.0)
                self.assertEqual(r08["resting_hr"], 57)
        finally:
            conn.close()

    def test_bus_directory_route_false_positive_and_freeform_boarding(self):
        import sqlite3
        from unittest.mock import patch
        from app.ai.hanoi_bus_data import HANOI_BUS_DIRECTORY
        from app.ai.route_planner import parse_route_query
        from app.routers import commute

        for line in ("31", "43", "54"):
            self.assertIn(line, HANOI_BUS_DIRECTORY)

        self.assertIsNone(parse_route_query("từ đầu tháng đến giờ tiêu hết bao nhiêu tiền"))
        self.assertIsNone(parse_route_query("từ hôm qua đến nay chi tiêu hết bao nhiêu"))

        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE saved_places (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, lat REAL, lon REAL, radius_m REAL DEFAULT 250);
            CREATE TABLE location_points (
                id INTEGER PRIMARY KEY AUTOINCREMENT, tst INTEGER NOT NULL, date TEXT NOT NULL, time TEXT NOT NULL,
                lat REAL NOT NULL, lon REAL NOT NULL, acc INTEGER DEFAULT 0, vel INTEGER DEFAULT 0, batt INTEGER DEFAULT 100,
                place_name TEXT DEFAULT '', raw_json TEXT DEFAULT '{}', created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE commute_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT NOT NULL, direction TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'on_bus',
                board_time TEXT NOT NULL, board_tst INTEGER NOT NULL, board_lat REAL DEFAULT 0, board_lon REAL DEFAULT 0, board_place TEXT DEFAULT '',
                alight_time TEXT DEFAULT '', alight_tst INTEGER DEFAULT 0, alight_lat REAL DEFAULT 0, alight_lon REAL DEFAULT 0, alight_place TEXT DEFAULT '',
                arrive_time TEXT DEFAULT '', arrive_tst INTEGER DEFAULT 0, arrive_lat REAL DEFAULT 0, arrive_lon REAL DEFAULT 0, arrive_place TEXT DEFAULT '',
                bus_duration_min REAL DEFAULT 0, bus_distance_km REAL DEFAULT 0, bus_avg_speed_kmh REAL DEFAULT 0, jam_minutes REAL DEFAULT 0,
                traffic_level TEXT DEFAULT 'clear', traffic_summary TEXT DEFAULT '', traffic_delay_min REAL DEFAULT 0,
                walk_duration_min REAL DEFAULT 0, walk_distance_m REAL DEFAULT 0, walk_avg_speed_kmh REAL DEFAULT 0, total_duration_min REAL DEFAULT 0,
                day_of_week INTEGER DEFAULT 0, hour_slot TEXT DEFAULT '', sample_count INTEGER DEFAULT 0, notes TEXT DEFAULT '',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE commute_samples (
                id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER NOT NULL, phase TEXT NOT NULL DEFAULT 'on_bus',
                tst INTEGER NOT NULL, time TEXT DEFAULT '', lat REAL NOT NULL, lon REAL NOT NULL, vel_kmh REAL DEFAULT 0, acc INTEGER DEFAULT 0,
                dist_to_dest_m REAL DEFAULT 0, traffic_level TEXT DEFAULT 'clear', traffic_delay_min REAL DEFAULT 0, map_eta_min REAL DEFAULT 0,
                road_name TEXT DEFAULT '', created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE commute_stops (
                id INTEGER PRIMARY KEY AUTOINCREMENT, direction TEXT NOT NULL, stop_type TEXT NOT NULL, name TEXT DEFAULT '',
                lat REAL NOT NULL, lon REAL NOT NULL, sample_count INTEGER DEFAULT 1, avg_walk_m REAL DEFAULT 0, avg_walk_min REAL DEFAULT 0,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP, UNIQUE(direction, stop_type)
            );
            INSERT INTO saved_places (name, lat, lon, radius_m) VALUES ('Đại học Bách khoa Hà Nội (HUST)', 21.0045, 105.8431, 350);
            INSERT INTO saved_places (name, lat, lon, radius_m) VALUES ('Home', 20.9951, 105.9453, 300);
            """
        )
        try:
            with (
                patch.object(commute, "query_route_traffic", return_value={"distance_m": 2500.0, "duration_min": 12.0, "traffic_delay_min": 0.0, "traffic_level": "clear", "provider": "osrm"}),
                patch("app.routers.location._resolve_stop_place_name", return_value="25 Lý Thường Kiệt"),
            ):
                conn.execute(
                    "INSERT INTO location_points (date, tst, time, lat, lon, vel, acc, batt, place_name) "
                    "VALUES ('2026-12-11', 1796950000, '07:10', 21.0045, 105.8431, 15, 10, 90, 'Đại học Bách khoa Hà Nội (HUST)')"
                )
                res_board = commute.start_bus_trip(conn, bus_line="31")
                self.assertTrue(res_board["ok"])
                self.assertIn("31", res_board["reply_text"])
                self.assertIn("inline_keyboard", res_board["reply_markup"])

                conn.execute(
                    "INSERT INTO location_points (date, tst, time, lat, lon, vel, acc, batt, place_name) "
                    "VALUES ('2026-12-11', 1796951200, '07:30', 21.0245, 105.8512, 2, 10, 88, '')"
                )
                res_alight = commute.alight_bus_trip(conn)
                self.assertTrue(res_alight["ok"])
                row = conn.execute("SELECT board_place, alight_place, notes FROM commute_sessions WHERE id = ?", (res_board["session_id"],)).fetchone()
                self.assertEqual(row["board_place"], "Đại học Bách khoa Hà Nội (HUST)")
                self.assertEqual(row["alight_place"], "25 Lý Thường Kiệt")
                self.assertIn("bus_line:31", row["notes"])
        finally:
            conn.close()

    def test_hust_exam_countdown_reads_hust_exams_table(self):
        import datetime
        import tempfile
        from unittest.mock import patch
        from app.routers import hust_academic

        vn_tz = datetime.timezone(datetime.timedelta(hours=7))
        future_date = (datetime.datetime.now(vn_tz).date() + datetime.timedelta(days=5)).isoformat()

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "test_countdown.db")

            def _make_conn():
                c = sqlite3.connect(db_path)
                c.row_factory = sqlite3.Row
                return c

            c_init = _make_conn()
            c_init.executescript(
                """
                CREATE TABLE hust_exams (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    course_code TEXT DEFAULT '',
                    course_name TEXT NOT NULL,
                    exam_type TEXT DEFAULT 'midterm',
                    date TEXT DEFAULT '',
                    start_time TEXT DEFAULT '',
                    end_time TEXT DEFAULT '',
                    location TEXT DEFAULT '',
                    topics TEXT DEFAULT '',
                    notes TEXT DEFAULT '',
                    source TEXT DEFAULT 'manual',
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE calendar_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    date TEXT NOT NULL,
                    start_time TEXT DEFAULT '',
                    end_time TEXT DEFAULT '',
                    location TEXT DEFAULT ''
                );
                """
            )
            c_init.execute(
                "INSERT INTO hust_exams (course_code, course_name, exam_type, date, start_time, location) VALUES (?, ?, ?, ?, ?, ?)",
                ("ME2011", "Đồ họa kỹ thuật II", "final", future_date, "09:30", "D3-201"),
            )
            c_init.commit()
            c_init.close()

            with patch.object(hust_academic, "get_db_connection", side_effect=_make_conn):
                res = hust_academic.get_hust_exam_countdown()
            self.assertEqual(len(res["exams"]), 1)
            self.assertEqual(res["exams"][0]["course_code"], "ME2011")
            self.assertEqual(res["exams"][0]["days_until"], 5)
            self.assertIsNotNone(res["next_exam"])
            self.assertEqual(res["next_exam"]["exam_type_label"], "Cuối kì")

    def test_auto_journal_runs_at_20h_for_yesterday(self):
        import asyncio
        import datetime
        import tempfile
        from unittest.mock import patch
        from app.ai import daily_journal

        vn_tz = datetime.timezone(datetime.timedelta(hours=7))

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "test_journal_20h.db")

            def _make_conn():
                c = sqlite3.connect(db_path)
                c.row_factory = sqlite3.Row
                return c

            c_init = _make_conn()
            c_init.executescript(
                """
                CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE journal_entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    date TEXT UNIQUE NOT NULL,
                    title TEXT DEFAULT '',
                    mood TEXT DEFAULT 'good',
                    gratitude TEXT DEFAULT '',
                    improvement TEXT DEFAULT '',
                    content TEXT DEFAULT '',
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE health_metrics (date TEXT PRIMARY KEY, steps INTEGER DEFAULT 0, sleep_minutes INTEGER DEFAULT 0);
                """
            )
            c_init.execute("INSERT INTO health_metrics (date, steps, sleep_minutes) VALUES ('2026-12-13', 9800, 450)")
            c_init.commit()
            c_init.close()

            class _DtMidday(datetime.datetime):
                @classmethod
                def now(cls, tz=None):
                    return datetime.datetime(2026, 12, 14, 12, 5, tzinfo=vn_tz)

            class _DtEvening(datetime.datetime):
                @classmethod
                def now(cls, tz=None):
                    return datetime.datetime(2026, 12, 14, 20, 5, tzinfo=vn_tz)

            captured_dates = []

            async def _fake_synth(target_date=None, skip_if_exists=False, override_mood=None):
                captured_dates.append(target_date)
                return f"ok:{target_date}", {"date": target_date}

            def _fake_get_setting(k, env_key="", default=None):
                c = _make_conn()
                try:
                    r = c.execute("SELECT value FROM settings WHERE key = ?", (k,)).fetchone()
                    return r["value"] if r else default
                finally:
                    c.close()

            with (
                patch.object(daily_journal, "get_db_connection", side_effect=_make_conn),
                patch.object(daily_journal, "get_setting", side_effect=_fake_get_setting),
                patch.object(daily_journal, "synthesize_and_save_daily_journal", side_effect=_fake_synth),
            ):
                with patch.object(daily_journal.datetime, "datetime", _DtMidday):
                    self.assertIsNone(asyncio.run(daily_journal.check_and_run_midday_journal()))
                self.assertEqual(captured_dates, [])

                with (
                    patch.object(daily_journal.datetime, "datetime", _DtEvening),
                    patch("app.ai.telegram_bot._get_bot_token", return_value=""),
                ):
                    out_date = asyncio.run(daily_journal.check_and_run_midday_journal())
                self.assertEqual(out_date, "2026-12-13")
                self.assertEqual(captured_dates, ["2026-12-13"])

    def test_web_ai_chat_endpoints(self):
        import tempfile
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        import app.database as db_mod
        import app.main as main_mod
        import app.ai.telegram_bot as tg_mod
        from app.cloud_persistence import cancel_gist_backup

        cancel_gist_backup()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            db_path = os.path.join(tmp_dir, "web_ai_chat.db")
            orig_db_path = db_mod.DB_PATH
            try:
                db_mod.DB_PATH = db_path
                db_mod.init_db()
            finally:
                db_mod.DB_PATH = orig_db_path

            def _conn():
                conn = sqlite3.connect(db_path, check_same_thread=False)
                conn.row_factory = sqlite3.Row
                return conn

            client = TestClient(main_mod.app)

            async def _fake_handle(chat_id: str, text: str):
                tg_mod._append_chat_history(chat_id, text, f"Echo: {text}")
                return (f"Echo: {text}", False, [], [])

            with (
                patch.object(main_mod, "get_db_connection", side_effect=_conn),
                patch.object(db_mod, "get_db_connection", side_effect=_conn),
                patch.object(tg_mod, "get_db_connection", side_effect=_conn),
                patch.dict(os.environ, {"APP_PIN": ""}, clear=False),
                patch("app.ai.telegram_bot._handle_ai_message", side_effect=_fake_handle),
                patch("app.ai.places_search.is_place_search_query", return_value=False),
                patch("app.cloud_persistence.schedule_gist_backup", lambda *a, **k: None),
                patch.object(main_mod, "schedule_cloud_push", lambda *a, **k: None),
            ):
                main_mod.cache_invalidate("auth:")

                r_empty = client.post("/api/ai/chat", json={"message": "   "})
                self.assertEqual(r_empty.status_code, 400)

                r_post = client.post("/api/ai/chat", json={"message": "Check chi tiêu tuần này"})
                self.assertEqual(r_post.status_code, 200, r_post.text)
                body = r_post.json()
                self.assertEqual(body["reply"], "Echo: Check chi tiêu tuần này")
                self.assertFalse(body["mutated"])

                r_hist = client.get("/api/ai/chat/history?limit=10")
                self.assertEqual(r_hist.status_code, 200, r_hist.text)
                msgs = r_hist.json().get("messages", [])
                self.assertEqual(len(msgs), 1)
                self.assertEqual(msgs[0]["user_text"], "Check chi tiêu tuần này")

                r_del = client.delete("/api/ai/chat/history")
                self.assertEqual(r_del.status_code, 200, r_del.text)
                self.assertEqual(r_del.json().get("status"), "cleared")

                r_hist_after = client.get("/api/ai/chat/history")
                self.assertEqual(r_hist_after.json().get("messages"), [])

    def test_index_prelock_class_when_pin_enabled(self):
        import tempfile
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        import app.database as db_mod
        import app.main as main_mod

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            db_path = os.path.join(tmp_dir, "prelock.db")
            orig_db_path = db_mod.DB_PATH
            try:
                db_mod.DB_PATH = db_path
                db_mod.init_db()
            finally:
                db_mod.DB_PATH = orig_db_path

            def _conn():
                conn = sqlite3.connect(db_path, check_same_thread=False)
                conn.row_factory = sqlite3.Row
                return conn

            client = TestClient(main_mod.app)
            with (
                patch.object(main_mod, "get_db_connection", side_effect=_conn),
                patch.dict(os.environ, {"APP_PIN": "123456"}, clear=False),
            ):
                main_mod.cache_invalidate("auth:")
                r_locked = client.get("/")
                self.assertEqual(r_locked.status_code, 200)
                self.assertIn('class="pin-prelocked"', r_locked.text)

                r_login = client.post("/api/auth/login", json={"pin": "123456"})
                self.assertEqual(r_login.status_code, 200)
                r_unlocked = client.get("/")
                self.assertEqual(r_unlocked.status_code, 200)
                self.assertNotIn('class="pin-prelocked"', r_unlocked.text)


if __name__ == "__main__":
    unittest.main()
