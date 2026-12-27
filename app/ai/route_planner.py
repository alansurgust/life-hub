import datetime
import json
import logging
import math
import os
import re
import secrets
import threading
import time
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import quote_plus

import httpx

from app.core.bounded_state import bounded_set
from app.database import get_db_connection
from app.routers.location import VN_TZ, _ensure_default_places, _haversine_m

logger = logging.getLogger("life_hub.route_planner")

_ROUTE_LOCK = threading.Lock()
_PENDING_ROUTE_QUERIES: Dict[str, Dict[str, Any]] = {}
_LAST_ROUTE_TOKEN_BY_CHAT: Dict[str, str] = {}
PENDING_TTL_SEC = 600.0
_LAST_ROUTE_DB_SWEEP_AT = 0.0
_ROUTE_HTTP_CLIENT: Optional[httpx.Client] = None


def _get_route_http_client() -> httpx.Client:
    global _ROUTE_HTTP_CLIENT
    with _ROUTE_LOCK:
        if _ROUTE_HTTP_CLIENT is None or _ROUTE_HTTP_CLIENT.is_closed:
            _ROUTE_HTTP_CLIENT = httpx.Client(
                timeout=httpx.Timeout(12.0, connect=5.0),
                limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
                headers={"User-Agent": "LifeHubOS/3.6 (route planner)"},
            )
        return _ROUTE_HTTP_CLIENT

MODE_LABELS: Dict[str, str] = {
    "bus": "Xe buýt",
    "car": "Ô tô",
    "motorbike": "Xe máy",
}


def _cleanup_expired_pending() -> None:
    now_m = time.monotonic()
    now_e = time.time()
    with _ROUTE_LOCK:
        expired = [
            k
            for k, v in _PENDING_ROUTE_QUERIES.items()
            if (now_m - float(v.get("created_at") or 0)) > PENDING_TTL_SEC
            or (v.get("expires_at") is not None and float(v["expires_at"]) < now_e)
        ]
        for k in expired:
            _PENDING_ROUTE_QUERIES.pop(k, None)
        while len(_PENDING_ROUTE_QUERIES) > 100:
            _PENDING_ROUTE_QUERIES.pop(next(iter(_PENDING_ROUTE_QUERIES)), None)


def _persist_pending_route(token: str, chat_id: str, entry: Dict[str, Any]) -> None:
    """Persist pending route query to Turso/SQLite pending_actions table (best-effort)."""
    global _LAST_ROUTE_DB_SWEEP_AT
    try:
        payload = {
            "chat_id": str(chat_id),
            "origin": entry.get("origin"),
            "dest": entry.get("dest"),
            "mode": entry.get("mode"),
            "mode_label": entry.get("mode_label"),
        }
        now_e = time.time()
        expires_at = float(entry.get("expires_at") or (now_e + PENDING_TTL_SEC))
        do_sweep = (now_e - _LAST_ROUTE_DB_SWEEP_AT) >= 300.0
        if do_sweep:
            _LAST_ROUTE_DB_SWEEP_AT = now_e
        conn = get_db_connection()
        try:
            conn.execute(
                """
                INSERT INTO pending_actions (token, kind, chat_id, payload_json, expires_at)
                VALUES (?, 'route_query', ?, ?, ?)
                ON CONFLICT(token) DO UPDATE SET
                    chat_id = excluded.chat_id,
                    payload_json = excluded.payload_json,
                    expires_at = excluded.expires_at
                """,
                (token, str(chat_id), json.dumps(payload, ensure_ascii=False), expires_at),
            )
            if do_sweep:
                conn.execute("DELETE FROM pending_actions WHERE expires_at < ?", (now_e,))
            conn.commit()
        finally:
            conn.close()
    except Exception as e:
        logger.debug(f"[RoutePlanner] pending_actions persist skipped: {e}")


def _load_pending_route_from_db(token: str) -> Optional[Dict[str, Any]]:
    """Load a non-expired pending route query from pending_actions table (best-effort)."""
    if not token:
        return None
    try:
        now_e = time.time()
        conn = get_db_connection()
        try:
            row = conn.execute(
                "SELECT chat_id, payload_json, expires_at FROM pending_actions WHERE token = ? AND kind = 'route_query'",
                (token,),
            ).fetchone()
            if not row:
                return None
            exp = float(row["expires_at"] or 0)
            if exp < now_e:
                conn.execute("DELETE FROM pending_actions WHERE token = ? AND kind = 'route_query'", (token,))
                conn.commit()
                return None
            data = json.loads(str(row["payload_json"] or "{}"))
            if not isinstance(data, dict) or not data.get("origin") or not data.get("dest"):
                return None
            data["chat_id"] = str(data.get("chat_id") or row["chat_id"])
            data["created_at"] = time.monotonic()
            data["expires_at"] = exp
            return data
        finally:
            conn.close()
    except Exception as e:
        logger.debug(f"[RoutePlanner] pending_actions load skipped: {e}")
        return None


def _load_latest_pending_route_for_chat_from_db(chat_id: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Load the latest non-expired pending route query for a chat from pending_actions (best-effort)."""
    try:
        now_e = time.time()
        conn = get_db_connection()
        try:
            row = conn.execute(
                """
                SELECT token, chat_id, payload_json, expires_at
                FROM pending_actions
                WHERE chat_id = ? AND kind = 'route_query' AND expires_at >= ?
                ORDER BY created_at DESC, expires_at DESC
                LIMIT 1
                """,
                (str(chat_id), now_e),
            ).fetchone()
            if not row:
                return None
            tok = str(row["token"])
            data = json.loads(str(row["payload_json"] or "{}"))
            if not isinstance(data, dict) or not data.get("origin") or not data.get("dest"):
                return None
            data["chat_id"] = str(data.get("chat_id") or row["chat_id"])
            data["created_at"] = time.monotonic()
            data["expires_at"] = float(row["expires_at"] or (now_e + PENDING_TTL_SEC))
            return tok, data
        finally:
            conn.close()
    except Exception as e:
        logger.debug(f"[RoutePlanner] pending_actions chat load skipped: {e}")
        return None


def _delete_pending_route_from_db(token: str) -> None:
    """Remove a pending route query from pending_actions table (best-effort)."""
    if not token:
        return
    try:
        conn = get_db_connection()
        try:
            conn.execute("DELETE FROM pending_actions WHERE token = ? AND kind = 'route_query'", (token,))
            conn.commit()
        finally:
            conn.close()
    except Exception as e:
        logger.debug(f"[RoutePlanner] pending_actions delete skipped: {e}")


_CURATED_HUB_ALIASES: Dict[str, Tuple[str, ...]] = {
    "ocean_park": (
        "ocean park", "vinhomes ocean", "vinhomes gia lâm", "trâu quỳ", "trau quy",
        "gia lâm", "gia lam", "đa tốn", "da ton", "kiêu kỵ", "kieu ky",
    ),
    "hust": (
        "hust", "bách khoa", "bach khoa", "đại cồ việt", "dai co viet",
        "trần đại nghĩa", "tran dai nghia", "tạ quang bửu", "ta quang buu",
        "giải phóng", "giai phong", "bạch mai", "bach mai", "hai bà trưng", "hai ba trung",
    ),
    "ho_guom": (
        "hồ gươm", "ho guom", "bờ hồ", "bo ho", "hoàn kiếm", "hoan kiem",
        "tràng tiền", "trang tien", "hàng khay", "hang khay", "tràng thi", "trang thi",
    ),
    "bac_ninh": (
        "bắc ninh", "bac ninh", "võ cường", "vo cuong", "hải sơn", "hai son",
        "từ sơn", "tu son", "quế võ", "que vo", "suối hoa", "suoi hoa",
    ),
    "my_dinh": (
        "mỹ đình", "my dinh", "cầu giấy", "cau giay", "phạm hùng", "pham hung",
        "khuất duy tiến", "khuat duy tien",
    ),
    "long_bien": (
        "long biên", "long bien", "aeon", "cổ linh", "co linh",
        "nguyễn văn cừ", "nguyen van cu", "chương dương", "chuong duong",
    ),
    "giap_bat": (
        "giáp bát", "giap bat", "bến xe giáp bát", "ben xe giap bat",
    ),
}

_CURATED_HANOI_BUS_ROUTES: List[Dict[str, Any]] = [
    {
        "ref": "E01",
        "name": "VinBus E01 (Bến xe Mỹ Đình - Vinhomes Ocean Park)",
        "hubs": {"my_dinh", "hust", "long_bien", "ocean_park"},
        "corridor": "Mỹ Đình - Nguyễn Trãi - Trường Chinh - Đại La - Minh Khai - Cầu Vĩnh Tuy - Cổ Linh - Ocean Park",
        "note": "Xe buýt điện VinBus chạy tần suất ~15-20 phút/chuyến",
    },
    {
        "ref": "E02",
        "name": "VinBus E02 (Hào Nam - Hồ Gươm - Vinhomes Ocean Park)",
        "hubs": {"ho_guom", "long_bien", "ocean_park"},
        "corridor": "Hào Nam - Tràng Thi - Hồ Gươm - Cầu Chương Dương - Nguyễn Văn Cừ - Cổ Linh - Ocean Park",
        "note": "Xe buýt điện VinBus kết nối trực tiếp Hồ Gươm và Ocean Park",
    },
    {
        "ref": "E03",
        "name": "VinBus E03 (Mỹ Đình - ĐH Bách Khoa - Vinhomes Ocean Park)",
        "hubs": {"my_dinh", "hust", "long_bien", "ocean_park"},
        "corridor": "Mỹ Đình - Thái Hà - Đại Cồ Việt (HUST) - Minh Khai - Cầu Vĩnh Tuy - Cổ Linh - Ocean Park",
        "note": "Tuyến thẳng nhanh nhất giữa HUST (Đại Cồ Việt) và Ocean Park / Gia Lâm",
    },
    {
        "ref": "E07",
        "name": "VinBus E07 (Long Biên - Hồ Gươm - Cầu Giấy - Smart City)",
        "hubs": {"long_bien", "ho_guom", "my_dinh"},
        "corridor": "Long Biên - Bờ Hồ - Kim Mã - Cầu Giấy - Đại lộ Thăng Long - Smart City",
        "note": "Xe buýt điện VinBus qua trung tâm Hồ Gươm - Cầu Giấy",
    },
    {
        "ref": "08A",
        "name": "Tuyến 08A (Long Biên - Hồ Gươm - ĐH Bách Khoa - Đông Mỹ)",
        "hubs": {"long_bien", "ho_guom", "hust", "giap_bat"},
        "corridor": "Long Biên - Hồ Gươm - Phố Huế / Bà Triệu - Bạch Mai - ĐH Bách Khoa - Giải Phóng",
        "note": "Tuyến buýt trục chính đi thẳng giữa ĐH Bách Khoa và Hồ Gươm / Long Biên",
    },
    {
        "ref": "31",
        "name": "Tuyến 31 (ĐH Bách Khoa - Hồ Gươm - Chèm)",
        "hubs": {"hust", "ho_guom", "long_bien"},
        "corridor": "ĐH Bách Khoa (Trần Đại Nghĩa) - Phố Huế - Hồ Gươm - Phan Đình Phùng - Chèm",
        "note": "Đón ngay cổng Trần Đại Nghĩa (HUST) lên thẳng khu vực Hồ Gươm",
    },
    {
        "ref": "40",
        "name": "Tuyến 40 (CV Thống Nhất - ĐH Bách Khoa - Gia Lâm / Như Quỳnh)",
        "hubs": {"hust", "long_bien", "ocean_park"},
        "corridor": "Công viên Thống Nhất - Đại Cồ Việt - Cầu Vĩnh Tuy - Cổ Linh - Gia Lâm - Như Quỳnh",
        "note": "Phù hợp đi từ khu vực Bách Khoa sang Gia Lâm / Cổ Linh",
    },
    {
        "ref": "203",
        "name": "Tuyến 203 (Bến xe Giáp Bát - Giải Phóng/HUST - Gia Lâm - TP Bắc Ninh)",
        "hubs": {"giap_bat", "hust", "long_bien", "ocean_park", "bac_ninh"},
        "corridor": "Giáp Bát - Giải Phóng (gần HUST) - Cầu Chương Dương - Gia Lâm - Từ Sơn - TP Bắc Ninh",
        "note": "Tuyến liên tỉnh Hà Nội - Bắc Ninh chạy qua trục Giải Phóng / Gia Lâm",
    },
    {
        "ref": "212",
        "name": "Tuyến 212 (Bến xe Mỹ Đình - Đông Anh - Từ Sơn - TP Bắc Ninh)",
        "hubs": {"my_dinh", "bac_ninh"},
        "corridor": "Bến xe Mỹ Đình - Phạm Hùng - Cầu Nhật Tân/Thăng Long - Đông Anh - Từ Sơn - TP Bắc Ninh",
        "note": "Tuyến liên tỉnh từ Mỹ Đình đi thẳng TP Bắc Ninh",
    },
]


def _extract_curated_hubs(place_name: str) -> Set[str]:
    low = (place_name or "").strip().lower()
    matched: Set[str] = set()
    for hub, aliases in _CURATED_HUB_ALIASES.items():
        if any(a in low for a in aliases):
            matched.add(hub)
    return matched


def _format_bus_dir_meta(ref: str) -> Tuple[str, Optional[int]]:
    """Return compact metadata suffix from HANOI_BUS_DIRECTORY and closing hour (24h) if parseable."""
    try:
        from app.ai.hanoi_bus_data import HANOI_BUS_DIRECTORY, normalize_bus_line
        info = HANOI_BUS_DIRECTORY.get(normalize_bus_line(ref)) or {}
    except Exception:
        return "", None
    if not info:
        return "", None
    parts: List[str] = []
    hours = str(info.get("hours") or "").strip()
    if hours:
        parts.append(f"giờ {hours}")
    freq = str(info.get("freq_min") or "").strip()
    if freq:
        parts.append(f"tần suất {freq}p")
    fare = str(info.get("fare") or "").strip()
    if fare:
        parts.append(f"vé {fare}")
    tip = str(info.get("user_tip") or "").strip()
    if tip:
        parts.append(tip)

    close_hour: Optional[int] = None
    m_end = re.search(r"-\s*(\d{1,2}):(\d{2})", hours)
    if m_end:
        try:
            close_hour = int(m_end.group(1))
        except Exception:
            close_hour = None
    return (" | ".join(parts)), close_hour


def lookup_curated_hanoi_bus_routes(origin_name: str, dest_name: str) -> List[Dict[str, Any]]:
    """Unified fallback bus lookup combining curated hubs and HANOI_BUS_DIRECTORY (45+ routes)."""
    hubs_a = _extract_curated_hubs(origin_name)
    hubs_b = _extract_curated_hubs(dest_name)
    hits: List[Dict[str, Any]] = []
    seen_refs: Set[str] = set()

    if hubs_a and hubs_b:
        for route in _CURATED_HANOI_BUS_ROUTES:
            r_hubs = route["hubs"]
            if (hubs_a & r_hubs) and (hubs_b & r_hubs):
                ref_u = str(route["ref"]).upper()
                seen_refs.add(ref_u)
                meta_txt, close_hr = _format_bus_dir_meta(ref_u)
                hits.append({
                    "ref": ref_u,
                    "name": route["name"],
                    "corridor": route["corridor"],
                    "note": meta_txt or route["note"],
                    "close_hour": close_hr,
                })

    # Also search HANOI_BUS_DIRECTORY by place keywords (covers all 45+ Hanoi routes)
    try:
        from app.ai.hanoi_bus_data import HANOI_BUS_DIRECTORY

        def _place_tokens(s: str) -> List[str]:
            stop_w = {"hà", "nội", "ha", "noi", "quận", "quan", "phường", "phuong", "đường", "duong", "phố", "pho", "việt", "nam", "đại", "học", "dai", "hoc"}
            return [w for w in re.findall(r"[^\W_]{3,}", (s or "").lower()) if w not in stop_w][:5]

        toks_a = _place_tokens(origin_name)
        toks_b = _place_tokens(dest_name)
        if toks_a and toks_b:
            for ref_k, info in HANOI_BUS_DIRECTORY.items():
                if ref_k.upper() in seen_refs:
                    continue
                hay = " ".join([
                    str(info.get("name") or ""),
                    str(info.get("corridor") or ""),
                    " ".join(str(x) for x in (info.get("key_stops") or [])),
                ]).lower()
                if any(t in hay for t in toks_a) and any(t in hay for t in toks_b):
                    seen_refs.add(ref_k.upper())
                    meta_txt, close_hr = _format_bus_dir_meta(ref_k)
                    hits.append({
                        "ref": ref_k.upper(),
                        "name": str(info.get("name") or f"Tuyến {ref_k}"),
                        "corridor": str(info.get("corridor") or ""),
                        "note": meta_txt or str(info.get("user_tip") or ""),
                        "close_hour": close_hr,
                    })
                    if len(hits) >= 5:
                        break
    except Exception:
        pass

    return hits[:4]


def is_route_query(text: str) -> bool:
    raw = text or ""
    low = raw.strip().lower()
    if not low or len(low) < 8 or "\n" in raw or len(low) > 140:
        return False
    if low in ("lên bus", "len bus", "xuống xe", "xuong xe", "hủy bus", "huy bus"):
        return False
    non_route_phrases = (
        "đầu tháng", "cuối tháng", "đến giờ", "tới giờ", "đến nay", "tới nay",
        "hôm qua", "hôm nay", "tuần này", "tháng này", "tuần trước", "tháng trước",
        "bao nhiêu tiền", "bao tiền", "hết bao nhiêu", "tiêu hết", "chi tiêu",
        "khoản nào", "tổng chi", "thu nhập", "số dư", "giao dịch",
        "từ lúc", "từ sáng", "từ tối", "từ chiều", "từ trưa",
        "lưu lại", "ghi nhớ", "nhớ giúp", "note lại", "ghi chú",
    )
    if any(p in low for p in non_route_phrases):
        return False
    has_from_to = bool(
        re.search(
            r"(?:đi\s+từ|từ)\s+.+?\s+(?:đến|tới|sang|ra|về)\s+.+",
            low,
        )
    )
    if not has_from_to:
        return False
    route_hints = (
        "đi từ", "tìm đường", "chỉ đường", "cách đi", "lộ trình", "tuyến đường",
        "muốn đi từ", "bằng xe máy", "bằng ô tô", "bằng xe buýt", "bằng bus",
        "đi xe buýt", "đi xe máy", "đi ô tô",
    )
    return any(h in low for h in route_hints)


def _detect_mode(text: str) -> str:
    low = (text or "").lower()
    if any(k in low for k in ("xe buýt", "xe buyt", "xe bus", "đi bus", "bằng bus", "di bus", "bang bus")):
        return "bus"
    if any(k in low for k in ("ô tô", "o to", "oto", "xe hơi", "xe hoi", "car")):
        return "car"
    if any(k in low for k in ("xe máy", "xe may", "motorbike")):
        return "motorbike"
    return "motorbike"


def _clean_place_phrase(s: str) -> str:
    cleaned = re.sub(
        r"\b(?:đi\s+bằng|bằng|đi\s+xe|đi)\s+(?:xe\s+buýt|xe\s+buyt|xe\s+bus|bus|ô\s*tô|o\s*to|oto|xe\s+hơi|xe\s+máy|xe\s+may|car|motorbike)\b",
        "",
        s or "",
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"\b(?:tìm\s+tuyến|chỉ\s+đường|giúp\s+tôi|cho\s+tôi|với|nhé|nha|ạ)\b",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"[?!.,]+$", "", cleaned).strip(" ,.-")
    return re.sub(r"\s+", " ", cleaned).strip()


def parse_route_query(text: str) -> Optional[Dict[str, str]]:
    raw = (text or "").strip()
    if not is_route_query(raw):
        return None
    mode = _detect_mode(raw)
    m = re.search(
        r"(?:tìm\s+đường\s+|chỉ\s+đường\s+)?(?:đi\s+)?từ\s+(.+?)\s+(?:đến|tới|sang|ra|về)\s+(.+)$",
        raw,
        flags=re.IGNORECASE,
    )
    if not m:
        return None
    origin_raw = _clean_place_phrase(m.group(1))
    dest_raw = _clean_place_phrase(m.group(2))
    if not origin_raw or not dest_raw:
        return None
    bad_frag = ("đầu tháng", "cuối tháng", "giờ", "tiêu", "chi", "tiền", "hôm nay", "hôm qua", "tháng", "tuần")
    o_low, d_low = origin_raw.lower(), dest_raw.lower()
    if any(b in o_low for b in bad_frag) and any(b in d_low for b in bad_frag):
        return None
    return {
        "origin_raw": origin_raw,
        "dest_raw": dest_raw,
        "mode": mode,
        "mode_label": MODE_LABELS.get(mode, "Xe máy"),
    }


def _get_tomtom_key(conn) -> str:
    env_k = os.environ.get("TOMTOM_API_KEY", "").strip()
    if env_k:
        return env_k
    try:
        r = conn.execute("SELECT value FROM settings WHERE key = 'tomtom_api_key'").fetchone()
        if r and str(r["value"] or "").strip():
            return str(r["value"]).strip()
    except Exception:
        pass
    return ""


def resolve_place_location(query_text: str) -> Optional[Dict[str, Any]]:
    q = (query_text or "").strip()
    if not q:
        return None
    q_low = q.lower()

    conn = get_db_connection()
    try:
        places = _ensure_default_places(conn)
        tomtom_key = _get_tomtom_key(conn)

        if q_low in ("đây", "day", "chỗ tôi", "cho toi", "vị trí của tôi", "vị trí hiện tại", "vi tri hien tai", "me", "here"):
            pt = conn.execute("SELECT lat, lon, place_name FROM location_points ORDER BY tst DESC LIMIT 1").fetchone()
            if pt:
                lbl = str(pt["place_name"] or "").strip() or f"Vị trí hiện tại ({float(pt['lat']):.4f}, {float(pt['lon']):.4f})"
                return {"name": lbl, "lat": float(pt["lat"]), "lon": float(pt["lon"]), "source": "gps"}

        if any(bn in q_low for bn in ("bắc ninh", "bac ninh", "hải sơn", "hai son", "võ cường", "vo cuong")):
            for p in places:
                if "bắc ninh" in str(p.get("name") or "").lower():
                    return {"name": str(p["name"]), "lat": float(p["lat"]), "lon": float(p["lon"]), "source": "saved_place"}

        for p in places:
            p_name = str(p.get("name") or "")
            p_low = p_name.lower()
            is_home_alias = (p_low == "home") and q_low in ("nhà", "nha", "home", "nhà tôi", "nhà mình")
            is_hust_alias = ("hust" in p_low or "bách khoa" in p_low) and any(
                a in q_low for a in ("hust", "bách khoa", "bach khoa", "trường", "truong")
            )
            if is_home_alias or is_hust_alias or q_low in p_low or p_low in q_low:
                return {"name": p_name, "lat": float(p["lat"]), "lon": float(p["lon"]), "source": "saved_place"}
    finally:
        conn.close()

    if tomtom_key:
        try:
            url = f"https://api.tomtom.com/search/2/search/{quote_plus(q)}.json"
            client = _get_route_http_client()
            r = client.get(
                url,
                params={
                    "countrySet": "VN",
                    "lat": 21.0285,
                    "lon": 105.8542,
                    "radius": 45000,
                    "limit": 1,
                    "language": "vi-VN",
                    "key": tomtom_key,
                },
                timeout=5.0,
            )
            if r.status_code == 200:
                results = r.json().get("results") or []
                if results:
                    top = results[0]
                    pos = top.get("position") or {}
                    poi_name = (top.get("poi") or {}).get("name") or ""
                    addr = (top.get("address") or {}).get("freeformAddress") or q
                    disp = f"{poi_name} ({addr})" if poi_name and poi_name.lower() not in addr.lower() else addr
                    if pos.get("lat") is not None and pos.get("lon") is not None:
                        return {"name": disp, "lat": float(pos["lat"]), "lon": float(pos["lon"]), "source": "tomtom"}
        except Exception as e:
            logger.debug(f"[RoutePlanner] TomTom search error: {e}")

    try:
        search_q = q if "hà nội" in q_low or "ha noi" in q_low or "hanoi" in q_low else f"{q}, Hà Nội"
        client = _get_route_http_client()
        r = client.get(
            "https://nominatim.openstreetmap.org/search",
            params={
                "q": search_q,
                "format": "json",
                "limit": 1,
                "countrycodes": "vn",
                "accept-language": "vi",
                "viewbox": "105.5,21.4,106.1,20.7",
            },
            timeout=5.0,
        )
        if r.status_code == 200:
            arr = r.json()
            if isinstance(arr, list) and arr:
                item = arr[0]
                disp = str(item.get("display_name") or q).split(", Việt Nam")[0]
                return {"name": disp, "lat": float(item["lat"]), "lon": float(item["lon"]), "source": "nominatim"}
    except Exception as e:
        logger.debug(f"[RoutePlanner] Nominatim search error: {e}")
    return None


def create_pending_route(chat_id: str, text: str) -> Dict[str, Any]:
    _cleanup_expired_pending()
    parsed = parse_route_query(text)
    if not parsed:
        return {"ok": False, "reply_text": "Mình chưa tách được điểm đi và điểm đến. Ví dụ: Đi từ Bách Khoa đến Hồ Gươm bằng xe buýt."}

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_orig = pool.submit(resolve_place_location, parsed["origin_raw"])
        fut_dest = pool.submit(resolve_place_location, parsed["dest_raw"])
        origin = fut_orig.result()
        dest = fut_dest.result()
    if not origin or not dest:
        missing = []
        if not origin:
            missing.append(f"điểm đi '{parsed['origin_raw']}'")
        if not dest:
            missing.append(f"điểm đến '{parsed['dest_raw']}'")
        return {
            "ok": False,
            "reply_text": f"Mình chưa tìm thấy tọa độ cho {', '.join(missing)}. Bạn ghi rõ tên đường/quận hơn giúp mình nhé.",
        }

    token = secrets.token_hex(5)
    entry = {
        "chat_id": str(chat_id),
        "origin": origin,
        "dest": dest,
        "mode": parsed["mode"],
        "mode_label": parsed["mode_label"],
        "created_at": time.monotonic(),
        "expires_at": time.time() + PENDING_TTL_SEC,
    }
    with _ROUTE_LOCK:
        bounded_set(_PENDING_ROUTE_QUERIES, token, entry, max_items=64)
        bounded_set(_LAST_ROUTE_TOKEN_BY_CHAT, str(chat_id), token, max_items=64)
    _persist_pending_route(token, str(chat_id), entry)

    reply = (
        f"Xác nhận hai địa điểm:\n"
        f"• Điểm đi (A): {origin['name']}\n"
        f"• Điểm đến (B): {dest['name']}\n\n"
        f"Nếu đúng rồi, bạn chọn phương tiện bên dưới để mình tìm tuyến đường nhé:"
    )
    kb = {
        "inline_keyboard": [
            [
                {"text": "🛵 Xe máy", "callback_data": f"route_mode:{token}:motorbike"},
                {"text": "🚗 Ô tô", "callback_data": f"route_mode:{token}:car"},
                {"text": "🚌 Xe buýt", "callback_data": f"route_mode:{token}:bus"},
            ],
            [
                {"text": "❌ Hủy / Nhập lại", "callback_data": f"route_cancel:{token}"},
            ],
        ]
    }
    return {"ok": True, "token": token, "reply_text": reply, "reply_markup": kb}


def get_pending_route_for_chat(chat_id: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    _cleanup_expired_pending()
    cid = str(chat_id)
    with _ROUTE_LOCK:
        tok = _LAST_ROUTE_TOKEN_BY_CHAT.get(cid)
        if tok and tok in _PENDING_ROUTE_QUERIES:
            return tok, _PENDING_ROUTE_QUERIES[tok]
    loaded = _load_latest_pending_route_for_chat_from_db(cid)
    if loaded:
        db_tok, db_entry = loaded
        with _ROUTE_LOCK:
            bounded_set(_PENDING_ROUTE_QUERIES, db_tok, db_entry, max_items=64)
            bounded_set(_LAST_ROUTE_TOKEN_BY_CHAT, cid, db_tok, max_items=64)
        return db_tok, db_entry
    return None


def cancel_pending_route(token: str) -> str:
    _cleanup_expired_pending()
    with _ROUTE_LOCK:
        _PENDING_ROUTE_QUERIES.pop(token, None)
    _delete_pending_route_from_db(token)
    return "Đã hủy yêu cầu tìm đường. Bạn có thể nhắn lại điểm đi A và điểm đến B rõ hơn nhé."


_OVERPASS_AROUND_CACHE: Dict[Tuple[float, float, int], Tuple[float, Dict[str, Dict[str, Any]], Dict[str, str]]] = {}
_OVERPASS_AROUND_TTL_SEC = 21600.0  # 6 hours for positive results
_OVERPASS_AROUND_EMPTY_TTL_SEC = 300.0  # 5 minutes for negative/empty results


def _match_bus_transfers_from_sets(
    routes_a: Dict[str, Dict[str, Any]],
    routes_b: Dict[str, Dict[str, Any]],
    stops_by_route: Dict[str, List[Dict[str, Any]]],
    origin_coords: Optional[Tuple[float, float]] = None,
    dest_coords: Optional[Tuple[float, float]] = None,
) -> Dict[str, Any]:
    """Pure helper to compute direct routes and 1-transfer bus routes with distance-optimal transfer stops."""
    direct: List[Dict[str, Any]] = []
    for ref in sorted(set(routes_a.keys()) & set(routes_b.keys())):
        ra = routes_a[ref]
        rb = routes_b[ref]
        direct.append({
            "ref": ref,
            "route_name": ra.get("name") or f"Tuyến {ref}",
            "board_stop": ra.get("stop_name") or "Trạm gần điểm A",
            "board_walk_m": int(round(float(ra.get("walk_m") or 0))),
            "alight_stop": rb.get("stop_name") or "Trạm gần điểm B",
            "alight_walk_m": int(round(float(rb.get("walk_m") or 0))),
        })

    transfers: List[Dict[str, Any]] = []
    if not direct:
        seen_pairs = set()
        scored_transfers: List[Tuple[float, Dict[str, Any]]] = []
        for ref_a, ra in list(routes_a.items())[:8]:
            stops_a = stops_by_route.get(ref_a) or []
            for ref_b, rb in list(routes_b.items())[:8]:
                if ref_a == ref_b or (ref_a, ref_b) in seen_pairs:
                    continue
                stops_b = stops_by_route.get(ref_b) or []
                best_transfer = None
                best_score = float("inf")
                for sa in stops_a:
                    sa_name = str(sa.get("name") or "").strip()
                    for sb in stops_b:
                        sb_name = str(sb.get("name") or "").strip()
                        same_id = bool(sa.get("id") and sa.get("id") == sb.get("id"))
                        same_name = bool(sa_name and sb_name and sa_name.lower() == sb_name.lower())
                        pair_d = 0.0
                        near = False
                        if sa.get("lat") and sb.get("lat"):
                            pair_d = _haversine_m(float(sa["lat"]), float(sa["lon"]), float(sb["lat"]), float(sb["lon"]))
                            near = pair_d <= 250.0
                        if same_id or same_name or near:
                            # Score transfer stop by total path distance (A->transfer + transfer->B + inter-stop walk)
                            score = pair_d + (0.0 if (same_id or same_name) else 100.0)
                            if origin_coords and dest_coords and sa.get("lat") and sa.get("lon"):
                                t_lat, t_lon = float(sa["lat"]), float(sa["lon"])
                                score += _haversine_m(origin_coords[0], origin_coords[1], t_lat, t_lon)
                                score += _haversine_m(t_lat, t_lon, dest_coords[0], dest_coords[1])
                            if score < best_score:
                                best_score = score
                                best_transfer = sa_name or sb_name or "Trạm trung chuyển"
                if best_transfer:
                    seen_pairs.add((ref_a, ref_b))
                    walk_penalty = float(ra.get("walk_m") or 0) + float(rb.get("walk_m") or 0)
                    scored_transfers.append((
                        best_score + walk_penalty,
                        {
                            "ref1": ref_a,
                            "ref2": ref_b,
                            "board_stop": ra.get("stop_name") or "Trạm gần điểm A",
                            "board_walk_m": int(round(float(ra.get("walk_m") or 0))),
                            "transfer_stop": best_transfer,
                            "alight_stop": rb.get("stop_name") or "Trạm gần điểm B",
                            "alight_walk_m": int(round(float(rb.get("walk_m") or 0))),
                        },
                    ))
        scored_transfers.sort(key=lambda item: item[0])
        transfers = [item[1] for item in scored_transfers[:4]]

    return {"direct": direct[:4], "transfers": transfers[:4]}


def _query_overpass_bus_around(lat: float, lon: float, radius_m: int = 750) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, str]]:
    """Query nearby bus stops and parent bus route relations around (lat, lon) with 110m spatial grid cache."""
    grid_key = (round(float(lat), 3), round(float(lon), 3), int(radius_m))
    now_m = time.monotonic()
    with _ROUTE_LOCK:
        cached = _OVERPASS_AROUND_CACHE.get(grid_key)
    if cached:
        ttl = _OVERPASS_AROUND_TTL_SEC if cached[1] else _OVERPASS_AROUND_EMPTY_TTL_SEC
        if (now_m - cached[0]) < ttl:
            return dict(cached[1]), dict(cached[2])

    q = (
        f'[out:json][timeout:10];'
        f'node["highway"="bus_stop"](around:{radius_m},{lat},{lon})->.stops;'
        f'.stops out body;'
        f'rel(bn.stops)["route"="bus"];'
        f'out body;'
    )
    routes: Dict[str, Dict[str, Any]] = {}
    rel_ids: Dict[str, str] = {}
    try:
        client = _get_route_http_client()
        r = client.post("https://overpass-api.de/api/interpreter", data={"data": q}, timeout=12.0)
        if r.status_code != 200:
            with _ROUTE_LOCK:
                _OVERPASS_AROUND_CACHE[grid_key] = (now_m, {}, {})
            return routes, rel_ids
        elements = r.json().get("elements") or []
        stops_by_id: Dict[int, Dict[str, Any]] = {}
        for el in elements:
            if el.get("type") == "node":
                nid = int(el["id"])
                s_lat, s_lon = float(el["lat"]), float(el["lon"])
                stops_by_id[nid] = {
                    "id": nid,
                    "name": str((el.get("tags") or {}).get("name") or f"Trạm ({s_lat:.4f}, {s_lon:.4f})"),
                    "walk_m": _haversine_m(lat, lon, s_lat, s_lon),
                }
        for el in elements:
            if el.get("type") == "relation":
                tags = el.get("tags") or {}
                ref = str(tags.get("ref") or "").strip()
                if not ref:
                    continue
                member_stops = [
                    stops_by_id[int(m["ref"])]
                    for m in (el.get("members") or [])
                    if m.get("type") == "node" and int(m.get("ref") or 0) in stops_by_id
                ]
                if not member_stops:
                    continue
                nearest_stop = min(member_stops, key=lambda x: x["walk_m"])
                prev = routes.get(ref)
                if not prev or nearest_stop["walk_m"] < prev["walk_m"]:
                    routes[ref] = {
                        "ref": ref,
                        "name": str(tags.get("name") or f"Tuyến {ref}"),
                        "stop_name": nearest_stop["name"],
                        "walk_m": nearest_stop["walk_m"],
                    }
                    rel_ids[ref] = str(el["id"])
    except Exception as e:
        logger.debug(f"[RoutePlanner] Overpass around error: {e}")
    with _ROUTE_LOCK:
        while len(_OVERPASS_AROUND_CACHE) >= 128:
            _OVERPASS_AROUND_CACHE.pop(next(iter(_OVERPASS_AROUND_CACHE)), None)
        _OVERPASS_AROUND_CACHE[grid_key] = (now_m, dict(routes), dict(rel_ids))
    return routes, rel_ids


def find_hanoi_bus_routes_overpass(lat1: float, lon1: float, lat2: float, lon2: float) -> Dict[str, Any]:
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_a = pool.submit(_query_overpass_bus_around, lat1, lon1, 750)
        fut_b = pool.submit(_query_overpass_bus_around, lat2, lon2, 750)
        routes_a, rel_a = fut_a.result()
        routes_b, rel_b = fut_b.result()
    if not routes_a or not routes_b:
        return {"direct": [], "transfers": []}

    direct_only = set(routes_a.keys()) & set(routes_b.keys())
    stops_by_route: Dict[str, List[Dict[str, Any]]] = {}
    if not direct_only:
        cand_rels = [rel_a[k] for k in list(routes_a.keys())[:5] if k in rel_a] + [rel_b[k] for k in list(routes_b.keys())[:5] if k in rel_b]
        if cand_rels:
            try:
                id_list = ",".join(set(cand_rels))
                q2 = f'[out:json][timeout:10];rel(id:{id_list});out body;node(r)["highway"="bus_stop"];out body;'
                client = _get_route_http_client()
                r2 = client.post("https://overpass-api.de/api/interpreter", data={"data": q2}, timeout=12.0)
                if r2.status_code == 200:
                    els = r2.json().get("elements") or []
                    node_map = {int(e["id"]): e for e in els if e.get("type") == "node"}
                    for e in els:
                        if e.get("type") == "relation":
                            ref = str((e.get("tags") or {}).get("ref") or "").strip()
                            if not ref:
                                continue
                            s_list: List[Dict[str, Any]] = []
                            for m in (e.get("members") or []):
                                if m.get("type") == "node" and int(m.get("ref") or 0) in node_map:
                                    nd = node_map[int(m["ref"])]
                                    s_list.append({
                                        "id": int(nd["id"]),
                                        "name": str((nd.get("tags") or {}).get("name") or ""),
                                        "lat": float(nd["lat"]),
                                        "lon": float(nd["lon"]),
                                    })
                            if s_list:
                                stops_by_route[ref] = s_list
            except Exception as e:
                logger.debug(f"[RoutePlanner] Overpass transfer lookup error: {e}")

    return _match_bus_transfers_from_sets(
        routes_a,
        routes_b,
        stops_by_route,
        origin_coords=(lat1, lon1),
        dest_coords=(lat2, lon2),
    )


def _query_road_route(lat1: float, lon1: float, lat2: float, lon2: float, mode: str, tomtom_key: str) -> Dict[str, Any]:
    if tomtom_key:
        tt_mode = "bus" if mode == "bus" else ("motorcycle" if mode == "motorbike" else "car")
        try:
            url = f"https://api.tomtom.com/routing/1/calculateRoute/{lat1},{lon1}:{lat2},{lon2}/json"
            client = _get_route_http_client()
            r = client.get(
                url,
                params={"traffic": "true", "travelMode": tt_mode, "routeType": "fastest", "key": tomtom_key},
                timeout=6.0,
            )
            if r.status_code == 200:
                routes = r.json().get("routes") or []
                if routes:
                    s = routes[0].get("summary") or {}
                    return {
                        "distance_km": round(float(s.get("lengthInMeters") or 0) / 1000.0, 1),
                        "duration_min": max(1, int(round(float(s.get("travelTimeInSeconds") or 0) / 60.0))),
                        "delay_min": int(round(float(s.get("trafficDelayInSeconds") or 0) / 60.0)),
                        "provider": "tomtom",
                    }
        except Exception:
            pass

    try:
        url = f"https://router.project-osrm.org/route/v1/driving/{lon1},{lat1};{lon2},{lat2}"
        client = _get_route_http_client()
        r = client.get(url, params={"overview": "false"}, timeout=5.0)
        if r.status_code == 200:
            routes = r.json().get("routes") or []
            if routes:
                dist_km = round(float(routes[0].get("distance") or 0) / 1000.0, 1)
                dur_min = max(1, int(round(float(routes[0].get("duration") or 0) / 60.0)))
                if mode == "bus":
                    dur_min = int(round(dur_min * 1.45 + 6))
                return {"distance_km": dist_km, "duration_min": dur_min, "delay_min": 0, "provider": "osrm"}
    except Exception:
        pass

    dist_km = round((_haversine_m(lat1, lon1, lat2, lon2) * 1.3) / 1000.0, 1)
    speed = 18.0 if mode == "bus" else 24.0
    return {"distance_km": dist_km, "duration_min": max(2, int(round(dist_km / speed * 60.0))), "delay_min": 0, "provider": "haversine"}


def compute_confirmed_route(token: str, mode_override: Optional[str] = None) -> str:
    _cleanup_expired_pending()
    with _ROUTE_LOCK:
        pending = _PENDING_ROUTE_QUERIES.pop(token, None)
    if pending and pending.get("expires_at") is not None and float(pending["expires_at"]) < time.time():
        pending = None
    if not pending:
        pending = _load_pending_route_from_db(token)
    _delete_pending_route_from_db(token)
    if not pending:
        return "Yêu cầu xác nhận lộ trình đã hết hạn hoặc đã được xử lý. Bạn hãy nhắn lại điểm A và điểm B nhé."

    origin = pending["origin"]
    dest = pending["dest"]
    mode = mode_override if mode_override in ("motorbike", "car", "bus") else str(pending["mode"])
    mode_label = MODE_LABELS.get(mode, str(pending["mode_label"]))

    conn = get_db_connection()
    try:
        tomtom_key = _get_tomtom_key(conn)
    finally:
        conn.close()

    road = _query_road_route(origin["lat"], origin["lon"], dest["lat"], dest["lon"], mode, tomtom_key)
    eta_clock = (datetime.datetime.now(VN_TZ) + datetime.timedelta(minutes=road["duration_min"])).strftime("%H:%M")

    if mode in ("car", "motorbike"):
        delay_txt = f" (kẹt/chậm +{road['delay_min']} phút)" if road["delay_min"] > 0 else " (giao thông ổn)"
        gmap_url = (
            f"https://www.google.com/maps/dir/?api=1"
            f"&origin={origin['lat']},{origin['lon']}"
            f"&destination={dest['lat']},{dest['lon']}&travelmode=driving"
        )
        return (
            f"Lộ trình {mode_label}:\n"
            f"• Từ: {origin['name']}\n"
            f"• Đến: {dest['name']}\n"
            f"• Quãng đường: ~{road['distance_km']} km\n"
            f"• Thời gian dự kiến: ~{road['duration_min']} phút{delay_txt} (tới ~{eta_clock})\n"
            f"• Mở bản đồ chỉ đường: {gmap_url}"
        )

    # mode == 'bus'
    bus_res = find_hanoi_bus_routes_overpass(origin["lat"], origin["lon"], dest["lat"], dest["lon"])
    gmap_bus = (
        f"https://www.google.com/maps/dir/?api=1"
        f"&origin={origin['lat']},{origin['lon']}"
        f"&destination={dest['lat']},{dest['lon']}&travelmode=transit"
    )
    lines = [
        f"Lộ trình Xe buýt:",
        f"• Từ (A): {origin['name']}",
        f"• Đến (B): {dest['name']}",
        f"• Quãng đường tham khảo: ~{road['distance_km']} km (~{road['duration_min']} phút, tới ~{eta_clock})",
    ]
    now_vn_hour = datetime.datetime.now(VN_TZ).hour
    late_routes: List[str] = []
    if bus_res["direct"]:
        lines.append("• Các tuyến đi thẳng:")
        for d in bus_res["direct"]:
            meta_txt, close_hr = _format_bus_dir_meta(d["ref"])
            meta_sfx = f" [{meta_txt}]" if meta_txt else ""
            if close_hr is not None and now_vn_hour >= close_hr:
                late_routes.append(f"{d['ref']} (đóng ~{close_hr}:00)")
            lines.append(
                f"  - Tuyến {d['ref']}: Lên tại {d['board_stop']} (đi bộ ~{d['board_walk_m']}m) -> Xuống tại {d['alight_stop']} (đi bộ ~{d['alight_walk_m']}m){meta_sfx}"
            )
    elif bus_res["transfers"]:
        lines.append("• Các phương án trung chuyển (1 lần đổi tuyến):")
        for tr in bus_res["transfers"]:
            _, c1 = _format_bus_dir_meta(tr["ref1"])
            _, c2 = _format_bus_dir_meta(tr["ref2"])
            if c1 is not None and now_vn_hour >= c1:
                late_routes.append(f"{tr['ref1']} (đóng ~{c1}:00)")
            if c2 is not None and now_vn_hour >= c2:
                late_routes.append(f"{tr['ref2']} (đóng ~{c2}:00)")
            lines.append(
                f"  - Tuyến {tr['ref1']} -> Tuyến {tr['ref2']}: Lên tại {tr['board_stop']} (~{tr['board_walk_m']}m) -> Đổi tuyến tại trạm {tr['transfer_stop']} -> Xuống tại {tr['alight_stop']} (~{tr['alight_walk_m']}m)"
            )
    else:
        curated = lookup_curated_hanoi_bus_routes(str(origin.get("name") or ""), str(dest.get("name") or ""))
        if curated:
            lines.append("• Gợi ý tuyến buýt Hà Nội / liên tỉnh phù hợp (dữ liệu nhanh):")
            for cr in curated:
                if cr.get("close_hour") is not None and now_vn_hour >= int(cr["close_hour"]):
                    late_routes.append(f"{cr['ref']} (đóng ~{cr['close_hour']}:00)")
                lines.append(f"  - Tuyến {cr['ref']}: {cr['corridor']} ({cr['note']})")
        else:
            lines.append("• Dữ liệu trạm OSM quanh điểm này chưa khớp tuyến trực tiếp; bạn xem chi tiết tuyến & giờ xe chạy tại Google Maps Transit bên dưới.")

    if late_routes:
        lines.append(f"• ⚠️ Lưu ý cuối ngày: Hiện đã muộn, các tuyến {', '.join(dict.fromkeys(late_routes))} có thể đã hết chuyến.")
    elif now_vn_hour >= 21 or now_vn_hour < 5:
        lines.append("• ⚠️ Lưu ý giờ chạy: Xe buýt Hà Nội thường nghỉ sau 21:00–21:30, bạn nên kiểm tra giờ chuyến cuối.")

    lines.append(f"• Xem tuyến buýt & giờ chạy: {gmap_bus}")
    return "\n".join(lines)
