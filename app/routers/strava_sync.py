from __future__ import annotations

import datetime
import json
import logging
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.config import get_setting, invalidate_setting_cache
from app.crypto_utils import decrypt_secret, encrypt_secret
from app.database import compress_json_blob, decompress_json_blob, get_db_connection

logger = logging.getLogger("life_hub.strava")
VN_TZ = datetime.timezone(datetime.timedelta(hours=7))

_TOKEN_CACHE: Dict[str, Any] = {"access_token": "", "expires_at": 0, "refreshed_at": 0}
_TOKEN_LOCK = threading.Lock()


def _get_strava_credentials() -> Tuple[str, str, str]:
    client_id = get_setting("STRAVA_CLIENT_ID", "strava_client_id")
    client_secret = get_setting("STRAVA_CLIENT_SECRET", "strava_client_secret")
    # Prefer rotated refresh token in DB if present, else env STRAVA_REFRESH_TOKEN
    refresh_token = ""
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = 'strava_refresh_token'").fetchone()
        if row and str(row["value"] or "").strip():
            refresh_token = decrypt_secret(str(row["value"]).strip()).strip()
    except Exception:
        pass
    finally:
        conn.close()
    if not refresh_token:
        refresh_token = get_setting("STRAVA_REFRESH_TOKEN", "strava_refresh_token")
    return client_id, client_secret, refresh_token


def is_strava_configured() -> bool:
    cid, csec, rtok = _get_strava_credentials()
    return bool(cid and csec and rtok)


def format_duration_short(duration_sec: int) -> str:
    sec = max(0, int(duration_sec or 0))
    if sec <= 0:
        return "0m"
    if sec < 60:
        return "<1m"
    mins = int(round(sec / 60.0))
    h = mins // 60
    rem = mins % 60
    if h > 0:
        return f"{h}h {rem}m" if rem > 0 else f"{h}h"
    return f"{mins}m"


def get_strava_access_token(force_refresh: bool = False) -> Tuple[str, Optional[str]]:
    with _TOKEN_LOCK:
        now = int(time.time())
        if _TOKEN_CACHE.get("access_token") and int(_TOKEN_CACHE.get("expires_at") or 0) > (now + 120):
            if not force_refresh or (now - int(_TOKEN_CACHE.get("refreshed_at") or 0)) < 15:
                return str(_TOKEN_CACHE["access_token"]), None

        if not force_refresh:
            conn = get_db_connection()
            try:
                rows = conn.execute(
                    "SELECT key, value FROM settings WHERE key IN ('strava_access_token', 'strava_token_expires_at')"
                ).fetchall()
                kv = {str(r["key"]): str(r["value"] or "") for r in rows}
                db_tok = decrypt_secret(kv.get("strava_access_token", "").strip()).strip()
                db_exp = int(float(kv.get("strava_token_expires_at") or 0))
                if db_tok and db_exp > (now + 120):
                    _TOKEN_CACHE["access_token"] = db_tok
                    _TOKEN_CACHE["expires_at"] = db_exp
                    return db_tok, None
            except Exception:
                pass
            finally:
                conn.close()

        client_id, client_secret, refresh_token = _get_strava_credentials()
        if not (client_id and client_secret and refresh_token):
            return "", "Strava API credentials are not configured."

        try:
            with httpx.Client(timeout=15.0) as client:
                resp = client.post(
                    "https://www.strava.com/oauth/token",
                    data={
                        "client_id": client_id,
                        "client_secret": client_secret,
                        "grant_type": "refresh_token",
                        "refresh_token": refresh_token,
                    },
                )
            if resp.status_code in (400, 401):
                return "", f"Strava refresh token invalid or expired ({resp.status_code}). Please reconnect Strava OAuth."
            if resp.status_code != 200:
                return "", f"Strava token refresh failed ({resp.status_code}): {resp.text[:200]}"
            payload = resp.json()
            access_tok = str(payload.get("access_token") or "").strip()
            new_refresh = str(payload.get("refresh_token") or refresh_token).strip()
            expires_at = int(payload.get("expires_at") or (now + 18000))
            if not access_tok:
                return "", "Strava token response missing access_token."

            _TOKEN_CACHE["access_token"] = access_tok
            _TOKEN_CACHE["expires_at"] = expires_at
            _TOKEN_CACHE["refreshed_at"] = now

            conn = get_db_connection()
            try:
                for k, v in (
                    ("strava_access_token", encrypt_secret(access_tok)),
                    ("strava_token_expires_at", str(expires_at)),
                    ("strava_refresh_token", encrypt_secret(new_refresh)),
                ):
                    conn.execute(
                        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (k, v),
                    )
                conn.commit()
                invalidate_setting_cache()
            finally:
                conn.close()
            return access_tok, None
        except Exception as exc:
            logger.warning(f"[Strava] Token refresh error: {exc}")
            return "", f"Strava token refresh error: {exc}"


def _parse_strava_local_datetime(start_date_local: str) -> Tuple[str, str]:
    raw = str(start_date_local or "").strip()
    if not raw:
        now_vn = datetime.datetime.now(VN_TZ)
        return now_vn.strftime("%Y-%m-%d"), now_vn.strftime("%H:%M")
    # Example: "2026-12-10T06:45:12Z"
    date_part = raw[:10] if len(raw) >= 10 else ""
    time_part = raw[11:16] if len(raw) >= 16 and "T" in raw else ""
    return date_part, time_part


def _hhmm_to_minutes(hhmm: str) -> Optional[int]:
    if not hhmm or ":" not in hhmm:
        return None
    try:
        h_s, m_s = hhmm.split(":", 1)
        return int(h_s) * 60 + int(m_s)
    except Exception:
        return None


def sync_strava_workouts(
    per_page: int = 30,
    enrich_details: bool = True,
    max_detail_calls: int = 10,
    after: Optional[int] = None,
    max_pages: int = 5,
    full: bool = False,
) -> Dict[str, Any]:
    if not is_strava_configured():
        return {"status": "skipped", "reason": "not_configured", "synced": 0, "inserted": 0, "updated": 0}

    token, err = get_strava_access_token(force_refresh=False)
    if err or not token:
        return {"status": "error", "error": err or "Missing token", "synced": 0, "inserted": 0, "updated": 0}

    eff_after = after
    if eff_after is None and not full:
        conn_cur = get_db_connection()
        try:
            row_ep = conn_cur.execute("SELECT value FROM settings WHERE key = 'strava_last_sync_epoch'").fetchone()
            if row_ep and str(row_ep["value"] or "").strip():
                last_ep = int(float(row_ep["value"]))
                if last_ep > 3600:
                    eff_after = last_ep - 3600
        except Exception:
            pass
        finally:
            conn_cur.close()

    page_size = max(1, min(100, int(per_page)))
    total_pages = max(1, int(max_pages))
    activities: List[Dict[str, Any]] = []
    with httpx.Client(timeout=20.0) as client:
        for page in range(1, total_pages + 1):
            req_params: Dict[str, Any] = {"per_page": page_size, "page": page}
            if eff_after is not None and int(eff_after) > 0:
                req_params["after"] = int(eff_after)
            resp = client.get(
                "https://www.strava.com/api/v3/athlete/activities",
                params=req_params,
                headers={"Authorization": f"Bearer {token}"},
            )
            if resp.status_code == 401:
                token, err = get_strava_access_token(force_refresh=True)
                if err or not token:
                    return {"status": "error", "error": err or "Unauthorized", "synced": 0, "inserted": 0, "updated": 0}
                resp = client.get(
                    "https://www.strava.com/api/v3/athlete/activities",
                    params=req_params,
                    headers={"Authorization": f"Bearer {token}"},
                )
            if resp.status_code != 200:
                if page == 1:
                    return {
                        "status": "error",
                        "error": f"Strava activities API failed ({resp.status_code}): {resp.text[:200]}",
                        "synced": 0,
                        "inserted": 0,
                        "updated": 0,
                    }
                break
            data = resp.json()
            if not isinstance(data, list) or not data:
                break
            page_items = [a for a in data if isinstance(a, dict)]
            activities.extend(page_items)
            if len(data) < page_size:
                break

        inserted = 0
        updated = 0
        detail_calls = 0

        act_dates = [
            _parse_strava_local_datetime(str(a.get("start_date_local") or a.get("start_date") or ""))[0]
            for a in activities
            if str(a.get("id") or "").strip()
        ]
        min_act_date = min((d for d in act_dates if d), default="")

        conn = get_db_connection()
        try:
            mifit_by_date: Dict[str, List[Dict[str, Any]]] = {}
            existing_by_sid: Dict[str, Dict[str, Any]] = {}
            try:
                if min_act_date:
                    w_rows = conn.execute(
                        "SELECT id, strava_id, date, start_time, duration_sec, distance_m, calories, avg_hr, max_hr, source, raw_json "
                        "FROM health_workouts WHERE date >= ?",
                        (min_act_date,),
                    ).fetchall()
                else:
                    w_rows = []
                for mr in w_rows:
                    md = dict(mr)
                    sid_key = str(md.get("strava_id") or "").strip()
                    if sid_key:
                        existing_by_sid[sid_key] = md
                    if sid_key.startswith(("mifit:", "mifit_")):
                        mifit_by_date.setdefault(str(md.get("date") or ""), []).append(md)
            except Exception as ex:
                logger.debug(f"[Strava] Preload existing workouts failed: {ex}")
                mifit_by_date = {}
                existing_by_sid = {}
        finally:
            conn.close()

        # Enrich missing calories/HR via Strava detail endpoint WITHOUT holding DB connection open
        prepared: List[Tuple[Dict[str, Any], str, str, str, str, str, int, float, float, float, float, Optional[Dict[str, Any]], Optional[Dict[str, Any]]]] = []
        detail_rate_limited = False
        for act in activities:
            sid = str(act.get("id") or "").strip()
            if not sid:
                continue
            date_iso, start_hhmm = _parse_strava_local_datetime(str(act.get("start_date_local") or act.get("start_date") or ""))
            sport_type = str(act.get("sport_type") or act.get("type") or "Workout").strip()
            name = str(act.get("name") or sport_type).strip()
            duration_sec = int(act.get("moving_time") or act.get("elapsed_time") or 0)
            distance_m = float(act.get("distance") or 0.0)
            avg_hr = float(act.get("average_heartrate") or 0.0)
            max_hr = float(act.get("max_heartrate") or 0.0)
            calories = float(act.get("calories") or 0.0)

            existing = existing_by_sid.get(sid)

            matched_mifit: Optional[Dict[str, Any]] = None
            if not existing and date_iso in mifit_by_date:
                s_min = _hhmm_to_minutes(start_hhmm)
                for cand in mifit_by_date[date_iso]:
                    c_min = _hhmm_to_minutes(str(cand.get("start_time") or ""))
                    if s_min is None or c_min is None or abs(s_min - c_min) > 10:
                        continue
                    ex_dur = int(cand.get("duration_sec") or 0)
                    tol = max(300.0, ex_dur * 0.25)
                    if abs(duration_sec - ex_dur) <= tol:
                        matched_mifit = cand
                        mifit_by_date[date_iso] = [c for c in mifit_by_date[date_iso] if c["id"] != matched_mifit["id"]]
                        break

            base_existing = existing or matched_mifit
            if base_existing and calories <= 0 and float(base_existing["calories"] or 0) > 0:
                calories = float(base_existing["calories"] or 0)
            if base_existing and avg_hr <= 0 and float(base_existing["avg_hr"] or 0) > 0:
                avg_hr = float(base_existing["avg_hr"] or 0)
            if base_existing and max_hr <= 0 and float(base_existing["max_hr"] or 0) > 0:
                max_hr = float(base_existing["max_hr"] or 0)
            if matched_mifit and distance_m <= 0 and float(matched_mifit["distance_m"] or 0) > 0:
                distance_m = float(matched_mifit["distance_m"] or 0)

            if enrich_details and not detail_rate_limited and calories <= 0 and detail_calls < max_detail_calls:
                try:
                    d_resp = client.get(
                        f"https://www.strava.com/api/v3/activities/{sid}",
                        headers={"Authorization": f"Bearer {token}"},
                    )
                    detail_calls += 1
                    if d_resp.status_code == 401:
                        new_tok, tok_err = get_strava_access_token(force_refresh=True)
                        if new_tok and not tok_err:
                            token = new_tok
                            d_resp = client.get(
                                f"https://www.strava.com/api/v3/activities/{sid}",
                                headers={"Authorization": f"Bearer {token}"},
                            )
                    if d_resp.status_code == 429:
                        detail_rate_limited = True
                        logger.warning("[Strava] Hit HTTP 429 rate limit during detail enrichment; stopping further detail calls")
                    elif d_resp.status_code == 200:
                        det = d_resp.json()
                        if isinstance(det, dict):
                            act = det
                            calories = float(det.get("calories") or calories or 0.0)
                            if avg_hr <= 0:
                                avg_hr = float(det.get("average_heartrate") or 0.0)
                            if max_hr <= 0:
                                max_hr = float(det.get("max_heartrate") or 0.0)
                except Exception as det_err:
                    logger.debug(f"[Strava] Detail enrich skipped for {sid}: {det_err}")

            if calories <= 0 and float(act.get("kilojoules") or 0) > 0:
                calories = round(float(act.get("kilojoules") or 0), 1)

            prepared.append((act, sid, date_iso, start_hhmm, sport_type, name, duration_sec, distance_m, calories, avg_hr, max_hr, existing, matched_mifit))

    batch_stmts: List[Tuple[str, Tuple[Any, ...]]] = []
    for act, sid, date_iso, start_hhmm, sport_type, name, duration_sec, distance_m, calories, avg_hr, max_hr, existing, matched_mifit in prepared:
        if existing:
            prev_source = str(existing["source"] or "strava")
            try:
                prev_raw = json.loads(str(existing["raw_json"] or "{}"))
                if isinstance(prev_raw, dict) and isinstance(prev_raw.get("mi_fitness"), dict):
                    act["mi_fitness"] = prev_raw["mi_fitness"]
                if isinstance(prev_raw, dict) and isinstance(prev_raw.get("mi_fitness_track"), list):
                    act["mi_fitness_track"] = prev_raw["mi_fitness_track"]
            except Exception:
                pass
            raw_str = json.dumps(act, ensure_ascii=False)
            keep_source = "strava+mi_fitness" if prev_source == "strava+mi_fitness" else "strava"
            batch_stmts.append((
                """
                UPDATE health_workouts
                SET date = ?, start_time = ?, sport_type = ?, name = ?,
                    duration_sec = ?, distance_m = ?, calories = ?, avg_hr = ?, max_hr = ?,
                    source = ?, raw_json = ?, updated_at = CURRENT_TIMESTAMP
                WHERE strava_id = ?
                """,
                (date_iso, start_hhmm, sport_type, name, duration_sec, distance_m, calories, avg_hr, max_hr, keep_source, raw_str, sid),
            ))
            updated += 1
        elif matched_mifit is not None:
            try:
                mf_raw = json.loads(str(matched_mifit.get("raw_json") or "{}"))
                if isinstance(mf_raw, dict):
                    if isinstance(mf_raw.get("mi_fitness_track"), list):
                        act["mi_fitness_track"] = mf_raw["mi_fitness_track"]
                    act["mi_fitness"] = mf_raw
            except Exception:
                pass
            raw_str = json.dumps(act, ensure_ascii=False)
            batch_stmts.append((
                """
                UPDATE health_workouts
                SET strava_id = ?, date = ?, start_time = ?, sport_type = ?, name = ?,
                    duration_sec = ?, distance_m = ?, calories = ?, avg_hr = ?, max_hr = ?,
                    source = 'strava+mi_fitness', raw_json = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (sid, date_iso, start_hhmm, sport_type, name, duration_sec, distance_m, calories, avg_hr, max_hr, raw_str, matched_mifit["id"]),
            ))
            updated += 1
        else:
            raw_str = json.dumps(act, ensure_ascii=False)
            batch_stmts.append((
                """
                INSERT INTO health_workouts
                (strava_id, date, start_time, sport_type, name, duration_sec, distance_m, calories, avg_hr, max_hr, source, raw_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'strava', ?)
                ON CONFLICT(strava_id) DO UPDATE SET
                    date = excluded.date,
                    start_time = excluded.start_time,
                    sport_type = excluded.sport_type,
                    name = excluded.name,
                    duration_sec = excluded.duration_sec,
                    distance_m = excluded.distance_m,
                    calories = CASE WHEN excluded.calories > 0 THEN excluded.calories ELSE health_workouts.calories END,
                    avg_hr = CASE WHEN excluded.avg_hr > 0 THEN excluded.avg_hr ELSE health_workouts.avg_hr END,
                    max_hr = CASE WHEN excluded.max_hr > 0 THEN excluded.max_hr ELSE health_workouts.max_hr END,
                    raw_json = excluded.raw_json,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (sid, date_iso, start_hhmm, sport_type, name, duration_sec, distance_m, calories, avg_hr, max_hr, raw_str),
            ))
            inserted += 1

    if batch_stmts:
        conn2 = get_db_connection()
        try:
            from app.core.sync_helpers import exec_chunked_batch
            exec_chunked_batch(conn2, batch_stmts, chunk_size=50)
        finally:
            conn2.close()

    # Persist sync cursor epoch for incremental future syncs
    try:
        conn_ep = get_db_connection()
        try:
            conn_ep.execute(
                "INSERT INTO settings (key, value) VALUES ('strava_last_sync_epoch', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (str(int(time.time())),),
            )
            conn_ep.commit()
        finally:
            conn_ep.close()
    except Exception:
        pass

    return {
        "status": "ok",
        "synced": len(activities),
        "inserted": inserted,
        "updated": updated,
        "detail_enriched": detail_calls,
    }


def _format_pace_label(avg_speed_mps: float) -> str:
    if avg_speed_mps <= 0.1:
        return ""
    sec_per_km = int(round(1000.0 / avg_speed_mps))
    mins = sec_per_km // 60
    secs = sec_per_km % 60
    return f"{mins}:{secs:02d} /km"


def _escape_like_strava(q: str) -> str:
    return (q or "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def get_workouts_summary(
    conn,
    limit: int = 200,
    days: int = 365,
    sport_type: str = "",
    source: str = "",
    q: str = "",
    offset: int = 0,
) -> Dict[str, Any]:
    today_vn = datetime.datetime.now(VN_TZ).date()
    since_iso = (today_vn - datetime.timedelta(days=max(1, int(days)))).isoformat()
    week_start = (today_vn - datetime.timedelta(days=6)).isoformat()
    month_start = (today_vn - datetime.timedelta(days=29)).isoformat()
    weeks_8_start = (today_vn - datetime.timedelta(days=55)).isoformat()

    eff_limit = max(1, min(300, int(limit)))
    eff_offset = max(0, int(offset or 0))
    where_parts = ["date >= ?"]
    where_params: List[Any] = [since_iso]
    st_clean = (sport_type or "").strip()
    if st_clean and st_clean.lower() != "all":
        where_parts.append("LOWER(sport_type) = LOWER(?)")
        where_params.append(st_clean)
    src_clean = (source or "").strip()
    if src_clean and src_clean.lower() != "all":
        where_parts.append("LOWER(source) LIKE ? ESCAPE '\\'")
        where_params.append(f"%{_escape_like_strava(src_clean)}%")
    q_clean = (q or "").strip()
    if q_clean:
        where_parts.append("(name LIKE ? ESCAPE '\\' OR sport_type LIKE ? ESCAPE '\\')")
        like_q = f"%{_escape_like_strava(q_clean)}%"
        where_params.extend([like_q, like_q])
    where_sql = " AND ".join(where_parts)

    tot_row = conn.execute(f"SELECT COUNT(*) FROM health_workouts WHERE {where_sql}", tuple(where_params)).fetchone()
    total_count = int(tot_row[0] or 0) if tot_row else 0

    rows = conn.execute(
        f"""
        SELECT id, strava_id, date, start_time, sport_type, name,
               duration_sec, distance_m, calories, avg_hr, max_hr, source, raw_json
        FROM health_workouts
        WHERE {where_sql}
        ORDER BY date DESC, start_time DESC
        LIMIT ? OFFSET ?
        """,
        tuple(where_params) + (eff_limit, eff_offset),
    ).fetchall()

    workouts: List[Dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        raw_obj: Dict[str, Any] = {}
        try:
            parsed_raw = json.loads(str(d.pop("raw_json", "") or "{}"))
            if isinstance(parsed_raw, dict):
                raw_obj = parsed_raw
        except Exception:
            raw_obj = {}

        dur = int(d.get("duration_sec") or 0)
        elapsed_sec = int(raw_obj.get("elapsed_time") or dur or 0)
        dist_m = float(d.get("distance_m") or 0.0)
        avg_spd = float(raw_obj.get("average_speed") or 0.0)
        max_spd = float(raw_obj.get("max_speed") or 0.0)
        if avg_spd <= 0 and dur > 0 and dist_m > 0:
            avg_spd = dist_m / float(dur)

        map_obj = raw_obj.get("map") if isinstance(raw_obj.get("map"), dict) else {}
        summary_poly = str(map_obj.get("summary_polyline") or map_obj.get("polyline") or "").strip()
        start_ll = raw_obj.get("start_latlng") if isinstance(raw_obj.get("start_latlng"), list) else []
        end_ll = raw_obj.get("end_latlng") if isinstance(raw_obj.get("end_latlng"), list) else []

        d["duration_label"] = format_duration_short(dur)
        d["duration_min"] = int(round(dur / 60.0)) if dur > 0 else 0
        d["elapsed_sec"] = elapsed_sec
        d["elapsed_label"] = format_duration_short(elapsed_sec)
        d["distance_km"] = round(dist_m / 1000.0, 2) if dist_m > 0 else 0.0
        d["calories"] = int(round(float(d.get("calories") or 0)))
        d["avg_hr"] = int(round(float(d.get("avg_hr") or 0)))
        d["max_hr"] = int(round(float(d.get("max_hr") or 0)))
        d["has_heartrate"] = bool(raw_obj.get("has_heartrate") or d["avg_hr"] > 0 or d["max_hr"] > 0)
        d["average_speed"] = round(avg_spd, 2)
        d["max_speed"] = round(max_spd, 2)
        d["avg_speed_kmh"] = round(avg_spd * 3.6, 1) if avg_spd > 0 else 0.0
        d["max_speed_kmh"] = round(max_spd * 3.6, 1) if max_spd > 0 else 0.0
        d["pace_label"] = _format_pace_label(avg_spd) if dist_m > 0 else ""
        d["total_elevation_gain"] = round(float(raw_obj.get("total_elevation_gain") or 0.0), 1)
        d["elev_high"] = round(float(raw_obj.get("elev_high") or 0.0), 1) if raw_obj.get("elev_high") is not None else None
        d["elev_low"] = round(float(raw_obj.get("elev_low") or 0.0), 1) if raw_obj.get("elev_low") is not None else None
        mf_track = raw_obj.get("mi_fitness_track") if isinstance(raw_obj.get("mi_fitness_track"), list) else []
        if len(mf_track) >= 2:
            if len(start_ll) < 2:
                start_ll = mf_track[0]
            if len(end_ll) < 2:
                end_ll = mf_track[-1]
        d["start_latlng"] = start_ll[:2] if len(start_ll) >= 2 else []
        d["end_latlng"] = end_ll[:2] if len(end_ll) >= 2 else []
        d["summary_polyline"] = summary_poly
        d["mi_fitness_track"] = mf_track
        d["map_source"] = "mi_fitness" if len(mf_track) >= 2 else ("strava" if summary_poly else "")
        d["trainer"] = bool(raw_obj.get("trainer"))
        d["device_name"] = str(raw_obj.get("device_name") or "").strip()
        sid_str = str(d.get("strava_id") or "")
        d["strava_url"] = f"https://www.strava.com/activities/{sid_str}" if (sid_str and not sid_str.startswith(("mifit_", "mifit:"))) else ""

        mf_obj = raw_obj.get("mi_fitness") if isinstance(raw_obj.get("mi_fitness"), dict) else (
            raw_obj if (str(d.get("source") or "") == "mi_fitness" or sid_str.startswith(("mifit_", "mifit:"))) else {}
        )
        d["min_hr"] = int(round(float(mf_obj.get("min_hrm") or 0))) if mf_obj else 0
        zones = {
            "warm_up": int(mf_obj.get("hrm_warm_up_duration") or 0),
            "fat_burning": int(mf_obj.get("hrm_fat_burning_duration") or 0),
            "aerobic": int(mf_obj.get("hrm_aerobic_duration") or 0),
            "anaerobic": int(mf_obj.get("hrm_anaerobic_duration") or 0),
            "extreme": int(mf_obj.get("hrm_extreme_duration") or 0),
        } if mf_obj else {}
        d["hr_zones"] = zones if sum(zones.values()) > 0 else None
        d["train_effect"] = round(float(mf_obj.get("train_effect") or 0.0), 1) if mf_obj.get("train_effect") else 0.0
        d["train_load"] = int(round(float(mf_obj.get("train_load") or 0))) if mf_obj.get("train_load") else 0
        d["recover_time_hr"] = int(round(float(mf_obj.get("recover_time") or 0))) if mf_obj.get("recover_time") else 0
        d["vitality"] = int(round(float(mf_obj.get("vitality") or 0))) if mf_obj.get("vitality") else 0
        d["total_calories"] = int(round(float(mf_obj.get("total_cal") or 0))) if mf_obj.get("total_cal") else 0
        d["steps"] = int(round(float(mf_obj.get("steps") or 0))) if mf_obj.get("steps") else 0
        workouts.append(d)

    agg_rows = conn.execute(
        """
        SELECT date, sport_type, duration_sec, distance_m, calories, raw_json
        FROM health_workouts
        WHERE date >= ?
        """,
        (weeks_8_start,),
    ).fetchall()

    def _agg(since_d: str) -> Dict[str, Any]:
        sub = [dict(x) for x in agg_rows if str(x["date"] or "") >= since_d]
        tot_sec = sum(int(x.get("duration_sec") or 0) for x in sub)
        tot_dist = sum(float(x.get("distance_m") or 0.0) for x in sub)
        tot_cal = sum(float(x.get("calories") or 0.0) for x in sub)
        return {
            "count": len(sub),
            "duration_sec": tot_sec,
            "duration_label": format_duration_short(tot_sec),
            "distance_km": round(tot_dist / 1000.0, 2),
            "calories": int(round(tot_cal)),
        }

    # Per-sport breakdown over last 30 days
    sport_buckets: Dict[str, Dict[str, Any]] = {}
    weekly_buckets: Dict[str, Dict[str, Any]] = {}
    for x in agg_rows:
        d_str = str(x["date"] or "")[:10]
        sp = str(x["sport_type"] or "Workout").strip() or "Workout"
        dur_s = int(x["duration_sec"] or 0)
        dist_m = float(x["distance_m"] or 0.0)
        cal_v = float(x["calories"] or 0.0)
        t_load = 0
        try:
            rj = json.loads(str(x["raw_json"] or "{}"))
            if isinstance(rj, dict):
                mf = rj.get("mi_fitness") if isinstance(rj.get("mi_fitness"), dict) else rj
                t_load = int(round(float(mf.get("train_load") or 0))) if isinstance(mf, dict) else 0
        except Exception:
            t_load = 0
        if d_str >= month_start:
            sb = sport_buckets.setdefault(sp, {"sport_type": sp, "count": 0, "duration_sec": 0, "distance_m": 0.0, "calories": 0.0})
            sb["count"] += 1
            sb["duration_sec"] += dur_s
            sb["distance_m"] += dist_m
            sb["calories"] += cal_v
        try:
            iso_y, iso_w, _ = datetime.date.fromisoformat(d_str).isocalendar()
            wk_key = f"{iso_y}-W{iso_w:02d}"
            wb = weekly_buckets.setdefault(wk_key, {"week": wk_key, "count": 0, "duration_sec": 0, "distance_m": 0.0, "calories": 0.0, "train_load": 0})
            wb["count"] += 1
            wb["duration_sec"] += dur_s
            wb["distance_m"] += dist_m
            wb["calories"] += cal_v
            wb["train_load"] += t_load
        except Exception:
            pass

    by_sport_30d = sorted(
        [
            {
                "sport_type": v["sport_type"],
                "count": v["count"],
                "duration_min": int(round(v["duration_sec"] / 60.0)),
                "distance_km": round(v["distance_m"] / 1000.0, 2),
                "calories": int(round(v["calories"])),
            }
            for v in sport_buckets.values()
        ],
        key=lambda item: (-item["count"], -item["duration_min"]),
    )
    weekly_load = [
        {
            "week": v["week"],
            "count": v["count"],
            "duration_min": int(round(v["duration_sec"] / 60.0)),
            "distance_km": round(v["distance_m"] / 1000.0, 2),
            "calories": int(round(v["calories"])),
            "train_load": v["train_load"],
        }
        for _, v in sorted(weekly_buckets.items())[-8:]
    ]

    return {
        "configured": is_strava_configured(),
        "total_count": total_count,
        "offset": eff_offset,
        "limit": eff_limit,
        "workouts": workouts,
        "week_summary": _agg(week_start),
        "month_summary": _agg(month_start),
        "by_sport_30d": by_sport_30d,
        "weekly_load": weekly_load,
    }


def _format_stream_time(sec: int) -> str:
    s = max(0, int(sec or 0))
    h = s // 3600
    m = (s % 3600) // 60
    rem = s % 60
    if h > 0:
        return f"{h}:{m:02d}:{rem:02d}"
    return f"{m}:{rem:02d}"


def _compute_km_splits(time_arr: List[Any], dist_arr: List[Any]) -> List[Dict[str, Any]]:
    n = min(len(time_arr), len(dist_arr))
    if n < 2:
        return []
    total_dist = float(dist_arr[n - 1] or 0)
    if total_dist < 500.0:
        return []

    splits: List[Dict[str, Any]] = []
    target_km = 1
    prev_t = float(time_arr[0] or 0)
    prev_d = float(dist_arr[0] or 0)

    for i in range(1, n):
        d = float(dist_arr[i] or 0)
        t = float(time_arr[i] or 0)
        if d >= target_km * 1000.0:
            seg_d = max(1.0, d - prev_d)
            seg_t = max(1.0, t - prev_t)
            spd = seg_d / seg_t
            splits.append({
                "km": target_km,
                "label": f"KM {target_km}",
                "distance_m": round(seg_d),
                "time_sec": int(round(seg_t)),
                "pace_label": _format_pace_label(spd),
                "avg_speed_kmh": round(spd * 3.6, 1),
            })
            prev_t = t
            prev_d = d
            target_km = max(target_km + 1, int(d // 1000.0) + 1)

    rem_d = float(dist_arr[n - 1] or 0) - prev_d
    rem_t = float(time_arr[n - 1] or 0) - prev_t
    if rem_d >= 150.0 and rem_t > 0:
        spd = rem_d / rem_t
        splits.append({
            "km": target_km,
            "label": f"{rem_d / 1000.0:.2f} km",
            "distance_m": round(rem_d),
            "time_sec": int(round(rem_t)),
            "pace_label": _format_pace_label(spd),
            "avg_speed_kmh": round(spd * 3.6, 1),
        })
    return splits[:30]


def _compute_hr_zones_from_stream(t_raw: List[Any], hr_raw: List[Any], max_hr_ref: float = 195.0) -> Optional[Dict[str, int]]:
    n = min(len(t_raw), len(hr_raw))
    if n < 2:
        return None
    obs_max = max((float(x or 0) for x in hr_raw), default=0.0)
    mhr = max(170.0, max_hr_ref, obs_max)
    zones = {"warm_up": 0, "fat_burning": 0, "aerobic": 0, "anaerobic": 0, "extreme": 0}
    for i in range(1, n):
        dt = max(0, min(60, int(round(float(t_raw[i] or 0) - float(t_raw[i - 1] or 0)))))
        hr = float(hr_raw[i] or 0)
        if dt <= 0 or hr <= 0:
            continue
        pct = hr / mhr
        if pct < 0.60:
            zones["warm_up"] += dt
        elif pct < 0.70:
            zones["fat_burning"] += dt
        elif pct < 0.80:
            zones["aerobic"] += dt
        elif pct < 0.90:
            zones["anaerobic"] += dt
        else:
            zones["extreme"] += dt
    return zones if sum(zones.values()) > 0 else None


def get_or_fetch_workout_streams(strava_id: str) -> Dict[str, Any]:
    sid = str(strava_id or "").strip()
    if not sid or not sid.isdigit():
        return {"available": False, "time_labels": [], "speed_kmh": [], "altitude": [], "heartrate": [], "cadence": [], "splits_km": [], "hr_zones": None}

    conn = get_db_connection()
    try:
        row = conn.execute("SELECT streams_json FROM health_workouts WHERE strava_id = ?", (sid,)).fetchone()
        if row and str(row["streams_json"] or "").strip():
            try:
                cached = decompress_json_blob(str(row["streams_json"]))
                if isinstance(cached, dict) and "available" in cached:
                    return cached
            except Exception:
                pass
    except Exception:
        pass
    finally:
        conn.close()

    if not is_strava_configured():
        return {"available": False, "time_labels": [], "speed_kmh": [], "altitude": [], "heartrate": [], "cadence": [], "splits_km": []}

    token, err = get_strava_access_token(force_refresh=False)
    if err or not token:
        return {"available": False, "time_labels": [], "speed_kmh": [], "altitude": [], "heartrate": [], "cadence": [], "splits_km": []}

    raw_streams: Dict[str, Any] = {}
    should_persist = False
    try:
        with httpx.Client(timeout=15.0) as client:
            resp = client.get(
                f"https://www.strava.com/api/v3/activities/{sid}/streams",
                params={"keys": "time,distance,velocity_smooth,altitude,heartrate,cadence", "key_by_type": "true"},
                headers={"Authorization": f"Bearer {token}"},
            )
            if resp.status_code == 401:
                token, err = get_strava_access_token(force_refresh=True)
                if token and not err:
                    resp = client.get(
                        f"https://www.strava.com/api/v3/activities/{sid}/streams",
                        params={"keys": "time,distance,velocity_smooth,altitude,heartrate,cadence", "key_by_type": "true"},
                        headers={"Authorization": f"Bearer {token}"},
                    )
            if resp.status_code == 200:
                parsed = resp.json()
                if isinstance(parsed, dict):
                    raw_streams = parsed
                    should_persist = True
            elif resp.status_code == 404:
                should_persist = True
            else:
                logger.warning(f"[Strava] Transient streams fetch error ({resp.status_code}) for {sid}; skipping cache write")
    except Exception as exc:
        logger.debug(f"[Strava] Streams fetch skipped for {sid}: {exc}")

    def _data_list(key: str) -> List[Any]:
        obj = raw_streams.get(key)
        return list(obj.get("data") or []) if isinstance(obj, dict) else []

    t_raw = _data_list("time")
    d_raw = _data_list("distance")
    v_raw = _data_list("velocity_smooth")
    a_raw = _data_list("altitude")
    hr_raw = _data_list("heartrate")
    cad_raw = _data_list("cadence")

    splits_km = _compute_km_splits(t_raw, d_raw)
    hr_zones = _compute_hr_zones_from_stream(t_raw, hr_raw) if (t_raw and hr_raw) else None
    n_pts = len(t_raw) or len(v_raw) or len(a_raw) or len(hr_raw)
    if n_pts == 0:
        out = {"available": False, "time_labels": [], "speed_kmh": [], "altitude": [], "heartrate": [], "cadence": [], "splits_km": splits_km, "hr_zones": hr_zones}
    else:
        max_pts = 90
        if n_pts <= max_pts:
            idxs = list(range(n_pts))
        else:
            step = (n_pts - 1) / float(max_pts - 1)
            idxs = [min(n_pts - 1, int(round(i * step))) for i in range(max_pts)]

        time_labels = [_format_stream_time(int(t_raw[i])) if i < len(t_raw) else str(i) for i in idxs]
        speed_kmh = [round(max(0.0, float(v_raw[i] or 0.0)) * 3.6, 1) for i in idxs] if v_raw else []
        altitude = [round(float(a_raw[i] or 0.0), 1) for i in idxs] if a_raw else []
        heartrate = [int(round(float(hr_raw[i] or 0.0))) for i in idxs] if hr_raw else []
        cadence = [int(round(float(cad_raw[i] or 0.0))) for i in idxs] if cad_raw else []

        has_nonzero_spd = any(x > 0.2 for x in speed_kmh)
        if not has_nonzero_spd:
            speed_kmh = []
        avail = bool(speed_kmh or altitude or heartrate or cadence or splits_km)
        out = {
            "available": avail,
            "time_labels": time_labels,
            "speed_kmh": speed_kmh,
            "altitude": altitude,
            "heartrate": heartrate,
            "cadence": cadence,
            "splits_km": splits_km,
            "hr_zones": hr_zones,
        }

    if should_persist:
        conn2 = get_db_connection()
        try:
            conn2.execute(
                "UPDATE health_workouts SET streams_json = ? WHERE strava_id = ?",
                (compress_json_blob(out), sid),
            )
            conn2.commit()
        except Exception:
            pass
        finally:
            conn2.close()

    return out
