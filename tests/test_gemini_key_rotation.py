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
