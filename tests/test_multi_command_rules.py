"""Edge cases for running several commands from one request."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from src.core import live_state
from src.core.assistant import AidenAssistant
from src.core.assistant_helpers import command_must_finish_speech_first, missing_requested_actions
from src.execution import activity_log
from src.execution.command_executor import CommandExecutor
from src.execution.command_order import order_commands, plan_interrupted
from src.utils import config


def media(action, target="spotify", **extra):
    return {"type": "media_control", "params": {"action": action, "target": target, **extra}}


FAN_OFF = {"type": "fan_control", "params": {"operation": "off"}}
SHUTDOWN = {"type": "system_command", "params": {"action": "shutdown"}}
LOCK = {"type": "system_command", "params": {"action": "lock"}}
TIMER = {"type": "scheduled_command", "params": {"duration_seconds": 2700, "command": SHUTDOWN}}
SOON = {"type": "scheduled_command", "params": {"duration_seconds": 10, "command": SHUTDOWN}}
NOW_TIMER = {"type": "scheduled_command", "params": {"duration_seconds": 0, "command": SHUTDOWN}}
CANCEL_TIMER = {"type": "cancel_timer", "params": {}}
EXIT = {"type": "self_termination", "params": {}}
CHROME = {"type": "launch_app", "params": {"name": "chrome"}}
SPEAKERS = {"type": "system_control", "params": {"action": "audio.set_output", "target": "speaker"}}


@pytest.mark.parametrize("spoken, expected", [
    ([], []),
    ([FAN_OFF], [FAN_OFF]),
    ([CHROME, FAN_OFF], [CHROME, FAN_OFF]),                                   # spoken order kept
    ([FAN_OFF, media("play")], [FAN_OFF, media("play")]),                     # playback does not jump the queue
    ([SHUTDOWN, FAN_OFF], [FAN_OFF, SHUTDOWN]),                               # power goes last
    ([FAN_OFF, SHUTDOWN, CHROME], [FAN_OFF, CHROME, SHUTDOWN]),
    ([LOCK, SHUTDOWN, FAN_OFF], [FAN_OFF, LOCK, SHUTDOWN]),                   # two power actions keep order
    ([EXIT, FAN_OFF], [FAN_OFF, EXIT]),                                       # closing Aiden last
    ([NOW_TIMER, FAN_OFF], [FAN_OFF, NOW_TIMER]),                             # zero delay is immediate
    ([media("play"), media("set_volume", volume=60), TIMER],
     [media("play"), media("set_volume", volume=60), TIMER]),                 # long timer: spoken order
    ([TIMER, FAN_OFF], [TIMER, FAN_OFF]),
    ([SOON, FAN_OFF], [FAN_OFF, SOON]),                                       # "shut down in 10s" waits
    ([media("set_volume", volume=60), media("play")],
     [media("play"), media("set_volume", volume=60)]),                        # volume follows play
    ([media("set_volume", "jellyfin", volume=60), media("play")],
     [media("set_volume", "jellyfin", volume=60), media("play")]),            # other player untouched
    ([media("play"), SPEAKERS], [SPEAKERS, media("play")]),                   # output before playback
    ([FAN_OFF, SPEAKERS, media("play")], [FAN_OFF, SPEAKERS, media("play")]),
    ([CANCEL_TIMER, TIMER], [CANCEL_TIMER, TIMER]),                           # cancel then set stays so
    ([media("play"), CANCEL_TIMER, TIMER], [media("play"), CANCEL_TIMER, TIMER]),
])
def test_order(spoken, expected):
    assert order_commands(spoken) == expected


def test_order_never_loses_or_duplicates_a_command():
    everything = [SHUTDOWN, media("set_volume", volume=1), TIMER, EXIT, media("play"), SPEAKERS, FAN_OFF, CHROME]
    ordered = order_commands(everything)
    assert sorted(map(repr, ordered)) == sorted(map(repr, everything))


def test_delayed_timer_does_not_wait_for_speech_but_immediate_power_does():
    assert command_must_finish_speech_first(TIMER) is False
    assert command_must_finish_speech_first(NOW_TIMER) is True
    assert command_must_finish_speech_first(SOON) is True
    assert command_must_finish_speech_first(SHUTDOWN) is True


def _executor(run):
    executor = CommandExecutor.__new__(CommandExecutor)
    executor.execute = AsyncMock(side_effect=run)
    return executor


def test_a_crashing_command_does_not_drop_the_ones_after_it():
    async def run(command, conversation_id=None):
        if command["type"] == "launch_app":
            raise RuntimeError("boom")
        return {"command": command["type"], "success": True}

    results = asyncio.run(_executor(run).execute_multiple([CHROME, FAN_OFF]))

    assert [r["success"] for r in results] == [False, True]


def _assistant():
    assistant = AidenAssistant.__new__(AidenAssistant)
    assistant._plan_tasks = set()
    assistant._broadcast_assistant_message = AsyncMock()
    assistant._speak_async = AsyncMock()
    assistant._current_request_task = None
    assistant._is_listening = False
    return assistant


def test_speaking_again_finishes_remaining_commands_but_cancels_an_immediate_shutdown():
    ran = []

    async def scenario():
        release = asyncio.Event()

        async def run(command, conversation_id=None):
            if command["type"] == "media_control":
                await release.wait()
            ran.append(command["type"])
            return {"command": command["type"], "success": True}

        executor = _executor(run)
        assistant = _assistant()
        request = asyncio.create_task(
            assistant._run_plan(executor.execute_multiple([media("play"), FAN_OFF, SHUTDOWN])))
        await asyncio.sleep(0.01)
        request.cancel()                       # barge-in
        with pytest.raises(asyncio.CancelledError):
            await request
        release.set()
        await asyncio.gather(*list(assistant._plan_tasks))
        await asyncio.sleep(0.01)
        return assistant

    assistant = asyncio.run(scenario())

    assert ran == ["media_control", "fan_control"]
    assert plan_interrupted.get() is None
    assistant._broadcast_assistant_message.assert_awaited()   # says the shutdown did not run
    assistant._speak_async.assert_awaited()                   # out loud, without being asked


def test_stop_cancels_everything_still_waiting():
    ran = []

    async def scenario():
        async def run(command, conversation_id=None):
            if command["type"] == "media_control":
                await asyncio.sleep(5)
            ran.append(command["type"])
            return {"command": command["type"], "success": True}

        assistant = _assistant()
        assistant.request_immediate_stop = lambda: False
        assistant._current_request_task = asyncio.create_task(
            assistant._run_plan(_executor(run).execute_multiple([media("play"), FAN_OFF])))
        assistant._speak_tasks = set()
        await asyncio.sleep(0.01)
        try:
            await assistant.cancel_active_listening()
        except Exception:
            pass
        await asyncio.sleep(0.05)
        assert not assistant._plan_tasks

    asyncio.run(scenario())
    assert ran == []


def test_saving_a_new_key_writes_env_before_reloading(monkeypatch):
    from src.services import settings_service as service

    calls = []
    db = AsyncMock()
    monkeypatch.setattr(service, "get_db_client", AsyncMock(return_value=db))
    monkeypatch.setattr(service, "set_settings_overrides", lambda overrides: None)
    monkeypatch.setattr(service, "set_prompt_overrides", lambda prompts: None)
    monkeypatch.setattr(service, "sync_settings_to_env",
                        lambda settings: calls.append(("env", settings.groq.api_key)))
    monkeypatch.setattr(service, "reload_settings", lambda: calls.append(("reload", None)))
    monkeypatch.setattr(service, "_build_settings_payload", lambda settings, overrides: {})

    asyncio.run(service.save_settings_payload({"groq": {"api_key": "new-test-value"}}))

    assert calls == [("env", "new-test-value"), ("reload", None)]


def test_the_planner_can_see_what_ran_failed_and_was_skipped():
    activity_log.clear()

    async def scenario():
        async def run(command, conversation_id=None):
            if command["type"] == "media_control":
                return {"command": "media_control", "success": False,
                        "response_data": {"message": "no Spotify device"}}
            return {"command": command["type"], "success": True}

        flag = asyncio.Event()
        flag.set()
        token = plan_interrupted.set(flag)
        activity_log.current_request.set("play, fan off, shut down")
        try:
            await _executor(run).execute_multiple([media("play"), FAN_OFF, SHUTDOWN])
        finally:
            plan_interrupted.reset(token)

    asyncio.run(scenario())
    text = live_state.describe()

    assert "media_control action=play target=spotify: FAILED (no Spotify device)" in text
    assert "fan_control operation=off: DONE" in text
    assert "system_command action=shutdown: SKIPPED" in text
    assert 'asked as "play, fan off, shut down"' in text


def test_a_running_command_is_shown_as_running_and_stop_marks_the_rest():
    activity_log.clear()

    async def scenario():
        async def run(command, conversation_id=None):
            await asyncio.sleep(5)
            return {"command": command["type"], "success": True}

        task = asyncio.create_task(_executor(run).execute_multiple([media("play"), FAN_OFF]))
        await asyncio.sleep(0.01)
        during = activity_log.summary()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return during

    during = asyncio.run(scenario())

    assert "RUNNING" in during and "WAITING" in during
    assert activity_log.summary().count("STOPPED") == 2


@pytest.mark.parametrize("running, commands, warns", [
    (set(), [media("play")], True),
    ({"Spotify"}, [media("play")], False),
    (set(), [FAN_OFF], False),
    (set(), [media("play", "jellyfin")], False),
])
def test_says_it_is_opening_spotify_instead_of_claiming_it_plays(monkeypatch, running, commands, warns):
    monkeypatch.setattr(live_state, "_running", lambda: running)
    assert bool(live_state.slow_start_notice(commands)) is warns


@pytest.mark.parametrize("said, commands, missing", [
    ("play something at 60% volume", [media("set_volume", volume=60)], ["play"]),
    ("play on spotify and shut down in 45 minutes", [media("play"), TIMER], []),
    ("play something, volume 60 and shut down in 45 minutes", [media("play")], ["volume", "shutdown/restart/sleep/lock"]),
    ("turn off the fan and lock", [LOCK], ["fan"]),
    ("cancel the shutdown", [CANCEL_TIMER], []),
    ("pause the playback", [media("pause")], []),
    ("how do I lock a file?", [], []),
])
def test_notices_an_action_the_plan_left_out(said, commands, missing):
    assert missing_requested_actions(said, commands) == missing


def test_env_token_wins_over_a_stale_saved_copy():
    base = {"spotify": {"refresh_token": "new"}, "app": {"cloudflare_tunnel_token": "", "user_name": "a"}}
    saved = {"spotify": {"refresh_token": "old"}, "app": {"cloudflare_tunnel_token": "saved", "user_name": "b"}}
    kept = config._env_wins(base, saved)
    assert "refresh_token" not in kept["spotify"]
    assert kept["app"] == {"cloudflare_tunnel_token": "saved", "user_name": "b"}
