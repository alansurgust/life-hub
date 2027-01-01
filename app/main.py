from __future__ import annotations

import gc
import os
import re
import sys
import time
import uuid
import hmac
import hashlib
import secrets
import threading
import io
import csv
import json
import socket
import sqlite3
import ipaddress
import urllib.parse
import logging
import datetime
import calendar
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional, Tuple
import asyncio
import weakref
from pydantic import BaseModel
from fastapi import FastAPI, UploadFile, File, Form, Query, HTTPException, WebSocket, WebSocketDisconnect, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, StreamingResponse, JSONResponse, HTMLResponse

from app.core.bounded_state import bounded_set
from app.core.sync_helpers import (
    exec_chunked_batch,
    export_extra_sync_tables,
    import_extra_sync_tables,
    import_v3_sync_tables,
    is_secret_setting_key,
)
from app.routers.system_health import record_worker_heartbeat

from app.database import (
    get_db_connection, init_db, migrate_categories_to_english, ensure_opening_balance,
    ensure_initial_subscriptions, is_turso_enabled,
    cache_get, cache_set, cache_invalidate
)
from app.models import (
    TransactionCreate, TransactionUpdate, SettingsUpdate, RawTextUpload, UserRuleCreate, CategoryUpdate,
    TodoCreate, TodoUpdate, TodoStatusUpdate, HabitCreate, HabitUpdate,
    PinLoginRequest, SePaySyncRequest
)
from app.parsers.text_parser import parse_raw_text_statement
from app.parsers.normalizer import parse_vietnamese_date, is_duplicate_transaction
from app.ai.categorizer import batch_categorize_transactions, learn_user_rule

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def _row_get(row: Any, key: str, default: Any = None) -> Any:
    """Safe column lookup compatible with both sqlite3.Row and TursoRow."""
    if row is None:
        return default
    if isinstance(row, dict):
        val = row.get(key, default)
        return default if val is None else val
    try:
        if key in row.keys():
            val = row[key]
            return default if val is None else val
    except Exception:
        pass
    return default


def _utc_now_str() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _norm_sync_ts(ts: Any) -> str:
    """Normalize SQLite CURRENT_TIMESTAMP (' ') and ISO-8601 ('T', +07:00/Z) to sortable UTC '%Y-%m-%d %H:%M:%S'."""
    s = str(ts or "").strip()
    if not s:
        return ""
    try:
        iso_in = s[:-1] + "+00:00" if s.endswith("Z") else s
        dt = datetime.datetime.fromisoformat(iso_in)
        if dt.tzinfo is not None:
            dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        cleaned = s.replace("T", " ").split(".", 1)[0].split("+", 1)[0].strip()
        return cleaned[:19]
access_logger = logging.getLogger("life_hub.access")


def _read_app_version() -> str:
    try:
        v_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "VERSION")
        if os.path.exists(v_path):
            with open(v_path, "r", encoding="utf-8") as fp:
                val = fp.read().strip()
                if val:
                    return val
    except Exception:
        pass
    return "2.84.0"


APP_VERSION = _read_app_version()
_BACKGROUND_TASKS: set = set()


def _spawn_bg_task(coro) -> asyncio.Task:
    task = asyncio.create_task(coro)
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)
    return task


@asynccontextmanager
async def _app_lifespan(fastapi_app: FastAPI):
    await asyncio.to_thread(init_db)
    await _on_startup_tasks()
    try:
        yield
    finally:
        with _cloud_push_lock:
            global _cloud_push_timer
            if _cloud_push_timer is not None:
                try:
                    _cloud_push_timer.cancel()
                except Exception:
                    pass
                _cloud_push_timer = None
        try:
            from app.cloud_persistence import cancel_gist_backup, close_gist_client
            cancel_gist_backup()
            close_gist_client()
        except Exception:
            pass
        try:
            from app.turso_client import _SHARED_HTTP_CLIENT
            _SHARED_HTTP_CLIENT.close()
        except Exception:
            pass
        for t in list(_BACKGROUND_TASKS):
            t.cancel()
        if _BACKGROUND_TASKS:
            await asyncio.gather(*list(_BACKGROUND_TASKS), return_exceptions=True)
        _BACKGROUND_TASKS.clear()


# Vietnam Standard Time (UTC+7) for all operations across both Desktop and Cloud
VN_TZ = datetime.timezone(datetime.timedelta(hours=7))

def get_vn_now():
    return datetime.datetime.now(VN_TZ)

def get_vn_today():
    return get_vn_now().date()

app = FastAPI(title="Finance - Quản Lý & Thống Kê Chi Tiêu AI", version=APP_VERSION, lifespan=_app_lifespan)

from app.routers.budgets import router as budgets_router
from app.routers.backup import router as backup_router
from app.routers.subscriptions import router as subscriptions_router
from app.routers.telegram import router as telegram_router
from app.routers.calendar import router as calendar_router
from app.routers.journal import router as journal_router
from app.routers.finance_extras import router as finance_extras_router
from app.routers.hust_academic import router as hust_academic_router
from app.routers.location import router as location_router
from app.routers.commute import router as commute_router
from app.routers.health import router as health_router
from app.routers.system_health import router as system_health_router
from app.routers.planner import router as planner_router
from app.routers.english import router as english_router
from app.routers.finance_accounts import router as finance_accounts_router
from app.routers.auth_utils import _hash_pin, _verify_pin

app.include_router(budgets_router)
app.include_router(backup_router)
app.include_router(subscriptions_router)
app.include_router(telegram_router)
app.include_router(calendar_router)
app.include_router(journal_router)
app.include_router(finance_extras_router)
app.include_router(hust_academic_router)
app.include_router(location_router)
app.include_router(commute_router)
app.include_router(health_router)
app.include_router(system_health_router)
app.include_router(planner_router)
app.include_router(english_router)
app.include_router(finance_accounts_router)

# Enable CORS with explicit trusted origins
_cors_origins = [
    origin.strip()
    for origin in os.environ.get(
        "CORS_ALLOWED_ORIGINS",
        "https://surgust.io.vn,http://localhost:8000,http://127.0.0.1:8000,http://localhost:3000",
    ).split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-API-Key", "X-Request-ID"],
)
app.add_middleware(GZipMiddleware, minimum_size=500)

_CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline' 'unsafe-eval'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob: https:; "
    "font-src 'self' data:; "
    "connect-src 'self' ws: wss:; "
    "frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
)


# Prevent phones / home-screen PWAs from serving stale HTML, attach security headers & structured access log
@app.middleware("http")
async def no_stale_cache_middleware(request: Request, call_next):
    req_id = (request.headers.get("X-Request-ID") or "").strip() or uuid.uuid4().hex[:12]
    start_ts = time.perf_counter()
    response = await call_next(request)
    elapsed_ms = round((time.perf_counter() - start_ts) * 1000.0, 2)

    path = request.url.path
    if path == "/" or path.endswith(".html") or path.endswith("manifest.json") or path.endswith("sw.js"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    elif path.startswith("/static/vendor/") or (path.startswith("/static/") and "v" in request.query_params):
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    elif path.startswith("/static/") and (path.endswith(".js") or path.endswith(".css")):
        response.headers["Cache-Control"] = "no-cache, must-revalidate"

    response.headers["X-Request-ID"] = req_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Content-Security-Policy"] = _CSP_HEADER
    if _is_https_request(request):
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

    if path.startswith("/api/"):
        access_logger.info(json.dumps({
            "ts": get_vn_now().isoformat(),
            "level": "INFO",
            "req_id": req_id,
            "method": request.method,
            "path": path,
            "status": response.status_code,
            "ms": elapsed_ms,
        }))
    return response

# ================= PIN LOCK SECURITY & HEALTHCHECK =================
PIN_COOKIE_NAME = "lh_auth"
_PIN_FAIL_LOG: Dict[str, List[float]] = {}
_PIN_GLOBAL_CACHE: Tuple[int, float] = (0, 0.0)
_PIN_RATE_LOCK = threading.Lock()
_MAX_PIN_TRACKED_IPS = 512
_GLOBAL_PIN_FAIL_WINDOW = 300.0
_GLOBAL_PIN_COOLDOWN_AFTER = 20


class PinCheckUnavailableError(RuntimeError):
    """Raised when PIN configuration cannot be verified due to a transient DB error."""


def _get_sync_secret() -> str:
    return os.environ.get("SYNC_API_SECRET", "").strip()


def _is_valid_sync_secret(provided: Optional[str]) -> bool:
    expected = _get_sync_secret()
    if not expected or not provided:
        return False
    return hmac.compare_digest(provided.strip(), expected)


def _sync_auth_headers() -> Dict[str, str]:
    sec = _get_sync_secret()
    return {"X-Sync-Secret": sec} if sec else {}


def _get_configured_pin() -> Tuple[str, str]:
    env_pin = os.environ.get("APP_PIN", "").strip()
    if env_pin:
        return env_pin, "env"
    cached = cache_get("auth:app_pin")
    if cached is not None:
        return cached
    conn = None
    try:
        conn = get_db_connection()
        c = conn.cursor()
        c.execute("SELECT value FROM settings WHERE key = 'app_pin'")
        row = c.fetchone()
        db_pin = (row["value"] if row and row["value"] else "").strip()
        res = (db_pin, "db") if db_pin else ("", "none")
        cache_set("auth:app_pin", res, ttl_sec=60.0)
        return res
    except Exception as exc:
        raise PinCheckUnavailableError("Auth verification temporarily unavailable") from exc
    finally:
        if conn is not None:
            conn.close()


PIN_COOKIE_MAX_AGE_SEC = 365 * 86400
_PIN_SESSION_TTL_SEC = PIN_COOKIE_MAX_AGE_SEC
_RUNTIME_SESSION_SECRET_CACHE: Optional[str] = None
_RUNTIME_SESSION_SECRET_LOCK = threading.Lock()


def _get_or_create_db_session_secret() -> str:
    global _RUNTIME_SESSION_SECRET_CACHE
    if _RUNTIME_SESSION_SECRET_CACHE:
        return _RUNTIME_SESSION_SECRET_CACHE
    with _RUNTIME_SESSION_SECRET_LOCK:
        if _RUNTIME_SESSION_SECRET_CACHE:
            return _RUNTIME_SESSION_SECRET_CACHE
        conn = get_db_connection()
        try:
            row = conn.execute("SELECT value FROM settings WHERE key = 'app_session_secret'").fetchone()
            val = str(_row_get(row, "value", "") or "").strip() if row else ""
            if not val:
                candidate = secrets.token_hex(32)
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES ('app_session_secret', ?) "
                    "ON CONFLICT(key) DO NOTHING",
                    (candidate,),
                )
                conn.commit()
                # Re-read so concurrent worker startups converge on the same persisted secret
                row_after = conn.execute("SELECT value FROM settings WHERE key = 'app_session_secret'").fetchone()
                val = str(_row_get(row_after, "value", "") or "").strip() if row_after else candidate
                if not val:
                    val = candidate
            _RUNTIME_SESSION_SECRET_CACHE = val
            return val
        finally:
            conn.close()


def _is_https_request(request: Optional[Request]) -> bool:
    if request is not None:
        xfp = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
        if xfp:
            return xfp == "https"
        if getattr(request.url, "scheme", "") == "https":
            return True
        host = (request.url.hostname or "").lower()
        if host in ("localhost", "127.0.0.1", "::1") or getattr(request.url, "scheme", "") == "http":
            return False
    return is_cloud_instance()


def _set_auth_cookie(resp: JSONResponse, pin: str, request: Optional[Request] = None) -> None:
    expires_at = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=PIN_COOKIE_MAX_AGE_SEC)
    resp.set_cookie(
        key=PIN_COOKIE_NAME,
        value=_make_pin_token(pin),
        max_age=PIN_COOKIE_MAX_AGE_SEC,
        expires=expires_at,
        httponly=True,
        samesite="lax",
        secure=_is_https_request(request),
        path="/",
    )


def _get_session_secret(pin: str) -> bytes:
    env_secret = os.environ.get("APP_SESSION_SECRET", "").strip()
    if env_secret:
        return f"{env_secret}:{pin}".encode("utf-8")
    db_secret = _get_or_create_db_session_secret()
    return f"{db_secret}:{pin}".encode("utf-8")


def _make_pin_token(pin: str, issued_at: Optional[int] = None) -> str:
    ts = int(issued_at if issued_at is not None else time.time())
    sig = hmac.new(_get_session_secret(pin), f"{ts}".encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{ts}.{sig}"


def _is_cookie_valid(cookie_val: Optional[str], pin: str) -> bool:
    if not pin:
        return True
    if not cookie_val or "." not in cookie_val:
        return False
    parts = cookie_val.split(".", 1)
    if len(parts) == 2 and parts[0].isdigit():
        ts = int(parts[0])
        now_s = int(time.time())
        if now_s - ts > _PIN_SESSION_TTL_SEC or ts > now_s + 300:
            return False
        expected = _make_pin_token(pin, issued_at=ts)
        return hmac.compare_digest(cookie_val, expected)
    return False


def _is_trusted_proxy_peer(host: str) -> bool:
    try:
        ip_obj = ipaddress.ip_address((host or "").strip())
        return ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local
    except ValueError:
        return False


def _get_client_ip(request: Request) -> str:
    # Behind trusted reverse proxy (Render/Cloudflare), the proxy appends the real client hop at the end;
    # only trust X-Forwarded-For when peer is a local/private proxy hop or no direct client host exists.
    peer_host = (request.client.host if (request.client and request.client.host) else "").strip()
    if not peer_host or _is_trusted_proxy_peer(peer_host):
        xff = (request.headers.get("X-Forwarded-For") or "").strip()
        if xff:
            hops = [h.strip() for h in xff.split(",") if h.strip()]
            if hops:
                return hops[-1]
    if peer_host:
        return peer_host
    x_real = (request.headers.get("X-Real-IP") or "").strip()
    if x_real:
        return x_real
    return "unknown"


@app.middleware("http")
async def pin_auth_middleware(request: Request, call_next):
    path = request.url.path
    if not path.startswith("/api/"):
        return await call_next(request)

    exempt_paths = {"/api/health", "/api/webhook/sepay", "/api/webhook/telegram", "/api/webhook/location", "/api/webhook/health", "/api/webhook/health-connect", "/api/auth/status", "/api/auth/login", "/api/auth/logout"}
    if path in exempt_paths:
        return await call_next(request)

    if path.startswith("/api/sync/") and _is_valid_sync_secret(request.headers.get("X-Sync-Secret")):
        return await call_next(request)

    try:
        pin, _ = await asyncio.to_thread(_get_configured_pin)
    except PinCheckUnavailableError:
        return JSONResponse({"detail": "Authentication verification unavailable"}, status_code=503)

    if not pin:
        return await call_next(request)

    cookie_val = request.cookies.get(PIN_COOKIE_NAME)
    if not _is_cookie_valid(cookie_val, pin):
        return JSONResponse({"detail": "PIN required", "locked": True}, status_code=401)

    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        expected_host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip().lower()
        origin = (request.headers.get("origin") or "").strip()
        referer = (request.headers.get("referer") or "").strip()
        if origin.lower() == "null":
            return JSONResponse({"detail": "Cross-origin state-changing request rejected"}, status_code=403)
        req_host = ""
        if origin:
            req_host = urllib.parse.urlparse(origin).netloc.lower()
        elif referer:
            req_host = urllib.parse.urlparse(referer).netloc.lower()
        if expected_host and req_host and req_host != expected_host:
            return JSONResponse({"detail": "Cross-origin state-changing request rejected"}, status_code=403)

    return await call_next(request)

@app.api_route("/api/health", methods=["GET", "HEAD"])
def health_check():
    return {
        "status": "ok",
        "version": APP_VERSION,
        "timestamp": get_vn_now().isoformat(),
    }

@app.get("/api/auth/status")
def auth_status(request: Request):
    try:
        pin, source = _get_configured_pin()
    except PinCheckUnavailableError:
        raise HTTPException(status_code=503, detail="Authentication verification unavailable")
    cookie_val = request.cookies.get(PIN_COOKIE_NAME)
    return {
        "pin_enabled": bool(pin),
        "authenticated": _is_cookie_valid(cookie_val, pin),
        "pin_source": source
    }

def _load_persisted_pin_lock_state() -> Tuple[int, float]:
    try:
        conn = get_db_connection()
        try:
            row = conn.execute("SELECT value FROM settings WHERE key = 'pin_global_lockout'").fetchone()
            if row and row["value"]:
                obj = json.loads(row["value"])
                return int(obj.get("count") or 0), float(obj.get("until") or 0.0)
        finally:
            conn.close()
    except Exception:
        pass
    return 0, 0.0


def _save_persisted_pin_lock_state(fail_count: int, until_epoch: float) -> None:
    try:
        conn = get_db_connection()
        try:
            payload = json.dumps({"count": int(fail_count), "until": float(until_epoch)})
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('pin_global_lockout', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (payload,),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception:
        pass


def _evict_pin_fail_log(now_ts: float, window_sec: float) -> None:
    for ip_k in list(_PIN_FAIL_LOG.keys()):
        fresh = [t for t in _PIN_FAIL_LOG[ip_k] if now_ts - t < window_sec]
        if fresh:
            _PIN_FAIL_LOG[ip_k] = fresh
        else:
            _PIN_FAIL_LOG.pop(ip_k, None)
    while len(_PIN_FAIL_LOG) > _MAX_PIN_TRACKED_IPS:
        oldest_ip = min(_PIN_FAIL_LOG.keys(), key=lambda k: (_PIN_FAIL_LOG[k][-1] if _PIN_FAIL_LOG[k] else 0.0))
        _PIN_FAIL_LOG.pop(oldest_ip, None)


def _check_pin_rate_limit(client_ip: str, window_sec: float = 300.0, max_attempts: int = 5) -> None:
    global _PIN_GLOBAL_CACHE
    persist_reset = False
    need_db_load = False
    with _PIN_RATE_LOCK:
        now_ts = time.monotonic()
        _evict_pin_fail_log(now_ts, window_sec)
        fails = _PIN_FAIL_LOG.get(client_ip, [])
        if len(fails) >= max_attempts:
            raise HTTPException(status_code=429, detail="Quá nhiều lần nhập sai PIN. Vui lòng thử lại sau 5 phút.")
        g_count, g_until = _PIN_GLOBAL_CACHE
        if g_count == 0 and g_until == 0.0:
            need_db_load = True

    if need_db_load:
        loaded_state = _load_persisted_pin_lock_state()
        with _PIN_RATE_LOCK:
            if _PIN_GLOBAL_CACHE == (0, 0.0):
                _PIN_GLOBAL_CACHE = loaded_state
            g_count, g_until = _PIN_GLOBAL_CACHE
    else:
        with _PIN_RATE_LOCK:
            g_count, g_until = _PIN_GLOBAL_CACHE

    with _PIN_RATE_LOCK:
        now_ep = time.time()
        if g_until > now_ep and g_count >= _GLOBAL_PIN_COOLDOWN_AFTER:
            raise HTTPException(status_code=429, detail="Hệ thống tạm khóa xác thực do quá nhiều lần thử sai. Vui lòng thử lại sau.")
        if g_until > 0.0 and g_until <= now_ep:
            _PIN_GLOBAL_CACHE = (0, 0.0)
            persist_reset = True
    if persist_reset:
        _save_persisted_pin_lock_state(0, 0.0)


def _record_pin_failure(client_ip: str, window_sec: float = 300.0) -> None:
    global _PIN_GLOBAL_CACHE
    persist_state: Optional[Tuple[int, float]] = None
    with _PIN_RATE_LOCK:
        now_ts = time.monotonic()
        _evict_pin_fail_log(now_ts, window_sec)
        fails = [t for t in _PIN_FAIL_LOG.get(client_ip, []) if now_ts - t < window_sec]
        fails.append(now_ts)
        _PIN_FAIL_LOG[client_ip] = fails
        g_count, g_until = _PIN_GLOBAL_CACHE
        if g_until > 0.0 and g_until <= time.time():
            g_count = 0
        new_count = g_count + 1
        cooldown_sec = min(900.0, 60.0 * (2 ** max(0, new_count - _GLOBAL_PIN_COOLDOWN_AFTER))) if new_count >= _GLOBAL_PIN_COOLDOWN_AFTER else 0.0
        until_ep = (time.time() + cooldown_sec) if cooldown_sec else 0.0
        _PIN_GLOBAL_CACHE = (new_count, until_ep)
        if new_count >= 5:
            persist_state = (new_count, until_ep)
    if persist_state is not None:
        _save_persisted_pin_lock_state(persist_state[0], persist_state[1])


def _clear_pin_failures(client_ip: str) -> None:
    global _PIN_GLOBAL_CACHE
    with _PIN_RATE_LOCK:
        _PIN_FAIL_LOG.pop(client_ip, None)
        was_persisted = _PIN_GLOBAL_CACHE[0] >= 5 or _PIN_GLOBAL_CACHE[1] > 0.0
        _PIN_GLOBAL_CACHE = (0, 0.0)
    if was_persisted:
        _save_persisted_pin_lock_state(0, 0.0)


@app.post("/api/auth/login")
def auth_login(payload: PinLoginRequest, request: Request):
    client_ip = _get_client_ip(request)
    _check_pin_rate_limit(client_ip)

    try:
        pin, _ = _get_configured_pin()
    except PinCheckUnavailableError:
        raise HTTPException(status_code=503, detail="Authentication verification unavailable")
    if not pin:
        return {"status": "ok", "pin_enabled": False}
    if not _verify_pin(payload.pin, pin):
        _record_pin_failure(client_ip)
        raise HTTPException(status_code=401, detail="Incorrect PIN")
    _clear_pin_failures(client_ip)
    resp = JSONResponse({"status": "ok", "authenticated": True})
    _set_auth_cookie(resp, pin, request=request)
    return resp

@app.post("/api/auth/logout")
def auth_logout(request: Request):
    resp = JSONResponse({"status": "ok", "authenticated": False})
    resp.delete_cookie(
        key=PIN_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=_is_https_request(request),
    )
    return resp

# ================= REALTIME WEBSOCKET SYNC MANAGER =================
class HabitToggleDelta(BaseModel):
    habit_name: str
    date: str
    status: Optional[int] = None # 1 = done, 0 = undone, None = toggle

class TodoToggleDelta(BaseModel):
    title: str
    due_date: str
    status: Optional[str] = None # "completed" | "pending"

MAX_WS_CONNECTIONS = 64
WS_IDLE_TIMEOUT_SEC = 300.0


class RealtimeSyncManager:
    def __init__(self):
        self.active_connections: list[WebSocket] = []
        self.loop = None

    async def connect(self, websocket: WebSocket) -> bool:
        if len(self.active_connections) >= MAX_WS_CONNECTIONS:
            await websocket.close(code=4429, reason="Too many WebSocket connections")
            return False
        await websocket.accept()
        self.active_connections.append(websocket)
        try:
            self.loop = asyncio.get_running_loop()
        except Exception:
            pass
        logger.info(f"[WS-Sync] Client connected. Total active: {len(self.active_connections)}")
        return True

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)
            logger.info(f"[WS-Sync] Client disconnected. Total active: {len(self.active_connections)}")

    async def _broadcast_async(self, message: dict):
        conns = list(self.active_connections)
        if not conns:
            return

        async def _send_one(connection: WebSocket):
            try:
                await asyncio.wait_for(connection.send_json(message), timeout=3.0)
            except Exception:
                self.disconnect(connection)

        await asyncio.gather(*[_send_one(c) for c in conns], return_exceptions=True)

    def broadcast(self, message: dict):
        source = message.get("source", "")
        if message.get("event") == "data_changed":
            cache_invalidate("stats:")
            cache_invalidate("auth:")
            if source not in ("import_sync", "cloud_pull", "cloud_sync", "gist_restore", "sepay_gist_synced") and not is_turso_enabled():
                try:
                    from app.cloud_persistence import schedule_gist_backup
                    schedule_gist_backup(_export_gist_backup_data, delay_sec=0.5)
                except Exception as ex:
                    logger.debug(f"[WS-Sync] Gist backup error: {ex}")

            # If running locally on laptop without Turso, push fresh state to Render Cloud in background
            if source not in ("import_sync", "cloud_pull", "cloud_sync", "gist_restore") and not is_cloud_instance() and not is_turso_enabled():
                try:
                    schedule_cloud_push(delay_sec=1.0)
                except Exception as ex:
                    logger.debug(f"[Auto Cloud Push] Schedule error: {ex}")

        if not self.active_connections:
            return
        try:
            if self.loop and self.loop.is_running():
                asyncio.run_coroutine_threadsafe(self._broadcast_async(message), self.loop)
            else:
                loop = asyncio.get_running_loop()
                if loop.is_running():
                    asyncio.create_task(self._broadcast_async(message))
        except Exception as e:
            logger.debug(f"[WS-Sync] Broadcast error: {e}")

_DEFAULT_CLOUD_URL = "https://surgust.io.vn"


def is_cloud_instance() -> bool:
    return bool(
        os.environ.get("RENDER")
        or os.environ.get("IS_CLOUD")
        or os.environ.get("FLY_APP_NAME")
        or os.environ.get("K_SERVICE")
        or os.environ.get("DB_PATH") == "/data/expense_data.db"
    )


def _exec_batch_results(conn, statements: List[Tuple[str, Tuple[Any, ...]]]) -> List[List[Any]]:
    """Run multiple SELECT queries in 1 Turso pipeline HTTP call (or sequentially on SQLite)."""
    if hasattr(conn, "execute_batch_results"):
        return conn.execute_batch_results(statements)
    c = conn.cursor()
    out: List[List[Any]] = []
    for sql, params in statements:
        c.execute(sql, params)
        out.append(c.fetchall())
    return out


def _get_allowed_sync_hosts() -> set:
    raw = os.environ.get("ALLOWED_SYNC_HOSTS", "surgust.io.vn,life-hub-cv9l.onrender.com")
    return {h.strip().lower() for h in raw.split(",") if h.strip()}


def _is_forbidden_ip(ip_str: str) -> bool:
    try:
        ip_obj = ipaddress.ip_address(ip_str)
        return (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        )
    except ValueError:
        return False


def _validate_sync_cloud_url(cloud_url: str) -> str:
    """Validate cloud_url against HTTPS-only, host allowlist, and private/loopback IP SSRF guards."""
    raw = (cloud_url or "").strip().rstrip("/")
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme.lower() != "https":
        raise HTTPException(status_code=400, detail="cloud_url must use https://")
    if parsed.username or parsed.password:
        raise HTTPException(status_code=400, detail="cloud_url must not contain credentials")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise HTTPException(status_code=400, detail="Invalid cloud_url hostname")
    if _is_forbidden_ip(host):
        raise HTTPException(status_code=400, detail="Private or loopback sync host is not allowed")
    allowed_hosts = _get_allowed_sync_hosts()
    if host not in allowed_hosts:
        raise HTTPException(status_code=400, detail=f"Sync host '{host}' is not in ALLOWED_SYNC_HOSTS")
    # Resolve DNS to prevent DNS-rebinding or allowlisted host pointing at internal/private IPs
    try:
        infos = socket.getaddrinfo(host, parsed.port or 443, type=socket.SOCK_STREAM)
        for info in infos:
            resolved_ip = info[4][0]
            if _is_forbidden_ip(resolved_ip):
                raise HTTPException(status_code=400, detail="Sync host resolves to a private or loopback IP")
    except HTTPException:
        raise
    except OSError:
        # DNS may be temporarily unavailable in offline/unit-test environments for an allowlisted host
        pass
    return f"https://{parsed.netloc}"

_cloud_push_timer = None
_cloud_push_lock = threading.Lock()

def schedule_cloud_push(delay_sec: float = 1.0):
    global _cloud_push_timer
    with _cloud_push_lock:
        if _cloud_push_timer is not None:
            try:
                _cloud_push_timer.cancel()
            except Exception:
                pass

        def _do_push():
            try:
                conn = get_db_connection()
                try:
                    c = conn.cursor()
                    c.execute("SELECT value FROM settings WHERE key = 'cloud_run_url'")
                    row = c.fetchone()
                finally:
                    conn.close()
                cloud_url = (row["value"] if row and row["value"] else _DEFAULT_CLOUD_URL).strip().rstrip("/")
                if cloud_url:
                    cloud_url = _validate_sync_cloud_url(cloud_url)
                    import httpx
                    local_data = export_sync_data()
                    r = httpx.post(
                        f"{cloud_url}/api/sync/import-data",
                        json=local_data,
                        headers=_sync_auth_headers(),
                        timeout=30.0,
                    )
                    if r.status_code == 200:
                        logger.info("⚡ [Auto Cloud Push] Successfully pushed local data to Cloud!")
            except Exception as e:
                logger.debug(f"[Auto Cloud Push] Push error: {e}")

        _cloud_push_timer = threading.Timer(delay_sec, _do_push)
        _cloud_push_timer.daemon = True
        _cloud_push_timer.start()

sync_manager = RealtimeSyncManager()

async def _run_worker_job(job_name: str, coro, timeout_sec: float = 45.0):
    try:
        res = await asyncio.wait_for(coro, timeout=timeout_sec)
        record_worker_heartbeat(job_name, ok=True)
        return res
    except asyncio.TimeoutError:
        record_worker_heartbeat(job_name, ok=False, error=f"timeout after {timeout_sec}s")
        logger.warning(f"[Worker:{job_name}] Timed out after {timeout_sec}s")
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        record_worker_heartbeat(job_name, ok=False, error=str(exc))
        logger.warning(f"[Worker:{job_name}] Failed: {exc}", exc_info=True)
    return None


async def _on_startup_tasks():
    # Store running event loop for threadsafe broadcast
    try:
        sync_manager.loop = asyncio.get_running_loop()
    except Exception:
        pass

    # If Turso is active and already populated, it is the source of truth (skip Gist overwrite on boot)
    should_restore_gist = True
    if is_turso_enabled():
        try:
            def _check_turso_populated():
                conn = get_db_connection()
                try:
                    row = conn.execute(
                        "SELECT (SELECT COUNT(*) FROM transactions) + (SELECT COUNT(*) FROM subscriptions) + (SELECT COUNT(*) FROM notes) AS cnt"
                    ).fetchone()
                    return bool(row and (row[0] or 0) > 0)
                finally:
                    conn.close()

            if await asyncio.to_thread(_check_turso_populated):
                should_restore_gist = False
                logger.info("⚡ [Boot Sync] Turso Cloud SQLite active with existing data; skipping Gist boot restore.")
        except Exception as e:
            logger.warning(f"Turso startup check warning: {e}")

    if should_restore_gist:
        try:
            from app.cloud_persistence import load_data_from_gist
            gist_data = await asyncio.to_thread(load_data_from_gist)
            if gist_data:
                res = await asyncio.to_thread(import_sync_data, gist_data)
                logger.info(f"⚡ [Boot Sync] Restored latest state from GitHub Gist! (changes: {res.get('changes_count', 0)})")
        except Exception as e:
            logger.warning(f"Failed to load from Gist on startup: {e}")

    if os.environ.get("GWORKSPACE_WEBHOOK_URL", "").strip():
        async def _boot_calendar_sync():
            await asyncio.sleep(3)
            from app.routers.calendar import sync_google_calendar_to_turso
            await _run_worker_job("boot_calendar_sync", sync_google_calendar_to_turso(), timeout_sec=45.0)

        _spawn_bg_task(_boot_calendar_sync())

    # If running locally on PC without Turso, maintain a background connection to Cloud WebSocket
    if not is_cloud_instance() and not is_turso_enabled():
        def _resolve_pc_cloud_url() -> str:
            try:
                conn = get_db_connection()
                try:
                    row = conn.execute("SELECT value FROM settings WHERE key = 'cloud_run_url'").fetchone()
                    if row and row["value"]:
                        return str(row["value"]).strip().rstrip("/")
                finally:
                    conn.close()
            except Exception:
                pass
            return _DEFAULT_CLOUD_URL

        async def _initial_pc_cloud_sync():
            try:
                await asyncio.sleep(1.0)
                c_url = await asyncio.to_thread(_resolve_pc_cloud_url)
                pull_res = await asyncio.to_thread(pull_from_cloud, {"cloud_url": c_url})
                if isinstance(pull_res, dict) and pull_res.get("changes_count", 0) > 0:
                    await sync_manager._broadcast_async({"event": "data_changed", "source": "cloud_sync", "changes_count": pull_res.get("changes_count", 0)})
                schedule_cloud_push(delay_sec=1.5)
            except Exception as e:
                logger.warning(f"[Initial PC Cloud Sync] Warning: {e}")
        _spawn_bg_task(_initial_pc_cloud_sync())

        async def _cloud_ws_worker():
            import websockets
            retry_delay = 2
            while True:
                try:
                    c_url = await asyncio.to_thread(_resolve_pc_cloud_url)
                    cloud_ws_url = c_url.replace("https://", "wss://").replace("http://", "ws://") + "/ws/sync"
                    logger.info(f"[Cloud Listener] Connecting to Cloud WebSocket: {cloud_ws_url}")
                    ws_kwargs: Dict[str, Any] = {"ping_interval": 20, "ping_timeout": 20}
                    sync_headers = _sync_auth_headers()
                    if sync_headers:
                        ws_kwargs["additional_headers"] = sync_headers
                    async with websockets.connect(cloud_ws_url, **ws_kwargs) as ws:
                        logger.info("[Cloud Listener] Connected to Cloud WebSocket successfully!")
                        retry_delay = 2
                        async for raw_msg in ws:
                            try:
                                msg = json.loads(raw_msg)
                                if msg.get("event") == "data_changed" and msg.get("source") not in ("import_sync", "cloud_pull", "cloud_sync", "gist_restore"):
                                    logger.info("[Cloud Listener] Cloud data changed! Pulling to local SQLite...")
                                    pull_res = await asyncio.to_thread(pull_from_cloud, {"cloud_url": c_url})
                                    if isinstance(pull_res, dict) and pull_res.get("changes_count", 0) > 0:
                                        await sync_manager._broadcast_async({"event": "data_changed", "source": "cloud_sync", "changes_count": pull_res.get("changes_count", 0)})
                            except Exception as ex:
                                logger.warning(f"[Cloud Listener] Message handle error: {ex}")
                except asyncio.CancelledError:
                    raise
                except Exception as conn_err:
                    logger.debug(f"[Cloud Listener] Reconnecting in {retry_delay}s... ({conn_err})")
                    await asyncio.sleep(retry_delay)
                    retry_delay = min(retry_delay * 1.5, 30)

        _spawn_bg_task(_cloud_ws_worker())
    elif is_cloud_instance():
        async def _cloud_keep_alive_worker():
            import httpx
            await asyncio.sleep(120)
            while True:
                try:
                    async with httpx.AsyncClient(timeout=15.0) as client:
                        await client.get("https://surgust.io.vn/api/health")
                    record_worker_heartbeat("keep_alive", ok=True)
                except asyncio.CancelledError:
                    raise
                except Exception as ka_err:
                    record_worker_heartbeat("keep_alive", ok=False, error=str(ka_err))
                    logger.warning(f"[Keep-Alive] Self-ping error: {ka_err}")
                await asyncio.sleep(600)

        _spawn_bg_task(_cloud_keep_alive_worker())

        if os.environ.get("TELEGRAM_BOT_TOKEN", "").strip():
            async def _register_tg_webhook_on_boot():
                await asyncio.sleep(5)
                from app.ai.telegram_bot import register_telegram_webhook
                await _run_worker_job("tg_webhook_boot", register_telegram_webhook(), timeout_sec=30.0)

            _spawn_bg_task(_register_tg_webhook_on_boot())

            if os.environ.get("TELEGRAM_ALLOWED_CHAT_ID", "").strip():
                async def _reminder_worker():
                    await asyncio.sleep(30)
                    tick = 0
                    while True:
                        try:
                            from app.ai.telegram_bot import (
                                check_and_send_subscription_reminders,
                                check_and_send_daily_briefings,
                                check_and_send_birthday_reminders,
                                check_and_send_vocab_review,
                                check_and_send_weekly_digest,
                                check_and_send_important_gmail,
                                check_and_send_debt_reminders,
                                check_and_send_quick_reminders,
                                check_and_send_calendar_reminders,
                            )
                            from app.routers.budgets import check_and_send_budget_alerts
                            from app.routers.backup import check_and_run_nightly_backup
                            from app.ai.daily_journal import check_and_run_midday_journal

                            async def _nightly_backup_job():
                                snapshot_holder: Dict[str, Any] = {}

                                def _cached_export() -> Dict[str, Any]:
                                    if "data" not in snapshot_holder:
                                        snapshot_holder["data"] = _export_gist_backup_data()
                                    return snapshot_holder["data"]

                                ran_nightly = await check_and_run_nightly_backup(_cached_export)
                                if ran_nightly and is_turso_enabled():
                                    from app.cloud_persistence import save_data_to_gist_sync
                                    snap = snapshot_holder.get("data") or await asyncio.to_thread(_export_gist_backup_data)
                                    await asyncio.to_thread(save_data_to_gist_sync, snap)

                            async def _sepay_catchup_job():
                                def _has_sepay_token() -> bool:
                                    if os.environ.get("SEPAY_API_TOKEN", "").strip():
                                        return True
                                    vals = _load_settings_keys(("sepay_api_token",))
                                    return bool((vals.get("sepay_api_token") or "").strip())

                                if await asyncio.to_thread(_has_sepay_token):
                                    await _fetch_sepay_from_api(limit=20)

                            light_jobs = [
                                _run_worker_job("sub_reminders", check_and_send_subscription_reminders(), timeout_sec=30.0),
                                _run_worker_job("daily_briefings", check_and_send_daily_briefings(), timeout_sec=45.0),
                                _run_worker_job("birthday_reminders", check_and_send_birthday_reminders(), timeout_sec=30.0),
                                _run_worker_job("budget_alerts", check_and_send_budget_alerts(), timeout_sec=30.0),
                                _run_worker_job("quick_reminders", check_and_send_quick_reminders(), timeout_sec=25.0),
                                _run_worker_job("vocab_review", check_and_send_vocab_review(), timeout_sec=25.0),
                                _run_worker_job("weekly_digest", check_and_send_weekly_digest(), timeout_sec=45.0),
                                _run_worker_job("debt_reminders", check_and_send_debt_reminders(), timeout_sec=25.0),
                                _run_worker_job("midday_journal", check_and_run_midday_journal(), timeout_sec=60.0),
                            ]

                            if tick % 3 == 1:
                                light_jobs.append(_run_worker_job("important_gmail", check_and_send_important_gmail(dry_run=False), timeout_sec=45.0))
                            if tick % 3 == 2:
                                light_jobs.append(_run_worker_job("sepay_catchup", _sepay_catchup_job(), timeout_sec=45.0))

                            try:
                                from app.ai import telegram_briefings as _tg_briefings
                                _periodic_review_fn = getattr(_tg_briefings, "check_and_send_periodic_ai_review", None)
                                if callable(_periodic_review_fn):
                                    light_jobs.append(_run_worker_job("periodic_ai_review", _periodic_review_fn(), timeout_sec=60.0))
                                if tick % 12 == 5:
                                    _stale_fn = getattr(_tg_briefings, "check_and_send_sync_staleness_alert", None)
                                    if callable(_stale_fn):
                                        light_jobs.append(_run_worker_job("sync_staleness_alert", _stale_fn(), timeout_sec=30.0))
                                if tick % 6 == 4:
                                    _audit_fn = getattr(_tg_briefings, "check_and_send_daily_data_audit", None)
                                    if callable(_audit_fn):
                                        light_jobs.append(_run_worker_job("daily_data_audit", _audit_fn(), timeout_sec=45.0))
                            except Exception as _exc:
                                logger.debug("Optional telegram briefing jobs skipped: %s", _exc)

                            await asyncio.gather(*light_jobs, return_exceptions=True)

                            # Run heavy memory-intensive jobs sequentially to stay well under Render 512 MB limit
                            if os.environ.get("GWORKSPACE_WEBHOOK_URL", "").strip():
                                if tick % 12 == 2:
                                    from app.routers.calendar import sync_google_calendar_to_turso
                                    await _run_worker_job("calendar_full_sync", sync_google_calendar_to_turso(), timeout_sec=60.0)
                                else:
                                    from app.routers.calendar import sync_google_calendar_upcoming
                                    await _run_worker_job("calendar_upcoming_sync", sync_google_calendar_upcoming(3), timeout_sec=45.0)
                                await _run_worker_job("calendar_reminders", check_and_send_calendar_reminders(), timeout_sec=30.0)

                            if tick % 6 == 3:
                                async def _strava_job():
                                    from app.routers.strava_sync import is_strava_configured, sync_strava_workouts
                                    if is_strava_configured():
                                        await asyncio.to_thread(sync_strava_workouts, per_page=20)

                                await _run_worker_job("strava_sync", _strava_job(), timeout_sec=45.0)

                            if tick > 0 and tick % 144 == 0:
                                from app.maintenance import prune_old_records
                                await _run_worker_job("db_retention_prune", asyncio.to_thread(prune_old_records), timeout_sec=60.0)

                            await _run_worker_job("nightly_backup", _nightly_backup_job(), timeout_sec=90.0)
                            gc.collect()
                        except asyncio.CancelledError:
                            raise
                        except Exception as _rw_err:
                            logger.exception(f"[ReminderWorker] Unhandled loop error on tick {tick}: {_rw_err}")
                            record_worker_heartbeat("reminder_worker_loop", ok=False, error=str(_rw_err))

                        tick += 1
                        await asyncio.sleep(300)

                _spawn_bg_task(_reminder_worker())

@app.websocket("/ws/sync")
async def websocket_sync_endpoint(websocket: WebSocket):
    if not _is_valid_sync_secret(websocket.headers.get("X-Sync-Secret")):
        try:
            pin, _ = await asyncio.to_thread(_get_configured_pin)
        except PinCheckUnavailableError:
            await websocket.close(code=4503)
            return
        if pin and not _is_cookie_valid(websocket.cookies.get(PIN_COOKIE_NAME), pin):
            await websocket.close(code=4401)
            return
    if not await sync_manager.connect(websocket):
        return
    try:
        while True:
            try:
                data = await asyncio.wait_for(websocket.receive_text(), timeout=WS_IDLE_TIMEOUT_SEC)
            except asyncio.TimeoutError:
                await websocket.close(code=1000, reason="Idle timeout")
                break
            if data == "ping":
                await websocket.send_text("pong")
            else:
                try:
                    payload = json.loads(data)
                    if payload.get("action") == "notify":
                        sync_manager.broadcast(payload)
                except Exception:
                    pass
    except WebSocketDisconnect:
        sync_manager.disconnect(websocket)
    except Exception:
        sync_manager.disconnect(websocket)
    finally:
        sync_manager.disconnect(websocket)

@app.post("/api/sync/restore-gist")
def restore_from_gist_endpoint():
    from app.cloud_persistence import load_data_from_gist
    gist_data = load_data_from_gist()
    if not gist_data:
        raise HTTPException(status_code=500, detail="Could not load data from GitHub Gist")
    res = import_sync_data(gist_data)
    changes = res.get("changes_count", 0)
    return {"success": True, "message": "Restored data from GitHub Gist successfully!", "changes_count": changes, "details": res}

@app.post("/api/sync/notify")
def notify_sync_event(payload: Optional[dict] = None):
    msg = payload or {"event": "data_changed", "timestamp": datetime.datetime.now().isoformat()}
    sync_manager.broadcast(msg)
    return {"success": True, "clients_notified": len(sync_manager.active_connections)}

@app.post("/api/sync/habit-toggle")
def sync_habit_toggle_delta(payload: HabitToggleDelta):
    conn = get_db_connection()
    c = conn.cursor()
    try:
        c.execute("SELECT id FROM habits WHERE name = ?", (payload.habit_name,))
        row = c.fetchone()
        if not row:
            c.execute("INSERT INTO habits (name, icon, color, target_days) VALUES (?, 'sparkles', '#6F7C6B', 7)", (payload.habit_name,))
            habit_id = c.lastrowid
        else:
            habit_id = row["id"]

        log_uid = f"{payload.habit_name}||{payload.date}"
        c.execute("SELECT id FROM habit_logs WHERE habit_id = ? AND date = ?", (habit_id, payload.date))
        existing = c.fetchone()

        if payload.status is not None:
            new_done = (payload.status == 1)
        else:
            new_done = (not existing)

        if new_done:
            c.execute("DELETE FROM deleted_records WHERE table_name = 'habit_logs' AND record_uid = ?", (log_uid,))
            c.execute("INSERT OR REPLACE INTO habit_logs (habit_id, date, status, created_at) VALUES (?, ?, 1, CURRENT_TIMESTAMP)", (habit_id, payload.date))
        else:
            c.execute("DELETE FROM habit_logs WHERE habit_id = ? AND date = ?", (habit_id, payload.date))
            c.execute("INSERT OR REPLACE INTO deleted_records (table_name, record_uid, deleted_at) VALUES ('habit_logs', ?, CURRENT_TIMESTAMP)", (log_uid,))

        # Recalculate streak
        c.execute("SELECT date FROM habit_logs WHERE habit_id = ? ORDER BY date DESC", (habit_id,))
        all_dates = {r["date"] for r in c.fetchall()}
        streak = 0
        check_day = get_vn_today()
        if check_day.isoformat() not in all_dates:
            check_day = check_day - datetime.timedelta(days=1)
        while check_day.isoformat() in all_dates:
            streak += 1
            check_day = check_day - datetime.timedelta(days=1)

        c.execute("SELECT best_streak FROM habits WHERE id = ?", (habit_id,))
        b_row = c.fetchone()
        best_streak = max(b_row["best_streak"] if b_row else 0, streak)
        c.execute("UPDATE habits SET streak = ?, best_streak = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (streak, best_streak, habit_id))
        conn.commit()

        # Broadcast instantly via WebSocket to all listening clients
        sync_manager.broadcast({
            "event": "data_changed",
            "tab": "habits",
            "habit_name": payload.habit_name,
            "date": payload.date,
            "is_done": new_done,
            "status": 1 if new_done else 0,
            "timestamp": datetime.datetime.now().isoformat()
        })

        return {"success": True, "habit_name": payload.habit_name, "is_done": new_done, "status": 1 if new_done else 0}
    finally:
        conn.close()

@app.post("/api/sync/todo-toggle")
def sync_todo_toggle_delta(payload: TodoToggleDelta):
    conn = get_db_connection()
    c = conn.cursor()
    try:
        c.execute("SELECT id, status FROM todos WHERE title = ? AND due_date = ?", (payload.title, payload.due_date))
        row = c.fetchone()
        if not row:
            return {"success": False, "message": "Todo not found"}

        if payload.status:
            new_status = payload.status
        else:
            new_status = "pending" if row["status"] == "completed" else "completed"

        completed_at = _utc_now_str() if new_status == "completed" else None
        c.execute("UPDATE todos SET status = ?, completed_at = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (new_status, completed_at, row["id"]))
        if new_status == "completed":
            full_row = c.execute("SELECT * FROM todos WHERE id = ?", (row["id"],)).fetchone()
            _spawn_next_recurring_todo(conn, full_row)
        conn.commit()

        sync_manager.broadcast({
            "event": "data_changed",
            "tab": "todos",
            "title": payload.title,
            "due_date": payload.due_date,
            "status": new_status,
            "timestamp": datetime.datetime.now().isoformat()
        })

        return {"success": True, "title": payload.title, "status": new_status}
    finally:
        conn.close()



STATIC_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static")

# ----------------- BOOTSTRAP & STATS APIS -----------------

@app.get("/api/bootstrap")
def get_bootstrap_overview() -> Dict[str, Any]:
    """Single-request Overview bundle combining todos, habits, health, exams, commute, and month finance."""
    today_vn = get_vn_today()
    today_iso = today_vn.isoformat()
    curr_month = today_vn.strftime("%Y-%m")
    cache_key = f"stats:bootstrap:{today_iso}"
    cached = cache_get(cache_key)
    if cached is not None:
        return cached

    conn = get_db_connection()
    try:
        c = conn.cursor()
        stmts: List[Tuple[str, Tuple[Any, ...]]] = [
            (
                """
                SELECT * FROM todos
                WHERE due_date = ?
                   OR (due_date < ? AND status != 'completed')
                   OR (status = 'completed' AND (date(completed_at, '+7 hours') = ? OR (completed_at IS NULL AND due_date = ?)))
                ORDER BY
                    CASE status WHEN 'completed' THEN 1 ELSE 0 END ASC,
                    CASE priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1 WHEN 'normal' THEN 2 ELSE 3 END ASC,
                    due_date ASC, id DESC
                """,
                (today_iso, today_iso, today_iso, today_iso),
            ),
            ("SELECT * FROM habits ORDER BY id ASC", ()),
            ("SELECT habit_id FROM habit_logs WHERE date = ?", (today_iso,)),
            (
                "SELECT date, steps, sleep_minutes, bed_time, wake_time, resting_hr, avg_hr, "
                "active_calories, distance_km, workout_minutes, water_ml, weight_kg "
                "FROM health_metrics WHERE date = ? LIMIT 1",
                (today_iso,),
            ),
            (
                "SELECT * FROM hust_exams WHERE date >= ? OR date = '' ORDER BY CASE WHEN date = '' THEN 1 ELSE 0 END, date ASC LIMIT 10",
                (today_iso,),
            ),
            (
                "SELECT * FROM commute_sessions WHERE status IN ('on_bus', 'walking') ORDER BY id DESC LIMIT 1",
                (),
            ),
            (
                "SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE month = ? AND type = 'income' AND category != 'Refund / Excluded'",
                (curr_month,),
            ),
            (
                "SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE month = ? AND type = 'income' AND category = 'Refund / Excluded'",
                (curr_month,),
            ),
            (
                "SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE month = ? AND type = 'expense'",
                (curr_month,),
            ),
            (
                "SELECT COUNT(*) FROM transactions WHERE month = ?",
                (curr_month,),
            ),
        ]

        if hasattr(conn, "execute_batch_results"):
            res_list = conn.execute_batch_results(stmts)
        else:
            res_list = [c.execute(s, p).fetchall() for s, p in stmts]

        todos = [dict(r) for r in res_list[0]]
        done_habit_ids = {r[0] for r in res_list[2]}
        habits: List[Dict[str, Any]] = []
        for r in res_list[1]:
            hd = dict(r)
            hd["completed_today"] = hd.get("id") in done_habit_ids
            habits.append(hd)

        health_today = dict(res_list[3][0]) if res_list[3] else None
        from app.routers.hust_academic import _load_upcoming_hust_exams

        hust_exams = _load_upcoming_hust_exams(conn, prefetched_exams=res_list[4])
        commute_active = dict(res_list[5][0]) if res_list[5] else None

        total_income = float(res_list[6][0][0] or 0) if res_list[6] else 0.0
        total_refund = float(res_list[7][0][0] or 0) if res_list[7] else 0.0
        raw_expense = float(res_list[8][0][0] or 0) if res_list[8] else 0.0
        total_expense = max(0.0, raw_expense - total_refund)
        tx_count = int(res_list[9][0][0] or 0) if res_list[9] else 0
        net_balance = total_income + total_refund - raw_expense

        finance_summary: Dict[str, Any] = {
            "month": curr_month,
            "total_income": total_income,
            "total_expense": total_expense,
            "total_refund": total_refund,
            "net_balance": net_balance,
            "total_transactions": tx_count,
        }

        result = {
            "today": today_iso,
            "todos": todos,
            "habits": habits,
            "health_today": health_today,
            "hust_exams": hust_exams,
            "upcoming_exams": hust_exams,
            "commute_active": commute_active,
            "finance_month_summary": finance_summary,
            "finance_summary": finance_summary,
        }
        cache_set(cache_key, result, ttl_sec=5.0)
        return result
    finally:
        conn.close()


@app.get("/api/stats/overview")
def get_stats_overview(month: Optional[str] = Query(None)):
    """Returns overview KPI metrics, MoM % comparison, and month-end forecast."""
    cache_key = f"stats:overview:{month or 'default'}"
    cached = cache_get(cache_key)
    if cached is not None:
        return cached

    conn = get_db_connection()
    try:
        c = conn.cursor()

        # Get available months list
        c.execute("SELECT DISTINCT month FROM transactions ORDER BY month DESC")
        available_months = [row["month"] for row in c.fetchall()]

        selected_month = month
        if not selected_month and available_months:
            selected_month = available_months[0]

        where_clause = ""
        params = []
        if selected_month and selected_month != "all":
            where_clause = "WHERE month = ?"
            params = [selected_month]

        and_or_where = "AND" if where_clause else "WHERE"
        stmts = [
            (f"SELECT COALESCE(SUM(amount), 0) FROM transactions {where_clause} {and_or_where} type = 'income' AND category != 'Refund / Excluded'", tuple(params)),
            (f"SELECT COALESCE(SUM(amount), 0) FROM transactions {where_clause} {and_or_where} type = 'income' AND category = 'Refund / Excluded'", tuple(params)),
            (f"SELECT COALESCE(SUM(amount), 0) FROM transactions {where_clause} {and_or_where} type = 'expense'", tuple(params)),
            (f"SELECT COUNT(*) FROM transactions {where_clause}", tuple(params)),
            (f"SELECT category, SUM(amount) as cat_total FROM transactions {where_clause} {and_or_where} type = 'expense' GROUP BY category ORDER BY cat_total DESC LIMIT 1", tuple(params)),
        ]

        prev_month_iso = None
        if selected_month and selected_month != "all" and "-" in selected_month:
            try:
                y_s, m_s = selected_month.split("-")
                yr, mo = int(y_s), int(m_s)
                py, pm = (yr - 1, 12) if mo == 1 else (yr, mo - 1)
                prev_month_iso = f"{py:04d}-{pm:02d}"
                stmts.append(("SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE month = ? AND type = 'expense'", (prev_month_iso,)))
                stmts.append(("SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE month = ? AND type = 'income' AND category = 'Refund / Excluded'", (prev_month_iso,)))
                stmts.append(("SELECT amount, end_date FROM subscriptions WHERE status = 'active' AND end_date LIKE ?", (f"{selected_month}-%",)))
                stmts.append(("SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE month = ? AND type = 'income' AND category != 'Refund / Excluded'", (prev_month_iso,)))
            except Exception:
                prev_month_iso = None

        if hasattr(conn, "execute_batch_results"):
            res_list = conn.execute_batch_results(stmts)
        else:
            res_list = [c.execute(s, p).fetchall() for s, p in stmts]

        total_income = float(res_list[0][0][0] or 0) if res_list[0] else 0.0
        total_refund = float(res_list[1][0][0] or 0) if res_list[1] else 0.0
        raw_expense = float(res_list[2][0][0] or 0) if res_list[2] else 0.0
        total_expense = max(0.0, raw_expense - total_refund)
        total_transactions = int(res_list[3][0][0] or 0) if res_list[3] else 0
        top_cat_row = res_list[4][0] if res_list[4] else None

        top_category = {
            "name": top_cat_row["category"] if top_cat_row else "None",
            "amount": top_cat_row["cat_total"] if top_cat_row else 0,
            "percentage": round((top_cat_row["cat_total"] / raw_expense * 100), 1) if (top_cat_row and raw_expense > 0) else 0,
        }

        prev_month_expense = None
        expense_mom_pct = None
        prev_month_income = None
        income_mom_pct = None
        balance_mom_pct = None
        forecast_expense = None
        if prev_month_iso and len(res_list) >= 8:
            prev_raw = float(res_list[5][0][0] or 0) if res_list[5] else 0.0
            prev_ref = float(res_list[6][0][0] or 0) if res_list[6] else 0.0
            prev_month_expense = max(0.0, prev_raw - prev_ref)
            if prev_month_expense > 0:
                expense_mom_pct = round(((total_expense - prev_month_expense) / prev_month_expense) * 100.0, 1)

            if len(res_list) >= 9:
                prev_month_income = float(res_list[8][0][0] or 0) if res_list[8] else 0.0
                if prev_month_income > 0:
                    income_mom_pct = round(((total_income - prev_month_income) / prev_month_income) * 100.0, 1)
                prev_net = prev_month_income + prev_ref - prev_raw
                curr_net = total_income + total_refund - raw_expense
                if abs(prev_net) > 0:
                    balance_mom_pct = round(((curr_net - prev_net) / abs(prev_net)) * 100.0, 1)

            today_vn = get_vn_today()
            if selected_month == today_vn.strftime("%Y-%m"):
                days_in_m = calendar.monthrange(today_vn.year, today_vn.month)[1]
                elapsed = max(1, today_vn.day)
                remaining_days = max(0, days_in_m - elapsed)
                daily_pace = total_expense / elapsed
                today_iso = today_vn.isoformat()
                upcoming_subs = sum(
                    float(sr["amount"] or 0)
                    for sr in res_list[7]
                    if str(sr["end_date"] or "")[:10] > today_iso
                )
                forecast_expense = round(total_expense + daily_pace * remaining_days + upcoming_subs)

        net_balance = total_income + total_refund - raw_expense
        savings_rate = round((net_balance / total_income * 100), 1) if total_income > 0 else 0.0

        result = {
            "selected_month": selected_month or "all",
            "available_months": available_months,
            "total_income": total_income,
            "total_expense": total_expense,
            "total_refund": total_refund,
            "net_balance": net_balance,
            "savings_rate": savings_rate,
            "total_transactions": total_transactions,
            "top_category": top_category,
            "prev_month_expense": prev_month_expense,
            "expense_mom_pct": expense_mom_pct,
            "prev_month_income": prev_month_income,
            "income_mom_pct": income_mom_pct,
            "balance_mom_pct": balance_mom_pct,
            "forecast_expense": forecast_expense,
        }
        cache_set(cache_key, result, ttl_sec=5.0)
        return result
    finally:
        conn.close()

@app.get("/api/stats/monthly")
def get_stats_monthly():
    """Returns monthly income, expense and balance timeline for charts."""
    cache_key = "stats:monthly"
    cached = cache_get(cache_key)
    if cached is not None:
        return cached
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("""
            SELECT 
                month,
                SUM(CASE WHEN type = 'income' AND category != 'Refund / Excluded' THEN amount ELSE 0 END) as income,
                SUM(CASE WHEN type = 'income' AND category = 'Refund / Excluded' THEN amount ELSE 0 END) as refund,
                SUM(CASE WHEN type = 'expense' THEN amount ELSE 0 END) as raw_expense
            FROM transactions
            GROUP BY month
            ORDER BY month ASC
        """)
        rows = c.fetchall()

        result = []
        for r in rows:
            inc = float(r["income"] or 0)
            ref = float(r["refund"] or 0)
            raw_exp = float(r["raw_expense"] or 0)
            exp = max(0.0, raw_exp - ref)
            result.append({
                "month": r["month"],
                "income": inc,
                "expense": exp,
                "balance": inc + ref - raw_exp
            })
        cache_set(cache_key, result, ttl_sec=5.0)
        return result
    finally:
        conn.close()

@app.get("/api/stats/weekly")
def get_stats_weekly(month: Optional[str] = Query(None)):
    """Returns weekly expense and income breakdown using Sunday-Saturday calendar weeks clipped to the month."""
    cache_key = f"stats:weekly:{month or 'default'}"
    cached = cache_get(cache_key)
    if cached is not None:
        return cached
    conn = get_db_connection()
    try:
        c = conn.cursor()

        # If no month specified, pick latest transaction month or current VN month
        if not month or month == "all":
            c.execute("SELECT month FROM transactions ORDER BY month DESC LIMIT 1")
            m_row = c.fetchone()
            month = m_row["month"] if m_row else get_vn_today().strftime("%Y-%m")

        try:
            year_num, mon_num = map(int, month.split("-")[:2])
            calendar.monthrange(year_num, mon_num)
        except Exception:
            today = get_vn_today()
            year_num, mon_num = today.year, today.month
            month = f"{year_num:04d}-{mon_num:02d}"

        cal_weeks = calendar.Calendar(firstweekday=calendar.SUNDAY).monthdayscalendar(year_num, mon_num)
        buckets = []
        day_to_week = {}
        for week_row in cal_weeks:
            valid_days = [d for d in week_row if d > 0]
            if not valid_days:
                continue
            start_day, end_day = valid_days[0], valid_days[-1]
            w_range = f"{start_day:02d}/{mon_num:02d}" if start_day == end_day else f"{start_day:02d}–{end_day:02d}/{mon_num:02d}"
            b_idx = len(buckets)
            for d in valid_days:
                day_to_week[d] = b_idx
            buckets.append({
                "week_label": f"Week {b_idx + 1}",
                "week_range": w_range,
                "week_code": f"{month}-W{b_idx + 1}",
                "expense": 0.0,
                "income": 0.0,
                "count": 0
            })

        c.execute("""
            SELECT date, type, amount, category
            FROM transactions
            WHERE month = ?
        """, (month,))
        week_refunds = [0.0 for _ in buckets]
        for r in c.fetchall():
            try:
                day_num = int(str(r["date"]).split("-")[2])
            except Exception:
                continue
            w_idx = day_to_week.get(day_num)
            if w_idx is None:
                continue
            amt = float(r["amount"] or 0)
            cat = str(r["category"] or "")
            if r["type"] == "expense":
                buckets[w_idx]["expense"] += amt
            elif r["type"] == "income":
                if cat == "Refund / Excluded":
                    week_refunds[w_idx] += amt
                else:
                    buckets[w_idx]["income"] += amt
            buckets[w_idx]["count"] += 1

        for idx, b in enumerate(buckets):
            if week_refunds[idx] > 0:
                b["expense"] = max(0.0, b["expense"] - week_refunds[idx])

        cache_set(cache_key, buckets, ttl_sec=5.0)
        return buckets
    finally:
        conn.close()

@app.get("/api/stats/categories")
def get_stats_categories(month: Optional[str] = Query(None), type: str = "expense"):
    """Returns category breakdown with percentages and colors for Pie / Donut Chart."""
    cache_key = f"stats:categories:{month or 'all'}:{type}"
    cached = cache_get(cache_key)
    if cached is not None:
        return cached
    conn = get_db_connection()
    try:
        c = conn.cursor()

        where_clause = "WHERE t.type = ?"
        params = [type]

        if month and month != "all":
            where_clause += " AND t.month = ?"
            params.append(month)

        query = f"""
            SELECT 
                t.category,
                COALESCE(c.color, '#6F7C6B') as color,
                COALESCE(c.icon, 'tag') as icon,
                SUM(t.amount) as total_amount,
                COUNT(t.id) as count
            FROM transactions t
            LEFT JOIN categories c ON t.category = c.name
            {where_clause}
            GROUP BY t.category
            ORDER BY total_amount DESC
        """
        c.execute(query, params)
        rows = c.fetchall()

        total_sum = sum(r["total_amount"] for r in rows) if rows else 0.0

        result = []
        for r in rows:
            amt = r["total_amount"]
            pct = round((amt / total_sum * 100), 1) if total_sum > 0 else 0.0
            result.append({
                "category": r["category"],
                "color": r["color"],
                "icon": r["icon"],
                "amount": amt,
                "count": r["count"],
                "percentage": pct
            })

        res_obj = {"total": total_sum, "breakdown": result}
        cache_set(cache_key, res_obj, ttl_sec=5.0)
        return res_obj
    finally:
        conn.close()

@app.get("/api/stats/daily")
def get_stats_daily(month: Optional[str] = Query(None)):
    """Returns daily income, expense, transfer, and count breakdown for a calendar month."""
    target_month = month
    if not target_month or target_month == "all":
        target_month = get_vn_now().strftime("%Y-%m")
    cache_key = f"stats:daily:{target_month}"
    cached = cache_get(cache_key)
    if cached is not None:
        return cached
    conn = get_db_connection()
    try:
        c = conn.cursor()

        c.execute("""
            SELECT
                date,
                SUM(CASE WHEN type = 'expense' THEN amount ELSE 0 END) as raw_expense,
                SUM(CASE WHEN type = 'income' AND category != 'Refund / Excluded' THEN amount ELSE 0 END) as income,
                SUM(CASE WHEN type = 'income' AND category = 'Refund / Excluded' THEN amount ELSE 0 END) as refund,
                SUM(CASE WHEN type = 'transfer' THEN amount ELSE 0 END) as transfer,
                COUNT(*) as count
            FROM transactions
            WHERE month = ?
            GROUP BY date
            ORDER BY date ASC
        """, (target_month,))
        rows = c.fetchall()

        days = {}
        for r in rows:
            raw_exp = float(r["raw_expense"] or 0)
            ref = float(r["refund"] or 0)
            days[r["date"]] = {
                "expense": max(0.0, raw_exp - ref),
                "income": float(r["income"] or 0),
                "transfer": r["transfer"] or 0,
                "count": r["count"] or 0
            }
        res_obj = {"month": target_month, "days": days}
        cache_set(cache_key, res_obj, ttl_sec=5.0)
        return res_obj
    finally:
        conn.close()

# ----------------- TRANSACTIONS APIS -----------------

@app.get("/api/transactions")
def get_transactions(
    month: Optional[str] = Query(None),
    date: Optional[str] = Query(None),
    week: Optional[str] = Query(None),
    category: Optional[str] = Query(None),
    type: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    sort_by: Optional[str] = Query("date"),
    sort_dir: Optional[str] = Query("desc"),
    limit: int = 100,
    offset: int = 0
):
    safe_limit = max(1, min(int(limit or 100), 500))
    safe_offset = max(0, int(offset or 0))
    conn = get_db_connection()
    try:
        c = conn.cursor()

        filters = []
        params = []

        if date:
            filters.append("t.date = ?")
            params.append(date)
        elif month and month != "all":
            filters.append("t.month = ?")
            params.append(month)
        if week and week != "all":
            filters.append("t.week = ?")
            params.append(week)
        if category and category != "all":
            filters.append("t.category = ?")
            params.append(category)
        if type and type != "all":
            filters.append("t.type = ?")
            params.append(type)
        if search:
            filters.append("(t.description LIKE ? OR t.raw_description LIKE ? OR t.ref_no LIKE ? OR COALESCE(t.note, '') LIKE ?)")
            s_pat = f"%{search}%"
            params.extend([s_pat, s_pat, s_pat, s_pat])

        where_str = ("WHERE " + " AND ".join(filters)) if filters else ""

        sort_col_map = {
            "date": "t.date",
            "description": "LOWER(COALESCE(NULLIF(t.description, ''), t.raw_description))",
            "category": "LOWER(t.category)",
            "amount": "t.amount",
        }
        sort_col = sort_col_map.get(str(sort_by or "date").lower(), "t.date")
        sort_direction = "ASC" if str(sort_dir or "desc").lower() == "asc" else "DESC"
        order_clause = (
            f"{sort_col} {sort_direction}, t.created_at DESC, t.id DESC"
            if sort_col == "t.date"
            else f"{sort_col} {sort_direction}, t.date DESC, t.id DESC"
        )

        # Count total
        c.execute(f"SELECT COUNT(*) FROM transactions t {where_str}", params)
        total_count = c.fetchone()[0]

        # Select transactions
        query = f"""
            SELECT 
                t.id, t.statement_id, t.date, t.month, t.week, t.type,
                t.amount, t.category, t.description, t.raw_description,
                COALESCE(t.note, '') as note,
                CASE WHEN COALESCE(t.receipt_url, '') != '' THEN 1 ELSE 0 END as has_receipt,
                t.ref_no, t.balance, t.ai_confidence, t.is_manual_category,
                t.created_at,
                COALESCE(c.color, '#6F7C6B') as color,
                COALESCE(c.icon, 'tag') as icon
            FROM transactions t
            LEFT JOIN categories c ON t.category = c.name
            {where_str}
            ORDER BY {order_clause}
            LIMIT ? OFFSET ?
        """
        c.execute(query, params + [safe_limit, safe_offset])
        rows = [dict(r) for r in c.fetchall()]
    finally:
        conn.close()

    return {"total": total_count, "items": rows}

@app.post("/api/transactions")
def create_transaction(item: TransactionCreate):
    date_iso, month_iso, week_iso = parse_vietnamese_date(item.date)
    if item.category in ("Internal Transfer", "Chuyển khoản nội bộ"):
        tx_type = "transfer"
    elif item.category == "Refund / Excluded":
        tx_type = "income"
    else:
        tx_type = item.type

    conn = get_db_connection()
    try:
        c = conn.cursor()
        trans_uid = f"{date_iso}||{item.amount}||{tx_type}||{item.description}"
        c.execute("DELETE FROM deleted_records WHERE table_name = 'transactions' AND record_uid = ?", (trans_uid,))
        created_at_vn = f"{date_iso} {get_vn_now().strftime('%H:%M:%S')}"
        c.execute("""
            INSERT INTO transactions (
                date, month, week, type, amount, category, 
                description, raw_description, note, ref_no, is_manual_category, ai_confidence, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 1.0, ?, CURRENT_TIMESTAMP)
        """, (
            date_iso, month_iso, week_iso, tx_type, item.amount, item.category,
            item.description, item.raw_description or item.description, item.note or "", item.ref_no or "", created_at_vn
        ))
        new_id = c.lastrowid
        conn.commit()
    finally:
        conn.close()

    cache_invalidate("stats:")
    learn_user_rule(item.description, item.category)
    if tx_type in ("expense", "income") and new_id and sync_manager.loop and sync_manager.loop.is_running():
        try:
            from app.ai.telegram_bot import notify_new_transaction_to_telegram
            asyncio.run_coroutine_threadsafe(
                notify_new_transaction_to_telegram(
                    int(new_id),
                    tx_type,
                    float(item.amount),
                    item.description,
                    item.category,
                    date_iso,
                ),
                sync_manager.loop,
            )
        except Exception:
            pass
    sync_manager.broadcast({"event": "data_changed", "tab": "finance", "action": "create", "id": new_id, "timestamp": datetime.datetime.now().isoformat()})
    return {"status": "success", "id": new_id}

@app.put("/api/transactions/{trans_id}")
def update_transaction(trans_id: int, item: TransactionUpdate):
    conn = get_db_connection()
    try:
        c = conn.cursor()

        c.execute("SELECT * FROM transactions WHERE id = ?", (trans_id,))
        current = c.fetchone()
        if not current:
            raise HTTPException(status_code=404, detail="Transaction not found")

        date_iso = current["date"]
        month_iso = current["month"]
        week_iso = current["week"]
        if item.date:
            date_iso, month_iso, week_iso = parse_vietnamese_date(item.date)

        new_amount = item.amount if item.amount is not None else current["amount"]
        new_type = item.type if item.type is not None else current["type"]
        new_category = item.category if item.category is not None else current["category"]
        if new_category in ("Internal Transfer", "Chuyển khoản nội bộ"):
            new_type = "transfer"
        elif new_category == "Refund / Excluded":
            new_type = "income"
        new_desc = item.description if item.description is not None else current["description"]
        new_note = item.note if item.note is not None else (current["note"] if "note" in current.keys() else "")
        is_manual = item.is_manual_category if item.is_manual_category is not None else current["is_manual_category"]

        c.execute("""
            UPDATE transactions
            SET date = ?, month = ?, week = ?, amount = ?, type = ?, category = ?, description = ?, note = ?, is_manual_category = ?, ai_confidence = 1.0, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (date_iso, month_iso, week_iso, new_amount, new_type, new_category, new_desc, new_note, is_manual, trans_id))
        conn.commit()
    finally:
        conn.close()

    cache_invalidate("stats:")
    # Automatically learn from user category correction
    if item.category and item.category != current["category"]:
        learn_user_rule(new_desc, item.category)

    sync_manager.broadcast({"event": "data_changed", "tab": "finance", "action": "update", "id": trans_id, "timestamp": datetime.datetime.now().isoformat()})
    return {"status": "success"}


class TransactionNoteUpdate(BaseModel):
    note: str = ""


@app.patch("/api/transactions/{trans_id}/note")
def update_transaction_note(trans_id: int, payload: TransactionNoteUpdate):
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT id FROM transactions WHERE id = ?", (trans_id,))
        if not c.fetchone():
            raise HTTPException(status_code=404, detail="Transaction not found")
        clean_note = str(payload.note or "").strip()[:300]
        c.execute(
            "UPDATE transactions SET note = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (clean_note, trans_id),
        )
        conn.commit()
    finally:
        conn.close()
    cache_invalidate("stats:")
    sync_manager.broadcast({"event": "data_changed", "tab": "finance", "action": "update", "id": trans_id, "timestamp": datetime.datetime.now().isoformat()})
    return {"status": "success", "id": trans_id, "note": clean_note}


class TransactionDescriptionUpdate(BaseModel):
    description: str


@app.patch("/api/transactions/{tx_id}/description")
def update_transaction_description(tx_id: int, payload: TransactionDescriptionUpdate):
    """Update a transaction's description text and notify connected clients."""
    clean_desc = str(payload.description or "").strip()[:500]
    if not clean_desc:
        raise HTTPException(status_code=400, detail="Description cannot be empty")
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT id FROM transactions WHERE id = ?", (tx_id,))
        if not c.fetchone():
            raise HTTPException(status_code=404, detail="Transaction not found")
        c.execute(
            "UPDATE transactions SET description = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (clean_desc, tx_id),
        )
        conn.commit()
    finally:
        conn.close()
    cache_invalidate("stats:")
    sync_manager.broadcast({"event": "data_changed", "tab": "finance", "action": "update", "id": tx_id, "timestamp": datetime.datetime.now().isoformat()})
    return {"status": "ok", "id": tx_id, "description": clean_desc}

@app.put("/api/transactions/{trans_id}/category")
def update_transaction_category(trans_id: int, payload: CategoryUpdate):
    new_category = payload.category
    if not new_category:
        raise HTTPException(status_code=400, detail="Category is required")

    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT * FROM transactions WHERE id = ?", (trans_id,))
        current = c.fetchone()
        if not current:
            raise HTTPException(status_code=404, detail="Transaction not found")

        new_type = current["type"]
        if new_category in ("Internal Transfer", "Chuyển khoản nội bộ"):
            new_type = "transfer"
        elif new_category == "Refund / Excluded":
            new_type = "income"
        elif current["type"] == "transfer":
            c.execute("SELECT type FROM categories WHERE name = ?", (new_category,))
            cat_row = c.fetchone()
            new_type = cat_row["type"] if (cat_row and cat_row["type"] in ("expense", "income")) else "expense"

        c.execute("""
            UPDATE transactions
            SET category = ?, type = ?, is_manual_category = 1, ai_confidence = 1.0, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (new_category, new_type, trans_id))
        conn.commit()

        # Re-fetch updated row with category color & icon
        c.execute("""
            SELECT t.*, COALESCE(c.color, '#6F7C6B') as color, COALESCE(c.icon, 'tag') as icon
            FROM transactions t
            LEFT JOIN categories c ON t.category = c.name
            WHERE t.id = ?
        """, (trans_id,))
        updated_row = dict(c.fetchone())
    finally:
        conn.close()

    cache_invalidate("stats:")
    # Learn user rule
    desc = updated_row.get("description") or updated_row.get("raw_description") or ""
    learn_user_rule(desc, new_category)

    sync_manager.broadcast({"event": "data_changed", "tab": "finance", "action": "update_category", "id": trans_id, "timestamp": datetime.datetime.now().isoformat()})

    target_column = "other" if new_category in ("Other", "Khác") else "categorized"

    return {
        "status": "success",
        "id": trans_id,
        "category": new_category,
        "target_column": target_column,
        "transaction": updated_row
    }

@app.get("/api/transactions/columns")
def get_transaction_columns(
    month: Optional[str] = Query(None),
    type: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    limit: int = Query(500, ge=1, le=2000),
):
    """
    Returns transactions organized into 3 columns:
    1. 'categorized' (Đã phân loại): category NOT IN ('Khác', 'Chưa phân loại') AND (is_manual_category = 1 OR ai_confidence >= 0.65)
    2. 'unclassified' (Chưa phân loại): (is_manual_category = 0 AND (ai_confidence < 0.65 OR category = 'Chưa phân loại'))
    3. 'other' (Khác): category = 'Khác' AND (is_manual_category = 1 OR ai_confidence >= 0.65)
    """
    safe_limit = max(1, min(int(limit or 500), 2000))
    conn = get_db_connection()
    c = conn.cursor()

    base_filters = []
    base_params = []

    if month and month != "all":
        base_filters.append("t.month = ?")
        base_params.append(month)
    if type and type != "all":
        base_filters.append("t.type = ?")
        base_params.append(type)
    if search:
        base_filters.append("(t.description LIKE ? OR t.raw_description LIKE ? OR t.ref_no LIKE ?)")
        s_pat = f"%{search}%"
        base_params.extend([s_pat, s_pat, s_pat])

    filter_sql = (" WHERE " + " AND ".join(base_filters)) if base_filters else ""

    select_clause = f"""
        SELECT 
            t.id, t.statement_id, t.date, t.month, t.week, t.type,
            t.amount, t.category, t.description, t.raw_description,
            t.ref_no, t.balance, t.ai_confidence, t.is_manual_category,
            COALESCE(c.color, '#6F7C6B') as color,
            COALESCE(c.icon, 'tag') as icon
        FROM transactions t
        LEFT JOIN categories c ON t.category = c.name
        {filter_sql}
        ORDER BY t.date DESC, t.id DESC
        LIMIT ?
    """

    try:
        c.execute(select_clause, base_params + [safe_limit + 1])
        all_rows = [dict(r) for r in c.fetchall()]
    finally:
        conn.close()

    truncated = len(all_rows) > safe_limit
    if truncated:
        all_rows = all_rows[:safe_limit]

    categorized_items = []
    unclassified_items = []
    other_items = []
    for row in all_rows:
        cat = row.get("category") or ""
        is_manual = int(row.get("is_manual_category") or 0) == 1
        conf = float(row.get("ai_confidence") or 0)
        if not is_manual and (conf < 0.65 or cat in ("Uncategorized", "Chưa phân loại")):
            unclassified_items.append(row)
        elif cat in ("Other", "Khác") and (is_manual or conf >= 0.65):
            other_items.append(row)
        elif cat not in ("Other", "Uncategorized", "Khác", "Chưa phân loại") and (is_manual or conf >= 0.65):
            categorized_items.append(row)

    cat_total = sum(x["amount"] for x in categorized_items if x["type"] == "expense")
    unclass_total = sum(x["amount"] for x in unclassified_items if x["type"] == "expense")
    other_total = sum(x["amount"] for x in other_items if x["type"] == "expense")

    return {
        "categorized": categorized_items,
        "unclassified": unclassified_items,
        "other": other_items,
        "truncated": truncated,
        "stats": {
            "categorized_count": len(categorized_items),
            "categorized_amount": cat_total,
            "unclassified_count": len(unclassified_items),
            "unclassified_amount": unclass_total,
            "other_count": len(other_items),
            "other_amount": other_total,
            "total_count": len(categorized_items) + len(unclassified_items) + len(other_items)
        }
    }

@app.delete("/api/transactions/{trans_id}")
def delete_transaction(trans_id: int):
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT date, amount, type, description FROM transactions WHERE id = ?", (trans_id,))
        row = c.fetchone()
        if row:
            uid = f"{row['date']}||{row['amount']}||{row['type']}||{row['description']}"
            c.execute("INSERT OR REPLACE INTO deleted_records (table_name, record_uid) VALUES ('transactions', ?)", (uid,))
            c.execute("DELETE FROM transactions WHERE id = ?", (trans_id,))
        conn.commit()
    finally:
        conn.close()
    cache_invalidate("stats:")
    sync_manager.broadcast({"event": "data_changed", "tab": "finance", "action": "delete", "id": trans_id, "timestamp": datetime.datetime.now().isoformat()})
    return {"status": "success", "message": "Transaction deleted successfully"}

# ----------------- UPLOAD & STATEMENT INGESTION APIS -----------------

_MAX_STATEMENT_BYTES = 25 * 1024 * 1024


async def _read_upload_bounded(file: UploadFile, max_bytes: int, limit_msg: str) -> bytes:
    """Stream an UploadFile in 1MB chunks and abort with HTTP 413 as soon as max_bytes is exceeded."""
    buf = bytearray()
    chunk_size = 1024 * 1024
    while True:
        chunk = await file.read(chunk_size)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > max_bytes:
            raise HTTPException(status_code=413, detail=limit_msg)
    content = bytes(buf)
    del buf
    return content


def _parse_statement_bytes(content: bytes, filename: str, statement_month: Optional[str]) -> list:
    parsed = []
    try:
        if filename.endswith(".csv"):
            from app.parsers.csv_parser import parse_csv_statement
            parsed = parse_csv_statement(content, default_month=statement_month)
        elif filename.endswith((".xlsx", ".xls")):
            from app.parsers.excel_parser import parse_excel_statement
            parsed = parse_excel_statement(content, default_month=statement_month)
        elif filename.endswith(".pdf"):
            from app.parsers.pdf_parser import parse_pdf_statement
            parsed = parse_pdf_statement(content, default_month=statement_month)
        else:
            parsed = parse_raw_text_statement(content.decode("utf-8", errors="ignore"), default_month=statement_month)
    except Exception as parse_err:
        logger.error(f"Error in primary parser for {filename}: {parse_err}")

    if not parsed:
        try:
            text_candidate = ""
            for enc in ["utf-8", "utf-8-sig", "cp1258", "latin-1"]:
                try:
                    text_candidate = content.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            if text_candidate:
                parsed = parse_raw_text_statement(text_candidate, default_month=statement_month)
        except Exception:
            pass
    return parsed


def _normalize_categorized_tx_type(tx: dict) -> str:
    cat = tx.get("category") or "Other"
    if cat in ("Chưa phân loại", "Uncategorized", "Khác"):
        tx["category"] = "Other"
        cat = "Other"
    if cat in ("Chuyển khoản nội bộ", "Internal Transfer"):
        tx["category"] = "Other"
        return "transfer"
    if cat == "Refund / Excluded":
        return "income"
    return tx.get("type", "expense")


@app.post("/api/upload/statement")
async def upload_statement(
    file: UploadFile = File(...),
    bank_name: str = Form("Ngân hàng"),
    statement_month: Optional[str] = Form(None)
):
    """
    Accepts PDF, Excel (.xlsx, .xls), or CSV bank statement file.
    Parses and auto-categorizes via AI rules + LLM fallback.
    """
    content = await _read_upload_bounded(file, _MAX_STATEMENT_BYTES, "Statement file exceeds 25MB limit.")
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded statement file is empty.")
    orig_filename = (file.filename or "statement").strip() or "statement"
    filename = orig_filename.lower()

    parsed = await asyncio.to_thread(_parse_statement_bytes, content, filename, statement_month)

    if not parsed:
        raise HTTPException(
            status_code=400,
            detail=f"No transactions detected in '{orig_filename}'. Please check that the file is a valid bank statement (with Date and Amount columns) or use 'Paste SMS / Text' instead."
        )

    # Deduce date range & statement month
    dates = [t["date"] for t in parsed if t.get("date")]
    min_date = min(dates) if dates else "2026-11-01"
    max_date = max(dates) if dates else "2026-11-02"
    min_month = min_date[:7]
    max_month = max_date[:7]
    statement_range = f"{min_month} ~ {max_month}" if min_month != max_month else min_month

    # Connect to DB and check for duplicate transactions (offload blocking DB I/O to worker thread)
    def _fetch_existing_txs():
        conn = get_db_connection()
        try:
            c = conn.cursor()
            c.execute("""
                SELECT id, date, type, amount, description, raw_description, ref_no, balance 
                FROM transactions 
                WHERE date >= ? AND date <= ?
            """, (min_date, max_date))
            return [dict(r) for r in c.fetchall()]
        finally:
            conn.close()

    existing_rows = await asyncio.to_thread(_fetch_existing_txs)

    existing_by_date = {}
    for ex in existing_rows:
        d = ex["date"]
        existing_by_date.setdefault(d, []).append(ex)

    # Filter out duplicates
    new_transactions = []
    duplicate_count = 0

    for t in parsed:
        d = t.get("date", "")
        day_existing = existing_by_date.get(d, [])
        if is_duplicate_transaction(t, day_existing):
            duplicate_count += 1
        else:
            new_transactions.append(t)
            day_existing.append(t)
            existing_by_date[d] = day_existing

    # If all items were duplicates
    if not new_transactions:
        return {
            "status": "warning",
            "message": f"All {duplicate_count} transactions in this statement already exist (automatically skipped to avoid duplicates).",
            "transaction_count": 0,
            "duplicate_count": duplicate_count,
            "month": statement_range,
            "total_in": 0,
            "total_out": 0
        }

    # AI Auto-Categorize batch ONLY for newly detected transactions
    categorized = await batch_categorize_transactions(new_transactions, use_ai=True)
    for t in categorized:
        t["type"] = _normalize_categorized_tx_type(t)

    total_in = sum(t["amount"] for t in categorized if t["type"] == "income")
    total_out = sum(t["amount"] for t in categorized if t["type"] == "expense")

    def _persist_statement():
        conn = get_db_connection()
        stmt_id = None
        try:
            c = conn.cursor()
            c.execute("""
                INSERT INTO statements (filename, bank_name, statement_month, total_in, total_out, transaction_count)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (orig_filename, bank_name, statement_range, total_in, total_out, len(categorized)))
            stmt_id = c.lastrowid

            tx_stmts = [
                (
                    """
                    INSERT INTO transactions (
                        statement_id, date, month, week, type, amount, category, 
                        description, raw_description, ref_no, balance, ai_confidence, is_manual_category
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        stmt_id, t["date"], t["month"], t["week"], t["type"], t["amount"], t["category"],
                        t["description"], t.get("raw_description", ""), t.get("ref_no", ""),
                        t.get("balance"), t.get("ai_confidence", 0.8), t.get("is_manual_category", 0)
                    ),
                )
                for t in categorized
            ]
            exec_chunked_batch(conn, tx_stmts)
            conn.commit()
            return stmt_id
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            if stmt_id:
                try:
                    if hasattr(conn, "execute_transaction"):
                        conn.execute_transaction([
                            ("DELETE FROM transactions WHERE statement_id = ?", (stmt_id,)),
                            ("DELETE FROM statements WHERE id = ?", (stmt_id,)),
                        ])
                    else:
                        conn.execute("DELETE FROM transactions WHERE statement_id = ?", (stmt_id,))
                        conn.execute("DELETE FROM statements WHERE id = ?", (stmt_id,))
                        conn.commit()
                except Exception:
                    pass
            raise
        finally:
            conn.close()

    statement_id = await asyncio.to_thread(_persist_statement)

    sync_manager.broadcast({"event": "data_changed", "tab": "finance", "action": "upload_statement", "count": len(categorized), "timestamp": datetime.datetime.now().isoformat()})
    return {
        "status": "success",
        "statement_id": statement_id,
        "filename": orig_filename,
        "month": statement_range,
        "latest_month": max_month,
        "transaction_count": len(categorized),
        "duplicate_count": duplicate_count,
        "total_in": total_in,
        "total_out": total_out,
        "message": f"Added {len(categorized)} new transactions ({duplicate_count} duplicates skipped)."
    }

@app.post("/api/upload/text")
async def upload_raw_text(payload: RawTextUpload):
    """Parses pasted raw SMS / bank notifications text with duplicate check."""
    parsed = await asyncio.to_thread(parse_raw_text_statement, payload.text, default_month=payload.statement_month)
    if not parsed:
        raise HTTPException(status_code=400, detail="No valid transactions found in the pasted text.")

    dates = [t["date"] for t in parsed if t.get("date")]
    min_date = min(dates) if dates else "2026-11-01"
    max_date = max(dates) if dates else "2026-11-02"
    min_month = min_date[:7]
    max_month = max_date[:7]
    stmt_month = f"{min_month} ~ {max_month}" if min_month != max_month else min_month

    def _fetch_existing_raw():
        conn = get_db_connection()
        try:
            c = conn.cursor()
            c.execute("""
                SELECT id, date, type, amount, description, raw_description, ref_no, balance 
                FROM transactions 
                WHERE date >= ? AND date <= ?
            """, (min_date, max_date))
            return [dict(r) for r in c.fetchall()]
        finally:
            conn.close()

    existing_rows = await asyncio.to_thread(_fetch_existing_raw)

    existing_by_date = {}
    for ex in existing_rows:
        d = ex["date"]
        existing_by_date.setdefault(d, []).append(ex)

    new_transactions = []
    duplicate_count = 0

    for t in parsed:
        d = t.get("date", "")
        day_existing = existing_by_date.get(d, [])
        if is_duplicate_transaction(t, day_existing):
            duplicate_count += 1
        else:
            new_transactions.append(t)
            day_existing.append(t)
            existing_by_date[d] = day_existing

    if not new_transactions:
        return {
            "status": "warning",
            "message": f"All {duplicate_count} transactions already exist in the system (duplicates skipped).",
            "transaction_count": 0,
            "duplicate_count": duplicate_count,
            "month": stmt_month,
            "total_in": 0,
            "total_out": 0
        }

    categorized = await batch_categorize_transactions(new_transactions, use_ai=True)
    for t in categorized:
        t["type"] = _normalize_categorized_tx_type(t)

    total_in = sum(t["amount"] for t in categorized if t["type"] == "income")
    total_out = sum(t["amount"] for t in categorized if t["type"] == "expense")

    def _persist_raw_statement():
        conn = get_db_connection()
        stmt_id = None
        try:
            c = conn.cursor()
            c.execute("""
                INSERT INTO statements (filename, bank_name, statement_month, total_in, total_out, transaction_count)
                VALUES (?, ?, ?, ?, ?, ?)
            """, ("Văn bản dán trực tiếp", payload.bank_name or "Ngân hàng", stmt_month, total_in, total_out, len(categorized)))
            stmt_id = c.lastrowid

            tx_stmts = [
                (
                    """
                    INSERT INTO transactions (
                        statement_id, date, month, week, type, amount, category, 
                        description, raw_description, ref_no, balance, ai_confidence, is_manual_category
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        stmt_id, t["date"], t["month"], t["week"], t["type"], t["amount"], t["category"],
                        t["description"], t.get("raw_description", ""), t.get("ref_no", ""),
                        t.get("balance"), t.get("ai_confidence", 0.8), 0
                    ),
                )
                for t in categorized
            ]
            exec_chunked_batch(conn, tx_stmts)
            conn.commit()
            return stmt_id
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            if stmt_id:
                try:
                    if hasattr(conn, "execute_transaction"):
                        conn.execute_transaction([
                            ("DELETE FROM transactions WHERE statement_id = ?", (stmt_id,)),
                            ("DELETE FROM statements WHERE id = ?", (stmt_id,)),
                        ])
                    else:
                        conn.execute("DELETE FROM transactions WHERE statement_id = ?", (stmt_id,))
                        conn.execute("DELETE FROM statements WHERE id = ?", (stmt_id,))
                        conn.commit()
                except Exception:
                    pass
            raise
        finally:
            conn.close()

    statement_id = await asyncio.to_thread(_persist_raw_statement)

    sync_manager.broadcast({"event": "data_changed", "tab": "finance", "action": "upload_raw_text", "count": len(categorized), "timestamp": datetime.datetime.now().isoformat()})
    return {
        "status": "success",
        "statement_id": statement_id,
        "month": stmt_month,
        "latest_month": max_month,
        "transaction_count": len(categorized),
        "duplicate_count": duplicate_count,
        "total_in": total_in,
        "total_out": total_out,
        "message": f"Added {len(categorized)} new transactions ({duplicate_count} duplicates skipped)."
    }

@app.post("/api/reset-all")
def reset_all_data():
    """Resets all transactions and uploaded statements cleanly."""
    conn = get_db_connection()
    try:
        rows = conn.execute("SELECT date, amount, type, description FROM transactions").fetchall()
        tomb_stmts = [
            (
                "INSERT OR REPLACE INTO deleted_records (table_name, record_uid, deleted_at) VALUES ('transactions', ?, CURRENT_TIMESTAMP)",
                (f"{r['date']}||{r['amount']}||{r['type']}||{r['description']}",),
            )
            for r in rows
        ]
        if tomb_stmts:
            exec_chunked_batch(conn, tomb_stmts, chunk_size=75)
        stmts = [
            ("DELETE FROM transactions", ()),
            ("DELETE FROM statements", ()),
        ]
        if hasattr(conn, "execute_transaction"):
            conn.execute_transaction(stmts)
        else:
            c = conn.cursor()
            c.execute("BEGIN")
            c.execute("DELETE FROM transactions")
            c.execute("DELETE FROM statements")
            conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()
    cache_invalidate("stats:")
    sync_manager.broadcast({"event": "data_changed", "tab": "finance", "action": "reset_all", "timestamp": datetime.datetime.now().isoformat()})
    return {"status": "success", "message": "All transactions and statements have been cleared."}

@app.post("/api/ai/categorize-pending")
async def categorize_pending():
    """Forces AI re-categorization on any transaction labeled 'Khác' or low confidence."""
    def _fetch_pending():
        conn = get_db_connection()
        try:
            c = conn.cursor()
            c.execute("""
                SELECT id, description, raw_description, amount, type, category, is_manual_category
                FROM transactions
                WHERE is_manual_category = 0
                  AND (category IN ('Other', 'Khác', 'Uncategorized', 'Chưa phân loại') OR ai_confidence < 0.75)
                LIMIT 50
            """)
            return [dict(r) for r in c.fetchall()]
        finally:
            conn.close()

    rows = await asyncio.to_thread(_fetch_pending)
    if not rows:
        return {"status": "success", "updated_count": 0, "message": "Tất cả giao dịch đã được phân loại chính xác!"}

    updated = await batch_categorize_transactions(rows, use_ai=True)

    def _apply_updates():
        stmts = [
            (
                "UPDATE transactions SET category = ?, ai_confidence = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (item["category"], item.get("ai_confidence", 0.9), item["id"]),
            )
            for item in updated
            if item.get("category") not in ("Khác", "Other", "Uncategorized", "Chưa phân loại", None, "")
        ]
        if not stmts:
            return 0
        conn = get_db_connection()
        try:
            return exec_chunked_batch(conn, stmts, chunk_size=75)
        finally:
            conn.close()

    count = await asyncio.to_thread(_apply_updates)
    if count > 0:
        cache_invalidate("stats:")
        sync_manager.broadcast({"event": "data_changed", "tab": "finance", "action": "categorize_pending", "timestamp": datetime.datetime.now().isoformat()})
    return {"status": "success", "updated_count": count}


# ----------------- WEB AI ASSISTANT CHAT APIS -----------------

WEB_AI_CHAT_ID = "web_ui"
_VALID_PERSONA_MODES = ("warm", "concise", "strict_coach")


class WebAiChatRequest(BaseModel):
    message: str


class AiMemoryFactPayload(BaseModel):
    fact_key: Optional[str] = None
    category: Optional[str] = "general"
    fact_value: str
    confidence: Optional[float] = 0.95


class AiMemoryFactUpdatePayload(BaseModel):
    category: Optional[str] = None
    fact_value: Optional[str] = None
    confidence: Optional[float] = None


class AiAliasPayload(BaseModel):
    alias: str
    canonical_name: str
    entity_type: Optional[str] = "person"
    notes: Optional[str] = ""


class AiPersonaPayload(BaseModel):
    persona_mode: Optional[str] = None
    unified_session: Optional[bool] = None


class AiUsageBudgetPayload(BaseModel):
    budget_tokens: int = 0


def _get_ai_session_prefs() -> Dict[str, Any]:
    vals = _load_settings_keys(("ai_persona_mode", "ai_unified_session"))
    mode = vals.get("ai_persona_mode", "warm").strip().lower() or "warm"
    if mode not in _VALID_PERSONA_MODES:
        mode = "warm"
    unified = vals.get("ai_unified_session", "0").strip().lower() in ("1", "true", "yes", "on")
    return {"persona_mode": mode, "unified_session": unified}


def _get_unified_chat_ids(unified: Optional[bool] = None) -> List[str]:
    if unified is None:
        unified = bool(_get_ai_session_prefs().get("unified_session"))
    cids = [WEB_AI_CHAT_ID]
    if unified:
        raw_allowed = os.environ.get("TELEGRAM_ALLOWED_CHAT_ID", "").strip()
        for part in raw_allowed.split(","):
            cid = part.strip()
            if cid and cid not in cids:
                cids.append(cid)
                break
    return cids


@app.get("/api/ai/chat/history")
def get_web_ai_chat_history(limit: int = 30):
    safe_limit = max(1, min(int(limit or 30), 60))
    prefs = _get_ai_session_prefs()
    chat_ids = _get_unified_chat_ids(prefs["unified_session"])
    conn = get_db_connection()
    try:
        placeholders = ",".join("?" for _ in chat_ids)
        rows = conn.execute(
            f"SELECT id, chat_id, user_text, bot_reply, created_at FROM telegram_chat_history "
            f"WHERE chat_id IN ({placeholders}) ORDER BY id DESC LIMIT ?",
            (*chat_ids, safe_limit),
        ).fetchall()
        items = [dict(r) for r in reversed(rows)]

        active_pending_cards: List[Dict[str, Any]] = []
        try:
            now_ts = time.time()
            card_kinds = ("confirm_ops", "disambig", "ocr_tx", "health_ocr", "schedule_ocr", "bulk_batch", "retry_ai")
            k_ph = ",".join("?" for _ in card_kinds)
            p_rows = conn.execute(
                f"SELECT token, kind, payload_json, created_at FROM pending_actions "
                f"WHERE chat_id IN ({placeholders}) AND kind IN ({k_ph}) AND expires_at > ? "
                f"ORDER BY created_at DESC, rowid DESC LIMIT 10",
                (*chat_ids, *card_kinds, now_ts),
            ).fetchall()
            for pr in p_rows:
                try:
                    p_obj = json.loads(pr["payload_json"] or "{}")
                except Exception:
                    p_obj = {}
                if not isinstance(p_obj, dict):
                    p_obj = {}
                k_name = str(pr["kind"] or "")
                card: Dict[str, Any] = {
                    "kind": k_name,
                    "token": str(pr["token"] or ""),
                    "created_at": str(pr["created_at"] or ""),
                }
                if k_name == "confirm_ops":
                    card["summaries"] = p_obj.get("summaries") or []
                elif k_name == "disambig":
                    card["choices"] = p_obj.get("options") or p_obj.get("choices") or []
                elif k_name == "ocr_tx":
                    card["items"] = p_obj.get("items") or []
                    card["summary"] = f"{p_obj.get('desc') or p_obj.get('cat') or 'Hóa đơn'}: {int(float(p_obj.get('amt') or 0)):,}đ"
                elif k_name == "health_ocr":
                    card["health_preview"] = p_obj.get("health_preview") or p_obj
                elif k_name == "schedule_ocr":
                    card["schedule_preview"] = p_obj.get("schedule_preview") or p_obj
                elif k_name == "bulk_batch":
                    card["items"] = p_obj.get("items") or []
                    card["summary"] = p_obj.get("summary") or ""
                elif k_name == "retry_ai":
                    card["summary"] = str(p_obj.get("prompt") or p_obj.get("text") or "")[:160]
                active_pending_cards.append(card)
        except Exception:
            pass

        return {
            "messages": items,
            "active_pending_cards": active_pending_cards,
            "unified_session": prefs["unified_session"],
            "persona_mode": prefs["persona_mode"],
        }
    finally:
        conn.close()


@app.delete("/api/ai/chat/history")
def clear_web_ai_chat_history():
    chat_ids = _get_unified_chat_ids()
    conn = get_db_connection()
    try:
        placeholders = ",".join("?" for _ in chat_ids)
        conn.execute(f"DELETE FROM telegram_chat_history WHERE chat_id IN ({placeholders})", tuple(chat_ids))
        conn.commit()
    finally:
        conn.close()
    try:
        from app.ai.telegram_bot import _CHAT_HISTORY
        for cid in chat_ids:
            _CHAT_HISTORY.pop(cid, None)
    except Exception:
        pass
    return {"status": "cleared"}


@app.post("/api/ai/chat")
async def post_web_ai_chat(payload: WebAiChatRequest):
    text = (payload.message or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Message cannot be empty")
    if len(text) > 4000:
        raise HTTPException(status_code=400, detail="Message is too long")

    from app.ai.places_search import is_place_search_query, search_and_format_places_for_telegram
    from app.ai.telegram_bot import _handle_ai_message, _append_chat_history, _LAST_UNDO_BY_CHAT, _LAST_INTERACTION_META

    prefs = await asyncio.to_thread(_get_ai_session_prefs)

    if is_place_search_query(text):
        reply = await search_and_format_places_for_telegram(text)
        await asyncio.to_thread(_append_chat_history, WEB_AI_CHAT_ID, text, reply)
        return {
            "reply": reply,
            "mutated": False,
            "can_undo": False,
            "created_expenses": [],
            "created_todos": [],
            "unified_session": prefs["unified_session"],
            "persona_mode": prefs["persona_mode"],
        }

    reply, mutated, created_expenses, created_todos = await _handle_ai_message(WEB_AI_CHAT_ID, text)
    meta = _LAST_INTERACTION_META.get(WEB_AI_CHAT_ID) or {}
    if mutated:
        cache_invalidate("stats:")
        sync_manager.broadcast({
            "event": "data_changed",
            "tab": "all",
            "action": "ai_chat",
            "timestamp": datetime.datetime.now().isoformat(),
        })
    return {
        "reply": reply,
        "mutated": bool(mutated),
        "can_undo": bool(_LAST_UNDO_BY_CHAT.get(WEB_AI_CHAT_ID)),
        "created_expenses": created_expenses or [],
        "created_todos": created_todos or [],
        "pending_confirm_token": meta.get("pending_confirm_token") or "",
        "confirm_summaries": meta.get("confirm_summaries") or [],
        "pending_choice_token": meta.get("pending_choice_token") or "",
        "choices": meta.get("choices") or [],
        "pending_retry_token": meta.get("pending_retry_token") or "",
        "unified_session": prefs["unified_session"],
        "persona_mode": prefs["persona_mode"],
    }


@app.post("/api/ai/chat/stream")
async def post_web_ai_chat_stream(payload: WebAiChatRequest):
    text = (payload.message or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Message cannot be empty")
    if len(text) > 4000:
        raise HTTPException(status_code=400, detail="Message is too long")

    from app.ai.places_search import is_place_search_query, search_and_format_places_for_telegram
    from app.ai import telegram_bot as _tb

    prefs = await asyncio.to_thread(_get_ai_session_prefs)

    async def _sse_generator():
        try:
            if is_place_search_query(text):
                yield f"data: {json.dumps({'type': 'status', 'text': 'Đang tìm địa điểm...'}, ensure_ascii=False)}\n\n"
                reply = await search_and_format_places_for_telegram(text)
                await asyncio.to_thread(_tb._append_chat_history, WEB_AI_CHAT_ID, text, reply)
                yield f"data: {json.dumps({'type': 'delta', 'text': reply}, ensure_ascii=False)}\n\n"
                done_ev = {
                    "type": "done",
                    "reply": reply,
                    "mutated": False,
                    "can_undo": False,
                    "created_expenses": [],
                    "created_todos": [],
                    "unified_session": prefs["unified_session"],
                    "persona_mode": prefs["persona_mode"],
                }
                yield f"data: {json.dumps(done_ev, ensure_ascii=False)}\n\n"
                return

            stream_fn = getattr(_tb, "handle_ai_message_stream", None)
            if callable(stream_fn):
                async for ev in stream_fn(WEB_AI_CHAT_ID, text):
                    if not isinstance(ev, dict):
                        continue
                    if ev.get("type") == "done":
                        mut = bool(ev.get("mutated"))
                        if mut:
                            cache_invalidate("stats:")
                            sync_manager.broadcast({
                                "event": "data_changed",
                                "tab": "all",
                                "action": "ai_chat",
                                "timestamp": datetime.datetime.now().isoformat(),
                            })
                        meta = _tb._LAST_INTERACTION_META.get(WEB_AI_CHAT_ID) or {}
                        ev.setdefault("can_undo", bool(_tb._LAST_UNDO_BY_CHAT.get(WEB_AI_CHAT_ID)))
                        ev.setdefault("pending_confirm_token", meta.get("pending_confirm_token") or "")
                        ev.setdefault("confirm_summaries", meta.get("confirm_summaries") or [])
                        ev.setdefault("pending_choice_token", meta.get("pending_choice_token") or "")
                        ev.setdefault("choices", meta.get("choices") or [])
                        ev.setdefault("pending_retry_token", meta.get("pending_retry_token") or "")
                        ev.setdefault("unified_session", prefs["unified_session"])
                        ev.setdefault("persona_mode", prefs["persona_mode"])
                    yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
                return

            # Graceful fallback when streaming generator is unavailable
            yield f"data: {json.dumps({'type': 'status', 'text': 'Đang suy nghĩ...'}, ensure_ascii=False)}\n\n"
            reply, mutated, created_expenses, created_todos = await _tb._handle_ai_message(WEB_AI_CHAT_ID, text)
            meta = _tb._LAST_INTERACTION_META.get(WEB_AI_CHAT_ID) or {}
            if mutated:
                cache_invalidate("stats:")
                sync_manager.broadcast({
                    "event": "data_changed",
                    "tab": "all",
                    "action": "ai_chat",
                    "timestamp": datetime.datetime.now().isoformat(),
                })
            yield f"data: {json.dumps({'type': 'delta', 'text': reply}, ensure_ascii=False)}\n\n"
            done_ev = {
                "type": "done",
                "reply": reply,
                "mutated": bool(mutated),
                "can_undo": bool(_tb._LAST_UNDO_BY_CHAT.get(WEB_AI_CHAT_ID)),
                "created_expenses": created_expenses or [],
                "created_todos": created_todos or [],
                "pending_confirm_token": meta.get("pending_confirm_token") or "",
                "confirm_summaries": meta.get("confirm_summaries") or [],
                "pending_choice_token": meta.get("pending_choice_token") or "",
                "choices": meta.get("choices") or [],
                "pending_retry_token": meta.get("pending_retry_token") or "",
                "unified_session": prefs["unified_session"],
                "persona_mode": prefs["persona_mode"],
            }
            yield f"data: {json.dumps(done_ev, ensure_ascii=False)}\n\n"
        except Exception as exc:
            logger.exception(f"[WebAiStream] Error: {exc}")
            yield f"data: {json.dumps({'type': 'done', 'error': str(exc), 'reply': f'Lỗi xử lý AI: {exc}', 'mutated': False}, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        _sse_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/ai/memories")
def get_ai_memories():
    conn = get_db_connection()
    try:
        facts, reviews, rules, aliases, notes = [], [], [], [], []
        try:
            facts = [dict(r) for r in conn.execute(
                "SELECT id, fact_key, category, fact_value, confidence, source, updated_at FROM user_profile_facts ORDER BY updated_at DESC, id DESC"
            ).fetchall()]
        except Exception:
            pass
        try:
            reviews = [dict(r) for r in conn.execute(
                "SELECT id, period_type, period_key, summary_text, metrics_json, created_at FROM ai_reviews ORDER BY created_at DESC, id DESC LIMIT 20"
            ).fetchall()]
        except Exception:
            pass
        try:
            rules = [dict(r) for r in conn.execute(
                "SELECT id, pattern, category, hit_count, updated_at FROM category_rules ORDER BY hit_count DESC, updated_at DESC LIMIT 100"
            ).fetchall()]
        except Exception:
            pass
        try:
            aliases = [dict(r) for r in conn.execute(
                "SELECT id, alias, canonical_name, entity_type, notes, updated_at FROM entity_aliases ORDER BY alias ASC"
            ).fetchall()]
        except Exception:
            pass
        try:
            notes = [dict(r) for r in conn.execute(
                "SELECT id, title, content, category, updated_at FROM notes WHERE category = 'AI Memory' OR title LIKE 'AI Memory%' ORDER BY updated_at DESC LIMIT 20"
            ).fetchall()]
        except Exception:
            pass
        return {"facts": facts, "reviews": reviews, "rules": rules, "aliases": aliases, "notes": notes}
    finally:
        conn.close()


@app.post("/api/ai/memories")
def create_ai_memory_fact(payload: AiMemoryFactPayload):
    val = (payload.fact_value or "").strip()
    if not val:
        raise HTTPException(status_code=400, detail="fact_value is required")
    cat = (payload.category or "general").strip() or "general"
    fkey = (payload.fact_key or "").strip() or f"fact_{uuid.uuid4().hex[:10]}"
    try:
        conf = max(0.0, min(1.0, float(payload.confidence if payload.confidence is not None else 0.95)))
    except Exception:
        conf = 0.95

    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute(
            """
            INSERT INTO user_profile_facts (fact_key, category, fact_value, confidence, source, updated_at)
            VALUES (?, ?, ?, ?, 'manual', CURRENT_TIMESTAMP)
            ON CONFLICT(fact_key) DO UPDATE SET
                category = excluded.category,
                fact_value = excluded.fact_value,
                confidence = excluded.confidence,
                source = 'manual',
                updated_at = CURRENT_TIMESTAMP
            """,
            (fkey, cat, val, conf),
        )
        conn.commit()
        row = c.execute(
            "SELECT id, fact_key, category, fact_value, confidence, source, updated_at FROM user_profile_facts WHERE fact_key = ?",
            (fkey,),
        ).fetchone()
        return {"status": "ok", "fact": dict(row) if row else None}
    finally:
        conn.close()


@app.put("/api/ai/memories/{fact_id}")
def update_ai_memory_fact(fact_id: int, payload: AiMemoryFactUpdatePayload):
    conn = get_db_connection()
    try:
        c = conn.cursor()
        existing = c.execute("SELECT * FROM user_profile_facts WHERE id = ?", (fact_id,)).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Memory fact not found")
        new_val = payload.fact_value.strip() if payload.fact_value is not None else existing["fact_value"]
        if not new_val:
            raise HTTPException(status_code=400, detail="fact_value cannot be empty")
        new_cat = (payload.category.strip() or "general") if payload.category is not None else existing["category"]
        new_conf = (
            max(0.0, min(1.0, float(payload.confidence)))
            if payload.confidence is not None
            else float(existing["confidence"] or 0.9)
        )
        c.execute(
            "UPDATE user_profile_facts SET category = ?, fact_value = ?, confidence = ?, source = 'manual', updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (new_cat, new_val, new_conf, fact_id),
        )
        conn.commit()
        row = c.execute(
            "SELECT id, fact_key, category, fact_value, confidence, source, updated_at FROM user_profile_facts WHERE id = ?",
            (fact_id,),
        ).fetchone()
        return {"status": "ok", "fact": dict(row)}
    finally:
        conn.close()


@app.delete("/api/ai/memories/{fact_id}")
def delete_ai_memory_fact(fact_id: int, clear_notes: bool = False):
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("DELETE FROM user_profile_facts WHERE id = ?", (fact_id,))
        deleted_facts = int(c.rowcount or 0)
        deleted_notes = 0
        if clear_notes:
            c.execute("DELETE FROM notes WHERE category = 'AI Memory' OR title LIKE 'AI Memory%'")
            deleted_notes = int(c.rowcount or 0)
        if deleted_facts == 0 and not clear_notes:
            raise HTTPException(status_code=404, detail="Memory fact not found")
        conn.commit()
        return {"status": "ok", "deleted": deleted_facts, "deleted_notes": deleted_notes}
    finally:
        conn.close()


@app.post("/api/ai/aliases")
def upsert_ai_alias(payload: AiAliasPayload):
    alias = (payload.alias or "").strip()
    canonical = (payload.canonical_name or "").strip()
    if not alias or not canonical:
        raise HTTPException(status_code=400, detail="alias and canonical_name are required")
    etype = (payload.entity_type or "person").strip() or "person"
    notes = (payload.notes or "").strip()

    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute(
            """
            INSERT INTO entity_aliases (alias, canonical_name, entity_type, notes, updated_at)
            VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(alias) DO UPDATE SET
                canonical_name = excluded.canonical_name,
                entity_type = excluded.entity_type,
                notes = excluded.notes,
                updated_at = CURRENT_TIMESTAMP
            """,
            (alias, canonical, etype, notes),
        )
        conn.commit()
        row = c.execute(
            "SELECT id, alias, canonical_name, entity_type, notes, updated_at FROM entity_aliases WHERE alias = ?",
            (alias,),
        ).fetchone()
        return {"status": "ok", "alias": dict(row) if row else None}
    finally:
        conn.close()


@app.delete("/api/ai/aliases/{alias_id}")
def delete_ai_alias(alias_id: int):
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("DELETE FROM entity_aliases WHERE id = ?", (alias_id,))
        if int(c.rowcount or 0) == 0:
            raise HTTPException(status_code=404, detail="Alias not found")
        conn.commit()
        return {"status": "ok"}
    finally:
        conn.close()


@app.get("/api/ai/persona")
def get_ai_persona():
    return _get_ai_session_prefs()


@app.put("/api/ai/persona")
def update_ai_persona(payload: AiPersonaPayload):
    updates: List[Tuple[str, str]] = []
    if payload.persona_mode is not None:
        mode = payload.persona_mode.strip().lower()
        if mode not in _VALID_PERSONA_MODES:
            raise HTTPException(status_code=400, detail="persona_mode must be warm, concise, or strict_coach")
        updates.append(("ai_persona_mode", mode))
    if payload.unified_session is not None:
        updates.append(("ai_unified_session", "1" if payload.unified_session else "0"))

    if updates:
        conn = get_db_connection()
        try:
            for k, v in updates:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (k, v),
                )
            conn.commit()
        finally:
            conn.close()
        from app.config import invalidate_setting_cache
        invalidate_setting_cache()

    return {"status": "ok", **_get_ai_session_prefs()}


@app.get("/api/ai/usage")
def get_ai_usage_stats():
    start_vn_utc = (
        datetime.datetime.combine(get_vn_today(), datetime.time.min, tzinfo=VN_TZ)
        .astimezone(datetime.timezone.utc)
        .strftime("%Y-%m-%d %H:%M:%S")
    )
    conn = get_db_connection()
    try:
        budget_tokens = 0
        try:
            row_b = conn.execute("SELECT value FROM settings WHERE key = 'ai_daily_token_budget'").fetchone()
            if row_b and row_b["value"] is not None:
                budget_tokens = max(0, int(str(row_b["value"]).strip() or 0))
        except Exception:
            budget_tokens = 0

        agg = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "calls_today": 0, "avg_latency_ms": 0.0, "fallback_rate": 0.0}
        by_feature: List[Dict[str, Any]] = []
        recent_logs: List[Dict[str, Any]] = []
        try:
            row_agg = conn.execute(
                """
                SELECT
                    COALESCE(SUM(input_tokens), 0) AS in_tok,
                    COALESCE(SUM(output_tokens), 0) AS out_tok,
                    COUNT(*) AS cnt,
                    COALESCE(AVG(latency_ms), 0) AS avg_lat,
                    COALESCE(SUM(fallback_used), 0) AS fb_cnt
                FROM ai_usage_logs
                WHERE created_at >= ?
                """,
                (start_vn_utc,),
            ).fetchone()
            if row_agg:
                in_tok = int(row_agg["in_tok"] or 0)
                out_tok = int(row_agg["out_tok"] or 0)
                cnt = int(row_agg["cnt"] or 0)
                fb_cnt = int(row_agg["fb_cnt"] or 0)
                agg = {
                    "input_tokens": in_tok,
                    "output_tokens": out_tok,
                    "total_tokens": in_tok + out_tok,
                    "calls_today": cnt,
                    "avg_latency_ms": round(float(row_agg["avg_lat"] or 0), 1),
                    "fallback_rate": round((fb_cnt / cnt) if cnt > 0 else 0.0, 4),
                }

            f_rows = conn.execute(
                """
                SELECT
                    feature,
                    COUNT(*) AS calls,
                    COALESCE(SUM(input_tokens), 0) AS input_tokens,
                    COALESCE(SUM(output_tokens), 0) AS output_tokens,
                    COALESCE(SUM(input_tokens + output_tokens), 0) AS total_tokens,
                    COALESCE(AVG(latency_ms), 0) AS avg_latency_ms
                FROM ai_usage_logs
                WHERE created_at >= ?
                GROUP BY feature
                ORDER BY total_tokens DESC
                """,
                (start_vn_utc,),
            ).fetchall()
            by_feature = [
                {
                    "feature": str(r["feature"] or ""),
                    "calls": int(r["calls"] or 0),
                    "input_tokens": int(r["input_tokens"] or 0),
                    "output_tokens": int(r["output_tokens"] or 0),
                    "total_tokens": int(r["total_tokens"] or 0),
                    "avg_latency_ms": round(float(r["avg_latency_ms"] or 0), 1),
                }
                for r in f_rows
            ]

            r_logs = conn.execute(
                "SELECT id, feature, model, input_tokens, output_tokens, cost_usd, latency_ms, success, error_text, fallback_used, created_at "
                "FROM ai_usage_logs ORDER BY id DESC LIMIT 20"
            ).fetchall()
            recent_logs = [dict(r) for r in r_logs]
        except Exception:
            pass

        return {
            **agg,
            "budget_tokens": budget_tokens,
            "budget_exceeded": bool(budget_tokens > 0 and agg["total_tokens"] >= budget_tokens),
            "by_feature": by_feature,
            "recent_logs": recent_logs,
        }
    finally:
        conn.close()


@app.put("/api/ai/usage/budget")
def update_ai_usage_budget(payload: AiUsageBudgetPayload):
    budget = int(payload.budget_tokens)
    if budget < 0:
        raise HTTPException(status_code=400, detail="budget_tokens must be >= 0")
    conn = get_db_connection()
    try:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES ('ai_daily_token_budget', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (str(budget),),
        )
        conn.commit()
    finally:
        conn.close()
    from app.config import invalidate_setting_cache
    invalidate_setting_cache()
    return {"status": "ok", "budget_tokens": budget}


@app.post("/api/ai/chat/voice")
async def post_web_ai_chat_voice(
    file: Optional[UploadFile] = File(None),
    transcript: str = Form(""),
):
    text = (transcript or "").strip()
    if file is not None:
        audio_bytes = await _read_upload_bounded(file, 15 * 1024 * 1024, "Audio file exceeds 15MB limit")
        if not audio_bytes and not text:
            raise HTTPException(status_code=400, detail="Empty audio upload")
        if audio_bytes and not text:
            from app.ai import voice_stt as _vstt
            transcribe_fn = getattr(_vstt, "transcribe_audio_bytes", None)
            if callable(transcribe_fn):
                res_tr = transcribe_fn(audio_bytes, file.filename or "voice.webm", file.content_type or "audio/webm")
                if asyncio.iscoroutine(res_tr):
                    res_tr = await res_tr
                if isinstance(res_tr, tuple):
                    text, err_msg = str(res_tr[0] or "").strip(), str(res_tr[1] or "").strip()
                    if err_msg and not text:
                        raise HTTPException(status_code=400, detail=err_msg)
                else:
                    text = str(res_tr or "").strip()
            else:
                raise HTTPException(status_code=501, detail="Voice STT byte transcription is unavailable")

    if not text:
        raise HTTPException(status_code=400, detail="Transcript or audio file is required")
    if len(text) > 4000:
        raise HTTPException(status_code=400, detail="Transcript is too long")

    from app.ai.telegram_bot import _handle_ai_message, _LAST_UNDO_BY_CHAT, _LAST_INTERACTION_META

    prefs = await asyncio.to_thread(_get_ai_session_prefs)
    reply, mutated, created_expenses, created_todos = await _handle_ai_message(WEB_AI_CHAT_ID, text)
    meta = _LAST_INTERACTION_META.get(WEB_AI_CHAT_ID) or {}
    if mutated:
        cache_invalidate("stats:")
        sync_manager.broadcast({
            "event": "data_changed",
            "tab": "all",
            "action": "ai_chat_voice",
            "timestamp": datetime.datetime.now().isoformat(),
        })
    return {
        "transcript": text,
        "reply": reply,
        "mutated": bool(mutated),
        "can_undo": bool(_LAST_UNDO_BY_CHAT.get(WEB_AI_CHAT_ID)),
        "created_expenses": created_expenses or [],
        "created_todos": created_todos or [],
        "pending_confirm_token": meta.get("pending_confirm_token") or "",
        "confirm_summaries": meta.get("confirm_summaries") or [],
        "pending_choice_token": meta.get("pending_choice_token") or "",
        "choices": meta.get("choices") or [],
        "pending_retry_token": meta.get("pending_retry_token") or "",
        "unified_session": prefs["unified_session"],
        "persona_mode": prefs["persona_mode"],
    }


@app.get("/api/reminders/due")
def get_due_web_reminders():
    now_tst = int(time.time())
    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT id, content, remind_at_tst, remind_time_str, created_at FROM telegram_reminders "
            "WHERE chat_id = ? AND status = 'pending' AND remind_at_tst <= ? "
            "ORDER BY remind_at_tst ASC LIMIT 20",
            (WEB_AI_CHAT_ID, now_tst),
        ).fetchall()
        return {"items": [dict(r) for r in rows]}
    finally:
        conn.close()


@app.post("/api/reminders/{rem_id}/ack")
def ack_web_reminder(rem_id: int):
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute(
            "UPDATE telegram_reminders SET status = 'sent' WHERE id = ? AND chat_id = ?",
            (rem_id, WEB_AI_CHAT_ID),
        )
        if int(c.rowcount or 0) == 0:
            raise HTTPException(status_code=404, detail="Reminder not found")
        conn.commit()
        return {"status": "ok", "id": rem_id}
    finally:
        conn.close()


@app.post("/api/ai/action")
async def post_web_ai_action(payload: Dict[str, Any]):
    from app.ai.telegram_bot import (
        _PENDING_CONFIRM_OPS,
        _PENDING_DISAMBIG,
        _PENDING_OCR_TX,
        _LAST_UNDO_BY_CHAT,
        _PENDING_UNDO,
        _pop_pending_action_db,
        _save_pending_action_db,
        VALID_FINANCE_CATEGORIES,
    )
    from app.ai.telegram_actions import _execute_bot_actions

    kind = str(payload.get("kind") or "").strip().lower()
    tok = str(payload.get("token") or "").strip()
    if not tok and kind not in ("adjustbal", "dismissrefund", "dismiss_card"):
        raise HTTPException(status_code=400, detail="Missing action token")

    mutated = False
    reply = ""
    extra_resp: Dict[str, Any] = {}
    if kind in ("confirmop", "cancelop"):
        cf = _PENDING_CONFIRM_OPS.pop(tok, None) or await asyncio.to_thread(_pop_pending_action_db, tok, "confirm_ops")
        if kind == "cancelop":
            return {"ok": True, "mutated": False, "reply": "❌ Đã hủy thao tác xóa."}
        if not cf:
            return {"ok": False, "mutated": False, "reply": "Phiên xác nhận đã hết hạn."}
        u_ops: List[Dict[str, Any]] = []
        mutated, notes = await asyncio.to_thread(
            lambda: _execute_bot_actions(cf.get("actions") or [], undo_ops_out=u_ops, chat_id=WEB_AI_CHAT_ID, confirm_destructive=False)
        )
        if u_ops:
            import secrets as _sec_w
            ut = _sec_w.token_hex(5)
            _LAST_UNDO_BY_CHAT[WEB_AI_CHAT_ID] = ut
            bounded_set(_PENDING_UNDO, ut, u_ops, max_items=64)
            await asyncio.to_thread(_save_pending_action_db, ut, "undo_ops", WEB_AI_CHAT_ID, {"ops": u_ops}, 1800.0)
        reply = "✅ Đã xác nhận & thực hiện:\n• " + "\n• ".join(notes) if notes else "✅ Đã thực hiện."
    elif kind == "disambig":
        chosen_id = str(payload.get("choice_id") or "").strip()
        ch = _PENDING_DISAMBIG.pop(tok, None) or await asyncio.to_thread(_pop_pending_action_db, tok, "disambig")
        if not ch:
            return {"ok": False, "mutated": False, "reply": "Phiên chọn đã hết hạn."}
        act = dict(ch.get("action") or {})
        id_field = str(ch.get("id_field") or "id")
        act[id_field] = int(chosen_id) if chosen_id.lstrip("-").isdigit() else chosen_id
        act["_disambiguated"] = True
        u_ops: List[Dict[str, Any]] = []
        c_queue: List[Dict[str, Any]] = []
        mutated, notes = await asyncio.to_thread(
            lambda: _execute_bot_actions(
                [act],
                undo_ops_out=u_ops,
                chat_id=WEB_AI_CHAT_ID,
                confirm_queue_out=c_queue,
                confirm_destructive=True,
            )
        )
        if u_ops:
            import secrets as _sec_wd
            ut = _sec_wd.token_hex(5)
            _LAST_UNDO_BY_CHAT[WEB_AI_CHAT_ID] = ut
            bounded_set(_PENDING_UNDO, ut, u_ops, max_items=64)
            await asyncio.to_thread(_save_pending_action_db, ut, "undo_ops", WEB_AI_CHAT_ID, {"ops": u_ops}, 1800.0)
        if c_queue:
            import secrets as _sec_cf
            cftok = _sec_cf.token_hex(5)
            cf_payload = {
                "actions": [q["action"] for q in c_queue],
                "summaries": [q["summary"] for q in c_queue],
            }
            bounded_set(_PENDING_CONFIRM_OPS, cftok, cf_payload, max_items=64)
            await asyncio.to_thread(_save_pending_action_db, cftok, "confirm_ops", WEB_AI_CHAT_ID, cf_payload, 900.0)
            extra_resp["pending_confirm_token"] = cftok
            extra_resp["confirm_summaries"] = cf_payload["summaries"]
            notes.append("⚠️ Xác nhận thao tác xóa trước khi thực hiện:\n• " + "\n• ".join(cf_payload["summaries"]))
        reply = "\n".join(notes) or "✅ Đã thực hiện."
    elif kind in ("ocrsave", "ocrsplit", "ocrcancel"):
        item = _PENDING_OCR_TX.pop(tok, None) or await asyncio.to_thread(_pop_pending_action_db, tok, "ocr_tx")
        if kind == "ocrcancel":
            return {"ok": True, "mutated": False, "reply": "❌ Đã bỏ qua ảnh hóa đơn."}
        if not item:
            return {"ok": False, "mutated": False, "reply": "Phiên hóa đơn đã hết hạn."}
        date_iso = item["date_iso"]
        created_vn = f"{date_iso} {get_vn_now().strftime('%H:%M:%S')}"
        sub_items = item.get("items") or []
        def _save_ocr():
            conn = get_db_connection()
            try:
                c = conn.cursor()
                out_lines = []
                if kind == "ocrsplit" and len(sub_items) >= 2:
                    for si in sub_items:
                        sa = float(si.get("amount") or 0)
                        if sa <= 0:
                            continue
                        sc = str(si.get("category") or item["cat"]).strip()
                        if sc not in VALID_FINANCE_CATEGORIES:
                            sc = item["cat"]
                        sd = str(si.get("description") or item["desc"]).strip()
                        c.execute(
                            "INSERT INTO transactions (date, month, week, type, amount, category, description, raw_description, ai_confidence, is_manual_category, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0.9, 1, ?, CURRENT_TIMESTAMP)",
                            (date_iso, item["month_iso"], item["week_iso"], item["tx_type"], sa, sc, sd, f"[WebOCR-Split] {sd}", created_vn),
                        )
                        out_lines.append(f"• {sd}: {int(sa):,} VND ({sc})")
                else:
                    c.execute(
                        "INSERT INTO transactions (date, month, week, type, amount, category, description, raw_description, ai_confidence, is_manual_category, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0.9, 0, ?, CURRENT_TIMESTAMP)",
                        (date_iso, item["month_iso"], item["week_iso"], item["tx_type"], item["amt"], item["cat"], item["desc"], f"[WebOCR] {item['desc']}", created_vn),
                    )
                    out_lines.append(f"• {item['desc']}: {int(item['amt']):,} VND ({item['cat']}, {date_iso})")
                conn.commit()
                return out_lines
            finally:
                conn.close()
        saved_lines = await asyncio.to_thread(_save_ocr)
        mutated = True
        reply = "✅ Đã lưu giao dịch OCR:\n" + "\n".join(saved_lines)
    elif kind == "adjustbal":
        def _do_adjust_bal():
            conn = get_db_connection()
            try:
                from app.ai.ai_tools import detect_balance_drift_and_refund_pairs
                raw_diff = payload.get("diff")
                if raw_diff is None and tok and tok.lstrip("+-").isdigit():
                    diff_val = float(tok)
                elif raw_diff is not None:
                    diff_val = float(raw_diff)
                else:
                    audit = detect_balance_drift_and_refund_pairs(conn).get("balance_audit") or {}
                    diff_val = float(audit.get("diff") or 0)
                if abs(diff_val) < 1:
                    return False, "✅ Số dư hiện đã khớp, không cần điều chỉnh."
                tx_type = "income" if diff_val > 0 else "expense"
                amt = abs(round(diff_val))
                today_vn = get_vn_today()
                d_iso, m_iso, w_iso = parse_vietnamese_date(today_vn.isoformat())
                desc = str(payload.get("note") or "Điều chỉnh cân bằng số dư SePay").strip()
                conn.execute(
                    """
                    INSERT INTO transactions (
                        date, month, week, type, amount, category, description, raw_description,
                        ai_confidence, is_manual_category, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, 'Other', ?, '[WebAdjustBal]', 1.0, 1, ?, CURRENT_TIMESTAMP)
                    """,
                    (d_iso, m_iso, w_iso, tx_type, amt, desc, f"{d_iso} {get_vn_now().strftime('%H:%M:%S')}"),
                )
                conn.commit()
                sign = "+" if diff_val > 0 else "-"
                return True, f"⚖️ Đã tạo bút toán điều chỉnh số dư: {sign}{int(amt):,} VND."
            finally:
                conn.close()

        mutated, reply = await asyncio.to_thread(_do_adjust_bal)
    elif kind == "dismissrefund":
        inc_id = payload.get("income_id")
        exp_id = payload.get("expense_id")
        if (inc_id is None or exp_id is None) and ":" in tok:
            p_a, p_b = tok.split(":", 1)
            if p_a.isdigit() and p_b.isdigit():
                inc_id, exp_id = int(p_a), int(p_b)
        if inc_id is None or exp_id is None:
            raise HTTPException(status_code=400, detail="Missing income_id and expense_id")

        def _do_dismiss_refund():
            conn = get_db_connection()
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO dismissed_refund_pairs (income_id, expense_id) VALUES (?, ?)",
                    (int(inc_id), int(exp_id)),
                )
                conn.commit()
            finally:
                conn.close()

        await asyncio.to_thread(_do_dismiss_refund)
        mutated = False
        reply = "✅ Đã bỏ qua gợi ý cặp hoàn tiền này."
    elif kind == "save_health_ocr":
        item = await asyncio.to_thread(_pop_pending_action_db, tok, "health_ocr")
        if not item:
            return {"ok": False, "mutated": False, "reply": "Phiên dữ liệu sức khỏe đã hết hạn."}
        hp = item.get("health_preview") if isinstance(item.get("health_preview"), dict) else item
        act = {
            "type": "log_health",
            "date": str(hp.get("date") or get_vn_today().isoformat()),
            "steps": hp.get("steps"),
            "sleep_minutes": hp.get("sleep_minutes"),
            "bed_time": hp.get("bed_time"),
            "wake_time": hp.get("wake_time"),
            "resting_hr": hp.get("resting_hr"),
            "avg_hr": hp.get("avg_hr"),
            "active_calories": hp.get("active_calories"),
            "distance_km": hp.get("distance_km"),
            "workout_minutes": hp.get("workout_minutes"),
            "water_ml": hp.get("water_ml"),
            "note": hp.get("note") or hp.get("summary") or "",
        }
        u_ops = []
        mutated, notes = await asyncio.to_thread(
            lambda: _execute_bot_actions([act], undo_ops_out=u_ops, chat_id=WEB_AI_CHAT_ID, confirm_destructive=False)
        )
        if not mutated and hp.get("note"):
            def _save_health_note():
                cn = get_db_connection()
                try:
                    cn.execute(
                        "INSERT INTO daily_activity_logs (date, time, content, source) VALUES (?, ?, ?, 'health_ocr')",
                        (get_vn_today().isoformat(), get_vn_now().strftime("%H:%M"), str(hp.get("note"))[:500]),
                    )
                    cn.commit()
                finally:
                    cn.close()
            await asyncio.to_thread(_save_health_note)
            mutated = True
            notes = [f"Đã lưu ghi chú sức khỏe: {hp.get('note')}"]
        if u_ops:
            import secrets as _sec_ho
            ut = _sec_ho.token_hex(5)
            _LAST_UNDO_BY_CHAT[WEB_AI_CHAT_ID] = ut
            bounded_set(_PENDING_UNDO, ut, u_ops, max_items=64)
            await asyncio.to_thread(_save_pending_action_db, ut, "undo_ops", WEB_AI_CHAT_ID, {"ops": u_ops}, 1800.0)
        reply = "\n".join(notes) if notes else "✅ Đã lưu thông tin sức khỏe."
    elif kind == "save_schedule_ocr":
        item = await asyncio.to_thread(_pop_pending_action_db, tok, "schedule_ocr")
        if not item:
            return {"ok": False, "mutated": False, "reply": "Phiên lịch trình đã hết hạn."}
        sp = item.get("schedule_preview") if isinstance(item.get("schedule_preview"), dict) else item
        events = sp.get("events") if isinstance(sp.get("events"), list) else ([sp] if sp.get("title") else [])
        actions_list = [
            {
                "type": "add_calendar_event",
                "title": str(ev.get("title") or "Sự kiện"),
                "date": str(ev.get("date") or get_vn_today().isoformat()),
                "start_time": str(ev.get("start_time") or ""),
                "end_time": str(ev.get("end_time") or ""),
                "location": str(ev.get("location") or ""),
                "description": str(ev.get("description") or ""),
                "all_day": bool(ev.get("all_day")),
            }
            for ev in events if isinstance(ev, dict) and str(ev.get("title") or "").strip()
        ]
        u_ops = []
        mutated, notes = await asyncio.to_thread(
            lambda: _execute_bot_actions(actions_list, undo_ops_out=u_ops, chat_id=WEB_AI_CHAT_ID, confirm_destructive=False)
        )
        if u_ops:
            import secrets as _sec_so
            ut = _sec_so.token_hex(5)
            _LAST_UNDO_BY_CHAT[WEB_AI_CHAT_ID] = ut
            bounded_set(_PENDING_UNDO, ut, u_ops, max_items=64)
            await asyncio.to_thread(_save_pending_action_db, ut, "undo_ops", WEB_AI_CHAT_ID, {"ops": u_ops}, 1800.0)
        reply = "\n".join(notes) if notes else "✅ Đã lưu vào Lịch."
    elif kind == "confirm_batch":
        item = await asyncio.to_thread(_pop_pending_action_db, tok, "bulk_batch")
        if not item:
            return {"ok": False, "mutated": False, "reply": "Phiên nhập hàng loạt đã hết hạn."}
        all_items = item.get("items") or []
        sel_idx = payload.get("selected_indices")
        if isinstance(sel_idx, list):
            chosen = [all_items[i] for i in sel_idx if isinstance(i, int) and 0 <= i < len(all_items)]
        else:
            chosen = list(all_items)
        if not chosen:
            return {"ok": True, "mutated": False, "reply": "Không có mục nào được chọn."}
        u_ops: List[Dict[str, Any]] = []
        actions_list = []
        for it in chosen:
            if not isinstance(it, dict):
                continue
            item_kind = str(it.get("kind") or it.get("type") or "").strip().lower()
            if item_kind in ("exam", "hust_exam") or it.get("course_name"):
                actions_list.append({
                    "type": "add_exam",
                    "course_code": str(it.get("course_code") or "").strip(),
                    "course_name": str(it.get("course_name") or it.get("title") or "Môn thi").strip(),
                    "exam_type": str(it.get("exam_type") or "final").strip(),
                    "date": str(it.get("date") or it.get("due_date") or "").strip(),
                    "start_time": str(it.get("start_time") or "").strip(),
                    "end_time": str(it.get("end_time") or "").strip(),
                    "location": str(it.get("location") or "").strip(),
                    "topics": str(it.get("topics") or "").strip(),
                    "notes": str(it.get("notes") or "").strip(),
                })
            elif item_kind in ("calendar", "calendar_event", "event", "schedule") or (it.get("start_time") and it.get("title")):
                actions_list.append({
                    "type": "add_calendar_event",
                    "title": str(it.get("title") or "Sự kiện").strip(),
                    "date": str(it.get("date") or it.get("due_date") or get_vn_today().isoformat()).strip(),
                    "start_time": str(it.get("start_time") or "09:00").strip(),
                    "end_time": str(it.get("end_time") or "10:30").strip(),
                    "location": str(it.get("location") or "").strip(),
                    "description": str(it.get("description") or "").strip(),
                })
            else:
                actions_list.append({
                    "type": "add_todo",
                    "title": str(it.get("title") or it.get("name") or "Nhiệm vụ").strip(),
                    "due_date": str(it.get("date") or it.get("due_date") or get_vn_today().isoformat()).strip(),
                    "priority": str(it.get("priority") or "normal").strip(),
                    "category": str(it.get("category") or "Study").strip(),
                })
        mutated, notes = await asyncio.to_thread(
            lambda: _execute_bot_actions(actions_list, undo_ops_out=u_ops, chat_id=WEB_AI_CHAT_ID, confirm_destructive=False)
        )
        if u_ops:
            import secrets as _sec_bb
            ut = _sec_bb.token_hex(5)
            _LAST_UNDO_BY_CHAT[WEB_AI_CHAT_ID] = ut
            bounded_set(_PENDING_UNDO, ut, u_ops, max_items=64)
            await asyncio.to_thread(_save_pending_action_db, ut, "undo_ops", WEB_AI_CHAT_ID, {"ops": u_ops}, 1800.0)
        reply = "✅ Đã lưu các mục đã chọn:\n• " + "\n• ".join(notes) if notes else "✅ Đã lưu các mục đã chọn."
    elif kind == "retry_ai":
        saved = await asyncio.to_thread(_pop_pending_action_db, tok, "retry_ai")
        if not saved:
            return {"ok": False, "mutated": False, "reply": "Phiên thử lại đã hết hạn."}
        prompt_retry = str(saved.get("prompt") or saved.get("text") or "").strip()
        if not prompt_retry:
            return {"ok": False, "mutated": False, "reply": "Không tìm thấy nội dung tin nhắn để thử lại."}
        from app.ai.telegram_bot import _handle_ai_message
        reply, mutated, _, _ = await _handle_ai_message(WEB_AI_CHAT_ID, prompt_retry)
        from app.ai.telegram_bot import _LAST_INTERACTION_META
        meta = _LAST_INTERACTION_META.get(WEB_AI_CHAT_ID) or {}
        if meta.get("pending_retry_token"):
            extra_resp["pending_retry_token"] = meta["pending_retry_token"]
        if meta.get("pending_confirm_token"):
            extra_resp["pending_confirm_token"] = meta["pending_confirm_token"]
            extra_resp["confirm_summaries"] = meta.get("confirm_summaries") or []
    elif kind == "dismiss_card":
        if tok:
            for k_pop in ("confirm_ops", "disambig", "ocr_tx", "health_ocr", "schedule_ocr", "bulk_batch", "retry_ai"):
                if await asyncio.to_thread(_pop_pending_action_db, tok, k_pop):
                    break
        _PENDING_CONFIRM_OPS.pop(tok, None)
        _PENDING_DISAMBIG.pop(tok, None)
        _PENDING_OCR_TX.pop(tok, None)
        mutated = False
        reply = "Đã đóng thẻ."
    else:
        raise HTTPException(status_code=400, detail="Unsupported action kind")

    if mutated:
        cache_invalidate("stats:")
        sync_manager.broadcast({"event": "data_changed", "tab": "all", "action": "ai_action", "timestamp": datetime.datetime.now().isoformat()})
    return {"ok": True, "mutated": bool(mutated), "reply": reply, "can_undo": bool(_LAST_UNDO_BY_CHAT.get(WEB_AI_CHAT_ID)), **extra_resp}


@app.post("/api/ai/chat/upload")
async def post_web_ai_chat_upload(
    file: UploadFile = File(...),
    caption: str = Form(""),
):
    from app.ai import telegram_bot as _tb
    _extract_receipt_from_photo = _tb._extract_receipt_from_photo
    _analyze_general_photo = _tb._analyze_general_photo
    _append_chat_history = _tb._append_chat_history
    _save_pending_action_db = _tb._save_pending_action_db
    _handle_ai_message = _tb._handle_ai_message
    _LAST_UNDO_BY_CHAT = _tb._LAST_UNDO_BY_CHAT
    _PENDING_OCR_TX = _tb._PENDING_OCR_TX
    VALID_FINANCE_CATEGORIES = _tb.VALID_FINANCE_CATEGORIES
    parse_vietnamese_date = _tb.parse_vietnamese_date

    raw = await _read_upload_bounded(file, 10 * 1024 * 1024, "File exceeds 10MB")
    if not raw:
        raise HTTPException(status_code=400, detail="Empty upload")

    fname = (file.filename or "upload").strip()
    ctype = (file.content_type or "").lower()
    ext = (os.path.splitext(fname)[1] or "").lower()
    cap = (caption or "").strip()

    if ctype.startswith("image/") or ext in (".jpg", ".jpeg", ".png", ".webp"):
        mime = ctype if ctype.startswith("image/") else ("image/png" if ext == ".png" else "image/jpeg")
        classify_fn = getattr(_tb, "classify_and_extract_upload", None)
        if callable(classify_fn) and not cap:
            try:
                cls_res = classify_fn(raw, mime, fname, cap)
                if asyncio.iscoroutine(cls_res):
                    cls_res = await cls_res
                if isinstance(cls_res, dict) and cls_res.get("upload_kind") in ("health_ocr", "schedule_ocr", "bulk_batch", "ocr_tx", "general"):
                    ukind = cls_res["upload_kind"]
                    import secrets as _sec_cls
                    pid = _sec_cls.token_hex(6)
                    if ukind == "health_ocr":
                        hp = cls_res.get("health_preview") or {}
                        await asyncio.to_thread(_save_pending_action_db, pid, "health_ocr", WEB_AI_CHAT_ID, {"health_preview": hp}, 3600.0)
                        return {
                            "upload_kind": "health_ocr",
                            "reply": cls_res.get("reply") or "🩺 Nhận diện thông tin sức khỏe từ ảnh.",
                            "mutated": False,
                            "pending_health_token": pid,
                            "health_preview": hp,
                        }
                    if ukind == "schedule_ocr":
                        sp = cls_res.get("schedule_preview") or {}
                        await asyncio.to_thread(_save_pending_action_db, pid, "schedule_ocr", WEB_AI_CHAT_ID, {"schedule_preview": sp}, 3600.0)
                        return {
                            "upload_kind": "schedule_ocr",
                            "reply": cls_res.get("reply") or "📅 Nhận diện lịch trình từ ảnh.",
                            "mutated": False,
                            "pending_schedule_token": pid,
                            "schedule_preview": sp,
                        }
                    if ukind == "bulk_batch" and isinstance(cls_res.get("bulk_items"), list) and len(cls_res["bulk_items"]) >= 2:
                        b_items = cls_res["bulk_items"]
                        await asyncio.to_thread(_save_pending_action_db, pid, "bulk_batch", WEB_AI_CHAT_ID, {"items": b_items, "summary": cls_res.get("reply") or ""}, 3600.0)
                        return {
                            "upload_kind": "bulk_batch",
                            "reply": cls_res.get("reply") or f"📋 Trích xuất được {len(b_items)} mục:",
                            "mutated": False,
                            "pending_batch_token": pid,
                            "bulk_items": b_items,
                        }
                    if ukind == "general":
                        ans = str(cls_res.get("reply") or "")
                        if ans:
                            await asyncio.to_thread(_append_chat_history, WEB_AI_CHAT_ID, f"[Ảnh {fname}]", ans[:1200])
                            return {"upload_kind": "general", "reply": ans, "mutated": False}
            except Exception as cls_ex:
                logger.debug(f"[WebUploadClassify] Fallback to receipt OCR: {cls_ex}")

        if cap:
            ans = await _analyze_general_photo("", cap, img_bytes=raw, img_mime=mime)
            await asyncio.to_thread(_append_chat_history, WEB_AI_CHAT_ID, f"[Ảnh] {cap}", ans[:1200])
            return {"upload_kind": "general", "reply": ans, "mutated": False}
        parsed, err = await _extract_receipt_from_photo("", img_bytes=raw, img_mime=mime)
        if err or not parsed:
            ans = await _analyze_general_photo("", cap, img_bytes=raw, img_mime=mime)
            await asyncio.to_thread(_append_chat_history, WEB_AI_CHAT_ID, f"[Ảnh {fname}]", ans[:1200])
            return {"upload_kind": "general", "reply": ans, "mutated": False}
        amt = float(parsed.get("amount") or 0)
        cat = str(parsed.get("category") or "Other").strip()
        if cat not in VALID_FINANCE_CATEGORIES:
            cat = "Other"
        tx_type = str(parsed.get("tx_type") or VALID_FINANCE_CATEGORIES.get(cat, "expense")).lower()
        if tx_type not in ("expense", "income"):
            tx_type = "expense"
        date_iso, month_iso, week_iso = parse_vietnamese_date(str(parsed.get("date") or get_vn_now().strftime("%Y-%m-%d")))
        desc = str(parsed.get("description") or cat).strip()
        sub_items = parsed.get("items") if isinstance(parsed.get("items"), list) else []
        import secrets as _sec_wu
        pid = _sec_wu.token_hex(6)
        ocr_payload = {
            "date_iso": date_iso, "month_iso": month_iso, "week_iso": week_iso,
            "tx_type": tx_type, "amt": amt, "cat": cat, "desc": desc, "items": sub_items,
        }
        bounded_set(_PENDING_OCR_TX, pid, ocr_payload, max_items=64)
        await asyncio.to_thread(_save_pending_action_db, pid, "ocr_tx", WEB_AI_CHAT_ID, ocr_payload, 3600.0)
        items_line = ""
        if len(sub_items) >= 2:
            items_line = "\n• Tách được:\n" + "\n".join(
                f"  - {it.get('description', 'Mục')}: {int(float(it.get('amount') or 0)):,}đ ({it.get('category', cat)})"
                for it in sub_items[:6]
            )
        reply = f"🧾 Nhận diện hóa đơn:\n• Số tiền: {int(amt):,} VND ({cat})\n• Nội dung: {desc}\n• Ngày: {date_iso}{items_line}"
        return {"upload_kind": "ocr_tx", "reply": reply, "mutated": False, "pending_ocr_token": pid, "ocr_items": sub_items}

    if ext in (".txt", ".md", ".csv", ".pdf"):
        def _extract_upload_doc_text() -> str:
            if ext == ".pdf":
                from pypdf import PdfReader
                reader = PdfReader(io.BytesIO(raw))
                return "\n".join(
                    (reader.pages[i].extract_text() or "")
                    for i in range(min(25, len(reader.pages)))
                ).strip()
            return raw.decode("utf-8", errors="ignore").strip()

        txt = await asyncio.to_thread(_extract_upload_doc_text)
        if not txt:
            return {"reply": "File không có nội dung chữ để đọc.", "mutated": False}
        excerpt = txt[:10000] if len(txt) <= 10000 else (txt[:6500] + "\n...[lược bớt]...\n" + txt[-3200:])

        extract_bulk_fn = getattr(_tb, "_extract_schedule_bulk_from_content", None) or getattr(_tb, "extract_bulk_items_from_doc", None)
        if callable(extract_bulk_fn) and not cap:
            try:
                b_res = extract_bulk_fn(excerpt, fname)
                if asyncio.iscoroutine(b_res):
                    b_res = await b_res
                b_items = b_res.get("items") if isinstance(b_res, dict) else (b_res if isinstance(b_res, list) else [])
                if isinstance(b_items, list) and len(b_items) >= 2:
                    import secrets as _sec_bk
                    pid = _sec_bk.token_hex(6)
                    summary_txt = f"📋 Trích xuất được {len(b_items)} mục từ `{fname}`. Chọn các mục muốn lưu:"
                    await asyncio.to_thread(_save_pending_action_db, pid, "bulk_batch", WEB_AI_CHAT_ID, {"items": b_items, "summary": summary_txt}, 3600.0)
                    return {
                        "upload_kind": "bulk_batch",
                        "reply": summary_txt,
                        "mutated": False,
                        "pending_batch_token": pid,
                        "bulk_items": b_items,
                    }
            except Exception as bk_ex:
                logger.debug(f"[WebUploadBulk] Fallback to AI chat: {bk_ex}")

        prompt_text = f"[Nội dung file {fname}]:\n{excerpt}\n\nYêu cầu: {cap or 'Tóm tắt ngắn gọn và trích xuất lịch thi/hạn chót quan trọng nếu có.'}"
        reply, mutated, created_expenses, created_todos = await _handle_ai_message(WEB_AI_CHAT_ID, prompt_text)
        if mutated:
            cache_invalidate("stats:")
            sync_manager.broadcast({
                "event": "data_changed",
                "tab": "all",
                "action": "ai_chat_upload",
                "timestamp": datetime.datetime.now().isoformat(),
            })
        return {
            "reply": reply,
            "mutated": bool(mutated),
            "can_undo": bool(_LAST_UNDO_BY_CHAT.get(WEB_AI_CHAT_ID)),
            "created_expenses": created_expenses or [],
            "created_todos": created_todos or [],
        }

    raise HTTPException(status_code=400, detail="Chỉ hỗ trợ ảnh (JPG/PNG/WEBP) hoặc file PDF/TXT/CSV")


@app.post("/api/ai/undo")
async def post_web_ai_undo():
    from app.ai.telegram_bot import _LAST_UNDO_BY_CHAT, _PENDING_UNDO, _pop_pending_action_db
    from app.ai.telegram_actions import execute_undo_ops

    tok = _LAST_UNDO_BY_CHAT.pop(WEB_AI_CHAT_ID, None)
    ops = _PENDING_UNDO.pop(tok, None) if tok else None
    if ops is None and tok:
        db_p = await asyncio.to_thread(_pop_pending_action_db, tok, "undo_ops")
        ops = (db_p or {}).get("ops") if isinstance(db_p, dict) else None
    if ops is None and not tok:
        def _pop_latest_undo_from_db():
            conn = get_db_connection()
            try:
                row = conn.execute(
                    "SELECT token, payload_json FROM pending_actions "
                    "WHERE kind = 'undo_ops' AND chat_id = ? AND expires_at > ? "
                    "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                    (WEB_AI_CHAT_ID, time.time()),
                ).fetchone()
                if not row:
                    return None
                conn.execute("DELETE FROM pending_actions WHERE token = ?", (row["token"],))
                conn.commit()
                obj = json.loads(row["payload_json"] or "{}")
                return obj.get("ops") if isinstance(obj, dict) else None
            except Exception:
                return None
            finally:
                conn.close()

        ops = await asyncio.to_thread(_pop_latest_undo_from_db)
    if not ops:
        return {"ok": False, "reply": "Không có thao tác gần đây để hoàn tác."}
    msg = await asyncio.to_thread(execute_undo_ops, ops)
    cache_invalidate("stats:")
    sync_manager.broadcast({
        "event": "data_changed",
        "tab": "all",
        "action": "ai_undo",
        "timestamp": datetime.datetime.now().isoformat(),
    })
    return {"ok": True, "reply": msg}


# ----------------- SETTINGS & CATEGORIES & RULES APIS -----------------

@app.get("/api/categories")
def get_categories():
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT * FROM categories ORDER BY type DESC, name ASC")
        return [dict(r) for r in c.fetchall()]
    finally:
        conn.close()

@app.get("/api/rules")
def get_rules():
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT * FROM user_rules ORDER BY created_at DESC")
        return [dict(r) for r in c.fetchall()]
    finally:
        conn.close()

@app.post("/api/rules")
def add_rule(rule: UserRuleCreate):
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("""
            INSERT INTO user_rules (pattern, category)
            VALUES (?, ?)
            ON CONFLICT(pattern) DO UPDATE SET category = excluded.category
        """, (rule.pattern.lower().strip(), rule.category))
        conn.commit()
    finally:
        conn.close()
    sync_manager.broadcast({"event": "data_changed", "tab": "finance", "action": "add_rule", "timestamp": datetime.datetime.now().isoformat()})
    return {"status": "success"}

@app.delete("/api/rules/{rule_id}")
def delete_rule(rule_id: int):
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("DELETE FROM user_rules WHERE id = ?", (rule_id,))
        conn.commit()
    finally:
        conn.close()
    cache_invalidate("stats:")
    sync_manager.broadcast({"event": "data_changed", "tab": "finance", "action": "delete_rule", "timestamp": datetime.datetime.now().isoformat()})
    return {"status": "success"}

def _get_sepay_config() -> dict:
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT key, value FROM settings WHERE key IN ('sepay_api_token', 'sepay_account_number', 'sepay_last_sync', 'sepay_webhook_api_key', 'sepay_start_date', 'app_pin')")
        db_cfg = {r["key"]: (r["value"] or "").strip() for r in c.fetchall()}
    finally:
        conn.close()

    env_webhook = os.environ.get("SEPAY_WEBHOOK_API_KEY", "").strip()
    env_token = os.environ.get("SEPAY_API_TOKEN", "").strip()
    env_pin = os.environ.get("APP_PIN", "").strip()
    start_date = os.environ.get("SEPAY_START_DATE", "").strip() or db_cfg.get("sepay_start_date", "") or "2026-12-04"

    return {
        "webhook_key": env_webhook or db_cfg.get("sepay_webhook_api_key", ""),
        "webhook_source": "env" if env_webhook else ("db" if db_cfg.get("sepay_webhook_api_key") else "none"),
        "api_token": env_token or db_cfg.get("sepay_api_token", ""),
        "api_source": "env" if env_token else ("db" if db_cfg.get("sepay_api_token") else "none"),
        "account_number": os.environ.get("SEPAY_ACCOUNT_NUMBER", "").strip() or db_cfg.get("sepay_account_number", ""),
        "last_sync": db_cfg.get("sepay_last_sync", ""),
        "start_date": start_date,
        "pin_enabled": bool(env_pin or db_cfg.get("app_pin", "")),
        "pin_source": "env" if env_pin else ("db" if db_cfg.get("app_pin") else "none"),
    }

_SEPAY_INGEST_LOCKS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = weakref.WeakKeyDictionary()


def _get_sepay_ingest_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _SEPAY_INGEST_LOCKS.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _SEPAY_INGEST_LOCKS[loop] = lock
    return lock


async def ingest_sepay_transactions(items: list[dict], source: str = "sepay") -> dict:
    if not items:
        return {"inserted": 0, "skipped": 0}
    async with _get_sepay_ingest_lock():
        return await _ingest_sepay_transactions_locked(items, source=source)


async def _ingest_sepay_transactions_locked(items: list[dict], source: str = "sepay") -> dict:

    def _parse_amount(val) -> float:
        if val is None:
            return 0.0
        s = str(val).replace(",", "").strip()
        if not s:
            return 0.0
        try:
            return float(s)
        except Exception:
            return 0.0

    def _parse_sepay_datetime(raw_date: str) -> tuple[str, str, str, str, bool]:
        """Parse SePay transactionDate/transaction_date into (date_iso, month_iso, week_iso, tx_datetime_vn, has_explicit_time)."""
        raw = (raw_date or "").strip()
        has_time = ":" in raw
        if raw:
            # Check explicit timezone suffix (Z or +HH:MM / -HH:MM after date part)
            has_tz = raw.endswith("Z") or ("+" in raw[10:]) or ("-" in raw[10:])
            if has_tz:
                try:
                    iso_str = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
                    dt = datetime.datetime.fromisoformat(iso_str)
                    dt_vn = dt.astimezone(VN_TZ)
                    d_iso = dt_vn.date().isoformat()
                    d_iso, m_iso, w_iso = parse_vietnamese_date(d_iso)
                    return d_iso, m_iso, w_iso, dt_vn.strftime("%Y-%m-%d %H:%M:%S"), True
                except Exception:
                    pass

        date_part = raw.split(" ")[0].split("T")[0] if raw else get_vn_today().isoformat()
        d_iso, m_iso, w_iso = parse_vietnamese_date(date_part)
        time_part = ""
        if has_time:
            sep = "T" if "T" in raw and (" " not in raw or raw.index("T") < raw.index(" ")) else " "
            after = raw.split(sep, 1)[1].strip() if sep in raw else ""
            # Strip fractional seconds or trailing chars
            after = after.split(".")[0].strip()
            parts = after.split(":")
            if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
                hh = parts[0].zfill(2)[:2]
                mm = parts[1].zfill(2)[:2]
                ss = parts[2].zfill(2)[:2] if len(parts) >= 3 and parts[2].isdigit() else "00"
                time_part = f"{hh}:{mm}:{ss}"

        if not time_part:
            time_part = get_vn_now().strftime("%H:%M:%S")
        return d_iso, m_iso, w_iso, f"{d_iso} {time_part}", bool(has_time)

    def _prepare_candidates():
        start_date = _get_sepay_config().get("start_date", "2026-12-04")
        parsed_items = []
        sk = 0
        for item in items:
            if not isinstance(item, dict):
                continue
            t_amt = _parse_amount(item.get("transferAmount"))
            amt_in = _parse_amount(item.get("amount_in"))
            amt_out = _parse_amount(item.get("amount_out"))
            t_type_raw = str(item.get("transferType") or "").strip().lower()

            if t_amt > 0:
                amount = t_amt
                tx_type = "income" if t_type_raw == "in" else "expense"
            elif amt_in > 0:
                amount = amt_in
                tx_type = "income"
            elif amt_out > 0:
                amount = amt_out
                tx_type = "expense"
            else:
                sk += 1
                continue

            raw_date = str(item.get("transactionDate") or item.get("transaction_date") or "").strip()
            date_iso, month_iso, week_iso, tx_datetime, has_explicit_time = _parse_sepay_datetime(raw_date)
            if start_date and date_iso < start_date:
                sk += 1
                continue

            raw_desc = str(item.get("content") or item.get("description") or item.get("transaction_content") or "Giao dịch SePay").strip() or "Giao dịch SePay"
            ref_no = str(item.get("referenceCode") or item.get("reference_number") or "").strip()
            if not ref_no and item.get("id"):
                ref_no = f"sepay_{item.get('id')}"

            balance = None
            if item.get("accumulated") not in (None, ""):
                try:
                    balance = _parse_amount(item.get("accumulated"))
                except Exception:
                    balance = None

            parsed_items.append({
                "date_iso": date_iso,
                "month_iso": month_iso,
                "week_iso": week_iso,
                "tx_datetime": tx_datetime,
                "has_explicit_time": has_explicit_time,
                "tx_type": tx_type,
                "amount": amount,
                "raw_desc": raw_desc,
                "ref_no": ref_no,
                "balance": balance,
            })

        if not parsed_items:
            return [], sk, 0

        conn = get_db_connection()
        try:
            c = conn.cursor()
            cands = []
            upd_stmts = []

            dates = sorted({p["date_iso"] for p in parsed_items})
            min_d, max_d = dates[0], dates[-1]
            c.execute(
                "SELECT id, date, type, amount, description, raw_description, ref_no, balance, created_at "
                "FROM transactions WHERE date >= ? AND date <= ?",
                (min_d, max_d),
            )
            by_date: dict[str, list[dict]] = {}
            by_ref: dict[str, list[dict]] = {}
            for r in c.fetchall():
                d = dict(r)
                by_date.setdefault(str(d.get("date") or ""), []).append(d)
                rn = str(d.get("ref_no") or "").strip()
                if rn:
                    by_ref.setdefault(rn, []).append(d)

            refs = sorted({p["ref_no"] for p in parsed_items if p["ref_no"] and p["ref_no"] not in by_ref})
            if refs:
                for i in range(0, len(refs), 80):
                    chunk_refs = refs[i:i + 80]
                    ph = ",".join("?" for _ in chunk_refs)
                    c.execute(
                        f"SELECT id, date, type, amount, description, raw_description, ref_no, balance, created_at "
                        f"FROM transactions WHERE ref_no IN ({ph})",
                        chunk_refs,
                    )
                    for r in c.fetchall():
                        d = dict(r)
                        rn = str(d.get("ref_no") or "").strip()
                        if rn:
                            by_ref.setdefault(rn, []).append(d)

            c.execute("SELECT record_uid FROM deleted_records WHERE table_name = 'transactions'")
            deleted_uids = {str(r[0] or "") for r in c.fetchall()}

            for p in parsed_items:
                date_iso = p["date_iso"]
                tx_type = p["tx_type"]
                amount = p["amount"]
                raw_desc = p["raw_desc"]
                ref_no = p["ref_no"]
                tx_datetime = p["tx_datetime"]
                has_explicit_time = p["has_explicit_time"]

                # 1. Duplicate check by ref_no + amount + compatible type
                if ref_no:
                    existing_ref = next(
                        (
                            ex for ex in by_ref.get(ref_no, [])
                            if abs(float(ex.get("amount") or 0) - amount) < 1
                            and ex.get("type") in (tx_type, "transfer")
                        ),
                        None,
                    )
                    if existing_ref:
                        if has_explicit_time and existing_ref.get("created_at") != tx_datetime:
                            upd_stmts.append((
                                "UPDATE transactions SET created_at = ?, balance = COALESCE(NULLIF(?, 0), balance), updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                                (tx_datetime, float(p.get("balance") or 0), existing_ref["id"]),
                            ))
                            existing_ref["created_at"] = tx_datetime
                        elif p.get("balance") and not existing_ref.get("balance"):
                            upd_stmts.append((
                                "UPDATE transactions SET balance = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                                (float(p["balance"]), existing_ref["id"]),
                            ))
                        sk += 1
                        continue

                # 2. Duplicate check by date + type + amount + description
                existing_same_day = [
                    ex for ex in by_date.get(date_iso, [])
                    if abs(float(ex.get("amount") or 0) - amount) < 1
                ]
                cand_dup = {
                    "date": date_iso,
                    "type": tx_type,
                    "amount": amount,
                    "description": raw_desc,
                    "raw_description": raw_desc,
                    "ref_no": ref_no,
                    "balance": p["balance"],
                }
                if is_duplicate_transaction(cand_dup, existing_same_day):
                    if has_explicit_time:
                        for ex in existing_same_day:
                            if is_duplicate_transaction(cand_dup, [ex]):
                                if ex.get("created_at") != tx_datetime:
                                    upd_stmts.append((
                                        "UPDATE transactions SET created_at = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                                        (tx_datetime, ex["id"]),
                                    ))
                                    ex["created_at"] = tx_datetime
                                break
                    sk += 1
                    continue

                # 3. Check deletion tombstone
                trans_uid = f"{date_iso}||{amount}||{tx_type}||{raw_desc}"
                if trans_uid in deleted_uids:
                    sk += 1
                    continue

                cands.append({
                    "date": date_iso,
                    "month": p["month_iso"],
                    "week": p["week_iso"],
                    "type": tx_type,
                    "amount": amount,
                    "description": raw_desc,
                    "raw_description": raw_desc,
                    "ref_no": ref_no,
                    "balance": p["balance"],
                    "created_at": tx_datetime,
                })

            upd_t = exec_chunked_batch(conn, upd_stmts, chunk_size=75) if upd_stmts else 0
            return cands, sk, upd_t
        finally:
            conn.close()

    candidates, skipped, updated_times = await asyncio.to_thread(_prepare_candidates)

    inserted = 0
    renewed_subs = []
    inserted_expenses = []
    if candidates:
        categorized = await batch_categorize_transactions(candidates)

        def _insert_categorized():
            conn = get_db_connection()
            try:
                c = conn.cursor()
                ins = 0
                dup_sk = 0
                ins_exp = []
                ren_subs = []
                for tx in categorized:
                    cat = tx.get("category") or "Other"
                    if cat in ("Chưa phân loại", "Uncategorized", "Khác"):
                        cat = "Other"
                    if cat in ("Chuyển khoản nội bộ", "Internal Transfer"):
                        tx_type = "transfer"
                        cat = "Other"
                    elif cat == "Refund / Excluded":
                        tx_type = "income"
                    else:
                        tx_type = tx.get("type", "expense")
                    try:
                        c.execute("""
                            INSERT INTO transactions (
                                date, month, week, type, amount, category,
                                description, raw_description, ref_no, balance,
                                ai_confidence, is_manual_category, created_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                        """, (
                            tx["date"], tx["month"], tx["week"], tx_type, tx["amount"], cat,
                            tx["description"], tx["raw_description"], tx["ref_no"], tx["balance"],
                            tx.get("ai_confidence", 0.8), 1 if tx.get("is_manual_category") else 0,
                            tx.get("created_at") or get_vn_now().strftime("%Y-%m-%d %H:%M:%S")
                        ))
                    except sqlite3.IntegrityError:
                        dup_sk += 1
                        continue
                    if tx_type in ("expense", "income") and c.lastrowid:
                        ins_exp.append({
                            "id": int(c.lastrowid),
                            "tx_type": tx_type,
                            "type": tx_type,
                            "amount": float(tx["amount"]),
                            "description": tx["description"],
                            "raw_description": tx["raw_description"],
                            "category": cat,
                            "date": tx["date"],
                        })
                    ins += 1
                try:
                    from app.routers.subscriptions import find_subscription_renewal_candidates
                    ren_subs = find_subscription_renewal_candidates(conn, ins_exp)
                except Exception as sub_ex:
                    logger.debug(f"[SePay -> SubCandidate] Error: {sub_ex}")
                if ins > 0:
                    conn.commit()
                return ins, dup_sk, ins_exp, ren_subs
            finally:
                conn.close()

        inserted, dup_skipped, inserted_expenses, renewed_subs = await asyncio.to_thread(_insert_categorized)
        skipped += dup_skipped

    if renewed_subs:
        try:
            from app.ai.telegram_bot import notify_subscription_renewal_candidate
            for rsub in renewed_subs:
                await notify_subscription_renewal_candidate(rsub)
        except Exception as tg_sub_ex:
            logger.debug(f"[SePay -> SubNotify] Error: {tg_sub_ex}")

    balance_drift = False
    if inserted > 0:
        cache_invalidate("stats:")
        if inserted_expenses:
            try:
                from app.ai.telegram_bot import notify_new_transaction_to_telegram
                for exp in inserted_expenses[:5]:
                    await notify_new_transaction_to_telegram(
                        exp["id"], exp.get("tx_type", "expense"), exp["amount"], exp["description"], exp["category"], exp["date"]
                    )
            except Exception as tg_exp_ex:
                logger.debug(f"[SePay -> TxNotify] Error: {tg_exp_ex}")
        try:
            from app.routers.budgets import check_and_send_budget_alerts
            await check_and_send_budget_alerts()
        except Exception as bud_ex:
            logger.debug(f"[SePay -> BudgetAlert] Error: {bud_ex}")
        try:
            from app.ai import ai_tools as _ai_tools_mod
            from app.ai.telegram_bot import _get_allowed_chat_ids, send_telegram_message
            cids = _get_allowed_chat_ids()

            # Check post-SePay burn-rate pace alerts (#20) and subscription matches (#21)
            _insights_fn = getattr(_ai_tools_mod, "check_post_sepay_insights", None)
            if callable(_insights_fn) and inserted_expenses and cids:
                notified_sub_tx = {(int(rs.get("subscription_id") or 0), int(rs.get("tx_id") or 0)) for rs in (renewed_subs or []) if isinstance(rs, dict)}

                def _run_sepay_insights():
                    ci = get_db_connection()
                    out_ins = []
                    try:
                        for exp_row in inserted_expenses[:5]:
                            if exp_row.get("tx_type") == "expense":
                                ins_res = _insights_fn(ci, exp_row)
                                if isinstance(ins_res, dict):
                                    out_ins.append((exp_row, ins_res))
                    finally:
                        ci.close()
                    return out_ins

                insight_items = await asyncio.to_thread(_run_sepay_insights)
                for exp_row, ins_res in insight_items:
                    burn = ins_res.get("burn_alert")
                    if isinstance(burn, dict) and burn.get("message"):
                        await send_telegram_message(cids[0], str(burn["message"]))
                    sub_cand = ins_res.get("sub_candidate")
                    if isinstance(sub_cand, dict) and sub_cand.get("id"):
                        sub_id_c = int(sub_cand["id"])
                        tx_id_c = int(exp_row["id"])
                        if (sub_id_c, tx_id_c) not in notified_sub_tx:
                            notified_sub_tx.add((sub_id_c, tx_id_c))
                            sub_name_c = str(sub_cand.get("name") or "Subscription")
                            msg_sc = (
                                f"🔄 Giao dịch mới khớp gói đăng ký **{sub_name_c}** "
                                f"({int(exp_row['amount']):,}đ). Xác nhận gia hạn?"
                            )
                            kb_sc = {
                                "inline_keyboard": [[
                                    {"text": "✅ Xác nhận gia hạn", "callback_data": f"renewsub:{sub_id_c}:{tx_id_c}"}
                                ]]
                            }
                            await send_telegram_message(cids[0], msg_sc, reply_markup=kb_sc)

            def _audit_post_sepay():
                ca = get_db_connection()
                try:
                    return _ai_tools_mod.detect_balance_drift_and_refund_pairs(ca)
                finally:
                    ca.close()
            audit_res = await asyncio.to_thread(_audit_post_sepay)
            bal_audit = audit_res.get("balance_audit") or {}
            if bal_audit.get("has_drift"):
                balance_drift = True
                diff_int = int(bal_audit.get("diff") or 0)
                logger.warning(
                    f"[SePay -> BalanceDrift] Bank={bal_audit.get('latest_bank_balance')} vs Ledger={bal_audit.get('ledger_net')} (diff={diff_int})"
                )
                if cids:
                    drift_msg = (
                        f"⚠️ Cảnh báo lệch số dư SePay vs Sổ chi tiêu:\n"
                        f"• Số dư ngân hàng: {int(bal_audit.get('latest_bank_balance') or 0):,}đ\n"
                        f"• Số dư sổ chi tiêu: {int(bal_audit.get('ledger_net') or 0):,}đ\n"
                        f"• Chênh lệch: {diff_int:+,}đ"
                    )
                    kb_drift = {
                        "inline_keyboard": [[
                            {"text": "⚖️ Điều chỉnh cân bằng số dư", "callback_data": f"adjustbal:{diff_int}"}
                        ]]
                    }
                    await send_telegram_message(cids[0], drift_msg, reply_markup=kb_drift)
            pairs = audit_res.get("unpaired_refunds") or []
            if pairs and cids:
                p0 = pairs[0]
                msg_rf = (
                    f"🔎 Phát hiện khả năng giao dịch hoàn tiền chưa đánh dấu:\n"
                    f"• Tiền vào #{p0['income_id']}: +{p0['amount']:,}đ ({p0['income_desc']})\n"
                    f"• Khớp với tiền ra #{p0['expense_id']}: -{p0['amount']:,}đ ({p0['expense_desc']})\n\n"
                    f"Bấm nút dưới để gắn 'Refund / Excluded' (không tính nhầm vào thu nhập):"
                )
                kb_rf = {"inline_keyboard": [[
                    {"text": "✅ Đánh dấu Refund / Excluded", "callback_data": f"pairrefund:{p0['income_id']}"},
                    {"text": "🙅 Bỏ qua", "callback_data": f"dismissrefund:{p0['income_id']}:{p0['expense_id']}"},
                ]]}
                await send_telegram_message(cids[0], msg_rf, reply_markup=kb_rf)

            if inserted_expenses and cids:
                new_ids = {int(e["id"]) for e in inserted_expenses if e.get("id")}

                def _audit_transfers_and_debts():
                    ctd = get_db_connection()
                    try:
                        from app.core.data_audit import (
                            detect_debt_repayment_matches,
                            detect_self_transfer_candidates,
                        )
                        st_cands = [m for m in detect_self_transfer_candidates(ctd, days=3) if m["tx_id"] in new_ids]
                        db_cands = [m for m in detect_debt_repayment_matches(ctd, days=7) if m["tx_id"] in new_ids]
                        return st_cands, db_cands
                    finally:
                        ctd.close()

                st_cands, db_cands = await asyncio.to_thread(_audit_transfers_and_debts)
                for m in st_cands[:3]:
                    msg_st = (
                        f"🔄 Giao dịch #{m['tx_id']} (+{int(m['amount']):,}đ) có thể là chuyển khoản nội bộ MB ↔ MB:\n"
                        f"• Nội dung: {m['description']}"
                    )
                    kb_st = {"inline_keyboard": [[
                        {"text": "🔄 Đổi sang Chuyển khoản nội bộ", "callback_data": f"marktransfer:{m['tx_id']}"},
                        {"text": "❌ Giữ nguyên Thu nhập", "callback_data": f"dismisstransfer:{m['tx_id']}"},
                    ]]}
                    await send_telegram_message(cids[0], msg_st, reply_markup=kb_st)
                for m in db_cands[:3]:
                    msg_db = (
                        f"🤝 Phát hiện giao dịch khớp khoản nợ đang mở:\n"
                        f"• Nợ #{m['debt_id']}: {m['person']} — {int(m['amount']):,}đ\n"
                        f"• GD #{m['tx_id']}: {m['description']}"
                    )
                    kb_db = {"inline_keyboard": [[
                        {"text": f"✅ Chốt đã trả nợ ({m['person'][:18]})", "callback_data": f"settledebt:{m['debt_id']}:{m['tx_id']}"},
                        {"text": "❌ Bỏ qua", "callback_data": f"dismissdebt:{m['debt_id']}:{m['tx_id']}"},
                    ]]}
                    await send_telegram_message(cids[0], msg_db, reply_markup=kb_db)
        except Exception as aud_ex:
            logger.debug(f"[SePay -> RefundAudit] Error: {aud_ex}")

    gist_synced = False
    if inserted > 0 or updated_times > 0:
        if not is_turso_enabled():
            try:
                from app.cloud_persistence import save_data_to_gist_sync
                def _gist_backup_sync():
                    return save_data_to_gist_sync(export_sync_data())
                gist_synced = bool(await asyncio.to_thread(_gist_backup_sync))
            except Exception as ex:
                logger.warning(f"[SePay -> Gist] Immediate backup error: {ex}")

        sync_manager.broadcast({
            "event": "data_changed",
            "tab": "finance",
            "action": "sepay_ingest",
            "source": "sepay_gist_synced" if gist_synced else source,
            "inserted": inserted,
            "updated_times": updated_times,
            "timestamp": datetime.datetime.now().isoformat()
        })

    return {"inserted": inserted, "skipped": skipped, "updated_times": updated_times, "renewed_subscriptions": len(renewed_subs), "gist_synced": gist_synced, "balance_drift": balance_drift}

@app.post("/api/webhook/sepay")
async def sepay_webhook(request: Request):
    cfg = await asyncio.to_thread(_get_sepay_config)
    expected_key = cfg["webhook_key"]
    if not expected_key:
        peer = (request.client.host if (request.client and request.client.host) else "").strip().lower()
        allow_local = (
            not is_cloud_instance()
            and (
                os.environ.get("ALLOW_UNAUTH_LOCAL_WEBHOOK") == "1"
                or peer in ("127.0.0.1", "::1", "localhost", "testclient")
            )
        )
        if not allow_local:
            raise HTTPException(status_code=503, detail="SePay webhook secret is not configured")
    if expected_key:
        auth_header = (request.headers.get("Authorization") or "").strip()
        provided = auth_header
        for prefix in ("Apikey ", "apikey ", "Bearer ", "bearer "):
            if provided.startswith(prefix):
                provided = provided[len(prefix):].strip()
                break
        if not provided or not hmac.compare_digest(provided, expected_key):
            raise HTTPException(status_code=401, detail="Invalid SePay API Key")

    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    items = payload if isinstance(payload, list) else [payload]
    res = await ingest_sepay_transactions(items, source="sepay_webhook")
    return {"success": True, **res}

_last_auto_sepay_refresh_ts = 0.0

async def _fetch_sepay_from_api(limit: int = 50, account_number: Optional[str] = None) -> dict:
    import httpx
    cfg = await asyncio.to_thread(_get_sepay_config)
    token = cfg["api_token"]
    if not token:
        raise HTTPException(status_code=400, detail="Chưa cấu hình SEPAY_API_TOKEN trong Render hoặc Cài đặt")

    acc_num = (account_number or cfg["account_number"]).strip()
    params = {"limit": min(max(limit, 1), 200)}
    if cfg.get("start_date"):
        params["transaction_date_min"] = f"{cfg['start_date']} 00:00:00"
    if acc_num:
        params["account_number"] = acc_num

    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            res = await client.get(
                "https://my.sepay.vn/userapi/transactions/list",
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                params=params
            )
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Không thể kết nối SePay API: {e}")

    if res.status_code == 401:
        raise HTTPException(status_code=401, detail="SePay API Token không hợp lệ hoặc đã hết hạn")
    if res.status_code != 200:
        raise HTTPException(status_code=502, detail=f"SePay API trả lỗi HTTP {res.status_code}")

    data = res.json()
    txs = data.get("transactions") or []
    ingest_res = await ingest_sepay_transactions(txs, source="sepay_api")

    now_str = get_vn_now().isoformat(timespec="seconds")

    def _save_last_sync():
        conn = get_db_connection()
        try:
            c = conn.cursor()
            c.execute(
                "INSERT INTO settings (key, value) VALUES ('sepay_last_sync', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (now_str,)
            )
            conn.commit()
        finally:
            conn.close()

    await asyncio.to_thread(_save_last_sync)

    return {
        "status": "success",
        "fetched": len(txs),
        "last_sync": now_str,
        **ingest_res
    }

@app.post("/api/sepay/sync")
async def sync_sepay_transactions(payload: Optional[SePaySyncRequest] = None):
    limit = payload.limit if (payload and payload.limit) else 50
    acc_num = payload.account_number if (payload and payload.account_number) else None
    return await _fetch_sepay_from_api(limit=limit, account_number=acc_num)

@app.post("/api/sync/refresh-latest")
async def refresh_latest_data(force_gist: bool = False):
    """Pulls latest state from GitHub Gist (only when Turso is disabled or force_gist=true) and fetches new SePay MB transactions (throttled 15s)."""
    global _last_auto_sepay_refresh_ts
    gist_changes = 0
    sepay_inserted = 0
    sepay_updated = 0
    last_sync = ""

    # 1. Turso is already the live cloud source of truth; skip heavy 2000-query Gist import on routine page loads
    if force_gist or not is_turso_enabled():
        try:
            from app.cloud_persistence import load_data_from_gist
            gist_data = await asyncio.to_thread(load_data_from_gist)
            if gist_data:
                res = await asyncio.to_thread(import_sync_data, gist_data)
                gist_changes = res.get("changes_count", 0)
        except Exception as ex:
            logger.debug(f"[RefreshLatest] Gist restore skipped: {ex}")

    # 2. Pull latest transactions from SePay API (if configured, max once per 15s)
    cfg = await asyncio.to_thread(_get_sepay_config)
    now_ts = time.monotonic()
    if cfg.get("api_token") and (now_ts - _last_auto_sepay_refresh_ts >= 15.0):
        _last_auto_sepay_refresh_ts = now_ts
        try:
            sepay_res = await _fetch_sepay_from_api(limit=30)
            sepay_inserted = sepay_res.get("inserted", 0)
            sepay_updated = sepay_res.get("updated_times", 0)
            last_sync = sepay_res.get("last_sync", "")
        except Exception as ex:
            logger.debug(f"[RefreshLatest] SePay auto-sync skipped: {ex}")

    return {
        "status": "ok",
        "gist_changes": gist_changes,
        "sepay_inserted": sepay_inserted,
        "sepay_updated": sepay_updated,
        "last_sync": last_sync,
        "has_updates": (gist_changes > 0 or sepay_inserted > 0 or sepay_updated > 0)
    }

@app.get("/api/settings")
def get_settings():
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT key, value FROM settings")
        settings = {r["key"]: r["value"] for r in c.fetchall()}
    finally:
        conn.close()
    cfg = _get_sepay_config()
    # Mask secret keys by pattern (*_key, *_token, *_secret, *_webhook_url, app_pin) for security in UI display
    masked = dict(settings)
    for secret_key in list(masked.keys()):
        if is_secret_setting_key(secret_key):
            raw_val = masked.pop(secret_key, "")
            if raw_val:
                s_val = str(raw_val)
                masked[f"{secret_key}_masked"] = s_val[:4] + "..." + s_val[-4:] if len(s_val) > 8 else "••••"
    masked["sepay_webhook_configured"] = bool(cfg["webhook_key"])
    masked["sepay_webhook_source"] = cfg["webhook_source"]
    masked["sepay_api_configured"] = bool(cfg["api_token"])
    masked["sepay_api_source"] = cfg["api_source"]
    masked["sepay_account_number"] = cfg["account_number"]
    masked["sepay_last_sync"] = cfg["last_sync"]
    masked["sepay_start_date"] = cfg["start_date"]
    masked["pin_enabled"] = cfg["pin_enabled"]
    masked["pin_source"] = cfg["pin_source"]
    return masked

@app.post("/api/settings")
def update_settings(payload: SettingsUpdate, request: Request):
    conn = get_db_connection()
    updates = payload.dict(exclude_unset=True)
    try:
        c = conn.cursor()
        for k, v in updates.items():
            if v is None:
                continue
            if is_secret_setting_key(k) and str(v).strip() == "":
                continue
            val_to_store = _hash_pin(str(v).strip()) if k == "app_pin" else str(v).strip()
            c.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (k, val_to_store))
        conn.commit()
    finally:
        conn.close()
    cache_invalidate("auth:")
    from app.config import invalidate_setting_cache
    invalidate_setting_cache()
    new_pin = str(updates.get("app_pin") or "").strip()
    if new_pin:
        stored_pin, _ = _get_configured_pin()
        resp = JSONResponse({"status": "success"})
        _set_auth_cookie(resp, stored_pin, request=request)
        return resp
    return {"status": "success"}

@app.get("/api/statements")
def get_statements():
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT * FROM statements ORDER BY uploaded_at DESC")
        return [dict(r) for r in c.fetchall()]
    finally:
        conn.close()

@app.delete("/api/statements/{statement_id}")
def delete_statement(statement_id: int):
    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT date, amount, type, description FROM transactions WHERE statement_id = ?",
            (statement_id,),
        ).fetchall()
        stmts = [
            (
                "INSERT OR REPLACE INTO deleted_records (table_name, record_uid, deleted_at) VALUES ('transactions', ?, CURRENT_TIMESTAMP)",
                (f"{r['date']}||{r['amount']}||{r['type']}||{r['description']}",),
            )
            for r in rows
        ]
        stmts.extend([
            ("DELETE FROM transactions WHERE statement_id = ?", (statement_id,)),
            ("DELETE FROM statements WHERE id = ?", (statement_id,)),
        ])
        if hasattr(conn, "execute_transaction"):
            conn.execute_transaction(stmts)
        else:
            c = conn.cursor()
            c.execute("BEGIN")
            for sql, params in stmts:
                c.execute(sql, params)
            conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()
    sync_manager.broadcast({"event": "data_changed", "tab": "finance", "action": "delete_statement", "statement_id": statement_id, "timestamp": datetime.datetime.now().isoformat()})
    return {"status": "success"}

# ----------------- SEED SAMPLE DEMO DATA -----------------

@app.post("/api/seed-sample-data")
def seed_sample_data():
    """Generates realistic Vietnamese banking data across 3 consecutive months for testing (local/dev only)."""
    if is_cloud_instance() and os.environ.get("ALLOW_CLOUD_SEED_SAMPLE") != "1":
        raise HTTPException(status_code=403, detail="Sample data seeding is disabled in cloud production")
    sample_records = [
        # Tháng 11/2026
        {"date": "2026-11-01", "type": "income", "amount": 28000000, "category": "Salary & Income", "description": "CONG TY TECH VN TRA LUONG T10/2026", "raw": "VCB.10293.CONG TY TECH VN TRA LUONG T10/2026"},
        {"date": "2026-11-02", "type": "expense", "amount": 6500000, "category": "Bills & Utilities", "description": "TIEN NHA THANG 11 CHUNG CU ECOPARK", "raw": "MB.9381.TIEN NHA THANG 11 CHUNG CU ECOPARK"},
        {"date": "2026-11-03", "type": "expense", "amount": 1250000, "category": "Bills & Utilities", "description": "TIEN DIEN EVN T10", "raw": "TT TIEN DIEN EVN T10 MA KH PE02001928"},
        {"date": "2026-11-04", "type": "expense", "amount": 85000, "category": "Food", "description": "TT QR SHOPEEFOOD COM TAM", "raw": "TT QR SHOPEEFOOD COM TAM DEM 1029"},
        {"date": "2026-11-05", "type": "expense", "amount": 55000, "category": "Beverage", "description": "HIGHLANDS COFFEE HO GUOM", "raw": "POS HIGHLANDS COFFEE HO GUOM 1289"},
        {"date": "2026-11-06", "type": "expense", "amount": 420000, "category": "Shopping", "description": "WINMART+ THUC PHAM TUOI", "raw": "WINMART+ THUC PHAM TUOI SO GD 9182"},
        {"date": "2026-11-07", "type": "expense", "amount": 75000, "category": "Transport", "description": "GRAB RIDE DI LAM", "raw": "GRAB*VN*RIDE 918237"},
        {"date": "2026-11-08", "type": "expense", "amount": 650000, "category": "Food", "description": "NHA HANG LAU HAIDILAO", "raw": "POS HAIDILAO HOTPOT VINCOM"},
        {"date": "2026-11-10", "type": "expense", "amount": 260000, "category": "Entertainment", "description": "NETFLIX.COM MONTHLY SUB", "raw": "NETFLIX.COM LUXEMBOURG"},
        {"date": "2026-11-12", "type": "expense", "amount": 500000, "category": "Transport", "description": "PETROLIMEX DO XANG OTO", "raw": "PETROLIMEX CTY XANG DAU SO 1"},
        {"date": "2026-11-14", "type": "expense", "amount": 1800000, "category": "Shopping", "description": "UNIQLO AO KHOAC VA SO MI", "raw": "UNIQLO VINCOM TRAN DUY HUNG"},
        {"date": "2026-11-16", "type": "income", "amount": 3500000, "category": "Salary & Income", "description": "THUONG DU AN KPI Q3", "raw": "CTY TECH VN THUONG DU AN KPI"},
        {"date": "2026-11-18", "type": "expense", "amount": 350000, "category": "Health", "description": "PHARMACITY THUOC VA VITAMIN", "raw": "NHA THUOC PHARMACITY CHI NHANH 24"},
        {"date": "2026-11-20", "type": "expense", "amount": 1200000, "category": "Other", "description": "KHOA HOC TIENG ANH TOEIC", "raw": "CHUYEN KHOAN HOC PHI TIENG ANH"},
        {"date": "2026-11-22", "type": "expense", "amount": 5000000, "category": "Invest & Savings", "description": "GUI TIET KIEM ONLINE KY HAN 6T", "raw": "VCB TIET KIEM TRUC TUYEN"},
        {"date": "2026-11-24", "type": "expense", "amount": 250000, "category": "Bills & Utilities", "description": "INTERNET FPT TELECOM T11", "raw": "FPT TELECOM CUC THUE MA KH HNI128"},
        {"date": "2026-11-26", "type": "expense", "amount": 95000, "category": "Beverage", "description": "PHUC LONG TEA & COFFEE", "raw": "PHUC LONG VINCOM NG CHI THANH"},
        {"date": "2026-11-28", "type": "expense", "amount": 1500000, "category": "Other", "description": "BIEU BO ME TIEN TIEU VAT", "raw": "CHUYEN KHOAN BIEU BO ME"},

        # Tháng 10/2026
        {"date": "2026-10-01", "type": "income", "amount": 27500000, "category": "Salary & Income", "description": "CONG TY TECH VN TRA LUONG T9/2026", "raw": "VCB.8812.CONG TY TECH VN TRA LUONG"},
        {"date": "2026-10-02", "type": "expense", "amount": 6500000, "category": "Bills & Utilities", "description": "TIEN NHA THANG 10 CHUNG CU ECOPARK", "raw": "MB.7712.TIEN NHA THANG 10"},
        {"date": "2026-10-03", "type": "expense", "amount": 1180000, "category": "Bills & Utilities", "description": "TIEN DIEN EVN T9", "raw": "EVN HANOI TIEN DIEN SINH HOAT"},
        {"date": "2026-10-06", "type": "expense", "amount": 2300000, "category": "Shopping", "description": "SHOPEE DON HANG DO GIA DUNG", "raw": "SHOPEEPAY THANH TOAN DON HANG 8291"},
        {"date": "2026-10-10", "type": "expense", "amount": 1400000, "category": "Entertainment", "description": "CGV CINEMA VA AN TOI CUOI TUAN", "raw": "CGV VINCOM BA TRIEU VE XEM PHIM"},
        {"date": "2026-10-15", "type": "expense", "amount": 800000, "category": "Transport", "description": "XANH SM TAXI DI SAN BAY NOI BAI", "raw": "XANH SM CAR CHUYEN DI SAN BAY"},
        {"date": "2026-10-20", "type": "expense", "amount": 1850000, "category": "Food", "description": "TIEC SINH NHAT BAN BE GOGI HOUSE", "raw": "GOGI HOUSE BBQ NGUYEN THAI HOC"},
        {"date": "2026-10-25", "type": "expense", "amount": 6000000, "category": "Invest & Savings", "description": "MUA CHUNG KHOAN TCBS", "raw": "NAP TIEN VAO TK CHUNG KHOAN TCBS"},

        # Tháng 09/2026
        {"date": "2026-09-01", "type": "income", "amount": 27500000, "category": "Salary & Income", "description": "CONG TY TECH VN TRA LUONG T8/2026", "raw": "VCB.5543.LUONG THANG 8"},
        {"date": "2026-09-02", "type": "expense", "amount": 6500000, "category": "Bills & Utilities", "description": "TIEN NHA THANG 9 CHUNG CU ECOPARK", "raw": "MB.6621.TIEN NHA THANG 9"},
        {"date": "2026-09-05", "type": "expense", "amount": 3200000, "category": "Entertainment", "description": "VE MAY BAY VIETJET DA NANG", "raw": "VIETJET AIR BOOKING RES 9182"},
        {"date": "2026-09-12", "type": "expense", "amount": 1600000, "category": "Shopping", "description": "BACH HOA XANH THUC PHAM", "raw": "BHX SIEU THI THUC PHAM THANG 9"},
        {"date": "2026-09-18", "type": "expense", "amount": 750000, "category": "Food", "description": "AN UONG CUOI TUAN QUAN NGON", "raw": "QUAN AN NGON 18 PHAN BOI CHAU"},
        {"date": "2026-09-25", "type": "expense", "amount": 5000000, "category": "Invest & Savings", "description": "GUI TIET KIEM VCB 6 THANG", "raw": "VCB TIET KIEM ONLINE"},
    ]

    conn = get_db_connection()
    try:
        c = conn.cursor()

        # Clear existing data for a clean seed
        c.execute("DELETE FROM transactions")
        c.execute("DELETE FROM statements")

        # Insert statements for the 3 months
        c.execute("INSERT INTO statements (filename, bank_name, statement_month, total_in, total_out, transaction_count) VALUES (?, ?, ?, ?, ?, ?)",
                  ("Sao_ke_mau_T11_2026.xlsx", "Vietcombank", "2026-11", 31500000, 20620000, 18))
        s1_id = c.lastrowid
        c.execute("INSERT INTO statements (filename, bank_name, statement_month, total_in, total_out, transaction_count) VALUES (?, ?, ?, ?, ?, ?)",
                  ("Sao_ke_mau_T10_2026.pdf", "Techcombank", "2026-10", 27500000, 20030000, 8))
        s2_id = c.lastrowid
        c.execute("INSERT INTO statements (filename, bank_name, statement_month, total_in, total_out, transaction_count) VALUES (?, ?, ?, ?, ?, ?)",
                  ("Sao_ke_mau_T09_2026.csv", "MBBank", "2026-09", 27500000, 17050000, 6))
        s3_id = c.lastrowid

        for r in sample_records:
            d_iso, m_iso, w_iso = parse_vietnamese_date(r["date"])
            stmt_id = s1_id if m_iso == "2026-11" else (s2_id if m_iso == "2026-10" else s3_id)
            c.execute("""
                INSERT INTO transactions (
                    statement_id, date, month, week, type, amount, category, 
                    description, raw_description, ai_confidence, is_manual_category
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0.95, 0)
            """, (stmt_id, d_iso, m_iso, w_iso, r["type"], r["amount"], r["category"], r["description"], r["raw"]))

        conn.commit()
    finally:
        conn.close()

    sync_manager.broadcast({"event": "data_changed", "tab": "finance", "action": "seed_sample_data", "timestamp": datetime.datetime.now().isoformat()})
    return {"status": "success", "message": "Đã nạp thành công 32 giao dịch mẫu thực tế qua 3 tháng!"}

# ----------------- CSV EXPORT -----------------

def _csv_safe_cell(val: Any) -> Any:
    if isinstance(val, str) and val and val[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + val
    return val


@app.get("/api/export/csv")
def export_csv(month: Optional[str] = Query(None)):
    conn = get_db_connection()
    try:
        c = conn.cursor()
        where = "WHERE month = ?" if month and month != "all" else ""
        params = [month] if month and month != "all" else []

        c.execute(f"""
            SELECT date, month, week, type, amount, category, description, raw_description, ref_no
            FROM transactions
            {where}
            ORDER BY date DESC
        """, params)
        rows = c.fetchall()
    finally:
        conn.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Ngày", "Tháng", "Tuần", "Loại", "Số tiền (VND)", "Danh mục", "Mô tả", "Nội dung gốc", "Mã GD"])
    for r in rows:
        writer.writerow([
            _csv_safe_cell(r["date"]),
            _csv_safe_cell(r["month"]),
            _csv_safe_cell(r["week"]),
            "Thu nhập" if r["type"] == "income" else ("Chuyển khoản" if r["type"] == "transfer" else "Chi tiêu"),
            r["amount"],
            _csv_safe_cell(r["category"]),
            _csv_safe_cell(r["description"]),
            _csv_safe_cell(r["raw_description"]),
            _csv_safe_cell(r["ref_no"]),
        ])

    safe_month = re.sub(r"[^A-Za-z0-9_-]", "", str(month or "all")) or "all"
    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue().encode('utf-8-sig')]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=bao_cao_chi_tieu_{safe_month}.csv"}
    )

# =========================================================================
# SECTION 0: DASHBOARD / EXECUTIVE SUMMARY (All-in-One Life Overview)
# =========================================================================

@app.get("/api/system/network-info")
def get_network_info():
    """Returns the local network IP and cloud URL for mobile linking."""
    lan_ip = "127.0.0.1"
    s = None
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(('8.8.8.8', 80))
        lan_ip = s.getsockname()[0]
    except Exception:
        try:
            lan_ip = socket.gethostbyname(socket.gethostname())
        except Exception:
            pass
    finally:
        if s is not None:
            try:
                s.close()
            except Exception:
                pass

    cloud_url = ""
    try:
        conn = get_db_connection()
        try:
            c = conn.cursor()
            c.execute("SELECT value FROM settings WHERE key = 'cloud_run_url'")
            row = c.fetchone()
            if row and row["value"]:
                cloud_url = row["value"].strip()
        finally:
            conn.close()
    except Exception:
        pass

    primary_url = cloud_url if cloud_url else f"http://{lan_ip}:8000"
    return {
        "lan_ip": lan_ip,
        "port": 8000,
        "url": primary_url,
        "cloud_url": cloud_url,
        "local_url": f"http://{lan_ip}:8000"
    }

@app.get("/api/dashboard")
def get_dashboard_summary():
    """Returns an integrated overview covering all 5 life modules."""
    today = get_vn_today()
    today_str = today.isoformat()
    default_month = today.strftime("%Y-%m")

    # Weekdays in English
    weekday_names = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    today_formatted = f"{weekday_names[today.weekday()]}, {today.strftime('%d/%m/%Y')}"

    # Current hour greeting (Vietnam UTC+7)
    hour = get_vn_now().hour
    if 5 <= hour < 12:
        greeting = "Good morning!"
    elif 12 <= hour < 18:
        greeting = "Good afternoon!"
    else:
        greeting = "Good evening!"

    conn = get_db_connection()
    try:
        batch_res = _exec_batch_results(conn, [
            ("SELECT MAX(month) AS latest_month FROM transactions", ()),
            (
                """
                SELECT
                    COALESCE(SUM(CASE WHEN type = 'income' AND category != 'Refund / Excluded' THEN amount ELSE 0 END), 0) AS fin_income,
                    COALESCE(SUM(CASE WHEN type = 'income' AND category = 'Refund / Excluded' THEN amount ELSE 0 END), 0) AS fin_refund,
                    COALESCE(SUM(CASE WHEN type = 'expense' THEN amount ELSE 0 END), 0) AS fin_raw_expense
                FROM transactions
                WHERE month = COALESCE((SELECT MAX(month) FROM transactions), ?)
                """,
                (default_month,),
            ),
            (
                """
                SELECT id, date, description, amount, category, type
                FROM transactions
                ORDER BY date DESC, id DESC
                LIMIT 4
                """,
                (),
            ),
            (
                """
                SELECT
                    SUM(CASE WHEN status = 'completed' AND (date(completed_at, '+7 hours') = ? OR (completed_at IS NULL AND due_date = ?)) THEN 1 ELSE 0 END) AS completed_cnt,
                    SUM(CASE WHEN due_date <= ? AND status != 'completed' THEN 1 ELSE 0 END) AS pending_cnt,
                    SUM(CASE WHEN due_date < ? AND status != 'completed' THEN 1 ELSE 0 END) AS rollover_cnt
                FROM todos
                """,
                (today_str, today_str, today_str, today_str),
            ),
            (
                """
                SELECT id, title, priority, due_date, category, status, pomodoro_done, pomodoro_est
                FROM todos
                WHERE status != 'completed'
                ORDER BY
                    CASE priority WHEN 'urgent' THEN 1 WHEN 'high' THEN 2 WHEN 'normal' THEN 3 ELSE 4 END,
                    due_date ASC, id ASC
                LIMIT 3
                """,
                (),
            ),
            (
                """
                SELECT h.id, h.name, h.icon, h.color, h.streak, h.best_streak,
                    (SELECT COUNT(*) FROM habit_logs hl WHERE hl.habit_id = h.id AND hl.date = ? AND hl.status = 1) as completed_today
                FROM habits h
                ORDER BY h.id ASC
                """,
                (today_str,),
            ),
            (
                "SELECT date, title, mood, gratitude, improvement, content FROM journal_entries WHERE date = ?",
                (today_str,),
            ),
            (
                "SELECT date, title, mood, gratitude, improvement, content FROM journal_entries ORDER BY date DESC LIMIT 1",
                (),
            ),
            (
                """
                SELECT id, title, content, category, is_pinned, color, updated_at
                FROM notes
                ORDER BY is_pinned DESC, updated_at DESC
                LIMIT 3
                """,
                (),
            ),
            (
                "SELECT date, pronunciation, vocabulary, grammar, fluency FROM english_sessions ORDER BY date DESC, created_at DESC",
                (),
            ),
        ])
    finally:
        conn.close()

    # 1. Finance Snapshot
    lm_rows = batch_res[0]
    latest_month = (lm_rows[0]["latest_month"] if lm_rows and lm_rows[0]["latest_month"] else default_month)
    month_parts = str(latest_month).split("-")
    month_label = f"{calendar.month_abbr[int(month_parts[1])]} {month_parts[0]}" if len(month_parts) == 2 and month_parts[1].isdigit() else "All time"

    fin_row = batch_res[1][0] if batch_res[1] else None
    fin_income = float(fin_row["fin_income"] or 0) if fin_row else 0.0
    fin_refund = float(fin_row["fin_refund"] or 0) if fin_row else 0.0
    fin_raw_expense = float(fin_row["fin_raw_expense"] or 0) if fin_row else 0.0
    fin_expense = max(0.0, fin_raw_expense - fin_refund)
    fin_balance = fin_income + fin_refund - fin_raw_expense
    savings_rate = round((fin_balance / fin_income) * 100) if fin_income > 0 else 0

    recent_transactions = [dict(r) for r in batch_res[2]]

    # 2. To-Do & Productivity Snapshot (Today's active workload + Rollover)
    todo_agg = batch_res[3][0] if batch_res[3] else None
    completed_todos_count = int(todo_agg["completed_cnt"] or 0) if todo_agg else 0
    pending_todos_count = int(todo_agg["pending_cnt"] or 0) if todo_agg else 0
    rollover_todos_count = int(todo_agg["rollover_cnt"] or 0) if todo_agg else 0

    total_todos = pending_todos_count + completed_todos_count
    todo_rate = round((completed_todos_count / total_todos) * 100) if total_todos > 0 else 0
    top_todos = [dict(r) for r in batch_res[4]]

    # 3. Habits Snapshot (Today's status)
    habits = [dict(r) for r in batch_res[5]]
    habits_done_today = sum(1 for h in habits if h["completed_today"])
    habits_rate = round((habits_done_today / len(habits)) * 100) if habits else 0

    # 4. Journal Snapshot
    j_today_rows = batch_res[6]
    j_latest_rows = batch_res[7]
    today_journal = dict(j_today_rows[0]) if j_today_rows else (dict(j_latest_rows[0]) if j_latest_rows else None)

    # 5. Notes Snapshot (Pinned or recent)
    recent_notes = [dict(r) for r in batch_res[8]]

    # 6. English Speaking Snapshot (Streak + Today's Goal + Latest Average)
    eng_rows = batch_res[9]
    eng_dates = {str(r["date"]) for r in eng_rows if r["date"]}
    eng_today_count = sum(1 for r in eng_rows if str(r["date"]) == today_str)
    eng_streak = 0
    chk_d = today if today_str in eng_dates else (today - datetime.timedelta(days=1))
    while chk_d.isoformat() in eng_dates:
        eng_streak += 1
        chk_d = chk_d - datetime.timedelta(days=1)
    eng_latest_avg = 0.0
    if eng_rows:
        r0 = eng_rows[0]
        eng_latest_avg = round((float(r0["pronunciation"] or 0) + float(r0["vocabulary"] or 0) + float(r0["grammar"] or 0) + float(r0["fluency"] or 0)) / 4.0, 1)

    return {
        "greeting": greeting,
        "today_str": today_str,
        "today_formatted": today_formatted,
        "finance": {
            "month_label": month_label,
            "total_income": fin_income,
            "total_expense": fin_expense,
            "balance": fin_balance,
            "savings_rate": savings_rate,
            "recent_transactions": recent_transactions
        },
        "todos": {
            "pending_count": pending_todos_count,
            "completed_count": completed_todos_count,
            "rollover_count": rollover_todos_count,
            "total": total_todos,
            "rate": todo_rate,
            "top_todos": top_todos
        },
        "habits": {
            "total": len(habits),
            "completed_today": habits_done_today,
            "rate": habits_rate,
            "items": habits
        },
        "journal": today_journal,
        "notes": recent_notes,
        "speaking": {
            "sessions_today": eng_today_count,
            "daily_goal": 1,
            "streak": eng_streak,
            "total_sessions": len(eng_rows),
            "latest_avg": eng_latest_avg,
        },
    }


@app.post("/api/dashboard/weekly-review")
async def generate_weekly_ai_review():
    """Generates a 1-tap 7-day summary across Finance, Habits/Tasks, and English Speaking."""
    def _load_weekly_metrics():
        conn = get_db_connection()
        try:
            c = conn.cursor()
            today = get_vn_today()
            today_str = today.isoformat()
            start_7d = (today - datetime.timedelta(days=6)).isoformat()
            prev_7d_start = (today - datetime.timedelta(days=13)).isoformat()
            prev_7d_end = (today - datetime.timedelta(days=7)).isoformat()

            stmts = [
                (
                    "SELECT "
                    "COALESCE(SUM(CASE WHEN type = 'expense' THEN amount ELSE 0 END), 0), "
                    "COALESCE(SUM(CASE WHEN type = 'income' AND category != 'Refund / Excluded' THEN amount ELSE 0 END), 0), "
                    "COALESCE(SUM(CASE WHEN type = 'income' AND category = 'Refund / Excluded' THEN amount ELSE 0 END), 0) "
                    "FROM transactions WHERE date >= ? AND date <= ?",
                    (start_7d, today_str),
                ),
                (
                    "SELECT category, COALESCE(SUM(amount), 0) AS total "
                    "FROM transactions WHERE date >= ? AND date <= ? AND type = 'expense' "
                    "GROUP BY category ORDER BY total DESC LIMIT 3",
                    (start_7d, today_str),
                ),
                ("SELECT COUNT(*) FROM habits", ()),
                ("SELECT COUNT(*) FROM habit_logs WHERE date >= ? AND date <= ? AND status = 1", (start_7d, today_str)),
                (
                    "SELECT "
                    "SUM(CASE WHEN status = 'completed' AND (CASE WHEN completed_at IS NOT NULL THEN date(completed_at, '+7 hours') ELSE due_date END) BETWEEN ? AND ? THEN 1 ELSE 0 END), "
                    "SUM(CASE WHEN status != 'completed' THEN 1 ELSE 0 END) "
                    "FROM todos",
                    (start_7d, today_str),
                ),
                ("SELECT date, pronunciation, vocabulary, grammar, fluency FROM english_sessions WHERE date >= ? AND date <= ?", (prev_7d_start, today_str)),
            ]

            if hasattr(conn, "execute_batch_results"):
                res_sets = conn.execute_batch_results(stmts)
            else:
                res_sets = [c.execute(sql, p).fetchall() for sql, p in stmts]

            tx_row = res_sets[0][0] if res_sets[0] else (0, 0, 0)
            raw_expense_7d = float(tx_row[0] or 0)
            income_7d = float(tx_row[1] or 0)
            refund_7d = float(tx_row[2] or 0)
            expense_7d = max(0.0, raw_expense_7d - refund_7d)
            top_cats = [{"category": r["category"], "total": float(r["total"] or 0)} for r in res_sets[1]]

            total_habits = int(res_sets[2][0][0] or 0) if res_sets[2] else 0
            habit_checkins_7d = int(res_sets[3][0][0] or 0) if res_sets[3] else 0
            habit_rate_7d = round((habit_checkins_7d / (total_habits * 7)) * 100) if total_habits > 0 else 0

            todo_row = res_sets[4][0] if res_sets[4] else (0, 0)
            tasks_done_7d = int(todo_row[0] or 0)
            tasks_pending = int(todo_row[1] or 0)

            sp_rows = [r for r in res_sets[5] if str(r["date"] or "") >= start_7d]
            sp_prev = [r for r in res_sets[5] if str(r["date"] or "") <= prev_7d_end]
            speaking_sessions_7d = len(sp_rows)
            speaking_avg_7d = round(sum((float(r["pronunciation"] or 0) + float(r["vocabulary"] or 0) + float(r["grammar"] or 0) + float(r["fluency"] or 0)) / 4.0 for r in sp_rows) / speaking_sessions_7d, 1) if speaking_sessions_7d else 0.0
            speaking_avg_prev_7d = round(sum((float(r["pronunciation"] or 0) + float(r["vocabulary"] or 0) + float(r["grammar"] or 0) + float(r["fluency"] or 0)) / 4.0 for r in sp_prev) / len(sp_prev), 1) if sp_prev else 0.0
            return (
                start_7d, today_str, income_7d, expense_7d, top_cats,
                habit_checkins_7d, habit_rate_7d, tasks_done_7d, tasks_pending,
                speaking_sessions_7d, speaking_avg_7d, speaking_avg_prev_7d,
            )
        finally:
            conn.close()

    (
        start_7d, today_str, income_7d, expense_7d, top_cats,
        habit_checkins_7d, habit_rate_7d, tasks_done_7d, tasks_pending,
        speaking_sessions_7d, speaking_avg_7d, speaking_avg_prev_7d,
    ) = await asyncio.to_thread(_load_weekly_metrics)

    top_cat_str = ", ".join(f"{x['category']} ({int(x['total']):,} VND)" for x in top_cats) if top_cats else "None"
    metrics = {
        "range": f"{start_7d} to {today_str}",
        "income_7d": income_7d,
        "expense_7d": expense_7d,
        "top_expense_categories": top_cats,
        "habit_checkins_7d": habit_checkins_7d,
        "habit_rate_7d": habit_rate_7d,
        "tasks_done_7d": tasks_done_7d,
        "tasks_pending": tasks_pending,
        "speaking_sessions_7d": speaking_sessions_7d,
        "speaking_avg_7d": speaking_avg_7d,
        "speaking_avg_prev_7d": speaking_avg_prev_7d,
    }

    fallback = {
        "headline": f"7-day snapshot ({start_7d} → {today_str}): {tasks_done_7d} tasks done, {habit_rate_7d}% habit consistency, {speaking_sessions_7d} speaking sessions.",
        "finance": f"Income {int(income_7d):,} đ vs Expense {int(expense_7d):,} đ. Top spending: {top_cat_str}.",
        "habits": f"Logged {habit_checkins_7d} habit check-ins ({habit_rate_7d}% rate) and finished {tasks_done_7d} tasks ({tasks_pending} still pending).",
        "speaking": f"Completed {speaking_sessions_7d} speaking session(s) this week" + (f" with avg {speaking_avg_7d}/10." if speaking_sessions_7d else ". Record a 1-minute session today to build your streak!"),
        "next_week_tip": "Keep your daily habit check-ins above 75% and aim for one short English speaking session each day.",
        "source": "summary",
    }

    from app.config import get_setting
    openrouter_key = await asyncio.to_thread(get_setting, "OPENROUTER_API_KEY", "openrouter_api_key", "")
    if not openrouter_key:
        return {"review": fallback, "metrics": metrics}

    try:
        from app.ai.speaking_assessor import _call_openrouter_json
        sys_p = (
            "You are a concise, encouraging personal productivity coach. "
            "Given the user's 7-day stats across Finance, Habits/Tasks, and English Speaking, "
            "return ONLY valid JSON with keys: headline, finance, habits, speaking, next_week_tip. "
            "Write each value in 1 crisp, friendly English sentence with exact numbers."
        )
        usr_p = (
            f"Period: {start_7d} to {today_str}\n"
            f"Finance: income={int(income_7d):,} VND, expense={int(expense_7d):,} VND, top_categories={top_cat_str}\n"
            f"Habits & Tasks: habit_checkins={habit_checkins_7d} ({habit_rate_7d}%), tasks_done={tasks_done_7d}, tasks_pending={tasks_pending}\n"
            f"Speaking: sessions_7d={speaking_sessions_7d}, avg_7d={speaking_avg_7d}/10, prev_avg_7d={speaking_avg_prev_7d}/10"
        )
        ai_res = await asyncio.to_thread(_call_openrouter_json, sys_p, usr_p, openrouter_key)
        review = {
            "headline": str(ai_res.get("headline") or fallback["headline"]).strip(),
            "finance": str(ai_res.get("finance") or fallback["finance"]).strip(),
            "habits": str(ai_res.get("habits") or fallback["habits"]).strip(),
            "speaking": str(ai_res.get("speaking") or fallback["speaking"]).strip(),
            "next_week_tip": str(ai_res.get("next_week_tip") or fallback["next_week_tip"]).strip(),
            "source": "ai",
        }
        return {"review": review, "metrics": metrics}
    except Exception as e:
        logger.warning(f"Weekly AI review fallback used: {e}")
        return {"review": fallback, "metrics": metrics}

# =========================================================================
# SECTION 2: TO-DO & PRODUCTIVITY TRACKING (Vikunja & Super Productivity)
# =========================================================================

@app.get("/api/todos")
def get_todos(
    filter_by: str = "all",
    category: Optional[str] = None,
    status: Optional[str] = None
):
    conn = get_db_connection()
    try:
        c = conn.cursor()
        today = get_vn_today()
        today_str = today.isoformat()
        week_end = (today + datetime.timedelta(days=7)).isoformat()

        query = """
            SELECT t.*,
                   (SELECT COUNT(*) FROM todo_subtasks s WHERE s.todo_id = t.id) AS subtask_count,
                   (SELECT COUNT(*) FROM todo_subtasks s WHERE s.todo_id = t.id AND COALESCE(s.done, 0) = 1) AS subtask_done_count
            FROM todos t
            WHERE 1=1
        """
        params = []

        if filter_by == "today":
            query += """ AND (
                t.due_date = ?
                OR (t.due_date < ? AND t.status != 'completed')
                OR (t.status = 'completed' AND (date(t.completed_at, '+7 hours') = ? OR (t.completed_at IS NULL AND t.due_date = ?)))
            )"""
            params.extend([today_str, today_str, today_str, today_str])
        elif filter_by == "week":
            week_start = (today - datetime.timedelta(days=today.weekday())).isoformat()
            query += """ AND (
                (t.due_date >= ? AND t.due_date <= ?)
                OR (t.due_date < ? AND t.status != 'completed')
                OR (t.status = 'completed' AND (date(t.completed_at, '+7 hours') >= ? OR (t.completed_at IS NULL AND t.due_date >= ?)))
            )"""
            params.extend([week_start, week_end, week_start, week_start, week_start])
        elif filter_by == "overdue":
            query += " AND t.due_date < ? AND t.status != 'completed'"
            params.append(today_str)
        elif filter_by == "upcoming":
            query += " AND t.due_date > ? AND t.status != 'completed'"
            params.append(today_str)
        elif filter_by == "in_progress":
            query += " AND t.status = 'in_progress'"
        elif filter_by == "urgent":
            query += " AND t.priority = 'urgent'"
        elif filter_by == "completed":
            query += " AND t.status = 'completed'"
        elif filter_by == "pending":
            query += " AND t.status != 'completed'"

        if status and filter_by not in ("completed", "pending", "in_progress"):
            query += " AND t.status = ?"
            params.append(status)

        if category and category != "all":
            query += " AND t.category = ?"
            params.append(category)

        query += """
            ORDER BY 
                CASE t.status WHEN 'completed' THEN 2 ELSE 1 END,
                CASE t.priority WHEN 'urgent' THEN 1 WHEN 'high' THEN 2 WHEN 'normal' THEN 3 ELSE 4 END,
                t.due_date ASC, t.id DESC
        """
        c.execute(query, params)
        return [dict(row) for row in c.fetchall()]
    finally:
        conn.close()


_WEEKDAY_NAME_MAP = {
    "mon": 0, "t2": 0, "0": 0,
    "tue": 1, "t3": 1, "1": 1,
    "wed": 2, "t4": 2, "2": 2,
    "thu": 3, "t5": 3, "3": 3,
    "fri": 4, "t6": 4, "4": 4,
    "sat": 5, "t7": 5, "5": 5,
    "sun": 6, "cn": 6, "6": 6,
}


def _parse_custom_recurrence_days(rec: str) -> List[int]:
    raw = (rec or "").strip().lower()
    if raw == "weekdays":
        return [0, 1, 2, 3, 4]
    if not raw.startswith("custom:"):
        return []
    body = raw.split(":", 1)[1]
    days: List[int] = []
    for tok in body.split(","):
        t = tok.strip()
        if t in _WEEKDAY_NAME_MAP and _WEEKDAY_NAME_MAP[t] not in days:
            days.append(_WEEKDAY_NAME_MAP[t])
    return sorted(days)


def _is_valid_recurrence(rec: str) -> bool:
    r = (rec or "").strip().lower()
    if r in ("none", "daily", "weekly", "monthly", "weekdays"):
        return True
    if r.startswith("custom:"):
        return len(_parse_custom_recurrence_days(r)) > 0
    return False


def _spawn_next_recurring_todo(conn, todo_row) -> None:
    if not todo_row:
        return
    rec = str(_row_get(todo_row, "recurrence", "none") or "none").strip().lower()
    if not _is_valid_recurrence(rec) or rec == "none":
        return
    try:
        cur_due = datetime.date.fromisoformat(str(todo_row["due_date"] or "")[:10])
    except Exception:
        cur_due = get_vn_today()
    if rec == "daily":
        next_due = cur_due + datetime.timedelta(days=1)
    elif rec == "weekly":
        next_due = cur_due + datetime.timedelta(days=7)
    elif rec == "monthly":
        nm = cur_due.month + 1
        ny = cur_due.year
        if nm > 12:
            nm = 1
            ny += 1
        next_due = datetime.date(ny, nm, min(cur_due.day, calendar.monthrange(ny, nm)[1]))
    else:
        target_days = set(_parse_custom_recurrence_days(rec))
        if not target_days:
            return
        next_due = cur_due + datetime.timedelta(days=1)
        for _ in range(7):
            if next_due.weekday() in target_days:
                break
            next_due = next_due + datetime.timedelta(days=1)

    next_iso = next_due.isoformat()
    c = conn.cursor()
    exists = c.execute("SELECT 1 FROM todos WHERE title = ? AND due_date = ? AND status != 'completed'", (todo_row["title"], next_iso)).fetchone()
    if exists:
        return
    c.execute(
        """
        INSERT INTO todos (title, description, due_date, priority, category, pomodoro_est, recurrence, start_time, duration_min, status, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', CURRENT_TIMESTAMP)
        """,
        (
            todo_row["title"],
            todo_row["description"] or "",
            next_iso,
            todo_row["priority"] or "normal",
            todo_row["category"] or "Công việc",
            todo_row["pomodoro_est"] or 1,
            rec,
            str(_row_get(todo_row, "start_time", "") or ""),
            int(_row_get(todo_row, "duration_min", 0) or 0),
        ),
    )


@app.post("/api/todos")
def create_todo(item: TodoCreate):
    conn = get_db_connection()
    try:
        c = conn.cursor()
        rec = (item.recurrence or "none").strip().lower()
        if not _is_valid_recurrence(rec):
            rec = "none"
        uid = f"{item.title}||{item.due_date}"
        c.execute("DELETE FROM deleted_records WHERE table_name = 'todos' AND record_uid = ?", (uid,))
        c.execute("""
            INSERT INTO todos (title, description, due_date, priority, category, pomodoro_est, recurrence, start_time, duration_min, calendar_event_id, status, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', CURRENT_TIMESTAMP)
        """, (
            item.title, item.description or "", item.due_date, item.priority or "normal",
            item.category or "Công việc", item.pomodoro_est or 1, rec,
            (item.start_time or "").strip(), max(0, int(item.duration_min or 0)),
            (item.calendar_event_id or "").strip(),
        ))
        new_id = c.lastrowid
        conn.commit()
        c.execute("SELECT * FROM todos WHERE id = ?", (new_id,))
        created = dict(c.fetchone())
    finally:
        conn.close()
    sync_manager.broadcast({"event": "data_changed", "tab": "todos", "action": "create", "timestamp": datetime.datetime.now().isoformat()})
    return created

_ALLOWED_TODO_UPDATE_COLS = frozenset({
    "title", "description", "due_date", "priority", "status", "category",
    "pomodoro_est", "pomodoro_done", "recurrence", "start_time", "duration_min", "calendar_event_id",
})


class TodoTimeblockRequest(BaseModel):
    date: Optional[str] = None
    start_time: str
    duration_min: int = 30
    location: Optional[str] = ""


class TodoBulkRequest(BaseModel):
    ids: List[int]
    action: str
    due_date: Optional[str] = None


def _compute_end_time_hhmm(start_hhmm: str, duration_min: int) -> Tuple[str, str]:
    raw = (start_hhmm or "").strip()
    parts = raw.split(":")
    if len(parts) < 2 or not parts[0].isdigit() or not parts[1].isdigit():
        raise HTTPException(status_code=400, detail="start_time must be HH:MM")
    hh = int(parts[0])
    mm = int(parts[1])
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise HTTPException(status_code=400, detail="start_time out of range")
    dur = max(5, min(int(duration_min or 30), 720))
    start_total = hh * 60 + mm
    end_total = min(23 * 60 + 59, start_total + dur)
    return f"{hh:02d}:{mm:02d}", f"{end_total // 60:02d}:{end_total % 60:02d}"


@app.post("/api/todos/bulk")
def bulk_update_todos(payload: TodoBulkRequest):
    action = (payload.action or "").strip().lower()
    if action not in ("complete", "reschedule", "delete"):
        raise HTTPException(status_code=400, detail="action must be complete, reschedule, or delete")
    clean_ids = sorted({int(x) for x in (payload.ids or []) if int(x) > 0})[:200]
    if not clean_ids:
        raise HTTPException(status_code=400, detail="ids must be non-empty")
    if action == "reschedule":
        new_due = (payload.due_date or "").strip()
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", new_due):
            raise HTTPException(status_code=400, detail="Valid due_date (YYYY-MM-DD) is required for reschedule")

    conn = get_db_connection()
    try:
        c = conn.cursor()
        ph = ",".join("?" for _ in clean_ids)
        rows = c.execute(f"SELECT id, title, due_date FROM todos WHERE id IN ({ph})", tuple(clean_ids)).fetchall()
        if not rows:
            return {"status": "ok", "action": action, "affected": 0}
        found_ids = [int(r["id"]) for r in rows]
        stmts: List[Tuple[str, Tuple[Any, ...]]] = []
        if action == "complete":
            for tid in found_ids:
                stmts.append((
                    "UPDATE todos SET status = 'completed', completed_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (tid,),
                ))
        elif action == "reschedule":
            new_due = (payload.due_date or "").strip()
            for tid in found_ids:
                stmts.append((
                    "UPDATE todos SET due_date = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (new_due, tid),
                ))
        elif action == "delete":
            for r in rows:
                uid = f"{r['title']}||{r['due_date']}"
                stmts.append((
                    "INSERT OR REPLACE INTO deleted_records (table_name, record_uid, deleted_at) VALUES ('todos', ?, CURRENT_TIMESTAMP)",
                    (uid,),
                ))
            for tid in found_ids:
                stmts.append(("DELETE FROM todo_subtasks WHERE todo_id = ?", (tid,)))
                stmts.append(("DELETE FROM todos WHERE id = ?", (tid,)))
        exec_chunked_batch(conn, stmts, chunk_size=75)
        affected = len(found_ids)
    finally:
        conn.close()

    sync_manager.broadcast({"event": "data_changed", "tab": "todos", "action": f"bulk_{action}", "affected": affected, "timestamp": datetime.datetime.now().isoformat()})
    return {"status": "ok", "action": action, "affected": affected}


@app.post("/api/todos/{todo_id}/timeblock")
def timeblock_todo(todo_id: int, payload: TodoTimeblockRequest):
    start_norm, end_norm = _compute_end_time_hhmm(payload.start_time, payload.duration_min)
    dur_val = max(5, min(int(payload.duration_min or 30), 720))
    conn = get_db_connection()
    try:
        c = conn.cursor()
        todo = c.execute("SELECT * FROM todos WHERE id = ?", (todo_id,)).fetchone()
        if not todo:
            raise HTTPException(status_code=404, detail="Không tìm thấy việc cần làm")

        target_date = (payload.date or "").strip() or str(todo["due_date"] or "").strip() or get_vn_today().isoformat()
        ev_id = f"todo:{todo_id}"
        loc_val = (payload.location or "").strip()
        desc_val = str(todo["description"] or "")
        title_val = str(todo["title"] or "Task")

        stmts: List[Tuple[str, Tuple[Any, ...]]] = [
            (
                "UPDATE todos SET due_date = ?, start_time = ?, duration_min = ?, calendar_event_id = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (target_date, start_norm, dur_val, ev_id, todo_id),
            ),
            (
                "DELETE FROM deleted_records WHERE table_name = 'calendar_events' AND record_uid = ?",
                (ev_id,),
            ),
            (
                """
                INSERT INTO calendar_events (
                    id, date, start_time, end_time, all_day, title, location, description,
                    color, deleted_at, updated_at
                ) VALUES (?, ?, ?, ?, 0, ?, ?, ?, '#3E5247', '', CURRENT_TIMESTAMP)
                ON CONFLICT(id) DO UPDATE SET
                    date = excluded.date,
                    start_time = excluded.start_time,
                    end_time = excluded.end_time,
                    all_day = 0,
                    title = excluded.title,
                    location = excluded.location,
                    description = excluded.description,
                    deleted_at = '',
                    updated_at = CURRENT_TIMESTAMP
                """,
                (ev_id, target_date, start_norm, end_norm, title_val, loc_val, desc_val),
            ),
        ]
        exec_chunked_batch(conn, stmts, chunk_size=75)
        updated_todo = dict(c.execute("SELECT * FROM todos WHERE id = ?", (todo_id,)).fetchone())
        cal_event = dict(c.execute("SELECT * FROM calendar_events WHERE id = ?", (ev_id,)).fetchone())
    finally:
        conn.close()

    sync_manager.broadcast({"event": "data_changed", "tab": "calendar", "action": "timeblock", "todo_id": todo_id, "event_id": ev_id, "timestamp": datetime.datetime.now().isoformat()})
    return {"status": "ok", "todo": updated_todo, "event": cal_event}


@app.put("/api/todos/{todo_id}")
def update_todo(todo_id: int, item: TodoUpdate):
    payload = item.dict(exclude_unset=True)
    if "title" in payload and not str(payload["title"] or "").strip():
        raise HTTPException(status_code=400, detail="Tiêu đề không được để trống")
    if "priority" in payload and payload["priority"] not in ("urgent", "high", "normal", "low"):
        raise HTTPException(status_code=400, detail="Priority không hợp lệ")
    if "status" in payload and payload["status"] not in ("pending", "in_progress", "completed"):
        raise HTTPException(status_code=400, detail="Status không hợp lệ")
    if "recurrence" in payload and not _is_valid_recurrence(str(payload["recurrence"] or "")):
        raise HTTPException(status_code=400, detail="Recurrence không hợp lệ")

    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT * FROM todos WHERE id = ?", (todo_id,))
        existing = c.fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Không tìm thấy việc cần làm")

        old_uid = f"{existing['title']}||{existing['due_date']}"
        new_title = str(payload.get("title") if "title" in payload else existing["title"]).strip()
        new_due = payload.get("due_date") if payload.get("due_date") is not None else existing["due_date"]
        new_uid = f"{new_title}||{new_due}"
        if old_uid != new_uid:
            c.execute("INSERT OR REPLACE INTO deleted_records (table_name, record_uid) VALUES ('todos', ?)", (old_uid,))
            c.execute("DELETE FROM deleted_records WHERE table_name = 'todos' AND record_uid = ?", (new_uid,))

        updates = []
        params = []
        transitioned_completed = False
        for field, val in payload.items():
            if field not in _ALLOWED_TODO_UPDATE_COLS:
                continue
            if val is None and field in ("title", "due_date", "priority", "status", "category", "recurrence", "pomodoro_est", "pomodoro_done"):
                continue
            updates.append(f"{field} = ?")
            params.append(new_title if field == "title" else val)
            if field == "status" and val == "completed":
                updates.append("completed_at = CURRENT_TIMESTAMP")
                if existing["status"] != "completed":
                    transitioned_completed = True
            elif field == "status" and val != "completed":
                updates.append("completed_at = NULL")

        if updates:
            updates.append("updated_at = CURRENT_TIMESTAMP")
            params.append(todo_id)
            c.execute(f"UPDATE todos SET {', '.join(updates)} WHERE id = ?", params)
            if transitioned_completed:
                _spawn_next_recurring_todo(conn, existing)
            conn.commit()

        c.execute("SELECT * FROM todos WHERE id = ?", (todo_id,))
        updated = dict(c.fetchone())
    finally:
        conn.close()
    sync_manager.broadcast({"event": "data_changed", "tab": "todos", "action": "update", "todo_id": todo_id, "timestamp": datetime.datetime.now().isoformat()})
    return updated

@app.patch("/api/todos/{todo_id}/toggle")
def toggle_todo(todo_id: int):
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT * FROM todos WHERE id = ?", (todo_id,))
        todo = c.fetchone()
        if not todo:
            raise HTTPException(status_code=404, detail="Không tìm thấy việc cần làm")

        new_status = "pending" if todo["status"] == "completed" else "completed"
        if new_status == "completed":
            c.execute("UPDATE todos SET status = 'completed', completed_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (todo_id,))
            _spawn_next_recurring_todo(conn, todo)
        else:
            c.execute("UPDATE todos SET status = 'pending', completed_at = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (todo_id,))

        conn.commit()
        c.execute("SELECT * FROM todos WHERE id = ?", (todo_id,))
        updated = dict(c.fetchone())
    finally:
        conn.close()
    sync_manager.broadcast({"event": "data_changed", "tab": "todos", "todo_id": todo_id, "timestamp": datetime.datetime.now().isoformat()})
    return updated

@app.patch("/api/todos/{todo_id}/status")
def update_todo_status(todo_id: int, item: TodoStatusUpdate):
    if item.status not in ["pending", "in_progress", "completed"]:
        raise HTTPException(status_code=400, detail="Trạng thái không hợp lệ")
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT * FROM todos WHERE id = ?", (todo_id,))
        if not c.fetchone():
            raise HTTPException(status_code=404, detail="Không tìm thấy việc cần làm")

        if item.status == "completed":
            c.execute("UPDATE todos SET status = ?, completed_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (item.status, todo_id))
            todo_row = c.execute("SELECT * FROM todos WHERE id = ?", (todo_id,)).fetchone()
            _spawn_next_recurring_todo(conn, todo_row)
        else:
            c.execute("UPDATE todos SET status = ?, completed_at = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (item.status, todo_id))
        conn.commit()
        c.execute("SELECT * FROM todos WHERE id = ?", (todo_id,))
        updated = dict(c.fetchone())
    finally:
        conn.close()
    sync_manager.broadcast({"event": "data_changed", "tab": "todos", "todo_id": todo_id, "timestamp": datetime.datetime.now().isoformat()})
    return updated

@app.post("/api/todos/{todo_id}/pomodoro-done")
def increment_todo_pomodoro(todo_id: int):
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT * FROM todos WHERE id = ?", (todo_id,))
        if not c.fetchone():
            raise HTTPException(status_code=404, detail="Không tìm thấy việc cần làm")

        c.execute("UPDATE todos SET pomodoro_done = COALESCE(pomodoro_done, 0) + 1, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (todo_id,))
        conn.commit()
        c.execute("SELECT * FROM todos WHERE id = ?", (todo_id,))
        updated = dict(c.fetchone())
    finally:
        conn.close()
    sync_manager.broadcast({"event": "data_changed", "tab": "todos", "action": "pomodoro", "todo_id": todo_id, "timestamp": datetime.datetime.now().isoformat()})
    return updated

@app.delete("/api/todos/completed/clear")
def clear_completed_todos():
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT title, due_date FROM todos WHERE status = 'completed'")
        rows = c.fetchall()
        stmts: List[Tuple[str, Tuple[Any, ...]]] = [
            (
                "INSERT OR REPLACE INTO deleted_records (table_name, record_uid, deleted_at) VALUES ('todos', ?, CURRENT_TIMESTAMP)",
                (f"{row['title']}||{row['due_date']}",),
            )
            for row in rows
        ]
        stmts.append(("DELETE FROM todos WHERE status = 'completed'", ()))
        exec_chunked_batch(conn, stmts, chunk_size=75)
        deleted = len(rows)
    finally:
        conn.close()
    sync_manager.broadcast({"event": "data_changed", "tab": "todos", "action": "clear", "deleted_count": deleted, "timestamp": datetime.datetime.now().isoformat()})
    return {"success": True, "deleted_count": deleted}

@app.delete("/api/todos/{todo_id}")
def delete_todo(todo_id: int):
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT title, due_date FROM todos WHERE id = ?", (todo_id,))
        row = c.fetchone()
        if row:
            uid = f"{row['title']}||{row['due_date']}"
            c.execute("INSERT OR REPLACE INTO deleted_records (table_name, record_uid) VALUES ('todos', ?)", (uid,))
            c.execute("DELETE FROM todos WHERE id = ?", (todo_id,))
        conn.commit()
    finally:
        conn.close()
    sync_manager.broadcast({"event": "data_changed", "tab": "todos", "action": "delete", "todo_id": todo_id, "timestamp": datetime.datetime.now().isoformat()})
    return {"success": True, "message": "Đã xóa việc thành công"}

def _ts_to_vn_date(ts_val: Any) -> str:
    """Convert SQLite UTC timestamp ('YYYY-MM-DD HH:MM:SS' or ISO) to VN_TZ YYYY-MM-DD."""
    s = str(ts_val or "").strip()
    if not s:
        return ""
    try:
        if "T" in s or "+" in s or s.endswith("Z"):
            dt = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
        elif len(s) >= 19:
            dt = datetime.datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=datetime.timezone.utc)
        else:
            return s[:10]
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(VN_TZ).date().isoformat()
    except Exception:
        return s[:10]


@app.get("/api/todos/stats")
def get_todo_stats():
    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT id, due_date, priority, status, category, created_at, completed_at FROM todos"
        ).fetchall()
    finally:
        conn.close()

    today = get_vn_today()
    today_str = today.isoformat()
    seven_days_ago = (today - datetime.timedelta(days=6)).isoformat()

    parsed_rows: List[Dict[str, str]] = []
    cat_counts: Dict[str, int] = {}
    today_completed = 0
    today_pending = 0
    rollover_count = 0
    today_planned = 0
    urgent_count = 0
    week_completed = 0

    for r in rows:
        due = str(r["due_date"] or "")[:10]
        st = str(r["status"] or "pending")
        pri = str(r["priority"] or "normal")
        cat = str(r["category"] or "Personal")
        c_vn = _ts_to_vn_date(r["created_at"])
        comp_vn = _ts_to_vn_date(r["completed_at"])
        parsed_rows.append({"due": due, "status": st, "c_vn": c_vn, "comp_vn": comp_vn})

        cat_counts[cat] = cat_counts.get(cat, 0) + 1
        if pri == "urgent" and st != "completed":
            urgent_count += 1

        is_comp_today = (st == "completed") and (comp_vn == today_str or (not comp_vn and due == today_str))
        if is_comp_today:
            today_completed += 1

        if due and due <= today_str and st != "completed":
            today_pending += 1
        if due and due < today_str and st != "completed":
            rollover_count += 1
        if due == today_str and not (st == "completed" and comp_vn and comp_vn < today_str):
            today_planned += 1

        if st == "completed" and ((comp_vn and comp_vn >= seven_days_ago) or (not comp_vn and due >= seven_days_ago)):
            week_completed += 1

    today_total = today_completed + today_pending
    today_rate = round((today_completed / today_total * 100), 1) if today_total > 0 else 0

    daily_labels: List[str] = []
    completed_series: List[int] = []
    backlog_series: List[int] = []
    new_series: List[int] = []
    created_series: List[int] = []
    day_names = ["T2", "T3", "T4", "T5", "T6", "T7", "CN"]

    for i in range(6, -1, -1):
        d = today - datetime.timedelta(days=i)
        d_str = d.isoformat()
        daily_labels.append(f"{day_names[d.weekday()]} ({d.strftime('%d/%m')})")

        comp_cnt = 0
        back_cnt = 0
        new_cnt = 0
        for item in parsed_rows:
            due = item["due"]
            st = item["status"]
            c_vn = item["c_vn"]
            comp_vn = item["comp_vn"]

            if st == "completed" and (comp_vn == d_str or (not comp_vn and due == d_str)):
                comp_cnt += 1
            if due and due < d_str and (not c_vn or c_vn <= d_str) and (st != "completed" or not comp_vn or comp_vn >= d_str):
                back_cnt += 1
            if due == d_str and (not c_vn or c_vn <= d_str) and not (st == "completed" and comp_vn and comp_vn < d_str):
                new_cnt += 1

        completed_series.append(comp_cnt)
        backlog_series.append(back_cnt)
        new_series.append(new_cnt)
        created_series.append(back_cnt + new_cnt)

    categories_breakdown = [
        {"category": k, "count": v}
        for k, v in sorted(cat_counts.items(), key=lambda kv: -kv[1])
    ]

    return {
        "today_total": today_total,
        "today_completed": today_completed,
        "today_pending": today_pending,
        "today_planned": today_planned,
        "rollover_count": rollover_count,
        "today_rate": today_rate,
        "urgent_count": urgent_count,
        "week_completed": week_completed,
        "chart": {
            "labels": daily_labels,
            "completed": completed_series,
            "backlog": backlog_series,
            "new_tasks": new_series,
            "created": created_series,
        },
        "categories": categories_breakdown,
    }

# =========================================================================
# SECTION 3: HABITS & STREAKS (Habitica)
# =========================================================================

@app.get("/api/habits")
def get_habits(month: Optional[str] = None):
    today = get_vn_today()
    today_str = today.isoformat()

    # Determine target month (YYYY-MM)
    if not month or month == "current":
        month = today.strftime("%Y-%m")

    try:
        year, m_num = map(int, month.split("-"))
    except Exception:
        year, m_num = today.year, today.month
        month = today.strftime("%Y-%m")

    num_days = calendar.monthrange(year, m_num)[1]
    start_date = f"{year:04d}-{m_num:02d}-01"
    end_date = f"{year:04d}-{m_num:02d}-{num_days:02d}"
    first_weekday = datetime.date(year, m_num, 1).weekday()  # 0 = Monday (T2), 6 = Sunday (CN)

    week_start_iso = (today - datetime.timedelta(days=today.weekday())).isoformat()
    week_end_iso = (today + datetime.timedelta(days=(6 - today.weekday()))).isoformat()

    conn = get_db_connection()
    try:
        batch_res = _exec_batch_results(conn, [
            ("SELECT * FROM habits ORDER BY id ASC", ()),
            (
                "SELECT habit_id, date, COALESCE(status, 1) AS status FROM habit_logs WHERE date BETWEEN ? AND ?",
                (start_date, end_date),
            ),
            (
                """
                SELECT date, COUNT(DISTINCT habit_id) as cnt
                FROM habit_logs
                WHERE date IS NOT NULL AND COALESCE(status, 1) = 1
                GROUP BY date
                ORDER BY date ASC
                """,
                (),
            ),
            (
                "SELECT habit_id, COUNT(*) AS cnt FROM habit_logs WHERE date BETWEEN ? AND ? AND COALESCE(status, 1) = 1 GROUP BY habit_id",
                (week_start_iso, week_end_iso),
            ),
        ])
    finally:
        conn.close()

    habits = [dict(row) for row in batch_res[0]]
    month_logs = batch_res[1]
    all_daily_counts = batch_res[2]
    week_done_by_habit: Dict[int, int] = {int(r["habit_id"]): int(r["cnt"] or 0) for r in batch_res[3]}

    # Group month logs by habit_id (storing status 1=done, 2=freeze) and by date in Python
    logs_status_by_habit: Dict[int, Dict[str, int]] = {}
    habits_by_date: Dict[str, set] = {}
    for row in month_logs:
        hid = row["habit_id"]
        d_val = row["date"]
        st_val = int(row["status"] if row["status"] is not None else 1)
        logs_status_by_habit.setdefault(hid, {})[d_val] = st_val
        if st_val == 1:
            habits_by_date.setdefault(d_val, set()).add(hid)

    # Available months derived from grouped daily counts
    available_months = [
        str(row["date"])[:7]
        for row in all_daily_counts
        if row["date"] and len(str(row["date"])) >= 7
    ]
    curr_ym = today.strftime("%Y-%m")
    if curr_ym not in available_months:
        available_months.insert(0, curr_ym)
    prev_ym = (today.replace(day=1) - datetime.timedelta(days=1)).strftime("%Y-%m")
    if prev_ym not in available_months:
        available_months.append(prev_ym)
    available_months = sorted(list(set(available_months)), reverse=True)

    result = []
    for h in habits:
        h_id = h["id"]
        status_map = logs_status_by_habit.get(h_id, {})

        month_days = []
        month_done_cnt = 0
        for d in range(1, num_days + 1):
            d_str = f"{year:04d}-{m_num:02d}-{d:02d}"
            d_obj = datetime.date(year, m_num, d)
            day_status = int(status_map.get(d_str, 0))
            if day_status == 1:
                month_done_cnt += 1
            month_days.append({
                "date": d_str,
                "day": d,
                "weekday": d_obj.weekday(),
                "status": day_status,
                "completed": day_status == 1,
                "frozen": day_status == 2,
                "is_today": d_str == today_str,
                "is_past": d_str < today_str,
                "is_future": d_str > today_str
            })

        target_d = max(1, min(7, int(h.get("target_days") or 7)))
        w_done = int(week_done_by_habit.get(int(h_id), 0))
        h["month_days"] = month_days
        h["month_completed_count"] = month_done_cnt
        h["completed_today"] = status_map.get(today_str, 0) == 1
        h["frozen_today"] = status_map.get(today_str, 0) == 2
        h["target_days"] = target_d
        h["week_done"] = w_done
        h["week_progress_pct"] = min(100, round((w_done / target_d) * 100))
        result.append(h)

    # Monthly Daily Completion curve for Area Chart (computed from grouped month logs)
    chart_labels = []
    chart_completed = []
    for d in range(1, num_days + 1):
        d_str = f"{year:04d}-{m_num:02d}-{d:02d}"
        chart_labels.append(f"{d:02d}/{m_num:02d}")
        chart_completed.append(len(habits_by_date.get(d_str, ())))

    daily_counts_map = {
        str(r["date"]): int(r["cnt"] or 0)
        for r in all_daily_counts
        if r["date"]
    }

    chart_data = {
        "labels": chart_labels,
        "completed": chart_completed,
        "total_habits": len(habits),
        "month_label": f"{calendar.month_abbr[m_num]} {year}",
        "days_in_month": num_days,
        "daily_counts": daily_counts_map,
    }

    # Discipline Streak (>= 75% daily completion rate across all habits)
    total_habits_count = len(habits)
    discipline_max_streak = 0
    discipline_current_streak = 0
    if total_habits_count > 0:
        qualified_dates = []
        for row in all_daily_counts:
            d_val = str(row["date"] or "")
            if not d_val or d_val > today_str:
                continue
            if (row["cnt"] / total_habits_count) >= 0.75:
                try:
                    qualified_dates.append(datetime.date.fromisoformat(d_val))
                except Exception:
                    pass
        qualified_set = set(qualified_dates)
        cur_run = 0
        prev_d = None
        for d_obj in qualified_dates:
            if prev_d is not None and (d_obj - prev_d).days == 1:
                cur_run += 1
            else:
                cur_run = 1
            if cur_run > discipline_max_streak:
                discipline_max_streak = cur_run
            prev_d = d_obj

        chk = today
        if chk not in qualified_set:
            chk = chk - datetime.timedelta(days=1)
        while chk in qualified_set:
            discipline_current_streak += 1
            chk = chk - datetime.timedelta(days=1)

    return {
        "habits": result,
        "selected_month": month,
        "month_label": f"{calendar.month_abbr[m_num]} {year}",
        "available_months": available_months,
        "first_weekday": first_weekday,
        "days_in_month": num_days,
        "chart": chart_data,
        "today_str": today_str,
        "discipline_max_streak": discipline_max_streak,
        "discipline_current_streak": discipline_current_streak
    }

@app.post("/api/habits")
def create_habit(item: HabitCreate):
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("DELETE FROM deleted_records WHERE table_name = 'habits' AND record_uid = ?", (item.name,))
        c.execute("""
            INSERT INTO habits (name, icon, color, target_days, streak, best_streak, updated_at)
            VALUES (?, ?, ?, ?, 0, 0, CURRENT_TIMESTAMP)
        """, (item.name, item.icon or "sparkles", item.color or "#6F7C6B", item.target_days or 7))
        new_id = c.lastrowid
        conn.commit()
        c.execute("SELECT * FROM habits WHERE id = ?", (new_id,))
        habit = dict(c.fetchone())
    finally:
        conn.close()
    sync_manager.broadcast({"event": "data_changed", "tab": "habits", "action": "create", "habit_id": new_id, "timestamp": datetime.datetime.now().isoformat()})
    return habit

class HabitToggleBody(BaseModel):
    date: Optional[str] = None
    status: Optional[int] = None


@app.post("/api/habits/{habit_id}/toggle")
def toggle_habit_log(
    habit_id: int,
    date: Optional[str] = None,
    status: Optional[int] = Query(None),
    body: Optional[HabitToggleBody] = None,
):
    eff_date = date or (body.date if body and body.date else None) or get_vn_today().isoformat()
    eff_status = status if status is not None else (body.status if body else None)
    if eff_status is not None and eff_status not in (0, 1, 2):
        raise HTTPException(status_code=400, detail="status must be 0 (clear), 1 (done), or 2 (freeze)")

    target_date = eff_date
    conn = get_db_connection()
    try:
        c = conn.cursor()

        c.execute("SELECT name, target_days FROM habits WHERE id = ?", (habit_id,))
        h_row = c.fetchone()
        if not h_row:
            raise HTTPException(status_code=404, detail="Không tìm thấy thói quen")
        h_name = h_row["name"]
        target_days = max(1, min(7, int(h_row["target_days"] or 7)))
        log_uid = f"{h_name}||{target_date}"

        c.execute("SELECT id, COALESCE(status, 1) AS status FROM habit_logs WHERE habit_id = ? AND date = ?", (habit_id, target_date))
        existing = c.fetchone()

        if eff_status is None:
            new_status = 0 if (existing and int(existing["status"]) == 1) else 1
        else:
            new_status = int(eff_status)

        if new_status == 0:
            c.execute("DELETE FROM habit_logs WHERE habit_id = ? AND date = ?", (habit_id, target_date))
            c.execute("INSERT OR REPLACE INTO deleted_records (table_name, record_uid, deleted_at) VALUES ('habit_logs', ?, CURRENT_TIMESTAMP)", (log_uid,))
            is_done = False
            is_frozen = False
        else:
            c.execute("DELETE FROM deleted_records WHERE table_name = 'habit_logs' AND record_uid = ?", (log_uid,))
            c.execute(
                "INSERT OR REPLACE INTO habit_logs (habit_id, date, status, created_at) VALUES (?, ?, ?, CURRENT_TIMESTAMP)",
                (habit_id, target_date, new_status),
            )
            is_done = (new_status == 1)
            is_frozen = (new_status == 2)

        c.execute("SELECT date, COALESCE(status, 1) AS status FROM habit_logs WHERE habit_id = ? ORDER BY date DESC", (habit_id,))
        log_rows = c.fetchall()
        done_dates = {str(r["date"]) for r in log_rows if int(r["status"] or 1) == 1}
        freeze_dates = {str(r["date"]) for r in log_rows if int(r["status"] or 0) == 2}

        today_vn = get_vn_today()
        streak = 0
        check_day = today_vn
        if check_day.isoformat() not in done_dates and check_day.isoformat() not in freeze_dates:
            check_day = check_day - datetime.timedelta(days=1)

        while True:
            d_iso = check_day.isoformat()
            if d_iso in done_dates:
                streak += 1
            elif d_iso in freeze_dates:
                pass  # Freeze/rest day preserves streak without incrementing
            else:
                break
            check_day = check_day - datetime.timedelta(days=1)

        week_start_iso = (today_vn - datetime.timedelta(days=today_vn.weekday())).isoformat()
        week_end_iso = (today_vn + datetime.timedelta(days=(6 - today_vn.weekday()))).isoformat()
        week_done = sum(1 for d in done_dates if week_start_iso <= d <= week_end_iso)

        c.execute("SELECT best_streak FROM habits WHERE id = ?", (habit_id,))
        row = c.fetchone()
        best_streak = max(row["best_streak"] if row else 0, streak)

        c.execute("UPDATE habits SET streak = ?, best_streak = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (streak, best_streak, habit_id))
        conn.commit()
    finally:
        conn.close()
    sync_manager.broadcast({
        "event": "data_changed",
        "tab": "habits",
        "habit_id": habit_id,
        "habit_name": h_name,
        "date": target_date,
        "is_done": is_done,
        "is_frozen": is_frozen,
        "status": new_status,
        "timestamp": datetime.datetime.now().isoformat()
    })
    return {
        "success": True,
        "habit_id": habit_id,
        "is_done": is_done,
        "is_frozen": is_frozen,
        "status": new_status,
        "streak": streak,
        "best_streak": best_streak,
        "week_done": week_done,
        "target_days": target_days,
    }

_ALLOWED_HABIT_UPDATE_COLS = frozenset({"name", "icon", "color", "target_days"})


@app.put("/api/habits/{habit_id}")
def update_habit(habit_id: int, item: HabitUpdate):
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT * FROM habits WHERE id = ?", (habit_id,))
        existing = c.fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Không tìm thấy thói quen")

        if item.name and item.name != existing["name"]:
            c.execute("INSERT OR REPLACE INTO deleted_records (table_name, record_uid) VALUES ('habits', ?)", (existing["name"],))
            c.execute("DELETE FROM deleted_records WHERE table_name = 'habits' AND record_uid = ?", (item.name,))

        updates = []
        params = []
        for f, v in item.dict(exclude_unset=True).items():
            if v is not None and f in _ALLOWED_HABIT_UPDATE_COLS:
                updates.append(f"{f} = ?")
                params.append(v)

        if updates:
            updates.append("updated_at = CURRENT_TIMESTAMP")
            params.append(habit_id)
            c.execute(f"UPDATE habits SET {', '.join(updates)} WHERE id = ?", params)
            conn.commit()

        c.execute("SELECT * FROM habits WHERE id = ?", (habit_id,))
        updated = dict(c.fetchone())
    finally:
        conn.close()
    sync_manager.broadcast({"event": "data_changed", "tab": "habits", "action": "update", "habit_id": habit_id, "timestamp": datetime.datetime.now().isoformat()})
    return updated

@app.delete("/api/habits/{habit_id}")
def delete_habit(habit_id: int):
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT name FROM habits WHERE id = ?", (habit_id,))
        row = c.fetchone()
        stmts: List[Tuple[str, Tuple[Any, ...]]] = []
        if row:
            stmts.append(("INSERT OR REPLACE INTO deleted_records (table_name, record_uid) VALUES ('habits', ?)", (row["name"],)))
        stmts.append(("DELETE FROM habit_logs WHERE habit_id = ?", (habit_id,)))
        stmts.append(("DELETE FROM habits WHERE id = ?", (habit_id,)))
        if hasattr(conn, "execute_transaction"):
            conn.execute_transaction(stmts)
        else:
            for sql, params in stmts:
                c.execute(sql, params)
            conn.commit()
    finally:
        conn.close()
    sync_manager.broadcast({"event": "data_changed", "tab": "habits", "action": "delete", "habit_id": habit_id, "timestamp": datetime.datetime.now().isoformat()})
    return {"success": True}

# =========================================================================
# SECTION 5: NOTES & SECOND BRAIN (AppFlowy & Vikunja)
# =========================================================================
# Notes CRUD routes extracted to app/routers/planner.py
# =========================================================================

# =========================================================================
# SECTION 6B: ENGLISH SPEAKING & VOCABULARY TRACKER (SpeakUp)
# =========================================================================

class EnglishScores(BaseModel):
    pronunciation: float = 0
    vocabulary: float = 0
    grammar: float = 0
    fluency: float = 0

class EnglishSessionCreate(BaseModel):
    date: Optional[str] = None
    topic: str = "Daily Speaking Practice"
    duration: Optional[str] = ""
    scores: Optional[EnglishScores] = None
    feedback: Optional[str] = ""
    highlights: Optional[str] = ""
    improvements: Optional[str] = ""
    audio_url: Optional[str] = ""
    newVocab: Optional[list] = None

class EnglishSessionUpdate(BaseModel):
    date: Optional[str] = None
    topic: Optional[str] = None
    duration: Optional[str] = None
    scores: Optional[EnglishScores] = None
    feedback: Optional[str] = None
    highlights: Optional[str] = None
    improvements: Optional[str] = None
    audio_url: Optional[str] = None

class EnglishVocabCreate(BaseModel):
    word: str
    phonetic: Optional[str] = ""
    meaning: Optional[str] = ""
    example: Optional[str] = ""
    context: Optional[str] = ""
    sessionId: Optional[str] = None
    dateAdded: Optional[str] = None
    status: Optional[str] = "new"

class EnglishVocabUpdate(BaseModel):
    word: Optional[str] = None
    phonetic: Optional[str] = None
    meaning: Optional[str] = None
    example: Optional[str] = None
    context: Optional[str] = None
    status: Optional[str] = None

class EnglishImportPayload(BaseModel):
    sessions: list = []
    vocabulary: list = []

def _clamp_eng_score(val) -> float:
    try:
        num = float(val or 0)
    except Exception:
        return 0.0
    if num != num:
        return 0.0
    return max(0.0, min(10.0, round(num * 10) / 10))

def _format_eng_session(row) -> dict:
    return {
        "id": row["id"],
        "date": row["date"],
        "topic": row["topic"],
        "duration": row["duration"] or "",
        "scores": {
            "pronunciation": float(row["pronunciation"] or 0),
            "vocabulary": float(row["vocabulary"] or 0),
            "grammar": float(row["grammar"] or 0),
            "fluency": float(row["fluency"] or 0),
        },
        "feedback": row["feedback"] or "",
        "highlights": row["highlights"] or "",
        "improvements": row["improvements"] or "",
        "audio_url": _row_get(row, "audio_url", ""),
        "createdAt": row["created_at"] or "",
    }

def _format_eng_vocab(row) -> dict:
    return {
        "id": row["id"],
        "word": row["word"],
        "phonetic": row["phonetic"] or "",
        "meaning": row["meaning"] or "",
        "example": row["example"] or "",
        "context": row["context"] or "",
        "sessionId": row["session_id"],
        "dateAdded": row["date_added"],
        "status": row["status"] or "new",
    }

def _get_english_data_dict(conn) -> dict:
    c = conn.cursor()
    c.execute("SELECT * FROM english_sessions ORDER BY date ASC, created_at ASC")
    sessions = [_format_eng_session(r) for r in c.fetchall()]
    c.execute("SELECT * FROM english_vocab ORDER BY created_at DESC, rowid DESC")
    vocabulary = [_format_eng_vocab(r) for r in c.fetchall()]
    return {"sessions": sessions, "vocabulary": vocabulary}

@app.get("/api/english/data")
def get_english_data():
    conn = get_db_connection()
    try:
        return _get_english_data_dict(conn)
    finally:
        conn.close()

@app.post("/api/english/sessions")
def create_english_session(payload: EnglishSessionCreate):
    import uuid
    conn = get_db_connection()
    try:
        c = conn.cursor()
        session_id = str(uuid.uuid4())
        date_str = (payload.date or "").strip() or get_vn_today().isoformat()
        sc = payload.scores or EnglishScores()
        pron = _clamp_eng_score(sc.pronunciation)
        voc = _clamp_eng_score(sc.vocabulary)
        gram = _clamp_eng_score(sc.grammar)
        flu = _clamp_eng_score(sc.fluency)
        now_iso = get_vn_now().isoformat()

        c.execute("DELETE FROM deleted_records WHERE table_name = 'english_sessions' AND record_uid = ?", (session_id,))
        c.execute("""
            INSERT INTO english_sessions (
                id, date, topic, duration, pronunciation, vocabulary, grammar, fluency,
                feedback, highlights, improvements, audio_url, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            session_id, date_str, (payload.topic or "Daily Speaking Practice").strip(),
            (payload.duration or "").strip(), pron, voc, gram, flu,
            (payload.feedback or "").strip(), (payload.highlights or "").strip(),
            (payload.improvements or "").strip(), (payload.audio_url or "").strip(), now_iso, now_iso
        ))

        if isinstance(payload.newVocab, list):
            for item in payload.newVocab:
                if not isinstance(item, dict) or not str(item.get("word") or "").strip():
                    continue
                vid = str(item.get("id") or uuid.uuid4())
                c.execute("""
                    INSERT INTO english_vocab (
                        id, word, phonetic, meaning, example, context,
                        session_id, date_added, status, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'new', ?, ?)
                """, (
                    vid, str(item.get("word")).strip(), str(item.get("phonetic") or "").strip(),
                    str(item.get("meaning") or "").strip(), str(item.get("example") or "").strip(),
                    str(item.get("context") or "").strip(), session_id, date_str, now_iso, now_iso
                ))

        conn.commit()
        c.execute("SELECT * FROM english_sessions WHERE id = ?", (session_id,))
        created = _format_eng_session(c.fetchone())
        data = _get_english_data_dict(conn)
    finally:
        conn.close()

    sync_manager.broadcast({"event": "data_changed", "tab": "english", "action": "create_session", "timestamp": datetime.datetime.now().isoformat()})
    return {"session": created, "data": data}

@app.put("/api/english/sessions/{session_id}")
def update_english_session(session_id: str, payload: EnglishSessionUpdate):
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT * FROM english_sessions WHERE id = ?", (session_id,))
        existing = c.fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Session not found")

        date_str = (payload.date or "").strip() or existing["date"]
        topic = payload.topic.strip() if payload.topic is not None else existing["topic"]
        duration = payload.duration.strip() if payload.duration is not None else existing["duration"]
        if payload.scores is not None:
            pron = _clamp_eng_score(payload.scores.pronunciation)
            voc = _clamp_eng_score(payload.scores.vocabulary)
            gram = _clamp_eng_score(payload.scores.grammar)
            flu = _clamp_eng_score(payload.scores.fluency)
        else:
            pron = existing["pronunciation"]
            voc = existing["vocabulary"]
            gram = existing["grammar"]
            flu = existing["fluency"]
        feedback = payload.feedback.strip() if payload.feedback is not None else existing["feedback"]
        highlights = payload.highlights.strip() if payload.highlights is not None else existing["highlights"]
        improvements = payload.improvements.strip() if payload.improvements is not None else existing["improvements"]
        audio_url = payload.audio_url.strip() if payload.audio_url is not None else _row_get(existing, "audio_url", "")
        now_iso = get_vn_now().isoformat()

        c.execute("""
            UPDATE english_sessions SET
                date = ?, topic = ?, duration = ?, pronunciation = ?, vocabulary = ?,
                grammar = ?, fluency = ?, feedback = ?, highlights = ?, improvements = ?,
                audio_url = ?, updated_at = ?
            WHERE id = ?
        """, (date_str, topic, duration, pron, voc, gram, flu, feedback, highlights, improvements, audio_url, now_iso, session_id))
        conn.commit()
        c.execute("SELECT * FROM english_sessions WHERE id = ?", (session_id,))
        updated = _format_eng_session(c.fetchone())
        data = _get_english_data_dict(conn)
    finally:
        conn.close()

    sync_manager.broadcast({"event": "data_changed", "tab": "english", "action": "update_session", "timestamp": datetime.datetime.now().isoformat()})
    return {"session": updated, "data": data}

@app.delete("/api/english/sessions/{session_id}")
def delete_english_session(session_id: str):
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("INSERT OR REPLACE INTO deleted_records (table_name, record_uid) VALUES ('english_sessions', ?)", (session_id,))
        c.execute("DELETE FROM english_sessions WHERE id = ?", (session_id,))
        conn.commit()
        data = _get_english_data_dict(conn)
    finally:
        conn.close()

    sync_manager.broadcast({"event": "data_changed", "tab": "english", "action": "delete_session", "timestamp": datetime.datetime.now().isoformat()})
    return {"data": data}

@app.post("/api/english/vocab")
def create_english_vocab(payload: EnglishVocabCreate):
    import uuid
    word = (payload.word or "").strip()
    if not word:
        raise HTTPException(status_code=400, detail="Word is required")
    status = payload.status if payload.status in ("new", "practicing", "mastered") else "new"
    conn = get_db_connection()
    try:
        c = conn.cursor()
        vid = str(uuid.uuid4())
        now_iso = get_vn_now().isoformat()
        date_added = (payload.dateAdded or "").strip() or get_vn_today().isoformat()
        c.execute("DELETE FROM deleted_records WHERE table_name = 'english_vocab' AND record_uid = ?", (vid,))
        c.execute("""
            INSERT INTO english_vocab (
                id, word, phonetic, meaning, example, context,
                session_id, date_added, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            vid, word, (payload.phonetic or "").strip(), (payload.meaning or "").strip(),
            (payload.example or "").strip(), (payload.context or "").strip(),
            payload.sessionId, date_added, status, now_iso, now_iso
        ))
        conn.commit()
        c.execute("SELECT * FROM english_vocab WHERE id = ?", (vid,))
        created = _format_eng_vocab(c.fetchone())
        data = _get_english_data_dict(conn)
    finally:
        conn.close()

    sync_manager.broadcast({"event": "data_changed", "tab": "english", "action": "create_vocab", "timestamp": datetime.datetime.now().isoformat()})
    return {"item": created, "data": data}

@app.patch("/api/english/vocab/{vocab_id}")
def update_english_vocab(vocab_id: str, payload: EnglishVocabUpdate):
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT * FROM english_vocab WHERE id = ?", (vocab_id,))
        existing = c.fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Vocabulary item not found")

        word = payload.word.strip() if payload.word is not None else existing["word"]
        phonetic = payload.phonetic.strip() if payload.phonetic is not None else existing["phonetic"]
        meaning = payload.meaning.strip() if payload.meaning is not None else existing["meaning"]
        example = payload.example.strip() if payload.example is not None else existing["example"]
        context = payload.context.strip() if payload.context is not None else existing["context"]
        status = payload.status if payload.status in ("new", "practicing", "mastered") else existing["status"]
        now_iso = get_vn_now().isoformat()

        c.execute("""
            UPDATE english_vocab SET
                word = ?, phonetic = ?, meaning = ?, example = ?, context = ?, status = ?, updated_at = ?
            WHERE id = ?
        """, (word, phonetic, meaning, example, context, status, now_iso, vocab_id))
        conn.commit()
        c.execute("SELECT * FROM english_vocab WHERE id = ?", (vocab_id,))
        updated = _format_eng_vocab(c.fetchone())
        data = _get_english_data_dict(conn)
    finally:
        conn.close()

    sync_manager.broadcast({"event": "data_changed", "tab": "english", "action": "update_vocab", "timestamp": datetime.datetime.now().isoformat()})
    return {"item": updated, "data": data}

@app.delete("/api/english/vocab/{vocab_id}")
def delete_english_vocab(vocab_id: str):
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("INSERT OR REPLACE INTO deleted_records (table_name, record_uid) VALUES ('english_vocab', ?)", (vocab_id,))
        c.execute("DELETE FROM english_vocab WHERE id = ?", (vocab_id,))
        conn.commit()
        data = _get_english_data_dict(conn)
    finally:
        conn.close()

    sync_manager.broadcast({"event": "data_changed", "tab": "english", "action": "delete_vocab", "timestamp": datetime.datetime.now().isoformat()})
    return {"data": data}

@app.post("/api/english/import")
def import_english_data(payload: EnglishImportPayload):
    import uuid
    conn = get_db_connection()
    try:
        c = conn.cursor()
        now_iso = get_vn_now().isoformat()
        for s in payload.sessions:
            if not isinstance(s, dict):
                continue
            sid = str(s.get("id") or uuid.uuid4())
            sc = s.get("scores") or {}
            c.execute("DELETE FROM deleted_records WHERE table_name = 'english_sessions' AND record_uid = ?", (sid,))
            c.execute("""
                INSERT INTO english_sessions (
                    id, date, topic, duration, pronunciation, vocabulary, grammar, fluency,
                    feedback, highlights, improvements, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    date = excluded.date, topic = excluded.topic, duration = excluded.duration,
                    pronunciation = excluded.pronunciation, vocabulary = excluded.vocabulary,
                    grammar = excluded.grammar, fluency = excluded.fluency,
                    feedback = excluded.feedback, highlights = excluded.highlights,
                    improvements = excluded.improvements, updated_at = excluded.updated_at
            """, (
                sid, str(s.get("date") or get_vn_today().isoformat()),
                str(s.get("topic") or "Daily Speaking Practice").strip(),
                str(s.get("duration") or "").strip(),
                _clamp_eng_score(sc.get("pronunciation")), _clamp_eng_score(sc.get("vocabulary")),
                _clamp_eng_score(sc.get("grammar")), _clamp_eng_score(sc.get("fluency")),
                str(s.get("feedback") or "").strip(), str(s.get("highlights") or "").strip(),
                str(s.get("improvements") or "").strip(),
                str(s.get("createdAt") or now_iso), now_iso
            ))
        for v in payload.vocabulary:
            if not isinstance(v, dict) or not str(v.get("word") or "").strip():
                continue
            vid = str(v.get("id") or uuid.uuid4())
            st = v.get("status") if v.get("status") in ("new", "practicing", "mastered") else "new"
            c.execute("DELETE FROM deleted_records WHERE table_name = 'english_vocab' AND record_uid = ?", (vid,))
            c.execute("""
                INSERT INTO english_vocab (
                    id, word, phonetic, meaning, example, context,
                    session_id, date_added, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    word = excluded.word, phonetic = excluded.phonetic, meaning = excluded.meaning,
                    example = excluded.example, context = excluded.context,
                    session_id = excluded.session_id, date_added = excluded.date_added,
                    status = excluded.status, updated_at = excluded.updated_at
            """, (
                vid, str(v.get("word")).strip(), str(v.get("phonetic") or "").strip(),
                str(v.get("meaning") or "").strip(), str(v.get("example") or "").strip(),
                str(v.get("context") or "").strip(), v.get("sessionId"),
                str(v.get("dateAdded") or get_vn_today().isoformat()), st, now_iso, now_iso
            ))
        conn.commit()
        data = _get_english_data_dict(conn)
    finally:
        conn.close()

    sync_manager.broadcast({"event": "data_changed", "tab": "english", "action": "import", "timestamp": datetime.datetime.now().isoformat()})
    return {"data": data}

class EnglishPassageRequest(BaseModel):
    topic: Optional[str] = ""
    level: Optional[str] = "B1-B2"

def _load_settings_keys(keys: Tuple[str, ...]) -> Dict[str, str]:
    conn = get_db_connection()
    try:
        placeholders = ",".join("?" for _ in keys)
        rows = conn.execute(
            f"SELECT key, value FROM settings WHERE key IN ({placeholders})",
            keys,
        ).fetchall()
        return {str(r["key"]): str(r["value"] or "").strip() for r in rows}
    finally:
        conn.close()


@app.post("/api/english/generate-passage")
async def generate_english_passage_endpoint(payload: Optional[EnglishPassageRequest] = None):
    from app.ai.speaking_assessor import generate_reading_passage

    openrouter_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not openrouter_key or not gemini_key:
        db_vals = await asyncio.to_thread(_load_settings_keys, ("openrouter_api_key", "gemini_api_key"))
        if not openrouter_key:
            openrouter_key = db_vals.get("openrouter_api_key", "")
        if not gemini_key:
            gemini_key = db_vals.get("gemini_api_key", "")

    if not openrouter_key and not gemini_key:
        raise HTTPException(status_code=400, detail="Chưa cấu hình OPENROUTER_API_KEY hoặc GEMINI_API_KEY.")

    topic = (payload.topic if payload else "") or ""
    level = (payload.level if payload else "") or "B1-B2"
    try:
        return await asyncio.to_thread(
            generate_reading_passage,
            topic,
            level,
            gemini_key,
            openrouter_key,
        )
    except Exception as ex:
        logger.exception(f"[GeneratePassage] Failed: {ex}")
        raise HTTPException(status_code=500, detail=f"Không tạo được đoạn đọc: {ex}")

@app.post("/api/assess-speaking")
async def assess_speaking_endpoint(
    file: UploadFile = File(...),
    topic: str = Form(""),
    question: str = Form(""),
    reference_text: str = Form(""),
):
    import tempfile
    from app.ai.speaking_assessor import assess_speaking_file, upload_audio_to_gdrive

    openrouter_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    groq_key = os.environ.get("GROQ_API_KEY", "").strip()
    gdrive_webhook = os.environ.get("GDRIVE_WEBHOOK_URL", "").strip()
    if not openrouter_key or not gemini_key or not groq_key or not gdrive_webhook:
        db_vals = await asyncio.to_thread(
            _load_settings_keys,
            ("openrouter_api_key", "gemini_api_key", "groq_api_key", "gdrive_webhook_url"),
        )
        if not openrouter_key:
            openrouter_key = db_vals.get("openrouter_api_key", "")
        if not gemini_key:
            gemini_key = db_vals.get("gemini_api_key", "")
        if not groq_key:
            groq_key = db_vals.get("groq_api_key", "")
        if not gdrive_webhook:
            gdrive_webhook = db_vals.get("gdrive_webhook_url", "")

    if not openrouter_key and not gemini_key:
        raise HTTPException(
            status_code=400,
            detail="Chưa cấu hình OPENROUTER_API_KEY hoặc GEMINI_API_KEY trong biến môi trường Render hoặc Cài đặt."
        )

    audio_bytes = await _read_upload_bounded(file, 25 * 1024 * 1024, "File ghi âm vượt quá giới hạn 25MB.")
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="File ghi âm bị rỗng.")

    orig_name = (file.filename or "recording.webm").strip()
    _, ext = os.path.splitext(orig_name)
    if ext.lower() not in (".webm", ".wav", ".ogg", ".mp3", ".m4a", ".aac", ".flac"):
        ext = ".webm"

    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
            tmp.write(audio_bytes)
            tmp_path = tmp.name

        assess_coro = asyncio.to_thread(
            assess_speaking_file,
            tmp_path,
            gemini_key,
            (topic or "").strip(),
            (question or "").strip(),
            openrouter_key,
            "",
            groq_key,
            (reference_text or "").strip(),
        )
        if gdrive_webhook:
            drive_coro = asyncio.to_thread(
                upload_audio_to_gdrive,
                audio_bytes,
                orig_name,
                file.content_type or "audio/webm",
                gdrive_webhook,
                (topic or "").strip(),
            )
            result, drive_res = await asyncio.gather(assess_coro, drive_coro)
        else:
            result = await assess_coro
            drive_res = {"saved": False, "error": "not_configured"}

        result["drive"] = drive_res
        return result
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except HTTPException:
        raise
    except Exception as ex:
        logger.exception(f"[AssessSpeaking] Failed: {ex}")
        raise HTTPException(status_code=500, detail=f"Lỗi phân tích phát âm: {ex}")
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass


@app.post("/api/english/upload-drive")
async def upload_english_drive_endpoint(
    file: UploadFile = File(...),
    topic: str = Form(""),
):
    from app.ai.speaking_assessor import upload_audio_to_gdrive

    gdrive_webhook = os.environ.get("GDRIVE_WEBHOOK_URL", "").strip()
    if not gdrive_webhook:
        db_vals = await asyncio.to_thread(_load_settings_keys, ("gdrive_webhook_url",))
        gdrive_webhook = db_vals.get("gdrive_webhook_url", "")

    if not gdrive_webhook:
        raise HTTPException(status_code=400, detail="Chưa cấu hình GDRIVE_WEBHOOK_URL trong Render Environment.")

    audio_bytes = await _read_upload_bounded(file, 25 * 1024 * 1024, "File ghi âm vượt quá giới hạn 25MB.")
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="File ghi âm bị rỗng.")

    return await asyncio.to_thread(
        upload_audio_to_gdrive,
        audio_bytes,
        file.filename or "recording.webm",
        file.content_type or "audio/webm",
        gdrive_webhook,
        (topic or "").strip(),
    )

# =========================================================================
# SECTION 7: TWO-WAY CLOUD RUN SYNC
# =========================================================================

def _export_gist_backup_data() -> Dict[str, Any]:
    """Bounded export for Gist cold backups (strips bulky re-derivable blobs) so Render stays well below 512 MB RAM."""
    data = export_sync_data(location_days=30, max_location_rows=5000)
    for hm in data.get("health_metrics") or []:
        if isinstance(hm, dict) and hm.get("raw_json"):
            hm["raw_json"] = ""
    for hw in data.get("health_workouts") or []:
        if isinstance(hw, dict) and hw.get("streams_json"):
            hw["streams_json"] = ""
    return data


@app.get("/api/sync/export-data")
def export_sync_data(
    since: Optional[str] = None,
    location_days: Optional[int] = None,
    max_location_rows: Optional[int] = None,
):
    since_norm = _norm_sync_ts(since) if since else ""

    def _filter_since(
        rows: List[Dict[str, Any]],
        ts_keys: Tuple[str, ...] = ("updated_at", "created_at", "ended_at", "deleted_at", "date"),
    ) -> List[Dict[str, Any]]:
        if not since_norm:
            return rows
        out: List[Dict[str, Any]] = []
        for r in rows:
            best_raw = None
            for k in ts_keys:
                if r.get(k):
                    best_raw = r.get(k)
                    break
            if not best_raw:
                out.append(r)
                continue
            cmp_ts = _norm_sync_ts(best_raw)
            if cmp_ts and cmp_ts >= since_norm:
                out.append(r)
        return out

    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT * FROM transactions")
        transactions = _filter_since([dict(r) for r in c.fetchall()])

        c.execute("SELECT * FROM todos")
        todos = _filter_since([dict(r) for r in c.fetchall()])

        c.execute("SELECT * FROM habits")
        habits = _filter_since([dict(r) for r in c.fetchall()])

        c.execute("""
            SELECT hl.*, h.name as habit_name 
            FROM habit_logs hl 
            LEFT JOIN habits h ON hl.habit_id = h.id
        """)
        habit_logs = _filter_since([dict(r) for r in c.fetchall()], ("date",))

        c.execute("SELECT * FROM journal_entries")
        journal_entries = _filter_since([dict(r) for r in c.fetchall()])

        c.execute("SELECT * FROM notes")
        notes = _filter_since([dict(r) for r in c.fetchall()])

        c.execute("SELECT * FROM english_sessions")
        english_sessions = _filter_since([dict(r) for r in c.fetchall()])

        c.execute("SELECT * FROM english_vocab")
        english_vocab = _filter_since([dict(r) for r in c.fetchall()])

        c.execute("SELECT * FROM subscriptions")
        subscriptions = _filter_since([dict(r) for r in c.fetchall()])

        c.execute("SELECT * FROM category_budgets")
        category_budgets = _filter_since([dict(r) for r in c.fetchall()])

        c.execute("SELECT * FROM calendar_events")
        calendar_events = _filter_since([dict(r) for r in c.fetchall()])

        c.execute("SELECT * FROM debts")
        debts = _filter_since([dict(r) for r in c.fetchall()])

        def _safe_fetch_all(tbl: str) -> list:
            try:
                c.execute(f"SELECT * FROM {tbl}")
                return _filter_since([dict(r) for r in c.fetchall()])
            except Exception:
                return []

        if location_days is not None or max_location_rows is not None:
            try:
                loc_clauses = []
                loc_params: List[Any] = []
                if location_days is not None:
                    loc_cutoff = (get_vn_now().date() - datetime.timedelta(days=max(1, int(location_days)))).isoformat()
                    loc_clauses.append("date >= ?")
                    loc_params.append(loc_cutoff)
                loc_sql = "SELECT * FROM location_points"
                if loc_clauses:
                    loc_sql += " WHERE " + " AND ".join(loc_clauses)
                loc_sql += " ORDER BY tst DESC"
                if max_location_rows is not None:
                    loc_sql += " LIMIT ?"
                    loc_params.append(max(1, int(max_location_rows)))
                c.execute(loc_sql, tuple(loc_params))
                location_points = _filter_since([dict(r) for r in c.fetchall()])
            except Exception as _exc:
                logger.debug("Bounded location_points export failed: %s", _exc)
                location_points = []
        else:
            location_points = _safe_fetch_all("location_points")
        saved_places = _safe_fetch_all("saved_places")
        daily_activity_logs = _safe_fetch_all("daily_activity_logs")
        hust_profile = _safe_fetch_all("hust_profile")
        hust_courses = _safe_fetch_all("hust_courses")
        hust_exams = _safe_fetch_all("hust_exams")
        subscription_renewals = _safe_fetch_all("subscription_renewals")
        health_metrics = _safe_fetch_all("health_metrics")
        user_rules = _safe_fetch_all("user_rules")
        user_profile_facts = _safe_fetch_all("user_profile_facts")
        entity_aliases = _safe_fetch_all("entity_aliases")
        category_rules = _safe_fetch_all("category_rules")
        dismissed_refund_pairs = _safe_fetch_all("dismissed_refund_pairs")
        ai_reviews = _safe_fetch_all("ai_reviews")
        accounts = _safe_fetch_all("accounts")
        savings_goals = _safe_fetch_all("savings_goals")
        try:
            c.execute("""
                SELECT ts.*, t.title AS todo_title, t.due_date AS todo_due_date
                FROM todo_subtasks ts
                LEFT JOIN todos t ON ts.todo_id = t.id
            """)
            todo_subtasks = _filter_since([dict(r) for r in c.fetchall()])
        except Exception:
            todo_subtasks = _safe_fetch_all("todo_subtasks")
        focus_sessions = _safe_fetch_all("focus_sessions")
        extra_tables = export_extra_sync_tables(c, since=since_norm or None, ts_norm_fn=_norm_sync_ts)

        # Clean up and exclude any stale tombstones for habits that are actively logged
        active_habit_log_uids = {f"{r['habit_name']}||{r['date']}" for r in habit_logs if r.get('habit_name') and r.get('date')}
        all_del = _filter_since(
            [dict(r) for r in c.execute("SELECT table_name, record_uid, deleted_at FROM deleted_records").fetchall()],
            ("deleted_at",),
        )
        deleted_records = [r for r in all_del if not (r['table_name'] == 'habit_logs' and r['record_uid'] in active_habit_log_uids)]

        return {
            "timestamp": datetime.datetime.now().isoformat(),
            "since": since_norm,
            "delta": bool(since_norm),
            "deleted_records": deleted_records,
            "transactions": transactions,
            "todos": todos,
            "habits": habits,
            "habit_logs": habit_logs,
            "journal_entries": journal_entries,
            "notes": notes,
            "english_sessions": english_sessions,
            "english_vocab": english_vocab,
            "subscriptions": subscriptions,
            "category_budgets": category_budgets,
            "calendar_events": calendar_events,
            "debts": debts,
            "location_points": location_points,
            "saved_places": saved_places,
            "daily_activity_logs": daily_activity_logs,
            "hust_profile": hust_profile,
            "hust_courses": hust_courses,
            "hust_exams": hust_exams,
            "subscription_renewals": subscription_renewals,
            "health_metrics": health_metrics,
            "user_rules": user_rules,
            "user_profile_facts": user_profile_facts,
            "entity_aliases": entity_aliases,
            "category_rules": category_rules,
            "dismissed_refund_pairs": dismissed_refund_pairs,
            "ai_reviews": ai_reviews,
            "accounts": accounts,
            "savings_goals": savings_goals,
            "todo_subtasks": todo_subtasks,
            "focus_sessions": focus_sessions,
            **extra_tables,
        }
    finally:
        conn.close()

def _import_ai_intelligence_sync_tables(conn: Any, payload: dict, utc_now: str) -> int:
    """Idempotently sync user_profile_facts, entity_aliases, category_rules, dismissed_refund_pairs, and ai_reviews."""
    stmts: List[Tuple[str, Tuple[Any, ...]]] = []
    c = conn.cursor()

    facts = payload.get("user_profile_facts") or []
    if facts:
        try:
            existing_facts = {
                str(r["fact_key"]): dict(r)
                for r in c.execute("SELECT fact_key, fact_value, category, updated_at FROM user_profile_facts").fetchall()
            }
            for f in facts:
                fk = str(f.get("fact_key") or "").strip()
                fv = str(f.get("fact_value") or "").strip()
                if not fk or not fv:
                    continue
                fcat = str(f.get("category") or "general")
                fconf = float(f.get("confidence") or 0.9)
                fsrc = str(f.get("source") or "distill")
                rem_up = _norm_sync_ts(f.get("updated_at")) or utc_now
                ex = existing_facts.get(fk)
                if not ex or (_norm_sync_ts(ex.get("updated_at")) < rem_up and (ex.get("fact_value") != fv or ex.get("category") != fcat)):
                    stmts.append((
                        """
                        INSERT INTO user_profile_facts (fact_key, category, fact_value, confidence, source, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT(fact_key) DO UPDATE SET
                            category = excluded.category,
                            fact_value = excluded.fact_value,
                            confidence = excluded.confidence,
                            source = excluded.source,
                            updated_at = excluded.updated_at
                        """,
                        (fk, fcat, fv, fconf, fsrc, rem_up),
                    ))
                    existing_facts[fk] = {"fact_key": fk, "fact_value": fv, "category": fcat, "updated_at": rem_up}
        except Exception:
            pass

    aliases = payload.get("entity_aliases") or []
    if aliases:
        try:
            existing_aliases = {
                str(r["alias"]): dict(r)
                for r in c.execute("SELECT alias, canonical_name, entity_type, notes, updated_at FROM entity_aliases").fetchall()
            }
            for al in aliases:
                ak = str(al.get("alias") or "").strip()
                ac = str(al.get("canonical_name") or "").strip()
                if not ak or not ac:
                    continue
                at = str(al.get("entity_type") or "person")
                an = str(al.get("notes") or "")
                rem_up = _norm_sync_ts(al.get("updated_at")) or utc_now
                ex = existing_aliases.get(ak)
                if not ex or (_norm_sync_ts(ex.get("updated_at")) < rem_up and (ex.get("canonical_name") != ac or ex.get("entity_type") != at or ex.get("notes") != an)):
                    stmts.append((
                        """
                        INSERT INTO entity_aliases (alias, canonical_name, entity_type, notes, updated_at)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(alias) DO UPDATE SET
                            canonical_name = excluded.canonical_name,
                            entity_type = excluded.entity_type,
                            notes = excluded.notes,
                            updated_at = excluded.updated_at
                        """,
                        (ak, ac, at, an, rem_up),
                    ))
                    existing_aliases[ak] = {"alias": ak, "canonical_name": ac, "entity_type": at, "notes": an, "updated_at": rem_up}
        except Exception:
            pass

    cat_rules = payload.get("category_rules") or []
    if cat_rules:
        try:
            existing_rules = {
                str(r["pattern"]): dict(r)
                for r in c.execute("SELECT pattern, category, hit_count, updated_at FROM category_rules").fetchall()
            }
            for cr in cat_rules:
                pat = str(cr.get("pattern") or "").strip()
                cat = str(cr.get("category") or "").strip()
                if not pat or not cat:
                    continue
                hits = max(1, int(cr.get("hit_count") or 1))
                rem_up = _norm_sync_ts(cr.get("updated_at")) or utc_now
                ex = existing_rules.get(pat)
                if not ex or (_norm_sync_ts(ex.get("updated_at")) < rem_up and (ex.get("category") != cat or int(ex.get("hit_count") or 1) < hits)):
                    stmts.append((
                        """
                        INSERT INTO category_rules (pattern, category, hit_count, updated_at)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT(pattern) DO UPDATE SET
                            category = excluded.category,
                            hit_count = MAX(category_rules.hit_count, excluded.hit_count),
                            updated_at = excluded.updated_at
                        """,
                        (pat, cat, hits, rem_up),
                    ))
                    existing_rules[pat] = {"pattern": pat, "category": cat, "hit_count": hits, "updated_at": rem_up}
        except Exception:
            pass

    dis_pairs = payload.get("dismissed_refund_pairs") or []
    if dis_pairs:
        try:
            existing_pairs = {
                (int(r["income_id"]), int(r["expense_id"]))
                for r in c.execute("SELECT income_id, expense_id FROM dismissed_refund_pairs").fetchall()
            }
            for dp in dis_pairs:
                if dp.get("income_id") is None or dp.get("expense_id") is None:
                    continue
                pk = (int(dp["income_id"]), int(dp["expense_id"]))
                if pk not in existing_pairs:
                    existing_pairs.add(pk)
                    stmts.append((
                        "INSERT OR IGNORE INTO dismissed_refund_pairs (income_id, expense_id, created_at) VALUES (?, ?, ?)",
                        (pk[0], pk[1], _norm_sync_ts(dp.get("created_at")) or utc_now),
                    ))
        except Exception:
            pass

    reviews = payload.get("ai_reviews") or []
    if reviews:
        try:
            existing_revs = {
                (str(r["period_type"]), str(r["period_key"]))
                for r in c.execute("SELECT period_type, period_key FROM ai_reviews").fetchall()
            }
            for rv in reviews:
                pt = str(rv.get("period_type") or "").strip()
                pk = str(rv.get("period_key") or "").strip()
                stxt = str(rv.get("summary_text") or "").strip()
                if not pt or not pk or not stxt or (pt, pk) in existing_revs:
                    continue
                existing_revs.add((pt, pk))
                stmts.append((
                    """
                    INSERT OR IGNORE INTO ai_reviews (period_type, period_key, summary_text, metrics_json, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (pt, pk, stxt, str(rv.get("metrics_json") or "{}"), _norm_sync_ts(rv.get("created_at")) or utc_now),
                ))
        except Exception:
            pass

    if not stmts:
        return 0
    return exec_chunked_batch(conn, stmts, chunk_size=75)


@app.post("/api/sync/import-data")
def import_sync_data(payload: dict):
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid sync payload")
    conn = get_db_connection()
    changes_count = 0
    utc_now = _utc_now_str()
    try:
        c = conn.cursor()

        # Prefetch all needed sync lookup tables in a single batched pipeline round-trip
        pre_res = _exec_batch_results(conn, [
            ("SELECT id, name, streak, best_streak, updated_at FROM habits", ()),
            ("SELECT h.name, hl.date FROM habit_logs hl JOIN habits h ON hl.habit_id = h.id WHERE hl.status = 1", ()),
            ("SELECT table_name, record_uid FROM deleted_records", ()),
            (
                "SELECT id, date, month, week, type, amount, category, description, raw_description, "
                "COALESCE(note, '') AS note, COALESCE(receipt_url, '') AS receipt_url, "
                "ref_no, balance, is_manual_category, updated_at, created_at FROM transactions",
                (),
            ),
            (
                "SELECT id, title, due_date, status, description, priority, category, pomodoro_est, "
                "pomodoro_done, recurrence, updated_at, created_at FROM todos",
                (),
            ),
            ("SELECT id, date, title, mood, gratitude, improvement, content, updated_at FROM journal_entries", ()),
            ("SELECT id, title, content, category, is_pinned, color, updated_at FROM notes", ()),
            ("SELECT id, updated_at FROM english_sessions", ()),
            ("SELECT id, updated_at FROM english_vocab", ()),
            ("SELECT id, name, start_date, updated_at FROM subscriptions", ()),
            ("SELECT subscription_id, renewed_date, amount FROM subscription_renewals", ()),
            ("SELECT category FROM category_budgets", ()),
            ("SELECT tst, lat, lon FROM location_points", ()),
            ("SELECT date, time, content FROM daily_activity_logs", ()),
            (
                "SELECT id, date, steps, sleep_minutes, bed_time, wake_time, resting_hr, avg_hr, "
                "active_calories, distance_km, workout_minutes, water_ml, COALESCE(weight_kg, 0) AS weight_kg, "
                "COALESCE(spo2_avg, 0) AS spo2_avg, COALESCE(hrv_ms, 0) AS hrv_ms, COALESCE(stress_avg, 0) AS stress_avg, "
                "COALESCE(vo2max, 0) AS vo2max, COALESCE(nap_minutes, 0) AS nap_minutes, hr_series, steps_series, "
                "calories_series, sleep_stages, ai_review, source, raw_json, updated_at FROM health_metrics",
                (),
            ),
            ("SELECT LOWER(course_name) AS cn, exam_type, date, start_time FROM hust_exams", ()),
            ("SELECT id, updated_at FROM calendar_events", ()),
            ("SELECT id, person, amount, direction, COALESCE(created_at, '') AS created_at, COALESCE(note, '') AS note, updated_at FROM debts", ()),
        ])

        habits_by_name: Dict[str, Dict[str, Any]] = {}
        local_habit_name_to_id: Dict[str, int] = {}
        for r in pre_res[0]:
            d = dict(r)
            habits_by_name[d["name"]] = d
            local_habit_name_to_id[d["name"]] = int(d["id"])
        valid_local_habit_ids = set(local_habit_name_to_id.values())

        active_local_habit_logs = {f"{row['name']}||{row['date']}" for row in pre_res[1]}
        del_records = {(row["table_name"], row["record_uid"]) for row in pre_res[2]}

        tx_by_ref: Dict[str, List[Dict[str, Any]]] = {}
        tx_by_nat: Dict[Tuple[str, float, str, str, str], Dict[str, Any]] = {}
        for r in pre_res[3]:
            d = dict(r)
            rn = str(d.get("ref_no") or "").strip()
            if rn:
                tx_by_ref.setdefault(rn, []).append(d)
            nat_k = (str(d.get("date") or ""), float(d.get("amount") or 0), str(d.get("type") or ""), str(d.get("description") or ""), rn)
            tx_by_nat.setdefault(nat_k, d)

        todos_by_key: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for r in pre_res[4]:
            d = dict(r)
            todos_by_key[(str(d.get("title") or ""), str(d.get("due_date") or ""))] = d

        journal_by_date: Dict[str, Dict[str, Any]] = {str(r["date"] or ""): dict(r) for r in pre_res[5]}
        notes_by_title: Dict[str, Dict[str, Any]] = {str(r["title"] or ""): dict(r) for r in pre_res[6]}
        eng_sess_by_id: Dict[str, Dict[str, Any]] = {str(r["id"] or ""): dict(r) for r in pre_res[7]}
        eng_vocab_by_id: Dict[str, Dict[str, Any]] = {str(r["id"] or ""): dict(r) for r in pre_res[8]}

        subs_by_key: Dict[Tuple[str, str], Dict[str, Any]] = {}
        target_sub_id_by_key: Dict[Tuple[str, str], int] = {}
        for r in pre_res[9]:
            d = dict(r)
            s_key = (str(d.get("name") or ""), str(d.get("start_date") or ""))
            subs_by_key[s_key] = d
            target_sub_id_by_key[s_key] = int(d["id"])

        renewals_by_sub_date: Dict[Tuple[int, str], List[float]] = {}
        for r in pre_res[10]:
            renewals_by_sub_date.setdefault((int(r["subscription_id"]), str(r["renewed_date"] or "")), []).append(float(r["amount"] or 0))

        existing_budgets = {str(r["category"] or "") for r in pre_res[11]}
        existing_loc_pts = {(int(r["tst"]), float(r["lat"]), float(r["lon"])) for r in pre_res[12]}
        existing_act_logs = {(str(r["date"] or ""), str(r["time"] or ""), str(r["content"] or "")) for r in pre_res[13]}
        hm_by_date: Dict[str, Dict[str, Any]] = {str(r["date"] or ""): dict(r) for r in pre_res[14]}
        existing_exams = {(str(r["cn"] or ""), str(r["exam_type"] or ""), str(r["date"] or ""), str(r["start_time"] or "")) for r in pre_res[15]}
        cal_by_id: Dict[str, Dict[str, Any]] = {str(r["id"] or ""): dict(r) for r in pre_res[16]}

        debts_by_created: Dict[Tuple[str, float, str, str], Dict[str, Any]] = {}
        debts_by_note: Dict[Tuple[str, float, str, str], Dict[str, Any]] = {}
        for r in pre_res[17]:
            d = dict(r)
            p_k = str(d.get("person") or "")
            a_k = float(d.get("amount") or 0)
            dir_k = str(d.get("direction") or "owed_to_me")
            if d.get("created_at"):
                debts_by_created[(p_k, a_k, dir_k, str(d["created_at"]))] = d
            debts_by_note[(p_k, a_k, dir_k, str(d.get("note") or ""))] = d

        remote_habit_id_to_name = {
            h.get("id"): h.get("name")
            for h in (payload.get("habits") or [])
            if h.get("id") and h.get("name")
        }

        active_incoming_habit_logs = set()
        for hl in (payload.get("habit_logs") or []):
            h_name = hl.get("habit_name") or remote_habit_id_to_name.get(hl.get("habit_id"))
            dt = hl.get("date")
            if h_name and dt and hl.get("status", 1) == 1:
                active_incoming_habit_logs.add(f"{h_name}||{dt}")

        incoming_todos_map = {
            f"{t.get('title')}||{t.get('due_date')}": t.get("updated_at") or t.get("created_at") or ""
            for t in (payload.get("todos") or []) if t.get("title") and t.get("due_date")
        }

        # 0. Sync and apply tombstones (deleted records) across ALL synced tables
        tomb_stmts: List[Tuple[str, Tuple[Any, ...]]] = []
        for dr in (payload.get("deleted_records") or []):
            t_name = dr.get("table_name")
            uid = dr.get("record_uid")
            deleted_at = _norm_sync_ts(dr.get("deleted_at")) or utc_now
            if not t_name or not uid:
                continue

            if t_name == "habit_logs":
                if uid in active_incoming_habit_logs:
                    if ("habit_logs", uid) in del_records:
                        tomb_stmts.append(("DELETE FROM deleted_records WHERE table_name = 'habit_logs' AND record_uid = ?", (uid,)))
                        del_records.discard(("habit_logs", uid))
                    continue
                parts = uid.split("||", 1)
                if len(parts) == 2:
                    h_id = local_habit_name_to_id.get(parts[0])
                    if h_id and uid in active_local_habit_logs:
                        tomb_stmts.append(("DELETE FROM habit_logs WHERE habit_id = ? AND date = ?", (h_id, parts[1])))
                        active_local_habit_logs.discard(uid)
                        changes_count += 1
                if ("habit_logs", uid) not in del_records:
                    tomb_stmts.append(("INSERT OR REPLACE INTO deleted_records (table_name, record_uid, deleted_at) VALUES (?, ?, ?)", (t_name, uid, deleted_at)))
                    del_records.add((t_name, uid))
                continue

            if t_name == "todos":
                inc_up = incoming_todos_map.get(uid)
                if inc_up and _norm_sync_ts(inc_up) >= deleted_at:
                    if ("todos", uid) in del_records:
                        tomb_stmts.append(("DELETE FROM deleted_records WHERE table_name = 'todos' AND record_uid = ?", (uid,)))
                        del_records.discard(("todos", uid))
                    continue

            if (t_name, uid) not in del_records:
                tomb_stmts.append(("INSERT OR REPLACE INTO deleted_records (table_name, record_uid, deleted_at) VALUES (?, ?, ?)", (t_name, uid, deleted_at)))
                del_records.add((t_name, uid))

            if t_name == "todos":
                parts = uid.split("||", 1)
                if len(parts) == 2:
                    if (parts[0], parts[1]) in todos_by_key:
                        tomb_stmts.append(("DELETE FROM todos WHERE title = ? AND due_date = ?", (parts[0], parts[1])))
                        todos_by_key.pop((parts[0], parts[1]), None)
                        changes_count += 1
                elif any(k[0] == parts[0] for k in todos_by_key):
                    tomb_stmts.append(("DELETE FROM todos WHERE title = ?", (parts[0],)))
                    for k in [k for k in todos_by_key if k[0] == parts[0]]:
                        todos_by_key.pop(k, None)
                    changes_count += 1
            elif t_name == "notes" and uid in notes_by_title:
                tomb_stmts.append(("DELETE FROM notes WHERE title = ?", (uid,)))
                notes_by_title.pop(uid, None)
                changes_count += 1
            elif t_name == "habits" and uid in habits_by_name:
                del_hid = habits_by_name[uid]["id"]
                tomb_stmts.append(("DELETE FROM habit_logs WHERE habit_id = ?", (del_hid,)))
                tomb_stmts.append(("DELETE FROM habits WHERE name = ?", (uid,)))
                habits_by_name.pop(uid, None)
                local_habit_name_to_id.pop(uid, None)
                valid_local_habit_ids.discard(int(del_hid))
                changes_count += 1
            elif t_name == "journal_entries" and uid in journal_by_date:
                tomb_stmts.append(("DELETE FROM journal_entries WHERE date = ?", (uid,)))
                journal_by_date.pop(uid, None)
                changes_count += 1
            elif t_name == "english_sessions" and uid in eng_sess_by_id:
                tomb_stmts.append(("DELETE FROM english_sessions WHERE id = ?", (uid,)))
                eng_sess_by_id.pop(uid, None)
                changes_count += 1
            elif t_name == "english_vocab" and uid in eng_vocab_by_id:
                tomb_stmts.append(("DELETE FROM english_vocab WHERE id = ?", (uid,)))
                eng_vocab_by_id.pop(uid, None)
                changes_count += 1
            elif t_name == "subscriptions":
                parts = uid.split("||", 1)
                if len(parts) == 2 and (parts[0], parts[1]) in subs_by_key:
                    sub_id_del = int(subs_by_key[(parts[0], parts[1])]["id"])
                    tomb_stmts.append(("DELETE FROM subscription_renewals WHERE subscription_id = ?", (sub_id_del,)))
                    tomb_stmts.append(("DELETE FROM subscriptions WHERE name = ? AND start_date = ?", (parts[0], parts[1])))
                    subs_by_key.pop((parts[0], parts[1]), None)
                    target_sub_id_by_key.pop((parts[0], parts[1]), None)
                    changes_count += 1
            elif t_name == "calendar_events" and uid in cal_by_id:
                tomb_stmts.append(("DELETE FROM calendar_events WHERE id = ?", (uid,)))
                cal_by_id.pop(uid, None)
                changes_count += 1
            elif t_name == "debts":
                parts = uid.split("||", 3)
                if len(parts) == 4:
                    try:
                        dk = (parts[0], float(parts[1]), parts[2], parts[3])
                        if dk in debts_by_created:
                            tomb_stmts.append((
                                "DELETE FROM debts WHERE person = ? AND amount = ? AND direction = ? AND COALESCE(created_at, '') = ?",
                                dk,
                            ))
                            debts_by_created.pop(dk, None)
                            changes_count += 1
                    except Exception:
                        pass
            elif t_name == "transactions":
                parts = uid.split("||", 3)
                if len(parts) == 4:
                    try:
                        amt_v = float(parts[1])
                        tomb_stmts.append((
                            "DELETE FROM transactions WHERE date = ? AND amount = ? AND type = ? AND description = ?",
                            (parts[0], amt_v, parts[2], parts[3]),
                        ))
                        removed_any = False
                        for nk in [k for k in tx_by_nat if k[:4] == (parts[0], amt_v, parts[2], parts[3])]:
                            tx_by_nat.pop(nk, None)
                            removed_any = True
                        for rk in list(tx_by_ref.keys()):
                            kept_refs = [
                                v for v in tx_by_ref[rk]
                                if (str(v.get("date") or ""), float(v.get("amount") or 0), str(v.get("type") or ""), str(v.get("description") or "")) != (parts[0], amt_v, parts[2], parts[3])
                            ]
                            if kept_refs:
                                tx_by_ref[rk] = kept_refs
                            else:
                                tx_by_ref.pop(rk, None)
                        if removed_any:
                            changes_count += 1
                    except Exception:
                        pass

        if tomb_stmts:
            exec_chunked_batch(conn, tomb_stmts, chunk_size=75)

        write_stmts: List[Tuple[str, Tuple[Any, ...]]] = []

        # 1. Transactions merge (composite ref_no + type + amount lookup + normalized UTC LWW updated_at + note/receipt_url preservation)
        for t in (payload.get("transactions") or []):
            t_ref = str(t.get("ref_no") or "").strip()
            t_date = str(t.get("date") or "")
            t_amt = float(t.get("amount") or 0)
            t_type = str(t.get("type") or "expense")
            t_desc = str(t.get("description") or "")
            trans_uid = f"{t_date}||{t.get('amount')}||{t_type}||{t_desc}"
            if ("transactions", trans_uid) in del_records or (t_ref and ("transactions", f"{trans_uid}||{t_ref}") in del_records):
                continue
            row = None
            if t_ref:
                for cand in tx_by_ref.get(t_ref, []):
                    cand_type = str(cand.get("type") or "")
                    if abs(float(cand.get("amount") or 0) - t_amt) < 1.0 and (
                        cand_type == t_type or cand_type == "transfer" or t_type == "transfer"
                    ):
                        row = cand
                        break
            if not row:
                row = tx_by_nat.get((t_date, t_amt, t_type, t_desc, t_ref))
            t_note = str(t.get("note") or "")
            t_receipt = str(t.get("receipt_url") or "")
            if not row:
                norm_up = _norm_sync_ts(t.get("updated_at") or t.get("created_at")) or utc_now
                norm_cr = t.get("created_at") or utc_now
                write_stmts.append((
                    """
                    INSERT INTO transactions (date, month, week, type, amount, category, description, raw_description, note, receipt_url, ref_no, balance, is_manual_category, ai_confidence, updated_at, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        t.get("date"), t.get("month"), t.get("week"), t.get("type"), t.get("amount"),
                        t.get("category"), t.get("description"), t.get("raw_description"), t_note, t_receipt, t.get("ref_no"),
                        t.get("balance"), t.get("is_manual_category", 1), t.get("ai_confidence", 1.0),
                        norm_up, norm_cr,
                    ),
                ))
                placeholder = {
                    "id": -1, "date": t_date, "month": t.get("month"), "week": t.get("week"),
                    "type": t_type, "amount": t_amt, "category": t.get("category"),
                    "description": t_desc, "raw_description": t.get("raw_description"),
                    "note": t_note, "receipt_url": t_receipt, "ref_no": t_ref, "balance": t.get("balance"),
                    "is_manual_category": t.get("is_manual_category", 1),
                    "updated_at": norm_up, "created_at": norm_cr,
                }
                if t_ref:
                    tx_by_ref.setdefault(t_ref, []).append(placeholder)
                tx_by_nat[(t_date, t_amt, t_type, t_desc, t_ref)] = placeholder
                changes_count += 1
            else:
                if row["id"] == -1:
                    continue
                rem_up = _norm_sync_ts(t.get("updated_at"))
                loc_up = _norm_sync_ts(row["updated_at"])
                if rem_up and loc_up and rem_up < loc_up:
                    continue
                inc_created = t.get("created_at")
                if rem_up and loc_up and rem_up > loc_up:
                    new_cat = t.get("category") if (t.get("category") is not None) else row["category"]
                    new_manual = t.get("is_manual_category", row["is_manual_category"])
                    if row["is_manual_category"] == 1 and t.get("is_manual_category") == 0:
                        new_cat = row["category"]
                        new_manual = 1
                    inc_desc = t.get("description")
                    loc_desc = row["description"] or ""
                    new_desc = inc_desc if (inc_desc is not None and str(inc_desc).strip()) else loc_desc
                    new_raw = t.get("raw_description") if t.get("raw_description") is not None else row["raw_description"]
                    inc_note = t.get("note")
                    loc_note = row.get("note") or ""
                    new_note = inc_note if (inc_note is not None and (str(inc_note).strip() or not str(loc_note).strip())) else loc_note
                    inc_receipt = t.get("receipt_url")
                    loc_receipt = row.get("receipt_url") or ""
                    new_receipt = inc_receipt if (inc_receipt is not None and (str(inc_receipt).strip() or not str(loc_receipt).strip())) else loc_receipt
                    try:
                        new_amount = float(t.get("amount")) if t.get("amount") is not None else float(row["amount"] or 0)
                    except (TypeError, ValueError):
                        new_amount = float(row["amount"] or 0)
                    new_type = t.get("type") or row["type"]
                    new_date = t.get("date") or row["date"]
                    new_month = t.get("month") or row["month"]
                    new_week = t.get("week") or row["week"]
                    new_bal = t.get("balance") if t.get("balance") is not None else row["balance"]
                    new_created = inc_created or row["created_at"]
                    if (new_cat != row["category"] or new_manual != row["is_manual_category"] or
                        new_desc != row["description"] or new_raw != row["raw_description"] or
                        new_note != loc_note or new_receipt != loc_receipt or new_amount != float(row["amount"] or 0) or
                        new_type != row["type"] or new_date != row["date"] or new_created != row["created_at"]):
                        write_stmts.append((
                            """
                            UPDATE transactions
                            SET date = ?, month = ?, week = ?, type = ?, amount = ?, category = ?, description = ?, raw_description = ?, note = ?, receipt_url = ?, balance = ?, is_manual_category = ?, created_at = ?, updated_at = ?
                            WHERE id = ?
                            """,
                            (new_date, new_month, new_week, new_type, new_amount, new_cat, new_desc, new_raw, new_note, new_receipt, new_bal, new_manual, new_created, rem_up, row["id"]),
                        ))
                        changes_count += 1
                elif t.get("is_manual_category") == 1 and (row["category"] != t.get("category") or row["is_manual_category"] == 0):
                    write_stmts.append((
                        "UPDATE transactions SET category = ?, is_manual_category = 1, updated_at = ? WHERE id = ?",
                        (t.get("category"), rem_up or utc_now, row["id"]),
                    ))
                    changes_count += 1
                elif t_note.strip() and not str(row.get("note") or "").strip():
                    write_stmts.append((
                        "UPDATE transactions SET note = ?, updated_at = ? WHERE id = ?",
                        (t_note, rem_up or utc_now, row["id"]),
                    ))
                    changes_count += 1
                elif t_receipt.strip() and not str(row.get("receipt_url") or "").strip():
                    write_stmts.append((
                        "UPDATE transactions SET receipt_url = ?, updated_at = ? WHERE id = ?",
                        (t_receipt, rem_up or utc_now, row["id"]),
                    ))
                    changes_count += 1

        # 2. Todos merge (with Last-Write-Wins UTC updated_at check and created_at preservation)
        for item in (payload.get("todos") or []):
            t_title = str(item.get("title") or "")
            t_due = str(item.get("due_date") or "")
            todo_uid = f"{t_title}||{t_due}"
            if ("todos", todo_uid) in del_records:
                continue
            row = todos_by_key.get((t_title, t_due))
            if not row:
                norm_up = _norm_sync_ts(item.get("updated_at") or item.get("completed_at") or item.get("created_at")) or utc_now
                norm_cr = _norm_sync_ts(item.get("created_at")) or utc_now
                norm_comp = _norm_sync_ts(item.get("completed_at")) or item.get("completed_at")
                write_stmts.append((
                    """
                    INSERT INTO todos (title, description, due_date, priority, status, category, pomodoro_est, pomodoro_done, recurrence, completed_at, updated_at, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        t_title, item.get("description", ""), t_due,
                        item.get("priority", "normal"), item.get("status", "pending"),
                        item.get("category", "Công việc"), item.get("pomodoro_est", 1),
                        item.get("pomodoro_done", 0), item.get("recurrence") or "none",
                        norm_comp, norm_up, norm_cr,
                    ),
                ))
                todos_by_key[(t_title, t_due)] = {"id": -1}
                changes_count += 1
            elif row["id"] != -1:
                inc_created = _norm_sync_ts(item.get("created_at"))
                loc_created = _norm_sync_ts(row["created_at"])
                if inc_created and loc_created and inc_created < loc_created:
                    write_stmts.append(("UPDATE todos SET created_at = ? WHERE id = ?", (inc_created, row["id"])))
                    changes_count += 1

                rem_up = _norm_sync_ts(item.get("updated_at") or item.get("completed_at"))
                loc_up = _norm_sync_ts(row["updated_at"])
                if rem_up and loc_up and rem_up < loc_up:
                    continue

                remote_status = item.get("status", "pending")
                remote_desc = item.get("description", "")
                remote_pri = item.get("priority", "normal")
                remote_cat = item.get("category", "Công việc")
                remote_pomo_done = item.get("pomodoro_done", 0)
                remote_rec = item.get("recurrence") or "none"
                if (remote_status != row["status"] or remote_desc != row["description"] or
                    remote_pri != row["priority"] or remote_cat != row["category"] or
                    remote_pomo_done != row["pomodoro_done"] or
                    remote_rec != (row["recurrence"] or "none")):
                    norm_comp = _norm_sync_ts(item.get("completed_at")) or item.get("completed_at")
                    write_stmts.append((
                        """
                        UPDATE todos
                        SET status = ?, completed_at = ?, description = ?, priority = ?, category = ?, pomodoro_done = ?, recurrence = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (remote_status, norm_comp, remote_desc, remote_pri, remote_cat, remote_pomo_done, remote_rec, rem_up or utc_now, row["id"]),
                    ))
                    changes_count += 1

        # 3. Habits merge (insert new habits immediately so habit_logs resolve new IDs)
        new_habit_stmts: List[Tuple[str, Tuple[Any, ...]]] = []
        for h in (payload.get("habits") or []):
            name = h.get("name")
            if not name or ("habits", name) in del_records:
                continue
            row = habits_by_name.get(name)
            if not row:
                new_habit_stmts.append((
                    "INSERT INTO habits (name, icon, color, target_days, streak, best_streak, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (name, h.get("icon", "flame"), h.get("color", "#6F7C6B"), h.get("target_days", 7), h.get("streak", 0), h.get("best_streak", 0),
                     _norm_sync_ts(h.get("updated_at")) or utc_now),
                ))
                habits_by_name[name] = {"id": -1}
                changes_count += 1
            elif row["id"] != -1:
                rem_up = _norm_sync_ts(h.get("updated_at"))
                loc_up = _norm_sync_ts(row["updated_at"])
                if rem_up and loc_up and rem_up < loc_up:
                    continue
                new_streak = max(row["streak"], h.get("streak", 0))
                new_best = max(row["best_streak"], h.get("best_streak", 0))
                if new_streak != row["streak"] or new_best != row["best_streak"]:
                    write_stmts.append((
                        "UPDATE habits SET streak = ?, best_streak = ?, updated_at = ? WHERE id = ?",
                        (new_streak, new_best, rem_up or utc_now, row["id"]),
                    ))
                    changes_count += 1

        if new_habit_stmts:
            exec_chunked_batch(conn, new_habit_stmts, chunk_size=75)
            local_habit_name_to_id = {row["name"]: int(row["id"]) for row in c.execute("SELECT id, name FROM habits").fetchall()}
            valid_local_habit_ids = set(local_habit_name_to_id.values())

        # 4. Habit logs merge (safe merge respecting positive checks and wiping tombstones)
        for hl in (payload.get("habit_logs") or []):
            h_name = hl.get("habit_name") or remote_habit_id_to_name.get(hl.get("habit_id"))
            local_h_id = local_habit_name_to_id.get(h_name)
            if not local_h_id and hl.get("habit_id") in valid_local_habit_ids:
                local_h_id = hl.get("habit_id")

            hl_date = hl.get("date")
            if local_h_id and h_name and hl_date:
                log_uid = f"{h_name}||{hl_date}"
                if ("habit_logs", log_uid) in del_records:
                    write_stmts.append(("DELETE FROM deleted_records WHERE table_name = 'habit_logs' AND record_uid = ?", (log_uid,)))
                    del_records.discard(("habit_logs", log_uid))
                if log_uid not in active_local_habit_logs:
                    write_stmts.append((
                        "INSERT OR IGNORE INTO habit_logs (habit_id, date, status) VALUES (?, ?, ?)",
                        (local_h_id, hl_date, hl.get("status", 1)),
                    ))
                    active_local_habit_logs.add(log_uid)
                    changes_count += 1

        # 5. Journal entries merge
        for j in (payload.get("journal_entries") or []):
            j_date = str(j.get("date") or "").strip()
            if not j_date or ("journal_entries", j_date) in del_records:
                continue
            row = journal_by_date.get(j_date)
            if not row:
                write_stmts.append((
                    "INSERT INTO journal_entries (date, title, mood, gratitude, improvement, content, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (j_date, j.get("title"), j.get("mood"), j.get("gratitude"), j.get("improvement"), j.get("content"),
                     _norm_sync_ts(j.get("updated_at")) or utc_now),
                ))
                journal_by_date[j_date] = {"id": -1}
                changes_count += 1
            elif row["id"] != -1:
                rem_up = _norm_sync_ts(j.get("updated_at"))
                loc_up = _norm_sync_ts(row["updated_at"])
                if rem_up and loc_up and rem_up < loc_up:
                    continue
                if (j.get("title") != row["title"] or j.get("mood") != row["mood"] or
                    j.get("gratitude") != row["gratitude"] or j.get("improvement") != row["improvement"] or
                    j.get("content") != row["content"]):
                    write_stmts.append((
                        """
                        UPDATE journal_entries SET title = COALESCE(?, title), mood = COALESCE(?, mood),
                        gratitude = COALESCE(?, gratitude), improvement = COALESCE(?, improvement), content = COALESCE(?, content), updated_at = ?
                        WHERE date = ?
                        """,
                        (j.get("title"), j.get("mood"), j.get("gratitude"), j.get("improvement"), j.get("content"),
                         rem_up or utc_now, j_date),
                    ))
                    changes_count += 1

        # 6. Notes merge
        for n in (payload.get("notes") or []):
            title = n.get("title")
            if not title or ("notes", title) in del_records:
                continue
            row = notes_by_title.get(title)
            if not row:
                write_stmts.append((
                    "INSERT INTO notes (title, content, category, is_pinned, color, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (title, n.get("content"), n.get("category"), n.get("is_pinned", 0), n.get("color", "#6F7C6B"),
                     _norm_sync_ts(n.get("updated_at")) or utc_now),
                ))
                notes_by_title[title] = {"id": -1}
                changes_count += 1
            elif row["id"] != -1:
                rem_up = _norm_sync_ts(n.get("updated_at"))
                loc_up = _norm_sync_ts(row["updated_at"])
                if rem_up and loc_up and rem_up < loc_up:
                    continue
                if (n.get("content") != row["content"] or n.get("category") != row["category"] or
                    n.get("is_pinned", 0) != row["is_pinned"] or n.get("color", row.get("color")) != row.get("color")):
                    write_stmts.append((
                        "UPDATE notes SET content = ?, category = ?, is_pinned = ?, color = ?, updated_at = ? WHERE title = ?",
                        (n.get("content"), n.get("category"), n.get("is_pinned", 0), n.get("color", "#6F7C6B"),
                         rem_up or utc_now, title),
                    ))
                    changes_count += 1

        # 7. English Speaking Sessions merge
        for es in (payload.get("english_sessions") or []):
            es_id = str(es.get("id") or "").strip()
            if not es_id or ("english_sessions", es_id) in del_records:
                continue
            row = eng_sess_by_id.get(es_id)
            rem_up = _norm_sync_ts(es.get("updated_at") or es.get("created_at"))
            if not row:
                write_stmts.append((
                    """
                    INSERT INTO english_sessions (
                        id, date, topic, duration, pronunciation, vocabulary, grammar, fluency,
                        feedback, highlights, improvements, audio_url, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        es_id, es.get("date"), es.get("topic"), es.get("duration", ""),
                        es.get("pronunciation", 0), es.get("vocabulary", 0), es.get("grammar", 0), es.get("fluency", 0),
                        es.get("feedback", ""), es.get("highlights", ""), es.get("improvements", ""),
                        es.get("audio_url", ""),
                        es.get("created_at") or utc_now,
                        rem_up or utc_now,
                    ),
                ))
                eng_sess_by_id[es_id] = {"id": es_id, "updated_at": rem_up or utc_now}
                changes_count += 1
            else:
                loc_up = _norm_sync_ts(row["updated_at"])
                if rem_up and loc_up and rem_up > loc_up:
                    write_stmts.append((
                        """
                        UPDATE english_sessions SET
                            date = ?, topic = ?, duration = ?, pronunciation = ?, vocabulary = ?,
                            grammar = ?, fluency = ?, feedback = ?, highlights = ?, improvements = ?, audio_url = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            es.get("date"), es.get("topic"), es.get("duration", ""),
                            es.get("pronunciation", 0), es.get("vocabulary", 0), es.get("grammar", 0), es.get("fluency", 0),
                            es.get("feedback", ""), es.get("highlights", ""), es.get("improvements", ""),
                            es.get("audio_url", ""), rem_up, es_id,
                        ),
                    ))
                    changes_count += 1

        # 8. English Vocabulary merge
        for ev in (payload.get("english_vocab") or []):
            ev_id = str(ev.get("id") or "").strip()
            if not ev_id or ("english_vocab", ev_id) in del_records:
                continue
            row = eng_vocab_by_id.get(ev_id)
            rem_up = _norm_sync_ts(ev.get("updated_at") or ev.get("created_at"))
            sm2_interval = int(ev.get("sm2_interval") if ev.get("sm2_interval") is not None else (ev.get("review_interval") or 1))
            sm2_ease = float(ev.get("sm2_ease") if ev.get("sm2_ease") is not None else 2.5)
            sm2_reps = int(ev.get("sm2_reps") or 0)
            sm2_next = str(ev.get("sm2_next_review") or ev.get("next_review_date") or "")
            if not row:
                write_stmts.append((
                    """
                    INSERT INTO english_vocab (
                        id, word, phonetic, meaning, example, context,
                        session_id, date_added, status, next_review_date, review_interval,
                        sm2_interval, sm2_ease, sm2_reps, sm2_next_review, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ev_id, ev.get("word"), ev.get("phonetic", ""), ev.get("meaning", ""),
                        ev.get("example", ""), ev.get("context", ""), ev.get("session_id"),
                        ev.get("date_added"), ev.get("status", "new"),
                        ev.get("next_review_date") or sm2_next, int(ev.get("review_interval") or sm2_interval),
                        sm2_interval, sm2_ease, sm2_reps, sm2_next,
                        ev.get("created_at") or utc_now,
                        rem_up or utc_now,
                    ),
                ))
                eng_vocab_by_id[ev_id] = {"id": ev_id, "updated_at": rem_up or utc_now}
                changes_count += 1
            else:
                loc_up = _norm_sync_ts(row["updated_at"])
                if rem_up and loc_up and rem_up > loc_up:
                    write_stmts.append((
                        """
                        UPDATE english_vocab SET
                            word = ?, phonetic = ?, meaning = ?, example = ?, context = ?,
                            session_id = ?, date_added = ?, status = ?, next_review_date = ?, review_interval = ?,
                            sm2_interval = ?, sm2_ease = ?, sm2_reps = ?, sm2_next_review = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            ev.get("word"), ev.get("phonetic", ""), ev.get("meaning", ""),
                            ev.get("example", ""), ev.get("context", ""), ev.get("session_id"),
                            ev.get("date_added"), ev.get("status", "new"),
                            ev.get("next_review_date") or sm2_next, int(ev.get("review_interval") or sm2_interval),
                            sm2_interval, sm2_ease, sm2_reps, sm2_next,
                            rem_up, ev_id,
                        ),
                    ))
                    changes_count += 1

        # 9. Subscriptions merge (insert new subscriptions immediately so subscription_renewals resolve IDs)
        sub_key_by_src_id: Dict[int, Tuple[str, str]] = {}
        new_sub_stmts: List[Tuple[str, Tuple[Any, ...]]] = []
        for sub in (payload.get("subscriptions") or []):
            s_name = str(sub.get("name") or "").strip()
            s_start = str(sub.get("start_date") or "").strip()
            if not s_name or not s_start:
                continue
            if sub.get("id") is not None:
                try:
                    sub_key_by_src_id[int(sub.get("id"))] = (s_name, s_start)
                except (TypeError, ValueError):
                    pass
            sub_uid = f"{s_name}||{s_start}"
            if ("subscriptions", sub_uid) in del_records:
                continue
            row = subs_by_key.get((s_name, s_start))
            rem_up = _norm_sync_ts(sub.get("updated_at") or sub.get("created_at"))
            if not row:
                new_sub_stmts.append((
                    """
                    INSERT INTO subscriptions (name, amount, billing_cycle, start_date, end_date, category, status, notes, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        s_name, float(sub.get("amount") or 0), sub.get("billing_cycle", "monthly"),
                        s_start, sub.get("end_date") or s_start, sub.get("category", "Bills & Utilities"),
                        sub.get("status", "active"), sub.get("notes", ""),
                        sub.get("created_at") or utc_now,
                        rem_up or utc_now,
                    ),
                ))
                subs_by_key[(s_name, s_start)] = {"id": -1}
                changes_count += 1
            elif row["id"] != -1:
                loc_up = _norm_sync_ts(row["updated_at"])
                if rem_up and loc_up and rem_up > loc_up:
                    write_stmts.append((
                        """
                        UPDATE subscriptions SET
                            amount = ?, billing_cycle = ?, end_date = ?, category = ?, status = ?, notes = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            float(sub.get("amount") or 0), sub.get("billing_cycle", "monthly"),
                            sub.get("end_date") or s_start, sub.get("category", "Bills & Utilities"),
                            sub.get("status", "active"), sub.get("notes", ""), rem_up, row["id"],
                        ),
                    ))
                    changes_count += 1

        if new_sub_stmts:
            exec_chunked_batch(conn, new_sub_stmts, chunk_size=75)
            for sr_row in c.execute("SELECT id, name, start_date FROM subscriptions").fetchall():
                target_sub_id_by_key[(str(sr_row["name"] or ""), str(sr_row["start_date"] or ""))] = int(sr_row["id"])

        for sr in (payload.get("subscription_renewals") or []):
            sr_sub_id = sr.get("subscription_id")
            sr_date = str(sr.get("renewed_date") or "").strip()
            sr_amt = float(sr.get("amount") or 0)
            if not sr_sub_id or not sr_date or sr_amt <= 0:
                continue
            try:
                src_sub_id = int(sr_sub_id)
            except (TypeError, ValueError):
                continue
            parent_key = sub_key_by_src_id.get(src_sub_id)
            target_sub_id = target_sub_id_by_key.get(parent_key) if parent_key else src_sub_id
            if not target_sub_id:
                continue
            existing_amts = renewals_by_sub_date.get((int(target_sub_id), sr_date), [])
            if any(abs(a - sr_amt) < 1.0 for a in existing_amts):
                continue
            renewals_by_sub_date.setdefault((int(target_sub_id), sr_date), []).append(sr_amt)
            write_stmts.append((
                """
                INSERT INTO subscription_renewals (subscription_id, renewed_date, amount, tx_id, note, source)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    int(target_sub_id), sr_date, sr_amt, sr.get("tx_id"),
                    str(sr.get("note") or ""), str(sr.get("source") or "manual"),
                ),
            ))
            changes_count += 1

        for cb in (payload.get("category_budgets") or []):
            cat_name = str(cb.get("category") or "").strip()
            limit_val = float(cb.get("monthly_limit") or 0)
            if cat_name and limit_val > 0 and cat_name not in existing_budgets:
                existing_budgets.add(cat_name)
                write_stmts.append((
                    "INSERT INTO category_budgets (category, monthly_limit, updated_at) VALUES (?, ?, ?) "
                    "ON CONFLICT(category) DO NOTHING",
                    (cat_name, limit_val, _norm_sync_ts(cb.get("updated_at")) or utc_now),
                ))
                changes_count += 1

        # 10. Saved Places & Location Points
        for sp in (payload.get("saved_places") or []):
            sp_name = str(sp.get("name") or "").strip()
            if sp_name and ("saved_places", sp_name) not in del_records and sp.get("lat") is not None and sp.get("lon") is not None:
                write_stmts.append((
                    "INSERT INTO saved_places (name, lat, lon, radius_m) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(name) DO UPDATE SET lat = excluded.lat, lon = excluded.lon, radius_m = excluded.radius_m",
                    (sp_name, float(sp["lat"]), float(sp["lon"]), int(sp.get("radius_m") or 150)),
                ))

        for lp in (payload.get("location_points") or []):
            if lp.get("tst") is not None and lp.get("lat") is not None and lp.get("lon") is not None:
                pt_k = (int(lp["tst"]), float(lp["lat"]), float(lp["lon"]))
                if pt_k in existing_loc_pts:
                    continue
                existing_loc_pts.add(pt_k)
                write_stmts.append((
                    """
                    INSERT OR IGNORE INTO location_points (
                        tst, date, time, lat, lon, acc, alt, vel, batt, tid, device, trigger, place_name
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pt_k[0], str(lp.get("date") or ""), str(lp.get("time") or ""),
                        pt_k[1], pt_k[2],
                        int(lp.get("acc") or 0), int(lp.get("alt") or 0), int(lp.get("vel") or 0),
                        int(lp.get("batt") if lp.get("batt") is not None else -1),
                        str(lp.get("tid") or ""), str(lp.get("device") or ""),
                        str(lp.get("trigger") or ""), str(lp.get("place_name") or ""),
                    ),
                ))
                changes_count += 1

        # 11. Daily Activity Logs
        for al in (payload.get("daily_activity_logs") or []):
            al_d = str(al.get("date") or "").strip()
            al_t = str(al.get("time") or "").strip()
            al_c = str(al.get("content") or "").strip()
            if al_d and al_t and al_c and (al_d, al_t, al_c) not in existing_act_logs:
                existing_act_logs.add((al_d, al_t, al_c))
                write_stmts.append((
                    "INSERT INTO daily_activity_logs (date, time, content, source) VALUES (?, ?, ?, ?)",
                    (al_d, al_t, al_c, str(al.get("source") or "sync")),
                ))
                changes_count += 1

        # 11b. Health Metrics (merge safely by normalized UTC updated_at; only update if fields actually change)
        for hm in (payload.get("health_metrics") or []):
            hm_d = str(hm.get("date") or "").strip()
            if not hm_d:
                continue
            existing_hm = hm_by_date.get(hm_d)
            rem_up = _norm_sync_ts(hm.get("updated_at"))
            if not existing_hm:
                write_stmts.append((
                    """
                    INSERT INTO health_metrics (
                        date, steps, sleep_minutes, bed_time, wake_time,
                        resting_hr, avg_hr, active_calories, distance_km,
                        workout_minutes, water_ml, weight_kg, spo2_avg, hrv_ms, stress_avg, vo2max, nap_minutes,
                        hr_series, steps_series, calories_series, sleep_stages, ai_review, source, raw_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        hm_d,
                        int(hm.get("steps") or 0), int(hm.get("sleep_minutes") or 0),
                        str(hm.get("bed_time") or ""), str(hm.get("wake_time") or ""),
                        int(hm.get("resting_hr") or 0), int(hm.get("avg_hr") or 0),
                        float(hm.get("active_calories") or 0), float(hm.get("distance_km") or 0),
                        int(hm.get("workout_minutes") or 0), int(hm.get("water_ml") or 0),
                        float(hm.get("weight_kg") or 0), float(hm.get("spo2_avg") or 0),
                        float(hm.get("hrv_ms") or 0), float(hm.get("stress_avg") or 0),
                        float(hm.get("vo2max") or 0), int(hm.get("nap_minutes") or 0),
                        str(hm.get("hr_series") or ""), str(hm.get("steps_series") or ""),
                        str(hm.get("calories_series") or ""), str(hm.get("sleep_stages") or ""),
                        str(hm.get("ai_review") or ""), str(hm.get("source") or "sync"),
                        str(hm.get("raw_json") or ""), rem_up or utc_now,
                    ),
                ))
                hm_by_date[hm_d] = {"id": -1}
                changes_count += 1
            elif existing_hm["id"] != -1:
                loc_up = _norm_sync_ts(existing_hm["updated_at"])
                if rem_up and loc_up and rem_up < loc_up:
                    continue
                new_steps = max(int(existing_hm["steps"] or 0), int(hm.get("steps") or 0))
                new_sleep = max(int(existing_hm["sleep_minutes"] or 0), int(hm.get("sleep_minutes") or 0))
                merged_bed = str(hm.get("bed_time") or "") or str(existing_hm["bed_time"] or "")
                merged_wake = str(hm.get("wake_time") or "") or str(existing_hm["wake_time"] or "")
                new_rhr = int(hm.get("resting_hr") or 0) or int(existing_hm["resting_hr"] or 0)
                new_ahr = int(hm.get("avg_hr") or 0) or int(existing_hm["avg_hr"] or 0)
                new_cal = max(float(existing_hm["active_calories"] or 0), float(hm.get("active_calories") or 0))
                new_dist = max(float(existing_hm["distance_km"] or 0), float(hm.get("distance_km") or 0))
                new_wmin = max(int(existing_hm["workout_minutes"] or 0), int(hm.get("workout_minutes") or 0))
                new_water = max(int(existing_hm["water_ml"] or 0), int(hm.get("water_ml") or 0))
                new_weight = float(hm.get("weight_kg") or 0) or float(existing_hm.get("weight_kg") or 0)
                new_spo2 = float(hm.get("spo2_avg") or 0) or float(existing_hm.get("spo2_avg") or 0)
                new_hrv = float(hm.get("hrv_ms") or 0) or float(existing_hm.get("hrv_ms") or 0)
                new_stress = float(hm.get("stress_avg") or 0) or float(existing_hm.get("stress_avg") or 0)
                new_vo2 = float(hm.get("vo2max") or 0) or float(existing_hm.get("vo2max") or 0)
                new_nap = max(int(existing_hm.get("nap_minutes") or 0), int(hm.get("nap_minutes") or 0))
                merged_hr_series = str(hm.get("hr_series") or "") or str(existing_hm["hr_series"] or "")
                merged_steps_series = str(hm.get("steps_series") or "") or str(existing_hm["steps_series"] or "")
                merged_calories_series = str(hm.get("calories_series") or "") or str(existing_hm["calories_series"] or "")
                merged_sleep_stages = str(hm.get("sleep_stages") or "") or str(existing_hm["sleep_stages"] or "")
                merged_ai_review = str(hm.get("ai_review") or "") or str(existing_hm["ai_review"] or "")
                merged_source = str(hm.get("source") or "") or str(existing_hm["source"] or "sync")
                merged_raw_json = str(hm.get("raw_json") or "") or str(existing_hm["raw_json"] or "")
                changed_hm = (
                    new_steps != int(existing_hm["steps"] or 0)
                    or new_sleep != int(existing_hm["sleep_minutes"] or 0)
                    or merged_bed != str(existing_hm["bed_time"] or "")
                    or merged_wake != str(existing_hm["wake_time"] or "")
                    or new_rhr != int(existing_hm["resting_hr"] or 0)
                    or new_ahr != int(existing_hm["avg_hr"] or 0)
                    or new_cal != float(existing_hm["active_calories"] or 0)
                    or new_dist != float(existing_hm["distance_km"] or 0)
                    or new_wmin != int(existing_hm["workout_minutes"] or 0)
                    or new_water != int(existing_hm["water_ml"] or 0)
                    or new_weight != float(existing_hm.get("weight_kg") or 0)
                    or new_spo2 != float(existing_hm.get("spo2_avg") or 0)
                    or new_hrv != float(existing_hm.get("hrv_ms") or 0)
                    or new_stress != float(existing_hm.get("stress_avg") or 0)
                    or new_vo2 != float(existing_hm.get("vo2max") or 0)
                    or new_nap != int(existing_hm.get("nap_minutes") or 0)
                    or merged_hr_series != str(existing_hm["hr_series"] or "")
                    or merged_steps_series != str(existing_hm["steps_series"] or "")
                    or merged_calories_series != str(existing_hm["calories_series"] or "")
                    or merged_sleep_stages != str(existing_hm["sleep_stages"] or "")
                    or merged_ai_review != str(existing_hm["ai_review"] or "")
                    or merged_raw_json != str(existing_hm["raw_json"] or "")
                )
                if not changed_hm:
                    continue
                write_stmts.append((
                    """
                    UPDATE health_metrics SET
                        steps = ?, sleep_minutes = ?, bed_time = ?, wake_time = ?,
                        resting_hr = ?, avg_hr = ?, active_calories = ?, distance_km = ?,
                        workout_minutes = ?, water_ml = ?, weight_kg = ?, spo2_avg = ?, hrv_ms = ?, stress_avg = ?, vo2max = ?, nap_minutes = ?,
                        hr_series = ?, steps_series = ?, calories_series = ?, sleep_stages = ?, ai_review = ?, source = ?, raw_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        new_steps, new_sleep, merged_bed, merged_wake,
                        new_rhr, new_ahr, new_cal, new_dist, new_wmin, new_water,
                        new_weight, new_spo2, new_hrv, new_stress, new_vo2, new_nap,
                        merged_hr_series, merged_steps_series, merged_calories_series,
                        merged_sleep_stages, merged_ai_review, merged_source, merged_raw_json,
                        rem_up or loc_up or utc_now, existing_hm["id"],
                    ),
                ))
                changes_count += 1

        # 12. HUST Profile & Courses & Exams (with updated_at LWW checks)
        inc_hp = payload.get("hust_profile") or []
        if inc_hp:
            loc_hp_up = ""
            try:
                hp_row = c.execute("SELECT updated_at FROM hust_profile WHERE id = 1").fetchone()
                if hp_row and hp_row[0]:
                    loc_hp_up = _norm_sync_ts(hp_row[0])
            except Exception:
                pass
            for hp in inc_hp:
                rem_hp_up = _norm_sync_ts(hp.get("updated_at"))
                if rem_hp_up and loc_hp_up and rem_hp_up <= loc_hp_up:
                    continue
                eff_hp_up = rem_hp_up or utc_now
                write_stmts.append((
                    """
                    INSERT INTO hust_profile (
                        id, program_name, cohort, current_semester, selected_module, target_cpa, total_required_credits,
                        student_name, student_id, class_name, school_name, student_email, admission_year, high_school, hometown, updated_at
                    )
                    VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        program_name = excluded.program_name, cohort = excluded.cohort,
                        current_semester = excluded.current_semester, selected_module = excluded.selected_module,
                        target_cpa = excluded.target_cpa, total_required_credits = excluded.total_required_credits,
                        student_name = CASE WHEN excluded.student_name != '' THEN excluded.student_name ELSE hust_profile.student_name END,
                        student_id = CASE WHEN excluded.student_id != '' THEN excluded.student_id ELSE hust_profile.student_id END,
                        class_name = CASE WHEN excluded.class_name != '' THEN excluded.class_name ELSE hust_profile.class_name END,
                        school_name = CASE WHEN excluded.school_name != '' THEN excluded.school_name ELSE hust_profile.school_name END,
                        student_email = CASE WHEN excluded.student_email != '' THEN excluded.student_email ELSE hust_profile.student_email END,
                        admission_year = CASE WHEN excluded.admission_year != '' THEN excluded.admission_year ELSE hust_profile.admission_year END,
                        high_school = CASE WHEN excluded.high_school != '' THEN excluded.high_school ELSE hust_profile.high_school END,
                        hometown = CASE WHEN excluded.hometown != '' THEN excluded.hometown ELSE hust_profile.hometown END,
                        updated_at = excluded.updated_at
                    """,
                    (
                        str(hp.get("program_name") or "Kỹ thuật Cơ điện tử 2025 (K70 - Cử nhân)"),
                        str(hp.get("cohort") or "K70"),
                        str(hp.get("current_semester") or "20261"),
                        str(hp.get("selected_module") or "MOD1"),
                        float(hp.get("target_cpa") or 3.20),
                        int(hp.get("total_required_credits") or 132),
                        str(hp.get("student_name") or ""), str(hp.get("student_id") or ""),
                        str(hp.get("class_name") or ""), str(hp.get("school_name") or ""),
                        str(hp.get("student_email") or ""), str(hp.get("admission_year") or ""),
                        str(hp.get("high_school") or ""), str(hp.get("hometown") or ""),
                        eff_hp_up,
                    ),
                ))
                loc_hp_up = eff_hp_up
                changes_count += 1

        inc_hc = payload.get("hust_courses") or []
        if inc_hc:
            existing_hc_up: Dict[str, str] = {}
            try:
                for r in c.execute("SELECT code, COALESCE(updated_at, '') FROM hust_courses").fetchall():
                    existing_hc_up[str(r[0] or "")] = _norm_sync_ts(r[1])
            except Exception:
                pass
            for hc in inc_hc:
                hc_code = str(hc.get("code") or "").strip()
                if not hc_code:
                    continue
                rem_hc_up = _norm_sync_ts(hc.get("updated_at"))
                loc_hc_up = existing_hc_up.get(hc_code, "")
                if hc_code in existing_hc_up and rem_hc_up and loc_hc_up and rem_hc_up <= loc_hc_up:
                    continue
                eff_hc_up = rem_hc_up or utc_now
                write_stmts.append((
                    """
                    INSERT INTO hust_courses (
                        code, name, credits, module_group, module_tags, recommended_term, is_elective,
                        status, semester, qt_score, exam_score, letter_grade, grade_point, class_code, schedule_info, notes, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(code) DO UPDATE SET
                        status = excluded.status, semester = excluded.semester,
                        qt_score = excluded.qt_score, exam_score = excluded.exam_score,
                        letter_grade = excluded.letter_grade, grade_point = excluded.grade_point,
                        class_code = excluded.class_code, schedule_info = excluded.schedule_info, notes = excluded.notes,
                        updated_at = excluded.updated_at
                    """,
                    (
                        hc_code, str(hc.get("name") or hc_code), int(hc.get("credits") or 0),
                        str(hc.get("module_group") or "CSCLN"), str(hc.get("module_tags") or ""),
                        int(hc.get("recommended_term") or 1), int(hc.get("is_elective") or 0),
                        str(hc.get("status") or "planned"), str(hc.get("semester") or ""),
                        hc.get("qt_score"), hc.get("exam_score"),
                        str(hc.get("letter_grade") or ""), hc.get("grade_point"),
                        str(hc.get("class_code") or ""), str(hc.get("schedule_info") or ""), str(hc.get("notes") or ""),
                        eff_hc_up,
                    ),
                ))
                existing_hc_up[hc_code] = eff_hc_up
                changes_count += 1

        for he in (payload.get("hust_exams") or []):
            he_name = str(he.get("course_name") or "").strip()
            if not he_name:
                continue
            he_type = str(he.get("exam_type") or "midterm").strip()
            he_date = str(he.get("date") or "").strip()
            he_start = str(he.get("start_time") or "").strip()
            ex_k = (he_name.lower(), he_type, he_date, he_start)
            if ex_k in existing_exams:
                continue
            existing_exams.add(ex_k)
            write_stmts.append((
                """
                INSERT INTO hust_exams (
                    course_code, course_name, exam_type, date, start_time, end_time,
                    location, topics, notes, source
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(he.get("course_code") or ""), he_name, he_type, he_date, he_start,
                    str(he.get("end_time") or ""), str(he.get("location") or ""),
                    str(he.get("topics") or ""), str(he.get("notes") or ""), str(he.get("source") or "manual"),
                ),
            ))
            changes_count += 1

        # 13. User Rules (AI auto-categorization rules)
        for ur in (payload.get("user_rules") or []):
            pat = str(ur.get("pattern") or "").strip()
            cat = str(ur.get("category") or "").strip()
            if not pat or not cat:
                continue
            write_stmts.append((
                """
                INSERT INTO user_rules (pattern, category, created_at)
                VALUES (?, ?, ?)
                ON CONFLICT(pattern) DO UPDATE SET category = excluded.category
                """,
                (pat, cat, _norm_sync_ts(ur.get("created_at")) or utc_now),
            ))

        # 14. Calendar Events (Last-Write-Wins by id with UTC normalization)
        for ce in (payload.get("calendar_events") or []):
            ce_id = str(ce.get("id") or "").strip()
            ce_date = str(ce.get("date") or "").strip()
            ce_title = str(ce.get("title") or "").strip()
            if not ce_id or not ce_date or not ce_title or ("calendar_events", ce_id) in del_records:
                continue
            existing_ce = cal_by_id.get(ce_id)
            rem_up = _norm_sync_ts(ce.get("updated_at") or ce.get("created_at"))
            if not existing_ce:
                write_stmts.append((
                    """
                    INSERT INTO calendar_events (
                        id, google_event_id, date, start_time, end_time, all_day,
                        title, location, description, synced_to_google, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ce_id, str(ce.get("google_event_id") or ""), ce_date,
                        str(ce.get("start_time") or ""), str(ce.get("end_time") or ""),
                        int(ce.get("all_day") or 0), ce_title,
                        str(ce.get("location") or ""), str(ce.get("description") or ""),
                        int(ce.get("synced_to_google") or 0),
                        ce.get("created_at") or utc_now,
                        rem_up or utc_now,
                    ),
                ))
                cal_by_id[ce_id] = {"id": ce_id, "updated_at": rem_up or utc_now}
                changes_count += 1
            else:
                loc_up = _norm_sync_ts(existing_ce["updated_at"])
                if rem_up and loc_up and rem_up > loc_up:
                    write_stmts.append((
                        """
                        UPDATE calendar_events SET
                            google_event_id = ?, date = ?, start_time = ?, end_time = ?, all_day = ?,
                            title = ?, location = ?, description = ?, synced_to_google = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            str(ce.get("google_event_id") or ""), ce_date,
                            str(ce.get("start_time") or ""), str(ce.get("end_time") or ""),
                            int(ce.get("all_day") or 0), ce_title,
                            str(ce.get("location") or ""), str(ce.get("description") or ""),
                            int(ce.get("synced_to_google") or 0), rem_up, ce_id,
                        ),
                    ))
                    changes_count += 1

        # 15. Debts & Split Tracker
        for db_item in (payload.get("debts") or []):
            d_person = str(db_item.get("person") or "").strip()
            d_amount = float(db_item.get("amount") or 0)
            d_dir = str(db_item.get("direction") or "owed_to_me")
            if d_dir not in ("owed_to_me", "i_owe"):
                d_dir = "owed_to_me"
            if not d_person or d_amount <= 0:
                continue
            d_note = str(db_item.get("note") or "")
            d_due = str(db_item.get("due_date") or "")
            d_created = str(db_item.get("created_at") or "")
            d_uid = f"{d_person}||{d_amount}||{d_dir}||{d_created}"
            if ("debts", d_uid) in del_records:
                continue
            if d_created:
                existing_d = debts_by_created.get((d_person, d_amount, d_dir, d_created))
            else:
                existing_d = debts_by_note.get((d_person, d_amount, d_dir, d_note))
            rem_up = _norm_sync_ts(db_item.get("updated_at") or d_created)
            d_status = str(db_item.get("status") or "open")
            if d_status not in ("open", "settled"):
                d_status = "open"
            if not existing_d:
                cr_val = d_created or utc_now
                write_stmts.append((
                    """
                    INSERT INTO debts (person, amount, direction, note, due_date, status, settled_at, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        d_person, d_amount, d_dir, d_note, d_due, d_status,
                        db_item.get("settled_at"), cr_val, rem_up or utc_now,
                    ),
                ))
                placeholder = {"id": -1}
                if d_created:
                    debts_by_created[(d_person, d_amount, d_dir, d_created)] = placeholder
                debts_by_note[(d_person, d_amount, d_dir, d_note)] = placeholder
                changes_count += 1
            elif existing_d["id"] != -1:
                loc_up = _norm_sync_ts(existing_d["updated_at"])
                if rem_up and loc_up and rem_up > loc_up:
                    write_stmts.append((
                        """
                        UPDATE debts SET note = ?, due_date = ?, status = ?, settled_at = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (d_note, d_due, d_status, db_item.get("settled_at"), rem_up, existing_d["id"]),
                    ))
                    changes_count += 1

        if write_stmts:
            exec_chunked_batch(conn, write_stmts, chunk_size=75)

        # 16. Todo Subtasks merge (resolve parent todo_id via natural key (title, due_date) after todos flush)
        incoming_subtasks = payload.get("todo_subtasks") or []
        if incoming_subtasks:
            try:
                src_todo_key_by_id: Dict[int, Tuple[str, str]] = {}
                for t_item in (payload.get("todos") or []):
                    if t_item.get("id") is not None and t_item.get("title"):
                        try:
                            src_todo_key_by_id[int(t_item["id"])] = (
                                str(t_item.get("title") or ""),
                                str(t_item.get("due_date") or ""),
                            )
                        except (TypeError, ValueError):
                            pass
                local_todo_id_by_key = {
                    (str(r["title"] or ""), str(r["due_date"] or "")): int(r["id"])
                    for r in c.execute("SELECT id, title, due_date FROM todos").fetchall()
                }
                existing_subtasks: Dict[Tuple[int, str], Dict[str, Any]] = {
                    (int(r["todo_id"]), str(r["title"] or "")): dict(r)
                    for r in c.execute(
                        "SELECT id, todo_id, title, done, sort_order, COALESCE(updated_at, '') AS updated_at FROM todo_subtasks"
                    ).fetchall()
                }
                subtask_stmts: List[Tuple[str, Tuple[Any, ...]]] = []
                for st in incoming_subtasks:
                    st_title = str(st.get("title") or "").strip()
                    if not st_title:
                        continue
                    parent_key = None
                    if st.get("todo_title"):
                        parent_key = (str(st.get("todo_title") or ""), str(st.get("todo_due_date") or ""))
                    elif st.get("todo_id") is not None:
                        try:
                            parent_key = src_todo_key_by_id.get(int(st["todo_id"]))
                        except (TypeError, ValueError):
                            parent_key = None
                    target_todo_id = local_todo_id_by_key.get(parent_key) if parent_key else None
                    if not target_todo_id:
                        continue
                    st_done = 1 if st.get("done") else 0
                    st_order = int(st.get("sort_order") or 0)
                    rem_up = _norm_sync_ts(st.get("updated_at") or st.get("created_at")) or utc_now
                    ex_st = existing_subtasks.get((target_todo_id, st_title))
                    if not ex_st:
                        subtask_stmts.append((
                            """
                            INSERT INTO todo_subtasks (todo_id, title, done, sort_order, created_at, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?)
                            """,
                            (target_todo_id, st_title, st_done, st_order, st.get("created_at") or utc_now, rem_up),
                        ))
                        existing_subtasks[(target_todo_id, st_title)] = {
                            "id": -1, "todo_id": target_todo_id, "title": st_title,
                            "done": st_done, "sort_order": st_order, "updated_at": rem_up,
                        }
                        changes_count += 1
                    elif ex_st["id"] != -1:
                        loc_up = _norm_sync_ts(ex_st.get("updated_at"))
                        if rem_up and loc_up and rem_up <= loc_up:
                            continue
                        if int(ex_st.get("done") or 0) != st_done or int(ex_st.get("sort_order") or 0) != st_order:
                            subtask_stmts.append((
                                "UPDATE todo_subtasks SET done = ?, sort_order = ?, updated_at = ? WHERE id = ?",
                                (st_done, st_order, rem_up, ex_st["id"]),
                            ))
                            changes_count += 1
                if subtask_stmts:
                    exec_chunked_batch(conn, subtask_stmts, chunk_size=75)
            except Exception as _st_exc:
                logger.debug("Todo subtasks sync import skipped: %s", _st_exc)

        changes_count += import_extra_sync_tables(conn, payload)
        changes_count += import_v3_sync_tables(conn, payload)
        changes_count += _import_ai_intelligence_sync_tables(conn, payload, utc_now)

        if changes_count > 0:
            migrate_categories_to_english(conn)
            ensure_opening_balance(conn)
            ensure_initial_subscriptions(conn)
            conn.commit()
            if is_cloud_instance():
                try:
                    from app.cloud_persistence import schedule_gist_backup
                    schedule_gist_backup(_export_gist_backup_data, delay_sec=2.0)
                except Exception as _exc:
                    logger.debug("Post-import Gist backup skipped: %s", _exc)
            sync_manager.broadcast({"event": "data_changed", "source": "import_sync", "changes_count": changes_count, "timestamp": datetime.datetime.now().isoformat()})
        return {"success": True, "message": "Sync data imported successfully", "changes_count": changes_count}
    finally:
        conn.close()
        gc.collect()

@app.post("/api/sync/push")
def push_to_cloud(payload: dict = None):
    payload = payload or {}
    cloud_url = payload.get("cloud_url", "").strip().rstrip("/")
    if not cloud_url:
        conn = get_db_connection()
        try:
            c = conn.cursor()
            c.execute("SELECT value FROM settings WHERE key = 'cloud_run_url'")
            row = c.fetchone()
            if row and row["value"]:
                cloud_url = row["value"].strip().rstrip("/")
        finally:
            conn.close()

    if not cloud_url:
        cloud_url = _DEFAULT_CLOUD_URL
    cloud_url = _validate_sync_cloud_url(cloud_url)

    local_data = export_sync_data()
    import httpx
    try:
        r_push = httpx.post(
            f"{cloud_url}/api/sync/import-data",
            json=local_data,
            headers=_sync_auth_headers(),
            timeout=60.0,
        )
        if r_push.status_code != 200:
            raise HTTPException(status_code=502, detail=f"Lỗi đẩy dữ liệu lên Cloud: {r_push.text}")

        conn = get_db_connection()
        try:
            c = conn.cursor()
            now_str = get_vn_now().isoformat(timespec="seconds")
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('cloud_run_url', ?)", (cloud_url,))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('last_cloud_sync', ?)", (now_str,))
            conn.commit()
        finally:
            conn.close()

        return {
            "success": True,
            "message": "Đã tải dữ liệu lên Cloud thành công!",
            "last_synced": now_str,
            "counts": {
                "transactions": len(local_data.get("transactions", [])),
                "todos": len(local_data.get("todos", [])),
                "habits": len(local_data.get("habits", []))
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Không thể kết nối Cloud Run: {str(e)}")

@app.post("/api/sync/pull")
def pull_from_cloud(payload: dict = None):
    payload = payload or {}
    cloud_url = payload.get("cloud_url", "").strip().rstrip("/")
    if not cloud_url:
        conn = get_db_connection()
        try:
            c = conn.cursor()
            c.execute("SELECT value FROM settings WHERE key = 'cloud_run_url'")
            row = c.fetchone()
            if row and row["value"]:
                cloud_url = row["value"].strip().rstrip("/")
        finally:
            conn.close()

    if not cloud_url:
        cloud_url = _DEFAULT_CLOUD_URL
    cloud_url = _validate_sync_cloud_url(cloud_url)

    import httpx
    try:
        r_pull = httpx.get(
            f"{cloud_url}/api/sync/export-data",
            headers=_sync_auth_headers(),
            timeout=60.0,
        )
        if r_pull.status_code != 200:
            raise HTTPException(status_code=502, detail=f"Lỗi lấy dữ liệu từ Cloud: {r_pull.text}")

        cloud_data = r_pull.json()
        import_res = import_sync_data(cloud_data)
        changes_count = import_res.get("changes_count", 0)
        if changes_count > 0:
            sync_manager.broadcast({"event": "data_changed", "source": "cloud_pull", "changes_count": changes_count, "timestamp": datetime.datetime.now().isoformat()})

        conn = get_db_connection()
        try:
            c = conn.cursor()
            now_str = get_vn_now().isoformat(timespec="seconds")
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('cloud_run_url', ?)", (cloud_url,))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('last_cloud_sync', ?)", (now_str,))
            conn.commit()
        finally:
            conn.close()

        return {
            "success": True,
            "message": "Đã lấy dữ liệu từ Cloud thành công!",
            "last_synced": now_str,
            "changes_count": changes_count
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Không thể kết nối Cloud Run: {str(e)}")

@app.post("/api/sync/trigger")
def trigger_cloud_sync(payload: dict = None):
    payload = payload or {}
    cloud_url = (payload.get("cloud_url") or "").strip().rstrip("/")
    if not cloud_url:
        conn = get_db_connection()
        try:
            c = conn.cursor()
            c.execute("SELECT value FROM settings WHERE key = 'cloud_run_url'")
            row = c.fetchone()
            if row and row["value"]:
                cloud_url = row["value"].strip().rstrip("/")
        finally:
            conn.close()

    if not cloud_url:
        cloud_url = _DEFAULT_CLOUD_URL
    cloud_url = _validate_sync_cloud_url(cloud_url)

    sync_hdrs = _sync_auth_headers()
    if not sync_hdrs and not payload.get("force"):
        return {
            "status": "skipped",
            "success": False,
            "reason": "no_sync_secret",
            "message": "Auto-sync skipped (SYNC_API_SECRET is not configured in this environment).",
        }

    import httpx
    try:
        # 1. Export local data (contains user's latest mutations on this machine)
        local_data = export_sync_data()

        # 2. Push local data to Cloud Run FIRST so any fresh local edits arrive at Cloud immediately
        r_push = httpx.post(
            f"{cloud_url}/api/sync/import-data",
            json=local_data,
            headers=sync_hdrs,
            timeout=60.0,
        )
        if r_push.status_code in (401, 403):
            return {
                "status": "skipped",
                "success": False,
                "reason": f"cloud_auth_{r_push.status_code}",
                "message": "Auto-sync skipped (Cloud sync authentication rejected or missing).",
            }
        if r_push.status_code in (502, 503, 504):
            return {
                "status": "skipped",
                "success": False,
                "reason": f"cloud_unavailable_{r_push.status_code}",
                "message": "Cloud sync endpoint temporarily unavailable; skipped cleanly.",
            }
        if r_push.status_code != 200:
            if payload.get("force"):
                raise HTTPException(status_code=502, detail=f"Lỗi đẩy dữ liệu lên Cloud: {r_push.text}")
            return {
                "status": "skipped",
                "success": False,
                "reason": f"cloud_http_{r_push.status_code}",
                "message": "Auto-sync skipped due to upstream response.",
            }

        # 3. Pull latest cloud data into local database (incorporates any mobile additions/changes)
        pulled_changes = False
        try:
            r_pull = httpx.get(
                f"{cloud_url}/api/sync/export-data",
                headers=sync_hdrs,
                timeout=60.0,
            )
            if r_pull.status_code == 200:
                cloud_data = r_pull.json()
                import_res = import_sync_data(cloud_data)
                pulled_changes = import_res.get("changes_count", 0) > 0
        except Exception as pull_err:
            logger.warning(f"Pull step warning: {pull_err}")

        # Update last_cloud_sync in settings
        conn = get_db_connection()
        try:
            c = conn.cursor()
            now_str = get_vn_now().isoformat(timespec="seconds")
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('cloud_run_url', ?)", (cloud_url,))
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('last_cloud_sync', ?)", (now_str,))
            conn.commit()
        finally:
            conn.close()

        return {
            "status": "ok",
            "success": True,
            "message": "Đồng bộ 2 chiều thành công!",
            "last_synced": now_str,
            "pulled_changes": pulled_changes
        }
    except HTTPException:
        raise
    except (httpx.ConnectError, httpx.TimeoutException, httpx.RequestError) as e:
        logger.info(f"[CloudSync] Skipped trigger (unreachable): {e}")
        return {
            "status": "skipped",
            "success": False,
            "reason": "cloud_unreachable",
            "message": "Cloud sync endpoint unreachable; skipped cleanly.",
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Không thể kết nối Cloud Run: {str(e)}")

@app.get("/api/sync/status")
def get_sync_status():
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT key, value FROM settings WHERE key IN ('cloud_run_url', 'last_cloud_sync')")
        res = {row["key"]: row["value"] for row in c.fetchall()}
    finally:
        conn.close()
    return {
        "cloud_run_url": res.get("cloud_run_url", ""),
        "last_cloud_sync": res.get("last_cloud_sync", "")
    }


# ----------------- STATIC FILES & SPA ROUTING -----------------

if os.path.exists(STATIC_DIR):
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

@app.get("/sw.js")
def serve_service_worker():
    sw_file = os.path.join(STATIC_DIR, "sw.js")
    if os.path.exists(sw_file):
        return FileResponse(
            sw_file,
            media_type="application/javascript",
            headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
        )
    raise HTTPException(status_code=404, detail="Service Worker not found")


_INDEX_LOCKED_HTML_CACHE: Tuple[str, int, str] = ("", 0, "")
_INDEX_CACHE_LOCK = threading.Lock()


def _get_locked_index_html(index_file: str) -> str:
    global _INDEX_LOCKED_HTML_CACHE
    mtime_ns = os.stat(index_file).st_mtime_ns
    with _INDEX_CACHE_LOCK:
        c_path, c_mtime, c_html = _INDEX_LOCKED_HTML_CACHE
        if c_path == index_file and c_mtime == mtime_ns and c_html:
            return c_html
    with open(index_file, "r", encoding="utf-8") as f:
        html = f.read().replace('<html lang="en">', '<html lang="en" class="pin-prelocked">', 1)
    with _INDEX_CACHE_LOCK:
        _INDEX_LOCKED_HTML_CACHE = (index_file, mtime_ns, html)
    return html


@app.api_route("/", methods=["GET", "HEAD"])
def serve_index(request: Request):
    index_file = os.path.join(STATIC_DIR, "index.html")
    if not os.path.exists(index_file):
        return {"message": "AI Expense Tracker API is running. Static files not yet mounted."}

    try:
        pin, _ = _get_configured_pin()
    except PinCheckUnavailableError:
        return HTMLResponse(
            content=_get_locked_index_html(index_file),
            headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
        )
    cookie_val = request.cookies.get(PIN_COOKIE_NAME)
    if pin and not _is_cookie_valid(cookie_val, pin):
        return HTMLResponse(
            content=_get_locked_index_html(index_file),
            headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
        )

    return FileResponse(index_file, headers={"Cache-Control": "no-cache"})
