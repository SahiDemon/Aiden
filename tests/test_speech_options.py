"""Settings -> Speech backend: voice/model options and the browser voice preview (network mocked)."""
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import src.api.speech_options as so
from src.api.access_control import AccessControlMiddleware, AccessPolicy
from src.speech import gemini_tts
from src.speech.voices import BUILTIN_GEMINI_VOICES, VoiceCatalog, edge_rate_string

SECRET = "AIza-SECRET-KEY-123456"
EDGE = [{"id": "en-US-AvaNeural", "name": "Ava", "locale": "en-US", "gender": "Female"},
        {"id": "en-GB-SoniaNeural", "name": "Sonia", "locale": "en-GB", "gender": "Female"}]
PCM = bytes([1, 0]) * 2400


def speech_settings(**over):
    base = dict(tts_provider="gemini", gemini_tts_voice="Fola", gemini_tts_model="gemini-3.8-flash-lite-tts",
                gemini_tts_style="warm, calm and quietly confident", gemini_tts_style_enabled=True, gemini_tts_jitter_ms=200,
                tts_voice="en-US-AvaNeural", tts_rate=1.2)
    base.update(over)
    return SimpleNamespace(speech=SimpleNamespace(**base))


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def env(monkeypatch, tmp_path):
    clock = Clock()
    path = tmp_path / "tts_voices.json"
    catalog = VoiceCatalog(path=path, clock=clock)

    async def edge_voices(lister=None):
        return [dict(v) for v in EDGE]

    monkeypatch.setattr(catalog, "edge_voices", edge_voices)
    monkeypatch.setattr(so, "get_catalog", lambda: catalog)
    monkeypatch.setattr(so, "get_settings", lambda: speech_settings())
    monkeypatch.setattr(so, "_keys", lambda: [SECRET])
    monkeypatch.setattr(so, "_clock", clock)
    so._previews.clear()
    yield SimpleNamespace(catalog=catalog, path=path, clock=clock)
    so._previews.clear()


def build_app(**policy):
    app = FastAPI()
    app.add_middleware(AccessControlMiddleware, policy=AccessPolicy(**policy))
    app.include_router(so.router)
    return app


def client(**policy):
    return TestClient(build_app(**policy), client=("127.0.0.1", 5000))


def write_voices(path, voices, **extra):
    path.write_text(json.dumps({"gemini": {"voices": voices, **extra}}), encoding="utf-8")


def test_options_shape_and_file_source_wins(env, monkeypatch):
    write_voices(env.path, [{"id": "Fola", "gender": "female", "note": "Clear"}, "Puck"])

    async def boom(*a, **k):
        raise AssertionError("API must not be called when the file has voices")

    monkeypatch.setattr(env.catalog, "fetch_api_voices", boom)
    data = client().get("/api/v1/speech/options").json()
    assert data["current"] == {"provider": "gemini", "voice": "Fola", "model": "gemini-3.8-flash-lite-tts",
                               "style": "warm, calm and quietly confident", "style_enabled": True, "jitter_ms": 200,
                               "edge_voice": "en-US-AvaNeural", "edge_rate": 1.2}
    assert [v["id"] for v in data["gemini"]["voices"]] == ["Fola", "Puck"]
    assert data["gemini"]["voices"][0] == {"id": "Fola", "name": "Fola", "gender": "female", "accent": "", "note": "Clear"}
    assert data["gemini"]["voices_source"] == "file"
    assert [m["id"] for m in data["gemini"]["models"]][0] == "gemini-3.8-flash-lite-tts"
    assert {"id", "name", "locale", "gender"} <= set(data["edge"]["voices"][0])


def test_api_is_used_when_file_is_empty_and_cached_for_an_hour(env, monkeypatch):
    calls = []

    async def fetch(key, codes, http_client=None):
        calls.append((key, tuple(codes)))
        return [{"id": "Fola", "name": "Fola", "gender": "female", "accent": "", "note": ""},
                {"id": "Wren", "name": "Wren", "gender": "male", "accent": "", "note": ""}]

    monkeypatch.setattr(env.catalog, "fetch_api_voices", fetch)
    write_voices(env.path, [])
    c = client()
    first = c.get("/api/v1/speech/options").json()["gemini"]
    assert first["voices_source"] == "api" and [v["id"] for v in first["voices"]] == ["Fola", "Wren"]
    c.get("/api/v1/speech/options")
    assert len(calls) == 1 and calls[0][1] == ("en-US",)
    env.clock.now += 3601
    c.get("/api/v1/speech/options")
    assert len(calls) == 2


def test_builtin_list_when_file_missing_and_api_fails(env, monkeypatch):
    async def fail(*a, **k):
        raise RuntimeError("offline")

    monkeypatch.setattr(env.catalog, "fetch_api_voices", fail)
    data = client().get("/api/v1/speech/options").json()["gemini"]
    assert data["voices_source"] == "builtin"
    ids = [v["id"] for v in data["voices"]]
    assert ids == [v["id"] for v in BUILTIN_GEMINI_VOICES] and ids[0] == "Fola" and len(ids) == 31
    assert "Sulafat" in ids and "Zubenelgenubi" in ids


def test_no_api_key_skips_the_api_and_uses_builtin(env, monkeypatch):
    monkeypatch.setattr(so, "_keys", lambda: [])
    data = client().get("/api/v1/speech/options").json()["gemini"]
    assert data["voices_source"] == "builtin" and data["has_api_key"] is False


def test_file_is_hot_reloaded_when_it_changes(env):
    write_voices(env.path, ["Fola"])
    c = client()
    assert [v["id"] for v in c.get("/api/v1/speech/options").json()["gemini"]["voices"]] == ["Fola"]
    write_voices(env.path, ["Fola", "Kore", "Puck"])
    assert [v["id"] for v in c.get("/api/v1/speech/options").json()["gemini"]["voices"]] == ["Fola", "Kore", "Puck"]
    env.path.write_text("{not json", encoding="utf-8")  # an invalid file is ignored, not fatal
    assert c.get("/api/v1/speech/options").status_code == 200


def test_file_models_and_language_codes_are_honoured_and_current_values_stay_selectable(env, monkeypatch):
    env.path.write_text(json.dumps({"gemini": {"models": [{"id": "gemini-x-tts", "label": "X", "note": "n"}],
                                               "language_codes": ["en-GB", "bogus"], "voices": []}}), encoding="utf-8")
    seen = {}

    async def fetch(key, codes, http_client=None):
        seen["codes"] = tuple(codes)
        return [{"id": "Wren", "name": "Wren", "gender": "", "accent": "", "note": ""}]

    monkeypatch.setattr(env.catalog, "fetch_api_voices", fetch)
    data = client().get("/api/v1/speech/options").json()["gemini"]
    assert seen["codes"] == ("en-GB",)
    # a configured voice/model missing from the served lists is appended so the UI can still show it
    assert [m["id"] for m in data["models"]] == ["gemini-x-tts", "gemini-3.8-flash-lite-tts"]
    assert [v["id"] for v in data["voices"]] == ["Wren", "Fola"]


@pytest.mark.asyncio
async def test_fetch_api_voices_uses_display_name_and_follows_pages():
    pages = [{"voices": [{"display_name": "Fola", "id": "en-us-fola", "gender": "female", "accent": "Northwest",
                          "description": "Clear voice."}], "next_page_token": "t2"},
             {"voices": [{"display_name": "Puck", "gender": "male"}]}]
    seen = []

    class Resp:
        status_code = 200

        def __init__(self, payload):
            self._p = payload

        def json(self):
            return self._p

    class Http:
        async def get(self, url, params=None, headers=None):
            seen.append((params, headers))
            return Resp(pages[len(seen) - 1])

    voices = await VoiceCatalog().fetch_api_voices("k", ["en-US"], Http())
    assert [v["id"] for v in voices] == ["Fola", "Puck"] and voices[0]["note"] == "Clear voice."
    assert seen[0][0]["type"] == "prebuilt" and seen[0][0]["language_code"] == "en-US"
    assert seen[1][0]["page_token"] == "t2"


def test_edge_rate_steps_are_distinct_and_default_is_unchanged():
    assert edge_rate_string(1.15) == "+15%" and edge_rate_string(1.2) == "+20%" and edge_rate_string(1.0) == "+0%"
    steps = [edge_rate_string(r) for r in (0.8, 0.9, 1.0, 1.1, 1.15, 1.2, 1.3, 1.5)]
    assert len(set(steps)) == len(steps)
    assert edge_rate_string("junk") == "+0%" and edge_rate_string(9) == "+50%"


def test_options_never_contain_the_api_key(env):
    assert SECRET not in client().get("/api/v1/speech/options").text


@pytest.fixture
def gemini_calls(monkeypatch):
    calls = []

    async def generate(self, text, style=None):
        calls.append({"text": text, "style": style, "voice": self.voice, "model": self.model, "keys": list(self.api_keys)})
        return PCM

    monkeypatch.setattr(gemini_tts.GeminiTTSClient, "generate_pcm", generate)
    return calls


def post(c, **body):
    return c.post("/api/v1/speech/preview", json={"provider": "gemini", "voice": "Fola", **body})


def test_gemini_preview_returns_wav_with_default_sample_and_style(env, gemini_calls):
    write_voices(env.path, ["Fola"])
    r = post(client())
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav" and r.content[:4] == b"RIFF"
    assert r.headers["cache-control"] == "no-store"
    call = gemini_calls[0]
    assert call["text"] == "Hey, I'm Aiden. This is how I sound."
    assert call["style"] == "warm, calm and quietly confident"
    assert call["voice"] == "Fola" and call["model"] == "gemini-3.8-flash-lite-tts"
    assert SECRET not in str(r.headers)


def test_gemini_preview_passes_style_via_speech_metadata_for_all_lengths(env, gemini_calls):
    write_voices(env.path, ["Fola"])
    c = client()
    post(c, text="Five words only here.", style="bright, crisp and confident")
    assert gemini_calls[-1]["text"] == "Five words only here."
    assert gemini_calls[-1]["style"] == "bright, crisp and confident"
    post(c, text="Now this one has six words.", style="bright, crisp and confident", model="gemini-3.8-flash-tts")
    assert gemini_calls[-1]["text"] == "Now this one has six words."
    assert gemini_calls[-1]["style"] == "bright, crisp and confident"
    assert gemini_calls[-1]["model"] == "gemini-3.8-flash-tts"
    for call in gemini_calls:
        assert "[" not in call["text"]
        assert "say this" not in call["text"].lower() and "voice:" not in call["text"].lower()


def test_preview_text_over_240_chars_is_rejected_not_truncated(env, gemini_calls):
    write_voices(env.path, ["Fola"])
    c = client()
    r = post(c, text="word " * 60)
    assert r.status_code == 422 and r.json()["error"] == "text_too_long" and "240" in r.json()["detail"]
    assert gemini_calls == []
    exactly = ("a" * 239 + " ")[:so.MAX_TEXT_CHARS]
    assert post(c, text=exactly).status_code == 200


def test_preview_control_characters_are_removed(env, gemini_calls):
    write_voices(env.path, ["Fola"])
    post(client(), text="Hello there \x00my\x07 friend, how are you?")
    sent = gemini_calls[0]["text"]
    assert "\x00" not in sent and "\x07" not in sent


@pytest.mark.parametrize("body,code", [
    ({"provider": "azure", "voice": "Fola"}, "invalid_provider"),
    ({"provider": "gemini", "voice": "Nobody"}, "unknown_voice"),
    ({"provider": "gemini", "voice": "Fola", "model": "gpt-4"}, "unknown_model"),
    ({"provider": "gemini", "voice": "Fola", "style": "Say this warmly"}, "invalid_style"),
    ({"provider": "gemini", "voice": "Fola", "style": "[calm] [warm]"}, "invalid_style"),
    ({"provider": "edge", "voice": "en-US-Nope"}, "unknown_voice"),
    ({"provider": "edge", "voice": "en-US-AvaNeural", "rate": 9}, "invalid_rate"),
])
def test_preview_rejects_unknown_or_invalid_input_without_calling_gemini(env, gemini_calls, body, code):
    write_voices(env.path, ["Fola"])
    r = client().post("/api/v1/speech/preview", json=body)
    assert r.status_code == 422 and r.json()["error"] == code and r.json()["detail"]
    assert gemini_calls == []


def test_preview_missing_fields_is_a_422(env):
    assert client().post("/api/v1/speech/preview", json={"provider": "gemini"}).status_code == 422


def test_preview_without_api_key_is_a_clear_json_error(env, monkeypatch):
    write_voices(env.path, ["Fola"])
    monkeypatch.setattr(so, "_keys", lambda: [])
    r = post(client())
    assert r.status_code == 409 and r.json()["error"] == "no_api_key"


def test_preview_quota_network_and_key_errors_are_mapped_and_leak_nothing(env, monkeypatch):
    write_voices(env.path, ["Fola"])
    outcomes = iter([gemini_tts.GeminiTTSHTTPError(429, f"RESOURCE_EXHAUSTED key={SECRET}"),
                     gemini_tts.GeminiTTSHTTPError(403, SECRET),
                     gemini_tts.GeminiTTSError("no audio"), ConnectionError(SECRET)])

    async def generate(self, text, style=None):
        raise next(outcomes)

    monkeypatch.setattr(gemini_tts.GeminiTTSClient, "generate_pcm", generate)
    c = client()
    results = [post(c) for _ in range(4)]
    assert [(r.status_code, r.json()["error"]) for r in results] == [
        (429, "quota"), (502, "key_rejected"), (502, "no_audio"), (504, "network")]
    assert all(SECRET not in r.text for r in results)


def test_preview_is_rate_limited_globally_and_recovers(env, gemini_calls):
    write_voices(env.path, ["Fola"])
    c = client()
    assert all(post(c).status_code == 200 for _ in range(so.RATE_LIMIT_COUNT))
    blocked = post(c)
    assert blocked.status_code == 429 and blocked.json()["error"] == "rate_limited"
    assert int(blocked.headers["retry-after"]) >= 1
    assert len(gemini_calls) == so.RATE_LIMIT_COUNT
    env.clock.now += so.RATE_LIMIT_WINDOW + 1
    assert post(c).status_code == 200


def test_rejected_requests_do_not_spend_the_rate_budget(env, gemini_calls, monkeypatch):
    write_voices(env.path, ["Fola"])
    c = client()
    for _ in range(30):
        post(c, voice="Nobody")
        post(c, style="Say this warmly")
        post(c, model="gpt-4")
        post(c, text="x" * 500)
        c.post("/api/v1/speech/preview", json={"provider": "edge", "voice": "en-US-Nope"})
    monkeypatch.setattr(so, "_keys", lambda: [])
    for _ in range(30):
        assert post(c).status_code == 409  # no key: refused before a slot is recorded
    assert len(so._previews) == 0
    monkeypatch.setattr(so, "_keys", lambda: [SECRET])
    assert post(c).status_code == 200 and len(so._previews) == 1


def test_failed_voice_library_lookup_is_negative_cached_for_a_minute(env, monkeypatch):
    calls = []

    async def fail(*a, **k):
        calls.append(1)
        raise RuntimeError("offline")

    monkeypatch.setattr(env.catalog, "fetch_api_voices", fail)
    c = client()
    for _ in range(5):
        assert c.get("/api/v1/speech/options").json()["gemini"]["voices_source"] == "builtin"
    assert len(calls) == 1
    env.clock.now += 61
    c.get("/api/v1/speech/options")
    assert len(calls) == 2


def test_preview_never_triggers_a_voice_library_fetch_for_a_listed_voice(env, gemini_calls, monkeypatch):
    calls = []

    async def fetch(*a, **k):
        calls.append(1)
        return []

    monkeypatch.setattr(env.catalog, "fetch_api_voices", fetch)
    # file list: no fetch at all
    write_voices(env.path, ["Fola"])
    assert post(client()).status_code == 200
    # empty file: a built-in voice validates without any network call
    write_voices(env.path, [])
    assert post(client(), voice="Puck").status_code == 200
    assert calls == []
    # a voice only the library knows is looked up (once; failures are then negative-cached)
    assert post(client(), voice="Unlisted").status_code == 422
    assert post(client(), voice="Unlisted").status_code == 422
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_failed_edge_voice_list_is_negative_cached_for_a_minute():
    clock = Clock()
    catalog = VoiceCatalog(clock=clock)
    calls = []

    async def lister():
        calls.append(1)
        raise OSError("offline")

    for _ in range(4):
        assert (await catalog.edge_voices(lister))[0]["id"] == "en-US-AvaNeural"
    assert len(calls) == 1
    clock.now += 61
    await catalog.edge_voices(lister)
    assert len(calls) == 2


def test_edge_preview_streams_audio_and_strips_tags(env, monkeypatch):
    seen = {}

    class Communicate:
        def __init__(self, text, voice, rate="+0%", **kw):
            seen.update(text=text, voice=voice, rate=rate)

        async def stream(self):
            yield {"type": "WordBoundary"}
            yield {"type": "audio", "data": b"ID3abc"}
            yield {"type": "audio", "data": b"def"}

    import edge_tts
    monkeypatch.setattr(edge_tts, "Communicate", Communicate)
    r = client().post("/api/v1/speech/preview", json={"provider": "edge", "voice": "en-US-AvaNeural", "rate": 1.2})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/mpeg" and r.content == b"ID3abcdef"
    assert seen == {"text": "Hey, I'm Aiden. This is how I sound.", "voice": "en-US-AvaNeural", "rate": "+20%"}


def test_edge_preview_network_failure_is_a_json_error(env, monkeypatch):
    class Communicate:
        def __init__(self, *a, **k):
            pass

        async def stream(self):
            raise OSError("getaddrinfo failed")
            yield

    import edge_tts
    monkeypatch.setattr(edge_tts, "Communicate", Communicate)
    r = client().post("/api/v1/speech/preview", json={"provider": "edge", "voice": "en-US-AvaNeural"})
    assert r.status_code == 504 and r.json()["error"] == "network"


def test_routes_follow_the_same_access_rules_as_other_routes(env, gemini_calls):
    write_voices(env.path, ["Fola"])
    app = build_app(auth_token="s3cret")
    tunnel = {"Cf-Connecting-Ip": "1.2.3.4"}
    remote = TestClient(app)  # the TestClient default host is not loopback
    assert remote.get("/api/v1/speech/options", headers=tunnel).status_code == 403
    body = {"provider": "gemini", "voice": "Fola"}
    assert remote.post("/api/v1/speech/preview", headers=tunnel, json=body).status_code == 403
    ok = remote.get("/api/v1/speech/options", headers={**tunnel, "Authorization": "Bearer s3cret"})
    assert ok.status_code == 200
    assert gemini_calls == []
    assert TestClient(app, client=("127.0.0.1", 5000)).get("/api/v1/speech/options").status_code == 200


def test_style_bracket_is_never_sent_when_style_direction_is_off(env, gemini_calls, monkeypatch):
    """When style direction is off, no style is sent and unreliable filler tags are stripped."""
    import src.api.speech_options as so
    monkeypatch.setattr(so, "get_settings", lambda: speech_settings(gemini_tts_style_enabled=False))
    write_voices(env.path, ["Fola"])
    post(client(), text="Now this one has six words <breath> easily.", style="bright, crisp and confident")
    assert gemini_calls[-1]["text"] == "Now this one has six words easily."
    assert gemini_calls[-1]["style"] is None
    assert "[" not in gemini_calls[-1]["text"]


def test_options_report_which_model_is_really_speaking_when_quota_is_spent(env, monkeypatch):
    import time as _time
    from src.speech import gemini_tts as gt
    write_voices(env.path, ["Fola"])
    gt.GeminiTTSClient._EXHAUSTED.clear()
    gt.GeminiTTSClient._EXHAUSTED["gemini-3.8-flash-lite-tts"] = _time.time() + 600
    try:
        quota = client().get("/api/v1/speech/options").json()["gemini"]["quota"]
    finally:
        gt.GeminiTTSClient._EXHAUSTED.clear()
    assert quota["active_model"] == "gemini-3.8-flash-tts"
    assert quota["exhausted"][0]["model"] == "gemini-3.8-flash-lite-tts" and 0 < quota["exhausted"][0]["retry_after_s"] <= 600
