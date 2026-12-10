"""Path helpers for source and PyInstaller packaged runs."""
from __future__ import annotations

import os
import sys
from pathlib import Path


def app_root() -> Path:
    """Return the directory that holds bundled read-only runtime resources."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parents[2]


def user_data_dir() -> Path:
    """Return the writable per-user data directory (.env, logs, configs, models).

    Uses AIDEN_DATA_DIR when explicitly set, %APPDATA%\\Aiden (Roaming AppData)
    when frozen on Windows so user data stays separate from the NSIS install
    directory (%LOCALAPPDATA%\\Aiden), and falls back to app_root() when running
    from source so dev workflows stay unchanged.
    """
    override = os.environ.get("AIDEN_DATA_DIR", "").strip()
    if override:
        return Path(override)
    if getattr(sys, "frozen", False):
        if sys.platform == "win32":
            base = os.environ.get("APPDATA", "").strip() or str(Path.home() / "AppData" / "Roaming")
            return Path(base) / "Aiden"
        return Path.home() / ".local" / "share" / "aiden"
    return app_root()


def resource_path(*parts: str) -> Path:
    """Resolve a read-only path inside the repo or PyInstaller bundle."""
    return app_root().joinpath(*parts)


def data_path(*parts: str) -> Path:
    """Resolve a writable user-data path."""
    return user_data_dir().joinpath(*parts)


def resolve_model_path(configured: str) -> Path:
    """Resolve a model path, preferring user_data_dir over bundled app_root."""
    candidate = Path(configured)
    if candidate.is_absolute():
        return candidate
    user_candidate = data_path(*candidate.parts)
    if user_candidate.exists():
        return user_candidate
    return resource_path(*candidate.parts)


def desktop_settings_path() -> Path:
    """Path to the local desktop application preferences JSON file."""
    return data_path("config", "desktop_settings.json")
