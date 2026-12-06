import calendar
import datetime
import re
from typing import Any, Dict, List

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.database import get_db_connection

router = APIRouter()
VN_TZ = datetime.timezone(datetime.timedelta(hours=7))


def _get_vn_today() -> datetime.date:
    return datetime.datetime.now(VN_TZ).date()


class SubscriptionPayload(BaseModel):
    name: str
    amount: float
    billing_cycle: str = "monthly"
    start_date: str
    end_date: str
    category: str = "Bills & Utilities"
    status: str = "active"
    notes: str = ""


def _advance_cycle_date(start_dt: datetime.date, cycle: str) -> datetime.date:
    cyc = (cycle or "monthly").strip().lower()
    if cyc == "yearly":
        try:
            return start_dt.replace(year=start_dt.year + 1)
        except ValueError:
            return start_dt.replace(year=start_dt.year + 1, day=28)
    if cyc == "quarterly":
        return start_dt + datetime.timedelta(days=90)
    if cyc == "weekly":
        return start_dt + datetime.timedelta(days=7)
    # monthly: +1 calendar month clamped to month end
    next_month = start_dt.month + 1
    next_year = start_dt.year
    if next_month > 12:
        next_month = 1
        next_year += 1
    max_day = calendar.monthrange(next_year, next_month)[1]
    return datetime.date(next_year, next_month, min(start_dt.day, max_day))


def _sub_tokens(name: str) -> List[str]:
    stop = {"pro", "plan", "acc", "account", "starter", "premium", "student", "domain", "days", "monthly", "yearly"}
    tokens = re.findall(r"[a-z0-9]{3,}", (name or "").lower())
    return [t for t in tokens if t not in stop and not t.isdigit()]


def auto_match_and_renew_subscriptions(conn, inserted_txs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Match newly inserted SePay expense transactions against active subscriptions and advance renewal dates."""
    if not inserted_txs:
        return []
    c = conn.cursor()
    subs = [dict(r) for r in c.execute("SELECT * FROM subscriptions WHERE status = 'active'").fetchall()]
    if not subs:
        return []

    renewed: List[Dict[str, Any]] = []
    for tx in inserted_txs:
        if (tx.get("type") or "").lower() != "expense":
            continue
        tx_amt = float(tx.get("amount") or 0)
        tx_date_str = str(tx.get("date") or "")[:10]
        try:
            tx_dt = datetime.date.fromisoformat(tx_date_str)
        except Exception:
            continue
        tx_desc = f"{tx.get('description') or ''} {tx.get('raw_description') or ''}".lower()

        for sub in subs:
            if str(sub.get("start_date") or "")[:10] == tx_date_str:
                continue
            sub_amt = float(sub.get("amount") or 0)
            if sub_amt <= 0:
                continue
            try:
                sub_end_dt = datetime.date.fromisoformat(str(sub.get("end_date") or "")[:10])
            except Exception:
                continue

            tokens = _sub_tokens(sub.get("name") or "")
            token_hit = any(tok in tx_desc for tok in tokens)
            amt_diff = abs(tx_amt - sub_amt)
            date_near = abs((tx_dt - sub_end_dt).days) <= 5

            matched = (token_hit and amt_diff <= max(2000.0, sub_amt * 0.15)) or (
                date_near and amt_diff <= max(1000.0, sub_amt * 0.03)
            )
            if not matched:
                continue

            new_end_dt = _advance_cycle_date(tx_dt, sub.get("billing_cycle") or "monthly")
            new_end_iso = new_end_dt.isoformat()
            c.execute(
                """
                UPDATE subscriptions
                SET start_date = ?, end_date = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (tx_date_str, new_end_iso, sub["id"]),
            )
            sub["start_date"] = tx_date_str
            sub["end_date"] = new_end_iso
            renewed.append({
                "id": sub["id"],
                "name": sub["name"],
                "amount": sub_amt,
                "start_date": tx_date_str,
                "end_date": new_end_iso,
            })
            break

    if renewed:
        conn.commit()
    return renewed


@router.get("/api/subscriptions")
def get_subscriptions():
    conn = get_db_connection()
    c = conn.cursor()
    c.execute("SELECT * FROM subscriptions ORDER BY end_date ASC, id DESC")
    items = [dict(r) for r in c.fetchall()]
    conn.close()

    today = _get_vn_today()
    active_items = [x for x in items if (x.get("status") or "active") == "active"]
    monthly_cost = 0.0
    expiring_soon = 0
    for x in active_items:
        amt = float(x.get("amount") or 0)
        cyc = (x.get("billing_cycle") or "monthly").lower()
        if cyc == "yearly":
            monthly_cost += amt / 12.0
        elif cyc == "quarterly":
            monthly_cost += amt / 3.0
        elif cyc == "weekly":
            monthly_cost += amt * 4.33
        else:
            monthly_cost += amt
        try:
            ed = datetime.date.fromisoformat(str(x.get("end_date") or "")[:10])
            if (ed - today).days <= 7:
                expiring_soon += 1
        except Exception:
            pass

    return {
        "items": items,
        "summary": {
            "active_count": len(active_items),
            "monthly_cost": round(monthly_cost),
            "yearly_cost": round(monthly_cost * 12),
            "expiring_soon": expiring_soon,
        },
    }


@router.post("/api/subscriptions")
def create_subscription(payload: SubscriptionPayload):
    conn = get_db_connection()
    c = conn.cursor()
    uid = f"{payload.name.strip()}||{payload.start_date.strip()}"
    c.execute("DELETE FROM deleted_records WHERE table_name = 'subscriptions' AND record_uid = ?", (uid,))
    c.execute(
        """
        INSERT INTO subscriptions (name, amount, billing_cycle, start_date, end_date, category, status, notes, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        """,
        (
            payload.name.strip(),
            float(payload.amount),
            payload.billing_cycle.strip() or "monthly",
            payload.start_date.strip(),
            payload.end_date.strip(),
            payload.category.strip() or "Bills & Utilities",
            payload.status.strip() or "active",
            payload.notes.strip(),
        ),
    )
    new_id = c.lastrowid
    conn.commit()
    row = dict(c.execute("SELECT * FROM subscriptions WHERE id = ?", (new_id,)).fetchone())
    conn.close()
    from app.main import sync_manager
    sync_manager.broadcast({"event": "data_changed", "tab": "subscriptions", "action": "create", "id": new_id, "timestamp": datetime.datetime.now().isoformat()})
    return {"status": "success", "item": row}


@router.put("/api/subscriptions/{sub_id}")
def update_subscription(sub_id: int, payload: SubscriptionPayload):
    conn = get_db_connection()
    c = conn.cursor()
    c.execute("SELECT id FROM subscriptions WHERE id = ?", (sub_id,))
    if not c.fetchone():
        conn.close()
        raise HTTPException(status_code=404, detail="Subscription not found")
    c.execute(
        """
        UPDATE subscriptions SET
            name = ?, amount = ?, billing_cycle = ?, start_date = ?, end_date = ?,
            category = ?, status = ?, notes = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (
            payload.name.strip(),
            float(payload.amount),
            payload.billing_cycle.strip() or "monthly",
            payload.start_date.strip(),
            payload.end_date.strip(),
            payload.category.strip() or "Bills & Utilities",
            payload.status.strip() or "active",
            payload.notes.strip(),
            sub_id,
        ),
    )
    conn.commit()
    row = dict(c.execute("SELECT * FROM subscriptions WHERE id = ?", (sub_id,)).fetchone())
    conn.close()
    from app.main import sync_manager
    sync_manager.broadcast({"event": "data_changed", "tab": "subscriptions", "action": "update", "id": sub_id, "timestamp": datetime.datetime.now().isoformat()})
    return {"status": "success", "item": row}


@router.delete("/api/subscriptions/{sub_id}")
def delete_subscription(sub_id: int):
    conn = get_db_connection()
    c = conn.cursor()
    row = c.execute("SELECT name, start_date FROM subscriptions WHERE id = ?", (sub_id,)).fetchone()
    if row:
        uid = f"{row['name']}||{row['start_date']}"
        c.execute("INSERT OR REPLACE INTO deleted_records (table_name, record_uid) VALUES ('subscriptions', ?)", (uid,))
        c.execute("DELETE FROM subscriptions WHERE id = ?", (sub_id,))
    conn.commit()
    conn.close()
    from app.main import sync_manager
    sync_manager.broadcast({"event": "data_changed", "tab": "subscriptions", "action": "delete", "id": sub_id, "timestamp": datetime.datetime.now().isoformat()})
    return {"status": "success"}
