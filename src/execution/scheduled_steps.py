"""The steps a scheduled request runs, and how to say them in plain words.

One resolver is shared by everything that has to agree on what a timer will do:
the executor that stores it, the scheduler that runs it, and the remote
confirmation gate that decides whether it needs the user's approval. If they
disagreed, a request could be approved as one thing and run as another.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from src.execution.command_order import is_cutoff, order_commands
from src.utils.command_capabilities import command_action_error

Command = Dict[str, Any]

SCHEDULABLE_TYPES = frozenset({
    "launch_app", "kill_process", "system_command", "system_control",
    "fan_control", "media_control", "wake_word_control", "ups_control",
    "game_booster", "shell_command",
})
UNSCHEDULABLE_TYPES = frozenset({
    "scheduled_command", "cancel_timer", "update_timer", "self_termination", "restart_application",
})
POWER_ACTIONS = frozenset({"shutdown", "restart", "sleep", "hibernate", "lock"})
LEGACY_MEDIA_ACTIONS = frozenset({
    "play", "pause", "resume", "next", "previous", "set_volume",
    "play_track", "play_playlist", "play_liked_songs", "transfer",
    "get_current_track", "identify", "what_song",
})
METADATA_KEYS = frozenset({
    "action", "duration_seconds", "user_id", "conversation_id", "command", "commands",
    "command_params", "params",
})
# Stored command_data type for a timer that runs several steps.
SEQUENCE_TYPE = "sequence"
MAX_STEPS = 12


def _legacy_command(action: str, params: Dict[str, Any]) -> Optional[Command]:
    """Translate pre-nested shapes ({action: "play", target: "spotify"}) into a normal command."""
    legacy_params = params.get("command_params")
    if legacy_params is None:
        legacy_params = params.get("params")
    direct = {key: value for key, value in params.items() if key not in METADATA_KEYS}
    if action in SCHEDULABLE_TYPES:
        return {"type": action, "params": legacy_params if isinstance(legacy_params, dict) else direct}
    if action in LEGACY_MEDIA_ACTIONS:
        media = dict(legacy_params) if isinstance(legacy_params, dict) else direct
        media.setdefault("action", action)
        return {"type": "media_control", "params": media}
    return None


def _canonical_step(step: Any) -> Tuple[Optional[Command], Optional[str]]:
    if not isinstance(step, dict) or not isinstance(step.get("type"), str) or not step["type"].strip() \
            or not isinstance(step.get("params", {}), dict):
        return None, "Scheduled command must include a command with a type"
    kind = step["type"].strip().lower()
    if kind in UNSCHEDULABLE_TYPES:
        return None, f"Cannot schedule command type: {kind}"
    if kind not in SCHEDULABLE_TYPES:
        return None, f"Unsupported scheduled command type: {kind}"
    command = {"type": kind, "params": dict(step.get("params") or {})}
    error = command_action_error(command)
    if error:
        return None, error
    return command, None


def resolve_steps(params: Any) -> Tuple[Optional[List[Command]], Optional[str]]:
    """The commands a scheduled_command will run, in run order, or (None, reason).

    Accepts ``commands`` (several steps), ``command`` (one step), and the older
    compact shapes (``action: "shutdown"`` or ``action: "play", target: ...``).
    """
    if not isinstance(params, dict):
        return None, "Scheduled command needs parameters"
    raw_list = params.get("commands")
    nested = params.get("command")
    action = str(params.get("action") or "").strip().lower()
    if raw_list is not None:
        if nested is not None or not isinstance(raw_list, list) or not raw_list:
            return None, "Use either commands or command for a scheduled request, not both"
        raw_steps = list(raw_list)
    elif nested is not None:
        raw_steps = [nested]
    elif action in POWER_ACTIONS:
        raw_steps = [{"type": "system_command", "params": {"action": action}}]
    elif action:
        legacy = _legacy_command(action, params)
        if legacy is None:
            return None, f"Invalid action. Valid actions: {', '.join(sorted(POWER_ACTIONS))}"
        raw_steps = [legacy]
    else:
        return None, "No action specified"
    if len(raw_steps) > MAX_STEPS:
        return None, f"A scheduled request can have at most {MAX_STEPS} steps"
    steps: List[Command] = []
    for raw in raw_steps:
        step, error = _canonical_step(raw)
        if error:
            return None, error
        steps.append(step)
    return order_commands(steps), None


def to_command_data(steps: List[Command]) -> Command:
    """What is stored for a timer: one step as itself (older format), several as a sequence."""
    if len(steps) == 1:
        return steps[0]
    return {"type": SEQUENCE_TYPE, "params": {"commands": steps}}


def stored_steps(action: Optional[str], command_data: Any) -> List[Command]:
    """The steps of a stored timer, for every format ever stored."""
    if isinstance(command_data, dict) and command_data.get("type") == SEQUENCE_TYPE:
        steps = (command_data.get("params") or {}).get("commands") or []
        return order_commands([step for step in steps if isinstance(step, dict)])
    if isinstance(command_data, dict) and command_data.get("type"):
        return [{"type": command_data["type"], "params": command_data.get("params") or {}}]
    return [{"type": "system_command", "params": {"action": str(action or "").lower()}}]


def step_key(step: Command) -> str:
    return json.dumps({"type": step.get("type"), "params": step.get("params") or {}}, sort_keys=True, default=str)


def _step_identity(step: Command) -> Tuple[str, str, str]:
    params = step.get("params") or {}
    what = params.get("action") or params.get("control_id") or params.get("operation") or ""
    target = params.get("target") or params.get("name") or ""
    return str(step.get("type")), str(what).lower(), str(target).lower()


def steps_overlap(first: List[Command], second: List[Command]) -> bool:
    """True when two schedules do some of the same things (same kind, action and target)."""
    left = {_step_identity(step) for step in first}
    return any(_step_identity(step) in left for step in second)


def has_cutoff(steps: List[Command]) -> bool:
    return any(is_cutoff(step) for step in steps)


# --- plain words -----------------------------------------------------------

_PLAYERS = {"spotify": "Spotify", "jellyfin": "Jellyfin", "youtube": "YouTube", "youtube_music": "YouTube Music"}
_POWER_WORDS = {
    "shutdown": "Shut down the PC", "restart": "Restart the PC", "sleep": "Put the PC to sleep",
    "hibernate": "Hibernate the PC", "lock": "Lock the PC",
    "empty_recycle_bin": "Empty the Recycle Bin", "clear_recycle_bin": "Empty the Recycle Bin",
}
_SYSTEM_CONTROL_WORDS = {
    "wifi.turn_on": "Turn Wi-Fi on", "wifi.turn_off": "Turn Wi-Fi off",
    "wifi.disconnect_current": "Disconnect Wi-Fi", "bluetooth.turn_on": "Turn Bluetooth on",
    "bluetooth.turn_off": "Turn Bluetooth off", "system.airplane_mode_on": "Turn airplane mode on",
    "system.airplane_mode_off": "Turn airplane mode off", "power.enable_saving_mode": "Switch to power saving",
    "power.enable_balanced_mode": "Switch to the balanced power plan", "display.turn_off_screen": "Turn the screen off",
    "audio.mute": "Mute the PC", "audio.unmute": "Unmute the PC", "audio.toggle_mute": "Toggle PC mute",
    "audio.volume_up": "Turn the PC volume up", "audio.volume_down": "Turn the PC volume down",
    "system.battery_status": "Check the battery", "system.cpu_usage": "Check the CPU",
    "system.memory_usage": "Check the RAM",
    "system.gpu_status": "Check the GPU",
}
_FAN_CONTROLS = {"speed": "speed", "mode": "mode", "osc": "oscillation", "timer": "timer"}
_DOUBLE_FINAL = {"run", "shut", "put", "stop", "skip", "quit", "set", "get", "plan"}


def _app_name(name: Any) -> str:
    text = str(name or "the app").strip()
    text = re.sub(r"\s*\(PID:.*\)$", "", text)
    if text.lower().endswith(".exe"):
        text = text[:-4]
    return text[:1].upper() + text[1:] if text.islower() else text


def _percent(value: Any) -> str:
    try:
        return f"{int(float(value))}%"
    except (TypeError, ValueError):
        return ""


def step_label(step: Any) -> str:
    """A short imperative description, e.g. "Play Spotify at 100%" or "Turn the fan off"."""
    if not isinstance(step, dict):
        return "Run an action"
    kind = str(step.get("type") or "")
    params = step.get("params") if isinstance(step.get("params"), dict) else {}
    action = str(params.get("action") or "").lower()
    if kind == "media_control":
        player = _PLAYERS.get(str(params.get("target") or "").lower(), "")
        on = f" on {player}" if player else ""
        query = str(params.get("query") or "").strip()
        volume = _percent(params.get("volume", params.get("level")))
        device = str(params.get("device_name") or "").strip()
        where = f" on {device}" if device and action.startswith(("play", "resume", "transfer")) else ""
        at = f" at {volume}" if volume and action not in {"set_volume"} else ""
        if action in {"play", "resume"} and not query:
            text = f"{'Resume' if action == 'resume' else 'Play'} {player or 'music'}"
        elif action.startswith("play") and query:
            text = f"Play {query}{on}"
        elif action == "play_liked_songs":
            text = f"Play your liked songs{on}"
        elif action in {"pause", "stop"}:
            text = f"Pause {player or 'playback'}"
        elif action == "next":
            text = f"Skip to the next track{on}"
        elif action == "previous":
            text = f"Go back a track{on}"
        elif action == "set_volume":
            text = f"Set {player or 'the player'} volume to {volume or 'the requested level'}"
        elif action in {"volume_up", "volume_down"}:
            text = f"Turn {player or 'the player'} {'up' if action == 'volume_up' else 'down'}"
        elif action in {"mute", "unmute"}:
            text = f"{action.title()} {player or 'the player'}"
        elif action == "transfer":
            text = f"Move {player or 'playback'} to {device or 'another device'}"
            where = ""
        else:
            text = f"{action.replace('_', ' ').capitalize() or 'Control'} {player or 'media'}".strip()
        return f"{text}{where}{at}"
    if kind == "fan_control":
        control = str(params.get("control_id") or "").lower()
        target = str(params.get("target") or params.get("operation") or action or "").lower()
        if control in {"", "power"} and target in {"on", "off", "turn_on", "turn_off", "stop"}:
            return f"Turn the fan {'on' if target in {'on', 'turn_on'} else 'off'}"
        if control in _FAN_CONTROLS and params.get("target") is not None:
            unit = " hours" if control == "timer" and target != "off" else ""
            return f"Set the fan {_FAN_CONTROLS[control]} to {target}{unit}"
        if target in {"increase", "speed_up", "faster", "high"}:
            return "Speed the fan up"
        if target == "decrease":
            return "Slow the fan down"
        if target in {"cycle", "mode", "change_mode", "switch_mode"}:
            return "Change the fan mode"
        if target == "toggle":
            return f"Toggle the fan {_FAN_CONTROLS.get(control, 'power')}".rstrip()
        return "Control the fan"
    if kind == "system_command":
        return _POWER_WORDS.get(action, "Run a system action")
    if kind == "system_control":
        if action == "audio.set_output":
            return "Switch audio to " + ("headphones" if str(params.get("target")).startswith("head") else "speakers")
        if action == "audio.set_volume":
            return f"Set the PC volume to {_percent(params.get('level', params.get('volume'))) or 'the requested level'}"
        if action == "display.set_brightness":
            return f"Set brightness to {_percent(params.get('level')) or 'the requested level'}"
        return _SYSTEM_CONTROL_WORDS.get(action, action.replace(".", " ").replace("_", " ").capitalize() or "Change a setting")
    if kind == "launch_app":
        return f"Open {_app_name(params.get('name') or params.get('app_name') or params.get('app'))}"
    if kind == "kill_process":
        return f"Close {_app_name(params.get('name'))}"
    if kind == "wake_word_control":
        return {"enable": "Turn the wake word on", "disable": "Turn the wake word off"}.get(action, "Toggle the wake word")
    if kind == "ups_control":
        return {"get_status": "Check the UPS", "confirm_shutdown": "Confirm the UPS shutdown",
                "cancel_shutdown": "Cancel the UPS shutdown"}.get(action, "Control the UPS")
    if kind == "game_booster":
        app = params.get("app") or params.get("name")
        return {"boost": "Boost the PC", "restore": "Undo the boost", "clean_memory": "Free up memory",
                "status": "Check the booster"}.get(action, f"Game Booster: {action.replace('_', ' ')}{f' {app}' if app else ''}")
    if kind == "shell_command":
        return "Run a command"
    if kind == "self_termination":
        return "Quit Aiden"
    if kind == "restart_application":
        return "Restart Aiden"
    if kind == "scheduled_command":
        steps, _error = resolve_steps(params)
        return join_words([step_label(s) for s in steps or []]) or "Run a scheduled action"
    if kind in {"cancel_timer", "update_timer"}:
        return "Cancel a scheduled action" if kind == "cancel_timer" else "Change a scheduled action"
    return kind.replace("_", " ").capitalize() or "Run an action"


def _gerund(verb: str) -> str:
    lower = verb.lower()
    if lower.endswith("ie"):
        word = verb[:-2] + "ying"
    elif lower.endswith("e") and not lower.endswith("ee"):
        word = verb[:-1] + "ing"
    elif lower in _DOUBLE_FINAL:
        word = verb + verb[-1] + "ing"
    else:
        word = verb + "ing"
    return word


def step_progressive(step: Any) -> str:
    """The same description as an ongoing action: "playing Spotify at 100%"."""
    label = step_label(step)
    verb, _, rest = label.partition(" ")
    if verb.endswith(":"):
        return label[:1].lower() + label[1:]
    phrase = f"{_gerund(verb)} {rest}".strip()
    return phrase[:1].lower() + phrase[1:]


def join_words(parts: List[str]) -> str:
    parts = [part for part in parts if part]
    if len(parts) <= 1:
        return "".join(parts)
    return f"{', '.join(parts[:-1])} and {parts[-1]}"


def capitalize(text: str) -> str:
    return text[:1].upper() + text[1:]


def describe_steps(steps: List[Command]) -> List[Dict[str, Any]]:
    """Steps for the dashboard: readable label and the command kind (for an icon)."""
    return [{"label": step_label(step), "type": step.get("type"),
             "action": str((step.get("params") or {}).get("action") or "")} for step in steps]
