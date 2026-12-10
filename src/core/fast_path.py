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
    if not raw or "?" in raw or "," in raw or ";" in raw:
        return None

    cleaned = re.sub(r"[.!]+$", "", raw).strip().lower()
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        return None

    words = cleaned.split(" ")
    if len(words) > 6:
        return None
    if any(w in _COMPLEX_TOKENS for w in words):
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

    # 2. Game Booster
    if cleaned in {
        "boost my pc", "boost pc", "boost computer", "game boost",
        "turn on game mode", "enable game mode", "start game booster", "game mode on",
    }:
        return _plan(
            {"type": "game_booster", "params": {"action": "boost"}},
            "Boosting your PC.",
        )
    if cleaned in {
        "restore my apps", "restore apps", "turn off game mode",
        "disable game mode", "stop game booster", "game mode off", "unboost",
    }:
        return _plan(
            {"type": "game_booster", "params": {"action": "restore"}},
            "Restoring your apps.",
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
