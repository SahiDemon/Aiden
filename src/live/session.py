"""One Gemini Live conversation: browser audio in/out, tools, limits, cost."""
from __future__ import annotations

import asyncio
import time
from typing import Any, AsyncContextManager, Awaitable, Callable, Dict, List, Optional

from src.live.budget import DailyBudget, UsageMeter
from src.live.prompt import LIVE_SYSTEM_INSTRUCTION
from src.live.tools import ToolBridge, build_tool_config
from src.utils.logger import get_logger

logger = get_logger(__name__)

SendJson = Callable[[Dict[str, Any]], Awaitable[None]]
SendBytes = Callable[[bytes], Awaitable[None]]
ConnectFn = Callable[[str, Any], AsyncContextManager[Any]]

KNOWN_MODELS = ("gemini-3.8-live", "gemini-3.8-live-extended-thinking", "gemini-3.1-flash-live-preview")
MAX_RECONNECTS = 3


class _BrowserGone(Exception):
    """The browser socket failed; this is not a Gemini failure and must not trigger reconnects."""


def supports_async_tools(model: str) -> bool:
    return "3.1" not in model


def build_config(model: str, voice: str, resumption_handle: Optional[str] = None) -> Any:
    """LiveConnectConfig for the Live API (kept in one place; field names may evolve)."""
    from google.genai import types

    return types.LiveConnectConfig(
        response_modalities=["AUDIO"],
        system_instruction=LIVE_SYSTEM_INSTRUCTION,
        speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice))
        ),
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        tools=build_tool_config(supports_async_tools(model)),
        context_window_compression=types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
        session_resumption=types.SessionResumptionConfig(handle=resumption_handle),
        realtime_input_config=types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(
                start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_HIGH,
                end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_LOW,
                silence_duration_ms=650,
            )
        ),
    )


def default_connect_factory(api_key: str) -> ConnectFn:
    from google import genai

    client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})

    def connect(model: str, config: Any) -> AsyncContextManager[Any]:
        return client.aio.live.connect(model=model, config=config)

    return connect


class LiveSession:
    def __init__(
        self,
        live_settings: Any,
        send_json: SendJson,
        send_bytes: SendBytes,
        connect: ConnectFn,
        budget: Optional[DailyBudget] = None,
        bridge: Optional[ToolBridge] = None,
        config_builder: Callable[..., Any] = build_config,
    ) -> None:
        self.settings = live_settings
        self._send_json = send_json
        self._send_bytes = send_bytes
        self._connect = connect
        self._config_builder = config_builder
        self.meter = UsageMeter(live_settings, budget)
        self.bridge = bridge or ToolBridge(self._safe_json)
        self.model = live_settings.model
        self.voice = live_settings.voice
        self.state = "idle"
        self.ended_reason: Optional[str] = None
        self._gemini: Any = None
        self._handle: Optional[str] = None
        self._task: Optional[asyncio.Task] = None
        self._watchdog: Optional[asyncio.Task] = None
        self._tool_tasks: Dict[str, asyncio.Task] = {}
        self._stopping = False
        self._audio_frames_in = 0
        self._audio_bytes_in = 0
        self._started_at = 0.0
        self._last_activity = 0.0
        self._warned_time = False
        self._warned_budget = False
        self._assistant_text = ""

    # -- plumbing ----------------------------------------------------------------
    async def _safe_json(self, payload: Dict[str, Any]) -> None:
        try:
            await self._send_json(payload)
        except Exception:
            pass

    async def _set_state(self, state: str) -> None:
        if state != self.state:
            self.state = state
            await self._safe_json({"type": "state", "state": state})

    def _touch(self) -> None:
        self._last_activity = time.monotonic()

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self._started_at if self._started_at else 0.0

    # -- lifecycle -----------------------------------------------------------------
    async def start(self, model: Optional[str] = None, voice: Optional[str] = None) -> None:
        if self._task:
            raise RuntimeError("Live session already started")
        if model:
            self.model = model
        if voice:
            self.voice = voice
        self._started_at = self._last_activity = time.monotonic()
        await self._set_state("connecting")
        self._task = asyncio.create_task(self._run(), name="live-session")
        self._watchdog = asyncio.create_task(self._watch(), name="live-watchdog")

    async def wait(self) -> None:
        if self._task:
            await asyncio.shield(self._task)

    async def stop(self, reason: str = "user") -> None:
        if self._stopping and self._task and self._task.done():
            return
        self._stopping = True
        self.ended_reason = self.ended_reason or reason
        for task in list(self._tool_tasks.values()):
            task.cancel()
        if self._watchdog:
            self._watchdog.cancel()
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass

    async def _finish(self) -> None:
        logger.info("Live session ended: reason=%s elapsed=%.1fs mic_frames=%d mic_bytes=%d",
                    self.ended_reason or "ended", self.elapsed, self._audio_frames_in, self._audio_bytes_in)
        if self._audio_frames_in == 0:
            logger.warning("Live: the browser never sent any microphone audio during this session")
        await self._set_state("ended")
        await self._safe_json({"type": "ended", "reason": self.ended_reason or "ended", "usage": self.meter.snapshot(),
                               "elapsed": round(self.elapsed, 1)})

    # -- browser -> gemini -----------------------------------------------------------
    async def feed_audio(self, pcm16_16k: bytes) -> None:
        if pcm16_16k:
            if self._audio_frames_in == 0:
                logger.info("Live: first microphone audio frame received from the browser (%d bytes)", len(pcm16_16k))
            self._audio_frames_in += 1
            self._audio_bytes_in += len(pcm16_16k)
        session = self._gemini
        if session is None or not pcm16_16k:
            return
        from google.genai import types

        try:
            await session.send_realtime_input(audio=types.Blob(data=pcm16_16k, mime_type="audio/pcm;rate=16000"))
        except Exception as exc:
            logger.debug("Live audio send failed: %s", exc)

    async def audio_end(self) -> None:
        session = self._gemini
        if session is not None:
            try:
                await session.send_realtime_input(audio_stream_end=True)
            except Exception:
                pass

    async def send_text(self, text: str) -> None:
        session = self._gemini
        text = (text or "").strip()
        if session is None or not text:
            return
        self.bridge.add_user_text(text)
        self.bridge.end_user_turn()
        self._touch()
        try:
            await session.send_realtime_input(text=text)
        except Exception as exc:
            logger.debug("Live text send failed: %s", exc)

    async def confirm(self, request_id: str, approved: bool) -> None:
        outcome = await self.bridge.resolve_confirmation(request_id, approved)
        if outcome is None:
            return
        await self._safe_json({"type": "confirm_result", "id": request_id, **{k: outcome[k] for k in ("approved", "summary")}})
        session = self._gemini
        if session is None:
            return
        if outcome["approved"]:
            ok = outcome["result"].get("success")
            note = f"(App note, not the user speaking: the user pressed Confirm and '{outcome['summary']}' was {'done' if ok else 'attempted but failed'}. Tell them briefly.)"
        else:
            note = f"(App note, not the user speaking: the user cancelled '{outcome['summary']}'. Acknowledge briefly; do not do it.)"
        try:
            await session.send_realtime_input(text=note)
        except Exception as exc:
            logger.debug("Live confirm note failed: %s", exc)

    # -- main loop -----------------------------------------------------------------------
    async def _run(self) -> None:
        failures = 0
        try:
            while not self._stopping:
                try:
                    config = self._config_builder(self.model, self.voice, self._handle)
                    async with self._connect(self.model, config) as gemini:
                        self._gemini = gemini
                        failures = 0
                        await self._set_state("listening")
                        await self._safe_json({"type": "ready", "model": self.model, "voice": self.voice,
                                               "max_seconds": self.settings.max_session_minutes * 60})
                        reason = await self._receive(gemini)
                    self._gemini = None
                    if reason == "closed" and self._stopping:
                        break
                    if reason in ("go_away", "closed"):
                        await self._set_state("reconnecting")
                        failures += 1 if reason == "closed" else 0
                        if failures > MAX_RECONNECTS:
                            self.ended_reason = self.ended_reason or "connection_lost"
                            break
                        continue
                except asyncio.CancelledError:
                    raise
                except _BrowserGone:
                    self._gemini = None
                    self.ended_reason = self.ended_reason or "disconnected"
                    break
                except Exception as exc:
                    self._gemini = None
                    failures += 1
                    logger.warning("Live connection error (%d): %s", failures, exc)
                    if failures > MAX_RECONNECTS or self._stopping:
                        self.ended_reason = self.ended_reason or "error"
                        await self._safe_json({"type": "error", "message": _friendly_error(exc)})
                        break
                    await self._set_state("reconnecting")
                    await asyncio.sleep(min(2 ** failures * 0.4, 4))
        except asyncio.CancelledError:
            pass
        finally:
            self._gemini = None
            self.ended_reason = self.ended_reason or "ended"
            for task in list(self._tool_tasks.values()):
                task.cancel()
            if self._watchdog:
                self._watchdog.cancel()
            await self._finish()

    async def _receive(self, gemini: Any) -> str:
        """Process messages until the connection ends. Returns go_away | closed."""
        while not self._stopping:
            seen = 0
            async for message in gemini.receive():
                seen += 1
                if await self._on_message(message) == "go_away":
                    return "go_away"
            if seen == 0:
                return "closed"
        return "closed"

    async def _on_message(self, m: Any) -> Optional[str]:
        usage = getattr(m, "usage_metadata", None)
        if usage:
            self.meter.add(usage)
            await self._safe_json({"type": "usage", **self.meter.snapshot()})
        update = getattr(m, "session_resumption_update", None)
        if update and getattr(update, "new_handle", None):
            self._handle = update.new_handle
        if getattr(m, "go_away", None):
            return "go_away"

        cancellation = getattr(m, "tool_call_cancellation", None)
        if cancellation:
            for call_id in getattr(cancellation, "ids", None) or []:
                task = self._tool_tasks.pop(call_id, None)
                if task:
                    task.cancel()
                await self._safe_json({"type": "tool", "id": call_id, "status": "cancelled"})

        tool_call = getattr(m, "tool_call", None)
        if tool_call:
            self._touch()
            self.bridge.end_user_turn()
            await self._set_state("thinking")
            for fc in getattr(tool_call, "function_calls", None) or []:
                self._tool_tasks[fc.id] = asyncio.create_task(self._run_tool(fc))

        content = getattr(m, "server_content", None)
        if content:
            await self._on_content(content)
        return None

    async def _on_content(self, content: Any) -> None:
        if getattr(content, "interrupted", None):
            self._assistant_text = ""
            await self._safe_json({"type": "interrupted"})
            await self._set_state("listening")

        in_tx = getattr(content, "input_transcription", None)
        if in_tx and getattr(in_tx, "text", None):
            self._touch()
            self.bridge.add_user_text(in_tx.text)
            await self._safe_json({"type": "transcript", "role": "user", "text": in_tx.text})

        turn = getattr(content, "model_turn", None)
        for part in (getattr(turn, "parts", None) or []) if turn else []:
            inline = getattr(part, "inline_data", None)
            if inline and getattr(inline, "data", None):
                self._touch()
                self.bridge.end_user_turn()
                await self._set_state("speaking")
                try:
                    await self._send_bytes(inline.data)
                except Exception as exc:
                    raise _BrowserGone() from exc

        out_tx = getattr(content, "output_transcription", None)
        if out_tx and getattr(out_tx, "text", None):
            self._touch()
            self.bridge.end_user_turn()
            self._assistant_text += out_tx.text
            await self._safe_json({"type": "transcript", "role": "assistant", "text": out_tx.text})

        if getattr(content, "turn_complete", None):
            self._assistant_text = ""
            await self._safe_json({"type": "turn_complete"})
            await self._set_state("listening")

    async def _run_tool(self, fc: Any) -> None:
        from google.genai import types

        try:
            result = await self.bridge.handle(fc.id, fc.name, dict(fc.args or {}))
            failed = not result.get("success")
            scheduling = "INTERRUPT" if failed or result.get("needs_confirmation") else "WHEN_IDLE"
            payload = dict(result)
            if supports_async_tools(self.model):
                payload["scheduling"] = scheduling
            session = self._gemini
            if session is not None:
                await session.send_tool_response(
                    function_responses=[types.FunctionResponse(id=fc.id, name=fc.name, response=payload)]
                )
            self._touch()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error("Live tool response failed: %s", exc, exc_info=True)
        finally:
            self._tool_tasks.pop(fc.id, None)

    # -- limits --------------------------------------------------------------------------------
    async def _watch(self) -> None:
        try:
            while not self._stopping:
                await asyncio.sleep(1.0)
                max_s = self.settings.max_session_minutes * 60
                if self.elapsed >= max_s:
                    await self._end("time_limit")
                    return
                if self.elapsed >= max_s * 0.8 and not self._warned_time:
                    self._warned_time = True
                    await self._safe_json({"type": "warning", "code": "time", "message": "Live will end soon (time limit)."})
                if time.monotonic() - self._last_activity >= self.settings.idle_timeout_seconds:
                    await self._end("idle")
                    return
                budget = self.meter.budget
                if budget:
                    if budget.remaining() <= 0:
                        await self._end("budget")
                        return
                    if budget.spent() >= budget.limit_usd * 0.8 and not self._warned_budget:
                        self._warned_budget = True
                        await self._safe_json({"type": "warning", "code": "budget", "message": "Close to today's Live budget."})
        except asyncio.CancelledError:
            pass

    async def _end(self, reason: str) -> None:
        self.ended_reason = reason
        self._stopping = True
        for task in list(self._tool_tasks.values()):
            task.cancel()
        if self._task and not self._task.done():
            self._task.cancel()


def _friendly_error(exc: Exception) -> str:
    text = str(exc)
    low = text.lower()
    if "api key" in low or "permission" in low or "401" in low or "403" in low:
        return "Gemini rejected the API key for Live."
    if "quota" in low or "429" in low or "resource" in low:
        return "Gemini Live quota reached. Try again later."
    if "not found" in low or "404" in low:
        return "That Live model isn't available on this key."
    return "Couldn't reach Gemini Live."
