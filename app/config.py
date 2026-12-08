import os
import time
from typing import Dict, Tuple

from app.database import get_db_connection

_CFG_CACHE: Dict[Tuple[str, str], Tuple[float, str]] = {}


def get_setting(env_key: str, db_key: str = "", default: str = "", ttl: int = 60) -> str:
    """Resolve config from environment first, then Turso settings table (cached for `ttl` seconds)."""
    env_val = os.environ.get(env_key, "").strip()
    if env_val:
        return env_val

    if db_key:
        cache_k = (env_key, db_key)
        now = time.time()
        cached = _CFG_CACHE.get(cache_k)
        if cached and (now - cached[0]) < ttl:
            return cached[1]
        conn = get_db_connection()
        try:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (db_key,)).fetchone()
            val = str(row["value"]).strip() if (row and row["value"] is not None) else ""
        except Exception:
            val = ""
        finally:
            conn.close()
        final_val = val or default
        _CFG_CACHE[cache_k] = (now, final_val)
        return final_val

    return default


def invalidate_setting_cache() -> None:
    _CFG_CACHE.clear()
