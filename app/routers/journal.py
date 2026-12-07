import datetime
from typing import Optional

from fastapi import APIRouter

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
        conn.execute("DELETE FROM journal_entries WHERE id = ?", (entry_id,))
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
