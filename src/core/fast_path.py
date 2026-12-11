"""
Conservative local fast-path intent router.

Handles unmistakable, single-action everyday commands (e.g. "open notepad",
"boost my PC", "volume up", "turn off the fan", "lock pc") in <1 ms without
an LLM round-trip. Any multi-step, delayed, conditional, negated, or
conversational phrase returns None so the full LLM handles it normally.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

# Connectors, timers, negations, and corrections must always go to the full LLM.
_COMPLEX_TOKENS = {
    "and", "then", "also", "after", "before", "in", "for", "until",
    "when", "if", "but", "actually", "rather", "schedule", "timer",
    "minute", "minutes", "second", "seconds", "hour", "hours",
    "not", "don't", "dont", "never", "instead", "or",
}

_KNOWN_APP_ALIASES: Dict[str, tuple[str, str]] = {
    "notepad": ("notepad.exe", "Notepad"),
    "calculator": ("calc.exe", "Calculator"),
    "calc": ("calc.exe", "Calculator"),
    "chrome": ("chrome.exe", "Chrome"),
    "google chrome": ("chrome.exe", "Chrome"),
    "edge": ("msedge.exe", "Edge"),
    "microsoft edge": ("msedge.exe", "Edge"),
    "brave": ("brave.exe", "Brave"),
    "firefox": ("firefox.exe", "Firefox"),
    "spotify": ("spotify", "Spotify"),
    "discord": ("discord", "Discord"),
    "steam": ("steam", "Steam"),
    "vscode": ("code", "VS Code"),
    "vs code": ("code", "VS Code"),
    "visual studio code": ("code", "VS Code"),
    "code": ("code", "VS Code"),
    "cursor": ("cursor", "Cursor"),
    "explorer": ("explorer.exe", "File Explorer"),
    "file explorer": ("explorer.exe", "File Explorer"),
    "task manager": ("taskmgr.exe", "Task Manager"),
    "terminal": ("wt.exe", "Windows Terminal"),
    "windows terminal": ("wt.exe", "Windows Terminal"),
    "cmd": ("cmd.exe", "Command Prompt"),
    "command prompt": ("cmd.exe", "Command Prompt"),
    "powershell": ("pwsh.exe", "PowerShell"),
    "paint": ("mspaint.exe", "Paint"),
    "settings": ("ms-settings:", "Settings"),
    "obs": ("obs64.exe", "OBS Studio"),
    "obs studio": ("obs64.exe", "OBS Studio"),
    "vlc": ("vlc.exe", "VLC"),
    "notion": ("notion", "Notion"),
    "slack": ("slack", "Slack"),
    "teams": ("ms-teams", "Microsoft Teams"),
    "whatsapp": ("whatsapp", "WhatsApp"),
    "telegram": ("telegram", "Telegram"),
    "claude": ("claude", "Claude"),
    "chatgpt": ("chatgpt", "ChatGPT"),
    "epic games": ("epicgameslauncher.exe", "Epic Games"),
    "qbittorrent": ("qbittorrent.exe", "qBittorrent"),
}

_OPEN_RE = re.compile(r"^(?:please\s+)?(?:open|launch|start|run)\s+(?:up\s+)?(?:the\s+)?(.+)$")
_SET_VOL_RE = re.compile(r"^(?:please\s+)?(?:set\s+)?(?:the\s+)?volume\s+(?:to\s+)?(\d{1,3})\s*%?$")
_SET_BRIGHT_RE = re.compile(r"^(?:please\s+)?(?:set\s+)?(?:the\s+)?brightness\s+(?:to\s+)?(\d{1,3})\s*%?$")
_SUPER_SLEEP_RE = re.compile(r"^(?:please\s+)?(?:super\s*sleep|freeze|suspend)\s+(.+)$")
_WAKE_APP_RE = re.compile(r"^(?:please\s+)?(?:wake\s+up|unsuspend|unfreeze)\s+(.+)$")


# Polite filler we strip before matching ("hey aiden, can you please boost my pc for me").
_FILLER_PREFIX_RE = re.compile(
    r"^(?:(?:hey|hi|ok|okay|yo)\s+)?(?:aiden\s+)?"
    r"(?:(?:can|could|would|will)\s+you\s+)?(?:please\s+)?(?:go\s+ahead\s+and\s+)?"
    r"(?:i\s+(?:want|need)\s+you\s+to\s+)?(?:let'?s\s+)?"
)
_FILLER_SUFFIX_RE = re.compile(r"(?:\s+(?:please|for\s+me|for\s+gam(?:e|ing)|now|real\s+quick|quickly|thanks|thank\s+you))+$")

_PC_NOUN = r"(?:(?:my|the|this)\s+)?(?:pc|computer|system|machine|laptop|rig|windows)"
_BOOST_RES = (
    re.compile(rf"^(?:boost|optimi[sz]e|speed\s+up|supercharge|turbo\s*charge|tune\s+up)\s+{_PC_NOUN}(?:\s+(?:performance|speed))?$"),
    re.compile(r"^(?:boost|optimi[sz]e|speed\s+up)\s+(?:my\s+)?(?:pc|computer|system)\s+performance$"),
    re.compile(r"^(?:game\s+boost(?:er)?|boost\s+(?:for\s+)?gam(?:e|ing)|gaming\s+boost)$"),
    # Direction is mandatory: bare "turn game mode" is ambiguous and must go to the planner.
    re.compile(r"^(?:turn|switch|put)\s+on\s+(?:the\s+)?(?:game|gaming)\s+mode$"),
    re.compile(r"^(?:turn|switch|put)\s+(?:the\s+)?(?:game|gaming)\s+mode\s+on$"),
    re.compile(r"^(?:enable|start|activate|launch|run)\s+(?:the\s+)?(?:game|gaming)\s+(?:mode|boost(?:er)?)$"),
    re.compile(r"^(?:game|gaming)\s+mode(?:\s+on)?$"),
    re.compile(r"^(?:get|make)\s+(?:my\s+)?(?:pc|computer|system)\s+ready(?:\s+for\s+gam(?:e|ing))?$"),
)
_RESTORE_RES = (
    re.compile(r"^(?:restore|bring\s+back|reopen|re-open)\s+(?:my\s+)?(?:apps|applications|programs)$"),
    re.compile(r"^(?:turn|switch|put)\s+off\s+(?:the\s+)?(?:game|gaming)\s+mode$"),
    re.compile(r"^(?:turn|switch|put)\s+(?:the\s+)?(?:game|gaming)\s+mode\s+off$"),
    re.compile(r"^(?:disable|stop|deactivate|end|exit)\s+(?:the\s+)?(?:game|gaming)\s+(?:mode|boost(?:er)?)$"),
    re.compile(r"^(?:game|gaming)\s+mode\s+off$"),
    re.compile(r"^(?:un-?boost|stop\s+boosting|undo\s+(?:the\s+)?boost)(?:\s+{noun})?$".replace("{noun}", _PC_NOUN)),
)
_CLEAN_RES = (
    re.compile(r"^(?:clean|clear|free\s+up|free|flush|empty|reduce|trim)\s+(?:up\s+)?(?:my\s+|the\s+|some\s+)?(?:memory|ram|cache|standby\s+(?:memory|list))$"),
    re.compile(r"^(?:clean|clear|free\s+up|free|flush|reduce|trim)\s+(?:up\s+)?(?:my\s+|the\s+)?(?:pc|computer|system)(?:'s)?\s+(?:memory|ram)$"),
    re.compile(r"^(?:clean|clear)\s+(?:out\s+)?(?:my\s+|the\s+)?(?:memory|ram)\s+(?:cache|usage)$"),
    re.compile(r"^(?:memory|ram)\s+(?:clean(?:er|up)?|cleanup|clear|trim)$"),
)


def _match_booster_intent(cleaned: str) -> Optional[str]:
    """Return 'boost' | 'restore' | 'clean_memory' for unmistakable Game Booster phrasings."""
    # Speech-to-text and keyboards produce curly apostrophes; normalise before matching.
    text = cleaned.replace("\u2019", "'").replace("\u2018", "'").strip()
    text = _FILLER_PREFIX_RE.sub("", text, count=1).strip()
    text = _FILLER_SUFFIX_RE.sub("", text).strip()
    if not text:
        return None
    if text in {"unboost", "restore apps", "restore my apps"}:
        return "restore"
    # Restore is checked first: "turn off game mode" must never match a boost pattern.
    for pattern in _RESTORE_RES:
        if pattern.match(text):
            return "restore"
    for pattern in _BOOST_RES:
        if pattern.match(text):
            return "boost"
    for pattern in _CLEAN_RES:
        if pattern.match(text):
            return "clean_memory"
    return None


def _plan(command: Dict[str, Any], response: str, intent: str = "command", tone: str = "concise helpful") -> Dict[str, Any]:
    return {
        "is_followup": False,
        "intent": intent,
        "commands": [command],
        "response": response,
        "update_context": True,
        "expecting_followup": False,
        "needs_context": [],
        "tone": tone,
        "_fast_path": True,
    }


def match_fast_path(user_text: str, context: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """Return a ready-to-execute AI plan dict for unmistakable single commands, or None."""
    if context and (context.get("expecting_followup") or context.get("pending_clarification")):
        return None

    raw = (user_text or "").strip()
    if not raw or "?" in raw or ";" in raw:
        return None

    cleaned = re.sub(r"[.!]+$", "", raw).strip().lower()
    # A comma only after a greeting ("hey aiden, boost my pc") is politeness; any other comma may chain commands.
    cleaned = re.sub(r"^((?:hey|hi|ok|okay|yo)(?:\s+aiden)?|aiden|please),\s*", r"\1 ", cleaned)
    if "," in cleaned:
        return None
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        return None

    words = cleaned.split(" ")
    if len(words) > 10:
        return None
    # "for" is complex in general ("for 5 minutes") but part of "for me" / "ready for gaming" politeness.
    complex_words = _COMPLEX_TOKENS - {"for"} if _match_booster_intent(cleaned) else _COMPLEX_TOKENS
    if len(words) > 6 and not _match_booster_intent(cleaned):
        return None
    if any(w in complex_words for w in words):
        return None
    if "i mean" in cleaned:
        return None

    # 1. Open / Launch known apps
    m = _OPEN_RE.match(cleaned)
    if m:
        target = m.group(1).strip()
        if target in _KNOWN_APP_ALIASES:
            exe_name, label = _KNOWN_APP_ALIASES[target]
            return _plan(
                {"type": "launch_app", "params": {"name": exe_name}},
                f"Opening {label}.",
            )
        return None

    # 2. Game Booster (tolerant of politeness and synonyms, but only for unmistakable phrasings)
    booster_intent = _match_booster_intent(cleaned)
    if booster_intent == "boost":
        return _plan(
            {"type": "game_booster", "params": {"action": "boost"}},
            "Boosting now.",
        )
    if booster_intent == "restore":
        return _plan(
            {"type": "game_booster", "params": {"action": "restore"}},
            "Restoring your apps.",
        )
    if booster_intent == "clean_memory":
        return _plan(
            {"type": "game_booster", "params": {"action": "clean_memory"}},
            "Cleaning memory now.",
        )
    m = _SUPER_SLEEP_RE.match(cleaned)
    if m:
        app_name = m.group(1).strip()
        return _plan(
            {"type": "game_booster", "params": {"action": "suspend_app", "app": app_name}},
            f"Putting {app_name} to super sleep.",
        )
    m = _WAKE_APP_RE.match(cleaned)
    if m:
        app_name = m.group(1).strip()
        return _plan(
            {"type": "game_booster", "params": {"action": "resume_app", "app": app_name}},
            f"Waking up {app_name}.",
        )

    # 3. System Volume & Brightness
    if cleaned in {"mute", "mute audio", "mute volume", "mute pc", "mute sound"}:
        return _plan({"type": "system_control", "params": {"action": "audio.mute"}}, "Muted.")
    if cleaned in {"unmute", "unmute audio", "unmute volume", "unmute pc", "unmute sound"}:
        return _plan({"type": "system_control", "params": {"action": "audio.unmute"}}, "Unmuted.")
    if cleaned in {"volume up", "turn up volume", "turn up the volume", "louder"}:
        return _plan({"type": "system_control", "params": {"action": "audio.volume_up"}}, "Turning volume up.")
    if cleaned in {"volume down", "turn down volume", "turn down the volume", "quieter"}:
        return _plan({"type": "system_control", "params": {"action": "audio.volume_down"}}, "Turning volume down.")

    m = _SET_VOL_RE.match(cleaned)
    if m:
        level = max(0, min(100, int(m.group(1))))
        return _plan(
            {"type": "system_control", "params": {"action": "audio.set_volume", "level": level}},
            f"Volume set to {level}%.",
        )

    m = _SET_BRIGHT_RE.match(cleaned)
    if m:
        level = max(0, min(100, int(m.group(1))))
        return _plan(
            {"type": "system_control", "params": {"action": "display.set_brightness", "level": level}},
            f"Brightness set to {level}%.",
        )

    # 4. Lock PC / Wi-Fi / Bluetooth / Smart Fan
    if cleaned in {"lock", "lock pc", "lock the pc", "lock screen", "lock my pc", "lock computer", "lock it"}:
        return _plan(
            {"type": "system_command", "params": {"action": "lock"}},
            "Locking your PC.",
            intent="system_command",
        )
    if cleaned in {"turn on wifi", "turn on wi-fi", "enable wifi", "wifi on"}:
        return _plan({"type": "system_control", "params": {"action": "wifi.turn_on"}}, "Turning Wi-Fi on.")
    if cleaned in {"turn off wifi", "turn off wi-fi", "disable wifi", "wifi off"}:
        return _plan({"type": "system_control", "params": {"action": "wifi.turn_off"}}, "Turning Wi-Fi off.")
    if cleaned in {"turn on bluetooth", "enable bluetooth", "bluetooth on"}:
        return _plan({"type": "system_control", "params": {"action": "bluetooth.turn_on"}}, "Turning Bluetooth on.")
    if cleaned in {"turn off bluetooth", "disable bluetooth", "bluetooth off"}:
        return _plan({"type": "system_control", "params": {"action": "bluetooth.turn_off"}}, "Turning Bluetooth off.")
    if cleaned in {"turn on fan", "turn on the fan", "fan on", "start fan", "start the fan"}:
        return _plan({"type": "fan_control", "params": {"control_id": "power", "target": "on"}}, "Turning the fan on.")
    if cleaned in {"turn off fan", "turn off the fan", "fan off", "stop fan", "stop the fan"}:
        return _plan({"type": "fan_control", "params": {"control_id": "power", "target": "off"}}, "Turning the fan off.")

    return None
