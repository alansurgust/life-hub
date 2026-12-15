from __future__ import annotations

import datetime
import logging
import time
from typing import Any, Dict, Optional

from app.database import get_db_connection

logger = logging.getLogger("life_hub.maintenance")
VN_TZ = datetime.timezone(datetime.timedelta(hours=7))


def prune_old_records(
    conn: Optional[Any] = None,
    retention_days: int = 90,
) -> Dict[str, Any]:
    """Prune expired and stale log/telemetry records to bound DB growth."""
    days = max(7, int(retention_days or 90))
    now_ts = time.time()
    cutoff_dt = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)
    cutoff_dt_str = cutoff_dt.strftime("%Y-%m-%d %H:%M:%S")
    cutoff_date_iso = (datetime.datetime.now(VN_TZ).date() - datetime.timedelta(days=days)).isoformat()
    cutoff_tst = int(now_ts - days * 86400)

    owns_conn = conn is None
    db = conn if conn is not None else get_db_connection()

    loc_cutoff_tst = int(now_ts - max(180, days) * 86400)
    pruned: Dict[str, int] = {
        "pending_actions": 0,
        "telegram_chat_history": 0,
        "commute_samples": 0,
        "health_metrics_raw_json": 0,
        "deleted_records": 0,
        "location_points": 0,
        "reverse_geocode_cache": 0,
    }

    tasks = [
        (
            "pending_actions",
            "DELETE FROM pending_actions WHERE expires_at < ?",
            (now_ts,),
        ),
        (
            "telegram_chat_history",
            "DELETE FROM telegram_chat_history WHERE created_at < ?",
            (cutoff_dt_str,),
        ),
        (
            "commute_samples",
            "DELETE FROM commute_samples WHERE tst < ?",
            (cutoff_tst,),
        ),
        (
            "health_metrics_raw_json",
            "UPDATE health_metrics SET raw_json = '' WHERE date < ? AND raw_json IS NOT NULL AND raw_json != '' AND raw_json != '{}'",
            (cutoff_date_iso,),
        ),
        (
            "deleted_records",
            "DELETE FROM deleted_records WHERE deleted_at < ?",
            (cutoff_dt_str,),
        ),
        (
            "location_points",
            "DELETE FROM location_points WHERE tst < ?",
            (loc_cutoff_tst,),
        ),
        (
            "reverse_geocode_cache",
            "DELETE FROM reverse_geocode_cache WHERE updated_at < ?",
            (cutoff_dt_str,),
        ),
    ]

    try:
        for key, sql, params in tasks:
            try:
                cur = db.execute(sql, params)
                rc = getattr(cur, "rowcount", 0)
                pruned[key] = max(0, int(rc)) if rc is not None else 0
            except Exception as exc:
                logger.debug(f"[Maintenance] Skipped pruning {key}: {exc}")
        if pruned.get("deleted_records", 0) > 0:
            try:
                db.execute(
                    "INSERT INTO settings (key, value) VALUES ('min_sync_cutoff', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (cutoff_dt_str,),
                )
            except Exception:
                pass
        db.commit()
    finally:
        if owns_conn:
            db.close()

    total_pruned = sum(pruned.values())
    if total_pruned > 0:
        logger.info(f"[Maintenance] Pruned {total_pruned} old records (retention={days}d): {pruned}")

    return {
        "status": "ok",
        "retention_days": days,
        "cutoff_date": cutoff_date_iso,
        "pruned": pruned,
        "total_pruned": total_pruned,
    }
