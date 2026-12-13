import datetime
import hmac
import os
from typing import Any, Dict, List, Optional, Tuple
from fastapi import APIRouter, HTTPException, Query, Request

router = APIRouter()


@router.post("/api/webhook/telegram")
async def telegram_webhook(request: Request) -> Dict[str, Any]:
    from app.ai.telegram_bot import get_webhook_secret
    secret = get_webhook_secret()
    if not secret:
        from app.main import is_cloud_instance
        if is_cloud_instance():
            raise HTTPException(status_code=503, detail="Telegram webhook secret is not configured")
    if secret:
        provided = (request.headers.get("X-Telegram-Bot-Api-Secret-Token") or "").strip()
        if not provided or not hmac.compare_digest(provided, secret):
            raise HTTPException(status_code=401, detail="Invalid Telegram webhook secret")

    from app.ai.telegram_bot import handle_telegram_update
    from app.main import sync_manager

    try:
        update = await request.json()
    except Exception:
        return {"ok": True}

    mutated = await handle_telegram_update(update)
    if mutated:
        sync_manager.broadcast({
            "event": "data_changed",
            "source": "telegram_bot",
            "timestamp": datetime.datetime.now().isoformat(),
        })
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
        text = build_evening_summary()
    elif k == "birthdays":
        text = build_birthdays_list()
    else:
        raise HTTPException(status_code=400, detail="kind must be morning, evening, or birthdays")

    sent = 0
    for cid in _get_allowed_chat_ids():
        if await send_telegram_message(cid, text):
            sent += 1
    return {"status": "ok", "kind": k, "sent": sent}
