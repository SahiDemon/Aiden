"""Streamed Gemini playback with a fake mixer and fake streams (no audio hardware, no network)."""
import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.speech import gemini_tts
from src.speech import tts as tts_module
from src.speech.tts import TTSEngine

RATE = 24000
SPEEDUP = 0.02  # fake sounds "play" 50x faster than real time
CHUNK = b"\x01\x00" * 2400  # 100 ms of 24 kHz mono PCM


class FakeSound:
    def __init__(self, samples: int):
        self.samples = samples
        self.duration = samples / RATE * SPEEDUP


class FakeChannel:
    def __init__(self):
        self.plays, self.queues, self.stops = [], [], 0
        self._end, self._queued = 0.0, None

    def _tick(self):
        now = time.perf_counter()
        if self._queued is not None and now >= self._end:
            self._end = max(self._end, now) + self._queued.duration
            self._queued = None

    def get_busy(self):
        self._tick()
        return time.perf_counter() < self._end

    def get_queue(self):
        self._tick()
        return self._queued

    def play(self, sound):
        self.plays.append(sound)
        self._end = time.perf_counter() + sound.duration
        self._queued = None

    def queue(self, sound):
        self.queues.append(sound)
        if time.perf_counter() >= self._end:
            self.play(sound)
        else:
            self._queued = sound

    def stop(self):
        self.stops += 1
        self._end, self._queued = 0.0, None


@pytest.fixture
def fake_mixer(monkeypatch):
    channel = FakeChannel()
    mixer = SimpleNamespace(
        get_init=lambda: (RATE, -16, 1), set_reserved=lambda n: None, Channel=lambda n: channel,
        music=SimpleNamespace(stop=lambda: None),
    )
    sndarray = SimpleNamespace(make_sound=lambda arr: FakeSound(len(arr)))
    monkeypatch.setattr(tts_module, "pygame", SimpleNamespace(mixer=mixer, sndarray=sndarray))
    monkeypatch.setattr(tts_module, "_ensure_mixer", lambda: True)
    return channel


def engine(**over):
    e = TTSEngine.__new__(TTSEngine)
    e.provider = "gemini"
    e.gemini_voice, e.gemini_model, e.gemini_style = "Fola", "m", "warm and bright"
    e.gemini_jitter_ms = 200
    e.voice_id, e.rate = "v", 1
    e.audio_queue = asyncio.Queue()
    e._speech_generation = 0
    e._active_playback = {"speech_id": "s1"}
    e._mirror_stream_audio = AsyncMock()
    for key, value in over.items():
        setattr(e, key, value)
    return e


def stream_of(chunks, error=None, delay=0.0):
    class Client:
        async def stream_pcm(self, text):
            for chunk in chunks:
                if delay:
                    await asyncio.sleep(delay)
                yield chunk
            if error is not None:
                raise error

    return gemini_tts.GeminiSpeechStream(Client(), "t", generation=0)


@pytest.mark.asyncio
async def test_jitter_buffer_holds_playback_until_enough_audio_then_hands_off_gaplessly(fake_mixer):
    e = engine()
    stream = stream_of([CHUNK] * 4)
    await e._play_gemini_stream(stream, {"text": "Hi there"}, "local")
    # Nothing plays before the 200 ms jitter buffer is filled; pending chunks are joined (<= 400 ms).
    assert 4800 <= fake_mixer.plays[0].samples <= 9600
    total = fake_mixer.plays[0].samples + sum(s.samples for s in fake_mixer.queues)
    assert total == 9600  # everything streamed was handed to the mixer
    assert fake_mixer.stops == 0


@pytest.mark.asyncio
async def test_short_reply_below_jitter_threshold_still_plays_when_stream_ends(fake_mixer):
    e = engine()
    await e._play_gemini_stream(stream_of([CHUNK]), {"text": "Hi"}, "local")
    assert [s.samples for s in fake_mixer.plays] == [2400]


@pytest.mark.asyncio
async def test_interruption_stops_channel_and_cancels_stream(fake_mixer):
    e = engine()
    stream = stream_of([CHUNK] * 50, delay=0.01)
    playing = asyncio.create_task(e._play_gemini_stream(stream, {"text": "Long reply"}, "local"))
    await asyncio.sleep(0.15)
    e._speech_generation += 1
    await asyncio.wait_for(playing, 2)
    assert fake_mixer.stops >= 1
    await asyncio.wait_for(stream.wait(), 1)
    assert stream.completed is False


@pytest.mark.asyncio
async def test_partial_error_mid_stream_keeps_played_audio_without_fallback(fake_mixer, monkeypatch):
    warnings = []
    monkeypatch.setattr(tts_module.logger, "warning", lambda msg, *a, **k: warnings.append(msg % a if a else msg))
    e = engine()
    e._fallback_speech = AsyncMock()
    stream = stream_of([CHUNK] * 3, error=gemini_tts.GeminiTTSError("connection reset"))
    await e._play_gemini_stream(stream, {"text": "Hi there"}, "local")
    e._fallback_speech.assert_not_awaited()
    assert fake_mixer.plays
    assert any("ended early" in w for w in warnings)


@pytest.mark.asyncio
async def test_error_before_any_audio_falls_back_inside_playback(fake_mixer, monkeypatch):
    warnings = []
    monkeypatch.setattr(tts_module.logger, "warning", lambda msg, *a, **k: warnings.append(msg % a if a else msg))
    e = engine()
    e._fallback_speech = AsyncMock(return_value=b"edge")
    e._play_audio_data = AsyncMock()
    stream = stream_of([], error=gemini_tts.GeminiTTSHTTPError(503, "down"))
    await e._play_gemini_stream(stream, {"text": "Hello there."}, "local")
    e._fallback_speech.assert_awaited_once_with("Hello there.")
    e._play_audio_data.assert_awaited_once_with(b"edge", source="local")
    assert any("falling back" in w.lower() for w in warnings)
    assert fake_mixer.plays == []


@pytest.mark.asyncio
async def test_progress_is_sent_while_chunks_are_still_arriving(fake_mixer, monkeypatch):
    sent = []

    async def fake_broadcast(kind, payload):
        sent.append((kind, payload))

    monkeypatch.setattr("src.utils.websocket_broadcast.broadcast_message", fake_broadcast)
    e = engine()
    await e._play_gemini_stream(stream_of([CHUNK] * 6, delay=0.03), {"text": "Hi there"}, "local")
    progress = [p for k, p in sent if k == "tts_progress"]
    assert len(progress) >= 2 and all(p["speech_id"] == "s1" for p in progress)


@pytest.mark.asyncio
async def test_no_api_key_uses_edge_fallback_instead_of_silence(monkeypatch):
    e = engine(settings=SimpleNamespace(gemini=SimpleNamespace(api_key="", api_key_1="", api_key_2="", api_key_3="")))
    e._get_cached_audio = AsyncMock(return_value=None)
    e._generate_speech = AsyncMock(return_value=b"edge-mp3")
    await e.speak("Okay! <short pause> Done.")
    task = e.audio_queue.get_nowait()
    assert task.get("stream") is None and task["data"] == b"edge-mp3"
    assert task["text"] == "Okay! Done."
    e._generate_speech.assert_awaited_once_with("Okay! Done.")


@pytest.mark.asyncio
async def test_stop_during_stream_cancels_the_request(monkeypatch):
    monkeypatch.setattr(tts_module, "_ensure_mixer", lambda: False)
    e = engine()
    stream = stream_of([CHUNK] * 100, delay=0.05)
    e._active_stream = stream
    e.stop_playback_now()
    await asyncio.sleep(0.05)
    assert stream._task.done()
    assert e._speech_generation == 1


@pytest.mark.asyncio
async def test_chunks_that_pile_up_are_coalesced_into_bounded_sounds(fake_mixer):
    e = engine()
    await e._play_gemini_stream(stream_of([CHUNK] * 12), {"text": "A long enough reply"}, "local")
    sounds = fake_mixer.plays + fake_mixer.queues
    assert sum(s.samples for s in sounds) == 12 * 2400  # nothing lost
    assert len(sounds) < 12  # joined instead of one tiny sound per chunk
    assert max(s.samples for s in sounds) <= 9600 + 2400  # ~400 ms cap (one chunk of overshoot)


@pytest.mark.asyncio
async def test_take_pending_never_waits_and_keeps_the_end_marker():
    stream = stream_of([CHUNK] * 3)
    await stream.wait()
    got = stream.take_pending(10 ** 6)
    assert len(got) == 3 * len(CHUNK)
    assert stream.take_pending(10 ** 6) == b""
    assert [c async for c in stream.chunks()] == []  # end marker is still there
