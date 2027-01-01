from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import csv
import datetime
import io
import ipaddress
import json
import logging
import re
import socket
from urllib.parse import urlparse
import xml.etree.ElementTree as ET
import zipfile
from typing import Any, Dict, List, Optional, Tuple, Union

try:
    from defusedxml import ElementTree as _DEFUSED_ET
except Exception:
    _DEFUSED_ET = None

import httpx
from app.database import get_db_connection

logger = logging.getLogger("life_hub.mifitness")
VN_TZ = datetime.timezone(datetime.timedelta(hours=7))
_MAX_UNCOMPRESSED_ZIP_BYTES = 200 * 1024 * 1024
_MAX_GPX_BYTES = 5 * 1024 * 1024
_UNSAFE_XML_DECL_RE = re.compile(rb"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)

_SPORT_MAP: Dict[str, Tuple[str, str]] = {
    "outdoor_running": ("Run", "Outdoor Run"),
    "indoor_running": ("Run", "Indoor Run"),
    "outdoor_walking": ("Walk", "Outdoor Walk"),
    "outdoor_riding": ("Ride", "Outdoor Ride"),
    "pool_swimming": ("Swim", "Pool Swim"),
    "fancy_swimming": ("Swim", "Swimming"),
    "badminton": ("Badminton", "Badminton"),
    "free_training": ("Workout", "Free Training"),
    "rope_skipping": ("Workout", "Rope Skipping"),
    "climbing": ("Hike", "Climbing"),
    "outdoor_hiking": ("Hike", "Hiking"),
    "indoor_skating": ("IceSkate", "Indoor Skating"),
    "board_game": ("Workout", "Board Game"),
}


def _find_member(zf: zipfile.ZipFile, suffix: str) -> Optional[str]:
    for name in zf.namelist():
        if name.lower().endswith(suffix.lower()):
            return name
    return None


def _hhmm_to_minutes(hhmm: str) -> Optional[int]:
    if not hhmm or ":" not in hhmm:
        return None
    try:
        parts = hhmm.split(":", 1)
        return int(parts[0]) * 60 + int(parts[1])
    except Exception:
        return None


def _map_sport(key: str) -> Tuple[str, str]:
    k = (key or "").strip().lower()
    if k in _SPORT_MAP:
        return _SPORT_MAP[k]
    pretty = k.replace("_", " ").strip().title() if k else "Workout"
    return ("Workout", pretty or "Workout")


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        if val is None or val == "":
            return default
        return int(round(float(val)))
    except Exception:
        return default


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        if val is None or val == "":
            return default
        return float(val)
    except Exception:
        return default


def _is_non_public_ip(ip_obj: Union[ipaddress.IPv4Address, ipaddress.IPv6Address]) -> bool:
    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_reserved
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
    )


def _is_safe_public_url(url: str) -> bool:
    try:
        parsed = urlparse(str(url).strip())
        if parsed.scheme not in ("http", "https"):
            return False
        host = (parsed.hostname or "").strip().lower()
        if not host or host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local"):
            return False
        try:
            ip = ipaddress.ip_address(host)
            return not _is_non_public_ip(ip)
        except ValueError:
            pass
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        if not infos:
            return False
        for info in infos:
            sockaddr = info[4]
            if not sockaddr:
                return False
            resolved_ip = ipaddress.ip_address(sockaddr[0])
            if _is_non_public_ip(resolved_ip):
                return False
        return True
    except Exception:
        return False


def _parse_gpx_xml_safe(raw_bytes: bytes) -> ET.Element:
    if _DEFUSED_ET is not None:
        return _DEFUSED_ET.fromstring(raw_bytes)
    if _UNSAFE_XML_DECL_RE.search(raw_bytes):
        raise ValueError("Unsafe XML declaration rejected")
    return ET.fromstring(raw_bytes)


def _fetch_and_parse_gpx(url: str, max_points: int = 280) -> List[List[float]]:
    if not _is_safe_public_url(url):
        return []
    try:
        chunks = bytearray()
        with httpx.stream("GET", str(url).strip(), timeout=8.0, follow_redirects=False) as r:
            if r.status_code != 200:
                return []
            content_len = r.headers.get("content-length")
            if content_len:
                try:
                    if int(content_len) > _MAX_GPX_BYTES:
                        return []
                except ValueError:
                    pass
            for chunk in r.iter_bytes(chunk_size=65536):
                if not chunk:
                    continue
                if len(chunks) + len(chunk) > _MAX_GPX_BYTES:
                    return []
                chunks.extend(chunk)
        if not chunks:
            return []
        root = _parse_gpx_xml_safe(bytes(chunks))
        pts: List[List[float]] = []
        for el in root.iter():
            if el.tag.endswith("trkpt"):
                lat_s = el.attrib.get("lat")
                lon_s = el.attrib.get("lon")
                if lat_s is not None and lon_s is not None:
                    pts.append([round(float(lat_s), 6), round(float(lon_s), 6)])
        if len(pts) > max_points:
            step = (len(pts) - 1) / float(max_points - 1)
            sampled = [pts[int(round(i * step))] for i in range(max_points - 1)]
            sampled.append(pts[-1])
            return sampled
        return pts
    except Exception:
        return []


def import_mifitness_zip(
    zip_source: Union[str, bytes],
    password: str = "",
    conn: Optional[Any] = None,
    fill_missing_only: bool = False,
) -> Dict[str, Any]:
    """
    Parse a Mi Fitness full-export ZIP archive and idempotently upsert daily health
    metrics (steps, calories, HR, sleep + stages) and workouts into the database.
    """
    pwd_bytes = password.encode("utf-8") if password else None
    src_obj: Any = zip_source if isinstance(zip_source, str) else io.BytesIO(zip_source)

    daily: Dict[str, Dict[str, Any]] = {}
    hr_buckets: Dict[str, Dict[int, List[int]]] = {}
    spo2_buckets: Dict[str, List[float]] = {}
    stress_buckets: Dict[str, List[int]] = {}
    step_buckets: Dict[str, Dict[int, int]] = {}
    cal_buckets: Dict[str, Dict[int, float]] = {}
    sleep_by_date: Dict[str, List[Dict[str, Any]]] = {}
    workouts_parsed: List[Dict[str, Any]] = []
    workout_mins_by_date: Dict[str, int] = {}

    def _ensure_day(d_iso: str) -> Dict[str, Any]:
        if d_iso not in daily:
            daily[d_iso] = {
                "steps": 0,
                "distance_km": 0.0,
                "active_calories": 0.0,
                "resting_hr": 0,
                "avg_hr": 0,
                "sleep_minutes": 0,
                "nap_minutes": 0,
                "spo2_avg": 0.0,
                "stress_avg": 0,
                "bed_time": "",
                "wake_time": "",
                "sleep_stages": {"deep": 0, "light": 0, "rem": 0, "awake": 0},
                "workout_minutes": 0,
            }
        return daily[d_iso]

    with zipfile.ZipFile(src_obj) as zf:
        total_uncompressed = sum(int(getattr(info, "file_size", 0) or 0) for info in zf.infolist())
        if total_uncompressed > _MAX_UNCOMPRESSED_ZIP_BYTES:
            raise ValueError("ZIP archive uncompressed content exceeds 200MB safety limit.")
        fitness_member = _find_member(zf, "_hlth_center_fitness_data.csv")
        agg_member = _find_member(zf, "_hlth_center_aggregated_fitness_data.csv")
        sport_member = _find_member(zf, "_hlth_center_sport_record.csv")
        track_member = _find_member(zf, "_hlth_center_sport_track_data.csv")

        if not (fitness_member or agg_member or sport_member):
            raise ValueError("No Mi Fitness CSV data files found in ZIP archive.")

        # 1. Minute-level fitness data (HR, steps, calories, sleep + stages)
        if fitness_member:
            with zf.open(fitness_member, pwd=pwd_bytes) as f:
                reader = csv.DictReader(io.TextIOWrapper(f, encoding="utf-8", errors="replace"))
                for row in reader:
                    key = (row.get("Key") or "").strip()
                    if key not in ("heart_rate", "resting_heart_rate", "steps", "calories", "sleep", "spo2", "blood_oxygen", "stress"):
                        continue
                    raw_val = row.get("Value") or ""
                    if not raw_val:
                        continue
                    try:
                        obj = json.loads(raw_val)
                    except Exception:
                        continue

                    if key == "heart_rate":
                        ts = _safe_int(obj.get("time") or row.get("Time"))
                        bpm = _safe_int(obj.get("bpm"))
                        if ts > 0 and 25 <= bpm <= 240:
                            dt = datetime.datetime.fromtimestamp(ts, VN_TZ)
                            d_iso = dt.strftime("%Y-%m-%d")
                            _ensure_day(d_iso)
                            hr_buckets.setdefault(d_iso, {}).setdefault(dt.hour, []).append(bpm)

                    elif key == "resting_heart_rate":
                        ts = _safe_int(obj.get("date_time") or row.get("Time"))
                        bpm = _safe_int(obj.get("bpm"))
                        if ts > 0 and 25 <= bpm <= 200:
                            d_iso = datetime.datetime.fromtimestamp(ts, VN_TZ).strftime("%Y-%m-%d")
                            _ensure_day(d_iso)["resting_hr"] = bpm

                    elif key == "steps":
                        ts = _safe_int(obj.get("time") or row.get("Time"))
                        st = _safe_int(obj.get("steps"))
                        dist_m = _safe_float(obj.get("distance"))
                        if ts > 0 and st >= 0:
                            dt = datetime.datetime.fromtimestamp(ts, VN_TZ)
                            d_iso = dt.strftime("%Y-%m-%d")
                            day = _ensure_day(d_iso)
                            day["steps"] += st
                            day["distance_km"] += dist_m / 1000.0
                            step_buckets.setdefault(d_iso, {})[dt.hour] = (
                                step_buckets.get(d_iso, {}).get(dt.hour, 0) + st
                            )

                    elif key == "calories":
                        ts = _safe_int(obj.get("time") or row.get("Time"))
                        cal = _safe_float(obj.get("calories"))
                        if ts > 0 and cal >= 0:
                            dt = datetime.datetime.fromtimestamp(ts, VN_TZ)
                            d_iso = dt.strftime("%Y-%m-%d")
                            day = _ensure_day(d_iso)
                            day["active_calories"] += cal
                            cal_buckets.setdefault(d_iso, {})[dt.hour] = (
                                cal_buckets.get(d_iso, {}).get(dt.hour, 0.0) + cal
                            )

                    elif key in ("spo2", "blood_oxygen"):
                        ts = _safe_int(obj.get("time") or row.get("Time"))
                        sp = _safe_float(obj.get("spo2") if obj.get("spo2") is not None else obj.get("value"))
                        if ts > 0 and 70.0 <= sp <= 100.0:
                            d_iso = datetime.datetime.fromtimestamp(ts, VN_TZ).strftime("%Y-%m-%d")
                            _ensure_day(d_iso)
                            spo2_buckets.setdefault(d_iso, []).append(sp)

                    elif key == "stress":
                        ts = _safe_int(obj.get("time") or row.get("Time"))
                        st_v = _safe_int(obj.get("stress") if obj.get("stress") is not None else obj.get("value"))
                        if ts > 0 and 1 <= st_v <= 100:
                            d_iso = datetime.datetime.fromtimestamp(ts, VN_TZ).strftime("%Y-%m-%d")
                            _ensure_day(d_iso)
                            stress_buckets.setdefault(d_iso, []).append(st_v)

                    elif key == "sleep":
                        wake_ts = _safe_int(obj.get("wake_up_time") or row.get("Time"))
                        bed_ts = _safe_int(obj.get("bedtime") or obj.get("device_bedtime"))
                        if wake_ts <= 0:
                            continue
                        wake_dt = datetime.datetime.fromtimestamp(wake_ts, VN_TZ)
                        w_date = wake_dt.strftime("%Y-%m-%d")
                        _ensure_day(w_date)
                        state_map = {2: "deep", 3: "light", 4: "rem", 5: "awake"}
                        segs_parsed: List[Dict[str, Any]] = []
                        raw_items = obj.get("items")
                        if isinstance(raw_items, list):
                            for it in raw_items:
                                if not isinstance(it, dict):
                                    continue
                                st_name = state_map.get(_safe_int(it.get("state")))
                                s_ts = _safe_int(it.get("start_time"))
                                e_ts = _safe_int(it.get("end_time"))
                                if not st_name or s_ts <= 0 or e_ts <= s_ts:
                                    continue
                                segs_parsed.append({
                                    "stage": st_name,
                                    "start": datetime.datetime.fromtimestamp(s_ts, VN_TZ).strftime("%H:%M"),
                                    "end": datetime.datetime.fromtimestamp(e_ts, VN_TZ).strftime("%H:%M"),
                                    "duration_min": max(1, int(round((e_ts - s_ts) / 60.0))),
                                    "start_ts": s_ts,
                                    "end_ts": e_ts,
                                })
                        sleep_by_date.setdefault(w_date, []).append(
                            {
                                "bed_ts": bed_ts,
                                "wake_ts": wake_ts,
                                "duration": _safe_int(obj.get("duration")),
                                "deep": _safe_int(obj.get("sleep_deep_duration")),
                                "light": _safe_int(obj.get("sleep_light_duration")),
                                "rem": _safe_int(obj.get("sleep_rem_duration")),
                                "awake": _safe_int(obj.get("sleep_awake_duration")),
                                "has_stage": bool(obj.get("has_stage") or segs_parsed),
                                "segments": segs_parsed,
                            }
                        )

        # Aggregate hourly HR, steps, calories & sleep per day
        for d_iso, buckets in hr_buckets.items():
            all_bpms: List[int] = []
            series: List[Dict[str, Any]] = []
            for h in sorted(buckets.keys()):
                vals = buckets[h]
                all_bpms.extend(vals)
                series.append(
                    {
                        "t": f"{h:02d}:00",
                        "min": min(vals),
                        "max": max(vals),
                        "bpm": int(round(sum(vals) / len(vals))),
                    }
                )
            daily[d_iso]["hr_series"] = series
            if all_bpms and daily[d_iso]["avg_hr"] <= 0:
                daily[d_iso]["avg_hr"] = int(round(sum(all_bpms) / len(all_bpms)))

        for d_iso, buckets in step_buckets.items():
            daily[d_iso]["steps_series"] = [
                {"hour": h, "time": f"{h:02d}:00", "value": int(buckets[h])}
                for h in sorted(buckets.keys())
                if buckets[h] > 0
            ]

        for d_iso, buckets in cal_buckets.items():
            daily[d_iso]["calories_series"] = [
                {"hour": h, "time": f"{h:02d}:00", "value": round(float(buckets[h]), 1)}
                for h in sorted(buckets.keys())
                if buckets[h] > 0
            ]

        for d_iso, vals in spo2_buckets.items():
            if vals:
                daily[d_iso]["spo2_avg"] = round(sum(vals) / len(vals), 1)
        for d_iso, vals in stress_buckets.items():
            if vals:
                daily[d_iso]["stress_avg"] = int(round(sum(vals) / len(vals)))

        for d_iso, segs in sleep_by_date.items():
            main_segs = [s for s in segs if s["has_stage"] or s["duration"] >= 120]
            nap_segs = [s for s in segs if s not in main_segs and 10 <= int(s.get("duration") or 0) < 120]
            nap_total = sum(int(s.get("duration") or 0) for s in nap_segs)
            chosen = main_segs if main_segs else [max(segs, key=lambda x: x["duration"])]
            deep = sum(s["deep"] for s in chosen)
            light = sum(s["light"] for s in chosen)
            rem = sum(s["rem"] for s in chosen)
            awake = sum(s["awake"] for s in chosen)
            dur_sum = sum(s["duration"] for s in chosen)
            total_sleep = dur_sum if dur_sum > 0 else (deep + light + rem)

            bed_candidates = [s["bed_ts"] for s in chosen if s["bed_ts"] > 0]
            wake_candidates = [s["wake_ts"] for s in chosen if s["wake_ts"] > 0]
            bed_str = (
                datetime.datetime.fromtimestamp(min(bed_candidates), VN_TZ).strftime("%H:%M")
                if bed_candidates
                else ""
            )
            wake_str = (
                datetime.datetime.fromtimestamp(max(wake_candidates), VN_TZ).strftime("%H:%M")
                if wake_candidates
                else ""
            )
            main_seg = max(chosen, key=lambda x: len(x.get("segments") or []))
            daily[d_iso]["sleep_minutes"] = int(total_sleep)
            daily[d_iso]["nap_minutes"] = int(nap_total)
            daily[d_iso]["bed_time"] = bed_str
            daily[d_iso]["wake_time"] = wake_str
            daily[d_iso]["sleep_stages"] = {
                "deep": int(deep),
                "light": int(light),
                "rem": int(rem),
                "awake": int(awake),
                "nap_minutes": int(nap_total),
                "segments": list(main_seg.get("segments") or []),
            }

        # 2. Official daily_report totals from aggregated CSV
        if agg_member:
            with zf.open(agg_member, pwd=pwd_bytes) as f:
                reader = csv.DictReader(io.TextIOWrapper(f, encoding="utf-8", errors="replace"))
                for row in reader:
                    if (row.get("Tag") or "").strip() != "daily_report":
                        continue
                    key = (row.get("Key") or "").strip()
                    if key not in ("steps", "calories", "heart_rate"):
                        continue
                    ts = _safe_int(row.get("Time"))
                    if ts <= 0:
                        continue
                    d_iso = datetime.datetime.fromtimestamp(ts, VN_TZ).strftime("%Y-%m-%d")
                    try:
                        obj = json.loads(row.get("Value") or "{}")
                    except Exception:
                        continue
                    day = _ensure_day(d_iso)
                    if key == "steps":
                        st = _safe_int(obj.get("steps"))
                        dist_m = _safe_float(obj.get("distance"))
                        if st > 0:
                            day["steps"] = st
                        if dist_m > 0:
                            day["distance_km"] = round(dist_m / 1000.0, 2)
                    elif key == "calories":
                        cal = _safe_float(obj.get("calories"))
                        if cal > 0:
                            day["active_calories"] = round(cal, 1)
                    elif key == "heart_rate":
                        avg_hr = _safe_int(obj.get("avg_hr"))
                        avg_rhr = _safe_int(obj.get("avg_rhr"))
                        if avg_hr > 0:
                            day["avg_hr"] = avg_hr
                        if day["resting_hr"] <= 0 and avg_rhr > 0:
                            day["resting_hr"] = avg_rhr

        # 3. Sport / Workout records
        if sport_member:
            with zf.open(sport_member, pwd=pwd_bytes) as f:
                reader = csv.DictReader(io.TextIOWrapper(f, encoding="utf-8", errors="replace"))
                for row in reader:
                    raw_val = row.get("Value") or ""
                    if not raw_val:
                        continue
                    try:
                        obj = json.loads(raw_val)
                    except Exception:
                        continue
                    start_ts = _safe_int(obj.get("start_time") or obj.get("time") or row.get("Time"))
                    if start_ts <= 0:
                        continue
                    dt = datetime.datetime.fromtimestamp(start_ts, VN_TZ)
                    d_iso = dt.strftime("%Y-%m-%d")
                    start_hhmm = dt.strftime("%H:%M")
                    sport_type, sport_name = _map_sport(row.get("Key") or "")
                    duration_sec = _safe_int(obj.get("duration"))
                    distance_m = round(_safe_float(obj.get("distance")), 1)
                    calories = round(_safe_float(obj.get("calories") or obj.get("total_cal")), 1)
                    avg_hr = round(_safe_float(obj.get("avg_hrm")), 1)
                    max_hr = round(_safe_float(obj.get("max_hrm")), 1)
                    if duration_sec > 0:
                        workout_mins_by_date[d_iso] = workout_mins_by_date.get(d_iso, 0) + max(
                            1, int(round(duration_sec / 60.0))
                        )
                    workouts_parsed.append(
                        {
                            "strava_id": f"mifit:{start_ts}",
                            "date": d_iso,
                            "start_time": start_hhmm,
                            "sport_type": sport_type,
                            "name": sport_name,
                            "duration_sec": duration_sec,
                            "distance_m": distance_m,
                            "calories": calories,
                            "avg_hr": avg_hr,
                            "max_hr": max_hr,
                            "raw_json": json.dumps(obj, ensure_ascii=False),
                        }
                    )

        track_rows: List[Dict[str, Any]] = []
        if track_member:
            with zf.open(track_member, pwd=pwd_bytes) as tf:
                t_reader = csv.DictReader(io.TextIOWrapper(tf, encoding="utf-8-sig", errors="replace"))
                track_rows = list(t_reader)

    for d_iso, w_mins in workout_mins_by_date.items():
        _ensure_day(d_iso)["workout_minutes"] = w_mins

    # 4. Smart deduplication & upsert into DB
    owns_conn = conn is None
    db = conn if conn is not None else get_db_connection()

    days_inserted = 0
    days_updated = 0
    days_filled = 0
    days_skipped_unchanged = 0
    days_with_sleep_stages = 0
    sleep_stages_backfilled = 0

    workouts_inserted = 0
    workouts_updated = 0
    workouts_enriched_strava = 0
    workouts_skipped_unchanged = 0

    def _run_batch(stmts: List[Tuple[str, Tuple[Any, ...]]]) -> None:
        if not stmts:
            return
        from app.core.sync_helpers import exec_chunked_batch
        exec_chunked_batch(db, stmts, chunk_size=50)

    try:
        sorted_dates = sorted(daily.keys())
        existing_days: Dict[str, Dict[str, Any]] = {}
        if sorted_dates:
            for r in db.execute(
                "SELECT date, steps, sleep_minutes, bed_time, wake_time, resting_hr, avg_hr, "
                "active_calories, distance_km, workout_minutes, hr_series, steps_series, calories_series, sleep_stages "
                "FROM health_metrics WHERE date >= ? AND date <= ?",
                (sorted_dates[0], sorted_dates[-1]),
            ).fetchall():
                existing_days[str(r["date"])] = dict(r)

        day_stmts: List[Tuple[str, Tuple[Any, ...]]] = []
        for d_iso in sorted(daily.keys()):
            d = daily[d_iso]
            stages = d["sleep_stages"]
            has_stages = any(int(stages.get(k) or 0) > 0 for k in ("deep", "light", "rem", "awake")) or bool(stages.get("segments"))
            if has_stages:
                days_with_sleep_stages += 1
            stages_json = json.dumps(stages, ensure_ascii=False) if has_stages else ""
            hr_json = json.dumps(d.get("hr_series") or [], ensure_ascii=False) if d.get("hr_series") else ""
            st_json = json.dumps(d.get("steps_series") or [], ensure_ascii=False) if d.get("steps_series") else ""
            cal_json = json.dumps(d.get("calories_series") or [], ensure_ascii=False) if d.get("calories_series") else ""
            dist_km = round(float(d.get("distance_km") or 0.0), 2)
            act_cal = round(float(d.get("active_calories") or 0.0), 1)

            ex = existing_days.get(d_iso)
            if ex is None:
                day_stmts.append((
                    """
                    INSERT INTO health_metrics
                    (date, steps, sleep_minutes, bed_time, wake_time, resting_hr, avg_hr,
                     active_calories, distance_km, workout_minutes,
                     hr_series, steps_series, calories_series, sleep_stages, source, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'mi_fitness', CURRENT_TIMESTAMP)
                    """,
                    (
                        d_iso,
                        int(d["steps"]),
                        int(d["sleep_minutes"]),
                        d["bed_time"],
                        d["wake_time"],
                        int(d["resting_hr"]),
                        int(d["avg_hr"]),
                        act_cal,
                        dist_km,
                        int(d["workout_minutes"]),
                        hr_json,
                        st_json,
                        cal_json,
                        stages_json,
                    ),
                ))
                days_inserted += 1
                if has_stages:
                    sleep_stages_backfilled += 1
            elif fill_missing_only:
                ex_steps = int(ex.get("steps") or 0)
                ex_sleep = int(ex.get("sleep_minutes") or 0)
                ex_bed = str(ex.get("bed_time") or "").strip()
                ex_wake = str(ex.get("wake_time") or "").strip()
                ex_rhr = int(ex.get("resting_hr") or 0)
                ex_ahr = int(ex.get("avg_hr") or 0)
                ex_cal = float(ex.get("active_calories") or 0.0)
                ex_dist = float(ex.get("distance_km") or 0.0)
                ex_wmin = int(ex.get("workout_minutes") or 0)
                ex_hr_s = str(ex.get("hr_series") or "").strip()
                ex_st_s = str(ex.get("steps_series") or "").strip()
                ex_cal_s = str(ex.get("calories_series") or "").strip()
                ex_stages_raw = str(ex.get("sleep_stages") or "").strip()

                ex_has_segs = False
                if ex_stages_raw:
                    try:
                        parsed_ex_st = json.loads(ex_stages_raw)
                        ex_has_segs = isinstance(parsed_ex_st, dict) and bool(parsed_ex_st.get("segments"))
                    except Exception:
                        ex_has_segs = False

                merged_steps = ex_steps if ex_steps > 0 else int(d["steps"])
                merged_sleep = ex_sleep if ex_sleep > 0 else int(d["sleep_minutes"])
                merged_bed = ex_bed or d["bed_time"]
                merged_wake = ex_wake or d["wake_time"]
                merged_rhr = ex_rhr if ex_rhr > 0 else int(d["resting_hr"])
                merged_ahr = ex_ahr if ex_ahr > 0 else int(d["avg_hr"])
                merged_cal = ex_cal if ex_cal > 0 else act_cal
                merged_dist = ex_dist if ex_dist > 0 else dist_km
                merged_wmin = ex_wmin if ex_wmin > 0 else int(d["workout_minutes"])
                merged_hr_s = ex_hr_s or hr_json
                merged_st_s = ex_st_s or st_json
                merged_cal_s = ex_cal_s or cal_json
                merged_stages = ex_stages_raw
                stages_added = False
                if not ex_has_segs and has_stages:
                    merged_stages = stages_json
                    stages_added = True

                changed = (
                    merged_steps != ex_steps
                    or merged_sleep != ex_sleep
                    or merged_bed != ex_bed
                    or merged_wake != ex_wake
                    or merged_rhr != ex_rhr
                    or merged_ahr != ex_ahr
                    or round(merged_cal, 2) != round(ex_cal, 2)
                    or round(merged_dist, 2) != round(ex_dist, 2)
                    or merged_wmin != ex_wmin
                    or merged_hr_s != ex_hr_s
                    or merged_st_s != ex_st_s
                    or merged_cal_s != ex_cal_s
                    or stages_added
                )
                if not changed:
                    days_skipped_unchanged += 1
                else:
                    day_stmts.append((
                        """
                        UPDATE health_metrics SET
                            steps = ?, sleep_minutes = ?, bed_time = ?, wake_time = ?,
                            resting_hr = ?, avg_hr = ?, active_calories = ?, distance_km = ?,
                            workout_minutes = ?, hr_series = ?, steps_series = ?, calories_series = ?,
                            sleep_stages = ?, updated_at = CURRENT_TIMESTAMP
                        WHERE date = ?
                        """,
                        (
                            merged_steps,
                            merged_sleep,
                            merged_bed,
                            merged_wake,
                            merged_rhr,
                            merged_ahr,
                            merged_cal,
                            merged_dist,
                            merged_wmin,
                            merged_hr_s,
                            merged_st_s,
                            merged_cal_s,
                            merged_stages,
                            d_iso,
                        ),
                    ))
                    days_updated += 1
                    days_filled += 1
                    if stages_added:
                        sleep_stages_backfilled += 1
            else:
                new_sig = (
                    int(d["steps"]),
                    int(d["sleep_minutes"]),
                    d["bed_time"],
                    d["wake_time"],
                    int(d["resting_hr"]),
                    int(d["avg_hr"]),
                    round(act_cal),
                    round(dist_km, 2),
                    int(d["workout_minutes"]),
                    stages_json,
                    hr_json,
                    st_json,
                    cal_json,
                )
                old_sig = (
                    int(ex.get("steps") or 0),
                    int(ex.get("sleep_minutes") or 0),
                    str(ex.get("bed_time") or ""),
                    str(ex.get("wake_time") or ""),
                    int(ex.get("resting_hr") or 0),
                    int(ex.get("avg_hr") or 0),
                    round(float(ex.get("active_calories") or 0.0)),
                    round(float(ex.get("distance_km") or 0.0), 2),
                    int(ex.get("workout_minutes") or 0),
                    str(ex.get("sleep_stages") or ""),
                    str(ex.get("hr_series") or "").strip(),
                    str(ex.get("steps_series") or "").strip(),
                    str(ex.get("calories_series") or "").strip(),
                )
                if new_sig == old_sig:
                    days_skipped_unchanged += 1
                else:
                    # Preserve existing non-empty fields if Mi Fitness row had 0; never overwrite ai_review/water_ml
                    merged_steps = int(d["steps"]) if int(d["steps"]) > 0 else int(ex.get("steps") or 0)
                    merged_sleep = int(d["sleep_minutes"]) if int(d["sleep_minutes"]) > 0 else int(ex.get("sleep_minutes") or 0)
                    merged_bed = d["bed_time"] or str(ex.get("bed_time") or "")
                    merged_wake = d["wake_time"] or str(ex.get("wake_time") or "")
                    merged_rhr = int(d["resting_hr"]) if int(d["resting_hr"]) > 0 else int(ex.get("resting_hr") or 0)
                    merged_ahr = int(d["avg_hr"]) if int(d["avg_hr"]) > 0 else int(ex.get("avg_hr") or 0)
                    merged_cal = act_cal if act_cal > 0 else float(ex.get("active_calories") or 0.0)
                    merged_dist = dist_km if dist_km > 0 else float(ex.get("distance_km") or 0.0)
                    merged_wmin = int(d["workout_minutes"]) if int(d["workout_minutes"]) > 0 else int(ex.get("workout_minutes") or 0)
                    merged_hr_s = hr_json or str(ex.get("hr_series") or "")
                    merged_st_s = st_json or str(ex.get("steps_series") or "")
                    merged_cal_s = cal_json or str(ex.get("calories_series") or "")
                    merged_stages = stages_json or str(ex.get("sleep_stages") or "")
                    if stages_json and ex.get("sleep_stages"):
                        try:
                            inc_st = json.loads(stages_json)
                            ex_st = json.loads(str(ex.get("sleep_stages") or "{}"))
                            if isinstance(inc_st, dict) and isinstance(ex_st, dict):
                                if not inc_st.get("segments") and ex_st.get("segments"):
                                    inc_st["segments"] = ex_st["segments"]
                                    merged_stages = json.dumps(inc_st, ensure_ascii=False)
                        except Exception:
                            pass

                    day_stmts.append((
                        """
                        UPDATE health_metrics SET
                            steps = ?, sleep_minutes = ?, bed_time = ?, wake_time = ?,
                            resting_hr = ?, avg_hr = ?, active_calories = ?, distance_km = ?,
                            workout_minutes = ?, hr_series = ?, steps_series = ?, calories_series = ?,
                            sleep_stages = ?, updated_at = CURRENT_TIMESTAMP
                        WHERE date = ?
                        """,
                        (
                            merged_steps,
                            merged_sleep,
                            merged_bed,
                            merged_wake,
                            merged_rhr,
                            merged_ahr,
                            merged_cal,
                            merged_dist,
                            merged_wmin,
                            merged_hr_s,
                            merged_st_s,
                            merged_cal_s,
                            merged_stages,
                            d_iso,
                        ),
                    ))
                    days_updated += 1
                    days_filled += 1

        _run_batch(day_stmts)

        # Persist optional biometric columns (spo2_avg, stress_avg, nap_minutes) when schema supports them
        try:
            hm_cols = {str(r[1]) for r in db.execute("PRAGMA table_info(health_metrics)").fetchall()}
            bio_stmts: List[Tuple[str, Tuple[Any, ...]]] = []
            for d_iso, d in daily.items():
                set_parts: List[str] = []
                params_b: List[Any] = []
                if "spo2_avg" in hm_cols and float(d.get("spo2_avg") or 0) > 0:
                    set_parts.append("spo2_avg = CASE WHEN COALESCE(spo2_avg, 0) <= 0 THEN ? ELSE spo2_avg END")
                    params_b.append(round(float(d["spo2_avg"]), 1))
                if "stress_avg" in hm_cols and int(d.get("stress_avg") or 0) > 0:
                    set_parts.append("stress_avg = CASE WHEN COALESCE(stress_avg, 0) <= 0 THEN ? ELSE stress_avg END")
                    params_b.append(int(d["stress_avg"]))
                if "nap_minutes" in hm_cols and int(d.get("nap_minutes") or 0) > 0:
                    set_parts.append("nap_minutes = MAX(COALESCE(nap_minutes, 0), ?)")
                    params_b.append(int(d["nap_minutes"]))
                if set_parts:
                    params_b.append(d_iso)
                    bio_stmts.append((f"UPDATE health_metrics SET {', '.join(set_parts)} WHERE date = ?", tuple(params_b)))
            _run_batch(bio_stmts)
        except Exception:
            pass

        # Workouts deduplication & Strava enrichment (skip gracefully if table absent in minimal DBs)
        tracks_attached = 0
        has_workouts_table = True
        w_dates = [w["date"] for w in workouts_parsed if w.get("date")]
        for tr in track_rows:
            ts = _safe_int(tr.get("Time"))
            if ts > 0:
                w_dates.append(datetime.datetime.fromtimestamp(ts, VN_TZ).strftime("%Y-%m-%d"))
        w_min_date = min(w_dates) if w_dates else ""
        w_max_date = max(w_dates) if w_dates else ""

        try:
            if w_min_date and w_max_date:
                existing_workouts = [
                    dict(r)
                    for r in db.execute(
                        "SELECT id, strava_id, date, start_time, sport_type, duration_sec, distance_m, calories, avg_hr, max_hr, source, raw_json "
                        "FROM health_workouts WHERE date >= ? AND date <= ? ORDER BY date DESC, id DESC",
                        (w_min_date, w_max_date),
                    ).fetchall()
                ]
            else:
                existing_workouts = []
        except Exception:
            has_workouts_table = False
            existing_workouts = []

        if has_workouts_table:
            by_strava_id = {str(w["strava_id"]): w for w in existing_workouts}
            non_mifit_by_date: Dict[str, List[Dict[str, Any]]] = {}
            for w in existing_workouts:
                if not str(w["strava_id"]).startswith("mifit:"):
                    non_mifit_by_date.setdefault(str(w["date"]), []).append(w)

            workout_stmts: List[Tuple[str, Tuple[Any, ...]]] = []
            for w in workouts_parsed:
                sid = w["strava_id"]
                if sid in by_strava_id:
                    exw = by_strava_id[sid]
                    new_wsig = (
                        int(w["duration_sec"]),
                        round(float(w["distance_m"])),
                        round(float(w["calories"])),
                        round(float(w["avg_hr"])),
                    )
                    old_wsig = (
                        int(exw.get("duration_sec") or 0),
                        round(float(exw.get("distance_m") or 0.0)),
                        round(float(exw.get("calories") or 0.0)),
                        round(float(exw.get("avg_hr") or 0.0)),
                    )
                    if new_wsig == old_wsig:
                        workouts_skipped_unchanged += 1
                    else:
                        workout_stmts.append((
                            """
                            UPDATE health_workouts SET
                                sport_type = ?, name = ?, duration_sec = ?, distance_m = ?,
                                calories = ?, avg_hr = ?, max_hr = ?, raw_json = ?, updated_at = CURRENT_TIMESTAMP
                            WHERE strava_id = ?
                            """,
                            (
                                w["sport_type"],
                                w["name"],
                                w["duration_sec"],
                                w["distance_m"],
                                w["calories"],
                                w["avg_hr"],
                                w["max_hr"],
                                w["raw_json"],
                                sid,
                            ),
                        ))
                        workouts_updated += 1
                else:
                    # Check if a Strava workout already exists at roughly the same time & duration
                    w_min = _hhmm_to_minutes(w["start_time"])
                    matched_strava: Optional[Dict[str, Any]] = None
                    for cand in non_mifit_by_date.get(w["date"], []):
                        c_min = _hhmm_to_minutes(str(cand.get("start_time") or ""))
                        if w_min is None or c_min is None or abs(w_min - c_min) > 10:
                            continue
                        ex_dur = int(cand.get("duration_sec") or 0)
                        tol = max(300.0, ex_dur * 0.25)
                        if abs(w["duration_sec"] - ex_dur) <= tol:
                            matched_strava = cand
                            break

                    if matched_strava is not None:
                        new_cal = float(matched_strava.get("calories") or 0.0)
                        new_ahr = float(matched_strava.get("avg_hr") or 0.0)
                        new_mhr = float(matched_strava.get("max_hr") or 0.0)
                        new_dist = float(matched_strava.get("distance_m") or 0.0)
                        try:
                            strava_raw = json.loads(str(matched_strava.get("raw_json") or "{}"))
                            if not isinstance(strava_raw, dict):
                                strava_raw = {}
                        except Exception:
                            strava_raw = {}
                        try:
                            mifit_raw = json.loads(str(w.get("raw_json") or "{}"))
                            if not isinstance(mifit_raw, dict):
                                mifit_raw = {}
                        except Exception:
                            mifit_raw = {}
                        need_embed_mifit = bool(mifit_raw) and ("mi_fitness" not in strava_raw or matched_strava.get("source") != "strava+mi_fitness")
                        need_enrich = (
                            need_embed_mifit
                            or (new_cal <= 0 and w["calories"] > 0)
                            or (new_ahr <= 0 and w["avg_hr"] > 0)
                            or (new_mhr <= 0 and w["max_hr"] > 0)
                            or (new_dist <= 0 and w["distance_m"] > 0)
                        )
                        if need_enrich:
                            if mifit_raw:
                                strava_raw["mi_fitness"] = mifit_raw
                            workout_stmts.append((
                                """
                                UPDATE health_workouts SET
                                    calories = ?, avg_hr = ?, max_hr = ?, distance_m = ?,
                                    source = 'strava+mi_fitness', raw_json = ?, updated_at = CURRENT_TIMESTAMP
                                WHERE id = ?
                                """,
                                (
                                    w["calories"] if new_cal <= 0 else new_cal,
                                    w["avg_hr"] if new_ahr <= 0 else new_ahr,
                                    w["max_hr"] if new_mhr <= 0 else new_mhr,
                                    w["distance_m"] if new_dist <= 0 else new_dist,
                                    json.dumps(strava_raw, ensure_ascii=False),
                                    matched_strava["id"],
                                ),
                            ))
                            workouts_enriched_strava += 1
                        else:
                            workouts_skipped_unchanged += 1
                    else:
                        workout_stmts.append((
                            """
                            INSERT INTO health_workouts
                            (strava_id, date, start_time, sport_type, name, duration_sec, distance_m,
                             calories, avg_hr, max_hr, source, raw_json, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'mi_fitness', ?, CURRENT_TIMESTAMP)
                            ON CONFLICT(strava_id) DO UPDATE SET
                                sport_type = excluded.sport_type,
                                name = excluded.name,
                                duration_sec = excluded.duration_sec,
                                distance_m = excluded.distance_m,
                                calories = excluded.calories,
                                avg_hr = excluded.avg_hr,
                                max_hr = excluded.max_hr,
                                raw_json = excluded.raw_json,
                                updated_at = CURRENT_TIMESTAMP
                            """,
                            (
                                sid,
                                w["date"],
                                w["start_time"],
                                w["sport_type"],
                                w["name"],
                                w["duration_sec"],
                                w["distance_m"],
                                w["calories"],
                                w["avg_hr"],
                                w["max_hr"],
                                w["raw_json"],
                            ),
                        ))
                        by_strava_id[sid] = w
                        workouts_inserted += 1

            _run_batch(workout_stmts)

            # 5. Match Mi Fitness GPX tracks from *_hlth_center_sport_track_data.csv onto health_workouts
            if track_rows:
                if workouts_inserted > 0 or workouts_updated > 0 or workouts_enriched_strava > 0:
                    all_w_rows = [
                        dict(r)
                        for r in db.execute(
                            "SELECT id, date, start_time, raw_json FROM health_workouts WHERE date >= ? AND date <= ? ORDER BY date DESC, id DESC",
                            (w_min_date, w_max_date),
                        ).fetchall()
                    ]
                else:
                    all_w_rows = existing_workouts
                w_by_date: Dict[str, List[Dict[str, Any]]] = {}
                for wr in all_w_rows:
                    w_by_date.setdefault(str(wr.get("date") or ""), []).append(wr)

                pending_gpx: List[Tuple[Dict[str, Any], Dict[str, Any], str]] = []
                matched_w_ids: set = set()
                for tr in track_rows:
                    ts = _safe_int(tr.get("Time"))
                    gpx_url = str(tr.get("GPX") or "").strip()
                    if ts <= 0 or not gpx_url:
                        continue
                    dt_tr = datetime.datetime.fromtimestamp(ts, VN_TZ)
                    d_iso = dt_tr.strftime("%Y-%m-%d")
                    t_min = dt_tr.hour * 60 + dt_tr.minute
                    cands = w_by_date.get(d_iso, [])
                    best_w = None
                    best_diff = 999
                    for cw in cands:
                        cm = _hhmm_to_minutes(cw.get("start_time") or "")
                        if cm is not None:
                            diff = abs(cm - t_min)
                            if diff <= 12 and diff < best_diff:
                                best_diff = diff
                                best_w = cw
                    if not best_w or best_w["id"] in matched_w_ids:
                        continue
                    try:
                        raw_obj = json.loads(str(best_w.get("raw_json") or "{}"))
                        if not isinstance(raw_obj, dict):
                            raw_obj = {}
                    except Exception:
                        raw_obj = {}
                    if isinstance(raw_obj.get("mi_fitness_track"), list) and len(raw_obj["mi_fitness_track"]) >= 2:
                        continue
                    matched_w_ids.add(best_w["id"])
                    pending_gpx.append((best_w, raw_obj, gpx_url))

                if pending_gpx:
                    urls = [item[2] for item in pending_gpx]
                    with ThreadPoolExecutor(max_workers=min(6, len(urls))) as pool:
                        fetched_tracks = list(pool.map(_fetch_and_parse_gpx, urls))
                    track_stmts: List[Tuple[str, Tuple[Any, ...]]] = []
                    for (best_w, raw_obj, _url), pts in zip(pending_gpx, fetched_tracks):
                        if len(pts) >= 2:
                            raw_obj["mi_fitness_track"] = pts
                            raw_obj["map_source"] = "mi_fitness"
                            new_raw = json.dumps(raw_obj, ensure_ascii=False)
                            track_stmts.append((
                                "UPDATE health_workouts SET raw_json = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                                (new_raw, best_w["id"]),
                            ))
                            best_w["raw_json"] = new_raw
                            tracks_attached += 1
                    _run_batch(track_stmts)

        db.commit()
    finally:
        if owns_conn:
            db.close()

    sorted_dates = sorted(daily.keys())
    return {
        "status": "ok",
        "date_min": sorted_dates[0] if sorted_dates else "",
        "date_max": sorted_dates[-1] if sorted_dates else "",
        "days_total_parsed": len(daily),
        "days_inserted": days_inserted,
        "days_updated": days_updated,
        "days_filled": days_filled,
        "days_skipped_unchanged": days_skipped_unchanged,
        "days_with_sleep_stages": days_with_sleep_stages,
        "sleep_stages_backfilled": sleep_stages_backfilled,
        "workouts_total_parsed": len(workouts_parsed),
        "workouts_inserted": workouts_inserted,
        "workouts_updated": workouts_updated,
        "workouts_enriched_strava": workouts_enriched_strava,
        "workouts_skipped_unchanged": workouts_skipped_unchanged,
        "tracks_attached": tracks_attached,
    }
