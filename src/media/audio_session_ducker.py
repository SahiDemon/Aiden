"""
Per-application audio session muting for STT listening windows.

Uses pycaw's AudioUtilities.GetAllSessions() — the stable, supported API —
instead of raw COM enumeration which was incompatible with newer pycaw versions.
"""
from __future__ import annotations

import os
from typing import List, Optional

from src.utils.logger import get_logger

logger = get_logger(__name__)

try:
    import comtypes
    from pycaw.pycaw import AudioUtilities
    from pycaw.constants import AudioSessionState

    PYCAW_AVAILABLE = True
except ImportError:  # pragma: no cover - optional dependency
    comtypes = None  # type: ignore[assignment]
    AudioUtilities = None
    AudioSessionState = None
    PYCAW_AVAILABLE = False


# Aiden's own programs. They must never be ducked: the app's voice would go silent, and Windows remembers the mute.
_AIDEN_PROCESS_NAMES = {"aiden.exe", "aiden-backend.exe", "aiden-desktop.exe", "aiden-setup.exe"}
_WEBVIEW_PROCESS_NAMES = {"msedgewebview2.exe"}


def _is_aiden_process(process) -> bool:
    """True for Aiden's own programs, including the WebView2 processes that play its voice in the app."""
    try:
        name = process.name().lower()
    except Exception:
        return False
    if name in _AIDEN_PROCESS_NAMES:
        return True
    if name in _WEBVIEW_PROCESS_NAMES:
        # A WebView2 helper belongs to Aiden when Aiden.exe is one of its ancestors.
        try:
            parent = process.parent()
            for _ in range(6):
                if parent is None:
                    break
                if parent.name().lower() in _AIDEN_PROCESS_NAMES:
                    return True
                parent = parent.parent()
        except Exception:
            return False
    return False


class AudioSessionDucker:
    """Mute active non-whitelisted app sessions while STT is listening."""

    def __init__(self):
        self._current_pid = os.getpid()
        self._muted_by_aiden: List[dict] = []
        self._excluded_processes = {
            "python.exe",
            "pythonw.exe",
            "discord.exe",
            "signalrgb.exe",
        }

    def duck_for_listening(self) -> dict:
        """Mute active app sessions and return enough state to restore them."""
        if not PYCAW_AVAILABLE:
            logger.debug("pycaw not installed; audio-session ducking unavailable.")
            return {"muted_sessions": []}

        muted_sessions: List[dict] = []

        try:
            sessions = AudioUtilities.GetAllSessions()
        except Exception as exc:
            logger.debug(f"Could not enumerate audio sessions for ducking: {exc}")
            return {"muted_sessions": []}

        for session in sessions:
            try:
                process = session.Process
                if not process:
                    continue

                try:
                    process_name = process.name().lower()
                    process_id = int(process.pid)
                except Exception:
                    continue

                if process_id == self._current_pid:
                    continue
                if process_name in self._excluded_processes:
                    continue
                if _is_aiden_process(process):
                    continue

                try:
                    if session.State != AudioSessionState.Active:
                        continue
                except Exception:
                    continue

                try:
                    simple_volume = session.SimpleAudioVolume
                    was_muted = bool(simple_volume.GetMute())
                except Exception:
                    continue

                if was_muted:
                    continue

                try:
                    session_id = getattr(session, "InstanceIdentifier", None)
                except Exception:
                    session_id = None
                try:
                    simple_volume.SetMute(1, None)
                    owned_session = {
                        "process_id": process_id,
                        "process_name": process_name,
                        "session_id": session_id,
                    }
                    muted_sessions.append(owned_session)
                    self._muted_by_aiden.append(owned_session)
                    logger.info(f"Muted active app audio for STT: {process_name} ({process_id})")
                except Exception as exc:
                    logger.debug(f"Failed to mute {process_name} ({process_id}): {exc}")

            except Exception:
                continue

        return {"muted_sessions": muted_sessions}

    def restore_after_listening(self, state: Optional[dict]) -> None:
        """Unmute only the app sessions we muted during duck_for_listening."""
        if not PYCAW_AVAILABLE or not state:
            return

        muted_sessions = state.get("muted_sessions") or []
        if not muted_sessions:
            return

        target_keys = {
            (int(item.get("process_id", 0)), str(item.get("process_name", "")).lower())
            for item in muted_sessions
            if item.get("process_id")
        }
        if not target_keys:
            return

        try:
            sessions = AudioUtilities.GetAllSessions()
        except Exception as exc:
            logger.debug(f"Could not enumerate audio sessions for restore: {exc}")
            return

        for session in sessions:
            try:
                process = session.Process
                if not process:
                    continue

                try:
                    process_name = process.name().lower()
                    process_id = int(process.pid)
                except Exception:
                    continue

                if (process_id, process_name) not in target_keys:
                    continue
                session_id = getattr(session, "InstanceIdentifier", None)
                matching = [item for item in muted_sessions if
                            (item.get("process_id"), item.get("process_name")) == (process_id, process_name)
                            and (not item.get("session_id") or item["session_id"] == session_id)]
                if not matching:
                    continue

                try:
                    simple_volume = session.SimpleAudioVolume
                    if simple_volume.GetMute():
                        simple_volume.SetMute(0, None)
                        logger.info(f"Restored app audio after STT: {process_name} ({process_id})")
                    self._muted_by_aiden = [item for item in self._muted_by_aiden if item not in matching]
                except Exception as exc:
                    logger.debug(f"Failed to restore {process_name} ({process_id}): {exc}")

            except Exception:
                continue

    def restore_all(self) -> None:
        """Release only Aiden-owned mutes, even if startup lost its state dict."""
        self.restore_after_listening({"muted_sessions": list(self._muted_by_aiden)})
        self.unmute_aiden_sessions()

    def _available(self) -> bool:
        return bool(PYCAW_AVAILABLE)

    def unmute_aiden_sessions(self) -> bool:
        """Unmute Aiden's own audio sessions. Heals a mute left behind by an older version or a missed restore."""
        if not self._available():
            return False
        try:
            sessions = AudioUtilities.GetAllSessions()
        except Exception as exc:
            logger.debug(f"Could not enumerate audio sessions to unmute Aiden: {exc}")
            return False

        unmuted_any = False
        for session in sessions:
            try:
                process = session.Process
                if not process or not (process.pid == self._current_pid or _is_aiden_process(process)):
                    continue
                simple_volume = session.SimpleAudioVolume
                if simple_volume.GetMute():
                    simple_volume.SetMute(0, None)
                    logger.info(f"Unmuted Aiden's own audio: {process.name()} ({process.pid})")
                    unmuted_any = True
            except Exception:
                continue
        return unmuted_any

    def unmute_process(self, process_name: str) -> bool:
        """Ensure any Windows WASAPI audio session for process_name is unmuted."""
        if not self._available():
            return False
        target = (process_name or "").strip().lower()
        if not target:
            return False
        try:
            sessions = AudioUtilities.GetAllSessions()
        except Exception as exc:
            logger.debug(f"Could not enumerate audio sessions to unmute {target}: {exc}")
            return False

        unmuted_any = False
        for session in sessions:
            try:
                process = session.Process
                if not process:
                    continue
                if process.name().lower() != target:
                    continue
                simple_volume = session.SimpleAudioVolume
                if simple_volume.GetMute():
                    simple_volume.SetMute(0, None)
                    logger.info(f"Unmuted app audio session: {target} ({process.pid})")
                    unmuted_any = True
            except Exception:
                continue

        if unmuted_any:
            self._muted_by_aiden = [
                item for item in self._muted_by_aiden
                if str(item.get("process_name", "")).lower() != target
            ]
        return unmuted_any


_audio_session_ducker: Optional[AudioSessionDucker] = None


def get_audio_session_ducker() -> AudioSessionDucker:
    global _audio_session_ducker
    if _audio_session_ducker is None:
        _audio_session_ducker = AudioSessionDucker()
    return _audio_session_ducker
