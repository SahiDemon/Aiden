"""MemoryCleaner with a fake NtMemoryApi: no real memory commands, no elevation, no sleeping."""
from __future__ import annotations

import ctypes
from types import SimpleNamespace

import pytest

from src.execution import memory_cleaner as mc
from src.execution.game_booster import PROTECTED_PROCESSES


class FakeApi:
    def __init__(self, privileges=(mc.PRIV_PROFILE, mc.PRIV_QUOTA), foreground=None, statuses=None):
        self.privileges = set(privileges)
        self.foreground = foreground
        self.statuses = statuses or {}
        self.calls = []
        self.trimmed = []
        self.cache = [3000.0, 500.0]

    def is_elevated(self):
        return bool(self.privileges)

    def enable_privilege(self, name):
        self.calls.append(("priv", name))
        return name in self.privileges

    def nt_set(self, info_class, buf=None, length=0):
        command = buf.value if isinstance(buf, ctypes.c_int) else None
        self.calls.append(("nt", info_class, command, length))
        return self.statuses.get((info_class, command), 0)

    def set_file_cache_size(self):
        self.calls.append(("file_cache",))
        return True

    def empty_working_set(self, pid):
        self.trimmed.append(pid)
        return True

    def foreground_pid(self):
        return self.foreground

    def cached_memory_mb(self):
        return self.cache.pop(0) if self.cache else 0.0


def proc(pid, name, rss_mb=200):
    return SimpleNamespace(pid=pid, info={"pid": pid, "name": name, "memory_info": SimpleNamespace(rss=int(rss_mb * 1024 * 1024))})


@pytest.fixture
def machine(monkeypatch):
    procs = [
        proc(0, "System Idle Process", 0), proc(4, "System", 1), proc(100, "chrome.exe"), proc(101, "slack.exe"),
        proc(200, "TheGame.exe", 4000), proc(201, "TheGame.exe", 300), proc(202, "gamehelper.exe", 100),
        proc(300, "explorer.exe"), proc(310, "aiden-backend.exe"), proc(311, "msedgewebview2.exe", 90),
        proc(320, "Watched.exe", 500), proc(330, "BEService.exe", 50), proc(340, "tiny.exe", 2),
        proc(350, "BoostTrigger.exe", 800), proc(360, "msiafterburner.exe", 80),
    ]
    monkeypatch.setattr(mc.psutil, "process_iter", lambda attrs=None: list(procs))
    monkeypatch.setattr(mc.psutil, "Process", lambda pid: SimpleNamespace(children=lambda recursive=True: [SimpleNamespace(pid=202)] if pid == 200 else []))
    monkeypatch.setattr(mc.psutil, "virtual_memory", lambda: SimpleNamespace(available=1024 * 1024 * 1024))
    return procs


def run(cleaner, **kw):
    args = dict(
        settings={}, protected_names=PROTECTED_PROCESSES | {"msiafterburner.exe"}, self_pids={310, 311},
        watched_games=["watched.exe"], trigger_exe="boosttrigger.exe",
    )
    args.update(kw)
    return cleaner.clean(**args)


def make(api, clock=None):
    return mc.MemoryCleaner(api=api, clock=clock or (lambda: 1000.0), settle_seconds=0)


def test_struct_size_matches_memory_combine_information_ex():
    assert ctypes.sizeof(mc.CombineInfo) == 24 or ctypes.sizeof(ctypes.c_void_p) == 4


def test_steps_run_in_documented_order_with_every_region_on_by_default(machine):
    api = FakeApi(foreground=200)
    result = run(make(api))
    assert [s["id"] for s in result["steps"]] == [
        "working_sets", "file_cache", "modified_list", "low_priority_standby", "standby_list", "combine", "registry",
    ]
    assert all(s["ok"] for s in result["steps"])
    nt_calls = [c for c in api.calls if c[0] == "nt"]
    assert nt_calls == [
        ("nt", 80, 3, 4), ("nt", 80, 5, 4), ("nt", 80, 4, 4), ("nt", 130, None, ctypes.sizeof(mc.CombineInfo)), ("nt", 155, None, 0),
    ]
    assert result["freed_mb"] == 2500.0  # file cache 3000 -> 500
    assert "cache Windows refills" in result["message"]


def test_never_trims_protected_foreground_self_game_anticheat_or_tiny(machine):
    api = FakeApi(foreground=200)
    run(make(api))
    assert sorted(api.trimmed) == [100, 101]
    for pid in (0, 4, 200, 201, 202, 300, 310, 311, 320, 330, 340, 350, 360):
        assert pid not in api.trimmed, pid


def test_foreground_family_children_and_same_name_processes_are_excluded(machine):
    reasons = make(FakeApi(foreground=200)).protected_pids(
        protected_names=set(), self_pids=set(), watched_games=[], trigger_exe=None,
    )
    assert reasons[200] == "foreground" and reasons[201] == "foreground" and reasons[202] == "foreground"
    assert reasons[0] == "system" and reasons[4] == "system" and reasons[340] == "small" and reasons[330] == "anticheat"


def test_not_elevated_still_trims_but_system_steps_need_admin(machine):
    api = FakeApi(privileges=(), foreground=200)
    result = run(make(api))
    by_id = {s["id"]: s for s in result["steps"]}
    assert by_id["working_sets"]["ok"] is True and sorted(api.trimmed) == [100, 101]
    for step in ("file_cache", "modified_list", "low_priority_standby", "standby_list", "combine", "registry"):
        assert by_id[step]["ok"] is False and by_id[step]["reason"] == "needs_admin"
    assert not [c for c in api.calls if c[0] in ("nt", "file_cache")]
    assert result["needs_admin"] is True and "Admin mode" in result["message"]
    assert result["elevated"] is False


def test_only_quota_privilege_still_flushes_file_cache(machine):
    api = FakeApi(privileges=(mc.PRIV_QUOTA,))
    by_id = {s["id"]: s for s in run(make(api))["steps"]}
    assert by_id["file_cache"]["ok"] is True and by_id["modified_list"]["reason"] == "needs_admin"


@pytest.mark.parametrize("status,reason", [
    (0, None), (0xC0000061, "needs_admin"), (0xC0000022, "access_denied"), (0xC0000003, "unsupported"), (0xC0000005, "error"),
])
def test_ntstatus_mapping(status, reason):
    assert mc.map_ntstatus(status)["reason"] == reason
    assert mc.map_ntstatus(status)["ok"] is (status == 0)
    assert mc.map_ntstatus(status | 0x100000000)["reason"] == reason  # high bits masked


def test_ntstatus_failures_show_up_in_the_step(machine):
    api = FakeApi(statuses={(155, None): 0xC0000003, (80, 4): 0xC0000022})
    by_id = {s["id"]: s for s in run(make(api))["steps"]}
    assert by_id["registry"]["reason"] == "unsupported" and by_id["standby_list"]["reason"] == "access_denied"
    assert by_id["modified_list"]["ok"] is True


def test_region_toggles_disable_steps(machine):
    api = FakeApi()
    settings = {"memory_clean_working_sets": False, "memory_clean_file_cache": False, "memory_clean_registry": False,
                "memory_clean_combine": False, "memory_clean_purge_standby": False}
    result = run(make(api), settings=settings)
    assert [s["id"] for s in result["steps"]] == ["modified_list"]
    assert api.trimmed == []


def test_cooldown_and_busy_guard(machine):
    now = [1000.0]
    cleaner = make(FakeApi(), clock=lambda: now[0])
    assert run(cleaner)["success"] is True
    again = run(cleaner)
    assert again["cooldown"] is True and again["success"] is False
    now[0] += 31
    assert run(cleaner)["cooldown"] is False

    busy = make(FakeApi())
    assert busy._lock.acquire(blocking=False)
    res = run(busy)
    assert res["busy"] is True and "already running" in res["message"]
    busy._lock.release()
    assert run(busy, force=True)["busy"] is False


def test_never_uses_the_global_empty_working_sets_command(machine):
    api = FakeApi()
    run(make(api))
    assert all(c[2] != 2 for c in api.calls if c[0] == "nt")
