from __future__ import annotations

import asyncio
import calendar
import datetime
import json
import logging
import math
import re
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.database import DEFAULT_CATEGORIES, get_db_connection

logger = logging.getLogger("life_hub.budgets")
router = APIRouter()

VN_TZ = datetime.timezone(datetime.timedelta(hours=7))


def _get_vn_today() -> datetime.date:
    return datetime.datetime.now(VN_TZ).date()


class BudgetUpdatePayload(BaseModel):
    monthly_limit: float


def _month_pace_window(month_iso: str) -> Tuple[int, int, float]:
    """Return (days_elapsed, days_in_month, expected_ratio) handling past, current, and future months."""
    today = _get_vn_today()
    if not re.match(r"^\d{4}-(0[1-9]|1[0-2])$", month_iso):
        return 1, 30, 1.0
    yr, mo = map(int, month_iso.split("-"))
    days_in_month = calendar.monthrange(yr, mo)[1]
    curr_month = today.strftime("%Y-%m")
    if month_iso == curr_month:
        days_elapsed = max(1, today.day)
    elif month_iso < curr_month:
        days_elapsed = days_in_month
    else:
        days_elapsed = 0
    expected_ratio = (days_elapsed / float(days_in_month)) if days_in_month > 0 else 0.0
    return days_elapsed, days_in_month, expected_ratio


def compute_category_burn_status(conn, month_str: str, category: str) -> Dict[str, Any]:
    """Compute month spend vs prorated day-of-month pace for a single expense category."""
    target_month = (month_str or "").strip() or _get_vn_today().strftime("%Y-%m")
    if not re.match(r"^\d{4}-(0[1-9]|1[0-2])$", target_month):
        raise ValueError("Invalid month format; expected YYYY-MM")
    cat_name = (category or "").strip()
    days_elapsed, days_in_month, expected_ratio = _month_pace_window(target_month)

    lim_row = conn.execute(
        "SELECT monthly_limit FROM category_budgets WHERE category = ?",
        (cat_name,),
    ).fetchone()
    spent_row = conn.execute(
        "SELECT COALESCE(SUM(amount), 0) AS spent FROM transactions WHERE month = ? AND type = 'expense' AND category = ?",
        (target_month, cat_name),
    ).fetchone()

    limit_val = float(lim_row["monthly_limit"] or 0) if lim_row else 0.0
    spent_val = float(spent_row["spent"] or 0) if spent_row else 0.0
    pct = round((spent_val / limit_val) * 100.0, 1) if limit_val > 0 else 0.0
    expected_pct = round(expected_ratio * 100.0, 1)
    pace_ratio = round(pct / expected_pct, 2) if (limit_val > 0 and expected_pct > 0) else 0.0
    is_over_pace = bool(limit_val > 0 and days_elapsed > 0 and pace_ratio > 1.2 and pct >= 30.0)

    return {
        "month": target_month,
        "category": cat_name,
        "monthly_limit": round(limit_val),
        "spent": round(spent_val),
        "remaining": round(max(0.0, limit_val - spent_val)) if limit_val > 0 else 0,
        "pct": pct,
        "expected_pct": expected_pct,
        "pace_ratio": pace_ratio,
        "is_over_pace": is_over_pace,
        "days_elapsed": days_elapsed,
        "days_in_month": days_in_month,
    }


def _compute_budgets_and_spent(conn, month_iso: str) -> Tuple[List[Dict[str, Any]], Dict[str, float]]:
    c = conn.cursor()
    c.execute("SELECT category, monthly_limit FROM category_budgets")
    limits_map = {r["category"]: float(r["monthly_limit"] or 0) for r in c.fetchall()}

    c.execute(
        """
        SELECT category, COALESCE(SUM(amount), 0) AS spent
        FROM transactions
        WHERE month = ? AND type = 'expense'
        GROUP BY category
        """,
        (month_iso,),
    )
    spent_map = {r["category"]: float(r["spent"] or 0) for r in c.fetchall()}

    days_elapsed, _, expected_ratio = _month_pace_window(month_iso)
    expected_pct = expected_ratio * 100.0

    expense_cats = [cat for cat in DEFAULT_CATEGORIES if cat["type"] == "expense"]
    items: List[Dict[str, Any]] = []
    for cat in expense_cats:
        name = cat["name"]
        limit_val = limits_map.get(name, 0.0)
        spent_val = spent_map.get(name, 0.0)
        pct = round((spent_val / limit_val) * 100.0, 1) if limit_val > 0 else 0.0
        remaining = max(0.0, limit_val - spent_val) if limit_val > 0 else 0.0
        pace_ratio = round(pct / expected_pct, 2) if (limit_val > 0 and expected_pct > 0) else 0.0
        is_over_pace = bool(limit_val > 0 and days_elapsed > 0 and pace_ratio > 1.2 and pct >= 30.0)
        if limit_val <= 0:
            status = "unset"
        elif pct >= 100.0:
            status = "exceeded"
        elif pct >= 80.0:
            status = "warning"
        else:
            status = "ok"
        items.append({
            "category": name,
            "color": cat["color"],
            "icon": cat["icon"],
            "monthly_limit": round(limit_val),
            "spent": round(spent_val),
            "remaining": round(remaining),
            "pct": pct,
            "pace_ratio": pace_ratio,
            "is_over_pace": is_over_pace,
            "status": status,
        })
    return items, spent_map


def compute_budgets_for_month(conn, month_iso: str) -> List[Dict[str, Any]]:
    items, _ = _compute_budgets_and_spent(conn, month_iso)
    return items


def _compute_month_spend_totals(conn, month_iso: str, items: List[Dict[str, Any]], spent_map: Optional[Dict[str, float]] = None) -> Dict[str, int]:
    c = conn.cursor()
    if spent_map is not None:
        gross_spent = float(sum(spent_map.values()))
    else:
        gross_spent = float(
            c.execute(
                "SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE month = ? AND type = 'expense'",
                (month_iso,),
            ).fetchone()[0]
            or 0
        )
    refund_amount = float(
        c.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE month = ? AND type = 'income' AND category = 'Refund / Excluded'",
            (month_iso,),
        ).fetchone()[0]
        or 0
    )
    net_spent = max(0.0, gross_spent - refund_amount)
    budgeted_spent = sum(int(x["spent"]) for x in items if x["monthly_limit"] > 0)
    unbudgeted_spent = max(0, round(gross_spent) - budgeted_spent)
    return {
        "gross_spent": round(gross_spent),
        "refund_amount": round(refund_amount),
        "net_spent": round(net_spent),
        "budgeted_spent": budgeted_spent,
        "unbudgeted_spent": unbudgeted_spent,
    }


@router.get("/api/budgets")
def get_budgets(month: Optional[str] = Query(None)):
    month_iso = (month or "").strip() or _get_vn_today().strftime("%Y-%m")
    if not re.match(r"^\d{4}-(0[1-9]|1[0-2])$", month_iso):
        raise HTTPException(status_code=400, detail="Invalid month format; expected YYYY-MM")
    conn = get_db_connection()
    try:
        items, spent_map = _compute_budgets_and_spent(conn, month_iso)
        totals = _compute_month_spend_totals(conn, month_iso, items, spent_map=spent_map)
        total_limit = sum(x["monthly_limit"] for x in items if x["monthly_limit"] > 0)
        return {
            "month": month_iso,
            "items": items,
            "summary": {
                "total_limit": total_limit,
                "total_spent": totals["budgeted_spent"],
                "gross_spent": totals["gross_spent"],
                "refund_amount": totals["refund_amount"],
                "net_spent": totals["net_spent"],
                "unbudgeted_spent": totals["unbudgeted_spent"],
                "over_count": sum(1 for x in items if x["status"] == "exceeded"),
                "warning_count": sum(1 for x in items if x["status"] == "warning"),
            },
        }
    finally:
        conn.close()


@router.put("/api/budgets/{category}")
def upsert_budget(category: str, payload: BudgetUpdatePayload):
    cat_name = category.strip()
    valid_expense = {cat["name"] for cat in DEFAULT_CATEGORIES if cat["type"] == "expense"}
    if cat_name not in valid_expense:
        raise HTTPException(status_code=400, detail=f"Invalid expense category: {cat_name}")

    limit_val = float(payload.monthly_limit or 0)
    if not math.isfinite(limit_val) or limit_val < 0:
        raise HTTPException(status_code=400, detail="monthly_limit must be a finite non-negative number")
    conn = get_db_connection()
    try:
        c = conn.cursor()
        if limit_val <= 0:
            c.execute("DELETE FROM category_budgets WHERE category = ?", (cat_name,))
        else:
            c.execute(
                """
                INSERT INTO category_budgets (category, monthly_limit, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(category) DO UPDATE SET
                    monthly_limit = excluded.monthly_limit,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (cat_name, limit_val),
            )
        conn.commit()
    finally:
        conn.close()

    from app.main import sync_manager
    sync_manager.broadcast({
        "event": "data_changed",
        "tab": "finance",
        "action": "budget_update",
        "timestamp": datetime.datetime.now(VN_TZ).isoformat(),
    })
    return {"status": "success", "category": cat_name, "monthly_limit": round(max(0.0, limit_val))}


async def check_and_send_budget_alerts(month_iso: Optional[str] = None) -> int:
    from app.ai.telegram_bot import _get_allowed_chat_ids, _get_bot_token, send_telegram_message

    token = _get_bot_token()
    allowed = _get_allowed_chat_ids()
    if not token or not allowed:
        return 0

    target_month = (month_iso or "").strip() or _get_vn_today().strftime("%Y-%m")

    # Phase 1: read budgets & notified state off the event loop
    def _read_budgets_state() -> Tuple[List[Dict[str, Any]], List[str]]:
        conn = get_db_connection()
        try:
            computed = compute_budgets_for_month(conn, target_month)
            c = conn.cursor()
            row = c.execute("SELECT value FROM settings WHERE key = 'tg_notified_budgets'").fetchone()
            try:
                n_list: List[str] = json.loads(row["value"]) if (row and row["value"]) else []
            except Exception:
                n_list = []
            return computed, n_list
        finally:
            conn.close()

    items, notified_list = await asyncio.to_thread(_read_budgets_state)

    notified_set = set(notified_list)
    pending_alerts: List[Tuple[str, str]] = []
    for item in items:
        if item["monthly_limit"] <= 0:
            continue
        pct = item["pct"]
        level = 100 if pct >= 100.0 else (80 if pct >= 80.0 else 0)
        if level == 0:
            continue
        alert_key = f"{target_month}||{item['category']}||{level}"
        if alert_key in notified_set:
            continue

        if level == 100:
            header = f"🚨 Vượt ngân sách tháng {target_month}:"
        else:
            header = f"⚠️ Cảnh báo ngân sách tháng {target_month} (đạt {pct:.0f}%):"

        msg_text = "\n".join([
            header,
            f"• Danh mục: {item['category']}",
            f"• Đã chi: {item['spent']:,} / {item['monthly_limit']:,} VND ({pct:.1f}%)",
        ])
        pending_alerts.append((alert_key, msg_text))

    if not pending_alerts:
        return 0

    # Phase 2: send alerts over network with no DB connection held open
    sent_count = 0
    for alert_key, msg_text in pending_alerts:
        delivered = False
        for cid in allowed:
            if await send_telegram_message(cid, msg_text):
                delivered = True
        if delivered:
            notified_set.add(alert_key)
            notified_list.append(alert_key)
            sent_count += 1

    # Phase 3: persist notified keys off the event loop
    if sent_count > 0:
        trimmed = notified_list[-200:]

        def _save_notified_budgets() -> None:
            conn2 = get_db_connection()
            try:
                conn2.execute(
                    "INSERT INTO settings (key, value) VALUES ('tg_notified_budgets', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (json.dumps(trimmed),),
                )
                conn2.commit()
            finally:
                conn2.close()

        await asyncio.to_thread(_save_notified_budgets)
    return sent_count


def compute_monthly_forecast(conn, month_iso: Optional[str] = None) -> Dict[str, Any]:
    """Compute daily burn-rate, end-of-month projected expense, and >=80% budget warnings."""
    today = _get_vn_today()
    target_month = (month_iso or "").strip() or today.strftime("%Y-%m")
    if not re.match(r"^\d{4}-(0[1-9]|1[0-2])$", target_month):
        raise HTTPException(status_code=400, detail="Invalid month format; expected YYYY-MM")
    yr, mo = map(int, target_month.split("-"))
    days_in_month = calendar.monthrange(yr, mo)[1]
    if target_month == today.strftime("%Y-%m"):
        days_elapsed = max(1, today.day)
    else:
        days_elapsed = days_in_month

    budgets, spent_map = _compute_budgets_and_spent(conn, target_month)
    totals = _compute_month_spend_totals(conn, target_month, budgets, spent_map=spent_map)
    net_spent = float(totals["net_spent"])
    daily_burn = net_spent / days_elapsed
    projected_expense = round(daily_burn * days_in_month)

    set_budgets = [b for b in budgets if b["monthly_limit"] > 0]
    total_budget = sum(b["monthly_limit"] for b in set_budgets)
    warnings = [
        {"category": b["category"], "pct": b["pct"], "spent": b["spent"], "limit": b["monthly_limit"], "status": b["status"]}
        for b in set_budgets
        if b["pct"] >= 80.0
    ]
    return {
        "month": target_month,
        "days_elapsed": days_elapsed,
        "days_in_month": days_in_month,
        "gross_spent": totals["gross_spent"],
        "refund_amount": totals["refund_amount"],
        "net_spent": totals["net_spent"],
        "unbudgeted_spent": totals["unbudgeted_spent"],
        "daily_burn_rate": round(daily_burn),
        "projected_expense": projected_expense,
        "total_budget": total_budget,
        "projected_diff": (total_budget - projected_expense) if total_budget > 0 else None,
        "warning_categories": warnings,
    }


@router.get("/api/budgets/forecast")
def get_budget_forecast(month: Optional[str] = Query(None)):
    conn = get_db_connection()
    try:
        return compute_monthly_forecast(conn, month)
    finally:
        conn.close()
