import asyncio
import json
import os
import re
import logging
from typing import List, Dict, Any, Tuple, Optional
from app.database import get_db_connection
from app.ai.llm_client import call_gemini_categorizer, call_openai_categorizer, call_openrouter_json_async
from app.ai.ai_tools import lookup_nearby_place_for_tx, _strip_vn_accents
from app.core.data_audit import (
    INCOME_ONLY_CATEGORIES as _INCOME_ONLY_CATEGORIES,
    EXPENSE_ONLY_CATEGORIES as _EXPENSE_ONLY_CATEGORIES,
    _NOISE_RULE_TOKENS,
    _BLOCKED_RULE_PATTERNS,
    _is_poisoned_rule_pattern,
    _fold_text,
)

logger = logging.getLogger(__name__)


def is_category_compatible(trans_type: str, category: str) -> bool:
    """Ensure income-only and expense-only categories never cross transaction type boundaries."""
    t = str(trans_type or "expense").strip().lower()
    cat = str(category or "").strip()
    if not cat or cat in ("Other", "Internal Transfer", "Chuyển khoản nội bộ", "Transfer"):
        return True
    if t == "income" and cat in _EXPENSE_ONLY_CATEGORIES:
        return False
    if t == "expense" and cat in _INCOME_ONLY_CATEGORIES:
        return False
    return True


def is_poisoned_rule_pattern(pattern: str) -> bool:
    """Return True for overly generic bank/transfer tokens or personal name noise patterns."""
    return _is_poisoned_rule_pattern(pattern)

# Heuristic patterns for Vietnamese transactions
# (Pattern regex, Category, Confidence)
VIETNAMESE_PATTERNS: List[Tuple[str, str, float]] = [
    # 1. Food & Beverage
    (r'(highlands|coffee|cafe|the coffee house|starbucks|phuc long|phúc long|trung nguyen|katinat|cheesecake)', 'Beverage', 0.95),
    (r'(tra sua|trà sữa|ding tea|gong cha|tocotoco|koi the|mixue|tiger sugar)', 'Beverage', 0.95),
    (r'(bia |beer|pub|bar|nhau |nhậu)', 'Beverage', 0.90),
    (r'(antrandainghia|an tran dai nghia)', 'Food', 0.99),
    (r'(shopeefood|baemin|grabfood|befood|foody|loship)', 'Food', 0.98),
    (r'(kfc|lotteria|jollibee|mcdonald|texas chicken|pizza|domino|hut|burger)', 'Food', 0.95),
    (r'(com tam|cơm tấm|pho |phở |bun |bún |banh mi|bánh mì|an trua|ăn trưa|an sang|ăn sáng|an toi|ăn tối)', 'Food', 0.92),
    (r'(nha hang|nhà hàng|quan an|quán ăn|lau |lẩu|nuong|nướng|bbq|haidilao|gogi|kichi)', 'Food', 0.93),

    # 2. Shopping
    (r'(wincommerce|winmart|maxvalu|coopmart|co.op|bach hoa xanh|bách hoá xanh|big c|tops market|mega market|lotte mart|aeon)', 'Shopping', 0.98),
    (r'(circle k|circlek|7-eleven|family mart|ministop|gs25|bs mart)', 'Shopping', 0.98),
    (r'(shopee|lazada|tiki|tiktok shop|sendo)', 'Shopping', 0.96),
    (r'(uniqlo|zara|h&m|canifa|yame|routine|coolmate|owen|viettien)', 'Shopping', 0.92),
    (r'(the gioi di dong|tgdd|fpt shop|cellphones|hoang ha|di dong viet|phong vu)', 'Shopping', 0.92),
    (r'(my pham|mỹ phẩm|hasaki|guardian|watsons|innisfree|the face shop)', 'Shopping', 0.92),
    (r'(sieu thi|siêu thị|mua sam|mua sắm|tap hoa|tạp hoá)', 'Shopping', 0.88),

    # 3. Transport
    (r'(grab(?!food)|be(?!food)|xanh sm|gojek|uber)', 'Transport', 0.96),
    (r'(mai linh|vina sun|taxiam|taxi)', 'Transport', 0.94),
    (r'(xang|xăng|petrolimex|pvoil|caltex|do xang|đổ xăng)', 'Transport', 0.95),
    (r'(vietnam airlines|vietjet|bamboo|airasia|ve may bay|vé máy bay)', 'Transport', 0.96),
    (r'(ve tau|vé tàu|ve xe|vé xe|phuong trang|thanh buoi|vexere)', 'Transport', 0.95),
    (r'(gui xe|gửi xe|giu xe|giữ xe|phi do xe|phí đỗ xe|rua xe|rửa xe)', 'Transport', 0.92),
    (r'(epass|vetc|thu phi khong dung|phí cầu đường|bot )', 'Transport', 0.95),

    # 4. Bills & Utilities
    (r'(tien dien|tiền điện|evn|dien luc|điện lực)', 'Bills & Utilities', 0.98),
    (r'(tien nuoc|tiền nước|cap nuoc|cấp nước|hawaco|sawaco)', 'Bills & Utilities', 0.98),
    (r'(internet|vnpt|viettel telecom|fpt telecom|cap quang|truyen hinh|truyền hình)', 'Bills & Utilities', 0.95),
    (r'(nap dt|nạp đt|topup|vina|mobi|viettel pay|nap tien dien thoai)', 'Bills & Utilities', 0.93),

    # 5. Health
    (r'(benh vien|bệnh viện|phong kham|phòng khám|nha khoa|rang ham mat)', 'Health', 0.95),
    (r'(pharmacity|long chau|long châu|an khang|nha thuoc|nhà thuốc|thuoc |thuốc )', 'Health', 0.95),
    (r'(xet nghiem|xét nghiệm|kham benh|khám bệnh|tiem chung|tiêm chủng)', 'Health', 0.92),
    (r'(bao hiem|bảo hiểm|manulife|prudential|dai-ichi|chubb|aia)', 'Health', 0.90),

    # 6. Entertainment
    (r'(netflix|spotify|youtube premium|apple\.com/bill|itunes|google play|steam|playstation|nintendo)', 'Entertainment', 0.96),
    (r'(cgv|lotte cinema|bhd|galaxy cinema|rap chieu phim|rạp chiếu phim|xem phim)', 'Entertainment', 0.95),
    (r'(khach san|khách sạn|hotel|resort|homestay|booking\.com|agoda|traveloka|klook)', 'Entertainment', 0.93),
    (r'(du lich|du lịch|tour|ve tham quan|vé tham quan)', 'Entertainment', 0.92),

    # 7. Robotics & Electronics
    (r'(arduino|esp32|stm32|pcb|linh kien|linh kiện|banlinhkien|hshop|nshop|thegioiic|sensor|servo|motor|robot|mechatronics|jlcpcb|lcsc|digikey|mouser)', 'Robotics', 0.95),

    # 8. Invest & Savings
    (r'(vao tk tich luy|tich luy nh u y|tk tich luy|tích luỹ|tich luy)', 'Invest & Savings', 0.99),
    (r'(tiet kiem|tiết kiệm|gui tiet kiem|gửi tiết kiệm|so tiet kiem)', 'Invest & Savings', 0.96),
    (r'(chung khoan|chứng khoán|vps|ssi|vndirect|tcbs|hsc|mirae asset)', 'Invest & Savings', 0.95),
    (r'(mua vang|vàng|pnj|doji|sjc|bao tin minh chau)', 'Invest & Savings', 0.92),
    (r'(binance|remitano|crypto|bybit|okx)', 'Invest & Savings', 0.92),

    # 9. Income
    (r'(luong|lương|salary|payroll|tra luong|trả lương|thuong|thưởng|bonus|hoa hong|hoa hồng|commission)', 'Salary & Income', 0.98),
    (r'(hoan tien|hoàn tiền|cashback|refund)', 'Refund / Excluded', 0.94),
    (r'(lai tien gui|lãi tiền gửi|lai tiet kiem)', 'Other', 0.92),
]

def load_user_rules() -> Dict[str, str]:
    """Loads custom user pattern -> category rules from database."""
    conn = get_db_connection()
    try:
        cursor = conn.cursor() if hasattr(conn, "cursor") else conn
        cursor.execute("SELECT pattern, category FROM user_rules")
        rules = {row["pattern"].lower(): row["category"] for row in cursor.fetchall() if row["pattern"]}
        return rules
    except Exception as _exc:
        logger.debug("load_user_rules failed: %s", _exc)
        return {}
    finally:
        conn.close()


def load_category_rules() -> List[Tuple[str, str]]:
    """Loads weighted category_rules ordered by hit_count DESC (guarded if table missing)."""
    conn = get_db_connection()
    try:
        cursor = conn.cursor() if hasattr(conn, "cursor") else conn
        cursor.execute("SELECT pattern, category FROM category_rules ORDER BY hit_count DESC, id DESC")
        return [
            (str(row["pattern"]).strip().lower(), str(row["category"]).strip())
            for row in cursor.fetchall()
            if row["pattern"] and row["category"]
        ]
    except Exception as _exc:
        logger.debug("load_category_rules failed: %s", _exc)
        return []
    finally:
        conn.close()


def load_entity_aliases() -> Dict[str, str]:
    """Loads alias -> canonical_name mappings from entity_aliases (guarded if table missing)."""
    conn = get_db_connection()
    try:
        cursor = conn.cursor() if hasattr(conn, "cursor") else conn
        cursor.execute("SELECT alias, canonical_name FROM entity_aliases")
        aliases: Dict[str, str] = {}
        for row in cursor.fetchall():
            al = str(row["alias"] or "").strip()
            canon = str(row["canonical_name"] or "").strip()
            if al and canon:
                aliases[al.lower()] = canon
        return aliases
    except Exception as _exc:
        logger.debug("load_entity_aliases failed: %s", _exc)
        return {}
    finally:
        conn.close()


def resolve_entity_alias(conn: Any, raw_name: str) -> str:
    """Resolves a raw person/merchant alias to its canonical_name if saved in entity_aliases."""
    cleaned = str(raw_name or "").strip()
    if not cleaned:
        return ""
    folded = _strip_vn_accents(cleaned).lower()
    try:
        rows = conn.execute("SELECT alias, canonical_name FROM entity_aliases").fetchall()
        for row in rows:
            al = str(row["alias"] or "").strip()
            canon = str(row["canonical_name"] or "").strip()
            if not al or not canon:
                continue
            if al.lower() == cleaned.lower() or _strip_vn_accents(al).lower() == folded:
                return canon
    except Exception as _exc:
        logger.debug("resolve_entity_alias failed: %s", _exc)
    return cleaned


def _infer_category_from_location_hint(hint: Any) -> Optional[Tuple[str, float]]:
    """Infers a plausible expense category from a nearby Google Place / commute hint."""
    if not hint:
        return None
    if isinstance(hint, dict):
        text = f"{hint.get('place_name', '')} {hint.get('category', '')} {hint.get('label', '')}".strip().lower()
    else:
        text = str(hint).strip().lower()
    if not text:
        return None
    folded = _strip_vn_accents(text)
    if any(k in folded for k in ("coffee", "cafe", "highlands", "phuc long", "starbucks", "katinat", "tea", "tra sua", "bakery")):
        return ("Beverage", 0.8)
    if any(k in folded for k in ("restaurant", "food", "pho", "bun", "com", "lau", "nuong", "quanan", "quan an", "bistro", "pizza", "kfc", "mcdonald", "lotteria")):
        return ("Food", 0.78)
    if any(k in folded for k in ("grab", "xang", "petrol", "gas station", "tram xang", "parking", "bai xe", "bus", "station", "ga ", "airport")):
        return ("Transport", 0.78)
    if any(k in folded for k in ("mart", "circle k", "gs25", "winmart", "supermarket", "mall", "shop", "store", "pharmacy", "nha thuoc")):
        return ("Shopping", 0.76)
    return None


def categorize_single_transaction(
    trans: Dict[str, Any],
    user_rules: Dict[str, str],
    category_rules: Optional[List[Tuple[str, str]]] = None,
    entity_aliases: Optional[Dict[str, str]] = None,
    location_hint: Any = None,
) -> Tuple[str, float]:
    """
    Applies Layer 1 (weighted category_rules & user_rules), alias expansion,
    Layer 2 (Heuristics), and optional nearby place context hint.
    Returns (category_name, confidence).
    """
    desc = (str(trans.get("description") or "") + " " + str(trans.get("raw_description") or "")).lower()
    if entity_aliases:
        extra_terms: List[str] = []
        for alias_l, canon in entity_aliases.items():
            if alias_l and alias_l in desc:
                extra_terms.append(canon.lower())
        if extra_terms:
            desc = desc + " " + " ".join(extra_terms)

    trans_type = trans.get("type", "expense")

    # Layer 1a: Weighted category_rules (most-frequently reinforced rules win)
    if category_rules:
        for pattern, cat in category_rules:
            if pattern and pattern in desc and not is_poisoned_rule_pattern(pattern) and is_category_compatible(trans_type, cat):
                return cat, 1.0

    # Layer 1b: Legacy user_rules
    for pattern, cat in user_rules.items():
        if pattern and pattern in desc and not is_poisoned_rule_pattern(pattern) and is_category_compatible(trans_type, cat):
            return cat, 1.0

    # If it's an income transaction, match income categories first
    if trans_type == "income":
        for pat, cat, conf in VIETNAMESE_PATTERNS:
            if cat in ['Salary & Income', 'Other', 'Refund / Excluded']:
                if re.search(pat, desc, re.IGNORECASE):
                    return cat, conf
        return "Other", 0.7

    # Layer 2: Built-in Vietnamese Heuristic Patterns
    best_cat = "Other"
    best_conf = 0.3
    for pat, cat, conf in VIETNAMESE_PATTERNS:
        if cat not in ['Salary & Income', 'Other', 'Refund / Excluded'] and is_category_compatible(trans_type, cat):
            if re.search(pat, desc, re.IGNORECASE):
                best_cat, best_conf = cat, conf
                break

    # Layer 2b: Boost low-confidence expense with nearby location hint if available
    hint = location_hint if location_hint is not None else trans.get("location_hint")
    if hint and (best_cat in ("Other", "Khác") or best_conf < 0.75):
        hinted = _infer_category_from_location_hint(hint)
        if hinted and hinted[1] > best_conf and is_category_compatible(trans_type, hinted[0]):
            return hinted

    if not is_category_compatible(trans_type, best_cat):
        return "Other", min(best_conf, 0.5)
    return best_cat, best_conf


async def batch_categorize_transactions(
    transactions: List[Dict[str, Any]],
    use_ai: bool = True
) -> List[Dict[str, Any]]:
    """
    Categorizes a batch of transactions using:
    1. Weighted Category Rules & User Rules (with entity_aliases expansion)
    2. Heuristics + Commute/Location Hints
    3. AI LLM (Gemini / OpenAI / OpenRouter) for low confidence (< 0.75) or 'Other'/'Khác'
    """
    def _prepare_batch_sync():
        u_rules = load_user_rules()
        c_rules = load_category_rules()
        e_aliases = load_entity_aliases()
        conn = get_db_connection()
        try:
            c = conn.cursor()
            c.execute("SELECT name FROM categories")
            valid_cats = [row["name"] for row in c.fetchall()]
            c.execute("SELECT key, value FROM settings")
            cfg = {row["key"]: row["value"] for row in c.fetchall()}

            cat_out = []
            need_ai_out = []
            for t in transactions:
                t_copy = dict(t)
                if t_copy.get("is_manual_category", 0) == 1:
                    t_copy["ai_confidence"] = 1.0
                    cat_out.append(t_copy)
                    continue

                cat, conf = categorize_single_transaction(
                    t_copy,
                    u_rules,
                    category_rules=c_rules,
                    entity_aliases=e_aliases,
                )
                if (conf < 0.75 or cat in ("Other", "Khác")) and t_copy.get("type", "expense") == "expense":
                    tx_dt = str(t_copy.get("created_at") or t_copy.get("transaction_date") or "").strip()
                    if tx_dt:
                        hint = lookup_nearby_place_for_tx(conn, tx_dt)
                        if hint:
                            cat2, conf2 = categorize_single_transaction(
                                t_copy,
                                u_rules,
                                category_rules=c_rules,
                                entity_aliases=e_aliases,
                                location_hint=hint,
                            )
                            if conf2 > conf:
                                cat, conf = cat2, conf2
                                t_copy["location_hint"] = hint

                t_copy["category"] = cat
                t_copy["ai_confidence"] = conf
                if conf < 0.75 or cat in ("Other", "Khác"):
                    need_ai_out.append(t_copy)
                cat_out.append(t_copy)
            return valid_cats, cfg, cat_out, need_ai_out
        finally:
            conn.close()

    valid_categories, settings, categorized, needs_ai = await asyncio.to_thread(_prepare_batch_sync)

    # Layer 3: Call LLM if enabled and we have pending items (chunked <= 25 per batch)
    if use_ai and needs_ai:
        ai_provider = (settings.get("ai_provider") or "gemini").strip().lower()
        gemini_key = (settings.get("gemini_api_key") or os.environ.get("GEMINI_API_KEY") or "").strip()
        openai_key = (settings.get("openai_api_key") or os.environ.get("OPENAI_API_KEY") or "").strip()
        openrouter_key = (settings.get("openrouter_api_key") or os.environ.get("OPENROUTER_API_KEY") or "").strip()

        # Assign stable temporary lookup keys so newly-parsed statements (without DB `id`) map back reliably
        for pos, item in enumerate(needs_ai):
            existing_id = item.get("id")
            item["_cat_tmp_id"] = str(existing_id) if existing_id is not None else f"__tmp_{pos}"

        ai_results: List[Dict[str, Any]] = []
        chunk_size = 25
        for i in range(0, len(needs_ai), chunk_size):
            chunk = needs_ai[i:i + chunk_size]
            llm_chunk = [
                {**t, "id": t["_cat_tmp_id"]}
                for t in chunk
            ]
            chunk_res: List[Dict[str, Any]] = []
            if ai_provider == "gemini" and gemini_key:
                model = settings.get("gemini_model", "gemini-2.5-flash")
                chunk_res = await call_gemini_categorizer(llm_chunk, valid_categories, gemini_key, model)
            elif ai_provider in ["openai", "ollama"] and (openai_key or ai_provider == "ollama"):
                base_url = settings.get("ollama_endpoint", "http://localhost:11434/v1") if ai_provider == "ollama" else "https://api.openai.com/v1"
                model = settings.get("openai_model", "gpt-4o-mini")
                chunk_res = await call_openai_categorizer(llm_chunk, valid_categories, openai_key, base_url, model)
            elif openrouter_key:
                items_payload = [
                    {"id": t["_cat_tmp_id"], "description": t.get("description", ""), "amount": t.get("amount", 0), "type": t.get("type", "expense")}
                    for t in chunk
                ]
                sp = "You categorize Vietnamese bank transactions into valid categories. Return pure JSON: {\"items\": [{\"id\": ..., \"category\": \"...\", \"confidence\": 0.9}]}."
                up = f"Valid categories: {json.dumps(valid_categories, ensure_ascii=False)}\nTransactions:\n{json.dumps(items_payload, ensure_ascii=False)}"
                try:
                    or_res = await call_openrouter_json_async(sp, up, api_key=openrouter_key, feature="tx_categorizer", temperature=0.1)
                    raw_items = or_res.get("items") or or_res.get("data") or []
                    if isinstance(raw_items, list):
                        chunk_res = raw_items
                except Exception as exc:
                    logger.warning(f"[Categorizer] OpenRouter fallback error: {exc}")
            if chunk_res:
                ai_results.extend(chunk_res)

        # Merge AI results back with case-insensitive category matching
        if ai_results:
            valid_map = {str(cat).strip().lower(): str(cat).strip() for cat in valid_categories}
            ai_map = {str(res.get("id")): res for res in ai_results if isinstance(res, dict) and res.get("id") is not None}
            for item in categorized:
                lookup_key = item.pop("_cat_tmp_id", None)
                if lookup_key is None and item.get("id") is not None:
                    lookup_key = str(item.get("id"))
                if lookup_key is not None and lookup_key in ai_map:
                    ai_cat_raw = str(ai_map[lookup_key].get("category") or "").strip()
                    ai_cat = valid_map.get(ai_cat_raw.lower())
                    if ai_cat in ("Khác", "Chưa phân loại", "Uncategorized"):
                        ai_cat = "Other" if "Other" in valid_categories else ai_cat
                    ai_conf = ai_map[lookup_key].get("confidence", 0.9)
                    if ai_cat and is_category_compatible(item.get("type", "expense"), ai_cat):
                        item["category"] = ai_cat
                        item["ai_confidence"] = float(ai_conf)
        else:
            for item in categorized:
                item.pop("_cat_tmp_id", None)

    return categorized

def _extract_rule_pattern(description: str) -> str:
    """Extracts a normalized 1-2 word merchant pattern while filtering bank noise & personal names."""
    folded = _fold_text(description or "")
    cleaned = re.sub(r"[^a-z0-9\s]", " ", folded)
    words = []
    for raw_w in cleaned.split():
        w = raw_w.strip()
        if len(w) < 3:
            continue
        if w in _NOISE_RULE_TOKENS:
            continue
        if re.match(r"^(ft|523)\d+$", w) or re.match(r"^\d+$", w):
            continue
        if re.match(r"^(qalymb|appmb)\w*$", w):
            continue
        words.append(w)
    if not words:
        return ""
    candidate = " ".join(words[:2]) if len(words) >= 2 else (words[0] if len(words[0]) >= 4 else "")
    if not candidate or is_poisoned_rule_pattern(candidate):
        return ""
    return candidate


def learn_category_rule(description: str, category: str, conn: Any = None) -> str:
    """
    Upserts a learned merchant pattern -> category into category_rules (with hit_count)
    and legacy user_rules. Returns the extracted pattern (or "").
    """
    pattern = _extract_rule_pattern(description)
    cat = str(category or "").strip()
    if not pattern or not cat or cat in ("Other", "Internal Transfer", "Chuyển khoản nội bộ", "Refund / Excluded"):
        return ""

    owns_conn = conn is None
    if owns_conn:
        conn = get_db_connection()
    try:
        cursor = conn.cursor() if hasattr(conn, "cursor") else conn
        try:
            cursor.execute(
                """
                INSERT INTO category_rules (pattern, category, hit_count, updated_at)
                VALUES (?, ?, 1, CURRENT_TIMESTAMP)
                ON CONFLICT(pattern) DO UPDATE SET
                    category = excluded.category,
                    hit_count = category_rules.hit_count + 1,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (pattern, cat),
            )
        except Exception as _exc:
            logger.debug("Upsert category_rules failed: %s", _exc)
        try:
            cursor.execute(
                """
                INSERT INTO user_rules (pattern, category)
                VALUES (?, ?)
                ON CONFLICT(pattern) DO UPDATE SET category = excluded.category
                """,
                (pattern, cat),
            )
        except Exception as _exc:
            logger.debug("Upsert user_rules failed: %s", _exc)
        if owns_conn:
            conn.commit()
    finally:
        if owns_conn:
            conn.close()
    return pattern


def learn_user_rule(description: str, category: str):
    """
    Extracts a representative keyword/phrase from description and learns it as a user/category rule.
    """
    learn_category_rule(description, category)
