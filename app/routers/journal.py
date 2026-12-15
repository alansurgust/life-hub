import datetime
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.ai.daily_journal import add_daily_activity_log, synthesize_and_save_daily_journal
from app.database import get_db_connection
from app.models import JournalEntryCreate

router = APIRouter()


@router.get("/api/journal")
def get_journal(date: Optional[str] = None, limit: int = 15):
    conn = get_db_connection()
    try:
        c = conn.cursor()
        if date:
            c.execute("SELECT * FROM journal_entries WHERE date = ?", (date,))
            row = c.fetchone()
            return {"entry": dict(row) if row else None}

        c.execute("SELECT * FROM journal_entries ORDER BY date DESC LIMIT ?", (limit,))
        entries = [dict(row) for row in c.fetchall()]
        return {"entries": entries}
    finally:
        conn.close()


@router.post("/api/journal")
def save_journal(entry: JournalEntryCreate):
    conn = get_db_connection()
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
            (
                entry.date,
                entry.title or "",
                entry.content or "",
                entry.mood or "good",
                entry.gratitude or "",
                entry.improvement or "",
            ),
        )
        try:
            from app.ai.daily_journal import auto_tick_diary_habit
            auto_tick_diary_habit(conn, entry.date)
        except Exception:
            pass
        conn.commit()
        c.execute("SELECT * FROM journal_entries WHERE date = ?", (entry.date,))
        saved = dict(c.fetchone())
    finally:
        conn.close()

    from app.main import sync_manager
    sync_manager.broadcast({
        "event": "data_changed",
        "tab": "journal",
        "action": "save",
        "date": entry.date,
        "timestamp": datetime.datetime.now().isoformat(),
    })
    return saved


@router.delete("/api/journal/{entry_id}")
def delete_journal(entry_id: int):
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT date FROM journal_entries WHERE id = ?", (entry_id,)).fetchone()
        conn.execute("DELETE FROM journal_entries WHERE id = ?", (entry_id,))
        if row and row["date"]:
            conn.execute(
                "INSERT OR REPLACE INTO deleted_records (table_name, record_uid, deleted_at) VALUES ('journal_entries', ?, CURRENT_TIMESTAMP)",
                (str(row["date"]),),
            )
        conn.commit()
    finally:
        conn.close()

    from app.main import sync_manager
    sync_manager.broadcast({
        "event": "data_changed",
        "tab": "journal",
        "action": "delete",
        "entry_id": entry_id,
        "timestamp": datetime.datetime.now().isoformat(),
    })
    return {"success": True}


class ActivityLogCreate(BaseModel):
    content: str
    date: Optional[str] = None
    time: Optional[str] = None


@router.get("/api/journal/activity-logs")
def get_journal_activity_logs(date: Optional[str] = Query(None)):
    d_str = (date or "").strip()[:10] or datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).date().isoformat()
    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT id, date, time, content, source FROM daily_activity_logs WHERE date = ? ORDER BY time ASC, id ASC",
            (d_str,),
        ).fetchall()
        return {"date": d_str, "logs": [dict(r) for r in rows]}
    finally:
        conn.close()


@router.post("/api/journal/activity-logs")
def create_journal_activity_log(payload: ActivityLogCreate):
    try:
        log_item = add_daily_activity_log(
            content=payload.content,
            date_iso=payload.date,
            time_hhmm=payload.time,
            source="web",
        )
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    return {"status": "success", "log": log_item}


@router.post("/api/journal/synthesize")
async def synthesize_journal_endpoint(date: Optional[str] = Query(None)):
    tg_msg, saved = await synthesize_and_save_daily_journal(date)
    return {"status": "success", "entry": saved, "message": tg_msg}
