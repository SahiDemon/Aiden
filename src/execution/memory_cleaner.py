"""Mem Reduct-style memory cleaner for Game Booster.

Runs in-process and needs Administrator for the system-wide steps (Aiden starts elevated through
its scheduled-task "Admin mode"). Without the privileges those steps are skipped with reason
`needs_admin` and the per-process working-set trim still runs. No UAC prompt is ever raised here.

Safety: it never trims PIDs 0/4, protected processes, Aiden itself (and the WebView2 children of
its parents), the foreground app with its children and same-named processes, the game that
triggered an auto-boost, any running watched game, anti-cheat services, or tiny processes.
Working sets are trimmed per process, never with the global MemoryEmptyWorkingSets command, which
would also trim the game.
"""
from __future__ import annotations

import ctypes
import re
import sys
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Set

import psutil

from src.utils.logger import get_logger

logger = get_logger(__name__)

# NtSetSystemInformation classes / commands (SYSTEM_MEMORY_LIST_COMMAND).
SYSTEM_MEMORY_LIST_INFORMATION = 80
SYSTEM_COMBINE_PHYSICAL_MEMORY_INFORMATION = 130
SYSTEM_REGISTRY_RECONCILIATION_INFORMATION = 155
MEMORY_FLUSH_MODIFIED_LIST = 3
MEMORY_PURGE_STANDBY_LIST = 4
MEMORY_PURGE_LOW_PRIORITY_STANDBY_LIST = 5

PRIV_PROFILE = "SeProfileSingleProcessPrivilege"
PRIV_QUOTA = "SeIncreaseQuotaPrivilege"

NTSTATUS_OK = 0
NTSTATUS_INVALID_INFO_CLASS = 0xC0000003
NTSTATUS_ACCESS_DENIED = 0xC0000022
NTSTATUS_PRIVILEGE_NOT_HELD = 0xC0000061

ERROR_NOT_ALL_ASSIGNED = 1300
_TOKEN_ADJUST_PRIVILEGES = 0x0020
_TOKEN_QUERY = 0x0008
_SE_PRIVILEGE_ENABLED = 0x2

MIN_TRIM_RSS_MB = 8
_ANTICHEAT_RE = re.compile(r"(easyanticheat|battleye|beservice|vgc|faceit)", re.IGNORECASE)

# Parents we must not protect the children of (shells and service hosts parent everything).
_SHELL_PARENTS = {
    "explorer.exe", "svchost.exe", "services.exe", "wininit.exe", "winlogon.exe", "taskeng.exe",
    "taskhostw.exe", "cmd.exe", "powershell.exe", "pwsh.exe", "windowsterminal.exe", "conhost.exe",
    "openconsole.exe", "code.exe", "cursor.exe", "sihost.exe",
}

STEP_LABELS = {
    "working_sets": "background app memory",
    "file_cache": "system file cache",
    "modified_list": "modified page list",
    "low_priority_standby": "low-priority standby list",
    "standby_list": "standby list",
    "combine": "memory combining",
    "registry": "registry cache",
}


class _TokenPrivileges(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("Count", ctypes.c_ulong), ("Luid", ctypes.c_longlong), ("Attributes", ctypes.c_ulong)]


class CombineInfo(ctypes.Structure):
    """MEMORY_COMBINE_INFORMATION_EX: {HANDLE Handle; ULONG_PTR PagesCombined; ULONG Flags} = 24 bytes on x64."""

    _fields_ = [("Handle", ctypes.c_void_p), ("PagesCombined", ctypes.c_size_t), ("Flags", ctypes.c_ulong)]


class _PerformanceInformation(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_ulong), ("CommitTotal", ctypes.c_size_t), ("CommitLimit", ctypes.c_size_t),
        ("CommitPeak", ctypes.c_size_t), ("PhysicalTotal", ctypes.c_size_t),
        ("PhysicalAvailable", ctypes.c_size_t), ("SystemCache", ctypes.c_size_t),
        ("KernelTotal", ctypes.c_size_t), ("KernelPaged", ctypes.c_size_t),
        ("KernelNonpaged", ctypes.c_size_t), ("PageSize", ctypes.c_size_t),
        ("HandleCount", ctypes.c_ulong), ("ProcessCount", ctypes.c_ulong), ("ThreadCount", ctypes.c_ulong),
    ]


class NtMemoryApi:
    """Thin wrapper over the Win32/NT calls so tests can swap in a fake."""

    def is_elevated(self) -> bool:
        if sys.platform != "win32":
            return False
        try:
            from src.utils.elevation import is_elevated
            return is_elevated()
        except Exception:
            return False

    def enable_privilege(self, name: str) -> bool:
        """Enable a privilege on this process's token. False when the token doesn't hold it (error 1300)."""
        if sys.platform != "win32":
            return False
        try:
            advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.GetCurrentProcess.restype = ctypes.c_void_p
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            advapi32.OpenProcessToken.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_void_p)]
            advapi32.LookupPrivilegeValueW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_longlong)]
            advapi32.AdjustTokenPrivileges.argtypes = [
                ctypes.c_void_p, ctypes.c_bool, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p,
            ]
            token = ctypes.c_void_p()
            if not advapi32.OpenProcessToken(
                kernel32.GetCurrentProcess(), _TOKEN_ADJUST_PRIVILEGES | _TOKEN_QUERY, ctypes.byref(token)
            ):
                return False
            try:
                luid = ctypes.c_longlong()
                if not advapi32.LookupPrivilegeValueW(None, name, ctypes.byref(luid)):
                    return False
                tp = _TokenPrivileges(Count=1, Luid=luid.value, Attributes=_SE_PRIVILEGE_ENABLED)
                ctypes.set_last_error(0)
                ok = advapi32.AdjustTokenPrivileges(token, False, ctypes.byref(tp), ctypes.sizeof(tp), None, None)
                return bool(ok) and ctypes.get_last_error() != ERROR_NOT_ALL_ASSIGNED
            finally:
                kernel32.CloseHandle(token)
        except Exception as exc:
            logger.debug("enable_privilege(%s) failed: %s", name, exc)
            return False

    def nt_set(self, info_class: int, buf: Any = None, length: int = 0) -> int:
        """NtSetSystemInformation; returns the NTSTATUS as an unsigned 32-bit value."""
        if sys.platform != "win32":
            return NTSTATUS_INVALID_INFO_CLASS
        ntdll = ctypes.WinDLL("ntdll")
        ntdll.NtSetSystemInformation.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong]
        ntdll.NtSetSystemInformation.restype = ctypes.c_long
        ptr = ctypes.byref(buf) if buf is not None else None
        return int(ntdll.NtSetSystemInformation(info_class, ptr, length)) & 0xFFFFFFFF

    def set_file_cache_size(self) -> bool:
        """Flush the system file cache: SetSystemFileCacheSize(SIZE_MAX, SIZE_MAX, 0). Needs SeIncreaseQuota."""
        if sys.platform != "win32":
            return False
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.SetSystemFileCacheSize.argtypes = [ctypes.c_size_t, ctypes.c_size_t, ctypes.c_ulong]
            kernel32.SetSystemFileCacheSize.restype = ctypes.c_bool
            size_max = ctypes.c_size_t(-1).value
            return bool(kernel32.SetSystemFileCacheSize(size_max, size_max, 0))
        except Exception as exc:
            logger.debug("SetSystemFileCacheSize failed: %s", exc)
            return False

    def empty_working_set(self, pid: int) -> bool:
        if sys.platform != "win32":
            return False
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            psapi.EmptyWorkingSet.argtypes = [ctypes.c_void_p]
            handle = kernel32.OpenProcess(0x1000 | 0x0100, False, int(pid))  # QUERY_LIMITED | SET_QUOTA
            if not handle:
                return False
            try:
                return bool(psapi.EmptyWorkingSet(handle))
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False

    def foreground_pid(self) -> Optional[int]:
        if sys.platform != "win32":
            return None
        try:
            user32 = ctypes.windll.user32
            hwnd = user32.GetForegroundWindow()
            if not hwnd:
                return None
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            return int(pid.value) or None
        except Exception:
            return None

    def cached_memory_mb(self) -> float:
        """System file cache size in MB (0 when unavailable)."""
        if sys.platform != "win32":
            return 0.0
        try:
            info = _PerformanceInformation()
            info.cb = ctypes.sizeof(info)
            psapi = ctypes.WinDLL("psapi")
            psapi.GetPerformanceInfo.argtypes = [ctypes.POINTER(_PerformanceInformation), ctypes.c_ulong]
            if not psapi.GetPerformanceInfo(ctypes.byref(info), info.cb):
                return 0.0
            return round(info.SystemCache * info.PageSize / (1024 * 1024), 1)
        except Exception:
            return 0.0


def map_ntstatus(status: int) -> Dict[str, Any]:
    """NTSTATUS -> {ok, reason}."""
    status &= 0xFFFFFFFF
    if status == NTSTATUS_OK:
        return {"ok": True, "reason": None}
    if status == NTSTATUS_PRIVILEGE_NOT_HELD:
        return {"ok": False, "reason": "needs_admin"}
    if status == NTSTATUS_ACCESS_DENIED:
        return {"ok": False, "reason": "access_denied"}
    if status == NTSTATUS_INVALID_INFO_CLASS:
        return {"ok": False, "reason": "unsupported"}
    return {"ok": False, "reason": "error"}


def _step(step_id: str, ok: bool, reason: Optional[str] = None, detail: str = "") -> Dict[str, Any]:
    return {"id": step_id, "ok": ok, "reason": reason, "detail": detail}


class MemoryCleaner:
    """Runs the ordered clean-up steps; one run at a time, with a cooldown."""

    def __init__(
        self,
        api: Optional[NtMemoryApi] = None,
        clock: Callable[[], float] = time.monotonic,
        settle_seconds: float = 0.3,
    ):
        self.api = api or NtMemoryApi()
        self._clock = clock
        self._settle_seconds = settle_seconds
        self._lock = threading.Lock()
        self._last_run: Optional[float] = None
        self.last_result: Optional[Dict[str, Any]] = None

    # ---- exclusions ----

    def protected_pids(
        self,
        *,
        protected_names: Set[str],
        self_pids: Set[int],
        watched_games: Iterable[str],
        trigger_exe: Optional[str],
        processes: Optional[List[Any]] = None,
    ) -> Dict[int, str]:
        """Map pid -> reason for every process that must never be trimmed."""
        procs = processes if processes is not None else list(psutil.process_iter(["pid", "name", "memory_info"]))
        watched = {str(g).lower() for g in watched_games if g}
        trigger = (trigger_exe or "").lower()
        fg_pid = self.api.foreground_pid()
        fg_name = ""
        info_by_pid: Dict[int, Dict[str, Any]] = {}
        for proc in procs:
            try:
                info = proc.info
                info_by_pid[int(info["pid"])] = info
            except Exception:
                continue
        if fg_pid and fg_pid in info_by_pid:
            fg_name = str(info_by_pid[fg_pid].get("name") or "").lower()

        fg_family: Set[int] = set()
        if fg_pid:
            fg_family.add(fg_pid)
            try:
                fg_family.update(c.pid for c in psutil.Process(fg_pid).children(recursive=True))
            except Exception:
                pass

        reasons: Dict[int, str] = {}
        for pid, info in info_by_pid.items():
            name = str(info.get("name") or "").lower()
            if pid in (0, 4):
                reasons[pid] = "system"
            elif pid in self_pids:
                reasons[pid] = "aiden"
            elif name in protected_names:
                reasons[pid] = "protected"
            elif pid in fg_family or (fg_name and name == fg_name):
                reasons[pid] = "foreground"
            elif trigger and name == trigger:
                reasons[pid] = "boost_game"
            elif name in watched:
                reasons[pid] = "watched_game"
            elif _ANTICHEAT_RE.search(name):
                reasons[pid] = "anticheat"
            else:
                mem = info.get("memory_info")
                rss_mb = (mem.rss / (1024 * 1024)) if mem is not None else 0.0
                if rss_mb < MIN_TRIM_RSS_MB:
                    reasons[pid] = "small"
        return reasons

    # ---- run ----

    def clean(
        self,
        *,
        settings: Dict[str, Any],
        protected_names: Set[str],
        self_pids: Set[int],
        watched_games: Iterable[str] = (),
        trigger_exe: Optional[str] = None,
        force: bool = False,
    ) -> Dict[str, Any]:
        cooldown = float(settings.get("memory_clean_cooldown_seconds", 30) or 0)
        if self._last_run is not None and not force and cooldown > 0 and self._clock() - self._last_run < cooldown:
            return {
                "success": False, "busy": False, "cooldown": True, "elevated": self.api.is_elevated(),
                "message": "Memory was cleaned a moment ago; wait a few seconds before cleaning again.",
                "steps": [], "freed_mb": 0.0,
            }
        if not self._lock.acquire(blocking=False):
            return {
                "success": False, "busy": True, "cooldown": False, "elevated": self.api.is_elevated(),
                "message": "A memory clean is already running.", "steps": [], "freed_mb": 0.0,
            }
        try:
            result = self._run(settings, protected_names, self_pids, watched_games, trigger_exe)
            self._last_run = self._clock()
            self.last_result = result
            return result
        finally:
            self._lock.release()

    def _snapshot(self) -> Dict[str, float]:
        try:
            available = round(psutil.virtual_memory().available / (1024 * 1024), 1)
        except Exception:
            available = 0.0
        return {"available_mb": available, "cache_mb": float(self.api.cached_memory_mb() or 0.0)}

    def _run(self, settings, protected_names, self_pids, watched_games, trigger_exe) -> Dict[str, Any]:
        elevated = self.api.is_elevated()
        before = self._snapshot()
        steps: List[Dict[str, Any]] = []

        def enabled(key: str, default: bool = True) -> bool:
            return bool(settings.get(key, default))

        # Privileges are enabled once; a missing one (error 1300) means "not elevated".
        has_profile = self.api.enable_privilege(PRIV_PROFILE)
        has_quota = self.api.enable_privilege(PRIV_QUOTA)

        trimmed = 0
        if enabled("memory_clean_working_sets"):
            procs = list(psutil.process_iter(["pid", "name", "memory_info"]))
            excluded = self.protected_pids(
                protected_names=protected_names, self_pids=self_pids, watched_games=watched_games,
                trigger_exe=trigger_exe, processes=procs,
            )
            candidates = [int(p.info["pid"]) for p in procs if int(p.info["pid"]) not in excluded]
            trimmed = sum(1 for pid in candidates if self.api.empty_working_set(pid))
            steps.append(_step("working_sets", True, None, f"{trimmed} of {len(candidates)} background processes trimmed"))

        if enabled("memory_clean_file_cache"):
            if not has_quota:
                steps.append(_step("file_cache", False, "needs_admin"))
            else:
                ok = self.api.set_file_cache_size()
                steps.append(_step("file_cache", ok, None if ok else "error"))

        def nt_step(step_id: str, info_class: int, buf: Any, length: int) -> None:
            if not has_profile:
                steps.append(_step(step_id, False, "needs_admin"))
                return
            status = self.api.nt_set(info_class, buf, length)
            mapped = map_ntstatus(status)
            steps.append(_step(step_id, mapped["ok"], mapped["reason"], "" if mapped["ok"] else f"0x{status:08X}"))

        if enabled("memory_clean_modified"):
            nt_step("modified_list", SYSTEM_MEMORY_LIST_INFORMATION, ctypes.c_int(MEMORY_FLUSH_MODIFIED_LIST), 4)
        if enabled("memory_clean_purge_standby"):
            nt_step("low_priority_standby", SYSTEM_MEMORY_LIST_INFORMATION, ctypes.c_int(MEMORY_PURGE_LOW_PRIORITY_STANDBY_LIST), 4)
            nt_step("standby_list", SYSTEM_MEMORY_LIST_INFORMATION, ctypes.c_int(MEMORY_PURGE_STANDBY_LIST), 4)
        if enabled("memory_clean_combine"):
            info = CombineInfo()
            nt_step("combine", SYSTEM_COMBINE_PHYSICAL_MEMORY_INFORMATION, info, ctypes.sizeof(info))
        if enabled("memory_clean_registry"):
            nt_step("registry", SYSTEM_REGISTRY_RECONCILIATION_INFORMATION, None, 0)

        if self._settle_seconds:
            time.sleep(self._settle_seconds)
        after = self._snapshot()
        available_gain = max(0.0, round(after["available_mb"] - before["available_mb"], 1))
        cache_released = max(0.0, round(before["cache_mb"] - after["cache_mb"], 1))
        freed = max(available_gain, cache_released)

        skipped_admin = [s["id"] for s in steps if s["reason"] == "needs_admin"]
        failed = [s["id"] for s in steps if not s["ok"] and s["reason"] not in ("needs_admin",)]
        done_system = [s["id"] for s in steps if s["ok"] and s["id"] != "working_sets"]

        parts: List[str] = []
        if trimmed:
            parts.append(f"trimmed {trimmed} background process{'es' if trimmed != 1 else ''}")
        if done_system:
            parts.append("cleared " + ", ".join(STEP_LABELS[i] for i in done_system[:3]) + (f" +{len(done_system) - 3} more" if len(done_system) > 3 else ""))
        if freed >= 50:
            lead = f"Freed about {freed / 1024:.1f} GB" if freed >= 1024 else f"Freed about {freed:.0f} MB"
            message = f"{lead} ({'; '.join(parts)})." if parts else f"{lead}."
        elif parts:
            message = f"Memory cleaned ({'; '.join(parts)}), but little changed."
        else:
            message = "Nothing to clean right now."
        message += " Most of this is cache Windows refills as needed, so some apps may reload pages."
        if skipped_admin:
            message += " Some steps need Administrator rights; turn on Admin mode so Aiden starts elevated."
        if failed:
            message += f" Windows refused: {', '.join(STEP_LABELS[i] for i in failed[:3])}."

        return {
            "success": bool(done_system or trimmed or freed),
            "busy": False,
            "cooldown": False,
            "elevated": elevated,
            "needs_admin": bool(skipped_admin),
            "available_before_mb": before["available_mb"],
            "available_after_mb": after["available_mb"],
            "cache_released_mb": cache_released,
            "freed_mb": freed,
            "trimmed_processes": trimmed,
            "steps": steps,
            "message": message,
        }
