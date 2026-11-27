from unittest.mock import AsyncMock

import pytest

from src.core.assistant import _needs_action_repair, _validated_ai_commands
from src.execution.command_executor import CommandExecutor
from src.media.media_router import MediaRouter
from src.utils.command_capabilities import command_action_error


@pytest.mark.parametrize("kind,params", [
    ("media_control", {"action": "boost_volume", "target": "spotify"}),
    ("media_control", {"action": "play_title", "target": "spotify", "query": "Friends"}),
    ("media_control", {"action": "seek_forward", "target": "spotify"}),
    ("media_control", {"action": "play_liked_songs", "target": "youtube"}),
    ("system_control", {"action": "audio.make_louder"}),
    ("system_command", {"action": "reboot_everything"}),
    ("wake_word_control", {"action": "listen_forever"}),
    ("fan_control", {"control_id": "heater", "target": "on"}),
    ("fan_control", {"control_id": "speed", "action": "turbo"}),
    ("invented_command", {}),
    ("scheduled_command", {"duration_seconds": 60, "command": {
        "type": "media_control", "params": {"action": "boost_volume", "target": "spotify"},
    }}),
])
@pytest.mark.asyncio
async def test_unimplemented_action_is_repaired_and_never_dispatched(kind, params):
    command = {"type": kind, "params": params}
    assert command_action_error(command)
    assert _validated_ai_commands([command]) == []
    assert _needs_action_repair("Do that", {"commands": [command], "response": "Doing it."})
    executor = CommandExecutor.__new__(CommandExecutor)
    executor._handle_media_control = AsyncMock()
    executor._handle_system_control = AsyncMock()
    result = await executor.execute(command)
    assert result["success"] is False
    executor._handle_media_control.assert_not_awaited()
    executor._handle_system_control.assert_not_awaited()


@pytest.mark.asyncio
async def test_invalid_media_action_is_rejected_without_device_access():
    router = MediaRouter.__new__(MediaRouter)
    router._handle_spotify = AsyncMock()
    success, _ = await router.handle_media_command("boost_volume", target="spotify")
    assert not success
    router._handle_spotify.assert_not_awaited()


def test_known_volume_alias_is_normalized_before_ai_command_validation():
    assert _validated_ai_commands([{
        "type": "media_control", "params": {"action": "audio.set_volume", "target": "spotify", "level": 60},
    }]) == [{"type": "media_control", "params": {"action": "set_volume", "target": "spotify", "level": 60}}]
