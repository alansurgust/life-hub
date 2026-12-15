import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException

from app.database import get_db_connection
from app.models import NoteCreate, NoteUpdate

router = APIRouter()


@router.get("/api/notes")
def get_notes(category: Optional[str] = None, q: Optional[str] = None) -> List[Dict[str, Any]]:
    conn = get_db_connection()
    try:
        c = conn.cursor()
        query = "SELECT * FROM notes WHERE 1=1"
        params: List[Any] = []

        if category and category != "all":
            query += " AND category = ?"
            params.append(category)

        if q:
            query += " AND (title LIKE ? OR content LIKE ?)"
            params.extend([f"%{q}%", f"%{q}%"])

        query += " ORDER BY is_pinned DESC, updated_at DESC"
        c.execute(query, params)
        return [dict(row) for row in c.fetchall()]
    finally:
        conn.close()


@router.post("/api/notes")
def create_note(item: NoteCreate) -> Dict[str, Any]:
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("DELETE FROM deleted_records WHERE table_name = 'notes' AND record_uid = ?", (item.title,))
        c.execute(
            """
            INSERT INTO notes (title, content, category, is_pinned, color, updated_at)
            VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            """,
            (item.title, item.content or "", item.category or "Ý tưởng", item.is_pinned or 0, item.color or "#FFF9F6"),
        )
        new_id = c.lastrowid
        conn.commit()
        c.execute("SELECT * FROM notes WHERE id = ?", (new_id,))
        created = dict(c.fetchone())
    finally:
        conn.close()
    from app.main import sync_manager

    sync_manager.broadcast(
        {
            "event": "data_changed",
            "tab": "notes",
            "action": "create",
            "note_id": new_id,
            "timestamp": datetime.datetime.now().isoformat(),
        }
    )
    return created


@router.put("/api/notes/{note_id}")
def update_note(note_id: int, item: NoteUpdate) -> Dict[str, Any]:
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT title FROM notes WHERE id = ?", (note_id,))
        existing = c.fetchone()
        if existing and item.title and item.title != existing["title"]:
            c.execute("INSERT OR REPLACE INTO deleted_records (table_name, record_uid) VALUES ('notes', ?)", (existing["title"],))
            c.execute("DELETE FROM deleted_records WHERE table_name = 'notes' AND record_uid = ?", (item.title,))
        updates: List[str] = []
        params: List[Any] = []
        for f, v in item.dict(exclude_unset=True).items():
            updates.append(f"{f} = ?")
            params.append(v)

        if updates:
            updates.append("updated_at = CURRENT_TIMESTAMP")
            params.append(note_id)
            c.execute(f"UPDATE notes SET {', '.join(updates)} WHERE id = ?", params)
            conn.commit()

        c.execute("SELECT * FROM notes WHERE id = ?", (note_id,))
        row = c.fetchone()
    finally:
        conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Không tìm thấy ghi chú")
    from app.main import sync_manager

    sync_manager.broadcast(
        {
            "event": "data_changed",
            "tab": "notes",
            "action": "update",
            "note_id": note_id,
            "timestamp": datetime.datetime.now().isoformat(),
        }
    )
    return dict(row)


@router.patch("/api/notes/{note_id}/pin")
def toggle_pin_note(note_id: int) -> Dict[str, Any]:
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT is_pinned FROM notes WHERE id = ?", (note_id,))
        row = c.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Không tìm thấy ghi chú")

        new_pin = 0 if row["is_pinned"] == 1 else 1
        c.execute("UPDATE notes SET is_pinned = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (new_pin, note_id))
        conn.commit()
    finally:
        conn.close()
    from app.main import sync_manager

    sync_manager.broadcast(
        {
            "event": "data_changed",
            "tab": "notes",
            "action": "pin",
            "note_id": note_id,
            "timestamp": datetime.datetime.now().isoformat(),
        }
    )
    return {"success": True, "note_id": note_id, "is_pinned": new_pin}


@router.delete("/api/notes/{note_id}")
def delete_note(note_id: int) -> Dict[str, Any]:
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT title FROM notes WHERE id = ?", (note_id,))
        row = c.fetchone()
        if row:
            c.execute("INSERT OR REPLACE INTO deleted_records (table_name, record_uid) VALUES ('notes', ?)", (row["title"],))
            c.execute("DELETE FROM notes WHERE id = ?", (note_id,))
        conn.commit()
    finally:
        conn.close()
    from app.main import sync_manager

    sync_manager.broadcast(
        {
            "event": "data_changed",
            "tab": "notes",
            "action": "delete",
            "note_id": note_id,
            "timestamp": datetime.datetime.now().isoformat(),
        }
    )
    return {"success": True}
