import ast
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.receptionist import bluetooth_bridge as bridge


def devices():
    return [
        {"name": "Microphone", "hostapi": 0, "max_input_channels": 1, "max_output_channels": 0},
        {"name": "Speakers", "hostapi": 0, "max_input_channels": 0, "max_output_channels": 2},
        {"name": "Output (@System32\\drivers\\bthhfenum.sys,#4;%1 Hands-Free HF Audio%0\r\n;(Test A53))", "hostapi": 4, "max_input_channels": 0, "max_output_channels": 1},
        {"name": "Input (@System32\\drivers\\bthhfenum.sys,#4;%1 Hands-Free HF Audio%0\r\n;(Test A53))", "hostapi": 4, "max_input_channels": 1, "max_output_channels": 0},
        {"name": "Headset (Hands-Free headphones)", "hostapi": 4, "max_input_channels": 1, "max_output_channels": 1},
    ]


def test_only_matching_phone_endpoints_are_paired():
    pairs = bridge.phone_audio_pairs(devices())
    assert len(pairs) == 1
    assert pairs[0].name == "Test A53"
    assert pairs[0].input_index == 3
    assert pairs[0].output_index == 2


def test_ambiguous_or_different_phone_endpoints_are_rejected():
    items = devices()
    items.append(dict(items[3]))
    assert bridge.phone_audio_pairs(items) == []
    items = devices()
    items[3]["name"] = items[3]["name"].replace("Test A53", "Other phone")
    assert bridge.phone_audio_pairs(items) == []


def proof(monkeypatch):
    monkeypatch.setattr(bridge, "aiden_is_running", lambda: False)
    calls = []
    def check(**kwargs):
        calls.append(kwargs)
        if kwargs["samplerate"] == 8000:
            raise ValueError("Unavailable")
    sd = SimpleNamespace(query_devices=devices, check_input_settings=check, check_output_settings=check)
    return bridge.BluetoothAudioProof(sd, bridge.phone_audio_pairs(devices())[0]), calls


def test_format_checks_never_use_default_pc_audio(monkeypatch):
    instance, calls = proof(monkeypatch)
    assert instance.supported_rates() == [16000]
    assert all(call["device"] in {2, 3} for call in calls)


def test_audio_requires_owner_confirmed_test_call(monkeypatch):
    instance, _ = proof(monkeypatch)
    with pytest.raises(RuntimeError, match="cooperating"):
        instance.measure(16000, False)


def test_device_change_does_not_fall_back_to_another_microphone(monkeypatch):
    instance, _ = proof(monkeypatch)
    instance.sd.query_devices = lambda: devices()[1:]
    with pytest.raises(RuntimeError, match="devices changed"):
        instance.validate(True)


def test_privileged_assistant_blocks_audio_test(monkeypatch):
    instance, _ = proof(monkeypatch)
    monkeypatch.setattr(bridge, "aiden_is_running", lambda: True)
    with pytest.raises(RuntimeError, match="normal assistant"):
        instance.validate(True)


def test_input_measurement_retains_only_aggregate_levels(monkeypatch):
    import numpy as np
    instance, _ = proof(monkeypatch)
    class Stream:
        def __init__(self, **kwargs):
            assert kwargs["device"] == 3
            self.callback = kwargs["callback"]
        def __enter__(self):
            self.callback(np.full((160, 1), 16384, dtype=np.int16), 160, None, False)
            instance.stop.set()
            return self
        def __exit__(self, *args):
            pass
    instance.sd.InputStream = Stream
    measured = instance.measure(16000, True)
    assert measured["samples_measured"] == 160
    assert measured["rms"] == measured["peak"] == 0.5
    assert measured["recording_saved"] is False
    assert not any(isinstance(value, (bytes, np.ndarray)) for value in measured.values())


def test_proof_module_has_no_network_or_privileged_calling_imports():
    tree = ast.parse(Path(bridge.__file__).read_text(encoding="utf-8"))
    forbidden = ("socket", "httpx", "requests", "websocket", "subprocess", "src.core", "src.execution", "src.ai", "src.api")
    imports = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.append(node.module)
    assert not any(name.startswith(forbidden) for name in imports)
