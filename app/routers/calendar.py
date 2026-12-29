import asyncio
import calendar
from collections import OrderedDict
import datetime
import logging
import re
import time
import uuid
import weakref
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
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
    start_time: str = "09:00"
    end_time: str = "10:00"
    all_day: Optional[bool] = None
    location: str = ""
    description: str = ""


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

    def _read_month_rows():
        conn = get_db_connection()
        try:
            stmts = [
                ("SELECT * FROM calendar_events WHERE date LIKE ? ORDER BY date ASC, start_time ASC", (f"{month_iso}-%",)),
                ("SELECT id, title, due_date, priority, status, category FROM todos WHERE due_date LIKE ? ORDER BY due_date ASC", (f"{month_iso}-%",)),
                ("SELECT id, name, amount, billing_cycle, end_date FROM subscriptions WHERE status = 'active' AND end_date LIKE ? ORDER BY end_date ASC", (f"{month_iso}-%",)),
            ]
            if hasattr(conn, "execute_batch_results"):
                return conn.execute_batch_results(stmts)
            c = conn.cursor()
            return [c.execute(s, p).fetchall() for s, p in stmts]
        finally:
            conn.close()

    cal_rows, todo_rows, sub_rows = await asyncio.to_thread(_read_month_rows)

    events: List[Dict[str, Any]] = []
    for r in cal_rows:
        all_day = bool(r["all_day"])
        st_t = str(r["start_time"] or "").strip()
        en_t = str(r["end_time"] or "").strip()
        time_txt = "All day" if all_day else (f"{st_t} - {en_t}" if st_t and en_t else (st_t or "All day"))
        events.append({
            "id": r["id"],
            "date": str(r["date"] or "")[:10],
            "time": time_txt,
            "title": r["title"],
            "source": "gcal",
            "subtitle": str(r["description"] or "").strip(),
            "location": str(r["location"] or "").strip(),
            "status": "synced" if r["synced_to_google"] else "pending_sync",
            "synced_to_google": bool(r["synced_to_google"]),
        })

    for r in todo_rows:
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

    for r in sub_rows:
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

    # 4. Family Birthdays from Notes/Memory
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
        "last_sync": last_sync,
        "events": events,
        "holidays": _get_holidays_for_month(year, month_num),
        "counts": counts,
    }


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


@router.post("/api/calendar/events")
async def create_calendar_event(payload: CalendarEventCreate):
    title = (payload.title or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="Title and valid date (YYYY-MM-DD) are required")
    date_str, st, en = _validate_date_and_times(payload.date, payload.start_time, payload.end_time, all_day=bool(payload.all_day))
    is_all_day = 1 if payload.all_day else 0
    if is_all_day:
        st, en = "00:00", "23:59"
    loc = (payload.location or "").strip()
    desc = (payload.description or "").strip()

    local_id = f"local:{uuid.uuid4()}"

    def _insert_local() -> None:
        conn = get_db_connection()
        try:
            conn.execute(
                """
                INSERT INTO calendar_events (
                    id, google_event_id, date, start_time, end_time, all_day,
                    title, location, description, synced_to_google, updated_at
                ) VALUES (?, '', ?, ?, ?, ?, ?, ?, ?, 0, CURRENT_TIMESTAMP)
                """,
                (local_id, date_str, st, en, is_all_day, title, loc, desc),
            )
            conn.commit()
        finally:
            conn.close()

    await asyncio.to_thread(_insert_local)

    synced = False
    google_id = ""
    from app.ai.telegram_bot import _call_gworkspace, _get_gworkspace_config
    gw_url, _ = _get_gworkspace_config()
    if gw_url:
        res = await _call_gworkspace({
            "action": "calendar_create",
            "title": title,
            "start": f"{date_str}T{st}:00+07:00",
            "end": f"{date_str}T{en}:00+07:00",
            "location": loc,
            "description": desc,
        })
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

    return {"status": "success", "id": local_id, "google_event_id": google_id, "synced_to_google": synced}


@router.put("/api/calendar/events/{event_id:path}")
async def update_calendar_event(event_id: str, payload: CalendarEventCreate):
    title = (payload.title or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="Title and valid date (YYYY-MM-DD) are required")
    date_str, st, en = _validate_date_and_times(payload.date, payload.start_time, payload.end_time, all_day=bool(payload.all_day))
    loc = (payload.location or "").strip()
    desc = (payload.description or "").strip()

    def _update_local():
        conn = get_db_connection()
        try:
            row = conn.execute("SELECT google_event_id, all_day FROM calendar_events WHERE id = ?", (event_id,)).fetchone()
            if not row:
                return None
            gid = str(row["google_event_id"] or "")
            new_all_day = (1 if payload.all_day else 0) if payload.all_day is not None else int(row["all_day"] or 0)
            st_eff, en_eff = ("00:00", "23:59") if new_all_day else (st, en)
            conn.execute(
                """
                UPDATE calendar_events
                SET date = ?, start_time = ?, end_time = ?, all_day = ?, title = ?, location = ?, description = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (date_str, st_eff, en_eff, new_all_day, title, loc, desc, event_id),
            )
            conn.commit()
            return gid, st_eff, en_eff
        finally:
            conn.close()

    res_upd = await asyncio.to_thread(_update_local)
    if res_upd is None:
        raise HTTPException(status_code=404, detail="Calendar event not found")
    gid, st_eff, en_eff = res_upd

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
                    "end": f"{date_str}T{en_eff}:00+07:00",
                    "location": loc,
                    "description": desc,
                })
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
    return {"status": "success", "id": event_id, "synced_to_google": google_synced}


@router.delete("/api/calendar/events/{event_id:path}")
async def delete_calendar_event(event_id: str):
    def _delete_local():
        conn = get_db_connection()
        try:
            row = conn.execute("SELECT google_event_id FROM calendar_events WHERE id = ?", (event_id,)).fetchone()
            if not row:
                return None
            gid = str(row["google_event_id"] or "")
            conn.execute("DELETE FROM calendar_events WHERE id = ?", (event_id,))
            conn.commit()
            return gid
        finally:
            conn.close()

    gid = await asyncio.to_thread(_delete_local)
    if gid is None:
        raise HTTPException(status_code=404, detail="Calendar event not found")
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
    return {"status": "success", "google_deleted": google_deleted}
