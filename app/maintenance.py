from __future__ import annotations

import datetime
import logging
import time
from typing import Any, Dict, List, Optional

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
        "health_workouts_blobs": 0,
        "deleted_records": 0,
        "location_points": 0,
        "reverse_geocode_cache": 0,
        "ai_usage_logs": 0,
        "ledger_audit_logs": 0,
        "daily_activity_logs": 0,
        "telegram_reminders": 0,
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
            "health_workouts_blobs",
            "UPDATE health_workouts SET streams_json = '', raw_json = '{}' WHERE date < ? AND (COALESCE(streams_json, '') != '' OR (COALESCE(raw_json, '') != '' AND raw_json != '{}'))",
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
        (
            "ai_usage_logs",
            "DELETE FROM ai_usage_logs WHERE created_at < ?",
            (cutoff_dt_str,),
        ),
        (
            "ledger_audit_logs",
            "DELETE FROM ledger_audit_logs WHERE created_at < ?",
            (cutoff_dt_str,),
        ),
        (
            "daily_activity_logs",
            "DELETE FROM daily_activity_logs WHERE date < ?",
            (cutoff_date_iso,),
        ),
        (
            "telegram_reminders",
            "DELETE FROM telegram_reminders WHERE status != 'pending' AND created_at < ?",
            (cutoff_dt_str,),
        ),
    ]

    compacted_location_points = 0
    try:
        for key, sql, params in tasks:
            try:
                cur = db.execute(sql, params)
                rc = getattr(cur, "rowcount", 0)
                pruned[key] = max(0, int(rc)) if rc is not None else 0
            except Exception as exc:
                logger.debug(f"[Maintenance] Skipped pruning {key}: {exc}")
        try:
            from app.routers.location import compact_old_location_points
            cmp_res = compact_old_location_points(db, retention_days=14)
            if isinstance(cmp_res, dict):
                compacted_location_points = int(cmp_res.get("deleted") or cmp_res.get("compacted") or 0)
        except Exception as exc:
            logger.warning(f"[Maintenance] GPS compaction failed: {exc}")
        db.commit()
    finally:
        if owns_conn:
            db.close()

    total_pruned = sum(pruned.values())
    if total_pruned > 0 or compacted_location_points > 0:
        logger.info(f"[Maintenance] Pruned {total_pruned} old records, compacted {compacted_location_points} GPS pts (retention={days}d): {pruned}")

    return {
        "status": "ok",
        "retention_days": days,
        "cutoff_date": cutoff_date_iso,
        "pruned": pruned,
        "compacted_location_points": compacted_location_points,
        "total_pruned": total_pruned,
    }


def _parse_iso_dt(raw: Any) -> Optional[datetime.datetime]:
    text = (str(raw or "")).strip()
    if not text:
        return None
    normalized = text.replace("Z", "+00:00")
    for candidate in (normalized, normalized.replace(" ", "T")):
        try:
            dt = datetime.datetime.fromisoformat(candidate)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=VN_TZ)
            return dt.astimezone(datetime.timezone.utc)
        except Exception:
            continue
    for fmt in (
        "%H:%M - %d/%m/%Y",
        "%H:%M:%S - %d/%m/%Y",
        "%d/%m/%Y %H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d",
    ):
        try:
            sample = text if ("/" in fmt) else text[:19]
            dt = datetime.datetime.strptime(sample, fmt)
            return dt.replace(tzinfo=VN_TZ).astimezone(datetime.timezone.utc)
        except Exception:
            continue
    return None


def compute_system_alerts(
    conn: Optional[Any] = None,
    stale_hours: int = 48,
) -> List[Dict[str, Any]]:
    """
    Compute operational alerts for stale SePay/Health webhooks (>stale_hours)
    and recent AI error spikes. Safe on minimal schemas.
    """
    owns_conn = conn is None
    db = conn if conn is not None else get_db_connection()
    alerts: List[Dict[str, Any]] = []
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    threshold_hours = max(1, int(stale_hours or 48))

    try:
        cur = db.cursor()

        # 1. Stale SePay webhook / sync (>48h when configured)
        try:
            cfg_rows = cur.execute(
                "SELECT key, value FROM settings WHERE key IN ('sepay_api_token', 'sepay_webhook_api_key', 'sepay_last_sync')"
            ).fetchall()
            cfg = {str(r[0]): str(r[1] or "").strip() for r in cfg_rows}
            sepay_configured = bool(cfg.get("sepay_api_token") or cfg.get("sepay_webhook_api_key"))
            if sepay_configured:
                last_dt = _parse_iso_dt(cfg.get("sepay_last_sync"))
                if last_dt is None:
                    alerts.append({
                        "level": "warning",
                        "code": "sepay_stale",
                        "source": "sepay",
                        "message": "SePay configured but no recent sync timestamp recorded.",
                        "age_hours": None,
                    })
                else:
                    age_h = (now_utc - last_dt).total_seconds() / 3600.0
                    if age_h > threshold_hours:
                        alerts.append({
                            "level": "warning",
                            "code": "sepay_stale",
                            "source": "sepay",
                            "message": f"SePay sync/webhook has been stale for {age_h:.1f}h (>{threshold_hours}h).",
                            "age_hours": round(age_h, 1),
                        })
        except Exception:
            pass

        # 2. Stale Health webhook (>48h when wearable health data exists; ignore manual water-only rows)
        try:
            h_row = cur.execute(
                "SELECT MAX(updated_at), MAX(date), COUNT(*) FROM health_metrics "
                "WHERE COALESCE(steps, 0) > 0 OR COALESCE(sleep_minutes, 0) > 0 OR COALESCE(resting_hr, 0) > 0"
            ).fetchone()
            h_count = int(h_row[2]) if h_row and h_row[2] is not None else 0
            if h_count > 0:
                last_h_dt = _parse_iso_dt(h_row[0]) or _parse_iso_dt(h_row[1])
                if last_h_dt is not None:
                    age_h = (now_utc - last_h_dt).total_seconds() / 3600.0
                    if age_h > threshold_hours:
                        alerts.append({
                            "level": "warning",
                            "code": "health_stale",
                            "source": "health",
                            "message": f"Health sync has not updated in {age_h:.1f}h (>{threshold_hours}h).",
                            "age_hours": round(age_h, 1),
                        })
        except Exception:
            pass

        # 3. Recent AI error spike (last 24h)
        try:
            cutoff_24h = (now_utc - datetime.timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
            ai_row = cur.execute(
                """
                SELECT
                    COUNT(*),
                    SUM(CASE WHEN COALESCE(success, 1) = 0 THEN 1 ELSE 0 END)
                FROM ai_usage_logs
                WHERE created_at >= ?
                """,
                (cutoff_24h,),
            ).fetchone()
            total_calls = int(ai_row[0] or 0) if ai_row else 0
            failed_calls = int(ai_row[1] or 0) if ai_row else 0
            error_rate = (failed_calls / total_calls) if total_calls > 0 else 0.0
            if failed_calls >= 3 or (total_calls >= 5 and error_rate >= 0.30):
                alerts.append({
                    "level": "error" if failed_calls >= 5 else "warning",
                    "code": "ai_error_spike",
                    "source": "ai",
                    "message": f"AI error spike in last 24h: {failed_calls}/{total_calls} calls failed.",
                    "failed_calls": failed_calls,
                    "total_calls": total_calls,
                    "error_rate": round(error_rate, 3),
                })
        except Exception:
            pass
    finally:
        if owns_conn:
            try:
                db.close()
            except Exception:
                pass

    return alerts
