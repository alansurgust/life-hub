from __future__ import annotations

import asyncio
from collections import OrderedDict
import csv
import datetime
import hashlib
import hmac
import io
import json
import logging
import math
import os
import re
import secrets
import threading
import time
import xml.etree.ElementTree as ET
import zipfile
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, BackgroundTasks, Body, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.database import cache_invalidate, get_db_connection

logger = logging.getLogger("life_hub.health")
router = APIRouter()
VN_TZ = datetime.timezone(datetime.timedelta(hours=7))
_ORIG_GET_DB_CONNECTION = get_db_connection

_HEALTH_SUMMARY_CACHE: OrderedDict = OrderedDict()
_HEALTH_SUMMARY_LOCK = threading.Lock()
_HEALTH_SUMMARY_TTL_SEC = 60.0
_HEALTH_SUMMARY_MAX_KEYS = 6


_HEALTH_WEBHOOK_DEDUP: OrderedDict = OrderedDict()
_HEALTH_WEBHOOK_DEDUP_LOCK = threading.Lock()
_HEALTH_WEBHOOK_DEDUP_TTL_SEC = 120.0
_DEFAULT_HEALTH_GOALS: Dict[str, Any] = {
    "steps_goal": 10000,
    "sleep_goal_min": 450,
    "calories_goal": 700,
    "water_goal_ml": 2000,
    "target_weight_kg": 0.0,
    "height_cm": 170.0,
}


def invalidate_health_summary_cache(broadcast: bool = False, action: str = "update") -> None:
    with _HEALTH_SUMMARY_LOCK:
        _HEALTH_SUMMARY_CACHE.clear()
    try:
        cache_invalidate("stats:bootstrap")
    except Exception:
        pass
    if broadcast:
        try:
            from app.main import sync_manager
            sync_manager.broadcast({
                "event": "data_changed",
                "tab": "health",
                "action": action,
                "timestamp": datetime.datetime.now(VN_TZ).isoformat(),
            })
        except Exception:
            pass


def _check_health_webhook_idempotency(key_material: str) -> bool:
    """Return True if this identical payload was already processed within 120s."""
    digest = hashlib.sha256(key_material.encode("utf-8", errors="ignore")).hexdigest()[:24]
    now_m = time.monotonic()
    with _HEALTH_WEBHOOK_DEDUP_LOCK:
        while _HEALTH_WEBHOOK_DEDUP:
            oldest_k, oldest_t = next(iter(_HEALTH_WEBHOOK_DEDUP.items()))
            if (now_m - oldest_t) > _HEALTH_WEBHOOK_DEDUP_TTL_SEC:
                _HEALTH_WEBHOOK_DEDUP.popitem(last=False)
            else:
                break
        if digest in _HEALTH_WEBHOOK_DEDUP:
            return True
        _HEALTH_WEBHOOK_DEDUP[digest] = now_m
        while len(_HEALTH_WEBHOOK_DEDUP) > 512:
            _HEALTH_WEBHOOK_DEDUP.popitem(last=False)
        return False


def _save_last_health_sync_meta(conn, source: str, date_iso: str, fields_updated: int = 0) -> None:
    try:
        meta = {
            "source": str(source or "webhook"),
            "date": date_iso,
            "at": datetime.datetime.now(VN_TZ).isoformat(),
            "fields": int(fields_updated),
        }
        conn.execute(
            "INSERT INTO settings (key, value) VALUES ('last_health_sync_meta', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (json.dumps(meta, ensure_ascii=False),),
        )
    except Exception:
        pass


def get_health_goals_config(conn) -> Dict[str, Any]:
    goals = dict(_DEFAULT_HEALTH_GOALS)
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = 'health_goals_json'").fetchone()
        if row and str(row["value"] or "").strip():
            parsed = json.loads(str(row["value"]))
            if isinstance(parsed, dict):
                for k in _DEFAULT_HEALTH_GOALS:
                    if parsed.get(k) is not None:
                        goals[k] = parsed[k]
    except Exception:
        pass

    # Dynamic water & calorie goals adjusted by today's workout_minutes
    today_iso = _get_vn_today().isoformat()
    wmin = 0
    try:
        tr = conn.execute("SELECT workout_minutes FROM health_metrics WHERE date = ?", (today_iso,)).fetchone()
        if tr and tr["workout_minutes"]:
            wmin = max(0, int(tr["workout_minutes"]))
    except Exception:
        wmin = 0
    base_water = int(goals.get("water_goal_ml") or 2000)
    base_cal = int(goals.get("calories_goal") or 700)
    goals["dynamic_water_goal_ml"] = base_water + min(1500, int(round((wmin / 30.0) * 350.0)))
    goals["dynamic_calorie_goal"] = base_cal + min(800, int(round(wmin * 6.0)))
    goals["today_workout_minutes"] = wmin
    return goals


def _get_vn_today() -> datetime.date:
    return datetime.datetime.now(VN_TZ).date()


def get_or_create_health_secret() -> str:
    env_sec = os.environ.get("HEALTH_WEBHOOK_SECRET", "").strip()
    if env_sec:
        return env_sec
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = 'health_webhook_secret'").fetchone()
        if row and str(row["value"] or "").strip():
            return str(row["value"]).strip()
        new_sec = secrets.token_urlsafe(18)
        conn.execute(
            "INSERT INTO settings (key, value) VALUES ('health_webhook_secret', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (new_sec,),
        )
        conn.commit()
        return new_sec
    finally:
        conn.close()


class HealthQuickLogPayload(BaseModel):
    date: Optional[str] = None
    water_ml: Optional[int] = Field(None, ge=0, le=20_000)
    add_water_ml: Optional[int] = Field(None, ge=1, le=5_000)
    weight_kg: Optional[float] = Field(None, ge=20.0, le=300.0)
    height_cm: Optional[float] = Field(None, ge=100.0, le=250.0)
    notes: Optional[str] = ""


class HealthGoalsPayload(BaseModel):
    steps_goal: Optional[int] = Field(None, ge=1000, le=100_000)
    sleep_goal_min: Optional[int] = Field(None, ge=240, le=720)
    calories_goal: Optional[int] = Field(None, ge=100, le=5000)
    water_goal_ml: Optional[int] = Field(None, ge=500, le=10_000)
    target_weight_kg: Optional[float] = Field(None, ge=0.0, le=300.0)
    height_cm: Optional[float] = Field(None, ge=100.0, le=250.0)


class ManualWorkoutPayload(BaseModel):
    date: Optional[str] = None
    start_time: str = "07:00"
    sport_type: str = "Workout"
    name: str = ""
    duration_min: int = Field(..., ge=1, le=1440)
    distance_km: float = Field(0.0, ge=0.0, le=500.0)
    calories: float = Field(0.0, ge=0.0, le=15_000.0)
    avg_hr: float = Field(0.0, ge=0.0, le=240.0)
    max_hr: float = Field(0.0, ge=0.0, le=240.0)


@router.post("/api/webhook/health-connect")
async def webhook_health_connect(request: Request, payload: Dict[str, Any] = Body(...)):
    """Bridge webhook for Android Health Connect payloads (sleep_stages, moving_time, spo2, vo2max, workouts)."""
    if not await asyncio.to_thread(_verify_health_request, request):
        raise HTTPException(status_code=401, detail="Invalid health webhook secret")
    if not isinstance(payload, dict) or not payload:
        raise HTTPException(status_code=400, detail="Empty Health Connect payload")

    norm_payload = dict(payload)
    norm_payload.setdefault("source", "health_connect")
    if norm_payload.get("moving_time") is not None and norm_payload.get("workout_minutes") is None:
        mt = _parse_float(norm_payload.get("moving_time"))
        if mt is not None:
            norm_payload["workout_minutes"] = int(round(mt / 60.0)) if mt > 300 else int(round(mt))

    workouts_in = payload.get("workouts") if isinstance(payload.get("workouts"), list) else []

    def _persist_hc() -> Tuple[Dict[str, Any], List[str], int]:
        conn = get_db_connection()
        try:
            merged, ticked = upsert_health_metrics(conn, norm_payload)
            w_saved = 0
            for idx, w in enumerate(workouts_in[:20]):
                if not isinstance(w, dict):
                    continue
                w_date = _normalize_date(w.get("date") or merged["date"])
                w_start = _parse_hhmm(w.get("start_time")) or "07:00"
                wid = str(w.get("id") or w.get("uid") or f"hc:{w_date}:{w_start}:{idx}")
                dur_s = int(_parse_int(w.get("duration_sec")) or ((_parse_int(w.get("duration_min")) or 0) * 60))
                dist_m = float(_parse_float(w.get("distance_m")) or ((_parse_float(w.get("distance_km")) or 0.0) * 1000.0))
                cal = float(_parse_float(w.get("calories")) or 0.0)
                avg_hr = float(_parse_float(w.get("avg_hr")) or 0.0)
                max_hr = float(_parse_float(w.get("max_hr")) or 0.0)
                try:
                    conn.execute(
                        """
                        INSERT INTO health_workouts (
                            strava_id, date, start_time, sport_type, name, duration_sec, distance_m,
                            calories, avg_hr, max_hr, source, raw_json, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'health_connect', ?, CURRENT_TIMESTAMP)
                        ON CONFLICT(strava_id) DO UPDATE SET
                            duration_sec = excluded.duration_sec,
                            distance_m = excluded.distance_m,
                            calories = excluded.calories,
                            avg_hr = excluded.avg_hr,
                            max_hr = excluded.max_hr,
                            raw_json = excluded.raw_json,
                            updated_at = CURRENT_TIMESTAMP
                        """,
                        (
                            wid, w_date, w_start,
                            str(w.get("sport_type") or "Workout"),
                            str(w.get("name") or w.get("sport_type") or "Health Connect Workout"),
                            dur_s, dist_m, cal, avg_hr, max_hr,
                            json.dumps(w, ensure_ascii=False)[:4000],
                        ),
                    )
                    w_saved += 1
                except Exception as _exc:
                    logger.debug("Ignored error in app/routers/health.py: %s", _exc)
            _save_last_health_sync_meta(conn, str(norm_payload.get("source") or "health_connect"), merged["date"], len(norm_payload))
            conn.commit()
            return merged, ticked, w_saved
        finally:
            conn.close()

    merged, ticked, workouts_saved = await asyncio.to_thread(_persist_hc)
    invalidate_health_summary_cache(broadcast=True, action="health_connect_sync")
    return {
        "status": "ok",
        "date": merged["date"],
        "spo2": _parse_float(payload.get("spo2")),
        "vo2max": _parse_float(payload.get("vo2max")),
        "workouts_saved": workouts_saved,
        "metrics": merged,
        "auto_ticked_habits": ticked,
    }


def _haversine_m_health(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    import math as _m
    r = 6371000.0
    p1, p2 = _m.radians(lat1), _m.radians(lat2)
    dp, dl = _m.radians(lat2 - lat1), _m.radians(lon2 - lon1)
    a = _m.sin(dp / 2.0) ** 2 + _m.cos(p1) * _m.cos(p2) * (_m.sin(dl / 2.0) ** 2)
    return 2.0 * r * _m.atan2(_m.sqrt(a), _m.sqrt(max(0.0, 1.0 - a)))


def _parse_gpx_track_xml(xml_bytes: bytes) -> Dict[str, Any]:
    root = ET.fromstring(xml_bytes.decode("utf-8", errors="replace"))
    pts: List[Tuple[float, float, Optional[float], Optional[float]]] = []
    name_txt = ""
    for el in root.iter():
        if el.tag.endswith("name") and not name_txt and (el.text or "").strip():
            name_txt = (el.text or "").strip()
        if el.tag.endswith("trkpt"):
            try:
                lat = float(el.attrib["lat"])
                lon = float(el.attrib["lon"])
            except Exception:
                continue
            ele: Optional[float] = None
            ts_sec: Optional[float] = None
            for child in el:
                if child.tag.endswith("ele") and child.text:
                    try:
                        ele = float(child.text.strip())
                    except Exception as _exc:
                        logger.debug("Ignored error in app/routers/health.py: %s", _exc)
                elif child.tag.endswith("time") and child.text:
                    try:
                        dt = datetime.datetime.fromisoformat(child.text.strip().replace("Z", "+00:00"))
                        ts_sec = dt.timestamp()
                    except Exception as _exc:
                        logger.debug("Ignored error in app/routers/health.py: %s", _exc)
            pts.append((lat, lon, ele, ts_sec))

    if len(pts) < 2:
        raise ValueError("GPX track must contain at least 2 trackpoints")

    total_m = 0.0
    elev_gain = 0.0
    splits: List[Dict[str, Any]] = []
    split_km = 1
    split_start_t = pts[0][3]
    for i in range(1, len(pts)):
        d = _haversine_m_health(pts[i - 1][0], pts[i - 1][1], pts[i][0], pts[i][1])
        dt_s = (pts[i][3] - pts[i - 1][3]) if (pts[i][3] is not None and pts[i - 1][3] is not None) else None
        is_sane_jump = (d / float(dt_s) * 3.6 <= 120.0) if (dt_s is not None and dt_s > 0) else (d <= 2000.0)
        if is_sane_jump:
            total_m += d
        if pts[i][2] is not None and pts[i - 1][2] is not None:
            de = float(pts[i][2]) - float(pts[i - 1][2])
            if 0.0 < de < 50.0:
                elev_gain += de
        if total_m >= split_km * 1000.0:
            t_cur = pts[i][3]
            dur_s = int(round(t_cur - split_start_t)) if (t_cur is not None and split_start_t is not None and t_cur > split_start_t) else 0
            splits.append({"km": split_km, "time_sec": dur_s})
            split_start_t = t_cur
            split_km = max(split_km + 1, int(total_m // 1000.0) + 1)

    t0 = next((p[3] for p in pts if p[3] is not None), None)
    t1 = next((p[3] for p in reversed(pts) if p[3] is not None), None)
    duration_sec = max(0, int(round(t1 - t0))) if (t0 is not None and t1 is not None and t1 >= t0) else 0
    if t0 is not None:
        dt_start = datetime.datetime.fromtimestamp(t0, tz=datetime.timezone.utc).astimezone(VN_TZ)
        date_iso = dt_start.strftime("%Y-%m-%d")
        start_hhmm = dt_start.strftime("%H:%M")
    else:
        date_iso = _get_vn_today().isoformat()
        start_hhmm = "06:30"

    max_pts = 280
    if len(pts) > max_pts:
        step = (len(pts) - 1) / float(max_pts - 1)
        sampled = [[round(pts[int(round(i * step))][0], 6), round(pts[int(round(i * step))][1], 6)] for i in range(max_pts - 1)]
        sampled.append([round(pts[-1][0], 6), round(pts[-1][1], 6)])
    else:
        sampled = [[round(p[0], 6), round(p[1], 6)] for p in pts]

    return {
        "name": name_txt or "GPX Workout",
        "date": date_iso,
        "start_time": start_hhmm,
        "duration_sec": duration_sec,
        "distance_m": round(total_m, 1),
        "elevation_gain_m": round(elev_gain, 1),
        "point_count": len(pts),
        "track": sampled,
        "splits": splits[:30],
    }


@router.post("/api/health/workouts/upload-track")
async def upload_health_workout_track(
    file: UploadFile = File(...),
    sport_type: str = Form("Run"),
    name: str = Form(""),
):
    max_gpx_bytes = 10 * 1024 * 1024
    raw_bytes = await file.read(max_gpx_bytes + 1)
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded GPX file is empty")
    if len(raw_bytes) > max_gpx_bytes:
        raise HTTPException(status_code=413, detail="GPX file too large (max 10MB)")

    try:
        parsed = await asyncio.to_thread(_parse_gpx_track_xml, raw_bytes)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid GPX XML: {exc}")

    w_name = (name or "").strip() or parsed["name"]
    w_sport = (sport_type or "Run").strip() or "Run"
    sid = f"gpx:{parsed['date']}:{parsed['start_time']}:{int(parsed['distance_m'])}"
    raw_obj = {
        "map_source": "gpx_upload",
        "mi_fitness_track": parsed["track"],
        "total_elevation_gain": parsed["elevation_gain_m"],
        "splits": parsed["splits"],
    }

    def _save_gpx_workout() -> None:
        conn = get_db_connection()
        try:
            conn.execute(
                """
                INSERT INTO health_workouts (
                    strava_id, date, start_time, sport_type, name, duration_sec, distance_m,
                    calories, avg_hr, max_hr, source, raw_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0, 0, 'gpx', ?, CURRENT_TIMESTAMP)
                ON CONFLICT(strava_id) DO UPDATE SET
                    sport_type = excluded.sport_type,
                    name = excluded.name,
                    duration_sec = excluded.duration_sec,
                    distance_m = excluded.distance_m,
                    raw_json = excluded.raw_json,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    sid, parsed["date"], parsed["start_time"], w_sport, w_name,
                    parsed["duration_sec"], parsed["distance_m"],
                    json.dumps(raw_obj, ensure_ascii=False),
                ),
            )
            conn.commit()
        finally:
            conn.close()

    await asyncio.to_thread(_save_gpx_workout)
    invalidate_health_summary_cache()
    return {
        "status": "ok",
        "strava_id": sid,
        "name": w_name,
        "sport_type": w_sport,
        "date": parsed["date"],
        "start_time": parsed["start_time"],
        "duration_sec": parsed["duration_sec"],
        "distance_km": round(parsed["distance_m"] / 1000.0, 2),
        "elevation_gain_m": parsed["elevation_gain_m"],
        "splits": parsed["splits"],
        "point_count": parsed["point_count"],
    }


def compute_health_anomalies(conn) -> Dict[str, Any]:
    """Detect RHR spike (>7 bpm vs 7d avg), 3-night sleep deficit (<6h), or step drop (>40%)."""
    rows = [
        dict(r)
        for r in conn.execute(
            "SELECT date, steps, sleep_minutes, resting_hr, avg_hr FROM health_metrics ORDER BY date DESC LIMIT 10"
        ).fetchall()
    ]
    anomalies: List[Dict[str, Any]] = []
    if not rows:
        return {"has_anomalies": False, "anomalies": []}

    latest = rows[0]
    baseline = rows[1:8]

    # 1. Resting HR spike > 7 bpm vs trailing 7d avg (strictly separate resting_hr from avg_hr)
    latest_has_rhr = int(latest.get("resting_hr") or 0) > 0
    if latest_has_rhr:
        latest_rhr = int(latest.get("resting_hr") or 0)
        base_rhrs = [int(r.get("resting_hr") or 0) for r in baseline if int(r.get("resting_hr") or 0) > 0]
    else:
        latest_rhr = int(latest.get("avg_hr") or 0)
        base_rhrs = [int(r.get("avg_hr") or 0) for r in baseline if int(r.get("avg_hr") or 0) > 0]
    rhr_elevated = False
    if latest_rhr > 0 and len(base_rhrs) >= 2:
        avg_rhr = sum(base_rhrs) / float(len(base_rhrs))
        delta_rhr = round(latest_rhr - avg_rhr, 1)
        if delta_rhr > 7.0:
            rhr_elevated = True
            anomalies.append({
                "kind": "rhr_spike",
                "severity": "warning",
                "date": latest["date"],
                "value": latest_rhr,
                "baseline": round(avg_rhr, 1),
                "message": f"Nhịp tim nghỉ tăng +{delta_rhr} bpm ({latest_rhr} vs TB {avg_rhr:.0f} bpm) — cân nhắc nghỉ ngơi.",
            })

    # 2. 3-night consecutive sleep deficit (< 360 min / 6h)
    sleep_rows = [r for r in rows if int(r.get("sleep_minutes") or 0) > 0][:3]
    sleep_deficit_3d = False
    if len(sleep_rows) == 3 and all(int(r.get("sleep_minutes") or 0) < 360 for r in sleep_rows):
        sleep_deficit_3d = True
        avg_slp = int(round(sum(int(r["sleep_minutes"]) for r in sleep_rows) / 3.0))
        anomalies.append({
            "kind": "sleep_deficit_3d",
            "severity": "critical",
            "date": sleep_rows[0]["date"],
            "value": avg_slp,
            "baseline": 420,
            "message": f"Thiếu ngủ 3 đêm liên tiếp (<6h/đêm, TB {_format_sleep_vn(avg_slp)}).",
        })

    # 2b. Illness or overtraining risk: RHR spike combined with sleep deficit or high recent workout load
    if rhr_elevated and (sleep_deficit_3d or int(latest.get("sleep_minutes") or 420) < 390):
        anomalies.append({
            "kind": "illness_or_overtraining_risk",
            "severity": "critical",
            "date": latest["date"],
            "value": latest_rhr,
            "baseline": 390,
            "message": "Cảnh báo quá tải / suy giảm phục hồi (nhịp tim nghỉ tăng cao kèm thiếu ngủ) — ưu tiên nghỉ ngơi hôm nay.",
        })

    # 3. Step drop > 40% vs trailing 7d avg
    latest_steps = int(latest.get("steps") or 0)
    base_steps = [int(r.get("steps") or 0) for r in baseline if int(r.get("steps") or 0) > 0]
    if latest_steps > 0 and len(base_steps) >= 3:
        avg_steps = sum(base_steps) / float(len(base_steps))
        if avg_steps >= 2000 and latest_steps < avg_steps * 0.6:
            drop_pct = int(round(((avg_steps - latest_steps) / avg_steps) * 100.0))
            anomalies.append({
                "kind": "step_drop",
                "severity": "info",
                "date": latest["date"],
                "value": latest_steps,
                "baseline": int(round(avg_steps)),
                "message": f"Số bước giảm {drop_pct}% so với TB 7 ngày ({latest_steps:,} vs {int(round(avg_steps)):,}).",
            })

    return {"has_anomalies": bool(anomalies), "anomalies": anomalies}


@router.get("/api/health/anomalies")
def get_health_anomalies():
    conn = get_db_connection()
    try:
        return compute_health_anomalies(conn)
    finally:
        conn.close()


def compute_readiness_score(conn) -> Dict[str, Any]:
    """Compute 0-100 Readiness Score combining sleep debt, resting HR trend, and recent workout load."""
    rows = [
        dict(r)
        for r in conn.execute(
            "SELECT date, sleep_minutes, resting_hr, avg_hr, workout_minutes, sleep_stages "
            "FROM health_metrics ORDER BY date DESC LIMIT 10"
        ).fetchall()
    ]
    if not rows:
        return {"score": 0, "band": "Recovery", "label_vi": "Chưa có dữ liệu", "breakdown": {"sleep": 0, "rhr": 0, "load": 0}}

    latest = rows[0]
    sleep_vals = [int(r.get("sleep_minutes") or 0) for r in rows[:7] if int(r.get("sleep_minutes") or 0) > 0]
    latest_sleep = int(latest.get("sleep_minutes") or 0) or (sleep_vals[0] if sleep_vals else 0)
    sleep_debt_min = sum(max(0, 450 - sv) for sv in sleep_vals)

    # Sleep component (45 pts)
    sleep_pts = min(45, int(round((latest_sleep / 450.0) * 45.0))) if latest_sleep > 0 else 20
    if sleep_debt_min >= 180:
        sleep_pts = max(10, sleep_pts - min(12, sleep_debt_min // 45))

    # Resting HR component (35 pts)
    rhr_vals = [int(r.get("resting_hr") or 0) for r in rows[1:8] if int(r.get("resting_hr") or 0) > 0]
    cur_rhr = int(latest.get("resting_hr") or 0)
    if cur_rhr > 0 and rhr_vals:
        base_rhr = sum(rhr_vals) / float(len(rhr_vals))
        diff = cur_rhr - base_rhr
        if diff <= 1.5:
            rhr_pts = 35
        elif diff <= 4.0:
            rhr_pts = 28
        elif diff <= 7.0:
            rhr_pts = 20
        else:
            rhr_pts = 10
    elif cur_rhr > 0:
        rhr_pts = 32 if 45 <= cur_rhr <= 72 else 24
    else:
        rhr_pts = 25

    # Workout load balance component (20 pts)
    recent_wmin = sum(int(r.get("workout_minutes") or 0) for r in rows[:3])
    if recent_wmin <= 180:
        load_pts = 20
    elif recent_wmin <= 300:
        load_pts = 15
    else:
        load_pts = 10

    score = max(0, min(100, sleep_pts + rhr_pts + load_pts))
    if score >= 80:
        band, label_vi = "Peak", "Sẵn sàng cao"
    elif score >= 60:
        band, label_vi = "Moderate", "Ổn định"
    else:
        band, label_vi = "Recovery", "Cần phục hồi"

    return {
        "score": score,
        "band": band,
        "label_vi": label_vi,
        "sleep_debt_7d_min": sleep_debt_min,
        "breakdown": {"sleep": sleep_pts, "rhr": rhr_pts, "load": load_pts},
    }


@router.get("/api/health/readiness")
def get_health_readiness():
    conn = get_db_connection()
    try:
        return compute_readiness_score(conn)
    finally:
        conn.close()


@router.get("/api/health/goals")
def get_health_goals():
    conn = get_db_connection()
    try:
        return {"status": "ok", "goals": get_health_goals_config(conn)}
    finally:
        conn.close()


@router.put("/api/health/goals")
def update_health_goals(payload: HealthGoalsPayload):
    conn = get_db_connection()
    try:
        current = get_health_goals_config(conn)
        updated = {k: current.get(k, v) for k, v in _DEFAULT_HEALTH_GOALS.items()}
        for k in _DEFAULT_HEALTH_GOALS:
            val = getattr(payload, k, None)
            if val is not None:
                updated[k] = val
        conn.execute(
            "INSERT INTO settings (key, value) VALUES ('health_goals_json', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (json.dumps(updated, ensure_ascii=False),),
        )
        conn.commit()
        final_goals = get_health_goals_config(conn)
    finally:
        conn.close()
    invalidate_health_summary_cache(broadcast=True, action="goals_update")
    return {"status": "ok", "goals": final_goals}


@router.get("/api/health/body-composition")
def get_health_body_composition(days: int = Query(90, ge=7, le=730)):
    since_iso = (_get_vn_today() - datetime.timedelta(days=days)).isoformat()
    conn = get_db_connection()
    try:
        goals = get_health_goals_config(conn)
        height_cm = float(goals.get("height_cm") or 170.0)
        cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(health_metrics)").fetchall()}
        if "weight_kg" in cols:
            rows = conn.execute(
                "SELECT date, weight_kg FROM health_metrics WHERE date >= ? AND COALESCE(weight_kg, 0) > 0 ORDER BY date ASC",
                (since_iso,),
            ).fetchall()
            series = [{"date": str(r["date"]), "weight_kg": round(float(r["weight_kg"]), 2)} for r in rows]
        else:
            series = []
    finally:
        conn.close()

    # 7-point moving average
    for idx, item in enumerate(series):
        window = series[max(0, idx - 6) : idx + 1]
        item["ma_7"] = round(sum(x["weight_kg"] for x in window) / float(len(window)), 2)

    latest_w = series[-1]["weight_kg"] if series else 0.0
    bmi = round(latest_w / ((height_cm / 100.0) ** 2), 1) if (latest_w > 0 and height_cm > 0) else 0.0
    return {
        "days": days,
        "height_cm": height_cm,
        "latest_weight_kg": latest_w,
        "bmi": bmi,
        "series": series,
    }


@router.post("/api/health/quick-log")
def post_health_quick_log(payload: HealthQuickLogPayload):
    if payload.weight_kg is not None and not math.isfinite(payload.weight_kg):
        raise HTTPException(status_code=400, detail="Invalid weight_kg")
    if (
        payload.water_ml is None
        and payload.add_water_ml is None
        and payload.weight_kg is None
        and payload.height_cm is None
        and not (payload.notes or "").strip()
    ):
        raise HTTPException(status_code=400, detail="Provide water_ml, add_water_ml, weight_kg, or notes")

    date_iso = _normalize_date(payload.date)
    conn = get_db_connection()
    try:
        existing = conn.execute("SELECT * FROM health_metrics WHERE date = ?", (date_iso,)).fetchone()
        if not existing:
            init_water = int(payload.water_ml or 0) if payload.water_ml is not None else 0
            upsert_health_metrics(conn, {"date": date_iso, "water_ml": init_water, "source": "manual"})

        cols = set()
        try:
            cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(health_metrics)").fetchall()}
        except Exception:
            cols = {"water_ml", "raw_json"}

        updates: List[str] = []
        params: List[Any] = []
        if payload.add_water_ml is not None:
            updates.append("water_ml = MIN(20000, COALESCE(water_ml, 0) + ?)")
            params.append(int(payload.add_water_ml))
        elif payload.water_ml is not None:
            updates.append("water_ml = ?")
            params.append(max(0, int(payload.water_ml)))

        if payload.weight_kg is not None and "weight_kg" in cols:
            updates.append("weight_kg = ?")
            params.append(round(float(payload.weight_kg), 2))

        if payload.height_cm is not None:
            try:
                cur_g = get_health_goals_config(conn)
                g_save = {k: cur_g.get(k, v) for k, v in _DEFAULT_HEALTH_GOALS.items()}
                g_save["height_cm"] = round(float(payload.height_cm), 1)
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES ('health_goals_json', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (json.dumps(g_save, ensure_ascii=False),),
                )
            except Exception:
                pass

        notes_clean = (payload.notes or "").strip()
        if notes_clean or (payload.weight_kg is not None and "weight_kg" not in cols):
            cur_raw: Dict[str, Any] = {}
            if existing and dict(existing).get("raw_json"):
                try:
                    parsed_r = json.loads(str(dict(existing)["raw_json"]))
                    if isinstance(parsed_r, dict):
                        cur_raw = parsed_r
                except Exception:
                    cur_raw = {}
            if payload.weight_kg is not None:
                cur_raw["weight_kg"] = round(float(payload.weight_kg), 2)
            if notes_clean:
                cur_raw["notes"] = notes_clean
            updates.append("raw_json = ?")
            params.append(json.dumps(cur_raw, ensure_ascii=False)[:4000])

        if updates:
            updates.append("updated_at = CURRENT_TIMESTAMP")
            params.append(date_iso)
            conn.execute(f"UPDATE health_metrics SET {', '.join(updates)} WHERE date = ?", params)

        row_after = dict(conn.execute("SELECT * FROM health_metrics WHERE date = ?", (date_iso,)).fetchone())
        ticked = _auto_tick_health_habits(conn, date_iso, row_after)
        conn.commit()
        invalidate_health_summary_cache(broadcast=True, action="quick_log")
        return {
            "status": "ok",
            "date": date_iso,
            "water_ml": int(row_after.get("water_ml") or 0),
            "weight_kg": row_after.get("weight_kg") if "weight_kg" in row_after else payload.weight_kg,
            "auto_ticked_habits": ticked,
        }
    finally:
        conn.close()


def compute_health_personal_records(conn) -> Dict[str, Any]:
    """Compute personal records across steps and workouts (best day, best 7d steps, longest workout, fastest 1K/5K/10K)."""
    step_rows = [
        dict(r)
        for r in conn.execute("SELECT date, steps FROM health_metrics WHERE steps > 0 ORDER BY date ASC").fetchall()
    ]
    best_day_steps: Optional[Dict[str, Any]] = None
    best_week_steps: Optional[Dict[str, Any]] = None
    if step_rows:
        top_day = max(step_rows, key=lambda x: int(x["steps"] or 0))
        best_day_steps = {"date": top_day["date"], "steps": int(top_day["steps"] or 0)}

        # Rolling 7-day calendar window via O(N) two-pointer sliding window
        parsed_steps = []
        for sr in step_rows:
            try:
                parsed_steps.append((datetime.date.fromisoformat(str(sr["date"])[:10]), int(sr["steps"] or 0)))
            except Exception:
                continue
        best_w_sum = 0
        best_w_end = ""
        left = 0
        running_sum = 0
        for right, (d_end, st_val) in enumerate(parsed_steps):
            running_sum += st_val
            w_start = d_end - datetime.timedelta(days=6)
            while left <= right and parsed_steps[left][0] < w_start:
                running_sum -= parsed_steps[left][1]
                left += 1
            if running_sum > best_w_sum:
                best_w_sum = running_sum
                best_w_end = d_end.isoformat()
        if best_w_sum > 0:
            best_week_steps = {"end_date": best_w_end, "steps": best_w_sum}

    w_rows: List[Dict[str, Any]] = []
    try:
        w_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT strava_id, date, sport_type, name, duration_sec, distance_m FROM health_workouts ORDER BY date DESC"
            ).fetchall()
        ]
    except Exception:
        w_rows = []

    longest_workout: Optional[Dict[str, Any]] = None
    farthest_workout: Optional[Dict[str, Any]] = None
    fastest_1k: Optional[Dict[str, Any]] = None
    fastest_5k: Optional[Dict[str, Any]] = None
    fastest_10k: Optional[Dict[str, Any]] = None

    if w_rows:
        top_dur = max(w_rows, key=lambda x: int(x.get("duration_sec") or 0))
        if int(top_dur.get("duration_sec") or 0) > 0:
            longest_workout = {
                "date": top_dur["date"],
                "name": top_dur["name"] or top_dur["sport_type"],
                "duration_sec": int(top_dur["duration_sec"]),
                "distance_km": round(float(top_dur.get("distance_m") or 0) / 1000.0, 2),
            }
        top_dist = max(w_rows, key=lambda x: float(x.get("distance_m") or 0))
        if float(top_dist.get("distance_m") or 0) > 0:
            farthest_workout = {
                "date": top_dist["date"],
                "name": top_dist["name"] or top_dist["sport_type"],
                "distance_km": round(float(top_dist["distance_m"]) / 1000.0, 2),
                "duration_sec": int(top_dist.get("duration_sec") or 0),
            }

        def _best_pace_for(min_m: float, target_m: float) -> Optional[Dict[str, Any]]:
            cands = [
                w for w in w_rows
                if float(w.get("distance_m") or 0) >= min_m
                and int(w.get("duration_sec") or 0) > 0
                and str(w.get("sport_type") or "").lower() in ("run", "trailrun", "virtualrun", "walk", "hike")
            ]
            if not cands:
                return None
            best = min(cands, key=lambda w: float(w["duration_sec"]) / float(w["distance_m"]))
            est_sec = int(round((float(best["duration_sec"]) / float(best["distance_m"])) * target_m))
            mins, secs = divmod(est_sec, 60)
            hrs, mins = divmod(mins, 60)
            label = f"{hrs}:{mins:02d}:{secs:02d}" if hrs > 0 else f"{mins}:{secs:02d}"
            return {
                "date": best["date"],
                "name": best["name"] or best["sport_type"],
                "estimated_sec": est_sec,
                "time_label": label,
            }

        fastest_1k = _best_pace_for(1000.0, 1000.0)
        fastest_5k = _best_pace_for(4800.0, 5000.0)
        fastest_10k = _best_pace_for(9600.0, 10000.0)

    return {
        "best_day_steps": best_day_steps,
        "best_week_steps": best_week_steps,
        "longest_workout": longest_workout,
        "farthest_workout": farthest_workout,
        "fastest_1k": fastest_1k,
        "fastest_5k": fastest_5k,
        "fastest_10k": fastest_10k,
        "total_workouts": len(w_rows),
    }


@router.get("/api/health/prs")
def get_health_prs():
    conn = get_db_connection()
    try:
        return compute_health_personal_records(conn)
    finally:
        conn.close()


def _verify_health_request(request: Request) -> bool:
    expected = get_or_create_health_secret()
    if not expected:
        return False

    h_sec = (request.headers.get("X-Health-Secret") or "").strip()
    if h_sec and hmac.compare_digest(h_sec, expected):
        return True

    auth = (request.headers.get("Authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        tok = auth[7:].strip()
        if tok and hmac.compare_digest(tok, expected):
            return True

    return False


def _parse_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip()
    if not s:
        return None
    # Remove thousands separators like 10,245 or 10.245 when followed by 3 digits and no decimal
    cleaned = s.replace("\u00a0", " ")
    # Extract first numeric token
    m = re.search(r"-?\d[\d.,]*", cleaned)
    if not m:
        return None
    num_str = m.group(0)
    # Handle comma thousands separator (e.g. "10,245" or "10,245.5")
    if "," in num_str and "." in num_str:
        num_str = num_str.replace(",", "")
    elif "," in num_str:
        parts = num_str.split(",")
        if len(parts[-1]) == 3 and len(parts) >= 2:
            num_str = num_str.replace(",", "")
        else:
            num_str = num_str.replace(",", ".")
    elif num_str.count(".") >= 2:
        num_str = num_str.replace(".", "")
    try:
        return float(num_str)
    except Exception:
        return None


def _parse_int(val: Any) -> Optional[int]:
    f = _parse_float(val)
    if f is None:
        return None
    return int(round(f))


def _parse_hhmm(val: Any) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    if not s:
        return ""
    # Match HH:MM (optional :SS) with optional AM/PM or Vietnamese SA/CH
    m = re.search(r"\b(\d{1,2}):(\d{2})(?::\d{2})?\s*(AM|PM|am|pm|SA|CH|sa|ch)?\b", s)
    if not m:
        return ""
    hour = int(m.group(1))
    minute = int(m.group(2))
    ampm = (m.group(3) or "").upper()
    if ampm in ("PM", "CH") and hour < 12:
        hour += 12
    elif ampm in ("AM", "SA") and hour == 12:
        hour = 0
    if hour < 0 or hour > 23 or minute < 0 or minute > 59:
        return ""
    return f"{hour:02d}:{minute:02d}"


def _parse_hhmm_extremum(val: Any, pick: str = "first") -> str:
    """Parse single or newline-delimited HH:MM timestamps, picking the night's true bed or wake bound."""
    if val is None:
        return ""
    s = str(val).strip()
    if not s:
        return ""
    lines = [ln.strip() for ln in re.split(r"[\r\n,;]+", s) if ln.strip()]
    parsed = [p for p in (_parse_hhmm(ln) for ln in lines) if p]
    if not parsed:
        return _parse_hhmm(s)
    if len(parsed) == 1 or pick == "first":
        return parsed[0]
    if pick == "earliest_sleep":
        # Anchor evening bedtimes (>= 18:00) ahead of post-midnight times so 23:10 beats 04:54
        return min(parsed, key=lambda t: (0 if int(t[:2]) >= 18 else 1, t))
    if pick == "latest_wake":
        return max(parsed)
    return parsed[0]


def _format_sleep_vn(minutes: int) -> str:
    m = int(minutes or 0)
    if m <= 0:
        return "--"
    h = m // 60
    rem = m % 60
    if h > 0 and rem > 0:
        return f"{h} giờ {rem} phút"
    if h > 0:
        return f"{h} giờ"
    return f"{rem} phút"


def _format_sleep_en(minutes: int) -> str:
    m = int(minutes or 0)
    if m <= 0:
        return "--"
    h = m // 60
    rem = m % 60
    if h > 0 and rem > 0:
        return f"{h}h {rem}m"
    if h > 0:
        return f"{h}h"
    return f"{rem}m"


def _calc_sleep_minutes_from_window(bed_time: str, wake_time: str) -> int:
    bed = _parse_hhmm(bed_time)
    wake = _parse_hhmm(wake_time)
    if not bed or not wake:
        return 0
    try:
        bh, bm = bed.split(":", 1)
        wh, wm = wake.split(":", 1)
        bed_min = int(bh) * 60 + int(bm)
        wake_min = int(wh) * 60 + int(wm)
        if wake_min <= bed_min:
            wake_min += 1440
        diff = wake_min - bed_min
        return diff if 30 <= diff <= 960 else 0
    except Exception:
        return 0


def _normalize_date(val: Any) -> str:
    if val is not None:
        s = str(val).strip()
        m = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", s)
        if m:
            try:
                return datetime.date.fromisoformat(m.group(1)).isoformat()
            except Exception as _exc:
                logger.debug("Ignored error in app/routers/health.py: %s", _exc)
        m2 = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b", s)
        if m2:
            a, b, y = int(m2.group(1)), int(m2.group(2)), int(m2.group(3))
            if y < 100:
                y += 2000
            for mo, d in ((b, a), (a, b)):
                try:
                    return datetime.date(y, mo, d).isoformat()
                except ValueError:
                    continue
    return _get_vn_today().isoformat()


def _parse_hr_series(val: Any) -> List[Dict[str, Any]]:
    """Parse intraday heart rate series from JSON list or newline-separated Apple Shortcuts text."""
    points: List[Dict[str, Any]] = []
    if val is None or val == "":
        return points

    items: List[Any] = []
    if isinstance(val, list):
        items = val
    elif isinstance(val, str):
        s = val.strip()
        if not s:
            return points
        if s.startswith("["):
            try:
                parsed = json.loads(s)
                if isinstance(parsed, list):
                    items = parsed
            except Exception:
                items = []
        if not items:
            items = [line.strip() for line in re.split(r"[\r\n;]+", s) if line.strip()]
    else:
        return points

    for idx, item in enumerate(items):
        t_str = ""
        bpm_val: Optional[int] = None
        min_val: Optional[int] = None
        max_val: Optional[int] = None
        if isinstance(item, dict):
            t_str = _parse_hhmm(item.get("t") or item.get("time") or item.get("date"))
            bpm_val = _parse_int(item.get("bpm") if item.get("bpm") is not None else item.get("hr"))
            min_val = _parse_int(item.get("min"))
            max_val = _parse_int(item.get("max"))
            if bpm_val is None and min_val is not None and max_val is not None:
                bpm_val = int(round((min_val + max_val) / 2.0))
        elif isinstance(item, (int, float)):
            bpm_val = int(round(float(item)))
        elif isinstance(item, str):
            line = item.strip()
            t_str = _parse_hhmm(line)
            # Strip HH:MM(:SS) before extracting bpm number
            cleaned = re.sub(r"\b\d{1,2}:\d{2}(?::\d{2})?\s*(?:AM|PM|am|pm)?\b", " ", line)
            bpm_val = _parse_int(cleaned)

        if bpm_val is not None and 25 <= bpm_val <= 240:
            if not t_str:
                hour = min(23, idx)
                t_str = f"{hour:02d}:00"
            lo = min_val if (min_val is not None and 25 <= min_val <= 240) else bpm_val
            hi = max_val if (max_val is not None and 25 <= max_val <= 240) else bpm_val
            points.append({"t": t_str, "min": min(lo, hi), "max": max(lo, hi), "bpm": bpm_val})

    points.sort(key=lambda p: p["t"])
    return points


def _parse_hr_pairs(times_val: Any, values_val: Any) -> List[Dict[str, Any]]:
    """Zip parallel hr_times & hr_values and aggregate per hour into {t, min, max, bpm}."""
    if not times_val or not values_val:
        return []
    t_lines = [x.strip() for x in re.split(r"[\r\n;]+", str(times_val)) if x.strip()]
    v_lines = [x.strip() for x in re.split(r"[\r\n;]+", str(values_val)) if x.strip()]
    buckets: Dict[str, List[int]] = {}
    for t_raw, v_raw in zip(t_lines, v_lines):
        t_str = _parse_hhmm(t_raw)
        bpm = _parse_int(v_raw)
        if t_str and bpm is not None and 25 <= bpm <= 240:
            hh = t_str.split(":")[0]
            buckets.setdefault(f"{hh}:00", []).append(bpm)
    if not buckets:
        return []
    return [
        {
            "t": k,
            "min": min(vals),
            "max": max(vals),
            "bpm": int(round(sum(vals) / len(vals))),
        }
        for k, vals in sorted(buckets.items())
    ]


def _decode_hr_series(raw: Any) -> List[Dict[str, Any]]:
    if not raw:
        return []
    try:
        parsed = json.loads(str(raw))
        if isinstance(parsed, list):
            return _parse_hr_series(parsed)
    except Exception as _exc:
        logger.debug("Ignored error in app/routers/health.py: %s", _exc)
    return _parse_hr_series(raw)


def _parse_hourly_metric_series(val: Any) -> List[Dict[str, Any]]:
    """Parse hourly series for Steps or Calories from JSON/list/newline text into sorted [{hour, time, value}]."""
    if val is None or val == "":
        return []
    raw_items: Any = val
    if isinstance(raw_items, str):
        s = raw_items.strip()
        if not s:
            return []
        try:
            raw_items = json.loads(s)
        except Exception:
            raw_items = [p.strip() for p in re.split(r"[\r\n,;]+", s) if p.strip()]
    if not isinstance(raw_items, list):
        return []

    by_hour: Dict[int, float] = {}
    for idx, item in enumerate(raw_items):
        if isinstance(item, dict):
            h_raw = item.get("hour")
            if h_raw is None:
                t_raw = str(item.get("time") or item.get("t") or "")
                m = re.match(r"^(\d{1,2})", t_raw.strip())
                h = int(m.group(1)) if m else idx
            else:
                try:
                    h = int(h_raw)
                except Exception:
                    h = idx
            v_raw = item.get("value")
            if v_raw is None:
                v_raw = item.get("val", item.get("count", item.get("kcal", item.get("steps", 0))))
            v = _parse_float(v_raw)
        else:
            h = idx
            v = _parse_float(item)
        if 0 <= h <= 23 and v is not None and v >= 0:
            by_hour[h] = round(float(v), 1)

    if not by_hour or max(by_hour.values(), default=0.0) <= 0:
        return []
    return [
        {"hour": h, "time": f"{h:02d}:00", "value": by_hour.get(h, 0.0)}
        for h in range(24)
        if h in by_hour
    ]


def _decode_hourly_metric_series(raw: Any) -> List[Dict[str, Any]]:
    if not raw:
        return []
    if isinstance(raw, str):
        try:
            return _parse_hourly_metric_series(json.loads(raw))
        except Exception:
            return _parse_hourly_metric_series(raw)
    return _parse_hourly_metric_series(raw)


def _parse_sleep_stages(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Extract {deep, light, rem, awake, segments} in minutes + timeline segments if provided."""
    raw = payload.get("sleep_stages")
    out: Dict[str, Any] = {"deep": 0, "light": 0, "rem": 0, "awake": 0, "segments": []}
    if isinstance(raw, str) and raw.strip():
        try:
            raw = json.loads(raw)
        except Exception:
            raw = None
    if isinstance(raw, dict):
        for k in ("deep", "light", "rem", "awake"):
            v = _parse_int(raw.get(k) if raw.get(k) is not None else raw.get(f"{k}_min"))
            if v and v > 0:
                out[k] = v
        segs = raw.get("segments")
        if isinstance(segs, list):
            clean_segs: List[Dict[str, Any]] = []
            for seg in segs:
                if not isinstance(seg, dict):
                    continue
                stg = str(seg.get("stage") or "").strip().lower()
                if stg not in ("deep", "light", "rem", "awake"):
                    continue
                clean_segs.append({
                    "stage": stg,
                    "start": str(seg.get("start") or "")[:5],
                    "end": str(seg.get("end") or "")[:5],
                    "duration_min": int(seg.get("duration_min") or 0),
                    "start_ts": int(seg.get("start_ts") or 0),
                    "end_ts": int(seg.get("end_ts") or 0),
                })
            out["segments"] = clean_segs
    for k in ("deep", "light", "rem", "awake"):
        v = _parse_int(payload.get(f"{k}_min") if payload.get(f"{k}_min") is not None else payload.get(f"sleep_{k}"))
        if v and v > 0:
            out[k] = v
    return out


def _decode_sleep_stages(raw: Any) -> Dict[str, Any]:
    if not raw:
        return {"deep": 0, "light": 0, "rem": 0, "awake": 0, "segments": []}
    try:
        parsed = json.loads(str(raw))
        if isinstance(parsed, dict):
            segs = parsed.get("segments") if isinstance(parsed.get("segments"), list) else []
            return {
                "deep": int(parsed.get("deep") or 0),
                "light": int(parsed.get("light") or 0),
                "rem": int(parsed.get("rem") or 0),
                "awake": int(parsed.get("awake") or 0),
                "segments": segs,
            }
    except Exception as _exc:
        logger.debug("Ignored error in app/routers/health.py: %s", _exc)
    return {"deep": 0, "light": 0, "rem": 0, "awake": 0, "segments": []}


CALORIES_GOAL = 700.0
_SOURCE_PRIORITY: Dict[str, int] = {
    "strava": 3,
    "strava+mi_fitness": 3,
    "mi_band": 2,
    "mi_fitness": 2,
    "mi_fitness_export": 2,
    "health_connect": 2,
    "apple_health": 1,
    "manual": 1,
}


def _source_rank(source_name: str) -> int:
    return _SOURCE_PRIORITY.get((source_name or "").strip().lower(), 0)


def _decode_ai_review(raw: Any) -> Optional[Dict[str, Any]]:
    if not raw:
        return None
    try:
        parsed = json.loads(str(raw))
        if isinstance(parsed, dict) and (parsed.get("overview") or parsed.get("steps")):
            return parsed
    except Exception as _exc:
        logger.debug("Ignored error in app/routers/health.py: %s", _exc)
    return None


def _build_deterministic_doctor_review(row: Dict[str, Any], avg_7d: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    steps = int(row.get("steps") or 0)
    sleep_m = int(row.get("sleep_minutes") or 0)
    bed = str(row.get("bed_time") or "")
    wake = str(row.get("wake_time") or "")
    cal = round(float(row.get("active_calories") or 0.0))
    hr = int(row.get("resting_hr") or row.get("avg_hr") or 0)
    min_hr = int(row.get("min_hr") or 0)
    max_hr = int(row.get("max_hr") or 0)
    score = compute_daily_health_score(row)
    avg_7d = avg_7d or {}

    if steps >= 10000:
        steps_note = f"{steps:,} steps — goal met (+{steps - 10000:,})."
    elif steps >= 7000:
        steps_note = f"{steps:,} / 10k steps — ~20m walk left."
    elif steps > 0:
        steps_note = f"{steps:,} / 10k steps — move more tomorrow."
    else:
        steps_note = "No steps logged."

    sleep_txt = _format_sleep_en(sleep_m)
    if sleep_m >= 420:
        sleep_note = f"{sleep_txt} sleep — optimal recovery."
    elif sleep_m > 0:
        sleep_note = f"{sleep_txt} sleep — aim for 7h+ tonight."
    else:
        sleep_note = "No sleep logged."

    if hr > 0:
        hr_span = f" ({min_hr}–{max_hr} bpm)" if (min_hr and max_hr) else ""
        if 45 <= hr <= 80:
            hr_note = f"Avg {hr} bpm{hr_span} — normal recovery."
        else:
            hr_note = f"Avg {hr} bpm{hr_span} — prioritize rest & hydration."
    else:
        hr_note = "No HR data."

    if cal >= 700:
        cal_note = f"{cal:,} kcal — 700 kcal target exceeded."
    elif cal >= 450:
        cal_note = f"{cal:,} / 700 kcal — ~25m cardio left."
    elif cal > 0:
        cal_note = f"{cal:,} / 700 kcal — low active burn."
    else:
        cal_note = "No calories logged."

    recs: List[str] = []
    if sleep_m > 0 and sleep_m < 420:
        recs.append("Lights out before 22:30 for 7h+ sleep.")
    if steps > 0 and steps < 10000:
        recs.append(f"Add ~{10000 - steps:,} steps via an evening walk.")
    if cal > 0 and cal < 700:
        recs.append(f"Burn ~{700 - cal:,} kcal via light cardio.")
    if not recs:
        recs.append("Maintain current load & hydrate 2L+.")
        recs.append("Keep consistent bedtime.")

    overview = f"Score {score['total']}/100 ({score['label_en']}) · {steps:,} steps · {sleep_txt} · {cal:,} kcal · {hr if hr else '--'} bpm."

    return {
        "overview": overview,
        "steps": steps_note,
        "sleep": sleep_note,
        "heart_rate": hr_note,
        "calories": cal_note,
        "recommendations": recs[:2],
        "generated_at": datetime.datetime.now(VN_TZ).strftime("%Y-%m-%d %H:%M"),
        "source": "clinical_engine",
    }


def generate_doctor_health_review(
    row: Dict[str, Any],
    avg_7d: Optional[Dict[str, Any]] = None,
    workouts_today: Optional[List[Dict[str, Any]]] = None,
    workouts_7d: Optional[List[Dict[str, Any]]] = None,
    readiness: Optional[Dict[str, Any]] = None,
    anomalies: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Generate clinical English review per metric + daily overview using OpenRouter (with deterministic fallback)."""
    fallback = _build_deterministic_doctor_review(row, avg_7d)
    try:
        from app.config import get_setting
        openrouter_key = get_setting("OPENROUTER_API_KEY", "openrouter_api_key")
        if not openrouter_key:
            return fallback
        score = compute_daily_health_score(row)
        stages = _decode_sleep_stages(row.get("sleep_stages"))
        sp = (
            "You are a minimalist Sports Doctor reviewing wearable metrics. "
            "Write ultra-concise English feedback (NO markdown ** asterisks). "
            "Targets: 10,000 steps, 7-8h sleep (bedtime <22:45), 700 kcal, 2000ml water. "
            "Return ONLY valid JSON: {\"overview\": \"1 crisp sentence max 18 words\", "
            "\"steps\": \"max 10 words\", \"sleep\": \"max 10 words\", "
            "\"heart_rate\": \"max 10 words\", \"calories\": \"max 10 words\", "
            "\"recommendations\": [\"short tip 1\", \"short tip 2\"]}."
        )
        up = (
            f"Date: {row.get('date')}\n"
            f"Daily Score: {score['total']}/100 ({score['label_en']})\n"
            f"Readiness: {readiness or {}}\n"
            f"Anomalies: {anomalies or []}\n"
            f"Steps: {row.get('steps', 0)} / 10,000\n"
            f"Water: {row.get('water_ml', 0)} ml\n"
            f"Sleep: {_format_sleep_en(int(row.get('sleep_minutes') or 0))} "
            f"(Deep {stages.get('deep', 0)}m, REM {stages.get('rem', 0)}m, Bedtime: {row.get('bed_time') or '--'}, Wake: {row.get('wake_time') or '--'})\n"
            f"Heart Rate: Avg/Rest {row.get('resting_hr') or row.get('avg_hr') or 0} bpm (Min: {row.get('min_hr') or '--'}, Max: {row.get('max_hr') or '--'})\n"
            f"Active Calories: {round(float(row.get('active_calories') or 0))} / 700 kcal\n"
            f"7-day averages: {avg_7d or {}}\n"
            f"Strava workouts on date: {workouts_today or []}\n"
            f"Strava workouts (7d): {workouts_7d or []}"
        )
        res = None
        try:
            from app.ai.llm_client import call_openrouter_json_sync
            res = call_openrouter_json_sync(sp, up, feature="health_doctor")
        except Exception:
            from app.ai.speaking_assessor import _call_openrouter_json
            res = _call_openrouter_json(sp, up, openrouter_key)
        if isinstance(res, dict) and str(res.get("overview") or "").strip():
            return {
                "overview": str(res.get("overview") or fallback["overview"]).replace("**", "").strip(),
                "steps": str(res.get("steps") or fallback["steps"]).replace("**", "").strip(),
                "sleep": str(res.get("sleep") or fallback["sleep"]).replace("**", "").strip(),
                "heart_rate": str(res.get("heart_rate") or fallback["heart_rate"]).replace("**", "").strip(),
                "calories": str(res.get("calories") or fallback["calories"]).replace("**", "").strip(),
                "recommendations": [
                    str(x).replace("**", "").strip()
                    for x in (res.get("recommendations") or fallback["recommendations"])[:3]
                    if str(x).strip()
                ] or fallback["recommendations"],
                "generated_at": datetime.datetime.now(VN_TZ).strftime("%Y-%m-%d %H:%M"),
                "source": "ai_doctor",
            }
    except Exception as e:
        logger.debug(f"[Health Doctor] OpenRouter fallback: {e}")
    return fallback


def compute_daily_health_score(row: Dict[str, Any], goals: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Compute 0-100 daily health score from Steps (35), Sleep (35), Calories (15), HR (15)."""
    g = goals or _DEFAULT_HEALTH_GOALS
    steps_target = max(1000.0, float(g.get("steps_goal") or 10000.0))
    sleep_target = max(240.0, float(g.get("sleep_goal_min") or 450.0))
    cal_target = max(100.0, float(g.get("calories_goal") or CALORIES_GOAL))

    steps = int(row.get("steps") or 0)
    sleep_m = int(row.get("sleep_minutes") or 0)
    cal = float(row.get("active_calories") or 0.0)
    hr = int(row.get("resting_hr") or row.get("avg_hr") or 0)

    steps_pts = min(35, int(round((steps / steps_target) * 35.0))) if steps > 0 else 0
    sleep_pts = min(35, int(round((sleep_m / sleep_target) * 35.0))) if sleep_m > 0 else 0
    cal_pts = min(15, int(round((cal / cal_target) * 15.0))) if cal > 0 else 0
    if 45 <= hr <= 85:
        hr_pts = 15
    elif hr > 0:
        hr_pts = 10
    else:
        hr_pts = 0

    total = steps_pts + sleep_pts + cal_pts + hr_pts
    if total >= 85:
        label = "Xuất sắc"
        label_en = "Excellent"
    elif total >= 70:
        label = "Tốt"
        label_en = "Good"
    elif total >= 50:
        label = "Khá"
        label_en = "Fair"
    else:
        label = "Cần cải thiện"
        label_en = "Needs Work"

    return {
        "total": total,
        "label": label,
        "label_en": label_en,
        "breakdown": {
            "steps": steps_pts,
            "sleep": sleep_pts,
            "calories": cal_pts,
            "hr": hr_pts,
        },
    }


def _hhmm_to_rel_hours(hhmm: str, is_bed: bool) -> Optional[float]:
    if not hhmm or ":" not in hhmm:
        return None
    try:
        hh, mm = hhmm.split(":", 1)
        h = int(hh) + int(mm) / 60.0
        if is_bed and h >= 12.0:
            # 22:00 -> -2.0h relative to midnight; 01:00 -> +1.0h
            return round(h - 24.0, 2)
        return round(h, 2)
    except Exception:
        return None


def _build_period_analytics(rows: List[Dict[str, Any]], anchor_iso: str) -> Dict[str, Any]:
    by_date: Dict[str, Dict[str, Any]] = {str(r.get("date") or ""): r for r in rows if r.get("date")}
    try:
        anchor_d = datetime.date.fromisoformat(anchor_iso[:10])
    except Exception:
        anchor_d = _get_vn_today()

    def _avg_nz(vals: List[float]) -> float:
        nz = [v for v in vals if v > 0]
        return round(sum(nz) / len(nz), 1) if nz else 0.0

    def _delta(cur: float, prev: float) -> Optional[int]:
        if cur > 0 and prev > 0:
            return int(round(((cur - prev) / prev) * 100.0))
        return None

    def _series_for_metric(key: str) -> Dict[str, Any]:
        # Week: 7 days ending at anchor_d; prev_week: 7 days before that
        w_dates = [(anchor_d - datetime.timedelta(days=i)).isoformat() for i in range(6, -1, -1)]
        pw_dates = [(anchor_d - datetime.timedelta(days=i)).isoformat() for i in range(13, 6, -1)]
        w_vals = [float((by_date.get(d) or {}).get(key) or 0) for d in w_dates]
        pw_vals = [float((by_date.get(d) or {}).get(key) or 0) for d in pw_dates]
        w_avg = _avg_nz(w_vals)
        pw_avg = _avg_nz(pw_vals)

        # Month: 30 days ending at anchor_d
        m_dates = [(anchor_d - datetime.timedelta(days=i)).isoformat() for i in range(29, -1, -1)]
        pm_dates = [(anchor_d - datetime.timedelta(days=i)).isoformat() for i in range(59, 29, -1)]
        m_vals = [float((by_date.get(d) or {}).get(key) or 0) for d in m_dates]
        pm_vals = [float((by_date.get(d) or {}).get(key) or 0) for d in pm_dates]
        m_avg = _avg_nz(m_vals)
        pm_avg = _avg_nz(pm_vals)

        # Year: 12 months ending at anchor_d's month
        y_months: List[str] = []
        y_labels: List[str] = []
        cur_y, cur_m = anchor_d.year, anchor_d.month
        for offset in range(11, -1, -1):
            mo = cur_m - offset
            yr = cur_y
            while mo <= 0:
                mo += 12
                yr -= 1
            ym = f"{yr:04d}-{mo:02d}"
            y_months.append(ym)
            y_labels.append(f"T{mo}")

        y_vals: List[float] = []
        for ym in y_months:
            m_rows = [float(r.get(key) or 0) for dt, r in by_date.items() if dt.startswith(ym)]
            if key in ("steps", "active_calories"):
                y_vals.append(round(sum(m_rows), 1))
            else:
                y_vals.append(_avg_nz(m_rows))
        y_avg = _avg_nz(y_vals)

        return {
            "week": {
                "labels": [d[5:] for d in w_dates],
                "dates": w_dates,
                "values": w_vals,
                "avg": w_avg,
                "prev_avg": pw_avg,
                "delta_pct": _delta(w_avg, pw_avg),
            },
            "month": {
                "labels": [d[8:] for d in m_dates],
                "dates": m_dates,
                "values": m_vals,
                "avg": m_avg,
                "prev_avg": pm_avg,
                "delta_pct": _delta(m_avg, pm_avg),
            },
            "year": {
                "labels": y_labels,
                "months": y_months,
                "values": y_vals,
                "avg": y_avg,
                "prev_avg": 0.0,
                "delta_pct": None,
            },
        }

    # Sleep schedule (bed_time & wake_time) over last 14 available days
    sched_rows = sorted(
        [r for r in rows if (r.get("bed_time") or r.get("wake_time"))],
        key=lambda x: str(x.get("date") or ""),
    )[-14:]
    sleep_schedule = [
        {
            "date": r.get("date"),
            "label": str(r.get("date") or "")[5:],
            "bed_time": r.get("bed_time") or "",
            "wake_time": r.get("wake_time") or "",
            "bed_rel": _hhmm_to_rel_hours(str(r.get("bed_time") or ""), True),
            "wake_hour": _hhmm_to_rel_hours(str(r.get("wake_time") or ""), False),
        }
        for r in sched_rows
    ]

    return {
        "steps": _series_for_metric("steps"),
        "sleep_minutes": _series_for_metric("sleep_minutes"),
        "active_calories": _series_for_metric("active_calories"),
        "sleep_schedule": sleep_schedule,
    }


def _auto_tick_health_habits(conn, date_iso: str, merged_row: Dict[str, Any]) -> List[str]:
    ticked: List[str] = []
    try:
        habits = conn.execute("SELECT id, name FROM habits").fetchall()
    except Exception:
        return ticked

    goals = get_health_goals_config(conn)
    steps_target = int(goals.get("steps_goal") or 10000)
    water_target = int(goals.get("water_goal_ml") or 2000)

    steps = int(merged_row.get("steps") or 0)
    wake_time = str(merged_row.get("wake_time") or "").strip()
    bed_time = str(merged_row.get("bed_time") or "").strip()
    water_ml = int(merged_row.get("water_ml") or 0)

    for h in habits:
        h_id = h["id"]
        h_name = str(h["name"] or "")
        n = h_name.lower()
        should_tick = False

        if any(k in n for k in ("step", "bước", "10.000", "10000")):
            if steps >= steps_target:
                should_tick = True
        elif ("wake" in n or "dậy" in n) and "6" in n:
            if wake_time and len(wake_time) == 5 and wake_time <= "06:00":
                should_tick = True
        elif ("sleep" in n or "ngủ" in n) and "22" in n:
            if bed_time and len(bed_time) == 5 and "18:00" <= bed_time <= "22:45":
                should_tick = True
        elif "water" in n or "nước" in n:
            if water_ml >= water_target:
                should_tick = True

        if should_tick:
            target_date = date_iso
            if "previous" in n:
                try:
                    d_obj = datetime.date.fromisoformat(date_iso)
                    if d_obj < _get_vn_today():
                        target_date = (d_obj + datetime.timedelta(days=1)).isoformat()
                except Exception:
                    target_date = date_iso
            try:
                existing_log = conn.execute(
                    "SELECT 1 FROM habit_logs WHERE habit_id = ? AND date = ?",
                    (h_id, target_date),
                ).fetchone()
                if not existing_log:
                    conn.execute(
                        "DELETE FROM deleted_records WHERE table_name = 'habit_logs' AND record_uid = ?",
                        (f"{h_name}||{target_date}",),
                    )
                    conn.execute(
                        "INSERT OR IGNORE INTO habit_logs (habit_id, date, status) VALUES (?, ?, 1)",
                        (h_id, target_date),
                    )
                    log_rows = conn.execute(
                        "SELECT DISTINCT date FROM habit_logs WHERE habit_id = ? AND COALESCE(status, 1) IN (1, 2) ORDER BY date ASC",
                        (h_id,),
                    ).fetchall()
                    parsed_dates: List[datetime.date] = []
                    for lr in log_rows:
                        try:
                            parsed_dates.append(datetime.date.fromisoformat(str(lr["date"])[:10]))
                        except Exception:
                            continue
                    today_vn = _get_vn_today()
                    cur_streak = 0
                    max_run = 0
                    run = 0
                    prev_d: Optional[datetime.date] = None
                    for d_item in parsed_dates:
                        if prev_d is not None and (d_item - prev_d).days == 1:
                            run += 1
                        else:
                            run = 1
                        if run > max_run:
                            max_run = run
                        prev_d = d_item
                    if parsed_dates and (today_vn - parsed_dates[-1]).days <= 1:
                        cur_streak = run
                    conn.execute(
                        "UPDATE habits SET streak = ?, best_streak = MAX(COALESCE(best_streak, 0), ?), updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (cur_streak, max_run, h_id),
                    )
                    ticked.append(h_name)
            except Exception:
                continue

    return ticked


def upsert_health_metrics(conn, payload: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    date_iso = _normalize_date(payload.get("date"))

    existing_row = conn.execute(
        "SELECT * FROM health_metrics WHERE date = ?",
        (date_iso,),
    ).fetchone()
    existing = dict(existing_row) if existing_row else {}

    steps_in = _parse_int(payload.get("steps"))
    sleep_min_in = _parse_int(payload.get("sleep_minutes"))
    if sleep_min_in is None:
        sleep_hrs_in = _parse_float(payload.get("sleep_hours"))
        if sleep_hrs_in is not None:
            sleep_min_in = int(round(sleep_hrs_in * 60.0))

    bed_in = _parse_hhmm_extremum(
        payload.get("bed_time") if payload.get("bed_time") is not None else payload.get("sleep_start"),
        pick="earliest_sleep",
    )
    wake_in = _parse_hhmm_extremum(
        payload.get("wake_time") if payload.get("wake_time") is not None else payload.get("sleep_end"),
        pick="latest_wake",
    )

    rhr_in = _parse_int(payload.get("resting_hr") if payload.get("resting_hr") is not None else payload.get("heart_rate"))
    ahr_in = _parse_int(payload.get("avg_hr"))
    cal_in = _parse_float(payload.get("active_calories") if payload.get("active_calories") is not None else payload.get("calories"))
    dist_in = _parse_float(payload.get("distance_km"))
    wmin_in = _parse_int(payload.get("workout_minutes") if payload.get("workout_minutes") is not None else payload.get("active_minutes"))
    water_in = _parse_int(payload.get("water_ml"))

    hr_points_in = _parse_hr_series(
        payload.get("hr_series") if payload.get("hr_series") is not None else payload.get("heart_rate_series")
    )
    if not hr_points_in and (payload.get("hr_times") or payload.get("hr_values")):
        hr_points_in = _parse_hr_pairs(payload.get("hr_times"), payload.get("hr_values"))
    if hr_points_in:
        hr_series_str = json.dumps(hr_points_in, ensure_ascii=False)
        if ahr_in is None:
            ahr_in = int(round(sum(p["bpm"] for p in hr_points_in) / len(hr_points_in)))
    else:
        hr_series_str = str(existing.get("hr_series") or "")
        hr_points_in = _decode_hr_series(hr_series_str)

    steps_pts_in = _parse_hourly_metric_series(payload.get("steps_series"))
    if steps_pts_in:
        steps_series_str = json.dumps(steps_pts_in, ensure_ascii=False)
        if steps_in is None or steps_in <= 0:
            steps_in = int(round(sum(p["value"] for p in steps_pts_in)))
    else:
        steps_series_str = str(existing.get("steps_series") or "")
        steps_pts_in = _decode_hourly_metric_series(steps_series_str)

    cal_pts_in = _parse_hourly_metric_series(payload.get("calories_series"))
    if cal_pts_in:
        calories_series_str = json.dumps(cal_pts_in, ensure_ascii=False)
        if cal_in is None or cal_in <= 0:
            cal_in = round(sum(p["value"] for p in cal_pts_in), 2)
    else:
        calories_series_str = str(existing.get("calories_series") or "")
        cal_pts_in = _decode_hourly_metric_series(calories_series_str)

    stages_in = _parse_sleep_stages(payload)
    has_incoming_stages = any(int(stages_in.get(k) or 0) > 0 for k in ("deep", "light", "rem", "awake")) or bool(stages_in.get("segments"))
    if has_incoming_stages:
        sleep_stages_str = json.dumps(stages_in, ensure_ascii=False)
    else:
        sleep_stages_str = str(existing.get("sleep_stages") or "")
        stages_in = _decode_sleep_stages(sleep_stages_str)

    source_in = str(payload.get("source") or "").strip()
    existing_source = str(existing.get("source") or "").strip()
    inc_rank = _source_rank(source_in)
    old_rank = _source_rank(existing_source)
    prefer_incoming = (not existing_source) or (inc_rank >= old_rank)
    source_val = source_in if (source_in and prefer_incoming) else (existing_source or source_in or "apple_health")

    def _merge_int(new_val: Optional[int], old_val: Any) -> int:
        old_i = int(old_val or 0)
        if new_val is not None and new_val > 0 and (old_i == 0 or prefer_incoming):
            return max(0, new_val)
        return max(0, old_i)

    def _merge_float(new_val: Optional[float], old_val: Any) -> float:
        old_f = float(old_val or 0.0)
        if new_val is not None and new_val > 0 and (old_f == 0.0 or prefer_incoming):
            return round(max(0.0, new_val), 2)
        return round(max(0.0, old_f), 2)

    existing_sleep = int(existing.get("sleep_minutes") or 0)
    existing_stages_obj = _decode_sleep_stages(existing.get("sleep_stages"))
    existing_has_segments = bool(existing_stages_obj.get("segments"))
    stages_sleep_total = sum(int(stages_in.get(k) or 0) for k in ("deep", "light", "rem")) if has_incoming_stages else 0
    window_sleep_in = _calc_sleep_minutes_from_window(bed_in, wake_in) if (bed_in and wake_in) else 0
    effective_sleep_in = (
        sleep_min_in if (sleep_min_in is not None and sleep_min_in > 0)
        else (stages_sleep_total if stages_sleep_total > 0 else window_sleep_in)
    )
    is_manual_override = source_in.lower() == "manual"
    is_higher_rank = bool(existing_source) and (inc_rank > old_rank)
    is_existing_short_fragment = 0 < existing_sleep < 120
    is_incoming_short_fragment = 0 < effective_sleep_in < 120
    is_longer_full_upgrade = (
        effective_sleep_in > existing_sleep
        and (effective_sleep_in >= 120 or is_existing_short_fragment)
    )
    is_fragment_shrink = (
        existing_sleep >= 120
        and is_incoming_short_fragment
        and not is_manual_override
    ) or (
        existing_sleep > 0
        and effective_sleep_in > 0
        and effective_sleep_in < existing_sleep
        and not is_manual_override
        and not is_higher_rank
        and not (has_incoming_stages and bool(stages_in.get("segments")) and not existing_has_segments)
    )

    if existing_sleep == 0:
        merged_sleep = max(0, effective_sleep_in)
        merged_bed = bed_in or str(existing.get("bed_time") or "")
        merged_wake = wake_in or str(existing.get("wake_time") or "")
    elif is_fragment_shrink:
        # Preserve longer already-recorded night sleep when a partial segment/nap webhook arrives
        merged_sleep = existing_sleep
        merged_bed = str(existing.get("bed_time") or "") or bed_in
        merged_wake = str(existing.get("wake_time") or "") or wake_in
    elif is_longer_full_upgrade:
        # Allow a longer complete sleep record (or longer update over a <120m fragment) to supersede
        merged_sleep = effective_sleep_in
        merged_bed = bed_in or str(existing.get("bed_time") or "")
        merged_wake = wake_in or str(existing.get("wake_time") or "")
    else:
        merged_sleep = _merge_int(effective_sleep_in if effective_sleep_in > 0 else None, existing_sleep)
        allow_window_update = (effective_sleep_in > 0 and prefer_incoming) or (
            not str(existing.get("bed_time") or "") and not str(existing.get("wake_time") or "")
        )
        merged_bed = (bed_in if allow_window_update and bed_in else str(existing.get("bed_time") or "") or bed_in)
        merged_wake = (wake_in if allow_window_update and wake_in else str(existing.get("wake_time") or "") or wake_in)

    merged: Dict[str, Any] = {
        "date": date_iso,
        "steps": _merge_int(steps_in, existing.get("steps")),
        "sleep_minutes": merged_sleep,
        "bed_time": merged_bed,
        "wake_time": merged_wake,
        "resting_hr": _merge_int(rhr_in, existing.get("resting_hr")),
        "avg_hr": _merge_int(ahr_in, existing.get("avg_hr")),
        "active_calories": _merge_float(cal_in, existing.get("active_calories")),
        "distance_km": _merge_float(dist_in, existing.get("distance_km")),
        "workout_minutes": _merge_int(wmin_in, existing.get("workout_minutes")),
        "water_ml": _merge_int(water_in, existing.get("water_ml")),
        "hr_series": hr_series_str,
        "steps_series": steps_series_str,
        "calories_series": calories_series_str,
        "sleep_stages": sleep_stages_str,
        "source": source_val,
        "raw_json": json.dumps(payload, ensure_ascii=False)[:4000],
    }

    if merged["sleep_minutes"] == 0 and merged["bed_time"] and merged["wake_time"]:
        merged["sleep_minutes"] = _calc_sleep_minutes_from_window(merged["bed_time"], merged["wake_time"])

    conn.execute(
        """
        INSERT INTO health_metrics (
            date, steps, sleep_minutes, bed_time, wake_time,
            resting_hr, avg_hr, active_calories, distance_km,
            workout_minutes, water_ml, hr_series, steps_series, calories_series, sleep_stages, source, raw_json, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(date) DO UPDATE SET
            steps = excluded.steps,
            sleep_minutes = excluded.sleep_minutes,
            bed_time = excluded.bed_time,
            wake_time = excluded.wake_time,
            resting_hr = excluded.resting_hr,
            avg_hr = excluded.avg_hr,
            active_calories = excluded.active_calories,
            distance_km = excluded.distance_km,
            workout_minutes = excluded.workout_minutes,
            water_ml = excluded.water_ml,
            hr_series = excluded.hr_series,
            steps_series = excluded.steps_series,
            calories_series = excluded.calories_series,
            sleep_stages = excluded.sleep_stages,
            source = excluded.source,
            raw_json = excluded.raw_json,
            updated_at = CURRENT_TIMESTAMP
        """,
        (
            merged["date"],
            merged["steps"],
            merged["sleep_minutes"],
            merged["bed_time"],
            merged["wake_time"],
            merged["resting_hr"],
            merged["avg_hr"],
            merged["active_calories"],
            merged["distance_km"],
            merged["workout_minutes"],
            merged["water_ml"],
            merged["hr_series"],
            merged["steps_series"],
            merged["calories_series"],
            merged["sleep_stages"],
            merged["source"],
            merged["raw_json"],
        ),
    )

    # Persist optional biometric & nap columns defensively when schema includes them
    nap_min_in = _parse_int(payload.get("nap_minutes"))
    if nap_min_in is None and is_fragment_shrink and is_incoming_short_fragment:
        nap_min_in = effective_sleep_in
    spo2_in = _parse_float(payload.get("spo2_avg") if payload.get("spo2_avg") is not None else payload.get("spo2"))
    hrv_in = _parse_float(payload.get("hrv_ms") if payload.get("hrv_ms") is not None else payload.get("hrv"))
    stress_in = _parse_int(payload.get("stress_avg") if payload.get("stress_avg") is not None else payload.get("stress"))
    vo2_in = _parse_float(payload.get("vo2max"))

    try:
        hm_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(health_metrics)").fetchall()}
        bio_sets: List[str] = []
        bio_params: List[Any] = []
        if "spo2_avg" in hm_cols and spo2_in is not None and 70.0 <= spo2_in <= 100.0:
            bio_sets.append("spo2_avg = ?")
            bio_params.append(round(spo2_in, 1))
        if "hrv_ms" in hm_cols and hrv_in is not None and 5.0 <= hrv_in <= 300.0:
            bio_sets.append("hrv_ms = ?")
            bio_params.append(round(hrv_in, 1))
        if "stress_avg" in hm_cols and stress_in is not None and 1 <= stress_in <= 100:
            bio_sets.append("stress_avg = ?")
            bio_params.append(stress_in)
        if "vo2max" in hm_cols and vo2_in is not None and 15.0 <= vo2_in <= 95.0:
            bio_sets.append("vo2max = ?")
            bio_params.append(round(vo2_in, 1))
        if "nap_minutes" in hm_cols and nap_min_in is not None and 5 <= nap_min_in <= 180:
            bio_sets.append("nap_minutes = MAX(COALESCE(nap_minutes, 0), ?)")
            bio_params.append(int(nap_min_in))
        if bio_sets:
            bio_params.append(date_iso)
            conn.execute(f"UPDATE health_metrics SET {', '.join(bio_sets)} WHERE date = ?", tuple(bio_params))
    except Exception:
        pass

    ticked = _auto_tick_health_habits(conn, date_iso, merged)
    merged["sleep_label"] = _format_sleep_vn(merged["sleep_minutes"])
    merged["sleep_label_en"] = _format_sleep_en(merged["sleep_minutes"])
    merged["hr_points"] = hr_points_in
    merged["min_hr"] = min((p.get("min", p["bpm"]) for p in hr_points_in), default=0)
    merged["max_hr"] = max((p.get("max", p["bpm"]) for p in hr_points_in), default=0)
    merged["sleep_stages_obj"] = stages_in
    merged["ai_review_obj"] = _decode_ai_review(existing.get("ai_review"))
    merged["daily_score"] = compute_daily_health_score(merged, goals=get_health_goals_config(conn))
    return merged, ticked


def _generate_and_save_doctor_reviews(
    primary_row: Dict[str, Any],
    secondary_row: Optional[Dict[str, Any]] = None,
) -> None:
    try:
        rev = generate_doctor_health_review(primary_row, None)
        rev_json = json.dumps(rev, ensure_ascii=False)
        rev_s_json: Optional[str] = None
        if secondary_row and secondary_row.get("date") and secondary_row["date"] != primary_row.get("date"):
            rev_s = generate_doctor_health_review(secondary_row, None)
            rev_s_json = json.dumps(rev_s, ensure_ascii=False)
        conn_r = get_db_connection()
        try:
            conn_r.execute("UPDATE health_metrics SET ai_review = ? WHERE date = ?", (rev_json, primary_row["date"]))
            if rev_s_json and secondary_row:
                conn_r.execute("UPDATE health_metrics SET ai_review = ? WHERE date = ?", (rev_s_json, secondary_row["date"]))
            conn_r.commit()
        finally:
            conn_r.close()
        invalidate_health_summary_cache()
    except Exception as ex:
        logger.debug(f"[Health Webhook] Background doctor review skipped: {ex}")


@router.post("/api/webhook/health")
async def webhook_health(request: Request, background_tasks: BackgroundTasks):
    if not await asyncio.to_thread(_verify_health_request, request):
        raise HTTPException(status_code=401, detail="Invalid health webhook secret")

    payload: Dict[str, Any] = {}
    try:
        body = await request.body()
        if body:
            parsed = json.loads(body.decode("utf-8"))
            if isinstance(parsed, dict):
                payload = parsed
    except Exception:
        payload = {}

    if not payload:
        payload = dict(request.query_params)
        payload.pop("secret", None)

    if not payload:
        raise HTTPException(status_code=400, detail="Empty health payload")

    idem_key = (request.headers.get("X-Idempotency-Key") or "").strip() or json.dumps(
        {
            "d": str(payload.get("date") or payload.get("target_date") or "")[:10],
            "s": str(payload.get("source") or ""),
            "st": payload.get("steps"),
            "sl": payload.get("sleep_minutes") or payload.get("sleep_hours"),
            "w": payload.get("water_ml"),
        },
        sort_keys=True,
    )
    if _check_health_webhook_idempotency(idem_key):
        return {"status": "ok", "deduplicated": True, "date": _normalize_date(payload.get("date") or payload.get("target_date"))}

    now_vn = datetime.datetime.now(VN_TZ)
    today_vn = now_vn.date().isoformat()
    yesterday_vn = (now_vn.date() - datetime.timedelta(days=1)).isoformat()
    raw_date = str(payload.get("date") or payload.get("target_date") or "").strip()[:10]
    has_sleep_in = (
        (_parse_int(payload.get("sleep_minutes")) or 0) > 0
        or bool(str(payload.get("bed_time") or payload.get("sleep_start") or "").strip())
        or bool(str(payload.get("wake_time") or payload.get("sleep_end") or "").strip())
    )
    sleep_date_explicit = str(payload.get("sleep_date") or "").strip()[:10]
    explicit_split_flag = bool(payload.get("split_sleep"))
    should_split_sleep = (
        has_sleep_in
        and (
            (sleep_date_explicit and sleep_date_explicit != raw_date)
            or (explicit_split_flag and not sleep_date_explicit and raw_date == yesterday_vn and now_vn.hour >= 5)
        )
    )

    if raw_date and not payload.get("date"):
        payload["date"] = raw_date
    sleep_keys = (
        "sleep_minutes", "sleep_hours", "bed_time", "wake_time",
        "sleep_start", "sleep_end", "sleep_stages", "sleep_date",
        "deep_min", "light_min", "rem_min", "awake_min",
        "sleep_deep", "sleep_light", "sleep_rem", "sleep_awake",
    )

    def _persist_health_payload() -> Tuple[Dict[str, Any], Optional[Dict[str, Any]], List[str]]:
        conn = get_db_connection()
        try:
            if should_split_sleep:
                sleep_target = sleep_date_explicit or today_vn
                day_payload = {
                    k: v
                    for k, v in payload.items()
                    if k not in sleep_keys
                }
                sleep_payload: Dict[str, Any] = {"date": sleep_target}
                for k in (*sleep_keys, "source"):
                    if k != "sleep_date" and k in payload:
                        sleep_payload[k] = payload[k]
                m_day, ticked_day = upsert_health_metrics(conn, day_payload)
                m_sleep, ticked_sleep = upsert_health_metrics(conn, sleep_payload)
                all_ticked = list(dict.fromkeys(list(ticked_day or []) + list(ticked_sleep or [])))
            else:
                m_day, all_ticked = upsert_health_metrics(conn, payload)
                m_sleep = None
            _save_last_health_sync_meta(conn, str(payload.get("source") or "apple_health"), m_day["date"], len(payload))
            conn.commit()
            return m_day, m_sleep, all_ticked
        finally:
            conn.close()

    merged, merged_sleep, ticked = await asyncio.to_thread(_persist_health_payload)
    invalidate_health_summary_cache(broadcast=True, action="webhook_sync")

    # Generate & persist daily doctor review asynchronously so webhook returns immediately
    background_tasks.add_task(
        _generate_and_save_doctor_reviews,
        dict(merged),
        dict(merged_sleep) if merged_sleep else None,
    )

    if ticked:
        try:
            from app.ai.telegram_bot import _get_allowed_chat_ids, send_telegram_message
            cids = _get_allowed_chat_ids()
            if cids:
                msg = (
                    f"⌚ Health Sync ({merged['date']}) đã tự động tích habit:\n"
                    + "\n".join(f"✅ {name}" for name in ticked)
                )
                for cid in cids:
                    await send_telegram_message(cid, msg)
        except Exception as _exc:
            logger.debug("Ignored error in app/routers/health.py: %s", _exc)

    return {
        "status": "ok",
        "date": merged["date"],
        "metrics": merged,
        "auto_ticked_habits": ticked,
    }


@router.get("/api/health-metrics/summary")
def get_health_summary(
    days: int = Query(365, ge=1, le=730),
    anchor_date: Optional[str] = None,
    include_series: bool = Query(False),
):
    if anchor_date is not None and anchor_date.strip():
        try:
            anchor_date = datetime.date.fromisoformat(anchor_date.strip()[:10]).isoformat()
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid anchor_date; expected YYYY-MM-DD")

    today_iso = _get_vn_today().isoformat()
    use_cache = get_db_connection is _ORIG_GET_DB_CONNECTION
    cache_key = (today_iso, int(days), str(anchor_date or ""), bool(include_series))
    now_mono = time.monotonic()
    if use_cache:
        with _HEALTH_SUMMARY_LOCK:
            cached = _HEALTH_SUMMARY_CACHE.get(cache_key)
            if cached is not None and (now_mono - cached[0]) < _HEALTH_SUMMARY_TTL_SEC:
                _HEALTH_SUMMARY_CACHE.move_to_end(cache_key)
                return cached[1]

    conn = get_db_connection()
    try:
        if include_series:
            rows = conn.execute(
                """
                SELECT date, steps, sleep_minutes, bed_time, wake_time,
                       resting_hr, avg_hr, active_calories, distance_km,
                       workout_minutes, water_ml, hr_series, steps_series, calories_series, sleep_stages, ai_review, source, updated_at
                FROM health_metrics
                ORDER BY date DESC
                LIMIT ?
                """,
                (days,),
            ).fetchall()
            recent_series_map: Dict[str, Dict[str, Any]] = {}
        else:
            scalar_sql = (
                "SELECT date, steps, sleep_minutes, bed_time, wake_time, "
                "resting_hr, avg_hr, active_calories, distance_km, "
                "workout_minutes, water_ml, source, updated_at "
                "FROM health_metrics ORDER BY date DESC LIMIT ?"
            )
            series_sql = (
                "SELECT date, hr_series, steps_series, calories_series, sleep_stages, ai_review "
                "FROM health_metrics ORDER BY date DESC LIMIT ?"
            )
            series_lim = min(30, int(days))
            if hasattr(conn, "execute_batch_results"):
                rows, series_rows = conn.execute_batch_results([
                    (scalar_sql, (days,)),
                    (series_sql, (series_lim,)),
                ])
            else:
                rows = conn.execute(scalar_sql, (days,)).fetchall()
                series_rows = conn.execute(series_sql, (series_lim,)).fetchall()
            recent_series_map = {str(sr["date"]): dict(sr) for sr in series_rows}

        history_all: List[Dict[str, Any]] = []
        for idx, r in enumerate(rows):
            d = dict(r)
            sleep_m_val = int(d.get("sleep_minutes") or 0)
            d["sleep_label"] = _format_sleep_vn(sleep_m_val)
            d["sleep_label_en"] = _format_sleep_en(sleep_m_val)
            need_heavy_parse = include_series or idx < 30
            if need_heavy_parse:
                src_series = d if include_series else recent_series_map.get(str(d.get("date") or ""), {})
                raw_hr = d.pop("hr_series", None) if include_series else src_series.get("hr_series")
                raw_steps = d.pop("steps_series", None) if include_series else src_series.get("steps_series")
                raw_cal = d.pop("calories_series", None) if include_series else src_series.get("calories_series")
                raw_stages = d.pop("sleep_stages", None) if include_series else src_series.get("sleep_stages")
                raw_ai = d.pop("ai_review", None) if include_series else src_series.get("ai_review")
                pts = _decode_hr_series(raw_hr)
                d["hr_points"] = pts
                d["steps_points"] = _decode_hourly_metric_series(raw_steps)
                d["calories_points"] = _decode_hourly_metric_series(raw_cal)
                d["min_hr"] = min((p.get("min", p["bpm"]) for p in pts), default=0)
                d["max_hr"] = max((p.get("max", p["bpm"]) for p in pts), default=0)
                d["sleep_stages_obj"] = _decode_sleep_stages(raw_stages)
                d["ai_review_obj"] = _decode_ai_review(raw_ai)
                d["daily_score"] = compute_daily_health_score(d)
            history_all.append(d)

        if include_series:
            all_days_lite = [
                {
                    "date": h.get("date"),
                    "steps": int(h.get("steps") or 0),
                    "sleep_minutes": int(h.get("sleep_minutes") or 0),
                    "active_calories": float(h.get("active_calories") or 0.0),
                    "distance_km": float(h.get("distance_km") or 0.0),
                    "bed_time": h.get("bed_time") or "",
                    "wake_time": h.get("wake_time") or "",
                    "steps_series": h.get("steps_points") or [],
                    "calories_series": h.get("calories_points") or [],
                    "sleep_stages_obj": h.get("sleep_stages_obj") or {},
                }
                for h in history_all
            ]
        else:
            all_days_lite = [
                {
                    "date": h.get("date"),
                    "steps": int(h.get("steps") or 0),
                    "sleep_minutes": int(h.get("sleep_minutes") or 0),
                    "active_calories": float(h.get("active_calories") or 0.0),
                    "distance_km": float(h.get("distance_km") or 0.0),
                    "bed_time": h.get("bed_time") or "",
                    "wake_time": h.get("wake_time") or "",
                }
                for h in history_all
            ]

        today_row = next((h for h in history_all if h.get("date") == today_iso), None)
        latest_row = history_all[0] if history_all else None
        anchor = anchor_date or (today_row["date"] if today_row else (latest_row["date"] if latest_row else today_iso))
        analytics = _build_period_analytics(history_all, anchor)
        history = history_all[:30]

        avg_src = history[:7]
        def _avg_nonzero(key: str) -> int:
            vals = [float(x.get(key) or 0) for x in avg_src if float(x.get(key) or 0) > 0]
            return int(round(sum(vals) / len(vals))) if vals else 0

        avg_sleep_m = _avg_nonzero("sleep_minutes")
        avg_7d = {
            "steps": _avg_nonzero("steps"),
            "sleep_minutes": avg_sleep_m,
            "sleep_label": _format_sleep_vn(avg_sleep_m),
            "sleep_label_en": _format_sleep_en(avg_sleep_m),
            "resting_hr": _avg_nonzero("resting_hr"),
            "active_calories": _avg_nonzero("active_calories"),
        }

        goals_cfg = get_health_goals_config(conn)
        readiness_obj = compute_readiness_score(conn)
        result = {
            "has_data": bool(history),
            "today_date": today_iso,
            "today": today_row,
            "latest": latest_row,
            "history": history,
            "all_days_lite": all_days_lite,
            "avg_7d": avg_7d,
            "analytics": analytics,
            "goals": goals_cfg,
            "readiness": readiness_obj,
            "calories_goal": int(goals_cfg.get("calories_goal") or CALORIES_GOAL),
        }
        if use_cache:
            with _HEALTH_SUMMARY_LOCK:
                _HEALTH_SUMMARY_CACHE[cache_key] = (now_mono, result)
                _HEALTH_SUMMARY_CACHE.move_to_end(cache_key)
                while len(_HEALTH_SUMMARY_CACHE) > _HEALTH_SUMMARY_MAX_KEYS:
                    _HEALTH_SUMMARY_CACHE.popitem(last=False)
        return result
    finally:
        conn.close()


@router.post("/api/health-metrics/doctor-review")
async def post_doctor_review(date: Optional[str] = Query(None), force: bool = Query(False)):
    date_iso_req: Optional[str] = None
    if date is not None and date.strip():
        date_iso_req = date.strip()[:10]
        try:
            datetime.date.fromisoformat(date_iso_req)
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid date format; expected YYYY-MM-DD")

    def _load_context():
        conn = get_db_connection()
        try:
            if date_iso_req:
                row = conn.execute("SELECT * FROM health_metrics WHERE date = ?", (date_iso_req,)).fetchone()
            else:
                row = conn.execute("SELECT * FROM health_metrics ORDER BY date DESC LIMIT 1").fetchone()
            if not row:
                return None, None, [], [], None, [], None
            d = dict(row)
            cached_rev = _decode_ai_review(d.get("ai_review"))
            pts = _decode_hr_series(d.get("hr_series"))
            d["min_hr"] = min((p.get("min", p["bpm"]) for p in pts), default=0)
            d["max_hr"] = max((p.get("max", p["bpm"]) for p in pts), default=0)

            recent = conn.execute(
                "SELECT steps, sleep_minutes, resting_hr, avg_hr, active_calories FROM health_metrics WHERE date <= ? ORDER BY date DESC LIMIT 7",
                (d["date"],),
            ).fetchall()

            def _avg_r(k: str) -> int:
                vals = [float(x[k] or 0) for x in recent if float(x[k] or 0) > 0]
                return int(round(sum(vals) / len(vals))) if vals else 0

            avg_7d = {
                "steps": _avg_r("steps"),
                "sleep_minutes": _avg_r("sleep_minutes"),
                "resting_hr": _avg_r("resting_hr") or _avg_r("avg_hr"),
                "active_calories": _avg_r("active_calories"),
            }
            workouts_today: List[Dict[str, Any]] = []
            workouts_7d: List[Dict[str, Any]] = []
            try:
                since_7d = (datetime.date.fromisoformat(str(d["date"])[:10]) - datetime.timedelta(days=6)).isoformat()
                w_rows = conn.execute(
                    """
                    SELECT date, start_time, sport_type, name, duration_sec, distance_m, calories, avg_hr
                    FROM health_workouts
                    WHERE date >= ? AND date <= ?
                    ORDER BY date DESC, start_time DESC LIMIT 12
                    """,
                    (since_7d, str(d["date"])[:10]),
                ).fetchall()
                for wr in w_rows:
                    wd = dict(wr)
                    wd["duration_min"] = int(round(int(wd.get("duration_sec") or 0) / 60.0))
                    workouts_7d.append(wd)
                    if wd.get("date") == d["date"]:
                        workouts_today.append(wd)
            except Exception as _exc:
                logger.debug("Ignored error in app/routers/health.py: %s", _exc)
            readiness_obj = compute_readiness_score(conn)
            anoms = compute_health_anomalies(conn).get("anomalies") or []
            return d, avg_7d, workouts_today, workouts_7d, readiness_obj, anoms, cached_rev
        finally:
            conn.close()

    d, avg_7d, workouts_today, workouts_7d, readiness_obj, anoms, cached_rev = await asyncio.to_thread(_load_context)
    if d is None:
        raise HTTPException(status_code=404, detail="No health data found for this date")

    if not force and cached_rev and cached_rev.get("generated_at"):
        return {"status": "ok", "date": d["date"], "review": cached_rev, "cached": True}

    rev = await asyncio.to_thread(
        generate_doctor_health_review,
        d,
        avg_7d,
        workouts_today,
        workouts_7d,
        readiness_obj,
        anoms,
    )
    rev_json = json.dumps(rev, ensure_ascii=False)

    def _save_review() -> None:
        conn2 = get_db_connection()
        try:
            conn2.execute("UPDATE health_metrics SET ai_review = ? WHERE date = ?", (rev_json, d["date"]))
            conn2.commit()
        finally:
            conn2.close()

    await asyncio.to_thread(_save_review)
    invalidate_health_summary_cache()

    return {"status": "ok", "date": d["date"], "review": rev, "cached": False}


@router.get("/api/health-metrics/setup")
def get_health_setup(request: Request, include_secret: bool = Query(False)):
    secret = get_or_create_health_secret()
    base = str(request.base_url).rstrip("/")
    if "localhost" in base or "127.0.0.1" in base:
        public_base = "https://surgust.io.vn"
    else:
        public_base = base
    webhook_url = f"{public_base}/api/webhook/health"
    return {
        "webhook_url": webhook_url,
        "auth_header": "X-Health-Secret",
        "secret": secret if include_secret else "<SET_X_HEALTH_SECRET>",
        "secret_configured": bool(secret),
        "sample_payload": {
            "date": _get_vn_today().isoformat(),
            "steps": 8500,
            "sleep_minutes": 440,
            "resting_hr": 58,
            "active_calories": 380,
            "wake_time": "05:50",
            "bed_time": "22:40",
            "source": "mi_band_apple_health",
        },
        "guide": [
            "1. Tren iPhone: mo Mi Fitness / Zepp Life (hoac Garmin Connect) -> Ho so -> Du lieu ben thu 3 -> bat dong bo sang Apple Health.",
            "2. Mo app Apple Shortcuts (Phim tat) -> Tao Automation hang ngay (vd 22:30 va 07:00).",
            "3. Dung hanh dong 'Find Health Samples' (Steps, Sleep, Resting Heart Rate, Active Energy) roi 'Get Contents of URL' (POST JSON) gui ve Webhook URL o tren.",
        ],
    }


class ManualHealthPayload(BaseModel):
    date: Optional[str] = None
    steps: Optional[int] = Field(None, ge=0, le=200_000)
    sleep_minutes: Optional[int] = Field(None, ge=0, le=1440)
    sleep_hours: Optional[float] = Field(None, ge=0.0, le=24.0)
    bed_time: Optional[str] = None
    wake_time: Optional[str] = None
    resting_hr: Optional[int] = Field(None, ge=25, le=240)
    active_calories: Optional[float] = Field(None, ge=0.0, le=20_000.0)
    distance_km: Optional[float] = Field(None, ge=0.0, le=500.0)
    workout_minutes: Optional[int] = Field(None, ge=0, le=1440)
    water_ml: Optional[int] = Field(None, ge=0, le=20_000)
    weight_kg: Optional[float] = Field(None, ge=20.0, le=300.0)
    spo2_avg: Optional[float] = Field(None, ge=70.0, le=100.0)
    hrv_ms: Optional[float] = Field(None, ge=5.0, le=300.0)
    stress_avg: Optional[int] = Field(None, ge=1, le=100)
    vo2max: Optional[float] = Field(None, ge=15.0, le=95.0)
    nap_minutes: Optional[int] = Field(None, ge=0, le=300)
    source: Optional[str] = "manual"


@router.post("/api/health-metrics/manual")
def post_manual_health(payload: ManualHealthPayload):
    for fval in (payload.sleep_hours, payload.active_calories, payload.distance_km):
        if fval is not None and not math.isfinite(fval):
            raise HTTPException(status_code=400, detail="Invalid numeric metric")
    conn = get_db_connection()
    try:
        merged, ticked = upsert_health_metrics(conn, payload.model_dump(exclude_none=True))
        conn.commit()
    finally:
        conn.close()
    invalidate_health_summary_cache()
    return {"status": "ok", "metrics": merged, "auto_ticked_habits": ticked}


def format_health_summary_for_telegram(conn) -> str:
    today_iso = _get_vn_today().isoformat()
    rows = conn.execute(
        """
        SELECT date, steps, sleep_minutes, bed_time, wake_time,
               resting_hr, active_calories, distance_km, workout_minutes, source
        FROM health_metrics
        ORDER BY date DESC
        LIMIT 7
        """
    ).fetchall()

    if not rows:
        return (
            "⌚ Chưa có dữ liệu Health Sync nào.\n\n"
            "Mở Dashboard web -> card Health Sync -> bấm Setup iPhone để lấy Webhook URL và nối Mi Band / Garmin qua Apple Health + Apple Shortcuts nhé."
        )

    history = [dict(r) for r in rows]
    today_row = next((h for h in history if h.get("date") == today_iso), None)
    target = today_row or history[0]

    steps = int(target.get("steps") or 0)
    pct = min(999, int(round(steps * 100 / 10000))) if steps > 0 else 0
    sleep_txt = _format_sleep_vn(int(target.get("sleep_minutes") or 0))
    rhr = int(target.get("resting_hr") or 0)
    kcal = int(round(float(target.get("active_calories") or 0)))

    def _avg(k: str) -> int:
        vals = [float(x.get(k) or 0) for x in history if float(x.get(k) or 0) > 0]
        return int(round(sum(vals) / len(vals))) if vals else 0

    avg_steps = _avg("steps")
    avg_sleep = _format_sleep_vn(_avg("sleep_minutes"))
    label_day = "Hôm nay" if today_row else f"Gần nhất ({target.get('date')})"

    lines = [
        f"⌚ Sức khỏe ({label_day}):",
        f"• Bước chân: {steps:,} / 10,000 ({pct}%)",
        f"• Giấc ngủ: {sleep_txt}",
        f"• Nhịp tim nghỉ: {rhr if rhr > 0 else '--'} bpm",
        f"• Calo vận động: {kcal if kcal > 0 else '--'} kcal",
    ]
    if target.get("wake_time") or target.get("bed_time"):
        lines.append(f"• Ngủ/Dậy: {target.get('bed_time') or '--'} -> {target.get('wake_time') or '--'}")
    lines.append(f"\n📊 Trung bình 7 ngày: {avg_steps:,} bước/ngày • Ngủ {avg_sleep}")

    try:
        from app.routers.strava_sync import format_duration_short
        since_7d = (_get_vn_today() - datetime.timedelta(days=6)).isoformat()
        w_rows = conn.execute(
            """
            SELECT date, start_time, sport_type, name, duration_sec, distance_m, calories, avg_hr
            FROM health_workouts
            WHERE date >= ?
            ORDER BY date DESC, start_time DESC
            LIMIT 10
            """,
            (since_7d,),
        ).fetchall()
        if w_rows:
            tot_sec = sum(int(r["duration_sec"] or 0) for r in w_rows)
            lines.append(f"\n🏋️ Tập luyện 7 ngày qua (Strava): {len(w_rows)} buổi • {format_duration_short(tot_sec)}")
            for wr in w_rows[:3]:
                parts = [f"{wr['date'][5:]} {wr['name'] or wr['sport_type']} ({format_duration_short(int(wr['duration_sec'] or 0))})"]
                dist_m = float(wr["distance_m"] or 0)
                if dist_m > 0:
                    parts.append(f"{dist_m / 1000.0:.2f} km")
                if float(wr["avg_hr"] or 0) > 0:
                    parts.append(f"{int(round(float(wr['avg_hr'])))} bpm")
                if float(wr["calories"] or 0) > 0:
                    parts.append(f"{int(round(float(wr['calories'])))} kcal")
                lines.append("• " + " · ".join(parts))
    except Exception as _exc:
        logger.debug("Ignored error in app/routers/health.py: %s", _exc)
    return "\n".join(lines)


@router.put("/api/health-metrics/{date_str}")
def put_health_metric_day(date_str: str, payload: ManualHealthPayload):
    d_iso = (date_str or "").strip()[:10]
    try:
        datetime.date.fromisoformat(d_iso)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid date format; expected YYYY-MM-DD")
    data = payload.model_dump(exclude_none=True)
    data["date"] = d_iso
    data["source"] = "manual"
    conn = get_db_connection()
    try:
        merged, ticked = upsert_health_metrics(conn, data)
        conn.commit()
    finally:
        conn.close()
    invalidate_health_summary_cache(broadcast=True, action="manual_edit")
    return {"status": "ok", "date": d_iso, "metrics": merged, "auto_ticked_habits": ticked}


def analyze_workout_coaching(workout: Dict[str, Any]) -> Dict[str, Any]:
    """Generate concise deterministic post-workout pacing, HR, and recovery coaching feedback."""
    sport = str(workout.get("sport_type") or "Workout")
    dur_min = int(round(int(workout.get("duration_sec") or 0) / 60.0))
    dist_km = round(float(workout.get("distance_m") or 0.0) / 1000.0, 2)
    avg_hr = int(round(float(workout.get("avg_hr") or 0)))
    cal = int(round(float(workout.get("calories") or 0)))

    intensity = "moderate"
    if avg_hr >= 165 or dur_min >= 75:
        intensity = "high"
    elif 0 < avg_hr < 130 and dur_min < 30:
        intensity = "light"

    tips: List[str] = []
    if intensity == "high":
        tips.append("Buổi tập cường độ cao — bổ sung thêm +500ml nước và ưu tiên ngủ đủ 7.5–8h tối nay.")
    elif intensity == "moderate":
        tips.append("Cường độ ổn định trong vùng aerobic — duy trì nhịp độ đều và giãn cơ nhẹ 5–10 phút.")
    else:
        tips.append("Buổi vận động nhẹ giúp phục hồi chủ động rất tốt.")
    if dist_km > 0 and dur_min > 0 and sport.lower() in ("run", "trailrun", "walk"):
        pace = dur_min / dist_km
        p_m = int(pace)
        p_s = int(round((pace - p_m) * 60))
        tips.append(f"Pace trung bình ~{p_m}:{p_s:02d} /km trên {dist_km} km ({cal} kcal).")

    return {
        "intensity": intensity,
        "duration_min": dur_min,
        "distance_km": dist_km,
        "avg_hr": avg_hr,
        "summary": " ".join(tips),
        "tips": tips,
    }


@router.get("/api/health/workouts")
def get_health_workouts(
    limit: int = Query(200, ge=1, le=300),
    days: int = Query(365, ge=1, le=730),
    sport_type: str = Query(""),
    source: str = Query(""),
    q: str = Query(""),
    offset: int = Query(0, ge=0, le=5000),
):
    from app.routers.strava_sync import get_workouts_summary
    conn = get_db_connection()
    try:
        return get_workouts_summary(conn, limit=limit, days=days, sport_type=sport_type, source=source, q=q, offset=offset)
    finally:
        conn.close()


@router.post("/api/health/workouts")
def create_manual_workout(payload: ManualWorkoutPayload):
    d_iso = _normalize_date(payload.date)
    st_t = _parse_hhmm(payload.start_time) or "07:00"
    sport = (payload.sport_type or "Workout").strip() or "Workout"
    name = (payload.name or "").strip() or sport
    dur_sec = int(payload.duration_min) * 60
    dist_m = round(float(payload.distance_km or 0.0) * 1000.0, 1)
    sid = f"manual:{d_iso}:{st_t}:{secrets.token_hex(4)}"
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO health_workouts (
                strava_id, date, start_time, sport_type, name, duration_sec, distance_m,
                calories, avg_hr, max_hr, source, raw_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'manual', '{}', CURRENT_TIMESTAMP)
            """,
            (sid, d_iso, st_t, sport, name, dur_sec, dist_m, float(payload.calories or 0), float(payload.avg_hr or 0), float(payload.max_hr or 0)),
        )
        new_id = cur.lastrowid
        conn.commit()
    finally:
        conn.close()
    invalidate_health_summary_cache(broadcast=True, action="workout_create")
    workout_obj = {
        "id": new_id,
        "strava_id": sid,
        "date": d_iso,
        "start_time": st_t,
        "sport_type": sport,
        "name": name,
        "duration_sec": dur_sec,
        "distance_m": dist_m,
        "calories": float(payload.calories or 0),
        "avg_hr": float(payload.avg_hr or 0),
        "max_hr": float(payload.max_hr or 0),
        "source": "manual",
    }
    return {"status": "ok", "workout": workout_obj, "coaching": analyze_workout_coaching(workout_obj)}


@router.delete("/api/health/workouts/{workout_id}")
def delete_health_workout(workout_id: str):
    wid_s = (workout_id or "").strip()
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        if wid_s.isdigit():
            cur.execute("DELETE FROM health_workouts WHERE id = ? OR strava_id = ?", (int(wid_s), wid_s))
        else:
            cur.execute("DELETE FROM health_workouts WHERE strava_id = ?", (wid_s,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Workout not found")
        conn.commit()
    finally:
        conn.close()
    invalidate_health_summary_cache(broadcast=True, action="workout_delete")
    return {"status": "ok", "deleted": wid_s}


@router.get("/api/health/workouts/{strava_id}/gpx")
def export_workout_gpx(strava_id: str):
    sid = (strava_id or "").strip()
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT name, sport_type, date, raw_json FROM health_workouts WHERE strava_id = ? OR CAST(id AS TEXT) = ?", (sid, sid)).fetchone()
    finally:
        conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Workout not found")
    try:
        raw_obj = json.loads(str(row["raw_json"] or "{}"))
    except Exception:
        raw_obj = {}
    pts = raw_obj.get("mi_fitness_track") if isinstance(raw_obj, dict) and isinstance(raw_obj.get("mi_fitness_track"), list) else []
    if not pts and isinstance(raw_obj, dict):
        s_ll = raw_obj.get("start_latlng")
        e_ll = raw_obj.get("end_latlng")
        if isinstance(s_ll, list) and len(s_ll) >= 2:
            pts.append(s_ll[:2])
        if isinstance(e_ll, list) and len(e_ll) >= 2:
            pts.append(e_ll[:2])
    if not pts:
        raise HTTPException(status_code=404, detail="No GPS track available for this workout")

    from xml.sax.saxutils import escape as _xml_esc
    w_name = _xml_esc(str(row["name"] or row["sport_type"] or "Workout"))
    trkpts = "\n".join(f'      <trkpt lat="{float(p[0]):.6f}" lon="{float(p[1]):.6f}"/>' for p in pts if isinstance(p, (list, tuple)) and len(p) >= 2)
    gpx_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<gpx version="1.1" creator="Life Hub OS v3.10">\n'
        f"  <trk><name>{w_name}</name><trkseg>\n{trkpts}\n  </trkseg></trk>\n"
        "</gpx>\n"
    )
    safe_fn = re.sub(r"[^A-Za-z0-9_-]", "_", sid) or "workout"
    return PlainTextResponse(
        content=gpx_xml,
        media_type="application/gpx+xml; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="workout_{safe_fn}.gpx"'},
    )


@router.get("/api/health/workouts/{strava_id}/coaching")
def get_workout_coaching(strava_id: str):
    sid = (strava_id or "").strip()
    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT id, strava_id, date, start_time, sport_type, name, duration_sec, distance_m, calories, avg_hr, max_hr, source "
            "FROM health_workouts WHERE strava_id = ? OR CAST(id AS TEXT) = ?",
            (sid, sid),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Workout not found")
    return {"status": "ok", "coaching": analyze_workout_coaching(dict(row))}


@router.get("/api/health/export")
def export_health_csv(format: str = Query("csv"), days: int = Query(365, ge=1, le=1095)):
    if (format or "csv").strip().lower() != "csv":
        raise HTTPException(status_code=400, detail="Only format=csv is supported")
    since_iso = (_get_vn_today() - datetime.timedelta(days=days)).isoformat()
    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT date, steps, sleep_minutes, bed_time, wake_time, resting_hr, avg_hr, "
            "active_calories, distance_km, workout_minutes, water_ml, source "
            "FROM health_metrics WHERE date >= ? ORDER BY date DESC",
            (since_iso,),
        ).fetchall()
    finally:
        conn.close()

    def _safe_csv(v: Any) -> Any:
        if isinstance(v, str) and v and v[0] in ("=", "+", "-", "@", "\t", "\r"):
            return f"'{v}"
        return v

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Date", "Steps", "Sleep_Min", "Bed_Time", "Wake_Time", "Resting_HR", "Avg_HR", "Active_Calories", "Distance_Km", "Workout_Min", "Water_Ml", "Source"])
    for r in rows:
        writer.writerow([
            _safe_csv(str(r["date"] or "")),
            int(r["steps"] or 0),
            int(r["sleep_minutes"] or 0),
            _safe_csv(str(r["bed_time"] or "")),
            _safe_csv(str(r["wake_time"] or "")),
            int(r["resting_hr"] or 0),
            int(r["avg_hr"] or 0),
            round(float(r["active_calories"] or 0), 1),
            round(float(r["distance_km"] or 0), 2),
            int(r["workout_minutes"] or 0),
            int(r["water_ml"] or 0),
            _safe_csv(str(r["source"] or "")),
        ])
    csv_bytes = ("\ufeff" + buf.getvalue()).encode("utf-8")
    return StreamingResponse(
        io.BytesIO(csv_bytes),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="lifehub_health_{days}d.csv"'},
    )


@router.get("/api/health/correlations")
def get_health_correlations(days: int = Query(30, ge=7, le=180)):
    """Correlate Health metrics (sleep, steps) with Journal mood ratings over trailing N days."""
    since_iso = (_get_vn_today() - datetime.timedelta(days=days)).isoformat()
    conn = get_db_connection()
    try:
        hm_rows = {
            str(r["date"]): dict(r)
            for r in conn.execute(
                "SELECT date, steps, sleep_minutes, workout_minutes FROM health_metrics WHERE date >= ?",
                (since_iso,),
            ).fetchall()
        }
        j_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT date, mood FROM journal_entries WHERE date >= ?",
                (since_iso,),
            ).fetchall()
        ]
    finally:
        conn.close()

    good_sleep_moods: List[bool] = []
    short_sleep_moods: List[bool] = []
    active_moods: List[bool] = []
    sedentary_moods: List[bool] = []
    for jr in j_rows:
        hm = hm_rows.get(str(jr["date"]))
        if not hm:
            continue
        is_pos = str(jr.get("mood") or "").lower() in ("great", "good", "happy", "amazing")
        slp = int(hm.get("sleep_minutes") or 0)
        if slp >= 420:
            good_sleep_moods.append(is_pos)
        elif slp > 0:
            short_sleep_moods.append(is_pos)
        if int(hm.get("steps") or 0) >= 8000 or int(hm.get("workout_minutes") or 0) >= 20:
            active_moods.append(is_pos)
        elif int(hm.get("steps") or 0) > 0:
            sedentary_moods.append(is_pos)

    def _rate(arr: List[bool]) -> Optional[float]:
        return round((sum(1 for x in arr if x) / float(len(arr))) * 100.0, 1) if arr else None

    return {
        "days": days,
        "paired_days": len(good_sleep_moods) + len(short_sleep_moods),
        "positive_mood_pct_good_sleep": _rate(good_sleep_moods),
        "positive_mood_pct_short_sleep": _rate(short_sleep_moods),
        "positive_mood_pct_active": _rate(active_moods),
        "positive_mood_pct_sedentary": _rate(sedentary_moods),
    }


@router.post("/api/health/workouts/sync")
async def post_sync_health_workouts(per_page: int = Query(30, ge=1, le=100), full: bool = Query(False)):
    from app.routers.strava_sync import get_workouts_summary, sync_strava_workouts
    sync_res = await asyncio.to_thread(sync_strava_workouts, per_page=per_page, full=full)
    if sync_res.get("status") == "error":
        raise HTTPException(status_code=502, detail=sync_res.get("error") or "Strava sync failed")

    def _load_summary():
        conn = get_db_connection()
        try:
            return get_workouts_summary(conn, limit=200, days=365)
        finally:
            conn.close()

    summary = await asyncio.to_thread(_load_summary)
    invalidate_health_summary_cache(broadcast=True, action="strava_sync")
    return {"sync": sync_res, **summary}


@router.get("/api/health/workouts/{strava_id}/streams")
async def get_health_workout_streams(strava_id: str):
    from app.routers.strava_sync import get_or_fetch_workout_streams
    return await asyncio.to_thread(get_or_fetch_workout_streams, strava_id)


def merge_health_metrics_fill_missing(conn, payload: Dict[str, Any]) -> Tuple[str, bool]:
    """Non-destructively insert missing day or fill only zero/empty fields on existing day."""
    date_iso = _normalize_date(payload.get("date"))
    existing_row = conn.execute("SELECT * FROM health_metrics WHERE date = ?", (date_iso,)).fetchone()
    incoming_stages = _parse_sleep_stages(payload)
    has_inc_stages = bool(incoming_stages.get("segments")) or any(
        int(incoming_stages.get(k) or 0) > 0 for k in ("deep", "light", "rem", "awake")
    )

    if not existing_row:
        upsert_health_metrics(conn, payload)
        return "inserted", has_inc_stages

    existing = dict(existing_row)
    existing_stages = _decode_sleep_stages(existing.get("sleep_stages"))
    existing_has_segs = bool(existing_stages.get("segments"))

    updates: Dict[str, Any] = {}
    int_fields = ("steps", "sleep_minutes", "resting_hr", "avg_hr")
    for k in int_fields:
        old_v = int(existing.get(k) or 0)
        new_v = _parse_int(payload.get(k))
        if old_v <= 0 and new_v and new_v > 0:
            updates[k] = new_v

    for k in ("active_calories", "distance_km"):
        old_f = float(existing.get(k) or 0.0)
        new_f = _parse_float(payload.get(k))
        if old_f <= 0.0 and new_f and new_f > 0.0:
            updates[k] = round(new_f, 2)

    for k in ("bed_time", "wake_time"):
        old_s = str(existing.get(k) or "").strip()
        new_s = _parse_hhmm(payload.get(k))
        if not old_s and new_s:
            updates[k] = new_s

    stages_backfilled = False
    if not existing_has_segs and has_inc_stages:
        merged_st = {
            "deep": int(incoming_stages.get("deep") or existing_stages.get("deep") or 0),
            "light": int(incoming_stages.get("light") or existing_stages.get("light") or 0),
            "rem": int(incoming_stages.get("rem") or existing_stages.get("rem") or 0),
            "awake": int(incoming_stages.get("awake") or existing_stages.get("awake") or 0),
            "segments": incoming_stages.get("segments") or [],
        }
        updates["sleep_stages"] = json.dumps(merged_st, ensure_ascii=False)
        stages_backfilled = True

    if not updates:
        return "unchanged", False

    if not str(existing.get("source") or "").strip() and payload.get("source"):
        updates["source"] = str(payload.get("source"))

    set_clause = ", ".join(f"{col} = ?" for col in updates)
    vals = list(updates.values()) + [date_iso]
    conn.execute(
        f"UPDATE health_metrics SET {set_clause}, updated_at = CURRENT_TIMESTAMP WHERE date = ?",
        vals,
    )
    return "filled", stages_backfilled


_XIAOMI_SLEEP_STATE_MAP = {
    2: "deep",
    3: "light",
    4: "rem",
    5: "awake",
}


def _parse_mi_fitness_aggregated_stream(text_stream, days_map: Dict[str, Dict[str, Any]]) -> None:
    reader = csv.DictReader(text_stream)
    for row in reader:
        tag = str(row.get("Tag") or "").strip()
        key = str(row.get("Key") or "").strip()
        if tag != "daily_report" or key not in ("steps", "calories", "heart_rate", "sleep"):
            continue
        try:
            ts = int(float(row.get("Time") or 0))
            val = json.loads(str(row.get("Value") or "{}"))
        except Exception:
            continue
        if ts <= 0 or not isinstance(val, dict):
            continue
        date_iso = datetime.datetime.fromtimestamp(ts, VN_TZ).strftime("%Y-%m-%d")
        rec = days_map.setdefault(date_iso, {"date": date_iso, "source": "mi_fitness_export"})

        if key == "steps":
            st = int(val.get("steps") or 0)
            dist_m = float(val.get("distance") or 0.0)
            if st > int(rec.get("steps") or 0):
                rec["steps"] = st
            if dist_m > 0 and float(rec.get("distance_km") or 0.0) <= 0:
                rec["distance_km"] = round(dist_m / 1000.0, 2)
        elif key == "calories":
            cal = float(val.get("calories") or 0.0)
            if cal > float(rec.get("active_calories") or 0.0):
                rec["active_calories"] = round(cal, 1)
        elif key == "heart_rate":
            rhr = int(val.get("avg_rhr") or 0)
            ahr = int(val.get("avg_hr") or 0)
            if rhr > 0:
                rec["resting_hr"] = rhr
            if ahr > 0:
                rec["avg_hr"] = ahr
        elif key == "sleep":
            tot_m = int(val.get("total_duration") or 0)
            if tot_m > int(rec.get("sleep_minutes") or 0):
                rec["sleep_minutes"] = tot_m
            segs_det = val.get("segment_details")
            if isinstance(segs_det, list) and segs_det:
                best_seg = max(segs_det, key=lambda x: int((x or {}).get("duration") or 0))
                if isinstance(best_seg, dict):
                    bt_ts = int(best_seg.get("bedtime") or 0)
                    wt_ts = int(best_seg.get("wake_up_time") or 0)
                    if bt_ts > 0 and not rec.get("bed_time"):
                        rec["bed_time"] = datetime.datetime.fromtimestamp(bt_ts, VN_TZ).strftime("%H:%M")
                    if wt_ts > 0 and not rec.get("wake_time"):
                        rec["wake_time"] = datetime.datetime.fromtimestamp(wt_ts, VN_TZ).strftime("%H:%M")
            st_obj = rec.setdefault("sleep_stages", {"deep": 0, "light": 0, "rem": 0, "awake": 0, "segments": []})
            if not st_obj.get("segments"):
                st_obj["deep"] = int(val.get("sleep_deep_duration") or st_obj.get("deep") or 0)
                st_obj["light"] = int(val.get("sleep_light_duration") or st_obj.get("light") or 0)
                st_obj["rem"] = int(val.get("sleep_rem_duration") or st_obj.get("rem") or 0)
                st_obj["awake"] = int(val.get("sleep_awake_duration") or st_obj.get("awake") or 0)


def _parse_mi_fitness_sleep_details_stream(text_stream, days_map: Dict[str, Dict[str, Any]]) -> None:
    reader = csv.DictReader(text_stream)
    best_dur_by_date: Dict[str, int] = {}
    for row in reader:
        if str(row.get("Key") or "").strip() != "sleep":
            continue
        try:
            val = json.loads(str(row.get("Value") or "{}"))
        except Exception:
            continue
        if not isinstance(val, dict):
            continue
        items = val.get("items")
        if not isinstance(items, list) or not items:
            continue
        wake_ts = int(val.get("wake_up_time") or val.get("device_wake_up_time") or row.get("Time") or 0)
        bed_ts = int(val.get("bedtime") or val.get("bed_timestamp") or 0)
        if wake_ts <= 0:
            continue
        dur_m = int(val.get("duration") or 0)
        date_iso = datetime.datetime.fromtimestamp(wake_ts, VN_TZ).strftime("%Y-%m-%d")
        if dur_m < best_dur_by_date.get(date_iso, -1):
            continue
        best_dur_by_date[date_iso] = dur_m

        segments: List[Dict[str, Any]] = []
        totals = {"deep": 0, "light": 0, "rem": 0, "awake": 0}
        for it in items:
            if not isinstance(it, dict):
                continue
            st_code = int(it.get("state") or 0)
            st_name = _XIAOMI_SLEEP_STATE_MAP.get(st_code)
            s_ts = int(it.get("start_time") or 0)
            e_ts = int(it.get("end_time") or 0)
            if not st_name or s_ts <= 0 or e_ts <= s_ts:
                continue
            seg_min = max(1, int(round((e_ts - s_ts) / 60.0)))
            totals[st_name] += seg_min
            segments.append({
                "stage": st_name,
                "start": datetime.datetime.fromtimestamp(s_ts, VN_TZ).strftime("%H:%M"),
                "end": datetime.datetime.fromtimestamp(e_ts, VN_TZ).strftime("%H:%M"),
                "duration_min": seg_min,
                "start_ts": s_ts,
                "end_ts": e_ts,
            })

        if not segments:
            continue
        rec = days_map.setdefault(date_iso, {"date": date_iso, "source": "mi_fitness_export"})
        if dur_m > 0 and int(rec.get("sleep_minutes") or 0) <= 0:
            rec["sleep_minutes"] = dur_m
        if bed_ts > 0:
            rec["bed_time"] = datetime.datetime.fromtimestamp(bed_ts, VN_TZ).strftime("%H:%M")
        rec["wake_time"] = datetime.datetime.fromtimestamp(wake_ts, VN_TZ).strftime("%H:%M")
        rec["sleep_stages"] = {
            "deep": int(val.get("sleep_deep_duration") or totals["deep"]),
            "light": int(val.get("sleep_light_duration") or totals["light"]),
            "rem": int(val.get("sleep_rem_duration") or totals["rem"]),
            "awake": int(val.get("sleep_awake_duration") or totals["awake"]),
            "segments": segments,
        }


def parse_mi_fitness_zip_or_csv(file_bytes: bytes, filename: str, password: str = "") -> List[Dict[str, Any]]:
    fname = (filename or "").lower()
    days_map: Dict[str, Dict[str, Any]] = {}

    if fname.endswith(".json"):
        parsed = json.loads(file_bytes.decode("utf-8", errors="ignore"))
        if isinstance(parsed, dict):
            parsed = parsed.get("days") or parsed.get("history") or [parsed]
        return [x for x in parsed if isinstance(x, dict) and x.get("date")] if isinstance(parsed, list) else []

    if fname.endswith(".csv"):
        txt = file_bytes.decode("utf-8", errors="ignore")
        if "Tag,Key" in txt[:300] or "aggregated" in fname:
            _parse_mi_fitness_aggregated_stream(io.StringIO(txt), days_map)
        else:
            _parse_mi_fitness_sleep_details_stream(io.StringIO(txt), days_map)
        return sorted(days_map.values(), key=lambda x: x["date"])

    if fname.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
            if password:
                zf.setpassword(password.encode("utf-8"))
            names = zf.namelist()
            agg_files = [n for n in names if "aggregated_fitness_data.csv" in n.lower()]
            fit_files = [n for n in names if "hlth_center_fitness_data.csv" in n.lower()]
            try:
                for af in agg_files:
                    with zf.open(af) as f:
                        _parse_mi_fitness_aggregated_stream(io.TextIOWrapper(f, encoding="utf-8", errors="ignore"), days_map)
                for ff in fit_files:
                    with zf.open(ff) as f:
                        _parse_mi_fitness_sleep_details_stream(io.TextIOWrapper(f, encoding="utf-8", errors="ignore"), days_map)
            except RuntimeError as zerr:
                raise ValueError(f"ZIP password error or corrupted archive: {zerr}") from zerr
        return sorted(days_map.values(), key=lambda x: x["date"])

    raise ValueError("Unsupported file format. Upload Mi Fitness .zip, .csv, or .json.")


@router.post("/api/health-metrics/import-bulk")
async def import_health_metrics_bulk(
    file: UploadFile = File(...),
    password: str = Form(""),
):
    max_import_bytes = 60 * 1024 * 1024
    raw_bytes = await file.read(max_import_bytes + 1)
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Empty file uploaded.")
    if len(raw_bytes) > max_import_bytes:
        raise HTTPException(status_code=413, detail="File too large (max 60MB).")

    fname = (file.filename or "").lower()
    if fname.endswith(".zip"):
        from app.routers.mifitness_import import import_mifitness_zip

        def _run_unified_zip() -> Dict[str, Any]:
            conn = get_db_connection()
            try:
                return import_mifitness_zip(raw_bytes, password.strip(), conn=conn, fill_missing_only=True)
            finally:
                conn.close()

        try:
            res = await asyncio.to_thread(_run_unified_zip)
        except (ValueError, RuntimeError) as ve:
            raise HTTPException(status_code=400, detail=str(ve))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Failed to parse export file: {exc}")

        invalidate_health_summary_cache()
        return {
            "status": "ok",
            "days_processed": res.get("days_total_parsed", 0),
            "days_inserted": res.get("days_inserted", 0),
            "days_filled": res.get("days_filled", 0),
            "sleep_stages_backfilled": res.get("sleep_stages_backfilled", 0),
            "workouts_inserted": res.get("workouts_inserted", 0),
            "workouts_enriched_strava": res.get("workouts_enriched_strava", 0),
        }

    try:
        day_records = await asyncio.to_thread(parse_mi_fitness_zip_or_csv, raw_bytes, file.filename or "", password.strip())
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Failed to parse export file: {exc}")

    def _apply_records() -> Tuple[int, int, int]:
        ins = 0
        fl = 0
        st_bf = 0
        if not day_records:
            return ins, fl, st_bf
        conn = get_db_connection()
        try:
            norm_dates = sorted({_normalize_date(rec.get("date")) for rec in day_records if rec.get("date")})
            existing_map: Dict[str, Dict[str, Any]] = {}
            if norm_dates:
                ex_rows = conn.execute(
                    "SELECT date, steps, sleep_minutes, bed_time, wake_time, resting_hr, avg_hr, "
                    "active_calories, distance_km, sleep_stages, source FROM health_metrics "
                    "WHERE date >= ? AND date <= ?",
                    (norm_dates[0], norm_dates[-1]),
                ).fetchall()
                existing_map = {str(r["date"]): dict(r) for r in ex_rows}

            batch_stmts: List[Tuple[str, Tuple[Any, ...]]] = []
            for rec in day_records:
                d_iso = _normalize_date(rec.get("date"))
                ex = existing_map.get(d_iso)
                incoming_stages = _parse_sleep_stages(rec)
                has_inc_stages = bool(incoming_stages.get("segments")) or any(
                    int(incoming_stages.get(k) or 0) > 0 for k in ("deep", "light", "rem", "awake")
                )
                if ex is None:
                    stages_json = json.dumps(incoming_stages, ensure_ascii=False) if has_inc_stages else ""
                    batch_stmts.append((
                        """
                        INSERT INTO health_metrics (
                            date, steps, sleep_minutes, bed_time, wake_time,
                            resting_hr, avg_hr, active_calories, distance_km,
                            sleep_stages, source, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                        ON CONFLICT(date) DO UPDATE SET
                            steps = CASE WHEN health_metrics.steps <= 0 THEN excluded.steps ELSE health_metrics.steps END,
                            sleep_minutes = CASE WHEN health_metrics.sleep_minutes <= 0 THEN excluded.sleep_minutes ELSE health_metrics.sleep_minutes END,
                            updated_at = CURRENT_TIMESTAMP
                        """,
                        (
                            d_iso,
                            int(_parse_int(rec.get("steps")) or 0),
                            int(_parse_int(rec.get("sleep_minutes")) or 0),
                            _parse_hhmm(rec.get("bed_time")),
                            _parse_hhmm(rec.get("wake_time")),
                            int(_parse_int(rec.get("resting_hr")) or 0),
                            int(_parse_int(rec.get("avg_hr")) or 0),
                            round(float(_parse_float(rec.get("active_calories")) or 0.0), 2),
                            round(float(_parse_float(rec.get("distance_km")) or 0.0), 2),
                            stages_json,
                            str(rec.get("source") or "mi_fitness_export"),
                        ),
                    ))
                    ins += 1
                    if has_inc_stages:
                        st_bf += 1
                else:
                    ex_stages = _decode_sleep_stages(ex.get("sleep_stages"))
                    ex_has_segs = bool(ex_stages.get("segments"))
                    updates: Dict[str, Any] = {}
                    for k in ("steps", "sleep_minutes", "resting_hr", "avg_hr"):
                        new_v = _parse_int(rec.get(k))
                        if int(ex.get(k) or 0) <= 0 and new_v and new_v > 0:
                            updates[k] = new_v
                    for k in ("active_calories", "distance_km"):
                        new_f = _parse_float(rec.get(k))
                        if float(ex.get(k) or 0.0) <= 0.0 and new_f and new_f > 0.0:
                            updates[k] = round(new_f, 2)
                    for k in ("bed_time", "wake_time"):
                        new_s = _parse_hhmm(rec.get(k))
                        if not str(ex.get(k) or "").strip() and new_s:
                            updates[k] = new_s
                    if not ex_has_segs and has_inc_stages:
                        merged_st = {
                            "deep": int(incoming_stages.get("deep") or ex_stages.get("deep") or 0),
                            "light": int(incoming_stages.get("light") or ex_stages.get("light") or 0),
                            "rem": int(incoming_stages.get("rem") or ex_stages.get("rem") or 0),
                            "awake": int(incoming_stages.get("awake") or ex_stages.get("awake") or 0),
                            "segments": incoming_stages.get("segments") or [],
                        }
                        updates["sleep_stages"] = json.dumps(merged_st, ensure_ascii=False)
                        st_bf += 1
                    if updates:
                        set_clause = ", ".join(f"{col} = ?" for col in updates)
                        batch_stmts.append((
                            f"UPDATE health_metrics SET {set_clause}, updated_at = CURRENT_TIMESTAMP WHERE date = ?",
                            tuple(updates.values()) + (d_iso,),
                        ))
                        fl += 1
            if batch_stmts:
                from app.core.sync_helpers import exec_chunked_batch
                exec_chunked_batch(conn, batch_stmts, chunk_size=50)
            return ins, fl, st_bf
        finally:
            conn.close()

    inserted, filled, stages_backfilled = await asyncio.to_thread(_apply_records)
    invalidate_health_summary_cache()

    return {
        "status": "ok",
        "days_processed": len(day_records),
        "days_inserted": inserted,
        "days_filled": filled,
        "sleep_stages_backfilled": stages_backfilled,
    }


@router.post("/api/health/import/mifitness")
async def post_import_mifitness_zip(
    file: UploadFile = File(...),
    password: str = Form(""),
):
    from app.routers.mifitness_import import import_mifitness_zip
    max_import_bytes = 60 * 1024 * 1024
    raw_bytes = await file.read(max_import_bytes + 1)
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")
    if len(raw_bytes) > max_import_bytes:
        raise HTTPException(status_code=413, detail="File too large (max 60MB).")
    try:
        res = await asyncio.to_thread(import_mifitness_zip, raw_bytes, password)
        invalidate_health_summary_cache()
        return res
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=f"Invalid ZIP password or archive: {e}")
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Mi Fitness import failed: {e}")


def compute_sleep_recovery_coaching(conn, target_wake_hhmm: str = "") -> Dict[str, Any]:
    """Analyze last-night sleep stages, 7-day baseline, recovery score, and optimal bedtime for tomorrow's schedule."""
    today_vn = _get_vn_today()
    today_iso = today_vn.isoformat()
    tomorrow_iso = (today_vn + datetime.timedelta(days=1)).isoformat()

    rows = [
        dict(r)
        for r in conn.execute(
            "SELECT date, sleep_minutes, bed_time, wake_time, resting_hr, avg_hr, sleep_stages "
            "FROM health_metrics WHERE sleep_minutes > 0 ORDER BY date DESC LIMIT 7"
        ).fetchall()
    ]

    latest = rows[0] if rows else None
    sleep_min = int(latest.get("sleep_minutes") or 0) if latest else 0
    stages = _decode_sleep_stages(latest.get("sleep_stages")) if latest else {"deep": 0, "light": 0, "rem": 0, "awake": 0, "segments": []}
    deep_m = int(stages.get("deep") or 0)
    light_m = int(stages.get("light") or 0)
    rem_m = int(stages.get("rem") or 0)
    awake_m = int(stages.get("awake") or 0)

    baseline_vals = [int(r.get("sleep_minutes") or 0) for r in rows if int(r.get("sleep_minutes") or 0) > 0]
    baseline_7d_min = int(round(sum(baseline_vals) / len(baseline_vals))) if baseline_vals else 0

    # Find tomorrow's earliest scheduled obligation
    earliest_event: Optional[Dict[str, str]] = None
    candidates: List[Tuple[str, str, str]] = []
    try:
        cal_rows = conn.execute(
            "SELECT title, start_time FROM calendar_events WHERE date = ? AND COALESCE(all_day, 0) = 0 AND start_time != '' ORDER BY start_time ASC LIMIT 3",
            (tomorrow_iso,),
        ).fetchall()
        for cr in cal_rows:
            st = _parse_hhmm(cr["start_time"])
            if st:
                candidates.append((st, str(cr["title"] or "Sự kiện"), "calendar"))
    except Exception as _exc:
        logger.debug("Ignored error in app/routers/health.py: %s", _exc)
    try:
        ex_rows = conn.execute(
            "SELECT course_name, start_time FROM hust_exams WHERE date = ? AND start_time != '' ORDER BY start_time ASC LIMIT 3",
            (tomorrow_iso,),
        ).fetchall()
        for er in ex_rows:
            st = _parse_hhmm(er["start_time"])
            if st:
                candidates.append((st, f"Thi: {er['course_name']}", "exam"))
    except Exception as _exc:
        logger.debug("Ignored error in app/routers/health.py: %s", _exc)

    if candidates:
        candidates.sort(key=lambda x: x[0])
        earliest_event = {"start_time": candidates[0][0], "title": candidates[0][1], "source": candidates[0][2]}

    wake_clean = _parse_hhmm(target_wake_hhmm)
    if not wake_clean:
        if earliest_event:
            eh, em = map(int, earliest_event["start_time"].split(":"))
            wake_dt = datetime.datetime(today_vn.year, today_vn.month, today_vn.day, eh, em) - datetime.timedelta(minutes=75)
            wake_clean = wake_dt.strftime("%H:%M")
        elif latest and _parse_hhmm(latest.get("wake_time")):
            wake_clean = _parse_hhmm(latest.get("wake_time"))
        else:
            wake_clean = "06:30"

    wh, wm = map(int, wake_clean.split(":"))
    wake_dt_ref = datetime.datetime(2026, 1, 2, wh, wm)
    recommended_sleep_min = 450
    recommended_bedtime = (wake_dt_ref - datetime.timedelta(minutes=recommended_sleep_min)).strftime("%H:%M")

    # Compute recovery score (0-100): duration (55), deep+REM quality (30), resting HR (15)
    recovery_score = 0
    if sleep_min > 0:
        dur_pts = min(55, int(round((sleep_min / 450.0) * 55.0)))
        stage_total = deep_m + light_m + rem_m
        if stage_total > 0:
            quality_ratio = (deep_m + rem_m) / float(stage_total)
            stage_pts = min(30, int(round((quality_ratio / 0.42) * 30.0)))
        else:
            stage_pts = 18 if sleep_min >= 420 else 12
        rhr = int((latest or {}).get("resting_hr") or (latest or {}).get("avg_hr") or 0)
        hr_pts = 15 if (45 <= rhr <= 75) else (10 if rhr > 0 else 8)
        recovery_score = min(100, dur_pts + stage_pts + hr_pts)

    if sleep_min == 0:
        verdict = "no_data"
        advice = f"Chưa có dữ liệu giấc ngủ gần đây. Hãy đặt mục tiêu đi ngủ trước {recommended_bedtime} để dậy lúc {wake_clean}."
    elif recovery_score >= 82:
        verdict = "optimal"
        advice = f"Phục hồi rất tốt ({recovery_score}/100, ngủ {_format_sleep_vn(sleep_min)}). Duy trì giờ đi ngủ quanh {recommended_bedtime}."
    elif recovery_score >= 62:
        verdict = "moderate"
        advice = f"Phục hồi khá ({recovery_score}/100). Tối nay nên ngủ sớm lúc {recommended_bedtime} để đủ 7.5 giờ cho ngày mai ({wake_clean})."
    else:
        verdict = "low"
        advice = f"Thiếu ngủ hoặc ngủ sâu/REM thấp ({recovery_score}/100). Ưu tiên ngủ trước {recommended_bedtime} và hạn chế caffeine sau 14:00."

    # Sleep debt & circadian consistency over last 7 nights
    sleep_debt_7d_min = sum(max(0, 450 - int(v)) for v in baseline_vals)
    bed_rel_vals = [
        _hhmm_to_rel_hours(str(r.get("bed_time") or ""), True)
        for r in rows
        if str(r.get("bed_time") or "").strip()
    ]
    bed_rel_clean = [float(x) for x in bed_rel_vals if x is not None]
    if len(bed_rel_clean) >= 2:
        mean_b = sum(bed_rel_clean) / float(len(bed_rel_clean))
        var_b = sum((x - mean_b) ** 2 for x in bed_rel_clean) / float(len(bed_rel_clean))
        bedtime_std_min = int(round(math.sqrt(var_b) * 60.0))
        circadian_score = max(0, min(100, int(round(100.0 - bedtime_std_min * 1.1))))
    else:
        bedtime_std_min = 0
        circadian_score = 80 if bed_rel_clean else 0

    return {
        "today": today_iso,
        "latest_date": latest.get("date") if latest else "",
        "sleep_minutes": sleep_min,
        "sleep_label": _format_sleep_vn(sleep_min),
        "bed_time": (latest or {}).get("bed_time") or "",
        "wake_time": (latest or {}).get("wake_time") or "",
        "sleep_stages": {
            "deep": deep_m,
            "light": light_m,
            "rem": rem_m,
            "awake": awake_m,
            "deep_pct": round((deep_m / sleep_min) * 100.0, 1) if sleep_min > 0 else 0.0,
            "rem_pct": round((rem_m / sleep_min) * 100.0, 1) if sleep_min > 0 else 0.0,
        },
        "baseline_7d_minutes": baseline_7d_min,
        "baseline_7d_label": _format_sleep_vn(baseline_7d_min),
        "sleep_debt_7d_min": sleep_debt_7d_min,
        "bedtime_std_min": bedtime_std_min,
        "circadian_score": circadian_score,
        "recovery_score": recovery_score,
        "verdict": verdict,
        "target_wake_time": wake_clean,
        "recommended_bedtime": recommended_bedtime,
        "tomorrow_earliest_event": earliest_event,
        "coaching_advice": advice,
    }


@router.get("/api/health/sleep-coach")
def get_health_sleep_coach(target_wake_hhmm: str = Query("")):
    wake_in = (target_wake_hhmm or "").strip()
    if wake_in and not _parse_hhmm(wake_in):
        raise HTTPException(status_code=400, detail="Invalid target_wake_hhmm; expected HH:MM")
    conn = get_db_connection()
    try:
        return compute_sleep_recovery_coaching(conn, target_wake_hhmm=wake_in)
    finally:
        conn.close()
