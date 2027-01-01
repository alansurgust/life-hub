from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

logger = logging.getLogger("life_hub.sync_helpers")

EXTRA_SYNC_TABLES: Tuple[str, ...] = (
    "health_workouts",
    "commute_sessions",
    "commute_samples",
    "commute_stops",
    "telegram_reminders",
    "statements",
)


def is_secret_setting_key(key: str) -> bool:
    """Return True if a settings key stores a credential/secret that must be masked in API responses."""
    kl = (key or "").strip().lower()
    if not kl:
        return False
    if kl == "app_pin":
        return True
    return kl.endswith(("_key", "_apikey", "_token", "_secret", "_webhook_url", "_password", "_passwd", "_credentials"))


def exec_chunked_batch(
    conn: Any,
    statements: Sequence[Tuple[str, Iterable[Any]]],
    chunk_size: int = 75,
) -> int:
    """Execute write statements atomically in bounded chunks using execute_transaction when available."""
    if not statements:
        return 0
    total = 0
    if hasattr(conn, "execute_transaction"):
        for i in range(0, len(statements), chunk_size):
            chunk = statements[i:i + chunk_size]
            conn.execute_transaction(chunk)
            total += len(chunk)
        return total
    if hasattr(conn, "execute_batch"):
        for i in range(0, len(statements), chunk_size):
            chunk = statements[i:i + chunk_size]
            conn.execute_batch(chunk, atomic=True)
            total += len(chunk)
        return total

    c = conn.cursor()
    started_tx = False
    if not getattr(conn, "in_transaction", False):
        c.execute("BEGIN IMMEDIATE")
        started_tx = True
    try:
        for sql, params in statements:
            c.execute(sql, tuple(params))
            total += 1
        if started_tx:
            conn.commit()
    except Exception:
        if started_tx:
            try:
                conn.rollback()
            except Exception:
                pass
        raise
    return total


def export_extra_sync_tables(
    cursor: Any,
    since: Optional[str] = None,
    ts_norm_fn: Optional[Callable[[Any], str]] = None,
) -> Dict[str, List[Dict[str, Any]]]:
    """Export the 6 extended domain tables for full or delta (`since`) backup & sync."""
    out: Dict[str, List[Dict[str, Any]]] = {}
    since_cmp = ts_norm_fn(since) if (since and ts_norm_fn) else (since or "")
    for tbl in EXTRA_SYNC_TABLES:
        try:
            if tbl == "commute_samples":
                try:
                    cursor.execute(
                        """
                        SELECT csmp.*, cs.date AS session_date, cs.direction AS session_direction, cs.board_tst AS session_board_tst
                        FROM commute_samples csmp
                        LEFT JOIN commute_sessions cs ON csmp.session_id = cs.id
                        """
                    )
                except Exception:
                    cursor.execute("SELECT * FROM commute_samples")
            else:
                cursor.execute(f"SELECT * FROM {tbl}")
            rows = [dict(r) for r in cursor.fetchall()]
            if since_cmp:
                filtered: List[Dict[str, Any]] = []
                for row in rows:
                    raw_ts = row.get("updated_at") or row.get("created_at") or row.get("date")
                    cmp_val = ts_norm_fn(raw_ts) if (raw_ts and ts_norm_fn) else str(raw_ts or "")
                    if not raw_ts or (cmp_val and cmp_val >= since_cmp):
                        filtered.append(row)
                rows = filtered
            out[tbl] = rows
        except Exception as exc:
            logger.debug(f"[SyncExport] Skipped table {tbl}: {exc}")
            out[tbl] = []
    return out


def import_extra_sync_tables(conn: Any, payload: Dict[str, Any]) -> int:
    """Idempotently import the 6 extended tables using chunked batch writes."""
    c = conn.cursor()
    stmts: List[Tuple[str, Tuple[Any, ...]]] = []

    # 1. health_workouts (UNIQUE strava_id)
    for w in payload.get("health_workouts", []) or []:
        sid = str(w.get("strava_id") or "").strip()
        if not sid or not w.get("date"):
            continue
        stmts.append((
            """
            INSERT INTO health_workouts (
                strava_id, date, start_time, sport_type, name, duration_sec,
                distance_m, calories, avg_hr, max_hr, source, raw_json, streams_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, COALESCE(?, CURRENT_TIMESTAMP))
            ON CONFLICT(strava_id) DO UPDATE SET
                date = excluded.date,
                start_time = excluded.start_time,
                sport_type = excluded.sport_type,
                name = excluded.name,
                duration_sec = excluded.duration_sec,
                distance_m = excluded.distance_m,
                calories = excluded.calories,
                avg_hr = excluded.avg_hr,
                max_hr = excluded.max_hr,
                streams_json = CASE WHEN COALESCE(excluded.streams_json, '') != '' THEN excluded.streams_json ELSE health_workouts.streams_json END,
                updated_at = excluded.updated_at
            WHERE COALESCE(excluded.updated_at, '') >= COALESCE(health_workouts.updated_at, '')
            """,
            (
                sid,
                str(w.get("date") or ""),
                str(w.get("start_time") or ""),
                str(w.get("sport_type") or "Workout"),
                str(w.get("name") or ""),
                int(w.get("duration_sec") or 0),
                float(w.get("distance_m") or 0),
                float(w.get("calories") or 0),
                float(w.get("avg_hr") or 0),
                float(w.get("max_hr") or 0),
                str(w.get("source") or "strava"),
                str(w.get("raw_json") or "{}"),
                str(w.get("streams_json") or ""),
                w.get("updated_at"),
            ),
        ))

    # 2. commute_stops (UNIQUE(direction, stop_type))
    for st in payload.get("commute_stops", []) or []:
        direction = str(st.get("direction") or "").strip()
        stop_type = str(st.get("stop_type") or "").strip()
        if not direction or not stop_type:
            continue
        stmts.append((
            """
            INSERT INTO commute_stops (
                direction, stop_type, name, lat, lon, sample_count, avg_walk_m, avg_walk_min, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, COALESCE(?, CURRENT_TIMESTAMP))
            ON CONFLICT(direction, stop_type) DO UPDATE SET
                name = excluded.name,
                lat = excluded.lat,
                lon = excluded.lon,
                sample_count = MAX(commute_stops.sample_count, excluded.sample_count),
                avg_walk_m = excluded.avg_walk_m,
                avg_walk_min = excluded.avg_walk_min,
                updated_at = excluded.updated_at
            """,
            (
                direction,
                stop_type,
                str(st.get("name") or ""),
                float(st.get("lat") or 0),
                float(st.get("lon") or 0),
                int(st.get("sample_count") or 1),
                float(st.get("avg_walk_m") or 0),
                float(st.get("avg_walk_min") or 0),
                st.get("updated_at"),
            ),
        ))

    # 3. commute_sessions (dedup by natural key: date + direction + board_tst)
    session_key_by_src_id: Dict[int, Tuple[str, str, int]] = {}
    existing_session_id_by_key: Dict[Tuple[str, str, int], int] = {}
    try:
        for r in c.execute("SELECT id, date, direction, board_tst FROM commute_sessions").fetchall():
            nkey = (str(r[1] or ""), str(r[2] or ""), int(r[3] or 0))
            if nkey[0] and nkey[1]:
                existing_session_id_by_key[nkey] = int(r[0])
    except Exception:
        pass
    session_stmts: List[Tuple[str, Tuple[Any, ...]]] = []
    for cs in payload.get("commute_sessions", []) or []:
        key = (str(cs.get("date") or ""), str(cs.get("direction") or ""), int(cs.get("board_tst") or 0))
        if cs.get("id") is not None and key[0] and key[1]:
            try:
                session_key_by_src_id[int(cs.get("id"))] = key
            except (TypeError, ValueError):
                pass
        if not key[0] or not key[1] or key in existing_session_id_by_key:
            continue
        existing_session_id_by_key[key] = -1
        session_stmts.append((
            """
            INSERT INTO commute_sessions (
                date, direction, status, board_time, board_tst, board_lat, board_lon, board_place,
                alight_time, alight_tst, alight_lat, alight_lon, alight_place,
                arrive_time, arrive_tst, arrive_lat, arrive_lon, arrive_place,
                bus_duration_min, bus_distance_km, bus_avg_speed_kmh, jam_minutes,
                traffic_level, traffic_delay_min, traffic_summary,
                walk_duration_min, walk_distance_m, walk_avg_speed_kmh,
                total_duration_min, day_of_week, hour_slot, sample_count, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                key[0], key[1], str(cs.get("status") or "completed"),
                str(cs.get("board_time") or ""), key[2], float(cs.get("board_lat") or 0), float(cs.get("board_lon") or 0), str(cs.get("board_place") or ""),
                str(cs.get("alight_time") or ""), int(cs.get("alight_tst") or 0), float(cs.get("alight_lat") or 0), float(cs.get("alight_lon") or 0), str(cs.get("alight_place") or ""),
                str(cs.get("arrive_time") or ""), int(cs.get("arrive_tst") or 0), float(cs.get("arrive_lat") or 0), float(cs.get("arrive_lon") or 0), str(cs.get("arrive_place") or ""),
                float(cs.get("bus_duration_min") or 0), float(cs.get("bus_distance_km") or 0), float(cs.get("bus_avg_speed_kmh") or 0), float(cs.get("jam_minutes") or 0),
                str(cs.get("traffic_level") or "unknown"), float(cs.get("traffic_delay_min") or 0), str(cs.get("traffic_summary") or ""),
                float(cs.get("walk_duration_min") or 0), float(cs.get("walk_distance_m") or 0), float(cs.get("walk_avg_speed_kmh") or 0),
                float(cs.get("total_duration_min") or 0), int(cs.get("day_of_week") or 0), str(cs.get("hour_slot") or ""), int(cs.get("sample_count") or 0), str(cs.get("notes") or ""),
            ),
        ))
    inserted_sessions = 0
    if session_stmts:
        inserted_sessions = exec_chunked_batch(conn, session_stmts, chunk_size=75)
        try:
            for r in c.execute("SELECT id, date, direction, board_tst FROM commute_sessions").fetchall():
                nkey = (str(r[1] or ""), str(r[2] or ""), int(r[3] or 0))
                if nkey[0] and nkey[1]:
                    existing_session_id_by_key[nkey] = int(r[0])
        except Exception:
            pass

    # 4. commute_samples (resolve target session_id via natural parent key, dedup by session_id + tst)
    existing_samples = set()
    try:
        for r in c.execute("SELECT session_id, tst FROM commute_samples").fetchall():
            existing_samples.add((int(r[0] or 0), int(r[1] or 0)))
    except Exception:
        pass
    for smp in payload.get("commute_samples", []) or []:
        s_date = str(smp.get("session_date") or "")
        s_dir = str(smp.get("session_direction") or "")
        s_btst = smp.get("session_board_tst")
        if s_date and s_dir and s_btst is not None:
            parent_key = (s_date, s_dir, int(s_btst or 0))
        else:
            src_sid = int(smp.get("session_id") or 0)
            parent_key = session_key_by_src_id.get(src_sid)
        target_sid = existing_session_id_by_key.get(parent_key, -1) if parent_key else -1
        if target_sid <= 0:
            continue
        s_key = (target_sid, int(smp.get("tst") or 0))
        if not s_key[0] or not s_key[1] or s_key in existing_samples:
            continue
        existing_samples.add(s_key)
        stmts.append((
            """
            INSERT INTO commute_samples (
                session_id, phase, tst, time, lat, lon, vel_kmh, acc,
                dist_to_dest_m, traffic_level, traffic_delay_min, map_eta_min, road_name
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                s_key[0], str(smp.get("phase") or "on_bus"), s_key[1], str(smp.get("time") or ""),
                float(smp.get("lat") or 0), float(smp.get("lon") or 0), float(smp.get("vel_kmh") or 0), int(smp.get("acc") or 0),
                float(smp.get("dist_to_dest_m") or 0), str(smp.get("traffic_level") or "clear"),
                float(smp.get("traffic_delay_min") or 0), float(smp.get("map_eta_min") or 0), str(smp.get("road_name") or ""),
            ),
        ))

    # 5. telegram_reminders (dedup by chat_id + remind_at_tst + content, and propagate status updates)
    existing_rems: Dict[Tuple[str, int, str], str] = {}
    try:
        for r in c.execute("SELECT chat_id, remind_at_tst, content, status FROM telegram_reminders").fetchall():
            existing_rems[(str(r[0] or ""), int(r[1] or 0), str(r[2] or ""))] = str(r[3] or "pending")
    except Exception:
        pass
    for rem in payload.get("telegram_reminders", []) or []:
        r_key = (str(rem.get("chat_id") or ""), int(rem.get("remind_at_tst") or 0), str(rem.get("content") or ""))
        if not r_key[0] or not r_key[1] or not r_key[2]:
            continue
        rem_status = str(rem.get("status") or "pending")
        if r_key in existing_rems:
            if existing_rems[r_key] != rem_status and rem_status in ("sent", "cancelled"):
                existing_rems[r_key] = rem_status
                stmts.append((
                    "UPDATE telegram_reminders SET status = ? WHERE chat_id = ? AND remind_at_tst = ? AND content = ?",
                    (rem_status, r_key[0], r_key[1], r_key[2]),
                ))
            continue
        existing_rems[r_key] = rem_status
        stmts.append((
            """
            INSERT INTO telegram_reminders (chat_id, content, remind_at_tst, remind_time_str, status)
            VALUES (?, ?, ?, ?, ?)
            """,
            (r_key[0], r_key[2], r_key[1], str(rem.get("remind_time_str") or ""), rem_status),
        ))

    # 6. statements (dedup by filename + statement_month + total_in + total_out)
    existing_stmts = set()
    try:
        for r in c.execute("SELECT filename, statement_month, total_in, total_out FROM statements").fetchall():
            existing_stmts.add((str(r[0] or ""), str(r[1] or ""), round(float(r[2] or 0), 2), round(float(r[3] or 0), 2)))
    except Exception:
        pass
    for st in payload.get("statements", []) or []:
        st_key = (
            str(st.get("filename") or ""),
            str(st.get("statement_month") or ""),
            round(float(st.get("total_in") or 0), 2),
            round(float(st.get("total_out") or 0), 2),
        )
        if not st_key[0] or not st_key[1] or st_key in existing_stmts:
            continue
        existing_stmts.add(st_key)
        stmts.append((
            """
            INSERT INTO statements (filename, bank_name, statement_month, total_in, total_out, transaction_count)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                st_key[0],
                str(st.get("bank_name") or "Ngân hàng"),
                st_key[1],
                float(st.get("total_in") or 0),
                float(st.get("total_out") or 0),
                int(st.get("transaction_count") or 0),
            ),
        ))

    written = exec_chunked_batch(conn, stmts, chunk_size=75) if stmts else 0
    return inserted_sessions + written


def import_v3_sync_tables(conn: Any, payload: Dict[str, Any]) -> int:
    """Idempotently sync v3.0 accounts, savings_goals, and focus_sessions (safe on minimal schemas)."""
    c = conn.cursor()
    stmts: List[Tuple[str, Tuple[Any, ...]]] = []

    # 1. accounts (UNIQUE name)
    accounts = payload.get("accounts") or []
    if accounts:
        try:
            existing_acc = {
                str(r[0]): str(r[1] or "")
                for r in c.execute("SELECT name, COALESCE(updated_at, '') FROM accounts").fetchall()
            }
            for acc in accounts:
                name = str(acc.get("name") or "").strip()
                if not name:
                    continue
                rem_up = str(acc.get("updated_at") or "")
                if name in existing_acc and existing_acc[name] and rem_up and rem_up <= existing_acc[name]:
                    continue
                stmts.append((
                    """
                    INSERT INTO accounts (name, type, currency, balance, is_default, updated_at)
                    VALUES (?, ?, ?, ?, ?, COALESCE(?, CURRENT_TIMESTAMP))
                    ON CONFLICT(name) DO UPDATE SET
                        type = excluded.type,
                        currency = excluded.currency,
                        balance = excluded.balance,
                        is_default = excluded.is_default,
                        updated_at = excluded.updated_at
                    """,
                    (
                        name,
                        str(acc.get("type") or "bank"),
                        str(acc.get("currency") or "VND"),
                        float(acc.get("balance") or 0),
                        1 if acc.get("is_default") else 0,
                        acc.get("updated_at"),
                    ),
                ))
        except Exception:
            pass

    # 2. savings_goals (dedup by name + created_at)
    goals = payload.get("savings_goals") or []
    if goals:
        try:
            existing_goals = {
                str(r[0]): str(r[1] or "")
                for r in c.execute("SELECT name, COALESCE(updated_at, '') FROM savings_goals").fetchall()
            }
            for g in goals:
                name = str(g.get("name") or "").strip()
                if not name:
                    continue
                rem_up = str(g.get("updated_at") or "")
                if name in existing_goals:
                    if existing_goals[name] and rem_up and rem_up <= existing_goals[name]:
                        continue
                    stmts.append((
                        """
                        UPDATE savings_goals
                        SET target_amount = ?, current_amount = ?, deadline = ?, status = ?, updated_at = COALESCE(?, CURRENT_TIMESTAMP)
                        WHERE name = ?
                        """,
                        (
                            float(g.get("target_amount") or 0),
                            float(g.get("current_amount") or 0),
                            str(g.get("deadline") or ""),
                            str(g.get("status") or "active"),
                            g.get("updated_at"),
                            name,
                        ),
                    ))
                else:
                    existing_goals[name] = rem_up
                    stmts.append((
                        """
                        INSERT INTO savings_goals (name, target_amount, current_amount, deadline, account_id, status, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, COALESCE(?, CURRENT_TIMESTAMP))
                        """,
                        (
                            name,
                            float(g.get("target_amount") or 0),
                            float(g.get("current_amount") or 0),
                            str(g.get("deadline") or ""),
                            g.get("account_id"),
                            str(g.get("status") or "active"),
                            g.get("updated_at"),
                        ),
                    ))
        except Exception:
            pass

    # 3. focus_sessions (dedup by started_at + duration_minutes + mode)
    focus = payload.get("focus_sessions") or []
    if focus:
        try:
            existing_focus = {
                (str(r[0] or ""), int(r[1] or 0), str(r[2] or ""))
                for r in c.execute("SELECT started_at, duration_minutes, mode FROM focus_sessions").fetchall()
            }
            for fs in focus:
                fkey = (str(fs.get("started_at") or ""), int(fs.get("duration_minutes") or 25), str(fs.get("mode") or "focus"))
                if not fkey[0] or fkey in existing_focus:
                    continue
                existing_focus.add(fkey)
                stmts.append((
                    """
                    INSERT INTO focus_sessions (todo_id, duration_minutes, mode, status, started_at, ended_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        fs.get("todo_id"),
                        fkey[1],
                        fkey[2],
                        str(fs.get("status") or "completed"),
                        fkey[0],
                        str(fs.get("ended_at") or fkey[0]),
                    ),
                ))
        except Exception:
            pass

    if not stmts:
        return 0
    return exec_chunked_batch(conn, stmts, chunk_size=75)
