"""Scheduled requests with several steps: storing, running, speaking, correcting and gating them."""
import asyncio
import uuid
from datetime import datetime, timedelta

import pytest
import pytest_asyncio

from src.core.assistant_helpers import (
    _validated_ai_commands,
    incomplete_command_question,
    missing_requested_actions,
    remove_unrequested_system_commands,
)
from src.database.models import ScheduledTimer
from src.execution import activity_log
from src.execution import command_executor as executor_module
from src.execution import timer_scheduler as scheduler_module
from src.execution.activity_log import current_request
from src.execution.command_executor import CommandExecutor
from src.execution.command_order import is_cutoff
from src.execution.remote_confirmation import split_commands
from src.execution.scheduled_steps import (
    SEQUENCE_TYPE, resolve_steps, step_label, step_progressive, stored_steps,
)
from src.utils.command_capabilities import command_action_error


def media(action, target="spotify", **extra):
    return {"type": "media_control", "params": {"action": action, "target": target, **extra}}


PLAY = media("play")
VOLUME = media("set_volume", volume=100)
SPEAKERS = {"type": "system_control", "params": {"action": "audio.set_output", "target": "speaker"}}
FAN_OFF = {"type": "fan_control", "params": {"control_id": "power", "target": "off"}}
LOCK = {"type": "system_command", "params": {"action": "lock"}}
SHUTDOWN = {"type": "system_command", "params": {"action": "shutdown"}}
KILL = {"type": "kill_process", "params": {"name": "notepad.exe"}}
SHELL = {"type": "shell_command", "params": {"command": "del important.txt"}}


def schedule(*steps, seconds=30):
    return {"type": "scheduled_command", "params": {"duration_seconds": seconds, "commands": list(steps)}}


# --- what a schedule resolves to ----------------------------------------------------

def test_steps_keep_spoken_order_with_the_shared_ordering_rules():
    steps, error = resolve_steps(schedule(LOCK, VOLUME, PLAY, FAN_OFF, SPEAKERS)["params"])
    assert error is None
    # volume follows play, output before playback, the power step last.
    assert steps == [SPEAKERS, PLAY, VOLUME, FAN_OFF, LOCK]


@pytest.mark.parametrize("params, expected", [
    ({"command": FAN_OFF}, [FAN_OFF]),
    ({"action": "shutdown"}, [SHUTDOWN]),
    ({"action": "play", "target": "spotify"}, [PLAY]),
    ({"action": "kill_process", "name": "notepad.exe"}, [KILL]),
    ({"action": "shell_command", "params": {"command": "del important.txt"}}, [SHELL]),
])
def test_every_older_shape_still_resolves(params, expected):
    steps, error = resolve_steps({"duration_seconds": 60, **params})
    assert error is None and steps == expected


@pytest.mark.parametrize("params", [
    {"command": FAN_OFF, "commands": [PLAY]},
    {"commands": []},
    {"commands": [PLAY, {"type": "update_timer", "params": {"timer_id": "x", "add_seconds": 5}}]},
    {"commands": [{"type": "self_termination", "params": {}}]},
    {"commands": [media("explode")]},
    {"action": "dance"},
    {},
])
def test_invalid_schedules_are_rejected(params):
    steps, error = resolve_steps({"duration_seconds": 60, **params})
    assert steps is None and error


def test_plan_validation_accepts_several_steps_and_checks_each():
    assert _validated_ai_commands([schedule(PLAY, FAN_OFF)])
    assert command_action_error(schedule(PLAY, FAN_OFF)) is None
    assert not _validated_ai_commands([schedule(PLAY, media("play_track"))])  # no query
    assert command_action_error(schedule(PLAY, media("explode")))
    both = {"type": "scheduled_command", "params": {"duration_seconds": 30, "command": PLAY, "commands": [FAN_OFF]}}
    assert not _validated_ai_commands([both]) and command_action_error(both)


def test_short_schedule_with_a_power_step_counts_as_a_cutoff():
    assert is_cutoff(schedule(FAN_OFF, LOCK, seconds=10))
    assert not is_cutoff(schedule(FAN_OFF, PLAY, seconds=10))
    assert not is_cutoff(schedule(FAN_OFF, LOCK, seconds=3600))


def test_nested_steps_count_for_requested_actions():
    plan = [schedule(PLAY, FAN_OFF)]
    assert missing_requested_actions("in 30 seconds play spotify and turn off the fan", plan) == []


def test_readable_step_names():
    assert step_label(media("play", volume=100)) == "Play Spotify at 100%"
    assert step_label(VOLUME) == "Set Spotify volume to 100%"
    assert step_label(FAN_OFF) == "Turn the fan off"
    assert step_label(LOCK) == "Lock the PC"
    assert step_label(SPEAKERS) == "Switch audio to speakers"
    assert step_label(KILL) == "Close Notepad"
    assert step_progressive(LOCK) == "locking the PC"
    assert step_progressive(SHUTDOWN) == "shutting down the PC"
    assert step_label(schedule(PLAY, FAN_OFF)) == "Play Spotify and Turn the fan off"


def test_stored_formats_all_load():
    assert stored_steps("shutdown", None) == [SHUTDOWN]
    assert stored_steps("fan_control", FAN_OFF) == [FAN_OFF]
    assert stored_steps(SEQUENCE_TYPE, {"type": SEQUENCE_TYPE, "params": {"commands": [LOCK, FAN_OFF]}}) == [FAN_OFF, LOCK]


# --- asking a specific question ------------------------------------------------------

def test_schedule_without_a_time_asks_when():
    raw = [{"type": "scheduled_command", "params": {"command": PLAY}},
           {"type": "scheduled_command", "params": {"duration_seconds": 0, "command": VOLUME}}]
    assert not _validated_ai_commands(raw)
    assert incomplete_command_question(raw).startswith("When should I do that?")


def test_missing_title_asks_what_to_play():
    assert incomplete_command_question([media("play_track")]) == "What should I play?"


def test_unknown_gap_still_asks_something_specific():
    assert incomplete_command_question([{"type": "launch_app", "params": {}}]) == "Which app should I open?"


# --- remote confirmation sees every nested step (security) -----------------------------

@pytest.mark.parametrize("dangerous", [KILL, SHELL, SHUTDOWN, {"type": "system_command", "params": {"action": "clear_recycle_bin"}}])
def test_remote_holds_a_schedule_with_any_dangerous_step(dangerous):
    safe, held = split_commands([schedule(PLAY, FAN_OFF, dangerous)])
    assert safe == [] and len(held) == 1
    assert "later" in held[0][1]


def test_remote_runs_a_schedule_of_safe_steps():
    safe, held = split_commands([schedule(PLAY, VOLUME, FAN_OFF, LOCK)])
    assert held == [] and len(safe) == 1


@pytest.mark.parametrize("params", [
    {"action": "shell_command", "params": {"command": "del important.txt"}},
    {"action": "kill_process", "name": "notepad.exe"},
    {"action": "shell_command", "command_params": {"command": "format c:"}},
])
def test_remote_holds_older_compact_shapes_that_hide_a_dangerous_step(params):
    _safe, held = split_commands([{"type": "scheduled_command", "params": {"duration_seconds": 60, **params}}])
    assert len(held) == 1


def test_remote_holds_a_schedule_it_cannot_check():
    _safe, held = split_commands([{"type": "scheduled_command", "params": {"duration_seconds": 60, "commands": "x"}}])
    assert len(held) == 1


def test_unrequested_power_step_is_dropped_from_a_schedule():
    allowed, blocked = remove_unrequested_system_commands(
        "in 30 seconds play spotify and turn off the fan", [schedule(PLAY, FAN_OFF, SHUTDOWN)])
    assert blocked == ["shutdown"]
    assert allowed[0]["params"]["commands"] == [PLAY, FAN_OFF]
    allowed, blocked = remove_unrequested_system_commands("in 30 seconds lock it", [schedule(FAN_OFF, LOCK)])
    assert blocked == [] and allowed[0]["params"]["commands"] == [FAN_OFF, LOCK]


# --- the scheduler -------------------------------------------------------------------

class FakeDb:
    def __init__(self):
        self.timers = {}

    async def create_timer(self, action, scheduled_time, duration_seconds, user_id="default",
                           conversation_id=None, command_data=None):
        timer = ScheduledTimer(id=uuid.uuid4(), action=action, scheduled_time=scheduled_time,
                               duration_seconds=duration_seconds, created_at=datetime.utcnow(),
                               status="active", user_id=user_id, command_data=command_data)
        self.timers[str(timer.id)] = timer
        return timer

    def add(self, action, command_data, seconds):
        timer = ScheduledTimer(id=uuid.uuid4(), action=action, command_data=command_data,
                               scheduled_time=datetime.utcnow() + timedelta(seconds=seconds),
                               duration_seconds=max(1, seconds), created_at=datetime.utcnow(),
                               status="active", user_id="default")
        self.timers[str(timer.id)] = timer
        return timer

    async def get_active_timers(self, user_id="default"):
        return [t for t in self.timers.values() if t.status == "active"]

    async def get_timer_by_id(self, timer_id):
        return self.timers.get(timer_id)

    async def reschedule_timer(self, timer_id, scheduled_time, duration_seconds):
        timer = self.timers.get(timer_id)
        if not timer or timer.status != "active":
            return None
        timer.scheduled_time, timer.duration_seconds = scheduled_time, duration_seconds
        return timer

    async def cancel_timer(self, timer_id):
        timer = self.timers.get(timer_id)
        if not timer or timer.status != "active":
            return False
        timer.status = "cancelled"
        return True

    async def complete_timer(self, timer_id, error_message=None):
        timer = self.timers[timer_id]
        timer.status = "failed" if error_message else "completed"
        timer.error_message = error_message
        return True


@pytest_asyncio.fixture
async def env(monkeypatch):
    db = FakeDb()
    events = []

    async def get_db():
        return db

    async def broadcast(kind, payload):
        events.append((kind, payload))

    monkeypatch.setattr(scheduler_module, "get_db_client", get_db)
    monkeypatch.setattr(scheduler_module, "broadcast_message", broadcast)
    monkeypatch.setattr(scheduler_module, "_default_announcer", None)
    scheduler = scheduler_module.TimerScheduler()
    log = []
    outcomes = {}

    async def execute(command, _conversation_id=None):
        log.append(("run", step_label(command)))
        await asyncio.sleep(0)
        ok = outcomes.get(step_label(command), True)
        return {"success": ok, "response_data": None if ok else {"message": "The fan is offline."}}

    scheduler.set_command_executor(execute)
    yield type("Env", (), {"db": db, "scheduler": scheduler, "log": log, "outcomes": outcomes, "events": events})
    await scheduler.stop()


async def fire(scheduler, timer):
    """Run a timer as if it had just come due."""
    timer.scheduled_time = datetime.utcnow() + timedelta(seconds=1.5)
    old = scheduler.active_tasks.pop(str(timer.id), None)
    if old:
        old.cancel()
        await asyncio.gather(old, return_exceptions=True)
    task = asyncio.create_task(scheduler._execute_timer(timer))
    scheduler.active_tasks[str(timer.id)] = task
    await asyncio.wait_for(task, 5)


def sequence(*steps):
    return {"type": SEQUENCE_TYPE, "params": {"commands": list(steps)}}


@pytest.mark.asyncio
async def test_every_step_runs_in_order_when_the_timer_fires(env):
    said = []

    async def announce(text):
        said.append(text)

    env.scheduler.set_announcer(announce)
    timer = env.db.add(SEQUENCE_TYPE, sequence(SPEAKERS, PLAY, VOLUME, FAN_OFF), 1)
    await fire(env.scheduler, timer)
    await asyncio.sleep(0.05)

    assert [name for _, name in env.log] == [
        "Switch audio to speakers", "Play Spotify", "Set Spotify volume to 100%", "Turn the fan off"]
    assert timer.status == "completed"
    # One start line and one result line for the whole timer.
    assert said == ["Switching audio to speakers, playing Spotify, setting Spotify volume to 100% "
                    "and turning the fan off now, as scheduled.", "Done, every scheduled step worked."]
    card = [p for kind, p in env.events if kind == "timer_event" and p["event"] == "completed"][0]["timer"]
    assert [s["state"] for s in card["steps"]] == ["done"] * 4


@pytest.mark.asyncio
async def test_one_failing_step_does_not_stop_the_rest_and_is_named(env):
    said = []

    async def announce(text):
        said.append(text)

    env.scheduler.set_announcer(announce)
    env.outcomes["Turn the fan off"] = False
    timer = env.db.add(SEQUENCE_TYPE, sequence(FAN_OFF, PLAY), 1)
    await fire(env.scheduler, timer)
    await asyncio.sleep(0.05)

    assert [name for _, name in env.log] == ["Turn the fan off", "Play Spotify"]
    assert timer.status == "failed" and "Turn the fan off" in timer.error_message
    assert said[-1] == "Turning the fan off didn't work: The fan is offline. The rest worked."


@pytest.mark.asyncio
async def test_power_step_runs_last_and_only_after_it_was_announced(env):
    order = []
    release = asyncio.Event()

    async def announce(text):
        order.append(("speaking", text.split()[0]))
        await release.wait()
        order.append(("spoken", text.split()[0]))

    async def execute(command, _conversation_id=None):
        order.append(("run", step_label(command)))
        if step_label(command) == "Turn the fan off":
            release.set()  # speech is still going while the fan step runs
        return {"success": True}

    env.scheduler.set_announcer(announce)
    env.scheduler.set_command_executor(execute)
    steps, _ = resolve_steps(schedule(LOCK, FAN_OFF)["params"])
    timer = env.db.add(SEQUENCE_TYPE, sequence(*steps), 1)
    await fire(env.scheduler, timer)

    runs = [entry for entry in order if entry[0] == "run"]
    assert runs == [("run", "Turn the fan off"), ("run", "Lock the PC")]
    assert order.index(("run", "Turn the fan off")) < order.index(("spoken", "Turning"))
    assert order.index(("spoken", "Turning")) < order.index(("run", "Lock the PC"))


@pytest.mark.asyncio
async def test_failure_is_reported_before_the_pc_shuts_down(env):
    said = []

    async def announce(text):
        said.append(text)

    env.scheduler.set_announcer(announce)
    env.outcomes["Turn the fan off"] = False
    timer = env.db.add(SEQUENCE_TYPE, sequence(FAN_OFF, SHUTDOWN), 1)
    await fire(env.scheduler, timer)
    await asyncio.sleep(0.05)

    assert env.log[-1] == ("run", "Shut down the PC")
    # Start, then the failure before the shutdown, and nothing after it.
    assert len(said) == 2 and "didn't work" in said[1]


@pytest.mark.asyncio
async def test_speech_never_delays_ordinary_steps(env):
    async def announce(_text):
        await asyncio.Event().wait()  # the user is talking: speech never finishes

    env.scheduler.set_announcer(announce)
    timer = env.db.add(SEQUENCE_TYPE, sequence(PLAY, FAN_OFF), 1)
    await fire(env.scheduler, timer)
    assert len(env.log) == 2 and timer.status == "completed"


@pytest.mark.asyncio
async def test_restart_restores_multi_step_and_older_timers_and_drops_expired(env):
    multi = env.db.add(SEQUENCE_TYPE, sequence(PLAY, FAN_OFF), 600)
    single = env.db.add("fan_control", FAN_OFF, 600)
    legacy = env.db.add("shutdown", None, 600)
    expired = env.db.add(SEQUENCE_TYPE, sequence(PLAY, LOCK), -30)

    await env.scheduler.start()

    assert set(env.scheduler.active_tasks) == {str(multi.id), str(single.id), str(legacy.id)}
    assert expired.status == "failed" and expired.error_message == "Expired during downtime"
    views = {t["id"]: t for t in await env.scheduler.get_active_timers()}
    assert [s["label"] for s in views[str(multi.id)]["steps"]] == ["Play Spotify", "Turn the fan off"]
    assert [s["label"] for s in views[str(legacy.id)]["steps"]] == ["Shut down the PC"]
    assert views[str(multi.id)]["scheduled_time"].endswith("Z")

    await fire(env.scheduler, multi)
    assert [name for _, name in env.log] == ["Play Spotify", "Turn the fan off"]


@pytest.mark.asyncio
async def test_cancel_and_update_a_multi_step_timer(env):
    timer = await env.scheduler.create_timer(SEQUENCE_TYPE, 600, command_data=sequence(PLAY, FAN_OFF))
    assert await env.scheduler.update_timer(str(timer.id), duration_seconds=30)
    assert abs(timer.remaining_seconds - 30) <= 2

    assert await env.scheduler.cancel_timer(str(timer.id))
    assert timer.status == "cancelled" and str(timer.id) not in env.scheduler.active_tasks
    events = [p["event"] for kind, p in env.events if kind == "timer_event"]
    assert events == ["scheduled", "updated", "cancelled"]
    assert env.log == []
    card = [p for kind, p in env.events if kind == "message"][0]
    assert card["kind"] == "scheduled_action" and card["timer_id"] == str(timer.id)
    assert (await env.scheduler.get_timer(str(timer.id)))["status"] == "cancelled"


@pytest.mark.asyncio
async def test_cancel_by_action_finds_a_step_inside_a_schedule(env):
    timer = await env.scheduler.create_timer(SEQUENCE_TYPE, 600, command_data=sequence(FAN_OFF, SHUTDOWN))
    assert await env.scheduler.cancel_timers_by_action("shutdown") == 1
    assert timer.status == "cancelled"


@pytest.mark.asyncio
async def test_planner_sees_readable_steps(env):
    await env.scheduler.create_timer(SEQUENCE_TYPE, 600, command_data=sequence(PLAY, FAN_OFF))
    text = await env.scheduler.describe_active_timers()
    assert "Play Spotify then Turn the fan off" in text and "2 step(s)" in text


# --- storing and correcting schedules ------------------------------------------------

@pytest_asyncio.fixture
async def executor(env, monkeypatch):
    async def no_history_db():
        raise RuntimeError("no database in tests")

    monkeypatch.setattr(executor_module, "get_db_client", no_history_db)
    instance = CommandExecutor.__new__(CommandExecutor)
    instance.timer_scheduler = env.scheduler
    return instance


async def say(executor, text, command):
    token = current_request.set(text)
    try:
        return await executor.execute(command)
    finally:
        current_request.reset(token)


@pytest.mark.asyncio
async def test_several_steps_are_stored_as_one_timer(env, executor):
    result = await say(executor, "in 30 seconds play spotify and turn off the fan", schedule(FAN_OFF, PLAY))
    assert result["success"]
    (timer,) = await env.db.get_active_timers()
    assert timer.action == SEQUENCE_TYPE
    assert stored_steps(timer.action, timer.command_data) == [FAN_OFF, PLAY]
    assert result["response_data"]["timer_id"] == str(timer.id)


@pytest.mark.asyncio
async def test_a_time_correction_moves_the_timer_instead_of_adding_one(env, executor):
    first = schedule(PLAY, VOLUME, seconds=300)
    await say(executor, "schedule spotify at 100% in five minutes", first)
    result = await say(executor, "not five minutes can you do like 30 seconds", schedule(PLAY, VOLUME, seconds=30))

    timers = await env.db.get_active_timers()
    assert len(timers) == 1 and abs(timers[0].remaining_seconds - 30) <= 2
    assert result["response_data"]["message"].startswith("Timer moved")


@pytest.mark.asyncio
async def test_also_keeps_the_existing_timer(env, executor):
    await say(executor, "play spotify in five minutes", schedule(PLAY, seconds=300))
    await say(executor, "also play spotify in 10 minutes", schedule(PLAY, seconds=600))
    assert len(await env.db.get_active_timers()) == 2


@pytest.mark.asyncio
async def test_a_correction_with_changed_steps_replaces_the_old_timer(env, executor):
    await say(executor, "play spotify in five minutes", schedule(PLAY, seconds=300))
    await say(executor, "actually play spotify at 100% and turn off the fan in 30 seconds",
              schedule(PLAY, VOLUME, FAN_OFF, seconds=30))
    (timer,) = await env.db.get_active_timers()
    assert len(stored_steps(timer.action, timer.command_data)) == 3


@pytest.mark.asyncio
async def test_unrelated_timers_are_never_touched(env, executor):
    await say(executor, "shut down in 45 minutes", {"type": "scheduled_command",
                                                     "params": {"duration_seconds": 2700, "action": "shutdown"}})
    await say(executor, "actually turn the fan off in 30 seconds", schedule(FAN_OFF))
    assert len(await env.db.get_active_timers()) == 2


def teardown_module(_module):
    activity_log.clear()


# --- the steps take effect ------------------------------------------------------------

class StubSpotify:
    def __init__(self):
        self.calls = []

    async def set_volume(self, percent, device_id=None):
        self.calls.append(("set_volume", percent))

    async def play(self, device_id=None, **_kwargs):
        self.calls.append(("play", device_id))


@pytest.mark.asyncio
async def test_play_with_a_volume_applies_the_volume():
    from src.media.media_router import MediaRouter

    router = MediaRouter.__new__(MediaRouter)
    router.spotify_client = StubSpotify()
    ok, payload = await router._apply_play_volume((True, {"message": "Starting Spotify playback."}), "play", 100)
    assert ok and router.spotify_client.calls == [("set_volume", 100)]
    assert "100%" in payload["message"]
    # Other actions, or no volume, leave the volume alone.
    await router._apply_play_volume((True, {}), "pause", 100)
    await router._apply_play_volume((True, {}), "play", None)
    assert router.spotify_client.calls == [("set_volume", 100)]


@pytest.mark.asyncio
async def test_spotify_closed_on_request_is_not_resumed_after_listening():
    from src.media.media_router import MediaRouter

    router = MediaRouter.__new__(MediaRouter)
    router.spotify_client = StubSpotify()
    router._spotify_playback_revision = 0
    state = {"spotify_was_playing": True, "spotify_device_id": "pc", "spotify_playback_revision": 0}
    router.note_spotify_closed()  # "close Spotify" ran while Aiden was listening
    await router.restore_after_listening(state)
    assert ("play", "pc") not in router.spotify_client.calls


@pytest.mark.asyncio
async def test_scheduled_line_waits_while_the_user_is_talking(monkeypatch):
    from src.core.assistant import AidenAssistant

    assistant = AidenAssistant.__new__(AidenAssistant)
    assistant._is_listening = True
    assistant._current_request_task = None
    spoken = []

    async def speak(text, wait=False, source="local"):
        spoken.append((text, wait))

    assistant._speak_async = speak
    task = asyncio.create_task(assistant._announce_scheduled("Locking the PC now, as scheduled."))
    await asyncio.sleep(0.7)
    assert spoken == []
    assistant._is_listening = False
    await asyncio.wait_for(task, 3)
    assert spoken == [("Locking the PC now, as scheduled.", True)]

    assistant._is_listening = True
    await assistant._announce_scheduled("Never said.", max_wait_seconds=0.6)
    assert len(spoken) == 1


@pytest.mark.asyncio
async def test_a_running_schedule_cannot_be_cancelled_halfway(env):
    gate = asyncio.Event()

    async def slow(command, _conversation_id=None):
        env.log.append(("run", step_label(command)))
        await gate.wait()
        return {"success": True}

    env.scheduler.set_command_executor(slow)
    timer = env.db.add(SEQUENCE_TYPE, sequence(PLAY, FAN_OFF), 1)
    timer.scheduled_time = datetime.utcnow() + timedelta(seconds=1.5)
    task = asyncio.create_task(env.scheduler._execute_timer(timer))
    env.scheduler.active_tasks[str(timer.id)] = task
    for _ in range(400):
        if env.log:
            break
        await asyncio.sleep(0.01)

    assert await env.scheduler.cancel_timer(str(timer.id)) is False
    gate.set()
    await asyncio.wait_for(task, 5)
    assert [name for _, name in env.log] == ["Play Spotify", "Turn the fan off"]
    assert timer.status == "completed"
