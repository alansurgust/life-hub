from __future__ import annotations

import datetime
import re
import sqlite3
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

_TX_COLS_LOCK = threading.Lock()
_TURSO_TX_COLS: Optional[Tuple[bool, bool, bool]] = None


def _tx_select_cols(conn: Any) -> Tuple[bool, bool, bool]:
    """Probe optional columns (note, created_at, balance) safely; cache Turso probe to skip repeat HTTP round-trips."""
    global _TURSO_TX_COLS
    is_sqlite = isinstance(conn, sqlite3.Connection) or isinstance(
        getattr(conn, "_inner", None), sqlite3.Connection
    ) or isinstance(getattr(conn, "_conn", None), sqlite3.Connection)
    if not is_sqlite:
        with _TX_COLS_LOCK:
            if _TURSO_TX_COLS is not None:
                return _TURSO_TX_COLS
    try:
        cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(transactions)").fetchall()}
        res = ("note" in cols), ("created_at" in cols), ("balance" in cols)
    except Exception:
        res = (True, True, True)
    if not is_sqlite:
        with _TX_COLS_LOCK:
            _TURSO_TX_COLS = res
    return res


def _norm_time_str(raw: str) -> str:
    s = str(raw or "").strip()
    if len(s) >= 16 and s[10] in (" ", "T"):
        return s[11:16]
    m = re.match(r"^(\d{1,2}):(\d{2})$", s)
    if m:
        return f"{int(m.group(1)):02d}:{int(m.group(2)):02d}"
    return ""


def query_transactions_tool(
    conn: Any,
    date_from: str,
    date_to: str = "",
    start_time: str = "",
    end_time: str = "",
    category: str = "",
    tx_type: str = "",
    search: str = "",
    limit: int = 50,
) -> Dict[str, Any]:
    """Deterministically query transactions over any date/time range with exact backend math."""
    d_from = (date_from or "").strip()[:10]
    d_to = (date_to or d_from).strip()[:10]
    if d_to < d_from:
        d_from, d_to = d_to, d_from

    has_note, has_created, has_bal = _tx_select_cols(conn)
    note_expr = "COALESCE(note, '') AS note" if has_note else "'' AS note"
    ca_expr = "COALESCE(created_at, '') AS created_at" if has_created else "'' AS created_at"
    bal_expr = "COALESCE(balance, 0) AS balance" if has_bal else "0 AS balance"

    sql = (
        f"SELECT id, date, type, amount, category, description, {note_expr}, {ca_expr}, {bal_expr} "
        "FROM transactions WHERE date >= ? AND date <= ?"
    )
    params: List[Any] = [d_from, d_to]

    cat_clean = str(category or "").strip()
    if cat_clean:
        sql += " AND LOWER(category) = LOWER(?)"
        params.append(cat_clean)

    type_clean = str(tx_type or "").strip().lower()
    if type_clean in ("expense", "income", "transfer"):
        sql += " AND LOWER(type) = ?"
        params.append(type_clean)

    q_clean = str(search or "").strip().lower()
    sql += " ORDER BY date ASC, id ASC"
    rows = [dict(r) for r in conn.execute(sql, tuple(params)).fetchall()]

    st_t = _norm_time_str(start_time)
    en_t = _norm_time_str(end_time)

    filtered: List[Dict[str, Any]] = []
    for r in rows:
        t_hhmm = _norm_time_str(r.get("created_at") or "")
        r["time"] = t_hhmm
        r.pop("created_at", None)
        if (st_t or en_t) and not t_hhmm:
            continue
        if st_t and t_hhmm < st_t:
            continue
        if en_t and t_hhmm > en_t:
            continue
        if q_clean:
            hay = f"{r.get('description', '')} {r.get('note', '')} {r.get('category', '')}".lower()
            if q_clean not in hay:
                continue
        filtered.append(r)

    raw_expense = 0.0
    refund_total = 0.0
    income_non_refund = 0.0
    by_category: Dict[str, int] = {}

    for r in filtered:
        amt = float(r.get("amount") or 0)
        rtype = str(r.get("type") or "expense").lower()
        rcat = str(r.get("category") or "Other")
        if rtype == "expense":
            raw_expense += amt
            by_category[rcat] = by_category.get(rcat, 0) + int(round(amt))
        elif rtype == "income":
            if rcat == "Refund / Excluded":
                refund_total += amt
            else:
                income_non_refund += amt

    net_expense = max(0.0, raw_expense - refund_total)
    safe_limit = max(1, min(int(limit or 50), 100))
    return {
        "date_from": d_from,
        "date_to": d_to,
        "start_time": st_t,
        "end_time": en_t,
        "count": len(filtered),
        "raw_expense": int(round(raw_expense)),
        "refund_total": int(round(refund_total)),
        "net_expense": int(round(net_expense)),
        "income_total": int(round(income_non_refund)),
        "net_balance_delta": int(round(income_non_refund + refund_total - raw_expense)),
        "by_category": dict(sorted(by_category.items(), key=lambda kv: kv[1], reverse=True)),
        "items": filtered[-safe_limit:],
    }


def query_calendar_tool(
    conn: Any,
    date_from: str,
    date_to: str = "",
    search: str = "",
) -> Dict[str, Any]:
    """Query Turso calendar_events and hust_exams over an arbitrary date window."""
    d_from = (date_from or "").strip()[:10]
    d_to = (date_to or d_from).strip()[:10]
    q_clean = str(search or "").strip().lower()

    events = [
        dict(r)
        for r in conn.execute(
            "SELECT id, date, start_time, end_time, title, location, description "
            "FROM calendar_events WHERE date >= ? AND date <= ? ORDER BY date ASC, start_time ASC LIMIT 80",
            (d_from, d_to),
        ).fetchall()
    ]
    exams: List[Dict[str, Any]] = []
    try:
        exams = [
            dict(r)
            for r in conn.execute(
                "SELECT id, course_code, course_name, exam_type, date, start_time, end_time, location, topics "
                "FROM hust_exams WHERE (date = '' OR (date >= ? AND date <= ?)) ORDER BY date ASC LIMIT 40",
                (d_from, d_to),
            ).fetchall()
        ]
    except Exception:
        exams = []

    if q_clean:
        events = [e for e in events if q_clean in f"{e.get('title','')} {e.get('location','')} {e.get('description','')}".lower()]
        exams = [x for x in exams if q_clean in f"{x.get('course_name','')} {x.get('course_code','')} {x.get('topics','')}".lower()]

    return {"date_from": d_from, "date_to": d_to, "events": events, "exams": exams}


def query_notes_memories_tool(conn: Any, query: str = "", category: str = "") -> Dict[str, Any]:
    """Search notes and HUST courses across the full DB."""
    q_clean = str(query or "").strip().lower()
    cat_clean = str(category or "").strip()
    sql = "SELECT id, title, content, category, is_pinned, updated_at FROM notes WHERE 1=1"
    params: List[Any] = []
    if cat_clean:
        sql += " AND LOWER(category) = LOWER(?)"
        params.append(cat_clean)
    sql += " ORDER BY is_pinned DESC, id DESC LIMIT 40"
    notes = [dict(r) for r in conn.execute(sql, tuple(params)).fetchall()]
    if q_clean:
        notes = [n for n in notes if q_clean in f"{n.get('title','')} {n.get('content','')} {n.get('category','')}".lower()]
    return {"count": len(notes), "notes": notes[:20]}


def query_debts_tool(conn: Any, status: str = "open", person: str = "") -> Dict[str, Any]:
    """Query debts (open, settled, or all) with exact summary."""
    st_clean = str(status or "open").strip().lower()
    sql = "SELECT id, person, amount, direction, note, due_date, status, settled_at FROM debts WHERE 1=1"
    params: List[Any] = []
    if st_clean in ("open", "settled"):
        sql += " AND status = ?"
        params.append(st_clean)
    p_clean = str(person or "").strip()
    if p_clean:
        sql += " AND LOWER(person) LIKE LOWER(?)"
        params.append(f"%{p_clean}%")
    sql += " ORDER BY id DESC LIMIT 40"
    rows = [dict(r) for r in conn.execute(sql, tuple(params)).fetchall()]
    owed_to_me = sum(float(r["amount"] or 0) for r in rows if r["status"] == "open" and r["direction"] == "owed_to_me")
    i_owe = sum(float(r["amount"] or 0) for r in rows if r["status"] == "open" and r["direction"] == "i_owe")
    return {
        "count": len(rows),
        "owed_to_me_open": int(round(owed_to_me)),
        "i_owe_open": int(round(i_owe)),
        "items": rows,
    }


def query_health_tool(conn: Any, date_from: str, date_to: str = "") -> Dict[str, Any]:
    """Query health metrics and workouts over any date window."""
    d_from = (date_from or "").strip()[:10]
    d_to = (date_to or d_from).strip()[:10]
    metrics = [
        dict(r)
        for r in conn.execute(
            "SELECT date, steps, sleep_minutes, bed_time, wake_time, resting_hr, active_calories, distance_km, workout_minutes, water_ml, source "
            "FROM health_metrics WHERE date >= ? AND date <= ? ORDER BY date ASC LIMIT 60",
            (d_from, d_to),
        ).fetchall()
    ]
    workouts: List[Dict[str, Any]] = []
    try:
        w_rows = conn.execute(
            "SELECT date, start_time, sport_type, name, duration_sec, distance_m, calories, avg_hr, max_hr "
            "FROM health_workouts WHERE date >= ? AND date <= ? ORDER BY date DESC, start_time DESC LIMIT 30",
            (d_from, d_to),
        ).fetchall()
        for r in w_rows:
            d = dict(r)
            dur_s = float(d.get("duration_sec") or 0)
            dist_m = float(d.get("distance_m") or 0)
            workouts.append({
                "date": d.get("date"),
                "start_time": d.get("start_time") or "",
                "activity_type": d.get("sport_type") or "Workout",
                "name": d.get("name") or "",
                "duration_min": int(round(dur_s / 60.0)) if dur_s > 0 else 0,
                "distance_km": round(dist_m / 1000.0, 2) if dist_m > 0 else 0.0,
                "calories": int(round(float(d.get("calories") or 0))),
                "avg_hr": int(round(float(d.get("avg_hr") or 0))),
                "max_hr": int(round(float(d.get("max_hr") or 0))),
            })
    except Exception:
        workouts = []
    return {"date_from": d_from, "date_to": d_to, "metrics": metrics, "workouts": workouts}


def detect_balance_drift_and_refund_pairs(conn: Any, today_iso: str = "") -> Dict[str, Any]:
    """Check SePay recorded balance vs ledger sum and find potential unmatched card/Grab refund pairs."""
    has_note, has_created, has_bal = _tx_select_cols(conn)
    drift_info: Dict[str, Any] = {"has_drift": False, "ledger_net": 0, "latest_bank_balance": None, "diff": 0}
    try:
        row_sum = conn.execute(
            "SELECT COALESCE(SUM(CASE WHEN type='income' THEN amount WHEN type='expense' THEN -amount ELSE 0 END), 0) AS net FROM transactions"
        ).fetchone()
        ledger_net = int(round(float(row_sum["net"] or 0))) if row_sum else 0
        drift_info["ledger_net"] = ledger_net
        if has_bal:
            order_expr = "date DESC, created_at DESC, id DESC" if has_created else "date DESC, id DESC"
            bal_row = conn.execute(
                f"SELECT id, date, amount, balance, description FROM transactions "
                f"WHERE balance IS NOT NULL AND balance > 0 AND COALESCE(ref_no, '') != 'OPENING_BALANCE_20261204' "
                f"ORDER BY {order_expr} LIMIT 1"
            ).fetchone()
            if bal_row:
                bank_bal = int(round(float(bal_row["balance"] or 0)))
                drift_info["latest_bank_balance"] = bank_bal
                drift_info["diff"] = bank_bal - ledger_net
                drift_info["has_drift"] = abs(bank_bal - ledger_net) >= 100
                drift_info["latest_balance_tx"] = dict(bal_row)
    except Exception:
        pass

    # Look for exact matching expense+income refund candidates in the last 14 days
    # where the income is still categorized as Other / Salary & Income (not yet Refund / Excluded)
    unpaired_refunds: List[Dict[str, Any]] = []
    try:
        if today_iso:
            try:
                base_dt = datetime.date.fromisoformat(today_iso[:10])
            except Exception:
                base_dt = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).date()
        else:
            base_dt = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).date()
        cutoff_14d = (base_dt - datetime.timedelta(days=14)).isoformat()

        incomes = [
            dict(r)
            for r in conn.execute(
                "SELECT id, date, amount, category, description FROM transactions "
                "WHERE type = 'income' AND category != 'Refund / Excluded' AND date >= ? "
                "ORDER BY date DESC, id DESC LIMIT 30",
                (cutoff_14d,),
            ).fetchall()
        ]
        expenses = [
            dict(r)
            for r in conn.execute(
                "SELECT id, date, amount, category, description FROM transactions "
                "WHERE type = 'expense' AND date >= ? ORDER BY date DESC, id DESC LIMIT 60",
                (cutoff_14d,),
            ).fetchall()
        ]
        already_refunded = [
            dict(r)
            for r in conn.execute(
                "SELECT id, date, amount FROM transactions "
                "WHERE type = 'income' AND category = 'Refund / Excluded' AND date >= ? "
                "ORDER BY date DESC, id DESC LIMIT 60",
                (cutoff_14d,),
            ).fetchall()
        ]
        used_expense_ids = set()
        for rf in already_refunded:
            rf_amt = float(rf.get("amount") or 0)
            for exp in expenses:
                if exp["id"] not in used_expense_ids and abs(float(exp.get("amount") or 0) - rf_amt) < 1 and str(exp.get("date") or "") <= str(rf.get("date") or ""):
                    used_expense_ids.add(exp["id"])
                    break

        for inc in incomes:
            inc_amt = float(inc.get("amount") or 0)
            if inc_amt <= 0 or inc_amt > 500000:
                continue
            desc_l = str(inc.get("description") or "").lower()
            is_refund_hint = any(k in desc_l for k in ("356418", "ac-vnd", "hoan", "refund", "cake", "grab"))
            if not is_refund_hint:
                continue
            for exp in expenses:
                if exp["id"] in used_expense_ids:
                    continue
                if abs(float(exp.get("amount") or 0) - inc_amt) < 1 and str(exp.get("date") or "") <= str(inc.get("date") or ""):
                    used_expense_ids.add(exp["id"])
                    unpaired_refunds.append({
                        "income_id": inc["id"],
                        "expense_id": exp["id"],
                        "amount": int(round(inc_amt)),
                        "income_desc": inc["description"],
                        "expense_desc": exp["description"],
                        "date": inc["date"],
                    })
                    break
    except Exception:
        pass

    return {"balance_audit": drift_info, "unpaired_refunds": unpaired_refunds[:5]}


def _extract_time_window_from_vn_text(text: str) -> Optional[Tuple[str, str, str]]:
    """Parse Vietnamese time-range spending phrasing like 'từ 3 giờ chiều đến giờ', 'sáng nay', 'chiều nay', 'tối nay'."""
    low = (text or "").strip().lower()
    m_from = re.search(
        r"từ\s+(\d{1,2})(?:\s*(?:h|giờ|:)\s*(\d{1,2})?)?\s*(sáng|trưa|chiều|tối|đêm)?\s*(?:đến\s+(?:giờ|nay|hiện tại|lúc\s*(\d{1,2})(?:h|giờ|:)?(\d{1,2})?\s*(sáng|trưa|chiều|tối)?))",
        low,
    )
    if m_from:
        hh = int(m_from.group(1))
        mm = int(m_from.group(2) or 0)
        mer = (m_from.group(3) or "").strip()
        if mer in ("chiều", "tối", "đêm") and hh < 12:
            hh += 12
        elif mer == "trưa" and hh < 11:
            hh += 12
        start_hhmm = f"{max(0, min(23, hh)):02d}:{max(0, min(59, mm)):02d}"
        end_hhmm = ""
        if m_from.group(4):
            eh = int(m_from.group(4))
            em = int(m_from.group(5) or 0)
            emer = (m_from.group(6) or mer or "").strip()
            if emer in ("chiều", "tối", "đêm") and eh < 12:
                eh += 12
            end_hhmm = f"{max(0, min(23, eh)):02d}:{max(0, min(59, em)):02d}"
        return (start_hhmm, end_hhmm, f"từ {start_hhmm}" + (f" đến {end_hhmm}" if end_hhmm else " đến giờ"))

    if any(p in low for p in ("chiều nay", "chieu nay")):
        return ("12:00", "18:00", "chiều nay (12:00–18:00)")
    if any(p in low for p in ("sáng nay", "sang nay")):
        return ("00:00", "11:59", "sáng nay (00:00–11:59)")
    if any(p in low for p in ("tối nay", "toi nay")):
        return ("18:00", "23:59", "tối nay (18:00–23:59)")
    return None


def try_deterministic_finance_answer(
    conn: Any,
    user_text: str,
    today_iso: str,
    history_text: str = "",
) -> Optional[str]:
    """Compute exact deterministic spending breakdowns for time-window and follow-up breakdown queries."""
    low = (user_text or "").strip().lower()
    if any(k in low for k in ("thêm", "sửa", "xóa", "xoá", "cho vay", "tách", "đổi")):
        return None

    win = _extract_time_window_from_vn_text(low)
    is_spend_q = any(k in low for k in ("tiêu", "chi", "hết bao nhiêu", "bao nhiêu tiền", "khoản nào", "những gì"))

    # Follow-up question right after a time-range spending answer ("những gì mà nhiều thế", "gồm những khoản nào")
    is_followup_detail = any(
        p in low for p in ("những gì", "nhung gi", "gồm gì", "gom gi", "những khoản nào", "chi tiết", "sao nhiều", "nhiều thế")
    )
    if not win and is_followup_detail and history_text:
        last_user_lines = [ln[5:].strip() for ln in history_text.splitlines() if ln.startswith("User:")]
        for prev_u in reversed(last_user_lines[-3:]):
            win = _extract_time_window_from_vn_text(prev_u)
            if win:
                is_spend_q = True
                break

    if not (win and is_spend_q):
        return None

    st_hhmm, en_hhmm, label = win
    qres = query_transactions_tool(conn, today_iso, today_iso, start_time=st_hhmm, end_time=en_hhmm)
    exp_items = [it for it in qres["items"] if str(it.get("type") or "").lower() == "expense"]
    ref_items = [it for it in qres["items"] if str(it.get("type") or "").lower() == "income" and it.get("category") == "Refund / Excluded"]

    if not exp_items and not ref_items:
        return f"Từ {label} hôm nay ({today_iso}), bạn chưa có giao dịch chi tiêu nào được ghi nhận."

    lines = [f"Chi tiêu hôm nay {label} ({today_iso}):"]
    for it in exp_items:
        t_lbl = it.get("time") or "--:--"
        amt = int(round(float(it.get("amount") or 0)))
        note_s = f" [{it['note']}]" if it.get("note") else ""
        lines.append(f"• {t_lbl} | {it.get('category', 'Other')}: {amt:,} VND — {it.get('description', '')}{note_s}")
    for rf in ref_items:
        t_lbl = rf.get("time") or "--:--"
        amt = int(round(float(rf.get("amount") or 0)))
        lines.append(f"• {t_lbl} | Hoàn/Trừ lại: -{amt:,} VND — {rf.get('description', '')}")

    net_exp = int(qres["net_expense"])
    raw_exp = int(qres["raw_expense"])
    if ref_items:
        lines.append(f"\nTổng chi ròng: {net_exp:,} VND (gốc {raw_exp:,} VND, đã trừ hoàn {int(qres['refund_total']):,} VND).")
    else:
        lines.append(f"\nTổng chi: {net_exp:,} VND ({len(exp_items)} giao dịch).")
    return "\n".join(lines)


def execute_ai_tool_calls(conn: Any, tool_calls: List[Dict[str, Any]], today_iso: str) -> List[Dict[str, Any]]:
    """Run LLM-requested read-only DB query tools cleanly inside the 2-step loop."""
    outputs: List[Dict[str, Any]] = []
    handlers: Dict[str, Callable[[Dict[str, Any]], Any]] = {
        "query_transactions": lambda a: query_transactions_tool(
            conn,
            date_from=str(a.get("date_from") or today_iso),
            date_to=str(a.get("date_to") or a.get("date_from") or today_iso),
            start_time=str(a.get("start_time") or ""),
            end_time=str(a.get("end_time") or ""),
            category=str(a.get("category") or ""),
            tx_type=str(a.get("tx_type") or ""),
            search=str(a.get("search") or ""),
            limit=int(a.get("limit") or 50),
        ),
        "query_calendar": lambda a: query_calendar_tool(
            conn,
            date_from=str(a.get("date_from") or today_iso),
            date_to=str(a.get("date_to") or a.get("date_from") or today_iso),
            search=str(a.get("search") or ""),
        ),
        "query_notes_memories": lambda a: query_notes_memories_tool(
            conn,
            query=str(a.get("query") or ""),
            category=str(a.get("category") or ""),
        ),
        "query_debts": lambda a: query_debts_tool(
            conn,
            status=str(a.get("status") or "open"),
            person=str(a.get("person") or ""),
        ),
        "query_health": lambda a: query_health_tool(
            conn,
            date_from=str(a.get("date_from") or today_iso),
            date_to=str(a.get("date_to") or today_iso),
        ),
    }

    for call in (tool_calls or [])[:4]:
        if not isinstance(call, dict):
            continue
        name = str(call.get("name") or "").strip()
        args = call.get("args") if isinstance(call.get("args"), dict) else {}
        fn = handlers.get(name)
        if not fn:
            outputs.append({"tool": name, "error": f"Unknown tool: {name}"})
            continue
        try:
            outputs.append({"tool": name, "result": fn(args)})
        except Exception as ex:
            outputs.append({"tool": name, "error": str(ex)})
    return outputs
