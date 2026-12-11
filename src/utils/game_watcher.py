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
        # Crash/restart recovery: drop stale records (processes gone, apps already back) first.
        try:
            await self.booster.reconcile_session()
        except Exception as exc:
            logger.warning("Boost session reconcile failed: %s", exc)
        while self._running:
            try:
                await self.poll_once()
                await self._maybe_auto_clean()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("GameWatcher poll error: %s", exc)
            await asyncio.sleep(self.poll_interval)

    async def _maybe_auto_clean(self) -> None:
        """Optional: clean memory when usage crosses `auto_clean_threshold_percent` (0 = off).

        Only runs when Aiden is already elevated (a background trigger must never raise a UAC prompt)
        and at most once every 10 minutes.
        """
        settings = self.booster.get_config().get("settings") or {}
        try:
            threshold = float(settings.get("auto_clean_threshold_percent") or 0)
        except (TypeError, ValueError):
            return
        if threshold <= 0:
            return
        ts = time.monotonic()
        if ts - getattr(self, "_last_auto_clean", -1e9) < 600:
            return
        if not self.booster.win32.is_elevated() or psutil.virtual_memory().percent < threshold:
            return
        self._last_auto_clean = ts
        await self.booster.clean_memory(trigger="auto_threshold")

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

        # Process enumeration takes 50-500 ms; keep it off the event loop so the API stays responsive.
        running = await asyncio.to_thread(self._running_process_names)
        launch_confirm = float(settings.get("launch_confirm_seconds", 3))
        exit_grace = float(settings.get("exit_grace_seconds", 10))

        # After an Aiden restart mid-game we lose _active_game; re-adopt the auto session from disk
        # so it still gets restored when that game exits (instead of staying boosted forever).
        if not self._active_game:
            session = self.booster.get_status().get("session") or {}
            trigger = str(session.get("trigger") or "")
            if trigger.startswith("auto:"):
                exe = trigger.split("auto:", 1)[1].lower()
                self._active_game = watched.get(exe) or {"exe": exe, "name": session.get("trigger_name") or exe}
                self._candidate_game = None
                self._exit_detected_at = None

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
                game = self._active_game
                # Clear first so a slow/failed restore can't fire twice on the next tick.
                self._active_game = None
                self._exit_detected_at = None
                # Only auto-restore the session THIS game triggered (never a manual one the user started).
                if (
                    settings.get("auto_restore_on_exit", True)
                    and str(session.get("trigger") or "") == f"auto:{exe}"
                ):
                    logger.info("Watched game exited (%s); auto-restoring apps", game.get("name", exe))
                    try:
                        await self.booster.restore()
                    except Exception as exc:
                        logger.warning("Auto-restore after %s failed: %s", exe, exc)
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
