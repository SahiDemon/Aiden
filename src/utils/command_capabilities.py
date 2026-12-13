"""Shared supported typed actions, checked before planning and execution."""
from typing import Any


VOLUME_ACTIONS = {"volume_up", "volume_down", "set_volume", "mute", "unmute"}
PLAYBACK_ACTIONS = {"play", "pause", "stop", "resume", "next", "previous"}
MEDIA_ACTIONS = {
    "spotify": PLAYBACK_ACTIONS | VOLUME_ACTIONS | {
        "play_track", "play_playlist", "play_liked_songs", "transfer",
        "get_current_track", "identify", "what_song",
    },
    "jellyfin": PLAYBACK_ACTIONS | VOLUME_ACTIONS | {
        "play_title", "play_movie", "play_series", "play_track",
    },
    "youtube": PLAYBACK_ACTIONS | VOLUME_ACTIONS | {
        "play_pause", "seek_forward", "seek_backward", "play_track", "play_playlist",
    },
}
MEDIA_ACTIONS["youtube_music"] = MEDIA_ACTIONS["youtube"]
ACTION_SETS = {
    "system_command": {"lock", "shutdown", "restart", "sleep", "hibernate", "empty_recycle_bin", "clear_recycle_bin"},
    "system_control": {
        "wifi.turn_on", "wifi.turn_off", "wifi.disconnect_current",
        "bluetooth.turn_on", "bluetooth.turn_off",
        "system.airplane_mode_on", "system.airplane_mode_off",
        "power.enable_saving_mode", "power.enable_balanced_mode",
        "display.set_brightness", "display.turn_off_screen",
        "audio.mute", "audio.unmute", "audio.toggle_mute", "audio.volume_up",
        "audio.volume_down", "audio.set_volume", "audio.set_output",
        "system.battery_status", "system.cpu_usage", "system.memory_usage", "system.gpu_status",
    },
    "wake_word_control": {"enable", "disable", "toggle"},
    "ups_control": {
        "confirm_shutdown", "yes", "shutdown", "proceed",
        "cancel_shutdown", "no", "cancel", "abort", "get_status", "status",
    },
    "game_booster": {
        "boost", "restore", "status", "clean_memory", "suspend_app", "resume_app",
        "close_app", "eco_app", "enable_auto_boost", "disable_auto_boost",
    },
}
COMMAND_TYPES = set(ACTION_SETS) | {
    "launch_app", "kill_process", "media_control", "fan_control", "shell_command",
    "scheduled_command", "cancel_timer", "update_timer", "self_termination", "restart_application",
}


def normalize_media_action(action: str) -> str:
    action = action.lower()
    if action.startswith("audio.") and action[6:] in VOLUME_ACTIONS:
        return action[6:]
    return action


def command_action_error(command: Any) -> str | None:
    """Return evidence for plan repair; never run a device or network operation."""
    if not isinstance(command, dict) or not isinstance(command.get("params", {}), dict):
        return "Expected a command object with a parameter object."
    kind = command.get("type")
    if not isinstance(kind, str) or kind not in COMMAND_TYPES:
        return f"Unknown command type {kind!r}. Supported types: {', '.join(sorted(COMMAND_TYPES))}."
    params = command.get("params", {})
    action = params.get("action")
    allowed = ACTION_SETS.get(kind)
    if kind == "media_control":
        target = params.get("target")
        if target is not None and (not isinstance(target, str) or target not in MEDIA_ACTIONS):
            return f"Unknown media target {target!r}. Supported targets: {', '.join(MEDIA_ACTIONS)}."
        allowed = MEDIA_ACTIONS[target] if target else set().union(*MEDIA_ACTIONS.values())
        action = normalize_media_action(action) if isinstance(action, str) else action
    if allowed is not None and (not isinstance(action, str) or action not in allowed):
        return f"Unsupported {kind} action {action!r} for target {params.get('target')!r}. Supported actions: {', '.join(sorted(allowed))}."
    if kind == "fan_control":
        control = params.get("control_id")
        if control is not None and (not isinstance(control, str) or control not in {"power", "speed", "mode", "osc", "timer"}):
            return f"Unknown fan control {control!r}. Supported controls: power, speed, mode, osc, timer."
        operation = params.get("operation") or action
        allowed_operations = {"toggle", "cycle", "increase", "decrease"} if control else {
            "on", "off", "turn_on", "turn_off", "stop", "toggle",
            "change_mode", "mode", "switch_mode", "increase", "speed_up", "faster", "high",
        }
        if operation is not None and (not isinstance(operation, str) or operation not in allowed_operations):
            return f"Unsupported fan action {operation!r}. Supported actions: {', '.join(sorted(allowed_operations))}."
    if kind == "scheduled_command" and (params.get("command") is not None or params.get("commands") is not None):
        steps = params.get("commands")
        if steps is not None:
            if params.get("command") is not None:
                return "Use either command or commands for a scheduled request, not both."
            if not isinstance(steps, list) or not steps:
                return "commands must be a non-empty list of commands."
        else:
            steps = [params["command"]]
        for nested in steps:
            if isinstance(nested, dict) and nested.get("type") in {
                "scheduled_command", "cancel_timer", "update_timer", "self_termination", "restart_application",
            }:
                return "That command type cannot be scheduled."
            error = command_action_error(nested)
            if error:
                return error
    return None


def plan_action_errors(commands: Any) -> list[str]:
    if not isinstance(commands, list):
        return ["commands must be a list."]
    return [f"Command {index + 1}: {error}" for index, command in enumerate(commands)
            if (error := command_action_error(command))]
