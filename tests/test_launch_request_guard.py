"""Launch requests ("open <name>") must not end up as a bare Google search."""
from __future__ import annotations

import pytest

from src.core.assistant import _is_google_search_only, _is_launch_request

SEARCH = {
    "commands": [
        {"type": "shell_command", "params": {"command": 'start "" "https://www.google.com/search?q=Marvel+Rivals"'}}
    ]
}


@pytest.mark.parametrize(
    "text",
    ["Open Marvel Rivals", "open marvel rivals.", "please launch Warframe", "Aiden, start the Epic Launcher", "play Valorant"],
)
def test_launch_phrases_are_launch_requests(text):
    assert _is_launch_request(text)


@pytest.mark.parametrize(
    "text",
    ["open google.com", "play despacito on youtube", "what is Marvel Rivals", "search for Marvel Rivals", "tell me about open source"],
)
def test_non_launch_phrases_are_not_launch_requests(text):
    assert not _is_launch_request(text)


def test_google_search_only_detection():
    assert _is_google_search_only(SEARCH)
    assert not _is_google_search_only({"commands": []})
    assert not _is_google_search_only({"commands": [{"type": "launch_app", "params": {"name": "x"}}]})
    assert not _is_google_search_only(
        {"commands": [{"type": "shell_command", "params": {"command": 'start "" "https://mail.google.com"'}}]}
    )
    assert not _is_google_search_only({"commands": SEARCH["commands"] * 2})
