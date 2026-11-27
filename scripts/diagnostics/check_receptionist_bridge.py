"""Read-only feasibility inventory. Does not dial, record, or change phone settings."""
from __future__ import annotations

import json
import shutil
import subprocess


def adb_read(*arguments: str) -> str:
    result = subprocess.run(["adb", *arguments], capture_output=True, text=True, timeout=10, check=True)
    return result.stdout.strip()


def main() -> None:
    report: dict = {"live_call_tested": False, "forwarding_changed": False, "audio_recorded": False}
    if shutil.which("adb"):
        try:
            lines = adb_read("devices").splitlines()[1:]
            report["authorized_adb_devices"] = sum(line.endswith("\tdevice") for line in lines)
            if report["authorized_adb_devices"] == 1:
                # Deliberately exclude subscriber numbers, identifiers, contacts and call logs.
                report["phone"] = {
                    "model": adb_read("shell", "getprop", "ro.product.model"),
                    "android": adb_read("shell", "getprop", "ro.build.version.release"),
                    "sdk": adb_read("shell", "getprop", "ro.build.version.sdk"),
                    "operator_labels_not_subscription_proof": adb_read("shell", "getprop", "gsm.sim.operator.alpha"),
                }
                features = adb_read("shell", "pm", "list", "features")
                report["phone"]["esim_capability"] = "feature:android.hardware.telephony.euicc\n" in features + "\n"
        except (OSError, subprocess.SubprocessError):
            report["adb_check"] = "unavailable; no phone changes attempted"
    try:
        import sounddevice as sd
        endpoints = []
        for index, device in enumerate(sd.query_devices()):
            if "Hands-Free HF" not in device["name"]:
                continue
            entry: dict = {"index": index, "input_channels": device["max_input_channels"], "output_channels": device["max_output_channels"], "format_checks": {}}
            for rate in (8000, 16000):
                try:
                    check = sd.check_input_settings if device["max_input_channels"] else sd.check_output_settings
                    check(device=index, samplerate=rate, channels=1, dtype="int16")
                    entry["format_checks"][str(rate)] = "accepted; not a live audio test"
                except Exception:
                    entry["format_checks"][str(rate)] = "not available in current device state"
            endpoints.append(entry)
        report["windows_phone_handsfree_endpoints"] = endpoints
        try:
            sd.check_input_settings(samplerate=16000, channels=1, dtype="int16")
            report["pc_microphone_16khz_mono_format"] = "accepted; no audio captured"
        except Exception:
            report["pc_microphone_16khz_mono_format"] = "unavailable"
    except ImportError:
        report["audio_inventory"] = "sounddevice is not installed in this environment"
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
