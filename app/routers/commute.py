from collections import OrderedDict
import datetime
import logging
import os
import re
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Query
import httpx

from app.database import cache_get, cache_set, get_db_connection, is_turso_enabled
from app.routers.location import (
    VN_TZ,
    _ensure_default_places,
    _haversine_m,
    _match_saved_place,
)

logger = logging.getLogger("life_hub.commute")
router = APIRouter()

_MAX_CACHE_ENTRIES = 1000
_TRAFFIC_THROTTLE_CACHE: OrderedDict = OrderedDict()
_ROAD_NAME_CACHE: OrderedDict = OrderedDict()
_ROUTE_TRAFFIC_CACHE: OrderedDict = OrderedDict()
_CACHE_LOCK = threading.Lock()
ROUTE_CACHE_TTL_SEC = 240.0


def _cache_get(cache: OrderedDict, key: Any, default: Any = None) -> Any:
    with _CACHE_LOCK:
        if key not in cache:
            return default
        cache.move_to_end(key)
        return cache[key]


def _cache_put(cache: OrderedDict, key: Any, val: Any, maxsize: int = _MAX_CACHE_ENTRIES) -> None:
    with _CACHE_LOCK:
        cache[key] = val
        cache.move_to_end(key)
        while len(cache) > maxsize:
            cache.popitem(last=False)

DIRECTION_LABELS: Dict[str, str] = {
    "home_to_hust": "Home -> HUST",
    "hust_to_home": "HUST -> Home",
}


def _now_vn(now_vn: Optional[datetime.datetime] = None) -> datetime.datetime:
    if now_vn is not None:
        return now_vn
    return datetime.datetime.now(VN_TZ)


def _direction_label(direction: str) -> str:
    return DIRECTION_LABELS.get(direction, direction or "Unknown")


def _get_place_by_role(places: List[Dict[str, Any]], role: str) -> Optional[Dict[str, Any]]:
    for p in places:
        name = str(p.get("name") or "").lower()
        if role == "home" and ("home" in name or "nhà" in name):
            return p
        if role == "hust" and ("hust" in name or "bách khoa" in name):
            return p
    return None


def _get_destination_place(places: List[Dict[str, Any]], direction: str) -> Optional[Dict[str, Any]]:
    if direction == "home_to_hust":
        return _get_place_by_role(places, "hust")
    return _get_place_by_role(places, "home")


def _detect_direction(
    lat: float,
    lon: float,
    places: List[Dict[str, Any]],
    now_vn: datetime.datetime,
) -> str:
    home = _get_place_by_role(places, "home")
    hust = _get_place_by_role(places, "hust")
    if home and hust and (lat != 0.0 or lon != 0.0):
        d_home = _haversine_m(lat, lon, float(home["lat"]), float(home["lon"]))
        d_hust = _haversine_m(lat, lon, float(hust["lat"]), float(hust["lon"]))
        if abs(d_home - d_hust) >= 800.0:
            return "home_to_hust" if d_home < d_hust else "hust_to_home"
    return "home_to_hust" if now_vn.hour < 13 else "hust_to_home"


def _get_tomtom_api_key(conn) -> str:
    env_key = os.environ.get("TOMTOM_API_KEY", "").strip()
    if env_key:
        return env_key
    use_cache = is_turso_enabled() and not isinstance(conn, sqlite3.Connection)
    if use_cache:
        cached = cache_get("tomtom_api_key")
        if cached is not None:
            return str(cached)
    val = ""
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = 'tomtom_api_key'").fetchone()
        if row and str(row["value"] or "").strip():
            val = str(row["value"]).strip()
    except Exception:
        pass
    if use_cache:
        cache_set("tomtom_api_key", val, ttl_sec=60.0)
    return val


def _classify_traffic_from_ratio(delay_min: float, no_traffic_min: float, gps_vel_kmh: Optional[float] = None) -> str:
    if gps_vel_kmh is not None and gps_vel_kmh >= 0:
        if gps_vel_kmh < 5.0:
            return "jam"
        if gps_vel_kmh < 10.0:
            return "heavy"
    ratio = (delay_min / max(1.0, no_traffic_min)) if no_traffic_min > 0 else 0.0
    if delay_min >= 8.0 or ratio >= 0.45:
        return "jam"
    if delay_min >= 4.0 or ratio >= 0.25:
        return "heavy"
    if delay_min >= 1.5 or ratio >= 0.12:
        return "moderate"
    return "clear"


def query_route_traffic(
    lat1: float,
    lon1: float,
    lat2: float,
    lon2: float,
    mode: str = "bus",
    tomtom_key: str = "",
) -> Dict[str, Any]:
    """Query TomTom live traffic (if key configured) -> OSRM routing fallback -> Haversine estimate."""
    cache_key = (
        round(lat1, 3),
        round(lon1, 3),
        round(lat2, 3),
        round(lon2, 3),
        mode,
        bool(tomtom_key),
    )
    now_mono = time.monotonic()
    cached = _cache_get(_ROUTE_TRAFFIC_CACHE, cache_key)
    if cached and (now_mono - cached[0]) <= ROUTE_CACHE_TTL_SEC:
        return dict(cached[1])

    result: Optional[Dict[str, Any]] = None
    if tomtom_key and mode == "bus":
        try:
            url = f"https://api.tomtom.com/routing/1/calculateRoute/{lat1},{lon1}:{lat2},{lon2}/json"
            with httpx.Client(timeout=5.0) as client:
                r = client.get(
                    url,
                    params={
                        "traffic": "true",
                        "travelMode": "bus",
                        "routeType": "fastest",
                        "key": tomtom_key,
                    },
                )
            if r.status_code == 200:
                routes = r.json().get("routes") or []
                if routes:
                    summary = routes[0].get("summary") or {}
                    dist_m = float(summary.get("lengthInMeters") or 0)
                    dur_min = round(float(summary.get("travelTimeInSeconds") or 0) / 60.0, 1)
                    no_traf_min = round(float(summary.get("noTrafficTravelTimeInSeconds") or dur_min * 60.0) / 60.0, 1)
                    delay_min = round(float(summary.get("trafficDelayInSeconds") or 0) / 60.0, 1)
                    level = _classify_traffic_from_ratio(delay_min, no_traf_min)
                    result = {
                        "distance_m": round(dist_m, 1),
                        "duration_min": dur_min,
                        "no_traffic_min": no_traf_min,
                        "traffic_delay_min": delay_min,
                        "traffic_level": level,
                        "provider": "tomtom",
                    }
        except Exception as e:
            logger.debug(f"[Commute] TomTom fallback triggered: {e}")

    if result is None:
        osrm_profile = "foot" if mode == "walk" else "driving"
        try:
            url = f"https://router.project-osrm.org/route/v1/{osrm_profile}/{lon1},{lat1};{lon2},{lat2}"
            with httpx.Client(timeout=5.0) as client:
                r = client.get(url, params={"overview": "false"})
            if r.status_code == 200:
                routes = r.json().get("routes") or []
                if routes:
                    dist_m = float(routes[0].get("distance") or 0)
                    dur_min = round(float(routes[0].get("duration") or 0) / 60.0, 1)
                    if mode == "walk":
                        dur_min = round((dist_m / 1000.0) / 4.8 * 60.0, 1)
                    result = {
                        "distance_m": round(dist_m, 1),
                        "duration_min": max(1.0, dur_min),
                        "no_traffic_min": max(1.0, dur_min),
                        "traffic_delay_min": 0.0,
                        "traffic_level": "clear",
                        "provider": "osrm",
                    }
        except Exception as e:
            logger.debug(f"[Commute] OSRM fallback triggered: {e}")

    if result is None:
        straight_m = _haversine_m(lat1, lon1, lat2, lon2)
        road_m = round(straight_m * 1.3, 1)
        speed_kmh = 4.8 if mode == "walk" else 20.0
        dur_min = round(max(1.0, (road_m / 1000.0) / speed_kmh * 60.0), 1)
        result = {
            "distance_m": road_m,
            "duration_min": dur_min,
            "no_traffic_min": dur_min,
            "traffic_delay_min": 0.0,
            "traffic_level": "clear",
            "provider": "haversine",
        }

    _cache_put(_ROUTE_TRAFFIC_CACHE, cache_key, (now_mono, dict(result)))
    return result


def _reverse_road_name(lat: float, lon: float, conn: Any = None) -> str:
    key = (round(lat, 4), round(lon, 4))
    cached_road = _cache_get(_ROAD_NAME_CACHE, key)
    if cached_road is not None:
        return str(cached_road)

    lat_k, lon_k = f"{key[0]:.4f}", f"{key[1]:.4f}"
    if conn is not None:
        try:
            row = conn.execute(
                "SELECT place_name FROM reverse_geocode_cache WHERE lat_key = ? AND lon_key = ?",
                (lat_k, lon_k),
            ).fetchone()
            if row and row["place_name"]:
                cached_label = str(row["place_name"])
                _cache_put(_ROAD_NAME_CACHE, key, cached_label)
                return cached_label
        except Exception:
            pass

    label = ""
    try:
        with httpx.Client(
            timeout=4.0,
            headers={"User-Agent": "LifeHubOS/2.68 (commute tracker)"},
        ) as client:
            r = client.get(
                "https://nominatim.openstreetmap.org/reverse",
                params={"format": "json", "lat": lat, "lon": lon, "zoom": 17, "accept-language": "vi"},
            )
            if r.status_code == 200:
                addr = r.json().get("address") or {}
                road = addr.get("road") or addr.get("neighbourhood") or addr.get("quarter") or ""
                suburb = addr.get("suburb") or addr.get("city_district") or ""
                label = ", ".join(p.strip() for p in (road, suburb) if p and str(p).strip())
                if label and conn is not None:
                    try:
                        conn.execute(
                            "INSERT OR REPLACE INTO reverse_geocode_cache (lat_key, lon_key, place_name, updated_at) VALUES (?, ?, ?, CURRENT_TIMESTAMP)",
                            (lat_k, lon_k, label),
                        )
                        conn.commit()
                    except Exception:
                        pass
    except Exception:
        pass
    _cache_put(_ROAD_NAME_CACHE, key, label)
    return label


def _update_learned_stop(
    conn,
    direction: str,
    stop_type: str,
    lat: float,
    lon: float,
    name: str = "",
    walk_m: Optional[float] = None,
    walk_min: Optional[float] = None,
) -> None:
    if lat == 0.0 and lon == 0.0:
        return
    row = conn.execute(
        "SELECT id, lat, lon, sample_count, avg_walk_m, avg_walk_min, name FROM commute_stops WHERE direction = ? AND stop_type = ?",
        (direction, stop_type),
    ).fetchone()
    if not row:
        conn.execute(
            """
            INSERT INTO commute_stops (direction, stop_type, name, lat, lon, sample_count, avg_walk_m, avg_walk_min, updated_at)
            VALUES (?, ?, ?, ?, ?, 1, ?, ?, CURRENT_TIMESTAMP)
            """,
            (direction, stop_type, name, lat, lon, float(walk_m or 0.0), float(walk_min or 0.0)),
        )
    else:
        cnt = int(row["sample_count"] or 1)
        new_cnt = cnt + 1
        new_lat = (float(row["lat"]) * cnt + lat) / new_cnt
        new_lon = (float(row["lon"]) * cnt + lon) / new_cnt
        new_walk_m = float(row["avg_walk_m"] or 0.0)
        new_walk_min = float(row["avg_walk_min"] or 0.0)
        if walk_m is not None and walk_m > 0:
            new_walk_m = walk_m if new_walk_m <= 0 else (new_walk_m * cnt + walk_m) / new_cnt
        if walk_min is not None and walk_min > 0:
            new_walk_min = walk_min if new_walk_min <= 0 else (new_walk_min * cnt + walk_min) / new_cnt
        final_name = name or str(row["name"] or "")
        conn.execute(
            """
            UPDATE commute_stops
            SET lat = ?, lon = ?, name = ?, sample_count = ?, avg_walk_m = ?, avg_walk_min = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (round(new_lat, 6), round(new_lon, 6), final_name, new_cnt, round(new_walk_m, 1), round(new_walk_min, 1), row["id"]),
        )


def _sum_path_distance_m(points: List[Dict[str, Any]]) -> float:
    total = 0.0
    for i in range(1, len(points)):
        p1, p2 = points[i - 1], points[i]
        d = _haversine_m(float(p1["lat"]), float(p1["lon"]), float(p2["lat"]), float(p2["lon"]))
        if d <= 5000.0:
            total += d
    return total


def auto_close_stale_trips(conn, now_vn: Optional[datetime.datetime] = None) -> int:
    now = _now_vn(now_vn)
    now_tst = int(now.timestamp())
    rows = conn.execute(
        "SELECT id, status, board_tst, alight_tst FROM commute_sessions WHERE status IN ('on_bus', 'walking')"
    ).fetchall()
    closed = 0
    for r in rows:
        st = str(r["status"])
        a_tst = int(r["alight_tst"] or 0)
        b_tst = int(r["board_tst"] or 0)
        if st == "walking":
            ref_tst = a_tst if a_tst > 0 else b_tst
            timeout_sec = 45 * 60 if a_tst > 0 else 180 * 60
            if ref_tst <= 0 or (now_tst - ref_tst) > timeout_sec:
                conn.execute(
                    "UPDATE commute_sessions SET status = 'abandoned', notes = 'auto_closed_walk_timeout', updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (r["id"],),
                )
                closed += 1
        elif st == "on_bus":
            if b_tst <= 0 or (now_tst - b_tst) > 180 * 60:
                conn.execute(
                    "UPDATE commute_sessions SET status = 'cancelled', notes = 'auto_closed_bus_timeout', updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (r["id"],),
                )
                closed += 1
    if closed:
        conn.commit()
    return closed


def start_bus_trip(
    conn,
    now_vn: Optional[datetime.datetime] = None,
    direction_override: Optional[str] = None,
    bus_line: str = "",
) -> Dict[str, Any]:
    now = _now_vn(now_vn)
    auto_close_stale_trips(conn, now)

    bus_line_clean = (bus_line or "").strip().upper()
    existing = conn.execute(
        "SELECT id, direction, status, board_time, board_tst, notes FROM commute_sessions WHERE status IN ('on_bus', 'walking') ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if existing:
        ex = dict(existing)
        lbl = _direction_label(str(ex["direction"]))
        if str(ex["status"]) == "walking":
            # Multi-leg bus transfer: resume the same session back to on_bus
            session_id = int(ex["id"])
            direction = str(ex["direction"])
            places = _ensure_default_places(conn)
            dest = _get_destination_place(places, direction)
            latest_pt = conn.execute(
                "SELECT tst, lat, lon, vel, acc FROM location_points ORDER BY tst DESC LIMIT 1"
            ).fetchone()
            lat = float(latest_pt["lat"]) if latest_pt else 0.0
            lon = float(latest_pt["lon"]) if latest_pt else 0.0
            vel = float(latest_pt["vel"] or 0) if latest_pt else 0.0
            acc = int(latest_pt["acc"] or 0) if latest_pt else 0
            leg_tst = int(now.timestamp())
            leg_time = now.strftime("%H:%M")
            tomtom_key = _get_tomtom_api_key(conn)
            init_traffic = {"traffic_level": "unknown", "traffic_delay_min": 0.0, "duration_min": 0.0}
            if dest and (lat != 0.0 or lon != 0.0):
                init_traffic = query_route_traffic(lat, lon, float(dest["lat"]), float(dest["lon"]), mode="bus", tomtom_key=tomtom_key)
            prev_notes = str(ex.get("notes") or "").strip()
            leg_tag = f"leg_board:{bus_line_clean or 'bus'}:{leg_tst}"
            new_notes = f"{prev_notes};{leg_tag}".strip(";")
            conn.execute(
                "UPDATE commute_sessions SET status = 'on_bus', notes = ?, traffic_level = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (new_notes, init_traffic.get("traffic_level", "unknown"), session_id),
            )
            if lat != 0.0 or lon != 0.0:
                dist_dest = _haversine_m(lat, lon, float(dest["lat"]), float(dest["lon"])) if dest else 0.0
                conn.execute(
                    """
                    INSERT INTO commute_samples (
                        session_id, phase, tst, time, lat, lon, vel_kmh, acc, dist_to_dest_m, traffic_level, traffic_delay_min, map_eta_min
                    ) VALUES (?, 'on_bus', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_id, leg_tst, leg_time, lat, lon, vel, acc,
                        round(dist_dest, 1),
                        init_traffic.get("traffic_level", "clear"),
                        float(init_traffic.get("traffic_delay_min") or 0.0),
                        float(init_traffic.get("duration_min") or 0.0),
                    ),
                )
            conn.commit()
            eta_info = compute_commute_eta(conn, target_direction=direction, now_vn=now)
            traffic_vi = {
                "clear": "Thông thoáng",
                "moderate": "Hơi đông",
                "heavy": "Đông / chậm",
                "jam": "Đang tắc đường",
            }.get(str(init_traffic.get("traffic_level")), "Đang theo dõi qua GPS")
            line_disp = f" ({bus_line_clean})" if bus_line_clean else ""
            bus_info_block = ""
            if bus_line_clean:
                try:
                    from app.ai.hanoi_bus_data import format_bus_line_summary
                    bus_info_block = "\n" + format_bus_line_summary(bus_line_clean, compact=True)
                except Exception:
                    bus_info_block = ""
            reply = (
                f"Đã ghi nhận lên chặng xe buýt tiếp theo{line_disp} ({lbl}) lúc {leg_time}.\n"
                f"• Giao thông hiện tại: {traffic_vi}\n"
                f"• Ước tính tổng thời gian còn lại: ~{eta_info['total_eta_min']} phút (dự kiến tới nơi {eta_info['eta_clock']})"
                f"{bus_info_block}\n"
                f"Khi xuống trạm cuối nhắn 'xuống xe' hoặc bấm nút bên dưới."
            )
            kb_bus = {
                "inline_keyboard": [[
                    {"text": "🚏 Đã xuống xe", "callback_data": f"commute_alight:{session_id}"},
                    {"text": "⏱️ Xem ETA", "callback_data": f"commute_eta:{session_id}"},
                ]]
            }
            return {
                "ok": True,
                "resumed_leg": True,
                "session_id": session_id,
                "direction": direction,
                "direction_label": lbl,
                "board_time": leg_time,
                "eta": eta_info,
                "reply_text": reply,
                "reply_markup": kb_bus,
            }

        return {
            "ok": False,
            "already_active": True,
            "session_id": ex["id"],
            "reply_text": (
                f"Bạn đang có chuyến {lbl} ở trạng thái {ex['status']} (từ {ex['board_time']}).\n"
                f"Nếu muốn hủy chuyến cũ để bắt đầu lại, nhắn: hủy bus"
            ),
        }

    places = _ensure_default_places(conn)
    latest_pt = conn.execute(
        "SELECT tst, lat, lon, vel, acc, place_name FROM location_points ORDER BY tst DESC LIMIT 1"
    ).fetchone()
    lat = float(latest_pt["lat"]) if latest_pt else 0.0
    lon = float(latest_pt["lon"]) if latest_pt else 0.0
    vel = float(latest_pt["vel"] or 0) if latest_pt else 0.0
    acc = int(latest_pt["acc"] or 0) if latest_pt else 0
    board_place = str(latest_pt["place_name"] or "") if latest_pt else ""
    if not board_place and (lat != 0.0 or lon != 0.0):
        board_place = _match_saved_place(lat, lon, places)
    if not board_place and (lat != 0.0 or lon != 0.0):
        try:
            from app.routers.location import _resolve_stop_place_name
            board_place = _resolve_stop_place_name(conn, lat, lon, [1])
        except Exception:
            pass

    direction = direction_override or _detect_direction(lat, lon, places, now)
    dest = _get_destination_place(places, direction)

    tomtom_key = _get_tomtom_api_key(conn)
    init_traffic = {
        "distance_m": 0.0,
        "duration_min": 0.0,
        "traffic_delay_min": 0.0,
        "traffic_level": "unknown",
        "provider": "none",
    }
    if dest and (lat != 0.0 or lon != 0.0):
        init_traffic = query_route_traffic(lat, lon, float(dest["lat"]), float(dest["lon"]), mode="bus", tomtom_key=tomtom_key)

    board_tst = int(now.timestamp())
    board_time = now.strftime("%H:%M")
    date_iso = now.date().isoformat()
    hour_slot = f"{now.hour:02d}:00"
    dow = now.weekday()
    notes_val = f"bus_line:{bus_line_clean}" if bus_line_clean else ""

    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO commute_sessions (
            date, direction, status, board_time, board_tst, board_lat, board_lon, board_place,
            traffic_level, traffic_delay_min, day_of_week, hour_slot, sample_count, notes
        ) VALUES (?, ?, 'on_bus', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            date_iso,
            direction,
            board_time,
            board_tst,
            lat,
            lon,
            board_place,
            init_traffic.get("traffic_level", "unknown"),
            float(init_traffic.get("traffic_delay_min") or 0.0),
            dow,
            hour_slot,
            1 if (lat != 0.0 or lon != 0.0) else 0,
            notes_val,
        ),
    )
    session_id = int(cur.lastrowid)

    if lat != 0.0 or lon != 0.0:
        dist_dest = _haversine_m(lat, lon, float(dest["lat"]), float(dest["lon"])) if dest else 0.0
        cur.execute(
            """
            INSERT INTO commute_samples (
                session_id, phase, tst, time, lat, lon, vel_kmh, acc, dist_to_dest_m, traffic_level, traffic_delay_min, map_eta_min
            ) VALUES (?, 'on_bus', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                board_tst,
                board_time,
                lat,
                lon,
                vel,
                acc,
                round(dist_dest, 1),
                init_traffic.get("traffic_level", "clear"),
                float(init_traffic.get("traffic_delay_min") or 0.0),
                float(init_traffic.get("duration_min") or 0.0),
            ),
        )
        _update_learned_stop(conn, direction, "board", lat, lon, name=board_place)
    conn.commit()

    eta_info = compute_commute_eta(conn, target_direction=direction, now_vn=now)
    lbl = _direction_label(direction)
    line_txt = f" tuyến {bus_line_clean}" if bus_line_clean else ""
    place_txt = f" tại {board_place}" if board_place else ""
    reply = f"🚌 Đã ghi nhận lên xe buýt{line_txt}{place_txt} lúc {board_time}."
    kb_bus = {
        "inline_keyboard": [[
            {"text": "✅ Đã xuống xe", "callback_data": f"commute_alight:{session_id}"},
        ]]
    }
    return {
        "ok": True,
        "session_id": session_id,
        "direction": direction,
        "direction_label": lbl,
        "board_time": board_time,
        "eta": eta_info,
        "reply_text": reply,
        "reply_markup": kb_bus,
    }


def alight_bus_trip(conn, now_vn: Optional[datetime.datetime] = None) -> Dict[str, Any]:
    now = _now_vn(now_vn)
    auto_close_stale_trips(conn, now)

    row = conn.execute(
        "SELECT * FROM commute_sessions WHERE status = 'on_bus' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if not row:
        return {
            "ok": False,
            "reply_text": "Hiện chưa có chuyến xe buýt nào đang mở. Khi lên xe bạn hãy nhắn 'lên bus' trước nhé.",
        }

    sess = dict(row)
    session_id = int(sess["id"])
    direction = str(sess["direction"])
    places = _ensure_default_places(conn)
    dest = _get_destination_place(places, direction)

    latest_pt = conn.execute(
        "SELECT tst, lat, lon, vel, acc, place_name FROM location_points ORDER BY tst DESC LIMIT 1"
    ).fetchone()
    lat = float(latest_pt["lat"]) if latest_pt else float(sess.get("board_lat") or 0.0)
    lon = float(latest_pt["lon"]) if latest_pt else float(sess.get("board_lon") or 0.0)
    alight_tst = int(now.timestamp())
    alight_time = now.strftime("%H:%M")
    alight_place = _match_saved_place(lat, lon, places) if (lat != 0.0 or lon != 0.0) else ""
    if not alight_place and (lat != 0.0 or lon != 0.0):
        try:
            from app.routers.location import _resolve_stop_place_name
            alight_place = _resolve_stop_place_name(conn, lat, lon, [1])
        except Exception:
            pass

    leg_matches = re.findall(r"leg_board:[^:;]+:(\d+)", str(sess.get("notes") or ""))
    leg_start_tst = int(leg_matches[-1]) if leg_matches else int(sess["board_tst"] or alight_tst)
    is_resumed_leg = bool(leg_matches)

    samples = [
        dict(r)
        for r in conn.execute(
            "SELECT tst, lat, lon, vel_kmh, traffic_level, traffic_delay_min, road_name "
            "FROM commute_samples WHERE session_id = ? AND phase = 'on_bus' AND tst >= ? ORDER BY tst ASC, id ASC",
            (session_id, leg_start_tst),
        ).fetchall()
    ]
    if lat != 0.0 or lon != 0.0:
        samples.append({"tst": alight_tst, "lat": lat, "lon": lon, "vel_kmh": 0.0, "traffic_level": "clear", "road_name": ""})

    leg_dur_min = round(max(1.0, (alight_tst - leg_start_tst) / 60.0), 1)
    leg_dist_km = round(_sum_path_distance_m(samples) / 1000.0, 2)
    prev_bus_dur = float(sess.get("bus_duration_min") or 0.0) if is_resumed_leg else 0.0
    prev_bus_dist = float(sess.get("bus_distance_km") or 0.0) if is_resumed_leg else 0.0
    bus_dur_min = round(prev_bus_dur + leg_dur_min, 1)
    bus_dist_km = round(prev_bus_dist + leg_dist_km, 2)
    bus_avg_speed = round(bus_dist_km / max(bus_dur_min / 60.0, 0.05), 1) if bus_dist_km > 0 else 0.0

    jam_min = 0.0
    jam_roads: List[str] = []
    for i, s in enumerate(samples):
        if str(s.get("traffic_level")) in ("jam", "heavy"):
            if i > 0:
                dt_min = max(0.5, min(5.0, (int(s["tst"]) - int(samples[i - 1]["tst"])) / 60.0))
            else:
                dt_min = 1.0
            jam_min += dt_min
            rn_raw = str(s.get("road_name") or "").strip()
            rn = rn_raw.split(",")[0].strip() if "," in rn_raw else rn_raw
            if rn and rn not in jam_roads:
                jam_roads.append(rn)
    jam_min = round(jam_min, 1)

    if jam_min >= 5.0:
        t_level = "jam"
        t_summary = f"Tắc/chậm {jam_min:.0f} phút" + (f" ({' • '.join(jam_roads[:3])})" if jam_roads else "")
    elif jam_min >= 1.5:
        t_level = "moderate"
        t_summary = f"Hơi chậm {jam_min:.0f} phút" + (f" ({' • '.join(jam_roads[:3])})" if jam_roads else "")
    else:
        t_level = "clear"
        t_summary = "Đường khá thông thoáng"

    conn.execute(
        """
        UPDATE commute_sessions
        SET status = 'walking',
            alight_time = ?,
            alight_tst = ?,
            alight_lat = ?,
            alight_lon = ?,
            alight_place = ?,
            bus_duration_min = ?,
            bus_distance_km = ?,
            bus_avg_speed_kmh = ?,
            jam_minutes = ?,
            traffic_level = ?,
            traffic_summary = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (
            alight_time,
            alight_tst,
            lat,
            lon,
            alight_place,
            bus_dur_min,
            bus_dist_km,
            bus_avg_speed,
            jam_min,
            t_level,
            t_summary,
            session_id,
        ),
    )

    dist_to_dest = 0.0
    if lat != 0.0 or lon != 0.0:
        dist_to_dest = _haversine_m(lat, lon, float(dest["lat"]), float(dest["lon"])) if dest else 0.0
        conn.execute(
            """
            INSERT INTO commute_samples (
                session_id, phase, tst, time, lat, lon, vel_kmh, acc, dist_to_dest_m, traffic_level
            ) VALUES (?, 'walking', ?, ?, ?, ?, 4.8, 0, ?, 'clear')
            """,
            (session_id, alight_tst, alight_time, lat, lon, round(dist_to_dest, 1)),
        )
        if dist_to_dest <= 2000.0:
            _update_learned_stop(conn, direction, "alight", lat, lon, name=alight_place)
    conn.commit()

    eta_info = compute_commute_eta(conn, target_direction=direction, now_vn=now)
    lbl = _direction_label(direction)
    dest_name = "HUST" if direction == "home_to_hust" else "nhà"
    if dist_to_dest > 2000.0:
        prev_notes = str(sess.get("notes") or "").strip()
        transfer_tag = f"transfer:{alight_place}" if alight_place else "transfer"
        new_notes = f"{prev_notes};{transfer_tag}".strip(";")
        conn.execute(
            """
            UPDATE commute_sessions
            SET notes = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (new_notes, session_id),
        )
        conn.commit()
        bp_txt = str(sess.get("board_place") or "Điểm A")
        ap_txt = alight_place or "Điểm B"
        reply = (
            f"✅ Đã ghi nhận xuống xe lúc {alight_time} (điểm chuyển tuyến).\n"
            f"• Lộ trình: {bp_txt} → {ap_txt}\n"
            f"• Chặng xe buýt: {bus_dur_min:.0f} phút ({bus_dist_km} km, TB {bus_avg_speed} km/h)\n"
            f"• Tình trạng đường: {t_summary}\n"
            f"• Bạn còn cách {dest_name} ~{dist_to_dest / 1000.0:.1f} km — khi lên tuyến tiếp theo (vd: 54/E01) hãy nhắn 'bus 54' hoặc 'lên e01' nhé."
        )
    else:
        reply = (
            f"Đã ghi nhận xuống xe ({lbl}) lúc {alight_time}.\n"
            f"• Chặng xe buýt: {bus_dur_min:.0f} phút ({bus_dist_km} km, TB {bus_avg_speed} km/h)\n"
            f"• Tình trạng đường: {t_summary}\n"
            f"• Đi bộ về {dest_name}: ước tính ~{eta_info['walk_eta_min']} phút (~{eta_info['walk_distance_m_est']}m, tới nơi ~{eta_info['eta_clock']})\n"
            f"OwnTracks sẽ tự chốt chuyến khi bạn vào tới {dest_name}."
        )
    return {
        "ok": True,
        "session_id": session_id,
        "direction": direction,
        "bus_duration_min": bus_dur_min,
        "jam_minutes": jam_min,
        "eta": eta_info,
        "reply_text": reply,
    }


def cancel_active_trip(conn) -> Dict[str, Any]:
    row = conn.execute(
        "SELECT id, direction FROM commute_sessions WHERE status IN ('on_bus', 'walking') ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if not row:
        return {"ok": False, "reply_text": "Không có chuyến xe buýt nào đang chạy để hủy."}
    conn.execute(
        "UPDATE commute_sessions SET status = 'cancelled', notes = 'user_cancelled', updated_at = CURRENT_TIMESTAMP WHERE id = ?",
        (row["id"],),
    )
    conn.commit()
    return {"ok": True, "reply_text": f"Đã hủy chuyến {_direction_label(str(row['direction']))} (#{row['id']})."}


def process_location_point_for_commute(
    conn,
    point_dict: Dict[str, Any],
    now_vn: Optional[datetime.datetime] = None,
) -> Dict[str, Any]:
    """Called on every OwnTracks GPS point to update active commute telemetry & auto-complete walking leg."""
    now = _now_vn(now_vn)
    auto_close_stale_trips(conn, now)

    row = conn.execute(
        "SELECT * FROM commute_sessions WHERE status IN ('on_bus', 'walking') ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if not row:
        return {"active": False}

    sess = dict(row)
    session_id = int(sess["id"])
    status = str(sess["status"])
    direction = str(sess["direction"])
    places = _ensure_default_places(conn)
    dest = _get_destination_place(places, direction)

    lat = float(point_dict.get("lat") or 0.0)
    lon = float(point_dict.get("lon") or 0.0)
    tst = int(point_dict.get("tst") or int(now.timestamp()))
    time_str = str(point_dict.get("time") or now.strftime("%H:%M"))
    vel = float(point_dict.get("vel") or 0.0)
    acc = int(point_dict.get("acc") or 0)
    dist_dest = _haversine_m(lat, lon, float(dest["lat"]), float(dest["lon"])) if dest else 0.0
    dest_radius = float(dest.get("radius_m") or 300.0) if dest else 300.0

    if status == "on_bus":
        recent = conn.execute(
            "SELECT tst, lat, lon, vel_kmh FROM commute_samples WHERE session_id = ? AND phase = 'on_bus' ORDER BY tst DESC LIMIT 3",
            (session_id,),
        ).fetchall()
        speeds = [vel] + [float(r["vel_kmh"] or 0.0) for r in recent]
        rolling_vel = sum(speeds) / max(1, len(speeds))
        if recent:
            prev = recent[0]
            dt = max(1, tst - int(prev["tst"]))
            if dt <= 600:
                calc_kmh = (_haversine_m(float(prev["lat"]), float(prev["lon"]), lat, lon) / dt) * 3.6
                if vel <= 0 and calc_kmh <= 90.0:
                    rolling_vel = (rolling_vel + calc_kmh) / 2.0

        traffic_level = "clear"
        if rolling_vel < 5.0:
            traffic_level = "jam"
        elif rolling_vel < 10.0:
            traffic_level = "heavy"
        elif rolling_vel < 18.0:
            traffic_level = "moderate"

        delay_min = 0.0
        map_eta = 0.0
        last_q = float(_cache_get(_TRAFFIC_THROTTLE_CACHE, session_id, 0.0) or 0.0)
        tomtom_key = _get_tomtom_api_key(conn) if (dest and (tst - last_q) >= 180) else ""
        # Release any active read transaction before external HTTP traffic/geocode calls
        try:
            conn.commit()
        except Exception:
            pass
        if dest and (tst - last_q) >= 180:
            _cache_put(_TRAFFIC_THROTTLE_CACHE, session_id, float(tst))
            t_res = query_route_traffic(lat, lon, float(dest["lat"]), float(dest["lon"]), mode="bus", tomtom_key=tomtom_key)
            delay_min = float(t_res.get("traffic_delay_min") or 0.0)
            map_eta = float(t_res.get("duration_min") or 0.0)
            if t_res.get("provider") == "tomtom" and t_res.get("traffic_level") in ("jam", "heavy"):
                traffic_level = str(t_res["traffic_level"])

        road_name = _reverse_road_name(lat, lon, conn=None) if traffic_level in ("jam", "heavy") else ""
        conn.execute(
            """
            INSERT INTO commute_samples (
                session_id, phase, tst, time, lat, lon, vel_kmh, acc, dist_to_dest_m, traffic_level, traffic_delay_min, map_eta_min, road_name
            ) VALUES (?, 'on_bus', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (session_id, tst, time_str, lat, lon, round(rolling_vel, 1), acc, round(dist_dest, 1), traffic_level, delay_min, map_eta, road_name),
        )
        conn.execute(
            "UPDATE commute_sessions SET sample_count = COALESCE(sample_count, 0) + 1, traffic_level = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (traffic_level, session_id),
        )
        # Flexible arrival detection: if user enters destination geofence (>= 3 min after boarding)
        # even without texting 'xuong xe' or regardless of which bus stop was used, auto-complete cleanly.
        if dest and dist_dest <= dest_radius and (tst - int(sess.get("board_tst") or tst)) >= 180:
            total_min = round(max(1.0, (tst - int(sess.get("board_tst") or tst)) / 60.0), 1)
            dest_name = str(dest.get("name") or "")
            conn.execute(
                """
                UPDATE commute_sessions
                SET status = 'completed',
                    arrive_time = ?,
                    arrive_tst = ?,
                    arrive_lat = ?,
                    arrive_lon = ?,
                    arrive_place = ?,
                    bus_duration_min = CASE WHEN COALESCE(bus_duration_min, 0) <= 0 THEN ? ELSE bus_duration_min END,
                    total_duration_min = ?,
                    notes = CASE WHEN COALESCE(notes, '') = '' THEN 'auto_completed_geofence' ELSE notes || ',auto_completed_geofence' END,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (time_str, tst, lat, lon, dest_name, total_min, total_min, session_id),
            )
            conn.commit()
            lbl = _direction_label(direction)
            return {
                "active": False,
                "auto_completed": True,
                "session_id": session_id,
                "summary_text": f"Đã tới {dest_name} lúc {time_str} ({lbl}). Tổng hành trình: {total_min:.0f} phút.",
            }

        # Auto-detect forgot-to-text 'xuong xe': walking speed (2.5-7.0 km/h) >= 2 min near learned stop or destination
        suggest_alight = False
        if "alight_prompt_sent" not in str(sess.get("notes") or ""):
            learned_stop = conn.execute(
                "SELECT lat, lon FROM commute_stops WHERE direction = ? AND stop_type = 'alight' LIMIT 1",
                (direction,),
            ).fetchone()
            near_stop = (
                learned_stop is not None
                and _haversine_m(lat, lon, float(learned_stop["lat"]), float(learned_stop["lon"])) <= 450.0
            )
            near_dest = dist_dest <= 1200.0
            if (near_stop or near_dest) and 2.5 <= vel <= 7.0 and recent:
                walk_pts = [r for r in recent if 2.5 <= float(r["vel_kmh"] or 0.0) <= 7.0]
                if walk_pts and (tst - int(walk_pts[-1]["tst"])) >= 120:
                    suggest_alight = True
                    conn.execute(
                        "UPDATE commute_sessions SET notes = CASE WHEN COALESCE(notes, '') = '' THEN 'alight_prompt_sent' ELSE notes || ';alight_prompt_sent' END, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (session_id,),
                    )
        conn.commit()
        res_on_bus: Dict[str, Any] = {"active": True, "status": "on_bus", "traffic_level": traffic_level}
        if suggest_alight:
            res_on_bus["suggest_alight"] = True
            res_on_bus["session_id"] = session_id
            res_on_bus["suggest_text"] = "Mình thấy bạn đang đi bộ gần điểm dừng. Bạn đã xuống xe buýt chưa?"
        return res_on_bus

    # status == 'walking'
    conn.execute(
        """
        INSERT INTO commute_samples (
            session_id, phase, tst, time, lat, lon, vel_kmh, acc, dist_to_dest_m, traffic_level
        ) VALUES (?, 'walking', ?, ?, ?, ?, ?, ?, ?, 'clear')
        """,
        (session_id, tst, time_str, lat, lon, round(vel, 1), acc, round(dist_dest, 1)),
    )

    if dest and dist_dest <= dest_radius and (tst - int(sess.get("alight_tst") or tst)) >= 30:
        alight_ref_tst = int(sess.get("alight_tst") or 0)
        walk_samples = [
            dict(r)
            for r in conn.execute(
                "SELECT tst, lat, lon FROM commute_samples WHERE session_id = ? AND phase = 'walking' AND tst >= ? ORDER BY tst ASC, id ASC",
                (session_id, alight_ref_tst),
            ).fetchall()
        ]
        walk_m = round(_sum_path_distance_m(walk_samples), 1)
        if walk_m < 100.0 and float(sess.get("alight_lat") or 0) != 0.0:
            walk_m = round(_haversine_m(float(sess["alight_lat"]), float(sess["alight_lon"]), lat, lon) * 1.2, 1)
        walk_min = round(max(1.0, (tst - int(sess.get("alight_tst") or tst)) / 60.0), 1)
        walk_speed = round((walk_m / 1000.0) / max(walk_min / 60.0, 0.02), 1)
        total_min = round(max(1.0, (tst - int(sess.get("board_tst") or tst)) / 60.0), 1)
        dest_name = str(dest.get("name") or "")

        conn.execute(
            """
            UPDATE commute_sessions
            SET status = 'completed',
                arrive_time = ?,
                arrive_tst = ?,
                arrive_lat = ?,
                arrive_lon = ?,
                arrive_place = ?,
                walk_duration_min = ?,
                walk_distance_m = ?,
                walk_avg_speed_kmh = ?,
                total_duration_min = ?,
                sample_count = COALESCE(sample_count, 0) + 1,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (time_str, tst, lat, lon, dest_name, walk_min, walk_m, walk_speed, total_min, session_id),
        )
        if float(sess.get("alight_lat") or 0) != 0.0 and 100.0 <= walk_m <= 2500.0 and walk_speed <= 8.5:
            _update_learned_stop(
                conn,
                direction,
                "alight",
                float(sess["alight_lat"]),
                float(sess["alight_lon"]),
                walk_m=walk_m,
                walk_min=walk_min,
            )
        conn.commit()

        lbl = _direction_label(direction)
        bus_min = float(sess.get("bus_duration_min") or 0.0)
        t_sum = str(sess.get("traffic_summary") or "Không có kẹt xe đáng kể")
        summary_text = (
            f"Đã về tới {dest_name} lúc {time_str} ({lbl}).\n"
            f"• Xe buýt: {bus_min:.0f} phút ({t_sum})\n"
            f"• Đi bộ: {walk_min:.0f} phút (~{int(round(walk_m))}m, {walk_speed} km/h)\n"
            f"• Tổng hành trình: {total_min:.0f} phút"
        )
        return {"active": False, "auto_completed": True, "session_id": session_id, "summary_text": summary_text}

    conn.execute(
        "UPDATE commute_sessions SET sample_count = COALESCE(sample_count, 0) + 1, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
        (session_id,),
    )
    conn.commit()
    return {"active": True, "status": "walking", "dist_to_dest_m": round(dist_dest, 1)}


def compute_commute_eta(
    conn,
    target_direction: Optional[str] = None,
    now_vn: Optional[datetime.datetime] = None,
) -> Dict[str, Any]:
    """Compute live or historical predictive ETA for bus + walking commute."""
    now = _now_vn(now_vn)
    places = _ensure_default_places(conn)
    if hasattr(conn, "execute_batch_results"):
        r_act, r_pt = conn.execute_batch_results([
            ("SELECT * FROM commute_sessions WHERE status IN ('on_bus', 'walking') ORDER BY id DESC LIMIT 1", ()),
            ("SELECT tst, lat, lon, vel, time FROM location_points ORDER BY tst DESC LIMIT 1", ()),
        ])
        active = r_act[0] if r_act else None
        latest_pt = r_pt[0] if r_pt else None
    else:
        active = conn.execute(
            "SELECT * FROM commute_sessions WHERE status IN ('on_bus', 'walking') ORDER BY id DESC LIMIT 1"
        ).fetchone()
        latest_pt = conn.execute(
            "SELECT tst, lat, lon, vel, time FROM location_points ORDER BY tst DESC LIMIT 1"
        ).fetchone()
    cur_lat = float(latest_pt["lat"]) if latest_pt else 0.0
    cur_lon = float(latest_pt["lon"]) if latest_pt else 0.0
    cur_vel = float(latest_pt["vel"] or 0.0) if latest_pt else 0.0

    direction = target_direction or (str(active["direction"]) if active else _detect_direction(cur_lat, cur_lon, places, now))
    dest = _get_destination_place(places, direction)

    if hasattr(conn, "execute_batch_results"):
        r_al, r_hist = conn.execute_batch_results([
            ("SELECT lat, lon, avg_walk_m, avg_walk_min FROM commute_stops WHERE direction = ? AND stop_type = 'alight' LIMIT 1", (direction,)),
            ("SELECT bus_duration_min, walk_duration_min, walk_distance_m, total_duration_min, jam_minutes, day_of_week, hour_slot FROM commute_sessions WHERE direction = ? AND status = 'completed' ORDER BY id DESC LIMIT 60", (direction,)),
        ])
        learned_alight = r_al[0] if r_al else None
        hist_rows = [dict(r) for r in r_hist]
    else:
        learned_alight = conn.execute(
            "SELECT lat, lon, avg_walk_m, avg_walk_min FROM commute_stops WHERE direction = ? AND stop_type = 'alight' LIMIT 1",
            (direction,),
        ).fetchone()

        hist_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT bus_duration_min, walk_duration_min, walk_distance_m, total_duration_min, jam_minutes, day_of_week, hour_slot "
                "FROM commute_sessions WHERE direction = ? AND status = 'completed' ORDER BY id DESC LIMIT 60",
                (direction,),
            ).fetchall()
        ]
    hist_cnt = len(hist_rows)
    avg_total = round(sum(float(r["total_duration_min"] or 0) for r in hist_rows) / hist_cnt, 1) if hist_cnt else 0.0
    avg_bus = round(sum(float(r["bus_duration_min"] or 0) for r in hist_rows) / hist_cnt, 1) if hist_cnt else 0.0

    # Time-of-day + weekday/weekend weighted historical bus average
    is_cur_weekday = now.weekday() < 5
    w_sum = 0.0
    w_val = 0.0
    matched_slot_trips = 0
    for r in hist_rows:
        b_min = float(r["bus_duration_min"] or 0)
        if b_min <= 0:
            continue
        try:
            slot_h = int(str(r.get("hour_slot") or "12:00").split(":")[0])
        except Exception:
            slot_h = now.hour
        same_day_type = (int(r.get("day_of_week") or 0) < 5) == is_cur_weekday
        raw_hour_diff = abs(slot_h - now.hour)
        hour_diff = min(raw_hour_diff, 24 - raw_hour_diff)
        if same_day_type and hour_diff <= 1.5:
            w = 3.0
            matched_slot_trips += 1
        elif hour_diff <= 1.5:
            w = 1.5
        else:
            w = 0.5
        w_sum += w
        w_val += w * b_min
    weighted_avg_bus = round(w_val / w_sum, 1) if w_sum > 0 else avg_bus
    eta_confidence = "high" if matched_slot_trips >= 5 else ("medium" if matched_slot_trips >= 2 else "low")
    learned_walk_m = round(float(learned_alight["avg_walk_m"] or 0), 0) if learned_alight and float(learned_alight["avg_walk_m"] or 0) > 0 else 900.0
    learned_walk_min = round(float(learned_alight["avg_walk_min"] or 0), 1) if learned_alight and float(learned_alight["avg_walk_min"] or 0) > 0 else round((learned_walk_m / 1000.0) / 4.8 * 60.0, 1)

    tomtom_key = _get_tomtom_api_key(conn)
    bus_eta_min = 0.0
    walk_eta_min = learned_walk_min
    walk_dist_est = int(round(learned_walk_m))
    traffic_level = "unknown"
    traffic_delay_min = 0.0
    jam_minutes = 0.0
    recent_jam_roads: List[str] = []
    active_status = "idle"

    if active:
        sess = dict(active)
        active_status = str(sess["status"])
        jam_minutes = float(sess.get("jam_minutes") or 0.0)
        traffic_level = str(sess.get("traffic_level") or "clear")
        jams = conn.execute(
            "SELECT DISTINCT road_name FROM commute_samples WHERE session_id = ? AND traffic_level IN ('jam', 'heavy') AND road_name != '' LIMIT 5",
            (sess["id"],),
        ).fetchall()
        recent_jam_roads = [str(r["road_name"]) for r in jams]

        if active_status == "on_bus":
            target_lat = float(learned_alight["lat"]) if learned_alight else (float(dest["lat"]) if dest else 0.0)
            target_lon = float(learned_alight["lon"]) if learned_alight else (float(dest["lon"]) if dest else 0.0)
            if (cur_lat != 0.0 or cur_lon != 0.0) and (target_lat != 0.0 or target_lon != 0.0):
                t_res = query_route_traffic(cur_lat, cur_lon, target_lat, target_lon, mode="bus", tomtom_key=tomtom_key)
                dist_m = float(t_res["distance_m"])
                if not learned_alight and dist_m > 1200.0:
                    dist_m -= 900.0
                bus_eta_min = float(t_res["duration_min"]) if t_res["provider"] == "tomtom" else round(max(1.0, (dist_m / 1000.0) / 20.0 * 60.0), 1)
                traffic_delay_min = float(t_res.get("traffic_delay_min") or 0.0)
                if traffic_level in ("jam", "heavy") and t_res["provider"] != "tomtom":
                    bus_eta_min = round(bus_eta_min * (1.35 if traffic_level == "jam" else 1.2), 1)
        elif active_status == "walking":
            bus_eta_min = 0.0
            if dest and (cur_lat != 0.0 or cur_lon != 0.0):
                t_walk = query_route_traffic(cur_lat, cur_lon, float(dest["lat"]), float(dest["lon"]), mode="walk")
                walk_dist_est = int(round(float(t_walk["distance_m"])))
                walk_speed_kmh = 4.8
                if learned_walk_m > 0 and learned_walk_min > 0:
                    walk_speed_kmh = max(3.0, min(6.5, (learned_walk_m / 1000.0) / (learned_walk_min / 60.0)))
                walk_eta_min = round(max(1.0, (walk_dist_est / 1000.0) / walk_speed_kmh * 60.0), 1)
    else:
        if weighted_avg_bus > 0:
            bus_eta_min = weighted_avg_bus
        elif dest and (cur_lat != 0.0 or cur_lon != 0.0):
            t_res = query_route_traffic(cur_lat, cur_lon, float(dest["lat"]), float(dest["lon"]), mode="bus", tomtom_key=tomtom_key)
            bus_eta_min = float(t_res["duration_min"])
            traffic_level = str(t_res.get("traffic_level") or "clear")
            traffic_delay_min = float(t_res.get("traffic_delay_min") or 0.0)

    total_eta_min = max(1, int(round(bus_eta_min + walk_eta_min)))
    eta_clock = (now + datetime.timedelta(minutes=total_eta_min)).strftime("%H:%M")

    return {
        "active_status": active_status,
        "direction": direction,
        "direction_label": _direction_label(direction),
        "current_speed_kmh": round(cur_vel, 1),
        "traffic_level": traffic_level,
        "traffic_delay_min": round(traffic_delay_min, 1),
        "jam_minutes": round(jam_minutes, 1),
        "bus_eta_min": round(bus_eta_min, 1),
        "walk_eta_min": round(walk_eta_min, 1),
        "walk_distance_m_est": walk_dist_est,
        "total_eta_min": total_eta_min,
        "eta_clock": eta_clock,
        "history_trips_count": hist_cnt,
        "matched_slot_trips": matched_slot_trips,
        "eta_confidence": eta_confidence,
        "avg_total_min": avg_total,
        "avg_walk_m": int(round(learned_walk_m)),
        "avg_walk_min": learned_walk_min,
        "recent_jam_roads": recent_jam_roads,
    }


@router.get("/api/commute/active")
def get_active_commute():
    conn = get_db_connection()
    try:
        auto_close_stale_trips(conn)
        row = conn.execute(
            "SELECT * FROM commute_sessions WHERE status IN ('on_bus', 'walking') ORDER BY id DESC LIMIT 1"
        ).fetchone()
        eta = compute_commute_eta(conn)
        return {"active_session": dict(row) if row else None, "eta": eta}
    finally:
        conn.close()


@router.get("/api/commute/history")
def get_commute_history(limit: int = Query(20, ge=1, le=100)):
    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM commute_sessions WHERE status NOT IN ('cancelled', 'abandoned') ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        items = []
        for r in rows:
            d = dict(r)
            m_line = re.search(r"bus_line:([A-Za-z0-9]+)", str(d.get("notes") or ""))
            d["bus_line"] = m_line.group(1) if m_line else ""
            items.append(d)
        return {"items": items}
    finally:
        conn.close()


@router.get("/api/commute/stats")
def get_commute_stats():
    conn = get_db_connection()
    try:
        completed = [
            dict(r)
            for r in conn.execute(
                "SELECT direction, bus_duration_min, walk_duration_min, walk_distance_m, total_duration_min, jam_minutes "
                "FROM commute_sessions WHERE status = 'completed' ORDER BY id DESC LIMIT 100"
            ).fetchall()
        ]
        stops = [dict(r) for r in conn.execute("SELECT * FROM commute_stops ORDER BY direction, stop_type").fetchall()]

        def _agg(items: List[Dict[str, Any]]) -> Dict[str, Any]:
            if not items:
                return {"count": 0, "avg_total_min": 0, "avg_bus_min": 0, "avg_walk_min": 0, "avg_walk_m": 0, "avg_jam_min": 0}
            n = len(items)
            return {
                "count": n,
                "avg_total_min": round(sum(float(x["total_duration_min"] or 0) for x in items) / n, 1),
                "avg_bus_min": round(sum(float(x["bus_duration_min"] or 0) for x in items) / n, 1),
                "avg_walk_min": round(sum(float(x["walk_duration_min"] or 0) for x in items) / n, 1),
                "avg_walk_m": int(round(sum(float(x["walk_distance_m"] or 0) for x in items) / n)),
                "avg_jam_min": round(sum(float(x["jam_minutes"] or 0) for x in items) / n, 1),
            }

        return {
            "total_completed": len(completed),
            "home_to_hust": _agg([x for x in completed if x["direction"] == "home_to_hust"]),
            "hust_to_home": _agg([x for x in completed if x["direction"] == "hust_to_home"]),
            "learned_stops": stops,
            "tomtom_configured": bool(_get_tomtom_api_key(conn)),
        }
    finally:
        conn.close()


def _query_jam_hotspots(conn, limit: int) -> List[Dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT
            ROUND(lat, 3) AS lat_bucket,
            ROUND(lon, 3) AS lon_bucket,
            AVG(lat) AS avg_lat,
            AVG(lon) AS avg_lon,
            MAX(CASE WHEN road_name IS NOT NULL AND TRIM(road_name) != '' THEN TRIM(road_name) ELSE '' END) AS road_name,
            COUNT(*) AS cnt,
            AVG(vel_kmh) AS avg_vel,
            MAX(CASE WHEN traffic_level = 'jam' THEN 'jam' ELSE 'heavy' END) AS worst_level,
            MAX(tst) AS latest_tst
        FROM commute_samples
        WHERE traffic_level IN ('jam', 'heavy')
          AND lat IS NOT NULL
          AND lon IS NOT NULL
          AND (lat != 0 OR lon != 0)
        GROUP BY ROUND(lat, 3), ROUND(lon, 3)
        ORDER BY cnt DESC, latest_tst DESC, avg_vel ASC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    items: List[Dict[str, Any]] = []
    for r in rows:
        items.append(
            {
                "lat": round(float(r["avg_lat"] if r["avg_lat"] is not None else r["lat_bucket"]), 5),
                "lon": round(float(r["avg_lon"] if r["avg_lon"] is not None else r["lon_bucket"]), 5),
                "road_name": str(r["road_name"] or "").strip(),
                "count": int(r["cnt"] or 0),
                "avg_vel_kmh": round(float(r["avg_vel"] or 0.0), 1),
                "vel_kmh": round(float(r["avg_vel"] or 0.0), 1),
                "traffic_level": str(r["worst_level"] or "heavy"),
            }
        )
    return items


@router.get("/api/commute/hotspots")
def get_commute_hotspots(limit: int = Query(30, ge=1, le=200)) -> Dict[str, Any]:
    """Return clustered traffic jam/heavy hotspots from commute_samples."""
    conn = get_db_connection()
    try:
        hotspots = _query_jam_hotspots(conn, limit)
        return {"hotspots": hotspots}
    finally:
        conn.close()


@router.get("/api/commute/jams")
def get_commute_jams(limit: int = Query(50, ge=1, le=200)) -> Dict[str, Any]:
    """Return recent jam/heavy GPS hotspots (lat, lon, road_name, vel_kmh, count)."""
    conn = get_db_connection()
    try:
        jams = [
            {
                "lat": item["lat"],
                "lon": item["lon"],
                "road_name": item["road_name"],
                "vel_kmh": item["vel_kmh"],
                "count": item["count"],
                "traffic_level": item["traffic_level"],
            }
            for item in _query_jam_hotspots(conn, limit)
        ]
        return {"jams": jams, "count": len(jams)}
    finally:
        conn.close()


def detect_stale_alight_candidates(conn, now_vn: Optional[datetime.datetime] = None) -> List[Dict[str, Any]]:
    """Detect open on_bus commute_sessions where latest GPS is stationary or near a saved place / learned alight stop."""
    now = _now_vn(now_vn)
    now_tst = int(now.timestamp())
    open_rows = conn.execute(
        "SELECT id, date, direction, status, board_time, board_tst, board_place "
        "FROM commute_sessions WHERE status = 'on_bus' ORDER BY id DESC LIMIT 5"
    ).fetchall()
    if not open_rows:
        return []

    latest_pt = conn.execute(
        "SELECT tst, time, lat, lon, vel, place_name FROM location_points ORDER BY tst DESC LIMIT 1"
    ).fetchone()
    if not latest_pt:
        return []

    places = _ensure_default_places(conn)
    lat = float(latest_pt["lat"])
    lon = float(latest_pt["lon"])
    vel = float(latest_pt["vel"] or 0.0)
    pt_tst = int(latest_pt["tst"] or 0)
    near_place = str(latest_pt["place_name"] or "").strip() or _match_saved_place(lat, lon, places)

    candidates: List[Dict[str, Any]] = []
    for r in open_rows:
        sess = dict(r)
        sid = int(sess["id"])
        board_tst = int(sess.get("board_tst") or 0)
        elapsed_min = round(max(0, now_tst - board_tst) / 60.0, 1) if board_tst > 0 else 0.0
        if elapsed_min < 5.0:
            continue

        direction = str(sess.get("direction") or "")
        learned_alight = conn.execute(
            "SELECT name, lat, lon FROM commute_stops WHERE direction = ? AND stop_type = 'alight' LIMIT 1",
            (direction,),
        ).fetchone()
        near_alight = False
        if learned_alight:
            dist_alight = _haversine_m(lat, lon, float(learned_alight["lat"]), float(learned_alight["lon"]))
            if dist_alight <= 450.0:
                near_alight = True

        stationary_low_vel = vel <= 6.5 and (now_tst - pt_tst) <= 30 * 60
        if near_place or near_alight or (stationary_low_vel and elapsed_min >= 25.0):
            candidates.append({
                "session_id": sid,
                "direction": direction,
                "direction_label": _direction_label(direction),
                "board_time": str(sess.get("board_time") or ""),
                "elapsed_min": elapsed_min,
                "near_place": near_place or (str(learned_alight["name"] or "") if near_alight and learned_alight else ""),
                "near_learned_alight": near_alight,
                "current_vel_kmh": round(vel, 1),
                "latest_gps_time": str(latest_pt["time"] or ""),
            })
    return candidates


_ONLINE_HOME_KEYWORDS = (
    "online", "zoom", "meet.google", "google meet", "ms teams", "microsoft teams",
    "discord", "skype", "webex", "wfh", "remote", "tại nhà", "ở nhà", "at home",
)


def is_online_or_home_event(
    title: str = "",
    location: str = "",
    description: str = "",
    meeting_url: str = "",
) -> bool:
    """Return True if an event is online or at-home and needs no commute travel buffer."""
    if (meeting_url or "").strip():
        return True
    blob = f"{title or ''} {location or ''} {description or ''}".lower()
    return any(k in blob for k in _ONLINE_HOME_KEYWORDS)


def compute_travel_buffers_for_events(conn, events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Compute lightweight commute travel buffer blocks before off-home timed events."""
    if not events:
        return []
    # Estimate default commute minutes from completed history (fast single query)
    est_min = 35
    try:
        row = conn.execute(
            "SELECT AVG(total_duration_min) FROM commute_sessions WHERE status = 'completed' AND total_duration_min > 5"
        ).fetchone()
        if row and row[0]:
            est_min = max(15, min(90, int(round(float(row[0])))))
    except Exception:
        pass

    buffers: List[Dict[str, Any]] = []
    for ev in events:
        if ev.get("all_day"):
            continue
        src = str(ev.get("source") or "")
        if src not in ("gcal", "hust_class", "exam"):
            continue
        loc = str(ev.get("location") or "").strip()
        if src == "gcal" and not loc:
            continue
        if is_online_or_home_event(
            title=str(ev.get("title") or ""),
            location=loc,
            description=str(ev.get("subtitle") or ev.get("description") or ""),
            meeting_url=str(ev.get("meeting_url") or ""),
        ):
            continue
        d_iso = str(ev.get("date") or "")[:10]
        st = str(ev.get("start_time") or "")[:5]
        if not st:
            t_txt = str(ev.get("time") or "")
            m_t = re.match(r"^(\d{2}:\d{2})", t_txt)
            st = m_t.group(1) if m_t else ""
        if len(d_iso) != 10 or len(st) != 5:
            continue
        try:
            ev_dt = datetime.datetime.strptime(f"{d_iso} {st}", "%Y-%m-%d %H:%M")
            lead_min = est_min + 10
            buf_start_dt = ev_dt - datetime.timedelta(minutes=lead_min)
            if buf_start_dt.date() != ev_dt.date():
                buf_start_dt = ev_dt.replace(hour=0, minute=0)
            buffers.append({
                "event_id": str(ev.get("id") or ""),
                "date": d_iso,
                "start_time": buf_start_dt.strftime("%H:%M"),
                "end_time": st,
                "minutes": lead_min,
                "location": loc,
                "label": f"🚌 Di chuyển (~{lead_min}p) → {loc or ev.get('title', '')}",
            })
        except Exception:
            continue
    return buffers


def get_commute_copilot_summary(conn, now_vn: Optional[datetime.datetime] = None) -> Dict[str, Any]:
    """Compute recommended departure time for the next upcoming event/exam and detect stale alight candidates."""
    now = _now_vn(now_vn)
    today_iso = now.date().isoformat()
    tomorrow_iso = (now.date() + datetime.timedelta(days=1)).isoformat()
    now_hhmm = now.strftime("%H:%M")

    upcoming: List[Dict[str, Any]] = []
    try:
        cal_rows = conn.execute(
            "SELECT id, title, date, start_time, location FROM calendar_events "
            "WHERE date IN (?, ?) AND COALESCE(all_day, 0) = 0 AND start_time != '' ORDER BY date ASC, start_time ASC LIMIT 10",
            (today_iso, tomorrow_iso),
        ).fetchall()
        for cr in cal_rows:
            d_s = str(cr["date"] or "")[:10]
            st_s = str(cr["start_time"] or "")[:5]
            if len(st_s) == 5 and (d_s > today_iso or st_s >= now_hhmm):
                upcoming.append({
                    "source": "calendar",
                    "title": str(cr["title"] or "Event"),
                    "date": d_s,
                    "start_time": st_s,
                    "location": str(cr["location"] or ""),
                })
    except Exception:
        pass

    try:
        ex_rows = conn.execute(
            "SELECT id, course_name, course_code, date, start_time, location FROM hust_exams "
            "WHERE date IN (?, ?) AND start_time != '' ORDER BY date ASC, start_time ASC LIMIT 10",
            (today_iso, tomorrow_iso),
        ).fetchall()
        for er in ex_rows:
            d_s = str(er["date"] or "")[:10]
            st_s = str(er["start_time"] or "")[:5]
            if len(st_s) == 5 and (d_s > today_iso or st_s >= now_hhmm):
                c_title = f"Thi: {er['course_name']}" + (f" ({er['course_code']})" if er["course_code"] else "")
                upcoming.append({
                    "source": "exam",
                    "title": c_title,
                    "date": d_s,
                    "start_time": st_s,
                    "location": str(er["location"] or ""),
                })
    except Exception:
        pass

    upcoming.sort(key=lambda x: (x["date"], x["start_time"]))
    next_event = upcoming[0] if upcoming else None

    inferred_direction: Optional[str] = None
    if next_event:
        ev_text = f"{next_event.get('title') or ''} {next_event.get('location') or ''}".lower()
        if next_event.get("source") == "exam" or any(
            k in ev_text for k in ("hust", "bách khoa", "bach khoa", "d3-", "d5-", "d6-", "d7-", "d8-", "d9-", "tc-", "c1-", "c2-")
        ):
            inferred_direction = "home_to_hust"
        elif any(k in ev_text for k in ("về nhà", "home", "ở nhà")):
            inferred_direction = "hust_to_home"

    eta_info = compute_commute_eta(conn, target_direction=inferred_direction, now_vn=now)
    est_travel_min = int(eta_info.get("total_eta_min") or 35)
    buffer_min = 10
    recommended_departure = None

    if next_event:
        if is_online_or_home_event(
            title=str(next_event.get("title") or ""),
            location=str(next_event.get("location") or ""),
        ):
            recommended_departure = {
                "leave_time": next_event["start_time"],
                "leave_date": next_event["date"],
                "minutes_until_leave": 0,
                "estimated_commute_min": 0,
                "buffer_min": 0,
                "should_leave_now": False,
                "is_remote_event": True,
            }
        else:
            try:
                ev_dt = datetime.datetime.strptime(f"{next_event['date']} {next_event['start_time']}", "%Y-%m-%d %H:%M").replace(tzinfo=VN_TZ)
                dep_dt = ev_dt - datetime.timedelta(minutes=est_travel_min + buffer_min)
                mins_until_leave = int(round((dep_dt - now).total_seconds() / 60.0))
                recommended_departure = {
                    "leave_time": dep_dt.strftime("%H:%M"),
                    "leave_date": dep_dt.date().isoformat(),
                    "minutes_until_leave": mins_until_leave,
                    "estimated_commute_min": est_travel_min,
                    "buffer_min": buffer_min,
                    "should_leave_now": mins_until_leave <= 10,
                    "is_remote_event": False,
                }
            except Exception:
                recommended_departure = None

    stale_candidates = detect_stale_alight_candidates(conn, now_vn=now)
    return {
        "now_time": now_hhmm,
        "now_date": today_iso,
        "next_event": next_event,
        "recommended_departure": recommended_departure,
        "eta": eta_info,
        "stale_alight_candidates": stale_candidates,
    }


@router.get("/api/commute/copilot")
def get_commute_copilot():
    conn = get_db_connection()
    try:
        return get_commute_copilot_summary(conn)
    finally:
        conn.close()


@router.get("/api/commute/analytics")
def get_commute_analytics(days: int = Query(90, ge=7, le=365)):
    """Return average commute duration by weekday and hour slot across completed sessions."""
    since_iso = (_now_vn().date() - datetime.timedelta(days=days)).isoformat()
    conn = get_db_connection()
    try:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT date, direction, total_duration_min, bus_duration_min, walk_duration_min, jam_minutes, day_of_week, hour_slot "
                "FROM commute_sessions WHERE status = 'completed' AND date >= ? ORDER BY date ASC",
                (since_iso,),
            ).fetchall()
        ]
    finally:
        conn.close()

    weekday_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    by_weekday: Dict[int, List[Dict[str, Any]]] = {}
    by_hour: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        dow = int(r.get("day_of_week") or 0)
        slot = str(r.get("hour_slot") or "").strip() or "00:00"
        by_weekday.setdefault(dow, []).append(r)
        by_hour.setdefault(slot, []).append(r)

    def _agg_bucket(items: List[Dict[str, Any]]) -> Dict[str, Any]:
        n = len(items)
        return {
            "count": n,
            "avg_total_min": round(sum(float(x.get("total_duration_min") or 0) for x in items) / n, 1) if n else 0.0,
            "avg_bus_min": round(sum(float(x.get("bus_duration_min") or 0) for x in items) / n, 1) if n else 0.0,
            "avg_jam_min": round(sum(float(x.get("jam_minutes") or 0) for x in items) / n, 1) if n else 0.0,
        }

    weekday_stats = [
        {"day_of_week": dow, "label": weekday_names[dow % 7], **_agg_bucket(by_weekday[dow])}
        for dow in sorted(by_weekday.keys())
    ]
    hour_stats = [
        {"hour_slot": slot, **_agg_bucket(by_hour[slot])}
        for slot in sorted(by_hour.keys())
    ]
    return {
        "days": days,
        "total_trips": len(rows),
        "by_weekday": weekday_stats,
        "by_hour": hour_stats,
    }
