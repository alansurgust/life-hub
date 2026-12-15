from __future__ import annotations

import datetime
from typing import Any, Dict, List, Optional

from app.routers.budgets import compute_budgets_for_month

VN_TZ = datetime.timezone(datetime.timedelta(hours=7))


def compute_weekly_life_score(conn, today_vn: Optional[datetime.date] = None) -> Dict[str, Any]:
    """Compute a 0-100 Weekly Life Score across 6 pillars (incl. Health & Sleep) over the past 7 days."""
    today = today_vn or datetime.datetime.now(VN_TZ).date()
    start_7d = (today - datetime.timedelta(days=6)).isoformat()
    today_iso = today.isoformat()
    month_iso = today.strftime("%Y-%m")
    c = conn.cursor()

    # 1. Habits (18 pts): done_logs / (total_habits * 7)
    total_habits = int(c.execute("SELECT COUNT(*) FROM habits").fetchone()[0] or 0)
    done_logs = int(
        c.execute(
            "SELECT COUNT(*) FROM habit_logs WHERE date >= ? AND date <= ? AND status = 1",
            (start_7d, today_iso),
        ).fetchone()[0]
        or 0
    )
    habit_ratio = min(1.0, done_logs / max(1, total_habits * 7)) if total_habits > 0 else 0.5
    habit_pts = round(habit_ratio * 18.0, 1)

    # 2. Tasks & Study (18 pts): completed in last 7d vs overdue (fix SQL bug for completed_at IS NULL)
    done_tasks = int(
        c.execute(
            "SELECT COUNT(*) FROM todos WHERE status = 'completed' AND (substr(completed_at, 1, 10) >= ? OR (completed_at IS NULL AND due_date >= ?))",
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
    task_pts = round(max(0.0, min(18.0, 7.0 + done_tasks * 2.2 - overdue_tasks * 1.5)), 1)

    # 3. Finance & Budget Discipline (16 pts)
    budgets = compute_budgets_for_month(conn, month_iso)
    set_budgets = [b for b in budgets if b["monthly_limit"] > 0]
    if set_budgets:
        over_cnt = sum(1 for b in set_budgets if b["status"] == "exceeded")
        warn_cnt = sum(1 for b in set_budgets if b["status"] == "warning")
        fin_pts = round(max(0.0, 16.0 - over_cnt * 4.0 - warn_cnt * 1.5), 1)
    else:
        fin_pts = 12.0

    # 4. English SpeakUp & Vocab (16 pts): 7d sessions + vocab count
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
    eng_pts = round(min(16.0, eng_7d * 3.2 + vocab_7d * 0.8), 1)

    # 5. Journal, Activity Logs & Movement (14 pts)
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
    life_pts = round(min(14.0, j_7d * 2.5 + min(4.5, logs_7d * 0.4) + min(3.5, gps_days * 0.7)), 1)

    # 6. Health, Sleep & Workouts (18 pts)
    avg_sleep_h = 0.0
    avg_steps = 0
    workouts_7d = 0
    has_health_data = False
    try:
        h_rows = c.execute(
            "SELECT steps, sleep_minutes FROM health_metrics WHERE date >= ? AND date <= ?",
            (start_7d, today_iso),
        ).fetchall()
        sleep_vals = [float(r["sleep_minutes"] or 0) for r in h_rows if float(r["sleep_minutes"] or 0) > 0]
        step_vals = [int(r["steps"] or 0) for r in h_rows if int(r["steps"] or 0) > 0]
        if sleep_vals:
            avg_sleep_h = round((sum(sleep_vals) / len(sleep_vals)) / 60.0, 2)
            has_health_data = True
        if step_vals:
            avg_steps = int(round(sum(step_vals) / len(step_vals)))
            has_health_data = True
    except Exception:
        pass
    try:
        workouts_7d = int(
            c.execute(
                "SELECT COUNT(*) FROM health_workouts WHERE date >= ? AND date <= ?",
                (start_7d, today_iso),
            ).fetchone()[0]
            or 0
        )
        if workouts_7d > 0:
            has_health_data = True
    except Exception:
        workouts_7d = 0

    if has_health_data:
        sleep_score = min(7.0, (avg_sleep_h / 7.0) * 7.0) if avg_sleep_h > 0 else 3.5
        steps_score = min(6.0, (avg_steps / 8000.0) * 6.0) if avg_steps > 0 else 3.0
        workout_score = min(5.0, workouts_7d * 2.0)
        health_pts = round(min(18.0, sleep_score + steps_score + workout_score), 1)
    else:
        health_pts = 9.0

    total_score = round(min(100.0, habit_pts + task_pts + fin_pts + eng_pts + life_pts + health_pts), 1)
    return {
        "week_start": start_7d,
        "week_end": today_iso,
        "total_score": total_score,
        "pillars": {
            "habits": {"score": habit_pts, "max": 18, "done_logs": done_logs, "total_habits": total_habits},
            "tasks": {"score": task_pts, "max": 18, "done": done_tasks, "overdue": overdue_tasks},
            "finance": {"score": fin_pts, "max": 16, "budgets_tracked": len(set_budgets)},
            "english": {"score": eng_pts, "max": 16, "sessions_7d": eng_7d, "vocab_7d": vocab_7d},
            "journal_routes": {"score": life_pts, "max": 14, "journals_7d": j_7d, "logs_7d": logs_7d, "gps_days": gps_days},
            "health": {"score": health_pts, "max": 18, "avg_sleep_h": avg_sleep_h, "avg_steps": avg_steps, "workouts_7d": workouts_7d},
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

    hp = p.get("health") or {"score": 0.0, "max": 18, "avg_sleep_h": 0.0, "avg_steps": 0, "workouts_7d": 0}
    lines: List[str] = [
        f"🏆 Weekly Life Score ({data['week_start']} → {data['week_end']})",
        f"• Tổng điểm tuần: {score:.1f}/100 ({badge})",
        "",
        f"1. Thói quen: {p['habits']['score']:.1f}/{p['habits'].get('max', 18)} ({p['habits']['done_logs']} lượt check-in)",
        f"2. Công việc & Học tập: {p['tasks']['score']:.1f}/{p['tasks'].get('max', 18)} ({p['tasks']['done']} xong, {p['tasks']['overdue']} quá hạn)",
        f"3. Kỷ luật Tài chính: {p['finance']['score']:.1f}/{p['finance'].get('max', 16)}",
        f"4. Tiếng Anh SpeakUp: {p['english']['score']:.1f}/{p['english'].get('max', 16)} ({p['english']['sessions_7d']} buổi nói, {p['english']['vocab_7d']} từ mới)",
        f"5. Nhật ký & Lộ trình: {p['journal_routes']['score']:.1f}/{p['journal_routes'].get('max', 14)} ({p['journal_routes']['journals_7d']} journal, {p['journal_routes']['gps_days']} ngày GPS)",
        f"6. Sức khỏe & Giấc ngủ: {hp['score']:.1f}/{hp.get('max', 18)} (TB ngủ {hp.get('avg_sleep_h', 0):.1f}h, {hp.get('avg_steps', 0):,} bước, {hp.get('workouts_7d', 0)} buổi tập)",
    ]
    return "\n".join(lines)
