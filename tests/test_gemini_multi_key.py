from types import SimpleNamespace
from unittest.mock import patch

from src.ai import gemini_client


def _settings(multi):
    return SimpleNamespace(gemini=SimpleNamespace(
        api_key="main", api_key_1="k1", api_key_2="k2", api_key_3="", multi_key=multi,
        model="m", max_tokens=10, temperature=0.1, auto_key_rotation=True))


def _keys(multi):
    with patch.object(gemini_client, "get_settings", return_value=_settings(multi)):
        client = gemini_client.GeminiClient.__new__(gemini_client.GeminiClient)
        try:
            gemini_client.GeminiClient.__init__(client)
        except Exception:
            pass
        return client.api_keys


def test_multi_key_on_uses_all_distinct_keys():
    assert _keys(True) == ["main", "k1", "k2"]


def test_multi_key_off_uses_only_the_main_key():
    assert _keys(False) == ["main"]
