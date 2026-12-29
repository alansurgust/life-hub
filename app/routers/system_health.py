from __future__ import annotations

import datetime
import os
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter

from app.database import get_db_connection, get_db_status, is_turso_enabled

router = APIRouter()
VN_TZ = datetime.timezone(datetime.timedelta(hours=7))
_ORIG_GET_DB_CONNECTION = get_db_connection

WORKER_HEARTBEATS: Dict[str, Dict[str, Any]] = {}
_HEARTBEAT_LOCK = threading.Lock()
_HEALTH_SNAP_CACHE: Dict[str, Any] = {"ts": 0.0, "data": None}
_HEALTH_SNAP_LOCK = threading.Lock()
_HEALTH_SNAP_TTL_SEC = 10.0


def record_worker_heartbeat(job_name: str, ok: bool, error: str = "") -> None:
    now_iso = datetime.datetime.now(VN_TZ).isoformat()
    with _HEARTBEAT_LOCK:
        entry = WORKER_HEARTBEATS.get(job_name) or {
            "last_ok": "",
            "last_err": "",
            "last_error_msg": "",
            "consecutive_failures": 0,
        }
        if ok:
            entry["last_ok"] = now_iso
            entry["consecutive_failures"] = 0
            entry["last_error_msg"] = ""
        else:
            entry["last_err"] = now_iso
            entry["last_error_msg"] = (error or "")[:240]
            entry["consecutive_failures"] = int(entry.get("consecutive_failures") or 0) + 1
        WORKER_HEARTBEATS[job_name] = entry


def get_worker_heartbeats() -> Dict[str, Dict[str, Any]]:
    with _HEARTBEAT_LOCK:
        return {k: dict(v) for k, v in WORKER_HEARTBEATS.items()}

_COUNT_TABLES: Tuple[str, ...] = (
    "transactions",
    "todos",
    "habits",
    "notes",
    "subscriptions",
    "location_points",
    "health_metrics",
    "commute_sessions",
    "hust_exams",
    "pending_actions",
)


def _safe_fetchone(conn: Any, sql: str, params: Tuple[Any, ...] = ()) -> Any:
    try:
        return conn.execute(sql, params).fetchone()
    except Exception:
        return None


def _safe_fetchall(conn: Any, sql: str, params: Tuple[Any, ...] = ()) -> List[Any]:
    try:
        return conn.execute(sql, params).fetchall()
    except Exception:
        return []


def compute_system_health(conn: Any = None) -> Dict[str, Any]:
    """Compute a comprehensive system health snapshot across DB, integrations, and row counts."""
    owned_conn = conn is None
    if owned_conn:
        conn = get_db_connection()

    try:
        now_vn = datetime.datetime.now(VN_TZ)
        today_vn = now_vn.date()
        db_info = get_db_status()
        turso_on = is_turso_enabled()

        settings_sql = (
            "SELECT key, value FROM settings WHERE key IN ("
            "'schema_version', 'sepay_last_sync', 'sepay_api_token', "
            "'sepay_account_number', 'tomtom_api_key', 'ai_daily_token_budget'"
            ")"
        )
        loc_sql = "SELECT tst, date, time, place_name, batt FROM location_points ORDER BY tst DESC LIMIT 1"
        hm_sql = "SELECT date, steps, sleep_minutes, updated_at FROM health_metrics ORDER BY date DESC LIMIT 1"
        union_sql = " UNION ALL ".join(
            f"SELECT '{tbl}' AS tbl, COUNT(*) AS cnt FROM {tbl}" for tbl in _COUNT_TABLES
        )

        if hasattr(conn, "execute_batch_results"):
            try:
                settings_rows, loc_rows, hm_rows, cnt_rows = conn.execute_batch_results([
                    (settings_sql, ()),
                    (loc_sql, ()),
                    (hm_sql, ()),
                    (union_sql, ()),
                ])
                loc_row = loc_rows[0] if loc_rows else None
                hm_row = hm_rows[0] if hm_rows else None
            except Exception:
                settings_rows = _safe_fetchall(conn, settings_sql)
                loc_row = _safe_fetchone(conn, loc_sql)
                hm_row = _safe_fetchone(conn, hm_sql)
                cnt_rows = _safe_fetchall(conn, union_sql)
        else:
            settings_rows = _safe_fetchall(conn, settings_sql)
            loc_row = _safe_fetchone(conn, loc_sql)
            hm_row = _safe_fetchone(conn, hm_sql)
            cnt_rows = _safe_fetchall(conn, union_sql)

        # Settings lookup
        settings_map: Dict[str, str] = {}
        for row in settings_rows:
            try:
                settings_map[str(row[0])] = str(row[1] or "").strip()
            except Exception:
                continue

        # OwnTracks latest GPS point
        owntracks: Dict[str, Any] = {
            "ok": False,
            "latest_tst": None,
            "latest_date": "",
            "latest_time": "",
            "age_minutes": None,
            "place_name": "",
            "battery": None,
        }
        if loc_row is not None:
            try:
                raw_tst = int(loc_row[0]) if loc_row[0] is not None else None
                tst_val = (raw_tst // 1000) if (raw_tst is not None and raw_tst > 10_000_000_000) else raw_tst
                age_min = round(max(0.0, time.time() - tst_val) / 60.0, 1) if (tst_val and tst_val > 0) else None
                batt_val = int(loc_row[4]) if loc_row[4] is not None and int(loc_row[4]) >= 0 else None
                owntracks = {
                    "ok": True,
                    "latest_tst": tst_val,
                    "latest_date": str(loc_row[1] or ""),
                    "latest_time": str(loc_row[2] or ""),
                    "age_minutes": age_min,
                    "place_name": str(loc_row[3] or ""),
                    "battery": batt_val,
                }
            except Exception:
                pass

        # Apple Health latest date
        apple_health: Dict[str, Any] = {
            "ok": False,
            "latest_date": "",
            "days_ago": None,
            "steps": 0,
            "sleep_minutes": 0,
            "updated_at": "",
        }
        if hm_row is not None:
            try:
                latest_d = str(hm_row[0] or "")
                days_ago: Optional[int] = None
                if latest_d:
                    try:
                        d_obj = datetime.date.fromisoformat(latest_d[:10])
                        days_ago = (today_vn - d_obj).days
                    except Exception:
                        days_ago = None
                apple_health = {
                    "ok": bool(latest_d),
                    "latest_date": latest_d,
                    "days_ago": days_ago,
                    "steps": int(hm_row[1] or 0),
                    "sleep_minutes": int(hm_row[2] or 0),
                    "updated_at": str(hm_row[3] or ""),
                }
            except Exception:
                pass

        # SePay status
        sepay_configured = bool(
            os.environ.get("SEPAY_API_TOKEN", "").strip()
            or settings_map.get("sepay_api_token", "")
        )
        sepay_last_sync = settings_map.get("sepay_last_sync", "")
        sepay: Dict[str, Any] = {
            "configured": sepay_configured,
            "last_sync": sepay_last_sync,
        }

        # TomTom key configured
        tomtom_configured = bool(
            os.environ.get("TOMTOM_API_KEY", "").strip()
            or settings_map.get("tomtom_api_key", "")
        )
        tomtom: Dict[str, Any] = {
            "configured": tomtom_configured,
        }

        # Telegram webhook secret configured
        tg_bot_configured = bool(os.environ.get("TELEGRAM_BOT_TOKEN", "").strip())
        from app.ai.telegram_bot import get_webhook_secret
        tg_secret_configured = bool(get_webhook_secret())
        telegram: Dict[str, Any] = {
            "bot_configured": tg_bot_configured,
            "webhook_secret_configured": tg_secret_configured,
        }

        # Row counts (single UNION ALL query to avoid N+1 Turso HTTP round-trips)
        row_counts: Dict[str, int] = {tbl: 0 for tbl in _COUNT_TABLES}
        if cnt_rows:
            for r in cnt_rows:
                try:
                    row_counts[str(r[0])] = int(r[1] or 0)
                except Exception:
                    pass
        else:
            for tbl in _COUNT_TABLES:
                cnt_row = _safe_fetchone(conn, f"SELECT COUNT(*) FROM {tbl}")
                row_counts[tbl] = int(cnt_row[0] or 0) if cnt_row is not None else 0

        # AI usage stats (VN_TZ day boundary converted to UTC; safe on minimal DBs without ai_usage_logs)
        ai_usage: Dict[str, Any] = {
            "today_tokens": 0,
            "budget_tokens": 0,
            "calls_today": 0,
            "avg_latency_ms": 0,
            "fallback_rate": 0.0,
        }
        try:
            raw_budget = settings_map.get("ai_daily_token_budget", "")
            if raw_budget:
                ai_usage["budget_tokens"] = max(0, int(float(raw_budget)))
        except Exception:
            pass
        try:
            start_vn_utc = (
                datetime.datetime(today_vn.year, today_vn.month, today_vn.day, 0, 0, 0, tzinfo=VN_TZ)
                .astimezone(datetime.timezone.utc)
                .strftime("%Y-%m-%d %H:%M:%S")
            )
            u_row = _safe_fetchone(
                conn,
                """
                SELECT
                    COUNT(*) AS calls_cnt,
                    COALESCE(SUM(COALESCE(input_tokens, 0) + COALESCE(output_tokens, 0)), 0) AS total_toks,
                    COALESCE(AVG(COALESCE(latency_ms, 0)), 0) AS avg_lat,
                    COALESCE(SUM(CASE WHEN COALESCE(fallback_used, 0) = 1 THEN 1 ELSE 0 END), 0) AS fb_cnt
                FROM ai_usage_logs
                WHERE created_at >= ?
                """,
                (start_vn_utc,),
            )
            if u_row is not None:
                calls_cnt = int(u_row[0] or 0)
                fb_cnt = int(u_row[3] or 0)
                ai_usage["calls_today"] = calls_cnt
                ai_usage["today_tokens"] = int(u_row[1] or 0)
                ai_usage["avg_latency_ms"] = int(round(float(u_row[2] or 0))) if calls_cnt > 0 else 0
                ai_usage["fallback_rate"] = round((fb_cnt / float(calls_cnt)), 4) if calls_cnt > 0 else 0.0
        except Exception:
            pass

        # Proactive system alerts (delegates to maintenance.compute_system_alerts if available)
        alerts: List[Dict[str, Any]] = []
        try:
            from app import maintenance as _maint_mod
            alerts_fn = getattr(_maint_mod, "compute_system_alerts", None)
            if callable(alerts_fn):
                res_alerts = alerts_fn(conn)
                if isinstance(res_alerts, list):
                    alerts = res_alerts
        except Exception:
            alerts = []
        if not alerts:
            # Local safe fallback checks for stale webhooks (>48h) and recent AI error spikes
            if owntracks.get("ok") and owntracks.get("age_minutes") is not None and float(owntracks["age_minutes"]) > 48 * 60:
                alerts.append({
                    "kind": "stale_owntracks",
                    "code": "stale_owntracks",
                    "level": "warning",
                    "severity": "warning",
                    "source": "owntracks",
                    "message": f"OwnTracks GPS chưa cập nhật {round(float(owntracks['age_minutes']) / 60.0, 1)}h",
                })
            if apple_health.get("ok") and apple_health.get("days_ago") is not None and int(apple_health["days_ago"]) >= 2:
                alerts.append({
                    "kind": "stale_health",
                    "code": "health_stale",
                    "level": "warning",
                    "severity": "warning",
                    "source": "health",
                    "message": f"Health Sync đã trễ {apple_health['days_ago']} ngày",
                })
            try:
                err_row = _safe_fetchone(
                    conn,
                    "SELECT COUNT(*) FROM ai_usage_logs WHERE success = 0 AND created_at >= datetime('now', '-6 hours')",
                )
                if err_row and int(err_row[0] or 0) >= 3:
                    alerts.append({
                        "kind": "ai_error_spike",
                        "code": "ai_error_spike",
                        "level": "warning",
                        "severity": "warning",
                        "source": "ai",
                        "message": f"Phát hiện {int(err_row[0])} lỗi AI trong 6 giờ qua",
                    })
            except Exception:
                pass
        else:
            for al in alerts:
                if isinstance(al, dict):
                    al.setdefault("kind", al.get("code") or al.get("source") or "alert")
                    al.setdefault("severity", al.get("level") or "warning")

        return {
            "status": "ok",
            "backend": db_info.get("backend", "sqlite"),
            "timestamp": now_vn.isoformat(),
            "database": {
                "backend": db_info.get("backend", "sqlite"),
                "turso_enabled": turso_on,
                "turso_host": db_info.get("turso_host", ""),
                "schema_version": settings_map.get("schema_version", ""),
            },
            "owntracks": owntracks,
            "apple_health": apple_health,
            "sepay": sepay,
            "tomtom": tomtom,
            "telegram": telegram,
            "row_counts": row_counts,
            "ai_usage": ai_usage,
            "alerts": alerts,
            "worker_heartbeats": get_worker_heartbeats(),
        }
    finally:
        if owned_conn:
            conn.close()


def _format_age_vn(age_minutes: Optional[float]) -> str:
    if age_minutes is None:
        return "không rõ"
    if age_minutes < 1.0:
        return "vừa xong"
    if age_minutes < 60.0:
        return f"{int(round(age_minutes))} phút trước"
    hours = age_minutes / 60.0
    if hours < 24.0:
        return f"{hours:.1f} giờ trước"
    days = hours / 24.0
    return f"{days:.1f} ngày trước"


def format_system_status_for_telegram(conn: Any = None) -> str:
    """Format system health status as plain text for Telegram (no Markdown **)."""
    health = compute_system_health(conn)
    db = health.get("database", {})
    ot = health.get("owntracks", {})
    ah = health.get("apple_health", {})
    sp = health.get("sepay", {})
    tt = health.get("tomtom", {})
    tg = health.get("telegram", {})
    rc = health.get("row_counts", {})

    backend_label = "Turso Cloud" if db.get("turso_enabled") else "Local SQLite"
    host_suffix = f" ({db['turso_host']})" if db.get("turso_host") else ""
    schema_ver = db.get("schema_version") or "chưa ghi"

    if ot.get("ok"):
        age_txt = _format_age_vn(ot.get("age_minutes"))
        place_txt = f" | {ot['place_name']}" if ot.get("place_name") else ""
        batt_txt = f" | Pin {ot['battery']}%" if ot.get("battery") is not None else ""
        ot_line = f"{ot.get('latest_date', '')} {ot.get('latest_time', '')} ({age_txt}){place_txt}{batt_txt}".strip()
    else:
        ot_line = "Chưa có dữ liệu GPS"

    if ah.get("ok"):
        days_ago = ah.get("days_ago")
        ago_txt = "hôm nay" if days_ago == 0 else (f"{days_ago} ngày trước" if days_ago is not None else "")
        ago_part = f" ({ago_txt})" if ago_txt else ""
        ah_line = f"{ah.get('latest_date', '')}{ago_part} | {ah.get('steps', 0):,} bước"
    else:
        ah_line = "Chưa có dữ liệu sức khỏe"

    sepay_line = sp.get("last_sync") or ("Đã cấu hình, chưa đồng bộ" if sp.get("configured") else "Chưa cấu hình")
    tomtom_line = "Đã cấu hình" if tt.get("configured") else "Chưa cấu hình (dùng OSRM fallback)"
    tg_secret_line = "Đã bật xác thực" if tg.get("webhook_secret_configured") else "Chưa đặt TELEGRAM_WEBHOOK_SECRET"

    lines = [
        "Trạng thái hệ thống Life Hub OS",
        f"- Database: {backend_label}{host_suffix} | Schema: {schema_ver}",
        f"- OwnTracks GPS: {ot_line}",
        f"- Apple Health: {ah_line}",
        f"- SePay sync: {sepay_line}",
        f"- TomTom Traffic: {tomtom_line}",
        f"- Telegram Webhook Secret: {tg_secret_line}",
        (
            f"- Bản ghi: {rc.get('transactions', 0)} giao dịch, {rc.get('todos', 0)} todos, "
            f"{rc.get('habits', 0)} thói quen, {rc.get('location_points', 0)} GPS, "
            f"{rc.get('health_metrics', 0)} ngày sức khỏe, {rc.get('commute_sessions', 0)} chuyến bus"
        ),
    ]
    return "\n".join(lines)


@router.get("/api/system/health")
def get_system_health() -> Dict[str, Any]:
    use_cache = get_db_connection is _ORIG_GET_DB_CONNECTION
    now_mono = time.monotonic()
    if use_cache:
        with _HEALTH_SNAP_LOCK:
            if _HEALTH_SNAP_CACHE["data"] is not None and (now_mono - float(_HEALTH_SNAP_CACHE["ts"])) < _HEALTH_SNAP_TTL_SEC:
                return _HEALTH_SNAP_CACHE["data"]

    conn = get_db_connection()
    try:
        snap = compute_system_health(conn)
    finally:
        conn.close()

    if use_cache:
        with _HEALTH_SNAP_LOCK:
            _HEALTH_SNAP_CACHE["ts"] = now_mono
            _HEALTH_SNAP_CACHE["data"] = snap
    return snap


@router.get("/api/system/data-integrity")
def get_system_data_integrity() -> Dict[str, Any]:
    from app.core.data_audit import run_daily_data_integrity_audit

    conn = get_db_connection()
    try:
        return run_daily_data_integrity_audit(conn)
    finally:
        conn.close()
