"""Pure helper functions for the assistant: intent repair, command validation and reply shaping.

Split out of ``assistant.py`` so the orchestrator class stays readable. Nothing here holds state;
``src.core.assistant`` re-exports every name so existing imports keep working.
"""
from difflib import SequenceMatcher
import re
from typing import Optional, List, Dict, Any, Tuple

from src.execution.command_order import SHORT_POWER_DELAY_SECONDS
from src.utils.command_capabilities import command_action_error, normalize_media_action, plan_action_errors
from src.speech.expression import infer_mood
from src.utils.logger import get_logger

logger = get_logger(__name__)


def _normalize_intent_text(text: str) -> str:
    normalized = re.sub(r"[^a-z0-9\s]", " ", (text or "").lower())
    return " ".join(normalized.split())


def _repair_contextual_media_request(user_text: str, commands: List[dict]) -> List[dict]:
    """A standalone playback request must not inherit an invented app target."""
    text = _normalize_intent_text(user_text)
    text = re.sub(r"^(?:(?:can|could|would) you )?(?:please )?", "", text)
    text = re.sub(r" please$", "", text)
    match = re.fullmatch(
        r"(pause|stop|resume|play|next|previous|mute|unmute)(?: (?:it|this|that|the playback|playback|the music|music|song|track|video|episode|the song|the video))?",
        text,
    )
    action = None
    volume = None
    if match:
        action = {"stop": "pause", "play": "resume"}.get(match[1], match[1])
    elif re.fullmatch(r"(?:volume up|(?:increase|raise|turn up) (?:the )?volume|turn (?:the )?volume up)", text):
        action = "volume_up"
    elif re.fullmatch(r"(?:volume down|(?:decrease|lower|reduce|turn down) (?:the )?volume|turn (?:the )?volume down)", text):
        action = "volume_down"
    else:
        level = re.fullmatch(r"(?:set |turn )?(?:the )?volume(?: to)? (\d{1,3})(?: percent)?", text)
        if level:
            action, volume = "set_volume", max(0, min(100, int(level[1])))
    if action is None:
        return commands
    params = {"action": action}
    if volume is not None:
        params["volume"] = volume
    return [{"type": "media_control", "params": params}]


def _repair_youtube_search_request(user_text: str, commands: List[dict]) -> List[dict]:
    """Recover a dropped search phrase in one explicit YouTube playback request."""
    match = re.fullmatch(
        r"\s*(?:(?:can|could|would) you\s+)?(?:please\s+)?play\s+(.+?)\s+(?:on|using)\s+"
        r"(youtube\s+music|youtube)\s*(?:please)?[.!?]*\s*",
        user_text, re.IGNORECASE,
    )
    if not match or len(commands) > 1:
        return commands
    query = re.sub(r"^(?:some|a|the)\s+", "", match[1].strip(), flags=re.IGNORECASE)
    if not query or query.lower() in {"it", "this", "that", "music", "playback"}:
        return commands
    if re.search(r"\b(?:and then|then|and (?:open|close|play|pause|turn|set))\b", query, re.IGNORECASE):
        return commands
    target = "youtube_music" if "music" in match[2].lower() else "youtube"
    if commands and commands[0].get("type") == "media_control":
        params = commands[0].get("params") or {}
        if params.get("target") == target and params.get("query") and params.get("action") in {"play_track", "play_playlist"}:
            return commands
    playlist = bool(re.search(r"\bplaylist\b", query, re.IGNORECASE))
    return [{"type": "media_control", "params": {
        "action": "play_playlist" if playlist else "play_track", "target": target, "query": query,
    }}]


def _keep_spotify_correction_as_one_action(user_text: str, commands: List[dict]) -> Tuple[List[dict], Optional[str]]:
    """A spoken correction replaces the earlier Spotify action in this utterance."""
    normalized = _normalize_intent_text(user_text)
    if "spotify" not in normalized:
        return commands, None
    corrections = re.split(r"\b(?:i mean|actually|rather)\b", normalized)
    if len(corrections) < 2:
        return commands, None
    final_request = corrections[-1].strip()
    media_reference = re.search(r"\b(?:spotify|playback|music|it)\b", final_request)
    if not media_reference and not re.fullmatch(r"(?:please )?(?:pause|stop|resume|play)", final_request):
        return commands, None
    if re.search(r"\b(?:not|dont|don t|never)\b", final_request):
        return commands, None
    # 'post the playback' is a common phonetic transcription of 'pause the
    # playback'. Limit that repair to this explicit playback correction.
    if re.search(r"\b(?:pause|stop)\b", final_request) or re.search(r"\bpost (?:the )?playback\b", final_request):
        action, response = "pause", "Spotify paused."
    elif re.search(r"\bresume\b", final_request) or re.fullmatch(r"(?:please )?play(?: (?:the )?(?:playback|music|spotify|it))?", final_request):
        action, response = "play", "Spotify playback resumed."
    else:
        return commands, None
    retained = [command for command in commands if not (
        command.get("type") == "media_control"
        and command.get("params", {}).get("target") == "spotify"
    )]
    retained.append({"type": "media_control", "params": {"action": action, "target": "spotify"}})
    return retained, response


_SYSTEM_ACTION_TERMS = {
    "lock": ("lock",),
    "shutdown": ("shutdown", "shut down", "turn off the computer", "turn off computer", "turn off the pc"),
    "restart": ("restart", "reboot"),
    "sleep": ("sleep", "put the computer to sleep", "put computer to sleep", "put the pc to sleep"),
    "hibernate": ("hibernate",),
}

_AIDEN_EXIT_TERMS = (
    "exit aiden", "quit aiden", "close aiden", "stop aiden", "kill aiden",
    "kill python", "terminate yourself", "shut down aiden", "shutdown aiden",
)
_AIDEN_RESTART_TERMS = (
    "restart yourself", "restart aiden", "reboot aiden", "restart the assistant",
)


def is_explicit_system_action_requested(user_text: str, action: str) -> bool:
    """Require an explicit power-action phrase before executing it.

    This is a final guard against a model inventing a lock, shutdown, restart,
    sleep, or hibernate action while answering an unrelated request.
    """
    normalized = _normalize_intent_text(user_text)
    return any(term in normalized for term in _SYSTEM_ACTION_TERMS.get(action.lower(), ()))


def remove_unrequested_system_commands(user_text: str, commands: List[Dict[str, Any]]) -> tuple[List[Dict[str, Any]], List[str]]:
    """Remove system power actions that were not explicitly said by the user."""
    allowed: List[Dict[str, Any]] = []
    blocked_actions: List[str] = []
    normalized_request = _normalize_intent_text(user_text)

    for command in commands:
        command_type = (command.get("type") or "").lower()
        params = command.get("params") or {}
        action = ""

        if command_type == "system_command":
            action = str(params.get("action") or "").lower()
        elif command_type == "scheduled_command" and isinstance(params.get("commands"), list):
            # Several steps: drop only the power steps the user never said, keep the rest.
            kept = []
            for step in params["commands"]:
                step_params = step.get("params") if isinstance(step, dict) and isinstance(step.get("params"), dict) else {}
                step_type = str(step.get("type") or "").lower() if isinstance(step, dict) else ""
                step_action = str(step_params.get("action") or "").lower() if step_type == "system_command" else ""
                if step_type == "self_termination":
                    step_action = "exit Aiden"
                elif step_type == "restart_application":
                    step_action = "restart Aiden"
                if step_action in _SYSTEM_ACTION_TERMS and not is_explicit_system_action_requested(user_text, step_action):
                    logger.error("Blocked unrequested scheduled system action '%s' for: %s", step_action, user_text)
                    blocked_actions.append(step_action)
                    continue
                kept.append(step)
            if not kept:
                continue
            if len(kept) != len(params["commands"]):
                command = {**command, "params": {**params, "commands": kept}}
        elif command_type == "scheduled_command":
            action = str(params.get("action") or "").lower()
            nested_command = params.get("command")
            if isinstance(nested_command, dict) and (nested_command.get("type") or "").lower() == "system_command":
                action = str((nested_command.get("params") or {}).get("action") or "").lower()
        elif command_type == "self_termination":
            action = "exit Aiden"
        elif command_type == "restart_application":
            action = "restart Aiden"

        unrequested_power = action in _SYSTEM_ACTION_TERMS and not is_explicit_system_action_requested(user_text, action)
        unrequested_exit = action == "exit Aiden" and not any(term in normalized_request for term in _AIDEN_EXIT_TERMS)
        unrequested_restart = action == "restart Aiden" and not any(term in normalized_request for term in _AIDEN_RESTART_TERMS)
        if unrequested_power or unrequested_exit or unrequested_restart:
            logger.error("Blocked unrequested system action '%s' for: %s", action, user_text)
            blocked_actions.append(action)
            continue

        allowed.append(command)

    return allowed, blocked_actions


def infer_delayed_close_command(user_text: str) -> Optional[Dict[str, Any]]:
    """Read one clear delayed close request, including a spoken time correction."""
    normalized = _normalize_intent_text(user_text)
    match = re.search(
        r"\b(?:close|quit|exit|stop)\s+(?:the\s+)?(?P<target>[a-z0-9 ._-]+?)\s+(?:in|after)\s+(?P<amount>\d+|one|a|an)\s*(?P<unit>second|seconds|minute|minutes|hour|hours)\b",
        normalized,
    )
    if not match:
        return None

    remainder = normalized[match.end():]
    if re.search(r"\b(?:and|then)\s+(?:turn|open|close|quit|exit|stop|play|pause|lock|shut|restart)\b", remainder):
        return None

    target = match.group("target").strip()
    if (
        not target
        or target in {"it", "this", "that", "app", "application"}
        or re.search(r"\b(?:and|then|now)\b", target)
    ):
        return None

    # Speech often includes a self-correction: "after five minutes, no,
    # one minute." Use the last affirmative time, never a negated time.
    duration_matches = list(re.finditer(
        r"\b(?P<amount>\d+|one|a|an)\s*(?P<unit>second|seconds|minute|minutes|hour|hours)\b",
        normalized[match.start("amount"):],
    ))
    corrected_duration = duration_matches[0]
    for candidate in duration_matches[1:]:
        preceding = normalized[match.start("amount"):][max(0, candidate.start() - 12):candidate.start()].strip()
        if not re.search(r"\bnot\s*$", preceding):
            corrected_duration = candidate

    amount_text = corrected_duration.group("amount")
    amount = 1 if amount_text in {"one", "a", "an"} else int(amount_text)
    unit = corrected_duration.group("unit")
    multiplier = 3600 if unit.startswith("hour") else 60 if unit.startswith("minute") else 1
    duration_seconds = amount * multiplier

    return {
        "type": "scheduled_command",
        "params": {
            "duration_seconds": duration_seconds,
            "command": {"type": "kill_process", "params": {"name": target}},
        },
    }


def _keep_delayed_close_as_one_action(
    user_text: str, commands: List[Dict[str, Any]]
) -> tuple[List[Dict[str, Any]], Optional[str]]:
    """Keep one clearly spoken delayed close as one scheduled action."""
    delayed = infer_delayed_close_command(user_text)
    if not delayed:
        return commands, None

    target = delayed["params"]["command"]["params"]["name"]
    return [delayed], _delayed_close_reply(target, delayed["params"]["duration_seconds"])


def _delayed_close_reply(target: str, delay_seconds: int) -> str:
    target = target.removesuffix(".exe")
    if delay_seconds % 3600 == 0:
        value, unit = delay_seconds // 3600, "hour"
    elif delay_seconds % 60 == 0:
        value, unit = delay_seconds // 60, "minute"
    else:
        value, unit = delay_seconds, "second"
    return f"I'll close {target.title()} in {value} {unit}{'' if value == 1 else 's'}."


def _is_jellyfin_provider_name(name: str) -> bool:
    """Allow a minor speech-to-text spelling error in an explicit provider."""
    return SequenceMatcher(None, name.casefold(), "jellyfin").ratio() >= 0.85


def _has_explicit_jellyfin_provider(user_text: str) -> bool:
    match = re.search(r"\bon\s+([\w-]+)[?!.,]*\s*$", user_text, flags=re.IGNORECASE)
    return bool(match and _is_jellyfin_provider_name(match.group(1)))


def _is_capability_refusal(response_text: str) -> bool:
    """Identify an AI claim that it cannot perform an action before trying it."""
    return bool(re.search(
        r"\b(?:can'?t|cannot|unable|not able|don'?t have|do not have)\b",
        response_text or "",
        flags=re.IGNORECASE,
    ))


# Words that ask for something, and what in a plan would carry it out.
_REQUEST_CUES = (
    ("open/launch", r"\b(open|launch)\b",
     lambda c, a: c in {"launch_app", "shell_command"} or "open" in a or a.startswith("play")),
    ("play", r"\bplay\b", lambda c, a: a.startswith("play") or a == "resume"),
    ("volume", r"\bvolume\b", lambda c, a: "volume" in a or "mute" in a),
    ("shutdown/restart/sleep/lock", r"\b(shut ?down|restart|reboot|hibernate|sleep|lock)\b",
     lambda c, a: a in {"shutdown", "restart", "sleep", "hibernate", "lock"} or c == "cancel_timer"
     or c == "update_timer" or c == "ups_control"),
    ("fan", r"\bfan\b", lambda c, a: c == "fan_control"),
)


def missing_requested_actions(user_text: str, commands: List[Dict[str, Any]]) -> List[str]:
    """Things the user asked for that no command in the plan would do.

    Only checked for plans that already act, so a plain question is left alone.
    """
    if not commands:
        return []
    planned = []
    for command in commands:
        if not isinstance(command, dict):
            continue
        params = command.get("params") if isinstance(command.get("params"), dict) else {}
        planned.append((str(command.get("type") or ""), str(params.get("action") or "").lower()))
        for inner in _scheduled_steps_of(params):
            inner_params = inner.get("params") if isinstance(inner.get("params"), dict) else {}
            planned.append((str(inner.get("type") or ""), str(inner_params.get("action") or "").lower()))
    text = str(user_text or "").lower()
    return [name for name, cue, carried_out in _REQUEST_CUES
            if re.search(cue, text) and not any(carried_out(c, a) for c, a in planned)]


def _needs_action_repair(user_text: str, ai_response: Dict[str, Any]) -> bool:
    """Retry contradictory AI plans without silently discarding their commands."""
    commands = ai_response.get("commands") or []
    response = str(ai_response.get("response") or "")
    return bool(
        plan_action_errors(commands)
        or missing_requested_actions(user_text, commands)
        or (commands and (ai_response.get("expecting_followup") or _is_capability_refusal(response)))
        or (
            not commands
            and ai_response.get("intent") in {"command", "multi_command", "system_command"}
            and not ai_response.get("expecting_followup")
        )
        or (
            ai_response.get("intent") in {"command", "multi_command", "system_command"}
            and _is_capability_refusal(response)
        )
        or (
            _is_capability_refusal(response)
            and (
                _has_explicit_jellyfin_provider(user_text)
                or any(provider in _normalize_intent_text(user_text) for provider in ("spotify", "youtube"))
            )
        )
    )


def _has_jellyfin_play_command(commands: List[Dict[str, Any]]) -> bool:
    return any(
        isinstance(command, dict)
        and command.get("type") == "media_control"
        and (command.get("params") or {}).get("target") == "jellyfin"
        and (command.get("params") or {}).get("action") in {"play_title", "play_movie", "play_series"}
        and bool((command.get("params") or {}).get("query"))
        for command in commands
    )


_UNSCHEDULABLE = {"scheduled_command", "cancel_timer", "update_timer", "self_termination", "restart_application"}


def _scheduled_steps_of(params: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The nested steps of a scheduled_command as written by the planner (one or several)."""
    steps = params.get("commands")
    if isinstance(steps, list):
        return [step for step in steps if isinstance(step, dict)]
    nested = params.get("command")
    return [nested] if isinstance(nested, dict) else []


def incomplete_command_question(raw_commands: Any) -> str:
    """A specific question for a plan whose commands were all rejected as incomplete."""
    asks: List[str] = []
    for command in raw_commands if isinstance(raw_commands, list) else []:
        if not isinstance(command, dict) or _validated_ai_commands([command]):
            continue
        params = command.get("params") if isinstance(command.get("params"), dict) else {}
        kind = command.get("type")
        inner = _scheduled_steps_of(params) if kind == "scheduled_command" else [command]
        if kind == "scheduled_command":
            try:
                delay = float(params.get("duration_seconds"))
            except (TypeError, ValueError):
                delay = 0
            if not 0 < delay <= 31_536_000:
                asks.append("When should I do that? For example, in 30 seconds or in 10 minutes.")
                continue
        for step in inner:
            step_params = step.get("params") if isinstance(step.get("params"), dict) else {}
            step_kind, action = step.get("type"), str(step_params.get("action") or "")
            if step_kind == "media_control" and action in {"play_track", "play_playlist", "play_title",
                                                             "play_movie", "play_series"}:
                asks.append("What should I play?")
            elif step_kind == "media_control" and action == "set_volume":
                asks.append("What volume should I set?")
            elif step_kind == "media_control" and action == "transfer":
                asks.append("Which device should I move playback to?")
            elif step_kind in {"launch_app", "kill_process"}:
                asks.append(f"Which app should I {'open' if step_kind == 'launch_app' else 'close'}?")
            elif step_kind == "update_timer":
                asks.append("Which scheduled action should I change, and to when?")
    unique = list(dict.fromkeys(asks))
    if not unique:
        return "I wasn't sure exactly what to do. Could you say it again with the details?"
    return " ".join(unique[:2])


def _validated_ai_commands(raw_commands: Any) -> List[Dict[str, Any]]:
    """Reject incomplete tool calls, while allowing runnable partial requests."""
    if not isinstance(raw_commands, list):
        return []

    validated: List[Dict[str, Any]] = []
    for command in raw_commands:
        if not isinstance(command, dict) or not isinstance(command.get("params"), dict):
            continue
        command_type = command.get("type")
        if not isinstance(command_type, str):
            continue
        params = command["params"]
        if command_type == "media_control" and isinstance(params.get("action"), str):
            params = {**params, "action": normalize_media_action(params["action"])}
            command = {**command, "params": params}
        if command_action_error(command):
            continue
        action = params.get("action")

        if command_type == "media_control":
            if not isinstance(action, str) or not action.strip():
                continue
            target = params.get("target")
            if target is not None and not isinstance(target, str):
                continue
            if target is not None and target not in {"spotify", "jellyfin", "youtube", "youtube_music"}:
                continue
            if action in {"play_title", "play_movie", "play_series"} and target != "jellyfin":
                continue
            if action in {"play_title", "play_movie", "play_series", "play_track", "play_playlist"}:
                if not isinstance(params.get("query"), str) or not params["query"].strip():
                    continue
            if action == "transfer" and not isinstance(params.get("device_name"), str):
                continue
            if action == "set_volume" and params.get("volume", params.get("level")) is None:
                continue
        elif command_type == "launch_app":
            if not any(
                isinstance(params.get(key), str) and params[key].strip()
                for key in ("name", "app_name", "app", "application")
            ):
                continue
        elif command_type == "kill_process":
            if not isinstance(params.get("name"), str) or not params["name"].strip():
                continue
        elif command_type in {"system_command", "system_control", "wake_word_control", "ups_control"}:
            if not isinstance(action, str) or not action.strip():
                continue
        elif command_type == "game_booster":
            # Previously missing: every game_booster command (even the fast-path "boost my pc") fell through
            # to the unknown-type branch below and was dropped as "incomplete".
            if not isinstance(action, str) or not action.strip():
                continue
            if action.lower() in {"suspend_app", "resume_app", "close_app", "eco_app"} and not any(
                isinstance(params.get(key), str) and params[key].strip() for key in ("app", "name")
            ):
                continue
        elif command_type == "scheduled_command":
            try:
                duration_seconds = float(params.get("duration_seconds"))
            except (TypeError, ValueError):
                continue
            if not 0 < duration_seconds <= 31_536_000:
                continue
            nested = params.get("command")
            steps = params.get("commands")
            if steps is not None:
                if nested is not None or not isinstance(steps, list) or not steps:
                    continue
                if any(
                    not isinstance(step, dict)
                    or step.get("type") in _UNSCHEDULABLE
                    or not _validated_ai_commands([step])
                    for step in steps
                ):
                    continue
            elif nested is not None:
                if (
                    not isinstance(nested, dict)
                    or nested.get("type") in _UNSCHEDULABLE
                    or not _validated_ai_commands([nested])
                ):
                    continue
            elif action not in {"shutdown", "restart", "sleep", "hibernate", "lock"}:
                continue
            command = {**command, "params": {**params, "duration_seconds": duration_seconds}}
        elif command_type == "update_timer":
            if not isinstance(params.get("timer_id"), str) or not params["timer_id"].strip():
                continue
            keys = [key for key in ("duration_seconds", "add_seconds") if params.get(key) is not None]
            if len(keys) != 1:
                continue
            try:
                change = float(params[keys[0]])
            except (TypeError, ValueError):
                continue
            if not 0 < abs(change) <= 31_536_000 or (keys[0] == "duration_seconds" and change < 0):
                continue
            command = {**command, "params": {**params, keys[0]: change}}
        elif command_type == "shell_command":
            if not isinstance(params.get("command"), str) or not params["command"].strip():
                continue
        elif command_type == "fan_control":
            if not (params.get("control_id") or params.get("operation") or action):
                continue
        elif command_type not in {"fan_control", "cancel_timer", "update_timer", "self_termination", "restart_application"}:
            continue

        validated.append(command)

    return validated


def extract_jellyfin_movie_request(user_text: str) -> Optional[str]:
    """Return a likely movie title from a short, unqualified play request."""
    normalized = _normalize_intent_text(user_text)
    # This shortcut runs before the LLM. It must never override an explicit
    # provider choice such as Spotify just because the words after "play" also
    # look like a possible film title.
    explicit_non_jellyfin_providers = {
        "spotify", "youtube", "youtube music", "soundcloud", "apple music",
        "amazon music", "tidal", "deezer",
    }
    if any(provider in normalized for provider in explicit_non_jellyfin_providers):
        return None

    match = re.match(
        r"^\s*(?:can you |could you |please )?play\s+(.+?)[?!.,]*\s*$",
        user_text or "",
        flags=re.IGNORECASE,
    )
    if not match:
        return None
    title = match.group(1).strip().rstrip("?!., ")
    provider_match = re.match(r"^(.+?)\s+on\s+([\w-]+)$", title, flags=re.IGNORECASE)
    if provider_match and _is_jellyfin_provider_name(provider_match.group(2)):
        title = provider_match.group(1).strip()
    if title.lower() in {"music", "something", "a song", "some music", "spotify"}:
        return None
    return title or None


def should_retry_listen_after_idle(error: Optional[str]) -> bool:
    """Retry one capture window after the common first-command idle failure."""
    normalized = (error or "").strip().lower()
    return normalized == "timeout" or "no speech" in normalized


def infer_simple_fan_command(user_text: str) -> Optional[Dict[str, Any]]:
    """
    Recover obvious single-purpose fan power commands when STT typos or the LLM
    misses a simple request like "trun of fan".
    """
    normalized = _normalize_intent_text(user_text)
    if not normalized or "fan" not in normalized:
        return None

    # Only apply this heuristic to short, direct fan commands.
    if any(token in normalized.split() for token in {"and", "then", "after"}):
        return None
    if re.search(r"\b(?:in|within)\s+(?:\d+|one|a|an)\s*(?:seconds?|minutes?|hours?)\b", normalized):
        return None

    off_patterns = (
        r"\b(?:turn|trun|switch|shut)\s+(?:the\s+)?fan\s+(?:off|of)\b",
        r"\b(?:turn|trun|switch|shut)\s+(?:off|of)\s+(?:the\s+)?fan\b",
        r"\bfan\s+(?:off|of)\b",
        r"\bstop\s+(?:the\s+)?fan\b",
    )
    on_patterns = (
        r"\b(?:turn|trun|switch)\s+(?:the\s+)?fan\s+on\b",
        r"\b(?:turn|trun|switch)\s+on\s+(?:the\s+)?fan\b",
        r"\bfan\s+on\b",
    )

    target: Optional[str] = None
    if any(re.search(pattern, normalized) for pattern in off_patterns):
        target = "off"
    elif any(re.search(pattern, normalized) for pattern in on_patterns):
        target = "on"

    if target is None:
        return None

    response = "Turning the fan off." if target == "off" else "Turning the fan on."
    return {
        "is_followup": False,
        "intent": "command",
        "commands": [{"type": "fan_control", "params": {"control_id": "power", "target": target}}],
        "response": response,
        "update_context": True,
        "expecting_followup": False,
    }


def build_fan_spoken_response(payload: Any) -> Optional[str]:
    """Generate deterministic, user-friendly spoken fan status."""
    if isinstance(payload, str):
        text = payload.strip()
        lowered = text.lower()
        if "already off" in lowered:
            return "The fan is already off."
        if "already on" in lowered:
            return "The fan is already on."
        return None

    if not isinstance(payload, dict):
        return None

    control_id = str(payload.get("control_id") or "").lower()
    target = str(payload.get("target") or "").lower() if payload.get("target") is not None else None
    message = str(payload.get("message") or "").strip().lower()
    device = payload.get("device") if isinstance(payload.get("device"), dict) else {}
    summary = device.get("summary") if isinstance(device, dict) else {}
    confirmed_state = str(summary.get("state") or "").lower() if isinstance(summary, dict) else ""

    if control_id == "power" and payload.get("unverified_toggle"):
        return "I sent a power toggle to the fan."

    if control_id == "power" and target in {"on", "off"}:
        if "already" in message:
            return f"The fan is already {target}."
        if confirmed_state == target:
            return f"The fan is {target}."
        return f"I sent the command to turn the fan {target}."

    if control_id == "speed" and target:
        return f"Fan speed set to {target}."

    if control_id == "timer" and target:
        if target == "off":
            return "Turning the fan timer off."
        return f"Setting the fan timer to {target} hours."

    if control_id == "osc" and target in {"on", "off"}:
        return f"Turning oscillation {target}."

    if control_id == "mode" and target:
        return f"Setting the fan mode to {target}."

    return None


# Speak-before-execute classification
# Normally Aiden speaks the brain's planned reply ("Okay, I'll turn off the
# fan") while the commands run, and only speaks again if a command FAILS.
# RESULT_DEPENDENT: the spoken answer is built from what the command returns,
#   so the reply must wait for the result:
#     system_control  system.battery_status / cpu_usage / memory_usage / gpu_status
#     media_control   get_current_track / identify / what_song
#     ups_control     get_status / status
#     media_control   target jellyfin + any play* action (it picks the episode)
#   A plan also waits when it is a question (intent "question" or a reply that
#   ends in "?"), expects a follow-up, or came from a needs_context two-pass.
# SPEAK_THEN_ACT: the action would cut the reply off (power actions, the app
#   exiting/restarting, scheduled commands). The reply is spoken first and
#   playback is awaited before these commands run.
RESULT_DEPENDENT_ACTIONS: Dict[str, frozenset] = {
    "system_control": frozenset({"system.battery_status", "system.cpu_usage", "system.memory_usage",
                                 "system.gpu_status"}),
    "media_control": frozenset({"get_current_track", "identify", "what_song"}),
    "ups_control": frozenset({"get_status", "status"}),
    "game_booster": frozenset({"status"}),
}
# ACK_THEN_RESULT: speak the short planned ack while the work runs, then ALSO speak the executor's real
# message (what was closed, how much memory was freed, why something failed). The canned line alone
# would claim success whatever happened.
ACK_THEN_RESULT_ACTIONS: Dict[str, frozenset] = {
    "game_booster": frozenset({
        "boost", "restore", "clean_memory", "suspend_app", "resume_app", "close_app", "eco_app",
    }),
}
SPEAK_THEN_ACT_SYSTEM_ACTIONS = frozenset({"shutdown", "restart", "sleep", "hibernate", "lock"})
SPEAK_THEN_ACT_TYPES = frozenset({"self_termination", "restart_application"})


def command_is_result_dependent(command: Any) -> bool:
    """True when the spoken reply depends on the command's output."""
    if not isinstance(command, dict):
        return False
    params = command.get("params") or {}
    if not isinstance(params, dict):
        return False
    action = str(params.get("action") or "").lower()
    if (command.get("type") == "media_control" and str(params.get("target") or "").lower() == "jellyfin"
            and action.startswith("play")):
        # Jellyfin chooses the title/episode at run time ("Resuming Friends S3 E12").
        return True
    return action in RESULT_DEPENDENT_ACTIONS.get(str(command.get("type")), frozenset())


def plan_needs_result_after_ack(commands: Any) -> bool:
    """True when the real command result must be spoken after the planned short acknowledgement."""
    for command in commands or []:
        if not isinstance(command, dict):
            continue
        params = command.get("params") or {}
        action = str(params.get("action") or "").lower() if isinstance(params, dict) else ""
        if action in ACK_THEN_RESULT_ACTIONS.get(str(command.get("type")), frozenset()):
            return True
    return False


def command_must_finish_speech_first(command: Any) -> bool:
    """True when the command must not run until the reply has been spoken."""
    if not isinstance(command, dict):
        return False
    kind = command.get("type")
    if kind in SPEAK_THEN_ACT_TYPES:
        return True
    if kind == "scheduled_command":
        # A long timer cannot cut the reply off; a short or unclear one might.
        params = command.get("params")
        try:
            delay = float(params.get("duration_seconds") or 0) if isinstance(params, dict) else 0
        except (TypeError, ValueError):
            delay = 0
        return delay < SHORT_POWER_DELAY_SECONDS
    params = command.get("params") or {}
    action = str(params.get("action") or "").lower() if isinstance(params, dict) else ""
    return kind == "system_command" and action in SPEAK_THEN_ACT_SYSTEM_ACTIONS


def plan_can_speak_first(
    commands: List[Dict[str, Any]],
    *,
    intent: str,
    response_text: str,
    expecting_followup: bool,
    needs_context: Any,
) -> bool:
    """Whether the planned reply may be spoken while the commands execute."""
    if not commands or needs_context or expecting_followup:
        return False
    if intent == "question" or (response_text or "").rstrip().endswith("?"):
        return False
    return not any(command_is_result_dependent(command) for command in commands)


def mood_for_reply(intent: str, text: str, *, failed: bool = False) -> str:
    """Mood used to pick fitting expression tags (see speech.expression.infer_mood)."""
    return infer_mood(text, intent=intent, failed=failed)
