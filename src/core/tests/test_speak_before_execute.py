"""Speak-before-execute ordering in AidenAssistant._process_user_message (no audio, no network)."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.core import assistant as assistant_module
from src.core.assistant import (
    AidenAssistant, command_is_result_dependent, command_must_finish_speech_first, plan_can_speak_first,
)

OPEN = {"type": "launch_app", "params": {"name": "notepad.exe"}}
BATTERY = {"type": "system_control", "params": {"action": "system.battery_status"}}
LOCK = {"type": "system_command", "params": {"action": "lock"}}


class FakeTTS:
    provider = "gemini"

    def __init__(self, events):
        self.events = events
        self.spoken = []

    async def speak(self, text, source="local", tone=None):
        self.spoken.append(text)
        self.events.append(("speak_start", text))
        await asyncio.sleep(0.01)
        self.events.append(("speak_end", text))

    async def wait_until_done(self, timeout=10.0):
        self.events.append(("tts_drained", None))
        return True


def make_assistant(plan, events, results, release=None):
    a = AidenAssistant.__new__(AidenAssistant)
    a.settings = SimpleNamespace(app=SimpleNamespace(llm_provider="gemini"))
    a.user_name = "Sir"
    a._speak_tasks = set()
    a.tts = FakeTTS(events)
    llm = SimpleNamespace(chat=AsyncMock(return_value=plan))
    a._ensure_llm_client = AsyncMock(return_value=llm)
    a.context_manager = SimpleNamespace(
        get_context=AsyncMock(return_value={}),
        build_messages=AsyncMock(return_value=[]),
        update_context=AsyncMock(),
    )

    async def execute_multiple(commands, *args, **kwargs):
        events.append(("exec_start", [c["type"] for c in commands]))
        if release is not None:
            await release.wait()
        events.append(("exec_end", [c["type"] for c in commands]))
        return results(commands) if callable(results) else results

    a.executor = SimpleNamespace(execute_multiple=execute_multiple)
    return a


def plan(commands, response="Okay! <cheer> Opening it now. <chuckles>", **extra):
    return {"intent": "command", "commands": commands, "response": response, "update_context": True,
            "expecting_followup": False, "needs_context": [], "tone": "warm, playful and sleepy", **extra}


def ok(commands):
    return [{"success": True, "command": c["type"], "params": c["params"], "response_data": None} for c in commands]


def kinds(events):
    return [e[0] for e in events]


@pytest.fixture
def captured_broadcasts(monkeypatch):
    sent = []

    async def fake_broadcast(kind, payload):
        sent.append((kind, payload))

    monkeypatch.setattr("src.utils.websocket_broadcast.broadcast_message", fake_broadcast)
    return sent


def test_classification_of_result_dependent_and_cutoff_commands():
    assert command_is_result_dependent(BATTERY)
    assert command_is_result_dependent({"type": "ups_control", "params": {"action": "get_status"}})
    assert command_is_result_dependent({"type": "media_control", "params": {"action": "what_song"}})
    assert not command_is_result_dependent(OPEN)
    assert not command_is_result_dependent({"type": "fan_control", "params": {"operation": "off"}})
    assert command_must_finish_speech_first(LOCK)
    assert command_must_finish_speech_first({"type": "scheduled_command", "params": {}})
    assert not command_must_finish_speech_first(OPEN)
    base = dict(intent="command", response_text="Opening it.", expecting_followup=False, needs_context=[])
    assert plan_can_speak_first([OPEN], **base)
    assert not plan_can_speak_first([BATTERY], **base)
    assert not plan_can_speak_first([OPEN], **{**base, "needs_context": ["running_processes"]})
    assert not plan_can_speak_first([OPEN], **{**base, "response_text": "Which one?"})
    assert not plan_can_speak_first([OPEN], **{**base, "intent": "question"})
    assert not plan_can_speak_first([], **base)


@pytest.mark.asyncio
async def test_reply_is_spoken_before_slow_command_finishes(captured_broadcasts):
    events, release = [], asyncio.Event()
    a = make_assistant(plan([OPEN]), events, ok, release=release)
    run = asyncio.create_task(a._process_user_message("open notepad please", source="local"))
    for _ in range(50):
        if ("exec_start", ["launch_app"]) in events and a.tts.spoken:
            break
        await asyncio.sleep(0.01)
    assert a.tts.spoken, "reply was not spoken while the command was still running"
    assert not run.done() and ("exec_end", ["launch_app"]) not in events
    release.set()
    reply = await run
    assert kinds(events).index("speak_start") < kinds(events).index("exec_end")
    # Success: nothing more is said, and everything user-visible is clean.
    assert len(a.tts.spoken) == 1
    # Under 6 spoken words: tags only, no style bracket (the model can read a bracket aloud on short lines).
    assert "<cheer>" in a.tts.spoken[0] and "[" not in a.tts.spoken[0]
    assert reply == "Okay! Opening it now."
    texts = [p.get("content") for k, p in captured_broadcasts if k == "message" and p.get("role") == "assistant"]
    assert texts == ["Okay! Opening it now."]
    update = a.context_manager.update_context.await_args.kwargs["ai_response"]
    assert update["response"] == "Okay! Opening it now."


@pytest.mark.asyncio
async def test_failure_followup_is_spoken_after_first_utterance(captured_broadcasts):
    events = []
    failed = lambda cmds: [{"success": False, "command": "launch_app", "params": {"name": "notepad.exe"},
                            "response_data": None, "error": "boom"}]
    a = make_assistant(plan([OPEN]), events, failed)
    reply = await a._process_user_message("open notepad please", source="local")
    assert len(a.tts.spoken) == 2
    assert "couldn't open notepad.exe" in assistant_module.strip_expression(a.tts.spoken[1]).lower()
    assert "<" in a.tts.spoken[1] and "[" not in a.tts.spoken[1]  # expressionized for TTS only; short line, no bracket
    order = [e for e in events if e[0].startswith("speak")]
    assert [e[0] for e in order] == ["speak_start", "speak_end", "speak_start", "speak_end"]
    assert reply == "I couldn't open notepad.exe."
    texts = [p["content"] for k, p in captured_broadcasts if p.get("role") == "assistant"]
    assert texts == ["Okay! Opening it now.", "I couldn't open notepad.exe."]
    assert all("<" not in t for t in texts)


@pytest.mark.asyncio
async def test_result_dependent_command_waits_for_result_before_speaking(captured_broadcasts):
    events = []
    battery_result = lambda cmds: [{"success": True, "command": "system_control", "params": cmds[0]["params"],
                                    "response_data": {"message": "Battery is at 80 percent."}}]
    a = make_assistant(plan([BATTERY], response="Let me check. <short pause>"), events, battery_result)
    reply = await a._process_user_message("how is the battery", source="local")
    assert kinds(events).index("exec_end") < kinds(events).index("speak_start")
    assert reply == "Battery is at 80 percent."
    assert len(a.tts.spoken) == 1 and "Battery is at 80 percent." in assistant_module.strip_expression(a.tts.spoken[0])
    assert "<" in a.tts.spoken[0]  # code-generated text still gets expression


@pytest.mark.asyncio
async def test_power_action_runs_only_after_reply_has_finished_playing(captured_broadcasts):
    events = []
    a = make_assistant(plan([OPEN, LOCK], response="Locking up. <sigh>"), events, ok)
    await a._process_user_message("open notepad and lock the pc", source="local")
    names = [e for e in events if e[0] in {"exec_start", "tts_drained", "speak_end"}]
    assert names[0] == ("exec_start", ["launch_app"])
    lock_start = events.index(("exec_start", ["system_command"]))
    assert events.index(("tts_drained", None)) < lock_start
    assert events.index(("speak_end", a.tts.spoken[0])) < lock_start


@pytest.mark.asyncio
async def test_web_text_source_is_never_spoken(captured_broadcasts):
    events = []
    a = make_assistant(plan([OPEN]), events, ok)
    reply = await a._process_user_message("open notepad please", source="web_text")
    assert a.tts.spoken == [] and reply == "Okay! Opening it now."


BOOST = {"type": "game_booster", "params": {"action": "boost"}}
BOOSTER_STATUS = {"type": "game_booster", "params": {"action": "status"}}


def test_booster_commands_wait_for_or_follow_up_with_the_real_result():
    from src.core.assistant_helpers import plan_needs_result_after_ack
    assert plan_needs_result_after_ack([BOOST])
    assert plan_needs_result_after_ack([{"type": "game_booster", "params": {"action": "clean_memory"}}])
    assert plan_needs_result_after_ack([{"type": "game_booster", "params": {"action": "restore"}}])
    assert not plan_needs_result_after_ack([OPEN])
    assert not plan_needs_result_after_ack([{"type": "game_booster", "params": {"action": "enable_auto_boost"}}])
    assert command_is_result_dependent(BOOSTER_STATUS)  # status: speak only the result
    assert not command_is_result_dependent(BOOST)


@pytest.mark.asyncio
async def test_boost_speaks_short_ack_then_the_real_result(captured_broadcasts):
    events = []
    real = "Gaming Boost active: closed Chrome, Slack, couldn't touch Teams. Cleaned about 1.2 GB of cached memory."
    results = lambda cmds: [{"success": True, "command": "game_booster", "params": cmds[0]["params"],
                             "response_data": {"type": "game_booster", "message": real}}]
    a = make_assistant(plan([BOOST], response="Boosting now."), events, results)
    reply = await a._process_user_message("please boost my pc", source="local")
    assert len(a.tts.spoken) == 2
    assert "Boosting now" in assistant_module.strip_expression(a.tts.spoken[0])
    assert "closed Chrome, Slack" in assistant_module.strip_expression(a.tts.spoken[1])
    assert kinds(events).index("speak_start") < kinds(events).index("exec_end")
    assert reply == real


@pytest.mark.asyncio
async def test_booster_status_speaks_only_the_result(captured_broadcasts):
    events = []
    real = "Game Booster is idle. Auto-Boost is on."
    results = lambda cmds: [{"success": True, "command": "game_booster", "params": cmds[0]["params"],
                             "response_data": {"type": "game_booster", "message": real}}]
    a = make_assistant(plan([BOOSTER_STATUS], response="Checking."), events, results)
    reply = await a._process_user_message("is the booster on", source="local")
    assert [assistant_module.strip_expression(t) for t in a.tts.spoken] == [real]
    assert reply == real


SPOTIFY_PLAY = {"type": "media_control", "params": {"action": "play", "target": "spotify"}}
SHUTDOWN_TIMER = {"type": "scheduled_command", "params": {"action": "shutdown", "duration_seconds": 2700}}


@pytest.mark.asyncio
async def test_multi_command_with_spotify_speaks_planned_reply_once_without_override(captured_broadcasts):
    events = []
    planned = "Okay, opening Spotify on your speakers and launching Notepad."
    a = make_assistant(plan([SPOTIFY_PLAY, OPEN, SHUTDOWN_TIMER], response=planned), events, ok)
    reply = await a._process_user_message("play spotify on my speakers and open notepad", source="local")
    assert len(a.tts.spoken) == 1
    assert planned in assistant_module.strip_expression(a.tts.spoken[0])
    texts = [p["content"] for k, p in captured_broadcasts if k == "message" and p.get("role") == "assistant"]
    assert texts == [planned]
    assert reply == planned
    update = a.context_manager.update_context.await_args.kwargs["ai_response"]
    assert update["response"] == planned


@pytest.mark.asyncio
async def test_spotify_command_failure_still_speaks_failure_followup(captured_broadcasts):
    events = []
    failed = lambda cmds: [{"success": False, "command": "media_control", "params": cmds[0]["params"],
                            "response_data": None, "error": "no device"}]
    a = make_assistant(plan([SPOTIFY_PLAY], response="Opening Spotify to play music."), events, failed)
    reply = await a._process_user_message("play something on spotify", source="local")
    assert len(a.tts.spoken) == 2
    assert "Opening Spotify to play music." in assistant_module.strip_expression(a.tts.spoken[0])
    assert "couldn't complete that media action" in assistant_module.strip_expression(a.tts.spoken[1]).lower()
    assert "couldn't complete that media action" in reply.lower()


@pytest.mark.asyncio
async def test_spotify_plus_boost_speaks_planned_reply_then_boost_result(captured_broadcasts):
    events = []
    real = "Gaming Boost active: cleaned 1.0 GB."
    results = lambda cmds: [
        {"success": True, "command": "media_control", "params": cmds[0]["params"], "response_data": None},
        {"success": True, "command": "game_booster", "params": cmds[1]["params"],
         "response_data": {"type": "game_booster", "message": real}},
    ]
    a = make_assistant(plan([SPOTIFY_PLAY, BOOST], response="Opening Spotify and boosting your PC."), events, results)
    await a._process_user_message("play spotify and boost my pc", source="local")
    assert len(a.tts.spoken) == 2
    assert "Opening Spotify and boosting your PC." in assistant_module.strip_expression(a.tts.spoken[0])
