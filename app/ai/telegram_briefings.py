import asyncio
import calendar
import datetime
import json
import logging
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from app.database import get_db_connection
from app.ai.llm_client import call_openrouter_json_async

VN_TZ = datetime.timezone(datetime.timedelta(hours=7))
logger = logging.getLogger("life_hub.telegram_briefings")


def _parse_event_start_dt(start_str: str) -> Optional[datetime.datetime]:
    s = (start_str or "").strip()
    if not s:
        return None
    try:
        if "T" in s:
            dt = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
            return dt.astimezone(VN_TZ) if dt.tzinfo else dt.replace(tzinfo=VN_TZ)
        return datetime.datetime.strptime(s[:16], "%Y-%m-%d %H:%M").replace(tzinfo=VN_TZ)
    except Exception:
        return None


def _is_off_home_event(title: str, location: str) -> bool:
    """Return True if an event appears to require commuting away from home (excludes online/home)."""
    blob = f"{title or ''} {location or ''}".strip().lower()
    if not blob:
        return False
    online_or_home = ("online", "zoom", "google meet", "meet.google", "teams", "discord", "ở nhà", "o nha", "at home", "remote", "wfh")
    if any(k in blob for k in online_or_home):
        return False
    if (location or "").strip():
        return True
    off_home_hints = ("hust", "bách khoa", "bach khoa", "d3", "d5", "d6", "d7", "d8", "d9", "tc-", "c1", "c2", "bệnh viện", "phòng khám", "quán", "nhà hàng", "sân bay", "công ty", "thi ")
    return any(k in blob for k in off_home_hints)


async def check_and_send_calendar_reminders() -> int:
    """Check Google Calendar, local calendar_events, and hust_exams with commute-aware lead times & rain alerts (#44)."""
    token = _get_bot_token()
    allowed = _get_allowed_chat_ids()
    if not token or not allowed:
        return 0

    now_vn = datetime.datetime.now(VN_TZ)
    today_iso = now_vn.date().isoformat()
    tomorrow_iso = (now_vn.date() + datetime.timedelta(days=1)).isoformat()

    events: List[Dict[str, Any]] = []
    gw_url, _ = _get_gworkspace_config()
    if gw_url:
        try:
            start_iso = now_vn.isoformat()
            end_iso = (now_vn + datetime.timedelta(minutes=95)).isoformat()
            res = await _call_gworkspace({"action": "calendar_list", "start": start_iso, "end": end_iso})
            if res.get("ok") and isinstance(res.get("events"), list):
                events.extend(res.get("events") or [])
        except Exception as e:
            logger.debug(f"[CalendarReminder] GWorkspace fetch error: {e}")

    def _load_cal_events_and_notified():
        conn = get_db_connection()
        try:
            c = conn.cursor()
            local_evs: List[Dict[str, Any]] = []
            try:
                try:
                    cal_rows = c.execute(
                        """
                        SELECT id, google_event_id, date, start_time, end_time, title, location, all_day
                        FROM calendar_events
                        WHERE date IN (?, ?)
                        """,
                        (today_iso, tomorrow_iso),
                    ).fetchall()
                except Exception:
                    cal_rows = c.execute(
                        """
                        SELECT id, '' AS google_event_id, date, start_time, end_time, title, location, all_day
                        FROM calendar_events
                        WHERE date IN (?, ?)
                        """,
                        (today_iso, tomorrow_iso),
                    ).fetchall()
                for r in cal_rows:
                    if int(r["all_day"] or 0):
                        continue
                    st = str(r["start_time"] or "").strip()
                    if not st or len(st) < 4:
                        continue
                    d_str = str(r["date"] or "").strip()[:10]
                    et = str(r["end_time"] or "").strip()
                    gid = str(r["google_event_id"] or "").strip()
                    local_evs.append({
                        "id": gid or f"cal:{r['id']}",
                        "title": str(r["title"] or "Sự kiện").strip(),
                        "start": f"{d_str} {st[:5]}" if "T" not in st else st,
                        "end": f"{d_str} {et[:5]}" if et and "T" not in et else et,
                        "location": str(r["location"] or "").strip(),
                        "all_day": False,
                    })
            except Exception:
                pass

            try:
                exam_rows = c.execute(
                    """
                    SELECT id, course_code, course_name, exam_type, date, start_time, end_time, location
                    FROM hust_exams
                    WHERE date IN (?, ?)
                    """,
                    (today_iso, tomorrow_iso),
                ).fetchall()
                type_map = {"midterm": "Giữa kì", "final": "Cuối kì", "quiz": "Kiểm tra"}
                for r in exam_rows:
                    st = str(r["start_time"] or "").strip()
                    if not st or len(st) < 4:
                        continue
                    d_str = str(r["date"] or "").strip()[:10]
                    et = str(r["end_time"] or "").strip()
                    t_lbl = type_map.get(str(r["exam_type"] or "midterm").lower(), "Giữa kì")
                    code_sfx = f" ({r['course_code']})" if str(r["course_code"] or "").strip() else ""
                    local_evs.append({
                        "id": f"exam:{r['id']}",
                        "title": f"Thi {t_lbl}: {r['course_name']}{code_sfx}",
                        "start": f"{d_str} {st[:5]}" if "T" not in st else st,
                        "end": f"{d_str} {et[:5]}" if et and "T" not in et else et,
                        "location": str(r["location"] or "").strip(),
                        "all_day": False,
                    })
            except Exception:
                pass

            c.execute("SELECT value FROM settings WHERE key = 'tg_notified_cal_events'")
            row = c.fetchone()
            try:
                n_list: List[str] = json.loads(row["value"]) if (row and row["value"]) else []
            except Exception:
                n_list = []

            est_travel_m = 35
            try:
                t_row = c.execute(
                    "SELECT AVG(total_duration_min) AS avg_m FROM commute_sessions WHERE status = 'completed' AND total_duration_min > 0"
                ).fetchone()
                if t_row and t_row["avg_m"]:
                    est_travel_m = max(15, min(80, int(round(float(t_row["avg_m"])))))
            except Exception:
                est_travel_m = 35
            return local_evs, n_list, est_travel_m
        finally:
            conn.close()

    local_evs, notified_list, est_travel_min = await asyncio.to_thread(_load_cal_events_and_notified)
    events.extend(local_evs)
    if not events:
        return 0

    notified_set = set(notified_list)
    weather_cache_val: Optional[Dict[str, Any]] = None

    sent_count = 0
    seen_title_time = set()
    for ev in events:
        if not isinstance(ev, dict) or ev.get("all_day"):
            continue
        start_str = str(ev.get("start") or "").strip()
        if not start_str:
            continue
        start_dt = _parse_event_start_dt(start_str)
        if start_dt is None:
            continue

        title = str(ev.get("title") or "Sự kiện").strip()
        loc = str(ev.get("location") or "").strip()
        off_home = _is_off_home_event(title, loc)
        lead_min = min(90, max(20, est_travel_min + 10)) if off_home else 35

        mins_left = round((start_dt - now_vn).total_seconds() / 60.0)
        if not (1 <= mins_left <= lead_min):
            continue

        norm_start = start_dt.strftime("%Y-%m-%d %H:%M")
        dedup_key = (title.lower(), norm_start)
        if dedup_key in seen_title_time:
            continue
        seen_title_time.add(dedup_key)

        ev_key = f"{ev.get('id') or title}||{norm_start}"
        if ev_key in notified_set or f"{title.lower()}||{norm_start}" in notified_set:
            continue

        end_str = str(ev.get("end") or "").strip()
        lines = [
            f"⏰ Nhắc lịch sau {mins_left} phút nữa:",
            f"• {title}",
            f"• Thời gian: {norm_start}" + (f" -> {end_str}" if end_str else ""),
        ]
        if loc:
            lines.append(f"• Địa điểm: {loc}")
        if off_home:
            lines.append(f"• 🚌 Dự kiến di chuyển ~{est_travel_min} phút (+10p đệm).")
            if weather_cache_val is None:
                try:
                    import app.ai.telegram_bot as _tb
                    weather_cache_val = await asyncio.to_thread(_tb._fetch_hanoi_weather_cached)
                except Exception:
                    weather_cache_val = {}
            rain_prob = int((weather_cache_val or {}).get("today_rain_prob_pct") or 0)
            if rain_prob >= 45:
                lines.append(f"• ☔ Thời tiết Hà Nội có khả năng mưa {rain_prob}% — nhớ mang ô/áo mưa!")
        msg_text = "\n".join(lines)

        delivered = False
        for cid in allowed:
            if await send_telegram_message(cid, msg_text):
                delivered = True
        if delivered:
            title_key = f"{title.lower()}||{norm_start}"
            notified_set.add(ev_key)
            notified_set.add(title_key)
            notified_list.append(ev_key)
            if title_key != ev_key:
                notified_list.append(title_key)
            sent_count += 1

    if sent_count > 0:
        trimmed = notified_list[-200:]

        def _save_cal_notified() -> None:
            conn = get_db_connection()
            try:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES ('tg_notified_cal_events', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (json.dumps(trimmed),),
                )
                conn.commit()
            finally:
                conn.close()

        await asyncio.to_thread(_save_cal_notified)
    return sent_count



async def check_and_send_subscription_reminders() -> int:
    """Send 1 Telegram alert per day for active subscriptions expiring in 3, 2, or 1 days."""
    token = _get_bot_token()
    allowed = _get_allowed_chat_ids()
    if not token or not allowed:
        return 0

    today_vn = _get_vn_today()

    def _load_subs_and_notified():
        conn = get_db_connection()
        try:
            c = conn.cursor()
            c.execute("SELECT id, name, amount, billing_cycle, end_date, notes FROM subscriptions WHERE status = 'active'")
            s_rows = [dict(r) for r in c.fetchall()]
            c.execute("SELECT value FROM settings WHERE key = 'tg_notified_sub_renewals'")
            row = c.fetchone()
            try:
                n_list: List[str] = json.loads(row["value"]) if (row and row["value"]) else []
            except Exception:
                n_list = []
            return s_rows, n_list
        finally:
            conn.close()

    subs, notified_list = await asyncio.to_thread(_load_subs_and_notified)
    if not subs:
        return 0
    notified_set = set(notified_list)

    sent_count = 0
    for s in subs:
        end_raw = str(s["end_date"] or "")[:10]
        try:
            end_dt = datetime.date.fromisoformat(end_raw)
        except Exception:
            continue

        days_left = (end_dt - today_vn).days
        if days_left not in (3, 2, 1):
            continue

        sub_key = f"{s['name']}||{end_raw}||d{days_left}"
        if sub_key in notified_set:
            continue

        end_disp = end_dt.strftime("%d/%m/%Y")
        lines = [
            f"🔔 Nhắc gia hạn gói đăng ký (còn {days_left} ngày):",
            f"• Gói: {s['name']}",
            f"• Số tiền: {int(float(s['amount'] or 0)):,} VND ({s['billing_cycle']})",
            f"• Ngày gia hạn: {end_disp}",
        ]
        if str(s["notes"] or "").strip():
            lines.append(f"• Ghi chú: {str(s['notes']).strip()}")
        msg_text = "\n".join(lines)

        delivered = False
        for cid in allowed:
            if await send_telegram_message(cid, msg_text):
                delivered = True
        if delivered:
            notified_set.add(sub_key)
            notified_list.append(sub_key)
            sent_count += 1

    if sent_count > 0:
        trimmed = notified_list[-200:]

        def _save_sub_notified() -> None:
            conn = get_db_connection()
            try:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES ('tg_notified_sub_renewals', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (json.dumps(trimmed),),
                )
                conn.commit()
            finally:
                conn.close()

        await asyncio.to_thread(_save_sub_notified)
    return sent_count


async def build_morning_briefing() -> str:
    """Build 07:30 morning briefing: today's Calendar, priority Tasks, and upcoming Subscriptions."""
    today_vn = _get_vn_today()
    today_iso = today_vn.isoformat()
    lines = [f"☀️ Chào buổi sáng! Lịch trình hôm nay ({today_vn.strftime('%d/%m/%Y')}):"]

    gw_url, _ = _get_gworkspace_config()
    if gw_url:
        now_vn = datetime.datetime.now(VN_TZ)
        start_iso = now_vn.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        end_iso = now_vn.replace(hour=23, minute=59, second=59, microsecond=0).isoformat()
        res = await _call_gworkspace({"action": "calendar_list", "start": start_iso, "end": end_iso})
        events = res.get("events") or [] if res.get("ok") else []
        if events:
            lines.append("\n📅 Google Calendar hôm nay:")
            for ev in events[:10]:
                loc = f" @ {ev['location']}" if ev.get("location") else ""
                lines.append(f"• {ev.get('start')} -> {ev.get('end')}: {ev.get('title')}{loc}")
        else:
            lines.append("\n📅 Google Calendar hôm nay: Trống lịch.")

    def _load_morning_db_lines() -> List[str]:
        out_lines: List[str] = []
        conn = get_db_connection()
        try:
            c = conn.cursor()
            tasks = c.execute(
                """
                SELECT title, due_date, priority FROM todos
                WHERE status != 'completed' AND (due_date <= ? OR priority IN ('urgent', 'high'))
                ORDER BY CASE priority WHEN 'urgent' THEN 1 WHEN 'high' THEN 2 WHEN 'normal' THEN 3 ELSE 4 END, due_date ASC
                LIMIT 8
                """,
                (today_iso,),
            ).fetchall()
            if tasks:
                out_lines.append(f"\n✅ Việc ưu tiên ({len(tasks)}):")
                for t in tasks:
                    out_lines.append(f"• [{t['priority']}] {t['title']} ({t['due_date']})")
            else:
                out_lines.append("\n✅ Không có việc quá hạn hay gấp hôm nay.")

            subs = c.execute("SELECT name, amount, end_date FROM subscriptions WHERE status = 'active' ORDER BY end_date ASC").fetchall()
            soon_subs = []
            for s in subs:
                try:
                    ed = datetime.date.fromisoformat(str(s["end_date"] or "")[:10])
                    dl = (ed - today_vn).days
                    if 0 <= dl <= 7:
                        soon_subs.append((s["name"], int(float(s["amount"] or 0)), dl, ed.strftime("%d/%m")))
                except Exception:
                    pass
            if soon_subs:
                out_lines.append("\n🔔 Gói sắp gia hạn (7 ngày tới):")
                for name, amt, dl, d_str in soon_subs:
                    out_lines.append(f"• {name}: {amt:,}đ (còn {dl} ngày - {d_str})")

            ex_row = conn.execute(
                "SELECT date, start_time, title, location FROM calendar_events "
                "WHERE date >= ? AND (title LIKE '%Thi CK%' OR title LIKE '%Lịch thi%') "
                "ORDER BY date ASC, start_time ASC LIMIT 1",
                (today_iso,),
            ).fetchone()
            if ex_row:
                try:
                    ex_days = (datetime.date.fromisoformat(str(ex_row["date"])[:10]) - today_vn).days
                    loc_txt = f" @ {ex_row['location']}" if ex_row["location"] else ""
                    out_lines.append(f"\n📝 Môn thi gần nhất: {ex_row['title']} ({str(ex_row['date'])[:10]} {ex_row['start_time']}{loc_txt} — còn {ex_days} ngày)")
                except Exception:
                    pass

            try:
                h_rows = c.execute(
                    "SELECT date, sleep_minutes, bed_time, resting_hr FROM health_metrics ORDER BY date DESC LIMIT 7"
                ).fetchall()
                h_alerts: List[str] = []
                sleep_debt = sum(1 for r in h_rows if 0 < float(r["sleep_minutes"] or 0) < 390)
                if sleep_debt >= 2:
                    h_alerts.append(f"thiếu ngủ {sleep_debt}/7 đêm (<6.5h)")
                rhr_vals = [float(r["resting_hr"]) for r in h_rows if float(r["resting_hr"] or 0) > 0]
                if len(rhr_vals) >= 2:
                    rhr_delta = rhr_vals[0] - (sum(rhr_vals[1:]) / len(rhr_vals[1:]))
                    if rhr_delta >= 5.0:
                        h_alerts.append(f"RHR tăng +{rhr_delta:.0f} bpm")
                wo_row = c.execute("SELECT date FROM health_workouts ORDER BY date DESC LIMIT 1").fetchone()
                if wo_row and wo_row["date"]:
                    wo_days = (today_vn - datetime.date.fromisoformat(str(wo_row["date"])[:10])).days
                    if wo_days >= 4:
                        h_alerts.append(f"{wo_days} ngày chưa tập luyện")
                if h_alerts:
                    out_lines.append(f"\n❤️ Gợi ý sức khỏe: {', '.join(h_alerts)} — hôm nay nhớ nghỉ ngơi và ưu tiên ngủ sớm nhé!")
            except Exception:
                pass

            # Period 1 / commute co-pilot & preferred bus route (#32, #36)
            try:
                from app.routers.commute import get_commute_copilot_summary
                cop = get_commute_copilot_summary(conn)
                nxt = cop.get("next_event")
                dep = cop.get("recommended_departure")
                pref_row = conn.execute(
                    "SELECT direction, AVG(total_duration_min) AS avg_min, COUNT(*) AS cnt FROM commute_sessions "
                    "WHERE status = 'completed' AND total_duration_min > 0 GROUP BY direction ORDER BY cnt DESC LIMIT 1"
                ).fetchone()
                bus_hint = ""
                if pref_row and pref_row["avg_min"]:
                    dir_label = "đi HUST" if pref_row["direction"] == "to_hust" else "về nhà"
                    bus_hint = f" (TB {dir_label}: {float(pref_row['avg_min']):.0f}p)"
                if nxt and dep and str(nxt.get("date") or "") == today_iso:
                    out_lines.append(
                        f"\n🚌 Xuất phát sáng nay{bus_hint}: {nxt['title']} lúc {nxt['start_time']} → nên rời nhà lúc {dep['leave_time']} (ETA ~{dep['estimated_commute_min']}p + đệm {dep['buffer_min']}p)."
                    )
            except Exception:
                pass

            # Overdue backlog hint (#33)
            try:
                from app.ai.ai_tools import (
                    find_overdue_backlog_todos,
                    query_health_anomalies_and_prs,
                    query_vocab_due,
                )
                bl = find_overdue_backlog_todos(conn, days=7)
                if bl.get("stale_count"):
                    out_lines.append(f"\n⏳ Việc tồn đọng >=7 ngày ({bl['stale_count']}): gõ /triage để xử lý nhanh.")
                v_due = query_vocab_due(conn, limit=5)
                if v_due.get("due_count", 0) > 0:
                    out_lines.append(f"\n📚 Từ vựng cần ôn SM-2 hôm nay: {v_due['due_count']} từ — gõ /sm2 để ôn nhanh.")
                h_anom = query_health_anomalies_and_prs(conn)
                if h_anom.get("anomalies"):
                    first_a = h_anom["anomalies"][0]
                    out_lines.append(f"\n🩺 Cảnh báo sức khỏe: {first_a.get('message', '')} (gõ /anomalies xem thêm)")
            except Exception:
                pass
        finally:
            conn.close()
        return out_lines

    lines.extend(await asyncio.to_thread(_load_morning_db_lines))

    try:
        import app.ai.telegram_bot as _tb
        w = await asyncio.to_thread(_tb._fetch_hanoi_weather_cached)
        if isinstance(w, dict) and w:
            cond = str(w.get("condition") or "Có mây").strip()
            temp_c = w.get("temp_c")
            t_min = w.get("today_min_c")
            t_max = w.get("today_max_c")
            rain_prob = int(w.get("today_rain_prob_pct") or 0)
            temp_part = f"{temp_c}°C" if temp_c is not None else ""
            range_part = f" ({t_min}°C - {t_max}°C)" if (t_min is not None and t_max is not None) else ""
            lines.append(
                f"\n🌤️ Thời tiết Hà Nội: {cond}"
                + (f", {temp_part}" if temp_part else "")
                + f"{range_part} • Khả năng mưa: {rain_prob}%"
            )
            if rain_prob >= 50:
                lines.append(f"☔ Cảnh báo mưa ({rain_prob}%): Nhớ mang theo ô hoặc áo mưa trước khi ra đường nhé!")
            elif rain_prob >= 35:
                lines.append(f"🌂 Giờ đi học có khả năng mưa nhẹ ({rain_prob}%), cân nhắc mang áo mưa dự phòng.")
    except Exception:
        pass

    return "\n".join(lines)


def build_evening_mood_keyboard(date_iso: str) -> Dict[str, Any]:
    d_str = (date_iso or "").strip()[:10] or datetime.datetime.now(VN_TZ).date().isoformat()
    return {
        "inline_keyboard": [
            [
                {"text": "😄 Great", "callback_data": f"journal_mood:{d_str}:great"},
                {"text": "😊 Good", "callback_data": f"journal_mood:{d_str}:good"},
                {"text": "😐 Okay", "callback_data": f"journal_mood:{d_str}:neutral"},
            ],
            [
                {"text": "🥱 Tired", "callback_data": f"journal_mood:{d_str}:tired"},
                {"text": "😰 Stressed", "callback_data": f"journal_mood:{d_str}:stressed"},
            ],
        ]
    }


def build_evening_summary() -> str:
    """Build 21:30 evening summary: today's spending, remaining habits, and speaking check."""
    today_vn = _get_vn_today()
    today_iso = today_vn.isoformat()
    conn = get_db_connection()
    try:
        c = conn.cursor()
        inc_row = c.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE date = ? AND type = 'income' AND category != 'Refund / Excluded'",
            (today_iso,),
        ).fetchone()
        ref_row = c.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE date = ? AND type = 'income' AND category = 'Refund / Excluded'",
            (today_iso,),
        ).fetchone()
        exp_row = c.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE date = ? AND type = 'expense'",
            (today_iso,),
        ).fetchone()
        cnt_row = c.execute("SELECT COUNT(*) FROM transactions WHERE date = ?", (today_iso,)).fetchone()
        inc_today = float(inc_row[0] or 0)
        exp_today = max(0.0, float(exp_row[0] or 0) - float(ref_row[0] or 0))
        tx_cnt = int(cnt_row[0] or 0)

        habits = c.execute("SELECT id, name FROM habits").fetchall()
        done_ids = {
            r["habit_id"]
            for r in c.execute("SELECT habit_id FROM habit_logs WHERE date = ? AND status = 1", (today_iso,)).fetchall()
        }
        remaining_habits = [h["name"] for h in habits if h["id"] not in done_ids]

        eng_cnt = c.execute("SELECT COUNT(*) FROM english_sessions WHERE date = ?", (today_iso,)).fetchone()[0]
    finally:
        conn.close()

    lines = [
        f"🌙 Tổng kết cuối ngày ({today_vn.strftime('%d/%m/%Y')}):",
        f"• Chi tiêu hôm nay: {int(exp_today):,} VND (Thu: {int(inc_today):,} VND • {tx_cnt} giao dịch)",
        f"• Thói quen: Đã tick {len(habits) - len(remaining_habits)}/{len(habits)}",
    ]
    try:
        from app.routers.budgets import compute_monthly_forecast
        c_fc = get_db_connection()
        try:
            fc = compute_monthly_forecast(c_fc, today_vn.strftime("%Y-%m"))
        finally:
            c_fc.close()
        lines.append(f"• Tốc độ chi tháng: {fc['daily_burn_rate']:,} VND/ngày (dự báo {fc['projected_expense']:,} VND)")
        if fc.get("warning_categories"):
            warns = ", ".join(f"{w['category']} ({w['pct']:.0f}%)" for w in fc["warning_categories"][:3])
            lines.append(f"• ⚠️ Ngân sách >=80%: {warns}")
    except Exception:
        pass
    if remaining_habits:
        lines.append("  Chưa tick: " + ", ".join(remaining_habits[:6]))
    lines.append(
        f"• Luyện nói tiếng Anh: {'Đã hoàn thành hôm nay 🎉' if eng_cnt > 0 else 'Chưa luyện hôm nay — làm nhanh 1 bài 2 phút nhé!'}"
    )

    try:
        from app.ai.ai_tools import build_habit_micro_coaching, find_overdue_backlog_todos
        from app.routers.health import compute_sleep_recovery_coaching
        c_ev = get_db_connection()
        try:
            sl_coach = compute_sleep_recovery_coaching(c_ev)
            if sl_coach.get("recommended_bedtime"):
                lines.append(f"• 🛌 Ngủ tối nay: khuyến nghị lên giường lúc {sl_coach['recommended_bedtime']} (phục hồi {sl_coach.get('recovery_score', 0)}/100).")
            h_coach = build_habit_micro_coaching(c_ev, datetime.datetime.now(VN_TZ))
            for ng in (h_coach.get("nudges") or [])[:1]:
                lines.append(f"• {ng}")
            bl = find_overdue_backlog_todos(c_ev, days=7)
            if bl.get("stale_count"):
                lines.append(f"• ⏳ Có {bl['stale_count']} việc quá hạn >=7 ngày — gõ /triage để chốt nhanh.")
        finally:
            c_ev.close()
    except Exception:
        pass

    return "\n".join(lines)


from app.ai.daily_journal import add_daily_activity_log, synthesize_and_save_daily_journal


async def check_and_send_daily_briefings() -> int:
    """Send 07:30 morning briefing and 21:30 evening summary (+ auto-save Journal) once per day."""
    token = _get_bot_token()
    allowed = _get_allowed_chat_ids()
    if not token or not allowed:
        return 0

    now_vn = datetime.datetime.now(VN_TZ)
    today_iso = now_vn.date().isoformat()
    mins = now_vn.hour * 60 + now_vn.minute

    target_key = None
    if 7 * 60 + 30 <= mins < 8 * 60 + 30:
        target_key = "tg_last_morning_brief"
    elif 21 * 60 + 30 <= mins < 22 * 60 + 30:
        target_key = "tg_last_evening_brief"

    already_sent_brief = False
    if target_key is not None:
        def _check_brief_sent() -> bool:
            conn = get_db_connection()
            try:
                row = conn.execute("SELECT value FROM settings WHERE key = ?", (target_key,)).fetchone()
                return bool(row and str(row["value"] or "").strip() == today_iso)
            finally:
                conn.close()

        already_sent_brief = await asyncio.to_thread(_check_brief_sent)

    if target_key is None or already_sent_brief:
        # Dynamic personalized bedtime reminder (~30 min before recommended_bedtime, fallback 22:15) (#40)
        if 19 * 60 + 30 <= mins <= 23 * 60 + 30:
            def _check_sleep_needed() -> Tuple[bool, str, str]:
                conn_sl = get_db_connection()
                try:
                    r_sl = conn_sl.execute("SELECT value FROM settings WHERE key = 'tg_last_sleep_reminder'").fetchone()
                    if r_sl and str(r_sl["value"] or "").strip() == today_iso:
                        return False, "", ""

                    bed_str = "22:45"
                    trigger_min = 22 * 60 + 15
                    next_ev_note = ""
                    try:
                        from app.routers.health import compute_sleep_recovery_coaching
                        sc = compute_sleep_recovery_coaching(conn_sl)
                        rec_b = str(sc.get("recommended_bedtime") or "").strip()
                        m_b = re.match(r"^(\d{1,2}):(\d{2})$", rec_b)
                        if m_b:
                            bh, bm = int(m_b.group(1)), int(m_b.group(2))
                            if 20 <= bh <= 23:
                                bed_str = f"{bh:02d}:{bm:02d}"
                                trigger_min = max(19 * 60 + 30, bh * 60 + bm - 30)
                        nxt_ev = sc.get("tomorrow_earliest_event")
                        if isinstance(nxt_ev, dict) and nxt_ev.get("title"):
                            next_ev_note = f" (sáng mai có '{nxt_ev['title']}' lúc {nxt_ev.get('start_time', '')})"
                    except Exception:
                        pass

                    if not (trigger_min <= mins < trigger_min + 35):
                        return False, "", ""

                    sleep_habits = conn_sl.execute(
                        """
                        SELECT h.id, h.name,
                               (SELECT COUNT(*) FROM habit_logs hl WHERE hl.habit_id = h.id AND hl.date = ? AND hl.status = 1) AS done
                        FROM habits h
                        WHERE LOWER(h.name) LIKE '%ngủ%'
                           OR LOWER(h.name) LIKE '%ngu%'
                           OR LOWER(h.name) LIKE '%sleep%'
                           OR LOWER(h.name) LIKE '%22:45%'
                           OR LOWER(h.name) LIKE '%23:00%'
                        """,
                        (today_iso,),
                    ).fetchall()
                    # Trigger if sleep habit unchecked OR if there is an early morning event tomorrow
                    needs = bool(sleep_habits and any(not int(sh["done"] or 0) for sh in sleep_habits)) or bool(next_ev_note)
                    return needs, bed_str, next_ev_note
                except Exception:
                    return False, "", ""
                finally:
                    conn_sl.close()

            need_sleep_rem, rec_bed_str, next_ev_sfx = await asyncio.to_thread(_check_sleep_needed)
            if need_sleep_rem:
                sleep_msg = (
                    f"😴 Nhắc ngủ sớm: Mục tiêu lên giường trước {rec_bed_str} tối nay{next_ev_sfx} "
                    f"để đảm bảo ~7.5 giờ ngủ phục hồi nhé!"
                )
                sent_sl = 0
                for cid in allowed:
                    if await send_telegram_message(cid, sleep_msg):
                        sent_sl += 1
                if sent_sl > 0:
                    def _mark_sleep_sent() -> None:
                        conn_sl = get_db_connection()
                        try:
                            conn_sl.execute(
                                "INSERT INTO settings (key, value) VALUES ('tg_last_sleep_reminder', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                                (today_iso,),
                            )
                            conn_sl.commit()
                        finally:
                            conn_sl.close()

                    await asyncio.to_thread(_mark_sleep_sent)
                return sent_sl
        return 0

    if target_key == "tg_last_morning_brief":
        text = await build_morning_briefing()
        def _compact_loc() -> None:
            try:
                from app.routers.location import compact_old_location_points
                c_cmp = get_db_connection()
                try:
                    compact_old_location_points(c_cmp, retention_days=30)
                finally:
                    c_cmp.close()
            except Exception as cmp_err:
                logger.debug(f"[Location Compact] Daily error: {cmp_err}")

        await asyncio.to_thread(_compact_loc)
    else:
        # 21:30 evening check-in summarizes today's Finance/Tasks/Habits; N-1 Journal runs separately at 20:00 after Health sync
        def _build_evening_and_checks() -> str:
            t = build_evening_summary()
            try:
                conn_sl = get_db_connection()
                try:
                    sleep_habits = conn_sl.execute(
                        """
                        SELECT h.id, h.name,
                               (SELECT COUNT(*) FROM habit_logs hl WHERE hl.habit_id = h.id AND hl.date = ? AND hl.status = 1) AS done
                        FROM habits h
                        WHERE LOWER(h.name) LIKE '%ngủ%'
                           OR LOWER(h.name) LIKE '%ngu%'
                           OR LOWER(h.name) LIKE '%sleep%'
                           OR LOWER(h.name) LIKE '%22:45%'
                           OR LOWER(h.name) LIKE '%23:00%'
                        """,
                        (today_iso,),
                    ).fetchall()
                    if sleep_habits and any(not int(sh["done"] or 0) for sh in sleep_habits):
                        t = f"{t}\n\n😴 Nhắc ngủ sớm: Thói quen ngủ sớm hôm nay chưa được tick — thu xếp đi ngủ trước 22:45 nhé!"
                finally:
                    conn_sl.close()
            except Exception:
                pass
            if now_vn.weekday() == 6:
                iso_yr, iso_wk, _ = now_vn.date().isocalendar()
                wk_key = f"{iso_yr}-W{iso_wk:02d}"
                conn_w = get_db_connection()
                try:
                    r_wk = conn_w.execute("SELECT value FROM settings WHERE key = 'tg_last_weekly_score'").fetchone()
                    if not (r_wk and str(r_wk["value"] or "").strip() == wk_key):
                        from app.ai.life_score import compute_weekly_life_score, format_weekly_life_score_text
                        ls_txt = format_weekly_life_score_text(compute_weekly_life_score(conn_w))
                        t = f"{t}\n\n{ls_txt}"
                        conn_w.execute(
                            "INSERT INTO settings (key, value) VALUES ('tg_last_weekly_score', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                            (wk_key,),
                        )
                        conn_w.commit()
                except Exception:
                    pass
                finally:
                    conn_w.close()
            return t

        text = await asyncio.to_thread(_build_evening_and_checks)
        if now_vn.weekday() == 6:
            try:
                from app.main import export_sync_data
                from app.routers.backup import run_encrypted_gdrive_backup
                bk_res = await run_encrypted_gdrive_backup(export_sync_data)
                if isinstance(bk_res, dict) and bk_res.get("ok"):
                    text = f"{text}\n\n🔐 Sao lưu mã hóa cuối tuần: Đã tải lên Google Drive ({bk_res.get('filename', 'backup.enc')})."
            except Exception as bk_err:
                logger.debug(f"[WeeklyBackup] Skipped or failed: {bk_err}")
    delivered = False
    ev_markup = await asyncio.to_thread(build_habits_checkin_keyboard) if target_key == "tg_last_evening_brief" else None
    mood_markup = build_evening_mood_keyboard(today_iso) if target_key == "tg_last_evening_brief" else None
    for cid in allowed:
        if await send_logged_telegram_message(cid, text, "[Báo cáo / Tổng kết ngày]", reply_markup=ev_markup):
            delivered = True
            if mood_markup:
                await send_telegram_message(
                    cid,
                    "🌙 Hôm nay bạn cảm thấy thế nào? Chọn nhanh tâm trạng bên dưới để mình lưu vào Journal nhé:",
                    reply_markup=mood_markup,
                )

    if delivered:
        def _mark_brief_sent() -> None:
            conn = get_db_connection()
            try:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (target_key, today_iso),
                )
                conn.commit()
            finally:
                conn.close()

        await asyncio.to_thread(_mark_brief_sent)
        return 1
    return 0


def _extract_birthdays_from_notes() -> List[Dict[str, Any]]:
    """Parse DD/MM or DD/MM/YYYY birthdays stored in Notes / Memory."""
    conn = get_db_connection()
    try:
        rows = conn.execute("SELECT title, content FROM notes").fetchall()
    finally:
        conn.close()

    results: List[Dict[str, Any]] = []
    seen = set()
    date_re = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\b")
    bday_kws = ("sinh nhật", "sinh nhat", "birthday", "gia đình", "gia dinh", "🎂", "sn ")
    for row in rows:
        title_low = str(row["title"] or "").lower()
        note_is_bday = any(k in title_low for k in bday_kws)
        content = str(row["content"] or "")
        for raw_line in content.splitlines():
            line = raw_line.strip().lstrip("-•*").strip()
            if not line:
                continue
            if not note_is_bday and not any(k in line.lower() for k in bday_kws):
                continue
            m = date_re.search(line)
            if not m:
                continue
            day = int(m.group(1))
            month = int(m.group(2))
            year = int(m.group(3)) if m.group(3) else None
            if not (1 <= month <= 12 and 1 <= day <= 31):
                continue

            # Clean label around the matched date
            label = date_re.sub("", line).replace("()", "").strip(" :-–—•|,()")
            label = re.sub(r"\s{2,}", " ", label).strip()
            if not label:
                label = str(row["title"] or "Người thân").strip()

            key = (label.lower(), day, month)
            if key in seen:
                continue
            seen.add(key)
            results.append({"name": label, "day": day, "month": month, "year": year})
    return results


def _next_birthday_date(month: int, day: int, today_vn: datetime.date) -> datetime.date:
    for yr in (today_vn.year, today_vn.year + 1):
        try:
            d = datetime.date(yr, month, day)
        except ValueError:
            # Handle Feb 29 on non-leap years
            d = datetime.date(yr, 2, 28)
        if d >= today_vn:
            return d
    return today_vn


def build_birthdays_list() -> str:
    today_vn = _get_vn_today()
    items = _extract_birthdays_from_notes()
    if not items:
        return "Chưa tìm thấy ngày sinh nào trong Notes/Memory."

    enriched = []
    for it in items:
        nb = _next_birthday_date(it["month"], it["day"], today_vn)
        days_left = (nb - today_vn).days
        enriched.append((days_left, nb, it))
    enriched.sort(key=lambda x: x[0])

    lines = ["🎂 Danh sách sinh nhật sắp tới:"]
    for dl, nb, it in enriched[:15]:
        age_txt = f" (tròn {nb.year - it['year']} tuổi)" if it.get("year") else ""
        when_txt = "HÔM NAY 🎉" if dl == 0 else f"còn {dl} ngày"
        lines.append(f"• {it['name']}: {it['day']:02d}/{it['month']:02d}{age_txt} — {when_txt}")
    return "\n".join(lines)


async def check_and_send_birthday_reminders() -> int:
    """Send Telegram reminders 3 days before and on the exact day of family birthdays."""
    token = _get_bot_token()
    allowed = _get_allowed_chat_ids()
    if not token or not allowed:
        return 0

    items = await asyncio.to_thread(_extract_birthdays_from_notes)
    if not items:
        return 0

    today_vn = _get_vn_today()

    def _load_notified_bdays() -> List[str]:
        conn = get_db_connection()
        try:
            row = conn.execute("SELECT value FROM settings WHERE key = 'tg_notified_birthdays'").fetchone()
            return json.loads(row["value"]) if (row and row["value"]) else []
        except Exception:
            return []
        finally:
            conn.close()

    notified_list = await asyncio.to_thread(_load_notified_bdays)
    notified_set = set(notified_list)

    sent_count = 0
    for it in items:
        nb = _next_birthday_date(it["month"], it["day"], today_vn)
        days_left = (nb - today_vn).days
        if days_left not in (3, 0):
            continue

        bkey = f"{it['name']}||{nb.isoformat()}||d{days_left}"
        if bkey in notified_set:
            continue

        age_txt = f" (tròn {nb.year - it['year']} tuổi)" if it.get("year") else ""
        if days_left == 0:
            msg_text = f"🎂 Hôm nay ({nb.strftime('%d/%m/%Y')}) là sinh nhật của {it['name']}{age_txt}! Đừng quên gửi lời chúc nhé 🎉"
        else:
            msg_text = f"🎁 Nhắc trước 3 ngày: Sắp tới sinh nhật {it['name']}{age_txt} vào ngày {nb.strftime('%d/%m/%Y')}!"

        delivered = False
        for cid in allowed:
            if await send_telegram_message(cid, msg_text):
                delivered = True
        if delivered:
            notified_set.add(bkey)
            notified_list.append(bkey)
            sent_count += 1

    if sent_count > 0:
        trimmed = notified_list[-200:]

        def _save_notified_bdays() -> None:
            conn = get_db_connection()
            try:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES ('tg_notified_birthdays', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (json.dumps(trimmed),),
                )
                conn.commit()
            finally:
                conn.close()

        await asyncio.to_thread(_save_notified_bdays)
    return sent_count


def build_vocab_review_payload() -> Tuple[str, Optional[Dict[str, Any]]]:
    today_iso = _get_vn_today().isoformat()
    conn = get_db_connection()
    try:
        rows = conn.execute(
            """
            SELECT id, word, phonetic, meaning, example
            FROM english_vocab
            WHERE status != 'mastered' AND (next_review_date IS NULL OR next_review_date = '' OR next_review_date <= ?)
            ORDER BY next_review_date ASC, date_added ASC
            LIMIT 3
            """,
            (today_iso,),
        ).fetchall()
    finally:
        conn.close()

    if not rows:
        return "📚 Hôm nay không có từ vựng nào đến hạn ôn tập!", None

    lines = ["📚 Ôn tập từ vựng hôm nay (Spaced Repetition):"]
    kb_rows = []
    for r in rows:
        ph = f" {r['phonetic']}" if r["phonetic"] else ""
        lines.append(f"• {r['word']}{ph}: {r['meaning']}")
        if r["example"]:
            lines.append(f"  Ví dụ: {r['example']}")
        w_short = str(r["word"])[:14]
        kb_rows.append([
            {"text": f"✓ Nhớ: {w_short}", "callback_data": f"vocabok:{r['id']}"},
            {"text": f"↻ Ôn lại: {w_short}", "callback_data": f"vocabagain:{r['id']}"},
        ])
    return "\n".join(lines), {"inline_keyboard": kb_rows}


async def check_and_send_vocab_review() -> int:
    token = _get_bot_token()
    allowed = _get_allowed_chat_ids()
    if not token or not allowed:
        return 0
    now_vn = datetime.datetime.now(VN_TZ)
    mins = now_vn.hour * 60 + now_vn.minute
    if not (20 * 60 + 30 <= mins < 21 * 60 + 15):
        return 0
    today_iso = now_vn.date().isoformat()

    def _check_and_build_vocab():
        conn = get_db_connection()
        try:
            row = conn.execute("SELECT value FROM settings WHERE key = 'tg_last_vocab_review'").fetchone()
            if row and str(row["value"] or "").strip() == today_iso:
                return "", None
        finally:
            conn.close()
        return build_vocab_review_payload()

    text, kb = await asyncio.to_thread(_check_and_build_vocab)
    if not kb:
        return 0
    delivered = False
    for cid in allowed:
        if await send_telegram_message(cid, text, reply_markup=kb):
            delivered = True
    if delivered:
        def _mark_vocab_sent() -> None:
            conn = get_db_connection()
            try:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES ('tg_last_vocab_review', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (today_iso,),
                )
                conn.commit()
            finally:
                conn.close()

        await asyncio.to_thread(_mark_vocab_sent)
        return 1
    return 0


def build_hust_summary_text() -> str:
    from app.routers.hust_academic import compute_hust_summary
    conn = get_db_connection()
    try:
        data = compute_hust_summary(conn)
    finally:
        conn.close()

    prof = data.get("profile", {})
    m = data.get("metrics", {})
    sems = data.get("semesters", [])
    tgt = data.get("target_analysis", {})
    retakes = data.get("retake_suggestions", [])
    courses = data.get("courses", [])

    lines = [
        f"🎓 HUST Academic — {prof.get('program_name', 'K70 Cơ điện tử')}",
    ]
    if prof.get("student_name") or prof.get("student_id"):
        lines.append(
            f"👤 {prof.get('student_name', '')} | MSSV: {prof.get('student_id', '')} | Lớp: {prof.get('class_name', '')}".strip(" |")
        )
    if prof.get("student_email"):
        lines.append(f"📧 {prof['student_email']}")
    lines.extend([
        f"• CPA hiện tại: {m.get('cpa', 0):.2f} ({m.get('classification', '')})",
        f"• Tín chỉ tích lũy: {m.get('earned_credits', 0)}/{m.get('total_required_credits', 132)} TC | Đang học: {m.get('in_progress_credits', 0)} TC",
        f"• GDTC: {m.get('gdtc_done', 0)}/{m.get('gdtc_required', 5)} môn | GDQP: {m.get('gdqp_done', 0)}/{m.get('gdqp_required', 4)} môn | Cảnh báo: {m.get('warning_level', 'Mức 0')}",
    ])
    sem_parts = [f"{s['semester']}: {s['gpa']:.2f} ({s['credits']}TC)" for s in sems if s.get("gpa") is not None]
    if sem_parts:
        lines.append("• GPA các kỳ: " + " | ".join(sem_parts))

    need_cur = tgt.get("needed_gpa_current_term")
    if need_cur is not None:
        lines.append(f"🎯 Mục tiêu CPA {tgt.get('target_cpa', 3.2):.2f}: Cần GPA kỳ {prof.get('current_semester', '20261')} >= {need_cur:.2f} (hoặc TB {tgt.get('needed_gpa_remaining_all', 0):.2f} cho {m.get('remaining_credits', 0)} TC còn lại)")

    if retakes:
        top_r = retakes[0]
        lines.append(f"💡 Gợi ý cải thiện: {top_r['code']} ({top_r['name']}, {top_r['current_grade']} {top_r['credits']}TC) -> nếu lên A, CPA tăng +{top_r['cpa_delta']:.2f} thành {top_r['if_A_cpa']:.2f}")

    cur_sem = prof.get("current_semester", "20261")
    cur_courses = [c for c in courses if c.get("status") == "in_progress" and c.get("semester") == cur_sem]
    if cur_courses:
        lines.append(f"\n📅 Môn đang học kỳ {cur_sem} ({len(cur_courses)} môn):")
        for c in cur_courses:
            sched = f" — {c['schedule_info']}" if c.get("schedule_info") else ""
            lines.append(f"• {c['code']} {c['name']} ({c['credits']}TC){sched}")

    return "\n".join(lines)


def build_weekly_digest() -> str:
    today_vn = _get_vn_today()
    start_7d = (today_vn - datetime.timedelta(days=6)).isoformat()
    today_iso = today_vn.isoformat()
    next_7d = (today_vn + datetime.timedelta(days=7)).isoformat()
    conn = get_db_connection()
    try:
        c = conn.cursor()
        inc = float(c.execute("SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE date >= ? AND date <= ? AND type = 'income' AND category != 'Refund / Excluded'", (start_7d, today_iso)).fetchone()[0] or 0)
        ref = float(c.execute("SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE date >= ? AND date <= ? AND type = 'income' AND category = 'Refund / Excluded'", (start_7d, today_iso)).fetchone()[0] or 0)
        raw_exp = float(c.execute("SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE date >= ? AND date <= ? AND type = 'expense'", (start_7d, today_iso)).fetchone()[0] or 0)
        exp = max(0.0, raw_exp - ref)
        top_cat = c.execute("SELECT category, SUM(amount) AS t FROM transactions WHERE date >= ? AND date <= ? AND type = 'expense' GROUP BY category ORDER BY t DESC LIMIT 1", (start_7d, today_iso)).fetchone()
        hab_cnt = c.execute("SELECT COUNT(*) FROM habit_logs WHERE date >= ? AND date <= ? AND status = 1", (start_7d, today_iso)).fetchone()[0]
        sp_cnt = c.execute("SELECT COUNT(*) FROM english_sessions WHERE date >= ? AND date <= ?", (start_7d, today_iso)).fetchone()[0]
        cal_next = c.execute("SELECT COUNT(*) FROM calendar_events WHERE date > ? AND date <= ?", (today_iso, next_7d)).fetchone()[0]
    finally:
        conn.close()

    top_str = f"{top_cat['category']} ({int(top_cat['t']):,}đ)" if top_cat else "Không có"
    return "\n".join([
        f"📊 Tổng kết tuần ({start_7d} -> {today_iso}):",
        f"• Thu / Chi: +{int(inc):,}đ / -{int(exp):,}đ",
        f"• Chi nhiều nhất: {top_str}",
        f"• Thói quen: {hab_cnt} lượt check-in • Speaking: {sp_cnt} buổi",
        f"• Lịch tuần tới: {cal_next} sự kiện đã đồng bộ",
    ])


async def check_and_send_weekly_digest() -> int:
    token = _get_bot_token()
    allowed = _get_allowed_chat_ids()
    if not token or not allowed:
        return 0
    now_vn = datetime.datetime.now(VN_TZ)
    if now_vn.weekday() != 6 or not (20 * 60 <= now_vn.hour * 60 + now_vn.minute < 21 * 60):
        return 0
    today_iso = now_vn.date().isoformat()
    iso_y, iso_w, _ = now_vn.date().isocalendar()
    week_key = f"{iso_y}-W{iso_w:02d}"

    def _check_and_build_weekly():
        conn = get_db_connection()
        try:
            row = conn.execute("SELECT value FROM settings WHERE key = 'tg_last_weekly_digest'").fetchone()
            if row and str(row["value"] or "").strip() == today_iso:
                return ""
            # Skip duplicate weekly digest if Sunday Periodic AI Review already sent for this ISO week
            row_pr = conn.execute("SELECT value FROM settings WHERE key = 'tg_last_periodic_review_weekly'").fetchone()
            if row_pr and str(row_pr["value"] or "").strip() == week_key:
                return ""
        finally:
            conn.close()
        return build_weekly_digest()

    text = await asyncio.to_thread(_check_and_build_weekly)
    if not text:
        return 0
    delivered = False
    for cid in allowed:
        if await send_telegram_message(cid, text):
            delivered = True
    if delivered:
        def _mark_weekly_sent() -> None:
            conn = get_db_connection()
            try:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES ('tg_last_weekly_digest', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (today_iso,),
                )
                conn.commit()
            finally:
                conn.close()

        await asyncio.to_thread(_mark_weekly_sent)
        return 1
    return 0


async def check_and_send_important_gmail(dry_run: bool = False) -> str | int:
    gw_url, _ = _get_gworkspace_config()
    if not gw_url:
        return "Gmail chưa kết nối." if dry_run else 0
    res = await _call_gworkspace({"action": "gmail_recent", "query": "is:unread in:inbox", "limit": 10})
    if not res.get("ok"):
        return f"Lỗi đọc Gmail: {res.get('error')}" if dry_run else 0

    kws = ("hust.edu.vn", "techcombank", "vietcombank", "sepay", "momo", "vnpay", "invoice", "receipt", "billing", "gia hạn", "thanh toán", "học phí")
    msgs = [
        m for m in (res.get("messages") or [])
        if any(k in f"{m.get('from', '')} {m.get('subject', '')} {m.get('snippet', '')}".lower() for k in kws)
    ]
    if dry_run:
        if not msgs:
            return "📭 Không có email quan trọng chưa đọc (trường học / ngân hàng / hóa đơn)."
        return "📬 Email quan trọng chưa đọc:\n" + "\n".join(f"• {m.get('from')}: {m.get('subject')}" for m in msgs[:6])

    token = _get_bot_token()
    allowed = _get_allowed_chat_ids()
    if not token or not allowed or not msgs:
        return 0

    def _load_seen_gmail() -> List[str]:
        conn = get_db_connection()
        try:
            row = conn.execute("SELECT value FROM settings WHERE key = 'tg_notified_gmail'").fetchone()
            return json.loads(row["value"]) if (row and row["value"]) else []
        except Exception:
            return []
        finally:
            conn.close()

    seen = await asyncio.to_thread(_load_seen_gmail)
    seen_set = set(seen)

    new_msgs = []
    for m in msgs:
        key = f"{m.get('date')}||{m.get('subject')}"
        if key not in seen_set:
            new_msgs.append((key, m))
    if not new_msgs:
        return 0

    text = "📬 Email quan trọng mới:\n" + "\n".join(f"• {m.get('from')}\n  {m.get('subject')}" for _, m in new_msgs[:5])
    delivered = False
    for cid in allowed:
        if await send_telegram_message(cid, text):
            delivered = True
    if delivered:
        for k, _ in new_msgs:
            seen.append(k)

        def _save_seen_gmail() -> None:
            conn = get_db_connection()
            try:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES ('tg_notified_gmail', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (json.dumps(seen[-100:]),),
                )
                conn.commit()
            finally:
                conn.close()

        await asyncio.to_thread(_save_seen_gmail)
    return len(new_msgs) if delivered else 0


async def check_and_send_debt_reminders() -> int:
    token = _get_bot_token()
    allowed = _get_allowed_chat_ids()
    if not token or not allowed:
        return 0
    today_iso = _get_vn_today().isoformat()

    def _load_debts_and_notified():
        conn = get_db_connection()
        try:
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT id, person, amount, direction, due_date, note FROM debts WHERE status = 'open' AND due_date != '' AND due_date <= ?",
                    (today_iso,),
                ).fetchall()
            ]
            row = conn.execute("SELECT value FROM settings WHERE key = 'tg_notified_debts'").fetchone()
            try:
                notified = json.loads(row["value"]) if (row and row["value"]) else []
            except Exception:
                notified = []
            return rows, notified
        finally:
            conn.close()

    rows, notified = await asyncio.to_thread(_load_debts_and_notified)
    notified_set = set(notified)
    sent = 0
    for r in rows:
        dkey = f"{r['id']}||{today_iso}"
        if dkey in notified_set:
            continue
        verb = "nợ bạn" if r["direction"] == "owed_to_me" else "bạn cần trả"
        msg = f"🤝 Nhắc khoản vay/mượn đến hạn ({r['due_date']}):\n• {r['person']} ({verb}): {int(float(r['amount'] or 0)):,} VND"
        if r["note"]:
            msg += f"\n• Ghi chú: {r['note']}"
        ok = False
        for cid in allowed:
            if await send_logged_telegram_message(cid, msg, f"[Nhắc nợ #{r['id']}]"):
                ok = True
        if ok:
            notified.append(dkey)
            notified_set.add(dkey)
            sent += 1
    if sent > 0:
        def _save_notified_debts() -> None:
            conn = get_db_connection()
            try:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES ('tg_notified_debts', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (json.dumps(notified[-100:]),),
                )
                conn.commit()
            finally:
                conn.close()

        await asyncio.to_thread(_save_notified_debts)
    return sent


_REMINDER_FAIL_COUNTS: Dict[int, int] = {}


async def check_and_send_quick_reminders() -> int:
    """Send due chat-created quick reminders from telegram_reminders."""
    token = _get_bot_token()
    if not token:
        return 0
    now_tst = int(datetime.datetime.now(VN_TZ).timestamp())

    def _load_due_reminders():
        conn = get_db_connection()
        try:
            rows = conn.execute(
                "SELECT id, chat_id, content, remind_time_str, remind_at_tst FROM telegram_reminders WHERE status = 'pending' AND remind_at_tst <= ? ORDER BY remind_at_tst ASC LIMIT 20",
                (now_tst,),
            ).fetchall()
            return [dict(r) for r in rows]
        except Exception as e:
            logger.debug(f"[QuickReminders] Load error: {e}")
            return []
        finally:
            conn.close()

    rows = await asyncio.to_thread(_load_due_reminders)
    if not rows:
        return 0
    allowed = sorted(_get_allowed_chat_ids())
    sent_ids: List[int] = []
    failed_ids: List[int] = []
    for r in rows:
        rid = int(r["id"])
        raw_cid = str(r["chat_id"] or "").strip()
        target_cid = raw_cid if raw_cid.lstrip("-").isdigit() else (str(allowed[0]) if allowed else "")
        if not target_cid:
            failed_ids.append(rid)
            _REMINDER_FAIL_COUNTS.pop(rid, None)
            continue
        msg = f"⏰ Nhắc nhở ({r['remind_time_str'] or 'đến giờ'}):\n• {r['content']}"
        if await send_logged_telegram_message(target_cid, msg, f"[Nhắc nhở #{rid}]"):
            sent_ids.append(rid)
            _REMINDER_FAIL_COUNTS.pop(rid, None)
        else:
            fails = _REMINDER_FAIL_COUNTS.get(rid, 0) + 1
            _REMINDER_FAIL_COUNTS[rid] = fails
            overdue_sec = now_tst - int(r.get("remind_at_tst") or now_tst)
            if fails >= 3 or overdue_sec > 7200:
                failed_ids.append(rid)
                _REMINDER_FAIL_COUNTS.pop(rid, None)

    if sent_ids or failed_ids:
        def _mark_reminders() -> None:
            conn = get_db_connection()
            try:
                for rid in sent_ids:
                    conn.execute("UPDATE telegram_reminders SET status = 'sent' WHERE id = ?", (rid,))
                for rid in failed_ids:
                    conn.execute("UPDATE telegram_reminders SET status = 'failed' WHERE id = ?", (rid,))
                conn.commit()
            finally:
                conn.close()

        await asyncio.to_thread(_mark_reminders)
    return len(sent_ids)


async def build_and_send_periodic_ai_review(
    period_type: str = "weekly",
    *,
    chat_id: str = "",
    force: bool = False,
) -> Dict[str, Any]:
    """
    Compiles weekly or monthly life metrics across Finance, Todos, Habits, English,
    Health, and Journal, generates an AI narrative review (with deterministic fallback),
    persists to `ai_reviews`, and optionally sends via Telegram.
    """
    ptype = "monthly" if str(period_type or "").strip().lower() == "monthly" else "weekly"
    now_vn = datetime.datetime.now(VN_TZ)
    today_vn = now_vn.date()
    today_iso = today_vn.isoformat()

    if ptype == "monthly":
        period_key = today_vn.strftime("%Y-%m")
        start_iso = today_vn.replace(day=1).isoformat()
        title_label = f"Tổng kết tháng {period_key}"
    else:
        iso_y, iso_w, _ = today_vn.isocalendar()
        period_key = f"{iso_y}-W{iso_w:02d}"
        start_iso = (today_vn - datetime.timedelta(days=6)).isoformat()
        title_label = f"AI Review tuần {period_key} ({start_iso} -> {today_iso})"

    def _collect_metrics() -> Tuple[Dict[str, Any], str]:
        conn = get_db_connection()
        try:
            c = conn.cursor()
            last_row = c.execute(
                "SELECT value FROM settings WHERE key = ?",
                (f"tg_last_periodic_review_{ptype}",),
            ).fetchone()
            last_key = str(last_row["value"] or "") if last_row else ""

            inc = float(
                c.execute(
                    "SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE date >= ? AND date <= ? AND type = 'income' AND category != 'Refund / Excluded'",
                    (start_iso, today_iso),
                ).fetchone()[0]
                or 0
            )
            ref = float(
                c.execute(
                    "SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE date >= ? AND date <= ? AND type = 'income' AND category = 'Refund / Excluded'",
                    (start_iso, today_iso),
                ).fetchone()[0]
                or 0
            )
            raw_exp = float(
                c.execute(
                    "SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE date >= ? AND date <= ? AND type = 'expense'",
                    (start_iso, today_iso),
                ).fetchone()[0]
                or 0
            )
            net_exp = max(0.0, raw_exp - ref)
            top_cats = [
                {"category": str(r["category"]), "amount": round(float(r["t"] or 0))}
                for r in c.execute(
                    "SELECT category, SUM(amount) AS t FROM transactions WHERE date >= ? AND date <= ? AND type = 'expense' GROUP BY category ORDER BY t DESC LIMIT 3",
                    (start_iso, today_iso),
                ).fetchall()
            ]
            todos_done = int(
                c.execute(
                    "SELECT COUNT(*) FROM todos WHERE status = 'completed' AND substr(COALESCE(completed_at, updated_at), 1, 10) >= ? AND substr(COALESCE(completed_at, updated_at), 1, 10) <= ?",
                    (start_iso, today_iso),
                ).fetchone()[0]
                or 0
            )
            todos_open = int(
                c.execute("SELECT COUNT(*) FROM todos WHERE status != 'completed'").fetchone()[0] or 0
            )
            habit_cnt = int(
                c.execute(
                    "SELECT COUNT(*) FROM habit_logs WHERE date >= ? AND date <= ? AND status = 1",
                    (start_iso, today_iso),
                ).fetchone()[0]
                or 0
            )
            en_cnt = int(
                c.execute(
                    "SELECT COUNT(*) FROM english_sessions WHERE date >= ? AND date <= ?",
                    (start_iso, today_iso),
                ).fetchone()[0]
                or 0
            )
            h_row = c.execute(
                "SELECT ROUND(AVG(NULLIF(steps, 0)), 0) AS avg_steps, ROUND(AVG(NULLIF(sleep_minutes, 0)), 0) AS avg_sleep FROM health_metrics WHERE date >= ? AND date <= ?",
                (start_iso, today_iso),
            ).fetchone()
            avg_steps = int(float(h_row["avg_steps"] or 0)) if h_row else 0
            avg_sleep_min = int(float(h_row["avg_sleep"] or 0)) if h_row else 0

            journal_cnt = 0
            try:
                journal_cnt = int(
                    c.execute(
                        "SELECT COUNT(*) FROM journal_entries WHERE date >= ? AND date <= ?",
                        (start_iso, today_iso),
                    ).fetchone()[0]
                    or 0
                )
            except Exception:
                journal_cnt = 0

            key_row = c.execute("SELECT value FROM settings WHERE key = 'openrouter_api_key'").fetchone()
            or_key = str(key_row["value"] or "").strip() if key_row else ""
            if not or_key:
                or_key = (os.environ.get("OPENROUTER_API_KEY") or "").strip()

            metrics = {
                "period_type": ptype,
                "period_key": period_key,
                "start_date": start_iso,
                "end_date": today_iso,
                "income": round(inc),
                "expense": round(net_exp),
                "net_cashflow": round(inc - net_exp),
                "top_categories": top_cats,
                "todos_completed": todos_done,
                "todos_pending": todos_open,
                "habit_checkins": habit_cnt,
                "english_sessions": en_cnt,
                "avg_steps": avg_steps,
                "avg_sleep_hours": round(avg_sleep_min / 60.0, 1) if avg_sleep_min > 0 else 0.0,
                "journal_entries": journal_cnt,
                "_already_sent": (last_key == period_key),
            }
            return metrics, or_key
        finally:
            conn.close()

    metrics, or_key = await asyncio.to_thread(_collect_metrics)
    if metrics.pop("_already_sent", False) and not force and not chat_id:
        return {"period_type": ptype, "period_key": period_key, "skipped": True, "sent": 0}

    top_str = ", ".join(f"{t['category']} ({t['amount']:,}đ)" for t in metrics["top_categories"]) or "Chưa có chi tiêu"
    fallback_lines = [
        f"✨ {title_label}",
        f"• Tài chính: Thu +{metrics['income']:,}đ | Chi -{metrics['expense']:,}đ | Ròng {metrics['net_cashflow']:+,}đ",
        f"• Top chi tiêu: {top_str}",
        f"• Công việc: Hoàn thành {metrics['todos_completed']} task (còn {metrics['todos_pending']} việc mở)",
        f"• Kỷ luật: {metrics['habit_checkins']} lượt habit • {metrics['english_sessions']} buổi Speaking • {metrics['journal_entries']} nhật ký",
        f"• Sức khỏe TB: {metrics['avg_steps']:,} bước/ngày • {metrics['avg_sleep_hours']}h ngủ",
    ]
    summary_text = "\n".join(fallback_lines)

    if or_key:
        sp = (
            "You are a warm, insightful personal AI coach for a HUST student. "
            "Write a concise Vietnamese periodic review based strictly on the provided metrics. "
            "No markdown asterisks or hashtags; use bullet points and plain text. "
            "Return JSON: {\"summary\": \"...\"} (under 180 words, highlighting 1 win, 1 spending/habit pattern, and 1 actionable focus for next period)."
        )
        up = f"Period: {title_label}\nMetrics JSON:\n{json.dumps(metrics, ensure_ascii=False)}"
        try:
            ai_res = await call_openrouter_json_async(
                sp,
                up,
                api_key=or_key,
                feature="periodic_review",
                temperature=0.45,
                max_tokens=700,
            )
            ai_sum = str((ai_res or {}).get("summary") or "").strip()
            if ai_sum:
                summary_text = f"✨ {title_label}\n\n{ai_sum}"
        except Exception as exc:
            logger.debug(f"[PeriodicReview] LLM generation skipped: {exc}")

    def _persist_review() -> None:
        conn = get_db_connection()
        try:
            try:
                conn.execute(
                    """
                    INSERT INTO ai_reviews (period_type, period_key, summary_text, metrics_json)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(period_type, period_key) DO UPDATE SET
                        summary_text = excluded.summary_text,
                        metrics_json = excluded.metrics_json,
                        created_at = CURRENT_TIMESTAMP
                    """,
                    (ptype, period_key, summary_text, json.dumps(metrics, ensure_ascii=False)),
                )
            except Exception:
                pass
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (f"tg_last_periodic_review_{ptype}", period_key),
            )
            conn.commit()
        finally:
            conn.close()

    await asyncio.to_thread(_persist_review)

    sent_count = 0
    token = _get_bot_token()
    targets = [str(chat_id).strip()] if str(chat_id or "").strip() else [str(c) for c in sorted(_get_allowed_chat_ids())]
    if token and targets:
        for cid in targets:
            if cid.lstrip("-").isdigit() and await send_logged_telegram_message(cid, summary_text, f"[PeriodicReview {period_key}]"):
                sent_count += 1

    return {
        "period_type": ptype,
        "period_key": period_key,
        "summary_text": summary_text,
        "metrics": metrics,
        "sent": sent_count,
    }


async def check_and_send_periodic_ai_review() -> int:
    """
    Sends scheduled weekly AI Review (Sunday 20:00–22:30 VN) and monthly AI Review
    (last day of month 20:00–22:30 VN), deduplicated per period_key.
    """
    now_vn = datetime.datetime.now(VN_TZ)
    mins = now_vn.hour * 60 + now_vn.minute
    if not (20 * 60 <= mins <= 22 * 60 + 30):
        return 0

    total_sent = 0
    if now_vn.weekday() == 6:
        res_w = await build_and_send_periodic_ai_review("weekly")
        total_sent += int(res_w.get("sent") or 0)

    last_dom = calendar.monthrange(now_vn.year, now_vn.month)[1]
    if now_vn.day == last_dom:
        res_m = await build_and_send_periodic_ai_review("monthly")
        total_sent += int(res_m.get("sent") or 0)

    return total_sent


def _extract_actionable_email_candidates(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Heuristic extraction of deadlines/fees/exams from email subject + snippet (#30)."""
    candidates: List[Dict[str, Any]] = []
    action_kws = (
        "hạn", "deadline", "học phí", "hoc phi", "lịch thi", "lich thi",
        "hóa đơn", "hoa don", "thanh toán", "thanh toan", "gia hạn", "nộp", "nop",
        "exam", "due", "invoice", "payment", "registration", "đăng ký",
    )
    for m in (messages or []):
        subj = str(m.get("subject") or "").strip()
        snip = str(m.get("snippet") or "").strip()
        frm = str(m.get("from") or "").strip()
        blob = f"{subj} {snip}".lower()
        if not subj or not any(k in blob for k in action_kws):
            continue
        m_date = re.search(r"(\d{4}-\d{2}-\d{2})|(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?", f"{subj} {snip}")
        date_iso = ""
        if m_date:
            if m_date.group(1):
                date_iso = m_date.group(1)
            else:
                dd, mm = int(m_date.group(2)), int(m_date.group(3))
                yy = int(m_date.group(4)) if m_date.group(4) else _get_vn_today().year
                if yy < 100:
                    yy += 2000
                try:
                    date_iso = datetime.date(yy, mm, dd).isoformat()
                except Exception:
                    date_iso = ""
        kind = "exam" if any(k in blob for k in ("lịch thi", "lich thi", "exam")) else "deadline"
        candidates.append({
            "subject": subj[:160],
            "from": frm[:80],
            "snippet": snip[:240],
            "date": date_iso or _get_vn_today().isoformat(),
            "kind": kind,
            "message_key": f"{m.get('date') or ''}||{subj}",
        })
    return candidates[:6]


async def scan_actionable_emails(chat_id: str = "", max_send: int = 3) -> Dict[str, Any]:
    """Scan unread Gmail messages for actionable deadlines/exams/fees and send 1-tap Telegram cards (#30)."""
    gw_url, _ = _get_gworkspace_config()
    if not gw_url:
        return {"ok": False, "items": [], "sent": 0, "error": "Gmail chưa kết nối."}
    res = await _call_gworkspace({"action": "gmail_recent", "query": "is:unread in:inbox", "limit": 12})
    if not res.get("ok"):
        return {"ok": False, "items": [], "sent": 0, "error": str(res.get("error") or "Gmail error")}

    msgs = res.get("messages") or []
    items = _extract_actionable_email_candidates(msgs)
    if not items:
        return {"ok": True, "items": [], "sent": 0}

    token = _get_bot_token()
    targets = [str(chat_id).strip()] if str(chat_id or "").strip() else [str(c) for c in sorted(_get_allowed_chat_ids())]
    sent_count = 0
    if token and targets:
        import secrets as _sec_em
        import app.ai.telegram_bot as _tb
        for it in items[:max_send]:
            tok = _sec_em.token_hex(5)
            payload = {
                "title": it["subject"],
                "date": it["date"],
                "kind": it["kind"],
                "notes": f"Từ: {it['from']}\n{it['snippet']}",
            }
            _tb._pending_set(_tb._PENDING_EMAIL_ACTIONS, "email_item", tok, payload, ttl_sec=86400.0)
            await asyncio.to_thread(_tb._save_pending_action_db, tok, "email_item", targets[0], payload, 86400.0)
            msg_txt = (
                f"📧 Email cần xử lý ({it['date']}):\n"
                f"• Tiêu đề: {it['subject']}\n"
                f"• Từ: {it['from']}"
            )
            kb = {
                "inline_keyboard": [[
                    {"text": "✅ Thêm Todo", "callback_data": f"emailtodo:{tok}"},
                    {"text": "📅 Thêm Lịch", "callback_data": f"emailevent:{tok}"},
                ]]
            }
            for cid in targets:
                if cid.lstrip("-").isdigit() and await send_telegram_message(cid, msg_txt, reply_markup=kb):
                    sent_count += 1
    return {"ok": True, "items": items, "sent": sent_count}


async def check_and_send_smart_alight_reminders() -> int:
    """Detect active commute sessions parked near a saved place anchor and send 1-tap alight button (#38)."""
    token = _get_bot_token()
    allowed = [str(c) for c in sorted(_get_allowed_chat_ids())]
    if not token or not allowed:
        return 0

    def _find_stale() -> List[Dict[str, Any]]:
        from app.routers.commute import detect_stale_alight_candidates
        conn = get_db_connection()
        try:
            cands = detect_stale_alight_candidates(conn)
            row = conn.execute("SELECT value FROM settings WHERE key = 'tg_notified_alight_sessions'").fetchone()
            seen = json.loads(row["value"]) if (row and row["value"]) else []
            seen_set = set(str(x) for x in seen)
            fresh = [c for c in cands if str(c.get("session_id")) not in seen_set]
            return fresh
        except Exception:
            return []
        finally:
            conn.close()

    candidates = await asyncio.to_thread(_find_stale)
    if not candidates:
        return 0

    sent_ids: List[str] = []
    for cand in candidates[:3]:
        sid = int(cand["session_id"])
        place_lbl = str(cand.get("near_place") or cand.get("destination") or "điểm đến")
        dist_m = int(round(float(cand.get("distance_m") or 0)))
        line_lbl = str(cand.get("line_name") or cand.get("transport_mode") or "chuyến đi")
        msg = (
            f"🛑 Bạn có đang kết thúc chuyến {line_lbl} gần {place_lbl} (cách {dist_m}m) không?\n"
            f"Bấm nút bên dưới để chốt xuống xe ngay:"
        )
        kb = {
            "inline_keyboard": [[
                {"text": "🛑 Kết thúc chuyến đi", "callback_data": f"alighttrip:{sid}"},
            ]]
        }
        delivered = False
        for cid in allowed:
            if await send_telegram_message(cid, msg, reply_markup=kb):
                delivered = True
        if delivered:
            sent_ids.append(str(sid))

    if sent_ids:
        def _mark_alight() -> None:
            conn = get_db_connection()
            try:
                row = conn.execute("SELECT value FROM settings WHERE key = 'tg_notified_alight_sessions'").fetchone()
                seen = json.loads(row["value"]) if (row and row["value"]) else []
                for sid in sent_ids:
                    if sid not in seen:
                        seen.append(sid)
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES ('tg_notified_alight_sessions', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (json.dumps(seen[-50:]),),
                )
                conn.commit()
            except Exception:
                pass
            finally:
                conn.close()

        await asyncio.to_thread(_mark_alight)
    return len(sent_ids)


async def check_and_send_system_alerts(cooldown_sec: float = 21600.0) -> int:
    """
    Checks stale SePay/Health webhooks (>48h), ledger balance drift, and AI error spikes,
    sending a single cooldown-gated Telegram digest alert (#49).
    """
    token = _get_bot_token()
    allowed = [str(c) for c in sorted(_get_allowed_chat_ids())]
    if not token or not allowed:
        return 0

    import time as _time_mod
    now_e = _time_mod.time()

    def _collect_alerts() -> List[str]:
        conn = get_db_connection()
        try:
            r_cd = conn.execute("SELECT value FROM settings WHERE key = 'tg_last_system_alert_ts'").fetchone()
            if r_cd and r_cd["value"]:
                try:
                    last_ts = float(r_cd["value"])
                    if (now_e - last_ts) < cooldown_sec:
                        return []
                except Exception:
                    pass

            alerts: List[str] = []
            try:
                from app import maintenance as _maint_mod
                fn_sa = getattr(_maint_mod, "compute_system_alerts", None)
                if callable(fn_sa):
                    res_a = fn_sa(conn)
                    raw_list = res_a.get("alerts") if isinstance(res_a, dict) else (res_a if isinstance(res_a, list) else [])
                    for item in raw_list:
                        if isinstance(item, dict) and item.get("message"):
                            alerts.append(str(item["message"]))
                        elif isinstance(item, str) and item.strip():
                            alerts.append(item.strip())
            except Exception:
                pass

            if not alerts:
                # Safe local checks (AI error spike; health staleness is handled once/24h by check_and_send_sync_staleness_alert)
                try:
                    err_row = conn.execute(
                        "SELECT COUNT(*) FROM ai_usage_logs WHERE success = 0 AND created_at >= datetime('now', '-24 hours')"
                    ).fetchone()
                    err_cnt = int(err_row[0] or 0) if err_row else 0
                    if err_cnt >= 5:
                        alerts.append(f"OpenRouter/AI ghi nhận {err_cnt} lỗi trong 24h gần nhất.")
                except Exception:
                    pass

            try:
                from app.ai.ai_tools import detect_balance_drift_and_refund_pairs
                aud = detect_balance_drift_and_refund_pairs(conn, _get_vn_today().isoformat())
                ba = aud.get("balance_audit") or {}
                if ba.get("has_drift"):
                    alerts.append(
                        f"Lệch số dư SePay {int(ba.get('diff', 0)):+,} VND (gõ /audit để xem chi tiết)."
                    )
            except Exception:
                pass

            return alerts[:5]
        finally:
            conn.close()

    alert_msgs = await asyncio.to_thread(_collect_alerts)
    if not alert_msgs:
        return 0

    body = "🚨 Cảnh báo hệ thống Life Hub OS:\n" + "\n".join(f"• {a}" for a in alert_msgs)
    sent = 0
    for cid in allowed:
        if cid.lstrip("-").isdigit() and await send_logged_telegram_message(cid, body, "[SystemAlert]"):
            sent += 1

    if sent > 0:
        def _save_cd() -> None:
            conn = get_db_connection()
            try:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES ('tg_last_system_alert_ts', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (str(now_e),),
                )
                conn.commit()
            finally:
                conn.close()

        await asyncio.to_thread(_save_cd)
    return sent


async def check_and_send_sync_staleness_alert() -> int:
    """Alert once per 24h during daytime VN hours if OwnTracks GPS or Health/Mi Band stops syncing >28h."""
    token = _get_bot_token()
    allowed = _get_allowed_chat_ids()
    if not token or not allowed:
        return 0

    now_vn = datetime.datetime.now(VN_TZ)
    if not (8 <= now_vn.hour <= 21):
        return 0
    now_e = now_vn.timestamp()

    def _check_stale() -> List[Tuple[str, str]]:
        conn = get_db_connection()
        try:
            def _last_alert_ts(key: str) -> float:
                row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
                try:
                    return float(row[0]) if row and row[0] else 0.0
                except Exception:
                    return 0.0

            alerts: List[Tuple[str, str]] = []
            # OwnTracks GPS check
            ot_row = conn.execute("SELECT MAX(tst) FROM location_points").fetchone()
            ot_max = int(ot_row[0]) if ot_row and ot_row[0] else 0
            if ot_max > 0:
                ot_age_h = (now_e - ot_max) / 3600.0
                if ot_age_h > 28.0 and (now_e - _last_alert_ts("sync_stale_alert_owntracks")) >= 86400.0:
                    alerts.append((
                        "sync_stale_alert_owntracks",
                        f"📍 OwnTracks GPS ngừng đồng bộ khoảng {ot_age_h:.0f} giờ rồi. Bạn mở lại app kiểm tra kết nối nhé.",
                    ))

            # Mi Band / Health check
            hl_row = conn.execute("SELECT MAX(date) FROM health_metrics").fetchone()
            hl_date = str(hl_row[0] or "")[:10] if hl_row and hl_row[0] else ""
            if hl_date:
                d_obj = datetime.date.fromisoformat(hl_date)
                end_dt = datetime.datetime.combine(d_obj, datetime.time(23, 59, 59), tzinfo=VN_TZ)
                hl_age_h = (now_vn - end_dt).total_seconds() / 3600.0
                if hl_age_h > 28.0 and (now_e - _last_alert_ts("sync_stale_alert_health")) >= 86400.0:
                    alerts.append((
                        "sync_stale_alert_health",
                        f"⌚ Dữ liệu Sức khỏe / Mi Band chưa cập nhật từ {hl_date} ({hl_age_h:.0f} giờ). Nhớ đồng bộ lại nhé.",
                    ))
            return alerts
        finally:
            conn.close()

    alerts = await asyncio.to_thread(_check_stale)
    if not alerts:
        return 0

    body = "⏱️ Nhắc nhở đồng bộ thiết bị:\n" + "\n".join(f"• {msg}" for _, msg in alerts)
    sent = 0
    for cid in allowed:
        if cid.lstrip("-").isdigit() and await send_logged_telegram_message(cid, body, "[SyncStaleAlert]"):
            sent += 1

    if sent > 0:
        def _save_ts() -> None:
            conn = get_db_connection()
            try:
                for key, _ in alerts:
                    conn.execute(
                        "INSERT INTO settings (key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (key, str(now_e)),
                    )
                conn.commit()
            finally:
                conn.close()

        await asyncio.to_thread(_save_ts)
    return sent


async def check_and_send_daily_data_audit() -> int:
    """Run read-only 7-check data integrity audit once daily after 21:15 VN and alert only if issues exist."""
    token = _get_bot_token()
    allowed = _get_allowed_chat_ids()
    if not token or not allowed:
        return 0

    now_vn = datetime.datetime.now(VN_TZ)
    if (now_vn.hour, now_vn.minute) < (21, 15):
        return 0
    today_iso = now_vn.date().isoformat()

    def _run_if_due() -> Optional[Dict[str, Any]]:
        conn = get_db_connection()
        try:
            row = conn.execute("SELECT value FROM settings WHERE key = 'daily_data_audit_last_date'").fetchone()
            if row and str(row[0] or "").strip() == today_iso:
                return None
            from app.core.data_audit import run_daily_data_integrity_audit
            report = run_daily_data_integrity_audit(conn)
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('daily_data_audit_last_date', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (today_iso,),
            )
            conn.commit()
            return report
        finally:
            conn.close()

    report = await asyncio.to_thread(_run_if_due)
    if not report or int(report.get("total_issues") or 0) == 0:
        return 0

    total = int(report["total_issues"])
    top_items = report.get("items") or []
    lines = [f"🩺 Báo cáo kiểm tra dữ liệu ngày {today_iso}: phát hiện {total} điểm cần rà soát"]
    for it in top_items[:8]:
        lines.append(f"• {it.get('summary', '')}")
    if len(top_items) > 8:
        lines.append(f"... và {len(top_items) - 8} mục khác (xem trong Settings → Data Integrity Audit).")
    body = "\n".join(lines)

    sent = 0
    for cid in allowed:
        if cid.lstrip("-").isdigit() and await send_logged_telegram_message(cid, body, "[DailyDataAudit]"):
            sent += 1
    return sent


from app.ai.telegram_bot import (  # noqa: E402, F401
    _build_habits_list,
    _call_gworkspace,
    _get_allowed_chat_ids,
    _get_bot_token,
    _get_gworkspace_config,
    _get_vn_today,
    build_habits_checkin_keyboard,
    send_logged_telegram_message,
    send_telegram_message,
)
