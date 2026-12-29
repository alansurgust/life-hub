import calendar
import csv
import datetime
import html
import io
import math
import re
from typing import Any, Dict, List, Optional

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel

from app.database import DEFAULT_CATEGORIES, get_db_connection
from app.routers.budgets import compute_budgets_for_month

router = APIRouter()
VN_TZ = datetime.timezone(datetime.timedelta(hours=7))


def _get_vn_today() -> datetime.date:
    return datetime.datetime.now(VN_TZ).date()


class DebtCreatePayload(BaseModel):
    person: str
    amount: float
    direction: str = "owed_to_me"
    note: str = ""
    due_date: str = ""


@router.get("/api/debts")
def list_debts():
    conn = get_db_connection()
    try:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM debts ORDER BY CASE status WHEN 'open' THEN 0 ELSE 1 END, "
                "CASE WHEN COALESCE(due_date, '') = '' THEN 1 ELSE 0 END, due_date ASC, id DESC"
            ).fetchall()
        ]
    finally:
        conn.close()

    open_rows = [r for r in rows if r.get("status") == "open"]
    owed_to_me = sum(float(r.get("amount") or 0) for r in open_rows if r.get("direction") == "owed_to_me")
    i_owe = sum(float(r.get("amount") or 0) for r in open_rows if r.get("direction") == "i_owe")
    return {
        "items": rows,
        "summary": {
            "owed_to_me": round(owed_to_me),
            "i_owe": round(i_owe),
            "net_debt": round(owed_to_me - i_owe),
            "open_count": len(open_rows),
        },
    }


@router.post("/api/debts")
def create_debt(payload: DebtCreatePayload):
    person = (payload.person or "").strip()
    amt = float(payload.amount or 0)
    if not person or not math.isfinite(amt) or amt <= 0:
        raise HTTPException(status_code=400, detail="Person and positive finite amount are required")
    direction = (payload.direction or "").strip()
    if direction not in ("owed_to_me", "i_owe"):
        raise HTTPException(status_code=400, detail="Invalid direction; expected owed_to_me or i_owe")
    due_date = (payload.due_date or "").strip()[:10]
    if due_date:
        try:
            datetime.date.fromisoformat(due_date)
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid due_date; expected YYYY-MM-DD")

    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute(
            """
            INSERT INTO debts (person, amount, direction, note, due_date, status, updated_at)
            VALUES (?, ?, ?, ?, ?, 'open', CURRENT_TIMESTAMP)
            """,
            (person, amt, direction, (payload.note or "").strip(), due_date),
        )
        new_id = c.lastrowid
        conn.commit()
        row = dict(c.execute("SELECT * FROM debts WHERE id = ?", (new_id,)).fetchone())
    finally:
        conn.close()

    from app.main import sync_manager
    sync_manager.broadcast({
        "event": "data_changed",
        "tab": "finance",
        "action": "debt_create",
        "timestamp": datetime.datetime.now(VN_TZ).isoformat(),
    })
    return {"status": "success", "item": row}


@router.post("/api/debts/{debt_id}/settle")
def toggle_settle_debt(debt_id: int):
    conn = get_db_connection()
    try:
        c = conn.cursor()
        row = c.execute("SELECT status FROM debts WHERE id = ?", (debt_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Debt not found")
        new_status = "open" if row["status"] == "settled" else "settled"
        if new_status == "settled":
            c.execute(
                "UPDATE debts SET status = 'settled', settled_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (debt_id,),
            )
        else:
            c.execute(
                "UPDATE debts SET status = 'open', settled_at = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (debt_id,),
            )
        conn.commit()
        updated = dict(c.execute("SELECT * FROM debts WHERE id = ?", (debt_id,)).fetchone())
    finally:
        conn.close()

    from app.main import sync_manager
    sync_manager.broadcast({
        "event": "data_changed",
        "tab": "finance",
        "action": "debt_settle",
        "timestamp": datetime.datetime.now(VN_TZ).isoformat(),
    })
    return {"status": "success", "item": updated}


@router.delete("/api/debts/{debt_id}")
def delete_debt(debt_id: int):
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT person, amount, direction, created_at FROM debts WHERE id = ?", (debt_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Debt not found")
        conn.execute("DELETE FROM debts WHERE id = ?", (debt_id,))
        if row["person"]:
            d_uid = f"{str(row['person'] or '').strip()}||{float(row['amount'] or 0)}||{str(row['direction'] or 'owed_to_me')}||{str(row['created_at'] or '')}"
            conn.execute(
                "INSERT OR REPLACE INTO deleted_records (table_name, record_uid, deleted_at) VALUES ('debts', ?, CURRENT_TIMESTAMP)",
                (d_uid,),
            )
        conn.commit()
    finally:
        conn.close()

    from app.main import sync_manager
    sync_manager.broadcast({
        "event": "data_changed",
        "tab": "finance",
        "action": "debt_delete",
        "timestamp": datetime.datetime.now(VN_TZ).isoformat(),
    })
    return {"status": "success"}


def _safe_excel_cell(val: Any) -> Any:
    if isinstance(val, str) and val and val[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{val}"
    return val


def _style_sheet_headers(ws):
    header_fill = PatternFill(start_color="3E5247", end_color="3E5247", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 24
    for col in ws.columns:
        max_len = 0
        col_letter = col[0].column_letter
        for cell in col:
            val_str = str(cell.value or "")
            if len(val_str) > max_len:
                max_len = len(val_str)
        ws.column_dimensions[col_letter].width = min(max(max_len + 4, 12), 48)


@router.get("/api/export/excel")
def export_excel_report(month: Optional[str] = Query(None)):
    month_iso = (month or "").strip() or _get_vn_today().strftime("%Y-%m")
    all_months = month_iso == "all"
    if not all_months and not re.match(r"^\d{4}-(0[1-9]|1[0-2])$", month_iso):
        raise HTTPException(status_code=400, detail="Invalid month format, expected YYYY-MM or 'all'")

    conn = get_db_connection()
    try:
        if all_months:
            txs = [dict(r) for r in conn.execute("SELECT * FROM transactions ORDER BY date DESC, id DESC").fetchall()]
            budget_month = _get_vn_today().strftime("%Y-%m")
        else:
            txs = [
                dict(r)
                for r in conn.execute("SELECT * FROM transactions WHERE month = ? ORDER BY date DESC, id DESC", (month_iso,)).fetchall()
            ]
            budget_month = month_iso
        budgets = compute_budgets_for_month(conn, budget_month)
        subs = [dict(r) for r in conn.execute("SELECT * FROM subscriptions ORDER BY end_date ASC").fetchall()]
    finally:
        conn.close()

    inc = sum(float(t.get("amount") or 0) for t in txs if t.get("type") == "income" and t.get("category") != "Refund / Excluded")
    ref = sum(float(t.get("amount") or 0) for t in txs if t.get("type") == "income" and t.get("category") == "Refund / Excluded")
    raw_exp = sum(float(t.get("amount") or 0) for t in txs if t.get("type") == "expense")
    exp = max(0.0, raw_exp - ref)
    net = inc + ref - raw_exp
    s_rate = round((net / inc * 100), 1) if inc > 0 else 0.0

    wb = openpyxl.Workbook()

    # Sheet 1: Overview
    ws1 = wb.active
    ws1.title = "Overview"
    ws1.append(["Metric", "Value"])
    ws1.append(["Period", month_iso])
    ws1.append(["Total Income (VND)", round(inc)])
    ws1.append(["Total Expense (VND)", round(exp)])
    ws1.append(["Refund / Excluded (VND)", round(ref)])
    ws1.append(["Net Balance (VND)", round(net)])
    ws1.append(["Savings Rate (%)", s_rate])
    ws1.append(["Transactions Count", len(txs)])
    for row_idx in range(3, 7):
        ws1.cell(row=row_idx, column=2).number_format = "#,##0"
    _style_sheet_headers(ws1)

    # Sheet 2: Transactions
    ws2 = wb.create_sheet("Transactions")
    ws2.append(["Date", "Type", "Category", "Amount (VND)", "Description", "Ref No"])
    for t in txs:
        ws2.append([
            t.get("date", ""),
            t.get("type", ""),
            _safe_excel_cell(t.get("category", "")),
            round(float(t.get("amount") or 0)),
            _safe_excel_cell(t.get("description", "")),
            _safe_excel_cell(t.get("ref_no", "")),
        ])
    for row_idx in range(2, ws2.max_row + 1):
        ws2.cell(row=row_idx, column=4).number_format = "#,##0"
    _style_sheet_headers(ws2)

    # Sheet 3: Budgets & Subscriptions
    ws3 = wb.create_sheet("Budgets & Subscriptions")
    ws3.append(["Section", "Name / Category", "Amount / Spent (VND)", "Limit / Cycle", "Progress / End Date", "Status"])
    for b in budgets:
        ws3.append([f"Budget ({budget_month})", _safe_excel_cell(b["category"]), b["spent"], b["monthly_limit"], f"{b['pct']}%", b["status"]])
    for s in subs:
        ws3.append(["Subscription", _safe_excel_cell(s["name"]), round(float(s.get("amount") or 0)), s.get("billing_cycle", ""), s.get("end_date", ""), s.get("status", "")])
    for row_idx in range(2, ws3.max_row + 1):
        ws3.cell(row=row_idx, column=3).number_format = "#,##0"
    _style_sheet_headers(ws3)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    safe_month = re.sub(r"[^0-9A-Za-z_-]", "", month_iso) or "export"
    filename = f"lifehub_finance_{safe_month}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _safe_finite(val: float, default: float = 0.0) -> float:
    return val if math.isfinite(val) else default


def _shift_month_iso(month_iso: str, delta: int) -> str:
    yr, mo = map(int, month_iso.split("-"))
    total = yr * 12 + (mo - 1) + delta
    ny, nm = divmod(total, 12)
    return f"{ny:04d}-{nm + 1:02d}"


@router.get("/api/finance/runway")
def get_finance_runway():
    """Compute cashflow runway from ledger balance, 30-day average burn, and upcoming month subscriptions."""
    today = _get_vn_today()
    today_iso = today.isoformat()
    month_iso = today.strftime("%Y-%m")
    days_in_month = calendar.monthrange(today.year, today.month)[1]
    month_end_iso = f"{month_iso}-{days_in_month:02d}"
    remaining_days = max(0, days_in_month - today.day)
    since_30d = (today - datetime.timedelta(days=29)).isoformat()

    conn = get_db_connection()
    try:
        bal_sql = (
            "SELECT COALESCE(SUM(CASE WHEN type = 'income' THEN amount "
            "WHEN type = 'expense' THEN -amount ELSE 0 END), 0) FROM transactions"
        )
        burn_sql = (
            "SELECT COALESCE(SUM(CASE WHEN type = 'expense' THEN amount "
            "WHEN type = 'income' AND category = 'Refund / Excluded' THEN -amount ELSE 0 END), 0) "
            "FROM transactions WHERE date >= ? AND date <= ? "
            "AND id NOT IN (SELECT tx_id FROM subscription_renewals WHERE tx_id IS NOT NULL)"
        )
        subs_sql = (
            "SELECT id, name, amount, end_date, billing_cycle "
            "FROM subscriptions WHERE status = 'active' AND end_date >= ? AND end_date <= ? ORDER BY end_date ASC"
        )
        if hasattr(conn, "execute_batch_results"):
            r_bal, r_burn, sub_rows = conn.execute_batch_results([
                (bal_sql, ()),
                (burn_sql, (since_30d, today_iso)),
                (subs_sql, (today_iso, month_end_iso)),
            ])
        else:
            r_bal = conn.execute(bal_sql).fetchall()
            r_burn = conn.execute(burn_sql, (since_30d, today_iso)).fetchall()
            sub_rows = conn.execute(subs_sql, (today_iso, month_end_iso)).fetchall()

        current_balance = _safe_finite(float(r_bal[0][0] or 0)) if r_bal else 0.0
        net_spend_30d = max(0.0, _safe_finite(float(r_burn[0][0] or 0)) if r_burn else 0.0)
        avg_daily_burn = round(net_spend_30d / 30.0)

        upcoming_items: List[Dict[str, Any]] = []
        upcoming_subs_due = 0.0
        for sr in sub_rows:
            amt = max(0.0, _safe_finite(float(sr["amount"] or 0)))
            upcoming_subs_due += amt
            upcoming_items.append({
                "id": sr["id"],
                "name": sr["name"],
                "amount": round(amt),
                "end_date": sr["end_date"],
                "billing_cycle": sr["billing_cycle"],
            })

        if current_balance <= 0:
            est_days: Optional[float] = 0.0
        elif avg_daily_burn > 0:
            est_days = round(current_balance / avg_daily_burn, 1)
        else:
            est_days = None

        projected_eom = round(current_balance - (avg_daily_burn * remaining_days) - upcoming_subs_due)
        if current_balance <= 0 or projected_eom < 0 or (est_days is not None and est_days < 7.0):
            warning_level = "critical"
        elif (est_days is not None and est_days < 15.0) or (upcoming_subs_due > 0 and projected_eom < upcoming_subs_due):
            warning_level = "warning"
        else:
            warning_level = "ok"

        return {
            "today": today_iso,
            "current_balance": round(current_balance),
            "avg_daily_burn_30d": avg_daily_burn,
            "upcoming_subscriptions_due": round(upcoming_subs_due),
            "upcoming_subscriptions": upcoming_items,
            "estimated_days_remaining": est_days,
            "projected_month_end_balance": projected_eom,
            "remaining_days_in_month": remaining_days,
            "warning_level": warning_level,
        }
    finally:
        conn.close()


@router.get("/api/finance/compare")
def get_finance_compare(
    month: Optional[str] = Query(None),
    months_back: int = Query(3, ge=1, le=12),
    category: Optional[str] = Query(None),
):
    """Compare target month expenses vs previous month and trailing N-month average by category and merchant."""
    target_month = (month or "").strip() or _get_vn_today().strftime("%Y-%m")
    if not re.match(r"^\d{4}-(0[1-9]|1[0-2])$", target_month):
        raise HTTPException(status_code=400, detail="Invalid month format; expected YYYY-MM")

    cat_filter: Optional[str] = None
    if category is not None and category.strip():
        cat_clean = category.strip()
        valid_cats = {c["name"] for c in DEFAULT_CATEGORIES}
        if cat_clean not in valid_cats:
            raise HTTPException(status_code=400, detail=f"Invalid category: {cat_clean}")
        cat_filter = cat_clean

    prev_month = _shift_month_iso(target_month, -1)
    hist_months = [_shift_month_iso(target_month, -i) for i in range(1, months_back + 1)]
    all_months = [target_month] + hist_months
    placeholders = ",".join("?" for _ in all_months)

    conn = get_db_connection()
    try:
        cat_sql = (
            f"SELECT month, category, COALESCE(SUM(amount), 0) AS total "
            f"FROM transactions WHERE month IN ({placeholders}) AND type = 'expense'"
        )
        cat_params: List[Any] = list(all_months)
        if cat_filter:
            cat_sql += " AND category = ?"
            cat_params.append(cat_filter)
        cat_sql += " GROUP BY month, category"

        merch_sql = (
            "SELECT month, COALESCE(NULLIF(TRIM(description), ''), 'Other') AS merchant, "
            "COALESCE(SUM(amount), 0) AS total, COUNT(*) AS tx_count "
            "FROM transactions WHERE month IN (?, ?) AND type = 'expense'"
        )
        merch_params: List[Any] = [target_month, prev_month]
        if cat_filter:
            merch_sql += " AND category = ?"
            merch_params.append(cat_filter)
        merch_sql += " GROUP BY month, merchant"

        ref_sql = (
            f"SELECT month, COALESCE(SUM(amount), 0) AS total "
            f"FROM transactions WHERE month IN ({placeholders}) AND type = 'income' AND category = 'Refund / Excluded' "
            f"GROUP BY month"
        )

        if hasattr(conn, "execute_batch_results"):
            cat_rows, merch_rows, ref_rows = conn.execute_batch_results([
                (cat_sql, tuple(cat_params)),
                (merch_sql, tuple(merch_params)),
                (ref_sql, tuple(all_months)),
            ])
        else:
            cat_rows = conn.execute(cat_sql, cat_params).fetchall()
            merch_rows = conn.execute(merch_sql, merch_params).fetchall()
            ref_rows = conn.execute(ref_sql, all_months).fetchall()
    finally:
        conn.close()

    by_month_cat: Dict[str, Dict[str, float]] = {m: {} for m in all_months}
    all_cats = set()
    for r in cat_rows:
        m = str(r["month"])
        cat_n = str(r["category"] or "Other")
        val = _safe_finite(float(r["total"] or 0))
        by_month_cat.setdefault(m, {})[cat_n] = val
        all_cats.add(cat_n)

    ref_by_month = {str(r["month"]): _safe_finite(float(r["total"] or 0)) for r in ref_rows}

    categories_out: List[Dict[str, Any]] = []
    for cat_n in sorted(all_cats):
        curr_v = by_month_cat.get(target_month, {}).get(cat_n, 0.0)
        prev_v = by_month_cat.get(prev_month, {}).get(cat_n, 0.0)
        hist_avg = sum(by_month_cat.get(hm, {}).get(cat_n, 0.0) for hm in hist_months) / float(months_back)
        mom_diff = curr_v - prev_v
        mom_pct = round((mom_diff / prev_v) * 100.0, 1) if prev_v > 0 else None
        vs_avg_pct = round(((curr_v - hist_avg) / hist_avg) * 100.0, 1) if hist_avg > 0 else None
        categories_out.append({
            "category": cat_n,
            "current": round(curr_v),
            "previous": round(prev_v),
            "avg_prev": round(hist_avg),
            "mom_diff": round(mom_diff),
            "mom_pct": mom_pct,
            "vs_avg_pct": vs_avg_pct,
        })
    categories_out.sort(key=lambda x: -x["current"])

    curr_merch: Dict[str, Dict[str, Any]] = {}
    prev_merch: Dict[str, float] = {}
    for r in merch_rows:
        m = str(r["month"])
        merch = str(r["merchant"] or "Other")
        tot = _safe_finite(float(r["total"] or 0))
        cnt = int(r["tx_count"] or 0)
        if m == target_month:
            curr_merch[merch] = {"amount": tot, "count": cnt}
        elif m == prev_month:
            prev_merch[merch] = tot

    top_merchants = [
        {
            "merchant": merch,
            "current": round(info["amount"]),
            "previous": round(prev_merch.get(merch, 0.0)),
            "count": info["count"],
            "diff": round(info["amount"] - prev_merch.get(merch, 0.0)),
        }
        for merch, info in sorted(curr_merch.items(), key=lambda kv: -kv[1]["amount"])[:10]
    ]

    curr_gross = sum(by_month_cat.get(target_month, {}).values())
    prev_gross = sum(by_month_cat.get(prev_month, {}).values())
    avg_gross = sum(sum(by_month_cat.get(hm, {}).values()) for hm in hist_months) / float(months_back)
    curr_net = max(0.0, curr_gross - (0.0 if cat_filter else ref_by_month.get(target_month, 0.0)))
    prev_net = max(0.0, prev_gross - (0.0 if cat_filter else ref_by_month.get(prev_month, 0.0)))

    return {
        "month": target_month,
        "previous_month": prev_month,
        "months_back": months_back,
        "category_filter": cat_filter,
        "totals": {
            "current_gross": round(curr_gross),
            "previous_gross": round(prev_gross),
            "avg_prev_gross": round(avg_gross),
            "current_net": round(curr_net),
            "previous_net": round(prev_net),
            "mom_pct": round(((curr_net - prev_net) / prev_net) * 100.0, 1) if prev_net > 0 else None,
        },
        "by_category": categories_out,
        "top_merchants": top_merchants,
    }


@router.get("/api/finance/export-report")
def export_finance_report(
    month: Optional[str] = Query(None),
    format: str = Query("csv"),
):
    """Export monthly or full financial report in formula-safe CSV or printable HTML format."""
    month_iso = (month or "").strip() or _get_vn_today().strftime("%Y-%m")
    all_months = month_iso == "all"
    if not all_months and not re.match(r"^\d{4}-(0[1-9]|1[0-2])$", month_iso):
        raise HTTPException(status_code=400, detail="Invalid month format, expected YYYY-MM or 'all'")
    fmt = (format or "csv").strip().lower()
    if fmt not in ("csv", "html"):
        raise HTTPException(status_code=400, detail="Invalid format; expected csv or html")

    conn = get_db_connection()
    try:
        if all_months:
            txs = [dict(r) for r in conn.execute("SELECT * FROM transactions ORDER BY date DESC, id DESC").fetchall()]
            budget_month = _get_vn_today().strftime("%Y-%m")
        else:
            txs = [
                dict(r)
                for r in conn.execute("SELECT * FROM transactions WHERE month = ? ORDER BY date DESC, id DESC", (month_iso,)).fetchall()
            ]
            budget_month = month_iso
        budgets = compute_budgets_for_month(conn, budget_month)
    finally:
        conn.close()

    inc = sum(_safe_finite(float(t.get("amount") or 0)) for t in txs if t.get("type") == "income" and t.get("category") != "Refund / Excluded")
    ref = sum(_safe_finite(float(t.get("amount") or 0)) for t in txs if t.get("type") == "income" and t.get("category") == "Refund / Excluded")
    raw_exp = sum(_safe_finite(float(t.get("amount") or 0)) for t in txs if t.get("type") == "expense")
    exp = max(0.0, raw_exp - ref)
    net = inc + ref - raw_exp
    safe_month = re.sub(r"[^0-9A-Za-z_-]", "", month_iso) or "export"

    if fmt == "csv":
        s_buf = io.StringIO()
        writer = csv.writer(s_buf)
        writer.writerow(["Date", "Type", "Category", "Amount_VND", "Description", "Note", "Ref_No"])
        for t in txs:
            writer.writerow([
                _safe_excel_cell(str(t.get("date") or "")),
                _safe_excel_cell(str(t.get("type") or "")),
                _safe_excel_cell(str(t.get("category") or "")),
                round(_safe_finite(float(t.get("amount") or 0))),
                _safe_excel_cell(str(t.get("description") or "")),
                _safe_excel_cell(str(t.get("note") or "")),
                _safe_excel_cell(str(t.get("ref_no") or "")),
            ])
        csv_bytes = ("\ufeff" + s_buf.getvalue()).encode("utf-8")
        return StreamingResponse(
            io.BytesIO(csv_bytes),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="lifehub_report_{safe_month}.csv"'},
        )

    rows_html = "\n".join(
        f"<tr><td>{html.escape(str(t.get('date') or ''))}</td>"
        f"<td>{html.escape(str(t.get('type') or ''))}</td>"
        f"<td>{html.escape(str(t.get('category') or ''))}</td>"
        f"<td style='text-align:right'>{round(_safe_finite(float(t.get('amount') or 0))):,} đ</td>"
        f"<td>{html.escape(str(t.get('description') or ''))}</td></tr>"
        for t in txs[:500]
    )
    budget_html = "\n".join(
        f"<tr><td>{html.escape(str(b['category']))}</td>"
        f"<td style='text-align:right'>{b['spent']:,} đ</td>"
        f"<td style='text-align:right'>{b['monthly_limit']:,} đ</td>"
        f"<td style='text-align:right'>{b['pct']}%</td></tr>"
        for b in budgets if b["monthly_limit"] > 0
    )
    trunc_note_html = (
        f"<p style='font-size:12px;color:#78716c;margin:-6px 0 12px;'>"
        f"Hiển thị 500 / {len(txs):,} giao dịch gần nhất (xuất CSV/Excel để xem toàn bộ).</p>"
        if len(txs) > 500
        else ""
    )
    html_doc = f"""<!doctype html>
<html lang="vi">
<head>
<meta charset="utf-8" />
<title>Life Hub Finance Report - {html.escape(month_iso)}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; color: #1c1917; max-width: 920px; margin: 32px auto; padding: 0 20px; }}
  h1, h2 {{ margin: 0 0 12px; }}
  .summary {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin: 16px 0 24px; }}
  .card {{ border: 1px solid #e7e5e4; border-radius: 10px; padding: 12px; background: #fafaf9; }}
  .lbl {{ font-size: 12px; color: #78716c; }}
  .val {{ font-size: 18px; font-weight: 700; margin-top: 4px; font-variant-numeric: tabular-nums; }}
  table {{ width: 100%; border-collapse: collapse; margin-bottom: 24px; font-size: 13px; }}
  th, td {{ border-bottom: 1px solid #e7e5e4; padding: 8px 6px; text-align: left; }}
  th {{ background: #f5f5f4; font-weight: 600; }}
  @media print {{ body {{ margin: 0; }} .no-print {{ display: none; }} }}
</style>
</head>
<body>
  <div style="display:flex;justify-content:space-between;align-items:center;">
    <h1>Báo cáo Tài chính Life Hub ({html.escape(month_iso)})</h1>
    <button class="no-print" onclick="window.print()">In / Lưu PDF</button>
  </div>
  <div class="summary">
    <div class="card"><div class="lbl">Thu nhập</div><div class="val">{round(inc):,} đ</div></div>
    <div class="card"><div class="lbl">Chi tiêu ròng</div><div class="val">{round(exp):,} đ</div></div>
    <div class="card"><div class="lbl">Hoàn tiền</div><div class="val">{round(ref):,} đ</div></div>
    <div class="card"><div class="lbl">Cân đối</div><div class="val">{round(net):,} đ</div></div>
  </div>
  <h2>Ngân sách ({html.escape(budget_month)})</h2>
  <table><thead><tr><th>Danh mục</th><th style="text-align:right">Đã chi</th><th style="text-align:right">Hạn mức</th><th style="text-align:right">Tiến độ</th></tr></thead><tbody>{budget_html}</tbody></table>
  <h2>Giao dịch ({len(txs)})</h2>
  {trunc_note_html}
  <table><thead><tr><th>Ngày</th><th>Loại</th><th>Danh mục</th><th style="text-align:right">Số tiền</th><th>Mô tả</th></tr></thead><tbody>{rows_html}</tbody></table>
</body>
</html>"""
    return HTMLResponse(content=html_doc)
