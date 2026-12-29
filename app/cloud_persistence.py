from __future__ import annotations

import gc
import hashlib
import os
import json
import time
import logging
import threading
from typing import Optional

import httpx

logger = logging.getLogger("life_hub.cloud_storage")

def _load_env_fallback():
    env_file = os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env")
    if os.path.exists(env_file):
        try:
            with open(env_file, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        k, v = line.split("=", 1)
                        k = k.strip()
                        v = v.strip().strip('"').strip("'")
                        if k and k not in os.environ:
                            os.environ[k] = v
        except Exception:
            pass

_load_env_fallback()

GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
GITHUB_GIST_ID = os.environ.get("GITHUB_GIST_ID", "").strip()

_GIST_HTTP_CLIENT = httpx.Client(
    timeout=25.0,
    limits=httpx.Limits(max_keepalive_connections=10, max_connections=20),
)

_push_timer = None
_schedule_gen = 0
_timer_lock = threading.Lock()
_last_gist_save_ok: Optional[bool] = None
_last_gist_error: str = ""
_last_gist_payload_hash: str = ""
_last_gist_save_ts: float = 0.0
TURSO_GIST_COLD_COOLDOWN_SEC: float = 900.0  # >=15m cold backup throttle when Turso is active


def _is_turso_active() -> bool:
    try:
        from app.database import is_turso_enabled
        return bool(is_turso_enabled())
    except Exception:
        return False


def get_gist_id() -> str:
    return os.environ.get("GITHUB_GIST_ID", "").strip() or GITHUB_GIST_ID


def get_gist_status() -> dict:
    gist_id = get_gist_id()
    cooldown_remaining = 0.0
    if _is_turso_active() and _last_gist_save_ts > 0:
        cooldown_remaining = max(0.0, TURSO_GIST_COLD_COOLDOWN_SEC - (time.monotonic() - _last_gist_save_ts))
    return {
        "configured": bool(get_token() and gist_id),
        "gist_id": gist_id,
        "last_save_ok": _last_gist_save_ok,
        "last_error": _last_gist_error,
        "turso_cold_cooldown_sec": TURSO_GIST_COLD_COOLDOWN_SEC,
        "cooldown_remaining_sec": round(cooldown_remaining, 1),
    }

def get_token() -> str:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        return token
    # On local Windows machine, try reading from Credential Manager as fallback
    try:
        import ctypes
        from ctypes import wintypes

        class CREDENTIAL(ctypes.Structure):
            _fields_ = [
                ('Flags', wintypes.DWORD),
                ('Type', wintypes.DWORD),
                ('TargetName', wintypes.LPWSTR),
                ('Comment', wintypes.LPWSTR),
                ('LastWritten', wintypes.FILETIME),
                ('CredentialBlobSize', wintypes.DWORD),
                ('CredentialBlob', ctypes.POINTER(ctypes.c_byte)),
                ('Persist', wintypes.DWORD),
                ('AttributeCount', wintypes.DWORD),
                ('Attributes', ctypes.c_void_p),
                ('TargetAlias', wintypes.LPWSTR),
                ('UserName', wintypes.LPWSTR),
            ]

        Advapi32 = ctypes.WinDLL('Advapi32.dll')
        p_cred = ctypes.POINTER(CREDENTIAL)()
        res = Advapi32.CredReadW('git:https://alansurgust@github.com', 1, 0, ctypes.byref(p_cred))
        if res:
            try:
                raw = ctypes.string_at(p_cred.contents.CredentialBlob, p_cred.contents.CredentialBlobSize)
                tok = raw.decode('utf-16le', errors='ignore').strip() or raw.decode('utf-8', errors='ignore').strip()
                if tok:
                    return tok
            finally:
                Advapi32.CredFree(p_cred)
    except Exception:
        pass

    return ""

def _get_github_headers(token: str) -> dict:
    auth = f"Bearer {token}" if (token.startswith("gho_") or token.startswith("github_pat_") or token.startswith("ghp_")) else f"token {token}"
    return {
        "Authorization": auth,
        "Accept": "application/vnd.github+json",
        "User-Agent": "LifeHubApp/1.0"
    }

def _http_request_with_retry(
    method: str,
    url: str,
    headers: dict,
    json_payload: Optional[dict] = None,
    raw_content: Optional[bytes] = None,
    timeout: float = 20.0,
    max_retries: int = 2,
):
    last_exc: Optional[Exception] = None
    for attempt in range(max_retries + 1):
        try:
            if method == "GET":
                res = _GIST_HTTP_CLIENT.get(url, headers=headers, timeout=timeout, follow_redirects=True)
            elif raw_content is not None:
                res = _GIST_HTTP_CLIENT.patch(url, headers=headers, content=raw_content, timeout=timeout)
            else:
                res = _GIST_HTTP_CLIENT.patch(url, headers=headers, json=json_payload, timeout=timeout)
        except (httpx.TimeoutException, httpx.ConnectError, httpx.RemoteProtocolError, httpx.ReadError) as exc:
            last_exc = exc
            if attempt < max_retries:
                time.sleep(0.5 * (2 ** attempt))
                continue
            raise
        if res.status_code in (429, 500, 502, 503, 504) and attempt < max_retries:
            retry_after = 0.5 * (2 ** attempt)
            if res.status_code == 429:
                try:
                    retry_after = min(10.0, max(0.5, float(res.headers.get("Retry-After", retry_after))))
                except Exception:
                    pass
            time.sleep(retry_after)
            continue
        return res
    if last_exc is not None:
        raise last_exc
    return None


def load_data_from_gist() -> Optional[dict]:
    token = get_token()
    gist_id = get_gist_id()
    if not token or not gist_id:
        logger.info("[Gist-Storage] GITHUB_TOKEN or GITHUB_GIST_ID not set. Skipping cloud restore.")
        return None

    try:
        url = f"https://api.github.com/gists/{gist_id}"
        headers = _get_github_headers(token)
        res = _http_request_with_retry("GET", url, headers=headers, timeout=15.0)
        if res is not None and res.status_code == 200:
            gist_data = res.json()
            files = gist_data.get("files", {})
            file_obj = files.get("life_hub_data.json")
            if file_obj:
                content_str = file_obj.get("content") or ""
                if file_obj.get("truncated") and file_obj.get("raw_url"):
                    raw_res = _http_request_with_retry("GET", str(file_obj["raw_url"]), headers=headers, timeout=30.0)
                    if raw_res is not None and raw_res.status_code == 200:
                        content_str = raw_res.text
                    else:
                        code = raw_res.status_code if raw_res is not None else "no_response"
                        logger.warning(f"[Gist-Storage] Failed to fetch truncated raw_url HTTP {code}")
                        return None
                if content_str:
                    data = json.loads(content_str)
                    del content_str, file_obj, files, gist_data
                    gc.collect()
                    logger.info("[Gist-Storage] Successfully loaded latest state from GitHub Gist!")
                    return data
        elif res is not None:
            logger.warning(f"[Gist-Storage] Gist fetch failed HTTP {res.status_code}: {res.text[:300]}")
    except Exception as e:
        logger.error(f"[Gist-Storage] Error loading from Gist: {e}")
    return None

_gist_write_lock = threading.Lock()


def _compute_payload_hash(data_dict: dict) -> str:
    """Stream SHA-256 over top-level keys and list items without allocating huge JSON copies in RAM."""
    h = hashlib.sha256()
    if not isinstance(data_dict, dict):
        h.update(json.dumps(data_dict, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))
        return h.hexdigest()
    for key in sorted(data_dict.keys()):
        if key == "timestamp":
            continue
        h.update(key.encode("utf-8"))
        h.update(b":")
        val = data_dict[key]
        if isinstance(val, list):
            h.update(b"[")
            for item in val:
                h.update(json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))
                h.update(b",")
            h.update(b"]")
        else:
            h.update(json.dumps(val, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))
        h.update(b";")
    return h.hexdigest()


def save_data_to_gist_sync(data_dict: dict, _from_timer_gen: Optional[int] = None, force: bool = False) -> bool:
    global _last_gist_save_ok, _last_gist_error, _push_timer, _schedule_gen, _last_gist_payload_hash, _last_gist_save_ts
    with _timer_lock:
        if _from_timer_gen is None:
            _schedule_gen += 1
            if _push_timer is not None:
                try:
                    _push_timer.cancel()
                except Exception:
                    pass
                _push_timer = None
        else:
            if _schedule_gen != _from_timer_gen:
                return True
            _push_timer = None

    with _gist_write_lock:
        if _from_timer_gen is not None:
            with _timer_lock:
                if _schedule_gen != _from_timer_gen:
                    return True

        token = get_token()
        gist_id = get_gist_id()
        if not token or not gist_id:
            _last_gist_save_ok = False
            _last_gist_error = "missing_token" if not token else "missing_gist_id"
            return False

        if not force and _is_turso_active() and _last_gist_save_ts > 0:
            elapsed = time.monotonic() - _last_gist_save_ts
            if elapsed < TURSO_GIST_COLD_COOLDOWN_SEC:
                logger.debug(
                    "[Gist-Storage] Throttled cold Gist backup (Turso active, %.0fs/%.0fs elapsed).",
                    elapsed,
                    TURSO_GIST_COLD_COOLDOWN_SEC,
                )
                return True

        try:
            payload_hash = _compute_payload_hash(data_dict)
            if not force and _last_gist_save_ok is True and payload_hash == _last_gist_payload_hash:
                logger.debug("[Gist-Storage] Skipping Gist PATCH (unchanged payload hash).")
                return True

            url = f"https://api.github.com/gists/{gist_id}"
            headers = _get_github_headers(token)
            headers["Content-Type"] = "application/json"
            content_json = json.dumps(data_dict, ensure_ascii=False, separators=(",", ":"))
            body_bytes = json.dumps(
                {"files": {"life_hub_data.json": {"content": content_json}}},
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
            del content_json
            res = _http_request_with_retry("PATCH", url, headers=headers, raw_content=body_bytes, timeout=25.0)
            del body_bytes
            gc.collect()
            if res is not None and res.status_code == 200:
                _last_gist_save_ok = True
                _last_gist_error = ""
                _last_gist_payload_hash = payload_hash
                _last_gist_save_ts = time.monotonic()
                logger.info("[Gist-Storage] Successfully backed up state to GitHub Gist!")
                return True
            else:
                code = res.status_code if res is not None else 0
                _last_gist_save_ok = False
                _last_gist_error = f"HTTP {code}"
                logger.warning(f"[Gist-Storage] Gist patch failed HTTP {code}: {(res.text[:300] if res is not None else '')}")
        except Exception as e:
            _last_gist_save_ok = False
            _last_gist_error = str(e)[:120]
            logger.error(f"[Gist-Storage] Error saving to Gist: {e}")
        return False


def cancel_gist_backup() -> None:
    global _push_timer, _schedule_gen
    with _timer_lock:
        _schedule_gen += 1
        if _push_timer is not None:
            try:
                _push_timer.cancel()
            except Exception:
                pass
            _push_timer = None


def close_gist_client() -> None:
    """Close shared httpx client cleanly during graceful shutdown."""
    try:
        _GIST_HTTP_CLIENT.close()
    except Exception:
        pass


def schedule_gist_backup(export_fn, delay_sec: float = 2.0, force: bool = False):
    """Debounced background backup to Gist that works from ANY thread (sync FastAPI threadpool, async loop, or background task)."""
    if not force and _is_turso_active():
        with _timer_lock:
            last_ts = _last_gist_save_ts
        if last_ts > 0:
            elapsed = time.monotonic() - last_ts
            if elapsed < TURSO_GIST_COLD_COOLDOWN_SEC:
                logger.debug("[Gist-Storage] Skipping scheduled cold backup during Turso cooldown (%.0fs elapsed).", elapsed)
                return

    token = get_token()
    gist_id = get_gist_id()
    if not token or not gist_id:
        logger.debug("[Gist-Storage] Cannot schedule backup: token or GIST_ID missing.")
        return

    global _push_timer, _schedule_gen
    with _timer_lock:
        _schedule_gen += 1
        my_gen = _schedule_gen
        if _push_timer is not None:
            try:
                _push_timer.cancel()
            except Exception:
                pass

        def _do_backup():
            try:
                with _timer_lock:
                    if _schedule_gen != my_gen:
                        return
                logger.info("[Gist-Storage] Executing background Gist backup...")
                data = export_fn()
                success = save_data_to_gist_sync(data, _from_timer_gen=my_gen, force=force)
                if success:
                    logger.info("⚡ [Gist-Storage] Gist backup completed successfully!")
            except Exception as e:
                logger.error(f"[Gist-Storage] Background backup error: {e}")

        _push_timer = threading.Timer(delay_sec, _do_backup)
        _push_timer.daemon = True
        _push_timer.start()
        logger.debug(f"[Gist-Storage] Gist backup scheduled in {delay_sec}s")
