import asyncio
import datetime
import os
import sqlite3
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
os.environ["TURSO_DATABASE_URL"] = ""
os.environ["TURSO_AUTH_TOKEN"] = ""


class _NoCloseConn:
    def __init__(self, inner):
        self._inner = inner

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def close(self):
        pass


def _build_full_test_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE todos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT DEFAULT '',
            due_date TEXT DEFAULT '',
            priority TEXT DEFAULT 'normal',
            status TEXT DEFAULT 'pending',
            category TEXT DEFAULT 'Personal',
            pomodoro_est INTEGER DEFAULT 1,
            completed_at DATETIME,
            updated_at DATETIME
        );
        CREATE TABLE habits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            streak INTEGER DEFAULT 0,
            best_streak INTEGER DEFAULT 0,
            updated_at DATETIME
        );
        CREATE TABLE habit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            habit_id INTEGER NOT NULL,
            date TEXT NOT NULL,
            status INTEGER DEFAULT 1,
            UNIQUE(habit_id, date)
        );
        CREATE TABLE deleted_records (
            table_name TEXT NOT NULL,
            record_uid TEXT NOT NULL,
            deleted_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (table_name, record_uid)
        );
        CREATE TABLE notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            content TEXT DEFAULT '',
            category TEXT DEFAULT 'Personal',
            is_pinned INTEGER DEFAULT 0,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL,
            month TEXT NOT NULL,
            week TEXT DEFAULT '',
            type TEXT NOT NULL,
            amount REAL NOT NULL,
            category TEXT NOT NULL,
            description TEXT DEFAULT '',
            note TEXT DEFAULT '',
            raw_description TEXT DEFAULT '',
            ai_confidence REAL DEFAULT 1.0,
            is_manual_category INTEGER DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            amount REAL NOT NULL,
            billing_cycle TEXT NOT NULL,
            category TEXT DEFAULT 'Bills & Utilities',
            start_date TEXT DEFAULT '',
            end_date TEXT DEFAULT '',
            status TEXT DEFAULT 'active',
            notes TEXT DEFAULT ''
        );
        CREATE TABLE category_budgets (
            category TEXT PRIMARY KEY,
            monthly_limit REAL NOT NULL,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE debts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            person TEXT NOT NULL,
            amount REAL NOT NULL,
            direction TEXT NOT NULL DEFAULT 'owed_to_me',
            note TEXT DEFAULT '',
            due_date TEXT DEFAULT '',
            status TEXT DEFAULT 'open',
            settled_at DATETIME,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE calendar_events (
            id TEXT PRIMARY KEY,
            date TEXT NOT NULL,
            start_time TEXT DEFAULT '',
            end_time TEXT DEFAULT '',
            title TEXT NOT NULL,
            location TEXT DEFAULT '',
            description TEXT DEFAULT ''
        );
        CREATE TABLE health_metrics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL UNIQUE,
            steps INTEGER DEFAULT 0,
            sleep_minutes INTEGER DEFAULT 0,
            bed_time TEXT DEFAULT '',
            wake_time TEXT DEFAULT '',
            resting_hr INTEGER DEFAULT 0,
            active_calories REAL DEFAULT 0,
            distance_km REAL DEFAULT 0,
            workout_minutes INTEGER DEFAULT 0,
            source TEXT DEFAULT 'apple_health'
        );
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
            notes TEXT DEFAULT ''
        );
        CREATE TABLE hust_courses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            credits INTEGER DEFAULT 3,
            status TEXT DEFAULT 'completed',
            letter_grade TEXT DEFAULT 'A',
            grade_point REAL DEFAULT 4.0,
            semester TEXT DEFAULT '20251',
            class_code TEXT DEFAULT '',
            schedule_info TEXT DEFAULT '',
            notes TEXT DEFAULT ''
        );
        CREATE TABLE hust_profile (
            id INTEGER PRIMARY KEY,
            student_name TEXT DEFAULT 'Nguyễn Tuấn Đạt',
            student_id TEXT DEFAULT '202517183',
            class_name TEXT DEFAULT 'Cơ điện tử 03-K70',
            cohort TEXT DEFAULT 'K70',
            program_name TEXT DEFAULT 'Kỹ thuật Cơ điện tử',
            school_name TEXT DEFAULT 'SME',
            student_email TEXT DEFAULT '',
            admission_year TEXT DEFAULT '2025',
            high_school TEXT DEFAULT '',
            hometown TEXT DEFAULT '',
            target_cpa REAL DEFAULT 3.65,
            total_required_credits INTEGER DEFAULT 132
        );
        CREATE TABLE english_sessions (id TEXT PRIMARY KEY, date TEXT NOT NULL, topic TEXT DEFAULT '');
        CREATE TABLE daily_activity_logs (id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT NOT NULL, time TEXT NOT NULL, content TEXT NOT NULL, source TEXT DEFAULT 'telegram');
        CREATE TABLE telegram_chat_history (id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT NOT NULL, user_text TEXT NOT NULL, bot_reply TEXT NOT NULL);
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
            day_of_week INTEGER DEFAULT 0, hour_slot TEXT DEFAULT '', sample_count INTEGER DEFAULT 0, notes TEXT DEFAULT ''
        );
        CREATE TABLE commute_stops (
            id INTEGER PRIMARY KEY AUTOINCREMENT, direction TEXT NOT NULL, stop_type TEXT NOT NULL, name TEXT DEFAULT '',
            lat REAL NOT NULL, lon REAL NOT NULL, sample_count INTEGER DEFAULT 1, avg_walk_m REAL DEFAULT 0, avg_walk_min REAL DEFAULT 0,
            UNIQUE(direction, stop_type)
        );
        """
    )
    conn.execute("INSERT INTO hust_profile (id) VALUES (1)")
    conn.execute("INSERT INTO saved_places (name, lat, lon, radius_m) VALUES ('Home', 20.9951, 105.9453, 300)")
    conn.execute("INSERT INTO saved_places (name, lat, lon, radius_m) VALUES ('Đại học Bách khoa Hà Nội (HUST)', 21.0045, 105.8431, 350)")
    conn.execute("INSERT INTO todos (title, due_date, priority, status, category) VALUES ('Ôn Đồ họa kỹ thuật', '2026-12-10', 'high', 'pending', 'Học tập')")
    conn.execute("INSERT INTO habits (name, streak, best_streak) VALUES ('10k steps (previous day)', 3, 5)")
    conn.execute("INSERT INTO habit_logs (habit_id, date, status) VALUES (1, '2026-12-09', 1)")
    conn.execute("INSERT INTO transactions (date, month, type, amount, category, description) VALUES ('2026-12-09', '2026-12', 'expense', 45000, 'Food', 'Cơm trưa')")
    conn.execute("INSERT INTO category_budgets (category, monthly_limit) VALUES ('Food', 3000000)")
    conn.execute("INSERT INTO subscriptions (name, amount, billing_cycle, end_date, status) VALUES ('ElevenLabs Starter', 175000, 'monthly', '2026-12-12', 'active')")
    conn.execute("INSERT INTO debts (person, amount, direction, note, due_date, status) VALUES ('Minh', 250000, 'owed_to_me', 'Tiền ăn nhóm', '2026-12-15', 'open')")
    conn.execute("INSERT INTO calendar_events (id, date, start_time, end_time, title) VALUES ('ev1', '2026-12-09', '14:00', '16:00', 'Học trên lớp')")
    conn.execute("INSERT INTO calendar_events (id, date, start_time, end_time, title) VALUES ('ev2', '2026-12-15', '00:00', '23:59', '🎂 Sinh nhật bạn A')")
    conn.execute("INSERT INTO health_metrics (date, steps, sleep_minutes, bed_time, wake_time, resting_hr, active_calories) VALUES ('2026-12-08', 11200, 390, '23:30', '06:00', 62, 720)")
    conn.execute("INSERT INTO hust_courses (code, name, credits, status, letter_grade, grade_point) VALUES ('MI1114', 'Giải tích I', 4, 'completed', 'B', 3.0)")
    conn.commit()
    return conn


class TestAssistantPersona(unittest.TestCase):
    def test_25_scenario_context_completeness(self):
        from app.ai import telegram_bot

        raw_conn = _build_full_test_db()
        today = datetime.date(2026, 12, 9)  # Wednesday = Thứ Tư
        fake_weather = {
            "temp_c": 21.5,
            "feels_like_c": 21.0,
            "humidity_pct": 74,
            "condition": "Ít mây",
            "today_min_c": 17.0,
            "today_max_c": 24.0,
            "today_rain_prob_pct": 15,
            "tomorrow_min_c": 18.0,
            "tomorrow_max_c": 25.0,
            "tomorrow_rain_prob_pct": 60,
            "rain_advice": "Ít khả năng mưa",
        }

        try:
            with (
                patch.object(telegram_bot, "get_db_connection", return_value=_NoCloseConn(raw_conn)),
                patch.object(telegram_bot, "_get_vn_today", return_value=today),
                patch.object(telegram_bot, "_fetch_hanoi_weather_cached", return_value=fake_weather),
                patch.object(telegram_bot, "_build_finance_summary", return_value="Mock summary"),
                patch.object(telegram_bot, "_call_gworkspace", return_value={"status": "ok", "items": []}),
                patch("app.routers.hust_academic.ensure_hust_seeded"),
            ):
                ctx = telegram_bot._load_ai_context()
        finally:
            raw_conn.close()

        # Verify context covers every everyday personal assistant domain
        self.assertEqual(ctx["weekday_vn"], "Thứ Tư")
        self.assertEqual(ctx["weather_today"]["temp_c"], 21.5)
        self.assertIn("today_free_slots", ctx)
        self.assertEqual(ctx["today_free_slots"]["days"], 1)
        self.assertIsNotNone(ctx["recent_health_7d"]["latest_health"])
        self.assertEqual(ctx["recent_health_7d"]["avg_sleep_hours_7d"], 6.5)
        self.assertEqual(ctx["recent_health_7d"]["avg_steps_7d"], 11200)
        self.assertEqual(ctx["category_budgets_status"][0]["category"], "Food")
        self.assertEqual(ctx["category_budgets_status"][0]["spent"], 45000)
        self.assertEqual(ctx["open_debts"][0]["person"], "Minh")
        self.assertEqual(ctx["upcoming_birthdays_30d"][0]["days_until"], 6)
        self.assertEqual(ctx["active_subscriptions"][0]["days_until_renewal"], 3)

    def test_natural_assistant_actions_roundtrip(self):
        from app.ai import telegram_bot

        raw_conn = _build_full_test_db()
        today = datetime.date(2026, 12, 9)
        actions = [
            {"type": "update_transaction", "match_description": "Cơm trưa", "amount": 55000, "category": "Food", "description": "Cơm trưa + trà đá"},
            {"type": "add_debt", "person": "Hùng", "amount": 120000, "direction": "i_owe", "note": "Cà phê"},
            {"type": "settle_debt", "person": "Minh"},
            {"type": "uncheck_habit", "habit_name": "10k steps"},
            {"type": "complete_todo", "title": "Đồ họa kỹ thuật"},
            {"type": "delete_todo", "title": "Đồ họa kỹ thuật"},
            {"type": "delete_transaction", "match_description": "Cơm trưa"},
        ]

        try:
            with (
                patch.object(telegram_bot, "get_db_connection", return_value=_NoCloseConn(raw_conn)),
                patch.object(telegram_bot, "_get_vn_today", return_value=today),
            ):
                mutated, notes = telegram_bot._execute_bot_actions(actions, user_text="sửa và dọn giúp tôi")

            self.assertTrue(mutated)
            self.assertEqual(len(notes), 7)
            self.assertEqual(raw_conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0], 0)
            self.assertEqual(raw_conn.execute("SELECT COUNT(*) FROM todos").fetchone()[0], 0)
            self.assertEqual(raw_conn.execute("SELECT COUNT(*) FROM habit_logs").fetchone()[0], 0)
            self.assertEqual(raw_conn.execute("SELECT status FROM debts WHERE person = 'Minh'").fetchone()[0], "settled")
            self.assertEqual(raw_conn.execute("SELECT amount FROM debts WHERE person = 'Hùng'").fetchone()[0], 120000.0)
        finally:
            raw_conn.close()

    def test_handle_ai_message_persona_prompt_and_markdown_strip(self):
        from app.ai import telegram_bot

        raw_conn = _build_full_test_db()
        today = datetime.date(2026, 12, 9)
        captured = {}
        captured_fin = {}

        def _fake_llm(sys_p, user_p, api_key):
            captured["sys"] = sys_p
            captured["user"] = user_p
            return {"reply": "**Chào bạn**, hôm nay Thứ Tư thời tiết 21.5°C rất dễ chịu!", "actions": []}

        def _fake_llm_fin(sys_p, user_p, api_key):
            captured_fin["sys"] = sys_p
            captured_fin["user"] = user_p
            return {"reply": "Ngân sách và công nợ tháng này vẫn ổn định.", "actions": []}

        try:
            with (
                patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"}),
                patch.object(telegram_bot, "get_db_connection", return_value=_NoCloseConn(raw_conn)),
                patch.object(telegram_bot, "_get_vn_today", return_value=today),
                patch.object(telegram_bot, "_fetch_hanoi_weather_cached", return_value={"temp_c": 21.5, "condition": "Ít mây"}),
                patch.object(telegram_bot, "_build_finance_summary", return_value="Mock summary"),
                patch("app.routers.hust_academic.ensure_hust_seeded"),
                patch("app.ai.speaking_assessor._call_openrouter_json", side_effect=_fake_llm),
                patch.object(telegram_bot, "_call_gworkspace", return_value={"status": "ok", "items": []}),
            ):
                reply, mutated, _, _ = asyncio.run(telegram_bot._handle_ai_message("999", "Hôm nay thứ mấy, thời tiết sao và nên làm gì tối nay?"))

            with (
                patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"}),
                patch.object(telegram_bot, "get_db_connection", return_value=_NoCloseConn(raw_conn)),
                patch.object(telegram_bot, "_get_vn_today", return_value=today),
                patch.object(telegram_bot, "_fetch_hanoi_weather_cached", return_value={"temp_c": 21.5, "condition": "Ít mây"}),
                patch.object(telegram_bot, "_build_finance_summary", return_value="Mock summary"),
                patch("app.routers.hust_academic.ensure_hust_seeded"),
                patch("app.ai.speaking_assessor._call_openrouter_json", side_effect=_fake_llm_fin),
                patch.object(telegram_bot, "_call_gworkspace", return_value={"status": "ok", "items": []}),
            ):
                asyncio.run(telegram_bot._handle_ai_message("998", "Gợi ý chiến lược tối ưu chi tiêu và cân đối tài chính tháng này cho tôi"))
        finally:
            raw_conn.close()
        self.assertFalse(mutated)
        self.assertNotIn("**", reply)
        self.assertIn("Thứ Tư", captured["user"])
        self.assertIn("Hanoi Weather", captured["user"])
        self.assertNotIn("Category Budgets Burn", captured["user"])
        self.assertNotIn("Open Debts", captured["user"])
        self.assertIn("Recent Health 7d", captured["user"])
        self.assertIn("EMOTIONALLY INTELLIGENT", captured["sys"])
        self.assertIn("Category Budgets Burn", captured_fin["user"])
        self.assertIn("Open Debts", captured_fin["user"])

    def test_telegram_tx_id_time_guard_and_followup_finance_intent(self):
        from app.ai import telegram_bot

        raw_conn = _build_full_test_db()
        today = datetime.date(2026, 12, 9)
        # Ensure created_at column exists like production transactions table
        try:
            raw_conn.execute("ALTER TABLE transactions ADD COLUMN created_at DATETIME DEFAULT '2026-12-09 16:45:00'")
        except Exception:
            pass
        raw_conn.execute("UPDATE transactions SET id = 123, amount = 1000, description = 'Lam tron', created_at = '2026-12-09 08:24:00'")
        raw_conn.execute(
            "INSERT INTO transactions (id, date, month, type, amount, category, description, created_at) VALUES (127, '2026-12-09', '2026-12', 'expense', 260000, 'Food', 'NGUYEN TUAN DAT thanh toan', '2026-12-09 18:58:00')"
        )
        raw_conn.commit()

        try:
            with (
                patch.object(telegram_bot, "get_db_connection", side_effect=lambda: _NoCloseConn(raw_conn)),
                patch.object(telegram_bot, "_get_vn_today", return_value=today),
                patch.object(telegram_bot, "_fetch_hanoi_weather_cached", return_value={"temp_c": 22.0, "condition": "Nắng"}),
                patch.object(telegram_bot, "_build_finance_summary", return_value="Mock summary"),
                patch("app.routers.hust_academic.ensure_hust_seeded"),
            ):
                # 1. Follow-up question without finance keywords must still load today_transactions with id + time
                ctx = telegram_bot._load_ai_context(
                    user_text="những gì mà nhiều thế",
                    history_text="User: từ 3 giờ chiều đến giờ tôi tiêu hết bao nhiêu tiền\nAssistant: Đã chi 260,000 VND.",
                )
                self.assertTrue(len(ctx["today_transactions"]) >= 2)
                tx127 = [t for t in ctx["today_transactions"] if t["id"] == 127][0]
                self.assertEqual(tx127["time"], "18:58")

                # 2. Bogus tx_id=123 with user mentioning 260k must NOT overwrite #123 (1,000 VND); resolves to #127 instead
                mutated, notes = telegram_bot._execute_bot_actions(
                    [
                        {"type": "update_transaction", "tx_id": 123, "category": "Invest & Savings", "note": "Cho TDAT vay"},
                        {"type": "add_debt", "person": "TDAT", "amount": 260000, "direction": "owed_to_me"},
                        {"type": "add_debt", "person": "TDAT", "amount": 260000, "direction": "owed_to_me"},
                    ],
                    user_text="260 này là tiền cho tdat vay",
                )
                self.assertTrue(mutated)
                row123 = raw_conn.execute("SELECT amount, description FROM transactions WHERE id = 123").fetchone()
                row127 = raw_conn.execute("SELECT amount, category, note FROM transactions WHERE id = 127").fetchone()
                self.assertEqual(row123["amount"], 1000.0)
                self.assertEqual(row123["description"], "Lam tron")
                self.assertEqual(row127["category"], "Invest & Savings")
                self.assertEqual(row127["note"], "Cho TDAT vay")
                tdat_debts = raw_conn.execute("SELECT COUNT(*) FROM debts WHERE person = 'TDAT'").fetchone()[0]
                self.assertEqual(tdat_debts, 1)
        finally:
            raw_conn.close()


if __name__ == "__main__":
    unittest.main()
