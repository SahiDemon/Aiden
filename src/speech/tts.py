"""
Text-to-Speech (TTS) System with Caching
Migrated and enhanced from original voice_system.py
Supports multiple TTS providers: Gemini TTS (streaming, expressive), Edge TTS,
Google Chirp 3 HD, and offline pyttsx3. Edge/offline double as the automatic
fallback when Gemini fails.
"""
import asyncio
import hashlib
import json
import math
from collections import OrderedDict
import os
import tempfile
from typing import Optional
import edge_tts
import pygame
import subprocess
import sys
import time
from contextlib import suppress
import numpy as np

from src.database.redis_client import get_redis_client
from src.utils.config import get_settings
from src.utils.logger import get_logger
from src.utils.paths import resource_path
from src.speech.audio_cues import ACTIVATION_TONE_HZ
from src.speech.expression import build_styled_text, prepare_for_gemini_tts, sanitize_for_tts, strip_expression
from src.speech.voices import edge_rate_string
from src.speech import gemini_tts
from src.speech.tts_disk_cache import TtsDiskCache

logger = get_logger(__name__)


def _activation_tone_pcm(sample_rate: int, channels: int) -> np.ndarray:
    """A 120ms non-voice readiness tone with smooth edges."""
    count = int(sample_rate * 0.12)
    phase = np.arange(count, dtype=np.float64) / sample_rate
    envelope = np.ones(count)
    ramp = max(1, int(sample_rate * 0.01))
    envelope[:ramp] = np.linspace(0, 1, ramp)
    envelope[-ramp:] = np.linspace(1, 0, ramp)
    mono = (np.sin(2 * np.pi * ACTIVATION_TONE_HZ * phase) * envelope * 4000).astype(np.int16)
    return mono if channels == 1 else np.repeat(mono[:, None], channels, axis=1)

# Pygame mixer is initialized lazily on first use (see _ensure_mixer())
# so it always runs on the correct thread.
PYGAME_AVAILABLE = True  # assumed True until proven otherwise
_MIXER_INITIALIZED = False


def _ensure_mixer() -> bool:
    """Lazily initialize pygame mixer. Safe to call multiple times."""
    global _MIXER_INITIALIZED, PYGAME_AVAILABLE
    if _MIXER_INITIALIZED:
        return PYGAME_AVAILABLE
    try:
        if not pygame.mixer.get_init():
            pygame.mixer.init()
        _MIXER_INITIALIZED = True
        PYGAME_AVAILABLE = True
    except Exception as e:
        logger.warning(f"Pygame mixer init failed: {e}")
        PYGAME_AVAILABLE = False
        _MIXER_INITIALIZED = True  # don't keep retrying
    return PYGAME_AVAILABLE


class TTSEngine:
    """
    Text-to-Speech engine with Redis caching
    Supports multiple providers:
    - Microsoft Edge TTS (default)
    - Google Cloud TTS with Chirp 3 HD voices
    - Offline pyttsx3 (fallback)
    """
    
    def __init__(self):
        self.settings = get_settings()
        self.provider = self.settings.speech.tts_provider
        self.voice_id = self.settings.speech.tts_voice
        self.rate = self.settings.speech.tts_rate
        self.temp_dir = tempfile.gettempdir()
        self._word_timings = OrderedDict()
        self._speech_generation = 0
        
        self.google_voice = self.settings.speech.google_tts_voice
        self.google_pitch = self.settings.speech.google_tts_pitch
        self.google_speaking_rate = self.settings.speech.google_tts_speaking_rate
        self.google_credentials_path = self.settings.speech.google_tts_credentials_path
        self.google_client = None
        
        # Gemini TTS settings (keys are shared with the Gemini brain settings)
        speech = self.settings.speech
        self.gemini_model = speech.gemini_tts_model
        self.gemini_voice = speech.gemini_tts_voice
        self.gemini_style = speech.gemini_tts_style
        self.gemini_style_enabled = bool(getattr(speech, "gemini_tts_style_enabled", True))
        self.gemini_jitter_ms = speech.gemini_tts_jitter_ms
        self._gemini_client = None
        self._stream_channel = None

        # Initialize Google TTS client if provider is google
        if self.provider == "google":
            self._init_google_client()
        
        self.audio_queue = asyncio.Queue()
        self.is_processing = False
        self._wake_word_pause_depth = 0
        
        asyncio.create_task(self._process_queue())
        
        if self.provider == "gemini" and not gemini_tts.collect_api_keys(self.settings.gemini):
            logger.warning("TTS provider is gemini but no Gemini API key is configured; "
                           "speech will use the Edge/offline fallback.")
        active_voice = {"gemini": self.gemini_voice, "google": self.google_voice}.get(self.provider, self.voice_id)
        logger.info(f"TTS Engine initialized: provider={self.provider}, voice={active_voice}")

        # Pre-load commonly used sound effects for zero-latency playback
        self._preloaded_sounds: dict[str, pygame.mixer.Sound] = {}
        self._preload_common_sounds()

    def _preload_common_sounds(self):
        """Pre-load frequently used sound effects into memory for instant playback."""
        if not _ensure_mixer():
            return
        # A voice-like MP3 acknowledgement can be recognized as a command
        # when capture is already active. Generate a pure readiness tone.
        try:
            sample_rate, _, channels = pygame.mixer.get_init()
            self._preloaded_sounds["activation"] = pygame.sndarray.make_sound(
                _activation_tone_pcm(sample_rate, channels)
            )
        except Exception as exc:
            logger.warning("Could not prepare activation tone: %s", exc)
        common_sounds = ["mmm1", "mmm2", "error", "success"]
        for name in common_sounds:
            try:
                sound_path = resource_path("sounds", f"{name}.mp3")
                if not sound_path.exists():
                    sound_path = resource_path("sounds", f"{name}.MP3")
                if sound_path.exists():
                    sound = pygame.mixer.Sound(str(sound_path))
                    sound.set_volume(0.6)
                    self._preloaded_sounds[name.lower()] = sound
            except Exception as e:
                logger.debug(f"TTS: Could not pre-load sound {name}: {e}")
        logger.info(f"TTS: Pre-loaded {len(self._preloaded_sounds)} sound effects into memory")

    def is_sound_ready(self, sound_name: str) -> bool:
        """Return whether a cue is preloaded or available for disk fallback."""
        if sound_name.lower() in self._preloaded_sounds:
            return True
        if sound_name.lower() == "activation":
            return False
        return any(
            resource_path("sounds", f"{sound_name}{suffix}").exists()
            for suffix in (".mp3", ".MP3")
        )

    def _pause_wake_word_detection(self) -> bool:
        """Pause wake-word detection while TTS audio is playing."""
        try:
            from src.core.wake_word_manager import get_wake_word_manager

            wake_word_manager = get_wake_word_manager()
            if not wake_word_manager or not getattr(wake_word_manager, "detector", None):
                return False

            if not wake_word_manager.get_state():
                return False

            if self._wake_word_pause_depth == 0:
                detector = wake_word_manager.detector
                if getattr(detector, "is_paused", getattr(detector, "_paused", False)):
                    # Capture already owns the pause. Playback must not resume
                    # the wake microphone underneath an active recording.
                    return False
                wake_word_manager.detector.pause()
                logger.debug("TTS: Paused wake-word detection during playback")

            self._wake_word_pause_depth += 1
            return True
        except Exception as e:
            logger.debug(f"TTS: Could not pause wake-word detection: {e}")
            return False

    def _resume_wake_word_detection(self, was_paused: bool):
        """Resume wake-word detection after TTS playback completes."""
        if not was_paused:
            return

        try:
            self._wake_word_pause_depth = max(0, self._wake_word_pause_depth - 1)
            if self._wake_word_pause_depth != 0:
                return

            from src.core.wake_word_manager import get_wake_word_manager

            wake_word_manager = get_wake_word_manager()
            if wake_word_manager and getattr(wake_word_manager, "detector", None):
                wake_word_manager.detector.resume()
                logger.debug("TTS: Resumed wake-word detection after playback")
        except Exception as e:
            logger.debug(f"TTS: Could not resume wake-word detection: {e}")
    
    def _init_google_client(self):
        """Initialize Google Cloud TTS client"""
        try:
            from google.cloud import texttospeech
            
            # Set credentials if path is provided
            if self.google_credentials_path and os.path.exists(self.google_credentials_path):
                os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = self.google_credentials_path
            
            self.google_client = texttospeech.TextToSpeechClient()
            logger.info(f"Google TTS client initialized with voice: {self.google_voice}")
        except Exception as e:
            logger.error(f"Failed to initialize Google TTS client: {e}")
            logger.warning("Falling back to Edge TTS provider")
            self.provider = "edge"

    async def _process_queue(self):
        """Process audio queue sequentially"""
        logger.info("TTS: Queue processor started")
        while True:
            try:
                task = await self.audio_queue.get()
                self.is_processing = True
                try:
                    task_type = task.get("type")
                    
                    if task_type == "speak":
                        playback_generation = getattr(self, "_speech_generation", 0)
                        audio_data = task.get("data")
                        stream = task.get("stream")
                        text = task.get("text")
                        self._active_speech_requested_at = task.get("requested_at")
                        
                        from src.speech.playback_events import register_playback, wait_for_playback
                        source = task.get("source", "local")
                        if stream is not None:
                            # Gemini gives no word timings and the audio is still
                            # arriving: estimate from the text length up front.
                            words = gemini_tts.estimate_word_timings(
                                text or "", gemini_tts.estimate_duration_seconds(text or ""))
                        else:
                            words = self._timings_for(audio_data)
                        playback = register_playback(text or "", words, source)
                        self._active_playback = playback

                        from src.utils.websocket_broadcast import broadcast_voice_status, broadcast_message
                        await broadcast_voice_status(
                            "processing" if source == "web" else "speaking",
                            speaking=source != "web", active=True, source=source,
                        )
                        if text:
                            await broadcast_message("assistant_speaking", playback)

                        if playback_generation != getattr(self, "_speech_generation", 0) or (
                                stream is not None and stream.generation != playback_generation):
                            from src.speech.playback_events import cancel_playback
                            cancel_playback(playback["speech_id"])
                            if stream is not None:
                                stream.cancel()
                            if source == "web":
                                await wait_for_playback(playback["speech_id"])
                            continue

                        wake_word_paused = self._pause_wake_word_detection()
                        try:
                            source = task.get("source", "local")
                            if stream is not None:
                                await self._play_gemini_stream(stream, task, source)
                            else:
                                await self._play_audio_data(audio_data, source=source)
                            if source == "web":
                                await wait_for_playback(playback["speech_id"])
                        finally:
                            self._resume_wake_word_detection(wake_word_paused)
                        
                        await broadcast_voice_status("idle", speaking=False, source=source)
                        
                    elif task_type == "sound":
                        sound_path = task.get("path")
                        wake_word_paused = self._pause_wake_word_detection()

                        async def _play_sound_and_resume():
                            try:
                                await self._play_sound_file(sound_path)
                            finally:
                                self._resume_wake_word_detection(wake_word_paused)

                        # Play sound NON-BLOCKING (fire and forget task)
                        asyncio.create_task(_play_sound_and_resume())
                finally:
                    self.audio_queue.task_done()
                    self.is_processing = False
            except Exception as e:
                logger.error(f"Error in TTS queue processor: {e}")
    
    async def speak(self, text: str, source: str = "local", tone: Optional[str] = None):
        """
        Convert text to speech and play it
        Uses Redis cache for common phrases

        Args:
            text: Text to speak. For Gemini it may carry a leading ``[style]``
                and inline ``<tags>``; other providers speak the stripped text.
            source: Source of the request (e.g., 'local', 'web')
            tone: Optional short mood phrase used as the Gemini style.
        """
        if not text or source == "web_text":
            return

        generation = getattr(self, "_speech_generation", 0)

        if getattr(self, "provider", "") == "gemini":
            if strip_expression(text):
                await self._speak_gemini(text, source, tone, generation)
            return

        # Non-Gemini providers read plain text only.
        text = strip_expression(sanitize_for_tts(text))
        if not text:
            return

        try:
            requested_at = time.perf_counter()
            logger.info(f"TTS: Speaking: '{text[:50]}...'")
            
            # Broadcast speaking status (will be done in queue processor)
            # from src.utils.websocket_broadcast import broadcast_voice_status, broadcast_message
            # await broadcast_voice_status("speaking", speaking=True)
            # await broadcast_message("assistant_speaking", {"text": text})
            
            cached_audio = await self._get_cached_audio(text)
            if generation != getattr(self, "_speech_generation", 0):
                return
            logger.info("[TIMING] TTS cache lookup: %.0f ms | provider=%s hit=%s",
                        (time.perf_counter() - requested_at) * 1000, self.provider, bool(cached_audio))
            
            if cached_audio:
                logger.debug("TTS: Using cached audio")
                await self.audio_queue.put({
                    "type": "speak",
                    "data": cached_audio,
                    "text": text,
                    "source": source,
                    "requested_at": requested_at,
                })
            else:
                logger.debug("TTS: Generating new audio")
                audio_data = None
                cache_generated_audio = True
                generation_started_at = time.perf_counter()
                try:
                    if self.provider == "google":
                        audio_data = await self._generate_google_speech(text)
                    elif self.provider == "edge":
                        audio_data = await self._generate_speech(text)
                    else:  # offline
                        audio_data = await self._generate_offline_speech(text)
                except Exception as e:
                    if generation != getattr(self, "_speech_generation", 0):
                        return
                    error_str = str(e)
                    if "getaddrinfo failed" in error_str or "Cannot connect" in error_str:
                        logger.warning(f"TTS: {self.provider.upper()} unavailable (network issue), using offline TTS")
                    else:
                        logger.warning(f"TTS: {self.provider.upper()} failed, trying offline fallback: {e}")
                    
                    try:
                        cache_generated_audio = False
                        audio_data = await self._generate_offline_speech(text)
                    except Exception as offline_e:
                        logger.error(f"TTS: Offline fallback also failed: {offline_e}")
                
                if generation != getattr(self, "_speech_generation", 0):
                    return
                if audio_data:
                    logger.info("[TIMING] TTS generation: %.0f ms | provider=%s",
                                (time.perf_counter() - generation_started_at) * 1000, self.provider)
                    # Audio is ready. Playback need not wait for Redis writes;
                    # still await persistence here so caching is not abandoned.
                    await self.audio_queue.put({
                        "type": "speak",
                        "data": audio_data,
                        "text": text,
                        "source": source,
                        "requested_at": requested_at,
                    })
                    cache_started_at = time.perf_counter()
                    if cache_generated_audio:
                        await self._cache_audio(text, audio_data)
                    logger.info("[TIMING] TTS cache save (overlaps playback): %.0f ms",
                                (time.perf_counter() - cache_started_at) * 1000)
                else:
                    raise ValueError("TTS generation failed (both online and offline)")
                
        except Exception as e:
            logger.error(f"TTS error: {e}")
            print(f"[TTS ERROR]: {text}")
            from src.utils.websocket_broadcast import broadcast_voice_status
            await broadcast_voice_status("idle", speaking=False, source=source)
    

    def _get_gemini_client(self) -> "gemini_tts.GeminiTTSClient":
        client = getattr(self, "_gemini_client", None)
        if client is None:
            keys = gemini_tts.collect_api_keys(self.settings.gemini)
            client = gemini_tts.GeminiTTSClient(keys, self.gemini_model, self.gemini_voice)
            self._gemini_client = client
        return client

    def _gemini_style_and_body(self, text: str, tone: Optional[str]) -> tuple:
        return build_styled_text(text, tone, getattr(self, "gemini_style", "") or "")

    def _gemini_identity(self, text: str, tone: Optional[str]) -> tuple:
        """(clean text, text sent to Gemini, style, cache style) for one line; speaking and warming share it."""
        style, body = self._gemini_style_and_body(text, tone)
        clean = strip_expression(body)
        tts_body = prepare_for_gemini_tts(body)
        effective_style = style if getattr(self, "gemini_style_enabled", True) else None
        # Prefix cache style so old cached clips generated with inline [style] brackets never replay.
        key_style = f"speechMetadata:{effective_style}" if effective_style else ""
        return clean, tts_body, effective_style, key_style

    async def _speak_gemini(self, text: str, source: str, tone: Optional[str], generation: int):
        requested_at = time.perf_counter()
        clean, tts_body, effective_style, key_style = self._gemini_identity(text, tone)
        logger.info("TTS: Speaking (gemini): '%s...'", clean[:50])
        try:
            cached = await self._get_cached_audio(tts_body, key_style)
            if generation != getattr(self, "_speech_generation", 0):
                return
            if cached:
                if not self._timings_for(cached):
                    self._remember_timings(cached, gemini_tts.estimate_word_timings(
                        clean, gemini_tts.wav_duration_seconds(cached)))
                await self.audio_queue.put({"type": "speak", "data": cached, "text": clean,
                                            "source": source, "requested_at": requested_at})
                return

            if source != "web":
                # Local playback streams: the request starts now and the player
                # begins as soon as the first chunk arrives.
                try:
                    client = self._get_gemini_client()
                except Exception as exc:  # e.g. no API key configured
                    logger.warning("TTS: Gemini unavailable (%s); falling back to Edge/offline", exc)
                    client = None

                async def _store(pcm: bytes, _body=tts_body, _style=key_style, _clean=clean):
                    wav = gemini_tts.pcm_to_wav(pcm)
                    self._remember_timings(wav, gemini_tts.estimate_word_timings(
                        _clean, gemini_tts.pcm_duration_seconds(len(pcm))))
                    await self._cache_audio(_body, wav, _style)

                if client is not None:
                    stream = gemini_tts.GeminiSpeechStream(
                        client, tts_body, style=effective_style, generation=generation, on_complete=_store)
                    await self.audio_queue.put({
                        "type": "speak", "stream": stream, "text": clean, "fallback_text": clean,
                        "source": source, "requested_at": requested_at,
                    })
                    return
                audio = await self._fallback_speech(clean)
                if generation != getattr(self, "_speech_generation", 0):
                    return
                if not audio:
                    raise ValueError("TTS generation failed (Gemini unavailable, Edge and offline failed)")
                await self.audio_queue.put({"type": "speak", "data": audio, "text": clean,
                                            "source": source, "requested_at": requested_at})
                return

            # Web clients need the whole clip before it can be sent.
            try:
                client = self._get_gemini_client()
                pcm = (
                    await client.generate_pcm(tts_body, style=effective_style)
                    if effective_style
                    else await client.generate_pcm(tts_body)
                )
                audio = gemini_tts.pcm_to_wav(pcm)
                self._remember_timings(audio, gemini_tts.estimate_word_timings(
                    clean, gemini_tts.pcm_duration_seconds(len(pcm))))
                cache_it = True
            except Exception as exc:
                if generation != getattr(self, "_speech_generation", 0):
                    return
                logger.warning("TTS: Gemini failed (%s); falling back to Edge/offline", exc)
                audio = await self._fallback_speech(clean)
                cache_it = False
            if generation != getattr(self, "_speech_generation", 0):
                return
            if not audio:
                raise ValueError("TTS generation failed (Gemini, Edge and offline)")
            await self.audio_queue.put({"type": "speak", "data": audio, "text": clean,
                                        "source": source, "requested_at": requested_at})
            if cache_it:
                await self._cache_audio(tts_body, audio, key_style)
        except Exception as e:
            logger.error(f"TTS error: {e}")
            print(f"[TTS ERROR]: {clean}")
            from src.utils.websocket_broadcast import broadcast_voice_status
            await broadcast_voice_status("idle", speaking=False, source=source)

    async def _fallback_speech(self, clean: str) -> Optional[bytes]:
        """Edge first, then offline pyttsx3. Used only when Gemini fails."""
        try:
            return await self._generate_speech(clean)
        except Exception as exc:
            logger.warning("TTS: Edge fallback failed (%s); using offline TTS", exc)
        return await self._generate_offline_speech(clean)

    def _stream_audio_setup(self):
        """Reserve one mixer channel for streamed speech; returns (channel, rate, channels)."""
        rate, _fmt, channels = pygame.mixer.get_init()
        channel = getattr(self, "_stream_channel", None)
        if channel is None:
            from src.utils.audio_lock import AUDIO_DEVICE_LOCK
            with AUDIO_DEVICE_LOCK:
                pygame.mixer.set_reserved(1)
                channel = pygame.mixer.Channel(0)
            self._stream_channel = channel
        return channel, rate, channels

    def _stop_stream_channel(self):
        channel = getattr(self, "_stream_channel", None)
        if channel is None:
            return
        from src.utils.audio_lock import AUDIO_DEVICE_LOCK
        with AUDIO_DEVICE_LOCK:
            with suppress(Exception):
                channel.stop()

    async def _mirror_stream_audio(self, stream, playback: dict, generation: int):
        """Send the finished clip to dashboard clients, like the cached path does."""
        try:
            await stream.wait()
            if not stream.completed or generation != getattr(self, "_speech_generation", 0):
                return
            import base64
            from src.api.server import broadcast_update
            wav = gemini_tts.pcm_to_wav(bytes(stream.pcm))
            audio_b64 = base64.b64encode(wav).decode("utf-8")
            await broadcast_update("tts_audio", {"audio_uri": f"data:audio/wav;base64,{audio_b64}", **playback})
        except Exception as exc:
            logger.debug("Could not mirror streamed TTS audio to the dashboard: %s", exc)

    async def _play_gemini_stream(self, stream, task: dict, source: str):
        """Play PCM chunks as they arrive (jitter buffer, then gapless queueing)."""
        generation = stream.generation
        clean = task.get("fallback_text") or task.get("text") or ""
        self._active_stream = stream

        def interrupted() -> bool:
            return generation != getattr(self, "_speech_generation", 0)

        played = False
        try:
            if not _ensure_mixer():
                logger.error("Pygame not available for streamed playback; draining stream")
                async for _ in stream.chunks():
                    pass
            else:
                from src.utils.audio_lock import AUDIO_DEVICE_LOCK
                from src.utils.websocket_broadcast import broadcast_message
                playback = dict(getattr(self, "_active_playback", {}) or {})
                mirror = asyncio.create_task(self._mirror_stream_audio(stream, playback, generation))
                self._bg_tasks = getattr(self, "_bg_tasks", set())
                self._bg_tasks.add(mirror)
                mirror.add_done_callback(self._bg_tasks.discard)
                channel, rate, channels = self._stream_audio_setup()
                jitter_bytes = int(gemini_tts.PCM_SAMPLE_RATE * gemini_tts.PCM_SAMPLE_WIDTH
                                   * max(0, getattr(self, "gemini_jitter_ms", 200)) / 1000)
                max_join_bytes = int(gemini_tts.PCM_SAMPLE_RATE * gemini_tts.PCM_SAMPLE_WIDTH * 0.4)
                buffered = bytearray()
                started_at = None
                last_progress = 0.0

                async def progress():
                    nonlocal last_progress
                    now = time.perf_counter()
                    if started_at is None or now - last_progress < 0.05:
                        return
                    last_progress = now
                    await broadcast_message("tts_progress", {
                        "speech_id": playback.get("speech_id"),
                        "source": source, "position": now - started_at, "state": "progress",
                    })

                async def emit(pcm: bytes):
                    nonlocal started_at
                    while True:
                        if interrupted():
                            return False
                        with AUDIO_DEVICE_LOCK:
                            # Re-check under the lock: a stop may have landed meanwhile.
                            if interrupted():
                                return False
                            busy = channel.get_busy()
                            if not busy or channel.get_queue() is None:
                                # Chunks that piled up while the slot was busy (e.g. after an
                                # event-loop stall) are joined into one sound, so the mixer
                                # queue stays ahead instead of gapping on tiny sounds.
                                joined = pcm + stream.take_pending(max_join_bytes - len(pcm))
                                sound = pygame.sndarray.make_sound(
                                    np.ascontiguousarray(gemini_tts.pcm_to_mixer_array(joined, rate, channels)))
                                if busy:
                                    channel.queue(sound)
                                else:
                                    channel.play(sound)
                                break
                        await progress()
                        await asyncio.sleep(0.01)
                    if started_at is None:
                        started_at = time.perf_counter()
                        requested_at = getattr(self, "_active_speech_requested_at", None)
                        if requested_at is not None:
                            logger.info("[TIMING] TTS first local playback: %.0f ms | provider=gemini",
                                        (time.perf_counter() - requested_at) * 1000)
                    return True

                try:
                    async for pcm in stream.chunks():
                        if interrupted():
                            break
                        if started_at is None:
                            buffered.extend(pcm)
                            if len(buffered) < jitter_bytes:
                                continue
                            pcm, buffered = bytes(buffered), bytearray()
                        if not await emit(pcm):
                            break
                        played = True
                        await progress()
                    if buffered and not interrupted():
                        played = await emit(bytes(buffered)) or played
                    # Wait for the tail to finish, reporting progress like file playback.
                    while not interrupted() and started_at is not None and channel.get_busy():
                        await progress()
                        await asyncio.sleep(0.02)
                finally:
                    if interrupted():
                        self._stop_stream_channel()
                        stream.cancel()
        finally:
            if getattr(self, "_active_stream", None) is stream:
                self._active_stream = None

        if interrupted():
            return
        if stream.error is not None and not played:
            logger.warning("TTS: Gemini failed (%s); falling back to Edge/offline", stream.error)
            audio = await self._fallback_speech(clean)
            if audio and not interrupted():
                await self._play_audio_data(audio, source=source)
        elif stream.error is not None:
            logger.warning("TTS: Gemini stream ended early (%s); partial speech played", stream.error)
        elif stream.first_audio_ms is not None:
            logger.info("[TIMING] Gemini TTS first audio: %.0f ms", stream.first_audio_ms)

    async def _get_cached_audio(self, text: str, style: str = "") -> Optional[bytes]:
        """Get cached audio with proper error handling: local disk first, then Redis."""
        key = self._cache_key(text, style)
        try:
            local = await asyncio.to_thread(self._disk_cache().get, key)
        except Exception:
            local = None
        if local:
            audio, words = local
            if words:
                self._remember_timings(audio, words)
            logger.debug("TTS: disk cache hit")
            return audio
        try:
            redis = await get_redis_client()
            audio = await redis.get_tts_audio(key)
            if audio:
                key = "tts:words:" + hashlib.sha256(audio).hexdigest()
                raw = await redis.get(key)
                if raw:
                    words = json.loads(raw)
                    if not isinstance(words, list) or any(
                        not isinstance(word, dict)
                        or not isinstance(word.get("text"), str)
                        or not isinstance(word.get("start"), (int, float))
                        or not isinstance(word.get("end"), (int, float))
                        or not math.isfinite(word["start"])
                        or not math.isfinite(word["end"])
                        or not 0 <= word["start"] <= word["end"]
                        for word in words
                    ):
                        raise ValueError("Invalid cached word timings")
                    self._remember_timings(audio, words)
                elif self.provider == "edge" and audio[:4] != b"RIFF":
                    # Old audio has no boundaries. Regenerate once to populate them.
                    return None
                # Keep a local copy so the next play does not need the network.
                with suppress(Exception):
                    await asyncio.to_thread(self._disk_cache().put, key, audio, self._timings_for(audio))
            return audio
        except Exception as e:
            logger.debug(f"Cache read failed (non-critical): {e}")
            return None
    
    async def _cache_audio(self, text: str, audio_data: bytes, style: str = ""):
        """Cache audio in background with error handling: always on disk, then Redis if it answers."""
        key = self._cache_key(text, style)
        words = self._timings_for(audio_data)
        with suppress(Exception):
            await asyncio.to_thread(self._disk_cache().put, key, audio_data, words)
        try:
            redis = await get_redis_client()
            await redis.cache_tts_audio(key, audio_data)
            if words:
                await redis.set("tts:words:" + hashlib.sha256(audio_data).hexdigest(),
                                json.dumps(words), ttl=self.settings.cache.ttl_tts_audio)
            logger.debug(f"TTS: Cached audio for: '{text[:30]}...'")
        except Exception as e:
            logger.debug(f"Cache write failed (non-critical): {e}")
    
    def _disk_cache(self) -> TtsDiskCache:
        if getattr(self, "_tts_disk_cache", None) is None:
            self._tts_disk_cache = TtsDiskCache()
        return self._tts_disk_cache

    async def prewarm(self, lines: list, mood: str = "greeting", limit: int = 3) -> int:
        """Generate and cache lines that will be spoken later, so they play instantly.

        Only Gemini voices are warmed (their clips are the slow ones), at most ``limit`` new clips per call so the
        API quota is spent gently. Returns how many clips were created; stops at the first failure.
        """
        if getattr(self, "provider", "") != "gemini":
            return 0
        from src.speech.expression import expressionize

        made = 0
        for line in lines:
            if made >= limit:
                break
            try:
                clean, tts_body, effective_style, key_style = self._gemini_identity(
                    expressionize(line, mood), None)
                if not clean or await self._get_cached_audio(tts_body, key_style):
                    continue
                client = self._get_gemini_client()
                pcm = (await client.generate_pcm(tts_body, style=effective_style)
                       if effective_style else await client.generate_pcm(tts_body))
                wav = gemini_tts.pcm_to_wav(pcm)
                self._remember_timings(wav, gemini_tts.estimate_word_timings(
                    clean, gemini_tts.pcm_duration_seconds(len(pcm))))
                await self._cache_audio(tts_body, wav, key_style)
                made += 1
                logger.info("TTS: warmed cache for %r", clean[:40])
            except Exception as exc:
                logger.debug("TTS prewarm stopped (non-critical): %s", exc)
                break
        return made

    def _cache_key(self, text: str, style: str = "") -> str:
        if self.provider == "gemini":
            # Style and tagged text change the rendered audio, so both are keyed.
            identity = [self.provider, getattr(self, "gemini_voice", ""),
                        getattr(self, "gemini_model", ""), style]
        elif self.provider == "edge":
            identity = [self.provider, getattr(self, "voice_id", ""), self._edge_rate()]
        elif self.provider == "google":
            identity = [self.provider, getattr(self, "google_voice", ""),
                        getattr(self, "google_pitch", 0), getattr(self, "google_speaking_rate", 1)]
        else:
            identity = [self.provider, getattr(self, "voice_id", ""), getattr(self, "rate", 1)]
        digest = hashlib.sha256(json.dumps([identity, text]).encode("utf-8")).hexdigest()
        return f"tts:v2:{digest}"

    def _edge_rate(self) -> str:
        return edge_rate_string(getattr(self, "rate", 1))

    def _remember_timings(self, audio: bytes, words: list):
        if not hasattr(self, "_word_timings"):
            self._word_timings = OrderedDict()
        key = hashlib.sha256(audio).hexdigest()
        self._word_timings[key] = words
        self._word_timings.move_to_end(key)
        while len(self._word_timings) > 64:
            self._word_timings.popitem(last=False)

    def _timings_for(self, audio: bytes) -> list:
        if not audio:
            return []
        return getattr(self, "_word_timings", {}).get(hashlib.sha256(audio).hexdigest(), [])

    async def _generate_speech(self, text: str) -> bytes:
        """Generate speech audio using edge-tts"""
        try:
            rate_value = self._edge_rate()
            
            communicate = edge_tts.Communicate(
                text=text,
                voice=self.voice_id,
                rate=rate_value,
                boundary="WordBoundary",
            )
            
            audio_data = bytearray()
            words = []
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    audio_data.extend(chunk["data"])
                elif chunk["type"] == "WordBoundary":
                    words.append({"text": chunk["text"], "start": chunk["offset"] / 10_000_000,
                                  "end": (chunk["offset"] + chunk["duration"]) / 10_000_000})
            
            if not audio_data:
                raise ValueError("No audio data generated by Edge TTS")
            
            audio_data = bytes(audio_data)
            self._remember_timings(audio_data, words)
            return audio_data
            
        except Exception as e:
            error_msg = str(e)
            if "getaddrinfo failed" in error_msg or "Cannot connect" in error_msg:
                logger.error(f"Edge TTS network error (check internet connection): {e}")
            elif "No audio was received" in error_msg:
                logger.error(f"Edge TTS returned no audio (voice: {self.voice_id}): {e}")
            else:
                logger.error(f"Edge TTS generation error: {e}")
            raise
    
    async def _generate_google_speech(self, text: str) -> bytes:
        """Generate speech audio using Google Cloud TTS with Chirp 3 HD voices"""
        try:
            from google.cloud import texttospeech
            
            if not self.google_client:
                raise ValueError("Google TTS client not initialized")
            
            synthesis_input = texttospeech.SynthesisInput(text=text)
            
            voice = texttospeech.VoiceSelectionParams(
                name=self.google_voice,
                language_code=self.google_voice[:5]  # Extract language code (e.g., en-US)
            )
            
            audio_config = texttospeech.AudioConfig(
                audio_encoding=texttospeech.AudioEncoding.MP3,
                speaking_rate=self.google_speaking_rate,
                pitch=self.google_pitch
            )
            
            # Run the synchronous API call in a thread to avoid blocking
            response = await asyncio.to_thread(
                lambda: self.google_client.synthesize_speech(
                    input=synthesis_input,
                    voice=voice,
                    audio_config=audio_config
                )
            )
            
            if not response.audio_content:
                raise ValueError("No audio data generated by Google TTS")
            
            logger.debug(f"Google TTS: Generated {len(response.audio_content)} bytes for '{text[:30]}...'")
            return response.audio_content
            
        except Exception as e:
            error_msg = str(e)
            if "permission" in error_msg.lower() or "credentials" in error_msg.lower():
                logger.error(f"Google TTS authentication error: {e}")
            elif "quota" in error_msg.lower():
                logger.error(f"Google TTS quota exceeded: {e}")
            else:
                logger.error(f"Google TTS generation error: {e}")
            raise
    
    async def _generate_offline_speech(self, text: str) -> bytes:
        """
        Generate speech using offline pyttsx3 engine via subprocess
        Using subprocess ensures isolation and prevents blocking the async loop
        """
        try:
            logger.info(f"TTS: Generating offline speech for: '{text[:30]}...'")
            
            import uuid
            output_file = os.path.join(self.temp_dir, f"offline_tts_{uuid.uuid4().hex}.wav")
            script_path = os.path.join(os.path.dirname(__file__), "offline_tts_generator.py")
            if not os.path.exists(script_path):
                 # Fallback path if running from root
                 script_path = os.path.abspath("src/speech/offline_tts_generator.py")
            
            # Windows: Run subprocess in thread
            def run_subprocess():
                result = subprocess.run(
                    [sys.executable, script_path, text, output_file],
                    capture_output=True,
                    text=False,
                    timeout=30
                )
                return result
            
            result = await asyncio.to_thread(run_subprocess)
            
            if result.stdout:
                logger.debug(f"Offline TTS stdout: {result.stdout.decode()}")
            
            if result.returncode != 0:
                error_msg = result.stderr.decode() if result.stderr else "Unknown error"
                logger.error(f"Offline TTS subprocess failed with code {result.returncode}: {error_msg}")
                return None
            
            if result.stderr:
                logger.debug(f"Offline TTS stderr: {result.stderr.decode()}")
            
            if os.path.exists(output_file):
                with open(output_file, "rb") as f:
                    audio_data = f.read()
                
                try:
                    os.remove(output_file)
                except:
                    pass
                    
                return audio_data
            else:
                logger.error("Offline TTS output file not found")
                return None
                
        except Exception as e:
            logger.error(f"Offline TTS wrapper failed: {e}", exc_info=True)
            return None
    
    async def _play_audio_data(self, audio_data: bytes, source: str = "local"):
        """Play audio data using pygame and broadcast to web clients"""
        playback_generation = getattr(self, "_speech_generation", 0)
        
        # Broadcast audio to all connected web clients via WebSocket
        try:
            from src.api.server import broadcast_update
            import base64
            
            audio_b64 = base64.b64encode(audio_data).decode('utf-8')
            
            is_wav = audio_data[:4] == b'RIFF'
            mime_type = "audio/wav" if is_wav else "audio/mpeg"
            
            data_uri = f"data:{mime_type};base64,{audio_b64}"
            
            await broadcast_update("tts_audio", {
                "audio_uri": data_uri,
                **getattr(self, "_active_playback", {}),
            })
            logger.info("Broadcasted TTS audio to web clients")
        except Exception as e:
            logger.error(f"Failed to broadcast TTS audio: {e}")

        if playback_generation != getattr(self, "_speech_generation", 0):
            return

        if source == "web":
            logger.info("TTS: Skipping local playback because request originated from web dashboard")
            return

        if not _ensure_mixer():
            logger.error("Pygame not available for local audio playback")
            return

        temp_file = None
        loaded = False
        try:
            import uuid
            
            # Detect file format by checking header bytes
            # MP3 files start with 'ID3' or 0xFF 0xFB (MPEG sync)
            is_wav = audio_data[:4] == b'RIFF'
            extension = '.wav' if is_wav else '.mp3'
            
            temp_file = os.path.join(self.temp_dir, f"tts_{uuid.uuid4().hex}{extension}")
            
            with open(temp_file, 'wb') as f:
                f.write(audio_data)
            
            from src.utils.audio_lock import AUDIO_DEVICE_LOCK
            with AUDIO_DEVICE_LOCK:
                if playback_generation != getattr(self, "_speech_generation", 0):
                    return
                pygame.mixer.music.load(temp_file)
                loaded = True
                pygame.mixer.music.play()
            requested_at = getattr(self, "_active_speech_requested_at", None)
            if requested_at is not None:
                logger.info("[TIMING] TTS first local playback: %.0f ms | provider=%s",
                            (time.perf_counter() - requested_at) * 1000, self.provider)
            
            from src.utils.websocket_broadcast import broadcast_message
            while pygame.mixer.music.get_busy():
                await broadcast_message("tts_progress", {
                    "speech_id": getattr(self, "_active_playback", {}).get("speech_id"),
                    "source": source,
                    "position": max(0, pygame.mixer.music.get_pos()) / 1000,
                    "state": "progress",
                })
                await asyncio.sleep(0.05)
            
        except Exception as e:
            logger.error(f"TTS playback error: {e}")
        finally:
            # Windows keeps a loaded music file open until it is unloaded.
            if loaded:
                with suppress(Exception):
                    from src.utils.audio_lock import AUDIO_DEVICE_LOCK
                    with AUDIO_DEVICE_LOCK:
                        pygame.mixer.music.stop()
                        pygame.mixer.music.unload()
            if temp_file:
                with suppress(OSError):
                    os.remove(temp_file)
    
    async def play_sound(self, sound_name: str):
        """Play a sound effect"""
        try:
            sound_path = resource_path("sounds", f"{sound_name}.mp3")
            if not sound_path.exists():
                sound_path = resource_path("sounds", f"{sound_name}.MP3")
            
            if sound_path.exists():
                await self.audio_queue.put({
                    "type": "sound",
                    "path": str(sound_path)
                })
                logger.debug(f"TTS: Queued sound: {sound_name}")
            else:
                logger.warning(f"TTS: Sound not found: {sound_name}")
                
        except Exception as e:
            logger.error(f"TTS: Error queuing sound: {e}")

    async def play_sound_now(self, sound_name: str) -> bool:
        """Play a sound effect immediately and wait for it to finish."""
        if not _ensure_mixer():
            return False
        try:
            # Small guard: give any concurrent stop() a moment to settle
            await asyncio.sleep(0.02)

            preloaded = self._preloaded_sounds.get(sound_name.lower())
            if preloaded:
                logger.debug(f"TTS: Playing pre-loaded sound: {sound_name}")
                from src.utils.audio_lock import AUDIO_DEVICE_LOCK
                with AUDIO_DEVICE_LOCK:
                    channel = (
                        preloaded.play(maxtime=200, fade_ms=10)
                        if sound_name.lower() == "activation" else (
                            preloaded.play(maxtime=300, fade_ms=10)
                            if sound_name.lower() in {"mmm1", "mmm2"} else preloaded.play()
                        )
                    )
                if channel:
                    while channel.get_busy():
                        await asyncio.sleep(0.05)
                    return True
                return False

            # Fallback to disk loading for non-preloaded sounds
            if sound_name.lower() == "activation":
                # Never fall back to the voice-like activation MP3.
                return False
            sound_path = resource_path("sounds", f"{sound_name}.mp3")
            if not sound_path.exists():
                sound_path = resource_path("sounds", f"{sound_name}.MP3")

            if sound_path.exists():
                logger.debug(f"TTS: Playing sound now (from disk): {sound_name}")
                return await self._play_sound_file(str(sound_path))
            else:
                logger.warning(f"TTS: Sound not found: {sound_name}")
                return False
        except Exception as e:
            logger.error(f"TTS: Error playing sound immediately: {e}")
            return False

    async def _play_sound_file(self, sound_path: str) -> bool:
        """Internal method to play sound file and wait"""
        if not _ensure_mixer():
            return False
            
        try:
            stem = os.path.splitext(os.path.basename(sound_path))[0].lower()
            sound = self._preloaded_sounds.get(stem)

            if not sound:
                if stem == "activation":
                    return False
                sound = pygame.mixer.Sound(sound_path)
                sound.set_volume(0.6)
            
            from src.utils.audio_lock import AUDIO_DEVICE_LOCK
            with AUDIO_DEVICE_LOCK:
                channel = (
                    sound.play(maxtime=200, fade_ms=10)
                    if stem == "activation" else (
                        sound.play(maxtime=300, fade_ms=10)
                        if stem in {"mmm1", "mmm2"} else sound.play()
                    )
                )
            
            if channel:
                while channel.get_busy():
                    await asyncio.sleep(0.05)
                return True
            return False
        except Exception as e:
            logger.error(f"Error playing sound file: {e}")
            return False
            
    def stop(self):
        """Stop current playback and clear the queue (Barge-in / Interruption)"""
        logger.info("TTS: Stop requested (Barge-in)")
        self.stop_playback_now()
        from src.speech.playback_events import cancel_playback
        cancel_playback(getattr(self, "_active_playback", {}).get("speech_id", ""))

        if _ensure_mixer():
            from src.utils.audio_lock import AUDIO_DEVICE_LOCK
            with AUDIO_DEVICE_LOCK:
                try:
                    pygame.mixer.music.stop()
                except Exception as e:
                    logger.debug(f"TTS: Error stopping music: {e}")

        self._stop_stream_channel()
        while not self.audio_queue.empty():
            try:
                dropped = self.audio_queue.get_nowait()
                if isinstance(dropped, dict) and dropped.get("stream") is not None:
                    dropped["stream"].cancel()
                self.audio_queue.task_done()
            except asyncio.QueueEmpty:
                break

    def stop_playback_now(self):
        """Thread-friendly immediate audio stop for global hotkey callbacks."""
        # Invalidate requests still awaiting Redis or synthesis as well as
        # stopping audio already playing. Late replies must not reappear.
        self._speech_generation = getattr(self, "_speech_generation", 0) + 1
        from src.speech.playback_events import cancel_playback
        cancel_playback(getattr(self, "_active_playback", {}).get("speech_id", ""))
        # Abort the in-flight Gemini request so playback ends and is_processing resets.
        active_stream = getattr(self, "_active_stream", None)
        if active_stream is not None:
            active_stream.cancel_threadsafe()
        if not _ensure_mixer():
            return

        self._stop_stream_channel()
        from src.utils.audio_lock import AUDIO_DEVICE_LOCK
        with AUDIO_DEVICE_LOCK:
            try:
                pygame.mixer.music.stop()
            except Exception as e:
                logger.debug(f"TTS: Error stopping music immediately: {e}")
    
    async def wait_until_done(self, timeout: float = 10.0):
        """Wait for all queued audio to finish playing"""
        loop = asyncio.get_running_loop()
        start = loop.time()
        while True:
            # Check if queue is empty and not processing
            if self.audio_queue.empty() and not self.is_processing:
                return True
            
            if loop.time() - start > timeout:
                logger.warning(f"TTS wait timed out after {timeout}s")
                return False
            
            await asyncio.sleep(0.1)


_tts_engine: Optional[TTSEngine] = None


def get_tts_engine() -> TTSEngine:
    """Get or create global TTS engine"""
    global _tts_engine
    if _tts_engine is None:
        _tts_engine = TTSEngine()
    return _tts_engine


def reset_tts_engine() -> None:
    global _tts_engine
    _tts_engine = None
