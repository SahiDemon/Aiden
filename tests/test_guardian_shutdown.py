import os
import time

import pytest

from src.execution.system_controller import SystemController
from src.utils import guardian


@pytest.fixture
def watchdog(monkeypatch, tmp_path):
    """Run the guardian loop against fake children: the first dies, the second exits cleanly."""
    state = {"launches": 0, "spoken": [], "slept": [], "during_first_run": lambda: None}

    class FakeProcess:
        pid = 1

        def __init__(self, *_args, **_kwargs):
            state["launches"] += 1
            self.returncode = 1 if state["launches"] == 1 else 0

        def wait(self):
            if state["launches"] == 1:
                state["during_first_run"]()

    monkeypatch.setattr(guardian, "SENTINEL_PATH", tmp_path / "stop")
    monkeypatch.setattr(guardian, "OS_SHUTDOWN_PATH", tmp_path / "os_shutdown")
    monkeypatch.setattr(guardian, "PID_FILE", tmp_path / "pid")
    monkeypatch.setattr(guardian.subprocess, "Popen", FakeProcess)
    monkeypatch.setattr(guardian.time, "sleep", lambda s: state["slept"].append(s))
    monkeypatch.setattr(guardian, "_speak", state["spoken"].append)
    monkeypatch.setattr(guardian, "_system_shutting_down", lambda: False)
    return state


def test_guardian_announces_and_restarts_after_a_real_crash(watchdog):
    guardian.run_guardian()
    assert watchdog["launches"] == 2
    assert watchdog["spoken"]


def test_guardian_stays_quiet_when_aiden_started_the_shutdown(watchdog):
    watchdog["during_first_run"] = guardian.signal_os_shutdown
    guardian.run_guardian()
    assert watchdog["spoken"] == []
    # Still running after the grace period means the shutdown was cancelled.
    assert watchdog["slept"] == [guardian.SHUTDOWN_GRACE_SECONDS]
    assert watchdog["launches"] == 2
    assert not guardian.OS_SHUTDOWN_PATH.exists()


def test_guardian_waits_while_windows_is_shutting_down(watchdog, monkeypatch):
    answers = iter([True, True, True, False])
    monkeypatch.setattr(guardian, "_system_shutting_down", lambda: next(answers))
    guardian.run_guardian()
    assert watchdog["spoken"] == []
    assert len(watchdog["slept"]) == 2


def test_guardian_ignores_a_stale_shutdown_marker(watchdog):
    def stale_marker():
        guardian.signal_os_shutdown()
        old = time.time() - 600
        os.utime(guardian.OS_SHUTDOWN_PATH, (old, old))

    watchdog["during_first_run"] = stale_marker
    guardian.run_guardian()
    assert watchdog["spoken"]


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["shutdown", "restart"])
@pytest.mark.parametrize("accepted", [True, False])
async def test_guardian_is_told_only_about_accepted_power_commands(monkeypatch, method, accepted):
    signals = []
    monkeypatch.setattr(guardian, "signal_os_shutdown", lambda: signals.append(method))
    controller = SystemController.__new__(SystemController)
    monkeypatch.setattr(controller, "_run_simple_command", lambda _command: accepted)

    assert await getattr(controller, method)() is accepted
    assert bool(signals) is accepted
