"""Gemini TTS: SSE parsing, timings, cache identity, key rotation, fallback. No network."""
import asyncio
import base64
import json
from unittest.mock import AsyncMock

import pytest

from src.speech import gemini_tts
from src.speech.tts import TTSEngine


def sse_line(pcm: bytes) -> str:
    payload = {"candidates": [{"content": {"parts": [{"inlineData": {
        "mimeType": "audio/L16;rate=24000", "data": base64.b64encode(pcm).decode()}}]}}]}
    return "data: " + json.dumps(payload)


async def fake_lines(lines):
    for line in lines:
        yield line


@pytest.mark.asyncio
async def test_sse_chunks_are_decoded_and_kept_sample_aligned():
    lines = [": keepalive", "", sse_line(b"\x01\x02\x03"), "data: not json", sse_line(b"\x04\x05"), "data: [DONE]"]
    chunks = [c async for c in gemini_tts.iter_pcm_from_sse(fake_lines(lines))]
    assert b"".join(chunks) == b"\x01\x02\x03\x04"  # trailing odd byte is held back
    assert all(len(c) % 2 == 0 for c in chunks)


@pytest.mark.asyncio
async def test_sse_error_event_raises_http_error():
    err = "data: " + json.dumps({"error": {"code": 429, "message": "quota"}})
    with pytest.raises(gemini_tts.GeminiTTSHTTPError) as caught:
        [c async for c in gemini_tts.iter_pcm_from_sse(fake_lines([err]))]
    assert caught.value.is_key_error


def test_estimated_word_timings_are_proportional_to_characters():
    words = gemini_tts.estimate_word_timings("Hi wonderful", 3.0)
    assert [w["text"] for w in words] == ["Hi", "wonderful"]
    assert words[0]["start"] == 0 and words[-1]["end"] == 3.0
    assert words[0]["end"] == pytest.approx(3.0 * 2 / 11, abs=1e-3)
    assert words[1]["start"] == words[0]["end"]
    assert gemini_tts.estimate_word_timings("", 2) == []


def test_pcm_wav_roundtrip_and_duration():
    pcm = b"\x00\x00" * gemini_tts.PCM_SAMPLE_RATE  # one second
    wav = gemini_tts.pcm_to_wav(pcm)
    assert wav[:4] == b"RIFF"
    assert gemini_tts.wav_duration_seconds(wav) == pytest.approx(1.0)


def test_pcm_to_mixer_array_resamples_and_duplicates_channels():
    pcm = b"\x10\x00" * 240
    arr = gemini_tts.pcm_to_mixer_array(pcm, 48000, 2)
    assert arr.shape == (480, 2)


def engine(**over):
    e = TTSEngine.__new__(TTSEngine)
    e.gemini_style_enabled = True
    e.provider = "gemini"
    e.gemini_voice, e.gemini_model, e.gemini_style = "Fola", "gemini-3.8-flash-lite-tts", "warm and bright"
    e.voice_id, e.rate = "en-US-AriaNeural", 1
    e.audio_queue = asyncio.Queue()
    e._speech_generation = 0
    for k, v in over.items():
        setattr(e, k, v)
    return e


def test_cache_key_includes_provider_voice_model_style_and_tagged_text():
    base = engine()
    key = base._cache_key("Hi <cheer>", "warm")
    assert key == base._cache_key("Hi <cheer>", "warm")
    assert key != base._cache_key("Hi <cheer>", "sleepy")
    assert key != base._cache_key("Hi <sigh>", "warm")
    assert key != base._cache_key("Hi", "warm")
    assert key != engine(gemini_voice="Other")._cache_key("Hi <cheer>", "warm")
    assert key != engine(gemini_model="other-model")._cache_key("Hi <cheer>", "warm")
    assert key != engine(provider="edge")._cache_key("Hi <cheer>", "warm")


class FakeResponse:
    def __init__(self, status, lines=(), body=""):
        self.status_code, self._lines, self._body = status, list(lines), body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def aread(self):
        return self._body.encode()

    def aiter_lines(self):
        return fake_lines(self._lines)


class FakeHttp:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    def stream(self, method, url, headers=None, json=None):
        self.calls.append({"url": url, "key": headers["x-goog-api-key"], "json": json})
        return self.responses.pop(0)


@pytest.mark.asyncio
async def test_stream_request_shape_and_key_rotation_on_quota():
    http = FakeHttp([FakeResponse(429, body="RESOURCE_EXHAUSTED quota"), FakeResponse(200, [sse_line(b"\x01\x00")])])
    client = gemini_tts.GeminiTTSClient(["k1", "k2"], "gemini-3.8-flash-lite-tts", "Fola", http_client=http)
    chunks = [c async for c in client.stream_pcm("[warm] Hi <cheer>")]
    assert chunks == [b"\x01\x00"]
    assert [c["key"] for c in http.calls] == ["k1", "k2"]
    first = http.calls[0]
    assert first["url"].endswith("gemini-3.8-flash-lite-tts:streamGenerateContent?alt=sse")
    assert first["json"]["contents"][0]["parts"][0]["text"] == "[warm] Hi <cheer>"
    cfg = first["json"]["generationConfig"]
    assert cfg["responseModalities"] == ["AUDIO"]
    assert cfg["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"] == "Fola"


@pytest.mark.asyncio
async def test_stream_raises_when_all_keys_exhausted():
    gemini_tts.GeminiTTSClient._EXHAUSTED.clear()
    # 2 keys x 3 models (the configured one + the two fallbacks) all answer 429
    http = FakeHttp([FakeResponse(429, body="quota") for _ in range(6)])
    client = gemini_tts.GeminiTTSClient(["k1", "k2"], "m", "Fola", http_client=http)
    with pytest.raises(gemini_tts.GeminiTTSHTTPError):
        [c async for c in client.stream_pcm("x")]
    gemini_tts.GeminiTTSClient._EXHAUSTED.clear()


@pytest.mark.asyncio
async def test_speech_stream_buffers_and_calls_completion_hook():
    class Client:
        async def stream_pcm(self, text):
            yield b"\x01\x00"
            yield b"\x02\x00"

    done = []

    async def hook(pcm):
        done.append(pcm)

    stream = gemini_tts.GeminiSpeechStream(Client(), "t", on_complete=hook)
    got = [c async for c in stream.chunks()]
    await stream.wait()
    assert got == [b"\x01\x00", b"\x02\x00"] and done == [b"\x01\x00\x02\x00"]
    assert stream.error is None and stream.first_audio_ms is not None


@pytest.mark.asyncio
async def test_stream_sends_style_in_part_speech_metadata_never_in_transcript():
    http = FakeHttp([FakeResponse(200, [sse_line(b"\x01\x00")])])
    client = gemini_tts.GeminiTTSClient(["k1"], "gemini-3.8-flash-tts", "Fola", http_client=http)
    chunks = [c async for c in client.stream_pcm("Okay! <chuckle> Done.", style="bright, crisp and confident")]
    assert chunks == [b"\x01\x00"]
    payload = http.calls[0]["json"]
    part = payload["contents"][0]["parts"][0]
    assert part["text"] == "Okay! <chuckle> Done."
    assert part["speechMetadata"] == {"style": "bright, crisp and confident"}
    assert "systemInstruction" not in payload


@pytest.mark.asyncio
async def test_speak_streams_with_speech_metadata_style_and_clean_queue_text():
    e = engine()
    e._get_cached_audio = AsyncMock(return_value=None)
    captured = {}

    class Client:
        async def stream_pcm(self, text, style=None):
            captured["text"] = text
            captured["style"] = style
            yield b"\x01\x00"

    e._gemini_client = Client()
    e._cache_audio = AsyncMock()
    await e.speak("Okay! <cheer> The fan is off now. <chuckles>", tone="warm, playful and sleepy")
    task = e.audio_queue.get_nowait()
    assert task["text"] == "Okay! The fan is off now."
    assert task["stream"] is not None
    [c async for c in task["stream"].chunks()]
    assert captured["text"] == "Okay! <cheer> The fan is off now. <chuckles>"
    assert captured["style"] == "warm, playful and sleepy"
    assert "[" not in captured["text"]
    e._get_cached_audio.assert_awaited_with(
        "Okay! <cheer> The fan is off now. <chuckles>", "speechMetadata:warm, playful and sleepy")


@pytest.mark.asyncio
async def test_speak_short_line_uses_speech_metadata_style_and_strips_filler_tags():
    e = engine()
    e._get_cached_audio = AsyncMock(return_value=None)
    captured = {}

    class Client:
        async def stream_pcm(self, text, style=None):
            captured["text"] = text
            captured["style"] = style
            yield b"\x01\x00"

    e._gemini_client = Client()
    e._cache_audio = AsyncMock()
    await e.speak("<breath> Okay! <cheer> Fan is off. <chuckles>", tone="warm, playful and sleepy")
    task = e.audio_queue.get_nowait()
    assert task["text"] == "Okay! Fan is off."
    [c async for c in task["stream"].chunks()]
    assert captured["text"] == "Okay! <cheer> Fan is off. <chuckles>"
    assert captured["style"] == "warm, playful and sleepy"
    assert "<breath>" not in captured["text"]
    assert "[" not in captured["text"]
    e._get_cached_audio.assert_awaited_with(
        "Okay! <cheer> Fan is off. <chuckles>", "speechMetadata:warm, playful and sleepy")
    e._cache_audio.assert_awaited()
    assert e._cache_audio.await_args.args[2] == "speechMetadata:warm, playful and sleepy"


@pytest.mark.asyncio
async def test_gemini_failure_before_audio_plays_edge_fallback_with_warning(caplog):
    e = engine()
    e._generate_speech = AsyncMock(return_value=b"edge-mp3")
    e._generate_offline_speech = AsyncMock()
    e._play_audio_data = AsyncMock()
    e._active_playback = {}

    class Boom:
        async def stream_pcm(self, text):
            raise gemini_tts.GeminiTTSHTTPError(503, "unavailable")
            yield b""  # pragma: no cover

    stream = gemini_tts.GeminiSpeechStream(Boom(), "t", generation=0)
    await stream.wait()
    assert isinstance(stream.error, gemini_tts.GeminiTTSHTTPError)
    from src.speech import tts as tts_module
    original = tts_module._ensure_mixer
    tts_module._ensure_mixer = lambda: False  # no audio hardware in tests
    try:
        with caplog.at_level("WARNING"):
            await e._play_gemini_stream(stream, {"text": "Hello there."}, "local")
    finally:
        tts_module._ensure_mixer = original
    e._generate_speech.assert_awaited_once_with("Hello there.")
    e._play_audio_data.assert_awaited_once_with(b"edge-mp3", source="local")
    e._generate_offline_speech.assert_not_awaited()


@pytest.mark.asyncio
async def test_edge_failure_in_fallback_uses_offline():
    e = engine()
    e._generate_speech = AsyncMock(side_effect=OSError("Cannot connect"))
    e._generate_offline_speech = AsyncMock(return_value=b"RIFF offline")
    assert await e._fallback_speech("Hi") == b"RIFF offline"


@pytest.mark.asyncio
async def test_non_gemini_provider_speaks_stripped_text():
    e = engine(provider="edge", voice_id="v")
    e._get_cached_audio = AsyncMock(return_value=None)
    e._generate_speech = AsyncMock(return_value=b"mp3")
    e._cache_audio = AsyncMock()
    await e.speak("[warm] Okay! <cheer> Done.")
    e._generate_speech.assert_awaited_once_with("Okay! Done.")
    assert e.audio_queue.get_nowait()["text"] == "Okay! Done."


@pytest.mark.asyncio
async def test_default_sends_tags_only_never_a_style_bracket():
    """Style direction is off by default: the TTS model sometimes reads a [style] aloud."""
    e = engine(gemini_style_enabled=False)
    e._get_cached_audio = AsyncMock(return_value=None)
    captured = {}

    class Client:
        async def stream_pcm(self, text):
            captured["text"] = text
            yield b"\x01\x00"

    e._gemini_client = Client()
    e._cache_audio = AsyncMock()
    await e.speak("Okay! <cheer> The fan is off now and the room is quiet. <chuckles>", tone="informative, direct and helpful")
    task = e.audio_queue.get_nowait()
    [c async for c in task["stream"].chunks()]
    assert captured["text"] == "Okay! <cheer> The fan is off now and the room is quiet. <chuckles>"
    assert "[" not in captured["text"] and "informative" not in captured["text"]


@pytest.mark.asyncio
async def test_daily_quota_on_one_model_falls_back_to_the_next_tts_model():
    """Tier-1 TTS quota is per model: spent lite-tts must fall through to flash-tts, not to Edge."""
    gemini_tts.GeminiTTSClient._EXHAUSTED.clear()
    client = gemini_tts.GeminiTTSClient(["key"], "gemini-3.8-flash-lite-tts", "Fola")
    tried = []

    async def fake_one_model(text):
        tried.append(client.model)
        if client.model == "gemini-3.8-flash-lite-tts":
            raise gemini_tts.GeminiTTSHTTPError(429, "quota")
        yield b"ok"

    client._stream_pcm_one_model = fake_one_model
    assert [c async for c in client.stream_pcm("hi")] == [b"ok"]
    assert tried == ["gemini-3.8-flash-lite-tts", "gemini-3.8-flash-tts"]
    # exhausted model is remembered: the next call goes straight to the working one
    tried.clear()
    assert [c async for c in client.stream_pcm("again")] == [b"ok"]
    assert tried == ["gemini-3.8-flash-tts"]
    gemini_tts.GeminiTTSClient._EXHAUSTED.clear()
