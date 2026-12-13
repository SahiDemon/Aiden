"""
Main Aiden Assistant Orchestrator
Coordinates all components for intelligent voice interaction
"""
import asyncio
import json
import re
import time
from typing import Optional, List, Dict, Any, Tuple

from src.ai.groq_client import get_groq_client
from src.ai.gemini_client import get_gemini_client
from src.ai.ollama_client import get_ollama_client
from src.core.context_manager import get_context_manager
from src.execution.command_executor import get_command_executor
from src.execution.activity_log import current_request
from src.execution.command_order import plan_interrupted
from src.utils.command_capabilities import plan_action_errors
from src.speech.expression import (
    ensure_expression, expressionize, parse_tone, startup_greeting, strip_expression,
)
from src.speech.stt import get_stt_engine
from src.speech.tts import get_tts_engine
from src.speech.wake_detection import WakeDetection
from src.utils.config import get_settings
from src.utils.logger import get_logger

logger = get_logger(__name__)


from src.core import live_state
from src.core.assistant_helpers import (
    _normalize_intent_text,
    _repair_contextual_media_request,
    _repair_youtube_search_request,
    _keep_spotify_correction_as_one_action,
    _SYSTEM_ACTION_TERMS,
    _AIDEN_EXIT_TERMS,
    _AIDEN_RESTART_TERMS,
    is_explicit_system_action_requested,
    remove_unrequested_system_commands,
    infer_delayed_close_command,
    _keep_delayed_close_as_one_action,
    _delayed_close_reply,
    _is_jellyfin_provider_name,
    _has_explicit_jellyfin_provider,
    _is_capability_refusal,
    _needs_action_repair,
    missing_requested_actions,
    _has_jellyfin_play_command,
    _validated_ai_commands,
    incomplete_command_question,
    extract_jellyfin_movie_request,
    should_retry_listen_after_idle,
    infer_simple_fan_command,
    build_fan_spoken_response,
    RESULT_DEPENDENT_ACTIONS,
    SPEAK_THEN_ACT_SYSTEM_ACTIONS,
    SPEAK_THEN_ACT_TYPES,
    command_is_result_dependent,
    plan_needs_result_after_ack,
    command_must_finish_speech_first,
    plan_can_speak_first,
    mood_for_reply,
)  # noqa: F401  (re-exported)


_LAUNCH_REQUEST_RE = re.compile(
    r"^(?:(?:hey\s+aiden|aiden)[,\s]+)?(?:please\s+)?(?:open|launch|start|play|run)\s+(?:up\s+)?(?:the\s+)?(.+?)[\s.!?]*$",
    re.IGNORECASE,
)
_GOOGLE_SEARCH_CMD_RE = re.compile(r"google\.com/search", re.IGNORECASE)


def _is_launch_request(user_text: str) -> bool:
    """True for "open/launch/start/play/run <name>" with no web or media hint."""
    m = _LAUNCH_REQUEST_RE.match((user_text or "").strip())
    if not m:
        return False
    target = m.group(1).lower()
    if re.search(r"\b(on|in)\s+(youtube|spotify|jellyfin|netflix)\b|\.(com|org|net|io)\b|https?://", target):
        return False
    return True


_WEB_OPEN_CMD_RE = re.compile(r"""^\s*start\s+""\s+"?https?://""", re.IGNORECASE)


def _is_web_open_only(ai_response: Optional[Dict[str, Any]]) -> bool:
    """True when the plan is nothing but one shell command that opens a web page."""
    commands = (ai_response or {}).get("commands") or []
    if len(commands) != 1:
        return False
    cmd = commands[0] or {}
    if cmd.get("type") != "shell_command":
        return False
    return bool(_WEB_OPEN_CMD_RE.match(str((cmd.get("params") or {}).get("command", ""))))


def _launch_request_target(user_text: str) -> str:
    """The app name in an "open <name>" request, or ''."""
    m = _LAUNCH_REQUEST_RE.match((user_text or "").strip())
    return m.group(1).strip() if m else ""


_OPEN_VERB_RE = re.compile(r"\b(?:open|launch|start|run)\b", re.IGNORECASE)
_PLAY_VERB_RE = re.compile(r"\bplay(?:ing)?\b", re.IGNORECASE)


def _repair_open_media_player(user_text: str, ai_response: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """"Open Jellyfin" means open the app. A bare play command (no title) for it is turned into a launch."""
    text = user_text or ""
    if not ai_response or not _OPEN_VERB_RE.search(text) or _PLAY_VERB_RE.search(text):
        return ai_response
    commands = list(ai_response.get("commands") or [])
    changed = False
    for index, cmd in enumerate(commands):
        params = (cmd or {}).get("params") or {}
        if (
            (cmd or {}).get("type") == "media_control"
            and str(params.get("action", "")).lower() in {"play", "resume", "play_pause"}
            and not str(params.get("query") or "").strip()
            and str(params.get("target", "")).lower() in {"jellyfin", "spotify"}
        ):
            commands[index] = {"type": "launch_app", "params": {"name": str(params["target"]).lower()}}
            changed = True
    if not changed:
        return ai_response
    return {**ai_response, "commands": commands}


def _is_google_search_only(ai_response: Optional[Dict[str, Any]]) -> bool:
    """True when the plan is nothing but one Google search shell command."""
    commands = (ai_response or {}).get("commands") or []
    if len(commands) != 1:
        return False
    cmd = commands[0] or {}
    if cmd.get("type") != "shell_command":
        return False
    return bool(_GOOGLE_SEARCH_CMD_RE.search(str((cmd.get("params") or {}).get("command", ""))))


class AidenAssistant:
    """
    Main assistant orchestrator
    Handles the complete interaction flow from speech to execution
    """
    
    def __init__(self):
        self.settings = get_settings()
        self.user_name = self.settings.app.user_name
        
        # Core components (non-async)
        self.context_manager = get_context_manager()
        self.executor = get_command_executor()
        self.stt = get_stt_engine()
        self.tts = get_tts_engine()
        
        # Async components (initialized lazily)
        self.llm_client = None
        
        self.is_processing = False
        self._speak_tasks = set()
        self._current_request_task = None
        self._plan_tasks: set = set()
        self._is_listening = False

        # Fired timers say what they do through this assistant, so they wait for the user.
        from src.execution.timer_scheduler import register_announcer
        register_announcer(self._announce_scheduled)

        logger.info(f"Aiden Assistant initialized with {self.settings.app.llm_provider.upper()} LLM")

    async def _play_wake_acknowledgement(self) -> None:
        """Play the short voice wake acknowledgement before the mic-open cue."""
        try:
            import random

            sound_name = random.choice(("mmm1", "mmm2"))
            await self.tts.play_sound_now(sound_name)
        except Exception as exc:
            logger.debug("Could not play wake acknowledgement: %s", exc)

    async def _play_sound_reliably(self, sound_name: str) -> bool:
        """Play a cue with one retry and an audible Windows fallback."""
        for attempt in range(2):
            try:
                result = await self.tts.play_sound_now(sound_name)
                # Older/mocked engines returned None after successful playback.
                if result is not False:
                    return True
            except Exception as exc:
                logger.debug(
                    "Wake cue '%s' attempt %d failed: %s",
                    sound_name,
                    attempt + 1,
                    exc,
                )
            if attempt == 0:
                await asyncio.sleep(0.04)

        if sound_name == "activation":
            try:
                import winsound

                await asyncio.to_thread(winsound.MessageBeep, winsound.MB_OK)
                logger.warning("Activation sound failed; used Windows fallback cue")
                return True
            except Exception as exc:
                logger.warning("All activation cue paths failed: %s", exc)
        return False

    async def _play_activation_ready_cue(self, from_hotkey: bool) -> None:
        """Play the cue while capture is already recording.

        Spoken acknowledgements would be captured as speech and could end the
        recording before the user starts. Use the same short cue for both paths.
        """
        started_at = getattr(self, "_activation_started_at", None)
        if started_at is not None:
            import time
            logger.info("[TIMING] Activation to ready cue: %.0f ms", (time.monotonic() - started_at) * 1000)
        await self._play_sound_reliably("activation")

    async def _play_continuous_command_confirmation(self) -> None:
        """Confirm a command that was already captured with the wake phrase."""
        await self._play_sound_reliably("activation")

    @staticmethod
    def _should_use_buffered_command(
        from_hotkey: bool,
        wake_detection: Optional[WakeDetection],
    ) -> bool:
        return bool(
            not from_hotkey
            and wake_detection is not None
            and wake_detection.has_command_audio
        )

    async def _maybe_apply_vague_close_heuristic(
        self,
        user_text: str,
        needs_context: List[str],
        ai_response: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        If the user asked to close a vague 'game' or 'music player' and the LLM only asked a question,
        pick a kill target from the running-process table (singleton) or list concrete candidates.
        """
        if not ai_response or "running_processes" not in (needs_context or []):
            return ai_response
        if ai_response.get("commands"):
            return ai_response

        ut = (user_text or "").lower()
        wants_game = bool(
            re.search(
                r"\b(close|kill|end|quit|stop|force\s*quit)\s+(my|the|this)?\s*game\b",
                ut,
            )
        ) or ("close" in ut and "my game" in ut)
        wants_music = bool(
            re.search(
                r"\b(close|kill|end|quit|stop)\s+.*\b(music\s*player|my\s+music|app\s+playing\s+music|the\s+music\s+app)\b",
                ut,
            )
        ) or ("close" in ut and "playing music" in ut)

        if not wants_game and not wants_music:
            return ai_response

        from src.utils.system_context import get_system_context

        lines = (await get_system_context().get_ai_context()).get("running_processes") or []

        def parse_pid_rows(tag: str) -> List[Tuple[str, int, str]]:
            rows: List[Tuple[str, int, str]] = []
            for line in lines:
                if tag not in line:
                    continue
                m = re.match(r"^(.+?)\s+\(PID:\s*(\d+)\)", line.strip())
                if m:
                    rows.append((m.group(1).strip(), int(m.group(2)), line))
            return rows

        path_markers = (
            "steamapps",
            "epic games",
            "riot games",
            "ubisoft",
            "ea games",
            "electronic arts",
            "battle.net",
            "gog ",
            "xboxgames",
            "rockstar games",
        )

        def parse_rows_from_path_hints() -> List[Tuple[str, int, str]]:
            rows: List[Tuple[str, int, str]] = []
            for line in lines:
                low = line.lower()
                if not any(m in low for m in path_markers):
                    continue
                m = re.match(r"^(.+?)\s+\(PID:\s*(\d+)\)", line.strip())
                if m:
                    rows.append((m.group(1).strip(), int(m.group(2)), line))
            return rows

        candidates: List[Tuple[str, int, str]] = []
        if wants_game:
            candidates = parse_pid_rows("[game]")
            if not candidates:
                candidates = parse_rows_from_path_hints()
        elif wants_music:
            candidates = parse_pid_rows("[media/music]")

        # #region agent log
        try:
            with open("debug-a7b452.log", "a", encoding="utf-8") as _df:
                _df.write(
                    json.dumps(
                        {
                            "sessionId": "a7b452",
                            "timestamp": int(time.time() * 1000),
                            "location": "assistant.py:_maybe_apply_vague_close_heuristic",
                            "message": "vague_close_heuristic",
                            "hypothesisId": "H5",
                            "data": {
                                "wants_game": wants_game,
                                "wants_music": wants_music,
                                "candidate_count": len(candidates),
                                "llm_had_commands": bool(ai_response.get("commands")),
                            },
                        }
                    )
                    + "\n"
                )
        except Exception:
            pass
        # #endregion

        if len(candidates) == 1:
            name, pid, _ = candidates[0]
            out = dict(ai_response)
            out["commands"] = [{"type": "kill_process", "params": {"name": f"{name} (PID: {pid})"}}]
            out["response"] = f"Closing {name}."
            out["expecting_followup"] = False
            out["intent"] = "command"
            logger.info(f"Vague close heuristic: killing singleton {name} (PID {pid})")
            return out

        if len(candidates) > 1:
            kind = "games" if wants_game else "music apps"
            names = [c[0] for c in candidates[:6]]
            out = dict(ai_response)
            out["commands"] = []
            out["response"] = f"I see several {kind} running: {', '.join(names)}. Which one should I close?"
            out["expecting_followup"] = True
            out["intent"] = "command"
            logger.info("Vague close heuristic: listed multiple candidates for user choice")
            return out

        return ai_response

    def _maybe_apply_simple_fan_heuristic(
        self,
        user_text: str,
        ai_response: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        Recover a simple fan power request when the LLM fails to emit a
        `fan_control` command for an obvious, short command.
        """
        if not ai_response:
            return ai_response

        commands = ai_response.get("commands") or []
        if commands:
            return ai_response

        fan_response = infer_simple_fan_command(user_text)
        if fan_response is None:
            return ai_response

        logger.info("Applied simple fan heuristic for request: %s", user_text)
        return fan_response

    async def _ensure_llm_client(self):
        """Lazy initialize LLM client based on provider setting"""
        if self.llm_client is None:
            if self.settings.app.llm_provider == "gemini":
                logger.info("Initializing Google Gemini client...")
                self.llm_client = await get_gemini_client()
            elif self.settings.app.llm_provider == "groq":
                logger.info("Initializing Groq client...")
                self.llm_client = await get_groq_client()
            else:
                logger.info("Initializing Ollama client...")
                self.llm_client = await get_ollama_client()
        return self.llm_client
    
    async def _auto_listen_for_followup(self):
        """
        Automatically listen for follow-up response without wake word
        Called when AI expects a follow-up (e.g., after asking a question)
        """
        try:
            import asyncio
            
            # Wait for TTS to finish speaking before listening
            logger.debug("Waiting for TTS to complete before auto-listen...")
            if not await self._wait_for_voice_output():
                logger.warning("Follow-up skipped because Aiden's audio has not finished")
                return
            
            # Brief pause after TTS for natural conversation flow
            await asyncio.sleep(0.3)
            
            if getattr(self, "_voice_stop_requested", False):
                return
            # Follow-ups need the same exclusive microphone handoff as wake
            # activation. TTS may have resumed the detector after its last word.
            if not await self._acquire_voice_capture():
                return
            try:
                self._is_listening = True
                success, user_text, error = await self.stt.transcribe(play_activation_sound=True)
            finally:
                self._is_listening = False
                await self._release_voice_capture()
            
            if not success:
                if error in {"non_speech", "cancelled", "No speech detected"}:
                    logger.info("No spoken follow-up; returning to standby (%s)", error)
                    return
                if error == "timeout":
                    logger.info("No follow-up response - timeout")
                    await self.context_manager.refresh_pending_clarification_grace()
                    retry_prompt = "Sorry, I missed that. Could you say it again?"
                    try:
                        context = await self.context_manager.get_context()
                        if context.get("pending_clarification"):
                            pending_slots = context.get("pending_slots") or []
                            if "app_name" in pending_slots:
                                retry_prompt = "Sorry, I missed that. Which app?"
                            elif "process_name" in pending_slots:
                                retry_prompt = "Sorry, I missed that. Which one should I close?"
                            elif "song_name" in pending_slots:
                                retry_prompt = "Sorry, I missed that. Which song?"
                            elif "device_name" in pending_slots:
                                retry_prompt = "Sorry, I missed that. Which device?"
                            else:
                                retry_prompt = "Sorry, I missed that. Could you say it again?"
                    except Exception:
                        pass
                    await self._say(retry_prompt, "question")
                else:
                    logger.warning(f"STT failed during auto-listen: {error}")
                    await self.context_manager.refresh_pending_clarification_grace()
                return
            
            if not user_text:
                logger.warning("Empty transcription during auto-listen")
                return
            
            logger.info(f"📝 USER FOLLOW-UP: {user_text}")
            
            # Broadcast follow-up user message to dashboard
            try:
                from src.utils.websocket_broadcast import broadcast_message
                await broadcast_message("message", {
                    "role": "user",
                    "content": user_text,
                    "timestamp": __import__('datetime').datetime.now().isoformat()
                })
            except Exception:
                pass  # Non-critical
            
            await self._process_user_message(user_text)
            
        except asyncio.CancelledError:
            logger.info("Auto-listen follow-up cancelled")
            raise
        except Exception as e:
            logger.error(f"Error during auto-listen: {e}", exc_info=True)
    
    async def _say(self, text: str, mood: str = "neutral", source: str = "local") -> None:
        """Speak a code-generated sentence with generated expression (TTS only)."""
        await self.tts.speak(expressionize(text, mood), source=source)

    def _spoken_reply(self, text: str, raw_response: str, tone: Optional[str], *, mood: str) -> str:
        """TTS version of a reply. Display text stays clean; only this carries tags.

        The brain's own tagged wording is kept when the reply was not changed by
        code; anything code rewrote (failures, overrides) gets expressionize().
        """
        unchanged = strip_expression(raw_response) == text
        if unchanged:
            # The brain's own wording and tags, corrected by the safety net
            # (missing tone/tags, tags that do not fit the mood).
            return ensure_expression(raw_response, tone, mood)
        return expressionize(text, mood)

    async def _broadcast_assistant_message(self, text: str, source: str, client_message_id: Optional[str]) -> None:
        try:
            from src.utils.websocket_broadcast import broadcast_message
            await broadcast_message("message", {
                "role": "assistant",
                "source": source,
                "client_message_id": client_message_id,
                "content": strip_expression(text),
                "timestamp": __import__('datetime').datetime.now().isoformat(),
            })
        except Exception:
            pass

    async def _execute_while_speaking(self, commands: List[Dict[str, Any]], speech_task: "asyncio.Task") -> List[Dict[str, Any]]:
        """Run commands while the reply is spoken; hold back cut-off actions."""
        deferred = [c for c in commands if command_must_finish_speech_first(c)]
        deferred_ids = {id(c) for c in deferred}
        immediate = [c for c in commands if id(c) not in deferred_ids]
        results: List[Dict[str, Any]] = []
        if immediate:
            results.extend(await self.executor.execute_multiple(immediate))
        if deferred:
            # wait() rather than await: a barge-in cancels the speech, not the commands.
            await asyncio.wait([speech_task])
            if getattr(self, "tts", None) is not None:
                await self._wait_for_voice_output()
            results.extend(await self.executor.execute_multiple(deferred))
        return results

    async def _run_plan(self, execution) -> List[Dict[str, Any]]:
        """Run a request's commands so that speaking again does not drop the rest.

        A newer request cancels the task that asked, not the commands: they finish
        in the background. Only a shutdown/restart that has not happened yet is
        cancelled, so the user can still stop it. The Stop control cancels all.
        """
        interrupted = asyncio.Event()
        token = plan_interrupted.set(interrupted)
        try:
            task = asyncio.create_task(execution)  # copies the context, including the flag
        finally:
            plan_interrupted.reset(token)
        if not hasattr(self, "_plan_tasks"):
            self._plan_tasks = set()
        self._plan_tasks.add(task)
        task.add_done_callback(self._plan_tasks.discard)
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            if not task.done():
                interrupted.set()
                logger.info("New request while commands were running; finishing the remaining commands")
                task.add_done_callback(self._report_background_plan)
            raise

    def _report_background_plan(self, task: "asyncio.Task") -> None:
        """Tell the chat about anything that failed after the request was interrupted."""
        if task.cancelled():
            return
        if task.exception() is not None:
            logger.error("Background commands failed: %s", task.exception())
            return
        failed = [result for result in task.result() if not result.get("success")]
        if not failed:
            return
        for result in failed:
            logger.warning("Command failed after interruption (%s): %s", result.get("command"),
                           result.get("error") or result.get("response_data"))
        names = ", ".join(str(result.get("command", "a command")).replace("_", " ") for result in failed)
        report = asyncio.get_running_loop().create_task(
            self._tell_user(f"From your earlier request, this did not run: {names}."))
        self._plan_tasks.add(report)
        report.add_done_callback(self._plan_tasks.discard)

    async def _tell_user(self, text: str) -> None:
        """Show a message the user did not ask for, and say it once nothing else is going on."""
        await self._broadcast_assistant_message(text, "local", None)
        for _ in range(60):
            request = getattr(self, "_current_request_task", None)
            if not getattr(self, "_is_listening", False) and (request is None or request.done()):
                await self._speak_async(text)
                return
            await asyncio.sleep(1)

    async def _announce_scheduled(self, text: str, max_wait_seconds: float = 60.0) -> None:
        """Say a scheduled action's line once the user is not talking or being answered.

        Returns after the line has been spoken, so a lock or shutdown can wait for it.
        The chat shows the timer as a live card, so nothing is added to the chat here.
        """
        deadline = time.monotonic() + max_wait_seconds
        while time.monotonic() < deadline:
            request = getattr(self, "_current_request_task", None)
            if not getattr(self, "_is_listening", False) and (request is None or request.done()):
                break
            await asyncio.sleep(0.5)
        else:
            logger.info("Scheduled-action line not spoken: the user was still talking: %s", text)
            return
        await self._speak_async(text, wait=True)

    async def _speak_async(self, text: str, wait: bool = False, source: str = "local"):
        """
        Wrapper to speak asynchronously without blocking - streams by sentence
        
        Args:
            text: Text to speak
            wait: If True, waits for TTS to complete
            source: Source of the request (e.g., 'local', 'web')
        """
        import asyncio
        task = asyncio.current_task()
        if task:
            self._speak_tasks.add(task)
            
        try:
            import re
            # Split text into sentences using regex, preserving punctuation
            sentences = [s.strip() for s in re.split(r'(?<=[.!?])\s+|\n+', text) if s.strip()]
            
            if not sentences:
                return

            if getattr(self.tts, "provider", "") == "gemini":
                # Gemini streams the whole reply in one request, which keeps
                # prosody and expression consistent across sentences.
                sentences = [text.strip()]

            # By queuing sentences individually, Aiden begins playing the first
            # sentence instantly while the rest are fetched in the background.
            for sentence in sentences:
                await self.tts.speak(sentence, source=source)

            if wait:
                await self.tts.wait_until_done()
                
        except asyncio.CancelledError:
            logger.info("Background TTS chunking cancelled (barge-in)")
        except Exception as e:
            logger.error(f"Background TTS error (non-critical): {e}")
        finally:
            if task:
                self._speak_tasks.discard(task)
    
    async def _enhance_response_with_feedback(
        self, 
        user_text: str, 
        original_response: str, 
        esp32_feedback: str
    ) -> Optional[str]:
        """
        Enhance AI response based on ESP32 feedback using prompts.yaml
        
        Args:
            user_text: Original user request
            original_response: AI's initial response
            esp32_feedback: Actual ESP32 response text
            
        Returns:
            Enhanced response or None if enhancement fails
        """
        try:
            await self._ensure_llm_client()
            
            from src.utils.prompt_loader import get_prompt

            enhancement_template = get_prompt(
                "enhancement_prompt",
                "You are a voice assistant. Convert device responses to natural speech.",
            )
            enhancement_prompt = enhancement_template
            try:
                enhancement_prompt = enhancement_template.format(
                    user_request=user_text,
                    device_response=esp32_feedback
                )
            except Exception:
                pass
            
            # Build messages for AI - use direct API call instead of chat()
            # because chat() forces JSON response format which we don't need here
            import httpx
            
            enhancement_messages = [
                {
                    "role": "system",
                    "content": "You are a helpful voice assistant. Respond with natural speech only."
                },
                {
                    "role": "user",
                    "content": enhancement_prompt
                }
            ]
            
            # Make direct API call without JSON format requirement
            payload = {
                "model": self.settings.groq.model,
                "messages": enhancement_messages,
                "temperature": 0.3,
                "max_tokens": 50,
                # NO response_format - we want plain text response
            }
            
            headers = {
                "Authorization": f"Bearer {self.settings.groq.api_key}",
                "Content-Type": "application/json"
            }
            
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    json=payload,
                    headers=headers
                )
                response.raise_for_status()
                result = response.json()
                enhanced = result["choices"][0]["message"]["content"].strip()
            
            enhanced = enhanced.strip('"\'')
            
            if enhanced and len(enhanced) > 0:
                logger.info(f"✨ Enhanced response: {enhanced}")
                return enhanced
            
            return None
            
        except Exception as e:
            logger.error(f"Error enhancing response: {e}")
            return None
    
    def _merge_command_responses(
        self,
        base_text: str,
        execution_results: List[Dict[str, Any]]
    ) -> str:
        """Append dynamic status messages from command execution to the spoken response."""
        status_messages: List[str] = []
        enriching_types = {"battery_status", "cpu_status", "gpu_status", "browser_media", "spotify", "media", "self_termination", "ups_status"}
        for result in execution_results:
            data = result.get("response_data")
            if not isinstance(data, dict):
                continue
            if data.get("type") in enriching_types:
                message = data.get("message")
                if message:
                    status_messages.append(message)
        if not status_messages:
            return base_text
        addition = " ".join(status_messages)
        return f"{base_text.strip()} {addition}".strip() if base_text else addition

    def _describe_failed_action(self, result: Dict[str, Any]) -> str:
        """Create a short, honest user-facing message for a failed command."""
        data = result.get("response_data")
        if isinstance(data, dict):
            data_type = (data.get("type") or "").strip().lower()
            message = (data.get("message") or "").strip()

            if data_type == "spotify":
                params = result.get("params") or {}
                action = (params.get("action") or "").lower()
                query = params.get("query")

                if action == "play_track" and query:
                    return f"I couldn't play {query} on Spotify."
                if action == "play_playlist" and query:
                    return f"I couldn't play the playlist {query} on Spotify."
                if action in {"play", "resume", "play_liked_songs"}:
                    return "I couldn't start Spotify playback."
                if action == "pause":
                    return "I couldn't pause Spotify."
                if action == "transfer":
                    return "I couldn't move Spotify to that device."
                return message or "I couldn't complete that on Spotify."

            if data_type == "jellyfin":
                lowered = message.casefold()
                if "viewer" in lowered or "watch progress" in lowered:
                    return "I found the show, but I couldn't tell which episode you were on. Open Jellyfin once, then ask me again."
                if "player" in lowered or "session" in lowered:
                    return "Jellyfin isn't ready yet. Open it, then try again."
                return message or "I couldn't play that in Jellyfin."

            if data_type == "browser_media":
                params = result.get("params") or {}
                action = (params.get("action") or "").lower()
                target = (params.get("target") or "browser media").replace("_", " ")

                if action in {"play", "resume", "play_pause"}:
                    return f"I couldn't control playback in {target}."
                if action == "play_track" and params.get("query"):
                    return f"I couldn't play {params.get('query')} in {target}."
                return message or f"I couldn't control {target}."

            if message:
                return message

        command = result.get("command")
        params = result.get("params") or {}

        if command == "system_command":
            action = (params.get("action") or "").lower()
            action_map = {
                "lock": "I couldn't lock your PC.",
                "shutdown": "I couldn't shut down your PC.",
                "restart": "I couldn't restart your PC.",
                "sleep": "I couldn't put the PC to sleep.",
                "hibernate": "I couldn't hibernate the PC.",
                "empty_recycle_bin": "I couldn't empty the recycle bin.",
                "clear_recycle_bin": "I couldn't empty the recycle bin.",
            }
            return action_map.get(action, "I couldn't complete that system action.")

        if command == "launch_app":
            app_name = params.get("name") or params.get("app_name") or "that app"
            return f"I couldn't open {app_name}."

        if command == "kill_process":
            process_name = params.get("name") or "that app"
            return f"I couldn't close {process_name}."

        if command == "scheduled_command":
            action = (params.get("action") or "that").lower()
            return f"I couldn't set the {action} timer."

        if command == "cancel_timer":
            return "I couldn't cancel the timer."

        if command == "update_timer":
            return "I couldn't change that timer."

        if command == "shell_command":
            return "I couldn't run that command."

        if command == "media_control":
            return "I couldn't complete that media action."

        if command == "fan_control":
            return "I couldn't control the fan."

        return "I couldn't complete that action."

    def _build_failure_followup(
        self,
        execution_results: List[Dict[str, Any]]
    ) -> Optional[str]:
        """Create a follow-up line only when one or more commands failed."""
        failed = [r for r in execution_results if not r.get("success", False)]
        if not failed:
            return None

        failure_messages: List[str] = []
        for result in failed:
            message = self._describe_failed_action(result).strip()
            if message and message not in failure_messages:
                failure_messages.append(message)

        if not failure_messages:
            return "I couldn't complete that."

        if len(failed) == len(execution_results):
            return " ".join(failure_messages[:2])

        if len(failure_messages) == 1:
            return f"I completed part of that, but {failure_messages[0][0].lower()}{failure_messages[0][1:]}"

        return f"I completed part of that, but {' '.join(failure_messages[:2])}"

    def _response_after_execution(
        self,
        proposed_response: str,
        execution_results: List[Dict[str, Any]],
    ) -> str:
        """Use real command outcomes instead of a model's unverified claim."""
        if not execution_results:
            return "I couldn't confirm that action completed."
        failure = self._build_failure_followup(execution_results)
        if failure:
            return failure

        result_messages: List[str] = []
        for result in execution_results:
            data = result.get("response_data")
            if isinstance(data, dict):
                message = str(data.get("message") or "").strip()
            elif isinstance(data, str):
                message = data.strip()
            else:
                message = ""
            # The scheduler returns an internal action label such as
            # "launch_app".  The planned reply already says the useful part
            # in ordinary language, so never read that implementation detail.
            if result.get("command") == "scheduled_command" and message.casefold().startswith(
                    ("timer created:", "timer moved:")):
                continue
            if result.get("command") == "fan_control" and message.casefold().rstrip(".!") in {
                "signal sent", "toggle signal sent", "command sent", "done",
            }:
                continue
            if message and message not in result_messages:
                result_messages.append(message)

        if len(execution_results) == 1 and result_messages:
            return result_messages[0]

        response = (proposed_response or "").strip()
        if _is_capability_refusal(response):
            response = "Done."
        if not response:
            response = "Done."
        # An answer the user asked for (CPU, RAM, UPS, ...) is only in the result:
        # the planned sentence cannot contain it, so it is added after it.
        answers = [
            str((result.get("response_data") or {}).get("message") or "").strip()
            for result in execution_results
            if isinstance(result.get("response_data"), dict)
            and command_is_result_dependent({"type": result.get("command"), "params": result.get("params") or {}})
        ]
        for answer in answers:
            if answer and answer not in response:
                response = f"{response} {answer}"
        # The proposed response already combines all requested actions in the
        # user's language. Tool messages such as "Starting Spotify playback"
        # are per-command status strings, not extra spoken replies.
        return response

    async def _localized_failure_reply(
        self,
        llm: Any,
        user_text: str,
        proposed_response: str,
        execution_results: List[Dict[str, Any]],
        fallback: str,
    ) -> str:
        """Naturalize a mixed result without losing a failed action."""
        outcomes = []
        for result in execution_results:
            params = result.get("params") or {}
            success = bool(result.get("success"))
            outcomes.append({
                "command": result.get("command"),
                "action": params.get("action") or params.get("operation"),
                "target": params.get("target"),
                "duration_seconds": params.get("duration_seconds"),
                "success": success,
                "failure": None if success else self._describe_failed_action(result),
            })

        try:
            result = await llm.chat([
                {"role": "system", "content": (
                    "Write one short, natural spoken reply in the user's language. "
                    "Use only the actual execution outcomes provided. Say which action failed "
                    "and which succeeded; never say a failed action succeeded. "
                    "Avoid raw tool status phrases. Return JSON with commands: [] and the reply in response."
                )},
                {"role": "user", "content": json.dumps({
                    "request": user_text,
                    "draft_reply": proposed_response,
                    "outcomes": outcomes,
                }, ensure_ascii=False)},
            ])
            if isinstance(result, dict) and result.get("commands") == []:
                reply = result.get("response")
                if isinstance(reply, str) and reply.strip():
                    return reply.strip()
        except Exception as exc:
            logger.warning("Could not localize partial action result: %s", exc)
        return fallback
    
    async def handle_voice_activation(
        self,
        from_hotkey: bool = False,
        wake_detection: Optional[WakeDetection] = None,
        source: str = "local",
    ):
        """
        Handle voice activation (wake word or hotkey)
        Complete flow: Listen -> Understand -> Execute -> Respond
        
        Args:
            from_hotkey: True if activated via hotkey (plays activation sound)
        """
        import asyncio
        
        import time as _time
        _t0 = _time.monotonic()
        self._activation_started_at = _t0

        # BARGE-IN: Cancel the main conversation task if one is currently processing
        if self._current_request_task and not self._current_request_task.done():
            logger.warning("Barge-in: Cancelling old request context")
            self.request_immediate_stop()
            previous_request = self._current_request_task
            previous_request.cancel()
            await asyncio.gather(previous_request, return_exceptions=True)
            
        self._current_request_task = asyncio.current_task()
        self._voice_stop_requested = False
            
        # BARGE-IN: Cancel any currently downloading TTS sentences
        for task in list(self._speak_tasks):
            if not task.done():
                task.cancel()
        self._speak_tasks.clear()
        
        # BARGE-IN: Stop any currently playing audio instantly
        self.tts.stop()

        self.is_processing = True

        # The wake detector releases its PortAudio stream on another thread.
        # Wait for that handoff before reopening STT so the first command does
        # not land on a stale/silent stream after a long idle period.
        if not await self._acquire_voice_capture():
            self.is_processing = False
            from src.utils.websocket_broadcast import broadcast_voice_status
            await broadcast_voice_status("idle", speaking=False, active=False, source=source)
            return

        from src.utils.websocket_broadcast import broadcast_voice_status

        duck_state = None

        try:
            # Prepare media ducking before the mic-open cue so STT can start as soon
            # as the sound finishes instead of doing this work afterward.
            try:
                from src.media.media_router import get_media_router
                duck_state = await get_media_router().duck_for_listening()
            except Exception as exc:
                logger.debug(f"STT media ducking unavailable before activation cue: {exc}")

            captured_command = self._should_use_buffered_command(
                from_hotkey,
                wake_detection,
            )
            if captured_command:
                # Command audio was already captured continuously with the wake phrase —
                # skip the "speak now" activation beep and switch the overlay straight to Thinking.
                await broadcast_voice_status("processing", speaking=False, active=True, source=source)
            else:
                # Refresh the USB capture stream *before* the cue. A stream that
                # has been idle for a long time can appear open yet return silence.
                # The activation sound must mean the fresh microphone is already
                # ready, never that it is about to be opened.
                mic_ready = await asyncio.to_thread(self.stt.refresh_microphone)
                if not mic_ready:
                    logger.warning("STT microphone refresh failed; attempting normal listen")
                elif not from_hotkey:
                    # Keep the friendly acknowledgement before the speak-now
                    # cue. STT's readiness check clears its speaker echo before
                    # capture is armed; the beep itself never contains voice.
                    await self._play_wake_acknowledgement()
            # ── Step 1: STT ──────────────────────────────────────────────
            _t_stt_start = _time.monotonic()
            if captured_command and wake_detection is not None:
                success, user_text, error = await self.stt.transcribe_captured_pcm(
                    wake_detection.command_audio or b"",
                )
                if not success:
                    logger.info(
                        "Buffered wake command unavailable (%s); falling back to normal listening",
                        error,
                    )
                    mic_ready = await asyncio.to_thread(self.stt.refresh_microphone)
                    if not mic_ready:
                        logger.warning("STT microphone refresh failed; attempting normal listen")
                    self._is_listening = True
                    success, user_text, error = await self.stt.transcribe(
                        play_activation_sound=False,
                        duck_state=duck_state,
                        media_already_ducked=True,
                        restore_media=False,
                        request_source=source,
                        ready_cue=lambda: self._play_activation_ready_cue(from_hotkey=False),
                    )
                    self._is_listening = False
            else:
                self._is_listening = True
                success, user_text, error = await self.stt.transcribe(
                    play_activation_sound=False,
                    duck_state=duck_state,
                    media_already_ducked=True,
                    restore_media=False,
                    request_source=source,
                    ready_cue=lambda: self._play_activation_ready_cue(from_hotkey),
                )
                self._is_listening = False

            # Some USB audio drivers produce one silent capture immediately
            # after an extended idle period, even though wake-word detection
            # worked. Reopen the stream once and keep listening without
            # requiring the user to say "Hey Aiden" again.
            if not success and should_retry_listen_after_idle(error):
                logger.info("STT first capture was silent; rearming microphone for one recovery listen")
                await asyncio.to_thread(self.stt.refresh_microphone)
                self._is_listening = True
                success, user_text, error = await self.stt.transcribe(
                    play_activation_sound=False,
                    duck_state=duck_state,
                    media_already_ducked=True,
                    restore_media=False,
                    request_source=source,
                    ready_cue=lambda: self._play_activation_ready_cue(from_hotkey=False),
                )
                self._is_listening = False
            logger.info("[TIMING] STT: %.0f ms", (_time.monotonic() - _t_stt_start) * 1000)
            
            # Start conversation in background while user was speaking
            if not self.context_manager.current_conversation_id:
                conversation_id = await self.context_manager.start_conversation(mode="voice")
            
            if not success:
                await broadcast_voice_status("idle", speaking=False, active=False, source=source)
                if error == "timeout":
                    logger.info("No speech detected - timeout")
                elif error == "cancelled":
                    logger.info("Voice listening cancelled by user hotkey")
                elif error == "non_speech":
                    logger.info("Ignoring cue/noise recognition; returning to standby")
                else:
                    logger.warning(f"STT failed: {error}")
                    await self._say("Sorry, I didn't catch that.", "apology", source=source)
                return
            
            if not user_text:
                logger.warning("Empty transcription")
                await broadcast_voice_status("idle", speaking=False, active=False, source=source)
                return
            
            # Capture is complete; release the device so a new wake phrase can
            # interrupt background AI work instead of waiting for the reply.
            await self._release_voice_capture()
            logger.info(f"USER: {user_text}")
            
            try:
                from src.utils.websocket_broadcast import broadcast_message
                await broadcast_message("message", {
                    "role": "user",
                    "content": user_text,
                    "source": source,
                    "timestamp": __import__('datetime').datetime.now().isoformat()
                })
            except Exception:
                pass  # Non-critical
            
            await broadcast_voice_status("processing", speaking=False, active=True, source=source)
            
            # ── Step 2: AI ───────────────────────────────────────────────
            _t_ai_start = _time.monotonic()
            await self._process_user_message(user_text, source=source)
            logger.info("[TIMING] AI+TTS queue: %.0f ms | Total wall: %.0f ms",
                        (_time.monotonic() - _t_ai_start) * 1000,
                        (_time.monotonic() - _t0) * 1000)
            
        except asyncio.CancelledError:
            logger.info("Voice activation cancelled by user")
        except Exception as e:
            logger.error(f"Error handling voice activation: {e}", exc_info=True)
            await self._say("Sorry, something went wrong.", "apology", source=source)
            await broadcast_voice_status("idle", speaking=False, active=False, source=source)
        finally:
            # Wake detection owns the microphone while idle. Do not leave an
            # STT stream open for hours until the next wake-word handoff.
            try:
                await asyncio.to_thread(self.stt.close)
            except Exception as exc:
                logger.warning("Could not release STT microphone after voice turn: %s", exc)
            if duck_state is not None:
                try:
                    from src.media.media_router import get_media_router
                    # The media state belongs to this whole voice interaction,
                    # not just microphone capture.  Keeping it paused until
                    # the queued reply is audible prevents music from fighting
                    # Aiden's response and reliably resumes only what Aiden
                    # paused once the interaction is complete.
                    try:
                        if not getattr(self, "_voice_stop_requested", False):
                            await self._wait_for_voice_output()
                    finally:
                        await get_media_router().restore_after_listening(duck_state)
                except Exception as exc:
                    logger.debug(f"Voice interaction media restore skipped: {exc}")
            from src.media.audio_session_ducker import get_audio_session_ducker
            get_audio_session_ducker().restore_all()
            self._is_listening = False
            self.is_processing = False
            # Broadcast idle status when conversation ends
            await broadcast_voice_status("idle", speaking=False, active=False, source=source)
            logger.info("=" * 60)
            
            # CRITICAL: Resume wake word detector at the end of voice activation
            # ONLY if no TTS speech is currently playing or queued (if queued, TTS queue will handle resume)
            try:
                if self.tts.audio_queue.empty() and not getattr(self.tts, "is_processing", False):
                    from src.core.wake_word_manager import get_wake_word_manager
                    ww_manager = get_wake_word_manager()
                    if ww_manager and ww_manager.get_state():
                        if ww_manager.detector:
                            ww_manager.detector.resume()
            except Exception as e:
                logger.debug(f"Could not resume wake word detector: {e}")

    async def _acquire_voice_capture(self) -> bool:
        """Pause wake detection and prove it released the shared microphone."""
        from src.core.wake_word_manager import get_wake_word_manager
        manager = get_wake_word_manager()
        detector = manager.detector if manager else None
        if detector is None:
            return True
        try:
            detector.pause()
            wait_for_release = getattr(detector, "wait_until_stream_released", None)
            if callable(wait_for_release):
                if not await asyncio.to_thread(wait_for_release, 5.0):
                    logger.error("Wake-word microphone did not release; listening aborted before cue")
                    detector.resume()
                    return False
            return True
        except asyncio.CancelledError:
            detector.resume()
            raise
        except Exception:
            logger.exception("Wake-word microphone handoff failed; listening aborted before cue")
            detector.resume()
            return False

    async def _release_voice_capture(self) -> None:
        """Return microphone ownership to wake detection during AI work."""
        await asyncio.to_thread(self.stt.close)
        from src.core.wake_word_manager import get_wake_word_manager
        manager = get_wake_word_manager()
        if manager and manager.get_state() and manager.detector:
            manager.detector.resume()

    async def _wait_for_voice_output(self) -> bool:
        """Wait for background response generation and queued playback to end."""
        # _process_user_message intentionally starts some replies in the
        # background. Yielding once lets those tasks register themselves before
        # inspecting the set, preventing a queue-empty race that could resume
        # music before the reply has even been generated.
        await asyncio.sleep(0)
        current_task = asyncio.current_task()
        speak_tasks = [
            task for task in self._speak_tasks
            if task is not current_task and not task.done()
        ]
        if speak_tasks:
            _, pending = await asyncio.wait(speak_tasks, timeout=60.0)
            if pending:
                logger.warning("Timed out waiting for response generation before media restore.")

        return await self.tts.wait_until_done(timeout=60.0)

    def request_immediate_stop(self) -> bool:
        """Best-effort synchronous stop for hotkey threads."""
        cancelled = False
        self._voice_stop_requested = True

        if self._is_listening:
            self.stt.request_stop()
            cancelled = True

        self.tts.stop_playback_now()
        return cancelled

    async def cancel_active_listening(self) -> bool:
        """Stop an active STT listen or current request pipeline."""
        cancelled = self.request_immediate_stop()
        # The Stop control means stop: also drop commands still waiting to run.
        for plan_task in list(getattr(self, "_plan_tasks", ())):
            if not plan_task.done():
                plan_task.cancel()
                cancelled = True

        if self._is_listening:
            logger.info("Cancelling active STT listen")

        if self._current_request_task and not self._current_request_task.done():
            logger.info("Cancelling active assistant request task")
            self._current_request_task.cancel()
            cancelled = True

        for task in list(self._speak_tasks):
            if not task.done():
                task.cancel()
                cancelled = True

        # Stop must immediately release Aiden's mutes even if capture was
        # cancelled before its per-listen state was returned.
        from src.media.audio_session_ducker import get_audio_session_ducker
        get_audio_session_ducker().restore_all()

        if cancelled:
            try:
                await self.tts.play_sound_now("stopped")
            except Exception as e:
                logger.debug(f"Could not play stopped sound: {e}")

        return cancelled
    
    async def handle_text_message(self, text: str, source: str = "local", client_message_id: Optional[str] = None,
                                  remote: bool = False) -> str:
        """
        Handle text-based message (from dashboard/API)
        
        Args:
            text: User's text message
            source: Where the message came from ('local' or 'web')
            
        Returns:
            Assistant's response text
        """
        from src.utils.websocket_broadcast import broadcast_voice_status, broadcast_message
        try:
            logger.info(f"TEXT MESSAGE: {text} (source: {source})")
            if not self.context_manager.current_conversation_id:
                await self.context_manager.start_conversation(mode="text")
            await broadcast_message("message", {
                "role": "user",
                "content": text,
                "source": source,
                "client_message_id": client_message_id,
                "timestamp": __import__('datetime').datetime.now().isoformat(),
            })
            
            # Broadcast processing status so the UI knows we're thinking
            if source != "web_text":
                await broadcast_voice_status("processing", speaking=False, active=True, source=source)
            
            options = {"client_message_id": client_message_id} if client_message_id else {}
            if remote:
                options["remote"] = True
            response = await self._process_user_message(text, source=source, **options)
            
            # Note: tts.speak (inside _process_user_message) will broadcast "speaking" and then "idle"
            # But if it didn't speak (e.g. error or silent), we ensure it returns to idle here.
            # However, since tts.speak might take time, we only broadcast idle if we aren't speaking.
            # For safety, let the TTS handle the "idle" broadcast when it finishes, 
            # unless an error occurred.
            
            return response
            
        except Exception as e:
            logger.error(f"Error handling text message: {e}", exc_info=True)
            if source != "web_text":
                await broadcast_voice_status("idle", speaking=False, active=False, source=source)
            return "Sorry, something went wrong."
    
    async def _hold_dangerous_for_confirmation(self, commands: List[Dict[str, Any]]) -> tuple[List[Dict[str, Any]], Optional[str]]:
        """Remote callers: keep the safe commands, park dangerous ones until Confirm is pressed.

        Returns (commands to run now, reply text when something was held).
        """
        from src.execution.remote_confirmation import get_remote_confirmations, split_commands
        from src.utils.websocket_broadcast import broadcast_message

        if not get_settings().api.remote_confirm_dangerous:
            return commands, None
        safe, held = split_commands(commands)
        if not held:
            return commands, None
        pending = get_remote_confirmations().add(held)
        from src.utils.audit import audit
        audit("held", confirmation=pending.id, what=pending.summary)
        from src.api.passkeys import get_passkey_service
        await broadcast_message("confirmation_request", {**pending.public(), "requires_passkey": get_passkey_service().enrolled})
        reply = f"I need your OK before I {pending.summary}. Approve it on your screen."
        return safe, reply

    @staticmethod
    def _is_unhelpful_question_response(ai_response: Dict[str, Any]) -> bool:
        """
        Dynamically check if the AI returned a dead-end refusal or deferral phrase for a question
        without providing any executable commands.
        """
        if (
            not ai_response
            or ai_response.get("commands")
            or ai_response.get("intent") in {"command", "multi_command", "system_command"}
        ):
            return False
        
        response_text = (ai_response.get("response") or "").strip().lower()
        if not response_text:
            return True
            
        # Generalized regex patterns matching structural meta-refusal or deferral semantics
        meta_refusal_patterns = [
            r"\b(can'?t|cannot|unable|don'?t have|do not have|no access|not able)\b.*\b(provide|summary|summaries|answer|look|search|access|info|detail|details)\b",
            r"\b(let me|i'll|i can|i will)\s+(look|check|search)\b",
            r"\b(look|check|search)\s+(that|this|it)\s+up\b",
            r"\b(give|allow)\s+me\s+a\s+(moment|second|minute)\b",
            r"\b(as an ai|language model)\b",
        ]
        return any(re.search(pat, response_text) for pat in meta_refusal_patterns)

    def _build_search_fallback_response(self, user_text: str) -> Dict[str, Any]:
        """
        Dynamically build a Google Search shell command response when AI fails to answer a question.
        """
        import urllib.parse
        encoded_query = urllib.parse.quote_plus(user_text)
        search_cmd = f'start "" "https://www.google.com/search?q={encoded_query}"'
        return {
            "is_followup": False,
            "intent": "question",
            "commands": [{"type": "shell_command", "params": {"command": search_cmd}}],
            "response": f"Searching Google for {user_text}...",
            "update_context": True,
            "expecting_followup": False,
        }

    async def _process_user_message(self, user_text: str, source: str = "local", client_message_id: Optional[str] = None,
                                    remote: bool = False) -> str:
        """
        Core message processing logic with 2-pass AI system:
        Pass 1: AI decides what context it needs
        Pass 2: AI gets the context and responds
        
        Args:
            user_text: User's message
            source: Where the message came from ('local' or 'web')
            
        Returns:
            Assistant's response text
        """
        try:
            plan_started_at = time.perf_counter()
            context = await self.context_manager.get_context()

            from src.core.fast_path import match_fast_path
            fast_plan = match_fast_path(user_text, context)
            if fast_plan is not None:
                logger.info("⚡ Local fast-path matched (0 ms LLM) for %r", user_text)
                ai_response = fast_plan
                needs_context = []
            else:
                llm = await self._ensure_llm_client()

                # This saves a full LLM round trip (~300-800 ms) for the majority of commands.
                if self._no_context_needed(user_text, context):
                    logger.info("⚡ Pass 1 skipped (local classifier: no system context needed)")
                    messages_direct = await self.context_manager.build_messages(
                        user_text, context, needs_context=[]
                    )
                    ai_response = await llm.chat(messages_direct)
                    if not ai_response:
                        logger.error(f"Empty response from {self.settings.app.llm_provider.upper()} AI (direct)")
                        response_text = "Sorry, I couldn't process that."
                        if source != "web_text":
                            await self._say(response_text, "apology", source=source)
                        return response_text
                    needs_context = []
                else:
                    # PASS 1: Ask AI what context it needs (lightweight, no system context)
                    logger.info("🧠 Pass 1: AI analyzing request...")
                    messages_pass1 = await self.context_manager.build_messages(user_text, context, needs_context=None)
                    ai_response_pass1 = await llm.chat(messages_pass1)

                    if not ai_response_pass1:
                        logger.error(f"Empty response from {self.settings.app.llm_provider.upper()} AI (Pass 1)")
                        response_text = "Sorry, I couldn't process that."
                        if source != "web_text":
                            await self._say(response_text, "apology", source=source)
                        return response_text

                    needs_context = ai_response_pass1.get("needs_context", [])

                    if needs_context:
                        # PASS 2: Provide requested context and get final response
                        logger.info(f"🧠 Pass 2: Fetching {needs_context} and re-processing...")
                        messages_pass2 = await self.context_manager.build_messages(
                            user_text, context, needs_context=needs_context
                        )
                        ai_response = await llm.chat(messages_pass2)
                        if not ai_response:
                            logger.warning("Pass 2 failed, using Pass 1 response")
                            ai_response = ai_response_pass1
                    else:
                        logger.info("✅ No additional context needed")
                        ai_response = ai_response_pass1

            if needs_context and "running_processes" in needs_context:
                ai_response = await self._maybe_apply_vague_close_heuristic(
                    user_text, needs_context, ai_response
                )

            ai_response = self._maybe_apply_simple_fan_heuristic(user_text, ai_response)

            # "Open Jellyfin" must launch the app, not send an empty play command to it.
            if fast_plan is None:
                ai_response = _repair_open_media_player(user_text, ai_response)

            # "Open <name>" must open an installed app when there is one, not a website the model guessed.
            if (
                fast_plan is None
                and _is_launch_request(user_text)
                and _is_web_open_only(ai_response)
            ):
                target_name = _launch_request_target(user_text)
                try:
                    from src.utils.system_context import get_system_context

                    installed = await get_system_context().find_app(target_name.lower()) if target_name else None
                except Exception as exc:  # lookup problems must never block the normal plan
                    logger.debug("Installed-app lookup failed: %s", exc)
                    installed = None
                if installed:
                    label = installed.get("display_name") or target_name
                    logger.warning("Launch request answered with a web page; launching installed app %r instead", label)
                    ai_response = {
                        **(ai_response or {}),
                        "response": f"Opening {label}.",
                        "commands": [{"type": "launch_app", "params": {"name": target_name}}],
                    }

            # "Open <name>" must look at installed apps/games before falling back to a web search.
            if (
                fast_plan is None
                and "installed_apps" not in (needs_context or [])
                and _is_launch_request(user_text)
                and _is_google_search_only(ai_response)
            ):
                logger.warning("Launch request answered with a Google search; retrying with installed_apps context")
                needs_context = list(needs_context or []) + ["installed_apps"]
                retry_messages = await self.context_manager.build_messages(
                    user_text, context, needs_context=needs_context
                )
                retry_response = await llm.chat(retry_messages)
                if retry_response:
                    ai_response = retry_response

            # Dynamic Safeguard for Question Refusals & Placeholders:
            # Step 1: Attempt dynamic re-prompt if response is an unhelpful refusal/deferral.
            if self._is_unhelpful_question_response(ai_response):
                logger.warning(
                    "Unhelpful/refusal response detected ('%s'). Re-prompting AI for direct knowledge answer...",
                    strip_expression(str(ai_response.get("response") or ""))
                )
                retry_messages = await self.context_manager.build_messages(
                    user_text + " (Answer directly with factual information or plot details. If uncertain, emit a shell_command with Google Search.)",
                    context,
                    needs_context=needs_context
                )
                retry_ai_response = await llm.chat(retry_messages)
                if retry_ai_response and not self._is_unhelpful_question_response(retry_ai_response):
                    logger.info("Successfully recovered direct response on retry: %s", strip_expression(str(retry_ai_response.get("response") or "")))
                    ai_response = retry_ai_response
                else:
                    # Step 2: If LLM still fails to answer, dynamically fall back to opening Google Search
                    logger.warning("AI failed to provide an answer on retry. Dynamically falling back to Google Search.")
                    ai_response = self._build_search_fallback_response(user_text)

            if _needs_action_repair(user_text, ai_response):
                logger.warning("AI action plan contradicted its response; requesting one corrected plan")
                repair_messages = await self.context_manager.build_messages(
                    user_text, context, needs_context=needs_context
                )
                repair_messages.append({
                    "role": "system",
                    "content": (
                        "Re-evaluate the user's action request and return one consistent JSON plan. "
                        "Available media_control targets include Jellyfin and Spotify. "
                        "Treat an obvious speech-to-text spelling error in a provider name as that provider. "
                        "If a title and provider are clear, emit the playback command rather than a capability disclaimer. "
                        "Set expecting_followup only when a required detail is genuinely missing. "
                        "Do not claim an action succeeded or failed; the application will report the tool result. "
                        "Verify exact action names and target support against the supported command list. "
                        "Never invent actions or substitute a shell command to bypass a rejected action. "
                        "Validation errors in the previous plan: "
                        + " ".join(plan_action_errors(ai_response.get("commands", [])))
                        + " The user's words mention these, but no command does them: "
                        + (", ".join(missing_requested_actions(user_text, ai_response.get("commands", []))) or "none")
                        + ". Add a command for each one actually asked for and keep every command already planned."
                    ),
                })
                repaired_response = await llm.chat(repair_messages)
                if repaired_response:
                    original_commands = _validated_ai_commands(ai_response.get("commands"))
                    repaired_commands = _validated_ai_commands(repaired_response.get("commands"))
                    # A correction may add commands, never lose one.
                    if len(repaired_commands) >= len(original_commands):
                        ai_response = repaired_response
                    else:
                        # A retry must not erase a complete action the first
                        # pass found. Execution will supply the final answer.
                        logger.warning("AI repair omitted a runnable command; keeping the original plan")
                        ai_response = {
                            **ai_response,
                            "response": "I'll try that now.",
                            "expecting_followup": False,
                        }

            # AI decides first. If it still misses a plainly specified local
            # title/provider after the repair pass, use the typed media action
            # as a narrow recovery path, not a free-form shell command.
            jellyfin_title = extract_jellyfin_movie_request(user_text)
            if (
                jellyfin_title
                and _has_explicit_jellyfin_provider(user_text)
                and not _has_jellyfin_play_command(_validated_ai_commands(ai_response.get("commands")))
            ):
                logger.warning("AI missed explicit Jellyfin playback after repair; using media action fallback")
                ai_response = {
                    **ai_response,
                    "intent": "command",
                    "commands": [{
                        "type": "media_control",
                        "params": {"action": "play_title", "target": "jellyfin", "query": jellyfin_title},
                    }],
                    "response": f"I'll try {jellyfin_title} on Jellyfin.",
                    "expecting_followup": False,
                    "needs_context": [],
                }

            intent = ai_response.get("intent", "unknown")
            raw_commands = ai_response.get("commands", [])
            action_errors = plan_action_errors(raw_commands)
            commands = _validated_ai_commands(raw_commands)
            commands = _repair_youtube_search_request(user_text, commands)
            # The brain may add <tags> and a "tone". Everything user-visible uses
            # the clean text; only TTS receives the tagged version.
            raw_response = str(ai_response.get("response") or "Done.")
            response_text = strip_expression(raw_response) or "Done."
            tone = parse_tone(ai_response.get("tone"), raw_response)
            update_context = ai_response.get("update_context", True)
            if isinstance(raw_commands, list) and len(commands) < len(raw_commands):
                logger.warning("Rejected %d incomplete AI command(s)", len(raw_commands) - len(commands))
                if not commands:
                    logger.info("Incomplete commands: %s", json.dumps(raw_commands, default=str)[:600])
                    if not str(response_text).strip().endswith("?"):
                        response_text = incomplete_command_question(raw_commands)
                    ai_response["expecting_followup"] = True

            commands, delayed_reply = _keep_delayed_close_as_one_action(user_text, commands)
            if delayed_reply:
                response_text = delayed_reply
                ai_response["expecting_followup"] = False
                logger.warning("Corrected a split or mistimed delayed-close plan")
            commands, correction_reply = _keep_spotify_correction_as_one_action(user_text, commands)
            if correction_reply:
                response_text = correction_reply
                ai_response["expecting_followup"] = False
                logger.info("Using the final spoken Spotify correction as one action")
            contextual_commands = _repair_contextual_media_request(user_text, commands)
            if contextual_commands != commands:
                commands = contextual_commands
                response_text = "I'll control the current player."
                ai_response["expecting_followup"] = False

            if action_errors:
                # Reject the whole plan: a valid sibling must not turn a
                # partially invalid multi-step request into partial execution.
                logger.warning("Blocked invalid AI action plan after repair: %s", action_errors)
                commands = []
                response_text = "I couldn't verify a supported way to do that, so I didn't run it."
                ai_response["expecting_followup"] = False

            if remote and commands:
                commands, held_reply = await self._hold_dangerous_for_confirmation(commands)
                if held_reply:
                    response_text = held_reply
                    ai_response["expecting_followup"] = False

            logger.info(f"AI INTENT: {intent}")
            logger.info(f"AI COMMANDS: {len(commands)}")
            logger.info(f"AI RESPONSE: {response_text}")
            logger.info("[TIMING] Context + AI plan: %.0f ms",
                        (time.perf_counter() - plan_started_at) * 1000)

            expecting_followup = ai_response.get("expecting_followup", False)
            spoke_first = False
            notice = ""
            had_failure = False

            # A follow-up question can coexist with an executable command
            # (e.g. "open Chrome, and what else?"). Do not discard the command.
            if commands:
                current_request.set(user_text)
                try:
                    from src.utils.websocket_broadcast import broadcast_message
                    from src.execution.scheduled_steps import step_label
                    for cmd in commands:
                        await broadcast_message("message", {
                            "role": "action",
                            "action": cmd,
                            "label": step_label(cmd),
                            "timestamp": __import__('datetime').datetime.now().isoformat()
                        })
                except Exception as e:
                    logger.error(f"Failed to broadcast actions: {e}")

                # The plan is validated at this point (invalid/unrequested actions
                # were already removed), so it is safe to speak it now.
                speech_task = None
                if source != "web_text" and plan_can_speak_first(
                    commands, intent=intent, response_text=response_text,
                    expecting_followup=bool(expecting_followup), needs_context=needs_context,
                ):
                    spoke_first = True
                    # Do not claim an outcome that is still up to half a minute away.
                    notice = await asyncio.to_thread(live_state.slow_start_notice, commands)
                    spoken = notice or self._spoken_reply(
                        response_text, raw_response, tone, mood=mood_for_reply(intent, response_text))
                    speech_task = asyncio.create_task(self._speak_async(spoken, source=source))
                    await asyncio.sleep(0)
                    await self._broadcast_assistant_message(notice or response_text, source, client_message_id)
                    execution_results = await self._run_plan(self._execute_while_speaking(commands, speech_task))
                else:
                    execution_results = await self._run_plan(self.executor.execute_multiple(commands))
                had_failure = any(not result.get("success", False) for result in execution_results)
                # Saved with the reply, so the chat can show the timer card again after a reload.
                scheduled = [
                    {"id": data["timer_id"], "steps": data.get("steps") or []}
                    for result in execution_results
                    if result.get("command") == "scheduled_command"
                    and isinstance(data := result.get("response_data"), dict) and data.get("timer_id")
                ]
                if scheduled:
                    ai_response["timers"] = scheduled
                for result in execution_results:
                    if not result.get("success", False):
                        logger.warning(
                            "Command failed (%s): %s",
                            result.get("command"),
                            result.get("error") or result.get("response_data"),
                        )
                response_text = self._response_after_execution(response_text, execution_results)

                if len(execution_results) > 1 and any(not result.get("success") for result in execution_results):
                    response_text = await self._localized_failure_reply(
                        llm, user_text, strip_expression(str(ai_response.get("response") or "")),
                        execution_results, response_text,
                    )

                if spoke_first:
                    if notice or had_failure or plan_needs_result_after_ack(commands):
                        # Queue the real outcome (failure reason, or e.g. what a boost actually did)
                        # behind the short acknowledgement already being spoken.
                        await speech_task
                        await self._broadcast_assistant_message(response_text, source, None)
                        await self._speak_async(
                            expressionize(response_text, "failure" if had_failure else mood_for_reply(intent, response_text)),
                            source=source,
                        )
                    # On success nothing more is spoken or broadcast; response_text
                    # stays the verified outcome for history and the return value.
                elif len(execution_results) == 1 and execution_results[0].get("success"):
                    fan_result = execution_results[0]
                    if fan_result.get("command") == "fan_control" and fan_result.get("response_data"):
                        deterministic_fan_response = build_fan_spoken_response(fan_result["response_data"])
                        if deterministic_fan_response:
                            response_text = deterministic_fan_response

            # Present the verified outcome once, after the action has run.
            ai_response["commands"] = commands
            ai_response["response"] = response_text
            if not spoke_first:
                await self._broadcast_assistant_message(response_text, source, client_message_id)

            if source != "web_text" and not spoke_first:
                spoken = self._spoken_reply(
                    response_text, raw_response, tone,
                    mood=mood_for_reply(intent, response_text, failed=had_failure))
                if commands or expecting_followup:
                    await self._speak_async(spoken, source=source)
                else:
                    asyncio.create_task(self._speak_async(spoken, source=source))
            
            # Update context if needed
            if update_context:
                # Remember the validated actions and actual reply, so a
                # rejected plan cannot teach later turns a false capability.
                ai_response = {**ai_response, "commands": commands, "response": response_text}
                context_started_at = time.perf_counter()
                await self.context_manager.update_context(
                    user_message=user_text,
                    ai_response=ai_response
                )
                logger.info("[TIMING] Conversation context save: %.0f ms",
                            (time.perf_counter() - context_started_at) * 1000)
            
            # Let AI decide if we should continue listening
            if expecting_followup:
                logger.info("🔄 AI expects follow-up")
                if source == "local":
                    logger.info("Auto-listening for response on local microphone...")
                    await self._auto_listen_for_followup()
                else:
                    logger.info("Source is web - skipping local microphone auto-listen.")
            else:
                logger.info("✅ Conversation complete - no follow-up expected")
                # Conversation stays active for 5 minutes (Redis TTL handles cleanup)
            
            return response_text
            
        except asyncio.CancelledError:
            logger.info("User message processing cancelled")
            raise
        except Exception as e:
            logger.error(f"Error processing message: {e}", exc_info=True)
            response_text = "Sorry, something went wrong on my end."
            if source != "web_text":
                await self._say(response_text, "apology", source=source)
            return response_text

    async def greet_user(self):
        """Greet the user on startup and synchronize splash speech state."""
        from src.utils.desktop_settings import load_desktop_settings
        from src.utils.startup_state import set_startup_greeting

        greeting = startup_greeting(self.user_name)
        logger.info(f"GREETING: {greeting}")

        await set_startup_greeting("speaking", greeting)
        try:
            desktop_cfg = load_desktop_settings()
            if desktop_cfg.get("start_sound_enabled", True):
                await self.tts.play_sound("startup")
            await self.tts.speak(expressionize(greeting, "greeting"))
        except Exception as e:
            logger.error(f"Error greeting user: {e}")
        finally:
            await set_startup_greeting("done", greeting)


    def _no_context_needed(self, user_text: str, context: dict) -> bool:
        """
        Local heuristic: returns True when the request obviously doesn't need
        system context (running_processes / installed_apps) from the OS.

        When this returns True we skip Pass 1 entirely and send the request
        straight to Pass 2 with needs_context=[], saving one full LLM round
        trip (~300–800 ms depending on model/network).

        Conservative: when in doubt we return False and let Pass 1 decide.
        """
        import re

        # Never skip when the AI is expecting a follow-up answer — that turn
        # may need context to resolve a pending slot (e.g. "close which app?")
        if context.get("expecting_followup") or context.get("pending_clarification"):
            return False

        text = user_text.lower().strip()

        # Patterns that never need OS process / app lists:
        _SIMPLE_PATTERNS = (
            r"^(hi|hello|hey|good (morning|afternoon|evening|night))[\s!?.]*$",
            r"^(thank(s| you)|thanks!?)[\s!?.]*$",
            r"^(how are you|what('s| is) up)[\s!?.]*$",
            r"\b(what('s| is)?\s+the\s+)?(time|date|day|month|year)\b",
            # Fan / oscillation / UPS — all handled by deterministic heuristics already
            r"\b(fan|oscillat|swing|rotate)\b",
            r"\b(turn (on|off) the fan)\b",
            r"\b(ups|power|battery (status|level)?)\b",
            # Timers / alarms / reminders (no app lookup needed)
            r"\b(set (a |an )?(timer|alarm|reminder)|remind me)\b",
            # Volume (system volume, no process lookup)
            r"\b(volume|mute|unmute)\b",
            r"\b(weather|forecast|temperature outside|rain|snow|humid)\b",
            # Jokes / facts / trivia (pure LLM)
            r"\b(tell me (a )?joke|fun fact|trivia|what is|who is|when (was|did|is|are))\b",
            r"\b(calc(ulate)?|how many|convert|what('s| is) \d+)\b",
            # Simple smart home that doesn't need process lists
            r"\b(light(s)?|lamp|dimmer|bulb|switch)\b",
        )

        for pattern in _SIMPLE_PATTERNS:
            if re.search(pattern, text):
                logger.debug(f"[FAST-PATH] Skipping Pass 1 — matched no-context pattern: {pattern!r}")
                return True

        return False


_assistant: Optional[AidenAssistant] = None


async def get_assistant() -> AidenAssistant:
    """Get or create global assistant instance"""
    global _assistant
    if _assistant is None:
        _assistant = AidenAssistant()
    return _assistant


def reset_assistant() -> None:
    global _assistant
    _assistant = None
