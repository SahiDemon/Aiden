"""Local desktop shell routes: startup telemetry, application settings, first-run setup, and Vosk downloader."""
from __future__ import annotations

import asyncio
import os
import shutil
import threading
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, Literal, Optional

from dotenv import set_key
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from src.execution.remote_confirmation import is_local_origin
from src.utils.config import get_settings, missing_required_config, reload_settings
from src.utils.desktop_settings import load_desktop_settings, save_desktop_settings
from src.utils.logger import get_logger
from src.utils.paths import data_path, resolve_model_path, user_data_dir
from src.utils.startup_state import get_startup_snapshot

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1", tags=["desktop"])

_VOSK_MODEL_NAME = "vosk-model-small-en-us-0.15"
_VOSK_DOWNLOAD_URL = f"https://alphacephei.com/vosk/models/{_VOSK_MODEL_NAME}.zip"

_vosk_lock = threading.Lock()
_vosk_download_state: Dict[str, Any] = {
    "status": "idle",  # idle | downloading | extracting | done | error
    "progress": 0,
    "error": None,
}

_wake_word_toggle_callback: Optional[Callable[[], Any]] = None
_shutdown_callback: Optional[Callable[[], Any]] = None


def set_wake_word_toggle_callback(callback: Optional[Callable[[], Any]]) -> None:
    global _wake_word_toggle_callback
    _wake_word_toggle_callback = callback


def set_shutdown_callback(callback: Optional[Callable[[], Any]]) -> None:
    global _shutdown_callback
    _shutdown_callback = callback


def _require_local(request: Request) -> None:
    origin = request.scope.get("state", {}).get("access_origin")
    if not is_local_origin(origin):
        raise HTTPException(status_code=403, detail="This action is only allowed directly on this PC.")


class DesktopSettingsUpdate(BaseModel):
    minimize_to_tray_on_startup: Optional[bool] = None
    minimize_to_tray_on_close: Optional[bool] = None
    show_splash_screen: Optional[bool] = None
    show_voice_overlay: Optional[bool] = None
    show_startup_animation: Optional[bool] = None
    launch_at_startup: Optional[bool] = None
    always_on_top: Optional[bool] = None
    compact_sidebar: Optional[bool] = None
    desktop_notifications: Optional[bool] = None
    start_sound_enabled: Optional[bool] = None
    theme: Optional[Literal["blue", "phoenix"]] = None
    surface: Optional[Literal["normal", "amoled"]] = None
    window_state: Optional[Dict[str, Any]] = None


class SetupEnvRequest(BaseModel):
    llm_provider: str = "gemini"
    gemini_api_key: str = ""
    groq_api_key: str = ""
    ollama_base_url: str = "http://localhost:11434"
    neon_database_url: str = ""
    redis_url: str = ""
    user_name: str = "Sir"
    tts_provider: str = "edge"
    tts_voice: str = "en-US-AvaNeural"


def _vosk_model_present() -> bool:
    configured = "vosk_models/vosk-model-small-en-us-0.15"
    try:
        configured = get_settings().speech.vosk_model_path or configured
    except Exception:
        pass
    path = resolve_model_path(configured)
    return path.exists() and any(path.iterdir()) if path.is_dir() else path.exists()


@router.get("/startup/status")
async def startup_status() -> Dict[str, Any]:
    """Return current boot progress, greeting state, and desktop startup behavior."""
    snapshot = get_startup_snapshot()
    desktop = load_desktop_settings()
    return {
        **snapshot,
        "desktop": {
            "minimize_to_tray_on_startup": desktop["minimize_to_tray_on_startup"],
            "show_splash_screen": desktop["show_splash_screen"],
            "start_sound_enabled": desktop["start_sound_enabled"],
        },
    }


@router.get("/desktop/settings")
async def get_desktop_settings() -> Dict[str, Any]:
    return {"success": True, "settings": load_desktop_settings()}


@router.put("/desktop/settings")
async def update_desktop_settings(payload: DesktopSettingsUpdate, request: Request) -> Dict[str, Any]:
    _require_local(request)
    updates = payload.model_dump(exclude_none=True)
    saved = save_desktop_settings(updates)
    return {"success": True, "settings": saved}


@router.get("/setup/status")
async def get_setup_status() -> Dict[str, Any]:
    env_file = user_data_dir() / ".env"
    missing = missing_required_config()
    with _vosk_lock:
        vosk_state = dict(_vosk_download_state)
    return {
        "setup_required": bool(missing),
        "missing_keys": missing,
        "data_dir": str(user_data_dir()),
        "env_exists": env_file.exists(),
        "vosk_present": _vosk_model_present(),
        "vosk_download": vosk_state,
    }


@router.post("/setup/env")
async def save_setup_env(payload: SetupEnvRequest, request: Request) -> Dict[str, Any]:
    """Local-only first-run onboarding endpoint that writes %APPDATA%\\Aiden\\.env."""
    _require_local(request)

    provider = payload.llm_provider.strip().lower()
    if provider not in {"gemini", "groq", "ollama"}:
        raise HTTPException(status_code=400, detail="Provider must be gemini, groq, or ollama.")

    if provider == "gemini" and not payload.gemini_api_key.strip():
        raise HTTPException(status_code=400, detail="Please enter a Gemini API key.")
    if provider == "groq" and not payload.groq_api_key.strip():
        raise HTTPException(status_code=400, detail="Please enter a Groq API key.")
    if not payload.neon_database_url.strip():
        raise HTTPException(status_code=400, detail="Please enter a Neon PostgreSQL database URL.")
    if not payload.redis_url.strip():
        raise HTTPException(status_code=400, detail="Please enter a Redis URL.")

    env_path = user_data_dir() / ".env"
    env_path.parent.mkdir(parents=True, exist_ok=True)
    if not env_path.exists():
        env_path.touch()

    entries = {
        "LLM_PROVIDER": provider,
        "USER_NAME": payload.user_name.strip() or "Sir",
        "GEMINI_API_KEY": payload.gemini_api_key.strip(),
        "GROQ_API_KEY": payload.groq_api_key.strip(),
        "OLLAMA_BASE_URL": payload.ollama_base_url.strip() or "http://localhost:11434",
        "NEON_DATABASE_URL": payload.neon_database_url.strip(),
        "REDIS_URL": payload.redis_url.strip(),
        "SPEECH_TTS_PROVIDER": payload.tts_provider.strip().lower() or "edge",
        "SPEECH_TTS_VOICE": payload.tts_voice.strip() or "en-US-AvaNeural",
    }

    for key, value in entries.items():
        if value or key in {"LLM_PROVIDER", "USER_NAME", "SPEECH_TTS_PROVIDER", "SPEECH_TTS_VOICE"}:
            set_key(str(env_path), key, value, quote_mode="never")

    prev_unconfigured = os.environ.pop("AIDEN_ALLOW_UNCONFIGURED", None)
    try:
        reload_settings()
    except Exception as exc:
        if prev_unconfigured is not None:
            os.environ["AIDEN_ALLOW_UNCONFIGURED"] = prev_unconfigured
        raise HTTPException(status_code=400, detail=f"Configuration validation failed: {exc}")

    return {
        "success": True,
        "env_path": str(env_path),
        "restart_required": True,
    }


def _safe_extract_zip(zf: zipfile.ZipFile, target_root: Path) -> None:
    resolved_root = target_root.resolve()
    for member in zf.infolist():
        dest = (resolved_root / member.filename).resolve()
        if resolved_root != dest and resolved_root not in dest.parents:
            raise ValueError(f"Unsafe archive member path: {member.filename}")
    zf.extractall(resolved_root)


def _download_vosk_worker() -> None:
    target_root = data_path("vosk_models")
    target_dir = target_root / _VOSK_MODEL_NAME
    zip_path = target_root / f"{_VOSK_MODEL_NAME}.zip"
    try:
        target_root.mkdir(parents=True, exist_ok=True)
        with _vosk_lock:
            _vosk_download_state.update({"status": "downloading", "progress": 2, "error": None})

        req = urllib.request.Request(_VOSK_DOWNLOAD_URL, headers={"User-Agent": "Aiden-Desktop/2.0"})
        with urllib.request.urlopen(req, timeout=30) as response, open(zip_path, "wb") as out:
            total_size = int(response.headers.get("Content-Length") or 0)
            downloaded = 0
            while True:
                chunk = response.read(65536)
                if not chunk:
                    break
                out.write(chunk)
                downloaded += len(chunk)
                if total_size > 0:
                    pct = min(85, int((downloaded * 85) / total_size))
                    with _vosk_lock:
                        _vosk_download_state["progress"] = max(2, pct)

        with _vosk_lock:
            _vosk_download_state.update({"status": "extracting", "progress": 88})

        if target_dir.exists():
            shutil.rmtree(target_dir, ignore_errors=True)
        with zipfile.ZipFile(zip_path, "r") as zf:
            _safe_extract_zip(zf, target_root)
        try:
            zip_path.unlink()
        except OSError:
            pass

        if not (target_dir.is_dir() and any(target_dir.iterdir())):
            raise RuntimeError("Extracted Vosk archive did not contain the expected model directory.")

        with _vosk_lock:
            _vosk_download_state.update({"status": "done", "progress": 100, "error": None})
        logger.info("Downloaded Vosk model to %s", target_dir)
    except Exception as exc:
        logger.error("Vosk model download failed: %s", exc)
        with _vosk_lock:
            _vosk_download_state.update({"status": "error", "error": str(exc)})
        try:
            if zip_path.exists():
                zip_path.unlink()
        except OSError:
            pass


@router.post("/setup/download-vosk")
async def download_vosk_model(request: Request) -> Dict[str, Any]:
    """Download the offline Vosk wake-word model into user_data_dir()/vosk_models/."""
    _require_local(request)
    if _vosk_model_present():
        with _vosk_lock:
            _vosk_download_state.update({"status": "done", "progress": 100, "error": None})
            return {"success": True, **dict(_vosk_download_state)}
    with _vosk_lock:
        if _vosk_download_state["status"] in {"downloading", "extracting"}:
            return {"success": True, **dict(_vosk_download_state)}
        _vosk_download_state.update({"status": "downloading", "progress": 1, "error": None})

    threading.Thread(target=_download_vosk_worker, name="vosk-download", daemon=True).start()
    return {"success": True, "status": "downloading", "progress": 1}


@router.post("/system/wake-word/toggle")
async def toggle_wake_word(request: Request) -> Dict[str, Any]:
    """Toggle wake-word listening (used by the native desktop tray)."""
    _require_local(request)
    if _wake_word_toggle_callback is None:
        raise HTTPException(status_code=503, detail="Wake word manager is not active.")
    result = _wake_word_toggle_callback()
    if asyncio.iscoroutine(result):
        result = await result
    return {"success": True, "enabled": bool(result)}


@router.post("/desktop/shutdown")
async def request_desktop_shutdown(request: Request) -> Dict[str, Any]:
    """Trigger a graceful backend shutdown (local-only, used by the Tauri desktop host)."""
    _require_local(request)
    if _shutdown_callback is not None:
        loop = asyncio.get_running_loop()
        loop.call_later(0.05, _shutdown_callback)
    return {"success": True}
