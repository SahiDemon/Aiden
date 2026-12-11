"""Local JSON persistence for desktop application preferences.

Stored in %APPDATA%\\Aiden\\config\\desktop_settings.json when frozen (or
repo config/desktop_settings.json from source) so both the Tauri shell and the
FastAPI backend read and write the exact same file before cloud services connect.
"""
from __future__ import annotations

import copy
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional

from src.utils.logger import get_logger
from src.utils.paths import desktop_settings_path

logger = get_logger(__name__)

DEFAULT_DESKTOP_SETTINGS: Dict[str, Any] = {
    "minimize_to_tray_on_startup": False,
    "minimize_to_tray_on_close": True,
    "show_splash_screen": True,
    "show_voice_overlay": True,
    "show_startup_animation": True,
    "launch_at_startup": False,
    "always_on_top": False,
    "compact_sidebar": False,
    "desktop_notifications": True,
    "start_sound_enabled": True,
    "theme": "blue",
    "surface": "normal",
    "window_state": {
        "width": 1240,
        "height": 820,
        "x": None,
        "y": None,
        "maximized": False,
    },
}

_BOOL_KEYS = {
    "minimize_to_tray_on_startup",
    "minimize_to_tray_on_close",
    "show_splash_screen",
    "show_voice_overlay",
    "show_startup_animation",
    "launch_at_startup",
    "always_on_top",
    "compact_sidebar",
    "desktop_notifications",
    "start_sound_enabled",
}


_THEMES = {"blue", "phoenix"}
_SURFACES = {"normal", "amoled"}


def _normalize_theme(raw: Any) -> Optional[str]:
    """Return a valid theme name (case-insensitive) or None when raw is not one."""
    if isinstance(raw, str) and raw.strip().lower() in _THEMES:
        return raw.strip().lower()
    return None


def _normalize_surface(raw: Any) -> Optional[str]:
    """Return a valid surface name (case-insensitive) or None when raw is not one."""
    if isinstance(raw, str) and raw.strip().lower() in _SURFACES:
        return raw.strip().lower()
    return None


def _normalize_window_state(raw: Any) -> Dict[str, Any]:
    defaults = copy.deepcopy(DEFAULT_DESKTOP_SETTINGS["window_state"])
    if not isinstance(raw, dict):
        return defaults
    for key in ("width", "height"):
        val = raw.get(key)
        if isinstance(val, (int, float)) and 400 <= int(val) <= 7680:
            defaults[key] = int(val)
    for key in ("x", "y"):
        val = raw.get(key)
        if val is None:
            defaults[key] = None
        elif isinstance(val, (int, float)) and -16384 <= int(val) <= 16384:
            defaults[key] = int(val)
    if isinstance(raw.get("maximized"), bool):
        defaults["maximized"] = raw["maximized"]
    return defaults


def _normalize_settings(raw: Any) -> Dict[str, Any]:
    merged = copy.deepcopy(DEFAULT_DESKTOP_SETTINGS)
    if not isinstance(raw, dict):
        return merged
    for key in _BOOL_KEYS:
        if key in raw and isinstance(raw[key], bool):
            merged[key] = raw[key]
    theme = _normalize_theme(raw.get("theme"))
    if theme:
        merged["theme"] = theme
    surface = _normalize_surface(raw.get("surface"))
    if surface:
        merged["surface"] = surface
    if "window_state" in raw:
        merged["window_state"] = _normalize_window_state(raw["window_state"])
    return merged


def load_desktop_settings(path: Optional[Path] = None) -> Dict[str, Any]:
    target = path or desktop_settings_path()
    if not target.exists():
        return copy.deepcopy(DEFAULT_DESKTOP_SETTINGS)
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        return _normalize_settings(raw)
    except Exception as exc:
        logger.warning("Failed to read desktop settings (%s), using defaults", exc)
        return copy.deepcopy(DEFAULT_DESKTOP_SETTINGS)


def save_desktop_settings(updates: Dict[str, Any], path: Optional[Path] = None) -> Dict[str, Any]:
    target = path or desktop_settings_path()
    current = load_desktop_settings(target)
    merged = copy.deepcopy(current)
    for key in _BOOL_KEYS:
        if key in updates and isinstance(updates[key], bool):
            merged[key] = updates[key]
    theme = _normalize_theme(updates.get("theme"))
    if theme:
        merged["theme"] = theme
    surface = _normalize_surface(updates.get("surface"))
    if surface:
        merged["surface"] = surface
    if isinstance(updates.get("window_state"), dict):
        merged["window_state"] = _normalize_window_state(
            {**merged["window_state"], **updates["window_state"]}
        )

    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(merged, handle, indent=2)
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return merged
