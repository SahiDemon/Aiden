"""
Timer Scheduler
Manage scheduled commands (one step or several) with async task management
"""
import asyncio
import json
import time
from datetime import datetime, timedelta, timezone
from typing import Optional, Dict, List, Callable, Any, Awaitable

from src.utils.logger import get_logger
from src.database.neon_client import get_db_client
from src.database.models import ScheduledTimer
from src.execution import activity_log
from src.execution.command_order import is_cutoff
from src.execution.scheduled_steps import (
    capitalize, describe_steps, join_words, step_label, step_progressive, stored_steps,
)
from src.execution.system_controller import get_system_controller
from src.utils.websocket_broadcast import broadcast_message

logger = get_logger(__name__)

# Steps after which nothing more can be heard (the PC or Aiden is going away).
_SESSION_ENDING = {"shutdown", "restart", "sleep", "hibernate"}
_OUTCOME_KEEP_SECONDS = 6 * 3600

Announcer = Callable[[str], Awaitable[None]]


class TimerScheduler:
    """Async scheduler for persisted delayed commands and legacy power timers."""

    def __init__(self):
        self.active_tasks: Dict[str, asyncio.Task] = {}
        self.system_controller = get_system_controller()
        self._shutdown = False
        self._command_executor: Optional[Callable[[Dict[str, Any], Optional[str]], Awaitable[Dict[str, Any]]]] = None
        self._announcer: Optional[Announcer] = None
        # Recent outcomes (step results, final status), so the chat card can show them.
        self._outcomes: Dict[str, Dict[str, Any]] = {}
        self._running: set = set()

        self.action_handlers = {
            "shutdown": self.system_controller.shutdown,
            "restart": self.system_controller.restart,
            "sleep": self.system_controller.sleep,
            "hibernate": self.system_controller.hibernate,
            "lock": self.system_controller.lock_screen
        }

    def set_command_executor(
        self,
        executor: Callable[[Dict[str, Any], Optional[str]], Awaitable[Dict[str, Any]]],
    ) -> None:
        """Provide the normal command path used by delayed non-power actions."""
        self._command_executor = executor

    def set_announcer(self, announcer: Optional[Announcer]) -> None:
        """Speak a line when a timer fires. The coroutine returns once it has been said."""
        self._announcer = announcer

    async def start(self):
        """Start the timer scheduler and restore active timers"""
        logger.info("Starting timer scheduler...")

        await self._restore_active_timers()

        logger.info(f"Timer scheduler started with {len(self.active_tasks)} active timers")

    async def stop(self):
        """Stop the timer scheduler and cancel all tasks"""
        logger.info("Stopping timer scheduler...")
        self._shutdown = True

        for timer_id, task in self.active_tasks.items():
            if not task.done():
                task.cancel()
                logger.info(f"Cancelled timer task: {timer_id}")

        if self.active_tasks:
            await asyncio.gather(*self.active_tasks.values(), return_exceptions=True)

        self.active_tasks.clear()
        logger.info("Timer scheduler stopped")

    async def create_timer(
        self,
        action: str,
        duration_seconds: int,
        user_id: str = "default",
        conversation_id: Optional[str] = None,
        command_data: Optional[Dict[str, Any]] = None,
    ) -> Optional[ScheduledTimer]:
        """
        Create a new timer

        Args:
            action: Human-readable action identifier used for cancellation/UI.
            duration_seconds: Delay in seconds
            user_id: User ID
            conversation_id: Optional conversation ID
            command_data: The command (or {"type": "sequence", ...} of steps) to run.

        Returns:
            Created timer or None if failed
        """
        if command_data is None and action not in self.action_handlers:
            logger.error(f"Unknown action: {action}")
            return None

        if command_data is not None and not command_data.get("type"):
            logger.error("Scheduled command has no command type")
            return None

        if duration_seconds <= 0:
            logger.error(f"Invalid duration: {duration_seconds}")
            return None

        scheduled_time = datetime.utcnow() + timedelta(seconds=duration_seconds)

        db_client = await get_db_client()
        timer = await db_client.create_timer(
            action=action,
            scheduled_time=scheduled_time,
            duration_seconds=duration_seconds,
            user_id=user_id,
            conversation_id=conversation_id,
            command_data=command_data,
        )

        if not timer:
            logger.error("Failed to create timer in database")
            return None

        await self._schedule_timer_task(timer)

        await self._broadcast_timer_update()
        await self._broadcast_timer_event(timer, "scheduled", f"Scheduled: {self.describe_timer(timer)}.")

        logger.info(f"Created timer: {action} in {duration_seconds}s (ID: {timer.id})")
        return timer

    async def cancel_timer(self, timer_id: str) -> bool:
        """Cancel a timer by ID (not one whose steps are already running)."""
        if timer_id in self._running:
            logger.info(f"Timer {timer_id} is already running; it cannot be cancelled now")
            return False
        timer = None
        db_client = await get_db_client()
        try:
            timer = next((t for t in await db_client.get_active_timers() if str(t.id) == timer_id), None)
        except Exception:
            timer = None

        if timer_id in self.active_tasks:
            task = self.active_tasks[timer_id]
            if not task.done():
                task.cancel()
            del self.active_tasks[timer_id]

        success = await db_client.cancel_timer(timer_id)

        if success:
            logger.info(f"Cancelled timer: {timer_id}")
            if timer is not None:
                timer.status = "cancelled"
                self._remember(timer, status="cancelled")
                await self._broadcast_timer_event(timer, "cancelled", f"Cancelled: {self.describe_timer(timer)}.")
            await self._broadcast_timer_update()

        return success

    async def cancel_timers_by_action(self, action: str, user_id: str = "default") -> int:
        """Cancel active timers by command type or nested action (e.g. "shutdown")."""
        db_client = await get_db_client()
        count = 0
        wanted = str(action or "").lower()
        for timer in await db_client.get_active_timers(user_id):
            kinds = {str(timer.action).lower()}
            for step in stored_steps(timer.action, timer.command_data):
                kinds.add(str(step.get("type")).lower())
                kinds.add(str((step.get("params") or {}).get("action") or "").lower())
            if wanted in kinds and await self.cancel_timer(str(timer.id)):
                count += 1

        if count > 0:
            logger.info(f"Cancelled {count} {action} timers")

        return count

    async def update_timer(
        self,
        timer_id: str,
        duration_seconds: Optional[float] = None,
        add_seconds: Optional[float] = None,
        user_id: str = "default",
    ) -> bool:
        """Move an active timer: a new time left from now, or an offset to the current one."""
        db_client = await get_db_client()
        timer = next(
            (t for t in await db_client.get_active_timers(user_id) if str(t.id) == timer_id), None
        )
        if not timer or timer.remaining_seconds <= 0:
            return False
        if add_seconds is not None:
            duration_seconds = timer.remaining_seconds + add_seconds
        if duration_seconds is None or not 0 < duration_seconds <= 31_536_000:
            return False
        duration_seconds = int(duration_seconds)

        # Stop the old countdown completely first, so its cleanup cannot drop the new one.
        old_task = self.active_tasks.get(timer_id)
        if old_task:
            old_task.cancel()
            await asyncio.gather(old_task, return_exceptions=True)
            self.active_tasks.pop(timer_id, None)

        updated = None
        try:
            updated = await db_client.reschedule_timer(
                timer_id,
                datetime.utcnow() + timedelta(seconds=duration_seconds),
                duration_seconds,
            )
        finally:
            # On failure the original countdown resumes.
            await self._schedule_timer_task(updated or timer)
            await self._broadcast_timer_update()

        if updated:
            logger.info(f"Rescheduled timer {timer_id}: {duration_seconds}s from now")
            await self._broadcast_timer_event(updated, "updated", f"Moved: {self.describe_timer(updated)}.")
        return updated is not None

    async def describe_active_timers(self, user_id: str = "default") -> str:
        """Plain-text list of pending timers for the assistant's prompt."""
        # Every pending timer has a task, so an empty map needs no database round trip.
        timers = []
        if self.active_tasks:
            db_client = await get_db_client()
            timers = await db_client.get_active_timers(user_id)
        if not timers:
            return "No timers or scheduled actions are pending."

        lines = []
        for timer in timers:
            steps = stored_steps(timer.action, timer.command_data)
            words = " then ".join(step_label(step) for step in steps)
            detail = "; ".join(
                f"{step.get('type')} {json.dumps(step.get('params') or {})}" for step in steps
            )[:300]
            minutes, seconds = divmod(timer.remaining_seconds, 60)
            hours, minutes = divmod(minutes, 60)
            left = f"{f'{hours}h ' if hours else ''}{minutes}m {seconds}s"
            due = timer.scheduled_time.replace(tzinfo=timezone.utc).astimezone()
            lines.append(
                f"- timer_id={timer.id} | {words} | {len(steps)} step(s): {detail} | {left} left | due {due:%a %I:%M %p}"
            )
        return "\n".join(lines)

    async def cancel_all_timers(self, user_id: str = "default") -> int:
        """Cancel all active timers for a user"""
        db_client = await get_db_client()
        timers = await db_client.get_active_timers(user_id)
        count = 0

        for timer in timers:
            success = await self.cancel_timer(str(timer.id))
            if success:
                count += 1

        logger.info(f"Cancelled all {count} active timers for user {user_id}")
        if count > 0:
            await self._broadcast_timer_update()

        return count

    async def get_active_timer_objects(self, user_id: str = "default") -> List[ScheduledTimer]:
        db_client = await get_db_client()
        return list(await db_client.get_active_timers(user_id))

    async def get_active_timers(self, user_id: str = "default") -> List[Dict]:
        """Get all active timers for a user with remaining time"""
        db_client = await get_db_client()
        timers = await db_client.get_active_timers(user_id)
        return [self.timer_view(timer) for timer in timers]

    def timer_view(self, timer: ScheduledTimer) -> Dict[str, Any]:
        """The timer as the dashboard shows it: readable steps, status, and any step results."""
        timer_dict = timer.to_dict()
        timer_dict["remaining_seconds"] = timer.remaining_seconds
        timer_dict["steps"] = describe_steps(stored_steps(timer.action, timer.command_data))
        timer_dict["title"] = self.describe_timer(timer)
        outcome = self._outcomes.get(str(timer.id))
        if outcome:
            timer_dict["status"] = outcome.get("status", timer_dict.get("status"))
            for step, result in zip(timer_dict["steps"], outcome.get("results") or []):
                step.update(result)
        if timer_dict.get("scheduled_time") and not timer_dict["scheduled_time"].endswith("Z") \
                and "+" not in timer_dict["scheduled_time"]:
            # Stored in UTC without a zone; say so, so browsers convert it to local time.
            timer_dict["scheduled_time"] += "Z"
        return timer_dict

    async def get_timer(self, timer_id: str) -> Optional[Dict[str, Any]]:
        """Any timer, finished or not (for a chat card restored from history)."""
        db_client = await get_db_client()
        getter = getattr(db_client, "get_timer_by_id", None)
        try:
            timer = await getter(timer_id) if getter else None
        except Exception as exc:  # e.g. not a UUID
            logger.debug("Timer lookup failed: %s", exc)
            timer = None
        return self.timer_view(timer) if timer is not None else None

    async def _restore_active_timers(self):
        """Restore active timers from database on startup"""
        try:
            db_client = await get_db_client()
            timers = await db_client.get_active_timers()

            for timer in timers:
                # A timer that came due while Aiden was off is not run late: a
                # shutdown or a loud song at the wrong time is worse than nothing.
                if timer.remaining_seconds <= 0:
                    await db_client.complete_timer(str(timer.id), "Expired during downtime")
                    continue

                await self._schedule_timer_task(timer)

            logger.info(f"Restored {len(self.active_tasks)} active timers")

        except Exception as e:
            logger.error(f"Error restoring timers: {e}")

    async def _schedule_timer_task(self, timer: ScheduledTimer):
        """Schedule an async task for a timer"""
        if str(timer.id) in self.active_tasks:
            logger.warning(f"Timer {timer.id} already scheduled")
            return

        task = asyncio.create_task(self._execute_timer(timer))
        self.active_tasks[str(timer.id)] = task

    async def _execute_timer(self, timer: ScheduledTimer):
        """Execute a timer task"""
        try:
            remaining = timer.remaining_seconds

            if remaining <= 0:
                logger.warning(f"Timer {timer.id} already expired")
                return

            logger.info(f"Timer {timer.id} will execute {timer.action} in {remaining}s")

            await asyncio.sleep(remaining)

            # Check if cancelled during sleep
            if self._shutdown:
                return

            # From here on the timer is running, not pending: a cancel must not
            # interrupt it halfway through its steps.
            self.active_tasks.pop(str(timer.id), None)
            self._running.add(str(timer.id))
            self._remember(timer, status="running")
            await self._broadcast_timer_event(timer, "fired", f"Running: {self.describe_timer(timer)}.")
            success, error_msg = await self._run_timer_action(timer)
            await self._complete_timer(timer, error_msg if not success else None)
            timer.status = "completed" if success else "failed"
            timer.error_message = None if success else error_msg
            self._remember(timer, status=timer.status)
            if success:
                logger.info(f"Timer {timer.id} executed successfully: {timer.action}")
                await self._broadcast_timer_event(timer, "completed", f"Done: {self.describe_timer(timer)}.")
            else:
                logger.error(error_msg)
                await self._broadcast_timer_event(timer, "failed", error_msg or "A scheduled step failed.")

        except asyncio.CancelledError:
            logger.info(f"Timer {timer.id} was cancelled")
        except Exception as e:
            error_msg = f"Unexpected error in timer {timer.id}: {str(e)}"
            logger.error(error_msg)
            await self._complete_timer(timer, error_msg)
            timer.status = "failed"
            self._remember(timer, status="failed")
            await self._broadcast_timer_event(timer, "failed", error_msg)
        finally:
            timer_id = str(timer.id)
            self._running.discard(timer_id)
            if self.active_tasks.get(timer_id) is asyncio.current_task():
                del self.active_tasks[timer_id]

            await self._broadcast_timer_update()

    async def _complete_timer(self, timer: ScheduledTimer, error_message: Optional[str] = None):
        """Mark timer as completed in database"""
        try:
            db_client = await get_db_client()
            await db_client.complete_timer(str(timer.id), error_message)
        except Exception as e:
            logger.error(f"Error completing timer {timer.id}: {e}")

    def _ensure_executor(self):
        if not self._command_executor:
            # Timers restored on startup may become due before the
            # first interactive command initializes the executor.
            from src.execution.command_executor import get_command_executor
            self.set_command_executor(get_command_executor().execute)
        return self._command_executor

    async def _run_timer_action(self, timer: ScheduledTimer) -> tuple[bool, Optional[str]]:
        """Run every step of a timer in order, saying what happens; (success, error)."""
        if not timer.command_data:
            return await self._run_legacy_power(timer)

        steps = stored_steps(timer.action, timer.command_data)
        results = await self._run_steps(timer, steps)
        failed = [(step, result) for step, result in zip(steps, results) if not result.get("ok")]
        if not failed:
            return True, None
        parts = [f"{step_label(step)} ({result.get('detail') or 'failed'})" for step, result in failed]
        return False, "Failed: " + "; ".join(parts)

    async def _run_legacy_power(self, timer: ScheduledTimer) -> tuple[bool, Optional[str]]:
        """Older compact power timers (no command data) call the system controller directly."""
        steps = stored_steps(timer.action, None)
        handler = self.action_handlers.get(timer.action)
        if not handler:
            return False, f"Unknown action: {timer.action}"
        await self._say_before_cutoff(self._start_line(steps))
        try:
            success = await handler()
        except Exception as exc:
            success = False
            error = f"Error executing {timer.action}: {exc}"
        else:
            error = None if success else f"Action {timer.action} failed"
        if not success:
            self._announce(f"{capitalize(step_progressive(steps[0]))} didn't work.")
        return success, error

    async def _run_steps(self, timer: ScheduledTimer, steps: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Run the steps in order. Speech never delays a step, except a step that ends the session."""
        execute = self._ensure_executor()
        entries = []
        for step in steps:
            token = activity_log.current_request.set("scheduled earlier")
            try:
                entries.append(activity_log.add(step))
            finally:
                activity_log.current_request.reset(token)
        start = self._announce(self._start_line(steps))
        results: List[Dict[str, Any]] = []
        reported_early = False
        for index, (step, entry) in enumerate(zip(steps, entries)):
            if is_cutoff(step):
                # The user must hear what is about to happen before the PC locks or goes off.
                if start is not None:
                    await asyncio.wait([start])
                    start = None
                if any(not r["ok"] for r in results) and not reported_early:
                    await self._say_before_cutoff(self._result_line(steps[:index], results))
                    reported_early = True
            activity_log.mark(entry, "running")
            try:
                outcome = await execute(step, timer.conversation_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # one broken step must not drop the rest
                logger.error("Scheduled step crashed: %s", exc, exc_info=True)
                outcome = {"success": False, "error": str(exc)}
            ok = bool(outcome.get("success"))
            detail = _outcome_detail(outcome)
            activity_log.mark(entry, "done" if ok else "failed", detail)
            results.append({"ok": ok, "state": "done" if ok else "failed", "detail": "" if ok else detail})
            self._remember(timer, status="running", results=results)
            await self._broadcast_timer_event(timer, "progress", f"{step_label(step)}: {'done' if ok else 'failed'}.")

        ended = any(is_cutoff(step) and r["ok"] and _power_action(step) in _SESSION_ENDING
                    for step, r in zip(steps, results))
        failed_after_report = any(not r["ok"] for step, r in zip(steps, results) if is_cutoff(step))
        if not ended and (not reported_early or failed_after_report):
            self._announce(self._result_line(steps, results))
        return results

    # --- speech ----------------------------------------------------------------

    @staticmethod
    def _start_line(steps: List[Dict[str, Any]]) -> str:
        return f"{capitalize(join_words([step_progressive(step) for step in steps]))} now, as scheduled."

    @staticmethod
    def _result_line(steps: List[Dict[str, Any]], results: List[Dict[str, Any]]) -> str:
        failed = [(step, r) for step, r in zip(steps, results) if not r["ok"]]
        if not failed:
            return "Done." if len(steps) == 1 else "Done, every scheduled step worked."
        names = join_words([step_progressive(step) for step, _ in failed])
        reasons = "; ".join(r["detail"].rstrip(". ") for _, r in failed if r.get("detail"))[:160]
        line = f"{capitalize(names)} didn't work{f': {reasons}' if reasons else ''}."
        if len(failed) < len(steps):
            line += " The rest worked."
        return line

    def _announce(self, text: str) -> Optional[asyncio.Task]:
        """Start saying a line without holding up the steps. None when nothing can speak."""
        announcer = self._announcer or _default_announcer
        if announcer is None or not text:
            return None
        try:
            return asyncio.create_task(self._safe_announce(announcer, text))
        except RuntimeError:
            return None

    async def _say_before_cutoff(self, text: str) -> None:
        task = self._announce(text)
        if task is not None:
            await asyncio.wait([task])

    @staticmethod
    async def _safe_announce(announcer: Announcer, text: str) -> None:
        try:
            await announcer(text)
        except Exception as exc:
            logger.warning("Could not say the scheduled-action line: %s", exc)

    # --- dashboard ---------------------------------------------------------------

    @staticmethod
    def describe_timer(timer: ScheduledTimer) -> str:
        return join_words([step_label(step) for step in stored_steps(timer.action, timer.command_data)])

    # Older name kept for callers outside this module.
    _describe_timer = describe_timer

    def _remember(self, timer: ScheduledTimer, *, status: str, results: Optional[List[Dict[str, Any]]] = None) -> None:
        now = time.time()
        for key in [k for k, v in self._outcomes.items() if now - v["at"] > _OUTCOME_KEEP_SECONDS]:
            self._outcomes.pop(key, None)
        entry = self._outcomes.setdefault(str(timer.id), {"at": now})
        entry.update(status=status, at=now)
        if results is not None:
            entry["results"] = [dict(r) for r in results]

    async def _broadcast_timer_event(self, timer: ScheduledTimer, event: str, message: str) -> None:
        """Tell connected clients about a timer's lifecycle; the chat shows it as one live card."""
        view = self.timer_view(timer)
        payload = {"event": event, "timer": view, "message": message}
        try:
            await broadcast_message("timer_event", payload)
            if event == "scheduled":
                await broadcast_message("message", {
                    "role": "assistant",
                    "kind": "scheduled_action",
                    "timer_id": view["id"],
                    "timer": view,
                    "content": message,
                    "timestamp": datetime.now().isoformat(),
                })
        except Exception as exc:
            logger.error(f"Error broadcasting timer event: {exc}")

    async def _broadcast_timer_update(self):
        """Broadcast timer updates to connected clients"""
        try:
            timers = await self.get_active_timers()
            await broadcast_message("timer_update", {"timers": timers})
        except Exception as e:
            logger.error(f"Error broadcasting timer update: {e}")


def _power_action(step: Dict[str, Any]) -> str:
    if step.get("type") == "system_command":
        return str((step.get("params") or {}).get("action") or "").lower()
    return "exit" if step.get("type") in {"self_termination", "restart_application"} else ""


def _outcome_detail(outcome: Dict[str, Any]) -> str:
    data = outcome.get("response_data")
    if isinstance(data, dict) and data.get("message"):
        return str(data["message"])[:120]
    if isinstance(data, str) and data:
        return data[:120]
    return str(outcome.get("error") or "")[:120]


_timer_scheduler: Optional[TimerScheduler] = None
# The assistant's voice, registered at start-up; used by any scheduler without its own.
_default_announcer: Optional[Announcer] = None


def register_announcer(announcer: Optional[Announcer]) -> None:
    """Let fired timers speak through the assistant (which knows when the user is talking)."""
    global _default_announcer
    _default_announcer = announcer


async def get_timer_scheduler() -> TimerScheduler:
    """Get or create global timer scheduler"""
    global _timer_scheduler
    if _timer_scheduler is None:
        _timer_scheduler = TimerScheduler()
        await _timer_scheduler.start()
    return _timer_scheduler


async def stop_timer_scheduler():
    """Stop global timer scheduler"""
    global _timer_scheduler
    if _timer_scheduler:
        await _timer_scheduler.stop()
        _timer_scheduler = None
