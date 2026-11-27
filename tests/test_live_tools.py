import pytest

from src.live import tools
from src.live.tools import ToolBridge, build_tool_config, describe_call, requires_confirmation, to_command


class FakeExecutor:
    def __init__(self):
        self.calls = []

    async def execute(self, command, conversation_id=None):
        self.calls.append(command)
        return {"success": True, "command": command["type"], "params": command["params"], "response_data": None, "error": None}


def make_bridge():
    events = []

    async def notify(event):
        events.append(event)

    executor = FakeExecutor()

    async def resolver(name):  # stands in for alias table + installed apps; unresolved names return None
        known = {"notepad", "notepad.exe", "spotify", "calculator", "visual studio code", "7-zip file manager", "some steam game"}
        if name.lower().startswith("steam://run/"):
            return name
        return name.lower() if name.lower() in known else None

    bridge = ToolBridge(notify, executor_factory=lambda: executor, app_resolver=resolver)
    return bridge, executor, events


def say(bridge, text):
    bridge.add_user_text(text)
    bridge.end_user_turn()


def test_every_executor_command_type_has_a_live_tool():
    declared = {d["name"] for d in build_tool_config()[1]["function_declarations"]}
    executor_types = {
        "launch_app", "kill_process", "system_command", "system_control", "scheduled_command", "cancel_timer",
        "fan_control", "media_control", "wake_word_control", "ups_control", "shell_command",
        "self_termination", "restart_application",
    }
    assert executor_types <= declared
    assert {"get_pc_context", "get_active_timers", "get_current_time"} <= declared
    assert {"google_search": {}} in build_tool_config()


def test_async_behavior_only_for_models_that_support_it():
    assert all(d.get("behavior") == "NON_BLOCKING" for d in build_tool_config(True)[1]["function_declarations"])
    assert all("behavior" not in d for d in build_tool_config(False)[1]["function_declarations"])


def test_describe_call_labels_are_friendly():
    assert describe_call("launch_app", {"name": "notepad.exe"}) == "Opening notepad"


@pytest.mark.asyncio
async def test_launch_app_executes_immediately_without_confirmation():
    bridge, executor, events = make_bridge()
    say(bridge, "open notepad")
    result = await bridge.handle("c1", "launch_app", {"name": "notepad.exe"})
    assert result["success"] is True
    assert executor.calls == [{"type": "launch_app", "params": {"name": "notepad.exe"}}]
    assert [e["status"] for e in events if e["type"] == "tool"] == ["running", "done"]


@pytest.mark.asyncio
async def test_invalid_call_is_rejected_before_execution():
    bridge, executor, _ = make_bridge()
    result = await bridge.handle("c1", "launch_app", {})
    assert result["success"] is False and executor.calls == []


@pytest.mark.asyncio
async def test_unrequested_shutdown_is_blocked_by_assistant_guard():
    bridge, executor, events = make_bridge()
    say(bridge, "what's the weather like")
    result = await bridge.handle("c1", "system_command", {"action": "shutdown"})
    assert result["success"] is False and "did not ask" in result["error"]
    assert executor.calls == [] and not [e for e in events if e["type"] == "confirm_request"]


@pytest.mark.asyncio
async def test_shutdown_needs_confirmation_then_spoken_yes_executes():
    bridge, executor, events = make_bridge()
    say(bridge, "shut down the computer")
    first = await bridge.handle("c1", "system_command", {"action": "shutdown"})
    assert first["needs_confirmation"] is True and executor.calls == []
    assert any(e["type"] == "confirm_request" for e in events)
    say(bridge, "yes go ahead")
    second = await bridge.handle("c2", "system_command", {"action": "shutdown"})
    assert second["success"] is True and len(executor.calls) == 1


@pytest.mark.asyncio
async def test_model_cannot_self_confirm_without_user_yes():
    bridge, executor, _ = make_bridge()
    say(bridge, "shut down the computer")
    await bridge.handle("c1", "system_command", {"action": "shutdown"})
    again = await bridge.handle("c2", "system_command", {"action": "shutdown"})
    assert again["success"] is False and executor.calls == []


@pytest.mark.asyncio
async def test_spoken_no_does_not_execute():
    bridge, executor, _ = make_bridge()
    say(bridge, "restart the pc")
    await bridge.handle("c1", "system_command", {"action": "restart"})
    say(bridge, "no don't")
    result = await bridge.handle("c2", "system_command", {"action": "restart"})
    assert result["success"] is False and executor.calls == []


@pytest.mark.asyncio
async def test_ui_confirm_button_executes_pending_command():
    bridge, executor, events = make_bridge()
    say(bridge, "close notepad")
    await bridge.handle("c1", "kill_process", {"name": "notepad.exe"})
    request = next(e for e in events if e["type"] == "confirm_request")
    outcome = await bridge.resolve_confirmation(request["id"], True)
    assert outcome["approved"] is True and executor.calls[0]["type"] == "kill_process"
    assert await bridge.resolve_confirmation(request["id"], True) is None  # single use


@pytest.mark.asyncio
async def test_ui_cancel_does_not_execute():
    bridge, executor, events = make_bridge()
    say(bridge, "close notepad")
    await bridge.handle("c1", "kill_process", {"name": "notepad.exe"})
    request = next(e for e in events if e["type"] == "confirm_request")
    outcome = await bridge.resolve_confirmation(request["id"], False)
    assert outcome["approved"] is False and executor.calls == []


@pytest.mark.asyncio
async def test_duplicate_call_id_runs_once():
    bridge, executor, _ = make_bridge()
    say(bridge, "open notepad")
    await bridge.handle("c1", "launch_app", {"name": "notepad.exe"})
    await bridge.handle("c1", "launch_app", {"name": "notepad.exe"})
    assert len(executor.calls) == 1


@pytest.mark.asyncio
async def test_lock_and_delayed_fan_timer_need_no_confirmation():
    bridge, executor, _ = make_bridge()
    say(bridge, "lock the pc and turn off the fan in 5 minutes")
    assert (await bridge.handle("a", "system_command", {"action": "lock"}))["success"]
    nested = {"duration_seconds": 300, "command": {"type": "fan_control", "params": {"control_id": "power", "target": "off"}}}
    assert (await bridge.handle("b", "scheduled_command", nested))["success"]
    assert len(executor.calls) == 2


def test_requires_confirmation_matrix():
    assert requires_confirmation(to_command("system_command", {"action": "lock"})) is None
    assert requires_confirmation(to_command("system_command", {"action": "hibernate"}))
    assert requires_confirmation(to_command("kill_process", {"name": "x.exe"}))
    assert requires_confirmation(to_command("shell_command", {"command": "dir"}))
    assert requires_confirmation(to_command("self_termination", {}))
    assert requires_confirmation(to_command("scheduled_command", {"duration_seconds": 60, "action": "shutdown"}))
    assert requires_confirmation(to_command("launch_app", {"name": "a.exe"})) is None


@pytest.mark.asyncio
async def test_yes_to_one_shell_command_does_not_approve_a_different_one():
    bridge, executor, _ = make_bridge()
    say(bridge, "run the command dir")
    await bridge.handle("c1", "shell_command", {"command": "dir"})
    say(bridge, "yes")
    other = await bridge.handle("c2", "shell_command", {"command": "rmdir /s /q userdata"})
    assert other["success"] is False and executor.calls == []


@pytest.mark.parametrize("text,expected", [
    ("sure, open spotify instead", False), ("yes, I mean the other one", False), ("yes and what's the weather", False),
    ("yes", True), ("yeah go ahead", True), ("yes please do it", True), ("sure", True),
    ("I'm not sure", False), ("is it safe to do it", False), ("wait, no", False),
    ("yes but actually wait for me to finish saving my work first", False), ("", False),
])
def test_is_clear_yes(text, expected):
    assert tools.is_clear_yes(text) is expected


def test_shell_confirmation_names_the_exact_command():
    summary = requires_confirmation(to_command("shell_command", {"command": "del file.txt"}))
    assert "del file.txt" in summary
