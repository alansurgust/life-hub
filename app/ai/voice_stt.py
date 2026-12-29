from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.config import get_setting
from app.database import get_db_connection

logger = logging.getLogger("life_hub.voice_stt")

_VOICE_CTX_LOCK = threading.Lock()
_VOICE_CTX_CACHE: Dict[str, Any] = {"ts": 0.0, "whisper_prompt": "", "domain_terms": [], "correction_pairs": []}
_STT_CLIENT_LOCK = threading.Lock()
_STT_ASYNC_CLIENTS: Dict[int, tuple] = {}


def _get_stt_client() -> httpx.AsyncClient:
    try:
        loop = asyncio.get_running_loop()
        loop_id = id(loop)
    except RuntimeError:
        return httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=10.0),
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
        )
    with _STT_CLIENT_LOCK:
        stale = [k for k, (lp, cl) in _STT_ASYNC_CLIENTS.items() if lp.is_closed() or cl.is_closed]
        for k in stale:
            _STT_ASYNC_CLIENTS.pop(k, None)
        entry = _STT_ASYNC_CLIENTS.get(loop_id)
        if entry is not None and entry[0] is loop and not entry[1].is_closed:
            return entry[1]
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=10.0),
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
        )
        _STT_ASYNC_CLIENTS[loop_id] = (loop, client)
        return client

_WHISPER_HALLUCINATIONS = (
    "hãy subscribe cho kênh",
    "ghiền mì gõ",
    "cảm ơn các bạn đã theo dõi",
    "cảm ơn các bạn đã xem",
    "đăng ký kênh",
    "hẹn gặp lại các bạn trong những video",
)


def is_whisper_hallucination(text: str) -> bool:
    low = re.sub(r"[.!?,]+", "", (text or "").strip().lower())
    if not low:
        return True
    return any(h in low for h in _WHISPER_HALLUCINATIONS)


def build_voice_context_bundle() -> Tuple[str, List[str]]:
    """Build dynamic domain vocabulary & concise Whisper prompt (cached 10 min)."""
    now_ts = time.time()
    with _VOICE_CTX_LOCK:
        if _VOICE_CTX_CACHE.get("whisper_prompt") and (now_ts - float(_VOICE_CTX_CACHE.get("ts") or 0)) < 600:
            return str(_VOICE_CTX_CACHE["whisper_prompt"]), list(_VOICE_CTX_CACHE["domain_terms"])

    core_terms = [
        "Tiếng Việt", "Life Hub OS", "HUST", "Bách khoa Hà Nội", "Cơ điện tử",
        "lịch thi", "Nghị định 179", "học bổng STEM", "Google Calendar",
        "Google Maps", "OwnTracks", "SpeakUp", "Journal", "SePay", "Home", "Overnight",
    ]
    dynamic_terms: List[str] = []
    raw_vocab_entries: List[str] = []
    conn = get_db_connection()
    try:
        for r in conn.execute("SELECT name FROM hust_courses WHERE status = 'in_progress'").fetchall():
            if r["name"]:
                dynamic_terms.append(str(r["name"]).strip())
        for r in conn.execute("SELECT name FROM saved_places").fetchall():
            if r["name"]:
                dynamic_terms.append(str(r["name"]).strip())
        for r in conn.execute("SELECT name FROM habits LIMIT 10").fetchall():
            if r["name"]:
                dynamic_terms.append(str(r["name"]).strip())
        row_v = conn.execute("SELECT value FROM settings WHERE key = 'tg_voice_vocab'").fetchone()
        if row_v and row_v["value"]:
            raw_v = str(row_v["value"]).strip()
            try:
                parsed_v = json.loads(raw_v)
                if isinstance(parsed_v, list):
                    raw_vocab_entries.extend(str(x).strip() for x in parsed_v if str(x).strip())
            except Exception:
                raw_vocab_entries.extend(x.strip() for x in raw_v.split(",") if x.strip())
    except Exception:
        pass
    finally:
        conn.close()

    # Separate wrong -> right pairs: only pass the right term to Whisper prompt, apply wrong->right deterministically
    correction_pairs: List[Tuple[str, str]] = []
    for entry in raw_vocab_entries:
        if "->" in entry:
            parts = entry.split("->", 1)
            wrong = parts[0].strip()
            right = parts[1].strip()
            if wrong and right:
                correction_pairs.append((wrong, right))
                dynamic_terms.append(right)
            elif right:
                dynamic_terms.append(right)
            elif wrong:
                dynamic_terms.append(wrong)
        else:
            dynamic_terms.append(entry)

    seen = set()
    all_terms: List[str] = []
    for t in core_terms + dynamic_terms:
        key = t.lower()
        if t and key not in seen:
            seen.add(key)
            all_terms.append(t)

    prompt_parts: List[str] = []
    cur_len = 0
    for t in all_terms:
        add_len = len(t) + (2 if prompt_parts else 0)
        if cur_len + add_len > 480:
            break
        prompt_parts.append(t)
        cur_len += add_len
    whisper_prompt = ", ".join(prompt_parts)

    with _VOICE_CTX_LOCK:
        _VOICE_CTX_CACHE["ts"] = now_ts
        _VOICE_CTX_CACHE["whisper_prompt"] = whisper_prompt
        _VOICE_CTX_CACHE["domain_terms"] = all_terms
        _VOICE_CTX_CACHE["correction_pairs"] = correction_pairs
    return whisper_prompt, all_terms


def get_voice_correction_pairs() -> List[Tuple[str, str]]:
    """Return cached user-defined wrong->right STT correction pairs from tg_voice_vocab."""
    now_ts = time.time()
    with _VOICE_CTX_LOCK:
        has_valid = bool(_VOICE_CTX_CACHE.get("whisper_prompt")) and (now_ts - float(_VOICE_CTX_CACHE.get("ts") or 0)) < 600
        if has_valid:
            return list(_VOICE_CTX_CACHE.get("correction_pairs") or [])
    build_voice_context_bundle()
    with _VOICE_CTX_LOCK:
        return list(_VOICE_CTX_CACHE.get("correction_pairs") or [])


def add_voice_vocab_entry(term_or_wrong: str, right_term: str = "") -> str:
    """Persist a personal STT vocabulary or wrong->right correction rule in Turso settings."""
    t1 = (term_or_wrong or "").strip()
    t2 = (right_term or "").strip()
    if not t1:
        raise ValueError("Từ khóa không được để trống")
    entry = f"{t1} -> {t2}" if t2 else t1

    conn = get_db_connection()
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = 'tg_voice_vocab'").fetchone()
        items: List[str] = []
        if row and row["value"]:
            raw_v = str(row["value"]).strip()
            try:
                parsed = json.loads(raw_v)
                if isinstance(parsed, list):
                    items = [str(x).strip() for x in parsed if str(x).strip()]
            except Exception:
                items = [x.strip() for x in raw_v.split(",") if x.strip()]

        if entry.lower() not in {x.lower() for x in items}:
            items.append(entry)
        conn.execute(
            "INSERT INTO settings (key, value) VALUES ('tg_voice_vocab', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (json.dumps(items, ensure_ascii=False),),
        )
        conn.commit()
    finally:
        conn.close()

    with _VOICE_CTX_LOCK:
        _VOICE_CTX_CACHE["ts"] = 0.0
        _VOICE_CTX_CACHE["whisper_prompt"] = ""
        _VOICE_CTX_CACHE["correction_pairs"] = []
    return entry


_DEFAULT_STT_CORRECTIONS: List[Tuple[str, str]] = [
    (r"\bsau này bạn bảo\b", "sao nãy bạn bảo"),
    (r"\blịch ti\b", "lịch thi"),
    (r"\btông quan\b", "tổng quan"),
    (r"\bô tắc\b", "OwnTracks"),
    (r"\bgiơ nồ\b", "Journal"),
    (r"\bgờ meo\b", "Gmail"),
]


def _post_correct_transcript(text: str) -> str:
    """Apply deterministic Vietnamese STT phrase corrections + user /addstt wrong->right rules."""
    out = (text or "").strip()
    if not out:
        return ""
    for pat, repl in _DEFAULT_STT_CORRECTIONS:
        out = re.sub(pat, repl, out, flags=re.IGNORECASE)
    # Apply user-defined wrong -> right rules deterministically from tg_voice_vocab
    try:
        pairs = get_voice_correction_pairs()
        for wrong, right in pairs:
            if not wrong or not right:
                continue
            pat = r"\b" + re.escape(wrong) + r"\b" if re.match(r"^\w.*\w$|^\w$", wrong) else re.escape(wrong)
            out = re.sub(pat, right, out, flags=re.IGNORECASE)
    except Exception:
        pass
    # Fix study-planning question ending misheard as "học gì chưa" -> "học gì nhỉ"
    if re.search(r"\b(tối nay|hôm nay|mai|bây giờ|giờ|nên|cần)\b", out, re.IGNORECASE):
        out = re.sub(r"\bhọc gì chưa(?=[?.!\s]*$)", "học gì nhỉ", out, flags=re.IGNORECASE)
    return out


async def refine_voice_transcript(raw_text: str, recent_history: Optional[List[Tuple[str, str]]] = None) -> str:
    """Context-aware post-correction for Vietnamese STT transcripts without altering intent."""
    cleaned = await asyncio.to_thread(_post_correct_transcript, raw_text)
    if not cleaned:
        return ""
    openrouter_key = get_setting("OPENROUTER_API_KEY", "openrouter_api_key")
    if not openrouter_key:
        return cleaned

    try:
        from app.ai.llm_client import call_openrouter_json_async

        _, domain_terms = await asyncio.to_thread(build_voice_context_bundle)
        hist = (recent_history or [])[-3:]
        hist_str = "\n".join(f"User: {u}\nAssistant: {a}" for u, a in hist) if hist else "None"

        sp = (
            "Bạn là bộ hiệu đính chính tả Speech-to-Text tiếng Việt cho trợ lý cá nhân Life Hub OS (sinh viên Cơ điện tử HUST). "
            "NHIỆM VỤ DUY NHẤT: Sửa lỗi nghe nhầm âm/dấu tiếng Việt, lỗi phiên âm từ tiếng Anh/tên riêng, và số/tiền đọc thành chữ.\n"
            "Ví dụ sửa: 'lịch ti' -> 'lịch thi', 'gần tối' -> 'gần tôi', 'tông quan' -> 'tổng quan', "
            "'sau này bạn bảo' -> 'sao nãy bạn bảo', 'tối nay học gì chưa' -> 'tối nay học gì nhỉ', "
            "'ô tắc' -> 'OwnTracks', 'giơ nồ' -> 'Journal', 'gờ meo' -> 'Gmail', 'một bảy chín' -> '179', 'bốn lăm ca' -> '45k'.\n"
            "QUY TẮC BẮT BUỘC:\n"
            "- TUYỆT ĐỐI KHÔNG trả lời câu hỏi, KHÔNG thêm ý, KHÔNG đổi ý định người nói.\n"
            "- Nếu câu gốc đã đúng nghĩa, giữ nguyên y hệt.\n"
            "- Chỉ trả về JSON hợp lệ: {\"text\": \"...\"}."
        )
        up = (
            f"Từ khóa & quy tắc sửa cá nhân: {', '.join(domain_terms[:40])}\n"
            f"Hội thoại gần nhất:\n{hist_str}\n\n"
            f"Bản ghi thô từ Whisper: \"{cleaned}\""
        )
        res = await call_openrouter_json_async(sp, up, api_key=openrouter_key, feature="voice_stt")
        refined = str((res or {}).get("text") or "").strip().strip('"')
        if not refined:
            return cleaned
        if len(refined) > max(int(len(cleaned) * 2.2), len(cleaned) + 60):
            return cleaned
        return _post_correct_transcript(refined)
    except Exception as e:
        logger.debug(f"[Voice STT] Refine fallback to raw: {e}")
        return cleaned


async def transcribe_audio_bytes(
    audio_bytes: bytes,
    filename: str = "voice.webm",
    mime_type: str = "",
    *,
    recent_history: Optional[List[Tuple[str, str]]] = None,
    duration_sec: int = 0,
    skip_llm_refine: bool = True,
    language: str = "vi",
) -> Tuple[str, str]:
    """Transcribe raw audio bytes via Groq Whisper and apply deterministic /addstt rules."""
    if not audio_bytes:
        return "", "Dữ liệu âm thanh trống."
    if len(audio_bytes) > 25 * 1024 * 1024:
        return "", "File thoại vượt quá giới hạn 25MB của Groq Whisper."

    groq_key = get_setting("GROQ_API_KEY", "groq_api_key")
    if not groq_key:
        return "", "Chưa cấu hình GROQ_API_KEY để nhận dạng tin nhắn thoại."

    raw_ext = (os.path.splitext(filename or "")[1] or ".webm").lower()
    allowed_exts = {".flac", ".mp3", ".mp4", ".mpeg", ".mpga", ".m4a", ".ogg", ".opus", ".wav", ".webm"}
    ext = ".ogg" if raw_ext == ".oga" or raw_ext not in allowed_exts else raw_ext
    mime_map = {
        ".ogg": "audio/ogg",
        ".opus": "audio/ogg",
        ".mp3": "audio/mpeg",
        ".mpga": "audio/mpeg",
        ".mpeg": "audio/mpeg",
        ".m4a": "audio/mp4",
        ".mp4": "audio/mp4",
        ".wav": "audio/wav",
        ".webm": "audio/webm",
        ".flac": "audio/flac",
    }
    mime = (mime_type or "").split(";")[0].strip() or mime_map.get(ext, "audio/webm")

    try:
        client = _get_stt_client()
        whisper_prompt, _ = await asyncio.to_thread(build_voice_context_bundle)
        last_status = 0
        last_err = ""
        transcript = ""
        is_short_voice = (0 < duration_sec < 15) or (duration_sec <= 0 and len(audio_bytes) < 120_000)
        model_order = (
            ("whisper-large-v3-turbo", "whisper-large-v3")
            if is_short_voice
            else ("whisper-large-v3", "whisper-large-v3-turbo")
        )
        for w_model in model_order:
            form_data = {
                "model": w_model,
                "temperature": "0",
                "prompt": whisper_prompt,
                "response_format": "json",
            }
            if language:
                form_data["language"] = language
            whisper_res = await client.post(
                "https://api.groq.com/openai/v1/audio/transcriptions",
                headers={"Authorization": f"Bearer {groq_key}"},
                files={"file": (f"voice{ext}", audio_bytes, mime)},
                data=form_data,
            )
            if whisper_res.status_code == 400:
                form_no_prompt = {"model": w_model, "language": "vi", "temperature": "0", "response_format": "json"}
                whisper_res = await client.post(
                    "https://api.groq.com/openai/v1/audio/transcriptions",
                    headers={"Authorization": f"Bearer {groq_key}"},
                    files={"file": (f"voice{ext}", audio_bytes, mime)},
                    data=form_no_prompt,
                )
            last_status = whisper_res.status_code
            if whisper_res.status_code == 200:
                transcript = str(whisper_res.json().get("text") or "").strip()
                break
            try:
                err_body = whisper_res.json()
                last_err = str(((err_body.get("error") or {}).get("message")) or "").strip()
            except Exception:
                last_err = whisper_res.text[:160].strip()
            logger.warning(f"[Voice STT] Groq {w_model} HTTP {whisper_res.status_code}: {whisper_res.text[:250]}")

        if last_status != 200:
            detail = f": {last_err[:140]}" if last_err else ""
            return "", f"Groq Whisper lỗi HTTP {last_status}{detail}"
        if not transcript or is_whisper_hallucination(transcript):
            return "", "Không nghe rõ giọng nói (file thoại quá nhỏ hoặc nhiễu). Bạn thử nói lại gần mic hơn nhé."
        if skip_llm_refine:
            return _post_correct_transcript(transcript), ""
        refined = await refine_voice_transcript(transcript, recent_history=recent_history)
        return refined, ""
    except Exception as e:
        logger.warning(f"[Voice STT] Transcribe bytes error: {e}")
        return "", f"Lỗi xử lý tin nhắn thoại: {e}"


async def transcribe_telegram_voice(
    file_id: str,
    bot_token: str,
    recent_history: Optional[List[Tuple[str, str]]] = None,
    duration_sec: int = 0,
    skip_llm_refine: bool = True,
) -> Tuple[str, str]:
    """Download Telegram voice/audio note, transcribe via Groq Whisper, and apply deterministic /addstt rules."""
    if not bot_token:
        return "", "Thiếu TELEGRAM_BOT_TOKEN."

    try:
        client = _get_stt_client()
        meta_res = await client.get(f"https://api.telegram.org/bot{bot_token}/getFile", params={"file_id": file_id})
        if meta_res.status_code != 200:
            return "", f"Không tải được metadata file thoại (HTTP {meta_res.status_code})."
        file_path = (meta_res.json().get("result") or {}).get("file_path") or ""
        if not file_path:
            return "", "Không tìm thấy đường dẫn file thoại trên Telegram."

        audio_res = await client.get(f"https://api.telegram.org/file/bot{bot_token}/{file_path}")
        if audio_res.status_code != 200 or not audio_res.content:
            return "", f"Không tải được nội dung file thoại (HTTP {audio_res.status_code})."
        return await transcribe_audio_bytes(
            audio_res.content,
            filename=file_path,
            recent_history=recent_history,
            duration_sec=duration_sec,
            skip_llm_refine=skip_llm_refine,
        )
    except Exception as e:
        logger.warning(f"[Voice STT] Transcribe error: {e}")
        return "", f"Lỗi xử lý tin nhắn thoại: {e}"
