"""Unit tests for Aiden Game Booster & Auto-Boost GameWatcher."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.execution.game_booster import GameBooster, Win32ProcessOps
from src.utils.booster_store import BoosterStore
from src.utils.command_capabilities import command_action_error
from src.utils.game_watcher import GameWatcher
from src.utils.system_parsers import parse_powercfg_plans


class FakeProc:
    def __init__(self, pid: int, name: str, rss_mb: float = 200.0, exe: str = "", status: str = "running"):
        self.pid = pid
        self.info = {
            "pid": pid,
            "name": name,
            "exe": exe or f"C:\\Apps\\{name}",
            "memory_info": SimpleNamespace(rss=int(rss_mb * 1024 * 1024)),
            "cpu_percent": 2.5,
            "status": status,
            "cwd": "C:\\Apps",
        }
        self.suspended = False
        self.resumed = False
        self.terminated = False
        self.killed = False

    def name(self):
        return self.info["name"]

    def status(self):
        return "stopped" if self.suspended and not self.resumed else "running"

    def suspend(self):
        self.suspended = True
        self.resumed = False

    def resume(self):
        self.resumed = True

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True


class FakeWin32(Win32ProcessOps):
    def __init__(self):
        self.wm_closed = []
        self.trimmed = []
        self.eco_calls = []
        self.priority_calls = []
        self.launched = []
        self.service_calls = []

    def send_wm_close(self, pids):
        pids = list(pids)
        self.wm_closed.extend(pids)
        return len(pids)

    def empty_working_set(self, pid):
        self.trimmed.append(pid)
        return True

    def set_eco_qos(self, pid, enable):
        self.eco_calls.append((pid, enable))
        return True

    def set_high_priority(self, pid, enable):
        self.priority_calls.append((pid, enable))
        return True

    def control_service(self, service_name, action):
        self.service_calls.append((service_name, action))
        return True

    launch_result = (True, "ok")
    elevated_result = (True, "ok")
    elevated = False

    def launch_detached(self, exe, cwd=None):
        return self.launch_app(exe, cwd)[0]

    def launch_app(self, exe, cwd=None, allow_elevation_prompt=False):
        self.launched.append((exe, cwd))
        return self.launch_result

    def is_elevated(self):
        return self.elevated

    def run_elevated_powershell(self, script, timeout_seconds=90.0):
        self.elevated_scripts = getattr(self, "elevated_scripts", []) + [script]
        hook = getattr(self, "on_elevated", None)
        if hook:
            hook(script)
        return self.elevated_result


def _make_booster(tmp_path):
    store = BoosterStore(
        config_path=tmp_path / "booster_config.json",
        session_path=tmp_path / "boost_session.json",
    )
    sys_ctrl = MagicMock()
    sys_ctrl.get_active_power_plan = AsyncMock(return_value={"guid": "381b4222-guid", "name": "Balanced"})
    sys_ctrl.set_power_plan = AsyncMock(return_value=(True, {"guid": "8c5e7fda-guid", "name": "High performance"}))
    sys_ctrl.set_power_plan_by_guid = AsyncMock(return_value=(True, {"message": "Restored"}))
    win32 = FakeWin32()
    booster = GameBooster(store=store, system_controller=sys_ctrl, win32_ops=win32)
    # Existing tests exercise app handling only; memory cleaning has its own tests below.
    booster._config["settings"]["memory_clean_on_boost"] = False
    return booster, sys_ctrl, win32


def test_parse_powercfg_plans_marks_active():
    sample = (
        "Existing Power Schemes (* Active)\n"
        "-----------------------------------\n"
        "Power Scheme GUID: 381b4222-f694-41f0-9685-ff5bb260df2e  (Balanced) *\n"
        "Power Scheme GUID: 8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c  (High performance)\n"
    )
    plans = parse_powercfg_plans(sample)
    assert len(plans) == 2
    assert plans[0]["active"] is True
    assert plans[1]["active"] is False


def test_command_capabilities_game_booster_validation():
    assert command_action_error({"type": "game_booster", "params": {"action": "boost", "profile": "gaming"}}) is None
    assert command_action_error({"type": "game_booster", "params": {"action": "suspend_app", "app": "Chrome"}}) is None
    assert command_action_error({"type": "game_booster", "params": {"action": "invalid_action"}}) is not None


@pytest.mark.asyncio
async def test_grouping_close_super_sleep_eco_and_restore(tmp_path, monkeypatch):
    booster, sys_ctrl, win32 = _make_booster(tmp_path)
    procs = {
        101: FakeProc(101, "chrome.exe", 500.0, r"C:\Program Files\Google\Chrome\chrome.exe"),
        102: FakeProc(102, "chrome.exe", 350.0, r"C:\Program Files\Google\Chrome\chrome.exe"),
        201: FakeProc(201, "Code.exe", 600.0, r"C:\Users\me\Code.exe"),
        301: FakeProc(301, "Discord.exe", 220.0, r"C:\Users\me\Discord.exe"),
        401: FakeProc(401, "explorer.exe", 120.0, r"C:\Windows\explorer.exe"),
        501: FakeProc(501, "msiafterburner.exe", 80.0, r"C:\MSI\MSIAfterburner.exe"),
    }

    monkeypatch.setattr("psutil.process_iter", lambda attrs=None: list(procs.values()))
    monkeypatch.setattr("psutil.Process", lambda pid: procs[pid])
    monkeypatch.setattr("psutil.pid_exists", lambda pid: False)
    monkeypatch.setattr(booster, "_self_protected_pids", lambda: set())
    monkeypatch.setattr(booster, "_is_on_battery", lambda: False)
    monkeypatch.setattr("src.execution.game_booster.broadcast_message", AsyncMock())

    groups = booster.list_running_app_groups()
    keys = [g["key"] for g in groups]
    assert "chrome.exe" in keys
    assert "explorer.exe" not in keys
    assert "msiafterburner.exe" not in keys  # protected by default hardware whitelist

    chrome = next(g for g in groups if g["key"] == "chrome.exe")
    assert chrome["pid_count"] == 2
    assert chrome["memory_mb"] == 850.0

    res = await booster.boost(
        profile_id="gaming",
        app_overrides={"chrome.exe": "close", "code.exe": "suspend", "discord.exe": "eco"},
    )
    assert res["success"] is True
    assert set(win32.wm_closed) == {101, 102}
    assert procs[201].suspended is True
    assert 201 in win32.trimmed
    assert (301, True) in win32.eco_calls
    sys_ctrl.set_power_plan.assert_awaited_once_with("high_performance")

    # Simulate crash recovery: reload GameBooster from disk snapshot and restore.
    reloaded = GameBooster(store=booster.store, system_controller=sys_ctrl, win32_ops=win32)
    assert reloaded.get_status()["active"] is True

    restore_res = await reloaded.restore()
    assert restore_res["success"] is True, restore_res["failed"]
    assert procs[201].resumed is True
    assert (301, False) in win32.eco_calls
    # Chrome had 2 PIDs but must only be relaunched ONCE.
    assert len(win32.launched) == 1
    assert win32.launched[0][0].endswith("chrome.exe")
    sys_ctrl.set_power_plan_by_guid.assert_awaited_once_with("381b4222-guid")
    assert reloaded.get_status()["active"] is False


@pytest.mark.asyncio
async def test_battery_guard_skips_high_performance_plan(tmp_path, monkeypatch):
    booster, sys_ctrl, _win32 = _make_booster(tmp_path)
    procs = {201: FakeProc(201, "Code.exe", 400.0)}
    monkeypatch.setattr("psutil.process_iter", lambda attrs=None: list(procs.values()))
    monkeypatch.setattr("psutil.Process", lambda pid: procs[pid])
    monkeypatch.setattr(booster, "_self_protected_pids", lambda: set())
    monkeypatch.setattr(booster, "_is_on_battery", lambda: True)
    monkeypatch.setattr("src.execution.game_booster.broadcast_message", AsyncMock())

    await booster.boost(profile_id="super_sleep", app_overrides={"code.exe": "suspend"})
    sys_ctrl.set_power_plan.assert_not_awaited()
    assert booster.get_status()["session"]["power_plan_skipped_reason"] == "on_battery"


@pytest.mark.asyncio
async def test_no_force_kill_preserves_unresponsive_app(tmp_path, monkeypatch):
    booster, _sys_ctrl, _win32 = _make_booster(tmp_path)
    booster.update_settings({"force_kill_unresponsive": False, "graceful_close_timeout_seconds": 0.5})
    proc = FakeProc(701, "notepad.exe", 50.0)
    monkeypatch.setattr("psutil.process_iter", lambda attrs=None: [proc])
    monkeypatch.setattr("psutil.Process", lambda pid: proc)
    monkeypatch.setattr("psutil.pid_exists", lambda pid: True)  # simulates unsaved dialog keeping app open
    monkeypatch.setattr(booster, "_self_protected_pids", lambda: set())
    monkeypatch.setattr(booster, "_is_on_battery", lambda: True)
    monkeypatch.setattr("src.execution.game_booster.broadcast_message", AsyncMock())

    await booster.boost(profile_id="gaming", app_overrides={"notepad.exe": "close"})
    assert proc.terminated is False
    assert proc.killed is False
    assert booster.get_status()["summary"]["closed_count"] == 0


@pytest.mark.asyncio
async def test_access_denied_is_reported_as_skipped_not_closed(tmp_path, monkeypatch):
    import psutil

    booster, _sys_ctrl, _win32 = _make_booster(tmp_path)
    proc = FakeProc(801, "MouseWithoutBorders.exe", 32.0)

    def _deny():
        raise psutil.AccessDenied(801)

    proc.terminate = _deny
    proc.kill = _deny

    monkeypatch.setattr("psutil.process_iter", lambda attrs=None: [proc])
    monkeypatch.setattr("psutil.Process", lambda pid: proc)
    monkeypatch.setattr("psutil.pid_exists", lambda pid: True)
    monkeypatch.setattr(booster, "_self_protected_pids", lambda: set())
    monkeypatch.setattr(booster, "_is_on_battery", lambda: True)
    monkeypatch.setattr("src.execution.game_booster.broadcast_message", AsyncMock())

    res = await booster.boost(profile_id="gaming", app_overrides={"mousewithoutborders.exe": "close"})
    status = booster.get_status()
    assert status["active"] is False
    assert status["summary"]["closed_count"] == 0
    assert len(res["skipped"]) == 1
    assert "Administrator" in res["skipped"][0]["reason"]


@pytest.mark.asyncio
async def test_game_watcher_launch_confirm_and_exit_grace(tmp_path, monkeypatch):
    booster, _sys_ctrl, _win32 = _make_booster(tmp_path)
    booster.set_watched_games([{"exe": "cyberpunk2077.exe", "name": "Cyberpunk 2077", "profile_id": "gaming", "enabled": True}])
    booster.update_settings({"launch_confirm_seconds": 3, "exit_grace_seconds": 10})

    boost_mock = AsyncMock(return_value={"success": True})
    restore_mock = AsyncMock(return_value={"success": True})
    monkeypatch.setattr(booster, "boost", boost_mock)
    monkeypatch.setattr(booster, "restore", restore_mock)

    watcher = GameWatcher(booster=booster)
    running = {"cyberpunk2077.exe"}
    monkeypatch.setattr(watcher, "_running_process_names", lambda: set(running))

    await watcher.poll_once(now=100.0)
    boost_mock.assert_not_awaited()  # still confirming

    await watcher.poll_once(now=103.5)
    boost_mock.assert_awaited_once_with(
        profile_id="gaming",
        trigger="auto:cyberpunk2077.exe",
        trigger_name="Cyberpunk 2077",
    )

    # Simulate active auto session and game exit.
    booster._session_state["active_session"] = {"trigger": "auto:cyberpunk2077.exe", "apps": [{"key": "chrome.exe", "restored": False}]}
    running.clear()
    await watcher.poll_once(now=200.0)
    restore_mock.assert_not_awaited()  # inside 10s grace period

    await watcher.poll_once(now=211.0)
    restore_mock.assert_awaited_once()


def _patch_env(monkeypatch, booster, procs):
    """Wire psutil to a mutable fake process table (pids removed from `procs` count as exited)."""
    import psutil

    def _process(pid):
        if pid not in procs:
            raise psutil.NoSuchProcess(pid)
        return procs[pid]

    monkeypatch.setattr("psutil.process_iter", lambda attrs=None: list(procs.values()))
    monkeypatch.setattr("psutil.Process", _process)
    monkeypatch.setattr("psutil.pid_exists", lambda pid: pid in procs)
    monkeypatch.setattr(booster, "_self_protected_pids", lambda: set())
    monkeypatch.setattr(booster, "_is_on_battery", lambda: False)
    monkeypatch.setattr("src.execution.game_booster.broadcast_message", AsyncMock())


def _closed_session(booster, key="mousewithoutborders.exe", pids=(17696, 18060), exe=r"C:\MWB\MouseWithoutBorders.exe"):
    booster._session_state["active_session"] = {
        "id": "s1", "profile_id": "gaming", "profile_name": "Gaming Boost", "trigger": "manual",
        "trigger_name": None, "started_at": "2026-12-09T22:25:58+05:30", "ram_freed_mb": 125.2,
        "previous_power_plan": {"guid": "1ffdf419-guid", "name": "Ultimate Performance"},
        "active_power_plan": "Ultimate Performance",
        "apps": [{
            "key": key, "name": "MouseWithoutBorders.exe", "display_name": "MouseWithoutBorders",
            "exe": exe, "cwd": r"C:\WINDOWS\system32", "action": "closed", "pids": list(pids),
            "memory_mb": 125.2, "restored": False,
        }],
    }


@pytest.mark.asyncio
async def test_restore_clears_app_respawned_by_service_and_ends_boost(tmp_path, monkeypatch):
    """The reported bug: a service restarted the closed app, relaunch failed, boost stayed stuck."""
    booster, sys_ctrl, win32 = _make_booster(tmp_path)
    procs = {11248: FakeProc(11248, "MouseWithoutBorders.exe", 60.0)}  # new PID from the service
    _patch_env(monkeypatch, booster, procs)
    _closed_session(booster)
    win32.launch_result = (False, "elevation_required")

    res = await booster.restore()

    assert win32.launched == []  # never tries to start a second copy
    assert res["success"] is True
    assert res["boost_ended"] is True
    sys_ctrl.set_power_plan_by_guid.assert_awaited_once_with("1ffdf419-guid")
    status = booster.get_status()
    assert status["active"] is False
    assert status["pending_restore"] == []
    assert "Boost mode is off" in res["message"]


@pytest.mark.asyncio
async def test_failed_relaunch_still_ends_boost_and_is_kept_for_admin_retry(tmp_path, monkeypatch):
    booster, sys_ctrl, win32 = _make_booster(tmp_path)
    procs = {}
    _patch_env(monkeypatch, booster, procs)
    exe = tmp_path / "MouseWithoutBorders.exe"
    exe.write_bytes(b"MZ")
    _closed_session(booster, exe=str(exe))
    win32.launch_result = (False, "elevation_required")

    res = await booster.restore()

    assert res["success"] is False
    assert res["boost_ended"] is True
    assert res["failed"][0]["needs_admin"] is True
    assert "MouseWithoutBorders" in res["message"] and "Administrator" in res["message"]
    sys_ctrl.set_power_plan_by_guid.assert_awaited_once()
    status = booster.get_status()
    assert status["active"] is False
    assert [p["key"] for p in status["pending_restore"]] == ["mousewithoutborders.exe"]

    # Survives a restart (crash-safe), then Retry as admin relaunches it with one elevated step.
    reloaded = GameBooster(store=booster.store, system_controller=sys_ctrl, win32_ops=win32)
    assert len(reloaded.get_status()["pending_restore"]) == 1
    win32.on_elevated = lambda script: procs.__setitem__(30001, FakeProc(30001, "MouseWithoutBorders.exe"))
    retry = await reloaded.retry_with_admin()
    assert "Start-Process" in win32.elevated_scripts[-1]
    assert retry["fixed"] == ["MouseWithoutBorders"]
    assert reloaded.get_status()["pending_restore"] == []


@pytest.mark.asyncio
async def test_admin_prompt_declined_changes_nothing(tmp_path, monkeypatch):
    booster, _sys_ctrl, win32 = _make_booster(tmp_path)
    _patch_env(monkeypatch, booster, {})
    exe = tmp_path / "MouseWithoutBorders.exe"
    exe.write_bytes(b"MZ")
    _closed_session(booster, exe=str(exe))
    win32.launch_result = (False, "elevation_required")
    await booster.restore()
    win32.elevated_result = (False, "cancelled")

    retry = await booster.retry_with_admin()

    assert retry["success"] is False
    assert "declined" in retry["message"]
    assert len(booster.get_status()["pending_restore"]) == 1


@pytest.mark.asyncio
async def test_dismiss_forgets_pending_app(tmp_path, monkeypatch):
    booster, _sys_ctrl, win32 = _make_booster(tmp_path)
    _patch_env(monkeypatch, booster, {})
    _closed_session(booster)
    win32.launch_result = (False, "not_found")
    await booster.restore()

    res = await booster.dismiss(["mousewithoutborders.exe"])

    assert res["success"] is True
    assert booster.get_status()["pending_restore"] == []


@pytest.mark.asyncio
async def test_single_relaunch_failure_keeps_boost_and_reports_reason(tmp_path, monkeypatch):
    booster, sys_ctrl, win32 = _make_booster(tmp_path)
    _patch_env(monkeypatch, booster, {})
    _closed_session(booster)
    win32.launch_result = (False, "elevation_required")

    res = await booster.restore(app_keys=["mousewithoutborders.exe"])

    assert res["success"] is False
    assert res["boost_ended"] is False
    sys_ctrl.set_power_plan_by_guid.assert_not_awaited()
    record = booster.get_status()["session"]["apps"][0]
    assert record["needs_admin"] is True
    assert record["restore_error"]


@pytest.mark.asyncio
async def test_close_detects_service_respawn_and_reports_skipped(tmp_path, monkeypatch):
    booster, _sys_ctrl, win32 = _make_booster(tmp_path)
    procs = {801: FakeProc(801, "MouseWithoutBorders.exe", 120.0)}
    _patch_env(monkeypatch, booster, procs)

    def _close_and_respawn(pids):
        for pid in list(pids):
            procs.pop(pid, None)
        procs[905] = FakeProc(905, "MouseWithoutBorders.exe", 60.0)
        return 1

    win32.send_wm_close = _close_and_respawn
    res = await booster.boost(profile_id="gaming", app_overrides={"mousewithoutborders.exe": "close"})

    status = booster.get_status()
    assert status["summary"]["closed_count"] == 0
    assert res["skipped"][0]["reason_code"] == "respawned"


@pytest.mark.asyncio
async def test_partial_super_sleep_is_rolled_back(tmp_path, monkeypatch):
    import psutil

    booster, _sys_ctrl, _win32 = _make_booster(tmp_path)
    ok_proc = FakeProc(201, "Code.exe", 300.0)
    denied = FakeProc(202, "Code.exe", 50.0)

    def _deny():
        raise psutil.AccessDenied(202)

    denied.suspend = _deny
    procs = {201: ok_proc, 202: denied}
    _patch_env(monkeypatch, booster, procs)

    res = await booster.boost(profile_id="super_sleep", app_overrides={"code.exe": "suspend"})

    assert ok_proc.resumed is True  # never left half-frozen
    assert res["skipped"][0]["needs_admin"] is True
    assert booster.get_status()["summary"]["suspended_count"] == 0


@pytest.mark.asyncio
async def test_resume_skips_reused_pid(tmp_path, monkeypatch):
    booster, _sys_ctrl, win32 = _make_booster(tmp_path)
    stranger = FakeProc(201, "notepad.exe", 10.0)  # PID 201 now belongs to another program
    procs = {201: stranger, 777: FakeProc(777, "Code.exe")}
    _patch_env(monkeypatch, booster, procs)
    booster._session_state["active_session"] = {
        "id": "s2", "profile_id": "super_sleep", "profile_name": "Super Sleep", "trigger": "manual",
        "started_at": "x", "apps": [{
            "key": "code.exe", "name": "Code.exe", "display_name": "VS Code", "exe": r"C:\Code.exe",
            "cwd": "", "action": "suspended", "pids": [201], "memory_mb": 300.0, "restored": False,
        }],
    }

    res = await booster.restore()

    assert stranger.resumed is False
    assert win32.launched == []  # VS Code is already running again, no duplicate launch
    assert res["boost_ended"] is True


@pytest.mark.asyncio
async def test_reconcile_drops_records_for_ended_processes(tmp_path, monkeypatch):
    booster, _sys_ctrl, _win32 = _make_booster(tmp_path)
    _patch_env(monkeypatch, booster, {})
    booster._session_state["active_session"] = {
        "id": "s3", "profile_id": "gaming", "profile_name": "Gaming Boost", "trigger": "manual",
        "started_at": "x", "previous_power_plan": {"guid": "g", "name": "Balanced"},
        "apps": [{"key": "discord.exe", "display_name": "Discord", "action": "eco", "pids": [5], "restored": False}],
    }

    await booster.reconcile_session()

    assert booster.get_status()["summary"]["total_managed"] == 0


@pytest.mark.asyncio
async def test_watcher_readopts_auto_session_after_restart_and_ignores_manual(tmp_path, monkeypatch):
    booster, _sys_ctrl, _win32 = _make_booster(tmp_path)
    booster.set_watched_games([{"exe": "game.exe", "name": "Game", "profile_id": "gaming", "enabled": True}])
    booster.update_settings({"exit_grace_seconds": 5})
    restore_mock = AsyncMock(return_value={"success": True})
    monkeypatch.setattr(booster, "restore", restore_mock)

    # Aiden restarted while an auto session was live and the game already closed.
    booster._session_state["active_session"] = {"trigger": "auto:game.exe", "apps": [{"key": "chrome.exe", "restored": False}]}
    watcher = GameWatcher(booster=booster)
    monkeypatch.setattr(watcher, "_running_process_names", lambda: set())
    await watcher.poll_once(now=10.0)
    await watcher.poll_once(now=11.0)
    await watcher.poll_once(now=17.0)
    restore_mock.assert_awaited_once()

    # A manual session is never auto-restored, even if a watched game exits.
    restore_mock.reset_mock()
    booster._session_state["active_session"] = {"trigger": "manual", "apps": [{"key": "chrome.exe", "restored": False}]}
    watcher._active_game = {"exe": "game.exe", "name": "Game"}
    await watcher.poll_once(now=20.0)
    await watcher.poll_once(now=30.0)
    restore_mock.assert_not_awaited()

# ---- Memory clean wiring, boost summary, profile editing ----


def _patch_procs(monkeypatch, booster, procs):
    monkeypatch.setattr("psutil.process_iter", lambda attrs=None: list(procs.values()))
    monkeypatch.setattr("psutil.Process", lambda pid: procs[pid])
    monkeypatch.setattr("psutil.pid_exists", lambda pid: False)
    monkeypatch.setattr(booster, "_self_protected_pids", lambda: set())
    monkeypatch.setattr(booster, "_is_on_battery", lambda: False)
    monkeypatch.setattr("src.execution.game_booster.broadcast_message", AsyncMock())


class FakeCleaner:
    def __init__(self, result=None):
        self.calls = []
        self.result = result or {
            "success": True, "elevated": True, "needs_admin": False, "freed_mb": 1229.0,
            "trimmed_processes": 3, "steps": [{"id": "standby_list", "ok": True, "reason": None}],
            "message": "Freed about 1.2 GB",
        }

    def clean(self, **kwargs):
        self.calls.append(kwargs)
        return dict(self.result)


@pytest.mark.asyncio
async def test_clean_memory_passes_protections_to_the_cleaner(tmp_path, monkeypatch):
    cleaner = FakeCleaner()
    store = BoosterStore(config_path=tmp_path / "c.json", session_path=tmp_path / "s.json")
    booster = GameBooster(store=store, system_controller=MagicMock(), win32_ops=FakeWin32(), memory_cleaner=cleaner)
    booster._config["watched_games"] = [{"exe": "Watched.exe", "name": "W"}]
    monkeypatch.setattr(booster, "_self_protected_pids", lambda: {42})
    monkeypatch.setattr("src.execution.game_booster.broadcast_message", AsyncMock())
    res = await booster.clean_memory(trigger="voice", trigger_exe="game.exe")
    call = cleaner.calls[0]
    assert call["self_pids"] == {42} and "explorer.exe" in call["protected_names"]
    assert call["watched_games"] == ["watched.exe"] and call["trigger_exe"] == "game.exe"
    assert res["freed_mb"] == 1229.0 and res["status"]["last_clean"]["freed_mb"] == 1229.0


@pytest.mark.asyncio
async def test_boost_cleans_memory_when_enabled_and_reports_cache_separately(tmp_path, monkeypatch):
    cleaner = FakeCleaner()
    store = BoosterStore(config_path=tmp_path / "c.json", session_path=tmp_path / "s.json")
    sys_ctrl = MagicMock()
    sys_ctrl.get_active_power_plan = AsyncMock(return_value={"guid": "bal", "name": "Balanced"})
    sys_ctrl.set_power_plan = AsyncMock(return_value=(True, {"guid": "hp", "name": "High performance"}))
    booster = GameBooster(store=store, system_controller=sys_ctrl, win32_ops=FakeWin32(), memory_cleaner=cleaner)
    _patch_procs(monkeypatch, booster, {301: FakeProc(301, "Discord.exe", 220.0)})
    res = await booster.boost(profile_id="gaming", trigger="auto:game.exe")
    assert len(cleaner.calls) == 1 and cleaner.calls[0]["trigger_exe"] == "game.exe"
    assert "Cleaned about 1.2 GB of cached memory" in res["message"]
    assert res["summary"]["memory_clean"]["freed_mb"] == 1229.0
    assert res["summary"]["power_plan"]["changed"] is True
    assert res["status"]["last_boost_summary"]["apps_ram_freed_mb"] == 0.0  # eco frees no app RAM

    booster._config["settings"]["memory_clean_on_boost"] = False
    await booster.boost(profile_id="focus")
    assert len(cleaner.calls) == 1


@pytest.mark.asyncio
async def test_boost_summary_lists_applied_skipped_not_running_and_protected(tmp_path, monkeypatch):
    booster, _sys, _win32 = _make_booster(tmp_path)
    _patch_procs(monkeypatch, booster, {301: FakeProc(301, "Discord.exe", 220.0)})
    res = await booster.boost(profile_id="gaming", app_overrides={"explorer.exe": "close"})
    summary = res["summary"]
    assert [a["key"] for a in summary["applied"]] == ["discord.exe"]
    assert "chrome.exe" in {n["key"] for n in summary["not_running"]}
    assert {p["key"] for p in summary["protected"]} == {"explorer.exe"}
    assert "weren't running" in res["message"]
    assert res["message"].startswith("Gaming Boost active: throttled Discord")


@pytest.mark.asyncio
async def test_boost_message_names_at_most_three_apps(tmp_path, monkeypatch):
    booster, _sys, _win32 = _make_booster(tmp_path)
    names = ["a1.exe", "b2.exe", "c3.exe", "d4.exe", "e5.exe"]
    _patch_procs(monkeypatch, booster, {i: FakeProc(i, n, 200.0) for i, n in enumerate(names, start=900)})
    res = await booster.boost(profile_id="focus", app_overrides={n: "eco" for n in names})
    assert "throttled A1, B2, C3 +2 more" in res["message"]


@pytest.mark.asyncio
async def test_profile_power_plan_wins_over_global_setting(tmp_path, monkeypatch):
    booster, sys_ctrl, _win32 = _make_booster(tmp_path)
    _patch_procs(monkeypatch, booster, {301: FakeProc(301, "Discord.exe", 220.0)})
    booster._config["settings"]["power_plan_mode"] = "balanced"
    booster._config["profiles"]["gaming"]["power_plan_mode"] = "ultimate_performance"
    await booster.boost(profile_id="gaming")
    sys_ctrl.set_power_plan.assert_awaited_once_with("ultimate_performance")


@pytest.mark.asyncio
async def test_boost_reports_profile_apps_that_were_not_running(tmp_path, monkeypatch):
    booster, _sys, _win32 = _make_booster(tmp_path)
    _patch_procs(monkeypatch, booster, {301: FakeProc(301, "Discord.exe", 220.0)})
    res = await booster.boost(profile_id="gaming")
    assert [c["key"] for c in res["changed"]] == ["discord.exe"]
    assert "chrome.exe" in {n["key"] for n in res["not_running"]}
    last = res["status"]["session"]["last_apply"]
    assert last["rule_count"] == len(last["not_running"]) + 1
    assert res["status"]["session"]["applied_rules"]["chrome.exe"] == "close"


def test_edit_builtin_profile_persists_and_resets(tmp_path):
    booster, _sys, _win32 = _make_booster(tmp_path)
    booster.upsert_profile("gaming", {
        "name": "My Gaming", "description": "mine", "switch_power_plan": False,
        "app_rules": {"Chrome": "suspend", "steam.exe": "KEEP", "bad": "nuke"},
    })
    reloaded = GameBooster(store=booster.store, system_controller=MagicMock(), win32_ops=FakeWin32())
    prof = reloaded.get_config()["profiles"]["gaming"]
    assert prof["name"] == "My Gaming" and prof["builtin"] is True
    assert prof["switch_power_plan"] is False
    assert prof["app_rules"] == {"chrome.exe": "suspend", "steam.exe": "keep"}
    assert "firefox.exe" not in prof["app_rules"]  # removed rules stay removed (no merge with defaults)

    ok, _msg, restored = reloaded.reset_profile("gaming")
    assert ok and restored["name"] == "Gaming Boost" and restored["app_rules"]["firefox.exe"] == "close"
    assert reloaded.reset_profile("nope")[0] is False
    assert reloaded.delete_profile("gaming")[0] is False


def test_memory_clean_settings_default_on_and_are_allowlisted(tmp_path):
    booster, _sys, _win32 = _make_booster(tmp_path)
    defaults = BoosterStore(config_path=tmp_path / "x.json").load_config()["settings"]
    for key in ("memory_clean_on_boost", "memory_clean_working_sets", "memory_clean_file_cache",
                "memory_clean_modified", "memory_clean_purge_standby", "memory_clean_combine", "memory_clean_registry"):
        assert defaults[key] is True, key
    assert defaults["memory_clean_cooldown_seconds"] == 30
    s = booster.update_settings({"memory_clean_registry": False, "auto_clean_threshold_percent": 90, "evil": 1})
    assert s["memory_clean_registry"] is False and s["auto_clean_threshold_percent"] == 90 and "evil" not in s


def test_clean_memory_command_is_valid():
    assert command_action_error({"type": "game_booster", "params": {"action": "clean_memory"}}) is None


def test_last_boost_summary_and_last_clean_survive_a_restart(tmp_path):
    from src.utils.booster_store import BoosterStore

    store = BoosterStore(config_path=tmp_path / "c.json", session_path=tmp_path / "s.json")
    state = store.load_session_state()
    state["last_clean"] = {"freed_mb": 512, "message": "Freed about 512 MB."}
    state["last_boost_summary"] = {"applied": [{"key": "chrome.exe"}], "at": "now"}
    store.save_session_state(state)
    again = BoosterStore(config_path=tmp_path / "c.json", session_path=tmp_path / "s.json").load_session_state()
    assert again["last_clean"]["freed_mb"] == 512
    assert again["last_boost_summary"]["applied"][0]["key"] == "chrome.exe"
