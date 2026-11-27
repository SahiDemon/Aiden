"""Spoken goodbyes must finish before a power action runs (Gemini speak() returns when queued)."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.utils import media_idle_monitor as idle_module
from src.utils import ups_handler as ups_module


class SlowTTS:
    """speak() returns immediately (queued); the audio 'finishes' later, like streaming."""

    def __init__(self, events):
        self.events = events
        self.finished = False

    async def play_sound(self, name):
        self.events.append(("sound", name))

    async def speak(self, text, source="local"):
        self.events.append(("speak", text))
        self.finished = False

        async def finish():
            await asyncio.sleep(0.05)
            self.finished = True
            self.events.append(("speech_finished", None))

        asyncio.create_task(finish())

    async def wait_until_done(self, timeout=10.0):
        while not self.finished:
            await asyncio.sleep(0.01)
        return True


@pytest.mark.asyncio
async def test_ups_forced_shutdown_waits_for_goodbye_before_shutting_down():
    events = []
    handler = ups_module.UPSEventHandler.__new__(ups_module.UPSEventHandler)
    handler.tts = SlowTTS(events)
    handler.shutdown_task = None
    handler.waiting_for_response = False

    async def execute_shutdown(delay=0):
        events.append(("shutdown", delay))

    handler._execute_shutdown = execute_shutdown
    await handler.handle_shutdown_request(force=True, reason="timeout")
    names = [e[0] for e in events]
    assert names.index("speech_finished") < names.index("shutdown")
    spoken = [e[1] for e in events if e[0] == "speak"][0]
    assert "Sir" not in spoken and "Goodbye" in spoken


@pytest.mark.asyncio
async def test_ups_does_not_hang_forever_when_speech_never_finishes(monkeypatch):
    handler = ups_module.UPSEventHandler.__new__(ups_module.UPSEventHandler)
    handler.tts = SimpleNamespace(wait_until_done=AsyncMock(return_value=False))
    monkeypatch.setattr(ups_module.asyncio, "sleep", AsyncMock())
    await handler._wait_for_speech(timeout=0.1)  # returns despite the timeout result
    handler.tts = SimpleNamespace(wait_until_done=AsyncMock(side_effect=RuntimeError("tts gone")))
    await handler._wait_for_speech(timeout=0.1)


@pytest.mark.asyncio
async def test_idle_shutdown_waits_for_goodnight_before_running_shutdown(monkeypatch):
    events = []
    tts = SlowTTS(events)
    monitor = idle_module.MediaIdleMonitor.__new__(idle_module.MediaIdleMonitor)
    monitor.running = True
    monitor._warning_triggered = True
    monitor.get_idle_time_seconds = lambda: 9999.0
    monkeypatch.setattr(idle_module, "get_tts_engine", lambda: tts)
    monkeypatch.setattr(idle_module, "get_settings", lambda: SimpleNamespace(
        app=SimpleNamespace(media_idle_shutdown_enabled=True)))
    real_sleep = asyncio.sleep

    async def fast_sleep(seconds, *a, **k):
        await real_sleep(0 if seconds >= 1 else seconds)

    monkeypatch.setattr(idle_module.asyncio, "sleep", fast_sleep)
    monkeypatch.setattr(idle_module.subprocess, "run", lambda cmd, **k: events.append(("shutdown", cmd)))
    await monitor._trigger_shutdown_sequence(10)
    goodnight = [i for i, e in enumerate(events) if e[0] == "speak" and "Goodnight" in e[1]]
    assert goodnight
    names = [e[0] for e in events]
    # The final speech finished before the shutdown command was issued.
    assert names.index("shutdown") > max(i for i, n in enumerate(names) if n == "speech_finished")


@pytest.mark.asyncio
@pytest.mark.parametrize("force,reason,expected", [(True, "critical_battery", 6.0), (True, "critical_voltage", 6.0), (False, "user_confirmed", 15.0)])
async def test_ups_speech_wait_is_short_for_forced_shutdowns(force, reason, expected):
    """A draining battery must not wait 25 s for a slow/stuck TTS."""
    events = []
    handler = ups_module.UPSEventHandler.__new__(ups_module.UPSEventHandler)
    handler.tts = SlowTTS(events)
    handler.shutdown_task = None
    handler.waiting_for_response = False
    waits = []

    async def fake_wait(timeout=25.0):
        waits.append(timeout)

    async def execute_shutdown(delay=0):
        events.append(("shutdown", delay))

    handler._wait_for_speech = fake_wait
    handler._execute_shutdown = execute_shutdown
    await handler.handle_shutdown_request(force=force, reason=reason)
    assert waits == [expected]
    assert ("shutdown", 0) in events
