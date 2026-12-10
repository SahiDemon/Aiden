"""Gemini TTS client: SSE streaming of raw PCM (16-bit LE, mono, 24 kHz).

Kept free of pygame so it can be tested without audio hardware. Playback lives
in ``src.speech.tts``.
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import time
import wave
from typing import AsyncIterator, Awaitable, Callable, Dict, List, Optional

import numpy as np

from src.utils.logger import get_logger

logger = get_logger(__name__)

GEMINI_API_ROOT = "https://generativelanguage.googleapis.com/v1beta/models"
PCM_SAMPLE_RATE = 24000
PCM_SAMPLE_WIDTH = 2  # bytes, 16-bit mono
# Rough speaking pace used to estimate duration before the audio exists.
ESTIMATED_CHARS_PER_SECOND = 14.5


class GeminiTTSError(Exception):
    """Gemini TTS failed (no audio, malformed stream, network)."""


class GeminiTTSHTTPError(GeminiTTSError):
    def __init__(self, status: int, body: str = ""):
        super().__init__(f"Gemini TTS HTTP {status}: {body[:200]}")
        self.status = status
        self.body = body

    @property
    def is_key_error(self) -> bool:
        """Rate limit, quota or a bad key: another key may succeed."""
        text = self.body.lower()
        if self.status in (401, 403, 429):
            return True
        if self.status == 400:
            return any(m in text for m in ("api key not valid", "api key expired", "api_key_invalid"))
        return "resource_exhausted" in text or "quota" in text


def collect_api_keys(gemini_settings) -> List[str]:
    """Keys usable for TTS: ONLY the first configured key (primary, else _1).

    The other keys belong to projects without access to the TTS models, so rotating to them
    just produces errors. (The brain may still rotate across all keys; see GeminiClient.)
    """
    for name in ("api_key", "api_key_1", "api_key_2", "api_key_3"):
        value = getattr(gemini_settings, name, "") or ""
        if value:
            return [value]
    return []


def extract_pcm_from_event(payload: Dict) -> List[bytes]:
    """Decode every inline audio part of one streamed ``generateContent`` event."""
    chunks: List[bytes] = []
    for candidate in payload.get("candidates") or []:
        content = candidate.get("content") or {}
        for part in content.get("parts") or []:
            inline = part.get("inlineData") or part.get("inline_data")
            if inline and inline.get("data"):
                chunks.append(base64.b64decode(inline["data"]))
    return chunks


async def iter_pcm_from_sse(lines: AsyncIterator[str]) -> AsyncIterator[bytes]:
    """Yield PCM chunks from SSE ``data: {json}`` lines, 2-byte aligned."""
    carry = b""
    async for raw in lines:
        line = raw.strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if not data or data == "[DONE]":
            continue
        try:
            payload = json.loads(data)
        except json.JSONDecodeError:
            logger.debug("Gemini TTS: skipping malformed SSE line")
            continue
        if isinstance(payload, dict) and payload.get("error"):
            err = payload["error"]
            raise GeminiTTSHTTPError(int(err.get("code") or 500), json.dumps(err))
        for chunk in extract_pcm_from_event(payload):
            data_bytes = carry + chunk
            usable = len(data_bytes) - (len(data_bytes) % PCM_SAMPLE_WIDTH)
            carry = data_bytes[usable:]
            if usable:
                yield data_bytes[:usable]


def pcm_to_wav(pcm: bytes, sample_rate: int = PCM_SAMPLE_RATE) -> bytes:
    if pcm[:4] == b"RIFF":
        return pcm
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(PCM_SAMPLE_WIDTH)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm)
    return buffer.getvalue()


def pcm_duration_seconds(pcm_length: int, sample_rate: int = PCM_SAMPLE_RATE) -> float:
    return pcm_length / (PCM_SAMPLE_WIDTH * sample_rate)


def wav_duration_seconds(wav_bytes: bytes) -> float:
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wav:
            return wav.getnframes() / float(wav.getframerate() or PCM_SAMPLE_RATE)
    except Exception:
        return 0.0


def estimate_duration_seconds(text: str) -> float:
    return max(0.5, len(text or "") / ESTIMATED_CHARS_PER_SECOND)


def estimate_word_timings(text: str, duration: float) -> List[Dict]:
    """Per-word timings proportional to character count (Gemini gives none).

    ``text`` must already be tag-stripped. Words tile the whole duration.
    """
    words = (text or "").split()
    if not words or duration <= 0:
        return []
    total = sum(len(word) for word in words)
    timings: List[Dict] = []
    elapsed = 0.0
    for index, word in enumerate(words):
        span = duration * len(word) / total
        end = duration if index == len(words) - 1 else elapsed + span
        timings.append({"text": word, "start": round(elapsed, 4), "end": round(end, 4)})
        elapsed = end
    return timings


def pcm_to_mixer_array(pcm: bytes, dst_rate: int, channels: int, src_rate: int = PCM_SAMPLE_RATE) -> np.ndarray:
    """Convert mono 24 kHz int16 PCM to the pygame mixer's rate/channel layout."""
    samples = np.frombuffer(pcm, dtype="<i2")
    if dst_rate != src_rate and samples.size:
        out_len = max(1, int(round(samples.size * dst_rate / src_rate)))
        positions = np.arange(out_len) * (src_rate / dst_rate)
        samples = np.interp(positions, np.arange(samples.size), samples.astype(np.float32)).astype(np.int16)
    else:
        samples = samples.astype(np.int16)
    if channels > 1:
        return np.repeat(samples[:, None], channels, axis=1)
    return samples


class GeminiTTSClient:
    """Streams speech from Gemini with API-key rotation on quota errors."""

    def __init__(self, api_keys: List[str], model: str, voice: str, http_client=None):
        if not api_keys:
            raise GeminiTTSError("No Gemini API keys configured (GEMINI_API_KEY or GEMINI_API_KEY_1/2/3)")
        self.api_keys = list(api_keys)
        self.model = model
        self._configured_model = model
        self.voice = voice
        self.key_index = 0
        self._http = http_client

    # -- daily-quota model fallback --------------------------------------------
    # Quotas are per model (e.g. Tier 1: 100 requests/day each). When the configured model's daily
    # quota is spent, speak with the next model that supports the same voices before giving up
    # to Edge, and remember which models are exhausted so we do not retry them on every reply.
    FALLBACK_MODELS = ("gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts")
    QUOTA_COOLDOWN_SECONDS = 1800
    _EXHAUSTED: Dict[str, float] = {}

    def _usable_models(self) -> List[str]:
        chain = [self._configured_model] + [m for m in self.FALLBACK_MODELS if m != self._configured_model]
        now = time.time()
        usable = [m for m in chain if GeminiTTSClient._EXHAUSTED.get(m, 0.0) <= now]
        return usable or chain[:1]

    def _mark_exhausted(self, model: str) -> None:
        GeminiTTSClient._EXHAUSTED[model] = time.time() + self.QUOTA_COOLDOWN_SECONDS

    # -- request building --------------------------------------------------
    def _body(self, text: str, style: Optional[str] = None) -> Dict:
        part: Dict = {"text": text}
        clean_style = (style or "").strip()
        if clean_style:
            part["speechMetadata"] = {"style": clean_style}
        return {
            "contents": [{"role": "user", "parts": [part]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": self.voice}}},
            },
        }

    def _url(self, method: str, sse: bool = False) -> str:
        suffix = "?alt=sse" if sse else ""
        return f"{GEMINI_API_ROOT}/{self.model}:{method}{suffix}"

    def _headers(self) -> Dict[str, str]:
        return {"x-goog-api-key": self.api_keys[self.key_index], "Content-Type": "application/json"}

    def _rotate_key(self) -> bool:
        if len(self.api_keys) <= 1:
            return False
        self.key_index = (self.key_index + 1) % len(self.api_keys)
        logger.info("Gemini TTS: rotated to API key %d of %d", self.key_index + 1, len(self.api_keys))
        return True

    def _client(self):
        if self._http is None:
            import httpx
            self._http = httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=8.0))
        return self._http

    # -- streaming ---------------------------------------------------------
    async def stream_pcm(self, text: str, style: Optional[str] = None) -> AsyncIterator[bytes]:
        """Yield PCM chunks as they arrive; falls back to the next model when a daily quota is spent."""
        models = self._usable_models()
        yielded_any = False
        for index, model in enumerate(models):
            self.model = model
            try:
                stream_iter = (
                    self._stream_pcm_one_model(text, style=style)
                    if style
                    else self._stream_pcm_one_model(text)
                )
                async for chunk in stream_iter:
                    yielded_any = True
                    yield chunk
                return
            except GeminiTTSHTTPError as exc:
                if exc.status == 429 and not yielded_any and index < len(models) - 1:
                    self._mark_exhausted(model)
                    logger.warning("Gemini TTS quota spent for %s; trying %s", model, models[index + 1])
                    continue
                if exc.status == 429:
                    self._mark_exhausted(model)
                raise

    async def _stream_pcm_one_model(self, text: str, style: Optional[str] = None) -> AsyncIterator[bytes]:
        """Yield PCM chunks as they arrive. Rotates keys until one works."""
        attempts = len(self.api_keys)
        for attempt in range(attempts):
            yielded = False
            try:
                async with self._client().stream(
                    "POST", self._url("streamGenerateContent", sse=True),
                    headers=self._headers(), json=self._body(text, style=style),
                ) as response:
                    if response.status_code != 200:
                        body = (await response.aread()).decode("utf-8", errors="replace")
                        raise GeminiTTSHTTPError(response.status_code, body)
                    async for chunk in iter_pcm_from_sse(response.aiter_lines()):
                        yielded = True
                        yield chunk
                if not yielded:
                    raise GeminiTTSError("Gemini TTS stream finished without audio")
                return
            except GeminiTTSHTTPError as exc:
                if not yielded and exc.is_key_error and attempt < attempts - 1 and self._rotate_key():
                    logger.warning("Gemini TTS key/quota error (%s); retrying with next key", exc.status)
                    continue
                raise

    async def generate_pcm(self, text: str, style: Optional[str] = None) -> bytes:
        """Non-streaming ``generateContent``: whole PCM at once (fallback / web), with model fallback."""
        models = self._usable_models()
        for index, model in enumerate(models):
            self.model = model
            try:
                if style:
                    return await self._generate_pcm_one_model(text, style=style)
                return await self._generate_pcm_one_model(text)
            except GeminiTTSHTTPError as exc:
                if exc.status == 429:
                    self._mark_exhausted(model)
                    if index < len(models) - 1:
                        logger.warning("Gemini TTS quota spent for %s; trying %s", model, models[index + 1])
                        continue
                raise
        raise GeminiTTSError("Gemini TTS failed with every model")

    async def _generate_pcm_one_model(self, text: str, style: Optional[str] = None) -> bytes:
        attempts = len(self.api_keys)
        for attempt in range(attempts):
            try:
                response = await self._client().post(
                    self._url("generateContent"), headers=self._headers(), json=self._body(text, style=style),
                )
                if response.status_code != 200:
                    raise GeminiTTSHTTPError(response.status_code, response.text)
                pcm = b"".join(extract_pcm_from_event(response.json()))
                if not pcm:
                    raise GeminiTTSError("Gemini TTS returned no audio")
                return pcm
            except GeminiTTSHTTPError as exc:
                if exc.is_key_error and attempt < attempts - 1 and self._rotate_key():
                    continue
                raise
        raise GeminiTTSError("Gemini TTS failed with every API key")


class GeminiSpeechStream:
    """Starts the request immediately and buffers PCM for the player.

    The background task runs as soon as the object is created so network
    latency overlaps with whatever is currently being spoken.
    """

    def __init__(
        self,
        client: GeminiTTSClient,
        text: str,
        *,
        style: Optional[str] = None,
        generation: int = 0,
        on_complete: Optional[Callable[[bytes], Awaitable[None]]] = None,
    ):
        self.client = client
        self.text = text
        self.style = style
        self.generation = generation
        self.on_complete = on_complete
        self.pcm = bytearray()
        self.error: Optional[BaseException] = None
        self.completed = False
        self.started_at = time.perf_counter()
        self.first_chunk_at: Optional[float] = None
        self._queue: asyncio.Queue = asyncio.Queue()
        self._loop = asyncio.get_running_loop()
        self._task = asyncio.create_task(self._run())

    @property
    def received_audio(self) -> bool:
        return bool(self.pcm)

    @property
    def first_audio_ms(self) -> Optional[float]:
        if self.first_chunk_at is None:
            return None
        return (self.first_chunk_at - self.started_at) * 1000

    async def _run(self) -> None:
        try:
            try:
                stream_iter = (
                    self.client.stream_pcm(self.text, style=self.style)
                    if self.style
                    else self.client.stream_pcm(self.text)
                )
                async for chunk in stream_iter:
                    if self.first_chunk_at is None:
                        self.first_chunk_at = time.perf_counter()
                    self.pcm.extend(chunk)
                    self._queue.put_nowait(chunk)
            except GeminiTTSHTTPError:
                raise
            except GeminiTTSError:
                if self.pcm:
                    raise
                # Stream produced nothing usable: try the non-streaming call once.
                logger.warning("Gemini TTS stream gave no audio; trying non-streaming generateContent")
                chunk = (
                    await self.client.generate_pcm(self.text, style=self.style)
                    if self.style
                    else await self.client.generate_pcm(self.text)
                )
                self.first_chunk_at = time.perf_counter()
                self.pcm.extend(chunk)
                self._queue.put_nowait(chunk)
            self.completed = True
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - reported to the player via .error
            self.error = exc
        finally:
            self._queue.put_nowait(None)
        if self.completed and self.on_complete:
            try:
                await self.on_complete(bytes(self.pcm))
            except Exception as exc:  # noqa: BLE001
                logger.debug("Gemini TTS completion hook failed (non-critical): %s", exc)

    async def chunks(self) -> AsyncIterator[bytes]:
        while True:
            item = await self._queue.get()
            if item is None:
                return
            yield item

    def take_pending(self, max_bytes: int) -> bytes:
        """Pop chunks that already arrived (never waits), so a late player can coalesce them."""
        out = bytearray()
        while len(out) < max_bytes:
            try:
                item = self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if item is None:
                self._queue.put_nowait(None)  # keep the end-of-stream marker for chunks()
                break
            out.extend(item)
        return bytes(out)

    def cancel(self) -> None:
        if not self._task.done():
            self._task.cancel()
        self._queue.put_nowait(None)

    def cancel_threadsafe(self) -> None:
        """Cancel from any thread (e.g. a global stop hotkey)."""
        try:
            self._loop.call_soon_threadsafe(self.cancel)
        except RuntimeError:  # loop already closed
            pass

    async def wait(self) -> None:
        try:
            await asyncio.shield(self._task)
        except asyncio.CancelledError:
            pass
