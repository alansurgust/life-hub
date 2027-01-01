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
            amt_num = float(r.get("amount") or 0)
            amt_int_s = str(int(round(amt_num)))
            hay = f"{r.get('description', '')} {r.get('note', '')} {r.get('category', '')} {amt_int_s} {int(round(amt_num)):,}".lower()
            matched = q_clean in hay
            if not matched:
                # Match VND shorthand inside search string (e.g. "300k", "300.000", "thầy giao dịch 300k")
                import re as _re_amt
                m_amt = _re_amt.search(r"(\d+(?:[.,]\d+)?)\s*(k|nghìn|nghin|tr|triệu|trieu|m)?\b", q_clean)
                if m_amt:
                    num_s = m_amt.group(1).replace(",", ".")
                    unit = (m_amt.group(2) or "").lower()
                    try:
                        val = float(num_s)
                        if unit in ("k", "nghìn", "nghin"):
                            val *= 1000
                        elif unit in ("tr", "triệu", "trieu", "m"):
                            val *= 1_000_000
                        elif "." in m_amt.group(1) or "," in m_amt.group(1):
                            digits_only = _re_amt.sub(r"[.,]", "", m_amt.group(1))
                            val = float(digits_only)
                        if val >= 1000 and abs(amt_num - val) < 1.0:
                            matched = True
                    except Exception:
                        pass
            if not matched:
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
            toks = re.findall(r"[^\W_]{2,}", q_raw)[:5]
            if toks:
                # Prefer strict AND match first so unaccented Vietnamese queries don't short-circuit on noisy OR hits
                fts_and = " AND ".join(f'"{tok}"' for tok in toks)
                notes = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT n.id, n.title, n.content, n.category, n.is_pinned, n.updated_at "
                        "FROM notes_fts f JOIN notes n ON n.id = f.rowid "
                        "WHERE notes_fts MATCH ? ORDER BY n.is_pinned DESC, n.id DESC LIMIT 20",
                        (fts_and,),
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
    vn_tz = datetime.timezone(datetime.timedelta(hours=7))
    today_iso = datetime.datetime.now(vn_tz).date().isoformat()
    d_to = (date_to or today_iso).strip()[:10]
    try:
        d_to_dt = datetime.date.fromisoformat(d_to)
    except Exception:
        d_to = today_iso
        d_to_dt = datetime.date.fromisoformat(today_iso)
    d_from = (date_from or (d_to_dt - datetime.timedelta(days=14)).isoformat()).strip()[:10]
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

    # 1b. Whole-today spending question ("Hôm nay tôi chi bao nhiêu?")
    if (
        not win
        and "hom nay" in fold
        and any(p in fold for p in ("chi bao nhieu", "tieu bao nhieu", "chi tieu hom nay", "hom nay tieu gi", "hom nay chi gi"))
        and not any(k in fold for k in ("thang", "tuan", "grab", "so sanh", "ngan sach"))
    ):
        qres = query_transactions_tool(conn, today_iso, today_iso)
        exp_items = [it for it in qres.get("items") or [] if str(it.get("type") or "").lower() == "expense"]
        if not exp_items:
            return f"Hôm nay ({today_iso}), bạn chưa có giao dịch chi tiêu nào được ghi nhận."
        lines = [f"Chi tiêu hôm nay ({today_iso}):"]
        for it in exp_items[:10]:
            amt = int(round(float(it.get("amount") or 0)))
            lines.append(f"• {it.get('category', 'Other')}: {amt:,} VND — {it.get('description', '')}")
        lines.append(f"\nTổng chi ròng hôm nay: {int(qres.get('net_expense', 0)):,} VND ({len(exp_items)} giao dịch).")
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
    # 6. HUST GPA/CPA summary (#6) & GPA/CPA What-If (#27)
    if any(p in fold for p in ("what if", "can gpa", "de dat cpa", "dat cpa", "muon dat cpa", "muon cpa", "giua ky", "cuoi ky", "midterm")):
        try:
            m_cpa = re.search(r"cpa\s*(?:>=|dat|len|muon)?\s*(\d(?:[.,]\d{1,2})?)", fold)
            m_gk = re.search(
                r"(?:giua ky|gk|midterm)\s*(?:duoc|la|=)?\s*(\d+(?:[.,]\d{1,2})?)"
                r"|(\d+(?:[.,]\d{1,2})?)\s*(?:diem\s*)?(?:giua ky|gk|midterm)",
                fold,
            )
            target_cpa = float(m_cpa.group(1).replace(",", ".")) if m_cpa else None
            gk_raw = (m_gk.group(1) or m_gk.group(2)) if m_gk else None
            midterm_score = float(gk_raw.replace(",", ".")) if gk_raw else None
            if target_cpa is not None or midterm_score is not None:
                from app.routers.hust_academic import compute_gpa_what_if
                wi = compute_gpa_what_if(conn, target_cpa=target_cpa, midterm_score=midterm_score)
                lines = [f"🎯 Phân tích GPA/CPA What-If (CPA hiện tại {float(wi.get('current_cpa') or 0):.2f}):"]
                if target_cpa is not None:
                    req = wi.get("needed_gpa_current_term")
                    req_all = wi.get("needed_gpa_remaining_all")
                    if req is not None:
                        feas = "khả thi" if wi.get("current_term_feasible", True) else "vượt quá 4.0 trong kỳ này"
                        lines.append(f"• Để đạt CPA {float(wi['target_cpa']):.2f}: cần GPA kỳ này ≈ {float(req):.2f} ({feas}).")
                    elif req_all is not None:
                        lines.append(f"• Để đạt CPA {float(wi['target_cpa']):.2f}: cần GPA TB các TC còn lại ≈ {float(req_all):.2f}.")
                c_ctx = wi.get("course_context") or {}
                scenarios = wi.get("course_scenarios") or []
                if c_ctx.get("midterm_score") is not None and scenarios:
                    top_sc = [s for s in scenarios if s.get("letter_grade") in ("A+", "A", "B+", "B") and s.get("required_final_exam") is not None]
                    parts_f = ", ".join(
                        f"{s['letter_grade']}: >= {float(s['required_final_exam']):.1f}"
                        for s in top_sc[:4]
                    )
                    lines.append(f"• Với điểm GK {c_ctx['midterm_score']}: điểm cuối kỳ cần đạt ({parts_f}).")
                return "\n".join(lines)
        except Exception:
            pass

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


def _hhmm_to_min(hhmm: str) -> Optional[int]:
    m = re.match(r"^(\d{1,2}):(\d{2})", (hhmm or "").strip())
    if not m:
        return None
    h, mn = int(m.group(1)), int(m.group(2))
    if 0 <= h <= 23 and 0 <= mn <= 59:
        return h * 60 + mn
    return None


def _min_to_hhmm(minutes: int) -> str:
    minutes = max(0, min(23 * 60 + 59, int(minutes)))
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def compute_free_slots_for_date(
    conn: Any,
    date_iso: str,
    min_minutes: int = 30,
    wake_hour: int = 7,
    sleep_hour: int = 23,
) -> List[Dict[str, Any]]:
    """Compute non-overlapping free time slots for a given YYYY-MM-DD date (#43)."""
    d_str = (date_iso or "").strip()[:10]
    if not d_str:
        return []
    wake_m = max(0, min(23, int(wake_hour))) * 60
    sleep_m = max(wake_m + 30, min(24, int(sleep_hour)) * 60)
    busy: List[Tuple[int, int]] = []
    try:
        for ev in conn.execute(
            "SELECT start_time, end_time, all_day FROM calendar_events WHERE date = ?",
            (d_str,),
        ).fetchall():
            if int(ev["all_day"] or 0) == 1:
                continue
            s_m = _hhmm_to_min(str(ev["start_time"] or ""))
            e_m = _hhmm_to_min(str(ev["end_time"] or ""))
            if s_m is not None:
                e_m = e_m if (e_m is not None and e_m > s_m) else s_m + 60
                busy.append((max(wake_m, s_m), min(sleep_m, e_m)))
    except Exception:
        pass
    try:
        for ex in conn.execute(
            "SELECT start_time, end_time FROM hust_exams WHERE date = ?",
            (d_str,),
        ).fetchall():
            s_m = _hhmm_to_min(str(ex["start_time"] or ""))
            e_m = _hhmm_to_min(str(ex["end_time"] or ""))
            if s_m is not None:
                e_m = e_m if (e_m is not None and e_m > s_m) else s_m + 90
                busy.append((max(wake_m, s_m), min(sleep_m, e_m)))
    except Exception:
        pass

    busy = sorted((s, e) for s, e in busy if e > s)
    merged: List[Tuple[int, int]] = []
    for s, e in busy:
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))

    slots: List[Dict[str, Any]] = []
    cursor = wake_m
    min_dur = max(15, int(min_minutes or 30))
    for s, e in merged:
        if s - cursor >= min_dur:
            slots.append({
                "date": d_str,
                "start_time": _min_to_hhmm(cursor),
                "end_time": _min_to_hhmm(s),
                "duration_minutes": s - cursor,
            })
        cursor = max(cursor, e)
    if sleep_m - cursor >= min_dur:
        slots.append({
            "date": d_str,
            "start_time": _min_to_hhmm(cursor),
            "end_time": _min_to_hhmm(sleep_m),
            "duration_minutes": sleep_m - cursor,
        })
    return slots


def plan_task_time_blocks(conn: Any, days_ahead: int = 3) -> Dict[str, Any]:
    """Auto-time-block pending high/urgent/due todos into non-overlapping free calendar slots (#46)."""
    vn_tz = datetime.timezone(datetime.timedelta(hours=7))
    now_vn = datetime.datetime.now(vn_tz)
    today = now_vn.date()
    days_n = max(1, min(14, int(days_ahead or 3)))
    now_min = now_vn.hour * 60 + now_vn.minute

    try:
        todo_rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, title, due_date, priority, category, pomodoro_est
                FROM todos
                WHERE status != 'completed'
                ORDER BY CASE LOWER(COALESCE(priority, 'normal'))
                    WHEN 'urgent' THEN 1 WHEN 'high' THEN 2 WHEN 'normal' THEN 3 ELSE 4 END,
                    CASE WHEN due_date IS NULL OR due_date = '' THEN '9999-12-31' ELSE due_date END ASC,
                    id ASC
                LIMIT 12
                """
            ).fetchall()
        ]
    except Exception:
        todo_rows = []

    if not todo_rows:
        return {"days_ahead": days_n, "task_count": 0, "blocks": [], "recommended_actions": []}

    # Respect recommended bedtime if available
    sleep_hr = 22
    try:
        from app.routers.health import compute_sleep_recovery_coaching
        sl = compute_sleep_recovery_coaching(conn)
        bm = _hhmm_to_min(str(sl.get("recommended_bedtime") or ""))
        if bm and 20 * 60 <= bm <= 23 * 60 + 30:
            sleep_hr = bm // 60
    except Exception:
        pass

    day_slots: List[Tuple[str, List[List[int]]]] = []
    for off in range(days_n):
        d_iso = (today + datetime.timedelta(days=off)).isoformat()
        raw_s = compute_free_slots_for_date(conn, d_iso, min_minutes=30, wake_hour=8, sleep_hour=sleep_hr)
        mutable_s: List[List[int]] = []
        for s in raw_s:
            sm = _hhmm_to_min(s["start_time"]) or 0
            em = _hhmm_to_min(s["end_time"]) or 0
            if off == 0:
                sm = max(sm, ((now_min + 15) // 15) * 15)
            if em - sm >= 30:
                mutable_s.append([sm, em])
        day_slots.append((d_iso, mutable_s))

    blocks: List[Dict[str, Any]] = []
    for td in todo_rows:
        dur_m = int(td.get("duration_min") or 0)
        if dur_m <= 0:
            pomo = int(td.get("pomodoro_est") or 1)
            dur_m = max(30, min(120, pomo * 30))
        placed = False
        for d_iso, slots in day_slots:
            for slot in slots:
                if slot[1] - slot[0] >= dur_m:
                    s_start = slot[0]
                    s_end = s_start + dur_m
                    blocks.append({
                        "todo_id": int(td["id"]),
                        "title": f"🎯 {td['title']}",
                        "date": d_iso,
                        "start_time": _min_to_hhmm(s_start),
                        "end_time": _min_to_hhmm(s_end),
                        "duration_minutes": dur_m,
                        "priority": str(td.get("priority") or "normal"),
                        "category": str(td.get("category") or "Cá nhân"),
                    })
                    slot[0] = s_end + 10  # 10-min break buffer
                    placed = True
                    break
            if placed:
                break

    return {
        "days_ahead": days_n,
        "task_count": len(todo_rows),
        "blocks": blocks,
        "recommended_actions": [
            {
                "type": "batch_add_calendar_events",
                "events": [
                    {
                        "title": b["title"],
                        "date": b["date"],
                        "start_time": b["start_time"],
                        "end_time": b["end_time"],
                        "description": f"Auto-timeblock từ Todo #{b['todo_id']} ({b['priority']})",
                    }
                    for b in blocks
                ],
            }
        ]
        if blocks
        else [],
    }


def plan_exam_study_schedule(
    conn: Any,
    exam_id: Optional[int] = None,
    days_ahead: int = 14,
) -> Dict[str, Any]:
    """Generate non-overlapping study blocks ahead of upcoming HUST exams (#26)."""
    vn_tz = datetime.timezone(datetime.timedelta(hours=7))
    today = datetime.datetime.now(vn_tz).date()
    days_ahead = max(1, min(30, int(days_ahead or 14)))
    end_date = (today + datetime.timedelta(days=days_ahead)).isoformat()
    today_iso = today.isoformat()

    if exam_id is not None:
        exams = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM hust_exams WHERE id = ?",
                (int(exam_id),),
            ).fetchall()
        ]
    else:
        exams = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM hust_exams WHERE date >= ? AND date <= ? ORDER BY date ASC, start_time ASC LIMIT 8",
                (today_iso, end_date),
            ).fetchall()
        ]
    if not exams:
        return {"study_blocks": [], "note": "Không có kỳ thi nào trong khoảng thời gian tới."}

    # Map course_code/name -> credits for weighting study blocks
    credits_map: Dict[str, int] = {}
    try:
        for cr in conn.execute("SELECT code, name, credits FROM hust_courses").fetchall():
            c_tc = int(cr["credits"] or 2)
            if cr["code"]:
                credits_map[str(cr["code"]).strip().lower()] = c_tc
            if cr["name"]:
                credits_map[str(cr["name"]).strip().lower()] = c_tc
    except Exception:
        pass

    # Build busy intervals per date from calendar_events and hust_exams
    busy_by_day: Dict[str, List[Tuple[int, int]]] = {}
    try:
        for ev in conn.execute(
            "SELECT date, start_time, end_time, all_day FROM calendar_events WHERE date >= ? AND date <= ?",
            (today_iso, end_date),
        ).fetchall():
            if int(ev["all_day"] or 0) == 1:
                continue
            s_m = _hhmm_to_min(str(ev["start_time"] or ""))
            e_m = _hhmm_to_min(str(ev["end_time"] or ""))
            if s_m is not None:
                busy_by_day.setdefault(str(ev["date"])[:10], []).append((s_m, e_m if (e_m and e_m > s_m) else s_m + 60))
    except Exception:
        pass

    for ex in exams:
        d_s = str(ex.get("date") or "")[:10]
        s_m = _hhmm_to_min(str(ex.get("start_time") or ""))
        e_m = _hhmm_to_min(str(ex.get("end_time") or ""))
        if d_s and s_m is not None:
            busy_by_day.setdefault(d_s, []).append((s_m, e_m if (e_m and e_m > s_m) else s_m + 90))

    # Avoid post-bedtime hours & typical commute windows (#47)
    bedtime_min = 22 * 60 + 45
    try:
        from app.routers.health import compute_sleep_recovery_coaching
        sl = compute_sleep_recovery_coaching(conn)
        bm = _hhmm_to_min(str(sl.get("recommended_bedtime") or ""))
        if bm and 20 * 60 <= bm <= 23 * 60 + 45:
            bedtime_min = bm
    except Exception:
        pass

    commute_windows: List[Tuple[int, int]] = []
    try:
        c_rows = conn.execute(
            "SELECT board_time, total_duration_min FROM commute_sessions WHERE status = 'completed' AND board_time != '' ORDER BY id DESC LIMIT 20"
        ).fetchall()
        hour_buckets: Dict[int, int] = {}
        for cr in c_rows:
            bm_c = _hhmm_to_min(str(cr["board_time"] or ""))
            if bm_c is not None:
                hr_b = bm_c // 60
                hour_buckets[hr_b] = hour_buckets.get(hr_b, 0) + 1
        for hr_b, cnt in hour_buckets.items():
            if cnt >= 2:
                commute_windows.append((hr_b * 60, min(23 * 60 + 59, hr_b * 60 + 60)))
    except Exception:
        pass

    base_windows = [(19 * 60 + 30, 21 * 60), (20 * 60, 21 * 60 + 30), (14 * 60, 15 * 60 + 30), (9 * 60, 10 * 60 + 30), (16 * 60, 17 * 60 + 30)]
    preferred_windows = [
        (ws, we) for ws, we in base_windows
        if we <= bedtime_min and not any(not (we <= cs or ws >= ce) for cs, ce in commute_windows)
    ] or [(14 * 60, 15 * 60 + 30), (9 * 60, 10 * 60 + 30)]
    study_blocks: List[Dict[str, Any]] = []

    for ex in exams:
        ex_date_s = str(ex.get("date") or "")[:10]
        try:
            ex_date = datetime.date.fromisoformat(ex_date_s)
        except Exception:
            continue
        code = str(ex.get("course_code") or "").strip()
        name = str(ex.get("course_name") or "Môn học").strip()
        tc = credits_map.get(code.lower()) or credits_map.get(name.lower()) or 3
        sessions_needed = max(2, min(5, tc))
        placed = 0
        days_left = max(1, (ex_date - today).days)
        for offset in range(1, min(days_left + 1, days_ahead + 1)):
            if placed >= sessions_needed:
                break
            cand_day = (ex_date - datetime.timedelta(days=offset))
            if cand_day < today:
                continue
            cand_iso = cand_day.isoformat()
            day_busy = list(busy_by_day.get(cand_iso) or [])
            for w_start, w_end in preferred_windows:
                overlap = any(not (w_end <= b_s or w_start >= b_e) for b_s, b_e in day_busy)
                if not overlap:
                    block = {
                        "exam_id": ex.get("id"),
                        "course_code": code,
                        "course_name": name,
                        "title": f"Ôn thi {code or name}" + (f" ({ex.get('exam_type')})" if ex.get("exam_type") else ""),
                        "date": cand_iso,
                        "start_time": _min_to_hhmm(w_start),
                        "end_time": _min_to_hhmm(w_end),
                        "duration_minutes": w_end - w_start,
                        "topics": str(ex.get("topics") or ""),
                    }
                    study_blocks.append(block)
                    busy_by_day.setdefault(cand_iso, []).append((w_start, w_end))
                    placed += 1
                    break

    study_blocks.sort(key=lambda b: (b["date"], b["start_time"]))
    return {
        "exam_count": len(exams),
        "study_blocks": study_blocks,
        "recommended_actions": [
            {
                "type": "batch_add_calendar_events",
                "events": [
                    {
                        "title": b["title"],
                        "date": b["date"],
                        "start_time": b["start_time"],
                        "end_time": b["end_time"],
                        "description": f"Ôn thi {b['course_name']}. {b['topics']}".strip(),
                    }
                    for b in study_blocks
                ],
            }
        ]
        if study_blocks
        else [],
    }


def query_gpa_what_if(
    conn: Any,
    target_cpa: Optional[float] = None,
    current_midterm: Optional[float] = None,
    midterm_weight: float = 0.3,
    credits: Optional[int] = None,
    course_name: str = "",
) -> Dict[str, Any]:
    """Tool wrapper for GPA/CPA What-If analysis (#27)."""
    from app.routers.hust_academic import compute_gpa_what_if
    return compute_gpa_what_if(
        conn,
        target_cpa=target_cpa,
        midterm_score=current_midterm,
        midterm_weight=midterm_weight,
        course_credits=credits,
        course_name=course_name,
    )


def find_overdue_backlog_todos(conn: Any, days: int = 7) -> Dict[str, Any]:
    """Finds pending todos overdue by >= N days for backlog triage (#33)."""
    vn_tz = datetime.timezone(datetime.timedelta(hours=7))
    today = datetime.datetime.now(vn_tz).date()
    cutoff = (today - datetime.timedelta(days=max(1, int(days or 7)))).isoformat()
    today_iso = today.isoformat()
    rows = conn.execute(
        """
        SELECT id, title, due_date, priority, category
        FROM todos
        WHERE status != 'completed'
          AND due_date IS NOT NULL AND due_date != ''
          AND due_date <= ?
        ORDER BY due_date ASC, id ASC
        LIMIT 20
        """,
        (today_iso,),
    ).fetchall()
    all_overdue = []
    stale_backlog = []
    for r in rows:
        d_s = str(r["due_date"] or "")[:10]
        if not d_s or d_s >= today_iso:
            continue
        try:
            days_late = (today - datetime.date.fromisoformat(d_s)).days
        except Exception:
            days_late = 1
        item = {
            "id": int(r["id"]),
            "title": str(r["title"] or ""),
            "due_date": d_s,
            "priority": str(r["priority"] or "normal"),
            "category": str(r["category"] or "Personal"),
            "days_overdue": days_late,
        }
        all_overdue.append(item)
        if d_s <= cutoff or days_late >= int(days or 7):
            stale_backlog.append(item)
    return {
        "today": today_iso,
        "overdue_count": len(all_overdue),
        "stale_count": len(stale_backlog),
        "items": stale_backlog if stale_backlog else all_overdue,
    }


def query_cross_domain_insights(conn: Any, days: int = 30) -> Dict[str, Any]:
    """Correlate short sleep (<6h) vs Food/Beverage spending & habit completion rate (#34)."""
    vn_tz = datetime.timezone(datetime.timedelta(hours=7))
    today = datetime.datetime.now(vn_tz).date()
    days = max(7, min(90, int(days or 30)))
    start_iso = (today - datetime.timedelta(days=days - 1)).isoformat()
    today_iso = today.isoformat()

    health_by_date: Dict[str, int] = {}
    for hr in conn.execute(
        "SELECT date, sleep_minutes FROM health_metrics WHERE date >= ? AND date <= ? AND sleep_minutes > 0",
        (start_iso, today_iso),
    ).fetchall():
        health_by_date[str(hr["date"])[:10]] = int(hr["sleep_minutes"] or 0)

    food_by_date: Dict[str, float] = {}
    for tr in conn.execute(
        "SELECT date, COALESCE(SUM(amount), 0) AS amt FROM transactions "
        "WHERE date >= ? AND date <= ? AND type = 'expense' AND category IN ('Food', 'Beverage') GROUP BY date",
        (start_iso, today_iso),
    ).fetchall():
        food_by_date[str(tr["date"])[:10]] = float(tr["amt"] or 0)

    total_habits = int(conn.execute("SELECT COUNT(*) FROM habits").fetchone()[0] or 0)
    habits_by_date: Dict[str, int] = {}
    for hb in conn.execute(
        "SELECT date, COUNT(*) AS cnt FROM habit_logs WHERE date >= ? AND date <= ? AND status = 1 GROUP BY date",
        (start_iso, today_iso),
    ).fetchall():
        habits_by_date[str(hb["date"])[:10]] = int(hb["cnt"] or 0)

    # Journal mood & completed todos & workout days (#39)
    mood_by_date: Dict[str, str] = {}
    try:
        for jr in conn.execute(
            "SELECT date, mood FROM journal_entries WHERE date >= ? AND date <= ? AND mood IS NOT NULL AND mood != ''",
            (start_iso, today_iso),
        ).fetchall():
            mood_by_date[str(jr["date"])[:10]] = str(jr["mood"] or "").strip().lower()
    except Exception:
        pass

    todos_done_by_date: Dict[str, int] = {}
    try:
        for td in conn.execute(
            "SELECT substr(COALESCE(completed_at, updated_at, due_date), 1, 10) AS d, COUNT(*) AS cnt "
            "FROM todos WHERE status = 'completed' AND substr(COALESCE(completed_at, updated_at, due_date), 1, 10) >= ? "
            "AND substr(COALESCE(completed_at, updated_at, due_date), 1, 10) <= ? GROUP BY d",
            (start_iso, today_iso),
        ).fetchall():
            if td["d"]:
                todos_done_by_date[str(td["d"])[:10]] = int(td["cnt"] or 0)
    except Exception:
        pass

    workout_dates: set = set()
    try:
        for wr in conn.execute(
            "SELECT DISTINCT date FROM health_workouts WHERE date >= ? AND date <= ?",
            (start_iso, today_iso),
        ).fetchall():
            if wr["date"]:
                workout_dates.add(str(wr["date"])[:10])
    except Exception:
        pass

    short_sleep_food: List[float] = []
    normal_sleep_food: List[float] = []
    short_sleep_hab_pct: List[float] = []
    normal_sleep_hab_pct: List[float] = []
    short_sleep_mood_pos: List[int] = []
    normal_sleep_mood_pos: List[int] = []
    short_sleep_todos: List[int] = []
    normal_sleep_todos: List[int] = []
    workout_mood_pos: List[int] = []
    rest_mood_pos: List[int] = []

    for d_s, s_min in health_by_date.items():
        f_val = food_by_date.get(d_s, 0.0)
        h_pct = (min(total_habits, habits_by_date.get(d_s, 0)) / total_habits * 100.0) if total_habits > 0 else None
        t_cnt = todos_done_by_date.get(d_s, 0)
        m_val = mood_by_date.get(d_s)
        is_pos_mood = 1 if m_val in ("great", "good") else (0 if m_val else None)

        if s_min < 360:
            short_sleep_food.append(f_val)
            short_sleep_todos.append(t_cnt)
            if h_pct is not None:
                short_sleep_hab_pct.append(h_pct)
            if is_pos_mood is not None:
                short_sleep_mood_pos.append(is_pos_mood)
        else:
            normal_sleep_food.append(f_val)
            normal_sleep_todos.append(t_cnt)
            if h_pct is not None:
                normal_sleep_hab_pct.append(h_pct)
            if is_pos_mood is not None:
                normal_sleep_mood_pos.append(is_pos_mood)

        if is_pos_mood is not None:
            if d_s in workout_dates:
                workout_mood_pos.append(is_pos_mood)
            else:
                rest_mood_pos.append(is_pos_mood)

    avg_short_food = round(sum(short_sleep_food) / len(short_sleep_food)) if short_sleep_food else 0
    avg_norm_food = round(sum(normal_sleep_food) / len(normal_sleep_food)) if normal_sleep_food else 0
    avg_short_hab = round(sum(short_sleep_hab_pct) / len(short_sleep_hab_pct), 1) if short_sleep_hab_pct else None
    avg_norm_hab = round(sum(normal_sleep_hab_pct) / len(normal_sleep_hab_pct), 1) if normal_sleep_hab_pct else None
    pos_mood_short = round(sum(short_sleep_mood_pos) / len(short_sleep_mood_pos) * 100.0, 1) if short_sleep_mood_pos else None
    pos_mood_norm = round(sum(normal_sleep_mood_pos) / len(normal_sleep_mood_pos) * 100.0, 1) if normal_sleep_mood_pos else None
    avg_todos_short = round(sum(short_sleep_todos) / len(short_sleep_todos), 1) if short_sleep_todos else None
    avg_todos_norm = round(sum(normal_sleep_todos) / len(normal_sleep_todos), 1) if normal_sleep_todos else None
    pos_mood_workout = round(sum(workout_mood_pos) / len(workout_mood_pos) * 100.0, 1) if workout_mood_pos else None
    pos_mood_rest = round(sum(rest_mood_pos) / len(rest_mood_pos) * 100.0, 1) if rest_mood_pos else None

    insights: List[str] = []
    if short_sleep_food and normal_sleep_food and avg_norm_food > 0:
        diff_pct = round(((avg_short_food - avg_norm_food) / avg_norm_food) * 100.0, 1)
        if abs(diff_pct) >= 10:
            verb = "cao hơn" if diff_pct > 0 else "thấp hơn"
            insights.append(
                f"Những ngày ngủ <6h ({len(short_sleep_food)} ngày), chi ăn uống/đồ uống TB {avg_short_food:,}đ/ngày ({verb} {abs(diff_pct):.0f}% so với ngày ngủ đủ {avg_norm_food:,}đ)."
            )
    if avg_short_hab is not None and avg_norm_hab is not None and len(short_sleep_hab_pct) >= 1:
        insights.append(
            f"Tỉ lệ hoàn thành thói quen: ngày ngủ đủ đạt {avg_norm_hab}% vs ngày thiếu ngủ <6h chỉ đạt {avg_short_hab}%."
        )
    if pos_mood_short is not None and pos_mood_norm is not None:
        insights.append(
            f"Tâm trạng tích cực (Journal): ngày ngủ đủ đạt {pos_mood_norm}% vs ngày thiếu ngủ <6h chỉ đạt {pos_mood_short}%."
        )
    if avg_todos_short is not None and avg_todos_norm is not None and (avg_todos_short > 0 or avg_todos_norm > 0):
        insights.append(
            f"Năng suất công việc (Todos): ngày ngủ đủ hoàn thành TB {avg_todos_norm} việc/ngày vs ngày thiếu ngủ <6h đạt {avg_todos_short} việc/ngày."
        )
    if pos_mood_workout is not None and pos_mood_rest is not None:
        insights.append(
            f"Tác động tập luyện: ngày có tập thể thao đạt {pos_mood_workout}% tâm trạng tích cực vs ngày nghỉ {pos_mood_rest}%."
        )

    return {
        "days": days,
        "sleep_days_analyzed": len(health_by_date),
        "short_sleep_days": len(short_sleep_food),
        "normal_sleep_days": len(normal_sleep_food),
        "avg_food_bev_short_sleep": avg_short_food,
        "avg_food_bev_normal_sleep": avg_norm_food,
        "avg_habit_pct_short_sleep": avg_short_hab,
        "avg_habit_pct_normal_sleep": avg_norm_hab,
        "positive_mood_pct_short_sleep": pos_mood_short,
        "positive_mood_pct_normal_sleep": pos_mood_norm,
        "avg_todos_short_sleep": avg_todos_short,
        "avg_todos_normal_sleep": avg_todos_norm,
        "positive_mood_pct_workout_days": pos_mood_workout,
        "positive_mood_pct_rest_days": pos_mood_rest,
        "insights": insights,
    }


def get_sleep_stage_coaching(conn: Any, today_iso: str = "") -> Dict[str, Any]:
    """Tool wrapper for sleep stages & bedtime recovery coaching (#35)."""
    from app.routers.health import compute_sleep_recovery_coaching
    return compute_sleep_recovery_coaching(conn)


def build_commute_copilot_advice(conn: Any) -> Dict[str, Any]:
    """Tool wrapper for proactive commute departure advice & stale alight detection (#36, #38)."""
    from app.routers.commute import get_commute_copilot_summary
    summary = get_commute_copilot_summary(conn)
    nxt = summary.get("next_event")
    dep = summary.get("recommended_departure")
    advice = ""
    if nxt and dep:
        advice = (
            f"Sự kiện sắp tới: {nxt['title']} lúc {nxt['start_time']} ({nxt['date']}). "
            f"Khuyến nghị xuất phát lúc {dep['leave_time']} (ETA ~{dep['estimated_commute_min']}p + đệm {dep['buffer_min']}p)."
        )
    elif nxt:
        advice = f"Sự kiện sắp tới: {nxt['title']} lúc {nxt['start_time']} ({nxt['date']})."
    else:
        advice = "Không có sự kiện cần di chuyển gấp trong 24h tới."
    summary["advice_text"] = advice
    return summary


def build_habit_micro_coaching(conn: Any, now_vn: Optional[datetime.datetime] = None) -> Dict[str, Any]:
    """Generate micro-coaching nudges for pending habits based on streaks and time of day (#40)."""
    vn_tz = datetime.timezone(datetime.timedelta(hours=7))
    now = now_vn or datetime.datetime.now(vn_tz)
    today_iso = now.date().isoformat()
    habits = [
        dict(r)
        for r in conn.execute("SELECT id, name, streak, target_days FROM habits ORDER BY streak DESC, id ASC").fetchall()
    ]
    done_ids = {
        int(r["habit_id"])
        for r in conn.execute("SELECT habit_id FROM habit_logs WHERE date = ? AND status = 1", (today_iso,)).fetchall()
    }
    pending = [h for h in habits if int(h["id"]) not in done_ids]
    done_cnt = len(habits) - len(pending)

    nudges: List[str] = []
    if pending:
        streak_risk = [h for h in pending if int(h.get("streak") or 0) >= 3]
        if streak_risk and now.hour >= 18:
            top = streak_risk[0]
            nudges.append(f"🔥 Chuỗi {top['streak']} ngày '{top['name']}' sắp đứt hôm nay — dành 5 phút giữ streak trước khi ngủ!")
        elif now.hour >= 20 and len(pending) <= 2:
            names = ", ".join(h["name"] for h in pending)
            nudges.append(f"🎯 Chỉ còn {len(pending)} thói quen cuối ngày ({names}) là hoàn thành 100% hôm nay!")
        elif pending and now.hour >= 15:
            nudges.append(f"💪 Bạn đã xong {done_cnt}/{len(habits)} thói quen; ưu tiên hoàn thành '{pending[0]['name']}' trong khung rảnh tiếp theo.")
    return {
        "today": today_iso,
        "done_count": done_cnt,
        "total_count": len(habits),
        "pending_names": [h["name"] for h in pending],
        "nudges": nudges,
    }


def try_local_rule_fallback(conn: Any, user_text: str, today_iso: str) -> Optional[Tuple[str, bool]]:
    """
    Deterministic offline / token-budget-exceeded rule parser (#50).
    Handles basic logging & queries without calling OpenRouter.
    Returns (reply_text, mutated) or None if not matched cleanly.
    """
    raw = (user_text or "").strip()
    low = raw.lower()
    fold = _strip_vn_accents(low)
    if not raw:
        return None

    # 1. Basic deterministic finance / sleep / debt queries first
    det_q = try_deterministic_finance_answer(conn, raw, today_iso, "")
    if det_q:
        return det_q, False

    # 2. Daily expense summary ("chi tiêu hôm nay", "hôm nay tiêu gì")
    if any(p in fold for p in ("chi tieu hom nay", "hom nay tieu gi", "hom nay chi gi", "hom nay het bao nhieu")):
        qres = query_transactions_tool(conn, today_iso, today_iso)
        return (
            f"💸 Chi tiêu hôm nay ({today_iso}): -{int(qres.get('net_expense', 0)):,} VND ({len(qres.get('items') or [])} giao dịch) | Thu: +{int(qres.get('income_total', 0)):,} VND.\n"
            f"[[tab:finance|Mở Tài chính]]",
            False,
        )

    # 3. Today's calendar ("lịch hôm nay", "hôm nay có lịch gì")
    if any(p in fold for p in ("lich hom nay", "hom nay co lich", "su kien hom nay")):
        cal = query_calendar_tool(conn, today_iso, today_iso)
        cal_events = cal.get("events") or []
        cal_exams = cal.get("exams") or []
        if not cal_events and not cal_exams:
            return f"📅 Hôm nay ({today_iso}) chưa có sự kiện nào trên Lịch.\n[[tab:calendar|Mở Lịch]]", False
        lines = [f"📅 Lịch hôm nay ({today_iso}):"]
        for ev in cal_events[:8]:
            t_s = f"{ev['start_time']}–{ev['end_time']}" if ev.get("start_time") else "Cả ngày"
            lines.append(f"• {t_s}: {ev.get('title', 'Sự kiện')}")
        for ex in cal_exams[:4]:
            t_s = f"{ex['start_time']}–{ex['end_time']}" if ex.get("start_time") else "Thi"
            lines.append(f"• 📝 {t_s}: {ex.get('course_name', '')}")
        lines.append("[[tab:calendar|Mở Lịch]]")
        return "\n".join(lines), False

    # 4. Quick habit checkin ("checkin <name>" / "tick <name>" / "xong thói quen <name>")
    m_hab = re.match(r"^(?:check[\s-]?in|tick|hoàn thành|xong)\s+(?:thói quen\s+|habit\s+)?(.+)$", low, flags=re.IGNORECASE)
    if m_hab:
        q_h = m_hab.group(1).strip()
        row_h = conn.execute("SELECT id, name, streak FROM habits WHERE LOWER(name) LIKE ? LIMIT 1", (f"%{q_h}%",)).fetchone()
        if row_h:
            hid = int(row_h["id"])
            ex_log = conn.execute("SELECT id FROM habit_logs WHERE habit_id = ? AND date = ? AND status = 1", (hid, today_iso)).fetchone()
            if not ex_log:
                conn.execute("INSERT INTO habit_logs (habit_id, date, status) VALUES (?, ?, 1)", (hid, today_iso))
                conn.execute("UPDATE habits SET streak = streak + 1, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (hid,))
                conn.commit()
                return f"✅ Đã check-in thói quen '{row_h['name']}' (streak {int(row_h['streak'] or 0) + 1} ngày)!", True
            return f"• Thói quen '{row_h['name']}' đã hoàn thành hôm nay rồi.", False

    # 5. Quick todo add ("thêm việc <title>" / "nhắc việc <title>")
    m_todo = re.match(r"^(?:thêm việc|them viec|tạo việc|tao viec|thêm task|them task)\s*[:\-]?\s*(.+)$", raw, flags=re.IGNORECASE)
    if m_todo:
        title_t = m_todo.group(1).strip()[:160]
        if title_t:
            conn.execute(
                "INSERT INTO todos (title, due_date, priority, status, category) VALUES (?, ?, 'normal', 'pending', 'Personal')",
                (title_t, today_iso),
            )
            conn.commit()
            return f"✅ Đã thêm công việc: '{title_t}' (hạn {today_iso}).\n[[tab:tasks|Mở Công việc]]", True

    # 6. Quick expense logging ("chi/mua/ăn/uống/đổ xăng ... 35k / 50000")
    m_exp = re.search(
        r"^(?:chi|mua|ăn|an|uống|uong|đổ xăng|do xang|trả|tra|nạp|nap|gửi|gui)\s+(.+?)\s+(?:hết\s+|mất\s+)?(\d+(?:[.,]\d+)?)\s*(k|nghìn|nghin|ngàn|ngan|tr|triệu|trieu|đ|d|vnd)?\s*$",
        low,
    )
    if m_exp:
        desc_e = m_exp.group(1).strip()
        num_e = float(m_exp.group(2).replace(",", "."))
        unit_e = (m_exp.group(3) or "").strip()
        if unit_e in ("k", "nghìn", "nghin", "ngàn", "ngan"):
            amt_e = num_e * 1000.0
        elif unit_e in ("tr", "triệu", "trieu"):
            amt_e = num_e * 1_000_000.0
        else:
            amt_e = num_e
        if amt_e > 0 and desc_e:
            cat_e = "Food"
            if any(k in _strip_vn_accents(desc_e) for k in ("cafe", "ca phe", "tra sua", "nuoc", "coffee")):
                cat_e = "Beverage"
            elif any(k in _strip_vn_accents(desc_e) for k in ("xang", "grab", "be ", "bus", "xe")):
                cat_e = "Transport"
            elif any(k in _strip_vn_accents(desc_e) for k in ("mua", "shopee", "lazada", "quan ao")):
                cat_e = "Shopping"
            try:
                from app.ai.categorizer import categorize_single_transaction, load_user_rules, load_category_rules
                cat_guess, _ = categorize_single_transaction(
                    {"description": desc_e, "type": "expense"},
                    load_user_rules(),
                    category_rules=load_category_rules(),
                )
                if cat_guess:
                    cat_e = cat_guess
            except Exception:
                pass
            dt_e = datetime.date.fromisoformat(today_iso)
            iy, iw, _ = dt_e.isocalendar()
            conn.execute(
                "INSERT INTO transactions (date, month, week, type, amount, category, description, raw_description, ai_confidence, is_manual_category, created_at, updated_at) "
                "VALUES (?, ?, ?, 'expense', ?, ?, ?, ?, 0.85, 0, ?, CURRENT_TIMESTAMP)",
                (today_iso, today_iso[:7], f"{iy}-W{iw:02d}", amt_e, cat_e, desc_e.capitalize(), raw, f"{today_iso} 12:00:00"),
            )
            conn.commit()
            return f"💸 Đã ghi chi tiêu offline: -{int(round(amt_e)):,} VND ({cat_e}) — {desc_e}.\n[[tab:finance|Mở Tài chính]]", True

    return None


def query_accounts_and_goals(conn: Any) -> Dict[str, Any]:
    """Query wallet/bank account balances (#15) and savings goal progress (#17)."""
    accounts: List[Dict[str, Any]] = []
    goals: List[Dict[str, Any]] = []
    try:
        rows_acc = conn.execute(
            "SELECT id, name, type, balance, currency FROM accounts ORDER BY id ASC LIMIT 20"
        ).fetchall()
        for r in rows_acc:
            accounts.append({
                "id": int(r["id"]),
                "name": str(r["name"] or ""),
                "type": str(r["type"] or "bank"),
                "balance": int(round(float(r["balance"] or 0))),
                "currency": str(r["currency"] or "VND"),
            })
    except Exception:
        accounts = []

    try:
        rows_g = conn.execute(
            "SELECT id, name, target_amount, current_amount, deadline, status FROM savings_goals ORDER BY id ASC LIMIT 20"
        ).fetchall()
        for g in rows_g:
            tgt = float(g["target_amount"] or 0)
            cur = float(g["current_amount"] or 0)
            pct = round((cur / tgt) * 100.0, 1) if tgt > 0 else 0.0
            dl_str = str(g["deadline"] or "")
            goals.append({
                "id": int(g["id"]),
                "name": str(g["name"] or ""),
                "current_amount": int(round(cur)),
                "target_amount": int(round(tgt)),
                "remaining_amount": int(round(max(0.0, tgt - cur))),
                "progress_pct": pct,
                "deadline": dl_str,
                "target_date": dl_str,
                "status": str(g["status"] or "active"),
            })
    except Exception:
        goals = []

    return {
        "accounts_count": len(accounts),
        "total_accounts_balance": sum(a["balance"] for a in accounts),
        "accounts": accounts,
        "goals_count": len(goals),
        "savings_goals": goals,
    }


def query_recurring_candidates(conn: Any) -> Dict[str, Any]:
    """Detect repeated expense payments not yet tracked in subscriptions (#18)."""
    try:
        from app.routers import subscriptions as _sub_mod
        fn = getattr(_sub_mod, "detect_recurring_candidates", None)
        if callable(fn):
            res = fn(conn)
            if isinstance(res, dict):
                return res
            if isinstance(res, list):
                return {"count": len(res), "candidates": res}
    except Exception:
        pass

    vn_tz = datetime.timezone(datetime.timedelta(hours=7))
    today = datetime.datetime.now(vn_tz).date()
    start_iso = (today - datetime.timedelta(days=180)).isoformat()
    active_sub_names: List[str] = []
    try:
        for sr in conn.execute("SELECT name FROM subscriptions WHERE LOWER(status) = 'active'").fetchall():
            if sr["name"]:
                active_sub_names.append(_strip_vn_accents(str(sr["name"])))
    except Exception:
        pass

    groups: Dict[str, List[Dict[str, Any]]] = {}
    try:
        tx_rows = conn.execute(
            "SELECT date, month, amount, category, description FROM transactions "
            "WHERE date >= ? AND type = 'expense' AND amount > 0 ORDER BY date DESC LIMIT 400",
            (start_iso,),
        ).fetchall()
        for r in tx_rows:
            desc_raw = str(r["description"] or "").strip()
            norm = re.sub(r"\d+", "", _strip_vn_accents(desc_raw)).strip()
            norm = re.sub(r"\s+", " ", norm)[:40]
            if len(norm) < 3:
                continue
            if any(sn and (sn in norm or norm in sn) for sn in active_sub_names):
                continue
            amt = float(r["amount"] or 0)
            bucket = f"{norm}::{int(round(amt / 5000.0) * 5000)}"
            groups.setdefault(bucket, []).append({
                "date": str(r["date"] or "")[:10],
                "month": str(r["month"] or "")[:7],
                "amount": amt,
                "category": str(r["category"] or "Other"),
                "description": desc_raw,
            })
    except Exception:
        pass

    candidates: List[Dict[str, Any]] = []
    for _key, items in groups.items():
        distinct_months = sorted({it["month"] for it in items if it.get("month")})
        if len(items) >= 2 and len(distinct_months) >= 2:
            avg_amt = int(round(sum(it["amount"] for it in items) / len(items)))
            candidates.append({
                "description": items[0]["description"],
                "category": items[0]["category"],
                "avg_amount": avg_amt,
                "occurrences": len(items),
                "months": distinct_months[-4:],
                "last_date": items[0]["date"],
            })
    candidates.sort(key=lambda c: (-c["occurrences"], -c["avg_amount"]))
    return {"count": len(candidates[:10]), "candidates": candidates[:10]}


def query_health_anomalies_and_prs(conn: Any) -> Dict[str, Any]:
    """Check health anomalies (RHR spike, 3-night sleep deficit, step drop) & personal records (#25, #27)."""
    anomalies: List[Dict[str, Any]] = []
    prs: Dict[str, Any] = {}
    try:
        from app.routers import health as _h_mod
        fn_a = getattr(_h_mod, "compute_health_anomalies", None)
        if callable(fn_a):
            a_res = fn_a(conn)
            if isinstance(a_res, dict) and isinstance(a_res.get("anomalies"), list):
                anomalies = a_res["anomalies"]
        fn_p = getattr(_h_mod, "compute_health_personal_records", None)
        if callable(fn_p):
            p_res = fn_p(conn)
            if isinstance(p_res, dict):
                prs = p_res
    except Exception:
        pass

    if not anomalies:
        try:
            h_rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT date, steps, sleep_minutes, resting_hr FROM health_metrics ORDER BY date DESC LIMIT 14"
                ).fetchall()
            ]
            rhr_vals = [float(r["resting_hr"]) for r in h_rows if float(r.get("resting_hr") or 0) > 0]
            if len(rhr_vals) >= 4:
                baseline_rhr = sum(rhr_vals[1:8]) / len(rhr_vals[1:8])
                if rhr_vals[0] - baseline_rhr > 7.0:
                    anomalies.append({
                        "type": "rhr_spike",
                        "message": f"Nhịp tim nghỉ tăng +{rhr_vals[0] - baseline_rhr:.0f} bpm ({rhr_vals[0]:.0f} vs TB {baseline_rhr:.0f} bpm).",
                    })
            sleep_recent = [int(r["sleep_minutes"]) for r in h_rows[:3] if int(r.get("sleep_minutes") or 0) > 0]
            if len(sleep_recent) == 3 and all(s < 360 for s in sleep_recent):
                anomalies.append({
                    "type": "sleep_deficit",
                    "message": "Thiếu ngủ 3 đêm liên tiếp (<6 giờ/đêm).",
                })
            step_vals = [int(r["steps"]) for r in h_rows if int(r.get("steps") or 0) > 0]
            if len(step_vals) >= 4:
                avg_steps = sum(step_vals[1:8]) / len(step_vals[1:8])
                if avg_steps >= 2000 and step_vals[0] < avg_steps * 0.6:
                    drop_pct = round((1.0 - step_vals[0] / avg_steps) * 100.0)
                    anomalies.append({
                        "type": "step_drop",
                        "message": f"Số bước gần nhất ({step_vals[0]:,}) giảm {drop_pct}% so với TB 7 ngày ({int(avg_steps):,}).",
                    })
        except Exception:
            pass

    if not prs:
        try:
            max_st_row = conn.execute(
                "SELECT date, MAX(steps) AS best_steps FROM health_metrics WHERE steps > 0"
            ).fetchone()
            best_wo_row = conn.execute(
                "SELECT date, sport_type, MAX(distance_m) AS best_dist, MAX(duration_sec) AS best_dur "
                "FROM health_workouts"
            ).fetchone()
            prs = {
                "best_daily_steps": int(max_st_row["best_steps"] or 0) if max_st_row else 0,
                "best_workout_distance_km": round(float((best_wo_row["best_dist"] or 0) / 1000.0), 2) if best_wo_row else 0.0,
                "longest_workout_min": int(round(float((best_wo_row["best_dur"] or 0) / 60.0))) if best_wo_row else 0,
            }
        except Exception:
            prs = {}

    return {"anomalies": anomalies, "anomaly_count": len(anomalies), "prs": prs}


def query_commute_analytics(conn: Any, days: int = 90) -> Dict[str, Any]:
    """Aggregate completed commute_sessions by weekday & departure hour slot (#31)."""
    vn_tz = datetime.timezone(datetime.timedelta(hours=7))
    since_iso = (datetime.datetime.now(vn_tz).date() - datetime.timedelta(days=max(7, int(days or 90)))).isoformat()
    weekday_names = ["T2", "T3", "T4", "T5", "T6", "T7", "CN"]
    by_weekday: Dict[int, List[float]] = {}
    by_hour: Dict[str, List[float]] = {}
    by_slot: Dict[Tuple[str, int], List[float]] = {}
    total_trips = 0
    try:
        rows = conn.execute(
            "SELECT date, total_duration_min, day_of_week, hour_slot FROM commute_sessions "
            "WHERE status = 'completed' AND date >= ? AND total_duration_min > 0 ORDER BY date DESC LIMIT 200",
            (since_iso,),
        ).fetchall()
        for r in rows:
            total_trips += 1
            dur_min = float(r["total_duration_min"] or 0)
            dow = int(r["day_of_week"] or 0) % 7
            h_slot = str(r["hour_slot"] or "").strip() or "00:00"
            try:
                hr = int(h_slot.split(":")[0])
            except Exception:
                hr = -1
            by_weekday.setdefault(dow, []).append(dur_min)
            by_hour.setdefault(h_slot, []).append(dur_min)
            by_slot.setdefault((weekday_names[dow], hr), []).append(dur_min)
    except Exception:
        try:
            rows = conn.execute(
                "SELECT date, board_time, bus_duration_min, total_duration_min FROM commute_sessions "
                "WHERE status IN ('completed', 'arrived') AND total_duration_min > 0 ORDER BY id DESC LIMIT 120"
            ).fetchall()
            for r in rows:
                total_trips += 1
                dur_min = float(r["total_duration_min"] or r["bus_duration_min"] or 0)
                dow = 0
                hr = -1
                try:
                    d_obj = datetime.date.fromisoformat(str(r["date"] or "")[:10])
                    dow = d_obj.weekday()
                except Exception:
                    pass
                try:
                    bt = str(r["board_time"] or "").strip()
                    if ":" in bt:
                        hr = int(bt.split(":")[0])
                except Exception:
                    pass
                h_slot = f"{hr:02d}:00" if hr >= 0 else "00:00"
                by_weekday.setdefault(dow, []).append(dur_min)
                by_hour.setdefault(h_slot, []).append(dur_min)
                by_slot.setdefault((weekday_names[dow], hr), []).append(dur_min)
        except Exception:
            pass

    weekday_stats = [
        {"day_of_week": dow, "label": weekday_names[dow], "count": len(vals), "avg_total_min": round(sum(vals) / len(vals), 1)}
        for dow, vals in sorted(by_weekday.items())
    ]
    hour_stats = [
        {"hour_slot": sl, "count": len(vals), "avg_total_min": round(sum(vals) / len(vals), 1)}
        for sl, vals in sorted(by_hour.items())
    ]
    slots = [
        {"weekday": wk, "hour": hr, "avg_minutes": round(sum(vals) / len(vals), 1), "trips": len(vals)}
        for (wk, hr), vals in sorted(by_slot.items(), key=lambda kv: (-len(kv[1]), kv[0][0], kv[0][1]))
    ]
    return {
        "total_trips": total_trips,
        "by_weekday": weekday_stats,
        "by_hour": hour_stats,
        "slots": slots[:12],
    }


def query_vocab_due(conn: Any, limit: int = 10) -> Dict[str, Any]:
    """Return due English SM-2 vocabulary flashcards (guarded if SM-2 columns absent) (#39)."""
    vn_tz = datetime.timezone(datetime.timedelta(hours=7))
    today_iso = datetime.datetime.now(vn_tz).date().isoformat()
    lim = max(1, min(int(limit or 10), 30))
    items: List[Dict[str, Any]] = []
    due_total = 0
    try:
        rows = conn.execute(
            """
            SELECT id, word, phonetic, meaning, example, status, sm2_interval, sm2_reps, sm2_next_review
            FROM english_vocab
            WHERE (COALESCE(sm2_next_review, '') = '' AND status != 'mastered')
               OR (sm2_next_review != '' AND substr(sm2_next_review, 1, 10) <= ?)
            ORDER BY CASE WHEN COALESCE(sm2_next_review, '') = '' THEN 0 ELSE 1 END,
                     sm2_next_review ASC, created_at ASC
            LIMIT ?
            """,
            (today_iso, lim),
        ).fetchall()
        cnt_r = conn.execute(
            "SELECT COUNT(*) FROM english_vocab WHERE (COALESCE(sm2_next_review, '') = '' AND status != 'mastered') "
            "OR (sm2_next_review != '' AND substr(sm2_next_review, 1, 10) <= ?)",
            (today_iso,),
        ).fetchone()
        due_total = int(cnt_r[0] or 0) if cnt_r else len(rows)
        items = [dict(r) for r in rows]
    except Exception:
        try:
            rows = conn.execute(
                "SELECT id, word, phonetic, meaning, example, status FROM english_vocab "
                "WHERE status IN ('new', 'practicing') ORDER BY created_at ASC LIMIT ?",
                (lim,),
            ).fetchall()
            cnt_r = conn.execute(
                "SELECT COUNT(*) FROM english_vocab WHERE status IN ('new', 'practicing')"
            ).fetchone()
            due_total = int(cnt_r[0] or 0) if cnt_r else len(rows)
            items = [dict(r) for r in rows]
        except Exception:
            items = []
            due_total = 0
    return {"today": today_iso, "due_count": due_total, "items": items}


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
            month=str(a.get("month") or a.get("month_a") or today_iso[:7]),
            months_back=int(a.get("months_back") or 3),
        ),
        "plan_exam_study_schedule": lambda a: plan_exam_study_schedule(
            conn,
            exam_id=int(a["exam_id"]) if a.get("exam_id") is not None else None,
            days_ahead=int(a.get("days_ahead") or 14),
        ),
        "plan_task_time_blocks": lambda a: plan_task_time_blocks(
            conn,
            days_ahead=int(a.get("days_ahead") or 3),
        ),
        "query_gpa_what_if": lambda a: query_gpa_what_if(
            conn,
            target_cpa=float(a["target_cpa"]) if a.get("target_cpa") is not None else None,
            current_midterm=float(a["current_midterm"]) if a.get("current_midterm") is not None else None,
            midterm_weight=float(a.get("midterm_weight") or 0.3),
            credits=int(a["credits"]) if a.get("credits") is not None else None,
            course_name=str(a.get("course_name") or ""),
        ),
        "query_cross_domain_insights": lambda a: query_cross_domain_insights(
            conn,
            days=int(a.get("days") or 30),
        ),
        "get_sleep_stage_coaching": lambda a: get_sleep_stage_coaching(
            conn,
            today_iso=str(a.get("today_iso") or today_iso),
        ),
        "build_commute_copilot_advice": lambda _a: build_commute_copilot_advice(conn),
        "find_overdue_backlog_todos": lambda a: find_overdue_backlog_todos(
            conn,
            days=int(a.get("days") or 7),
        ),
        "query_accounts_and_goals": lambda _a: query_accounts_and_goals(conn),
        "query_recurring_candidates": lambda _a: query_recurring_candidates(conn),
        "query_health_anomalies_and_prs": lambda _a: query_health_anomalies_and_prs(conn),
        "query_commute_analytics": lambda _a: query_commute_analytics(conn),
        "query_vocab_due": lambda a: query_vocab_due(
            conn,
            limit=int(a.get("limit") or 10),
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


def check_calendar_time_conflicts(
    conn: Any,
    date_iso: str,
    start_hhmm: str,
    end_hhmm: str = "",
    exclude_event_id: Optional[str] = None,
    exclude_id: Optional[str] = None,
) -> List[str]:
    """Re-exported conflict checker for calendar events & HUST exams (#43)."""
    from app.ai.telegram_actions import check_calendar_time_conflicts as _check_conflicts
    return _check_conflicts(conn, date_iso, start_hhmm, end_hhmm, exclude_event_id=exclude_event_id, exclude_id=exclude_id)


from app.core.data_audit import (  # noqa: E402, F401
    detect_debt_repayment_matches,
    detect_self_transfer_candidates,
    run_daily_data_integrity_audit,
)
