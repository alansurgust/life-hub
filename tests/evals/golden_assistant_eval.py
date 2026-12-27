from __future__ import annotations

import datetime
import json
import os
import sqlite3
import sys
import tempfile

os.environ.setdefault("TURSO_DATABASE_URL", "")
os.environ.setdefault("TURSO_AUTH_TOKEN", "")
os.environ["TURSO_DATABASE_URL"] = ""
os.environ["TURSO_AUTH_TOKEN"] = ""
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Tuple

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT_DIR not in sys.path:
    sys.path.insert(0, _ROOT_DIR)

import app.database as db_mod
import app.ai.ai_tools as ai_tools_mod
import app.ai.llm_client as llm_mod
import app.ai.telegram_actions as tg_actions_mod


@dataclass
class EvalCase:
    id: str
    category: str
    prompt: str
    check: Callable[[sqlite3.Connection, str], Tuple[bool, str]]


def _build_seeded_eval_conn(tmp_dir: str) -> Tuple[sqlite3.Connection, str]:
    db_path = os.path.join(tmp_dir, "golden_eval.db")
    orig_db = db_mod.DB_PATH
    try:
        db_mod.DB_PATH = db_path
        db_mod.init_db()
    finally:
        db_mod.DB_PATH = orig_db

    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    vn_tz = datetime.timezone(datetime.timedelta(hours=7))
    today = datetime.datetime.now(vn_tz).date()
    today_iso = today.isoformat()
    month_iso = today.strftime("%Y-%m")
    iso_year, iso_week, _ = today.isocalendar()
    week_iso = f"{iso_year}-W{iso_week:02d}"
    yest_iso = (today - datetime.timedelta(days=1)).isoformat()
    due_soon_1 = (today + datetime.timedelta(days=3)).isoformat()
    due_soon_2 = (today + datetime.timedelta(days=2)).isoformat()

    conn.execute("DELETE FROM transactions")
    conn.execute(
        "INSERT INTO transactions (date, month, week, type, amount, category, description, created_at) "
        "VALUES (?, ?, ?, 'expense', 45000, 'Food & Beverage', 'Pho Bo', ?)",
        (today_iso, month_iso, week_iso, f"{today_iso} 08:30:00"),
    )
    conn.execute(
        "INSERT INTO transactions (date, month, week, type, amount, category, description, created_at) "
        "VALUES (?, ?, ?, 'expense', 55000, 'Food & Beverage', 'Tra sua', ?)",
        (today_iso, month_iso, week_iso, f"{today_iso} 16:00:00"),
    )
    conn.execute(
        "INSERT INTO transactions (date, month, week, type, amount, category, description, created_at) "
        "VALUES (?, ?, ?, 'income', 5000000, 'Salary & Income', 'Luong thang', ?)",
        (today_iso, month_iso, week_iso, f"{today_iso} 09:00:00"),
    )
    conn.execute("INSERT OR REPLACE INTO category_budgets (category, monthly_limit) VALUES ('Food & Beverage', 2000000)")
    conn.execute("INSERT INTO debts (person, amount, direction, status, due_date) VALUES ('Hung', 200000, 'owed_to_me', 'open', ?)", (due_soon_1,))
    conn.execute("INSERT INTO debts (person, amount, direction, status, due_date) VALUES ('Linh', 120000, 'i_owe', 'open', ?)", (due_soon_2,))
    conn.execute(
        "INSERT INTO health_metrics (date, steps, sleep_minutes, bed_time, wake_time, resting_hr, sleep_stages) "
        "VALUES (?, 8400, 440, '23:20', '06:40', 60, ?)",
        (today_iso, json.dumps({"deep_min": 95, "rem_min": 100, "light_min": 230, "awake_min": 15})),
    )
    conn.execute(
        "INSERT INTO health_metrics (date, steps, sleep_minutes, bed_time, wake_time, resting_hr) "
        "VALUES (?, 7100, 320, '01:00', '06:20', 65)",
        (yest_iso,),
    )
    conn.execute("INSERT INTO habits (name, streak, best_streak) VALUES ('Doc sach', 4, 7)")
    conn.execute(
        "INSERT INTO calendar_events (id, date, start_time, end_time, all_day, title, location) "
        "VALUES ('ev-eval-1', ?, '07:00', '09:00', 0, 'Giai tich 2', 'D3-101')",
        (today_iso,),
    )
    conn.execute(
        "INSERT INTO hust_courses (code, name, credits, module_group, status, semester, qt_score, exam_score, letter_grade, grade_point) "
        "VALUES ('MI1111', 'Giai tich 1', 4, 'CSCLN', 'completed', '20251', 8.5, 9.0, 'A', 4.0)"
    )
    conn.execute(
        "INSERT INTO hust_courses (code, name, credits, module_group, status, semester, qt_score) "
        "VALUES ('IT3020', 'Toan roi rac', 3, 'CSCLN', 'in_progress', '20261', 8.0)"
    )
    conn.commit()
    return conn, today_iso


def _det_contains(prompt: str, *needles: str) -> Callable[[sqlite3.Connection, str], Tuple[bool, str]]:
    def _fn(conn: sqlite3.Connection, today_iso: str) -> Tuple[bool, str]:
        ans = ai_tools_mod.try_deterministic_finance_answer(conn, prompt, today_iso, "") or ""
        ok = bool(ans) and all(n.lower() in ans.lower() for n in needles)
        return ok, f"got={ans[:100]!r}"
    return _fn


def _offline_fallback(prompt: str, expect_mutated: bool, *needles: str) -> Callable[[sqlite3.Connection, str], Tuple[bool, str]]:
    def _fn(conn: sqlite3.Connection, today_iso: str) -> Tuple[bool, str]:
        res = ai_tools_mod.try_local_rule_fallback(conn, prompt, today_iso)
        if not res:
            return False, "returned None"
        reply, mutated = res
        ok = (mutated == expect_mutated) and all(n.lower() in reply.lower() for n in needles)
        return ok, f"mutated={mutated}, reply={reply[:90]!r}"
    return _fn


def _model_route(prompt: str, expected_sub: str) -> Callable[[sqlite3.Connection, str], Tuple[bool, str]]:
    def _fn(_conn: sqlite3.Connection, _today_iso: str) -> Tuple[bool, str]:
        chosen = llm_mod.select_model_for_feature(prompt)
        return (expected_sub in chosen), f"chosen={chosen}"
    return _fn


def _validate_actions(actions: Any, expect_valid: bool) -> Callable[[sqlite3.Connection, str], Tuple[bool, str]]:
    def _fn(_conn: sqlite3.Connection, _today_iso: str) -> Tuple[bool, str]:
        valid, errs = tg_actions_mod.validate_bot_actions(actions)
        if expect_valid:
            return (len(valid) == len(actions) and not errs), f"valid={len(valid)}, errs={errs}"
        return bool(errs), f"errs={errs}"
    return _fn


def build_golden_cases() -> List[EvalCase]:
    return [
        # Deterministic finance & cross-domain Q&A (12 cases)
        EvalCase("E01", "det_finance", "Hôm nay tôi chi bao nhiêu?", _det_contains("Hôm nay tôi chi bao nhiêu?", "100,000")),
        EvalCase("E02", "det_finance", "Chiều nay tiêu gì?", _det_contains("Chiều nay tiêu gì?", "55,000")),
        EvalCase("E03", "det_finance", "Sáng nay tôi ăn gì hết bao nhiêu?", _det_contains("Sáng nay tôi ăn gì hết bao nhiêu?", "45,000")),
        EvalCase("E04", "det_finance", "Từ 3 giờ chiều đến giờ chi những gì?", _det_contains("Từ 3 giờ chiều đến giờ chi những gì?", "55,000")),
        EvalCase("E05", "det_finance", "Ngân sách tháng này còn bao nhiêu?", _det_contains("Ngân sách tháng này còn bao nhiêu?", "Food & Beverage", "1,900,000")),
        EvalCase("E06", "det_debt", "Ai đang nợ tôi?", _det_contains("Ai đang nợ tôi?", "Hung", "200,000")),
        EvalCase("E07", "det_debt", "Tôi nợ ai bao nhiêu?", _det_contains("Tôi nợ ai bao nhiêu?", "Linh", "120,000")),
        EvalCase("E08", "det_health", "Tối qua tôi ngủ mấy tiếng?", _det_contains("Tối qua tôi ngủ mấy tiếng?", "7h20p", "8,400")),
        EvalCase("E09", "det_health", "Hôm qua tôi đi bao nhiêu bước?", _det_contains("Hôm qua tôi đi bao nhiêu bước?", "8,400")),
        EvalCase("E10", "det_hust", "CPA hiện tại của tôi bao nhiêu?", _det_contains("CPA hiện tại của tôi bao nhiêu?", "4.00")),
        EvalCase("E11", "det_hust", "Muốn đạt CPA 3.6 thì cần điểm bao nhiêu?", _det_contains("Muốn đạt CPA 3.6 thì cần điểm bao nhiêu?", "CPA")),
        EvalCase("E12", "det_hust", "Tôi được 8 điểm giữa kỳ thì cần thi cuối kỳ bao nhiêu để đạt A?", _det_contains("Tôi được 8 điểm giữa kỳ thì cần thi cuối kỳ bao nhiêu để đạt A?", "8.0")),

        # Offline / budget-exceeded deterministic rule fallback (8 cases)
        EvalCase("E13", "offline_rule", "chi tiêu hôm nay", _offline_fallback("chi tiêu hôm nay", False, "100,000")),
        EvalCase("E14", "offline_rule", "lịch hôm nay", _offline_fallback("lịch hôm nay", False, "Giai tich 2")),
        EvalCase("E15", "offline_rule", "checkin Doc sach", _offline_fallback("checkin Doc sach", True, "Doc sach")),
        EvalCase("E16", "offline_rule", "thêm việc Nộp bài tập lớn", _offline_fallback("thêm việc Nộp bài tập lớn", True, "Nộp bài tập lớn")),
        EvalCase("E17", "offline_rule", "ăn bún chả 40k", _offline_fallback("ăn bún chả 40k", True, "40,000")),
        EvalCase("E18", "offline_rule", "mua cà phê 35k", _offline_fallback("mua cà phê 35k", True, "35,000")),
        EvalCase("E19", "offline_rule", "hôm nay tiêu gì", _offline_fallback("hôm nay tiêu gì", False, "chi")),
        EvalCase("E20", "offline_rule", "hôm nay có lịch gì", _offline_fallback("hôm nay có lịch gì", False, "07:00")),

        # Model routing precision (6 cases)
        EvalCase("E21", "routing", "Chào buổi sáng!", _model_route("Chào buổi sáng!", "lite")),
        EvalCase("E22", "routing", "So sánh chi tiêu tháng này với tháng trước theo từng danh mục", _model_route("So sánh chi tiêu tháng này với tháng trước theo từng danh mục", "gemini-2.5-flash")),
        EvalCase("E23", "routing", "Lập kế hoạch ôn thi cuối kỳ 2 tuần tới và thêm vào lịch", _model_route("Lập kế hoạch ôn thi cuối kỳ 2 tuần tới và thêm vào lịch", "gemini-2.5-flash")),
        EvalCase("E24", "routing", "Phân tích giấc ngủ với chi tiêu ăn uống 30 ngày qua", _model_route("Phân tích giấc ngủ với chi tiêu ăn uống 30 ngày qua", "gemini-2.5-flash")),
        EvalCase("E25", "routing", "Ghi nhớ từ nay tôi chỉ uống trà ít đường", _model_route("Ghi nhớ từ nay tôi chỉ uống trà ít đường", "lite")),
        EvalCase("E26", "routing", "Tìm quán phở gần đây rồi thêm việc đi ăn", _model_route("Tìm quán phở gần đây rồi thêm việc đi ăn", "gemini-2.5-flash")),

        # Pydantic action validation precision (8 cases)
        EvalCase("E27", "action_schema", "valid add_transaction", _validate_actions([{"type": "add_transaction", "amount": 35000, "category": "Food & Beverage", "description": "Cà phê"}], True)),
        EvalCase("E28", "action_schema", "valid add_todo", _validate_actions([{"type": "add_todo", "title": "Ôn tập CSDL"}], True)),
        EvalCase("E29", "action_schema", "valid split_group_expense", _validate_actions([{"type": "split_group_expense", "total_amount": 300000, "description": "Lẩu", "participants": ["Hùng", "Minh"]}], True)),
        EvalCase("E30", "action_schema", "valid save_alias", _validate_actions([{"type": "save_alias", "alias": "BM", "canonical_name": "Bách Khoa"}], True)),
        EvalCase("E31", "action_schema", "invalid empty todo title", _validate_actions([{"type": "add_todo", "title": ""}], False)),
        EvalCase("E32", "action_schema", "invalid negative tx amount", _validate_actions([{"type": "add_transaction", "amount": -500, "description": "Bad"}], False)),
        EvalCase("E33", "action_schema", "invalid unknown action type", _validate_actions([{"type": "drop_database"}], False)),
        EvalCase("E34", "action_schema", "invalid split_group zero total", _validate_actions([{"type": "split_group_expense", "total_amount": 0, "participants": ["Hùng"]}], False)),
    ]


def run_golden_eval() -> Dict[str, Any]:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
        conn, today_iso = _build_seeded_eval_conn(tmp_dir)
        # Keep an in-memory clean snapshot so each EvalCase runs in full isolation
        # even when offline fallback cases call conn.commit() internally.
        clean_mem = sqlite3.connect(":memory:", check_same_thread=False)
        conn.backup(clean_mem)
        conn.close()
        try:
            cases = build_golden_cases()
            results: List[Dict[str, Any]] = []
            passed = 0
            for case in cases:
                case_conn = sqlite3.connect(":memory:", check_same_thread=False)
                case_conn.row_factory = sqlite3.Row
                clean_mem.backup(case_conn)
                try:
                    ok, detail = case.check(case_conn, today_iso)
                finally:
                    case_conn.close()
                if ok:
                    passed += 1
                results.append({"id": case.id, "category": case.category, "ok": ok, "detail": detail})
            total = len(cases)
            score = round((passed / total) * 100.0, 2) if total else 0.0
            return {"total": total, "passed": passed, "failed": total - passed, "score_pct": score, "results": results}
        finally:
            clean_mem.close()


if __name__ == "__main__":
    summary = run_golden_eval()
    print(f"Golden Assistant Eval: {summary['passed']}/{summary['total']} passed ({summary['score_pct']}%)")
    for r in summary["results"]:
        if not r["ok"]:
            print(f"  FAIL {r['id']} [{r['category']}]: {r['detail']}")
    sys.exit(0 if summary["failed"] == 0 else 1)
