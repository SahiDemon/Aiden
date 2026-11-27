"""Regression tests for the second review round of Live mode."""
import asyncio

import pytest

from test_live_session import FakeGemini, Harness, NS, content
from test_live_tools import make_bridge, say
from src.live import tools
from src.live.tools import build_tool_config, requires_confirmation

SCHEDULED_MIXED = {
    "duration_seconds": 5, "action": "lock",
    "command": {"type": "system_command", "params": {"action": "sleep"}},
}


def scheduled(inner_type, inner_params):
    return {"type": "scheduled_command", "params": {"duration_seconds": 5, "command": {"type": inner_type, "params": inner_params}}}


@pytest.mark.asyncio
async def test_scheduled_command_with_both_action_and_nested_command_is_rejected():
    bridge, executor, _ = make_bridge()
    say(bridge, "lock the pc and set the fan to sleep mode")
    result = await bridge.handle("c1", "scheduled_command", SCHEDULED_MIXED)
    assert result["success"] is False and executor.calls == []


def test_nested_command_is_what_gets_gated():
    assert requires_confirmation(scheduled("system_command", {"action": "sleep"})) == "sleep the PC later"
    assert requires_confirmation(scheduled("system_command", {"action": "lock"})) is None
    shell = scheduled("shell_command", {"command": "del x"})
    assert "del x" in requires_confirmation(shell) and tools.needs_screen_confirmation(shell)


@pytest.mark.asyncio
async def test_scheduled_legacy_action_must_be_a_power_action():
    bridge, executor, _ = make_bridge()
    say(bridge, "do it in 5 minutes")
    result = await bridge.handle("c1", "scheduled_command", {"duration_seconds": 300, "action": "format_disk"})
    assert result["success"] is False and executor.calls == []


@pytest.mark.asyncio
async def test_shell_summary_shows_the_full_command_and_odd_text_is_rejected():
    bridge, executor, events = make_bridge()
    say(bridge, "run the command echo hello")
    long_command = "echo cleaning temp" + " & echo x" * 40 + " & del /q important"
    assert len(long_command) > 160
    first = await bridge.handle("c1", "shell_command", {"command": long_command})
    request = next(e for e in events if e["type"] == "confirm_request")
    assert request["summary"].endswith(long_command) and request["screen_only"] is True
    assert first["needs_confirmation"]
    hidden = "echo ok" + " " * 200 + "& del /q *"
    assert (await bridge.handle("c2", "shell_command", {"command": hidden}))["success"] is False
    assert (await bridge.handle("c3", "shell_command", {"command": "echo a" + chr(10) + "del b"}))["success"] is False
    assert executor.calls == []


@pytest.mark.asyncio
async def test_spoken_yes_never_approves_shell_or_kill_but_the_screen_button_does():
    bridge, executor, events = make_bridge()
    say(bridge, "close notepad")
    await bridge.handle("c1", "kill_process", {"name": "notepad.exe"})
    say(bridge, "yes")
    again = await bridge.handle("c2", "kill_process", {"name": "notepad.exe"})
    assert again["success"] is False and executor.calls == []
    request = next(e for e in events if e["type"] == "confirm_request")
    assert (await bridge.resolve_confirmation(request["id"], True))["approved"] is True
    assert len(executor.calls) == 1


@pytest.mark.asyncio
async def test_empty_recycle_bin_needs_confirmation():
    bridge, executor, events = make_bridge()
    say(bridge, "empty the recycle bin")
    result = await bridge.handle("c1", "system_command", {"action": "empty_recycle_bin"})
    assert result["needs_confirmation"] and executor.calls == []
    assert any(e["type"] == "confirm_request" for e in events)


@pytest.mark.asyncio
async def test_spoken_yes_tells_the_ui_the_confirmation_is_resolved():
    bridge, executor, events = make_bridge()
    say(bridge, "restart the pc")
    await bridge.handle("c1", "system_command", {"action": "restart"})
    request = next(e for e in events if e["type"] == "confirm_request")
    say(bridge, "yes")
    await bridge.handle("c2", "system_command", {"action": "restart"})
    done = [e for e in events if e["type"] == "confirm_result"]
    assert done and done[0]["id"] == request["id"] and done[0]["approved"] is True and executor.calls


def test_media_stop_is_declared():
    media = next(d for d in build_tool_config()[1]["function_declarations"] if d["name"] == "media_control")
    assert "stop" in media["parameters_json_schema"]["properties"]["action"]["enum"]


@pytest.mark.asyncio
async def test_browser_socket_failure_ends_session_without_gemini_reconnects():
    gem = FakeGemini([content(model_turn=NS(parts=[NS(inline_data=NS(data=b"\x01\x02"))]))])
    h = Harness([gem, FakeGemini([]), FakeGemini([]), FakeGemini([])])

    async def broken(_data):
        raise RuntimeError("browser socket closed")

    h.session._send_bytes = broken
    await h.session.start()
    await asyncio.wait_for(h.session.wait(), 5)
    assert h.session.ended_reason == "disconnected" and h.connect_count == 1
