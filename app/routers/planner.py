import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query

from app.database import get_db_connection
from app.models import NoteCreate, NoteUpdate

router = APIRouter()
VN_TZ = datetime.timezone(datetime.timedelta(hours=7))
_ALLOWED_NOTE_FIELDS = {"title", "content", "category", "is_pinned", "color"}


def _escape_like(q: str) -> str:
    return q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@router.get("/api/notes")
def get_notes(
    category: Optional[str] = None,
    q: Optional[str] = None,
    limit: int = Query(200, ge=1, le=500),
) -> List[Dict[str, Any]]:
    conn = get_db_connection()
    try:
        c = conn.cursor()
        query = "SELECT * FROM notes WHERE 1=1"
        params: List[Any] = []

        if category and category != "all":
            query += " AND category = ?"
            params.append(category)

        if q:
            escaped = _escape_like(q)
            query += " AND (title LIKE ? ESCAPE '\\' OR content LIKE ? ESCAPE '\\')"
            params.extend([f"%{escaped}%", f"%{escaped}%"])

        query += " ORDER BY is_pinned DESC, updated_at DESC LIMIT ?"
        params.append(limit)
        c.execute(query, params)
        return [dict(row) for row in c.fetchall()]
    finally:
        conn.close()


def _note_tombstone_uid(note_id: int, title: str) -> str:
    return f"id:{int(note_id)}||{(title or '').strip()}"


@router.post("/api/notes")
def create_note(item: NoteCreate) -> Dict[str, Any]:
    title = (item.title or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="Tiêu đề ghi chú không được để trống")
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute(
            """
            INSERT INTO notes (title, content, category, is_pinned, color, updated_at)
            VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            """,
            (title, item.content or "", item.category or "Ý tưởng", item.is_pinned or 0, item.color or "#FFFDF9"),
        )
        new_id = c.lastrowid
        c.execute(
            "DELETE FROM deleted_records WHERE table_name = 'notes' AND record_uid IN (?, ?)",
            (_note_tombstone_uid(new_id, title), title),
        )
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
            "timestamp": datetime.datetime.now(VN_TZ).isoformat(),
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
        if not existing:
            raise HTTPException(status_code=404, detail="Không tìm thấy ghi chú")

        raw_updates = item.model_dump(exclude_unset=True) if hasattr(item, "model_dump") else item.dict(exclude_unset=True)
        if "title" in raw_updates:
            clean_title = (raw_updates["title"] or "").strip()
            if not clean_title:
                raise HTTPException(status_code=400, detail="Tiêu đề ghi chú không được để trống")
            raw_updates["title"] = clean_title
            if clean_title != existing["title"]:
                c.execute(
                    "INSERT OR REPLACE INTO deleted_records (table_name, record_uid) VALUES ('notes', ?)",
                    (_note_tombstone_uid(note_id, existing["title"]),),
                )
                c.execute(
                    "DELETE FROM deleted_records WHERE table_name = 'notes' AND record_uid IN (?, ?)",
                    (_note_tombstone_uid(note_id, clean_title), clean_title),
                )

        updates: List[str] = []
        params: List[Any] = []
        for f, v in raw_updates.items():
            if f not in _ALLOWED_NOTE_FIELDS:
                continue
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
    from app.main import sync_manager

    sync_manager.broadcast(
        {
            "event": "data_changed",
            "tab": "notes",
            "action": "update",
            "note_id": note_id,
            "timestamp": datetime.datetime.now(VN_TZ).isoformat(),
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
            "timestamp": datetime.datetime.now(VN_TZ).isoformat(),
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
        if not row:
            raise HTTPException(status_code=404, detail="Không tìm thấy ghi chú")
        c.execute(
            "INSERT OR REPLACE INTO deleted_records (table_name, record_uid) VALUES ('notes', ?)",
            (_note_tombstone_uid(note_id, row["title"]),),
        )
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
            "timestamp": datetime.datetime.now(VN_TZ).isoformat(),
        }
    )
    return {"success": True}
