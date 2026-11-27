"""Local-only audio at call time; never reuse Aiden's privileged speech pipeline."""
from __future__ import annotations

import asyncio
import ctypes
import hashlib
import io
import sys
import time
import wave
from pathlib import Path

from .core import Reply
from .prompts import PROMPTS

RATE = 16000


def aiden_is_running() -> bool:
    """The main assistant could hear a caller as its owner: refuse shared-room audio."""
    if sys.platform != "win32":
        return False
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenMutexW.argtypes = (ctypes.c_uint32, ctypes.c_bool, ctypes.c_wchar_p)
    kernel.OpenMutexW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
    for name in ("Global\\AidenAI_Main_Instance_Mutex", "Global\\AidenAI_Guardian_Mutex"):
        handle = kernel.OpenMutexW(0x00100000, False, name)
        if handle:
            kernel.CloseHandle(handle)
            return True
        if ctypes.get_last_error() == 5:
            return True  # Access denied is not proof of an absent assistant.
    return False


def wav_bytes(pcm: bytes) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(RATE)
        stream.writeframes(pcm)
    return output.getvalue()


def asset_path(directory: Path, language: str, key: str) -> Path:
    digest = hashlib.sha256(PROMPTS[language][key].encode()).hexdigest()[:16]
    return directory / f"{language}-{key}-{digest}.mp3"


async def prepare_voices(directory: Path) -> None:
    """Send ONLY public fixed prompts to Edge TTS. No caller or owner information."""
    import edge_tts

    directory.mkdir(parents=True, exist_ok=True)
    for language, voice in (("en", "en-US-GuyNeural"), ("si", "si-LK-SameeraNeural")):
        for key, text in PROMPTS[language].items():
            path = asset_path(directory, language, key)
            if path.exists():
                continue
            temporary = path.with_suffix(".tmp")
            try:
                await asyncio.wait_for(edge_tts.Communicate(text, voice).save(str(temporary)), timeout=30)
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
            print(f"Prepared public phrase: {language}/{key}", flush=True)


class LocalVoice:
    def __init__(self, model: Path, assets: Path, input_device: int | None = None, output_device: int | None = None):
        if aiden_is_running():
            raise RuntimeError("Aiden's main assistant/guardian is running. Stop it yourself before a speaker simulation; caller speech must not reach PC command listening.")
        missing = [asset_path(assets, lang, key) for lang in PROMPTS for key in PROMPTS[lang] if not asset_path(assets, lang, key).is_file()]
        if missing:
            raise RuntimeError("Public voice phrases are missing. Run --prepare-voices first, or use --text.")
        if not model.is_dir():
            raise RuntimeError("A local multilingual Whisper model directory is required; no model is downloaded during a call.")
        from faster_whisper import WhisperModel
        import sounddevice as sd

        self.model = WhisperModel(str(model.resolve()), device="cpu", compute_type="int8", cpu_threads=4, local_files_only=True)
        if "si" not in self.model.supported_languages:
            raise RuntimeError("English-only models are unsuitable. Use a multilingual Whisper model.")
        self.sd = sd
        self.input_device = input_device
        self.output_device = output_device
        self.assets = assets

        # Verify formats before consenting/starting a simulation, without recording.
        sd.check_input_settings(device=input_device, samplerate=RATE, channels=1, dtype="int16")
        sd.check_output_settings(device=output_device, samplerate=RATE, channels=1, dtype="int16")

    def speak(self, reply: Reply, deadline: float) -> None:
        # Decode locally, avoiding network TTS, caches, wake-word hooks and Redis.
        import av
        import numpy as np

        for key in reply.keys:
            if aiden_is_running():
                raise RuntimeError("Aiden started during simulation; speaker playback was stopped.")
            if time.monotonic() >= deadline:
                return
            with av.open(str(asset_path(self.assets, reply.language, key))) as container:
                resampler = av.AudioResampler(format="s16", layout="mono", rate=RATE)
                chunks = [converted.to_ndarray().reshape(-1) for frame in container.decode(audio=0) for converted in resampler.resample(frame)]
                chunks.extend(frame.to_ndarray().reshape(-1) for frame in resampler.resample(None))
            samples = np.concatenate(chunks)
            remaining = max(0, int((deadline - time.monotonic()) * RATE))
            self.sd.play(samples[:remaining], RATE, device=self.output_device, blocking=True)

    def listen(self, seconds: float = 12) -> tuple[str, bytes]:
        import numpy as np

        if aiden_is_running():
            raise RuntimeError("Aiden started during simulation; microphone capture was stopped.")
        # Explicit push-to-talk turns avoid recording the receptionist's speaker output.
        if not 0 < seconds <= 12:
            raise ValueError("Capture duration must be greater than zero and at most twelve seconds")
        samples = self.sd.rec(max(1, int(seconds * RATE)), samplerate=RATE, channels=1, dtype="int16", device=self.input_device, blocking=True)
        pcm = samples.tobytes()
        if np.sqrt(np.mean(samples.astype(float) ** 2)) < 60:
            return "", pcm
        # Supply raw samples: no compressed caller files or decoder compatibility
        # assumptions (recent PyAV removed faster-whisper's metadata_errors option).
        waveform = samples.reshape(-1).astype(np.float32) / 32768.0
        segments, info = self.model.transcribe(waveform, language=None, task="transcribe", beam_size=3, vad_filter=True, condition_on_previous_text=False, max_new_tokens=128, repetition_penalty=1.1)
        if info.language not in {"en", "si"}:
            return "", pcm  # Retry rather than accept an unsupported-language guess.
        text = " ".join(segment.text for segment in segments if segment.no_speech_prob < 0.6 and segment.avg_logprob > -1.0)
        if text and not any("a" <= char.lower() <= "z" or "\u0d80" <= char <= "\u0dff" for char in text):
            return "", pcm
        return text, pcm

    def close(self) -> None:
        self.sd.stop()
