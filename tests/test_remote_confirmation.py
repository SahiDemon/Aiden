from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI, Request

from src.api.access_control import AccessControlMiddleware, AccessPolicy
from src.core.assistant import AidenAssistant
from src.execution.remote_confirmation import (
    RemoteConfirmations,
    danger_summary,
    is_local_origin,
    split_commands,
)

SHELL = {"type": "shell_command", "params": {"command": "del /q C:\\x"}}
KILL = {"type": "kill_process", "params": {"name": "notepad.exe"}}
SHUTDOWN = {"type": "system_command", "params": {"action": "shutdown"}}
LAUNCH = {"type": "launch_app", "params": {"name": "notepad.exe"}}
VOLUME = {"type": "media_control", "params": {"action": "volume_up"}}
LOCK = {"type": "system_command", "params": {"action": "lock"}}
SEARCH = {"type": "shell_command", "params": {"command": 'start "" "https://www.google.com/search?q=weather+today"'}}


def test_dangerous_commands_are_held_and_safe_ones_run():
    safe, held = split_commands([LAUNCH, KILL, VOLUME, SHELL, SHUTDOWN, LOCK])
    assert safe == [LAUNCH, VOLUME, LOCK]
    assert [command for command, _ in held] == [KILL, SHELL, SHUTDOWN]
    assert held[0][1] == "close notepad.exe"


def test_scheduled_dangerous_command_is_held():
    scheduled = {"type": "scheduled_command", "params": {"command": SHELL, "delay_seconds": 60}}
    assert danger_summary(scheduled)


def test_search_fallback_is_not_held():
    assert danger_summary(SEARCH) is None


def test_search_lookalike_with_chained_command_is_held():
    chained = {"type": "shell_command", "params": {"command": 'start "" "https://www.google.com/search?q=a" & calc'}}
    assert danger_summary(chained)


def test_unclassifiable_command_fails_closed():
    assert danger_summary({"params": {}})  # no "type" at all


def test_only_explicit_loopback_is_local():
    assert is_local_origin("local")
    for origin in (None, "", "cloudflare-access", "token", "tailscale", "unauthenticated"):
        assert not is_local_origin(origin)


def test_confirmation_is_single_use():
    store = RemoteConfirmations()
    pending = store.add([(SHELL, "run this command")])
    assert store.pop(pending.id) is pending
    assert store.pop(pending.id) is None


def test_confirmation_expires():
    now = [1000.0]
    store = RemoteConfirmations(ttl=10, clock=lambda: now[0])
    pending = store.add([(KILL, "close notepad.exe")])
    assert store.pending()[0]["id"] == pending.id
    now[0] += 11
    assert store.pending() == []
    assert store.pop(pending.id) is None


def test_store_is_bounded():
    store = RemoteConfirmations()
    ids = [store.add([(KILL, "close notepad.exe")]).id for _ in range(25)]
    assert len(store.pending()) == 20
    assert store.pop(ids[0]) is None  # oldest dropped


@pytest.mark.asyncio
async def test_middleware_records_how_the_caller_got_in():
    app = FastAPI()
    app.add_middleware(AccessControlMiddleware, policy=AccessPolicy(auth_token="s3cret"))

    @app.get("/who")
    async def who(request: Request):
        return {"origin": request.scope["state"]["access_origin"]}

    async def origin(headers=None, client=("127.0.0.1", 1)):
        transport = httpx.ASGITransport(app=app, client=client)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
            return (await http.get("/who", headers=headers or {})).json()["origin"]

    assert await origin() == "local"
    assert await origin(client=("100.64.1.2", 1), headers={"Tailscale-User-Login": "me"}) == "tailscale"
    assert await origin(headers={"Cf-Ray": "x", "Authorization": "Bearer s3cret"}) == "token"


def _assistant(remote_confirm=True):
    assistant = AidenAssistant.__new__(AidenAssistant)  # skip the heavy constructor
    return assistant


@pytest.mark.asyncio
async def test_assistant_holds_dangerous_and_keeps_safe(monkeypatch):
    import src.core.assistant as module
    import src.execution.remote_confirmation as confirmations

    store = RemoteConfirmations()
    monkeypatch.setattr(confirmations, "_store", store)
    monkeypatch.setattr(module, "get_settings", lambda: SimpleNamespace(api=SimpleNamespace(remote_confirm_dangerous=True)))
    sent = AsyncMock()
    monkeypatch.setattr("src.utils.websocket_broadcast.broadcast_message", sent)

    safe, reply = await _assistant()._hold_dangerous_for_confirmation([LAUNCH, SHUTDOWN])

    assert safe == [LAUNCH]
    assert "shutdown the PC" in reply and "Approve it on your screen" in reply
    sent.assert_awaited_once()
    assert sent.await_args.args[0] == "confirmation_request"
    assert len(store.pending()) == 1


@pytest.mark.asyncio
async def test_assistant_leaves_everything_alone_when_disabled(monkeypatch):
    import src.core.assistant as module

    monkeypatch.setattr(module, "get_settings", lambda: SimpleNamespace(api=SimpleNamespace(remote_confirm_dangerous=False)))
    commands = [LAUNCH, SHUTDOWN]
    safe, reply = await _assistant()._hold_dangerous_for_confirmation(commands)
    assert safe == commands and reply is None


@pytest.mark.asyncio
async def test_assistant_passes_safe_only_plans_straight_through(monkeypatch):
    import src.core.assistant as module

    monkeypatch.setattr(module, "get_settings", lambda: SimpleNamespace(api=SimpleNamespace(remote_confirm_dangerous=True)))
    safe, reply = await _assistant()._hold_dangerous_for_confirmation([LAUNCH, VOLUME])
    assert safe == [LAUNCH, VOLUME] and reply is None


# ---- approve / cancel endpoint (through the real app and middleware) ------------

async def _decide(monkeypatch, store, confirmation_id, approved, executor, client=("127.0.0.1", 1), headers=None, credential=None):
    import src.api.server as server
    import src.core.assistant as assistant_module
    import src.execution.command_executor as executor_module
    import src.execution.remote_confirmation as confirmations

    assistant = SimpleNamespace(_broadcast_assistant_message=AsyncMock())

    async def get_assistant():
        return assistant

    monkeypatch.setattr(confirmations, "_store", store)
    monkeypatch.setattr(assistant_module, "get_assistant", get_assistant)
    monkeypatch.setattr(executor_module, "get_command_executor", lambda: executor)
    monkeypatch.setattr("src.utils.websocket_broadcast.broadcast_message", AsyncMock())
    body = {"approved": approved, **({"credential": credential} if credential else {})}
    transport = httpx.ASGITransport(app=server.app, client=client)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        return await http.post(f"/api/v1/confirmations/{confirmation_id}", json=body, headers=headers or {})


@pytest.mark.asyncio
async def test_approve_runs_exactly_the_stored_commands_once(monkeypatch):
    store = RemoteConfirmations()
    pending = store.add([(SHUTDOWN, "shutdown the PC")])
    executor = SimpleNamespace(execute_multiple=AsyncMock(return_value=[{"success": True}]))

    first = await _decide(monkeypatch, store, pending.id, True, executor)
    again = await _decide(monkeypatch, store, pending.id, True, executor)  # second tap

    assert first.status_code == 200 and first.json()["approved"] and first.json()["success"]
    executor.execute_multiple.assert_awaited_once_with([SHUTDOWN])
    assert again.status_code == 404
    executor.execute_multiple.assert_awaited_once()


@pytest.mark.asyncio
async def test_cancel_runs_nothing(monkeypatch):
    store = RemoteConfirmations()
    pending = store.add([(KILL, "close notepad.exe")])
    executor = SimpleNamespace(execute_multiple=AsyncMock())

    response = await _decide(monkeypatch, store, pending.id, False, executor)

    assert response.status_code == 200 and response.json()["approved"] is False
    executor.execute_multiple.assert_not_awaited()


@pytest.mark.asyncio
async def test_expired_confirmation_cannot_be_approved(monkeypatch):
    now = [0.0]
    store = RemoteConfirmations(ttl=5, clock=lambda: now[0])
    pending = store.add([(SHELL, "run this command")])
    now[0] = 6.0
    executor = SimpleNamespace(execute_multiple=AsyncMock())

    response = await _decide(monkeypatch, store, pending.id, True, executor)

    assert response.status_code == 404  # purged before it could run
    executor.execute_multiple.assert_not_awaited()
