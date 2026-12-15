import hashlib
import hmac
import secrets
from typing import Any, Dict, List, Optional, Tuple


def _hash_pin(pin: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), bytes.fromhex(salt), 100_000).hex()
    return f"pbkdf2_sha256${salt}${dk}"


def _verify_pin(input_pin: str, stored_pin: str) -> bool:
    inp = (input_pin or "").strip()
    st = (stored_pin or "").strip()
    if not st:
        return True
    if st.startswith("pbkdf2_sha256$"):
        parts = st.split("$", 2)
        if len(parts) != 3:
            return False
        _, salt_hex, expected_hex = parts
        try:
            dk = hashlib.pbkdf2_hmac("sha256", inp.encode("utf-8"), bytes.fromhex(salt_hex), 100_000).hex()
            return hmac.compare_digest(dk, expected_hex)
        except Exception:
            return False
    return hmac.compare_digest(inp, st)
