"""Local JSON persistence for Game Booster profiles, watched games, advanced settings, and sessions."""
from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.utils.logger import get_logger
from src.utils.paths import user_data_dir

logger = get_logger(__name__)

VALID_APP_ACTIONS = {"close", "suspend", "eco", "keep"}

# Curated, reversible Windows services (never touches Xbox Live, networking, audio, or Defender).
CURATED_WINDOWS_SERVICES: List[Dict[str, str]] = [
    {
        "name": "WSearch",
        "label": "Windows Search Indexer",
        "description": "Pauses background file indexing to reduce disk & CPU spikes.",
        "risk": "safe",
    },
    {
        "name": "SysMain",
        "label": "SysMain (Superfetch)",
        "description": "Stops background app pre-fetching during gameplay.",
        "risk": "safe",
    },
    {
        "name": "Spooler",
        "label": "Print Spooler",
        "description": "Pauses printer queue management while gaming.",
        "risk": "safe",
    },
    {
        "name": "DiagTrack",
        "label": "Diagnostics & Telemetry",
        "description": "Stops Windows telemetry collection in the background.",
        "risk": "safe",
    },
    {
        "name": "wuauserv",
        "label": "Windows Update",
        "description": "Prevents background update downloads and installs mid-game.",
        "risk": "caution",
    },
    {
        "name": "MapsBroker",
        "label": "Downloaded Maps Manager",
        "description": "Stops background offline map updates.",
        "risk": "safe",
    },
    {
        "name": "Fax",
        "label": "Windows Fax Service",
        "description": "Stops legacy fax background service.",
        "risk": "safe",
    },
]


def default_booster_config() -> Dict[str, Any]:
    return {
        "active_profile_id": "gaming",
        "settings": {
            "auto_boost_enabled": True,
            "auto_restore_on_exit": True,
            "launch_confirm_seconds": 3,
            "exit_grace_seconds": 10,
            "switch_power_plan": True,
            "power_plan_mode": "high_performance",
            "only_switch_power_on_ac": True,
            "trim_ram_on_suspend": True,
            "graceful_close_timeout_seconds": 2.5,
            "force_kill_unresponsive": True,
            "relaunch_delay_ms": 250,
            "boost_game_priority": False,
            "stop_services_enabled": False,
            "services_to_stop": ["WSearch", "SysMain", "Spooler", "DiagTrack"],
            "notify_on_auto_boost": True,
            "memory_clean_on_boost": True,
            "memory_clean_cooldown_seconds": 30,
            "memory_clean_working_sets": True,
            "memory_clean_file_cache": True,
            "memory_clean_modified": True,
            "memory_clean_purge_standby": True,
            "memory_clean_combine": True,
            "memory_clean_registry": True,
            "auto_clean_threshold_percent": 0,
        },
        "profiles": {
            "gaming": {
                "id": "gaming",
                "name": "Gaming Boost",
                "description": "Closes heavy browsers and dev tools, puts chat/music in Eco mode, and enables High Performance power.",
                "builtin": True,
                "switch_power_plan": True,
                "power_plan_mode": "high_performance",
                "app_rules": {
                    "chrome.exe": "close",
                    "msedge.exe": "close",
                    "brave.exe": "close",
                    "firefox.exe": "close",
                    "opera.exe": "close",
                    "code.exe": "close",
                    "cursor.exe": "close",
                    "slack.exe": "close",
                    "notion.exe": "close",
                    "postman.exe": "close",
                    "docker desktop.exe": "close",
                    "teams.exe": "close",
                    "ms-teams.exe": "close",
                    "onedrive.exe": "close",
                    "figma.exe": "close",
                    "discord.exe": "eco",
                    "spotify.exe": "eco",
                },
            },
            "super_sleep": {
                "id": "super_sleep",
                "name": "Super Sleep",
                "description": "Freezes selected apps to 0% CPU and trims their RAM to pagefile so they wake instantly right where you left off.",
                "builtin": True,
                "switch_power_plan": True,
                "power_plan_mode": "high_performance",
                "app_rules": {
                    "code.exe": "suspend",
                    "cursor.exe": "suspend",
                    "chrome.exe": "suspend",
                    "msedge.exe": "suspend",
                    "brave.exe": "suspend",
                    "notion.exe": "suspend",
                    "figma.exe": "suspend",
                    "photoshop.exe": "suspend",
                    "blender.exe": "suspend",
                    "discord.exe": "eco",
                    "spotify.exe": "eco",
                },
            },
            "focus": {
                "id": "focus",
                "name": "Deep Focus",
                "description": "Closes game launchers and chat distractions while keeping your coding and browser tools untouched.",
                "builtin": True,
                "switch_power_plan": False,
                "power_plan_mode": "balanced",
                "app_rules": {
                    "steam.exe": "close",
                    "epicgameslauncher.exe": "close",
                    "battle.net.exe": "close",
                    "riotclientservices.exe": "close",
                    "discord.exe": "close",
                    "spotify.exe": "eco",
                },
            },
        },
        "watched_games": [],
        "protected_extras": [
            "msiafterburner.exe",
            "rtss.exe",
            "fancontrol.exe",
            "hwinfo64.exe",
        ],
    }


def _atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp.replace(path)


class BoosterStore:
    """Manages Game Booster configuration and crash-safe session snapshots."""

    def __init__(
        self,
        config_path: Optional[Path] = None,
        session_path: Optional[Path] = None,
    ):
        root = user_data_dir()
        self.config_path = config_path or (root / "config" / "booster_config.json")
        if session_path is not None:
            self.session_path = session_path
        elif getattr(sys, "frozen", False) or os.environ.get("AIDEN_DATA_DIR", "").strip():
            self.session_path = root / "temp" / "boost_session.json"
        else:
            self.session_path = root / "src" / "temp" / "boost_session.json"

    def load_config(self) -> Dict[str, Any]:
        defaults = default_booster_config()
        if not self.config_path.exists():
            return defaults
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return defaults
        except Exception as exc:
            logger.warning("Failed to read booster config (%s), using defaults", exc)
            return defaults

        merged = copy.deepcopy(defaults)
        if isinstance(raw.get("active_profile_id"), str):
            merged["active_profile_id"] = raw["active_profile_id"]
        if isinstance(raw.get("settings"), dict):
            merged["settings"].update(raw["settings"])
        if isinstance(raw.get("profiles"), dict):
            for pid, profile in raw["profiles"].items():
                if isinstance(profile, dict):
                    normalized = self._normalize_profile(pid, profile)
                    # Built-ins stay built-in (so "reset to default" works) even if the saved copy lost the flag.
                    normalized["builtin"] = pid in defaults["profiles"] or normalized["builtin"]
                    merged["profiles"][pid] = normalized
        if isinstance(raw.get("watched_games"), list):
            merged["watched_games"] = [
                self._normalize_game(g) for g in raw["watched_games"] if isinstance(g, dict) and g.get("exe")
            ]
        if isinstance(raw.get("protected_extras"), list):
            merged["protected_extras"] = sorted({str(x).strip().lower() for x in raw["protected_extras"] if str(x).strip()})
        if merged["active_profile_id"] not in merged["profiles"]:
            merged["active_profile_id"] = next(iter(merged["profiles"]), "gaming")
        return merged

    def save_config(self, config: Dict[str, Any]) -> Dict[str, Any]:
        _atomic_write_json(self.config_path, config)
        return config

    def load_session_state(self) -> Dict[str, Any]:
        default_state: Dict[str, Any] = {"active_session": None, "history": [], "pending_restore": []}
        if not self.session_path.exists():
            return default_state
        try:
            raw = json.loads(self.session_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return default_state
            session = raw.get("active_session")
            return {
                "active_session": session if isinstance(session, dict) else None,
                "history": raw.get("history") if isinstance(raw.get("history"), list) else [],
                "pending_restore": [
                    p for p in (raw.get("pending_restore") or []) if isinstance(p, dict) and p.get("key")
                ],
                "last_clean": raw.get("last_clean") if isinstance(raw.get("last_clean"), dict) else None,
                "last_boost_summary": raw.get("last_boost_summary") if isinstance(raw.get("last_boost_summary"), dict) else None,
            }
        except Exception as exc:
            logger.warning("Failed to read boost session snapshot (%s)", exc)
            return default_state

    def save_session_state(self, state: Dict[str, Any]) -> None:
        history = list(state.get("history") or [])[-15:]
        payload = {
            "active_session": state.get("active_session"),
            "history": history,
            "pending_restore": list(state.get("pending_restore") or []),
            # Survive a restart so the dashboard can still explain the last boost / clean.
            "last_clean": state.get("last_clean"),
            "last_boost_summary": state.get("last_boost_summary"),
        }
        _atomic_write_json(self.session_path, payload)

    @staticmethod
    def _normalize_profile(profile_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        raw_rules = data.get("app_rules") or {}
        rules: Dict[str, str] = {}
        if isinstance(raw_rules, dict):
            for exe, action in raw_rules.items():
                key = str(exe).strip().lower()
                if key and "." not in key and ":" not in key:
                    key += ".exe"
                act = str(action).strip().lower()
                if key and act in VALID_APP_ACTIONS:
                    rules[key] = act
        return {
            "id": profile_id,
            "name": str(data.get("name") or profile_id).strip(),
            "description": str(data.get("description") or "").strip(),
            "builtin": bool(data.get("builtin", False)),
            "switch_power_plan": bool(data.get("switch_power_plan", True)),
            "power_plan_mode": str(data.get("power_plan_mode") or "high_performance"),
            "app_rules": rules,
        }

    @staticmethod
    def _normalize_game(data: Dict[str, Any]) -> Dict[str, Any]:
        exe = str(data.get("exe") or "").strip().lower()
        name = str(data.get("name") or exe.replace(".exe", "")).strip()
        return {
            "exe": exe,
            "name": name,
            "profile_id": str(data.get("profile_id") or "gaming"),
            "enabled": bool(data.get("enabled", True)),
            "source": str(data.get("source") or "custom"),
        }
