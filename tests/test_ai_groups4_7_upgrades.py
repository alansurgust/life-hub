from __future__ import annotations

import asyncio
import gc
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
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
import app.ai.ai_tools as ai_tools_mod
import app.ai.llm_client as llm_mod
import app.ai.places_search as places_mod
import app.ai.speaking_assessor as sa_mod
import app.ai.telegram_actions as tg_actions_mod
import app.ai.telegram_bot as tg_bot_mod
import app.ai.telegram_briefings as tg_briefings_mod
import app.ai.voice_stt as voice_stt_mod
import app.routers.commute as commute_mod
import app.routers.english as english_mod
import app.routers.health as health_mod
import app.routers.hust_academic as hust_mod

from tests.evals.golden_assistant_eval import run_golden_eval


def _make_isolated_db(tmp_dir: str) -> str:
    db_path = os.path.join(tmp_dir, "test_ai_groups4_7.db")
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


class TestAIGroups4To7Upgrades(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = _make_isolated_db(self._tmp.name)
        self._conn_fn = _connect_factory(self.db_path)

        with tg_bot_mod._STATE_LOCK:
            tg_bot_mod._CHAT_HISTORY.clear()
            tg_bot_mod._LAST_UNDO_BY_CHAT.clear()
            tg_bot_mod._PENDING_UNDO.clear()
            tg_bot_mod._PENDING_DISAMBIG.clear()
            tg_bot_mod._PENDING_CONFIRM_OPS.clear()
            tg_bot_mod._LAST_INTERACTION_META.clear()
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
            ai_tools_mod,
            places_mod,
            sa_mod,
            tg_actions_mod,
            tg_bot_mod,
            tg_briefings_mod,
            commute_mod,
            english_mod,
            health_mod,
            hust_mod,
        )
        for mod in modules:
            if hasattr(mod, "get_db_connection"):
                stack.enter_context(patch.object(mod, "get_db_connection", self._conn_fn))

    # ── Group 4: Proactive Planning, Exam Prep, Conflict Detection, Reminders, Gmail ──

    def test_group4_exam_study_scheduler_and_hust_what_if(self):
        today = tg_bot_mod._get_vn_today()
        exam_date = (today + __import__("datetime").timedelta(days=5)).isoformat()
        conn = self._conn_fn()
        try:
            conn.execute(
                "INSERT INTO hust_exams (course_code, course_name, exam_type, date, start_time, location) "
                "VALUES ('MI1121', 'Giải tích 2', 'final', ?, '07:30', 'D3-201')",
                (exam_date,),
            )
            conn.execute(
                "INSERT OR REPLACE INTO hust_courses (code, name, credits, module_group, status, grade_point, qt_score) "
                "VALUES ('MI1111', 'Giải tích 1', 4, 'CSCLN', 'completed', 3.5, 8.5)"
            )
            conn.execute(
                "INSERT OR REPLACE INTO hust_courses (code, name, credits, module_group, status, grade_point, qt_score) "
                "VALUES ('MI1121', 'Giải tích 2', 4, 'CSCLN', 'in_progress', NULL, 8.0)"
            )
            conn.commit()

            study = ai_tools_mod.plan_exam_study_schedule(conn, days_ahead=14)
            self.assertGreaterEqual(study["exam_count"], 1)
            self.assertGreaterEqual(len(study["study_blocks"]), 1)
            self.assertGreaterEqual(len(study["recommended_actions"]), 1)
            self.assertEqual(study["recommended_actions"][0]["type"], "batch_add_calendar_events")

            wif = ai_tools_mod.query_gpa_what_if(
                conn, target_cpa=3.6, current_midterm=8.0, midterm_weight=0.3, credits=4, course_name="Giải tích 2"
            )
            self.assertIn("course_scenarios", wif)
            self.assertGreater(len(wif["course_scenarios"]), 0)
        finally:
            conn.close()

        with ExitStack() as stack:
            self._patch_all_dbs(stack)
            client = TestClient(main_mod.app)
            resp = client.get("/api/hust/what-if?target_cpa=3.6&midterm_score=8.0&credits=4")
            self.assertEqual(resp.status_code, 200)
            body = resp.json()
            self.assertAlmostEqual(body["target_cpa"], 3.6, places=2)
            self.assertTrue(body["course_scenarios"])

    def test_group4_calendar_conflicts_recurrence_and_grouped_undo(self):
        tomorrow = (tg_bot_mod._get_vn_today() + __import__("datetime").timedelta(days=1)).isoformat()
        conn = self._conn_fn()
        try:
            conn.execute(
                "INSERT INTO calendar_events (id, date, start_time, end_time, all_day, title) "
                "VALUES ('existing_ev_1', ?, '09:00', '11:00', 0, 'Họp đồ án')",
                (tomorrow,),
            )
            conn.commit()
            conflicts = tg_actions_mod.check_calendar_time_conflicts(conn, tomorrow, "09:30", "10:30")
            self.assertTrue(any("Họp đồ án" in c for c in conflicts))
        finally:
            conn.close()

        u_ops = []
        with ExitStack() as stack:
            self._patch_all_dbs(stack)
            mutated, notes = tg_actions_mod._execute_bot_actions(
                [
                    {
                        "type": "add_calendar_event",
                        "title": "Ôn tập tuần",
                        "date": tomorrow,
                        "start_time": "09:30",
                        "end_time": "10:30",
                        "repeat_weeks": 3,
                    }
                ],
                undo_ops_out=u_ops,
                chat_id="test_cal_chat",
                confirm_destructive=False,
            )
            self.assertTrue(mutated)
            self.assertTrue(any("trùng" in n.lower() or "Họp đồ án" in n for n in notes))
            self.assertTrue(any(op.get("op") == "delete_calendar_events" and len(op.get("ids") or []) == 3 for op in u_ops))

            conn = self._conn_fn()
            try:
                cnt_before = conn.execute("SELECT COUNT(*) FROM calendar_events WHERE title = 'Ôn tập tuần'").fetchone()[0]
                self.assertEqual(cnt_before, 3)
            finally:
                conn.close()

            undo_summary = tg_actions_mod.execute_undo_ops(u_ops)
            self.assertTrue(bool(undo_summary))
            conn = self._conn_fn()
            try:
                cnt_after = conn.execute("SELECT COUNT(*) FROM calendar_events WHERE title = 'Ôn tập tuần'").fetchone()[0]
                kept = conn.execute("SELECT COUNT(*) FROM calendar_events WHERE id = 'existing_ev_1'").fetchone()[0]
                self.assertEqual(cnt_after, 0)
                self.assertEqual(kept, 1)
            finally:
                conn.close()

    def test_group4_overdue_backlog_due_reminders_and_gmail_scanner(self):
        today = tg_bot_mod._get_vn_today()
        past_due = (today - __import__("datetime").timedelta(days=10)).isoformat()
        recent_due = (today - __import__("datetime").timedelta(days=2)).isoformat()
        stale_created = (today - __import__("datetime").timedelta(days=10)).isoformat() + " 08:00:00"
        conn = self._conn_fn()
        try:
            conn.execute(
                "INSERT INTO todos (title, due_date, status, priority, created_at) VALUES (?, ?, 'pending', 'high', ?)",
                ("Nộp báo cáo thực tập", past_due, stale_created),
            )
            conn.execute(
                "INSERT INTO todos (title, due_date, status, priority, created_at) VALUES (?, ?, 'pending', 'normal', ?)",
                ("Dọn tài liệu cũ", recent_due, stale_created),
            )
            conn.execute(
                "INSERT INTO telegram_reminders (chat_id, content, remind_at_tst, remind_time_str, status) "
                "VALUES ('web_ui', 'Uống thuốc vitamin', ?, '08:00', 'pending')",
                (int(time.time()) - 120,),
            )
            conn.commit()

            backlog = ai_tools_mod.find_overdue_backlog_todos(conn, days=7)
            self.assertGreaterEqual(backlog["overdue_count"], 2)
            self.assertGreaterEqual(backlog["stale_count"], 1)
            self.assertGreaterEqual(len(backlog["items"]), 1)
        finally:
            conn.close()

        with ExitStack() as stack:
            self._patch_all_dbs(stack)
            client = TestClient(main_mod.app)
            due_resp = client.get("/api/reminders/due")
            self.assertEqual(due_resp.status_code, 200)
            items = due_resp.json().get("items") or []
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["content"], "Uống thuốc vitamin")

            ack_resp = client.post(f"/api/reminders/{items[0]['id']}/ack")
            self.assertEqual(ack_resp.status_code, 200)
            self.assertEqual(ack_resp.json().get("status"), "ok")

            due_after = client.get("/api/reminders/due").json().get("items") or []
            self.assertEqual(due_after, [])

            stack.enter_context(patch.object(tg_briefings_mod, "_get_gworkspace_config", return_value=("https://gw.test", "sec")))
            stack.enter_context(patch.object(tg_briefings_mod, "_get_bot_token", return_value=""))
            stack.enter_context(
                patch.object(
                    tg_briefings_mod,
                    "_call_gworkspace",
                    AsyncMock(
                        return_value={
                            "ok": True,
                            "messages": [
                                {
                                    "id": "m1",
                                    "subject": "Thông báo lịch thi cuối kỳ & hạn đóng học phí 2026-12-28",
                                    "from": "daotao@hust.edu.vn",
                                    "snippet": "Sinh viên vui lòng kiểm tra lịch thi và hạn đóng học phí trước 28/12.",
                                    "date": "2026-12-19",
                                }
                            ],
                        }
                    ),
                )
            )
            scan_res = asyncio.run(tg_briefings_mod.scan_actionable_emails(chat_id="12345", max_send=3))
            self.assertTrue(scan_res["ok"])
            self.assertGreaterEqual(len(scan_res["items"]), 1)

    # ── Group 5: Cross-Domain Insights, Sleep Stage Coach, Commute Copilot, Anchor, Habit Nudges ──

    def test_group5_cross_domain_insights_sleep_coaching_and_habit_micro_coaching(self):
        today = tg_bot_mod._get_vn_today()
        tomorrow = (today + __import__("datetime").timedelta(days=1)).isoformat()
        conn = self._conn_fn()
        try:
            conn.execute("DELETE FROM transactions")
            conn.execute("INSERT INTO habits (name, target_days) VALUES ('Đọc sách 20p', 7)")
            hid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

            for offset in range(1, 7):
                d_iso = (today - __import__("datetime").timedelta(days=offset)).isoformat()
                is_short = offset <= 3
                sleep_min = 310 if is_short else 470
                stages = json.dumps({"deep": 45 if is_short else 105, "light": 210, "rem": 55 if is_short else 110, "awake": 12})
                conn.execute(
                    "INSERT INTO health_metrics (date, sleep_minutes, bed_time, wake_time, resting_hr, sleep_stages) "
                    "VALUES (?, ?, '23:30', '06:30', 60, ?)",
                    (d_iso, sleep_min, stages),
                )
                amt = 180000 if is_short else 60000
                conn.execute(
                    "INSERT INTO transactions (date, month, week, type, amount, category, description) VALUES (?, ?, ?, 'expense', ?, 'Food', 'Bữa tối')",
                    (d_iso, d_iso[:7], f"{d_iso[:4]}-W50", amt),
                )
                if not is_short:
                    conn.execute("INSERT INTO habit_logs (habit_id, date, status) VALUES (?, ?, 1)", (hid, d_iso))

            conn.execute(
                "INSERT INTO calendar_events (id, date, start_time, end_time, all_day, title) "
                "VALUES ('early_class', ?, '07:30', '09:30', 0, 'Lớp sáng sớm')",
                (tomorrow,),
            )
            conn.commit()

            ins = ai_tools_mod.query_cross_domain_insights(conn, days=30)
            self.assertGreaterEqual(ins["sleep_days_analyzed"], 6)
            self.assertGreaterEqual(ins["short_sleep_days"], 3)
            self.assertGreaterEqual(ins["normal_sleep_days"], 3)
            self.assertGreater(ins["avg_food_bev_short_sleep"], ins["avg_food_bev_normal_sleep"])
            self.assertTrue(len(ins["insights"]) >= 1)

            coach = ai_tools_mod.get_sleep_stage_coaching(conn)
            self.assertIn("recovery_score", coach)
            self.assertTrue(coach["recommended_bedtime"])
            self.assertEqual(coach["tomorrow_earliest_event"]["start_time"], "07:30")

            habit_nudge = ai_tools_mod.build_habit_micro_coaching(
                conn,
                now_vn=__import__("datetime").datetime(today.year, today.month, today.day, 20, 30, tzinfo=tg_bot_mod.VN_TZ),
            )
            self.assertIn("Đọc sách 20p", habit_nudge.get("pending_names") or [])
        finally:
            conn.close()

        with ExitStack() as stack:
            self._patch_all_dbs(stack)
            client = TestClient(main_mod.app)
            resp = client.get("/api/health/sleep-coach")
            self.assertEqual(resp.status_code, 200)
            self.assertIn("recovery_score", resp.json())

    def test_group5_commute_copilot_stale_alight_and_saved_places_anchor(self):
        now_vn = main_mod.get_vn_now()
        today_iso = now_vn.date().isoformat()
        tomorrow_iso = (now_vn.date() + __import__("datetime").timedelta(days=1)).isoformat()
        now_tst = int(now_vn.timestamp())
        conn = self._conn_fn()
        try:
            conn.execute(
                "INSERT INTO commute_sessions (date, direction, status, board_time, board_tst, board_place) "
                "VALUES (?, 'to_hust', 'on_bus', '07:00', ?, 'Nhà')",
                (today_iso, now_tst - 40 * 60),
            )
            conn.execute(
                "INSERT INTO location_points (tst, date, time, lat, lon, vel, place_name) "
                "VALUES (?, ?, ?, 21.0049, 105.8442, 1.0, 'HUST')",
                (now_tst - 60, today_iso, now_vn.strftime("%H:%M")),
            )
            conn.execute(
                "INSERT INTO hust_exams (course_code, course_name, exam_type, date, start_time, location) "
                "VALUES ('IT3011', 'Cấu trúc dữ liệu', 'final', ?, '08:00', 'D3-101')",
                (tomorrow_iso,),
            )
            conn.commit()

            stale = commute_mod.detect_stale_alight_candidates(conn, now_vn=now_vn)
            self.assertEqual(len(stale), 1)
            self.assertEqual(stale[0]["near_place"], "HUST")

            advice = ai_tools_mod.build_commute_copilot_advice(conn)
            self.assertIsNotNone(advice.get("recommended_departure"))
            self.assertTrue(advice.get("advice_text"))
        finally:
            conn.close()

        with ExitStack() as stack:
            self._patch_all_dbs(stack)
            client = TestClient(main_mod.app)
            cop = client.get("/api/commute/copilot")
            self.assertEqual(cop.status_code, 200)
            self.assertTrue(cop.json().get("stale_alight_candidates"))

            conn = self._conn_fn()
            try:
                conn.execute("DELETE FROM location_points")
                conn.execute("DELETE FROM saved_places")
                conn.execute("INSERT INTO saved_places (name, lat, lon, radius_m) VALUES ('Nhà riêng', 21.0285, 105.8542, 150)")
                conn.commit()
            finally:
                conn.close()

            anchor = asyncio.run(places_mod.resolve_anchor_location(""))
            self.assertTrue(anchor["ok"])
            self.assertFalse(anchor["is_gps"])
            self.assertEqual(anchor["label"], "Nhà riêng")

    # ── Group 6: Smart Uploads, Voice Chat, F5 Card Re-hydration, Roleplay & Static Contracts ──

    def test_group6_smart_uploads_action_cards_and_f5_persistence(self):
        today_iso = tg_bot_mod._get_vn_today().isoformat()
        with ExitStack() as stack:
            self._patch_all_dbs(stack)
            stack.enter_context(patch.object(tg_bot_mod, "get_setting", return_value="sk-or-test"))
            client = TestClient(main_mod.app)

            # 1) Health OCR upload -> F5 history rehydration -> save_health_ocr
            stack.enter_context(
                patch.object(
                    llm_mod,
                    "call_openrouter_vision_async",
                    AsyncMock(
                        return_value={
                            "kind": "health_ocr",
                            "health_preview": {
                                "date": today_iso,
                                "steps": 9200,
                                "sleep_minutes": 440,
                                "resting_hr": 58,
                                "notes": "MiFitness snapshot",
                            },
                        }
                    ),
                )
            )
            up_h = client.post("/api/ai/chat/upload", files={"file": ("health.jpg", b"fakeimg", "image/jpeg")})
            self.assertEqual(up_h.status_code, 200)
            h_body = up_h.json()
            self.assertEqual(h_body["upload_kind"], "health_ocr")
            h_tok = h_body["pending_health_token"]
            self.assertTrue(h_tok)

            hist = client.get("/api/ai/chat/history?limit=10").json()
            self.assertTrue(any(c.get("token") == h_tok and c.get("kind") == "health_ocr" for c in hist.get("active_pending_cards") or []))

            act_h = client.post("/api/ai/action", json={"kind": "save_health_ocr", "token": h_tok}).json()
            self.assertTrue(act_h.get("mutated"))

            conn = self._conn_fn()
            try:
                row = conn.execute("SELECT steps, sleep_minutes FROM health_metrics WHERE date = ?", (today_iso,)).fetchone()
                self.assertIsNotNone(row)
                self.assertEqual(int(row["steps"]), 9200)
            finally:
                conn.close()

            # 2) Schedule OCR upload -> save_schedule_ocr
            with patch.object(
                llm_mod,
                "call_openrouter_vision_async",
                AsyncMock(
                    return_value={
                        "kind": "schedule_ocr",
                        "schedule_preview": {
                            "title": "Họp CLB Robotics",
                            "date": today_iso,
                            "start_time": "18:00",
                            "end_time": "19:30",
                            "location": "C1-202",
                            "kind": "calendar_event",
                        },
                    }
                ),
            ):
                up_s = client.post("/api/ai/chat/upload", files={"file": ("sched.jpg", b"fakeimg", "image/jpeg")}).json()
            self.assertEqual(up_s["upload_kind"], "schedule_ocr")
            act_s = client.post("/api/ai/action", json={"kind": "save_schedule_ocr", "token": up_s["pending_schedule_token"]}).json()
            self.assertTrue(act_s.get("mutated"))

            conn = self._conn_fn()
            try:
                ev = conn.execute("SELECT title FROM calendar_events WHERE title = 'Họp CLB Robotics'").fetchone()
                self.assertIsNotNone(ev)
            finally:
                conn.close()

            # 3) Bulk Batch upload -> partial selection confirm_batch -> dismiss_card
            with patch.object(
                llm_mod,
                "call_openrouter_vision_async",
                AsyncMock(
                    return_value={
                        "kind": "bulk_batch",
                        "bulk_items": [
                            {"kind": "todo", "title": "Ôn chương 1", "date": today_iso},
                            {"kind": "todo", "title": "Ôn chương 2", "date": today_iso},
                        ],
                    }
                ),
            ):
                up_b = client.post("/api/ai/chat/upload", files={"file": ("batch.jpg", b"fakeimg", "image/jpeg")}).json()
            self.assertEqual(up_b["upload_kind"], "bulk_batch")
            b_tok = up_b["pending_batch_token"]
            act_b = client.post("/api/ai/action", json={"kind": "confirm_batch", "token": b_tok, "selected_indices": [0]}).json()
            self.assertTrue(act_b.get("mutated"))

            conn = self._conn_fn()
            try:
                todos = [r["title"] for r in conn.execute("SELECT title FROM todos").fetchall()]
                self.assertIn("Ôn chương 1", todos)
                self.assertNotIn("Ôn chương 2", todos)
            finally:
                conn.close()

            # Dismiss check
            with patch.object(
                llm_mod,
                "call_openrouter_vision_async",
                AsyncMock(
                    return_value={
                        "kind": "schedule_ocr",
                        "schedule_preview": {"title": "Nháp lịch", "date": today_iso, "start_time": "10:00", "end_time": "11:00"},
                    }
                ),
            ):
                up_d = client.post("/api/ai/chat/upload", files={"file": ("dismiss.jpg", b"fakeimg", "image/jpeg")}).json()
            d_tok = up_d["pending_schedule_token"]
            dis = client.post("/api/ai/action", json={"kind": "dismiss_card", "token": d_tok}).json()
            self.assertTrue(dis.get("ok"))
            hist2 = client.get("/api/ai/chat/history?limit=10").json()
            self.assertFalse(any(c.get("token") == d_tok for c in hist2.get("active_pending_cards") or []))

    def test_group6_voice_chat_and_english_roleplay_mode(self):
        with ExitStack() as stack:
            self._patch_all_dbs(stack)
            stack.enter_context(
                patch.object(voice_stt_mod, "transcribe_audio_bytes", AsyncMock(return_value=("chi cà phê 35k", "webm")))
            )
            stack.enter_context(
                patch.object(
                    sa_mod,
                    "_call_openrouter_json",
                    return_value={
                        "reply": "Sure, one iced latte coming right up!",
                        "corrections": [{"original": "I want coffee", "fixed": "I'd like a coffee", "note": "More polite"}],
                        "suggested_vocab": [{"word": "beverage", "phonetic": "/ˈbevərɪdʒ/", "meaning": "đồ uống", "example": "Hot or cold beverage?"}],
                    },
                )
            )
            stack.enter_context(patch.object(config_mod, "get_setting", return_value="sk-or-test"))

            client = TestClient(main_mod.app)
            v_resp = client.post("/api/ai/chat/voice", files={"file": ("voice.webm", b"RIFF_AUDIO", "audio/webm")})
            self.assertEqual(v_resp.status_code, 200)
            v_body = v_resp.json()
            self.assertEqual(v_body["transcript"], "chi cà phê 35k")
            self.assertTrue(v_body["mutated"])

            rp_resp = client.post("/api/ai/speaking/roleplay", json={"message": "I want coffee", "scenario": "coffee", "reset": True})
            self.assertEqual(rp_resp.status_code, 200)
            rp_body = rp_resp.json()
            self.assertIn("latte", rp_body["reply"])
            self.assertEqual(len(rp_body["corrections"]), 1)
            self.assertTrue(rp_body.get("new_vocab_saved"))

            conn = self._conn_fn()
            try:
                tx = conn.execute("SELECT amount FROM transactions WHERE description LIKE '%cà phê%' OR note LIKE '%cà phê%'").fetchone()
                self.assertIsNotNone(tx)
                self.assertEqual(float(tx["amount"]), 35000.0)
                vocab = conn.execute("SELECT word FROM english_vocab WHERE word = 'beverage'").fetchone()
                self.assertIsNotNone(vocab)
            finally:
                conn.close()

    def test_group6_frontend_static_contracts_v21050(self):
        version_txt = Path(_ROOT_DIR, "VERSION").read_text(encoding="utf-8").strip()
        index_html = Path(_ROOT_DIR, "static", "index.html").read_text(encoding="utf-8")
        sw_js = Path(_ROOT_DIR, "static", "sw.js").read_text(encoding="utf-8")
        drawer_js = Path(_ROOT_DIR, "static", "js", "ai_chat_drawer.js").read_text(encoding="utf-8")
        sys_js = Path(_ROOT_DIR, "static", "js", "system_health.js").read_text(encoding="utf-8")

        for dom_id in ("aiChatMicBtn", "aiChatStopBtn", "aiChatMemoryBtn", "aiMemoryPanel"):
            self.assertIn(f'id="{dom_id}"', index_html)
        self.assertIn("toggleAiVoiceInput()", index_html)
        self.assertRegex(index_html, rf"ai_chat_drawer\.js\?v={re.escape(version_txt)}")
        self.assertIn(f"lifehub-v{version_txt}", sw_js)

        for token in (
            "MediaRecorder",
            "/api/ai/chat/voice",
            "dragover",
            "paste",
            "data-ai-deeplink",
            "SAFE_TAB_MAP",
            "aiRoleplayStartChip",
            "startAiRoleplayMode",
            "/api/ai/speaking/roleplay",
            "/api/reminders/due",
            "/api/ai/usage",
            "confirm_batch",
            "save_health_ocr",
            "save_schedule_ocr",
            "retry_ai",
            "dismiss_card",
        ):
            self.assertIn(token, drawer_js)

        for token in ("ai_usage", "today_tokens", "budget_tokens"):
            self.assertIn(token, sys_js)

    # ── Group 7: Telemetry, Daily Budget Fallback, Retry Token & Golden Evals ──

    def test_group7_usage_telemetry_budget_exceeded_offline_fallback_and_retry(self):
        with ExitStack() as stack:
            self._patch_all_dbs(stack)
            llm_mod._log_ai_usage_safe(feature="chat", model="google/gemini-2.5-flash", input_tokens=400, output_tokens=200, latency_ms=250, success=True)
            llm_mod._log_ai_usage_safe(feature="vision", model="google/gemini-2.5-flash", input_tokens=300, output_tokens=150, latency_ms=350, success=True)

            client = TestClient(main_mod.app)
            put_b = client.put("/api/ai/usage/budget", json={"budget_tokens": 500})
            self.assertEqual(put_b.status_code, 200)
            self.assertEqual(put_b.json()["budget_tokens"], 500)

            usage = client.get("/api/ai/usage").json()
            self.assertGreaterEqual(usage["total_tokens"], 1050)
            self.assertEqual(usage["calls_today"], 2)
            self.assertTrue(usage["budget_exceeded"])

            # Budget exceeded -> local rule fallback still handles quick logging offline without OpenRouter
            stack.enter_context(patch.object(tg_bot_mod, "get_setting", return_value="sk-or-test"))
            reply, mutated, _, _ = asyncio.run(tg_bot_mod._handle_ai_message("web_ui", "chi trà sữa 45k"))
            self.assertTrue(mutated)
            self.assertIn("45", reply)

            # Retry token persistence + /api/ai/action retry_ai
            fb_txt, fb_mut, rtok = asyncio.run(
                tg_bot_mod._handle_ai_failure_fallback("web_ui", "phân tích kế hoạch quý này")
            )
            self.assertFalse(fb_mut)
            self.assertTrue(fb_txt)
            self.assertTrue(rtok)
            self.assertEqual((tg_bot_mod._LAST_INTERACTION_META.get("web_ui") or {}).get("pending_retry_token"), rtok)

            with patch.object(
                tg_bot_mod,
                "_handle_ai_message",
                AsyncMock(return_value=("Đã thử lại thành công", True, "", None)),
            ):
                retry_resp = client.post("/api/ai/action", json={"kind": "retry_ai", "token": rtok}).json()
            self.assertTrue(retry_resp.get("mutated"))
            self.assertIn("thử lại", retry_resp.get("reply", "").lower())

    def test_group7_golden_assistant_eval_100pct(self):
        report = run_golden_eval()
        self.assertGreaterEqual(report["total"], 32)
        self.assertEqual(
            report["passed"],
            report["total"],
            f"Golden eval failures: {[r for r in report['results'] if not r['ok']]}",
        )
        self.assertEqual(report["score_pct"], 100.0)


if __name__ == "__main__":
    unittest.main()
