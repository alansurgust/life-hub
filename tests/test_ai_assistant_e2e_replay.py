from __future__ import annotations

import asyncio
import datetime
import gc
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
os.environ["SKIP_INITIAL_SEED"] = "1"

from fastapi.testclient import TestClient

import app.database as db_mod
import app.main as main_mod
import app.ai.ai_tools as ai_tools
import app.ai.llm_client as llm_client
import app.ai.telegram_actions as tg_actions
import app.ai.telegram_bot as tg_bot


def _make_isolated_db(tmp_dir: str) -> str:
    db_path = os.path.join(tmp_dir, "test_e2e_replay.db")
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


class TestAIAssistantE2EReplay(unittest.TestCase):
    def setUp(self):
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp_dir.cleanup)
        self.addCleanup(gc.collect)
        self._db_path = _make_isolated_db(self._tmp_dir.name)
        self._conn_fn = _connect_factory(self._db_path)
        self._orig_db_path = db_mod.DB_PATH
        db_mod.DB_PATH = self._db_path
        self.addCleanup(setattr, db_mod, "DB_PATH", self._orig_db_path)
        for mod in (db_mod, main_mod, tg_bot):
            if hasattr(mod, "get_db_connection"):
                p = patch.object(mod, "get_db_connection", side_effect=self._conn_fn)
                p.start()
                self.addCleanup(p.stop)

    def test_01_deterministic_finance_window_and_followup(self):
        now_dt = datetime.datetime.now().replace(hour=19, minute=30, second=0, microsecond=0)
        today = now_dt.date().isoformat()
        week_str = f"{today[:4]}-W{now_dt.date().isocalendar()[1]:02d}"

        conn = self._conn_fn()
        try:
            conn.execute(
                "INSERT INTO transactions (date, month, week, type, amount, category, description, created_at) "
                "VALUES (?, ?, ?, 'expense', ?, 'Food', 'Bữa sáng', ?)",
                (today, today[:7], week_str, 45000, f"{today} 09:15:00"),
            )
            conn.execute(
                "INSERT INTO transactions (date, month, week, type, amount, category, description, created_at) "
                "VALUES (?, ?, ?, 'expense', ?, 'Beverage', 'Trà sữa chiều', ?)",
                (today, today[:7], week_str, 65000, f"{today} 16:10:00"),
            )
            conn.execute(
                "INSERT INTO transactions (date, month, week, type, amount, category, description, created_at) "
                "VALUES (?, ?, ?, 'expense', ?, 'Transport', 'Grab tối', ?)",
                (today, today[:7], week_str, 120000, f"{today} 18:20:00"),
            )
            conn.commit()
        finally:
            conn.close()

        conn_ro = self._conn_fn()
        try:
            res1 = ai_tools.try_deterministic_finance_answer(
                conn_ro,
                "từ 3 giờ chiều đến giờ tôi tiêu hết bao nhiêu tiền",
                today,
                history_text="",
            )
            self.assertIsNotNone(res1)
            self.assertIn("185,000", res1)
            self.assertNotIn("45,000", res1)

            res2 = ai_tools.try_deterministic_finance_answer(
                conn_ro,
                "những gì mà nhiều thế",
                today,
                history_text=(
                    "User: từ 3 giờ chiều đến giờ tôi tiêu hết bao nhiêu tiền\n"
                    f"Assistant: {res1}"
                ),
            )
            self.assertIsNotNone(res2)
            self.assertIn("Trà sữa chiều", res2)
            self.assertIn("Grab tối", res2)
            self.assertNotIn("Bữa sáng", res2)
        finally:
            conn_ro.close()

    def test_02_model_routing_and_two_step_tool_calling(self):
        self.assertEqual(
            llm_client.select_model_for_feature("chào bạn"),
            "google/gemini-2.5-flash-lite",
        )
        self.assertEqual(
            llm_client.select_model_for_feature(
                "tháng trước tôi chi bao nhiêu tiền Grab và chuyển 260k cho TDAT vay"
            ),
            "google/gemini-2.5-flash",
        )

        today_dt = datetime.date.today()
        today = today_dt.isoformat()
        week_str = f"{today[:4]}-W{today_dt.isocalendar()[1]:02d}"
        conn = self._conn_fn()
        try:
            conn.execute(
                "INSERT INTO transactions (date, month, week, type, amount, category, description, created_at) "
                "VALUES (?, ?, ?, 'expense', ?, 'Transport', 'GrabBike đi học', ?)",
                (today, today[:7], week_str, 38000, f"{today} 08:00:00"),
            )
            conn.commit()
        finally:
            conn.close()

        captured_prompts = []

        async def _fake_async_llm(sys_p: str, user_p: str, **kwargs):
            captured_prompts.append(user_p)
            if len(captured_prompts) == 1:
                return {
                    "tool_calls": [
                        {"name": "query_transactions", "args": {"search": "Grab", "limit": 5}}
                    ]
                }
            return {
                "reply": "Tháng này bạn có 1 chuyến GrabBike đi học hết 38,000 VND.",
                "actions": [],
            }

        with (
            patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"}),
            patch("app.ai.llm_client.call_openrouter_json_async", side_effect=_fake_async_llm),
            patch.object(tg_bot, "_get_vn_today", return_value=today_dt),
            patch.object(tg_bot, "_fetch_hanoi_weather_cached", return_value={"temp_c": 22.0, "condition": "Nắng"}),
            patch.object(tg_bot, "_build_finance_summary", return_value="Mock finance summary"),
            patch.object(tg_bot, "_call_gworkspace", return_value={"status": "ok", "items": []}),
            patch("app.routers.hust_academic.ensure_hust_seeded"),
        ):
            reply, mutated, _, _ = asyncio.run(
                tg_bot._handle_ai_message("12345", "kiểm tra lịch sử cuốc Grab của tôi")
            )

        self.assertFalse(mutated)
        self.assertEqual(len(captured_prompts), 2)
        self.assertIn("GrabBike đi học", captured_prompts[1])
        self.assertIn("38,000", reply)

    def test_03_new_actions_roundtrip_and_undo(self):
        today_dt = datetime.date.today()
        today = today_dt.isoformat()
        week_str = f"{today[:4]}-W{today_dt.isocalendar()[1]:02d}"
        conn = self._conn_fn()
        try:
            conn.execute(
                "INSERT INTO transactions (id, date, month, week, type, amount, category, description) "
                "VALUES (501, ?, ?, ?, 'expense', 300000, 'Food', 'Đi siêu thị')",
                (today, today[:7], week_str),
            )
            conn.execute(
                "INSERT INTO debts (id, person, amount, direction, note, status) "
                "VALUES (601, 'Minh', 500000, 'owed_to_me', 'Ứng tiền', 'open')"
            )
            conn.execute(
                "INSERT INTO calendar_events (id, date, start_time, end_time, title, location, google_event_id) "
                "VALUES ('ev-1', ?, '09:00', '10:30', 'Họp lab', 'B1', 'gcal-ev-1')",
                (today,),
            )
            conn.execute(
                "INSERT INTO hust_exams (id, course_name, exam_type, date, start_time, location) "
                "VALUES (701, 'Giải tích 1', 'final', ?, '07:30', 'D3-201')",
                (today,),
            )
            conn.execute(
                "INSERT INTO notes (id, title, content, category) "
                "VALUES (801, 'Ý tưởng đồ án', 'Bản nháp 1', 'Study')"
            )
            conn.commit()
        finally:
            conn.close()

        undo_ops = []
        created_exp = []
        created_todos = []
        gcal_ops = []
        actions = [
            {
                "type": "split_transaction",
                "transaction_id": 501,
                "splits": [
                    {"amount": 200000, "category": "Food", "description": "Đồ ăn"},
                    {"amount": 100000, "category": "Shopping", "description": "Đồ gia dụng"},
                ],
            },
            {"type": "partial_settle_debt", "debt_id": 601, "paid_amount": 200000},
            {"type": "update_calendar_event", "event_id": "ev-1", "location": "C7-302"},
            {"type": "update_exam", "exam_id": 701, "location": "D5-401"},
            {"type": "update_note", "note_id": 801, "content": "Bản hoàn chỉnh"},
            {"type": "log_health", "date": today, "steps": 8500, "sleep_minutes": 440},
        ]
        mutated, applied = tg_actions._execute_bot_actions(
            actions,
            created_exp,
            created_todos,
            undo_ops_out=undo_ops,
            gcal_ops_out=gcal_ops,
            confirm_destructive=False,
        )
        self.assertTrue(mutated)
        self.assertGreaterEqual(len(applied), 6)
        self.assertTrue(any(op.get("op") == "update" and op.get("google_event_id") == "gcal-ev-1" for op in gcal_ops))

        conn_chk = self._conn_fn()
        try:
            row501 = conn_chk.execute("SELECT amount FROM transactions WHERE id=501").fetchone()
            self.assertIsNotNone(row501)
            self.assertEqual(row501["amount"], 200000)
            split_rows = conn_chk.execute("SELECT amount FROM transactions WHERE id >= 501 ORDER BY id").fetchall()
            self.assertEqual([r["amount"] for r in split_rows], [200000, 100000])
            self.assertEqual(conn_chk.execute("SELECT amount FROM debts WHERE id=601").fetchone()["amount"], 300000)
            self.assertEqual(conn_chk.execute("SELECT location FROM calendar_events WHERE id='ev-1'").fetchone()["location"], "C7-302")
            self.assertEqual(conn_chk.execute("SELECT location FROM hust_exams WHERE id=701").fetchone()["location"], "D5-401")
            self.assertEqual(conn_chk.execute("SELECT content FROM notes WHERE id=801").fetchone()["content"], "Bản hoàn chỉnh")
            self.assertEqual(conn_chk.execute("SELECT steps FROM health_metrics WHERE date=?", (today,)).fetchone()["steps"], 8500)
        finally:
            conn_chk.close()

        undone = tg_actions.execute_undo_ops(undo_ops)
        self.assertGreaterEqual(len(undone), 5)

        conn_undo = self._conn_fn()
        try:
            row501_u = conn_undo.execute("SELECT amount FROM transactions WHERE id=501").fetchone()
            self.assertIsNotNone(row501_u)
            self.assertEqual(row501_u["amount"], 300000)
            self.assertEqual(conn_undo.execute("SELECT COUNT(*) FROM transactions WHERE id >= 501").fetchone()[0], 1)
            self.assertEqual(conn_undo.execute("SELECT amount FROM debts WHERE id=601").fetchone()["amount"], 500000)
            self.assertEqual(conn_undo.execute("SELECT location FROM calendar_events WHERE id='ev-1'").fetchone()["location"], "B1")
            self.assertEqual(conn_undo.execute("SELECT content FROM notes WHERE id=801").fetchone()["content"], "Bản nháp 1")
        finally:
            conn_undo.close()

    def test_04_ambiguity_and_dry_run_confirmation(self):
        today_dt = datetime.date.today()
        today = today_dt.isoformat()
        week_str = f"{today[:4]}-W{today_dt.isocalendar()[1]:02d}"
        conn = self._conn_fn()
        try:
            conn.execute("INSERT INTO todos (title, due_date, status) VALUES ('Báo cáo tuần 1', ?, 'pending')", (today,))
            conn.execute("INSERT INTO todos (title, due_date, status) VALUES ('Báo cáo đồ án', ?, 'pending')", (today,))
            conn.execute(
                "INSERT INTO transactions (id, date, month, week, type, amount, category, description) "
                "VALUES (901, ?, ?, ?, 'expense', 99000, 'Food', 'Cơm trưa')",
                (today, today[:7], week_str),
            )
            conn.commit()
        finally:
            conn.close()

        choices_out = []
        confirm_out = []
        mutated, applied = tg_actions._execute_bot_actions(
            [
                {"type": "complete_todo", "title": "Báo cáo"},
                {"type": "delete_transaction", "transaction_id": 901},
            ],
            [],
            [],
            pending_choices_out=choices_out,
            confirm_queue_out=confirm_out,
            confirm_destructive=True,
        )

        self.assertFalse(mutated)
        self.assertEqual(len(applied), 0)
        self.assertEqual(len(choices_out), 1)
        self.assertGreaterEqual(len(choices_out[0]["options"]), 2)
        self.assertEqual(len(confirm_out), 1)
        conn_chk = self._conn_fn()
        try:
            self.assertIsNotNone(conn_chk.execute("SELECT id FROM transactions WHERE id=901").fetchone())
        finally:
            conn_chk.close()

    def test_05_balance_drift_and_refund_pair_detection(self):
        today_dt = datetime.date.today()
        today = today_dt.isoformat()
        week_str = f"{today[:4]}-W{today_dt.isocalendar()[1]:02d}"
        conn = self._conn_fn()
        try:
            conn.execute(
                "INSERT INTO transactions (id, date, month, week, type, amount, category, description, balance, created_at) "
                "VALUES (11, ?, ?, ?, 'expense', 78000, 'Transport', 'THE QUOC TE GRAB RIDE', 1500000, ?)",
                (today, today[:7], week_str, f"{today} 10:00:00"),
            )
            conn.execute(
                "INSERT INTO transactions (id, date, month, week, type, amount, category, description, balance, created_at) "
                "VALUES (12, ?, ?, ?, 'income', 78000, 'Salary & Income', 'HOAN TIEN GRAB TRIP', 1578000, ?)",
                (today, today[:7], week_str, f"{today} 10:25:00"),
            )
            conn.commit()
            res = ai_tools.detect_balance_drift_and_refund_pairs(conn)
        finally:
            conn.close()

        self.assertTrue(len(res.get("unpaired_refunds", [])) >= 1)
        pair = res["unpaired_refunds"][0]
        self.assertEqual(pair["expense_id"], 11)
        self.assertEqual(pair["income_id"], 12)
        self.assertEqual(pair["amount"], 78000)

    def test_06_memory_distillation_and_logged_notifications(self):
        with patch.object(tg_bot, "send_telegram_message", return_value=True):
            asyncio.run(tg_bot.send_logged_telegram_message("67890", "-50,000 VND Trà sữa", context_tag="[TX #99]"))
        conn_chk = self._conn_fn()
        try:
            rows = conn_chk.execute(
                "SELECT user_text, bot_reply FROM telegram_chat_history WHERE chat_id='67890'"
            ).fetchall()
            self.assertEqual(len(rows), 1)
            self.assertIn("[TX #99]", rows[0]["user_text"])
        finally:
            conn_chk.close()

        for idx in range(25):
            msg = (
                "Nhớ rằng tôi luôn thích uống bạc xỉu ít đá buổi sáng"
                if idx == 0
                else f"Tin nhắn {idx}"
            )
            tg_bot._append_chat_history("distill-chat", msg, f"Phản hồi {idx}")

        tg_bot._append_chat_history("distill-chat", "Tin nhắn tràn 26", "Phản hồi tràn 26")

        conn_notes = self._conn_fn()
        try:
            notes = conn_notes.execute("SELECT title, content FROM notes WHERE title='Trí nhớ hội thoại dài hạn'").fetchall()
            self.assertGreaterEqual(len(notes), 1)
            self.assertIn("bạc xỉu", notes[0]["content"])
        finally:
            conn_notes.close()

    def test_07_web_ai_chat_action_and_upload_endpoints(self):
        today_dt = datetime.date.today()
        today = today_dt.isoformat()
        week_str = f"{today[:4]}-W{today_dt.isocalendar()[1]:02d}"
        conn = self._conn_fn()
        try:
            conn.execute(
                "INSERT INTO transactions (id, date, month, week, type, amount, category, description) "
                "VALUES (999, ?, ?, ?, 'expense', 120000, 'Food', 'Món test xóa')",
                (today, today[:7], week_str),
            )
            conn.commit()
        finally:
            conn.close()

        ClientCtx = TestClient(main_mod.app)
        if True:
            with (
                patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"}),
                patch(
                    "app.ai.llm_client.call_openrouter_json_async",
                    return_value={
                        "reply": "Bạn xác nhận xóa giao dịch #999 nhé?",
                        "actions": [{"type": "delete_transaction", "transaction_id": 999}],
                    },
                ),
                patch.object(tg_bot, "_get_vn_today", return_value=today_dt),
                patch.object(tg_bot, "_fetch_hanoi_weather_cached", return_value={"temp_c": 22.0, "condition": "Nắng"}),
                patch.object(tg_bot, "_build_finance_summary", return_value="Mock summary"),
                patch.object(tg_bot, "_call_gworkspace", return_value={"status": "ok", "items": []}),
                patch("app.routers.hust_academic.ensure_hust_seeded"),
            ):
                resp = ClientCtx.post("/api/ai/chat", json={"message": "xóa giao dịch 999"})
            self.assertEqual(resp.status_code, 200)
            data = resp.json()
            self.assertFalse(data["mutated"])
            token = data.get("pending_confirm_token")
            self.assertTrue(token)

            act_resp = ClientCtx.post("/api/ai/action", json={"kind": "confirmop", "token": token})
            self.assertEqual(act_resp.status_code, 200)
            act_data = act_resp.json()
            self.assertTrue(act_data["ok"])
            self.assertTrue(act_data["mutated"])

            conn_chk = self._conn_fn()
            try:
                self.assertIsNone(conn_chk.execute("SELECT id FROM transactions WHERE id=999").fetchone())
            finally:
                conn_chk.close()

            with (
                patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"}),
                patch(
                    "app.ai.llm_client.call_openrouter_json_async",
                    return_value={
                        "reply": "Đã đọc file ghi chú kế hoạch thi.",
                        "actions": [{"type": "add_note", "title": "Ôn tập TXT", "content": "Nội dung từ file", "category": "Study"}],
                    },
                ),
                patch.object(tg_bot, "_get_vn_today", return_value=today_dt),
                patch.object(tg_bot, "_fetch_hanoi_weather_cached", return_value={"temp_c": 22.0, "condition": "Nắng"}),
                patch.object(tg_bot, "_build_finance_summary", return_value="Mock summary"),
                patch.object(tg_bot, "_call_gworkspace", return_value={"status": "ok", "items": []}),
                patch("app.routers.hust_academic.ensure_hust_seeded"),
            ):
                up_resp = ClientCtx.post(
                    "/api/ai/chat/upload",
                    files={"file": ("notes.txt", b"Ke hoach on thi Giai tich 1", "text/plain")},
                    data={"caption": "Lưu ghi chú giúp tôi"},
                )
            self.assertEqual(up_resp.status_code, 200)
            up_data = up_resp.json()
            self.assertTrue(up_data["mutated"])
            self.assertIn("Đã đọc file", up_data["reply"])


if __name__ == "__main__":
    unittest.main()
