"""Elevated launch helpers: quoting, hidden window, honest failure. No real process is created."""
from __future__ import annotations

import pytest

from src.execution.game_booster import Win32ProcessOps
from src.utils import elevation


@pytest.fixture
def elevated(monkeypatch):
    monkeypatch.setattr(elevation, "is_elevated", lambda: True)
    monkeypatch.setattr(elevation.sys, "platform", "win32")
    calls = []

    def fake(cmdline, cwd=None, hide=False):
        calls.append({"cmdline": cmdline, "cwd": cwd, "hide": hide})
        return fake.result

    fake.result = (True, 0)
    monkeypatch.setattr(elevation, "launch_with_shell_token", fake)
    return calls, fake


@pytest.mark.parametrize("command", [
    r'C:\Program Files\Google\Chrome\Application\chrome.exe',
    r'"C:\Program Files (x86)\Steam\steam.exe" -applaunch 730',
    'start "" "steam://run/730"',
])
def test_spawn_user_shell_wraps_the_whole_command_in_one_extra_quote_pair(elevated, command):
    calls, _ = elevated
    assert elevation.spawn_user_shell(command) is True
    # /s makes cmd strip exactly the outer pair, leaving the command (and its own quotes) intact.
    assert calls[0]["cmdline"] == f'cmd.exe /d /s /c "{command}"'
    assert calls[0]["hide"] is True


def test_spawn_user_shell_raises_when_the_spawn_failed(elevated):
    _, fake = elevated
    fake.result = (False, 5)
    with pytest.raises(OSError):
        elevation.spawn_user_shell("notepad.exe")


def test_launch_unelevated_does_not_guess_a_fallback(monkeypatch):
    monkeypatch.setattr(elevation.sys, "platform", "win32")
    monkeypatch.setattr(elevation, "launch_with_shell_token", lambda *a, **k: (False, -1))
    opened = []
    monkeypatch.setattr(elevation, "open_in_explorer", lambda t: opened.append(t) or True)
    assert elevation.launch_unelevated("cmd.exe /d /c chrome") is False
    assert elevation.launch_unelevated(["C:\\a b\\x.exe", "--flag"]) is False
    assert opened == []
    assert elevation.launch_unelevated(["C:\\a b\\x.exe"], fallback_target="C:\\a b\\x.exe") is True
    assert opened == ["C:\\a b\\x.exe"]


def test_startfile_user_opens_the_path_itself_not_the_program_name(monkeypatch):
    monkeypatch.setattr(elevation, "is_elevated", lambda: True)
    opened = []
    monkeypatch.setattr(elevation, "open_in_explorer", lambda t: opened.append(t) or True)
    elevation.startfile_user(r"C:\Users\me\Start Menu\Game.lnk")
    assert opened == [r"C:\Users\me\Start Menu\Game.lnk"]


@pytest.fixture
def exe(tmp_path):
    path = tmp_path / "game.exe"
    path.write_text("x")
    return str(path)


def test_launch_app_never_prompts_for_uac_on_automatic_restore(monkeypatch, exe):
    from src.execution import game_booster as gb

    monkeypatch.setattr(gb, "is_elevated", lambda: True)
    monkeypatch.setattr(gb, "launch_with_shell_token", lambda *a, **k: (False, 740))
    monkeypatch.setattr(gb, "open_in_explorer", lambda t: pytest.fail("explorer would show UAC"))
    shell = []
    monkeypatch.setattr(Win32ProcessOps, "_shell_execute", staticmethod(lambda *a, **k: shell.append(k) or (True, "ok", None)))
    assert Win32ProcessOps.launch_app(exe, None, allow_elevation_prompt=False) == (False, "elevation_required")
    assert shell == []
    # A restore the user asked for may show the prompt.
    assert Win32ProcessOps.launch_app(exe, None, allow_elevation_prompt=True) == (True, "ok")
    assert shell and shell[0].get("verb") == "runas"


def test_launch_app_without_shell_token_does_not_fall_back_to_an_elevated_popen(monkeypatch, exe):
    from src.execution import game_booster as gb

    monkeypatch.setattr(gb, "is_elevated", lambda: True)
    monkeypatch.setattr(gb, "launch_with_shell_token", lambda *a, **k: (False, -1))
    monkeypatch.setattr(gb.subprocess, "Popen", lambda *a, **k: pytest.fail("would run elevated"))
    monkeypatch.setattr(gb, "open_in_explorer", lambda t: pytest.fail("no prompt allowed"))
    assert Win32ProcessOps.launch_app(exe, None, allow_elevation_prompt=False) == (False, "error")


def test_open_url_unelevated_uses_rundll32_with_the_shell_token_not_explorer(monkeypatch):
    calls = []
    monkeypatch.setattr(elevation.sys, "platform", "win32")
    monkeypatch.setattr(
        elevation, "launch_with_shell_token", lambda cmd, cwd=None, hide=False: calls.append(list(cmd)) or (True, 0)
    )
    monkeypatch.setattr(
        elevation.subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("explorer must not be used"))
    )
    assert elevation.open_url_unelevated("https://accounts.spotify.com/authorize?a=1&b=2") is True
    assert calls == [["rundll32.exe", "url.dll,FileProtocolHandler", "https://accounts.spotify.com/authorize?a=1&b=2"]]
