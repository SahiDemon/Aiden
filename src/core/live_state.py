"""A short, cheap snapshot of the PC, given to the planner before it acts."""

from __future__ import annotations

import psutil

from src.execution import activity_log

# Apps whose being open or closed changes what a command should do.
WATCHED = {
    "spotify.exe": "Spotify", "chrome.exe": "Chrome", "msedge.exe": "Edge", "firefox.exe": "Firefox",
    "brave.exe": "Brave", "jellyfinmediaplayer.exe": "Jellyfin Media Player", "vlc.exe": "VLC",
    "steam.exe": "Steam", "discord.exe": "Discord", "code.exe": "VS Code",
}


def _running() -> set:
    names = set()
    for process in psutil.process_iter(["name"]):
        label = WATCHED.get((process.info.get("name") or "").lower())
        if label:
            names.add(label)
    return names


def slow_start_notice(commands) -> str:
    """What to say first when a command has to open an app before it can work."""
    needs_spotify = any(
        isinstance(c, dict) and c.get("type") == "media_control" and isinstance(c.get("params"), dict)
        and str(c["params"].get("target") or "").lower() == "spotify"
        for c in commands
    )
    if needs_spotify and "Spotify" not in _running():
        return "Spotify is closed, so I'm opening it first. One moment."
    return ""


def open_apps() -> str:
    names = _running()
    closed = "Spotify" not in names
    text = "Open now: " + (", ".join(sorted(names)) or "none of the watched apps")
    return text + (". Spotify is closed; playing on it opens it first and takes up to 30 seconds." if closed else "")


def describe() -> str:
    actions = activity_log.summary()
    return (
        "## LIVE STATE (true right now; overrides anything said earlier)\n"
        + open_apps()
        + "\nRecent actions:\n"
        + (actions or "- none")
    )
