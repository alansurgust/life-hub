import datetime
import io
import math
import re
from typing import Any, Optional

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.database import get_db_connection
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
