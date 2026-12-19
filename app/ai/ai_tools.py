from __future__ import annotations

import calendar
import datetime
import math
import re
import sqlite3
import threading
import unicodedata
from typing import Any, Callable, Dict, List, Optional, Tuple


def _strip_vn_accents(s: str) -> str:
    txt = (s or "").replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in unicodedata.normalize("NFD", txt) if unicodedata.category(c) != "Mn").lower()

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


def query_notes_memories_tool(
    conn: Any,
    query: str = "",
    category: str = "",
    include_journal: bool = False,
    include_chat: bool = False,
) -> Dict[str, Any]:
    """Search notes (FTS5-first with accent-folded fallback) and optionally journal/chat history."""
    q_raw = str(query or "").strip()
    q_fold = _strip_vn_accents(q_raw)
    cat_clean = str(category or "").strip()

    notes: List[Dict[str, Any]] = []
    fts_ok = False
    if q_raw and not cat_clean:
        try:
            fts_q = " OR ".join(f'"{tok}"' for tok in re.findall(r"[^\W_]{2,}", q_raw)[:5])
            if fts_q:
                notes = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT n.id, n.title, n.content, n.category, n.is_pinned, n.updated_at "
                        "FROM notes_fts f JOIN notes n ON n.id = f.rowid "
                        "WHERE notes_fts MATCH ? ORDER BY n.is_pinned DESC, n.id DESC LIMIT 20",
                        (fts_q,),
                    ).fetchall()
                ]
                fts_ok = len(notes) > 0
        except Exception:
            fts_ok = False

    if not fts_ok:
        sql = "SELECT id, title, content, category, is_pinned, updated_at FROM notes WHERE 1=1"
        params: List[Any] = []
        if cat_clean:
            sql += " AND LOWER(category) = LOWER(?)"
            params.append(cat_clean)
        sql += " ORDER BY is_pinned DESC, id DESC LIMIT 120"
        all_notes = [dict(r) for r in conn.execute(sql, tuple(params)).fetchall()]
        if q_fold:
            notes = [
                n for n in all_notes
                if q_fold in _strip_vn_accents(f"{n.get('title','')} {n.get('content','')} {n.get('category','')}")
            ]
        else:
            notes = all_notes

    out: Dict[str, Any] = {"count": len(notes), "notes": notes[:20]}

    if include_journal or (q_fold and len(notes) < 3):
        try:
            j_rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT date, title, content, mood FROM journal_entries ORDER BY date DESC LIMIT 60"
                ).fetchall()
            ]
            if q_fold:
                j_rows = [
                    j for j in j_rows
                    if q_fold in _strip_vn_accents(f"{j.get('title','')} {j.get('content','')}")
                ]
            if j_rows:
                out["journal_matches"] = j_rows[:10]
        except Exception:
            pass

    if include_chat or (q_fold and len(notes) == 0):
        try:
            c_rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT id, chat_id, user_text, bot_reply FROM telegram_chat_history ORDER BY id DESC LIMIT 80"
                ).fetchall()
            ]
            if q_fold:
                c_rows = [
                    c for c in c_rows
                    if q_fold in _strip_vn_accents(f"{c.get('user_text','')} {c.get('bot_reply','')}")
                ]
            if c_rows:
                out["chat_matches"] = c_rows[:8]
        except Exception:
            pass

    return out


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
    """Check SePay recorded balance vs ledger sum, suspicious days, and delayed refund pairs (up to 30d)."""
    has_note, has_created, has_bal = _tx_select_cols(conn)
    drift_info: Dict[str, Any] = {
        "has_drift": False,
        "ledger_net": 0,
        "latest_bank_balance": None,
        "diff": 0,
        "suspicious_days": [],
    }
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
                if drift_info["has_drift"]:
                    # Pinpoint recent days where consecutive bank balance delta diverges from same-day ledger net
                    bal_order = "date ASC, created_at ASC, id ASC" if has_created else "date ASC, id ASC"
                    recent_bal_rows = conn.execute(
                        f"SELECT id, date, type, amount, balance FROM transactions "
                        f"WHERE balance IS NOT NULL AND balance > 0 AND COALESCE(ref_no, '') != 'OPENING_BALANCE_20261204' "
                        f"ORDER BY {bal_order} LIMIT 120"
                    ).fetchall()
                    suspicious: List[Dict[str, Any]] = []
                    prev_bal: Optional[float] = None
                    for br in recent_bal_rows:
                        cur_bal = float(br["balance"] or 0)
                        amt = float(br["amount"] or 0)
                        rtype = str(br["type"] or "expense").lower()
                        signed = amt if rtype == "income" else (-amt if rtype == "expense" else 0.0)
                        if prev_bal is not None:
                            expected = prev_bal + signed
                            gap = round(cur_bal - expected)
                            if abs(gap) >= 1000:
                                suspicious.append({"date": str(br["date"]), "tx_id": br["id"], "gap": gap})
                        prev_bal = cur_bal
                    drift_info["suspicious_days"] = suspicious[-5:]
    except Exception:
        pass

    # Look for exact/near-matching expense+income refund candidates in the last 30 days (<= 15k or 3% fee tolerance)
    unpaired_refunds: List[Dict[str, Any]] = []
    try:
        if today_iso:
            try:
                base_dt = datetime.date.fromisoformat(today_iso[:10])
            except Exception:
                base_dt = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).date()
        else:
            base_dt = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).date()
        cutoff_30d = (base_dt - datetime.timedelta(days=30)).isoformat()

        dismissed_pairs = set()
        try:
            for dr in conn.execute("SELECT income_id, expense_id FROM dismissed_refund_pairs").fetchall():
                dismissed_pairs.add((int(dr["income_id"]), int(dr["expense_id"])))
        except Exception:
            dismissed_pairs = set()

        incomes = [
            dict(r)
            for r in conn.execute(
                "SELECT id, date, amount, category, description FROM transactions "
                "WHERE type = 'income' AND category != 'Refund / Excluded' AND date >= ? "
                "ORDER BY date DESC, id DESC LIMIT 40",
                (cutoff_30d,),
            ).fetchall()
        ]
        expenses = [
            dict(r)
            for r in conn.execute(
                "SELECT id, date, amount, category, description FROM transactions "
                "WHERE type = 'expense' AND date >= ? ORDER BY date DESC, id DESC LIMIT 100",
                (cutoff_30d,),
            ).fetchall()
        ]
        already_refunded = [
            dict(r)
            for r in conn.execute(
                "SELECT id, date, amount FROM transactions "
                "WHERE type = 'income' AND category = 'Refund / Excluded' AND date >= ? "
                "ORDER BY date DESC, id DESC LIMIT 80",
                (cutoff_30d,),
            ).fetchall()
        ]
        used_expense_ids = set()
        for rf in already_refunded:
            rf_amt = float(rf.get("amount") or 0)
            for exp in expenses:
                exp_amt = float(exp.get("amount") or 0)
                tol = max(1.0, min(15000.0, exp_amt * 0.03))
                if exp["id"] not in used_expense_ids and abs(exp_amt - rf_amt) <= tol and str(exp.get("date") or "") <= str(rf.get("date") or ""):
                    used_expense_ids.add(exp["id"])
                    break

        for inc in incomes:
            inc_amt = float(inc.get("amount") or 0)
            if inc_amt <= 0 or inc_amt > 1000000:
                continue
            desc_l = _strip_vn_accents(str(inc.get("description") or ""))
            is_refund_hint = any(k in desc_l for k in ("356418", "ac-vnd", "hoan", "refund", "cake", "grab", "cashback", "be "))
            if not is_refund_hint:
                continue
            best_exp = None
            best_diff = 1e12
            for exp in expenses:
                if exp["id"] in used_expense_ids:
                    continue
                if (int(inc["id"]), int(exp["id"])) in dismissed_pairs:
                    continue
                if str(exp.get("date") or "") > str(inc.get("date") or ""):
                    continue
                exp_amt = float(exp.get("amount") or 0)
                diff = abs(exp_amt - inc_amt)
                tol = max(1.0, min(15000.0, exp_amt * 0.03))
                if diff <= tol and diff < best_diff:
                    best_diff = diff
                    best_exp = exp
            if best_exp is not None:
                used_expense_ids.add(best_exp["id"])
                unpaired_refunds.append({
                    "income_id": inc["id"],
                    "expense_id": best_exp["id"],
                    "amount": int(round(inc_amt)),
                    "expense_amount": int(round(float(best_exp.get("amount") or 0))),
                    "fee_diff": int(round(best_diff)),
                    "income_desc": inc["description"],
                    "expense_desc": best_exp["description"],
                    "date": inc["date"],
                })
    except Exception:
        pass

    return {"balance_audit": drift_info, "unpaired_refunds": unpaired_refunds[:5]}


def query_budgets_vs_actual(conn: Any, month: str = "") -> Dict[str, Any]:
    """Query monthly category budgets, spent amounts, remaining limits, and day-pace ratio."""
    vn_today = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).date()
    m_str = (month or "").strip()[:7] or vn_today.strftime("%Y-%m")
    try:
        yr, mo = [int(x) for x in m_str.split("-")]
        days_in_m = calendar.monthrange(yr, mo)[1]
        elapsed = vn_today.day if (yr == vn_today.year and mo == vn_today.month) else days_in_m
    except Exception:
        days_in_m = 30
        elapsed = 15
    pace_expected = max(1.0 / days_in_m, elapsed / float(days_in_m))

    limits: Dict[str, float] = {}
    try:
        for r in conn.execute("SELECT category, monthly_limit FROM category_budgets").fetchall():
            limits[str(r["category"])] = float(r["monthly_limit"] or 0)
    except Exception:
        pass

    spent: Dict[str, float] = {}
    for r in conn.execute(
        "SELECT category, COALESCE(SUM(amount), 0) AS s FROM transactions WHERE month = ? AND type = 'expense' GROUP BY category",
        (m_str,),
    ).fetchall():
        spent[str(r["category"])] = float(r["s"] or 0)

    items: List[Dict[str, Any]] = []
    for cat in sorted(set(limits.keys()) | set(spent.keys())):
        lim = limits.get(cat, 0.0)
        sp = spent.get(cat, 0.0)
        pct = round((sp / lim) * 100.0, 1) if lim > 0 else 0.0
        pace_ratio = round(((sp / lim) / pace_expected), 2) if lim > 0 else 0.0
        items.append({
            "category": cat,
            "monthly_limit": int(round(lim)),
            "spent": int(round(sp)),
            "remaining": int(round(lim - sp)) if lim > 0 else 0,
            "pct_used": pct,
            "pace_ratio": pace_ratio,
            "is_over_pace": bool(lim > 0 and pace_ratio >= 1.2),
        })
    items.sort(key=lambda x: x["pct_used"], reverse=True)
    return {"month": m_str, "day_elapsed": elapsed, "days_in_month": days_in_m, "items": items}


def query_subscriptions(conn: Any, status: str = "active") -> Dict[str, Any]:
    """Query tracked subscriptions with days until renewal and normalized monthly total."""
    st_clean = (status or "active").strip().lower()
    today_vn = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).date()
    sql = "SELECT id, name, amount, billing_cycle, category, start_date, end_date, status, notes FROM subscriptions"
    params: Tuple[Any, ...] = ()
    if st_clean in ("active", "paused", "cancelled"):
        sql += " WHERE LOWER(status) = ?"
        params = (st_clean,)
    sql += " ORDER BY end_date ASC, id ASC"
    rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    monthly_total = 0.0
    for item in rows:
        amt = float(item.get("amount") or 0)
        cyc = str(item.get("billing_cycle") or "monthly").lower()
        if str(item.get("status") or "").lower() == "active":
            if cyc == "yearly":
                monthly_total += amt / 12.0
            elif cyc == "quarterly":
                monthly_total += amt / 3.0
            elif cyc == "weekly":
                monthly_total += amt * 4.33
            else:
                monthly_total += amt
        ed = str(item.get("end_date") or "")[:10]
        try:
            item["days_until_renewal"] = (datetime.date.fromisoformat(ed) - today_vn).days
        except Exception:
            item["days_until_renewal"] = None
    return {"count": len(rows), "monthly_total": int(round(monthly_total)), "items": rows}


def query_hust_courses(conn: Any, semester: str = "", status: str = "", search: str = "") -> Dict[str, Any]:
    """Query HUST courses by semester, status, or accent-insensitive search."""
    sql = (
        "SELECT code, name, credits, status, semester, letter_grade, grade_point, class_code, schedule_info, notes "
        "FROM hust_courses WHERE 1=1"
    )
    params: List[Any] = []
    if (semester or "").strip():
        sql += " AND semester = ?"
        params.append(semester.strip())
    if (status or "").strip():
        sql += " AND LOWER(status) = LOWER(?)"
        params.append(status.strip())
    sql += " ORDER BY semester DESC, code ASC"
    rows = [dict(r) for r in conn.execute(sql, tuple(params)).fetchall()]
    q_fold = _strip_vn_accents(search or "")
    if q_fold:
        rows = [
            r for r in rows
            if q_fold in _strip_vn_accents(f"{r.get('code','')} {r.get('name','')} {r.get('notes','')}")
        ]
    return {"count": len(rows), "courses": rows[:50]}


def query_journal(conn: Any, date_from: str = "", date_to: str = "", search: str = "") -> Dict[str, Any]:
    """Query journal_entries and daily_activity_logs with accent-folded search."""
    today_iso = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).date().isoformat()
    d_to = (date_to or today_iso).strip()[:10]
    d_from = (date_from or (datetime.date.fromisoformat(d_to) - datetime.timedelta(days=14)).isoformat()).strip()[:10]
    entries: List[Dict[str, Any]] = []
    try:
        entries = [
            dict(r)
            for r in conn.execute(
                "SELECT date, title, content, mood, gratitude, improvement FROM journal_entries "
                "WHERE date >= ? AND date <= ? ORDER BY date DESC LIMIT 30",
                (d_from, d_to),
            ).fetchall()
        ]
    except Exception:
        entries = []
    logs: List[Dict[str, Any]] = []
    try:
        logs = [
            dict(r)
            for r in conn.execute(
                "SELECT date, time, content, source FROM daily_activity_logs "
                "WHERE date >= ? AND date <= ? ORDER BY date DESC, time DESC LIMIT 40",
                (d_from, d_to),
            ).fetchall()
        ]
    except Exception:
        logs = []
    q_fold = _strip_vn_accents(search or "")
    if q_fold:
        entries = [e for e in entries if q_fold in _strip_vn_accents(f"{e.get('title','')} {e.get('content','')}")]
        logs = [lg for lg in logs if q_fold in _strip_vn_accents(str(lg.get("content") or ""))]
    return {"date_from": d_from, "date_to": d_to, "entries": entries, "activity_logs": logs}


def query_commute_history(conn: Any, date_from: str = "", date_to: str = "", limit: int = 20) -> Dict[str, Any]:
    """Query completed/active bus commute sessions and summary stats."""
    safe_lim = max(1, min(int(limit or 20), 50))
    sql = (
        "SELECT id, date, direction, status, board_time, arrive_time, bus_duration_min, "
        "bus_distance_km, jam_minutes, traffic_level, walk_duration_min, total_duration_min, traffic_summary "
        "FROM commute_sessions WHERE 1=1"
    )
    params: List[Any] = []
    if (date_from or "").strip():
        sql += " AND date >= ?"
        params.append(date_from.strip()[:10])
    if (date_to or "").strip():
        sql += " AND date <= ?"
        params.append(date_to.strip()[:10])
    sql += f" ORDER BY date DESC, id DESC LIMIT {safe_lim}"
    try:
        rows = [dict(r) for r in conn.execute(sql, tuple(params)).fetchall()]
    except Exception:
        rows = []
    completed = [r for r in rows if r.get("status") == "completed" and float(r.get("total_duration_min") or 0) > 0]
    avg_total = round(sum(float(r["total_duration_min"]) for r in completed) / len(completed), 1) if completed else 0.0
    return {"count": len(rows), "avg_total_min": avg_total, "sessions": rows}


def query_english_progress(conn: Any, days: int = 14) -> Dict[str, Any]:
    """Query SpeakUp speaking sessions & spaced-repetition vocabulary progress."""
    safe_days = max(1, min(int(days or 14), 90))
    today_dt = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).date()
    since_iso = (today_dt - datetime.timedelta(days=safe_days - 1)).isoformat()
    sessions: List[Dict[str, Any]] = []
    try:
        sessions = [
            dict(r)
            for r in conn.execute(
                "SELECT id, date, topic, duration, pronunciation, vocabulary, grammar, fluency "
                "FROM english_sessions WHERE date >= ? ORDER BY date DESC LIMIT 30",
                (since_iso,),
            ).fetchall()
        ]
    except Exception:
        sessions = []
    vocab_stats = {"total": 0, "due_today": 0, "mastered": 0}
    try:
        v_rows = conn.execute("SELECT status, next_review_date FROM english_vocab").fetchall()
        today_s = today_dt.isoformat()
        vocab_stats["total"] = len(v_rows)
        vocab_stats["mastered"] = sum(1 for r in v_rows if str(r["status"] or "") == "mastered")
        vocab_stats["due_today"] = sum(
            1 for r in v_rows
            if str(r["status"] or "") != "mastered" and (not r["next_review_date"] or str(r["next_review_date"]) <= today_s)
        )
    except Exception:
        pass
    avg_scores: Dict[str, float] = {}
    if sessions:
        for k in ("pronunciation", "vocabulary", "grammar", "fluency"):
            avg_scores[k] = round(sum(float(s.get(k) or 0) for s in sessions) / len(sessions), 2)
    return {"days": safe_days, "session_count": len(sessions), "avg_scores": avg_scores, "vocab": vocab_stats, "sessions": sessions[:10]}


def compute_cashflow_runway(conn: Any) -> Dict[str, Any]:
    """Compute current balance, 30d net daily burn, upcoming subscriptions, and cashflow runway days."""
    vn_today = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).date()
    since_30d = (vn_today - datetime.timedelta(days=29)).isoformat()
    today_iso = vn_today.isoformat()
    days_in_m = calendar.monthrange(vn_today.year, vn_today.month)[1]
    days_left_m = max(0, days_in_m - vn_today.day)

    has_note, has_created, has_bal = _tx_select_cols(conn)
    cur_bal = 0.0
    if has_bal:
        order_expr = "date DESC, created_at DESC, id DESC" if has_created else "date DESC, id DESC"
        brow = conn.execute(
            f"SELECT balance FROM transactions WHERE balance IS NOT NULL AND balance > 0 "
            f"AND COALESCE(ref_no, '') != 'OPENING_BALANCE_20261204' ORDER BY {order_expr} LIMIT 1"
        ).fetchone()
        if brow:
            cur_bal = float(brow["balance"] or 0)
    if cur_bal <= 0:
        row_net = conn.execute(
            "SELECT COALESCE(SUM(CASE WHEN type='income' THEN amount WHEN type='expense' THEN -amount ELSE 0 END), 0) AS net FROM transactions"
        ).fetchone()
        cur_bal = max(0.0, float(row_net["net"] or 0) if row_net else 0.0)

    exp_30d = float(
        conn.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE date >= ? AND date <= ? AND type = 'expense'",
            (since_30d, today_iso),
        ).fetchone()[0]
        or 0
    )
    ref_30d = float(
        conn.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE date >= ? AND date <= ? AND type = 'income' AND category = 'Refund / Excluded'",
            (since_30d, today_iso),
        ).fetchone()[0]
        or 0
    )
    net_burn_30d = max(0.0, exp_30d - ref_30d)
    avg_daily_burn = net_burn_30d / 30.0

    subs_due = 0.0
    try:
        month_end_iso = f"{vn_today.strftime('%Y-%m')}-{days_in_m:02d}"
        s_row = conn.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM subscriptions WHERE LOWER(status) = 'active' AND end_date >= ? AND end_date <= ?",
            (today_iso, month_end_iso),
        ).fetchone()
        subs_due = float(s_row[0] or 0) if s_row else 0.0
    except Exception:
        subs_due = 0.0

    est_days = int(cur_bal / avg_daily_burn) if avg_daily_burn > 100 else 999
    proj_month_end = cur_bal - (avg_daily_burn * days_left_m) - subs_due
    warn_lvl = "critical" if est_days < 7 or proj_month_end < 0 else ("warning" if est_days < 15 else "ok")
    return {
        "current_balance": int(round(cur_bal)),
        "avg_daily_burn_30d": int(round(avg_daily_burn)),
        "upcoming_subscriptions_due": int(round(subs_due)),
        "days_left_in_month": days_left_m,
        "estimated_days_remaining": est_days,
        "projected_month_end_balance": int(round(proj_month_end)),
        "warning_level": warn_lvl,
    }


def query_cashflow_runway(conn: Any) -> Dict[str, Any]:
    return compute_cashflow_runway(conn)


def _prev_month_iso(month_iso: str, offset: int = 1) -> str:
    yr, mo = [int(x) for x in month_iso[:7].split("-")]
    tot = yr * 12 + (mo - 1) - offset
    return f"{tot // 12:04d}-{(tot % 12) + 1:02d}"


def query_finance_comparison(conn: Any, month: str = "", months_back: int = 3) -> Dict[str, Any]:
    """Compare target month vs previous month and trailing average by category & top merchants."""
    vn_today = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).date()
    cur_m = (month or "").strip()[:7] or vn_today.strftime("%Y-%m")
    prev_m = _prev_month_iso(cur_m, 1)
    n_back = max(1, min(int(months_back or 3), 6))
    hist_months = [_prev_month_iso(cur_m, i) for i in range(1, n_back + 1)]
    all_months = [cur_m] + hist_months
    ph = ",".join("?" for _ in all_months)

    rows = conn.execute(
        f"SELECT month, type, category, description, amount FROM transactions WHERE month IN ({ph})",
        tuple(all_months),
    ).fetchall()

    exp_by_m: Dict[str, float] = {m: 0.0 for m in all_months}
    ref_by_m: Dict[str, float] = {m: 0.0 for m in all_months}
    cat_by_m: Dict[str, Dict[str, float]] = {m: {} for m in all_months}
    merchants_cur: Dict[str, float] = {}

    for r in rows:
        m = str(r["month"] or "")
        if m not in exp_by_m:
            continue
        amt = float(r["amount"] or 0)
        rtype = str(r["type"] or "expense").lower()
        cat = str(r["category"] or "Other")
        if rtype == "expense":
            exp_by_m[m] += amt
            cat_by_m[m][cat] = cat_by_m[m].get(cat, 0.0) + amt
            if m == cur_m:
                desc_k = str(r["description"] or cat).strip()[:36]
                merchants_cur[desc_k] = merchants_cur.get(desc_k, 0.0) + amt
        elif rtype == "income" and cat == "Refund / Excluded":
            ref_by_m[m] += amt

    net_by_m = {m: max(0.0, exp_by_m[m] - ref_by_m[m]) for m in all_months}
    cur_net = net_by_m[cur_m]
    prev_net = net_by_m[prev_m]
    active_hist = [net_by_m[m] for m in hist_months if exp_by_m[m] > 0]
    avg_hist = (sum(active_hist) / len(active_hist)) if active_hist else 0.0

    all_cats = sorted(set(cat_by_m[cur_m].keys()) | set(cat_by_m[prev_m].keys()))
    by_category: List[Dict[str, Any]] = []
    for cat in all_cats:
        c_val = cat_by_m[cur_m].get(cat, 0.0)
        p_val = cat_by_m[prev_m].get(cat, 0.0)
        h_vals = [cat_by_m[m].get(cat, 0.0) for m in hist_months if exp_by_m[m] > 0]
        h_avg = (sum(h_vals) / len(h_vals)) if h_vals else 0.0
        delta_pct = round(((c_val - p_val) / p_val) * 100.0, 1) if p_val > 0 else (100.0 if c_val > 0 else 0.0)
        by_category.append({
            "category": cat,
            "current": int(round(c_val)),
            "previous": int(round(p_val)),
            "avg_trailing": int(round(h_avg)),
            "delta_vs_prev": int(round(c_val - p_val)),
            "delta_vs_prev_pct": delta_pct,
        })
    by_category.sort(key=lambda x: x["current"], reverse=True)
    top_merchants = [
        {"merchant": k, "total": int(round(v))}
        for k, v in sorted(merchants_cur.items(), key=lambda kv: kv[1], reverse=True)[:5]
    ]
    return {
        "month": cur_m,
        "prev_month": prev_m,
        "current_net_expense": int(round(cur_net)),
        "prev_net_expense": int(round(prev_net)),
        "avg_trailing_net_expense": int(round(avg_hist)),
        "delta_vs_prev": int(round(cur_net - prev_net)),
        "by_category": by_category,
        "top_merchants": top_merchants,
    }


def lookup_nearby_place_for_tx(conn: Any, tx_dt_str: str) -> str:
    """Return matching saved_place name if GPS point within +-60m of tx timestamp is near a saved place."""
    s = (tx_dt_str or "").strip()
    if len(s) < 16:
        return ""
    try:
        vn_tz = datetime.timezone(datetime.timedelta(hours=7))
        dt = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
        dt_vn = dt.astimezone(vn_tz) if dt.tzinfo else dt.replace(tzinfo=vn_tz)
        tst = int(dt_vn.timestamp())
        pt = conn.execute(
            "SELECT lat, lon, place_name FROM location_points WHERE tst >= ? AND tst <= ? ORDER BY ABS(tst - ?) ASC LIMIT 1",
            (tst - 3600, tst + 3600, tst),
        ).fetchone()
        if not pt:
            return ""
        if str(pt["place_name"] or "").strip():
            return str(pt["place_name"]).strip()
        p_lat, p_lon = float(pt["lat"]), float(pt["lon"])
        for sp in conn.execute("SELECT name, lat, lon, radius_m FROM saved_places").fetchall():
            dlat = math.radians(float(sp["lat"]) - p_lat)
            dlon = math.radians(float(sp["lon"]) - p_lon)
            a = math.sin(dlat / 2) ** 2 + math.cos(math.radians(p_lat)) * math.cos(math.radians(float(sp["lat"]))) * math.sin(dlon / 2) ** 2
            dist = 2 * 6371000.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
            if dist <= max(250.0, float(sp["radius_m"] or 150)):
                return str(sp["name"] or "").strip()
    except Exception:
        return ""
    return ""


def check_post_sepay_insights(conn: Any, tx_row: Dict[str, Any]) -> Dict[str, Any]:
    """Evaluate budget burn-rate pace alert (#20) and active subscription match (#21) for a new SePay tx."""
    out: Dict[str, Any] = {"burn_alert": None, "sub_candidate": None}
    if not isinstance(tx_row, dict):
        return out
    tx_type = str(tx_row.get("type") or tx_row.get("tx_type") or "expense").lower()
    if tx_type != "expense":
        return out

    amt = float(tx_row.get("amount") or 0)
    cat = str(tx_row.get("category") or "Other").strip()
    date_iso = str(tx_row.get("date") or "")[:10]
    month_iso = date_iso[:7] if len(date_iso) >= 7 else datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).strftime("%Y-%m")
    desc = str(tx_row.get("description") or tx_row.get("raw_description") or "").strip()

    # 1. Category burn-rate pace alert (>20% ahead of monthly day pace)
    try:
        b_res = query_budgets_vs_actual(conn, month_iso)
        for item in b_res.get("items") or []:
            if item["category"] == cat and item["monthly_limit"] > 0 and item["pace_ratio"] >= 1.2 and item["pct_used"] >= 50:
                out["burn_alert"] = {
                    "category": cat,
                    "month": month_iso,
                    "spent": item["spent"],
                    "monthly_limit": item["monthly_limit"],
                    "remaining": item["remaining"],
                    "pct_used": item["pct_used"],
                    "pace_ratio": item["pace_ratio"],
                    "message": (
                        f"🔥 Cảnh báo tốc độ chi '{cat}' ({month_iso}): "
                        f"đã tiêu {int(item['spent']):,}đ / {int(item['monthly_limit']):,}đ "
                        f"({item['pct_used']}%, nhanh gấp {item['pace_ratio']}x nhịp tháng). "
                        f"Còn lại {int(item['remaining']):,}đ."
                    ),
                }
                break
    except Exception:
        pass

    # 2. Active subscription match
    try:
        subs = conn.execute(
            "SELECT id, name, amount, billing_cycle, end_date FROM subscriptions WHERE LOWER(status) = 'active'"
        ).fetchall()
        desc_fold = _strip_vn_accents(desc)
        for s in subs:
            s_amt = float(s["amount"] or 0)
            s_name_fold = _strip_vn_accents(str(s["name"] or ""))
            amt_tol = max(5000.0, s_amt * 0.05)
            amt_ok = s_amt > 0 and abs(amt - s_amt) <= amt_tol
            toks = [t for t in re.findall(r"[a-z0-9]{3,}", s_name_fold) if t not in ("acc", "pro", "plan", "goi", "viettel", "domain")]
            kw_ok = any(t in desc_fold for t in toks) if toks else False
            if amt_ok and (kw_ok or (abs(amt - s_amt) < 100 and s_amt >= 30000)):
                out["sub_candidate"] = {
                    "subscription_id": int(s["id"]),
                    "subscription_name": str(s["name"]),
                    "old_amount": s_amt,
                    "tx_amount": amt,
                    "tx_id": tx_row.get("id"),
                    "tx_date": date_iso,
                    "tx_description": desc,
                }
                break
    except Exception:
        pass
    return out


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
    """Zero-token deterministic router for time-window spending, budgets, debts, health sleep/steps, HUST GPA/CPA & monthly comparison."""
    low = (user_text or "").strip().lower()
    fold = _strip_vn_accents(low)
    if any(k in low for k in ("thêm", "sửa", "xóa", "xoá", "cho vay", "tách", "đổi", "đặt mục tiêu", "lưu ", "nhắc ", "kế hoạch", "tổng kết", "đánh giá")):
        return None

    # 1. Time-window & follow-up spending breakdowns (original #1 deterministic path)
    win = _extract_time_window_from_vn_text(low)
    is_spend_q = any(k in low for k in ("tiêu", "chi", "hết bao nhiêu", "bao nhiêu tiền", "khoản nào", "những gì"))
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

    if win and is_spend_q:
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

    # 2. Month-vs-month comparison (#25)
    if any(p in fold for p in ("so sanh chi tieu thang", "thang nay vs thang truoc", "nhieu hon thang truoc", "thang truoc so voi thang nay")):
        try:
            cmp = query_finance_comparison(conn, today_iso[:7], months_back=3)
            lines = [
                f"📊 So sánh chi tiêu tháng {cmp['month']} vs {cmp['prev_month']}:",
                f"• Tháng {cmp['month']}: {cmp['current_net_expense']:,} VND",
                f"• Tháng {cmp['prev_month']}: {cmp['prev_net_expense']:,} VND (chênh {cmp['delta_vs_prev']:+,} VND)",
                f"• Trung bình 3 tháng trước: {cmp['avg_trailing_net_expense']:,} VND",
            ]
            top_c = [c for c in cmp["by_category"] if c["current"] > 0 or c["previous"] > 0][:5]
            if top_c:
                lines.append("\nTop danh mục:")
                for c_it in top_c:
                    lines.append(f"• {c_it['category']}: {c_it['current']:,}đ (trước: {c_it['previous']:,}đ, {c_it['delta_vs_prev_pct']:+.1f}%)")
            return "\n".join(lines)
        except Exception:
            pass

    # 3. Category budget remaining (#6)
    if any(p in fold for p in ("ngan sach", "budget")) and any(p in fold for p in ("con bao nhieu", "con lai", "tinh hinh", "thang nay", "bao nhieu", "da vuot", "vuot chua")):
        try:
            b_res = query_budgets_vs_actual(conn, today_iso[:7])
            tracked = [b for b in b_res["items"] if b["monthly_limit"] > 0]
            if tracked:
                lines = [f"📊 Ngân sách tháng {b_res['month']} (ngày {b_res['day_elapsed']}/{b_res['days_in_month']}):"]
                for b in tracked[:8]:
                    pace_flag = " ⚠️ vượt nhịp" if b["is_over_pace"] else ""
                    lines.append(f"• {b['category']}: đã chi {b['spent']:,} / {b['monthly_limit']:,}đ (còn {b['remaining']:,}đ, {b['pct_used']}%){pace_flag}")
                return "\n".join(lines)
        except Exception:
            pass

    # 4. Open debts summary (#6)
    if any(p in fold for p in ("ai dang no", "ai no toi", "ai no minh", "toi no ai", "minh no ai", "danh sach no", "khoan vay dang mo", "no nan")):
        try:
            d_res = query_debts_tool(conn, status="open")
            if not d_res["items"]:
                return "🤝 Hiện không có khoản vay/nợ nào đang mở."
            lines = [
                f"🤝 Khoản vay/nợ đang mở (Người khác nợ mình: {d_res['owed_to_me_open']:,}đ | Mình nợ: {d_res['i_owe_open']:,}đ):"
            ]
            for d in d_res["items"][:10]:
                verb = "nợ mình" if d["direction"] == "owed_to_me" else "mình nợ"
                due = f" • hạn {d['due_date']}" if d.get("due_date") else ""
                lines.append(f"• #{d['id']} {d['person']} ({verb}): {int(float(d['amount'] or 0)):,} VND{due}")
            return "\n".join(lines)
        except Exception:
            pass

    # 5. Last night's sleep / yesterday's steps (#6)
    if (any(p in fold for p in ("toi qua", "hom qua", "dem qua", "gan nhat")) and any(p in fold for p in ("ngu may tieng", "ngu bao lau", "ngu duoc bao nhieu", "bao nhieu buoc", "di may buoc", "giac ngu"))):
        try:
            row = conn.execute(
                "SELECT date, steps, sleep_minutes, bed_time, wake_time, resting_hr FROM health_metrics ORDER BY date DESC LIMIT 1"
            ).fetchone()
            if row:
                sm = int(row["sleep_minutes"] or 0)
                sh = f"{sm // 60}h{sm % 60:02d}p" if sm > 0 else "chưa rõ"
                bt = row["bed_time"] or "--:--"
                wt = row["wake_time"] or "--:--"
                st = int(row["steps"] or 0)
                rhr = int(row["resting_hr"] or 0)
                return (
                    f"❤️ Chỉ số sức khỏe gần nhất ({row['date']}):\n"
                    f"• Giấc ngủ: {sh} ({bt} → {wt})\n"
                    f"• Bước chân: {st:,} bước" + (f"\n• Nhịp tim nghỉ (RHR): {rhr} bpm" if rhr > 0 else "")
                )
        except Exception:
            pass

    # 6. HUST GPA/CPA summary (#6)
    if any(p in fold for p in ("cpa hien tai", "diem cpa", "tong tin chi tich luy", "cpa cua toi")):
        try:
            from app.routers.hust_academic import compute_hust_summary
            hs = compute_hust_summary(conn)
            m = hs.get("metrics") or {}
            return (
                f"🎓 Tổng quan học tập HUST:\n"
                f"• CPA hiện tại: {float(m.get('cpa') or 0):.2f} ({m.get('classification', '')})\n"
                f"• Tín chỉ tích lũy: {m.get('earned_credits', 0)}/{m.get('total_required_credits', 132)} TC | Đang học: {m.get('in_progress_credits', 0)} TC\n"
                f"• Cảnh báo học vụ: {m.get('warning_level', 'Mức 0')}"
            )
        except Exception:
            pass

    return None


def try_deterministic_assistant_answer(
    conn: Any,
    user_text: str,
    today_iso: str,
    history_text: str = "",
) -> Optional[str]:
    return try_deterministic_finance_answer(conn, user_text, today_iso, history_text)


def execute_ai_tool_calls(conn: Any, tool_calls: List[Dict[str, Any]], today_iso: str) -> List[Dict[str, Any]]:
    """Run LLM-requested read-only DB query tools cleanly inside the iterative tool loop."""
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
            include_journal=bool(a.get("include_journal")),
            include_chat=bool(a.get("include_chat")),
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
        "query_budgets_vs_actual": lambda a: query_budgets_vs_actual(
            conn,
            month=str(a.get("month") or today_iso[:7]),
        ),
        "query_subscriptions": lambda a: query_subscriptions(
            conn,
            status=str(a.get("status") or "active"),
        ),
        "query_hust_courses": lambda a: query_hust_courses(
            conn,
            semester=str(a.get("semester") or ""),
            status=str(a.get("status") or ""),
            search=str(a.get("search") or ""),
        ),
        "query_journal": lambda a: query_journal(
            conn,
            date_from=str(a.get("date_from") or ""),
            date_to=str(a.get("date_to") or today_iso),
            search=str(a.get("search") or ""),
        ),
        "query_commute_history": lambda a: query_commute_history(
            conn,
            date_from=str(a.get("date_from") or ""),
            date_to=str(a.get("date_to") or ""),
            limit=int(a.get("limit") or 20),
        ),
        "query_english_progress": lambda a: query_english_progress(
            conn,
            days=int(a.get("days") or 14),
        ),
        "query_cashflow_runway": lambda _a: query_cashflow_runway(conn),
        "query_finance_comparison": lambda a: query_finance_comparison(
            conn,
            month=str(a.get("month") or today_iso[:7]),
            months_back=int(a.get("months_back") or 3),
        ),
    }

    for call in (tool_calls or [])[:6]:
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
