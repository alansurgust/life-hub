import io
import re
from typing import List, Dict, Any, Optional
from app.parsers.normalizer import parse_vietnamese_date, parse_vietnamese_amount, extract_merchant_summary

def parse_pdf_statement(content_bytes: bytes, default_month: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Parses PDF bank statements (VCB, MB, Techcombank, VPBank, ACB, etc.)
    Extracts text page by page, groups lines into transaction blocks starting with dates.
    """
    import pypdf
    reader = pypdf.PdfReader(io.BytesIO(content_bytes))
    full_text_lines = []

    for page in reader.pages:
        text = page.extract_text()
        if text:
            for line in text.splitlines():
                line_str = line.strip()
                if line_str:
                    full_text_lines.append(line_str)

    if not full_text_lines:
        return []

    # Regex to detect date at start of line: 01/10/2026, 01-10-2026, 01.10.2026, 2026-10-01
    date_regex = re.compile(r'^(\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|\d{4}[/.-]\d{1,2}[/.-]\d{1,2})')
    
    # Regex to detect currency amount like 100,000 or 1.000.000 or 1500000
    amount_regex = re.compile(r'[-+]?\b\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{2})?\b')

    transaction_blocks = []
    current_block = []
    footer_regex = re.compile(
        r'^(trang\s+\d+|page\s+\d+|số dư\s*(đầu|cuối)|tong\s*cong|tổng\s*cộng|total\b|ghi\s*chú|lưu\s*ý|cộng\s*phát\s*sinh)',
        re.IGNORECASE,
    )

    for line in full_text_lines:
        if footer_regex.match(line):
            if current_block:
                transaction_blocks.append(" ".join(current_block))
                current_block = []
            continue
        if date_regex.match(line):
            if current_block:
                transaction_blocks.append(" ".join(current_block))
            current_block = [line]
        else:
            if current_block:
                current_block.append(line)

    if current_block:
        transaction_blocks.append(" ".join(current_block))

    parsed_transactions = []

    for block in transaction_blocks:
        date_match = date_regex.search(block)
        if not date_match:
            continue

        raw_date = date_match.group(1)
        date_iso, month_iso, week_iso = parse_vietnamese_date(raw_date, default_month=default_month)

        # Remove date part from block
        remainder = block[date_match.end():].strip()

        # Extract ref_no and strip ref/account noise before scanning amounts
        ref_m = re.search(r'\b(FT\d{6,}|MBVCB\.\d+|TRACE\s*\d+)\b', remainder, re.IGNORECASE)
        ref_no = ref_m.group(1).strip() if ref_m else ""
        amt_scan_remainder = re.sub(
            r'\b(?:FT\d{6,}|MBVCB\.\d+|TRACE\s*\d+|TK\s*\d+)\b',
            ' ',
            remainder,
            flags=re.IGNORECASE,
        )

        # Find all amounts in the remainder (preserving negative-signed debits, skipping bare years 2020-2029)
        amounts_found = []
        for m in amount_regex.finditer(amt_scan_remainder):
            candidate = m.group()
            num = parse_vietnamese_amount(candidate)
            if abs(num) < 1000:
                continue
            if 2020 <= abs(num) <= 2029 and "," not in candidate and "." not in candidate:
                continue
            amounts_found.append((m.start(), m.end(), candidate, num))

        if not amounts_found:
            continue

        # Prefer signed or thousand-separated amounts over bare integer codes
        preferred = [a for a in amounts_found if a[2].startswith(("+", "-")) or "," in a[2] or "." in a[2]]
        primary_tuple = preferred[0] if preferred else amounts_found[0]
        primary_signed = primary_tuple[3]
        primary_amt = abs(primary_signed)
        balance = abs(amounts_found[-1][3]) if len(amounts_found) > 1 else None

        lower_block = block.lower()
        first_cand = primary_tuple[2].strip()
        if first_cand.startswith('-'):
            is_income = False
        elif first_cand.startswith('+'):
            is_income = True
        else:
            is_income = any(w in lower_block for w in [
                'ghi có', 'gd có', 'nhan tien', 'nhận tiền', 'luong', 'lương',
                'hoan tien', 'hoàn tiền', 'lai tiet kiem', 'credit'
            ]) and not any(w in lower_block for w in ['ghi nợ', 'gd nợ', 'debit'])

        # Build clean description by stripping out the detected date and amounts
        desc_text = remainder
        for _, _, raw_cand, _ in sorted(amounts_found, key=lambda x: -len(x[2])):
            desc_text = desc_text.replace(raw_cand, ' ')

        desc_clean = extract_merchant_summary(desc_text)

        parsed_transactions.append({
            "date": date_iso,
            "month": month_iso,
            "week": week_iso,
            "type": "income" if is_income else "expense",
            "amount": primary_amt,
            "description": desc_clean,
            "raw_description": block,
            "ref_no": ref_no,
            "balance": balance
        })

    return parsed_transactions
