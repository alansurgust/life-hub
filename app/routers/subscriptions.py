import calendar
import datetime
import difflib
import math
import re
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.database import get_db_connection

router = APIRouter()
VN_TZ = datetime.timezone(datetime.timedelta(hours=7))
VALID_CYCLES = {"monthly", "yearly", "quarterly", "weekly"}
VALID_SUB_STATUSES = {"active", "paused", "cancelled"}


def _get_vn_today() -> datetime.date:
    return datetime.datetime.now(VN_TZ).date()


def _validate_iso_date(val: str, field_name: str) -> str:
    d_str = (val or "").strip()[:10]
    try:
        datetime.date.fromisoformat(d_str)
    except Exception:
        raise HTTPException(status_code=400, detail=f"Invalid {field_name}; expected YYYY-MM-DD")
    return d_str


class SubscriptionPayload(BaseModel):
    name: str
    amount: float
    billing_cycle: str = "monthly"
    start_date: str
    end_date: str
    category: str = "Bills & Utilities"
    status: str = "active"
    notes: str = ""


class SubscriptionRenewPayload(BaseModel):
    renewed_date: Optional[str] = None
    amount: Optional[float] = None
    note: str = ""
    tx_id: Optional[int] = None


def _advance_calendar_months(start_dt: datetime.date, months: int) -> datetime.date:
    total_m = (start_dt.month - 1) + months
    next_year = start_dt.year + (total_m // 12)
    next_month = (total_m % 12) + 1
    max_day = calendar.monthrange(next_year, next_month)[1]
    return datetime.date(next_year, next_month, min(start_dt.day, max_day))


def _advance_cycle_date(start_dt: datetime.date, cycle: str) -> datetime.date:
    cyc = (cycle or "monthly").strip().lower()
    if cyc == "yearly":
        try:
            return start_dt.replace(year=start_dt.year + 1)
        except ValueError:
            return start_dt.replace(year=start_dt.year + 1, day=28)
    if cyc == "quarterly":
        return _advance_calendar_months(start_dt, 3)
    if cyc == "weekly":
        return start_dt + datetime.timedelta(days=7)
    return _advance_calendar_months(start_dt, 1)


def project_subscriptions_for_range(conn, start_iso: str, end_iso: str) -> List[Dict[str, Any]]:
    """Project active subscription renewals (current + future recurring cycles) falling within [start_iso, end_iso]."""
    try:
        start_d = datetime.date.fromisoformat(start_iso[:10])
        end_d = datetime.date.fromisoformat(end_iso[:10])
    except Exception:
        return []
    if end_d < start_d:
        return []

    rows = conn.execute(
        "SELECT id, name, amount, billing_cycle, end_date FROM subscriptions WHERE status = 'active' ORDER BY end_date ASC"
    ).fetchall()
    out: List[Dict[str, Any]] = []
    for r in rows:
        base_str = str(r["end_date"] or "")[:10]
        try:
            cur_d = datetime.date.fromisoformat(base_str)
        except Exception:
            continue
        cyc = str(r["billing_cycle"] or "monthly").strip().lower()
        amt = int(float(r["amount"] or 0))
        sid = r["id"]
        name = str(r["name"] or "Subscription")

        steps = 0
        while cur_d <= end_d and steps < 60:
            if cur_d >= start_d:
                occ_iso = cur_d.isoformat()
                is_proj = occ_iso != base_str
                out.append({
                    "id": f"sub-{sid}-{occ_iso}" if is_proj else f"sub-{sid}",
                    "raw_id": sid,
                    "date": occ_iso,
                    "end_date": occ_iso,
                    "time": cyc,
                    "all_day": True,
                    "title": f"Renew: {name}",
                    "source": "subscription",
                    "subtitle": f"{amt:,} VND" + (" (dự kiến)" if is_proj else ""),
                    "location": "",
                    "status": "active",
                    "projected": is_proj,
                })
            next_d = _advance_cycle_date(cur_d, cyc)
            if next_d <= cur_d:
                break
            cur_d = next_d
            steps += 1
    return out


def _sub_tokens(name: str) -> List[str]:
    stop = {"pro", "plan", "acc", "account", "starter", "premium", "student", "domain", "days", "monthly", "yearly"}
    tokens = re.findall(r"[a-z0-9]{3,}", (name or "").lower())
    return [t for t in tokens if t not in stop and not t.isdigit()]


def _sub_match_keywords(name: str, notes: str = "") -> List[str]:
    base = _sub_tokens(name)
    text_low = f"{name or ''} {notes or ''}".lower()
    aliases = {
        "eleven": ["eleven", "elevenlabs"],
        "icloud": ["icloud", "apple"],
        "spotify": ["spotify"],
        "google": ["google", "youtube", "gsuite"],
        "viettel": ["viettel", "3mxh"],
        "inet": ["inet", "surgust"],
        "surgust": ["surgust", "inet"],
    }
    extra: List[str] = []
    for key, kws in aliases.items():
        if key in text_low:
            extra.extend(kws)
    seen = set()
    out: List[str] = []
    for k in base + extra:
        if k not in seen:
            seen.add(k)
            out.append(k)
    return out


def match_subscription_candidate_for_tx(conn, amount: float, description: str) -> Optional[Dict[str, Any]]:
    """Return the best matching active subscription for a transaction if amount and name/keywords match."""
    try:
        tx_amt = float(amount or 0)
    except Exception:
        return None
    if not math.isfinite(tx_amt) or tx_amt <= 0:
        return None
    desc_low = (description or "").strip().lower()
    if not desc_low:
        return None

    subs = [dict(r) for r in conn.execute("SELECT * FROM subscriptions WHERE status = 'active' ORDER BY id ASC").fetchall()]
    if not subs:
        return None

    desc_words = re.findall(r"[a-z0-9]{3,}", desc_low)
    best_match: Optional[Dict[str, Any]] = None
    best_score = 0.0

    for sub in subs:
        sub_amt = float(sub.get("amount") or 0)
        if sub_amt <= 0:
            continue
        amt_diff = abs(tx_amt - sub_amt)
        tol = max(5000.0, sub_amt * 0.05)
        if amt_diff > tol:
            continue

        keywords = _sub_match_keywords(sub.get("name") or "", sub.get("notes") or "")
        kw_hit = False
        for kw in keywords:
            if len(kw) <= 3:
                if re.search(rf"\b{re.escape(kw)}\b", desc_low):
                    kw_hit = True
                    break
            elif kw in desc_low:
                kw_hit = True
                break

        sub_name_clean = re.sub(r"\([^)]*\)", " ", str(sub.get("name") or "").lower()).strip()
        fuzzy_ratio = difflib.SequenceMatcher(None, sub_name_clean, desc_low).ratio() if sub_name_clean else 0.0
        best_tok_ratio = 0.0
        for tok in _sub_tokens(sub_name_clean):
            for dw in desc_words:
                r_tok = difflib.SequenceMatcher(None, tok, dw).ratio()
                if r_tok > best_tok_ratio:
                    best_tok_ratio = r_tok

        if not (kw_hit or fuzzy_ratio >= 0.55 or best_tok_ratio >= 0.80):
            continue

        amt_closeness = 1.0 - (amt_diff / max(tol, 1.0))
        name_score = 1.0 if kw_hit else max(fuzzy_ratio, best_tok_ratio)
        score = round(name_score * 0.7 + amt_closeness * 0.3, 3)
        if score > best_score:
            best_score = score
            cand = dict(sub)
            cand["match_score"] = score
            cand["amount_diff"] = round(amt_diff, 2)
            best_match = cand

    return best_match


def _normalize_recurring_vendor(desc: str) -> str:
    s = re.sub(r"[^a-z0-9\s]", " ", (desc or "").lower())
    stop = {"chuyen", "tien", "thanh", "toan", "ft", "mb", "vcb", "napas", "qr", "gd", "tk", "so", "tai", "khoan", "cho"}
    words = [w for w in s.split() if len(w) >= 3 and not w.isdigit() and w not in stop]
    return " ".join(words[:3]).strip()


def detect_recurring_candidates(conn, months_back: int = 6, min_occurrences: int = 2) -> List[Dict[str, Any]]:
    """Scan past expense transactions for recurring vendor+amount payments not already tracked as active subscriptions."""
    since_dt = _get_vn_today() - datetime.timedelta(days=max(30, min(365, int(months_back) * 31)))
    since_iso = since_dt.isoformat()

    tx_rows = conn.execute(
        "SELECT id, date, amount, category, description, raw_description "
        "FROM transactions WHERE type = 'expense' AND date >= ? AND amount > 0 ORDER BY date ASC, id ASC",
        (since_iso,),
    ).fetchall()
    if not tx_rows:
        return []

    active_subs = [
        dict(r)
        for r in conn.execute("SELECT id, name, amount, notes FROM subscriptions WHERE status = 'active'").fetchall()
    ]

    groups: Dict[Tuple[str, int], List[Dict[str, Any]]] = {}
    for r in tx_rows:
        d_str = str(r["date"] or "")[:10]
        try:
            datetime.date.fromisoformat(d_str)
        except Exception:
            continue
        amt = float(r["amount"] or 0)
        if amt <= 0:
            continue
        vendor = _normalize_recurring_vendor(str(r["description"] or r["raw_description"] or ""))
        if not vendor:
            continue
        # Bucket amount to nearest 1,000 VND to allow minor FX/fee variation
        amt_bucket = int(round(amt / 1000.0)) * 1000
        groups.setdefault((vendor, amt_bucket), []).append({
            "id": r["id"],
            "date": d_str,
            "amount": amt,
            "category": str(r["category"] or "Bills & Utilities"),
            "description": str(r["description"] or ""),
        })

    candidates: List[Dict[str, Any]] = []
    for (vendor, _bucket), items in groups.items():
        distinct_months = sorted({it["date"][:7] for it in items})
        if len(distinct_months) < min_occurrences:
            continue

        avg_amt = round(sum(it["amount"] for it in items) / len(items))
        sample_desc = items[-1]["description"] or vendor

        # Skip if already tracked in active subscriptions
        already_tracked = False
        for sub in active_subs:
            sub_amt = float(sub.get("amount") or 0)
            if sub_amt > 0 and abs(avg_amt - sub_amt) <= max(5000.0, sub_amt * 0.08):
                kws = _sub_match_keywords(sub.get("name") or "", sub.get("notes") or "")
                low_sample = f"{vendor} {sample_desc}".lower()
                if any(kw in low_sample for kw in kws) or _normalize_recurring_vendor(sub.get("name") or "") == vendor:
                    already_tracked = True
                    break
        if already_tracked:
            continue

        dates_sorted = sorted(datetime.date.fromisoformat(it["date"]) for it in items)
        gaps = [(dates_sorted[i] - dates_sorted[i - 1]).days for i in range(1, len(dates_sorted)) if (dates_sorted[i] - dates_sorted[i - 1]).days > 0]
        avg_gap = (sum(gaps) / len(gaps)) if gaps else 30.0
        if avg_gap <= 10:
            est_cycle = "weekly"
        elif avg_gap <= 45:
            est_cycle = "monthly"
        elif avg_gap <= 120:
            est_cycle = "quarterly"
        else:
            est_cycle = "yearly"

        last_dt = dates_sorted[-1]
        next_est = _advance_cycle_date(last_dt, est_cycle).isoformat()
        candidates.append({
            "vendor_key": vendor,
            "name": sample_desc[:80],
            "amount": avg_amt,
            "category": items[-1]["category"],
            "occurrences": len(items),
            "months_count": len(distinct_months),
            "billing_cycle": est_cycle,
            "last_date": last_dt.isoformat(),
            "next_estimated_date": next_est,
        })

    candidates.sort(key=lambda x: (-x["months_count"], -x["occurrences"], -x["amount"]))
    return candidates[:20]


@router.get("/api/subscriptions/detect-recurring")
def get_detect_recurring_subscriptions(months_back: int = Query(6, ge=2, le=12)):
    conn = get_db_connection()
    try:
        items = detect_recurring_candidates(conn, months_back=months_back)
        return {"items": items, "count": len(items), "months_back": months_back}
    finally:
        conn.close()


def confirm_subscription_renewal(
    conn,
    sub_id: int,
    renewed_date: str,
    amount: Optional[float] = None,
    tx_id: Optional[int] = None,
    note: str = "",
    source: str = "manual",
) -> Dict[str, Any]:
    """Record a renewal in subscription_renewals, advance cycle dates, and update price if changed."""
    c = conn.cursor()
    row = c.execute("SELECT * FROM subscriptions WHERE id = ?", (int(sub_id),)).fetchone()
    if not row:
        raise ValueError("Subscription not found")
    sub = dict(row)

    date_iso = (renewed_date or "").strip()[:10] or _get_vn_today().isoformat()
    try:
        r_dt = datetime.date.fromisoformat(date_iso)
    except Exception:
        r_dt = _get_vn_today()
        date_iso = r_dt.isoformat()

    old_amount = float(sub.get("amount") or 0)
    paid_amount = float(amount) if (amount is not None and float(amount) > 0) else old_amount
    new_end_iso = _advance_cycle_date(r_dt, sub.get("billing_cycle") or "monthly").isoformat()

    if tx_id is not None:
        dup_tx_ren = c.execute(
            """
            SELECT id, amount, note, tx_id
            FROM subscription_renewals
            WHERE subscription_id = ? AND tx_id = ?
            ORDER BY id DESC LIMIT 1
            """,
            (int(sub_id), int(tx_id)),
        ).fetchone()
        if dup_tx_ren:
            existing_amt = float(dup_tx_ren["amount"] or 0)
            return {
                "id": int(sub_id),
                "renewal_id": int(dup_tx_ren["id"]),
                "name": sub["name"],
                "old_amount": existing_amt,
                "new_amount": existing_amt,
                "already_confirmed": True,
                "merged_fee": False,
                "price_changed": False,
                "start_date": str(sub.get("start_date") or date_iso),
                "end_date": str(sub.get("end_date") or new_end_iso),
            }

    existing_ren = c.execute(
        """
        SELECT id, amount, note, tx_id
        FROM subscription_renewals
        WHERE subscription_id = ? AND renewed_date = ?
        ORDER BY id DESC LIMIT 1
        """,
        (int(sub_id), date_iso),
    ).fetchone()

    if existing_ren:
        prev_ren_amt = float(existing_ren["amount"] or 0)
        # Only accumulate a split same-day fee when backed by a distinct tx_id (or explicit fee source)
        is_distinct_fee = (
            (tx_id is not None and existing_ren["tx_id"] is not None and int(existing_ren["tx_id"]) != int(tx_id))
            or (source or "").strip().lower() == "sepay_fee_addon"
        )
        if not is_distinct_fee and abs(paid_amount - prev_ren_amt) < 1.0:
            return {
                "id": int(sub_id),
                "renewal_id": int(existing_ren["id"]),
                "name": sub["name"],
                "old_amount": prev_ren_amt,
                "new_amount": prev_ren_amt,
                "already_confirmed": True,
                "merged_fee": False,
                "price_changed": False,
                "start_date": str(sub.get("start_date") or date_iso),
                "end_date": str(sub.get("end_date") or new_end_iso),
            }
        merged_amount = round(prev_ren_amt + paid_amount, 2) if is_distinct_fee else paid_amount
        old_note = str(existing_ren["note"] or "").strip()
        new_note = f"{old_note} + {(note or '').strip()}".strip(" +") if (is_distinct_fee and (note or "").strip()) else (old_note or (note or "").strip())
        c.execute(
            """
            UPDATE subscription_renewals
            SET amount = ?, note = ?, source = ?
            WHERE id = ?
            """,
            (merged_amount, new_note, (source or "sepay_confirmed").strip(), int(existing_ren["id"])),
        )
        c.execute(
            """
            UPDATE subscriptions
            SET amount = ?, status = 'active', updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (merged_amount, int(sub_id)),
        )
        return {
            "id": int(sub_id),
            "renewal_id": int(existing_ren["id"]),
            "name": sub["name"],
            "old_amount": prev_ren_amt,
            "new_amount": merged_amount,
            "added_amount": paid_amount if is_distinct_fee else 0.0,
            "merged_fee": is_distinct_fee,
            "price_changed": abs(merged_amount - prev_ren_amt) >= 1.0,
            "start_date": str(sub.get("start_date") or date_iso),
            "end_date": str(sub.get("end_date") or new_end_iso),
        }

    c.execute(
        """
        INSERT INTO subscription_renewals (subscription_id, renewed_date, amount, tx_id, note, source)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (int(sub_id), date_iso, paid_amount, tx_id, (note or "").strip(), (source or "manual").strip()),
    )
    renewal_id = c.lastrowid

    c.execute(
        """
        UPDATE subscriptions
        SET start_date = ?, end_date = ?, amount = ?, status = 'active', updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (date_iso, new_end_iso, paid_amount, int(sub_id)),
    )
    return {
        "id": int(sub_id),
        "renewal_id": int(renewal_id) if renewal_id else None,
        "name": sub["name"],
        "old_amount": old_amount,
        "new_amount": paid_amount,
        "merged_fee": False,
        "price_changed": abs(paid_amount - old_amount) >= 1.0,
        "start_date": date_iso,
        "end_date": new_end_iso,
    }


def find_subscription_renewal_candidates(conn, inserted_txs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Detect MB/SePay expense transactions near a subscription's renewal date, grouping split fee charges."""
    if not inserted_txs:
        return []
    c = conn.cursor()
    subs = [dict(r) for r in c.execute("SELECT * FROM subscriptions WHERE status = 'active'").fetchall()]
    if not subs:
        return []

    # Group same-date + same-description transactions arriving in one batch (e.g., base charge + card fee)
    grouped_txs: List[Dict[str, Any]] = []
    group_map: Dict[tuple, int] = {}
    for tx in inserted_txs:
        tx_type = (tx.get("type") or tx.get("tx_type") or "").lower()
        if tx_type != "expense":
            continue
        tx_amt = float(tx.get("amount") or 0)
        if tx_amt <= 0:
            continue
        tx_date_str = str(tx.get("date") or "")[:10]
        desc_norm = str(tx.get("description") or "").strip().lower()
        gkey = (tx_date_str, desc_norm) if desc_norm else (tx_date_str, str(tx.get("id") or len(grouped_txs)))
        if gkey in group_map:
            idx = group_map[gkey]
            grouped_txs[idx]["amount"] = float(grouped_txs[idx]["amount"]) + tx_amt
            grouped_txs[idx]["grouped_count"] = int(grouped_txs[idx].get("grouped_count", 1)) + 1
        else:
            clone = dict(tx)
            clone["amount"] = tx_amt
            clone["grouped_count"] = 1
            group_map[gkey] = len(grouped_txs)
            grouped_txs.append(clone)

    candidates: List[Dict[str, Any]] = []
    candidate_by_sub: Dict[int, Dict[str, Any]] = {}

    tx_dates = []
    for tx in grouped_txs:
        d_s = str(tx.get("date") or "")[:10]
        if len(d_s) == 10:
            tx_dates.append(d_s)
    ren_by_sub_date: Dict[tuple, Dict[str, Any]] = {}
    if tx_dates:
        try:
            min_d, max_d = min(tx_dates), max(tx_dates)
            ren_rows = c.execute(
                "SELECT subscription_id, renewed_date, id, amount, tx_id "
                "FROM subscription_renewals WHERE renewed_date >= ? AND renewed_date <= ? ORDER BY id DESC",
                (min_d, max_d),
            ).fetchall()
            for rr in ren_rows:
                rkey = (int(rr["subscription_id"]), str(rr["renewed_date"])[:10])
                if rkey not in ren_by_sub_date:
                    ren_by_sub_date[rkey] = dict(rr)
        except Exception:
            ren_by_sub_date = {}

    for tx in grouped_txs:
        tx_amt = float(tx.get("amount") or 0)
        tx_date_str = str(tx.get("date") or "")[:10]
        try:
            tx_dt = datetime.date.fromisoformat(tx_date_str)
        except Exception:
            continue
        tx_desc_only = str(tx.get("description") or "").strip()
        tx_desc_raw = f"{tx_desc_only} {tx.get('raw_description') or ''}".strip()
        tx_desc_low = tx_desc_raw.lower()

        for sub in subs:
            sid = int(sub["id"])
            sub_amt = float(sub.get("amount") or 0)
            if sub_amt <= 0:
                continue
            try:
                sub_end_dt = datetime.date.fromisoformat(str(sub.get("end_date") or "")[:10])
            except Exception:
                continue

            existing_ren = ren_by_sub_date.get((sid, tx_date_str))

            # If user already renewed today (e.g. confirmed base charge), allow matching a distinct split same-day fee
            is_same_day_after_confirm = (str(sub.get("start_date") or "")[:10] == tx_date_str) and (existing_ren is not None)
            signed_diff = (tx_dt - sub_end_dt).days
            in_window = (-4 <= signed_diff <= 6)
            if not is_same_day_after_confirm and not in_window:
                continue
            if str(sub.get("start_date") or "")[:10] == tx_date_str and existing_ren is None:
                continue

            keywords = _sub_match_keywords(sub.get("name") or "", sub.get("notes") or "")
            token_hit = any(kw in tx_desc_low for kw in keywords)
            amt_diff = abs(tx_amt - sub_amt)
            strict_amt_match = abs(signed_diff) <= 1 and amt_diff <= max(1000.0, sub_amt * 0.03)
            sub_cat = (sub.get("category") or "").strip().lower()
            tx_cat = (tx.get("category") or "").strip().lower()
            cat_compatible = (not sub_cat) or (not tx_cat) or (sub_cat == tx_cat)

            if is_same_day_after_confirm:
                if not token_hit:
                    continue
                if existing_ren["tx_id"] is not None and tx.get("id") is not None and int(existing_ren["tx_id"]) == int(tx.get("id")):
                    continue
                prev_ren_amt = float(existing_ren["amount"] or 0)
                if sid in candidate_by_sub and candidate_by_sub[sid]["tx_date"] == tx_date_str:
                    cand_ref = candidate_by_sub[sid]
                    cand_ref["tx_amount"] = round(float(cand_ref["tx_amount"]) + tx_amt, 2)
                    cand_ref["merged_total"] = round(prev_ren_amt + cand_ref["tx_amount"], 2)
                else:
                    cand_obj = {
                        "subscription_id": sid,
                        "subscription_name": sub["name"],
                        "old_amount": prev_ren_amt,
                        "tx_amount": tx_amt,
                        "tx_date": tx_date_str,
                        "due_date": str(sub.get("end_date") or tx_date_str)[:10],
                        "tx_description": (tx_desc_only or tx_desc_raw)[:140],
                        "tx_id": tx.get("id"),
                        "billing_cycle": sub.get("billing_cycle") or "monthly",
                        "new_end_date": str(sub.get("end_date") or tx_date_str)[:10],
                        "is_fee_addon": True,
                        "existing_renewal_amount": prev_ren_amt,
                        "merged_total": round(prev_ren_amt + tx_amt, 2),
                    }
                    candidate_by_sub[sid] = cand_obj
                    candidates.append(cand_obj)
                break

            # Aggregate distinct same-day transactions matching the same subscription (e.g. separate FX fee line)
            if sid in candidate_by_sub and candidate_by_sub[sid]["tx_date"] == tx_date_str and token_hit:
                cand_ref = candidate_by_sub[sid]
                cand_ref["tx_amount"] = round(float(cand_ref["tx_amount"]) + tx_amt, 2)
                cand_ref["tx_description"] = f"{cand_ref['tx_description']} + {tx_desc_only or 'Fee'}"[:140]
                break

            if not (token_hit or (strict_amt_match and cat_compatible)):
                continue

            combined_amt = tx_amt
            new_end_iso = _advance_cycle_date(tx_dt, sub.get("billing_cycle") or "monthly").isoformat()
            cand_obj = {
                "subscription_id": sid,
                "subscription_name": sub["name"],
                "old_amount": sub_amt,
                "tx_amount": combined_amt,
                "tx_date": tx_date_str,
                "due_date": sub_end_dt.isoformat(),
                "tx_description": (tx_desc_only or tx_desc_raw)[:140],
                "tx_id": tx.get("id"),
                "billing_cycle": sub.get("billing_cycle") or "monthly",
                "new_end_date": new_end_iso,
                "is_fee_addon": False,
            }
            candidate_by_sub[sid] = cand_obj
            candidates.append(cand_obj)
            break

    return candidates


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

            tokens = _sub_match_keywords(sub.get("name") or "", sub.get("notes") or "")
            token_hit = any(tok in tx_desc for tok in tokens)
            amt_diff = abs(tx_amt - sub_amt)
            signed_diff = (tx_dt - sub_end_dt).days
            in_window = (-4 <= signed_diff <= 6)

            matched = in_window and (
                (token_hit and amt_diff <= max(2000.0, sub_amt * 0.15))
                or (abs(signed_diff) <= 1 and amt_diff <= max(1000.0, sub_amt * 0.03))
            )
            if not matched:
                continue

            res = confirm_subscription_renewal(
                conn,
                int(sub["id"]),
                tx_date_str,
                amount=tx_amt,
                tx_id=tx.get("id"),
                note=(tx.get("description") or "")[:120],
                source="sepay_auto",
            )
            sub["start_date"] = res["start_date"]
            sub["end_date"] = res["end_date"]
            renewed.append({
                "id": sub["id"],
                "name": sub["name"],
                "amount": res["new_amount"],
                "start_date": res["start_date"],
                "end_date": res["end_date"],
            })
            break

    if renewed:
        conn.commit()
    return renewed


@router.get("/api/subscriptions")
def get_subscriptions():
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT * FROM subscriptions ORDER BY end_date ASC, id DESC")
        items = [dict(r) for r in c.fetchall()]
        renewals_by_sub: Dict[int, List[Dict[str, Any]]] = {}
        try:
            ren_rows = c.execute(
                "SELECT id, subscription_id, renewed_date, amount, tx_id, note, source FROM subscription_renewals ORDER BY renewed_date DESC, id DESC"
            ).fetchall()
            for rr in ren_rows:
                rd = dict(rr)
                renewals_by_sub.setdefault(int(rd["subscription_id"]), []).append(rd)
        except Exception:
            pass
        for item in items:
            item["renewals"] = renewals_by_sub.get(int(item["id"]), [])
    finally:
        conn.close()

    today = _get_vn_today()
    active_items = [x for x in items if (x.get("status") or "active") == "active"]
    monthly_cost = 0.0
    expiring_soon = 0
    overdue_count = 0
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
            days_left = (ed - today).days
            if 0 <= days_left <= 7:
                expiring_soon += 1
            elif days_left < 0:
                overdue_count += 1
        except Exception:
            pass

    return {
        "items": items,
        "summary": {
            "active_count": len(active_items),
            "monthly_cost": round(monthly_cost),
            "yearly_cost": round(monthly_cost * 12),
            "expiring_soon": expiring_soon,
            "overdue_count": overdue_count,
        },
    }


@router.post("/api/subscriptions")
def create_subscription(payload: SubscriptionPayload):
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Subscription name is required")
    amt = float(payload.amount)
    if not math.isfinite(amt) or amt <= 0:
        raise HTTPException(status_code=400, detail="Subscription amount must be positive")
    cyc = (payload.billing_cycle or "monthly").strip().lower()
    if cyc not in VALID_CYCLES:
        raise HTTPException(status_code=400, detail="Invalid billing_cycle; expected monthly, yearly, quarterly, or weekly")
    st_date = _validate_iso_date(payload.start_date, "start_date")
    en_date = _validate_iso_date(payload.end_date, "end_date")
    if en_date < st_date:
        raise HTTPException(status_code=400, detail="end_date must be on or after start_date")
    sub_status = (payload.status or "active").strip().lower()
    if sub_status not in VALID_SUB_STATUSES:
        raise HTTPException(status_code=400, detail="Invalid status; expected active, paused, or cancelled")

    conn = get_db_connection()
    try:
        c = conn.cursor()
        uid = f"{name}||{st_date}"
        c.execute("DELETE FROM deleted_records WHERE table_name = 'subscriptions' AND record_uid = ?", (uid,))
        c.execute(
            """
            INSERT INTO subscriptions (name, amount, billing_cycle, start_date, end_date, category, status, notes, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            """,
            (
                name,
                amt,
                cyc,
                st_date,
                en_date,
                payload.category.strip() or "Bills & Utilities",
                sub_status,
                payload.notes.strip(),
            ),
        )
        new_id = c.lastrowid
        conn.commit()
        row = dict(c.execute("SELECT * FROM subscriptions WHERE id = ?", (new_id,)).fetchone())
    finally:
        conn.close()
    from app.main import sync_manager
    sync_manager.broadcast({"event": "data_changed", "tab": "subscriptions", "action": "create", "id": new_id, "timestamp": datetime.datetime.now(VN_TZ).isoformat()})
    return {"status": "success", "item": row}


@router.put("/api/subscriptions/{sub_id}")
def update_subscription(sub_id: int, payload: SubscriptionPayload):
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Subscription name is required")
    amt = float(payload.amount)
    if not math.isfinite(amt) or amt <= 0:
        raise HTTPException(status_code=400, detail="Subscription amount must be positive")
    cyc = (payload.billing_cycle or "monthly").strip().lower()
    if cyc not in VALID_CYCLES:
        raise HTTPException(status_code=400, detail="Invalid billing_cycle; expected monthly, yearly, quarterly, or weekly")
    st_date = _validate_iso_date(payload.start_date, "start_date")
    en_date = _validate_iso_date(payload.end_date, "end_date")
    if en_date < st_date:
        raise HTTPException(status_code=400, detail="end_date must be on or after start_date")
    sub_status = (payload.status or "active").strip().lower()
    if sub_status not in VALID_SUB_STATUSES:
        raise HTTPException(status_code=400, detail="Invalid status; expected active, paused, or cancelled")

    conn = get_db_connection()
    try:
        c = conn.cursor()
        existing = c.execute("SELECT name, start_date FROM subscriptions WHERE id = ?", (sub_id,)).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Subscription not found")
        old_uid = f"{existing['name']}||{existing['start_date']}"
        new_uid = f"{name}||{st_date}"
        if old_uid != new_uid:
            c.execute("INSERT OR REPLACE INTO deleted_records (table_name, record_uid) VALUES ('subscriptions', ?)", (old_uid,))
            c.execute("DELETE FROM deleted_records WHERE table_name = 'subscriptions' AND record_uid = ?", (new_uid,))
        c.execute(
            """
            UPDATE subscriptions SET
                name = ?, amount = ?, billing_cycle = ?, start_date = ?, end_date = ?,
                category = ?, status = ?, notes = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (
                name,
                amt,
                cyc,
                st_date,
                en_date,
                payload.category.strip() or "Bills & Utilities",
                sub_status,
                payload.notes.strip(),
                sub_id,
            ),
        )
        conn.commit()
        row = dict(c.execute("SELECT * FROM subscriptions WHERE id = ?", (sub_id,)).fetchone())
    finally:
        conn.close()
    from app.main import sync_manager
    sync_manager.broadcast({"event": "data_changed", "tab": "subscriptions", "action": "update", "id": sub_id, "timestamp": datetime.datetime.now(VN_TZ).isoformat()})
    return {"status": "success", "item": row}


@router.delete("/api/subscriptions/{sub_id}")
def delete_subscription(sub_id: int):
    conn = get_db_connection()
    try:
        c = conn.cursor()
        row = c.execute("SELECT name, start_date FROM subscriptions WHERE id = ?", (sub_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Subscription not found")
        uid = f"{row['name']}||{row['start_date']}"
        c.execute("INSERT OR REPLACE INTO deleted_records (table_name, record_uid) VALUES ('subscriptions', ?)", (uid,))
        c.execute("DELETE FROM subscriptions WHERE id = ?", (sub_id,))
        try:
            c.execute("DELETE FROM subscription_renewals WHERE subscription_id = ?", (sub_id,))
        except Exception:
            pass
        conn.commit()
    finally:
        conn.close()
    from app.main import sync_manager
    sync_manager.broadcast({"event": "data_changed", "tab": "subscriptions", "action": "delete", "id": sub_id, "timestamp": datetime.datetime.now(VN_TZ).isoformat()})
    return {"status": "success"}


@router.post("/api/subscriptions/{sub_id}/renew")
def renew_subscription_endpoint(sub_id: int, payload: SubscriptionRenewPayload):
    if payload.amount is not None:
        if not math.isfinite(payload.amount) or payload.amount <= 0:
            raise HTTPException(status_code=400, detail="Renewal amount must be positive")
    r_date = _validate_iso_date(payload.renewed_date, "renewed_date") if payload.renewed_date else _get_vn_today().isoformat()

    conn = get_db_connection()
    try:
        result = confirm_subscription_renewal(
            conn,
            sub_id,
            renewed_date=r_date,
            amount=payload.amount,
            tx_id=payload.tx_id,
            note=payload.note,
            source="manual",
        )
        conn.commit()
    except ValueError as ve:
        if "not found" in str(ve).lower():
            raise HTTPException(status_code=404, detail="Subscription not found")
        raise HTTPException(status_code=400, detail=str(ve))
    finally:
        conn.close()
    from app.main import sync_manager
    sync_manager.broadcast({"event": "data_changed", "tab": "subscriptions", "action": "renew", "id": sub_id, "timestamp": datetime.datetime.now(VN_TZ).isoformat()})
    return {"status": "success", "renewal": result}


@router.delete("/api/subscriptions/renewals/{renewal_id}")
def delete_subscription_renewal(renewal_id: int):
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT id FROM subscription_renewals WHERE id = ?", (renewal_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Renewal record not found")
        conn.execute("DELETE FROM subscription_renewals WHERE id = ?", (renewal_id,))
        conn.commit()
    finally:
        conn.close()
    from app.main import sync_manager
    sync_manager.broadcast({"event": "data_changed", "tab": "subscriptions", "action": "delete_renewal", "id": renewal_id, "timestamp": datetime.datetime.now(VN_TZ).isoformat()})
    return {"status": "success"}
