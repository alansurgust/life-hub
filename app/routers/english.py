from __future__ import annotations

import asyncio
from typing import Any, Dict

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter()


class RoleplayTurnPayload(BaseModel):
    message: str = ""
    scenario: str = "daily"
    reset: bool = False


@router.post("/api/ai/speaking/roleplay")
async def post_speaking_roleplay_turn(payload: RoleplayTurnPayload) -> Dict[str, Any]:
    msg = (payload.message or "").strip()
    scenario = (payload.scenario or "daily").strip() or "daily"
    if not msg and not payload.reset:
        raise HTTPException(status_code=400, detail="message is required unless reset=true")

    try:
        from app.ai import speaking_assessor
        fn = getattr(speaking_assessor, "handle_roleplay_turn", None)
    except Exception:
        fn = None

    if fn is None:
        return {
            "reply": "Roleplay mode is initializing. Please try again in a moment.",
            "corrections": [],
            "new_vocab_saved": [],
            "active": False,
        }

    try:
        if asyncio.iscoroutinefunction(fn):
            res = await fn("web_ui", msg, scenario=scenario, reset=bool(payload.reset))
        else:
            res = await asyncio.to_thread(fn, "web_ui", msg, scenario=scenario, reset=bool(payload.reset))
    except TypeError:
        # Fallback if handle_roleplay_turn only accepts (chat_id, user_text, scenario=...)
        if payload.reset and not msg:
            return {
                "reply": f"Started new '{scenario}' roleplay session. Say hello whenever you're ready!",
                "corrections": [],
                "new_vocab_saved": [],
                "active": True,
            }
        if asyncio.iscoroutinefunction(fn):
            res = await fn("web_ui", msg, scenario=scenario)
        else:
            res = await asyncio.to_thread(fn, "web_ui", msg, scenario=scenario)

    if not isinstance(res, dict):
        return {
            "reply": str(res or ""),
            "corrections": [],
            "new_vocab_saved": [],
            "active": not bool(payload.reset),
        }

    return {
        "reply": str(res.get("reply") or ""),
        "corrections": list(res.get("corrections") or []),
        "new_vocab_saved": list(res.get("new_vocab_saved") or []),
        "active": bool(res.get("active", not bool(payload.reset))),
        "scenario": str(res.get("scenario") or scenario),
    }
