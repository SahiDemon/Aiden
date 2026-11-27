"""Owner-operated Bluetooth call-audio proof. No network, recording or call control."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
import re
import threading
import time

from .audio import aiden_is_running, asset_path

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class PhoneAudioPair:
    name: str
    hostapi: int
    input_index: int
    output_index: int
    input_name: str
    output_name: str


def phone_audio_pairs(devices: list[dict]) -> list[PhoneAudioPair]:
    """Only explicitly labelled Windows phone HF endpoints; never default devices."""
    groups: dict[tuple[str, int], dict] = {}
    for index, device in enumerate(devices):
        name = device["name"]
        if "hands-free hf audio" not in name.casefold():
            continue
        match = re.search(r";\((.+?)\)\)*\s*$", name, re.S)
        if not match:
            continue
        label = " ".join(match.group(1).split())
        group = groups.setdefault((label, device["hostapi"]), {})
        if device["max_input_channels"] and not device["max_output_channels"]:
            group.setdefault("inputs", []).append((index, name))
        if device["max_output_channels"] and not device["max_input_channels"]:
            group.setdefault("outputs", []).append((index, name))
    pairs = []
    for (name, hostapi), group in groups.items():
        if len(group.get("inputs", [])) != 1 or len(group.get("outputs", [])) != 1:
            continue  # Ambiguous device matches must not select another audio endpoint.
        incoming, outgoing = group["inputs"][0], group["outputs"][0]
        pairs.append(PhoneAudioPair(name, hostapi, incoming[0], outgoing[0], incoming[1], outgoing[1]))
    return pairs


class BluetoothAudioProof:
    def __init__(self, sd, pair: PhoneAudioPair):
        self.sd = sd
        self.pair = pair
        self.stop = threading.Event()

    def validate(self, confirmed_test_call: bool = False, require_confirmation: bool = True) -> None:
        if require_confirmation and not confirmed_test_call:
            raise RuntimeError("Confirm a cooperating test caller and manually answered Bluetooth call first.")
        if aiden_is_running():
            raise RuntimeError("Stop Aiden's normal assistant/guardian before this audio proof.")
        current = phone_audio_pairs(list(self.sd.query_devices()))
        if self.pair not in current:
            raise RuntimeError("Audio devices changed. Refresh and select the phone again.")

    def supported_rates(self) -> list[int]:
        self.validate(require_confirmation=False)
        rates = []
        for rate in (8000, 16000):
            try:
                self.sd.check_input_settings(device=self.pair.input_index, channels=1, dtype="int16", samplerate=rate)
                self.sd.check_output_settings(device=self.pair.output_index, channels=1, dtype="int16", samplerate=rate)
                rates.append(rate)
            except Exception:
                continue
        return rates

    def measure(self, rate: int, confirmed_test_call: bool) -> dict:
        """Calculate aggregate levels for three seconds; retain no audio samples."""
        import numpy as np
        self.validate(confirmed_test_call)
        if rate not in self.supported_rates():
            raise RuntimeError("The selected phone does not accept that audio format in its current state.")
        stats = {"frames": 0, "peak": 0.0, "sum_squares": 0.0, "samples": 0, "audio_errors": 0}

        def callback(samples, frames, timing, status):
            values = samples.astype(np.float64) / 32768.0
            if not values.size:
                return
            stats["frames"] += 1
            stats["samples"] += int(values.size)
            stats["peak"] = max(stats["peak"], float(np.max(np.abs(values))))
            stats["sum_squares"] += float(np.sum(values * values))
            stats["audio_errors"] += int(bool(status))

        with self.sd.InputStream(device=self.pair.input_index, channels=1, samplerate=rate, dtype="int16", callback=callback):
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and not self.stop.wait(0.05):
                if aiden_is_running():
                    raise RuntimeError("Aiden started; capture stopped.")
        count = stats["samples"]
        rms = (stats["sum_squares"] / count) ** 0.5 if count else 0.0
        return {"samples_measured": count, "rms": round(rms, 5), "peak": round(stats["peak"], 5), "audio_errors": stats["audio_errors"], "cancelled": self.stop.is_set(), "recording_saved": False}

    def send_phrase(self, rate: int, language: str, confirmed_test_call: bool) -> None:
        import av
        import numpy as np
        self.validate(confirmed_test_call)
        if rate not in self.supported_rates():
            raise RuntimeError("The selected phone audio format is unavailable.")
        if language not in {"si", "en"}:
            raise ValueError("Language must be si or en")
        path = asset_path(ROOT / ".local/receptionist/voices", language, "name")
        if not path.is_file():
            raise RuntimeError("Cached public phrase is missing. Prepare receptionist voices first.")
        with av.open(str(path)) as container:
            resampler = av.AudioResampler(format="s16", layout="mono", rate=rate)
            chunks = [part.to_ndarray().reshape(-1) for frame in container.decode(audio=0) for part in resampler.resample(frame)]
            chunks.extend(part.to_ndarray().reshape(-1) for part in resampler.resample(None))
        samples = np.concatenate(chunks)[:rate * 8]
        position = 0

        def callback(output, frames, timing, status):
            nonlocal position
            output.fill(0)
            if self.stop.is_set():
                raise self.sd.CallbackStop
            count = min(frames, len(samples) - position)
            output[:count, 0] = samples[position:position + count]
            position += count
            if position == len(samples):
                raise self.sd.CallbackStop

        with self.sd.OutputStream(device=self.pair.output_index, channels=1, samplerate=rate, dtype="int16", callback=callback) as stream:
            deadline = time.monotonic() + 10
            while stream.active and time.monotonic() < deadline and not self.stop.wait(0.05):
                if aiden_is_running():
                    raise RuntimeError("Aiden started; playback stopped.")


def open_window() -> None:
    import queue
    import tkinter as tk
    from tkinter import ttk
    import sounddevice as sd

    window = tk.Tk()
    window.title("Aiden · Bluetooth call-audio proof")
    window.geometry("700x580")
    window.minsize(540, 500)
    panel = ttk.Frame(window, padding=24)
    panel.pack(fill="both", expand=True)
    ttk.Label(panel, text="Bluetooth call-audio proof", font=("Segoe UI", 18)).pack(anchor="w")
    ttk.Label(panel, text="A53 ↔ Windows PC · no cloud upload · no saved recordings", wraplength=620).pack(anchor="w", pady=(6, 18))
    instructions = "1. Pair the A53 with Windows for calls.\n2. Arrange a test call with someone who agrees to participate.\n3. Manually answer and route the call to the PC.\n4. Select the A53's phone audio below. No forwarding is needed."
    ttk.Label(panel, text=instructions, wraplength=620, justify="left").pack(anchor="w", pady=(0, 16))
    pairs: list[PhoneAudioPair] = []
    selection = ttk.Combobox(panel, state="readonly")
    selection.pack(fill="x")
    controls = ttk.Frame(panel)
    controls.pack(fill="x", pady=12)
    rate = tk.StringVar(value="16000")
    language = tk.StringVar(value="si")
    ttk.Label(controls, text="Rate").pack(side="left")
    ttk.Combobox(controls, textvariable=rate, values=("8000", "16000"), state="readonly", width=8).pack(side="left", padx=(8, 20))
    ttk.Label(controls, text="Reply language").pack(side="left")
    ttk.Combobox(controls, textvariable=language, values=("si", "en"), state="readonly", width=6).pack(side="left", padx=8)
    confirmed = tk.BooleanVar(value=False)
    ttk.Checkbutton(panel, variable=confirmed, text="I confirm a cooperating test caller is connected").pack(anchor="w", pady=8)
    row = ttk.Frame(panel)
    row.pack(fill="x", pady=12)
    status = tk.StringVar(value="Select the correct phone. A listed endpoint does not prove live audio works.")
    ttk.Label(panel, textvariable=status, wraplength=620, justify="left").pack(anchor="w", pady=12)
    ttk.Label(panel, text="The caller must confirm hearing the phrase. Non-zero input levels alone do not prove caller speech reached us. This app does not answer, dial or transfer calls.", wraplength=620).pack(anchor="w", pady=8)
    updates: queue.Queue[str] = queue.Queue()
    active: list[BluetoothAudioProof] = []
    busy = False

    def refresh():
        if active:
            return
        pairs[:] = phone_audio_pairs(list(sd.query_devices()))
        selection["values"] = [f"{p.name} · input {p.input_index} / output {p.output_index}" for p in pairs]
        selection.set("")
        confirmed.set(False)
        status.set("Select the A53's phone audio." if pairs else "No matching phone HF input/output pair found. Pair the A53 for calls, then refresh.")

    def run_action(action: str):
        nonlocal busy
        if busy:
            return
        index = selection.current()
        if index < 0:
            status.set("Select the correct phone explicitly; the default microphone and speakers are never used.")
            return
        proof = BluetoothAudioProof(sd, pairs[index])
        permission = confirmed.get()
        selected_rate, selected_language = int(rate.get()), language.get()
        active[:] = [proof]
        busy = True
        status.set("Checking phone formats…" if action == "formats" else "Running a bounded local audio test…")

        def worker():
            try:
                if action == "formats":
                    result = proof.supported_rates()
                    message = f"Accepted format checks: {result}. This is not a live-call audio result."
                elif action == "measure":
                    result = proof.measure(selected_rate, permission)
                    message = f"Input: {result['samples_measured']} samples; RMS {result['rms']}; peak {result['peak']}; audio errors {result['audio_errors']}. No audio saved."
                else:
                    proof.send_phrase(selected_rate, selected_language, permission)
                    message = "Test stopped." if proof.stop.is_set() else "Public phrase sent to the selected phone endpoint. Ask the remote caller whether they heard it."
                updates.put(message)
            except RuntimeError as error:
                updates.put(str(error))
            except Exception as error:
                updates.put(f"Audio test failed ({type(error).__name__}). Check the Bluetooth call route; there is no fallback to PC audio.")
        threading.Thread(target=worker, daemon=True).start()

    ttk.Button(row, text="Refresh phones", command=refresh).pack(side="left", padx=(0, 6))
    ttk.Button(row, text="Check formats", command=lambda: run_action("formats")).pack(side="left", padx=6)
    ttk.Button(row, text="Measure input · 3 sec", command=lambda: run_action("measure")).pack(side="left", padx=6)
    ttk.Button(panel, text="Send fixed Sinhala / English test phrase", command=lambda: run_action("send")).pack(anchor="w")
    ttk.Button(panel, text="Stop audio test", command=lambda: [proof.stop.set() for proof in active]).pack(anchor="w", pady=8)

    def poll():
        nonlocal busy
        try:
            message = updates.get_nowait()
        except queue.Empty:
            pass
        else:
            status.set(message)
            active.clear()
            busy = False
        window.after(100, poll)

    def close():
        for proof in active:
            proof.stop.set()
        window.destroy()

    window.protocol("WM_DELETE_WINDOW", close)
    refresh()
    poll()
    window.mainloop()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="List paired phone audio endpoints without opening audio")
    args = parser.parse_args()
    if args.list:
        import sounddevice as sd
        for pair in phone_audio_pairs(list(sd.query_devices())):
            print(f"{pair.name}: input={pair.input_index}, output={pair.output_index}")
    else:
        open_window()


if __name__ == "__main__":
    main()
