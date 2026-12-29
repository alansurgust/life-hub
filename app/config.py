import os
from typing import Tuple

from app.database import cache_get, cache_invalidate, cache_set, get_db_connection


def get_setting(env_key: str, db_key: str = "", default: str = "", ttl: int = 60) -> str:
    """Resolve config from environment first, then Turso settings table (cached for `ttl` seconds)."""
    env_val = os.environ.get(env_key, "").strip()
    if env_val:
        return env_val

    if db_key:
        cache_k = f"cfg:{env_key}:{db_key}"
        cached = cache_get(cache_k)
        if cached is not None:
            return cached or default
        conn = get_db_connection()
        db_ok = False
        try:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (db_key,)).fetchone()
            val = str(row["value"]).strip() if (row and row["value"] is not None) else ""
            db_ok = True
        except Exception:
            val = ""
        finally:
            conn.close()
        if db_ok:
            cache_set(cache_k, val, ttl_sec=float(max(1, ttl)))
        return val or default

    return default


def invalidate_setting_cache() -> None:
    cache_invalidate("cfg:")
