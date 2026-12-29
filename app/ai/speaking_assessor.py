import json
import logging
import os
import re
import threading
from typing import Any, Dict, List, Optional

logger = logging.getLogger("life_hub.speaking_assessor")

# Distilled from nexaforgelab/english-skill & zhuya624-cell/english-practice-skill
# Focused on everyday natural spoken English (non-IELTS, encouraging, actionable).
SPEAKING_COACH_SYSTEM_INSTRUCTION = """You are a friendly, encouraging everyday English speaking coach (like a supportive native-speaking friend and podcast host, NOT an academic IELTS examiner).
Your learner is a Vietnamese speaker practicing natural daily and workplace English conversation.

### Evaluation Dimensions (1–10 scale, 1 decimal place)
- Scoring baseline: Be fair and motivating. If the learner communicates their meaning understandably, start around 6.0 and adjust up/down objectively.
1. **pronunciation** (Phát âm): Clarity of articulation, final consonants (-s, -ed, -t, -k), consonant clusters, and word stress. Use the provided Whisper `low_confidence_words` (probability < 0.7) as concrete acoustic evidence of unclear pronunciation.
2. **fluency** (Độ trôi chảy): Natural conversational pace (ideal ~110–155 WPM), smooth flow, and pause control based on `wpm` and `hesitations` (> 0.6s pauses).
3. **vocabulary** (Từ vựng): Natural word choice, collocations, and variety (avoiding repetitive basic words like "very good", "after that").
4. **grammar** (Ngữ pháp): Spoken grammar accuracy—consistent past/present tense, subject-verb agreement, prepositions, and natural sentence structure.

### Coaching Rules
- **Selective, High-Impact Corrections**: Only list corrections that affect clarity, sound noticeably unnatural, or show recurring patterns (e.g., tense mix-ups, missing endings, word-for-word Vietnamese translations). Do NOT nitpick tiny slips of the tongue. Keep `corrections` to at most 3 items.
- **Concise Summary Fields (Required)**:
  - `feedback`: 2–3 crisp, encouraging sentences summarizing overall delivery and the main focus area.
  - `highlights`: 1–2 short sentences praising specific strong words, phrasing, or structure the learner used.
  - `improvements`: A single concise string listing the top 3 concrete fixes numbered `1) ... 2) ... 3) ...`.
- **Actionable Pronunciation Tips (in clear, simple English)**: For `unclear_words`, prioritize words from Whisper `low_confidence_words` (at most 3 most useful words). Give standard IPA and a short, concrete physical articulation tip in clear English (e.g., tongue placement, mouth shape, stressed syllable, or final consonant release).
- **Concise English Explanations**: All `tip` and `reason` explanations MUST be short (1 sentence), clear, and written in simple, natural English.
- **Native Vibe Upgrades**: Rewrite the learner's key message in 2 short, natural, idiomatic English versions (1–2 sentences each) keeping their original meaning:
  - `casual`: How a native friend would say it in relaxed everyday chat.
  - `polite`: How to say it smoothly and professionally at work or with acquaintances.
- **Podcast-Style Follow-Up Question**: Ask 1 short, engaging, open-ended English follow-up question about details, feelings, or "why" so the learner immediately wants to hit record and keep talking.

### Output Format
Return ONLY valid JSON matching this exact schema (no markdown fences, no extra text):
{
  "scores": {
    "pronunciation": 6.5,
    "fluency": 6.5,
    "vocabulary": 6.5,
    "grammar": 6.0,
    "average": 6.4
  },
  "feedback": "2-3 crisp, encouraging sentences summarizing delivery and main focus.",
  "highlights": "1-2 short sentences praising strong vocabulary, phrasing, or structure.",
  "improvements": "1) First concise fix. 2) Second concise fix. 3) Third concise fix.",
  "unclear_words": [
    { "word": "example", "ipa": "/ɪɡˈzæmpəl/", "tip": "Stress the 2nd syllable and clearly release the /z/ and final /l/." }
  ],
  "corrections": [
    { "original": "I go yesterday", "fixed": "I went yesterday", "reason": "Use past simple 'went' for a completed action yesterday." }
  ],
  "native_alternatives": {
    "casual": "Short natural casual rewrite...",
    "polite": "Short natural polite/workplace rewrite..."
  },
  "follow_up_question": "Engaging open-ended English question?"
}
"""

_whisper_model = None
_whisper_lock = threading.Lock()


def _get_whisper_model():
    global _whisper_model
    if _whisper_model is not None:
        return _whisper_model

    with _whisper_lock:
        if _whisper_model is not None:
            return _whisper_model

        from faster_whisper import WhisperModel

        is_cloud = bool(os.environ.get("RENDER") or os.environ.get("RENDER_EXTERNAL_URL"))
        default_size = "tiny.en" if is_cloud else "small.en"
        model_size = os.environ.get("WHISPER_MODEL", default_size).strip() or default_size
        logger.info(f"[SpeakingAssessor] Loading faster-whisper model: {model_size} (int8, cpu)")
        _whisper_model = WhisperModel(model_size, device="cpu", compute_type="int8")
        return _whisper_model


def analyze_audio_with_whisper(audio_path: str) -> Dict[str, Any]:
    """
    Runs faster-whisper with word_timestamps=True to extract:
    - transcript
    - wpm (words per minute)
    - hesitations (pauses > 0.6s between consecutive words)
    - low_confidence_words (words with probability < 0.7)
    """
    model = _get_whisper_model()
    is_cloud = bool(os.environ.get("RENDER") or os.environ.get("RENDER_EXTERNAL_URL"))
    segments, info = model.transcribe(
        audio_path,
        language="en",
        beam_size=1,
        word_timestamps=True,
        vad_filter=(not is_cloud),
    )

    transcript_parts: List[str] = []
    all_words: List[Dict[str, Any]] = []

    for seg in segments:
        txt = (seg.text or "").strip()
        if txt:
            transcript_parts.append(txt)
        if seg.words:
            for w in seg.words:
                w_text = (w.word or "").strip()
                if not w_text:
                    continue
                all_words.append({
                    "word": w_text,
                    "start": float(w.start or 0.0),
                    "end": float(w.end or 0.0),
                    "probability": float(w.probability if w.probability is not None else 1.0),
                })

    transcript = " ".join(transcript_parts).strip()
    total_words = len(all_words)

    if total_words > 0:
        span_sec = max(all_words[-1]["end"] - all_words[0]["start"], 1.0)
        duration_sec = max(float(getattr(info, "duration", 0.0) or 0.0), span_sec, 1.0)
        effective_sec = span_sec if span_sec >= 2.0 else duration_sec
        wpm = int(round((total_words / effective_sec) * 60.0))
    else:
        wpm = 0

    hesitations = 0
    for i in range(1, total_words):
        gap = all_words[i]["start"] - all_words[i - 1]["end"]
        if gap > 0.6:
            hesitations += 1

    seen_low = set()
    low_confidence_words: List[Dict[str, Any]] = []
    for w in sorted(all_words, key=lambda x: x["probability"]):
        if w["probability"] >= 0.7:
            continue
        cleaned = re.sub(r"^[^a-zA-Z0-9']+|[^a-zA-Z0-9']+$", "", w["word"])
        key = cleaned.lower()
        if not key or len(key) < 2 or key in seen_low:
            continue
        seen_low.add(key)
        low_confidence_words.append({
            "word": cleaned,
            "probability": round(w["probability"], 2),
        })
        if len(low_confidence_words) >= 12:
            break

    return {
        "transcript": transcript,
        "wpm": wpm,
        "hesitations": hesitations,
        "low_confidence_words": low_confidence_words,
    }


def _clamp_score_1_10(val: Any, default: float = 6.0) -> float:
    try:
        num = float(val)
    except Exception:
        return default
    if num != num:
        return default
    return max(1.0, min(10.0, round(num, 1)))


def _parse_json_response(raw_text: str) -> Dict[str, Any]:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text, strict=False)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            return json.loads(text[start:end + 1], strict=False)
        raise


def _normalize_assessment_payload(
    parsed: Dict[str, Any],
    transcript: str,
    wpm: int,
    hesitations: int,
) -> Dict[str, Any]:
    sc_raw = parsed.get("scores") or {}
    pron = _clamp_score_1_10(sc_raw.get("pronunciation"))
    flu = _clamp_score_1_10(sc_raw.get("fluency"))
    voc = _clamp_score_1_10(sc_raw.get("vocabulary"))
    gram = _clamp_score_1_10(sc_raw.get("grammar"))
    avg = round((pron + flu + voc + gram) / 4.0, 1)

    unclear_clean = []
    for item in parsed.get("unclear_words") or []:
        if isinstance(item, dict) and str(item.get("word") or "").strip():
            unclear_clean.append({
                "word": str(item.get("word")).strip(),
                "ipa": str(item.get("ipa") or "").strip(),
                "tip": str(item.get("tip") or "").strip(),
            })

    unclear_clean = unclear_clean[:3]

    corrections_clean = []
    for item in parsed.get("corrections") or []:
        if isinstance(item, dict) and str(item.get("original") or "").strip():
            corrections_clean.append({
                "original": str(item.get("original")).strip(),
                "fixed": str(item.get("fixed") or "").strip(),
                "reason": str(item.get("reason") or "").strip(),
            })
    corrections_clean = corrections_clean[:3]

    feedback_str = str(parsed.get("feedback") or "").strip()
    highlights_str = str(parsed.get("highlights") or "").strip()
    improvements_str = str(parsed.get("improvements") or "").strip()
    if not improvements_str and corrections_clean:
        improvements_str = " ".join(
            f"{idx}) Say '{c['fixed']}' instead of '{c['original']}'."
            for idx, c in enumerate(corrections_clean, start=1)
            if c.get("fixed")
        )

    native_raw = parsed.get("native_alternatives") or {}
    return {
        "transcript": transcript,
        "metrics": {
            "wpm": int(wpm),
            "hesitations": int(hesitations),
        },
        "scores": {
            "pronunciation": pron,
            "fluency": flu,
            "vocabulary": voc,
            "grammar": gram,
            "average": avg,
        },
        "feedback": feedback_str,
        "highlights": highlights_str,
        "improvements": improvements_str,
        "unclear_words": unclear_clean,
        "corrections": corrections_clean,
        "native_alternatives": {
            "casual": str(native_raw.get("casual") or "").strip(),
            "polite": str(native_raw.get("polite") or "").strip(),
        },
        "follow_up_question": str(parsed.get("follow_up_question") or "").strip(),
    }


def _compute_reading_accuracy(reference_text: str, transcript: str) -> Dict[str, Any]:
    from difflib import SequenceMatcher
    ref_words = re.findall(r"[a-zA-Z0-9']+", (reference_text or "").lower())
    hyp_words = re.findall(r"[a-zA-Z0-9']+", (transcript or "").lower())
    if not ref_words:
        return {"accuracy_pct": 0, "missed_or_changed": []}

    sm = SequenceMatcher(None, ref_words, hyp_words)
    matched = sum(block.size for block in sm.get_matching_blocks())
    acc_pct = int(round((matched / len(ref_words)) * 100))

    missed = []
    seen = set()
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag in ("replace", "delete"):
            for w in ref_words[i1:i2]:
                if len(w) >= 2 and w not in seen:
                    seen.add(w)
                    missed.append(w)
                    if len(missed) >= 10:
                        break
        if len(missed) >= 10:
            break
    return {"accuracy_pct": min(100, max(0, acc_pct)), "missed_or_changed": missed}


def _build_assessment_payload(
    transcript: str,
    wpm: int,
    hesitations: int,
    low_confidence_words: List[Dict[str, Any]],
    topic: str = "",
    question: str = "",
    reference_text: str = "",
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "mode": "read_aloud" if (reference_text or "").strip() else "free_speaking",
        "topic": topic or "Everyday English Speaking Practice",
        "prompt_question": question or "",
        "transcript": transcript,
        "metrics": {
            "wpm": wpm,
            "hesitations_over_0_6s": hesitations,
            "low_confidence_words": low_confidence_words,
        },
    }
    if (reference_text or "").strip():
        ra = _compute_reading_accuracy(reference_text, transcript)
        payload["reference_text"] = reference_text.strip()
        payload["reading_accuracy_pct"] = ra["accuracy_pct"]
        payload["missed_or_changed_words"] = ra["missed_or_changed"]
    return payload


def _call_openrouter_json(
    system_prompt: str,
    user_prompt: str,
    api_key: str,
    model: str = "",
) -> Dict[str, Any]:
    from app.ai.llm_client import call_openrouter_json_sync
    return call_openrouter_json_sync(
        system_prompt,
        user_prompt,
        api_key=api_key,
        model=model,
        feature="openrouter_json",
    )


def generate_reading_passage(
    topic: str = "",
    level: str = "B1-B2",
    api_key: str = "",
    openrouter_api_key: str = "",
) -> Dict[str, Any]:
    """
    Generates a natural ~75-95 word English read-aloud passage with IPA key words and a Vietnamese focus tip.
    """
    sys_prompt = """You are an English speaking coach creating a short, natural everyday read-aloud passage (75–95 words) for a Vietnamese learner.
Return ONLY valid JSON matching this schema:
{
  "title": "Short engaging title",
  "passage": "A natural 75-95 word paragraph in everyday spoken English (good rhythm, clear phrasing, realistic contractions).",
  "focus_tip": "1 short practical tip in English about which sounds, endings (-s/-ed), or linking to pay attention to while reading.",
  "key_words": [
    { "word": "example", "ipa": "/ɪɡˈzæmpəl/", "meaning": "short clear English definition" }
  ]
}
Include 4-5 useful words in key_words from the passage."""

    user_prompt = (
        f"Create a fresh read-aloud English passage.\n"
        f"- Level: {level or 'B1-B2'}\n"
        f"- Topic: {topic.strip() if topic and topic.strip() else 'Everyday life, work, tech, or personal growth (pick an engaging random topic)'}"
    )

    if (openrouter_api_key or "").strip():
        parsed = _call_openrouter_json(sys_prompt, user_prompt, openrouter_api_key.strip())
    else:
        from google import genai
        from google.genai import types
        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=user_prompt,
            config=types.GenerateContentConfig(
                system_instruction=sys_prompt,
                response_mime_type="application/json",
                temperature=0.7,
            ),
        )
        parsed = _parse_json_response(getattr(response, "text", "") or "")

    kw_clean = []
    for k in parsed.get("key_words") or []:
        if isinstance(k, dict) and str(k.get("word") or "").strip():
            kw_clean.append({
                "word": str(k.get("word")).strip(),
                "ipa": str(k.get("ipa") or "").strip(),
                "meaning": str(k.get("meaning") or "").strip(),
            })

    return {
        "title": str(parsed.get("title") or "Daily Read-Aloud Practice").strip(),
        "passage": str(parsed.get("passage") or "").strip(),
        "focus_tip": str(parsed.get("focus_tip") or "").strip(),
        "key_words": kw_clean,
    }


def assess_with_gemini(
    transcript: str,
    wpm: int,
    hesitations: int,
    low_confidence_words: List[Dict[str, Any]],
    api_key: str,
    topic: str = "",
    question: str = "",
    reference_text: str = "",
) -> Dict[str, Any]:
    """
    Calls Gemini 2.5 Flash via the official `google-genai` SDK with structured JSON output.
    """
    from google import genai
    from google.genai import types

    user_payload = _build_assessment_payload(
        transcript, wpm, hesitations, low_confidence_words, topic, question, reference_text
    )
    extra_rule = (
        "\nThis is a READ-ALOUD attempt: compare `transcript` against `reference_text` "
        "(`reading_accuracy_pct` and `missed_or_changed_words`). Put mispronounced or skipped words in "
        "`unclear_words` with IPA + concise English articulation tips, and phrase mismatches in `corrections`."
        if (reference_text or "").strip() else ""
    )

    client = genai.Client(api_key=api_key)
    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=(
            "Analyze the following English speaking attempt and return the JSON assessment strictly "
            "following the schema in your instructions:" + extra_rule + "\n\n"
            + json.dumps(user_payload, ensure_ascii=False, indent=2)
        ),
        config=types.GenerateContentConfig(
            system_instruction=SPEAKING_COACH_SYSTEM_INSTRUCTION,
            response_mime_type="application/json",
            temperature=0.4,
        ),
    )

    raw_text = getattr(response, "text", "") or ""
    parsed = _parse_json_response(raw_text)
    res = _normalize_assessment_payload(parsed, transcript, wpm, hesitations)
    if (reference_text or "").strip():
        res["mode"] = "read_aloud"
        res["accuracy_pct"] = user_payload.get("reading_accuracy_pct", 0)
    return res


def assess_with_openrouter(
    transcript: str,
    wpm: int,
    hesitations: int,
    low_confidence_words: List[Dict[str, Any]],
    api_key: str,
    topic: str = "",
    question: str = "",
    model: str = "",
    reference_text: str = "",
) -> Dict[str, Any]:
    """
    Calls OpenRouter chat completions API with automatic fallback across live models.
    """
    user_payload = _build_assessment_payload(
        transcript, wpm, hesitations, low_confidence_words, topic, question, reference_text
    )
    extra_rule = (
        "\nThis is a READ-ALOUD attempt: compare `transcript` against `reference_text` "
        "(`reading_accuracy_pct` and `missed_or_changed_words`). Put mispronounced or skipped words in "
        "`unclear_words` with IPA + concise English articulation tips, and phrase mismatches in `corrections`."
        if (reference_text or "").strip() else ""
    )
    user_prompt = (
        "Analyze the following English speaking attempt and return the JSON assessment strictly "
        "following the schema in your instructions:" + extra_rule + "\n\n"
        + json.dumps(user_payload, ensure_ascii=False, indent=2)
    )
    parsed = _call_openrouter_json(SPEAKING_COACH_SYSTEM_INSTRUCTION, user_prompt, api_key, model)
    res = _normalize_assessment_payload(parsed, transcript, wpm, hesitations)
    if (reference_text or "").strip():
        res["mode"] = "read_aloud"
        res["accuracy_pct"] = user_payload.get("reading_accuracy_pct", 0)
    return res


_GROQ_CLIENT_LOCK = threading.Lock()
_GROQ_SYNC_CLIENT: Any = None


def _get_groq_sync_client():
    global _GROQ_SYNC_CLIENT
    import httpx
    with _GROQ_CLIENT_LOCK:
        if _GROQ_SYNC_CLIENT is None or _GROQ_SYNC_CLIENT.is_closed:
            _GROQ_SYNC_CLIENT = httpx.Client(
                timeout=httpx.Timeout(45.0, connect=10.0),
                limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
            )
        return _GROQ_SYNC_CLIENT


def analyze_audio_with_groq(audio_path: str, groq_api_key: str) -> Dict[str, Any]:
    """
    Uses Groq's ultra-fast `whisper-large-v3-turbo` with word timestamps (~1-2s for 5 min audio, 0MB local RAM).
    """
    import time
    import httpx

    fname = os.path.basename(audio_path) or "recording.webm"
    client = _get_groq_sync_client()
    res = None
    last_exc: Optional[Exception] = None
    for attempt in range(3):
        try:
            with open(audio_path, "rb") as f:
                res = client.post(
                    "https://api.groq.com/openai/v1/audio/transcriptions",
                    headers={"Authorization": f"Bearer {groq_api_key}"},
                    files={"file": (fname, f, "application/octet-stream")},
                    data={
                        "model": "whisper-large-v3-turbo",
                        "language": "en",
                        "response_format": "verbose_json",
                        "timestamp_granularities[]": ["word", "segment"],
                    },
                    timeout=45.0,
                )
        except (httpx.TimeoutException, httpx.RequestError) as ex:
            last_exc = ex
            if attempt < 2:
                time.sleep(1.0 * (attempt + 1))
                continue
            raise RuntimeError(f"Groq Whisper network error: {ex}") from ex
        if res.status_code == 429 and attempt < 2:
            time.sleep(min(max(float(res.headers.get("Retry-After") or 1.0), 0.5), 3.0))
            continue
        if res.status_code >= 500 and attempt < 2:
            time.sleep(1.0 * (attempt + 1))
            continue
        break
    if res is None:
        raise RuntimeError(f"Groq Whisper failed: {last_exc}")
    if res.status_code != 200:
        raise RuntimeError(f"Groq Whisper API lỗi HTTP {res.status_code}: {res.text[:200]}")

    body = res.json()
    transcript = str(body.get("text") or "").strip()
    words = body.get("words") or []
    total_words = len(words)

    if total_words > 0:
        first_s = float(words[0].get("start") or 0.0)
        last_e = float(words[-1].get("end") or 0.0)
        span_sec = max(last_e - first_s, 1.0)
        dur_sec = max(float(body.get("duration") or 0.0), span_sec, 1.0)
        effective_sec = span_sec if span_sec >= 2.0 else dur_sec
        wpm = int(round((total_words / effective_sec) * 60.0))
    else:
        wpm = 0

    hesitations = 0
    for i in range(1, total_words):
        gap = float(words[i].get("start") or 0.0) - float(words[i - 1].get("end") or 0.0)
        if gap > 0.6:
            hesitations += 1

    low_confidence_words: List[Dict[str, Any]] = []
    seen_low = set()
    for seg in body.get("segments") or []:
        avg_lp = seg.get("avg_logprob")
        if avg_lp is not None and float(avg_lp) < -0.45:
            for tok in str(seg.get("text") or "").split():
                cleaned = re.sub(r"^[^a-zA-Z0-9']+|[^a-zA-Z0-9']+$", "", tok)
                key = cleaned.lower()
                if len(key) >= 3 and key not in seen_low:
                    seen_low.add(key)
                    low_confidence_words.append({"word": cleaned, "probability": 0.6})
                    if len(low_confidence_words) >= 8:
                        break
        if len(low_confidence_words) >= 8:
            break

    return {
        "transcript": transcript,
        "wpm": wpm,
        "hesitations": hesitations,
        "low_confidence_words": low_confidence_words,
    }


def upload_audio_to_gdrive(
    audio_bytes: bytes,
    filename: str,
    mime_type: str,
    webhook_url: str,
    topic: str = "",
) -> Dict[str, Any]:
    """
    Uploads recorded/uploaded audio to Google Drive via a Google Apps Script Web App (`GDRIVE_WEBHOOK_URL`).
    Never raises — returns {"saved": True/False, ...}.
    """
    import base64
    import datetime
    import httpx

    url = (webhook_url or "").strip()
    if not url:
        return {"saved": False, "error": "not_configured"}

    _, ext = os.path.splitext(filename or "recording.webm")
    if not ext:
        ext = ".webm"

    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", (topic or "").strip()).strip("_")[:32]
    vn_now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7)))
    ts = vn_now.strftime("%Y-%m-%d_%H-%M-%S")
    clean_name = f"SpeakUp_{ts}{'_' + slug if slug else ''}{ext.lower()}"

    try:
        b64 = base64.b64encode(audio_bytes).decode("ascii")
        res = httpx.post(
            url,
            json={
                "filename": clean_name,
                "mimeType": mime_type or "audio/webm",
                "folder": "SpeakUp Recordings",
                "data": b64,
            },
            follow_redirects=True,
            timeout=30.0,
        )
        if res.status_code == 200:
            body = res.json()
            if body.get("ok"):
                return {
                    "saved": True,
                    "filename": body.get("name") or clean_name,
                    "url": body.get("url") or "",
                    "id": body.get("id") or "",
                }
            return {"saved": False, "error": str(body.get("error") or "drive_error")}
        return {"saved": False, "error": f"HTTP {res.status_code}"}
    except Exception as ex:
        logger.warning(f"[SpeakUp -> Drive] Upload failed: {ex}")
        return {"saved": False, "error": str(ex)[:120]}


def assess_speaking_file(
    audio_path: str,
    api_key: str = "",
    topic: str = "",
    question: str = "",
    openrouter_api_key: str = "",
    openrouter_model: str = "",
    groq_api_key: str = "",
    reference_text: str = "",
) -> Dict[str, Any]:
    if (groq_api_key or "").strip():
        whisper_res = analyze_audio_with_groq(audio_path, groq_api_key.strip())
    elif os.environ.get("RENDER") or os.environ.get("RENDER_EXTERNAL_URL"):
        raise ValueError("Trên Render Free (512MB RAM) cần cấu hình biến GROQ_API_KEY để chuyển giọng nói thành văn bản (tránh tràn bộ nhớ).")
    else:
        whisper_res = analyze_audio_with_whisper(audio_path)
    transcript = whisper_res["transcript"]
    if not transcript:
        raise ValueError("No English speech detected in the recording. Please speak clearly or check your microphone.")

    if (openrouter_api_key or "").strip():
        return assess_with_openrouter(
            transcript=transcript,
            wpm=whisper_res["wpm"],
            hesitations=whisper_res["hesitations"],
            low_confidence_words=whisper_res["low_confidence_words"],
            api_key=openrouter_api_key.strip(),
            topic=topic,
            question=question,
            model=openrouter_model,
            reference_text=reference_text,
        )

    return assess_with_gemini(
        transcript=transcript,
        wpm=whisper_res["wpm"],
        hesitations=whisper_res["hesitations"],
        low_confidence_words=whisper_res["low_confidence_words"],
        api_key=api_key,
        topic=topic,
        question=question,
        reference_text=reference_text,
    )


_ROLEPLAY_LOCK = threading.Lock()
_ROLEPLAY_SESSIONS: Dict[str, Dict[str, Any]] = {}


def _save_roleplay_session_db(chat_id: str, session_data: Optional[Dict[str, Any]]) -> None:
    """Persist or clear roleplay session in settings so Render restarts preserve active sessions."""
    try:
        from app.database import get_db_connection
        key = f"tg_roleplay_{str(chat_id)}"
        conn = get_db_connection()
        try:
            if session_data is None:
                conn.execute("DELETE FROM settings WHERE key = ?", (key,))
            else:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, json.dumps(session_data, ensure_ascii=False)),
                )
            conn.commit()
        finally:
            conn.close()
    except Exception:
        pass


def _load_roleplay_session_db(chat_id: str) -> Optional[Dict[str, Any]]:
    try:
        from app.database import get_db_connection
        key = f"tg_roleplay_{str(chat_id)}"
        conn = get_db_connection()
        try:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            if not row or not row["value"]:
                return None
            parsed = json.loads(str(row["value"]))
            if isinstance(parsed, dict) and parsed.get("active"):
                raw_h = parsed.get("history") or []
                hist = [(str(p[0]), str(p[1])) for p in raw_h if isinstance(p, (list, tuple)) and len(p) == 2][-8:]
                return {"active": True, "scenario": str(parsed.get("scenario") or "daily"), "history": hist}
        finally:
            conn.close()
    except Exception:
        pass
    return None


def clear_roleplay_session(chat_id: str) -> None:
    with _ROLEPLAY_LOCK:
        _ROLEPLAY_SESSIONS.pop(str(chat_id), None)
    _save_roleplay_session_db(str(chat_id), None)


def is_roleplay_active(chat_id: str) -> Optional[str]:
    cid = str(chat_id)
    with _ROLEPLAY_LOCK:
        entry = _ROLEPLAY_SESSIONS.get(cid)
        if entry and entry.get("active"):
            return str(entry.get("scenario") or "daily")
    db_entry = _load_roleplay_session_db(cid)
    if db_entry and db_entry.get("active"):
        with _ROLEPLAY_LOCK:
            _ROLEPLAY_SESSIONS[cid] = db_entry
        return str(db_entry.get("scenario") or "daily")
    return None


def handle_roleplay_turn(
    chat_id: str,
    user_text: str,
    scenario: str = "daily",
    reset: bool = False,
) -> Dict[str, Any]:
    """
    Conversational English roleplay speaking coach (#46).
    Tracks per-chat turn history, gives inline corrections, and auto-saves new suggested
    vocabulary into `english_vocab` when non-duplicate.
    """
    import datetime
    import uuid
    from app.config import get_setting
    from app.database import get_db_connection

    cid = str(chat_id or "web_ui")
    scen = (scenario or "daily").strip() or "daily"
    u_msg = (user_text or "").strip()

    with _ROLEPLAY_LOCK:
        if reset or cid not in _ROLEPLAY_SESSIONS:
            db_ex = None if reset else _load_roleplay_session_db(cid)
            while len(_ROLEPLAY_SESSIONS) >= 100:
                _ROLEPLAY_SESSIONS.pop(next(iter(_ROLEPLAY_SESSIONS)), None)
            if db_ex is not None:
                _ROLEPLAY_SESSIONS[cid] = db_ex
                if scenario:
                    _ROLEPLAY_SESSIONS[cid]["scenario"] = scen
            else:
                _ROLEPLAY_SESSIONS[cid] = {"active": True, "scenario": scen, "history": []}
        else:
            _ROLEPLAY_SESSIONS[cid]["active"] = True
            if scenario:
                _ROLEPLAY_SESSIONS[cid]["scenario"] = scen
        sess = _ROLEPLAY_SESSIONS[cid]
        hist_snapshot = list(sess["history"][-6:])
        sess_to_save = {"active": True, "scenario": sess["scenario"], "history": list(sess["history"][-8:])}

    if not u_msg:
        _save_roleplay_session_db(cid, sess_to_save)
        starters = {
            "interview": "Hi! Thanks for coming in today. Could you walk me through one engineering project you're proud of?",
            "coffee": "Hey there! Welcome in — what can I get started for you today?",
            "presentation": "Great, the team is ready whenever you are. How would you like to open your technical update?",
        }
        opener = starters.get(scen.lower(), f"Hey! Ready for a quick '{scen}' English chat? Tell me how your day is going!")
        return {"reply": opener, "corrections": [], "new_vocab_saved": [], "active": True, "scenario": scen}

    or_key = get_setting("OPENROUTER_API_KEY", "openrouter_api_key").strip()
    sp = (
        f"You are an encouraging native-speaking English conversation partner in roleplay scenario: '{scen}'. "
        "Keep the conversation flowing naturally (2-3 sentences reply + 1 short follow-up question). "
        "Only point out high-impact spoken grammar/phrasing corrections (at most 2) and suggest 1-2 useful intermediate/advanced words/idioms that fit naturally. "
        "Return JSON ONLY: {\"reply\": \"...\", \"corrections\": [{\"original\": \"...\", \"fixed\": \"...\", \"note\": \"...\"}], "
        "\"suggested_vocab\": [{\"word\": \"...\", \"phonetic\": \"/.../\", \"meaning\": \"Vietnamese meaning\", \"example\": \"...\"}]}."
    )
    hist_txt = "\n".join(f"Learner: {u}\nCoach: {a}" for u, a in hist_snapshot) if hist_snapshot else "None"
    up = f"Scenario: {scen}\nRecent Turns:\n{hist_txt}\n\nLearner just said: {u_msg}"

    reply_txt = ""
    corrections: List[Dict[str, Any]] = []
    suggested_vocab: List[Dict[str, Any]] = []

    if or_key:
        try:
            res = _call_openrouter_json(sp, up, or_key)
            if isinstance(res, dict):
                reply_txt = str(res.get("reply") or "").strip()
                if isinstance(res.get("corrections"), list):
                    corrections = [c for c in res["corrections"] if isinstance(c, dict)][:3]
                if isinstance(res.get("suggested_vocab"), list):
                    suggested_vocab = [v for v in res["suggested_vocab"] if isinstance(v, dict)][:3]
        except Exception as exc:
            logger.debug(f"[Roleplay] OpenRouter fallback: {exc}")

    if not reply_txt:
        reply_txt = f"That sounds interesting! In a '{scen}' setting, could you tell me a little more detail about what happened next?"

    new_vocab_saved: List[str] = []
    if suggested_vocab:
        today_iso = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).date().isoformat()
        conn = get_db_connection()
        try:
            for v in suggested_vocab:
                w = str(v.get("word") or "").strip()
                if not w or len(w) > 80:
                    continue
                ex = conn.execute(
                    "SELECT id FROM english_vocab WHERE LOWER(word) = LOWER(?)",
                    (w,),
                ).fetchone()
                if ex:
                    continue
                vid = f"rp_{uuid.uuid4().hex[:10]}"
                conn.execute(
                    "INSERT INTO english_vocab (id, word, phonetic, meaning, example, context, date_added, status) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, 'new')",
                    (
                        vid,
                        w,
                        str(v.get("phonetic") or "").strip()[:80],
                        str(v.get("meaning") or "").strip()[:240],
                        str(v.get("example") or "").strip()[:300],
                        f"Roleplay: {scen}",
                        today_iso,
                    ),
                )
                new_vocab_saved.append(w)
            if new_vocab_saved:
                conn.commit()
        except Exception as exc:
            logger.debug(f"[Roleplay] Save vocab skipped: {exc}")
        finally:
            conn.close()

    sess_snapshot: Optional[Dict[str, Any]] = None
    with _ROLEPLAY_LOCK:
        if cid in _ROLEPLAY_SESSIONS:
            _ROLEPLAY_SESSIONS[cid]["history"].append((u_msg[:300], reply_txt[:400]))
            if len(_ROLEPLAY_SESSIONS[cid]["history"]) > 8:
                del _ROLEPLAY_SESSIONS[cid]["history"][:-8]
            sess_snapshot = {
                "active": True,
                "scenario": _ROLEPLAY_SESSIONS[cid]["scenario"],
                "history": list(_ROLEPLAY_SESSIONS[cid]["history"]),
            }
    if sess_snapshot is not None:
        _save_roleplay_session_db(cid, sess_snapshot)

    return {
        "reply": reply_txt,
        "corrections": corrections,
        "new_vocab_saved": new_vocab_saved,
        "active": True,
        "scenario": scen,
    }
