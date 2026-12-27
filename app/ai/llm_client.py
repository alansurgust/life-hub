from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import threading
import time
from typing import Any, Dict, List, Optional

import httpx

from app.config import get_setting

logger = logging.getLogger("life_hub.llm_client")

_CLIENT_LOCK = threading.Lock()
_SHARED_ASYNC_CLIENTS: Dict[int, tuple] = {}
_SHARED_SYNC_CLIENT: Optional[httpx.Client] = None
_MODEL_COOLDOWN_UNTIL: Dict[str, float] = {}
_MODEL_COOLDOWN_SEC = 60.0

DEFAULT_OPENROUTER_MODELS = (
    "google/gemini-2.5-flash-lite",
    "openai/gpt-4o-mini",
    "google/gemini-2.5-flash",
)


def _mark_model_unhealthy(model: str) -> None:
    if not model:
        return
    with _CLIENT_LOCK:
        _MODEL_COOLDOWN_UNTIL[model] = time.monotonic() + _MODEL_COOLDOWN_SEC


def _mark_model_healthy(model: str) -> None:
    if not model:
        return
    with _CLIENT_LOCK:
        _MODEL_COOLDOWN_UNTIL.pop(model, None)


def _order_candidates_by_health(candidates: List[str]) -> List[str]:
    now_m = time.monotonic()
    with _CLIENT_LOCK:
        healthy = [m for m in candidates if float(_MODEL_COOLDOWN_UNTIL.get(m) or 0.0) <= now_m]
        cooled = [m for m in candidates if float(_MODEL_COOLDOWN_UNTIL.get(m) or 0.0) > now_m]
    return healthy + cooled


def _estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    """Rough per-million-token USD cost estimate for OpenRouter models."""
    m = (model or "").lower()
    if "flash-lite" in m:
        in_rate, out_rate = 0.075, 0.30
    elif "gpt-4o-mini" in m:
        in_rate, out_rate = 0.15, 0.60
    elif "gemini-2.5-flash" in m or "gemini-2.0-flash" in m:
        in_rate, out_rate = 0.15, 0.60
    else:
        in_rate, out_rate = 0.30, 1.20
    return round((max(0, int(input_tokens)) * in_rate + max(0, int(output_tokens)) * out_rate) / 1_000_000.0, 6)


def _log_ai_usage_safe(
    feature: str,
    model: str,
    *,
    input_tokens: int = 0,
    output_tokens: int = 0,
    latency_ms: int = 0,
    success: bool = True,
    error_text: str = "",
    fallback_used: bool = False,
) -> None:
    """Persists OpenRouter telemetry into `ai_usage_logs` safely (no-op if table missing)."""
    try:
        from app.database import get_db_connection
        conn = get_db_connection()
        try:
            cost_usd = _estimate_cost_usd(model, input_tokens, output_tokens)
            conn.execute(
                """
                INSERT INTO ai_usage_logs (
                    feature, model, input_tokens, output_tokens, cost_usd,
                    latency_ms, success, error_text, fallback_used
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(feature or "general")[:60],
                    str(model or "")[:100],
                    int(input_tokens or 0),
                    int(output_tokens or 0),
                    float(cost_usd),
                    int(latency_ms or 0),
                    1 if success else 0,
                    str(error_text or "")[:300],
                    1 if fallback_used else 0,
                ),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception:
        pass


def check_daily_token_budget() -> tuple[bool, int, int]:
    """Checks today's total tokens against `settings['ai_daily_token_budget']`. Returns (exceeded, used, budget)."""
    try:
        import datetime
        from app.database import get_db_connection
        vn_today = (datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7)))).date().isoformat()
        conn = get_db_connection()
        try:
            b_row = conn.execute("SELECT value FROM settings WHERE key = 'ai_daily_token_budget'").fetchone()
            budget = int(float(b_row["value"] or 0)) if (b_row and b_row["value"]) else 0
            if budget <= 0:
                return False, 0, 0
            u_row = conn.execute(
                "SELECT COALESCE(SUM(input_tokens + output_tokens), 0) AS total_tok FROM ai_usage_logs "
                "WHERE substr(datetime(created_at, '+7 hours'), 1, 10) = ?",
                (vn_today,),
            ).fetchone()
            used = int(float(u_row["total_tok"] or 0)) if u_row else 0
            return (used >= budget), used, budget
        finally:
            conn.close()
    except Exception:
        return False, 0, 0


def _get_async_client() -> httpx.AsyncClient:
    try:
        loop = asyncio.get_running_loop()
        loop_id = id(loop)
    except RuntimeError:
        return httpx.AsyncClient(
            timeout=httpx.Timeout(45.0, connect=10.0),
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        )
    with _CLIENT_LOCK:
        stale = [k for k, (lp, cl) in _SHARED_ASYNC_CLIENTS.items() if lp.is_closed() or cl.is_closed]
        for k in stale:
            _SHARED_ASYNC_CLIENTS.pop(k, None)
        entry = _SHARED_ASYNC_CLIENTS.get(loop_id)
        if entry is not None and entry[0] is loop and not entry[1].is_closed:
            return entry[1]
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(45.0, connect=10.0),
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        )
        _SHARED_ASYNC_CLIENTS[loop_id] = (loop, client)
        return client


def _get_sync_client() -> httpx.Client:
    global _SHARED_SYNC_CLIENT
    with _CLIENT_LOCK:
        if _SHARED_SYNC_CLIENT is None or _SHARED_SYNC_CLIENT.is_closed:
            _SHARED_SYNC_CLIENT = httpx.Client(
                timeout=httpx.Timeout(45.0, connect=10.0),
                limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
            )
        return _SHARED_SYNC_CLIENT


def _parse_json_lenient(raw_text: str) -> Dict[str, Any]:
    s = (raw_text or "").strip()
    if s.startswith("```json"):
        s = s[7:]
    elif s.startswith("```"):
        s = s[3:]
    if s.endswith("```"):
        s = s[:-3]
    s = s.strip()
    try:
        parsed = json.loads(s, strict=False)
        return parsed if isinstance(parsed, dict) else {"data": parsed}
    except Exception:
        decoder = json.JSONDecoder(strict=False)
        for ch in ("{", "["):
            idx = s.find(ch)
            while idx != -1:
                try:
                    parsed, _ = decoder.raw_decode(s, idx)
                    return parsed if isinstance(parsed, dict) else {"data": parsed}
                except Exception:
                    idx = s.find(ch, idx + 1)
        m = re.search(r"\{.*\}", s, flags=re.DOTALL)
        if m:
            try:
                parsed = json.loads(m.group(0), strict=False)
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                pass
        raise


def select_model_for_feature(user_text: str = "", default_tier: str = "fast") -> str:
    """Route simple queries to fast Flash-Lite and complex/mutating queries to Flash."""
    configured = (get_setting("OPENROUTER_MODEL", "openrouter_model") or "").strip()
    if configured and configured not in DEFAULT_OPENROUTER_MODELS:
        return configured

    low = (user_text or "").strip().lower()
    needs_smart = default_tier == "smart" or len(low) >= 160 or any(
        kw in low
        for kw in (
            "tách", "chia", "cho vay", "trả trước", "trả bớt", "sửa", "xóa", "xoá",
            "tổng kết", "đánh giá", "lập kế hoạch", "kế hoạch", "so sánh", "tối ưu",
            "lịch thi", "học lại", "cpa", "gpa", "tháng trước", "tuần trước",
        )
    )
    return "google/gemini-2.5-flash" if needs_smart else "google/gemini-2.5-flash-lite"


def _resolve_candidate_models(model: str = "") -> List[str]:
    primary = (model or get_setting("OPENROUTER_MODEL", "openrouter_model") or "google/gemini-2.5-flash-lite").strip()
    if not primary:
        primary = "google/gemini-2.5-flash-lite"
    out: List[str] = []
    for m in (primary, *DEFAULT_OPENROUTER_MODELS):
        if m and m not in out:
            out.append(m)
    return out


def call_openrouter_json_sync(
    system_prompt: str,
    user_prompt: str,
    api_key: str = "",
    model: str = "",
    *,
    feature: str = "general",
    temperature: float = 0.4,
    max_tokens: int = 2048,
    json_mode: bool = True,
    bypass_budget: bool = False,
) -> Dict[str, Any]:
    """Unified sync OpenRouter JSON call with connection pooling, updated fallbacks, max_tokens & telemetry."""
    key = (api_key or get_setting("OPENROUTER_API_KEY", "openrouter_api_key") or "").strip()
    if not key:
        raise RuntimeError("Thiếu OPENROUTER_API_KEY.")
    if not bypass_budget:
        exceeded, used_tok, budget_tok = check_daily_token_budget()
        if exceeded:
            raise RuntimeError(f"Đã chạm ngưỡng token AI trong ngày ({used_tok:,}/{budget_tok:,} tokens).")

    candidates = _order_candidates_by_health(_resolve_candidate_models(model))
    client = _get_sync_client()
    last_err = ""

    for idx, target_model in enumerate(candidates):
        t0 = time.monotonic()
        payload: Dict[str, Any] = {
            "model": target_model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        try:
            res = client.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {key}",
                    "Content-Type": "application/json",
                    "HTTP-Referer": "https://surgust.io.vn",
                    "X-Title": "Life Hub OS",
                },
                json=payload,
            )
            latency_ms = int((time.monotonic() - t0) * 1000)
            if res.status_code == 200:
                body = res.json()
                if isinstance(body, dict) and body.get("error") and not body.get("choices"):
                    err_obj = body["error"]
                    err_msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
                    raise ValueError(f"OpenRouter upstream error: {str(err_msg)[:200]}")
                usage = body.get("usage") or {}
                in_tok = int(usage.get("prompt_tokens") or 0)
                out_tok = int(usage.get("completion_tokens") or 0)
                logger.info(
                    "[LLM] feature=%s model=%s prompt_tokens=%s completion_tokens=%s latency_ms=%d fallback=%s",
                    feature,
                    target_model,
                    in_tok,
                    out_tok,
                    latency_ms,
                    idx > 0,
                )
                _log_ai_usage_safe(
                    feature,
                    target_model,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    latency_ms=latency_ms,
                    success=True,
                    fallback_used=(idx > 0),
                )
                raw_text = (((body.get("choices") or [{}])[0]).get("message") or {}).get("content") or ""
                _mark_model_healthy(target_model)
                return _parse_json_lenient(raw_text)

            last_err = f"OpenRouter API lỗi HTTP {res.status_code}: {res.text[:200]}"
            if res.status_code in (401, 402, 403):
                _log_ai_usage_safe(feature, target_model, latency_ms=latency_ms, success=False, error_text=last_err, fallback_used=(idx > 0))
                raise RuntimeError(last_err)
            if res.status_code >= 500:
                _mark_model_unhealthy(target_model)
            if res.status_code == 429 and idx < len(candidates) - 1:
                retry_after = float(res.headers.get("Retry-After") or 1.0)
                time.sleep(min(max(retry_after, 0.4), 2.5))
            logger.warning(f"[LLM] feature={feature} model={target_model} HTTP {res.status_code} ({latency_ms}ms), trying fallback...")
        except RuntimeError:
            raise
        except Exception as e:
            if isinstance(e, (httpx.TimeoutException, httpx.RequestError)):
                _mark_model_unhealthy(target_model)
            last_err = f"OpenRouter error ({target_model}): {e}"
            logger.warning(f"[LLM] feature={feature} {last_err}, trying fallback...")

    _log_ai_usage_safe(feature, candidates[-1] if candidates else "", success=False, error_text=last_err, fallback_used=(len(candidates) > 1))
    raise RuntimeError(last_err or "Không có model OpenRouter khả dụng.")


async def call_openrouter_json_async(
    system_prompt: str,
    user_prompt: str,
    api_key: str = "",
    model: str = "",
    *,
    feature: str = "general",
    temperature: float = 0.4,
    max_tokens: int = 2048,
    json_mode: bool = True,
    bypass_budget: bool = False,
) -> Dict[str, Any]:
    """Unified async OpenRouter JSON call using shared httpx.AsyncClient with telemetry."""
    key = (api_key or get_setting("OPENROUTER_API_KEY", "openrouter_api_key") or "").strip()
    if not key:
        raise RuntimeError("Thiếu OPENROUTER_API_KEY.")
    if not bypass_budget:
        exceeded, used_tok, budget_tok = await asyncio.to_thread(check_daily_token_budget)
        if exceeded:
            raise RuntimeError(f"Đã chạm ngưỡng token AI trong ngày ({used_tok:,}/{budget_tok:,} tokens).")

    candidates = _order_candidates_by_health(_resolve_candidate_models(model))
    client = _get_async_client()
    last_err = ""

    for idx, target_model in enumerate(candidates):
        t0 = time.monotonic()
        payload: Dict[str, Any] = {
            "model": target_model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        try:
            res = await client.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {key}",
                    "Content-Type": "application/json",
                    "HTTP-Referer": "https://surgust.io.vn",
                    "X-Title": "Life Hub OS",
                },
                json=payload,
            )
            latency_ms = int((time.monotonic() - t0) * 1000)
            if res.status_code == 200:
                body = res.json()
                if isinstance(body, dict) and body.get("error") and not body.get("choices"):
                    err_obj = body["error"]
                    err_msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
                    raise ValueError(f"OpenRouter upstream error: {str(err_msg)[:200]}")
                usage = body.get("usage") or {}
                in_tok = int(usage.get("prompt_tokens") or 0)
                out_tok = int(usage.get("completion_tokens") or 0)
                logger.info(
                    "[LLM] feature=%s model=%s prompt_tokens=%s completion_tokens=%s latency_ms=%d fallback=%s",
                    feature,
                    target_model,
                    in_tok,
                    out_tok,
                    latency_ms,
                    idx > 0,
                )
                await asyncio.to_thread(
                    _log_ai_usage_safe,
                    feature,
                    target_model,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    latency_ms=latency_ms,
                    success=True,
                    fallback_used=(idx > 0),
                )
                raw_text = (((body.get("choices") or [{}])[0]).get("message") or {}).get("content") or ""
                _mark_model_healthy(target_model)
                return _parse_json_lenient(raw_text)

            last_err = f"OpenRouter API lỗi HTTP {res.status_code}: {res.text[:200]}"
            if res.status_code in (401, 402, 403):
                await asyncio.to_thread(_log_ai_usage_safe, feature, target_model, latency_ms=latency_ms, success=False, error_text=last_err, fallback_used=(idx > 0))
                raise RuntimeError(last_err)
            if res.status_code >= 500:
                _mark_model_unhealthy(target_model)
            if res.status_code == 429 and idx < len(candidates) - 1:
                retry_after = float(res.headers.get("Retry-After") or 1.0)
                await asyncio.sleep(min(max(retry_after, 0.4), 2.5))
            logger.warning(f"[LLM] feature={feature} model={target_model} HTTP {res.status_code} ({latency_ms}ms), trying fallback...")
        except RuntimeError:
            raise
        except Exception as e:
            if isinstance(e, (httpx.TimeoutException, httpx.RequestError)):
                _mark_model_unhealthy(target_model)
            last_err = f"OpenRouter error ({target_model}): {e}"
            logger.warning(f"[LLM] feature={feature} {last_err}, trying fallback...")

    await asyncio.to_thread(_log_ai_usage_safe, feature, candidates[-1] if candidates else "", success=False, error_text=last_err, fallback_used=(len(candidates) > 1))
    raise RuntimeError(last_err or "Không có model OpenRouter khả dụng.")


async def call_openrouter_stream_async(
    system_prompt: str,
    user_prompt: str,
    api_key: str = "",
    model: str = "",
    *,
    feature: str = "general_stream",
    temperature: float = 0.4,
    max_tokens: int = 2048,
    json_mode: bool = True,
    bypass_budget: bool = False,
):
    """Async generator streaming OpenRouter SSE chunks: yields {'type':'delta','text':...} then {'type':'final','text':...,'model':...}."""
    key = (api_key or get_setting("OPENROUTER_API_KEY", "openrouter_api_key") or "").strip()
    if not key:
        raise RuntimeError("Thiếu OPENROUTER_API_KEY.")
    if not bypass_budget:
        exceeded, used_tok, budget_tok = await asyncio.to_thread(check_daily_token_budget)
        if exceeded:
            raise RuntimeError(f"Đã chạm ngưỡng token AI trong ngày ({used_tok:,}/{budget_tok:,} tokens).")

    candidates = _order_candidates_by_health(_resolve_candidate_models(model))
    client = _get_async_client()
    last_err = ""

    for idx, target_model in enumerate(candidates):
        t0 = time.monotonic()
        payload: Dict[str, Any] = {
            "model": target_model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        chunks: List[str] = []
        stream_usage: Dict[str, Any] = {}
        try:
            async with client.stream(
                "POST",
                "https://openrouter.ai/api/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {key}",
                    "Content-Type": "application/json",
                    "HTTP-Referer": "https://surgust.io.vn",
                    "X-Title": "Life Hub OS",
                },
                json=payload,
            ) as res:
                if res.status_code != 200:
                    err_body = (await res.aread()).decode("utf-8", errors="ignore")[:200]
                    last_err = f"OpenRouter Stream API lỗi HTTP {res.status_code}: {err_body}"
                    if res.status_code in (401, 402, 403):
                        await asyncio.to_thread(_log_ai_usage_safe, feature, target_model, latency_ms=int((time.monotonic() - t0) * 1000), success=False, error_text=last_err, fallback_used=(idx > 0))
                        raise RuntimeError(last_err)
                    if res.status_code >= 500:
                        _mark_model_unhealthy(target_model)
                    if res.status_code == 429 and idx < len(candidates) - 1:
                        retry_after = float(res.headers.get("Retry-After") or 1.0)
                        await asyncio.sleep(min(max(retry_after, 0.4), 2.5))
                    logger.warning(f"[LLM-Stream] feature={feature} model={target_model} HTTP {res.status_code}, trying fallback...")
                    continue

                async for line in res.aiter_lines():
                    s_line = (line or "").strip()
                    if not s_line or not s_line.startswith("data:"):
                        continue
                    data_str = s_line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        evt = json.loads(data_str)
                    except Exception:
                        continue
                    if isinstance(evt, dict) and evt.get("usage"):
                        stream_usage = evt["usage"]
                    if isinstance(evt, dict) and evt.get("error") and not evt.get("choices"):
                        raise ValueError(f"OpenRouter stream error: {str(evt['error'])[:200]}")
                    delta = (((evt.get("choices") or [{}])[0]).get("delta") or {}).get("content")
                    if delta:
                        chunks.append(delta)
                        yield {"type": "delta", "text": delta}

            full_text = "".join(chunks)
            if not full_text.strip():
                raise ValueError("Empty OpenRouter stream response")
            latency_ms = int((time.monotonic() - t0) * 1000)
            in_tok = int(stream_usage.get("prompt_tokens") or max(1, (len(system_prompt) + len(user_prompt)) // 4))
            out_tok = int(stream_usage.get("completion_tokens") or max(1, len(full_text) // 4))
            logger.info(
                "[LLM-Stream] feature=%s model=%s chars=%d latency_ms=%d fallback=%s",
                feature,
                target_model,
                len(full_text),
                latency_ms,
                idx > 0,
            )
            await asyncio.to_thread(
                _log_ai_usage_safe,
                feature,
                target_model,
                input_tokens=in_tok,
                output_tokens=out_tok,
                latency_ms=latency_ms,
                success=True,
                fallback_used=(idx > 0),
            )
            _mark_model_healthy(target_model)
            yield {"type": "final", "text": full_text, "model": target_model}
            return
        except RuntimeError:
            raise
        except Exception as e:
            if isinstance(e, (httpx.TimeoutException, httpx.RequestError)):
                _mark_model_unhealthy(target_model)
            if chunks:
                partial_txt = "".join(chunks)
                await asyncio.to_thread(
                    _log_ai_usage_safe,
                    feature,
                    target_model,
                    input_tokens=max(1, (len(system_prompt) + len(user_prompt)) // 4),
                    output_tokens=max(1, len(partial_txt) // 4),
                    latency_ms=int((time.monotonic() - t0) * 1000),
                    success=True,
                    fallback_used=(idx > 0),
                )
                yield {"type": "final", "text": partial_txt, "model": target_model}
                return
            last_err = f"OpenRouter stream error ({target_model}): {e}"
            logger.warning(f"[LLM-Stream] feature={feature} {last_err}, trying fallback...")

    await asyncio.to_thread(_log_ai_usage_safe, feature, candidates[-1] if candidates else "", success=False, error_text=last_err, fallback_used=(len(candidates) > 1))
    raise RuntimeError(last_err or "Không có model OpenRouter stream khả dụng.")


async def call_openrouter_vision_async(
    content_parts: List[Dict[str, Any]],
    api_key: str = "",
    models: Optional[List[str]] = None,
    *,
    feature: str = "vision",
    temperature: float = 0.2,
    max_tokens: int = 1024,
    json_mode: bool = False,
    bypass_budget: bool = False,
) -> Any:
    """Shared async OpenRouter multimodal/vision helper with fallback, 401/402/403 fast-fail, 429 backoff & telemetry."""
    key = (api_key or get_setting("OPENROUTER_API_KEY", "openrouter_api_key") or "").strip()
    if not key:
        raise RuntimeError("Thiếu OPENROUTER_API_KEY.")
    if not bypass_budget:
        exceeded, used_tok, budget_tok = await asyncio.to_thread(check_daily_token_budget)
        if exceeded:
            raise RuntimeError(f"Đã chạm ngưỡng token AI trong ngày ({used_tok:,}/{budget_tok:,} tokens).")

    base_cands = list(models) if models else ["google/gemini-2.5-flash-lite", "openai/gpt-4o-mini", "google/gemini-2.5-flash"]
    candidates = _order_candidates_by_health(base_cands)
    client = _get_async_client()
    last_err = ""

    for idx, target_model in enumerate(candidates):
        t0 = time.monotonic()
        payload: Dict[str, Any] = {
            "model": target_model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": content_parts}],
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        try:
            res = await client.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {key}",
                    "Content-Type": "application/json",
                    "HTTP-Referer": "https://surgust.io.vn",
                    "X-Title": "Life Hub OS",
                },
                json=payload,
            )
            latency_ms = int((time.monotonic() - t0) * 1000)
            if res.status_code == 200:
                body = res.json()
                if isinstance(body, dict) and body.get("error") and not body.get("choices"):
                    err_obj = body["error"]
                    err_msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
                    raise ValueError(f"OpenRouter upstream error: {str(err_msg)[:200]}")
                usage = body.get("usage") or {}
                in_tok = int(usage.get("prompt_tokens") or 0)
                out_tok = int(usage.get("completion_tokens") or 0)
                logger.info(
                    "[LLM] feature=%s model=%s prompt_tokens=%s completion_tokens=%s latency_ms=%d fallback=%s",
                    feature,
                    target_model,
                    in_tok,
                    out_tok,
                    latency_ms,
                    idx > 0,
                )
                await asyncio.to_thread(
                    _log_ai_usage_safe,
                    feature,
                    target_model,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    latency_ms=latency_ms,
                    success=True,
                    fallback_used=(idx > 0),
                )
                raw_text = (((body.get("choices") or [{}])[0]).get("message") or {}).get("content") or ""
                if not raw_text.strip():
                    raise ValueError("Empty Vision completion")
                return _parse_json_lenient(raw_text) if json_mode else raw_text.strip()

            last_err = f"OpenRouter Vision HTTP {res.status_code}: {res.text[:200]}"
            if res.status_code in (401, 402, 403):
                await asyncio.to_thread(_log_ai_usage_safe, feature, target_model, latency_ms=latency_ms, success=False, error_text=last_err, fallback_used=(idx > 0))
                raise RuntimeError(last_err)
            if res.status_code == 429 and idx < len(candidates) - 1:
                retry_after = float(res.headers.get("Retry-After") or 1.0)
                await asyncio.sleep(min(max(retry_after, 0.4), 2.5))
            logger.warning(f"[LLM] feature={feature} model={target_model} HTTP {res.status_code} ({latency_ms}ms), trying fallback...")
        except RuntimeError:
            raise
        except Exception as e:
            last_err = f"OpenRouter Vision error ({target_model}): {e}"
            logger.warning(f"[LLM] feature={feature} {last_err}, trying fallback...")

    await asyncio.to_thread(_log_ai_usage_safe, feature, candidates[-1] if candidates else "", success=False, error_text=last_err, fallback_used=(len(candidates) > 1))
    raise RuntimeError(last_err or "Không có model Vision OpenRouter khả dụng.")

async def call_gemini_categorizer(
    transactions: List[Dict[str, Any]],
    categories: List[str],
    api_key: str,
    model: str = "gemini-2.5-flash"
) -> List[Dict[str, Any]]:
    """
    Calls Google Gemini REST API directly with structured output prompt.
    Batch processes multiple transactions to minimize API calls and latency.
    """
    if not api_key:
        return []

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    
    # Prepare batch payload
    items_to_classify = [
        {"id": t.get("id", idx), "description": t.get("description", ""), "amount": t.get("amount", 0), "type": t.get("type", "expense")}
        for idx, t in enumerate(transactions)
    ]

    prompt = f"""Bạn là chuyên gia phân loại chi tiêu và tài chính cá nhân cho người dùng Việt Nam.
Dưới đây là danh sách các giao dịch từ sao kê ngân hàng và danh sách các danh mục hợp lệ:

DANH MỤC HỢP LỆ:
{json.dumps(categories, ensure_ascii=False)}

QUY TẮC PHÂN LOẠI:
- Phân tích nội dung giao dịch (chú ý tên quán, dịch vụ, viết tắt tiếng Việt không dấu như: shopeefood, grab, be, winmart, highlands, tien dien, hoc phi, luong, v.v.).
- Trả về kết quả dưới dạng JSON Array, mỗi phần tử gồm:
  {{"id": <id>, "category": "<tên danh mục chính xác từ danh sách trên>", "confidence": <số từ 0.0 đến 1.0>}}

GIAO DỊCH CẦN PHÂN LOẠI:
{json.dumps(items_to_classify, ensure_ascii=False)}

CHỈ TRẢ VỀ DUY NHẤT MẢNG JSON HỢP LỆ, KHÔNG KÈM GIẢI THÍCH HAY MARKDOWN.
"""

    payload = {
        "contents": [
            {
                "parts": [{"text": prompt}]
            }
        ],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json"
        }
    }

    try:
        client = _get_async_client()
        resp = await client.post(url, json=payload)
        if resp.status_code != 200:
            logger.error(f"Gemini API error: {resp.status_code} - {resp.text}")
            return []

        data = resp.json()
        text_resp = data["candidates"][0]["content"]["parts"][0]["text"]

        # Clean possible markdown block
        text_resp = text_resp.strip()
        if text_resp.startswith("```json"):
            text_resp = text_resp[7:]
        if text_resp.startswith("```"):
            text_resp = text_resp[3:]
        if text_resp.endswith("```"):
            text_resp = text_resp[:-3]

        result_list = json.loads(text_resp.strip())
        return result_list if isinstance(result_list, list) else []

    except Exception as e:
        logger.error(f"Failed to query Gemini API: {e}")
        return []

async def call_openai_categorizer(
    transactions: List[Dict[str, Any]],
    categories: List[str],
    api_key: str,
    base_url: str = "https://api.openai.com/v1",
    model: str = "gpt-4o-mini"
) -> List[Dict[str, Any]]:
    """
    Calls OpenAI / Ollama compatible endpoint for categorization.
    """
    items_to_classify = [
        {"id": t.get("id", idx), "description": t.get("description", ""), "amount": t.get("amount", 0), "type": t.get("type", "expense")}
        for idx, t in enumerate(transactions)
    ]

    prompt = f"""Bạn là trợ lý tài chính thông minh phân loại chi tiêu ngân hàng Việt Nam.
Danh mục: {json.dumps(categories, ensure_ascii=False)}

Hãy phân loại danh sách sau và trả về JSON Array [ {{"id": ..., "category": "...", "confidence": 0.9}} ]:
{json.dumps(items_to_classify, ensure_ascii=False)}
"""

    headers = {
        "Content-Type": "application/json",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload: Dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": "You are a Vietnamese financial categorization AI. Respond only in pure JSON."},
            {"role": "user", "content": prompt}
        ],
        "temperature": 0.1,
        "max_tokens": 2048,
    }
    if "gpt-4" in model:
        payload["response_format"] = {"type": "json_object"}

    try:
        endpoint = f"{base_url.rstrip('/')}/chat/completions"
        client = _get_async_client()
        resp = await client.post(endpoint, headers=headers, json=payload)
        if resp.status_code != 200:
            logger.error(f"OpenAI error: {resp.status_code} - {resp.text}")
            return []

        data = resp.json()
        content = data["choices"][0]["message"]["content"].strip()

        # Clean markdown
        if content.startswith("```json"):
            content = content[7:]
        if content.startswith("```"):
            content = content[3:]
        if content.endswith("```"):
            content = content[:-3]

        parsed = json.loads(content.strip())
        if isinstance(parsed, list):
            return parsed
        elif isinstance(parsed, dict):
            for val in parsed.values():
                if isinstance(val, list):
                    return val
        return []
    except Exception as e:
        logger.error(f"Failed to query OpenAI API: {e}")
        return []
