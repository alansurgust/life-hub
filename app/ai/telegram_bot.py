import asyncio
import base64
import datetime
import json
import logging
import os
import re
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.database import DEFAULT_CATEGORIES, get_db_connection
from app.parsers.normalizer import parse_vietnamese_date

logger = logging.getLogger("life_hub.telegram_bot")

VN_TZ = datetime.timezone(datetime.timedelta(hours=7))
VALID_FINANCE_CATEGORIES = {c["name"]: c["type"] for c in DEFAULT_CATEGORIES}

TODO_CATEGORY_ALIASES = {
    "study": ("Học tập", "Học tập (Study)"),
    "học tập": ("Học tập", "Học tập (Study)"),
    "hoc tap": ("Học tập", "Học tập (Study)"),
    "học": ("Học tập", "Học tập (Study)"),
    "work": ("Công việc", "Công việc (Work)"),
    "công việc": ("Công việc", "Công việc (Work)"),
    "cong viec": ("Công việc", "Công việc (Work)"),
    "health": ("Sức khỏe", "Sức khỏe (Health)"),
    "sức khỏe": ("Sức khỏe", "Sức khỏe (Health)"),
    "suc khoe": ("Sức khỏe", "Sức khỏe (Health)"),
    "finance": ("Tài chính", "Tài chính (Finance)"),
    "tài chính": ("Tài chính", "Tài chính (Finance)"),
    "tai chinh": ("Tài chính", "Tài chính (Finance)"),
    "personal": ("Cá nhân", "Cá nhân (Personal)"),
    "cá nhân": ("Cá nhân", "Cá nhân (Personal)"),
    "ca nhan": ("Cá nhân", "Cá nhân (Personal)"),
}


def _normalize_todo_category(raw: str) -> Tuple[str, str]:
    key = (raw or "").strip().lower()
    if key in TODO_CATEGORY_ALIASES:
        return TODO_CATEGORY_ALIASES[key]
    for alias, pair in TODO_CATEGORY_ALIASES.items():
        if alias in key:
            return pair
    return ("Cá nhân", "Cá nhân (Personal)")


def _get_vn_today() -> datetime.date:
    return datetime.datetime.now(VN_TZ).date()


def _get_bot_token() -> str:
    return os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()


def _get_allowed_chat_ids() -> set[str]:
    raw = os.environ.get("TELEGRAM_ALLOWED_CHAT_ID", "").strip()
    return {x.strip() for x in raw.split(",") if x.strip()}


def get_webhook_secret() -> str:
    return os.environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip()


def _get_public_base_url() -> str:
    return os.environ.get("PUBLIC_BASE_URL", "https://surgust.io.vn").strip().rstrip("/")


def _get_gworkspace_config() -> Tuple[str, str]:
    url = os.environ.get("GWORKSPACE_WEBHOOK_URL", "").strip()
    secret = os.environ.get("GWORKSPACE_SECRET", "").strip()
    return url, secret


async def _call_gworkspace(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Call Google Apps Script Web App bridge for Calendar / Gmail."""
    url, secret = _get_gworkspace_config()
    if not url:
        return {"ok": False, "error": "GWORKSPACE_WEBHOOK_URL not configured"}
    body = dict(payload)
    if secret:
        body["secret"] = secret
    try:
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            res = await client.post(url, json=body)
            if res.status_code != 200:
                return {"ok": False, "error": f"Apps Script HTTP {res.status_code}"}
            return res.json()
    except Exception as e:
        logger.warning(f"[GWorkspace] Call error: {e}")
        return {"ok": False, "error": str(e)}


def _needs_calendar_context(text: str) -> bool:
    low = (text or "").lower()
    kws = (
        "lịch", "calendar", "mai", "hôm nay", "tuần", "họp", "hẹn", "khám",
        "sự kiện", "thời khóa biểu", "schedule", "event", "meeting", "tomorrow", "today", "week",
        "thi", "kỳ thi", "lịch thi", "exam", "ôn thi", "học phần", "môn", "tháng sau", "tháng 1",
    )
    return any(k in low for k in kws)


def _needs_gmail_context(text: str) -> bool:
    low = (text or "").lower()
    kws = ("mail", "gmail", "email", "thư", "hộp thư", "inbox", "gửi tới")
    return any(k in low for k in kws)


async def _build_calendar_summary() -> str:
    url, _ = _get_gworkspace_config()
    if not url:
        return "Google Calendar chưa kết nối (thiếu GWORKSPACE_WEBHOOK_URL trên Render)."
    now_vn = datetime.datetime.now(VN_TZ)
    start_iso = now_vn.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    end_iso = (now_vn + datetime.timedelta(days=7)).replace(hour=23, minute=59, second=59, microsecond=0).isoformat()
    res = await _call_gworkspace({"action": "calendar_list", "start": start_iso, "end": end_iso})
    if not res.get("ok"):
        return f"Không đọc được Google Calendar: {res.get('error', 'Unknown error')}"
    events = res.get("events") or []
    if not events:
        return "Google Calendar (7 ngày tới): Không có sự kiện nào."
    lines = ["Google Calendar (7 ngày tới):"]
    for ev in events[:15]:
        loc = f" @ {ev['location']}" if ev.get("location") else ""
        lines.append(f"- {ev.get('start')} -> {ev.get('end')}: {ev.get('title')}{loc}")
    return "\n".join(lines)


async def _build_gmail_summary() -> str:
    url, _ = _get_gworkspace_config()
    if not url:
        return "Gmail chưa kết nối (thiếu GWORKSPACE_WEBHOOK_URL trên Render)."
    res = await _call_gworkspace({"action": "gmail_recent", "query": "in:inbox", "limit": 8})
    if not res.get("ok"):
        return f"Không đọc được Gmail: {res.get('error', 'Unknown error')}"
    msgs = res.get("messages") or []
    if not msgs:
        return "Hộp thư đến (Gmail): Không có email mới."
    lines = ["Gmail mới nhất:"]
    for m in msgs:
        flag = "[NEW] " if m.get("unread") else ""
        lines.append(f"- {flag}{m.get('date')} | {m.get('from')}\n  {m.get('subject')}")
    return "\n".join(lines)


async def send_telegram_message(
    chat_id: int | str,
    text: str,
    reply_markup: Optional[Dict[str, Any]] = None,
) -> bool:
    """Send a plain text message to a Telegram chat, optionally with inline keyboard."""
    token = _get_bot_token()
    if not token:
        logger.warning("[Telegram] TELEGRAM_BOT_TOKEN not configured.")
        return False
    msg = (text or "").strip() or "Done."
    if len(msg) > 4000:
        msg = msg[:3997] + "..."
    payload: Dict[str, Any] = {"chat_id": chat_id, "text": msg}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    for attempt in range(2):
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                res = await client.post(
                    f"https://api.telegram.org/bot{token}/sendMessage",
                    json=payload,
                )
                if res.status_code == 200:
                    return True
                logger.warning(f"[Telegram] sendMessage HTTP {res.status_code}: {res.text[:200]}")
                if res.status_code >= 500 and attempt == 0:
                    await asyncio.sleep(1.5)
                    continue
                return False
        except (httpx.TimeoutException, httpx.RequestError) as e:
            logger.warning(f"[Telegram] sendMessage transient error (attempt {attempt + 1}): {e}")
            if attempt == 0:
                await asyncio.sleep(1.5)
                continue
            return False
        except Exception as e:
            logger.warning(f"[Telegram] sendMessage error: {e}")
            return False
    return False


async def answer_callback_query(callback_query_id: str, text: str = "") -> None:
    token = _get_bot_token()
    if not token or not callback_query_id:
        return
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            await client.post(
                f"https://api.telegram.org/bot{token}/answerCallbackQuery",
                json={"callback_query_id": callback_query_id, "text": text[:180]},
            )
    except Exception as e:
        logger.debug(f"[Telegram] answerCallbackQuery error: {e}")


async def edit_telegram_message(
    chat_id: int | str,
    message_id: int,
    text: str,
    reply_markup: Optional[Dict[str, Any]] = None,
) -> bool:
    token = _get_bot_token()
    if not token:
        return False
    payload: Dict[str, Any] = {
        "chat_id": chat_id,
        "message_id": message_id,
        "text": (text or "").strip()[:4000],
    }
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            res = await client.post(
                f"https://api.telegram.org/bot{token}/editMessageText",
                json=payload,
            )
            return res.status_code == 200
    except Exception as e:
        logger.debug(f"[Telegram] editMessageText error: {e}")
        return False


EXPENSE_PICKER_ROWS = [
    ["Food", "Beverage", "Transport"],
    ["Shopping", "Bills & Utilities", "Entertainment"],
    ["Health", "Invest & Savings", "Robotics"],
]


def build_expense_category_keyboard(tx_id: int, current_cat: str = "") -> Dict[str, Any]:
    rows = []
    for r in EXPENSE_PICKER_ROWS:
        rows.append([
            {
                "text": f"✓ {cat}" if cat == current_cat else cat,
                "callback_data": f"txcat:{tx_id}:{cat}",
            }
            for cat in r
        ])
    rows.append([
        {
            "text": "✓ Other" if current_cat == "Other" else "Other",
            "callback_data": f"txcat:{tx_id}:Other",
        },
        {
            "text": "✓ Giữ nguyên",
            "callback_data": f"txok:{tx_id}",
        },
    ])
    return {"inline_keyboard": rows}


TODO_PICKER_OPTIONS = [
    ("Study", "Học tập"),
    ("Work", "Công việc"),
    ("Health", "Sức khỏe"),
    ("Personal", "Cá nhân"),
    ("Finance", "Tài chính"),
]


def build_todo_category_keyboard(todo_id: int, current_db_cat: str = "") -> Dict[str, Any]:
    row1 = [
        {
            "text": f"✓ {en}" if db_cat == current_db_cat else en,
            "callback_data": f"todocat:{todo_id}:{en}",
        }
        for en, db_cat in TODO_PICKER_OPTIONS[:3]
    ]
    row2 = [
        {
            "text": f"✓ {en}" if db_cat == current_db_cat else en,
            "callback_data": f"todocat:{todo_id}:{en}",
        }
        for en, db_cat in TODO_PICKER_OPTIONS[3:]
    ] + [{"text": "✓ Giữ nguyên", "callback_data": f"todook:{todo_id}"}]
    return {"inline_keyboard": [row1, row2]}


async def notify_new_todo_to_telegram(todo_id: int, title: str, due_date: str, db_cat: str) -> int:
    token = _get_bot_token()
    allowed = _get_allowed_chat_ids()
    if not token or not allowed:
        return 0
    _, cat_label = _normalize_todo_category(db_cat)
    msg_text = (
        f"📌 Việc cần làm #{todo_id}: {title}\n"
        f"• Hạn: {due_date}\n"
        f"• Phân loại hiện tại: {cat_label}\n\n"
        f"Chọn mục bên dưới nếu muốn đổi phân loại:"
    )
    kb = build_todo_category_keyboard(todo_id, db_cat)
    sent = 0
    for cid in allowed:
        if await send_telegram_message(cid, msg_text, reply_markup=kb):
            sent += 1
    return sent


def build_income_category_keyboard(tx_id: int, current_cat: str = "") -> Dict[str, Any]:
    return {
        "inline_keyboard": [
            [
                {
                    "text": "✓ Salary & Income" if current_cat == "Salary & Income" else "Salary & Income",
                    "callback_data": f"txcat:{tx_id}:Salary & Income",
                },
                {
                    "text": "✓ Refund / Excluded" if current_cat == "Refund / Excluded" else "Refund / Excluded",
                    "callback_data": f"txcat:{tx_id}:Refund / Excluded",
                },
            ],
            [
                {
                    "text": "✓ Other" if current_cat == "Other" else "Other",
                    "callback_data": f"txcat:{tx_id}:Other",
                },
                {
                    "text": "✓ Giữ nguyên",
                    "callback_data": f"txok:{tx_id}",
                },
            ],
        ]
    }


async def notify_new_transaction_to_telegram(
    tx_id: int,
    tx_type: str,
    amount: float,
    description: str,
    category: str,
    date_iso: str,
) -> int:
    """Send a balance movement notification (income or expense) with inline category picker buttons."""
    token = _get_bot_token()
    allowed = _get_allowed_chat_ids()
    if not token or not allowed:
        return 0

    amt_val = int(round(float(amount or 0)))
    is_income = (tx_type or "").lower() == "income"
    if is_income:
        header = f"💰 Tiền vào: +{amt_val:,} VND"
        kb = build_income_category_keyboard(tx_id, category)
    else:
        header = f"💸 Tiền ra: -{amt_val:,} VND"
        kb = build_expense_category_keyboard(tx_id, category)

    msg_text = (
        f"{header}\n"
        f"• Nội dung: {description}\n"
        f"• Ngày: {date_iso}\n"
        f"• Phân loại hiện tại: {category}\n\n"
        f"Chọn mục bên dưới nếu muốn đổi phân loại:"
    )
    sent = 0
    for cid in allowed:
        if await send_telegram_message(cid, msg_text, reply_markup=kb):
            sent += 1
    return sent


async def notify_new_expense_to_telegram(
    tx_id: int,
    amount: float,
    description: str,
    category: str,
    date_iso: str,
) -> int:
    return await notify_new_transaction_to_telegram(tx_id, "expense", amount, description, category, date_iso)


def build_habits_checkin_keyboard() -> Optional[Dict[str, Any]]:
    """Build interactive 1-tap toggle checklist buttons for today's habits."""
    today_str = _get_vn_today().isoformat()
    conn = get_db_connection()
    try:
        habits = conn.execute("SELECT id, name FROM habits ORDER BY id ASC").fetchall()
        done_ids = {
            r["habit_id"]
            for r in conn.execute("SELECT habit_id FROM habit_logs WHERE date = ? AND status = 1", (today_str,)).fetchall()
        }
    finally:
        conn.close()

    if not habits:
        return None
    rows = []
    for i in range(0, len(habits[:16]), 2):
        chunk = habits[i:i + 2]
        rows.append([
            {
                "text": f"{'✅' if h['id'] in done_ids else '⬜'} {str(h['name'])[:22]}",
                "callback_data": f"habtoggle:{h['id']}",
            }
            for h in chunk
        ])
    return {"inline_keyboard": rows}


def build_tasks_complete_keyboard() -> Optional[Dict[str, Any]]:
    """Build 1-tap inline complete buttons for top pending tasks."""
    conn = get_db_connection()
    try:
        rows_db = conn.execute(
            "SELECT id, title FROM todos WHERE status != 'completed' ORDER BY due_date ASC, id ASC LIMIT 6"
        ).fetchall()
    finally:
        conn.close()
    if not rows_db:
        return None
    rows = []
    for i in range(0, len(rows_db), 2):
        chunk = rows_db[i:i + 2]
        rows.append([
            {"text": f"✓ {str(t['title'])[:22]}", "callback_data": f"tododone:{t['id']}"}
            for t in chunk
        ])
    return {"inline_keyboard": rows}


async def register_telegram_webhook() -> Dict[str, Any]:
    """Register /api/webhook/telegram with Telegram Bot API."""
    token = _get_bot_token()
    if not token:
        return {"ok": False, "error": "TELEGRAM_BOT_TOKEN not configured"}
    webhook_url = f"{_get_public_base_url()}/api/webhook/telegram"
    payload: Dict[str, Any] = {
        "url": webhook_url,
        "drop_pending_updates": False,
        "allowed_updates": ["message", "edited_message", "callback_query"],
    }
    secret = get_webhook_secret()
    if secret:
        payload["secret_token"] = secret
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            res = await client.post(
                f"https://api.telegram.org/bot{token}/setWebhook",
                json=payload,
            )
            data = res.json()
            logger.info(f"[Telegram] setWebhook -> {webhook_url} | ok={data.get('ok')}")
            return data
    except Exception as e:
        logger.warning(f"[Telegram] setWebhook error: {e}")
        return {"ok": False, "error": str(e)}


def _build_today_summary() -> str:
    today = _get_vn_today()
    today_str = today.isoformat()
    month_str = today.strftime("%Y-%m")
    conn = get_db_connection()
    c = conn.cursor()

    c.execute(
        "SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE month = ? AND type = 'income' AND category != 'Refund / Excluded'",
        (month_str,),
    )
    inc = float(c.fetchone()[0] or 0)
    c.execute(
        "SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE month = ? AND type = 'income' AND category = 'Refund / Excluded'",
        (month_str,),
    )
    ref = float(c.fetchone()[0] or 0)
    c.execute(
        "SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE month = ? AND type = 'expense'",
        (month_str,),
    )
    raw_exp = float(c.fetchone()[0] or 0)
    exp = max(0.0, raw_exp - ref)
    net = inc + ref - raw_exp

    c.execute("SELECT COUNT(*) FROM todos WHERE status != 'completed'")
    pending_todos = int(c.fetchone()[0] or 0)

    c.execute("SELECT COUNT(*) FROM habits")
    total_habits = int(c.fetchone()[0] or 0)
    c.execute("SELECT COUNT(DISTINCT habit_id) FROM habit_logs WHERE date = ? AND status = 1", (today_str,))
    done_habits = int(c.fetchone()[0] or 0)

    c.execute("SELECT COUNT(*) FROM english_sessions WHERE date = ?", (today_str,))
    sp_today = int(c.fetchone()[0] or 0)
    conn.close()

    return (
        f"Life Hub OS - {today.strftime('%d/%m/%Y')}\n\n"
        f"Finance ({month_str}):\n"
        f"- Income: {int(inc):,} VND\n"
        f"- Expense: {int(exp):,} VND\n"
        f"- Net Balance: {int(net):,} VND\n\n"
        f"Planner:\n"
        f"- Pending tasks: {pending_todos}\n"
        f"- Habits today: {done_habits}/{total_habits}\n"
        f"- English Speaking today: {sp_today} session(s)"
    )


def _build_tasks_list() -> str:
    conn = get_db_connection()
    c = conn.cursor()
    c.execute(
        """
        SELECT id, title, due_date, priority
        FROM todos
        WHERE status != 'completed'
        ORDER BY CASE priority WHEN 'urgent' THEN 1 WHEN 'high' THEN 2 WHEN 'normal' THEN 3 ELSE 4 END,
                 due_date ASC, id ASC
        LIMIT 10
        """
    )
    rows = c.fetchall()
    conn.close()
    if not rows:
        return "All clear! No pending tasks right now."
    lines = ["Pending Tasks:"]
    for r in rows:
        due = r["due_date"] or "No date"
        lines.append(f"#{r['id']} [{r['priority']}] {r['title']} ({due})")
    return "\n".join(lines)


def _build_habits_list() -> str:
    today_str = _get_vn_today().isoformat()
    conn = get_db_connection()
    c = conn.cursor()
    c.execute(
        """
        SELECT h.id, h.name, h.streak,
               (SELECT COUNT(*) FROM habit_logs hl WHERE hl.habit_id = h.id AND hl.date = ? AND hl.status = 1) AS done
        FROM habits h
        ORDER BY h.id ASC
        """,
        (today_str,),
    )
    rows = c.fetchall()
    conn.close()
    if not rows:
        return "No habits configured yet."
    lines = [f"Habits ({today_str}):"]
    for r in rows:
        mark = "[DONE]" if r["done"] else "[ ]"
        lines.append(f"{mark} #{r['id']} {r['name']} (streak: {r['streak']}d)")
    return "\n".join(lines)


def _format_duration_vi(total_min: int) -> str:
    total = max(0, int(round(float(total_min or 0))))
    days, rem = divmod(total, 1440)
    hours, mins = divmod(rem, 60)
    parts: List[str] = []
    if days > 0:
        parts.append(f"{days} ngày")
    if hours > 0:
        parts.append(f"{hours} giờ")
    if mins > 0 or not parts:
        parts.append(f"{mins} phút")
    return " ".join(parts)


def _build_route_summary(date_iso: Optional[str] = None) -> str:
    target_date = (date_iso or "").strip()[:10] or _get_vn_today().isoformat()
    conn = get_db_connection()
    try:
        from app.routers.location import compute_day_route_summary
        s = compute_day_route_summary(conn, target_date)
    finally:
        conn.close()

    if s["point_count"] == 0:
        return f"📍 Lộ trình ngày {target_date}:\nChưa có dữ liệu GPS nào từ OwnTracks."

    lines = [
        f"📍 Lộ trình ngày {target_date}:",
        f"• Tổng quãng đường: {s['total_km']:.2f} km ({s['point_count']} điểm GPS)",
    ]
    if s.get("first_time") and s.get("last_time"):
        lines.append(f"• Thời gian ghi nhận: {s['first_time']} → {s['last_time']}")
    if s.get("last_battery") is not None:
        lines.append(f"• Pin thiết bị lần cuối: {s['last_battery']}%")
    stops = s.get("stops") or []
    if stops:
        lines.append("\nCác điểm dừng chính:")
        for st in stops[:10]:
            lines.append(f"• {st['start_time']}–{st['end_time']} ({_format_duration_vi(st['duration_min'])}): {st['place_name']}")
    return "\n".join(lines)


def _build_finance_summary() -> str:
    today = _get_vn_today()
    month_str = today.strftime("%Y-%m")
    conn = get_db_connection()
    c = conn.cursor()
    c.execute(
        "SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE month = ? AND type = 'income' AND category != 'Refund / Excluded'",
        (month_str,),
    )
    inc = float(c.fetchone()[0] or 0)
    c.execute(
        "SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE month = ? AND type = 'income' AND category = 'Refund / Excluded'",
        (month_str,),
    )
    ref = float(c.fetchone()[0] or 0)
    c.execute(
        "SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE month = ? AND type = 'expense'",
        (month_str,),
    )
    raw_exp = float(c.fetchone()[0] or 0)
    exp = max(0.0, raw_exp - ref)
    net = inc + ref - raw_exp

    c.execute(
        """
        SELECT category, COALESCE(SUM(amount), 0) AS total
        FROM transactions
        WHERE month = ? AND type = 'expense'
        GROUP BY category ORDER BY total DESC LIMIT 3
        """,
        (month_str,),
    )
    top_cats = c.fetchall()
    conn.close()

    lines = [
        f"Finance ({month_str}):",
        f"- Income: {int(inc):,} VND",
        f"- Expense: {int(exp):,} VND",
        f"- Net Balance: {int(net):,} VND",
    ]
    try:
        from app.routers.budgets import compute_monthly_forecast
        c_fc = get_db_connection()
        try:
            fc = compute_monthly_forecast(c_fc, month_str)
        finally:
            c_fc.close()
        lines.append(f"- Burn-rate: {fc['daily_burn_rate']:,} VND/ngày -> Dự báo tháng: {fc['projected_expense']:,} VND")
        if fc.get("warning_categories"):
            warns = ", ".join(f"{w['category']} ({w['pct']:.0f}%)" for w in fc["warning_categories"][:3])
            lines.append(f"- ⚠️ Sắp chạm/vượt ngân sách: {warns}")
    except Exception:
        pass
    if top_cats:
        lines.append("\nTop Expenses:")
        for r in top_cats:
            lines.append(f"- {r['category']}: {int(r['total']):,} VND")
    return "\n".join(lines)


def _parse_hhmm_minutes(hhmm: Any) -> Optional[int]:
    s = str(hhmm or "").strip()
    if len(s) < 4 or ":" not in s:
        return None
    try:
        parts = s[:5].split(":")
        h = int(parts[0])
        m = int(parts[1])
        if 0 <= h <= 24 and 0 <= m < 60:
            return h * 60 + m
    except Exception:
        return None
    return None


def _fmt_minutes_hhmm(mins: int) -> str:
    return f"{mins // 60:02d}:{mins % 60:02d}"


def _compute_weekly_free_hours(
    events: List[Dict[str, Any]],
    start_date_str: str,
    days: int = 7,
    wake_hour: int = 7,
    sleep_hour: int = 23,
) -> Dict[str, Any]:
    """Compute daily free slots and total free hours across a multi-day window."""
    wake_min = max(0, min(24, int(wake_hour))) * 60
    sleep_min = max(wake_min, min(24, int(sleep_hour)) * 60)
    try:
        start_dt = datetime.date.fromisoformat(str(start_date_str)[:10])
    except Exception:
        start_dt = _get_vn_today() + datetime.timedelta(days=1)

    events_by_date: Dict[str, List[Tuple[int, int]]] = {}
    for ev in events or []:
        d_str = str(ev.get("date") or "")[:10]
        s_min = _parse_hhmm_minutes(ev.get("start_time"))
        e_min = _parse_hhmm_minutes(ev.get("end_time"))
        if not d_str or s_min is None or e_min is None:
            continue
        s_clamped = max(wake_min, min(sleep_min, s_min))
        e_clamped = max(wake_min, min(sleep_min, e_min))
        if e_clamped > s_clamped:
            events_by_date.setdefault(d_str, []).append((s_clamped, e_clamped))

    weekday_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    daily: List[Dict[str, Any]] = []
    total_free_hours = 0.0

    for offset in range(max(1, int(days))):
        cur_dt = start_dt + datetime.timedelta(days=offset)
        d_str = cur_dt.isoformat()
        intervals = sorted(events_by_date.get(d_str, []), key=lambda x: (x[0], x[1]))
        merged: List[Tuple[int, int]] = []
        for s_m, e_m in intervals:
            if merged and s_m <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], e_m))
            else:
                merged.append((s_m, e_m))

        free_slots: List[str] = []
        cursor_m = wake_min
        free_mins = 0
        busy_mins = 0
        for s_m, e_m in merged:
            busy_mins += e_m - s_m
            if s_m > cursor_m:
                free_mins += s_m - cursor_m
                free_slots.append(f"{_fmt_minutes_hhmm(cursor_m)}-{_fmt_minutes_hhmm(s_m)}")
            cursor_m = max(cursor_m, e_m)
        if cursor_m < sleep_min:
            free_mins += sleep_min - cursor_m
            free_slots.append(f"{_fmt_minutes_hhmm(cursor_m)}-{_fmt_minutes_hhmm(sleep_min)}")

        day_free_h = round(free_mins / 60.0, 2)
        day_busy_h = round(busy_mins / 60.0, 2)
        total_free_hours += day_free_h
        daily.append({
            "date": d_str,
            "weekday": weekday_names[cur_dt.weekday()],
            "busy_hours": day_busy_h,
            "free_hours": day_free_h,
            "free_slots": free_slots,
        })

    return {
        "start_date": start_dt.isoformat(),
        "days": max(1, int(days)),
        "wake_hour": wake_hour,
        "sleep_hour": sleep_hour,
        "total_free_hours": round(total_free_hours, 2),
        "daily": daily,
    }


def _load_ai_context() -> Dict[str, Any]:
    today = _get_vn_today()
    today_str = today.isoformat()
    month_str = today.strftime("%Y-%m")
    tomorrow_str = (today + datetime.timedelta(days=1)).isoformat()
    next_14d_str = (today + datetime.timedelta(days=14)).isoformat()
    conn = get_db_connection()
    c = conn.cursor()

    c.execute(
        "SELECT id, title, due_date, priority, category FROM todos WHERE status != 'completed' ORDER BY due_date ASC, id ASC LIMIT 15"
    )
    todos = [dict(r) for r in c.fetchall()]

    try:
        c.execute(
            """
            SELECT id, title, category
            FROM todos
            WHERE status = 'completed'
              AND (substr(completed_at, 1, 10) = ? OR (completed_at IS NULL AND due_date = ?))
            ORDER BY id DESC LIMIT 15
            """,
            (today_str, today_str),
        )
        completed_todos_today = [dict(r) for r in c.fetchall()]
    except Exception:
        completed_todos_today = []

    c.execute(
        """
        SELECT h.id, h.name,
               (SELECT COUNT(*) FROM habit_logs hl WHERE hl.habit_id = h.id AND hl.date = ? AND hl.status = 1) AS done_today
        FROM habits h ORDER BY h.id ASC LIMIT 15
        """,
        (today_str,),
    )
    habits = []
    habits_done_today: List[Dict[str, Any]] = []
    habits_pending_today: List[Dict[str, Any]] = []
    for r in c.fetchall():
        h_item = dict(r)
        is_done = bool(h_item.get("done_today"))
        h_item["done_today"] = is_done
        habits.append(h_item)
        if is_done:
            habits_done_today.append({"id": h_item["id"], "name": h_item["name"]})
        else:
            habits_pending_today.append({"id": h_item["id"], "name": h_item["name"]})

    c.execute("SELECT title, content, category FROM notes ORDER BY is_pinned DESC, updated_at DESC LIMIT 15")
    notes = [dict(r) for r in c.fetchall()]

    try:
        from app.routers.location import compute_day_route_summary, compute_live_eta_to_places
        loc_sum = compute_day_route_summary(conn, today_str)
        today_location = {
            "total_km": loc_sum.get("total_km", 0.0),
            "point_count": loc_sum.get("point_count", 0),
            "stops": [
                {
                    "place_name": s.get("place_name"),
                    "start_time": s.get("start_time"),
                    "end_time": s.get("end_time"),
                    "duration_min": s.get("duration_min"),
                }
                for s in (loc_sum.get("stops") or [])[:10]
            ],
        }
        live_eta = compute_live_eta_to_places(conn)
    except Exception:
        today_location = {"total_km": 0.0, "point_count": 0, "stops": []}
        live_eta = {"now_time": datetime.datetime.now(VN_TZ).strftime("%H:%M"), "eta_to_places": []}

    try:
        hp_row = c.execute(
            "SELECT student_name, student_id, class_name, cohort, program_name, school_name, student_email, admission_year, high_school, hometown FROM hust_profile WHERE id = 1"
        ).fetchone()
        hust_profile_ctx = dict(hp_row) if hp_row else {}
    except Exception:
        hust_profile_ctx = {}

    try:
        c.execute(
            "SELECT time, content FROM daily_activity_logs WHERE date = ? ORDER BY time ASC, id ASC LIMIT 40",
            (today_str,),
        )
        today_activity_logs = [dict(r) for r in c.fetchall()]
    except Exception:
        today_activity_logs = []

    try:
        c.execute(
            """
            SELECT date, steps, sleep_minutes, bed_time, wake_time, resting_hr, active_calories, distance_km, workout_minutes, source
            FROM health_metrics
            WHERE date = ?
            LIMIT 1
            """,
            (today_str,),
        )
        hrow = c.fetchone()
        health_today = dict(hrow) if hrow else None
    except Exception:
        health_today = None

    c.execute(
        """
        SELECT date, type, amount, category, description
        FROM transactions
        WHERE date = ?
        ORDER BY id DESC LIMIT 30
        """,
        (today_str,),
    )
    today_transactions = [dict(r) for r in c.fetchall()]
    today_raw_exp = sum(float(t["amount"] or 0) for t in today_transactions if t["type"] == "expense")
    today_ref = sum(float(t["amount"] or 0) for t in today_transactions if t["type"] == "income" and t["category"] == "Refund / Excluded")
    today_expense = max(0.0, today_raw_exp - today_ref)
    today_income = sum(float(t["amount"] or 0) for t in today_transactions if t["type"] == "income" and t["category"] != "Refund / Excluded")

    cat_totals: Dict[str, Dict[str, int]] = {}
    for t in today_transactions:
        if t.get("type") == "expense":
            cat = str(t.get("category") or "Other")
            entry = cat_totals.setdefault(cat, {"total": 0, "count": 0})
            entry["total"] += int(round(float(t.get("amount") or 0)))
            entry["count"] += 1
    today_expense_by_category = [
        {"category": cat, "total": info["total"], "count": info["count"]}
        for cat, info in sorted(cat_totals.items(), key=lambda kv: kv[1]["total"], reverse=True)
    ]

    try:
        c.execute(
            "SELECT COUNT(*) AS sessions FROM english_sessions WHERE date = ?",
            (today_str,),
        )
        erow = c.fetchone()
        english_today = {
            "sessions": int(erow["sessions"] or 0) if erow else 0,
        }
    except Exception:
        english_today = {"sessions": 0}

    try:
        c.execute(
            "SELECT date, start_time, end_time, title, location FROM calendar_events WHERE date = ? ORDER BY start_time ASC LIMIT 20",
            (today_str,),
        )
        today_calendar_events = [dict(r) for r in c.fetchall()]
    except Exception:
        today_calendar_events = []

    try:
        c.execute(
            "SELECT date, start_time, end_time, title, location FROM calendar_events WHERE date >= ? AND date <= ? ORDER BY date ASC, start_time ASC LIMIT 100",
            (tomorrow_str, next_14d_str),
        )
        upcoming_calendar_14d = [dict(r) for r in c.fetchall()]
    except Exception:
        upcoming_calendar_14d = []

    weekly_free_hours = _compute_weekly_free_hours(
        upcoming_calendar_14d,
        tomorrow_str,
        days=7,
        wake_hour=7,
        sleep_hour=23,
    )

    try:
        c.execute(
            """
            SELECT date, start_time, end_time, title, location, description
            FROM calendar_events
            WHERE date >= ? AND (title LIKE '%Thi CK%' OR title LIKE '%Lịch thi%' OR title LIKE '%Exam%' OR description LIKE '%Lịch thi%')
            ORDER BY date ASC, start_time ASC LIMIT 20
            """,
            (today_str,),
        )
        upcoming_exams = []
        for r in c.fetchall():
            ex = dict(r)
            try:
                ex_date = datetime.date.fromisoformat(str(ex.get("date") or "")[:10])
                ex["days_until"] = (ex_date - today).days
            except Exception:
                pass
            upcoming_exams.append(ex)
    except Exception:
        upcoming_exams = []

    try:
        c.execute(
            """
            SELECT id, course_code, course_name, exam_type, date, start_time, end_time, location, topics, notes
            FROM hust_exams
            WHERE date = '' OR date >= ?
            ORDER BY CASE WHEN date = '' THEN 1 ELSE 0 END, date ASC, start_time ASC
            """,
            (today_str,),
        )
        hust_exams = []
        for r in c.fetchall():
            hx = dict(r)
            d_val = str(hx.get("date") or "").strip()[:10]
            if len(d_val) == 10:
                try:
                    hx["days_until"] = (datetime.date.fromisoformat(d_val) - today).days
                except Exception:
                    hx["days_until"] = None
            else:
                hx["days_until"] = None
            hx["exam_type_label"] = {"midterm": "Giữa kì", "final": "Cuối kì", "quiz": "Kiểm tra"}.get(
                str(hx.get("exam_type") or "midterm").lower(), "Giữa kì"
            )
            hust_exams.append(hx)
    except Exception:
        hust_exams = []

    try:
        c.execute(
            "SELECT code, name, class_code, schedule_info, notes FROM hust_courses WHERE status = 'in_progress' ORDER BY code ASC"
        )
        hust_courses_in_progress = [dict(r) for r in c.fetchall()]
    except Exception:
        hust_courses_in_progress = []

    try:
        from app.routers.commute import compute_commute_eta
        commute_live = compute_commute_eta(c.connection)
    except Exception:
        commute_live = {"active_status": "idle"}

    try:
        from app.routers.hust_academic import compute_hust_summary
        hust_sum = compute_hust_summary(conn)
        hm = hust_sum.get("metrics") or {}
        cpa_val = float(hm.get("cpa") or 0.0)
        earned_cr = int(hm.get("earned_credits") or 0)
        in_prog_cr = int(hm.get("in_progress_credits") or 0)
        denom = earned_cr + in_prog_cr
        max_cpa_term = round((cpa_val * earned_cr + 4.0 * in_prog_cr) / denom, 2) if denom > 0 else cpa_val
        completed_courses = [
            {
                "code": cr.get("code"),
                "name": cr.get("name"),
                "credits": cr.get("credits"),
                "letter_grade": cr.get("letter_grade"),
                "grade_point": cr.get("grade_point"),
                "semester": cr.get("semester"),
            }
            for cr in (hust_sum.get("courses") or [])
            if cr.get("status") == "completed" and cr.get("grade_point") is not None
        ]
        hust_academic = {
            "cpa": cpa_val,
            "earned_credits": earned_cr,
            "in_progress_credits": in_prog_cr,
            "remaining_credits": int(hm.get("remaining_credits") or 0),
            "total_required_credits": int(hm.get("total_required_credits") or 132),
            "warning_level": hm.get("warning_level") or "Mức 0",
            "max_possible_cpa_this_term": max_cpa_term,
            "retake_suggestions": hust_sum.get("retake_suggestions") or [],
            "completed_courses": completed_courses,
        }
    except Exception:
        hust_academic = {
            "cpa": 0.0,
            "earned_credits": 0,
            "in_progress_credits": 0,
            "remaining_credits": 0,
            "total_required_credits": 132,
            "warning_level": "Mức 0",
            "max_possible_cpa_this_term": 0.0,
            "retake_suggestions": [],
            "completed_courses": [],
        }

    c.execute(
        """
        SELECT date, type, amount, category, description,
               CASE WHEN category = 'Refund / Excluded' THEN 1 ELSE 0 END AS is_refund
        FROM transactions
        WHERE month = ?
        ORDER BY date DESC, id DESC
        """,
        (month_str,),
    )
    month_transactions = [dict(r) for r in c.fetchall()]
    recent_transactions = month_transactions[:15]

    active_subscriptions: List[Dict[str, Any]] = []
    active_subscriptions_monthly_total = 0
    try:
        c.execute(
            """
            SELECT name, amount, billing_cycle, category, start_date, end_date, notes
            FROM subscriptions
            WHERE LOWER(status) = 'active'
            ORDER BY amount DESC, id ASC
            """
        )
        monthly_sub_sum = 0.0
        for r in c.fetchall():
            sub_item = dict(r)
            active_subscriptions.append(sub_item)
            amt = float(sub_item.get("amount") or 0)
            cyc = str(sub_item.get("billing_cycle") or "monthly").strip().lower()
            if cyc == "yearly":
                monthly_sub_sum += amt / 12.0
            elif cyc == "quarterly":
                monthly_sub_sum += amt / 3.0
            elif cyc == "weekly":
                monthly_sub_sum += amt * 4.33
            else:
                monthly_sub_sum += amt
        active_subscriptions_monthly_total = int(round(monthly_sub_sum))
    except Exception:
        active_subscriptions = []
        active_subscriptions_monthly_total = 0

    c.execute(
        """
        SELECT date,
               MAX(0, COALESCE(SUM(CASE WHEN type = 'expense' THEN amount ELSE 0 END), 0)
                    - COALESCE(SUM(CASE WHEN type = 'income' AND category = 'Refund / Excluded' THEN amount ELSE 0 END), 0)) AS expense,
               COUNT(*) AS tx_count
        FROM transactions
        WHERE month = ?
        GROUP BY date
        ORDER BY date ASC
        """,
        (month_str,),
    )
    daily_expense_by_date = [
        {"date": str(r["date"]), "expense": int(round(float(r["expense"] or 0))), "tx_count": int(r["tx_count"] or 0)}
        for r in c.fetchall()
    ]

    m_inc = float(
        c.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE month = ? AND type = 'income' AND category != 'Refund / Excluded'",
            (month_str,),
        ).fetchone()[0]
        or 0
    )
    m_ref = float(
        c.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE month = ? AND type = 'income' AND category = 'Refund / Excluded'",
            (month_str,),
        ).fetchone()[0]
        or 0
    )
    m_raw_exp = float(
        c.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE month = ? AND type = 'expense'",
            (month_str,),
        ).fetchone()[0]
        or 0
    )
    m_exp = max(0.0, m_raw_exp - m_ref)
    m_net = m_inc + m_ref - m_raw_exp
    active_days_list = [d for d in daily_expense_by_date if d["expense"] > 0]
    active_days = len(active_days_list)
    avg_daily_all = int(round(m_exp / active_days)) if active_days > 0 else 0
    top_2_spike_days = sorted(active_days_list, key=lambda x: x["expense"], reverse=True)[:2]
    top_2_dates = {d["date"] for d in top_2_spike_days}
    remaining_days = [d for d in active_days_list if d["date"] not in top_2_dates]
    avg_daily_excluding_top2 = (
        int(round(sum(d["expense"] for d in remaining_days) / len(remaining_days)))
        if remaining_days
        else 0
    )
    finance_stats_precomputed = {
        "net_balance": int(round(m_net)),
        "month_expense": int(round(m_exp)),
        "active_days": active_days,
        "avg_daily_all": avg_daily_all,
        "top_2_spike_days": top_2_spike_days,
        "avg_daily_excluding_top2": avg_daily_excluding_top2,
    }
    conn.close()

    return {
        "today": today_str,
        "now_vn_time": datetime.datetime.now(VN_TZ).strftime("%H:%M"),
        "month": month_str,
        "todos": todos,
        "completed_todos_today": completed_todos_today,
        "habits": habits,
        "habits_done_today": habits_done_today,
        "habits_pending_today": habits_pending_today,
        "notes": notes,
        "hust_profile": hust_profile_ctx,
        "english_today": english_today,
        "today_location": today_location,
        "live_eta": live_eta,
        "commute_live": commute_live,
        "today_activity_logs": today_activity_logs,
        "health_today": health_today,
        "today_calendar_events": today_calendar_events,
        "upcoming_calendar_14d": upcoming_calendar_14d,
        "weekly_free_hours": weekly_free_hours,
        "upcoming_exams": upcoming_exams,
        "hust_exams": hust_exams,
        "hust_courses_in_progress": hust_courses_in_progress,
        "hust_academic": hust_academic,
        "today_expense": today_expense,
        "today_income": today_income,
        "today_expense_by_category": today_expense_by_category,
        "today_transactions": today_transactions,
        "month_transactions": month_transactions,
        "recent_transactions": recent_transactions,
        "active_subscriptions": active_subscriptions,
        "active_subscriptions_monthly_total": active_subscriptions_monthly_total,
        "daily_expense_by_date": daily_expense_by_date,
        "finance_stats_precomputed": finance_stats_precomputed,
        "finance_summary": _build_finance_summary(),
    }


_CHAT_HISTORY: Dict[str, List[Tuple[str, str]]] = {}


def _load_chat_history(chat_id: str, limit: int = 6) -> List[Tuple[str, str]]:
    cid = str(chat_id)
    if cid in _CHAT_HISTORY and _CHAT_HISTORY[cid]:
        return _CHAT_HISTORY[cid][-limit:]
    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT user_text, bot_reply FROM telegram_chat_history WHERE chat_id = ? ORDER BY id DESC LIMIT ?",
            (cid, limit),
        ).fetchall()
        hist = [(str(r["user_text"]), str(r["bot_reply"])) for r in reversed(rows)]
        _CHAT_HISTORY[cid] = hist
        return hist
    except Exception:
        return []
    finally:
        conn.close()


def _append_chat_history(chat_id: str, user_text: str, bot_reply: str) -> None:
    cid = str(chat_id)
    u_short = (user_text or "").strip()[:400]
    b_short = (bot_reply or "").strip()[:300]
    hist = _load_chat_history(cid, limit=6)
    hist.append((u_short, b_short))
    if len(hist) > 6:
        del hist[:-6]
    _CHAT_HISTORY[cid] = hist
    conn = get_db_connection()
    try:
        conn.execute(
            "INSERT INTO telegram_chat_history (chat_id, user_text, bot_reply) VALUES (?, ?, ?)",
            (cid, u_short, b_short),
        )
        conn.execute(
            "DELETE FROM telegram_chat_history WHERE chat_id = ? AND id NOT IN ("
            "SELECT id FROM telegram_chat_history WHERE chat_id = ? ORDER BY id DESC LIMIT 15)",
            (cid, cid),
        )
        conn.commit()
    except Exception:
        pass
    finally:
        conn.close()


_GARBAGE_ACTIVITY_PATTERNS = (
    "user asked",
    "user queried",
    "user checked",
    "user requested",
    "logged gps",
    "checked route",
    "checked finance",
    "checked habit",
    "checked schedule",
    "checked calendar",
    "checked exam",
    "asked about",
    "queried ",
)


def is_garbage_activity_log(content: str) -> bool:
    """Return True if an activity log entry is empty or an English AI meta-log."""
    low = (content or "").strip().lower()
    if not low:
        return True
    return any(pat in low for pat in _GARBAGE_ACTIVITY_PATTERNS)


def _execute_bot_actions(
    actions: List[Dict[str, Any]],
    created_expenses_out: Optional[List[Dict[str, Any]]] = None,
    created_todos_out: Optional[List[Dict[str, Any]]] = None,
    user_text: str = "",
) -> Tuple[bool, List[str]]:
    """Execute validated assistant actions in SQLite. Returns (mutated, action_notes)."""
    if not isinstance(actions, list) or not actions:
        return False, []

    today_str = _get_vn_today().isoformat()
    conn = get_db_connection()
    c = conn.cursor()
    mutated = False
    notes_out: List[str] = []

    try:
        for act in actions:
            if not isinstance(act, dict):
                continue
            atype = str(act.get("type") or "").strip().lower()

            if atype == "add_todo":
                title = str(act.get("title") or "").strip()
                if not title:
                    continue
                due_date = str(act.get("due_date") or today_str).strip() or today_str
                priority = str(act.get("priority") or "normal").strip().lower()
                if priority not in ("urgent", "high", "normal", "low"):
                    priority = "normal"
                db_cat, cat_label = _normalize_todo_category(str(act.get("category") or "Personal"))
                c.execute(
                    """
                    INSERT INTO todos (title, description, due_date, priority, status, category, pomodoro_est, updated_at)
                    VALUES (?, ?, ?, ?, 'pending', ?, 1, CURRENT_TIMESTAMP)
                    """,
                    (title, str(act.get("description") or "").strip(), due_date, priority, db_cat),
                )
                new_id = c.lastrowid
                mutated = True
                notes_out.append(f"+ Task #{new_id}: {title} ({due_date}) • Phân loại: {cat_label}")
                if created_todos_out is not None and new_id:
                    created_todos_out.append({
                        "id": int(new_id),
                        "title": title,
                        "due_date": due_date,
                        "category": db_cat,
                    })

            elif atype == "update_todo":
                todo_id = act.get("todo_id")
                target_row = None
                if todo_id is not None:
                    target_row = c.execute("SELECT * FROM todos WHERE id = ?", (int(todo_id),)).fetchone()
                if not target_row and act.get("title"):
                    target_row = c.execute(
                        "SELECT * FROM todos WHERE title LIKE ? ORDER BY id DESC LIMIT 1",
                        (f"%{str(act.get('title')).strip()}%",),
                    ).fetchone()
                if not target_row:
                    continue

                tid = target_row["id"]
                new_title = str(act.get("new_title") or act.get("title") or target_row["title"]).strip() or target_row["title"]
                new_due = str(act.get("due_date") or target_row["due_date"]).strip() or target_row["due_date"]
                new_prio = str(act.get("priority") or target_row["priority"]).strip().lower()
                if new_prio not in ("urgent", "high", "normal", "low"):
                    new_prio = target_row["priority"]
                new_status = str(act.get("status") or target_row["status"]).strip().lower()
                if new_status not in ("pending", "in_progress", "completed"):
                    new_status = target_row["status"]
                raw_cat = str(act.get("category") or target_row["category"] or "Personal")
                db_cat, cat_label = _normalize_todo_category(raw_cat)

                c.execute(
                    """
                    UPDATE todos
                    SET title = ?, due_date = ?, priority = ?, status = ?, category = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (new_title, new_due, new_prio, new_status, db_cat, tid),
                )
                mutated = True
                notes_out.append(f"✓ Đã cập nhật Task #{tid}: {new_title} • Phân loại: {cat_label}")

            elif atype == "complete_todo":
                todo_id = act.get("todo_id")
                if todo_id is None:
                    continue
                c.execute(
                    "UPDATE todos SET status = 'completed', completed_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (int(todo_id),),
                )
                if c.rowcount > 0:
                    mutated = True
                    notes_out.append(f"Completed task #{todo_id}")

            elif atype == "checkin_habit":
                habit_id = act.get("habit_id")
                if habit_id is None:
                    continue
                hid = int(habit_id)
                c.execute("DELETE FROM deleted_records WHERE table_name = 'habit_logs' AND record_uid LIKE ?", (f"%||{today_str}",))
                c.execute("INSERT OR IGNORE INTO habit_logs (habit_id, date, status) VALUES (?, ?, 1)", (hid, today_str))
                if c.rowcount > 0:
                    c.execute("UPDATE habits SET streak = streak + 1, best_streak = MAX(best_streak, streak + 1), updated_at = CURRENT_TIMESTAMP WHERE id = ?", (hid,))
                    mutated = True
                    notes_out.append(f"Checked in habit #{hid}")

            elif atype == "add_transaction":
                amt = float(act.get("amount") or 0)
                if amt <= 0:
                    continue
                cat = str(act.get("category") or "Other").strip()
                if cat not in VALID_FINANCE_CATEGORIES:
                    cat = "Other"
                tx_type = str(act.get("tx_type") or VALID_FINANCE_CATEGORIES.get(cat, "expense")).strip().lower()
                if tx_type not in ("expense", "income"):
                    tx_type = "expense"
                date_raw = str(act.get("date") or today_str).strip() or today_str
                date_iso, month_iso, week_iso = parse_vietnamese_date(date_raw)
                desc = str(act.get("description") or cat).strip()
                created_at_vn = f"{date_iso} {datetime.datetime.now(VN_TZ).strftime('%H:%M:%S')}"
                c.execute(
                    """
                    INSERT INTO transactions (
                        date, month, week, type, amount, category, description, raw_description,
                        ai_confidence, is_manual_category, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1.0, 1, ?, CURRENT_TIMESTAMP)
                    """,
                    (date_iso, month_iso, week_iso, tx_type, amt, cat, desc, desc, created_at_vn),
                )
                tx_id = c.lastrowid
                mutated = True
                notes_out.append(f"+ {tx_type}: {int(amt):,} VND ({cat})")
                if tx_type in ("expense", "income") and created_expenses_out is not None and tx_id:
                    created_expenses_out.append({
                        "id": int(tx_id),
                        "tx_type": tx_type,
                        "amount": amt,
                        "description": desc,
                        "category": cat,
                        "date": date_iso,
                    })

            elif atype == "save_memory":
                title = str(act.get("title") or "").strip()
                content = str(act.get("content") or "").strip()
                if not title or not content:
                    continue
                category = str(act.get("category") or "Personal").strip() or "Personal"
                c.execute("SELECT id FROM notes WHERE title = ?", (title,))
                existing = c.fetchone()
                if existing:
                    c.execute(
                        "UPDATE notes SET content = ?, category = ?, is_pinned = 1, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (content, category, existing["id"]),
                    )
                else:
                    c.execute(
                        "INSERT INTO notes (title, content, category, is_pinned, color, updated_at) VALUES (?, ?, ?, 1, '#3E5247', CURRENT_TIMESTAMP)",
                        (title, content, category),
                    )
                mutated = True
                notes_out.append(f"Saved memory: {title}")

            elif atype == "log_activity":
                content = str(act.get("content") or "").strip()
                if not content or is_garbage_activity_log(content):
                    continue
                now_vn = datetime.datetime.now(VN_TZ)
                has_explicit_time = bool(re.search(r"\b\d{1,2}[:h]\d{0,2}\b|\blúc\s+\d{1,2}\b", user_text or "", re.I))
                raw_time = str(act.get("time") or "").strip()[:5]
                if has_explicit_time and re.match(r"^\d{2}:\d{2}$", raw_time):
                    log_time = raw_time
                else:
                    log_time = now_vn.strftime("%H:%M")
                c.execute(
                    "INSERT INTO daily_activity_logs (date, time, content, source) VALUES (?, ?, ?, 'telegram')",
                    (today_str, log_time, content),
                )
                mutated = True
                notes_out.append(f"📝 Đã ghi nhật ký lúc {log_time}: {content}")

            elif atype == "add_voice_vocab":
                w_term = str(act.get("wrong") or act.get("term") or "").strip()
                r_term = str(act.get("right") or "").strip()
                if w_term:
                    from app.ai.voice_stt import add_voice_vocab_entry
                    saved_entry = add_voice_vocab_entry(w_term, r_term)
                    notes_out.append(f"🎙️ Đã học quy tắc STT mới: {saved_entry}")

            elif atype == "add_exam":
                course_name = str(act.get("course_name") or "").strip()
                if not course_name:
                    continue
                course_code = str(act.get("course_code") or "").strip().upper()
                raw_type = str(act.get("exam_type") or "midterm").strip().lower()
                if any(k in raw_type for k in ("cuối", "cuoi", "final", "ck")):
                    exam_type = "final"
                    type_label = "Cuối kì"
                elif any(k in raw_type for k in ("kiểm tra", "kiem tra", "quiz", "kt", "test")):
                    exam_type = "quiz"
                    type_label = "Kiểm tra"
                else:
                    exam_type = "midterm"
                    type_label = "Giữa kì"

                date_raw = str(act.get("date") or "").strip()
                date_str = ""
                if date_raw:
                    if re.match(r"^\d{4}-\d{2}-\d{2}$", date_raw[:10]):
                        date_str = date_raw[:10]
                    else:
                        d_iso, _, _ = parse_vietnamese_date(date_raw)
                        date_str = d_iso
                start_time = str(act.get("start_time") or "").strip()[:5]
                end_time = str(act.get("end_time") or "").strip()[:5]
                location = str(act.get("location") or "").strip()
                topics = str(act.get("topics") or "").strip()
                notes_val = str(act.get("notes") or "").strip()

                existing_ex = c.execute(
                    "SELECT id FROM hust_exams WHERE LOWER(course_name) = LOWER(?) AND exam_type = ? AND date = ?",
                    (course_name, exam_type, date_str),
                ).fetchone()
                if existing_ex:
                    c.execute(
                        """
                        UPDATE hust_exams
                        SET course_code = CASE WHEN ? != '' THEN ? ELSE course_code END,
                            start_time = CASE WHEN ? != '' THEN ? ELSE start_time END,
                            end_time = CASE WHEN ? != '' THEN ? ELSE end_time END,
                            location = CASE WHEN ? != '' THEN ? ELSE location END,
                            topics = CASE WHEN ? != '' THEN ? ELSE topics END,
                            notes = CASE WHEN ? != '' THEN ? ELSE notes END,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE id = ?
                        """,
                        (
                            course_code, course_code,
                            start_time, start_time,
                            end_time, end_time,
                            location, location,
                            topics, topics,
                            notes_val, notes_val,
                            existing_ex["id"],
                        ),
                    )
                else:
                    c.execute(
                        """
                        INSERT INTO hust_exams (
                            course_code, course_name, exam_type, date, start_time, end_time,
                            location, topics, notes, source
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'telegram')
                        """,
                        (course_code, course_name, exam_type, date_str, start_time, end_time, location, topics, notes_val),
                    )

                if len(date_str) == 10:
                    try:
                        datetime.date.fromisoformat(date_str)
                        cal_title = f"Thi {type_label}: {course_name}" + (f" ({course_code})" if course_code else "")
                        ex_cal = c.execute(
                            "SELECT id FROM calendar_events WHERE date = ? AND title = ?",
                            (date_str, cal_title),
                        ).fetchone()
                        if not ex_cal:
                            cal_desc = f"Lịch thi {type_label}" + (f". Kiến thức: {topics}" if topics else "")
                            c.execute(
                                """
                                INSERT INTO calendar_events (title, description, date, start_time, end_time, location, category, color, is_all_day, reminder_minutes)
                                VALUES (?, ?, ?, ?, ?, ?, 'Study', '#B34E06', ?, 30)
                                """,
                                (cal_title, cal_desc, date_str, start_time or "08:00", end_time or start_time or "09:30", location, 0 if start_time else 1),
                            )
                    except Exception:
                        pass

                mutated = True
                date_disp = f"{date_str[8:10]}/{date_str[5:7]}/{date_str[:4]}" if len(date_str) == 10 else "Chưa rõ ngày"
                time_disp = f" {start_time}" + (f"-{end_time}" if end_time else "") if start_time else ""
                loc_disp = f" • Phòng {location}" if location else ""
                topic_disp = f" • Kiến thức: {topics}" if topics else ""
                notes_out.append(f"📝 Đã lưu lịch thi {type_label}: {course_name} ({date_disp}{time_disp}){loc_disp}{topic_disp}")

        if mutated:
            conn.commit()
    finally:
        conn.close()

    return mutated, notes_out


async def _handle_ai_message(chat_id: str, text: str) -> Tuple[str, bool, List[Dict[str, Any]], List[Dict[str, Any]]]:
    openrouter_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not openrouter_key:
        return (
            "OPENROUTER_API_KEY is not configured on the server yet.\n"
            "You can still use /today, /tasks, /habits, /finance right now!",
            False,
            [],
            [],
        )

    ctx = _load_ai_context()
    gw_url, _ = _get_gworkspace_config()
    cal_events_ctx: Any = "Not connected"
    gmail_ctx: Any = "Not connected"

    if gw_url:
        now_vn = datetime.datetime.now(VN_TZ)
        tasks_gw = []
        fetch_cal = _needs_calendar_context(text)
        fetch_mail = _needs_gmail_context(text)
        if fetch_cal:
            start_iso = now_vn.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
            end_iso = (now_vn + datetime.timedelta(days=7)).replace(hour=23, minute=59, second=59, microsecond=0).isoformat()
            tasks_gw.append(("cal", _call_gworkspace({"action": "calendar_list", "start": start_iso, "end": end_iso})))
        if fetch_mail:
            tasks_gw.append(("mail", _call_gworkspace({"action": "gmail_recent", "query": "in:inbox", "limit": 8})))

        if tasks_gw:
            results_gw = await asyncio.gather(*(t[1] for t in tasks_gw), return_exceptions=True)
            for (kind, _), r_gw in zip(tasks_gw, results_gw):
                if isinstance(r_gw, dict) and r_gw.get("ok"):
                    if kind == "cal":
                        cal_events_ctx = r_gw.get("events") or []
                    elif kind == "mail":
                        gmail_ctx = r_gw.get("messages") or []

    from app.ai.speaking_assessor import _call_openrouter_json

    valid_cats = ", ".join(VALID_FINANCE_CATEGORIES.keys())
    sys_prompt = (
        "You are the user's private Life Hub OS executive assistant on Telegram. "
        "Respond concisely, sharply, and warmly in the same language the user uses (usually Vietnamese). "
        "CRITICAL FORMATTING RULE: Output clean plain text ONLY. NEVER use Markdown bold/italic asterisks (`**` or `*`); use simple `•` or `-` bullets and clean line breaks for mobile readability.\n"
        "You have access to the user's pending & completed todos, habits, English speaking sessions, personal/health/family notes, today's & recent transactions, monthly finance summary, Turso Calendar (today, next 14d, upcoming exams), HUST in-progress courses, and (when queried) live Google Calendar & Gmail.\n"
        "Distinguish clearly between Today's Spending (Today's Transactions) vs This Month's Total (Finance summary).\n"
        f"Today is {ctx['today']} (YYYY-MM-DD, tức ngày {ctx['today'][8:10]} tháng {ctx['today'][5:7]} năm {ctx['today'][:4]}, UTC+7).\n"
        f"Valid Finance categories ONLY: {valid_cats}.\n"
        "Return ONLY valid JSON: {\"reply\": \"...\", \"actions\": [...]}.\n"
        "Supported action objects:\n"
        "- {\"type\": \"add_todo\", \"title\": \"...\", \"due_date\": \"YYYY-MM-DD\", \"priority\": \"normal|high|urgent|low\", \"category\": \"Study|Work|Health|Personal|Finance\"}\n"
        "- {\"type\": \"update_todo\", \"todo_id\": 123, \"category\": \"Study|Work|Health|Personal|Finance\", \"new_title\": \"...\", \"due_date\": \"YYYY-MM-DD\", \"priority\": \"normal|high|urgent|low\"}\n"
        "- {\"type\": \"complete_todo\", \"todo_id\": 123}\n"
        "- {\"type\": \"checkin_habit\", \"habit_id\": 5}\n"
        "- {\"type\": \"add_transaction\", \"tx_type\": \"expense|income\", \"amount\": 45000, \"category\": \"Beverage\", \"description\": \"...\", \"date\": \"YYYY-MM-DD\"}\n"
        "- {\"type\": \"save_memory\", \"title\": \"Short Title\", \"content\": \"Fact to remember about health/family/personal\", \"category\": \"Health|Family|Personal\"}\n"
        "- {\"type\": \"log_activity\", \"content\": \"Short Vietnamese timestamped log of a real-life activity/update the user explicitly reported\", \"time\": \"HH:MM\"}\n"
        "- {\"type\": \"add_voice_vocab\", \"wrong\": \"misheard phrase\", \"right\": \"intended term\"}\n"
        "- {\"type\": \"generate_daily_journal\"}\n"
        "- {\"type\": \"add_exam\", \"course_name\": \"Tên môn học\", \"course_code\": \"Mã HP nếu có\", \"exam_type\": \"midterm|final|quiz\", \"date\": \"YYYY-MM-DD (để trống nếu chưa rõ)\", \"start_time\": \"HH:MM (để trống nếu chưa rõ)\", \"end_time\": \"HH:MM (tùy chọn)\", \"location\": \"Phòng thi nếu có\", \"topics\": \"Nội dung kiến thức / chương / phần cần ôn\"}\n"
        "- {\"type\": \"create_calendar_event\", \"title\": \"...\", \"start\": \"YYYY-MM-DDTHH:MM:SS+07:00\", \"end\": \"YYYY-MM-DDTHH:MM:SS+07:00\", \"location\": \"...\", \"description\": \"...\"}\n"
        "CRITICAL RESPONSE RULES:\n"
        "1. NO EMPTY PROMISES / NO STALLING: You only get ONE turn per user message. NEVER say 'Em sẽ kiểm tra lại ngay ạ', 'Để em xem lại', or apologize without answering. Answer completely right now using the provided context. Only state data is missing if it truly does not exist in the context.\n"
        "2. EXAM SCHEDULE QUERIES (lịch thi / môn thi / khi nào thi / phòng thi): Always use 'Upcoming Exams (Turso Calendar)' AND 'HUST In-Progress Courses' (check `notes` for exam dates/rooms). NEVER confuse weekly class schedule (`schedule_info`) with exam dates. Present exams chronologically in a clean scannable list:\n"
        "   • DD/MM/YYYY (HH:MM-HH:MM): Tên môn (Mã HP) - Phòng ...\n"
        "   Also state how many days remain until the earliest exam using the EXACT pre-computed `days_until` integer from 'Upcoming Exams' (NEVER calculate date differences yourself), and briefly note if any in-progress courses (e.g., GDTC PE2501, PE1015) have no centralized exam date yet.\n"
        "3. DAILY OVERVIEW / EVALUATION QUERIES (tổng quan trong ngày / đánh giá ngày / hôm nay thế nào / review ngày): DO NOT dump a raw list of individual transactions! Only list individual transactions if the user explicitly asks for 'chi tiết chi tiêu' or 'các khoản chi hôm nay'. Instead, give a sharp, structured daily evaluation:\n"
        "   • Đánh giá tổng quan (X/10): 1-2 câu nhận xét chân thực về nhịp độ hôm nay (công việc, kỷ luật thói quen, học tập, tài chính).\n"
        "   • Điểm làm tốt: Việc đã hoàn thành hôm nay, thói quen đã check-in, luyện nói tiếng Anh (nếu có).\n"
        "   • Điểm cần cải thiện: Thói quen còn thiếu, việc tồn/quá hạn, hoặc chi tiêu hôm nay (chỉ nêu tổng chi ròng + nhóm chi lớn nhất nếu cần, KHÔNG liệt kê từng giao dịch nhỏ lẻ).\n"
        "   • Ưu tiên tiếp theo: 1-2 gợi ý cụ thể cho tối nay hoặc ngày mai (dựa trên lịch ngày mai, việc ưu tiên cao, hoặc kỳ thi sắp tới).\n"
        "4. TASK CLASSIFICATION RULES (for add_todo / update_todo):\n"
        "- The user is a university student (HUST Mechatronics). Classify tasks accurately by meaning:\n"
        "  • \"Study\": coursework, homework, engineering drawing (vẽ kỹ thuật, đồ họa kỹ thuật), lab, coding, reading, exam prep, English practice.\n"
        "  • \"Health\": exercise, gym, swimming, walking, running, doctor/medical, sleep.\n"
        "  • \"Finance\": paying bills, bank transfers, insurance, subscriptions, budgeting.\n"
        "  • \"Personal\": errands, family matters, shopping, chores.\n"
        "  • \"Work\": part-time job, meetings, external work.\n"
        "- Whenever you add a task, explicitly tell the user which category you classified it into and invite them to reply if they want to change it.\n"
        "- Whenever the user says a task's category is wrong or asks to move/reclassify a task (e.g. 'đổi sang Học tập', 'cái đó là việc học'), IMMEDIATELY emit update_todo with the matching todo_id from Pending Todos.\n"
        "When updating an existing memory note (same title), ALWAYS keep ALL existing facts from that note and merge the new information in (never drop older details). Escape newlines properly in JSON.\n"
        "5. REAL-TIME DAILY ACTIVITY LOGGING: ONLY emit `log_activity` when the user explicitly reports a real-life activity, arrival/departure, milestone, or status update in Vietnamese (e.g. 'bây giờ tôi về nhà', 'vừa ăn cơm xong', 'mới đi thư viện về', 'hôm nay học hơi mệt'). STRICTLY FORBIDDEN to emit `log_activity` when the user is only asking a question or lookup (route, finance, habits, schedule, exams), and NEVER write English meta-logs like 'User asked...' or 'Logged GPS...'.\n"
        "6. FINANCE MATH & DAILY BREAKDOWN RULES: NEVER stall (e.g. 'Để mình kiểm tra lại...'). ALWAYS use `Daily Expense Breakdown` (`daily_expense_by_date` - already net of Refund/Excluded) and `Pre-computed Finance Stats` (`finance_stats_precomputed`: `net_balance`, `month_expense`, `active_days`, `avg_daily_all`, `top_2_spike_days`, `avg_daily_excluding_top2`) verbatim. NEVER invent numbers. NEVER claim you excluded top 2 spike days when quoting `avg_daily_all`; ONLY say 'loại trừ top 2 ngày chi đột biến' when quoting `avg_daily_excluding_top2`. Strictly check `predicted_expense > net_balance`: if true, conclude NOT enough (không đủ) and state exact deficit (`predicted_expense - net_balance`).\n"
        "7. HABIT ACCURACY: Check `Habits Done Today` vs `Habits Pending (Unchecked) Today` (`done_today` boolean) strictly; NEVER claim an unchecked habit is done or vice versa.\n"
        "8. END-OF-DAY JOURNAL SYNTHESIS: Whenever the user asks to wrap up or save the day into their Journal (e.g. 'tổng hợp cuối ngày vào journal', 'viết nhật ký hôm nay'), emit `generate_daily_journal`.\n"
        "9. EXAM ANNOUNCEMENTS (thông báo lịch thi / sắp thi / có bài thi / thi giữa kì / thi cuối kì): Whenever the user informs you about an upcoming exam or test in Vietnamese text (e.g. 'Thứ 5 tuần sau 9h thi giữa kì Giải tích 3, ôn chương 1-3'), ALWAYS emit an `add_exam` action with: course_name, course_code (match from HUST In-Progress Courses if applicable), exam_type ('midterm' for giữa kì, 'final' for cuối kì, 'quiz' for kiểm tra/15p/1 tiết), exact resolved date (YYYY-MM-DD relative to today), start_time/end_time (HH:MM), location, and topics (detailed summary of the knowledge scope/chapters mentioned). Confirm the parsed exam details clearly in plain text.\n"
        "10. TRAVEL TIME / ETA QUERIES (dự kiến thời gian / mấy giờ về đến nhà / bao lâu nữa tới): ALWAYS use `Current VN Time` and `Live GPS & ETA to Saved Places` (`live_eta`). State the current time, remaining distance (km), estimated travel minutes, and exact arrival time (`eta_time`). NEVER output the current time as the arrival time when the user is still on the way!\n"
        "11. SHORT CONFUSION / FOLLOW-UP MESSAGES ('?', '??', 'hả', 'sao cơ', 'sai rồi'): NEVER dump an unrelated Daily Overview/Review! Look strictly at the previous assistant message in Recent Conversation, identify what was unclear or wrong, and directly clarify or correct that specific point.\n"
        "12. HUST ACADEMIC MATH & GPA/RETAKE QUERIES: NEVER ask the user for their CPA, earned credits, in-progress credits, grade scale, or C/D courses. Always use `HUST Academic Summary` (`hust_academic`: `cpa`, `earned_credits`, `in_progress_credits`, `remaining_credits`, `total_required_credits`, `warning_level`, `max_possible_cpa_this_term`, `retake_suggestions`, `completed_courses`) directly from context.\n"
        "13. CONCISE SUPERLATIVES: When asked for superlatives such as 'nhất', 'ngắn nhất', 'dài nhất', 'cao nhất', 'thấp nhất', 'sớm nhất', 'muộn nhất', or top 1-2, return ONLY the top 1-2 winners with exact numbers/details. NEVER dump the entire list (e.g., never dump all 7 exams when asked for the earliest or shortest-prep exam).\n"
        "14. IMPOSSIBLE GOAL REJECTION: Before saving any note, todo, or goal (`save_memory`, `add_todo`) involving a CPA target or monthly budget/spending limit, verify feasibility against `hust_academic.max_possible_cpa_this_term` (for CPA target this term) and `finance_stats_precomputed.month_expense` / `active_subscriptions_monthly_total` (for monthly budget). If the goal is mathematically impossible (e.g. target CPA > `max_possible_cpa_this_term`, or monthly budget < already-spent `month_expense` or < `active_subscriptions_monthly_total`), REFUSE to save it (do NOT emit `save_memory` or `add_todo`) and explain clearly using the exact numbers.\n"
        "15. CUSTOM TRANSACTION FILTERING: When the user asks for custom monthly expense sums excluding specific items or categories (e.g., excluding transfers, refunds `is_refund == 1`, or tuition/học phí), iterate over `Month Transactions` (`month_transactions`) directly and compute the exact filtered sum.\n"
        "16. WEEKLY STUDY SCHEDULE & FREE HOURS: When asked for a weekly study schedule, free time slots, or total free hours, use `Upcoming Calendar (next 14d)` (`upcoming_calendar_14d`) and `Weekly Free Hours` (`weekly_free_hours`) directly.\n"
        "17. BUS & WALKING COMMUTE ETA (`commute_live`): When asked how long until arriving home/HUST ('bao lâu nữa về đến nhà', 'mấy giờ tới nơi', 'đường có tắc không'), use `Commute Live & Predictive ETA` (`commute_live`) directly. Break down bus ETA, traffic condition / jammed roads (`recent_jam_roads`, `jam_minutes`), walking ETA & distance (`walk_eta_min`, `walk_distance_m_est`), total remaining minutes (`total_eta_min`), and arrival clock (`eta_clock`). Plain text only, no `**`.\n"
        "Use actions ONLY when the user asks to add/schedule/complete/log/remember something. Otherwise return actions: []."
    )
    history = _load_chat_history(str(chat_id), limit=4)
    history_str = "\n".join(f"User: {u}\nAssistant: {a}" for u, a in history) if history else "None"
    user_prompt = (
        f"Context:\n"
        f"- Completed Todos Today ({len(ctx['completed_todos_today'])}): {ctx['completed_todos_today']}\n"
        f"- Pending Todos ({len(ctx['todos'])}): {ctx['todos']}\n"
        f"- Habits today (with boolean done_today): {ctx['habits']}\n"
        f"- Habits Done Today: {ctx['habits_done_today']}\n"
        f"- Habits Pending (Unchecked) Today: {ctx['habits_pending_today']}\n"
        f"- English Speaking Today: {ctx['english_today']}\n"
        f"- Current VN Time: {ctx['now_vn_time']} (UTC+7)\n"
        f"- Today's GPS Route & Distance: {ctx['today_location']}\n"
        f"- Live GPS & ETA to Saved Places: {ctx['live_eta']}\n"
        f"- Commute Live & Predictive ETA: {ctx['commute_live']}\n"
        f"- Today's Activity Logs ({len(ctx['today_activity_logs'])}): {ctx['today_activity_logs']}\n"
        f"- Today's Calendar Events (Turso): {ctx['today_calendar_events']}\n"
        f"- Upcoming Calendar (next 14d, Turso): {ctx['upcoming_calendar_14d']}\n"
        f"- Weekly Free Hours (next 7d, 07:00-23:00): {ctx['weekly_free_hours']}\n"
        f"- Upcoming Exams (Turso Calendar): {ctx['upcoming_exams']}\n"
        f"- HUST Upcoming Exams (hust_exams - Telegram/Manual): {ctx['hust_exams']}\n"
        f"- HUST In-Progress Courses (20261): {ctx['hust_courses_in_progress']}\n"
        f"- HUST Academic Summary (CPA, Max CPA, Retake Suggestions, Completed Courses): {ctx['hust_academic']}\n"
        f"- Student Profile (HUST): {ctx['hust_profile']}\n"
        f"- Personal/Health/Family Notes: {ctx['notes']}\n"
        f"- Google Calendar (live 7d): {cal_events_ctx}\n"
        f"- Gmail Recent: {gmail_ctx}\n"
        f"- Today ({ctx['today']}): Income={int(ctx['today_income']):,} VND, Net Expense={int(ctx['today_expense']):,} VND\n"
        f"- Today's Spending Summary by Category: {ctx['today_expense_by_category']}\n"
        f"- Today's Transactions ({len(ctx['today_transactions'])} - for detail lookup ONLY; do not dump in daily review): {ctx['today_transactions']}\n"
        f"- Month Transactions ({ctx['month']}, {len(ctx['month_transactions'])} - full list for custom filtering): {ctx['month_transactions']}\n"
        f"- Active Subscriptions (monthly_total={int(ctx['active_subscriptions_monthly_total']):,} VND): {ctx['active_subscriptions']}\n"
        f"- Daily Expense Breakdown ({ctx['month']}): {ctx['daily_expense_by_date']}\n"
        f"- Pre-computed Finance Stats ({ctx['month']}): {ctx['finance_stats_precomputed']}\n"
        f"- {ctx['finance_summary']}\n"
        f"- Recent Conversation:\n{history_str}\n\n"
        f"User message: {text}"
    )

    try:
        res = await asyncio.to_thread(_call_openrouter_json, sys_prompt, user_prompt, openrouter_key)
        reply = str(res.get("reply") or "Done!").strip().replace("**", "")
        actions = res.get("actions") or []
        created_expenses: List[Dict[str, Any]] = []
        created_todos: List[Dict[str, Any]] = []
        mutated, action_notes = _execute_bot_actions(
            actions,
            created_expenses_out=created_expenses,
            created_todos_out=created_todos,
            user_text=text,
        )

        # Handle Google Calendar creation actions asynchronously
        for act in actions:
            if isinstance(act, dict) and str(act.get("type") or "").strip().lower() == "create_calendar_event":
                cal_res = await _call_gworkspace({
                    "action": "calendar_create",
                    "title": act.get("title"),
                    "start": act.get("start"),
                    "end": act.get("end"),
                    "location": act.get("location", ""),
                    "description": act.get("description", ""),
                })
                if cal_res.get("ok"):
                    ev = cal_res.get("event") or {}
                    ev_id = str(ev.get("id") or "").strip()
                    st_str = str(ev.get("start") or act.get("start") or "")
                    en_str = str(ev.get("end") or act.get("end") or "")
                    if ev_id and len(st_str) >= 10:
                        try:
                            c_cal = get_db_connection()
                            c_cal.execute(
                                """
                                INSERT INTO calendar_events (
                                    id, google_event_id, date, start_time, end_time, all_day,
                                    title, location, description, synced_to_google, updated_at
                                ) VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?, 1, CURRENT_TIMESTAMP)
                                ON CONFLICT(id) DO UPDATE SET
                                    date = excluded.date, start_time = excluded.start_time,
                                    end_time = excluded.end_time, title = excluded.title,
                                    location = excluded.location, description = excluded.description,
                                    synced_to_google = 1, updated_at = CURRENT_TIMESTAMP
                                """,
                                (
                                    f"gcal:{ev_id}||{st_str[:16]}",
                                    ev_id,
                                    st_str[:10],
                                    st_str[11:16] if len(st_str) >= 16 else "09:00",
                                    en_str[11:16] if len(en_str) >= 16 else "10:00",
                                    str(ev.get("title") or act.get("title") or "Event"),
                                    str(act.get("location") or ""),
                                    str(act.get("description") or ""),
                                ),
                            )
                            c_cal.commit()
                            c_cal.close()
                            mutated = True
                        except Exception as cal_db_err:
                            logger.debug(f"[Telegram -> Turso Calendar] Save error: {cal_db_err}")
                    action_notes.append(f"+ Google Calendar: {ev.get('title', act.get('title'))} ({ev.get('start', act.get('start'))})")
                else:
                    action_notes.append(f"! Calendar error: {cal_res.get('error', 'Failed')}")

        if any(isinstance(act, dict) and str(act.get("type") or "").strip().lower() == "generate_daily_journal" for act in actions):
            j_msg, _ = await synthesize_and_save_daily_journal()
            reply = j_msg
            mutated = True

        if action_notes:
            reply = f"{reply}\n\n" + "\n".join(action_notes)
        _append_chat_history(str(chat_id), text, reply[:300])
        return reply, mutated, created_expenses, created_todos
    except Exception as e:
        logger.warning(f"[Telegram AI] Error: {e}")
        return "Xin lỗi, trợ lý AI đang bận. Bạn có thể thử lại hoặc dùng /today, /tasks, /habits, /finance.", False, [], []


_SPEAK_MODE: Dict[str, Dict[str, Any]] = {}
_LAST_SPEAK_WORDS: Dict[str, List[Dict[str, str]]] = {}


def _get_speak_mode(chat_id: str) -> Dict[str, Any]:
    cid = str(chat_id)
    if cid in _SPEAK_MODE:
        return _SPEAK_MODE[cid]
    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT value FROM settings WHERE key = ?",
            (f"tg_speak_mode_{cid}",),
        ).fetchone()
        if row and row["value"]:
            data = json.loads(str(row["value"]))
            if isinstance(data, dict):
                _SPEAK_MODE[cid] = data
                return data
    except Exception:
        pass
    finally:
        conn.close()
    return {"active": False, "topic": "Daily English Conversation", "question": ""}


def _set_speak_mode(chat_id: str, active: bool, topic: str = "Daily English Conversation", question: str = "") -> Dict[str, Any]:
    cid = str(chat_id)
    state = {
        "active": bool(active),
        "topic": (topic or "Daily English Conversation").strip() or "Daily English Conversation",
        "question": (question or "").strip(),
    }
    _SPEAK_MODE[cid] = state
    conn = get_db_connection()
    try:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (f"tg_speak_mode_{cid}", json.dumps(state, ensure_ascii=False)),
        )
        conn.commit()
    except Exception as e:
        logger.debug(f"[Telegram SpeakUp] Save state error: {e}")
    finally:
        conn.close()
    return state


def build_speak_stop_keyboard(has_vocab: bool = False) -> Dict[str, Any]:
    rows = []
    if has_vocab:
        rows.append([{"text": "➕ Lưu từ cần chỉnh phát âm vào Vocab", "callback_data": "speak:savevocab"}])
    rows.append([{"text": "🛑 Kết thúc luyện nói", "callback_data": "speak:stop"}])
    return {"inline_keyboard": rows}


def _resolve_speaking_keys() -> Dict[str, str]:
    keys = {
        "groq": os.environ.get("GROQ_API_KEY", "").strip(),
        "openrouter": os.environ.get("OPENROUTER_API_KEY", "").strip(),
        "openrouter_model": os.environ.get("OPENROUTER_MODEL", "").strip(),
        "gemini": os.environ.get("GEMINI_API_KEY", "").strip(),
        "gdrive": os.environ.get("GDRIVE_WEBHOOK_URL", "").strip(),
    }
    missing_map = {
        "groq": "groq_api_key",
        "openrouter": "openrouter_api_key",
        "gemini": "gemini_api_key",
        "gdrive": "gdrive_webhook_url",
    }
    need_db = [db_k for k, db_k in missing_map.items() if not keys[k]]
    if need_db:
        conn = get_db_connection()
        try:
            for k, db_k in missing_map.items():
                if not keys[k]:
                    row = conn.execute("SELECT value FROM settings WHERE key = ?", (db_k,)).fetchone()
                    if row and row["value"]:
                        keys[k] = str(row["value"]).strip()
        finally:
            conn.close()
    return keys


def _format_speaking_telegram_reply(
    res: Dict[str, Any],
    topic: str,
    duration_str: str = "",
    saved_drive: bool = False,
) -> str:
    scores = res.get("scores") or {}
    avg = float(scores.get("average") or 0)
    pron = float(scores.get("pronunciation") or 0)
    flu = float(scores.get("fluency") or 0)
    vocab = float(scores.get("vocabulary") or 0)
    gram = float(scores.get("grammar") or 0)
    wpm = int(res.get("wpm") or 0)
    hes = int(res.get("hesitations") or 0)
    transcript = str(res.get("transcript") or "").strip()
    feedback = str(res.get("feedback") or "").strip()
    highlights = str(res.get("highlights") or "").strip()
    improvements = str(res.get("improvements") or "").strip()
    unclear = res.get("unclear_words") or []
    corrections = res.get("corrections") or []
    native = res.get("native_alternatives") or {}
    follow_up = str(res.get("follow_up_question") or "").strip()

    meta_parts = [topic]
    if duration_str:
        meta_parts.append(duration_str)
    if wpm > 0:
        meta_parts.append(f"{wpm} WPM")
    if hes > 0:
        meta_parts.append(f"{hes} ngập ngừng")

    lines = [
        f"🎙️ SpeakUp Assessment ({' • '.join(meta_parts)})",
        "",
        f"📊 Điểm tổng: {avg:.1f}/10",
        f"• Pronunciation: {pron:.1f} | Fluency: {flu:.1f}",
        f"• Vocabulary: {vocab:.1f} | Grammar: {gram:.1f}",
    ]
    if transcript:
        t_show = transcript if len(transcript) <= 500 else transcript[:497] + "..."
        lines.extend(["", f"🗣️ Bạn đã nói:\n\"{t_show}\""])
    if feedback:
        lines.extend(["", f"💬 Nhận xét:\n{feedback}"])
    if highlights:
        lines.extend(["", f"✨ Điểm tốt:\n{highlights}"])
    if improvements:
        lines.extend(["", f"🎯 Cần cải thiện:\n{improvements}"])
    if unclear:
        lines.append("")
        lines.append("🔤 Từ cần chú ý phát âm:")
        for uw in unclear[:3]:
            if isinstance(uw, dict) and uw.get("word"):
                ipa = f" {uw.get('ipa')}" if uw.get("ipa") else ""
                tip = f" — {uw.get('tip')}" if uw.get("tip") else ""
                lines.append(f"• {uw['word']}{ipa}{tip}")
    if corrections:
        lines.append("")
        lines.append("✏️ Gợi ý sửa câu:")
        for c_item in corrections[:3]:
            if isinstance(c_item, dict) and c_item.get("original") and c_item.get("fixed"):
                reason = f" ({c_item.get('reason')})" if c_item.get("reason") else ""
                lines.append(f"• \"{c_item['original']}\" -> \"{c_item['fixed']}\"{reason}")
    casual = str(native.get("casual") or "").strip()
    polite = str(native.get("polite") or "").strip()
    if casual or polite:
        lines.append("")
        lines.append("🌟 Cách nói tự nhiên (Native Vibe):")
        if casual:
            lines.append(f"• Casual: {casual}")
        if polite:
            lines.append(f"• Polite: {polite}")
    if follow_up:
        lines.extend(["", f"❓ Câu hỏi tiếp theo (bấm mic trả lời luôn):\n{follow_up}"])

    save_note = "✅ Đã lưu vào SpeakUp" + (" + Google Drive." if saved_drive else ".")
    lines.extend(["", save_note])

    out = "\n".join(lines).replace("**", "").strip()
    if len(out) > 3900:
        out = out[:3897] + "..."
    return out


async def _assess_telegram_english_voice(
    chat_id: str,
    voice_obj: Dict[str, Any],
    topic: str = "Daily English Conversation",
    question: str = "",
) -> Tuple[str, bool]:
    """Download Telegram voice note, score English speaking via speaking_assessor, and save to english_sessions."""
    token = _get_bot_token()
    if not token:
        return "Thiếu TELEGRAM_BOT_TOKEN.", False
    file_id = str(voice_obj.get("file_id") or "").strip()
    if not file_id:
        return "Không tìm thấy file thoại.", False

    keys = _resolve_speaking_keys()
    if not keys["groq"] and (os.environ.get("RENDER") or os.environ.get("RENDER_EXTERNAL_URL")):
        return "Chưa cấu hình GROQ_API_KEY để nhận dạng giọng nói Tiếng Anh.", False
    if not keys["openrouter"] and not keys["gemini"]:
        return "Chưa cấu hình OPENROUTER_API_KEY hoặc GEMINI_API_KEY để chấm điểm Speaking.", False

    tmp_path = ""
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            meta_res = await client.get(f"https://api.telegram.org/bot{token}/getFile", params={"file_id": file_id})
            if meta_res.status_code != 200:
                return f"Không tải được metadata file thoại (HTTP {meta_res.status_code}).", False
            file_path = (meta_res.json().get("result") or {}).get("file_path") or ""
            if not file_path:
                return "Không tìm thấy đường dẫn file thoại trên Telegram.", False

            audio_res = await client.get(f"https://api.telegram.org/file/bot{token}/{file_path}")
            if audio_res.status_code != 200 or not audio_res.content:
                return f"Không tải được nội dung file thoại (HTTP {audio_res.status_code}).", False
            if len(audio_res.content) > 25 * 1024 * 1024:
                return "File thoại vượt quá giới hạn 25MB.", False

        raw_ext = (os.path.splitext(file_path)[1] or ".ogg").lower()
        allowed_exts = {".flac", ".mp3", ".mp4", ".mpeg", ".mpga", ".m4a", ".ogg", ".opus", ".wav", ".webm"}
        ext = ".ogg" if raw_ext == ".oga" or raw_ext not in allowed_exts else raw_ext
        mime_map = {
            ".ogg": "audio/ogg",
            ".opus": "audio/ogg",
            ".mp3": "audio/mpeg",
            ".mpga": "audio/mpeg",
            ".mpeg": "audio/mpeg",
            ".m4a": "audio/mp4",
            ".mp4": "audio/mp4",
            ".wav": "audio/wav",
            ".webm": "audio/webm",
            ".flac": "audio/flac",
        }
        mime = mime_map.get(ext, "audio/ogg")

        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tf:
            tf.write(audio_res.content)
            tmp_path = tf.name

        from app.ai.speaking_assessor import assess_speaking_file, upload_audio_to_gdrive

        res = await asyncio.to_thread(
            assess_speaking_file,
            tmp_path,
            api_key=keys["gemini"],
            topic=topic,
            question=question,
            openrouter_api_key=keys["openrouter"],
            openrouter_model=keys["openrouter_model"],
            groq_api_key=keys["groq"],
        )

        audio_url = ""
        saved_drive = False
        if keys["gdrive"]:
            drive_res = await asyncio.to_thread(
                upload_audio_to_gdrive,
                audio_res.content,
                f"telegram_voice{ext}",
                mime,
                keys["gdrive"],
                topic,
            )
            if drive_res.get("saved"):
                saved_drive = True
                audio_url = str(drive_res.get("url") or "")

        dur_sec = int(voice_obj.get("duration") or 0)
        duration_str = f"{dur_sec // 60}m{dur_sec % 60:02d}s" if dur_sec > 0 else ""

        scores = res.get("scores") or {}
        session_id = f"tg-{int(time.time() * 1000)}"
        today_str = _get_vn_today().isoformat()
        conn = get_db_connection()
        try:
            conn.execute(
                """
                INSERT INTO english_sessions (
                    id, date, topic, duration, pronunciation, vocabulary, grammar, fluency,
                    feedback, highlights, improvements, audio_url, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                """,
                (
                    session_id,
                    today_str,
                    topic,
                    duration_str,
                    float(scores.get("pronunciation") or 0),
                    float(scores.get("vocabulary") or 0),
                    float(scores.get("grammar") or 0),
                    float(scores.get("fluency") or 0),
                    str(res.get("feedback") or ""),
                    str(res.get("highlights") or ""),
                    str(res.get("improvements") or ""),
                    audio_url,
                ),
            )
            conn.commit()
        finally:
            conn.close()

        unclear_items = []
        for uw in (res.get("unclear_words") or [])[:5]:
            if isinstance(uw, dict) and uw.get("word"):
                unclear_items.append({
                    "word": str(uw.get("word") or "").strip(),
                    "ipa": str(uw.get("ipa") or "").strip(),
                    "tip": str(uw.get("tip") or "").strip(),
                })
        _LAST_SPEAK_WORDS[str(chat_id)] = unclear_items

        state = _get_speak_mode(chat_id)
        if state.get("active"):
            _set_speak_mode(chat_id, True, topic, str(res.get("follow_up_question") or ""))

        reply_txt = _format_speaking_telegram_reply(res, topic, duration_str, saved_drive)
        return reply_txt, True
    except ValueError as ve:
        return f"⚠️ {ve}", False
    except Exception as e:
        logger.warning(f"[Telegram SpeakUp] Error: {e}")
        return f"⚠️ Lỗi khi chấm điểm bài nói Tiếng Anh: {str(e)[:180]}", False
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass


from app.ai.voice_stt import (
    build_voice_context_bundle as _build_voice_context_bundle,
    is_whisper_hallucination as _is_whisper_hallucination,
    refine_voice_transcript,
    transcribe_telegram_voice,
)


async def _refine_voice_transcript(raw_text: str, chat_id: str = "") -> str:
    hist = _load_chat_history(str(chat_id), limit=3) if chat_id else []
    return await refine_voice_transcript(raw_text, recent_history=hist)


async def _transcribe_telegram_voice(file_id: str, chat_id: str = "") -> Tuple[str, str]:
    hist = _load_chat_history(str(chat_id), limit=3) if chat_id else []
    return await transcribe_telegram_voice(file_id, _get_bot_token(), recent_history=hist)


async def _extract_receipt_from_photo(file_id: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """Download Telegram photo and extract transaction JSON via OpenRouter Vision."""
    token = _get_bot_token()
    openrouter_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not token or not openrouter_key:
        return None, "Thiếu TELEGRAM_BOT_TOKEN hoặc OPENROUTER_API_KEY."

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            meta_res = await client.get(f"https://api.telegram.org/bot{token}/getFile", params={"file_id": file_id})
            if meta_res.status_code != 200:
                return None, f"Không tải được metadata ảnh (HTTP {meta_res.status_code})."
            file_path = (meta_res.json().get("result") or {}).get("file_path") or ""
            if not file_path:
                return None, "Không tìm thấy file ảnh trên Telegram."

            img_res = await client.get(f"https://api.telegram.org/file/bot{token}/{file_path}")
            if img_res.status_code != 200 or not img_res.content:
                return None, f"Không tải được ảnh (HTTP {img_res.status_code})."

            b64 = base64.b64encode(img_res.content).decode("ascii")
            img_ext = (os.path.splitext(file_path)[1] or ".jpg").lower()
            img_mime = "image/png" if img_ext == ".png" else ("image/webp" if img_ext == ".webp" else "image/jpeg")
            valid_cats = ", ".join(VALID_FINANCE_CATEGORIES.keys())
            today_iso = _get_vn_today().isoformat()
            prompt = (
                f"Check if this image is a genuine single purchase receipt or bank transfer confirmation slip. Today is {today_iso}. "
                "If the image is a dashboard, chart, spending summary table, app screenshot, chat screenshot, document, or NOT a single transaction receipt/transfer slip, "
                "return ONLY: {\"is_receipt\": false, \"reason\": \"short Vietnamese reason\"}. "
                f"Otherwise, valid categories: {valid_cats}. "
                "Return ONLY valid JSON: {\"is_receipt\": true, \"amount\": 45000, \"tx_type\": \"expense|income\", \"category\": \"Food\", \"description\": \"Short store/item name\", \"date\": \"YYYY-MM-DD\"}."
            )

            for model in ("google/gemini-2.5-flash-lite", "openai/gpt-4o-mini"):
                res = await client.post(
                    "https://openrouter.ai/api/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {openrouter_key}",
                        "Content-Type": "application/json",
                        "HTTP-Referer": "https://surgust.io.vn",
                    },
                    json={
                        "model": model,
                        "temperature": 0.1,
                        "response_format": {"type": "json_object"},
                        "messages": [{
                            "role": "user",
                            "content": [
                                {"type": "text", "text": prompt},
                                {"type": "image_url", "image_url": {"url": f"data:{img_mime};base64,{b64}"}},
                            ],
                        }],
                    },
                )
                if res.status_code == 200:
                    raw = (((res.json().get("choices") or [{}])[0]).get("message") or {}).get("content") or "{}"
                    from app.ai.speaking_assessor import _parse_json_response
                    parsed = _parse_json_response(raw)
                    if parsed.get("is_receipt") is False:
                        reason = str(parsed.get("reason") or "Ảnh không phải hóa đơn/biên lai giao dịch").strip()
                        return None, f"ℹ️ {reason} (không tự ghi giao dịch)."
                    raw_amt = parsed.get("amount")
                    try:
                        if isinstance(raw_amt, str):
                            raw_amt = raw_amt.replace(",", "").strip()
                        amt = float(raw_amt or 0)
                    except (TypeError, ValueError):
                        amt = 0.0
                    if amt > 0:
                        parsed["amount"] = amt
                        return parsed, ""
                else:
                    logger.warning(f"[Telegram OCR] {model} HTTP {res.status_code}: {res.text[:200]}")
            return None, "Không đọc được số tiền từ ảnh hóa đơn này."
    except Exception as e:
        logger.warning(f"[Telegram OCR] Error: {e}")
        return None, f"Lỗi đọc ảnh hóa đơn: {e}"


_PENDING_OCR_TX: Dict[str, Dict[str, Any]] = {}
_PENDING_SUB_RENEWALS: Dict[str, Dict[str, Any]] = {}
_SEEN_UPDATE_IDS: Dict[int, float] = {}


async def notify_subscription_renewal_candidate(cand: Dict[str, Any]) -> None:
    """Send an interactive Telegram confirmation message when an MB/SePay expense matches a subscription renewal."""
    import uuid
    token = uuid.uuid4().hex[:10]
    _PENDING_SUB_RENEWALS[token] = dict(cand)
    if len(_PENDING_SUB_RENEWALS) > 50:
        oldest_key = next(iter(_PENDING_SUB_RENEWALS))
        _PENDING_SUB_RENEWALS.pop(oldest_key, None)

    sub_name = str(cand.get("subscription_name") or "Gói đăng ký")
    old_amt = float(cand.get("old_amount") or 0)
    tx_amt = float(cand.get("tx_amount") or 0)
    tx_date = str(cand.get("tx_date") or "")
    due_date = str(cand.get("due_date") or "")
    new_end = str(cand.get("new_end_date") or "")
    tx_desc = str(cand.get("tx_description") or "")

    if cand.get("is_fee_addon"):
        existing_amt = float(cand.get("existing_renewal_amount") or old_amt)
        merged_total = float(cand.get("merged_total") or (existing_amt + tx_amt))
        msg_txt = (
            f"🔔 Phát hiện phí giao dịch MB đi kèm gói {sub_name}:\n"
            f"• Phí phát sinh: +{int(round(tx_amt)):,} VND\n"
            f"• Gộp vào lần gia hạn {tx_date}: {int(round(existing_amt)):,} + {int(round(tx_amt)):,} = {int(round(merged_total)):,} VND\n"
            f"• Nội dung MB: {tx_desc}\n\n"
            f"Xác nhận gộp khoản phí này vào gói {sub_name}?"
        )
        ok_label = f"✅ Gộp vào gói ({int(round(merged_total)):,} đ)"
    else:
        price_line = f"• Số tiền thu MB: {int(round(tx_amt)):,} VND"
        if abs(tx_amt - old_amt) >= 1.0:
            price_line += f" (giá cũ {int(round(old_amt)):,} VND -> tự cập nhật giá mới)"

        msg_txt = (
            f"🔔 Phát hiện giao dịch MB khớp ngày gia hạn:\n"
            f"• Gói: {sub_name}\n"
            f"{price_line}\n"
            f"• Ngày giao dịch: {tx_date} (hạn: {due_date})\n"
            f"• Nội dung MB: {tx_desc}\n"
            f"• Chu kỳ mới dự kiến: {tx_date} → {new_end}\n\n"
            f"Xác nhận đây là giao dịch gia hạn gói này?"
        )
        ok_label = "✅ Xác nhận gia hạn"

    markup = {
        "inline_keyboard": [
            [
                {"text": ok_label, "callback_data": f"sub_ren_ok_{token}"},
                {"text": "❌ Không phải", "callback_data": f"sub_ren_no_{token}"},
            ]
        ]
    }
    for cid in _get_allowed_chat_ids():
        await send_telegram_message(cid, msg_txt, reply_markup=markup)


def _is_duplicate_update(update_id: Any) -> bool:
    if update_id is None:
        return False
    try:
        uid = int(update_id)
    except Exception:
        return False
    now = time.monotonic()
    for k in [k for k, ts in _SEEN_UPDATE_IDS.items() if now - ts > 300.0]:
        _SEEN_UPDATE_IDS.pop(k, None)
    if uid in _SEEN_UPDATE_IDS:
        return True
    _SEEN_UPDATE_IDS[uid] = now
    return False


async def handle_telegram_update(update: Dict[str, Any]) -> bool:
    """Process an incoming Telegram webhook update. Returns True if DB data mutated."""
    if _is_duplicate_update(update.get("update_id")):
        return False

    cb = update.get("callback_query")
    if isinstance(cb, dict):
        cb_id = str(cb.get("id") or "")
        cb_data = str(cb.get("data") or "")
        cb_msg = cb.get("message") or {}
        cb_chat = cb_msg.get("chat") or {}
        cb_chat_id = cb_chat.get("id")
        cb_msg_id = cb_msg.get("message_id")
        if cb_chat_id is None:
            return False

        allowed = _get_allowed_chat_ids()
        if allowed and str(cb_chat_id) not in allowed:
            await answer_callback_query(cb_id, "Unauthorized")
            return False

        if cb_data.startswith("sub_ren_ok_") or cb_data.startswith("sub_ren_no_"):
            is_ok = cb_data.startswith("sub_ren_ok_")
            token = cb_data.split("_", 3)[3].strip() if cb_data.count("_") >= 3 else ""
            cand = _PENDING_SUB_RENEWALS.pop(token, None)
            if not is_ok:
                await answer_callback_query(cb_id, "Đã bỏ qua")
                if cb_msg_id:
                    await edit_telegram_message(cb_chat_id, int(cb_msg_id), "❌ Đã bỏ qua (không phải gia hạn gói đăng ký).", reply_markup={"inline_keyboard": []})
                return False
            if not cand:
                await answer_callback_query(cb_id, "Phiên xác nhận đã hết hạn hoặc đã xử lý")
                return False
            from app.routers.subscriptions import confirm_subscription_renewal
            conn = get_db_connection()
            try:
                res = confirm_subscription_renewal(
                    conn,
                    int(cand["subscription_id"]),
                    renewed_date=str(cand.get("tx_date") or ""),
                    amount=float(cand.get("tx_amount") or 0),
                    tx_id=cand.get("tx_id"),
                    note=str(cand.get("tx_description") or "")[:120],
                    source="sepay_confirmed",
                )
                conn.commit()
            finally:
                conn.close()
            try:
                from app.main import sync_manager
                sync_manager.broadcast({"event": "data_changed", "tab": "subscriptions", "action": "renew", "id": res["id"]})
            except Exception:
                pass
            await answer_callback_query(cb_id, "✅ Đã xác nhận gia hạn!")
            if cb_msg_id:
                if res.get("merged_fee"):
                    done_msg = (
                        f"✅ Đã gộp phí (+{int(round(res.get('added_amount') or 0)):,} VND) vào gói {res['name']}:\n"
                        f"• Tổng kỳ {res['start_date']}: {int(round(res['new_amount'])):,} VND (đã cập nhật giá mới)"
                    )
                else:
                    price_note = f" (cập nhật giá mới từ {int(round(res['old_amount'])):,} -> {int(round(res['new_amount'])):,} VND)" if res.get("price_changed") else ""
                    done_msg = f"✅ Đã xác nhận gia hạn {res['name']}:\n• Ngày: {res['start_date']} → {res['end_date']}\n• Số tiền: {int(round(res['new_amount'])):,} VND{price_note}"
                await edit_telegram_message(
                    cb_chat_id,
                    int(cb_msg_id),
                    done_msg,
                    reply_markup={"inline_keyboard": []},
                )
            return True

        if cb_data.startswith("ocrsave:") or cb_data.startswith("ocrcancel:"):
            pid = cb_data.split(":", 1)[1].strip()
            item = _PENDING_OCR_TX.pop(pid, None)
            if cb_data.startswith("ocrcancel:"):
                await answer_callback_query(cb_id, "Đã bỏ qua hóa đơn")
                if cb_msg_id:
                    await edit_telegram_message(cb_chat_id, int(cb_msg_id), "❌ Đã bỏ qua ảnh hóa đơn này (không ghi vào chi tiêu).", reply_markup={"inline_keyboard": []})
                return False
            if not item:
                await answer_callback_query(cb_id, "Phiên xác nhận đã hết hạn hoặc đã xử lý")
                return False
            date_iso = item["date_iso"]
            created_at_vn = f"{date_iso} {datetime.datetime.now(VN_TZ).strftime('%H:%M:%S')}"
            conn = get_db_connection()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    INSERT INTO transactions (
                        date, month, week, type, amount, category, description, raw_description,
                        ai_confidence, is_manual_category, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0.9, 0, ?, CURRENT_TIMESTAMP)
                    """,
                    (
                        date_iso, item["month_iso"], item["week_iso"], item["tx_type"],
                        item["amt"], item["cat"], item["desc"], f"[OCR] {item['desc']}", created_at_vn,
                    ),
                )
                tx_id = int(c.lastrowid)
                conn.commit()
            finally:
                conn.close()
            await answer_callback_query(cb_id, "✅ Đã lưu giao dịch!")
            if cb_msg_id:
                await edit_telegram_message(
                    cb_chat_id,
                    int(cb_msg_id),
                    f"✅ Đã lưu giao dịch OCR (#{tx_id}):\n• {item['desc']} — {int(item['amt']):,} VND ({item['cat']}, {date_iso})",
                    reply_markup={"inline_keyboard": []},
                )
            try:
                from app.routers.budgets import check_and_send_budget_alerts
                await check_and_send_budget_alerts(date_iso[:7] if len(date_iso) >= 7 else None)
            except Exception:
                pass
            return True

        if cb_data.startswith("habdone:") or cb_data.startswith("habtoggle:"):
            is_toggle = cb_data.startswith("habtoggle:")
            try:
                hid = int(cb_data.split(":", 1)[1])
            except Exception:
                await answer_callback_query(cb_id, "ID không hợp lệ")
                return False
            today_str = _get_vn_today().isoformat()
            h_name = ""
            now_done = True
            conn = get_db_connection()
            try:
                h_row = conn.execute("SELECT name FROM habits WHERE id = ?", (hid,)).fetchone()
                h_name = str(h_row["name"]) if h_row else ""
                c = conn.cursor()
                exists = c.execute(
                    "SELECT 1 FROM habit_logs WHERE habit_id = ? AND date = ? AND status = 1",
                    (hid, today_str),
                ).fetchone()
                if is_toggle and exists:
                    c.execute("DELETE FROM habit_logs WHERE habit_id = ? AND date = ?", (hid, today_str))
                    c.execute("UPDATE habits SET streak = MAX(0, streak - 1), updated_at = CURRENT_TIMESTAMP WHERE id = ?", (hid,))
                    now_done = False
                elif not exists:
                    c.execute("DELETE FROM deleted_records WHERE table_name = 'habit_logs' AND record_uid LIKE ?", (f"%||{today_str}",))
                    c.execute("INSERT OR IGNORE INTO habit_logs (habit_id, date, status) VALUES (?, ?, 1)", (hid, today_str))
                    if c.rowcount > 0:
                        c.execute("UPDATE habits SET streak = streak + 1, best_streak = MAX(best_streak, streak + 1), updated_at = CURRENT_TIMESTAMP WHERE id = ?", (hid,))
                    now_done = True
                conn.commit()
            finally:
                conn.close()
            toast = f"✅ Đã tích: {h_name or 'habit'}" if now_done else f"⬜ Đã bỏ tích: {h_name or 'habit'}"
            await answer_callback_query(cb_id, toast)
            if cb_msg_id:
                kb = build_habits_checkin_keyboard() or {"inline_keyboard": []}
                orig_txt = str(cb_msg.get("text") or "").strip()
                new_txt = _build_habits_list() if (not orig_txt or orig_txt.startswith("🔥")) else orig_txt
                await edit_telegram_message(cb_chat_id, int(cb_msg_id), new_txt, reply_markup=kb)
            return True

        if cb_data.startswith("tododone:"):
            try:
                tid = int(cb_data.split(":", 1)[1])
            except Exception:
                await answer_callback_query(cb_id, "ID không hợp lệ")
                return False
            conn = get_db_connection()
            try:
                conn.execute(
                    "UPDATE todos SET status = 'completed', completed_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (tid,),
                )
                conn.commit()
            finally:
                conn.close()
            await answer_callback_query(cb_id, "✓ Đã hoàn thành việc!")
            if cb_msg_id:
                kb = build_tasks_complete_keyboard() or {"inline_keyboard": []}
                await edit_telegram_message(cb_chat_id, int(cb_msg_id), _build_tasks_list(), reply_markup=kb)
            return True

        if cb_data.startswith("vocabok:") or cb_data.startswith("vocabagain:"):
            is_ok = cb_data.startswith("vocabok:")
            vid = cb_data.split(":", 1)[1].strip()
            today_vn = _get_vn_today()
            conn = get_db_connection()
            try:
                row = conn.execute("SELECT id, word, review_interval, status FROM english_vocab WHERE id = ?", (vid,)).fetchone()
                if not row:
                    await answer_callback_query(cb_id, "Không tìm thấy từ vựng")
                    return False
                cur_int = int(row["review_interval"] or 1)
                if is_ok:
                    next_int = 3 if cur_int <= 1 else (7 if cur_int <= 3 else (14 if cur_int <= 7 else 30))
                    new_status = "mastered" if next_int >= 30 else "practicing"
                    next_date = (today_vn + datetime.timedelta(days=next_int)).isoformat()
                    msg_ans = f"✓ Nhớ rồi! Ôn lại sau {next_int} ngày"
                else:
                    next_int = 1
                    new_status = "practicing"
                    next_date = (today_vn + datetime.timedelta(days=1)).isoformat()
                    msg_ans = "↻ Đã hẹn ôn lại vào ngày mai"
                conn.execute(
                    "UPDATE english_vocab SET review_interval = ?, next_review_date = ?, status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (next_int, next_date, new_status, vid),
                )
                conn.commit()
            finally:
                conn.close()
            await answer_callback_query(cb_id, msg_ans)
            return True

        if cb_data == "speak:savevocab":
            words = _LAST_SPEAK_WORDS.get(str(cb_chat_id)) or []
            if not words:
                await answer_callback_query(cb_id, "Không còn từ mới nào từ lượt nói gần nhất")
                return False
            today_iso = _get_vn_today().isoformat()
            tomorrow_iso = (_get_vn_today() + datetime.timedelta(days=1)).isoformat()
            added_words: List[str] = []
            conn = get_db_connection()
            try:
                existing = {
                    str(r["word"]).strip().lower()
                    for r in conn.execute("SELECT word FROM english_vocab").fetchall()
                }
                for idx, w in enumerate(words):
                    word_txt = w["word"]
                    if not word_txt or word_txt.lower() in existing:
                        continue
                    vid = f"spk-{int(time.time() * 1000)}-{idx}"
                    conn.execute(
                        """
                        INSERT INTO english_vocab (id, word, phonetic, meaning, example, context, date_added, status, review_interval, next_review_date)
                        VALUES (?, ?, ?, ?, '', 'SpeakUp Telegram', ?, 'new', 1, ?)
                        """,
                        (vid, word_txt, w.get("ipa", ""), w.get("tip", "Luyện phát âm SpeakUp"), today_iso, tomorrow_iso),
                    )
                    existing.add(word_txt.lower())
                    added_words.append(word_txt)
                conn.commit()
            finally:
                conn.close()
            _LAST_SPEAK_WORDS.pop(str(cb_chat_id), None)
            if added_words:
                await answer_callback_query(cb_id, f"✓ Đã lưu {len(added_words)} từ vào Vocab!")
                await send_telegram_message(cb_chat_id, f"📚 Đã thêm vào kho từ vựng (/vocab): {', '.join(added_words)}")
            else:
                await answer_callback_query(cb_id, "Các từ này đã có sẵn trong Vocab rồi!")
            return bool(added_words)

        if cb_data == "speak:stop":
            _set_speak_mode(str(cb_chat_id), False)
            await answer_callback_query(cb_id, "Đã tắt chế độ luyện nói Tiếng Anh")
            if cb_msg_id:
                orig_txt = str(cb_msg.get("text") or "").strip()
                await edit_telegram_message(
                    cb_chat_id,
                    int(cb_msg_id),
                    orig_txt,
                    reply_markup={"inline_keyboard": []},
                )
            await send_telegram_message(cb_chat_id, "✅ Đã kết thúc chế độ luyện nói Tiếng Anh. Bạn có thể nhắn hoặc gửi voice tiếng Việt như bình thường.")
            return False

        if cb_data.startswith("todook:"):
            await answer_callback_query(cb_id, "Đã giữ nguyên phân loại!")
            orig_txt = str(cb_msg.get("text") or "").split("\n\nChọn mục bên dưới")[0]
            if cb_msg_id:
                await edit_telegram_message(
                    cb_chat_id,
                    int(cb_msg_id),
                    f"{orig_txt}\n\n✅ Đã xác nhận phân loại.",
                    reply_markup={"inline_keyboard": []},
                )
            return False

        if cb_data.startswith("todocat:"):
            parts = cb_data.split(":", 2)
            if len(parts) == 3:
                try:
                    todo_id = int(parts[1])
                except Exception:
                    await answer_callback_query(cb_id, "ID không hợp lệ")
                    return False
                db_cat, cat_label = _normalize_todo_category(parts[2].strip())
                conn = get_db_connection()
                todo_title = ""
                todo_due = ""
                try:
                    row = conn.execute("SELECT id, title, due_date FROM todos WHERE id = ?", (todo_id,)).fetchone()
                    if not row:
                        await answer_callback_query(cb_id, "Không tìm thấy việc cần làm")
                        return False
                    todo_title = str(row["title"] or "")
                    todo_due = str(row["due_date"] or "")
                    conn.execute(
                        "UPDATE todos SET category = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (db_cat, todo_id),
                    )
                    conn.commit()
                finally:
                    conn.close()

                await answer_callback_query(cb_id, f"Đã đổi sang {cat_label}!")
                if cb_msg_id:
                    updated_txt = (
                        f"📌 Việc cần làm #{todo_id}: {todo_title}\n"
                        f"• Hạn: {todo_due}\n"
                        f"• ✅ Đã phân loại: {cat_label}\n\n"
                        f"Bấm chọn mục khác nếu muốn đổi lại:"
                    )
                    await edit_telegram_message(
                        cb_chat_id,
                        int(cb_msg_id),
                        updated_txt,
                        reply_markup=build_todo_category_keyboard(todo_id, db_cat),
                    )
                return True

        if cb_data.startswith("txok:"):
            await answer_callback_query(cb_id, "Đã giữ nguyên phân loại!")
            orig_txt = str(cb_msg.get("text") or "").split("\n\nChọn mục bên dưới")[0]
            if cb_msg_id:
                await edit_telegram_message(
                    cb_chat_id,
                    int(cb_msg_id),
                    f"{orig_txt}\n\n✅ Đã xác nhận phân loại.",
                    reply_markup={"inline_keyboard": []},
                )
            return False

        if cb_data.startswith("txcat:"):
            parts = cb_data.split(":", 2)
            if len(parts) == 3:
                try:
                    tx_id = int(parts[1])
                except Exception:
                    await answer_callback_query(cb_id, "ID không hợp lệ")
                    return False
                new_cat = parts[2].strip()
                if new_cat not in VALID_FINANCE_CATEGORIES:
                    await answer_callback_query(cb_id, "Danh mục không hợp lệ")
                    return False

                conn = get_db_connection()
                desc_for_rule = ""
                tx_amt = 0.0
                tx_date = ""
                tx_type = "expense"
                try:
                    row = conn.execute("SELECT id, type, amount, description, raw_description, date FROM transactions WHERE id = ?", (tx_id,)).fetchone()
                    if not row:
                        await answer_callback_query(cb_id, "Không tìm thấy giao dịch")
                        return False
                    tx_type = str(row["type"] or "expense").lower()
                    desc_for_rule = str(row["description"] or row["raw_description"] or "").strip()
                    tx_amt = float(row["amount"] or 0)
                    tx_date = str(row["date"] or "")
                    conn.execute(
                        "UPDATE transactions SET category = ?, is_manual_category = 1, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (new_cat, tx_id),
                    )
                    conn.commit()
                finally:
                    conn.close()

                if desc_for_rule:
                    try:
                        from app.ai.categorizer import learn_user_rule
                        learn_user_rule(desc_for_rule, new_cat)
                    except Exception:
                        pass

                await answer_callback_query(cb_id, f"Đã đổi sang {new_cat}!")
                if cb_msg_id:
                    amt_val = int(round(tx_amt))
                    hdr = f"💰 Tiền vào: +{amt_val:,} VND" if tx_type == "income" else f"💸 Tiền ra: -{amt_val:,} VND"
                    updated_txt = (
                        f"{hdr}\n"
                        f"• Nội dung: {desc_for_rule}\n"
                        f"• Ngày: {tx_date}\n"
                        f"• ✅ Đã phân loại: {new_cat}\n\n"
                        f"Bấm chọn mục khác nếu muốn đổi lại:"
                    )
                    kb = build_income_category_keyboard(tx_id, new_cat) if tx_type == "income" else build_expense_category_keyboard(tx_id, new_cat)
                    await edit_telegram_message(
                        cb_chat_id,
                        int(cb_msg_id),
                        updated_txt,
                        reply_markup=kb,
                    )
                try:
                    from app.routers.budgets import check_and_send_budget_alerts
                    await check_and_send_budget_alerts(tx_date[:7] if len(tx_date) >= 7 else None)
                except Exception:
                    pass
                return True
        return False

    msg = update.get("message") or update.get("edited_message")
    if not isinstance(msg, dict):
        return False

    chat = msg.get("chat") or {}
    chat_id = chat.get("id")
    if chat_id is None:
        return False

    allowed = _get_allowed_chat_ids()
    if allowed and str(chat_id) not in allowed:
        logger.warning(f"[Telegram] Rejected unauthorized chat_id={chat_id}")
        await send_telegram_message(chat_id, f"Unauthorized chat_id: {chat_id}")
        return False

    text = str(msg.get("text") or "").strip()
    voice_prefix = ""
    if not text:
        photos = msg.get("photo")
        if isinstance(photos, list) and photos:
            best_photo = photos[-1] if isinstance(photos[-1], dict) else {}
            fid = str(best_photo.get("file_id") or "")
            if fid:
                parsed, err = await _extract_receipt_from_photo(fid)
                if err or not parsed:
                    await send_telegram_message(chat_id, err or "Không đọc được hóa đơn.")
                    return False
                amt = float(parsed.get("amount") or 0)
                cat = str(parsed.get("category") or "Other").strip()
                if cat not in VALID_FINANCE_CATEGORIES:
                    cat = "Other"
                tx_type = str(parsed.get("tx_type") or VALID_FINANCE_CATEGORIES.get(cat, "expense")).lower()
                if tx_type not in ("expense", "income"):
                    tx_type = "expense"
                date_iso, month_iso, week_iso = parse_vietnamese_date(str(parsed.get("date") or _get_vn_today().isoformat()))
                desc = str(parsed.get("description") or cat).strip()
                import secrets as _sec
                pid = _sec.token_hex(6)
                _PENDING_OCR_TX[pid] = {
                    "date_iso": date_iso,
                    "month_iso": month_iso,
                    "week_iso": week_iso,
                    "tx_type": tx_type,
                    "amt": amt,
                    "cat": cat,
                    "desc": desc,
                }
                preview_txt = (
                    f"🧾 Nhận diện hóa đơn (chờ bạn xác nhận):\n"
                    f"• Số tiền: {int(amt):,} VND ({'Chi' if tx_type == 'expense' else 'Thu'})\n"
                    f"• Danh mục: {cat}\n"
                    f"• Nội dung: {desc}\n"
                    f"• Ngày: {date_iso}\n\n"
                    f"Bấm nút bên dưới để lưu hoặc bỏ qua:"
                )
                kb = {
                    "inline_keyboard": [[
                        {"text": "✅ Xác nhận lưu", "callback_data": f"ocrsave:{pid}"},
                        {"text": "❌ Bỏ qua", "callback_data": f"ocrcancel:{pid}"},
                    ]]
                }
                await send_telegram_message(chat_id, preview_txt, reply_markup=kb)
                return False

        voice_obj = msg.get("voice") or msg.get("audio")
        loc_obj = msg.get("location")
        if isinstance(loc_obj, dict) and loc_obj.get("latitude") is not None and loc_obj.get("longitude") is not None:
            lat = float(loc_obj["latitude"])
            lon = float(loc_obj["longitude"])
            now_vn = datetime.datetime.now(VN_TZ)
            tst = int(now_vn.timestamp())
            conn = get_db_connection()
            try:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO location_points (
                        tst, date, time, lat, lon, acc, alt, vel, batt, tid, device, trigger, place_name
                    ) VALUES (?, ?, ?, ?, ?, 15, 0, 0, -1, 'TG', 'telegram_pin', 'tg', '')
                    """,
                    (tst, now_vn.strftime("%Y-%m-%d"), now_vn.strftime("%H:%M"), lat, lon),
                )
                conn.commit()
            finally:
                conn.close()
            await send_telegram_message(
                chat_id,
                f"📍 Đã lưu vị trí của bạn ({lat:.5f}, {lon:.5f}). Bây giờ bạn có thể hỏi: \"Tìm quán ăn gần tôi\".",
            )
            return True

        if isinstance(voice_obj, dict) and voice_obj.get("file_id"):
            caption = str(msg.get("caption") or "").strip().lower()
            speak_state = _get_speak_mode(str(chat_id))
            speak_kws = ("speak", "english", "tiếng anh", "chấm điểm", "chấm nói")
            if speak_state.get("active") or any(k in caption for k in speak_kws):
                topic = str(speak_state.get("topic") or "Daily English Conversation")
                question = str(speak_state.get("question") or "")
                await send_telegram_message(chat_id, "⏳ Đang nghe và chấm điểm bài nói Tiếng Anh của bạn...")
                speak_reply, speak_mutated = await _assess_telegram_english_voice(
                    str(chat_id), voice_obj, topic=topic, question=question
                )
                kb = build_speak_stop_keyboard(has_vocab=bool(_LAST_SPEAK_WORDS.get(str(chat_id)))) if speak_state.get("active") else (
                    build_speak_stop_keyboard(has_vocab=True) if _LAST_SPEAK_WORDS.get(str(chat_id)) else None
                )
                await send_telegram_message(chat_id, speak_reply, reply_markup=kb)
                return speak_mutated

            transcript, err = await _transcribe_telegram_voice(str(voice_obj["file_id"]), str(chat_id))
            if err:
                await send_telegram_message(chat_id, err)
                return False
            text = transcript
            voice_prefix = f'🎙️ Nghe được: "{transcript}"\n\n'
        else:
            return False

    cmd = text.split()[0].lower()
    if cmd in ("/start", "/help"):
        help_text = (
            f"Life Hub OS Assistant Ready!\n"
            f"Your chat_id: {chat_id}\n\n"
            f"Commands:\n"
            f"/today - Daily summary (Finance, Tasks, Habits, Speaking)\n"
            f"/morning - Morning briefing (Calendar, Tasks, Expiring Subs)\n"
            f"/evening - Evening wrap-up (Spending, Habits, Speaking)\n"
            f"/birthdays - Family birthdays from memory\n"
            f"/vocab - Spaced repetition English vocab review\n"
            f"/speak [chủ đề] - Bật chế độ ghi âm & chấm điểm nói Tiếng Anh\n"
            f"/stop - Tắt chế độ luyện nói Tiếng Anh\n"
            f"/route - Xem lộ trình & số km đã đi hôm nay (OwnTracks)\n"
            f"/find <từ khóa> - Tìm quán ăn/địa điểm gần bạn qua Google Maps\n"
            f"179 - Kiểm tra tiến độ Học bổng STEM Chính phủ (NĐ 179 & HUST)\n"
            f"/log <nội dung> - Ghi nhanh mốc nhật ký trong ngày\n"
            f"/journal - Tổng hợp cuối ngày & lưu thẳng vào tab Journal\n"
            f"/addstt <sai = đúng> - Dạy bot sửa từ nghe nhầm khi ghi âm\n"
            f"/lifescore - Chấm điểm Life Score tuần (0-100)\n"
            f"/health - Xem sức khỏe (bước chân, giấc ngủ, nhịp tim)\n"
            f"/weekly - 7-day Weekly Digest\n"
            f"/hust - HUST K70 transcript, GPA/CPA & schedule\n"
            f"/importantmail - Important unread Gmail digest\n"
            f"/calendar - Google Calendar (next 7 days)\n"
            f"/gmail - Recent Gmail inbox\n"
            f"/tasks - Pending tasks\n"
            f"/habits - Today's habits\n"
            f"/finance - Month income, expense & top spending\n\n"
            f"Hoặc nhắn chữ / gửi Voice Note trực tiếp:\n"
            f"- \"Hôm nay uống cafe 45k, thêm việc tối ôn bài\"\n"
            f"- \"Ngày mai tôi có lịch gì không?\"\n"
            f"- \"Đặt lịch mai 9h-10h đi khám răng\""
        )
        await send_telegram_message(chat_id, help_text)
        return False

    if cmd in ("/today", "/summary"):
        await send_telegram_message(chat_id, _build_today_summary())
        return False
    if cmd == "/morning":
        await send_telegram_message(chat_id, await build_morning_briefing())
        return False
    if cmd == "/evening":
        await send_telegram_message(chat_id, build_evening_summary(), reply_markup=build_habits_checkin_keyboard())
        return False
    if cmd in ("/birthdays", "/birthday"):
        await send_telegram_message(chat_id, build_birthdays_list())
        return False
    if cmd == "/vocab":
        v_txt, v_kb = build_vocab_review_payload()
        await send_telegram_message(chat_id, v_txt, reply_markup=v_kb)
        return False
    if cmd == "/weekly":
        await send_telegram_message(chat_id, build_weekly_digest())
        return False
    if cmd in ("/hust", "/diem"):
        await send_telegram_message(chat_id, build_hust_summary_text())
        return False
    if cmd in ("/importantmail", "/impmail"):
        await send_telegram_message(chat_id, await check_and_send_important_gmail(dry_run=True))
        return False
    if cmd in ("/calendar", "/cal"):
        await send_telegram_message(chat_id, await _build_calendar_summary())
        return False
    if cmd in ("/gmail", "/mail"):
        await send_telegram_message(chat_id, await _build_gmail_summary())
        return False
    if cmd == "/tasks":
        await send_telegram_message(chat_id, _build_tasks_list(), reply_markup=build_tasks_complete_keyboard())
        return False
    if cmd == "/habits":
        await send_telegram_message(chat_id, _build_habits_list(), reply_markup=build_habits_checkin_keyboard())
        return False
    if cmd == "/finance":
        await send_telegram_message(chat_id, _build_finance_summary())
        return False
    if cmd in ("/route", "/km", "/location"):
        await send_telegram_message(chat_id, _build_route_summary())
        return False
    cmd_clean = re.sub(r"[.,!?]+$", "", cmd)
    if cmd_clean in ("179", "/179"):
        from app.ai.scholarship_179 import check_scholarship_179_status
        await send_telegram_message(chat_id, await check_scholarship_179_status())
        return False
    if cmd == "/log":
        log_body = text[len(text.split()[0]):].strip()
        if not log_body:
            await send_telegram_message(chat_id, "Hãy nhập nội dung sau /log, ví dụ: /log Bây giờ tôi về nhà")
            return False
        now_vn = datetime.datetime.now(VN_TZ)
        conn = get_db_connection()
        try:
            conn.execute(
                "INSERT INTO daily_activity_logs (date, time, content, source) VALUES (?, ?, ?, 'telegram')",
                (now_vn.strftime("%Y-%m-%d"), now_vn.strftime("%H:%M"), log_body),
            )
            conn.commit()
        finally:
            conn.close()
        await send_telegram_message(chat_id, f"📝 Đã ghi nhật ký lúc {now_vn.strftime('%H:%M')}: {log_body}")
        return True
    if cmd in ("/journal", "/wrapup"):
        j_msg, _ = await synthesize_and_save_daily_journal()
        await send_telegram_message(chat_id, j_msg)
        return True
    if cmd == "/addstt":
        arg = text[len(text.split()[0]):].strip()
        if not arg:
            await send_telegram_message(chat_id, "Ví dụ: /addstt ô tắc = OwnTracks  hoặc  /addstt Giải tích II")
            return False
        from app.ai.voice_stt import add_voice_vocab_entry
        if "=" in arg:
            w_part, r_part = arg.split("=", 1)
            entry = add_voice_vocab_entry(w_part, r_part)
        elif "->" in arg:
            w_part, r_part = arg.split("->", 1)
            entry = add_voice_vocab_entry(w_part, r_part)
        else:
            entry = add_voice_vocab_entry(arg)
        await send_telegram_message(chat_id, f"🎙️ Đã lưu quy tắc STT mới: {entry}")
        return False
    if cmd in ("/lifescore", "/score"):
        from app.ai.life_score import compute_weekly_life_score, format_weekly_life_score_text
        conn = get_db_connection()
        try:
            ls_data = compute_weekly_life_score(conn)
        finally:
            conn.close()
        await send_telegram_message(chat_id, format_weekly_life_score_text(ls_data))
        return False
    if cmd in ("/health", "/suckhoe", "/steps"):
        from app.routers.health import format_health_summary_for_telegram
        conn = get_db_connection()
        try:
            health_msg = format_health_summary_for_telegram(conn)
        finally:
            conn.close()
        await send_telegram_message(chat_id, health_msg)
        return False
    if cmd in ("/find", "/nearby"):
        q_arg = text[len(text.split()[0]):].strip() or "quán ăn gần tôi"
        from app.ai.places_search import search_and_format_places_for_telegram
        place_reply = await search_and_format_places_for_telegram(q_arg)
        await send_telegram_message(chat_id, place_reply)
        return False
    if cmd in ("/speak", "/english"):
        topic_arg = text[len(text.split()[0]):].strip()
        topic = topic_arg or "Daily English Conversation"
        _set_speak_mode(str(chat_id), True, topic, "")
        await send_telegram_message(
            chat_id,
            (
                f"🎙️ Đã bật chế độ luyện nói Tiếng Anh (SpeakUp)\n"
                f"• Chủ đề: {topic}\n\n"
                f"Hãy bấm giữ nút mic trên Telegram và nói Tiếng Anh. "
                f"Bot sẽ tự chấm điểm (Pronunciation, Fluency, Vocabulary, Grammar), "
                f"chỉ ra lỗi phát âm/ngữ pháp, gợi ý cách nói tự nhiên và lưu thẳng vào tab SpeakUp.\n\n"
                f"Khi xong, bấm nút bên dưới hoặc gõ /stop."
            ),
            reply_markup=build_speak_stop_keyboard(),
        )
        return False
    if cmd in ("/stop", "/endspeak"):
        _set_speak_mode(str(chat_id), False)
        await send_telegram_message(chat_id, "✅ Đã tắt chế độ luyện nói Tiếng Anh. Bot đã quay lại chế độ trợ lý cá nhân.")
        return False

    low_nl = (text or "").strip().lower()
    if low_nl in ("lên bus", "len bus", "lên xe bus", "len xe bus", "lên xe buýt", "len xe buyt", "lên xe", "len xe"):
        from app.routers.commute import start_bus_trip
        conn = get_db_connection()
        try:
            res_bus = start_bus_trip(conn)
        finally:
            conn.close()
        await send_telegram_message(chat_id, f"{voice_prefix}{res_bus['reply_text']}")
        return bool(res_bus.get("ok"))
    if low_nl in ("xuống xe", "xuong xe", "xuống bus", "xuong bus", "xuống xe buýt", "xuong xe buyt", "xuống xe bus", "xuong xe bus"):
        from app.routers.commute import alight_bus_trip
        conn = get_db_connection()
        try:
            res_al = alight_bus_trip(conn)
        finally:
            conn.close()
        await send_telegram_message(chat_id, f"{voice_prefix}{res_al['reply_text']}")
        return bool(res_al.get("ok"))
    if low_nl in ("hủy bus", "huy bus", "/cancelbus"):
        from app.routers.commute import cancel_active_trip
        conn = get_db_connection()
        try:
            res_cx = cancel_active_trip(conn)
        finally:
            conn.close()
        await send_telegram_message(chat_id, f"{voice_prefix}{res_cx['reply_text']}")
        return bool(res_cx.get("ok"))

    if any(
        p in low_nl
        for p in (
            "liệt kê tất cả các thói quen",
            "liệt kê thói quen",
            "các thói quen chưa tick",
            "thói quen chưa tick",
            "thói quen hôm nay",
            "danh sách thói quen",
        )
    ):
        await send_telegram_message(
            chat_id,
            f"{voice_prefix}{_build_habits_list()}",
            reply_markup=build_habits_checkin_keyboard(),
        )
        return False

    from app.ai.places_search import is_place_search_query, search_and_format_places_for_telegram
    if is_place_search_query(text):
        place_reply = await search_and_format_places_for_telegram(text)
        await send_telegram_message(chat_id, f"{voice_prefix}{place_reply}")
        return False

    reply, mutated, created_expenses, created_todos = await _handle_ai_message(str(chat_id), text)
    if len(created_expenses) == 1 and len(created_todos) == 0:
        exp = created_expenses[0]
        kb = build_income_category_keyboard(exp["id"], exp["category"]) if exp.get("tx_type") == "income" else build_expense_category_keyboard(exp["id"], exp["category"])
        await send_telegram_message(chat_id, f"{voice_prefix}{reply}\n\nChọn mục bên dưới nếu muốn đổi phân loại:", reply_markup=kb)
    elif len(created_todos) == 1 and len(created_expenses) == 0:
        td = created_todos[0]
        kb = build_todo_category_keyboard(td["id"], td["category"])
        await send_telegram_message(chat_id, f"{voice_prefix}{reply}\n\nChọn mục bên dưới nếu muốn đổi phân loại:", reply_markup=kb)
    else:
        await send_telegram_message(chat_id, f"{voice_prefix}{reply}")
        for exp in created_expenses[:5]:
            await notify_new_transaction_to_telegram(exp["id"], exp.get("tx_type", "expense"), exp["amount"], exp["description"], exp["category"], exp["date"])
    return mutated


async def check_and_send_calendar_reminders() -> int:
    """Check Google Calendar events starting within 1-35 mins and send 1-time Telegram reminders."""
    token = _get_bot_token()
    allowed = _get_allowed_chat_ids()
    gw_url, _ = _get_gworkspace_config()
    if not token or not allowed or not gw_url:
        return 0

    now_vn = datetime.datetime.now(VN_TZ)
    start_iso = now_vn.isoformat()
    end_iso = (now_vn + datetime.timedelta(minutes=40)).isoformat()
    res = await _call_gworkspace({"action": "calendar_list", "start": start_iso, "end": end_iso})
    if not res.get("ok"):
        return 0

    events = res.get("events") or []
    if not events:
        return 0

    conn = get_db_connection()
    c = conn.cursor()
    c.execute("SELECT value FROM settings WHERE key = 'tg_notified_cal_events'")
    row = c.fetchone()
    try:
        notified_list: List[str] = json.loads(row["value"]) if (row and row["value"]) else []
    except Exception:
        notified_list = []
    notified_set = set(notified_list)

    sent_count = 0
    for ev in events:
        if not isinstance(ev, dict) or ev.get("all_day"):
            continue
        start_str = str(ev.get("start") or "").strip()
        if not start_str:
            continue
        try:
            start_dt = datetime.datetime.strptime(start_str, "%Y-%m-%d %H:%M").replace(tzinfo=VN_TZ)
        except Exception:
            continue

        mins_left = round((start_dt - now_vn).total_seconds() / 60.0)
        if not (1 <= mins_left <= 35):
            continue

        ev_key = f"{ev.get('id') or ev.get('title')}||{start_str}"
        if ev_key in notified_set:
            continue

        title = str(ev.get("title") or "Sự kiện").strip()
        end_str = str(ev.get("end") or "").strip()
        loc = str(ev.get("location") or "").strip()
        lines = [
            f"⏰ Nhắc lịch sau {mins_left} phút nữa:",
            f"• {title}",
            f"• Thời gian: {start_str}" + (f" -> {end_str}" if end_str else ""),
        ]
        if loc:
            lines.append(f"• Địa điểm: {loc}")
        msg_text = "\n".join(lines)

        delivered = False
        for cid in allowed:
            if await send_telegram_message(cid, msg_text):
                delivered = True
        if delivered:
            notified_set.add(ev_key)
            notified_list.append(ev_key)
            sent_count += 1

    if sent_count > 0:
        trimmed = notified_list[-100:]
        c.execute(
            "INSERT INTO settings (key, value) VALUES ('tg_notified_cal_events', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (json.dumps(trimmed),),
        )
        conn.commit()
    conn.close()
    return sent_count



async def check_and_send_subscription_reminders() -> int:
    """Send 1 Telegram alert per day for active subscriptions expiring in 3, 2, or 1 days."""
    token = _get_bot_token()
    allowed = _get_allowed_chat_ids()
    if not token or not allowed:
        return 0

    today_vn = _get_vn_today()
    conn = get_db_connection()
    c = conn.cursor()
    c.execute("SELECT id, name, amount, billing_cycle, end_date, notes FROM subscriptions WHERE status = 'active'")
    subs = c.fetchall()
    if not subs:
        conn.close()
        return 0

    c.execute("SELECT value FROM settings WHERE key = 'tg_notified_sub_renewals'")
    row = c.fetchone()
    try:
        notified_list: List[str] = json.loads(row["value"]) if (row and row["value"]) else []
    except Exception:
        notified_list = []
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
        c.execute(
            "INSERT INTO settings (key, value) VALUES ('tg_notified_sub_renewals', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (json.dumps(trimmed),),
        )
        conn.commit()
    conn.close()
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
            lines.append(f"\n✅ Việc ưu tiên ({len(tasks)}):")
            for t in tasks:
                lines.append(f"• [{t['priority']}] {t['title']} ({t['due_date']})")
        else:
            lines.append("\n✅ Không có việc quá hạn hay gấp hôm nay.")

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
            lines.append("\n🔔 Gói sắp gia hạn (7 ngày tới):")
            for name, amt, dl, d_str in soon_subs:
                lines.append(f"• {name}: {amt:,}đ (còn {dl} ngày - {d_str})")

        # Next HUST Exam Countdown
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
                lines.append(f"\n📝 Môn thi gần nhất: {ex_row['title']} ({str(ex_row['date'])[:10]} {ex_row['start_time']}{loc_txt} — còn {ex_days} ngày)")
            except Exception:
                pass
    finally:
        conn.close()

    return "\n".join(lines)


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
        exp_row = c.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE date = ? AND type = 'expense'",
            (today_iso,),
        ).fetchone()
        cnt_row = c.execute("SELECT COUNT(*) FROM transactions WHERE date = ?", (today_iso,)).fetchone()
        inc_today = float(inc_row[0] or 0)
        exp_today = float(exp_row[0] or 0)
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
    else:
        return 0

    conn = get_db_connection()
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (target_key,)).fetchone()
        if row and str(row["value"] or "").strip() == today_iso:
            return 0
    finally:
        conn.close()

    if target_key == "tg_last_morning_brief":
        text = await build_morning_briefing()
    else:
        j_msg, _ = await synthesize_and_save_daily_journal(today_iso)
        text = f"{build_evening_summary()}\n\n{j_msg}"
        # Sunday evening: append Weekly Life Score once per ISO week
        if now_vn.weekday() == 6:
            iso_yr, iso_wk, _ = now_vn.date().isocalendar()
            wk_key = f"{iso_yr}-W{iso_wk:02d}"
            conn_w = get_db_connection()
            try:
                r_wk = conn_w.execute("SELECT value FROM settings WHERE key = 'tg_last_weekly_score'").fetchone()
                if not (r_wk and str(r_wk["value"] or "").strip() == wk_key):
                    from app.ai.life_score import compute_weekly_life_score, format_weekly_life_score_text
                    ls_txt = format_weekly_life_score_text(compute_weekly_life_score(conn_w))
                    text = f"{text}\n\n{ls_txt}"
                    conn_w.execute(
                        "INSERT INTO settings (key, value) VALUES ('tg_last_weekly_score', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (wk_key,),
                    )
                    conn_w.commit()
            except Exception:
                pass
            finally:
                conn_w.close()
    delivered = False
    ev_markup = build_habits_checkin_keyboard() if target_key == "tg_last_evening_brief" else None
    for cid in allowed:
        if await send_telegram_message(cid, text, reply_markup=ev_markup):
            delivered = True

    if delivered:
        conn = get_db_connection()
        try:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (target_key, today_iso),
            )
            conn.commit()
        finally:
            conn.close()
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
    for row in rows:
        content = str(row["content"] or "")
        for raw_line in content.splitlines():
            line = raw_line.strip().lstrip("-•*").strip()
            if not line:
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

    items = _extract_birthdays_from_notes()
    if not items:
        return 0

    today_vn = _get_vn_today()
    conn = get_db_connection()
    c = conn.cursor()
    row = c.execute("SELECT value FROM settings WHERE key = 'tg_notified_birthdays'").fetchone()
    try:
        notified_list: List[str] = json.loads(row["value"]) if (row and row["value"]) else []
    except Exception:
        notified_list = []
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
        c.execute(
            "INSERT INTO settings (key, value) VALUES ('tg_notified_birthdays', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (json.dumps(trimmed),),
        )
        conn.commit()
    conn.close()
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
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = 'tg_last_vocab_review'").fetchone()
        if row and str(row["value"] or "").strip() == today_iso:
            return 0
    finally:
        conn.close()

    text, kb = build_vocab_review_payload()
    if not kb:
        return 0
    delivered = False
    for cid in allowed:
        if await send_telegram_message(cid, text, reply_markup=kb):
            delivered = True
    if delivered:
        conn = get_db_connection()
        try:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('tg_last_vocab_review', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (today_iso,),
            )
            conn.commit()
        finally:
            conn.close()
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
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = 'tg_last_weekly_digest'").fetchone()
        if row and str(row["value"] or "").strip() == today_iso:
            return 0
    finally:
        conn.close()

    text = build_weekly_digest()
    delivered = False
    ev_markup = build_habits_checkin_keyboard() if target_key == "tg_last_evening_brief" else None
    for cid in allowed:
        if await send_telegram_message(cid, text, reply_markup=ev_markup):
            delivered = True
    if delivered:
        conn = get_db_connection()
        try:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('tg_last_weekly_digest', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (today_iso,),
            )
            conn.commit()
        finally:
            conn.close()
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

    conn = get_db_connection()
    try:
        c = conn.cursor()
        row = c.execute("SELECT value FROM settings WHERE key = 'tg_notified_gmail'").fetchone()
        try:
            seen = json.loads(row["value"]) if (row and row["value"]) else []
        except Exception:
            seen = []
    finally:
        conn.close()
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
    ev_markup = build_habits_checkin_keyboard() if target_key == "tg_last_evening_brief" else None
    for cid in allowed:
        if await send_telegram_message(cid, text, reply_markup=ev_markup):
            delivered = True
    if delivered:
        for k, _ in new_msgs:
            seen.append(k)
        conn = get_db_connection()
        try:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('tg_notified_gmail', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (json.dumps(seen[-100:]),),
            )
            conn.commit()
        finally:
            conn.close()
    return len(new_msgs) if delivered else 0


async def check_and_send_debt_reminders() -> int:
    token = _get_bot_token()
    allowed = _get_allowed_chat_ids()
    if not token or not allowed:
        return 0
    today_iso = _get_vn_today().isoformat()
    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT id, person, amount, direction, due_date, note FROM debts WHERE status = 'open' AND due_date != '' AND due_date <= ?",
            (today_iso,),
        ).fetchall()
        row = conn.execute("SELECT value FROM settings WHERE key = 'tg_notified_debts'").fetchone()
        try:
            notified = json.loads(row["value"]) if (row and row["value"]) else []
        except Exception:
            notified = []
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
                if await send_telegram_message(cid, msg):
                    ok = True
            if ok:
                notified.append(dkey)
                notified_set.add(dkey)
                sent += 1
        if sent > 0:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('tg_notified_debts', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (json.dumps(notified[-100:]),),
            )
            conn.commit()
        return sent
    finally:
        conn.close()
