"""The ducker mutes other apps while Aiden listens, never Aiden itself, and heals a mute left on Aiden."""
from __future__ import annotations

from types import SimpleNamespace

from src.media import audio_session_ducker as module
from src.media.audio_session_ducker import AudioSessionDucker, _is_aiden_process


class FakeProcess:
    def __init__(self, name, pid, parent=None):
        self._name, self.pid, self._parent = name, pid, parent

    def name(self):
        return self._name

    def parent(self):
        return self._parent


class FakeVolume:
    def __init__(self, muted=False):
        self.muted = muted

    def GetMute(self):
        return int(self.muted)

    def SetMute(self, value, _ctx):
        self.muted = bool(value)


def session(process, muted=False, active=True):
    return SimpleNamespace(
        Process=process, SimpleAudioVolume=FakeVolume(muted), State=1 if active else 0, InstanceIdentifier=f"{process.pid}"
    )


def install(monkeypatch, sessions):
    monkeypatch.setattr(module, "PYCAW_AVAILABLE", True)
    monkeypatch.setattr(module, "AudioUtilities", SimpleNamespace(GetAllSessions=lambda: sessions))
    monkeypatch.setattr(module, "AudioSessionState", SimpleNamespace(Active=1), raising=False)


def test_aiden_programs_are_recognised_including_webview_children():
    app = FakeProcess("Aiden.exe", 10)
    assert _is_aiden_process(app)
    assert _is_aiden_process(FakeProcess("aiden-backend.exe", 11))
    assert _is_aiden_process(FakeProcess("msedgewebview2.exe", 12, parent=app))
    assert not _is_aiden_process(FakeProcess("msedgewebview2.exe", 13, parent=FakeProcess("chrome.exe", 5)))
    assert not _is_aiden_process(FakeProcess("chrome.exe", 14))


def test_duck_mutes_other_apps_but_never_aiden(monkeypatch):
    aiden = session(FakeProcess("aiden-backend.exe", 20))
    webview = session(FakeProcess("msedgewebview2.exe", 21, parent=FakeProcess("Aiden.exe", 9)))
    game = session(FakeProcess("fortniteclient-win64-shipping.exe", 22))
    install(monkeypatch, [aiden, webview, game])
    ducker = AudioSessionDucker()
    ducker._current_pid = 999
    state = ducker.duck_for_listening()
    assert [s["process_name"] for s in state["muted_sessions"]] == ["fortniteclient-win64-shipping.exe"]
    assert not aiden.SimpleAudioVolume.muted and not webview.SimpleAudioVolume.muted
    assert game.SimpleAudioVolume.muted


def test_unmute_aiden_sessions_heals_a_stuck_mute(monkeypatch):
    stuck = session(FakeProcess("Aiden.exe", 30), muted=True)
    other = session(FakeProcess("chrome.exe", 31), muted=True)
    install(monkeypatch, [stuck, other])
    ducker = AudioSessionDucker()
    ducker._current_pid = 999
    assert ducker.unmute_aiden_sessions() is True
    assert not stuck.SimpleAudioVolume.muted
    assert other.SimpleAudioVolume.muted  # someone else's mute is not ours to undo
