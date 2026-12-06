import asyncio
import datetime
import logging
import os
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.database import DEFAULT_CATEGORIES, get_db_connection
from app.parsers.normalizer import parse_vietnamese_date

logger = logging.getLogger("life_hub.telegram_bot")

VN_TZ = datetime.timezone(datetime.timedelta(hours=7))
VALID_FINANCE_CATEGORIES = {c["name"]: c["type"] for c in DEFAULT_CATEGORIES}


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


async def send_telegram_message(chat_id: int | str, text: str) -> bool:
    """Send a plain text message to a Telegram chat."""
    token = _get_bot_token()
    if not token:
        logger.warning("[Telegram] TELEGRAM_BOT_TOKEN not configured.")
        return False
    msg = (text or "").strip() or "Done."
    if len(msg) > 4000:
        msg = msg[:3997] + "..."
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            res = await client.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json={"chat_id": chat_id, "text": msg},
            )
            if res.status_code != 200:
                logger.warning(f"[Telegram] sendMessage HTTP {res.status_code}: {res.text[:200]}")
                return False
            return True
    except Exception as e:
        logger.warning(f"[Telegram] sendMessage error: {e}")
        return False


async def register_telegram_webhook() -> Dict[str, Any]:
    """Register /api/webhook/telegram with Telegram Bot API."""
    token = _get_bot_token()
    if not token:
        return {"ok": False, "error": "TELEGRAM_BOT_TOKEN not configured"}
    webhook_url = f"{_get_public_base_url()}/api/webhook/telegram"
    payload: Dict[str, Any] = {"url": webhook_url, "drop_pending_updates": False}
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
    if top_cats:
        lines.append("\nTop Expenses:")
        for r in top_cats:
            lines.append(f"- {r['category']}: {int(r['total']):,} VND")
    return "\n".join(lines)


def _load_ai_context() -> Dict[str, Any]:
    today = _get_vn_today()
    today_str = today.isoformat()
    month_str = today.strftime("%Y-%m")
    conn = get_db_connection()
    c = conn.cursor()

    c.execute(
        "SELECT id, title, due_date, priority, category FROM todos WHERE status != 'completed' ORDER BY due_date ASC, id ASC LIMIT 15"
    )
    todos = [dict(r) for r in c.fetchall()]

    c.execute(
        """
        SELECT h.id, h.name,
               (SELECT COUNT(*) FROM habit_logs hl WHERE hl.habit_id = h.id AND hl.date = ? AND hl.status = 1) AS done_today
        FROM habits h ORDER BY h.id ASC LIMIT 15
        """,
        (today_str,),
    )
    habits = [dict(r) for r in c.fetchall()]

    c.execute("SELECT title, content, category FROM notes ORDER BY is_pinned DESC, updated_at DESC LIMIT 15")
    notes = [dict(r) for r in c.fetchall()]
    conn.close()

    return {
        "today": today_str,
        "month": month_str,
        "todos": todos,
        "habits": habits,
        "notes": notes,
        "finance_summary": _build_finance_summary(),
    }


def _execute_bot_actions(actions: List[Dict[str, Any]]) -> Tuple[bool, List[str]]:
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
                category = str(act.get("category") or "Personal").strip() or "Personal"
                c.execute(
                    """
                    INSERT INTO todos (title, description, due_date, priority, status, category, pomodoro_est, updated_at)
                    VALUES (?, ?, ?, ?, 'pending', ?, 1, CURRENT_TIMESTAMP)
                    """,
                    (title, str(act.get("description") or "").strip(), due_date, priority, category),
                )
                mutated = True
                notes_out.append(f"+ Task: {title} ({due_date})")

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
                c.execute(
                    """
                    INSERT INTO transactions (
                        date, month, week, type, amount, category, description, raw_description,
                        ai_confidence, is_manual_category, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1.0, 1, CURRENT_TIMESTAMP)
                    """,
                    (date_iso, month_iso, week_iso, tx_type, amt, cat, desc, desc),
                )
                mutated = True
                notes_out.append(f"+ {tx_type}: {int(amt):,} VND ({cat})")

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

        if mutated:
            conn.commit()
    finally:
        conn.close()

    return mutated, notes_out


async def _handle_ai_message(text: str) -> Tuple[str, bool]:
    openrouter_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not openrouter_key:
        return (
            "OPENROUTER_API_KEY is not configured on the server yet.\n"
            "You can still use /today, /tasks, /habits, /finance right now!",
            False,
        )

    ctx = _load_ai_context()
    from app.ai.speaking_assessor import _call_openrouter_json

    valid_cats = ", ".join(VALID_FINANCE_CATEGORIES.keys())
    sys_prompt = (
        "You are the user's private Life Hub OS personal assistant on Telegram. "
        "Respond concisely and warmly in the same language the user uses (usually Vietnamese). "
        "You have access to the user's tasks, habits, finance summary, and personal/health/family memory notes.\n"
        f"Today is {ctx['today']} (UTC+7).\n"
        f"Valid Finance categories ONLY: {valid_cats}.\n"
        "Return ONLY valid JSON: {\"reply\": \"...\", \"actions\": [...]}.\n"
        "Supported action objects:\n"
        "- {\"type\": \"add_todo\", \"title\": \"...\", \"due_date\": \"YYYY-MM-DD\", \"priority\": \"normal|high|urgent|low\", \"category\": \"Work|Study|Health|Personal|Finance\"}\n"
        "- {\"type\": \"complete_todo\", \"todo_id\": 123}\n"
        "- {\"type\": \"checkin_habit\", \"habit_id\": 5}\n"
        "- {\"type\": \"add_transaction\", \"tx_type\": \"expense|income\", \"amount\": 45000, \"category\": \"Beverage\", \"description\": \"...\", \"date\": \"YYYY-MM-DD\"}\n"
        "- {\"type\": \"save_memory\", \"title\": \"Short Title\", \"content\": \"Fact to remember about health/family/personal\", \"category\": \"Health|Family|Personal\"}\n"
        "Use actions ONLY when the user asks to add/schedule/complete/log/remember something. Otherwise return actions: []."
    )
    user_prompt = (
        f"Context:\n"
        f"- Pending Todos: {ctx['todos']}\n"
        f"- Habits today: {ctx['habits']}\n"
        f"- Personal/Health/Family Notes: {ctx['notes']}\n"
        f"- {ctx['finance_summary']}\n\n"
        f"User message: {text}"
    )

    try:
        res = await asyncio.to_thread(_call_openrouter_json, sys_prompt, user_prompt, openrouter_key)
        reply = str(res.get("reply") or "Done!").strip()
        actions = res.get("actions") or []
        mutated, action_notes = _execute_bot_actions(actions)
        if action_notes:
            reply = f"{reply}\n\n" + "\n".join(action_notes)
        return reply, mutated
    except Exception as e:
        logger.warning(f"[Telegram AI] Error: {e}")
        return "Xin lỗi, trợ lý AI đang bận. Bạn có thể thử lại hoặc dùng /today, /tasks, /habits, /finance.", False


async def handle_telegram_update(update: Dict[str, Any]) -> bool:
    """Process an incoming Telegram webhook update. Returns True if DB data mutated."""
    msg = update.get("message") or update.get("edited_message")
    if not isinstance(msg, dict):
        return False

    chat = msg.get("chat") or {}
    chat_id = chat.get("id")
    text = str(msg.get("text") or "").strip()
    if chat_id is None or not text:
        return False

    allowed = _get_allowed_chat_ids()
    if allowed and str(chat_id) not in allowed:
        logger.warning(f"[Telegram] Rejected unauthorized chat_id={chat_id}")
        await send_telegram_message(chat_id, f"Unauthorized chat_id: {chat_id}")
        return False

    cmd = text.split()[0].lower()
    if cmd in ("/start", "/help"):
        help_text = (
            f"Life Hub OS Assistant Ready!\n"
            f"Your chat_id: {chat_id}\n\n"
            f"Commands:\n"
            f"/today - Daily summary (Finance, Tasks, Habits, Speaking)\n"
            f"/tasks - Pending tasks\n"
            f"/habits - Today's habits\n"
            f"/finance - Month income, expense & top spending\n\n"
            f"Or just chat naturally in Vietnamese/English:\n"
            f"- \"Nhắc tôi mai đi khám răng lúc 9h\"\n"
            f"- \"Ghi chi 45k uống Highlands\"\n"
            f"- \"Ghi nhớ nhóm máu của tôi là O, bố mẹ ở Hà Nội\""
        )
        await send_telegram_message(chat_id, help_text)
        return False

    if cmd in ("/today", "/summary"):
        await send_telegram_message(chat_id, _build_today_summary())
        return False
    if cmd == "/tasks":
        await send_telegram_message(chat_id, _build_tasks_list())
        return False
    if cmd == "/habits":
        await send_telegram_message(chat_id, _build_habits_list())
        return False
    if cmd == "/finance":
        await send_telegram_message(chat_id, _build_finance_summary())
        return False

    reply, mutated = await _handle_ai_message(text)
    await send_telegram_message(chat_id, reply)
    return mutated
