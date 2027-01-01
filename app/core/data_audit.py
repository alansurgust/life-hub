"""Read-only financial & sensor data integrity auditing helpers."""

from __future__ import annotations

import datetime
import json
import logging
import os
import re
import unicodedata
from typing import Any, Dict, List, Optional, Set, Tuple

logger = logging.getLogger("life_hub.data_audit")

VN_TZ = datetime.timezone(datetime.timedelta(hours=7))

INCOME_ONLY_CATEGORIES: Set[str] = {"Salary & Income", "Refund / Excluded"}
EXPENSE_ONLY_CATEGORIES: Set[str] = {
    "Food",
    "Beverage",
    "Shopping",
    "Transport",
    "Bills & Utilities",
    "Entertainment",
    "Health",
    "Robotics",
    "Invest & Savings",
}

ACCOUNT_HOLDER_PATTERNS = (
    "nguyen tuan dat",
)

JCB_INTL_MARKERS = (
    "APPLE.COM/BILL",
    "OPENROUTER",
    "ANTHROPIC",
    "OPENAI",
    "CLOUDFLARE",
    "RETAILJCB",
    "JCB",
)

_PERSON_STOPWORDS = {
    "anh", "chi", "em", "ban", "chu", "co", "di", "ong", "ba", "tien",
    "no", "tra", "vay", "muon", "cho", "chuyen", "khoan", "thanh", "toan",
}

_NOISE_RULE_TOKENS = {
    "mbct", "appmb1", "qalymb4246", "chuyen", "tien", "thanh", "toan",
    "giao", "dich", "trace", "retailjcb", "vnpay", "napas", "ibft", "ft",
    "mb", "tcb", "vcb", "bidv", "acb", "momo", "qr", "ck", "tk", "so",
    "tu", "den", "noi", "dung", "tai", "khoan",
}

_BLOCKED_RULE_PATTERNS = {
    "nguyen tuan",
    "nguyen tuan dat",
    "tuan dat",
    "mbct nguyen",
    "nguyen thi",
    "chuyen tien",
    "thanh toan",
    "giao dich",
}


def _fold_text(text: str) -> str:
    raw = str(text or "").replace("đ", "d").replace("Đ", "D")
    norm = unicodedata.normalize("NFKD", raw)
    stripped = "".join(ch for ch in norm if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", stripped.lower()).strip()


def _is_poisoned_rule_pattern(pattern: str) -> bool:
    p = _fold_text(pattern)
    if len(p) < 4:
        return True
    if p in _BLOCKED_RULE_PATTERNS or p.startswith("nguyen tuan"):
        return True
    tokens = [t for t in re.split(r"[^a-z0-9]+", p) if t]
    if not tokens:
        return True
    meaningful = [
        t for t in tokens
        if t not in _NOISE_RULE_TOKENS
        and not re.match(r"^\d+$", t)
        and not re.match(r"^(ft|523)\d+$", t)
        and not re.match(r"^(qalymb|appmb)\w*$", t)
    ]
    return len(meaningful) == 0


def _load_json_setting_set(conn: Any, key: str) -> Set[str]:
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        if not row or not row[0]:
            return set()
        parsed = json.loads(row[0])
        if isinstance(parsed, list):
            return {str(x) for x in parsed}
    except Exception as exc:
        logger.debug("Failed loading setting %s: %s", key, exc)
    return set()


def _row_to_dict(row: Any) -> Dict[str, Any]:
    if isinstance(row, dict):
        return row
    try:
        return dict(row)
    except Exception:
        return {}


def _get_account_holder_patterns(conn: Any) -> Tuple[str, ...]:
    """Resolve account holder name patterns from env/settings/hust_profile with safe fallback."""
    candidates: List[str] = []
    env_name = _fold_text(os.environ.get("ACCOUNT_HOLDER_NAME", ""))
    if env_name and len(env_name) >= 4:
        candidates.append(env_name)
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = 'account_holder_name'").fetchone()
        if row and row[0]:
            folded = _fold_text(str(row[0]))
            if folded and len(folded) >= 4:
                candidates.append(folded)
    except Exception:
        pass
    try:
        row = conn.execute("SELECT student_name FROM hust_profile WHERE id = 1").fetchone()
        if row and row[0]:
            folded = _fold_text(str(row[0]))
            if folded and len(folded) >= 4:
                candidates.append(folded)
    except Exception:
        pass
    if not candidates:
        candidates.extend(ACCOUNT_HOLDER_PATTERNS)
    # Deduplicate preserving order
    seen: Set[str] = set()
    out: List[str] = []
    for c in candidates:
        if c not in seen:
            seen.add(c)
            out.append(c)
    return tuple(out)


def detect_self_transfer_candidates(conn: Any, days: int = 14) -> List[Dict[str, Any]]:
    """Find incoming transactions that look like internal MB-to-MB self-transfers."""
    cutoff = (datetime.datetime.now(VN_TZ).date() - datetime.timedelta(days=max(1, int(days)))).isoformat()
    dismissed = _load_json_setting_set(conn, "dismissed_self_transfers")
    holder_patterns = _get_account_holder_patterns(conn)
    try:
        rows = conn.execute(
            """
            SELECT id, date, amount, category, description, raw_description, ref_no
            FROM transactions
            WHERE type = 'income' AND date >= ?
            ORDER BY date DESC, id DESC
            """,
            (cutoff,),
        ).fetchall()
    except Exception as exc:
        logger.debug("detect_self_transfer_candidates query failed: %s", exc)
        return []

    matches: List[Dict[str, Any]] = []
    for raw in rows:
        r = _row_to_dict(raw)
        tx_id = str(r.get("id", ""))
        if not tx_id or tx_id in dismissed:
            continue
        cat = str(r.get("category") or "")
        if cat in ("Refund / Excluded", "Internal Transfer", "Chuyển khoản nội bộ"):
            continue
        folded = _fold_text(f"{r.get('description') or ''} {r.get('raw_description') or ''}")
        if not folded:
            continue
        matched_holder = next(
            (p for p in holder_patterns if p in folded or p.replace(" ", "") in folded),
            None,
        )
        if not matched_holder:
            continue
        esc_holder = re.escape(matched_holder).replace(r"\ ", r"\s+")
        is_mb_self = bool(re.search(rf"\bmbct\b.*{esc_holder}", folded))
        is_chuyen = bool(re.search(rf"{esc_holder}.*\b(chuyen\s+tien|chuyen\s+khoan|noi\s+bo)\b", folded))
        is_internal_kw = bool(re.search(r"\b(mbct|tu\s+tk|noi\s+bo|internal\s+transfer)\b", folded))
        if is_mb_self or is_chuyen or is_internal_kw:
            matches.append({
                "tx_id": int(r["id"]),
                "date": str(r.get("date") or ""),
                "amount": float(r.get("amount") or 0),
                "category": cat,
                "description": str(r.get("description") or r.get("raw_description") or ""),
                "ref_no": str(r.get("ref_no") or ""),
            })
    return matches


def detect_debt_repayment_matches(conn: Any, days: int = 30) -> List[Dict[str, Any]]:
    """Match open debts against recent transactions with equal amount and person name overlap."""
    cutoff = (datetime.datetime.now(VN_TZ).date() - datetime.timedelta(days=max(1, int(days)))).isoformat()
    dismissed = _load_json_setting_set(conn, "dismissed_debt_matches")
    try:
        debts = [
            _row_to_dict(r)
            for r in conn.execute(
                "SELECT id, person, amount, direction, status, note, created_at FROM debts WHERE status = 'open'"
            ).fetchall()
        ]
    except Exception as exc:
        logger.debug("detect_debt_repayment_matches debts query failed: %s", exc)
        return []
    if not debts:
        return []

    try:
        txs = [
            _row_to_dict(r)
            for r in conn.execute(
                """
                SELECT id, date, type, amount, category, description, raw_description
                FROM transactions
                WHERE type IN ('income', 'expense') AND date >= ?
                ORDER BY date DESC, id DESC
                """,
                (cutoff,),
            ).fetchall()
        ]
    except Exception as exc:
        logger.debug("detect_debt_repayment_matches tx query failed: %s", exc)
        return []

    matches: List[Dict[str, Any]] = []
    seen_pairs: Set[str] = set()
    for debt in debts:
        debt_id = int(debt.get("id") or 0)
        person = str(debt.get("person") or "").strip()
        debt_amt = float(debt.get("amount") or 0)
        direction = str(debt.get("direction") or "owed_to_me").strip().lower()
        if not debt_id or not person or debt_amt <= 0:
            continue
        expected_tx_type = "income" if direction == "owed_to_me" else "expense"
        person_words = [
            w for w in re.split(r"[^a-z0-9]+", _fold_text(person))
            if len(w) >= 2 and w not in _PERSON_STOPWORDS
        ]
        if not person_words:
            continue

        for tx in txs:
            tx_id = int(tx.get("id") or 0)
            if not tx_id:
                continue
            pair_key = f"{debt_id}:{tx_id}"
            if pair_key in dismissed or pair_key in seen_pairs:
                continue
            if str(tx.get("type") or "") != expected_tx_type:
                continue
            tx_amt = float(tx.get("amount") or 0)
            if abs(tx_amt - debt_amt) > 1.0:
                continue
            folded_tx = _fold_text(f"{tx.get('description') or ''} {tx.get('raw_description') or ''}")
            tx_tokens = set(re.split(r"[^a-z0-9]+", folded_tx))
            matched_words = [w for w in person_words if w in tx_tokens]
            if matched_words:
                seen_pairs.add(pair_key)
                matches.append({
                    "debt_id": debt_id,
                    "person": person,
                    "direction": direction,
                    "tx_id": tx_id,
                    "date": str(tx.get("date") or ""),
                    "amount": tx_amt,
                    "description": str(tx.get("description") or tx.get("raw_description") or ""),
                    "matched_words": matched_words,
                })
    return matches


def run_daily_data_integrity_audit(conn: Any) -> Dict[str, Any]:
    """Run all 7 read-only data integrity checks and return a structured report."""
    now_vn = datetime.datetime.now(VN_TZ)
    today_vn = now_vn.date()
    cutoff_30 = (today_vn - datetime.timedelta(days=30)).isoformat()

    checks: Dict[str, List[Dict[str, Any]]] = {
        "type_category_mismatches": [],
        "debt_repayment_matches": [],
        "self_transfer_candidates": [],
        "missing_jcb_fees": [],
        "short_sleep_fragments": [],
        "health_anomalies": [],
        "stale_sensors": [],
        "poisoned_category_rules": [],
    }
    items: List[Dict[str, Any]] = []

    # 1. type <-> category mismatches
    try:
        rows = conn.execute(
            """
            SELECT id, date, type, amount, category, description
            FROM transactions
            WHERE type IN ('income', 'expense')
            ORDER BY date DESC, id DESC
            LIMIT 500
            """
        ).fetchall()
        for raw in rows:
            r = _row_to_dict(raw)
            ttype = str(r.get("type") or "")
            cat = str(r.get("category") or "")
            if (ttype == "income" and cat in EXPENSE_ONLY_CATEGORIES) or (
                ttype == "expense" and cat in INCOME_ONLY_CATEGORIES
            ):
                entry = {
                    "tx_id": int(r.get("id") or 0),
                    "date": str(r.get("date") or ""),
                    "type": ttype,
                    "category": cat,
                    "amount": float(r.get("amount") or 0),
                    "description": str(r.get("description") or ""),
                }
                checks["type_category_mismatches"].append(entry)
                items.append({"check": "type_category_mismatches", "summary": f"#{entry['tx_id']} ({ttype} ↔ {cat}): {entry['description'][:50]}"})
    except Exception as exc:
        logger.debug("audit check type_category_mismatches failed: %s", exc)

    # 2. open debt repayment matches
    debt_matches = detect_debt_repayment_matches(conn, days=30)
    checks["debt_repayment_matches"] = debt_matches
    for m in debt_matches:
        items.append({"check": "debt_repayment_matches", "summary": f"Nợ #{m['debt_id']} ({m['person']}, {int(m['amount']):,}₫) khớp giao dịch #{m['tx_id']}"})

    # 3. MB self-transfer candidates
    self_transfers = detect_self_transfer_candidates(conn, days=14)
    checks["self_transfer_candidates"] = self_transfers
    for m in self_transfers:
        items.append({"check": "self_transfer_candidates", "summary": f"GD #{m['tx_id']} (+{int(m['amount']):,}₫) nghi chuyển khoản nội bộ"})

    # 4. Missing JCB 5,500 VND card fees
    try:
        tx_rows = [
            _row_to_dict(r)
            for r in conn.execute(
                """
                SELECT id, date, type, amount, description, raw_description, ref_no
                FROM transactions
                WHERE type = 'expense' AND date >= ?
                ORDER BY date DESC, id DESC
                """,
                (cutoff_30,),
            ).fetchall()
        ]
        fee_dates: Set[str] = set()
        fee_ref_prefixes: Set[str] = set()
        for r in tx_rows:
            amt = float(r.get("amount") or 0)
            if abs(amt - 5500.0) <= 1.0:
                if r.get("date"):
                    fee_dates.add(str(r["date"])[:10])
                rn = str(r.get("ref_no") or "").strip()
                if rn:
                    fee_ref_prefixes.add(rn.split("_fee_")[0])
        for r in tx_rows:
            amt = float(r.get("amount") or 0)
            if abs(amt - 5500.0) <= 1.0:
                continue
            hay = f"{r.get('description') or ''} {r.get('raw_description') or ''}".upper()
            if not any(marker in hay for marker in JCB_INTL_MARKERS):
                continue
            dt_s = str(r.get("date") or "")[:10]
            rn = str(r.get("ref_no") or "").strip()
            has_fee = (rn and rn in fee_ref_prefixes) or (dt_s in fee_dates)
            if not has_fee:
                entry = {
                    "tx_id": int(r.get("id") or 0),
                    "date": dt_s,
                    "amount": amt,
                    "ref_no": rn,
                    "description": str(r.get("description") or r.get("raw_description") or ""),
                }
                checks["missing_jcb_fees"].append(entry)
                items.append({"check": "missing_jcb_fees", "summary": f"GD quốc tế #{entry['tx_id']} ({dt_s}) có thể thiếu phí 5,500₫"})
    except Exception as exc:
        logger.debug("audit check missing_jcb_fees failed: %s", exc)

    # 5. Short sleep fragments (<120 min)
    try:
        sleep_rows = conn.execute(
            """
            SELECT date, sleep_minutes, bed_time, wake_time
            FROM health_metrics
            WHERE date >= ? AND sleep_minutes > 0 AND sleep_minutes < 120
            ORDER BY date DESC
            """,
            (cutoff_30,),
        ).fetchall()
        for raw in sleep_rows:
            r = _row_to_dict(raw)
            entry = {
                "date": str(r.get("date") or ""),
                "sleep_minutes": int(r.get("sleep_minutes") or 0),
                "bed_time": str(r.get("bed_time") or ""),
                "wake_time": str(r.get("wake_time") or ""),
            }
            checks["short_sleep_fragments"].append(entry)
            items.append({"check": "short_sleep_fragments", "summary": f"Giấc ngủ {entry['date']} chỉ {entry['sleep_minutes']} phút (<120p)"})
    except Exception as exc:
        logger.debug("audit check short_sleep_fragments failed: %s", exc)

    # 5b. Health anomalies (physiological impossibilities & cross-source duplicate workouts)
    try:
        hm_rows = conn.execute(
            """
            SELECT date, steps, sleep_minutes, resting_hr, avg_hr
            FROM health_metrics
            WHERE date >= ?
            ORDER BY date DESC
            """,
            (cutoff_30,),
        ).fetchall()
        for raw in hm_rows:
            r = _row_to_dict(raw)
            dt_s = str(r.get("date") or "")
            rhr = int(r.get("resting_hr") or 0)
            ahr = int(r.get("avg_hr") or 0)
            stp = int(r.get("steps") or 0)
            slp = int(r.get("sleep_minutes") or 0)
            reasons: List[str] = []
            if rhr > 0 and (rhr < 30 or rhr > 160):
                reasons.append(f"resting_hr={rhr}")
            if ahr > 220:
                reasons.append(f"avg_hr={ahr}")
            if stp > 80000:
                reasons.append(f"steps={stp}")
            if slp > 1080:
                reasons.append(f"sleep_minutes={slp}")
            if reasons:
                entry = {"kind": "physiological_outlier", "date": dt_s, "reasons": reasons}
                checks["health_anomalies"].append(entry)
                items.append({"check": "health_anomalies", "summary": f"Chỉ số sức khỏe bất thường {dt_s}: {', '.join(reasons)}"})
    except Exception as exc:
        logger.debug("audit check health_anomalies metrics failed: %s", exc)

    try:
        hw_rows = [
            _row_to_dict(r)
            for r in conn.execute(
                """
                SELECT id, date, start_time, sport_type, name, duration_sec, source
                FROM health_workouts
                WHERE date >= ?
                ORDER BY date DESC, start_time ASC, id ASC
                """,
                (cutoff_30,),
            ).fetchall()
        ]
        def _hhmm_to_min(s: str) -> Optional[int]:
            parts = str(s or "").strip().split(":")
            if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
                return int(parts[0]) * 60 + int(parts[1])
            return None

        by_date_hw: Dict[str, List[Dict[str, Any]]] = {}
        for hw in hw_rows:
            by_date_hw.setdefault(str(hw.get("date") or ""), []).append(hw)
        seen_dup_pairs: Set[Tuple[int, int]] = set()
        for dt_s, day_w in by_date_hw.items():
            for i in range(len(day_w)):
                w1 = day_w[i]
                m1 = _hhmm_to_min(str(w1.get("start_time") or ""))
                if m1 is None:
                    continue
                for j in range(i + 1, len(day_w)):
                    w2 = day_w[j]
                    if str(w1.get("source") or "") == str(w2.get("source") or ""):
                        continue
                    m2 = _hhmm_to_min(str(w2.get("start_time") or ""))
                    if m2 is None or abs(m1 - m2) > 5:
                        continue
                    pair = (int(w1.get("id") or 0), int(w2.get("id") or 0))
                    if pair in seen_dup_pairs:
                        continue
                    seen_dup_pairs.add(pair)
                    entry = {
                        "kind": "duplicate_workout",
                        "date": dt_s,
                        "workout_ids": list(pair),
                        "sources": [str(w1.get("source") or ""), str(w2.get("source") or "")],
                        "start_times": [str(w1.get("start_time") or ""), str(w2.get("start_time") or "")],
                    }
                    checks["health_anomalies"].append(entry)
                    items.append({"check": "health_anomalies", "summary": f"Workout trùng {dt_s} ({entry['sources'][0]} ↔ {entry['sources'][1]})"})
    except Exception as exc:
        logger.debug("audit check health_anomalies workouts failed: %s", exc)

    # 6. Stale sensors (>28h)
    try:
        row = conn.execute("SELECT MAX(tst) FROM location_points").fetchone()
        max_tst = int(row[0]) if row and row[0] else 0
        if max_tst > 0:
            age_h = (now_vn.timestamp() - max_tst) / 3600.0
            if age_h > 28.0:
                entry = {"sensor": "owntracks", "age_hours": round(age_h, 1), "latest_tst": max_tst}
                checks["stale_sensors"].append(entry)
                items.append({"check": "stale_sensors", "summary": f"OwnTracks GPS ngừng đồng bộ {age_h:.1f} giờ"})
    except Exception as exc:
        logger.debug("audit check owntracks staleness failed: %s", exc)

    try:
        row = conn.execute("SELECT MAX(date) FROM health_metrics").fetchone()
        latest_h_date = str(row[0] or "")[:10] if row and row[0] else ""
        if latest_h_date:
            d_obj = datetime.date.fromisoformat(latest_h_date)
            end_of_day = datetime.datetime.combine(d_obj, datetime.time(23, 59, 59), tzinfo=VN_TZ)
            age_h = (now_vn - end_of_day).total_seconds() / 3600.0
            if age_h > 28.0:
                entry = {"sensor": "health", "age_hours": round(age_h, 1), "latest_date": latest_h_date}
                checks["stale_sensors"].append(entry)
                items.append({"check": "stale_sensors", "summary": f"Sức khỏe/Mi Band chưa đồng bộ từ {latest_h_date} ({age_h:.1f} giờ)"})
    except Exception as exc:
        logger.debug("audit check health staleness failed: %s", exc)

    # 7. Poisoned category rules
    try:
        rules = conn.execute("SELECT id, pattern, category FROM category_rules ORDER BY id ASC").fetchall()
        for raw in rules:
            r = _row_to_dict(raw)
            pat = str(r.get("pattern") or "")
            if _is_poisoned_rule_pattern(pat):
                entry = {"rule_id": int(r.get("id") or 0), "pattern": pat, "category": str(r.get("category") or "")}
                checks["poisoned_category_rules"].append(entry)
                items.append({"check": "poisoned_category_rules", "summary": f"Rule #{entry['rule_id']} quá rộng: '{pat}' → {entry['category']}"})
    except Exception as exc:
        logger.debug("audit check poisoned_category_rules failed: %s", exc)

    total_issues = sum(len(v) for v in checks.values())
    return {
        "generated_at": now_vn.isoformat(),
        "total_issues": total_issues,
        "status": "ok" if total_issues == 0 else "warning",
        "counts": {k: len(v) for k, v in checks.items()},
        "checks": checks,
        "items": items,
    }
