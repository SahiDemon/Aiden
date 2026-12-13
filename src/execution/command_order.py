"""Rules for running several commands from one request.

Commands run in the order the user said them. The only changes are the ones
that keep a later command from being lost or a dependency from being broken.
"""

from __future__ import annotations

import asyncio
from contextvars import ContextVar
from typing import Any, Dict, List, Optional

Command = Dict[str, Any]

POWER_ACTIONS = frozenset({"shutdown", "restart", "sleep", "hibernate", "lock"})
EXIT_TYPES = frozenset({"self_termination", "restart_application"})
PLAY_ACTIONS = frozenset({"play", "resume", "play_track", "play_title", "play_playlist", "play_liked_songs",
                          "play_movie", "play_series"})
VOLUME_ACTIONS = frozenset({"set_volume", "volume_up", "volume_down", "mute", "unmute"})

# Set by the assistant when a newer request interrupts the plan that is running.
plan_interrupted: ContextVar[Optional[asyncio.Event]] = ContextVar("plan_interrupted", default=None)


def _params(command: Any) -> Dict[str, Any]:
    params = command.get("params") if isinstance(command, dict) else None
    return params if isinstance(params, dict) else {}


def _action(command: Any) -> str:
    return str(_params(command).get("action") or "").lower()


def _delay(command: Any) -> float:
    try:
        return float(_params(command).get("duration_seconds") or 0)
    except (TypeError, ValueError):
        return 0.0


# A power timer shorter than this would fire while earlier commands are still running.
SHORT_POWER_DELAY_SECONDS = 120


def is_cutoff(command: Any) -> bool:
    """True when running the command ends the session, so nothing may come after it."""
    if not isinstance(command, dict):
        return False
    kind = command.get("type")
    if kind in EXIT_TYPES:
        return True
    if kind == "system_command":
        return _action(command) in POWER_ACTIONS
    if kind == "scheduled_command" and _delay(command) < SHORT_POWER_DELAY_SECONDS:
        steps = _params(command).get("commands")
        if isinstance(steps, list):
            return any(is_cutoff(step) for step in steps)
        inner = _params(command).get("command")
        return is_cutoff(inner) if isinstance(inner, dict) else _action(command) in POWER_ACTIONS
    return False


def _player(command: Any) -> str:
    return str(_params(command).get("target") or "").lower()


def _is_media(command: Any, actions: frozenset) -> bool:
    return isinstance(command, dict) and command.get("type") == "media_control" and _action(command) in actions


def order_commands(commands: List[Command]) -> List[Command]:
    """Return the commands in the order they should run (spoken order unless a rule applies)."""
    ordered = list(commands)
    if len(ordered) < 2:
        return ordered

    # 1. "set the volume to 60 and play": the volume applies to the player that playback starts.
    index = 0
    while index < len(ordered):
        command = ordered[index]
        if _is_media(command, VOLUME_ACTIONS):
            for later in range(index + 1, len(ordered)):
                play = ordered[later]
                same_player = not _player(command) or not _player(play) or _player(command) == _player(play)
                if _is_media(play, PLAY_ACTIONS) and same_player:
                    ordered.insert(index, ordered.pop(later))
                    index += 1
                    break
        index += 1

    # 2. Switch the audio output before anything starts playing.
    outputs = [c for c in ordered if isinstance(c, dict) and c.get("type") == "system_control"
               and _action(c) == "audio.set_output"]
    if outputs:
        rest = [c for c in ordered if not any(c is o for o in outputs)]
        first_play = next((i for i, c in enumerate(rest) if _is_media(c, PLAY_ACTIONS)), None)
        if first_play is not None and any(ordered.index(o) > ordered.index(rest[first_play]) for o in outputs):
            ordered = rest[:first_play] + outputs + rest[first_play:]

    # 3. Anything that ends the session goes last, keeping its own order.
    return [c for c in ordered if not is_cutoff(c)] + [c for c in ordered if is_cutoff(c)]
