"""
Game Booster & App Manager
Razer Cortex-style process manager with Close & Restore, Super Sleep (suspend + RAM trim),
Windows EcoQoS efficiency mode, power plan switching, and crash-safe session snapshots.
"""
from __future__ import annotations

import asyncio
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

from src.execution.system_controller import SystemController, get_system_controller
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


class _PowerThrottlingState(ctypes.Structure):
    _fields_ = [
        ("Version", ctypes.c_ulong),
        ("ControlMask", ctypes.c_ulong),
        ("StateMask", ctypes.c_ulong),
    ]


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
        if not exe:
            return False
        try:
            kwargs: Dict[str, Any] = {
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
            }
            if cwd and Path(cwd).exists():
                kwargs["cwd"] = cwd
            if sys.platform == "win32":
                base_flags = (
                    subprocess.DETACHED_PROCESS
                    | subprocess.CREATE_NEW_PROCESS_GROUP
                )
                breakaway = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000)
                kwargs["creationflags"] = base_flags | breakaway
                try:
                    subprocess.Popen([exe], **kwargs)
                    return True
                except PermissionError:
                    kwargs["creationflags"] = base_flags
            subprocess.Popen([exe], **kwargs)
            return True
        except Exception as exc:
            logger.warning("Failed to relaunch %s: %s", exe, exc)
            return False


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
    ):
        self.store = store or BoosterStore()
        self.system_controller = system_controller or get_system_controller()
        self.win32 = win32_ops or Win32ProcessOps()
        self._lock = asyncio.Lock()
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
            "memory": self._get_memory_stats(),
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

            running_groups = {g["key"]: g for g in self.list_running_app_groups(include_protected=False)}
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

            if should_switch_power and not session.get("previous_power_plan"):
                prev_plan = await self.system_controller.get_active_power_plan()
                plan_mode = settings.get("power_plan_mode") or profile.get("power_plan_mode") or "high_performance"
                ok, plan_res = await self.system_controller.set_power_plan(plan_mode)
                if ok and prev_plan:
                    session["previous_power_plan"] = prev_plan
                    session["active_power_plan"] = (plan_res or {}).get("name") or plan_mode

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
            for key, action in rules.items():
                if action == "keep":
                    continue
                group = running_groups.get(key)
                if not group or group.get("protected"):
                    continue
                # Skip if already managed and unrestored in this session.
                prev_record = existing_by_key.get(key)
                if prev_record and not prev_record.get("restored"):
                    continue

                record = await self._apply_action_to_group(group, action)
                if not record:
                    continue
                if record.get("_skipped"):
                    skipped_now.append({
                        "key": record["key"],
                        "display_name": record["display_name"],
                        "action": action,
                        "reason": record["reason"],
                    })
                    continue

                if key in existing_by_key:
                    session["apps"] = [a for a in session["apps"] if a["key"] != key]
                session["apps"].append(record)
                existing_by_key[key] = record
                affected_now.append(record)
                self._session_state["active_session"] = session
                self.store.save_session_state(self._session_state)

            if skipped_now:
                prev_skipped = {s["key"]: s for s in (session.get("skipped") or [])}
                for item in skipped_now:
                    prev_skipped[item["key"]] = item
                session["skipped"] = list(prev_skipped.values())

            # Give Windows a brief moment to reclaim memory pages before measuring.
            if affected_now:
                await asyncio.sleep(0.35)
            ram_after_mb = self._get_memory_used_mb()
            measured_freed = max(0.0, round(ram_before_mb - ram_after_mb, 1))
            estimated_freed = round(sum(a.get("memory_mb", 0.0) for a in affected_now if a["action"] in ("closed", "suspended")), 1)
            session["ram_after_mb"] = ram_after_mb
            session["ram_freed_mb"] = round(
                session.get("ram_freed_mb", 0.0) + max(measured_freed, estimated_freed), 1
            )

            if session["apps"] or session.get("previous_power_plan") or session.get("stopped_services"):
                self._session_state["active_session"] = session
                self.store.save_session_state(self._session_state)

            await self._broadcast_status("boosted")

            closed_n = sum(1 for a in affected_now if a["action"] == "closed")
            sleep_n = sum(1 for a in affected_now if a["action"] == "suspended")
            eco_n = sum(1 for a in affected_now if a["action"] == "eco")
            freed_gb = round(session["ram_freed_mb"] / 1024, 2)
            parts = []
            if closed_n:
                parts.append(f"closed {closed_n}")
            if sleep_n:
                parts.append(f"super-slept {sleep_n}")
            if eco_n:
                parts.append(f"throttled {eco_n}")
            if skipped_now:
                parts.append(f"skipped {len(skipped_now)} (needs Admin or still open)")
            summary_text = ", ".join(parts) if parts else "no matching background apps needed changes"
            freed_text = f" (~{freed_gb:.2f} GB RAM freed)" if session["ram_freed_mb"] >= 50 else ""
            message = f"{profile['name']} active: {summary_text}{freed_text}."

            return {
                "success": True,
                "message": message,
                "skipped": skipped_now,
                "status": self.get_status(),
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
                }

            # Verify the processes actually exited instead of assuming kill() succeeded.
            still_alive = [pid for pid in pids if psutil.pid_exists(pid)]
            if still_alive:
                reason = (
                    "Requires Administrator privileges"
                    if access_denied or group.get("requires_admin")
                    else "Still running (protected or auto-restarted by a service)"
                )
                logger.warning("Could not close %s (%d/%d PIDs still alive): %s", group["key"], len(still_alive), len(pids), reason)
                return {
                    "_skipped": True,
                    "key": group["key"],
                    "display_name": group["display_name"],
                    "reason": reason,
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
            if not suspended_pids:
                return {
                    "_skipped": True,
                    "key": group["key"],
                    "display_name": group["display_name"],
                    "reason": "Requires Administrator privileges" if access_denied else "Could not suspend process",
                }
            pids = suspended_pids
            applied = "suspended"

        elif action == "eco":
            throttled_pids: List[int] = []
            for pid in pids:
                if self.win32.set_eco_qos(pid, True):
                    throttled_pids.append(pid)
            if not throttled_pids:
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

    async def restore(self, app_keys: Optional[List[str]] = None) -> Dict[str, Any]:
        """Restore all apps (or selected app keys) from the active boost session."""
        async with self._lock:
            session = self._session_state.get("active_session")
            if not session:
                return {"success": True, "message": "Nothing to restore — boost mode isn't active.", "status": self.get_status()}

            target_set = {k.lower() for k in app_keys} if app_keys else None
            restored_names: List[str] = []
            relaunch_delay = max(0.0, min(2.0, float(self._config.get("settings", {}).get("relaunch_delay_ms", 250)) / 1000.0))
            relaunched_count = 0

            for record in session.get("apps", []):
                if record.get("restored"):
                    continue
                if target_set is not None and record["key"] not in target_set:
                    continue

                if record.get("action") == "closed" and relaunched_count > 0 and relaunch_delay > 0:
                    await asyncio.sleep(relaunch_delay)

                ok = await self._restore_app_record(record)
                if ok:
                    record["restored"] = True
                    record["restored_at"] = _now_iso()
                    restored_names.append(record["display_name"])
                    if record.get("action") == "closed":
                        relaunched_count += 1

            remaining = [a for a in session.get("apps", []) if not a.get("restored")]
            full_restore = len(remaining) == 0 and target_set is None

            if full_restore or len(remaining) == 0:
                prev_plan = session.get("previous_power_plan")
                if prev_plan and prev_plan.get("guid"):
                    await self.system_controller.set_power_plan_by_guid(prev_plan["guid"])
                for svc_name in (session.get("stopped_services") or []):
                    self.win32.control_service(svc_name, "start")
                for pid in (session.get("prioritized_pids") or []):
                    self.win32.set_high_priority(pid, False)
                session["ended_at"] = _now_iso()
                history = list(self._session_state.get("history") or [])
                history.append({
                    "id": session["id"],
                    "profile_name": session["profile_name"],
                    "trigger": session["trigger"],
                    "trigger_name": session.get("trigger_name"),
                    "started_at": session["started_at"],
                    "ended_at": session["ended_at"],
                    "ram_freed_mb": session.get("ram_freed_mb", 0.0),
                    "app_count": len(session.get("apps", [])),
                })
                self._session_state["history"] = history[-15:]
                self._session_state["active_session"] = None
            else:
                self._session_state["active_session"] = session

            self.store.save_session_state(self._session_state)
            await self._broadcast_status("restored")

            if restored_names:
                noun = "app" if len(restored_names) == 1 else "apps"
                message = f"Restored {len(restored_names)} {noun}: {', '.join(restored_names[:4])}"
                if len(restored_names) > 4:
                    message += f" +{len(restored_names) - 4} more"
                message += "."
            else:
                message = "Boost mode deactivated and power plan restored."

            return {"success": True, "message": message, "status": self.get_status()}

    async def _restore_app_record(self, record: Dict[str, Any]) -> bool:
        action = record.get("action")
        pids = list(record.get("pids") or [])
        exe = record.get("exe") or ""
        cwd = record.get("cwd") or None

        if action == "suspended":
            resumed_any = False
            for pid in pids:
                try:
                    proc = psutil.Process(pid)
                    proc.resume()
                    resumed_any = True
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
            if resumed_any:
                return True
            # Fallback: if suspended PIDs vanished, relaunch cleanly.
            return self.win32.launch_detached(exe, cwd)

        if action == "eco":
            for pid in pids:
                self.win32.set_eco_qos(pid, False)
            return True

        if action == "closed":
            if not exe:
                return True
            return self.win32.launch_detached(exe, cwd)

        return True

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
        if not session:
            return {"success": False, "message": "No apps are currently sleeping or closed by Game Booster."}
        needle = (app_query or "").strip().lower()
        match = next(
            (
                a for a in session.get("apps", [])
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
