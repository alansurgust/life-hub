import json
import os
import re
import logging
from typing import List, Dict, Any, Tuple
from app.database import get_db_connection
from app.ai.llm_client import call_gemini_categorizer, call_openai_categorizer, call_openrouter_json_async

logger = logging.getLogger(__name__)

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
    cursor = conn.cursor()
    cursor.execute("SELECT pattern, category FROM user_rules")
    rules = {row["pattern"].lower(): row["category"] for row in cursor.fetchall()}
    conn.close()
    return rules

def categorize_single_transaction(
    trans: Dict[str, Any],
    user_rules: Dict[str, str]
) -> Tuple[str, float]:
    """
    Applies Layer 1 (User Rules) and Layer 2 (Heuristics)
    Returns (category_name, confidence)
    """
    desc = (trans.get("description", "") + " " + trans.get("raw_description", "")).lower()
    trans_type = trans.get("type", "expense")

    # Layer 1: User custom rules (Learned memory)
    for pattern, cat in user_rules.items():
        if pattern in desc:
            return cat, 1.0

    # If it's an income transaction, match income categories first
    if trans_type == "income":
        for pat, cat, conf in VIETNAMESE_PATTERNS:
            if cat in ['Salary & Income', 'Other', 'Refund / Excluded']:
                if re.search(pat, desc, re.IGNORECASE):
                    return cat, conf
        return "Other", 0.7

    # Layer 2: Built-in Vietnamese Heuristic Patterns
    for pat, cat, conf in VIETNAMESE_PATTERNS:
        if cat not in ['Salary & Income', 'Other', 'Refund / Excluded']:
            if re.search(pat, desc, re.IGNORECASE):
                return cat, conf

    # Default fallback
    return "Other", 0.3

async def batch_categorize_transactions(
    transactions: List[Dict[str, Any]],
    use_ai: bool = True
) -> List[Dict[str, Any]]:
    """
    Categorizes a batch of transactions using:
    1. User Rules
    2. Heuristics
    3. AI LLM (Gemini / OpenAI) for transactions that ended up as 'Khác' or low confidence (< 0.75)
    """
    user_rules = load_user_rules()
    
    # Get available categories from database
    conn = get_db_connection()
    c = conn.cursor()
    c.execute("SELECT name FROM categories")
    valid_categories = [row["name"] for row in c.fetchall()]
    
    # Load settings for AI
    c.execute("SELECT key, value FROM settings")
    settings = {row["key"]: row["value"] for row in c.fetchall()}
    conn.close()

    categorized = []
    needs_ai = []

    for t in transactions:
        t_copy = dict(t)
        # If user explicitly set category manually already, keep it
        if t_copy.get("is_manual_category", 0) == 1:
            t_copy["ai_confidence"] = 1.0
            categorized.append(t_copy)
            continue

        cat, conf = categorize_single_transaction(t_copy, user_rules)
        t_copy["category"] = cat
        t_copy["ai_confidence"] = conf

        # If low confidence or classified as "Other", queue for AI
        if conf < 0.75 or cat in ("Other", "Khác"):
            needs_ai.append(t_copy)
        
        categorized.append(t_copy)

    # Layer 3: Call LLM if enabled and we have pending items (chunked <= 25 per batch)
    if use_ai and needs_ai:
        ai_provider = (settings.get("ai_provider") or "gemini").strip().lower()
        gemini_key = (settings.get("gemini_api_key") or os.environ.get("GEMINI_API_KEY") or "").strip()
        openai_key = (settings.get("openai_api_key") or os.environ.get("OPENAI_API_KEY") or "").strip()
        openrouter_key = (settings.get("openrouter_api_key") or os.environ.get("OPENROUTER_API_KEY") or "").strip()

        ai_results: List[Dict[str, Any]] = []
        chunk_size = 25
        for i in range(0, len(needs_ai), chunk_size):
            chunk = needs_ai[i:i + chunk_size]
            chunk_res: List[Dict[str, Any]] = []
            if ai_provider == "gemini" and gemini_key:
                model = settings.get("gemini_model", "gemini-2.5-flash")
                chunk_res = await call_gemini_categorizer(chunk, valid_categories, gemini_key, model)
            elif ai_provider in ["openai", "ollama"] and (openai_key or ai_provider == "ollama"):
                base_url = settings.get("ollama_endpoint", "http://localhost:11434/v1") if ai_provider == "ollama" else "https://api.openai.com/v1"
                model = settings.get("openai_model", "gpt-4o-mini")
                chunk_res = await call_openai_categorizer(chunk, valid_categories, openai_key, base_url, model)
            elif openrouter_key:
                items_payload = [
                    {"id": t.get("id", idx), "description": t.get("description", ""), "amount": t.get("amount", 0), "type": t.get("type", "expense")}
                    for idx, t in enumerate(chunk)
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
            ai_map = {res.get("id"): res for res in ai_results if isinstance(res, dict) and "id" in res}
            for item in categorized:
                item_id = item.get("id")
                if item_id in ai_map:
                    ai_cat_raw = str(ai_map[item_id].get("category") or "").strip()
                    ai_cat = valid_map.get(ai_cat_raw.lower())
                    if ai_cat in ("Khác", "Chưa phân loại", "Uncategorized"):
                        ai_cat = "Other" if "Other" in valid_categories else ai_cat
                    ai_conf = ai_map[item_id].get("confidence", 0.9)
                    if ai_cat:
                        item["category"] = ai_cat
                        item["ai_confidence"] = float(ai_conf)

    return categorized

def learn_user_rule(description: str, category: str):
    """
    Extracts a representative keyword/phrase from description and learns it as a user rule.
    """
    if not description or not category:
        return

    # Extract dominant merchant keyword
    cleaned = re.sub(r'[^a-zA-Z0-9\sáàảãạăắằẳẵặâấầẩẫậéèẻẽẹêếềểễệíìỉĩịóòỏõọôốồổỗộơớờởỡợúùủũụưứừửữựýỳỷỹỵđĐ]', ' ', description)
    words = [w.strip() for w in cleaned.split() if len(w.strip()) > 2]
    
    if not words:
        return

    # Take first 1-3 prominent words as pattern
    pattern = " ".join(words[:2]).lower()

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
    INSERT INTO user_rules (pattern, category)
    VALUES (?, ?)
    ON CONFLICT(pattern) DO UPDATE SET category = excluded.category
    """, (pattern, category))
    conn.commit()
    conn.close()
