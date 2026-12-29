import asyncio
import logging
import math
import os
import re
import threading
import unicodedata
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote_plus

import httpx

from app.database import get_db_connection

logger = logging.getLogger("life_hub.places_search")

NOMINATIM_HEADERS = {"User-Agent": "LifeHubOS/3.6 (personal assistant)"}
_PLACES_CLIENT_LOCK = threading.Lock()
_PLACES_ASYNC_CLIENTS: Dict[int, tuple] = {}


def _get_places_client() -> httpx.AsyncClient:
    try:
        loop = asyncio.get_running_loop()
        loop_id = id(loop)
    except RuntimeError:
        return httpx.AsyncClient(
            timeout=httpx.Timeout(12.0, connect=6.0),
            limits=httpx.Limits(max_connections=12, max_keepalive_connections=6),
            headers=NOMINATIM_HEADERS,
        )
    with _PLACES_CLIENT_LOCK:
        stale = [k for k, (lp, cl) in _PLACES_ASYNC_CLIENTS.items() if lp.is_closed() or cl.is_closed]
        for k in stale:
            _PLACES_ASYNC_CLIENTS.pop(k, None)
        entry = _PLACES_ASYNC_CLIENTS.get(loop_id)
        if entry is not None and entry[0] is loop and not entry[1].is_closed:
            return entry[1]
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(12.0, connect=6.0),
            limits=httpx.Limits(max_connections=12, max_keepalive_connections=6),
            headers=NOMINATIM_HEADERS,
        )
        _PLACES_ASYNC_CLIENTS[loop_id] = (loop, client)
        return client


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * (math.sin(dl / 2.0) ** 2)
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def _strip_accents(s: str) -> str:
    s = (s or "").replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn").lower()


def _format_distance(m: float) -> str:
    if m < 1000:
        return f"{int(round(m))} m"
    return f"{m / 1000.0:.1f} km"


def is_place_search_query(text: str) -> bool:
    low = (text or "").strip().lower()
    if not low:
        return False
    # Negative guard: reject expense/finance sentences (e.g. "ăn cơm quán gần nhà hết 45k", "tìm giao dịch cafe gần đây")
    if re.search(r"\b\d+(?:[.,]\d+)?\s*(?:k|nghìn|nghin|ngàn|ngan|đồng|dong|vnd|tr|triệu|trieu)\b", low):
        return False
    if any(k in low for k in ("giao dịch", "giao dich", "nghìn", "nghin", "đồng", "vnd", "chi tiêu", "chi tieu")):
        return False
    # Negative guard: reject past-recall / notes / journal queries (e.g. "hôm qua mình ăn cơm ở đâu")
    if any(k in low for k in ("hôm qua", "hom qua", "hôm trước", "hom truoc", "tuần trước", "tuan truoc", "ghi chú", "ghi chu", "nhật ký", "nhat ky", "lịch sử", "lich su", "đã ăn", "da an", "đã đi", "da di")):
        return False
    if re.search(r"\b(?:hết|het|chi)\b", low) and not re.search(r"\bchi nhánh\b", low):
        return False
    place_nouns = (
        "quán ăn", "quán", "ăn gì", "đồ ăn", "nhà hàng", "cơm", "phở", "bún",
        "bánh mì", "lẩu", "nướng", "cafe", "cà phê", "trà sữa", "hiệu thuốc",
        "nhà thuốc", "cây xăng", "siêu thị", "cây atm", "atm", "địa điểm", "chỗ ăn",
        "restaurant", "food", "coffee", "pharmacy",
    )
    intent_kws = (
        "tìm", "gần", "quanh", "xung quanh", "ở đâu", "có quán", "gợi ý",
        "find", "near", "nearby", "around",
    )
    has_noun = any(n in low for n in place_nouns)
    has_intent = any(k in low for k in intent_kws)
    return has_noun and has_intent


def parse_place_query(text: str) -> Tuple[str, str]:
    """Extract (what_to_find, near_location) from Vietnamese/English user query."""
    clean = re.sub(r"[?!.]+$", "", (text or "").strip())

    # Pattern 1: "... gần/quanh/xung quanh/tại/ở <location>"
    m = re.search(
        r"(?:gần|quanh|xung quanh|khu vực|ở gần)\s+(.+)$",
        clean,
        flags=re.IGNORECASE,
    )
    what = clean
    near = ""
    if m:
        near_cand = m.group(1).strip()
        prefix = clean[: m.start()].strip()
        # Handle "Gần <location> có quán cafe nào không"
        if not prefix or prefix.lower() in ("ở", "tại"):
            m2 = re.search(r"^(?:ở\s+|tại\s+)?(.+?)\s+(?:có|tìm)\s+(.+?)(?:\s+nào(?:\s+ngon|\s+không)?)?$", near_cand, flags=re.IGNORECASE)
            if m2:
                near = m2.group(1).strip()
                what = m2.group(2).strip()
            else:
                near = near_cand
        else:
            what = prefix
            near = re.sub(r"\s+(?:nào(?:\s+ngon|\s+không|\s+đẹp|\s+tốt)?|không|ạ|nhé|nha|với|giúp tôi|cho tôi).*$", "", near_cand, flags=re.IGNORECASE).strip()

    # Strip conversational filler from `what`
    what = re.sub(
        r"^(?:hãy\s+)?(?:tìm|kiếm|gợi ý|cho tôi|tìm giúp tôi|xem)\s+(?:cho tôi\s+)?",
        "",
        what,
        flags=re.IGNORECASE,
    ).strip()
    what = re.sub(
        r"\s+(?:ở|tại|nào|ngon|giúp tôi|cho tôi|với|nhé|nha|không|ạ)+$",
        "",
        what,
        flags=re.IGNORECASE,
    ).strip()

    if not what or what.lower() in ("ở", "tại", "gần", "quanh"):
        what = "quán ăn"

    # Normalize self-reference locations to "" (meaning current OwnTracks GPS)
    near_low = near.lower().strip()
    self_refs = {
        "", "tôi", "mình", "em", "anh", "đây", "vị trí của tôi",
        "vị trí hiện tại", "chỗ tôi", "chỗ mình", "chỗ này", "me", "here", "my location",
    }
    if near_low in self_refs or any(near_low.startswith(sr + " ") for sr in ("tôi ", "đây ", "mình ")):
        near = ""

    return what, near


def _get_google_maps_key() -> str:
    k = os.environ.get("GOOGLE_MAPS_API_KEY", "").strip()
    if k:
        return k
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = 'google_maps_api_key'").fetchone()
        if row and row["value"]:
            return str(row["value"]).strip()
    except Exception:
        pass
    finally:
        conn.close()
    return ""


async def resolve_anchor_location(near_place: str = "") -> Dict[str, Any]:
    """Resolve either user's latest OwnTracks GPS point, saved_places fallback, or a named place."""
    if not (near_place or "").strip():
        def _load_latest_gps_or_saved():
            conn = get_db_connection()
            try:
                r = conn.execute(
                    "SELECT date, time, lat, lon, place_name FROM location_points ORDER BY tst DESC, id DESC LIMIT 1"
                ).fetchone()
                if r:
                    return ("gps", dict(r))
                sp = conn.execute(
                    "SELECT name, lat, lon FROM saved_places ORDER BY CASE WHEN LOWER(name) LIKE '%home%' OR LOWER(name) LIKE '%nha%' OR LOWER(name) LIKE '%nhà%' THEN 0 ELSE 1 END, id ASC LIMIT 1"
                ).fetchone()
                if sp:
                    return ("saved", dict(sp))
                return (None, None)
            finally:
                conn.close()

        kind_src, row = await asyncio.to_thread(_load_latest_gps_or_saved)

        if not row:
            return {
                "ok": False,
                "error": (
                    "Chưa có dữ liệu vị trí GPS từ OwnTracks trên iPhone.\n"
                    "Bạn có thể gửi ghim vị trí (Location) trực tiếp trên Telegram hoặc hỏi kèm địa điểm (vd: \"Tìm quán ăn gần Bách Khoa\")."
                ),
            }

        if kind_src == "saved":
            return {
                "ok": True,
                "lat": float(row["lat"]),
                "lon": float(row["lon"]),
                "label": str(row.get("name") or "Địa điểm đã lưu"),
                "is_gps": False,
            }

        lat = float(row["lat"])
        lon = float(row["lon"])
        label = str(row["place_name"] or "").strip()
        if not label:
            try:
                client = _get_places_client()
                r = await client.get(
                    "https://nominatim.openstreetmap.org/reverse",
                    params={"format": "json", "lat": lat, "lon": lon, "zoom": 16, "accept-language": "vi"},
                    timeout=8.0,
                )
                if r.status_code == 200:
                    addr = r.json().get("address") or {}
                    parts = [
                        addr.get("road") or addr.get("neighbourhood") or addr.get("quarter") or "",
                        addr.get("suburb") or addr.get("city_district") or addr.get("town") or "",
                        addr.get("city") or addr.get("state") or "",
                    ]
                    label = ", ".join(p for p in parts if p)
            except Exception:
                pass
        if not label:
            label = f"{lat:.4f}, {lon:.4f}"

        return {
            "ok": True,
            "lat": lat,
            "lon": lon,
            "label": label,
            "is_gps": True,
            "gps_time": f"{row['time']} {row['date']}",
        }

    # Named location: check saved_places first
    norm_q = _strip_accents(near_place)

    def _load_saved_places():
        conn = get_db_connection()
        try:
            return [dict(r) for r in conn.execute("SELECT name, lat, lon FROM saved_places").fetchall()]
        except Exception:
            return []
        finally:
            conn.close()

    for r in await asyncio.to_thread(_load_saved_places):
        if norm_q in _strip_accents(str(r["name"])):
            return {
                "ok": True,
                "lat": float(r["lat"]),
                "lon": float(r["lon"]),
                "label": str(r["name"]),
                "is_gps": False,
            }

    # Geocode via Nominatim
    try:
        client = _get_places_client()
        r = await client.get(
            "https://nominatim.openstreetmap.org/search",
            params={
                "q": f"{near_place}, Việt Nam",
                "format": "json",
                "limit": 1,
                "countrycodes": "vn",
                "accept-language": "vi",
            },
            timeout=10.0,
        )
        if r.status_code == 200 and r.json():
            item = r.json()[0]
            disp = str(item.get("display_name") or near_place).split(",")
            short_label = ", ".join(p.strip() for p in disp[:3] if p.strip())
            return {
                "ok": True,
                "lat": float(item["lat"]),
                "lon": float(item["lon"]),
                "label": short_label or near_place,
                "is_gps": False,
            }
    except Exception as e:
        logger.warning(f"[Places] Geocode error for '{near_place}': {e}")

    return {"ok": False, "error": f"Không tìm được tọa độ cho địa điểm \"{near_place}\". Bạn thử ghi rõ tên đường/quận hơn nhé."}


def _map_amenity_regex(what: str) -> str:
    low = _strip_accents(what)
    if any(k in low for k in ("cafe", "ca phe", "coffee", "tra sua")):
        return "cafe|ice_cream"
    if any(k in low for k in ("thuoc", "pharmacy")):
        return "pharmacy"
    if "atm" in low or "ngan hang" in low:
        return "atm|bank"
    if "xang" in low:
        return "fuel"
    if "sieu thi" in low or "tap hoa" in low:
        return "supermarket|convenience"
    return "restaurant|fast_food|food_court|cafe"


async def _search_google_places(what: str, lat: float, lon: float, radius_m: int, api_key: str) -> List[Dict[str, Any]]:
    url = "https://places.googleapis.com/v1/places:searchText"
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": api_key,
        "X-Goog-FieldMask": (
            "places.displayName,places.formattedAddress,places.location,"
            "places.rating,places.userRatingCount,places.googleMapsUri,places.currentOpeningHours.openNow"
        ),
    }
    body = {
        "textQuery": what,
        "languageCode": "vi",
        "maxResultCount": 8,
        "locationBias": {
            "circle": {
                "center": {"latitude": lat, "longitude": lon},
                "radius": float(radius_m),
            }
        },
    }
    client = _get_places_client()
    res = await client.post(url, headers=headers, json=body, timeout=12.0)
    if res.status_code != 200:
        raise RuntimeError(f"Google Places HTTP {res.status_code}")
    places = res.json().get("places") or []

    out: List[Dict[str, Any]] = []
    for p in places:
        loc = p.get("location") or {}
        plat = loc.get("latitude")
        plon = loc.get("longitude")
        if plat is None or plon is None:
            continue
        name = str(((p.get("displayName") or {}).get("text")) or "").strip()
        if not name:
            continue
        dist_m = _haversine_m(lat, lon, float(plat), float(plon))
        out.append({
            "name": name,
            "address": str(p.get("formattedAddress") or "").strip(),
            "lat": float(plat),
            "lon": float(plon),
            "distance_m": dist_m,
            "rating": p.get("rating"),
            "rating_count": p.get("userRatingCount"),
            "open_now": (p.get("currentOpeningHours") or {}).get("openNow"),
            "maps_url": str(p.get("googleMapsUri") or f"https://www.google.com/maps/search/?api=1&query={plat},{plon}"),
        })
    out.sort(key=lambda x: x["distance_m"])
    return out


async def _search_osm_places(what: str, lat: float, lon: float, radius_m: int) -> List[Dict[str, Any]]:
    amenity_re = _map_amenity_regex(what)
    # Bounding box ~0.025 deg (~2.7 km) for Nominatim
    d_lat = radius_m / 111000.0
    d_lon = radius_m / (111000.0 * max(0.2, math.cos(math.radians(lat))))
    viewbox = f"{lon - d_lon},{lat + d_lat},{lon + d_lon},{lat - d_lat}"

    overpass_q = (
        f"[out:json][timeout:10];"
        f"("
        f'nwr(around:{radius_m},{lat},{lon})["amenity"~"{amenity_re}"]["name"];'
        f");out center 35;"
    )

    async def _call_nominatim():
        client = _get_places_client()
        r = await client.get(
            "https://nominatim.openstreetmap.org/search",
            params={
                "q": what,
                "format": "json",
                "bounded": 1,
                "viewbox": viewbox,
                "limit": 12,
                "addressdetails": 1,
                "accept-language": "vi",
            },
            timeout=10.0,
        )
        return r.json() if r.status_code == 200 else []

    async def _call_overpass():
        client = _get_places_client()
        r = await client.post("https://overpass-api.de/api/interpreter", data={"data": overpass_q}, timeout=12.0)
        return (r.json().get("elements") or []) if r.status_code == 200 else []

    nom_res, ov_res = await asyncio.gather(_call_nominatim(), _call_overpass(), return_exceptions=True)

    candidates: List[Dict[str, Any]] = []
    kw_norm = _strip_accents(what)
    generic_terms = {"quan an", "nha hang", "do an", "an gi", "quan", "quan cafe", "ca phe", "cafe", "hieu thuoc", "sieu thi"}
    specific_tokens = [t for t in kw_norm.split() if len(t) >= 2 and kw_norm not in generic_terms]

    if isinstance(nom_res, list):
        for item in nom_res:
            name = str(item.get("name") or "").strip()
            if not name:
                disp = str(item.get("display_name") or "").split(",")[0].strip()
                name = disp
            if not name:
                continue
            plat = float(item["lat"])
            plon = float(item["lon"])
            addr = item.get("address") or {}
            short_addr = ", ".join(
                p for p in [addr.get("house_number", ""), addr.get("road", ""), addr.get("suburb", "")] if p
            ).strip(", ")
            dist_m = _haversine_m(lat, lon, plat, plon)
            if dist_m <= radius_m * 1.5:
                candidates.append({
                    "name": name,
                    "address": short_addr,
                    "lat": plat,
                    "lon": plon,
                    "distance_m": dist_m,
                    "cuisine": "",
                    "maps_url": f"https://www.google.com/maps/search/?api=1&query={quote_plus(name)}+{plat}%2C{plon}",
                })

    if isinstance(ov_res, list):
        for el in ov_res:
            tags = el.get("tags") or {}
            name = str(tags.get("name") or "").strip()
            if not name:
                continue
            plat = float(el.get("lat") or (el.get("center") or {}).get("lat") or 0)
            plon = float(el.get("lon") or (el.get("center") or {}).get("lon") or 0)
            if not plat or not plon:
                continue
            street = str(tags.get("addr:street") or "").strip()
            hnum = str(tags.get("addr:housenumber") or "").strip()
            short_addr = " ".join(p for p in (hnum, street) if p)
            cuisine = str(tags.get("cuisine") or "").replace("_", " ").strip()
            dist_m = _haversine_m(lat, lon, plat, plon)
            candidates.append({
                "name": name,
                "address": short_addr,
                "lat": plat,
                "lon": plon,
                "distance_m": dist_m,
                "cuisine": cuisine,
                "maps_url": f"https://www.google.com/maps/search/?api=1&query={quote_plus(name)}+{plat}%2C{plon}",
            })

    # Deduplicate by normalized name + proximity
    deduped: List[Dict[str, Any]] = []
    for c in candidates:
        c_norm = _strip_accents(c["name"])
        dup = False
        for ex in deduped:
            if _strip_accents(ex["name"]) == c_norm and _haversine_m(ex["lat"], ex["lon"], c["lat"], c["lon"]) < 60:
                dup = True
                break
        if not dup:
            hay = _strip_accents(f"{c['name']} {c.get('cuisine', '')}")
            score = sum(1 for tok in specific_tokens if tok in hay)
            c["_match_score"] = score
            deduped.append(c)

    deduped.sort(key=lambda x: (-x.get("_match_score", 0), x["distance_m"]))
    return deduped[:8]


async def search_places_near(what: str, lat: float, lon: float, radius_m: int = 2000) -> Tuple[List[Dict[str, Any]], str]:
    g_key = await asyncio.to_thread(_get_google_maps_key)
    if g_key:
        try:
            res = await _search_google_places(what, lat, lon, radius_m, g_key)
            if res:
                return res, "google_places"
        except Exception as e:
            logger.warning(f"[Places] Google Places fallback to OSM: {e}")

    osm_res = await _search_osm_places(what, lat, lon, radius_m)
    return osm_res, "osm"


async def search_and_format_places_for_telegram(text: str) -> str:
    what, near_place = parse_place_query(text)
    anchor = await resolve_anchor_location(near_place)
    if not anchor.get("ok"):
        return str(anchor.get("error") or "Không xác định được vị trí tìm kiếm.")

    lat = float(anchor["lat"])
    lon = float(anchor["lon"])
    label = str(anchor["label"])
    places, engine = await search_places_near(what, lat, lon, radius_m=2000)

    gmaps_overview = f"https://www.google.com/maps/search/{quote_plus(what)}/@{lat:.6f},{lon:.6f},15z"
    gps_note = f" (GPS lúc {anchor['gps_time']})" if anchor.get("is_gps") and anchor.get("gps_time") else ""

    lines = [
        f"🗺️ Tìm \"{what}\" quanh {label}{gps_note}:",
        "",
    ]

    if not places:
        lines.append("Chưa thấy quán nào khớp trực tiếp trên bản đồ dữ liệu mở trong bán kính 2 km.")
        lines.append(f"👉 Bấm mở Google Maps quanh đây:\n{gmaps_overview}")
        return "\n".join(lines)

    for idx, p in enumerate(places[:6], start=1):
        dist_txt = _format_distance(float(p["distance_m"]))
        rating_txt = ""
        if p.get("rating"):
            cnt = f" ({p['rating_count']})" if p.get("rating_count") else ""
            rating_txt = f" | ⭐ {p['rating']}{cnt}"
        open_txt = ""
        if p.get("open_now") is True:
            open_txt = " • Đang mở"
        elif p.get("open_now") is False:
            open_txt = " • Đã đóng"

        lines.append(f"{idx}. {p['name']} (cách {dist_txt}{rating_txt}{open_txt})")
        if p.get("address"):
            lines.append(f"   📍 {p['address']}")
        elif p.get("cuisine"):
            lines.append(f"   🍽️ {p['cuisine']}")
        lines.append(f"   🔗 {p['maps_url']}")

    lines.extend(["", f"👉 Xem tất cả trên Google Maps:\n{gmaps_overview}"])
    return "\n".join(lines).replace("**", "").strip()


_resolve_anchor = resolve_anchor_location
