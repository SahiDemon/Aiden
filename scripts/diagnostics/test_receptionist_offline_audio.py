"""Transcribe public synthetic phrases offline, without opening any audio device."""
from __future__ import annotations

import json
import argparse
from pathlib import Path
import socket
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import av
import numpy as np
from faster_whisper import WhisperModel

from src.receptionist.audio import RATE, asset_path
from src.receptionist.prompts import PROMPTS


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", type=Path, default=ROOT / ".local/receptionist/models/small")
    args = parser.parse_args()
    def denied(*args, **kwargs):
        raise AssertionError("Network connection attempted in offline audio test")

    socket.socket.connect = denied
    model = WhisperModel(str(args.model), device="cpu", compute_type="int8", cpu_threads=4, local_files_only=True)
    for language in ("en", "si"):
        started = time.monotonic()
        path = asset_path(ROOT / ".local/receptionist/voices", language, "name")
        with av.open(str(path)) as container:
            resampler = av.AudioResampler(format="s16", layout="mono", rate=RATE)
            chunks = [part.to_ndarray().reshape(-1) for frame in container.decode(audio=0) for part in resampler.resample(frame)]
            chunks.extend(frame.to_ndarray().reshape(-1) for frame in resampler.resample(None))
        waveform = np.concatenate(chunks).astype(np.float32) / 32768.0
        segments, info = model.transcribe(waveform, language=None, task="transcribe", beam_size=3, vad_filter=True, condition_on_previous_text=False, max_new_tokens=128, repetition_penalty=1.1)
        text = " ".join(segment.text for segment in segments)
        print(json.dumps({"public_synthetic_phrase": language + "/name", "expected": PROMPTS[language]["name"], "detected_language": info.language, "transcript": text, "elapsed_seconds": round(time.monotonic() - started, 2)}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
