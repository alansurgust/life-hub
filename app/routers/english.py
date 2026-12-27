from __future__ import annotations

import asyncio
import inspect
import datetime
from typing import Any, Dict, List

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.database import get_db_connection

router = APIRouter()
VN_TZ = datetime.timezone(datetime.timedelta(hours=7))


class RoleplayTurnPayload(BaseModel):
    message: str = ""
    scenario: str = "daily"
    reset: bool = False


class VocabReviewPayload(BaseModel):
    quality: int = Field(..., ge=0, le=5)


def _compute_sm2(quality: int, reps: int, interval: int, ease: float) -> tuple[int, int, float]:
    """Standard SM-2 spaced repetition interval update."""
    q = max(0, min(5, int(quality)))
    ef = float(ease or 2.5)
    if q < 3:
        new_reps = 0
        new_interval = 1
    else:
        if reps <= 0:
            new_interval = 1
        elif reps == 1:
            new_interval = 6
        else:
            new_interval = max(1, int(round(interval * ef)))
        new_reps = reps + 1
    new_ef = ef + (0.1 - (5 - q) * (0.08 + (5 - q) * 0.02))
    new_ef = round(max(1.3, new_ef), 2)
    return new_reps, new_interval, new_ef


def _vocab_table_columns(conn: Any) -> set[str]:
    try:
        rows = conn.execute("PRAGMA table_info(english_vocab)").fetchall()
        return {str(r[1]) for r in rows}
    except Exception:
        return set()


@router.get("/api/english/vocab/due")
def get_due_vocab(limit: int = Query(20, ge=1, le=100)) -> Dict[str, Any]:
    today_iso = datetime.datetime.now(VN_TZ).date().isoformat()
    conn = get_db_connection()
    try:
        cols = _vocab_table_columns(conn)
        has_sm2 = {"sm2_interval", "sm2_ease", "sm2_reps", "sm2_next_review"}.issubset(cols)
        has_legacy_review = {"next_review_date", "review_interval"}.issubset(cols)

        sm2_next_expr = "NULLIF(sm2_next_review, '')" if has_sm2 else "NULL"
        legacy_next_expr = "NULLIF(next_review_date, '')" if has_legacy_review else "NULL"
        due_expr = f"COALESCE({sm2_next_expr}, {legacy_next_expr}, '')"
        interval_parts = []
        if has_sm2:
            interval_parts.append("sm2_interval")
        if has_legacy_review:
            interval_parts.append("review_interval")
        interval_parts.append("1")
        interval_expr = f"COALESCE({', '.join(interval_parts)})"

        status_col = "COALESCE(status, 'new')" if "status" in cols else "'new'"
        select_fields = [
            "COALESCE(id, CAST(rowid AS TEXT)) AS id",
            "word",
            "phonetic" if "phonetic" in cols else "'' AS phonetic",
            "meaning" if "meaning" in cols else "'' AS meaning",
            "example" if "example" in cols else "'' AS example",
            f"{status_col} AS status",
            f"{interval_expr} AS sm2_interval",
            "COALESCE(sm2_ease, 2.5) AS sm2_ease" if has_sm2 else "2.5 AS sm2_ease",
            "COALESCE(sm2_reps, 0) AS sm2_reps" if has_sm2 else "0 AS sm2_reps",
            f"{due_expr} AS due_date",
        ]
        if has_legacy_review:
            select_fields.extend(["next_review_date", "review_interval"])

        total_due_row = conn.execute(
            f"""
            SELECT COUNT(*) FROM english_vocab
            WHERE {status_col} != 'mastered'
              AND ({due_expr} = '' OR substr({due_expr}, 1, 10) <= ?)
            """,
            (today_iso,),
        ).fetchone()
        total_due = int(total_due_row[0] or 0) if total_due_row else 0

        rows = conn.execute(
            f"""
            SELECT {', '.join(select_fields)}
            FROM english_vocab
            WHERE {status_col} != 'mastered'
              AND ({due_expr} = '' OR substr({due_expr}, 1, 10) <= ?)
            ORDER BY CASE WHEN {due_expr} = '' THEN 0 ELSE 1 END,
                     due_date ASC, rowid ASC
            LIMIT ?
            """,
            (today_iso, limit),
        ).fetchall()

        items: List[Dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["sm2_interval"] = int(d.get("sm2_interval") or 1)
            d["sm2_ease"] = float(d.get("sm2_ease") or 2.5)
            d["sm2_reps"] = int(d.get("sm2_reps") or 0)
            d["due_date"] = str(d.get("due_date") or "")
            d["mastered"] = str(d.get("status") or "") == "mastered"
            items.append(d)
        return {"today": today_iso, "due_count": total_due, "items": items}
    finally:
        conn.close()


@router.post("/api/english/vocab/{vocab_id}/review")
def post_review_vocab(vocab_id: str, payload: VocabReviewPayload) -> Dict[str, Any]:
    today = datetime.datetime.now(VN_TZ).date()
    vid_str = str(vocab_id).strip()
    is_numeric = vid_str.isdigit()
    where_clause = "id = ? OR rowid = ?" if is_numeric else "id = ?"
    where_params: tuple[Any, ...] = (vid_str, int(vid_str)) if is_numeric else (vid_str,)

    conn = get_db_connection()
    try:
        cols = _vocab_table_columns(conn)
        has_sm2 = {"sm2_interval", "sm2_ease", "sm2_reps", "sm2_next_review"}.issubset(cols)
        has_legacy_review = {"next_review_date", "review_interval"}.issubset(cols)

        interval_parts = []
        if has_sm2:
            interval_parts.append("sm2_interval")
        if has_legacy_review:
            interval_parts.append("review_interval")
        interval_parts.append("1")

        row = conn.execute(
            f"""
            SELECT rowid AS _rowid,
                   COALESCE(id, CAST(rowid AS TEXT)) AS id,
                   word,
                   {"COALESCE(status, 'new') AS status" if "status" in cols else "'new' AS status"},
                   {"COALESCE(sm2_reps, 0) AS sm2_reps" if has_sm2 else "0 AS sm2_reps"},
                   COALESCE({', '.join(interval_parts)}) AS sm2_interval,
                   {"COALESCE(sm2_ease, 2.5) AS sm2_ease" if has_sm2 else "2.5 AS sm2_ease"}
            FROM english_vocab
            WHERE {where_clause}
            LIMIT 1
            """,
            where_params,
        ).fetchone()

        if not row:
            raise HTTPException(status_code=404, detail="Vocabulary item not found")

        rd = dict(row)
        cur_reps = int(rd.get("sm2_reps") or 0)
        cur_interval = int(rd.get("sm2_interval") or 1)
        cur_ease = float(rd.get("sm2_ease") or 2.5)
        cur_status = str(rd.get("status") or "new")
        new_reps, new_interval, new_ease = _compute_sm2(payload.quality, cur_reps, cur_interval, cur_ease)
        next_due = (today + datetime.timedelta(days=new_interval)).isoformat()

        if payload.quality >= 4 and new_reps >= 3:
            new_status = "mastered"
        elif cur_status == "mastered" and payload.quality < 3:
            new_status = "practicing"
        elif cur_status == "new":
            new_status = "practicing"
        else:
            new_status = cur_status if cur_status in ("new", "practicing", "mastered") else "practicing"

        set_clauses: List[str] = []
        set_params: List[Any] = []
        if has_sm2:
            set_clauses.extend(["sm2_reps = ?", "sm2_interval = ?", "sm2_ease = ?", "sm2_next_review = ?"])
            set_params.extend([new_reps, new_interval, new_ease, next_due])
        if has_legacy_review:
            set_clauses.extend(["review_interval = ?", "next_review_date = ?"])
            set_params.extend([new_interval, next_due])
        if "status" in cols:
            set_clauses.append("status = ?")
            set_params.append(new_status)
        if "updated_at" in cols:
            set_clauses.append("updated_at = CURRENT_TIMESTAMP")

        if set_clauses:
            conn.execute(
                f"UPDATE english_vocab SET {', '.join(set_clauses)} WHERE rowid = ?",
                tuple(set_params) + (int(rd["_rowid"]),),
            )
            conn.commit()

        return {
            "status": "ok",
            "id": rd.get("id") or vid_str,
            "word": rd.get("word") or "",
            "vocab_status": new_status,
            "quality": payload.quality,
            "sm2_reps": new_reps,
            "sm2_interval": new_interval,
            "sm2_ease": new_ease,
            "next_review_date": next_due,
        }
    finally:
        conn.close()


@router.post("/api/ai/speaking/roleplay")
async def post_speaking_roleplay_turn(payload: RoleplayTurnPayload) -> Dict[str, Any]:
    msg = (payload.message or "").strip()
    scenario = (payload.scenario or "daily").strip() or "daily"
    if not msg and not payload.reset:
        raise HTTPException(status_code=400, detail="message is required unless reset=true")

    try:
        from app.ai import speaking_assessor
        fn = getattr(speaking_assessor, "handle_roleplay_turn", None)
    except Exception:
        fn = None

    if fn is None:
        return {
            "reply": "Roleplay mode is initializing. Please try again in a moment.",
            "corrections": [],
            "new_vocab_saved": [],
            "active": False,
        }

    try:
        if inspect.iscoroutinefunction(fn):
            res = await fn("web_ui", msg, scenario=scenario, reset=bool(payload.reset))
        else:
            res = await asyncio.to_thread(fn, "web_ui", msg, scenario=scenario, reset=bool(payload.reset))
    except TypeError:
        # Fallback if handle_roleplay_turn only accepts (chat_id, user_text, scenario=...)
        if payload.reset and not msg:
            return {
                "reply": f"Started new '{scenario}' roleplay session. Say hello whenever you're ready!",
                "corrections": [],
                "new_vocab_saved": [],
                "active": True,
            }
        if inspect.iscoroutinefunction(fn):
            res = await fn("web_ui", msg, scenario=scenario)
        else:
            res = await asyncio.to_thread(fn, "web_ui", msg, scenario=scenario)

    if not isinstance(res, dict):
        return {
            "reply": str(res or ""),
            "corrections": [],
            "new_vocab_saved": [],
            "active": not bool(payload.reset),
        }

    return {
        "reply": str(res.get("reply") or ""),
        "corrections": list(res.get("corrections") or []),
        "new_vocab_saved": list(res.get("new_vocab_saved") or []),
        "active": bool(res.get("active", not bool(payload.reset))),
        "scenario": str(res.get("scenario") or scenario),
    }
