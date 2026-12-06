import calendar
import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.database import get_db_connection

router = APIRouter()
VN_TZ = datetime.timezone(datetime.timedelta(hours=7))


def _get_vn_today() -> datetime.date:
    return datetime.datetime.now(VN_TZ).date()


class CalendarEventCreate(BaseModel):
    title: str
    date: str
    start_time: str = "09:00"
    end_time: str = "10:00"
    location: str = ""
    description: str = ""


@router.get("/api/calendar/month")
async def get_calendar_month(month: Optional[str] = Query(None)):
    today_vn = _get_vn_today()
    month_iso = (month or "").strip() or today_vn.strftime("%Y-%m")
    try:
        year_str, mon_str = month_iso.split("-")
        year = int(year_str)
        month_num = int(mon_str)
        last_day = calendar.monthrange(year, month_num)[1]
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid month format. Expected YYYY-MM.")

    events: List[Dict[str, Any]] = []
    google_connected = False
    google_error = ""

    # 1. Google Calendar via Apps Script bridge
    try:
        from app.ai.telegram_bot import _call_gworkspace, _get_gworkspace_config

        gw_url, _ = _get_gworkspace_config()
        if gw_url:
            start_iso = f"{month_iso}-01T00:00:00+07:00"
            end_iso = f"{month_iso}-{last_day:02d}T23:59:59+07:00"
            res = await _call_gworkspace({"action": "calendar_list", "start": start_iso, "end": end_iso})
            if res.get("ok"):
                google_connected = True
                for ev in res.get("events") or []:
                    st = str(ev.get("start") or "")
                    en = str(ev.get("end") or "")
                    date_part = st[:10]
                    if not date_part:
                        continue
                    time_txt = "All day" if ev.get("all_day") else (
                        f"{st[11:16]} - {en[11:16]}" if len(st) >= 16 and len(en) >= 16 else st[11:16]
                    )
                    events.append({
                        "id": f"gcal-{ev.get('id') or len(events)}",
                        "date": date_part,
                        "time": time_txt or "All day",
                        "title": str(ev.get("title") or "Event"),
                        "source": "gcal",
                        "subtitle": str(ev.get("description") or "").strip(),
                        "location": str(ev.get("location") or "").strip(),
                        "status": "scheduled",
                    })
            else:
                google_error = str(res.get("error") or "Google Calendar error")
    except Exception as e:
        google_error = str(e)

    # 2. Tasks & Subscriptions from Turso
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute(
            "SELECT id, title, due_date, priority, status, category FROM todos WHERE due_date LIKE ? ORDER BY due_date ASC",
            (f"{month_iso}-%",),
        )
        for r in c.fetchall():
            events.append({
                "id": f"task-{r['id']}",
                "raw_id": r["id"],
                "date": str(r["due_date"] or "")[:10],
                "time": str(r["priority"] or "normal").upper(),
                "title": r["title"],
                "source": "task",
                "subtitle": r["category"] or "Task",
                "location": "",
                "status": r["status"] or "pending",
            })

        c.execute(
            "SELECT id, name, amount, billing_cycle, end_date, notes FROM subscriptions WHERE status = 'active' AND end_date LIKE ? ORDER BY end_date ASC",
            (f"{month_iso}-%",),
        )
        for r in c.fetchall():
            amt = int(float(r["amount"] or 0))
            events.append({
                "id": f"sub-{r['id']}",
                "raw_id": r["id"],
                "date": str(r["end_date"] or "")[:10],
                "time": str(r["billing_cycle"] or "monthly"),
                "title": f"Renew: {r['name']}",
                "source": "subscription",
                "subtitle": f"{amt:,} VND",
                "location": "",
                "status": "active",
            })
    finally:
        conn.close()

    # 3. Family Birthdays from Notes/Memory
    try:
        from app.ai.telegram_bot import _extract_birthdays_from_notes

        for idx, it in enumerate(_extract_birthdays_from_notes()):
            if int(it.get("month") or 0) != month_num:
                continue
            day = min(int(it.get("day") or 1), last_day)
            yr = it.get("year")
            sub_txt = f"Turns {year - yr}" if yr else "Birthday"
            events.append({
                "id": f"bday-{idx}",
                "date": f"{year:04d}-{month_num:02d}-{day:02d}",
                "time": "All day",
                "title": f"🎂 {it['name']}",
                "source": "birthday",
                "subtitle": sub_txt,
                "location": "",
                "status": "birthday",
            })
    except Exception:
        pass

    source_order = {"birthday": 0, "gcal": 1, "subscription": 2, "task": 3}
    events.sort(key=lambda e: (e.get("date") or "", source_order.get(e.get("source") or "task", 9), e.get("time") or ""))

    counts = {
        "total": len(events),
        "gcal": sum(1 for e in events if e["source"] == "gcal"),
        "task": sum(1 for e in events if e["source"] == "task"),
        "subscription": sum(1 for e in events if e["source"] == "subscription"),
        "birthday": sum(1 for e in events if e["source"] == "birthday"),
    }

    return {
        "month": month_iso,
        "today": today_vn.isoformat(),
        "google_connected": google_connected,
        "google_error": google_error,
        "events": events,
        "counts": counts,
    }


@router.post("/api/calendar/events")
async def create_calendar_event(payload: CalendarEventCreate):
    title = (payload.title or "").strip()
    date_str = (payload.date or "").strip()[:10]
    if not title or len(date_str) != 10:
        raise HTTPException(status_code=400, detail="Title and valid date (YYYY-MM-DD) are required")

    from app.ai.telegram_bot import _call_gworkspace, _get_gworkspace_config

    gw_url, _ = _get_gworkspace_config()
    if not gw_url:
        raise HTTPException(status_code=400, detail="Google Calendar bridge (GWORKSPACE_WEBHOOK_URL) is not configured")

    st = (payload.start_time or "09:00").strip()[:5]
    en = (payload.end_time or "10:00").strip()[:5]
    res = await _call_gworkspace({
        "action": "calendar_create",
        "title": title,
        "start": f"{date_str}T{st}:00+07:00",
        "end": f"{date_str}T{en}:00+07:00",
        "location": (payload.location or "").strip(),
        "description": (payload.description or "").strip(),
    })
    if not res.get("ok"):
        raise HTTPException(status_code=502, detail=res.get("error") or "Failed to create Google Calendar event")

    return {"status": "success", "event": res.get("event")}
