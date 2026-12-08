import asyncio
import datetime
import logging
from typing import Any, Dict, List, Optional, Tuple

from app.config import get_setting
from app.database import get_db_connection

logger = logging.getLogger("life_hub.daily_journal")
VN_TZ = datetime.timezone(datetime.timedelta(hours=7))


def add_daily_activity_log(
    content: str,
    date_iso: Optional[str] = None,
    time_hhmm: Optional[str] = None,
    source: str = "telegram",
) -> Dict[str, Any]:
    now_vn = datetime.datetime.now(VN_TZ)
    d_str = (date_iso or "").strip()[:10] or now_vn.strftime("%Y-%m-%d")
    t_str = (time_hhmm or "").strip()[:5] or now_vn.strftime("%H:%M")
    clean = (content or "").strip()
    if not clean:
        raise ValueError("Activity content is required")

    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute(
            "INSERT INTO daily_activity_logs (date, time, content, source) VALUES (?, ?, ?, ?)",
            (d_str, t_str, clean, source),
        )
        new_id = c.lastrowid
        conn.commit()
        return {"id": int(new_id) if new_id else None, "date": d_str, "time": t_str, "content": clean, "source": source}
    finally:
        conn.close()


async def synthesize_and_save_daily_journal(date_iso: Optional[str] = None) -> Tuple[str, Dict[str, Any]]:
    """Aggregate today's activity logs, completed tasks, habits, route, English & spending into journal_entries."""
    today_vn = datetime.datetime.now(VN_TZ).date()
    target_date = (date_iso or "").strip()[:10] or today_vn.isoformat()
    conn = get_db_connection()
    try:
        c = conn.cursor()
        logs = [
            dict(r)
            for r in c.execute(
                "SELECT time, content FROM daily_activity_logs WHERE date = ? ORDER BY time ASC, id ASC",
                (target_date,),
            ).fetchall()
        ]
        done_todos = [
            dict(r)
            for r in c.execute(
                "SELECT title, category FROM todos WHERE status = 'completed' AND (substr(completed_at, 1, 10) = ? OR (completed_at IS NULL AND due_date = ?))",
                (target_date, target_date),
            ).fetchall()
        ]
        pending_todos = [
            dict(r)
            for r in c.execute(
                "SELECT title, priority FROM todos WHERE status != 'completed' ORDER BY due_date ASC, id ASC LIMIT 8"
            ).fetchall()
        ]
        total_habits = int(c.execute("SELECT COUNT(*) FROM habits").fetchone()[0] or 0)
        done_habits = [
            str(r["name"])
            for r in c.execute(
                "SELECT h.name FROM habits h JOIN habit_logs hl ON hl.habit_id = h.id WHERE hl.date = ? AND hl.status = 1",
                (target_date,),
            ).fetchall()
        ]
        eng_cnt = int(c.execute("SELECT COUNT(*) FROM english_sessions WHERE date = ?", (target_date,)).fetchone()[0] or 0)
        exp_raw = float(c.execute("SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE date = ? AND type = 'expense'", (target_date,)).fetchone()[0] or 0)
        ref_amt = float(c.execute("SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE date = ? AND type = 'income' AND category = 'Refund / Excluded'", (target_date,)).fetchone()[0] or 0)
        net_exp = max(0.0, exp_raw - ref_amt)
        inc_amt = float(c.execute("SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE date = ? AND type = 'income' AND category != 'Refund / Excluded'", (target_date,)).fetchone()[0] or 0)

        try:
            from app.routers.location import compute_day_route_summary
            loc_sum = compute_day_route_summary(conn, target_date)
        except Exception:
            loc_sum = {"total_km": 0.0, "stops": []}

        existing_j = c.execute("SELECT title, content, mood, gratitude, improvement FROM journal_entries WHERE date = ?", (target_date,)).fetchone()
    finally:
        conn.close()

    timeline_lines = [f"• {lg['time']}: {lg['content']}" for lg in logs]
    done_lines = [f"• {t['title']}" for t in done_todos]
    stops_txt = ", ".join(f"{s['place_name']} ({s['start_time']}–{s['end_time']})" for s in (loc_sum.get("stops") or [])[:5])

    title = f"Nhật ký ngày {target_date[8:10]}/{target_date[5:7]}/{target_date[:4]}"
    mood = "good"
    parts: List[str] = []
    if timeline_lines:
        parts.append("Dòng thời gian trong ngày:\n" + "\n".join(timeline_lines))
    if done_lines:
        parts.append("Việc đã hoàn thành:\n" + "\n".join(done_lines))
    parts.append(
        "Tổng kết chỉ số:\n"
        f"• Thói quen: {len(done_habits)}/{total_habits}" + (f" ({', '.join(done_habits)})" if done_habits else "") + "\n"
        f"• Di chuyển: {float(loc_sum.get('total_km') or 0):.2f} km" + (f" • Điểm dừng: {stops_txt}" if stops_txt else "") + "\n"
        f"• Luyện nói Tiếng Anh: {eng_cnt} buổi\n"
        f"• Tài chính hôm nay: Chi {int(net_exp):,} VND | Thu {int(inc_amt):,} VND"
    )
    content = "\n\n".join(parts)
    gratitude = f"Hoàn thành {len(done_todos)} việc và {len(done_habits)} thói quen trong ngày."
    improvement = (
        f"Còn {len(pending_todos)} việc chưa xong để ưu tiên cho ngày mai."
        if pending_todos
        else "Giữ vững nhịp độ hiện tại."
    )

    openrouter_key = get_setting("OPENROUTER_API_KEY", "openrouter_api_key")
    if openrouter_key:
        try:
            from app.ai.speaking_assessor import _call_openrouter_json
            sp = (
                "Bạn là trợ lý tổng hợp nhật ký cuối ngày cho Life Hub OS. "
                "Dựa trên dữ liệu thực tế trong ngày (dòng thời gian hoạt động, việc đã làm, thói quen, di chuyển, chi tiêu), "
                "hãy viết một trang nhật ký tiếng Việt ngắn gọn, tự nhiên, sâu sắc (KHÔNG dùng dấu ** hay *). "
                "Trả về JSON: {\"title\": \"Tiêu đề ngắn gọn\", \"mood\": \"great|good|neutral|stressed|tired\", "
                "\"content\": \"Đoạn tổng kết mạch lạc kèm các mốc giờ quan trọng\", "
                "\"gratitude\": \"1 câu điều tích cực/biết ơn hôm nay\", "
                "\"improvement\": \"1 câu điều cần cải thiện ngày mai\"}."
            )
            up = (
                f"Ngày: {target_date}\n"
                f"Nhật ký nhanh trong ngày: {logs}\n"
                f"Việc đã xong: {done_todos}\n"
                f"Việc còn tồn: {pending_todos}\n"
                f"Thói quen: {len(done_habits)}/{total_habits} ({done_habits})\n"
                f"Di chuyển: {loc_sum.get('total_km', 0)} km, Điểm dừng: {stops_txt}\n"
                f"Tiếng Anh: {eng_cnt} buổi | Chi: {int(net_exp):,} VND, Thu: {int(inc_amt):,} VND\n"
                f"Ghi chú cũ (nếu có): {dict(existing_j) if existing_j else 'None'}"
            )
            ai_res = await asyncio.to_thread(_call_openrouter_json, sp, up, openrouter_key)
            if isinstance(ai_res, dict) and str(ai_res.get("content") or "").strip():
                title = str(ai_res.get("title") or title).replace("**", "").strip()
                m_val = str(ai_res.get("mood") or "good").strip().lower()
                mood = m_val if m_val in ("great", "good", "neutral", "stressed", "tired") else "good"
                content = str(ai_res.get("content") or content).replace("**", "").strip()
                gratitude = str(ai_res.get("gratitude") or gratitude).replace("**", "").strip()
                improvement = str(ai_res.get("improvement") or improvement).replace("**", "").strip()
        except Exception as e:
            logger.debug(f"[Journal Synthesis] AI fallback to deterministic: {e}")

    conn = get_db_connection()
    diary_ticked: List[str] = []
    try:
        c = conn.cursor()
        c.execute(
            """
            INSERT INTO journal_entries (date, title, content, mood, gratitude, improvement, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(date) DO UPDATE SET
                title = excluded.title,
                content = excluded.content,
                mood = excluded.mood,
                gratitude = excluded.gratitude,
                improvement = excluded.improvement,
                updated_at = CURRENT_TIMESTAMP
            """,
            (target_date, title, content, mood, gratitude, improvement),
        )
        diary_ticked = auto_tick_diary_habit(conn, target_date)
        conn.commit()
        saved = dict(c.execute("SELECT * FROM journal_entries WHERE date = ?", (target_date,)).fetchone())
    finally:
        conn.close()

    try:
        from app.main import sync_manager
        sync_manager.broadcast({
            "event": "data_changed",
            "tab": "journal",
            "action": "save",
            "date": target_date,
            "timestamp": datetime.datetime.now().isoformat(),
        })
    except Exception:
        pass

    tick_note = f"\n✅ Đã tự động tích habit: {', '.join(diary_ticked)}" if diary_ticked else ""
    tg_msg = (
        f"📓 Đã tổng hợp & lưu vào tab Journal ({target_date}):\n"
        f"• {title}\n\n"
        f"{content}\n\n"
        f"✨ Điểm tích cực: {gratitude}\n"
        f"🎯 Ngày mai: {improvement}"
        f"{tick_note}"
    )
    return tg_msg, saved


def auto_tick_diary_habit(conn, target_date: str) -> List[str]:
    """Auto-tick any diary/journal habit (e.g. 'keep diary') for target_date."""
    ticked: List[str] = []
    try:
        habits = conn.execute("SELECT id, name FROM habits").fetchall()
    except Exception:
        return ticked
    for h in habits:
        h_name = str(h["name"] or "")
        n = h_name.lower()
        if any(k in n for k in ("diary", "journal", "nhật ký")):
            try:
                exists = conn.execute(
                    "SELECT 1 FROM habit_logs WHERE habit_id = ? AND date = ?",
                    (h["id"], target_date),
                ).fetchone()
                if not exists:
                    conn.execute(
                        "DELETE FROM deleted_records WHERE table_name = 'habit_logs' AND record_uid LIKE ?",
                        (f"%||{target_date}",),
                    )
                    conn.execute(
                        "INSERT OR IGNORE INTO habit_logs (habit_id, date, status) VALUES (?, ?, 1)",
                        (h["id"], target_date),
                    )
                    conn.execute(
                        "UPDATE habits SET streak = streak + 1, best_streak = MAX(best_streak, streak + 1), updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (h["id"],),
                    )
                    ticked.append(h_name)
            except Exception:
                continue
    return ticked
