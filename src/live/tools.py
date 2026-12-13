"""Tool declarations and execution bridge for Live mode.

Every command type the normal assistant can run is exposed as a Live function
call and executed through the same ``CommandExecutor``. Validation and the
"user really asked for this" guard are the assistant's own helpers.
"""
from __future__ import annotations

import json
import re
import time
import uuid
from datetime import datetime
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from src.utils.logger import get_logger

logger = get_logger(__name__)

POWER_ACTIONS = {"shutdown", "restart", "sleep", "hibernate"}
CONFIRM_TTL_SECONDS = 30.0
_YES_WORDS = {"yes", "yeah", "yep", "yup", "sure", "confirm", "confirmed", "ok", "okay", "affirmative",
              "absolutely", "definitely", "proceed", "go", "ahead", "do", "it", "please", "that", "is", "right"}
_YES_CORE = {"yes", "yeah", "yep", "yup", "sure", "confirm", "confirmed", "ok", "okay", "affirmative", "absolutely",
             "definitely", "proceed", "ahead"}
MAX_CONFIRM_WORDS = 4


def is_clear_yes(text: str) -> bool:
    """Essentially only an affirmative ("yes", "yeah go ahead", "sure do it"). Anything with extra
    words, hedges, or a follow-up request ("yes and what's the weather") is not consent."""
    words = re.findall(r"[a-z']+", (text or "").lower())
    if not words or len(words) > MAX_CONFIRM_WORDS or "?" in (text or ""):
        return False
    return all(w in _YES_WORDS for w in words) and any(w in _YES_CORE for w in words)


_S = {"type": "string"}
_N = {"type": "number"}


def _obj(props: Dict[str, Any], required: Optional[List[str]] = None) -> Dict[str, Any]:
    schema: Dict[str, Any] = {"type": "object", "properties": props}
    if required:
        schema["required"] = required
    return schema


_NESTED_PARAMS = _obj({
    "name": _S, "action": _S, "target": _S, "query": _S, "level": _N, "volume": _N,
    "control_id": _S, "device_name": _S, "command": _S,
})

SYSTEM_CONTROL_ACTIONS = [
    "wifi.turn_on", "wifi.turn_off", "wifi.disconnect_current", "bluetooth.turn_on", "bluetooth.turn_off",
    "system.airplane_mode_on", "system.airplane_mode_off", "power.enable_saving_mode", "power.enable_balanced_mode",
    "display.set_brightness", "display.turn_off_screen", "audio.mute", "audio.unmute", "audio.toggle_mute",
    "audio.set_volume", "audio.volume_up", "audio.volume_down", "audio.set_output",
    "system.battery_status", "system.cpu_usage", "system.memory_usage", "system.gpu_status",
]
MEDIA_ACTIONS = [
    "play", "pause", "stop", "resume", "play_title", "play_movie", "play_series", "next", "previous", "play_pause",
    "seek_forward", "seek_backward", "mute", "unmute", "volume_up", "volume_down", "set_volume", "play_track",
    "play_playlist", "play_liked_songs", "transfer", "get_current_track",
]

# tool name -> (description, schema, executor command type)
_COMMAND_TOOLS: Dict[str, Tuple[str, Dict[str, Any], str]] = {
    "launch_app": ("Open an application on the PC.", _obj({"name": {"type": "string", "description": "Executable or app name, e.g. notepad.exe or Spotify"}}, ["name"]), "launch_app"),
    "kill_process": ("Close/quit a running program. Needs the user's confirmation.", _obj({"name": {"type": "string", "description": "Process name from get_pc_context, e.g. notepad.exe"}}, ["name"]), "kill_process"),
    "system_command": ("Immediate power/session action. Needs confirmation (except lock). Only when the user said it.", _obj({"action": {"type": "string", "enum": ["lock", "shutdown", "restart", "sleep", "hibernate", "empty_recycle_bin"]}}, ["action"]), "system_command"),
    "system_control": ("Wi-Fi, Bluetooth, airplane mode, power plan, brightness, system audio, battery/CPU/GPU telemetry.", _obj({"action": {"type": "string", "enum": SYSTEM_CONTROL_ACTIONS}, "level": {"type": "number", "description": "0-100 for brightness/volume"}, "target": {"type": "string", "enum": ["speaker", "headphone"]}}, ["action"]), "system_control"),
    "media_control": ("Control Spotify, Jellyfin, YouTube or YouTube Music playback and volume.", _obj({"action": {"type": "string", "enum": MEDIA_ACTIONS}, "target": {"type": "string", "enum": ["spotify", "jellyfin", "youtube", "youtube_music"]}, "query": {"type": "string", "description": "Song, artist, playlist, movie or series title (omit for playback controls)"}, "volume": {"type": "number"}, "device_name": {"type": "string"}}, ["action"]), "media_control"),
    "fan_control": ("Control the smart fan. Exact: control_id+target (power on/off, speed 1-3, timer 0.5-7.5/off, mode normal/nature/sleep, osc on/off). Relative: control_id + action toggle/cycle/increase/decrease.", _obj({"control_id": {"type": "string", "enum": ["power", "speed", "timer", "mode", "osc"]}, "target": _S, "action": {"type": "string", "enum": ["toggle", "cycle", "increase", "decrease"]}}), "fan_control"),
    "scheduled_command": ("Run something later. Set duration_seconds and either a nested command, or action (shutdown/restart/sleep/hibernate/lock) for a power timer.", _obj({"duration_seconds": _N, "action": {"type": "string", "enum": ["shutdown", "restart", "sleep", "hibernate", "lock"]}, "command": _obj({"type": {"type": "string", "enum": ["fan_control", "media_control", "launch_app", "kill_process", "system_command", "system_control", "wake_word_control", "ups_control", "shell_command"]}, "params": _NESTED_PARAMS}, ["type", "params"])}, ["duration_seconds"]), "scheduled_command"),
    "cancel_timer": ("Cancel scheduled timers: one by timer_id (from get_active_timers), one action kind (e.g. shutdown or fan_control), or all when empty.", _obj({"timer_id": _S, "action": _S}), "cancel_timer"),
    "update_timer": ("Change when a pending timer runs. Get timer_id from get_active_timers. Use duration_seconds (new time left) or add_seconds (offset, negative = sooner), not both.", _obj({"timer_id": _S, "duration_seconds": _N, "add_seconds": _N}, ["timer_id"]), "update_timer"),
    "wake_word_control": ("Enable/disable the wake word listener.", _obj({"action": {"type": "string", "enum": ["enable", "disable", "toggle"]}}, ["action"]), "wake_word_control"),
    "ups_control": ("UPS battery backup: get_status, confirm_shutdown, cancel_shutdown.", _obj({"action": {"type": "string", "enum": ["get_status", "confirm_shutdown", "cancel_shutdown"]}}, ["action"]), "ups_control"),
    "game_booster": ("Game Booster & App Manager: boost/optimize/speed up the PC (close/super-sleep background apps + high performance power), restore apps back, clean_memory (free up RAM / clear cache; may show one Windows admin prompt), super-sleep or wake a single app, or toggle auto-boost.", _obj({"action": {"type": "string", "enum": ["boost", "restore", "status", "clean_memory", "suspend_app", "resume_app", "close_app", "eco_app", "enable_auto_boost", "disable_auto_boost"]}, "profile": {"type": "string", "description": "Optional profile id or name, e.g. gaming, super_sleep, focus"}, "app": {"type": "string", "description": "App name for single-app suspend_app/resume_app/close_app/eco_app"}}, ["action"]), "game_booster"),
    "shell_command": ("Run a shell command (last resort). Needs confirmation.", _obj({"command": _S}, ["command"]), "shell_command"),
    "self_termination": ("Quit the Aiden application. Needs confirmation.", _obj({}), "self_termination"),
    "restart_application": ("Restart the Aiden application. Needs confirmation.", _obj({}), "restart_application"),
}
_HELPER_TOOLS: Dict[str, Tuple[str, Dict[str, Any]]] = {
    "get_pc_context": ("List installed applications and running processes so you can use exact names.", _obj({})),
    "get_active_timers": ("List scheduled timers and delayed actions.", _obj({})),
    "get_current_time": ("Current local date and time.", _obj({})),
}

_LABELS = {
    "launch_app": "Opening {name}", "kill_process": "Closing {name}", "system_command": "{action}",
    "system_control": "{action}", "media_control": "{action} {target}", "fan_control": "Fan {control_id} {target} {action}",
    "scheduled_command": "Scheduling that", "cancel_timer": "Cancelling timers", "update_timer": "Changing a timer", "wake_word_control": "Wake word {action}",
    "ups_control": "UPS {action}", "game_booster": "Game Booster {action}", "shell_command": "Running a command", "self_termination": "Quitting Aiden",
    "restart_application": "Restarting Aiden", "get_pc_context": "Looking at your PC",
    "get_active_timers": "Checking timers", "get_current_time": "Checking the time",
}


def tool_names() -> List[str]:
    return [*_COMMAND_TOOLS, *_HELPER_TOOLS]


def build_tool_config(supports_async: bool = True) -> List[Dict[str, Any]]:
    """Live ``tools`` list: Google Search grounding + all function declarations."""
    declarations: List[Dict[str, Any]] = []
    entries = [(n, d, s) for n, (d, s, _c) in _COMMAND_TOOLS.items()]
    entries += [(n, d, s) for n, (d, s) in _HELPER_TOOLS.items()]
    for name, description, schema in entries:
        decl: Dict[str, Any] = {"name": name, "description": description, "parameters_json_schema": schema}
        if supports_async:
            decl["behavior"] = "NON_BLOCKING"
        declarations.append(decl)
    return [{"google_search": {}}, {"function_declarations": declarations}]


def describe_call(name: str, args: Dict[str, Any]) -> str:
    """Short human label for the dashboard's activity cards."""
    template = _LABELS.get(name, name.replace("_", " "))
    values = {k: str(v).replace(".exe", "").replace("_", " ").replace(".", " ") for k, v in (args or {}).items() if not isinstance(v, (dict, list))}
    values.setdefault("name", "app")
    for key in ("action", "target", "control_id"):
        values.setdefault(key, "")
    text = " ".join(template.format(**values).split())
    if name in ("launch_app", "kill_process"):
        return text
    return text[:1].upper() + text[1:]


def _assistant_helpers() -> Tuple[Any, Any]:
    """Lazy import of the assistant's validators (importing assistant pulls in audio/wake stacks)."""
    from src.core.assistant import _validated_ai_commands, remove_unrequested_system_commands

    return _validated_ai_commands, remove_unrequested_system_commands


def to_command(name: str, args: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    entry = _COMMAND_TOOLS.get(name)
    if not entry:
        return None
    return normalize_command({"type": entry[2], "params": {k: v for k, v in (args or {}).items() if v is not None}})


SCREEN_ONLY_TYPES = {"kill_process", "shell_command", "self_termination", "restart_application"}
_LEGACY_POWER_ACTIONS = POWER_ACTIONS | {"lock"}


def effective_command(command: Dict[str, Any]) -> Tuple[Dict[str, Any], bool]:
    """The command the executor will actually run, and whether it runs later.

    Mirrors CommandExecutor._handle_scheduled_command: a nested command wins; otherwise the
    top-level action is a legacy power timer.
    """
    if command["type"] != "scheduled_command":
        return command, False
    params = command.get("params") or {}
    nested = params.get("command")
    if isinstance(nested, dict) and nested.get("type"):
        inner, _ = effective_command({"type": str(nested["type"]).lower(), "params": nested.get("params") or {}})
        return inner, True
    action = str(params.get("action", "")).lower()
    if action in _LEGACY_POWER_ACTIONS:
        return {"type": "system_command", "params": {"action": action}}, True
    return command, True


def effective_commands(command: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], bool]:
    """Every command the executor will actually run for this one, and whether it runs later.

    A scheduled request is resolved with the executor's own resolver, so each of its steps
    (including the older compact shapes such as action="shell_command") is gated exactly as
    it will run. If it cannot be resolved the executor rejects it too, and the request itself
    is returned so callers still treat it as unclassified rather than safe.
    """
    if command.get("type") != "scheduled_command":
        return [command], False
    from src.execution.scheduled_steps import resolve_steps

    steps, _error = resolve_steps(command.get("params") or {})
    if steps:
        return steps, True
    return [command], True


def requires_confirmation(command: Dict[str, Any]) -> Optional[str]:
    """Return the exact thing to approve if this command (or any scheduled step) must be confirmed."""
    steps, later = effective_commands(command)
    summaries = [summary for step in steps if (summary := _step_confirmation(step, later))]
    return "; ".join(dict.fromkeys(summaries)) or None


def _step_confirmation(eff: Dict[str, Any], later: bool) -> Optional[str]:
    ctype = eff["type"]
    params = eff.get("params") or {}
    suffix = " later" if later else ""
    action = str(params.get("action", "")).lower()
    if ctype == "scheduled_command":
        # Not resolvable into steps: the executor will reject it, but never call it safe.
        return "run a scheduled action I could not check"
    if ctype == "system_command" and action in POWER_ACTIONS:
        return f"{action} the PC{suffix}"
    if ctype == "system_command" and action in {"empty_recycle_bin", "clear_recycle_bin"}:
        return f"permanently empty the Recycle Bin{suffix}"
    if ctype == "kill_process":
        return f"close {params.get('name', 'that program')}{suffix}"
    if ctype == "shell_command":
        return f"run this command{suffix}: {params.get('command', '')}"
    if ctype == "self_termination":
        return f"quit Aiden{suffix}"
    if ctype == "restart_application":
        return f"restart Aiden{suffix}"
    return None


def needs_screen_confirmation(command: Dict[str, Any]) -> bool:
    """Free-text arguments come from the model (possibly prompt-injected), so a spoken yes is not enough."""
    return any(step["type"] in SCREEN_ONLY_TYPES for step in effective_commands(command)[0])


def validate_scheduled(command: Dict[str, Any]) -> Optional[str]:
    """Reject ambiguous scheduled_command shapes before they can be gated differently from how they run."""
    if command["type"] != "scheduled_command":
        return None
    params = command.get("params") or {}
    has_action, has_nested = bool(params.get("action")), params.get("command") is not None
    if has_action and has_nested:
        return "Use either action or command for a scheduled request, not both."
    if has_action and str(params["action"]).lower() not in _LEGACY_POWER_ACTIONS:
        return "That scheduled action is not supported; use a nested command."
    return None


_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_WHITESPACE_RUN = re.compile(r"\s{12,}")
MAX_FREE_TEXT = 500


def unsafe_text(command: Dict[str, Any]) -> Optional[str]:
    """Free-text fields shown to the user for approval must be fully visible and plain."""
    for eff in effective_commands(command)[0]:
        params = eff.get("params") or {}
        for field in ("command", "name"):
            value = params.get(field)
            if isinstance(value, str) and eff["type"] in {"shell_command", "kill_process"}:
                if len(value) > MAX_FREE_TEXT or _CONTROL_CHARS.search(value) or _WHITESPACE_RUN.search(value):
                    return "That text contains unusual characters or is too long to approve safely."
    return None


# Schemas sent to Gemini are advisory. The executor reaches shells (AppLauncher falls back to
# Popen(shell=True) for unknown names), so every model-controlled value is validated here.
_PLAIN_NAME = re.compile(r"^[A-Za-z0-9_ .+\-]{1,64}$", re.ASCII)
_STEAM_URI = re.compile(r"^steam://run/\d{1,10}$")
_TIMER_ID = re.compile(r"^[0-9a-fA-F\-]{32,36}$")
_TOKEN = re.compile(r"^[A-Za-z0-9_.\-]{1,24}$")
_FAN_TARGETS = {
    "power": {"on", "off"}, "osc": {"on", "off"}, "speed": {"1", "2", "3"},
    "mode": {"normal", "nature", "sleep"},
    "timer": {"off"} | {str(x / 2).rstrip("0").rstrip(".") for x in range(1, 16)},
}
_HIDDEN_CHARS = re.compile("[​-‏‪-‮⁠-⁩﻿]")
_SYSTEM_ACTIONS = {"lock", "shutdown", "restart", "sleep", "hibernate", "empty_recycle_bin"}
_ACTION_ALIASES = {"clear_recycle_bin": "empty_recycle_bin"}
_MEDIA_TARGETS = {"spotify", "jellyfin", "youtube", "youtube_music"}
_NESTED_TYPES = {"fan_control", "media_control", "launch_app", "kill_process", "system_command", "system_control",
                 "wake_word_control", "ups_control", "shell_command"}
ALLOWED_KEYS: Dict[str, set] = {
    "launch_app": {"name"}, "kill_process": {"name"}, "system_command": {"action"},
    "system_control": {"action", "level", "target"},
    "media_control": {"action", "target", "query", "volume", "device_name"},
    "fan_control": {"control_id", "target", "action"},
    "scheduled_command": {"duration_seconds", "action", "command"},
    "cancel_timer": {"action", "timer_id"}, "update_timer": {"timer_id", "duration_seconds", "add_seconds"}, "wake_word_control": {"action"}, "ups_control": {"action"},
    "shell_command": {"command"}, "self_termination": set(), "restart_application": set(),
}


def normalize_command(command: Dict[str, Any]) -> Dict[str, Any]:
    """Map executor aliases to the canonical action *before* gating (e.g. clear_recycle_bin)."""
    params = dict(command.get("params") or {})
    if command["type"] == "system_command":
        action = str(params.get("action", "")).strip().lower()
        params["action"] = _ACTION_ALIASES.get(action, action)
    elif command["type"] == "scheduled_command" and isinstance(params.get("command"), dict):
        nested = params["command"]
        params["command"] = normalize_command({"type": str(nested.get("type", "")).lower(),
                                               "params": nested.get("params") or {}})
    return {"type": command["type"], "params": params}


def _plain_text(value: Any, limit: int) -> bool:
    return (isinstance(value, str) and 0 < len(value) <= limit and not _CONTROL_CHARS.search(value)
            and not _HIDDEN_CHARS.search(value) and not _WHITESPACE_RUN.search(value))


def _timer_id(value: Any) -> bool:
    return isinstance(value, str) and bool(_TIMER_ID.match(value))


def _number(value: Any, low: float, high: float) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and low <= value <= high


def check_command(command: Dict[str, Any], nested: bool = False) -> Optional[str]:
    """Return a reason to reject, or None when every parameter is plain and expected."""
    ctype = command["type"]
    params = command.get("params") or {}
    if ctype not in ALLOWED_KEYS or (nested and ctype not in _NESTED_TYPES):
        return "That action is not supported."
    extra = set(params) - ALLOWED_KEYS[ctype]
    if extra:
        return f"Unexpected parameter: {sorted(extra)[0]}."
    bad = "That value has unusual characters or is not in the expected format."
    action = params.get("action")
    if ctype == "launch_app":
        name = params.get("name")
        if not (isinstance(name, str) and (_PLAIN_NAME.match(name) or _STEAM_URI.match(name))) or _HIDDEN_CHARS.search(name):
            return "App names must be plain names (letters, digits, spaces, dots). Use the name from get_pc_context."
        problem = launch_name_problem(name)
        if problem:
            return problem
    elif ctype == "kill_process":
        if not _plain_text(params.get("name"), 120):
            return bad
    elif ctype == "system_command":
        if action not in _SYSTEM_ACTIONS:
            return "Unsupported system action."
    elif ctype == "system_control":
        if action not in SYSTEM_CONTROL_ACTIONS:
            return "Unsupported system control action."
        if "level" in params and not _number(params["level"], 0, 100):
            return "Level must be a number from 0 to 100."
        if "target" in params and params["target"] not in {"speaker", "headphone"}:
            return "Unsupported audio target."
    elif ctype == "media_control":
        if action not in MEDIA_ACTIONS:
            return "Unsupported media action."
        if "target" in params and params["target"] not in _MEDIA_TARGETS:
            return "Unsupported media target."
        if "volume" in params and not _number(params["volume"], 0, 100):
            return "Volume must be a number from 0 to 100."
        for field, limit in (("query", 200), ("device_name", 80)):
            if field in params and not _plain_text(params[field], limit):
                return bad
    elif ctype == "fan_control":
        control = params.get("control_id")
        if "control_id" in params and control not in _FAN_TARGETS:
            return "Unsupported fan control."
        if "target" in params:
            value = params["target"]
            if isinstance(value, float) and value.is_integer():
                value = int(value)
            if control is None or not isinstance(value, (str, int, float)) or isinstance(value, bool) \
                    or str(value).lower() not in _FAN_TARGETS[control]:
                return "Unsupported fan setting."
        if "action" in params and action not in {"toggle", "cycle", "increase", "decrease"}:
            return "Unsupported fan action."
    elif ctype == "cancel_timer":
        if "action" in params and not (isinstance(action, str) and _TOKEN.match(action)):
            return bad
        if "timer_id" in params and not _timer_id(params["timer_id"]):
            return bad
    elif ctype == "update_timer":
        if not _timer_id(params.get("timer_id")):
            return bad
        keys = [key for key in ("duration_seconds", "add_seconds") if key in params]
        if len(keys) != 1:
            return "Use either duration_seconds or add_seconds."
        low = 1 if keys[0] == "duration_seconds" else -31_536_000
        if not _number(params[keys[0]], low, 31_536_000):
            return "That timer change is out of range."
    elif ctype == "wake_word_control":
        if action not in {"enable", "disable", "toggle"}:
            return "Unsupported wake word action."
    elif ctype == "ups_control":
        if action not in {"get_status", "confirm_shutdown", "cancel_shutdown"}:
            return "Unsupported UPS action."
    elif ctype == "shell_command":
        if not _plain_text(params.get("command"), MAX_FREE_TEXT):
            return "That command contains unusual characters or is too long to approve safely."
    elif ctype == "scheduled_command":
        if not _number(params.get("duration_seconds"), 1, 31_536_000):
            return "Duration must be a positive number of seconds."
        inner = params.get("command")
        if inner is not None:
            if nested or not isinstance(inner, dict) or not isinstance(inner.get("type"), str):
                return "Scheduled commands need one plain nested command."
            if not isinstance(inner.get("params", {}), dict):
                return bad
            return check_command({"type": inner["type"].lower(), "params": inner.get("params") or {}}, nested=True)
    return None


# AppLauncher falls back to Popen(name, shell=True) for names it cannot find, so a raw model string
# ("shutdown -s -t 0") would run. Resolution happens here, and the canonical name is what is executed.
_BINARY_DENYLIST = {
    "shutdown", "powershell", "pwsh", "cmd", "wsl", "bash", "sh", "wscript", "cscript", "mshta", "rundll32",
    "regsvr32", "msiexec", "certutil", "bitsadmin", "reg", "regedit", "net", "sc", "schtasks", "taskkill",
    "wmic", "bcdedit", "vssadmin", "diskpart", "cipher", "del", "erase", "rd", "rmdir", "format", "takeown",
    "icacls", "attrib", "start", "runas", "curl", "wget", "ssh", "telnet", "python", "node",
}
_FUZZY_CUTOFF = 0.7


def launch_name_problem(name: str) -> Optional[str]:
    """Static checks for a launch_app name (before any resolution)."""
    if _STEAM_URI.match(name):
        return None
    tokens = name.split()
    if not tokens or any(t.startswith(("-", "/")) for t in tokens):
        return "App names cannot contain options or arguments."
    first = tokens[0].lower()
    if first.endswith(".exe"):
        first = first[:-4]
    if first in _BINARY_DENYLIST or name.lower().removesuffix(".exe") in _BINARY_DENYLIST:
        return "That is a system tool, not an app Live can open."
    return None


async def default_app_resolver(name: str) -> Optional[str]:
    """Resolve a spoken app name with the same sources the normal assistant uses."""
    if _STEAM_URI.match(name):
        return name
    lowered = name.lower().strip()
    from src.execution.app_launcher import get_app_launcher

    aliases = get_app_launcher().app_aliases
    if lowered in aliases:
        return lowered
    from difflib import get_close_matches

    from src.utils.system_context import get_system_context

    apps = await get_system_context().get_installed_apps()
    if lowered in apps:
        return lowered
    matches = get_close_matches(lowered, list(apps.keys()), n=1, cutoff=_FUZZY_CUTOFF)
    return matches[0] if matches else None


def _command_key(command: Dict[str, Any]) -> str:
    """Canonical identity of the exact command: a yes only approves these exact arguments."""
    return json.dumps(command, sort_keys=True, default=str)


class _Pending:
    def __init__(self, request_id: str, command: Dict[str, Any], summary: str, mark: int) -> None:
        self.id = request_id
        self.command = command
        self.summary = summary
        self.created = time.monotonic()
        self.mark = mark  # number of finalized user turns when the question was raised

    def expired(self) -> bool:
        return time.monotonic() - self.created > CONFIRM_TTL_SECONDS


class ToolBridge:
    """Runs Live function calls through the shared command executor."""

    def __init__(
        self,
        notify: Callable[[Dict[str, Any]], Awaitable[None]],
        executor_factory: Optional[Callable[[], Any]] = None,
        helpers: Optional[Callable[[], Tuple[Any, Any]]] = None,
        app_resolver: Optional[Callable[[str], Awaitable[Optional[str]]]] = None,
    ) -> None:
        self._app_resolver = app_resolver or default_app_resolver
        self.notify = notify
        self._executor_factory = executor_factory or self._default_executor
        self._helpers = helpers or _assistant_helpers
        self.user_turns: List[str] = []
        self._partial_user = ""
        self._pending: Dict[str, _Pending] = {}
        self._seen_calls: Dict[str, Dict[str, Any]] = {}
        self._voice_approved: Optional[str] = None

    @staticmethod
    def _default_executor() -> Any:
        from src.execution.command_executor import get_command_executor

        return get_command_executor()

    # -- transcript feed (input transcription of what the user said) -------
    def add_user_text(self, text: str) -> None:
        if text:
            self._partial_user += text

    def end_user_turn(self) -> None:
        if self._partial_user.strip():
            self.user_turns.append(self._partial_user.strip())
        self._partial_user = ""

    def recent_user_text(self, turns: int = 2) -> str:
        parts = self.user_turns[-turns:]
        if self._partial_user.strip():
            parts = [*parts, self._partial_user.strip()]
        return " ".join(parts)

    # -- main entry ---------------------------------------------------------
    async def handle(self, call_id: str, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        """Execute one function call and return the dict sent back to the model."""
        if call_id and call_id in self._seen_calls:
            return self._seen_calls[call_id]
        args = dict(args or {})
        label = describe_call(name, args)
        await self.notify({"type": "tool", "id": call_id, "name": name, "label": label, "status": "running"})
        try:
            result = await self._dispatch(name, args)
        except Exception as exc:  # never let a tool error kill the session
            logger.error("Live tool %s failed: %s", name, exc, exc_info=True)
            result = {"success": False, "error": "That action failed unexpectedly."}
        status = "needs_confirmation" if result.get("needs_confirmation") else ("done" if result.get("success") else "failed")
        await self.notify({"type": "tool", "id": call_id, "name": name, "label": label, "status": status,
                           "detail": result.get("error") or result.get("message")})
        if call_id:
            self._seen_calls[call_id] = result
        return result

    async def _dispatch(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        if name == "get_current_time":
            return {"success": True, "now": datetime.now().astimezone().strftime("%A, %d %B %Y, %I:%M %p %Z")}
        if name == "get_pc_context":
            from src.utils.system_context import get_system_context

            context = await get_system_context().get_ai_context()
            return {"success": True, "installed_apps": context.get("installed_apps"),
                    "running_processes": context.get("running_processes")}
        if name == "get_active_timers":
            from src.execution.timer_scheduler import get_timer_scheduler

            scheduler = await get_timer_scheduler()
            return {"success": True, "timers": await scheduler.get_active_timers()}

        command = to_command(name, args)
        if command is None:
            return {"success": False, "error": f"Unknown tool {name}"}
        validate, unrequested_filter = self._helpers()
        if not validate([command]):
            return {"success": False, "error": "That request was missing a detail. Ask the user for it."}
        problem = validate_scheduled(command) or check_command(command) or unsafe_text(command)
        if problem:
            return {"success": False, "error": problem}
        command, missing = await self._resolve_launches(command)
        if missing:
            return {"success": False, "error": "App not found on this PC. Use get_pc_context for exact names, or ask which app they mean."}

        # 1) The user must actually have said it (shared assistant guard).
        allowed, blocked = unrequested_filter(self.recent_user_text(), [command])
        if blocked or not allowed:
            return {"success": False, "error": "The user did not ask for that, so it was not done. Do not retry unless they ask."}

        # 2) Dangerous actions also need an explicit yes.
        summary = requires_confirmation(command)
        if summary:
            gate = self._confirmation_gate(command, summary)
            if gate is not None:
                result, event = gate
                if event.get("type") != "noop":
                    await self.notify(event)
                return result
            if self._voice_approved:
                approved_id, self._voice_approved = self._voice_approved, None
                await self.notify({"type": "confirm_result", "id": approved_id, "approved": True, "summary": summary})
        return await self._execute(command)

    async def _resolve_launches(self, command: Dict[str, Any]) -> Tuple[Dict[str, Any], bool]:
        """Replace a launch_app name (also one nested in scheduled_command) with its resolved canonical name.
        Returns (command, missing). Unresolved names never reach the executor."""
        params = command.get("params") or {}
        if command["type"] == "launch_app":
            resolved = await self._app_resolver(params["name"])
            if not resolved:
                return command, True
            return {"type": "launch_app", "params": {"name": resolved}}, False
        inner = params.get("command") if command["type"] == "scheduled_command" else None
        if isinstance(inner, dict) and inner.get("type") == "launch_app":
            resolved = await self._app_resolver((inner.get("params") or {}).get("name", ""))
            if not resolved:
                return command, True
            new_inner = {"type": "launch_app", "params": {"name": resolved}}
            return {"type": command["type"], "params": {**params, "command": new_inner}}, False
        return command, False

    def _confirmation_gate(self, command: Dict[str, Any], summary: str) -> Optional[Tuple[Dict[str, Any], Dict[str, Any]]]:
        """None = confirmed, proceed. Otherwise (tool result, ui event)."""
        key = _command_key(command)
        screen_only = needs_screen_confirmation(command)
        pending = self._pending.get(key)
        if pending and not pending.expired():
            if screen_only:
                return {"success": False, "needs_confirmation": True,
                        "message": "This needs the user to press Confirm on their screen. A spoken yes is not enough. Do not call again."}, {"type": "noop"}
            answer = " ".join(self.user_turns[pending.mark:] + ([self._partial_user] if self._partial_user else []))
            latest = self._partial_user.strip() or (self.user_turns[-1] if len(self.user_turns) > pending.mark else "")
            if latest and is_clear_yes(latest):
                self._pending.pop(key, None)
                self._voice_approved = pending.id
                return None
            if answer:
                return {"success": False, "needs_confirmation": True,
                        "message": "The user has not said yes. Do not do it."}, {"type": "noop"}
        request_id = uuid.uuid4().hex[:8]
        self._pending[key] = _Pending(request_id, command, summary, len(self.user_turns))
        if screen_only:
            message = (f"Not done yet. The user must press Confirm on their screen to {summary}. "
                       "Tell them briefly to check the screen; a spoken yes will not work. Do not call this tool again.")
        else:
            message = f"Not done yet. Ask the user a short yes/no question: should I {summary}? Only call this tool again after they say yes."
        result = {"success": False, "needs_confirmation": True, "message": message}
        return result, {"type": "confirm_request", "id": request_id, "summary": summary, "ttl": CONFIRM_TTL_SECONDS,
                        "screen_only": screen_only}

    async def resolve_confirmation(self, request_id: str, approved: bool) -> Optional[Dict[str, Any]]:
        """UI Confirm/Cancel button. Returns an outcome the session reports to the model."""
        for key, pending in list(self._pending.items()):
            if pending.id != request_id:
                continue
            self._pending.pop(key, None)
            if pending.expired():
                return {"approved": False, "summary": pending.summary, "message": "The confirmation expired."}
            if not approved:
                return {"approved": False, "summary": pending.summary, "message": "The user cancelled."}
            return {"approved": True, "summary": pending.summary, "result": await self._execute(pending.command)}
        return None

    async def _execute(self, command: Dict[str, Any]) -> Dict[str, Any]:
        outcome = await self._executor_factory().execute(command, conversation_id="live")
        data = outcome.get("response_data")
        result: Dict[str, Any] = {"success": bool(outcome.get("success"))}
        if data not in (None, "", {}):
            result["data"] = data if isinstance(data, (str, int, float, bool, dict, list)) else str(data)
        if outcome.get("error"):
            result["error"] = str(outcome["error"])
        elif not result["success"]:
            result["error"] = "It did not work."
        return result
