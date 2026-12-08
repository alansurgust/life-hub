import datetime
from typing import Any, Dict, List, Optional

from app.routers.budgets import compute_budgets_for_month

VN_TZ = datetime.timezone(datetime.timedelta(hours=7))


def compute_weekly_life_score(conn, today_vn: Optional[datetime.date] = None) -> Dict[str, Any]:
    """Compute a 0-100 Weekly Life Score across 5 pillars (20 pts each) over the past 7 days."""
    today = today_vn or datetime.datetime.now(VN_TZ).date()
    start_7d = (today - datetime.timedelta(days=6)).isoformat()
    today_iso = today.isoformat()
    month_iso = today.strftime("%Y-%m")
    c = conn.cursor()

    # 1. Habits (20 pts): done_logs / (total_habits * 7)
    total_habits = int(c.execute("SELECT COUNT(*) FROM habits").fetchone()[0] or 0)
    done_logs = int(
        c.execute(
            "SELECT COUNT(*) FROM habit_logs WHERE date >= ? AND date <= ? AND status = 1",
            (start_7d, today_iso),
        ).fetchone()[0]
        or 0
    )
    habit_ratio = min(1.0, done_logs / max(1, total_habits * 7)) if total_habits > 0 else 0.5
    habit_pts = round(habit_ratio * 20.0, 1)

    # 2. Tasks & Study (20 pts): completed in last 7d vs overdue
    done_tasks = int(
        c.execute(
            "SELECT COUNT(*) FROM todos WHERE status = 'completed' AND (substr(completed_at, 1, 10) >= ? OR due_date >= ?)",
            (start_7d, start_7d),
        ).fetchone()[0]
        or 0
    )
    overdue_tasks = int(
        c.execute(
            "SELECT COUNT(*) FROM todos WHERE status != 'completed' AND due_date != '' AND due_date < ?",
            (today_iso,),
        ).fetchone()[0]
        or 0
    )
    task_pts = round(max(0.0, min(20.0, 8.0 + done_tasks * 2.5 - overdue_tasks * 1.5)), 1)

    # 3. Finance & Budget Discipline (20 pts)
    budgets = compute_budgets_for_month(conn, month_iso)
    set_budgets = [b for b in budgets if b["monthly_limit"] > 0]
    if set_budgets:
        over_cnt = sum(1 for b in set_budgets if b["status"] == "exceeded")
        warn_cnt = sum(1 for b in set_budgets if b["status"] == "warning")
        fin_pts = round(max(0.0, 20.0 - over_cnt * 5.0 - warn_cnt * 2.0), 1)
    else:
        fin_pts = 15.0

    # 4. English SpeakUp & Vocab (20 pts): 7d sessions + vocab count
    eng_7d = int(
        c.execute(
            "SELECT COUNT(*) FROM english_sessions WHERE date >= ? AND date <= ?",
            (start_7d, today_iso),
        ).fetchone()[0]
        or 0
    )
    vocab_7d = int(
        c.execute(
            "SELECT COUNT(*) FROM english_vocab WHERE date_added >= ? AND date_added <= ?",
            (start_7d, today_iso),
        ).fetchone()[0]
        or 0
    )
    eng_pts = round(min(20.0, eng_7d * 4.0 + vocab_7d * 1.0), 1)

    # 5. Journal, Activity Logs & Movement (20 pts)
    j_7d = int(
        c.execute(
            "SELECT COUNT(*) FROM journal_entries WHERE date >= ? AND date <= ?",
            (start_7d, today_iso),
        ).fetchone()[0]
        or 0
    )
    logs_7d = int(
        c.execute(
            "SELECT COUNT(*) FROM daily_activity_logs WHERE date >= ? AND date <= ?",
            (start_7d, today_iso),
        ).fetchone()[0]
        or 0
    )
    gps_days = int(
        c.execute(
            "SELECT COUNT(DISTINCT date) FROM location_points WHERE date >= ? AND date <= ?",
            (start_7d, today_iso),
        ).fetchone()[0]
        or 0
    )
    life_pts = round(min(20.0, j_7d * 3.0 + min(6.0, logs_7d * 0.5) + min(5.0, gps_days * 1.0)), 1)

    total_score = round(habit_pts + task_pts + fin_pts + eng_pts + life_pts, 1)
    return {
        "week_start": start_7d,
        "week_end": today_iso,
        "total_score": total_score,
        "pillars": {
            "habits": {"score": habit_pts, "max": 20, "done_logs": done_logs, "total_habits": total_habits},
            "tasks": {"score": task_pts, "max": 20, "done": done_tasks, "overdue": overdue_tasks},
            "finance": {"score": fin_pts, "max": 20, "budgets_tracked": len(set_budgets)},
            "english": {"score": eng_pts, "max": 20, "sessions_7d": eng_7d, "vocab_7d": vocab_7d},
            "journal_routes": {"score": life_pts, "max": 20, "journals_7d": j_7d, "logs_7d": logs_7d, "gps_days": gps_days},
        },
    }


def format_weekly_life_score_text(data: Dict[str, Any]) -> str:
    p = data["pillars"]
    score = data["total_score"]
    if score >= 85:
        badge = "Xuất sắc"
    elif score >= 70:
        badge = "Tốt"
    elif score >= 50:
        badge = "Khá ổn"
    else:
        badge = "Cần bứt tốc"

    lines: List[str] = [
        f"🏆 Weekly Life Score ({data['week_start']} → {data['week_end']})",
        f"• Tổng điểm tuần: {score:.1f}/100 ({badge})",
        "",
        f"1. Thói quen: {p['habits']['score']:.1f}/20 ({p['habits']['done_logs']} lượt check-in)",
        f"2. Công việc & Học tập: {p['tasks']['score']:.1f}/20 ({p['tasks']['done']} xong, {p['tasks']['overdue']} quá hạn)",
        f"3. Kỷ luật Tài chính: {p['finance']['score']:.1f}/20",
        f"4. Tiếng Anh SpeakUp: {p['english']['score']:.1f}/20 ({p['english']['sessions_7d']} buổi nói, {p['english']['vocab_7d']} từ mới)",
        f"5. Nhật ký & Lộ trình: {p['journal_routes']['score']:.1f}/20 ({p['journal_routes']['journals_7d']} journal, {p['journal_routes']['gps_days']} ngày GPS)",
    ]
    return "\n".join(lines)
