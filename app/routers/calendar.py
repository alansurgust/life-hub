import asyncio
import calendar
from collections import OrderedDict
import datetime
import logging
import re
import time
import uuid
import weakref
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Body, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from app.database import get_db_connection

logger = logging.getLogger("life_hub.calendar")
router = APIRouter()
VN_TZ = datetime.timezone(datetime.timedelta(hours=7))
_SYNCED_MONTHS_CACHE: OrderedDict = OrderedDict()
_MONTH_SYNC_TTL_SEC = 900.0
_MAX_SYNCED_MONTHS_CACHE = 128
_GCAL_SYNC_LOCKS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = weakref.WeakKeyDictionary()
_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def _get_gcal_sync_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _GCAL_SYNC_LOCKS.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _GCAL_SYNC_LOCKS[loop] = lock
    return lock


def _validate_date_and_times(date_raw: str, start_raw: str, end_raw: str, all_day: bool = False) -> tuple[str, str, str]:
    date_str = (date_raw or "").strip()[:10]
    try:
        datetime.date.fromisoformat(date_str)
    except Exception:
        raise HTTPException(status_code=400, detail="Title and valid date (YYYY-MM-DD) are required")
    st = (start_raw or "09:00").strip()[:5]
    en = (end_raw or "10:00").strip()[:5]
    if not _HHMM_RE.match(st) or not _HHMM_RE.match(en):
        raise HTTPException(status_code=400, detail="Invalid time format; expected HH:MM")
    if not all_day and en <= st:
        raise HTTPException(status_code=400, detail="end_time must be after start_time")
    return date_str, st, en


def _is_month_recently_synced(month_iso: str) -> bool:
    ts = _SYNCED_MONTHS_CACHE.get(month_iso)
    if ts is None:
        return False
    if (time.monotonic() - ts) < _MONTH_SYNC_TTL_SEC:
        _SYNCED_MONTHS_CACHE.move_to_end(month_iso)
        return True
    _SYNCED_MONTHS_CACHE.pop(month_iso, None)
    return False


def _mark_month_synced(month_iso: str) -> None:
    _SYNCED_MONTHS_CACHE[month_iso] = time.monotonic()
    _SYNCED_MONTHS_CACHE.move_to_end(month_iso)
    while len(_SYNCED_MONTHS_CACHE) > _MAX_SYNCED_MONTHS_CACHE:
        _SYNCED_MONTHS_CACHE.popitem(last=False)


def _get_vn_now() -> datetime.datetime:
    return datetime.datetime.now(VN_TZ)


def _get_vn_today() -> datetime.date:
    return _get_vn_now().date()


def _shift_month(year: int, month: int, delta: int) -> str:
    total = year * 12 + (month - 1) + delta
    ny, nm = divmod(total, 12)
    return f"{ny:04d}-{nm + 1:02d}"


class CalendarEventCreate(BaseModel):
    title: str
    date: str
    end_date: Optional[str] = None
    start_time: str = "09:00"
    end_time: str = "10:00"
    all_day: Optional[bool] = None
    location: str = ""
    description: str = ""
    rrule: str = ""
    recurrence_until: str = ""
    exdates: str = ""
    color: str = ""
    reminders_json: str = ""
    attendees_json: str = ""
    meeting_url: str = ""
    timezone: str = "Asia/Ho_Chi_Minh"
    series_id: str = ""


class CalendarEventMove(BaseModel):
    date: str
    end_date: Optional[str] = None
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    all_day: Optional[bool] = None


class CalendarBatchMove(BaseModel):
    event_ids: List[str]
    delta_days: int = 0
    delta_minutes: int = 0


class CalendarQuickAdd(BaseModel):
    text: str
    confirm: bool = True


class CalendarReflectPayload(BaseModel):
    note: str
    create_todo_title: str = ""


_EXTENDED_CAL_COLS = (
    "end_date",
    "rrule",
    "recurrence_until",
    "exdates",
    "color",
    "reminders_json",
    "attendees_json",
    "meeting_url",
    "timezone",
    "deleted_at",
    "series_id",
)
_RRULE_BYDAY_MAP = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}
_MAX_ICS_BYTES = 2 * 1024 * 1024
_MAX_SCHED_BYTES = 5 * 1024 * 1024


def _get_calendar_event_cols(conn) -> set[str]:
    try:
        rows = conn.execute("PRAGMA table_info(calendar_events)").fetchall()
        return {str(r[1]) for r in rows}
    except Exception:
        return set()


def _escape_like_cal(q: str) -> str:
    return (q or "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _parse_hhmm_to_min(hhmm: str) -> Optional[int]:
    s = (hhmm or "").strip()[:5]
    if not _HHMM_RE.match(s):
        return None
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def _min_to_hhmm(total_min: int) -> str:
    clamped = max(0, min(23 * 60 + 59, int(total_min)))
    return f"{clamped // 60:02d}:{clamped % 60:02d}"


def _parse_rrule(rrule_str: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    raw = (rrule_str or "").strip().upper()
    if raw.startswith("RRULE:"):
        raw = raw[6:]
    for part in raw.split(";"):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def _expand_rrule_dates(
    base_date: datetime.date,
    rrule_str: str,
    recurrence_until: str,
    exdates_str: str,
    win_start: datetime.date,
    win_end: datetime.date,
) -> List[datetime.date]:
    rule = _parse_rrule(rrule_str)
    freq = rule.get("FREQ", "")
    if freq not in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY"):
        return [base_date] if (win_start <= base_date <= win_end) else []

    try:
        interval = max(1, min(365, int(rule.get("INTERVAL", "1"))))
    except Exception:
        interval = 1

    until_d = win_end
    raw_until = (recurrence_until or rule.get("UNTIL") or "").strip()
    if raw_until:
        clean_u = raw_until[:10]
        if len(clean_u) == 8 and clean_u.isdigit():
            clean_u = f"{clean_u[:4]}-{clean_u[4:6]}-{clean_u[6:8]}"
        try:
            u_parsed = datetime.date.fromisoformat(clean_u)
            if u_parsed < until_d:
                until_d = u_parsed
        except Exception:
            pass

    max_count: Optional[int] = None
    if rule.get("COUNT"):
        try:
            max_count = max(1, min(500, int(rule["COUNT"])))
        except Exception:
            max_count = None

    exdates: set[str] = {
        x.strip()[:10] for x in re.split(r"[,;\s]+", exdates_str or "") if len(x.strip()) >= 10
    }

    byday_raw = [x.strip() for x in (rule.get("BYDAY") or "").split(",") if x.strip() in _RRULE_BYDAY_MAP]
    byday_set = {_RRULE_BYDAY_MAP[x] for x in byday_raw}

    results: List[datetime.date] = []
    emitted = 0
    if freq == "DAILY":
        cur = base_date
        if cur < win_start and max_count is None:
            skip = ((win_start - cur).days // interval) * interval
            cur += datetime.timedelta(days=skip)
        steps = 0
        while cur <= until_d and steps < 800:
            if cur >= base_date:
                emitted += 1
                if max_count is not None and emitted > max_count:
                    break
                if cur >= win_start and cur.isoformat() not in exdates:
                    results.append(cur)
            cur += datetime.timedelta(days=interval)
            steps += 1
    elif freq == "WEEKLY":
        target_days = sorted(byday_set) if byday_set else [base_date.weekday()]
        week_monday = base_date - datetime.timedelta(days=base_date.weekday())
        steps = 0
        while week_monday <= until_d and steps < 260:
            for wd in target_days:
                cand = week_monday + datetime.timedelta(days=wd)
                if cand < base_date or cand > until_d:
                    continue
                emitted += 1
                if max_count is not None and emitted > max_count:
                    return results
                if cand >= win_start and cand.isoformat() not in exdates:
                    results.append(cand)
            week_monday += datetime.timedelta(weeks=interval)
            steps += 1
    elif freq == "MONTHLY":
        yr, mo, day = base_date.year, base_date.month, base_date.day
        steps = 0
        while steps < 120:
            last_d = calendar.monthrange(yr, mo)[1]
            cand = datetime.date(yr, mo, min(day, last_d))
            if cand > until_d:
                break
            emitted += 1
            if max_count is not None and emitted > max_count:
                break
            if cand >= win_start and cand.isoformat() not in exdates:
                results.append(cand)
            total_m = (yr * 12 + (mo - 1)) + interval
            yr, m0 = divmod(total_m, 12)
            mo = m0 + 1
            steps += 1
    elif freq == "YEARLY":
        yr, mo, day = base_date.year, base_date.month, base_date.day
        steps = 0
        while steps < 30:
            last_d = calendar.monthrange(yr, mo)[1]
            cand = datetime.date(yr, mo, min(day, last_d))
            if cand > until_d:
                break
            emitted += 1
            if max_count is not None and emitted > max_count:
                break
            if cand >= win_start and cand.isoformat() not in exdates:
                results.append(cand)
            yr += interval
            steps += 1
    return results


def _expand_calendar_event_rows(
    cal_rows: List[Any],
    start_iso: str,
    end_iso: str,
) -> List[Dict[str, Any]]:
    win_start = datetime.date.fromisoformat(start_iso[:10])
    win_end = datetime.date.fromisoformat(end_iso[:10])
    out: List[Dict[str, Any]] = []

    for r in cal_rows:
        rd = dict(r)
        if str(rd.get("deleted_at") or "").strip():
            continue
        base_str = str(rd.get("date") or "")[:10]
        try:
            base_d = datetime.date.fromisoformat(base_str)
        except Exception:
            continue
        raw_end = str(rd.get("end_date") or "").strip()[:10]
        try:
            end_d = datetime.date.fromisoformat(raw_end) if raw_end else base_d
        except Exception:
            end_d = base_d
        if end_d < base_d:
            end_d = base_d
        span_days = max(1, (end_d - base_d).days + 1)

        all_day = bool(rd.get("all_day"))
        st_t = str(rd.get("start_time") or "").strip()
        en_t = str(rd.get("end_time") or "").strip()
        time_txt = "All day" if all_day else (f"{st_t} - {en_t}" if st_t and en_t else (st_t or "All day"))
        rrule = str(rd.get("rrule") or "").strip()
        rec_until = str(rd.get("recurrence_until") or "").strip()
        exdates = str(rd.get("exdates") or "").strip()

        def _make_item(occ_d: datetime.date, is_occ: bool) -> Dict[str, Any]:
            occ_end = occ_d + datetime.timedelta(days=span_days - 1)
            occ_iso = occ_d.isoformat()
            return {
                "id": f"{rd['id']}@occ:{occ_iso}" if is_occ else rd["id"],
                "base_id": rd["id"],
                "date": occ_iso,
                "end_date": occ_end.isoformat(),
                "is_multi_day": span_days > 1,
                "span_days": span_days,
                "start_time": st_t,
                "end_time": en_t,
                "all_day": all_day,
                "time": time_txt,
                "title": rd["title"],
                "source": "gcal",
                "subtitle": str(rd.get("description") or "").strip(),
                "location": str(rd.get("location") or "").strip(),
                "status": "synced" if rd.get("synced_to_google") else "pending_sync",
                "synced_to_google": bool(rd.get("synced_to_google")),
                "rrule": rrule,
                "recurrence_until": rec_until,
                "color": str(rd.get("color") or "").strip(),
                "reminders_json": str(rd.get("reminders_json") or "").strip(),
                "attendees_json": str(rd.get("attendees_json") or "").strip(),
                "meeting_url": str(rd.get("meeting_url") or "").strip(),
                "timezone": str(rd.get("timezone") or "Asia/Ho_Chi_Minh").strip() or "Asia/Ho_Chi_Minh",
                "series_id": str(rd.get("series_id") or "").strip(),
            }

        if rrule:
            occ_dates = _expand_rrule_dates(base_d, rrule, rec_until, exdates, win_start, win_end)
            for od in occ_dates:
                out.append(_make_item(od, is_occ=(od != base_d)))
        else:
            if base_d <= win_end and end_d >= win_start:
                out.append(_make_item(base_d, is_occ=False))
    return out


def _find_time_conflicts_sync(
    conn,
    date_iso: str,
    start_time: str,
    end_time: str,
    exclude_id: Optional[str] = None,
) -> List[Dict[str, Any]]:
    try:
        from app.ai.ai_tools import check_calendar_time_conflicts
        return list(check_calendar_time_conflicts(conn, date_iso, start_time, end_time, exclude_id=exclude_id) or [])
    except Exception:
        pass
    st_m = _parse_hhmm_to_min(start_time)
    en_m = _parse_hhmm_to_min(end_time)
    if st_m is None or en_m is None or en_m <= st_m:
        return []
    cols = _get_calendar_event_cols(conn)
    del_filter = "AND COALESCE(deleted_at, '') = ''" if "deleted_at" in cols else ""
    rows = conn.execute(
        f"SELECT id, title, start_time, end_time, location FROM calendar_events "
        f"WHERE date = ? AND COALESCE(all_day, 0) = 0 {del_filter}",
        (date_iso,),
    ).fetchall()
    conflicts: List[Dict[str, Any]] = []
    for r in rows:
        if exclude_id and str(r["id"]) == str(exclude_id):
            continue
        r_st = _parse_hhmm_to_min(str(r["start_time"] or ""))
        r_en = _parse_hhmm_to_min(str(r["end_time"] or ""))
        if r_st is not None and r_en is not None and st_m < r_en and en_m > r_st:
            conflicts.append({
                "id": str(r["id"]),
                "title": str(r["title"] or ""),
                "start_time": str(r["start_time"] or ""),
                "end_time": str(r["end_time"] or ""),
                "location": str(r["location"] or ""),
                "source": "gcal",
            })
    try:
        ex_rows = conn.execute(
            "SELECT id, course_name, start_time, end_time, location FROM hust_exams WHERE date = ? AND start_time != ''",
            (date_iso,),
        ).fetchall()
        for er in ex_rows:
            r_st = _parse_hhmm_to_min(str(er["start_time"] or ""))
            r_en = _parse_hhmm_to_min(str(er["end_time"] or "")) or ((r_st + 90) if r_st is not None else None)
            if r_st is not None and r_en is not None and st_m < r_en and en_m > r_st:
                conflicts.append({
                    "id": f"exam:{er['id']}",
                    "title": f"Thi: {er['course_name']}",
                    "start_time": str(er["start_time"] or ""),
                    "end_time": str(er["end_time"] or _min_to_hhmm(r_en)),
                    "location": str(er["location"] or ""),
                    "source": "exam",
                })
    except Exception:
        pass
    return conflicts


def _compute_free_slots_sync(
    conn,
    date_iso: str,
    min_minutes: int = 30,
    day_start_min: int = 7 * 60,
    day_end_min: int = 22 * 60,
) -> List[Dict[str, Any]]:
    try:
        from app.ai.ai_tools import compute_free_slots_for_date
        return list(compute_free_slots_for_date(conn, date_iso, min_minutes=min_minutes) or [])
    except Exception:
        pass
    cols = _get_calendar_event_cols(conn)
    del_filter = "AND COALESCE(deleted_at, '') = ''" if "deleted_at" in cols else ""
    rows = conn.execute(
        f"SELECT start_time, end_time FROM calendar_events WHERE date = ? AND COALESCE(all_day, 0) = 0 {del_filter}",
        (date_iso,),
    ).fetchall()
    busy: List[tuple[int, int]] = []
    for r in rows:
        s = _parse_hhmm_to_min(str(r["start_time"] or ""))
        e = _parse_hhmm_to_min(str(r["end_time"] or ""))
        if s is not None and e is not None and e > s:
            busy.append((max(day_start_min, s), min(day_end_min, e)))
    busy.sort()
    merged: List[tuple[int, int]] = []
    for s, e in busy:
        if e <= s:
            continue
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    slots: List[Dict[str, Any]] = []
    cursor = day_start_min
    for s, e in merged:
        if s - cursor >= min_minutes:
            slots.append({"start_time": _min_to_hhmm(cursor), "end_time": _min_to_hhmm(s), "duration_minutes": s - cursor})
        cursor = max(cursor, e)
    if day_end_min - cursor >= min_minutes:
        slots.append({"start_time": _min_to_hhmm(cursor), "end_time": _min_to_hhmm(day_end_min), "duration_minutes": day_end_min - cursor})
    return slots


def _parse_quick_add_vn(text: str, today: datetime.date) -> Dict[str, Any]:
    raw = (text or "").strip()
    low = raw.lower()
    target_d = today

    if "ngày kia" in low or "mốt" in low:
        target_d = today + datetime.timedelta(days=2)
    elif "ngày mai" in low or re.search(r"\bmai\b", low):
        target_d = today + datetime.timedelta(days=1)
    elif "hôm nay" in low or "today" in low:
        target_d = today
    else:
        m_iso = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", raw)
        m_dmy = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", raw)
        m_wd = re.search(r"(?:thứ|thu|t)\s*([2-7])\b|\b(chủ nhật|chu nhat|cn)\b", low)
        if m_iso:
            try:
                target_d = datetime.date.fromisoformat(m_iso.group(1))
            except Exception:
                pass
        elif m_dmy:
            d_i, m_i = int(m_dmy.group(1)), int(m_dmy.group(2))
            y_i = int(m_dmy.group(3)) if m_dmy.group(3) else today.year
            if y_i < 100:
                y_i += 2000
            try:
                cand = datetime.date(y_i, m_i, d_i)
                if not m_dmy.group(3) and cand < today - datetime.timedelta(days=1):
                    cand = datetime.date(y_i + 1, m_i, d_i)
                target_d = cand
            except Exception:
                pass
        elif m_wd:
            wd_target = 6 if m_wd.group(2) else (int(m_wd.group(1)) - 2)
            diff = (wd_target - today.weekday()) % 7
            if diff == 0 and ("tuần sau" in low or "tuan sau" in low):
                diff = 7
            target_d = today + datetime.timedelta(days=diff)

    st_t, en_t = "09:00", "10:00"
    all_day = False
    m_range = re.search(r"\b(\d{1,2})(?:[:h](\d{2}))?\s*(?:-|–|đến|den|to)\s*(\d{1,2})(?:[:h](\d{2}))?\b", low)
    m_single = re.search(r"\b(\d{1,2})(?:[:h](\d{2}))\b|\b(\d{1,2})\s*h\b", low)
    if m_range:
        h1, m1 = int(m_range.group(1)), int(m_range.group(2) or 0)
        h2, m2 = int(m_range.group(3)), int(m_range.group(4) or 0)
        if 0 <= h1 <= 23 and 0 <= h2 <= 23 and 0 <= m1 <= 59 and 0 <= m2 <= 59:
            st_t = f"{h1:02d}:{m1:02d}"
            en_t = f"{h2:02d}:{m2:02d}"
            if en_t <= st_t:
                en_t = _min_to_hhmm(h1 * 60 + m1 + 60)
    elif m_single:
        h1 = int(m_single.group(1) or m_single.group(3))
        m1 = int(m_single.group(2) or 0)
        if ("chiều" in low or "tối" in low) and 1 <= h1 <= 11:
            h1 += 12
        if 0 <= h1 <= 23 and 0 <= m1 <= 59:
            st_t = f"{h1:02d}:{m1:02d}"
            en_t = _min_to_hhmm(h1 * 60 + m1 + 60)
    elif "cả ngày" in low or "all day" in low:
        all_day = True
        st_t, en_t = "00:00", "23:59"

    loc = ""
    m_loc = re.search(r"(?:\btại\b|\bở\b|\bat\b)\s+([^,.;]+)$", raw, re.IGNORECASE)
    if m_loc:
        loc = m_loc.group(1).strip()

    clean_title = raw
    if m_loc:
        clean_title = clean_title[: m_loc.start()].strip()
    clean_title = re.sub(
        r"\b(?:\d{1,2}(?:[:h]\d{2})?\s*(?:-|–|đến|den|to)\s*\d{1,2}(?:[:h]\d{2})?|\d{1,2}[:h]\d{2}|\d{1,2}\s*h|hôm nay|ngày mai|ngày kia|thứ\s*[2-7]|chủ nhật|\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}(?:/\d{2,4})?)\b",
        " ",
        clean_title,
        flags=re.IGNORECASE,
    )
    clean_title = re.sub(r"\s+", " ", clean_title).strip(" ,.-") or raw[:100]

    return {
        "title": clean_title,
        "date": target_d.isoformat(),
        "end_date": target_d.isoformat(),
        "start_time": st_t,
        "end_time": en_t,
        "all_day": all_day,
        "location": loc,
    }


def _load_calendar_range_sync(
    start_iso: str,
    end_iso: str,
    include_hust: bool = True,
    include_buffers: bool = True,
) -> Dict[str, Any]:
    start_d = datetime.date.fromisoformat(start_iso[:10])
    end_d = datetime.date.fromisoformat(end_iso[:10])
    conn = get_db_connection()
    try:
        cols = _get_calendar_event_cols(conn)
        del_filter = "COALESCE(deleted_at, '') = ''" if "deleted_at" in cols else "1=1"
        has_rrule = "rrule" in cols
        has_end_date = "end_date" in cols
        if has_rrule and has_end_date:
            cal_sql = (
                f"SELECT * FROM calendar_events WHERE {del_filter} AND ("
                f"COALESCE(rrule, '') != '' OR (date <= ? AND COALESCE(NULLIF(end_date, ''), date) >= ?)"
                f") ORDER BY date ASC, start_time ASC"
            )
            cal_params: tuple[Any, ...] = (end_iso, start_iso)
        elif has_end_date:
            cal_sql = (
                f"SELECT * FROM calendar_events WHERE {del_filter} "
                f"AND date <= ? AND COALESCE(NULLIF(end_date, ''), date) >= ? ORDER BY date ASC, start_time ASC"
            )
            cal_params = (end_iso, start_iso)
        else:
            cal_sql = f"SELECT * FROM calendar_events WHERE {del_filter} AND date >= ? AND date <= ? ORDER BY date ASC, start_time ASC"
            cal_params = (start_iso, end_iso)

        todo_sql = "SELECT id, title, due_date, priority, status, category FROM todos WHERE due_date >= ? AND due_date <= ? ORDER BY due_date ASC"
        cal_rows = conn.execute(cal_sql, cal_params).fetchall()
        todo_rows = conn.execute(todo_sql, (start_iso, end_iso)).fetchall()

        events: List[Dict[str, Any]] = _expand_calendar_event_rows(cal_rows, start_iso, end_iso)

        for r in todo_rows:
            events.append({
                "id": f"task-{r['id']}",
                "raw_id": r["id"],
                "date": str(r["due_date"] or "")[:10],
                "end_date": str(r["due_date"] or "")[:10],
                "time": str(r["priority"] or "normal").upper(),
                "all_day": True,
                "title": r["title"],
                "source": "task",
                "subtitle": r["category"] or "Task",
                "location": "",
                "status": r["status"] or "pending",
            })

        # Projected active subscriptions across [start_iso, end_iso]
        try:
            from app.routers.subscriptions import project_subscriptions_for_range
            events.extend(project_subscriptions_for_range(conn, start_iso, end_iso))
        except Exception as _sub_ex:
            logger.debug("[Calendar] Subscription projection fallback: %s", _sub_ex)

        # Weekly HUST in_progress classes
        if include_hust:
            try:
                from app.routers.hust_academic import project_hust_classes_for_range
                events.extend(project_hust_classes_for_range(conn, start_iso, end_iso))
            except Exception as _hust_ex:
                logger.debug("[Calendar] HUST class projection skipped: %s", _hust_ex)

        # Health workouts projected as optional workout blocks
        try:
            w_rows = conn.execute(
                "SELECT id, strava_id, date, start_time, sport_type, name, duration_sec, distance_m, calories "
                "FROM health_workouts WHERE date >= ? AND date <= ? ORDER BY date ASC, start_time ASC",
                (start_iso, end_iso),
            ).fetchall()
            for wr in w_rows:
                w_d = str(wr["date"] or "")[:10]
                w_st = str(wr["start_time"] or "07:00")[:5]
                dur_min = max(15, int(round(int(wr["duration_sec"] or 0) / 60.0)))
                st_m = _parse_hhmm_to_min(w_st) or 420
                w_en = _min_to_hhmm(min(23 * 60 + 59, st_m + dur_min))
                dist_km = round(float(wr["distance_m"] or 0) / 1000.0, 2)
                sub_parts = [f"{dur_min}p"]
                if dist_km > 0:
                    sub_parts.append(f"{dist_km} km")
                if float(wr["calories"] or 0) > 0:
                    sub_parts.append(f"{int(round(float(wr['calories'])))} kcal")
                events.append({
                    "id": f"workout:{wr['strava_id'] or wr['id']}",
                    "raw_id": wr["id"],
                    "date": w_d,
                    "end_date": w_d,
                    "start_time": w_st,
                    "end_time": w_en,
                    "time": f"{w_st} - {w_en}",
                    "all_day": False,
                    "title": f"🏋️ {wr['name'] or wr['sport_type'] or 'Workout'}",
                    "source": "workout",
                    "subtitle": " · ".join(sub_parts),
                    "location": "",
                    "status": "completed",
                })
        except Exception:
            pass

        # Birthdays spanning months in [start_d, end_d]
        try:
            from app.ai.telegram_bot import _extract_birthdays_from_notes
            bdays = _extract_birthdays_from_notes()
            seen_ym: set[tuple[int, int]] = set()
            cur_m = datetime.date(start_d.year, start_d.month, 1)
            while cur_m <= end_d:
                seen_ym.add((cur_m.year, cur_m.month))
                nm_tot = cur_m.year * 12 + cur_m.month
                cur_m = datetime.date(nm_tot // 12, (nm_tot % 12) + 1, 1)
            for yr_i, mo_i in sorted(seen_ym):
                last_d = calendar.monthrange(yr_i, mo_i)[1]
                for idx, it in enumerate(bdays):
                    if int(it.get("month") or 0) != mo_i:
                        continue
                    day_i = min(int(it.get("day") or 1), last_d)
                    b_date = datetime.date(yr_i, mo_i, day_i)
                    if not (start_d <= b_date <= end_d):
                        continue
                    yr_b = it.get("year")
                    sub_txt = f"Turns {yr_i - yr_b}" if yr_b else "Birthday"
                    events.append({
                        "id": f"bday-{yr_i}-{idx}",
                        "date": b_date.isoformat(),
                        "end_date": b_date.isoformat(),
                        "time": "All day",
                        "all_day": True,
                        "title": f"🎂 {it['name']}",
                        "source": "birthday",
                        "subtitle": sub_txt,
                        "location": "",
                        "status": "birthday",
                    })
        except Exception:
            pass

        travel_buffers: List[Dict[str, Any]] = []
        if include_buffers:
            try:
                from app.routers.commute import compute_travel_buffers_for_events
                travel_buffers = compute_travel_buffers_for_events(conn, events)
            except Exception:
                travel_buffers = []
    finally:
        conn.close()

    source_order = {"birthday": 0, "gcal": 1, "hust_class": 2, "workout": 3, "subscription": 4, "task": 5}
    events.sort(key=lambda e: (e.get("date") or "", source_order.get(e.get("source") or "task", 9), e.get("time") or ""))

    counts = {
        "total": len(events),
        "gcal": sum(1 for e in events if e["source"] == "gcal"),
        "hust_class": sum(1 for e in events if e["source"] == "hust_class"),
        "workout": sum(1 for e in events if e["source"] == "workout"),
        "task": sum(1 for e in events if e["source"] == "task"),
        "subscription": sum(1 for e in events if e["source"] == "subscription"),
        "birthday": sum(1 for e in events if e["source"] == "birthday"),
    }
    return {"events": events, "travel_buffers": travel_buffers, "counts": counts}


FIXED_SOLAR_HOLIDAYS = {
    (1, 1): ("Tết Dương lịch", "New Year's Day • Dương lịch"),
    (2, 14): ("Lễ Tình nhân (Valentine)", "Valentine's Day • Dương lịch"),
    (2, 27): ("Ngày Thầy thuốc Việt Nam", "Ngày kỷ niệm • Dương lịch"),
    (3, 8): ("Ngày Quốc tế Phụ nữ (8/3)", "International Women's Day • Dương lịch"),
    (3, 26): ("Ngày thành lập Đoàn TNCS HCM", "Ngày kỷ niệm • Dương lịch"),
    (4, 30): ("Ngày Giải phóng miền Nam (30/4)", "Ngày lễ quốc gia • Dương lịch"),
    (5, 1): ("Ngày Quốc tế Lao động (1/5)", "International Workers' Day • Dương lịch"),
    (6, 1): ("Ngày Quốc tế Thiếu nhi (1/6)", "Children's Day • Dương lịch"),
    (6, 28): ("Ngày Gia đình Việt Nam", "Ngày kỷ niệm • Dương lịch"),
    (7, 27): ("Ngày Thương binh - Liệt sĩ", "Ngày tưởng niệm • Dương lịch"),
    (8, 19): ("Ngày Cách mạng tháng Tám", "Ngày kỷ niệm • Dương lịch"),
    (9, 2): ("Ngày Quốc khánh Việt Nam (2/9)", "National Day • Dương lịch"),
    (10, 10): ("Ngày Giải phóng Thủ đô (10/10)", "Ngày kỷ niệm • Dương lịch"),
    (10, 20): ("Ngày Phụ nữ Việt Nam (20/10)", "Vietnamese Women's Day • Dương lịch"),
    (10, 31): ("Halloween", "Lễ hội hóa trang • Dương lịch"),
    (11, 20): ("Ngày Nhà giáo Việt Nam (20/11)", "Vietnamese Teachers' Day • Dương lịch"),
    (12, 22): ("Ngày thành lập Quân đội NDVN", "Ngày kỷ niệm • Dương lịch"),
    (12, 24): ("Đêm Giáng sinh (Noel)", "Christmas Eve • Dương lịch"),
    (12, 25): ("Lễ Giáng sinh", "Christmas Day • Dương lịch"),
}

LUNAR_HOLIDAYS_BY_DATE = {
    # 2025
    "2025-01-22": ("Ông Công Ông Táo", "23 tháng Chạp • Âm lịch"),
    "2025-01-28": ("Giao thừa Tết Ất Tỵ", "29 Tết • Âm lịch"),
    "2025-01-29": ("Mùng 1 Tết Nguyên Đán", "Tết Âm lịch Ất Tỵ"),
    "2025-01-30": ("Mùng 2 Tết Nguyên Đán", "Tết Âm lịch Ất Tỵ"),
    "2025-01-31": ("Mùng 3 Tết Nguyên Đán", "Tết Âm lịch Ất Tỵ"),
    "2025-02-12": ("Rằm tháng Giêng", "15/1 Âm lịch"),
    "2025-04-07": ("Giỗ Tổ Hùng Vương", "10/3 Âm lịch"),
    "2025-09-06": ("Lễ Vu Lan", "15/7 Âm lịch"),
    "2025-10-06": ("Tết Trung Thu", "15/8 Âm lịch"),
    # 2026
    "2026-02-10": ("Ông Công Ông Táo", "23 tháng Chạp • Âm lịch"),
    "2026-02-16": ("Giao thừa Tết Bính Ngọ", "29 Tết • Âm lịch"),
    "2026-02-17": ("Mùng 1 Tết Nguyên Đán", "Tết Âm lịch Bính Ngọ"),
    "2026-02-18": ("Mùng 2 Tết Nguyên Đán", "Tết Âm lịch Bính Ngọ"),
    "2026-02-19": ("Mùng 3 Tết Nguyên Đán", "Tết Âm lịch Bính Ngọ"),
    "2026-03-03": ("Rằm tháng Giêng", "15/1 Âm lịch"),
    "2026-04-26": ("Giỗ Tổ Hùng Vương", "10/3 Âm lịch"),
    "2026-08-27": ("Lễ Vu Lan", "15/7 Âm lịch"),
    "2026-09-25": ("Tết Trung Thu", "15/8 Âm lịch"),
    # 2027
    "2027-01-30": ("Ông Công Ông Táo", "23 tháng Chạp • Âm lịch"),
    "2027-02-05": ("Giao thừa Tết Đinh Mùi", "30 Tết • Âm lịch"),
    "2027-02-06": ("Mùng 1 Tết Nguyên Đán", "Tết Âm lịch Đinh Mùi"),
    "2027-02-07": ("Mùng 2 Tết Nguyên Đán", "Tết Âm lịch Đinh Mùi"),
    "2027-02-08": ("Mùng 3 Tết Nguyên Đán", "Tết Âm lịch Đinh Mùi"),
    "2027-02-20": ("Rằm tháng Giêng", "15/1 Âm lịch"),
    "2027-04-16": ("Giỗ Tổ Hùng Vương", "10/3 Âm lịch"),
    "2027-08-16": ("Lễ Vu Lan", "15/7 Âm lịch"),
    "2027-09-15": ("Tết Trung Thu", "15/8 Âm lịch"),
    # 2028
    "2028-01-19": ("Ông Công Ông Táo", "23 tháng Chạp • Âm lịch"),
    "2028-01-25": ("Giao thừa Tết Mậu Thân", "30 Tết • Âm lịch"),
    "2028-01-26": ("Mùng 1 Tết Nguyên Đán", "Tết Âm lịch Mậu Thân"),
    "2028-01-27": ("Mùng 2 Tết Nguyên Đán", "Tết Âm lịch Mậu Thân"),
    "2028-01-28": ("Mùng 3 Tết Nguyên Đán", "Tết Âm lịch Mậu Thân"),
    "2028-02-09": ("Rằm tháng Giêng", "15/1 Âm lịch"),
    "2028-04-04": ("Giỗ Tổ Hùng Vương", "10/3 Âm lịch"),
    "2028-09-03": ("Lễ Vu Lan", "15/7 Âm lịch"),
    "2028-10-03": ("Tết Trung Thu", "15/8 Âm lịch"),
    # 2029
    "2029-02-06": ("Ông Công Ông Táo", "23 tháng Chạp • Âm lịch"),
    "2029-02-12": ("Giao thừa Tết Kỷ Dậu", "29 Tết • Âm lịch"),
    "2029-02-13": ("Mùng 1 Tết Nguyên Đán", "Tết Âm lịch Kỷ Dậu"),
    "2029-02-14": ("Mùng 2 Tết Nguyên Đán", "Tết Âm lịch Kỷ Dậu"),
    "2029-02-15": ("Mùng 3 Tết Nguyên Đán", "Tết Âm lịch Kỷ Dậu"),
    "2029-02-27": ("Rằm tháng Giêng", "15/1 Âm lịch"),
    "2029-04-23": ("Giỗ Tổ Hùng Vương", "10/3 Âm lịch"),
    "2029-08-24": ("Lễ Vu Lan", "15/7 Âm lịch"),
    "2029-09-22": ("Tết Trung Thu", "15/8 Âm lịch"),
}


def _get_holidays_for_month(year: int, month_num: int) -> List[Dict[str, str]]:
    last_day = calendar.monthrange(year, month_num)[1]
    out: List[Dict[str, str]] = []
    for day in range(1, last_day + 1):
        date_iso = f"{year:04d}-{month_num:02d}-{day:02d}"
        if (month_num, day) in FIXED_SOLAR_HOLIDAYS:
            name, sub = FIXED_SOLAR_HOLIDAYS[(month_num, day)]
            out.append({"date": date_iso, "name": name, "kind": "solar", "subtitle": sub})
        if date_iso in LUNAR_HOLIDAYS_BY_DATE:
            name, sub = LUNAR_HOLIDAYS_BY_DATE[date_iso]
            out.append({"date": date_iso, "name": name, "kind": "lunar", "subtitle": sub})
    return out


async def sync_google_calendar_to_turso(months: Optional[List[str]] = None) -> Dict[str, Any]:
    """2-way sync: push any local unsynced events to Google Calendar and pull Google events into Turso."""
    async with _get_gcal_sync_lock():
        return await _sync_google_calendar_to_turso_impl(months)


async def _sync_google_calendar_to_turso_impl(months: Optional[List[str]] = None) -> Dict[str, Any]:
    from app.ai.telegram_bot import _call_gworkspace, _get_gworkspace_config

    gw_url, _ = _get_gworkspace_config()
    if not gw_url:
        return {"ok": False, "error": "GWORKSPACE_WEBHOOK_URL not configured", "synced_count": 0, "pushed_count": 0}

    allow_incremental = months is None
    today_vn = _get_vn_today()
    if not months:
        months = [
            _shift_month(today_vn.year, today_vn.month, -1),
            today_vn.strftime("%Y-%m"),
            _shift_month(today_vn.year, today_vn.month, 1),
        ]

    # 0. Retry any pending remote deletes recorded when Google Calendar delete previously failed
    def _load_pending_deletes() -> List[str]:
        conn = get_db_connection()
        try:
            rows = conn.execute(
                "SELECT record_uid FROM deleted_records WHERE table_name = 'calendar_events'"
            ).fetchall()
            return [str(r["record_uid"] or "").strip() for r in rows if str(r["record_uid"] or "").strip()]
        except Exception:
            return []
        finally:
            conn.close()

    pending_delete_gids = await asyncio.to_thread(_load_pending_deletes)
    cleared_delete_gids: List[str] = []
    still_pending_delete_gids: set[str] = set()
    for dgid in pending_delete_gids:
        try:
            dres = await _call_gworkspace({"action": "calendar_delete", "event_id": dgid})
            if isinstance(dres, dict) and dres.get("ok"):
                cleared_delete_gids.append(dgid)
            else:
                still_pending_delete_gids.add(dgid)
        except Exception:
            still_pending_delete_gids.add(dgid)

    if cleared_delete_gids:
        def _clear_pending_deletes() -> None:
            conn = get_db_connection()
            try:
                for cg in cleared_delete_gids:
                    conn.execute(
                        "DELETE FROM deleted_records WHERE table_name = 'calendar_events' AND record_uid = ?",
                        (cg,),
                    )
                conn.commit()
            except Exception:
                pass
            finally:
                conn.close()

        await asyncio.to_thread(_clear_pending_deletes)

    # 1. Push any local events not yet synced to Google Calendar (creates and dirty updates)
    pushed_count = 0

    def _load_pending_local():
        conn = get_db_connection()
        try:
            return [dict(r) for r in conn.execute("SELECT * FROM calendar_events WHERE synced_to_google = 0").fetchall()]
        finally:
            conn.close()

    pending_rows = await asyncio.to_thread(_load_pending_local)

    pushed_updates: List[tuple] = []
    for row in pending_rows:
        st_t = str(row["start_time"] or "09:00")[:5] or "09:00"
        en_t = str(row["end_time"] or "10:00")[:5] or "10:00"
        d_str = str(row["date"] or "")[:10]
        if len(d_str) != 10:
            continue
        existing_gid = str(row.get("google_event_id") or "").strip()
        if existing_gid:
            res = await _call_gworkspace({
                "action": "calendar_update",
                "event_id": existing_gid,
                "title": row["title"],
                "start": f"{d_str}T{st_t}:00+07:00",
                "end": f"{d_str}T{en_t}:00+07:00",
                "location": row["location"] or "",
                "description": row["description"] or "",
            })
            if isinstance(res, dict) and res.get("ok"):
                pushed_updates.append((existing_gid, row["id"]))
                pushed_count += 1
        else:
            res = await _call_gworkspace({
                "action": "calendar_create",
                "title": row["title"],
                "start": f"{d_str}T{st_t}:00+07:00",
                "end": f"{d_str}T{en_t}:00+07:00",
                "location": row["location"] or "",
                "description": row["description"] or "",
            })
            if isinstance(res, dict) and res.get("ok"):
                ev = res.get("event") or {}
                gid = str(ev.get("id") or "")
                pushed_updates.append((gid, row["id"]))
                pushed_count += 1

    if pushed_updates:
        def _mark_pushed() -> None:
            conn = get_db_connection()
            try:
                from app.core.sync_helpers import exec_chunked_batch
                stmts = [
                    (
                        "UPDATE calendar_events SET google_event_id = ?, synced_to_google = 1, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        pair,
                    )
                    for pair in pushed_updates
                ]
                exec_chunked_batch(conn, stmts, chunk_size=75)
            finally:
                conn.close()

        await asyncio.to_thread(_mark_pushed)

    # 2. Pull Google Calendar events using gcal_sync_token when available, falling back to 5-day windows on 410/empty token
    synced_count = 0
    errors: List[str] = []

    def _load_sync_token() -> str:
        conn = get_db_connection()
        try:
            row = conn.execute("SELECT value FROM settings WHERE key = 'gcal_sync_token'").fetchone()
            return str(row["value"] or "").strip() if row else ""
        except Exception:
            return ""
        finally:
            conn.close()

    def _save_sync_token(tok: str) -> None:
        conn = get_db_connection()
        try:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('gcal_sync_token', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (tok,),
            )
            conn.commit()
        except Exception:
            pass
        finally:
            conn.close()

    sync_token = (await asyncio.to_thread(_load_sync_token)) if allow_incremental else ""
    if allow_incremental and sync_token:
        inc_res = await _call_gworkspace({"action": "calendar_list", "syncToken": sync_token})
        err_str = str((inc_res or {}).get("error") or "") if isinstance(inc_res, dict) else ""
        status_code = int((inc_res or {}).get("status_code") or 0) if isinstance(inc_res, dict) else 0
        if status_code == 410 or "410" in err_str or "syncToken" in err_str.lower() or "full sync" in err_str.lower():
            sync_token = ""
            await asyncio.to_thread(_save_sync_token, "")
        elif isinstance(inc_res, dict) and inc_res.get("ok"):
            next_tok = str(inc_res.get("nextSyncToken") or inc_res.get("syncToken") or "").strip()
            inc_events = inc_res.get("events") or []
            deleted_gids = [str(x).strip() for x in (inc_res.get("deleted_ids") or []) if str(x).strip()]
            inc_stmts: List[tuple] = []
            for ev in inc_events:
                gid = str(ev.get("id") or "").strip()
                if not gid or gid in still_pending_delete_gids:
                    continue
                if str(ev.get("status") or "").lower() == "cancelled":
                    deleted_gids.append(gid)
                    continue
                st = str(ev.get("start") or "").strip()
                en = str(ev.get("end") or "").strip()
                date_part = st[:10]
                if len(date_part) != 10:
                    continue
                row_id = f"gcal:{gid}||{st}"
                all_day = 1 if ev.get("all_day") else 0
                st_time = "00:00" if all_day else (st[11:16] if len(st) >= 16 and "T" in st else "00:00")
                en_time = "23:59" if all_day else (en[11:16] if len(en) >= 16 and "T" in en else "23:59")
                inc_stmts.append((
                    """
                    INSERT INTO calendar_events (
                        id, google_event_id, date, start_time, end_time, all_day,
                        title, location, description, synced_to_google, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, CURRENT_TIMESTAMP)
                    ON CONFLICT(id) DO UPDATE SET
                        google_event_id = excluded.google_event_id,
                        date = excluded.date,
                        start_time = excluded.start_time,
                        end_time = excluded.end_time,
                        all_day = excluded.all_day,
                        title = excluded.title,
                        location = excluded.location,
                        description = excluded.description,
                        synced_to_google = 1,
                        updated_at = CURRENT_TIMESTAMP
                    """,
                    (
                        row_id, gid, date_part, st_time, en_time, all_day,
                        str(ev.get("title") or "Event"),
                        str(ev.get("location") or "").strip(),
                        str(ev.get("description") or "").strip(),
                    ),
                ))
                synced_count += 1
            for dgid in deleted_gids:
                inc_stmts.append(("DELETE FROM calendar_events WHERE google_event_id = ?", (dgid,)))

            def _apply_incremental() -> None:
                if not inc_stmts:
                    return
                conn = get_db_connection()
                try:
                    from app.core.sync_helpers import exec_chunked_batch
                    exec_chunked_batch(conn, inc_stmts, chunk_size=75)
                finally:
                    conn.close()

            await asyncio.to_thread(_apply_incremental)
            if next_tok:
                await asyncio.to_thread(_save_sync_token, next_tok)
            now_str = _get_vn_now().strftime("%H:%M %d/%m/%Y")
            await asyncio.to_thread(lambda: _save_last_sync_value(now_str))
            return {
                "ok": True,
                "synced_count": synced_count,
                "pushed_count": pushed_count,
                "incremental": True,
                "last_sync": now_str,
                "error": "",
            }

    for m_iso in months:
        try:
            y_s, m_s = m_iso.split("-")
            yr, mo = int(y_s), int(m_s)
            last_day = calendar.monthrange(yr, mo)[1]
        except Exception:
            continue

        windows = []
        for start_d in range(1, last_day + 1, 5):
            end_d = min(start_d + 4, last_day)
            windows.append((
                f"{m_iso}-{start_d:02d}T00:00:00+07:00",
                f"{m_iso}-{end_d:02d}T23:59:59+07:00",
            ))

        results = await asyncio.gather(
            *(_call_gworkspace({"action": "calendar_list", "start": s_iso, "end": e_iso}) for s_iso, e_iso in windows),
            return_exceptions=True,
        )

        remote_events = []
        month_ok = True
        for res in results:
            if isinstance(res, Exception):
                errors.append(str(res))
                month_ok = False
            elif not isinstance(res, dict) or not res.get("ok"):
                errors.append(str((res or {}).get("error") if isinstance(res, dict) else f"Failed {m_iso}"))
                month_ok = False
            else:
                remote_events.extend(res.get("events") or [])

        if not month_ok and not remote_events:
            continue

        remote_ids = set()
        remote_gids = set()
        batch_stmts = []
        for ev in remote_events:
            gid = str(ev.get("id") or "").strip()
            st = str(ev.get("start") or "").strip()
            en = str(ev.get("end") or "").strip()
            date_part = st[:10]
            if not gid or gid in still_pending_delete_gids or len(date_part) != 10:
                continue
            row_id = f"gcal:{gid}||{st}"
            if row_id in remote_ids:
                continue
            remote_ids.add(row_id)
            remote_gids.add(gid)
            all_day = 1 if ev.get("all_day") else 0
            st_time = "00:00" if all_day else (st[11:16] if len(st) >= 16 and "T" in st else "00:00")
            en_time = "23:59" if all_day else (en[11:16] if len(en) >= 16 and "T" in en else "23:59")
            batch_stmts.append((
                """
                INSERT INTO calendar_events (
                    id, google_event_id, date, start_time, end_time, all_day,
                    title, location, description, synced_to_google, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, CURRENT_TIMESTAMP)
                ON CONFLICT(id) DO UPDATE SET
                    google_event_id = excluded.google_event_id,
                    date = excluded.date,
                    start_time = excluded.start_time,
                    end_time = excluded.end_time,
                    all_day = excluded.all_day,
                    title = excluded.title,
                    location = excluded.location,
                    description = excluded.description,
                    synced_to_google = 1,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    row_id,
                    gid,
                    date_part,
                    st_time,
                    en_time,
                    all_day,
                    str(ev.get("title") or "Event"),
                    str(ev.get("location") or "").strip(),
                    str(ev.get("description") or "").strip(),
                ),
            ))
            synced_count += 1

        def _apply_month_sync() -> None:
            conn = get_db_connection()
            try:
                if month_ok:
                    existing_synced = conn.execute(
                        "SELECT id FROM calendar_events WHERE date LIKE ? AND synced_to_google = 1",
                        (f"{m_iso}-%",),
                    ).fetchall()
                    for r in existing_synced:
                        if r["id"] not in remote_ids:
                            batch_stmts.append(("DELETE FROM calendar_events WHERE id = ?", (r["id"],)))

                local_dups = conn.execute(
                    "SELECT id, google_event_id FROM calendar_events WHERE date LIKE ? AND id NOT LIKE 'gcal:%' AND google_event_id != ''",
                    (f"{m_iso}-%",),
                ).fetchall()
                for r in local_dups:
                    if str(r["google_event_id"] or "").strip() in remote_gids:
                        batch_stmts.append(("DELETE FROM calendar_events WHERE id = ?", (r["id"],)))

                if batch_stmts:
                    from app.core.sync_helpers import exec_chunked_batch
                    exec_chunked_batch(conn, batch_stmts, chunk_size=75)
            finally:
                conn.close()

        await asyncio.to_thread(_apply_month_sync)

        if month_ok:
            _mark_month_synced(m_iso)

    now_str = _get_vn_now().strftime("%H:%M %d/%m/%Y")
    await asyncio.to_thread(lambda: _save_last_sync_value(now_str))

    return {
        "ok": len(errors) == 0,
        "synced_count": synced_count,
        "pushed_count": pushed_count,
        "last_sync": now_str,
        "error": "; ".join(errors),
    }


def _save_last_sync_value(now_str: str) -> None:
    conn = get_db_connection()
    try:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES ('last_gcal_sync', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (now_str,),
        )
        conn.commit()
    finally:
        conn.close()


async def sync_google_calendar_upcoming(days: int = 3) -> Dict[str, Any]:
    """Lightweight 1-call sync for the next N days (used every 5 min to save Apps Script quota)."""
    from app.ai.telegram_bot import _call_gworkspace, _get_gworkspace_config

    gw_url, _ = _get_gworkspace_config()
    if not gw_url:
        return {"ok": False, "error": "GWORKSPACE_WEBHOOK_URL not configured", "synced_count": 0}

    now_vn = _get_vn_now()
    start_iso = now_vn.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    end_iso = (now_vn + datetime.timedelta(days=days)).replace(hour=23, minute=59, second=59, microsecond=0).isoformat()
    res = await _call_gworkspace({"action": "calendar_list", "start": start_iso, "end": end_iso})
    if not res.get("ok"):
        return {"ok": False, "error": str(res.get("error") or "Failed"), "synced_count": 0}

    remote_events = res.get("events") or []
    now_str = now_vn.strftime("%H:%M %d/%m/%Y")
    start_date_iso = now_vn.date().isoformat()
    end_date_iso = (now_vn + datetime.timedelta(days=days)).date().isoformat()

    def _upsert_upcoming() -> int:
        conn = get_db_connection()
        try:
            try:
                del_rows = conn.execute(
                    "SELECT record_uid FROM deleted_records WHERE table_name = 'calendar_events'"
                ).fetchall()
                pending_del_gids = {str(r["record_uid"] or "").strip() for r in del_rows if str(r["record_uid"] or "").strip()}
            except Exception:
                pending_del_gids = set()

            stmts = []
            seen = set()
            for ev in remote_events:
                gid = str(ev.get("id") or "").strip()
                st = str(ev.get("start") or "").strip()
                en = str(ev.get("end") or "").strip()
                date_part = st[:10]
                if not gid or gid in pending_del_gids or len(date_part) != 10:
                    continue
                row_id = f"gcal:{gid}||{st}"
                if row_id in seen:
                    continue
                seen.add(row_id)
                all_day = 1 if ev.get("all_day") else 0
                stmts.append((
                    """
                    INSERT INTO calendar_events (
                        id, google_event_id, date, start_time, end_time, all_day,
                        title, location, description, synced_to_google, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, CURRENT_TIMESTAMP)
                    ON CONFLICT(id) DO UPDATE SET
                        google_event_id = excluded.google_event_id,
                        date = excluded.date,
                        start_time = excluded.start_time,
                        end_time = excluded.end_time,
                        all_day = excluded.all_day,
                        title = excluded.title,
                        location = excluded.location,
                        description = excluded.description,
                        synced_to_google = 1,
                        updated_at = CURRENT_TIMESTAMP
                    """,
                    (
                        row_id, gid, date_part,
                        "00:00" if all_day else (st[11:16] if len(st) >= 16 and "T" in st else "00:00"),
                        "23:59" if all_day else (en[11:16] if len(en) >= 16 and "T" in en else "23:59"),
                        all_day,
                        str(ev.get("title") or "Event"),
                        str(ev.get("location") or "").strip(),
                        str(ev.get("description") or "").strip(),
                    ),
                ))
            existing_window = conn.execute(
                "SELECT id FROM calendar_events WHERE date >= ? AND date <= ? AND synced_to_google = 1 AND id LIKE 'gcal:%'",
                (start_date_iso, end_date_iso),
            ).fetchall()
            for r in existing_window:
                if r["id"] not in seen:
                    stmts.append(("DELETE FROM calendar_events WHERE id = ?", (r["id"],)))
            stmts.append((
                "INSERT INTO settings (key, value) VALUES ('last_gcal_sync', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (now_str,),
            ))
            from app.core.sync_helpers import exec_chunked_batch
            exec_chunked_batch(conn, stmts, chunk_size=75)
            return len(seen)
        finally:
            conn.close()

    cnt = await asyncio.to_thread(_upsert_upcoming)
    return {"ok": True, "synced_count": cnt, "last_sync": now_str}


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

    from app.ai.telegram_bot import _get_gworkspace_config
    gw_url, _ = _get_gworkspace_config()
    google_connected = bool(gw_url)

    def _read_month_meta():
        conn = get_db_connection()
        try:
            if hasattr(conn, "execute_batch_results"):
                r_sync, r_cnt = conn.execute_batch_results([
                    ("SELECT value FROM settings WHERE key = 'last_gcal_sync'", ()),
                    ("SELECT COUNT(*) FROM calendar_events WHERE date LIKE ? AND synced_to_google = 1", (f"{month_iso}-%",)),
                ])
                ls = str(r_sync[0]["value"] or "").strip() if r_sync else ""
                cnt = int(r_cnt[0][0] or 0) if r_cnt else 0
                return ls, cnt
            row_sync = conn.execute("SELECT value FROM settings WHERE key = 'last_gcal_sync'").fetchone()
            ls = str(row_sync["value"] or "").strip() if row_sync else ""
            cnt = conn.execute(
                "SELECT COUNT(*) FROM calendar_events WHERE date LIKE ? AND synced_to_google = 1",
                (f"{month_iso}-%",),
            ).fetchone()[0]
            return ls, cnt
        finally:
            conn.close()

    last_sync, month_synced_cnt = await asyncio.to_thread(_read_month_meta)

    # If Google Calendar is connected and this month has not been synced recently, pull it once
    if google_connected and not _is_month_recently_synced(month_iso) and (not last_sync or month_synced_cnt == 0):
        sync_res = await sync_google_calendar_to_turso([month_iso])
        if sync_res.get("last_sync"):
            last_sync = sync_res["last_sync"]
        if sync_res.get("ok"):
            _mark_month_synced(month_iso)

    start_iso = f"{year:04d}-{month_num:02d}-01"
    end_iso = f"{year:04d}-{month_num:02d}-{last_day:02d}"
    range_data = await asyncio.to_thread(_load_calendar_range_sync, start_iso, end_iso, True, True)

    return {
        "month": month_iso,
        "today": today_vn.isoformat(),
        "google_connected": google_connected,
        "last_sync": last_sync,
        "events": range_data["events"],
        "travel_buffers": range_data["travel_buffers"],
        "holidays": _get_holidays_for_month(year, month_num),
        "counts": range_data["counts"],
    }


@router.get("/api/calendar/range")
async def get_calendar_range(
    start: str = Query(...),
    end: str = Query(...),
    include_hust: bool = Query(True),
    include_buffers: bool = Query(True),
):
    s_iso = (start or "").strip()[:10]
    e_iso = (end or "").strip()[:10]
    try:
        sd = datetime.date.fromisoformat(s_iso)
        ed = datetime.date.fromisoformat(e_iso)
    except Exception:
        raise HTTPException(status_code=400, detail="Valid start and end dates (YYYY-MM-DD) required")
    if ed < sd or (ed - sd).days > 366:
        raise HTTPException(status_code=400, detail="Date range must be 0..366 days")
    data = await asyncio.to_thread(_load_calendar_range_sync, s_iso, e_iso, include_hust, include_buffers)
    return {"start": s_iso, "end": e_iso, "today": _get_vn_today().isoformat(), **data}


@router.get("/api/calendar/year-density")
async def get_calendar_year_density(year: Optional[int] = Query(None, ge=2000, le=2100)):
    yr = year or _get_vn_today().year
    s_iso = f"{yr:04d}-01-01"
    e_iso = f"{yr:04d}-12-31"
    data = await asyncio.to_thread(_load_calendar_range_sync, s_iso, e_iso, False, False)
    counts_by_date: Dict[str, int] = {}
    for ev in data["events"]:
        d_s = str(ev.get("date") or "")[:10]
        if len(d_s) == 10:
            counts_by_date[d_s] = counts_by_date.get(d_s, 0) + 1
    return {"year": yr, "counts_by_date": counts_by_date, "total": len(data["events"])}


@router.get("/api/calendar/free-slots")
async def get_calendar_free_slots(
    date: Optional[str] = Query(None),
    min_minutes: int = Query(30, ge=10, le=480),
):
    d_iso = (date or "").strip()[:10] or _get_vn_today().isoformat()
    try:
        datetime.date.fromisoformat(d_iso)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid date format; expected YYYY-MM-DD")

    def _run_free():
        conn = get_db_connection()
        try:
            return _compute_free_slots_sync(conn, d_iso, min_minutes=min_minutes)
        finally:
            conn.close()

    slots = await asyncio.to_thread(_run_free)
    return {"date": d_iso, "min_minutes": min_minutes, "slots": slots}


@router.get("/api/calendar/search")
async def search_calendar_events(
    q: str = Query(""),
    source: str = Query(""),
    from_date: Optional[str] = Query(None),
    to_date: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
):
    q_clean = (q or "").strip()
    src_filter = {s.strip().lower() for s in (source or "").split(",") if s.strip()}
    f_iso = (from_date or "").strip()[:10]
    t_iso = (to_date or "").strip()[:10]
    for label, d_val in (("from_date", f_iso), ("to_date", t_iso)):
        if d_val:
            try:
                datetime.date.fromisoformat(d_val)
            except Exception:
                raise HTTPException(status_code=400, detail=f"Invalid {label}; expected YYYY-MM-DD")

    def _run_search() -> List[Dict[str, Any]]:
        conn = get_db_connection()
        try:
            items: List[Dict[str, Any]] = []
            like_pat = f"%{_escape_like_cal(q_clean)}%" if q_clean else ""
            cols = _get_calendar_event_cols(conn)
            del_filter = "AND COALESCE(deleted_at, '') = ''" if "deleted_at" in cols else ""

            if not src_filter or "gcal" in src_filter:
                sql = f"SELECT * FROM calendar_events WHERE 1=1 {del_filter}"
                params: List[Any] = []
                if f_iso:
                    sql += " AND date >= ?"
                    params.append(f_iso)
                if t_iso:
                    sql += " AND date <= ?"
                    params.append(t_iso)
                if like_pat:
                    sql += " AND (title LIKE ? ESCAPE '\\' OR location LIKE ? ESCAPE '\\' OR description LIKE ? ESCAPE '\\')"
                    params.extend([like_pat, like_pat, like_pat])
                sql += " ORDER BY date DESC, start_time ASC LIMIT ?"
                params.append(limit)
                for r in conn.execute(sql, params).fetchall():
                    rd = dict(r)
                    items.append({
                        "id": rd["id"],
                        "date": str(rd.get("date") or "")[:10],
                        "time": "All day" if rd.get("all_day") else f"{rd.get('start_time') or ''} - {rd.get('end_time') or ''}".strip(" -"),
                        "title": rd["title"],
                        "source": "gcal",
                        "location": str(rd.get("location") or ""),
                        "subtitle": str(rd.get("description") or ""),
                        "status": "synced" if rd.get("synced_to_google") else "pending_sync",
                    })

            if not src_filter or "task" in src_filter:
                sql = "SELECT id, title, due_date, priority, status, category FROM todos WHERE COALESCE(due_date, '') != ''"
                params = []
                if f_iso:
                    sql += " AND due_date >= ?"
                    params.append(f_iso)
                if t_iso:
                    sql += " AND due_date <= ?"
                    params.append(t_iso)
                if like_pat:
                    sql += " AND (title LIKE ? ESCAPE '\\' OR category LIKE ? ESCAPE '\\')"
                    params.extend([like_pat, like_pat])
                sql += " ORDER BY due_date DESC LIMIT ?"
                params.append(limit)
                for r in conn.execute(sql, params).fetchall():
                    items.append({
                        "id": f"task-{r['id']}",
                        "raw_id": r["id"],
                        "date": str(r["due_date"] or "")[:10],
                        "time": str(r["priority"] or "normal").upper(),
                        "title": r["title"],
                        "source": "task",
                        "location": "",
                        "subtitle": str(r["category"] or "Task"),
                        "status": str(r["status"] or "pending"),
                    })

            if not src_filter or "subscription" in src_filter:
                sql = "SELECT id, name, amount, billing_cycle, end_date, status FROM subscriptions WHERE status = 'active'"
                params = []
                if f_iso:
                    sql += " AND end_date >= ?"
                    params.append(f_iso)
                if t_iso:
                    sql += " AND end_date <= ?"
                    params.append(t_iso)
                if like_pat:
                    sql += " AND name LIKE ? ESCAPE '\\'"
                    params.append(like_pat)
                sql += " ORDER BY end_date ASC LIMIT ?"
                params.append(limit)
                for r in conn.execute(sql, params).fetchall():
                    items.append({
                        "id": f"sub-{r['id']}",
                        "raw_id": r["id"],
                        "date": str(r["end_date"] or "")[:10],
                        "time": str(r["billing_cycle"] or "monthly"),
                        "title": f"Renew: {r['name']}",
                        "source": "subscription",
                        "location": "",
                        "subtitle": f"{int(float(r['amount'] or 0)):,} VND",
                        "status": "active",
                    })

            if not src_filter or "exam" in src_filter:
                try:
                    sql = "SELECT id, course_code, course_name, date, start_time, end_time, location FROM hust_exams WHERE date != ''"
                    params = []
                    if f_iso:
                        sql += " AND date >= ?"
                        params.append(f_iso)
                    if t_iso:
                        sql += " AND date <= ?"
                        params.append(t_iso)
                    if like_pat:
                        sql += " AND (course_name LIKE ? ESCAPE '\\' OR course_code LIKE ? ESCAPE '\\' OR location LIKE ? ESCAPE '\\')"
                        params.extend([like_pat, like_pat, like_pat])
                    sql += " ORDER BY date ASC LIMIT ?"
                    params.append(limit)
                    for r in conn.execute(sql, params).fetchall():
                        items.append({
                            "id": f"exam:{r['id']}",
                            "raw_id": r["id"],
                            "date": str(r["date"] or "")[:10],
                            "time": f"{r['start_time'] or ''} - {r['end_time'] or ''}".strip(" -") or "All day",
                            "title": f"Thi: {r['course_name']}" + (f" ({r['course_code']})" if r["course_code"] else ""),
                            "source": "exam",
                            "location": str(r["location"] or ""),
                            "subtitle": "Lịch thi HUST",
                            "status": "scheduled",
                        })
                except Exception:
                    pass

            items.sort(key=lambda x: (x.get("date") or "", x.get("time") or ""), reverse=True)
            return items[:limit]
        finally:
            conn.close()

    results = await asyncio.to_thread(_run_search)
    return {"query": q_clean, "count": len(results), "items": results}


def _ics_escape(text: str) -> str:
    return (
        str(text or "")
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


@router.get("/api/calendar/export.ics")
async def export_calendar_ics(
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
):
    today = _get_vn_today()
    s_iso = (start or "").strip()[:10] or (today - datetime.timedelta(days=30)).isoformat()
    e_iso = (end or "").strip()[:10] or (today + datetime.timedelta(days=180)).isoformat()

    def _build_ics() -> str:
        conn = get_db_connection()
        try:
            cols = _get_calendar_event_cols(conn)
            del_filter = "AND COALESCE(deleted_at, '') = ''" if "deleted_at" in cols else ""
            rows = conn.execute(
                f"SELECT * FROM calendar_events WHERE date >= ? AND date <= ? {del_filter} ORDER BY date ASC, start_time ASC",
                (s_iso, e_iso),
            ).fetchall()
        finally:
            conn.close()

        lines = [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//Life Hub OS//Calendar v3.9//VI",
            "CALSCALE:GREGORIAN",
            "X-WR-CALNAME:Life Hub OS",
            "X-WR-TIMEZONE:Asia/Ho_Chi_Minh",
        ]
        dtstamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        for r in rows:
            rd = dict(r)
            d_s = str(rd.get("date") or "")[:10].replace("-", "")
            if len(d_s) != 8:
                continue
            end_d_raw = str(rd.get("end_date") or rd.get("date") or "")[:10]
            all_day = bool(rd.get("all_day"))
            lines.append("BEGIN:VEVENT")
            lines.append(f"UID:{_ics_escape(str(rd['id']))}@lifehub.local")
            lines.append(f"DTSTAMP:{dtstamp}")
            if all_day:
                try:
                    dt_end_next = (datetime.date.fromisoformat(end_d_raw) + datetime.timedelta(days=1)).strftime("%Y%m%d")
                except Exception:
                    dt_end_next = d_s
                lines.append(f"DTSTART;VALUE=DATE:{d_s}")
                lines.append(f"DTEND;VALUE=DATE:{dt_end_next}")
            else:
                st_s = str(rd.get("start_time") or "09:00")[:5].replace(":", "") + "00"
                en_s = str(rd.get("end_time") or "10:00")[:5].replace(":", "") + "00"
                ed_clean = end_d_raw.replace("-", "") if len(end_d_raw) == 10 else d_s
                lines.append(f"DTSTART;TZID=Asia/Ho_Chi_Minh:{d_s}T{st_s}")
                lines.append(f"DTEND;TZID=Asia/Ho_Chi_Minh:{ed_clean}T{en_s}")
            lines.append(f"SUMMARY:{_ics_escape(str(rd.get('title') or 'Event'))}")
            if rd.get("location"):
                lines.append(f"LOCATION:{_ics_escape(str(rd['location']))}")
            if rd.get("description"):
                lines.append(f"DESCRIPTION:{_ics_escape(str(rd['description']))}")
            if rd.get("rrule"):
                lines.append(f"RRULE:{str(rd['rrule']).strip().removeprefix('RRULE:')}")
            lines.append("END:VEVENT")
        lines.append("END:VCALENDAR")
        return "\r\n".join(lines) + "\r\n"

    ics_text = await asyncio.to_thread(_build_ics)
    return PlainTextResponse(
        content=ics_text,
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="lifehub_calendar.ics"'},
    )


def _parse_ics_events(ics_text: str) -> List[Dict[str, Any]]:
    # Unfold RFC 5545 folded lines
    unfolded = re.sub(r"\r?\n[ \t]", "", ics_text or "")
    events: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, str]] = None
    for raw_line in unfolded.splitlines():
        line = raw_line.strip()
        if line == "BEGIN:VEVENT":
            cur = {}
            continue
        if line == "END:VEVENT":
            if cur and cur.get("SUMMARY") and cur.get("DTSTART"):
                events.append(cur)
            cur = None
            continue
        if cur is not None and ":" in line:
            key_part, val = line.split(":", 1)
            prop = key_part.split(";", 1)[0].upper()
            cur[prop] = val.replace("\\n", "\n").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")
    return events


def _parse_ics_dt(raw: str) -> Tuple[str, str, bool]:
    s = (raw or "").strip()
    m_date = re.match(r"^(\d{4})(\d{2})(\d{2})$", s)
    if m_date:
        return f"{m_date.group(1)}-{m_date.group(2)}-{m_date.group(3)}", "00:00", True
    m_dt = re.match(r"^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})", s)
    if m_dt:
        return f"{m_dt.group(1)}-{m_dt.group(2)}-{m_dt.group(3)}", f"{m_dt.group(4)}:{m_dt.group(5)}", False
    return "", "", False


@router.post("/api/calendar/import.ics")
async def import_calendar_ics(file: UploadFile = File(...)):
    raw_bytes = await file.read(_MAX_ICS_BYTES + 1)
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Empty ICS file")
    if len(raw_bytes) > _MAX_ICS_BYTES:
        raise HTTPException(status_code=413, detail="ICS file too large (max 2MB)")
    ics_text = raw_bytes.decode("utf-8", errors="replace")
    parsed_events = _parse_ics_events(ics_text)
    if not parsed_events:
        raise HTTPException(status_code=400, detail="No valid VEVENT entries found in ICS file")

    def _save_ics() -> int:
        conn = get_db_connection()
        try:
            cols = _get_calendar_event_cols(conn)
            has_ext = {"end_date", "rrule"}.issubset(cols)
            stmts: List[Tuple[str, Tuple[Any, ...]]] = []
            for idx, ev in enumerate(parsed_events[:500]):
                d_iso, st_t, is_all = _parse_ics_dt(ev.get("DTSTART", ""))
                if not d_iso:
                    continue
                ed_iso, en_t, _ = _parse_ics_dt(ev.get("DTEND", ""))
                if not ed_iso:
                    ed_iso = d_iso
                if is_all:
                    st_t, en_t = "00:00", "23:59"
                    try:
                        ed_dt = datetime.date.fromisoformat(ed_iso) - datetime.timedelta(days=1)
                        if ed_dt >= datetime.date.fromisoformat(d_iso):
                            ed_iso = ed_dt.isoformat()
                    except Exception:
                        pass
                elif not en_t or en_t <= st_t:
                    st_m = _parse_hhmm_to_min(st_t) or 540
                    en_t = _min_to_hhmm(st_m + 60)

                uid = (ev.get("UID") or f"{d_iso}-{st_t}-{idx}").strip()[:120]
                row_id = f"ics:{uid}"
                title = (ev.get("SUMMARY") or "Imported Event").strip()[:200]
                loc = (ev.get("LOCATION") or "").strip()[:200]
                desc = (ev.get("DESCRIPTION") or "").strip()[:1000]
                rrule = (ev.get("RRULE") or "").strip()[:200]

                if has_ext:
                    stmts.append((
                        """
                        INSERT INTO calendar_events (
                            id, google_event_id, date, end_date, start_time, end_time, all_day,
                            title, location, description, rrule, synced_to_google, updated_at
                        ) VALUES (?, '', ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, CURRENT_TIMESTAMP)
                        ON CONFLICT(id) DO UPDATE SET
                            date = excluded.date,
                            end_date = excluded.end_date,
                            start_time = excluded.start_time,
                            end_time = excluded.end_time,
                            all_day = excluded.all_day,
                            title = excluded.title,
                            location = excluded.location,
                            description = excluded.description,
                            rrule = excluded.rrule,
                            updated_at = CURRENT_TIMESTAMP
                        """,
                        (row_id, d_iso, ed_iso, st_t, en_t, 1 if is_all else 0, title, loc, desc, rrule),
                    ))
                else:
                    stmts.append((
                        """
                        INSERT INTO calendar_events (
                            id, google_event_id, date, start_time, end_time, all_day,
                            title, location, description, synced_to_google, updated_at
                        ) VALUES (?, '', ?, ?, ?, ?, ?, ?, ?, 0, CURRENT_TIMESTAMP)
                        ON CONFLICT(id) DO UPDATE SET
                            date = excluded.date,
                            start_time = excluded.start_time,
                            end_time = excluded.end_time,
                            all_day = excluded.all_day,
                            title = excluded.title,
                            location = excluded.location,
                            description = excluded.description,
                            updated_at = CURRENT_TIMESTAMP
                        """,
                        (row_id, d_iso, st_t, en_t, 1 if is_all else 0, title, loc, desc),
                    ))
            if stmts:
                from app.core.sync_helpers import exec_chunked_batch
                exec_chunked_batch(conn, stmts, chunk_size=75)
            return len(stmts)
        finally:
            conn.close()

    imported = await asyncio.to_thread(_save_ics)
    from app.main import sync_manager
    sync_manager.broadcast({"event": "data_changed", "tab": "calendar", "action": "import_ics", "timestamp": _get_vn_now().isoformat()})
    return {"status": "ok", "imported_count": imported}


@router.post("/api/calendar/quick-add")
async def quick_add_calendar_event(payload: CalendarQuickAdd):
    raw_txt = (payload.text or "").strip()
    if not raw_txt:
        raise HTTPException(status_code=400, detail="text is required")
    parsed = _parse_quick_add_vn(raw_txt, _get_vn_today())

    def _check_conflicts() -> List[Dict[str, Any]]:
        conn = get_db_connection()
        try:
            if parsed["all_day"]:
                return []
            return _find_time_conflicts_sync(conn, parsed["date"], parsed["start_time"], parsed["end_time"])
        finally:
            conn.close()

    conflicts = await asyncio.to_thread(_check_conflicts)
    if not payload.confirm:
        return {"status": "preview", "parsed": parsed, "conflicts": conflicts}

    create_res = await create_calendar_event(
        CalendarEventCreate(
            title=parsed["title"],
            date=parsed["date"],
            end_date=parsed["end_date"],
            start_time=parsed["start_time"],
            end_time=parsed["end_time"],
            all_day=parsed["all_day"],
            location=parsed["location"],
        )
    )
    return {"status": "ok", "parsed": parsed, **create_res}


@router.post("/api/calendar/auto-timeblock")
async def auto_timeblock_tasks(
    days_ahead: int = Query(3, ge=1, le=14),
    commit: bool = Query(False),
):
    def _run_plan() -> Dict[str, Any]:
        conn = get_db_connection()
        try:
            blocks: List[Dict[str, Any]] = []
            try:
                from app.ai.ai_tools import plan_task_time_blocks
                res = plan_task_time_blocks(conn, days_ahead=days_ahead)
                if isinstance(res, dict):
                    blocks = list(res.get("blocks") or [])
                elif isinstance(res, list):
                    blocks = list(res)
            except Exception:
                # Deterministic fallback: place top pending todos into today's free slots
                today = _get_vn_today()
                todos = conn.execute(
                    "SELECT id, title, priority FROM todos WHERE status != 'done' ORDER BY CASE priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1 ELSE 2 END, due_date ASC LIMIT 6"
                ).fetchall()
                slots = _compute_free_slots_sync(conn, today.isoformat(), min_minutes=45)
                for todo, sl in zip(todos, slots):
                    st_m = _parse_hhmm_to_min(sl["start_time"]) or 540
                    blocks.append({
                        "todo_id": todo["id"],
                        "title": f"Focus: {todo['title']}",
                        "date": today.isoformat(),
                        "start_time": sl["start_time"],
                        "end_time": _min_to_hhmm(min(_parse_hhmm_to_min(sl["end_time"]) or (st_m + 45), st_m + 45)),
                    })

            created_ids: List[str] = []
            if commit and blocks:
                stmts: List[Tuple[str, Tuple[Any, ...]]] = []
                for b in blocks:
                    eid = f"local:tb:{uuid.uuid4()}"
                    stmts.append((
                        """
                        INSERT INTO calendar_events (
                            id, google_event_id, date, start_time, end_time, all_day,
                            title, location, description, synced_to_google, updated_at
                        ) VALUES (?, '', ?, ?, ?, 0, ?, '', 'Auto time-block', 0, CURRENT_TIMESTAMP)
                        """,
                        (eid, str(b["date"])[:10], str(b["start_time"])[:5], str(b["end_time"])[:5], str(b["title"])[:200]),
                    ))
                    created_ids.append(eid)
                from app.core.sync_helpers import exec_chunked_batch
                exec_chunked_batch(conn, stmts, chunk_size=50)
            return {"blocks": blocks, "committed": bool(commit), "created_ids": created_ids}
        finally:
            conn.close()

    res = await asyncio.to_thread(_run_plan)
    if commit and res.get("created_ids"):
        from app.main import sync_manager
        sync_manager.broadcast({"event": "data_changed", "tab": "calendar", "action": "auto_timeblock", "timestamp": _get_vn_now().isoformat()})
    return {"status": "ok", **res}


@router.post("/api/calendar/study-plan")
async def generate_exam_study_plan(commit: bool = Query(False)):
    def _run_study() -> Dict[str, Any]:
        conn = get_db_connection()
        try:
            sessions: List[Dict[str, Any]] = []
            try:
                from app.ai.ai_tools import plan_exam_study_schedule
                res = plan_exam_study_schedule(conn)
                if isinstance(res, dict):
                    sessions = list(res.get("sessions") or res.get("plan") or [])
                elif isinstance(res, list):
                    sessions = list(res)
            except Exception:
                sessions = []

            created_ids: List[str] = []
            if commit and sessions:
                stmts: List[Tuple[str, Tuple[Any, ...]]] = []
                for s in sessions[:30]:
                    d_s = str(s.get("date") or "")[:10]
                    st_s = str(s.get("start_time") or "19:30")[:5]
                    en_s = str(s.get("end_time") or "21:00")[:5]
                    title = str(s.get("title") or s.get("topic") or "Ôn thi HUST")[:200]
                    if len(d_s) != 10:
                        continue
                    eid = f"local:study:{uuid.uuid4()}"
                    stmts.append((
                        """
                        INSERT INTO calendar_events (
                            id, google_event_id, date, start_time, end_time, all_day,
                            title, location, description, synced_to_google, updated_at
                        ) VALUES (?, '', ?, ?, ?, 0, ?, '', 'Exam Study Plan', 0, CURRENT_TIMESTAMP)
                        """,
                        (eid, d_s, st_s, en_s, title),
                    ))
                    created_ids.append(eid)
                if stmts:
                    from app.core.sync_helpers import exec_chunked_batch
                    exec_chunked_batch(conn, stmts, chunk_size=50)
            return {"sessions": sessions, "committed": bool(commit), "created_ids": created_ids}
        finally:
            conn.close()

    res = await asyncio.to_thread(_run_study)
    if commit and res.get("created_ids"):
        from app.main import sync_manager
        sync_manager.broadcast({"event": "data_changed", "tab": "calendar", "action": "study_plan", "timestamp": _get_vn_now().isoformat()})
    return {"status": "ok", **res}


@router.post("/api/calendar/import-schedule")
async def import_schedule_to_calendar(
    file: Optional[UploadFile] = File(None),
    text: str = Form(""),
):
    raw_text = (text or "").strip()
    if file is not None:
        raw_bytes = await file.read(_MAX_SCHED_BYTES + 1)
        if len(raw_bytes) > _MAX_SCHED_BYTES:
            raise HTTPException(status_code=413, detail="Schedule file too large (max 5MB)")
        fname = (file.filename or "").lower()
        if fname.endswith(".ics"):
            parsed_ics = _parse_ics_events(raw_bytes.decode("utf-8", errors="replace"))
            if parsed_ics:
                # Re-use ICS import flow
                await file.seek(0)
                return await import_calendar_ics(file)
        if not raw_text:
            raw_text = raw_bytes.decode("utf-8", errors="replace").strip()

    if not raw_text:
        raise HTTPException(status_code=400, detail="Provide text or a schedule file")

    today = _get_vn_today()
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()][:100]
    extracted = [_parse_quick_add_vn(ln, today) for ln in lines]

    def _save_extracted() -> int:
        conn = get_db_connection()
        try:
            stmts: List[Tuple[str, Tuple[Any, ...]]] = []
            for item in extracted:
                eid = f"local:sched:{uuid.uuid4()}"
                stmts.append((
                    """
                    INSERT INTO calendar_events (
                        id, google_event_id, date, start_time, end_time, all_day,
                        title, location, description, synced_to_google, updated_at
                    ) VALUES (?, '', ?, ?, ?, ?, ?, ?, 'Imported schedule', 0, CURRENT_TIMESTAMP)
                    """,
                    (
                        eid,
                        item["date"],
                        item["start_time"],
                        item["end_time"],
                        1 if item["all_day"] else 0,
                        item["title"][:200],
                        item["location"][:200],
                    ),
                ))
            if stmts:
                from app.core.sync_helpers import exec_chunked_batch
                exec_chunked_batch(conn, stmts, chunk_size=50)
            return len(stmts)
        finally:
            conn.close()

    cnt = await asyncio.to_thread(_save_extracted)
    from app.main import sync_manager
    sync_manager.broadcast({"event": "data_changed", "tab": "calendar", "action": "import_schedule", "timestamp": _get_vn_now().isoformat()})
    return {"status": "ok", "imported_count": cnt, "items": extracted}


@router.post("/api/calendar/sync")
async def trigger_calendar_sync(month: Optional[str] = Query(None)):
    months = [month.strip()] if (month and month.strip()) else None
    res = await sync_google_calendar_to_turso(months)
    from app.main import sync_manager
    sync_manager.broadcast({
        "event": "data_changed",
        "tab": "calendar",
        "action": "sync",
        "timestamp": _get_vn_now().isoformat(),
    })
    return res


@router.post("/api/calendar/events/batch-move")
async def batch_move_calendar_events(payload: CalendarBatchMove):
    if not payload.event_ids:
        raise HTTPException(status_code=400, detail="event_ids is required")
    delta_d = int(payload.delta_days or 0)
    delta_m = int(payload.delta_minutes or 0)
    if delta_d == 0 and delta_m == 0:
        return {"status": "ok", "moved_count": 0}

    def _run_batch_move() -> int:
        conn = get_db_connection()
        try:
            cols = _get_calendar_event_cols(conn)
            has_end = "end_date" in cols
            moved = 0
            for eid in payload.event_ids[:200]:
                row = conn.execute("SELECT * FROM calendar_events WHERE id = ?", (eid,)).fetchone()
                if not row:
                    continue
                rd = dict(row)
                try:
                    d_obj = datetime.date.fromisoformat(str(rd["date"])[:10]) + datetime.timedelta(days=delta_d)
                except Exception:
                    continue
                new_date = d_obj.isoformat()
                new_end_date = new_date
                if has_end and rd.get("end_date"):
                    try:
                        ed_obj = datetime.date.fromisoformat(str(rd["end_date"])[:10]) + datetime.timedelta(days=delta_d)
                        new_end_date = ed_obj.isoformat()
                    except Exception:
                        new_end_date = new_date

                new_st = str(rd.get("start_time") or "09:00")[:5]
                new_en = str(rd.get("end_time") or "10:00")[:5]
                if not rd.get("all_day") and delta_m != 0:
                    st_m = _parse_hhmm_to_min(new_st)
                    en_m = _parse_hhmm_to_min(new_en)
                    if st_m is not None and en_m is not None:
                        dur = max(15, en_m - st_m)
                        new_st_m = max(0, min(23 * 60 + 45, st_m + delta_m))
                        new_st = _min_to_hhmm(new_st_m)
                        new_en = _min_to_hhmm(min(23 * 60 + 59, new_st_m + dur))

                if has_end:
                    conn.execute(
                        "UPDATE calendar_events SET date = ?, end_date = ?, start_time = ?, end_time = ?, synced_to_google = 0, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (new_date, new_end_date, new_st, new_en, eid),
                    )
                else:
                    conn.execute(
                        "UPDATE calendar_events SET date = ?, start_time = ?, end_time = ?, synced_to_google = 0, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (new_date, new_st, new_en, eid),
                    )
                moved += 1
            conn.commit()
            return moved
        finally:
            conn.close()

    moved = await asyncio.to_thread(_run_batch_move)
    from app.main import sync_manager
    sync_manager.broadcast({"event": "data_changed", "tab": "calendar", "action": "batch_move", "timestamp": _get_vn_now().isoformat()})
    return {"status": "ok", "moved_count": moved}


@router.patch("/api/calendar/events/{event_id:path}/move")
async def move_calendar_event(event_id: str, payload: CalendarEventMove):
    date_str = (payload.date or "").strip()[:10]
    try:
        datetime.date.fromisoformat(date_str)
    except Exception:
        raise HTTPException(status_code=400, detail="Valid date (YYYY-MM-DD) required")

    end_date_str = (payload.end_date or date_str).strip()[:10]
    try:
        if datetime.date.fromisoformat(end_date_str) < datetime.date.fromisoformat(date_str):
            raise HTTPException(status_code=400, detail="end_date must be on or after date")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=400, detail="Valid end_date (YYYY-MM-DD) required")

    def _move_local():
        conn = get_db_connection()
        try:
            row = conn.execute("SELECT * FROM calendar_events WHERE id = ?", (event_id,)).fetchone()
            if not row:
                return None
            rd = dict(row)
            new_all_day = (1 if payload.all_day else 0) if payload.all_day is not None else int(rd.get("all_day") or 0)
            st_eff = "00:00" if new_all_day else (payload.start_time or str(rd.get("start_time") or "09:00")).strip()[:5]
            en_eff = "23:59" if new_all_day else (payload.end_time or str(rd.get("end_time") or "10:00")).strip()[:5]
            if not new_all_day:
                if not _HHMM_RE.match(st_eff) or not _HHMM_RE.match(en_eff) or en_eff <= st_eff:
                    raise HTTPException(status_code=400, detail="Valid start_time < end_time required")
            cols = _get_calendar_event_cols(conn)
            if "end_date" in cols:
                conn.execute(
                    "UPDATE calendar_events SET date = ?, end_date = ?, start_time = ?, end_time = ?, all_day = ?, synced_to_google = 0, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (date_str, end_date_str, st_eff, en_eff, new_all_day, event_id),
                )
            else:
                conn.execute(
                    "UPDATE calendar_events SET date = ?, start_time = ?, end_time = ?, all_day = ?, synced_to_google = 0, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (date_str, st_eff, en_eff, new_all_day, event_id),
                )
            conn.commit()
            conflicts = [] if new_all_day else _find_time_conflicts_sync(conn, date_str, st_eff, en_eff, exclude_id=event_id)
            return str(rd.get("google_event_id") or ""), str(rd.get("title") or ""), str(rd.get("location") or ""), str(rd.get("description") or ""), st_eff, en_eff, conflicts
        finally:
            conn.close()

    res_mv = await asyncio.to_thread(_move_local)
    if res_mv is None:
        raise HTTPException(status_code=404, detail="Calendar event not found")
    gid, title, loc, desc, st_eff, en_eff, conflicts = res_mv

    google_synced = False
    if gid:
        from app.ai.telegram_bot import _call_gworkspace, _get_gworkspace_config
        gw_url, _ = _get_gworkspace_config()
        if gw_url:
            try:
                res = await _call_gworkspace({
                    "action": "calendar_update",
                    "event_id": gid,
                    "title": title,
                    "start": f"{date_str}T{st_eff}:00+07:00",
                    "end": f"{end_date_str}T{en_eff}:00+07:00",
                    "location": loc,
                    "description": desc,
                })
                if isinstance(res, dict) and res.get("ok"):
                    google_synced = True
                    def _mark_synced():
                        c2 = get_db_connection()
                        try:
                            c2.execute("UPDATE calendar_events SET synced_to_google = 1 WHERE id = ?", (event_id,))
                            c2.commit()
                        finally:
                            c2.close()
                    await asyncio.to_thread(_mark_synced)
            except Exception:
                pass

    from app.main import sync_manager
    sync_manager.broadcast({"event": "data_changed", "tab": "calendar", "action": "move", "timestamp": _get_vn_now().isoformat()})
    return {"status": "success", "id": event_id, "date": date_str, "end_date": end_date_str, "start_time": st_eff, "end_time": en_eff, "synced_to_google": google_synced, "conflicts": conflicts}


@router.post("/api/calendar/events/{event_id:path}/restore")
async def restore_calendar_event(event_id: str):
    def _restore_local() -> bool:
        conn = get_db_connection()
        try:
            cols = _get_calendar_event_cols(conn)
            if "deleted_at" not in cols:
                return False
            row = conn.execute("SELECT id, google_event_id FROM calendar_events WHERE id = ?", (event_id,)).fetchone()
            if not row:
                return False
            conn.execute(
                "UPDATE calendar_events SET deleted_at = NULL, synced_to_google = 0, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (event_id,),
            )
            if row["google_event_id"]:
                conn.execute(
                    "DELETE FROM deleted_records WHERE table_name = 'calendar_events' AND record_uid = ?",
                    (str(row["google_event_id"]),),
                )
            conn.commit()
            return True
        finally:
            conn.close()

    ok = await asyncio.to_thread(_restore_local)
    if not ok:
        raise HTTPException(status_code=404, detail="Deleted calendar event not found")
    from app.main import sync_manager
    sync_manager.broadcast({"event": "data_changed", "tab": "calendar", "action": "restore", "timestamp": _get_vn_now().isoformat()})
    return {"status": "success", "id": event_id, "restored": True}


@router.post("/api/calendar/events/{event_id:path}/reflect")
async def reflect_calendar_event(event_id: str, payload: CalendarReflectPayload):
    note = (payload.note or "").strip()
    if not note:
        raise HTTPException(status_code=400, detail="Reflection note is required")
    todo_title = (payload.create_todo_title or "").strip()

    def _save_reflection() -> Dict[str, Any]:
        conn = get_db_connection()
        try:
            try:
                from app.ai.daily_journal import record_event_reflection
                return dict(record_event_reflection(conn, event_id, note, create_todo_title=todo_title))
            except Exception:
                pass
            ev = conn.execute("SELECT title, date FROM calendar_events WHERE id = ?", (event_id,)).fetchone()
            ev_title = str(ev["title"]) if ev else event_id
            now_vn = _get_vn_now()
            d_iso = now_vn.date().isoformat()
            t_hhmm = now_vn.strftime("%H:%M")
            content = f"[Sau sự kiện: {ev_title}] {note}"
            conn.execute(
                "INSERT INTO daily_activity_logs (date, time, content, source) VALUES (?, ?, ?, 'calendar_reflect')",
                (d_iso, t_hhmm, content),
            )
            todo_id = None
            if todo_title:
                cur = conn.cursor()
                cur.execute(
                    "INSERT INTO todos (title, due_date, priority, status, category) VALUES (?, ?, 'normal', 'pending', 'Follow-up')",
                    (todo_title, d_iso),
                )
                todo_id = cur.lastrowid
            conn.commit()
            return {"status": "ok", "event_id": event_id, "date": d_iso, "content": content, "todo_id": todo_id}
        finally:
            conn.close()

    res = await asyncio.to_thread(_save_reflection)
    from app.main import sync_manager
    sync_manager.broadcast({"event": "data_changed", "tab": "journal", "action": "calendar_reflect", "timestamp": _get_vn_now().isoformat()})
    return res


@router.post("/api/calendar/events")
async def create_calendar_event(payload: CalendarEventCreate):
    title = (payload.title or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="Title and valid date (YYYY-MM-DD) are required")
    date_str, st, en = _validate_date_and_times(payload.date, payload.start_time, payload.end_time, all_day=bool(payload.all_day))
    end_date_str = (payload.end_date or date_str).strip()[:10]
    try:
        if datetime.date.fromisoformat(end_date_str) < datetime.date.fromisoformat(date_str):
            raise HTTPException(status_code=400, detail="end_date must be on or after date")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid end_date; expected YYYY-MM-DD")

    is_all_day = 1 if payload.all_day else 0
    if is_all_day:
        st, en = "00:00", "23:59"
    loc = (payload.location or "").strip()
    desc = (payload.description or "").strip()
    ext_vals = {
        "end_date": end_date_str,
        "rrule": (payload.rrule or "").strip(),
        "recurrence_until": (payload.recurrence_until or "").strip()[:10],
        "exdates": (payload.exdates or "").strip(),
        "color": (payload.color or "").strip()[:32],
        "reminders_json": (payload.reminders_json or "").strip(),
        "attendees_json": (payload.attendees_json or "").strip(),
        "meeting_url": (payload.meeting_url or "").strip()[:500],
        "timezone": (payload.timezone or "Asia/Ho_Chi_Minh").strip() or "Asia/Ho_Chi_Minh",
        "series_id": (payload.series_id or "").strip()[:120],
    }

    local_id = f"local:{uuid.uuid4()}"

    def _insert_local() -> List[Dict[str, Any]]:
        conn = get_db_connection()
        try:
            cols = _get_calendar_event_cols(conn)
            base_cols = ["id", "google_event_id", "date", "start_time", "end_time", "all_day", "title", "location", "description", "synced_to_google"]
            base_vals: List[Any] = [local_id, "", date_str, st, en, is_all_day, title, loc, desc, 0]
            for k, v in ext_vals.items():
                if k in cols:
                    base_cols.append(k)
                    base_vals.append(v)
            placeholders = ", ".join("?" for _ in base_cols)
            conn.execute(
                f"INSERT INTO calendar_events ({', '.join(base_cols)}, updated_at) VALUES ({placeholders}, CURRENT_TIMESTAMP)",
                tuple(base_vals),
            )
            conn.commit()
            if is_all_day:
                return []
            return _find_time_conflicts_sync(conn, date_str, st, en, exclude_id=local_id)
        finally:
            conn.close()

    conflicts = await asyncio.to_thread(_insert_local)

    synced = False
    google_id = ""
    from app.ai.telegram_bot import _call_gworkspace, _get_gworkspace_config
    gw_url, _ = _get_gworkspace_config()
    if gw_url:
        gw_payload: Dict[str, Any] = {
            "action": "calendar_create",
            "title": title,
            "start": f"{date_str}T{st}:00+07:00",
            "end": f"{end_date_str}T{en}:00+07:00",
            "location": loc,
            "description": desc,
            "timezone": ext_vals["timezone"],
        }
        for k in ("color", "reminders_json", "attendees_json", "meeting_url", "rrule"):
            if ext_vals[k]:
                gw_payload[k] = ext_vals[k]
        res = await _call_gworkspace(gw_payload)
        if res.get("ok"):
            ev = res.get("event") or {}
            google_id = str(ev.get("id") or "")
            synced = True

            def _mark_created_synced() -> None:
                conn = get_db_connection()
                try:
                    conn.execute(
                        "UPDATE calendar_events SET google_event_id = ?, synced_to_google = 1, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (google_id, local_id),
                    )
                    conn.commit()
                finally:
                    conn.close()

            await asyncio.to_thread(_mark_created_synced)

    from app.main import sync_manager
    sync_manager.broadcast({
        "event": "data_changed",
        "tab": "calendar",
        "action": "create",
        "timestamp": _get_vn_now().isoformat(),
    })

    return {
        "status": "success",
        "id": local_id,
        "google_event_id": google_id,
        "synced_to_google": synced,
        "conflicts": conflicts,
    }


@router.put("/api/calendar/events/{event_id:path}")
async def update_calendar_event(event_id: str, payload: CalendarEventCreate):
    title = (payload.title or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="Title and valid date (YYYY-MM-DD) are required")
    date_str, st, en = _validate_date_and_times(payload.date, payload.start_time, payload.end_time, all_day=bool(payload.all_day))
    end_date_str = (payload.end_date or date_str).strip()[:10]
    try:
        if datetime.date.fromisoformat(end_date_str) < datetime.date.fromisoformat(date_str):
            raise HTTPException(status_code=400, detail="end_date must be on or after date")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid end_date; expected YYYY-MM-DD")

    loc = (payload.location or "").strip()
    desc = (payload.description or "").strip()
    ext_vals = {
        "end_date": end_date_str,
        "rrule": (payload.rrule or "").strip(),
        "recurrence_until": (payload.recurrence_until or "").strip()[:10],
        "exdates": (payload.exdates or "").strip(),
        "color": (payload.color or "").strip()[:32],
        "reminders_json": (payload.reminders_json or "").strip(),
        "attendees_json": (payload.attendees_json or "").strip(),
        "meeting_url": (payload.meeting_url or "").strip()[:500],
        "timezone": (payload.timezone or "Asia/Ho_Chi_Minh").strip() or "Asia/Ho_Chi_Minh",
        "series_id": (payload.series_id or "").strip()[:120],
    }

    def _update_local():
        conn = get_db_connection()
        try:
            row = conn.execute("SELECT google_event_id, all_day FROM calendar_events WHERE id = ?", (event_id,)).fetchone()
            if not row:
                return None
            gid = str(row["google_event_id"] or "")
            new_all_day = (1 if payload.all_day else 0) if payload.all_day is not None else int(row["all_day"] or 0)
            st_eff, en_eff = ("00:00", "23:59") if new_all_day else (st, en)
            cols = _get_calendar_event_cols(conn)
            set_parts = ["date = ?", "start_time = ?", "end_time = ?", "all_day = ?", "title = ?", "location = ?", "description = ?"]
            params: List[Any] = [date_str, st_eff, en_eff, new_all_day, title, loc, desc]
            for k, v in ext_vals.items():
                if k in cols:
                    set_parts.append(f"{k} = ?")
                    params.append(v)
            set_parts.append("updated_at = CURRENT_TIMESTAMP")
            params.append(event_id)
            conn.execute(f"UPDATE calendar_events SET {', '.join(set_parts)} WHERE id = ?", tuple(params))
            conn.commit()
            conflicts = [] if new_all_day else _find_time_conflicts_sync(conn, date_str, st_eff, en_eff, exclude_id=event_id)
            return gid, st_eff, en_eff, conflicts
        finally:
            conn.close()

    res_upd = await asyncio.to_thread(_update_local)
    if res_upd is None:
        raise HTTPException(status_code=404, detail="Calendar event not found")
    gid, st_eff, en_eff, conflicts = res_upd

    google_synced = False
    if gid:
        from app.ai.telegram_bot import _call_gworkspace, _get_gworkspace_config
        gw_url, _ = _get_gworkspace_config()
        if gw_url:
            try:
                gw_payload: Dict[str, Any] = {
                    "action": "calendar_update",
                    "event_id": gid,
                    "title": title,
                    "start": f"{date_str}T{st_eff}:00+07:00",
                    "end": f"{end_date_str}T{en_eff}:00+07:00",
                    "location": loc,
                    "description": desc,
                    "timezone": ext_vals["timezone"],
                }
                for k in ("color", "reminders_json", "attendees_json", "meeting_url", "rrule"):
                    if ext_vals[k]:
                        gw_payload[k] = ext_vals[k]
                res = await _call_gworkspace(gw_payload)
                if isinstance(res, dict) and res.get("ok"):
                    google_synced = True
                else:
                    err_msg = res.get("error") if isinstance(res, dict) else str(res)
                    logger.warning(f"[Calendar] Google Calendar update failed for {event_id} (gid={gid}): {err_msg}")
            except Exception as exc:
                logger.warning(f"[Calendar] Google Calendar update exception for {event_id} (gid={gid}): {exc}")

    if gid and not google_synced:
        def _mark_update_dirty() -> None:
            conn = get_db_connection()
            try:
                conn.execute(
                    "UPDATE calendar_events SET synced_to_google = 0, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (event_id,),
                )
                conn.commit()
            finally:
                conn.close()

        await asyncio.to_thread(_mark_update_dirty)

    from app.main import sync_manager
    sync_manager.broadcast({
        "event": "data_changed",
        "tab": "calendar",
        "action": "update",
        "timestamp": _get_vn_now().isoformat(),
    })
    return {"status": "success", "id": event_id, "synced_to_google": google_synced, "conflicts": conflicts}


@router.delete("/api/calendar/events/{event_id:path}")
async def delete_calendar_event(event_id: str, permanent: bool = Query(False)):
    def _delete_local():
        conn = get_db_connection()
        try:
            row = conn.execute("SELECT google_event_id FROM calendar_events WHERE id = ?", (event_id,)).fetchone()
            if not row:
                return None
            gid = str(row["google_event_id"] or "")
            cols = _get_calendar_event_cols(conn)
            if not permanent and "deleted_at" in cols:
                conn.execute(
                    "UPDATE calendar_events SET deleted_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (event_id,),
                )
                soft_deleted = True
            else:
                conn.execute("DELETE FROM calendar_events WHERE id = ?", (event_id,))
                soft_deleted = False
            conn.commit()
            return gid, soft_deleted
        finally:
            conn.close()

    res_del = await asyncio.to_thread(_delete_local)
    if res_del is None:
        raise HTTPException(status_code=404, detail="Calendar event not found")
    gid, soft_deleted = res_del
    google_deleted = False
    if gid:
        from app.ai.telegram_bot import _call_gworkspace, _get_gworkspace_config
        gw_url, _ = _get_gworkspace_config()
        if gw_url:
            try:
                res = await _call_gworkspace({"action": "calendar_delete", "event_id": gid})
                if isinstance(res, dict) and res.get("ok"):
                    google_deleted = True
                else:
                    err_msg = res.get("error") if isinstance(res, dict) else str(res)
                    logger.warning(f"[Calendar] Google Calendar delete failed for {event_id} (gid={gid}): {err_msg}")
            except Exception as exc:
                logger.warning(f"[Calendar] Google Calendar delete exception for {event_id} (gid={gid}): {exc}")

    if gid and not google_deleted:
        def _record_pending_delete() -> None:
            conn = get_db_connection()
            try:
                conn.execute(
                    "INSERT OR REPLACE INTO deleted_records (table_name, record_uid, deleted_at) VALUES ('calendar_events', ?, CURRENT_TIMESTAMP)",
                    (gid,),
                )
                conn.commit()
            except Exception:
                pass
            finally:
                conn.close()

        await asyncio.to_thread(_record_pending_delete)

    from app.main import sync_manager
    sync_manager.broadcast({
        "event": "data_changed",
        "tab": "calendar",
        "action": "delete",
        "timestamp": _get_vn_now().isoformat(),
    })
    return {"status": "success", "google_deleted": google_deleted, "soft_deleted": soft_deleted}
