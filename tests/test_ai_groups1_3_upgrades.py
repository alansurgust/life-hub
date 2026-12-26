from __future__ import annotations

import asyncio
import gc
import json
import os
import re
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT_DIR)
os.chdir(_ROOT_DIR)
os.environ["TURSO_DATABASE_URL"] = ""
os.environ["TURSO_AUTH_TOKEN"] = ""

from fastapi.testclient import TestClient

import app.config as config_mod
import app.database as db_mod
import app.main as main_mod
import app.ai.ai_tools as ai_tools_mod
import app.ai.categorizer as categorizer_mod
import app.ai.llm_client as llm_mod
import app.ai.speaking_assessor as sa_mod
import app.ai.telegram_actions as tg_actions_mod
import app.ai.telegram_bot as tg_bot_mod
import app.ai.telegram_briefings as tg_briefings_mod
import app.routers.finance_extras as finance_extras_mod


def _make_isolated_db(tmp_dir: str) -> str:
    db_path = os.path.join(tmp_dir, "test_ai_groups1_3.db")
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


class TestAIGroups1To3Upgrades(unittest.TestCase):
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
        main_mod.cache_invalidate()
        config_mod.invalidate_setting_cache()

    def tearDown(self):
        main_mod.cache_invalidate()
        config_mod.invalidate_setting_cache()
        gc.collect()
        self._tmp.cleanup()

    def test_group1_4step_tool_loop_dedup_and_action_self_correction(self):
        conn = self._conn_fn()
        try:
            conn.execute(
                "INSERT INTO subscriptions (name, amount, billing_cycle, start_date, end_date, status) "
                "VALUES ('Spotify Duo', 79000, 'monthly', '2026-12-01', '2026-12-25', 'active')"
            )
            conn.execute(
                "INSERT INTO category_budgets (category, monthly_limit) VALUES ('Food & Beverage', 2000000)"
            )
            conn.commit()
        finally:
            conn.close()

        call_prompts = []
        seq = [
            # Step 1: request tool A
            {"reply": "", "tool_calls": [{"name": "query_subscriptions", "args": {"status": "active"}}]},
            # Step 2: duplicate tool A + new tool B -> only tool B should run
            {
                "reply": "",
                "tool_calls": [
                    {"name": "query_subscriptions", "args": {"status": "active"}},
                    {"name": "query_budgets_vs_actual", "args": {}},
                ],
            },
            # Step 3: new tool C
            {"reply": "", "tool_calls": [{"name": "query_english_progress", "args": {"days": 7}}]},
            # Step 4: final answer with an invalid action (missing todo title -> fails Pydantic)
            {
                "reply": "Đã kiểm tra xong",
                "actions": [{"type": "add_todo", "title": ""}],
            },
            # Self-correction retry response
            {
                "actions": [{"type": "add_todo", "title": "Gia han Spotify"}],
            },
        ]

        async def fake_llm(sys_p, user_p, **kwargs):
            call_prompts.append(user_p)
            return seq.pop(0)

        with (
            patch.object(tg_bot_mod, "get_db_connection", side_effect=self._conn_fn),
            patch.object(tg_bot_mod, "get_setting", return_value="fake-openrouter-key"),
            patch.object(llm_mod, "call_openrouter_json_async", side_effect=fake_llm),
            patch.object(ai_tools_mod, "execute_ai_tool_calls", wraps=ai_tools_mod.execute_ai_tool_calls) as tool_spy,
        ):
            reply, mutated, _, created_todos = asyncio.run(
                tg_bot_mod._handle_ai_message("web_ui", "Kiểm tra gói Spotify và ngân sách giúp tôi")
            )

        self.assertTrue(mutated)
        self.assertEqual(len(created_todos), 1)
        self.assertEqual(created_todos[0]["title"], "Gia han Spotify")
        self.assertIn("Đã kiểm tra xong", reply)
        # 3 tool steps (deduped duplicate query_subscriptions on step 2)
        self.assertEqual(tool_spy.call_count, 3)
        step2_calls = [tc["name"] for tc in tool_spy.call_args_list[1][0][1]]
        self.assertEqual(step2_calls, ["query_budgets_vs_actual"])
        # Invalid actions list should have failed validation cleanly
        _, errs = tg_actions_mod.validate_bot_actions([{"type": "add_todo", "title": ""}])
        self.assertTrue(errs)

    def test_group1_accent_folded_search_new_tools_and_deterministic_router(self):
        today = tg_bot_mod._get_vn_today().isoformat()
        month = today[:7]
        conn = self._conn_fn()
        try:
            conn.execute(
                "INSERT INTO notes (title, content, category) VALUES ('Ghi chú đặc biệt', 'Uống trà đào cam sả ở quán quen', 'Ý tưởng')"
            )
            conn.execute(
                "INSERT INTO journal_entries (date, title, mood, gratitude, improvement, content) "
                "VALUES (?, 'Ngày ôn thi Giải tích', 'good', 'Sức khỏe tốt', 'Ngủ sớm', 'Học chương 4 tích phân')",
                (today,),
            )
            conn.execute(
                "INSERT OR REPLACE INTO category_budgets (category, monthly_limit) VALUES ('Food & Beverage', 1500000)"
            )
            conn.execute(
                "INSERT INTO transactions (date, month, week, type, amount, category, description) "
                "VALUES (?, ?, '2026-W51', 'expense', 350000, 'Food & Beverage', 'Com tam')",
                (today, month),
            )
            conn.execute(
                "INSERT INTO debts (person, amount, direction, status, due_date) VALUES ('Minh', 250000, 'owed_to_me', 'open', '2026-12-30')"
            )
            conn.execute(
                "INSERT INTO health_metrics (date, steps, sleep_minutes, bed_time, wake_time, resting_hr) "
                "VALUES (?, 8200, 450, '23:15', '06:45', 61)",
                (today,),
            )
            conn.execute(
                "INSERT INTO hust_courses (code, name, credits, module_group, status, semester, qt_score, exam_score, letter_grade, grade_point) "
                "VALUES ('IT3011', 'Cấu trúc dữ liệu', 3, 'CSCLN', 'completed', '20251', 9.0, 9.0, 'A', 4.0)"
            )
            conn.execute(
                "INSERT INTO english_sessions (id, date, topic, pronunciation, vocabulary, grammar, fluency, duration, feedback) "
                "VALUES ('eng-1', ?, 'Daily Standup', 8.0, 8.0, 7.5, 8.0, '5m', 'Good')",
                (today,),
            )
            conn.commit()

            # Accent-folded FTS5 / LIKE search across notes & journal
            notes_res = ai_tools_mod.query_notes_memories_tool(conn, query="tra dao cam sa")
            self.assertTrue(any("Ghi chú đặc biệt" in n["title"] for n in notes_res["notes"]))
            j_res = ai_tools_mod.query_journal(conn, search="tich phan")
            self.assertEqual(len(j_res["entries"]), 1)

            # New read-only tools
            b_res = ai_tools_mod.query_budgets_vs_actual(conn, month=month)
            self.assertTrue(any(x["category"] == "Food & Beverage" and x["spent"] >= 350000 for x in b_res["items"]))
            s_res = ai_tools_mod.query_subscriptions(conn)
            self.assertIn("items", s_res)
            h_res = ai_tools_mod.query_hust_courses(conn)
            self.assertIn("courses", h_res)
            c_res = ai_tools_mod.query_commute_history(conn)
            self.assertIn("sessions", c_res)
            e_res = ai_tools_mod.query_english_progress(conn, days=14)
            self.assertGreaterEqual(e_res["session_count"], 1)

            # Expanded deterministic router
            ans_budget = ai_tools_mod.try_deterministic_finance_answer(conn, "Ngân sách tháng này còn bao nhiêu?", today)
            self.assertIsNotNone(ans_budget)
            self.assertIn("Food & Beverage", ans_budget)

            ans_debt = ai_tools_mod.try_deterministic_finance_answer(conn, "Ai đang nợ tôi?", today)
            self.assertIsNotNone(ans_debt)
            self.assertIn("Minh", ans_debt)

            ans_sleep = ai_tools_mod.try_deterministic_finance_answer(conn, "Tối qua tôi ngủ mấy tiếng?", today)
            self.assertIsNotNone(ans_sleep)
            self.assertIn("7h30p", ans_sleep)

            ans_cpa = ai_tools_mod.try_deterministic_finance_answer(conn, "CPA hiện tại của tôi bao nhiêu?", today)
            self.assertIsNotNone(ans_cpa)
            self.assertIn("4.00", ans_cpa)
        finally:
            conn.close()

    def test_group1_stream_sse_and_unified_session_history(self):
        client = TestClient(main_mod.app)

        async def fake_stream_gen(chat_id, text):
            yield {"type": "status", "text": "Đang xử lý..."}
            yield {"type": "delta", "text": "Xin chào "}
            yield {"type": "delta", "text": "bạn!"}
            yield {"type": "done", "reply": "Xin chào bạn!", "mutated": False, "can_undo": False}

        conn = self._conn_fn()
        try:
            conn.execute(
                "INSERT INTO telegram_chat_history (chat_id, user_text, bot_reply) VALUES ('123456', 'TG hi', 'TG reply')"
            )
            conn.execute(
                "INSERT INTO telegram_chat_history (chat_id, user_text, bot_reply) VALUES ('web_ui', 'Web hi', 'Web reply')"
            )
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('ai_unified_session', '1') ON CONFLICT(key) DO UPDATE SET value='1'"
            )
            conn.commit()
        finally:
            conn.close()

        with (
            patch.object(main_mod, "get_db_connection", side_effect=self._conn_fn),
            patch.object(tg_bot_mod, "get_db_connection", side_effect=self._conn_fn),
            patch.object(config_mod, "get_db_connection", side_effect=self._conn_fn),
            patch.dict(os.environ, {"TELEGRAM_ALLOWED_CHAT_ID": "123456"}, clear=False),
            patch.object(tg_bot_mod, "handle_ai_message_stream", side_effect=fake_stream_gen),
        ):
            r_hist = client.get("/api/ai/chat/history?limit=10")
            self.assertEqual(r_hist.status_code, 200, r_hist.text)
            msgs = r_hist.json().get("messages") or []
            user_texts = [m["user_text"] for m in msgs]
            self.assertIn("TG hi", user_texts)
            self.assertIn("Web hi", user_texts)

            r_stream = client.post("/api/ai/chat/stream", json={"message": "Chào"})
            self.assertEqual(r_stream.status_code, 200)
            self.assertIn("text/event-stream", r_stream.headers.get("content-type", ""))
            events = []
            for line in r_stream.text.splitlines():
                if line.startswith("data:"):
                    events.append(json.loads(line[5:].strip()))
            types = [e.get("type") for e in events]
            self.assertIn("delta", types)
            self.assertIn("done", types)
            self.assertEqual(events[-1]["reply"], "Xin chào bạn!")

    def test_group2_facts_distill_category_rules_aliases_persona_and_periodic_review(self):
        client = TestClient(main_mod.app)

        # 1. Fact distillation + overwrite on same key
        conn = self._conn_fn()
        try:
            tg_bot_mod._upsert_user_profile_fact(conn, "drink_pref", "diet", "Thích trà sữa", 0.9, "llm_distill")
            tg_bot_mod._upsert_user_profile_fact(conn, "drink_pref", "diet", "Chỉ uống trà đen không đường", 0.95, "llm_distill")
            conn.commit()
            row = conn.execute("SELECT fact_value FROM user_profile_facts WHERE fact_key = 'drink_pref'").fetchone()
            self.assertEqual(row["fact_value"], "Chỉ uống trà đen không đường")
        finally:
            conn.close()

        # 2. Learned category rule + categorizer priority
        with patch.object(categorizer_mod, "get_db_connection", side_effect=self._conn_fn):
            pat = categorizer_mod.learn_category_rule("HIGHLANDS COFFEE TRAN DAI NGHIA", "Food & Beverage")
            self.assertTrue(pat)
            learned_rules = categorizer_mod.load_category_rules()
            cat, conf = categorizer_mod.categorize_single_transaction(
                {"description": "HIGHLANDS COFFEE TRAN DAI NGHIA", "raw_description": "", "type": "expense"},
                {},
                category_rules=learned_rules,
            )
            self.assertEqual(cat, "Food & Beverage")
            self.assertGreaterEqual(conf, 0.95)

        # 3. save_alias + debt alias resolution
        with patch.object(tg_bot_mod, "get_db_connection", side_effect=self._conn_fn):
            mutated, _ = tg_actions_mod._execute_bot_actions([
                {"type": "save_alias", "alias": "TDAT", "canonical_name": "Nguyễn Tuấn Đạt", "entity_type": "person"},
                {"type": "add_debt", "person": "TDAT", "amount": 150000, "direction": "owed_to_me"},
            ])
            self.assertTrue(mutated)

        conn = self._conn_fn()
        try:
            drow = conn.execute("SELECT person, amount FROM debts ORDER BY id DESC LIMIT 1").fetchone()
            self.assertEqual(drow["person"], "Nguyễn Tuấn Đạt")
            self.assertEqual(drow["amount"], 150000)
        finally:
            conn.close()

        # 4. REST Persona, Memories & Aliases CRUD
        with (
            patch.object(main_mod, "get_db_connection", side_effect=self._conn_fn),
            patch.object(config_mod, "get_db_connection", side_effect=self._conn_fn),
        ):
            r_put_p = client.put("/api/ai/persona", json={"persona_mode": "concise", "unified_session": True})
            self.assertEqual(r_put_p.status_code, 200, r_put_p.text)
            r_get_p = client.get("/api/ai/persona")
            self.assertEqual(r_get_p.json()["persona_mode"], "concise")
            self.assertTrue(r_get_p.json()["unified_session"])

            r_mem_post = client.post("/api/ai/memories", json={"fact_key": "goal_save", "fact_value": "Tiết kiệm 3 triệu/tháng", "category": "goal"})
            self.assertEqual(r_mem_post.status_code, 200, r_mem_post.text)
            fid = r_mem_post.json()["fact"]["id"]

            r_mem_put = client.put(f"/api/ai/memories/{fid}", json={"fact_value": "Tiết kiệm 5 triệu/tháng"})
            self.assertEqual(r_mem_put.status_code, 200)
            self.assertEqual(r_mem_put.json()["fact"]["fact_value"], "Tiết kiệm 5 triệu/tháng")

            r_alias_post = client.post("/api/ai/aliases", json={"alias": "BM", "canonical_name": "Bách Khoa", "entity_type": "place"})
            self.assertEqual(r_alias_post.status_code, 200, r_alias_post.text)
            aid = r_alias_post.json()["alias"]["id"]

            r_mem_list = client.get("/api/ai/memories")
            self.assertEqual(r_mem_list.status_code, 200)
            self.assertTrue(any(f["id"] == fid for f in r_mem_list.json()["facts"]))
            self.assertTrue(any(a["id"] == aid for a in r_mem_list.json()["aliases"]))

            self.assertEqual(client.delete(f"/api/ai/memories/{fid}").status_code, 200)
            self.assertEqual(client.delete(f"/api/ai/aliases/{aid}").status_code, 200)

        # 5. Periodic AI Review persisted into ai_reviews
        with (
            patch.object(tg_briefings_mod, "get_db_connection", side_effect=self._conn_fn),
            patch.object(config_mod, "get_setting", return_value=""),
        ):
            rev_res = asyncio.run(tg_briefings_mod.build_and_send_periodic_ai_review("weekly", force=True))
            self.assertEqual(rev_res.get("period_type"), "weekly")
            self.assertTrue(rev_res.get("summary_text"))

        conn = self._conn_fn()
        try:
            rev_row = conn.execute("SELECT period_type, summary_text FROM ai_reviews ORDER BY id DESC LIMIT 1").fetchone()
            self.assertIsNotNone(rev_row)
            self.assertEqual(rev_row["period_type"], "weekly")
            self.assertTrue(rev_row["summary_text"])
        finally:
            conn.close()

    def test_group3_delayed_refunds_dismiss_adjustbal_sepay_insights_split_group_and_runway_compare(self):
        client = TestClient(main_mod.app)
        today = tg_bot_mod._get_vn_today()
        today_iso = today.isoformat()
        month_iso = today.strftime("%Y-%m")
        prev_month = finance_extras_mod._shift_month_iso(month_iso, -1)
        exp_date = (today - datetime.timedelta(days=20)).isoformat() if "datetime" in globals() else __import__("datetime").date.fromisoformat(today_iso) - __import__("datetime").timedelta(days=20)
        exp_iso = exp_date.isoformat() if hasattr(exp_date, "isoformat") else str(exp_date)

        conn = self._conn_fn()
        try:
            conn.execute("DELETE FROM transactions")
            # Delayed refund pair (20 days apart, 2000 VND fee difference <= 3%/15k)
            conn.execute(
                "INSERT INTO transactions (id, date, month, week, type, amount, category, description, balance) "
                "VALUES (101, ?, ?, '2026-W48', 'expense', 100000, 'Transport', 'GRAB CAR TRIP', 900000)",
                (exp_iso, exp_iso[:7]),
            )
            conn.execute(
                "INSERT INTO transactions (id, date, month, week, type, amount, category, description, balance) "
                "VALUES (102, ?, ?, '2026-W51', 'income', 98000, 'Other', 'HOAN TIEN GRAB', 1050000)",
                (today_iso, month_iso),
            )
            # Budget + active sub for post-SePay insights
            conn.execute("INSERT OR REPLACE INTO category_budgets (category, monthly_limit) VALUES ('Shopping', 1000000)")
            conn.execute(
                "INSERT INTO transactions (id, date, month, week, type, amount, category, description) "
                "VALUES (103, ?, ?, '2026-W51', 'expense', 1250000, 'Shopping', 'Uniqlo')",
                (today_iso, month_iso),
            )
            conn.execute(
                "INSERT INTO transactions (id, date, month, week, type, amount, category, description) "
                "VALUES (104, ?, ?, '2026-W47', 'expense', 250000, 'Shopping', 'Previous Store')",
                (f"{prev_month}-10", prev_month),
            )
            conn.execute(
                "INSERT INTO subscriptions (name, amount, billing_cycle, start_date, end_date, status) "
                "VALUES ('Netflix Premium', 260000, 'monthly', '2026-12-01', ?, 'active')",
                (today_iso,),
            )
            conn.commit()

            audit_before = ai_tools_mod.detect_balance_drift_and_refund_pairs(conn, today_iso)
            self.assertTrue(audit_before["unpaired_refunds"])
            self.assertEqual(audit_before["unpaired_refunds"][0]["income_id"], 102)
            self.assertEqual(audit_before["unpaired_refunds"][0]["expense_id"], 101)

            insights = ai_tools_mod.check_post_sepay_insights(
                conn,
                {"id": 999, "type": "expense", "amount": 260000, "category": "Shopping", "date": today_iso, "description": "NETFLIX.COM"},
            )
            self.assertIsNotNone(insights["burn_alert"])
            self.assertIsNotNone(insights["sub_candidate"])
            self.assertEqual(insights["sub_candidate"]["subscription_name"], "Netflix Premium")
        finally:
            conn.close()

        # dismissrefund & adjustbal via /api/ai/action + runway/compare endpoints
        with (
            patch.object(main_mod, "get_db_connection", side_effect=self._conn_fn),
            patch.object(finance_extras_mod, "get_db_connection", side_effect=self._conn_fn),
        ):
            r_dis = client.post("/api/ai/action", json={"kind": "dismissrefund", "income_id": 102, "expense_id": 101})
            self.assertEqual(r_dis.status_code, 200, r_dis.text)

            conn = self._conn_fn()
            try:
                audit_after = ai_tools_mod.detect_balance_drift_and_refund_pairs(conn, today_iso)
                self.assertEqual(audit_after["unpaired_refunds"], [])
            finally:
                conn.close()

            r_adj = client.post("/api/ai/action", json={"kind": "adjustbal", "diff": 100000})
            self.assertEqual(r_adj.status_code, 200, r_adj.text)
            self.assertTrue(r_adj.json().get("mutated"))

            r_runway = client.get("/api/finance/runway")
            self.assertEqual(r_runway.status_code, 200, r_runway.text)
            self.assertIn("estimated_days_remaining", r_runway.json())
            self.assertIn("warning_level", r_runway.json())

            r_cmp = client.get(f"/api/finance/compare?month={month_iso}&months_back=3")
            self.assertEqual(r_cmp.status_code, 200, r_cmp.text)
            self.assertIn("by_category", r_cmp.json())
            self.assertIn("top_merchants", r_cmp.json())

        # split_group_expense + grouped Undo
        undo_ops = []
        with patch.object(tg_bot_mod, "get_db_connection", side_effect=self._conn_fn):
            mutated, _ = tg_actions_mod._execute_bot_actions(
                [
                    {
                        "type": "split_group_expense",
                        "total_amount": 600000,
                        "description": "An lau nhom",
                        "category": "Food & Beverage",
                        "participants": ["Hung", "Minh"],
                        "include_self": True,
                    }
                ],
                undo_ops_out=undo_ops,
            )
            self.assertTrue(mutated)
            self.assertTrue(undo_ops)

        conn = self._conn_fn()
        try:
            self.assertIsNotNone(conn.execute("SELECT id FROM transactions WHERE description LIKE '%An lau nhom%'").fetchone())
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM debts WHERE note LIKE '%An lau nhom%'").fetchone()[0], 2)
        finally:
            conn.close()

        with patch.object(tg_bot_mod, "get_db_connection", side_effect=self._conn_fn):
            undo_reply = tg_actions_mod.execute_undo_ops(undo_ops)
            self.assertTrue(undo_reply)

        conn = self._conn_fn()
        try:
            self.assertIsNone(conn.execute("SELECT id FROM transactions WHERE description LIKE '%An lau nhom%'").fetchone())
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM debts WHERE note LIKE '%An lau nhom%'").fetchone()[0], 0)
        finally:
            conn.close()

    def test_frontend_v21040_ai_drawer_contracts(self):
        root = Path(_ROOT_DIR)
        html = (root / "static" / "index.html").read_text(encoding="utf-8")
        drawer_js = (root / "static" / "js" / "ai_chat_drawer.js").read_text(encoding="utf-8")
        sw_js = (root / "static" / "sw.js").read_text(encoding="utf-8")

        self.assertIn('id="aiChatMemoryBtn"', html)
        self.assertIn('id="aiMemoryPanel"', html)
        self.assertIn('id="aiChatStopBtn"', html)
        ver = (root / "VERSION").read_text(encoding="utf-8").strip()
        self.assertRegex(html, rf'\?v={re.escape(ver)}')
        self.assertIn(f"lifehub-v{ver}", sw_js)

        for endpoint in ("/api/ai/chat/stream", "/api/ai/persona", "/api/ai/memories", "/api/ai/aliases"):
            self.assertIn(endpoint, drawer_js)
        self.assertIn("stopAiChatStream", drawer_js)
        self.assertIn("toggleAiMemoryPanel", drawer_js)


if __name__ == "__main__":
    unittest.main()
