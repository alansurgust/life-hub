from __future__ import annotations

import asyncio
import base64
import datetime
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import secrets
import socket
import sys
from urllib.parse import urlparse
import weakref
from typing import Any, Callable, Dict, Tuple

import httpx
from fastapi import APIRouter, HTTPException

from app.database import get_db_connection

logger = logging.getLogger("life_hub.backup")
router = APIRouter()

VN_TZ = datetime.timezone(datetime.timedelta(hours=7))
MAGIC_HEADER = b"LHENC1"
MAGIC_HEADER_V2 = b"LHENC2"
_NIGHTLY_BACKUP_LOCKS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = weakref.WeakKeyDictionary()


def _get_nightly_backup_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _NIGHTLY_BACKUP_LOCKS.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _NIGHTLY_BACKUP_LOCKS[loop] = lock
    return lock


def _is_safe_webhook_url(url: str) -> bool:
    try:
        parsed = urlparse(str(url or "").strip())
        if parsed.scheme not in ("https", "http"):
            return False
        host = (parsed.hostname or "").strip().lower()
        if not host or host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local"):
            return False
        def _blocked(ip_obj) -> bool:
            return bool(
                ip_obj.is_private
                or ip_obj.is_loopback
                or ip_obj.is_link_local
                or ip_obj.is_reserved
                or ip_obj.is_multicast
                or ip_obj.is_unspecified
            )
        try:
            return not _blocked(ipaddress.ip_address(host))
        except ValueError:
            pass
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        if not infos:
            return False
        for info in infos:
            sockaddr = info[4]
            if not sockaddr or _blocked(ipaddress.ip_address(sockaddr[0])):
                return False
        return True
    except Exception:
        return False

try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM as _AESGCM
except Exception:
    _AESGCM = None


def _is_cloud_env() -> bool:
    return bool(
        os.environ.get("RENDER")
        or os.environ.get("IS_CLOUD")
        or os.environ.get("DB_PATH") == "/data/expense_data.db"
        or sys.platform != "win32"
    )


def _get_vn_now() -> datetime.datetime:
    return datetime.datetime.now(VN_TZ)


def _get_encryption_secret() -> str:
    explicit_key = os.environ.get("BACKUP_ENCRYPTION_KEY", "").strip()
    if explicit_key:
        return explicit_key
    if _is_cloud_env():
        raise ValueError("BACKUP_ENCRYPTION_KEY must be configured on cloud instances")
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = 'backup_encryption_key'").fetchone()
        val = str(row[0] or "").strip() if row else ""
        if not val:
            val = secrets.token_hex(32)
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('backup_encryption_key', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (val,),
            )
            conn.commit()
        return val
    finally:
        conn.close()


def _derive_keys(secret: str, salt: bytes) -> Tuple[bytes, bytes]:
    dk = hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), salt, 100_000, dklen=64)
    return dk[:32], dk[32:]


def _keystream_xor(data: bytes, enc_key: bytes, nonce: bytes) -> bytes:
    out = bytearray(len(data))
    counter = 0
    offset = 0
    while offset < len(data):
        block = hashlib.sha256(enc_key + nonce + counter.to_bytes(8, "big")).digest()
        chunk_len = min(len(block), len(data) - offset)
        for i in range(chunk_len):
            out[offset + i] = data[offset + i] ^ block[i]
        offset += chunk_len
        counter += 1
    return bytes(out)


def encrypt_payload(plaintext: bytes, secret: str) -> bytes:
    salt = secrets.token_bytes(16)
    enc_key, mac_key = _derive_keys(secret, salt)
    if _AESGCM is not None:
        nonce = secrets.token_bytes(12)
        ciphertext = _AESGCM(enc_key).encrypt(nonce, plaintext, MAGIC_HEADER_V2 + salt)
        return MAGIC_HEADER_V2 + salt + nonce + ciphertext
    nonce = secrets.token_bytes(16)
    ciphertext = _keystream_xor(plaintext, enc_key, nonce)
    mac = hmac.new(mac_key, salt + nonce + ciphertext, "sha256").digest()
    return MAGIC_HEADER + salt + nonce + mac + ciphertext


def decrypt_payload(blob: bytes, secret: str) -> bytes:
    if blob.startswith(MAGIC_HEADER_V2):
        min_v2 = len(MAGIC_HEADER_V2) + 16 + 12 + 16
        if len(blob) < min_v2:
            raise ValueError("Invalid encrypted backup format")
        if _AESGCM is None:
            raise ValueError("cryptography package is required to decrypt LHENC2 backups")
        pos = len(MAGIC_HEADER_V2)
        salt = blob[pos:pos + 16]
        nonce = blob[pos + 16:pos + 28]
        ciphertext = blob[pos + 28:]
        enc_key, _ = _derive_keys(secret, salt)
        try:
            return _AESGCM(enc_key).decrypt(nonce, ciphertext, MAGIC_HEADER_V2 + salt)
        except Exception:
            raise ValueError("Backup authentication failed (wrong key or corrupted file)")

    min_len = len(MAGIC_HEADER) + 16 + 16 + 32
    if len(blob) < min_len or not blob.startswith(MAGIC_HEADER):
        raise ValueError("Invalid encrypted backup format")
    pos = len(MAGIC_HEADER)
    salt = blob[pos:pos + 16]
    nonce = blob[pos + 16:pos + 32]
    mac = blob[pos + 32:pos + 64]
    ciphertext = blob[pos + 64:]
    enc_key, mac_key = _derive_keys(secret, salt)
    expected_mac = hmac.new(mac_key, salt + nonce + ciphertext, "sha256").digest()
    if not hmac.compare_digest(mac, expected_mac):
        raise ValueError("Backup authentication failed (wrong key or corrupted file)")
    return _keystream_xor(ciphertext, enc_key, nonce)


def _resolve_gdrive_webhook() -> str:
    url = os.environ.get("GDRIVE_WEBHOOK_URL", "").strip()
    if url:
        return url
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = 'gdrive_webhook_url'").fetchone()
        return str(row["value"]).strip() if (row and row["value"]) else ""
    finally:
        conn.close()


async def run_encrypted_gdrive_backup(export_fn: Callable[[], Dict[str, Any]]) -> Dict[str, Any]:
    webhook = await asyncio.to_thread(_resolve_gdrive_webhook)
    if not webhook:
        return {"ok": False, "error": "GDRIVE_WEBHOOK_URL not configured"}
    if not await asyncio.to_thread(_is_safe_webhook_url, webhook):
        return {"ok": False, "error": "GDRIVE_WEBHOOK_URL failed SSRF safety check"}

    data_dict = await asyncio.to_thread(export_fn)
    try:
        secret = await asyncio.to_thread(_get_encryption_secret)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    raw_json = await asyncio.to_thread(lambda: json.dumps(data_dict, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    encrypted = await asyncio.to_thread(encrypt_payload, raw_json, secret)
    b64_data = base64.b64encode(encrypted).decode("ascii")

    today_iso = _get_vn_now().date().isoformat()
    filename = f"lifehub_backup_{today_iso}.enc"
    payload = {
        "folder": "LifeHub Encrypted Backups",
        "filename": filename,
        "mimeType": "application/octet-stream",
        "data": b64_data,
        "retentionDays": 30,
    }

    try:
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
            res = await client.post(webhook, json=payload)
            if res.status_code != 200:
                return {"ok": False, "error": f"Apps Script HTTP {res.status_code}"}
            body = res.json()
    except (httpx.HTTPError, ValueError) as exc:
        return {"ok": False, "error": f"Google Drive backup request failed: {exc}"}

    if not isinstance(body, dict) or not body.get("ok"):
        err_msg = body.get("error") if isinstance(body, dict) else "Invalid Apps Script response"
        return {"ok": False, "error": err_msg or "Google Drive upload failed"}

    file_url = str(body.get("url") or "")

    def _save_backup_meta() -> None:
        conn = get_db_connection()
        try:
            c = conn.cursor()
            c.execute(
                "INSERT INTO settings (key, value) VALUES ('last_gdrive_backup_date', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (today_iso,),
            )
            c.execute(
                "INSERT INTO settings (key, value) VALUES ('last_gdrive_backup_url', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (file_url,),
            )
            conn.commit()
        finally:
            conn.close()

    await asyncio.to_thread(_save_backup_meta)

    return {"ok": True, "date": today_iso, "filename": filename, "url": file_url, "bytes": len(encrypted)}


async def check_and_run_nightly_backup(export_fn: Callable[[], Dict[str, Any]]) -> bool:
    now_vn = _get_vn_now()
    if not (now_vn.hour == 2 and now_vn.minute <= 55):
        return False

    async with _get_nightly_backup_lock():
        today_iso = now_vn.date().isoformat()

        def _should_skip() -> bool:
            if not _resolve_gdrive_webhook():
                return True
            conn = get_db_connection()
            try:
                row = conn.execute("SELECT value FROM settings WHERE key = 'last_gdrive_backup_date'").fetchone()
                return bool(row and str(row["value"] or "").strip() == today_iso)
            finally:
                conn.close()

        if await asyncio.to_thread(_should_skip):
            return False

        res = await run_encrypted_gdrive_backup(export_fn)
        if res.get("ok"):
            logger.info(f"[NightlyBackup] Encrypted backup uploaded to Google Drive: {res.get('filename')}")
            return True
        logger.warning(f"[NightlyBackup] Failed: {res.get('error')}")
        return False


@router.get("/api/backup/status")
def get_backup_status():
    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT key, value FROM settings WHERE key IN ('last_gdrive_backup_date', 'last_gdrive_backup_url')"
        ).fetchall()
        vals = {r["key"]: (r["value"] or "") for r in rows}
        return {
            "gdrive_configured": bool(_resolve_gdrive_webhook()),
            "last_backup_date": vals.get("last_gdrive_backup_date", ""),
            "last_backup_url": vals.get("last_gdrive_backup_url", ""),
        }
    finally:
        conn.close()


@router.post("/api/backup/gdrive-now")
async def trigger_gdrive_backup_now():
    from app.main import export_sync_data

    res = await run_encrypted_gdrive_backup(export_sync_data)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Backup failed"))
    return res
