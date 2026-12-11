import datetime
import json
import logging
import math
import os
import re
import secrets
import time
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import quote_plus

import httpx

from app.database import get_db_connection
from app.routers.location import VN_TZ, _ensure_default_places, _haversine_m

logger = logging.getLogger("life_hub.route_planner")

_PENDING_ROUTE_QUERIES: Dict[str, Dict[str, Any]] = {}
_LAST_ROUTE_TOKEN_BY_CHAT: Dict[str, str] = {}
PENDING_TTL_SEC = 600.0

MODE_LABELS: Dict[str, str] = {
    "bus": "Xe buýt",
    "car": "Ô tô",
    "motorbike": "Xe máy",
}


def _cleanup_expired_pending() -> None:
    now_m = time.monotonic()
    now_e = time.time()
    expired = [
        k
        for k, v in _PENDING_ROUTE_QUERIES.items()
        if (now_m - float(v.get("created_at") or 0)) > PENDING_TTL_SEC
        or (v.get("expires_at") is not None and float(v["expires_at"]) < now_e)
    ]
    for k in expired:
        _PENDING_ROUTE_QUERIES.pop(k, None)


def _persist_pending_route(token: str, chat_id: str, entry: Dict[str, Any]) -> None:
    """Persist pending route query to Turso/SQLite pending_actions table (best-effort)."""
    try:
        payload = {
            "chat_id": str(chat_id),
            "origin": entry.get("origin"),
            "dest": entry.get("dest"),
            "mode": entry.get("mode"),
            "mode_label": entry.get("mode_label"),
        }
        expires_at = float(entry.get("expires_at") or (time.time() + PENDING_TTL_SEC))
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


def lookup_curated_hanoi_bus_routes(origin_name: str, dest_name: str) -> List[Dict[str, Any]]:
    """Fallback curated Hanoi/Ocean Park/HUST/Bac Ninh bus lookup when Overpass returns empty."""
    hubs_a = _extract_curated_hubs(origin_name)
    hubs_b = _extract_curated_hubs(dest_name)
    if not hubs_a or not hubs_b:
        return []
    hits: List[Dict[str, Any]] = []
    for route in _CURATED_HANOI_BUS_ROUTES:
        r_hubs = route["hubs"]
        if (hubs_a & r_hubs) and (hubs_b & r_hubs):
            hits.append({
                "ref": route["ref"],
                "name": route["name"],
                "corridor": route["corridor"],
                "note": route["note"],
            })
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
            with httpx.Client(timeout=5.0) as client:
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
        with httpx.Client(timeout=5.0, headers={"User-Agent": "LifeHubOS/2.71 (route planner)"}) as client:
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

    origin = resolve_place_location(parsed["origin_raw"])
    dest = resolve_place_location(parsed["dest_raw"])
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
    _PENDING_ROUTE_QUERIES[token] = entry
    _LAST_ROUTE_TOKEN_BY_CHAT[str(chat_id)] = token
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
    tok = _LAST_ROUTE_TOKEN_BY_CHAT.get(cid)
    if tok and tok in _PENDING_ROUTE_QUERIES:
        return tok, _PENDING_ROUTE_QUERIES[tok]
    loaded = _load_latest_pending_route_for_chat_from_db(cid)
    if loaded:
        db_tok, db_entry = loaded
        _PENDING_ROUTE_QUERIES[db_tok] = db_entry
        _LAST_ROUTE_TOKEN_BY_CHAT[cid] = db_tok
        return db_tok, db_entry
    return None


def cancel_pending_route(token: str) -> str:
    _PENDING_ROUTE_QUERIES.pop(token, None)
    _delete_pending_route_from_db(token)
    return "Đã hủy yêu cầu tìm đường. Bạn có thể nhắn lại điểm đi A và điểm đến B rõ hơn nhé."


def _match_bus_transfers_from_sets(
    routes_a: Dict[str, Dict[str, Any]],
    routes_b: Dict[str, Dict[str, Any]],
    stops_by_route: Dict[str, List[Dict[str, Any]]],
) -> Dict[str, Any]:
    """Pure helper to compute direct routes and 1-transfer bus routes with shared transfer stops."""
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
        for ref_a, ra in list(routes_a.items())[:8]:
            stops_a = stops_by_route.get(ref_a) or []
            for ref_b, rb in list(routes_b.items())[:8]:
                if ref_a == ref_b or (ref_a, ref_b) in seen_pairs:
                    continue
                stops_b = stops_by_route.get(ref_b) or []
                best_transfer = None
                for sa in stops_a:
                    sa_name = str(sa.get("name") or "").strip()
                    for sb in stops_b:
                        sb_name = str(sb.get("name") or "").strip()
                        same_id = sa.get("id") and sa.get("id") == sb.get("id")
                        same_name = bool(sa_name and sb_name and sa_name.lower() == sb_name.lower())
                        near = False
                        if sa.get("lat") and sb.get("lat"):
                            d = _haversine_m(float(sa["lat"]), float(sa["lon"]), float(sb["lat"]), float(sb["lon"]))
                            near = d <= 250.0
                        if same_id or same_name or near:
                            best_transfer = sa_name or sb_name or "Trạm trung chuyển"
                            break
                    if best_transfer:
                        break
                if best_transfer:
                    seen_pairs.add((ref_a, ref_b))
                    transfers.append({
                        "ref1": ref_a,
                        "ref2": ref_b,
                        "board_stop": ra.get("stop_name") or "Trạm gần điểm A",
                        "board_walk_m": int(round(float(ra.get("walk_m") or 0))),
                        "transfer_stop": best_transfer,
                        "alight_stop": rb.get("stop_name") or "Trạm gần điểm B",
                        "alight_walk_m": int(round(float(rb.get("walk_m") or 0))),
                    })
                    if len(transfers) >= 4:
                        break
            if len(transfers) >= 4:
                break

    return {"direct": direct[:4], "transfers": transfers[:4]}


def _query_overpass_bus_around(lat: float, lon: float, radius_m: int = 750) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, str]]:
    """Query nearby bus stops and parent bus route relations around (lat, lon). Returns (routes_by_ref, rel_id_by_ref)."""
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
        with httpx.Client(timeout=12.0) as client:
            r = client.post("https://overpass-api.de/api/interpreter", data={"data": q})
        if r.status_code != 200:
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
    return routes, rel_ids


def find_hanoi_bus_routes_overpass(lat1: float, lon1: float, lat2: float, lon2: float) -> Dict[str, Any]:
    routes_a, rel_a = _query_overpass_bus_around(lat1, lon1, radius_m=750)
    routes_b, rel_b = _query_overpass_bus_around(lat2, lon2, radius_m=750)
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
                with httpx.Client(timeout=12.0) as client:
                    r2 = client.post("https://overpass-api.de/api/interpreter", data={"data": q2})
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

    return _match_bus_transfers_from_sets(routes_a, routes_b, stops_by_route)


def _query_road_route(lat1: float, lon1: float, lat2: float, lon2: float, mode: str, tomtom_key: str) -> Dict[str, Any]:
    if tomtom_key:
        tt_mode = "bus" if mode == "bus" else ("motorcycle" if mode == "motorbike" else "car")
        try:
            url = f"https://api.tomtom.com/routing/1/calculateRoute/{lat1},{lon1}:{lat2},{lon2}/json"
            with httpx.Client(timeout=6.0) as client:
                r = client.get(
                    url,
                    params={"traffic": "true", "travelMode": tt_mode, "routeType": "fastest", "key": tomtom_key},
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
        with httpx.Client(timeout=5.0) as client:
            r = client.get(url, params={"overview": "false"})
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
    pending = _PENDING_ROUTE_QUERIES.pop(token, None)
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
    if bus_res["direct"]:
        lines.append("• Các tuyến đi thẳng:")
        for d in bus_res["direct"]:
            lines.append(
                f"  - Tuyến {d['ref']}: Lên tại {d['board_stop']} (đi bộ ~{d['board_walk_m']}m) -> Xuống tại {d['alight_stop']} (đi bộ ~{d['alight_walk_m']}m)"
            )
    elif bus_res["transfers"]:
        lines.append("• Các phương án trung chuyển (1 lần đổi tuyến):")
        for tr in bus_res["transfers"]:
            lines.append(
                f"  - Tuyến {tr['ref1']} -> Tuyến {tr['ref2']}: Lên tại {tr['board_stop']} (~{tr['board_walk_m']}m) -> Đổi tuyến tại trạm {tr['transfer_stop']} -> Xuống tại {tr['alight_stop']} (~{tr['alight_walk_m']}m)"
            )
    else:
        curated = lookup_curated_hanoi_bus_routes(str(origin.get("name") or ""), str(dest.get("name") or ""))
        if curated:
            lines.append("• Gợi ý tuyến buýt Hà Nội / liên tỉnh phù hợp (dữ liệu nhanh):")
            for cr in curated:
                lines.append(f"  - Tuyến {cr['ref']}: {cr['corridor']} ({cr['note']})")
        else:
            lines.append("• Dữ liệu trạm OSM quanh điểm này chưa khớp tuyến trực tiếp; bạn xem chi tiết tuyến & giờ xe chạy tại Google Maps Transit bên dưới.")

    lines.append(f"• Xem tuyến buýt & giờ chạy: {gmap_bus}")
    return "\n".join(lines)
