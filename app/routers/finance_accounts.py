from __future__ import annotations

import asyncio
import base64
import datetime
import json
import logging
import os
from typing import Any, Dict, List, Optional

import httpx
from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field

import app.database as _db
from app.config import invalidate_setting_cache
from app.crypto_utils import rotate_encrypted_secrets

router = APIRouter()
logger = logging.getLogger("life_hub.finance_accounts")
VN_TZ = datetime.timezone(datetime.timedelta(hours=7))

_ORIG_GET_DB_CONNECTION = _db.get_db_connection
get_db_connection = _db.get_db_connection

MAX_RECEIPT_BYTES = 5 * 1024 * 1024  # 5 MB
_ALLOWED_RECEIPT_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".pdf"}
_ALLOWED_RECEIPT_MIMES = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "application/pdf": ".pdf",
}

_FALLBACK_FX_RATES: Dict[str, float] = {
    "VND": 1.0,
    "USD": 25450.0,
    "EUR": 27500.0,
    "GBP": 32200.0,
    "JPY": 168.0,
    "SGD": 18900.0,
}


def _open_conn():
    if get_db_connection is not _ORIG_GET_DB_CONNECTION:
        return get_db_connection()
    return _db.get_db_connection()


def _now_vn_str() -> str:
    return datetime.datetime.now(VN_TZ).strftime("%Y-%m-%d %H:%M:%S")


def _today_vn_str() -> str:
    return datetime.datetime.now(VN_TZ).strftime("%Y-%m-%d")


def _rows_to_dicts(cursor: Any, rows: List[Any]) -> List[Dict[str, Any]]:
    cols = [d[0] for d in (cursor.description or ())]
    out: List[Dict[str, Any]] = []
    for r in rows:
        if isinstance(r, dict):
            out.append(dict(r))
        elif cols:
            out.append({cols[i]: r[i] for i in range(len(cols))})
        else:
            out.append(dict(r))
    return out


class AccountPayload(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    type: str = Field(default="bank", max_length=32)
    currency: str = Field(default="VND", max_length=10)
    balance: float = 0.0
    is_default: bool = False


class AccountUpdatePayload(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    type: Optional[str] = Field(default=None, max_length=32)
    currency: Optional[str] = Field(default=None, max_length=10)
    balance: Optional[float] = None
    is_default: Optional[bool] = None


class SavingsGoalPayload(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    target_amount: float = Field(default=0.0, ge=0.0)
    current_amount: float = Field(default=0.0, ge=0.0)
    deadline: str = ""
    account_id: Optional[int] = None
    status: str = "active"


class SavingsGoalUpdatePayload(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    target_amount: Optional[float] = Field(default=None, ge=0.0)
    current_amount: Optional[float] = Field(default=None, ge=0.0)
    add_amount: Optional[float] = None
    deadline: Optional[str] = None
    account_id: Optional[int] = None
    status: Optional[str] = None


class AuditLedgerPayload(BaseModel):
    bank_balance: Optional[float] = None
    note: str = ""


class PushSubscribePayload(BaseModel):
    endpoint: str = Field(..., min_length=1)
    p256dh: str = ""
    auth: str = ""
    keys: Optional[Dict[str, str]] = None
    user_agent: str = ""


class SubtaskPayload(BaseModel):
    title: str = Field(..., min_length=1, max_length=300)
    done: bool = False
    sort_order: int = 0


class SubtaskUpdatePayload(BaseModel):
    id: Optional[int] = None
    title: Optional[str] = Field(default=None, min_length=1, max_length=300)
    done: Optional[bool] = None
    sort_order: Optional[int] = None


class FocusSessionPayload(BaseModel):
    todo_id: Optional[int] = None
    duration_minutes: int = Field(default=25, ge=1, le=240)
    mode: str = Field(default="focus", max_length=24)
    status: str = Field(default="completed", max_length=24)


class RotateSecretsPayload(BaseModel):
    old_key: Optional[str] = None
    new_key: Optional[str] = None
    target_keys: Optional[List[str]] = None


# ---------------------------------------------------------------------------
# #15 Accounts CRUD
# ---------------------------------------------------------------------------


@router.get("/api/accounts")
def list_accounts():
    conn = _open_conn()
    try:
        cur = conn.cursor()
        rows = cur.execute(
            "SELECT id, name, type, currency, balance, is_default, updated_at "
            "FROM accounts ORDER BY is_default DESC, id ASC"
        ).fetchall()
        accounts = _rows_to_dicts(cur, rows)
        fx_map = dict(_FALLBACK_FX_RATES)
        try:
            fx_rows = cur.execute("SELECT currency, rate_to_vnd FROM fx_rates").fetchall()
            for r in fx_rows:
                code = str(r[0] or "").upper()
                rate = float(r[1] or 0)
                if code and rate > 0:
                    fx_map[code] = rate
        except Exception:
            pass
        balances_by_currency: Dict[str, float] = {}
        total_balance_vnd = 0.0
        for a in accounts:
            cur_code = str(a.get("currency") or "VND").strip().upper() or "VND"
            bal = float(a.get("balance") or 0)
            balances_by_currency[cur_code] = round(balances_by_currency.get(cur_code, 0.0) + bal, 2)
            rate = fx_map.get(cur_code, 1.0)
            total_balance_vnd += bal * rate
        return {
            "status": "ok",
            "accounts": accounts,
            "total_balance": round(total_balance_vnd, 2),
            "balances_by_currency": balances_by_currency,
        }
    finally:
        conn.close()


@router.post("/api/accounts")
def create_account(payload: AccountPayload):
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Account name is required")
    acc_type = (payload.type or "bank").strip().lower()
    currency = (payload.currency or "VND").strip().upper()
    now_str = _now_vn_str()
    conn = _open_conn()
    try:
        cur = conn.cursor()
        existing = cur.execute("SELECT id FROM accounts WHERE LOWER(name) = LOWER(?)", (name,)).fetchone()
        if existing:
            raise HTTPException(status_code=409, detail="Account name already exists")
        if payload.is_default:
            cur.execute("UPDATE accounts SET is_default = 0")
        cur.execute(
            """
            INSERT INTO accounts (name, type, currency, balance, is_default, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (name, acc_type, currency, float(payload.balance), 1 if payload.is_default else 0, now_str),
        )
        new_id = cur.lastrowid
        conn.commit()
        row = cur.execute(
            "SELECT id, name, type, currency, balance, is_default, updated_at FROM accounts WHERE id = ?",
            (new_id,),
        ).fetchone()
        account = _rows_to_dicts(cur, [row])[0] if row else {"id": new_id, "name": name}
        return {"status": "ok", "account": account}
    finally:
        conn.close()


@router.put("/api/accounts/{account_id}")
def update_account(account_id: int, payload: AccountUpdatePayload):
    conn = _open_conn()
    try:
        cur = conn.cursor()
        row = cur.execute("SELECT id FROM accounts WHERE id = ?", (account_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Account not found")

        updates: List[str] = []
        params: List[Any] = []
        if payload.name is not None:
            clean_name = payload.name.strip()
            if not clean_name:
                raise HTTPException(status_code=400, detail="Account name cannot be empty")
            dup = cur.execute(
                "SELECT id FROM accounts WHERE LOWER(name) = LOWER(?) AND id != ?",
                (clean_name, account_id),
            ).fetchone()
            if dup:
                raise HTTPException(status_code=409, detail="Account name already exists")
            updates.append("name = ?")
            params.append(clean_name)
        if payload.type is not None:
            updates.append("type = ?")
            params.append(payload.type.strip().lower())
        if payload.currency is not None:
            updates.append("currency = ?")
            params.append(payload.currency.strip().upper())
        if payload.balance is not None:
            updates.append("balance = ?")
            params.append(float(payload.balance))
        if payload.is_default is not None:
            if payload.is_default:
                cur.execute("UPDATE accounts SET is_default = 0")
            updates.append("is_default = ?")
            params.append(1 if payload.is_default else 0)

        updates.append("updated_at = ?")
        params.append(_now_vn_str())
        params.append(account_id)

        cur.execute(f"UPDATE accounts SET {', '.join(updates)} WHERE id = ?", tuple(params))
        conn.commit()
        updated = cur.execute(
            "SELECT id, name, type, currency, balance, is_default, updated_at FROM accounts WHERE id = ?",
            (account_id,),
        ).fetchone()
        return {"status": "ok", "account": _rows_to_dicts(cur, [updated])[0]}
    finally:
        conn.close()


@router.delete("/api/accounts/{account_id}")
def delete_account(account_id: int):
    conn = _open_conn()
    try:
        cur = conn.cursor()
        exists = cur.execute("SELECT id FROM accounts WHERE id = ?", (account_id,)).fetchone()
        if not exists:
            raise HTTPException(status_code=404, detail="Account not found")
        for tbl in ("savings_goals", "transactions"):
            try:
                cur.execute(f"UPDATE {tbl} SET account_id = NULL WHERE account_id = ?", (account_id,))
            except Exception:
                pass
        cur.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
        conn.commit()
        return {"status": "ok", "deleted_id": account_id}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# #17 Savings Goals CRUD
# ---------------------------------------------------------------------------


def _decorate_goal(goal: Dict[str, Any]) -> Dict[str, Any]:
    target = float(goal.get("target_amount") or 0)
    current = float(goal.get("current_amount") or 0)
    pct = round(min(100.0, (current / target) * 100.0), 1) if target > 0 else 0.0
    goal["progress_pct"] = pct
    return goal


@router.get("/api/savings-goals")
def list_savings_goals():
    conn = _open_conn()
    try:
        cur = conn.cursor()
        rows = cur.execute(
            "SELECT id, name, target_amount, current_amount, deadline, account_id, status, created_at, updated_at "
            "FROM savings_goals ORDER BY CASE WHEN status = 'active' THEN 0 ELSE 1 END, id DESC"
        ).fetchall()
        goals = [_decorate_goal(g) for g in _rows_to_dicts(cur, rows)]
        return {"status": "ok", "goals": goals}
    finally:
        conn.close()


@router.post("/api/savings-goals")
def create_savings_goal(payload: SavingsGoalPayload):
    name = payload.name.strip()
    now_str = _now_vn_str()
    conn = _open_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO savings_goals (name, target_amount, current_amount, deadline, account_id, status, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                name,
                float(payload.target_amount),
                float(payload.current_amount),
                (payload.deadline or "").strip(),
                payload.account_id,
                (payload.status or "active").strip(),
                now_str,
            ),
        )
        new_id = cur.lastrowid
        conn.commit()
        row = cur.execute(
            "SELECT id, name, target_amount, current_amount, deadline, account_id, status, created_at, updated_at "
            "FROM savings_goals WHERE id = ?",
            (new_id,),
        ).fetchone()
        return {"status": "ok", "goal": _decorate_goal(_rows_to_dicts(cur, [row])[0])}
    finally:
        conn.close()


@router.put("/api/savings-goals/{goal_id}")
def update_savings_goal(goal_id: int, payload: SavingsGoalUpdatePayload):
    conn = _open_conn()
    try:
        cur = conn.cursor()
        row = cur.execute(
            "SELECT id, target_amount, current_amount, status FROM savings_goals WHERE id = ?",
            (goal_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Savings goal not found")

        updates: List[str] = []
        params: List[Any] = []
        if payload.name is not None:
            clean_goal_name = payload.name.strip()
            if not clean_goal_name:
                raise HTTPException(status_code=400, detail="Savings goal name cannot be empty")
            updates.append("name = ?")
            params.append(clean_goal_name)
        if payload.target_amount is not None:
            updates.append("target_amount = ?")
            params.append(float(payload.target_amount))
        new_current: Optional[float] = None
        if payload.current_amount is not None:
            new_current = float(payload.current_amount)
        elif payload.add_amount is not None:
            new_current = max(0.0, float(row[2] or 0) + float(payload.add_amount))
        if new_current is not None:
            updates.append("current_amount = ?")
            params.append(new_current)
        if payload.deadline is not None:
            updates.append("deadline = ?")
            params.append(payload.deadline.strip())
        if payload.account_id is not None:
            updates.append("account_id = ?")
            params.append(payload.account_id)
        if payload.status is not None:
            updates.append("status = ?")
            params.append(payload.status.strip())
        elif new_current is not None:
            target_val = float(payload.target_amount if payload.target_amount is not None else (row[1] or 0))
            if target_val > 0 and new_current >= target_val and row[3] == "active":
                updates.append("status = ?")
                params.append("completed")

        updates.append("updated_at = ?")
        params.append(_now_vn_str())
        params.append(goal_id)

        cur.execute(f"UPDATE savings_goals SET {', '.join(updates)} WHERE id = ?", tuple(params))
        conn.commit()
        updated = cur.execute(
            "SELECT id, name, target_amount, current_amount, deadline, account_id, status, created_at, updated_at "
            "FROM savings_goals WHERE id = ?",
            (goal_id,),
        ).fetchone()
        return {"status": "ok", "goal": _decorate_goal(_rows_to_dicts(cur, [updated])[0])}
    finally:
        conn.close()


@router.delete("/api/savings-goals/{goal_id}")
def delete_savings_goal(goal_id: int):
    conn = _open_conn()
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM savings_goals WHERE id = ?", (goal_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Savings goal not found")
        conn.commit()
        return {"status": "ok", "deleted_id": goal_id}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# #16 Ledger Audit Logs
# ---------------------------------------------------------------------------


@router.get("/api/finance/audit-ledger")
def get_ledger_audits(limit: int = Query(default=20, ge=1, le=100)):
    conn = _open_conn()
    try:
        cur = conn.cursor()
        rows = cur.execute(
            "SELECT id, ledger_balance, bank_balance, diff_amount, status, note, created_at "
            "FROM ledger_audit_logs ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        logs = _rows_to_dicts(cur, rows)
        return {"status": "ok", "logs": logs, "latest": logs[0] if logs else None}
    finally:
        conn.close()


@router.post("/api/finance/audit-ledger")
def run_ledger_audit(payload: Optional[AuditLedgerPayload] = None):
    body = payload or AuditLedgerPayload()
    conn = _open_conn()
    try:
        cur = conn.cursor()
        sums = cur.execute(
            """
            SELECT
                COALESCE(SUM(CASE WHEN type = 'income' THEN amount ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN type = 'expense' THEN amount ELSE 0 END), 0)
            FROM transactions
            """
        ).fetchone()
        income_total = float(sums[0] or 0) if sums else 0.0
        expense_total = float(sums[1] or 0) if sums else 0.0
        ledger_balance = round(income_total - expense_total, 2)

        if body.bank_balance is not None:
            bank_balance = round(float(body.bank_balance), 2)
        else:
            latest_bal_row = cur.execute(
                "SELECT balance FROM transactions WHERE balance IS NOT NULL ORDER BY date DESC, id DESC LIMIT 1"
            ).fetchone()
            bank_balance = round(float(latest_bal_row[0]), 2) if latest_bal_row and latest_bal_row[0] is not None else ledger_balance

        diff_amount = round(bank_balance - ledger_balance, 2)
        status = "ok" if abs(diff_amount) < 1000.0 else "drift"
        note = (body.note or "").strip() or (
            "Ledger balanced" if status == "ok" else f"Detected {diff_amount:,.0f} VND balance drift"
        )

        cur.execute(
            """
            INSERT INTO ledger_audit_logs (ledger_balance, bank_balance, diff_amount, status, note)
            VALUES (?, ?, ?, ?, ?)
            """,
            (ledger_balance, bank_balance, diff_amount, status, note),
        )
        audit_id = cur.lastrowid
        conn.commit()
        return {
            "status": status,
            "audit_id": audit_id,
            "ledger_balance": ledger_balance,
            "bank_balance": bank_balance,
            "diff_amount": diff_amount,
            "note": note,
        }
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# #20 Transaction Receipt Upload (<=5MB image/PDF)
# ---------------------------------------------------------------------------


def _detect_receipt_mime(content: bytes, filename: str = "", content_type: str = "") -> Optional[str]:
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content.startswith(b"GIF87a") or content.startswith(b"GIF89a"):
        return "image/gif"
    if len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    if content.startswith(b"%PDF-"):
        return "application/pdf"
    return None


@router.post("/api/transactions/{tx_id}/receipt")
async def upload_transaction_receipt(tx_id: int, file: UploadFile = File(...)):
    raw = await file.read(MAX_RECEIPT_BYTES + 1)
    if not raw:
        raise HTTPException(status_code=400, detail="Empty receipt file")
    if len(raw) > MAX_RECEIPT_BYTES:
        raise HTTPException(status_code=413, detail="Receipt file exceeds 5MB limit")

    mime = _detect_receipt_mime(raw, file.filename or "", file.content_type or "")
    if not mime:
        raise HTTPException(status_code=400, detail="Unsupported receipt format (allowed: PNG, JPG, WEBP, GIF, PDF)")

    encoded = await asyncio.to_thread(lambda: base64.b64encode(raw).decode("ascii"))
    receipt_url = f"data:{mime};base64,{encoded}"

    def _save_receipt() -> Dict[str, Any]:
        conn = _open_conn()
        try:
            cur = conn.cursor()
            exists = cur.execute("SELECT id FROM transactions WHERE id = ?", (tx_id,)).fetchone()
            if not exists:
                raise HTTPException(status_code=404, detail="Transaction not found")
            try:
                cur.execute(
                    "UPDATE transactions SET receipt_url = ?, updated_at = ? WHERE id = ?",
                    (receipt_url, _now_vn_str(), tx_id),
                )
            except Exception:
                cur.execute("ALTER TABLE transactions ADD COLUMN receipt_url TEXT DEFAULT ''")
                cur.execute(
                    "UPDATE transactions SET receipt_url = ?, updated_at = ? WHERE id = ?",
                    (receipt_url, _now_vn_str(), tx_id),
                )
            conn.commit()
            return {
                "status": "ok",
                "tx_id": tx_id,
                "receipt_url": receipt_url,
                "content_type": mime,
                "size_bytes": len(raw),
            }
        finally:
            conn.close()

    return await asyncio.to_thread(_save_receipt)


@router.get("/api/transactions/{tx_id}/receipt")
async def get_transaction_receipt(tx_id: int):
    """Fetch receipt data URI lazily so GET /api/transactions stays lightweight."""
    def _load_receipt() -> Dict[str, Any]:
        conn = _open_conn()
        try:
            row = conn.execute(
                "SELECT COALESCE(receipt_url, '') AS receipt_url FROM transactions WHERE id = ?",
                (tx_id,),
            ).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Transaction not found")
            return {"tx_id": tx_id, "receipt_url": str(row["receipt_url"] or "")}
        finally:
            conn.close()

    return await asyncio.to_thread(_load_receipt)


# ---------------------------------------------------------------------------
# #21 FX Rates (VND/USD/EUR cached fallback)
# ---------------------------------------------------------------------------


@router.get("/api/finance/fx-rates")
async def get_fx_rates(refresh: bool = Query(default=False)):
    if not refresh:
        cached = _db.cache_get("fx_rates:vnd")
        if cached is not None:
            return cached

    def _load_db_rates() -> tuple[Dict[str, float], str]:
        db_rates = dict(_FALLBACK_FX_RATES)
        db_source = "fallback"
        conn = _open_conn()
        try:
            rows = conn.cursor().execute("SELECT currency, rate_to_vnd, source FROM fx_rates").fetchall()
            if rows:
                for r in rows:
                    db_rates[str(r[0]).upper()] = float(r[1])
                db_source = str(rows[0][2] or "cached_db")
        except Exception:
            pass
        finally:
            conn.close()
        return db_rates, db_source

    rates, source = await asyncio.to_thread(_load_db_rates)

    if refresh:
        fetched_rates: Optional[Dict[str, float]] = None
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.get("https://open.er-api.com/v6/latest/USD")
            if resp.status_code == 200:
                data = resp.json()
                usd_rates = data.get("rates") or {}
                vnd_per_usd = float(usd_rates.get("VND") or 0)
                if vnd_per_usd > 0:
                    fetched_rates = dict(rates)
                    fetched_rates["VND"] = 1.0
                    fetched_rates["USD"] = round(vnd_per_usd, 2)
                    for code in ("EUR", "GBP", "JPY", "SGD"):
                        per_usd = float(usd_rates.get(code) or 0)
                        if per_usd > 0:
                            fetched_rates[code] = round(vnd_per_usd / per_usd, 2)
        except Exception as exc:
            logger.debug("FX refresh fell back cleanly: %s", exc)

        if fetched_rates is not None:
            rates = fetched_rates
            source = "open.er-api.com"
            now_str = _now_vn_str()

            def _save_fx_rates() -> None:
                conn = _open_conn()
                try:
                    cur = conn.cursor()
                    for code, val in rates.items():
                        cur.execute(
                            """
                            INSERT INTO fx_rates (currency, rate_to_vnd, source, updated_at)
                            VALUES (?, ?, ?, ?)
                            ON CONFLICT(currency) DO UPDATE SET
                                rate_to_vnd = excluded.rate_to_vnd,
                                source = excluded.source,
                                updated_at = excluded.updated_at
                            """,
                            (code, val, source, now_str),
                        )
                    conn.commit()
                finally:
                    conn.close()

            await asyncio.to_thread(_save_fx_rates)

    result = {
        "status": "ok",
        "base": "VND",
        "rates": rates,
        "source": source,
    }
    _db.cache_set("fx_rates:vnd", result, ttl_sec=3600.0)
    return result


# ---------------------------------------------------------------------------
# #13 Web Push / VAPID Subscriptions
# ---------------------------------------------------------------------------


@router.get("/api/push/public-key")
def get_push_public_key():
    key = (os.environ.get("VAPID_PUBLIC_KEY") or "").strip()
    if not key:
        conn = _open_conn()
        try:
            row = conn.cursor().execute("SELECT value FROM settings WHERE key = 'vapid_public_key'").fetchone()
            if row and row[0]:
                key = str(row[0]).strip()
        except Exception:
            pass
        finally:
            conn.close()
    return {"status": "ok", "public_key": key, "configured": bool(key)}


@router.get("/api/push/subscribe")
def list_push_subscriptions():
    conn = _open_conn()
    try:
        cur = conn.cursor()
        rows = cur.execute(
            "SELECT id, endpoint, user_agent, created_at, updated_at FROM push_subscriptions ORDER BY id DESC"
        ).fetchall()
        subs = _rows_to_dicts(cur, rows)
        return {"status": "ok", "count": len(subs), "subscriptions": subs}
    finally:
        conn.close()


@router.post("/api/push/subscribe")
def register_push_subscription(payload: PushSubscribePayload, request: Request):
    endpoint = payload.endpoint.strip()
    keys = payload.keys or {}
    p256dh = (payload.p256dh or keys.get("p256dh") or "").strip()
    auth = (payload.auth or keys.get("auth") or "").strip()
    ua = (payload.user_agent or request.headers.get("user-agent") or "")[:240]
    now_str = _now_vn_str()

    conn = _open_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO push_subscriptions (endpoint, p256dh, auth, user_agent, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(endpoint) DO UPDATE SET
                p256dh = excluded.p256dh,
                auth = excluded.auth,
                user_agent = excluded.user_agent,
                updated_at = excluded.updated_at
            """,
            (endpoint, p256dh, auth, ua, now_str),
        )
        conn.commit()
        return {"status": "ok", "subscribed": True, "endpoint": endpoint}
    finally:
        conn.close()


@router.delete("/api/push/subscribe")
def unregister_push_subscription(endpoint: Optional[str] = Query(default=None)):
    if not endpoint or not endpoint.strip():
        raise HTTPException(status_code=400, detail="endpoint query parameter is required")
    conn = _open_conn()
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM push_subscriptions WHERE endpoint = ?", (endpoint.strip(),))
        conn.commit()
        return {"status": "ok", "deleted": cur.rowcount > 0, "endpoint": endpoint.strip()}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# #36 Todo Subtasks CRUD
# ---------------------------------------------------------------------------


@router.get("/api/todos/{todo_id}/subtasks")
def list_todo_subtasks(todo_id: int):
    conn = _open_conn()
    try:
        cur = conn.cursor()
        todo_row = cur.execute("SELECT id FROM todos WHERE id = ?", (todo_id,)).fetchone()
        if not todo_row:
            raise HTTPException(status_code=404, detail="Todo not found")
        rows = cur.execute(
            "SELECT id, todo_id, title, done, sort_order, created_at, updated_at "
            "FROM todo_subtasks WHERE todo_id = ? ORDER BY sort_order ASC, id ASC",
            (todo_id,),
        ).fetchall()
        subtasks = _rows_to_dicts(cur, rows)
        for st in subtasks:
            st["done"] = bool(st.get("done"))
        return {"status": "ok", "todo_id": todo_id, "subtasks": subtasks}
    finally:
        conn.close()


@router.post("/api/todos/{todo_id}/subtasks")
def create_todo_subtask(todo_id: int, payload: SubtaskPayload):
    title = payload.title.strip()
    now_str = _now_vn_str()
    conn = _open_conn()
    try:
        cur = conn.cursor()
        todo_row = cur.execute("SELECT id FROM todos WHERE id = ?", (todo_id,)).fetchone()
        if not todo_row:
            raise HTTPException(status_code=404, detail="Todo not found")
        cur.execute(
            """
            INSERT INTO todo_subtasks (todo_id, title, done, sort_order, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (todo_id, title, 1 if payload.done else 0, int(payload.sort_order), now_str),
        )
        sub_id = cur.lastrowid
        conn.commit()
        row = cur.execute(
            "SELECT id, todo_id, title, done, sort_order, created_at, updated_at FROM todo_subtasks WHERE id = ?",
            (sub_id,),
        ).fetchone()
        st = _rows_to_dicts(cur, [row])[0]
        st["done"] = bool(st.get("done"))
        return {"status": "ok", "subtask": st}
    finally:
        conn.close()


def _update_todo_subtask_impl(todo_id: int, target_id: Optional[int], payload: SubtaskUpdatePayload):
    if target_id is None:
        raise HTTPException(status_code=400, detail="subtask_id is required")
    conn = _open_conn()
    try:
        cur = conn.cursor()
        row = cur.execute(
            "SELECT id FROM todo_subtasks WHERE id = ? AND todo_id = ?",
            (target_id, todo_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Subtask not found")
        updates: List[str] = []
        params: List[Any] = []
        if payload.title is not None:
            updates.append("title = ?")
            params.append(payload.title.strip())
        if payload.done is not None:
            updates.append("done = ?")
            params.append(1 if payload.done else 0)
        if payload.sort_order is not None:
            updates.append("sort_order = ?")
            params.append(int(payload.sort_order))
        updates.append("updated_at = ?")
        params.append(_now_vn_str())
        params.extend([target_id, todo_id])
        cur.execute(
            f"UPDATE todo_subtasks SET {', '.join(updates)} WHERE id = ? AND todo_id = ?",
            tuple(params),
        )
        conn.commit()
        updated = cur.execute(
            "SELECT id, todo_id, title, done, sort_order, created_at, updated_at FROM todo_subtasks WHERE id = ?",
            (target_id,),
        ).fetchone()
        st = _rows_to_dicts(cur, [updated])[0]
        st["done"] = bool(st.get("done"))
        return {"status": "ok", "subtask": st}
    finally:
        conn.close()


@router.put("/api/todos/{todo_id}/subtasks/{subtask_id}")
def update_todo_subtask(todo_id: int, subtask_id: int, payload: SubtaskUpdatePayload):
    return _update_todo_subtask_impl(todo_id, subtask_id, payload)


@router.put("/api/todos/{todo_id}/subtasks")
def update_todo_subtask_body(todo_id: int, payload: SubtaskUpdatePayload):
    return _update_todo_subtask_impl(todo_id, payload.id, payload)


def _delete_todo_subtask_impl(todo_id: int, subtask_id: Optional[int]):
    if subtask_id is None:
        raise HTTPException(status_code=400, detail="subtask_id is required")
    conn = _open_conn()
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM todo_subtasks WHERE id = ? AND todo_id = ?", (subtask_id, todo_id))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Subtask not found")
        conn.commit()
        return {"status": "ok", "deleted_id": subtask_id, "todo_id": todo_id}
    finally:
        conn.close()


@router.delete("/api/todos/{todo_id}/subtasks/{subtask_id}")
def delete_todo_subtask(todo_id: int, subtask_id: int):
    return _delete_todo_subtask_impl(todo_id, subtask_id)


@router.delete("/api/todos/{todo_id}/subtasks")
def delete_todo_subtask_query(todo_id: int, subtask_id: Optional[int] = Query(default=None)):
    return _delete_todo_subtask_impl(todo_id, subtask_id)


# ---------------------------------------------------------------------------
# #38 Focus / Pomodoro Sessions
# ---------------------------------------------------------------------------


@router.get("/api/focus/sessions")
def list_focus_sessions(limit: int = Query(default=30, ge=1, le=200)):
    today = _today_vn_str()
    conn = _open_conn()
    try:
        cur = conn.cursor()
        rows = cur.execute(
            "SELECT id, todo_id, duration_minutes, mode, status, started_at, ended_at "
            "FROM focus_sessions ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        sessions = _rows_to_dicts(cur, rows)
        today_stats = cur.execute(
            """
            SELECT COALESCE(SUM(duration_minutes), 0), COUNT(*)
            FROM focus_sessions
            WHERE mode = 'focus' AND status = 'completed' AND substr(ended_at, 1, 10) = ?
            """,
            (today,),
        ).fetchone()
        total_row = cur.execute(
            "SELECT COALESCE(SUM(duration_minutes), 0) FROM focus_sessions WHERE mode = 'focus' AND status = 'completed'"
        ).fetchone()
        return {
            "status": "ok",
            "sessions": sessions,
            "today_minutes": int(today_stats[0] or 0) if today_stats else 0,
            "today_sessions": int(today_stats[1] or 0) if today_stats else 0,
            "total_minutes": int(total_row[0] or 0) if total_row else 0,
        }
    finally:
        conn.close()


_ALLOWED_FOCUS_MODES = {"focus", "pomodoro", "short_break", "long_break"}
_ALLOWED_FOCUS_STATUSES = {"completed", "cancelled", "interrupted"}


@router.post("/api/focus/sessions")
def create_focus_session(payload: FocusSessionPayload):
    now_dt = datetime.datetime.now(VN_TZ)
    end_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")
    start_str = (now_dt - datetime.timedelta(minutes=int(payload.duration_minutes))).strftime("%Y-%m-%d %H:%M:%S")
    mode = (payload.mode or "focus").strip().lower()
    if mode not in _ALLOWED_FOCUS_MODES:
        raise HTTPException(status_code=400, detail=f"Invalid focus mode: {mode}")
    status = (payload.status or "completed").strip().lower()
    if status not in _ALLOWED_FOCUS_STATUSES:
        raise HTTPException(status_code=400, detail=f"Invalid focus status: {status}")
    conn = _open_conn()
    try:
        cur = conn.cursor()
        if payload.todo_id is not None:
            todo_exists = cur.execute("SELECT id FROM todos WHERE id = ?", (payload.todo_id,)).fetchone()
            if not todo_exists:
                raise HTTPException(status_code=404, detail="Todo not found")
        cur.execute(
            """
            INSERT INTO focus_sessions (todo_id, duration_minutes, mode, status, started_at, ended_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (payload.todo_id, int(payload.duration_minutes), mode, status, start_str, end_str),
        )
        sess_id = cur.lastrowid
        if payload.todo_id is not None and mode in ("focus", "pomodoro") and status == "completed":
            try:
                cur.execute(
                    "UPDATE todos SET pomodoro_done = COALESCE(pomodoro_done, 0) + 1 WHERE id = ?",
                    (payload.todo_id,),
                )
            except Exception:
                pass
        conn.commit()
        row = cur.execute(
            "SELECT id, todo_id, duration_minutes, mode, status, started_at, ended_at FROM focus_sessions WHERE id = ?",
            (sess_id,),
        ).fetchone()
        return {"status": "ok", "session": _rows_to_dicts(cur, [row])[0]}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# #48 Backup Preview Diff
# ---------------------------------------------------------------------------

_DIFF_TABLES = (
    "transactions",
    "todos",
    "habits",
    "habit_logs",
    "notes",
    "journal_entries",
    "accounts",
    "savings_goals",
    "health_metrics",
    "location_points",
)


@router.get("/api/backup/preview-diff")
def preview_backup_diff(include_remote: bool = Query(default=False)):
    conn = _open_conn()
    local_counts: Dict[str, int] = {tbl: 0 for tbl in _DIFF_TABLES}
    last_sync_at = ""
    try:
        cur = conn.cursor()
        union_sql = " UNION ALL ".join(f"SELECT '{tbl}' AS tbl, COUNT(*) AS cnt FROM {tbl}" for tbl in _DIFF_TABLES)
        try:
            for r in cur.execute(union_sql).fetchall():
                local_counts[str(r[0])] = int(r[1] or 0)
        except Exception:
            for tbl in _DIFF_TABLES:
                try:
                    r = cur.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()
                    local_counts[tbl] = int(r[0] or 0) if r else 0
                except Exception:
                    local_counts[tbl] = 0
        try:
            s_row = cur.execute("SELECT value FROM settings WHERE key = 'last_gist_backup_at'").fetchone()
            if s_row and s_row[0]:
                last_sync_at = str(s_row[0])
        except Exception:
            pass
    finally:
        conn.close()

    remote_counts: Dict[str, int] = {}
    remote_available = False
    gist_configured = False
    if include_remote:
        try:
            from app.cloud_persistence import get_gist_status, load_data_from_gist

            st = get_gist_status()
            gist_configured = bool(st.get("configured"))
            if gist_configured:
                remote_data = load_data_from_gist()
                if isinstance(remote_data, dict):
                    remote_available = True
                    for tbl in _DIFF_TABLES:
                        vals = remote_data.get(tbl)
                        remote_counts[tbl] = len(vals) if isinstance(vals, list) else 0
        except Exception:
            pass
    else:
        try:
            from app.cloud_persistence import get_gist_status
            gist_configured = bool(get_gist_status().get("configured"))
        except Exception:
            pass

    diffs: Dict[str, Dict[str, int]] = {}
    for tbl in _DIFF_TABLES:
        loc_n = local_counts.get(tbl, 0)
        rem_n = remote_counts.get(tbl, 0) if remote_available else loc_n
        delta = loc_n - rem_n
        if delta != 0 or not remote_available:
            diffs[tbl] = {"local": loc_n, "remote": rem_n if remote_available else -1, "delta": delta if remote_available else 0}

    return {
        "status": "ok",
        "local_counts": local_counts,
        "remote_counts": remote_counts,
        "remote_available": remote_available,
        "gist_configured": gist_configured,
        "last_backup_at": last_sync_at,
        "diffs": diffs,
    }


# ---------------------------------------------------------------------------
# #47 Secret Encryption Rotation
# ---------------------------------------------------------------------------


@router.post("/api/settings/rotate-secrets")
def rotate_settings_secrets(payload: Optional[RotateSecretsPayload] = None):
    body = payload or RotateSecretsPayload()
    conn = _open_conn()
    try:
        result = rotate_encrypted_secrets(
            conn,
            old_key=body.old_key,
            new_key=body.new_key,
            target_keys=body.target_keys,
        )
        invalidate_setting_cache()
        return {"status": "ok", **result}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        conn.close()
