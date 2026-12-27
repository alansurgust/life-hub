import asyncio
from collections import OrderedDict
import datetime
import hmac
import logging
import threading
import time
from typing import Any, Dict
from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request

logger = logging.getLogger("life_hub.telegram")
router = APIRouter()
VN_TZ = datetime.timezone(datetime.timedelta(hours=7))

_SEEN_UPDATES: OrderedDict = OrderedDict()
_SEEN_UPDATES_LOCK = threading.Lock()
_SEEN_UPDATES_MAX = 1024
_SEEN_UPDATES_TTL_SEC = 600.0


def _is_duplicate_update_id(update_id: Any) -> bool:
    if update_id is None:
        return False
    uid = str(update_id)
    now = time.monotonic()
    with _SEEN_UPDATES_LOCK:
        # Evict expired entries from the oldest end
        while _SEEN_UPDATES:
            oldest_k, oldest_ts = next(iter(_SEEN_UPDATES.items()))
            if (now - oldest_ts) > _SEEN_UPDATES_TTL_SEC:
                _SEEN_UPDATES.popitem(last=False)
            else:
                break
        if uid in _SEEN_UPDATES:
            return True
        _SEEN_UPDATES[uid] = now
        while len(_SEEN_UPDATES) > _SEEN_UPDATES_MAX:
            _SEEN_UPDATES.popitem(last=False)
        return False


async def _process_telegram_update_bg(update: Dict[str, Any]) -> None:
    try:
        from app.ai.telegram_bot import handle_telegram_update
        from app.main import sync_manager

        mutated = await handle_telegram_update(update)
        if mutated:
            sync_manager.broadcast({
                "event": "data_changed",
                "source": "telegram_bot",
                "timestamp": datetime.datetime.now(VN_TZ).isoformat(),
            })
    except Exception as exc:
        logger.warning("[Telegram Webhook] Background update error: %s", exc)


@router.post("/api/webhook/telegram")
async def telegram_webhook(request: Request, background_tasks: BackgroundTasks) -> Dict[str, Any]:
    from app.ai.telegram_bot import get_webhook_secret

    secret = get_webhook_secret()
    if not secret:
        raise HTTPException(status_code=503, detail="Telegram webhook secret is not configured")
    provided = (request.headers.get("X-Telegram-Bot-Api-Secret-Token") or "").strip()
    if not provided or not hmac.compare_digest(provided, secret):
        raise HTTPException(status_code=401, detail="Invalid Telegram webhook secret")

    try:
        update = await request.json()
    except Exception:
        return {"ok": True}
    if not isinstance(update, dict):
        return {"ok": True}

    if _is_duplicate_update_id(update.get("update_id")):
        return {"ok": True, "duplicate": True}

    background_tasks.add_task(_process_telegram_update_bg, update)
    return {"ok": True}


@router.post("/api/telegram/set-webhook")
async def telegram_set_webhook():
    from app.ai.telegram_bot import register_telegram_webhook
    return await register_telegram_webhook()


@router.post("/api/telegram/trigger-briefing")
async def telegram_trigger_briefing(kind: str = Query("morning")):
    from app.ai.telegram_bot import (
        _get_allowed_chat_ids,
        build_birthdays_list,
        build_evening_summary,
        build_morning_briefing,
        send_telegram_message,
    )

    k = (kind or "morning").strip().lower()
    if k == "morning":
        text = await build_morning_briefing()
    elif k == "evening":
        text = await asyncio.to_thread(build_evening_summary)
    elif k == "birthdays":
        text = await asyncio.to_thread(build_birthdays_list)
    else:
        raise HTTPException(status_code=400, detail="kind must be morning, evening, or birthdays")

    sent = 0
    for cid in _get_allowed_chat_ids():
        if await send_telegram_message(cid, text):
            sent += 1
    return {"status": "ok", "kind": k, "sent": sent}
