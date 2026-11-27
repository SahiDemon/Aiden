"""Read-only Android call-audio inventory; never records, installs, roots or dials."""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, help="Exact expected model, e.g. SM-A536E; other phones are skipped")
    args = parser.parse_args()
    adb = shutil.which("adb")
    if not adb:
        parser.error("ADB is not available")

    def run(*command: str) -> subprocess.CompletedProcess:
        return subprocess.run([adb, *command], capture_output=True, timeout=15)

    inventory = run("devices")
    serials = [line.split()[0] for line in inventory.stdout.decode().splitlines()[1:] if line.strip().endswith("\tdevice")]
    matches = []
    for serial in serials:
        model = run("-s", serial, "shell", "getprop", "ro.product.model").stdout.decode().strip()
        if model == args.model:
            matches.append(serial)
    if len(matches) != 1:
        print(json.dumps({"matching_devices": len(matches), "expected_model": args.model, "status": "Exactly one matching authorized device is required; no configuration inspected"}))
        return 1
    serial = matches[0]

    def shell(*command: str) -> subprocess.CompletedProcess:
        return run("-s", serial, "shell", *command)

    def prop(name: str) -> str:
        return shell("getprop", name).stdout.decode("utf-8", "replace").strip()

    report = {
        "model": args.model,
        "properties": {name: prop(name) for name in (
            "ro.build.version.release", "ro.build.version.sdk", "ro.soc.model",
            "ro.board.platform", "ro.hardware", "ro.boot.verifiedbootstate",
            "ro.boot.flash.locked", "ro.boot.vbmeta.device_state",
        )},
        "selinux": shell("getenforce").stdout.decode().strip(),
        "configurations": [], "vendor_binary_readability": [],
        "live_audio_tested": False, "phone_modified": False,
        "notice": "Static declarations are not proof of an active route, app permission, usable call audio, or gateway compatibility. No runtime audio service dump or personal content is collected.",
    }
    for path in ("/vendor/etc/audio_policy_configuration.xml", "/vendor/etc/audio_policy_configuration_base.xml", "/vendor/etc/mixer_paths.xml"):
        result = shell("cat", path)
        entry = {"path": path, "readable": result.returncode == 0}
        if result.returncode == 0:
            root = ET.fromstring(result.stdout)
            entry["includes"] = [e.attrib.get("href") for e in root.iter() if e.tag.endswith("include")]
            if "audio_policy" in path:
                entry["call_related_declarations"] = [
                    {"tag": e.tag, **e.attrib} for e in root.iter()
                    if re.search(r"telephony|voice.call|incall_music", " ".join(e.attrib.values()), re.I)
                ]
            else:
                entry["call_related_declarations"] = [
                    {"path": e.attrib.get("name"), "controls": [c.attrib for c in e.iter("ctl")]}
                    for e in root.iter("path")
                    if re.search(r"incallmusic|incall.music|call.record", e.attrib.get("name", ""), re.I)
                ]
                entry["call_record_control_references"] = sorted({
                    c.attrib.get("value", "") for c in root.iter("ctl")
                    if re.search(r"callrec|call.record", c.attrib.get("value", ""), re.I)
                })
        report["configurations"].append(entry)
    for path in ("/vendor/lib64/hw/audio.primary.default.so", "/vendor/lib64/hw/audio.sec_primary.default.so", "/vendor/lib64/hw/libsecaudiohal_aidl.so"):
        # Some adb exec-out errors arrive on stdout with exit code zero.
        result = run("-s", serial, "exec-out", "cat", path)
        report["vendor_binary_readability"].append({"path": path, "elf_readable": result.stdout.startswith(b"\x7fELF")})
        # Do not save or expose vendor binaries or try to override a denial.
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
