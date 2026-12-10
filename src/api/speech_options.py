"""Speech options and voice preview for Settings -> Speech.

Both routes sit behind ``AccessControlMiddleware`` like every other route. Previews return audio
bytes to the browser; they never touch Aiden's TTS queue or the PC speakers.
"""
from __future__ import annotations

import re
import time
from collections import deque
from typing import Any, Deque, Dict, List, Optional

from fastapi import APIRouter
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from src.speech import gemini_tts
from src.speech.expression import (
    DEFAULT_STYLE, build_styled_text, parse_tone, prepare_for_gemini_tts, sanitize_for_tts, strip_expression,
)
from src.speech.voices import edge_rate_string, get_catalog
from src.utils.config import get_settings
from src.utils.logger import get_logger

logger = get_logger(__name__)
router = APIRouter(prefix="/api/v1/speech", tags=["speech"])

DEFAULT_SAMPLE = "Hey, I'm Aiden. <breath> This is how I sound."
MAX_TEXT_CHARS = 240
RATE_LIMIT_COUNT = 12
RATE_LIMIT_WINDOW = 60.0
_previews: Deque[float] = deque()
_clock = time.monotonic  # patched in tests

STYLE_HELP = "Style must be 2-8 descriptive words (for example 'warm, calm and quietly confident') with no brackets or instructions."


class PreviewRequest(BaseModel):
    provider: str
    voice: str
    model: Optional[str] = None
    style: Optional[str] = None
    rate: Optional[float] = None
    text: Optional[str] = None


def _error(status: int, code: str, message: str, headers: Optional[Dict[str, str]] = None) -> JSONResponse:
    return JSONResponse({"error": code, "detail": message}, status_code=status, headers=headers)


def _keys() -> List[str]:
    return gemini_tts.collect_api_keys(get_settings().gemini)


def _with_current(items: List[Dict[str, str]], current_id: str, make) -> List[Dict[str, str]]:
    """Keep the configured value selectable even when it is not in the served list."""
    if current_id and not any(item["id"].lower() == current_id.lower() for item in items):
        return [*items, make(current_id)]
    return items


async def _gemini_lists(allow_fetch: bool = True):
    settings = get_settings().speech
    catalog = get_catalog()
    voices, source = await catalog.gemini_voices(_keys(), allow_fetch=allow_fetch)
    voices = _with_current(
        voices, settings.gemini_tts_voice,
        lambda v: {"id": v, "name": v, "gender": "", "accent": "", "note": "Currently configured"})
    models = _with_current(
        catalog.gemini_models(), settings.gemini_tts_model,
        lambda m: {"id": m, "label": m, "note": "Currently configured"})
    return models, voices, source


async def _edge_voices():
    settings = get_settings().speech
    voices = await get_catalog().edge_voices()
    return _with_current(
        voices, settings.tts_voice,
        lambda v: {"id": v, "name": v, "locale": v[:5], "gender": ""})


def _quota_state(configured_model: str) -> Dict[str, Any]:
    """Which TTS models Aiden temporarily skipped because their daily quota is spent."""
    now = time.time()
    exhausted = [{"model": m, "retry_after_s": int(until - now)}
                 for m, until in gemini_tts.GeminiTTSClient._EXHAUSTED.items() if until > now]
    names = {e["model"] for e in exhausted}
    chain = [configured_model] + [m for m in gemini_tts.GeminiTTSClient.FALLBACK_MODELS if m != configured_model]
    active = next((m for m in chain if m not in names), configured_model)
    return {"exhausted": exhausted, "active_model": active}


@router.get("/options")
async def get_speech_options() -> Dict[str, Any]:
    speech = get_settings().speech
    models, voices, source = await _gemini_lists()
    return {
        "current": {
            "provider": speech.tts_provider,
            "voice": speech.gemini_tts_voice,
            "model": speech.gemini_tts_model,
            "style": speech.gemini_tts_style,
            "style_enabled": bool(getattr(speech, "gemini_tts_style_enabled", True)),
            "jitter_ms": speech.gemini_tts_jitter_ms,
            "edge_voice": speech.tts_voice,
            "edge_rate": speech.tts_rate,
        },
        "gemini": {"models": models, "voices": voices, "voices_source": source,
                   "has_api_key": bool(_keys()), "quota": _quota_state(speech.gemini_tts_model)},
        "edge": {"voices": await _edge_voices()},
    }


def _rate_limited() -> Optional[int]:
    """Seconds to wait if the global preview budget is spent, else record this call."""
    now = _clock()
    while _previews and now - _previews[0] >= RATE_LIMIT_WINDOW:
        _previews.popleft()
    if len(_previews) >= RATE_LIMIT_COUNT:
        return max(1, int(RATE_LIMIT_WINDOW - (now - _previews[0])) + 1)
    _previews.append(now)
    return None


def _clean_text(text: Optional[str]) -> str:
    value = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", text or "").strip()
    return value or DEFAULT_SAMPLE


def _prepare_gemini(req: PreviewRequest, text: str):
    """Validate everything that needs no network; returns ``(keys, tts_body, style, model)`` or an error response."""
    keys = _keys()
    if not keys:
        return _error(409, "no_api_key", "No Gemini API key is configured. Add one under AI & Models first.")
    speech = get_settings().speech
    style_in = (req.style or "").strip()
    if style_in and not parse_tone(style_in):
        return _error(422, "invalid_style", STYLE_HELP)
    style, body = build_styled_text(text, style_in or None,
                                    speech.gemini_tts_style if parse_tone(speech.gemini_tts_style) else DEFAULT_STYLE)
    tts_body = prepare_for_gemini_tts(body)
    effective_style = style if bool(getattr(speech, "gemini_tts_style_enabled", True)) else None
    return keys, tts_body, effective_style, req.model or speech.gemini_tts_model


async def _gemini_preview(req: PreviewRequest, keys: List[str], prompt: str, style: Optional[str], model: str) -> Response:
    client = gemini_tts.GeminiTTSClient(keys, model, req.voice)
    started = time.perf_counter()
    try:
        pcm = await client.generate_pcm(prompt, style=style) if style else await client.generate_pcm(prompt)
    except gemini_tts.GeminiTTSHTTPError as exc:
        logger.warning("Voice preview failed: Gemini HTTP %s", exc.status)
        if exc.status == 429 or "resource_exhausted" in exc.body.lower() or "quota" in exc.body.lower():
            return _error(429, "quota", "Gemini quota or rate limit reached. Try again in a minute.")
        if exc.status in (401, 403):
            return _error(502, "key_rejected", "Gemini rejected the API key.")
        if exc.status == 404:
            return _error(502, "model_unavailable", "Gemini does not offer this model or voice for your key.")
        return _error(502, "upstream_error", f"Gemini returned an error (HTTP {exc.status}).")
    except gemini_tts.GeminiTTSError as exc:
        logger.warning("Voice preview failed: %s", type(exc).__name__)
        return _error(502, "no_audio", "Gemini returned no audio. Try again.")
    except Exception as exc:  # network / timeout
        logger.warning("Voice preview network error: %s", type(exc).__name__)
        return _error(504, "network", "Could not reach Gemini. Check the connection and try again.")
    finally:
        http = getattr(client, "_http", None)
        if http is not None and hasattr(http, "aclose"):
            try:
                await http.aclose()
            except Exception:
                pass
    wav = gemini_tts.pcm_to_wav(pcm)
    logger.info("Voice preview (gemini) %.0f ms", (time.perf_counter() - started) * 1000)
    return Response(wav, media_type="audio/wav", headers={"Cache-Control": "no-store"})


async def _edge_preview(req: PreviewRequest, text: str) -> Response:
    import edge_tts

    speech = get_settings().speech
    spoken = strip_expression(sanitize_for_tts(text)) or "Hello."
    rate = edge_rate_string(req.rate if req.rate is not None else speech.tts_rate)
    audio = bytearray()
    try:
        communicate = edge_tts.Communicate(text=spoken, voice=req.voice, rate=rate)
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                audio.extend(chunk["data"])
    except Exception as exc:
        logger.warning("Voice preview (edge) failed: %s", type(exc).__name__)
        return _error(504, "network", "Edge TTS is unreachable. Check the internet connection.")
    if not audio:
        return _error(502, "no_audio", "Edge TTS returned no audio for this voice.")
    return Response(bytes(audio), media_type="audio/mpeg", headers={"Cache-Control": "no-store"})


@router.post("/preview")
async def preview_voice(req: PreviewRequest):
    provider = (req.provider or "").strip().lower()
    if provider not in ("gemini", "edge"):
        return _error(422, "invalid_provider", "provider must be 'gemini' or 'edge'.")
    if req.rate is not None and not 0.5 <= req.rate <= 2.0:
        return _error(422, "invalid_rate", "rate must be between 0.5 and 2.0.")
    voice = (req.voice or "").strip()

    text = _clean_text(req.text)
    if len(text) > MAX_TEXT_CHARS:
        return _error(422, "text_too_long", f"Preview text is limited to {MAX_TEXT_CHARS} characters.")

    if provider == "gemini":
        # Prefer the file / cached / built-in list: a preview must not trigger a voice-library fetch.
        models, voices, source = await _gemini_lists(allow_fetch=False)
        if voice.lower() not in {v["id"].lower() for v in voices} and source != "file":
            models, voices, source = await _gemini_lists()
        if voice.lower() not in {v["id"].lower() for v in voices}:
            return _error(422, "unknown_voice", "This voice is not in the Gemini voice list.")
        voice = next(v["id"] for v in voices if v["id"].lower() == voice.lower())
        if req.model and req.model not in {m["id"] for m in models}:
            return _error(422, "unknown_model", "This model is not in the Gemini model list.")
    else:
        voices = await _edge_voices()
        if voice not in {v["id"] for v in voices}:
            return _error(422, "unknown_voice", "This voice is not in the Edge voice list.")

    req = req.model_copy(update={"voice": voice})
    prepared = _prepare_gemini(req, text) if provider == "gemini" else None
    if isinstance(prepared, JSONResponse):
        return prepared

    # Only requests that will really call a provider count against the budget.
    retry = _rate_limited()
    if retry is not None:
        return _error(429, "rate_limited", f"Too many previews. Try again in {retry} s.",
                      headers={"Retry-After": str(retry)})

    if prepared is not None:
        return await _gemini_preview(req, *prepared)
    return await _edge_preview(req, text)
