"""A revoked/leaked key must rotate to the next key instead of ending the request."""
import pytest

from src.ai.gemini_client import GeminiClient


@pytest.fixture
def client():
    c = GeminiClient.__new__(GeminiClient)
    return c


@pytest.mark.parametrize("message", [
    "403 Your API key was reported as leaked. Please use another API key.",
    "403 PERMISSION_DENIED: The caller does not have permission",
    "429 You exceeded your current quota, please check your plan and billing details.",
    "400 API key not valid. Please pass a valid API key.",
])
def test_key_level_errors_trigger_rotation(client, message):
    assert client._is_rate_limit_error(Exception(message)) is True


def test_ordinary_errors_do_not_rotate(client):
    assert client._is_rate_limit_error(Exception("Connection reset by peer")) is False


def test_return_to_primary_key_after_cooldown(monkeypatch):
    import time
    c = GeminiClient.__new__(GeminiClient)
    c.api_keys = ["paid", "free"]
    c.current_key_index = 1
    c._rotated_at = time.time() - GeminiClient.PRIMARY_RETRY_SECONDS - 1
    configured = []
    monkeypatch.setattr(c, "_configure_client", lambda: configured.append(c.current_key_index))
    c._return_to_primary_if_due()
    assert c.current_key_index == 0 and configured == [0]


def test_stays_on_fallback_key_during_cooldown(monkeypatch):
    import time
    c = GeminiClient.__new__(GeminiClient)
    c.api_keys = ["paid", "free"]
    c.current_key_index = 1
    c._rotated_at = time.time()
    monkeypatch.setattr(c, "_configure_client", lambda: None)
    c._return_to_primary_if_due()
    assert c.current_key_index == 1


def test_tts_uses_only_the_first_configured_key():
    from types import SimpleNamespace
    from src.speech.gemini_tts import collect_api_keys
    s = SimpleNamespace(api_key="", api_key_1="paid", api_key_2="free", api_key_3="")
    assert collect_api_keys(s) == ["paid"]
    assert collect_api_keys(SimpleNamespace(api_key="first", api_key_1="paid", api_key_2="", api_key_3="")) == ["first"]
    assert collect_api_keys(SimpleNamespace(api_key="", api_key_1="", api_key_2="", api_key_3="")) == []


def test_gemini_config_validates_timeout_transport_and_retries():
    from src.utils.config import GeminiConfig

    default = GeminiConfig(_env_file=None)
    assert default.timeout == 20.0
    assert default.transport == "rest"
    assert default.timeout_retries == 1

    custom = GeminiConfig(_env_file=None, timeout=12.5, transport=" GRPC ", timeout_retries=2)
    assert custom.timeout == 12.5
    assert custom.transport == "grpc"
    assert custom.timeout_retries == 2

    sanitized = GeminiConfig(_env_file=None, timeout=-5, transport="bogus", timeout_retries=-3)
    assert sanitized.timeout == 20.0
    assert sanitized.transport == "rest"
    assert sanitized.timeout_retries == 0

    blank_transport = GeminiConfig(_env_file=None, transport="")
    assert blank_transport.transport == ""


def test_configure_client_passes_configured_transport(monkeypatch):
    from types import SimpleNamespace
    from src.ai import gemini_client as mod

    calls = []
    monkeypatch.setattr(mod.genai, "configure", lambda **kw: calls.append(kw))
    monkeypatch.setattr(mod.genai, "GenerativeModel", lambda **kw: SimpleNamespace(**kw))

    c = GeminiClient.__new__(GeminiClient)
    c.api_keys = ["k1"]
    c.current_key_index = 0
    c.settings = SimpleNamespace(
        gemini=SimpleNamespace(model="gemini-2.5-flash-lite", temperature=0.3, max_tokens=2000, transport="rest")
    )
    c._configure_client()
    assert calls[-1] == {"api_key": "k1", "transport": "rest"}

    c.settings.gemini.transport = ""
    c._configure_client()
    assert calls[-1] == {"api_key": "k1"}


def _make_chat_client(keys, *, timeout=5.0, timeout_retries=1):
    from types import SimpleNamespace

    c = GeminiClient.__new__(GeminiClient)
    c.api_keys = list(keys)
    c.current_key_index = 0
    c.initial_key_index = 0
    c.key_rotated = False
    c._rotated_at = 0.0
    c.settings = SimpleNamespace(
        gemini=SimpleNamespace(
            model="gemini-2.5-flash-lite",
            temperature=0.3,
            max_tokens=2000,
            timeout=timeout,
            transport="rest",
            timeout_retries=timeout_retries,
        )
    )
    return c


@pytest.mark.asyncio
async def test_chat_retries_after_timeout_and_reconfigures(monkeypatch):
    import json
    from types import SimpleNamespace
    from google.api_core import exceptions as google_exceptions

    c = _make_chat_client(["k1"], timeout=7.5, timeout_retries=1)
    seen_timeouts = []
    reconfigured = []

    def make_model(attempt_box):
        def generate_content(prompt, request_options=None):
            seen_timeouts.append(request_options)
            attempt_box[0] += 1
            if attempt_box[0] == 1:
                raise google_exceptions.DeadlineExceeded("504 Deadline Exceeded")
            return SimpleNamespace(text=json.dumps({"intent": "greeting", "commands": [], "response": "Hi"}))
        return SimpleNamespace(generate_content=generate_content)

    attempts = [0]
    c.model_json = make_model(attempts)
    c.model_text = c.model_json
    monkeypatch.setattr(c, "_configure_client", lambda: (reconfigured.append(c.current_key_index), setattr(c, "model_json", make_model(attempts))))

    res = await c.chat([{"role": "user", "content": "yo"}])
    assert res is not None and res["response"] == "Hi"
    assert reconfigured == [0]
    assert seen_timeouts == [{"timeout": 7.5}, {"timeout": 7.5}]


@pytest.mark.asyncio
async def test_chat_returns_none_when_timeout_retries_exhausted(monkeypatch):
    from types import SimpleNamespace

    c = _make_chat_client(["k1", "k2"], timeout=0.05, timeout_retries=1)
    calls = []

    def generate_content(prompt, request_options=None):
        calls.append(request_options)
        raise TimeoutError("timed out")

    c.model_json = SimpleNamespace(generate_content=generate_content)
    c.model_text = c.model_json
    monkeypatch.setattr(c, "_configure_client", lambda: None)

    res = await c.chat([{"role": "user", "content": "yo"}])
    assert res is None
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_chat_rotates_key_after_timeout_retry_hits_rate_limit(monkeypatch):
    import json
    from types import SimpleNamespace

    c = _make_chat_client(["k1", "k2"], timeout=5.0, timeout_retries=1)
    step = [0]

    def generate_content(prompt, request_options=None):
        step[0] += 1
        if step[0] == 1:
            raise TimeoutError("timed out")
        if step[0] == 2:
            raise Exception("429 quota exceeded")
        return SimpleNamespace(text=json.dumps({"intent": "greeting", "commands": [], "response": "Recovered"}))

    c.model_json = SimpleNamespace(generate_content=generate_content)
    c.model_text = c.model_json
    monkeypatch.setattr(c, "_configure_client", lambda: None)

    res = await c.chat([{"role": "user", "content": "yo"}])
    assert res is not None and res["response"] == "Recovered"
    assert c.current_key_index == 1


@pytest.mark.asyncio
async def test_chat_propagates_cancellation_immediately(monkeypatch):
    import asyncio
    import time
    from types import SimpleNamespace

    c = _make_chat_client(["k1"], timeout=10.0, timeout_retries=2)

    def slow_generate(prompt, request_options=None):
        time.sleep(0.5)
        return SimpleNamespace(text="{}")

    c.model_json = SimpleNamespace(generate_content=slow_generate)
    c.model_text = c.model_json
    monkeypatch.setattr(c, "_configure_client", lambda: None)

    task = asyncio.create_task(c.chat([{"role": "user", "content": "yo"}]))
    await asyncio.sleep(0.02)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
