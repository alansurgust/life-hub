from __future__ import annotations

import asyncio
import base64
from collections import OrderedDict
import datetime
import hmac
import logging
import math
import os
import secrets
import sqlite3
import threading
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, HTTPException, Query, Request
import httpx
from pydantic import BaseModel

from app.database import cache_get, cache_invalidate, cache_set, get_db_connection, is_turso_enabled

logger = logging.getLogger("life_hub.location")
router = APIRouter()
VN_TZ = datetime.timezone(datetime.timedelta(hours=7))
_MAX_REVERSE_GEO_CACHE = 1000
_REVERSE_GEO_CACHE: OrderedDict = OrderedDict()
_REVERSE_GEO_LOCK = threading.Lock()


def _reverse_cache_get(key: Tuple[float, float]) -> Optional[str]:
    with _REVERSE_GEO_LOCK:
        val = _REVERSE_GEO_CACHE.get(key)
        if val is not None:
            _REVERSE_GEO_CACHE.move_to_end(key)
        return val


def _reverse_cache_put(key: Tuple[float, float], val: str) -> None:
    with _REVERSE_GEO_LOCK:
        _REVERSE_GEO_CACHE[key] = val
        _REVERSE_GEO_CACHE.move_to_end(key)
        while len(_REVERSE_GEO_CACHE) > _MAX_REVERSE_GEO_CACHE:
            _REVERSE_GEO_CACHE.popitem(last=False)


def _get_vn_today() -> datetime.date:
    return datetime.datetime.now(VN_TZ).date()


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * (math.sin(dl / 2.0) ** 2)
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def get_or_create_owntracks_secret() -> str:
    env_sec = os.environ.get("OWNTRACKS_SECRET", "").strip()
    if env_sec:
        return env_sec
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = 'owntracks_secret'").fetchone()
        if row and str(row["value"] or "").strip():
            return str(row["value"]).strip()
        new_sec = secrets.token_urlsafe(18)
        conn.execute(
            "INSERT INTO settings (key, value) VALUES ('owntracks_secret', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (new_sec,),
        )
        conn.commit()
        return new_sec
    finally:
        conn.close()


def _verify_owntracks_request(request: Request) -> bool:
    expected = get_or_create_owntracks_secret()
    if not expected:
        return False

    h_sec = (request.headers.get("X-OwnTracks-Secret") or "").strip()
    if h_sec and hmac.compare_digest(h_sec, expected):
        return True

    auth = (request.headers.get("Authorization") or "").strip()
    if auth.lower().startswith("basic "):
        try:
            decoded = base64.b64decode(auth[6:].strip()).decode("utf-8", errors="ignore")
            _, pwd = decoded.split(":", 1) if ":" in decoded else ("", decoded)
            if pwd and hmac.compare_digest(pwd.strip(), expected):
                return True
        except Exception as _exc:
            logger.debug("Ignored error in app/routers/location.py: %s", _exc)
    if auth.lower().startswith("bearer "):
        tok = auth[7:].strip()
        if tok and hmac.compare_digest(tok, expected):
            return True
    return False


def _ensure_default_places(conn) -> List[Dict[str, Any]]:
    use_cache = is_turso_enabled() and not isinstance(conn, sqlite3.Connection)
    if use_cache:
        cached = cache_get("saved_places")
        if isinstance(cached, list) and cached:
            return cached
    rows = conn.execute("SELECT id, name, lat, lon, radius_m FROM saved_places ORDER BY id ASC").fetchall()
    if not rows:
        try:
            conn.execute(
                "INSERT OR IGNORE INTO saved_places (name, lat, lon, radius_m) VALUES (?, ?, ?, ?)",
                ("Đại học Bách khoa Hà Nội (HUST)", 21.0045, 105.8431, 350),
            )
            conn.commit()
            rows = conn.execute("SELECT id, name, lat, lon, radius_m FROM saved_places ORDER BY id ASC").fetchall()
        except Exception as _exc:
            logger.debug("Ignored error in app/routers/location.py: %s", _exc)
    res = [dict(r) for r in rows]
    if use_cache and res:
        cache_set("saved_places", res, ttl_sec=30.0)
    return res


def _match_saved_place(lat: float, lon: float, places: List[Dict[str, Any]]) -> str:
    best_name = ""
    best_dist = float("inf")
    for p in places:
        try:
            rad = float(p.get("radius_m") or 150)
            d = _haversine_m(lat, lon, float(p["lat"]), float(p["lon"]))
            if d <= rad and d < best_dist:
                best_dist = d
                best_name = str(p.get("name") or "")
        except Exception:
            continue
    return best_name


def _compute_day_from_points(
    conn,
    date_iso: str,
    points: List[Dict[str, Any]],
    places: List[Dict[str, Any]],
    include_overnight: bool = True,
    resolve_geocodes: bool = True,
    geo_budget: Optional[List[int]] = None,
) -> Dict[str, Any]:
    if not points:
        return {
            "date": date_iso,
            "total_km": 0.0,
            "point_count": 0,
            "max_speed_kmh": 0,
            "last_battery": None,
            "first_time": "",
            "last_time": "",
            "stops": [],
            "points": [],
        }

    total_m = 0.0
    max_vel = 0
    last_batt = None
    prev_pt: Optional[Dict[str, Any]] = None

    for pt in points:
        if not pt.get("place_name"):
            matched = _match_saved_place(float(pt["lat"]), float(pt["lon"]), places)
            if matched:
                pt["place_name"] = matched

        vel = int(pt.get("vel") or 0)
        if vel > max_vel and vel <= 180:
            max_vel = vel
        batt = int(pt.get("batt") if pt.get("batt") is not None else -1)
        if 0 <= batt <= 100:
            last_batt = batt

        acc = int(pt.get("acc") or 0)
        if acc > 100:
            continue

        if prev_pt is not None:
            dist_m = _haversine_m(
                float(prev_pt["lat"]), float(prev_pt["lon"]),
                float(pt["lat"]), float(pt["lon"]),
            )
            dt = max(0, int(pt["tst"]) - int(prev_pt["tst"]))
            if dist_m < 15.0 and acc > 50:
                continue
            if dt > 0 and (dist_m / dt) * 3.6 > 180.0:
                continue
            # Filter indoor stationary GPS drift (same saved place or <=120m with low speed)
            same_saved = bool(prev_pt.get("place_name") and prev_pt.get("place_name") == pt.get("place_name"))
            if same_saved:
                prev_pt = pt
                continue
            if dist_m <= 120.0 and vel <= 4 and int(prev_pt.get("vel") or 0) <= 4:
                continue
            total_m += dist_m
        prev_pt = pt

    # Detect stops (clusters within 250m for >= 5 minutes, or matching a saved place)
    raw_stops: List[Dict[str, Any]] = []
    cluster: List[Dict[str, Any]] = []

    def _flush_cluster(cl: List[Dict[str, Any]]) -> None:
        if not cl:
            return
        start_tst = int(cl[0]["tst"])
        end_tst = int(cl[-1]["tst"])
        dur_min = round(max(0, end_tst - start_tst) / 60.0)
        named = next((p.get("place_name") for p in cl if p.get("place_name")), "")
        if dur_min >= 5 or named:
            avg_lat = sum(float(p["lat"]) for p in cl) / len(cl)
            avg_lon = sum(float(p["lon"]) for p in cl) / len(cl)
            raw_stops.append({
                "place_name": named or f"Điểm dừng ({avg_lat:.4f}, {avg_lon:.4f})",
                "is_named": bool(named),
                "lat": round(avg_lat, 6),
                "lon": round(avg_lon, 6),
                "start_time": cl[0]["time"],
                "end_time": cl[-1]["time"],
                "duration_min": dur_min,
                "_start_tst": start_tst,
                "_end_tst": end_tst,
                "_count": len(cl),
            })

    for pt in points:
        if not cluster:
            cluster = [pt]
            continue
        c_lat = sum(float(p["lat"]) for p in cluster) / len(cluster)
        c_lon = sum(float(p["lon"]) for p in cluster) / len(cluster)
        d_centroid = _haversine_m(c_lat, c_lon, float(pt["lat"]), float(pt["lon"]))
        cl_named = next((p.get("place_name") for p in cluster if p.get("place_name")), "")
        same_named = bool(cl_named and cl_named == pt.get("place_name"))
        if d_centroid <= 250.0 or same_named:
            cluster.append(pt)
        else:
            _flush_cluster(cluster)
            cluster = [pt]
    _flush_cluster(cluster)

    # Post-merge consecutive stops that are nearby (<= 350m) or share the same named place (gap <= 30 min)
    merged: List[Dict[str, Any]] = []
    for st in raw_stops:
        if not merged:
            merged.append(st)
            continue
        prev = merged[-1]
        gap_min = (st["_start_tst"] - prev["_end_tst"]) / 60.0
        dist_m = _haversine_m(prev["lat"], prev["lon"], st["lat"], st["lon"])
        same_place = bool(prev["is_named"] and st["is_named"] and prev["place_name"] == st["place_name"])
        if gap_min <= 30.0 and (same_place or dist_m <= 350.0):
            total_cnt = prev["_count"] + st["_count"]
            new_lat = (prev["lat"] * prev["_count"] + st["lat"] * st["_count"]) / total_cnt
            new_lon = (prev["lon"] * prev["_count"] + st["lon"] * st["_count"]) / total_cnt
            prev["lat"] = round(new_lat, 6)
            prev["lon"] = round(new_lon, 6)
            prev["end_time"] = st["end_time"]
            prev["_end_tst"] = max(prev["_end_tst"], st["_end_tst"])
            prev["_count"] = total_cnt
            prev["duration_min"] = round(max(0, prev["_end_tst"] - prev["_start_tst"]) / 60.0)
            if not prev["is_named"] and st["is_named"]:
                prev["place_name"] = st["place_name"]
                prev["is_named"] = True
            elif not prev["is_named"]:
                prev["place_name"] = f"Điểm dừng ({prev['lat']:.4f}, {prev['lon']:.4f})"
        else:
            merged.append(st)

    # Overnight stitching across midnight: connect early-morning stop with previous night's trailing points
    if include_overnight and merged and merged[0]["start_time"] < "10:00":
        first_stop = merged[0]
        try:
            prev_date = (datetime.date.fromisoformat(date_iso) - datetime.timedelta(days=1)).isoformat()
            prev_label = f"{prev_date[8:10]}/{prev_date[5:7]}"
            prev_rows = conn.execute(
                "SELECT tst, time, lat, lon, place_name FROM location_points WHERE date = ? ORDER BY tst DESC, id DESC LIMIT 300",
                (prev_date,),
            ).fetchall()
            prev_start_pt = None
            for pr in prev_rows:
                p_lat = float(pr["lat"])
                p_lon = float(pr["lon"])
                p_name = str(pr["place_name"] or "").strip() or _match_saved_place(p_lat, p_lon, places)
                same_named = bool(first_stop["is_named"] and p_name and p_name == first_stop["place_name"])
                near_first = _haversine_m(first_stop["lat"], first_stop["lon"], p_lat, p_lon) <= 350.0
                if same_named or near_first:
                    prev_start_pt = pr
                else:
                    break

            if prev_start_pt is not None:
                first_stop["start_time"] = f"{prev_start_pt['time']} ({prev_label})"
                first_stop["_start_tst"] = int(prev_start_pt["tst"])
                first_stop["duration_min"] = round(max(0, first_stop["_end_tst"] - first_stop["_start_tst"]) / 60.0)
                first_stop["is_overnight"] = True
                if not first_stop["is_named"]:
                    first_stop["place_name"] = f"Overnight ({first_stop['lat']:.4f}, {first_stop['lon']:.4f})"
            elif first_stop["start_time"] <= "03:00" and first_stop["duration_min"] >= 180:
                first_stop["is_overnight"] = True
                if not first_stop["is_named"]:
                    first_stop["place_name"] = f"Overnight ({first_stop['lat']:.4f}, {first_stop['lon']:.4f})"
        except Exception as _exc:
            logger.debug("Ignored error in app/routers/location.py: %s", _exc)

    if resolve_geocodes:
        budget = geo_budget if geo_budget is not None else [5]
        for s in merged:
            if not s["is_named"]:
                resolved = _resolve_stop_place_name(conn, float(s["lat"]), float(s["lon"]), budget)
                if resolved:
                    s["place_name"] = f"Overnight • {resolved}" if s.get("is_overnight") else resolved

    stops: List[Dict[str, Any]] = [
        {
            "place_name": s["place_name"],
            "is_named": s["is_named"],
            "is_overnight": bool(s.get("is_overnight")),
            "lat": s["lat"],
            "lon": s["lon"],
            "start_time": s["start_time"],
            "end_time": s["end_time"],
            "duration_min": s["duration_min"],
        }
        for s in merged
    ]

    return {
        "date": date_iso,
        "total_km": round(total_m / 1000.0, 2),
        "point_count": len(points),
        "max_speed_kmh": max_vel,
        "last_battery": last_batt,
        "first_time": points[0]["time"],
        "last_time": points[-1]["time"],
        "stops": stops,
        "points": [
            {
                "tst": int(p["tst"]),
                "time": p["time"],
                "lat": float(p["lat"]),
                "lon": float(p["lon"]),
                "acc": int(p.get("acc") or 0),
                "vel": int(p.get("vel") or 0),
                "batt": int(p.get("batt") if p.get("batt") is not None else -1),
                "place_name": str(p.get("place_name") or ""),
            }
            for p in points
        ],
    }


def _filter_and_classify_points(points: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Filter GPS outliers (>180 km/h jump or high inaccuracy), collapse tight stationary drift, and classify segment modes."""
    if not points:
        return [], []
    # Preserve sparse days (e.g. <= 5 points) up to 250m accuracy so coarse fixes aren't wiped out completely
    max_acc_m = 250 if len(points) <= 5 else 100
    cleaned: List[Dict[str, Any]] = []
    last_idx = len(points) - 1
    for idx, pt in enumerate(points):
        acc = int(pt.get("acc") or 0)
        if acc > max_acc_m:
            continue
        if cleaned:
            prev = cleaned[-1]
            dt = max(0, int(pt["tst"]) - int(prev["tst"]))
            d = _haversine_m(float(prev["lat"]), float(prev["lon"]), float(pt["lat"]), float(pt["lon"]))
            if dt > 0 and (d / dt) * 3.6 > 180.0:
                continue
            # Collapse intermediate stationary drift (<10m within <120s with same place), keeping the day's final point
            if idx != last_idx and d < 10.0 and dt < 120 and str(pt.get("place_name") or "") == str(prev.get("place_name") or ""):
                continue
        cleaned.append(pt)

    segments: List[Dict[str, Any]] = []
    for i in range(1, len(cleaned)):
        p1, p2 = cleaned[i - 1], cleaned[i]
        d = _haversine_m(float(p1["lat"]), float(p1["lon"]), float(p2["lat"]), float(p2["lon"]))
        dt = max(1, int(p2["tst"]) - int(p1["tst"]))
        speed_kmh = round((d / dt) * 3.6, 1)
        vel = float(p2.get("vel") or 0)
        eff_spd = max(speed_kmh, vel) if speed_kmh <= 120.0 else vel
        if d < 25.0 and eff_spd < 2.0:
            mode = "stationary"
        elif eff_spd < 7.0:
            mode = "walking"
        elif eff_spd < 18.0:
            mode = "bike"
        elif eff_spd < 40.0:
            mode = "bus"
        else:
            mode = "car"
        if segments and segments[-1]["mode"] == mode and (int(p1["tst"]) - segments[-1]["_end_tst"]) <= 180:
            seg = segments[-1]
            seg["distance_m"] = round(seg["distance_m"] + d, 1)
            seg["end_time"] = p2["time"]
            seg["_end_tst"] = int(p2["tst"])
            seg["duration_min"] = round(max(1, seg["_end_tst"] - seg["_start_tst"]) / 60.0, 1)
        else:
            segments.append({
                "mode": mode,
                "start_time": p1["time"],
                "end_time": p2["time"],
                "distance_m": round(d, 1),
                "duration_min": round(max(1, dt) / 60.0, 1),
                "_start_tst": int(p1["tst"]),
                "_end_tst": int(p2["tst"]),
            })
    for seg in segments:
        seg.pop("_start_tst", None)
        seg.pop("_end_tst", None)
    return cleaned, segments


def _fetch_osrm_snapped_polyline(date_iso: str, points: List[Dict[str, Any]]) -> List[List[float]]:
    if len(points) < 2:
        return []
    dedup_pts: List[Dict[str, Any]] = []
    for p in points:
        lat_f, lon_f = float(p["lat"]), float(p["lon"])
        if not dedup_pts:
            dedup_pts.append(p)
            continue
        prev = dedup_pts[-1]
        if abs(lat_f - float(prev["lat"])) >= 0.00014 or abs(lon_f - float(prev["lon"])) >= 0.00014:
            dedup_pts.append(p)
    if len(dedup_pts) > 80:
        step = max(1, len(dedup_pts) // 80)
        sampled_pts = dedup_pts[::step]
        if sampled_pts[-1] is not dedup_pts[-1]:
            sampled_pts.append(dedup_pts[-1])
        dedup_pts = sampled_pts[:80]

    cache_key = (date_iso, len(dedup_pts), int(points[-1]["tst"]))
    snap_cached = cache_get(f"osrm_snap:{cache_key}")
    if isinstance(snap_cached, list):
        return snap_cached
    if len(dedup_pts) < 2:
        return []

    coords = ";".join(f"{float(p['lon']):.5f},{float(p['lat']):.5f}" for p in dedup_pts)
    radiuses = ";".join("45" for _ in dedup_pts)
    snapped_coords: List[List[float]] = []
    try:
        r = httpx.get(
            f"https://router.project-osrm.org/match/v1/driving/{coords}",
            params={"overview": "simplified", "geometries": "geojson", "tidy": "true", "radiuses": radiuses},
            timeout=3.5,
        )
        if r.status_code == 200:
            matchings = r.json().get("matchings") or []
            for m in matchings:
                geom = (m.get("geometry") or {}).get("coordinates") or []
                for lon_v, lat_v in geom:
                    snapped_coords.append([round(float(lat_v), 6), round(float(lon_v), 6)])
    except Exception:
        snapped_coords = []
    if snapped_coords:
        cache_set(f"osrm_snap:{cache_key}", snapped_coords, ttl_sec=600.0)
    return snapped_coords


def compute_day_route_summary(conn, date_iso: str, snapped: bool = False, resolve_geocodes: bool = True) -> Dict[str, Any]:
    rows = conn.execute(
        "SELECT tst, date, time, lat, lon, acc, alt, vel, batt, tid, device, trigger, place_name "
        "FROM location_points WHERE date = ? ORDER BY tst ASC, id ASC",
        (date_iso,),
    ).fetchall()
    raw_points = [dict(r) for r in rows]
    places = _ensure_default_places(conn) if raw_points else []
    points, segments = _filter_and_classify_points(raw_points)
    summary = _compute_day_from_points(conn, date_iso, points, places, include_overnight=True, resolve_geocodes=resolve_geocodes)
    summary["segments"] = segments
    summary["raw_point_count"] = len(raw_points)
    if snapped and len(points) >= 2:
        summary["snapped_polyline"] = _fetch_osrm_snapped_polyline(date_iso, points)
    return summary


class SavedPlaceCreate(BaseModel):
    name: str
    lat: float
    lon: float
    radius_m: int = 150


def _run_commute_hook_batch_sync(points_sorted: List[Dict[str, Any]]) -> Dict[str, Any]:
    conn = get_db_connection()
    last_res: Dict[str, Any] = {}
    try:
        from app.routers.commute import process_location_point_for_commute
        for p in points_sorted:
            res = process_location_point_for_commute(
                conn,
                {
                    "tst": p["tst"],
                    "date": p["date"],
                    "time": p["time"],
                    "lat": p["lat"],
                    "lon": p["lon"],
                    "acc": p["acc"],
                    "vel": p["vel"],
                },
                now_vn=p["dt_vn"],
            )
            if isinstance(res, dict):
                if res.get("auto_completed"):
                    return res
                if res.get("suggest_alight") or not last_res.get("suggest_alight"):
                    last_res = res
        return last_res
    finally:
        conn.close()


def _parse_owntracks_location_item(item: Any, request: Request) -> Optional[Dict[str, Any]]:
    if not isinstance(item, dict) or item.get("_type") != "location":
        return None
    try:
        lat = float(item["lat"])
        lon = float(item["lon"])
        if not (math.isfinite(lat) and math.isfinite(lon) and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            return None
        if abs(lat) < 1e-6 and abs(lon) < 1e-6:
            return None
        raw_tst = item.get("tst")
        if raw_tst is not None:
            tst = int(float(raw_tst))
            if tst > 10_000_000_000:
                tst //= 1000
            if tst < 946684800 or tst > 4102444800:
                tst = int(datetime.datetime.now(datetime.timezone.utc).timestamp())
        else:
            tst = int(datetime.datetime.now(datetime.timezone.utc).timestamp())
    except Exception:
        return None

    dt_vn = datetime.datetime.fromtimestamp(tst, tz=datetime.timezone.utc).astimezone(VN_TZ)
    return {
        "tst": tst,
        "dt_vn": dt_vn,
        "date": dt_vn.strftime("%Y-%m-%d"),
        "time": dt_vn.strftime("%H:%M"),
        "lat": lat,
        "lon": lon,
        "acc": int(item.get("acc") or 0),
        "alt": int(item.get("alt") or 0),
        "vel": int(item.get("vel") or 0),
        "batt": int(item.get("batt") if item.get("batt") is not None else -1),
        "tid": str(item.get("tid") or "")[:16],
        "device": str(item.get("device") or request.headers.get("X-Limit-D") or "")[:64],
        "trigger": str(item.get("t") or "")[:16],
    }


@router.post("/api/webhook/location")
async def owntracks_webhook(request: Request):
    if not await asyncio.to_thread(_verify_owntracks_request, request):
        raise HTTPException(status_code=401, detail="Invalid OwnTracks secret")

    try:
        payload = await request.json()
    except Exception:
        return []

    raw_items = payload if isinstance(payload, list) else ([payload] if isinstance(payload, dict) else [])
    parsed_pts = [p for p in (_parse_owntracks_location_item(it, request) for it in raw_items) if p is not None]
    if not parsed_pts:
        return []

    def _persist_location_points() -> None:
        conn = get_db_connection()
        try:
            places = _ensure_default_places(conn)
            for p in parsed_pts:
                place_name = _match_saved_place(p["lat"], p["lon"], places)
                conn.execute(
                    """
                    INSERT OR IGNORE INTO location_points (
                        tst, date, time, lat, lon, acc, alt, vel, batt, tid, device, trigger, place_name
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        p["tst"], p["date"], p["time"], p["lat"], p["lon"],
                        p["acc"], p["alt"], p["vel"], p["batt"], p["tid"],
                        p["device"], p["trigger"], place_name,
                    ),
                )
            conn.commit()
        finally:
            conn.close()

    await asyncio.to_thread(_persist_location_points)

    sorted_pts = sorted(parsed_pts, key=lambda p: p["tst"])
    latest = sorted_pts[-1]
    date_iso = latest["date"]

    commute_res: Dict[str, Any] = {}
    try:
        commute_res = await asyncio.to_thread(_run_commute_hook_batch_sync, sorted_pts)
    except Exception as ce:
        logger.debug(f"[OwnTracks -> Commute] Hook error: {ce}")

    if isinstance(commute_res, dict) and commute_res.get("auto_completed") and commute_res.get("summary_text"):
        try:
            from app.ai.telegram_bot import _get_allowed_chat_ids, send_telegram_message
            for cid in _get_allowed_chat_ids():
                await send_telegram_message(cid, commute_res["summary_text"])
        except Exception as te:
            logger.debug(f"[OwnTracks -> Telegram Commute Summary] Error: {te}")
    elif isinstance(commute_res, dict) and commute_res.get("suggest_alight") and commute_res.get("suggest_text"):
        try:
            from app.ai.telegram_bot import _get_allowed_chat_ids, send_telegram_message
            kb = {
                "inline_keyboard": [
                    [{"text": "✅ Đã xuống xe", "callback_data": f"commute_alight:{commute_res['session_id']}"}]
                ]
            }
            for cid in _get_allowed_chat_ids():
                await send_telegram_message(cid, commute_res["suggest_text"], reply_markup=kb)
        except Exception as te:
            logger.debug(f"[OwnTracks -> Telegram Suggest Alight] Error: {te}")

    try:
        from app.main import sync_manager
        sync_manager.broadcast({
            "event": "data_changed",
            "tab": "routes",
            "date": date_iso,
            "timestamp": datetime.datetime.now(VN_TZ).isoformat(),
        })
    except Exception as _exc:
        logger.debug("Ignored error in app/routers/location.py: %s", _exc)

    return []


def _enrich_day_summary_outside_db(summary: Dict[str, Any], date_iso: str, snapped: bool) -> Dict[str, Any]:
    """Run external Nominatim & OSRM HTTP calls with no DB connection held open, then persist any new geocode cache entries."""
    new_cache_entries: List[Tuple[str, str, str]] = []
    stops = summary.get("stops") or []
    unnamed_stops = [s for s in stops if not s.get("is_named")]
    if unnamed_stops:
        db_cache: Dict[Tuple[str, str], str] = {}
        conn_r = get_db_connection()
        try:
            for s in unnamed_stops:
                key = (round(float(s["lat"]), 4), round(float(s["lon"]), 4))
                lat_k, lon_k = f"{key[0]:.4f}", f"{key[1]:.4f}"
                if _reverse_cache_get(key) is None:
                    try:
                        row = conn_r.execute(
                            "SELECT place_name FROM reverse_geocode_cache WHERE lat_key = ? AND lon_key = ?",
                            (lat_k, lon_k),
                        ).fetchone()
                        if row and row["place_name"]:
                            db_cache[(lat_k, lon_k)] = str(row["place_name"])
                            _reverse_cache_put(key, str(row["place_name"]))
                    except Exception:
                        pass
        finally:
            conn_r.close()

        budget = 5
        for s in unnamed_stops:
            lat_f, lon_f = float(s["lat"]), float(s["lon"])
            key = (round(lat_f, 4), round(lon_f, 4))
            lat_k, lon_k = f"{key[0]:.4f}", f"{key[1]:.4f}"
            resolved = _reverse_cache_get(key) or db_cache.get((lat_k, lon_k)) or ""
            if not resolved and budget > 0:
                budget -= 1
                try:
                    r = httpx.get(
                        "https://nominatim.openstreetmap.org/reverse",
                        params={"format": "json", "lat": lat_f, "lon": lon_f, "zoom": 17, "accept-language": "vi"},
                        headers={"User-Agent": "LifeHubOS/3.7 (personal route tracker)"},
                        timeout=2.5,
                    )
                    if r.status_code == 200:
                        clean = _extract_nominatim_label(r.json())
                        if clean:
                            resolved = clean
                            _reverse_cache_put(key, clean)
                            new_cache_entries.append((lat_k, lon_k, clean))
                except Exception:
                    pass
            if resolved and not resolved.startswith(f"{lat_f:.4f}"):
                s["place_name"] = f"Overnight • {resolved}" if s.get("is_overnight") else resolved

    if new_cache_entries:
        conn_w = get_db_connection()
        try:
            for lat_k, lon_k, clean in new_cache_entries:
                try:
                    conn_w.execute(
                        "INSERT OR REPLACE INTO reverse_geocode_cache (lat_key, lon_key, place_name, updated_at) VALUES (?, ?, ?, CURRENT_TIMESTAMP)",
                        (lat_k, lon_k, clean),
                    )
                except Exception:
                    pass
            conn_w.commit()
        finally:
            conn_w.close()

    if snapped and len(summary.get("points") or []) >= 2:
        summary["snapped_polyline"] = _fetch_osrm_snapped_polyline(date_iso, summary["points"])
    return summary


@router.get("/api/location/day")
def get_location_day(date: Optional[str] = Query(None), snapped: int = Query(0, ge=0, le=1)):
    date_iso = (date or "").strip()[:10] or _get_vn_today().isoformat()
    try:
        datetime.date.fromisoformat(date_iso)
    except Exception:
        raise HTTPException(status_code=400, detail="Valid date (YYYY-MM-DD) required")
    conn = get_db_connection()
    try:
        summary = compute_day_route_summary(conn, date_iso, snapped=False, resolve_geocodes=False)
    finally:
        conn.close()
    return _enrich_day_summary_outside_db(summary, date_iso, snapped=bool(snapped))


@router.get("/api/location/day/{date_str}")
def get_location_day_by_path(date_str: str, snapped: int = Query(0, ge=0, le=1)):
    date_iso = (date_str or "").strip()[:10]
    try:
        datetime.date.fromisoformat(date_iso)
    except Exception:
        raise HTTPException(status_code=400, detail="Valid date (YYYY-MM-DD) required")
    conn = get_db_connection()
    try:
        summary = compute_day_route_summary(conn, date_iso, snapped=False, resolve_geocodes=False)
    finally:
        conn.close()
    return _enrich_day_summary_outside_db(summary, date_iso, snapped=bool(snapped))


@router.get("/api/location/stats")
def get_location_stats(days: int = Query(14, ge=1, le=60)):
    today = _get_vn_today()
    start_iso = (today - datetime.timedelta(days=days - 1)).isoformat()
    month_prefix = today.strftime("%Y-%m")

    conn = get_db_connection()
    try:
        places = _ensure_default_places(conn)
        rows = conn.execute(
            "SELECT tst, date, time, lat, lon, acc, alt, vel, batt, tid, device, trigger, place_name "
            "FROM location_points WHERE date >= ? OR date LIKE ? ORDER BY date ASC, tst ASC, id ASC",
            (start_iso, f"{month_prefix}-%"),
        ).fetchall()
        grouped: Dict[str, List[Dict[str, Any]]] = {}
        for r in rows:
            d = str(r["date"])
            grouped.setdefault(d, []).append(dict(r))

        date_km: Dict[str, Dict[str, Any]] = {}
        for d, pts in grouped.items():
            s = _compute_day_from_points(conn, d, pts, places, include_overnight=False, resolve_geocodes=False)
            date_km[d] = {"km": s["total_km"], "points": s["point_count"], "stops": len(s["stops"])}

        daily_list = []
        for offset in range(days - 1, -1, -1):
            d_iso = (today - datetime.timedelta(days=offset)).isoformat()
            info = date_km.get(d_iso, {"km": 0.0, "points": 0, "stops": 0})
            daily_list.append({"date": d_iso, **info})

        month_km = round(sum(v["km"] for k, v in date_km.items() if k.startswith(month_prefix)), 2)
        today_km = date_km.get(today.isoformat(), {}).get("km", 0.0)
        return {
            "today": today.isoformat(),
            "today_km": today_km,
            "month": month_prefix,
            "month_km": month_km,
            "days": daily_list,
        }
    finally:
        conn.close()


@router.get("/api/location/setup")
def get_location_setup(include_secret: bool = Query(False)):
    base_url = os.environ.get("PUBLIC_BASE_URL", "https://surgust.io.vn").strip().rstrip("/")
    secret = get_or_create_owntracks_secret()
    conn = get_db_connection()
    try:
        places = _ensure_default_places(conn)
    finally:
        conn.close()
    return {
        "webhook_url": f"{base_url}/api/webhook/location",
        "auth_header": "X-OwnTracks-Secret",
        "secret": secret if include_secret else "<SET_X_OWNTRACKS_SECRET>",
        "secret_configured": bool(secret),
        "places": places,
    }


@router.get("/api/location/owntracks-config")
def get_owntracks_config_download(include_secret: bool = Query(False)):
    """Return downloadable .otrc OwnTracks JSON profile (secret omitted unless explicitly requested)."""
    base_url = os.environ.get("PUBLIC_BASE_URL", "https://surgust.io.vn").strip().rstrip("/")
    env_sec = os.environ.get("OWNTRACKS_SECRET", "").strip()
    secret_val = get_or_create_owntracks_secret() if include_secret else ("<SET_X_OWNTRACKS_SECRET>" if not env_sec else "<CONFIGURED_IN_ENV>")
    otrc_cfg = {
        "_type": "configuration",
        "mode": 3,
        "url": f"{base_url}/api/webhook/location",
        "username": "lifehub",
        "password": secret_val,
        "deviceId": "iphone",
        "tid": "LH",
        "locatorInterval": 60,
        "locatorDisplacement": 100,
        "monitoring": 1,
        "auth": True,
        "_note": "Set header X-OwnTracks-Secret or HTTP Basic password to your Life Hub OWNTRACKS_SECRET.",
    }
    return {
        "filename": "lifehub_owntracks.otrc",
        "config": otrc_cfg,
    }


@router.post("/api/location/places")
def create_saved_place(payload: SavedPlaceCreate):
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Place name is required")
    p_lat = float(payload.lat)
    p_lon = float(payload.lon)
    if not (math.isfinite(p_lat) and math.isfinite(p_lon) and -90.0 <= p_lat <= 90.0 and -180.0 <= p_lon <= 180.0):
        raise HTTPException(status_code=400, detail="Invalid latitude or longitude")
    rad = max(30, min(5000, int(payload.radius_m or 150)))
    conn = get_db_connection()
    try:
        conn.execute(
            """
            INSERT INTO saved_places (name, lat, lon, radius_m) VALUES (?, ?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET lat = excluded.lat, lon = excluded.lon, radius_m = excluded.radius_m
            """,
            (name, p_lat, p_lon, rad),
        )
        # Tag matching points via bounding box + batch update (eliminates N+1 queries)
        d_lat = (rad / 111000.0) * 1.25
        d_lon = d_lat / max(0.2, math.cos(math.radians(p_lat)))
        pts = conn.execute(
            "SELECT id, lat, lon FROM location_points WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?",
            (p_lat - d_lat, p_lat + d_lat, p_lon - d_lon, p_lon + d_lon),
        ).fetchall()
        batch_stmts = [
            ("UPDATE location_points SET place_name = ? WHERE id = ?", (name, pt["id"]))
            for pt in pts
            if _haversine_m(float(pt["lat"]), float(pt["lon"]), p_lat, p_lon) <= rad
        ]
        if batch_stmts:
            if hasattr(conn, "execute_batch"):
                conn.execute_batch(batch_stmts)
            else:
                cur = conn.cursor()
                for sql, params in batch_stmts:
                    cur.execute(sql, params)
                conn.commit()
        else:
            conn.commit()
        cache_invalidate("saved_places")
        places = _ensure_default_places(conn)
        return {"status": "success", "places": places, "tagged_points": len(batch_stmts)}
    finally:
        conn.close()


@router.delete("/api/location/places/{place_id}")
def delete_saved_place(place_id: int):
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT name FROM saved_places WHERE id = ?", (place_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Saved place not found")
        place_name = str(row["name"] or "").strip()
        conn.execute("DELETE FROM saved_places WHERE id = ?", (place_id,))
        if place_name:
            conn.execute("UPDATE location_points SET place_name = '' WHERE place_name = ?", (place_name,))
        conn.commit()
        cache_invalidate("saved_places")
        return {"status": "success"}
    finally:
        conn.close()


@router.get("/api/location/place-time")
def get_location_place_time(days: int = Query(7, ge=1, le=30)):
    today = _get_vn_today()
    start_iso = (today - datetime.timedelta(days=days - 1)).isoformat()
    conn = get_db_connection()
    try:
        places = _ensure_default_places(conn)
        rows = conn.execute(
            "SELECT tst, date, lat, lon, place_name FROM location_points WHERE date >= ? ORDER BY tst ASC, id ASC",
            (start_iso,),
        ).fetchall()
        totals_sec: Dict[str, int] = {}
        prev_r = None
        for r in rows:
            p_name = str(r["place_name"] or "").strip() or _match_saved_place(float(r["lat"]), float(r["lon"]), places)
            label = p_name or "Di chuyển / Nơi khác"
            if prev_r is not None:
                dt = max(0, int(r["tst"]) - int(prev_r["tst"]))
                prev_label = prev_r["_label"]
                max_gap = 1800 if prev_label == "Di chuyển / Nơi khác" else (12 * 3600)
                if dt <= max_gap:
                    totals_sec[prev_label] = totals_sec.get(prev_label, 0) + dt
            prev_r = {"tst": int(r["tst"]), "_label": label}

        breakdown = sorted(
            [{"place_name": k, "minutes": round(v / 60.0)} for k, v in totals_sec.items() if v >= 60],
            key=lambda x: x["minutes"],
            reverse=True,
        )
        return {"days": days, "start_date": start_iso, "breakdown": breakdown}
    finally:
        conn.close()


def _extract_nominatim_label(data: Dict[str, Any]) -> str:
    addr = (data or {}).get("address") or {}
    parts = [
        addr.get("house_number") or "",
        addr.get("road") or addr.get("neighbourhood") or addr.get("quarter") or addr.get("amenity") or "",
        addr.get("suburb") or addr.get("city_district") or addr.get("town") or addr.get("city") or "",
    ]
    return ", ".join(p.strip() for p in parts if p and str(p).strip())


def _resolve_stop_place_name(conn: Any, lat: float, lon: float, budget: List[int]) -> str:
    key = (round(lat, 4), round(lon, 4))
    cached_val = _reverse_cache_get(key)
    if cached_val and not cached_val.startswith(f"{lat:.4f}"):
        return cached_val

    lat_k, lon_k = f"{key[0]:.4f}", f"{key[1]:.4f}"
    try:
        row = conn.execute(
            "SELECT place_name FROM reverse_geocode_cache WHERE lat_key = ? AND lon_key = ?",
            (lat_k, lon_k),
        ).fetchone()
        if row and row["place_name"]:
            _reverse_cache_put(key, str(row["place_name"]))
            return str(row["place_name"])
    except Exception as _exc:
        logger.debug("Ignored error in app/routers/location.py: %s", _exc)

    if budget[0] <= 0:
        return ""
    budget[0] -= 1

    try:
        r = httpx.get(
            "https://nominatim.openstreetmap.org/reverse",
            params={"format": "json", "lat": lat, "lon": lon, "zoom": 17, "accept-language": "vi"},
            headers={"User-Agent": "LifeHubOS/2.81 (personal route tracker)"},
            timeout=2.5,
        )
        if r.status_code == 200:
            clean = _extract_nominatim_label(r.json())
            if clean:
                _reverse_cache_put(key, clean)
                try:
                    conn.execute(
                        "INSERT OR REPLACE INTO reverse_geocode_cache (lat_key, lon_key, place_name, updated_at) VALUES (?, ?, ?, CURRENT_TIMESTAMP)",
                        (lat_k, lon_k, clean),
                    )
                    conn.commit()
                except Exception as _exc:
                    logger.debug("Ignored error in app/routers/location.py: %s", _exc)
                return clean
    except Exception as _exc:
        logger.debug("Ignored error in app/routers/location.py: %s", _exc)
    return ""


@router.get("/api/location/reverse")
async def reverse_geocode_stop(lat: float = Query(..., ge=-90.0, le=90.0), lon: float = Query(..., ge=-180.0, le=180.0)):
    if not (math.isfinite(lat) and math.isfinite(lon)):
        raise HTTPException(status_code=400, detail="Invalid coordinates")
    key = (round(lat, 4), round(lon, 4))
    cached_addr = _reverse_cache_get(key)
    if cached_addr is not None:
        return {"address": cached_addr, "cached": True}

    lat_k, lon_k = f"{key[0]:.4f}", f"{key[1]:.4f}"

    def _read_db_cache() -> Optional[str]:
        conn = get_db_connection()
        try:
            row = conn.execute(
                "SELECT place_name FROM reverse_geocode_cache WHERE lat_key = ? AND lon_key = ?",
                (lat_k, lon_k),
            ).fetchone()
            if row and row["place_name"]:
                return str(row["place_name"])
            return None
        except Exception:
            return None
        finally:
            conn.close()

    db_cached = await asyncio.to_thread(_read_db_cache)
    if db_cached:
        _reverse_cache_put(key, db_cached)
        return {"address": db_cached, "cached": True}

    addr_label = f"{lat:.4f}, {lon:.4f}"
    resolved_clean = ""
    try:
        async with httpx.AsyncClient(
            timeout=8.0,
            headers={"User-Agent": "LifeHubOS/2.81 (personal route tracker)"},
        ) as client:
            r = await client.get(
                "https://nominatim.openstreetmap.org/reverse",
                params={"format": "json", "lat": lat, "lon": lon, "zoom": 17, "accept-language": "vi"},
            )
            if r.status_code == 200:
                clean = _extract_nominatim_label(r.json())
                if clean:
                    addr_label = clean
                    resolved_clean = clean
    except Exception as _exc:
        logger.debug("Ignored error in app/routers/location.py: %s", _exc)

    if resolved_clean:
        def _write_db_cache() -> None:
            conn = get_db_connection()
            try:
                conn.execute(
                    "INSERT OR REPLACE INTO reverse_geocode_cache (lat_key, lon_key, place_name, updated_at) VALUES (?, ?, ?, CURRENT_TIMESTAMP)",
                    (lat_k, lon_k, resolved_clean),
                )
                conn.commit()
            except Exception as _exc:
                logger.debug("Ignored error in app/routers/location.py: %s", _exc)
            finally:
                conn.close()

        await asyncio.to_thread(_write_db_cache)

    _reverse_cache_put(key, addr_label)
    return {"address": addr_label, "cached": False}


@router.delete("/api/location/day")
def delete_location_day(date: str = Query(...)):
    date_iso = (date or "").strip()[:10]
    try:
        datetime.date.fromisoformat(date_iso)
    except Exception:
        raise HTTPException(status_code=400, detail="Valid date (YYYY-MM-DD) required")
    conn = get_db_connection()
    try:
        conn.execute("DELETE FROM location_points WHERE date = ?", (date_iso,))
        conn.commit()
        return {"status": "success", "date": date_iso}
    finally:
        conn.close()


def compact_old_location_points(conn, retention_days: int = 30, min_dist_m: float = 20.0) -> Dict[str, Any]:
    """Compact stationary redundant GPS points older than retention_days while preserving trips and stop dwell durations."""
    cutoff_iso = (_get_vn_today() - datetime.timedelta(days=retention_days)).isoformat()
    all_rows = conn.execute(
        "SELECT id, date, tst, lat, lon, vel, place_name FROM location_points WHERE date < ? ORDER BY date ASC, tst ASC, id ASC",
        (cutoff_iso,),
    ).fetchall()
    pts_by_date: Dict[str, List[Dict[str, Any]]] = {}
    for r in all_rows:
        d = str(r["date"])
        pts_by_date.setdefault(d, []).append(dict(r))

    delete_ids: List[int] = []
    for d, pts in pts_by_date.items():
        if len(pts) <= 2:
            continue
        last_kept = pts[0]
        cluster_tail: Optional[Dict[str, Any]] = None
        for idx in range(1, len(pts) - 1):
            cur = pts[idx]
            dist = _haversine_m(float(last_kept["lat"]), float(last_kept["lon"]), float(cur["lat"]), float(cur["lon"]))
            place_changed = str(cur.get("place_name") or "") != str(last_kept.get("place_name") or "")
            if dist > min_dist_m or int(cur.get("vel") or 0) > 3 or place_changed:
                # Preserve the last point of a >=5 min stationary dwell cluster so stop duration is not collapsed
                if cluster_tail is not None:
                    dwell_sec = int(cluster_tail.get("tst") or 0) - int(last_kept.get("tst") or 0)
                    if dwell_sec >= 300 and delete_ids and delete_ids[-1] == int(cluster_tail["id"]):
                        delete_ids.pop()
                last_kept = cur
                cluster_tail = None
            else:
                delete_ids.append(int(cur["id"]))
                cluster_tail = cur

    if delete_ids:
        chunk_stmts = []
        for i in range(0, len(delete_ids), 200):
            chunk = delete_ids[i : i + 200]
            placeholders = ",".join("?" for _ in chunk)
            chunk_stmts.append((f"DELETE FROM location_points WHERE id IN ({placeholders})", tuple(chunk)))
        if hasattr(conn, "execute_batch"):
            conn.execute_batch(chunk_stmts)
        else:
            for sql, params in chunk_stmts:
                conn.execute(sql, params)
            conn.commit()
    return {"cutoff_date": cutoff_iso, "compacted_dates": len(pts_by_date), "deleted_points": len(delete_ids)}


@router.post("/api/location/compact")
def compact_location_points_endpoint(retention_days: int = Query(30, ge=7, le=365)):
    conn = get_db_connection()
    try:
        return {"status": "success", **compact_old_location_points(conn, retention_days=retention_days)}
    finally:
        conn.close()


def compute_live_eta_to_places(conn, now_vn: Optional[datetime.datetime] = None) -> Dict[str, Any]:
    """Compute live straight/road distance & ETA from the latest GPS point (and typical inter-place travel) to saved places."""
    if now_vn is None:
        now_vn = datetime.datetime.now(VN_TZ)
    today_iso = now_vn.date().isoformat()
    places = _ensure_default_places(conn)

    latest = conn.execute(
        "SELECT date, time, tst, lat, lon, vel, place_name FROM location_points WHERE date = ? ORDER BY tst DESC LIMIT 1",
        (today_iso,),
    ).fetchone()
    if not latest:
        latest = conn.execute(
            "SELECT date, time, tst, lat, lon, vel, place_name FROM location_points ORDER BY tst DESC LIMIT 1"
        ).fetchone()

    eta_list: List[Dict[str, Any]] = []
    last_gps_time = ""
    last_gps_date = ""
    last_gps_age_min: Optional[int] = None
    last_gps_place = ""

    if latest:
        lt = dict(latest)
        lat_cur = float(lt["lat"])
        lon_cur = float(lt["lon"])
        last_gps_time = str(lt.get("time") or "")
        last_gps_date = str(lt.get("date") or "")
        last_gps_place = str(lt.get("place_name") or _match_saved_place(lat_cur, lon_cur, places) or "")
        try:
            tst_val = int(lt.get("tst") or 0)
            if tst_val > 0:
                last_gps_age_min = max(0, int(round((now_vn.timestamp() - tst_val) / 60.0)))
        except Exception:
            last_gps_age_min = None

        for p in places:
            try:
                p_lat = float(p["lat"])
                p_lon = float(p["lon"])
                rad = float(p.get("radius_m") or 150)
                dist_m = _haversine_m(lat_cur, lon_cur, p_lat, p_lon)
                straight_km = round(dist_m / 1000.0, 2)
                road_km = round(straight_km * 1.3, 2)
                if dist_m <= rad:
                    eta_min = 0
                else:
                    # Urban Hanoi motorbike speed ~22 km/h
                    eta_min = max(2, int(round((road_km / 22.0) * 60.0)))
                eta_dt = now_vn + datetime.timedelta(minutes=eta_min)
                eta_list.append({
                    "place": str(p.get("name") or ""),
                    "already_there": dist_m <= rad,
                    "straight_km": straight_km,
                    "road_km_est": road_km,
                    "eta_minutes": eta_min,
                    "eta_time": eta_dt.strftime("%H:%M"),
                })
            except Exception:
                continue

    return {
        "now_time": now_vn.strftime("%H:%M"),
        "now_date": today_iso,
        "last_gps_date": last_gps_date,
        "last_gps_time": last_gps_time,
        "last_gps_age_min": last_gps_age_min,
        "last_gps_place": last_gps_place,
        "eta_to_places": eta_list,
    }
