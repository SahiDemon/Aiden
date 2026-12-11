"""Spoken-audio caching: stable keys for repeated lines, a local disk tier, and cache warming."""
from __future__ import annotations

import asyncio

from src.speech.expression import expressionize, greeting_lines, startup_greeting
from src.speech.tts_disk_cache import TtsDiskCache


def test_same_code_made_line_gets_the_same_tags_every_time():
    line = "Afternoon. I'm here if you need anything."
    first = expressionize(line, "greeting")
    assert all(expressionize(line, "greeting") == first for _ in range(25))


def test_every_greeting_is_listed_for_warming_current_part_first():
    lines = greeting_lines(hour=14)
    assert len(lines) == 12 and len(set(lines)) == 12
    assert lines[0].startswith(("Good afternoon", "Afternoon"))
    assert startup_greeting(hour=14, rng=__import__("random").Random(1)).replace(",", "") in " ".join(lines).replace(",", "")


def test_disk_cache_round_trip_and_timings(tmp_path):
    cache = TtsDiskCache(tmp_path)
    assert cache.get("k") is None
    assert cache.put("k", b"RIFFdata", [{"text": "hi", "start": 0.0, "end": 0.2}])
    audio, words = cache.get("k")
    assert audio == b"RIFFdata" and words[0]["text"] == "hi"
    assert not cache.put("empty", b"")


def test_disk_cache_prunes_old_and_oversized(tmp_path, monkeypatch):
    import os, time
    from src.speech import tts_disk_cache as module

    cache = TtsDiskCache(tmp_path)
    cache.put("old", b"x" * 10)
    cache.put("new", b"y" * 10)
    old_path = cache._paths("old")[0]
    ancient = time.time() - module.MAX_AGE_SECONDS - 60
    os.utime(old_path, (ancient, ancient))
    cache.prune()
    assert cache.get("old") is None and cache.get("new") is not None
    monkeypatch.setattr(module, "MAX_BYTES", 5)
    cache.prune()
    assert cache.get("new") is None


def test_prewarm_generates_only_missing_clips_and_respects_the_limit(tmp_path):
    from src.speech.tts import TTSEngine

    engine = TTSEngine.__new__(TTSEngine)
    engine.provider = "gemini"
    engine.gemini_style_enabled = False
    engine._tts_disk_cache = TtsDiskCache(tmp_path)
    calls = []

    class FakeClient:
        async def generate_pcm(self, body, **kwargs):
            calls.append(body)
            return b"\x00\x01" * 4800

    engine._get_gemini_client = lambda: FakeClient()
    engine._gemini_style_and_body = lambda text, tone: ("", text)

    async def no_redis(*args, **kwargs):
        raise RuntimeError("redis down")

    import src.speech.tts as tts_module
    tts_module_get = tts_module.get_redis_client
    tts_module.get_redis_client = no_redis
    try:
        lines = ["One line.", "Two line.", "Three line.", "Four line."]
        assert asyncio.run(engine.prewarm(lines, limit=2)) == 2
        assert len(calls) == 2
        # a second pass finds those two on disk and creates the next ones only
        assert asyncio.run(engine.prewarm(lines, limit=5)) == 2
        assert len(calls) == 4
        assert asyncio.run(engine.prewarm(lines, limit=5)) == 0
    finally:
        tts_module.get_redis_client = tts_module_get
