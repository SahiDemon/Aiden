"""
Game Booster & App Manager
Razer Cortex-style process manager with Close & Restore, Super Sleep (suspend + RAM trim),
Windows EcoQoS efficiency mode, power plan switching, and crash-safe session snapshots.
"""
from __future__ import annotations

import asyncio
import base64
import ctypes
import os
import re
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

import psutil

from src.execution.memory_cleaner import MemoryCleaner, _SHELL_PARENTS
from src.execution.system_controller import SystemController, get_system_controller
from src.utils.elevation import is_elevated, launch_with_shell_token, open_in_explorer
from src.utils.booster_store import (
    BoosterStore,
    CURATED_WINDOWS_SERVICES,
    VALID_APP_ACTIONS,
)
from src.utils.logger import get_logger
from src.utils.websocket_broadcast import broadcast_message

logger = get_logger(__name__)

# Core Windows, security, driver, and Aiden processes that must never be closed or suspended.
PROTECTED_PROCESSES: Set[str] = {
    "system", "system idle process", "registry", "memory compression",
    "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe", "services.exe",
    "lsass.exe", "lsaiso.exe", "svchost.exe", "dwm.exe", "explorer.exe",
    "fontdrvhost.exe", "sihost.exe", "taskhostw.exe", "ctfmon.exe",
    "runtimebroker.exe", "searchhost.exe", "searchindexer.exe",
    "startmenuexperiencehost.exe", "shellexperiencehost.exe", "textinputhost.exe",
    "applicationframehost.exe", "audiodg.exe", "spoolsv.exe", "dllhost.exe",
    "conhost.exe", "wmiprvse.exe", "msmpeng.exe", "mpdefendercoreservice.exe",
    "nissrv.exe", "securityhealthservice.exe", "securityhealthsystray.exe",
    "nvdisplay.container.exe", "nvcontainer.exe", "amdrsserv.exe",
    "radeonsoftware.exe", "igfxem.exe", "cloudflared.exe", "aiden.exe",
    "taskmgr.exe", "perfmon.exe", "windowsterminal.exe", "cmd.exe",
    "powershell.exe", "pwsh.exe",
}

_APP_CATEGORIES: Dict[str, Tuple[str, str]] = {
    # exe -> (category, recommended_action)
    "chrome.exe": ("browser", "close"),
    "msedge.exe": ("browser", "close"),
    "brave.exe": ("browser", "close"),
    "firefox.exe": ("browser", "close"),
    "opera.exe": ("browser", "close"),
    "vivaldi.exe": ("browser", "close"),
    "code.exe": ("ide", "suspend"),
    "cursor.exe": ("ide", "suspend"),
    "pycharm64.exe": ("ide", "suspend"),
    "idea64.exe": ("ide", "suspend"),
    "devenv.exe": ("ide", "suspend"),
    "notion.exe": ("productivity", "close"),
    "slack.exe": ("chat", "close"),
    "teams.exe": ("chat", "close"),
    "ms-teams.exe": ("chat", "close"),
    "discord.exe": ("chat", "eco"),
    "spotify.exe": ("media", "eco"),
    "obs64.exe": ("media", "eco"),
    "docker desktop.exe": ("dev", "close"),
    "postman.exe": ("dev", "close"),
    "figma.exe": ("creative", "suspend"),
    "photoshop.exe": ("creative", "suspend"),
    "blender.exe": ("creative", "suspend"),
    "onedrive.exe": ("utility", "close"),
    "steam.exe": ("launcher", "keep"),
    "epicgameslauncher.exe": ("launcher", "keep"),
    "battle.net.exe": ("launcher", "keep"),
    "riotclientservices.exe": ("launcher", "keep"),
}

_FRIENDLY_NAMES: Dict[str, str] = {
    "chrome.exe": "Google Chrome",
    "msedge.exe": "Microsoft Edge",
    "brave.exe": "Brave Browser",
    "firefox.exe": "Firefox",
    "code.exe": "VS Code",
    "cursor.exe": "Cursor",
    "discord.exe": "Discord",
    "spotify.exe": "Spotify",
    "slack.exe": "Slack",
    "notion.exe": "Notion",
    "obs64.exe": "OBS Studio",
    "docker desktop.exe": "Docker Desktop",
    "onedrive.exe": "OneDrive",
    "teams.exe": "Microsoft Teams",
    "ms-teams.exe": "Microsoft Teams",
    "steam.exe": "Steam",
    "epicgameslauncher.exe": "Epic Games Launcher",
    "photoshop.exe": "Adobe Photoshop",
    "blender.exe": "Blender",
    "figma.exe": "Figma",
    "postman.exe": "Postman",
}

_IGNORED_GAME_EXE_RE = re.compile(
    r"(unins|setup|install|redist|vcredist|dxsetup|crash|report|updater|helper|launcher|anticheat|easyanticheat|battleye|cef|subprocess|unitycrash)",
    re.IGNORECASE,
)

# Apps that hold live voice/audio/VPN/streaming sockets where Super Sleep can drop connections.
SUSPEND_RISK_APPS: Set[str] = {
    "discord.exe", "spotify.exe", "obs64.exe", "teams.exe", "ms-teams.exe",
    "zoom.exe", "tailscaled.exe", "wireguard.exe", "openvpn.exe", "nordvpn.exe",
    "voicemeeter.exe", "voicemeeterpro.exe", "nvidia broadcast.exe",
}

# Win32 constants
_WM_CLOSE = 0x0010
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_PROCESS_SET_INFORMATION = 0x0200
_PROCESS_SET_QUOTA = 0x0100
_PROCESS_POWER_THROTTLING = 4
_PROCESS_POWER_THROTTLING_EXECUTION_SPEED = 0x1
_BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
_NORMAL_PRIORITY_CLASS = 0x00000020
_HIGH_PRIORITY_CLASS = 0x00000080
_ERROR_ELEVATION_REQUIRED = 740
_ERROR_CANCELLED = 1223
_SEE_MASK_NOCLOSEPROCESS = 0x00000040
_SEE_MASK_NOASYNC = 0x00000100
_SW_HIDE = 0
_SW_SHOWNORMAL = 1
_WAIT_TIMEOUT = 0x00000102

# Human-readable text for restore/close failure codes shown in the dashboard and voice replies.
FAILURE_REASONS: Dict[str, str] = {
    "elevation_required": "needs Administrator rights",
    "access_denied": "needs Administrator rights",
    "cancelled": "Administrator prompt was declined",
    "not_found": "its program file no longer exists",
    "no_path": "Aiden couldn't read where it's installed",
    "error": "Windows refused to start it",
    "respawned": "it reopens by itself (a Windows service restarts it)",
    "still_running": "it is still running",
}
_ADMIN_REASONS = {"elevation_required", "access_denied", "cancelled"}


class _PowerThrottlingState(ctypes.Structure):
    _fields_ = [
        ("Version", ctypes.c_ulong),
        ("ControlMask", ctypes.c_ulong),
        ("StateMask", ctypes.c_ulong),
    ]


class _ShellExecuteInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_ulong),
        ("fMask", ctypes.c_ulong),
        ("hwnd", ctypes.c_void_p),
        ("lpVerb", ctypes.c_wchar_p),
        ("lpFile", ctypes.c_wchar_p),
        ("lpParameters", ctypes.c_wchar_p),
        ("lpDirectory", ctypes.c_wchar_p),
        ("nShow", ctypes.c_int),
        ("hInstApp", ctypes.c_void_p),
        ("lpIDList", ctypes.c_void_p),
        ("lpClass", ctypes.c_wchar_p),
        ("hkeyClass", ctypes.c_void_p),
        ("dwHotKey", ctypes.c_ulong),
        ("hIconOrMonitor", ctypes.c_void_p),
        ("hProcess", ctypes.c_void_p),
    ]


def _ps_quote(value: str) -> str:
    """Quote a string literal for PowerShell (single quotes, doubled inside)."""
    return "'" + str(value).replace("'", "''") + "'"


_PS_NT_TYPE = (
    "Add-Type -Namespace AidenBoost -Name Nt -MemberDefinition "
    "'[DllImport(\"ntdll.dll\")] public static extern int NtSuspendProcess(IntPtr h); "
    "[DllImport(\"ntdll.dll\")] public static extern int NtResumeProcess(IntPtr h);' "
    "-ErrorAction SilentlyContinue"
)


class Win32ProcessOps:
    """Thin wrapper around Windows process APIs so unit tests can mock them cleanly."""

    @staticmethod
    def send_wm_close(pids: Iterable[int]) -> int:
        if sys.platform != "win32":
            return 0
        target_pids = set(pids)
        if not target_pids:
            return 0
        sent = 0
        try:
            user32 = ctypes.windll.user32
            WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

            def _enum_cb(hwnd, _lparam):
                nonlocal sent
                if not user32.IsWindowVisible(hwnd):
                    return True
                proc_id = ctypes.c_ulong()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(proc_id))
                if proc_id.value in target_pids:
                    user32.PostMessageW(hwnd, _WM_CLOSE, 0, 0)
                    sent += 1
                return True

            user32.EnumWindows(WNDENUMPROC(_enum_cb), 0)
        except Exception as exc:
            logger.debug("WM_CLOSE failed: %s", exc)
        return sent

    @staticmethod
    def empty_working_set(pid: int) -> bool:
        """Flush a suspended process's physical RAM pages to the pagefile."""
        if sys.platform != "win32":
            return False
        try:
            kernel32 = ctypes.windll.kernel32
            psapi = ctypes.windll.psapi
            handle = kernel32.OpenProcess(
                _PROCESS_QUERY_LIMITED_INFORMATION | _PROCESS_SET_QUOTA, False, int(pid)
            )
            if not handle:
                return False
            try:
                return bool(psapi.EmptyWorkingSet(handle))
            finally:
                kernel32.CloseHandle(handle)
        except Exception as exc:
            logger.debug("EmptyWorkingSet failed for PID %s: %s", pid, exc)
            return False

    @staticmethod
    def set_eco_qos(pid: int, enable: bool) -> bool:
        """Enable or disable Windows 11 Efficiency Mode (EcoQoS) + Below Normal priority."""
        if sys.platform != "win32":
            return False
        try:
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(_PROCESS_SET_INFORMATION, False, int(pid))
            if not handle:
                return False
            try:
                priority = _BELOW_NORMAL_PRIORITY_CLASS if enable else _NORMAL_PRIORITY_CLASS
                kernel32.SetPriorityClass(handle, priority)

                state = _PowerThrottlingState(
                    Version=1,
                    ControlMask=_PROCESS_POWER_THROTTLING_EXECUTION_SPEED,
                    StateMask=_PROCESS_POWER_THROTTLING_EXECUTION_SPEED if enable else 0,
                )
                kernel32.SetProcessInformation(
                    handle,
                    _PROCESS_POWER_THROTTLING,
                    ctypes.byref(state),
                    ctypes.sizeof(state),
                )
                return True
            finally:
                kernel32.CloseHandle(handle)
        except Exception as exc:
            logger.debug("EcoQoS update failed for PID %s: %s", pid, exc)
            return False

    @staticmethod
    def set_high_priority(pid: int, enable: bool) -> bool:
        """Raise or restore a game process's Windows CPU priority class."""
        if sys.platform != "win32":
            return False
        try:
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(_PROCESS_SET_INFORMATION, False, int(pid))
            if not handle:
                return False
            try:
                priority = _HIGH_PRIORITY_CLASS if enable else _NORMAL_PRIORITY_CLASS
                return bool(kernel32.SetPriorityClass(handle, priority))
            finally:
                kernel32.CloseHandle(handle)
        except Exception as exc:
            logger.debug("Priority update failed for PID %s: %s", pid, exc)
            return False

    @staticmethod
    def control_service(service_name: str, action: str) -> bool:
        """Start or stop a Windows service via `sc` (requires elevation on most systems)."""
        if sys.platform != "win32" or action not in {"start", "stop"}:
            return False
        try:
            res = subprocess.run(
                ["sc", action, service_name],
                capture_output=True,
                text=True,
                timeout=10,
            )
            return res.returncode == 0
        except Exception as exc:
            logger.debug("Service %s %s failed: %s", action, service_name, exc)
            return False

    @staticmethod
    def launch_detached(exe: str, cwd: Optional[str] = None) -> bool:
        ok, _reason = Win32ProcessOps.launch_app(exe, cwd, allow_elevation_prompt=False)
        return ok

    @staticmethod
    def is_elevated() -> bool:
        if sys.platform != "win32":
            return False
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False

    @staticmethod
    def _shell_execute(
        file: str,
        params: Optional[str] = None,
        cwd: Optional[str] = None,
        verb: str = "open",
        show: int = _SW_SHOWNORMAL,
        wait_seconds: Optional[float] = None,
    ) -> Tuple[bool, str, Optional[int]]:
        """ShellExecuteExW wrapper. Returns (ok, reason, exit_code_if_waited).

        ShellExecute (unlike CreateProcess) shows the UAC consent prompt for programs that
        need elevation, so it's how Aiden asks the user for admin rights per action.
        """
        if sys.platform != "win32":
            return False, "error", None
        try:
            shell32 = ctypes.WinDLL("shell32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            info = _ShellExecuteInfo()
            info.cbSize = ctypes.sizeof(_ShellExecuteInfo)
            info.fMask = _SEE_MASK_NOASYNC | (_SEE_MASK_NOCLOSEPROCESS if wait_seconds else 0)
            info.lpVerb = verb
            info.lpFile = file
            info.lpParameters = params
            info.lpDirectory = cwd if cwd and Path(cwd).exists() else None
            info.nShow = show
            shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(_ShellExecuteInfo)]
            shell32.ShellExecuteExW.restype = ctypes.c_bool
            if not shell32.ShellExecuteExW(ctypes.byref(info)):
                err = ctypes.get_last_error()
                if err == _ERROR_CANCELLED:
                    return False, "cancelled", None
                if err in (2, 3):
                    return False, "not_found", None
                logger.warning("ShellExecuteEx(%s %s) failed: WinError %s", verb, file, err)
                return False, "error", None
            if not wait_seconds or not info.hProcess:
                return True, "ok", None
            try:
                kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
                kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
                kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
                res = kernel32.WaitForSingleObject(info.hProcess, int(wait_seconds * 1000))
                if res == _WAIT_TIMEOUT:
                    return False, "timeout", None
                code = ctypes.c_ulong()
                kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
                return code.value == 0, "ok" if code.value == 0 else "error", int(code.value)
            finally:
                kernel32.CloseHandle(info.hProcess)
        except Exception as exc:
            logger.warning("ShellExecuteEx failed for %s: %s", file, exc)
            return False, "error", None

    @staticmethod
    def launch_app(
        exe: str, cwd: Optional[str] = None, allow_elevation_prompt: bool = False
    ) -> Tuple[bool, str]:
        """Relaunch a closed app. Returns (ok, reason) where reason is a FAILURE_REASONS key or 'ok'.

        Apps whose manifest requires Administrator (WinError 740) can't start via CreateProcess
        from a non-elevated Aiden. When the user triggered the restore, hand them to ShellExecute
        so Windows shows its UAC prompt instead of failing silently.
        """
        if not exe:
            return False, "no_path"
        if not Path(exe).exists():
            return False, "not_found"
        try:
            kwargs: Dict[str, Any] = {
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
            }
            if cwd and Path(cwd).exists():
                kwargs["cwd"] = cwd
            if sys.platform == "win32":
                # Aiden may run elevated (Admin mode); relaunched apps must run as the normal user.
                if is_elevated():
                    started, error = launch_with_shell_token([exe], cwd)
                    if started:
                        return True, "ok"
                    if error == _ERROR_ELEVATION_REQUIRED:
                        # The app's manifest needs Administrator: never a surprise UAC on an automatic restore.
                        if not allow_elevation_prompt:
                            return False, "elevation_required"
                        ok, reason, _ = Win32ProcessOps._shell_execute(exe, cwd=cwd, verb="runas")
                        return ok, ("ok" if ok else reason)
                    # No usable shell token: let explorer open it unelevated, but only for a user-triggered restore
                    # (explorer shows UAC for admin-manifest apps). Never fall through to an elevated Popen.
                    if allow_elevation_prompt and open_in_explorer(exe):
                        return True, "ok"
                    return False, "error"
                base_flags = (
                    subprocess.DETACHED_PROCESS
                    | subprocess.CREATE_NEW_PROCESS_GROUP
                )
                breakaway = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000)
                kwargs["creationflags"] = base_flags | breakaway
                try:
                    subprocess.Popen([exe], **kwargs)
                    return True, "ok"
                except PermissionError:
                    kwargs["creationflags"] = base_flags
            subprocess.Popen([exe], **kwargs)
            return True, "ok"
        except OSError as exc:
            winerror = getattr(exc, "winerror", None)
            if winerror == _ERROR_ELEVATION_REQUIRED:
                if not allow_elevation_prompt:
                    return False, "elevation_required"
                ok, reason, _ = Win32ProcessOps._shell_execute(exe, cwd=cwd, verb="runas")
                return ok, ("ok" if ok else reason)
            if winerror == 5:
                # Packaged / protected apps (e.g. WindowsApps) refuse CreateProcess but open via the shell.
                ok, reason, _ = Win32ProcessOps._shell_execute(exe, cwd=cwd)
                return ok, ("ok" if ok else "access_denied")
            logger.warning("Failed to relaunch %s: %s", exe, exc)
            return False, "error"
        except Exception as exc:
            logger.warning("Failed to relaunch %s: %s", exe, exc)
            return False, "error"

    @staticmethod
    def run_elevated_powershell(script: str, timeout_seconds: float = 90.0) -> Tuple[bool, str]:
        """Run a PowerShell script as Administrator, showing one UAC prompt if Aiden isn't elevated."""
        if sys.platform != "win32" or not script.strip():
            return False, "error"
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        args = f"-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -EncodedCommand {encoded}"
        if Win32ProcessOps.is_elevated():
            try:
                res = subprocess.run(
                    ["powershell.exe", *args.split(" ")],
                    capture_output=True,
                    text=True,
                    timeout=timeout_seconds,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                return res.returncode == 0, "ok" if res.returncode == 0 else "error"
            except Exception as exc:
                logger.warning("Elevated PowerShell failed: %s", exc)
                return False, "error"
        ok, reason, _code = Win32ProcessOps._shell_execute(
            "powershell.exe", params=args, verb="runas", show=_SW_HIDE, wait_seconds=timeout_seconds
        )
        return ok, reason


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _friendly_app_name(exe_name: str, exe_path: str = "") -> str:
    lower = exe_name.lower()
    if lower in _FRIENDLY_NAMES:
        return _FRIENDLY_NAMES[lower]
    stem = Path(exe_name).stem
    if stem:
        return stem[:1].upper() + stem[1:]
    if exe_path:
        return Path(exe_path).stem
    return exe_name


class GameBooster:
    """Core Razer Cortex-style booster engine for Aiden."""

    def __init__(
        self,
        store: Optional[BoosterStore] = None,
        system_controller: Optional[SystemController] = None,
        win32_ops: Optional[Win32ProcessOps] = None,
        memory_cleaner: Optional[MemoryCleaner] = None,
    ):
        self.store = store or BoosterStore()
        self.system_controller = system_controller or get_system_controller()
        self.win32 = win32_ops or Win32ProcessOps()
        self._lock = asyncio.Lock()
        self._cleaner = memory_cleaner or MemoryCleaner()
        self._config = self.store.load_config()
        self._session_state = self.store.load_session_state()

    def _self_protected_pids(self) -> Set[int]:
        """Protect Aiden's own process, parent guardian, and direct children."""
        protected: Set[int] = set()
        try:
            me = psutil.Process(os.getpid())
            protected.add(me.pid)
            for parent in me.parents():
                protected.add(parent.pid)
                # Cover the whole app tree (WebView2 helpers under the desktop shell), but never the
                # children of explorer/svchost/terminals, which would shield every app.
                try:
                    if parent.name().lower() not in _SHELL_PARENTS:
                        protected.update(c.pid for c in parent.children(recursive=True))
                except Exception:
                    pass
            for child in me.children(recursive=True):
                protected.add(child.pid)
        except Exception:
            protected.add(os.getpid())
        return protected

    def _protected_exe_names(self) -> Set[str]:
        extras = {str(x).lower() for x in self._config.get("protected_extras", [])}
        return PROTECTED_PROCESSES | extras

    def _is_protected(self, exe_name: str, pids: Iterable[int], self_pids: Set[int]) -> bool:
        if exe_name.lower() in self._protected_exe_names():
            return True
        if any(pid in self_pids for pid in pids):
            return True
        return False

    # ---- Live process helpers (PID-reuse safe) ----

    @staticmethod
    def _proc_name(proc: Any) -> str:
        name_fn = getattr(proc, "name", None)
        if callable(name_fn):
            return str(name_fn() or "")
        return str((getattr(proc, "info", None) or {}).get("name") or "")

    def _live_record_pids(self, record: Dict[str, Any]) -> List[int]:
        """PIDs from a record that still exist AND still belong to the same exe (Windows reuses PIDs)."""
        key = str(record.get("key") or "").lower()
        alive: List[int] = []
        for pid in record.get("pids") or []:
            try:
                proc = psutil.Process(int(pid))
                name = self._proc_name(proc).lower()
                if not name or name == key:
                    alive.append(int(pid))
            except psutil.AccessDenied:
                alive.append(int(pid))
            except Exception:
                continue
        return alive

    def _running_pids_by_name(self, key: str) -> List[int]:
        key = key.lower()
        pids: List[int] = []
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                info = proc.info
                if str(info.get("name") or "").lower() == key:
                    pids.append(int(info["pid"]))
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
            except Exception:
                continue
        return pids

    def _new_instances(self, record: Dict[str, Any]) -> List[int]:
        """Instances of this exe that Aiden did NOT close (relaunched by the user or respawned by a service)."""
        original = {int(p) for p in record.get("pids") or []}
        return [pid for pid in self._running_pids_by_name(record["key"]) if pid not in original]

    @staticmethod
    def _reason_text(code: str) -> str:
        return FAILURE_REASONS.get(code, code or "unknown error")

    def _get_memory_used_mb(self) -> float:
        try:
            return round(psutil.virtual_memory().used / (1024 * 1024), 1)
        except Exception:
            return 0.0

    def _get_memory_stats(self) -> Dict[str, Any]:
        try:
            vm = psutil.virtual_memory()
            return {
                "total_gb": round(vm.total / (1024 ** 3), 1),
                "used_gb": round(vm.used / (1024 ** 3), 1),
                "available_gb": round(vm.available / (1024 ** 3), 1),
                "percent": round(vm.percent, 1),
            }
        except Exception:
            return {"total_gb": 0, "used_gb": 0, "available_gb": 0, "percent": 0}

    def list_running_app_groups(self, include_protected: bool = False) -> List[Dict[str, Any]]:
        """Return currently running apps grouped by executable with combined RAM/CPU."""
        self_pids = self._self_protected_pids()
        active_profile = self._get_profile(self._config.get("active_profile_id"))
        profile_rules = active_profile.get("app_rules", {}) if active_profile else {}

        active_session = self._session_state.get("active_session") or {}
        session_apps = {
            app["key"]: app for app in (active_session.get("apps") or []) if not app.get("restored")
        }

        groups: Dict[str, Dict[str, Any]] = {}
        for proc in psutil.process_iter(["pid", "name", "exe", "memory_info", "cpu_percent", "status", "cwd"]):
            try:
                info = proc.info
                raw_name = info.get("name") or ""
                if not raw_name:
                    continue
                key = raw_name.lower()
                pid = int(info["pid"])
                mem_info = info.get("memory_info")
                mem_mb = (mem_info.rss / (1024 * 1024)) if mem_info else 0.0
                cpu = float(info.get("cpu_percent") or 0.0)
                exe_path = info.get("exe") or ""
                status = str(info.get("status") or "running")
                cwd = info.get("cwd") or ""

                entry = groups.get(key)
                if not entry:
                    category, recommended = _APP_CATEGORIES.get(key, ("app", "close"))
                    entry = {
                        "key": key,
                        "name": raw_name,
                        "display_name": _friendly_app_name(raw_name, exe_path),
                        "exe": exe_path,
                        "cwd": cwd,
                        "pids": [],
                        "pid_count": 0,
                        "memory_mb": 0.0,
                        "cpu_percent": 0.0,
                        "category": category,
                        "recommended_action": recommended,
                        "profile_action": profile_rules.get(key, "keep"),
                        "suspended": False,
                        "suspend_risk": key in SUSPEND_RISK_APPS,
                        "requires_admin": False,
                        "session_action": None,
                    }
                    groups[key] = entry

                entry["pids"].append(pid)
                entry["pid_count"] += 1
                entry["memory_mb"] += mem_mb
                entry["cpu_percent"] += cpu
                if not entry["exe"] and exe_path:
                    entry["exe"] = exe_path
                if not entry["cwd"] and cwd:
                    entry["cwd"] = cwd
                if status == "stopped":
                    entry["suspended"] = True
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue

        result: List[Dict[str, Any]] = []
        for key, entry in groups.items():
            protected = self._is_protected(key, entry["pids"], self_pids)
            if protected and not include_protected:
                continue
            entry["protected"] = protected
            # On Windows, an unreadable exe path on a running user process strongly indicates elevation/SYSTEM ownership.
            if sys.platform == "win32" and not entry["exe"]:
                entry["requires_admin"] = True
            entry["memory_mb"] = round(entry["memory_mb"], 1)
            entry["cpu_percent"] = round(entry["cpu_percent"], 1)
            if key in session_apps:
                entry["session_action"] = session_apps[key]["action"]
            result.append(entry)

        result.sort(key=lambda item: item["memory_mb"], reverse=True)
        return result

    def get_config(self) -> Dict[str, Any]:
        return self._config

    def _get_profile(self, profile_id: Optional[str]) -> Optional[Dict[str, Any]]:
        profiles = self._config.get("profiles", {})
        if profile_id and profile_id in profiles:
            return profiles[profile_id]
        # Allow matching by friendly name (useful for voice commands).
        if profile_id:
            needle = profile_id.strip().lower()
            for profile in profiles.values():
                if profile["name"].lower() == needle or needle in profile["name"].lower():
                    return profile
        active_id = self._config.get("active_profile_id", "gaming")
        return profiles.get(active_id) or next(iter(profiles.values()), None)

    def _is_on_battery(self) -> bool:
        try:
            batt = psutil.sensors_battery()
            return bool(batt is not None and not batt.power_plugged)
        except Exception:
            return False

    def list_manageable_services(self) -> List[Dict[str, Any]]:
        """Return curated non-essential Windows services with their current live status."""
        selected = set(self._config.get("settings", {}).get("services_to_stop") or [])
        result: List[Dict[str, Any]] = []
        for svc in CURATED_WINDOWS_SERVICES:
            status = "unavailable"
            if sys.platform == "win32" and hasattr(psutil, "win_service_get"):
                try:
                    info = psutil.win_service_get(svc["name"])
                    status = info.status()
                except Exception:
                    status = "unavailable"
            result.append({
                **svc,
                "status": status,
                "selected": svc["name"] in selected,
            })
        return result

    def set_protected_extras(self, items: List[str]) -> List[str]:
        cleaned = sorted({
            (s.strip().lower() if s.strip().lower().endswith(".exe") else f"{s.strip().lower()}.exe")
            for s in items
            if str(s).strip()
        })
        self._config["protected_extras"] = cleaned
        self.store.save_config(self._config)
        return cleaned

    # ---- System RAM clean (Mem Reduct style, see memory_cleaner.py) ----

    def _watched_game_exes(self) -> List[str]:
        return [str(g.get("exe") or "").lower() for g in self._config.get("watched_games", []) if g.get("exe")]

    def _active_trigger_exe(self) -> Optional[str]:
        session = self._session_state.get("active_session") or {}
        trigger = str(session.get("trigger") or "")
        return trigger.split("auto:", 1)[1].lower() if trigger.startswith("auto:") else None

    async def clean_memory(self, trigger: str = "manual", trigger_exe: Optional[str] = None) -> Dict[str, Any]:
        """Free cached memory and trim BACKGROUND apps (never the foreground game, Aiden or protected apps).

        System-wide steps need Administrator (Aiden's Admin mode starts it elevated); without it they
        are skipped with a clear reason and the per-process trim still runs. No UAC prompt here.
        """
        result = await asyncio.to_thread(
            self._cleaner.clean,
            settings=self._config.get("settings", {}),
            protected_names=self._protected_exe_names(),
            self_pids=self._self_protected_pids(),
            watched_games=self._watched_game_exes(),
            trigger_exe=trigger_exe or self._active_trigger_exe(),
        )
        result = dict(result)
        result["trigger"] = trigger
        result["at"] = _now_iso()
        if result.get("steps"):
            self._session_state["last_clean"] = {
                k: result.get(k) for k in ("freed_mb", "trimmed_processes", "at", "message", "needs_admin")
            }
            self.store.save_session_state(self._session_state)
            await self._broadcast_status("memory_cleaned")
        result["status"] = self.get_status()
        return result

    def get_status(self) -> Dict[str, Any]:
        session = self._session_state.get("active_session")
        apps = session.get("apps", []) if session else []
        unrestored = [a for a in apps if not a.get("restored")]
        closed_count = sum(1 for a in unrestored if a.get("action") == "closed")
        suspended_count = sum(1 for a in unrestored if a.get("action") == "suspended")
        eco_count = sum(1 for a in unrestored if a.get("action") == "eco")
        stopped_services = list(session.get("stopped_services") or []) if session else []
        return {
            "active": bool(session and (unrestored or stopped_services or session.get("previous_power_plan"))),
            "session": session,
            "summary": {
                "closed_count": closed_count,
                "suspended_count": suspended_count,
                "eco_count": eco_count,
                "stopped_services_count": len(stopped_services),
                "total_managed": len(unrestored),
                "ram_freed_mb": session.get("ram_freed_mb", 0.0) if session else 0.0,
            },
            "active_profile_id": self._config.get("active_profile_id", "gaming"),
            "settings": self._config.get("settings", {}),
            "protected_extras": self._config.get("protected_extras", []),
            "on_battery": self._is_on_battery(),
            "elevated": self.win32.is_elevated(),
            "pending_restore": list(self._session_state.get("pending_restore") or []),
            "memory": self._get_memory_stats(),
            "last_clean": self._session_state.get("last_clean"),
            "last_boost_summary": self._session_state.get("last_boost_summary"),
            "history": self._session_state.get("history", [])[-5:],
        }

    async def boost(
        self,
        profile_id: Optional[str] = None,
        app_overrides: Optional[Dict[str, str]] = None,
        trigger: str = "manual",
        trigger_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Execute a boost pass: close, Super Sleep, or Eco-throttle target apps and switch power plan."""
        async with self._lock:
            profile = self._get_profile(profile_id)
            if not profile:
                return {"success": False, "message": "No boost profile found."}

            rules: Dict[str, str] = dict(profile.get("app_rules") or {})
            if app_overrides:
                for exe, action in app_overrides.items():
                    act = str(action).lower()
                    if act in VALID_APP_ACTIONS:
                        rules[str(exe).lower()] = act

            groups_list = await asyncio.to_thread(self.list_running_app_groups, False)
            running_groups = {g["key"]: g for g in groups_list}
            ram_before_mb = self._get_memory_used_mb()

            existing = self._session_state.get("active_session")
            if existing:
                session = existing
                existing_by_key = {a["key"]: a for a in session.get("apps", [])}
            else:
                session = {
                    "id": str(uuid.uuid4())[:8],
                    "profile_id": profile["id"],
                    "profile_name": profile["name"],
                    "trigger": trigger,
                    "trigger_name": trigger_name,
                    "started_at": _now_iso(),
                    "ram_before_mb": ram_before_mb,
                    "ram_after_mb": ram_before_mb,
                    "ram_freed_mb": 0.0,
                    "previous_power_plan": None,
                    "active_power_plan": None,
                    "apps": [],
                }
                existing_by_key = {}
            if existing and profile["id"] != session.get("profile_id"):
                # Applying a different profile on top of a running boost: the session now follows it.
                session["profile_id"] = profile["id"]
                session["profile_name"] = profile["name"]

            # Switch power plan if configured, respecting the battery/AC guard.
            settings = self._config.get("settings", {})
            should_switch_power = bool(
                profile.get("switch_power_plan", True)
                and settings.get("switch_power_plan", True)
            )
            if should_switch_power and settings.get("only_switch_power_on_ac", True) and self._is_on_battery():
                logger.info("Skipping High Performance power plan switch because PC is on battery")
                should_switch_power = False
                session["power_plan_skipped_reason"] = "on_battery"

            power_changed = False
            if should_switch_power and not session.get("previous_power_plan"):
                prev_plan = await self.system_controller.get_active_power_plan()
                # The profile's own plan wins; the global setting is only the fallback.
                plan_mode = profile.get("power_plan_mode") or settings.get("power_plan_mode") or "high_performance"
                ok, plan_res = await self.system_controller.set_power_plan(plan_mode)
                if ok and prev_plan:
                    session["previous_power_plan"] = prev_plan
                    session["active_power_plan"] = (plan_res or {}).get("name") or plan_mode
                    power_changed = True
            power_summary = {
                "changed": power_changed,
                "name": session.get("active_power_plan"),
                "skipped_reason": session.get("power_plan_skipped_reason") if not should_switch_power else None,
            }

            # Optionally stop selected non-essential Windows services that are currently running.
            if settings.get("stop_services_enabled", False) and not session.get("stopped_services"):
                stopped: List[str] = []
                for svc_name in (settings.get("services_to_stop") or []):
                    is_running = False
                    if sys.platform == "win32" and hasattr(psutil, "win_service_get"):
                        try:
                            is_running = psutil.win_service_get(svc_name).status() == "running"
                        except Exception:
                            is_running = False
                    if is_running and self.win32.control_service(svc_name, "stop"):
                        stopped.append(svc_name)
                session["stopped_services"] = stopped

            # Optionally boost the watched game's CPU priority if triggered by auto-boost.
            if settings.get("boost_game_priority", False) and trigger.startswith("auto:"):
                game_exe = trigger.split("auto:", 1)[1].lower()
                game_group = running_groups.get(game_exe)
                if game_group:
                    boosted_pids = [
                        pid for pid in game_group.get("pids", [])
                        if self.win32.set_high_priority(pid, True)
                    ]
                    if boosted_pids:
                        session["prioritized_pids"] = boosted_pids

            affected_now: List[Dict[str, Any]] = []
            skipped_now: List[Dict[str, Any]] = []
            not_running: List[Dict[str, Any]] = []
            protected_rules: List[Dict[str, Any]] = []
            already_managed = 0
            for key, action in rules.items():
                if action == "keep":
                    continue
                group = running_groups.get(key)
                if not group:
                    # Rule matched nothing: the app simply wasn't running (protected apps are filtered out too).
                    if key in self._protected_exe_names():
                        protected_rules.append({"key": key, "display_name": _friendly_app_name(key), "action": action})
                    else:
                        not_running.append({
                            "key": key,
                            "display_name": _friendly_app_name(key),
                            "action": action,
                        })
                    continue
                if group.get("protected"):
                    continue
                # Skip if already managed and unrestored in this session.
                prev_record = existing_by_key.get(key)
                if prev_record and not prev_record.get("restored"):
                    already_managed += 1
                    continue
                if action == "suspend" and group.get("suspended"):
                    # Already frozen by something else: suspending again would stack the suspend count
                    # and our single resume would leave it frozen.
                    continue

                record = await self._apply_action_to_group(group, action)
                if not record:
                    continue
                if record.get("_skipped"):
                    skipped_now.append(self._skipped_entry(group, action, record["reason"], record.get("reason_code")))
                    continue

                if key in existing_by_key:
                    session["apps"] = [a for a in session["apps"] if a["key"] != key]
                session["apps"].append(record)
                existing_by_key[key] = record
                affected_now.append(record)
                self._session_state["active_session"] = session
                self.store.save_session_state(self._session_state)

            # Give Windows a brief moment to reclaim memory pages (and services a moment to respawn
            # what we closed) before measuring.
            if affected_now:
                await asyncio.sleep(1.0 if any(a["action"] == "closed" for a in affected_now) else 0.35)

            # Apps restarted by a Windows service (e.g. Mouse without Borders) aren't really closed:
            # report them as skipped instead of leaving an unrestorable "Closed" entry behind.
            for record in [a for a in affected_now if a["action"] == "closed"]:
                if self._new_instances(record):
                    logger.info("%s reopened right after closing; treating as not closed", record["key"])
                    session["apps"] = [a for a in session["apps"] if a is not record]
                    affected_now.remove(record)
                    skipped_now.append(self._skipped_entry(record, "close", self._reason_text("respawned"), "respawned"))

            prev_skipped = {s["key"]: s for s in (session.get("skipped") or [])}
            for record in affected_now:
                prev_skipped.pop(record["key"], None)
            for item in skipped_now:
                prev_skipped[item["key"]] = item
            session["skipped"] = list(prev_skipped.values())
            # What this profile asked for versus what actually happened (drives the dashboard's honest banner).
            rule_count = sum(1 for a in rules.values() if a != "keep")
            session["applied_rules"] = {k: v for k, v in rules.items() if v != "keep"}
            session["last_apply"] = {
                "profile_id": profile["id"],
                "profile_name": profile["name"],
                "at": _now_iso(),
                "rule_count": rule_count,
                "changed": [
                    {"key": a["key"], "display_name": a["display_name"], "action": a["action"]}
                    for a in affected_now
                ],
                "already_managed": already_managed,
                "not_running": not_running,
                "skipped_count": len(skipped_now),
            }
            ram_after_mb = self._get_memory_used_mb()
            measured_freed = max(0.0, round(ram_before_mb - ram_after_mb, 1))
            estimated_freed = round(sum(a.get("memory_mb", 0.0) for a in affected_now if a["action"] in ("closed", "suspended")), 1)
            session["ram_after_mb"] = ram_after_mb
            session["ram_freed_mb"] = round(
                session.get("ram_freed_mb", 0.0) + max(measured_freed, estimated_freed), 1
            )

            if (
                any(not a.get("restored") for a in session["apps"])
                or session.get("previous_power_plan")
                or session.get("stopped_services")
                or session.get("skipped")
            ):
                self._session_state["active_session"] = session
            else:
                self._session_state["active_session"] = None
            self.store.save_session_state(self._session_state)

            memory_clean: Optional[Dict[str, Any]] = None
            if settings.get("memory_clean_on_boost", True):
                try:
                    memory_clean = await self.clean_memory(
                        trigger=trigger, trigger_exe=trigger.split("auto:", 1)[1].lower() if trigger.startswith("auto:") else None
                    )
                    memory_clean.pop("status", None)
                except Exception as exc:
                    logger.warning("Memory clean during boost failed: %s", exc)

            apps_freed_mb = round(sum(a.get("memory_mb", 0.0) for a in affected_now if a["action"] in ("closed", "suspended")), 1)
            changed = [
                {"key": a["key"], "display_name": a["display_name"], "action": a["action"]} for a in affected_now
            ]
            summary = {
                "profile_name": profile["name"],
                "applied": changed,
                "skipped": skipped_now,
                "not_running": not_running,
                "protected": protected_rules,
                "power_plan": power_summary,
                "memory_clean": memory_clean,
                "apps_ram_freed_mb": apps_freed_mb,
                "at": _now_iso(),
            }
            self._session_state["last_boost_summary"] = {
                k: v for k, v in summary.items() if k != "memory_clean"
            } | {"memory_clean": (
                {k: memory_clean.get(k) for k in ("freed_mb", "trimmed_processes", "needs_admin", "elevated", "message", "steps")}
                if memory_clean else None
            )}
            self.store.save_session_state(self._session_state)

            await self._broadcast_status("boosted")

            message = self._boost_message(profile["name"], affected_now, skipped_now, not_running, apps_freed_mb, memory_clean)

            return {
                "success": True,
                "message": message,
                "summary": summary,
                "skipped": skipped_now,
                "not_running": not_running,
                "changed": changed,
                "memory_clean": memory_clean,
                "status": self.get_status(),
            }

    @staticmethod
    def _name_list(records: List[Dict[str, Any]], limit: int = 3) -> str:
        names = [str(r.get("display_name") or r.get("key")) for r in records]
        text = ", ".join(names[:limit])
        return text + (f" +{len(names) - limit} more" if len(names) > limit else "")

    def _boost_message(
        self,
        profile_name: str,
        affected: List[Dict[str, Any]],
        skipped: List[Dict[str, Any]],
        not_running: List[Dict[str, Any]],
        apps_freed_mb: float,
        memory_clean: Optional[Dict[str, Any]],
    ) -> str:
        """Short, honest sentence: apps changed (max 3 named), what failed, what wasn't running, cache freed separately."""
        parts: List[str] = []
        for action, verb in (("closed", "closed"), ("suspended", "put to sleep"), ("eco", "throttled")):
            group = [a for a in affected if a["action"] == action]
            if group:
                parts.append(f"{verb} {self._name_list(group)}")
        if skipped:
            admin_n = sum(1 for s in skipped if s.get("needs_admin"))
            parts.append(
                f"couldn't touch {self._name_list(skipped)}"
                + (f" ({admin_n} need Administrator, use Retry as admin)" if admin_n else "")
            )
        message = f"{profile_name} active: " + (", ".join(parts) if parts else "no matching background apps needed changes")
        if apps_freed_mb >= 50:
            message += f" (~{apps_freed_mb / 1024:.2f} GB from apps)"
        message += "."
        if not_running:
            n = len(not_running)
            message += f" {n} other profile app{'s' if n != 1 else ''} {'were' if n != 1 else 'was'}n't running."
        if memory_clean:
            if memory_clean.get("cooldown") or memory_clean.get("busy"):
                pass
            elif memory_clean.get("freed_mb", 0) >= 50:
                mb = memory_clean["freed_mb"]
                amount = f"{mb / 1024:.1f} GB" if mb >= 1024 else f"{mb:.0f} MB"
                message += f" Cleaned about {amount} of cached memory."
            elif memory_clean.get("needs_admin"):
                message += " Memory cleaning needs Admin mode."
        return message

    @staticmethod
    def _skipped_entry(
        source: Dict[str, Any], action: str, reason: str, reason_code: Optional[str] = None
    ) -> Dict[str, Any]:
        code = reason_code or ("access_denied" if "Administrator" in reason else "still_running")
        return {
            "key": source["key"],
            "name": source.get("name") or source["key"],
            "display_name": source.get("display_name") or source["key"],
            "exe": source.get("exe") or "",
            "cwd": source.get("cwd") or "",
            "pids": list(source.get("pids") or []),
            "memory_mb": source.get("memory_mb", 0.0),
            "action": action,
            "reason": reason,
            "reason_code": code,
            "needs_admin": code in _ADMIN_REASONS,
        }

    async def _apply_action_to_group(
        self, group: Dict[str, Any], action: str
    ) -> Optional[Dict[str, Any]]:
        pids = list(group.get("pids") or [])
        if not pids:
            return None
        settings = self._config.get("settings", {})

        if action == "close":
            self.win32.send_wm_close(pids)
            grace_timeout = max(0.5, min(10.0, float(settings.get("graceful_close_timeout_seconds", 2.5))))
            deadline = asyncio.get_running_loop().time() + grace_timeout
            remaining = pids
            while remaining and asyncio.get_running_loop().time() < deadline:
                remaining = [pid for pid in remaining if psutil.pid_exists(pid)]
                if not remaining:
                    break
                await asyncio.sleep(0.2)

            access_denied = False
            if remaining and settings.get("force_kill_unresponsive", True):
                for pid in remaining:
                    try:
                        proc = psutil.Process(pid)
                        proc.terminate()
                    except psutil.AccessDenied:
                        access_denied = True
                    except psutil.NoSuchProcess:
                        pass
                await asyncio.sleep(0.25)
                for pid in remaining:
                    try:
                        if psutil.pid_exists(pid):
                            psutil.Process(pid).kill()
                    except psutil.AccessDenied:
                        access_denied = True
                    except psutil.NoSuchProcess:
                        pass
                await asyncio.sleep(0.2)
            elif remaining:
                logger.info("Skipping force-kill for %s (%d PIDs still open)", group["key"], len(remaining))
                return {
                    "_skipped": True,
                    "key": group["key"],
                    "display_name": group["display_name"],
                    "reason": "Stayed open (force-kill disabled)",
                    "reason_code": "still_running",
                }

            # Verify the processes actually exited instead of assuming kill() succeeded.
            still_alive = [pid for pid in pids if psutil.pid_exists(pid)]
            if still_alive:
                needs_admin = access_denied or group.get("requires_admin")
                reason = (
                    "Requires Administrator privileges"
                    if needs_admin
                    else "Still running (protected or auto-restarted by a service)"
                )
                logger.warning("Could not close %s (%d/%d PIDs still alive): %s", group["key"], len(still_alive), len(pids), reason)
                return {
                    "_skipped": True,
                    "key": group["key"],
                    "display_name": group["display_name"],
                    "reason": reason,
                    "reason_code": "access_denied" if needs_admin else "still_running",
                }
            applied = "closed"

        elif action == "suspend":
            trim_ram = bool(settings.get("trim_ram_on_suspend", True))
            suspended_pids: List[int] = []
            access_denied = False
            for pid in pids:
                try:
                    proc = psutil.Process(pid)
                    proc.suspend()
                    if trim_ram:
                        self.win32.empty_working_set(pid)
                    suspended_pids.append(pid)
                except psutil.AccessDenied:
                    access_denied = True
                except psutil.NoSuchProcess:
                    continue
            if access_denied and suspended_pids:
                # A half-frozen app (e.g. browser UI asleep, elevated helper awake) hangs.
                # Roll back so the app is either fully asleep or untouched.
                for pid in suspended_pids:
                    try:
                        psutil.Process(pid).resume()
                    except Exception:
                        pass
                suspended_pids = []
            if not suspended_pids:
                return {
                    "_skipped": True,
                    "key": group["key"],
                    "display_name": group["display_name"],
                    "reason": "Requires Administrator privileges" if access_denied else "Could not suspend process",
                    "reason_code": "access_denied" if access_denied else "still_running",
                }
            pids = suspended_pids
            applied = "suspended"

        elif action == "eco":
            throttled_pids: List[int] = []
            for pid in pids:
                if self.win32.set_eco_qos(pid, True):
                    throttled_pids.append(pid)
            if not throttled_pids:
                if group.get("requires_admin"):
                    return {
                        "_skipped": True,
                        "key": group["key"],
                        "display_name": group["display_name"],
                        "reason": "Requires Administrator privileges",
                        "reason_code": "access_denied",
                    }
                return None
            pids = throttled_pids
            applied = "eco"
        else:
            return None

        return {
            "key": group["key"],
            "name": group["name"],
            "display_name": group["display_name"],
            "exe": group.get("exe") or "",
            "cwd": group.get("cwd") or "",
            "action": applied,
            "pids": pids,
            "memory_mb": group.get("memory_mb", 0.0),
            "applied_at": _now_iso(),
            "restored": False,
        }

    # ---- Restore / deactivate ----

    async def restore(
        self,
        app_keys: Optional[List[str]] = None,
        allow_elevation_prompt: bool = False,
    ) -> Dict[str, Any]:
        """Restore all apps (or selected app keys) and end boost mode.

        A full restore (no app_keys) ALWAYS deactivates boost: the power plan, services, and
        priorities come back even if some app can't be relaunched. Apps that fail are kept in
        `pending_restore` with a reason so the user can retry (as admin) or dismiss them, instead
        of the whole session getting stuck forever.
        """
        async with self._lock:
            session = self._session_state.get("active_session")
            pending: List[Dict[str, Any]] = list(self._session_state.get("pending_restore") or [])
            target_set = {k.lower() for k in app_keys} if app_keys else None

            session_targets = [
                r for r in (session.get("apps", []) if session else [])
                if not r.get("restored") and (target_set is None or r["key"] in target_set)
            ]
            pending_targets = [p for p in pending if target_set is None or p["key"] in target_set]

            if not session and not pending_targets:
                return {
                    "success": True,
                    "message": "Nothing to restore — boost mode isn't active.",
                    "restored": [],
                    "failed": [],
                    "status": self.get_status(),
                }

            restored_names: List[str] = []
            failed: List[Dict[str, Any]] = []
            relaunch_delay = max(0.0, min(2.0, float(self._config.get("settings", {}).get("relaunch_delay_ms", 250)) / 1000.0))
            relaunched_count = 0

            for record in [*session_targets, *pending_targets]:
                if record.get("action") == "closed" and relaunched_count > 0 and relaunch_delay > 0:
                    await asyncio.sleep(relaunch_delay)
                ok, reason = await self._restore_app_record(record, allow_elevation_prompt)
                if ok:
                    record["restored"] = True
                    record["restored_at"] = _now_iso()
                    record.pop("restore_error", None)
                    record.pop("reason_code", None)
                    record.pop("needs_admin", None)
                    if reason != "already_running":
                        restored_names.append(record["display_name"])
                    if record.get("action") == "closed" and reason == "ok":
                        relaunched_count += 1
                else:
                    record["restore_error"] = self._reason_text(reason)
                    record["reason_code"] = reason
                    record["needs_admin"] = reason in _ADMIN_REASONS
                    failed.append(self._failure_entry(record))

            pending = [p for p in pending if not p.get("restored")]

            ended = False
            plan_note = ""
            if session:
                remaining = [a for a in session.get("apps", []) if not a.get("restored")]
                if target_set is None or not remaining:
                    plan_note, service_failures = await self._end_session(session)
                    ended = True
                    failed.extend(self._failure_entry(r) for r in service_failures)
                    # Anything that still couldn't be restored moves to the pending list.
                    by_key = {p["key"]: p for p in pending}
                    for rec in remaining + service_failures:
                        by_key[rec["key"]] = rec
                    pending = list(by_key.values())

            self._session_state["pending_restore"] = pending
            self.store.save_session_state(self._session_state)
            await self._broadcast_status("restored")

            message = self._restore_message(restored_names, failed, ended, plan_note)
            return {
                "success": not failed,
                "message": message,
                "restored": restored_names,
                "failed": failed,
                "boost_ended": ended,
                "status": self.get_status(),
            }

    async def _end_session(self, session: Dict[str, Any]) -> Tuple[str, List[Dict[str, Any]]]:
        """Undo session-wide changes (power plan, services, game priority) and archive the session."""
        plan_note = ""
        prev_plan = session.get("previous_power_plan")
        if prev_plan and prev_plan.get("guid"):
            try:
                ok, _ = await self.system_controller.set_power_plan_by_guid(prev_plan["guid"])
            except Exception as exc:
                logger.warning("Power plan restore raised: %s", exc)
                ok = False
            plan_name = prev_plan.get("name") or "your previous"
            plan_note = (
                f"power plan back to {plan_name}" if ok
                else f"couldn't switch the power plan back to {plan_name} (change it in Windows Power Options)"
            )

        service_failures: List[Dict[str, Any]] = []
        for svc_name in (session.get("stopped_services") or []):
            if not self.win32.control_service(svc_name, "start"):
                rec = {
                    "key": f"service:{svc_name.lower()}",
                    "name": svc_name,
                    "display_name": f"{svc_name} service",
                    "action": "service",
                    "pids": [],
                    "restored": False,
                    "reason_code": "access_denied",
                    "restore_error": self._reason_text("access_denied"),
                    "needs_admin": True,
                }
                service_failures.append(rec)
        for pid in (session.get("prioritized_pids") or []):
            self.win32.set_high_priority(pid, False)

        session["ended_at"] = _now_iso()
        history = list(self._session_state.get("history") or [])
        history.append({
            "id": session.get("id"),
            "profile_name": session.get("profile_name"),
            "trigger": session.get("trigger"),
            "trigger_name": session.get("trigger_name"),
            "started_at": session.get("started_at"),
            "ended_at": session["ended_at"],
            "ram_freed_mb": session.get("ram_freed_mb", 0.0),
            "app_count": len(session.get("apps", [])),
            "unrestored_count": sum(1 for a in session.get("apps", []) if not a.get("restored")) + len(service_failures),
        })
        self._session_state["history"] = history[-15:]
        self._session_state["active_session"] = None
        return plan_note, service_failures

    @staticmethod
    def _failure_entry(record: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "key": record["key"],
            "display_name": record.get("display_name") or record["key"],
            "action": record.get("action"),
            "reason": record.get("restore_error") or "",
            "reason_code": record.get("reason_code"),
            "needs_admin": bool(record.get("needs_admin")),
        }

    def _restore_message(
        self, restored: List[str], failed: List[Dict[str, Any]], ended: bool, plan_note: str
    ) -> str:
        parts: List[str] = []
        if ended:
            parts.append("Boost mode is off" + (f", {plan_note}" if plan_note else ""))
        if restored:
            noun = "app" if len(restored) == 1 else "apps"
            names = ", ".join(restored[:4]) + (f" +{len(restored) - 4} more" if len(restored) > 4 else "")
            parts.append(f"restored {len(restored)} {noun}: {names}")
        if failed:
            names = "; ".join(f"{f['display_name']} ({f['reason']})" for f in failed[:3])
            more = f" +{len(failed) - 3} more" if len(failed) > 3 else ""
            hint = " Use Retry as admin." if any(f.get("needs_admin") for f in failed) else ""
            parts.append(f"couldn't restore {names}{more}.{hint}")
        if not parts:
            return "Everything was already back to normal."
        text = ". ".join(p[:1].upper() + p[1:] for p in parts)
        return text if text.endswith(".") else text + "."

    async def _restore_app_record(
        self, record: Dict[str, Any], allow_elevation_prompt: bool = False
    ) -> Tuple[bool, str]:
        """Undo one record. Returns (ok, reason) — reason is 'ok', 'already_running', or a failure code."""
        action = record.get("action")
        exe = record.get("exe") or ""
        cwd = record.get("cwd") or None

        if action == "service":
            ok = self.win32.control_service(record.get("name") or "", "start")
            return (True, "ok") if ok else (False, "access_denied")

        if action == "suspended":
            resumed = 0
            denied = False
            for pid in record.get("pids") or []:
                try:
                    proc = psutil.Process(int(pid))
                    name = self._proc_name(proc).lower()
                    if name and name != record["key"]:
                        continue  # PID was reused by another program
                    proc.resume()
                    resumed += 1
                except psutil.AccessDenied:
                    denied = True
                except Exception:
                    continue
            if denied:
                return False, "access_denied"
            if resumed:
                return True, "ok"
            # The frozen processes are gone (killed or crashed meanwhile): reopen only if needed.
            if self._running_pids_by_name(record["key"]):
                return True, "already_running"
            return await asyncio.to_thread(self.win32.launch_app, exe, cwd, allow_elevation_prompt)

        if action == "eco":
            for pid in self._live_record_pids(record):
                self.win32.set_eco_qos(pid, False)
            return True, "ok"

        if action == "closed":
            # Relaunched by the user or respawned by a service: nothing to do, and launching a second
            # copy of a single-instance app is exactly what fails (and kept the entry stuck before).
            if self._new_instances(record):
                return True, "already_running"
            return await asyncio.to_thread(self.win32.launch_app, exe, cwd, allow_elevation_prompt)

        return True, "ok"

    async def reconcile_session(self) -> None:
        """Startup recovery: drop records whose processes are gone or already back, and clean leftovers."""
        async with self._lock:
            session = self._session_state.get("active_session")
            if not session:
                return
            changed = False
            for record in session.get("apps", []):
                if record.get("restored"):
                    continue
                action = record.get("action")
                if action in ("suspended", "eco") and not self._live_record_pids(record):
                    record["restored"] = True
                    record["restored_at"] = _now_iso()
                    record["restored_note"] = "process ended while boosted"
                    changed = True
                elif action == "closed" and self._new_instances(record):
                    record["restored"] = True
                    record["restored_at"] = _now_iso()
                    record["restored_note"] = "already running again"
                    changed = True
            if changed:
                self.store.save_session_state(self._session_state)
                await self._broadcast_status("reconciled")

    async def retry_with_admin(self, app_keys: Optional[List[str]] = None) -> Dict[str, Any]:
        """Retry everything that failed for lack of rights, in ONE elevated step (one UAC prompt).

        Covers boost actions that were skipped (close / Super Sleep / Eco on elevated apps) and
        restores that failed (relaunch admin apps, wake frozen elevated processes, restart services).
        """
        async with self._lock:
            session = self._session_state.get("active_session")
            pending: List[Dict[str, Any]] = list(self._session_state.get("pending_restore") or [])
            target_set = {k.lower() for k in app_keys} if app_keys else None

            def wanted(item: Dict[str, Any]) -> bool:
                return target_set is None or item["key"] in target_set

            skipped = [s for s in (session.get("skipped") or []) if wanted(s)] if session else []
            if target_set is None:
                skipped = [s for s in skipped if s.get("needs_admin")]
            failed_records = [
                r for r in (session.get("apps", []) if session else [])
                if not r.get("restored") and r.get("restore_error") and wanted(r)
            ] + [p for p in pending if wanted(p)]

            lines: List[str] = ["$ErrorActionPreference = 'SilentlyContinue'", _PS_NT_TYPE]
            actions: List[Tuple[str, Dict[str, Any], List[int]]] = []
            for item in skipped:
                live = self._running_pids_by_name(item["key"])
                if not live:
                    actions.append(("skip_gone", item, []))
                    continue
                ids = ",".join(str(p) for p in live)
                if item["action"] == "close":
                    lines.append(f"Stop-Process -Id {ids} -Force")
                elif item["action"] == "suspend":
                    lines.append(f"foreach ($i in @({ids})) {{ try {{ [void][AidenBoost.Nt]::NtSuspendProcess((Get-Process -Id $i).Handle) }} catch {{}} }}")
                elif item["action"] == "eco":
                    lines.append(f"foreach ($i in @({ids})) {{ try {{ (Get-Process -Id $i).PriorityClass = 'BelowNormal' }} catch {{}} }}")
                actions.append(("skipped", item, live))
            for record in failed_records:
                act = record.get("action")
                if act == "closed":
                    if not record.get("exe") or not Path(record["exe"]).exists():
                        continue  # nothing admin rights can fix
                    cwd = record.get("cwd") or str(Path(record["exe"]).parent)
                    lines.append(f"Start-Process -FilePath {_ps_quote(record['exe'])} -WorkingDirectory {_ps_quote(cwd)}")
                elif act == "suspended":
                    ids = ",".join(str(p) for p in record.get("pids") or [])
                    if ids:
                        lines.append(f"foreach ($i in @({ids})) {{ try {{ [void][AidenBoost.Nt]::NtResumeProcess((Get-Process -Id $i).Handle) }} catch {{}} }}")
                elif act == "service":
                    lines.append(f"Start-Service -Name {_ps_quote(record.get('name') or '')}")
                else:
                    continue
                actions.append(("restore", record, []))

            if not any(kind != "skip_gone" for kind, _, _ in actions):
                # Nothing that admin rights can help with; just tidy entries for apps that are gone.
                for kind, item, _ in actions:
                    if kind == "skip_gone" and session:
                        session["skipped"] = [s for s in session.get("skipped") or [] if s["key"] != item["key"]]
                self.store.save_session_state(self._session_state)
                return {
                    "success": False,
                    "message": "Nothing here needs Administrator rights.",
                    "status": self.get_status(),
                }

            lines.append("exit 0")
            ok, reason = await asyncio.to_thread(self.win32.run_elevated_powershell, "\n".join(lines), 90.0)
            if not ok and reason in ("cancelled", "timeout", "error"):
                msg = {
                    "cancelled": "Administrator permission was declined, so nothing changed.",
                    "timeout": "The Administrator prompt wasn't answered in time, so nothing changed.",
                }.get(reason, "Windows couldn't run the Administrator step.")
                return {"success": False, "message": msg, "status": self.get_status()}

            await asyncio.sleep(1.0)
            fixed: List[str] = []
            still: List[str] = []
            for kind, item, live in actions:
                if kind == "skip_gone":
                    session["skipped"] = [s for s in session.get("skipped") or [] if s["key"] != item["key"]]
                    continue
                if kind == "skipped":
                    if item["action"] == "close":
                        survivors = self._running_pids_by_name(item["key"])
                        success = not survivors
                        new_action = "closed"
                    elif item["action"] == "suspend":
                        success = self._all_stopped(live)
                        new_action = "suspended"
                    else:
                        success, new_action = True, "eco"
                    if success:
                        session["skipped"] = [s for s in session.get("skipped") or [] if s["key"] != item["key"]]
                        session["apps"] = [a for a in session.get("apps", []) if a["key"] != item["key"]]
                        session["apps"].append({
                            "key": item["key"],
                            "name": item.get("name") or item["key"],
                            "display_name": item["display_name"],
                            "exe": item.get("exe") or "",
                            "cwd": item.get("cwd") or "",
                            "action": new_action,
                            "pids": live,
                            "memory_mb": item.get("memory_mb", 0.0),
                            "applied_at": _now_iso(),
                            "restored": False,
                            "elevated": True,
                        })
                        if new_action in ("closed", "suspended"):
                            session["ram_freed_mb"] = round(session.get("ram_freed_mb", 0.0) + float(item.get("memory_mb") or 0.0), 1)
                        fixed.append(item["display_name"])
                    else:
                        item["reason"] = self._reason_text("respawned" if item["action"] == "close" else "still_running")
                        item["reason_code"] = "respawned" if item["action"] == "close" else "still_running"
                        item["needs_admin"] = False
                        still.append(item["display_name"])
                else:
                    record = item
                    act = record.get("action")
                    if act == "closed":
                        success = bool(self._running_pids_by_name(record["key"]))
                    elif act == "service":
                        success = self._service_running(record.get("name") or "")
                    else:
                        success = not self._all_stopped(self._live_record_pids(record))
                    if success:
                        record["restored"] = True
                        record["restored_at"] = _now_iso()
                        record.pop("restore_error", None)
                        record["needs_admin"] = False
                        fixed.append(record["display_name"])
                    else:
                        record["restore_error"] = self._reason_text("still_running" if act != "closed" else "error")
                        record["needs_admin"] = False
                        still.append(record["display_name"])

            self._session_state["pending_restore"] = [
                p for p in self._session_state.get("pending_restore") or [] if not p.get("restored")
            ]
            plan_note = ""
            if session:
                unrestored = [a for a in session.get("apps", []) if not a.get("restored")]
                # A failed single-app restore that now succeeded may have been the last thing holding boost open.
                if not unrestored and not session.get("skipped") and any(
                    a.get("restored") for a in session.get("apps", [])
                ):
                    plan_note, _ = await self._end_session(session)
            self.store.save_session_state(self._session_state)
            await self._broadcast_status("elevated_retry")

            parts = []
            if fixed:
                parts.append(f"Done as Administrator: {', '.join(fixed[:4])}" + (f" +{len(fixed) - 4} more" if len(fixed) > 4 else ""))
            if still:
                parts.append(f"Still couldn't handle {', '.join(still[:3])} — it may be restarted by a Windows service; add it to Protected or set it to Keep")
            if plan_note:
                parts.append(f"Boost mode is off, {plan_note}")
            return {
                "success": bool(fixed) and not still,
                "message": (". ".join(parts) or "Nothing changed") + ".",
                "fixed": fixed,
                "still_failing": still,
                "status": self.get_status(),
            }

    def _all_stopped(self, pids: List[int]) -> bool:
        if not pids:
            return False
        for pid in pids:
            try:
                if str(psutil.Process(int(pid)).status()) != "stopped":
                    return False
            except Exception:
                return False
        return True

    @staticmethod
    def _service_running(name: str) -> bool:
        if sys.platform != "win32" or not hasattr(psutil, "win_service_get"):
            return False
        try:
            return psutil.win_service_get(name).status() == "running"
        except Exception:
            return False

    async def dismiss(self, app_keys: List[str]) -> Dict[str, Any]:
        """Forget managed / skipped / pending entries without touching the apps (e.g. you relaunched it yourself)."""
        keys = {k.lower() for k in app_keys or []}
        async with self._lock:
            session = self._session_state.get("active_session")
            removed: List[str] = []
            if session:
                for record in session.get("apps", []):
                    if record["key"] in keys and not record.get("restored"):
                        record["restored"] = True
                        record["restored_at"] = _now_iso()
                        record["restored_note"] = "dismissed"
                        removed.append(record["display_name"])
                kept = []
                for item in session.get("skipped") or []:
                    if item["key"] in keys:
                        removed.append(item["display_name"])
                    else:
                        kept.append(item)
                session["skipped"] = kept
                if not any(
                    [*[a for a in session.get("apps", []) if not a.get("restored")],
                     session.get("previous_power_plan"), session.get("stopped_services"), session.get("skipped")]
                ):
                    await self._end_session(session)
            pending = []
            for item in self._session_state.get("pending_restore") or []:
                if item["key"] in keys:
                    removed.append(item["display_name"])
                else:
                    pending.append(item)
            self._session_state["pending_restore"] = pending
            self.store.save_session_state(self._session_state)
            await self._broadcast_status("dismissed")
            message = f"Cleared {', '.join(removed)}." if removed else "Nothing to clear."
            return {"success": True, "message": message, "status": self.get_status()}

    async def apply_single_app(self, app_query: str, action: str) -> Dict[str, Any]:
        """Voice/UI helper: Super Sleep, Close, or Eco a single app by name."""
        needle = (app_query or "").strip().lower()
        if not needle:
            return {"success": False, "message": "Tell me which app to manage."}
        groups = self.list_running_app_groups(include_protected=False)
        match = next(
            (
                g for g in groups
                if needle == g["key"]
                or needle == g["key"].replace(".exe", "")
                or needle in g["display_name"].lower()
                or needle in g["key"]
            ),
            None,
        )
        if not match:
            return {"success": False, "message": f"I couldn't find a running app matching '{app_query}'."}
        return await self.boost(
            profile_id=self._config.get("active_profile_id"),
            app_overrides={match["key"]: action},
            trigger="manual",
        )

    async def resume_single_app(self, app_query: str) -> Dict[str, Any]:
        """Voice/UI helper: Wake or relaunch a single managed app by name."""
        session = self._session_state.get("active_session")
        pending = list(self._session_state.get("pending_restore") or [])
        if not session and not pending:
            return {"success": False, "message": "No apps are currently sleeping or closed by Game Booster."}
        needle = (app_query or "").strip().lower()
        match = next(
            (
                a for a in [*(session.get("apps", []) if session else []), *pending]
                if not a.get("restored")
                and (needle == a["key"] or needle == a["key"].replace(".exe", "") or needle in a["display_name"].lower())
            ),
            None,
        )
        if not match:
            return {"success": False, "message": f"'{app_query}' isn't in the current boost session."}
        return await self.restore(app_keys=[match["key"]])

    # ---- Profile, Games & Settings CRUD ----

    def upsert_profile(self, profile_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        clean_id = re.sub(r"[^a-z0-9_-]+", "_", profile_id.strip().lower()).strip("_") or "custom"
        existing = self._config["profiles"].get(clean_id, {})
        merged = {
            **existing,
            **payload,
            "id": clean_id,
            "builtin": bool(existing.get("builtin", False)),
        }
        normalized = self.store._normalize_profile(clean_id, merged)
        self._config["profiles"][clean_id] = normalized
        if payload.get("set_active"):
            self._config["active_profile_id"] = clean_id
        self.store.save_config(self._config)
        return normalized

    def reset_profile(self, profile_id: str) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """Put a built-in profile back to its shipped rules and settings."""
        from src.utils.booster_store import default_booster_config

        default = default_booster_config()["profiles"].get(profile_id)
        if not default:
            return False, "Only built-in profiles can be reset to default.", None
        self._config["profiles"][profile_id] = self.store._normalize_profile(profile_id, default)
        self.store.save_config(self._config)
        return True, f"{default['name']} reset to its defaults.", self._config["profiles"][profile_id]

    def set_active_profile(self, profile_id: str) -> bool:
        if profile_id not in self._config.get("profiles", {}):
            return False
        self._config["active_profile_id"] = profile_id
        self.store.save_config(self._config)
        return True

    def delete_profile(self, profile_id: str) -> Tuple[bool, str]:
        profile = self._config.get("profiles", {}).get(profile_id)
        if not profile:
            return False, "Profile not found."
        if profile.get("builtin"):
            return False, "Built-in profiles cannot be deleted."
        del self._config["profiles"][profile_id]
        if self._config.get("active_profile_id") == profile_id:
            self._config["active_profile_id"] = "gaming"
        self.store.save_config(self._config)
        return True, "Profile deleted."

    def update_settings(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        allowed = {
            "auto_boost_enabled",
            "auto_restore_on_exit",
            "launch_confirm_seconds",
            "exit_grace_seconds",
            "switch_power_plan",
            "power_plan_mode",
            "only_switch_power_on_ac",
            "trim_ram_on_suspend",
            "graceful_close_timeout_seconds",
            "force_kill_unresponsive",
            "relaunch_delay_ms",
            "boost_game_priority",
            "stop_services_enabled",
            "services_to_stop",
            "notify_on_auto_boost",
            "memory_clean_on_boost",
            "memory_clean_cooldown_seconds",
            "memory_clean_working_sets",
            "memory_clean_file_cache",
            "memory_clean_modified",
            "memory_clean_purge_standby",
            "memory_clean_combine",
            "memory_clean_registry",
            "auto_clean_threshold_percent",
        }
        settings = self._config.setdefault("settings", {})
        for key, value in updates.items():
            if key in allowed:
                settings[key] = value
        self.store.save_config(self._config)
        return settings

    def set_watched_games(self, games: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        seen: Set[str] = set()
        normalized: List[Dict[str, Any]] = []
        for item in games:
            g = self.store._normalize_game(item)
            if g["exe"] and g["exe"] not in seen:
                seen.add(g["exe"])
                normalized.append(g)
        self._config["watched_games"] = normalized
        self.store.save_config(self._config)
        return normalized

    def scan_installed_games(self) -> List[Dict[str, Any]]:
        """Discover installed Steam games and their likely main executables."""
        found: List[Dict[str, Any]] = []
        seen_exes: Set[str] = set()

        steam_roots = [
            Path(r"C:\Program Files (x86)\Steam"),
            Path(r"C:\Program Files\Steam"),
            Path(r"D:\Steam"),
            Path(r"E:\Steam"),
            Path(r"F:\Steam"),
            Path(r"D:\SteamLibrary"),
            Path(r"E:\SteamLibrary"),
            Path(r"F:\SteamLibrary"),
        ]
        library_paths: List[Path] = []
        for root in steam_roots:
            steamapps = root / "steamapps" if (root / "steamapps").exists() else root
            if (steamapps / "libraryfolders.vdf").exists():
                text = (steamapps / "libraryfolders.vdf").read_text(encoding="utf-8", errors="ignore")
                for m in re.finditer(r'"path"\s+"([^"]+)"', text):
                    lib = Path(m.group(1).replace("\\\\", "\\")) / "steamapps"
                    if lib.exists() and lib not in library_paths:
                        library_paths.append(lib)
            if steamapps.exists() and any(steamapps.glob("appmanifest_*.acf")) and steamapps not in library_paths:
                library_paths.append(steamapps)

        for steamapps in library_paths:
            for acf in steamapps.glob("appmanifest_*.acf"):
                try:
                    content = acf.read_text(encoding="utf-8", errors="ignore")
                    name_m = re.search(r'"name"\s+"([^"]+)"', content)
                    dir_m = re.search(r'"installdir"\s+"([^"]+)"', content)
                    if not name_m or not dir_m:
                        continue
                    game_name = name_m.group(1).strip()
                    if "steamworks" in game_name.lower() or "proton" in game_name.lower():
                        continue
                    install_dir = steamapps / "common" / dir_m.group(1).strip()
                    if not install_dir.exists():
                        continue
                    exe_candidates = [
                        p for p in install_dir.rglob("*.exe")
                        if not _IGNORED_GAME_EXE_RE.search(p.name)
                    ]
                    if not exe_candidates:
                        continue
                    # Prefer largest non-helper executable (almost always the real game binary).
                    exe_candidates.sort(key=lambda p: p.stat().st_size if p.exists() else 0, reverse=True)
                    best = exe_candidates[0]
                    exe_key = best.name.lower()
                    if exe_key in seen_exes:
                        continue
                    seen_exes.add(exe_key)
                    found.append({
                        "exe": exe_key,
                        "name": game_name,
                        "profile_id": "gaming",
                        "enabled": True,
                        "source": "steam",
                    })
                except Exception:
                    continue

        found.sort(key=lambda g: g["name"].lower())
        return found

    async def _broadcast_status(self, event: str) -> None:
        try:
            await broadcast_message("booster_update", {"event": event, **self.get_status()})
        except Exception as exc:
            logger.debug("Could not broadcast booster_update: %s", exc)


_booster_instance: Optional[GameBooster] = None


def get_game_booster() -> GameBooster:
    global _booster_instance
    if _booster_instance is None:
        _booster_instance = GameBooster()
    return _booster_instance
