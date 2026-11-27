import asyncio
import uuid
from datetime import datetime, timedelta

import pytest
import pytest_asyncio

from src.core.assistant import _validated_ai_commands
from src.database.models import ScheduledTimer
from src.execution import command_executor as executor_module
from src.execution import timer_scheduler as scheduler_module
from src.execution.command_executor import CommandExecutor
from src.live import tools as live_tools
from src.utils.command_capabilities import command_action_error


class FakeDb:
    def __init__(self):
        self.timers = {}

    async def create_timer(self, action, scheduled_time, duration_seconds, user_id="default",
                           conversation_id=None, command_data=None):
        timer = ScheduledTimer(
            id=uuid.uuid4(), action=action, scheduled_time=scheduled_time,
            duration_seconds=duration_seconds, created_at=datetime.utcnow(),
            status="active", user_id=user_id, command_data=command_data,
        )
        self.timers[str(timer.id)] = timer
        return timer

    async def get_active_timers(self, user_id="default"):
        return [t for t in self.timers.values() if t.status == "active"]

    async def reschedule_timer(self, timer_id, scheduled_time, duration_seconds):
        timer = self.timers.get(timer_id)
        if not timer or timer.status != "active":
            return None
        timer.scheduled_time = scheduled_time
        timer.duration_seconds = duration_seconds
        return timer

    async def cancel_timer(self, timer_id):
        timer = self.timers.get(timer_id)
        if not timer or timer.status != "active":
            return False
        timer.status = "cancelled"
        return True

    async def complete_timer(self, timer_id, error_message=None):
        self.timers[timer_id].status = "failed" if error_message else "completed"
        return True


@pytest_asyncio.fixture
async def scheduler(monkeypatch):
    db = FakeDb()

    async def get_db():
        return db

    async def broadcast(*_args, **_kwargs):
        return None

    monkeypatch.setattr(scheduler_module, "get_db_client", get_db)
    monkeypatch.setattr(scheduler_module, "broadcast_message", broadcast)
    instance = scheduler_module.TimerScheduler()
    instance.db = db
    yield instance
    await instance.stop()


async def shutdown_timer(scheduler, seconds=600):
    return await scheduler.create_timer(
        action="system_command", duration_seconds=seconds,
        command_data={"type": "system_command", "params": {"action": "shutdown"}},
    )


@pytest.mark.asyncio
async def test_timer_context_lists_active_timers_with_id_and_time_left(scheduler):
    timer = await shutdown_timer(scheduler, 2490)
    text = await scheduler.describe_active_timers()
    assert str(timer.id) in text
    assert "shutdown" in text
    assert "41m" in text


@pytest.mark.asyncio
async def test_timer_context_says_none_when_nothing_scheduled(scheduler):
    assert "No timers" in await scheduler.describe_active_timers()


@pytest.mark.asyncio
@pytest.mark.parametrize("change, expected", [
    ({"duration_seconds": 120}, 120),
    ({"add_seconds": 300}, 900),
    ({"add_seconds": -300}, 300),
])
async def test_timer_update_moves_the_due_time(scheduler, change, expected):
    timer = await shutdown_timer(scheduler)
    old_task = scheduler.active_tasks[str(timer.id)]
    await asyncio.sleep(0)

    assert await scheduler.update_timer(str(timer.id), **change)

    assert abs(timer.remaining_seconds - expected) <= 2
    new_task = scheduler.active_tasks[str(timer.id)]
    assert new_task is not old_task and old_task.done() and not new_task.done()
    assert timer.status == "active"


@pytest.mark.asyncio
@pytest.mark.parametrize("change", [{"add_seconds": -601}, {"duration_seconds": 0}, {}])
async def test_timer_update_rejects_a_time_in_the_past(scheduler, change):
    timer = await shutdown_timer(scheduler)
    task = scheduler.active_tasks[str(timer.id)]

    assert not await scheduler.update_timer(str(timer.id), **change)

    assert scheduler.active_tasks[str(timer.id)] is task
    assert abs(timer.remaining_seconds - 600) <= 2


@pytest.mark.asyncio
async def test_timer_update_rejects_unknown_id(scheduler):
    assert not await scheduler.update_timer(str(uuid.uuid4()), duration_seconds=60)


@pytest.mark.asyncio
async def test_timer_cancel_by_power_action_finds_nested_system_command(scheduler):
    timer = await shutdown_timer(scheduler)
    assert await scheduler.cancel_timers_by_action("shutdown") == 1
    assert timer.status == "cancelled"


@pytest.mark.asyncio
async def test_timer_update_command_runs_through_executor(scheduler, monkeypatch):
    # Command history must not reach the real database.
    async def no_history_db():
        raise RuntimeError("no database in tests")

    monkeypatch.setattr(executor_module, "get_db_client", no_history_db)
    timer = await shutdown_timer(scheduler)
    executor = CommandExecutor.__new__(CommandExecutor)
    executor.timer_scheduler = scheduler

    result = await executor.execute(
        {"type": "update_timer", "params": {"timer_id": str(timer.id), "add_seconds": 60}}
    )

    assert result["success"]
    assert abs(timer.remaining_seconds - 660) <= 2


@pytest.mark.parametrize("params, valid", [
    ({"timer_id": "abc", "duration_seconds": 60}, True),
    ({"timer_id": "abc", "add_seconds": -60}, True),
    ({"timer_id": "abc"}, False),
    ({"duration_seconds": 60}, False),
    ({"timer_id": "abc", "duration_seconds": 60, "add_seconds": 60}, False),
])
def test_timer_update_plan_validation(params, valid):
    command = {"type": "update_timer", "params": params}
    assert command_action_error(command) is None
    assert bool(_validated_ai_commands([command])) is valid


def test_timer_update_cannot_be_scheduled():
    nested = {"type": "update_timer", "params": {"timer_id": "abc", "add_seconds": 60}}
    assert command_action_error(
        {"type": "scheduled_command", "params": {"duration_seconds": 60, "command": nested}}
    )


@pytest.mark.parametrize("command", [
    {"type": "update_timer", "params": {"timer_id": str(uuid.uuid4()), "add_seconds": -60}},
    {"type": "cancel_timer", "params": {"timer_id": str(uuid.uuid4())}},
])
def test_timer_live_tools_accept_a_timer_id(command):
    assert command["type"] in live_tools.tool_names()
    assert live_tools.check_command(command) is None
