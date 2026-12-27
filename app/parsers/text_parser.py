import re
from typing import List, Dict, Any, Optional
from app.parsers.normalizer import parse_vietnamese_date, parse_vietnamese_amount, extract_merchant_summary

def parse_raw_text_statement(raw_text: str, default_month: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Parses arbitrary bank text, such as:
    - Multi-line copy/paste from mobile banking apps or web portals
    - SMS banking messages (Vietcombank, MB, Techcom, VPBank, etc.)
    - Tab or comma separated lines
    """
    lines = [l.strip() for l in raw_text.splitlines() if l.strip()]
    if not lines:
        return []

    date_regex = re.compile(r'(\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4})')
    # Amount with optional + or - or VND
    amt_regex = re.compile(r'([+-]?\s*\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{2})?\s*(?:VND|đ|Đ)?)')

    parsed = []

    for line in lines:
        date_match = date_regex.search(line)
        d_iso, m_iso, w_iso = parse_vietnamese_date(
            date_match.group(1) if date_match else None,
            default_month=default_month,
        )

        # Extract optional balance (`SD ...`) & ref_no before stripping account/noise prefixes
        sd_match = re.search(r'\bSD\s*[:=]?\s*([+-]?\d{1,3}(?:[.,]\d{3})+(?:[.,]\d{2})?|\d+)\b', line, re.IGNORECASE)
        extracted_balance = abs(parse_vietnamese_amount(sd_match.group(1))) if sd_match else None
        ref_match = re.search(r'\b(?:Ma\s*GD|Trace|Ref)\s*[:=#]?\s*([A-Za-z0-9._]{4,})\b|\b(FT\d{6,}|MBVCB\.\d+)\b', line, re.IGNORECASE)
        ref_no = (ref_match.group(1) or ref_match.group(2) or "").strip() if ref_match else ""

        amt_scan_line = line
        if date_match:
            amt_scan_line = amt_scan_line.replace(date_match.group(1), ' ')
        amt_scan_line = re.sub(
            r'\b(?:TK\s*\d+|SD\s*[:=]?\s*[+-]?[\d.,]+(?:\s*(?:VND|đ|Đ))?|luc\s*\d{1,2}:\d{2}(?::\d{2})?|(?:Ma\s*GD|Trace|Ref)\s*[:=#]?\s*[A-Za-z0-9._]+)\b',
            ' ',
            amt_scan_line,
            flags=re.IGNORECASE,
        )

        # Find amount candidates (preserving negative sign for debits, skipping bare years 2020-2029)
        candidates = []
        for m in re.finditer(r'[-+]?\s*\d{1,3}(?:[.,]\d{3})+(?:[.,]\d{2})?|[-+]?\b\d{4,9}\b', amt_scan_line):
            cand = m.group().strip()
            val = parse_vietnamese_amount(cand)
            if abs(val) < 1000:
                continue
            if 2020 <= abs(val) <= 2029 and "," not in cand and "." not in cand:
                continue
            candidates.append((cand, val))

        if not candidates:
            continue

        preferred = [c for c in candidates if c[0].startswith(("+", "-")) or "," in c[0] or "." in c[0]]
        primary_cand, primary_signed = preferred[0] if preferred else candidates[0]
        primary_amt = abs(primary_signed)

        lower = line.lower()
        if primary_cand.startswith('-'):
            is_income = False
        elif primary_cand.startswith('+'):
            is_income = True
        else:
            is_income = (
                any(k in lower for k in ['nhan tien', 'nhận tiền', 'gd co', 'ghi co', 'luong', 'lương', 'hoan tien'])
                or bool(re.search(r'(?:^|\s)\+\s*\d', lower))
            ) and not any(k in lower for k in ['gd no', 'ghi no', 'thanh toan', 'chuyen tien'])

        # Clean description
        desc = amt_scan_line
        for cand, _ in candidates:
            desc = desc.replace(cand, ' ')
        desc = re.sub(r'\b(?:VND|ND|TK|SD)\b|[đĐ:]', ' ', desc, flags=re.IGNORECASE)
        clean_desc = extract_merchant_summary(desc)

        fallback_bal = abs(candidates[1][1]) if len(candidates) > 1 else None
        parsed.append({
            "date": d_iso,
            "month": m_iso,
            "week": w_iso,
            "type": "income" if is_income else "expense",
            "amount": primary_amt,
            "description": clean_desc,
            "raw_description": line,
            "ref_no": ref_no,
            "balance": extracted_balance if extracted_balance is not None else fallback_bal
        })

    return parsed
