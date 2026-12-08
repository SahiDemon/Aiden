"""
Auto-Boost Game Watcher
Polls running process names and automatically triggers GameBooster when a watched
game launches, then auto-restores after the configured exit grace period.
"""
from __future__ import annotations

import asyncio
import time
from typing import Dict, Optional, Set

import psutil

from src.execution.game_booster import GameBooster, get_game_booster
from src.utils.logger import get_logger

logger = get_logger(__name__)


class GameWatcher:
    """Lightweight background monitor for Razer Cortex-style Auto-Boost."""

    def __init__(
        self,
        booster: Optional[GameBooster] = None,
        poll_interval_seconds: float = 4.0,
    ):
        self.booster = booster or get_game_booster()
        self.poll_interval = poll_interval_seconds
        self._task: Optional[asyncio.Task] = None
        self._running = False
        self._candidate_game: Optional[str] = None
        self._candidate_since: float = 0.0
        self._active_game: Optional[Dict[str, str]] = None
        self._exit_detected_at: Optional[float] = None

    def _running_process_names(self) -> Set[str]:
        names: Set[str] = set()
        for proc in psutil.process_iter(["name"]):
            try:
                name = proc.info.get("name")
                if name:
                    names.add(name.lower())
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
        return names

    def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="game_watcher")
        logger.info("GameWatcher started (poll=%.1fs)", self.poll_interval)

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        logger.info("GameWatcher stopped")

    async def _loop(self) -> None:
        while self._running:
            try:
                await self.poll_once()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("GameWatcher poll error: %s", exc)
            await asyncio.sleep(self.poll_interval)

    async def poll_once(self, now: Optional[float] = None) -> None:
        """Run one detection tick (isolated so unit tests can drive it deterministically)."""
        ts = time.monotonic() if now is None else now
        config = self.booster.get_config()
        settings = config.get("settings") or {}
        if not settings.get("auto_boost_enabled", True):
            self._candidate_game = None
            self._exit_detected_at = None
            return

        watched = {
            g["exe"].lower(): g
            for g in (config.get("watched_games") or [])
            if g.get("enabled", True) and g.get("exe")
        }
        if not watched:
            return

        running = self._running_process_names()
        launch_confirm = float(settings.get("launch_confirm_seconds", 3))
        exit_grace = float(settings.get("exit_grace_seconds", 10))

        # Case 1: Tracking an active auto-boosted game.
        if self._active_game:
            exe = self._active_game["exe"]
            if exe in running:
                self._exit_detected_at = None
                return
            if self._exit_detected_at is None:
                self._exit_detected_at = ts
                return
            if ts - self._exit_detected_at >= exit_grace:
                status = self.booster.get_status()
                session = status.get("session") or {}
                # Only auto-restore sessions that were auto-triggered and when auto_restore_on_exit is enabled.
                if settings.get("auto_restore_on_exit", True) and session.get("trigger", "").startswith("auto:"):
                    logger.info("Watched game exited (%s); auto-restoring apps", self._active_game["name"])
                    await self.booster.restore()
                self._active_game = None
                self._exit_detected_at = None
            return

        # Case 2: Looking for a watched game launch.
        matched_exe = next((exe for exe in watched if exe in running), None)
        if not matched_exe:
            self._candidate_game = None
            self._candidate_since = 0.0
            return

        if self._candidate_game != matched_exe:
            self._candidate_game = matched_exe
            self._candidate_since = ts
            return

        if ts - self._candidate_since >= launch_confirm:
            game = watched[matched_exe]
            self._active_game = game
            self._candidate_game = None
            self._exit_detected_at = None
            # Avoid double-boosting if the user already manually boosted.
            if not self.booster.get_status().get("active"):
                logger.info("Auto-boost triggered for %s (%s)", game["name"], matched_exe)
                await self.booster.boost(
                    profile_id=game.get("profile_id") or "gaming",
                    trigger=f"auto:{matched_exe}",
                    trigger_name=game["name"],
                )


_watcher_instance: Optional[GameWatcher] = None


def get_game_watcher() -> GameWatcher:
    global _watcher_instance
    if _watcher_instance is None:
        _watcher_instance = GameWatcher()
    return _watcher_instance
