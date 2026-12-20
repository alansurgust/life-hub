from __future__ import annotations

import base64
import hashlib
import os
from typing import Any, Dict, List, Optional, Sequence

from cryptography.fernet import Fernet, InvalidToken

from app.core.sync_helpers import is_secret_setting_key

ENCRYPTED_PREFIX = "enc:v1:"
_DEFAULT_KDF_SALT = b"lifehub-v3-secret-kdf-salt"


def get_master_secret() -> str:
    """Resolve the active secret key used to encrypt/decrypt stored credentials."""
    for env_name in ("LIFEHUB_CRYPTO_KEY", "LIFEHUB_SECRET_KEY", "SYNC_API_SECRET", "TURSO_AUTH_TOKEN"):
        val = (os.environ.get(env_name) or "").strip()
        if val:
            return val
    return "lifehub-local-default-key"


def derive_fernet_key(secret: str, salt: bytes = _DEFAULT_KDF_SALT) -> bytes:
    """Derive a URL-safe base64 32-byte Fernet key from an arbitrary secret string."""
    raw = (secret or "").encode("utf-8")
    if not raw:
        raise ValueError("Master secret must not be empty")
    dk = hashlib.pbkdf2_hmac("sha256", raw, salt, 100_000, dklen=32)
    return base64.urlsafe_b64encode(dk)


def is_encrypted(value: Optional[str]) -> bool:
    return isinstance(value, str) and value.startswith(ENCRYPTED_PREFIX)


def encrypt_secret(plaintext: str, master_key: Optional[str] = None) -> str:
    """Encrypt a plaintext secret string into an `enc:v1:` Fernet token."""
    if plaintext is None or plaintext == "":
        return ""
    if is_encrypted(plaintext):
        return plaintext
    key_bytes = derive_fernet_key(master_key if master_key is not None else get_master_secret())
    token = Fernet(key_bytes).encrypt(plaintext.encode("utf-8")).decode("ascii")
    return f"{ENCRYPTED_PREFIX}{token}"


def decrypt_secret(ciphertext: str, master_key: Optional[str] = None) -> str:
    """Decrypt an `enc:v1:` token; plain strings pass through unchanged."""
    if ciphertext is None or ciphertext == "":
        return ""
    if not is_encrypted(ciphertext):
        return ciphertext
    token_part = ciphertext[len(ENCRYPTED_PREFIX):].encode("ascii")
    key_bytes = derive_fernet_key(master_key if master_key is not None else get_master_secret())
    try:
        return Fernet(key_bytes).decrypt(token_part).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Invalid encryption key or corrupted secret payload") from exc


def key_fingerprint(master_key: Optional[str] = None) -> str:
    """Return a short non-sensitive SHA-256 fingerprint for an encryption key."""
    secret = master_key if master_key is not None else get_master_secret()
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()[:12]


def rotate_encrypted_secrets(
    conn: Any,
    old_key: Optional[str] = None,
    new_key: Optional[str] = None,
    target_keys: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """
    Encrypt plaintext secret settings or re-encrypt `enc:v1:` settings from `old_key` to `new_key`.
    Skips `app_pin` (stored as a one-way PBKDF2 password hash) and empty values.
    """
    active_old = old_key if old_key else get_master_secret()
    active_new = new_key if new_key else get_master_secret()

    cur = conn.cursor()
    rows = cur.execute("SELECT key, value FROM settings").fetchall()

    allowed = {k.strip() for k in target_keys} if target_keys else None
    rotated_keys: List[str] = []
    skipped_keys: List[str] = []

    for row in rows:
        key = str(row[0])
        val = "" if row[1] is None else str(row[1])
        if allowed is not None:
            if key not in allowed:
                continue
        elif not is_secret_setting_key(key) or key == "app_pin":
            continue

        if not val.strip():
            skipped_keys.append(key)
            continue

        if is_encrypted(val):
            plain = decrypt_secret(val, master_key=active_old)
        else:
            plain = val

        new_token = encrypt_secret(plain, master_key=active_new)
        cur.execute("UPDATE settings SET value = ? WHERE key = ?", (new_token, key))
        rotated_keys.append(key)

    conn.commit()
    return {
        "rotated_count": len(rotated_keys),
        "rotated_keys": rotated_keys,
        "skipped_count": len(skipped_keys),
        "new_key_fingerprint": key_fingerprint(active_new),
    }
