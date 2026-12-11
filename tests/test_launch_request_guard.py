"""Launch requests ("open <name>") must not end up as a bare Google search."""
from __future__ import annotations

import pytest

from src.core.assistant import _is_google_search_only, _is_launch_request, _is_web_open_only, _launch_request_target, _repair_open_media_player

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


JELLYFIN_SITE = {
    "commands": [
        {"type": "shell_command", "params": {"command": 'start "" "https://jellyfin.org/downloads/clients/windows/"'}}
    ]
}


def test_web_open_only_detection():
    assert _is_web_open_only(JELLYFIN_SITE)
    assert _is_web_open_only(SEARCH)
    assert not _is_web_open_only({"commands": []})
    assert not _is_web_open_only({"commands": [{"type": "launch_app", "params": {"name": "jellyfin"}}]})
    assert not _is_web_open_only({"commands": JELLYFIN_SITE["commands"] * 2})
    assert not _is_web_open_only(
        {"commands": [{"type": "shell_command", "params": {"command": "notepad.exe"}}]}
    )


@pytest.mark.parametrize(
    "text,name",
    [("Open jellyfin.", "jellyfin"), ("please launch the Warframe", "Warframe"), ("Aiden, start Epic Games Launcher!", "Epic Games Launcher")],
)
def test_launch_request_target(text, name):
    assert _launch_request_target(text) == name


def test_open_jellyfin_with_bare_play_becomes_a_launch():
    plan = {
        "response": "Opening YouTube and playing Jellyfin.",
        "commands": [
            {"type": "media_control", "params": {"action": "play", "target": "jellyfin"}},
            {"type": "shell_command", "params": {"command": "start https://www.youtube.com"}},
        ],
    }
    fixed = _repair_open_media_player("Open YouTube and Jellyfin.", plan)
    assert fixed["commands"][0] == {"type": "launch_app", "params": {"name": "jellyfin"}}
    assert fixed["commands"][1] == plan["commands"][1]


def test_real_play_requests_are_left_alone():
    plan = {"commands": [{"type": "media_control", "params": {"action": "play", "target": "jellyfin"}}]}
    assert _repair_open_media_player("play jellyfin", plan) is plan
    titled = {"commands": [{"type": "media_control", "params": {"action": "play_title", "target": "jellyfin", "query": "Friends"}}]}
    assert _repair_open_media_player("open jellyfin and watch Friends", titled) is titled
