import datetime
import json
import logging
from typing import Any, Dict, List, Optional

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


def compute_budgets_for_month(conn, month_iso: str) -> List[Dict[str, Any]]:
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

    expense_cats = [cat for cat in DEFAULT_CATEGORIES if cat["type"] == "expense"]
    items: List[Dict[str, Any]] = []
    for cat in expense_cats:
        name = cat["name"]
        limit_val = limits_map.get(name, 0.0)
        spent_val = spent_map.get(name, 0.0)
        pct = round((spent_val / limit_val) * 100.0, 1) if limit_val > 0 else 0.0
        remaining = max(0.0, limit_val - spent_val) if limit_val > 0 else 0.0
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
            "status": status,
        })
    return items


@router.get("/api/budgets")
def get_budgets(month: Optional[str] = Query(None)):
    month_iso = (month or "").strip() or _get_vn_today().strftime("%Y-%m")
    conn = get_db_connection()
    try:
        items = compute_budgets_for_month(conn, month_iso)
        total_limit = sum(x["monthly_limit"] for x in items if x["monthly_limit"] > 0)
        total_spent = sum(x["spent"] for x in items if x["monthly_limit"] > 0)
        return {
            "month": month_iso,
            "items": items,
            "summary": {
                "total_limit": total_limit,
                "total_spent": total_spent,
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
        "timestamp": datetime.datetime.now().isoformat(),
    })
    return {"status": "success", "category": cat_name, "monthly_limit": round(max(0.0, limit_val))}


async def check_and_send_budget_alerts(month_iso: Optional[str] = None) -> int:
    from app.ai.telegram_bot import _get_allowed_chat_ids, _get_bot_token, send_telegram_message

    token = _get_bot_token()
    allowed = _get_allowed_chat_ids()
    if not token or not allowed:
        return 0

    target_month = (month_iso or "").strip() or _get_vn_today().strftime("%Y-%m")
    conn = get_db_connection()
    try:
        items = compute_budgets_for_month(conn, target_month)
        c = conn.cursor()
        row = c.execute("SELECT value FROM settings WHERE key = 'tg_notified_budgets'").fetchone()
        try:
            notified_list: List[str] = json.loads(row["value"]) if (row and row["value"]) else []
        except Exception:
            notified_list = []
        notified_set = set(notified_list)

        sent_count = 0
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

            delivered = False
            for cid in allowed:
                if await send_telegram_message(cid, msg_text):
                    delivered = True
            if delivered:
                notified_set.add(alert_key)
                notified_list.append(alert_key)
                sent_count += 1

        if sent_count > 0:
            trimmed = notified_list[-200:]
            c.execute(
                "INSERT INTO settings (key, value) VALUES ('tg_notified_budgets', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (json.dumps(trimmed),),
            )
            conn.commit()
        return sent_count
    finally:
        conn.close()
