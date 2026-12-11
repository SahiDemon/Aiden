"""Windows elevation helpers.

Aiden can run elevated ("Admin mode": a scheduled task with the highest run level) so the memory
cleaner works without a UAC prompt per action. The apps Aiden opens must still run as the normal
user, so when elevated we launch them with the desktop shell's (explorer's) unelevated token.
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from ctypes import wintypes
from typing import Optional, Sequence, Tuple, Union

from src.utils.logger import get_logger

logger = get_logger(__name__)

_TOKEN_QUERY = 0x0008
_TOKEN_DUPLICATE = 0x0002
_TOKEN_ELEVATION = 20
_TOKEN_ACCESS_FOR_DUP = 0x18B  # ASSIGN_PRIMARY | DUPLICATE | QUERY | ADJUST_DEFAULT | ADJUST_SESSIONID
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SECURITY_IMPERSONATION = 2
_TOKEN_PRIMARY = 1
_CREATE_NEW_CONSOLE = 0x10
_CREATE_UNICODE_ENVIRONMENT = 0x400
_CREATE_NO_WINDOW = 0x08000000
_STARTF_USESHOWWINDOW = 0x1
_SW_HIDE = 0


def is_elevated() -> bool:
    """True when this process runs with an elevated (Administrator) token."""
    if sys.platform != "win32":
        return False
    try:
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        advapi32.GetTokenInformation.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
        ]
        token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), _TOKEN_QUERY, ctypes.byref(token)):
            return _is_user_admin()
        try:
            elevation = wintypes.DWORD()
            size = wintypes.DWORD()
            if advapi32.GetTokenInformation(
                token, _TOKEN_ELEVATION, ctypes.byref(elevation), ctypes.sizeof(elevation), ctypes.byref(size)
            ):
                return bool(elevation.value)
            return _is_user_admin()
        finally:
            kernel32.CloseHandle(token)
    except Exception:
        return _is_user_admin()


def _is_user_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


class _StartupInfo(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR), ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD), ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD), ("lpReserved2", ctypes.c_void_p),
        ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE),
    ]


class _ProcessInformation(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD),
    ]


def _shell_token() -> Optional[wintypes.HANDLE]:
    """Primary token duplicated from the desktop shell (explorer), which runs unelevated."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    user32.GetShellWindow.restype = wintypes.HWND
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.DuplicateTokenEx.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.POINTER(wintypes.HANDLE),
    ]
    hwnd = user32.GetShellWindow()
    if not hwnd:
        return None
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    process = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not process:
        return None
    try:
        shell_token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(process, _TOKEN_DUPLICATE, ctypes.byref(shell_token)):
            return None
        try:
            primary = wintypes.HANDLE()
            if not advapi32.DuplicateTokenEx(
                shell_token, _TOKEN_ACCESS_FOR_DUP, None, _SECURITY_IMPERSONATION, _TOKEN_PRIMARY, ctypes.byref(primary)
            ):
                return None
            return primary
        finally:
            kernel32.CloseHandle(shell_token)
    finally:
        kernel32.CloseHandle(process)


def _create_process_with_token(cmdline: str, cwd: Optional[str], hide: bool = False) -> Tuple[bool, int]:
    """Start `cmdline` with the shell's unelevated token. Returns (started, winerror); winerror is 0 on success."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    token = _shell_token()
    if not token:
        return False, -1
    try:
        advapi32.CreateProcessWithTokenW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD,
            ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(_StartupInfo), ctypes.POINTER(_ProcessInformation),
        ]
        startup = _StartupInfo()
        startup.cb = ctypes.sizeof(startup)
        flags = _CREATE_UNICODE_ENVIRONMENT
        if hide:
            # cmd.exe would otherwise open a visible console window.
            startup.dwFlags = _STARTF_USESHOWWINDOW
            startup.wShowWindow = _SW_HIDE
            flags |= _CREATE_NO_WINDOW
        info = _ProcessInformation()
        buffer = ctypes.create_unicode_buffer(cmdline)
        ok = advapi32.CreateProcessWithTokenW(
            token, 0, None, buffer, flags, None,
            cwd if cwd and os.path.isdir(cwd) else None, ctypes.byref(startup), ctypes.byref(info),
        )
        if not ok:
            error = ctypes.get_last_error()
            logger.debug("CreateProcessWithTokenW failed: WinError %s", error)
            return False, error or -1
        kernel32.CloseHandle(info.hProcess)
        kernel32.CloseHandle(info.hThread)
        return True, 0
    finally:
        kernel32.CloseHandle(token)


def launch_with_shell_token(
    cmdline: Union[str, Sequence[str]], cwd: Optional[str] = None, hide: bool = False
) -> Tuple[bool, int]:
    """Start a program unelevated via the shell token only (no explorer fallback, so never a UAC prompt).

    Returns (started, winerror). winerror 740 means the program's manifest requires Administrator.
    """
    if sys.platform != "win32":
        return False, -1
    text = cmdline if isinstance(cmdline, str) else subprocess.list2cmdline([str(c) for c in cmdline])
    try:
        return _create_process_with_token(text, cwd, hide)
    except Exception as exc:
        logger.debug("launch_with_shell_token failed: %s", exc)
        return False, -1


def open_in_explorer(target: str) -> bool:
    """`explorer.exe <file-or-url>`: opens the target with its default handler, unelevated.

    Only meaningful for a single file or URL; for an exe whose manifest needs Administrator this
    shows a UAC prompt, so callers must only use it for something the user asked for.
    """
    if sys.platform != "win32" or not target:
        return False
    try:
        subprocess.Popen(
            ["explorer.exe", target], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        return True
    except Exception as exc:
        logger.warning("open_in_explorer failed for %s: %s", target, exc)
        return False


def launch_unelevated(
    cmdline: Union[str, Sequence[str]], cwd: Optional[str] = None, hide: bool = False,
    fallback_target: Optional[str] = None,
) -> bool:
    """Start a program as the normal desktop user even when this process is elevated.

    Uses the shell's token (CreateProcessWithTokenW). `fallback_target`, when given, is a single file or
    URL that explorer.exe may open if the token path fails; with no fallback target a failure returns False
    (an arbitrary command line can't be expressed as an explorer argument).
    """
    started, _error = launch_with_shell_token(cmdline, cwd, hide)
    if started:
        return True
    if fallback_target:
        return open_in_explorer(fallback_target)
    return False


def open_url_unelevated(url: str) -> bool:
    """Open a URL in the user's default browser as the normal user (a browser started elevated would run as admin).

    Windows' own URL handler is started with the shell's unelevated token. Handing a web address to
    explorer.exe is not used: Explorer can answer with a Documents folder window instead of the browser.
    """
    if sys.platform != "win32" or not url:
        return False
    started, _error = launch_with_shell_token(["rundll32.exe", "url.dll,FileProtocolHandler", url], hide=True)
    if started:
        return True
    try:
        import webbrowser

        return bool(webbrowser.open(url, new=2))
    except Exception as exc:
        logger.warning("Could not open %s: %s", url, exc)
        return False


def open_url(url: str) -> bool:
    """webbrowser.open that stays unelevated when Aiden is elevated."""
    if is_elevated():
        return open_url_unelevated(url)
    import webbrowser

    return bool(webbrowser.open(url, new=2))


def spawn_user_shell(command: str, **popen_kwargs) -> bool:
    """`subprocess.Popen(command, shell=True)` that keeps the child unelevated when Aiden is elevated.

    Elevated, the command runs as `cmd.exe /d /s /c "<command>"` (with /s, cmd strips exactly one outer pair of
    quotes, so paths with spaces and quoted exe + args work like Popen's own shell=True) in a hidden window.
    Raises OSError when the process could not be started, like Popen would.
    """
    if is_elevated():
        started, error = launch_with_shell_token(f'cmd.exe /d /s /c "{command}"', hide=True)
        if not started:
            raise OSError(f"Could not start {command!r} unelevated (WinError {error})")
        return True
    subprocess.Popen(command, shell=True, **popen_kwargs)
    return True


def startfile_user(path: str) -> None:
    """os.startfile that opens the file as the normal user even when Aiden is elevated."""
    if is_elevated():
        if not open_in_explorer(path):
            raise OSError(f"Could not open {path} unelevated")
        return
    os.startfile(path)  # type: ignore[attr-defined]
