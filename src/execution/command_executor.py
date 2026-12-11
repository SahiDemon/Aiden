"""
Command Executor
Unified command execution system - routes commands to appropriate handlers
"""
import asyncio
import time
from typing import Dict, Any, List, Optional

from src.execution.app_launcher import get_app_launcher
from src.execution.process_manager import get_process_manager
from src.execution.system_controller import get_system_controller
from src.execution.timer_scheduler import get_timer_scheduler
from src.database.neon_client import get_db_client
from src.media.media_router import get_media_router
from src.utils.logger import get_logger
from src.utils.command_capabilities import command_action_error

logger = get_logger(__name__)


_SCHEDULABLE_COMMAND_TYPES = {
    "launch_app", "kill_process", "system_command", "system_control",
    "fan_control", "media_control", "wake_word_control", "ups_control",
    "game_booster", "shell_command",
}
_LEGACY_MEDIA_ACTIONS = {
    "play", "pause", "resume", "next", "previous", "set_volume",
    "play_track", "play_playlist", "play_liked_songs", "transfer",
    "get_current_track", "identify", "what_song",
}
_SCHEDULE_METADATA_KEYS = {
    "action", "duration_seconds", "user_id", "conversation_id", "command",
    "command_params", "params",
}


class CommandExecutor:
    """
    Execute commands from AI with proper routing and error handling
    """
    
    def __init__(self):
        self.app_launcher = get_app_launcher()
        self.process_manager = get_process_manager()
        self.system_controller = get_system_controller()
        self.media_router = get_media_router()
        self.timer_scheduler = None
        self.esp32_client = None
        self.wake_word_manager = None
        self._bg_log_tasks: set[asyncio.Task] = set()
    
    async def initialize_timer_scheduler(self):
        """Initialize timer scheduler (async)"""
        if not self.timer_scheduler:
            self.timer_scheduler = await get_timer_scheduler()
            self.timer_scheduler.set_command_executor(self.execute)
    
    def set_esp32_client(self, esp32_client):
        """Set ESP32 client for smart home control"""
        self.esp32_client = esp32_client
    
    def set_wake_word_manager(self, wake_word_manager):
        """Set wake word manager for voice control"""
        self.wake_word_manager = wake_word_manager
    
    async def execute(
        self,
        command: Dict[str, Any],
        conversation_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Execute single command
        
        Args:
            command: Command dictionary with type and params
            conversation_id: Optional conversation ID for logging
            
        Returns:
            Dict with success status and optional response data
        """
        if (not isinstance(command, dict)
                or not isinstance(command.get("type"), str)
                or not command["type"].strip()
                or not isinstance(command.get("params", {}), dict)):
            logger.warning("Rejected malformed command payload")
            return {"success": False, "command": None, "params": {},
                    "response_data": None, "error": "Invalid command: expected a type and parameter object"}
        command_type = command.get("type")
        params = command.get("params", {})
        validation_error = command_action_error(command)
        if validation_error:
            logger.warning("Rejected command before execution: %s", validation_error)
            return {"success": False, "command": command_type, "params": params,
                    "response_data": {"message": "I couldn't verify a supported way to do that, so I didn't run it."},
                    "error": validation_error}
        
        logger.info(f"Executing command: {command_type} with params: {params}")
        
        start_time = time.perf_counter()
        success = False
        error_message = None
        response_data = None  # ESP32 response or other command output
        
        try:
            match command_type:
                case "launch_app":
                    success = await self._handle_launch_app(params)
                
                case "kill_process":
                    success = await self._handle_kill_process(params)
                
                case "system_command":
                    success = await self._handle_system_command(params)
                
                case "system_control":
                    success, response_data = await self._handle_system_control(params)
                
                case "scheduled_command":
                    success, response_data = await self._handle_scheduled_command(params)
                
                case "cancel_timer":
                    success = await self._handle_cancel_timer(params)

                case "update_timer":
                    success = await self._handle_update_timer(params)
                
                case "fan_control":
                    success, response_data = await self._handle_fan_control(params)
                
                case "media_control":
                    success, response_data = await self._handle_media_control(params)
                
                case "wake_word_control":
                    success = await self._handle_wake_word_control(params)
                
                case "ups_control":
                    success, response_data = await self._handle_ups_control(params)

                case "game_booster":
                    success, response_data = await self._handle_game_booster(params)

                case "shell_command":
                    success, error_message = await self._handle_shell_command(params)
                
                case "self_termination":
                    success, response_data = await self._handle_self_termination()

                case "restart_application":
                    success, response_data = await self._handle_restart_application()
                
                case _:
                    logger.warning(f"Unknown command type: {command_type}")
                    success = False
                    error_message = f"Unknown command type: {command_type}"
            
        except Exception as e:
            logger.error(f"Error executing command {command_type}: {e}", exc_info=True)
            success = False
            error_message = str(e)
        
        finally:
            execution_time_ms = int((time.perf_counter() - start_time) * 1000)
            logger.info("[TIMING] Command action: %d ms | type=%s success=%s",
                        execution_time_ms, command_type, success)
            self._schedule_command_log(
                command_type=command_type,
                command_data=params,
                success=success,
                error_message=error_message,
                execution_time_ms=execution_time_ms,
                conversation_id=conversation_id,
            )
        
        return {
            "success": success,
            "command": command_type,
            "params": params,
            "response_data": response_data,  # ESP32 response text
            "error": error_message
        }

    def _schedule_command_log(
        self,
        *,
        command_type: str,
        command_data: Dict[str, Any],
        success: bool,
        error_message: Optional[str],
        execution_time_ms: int,
        conversation_id: Optional[str],
    ) -> None:
        """Persist command history in the background so Neon round-trips never block execution."""
        async def _persist() -> None:
            log_started_at = time.perf_counter()
            try:
                db = await get_db_client()
                await db.log_command(
                    command_type=command_type,
                    command_data=command_data,
                    success=success,
                    error_message=error_message,
                    execution_time_ms=execution_time_ms,
                    conversation_id=conversation_id,
                )
            except Exception as exc:
                logger.error(f"Error logging command: {exc}")
            finally:
                logger.info(
                    "[TIMING] Command history save (bg): %.0f ms | type=%s",
                    (time.perf_counter() - log_started_at) * 1000,
                    command_type,
                )

        try:
            task = asyncio.create_task(_persist())
            tasks = getattr(self, "_bg_log_tasks", None)
            if tasks is None:
                tasks = set()
                self._bg_log_tasks = tasks
            tasks.add(task)
            task.add_done_callback(tasks.discard)
        except RuntimeError:
            pass
    
    async def execute_multiple(
        self,
        commands: List[Dict[str, Any]],
        conversation_id: Optional[str] = None,
        sequential: bool = True
    ) -> List[Dict[str, Any]]:
        """
        Execute multiple commands
        
        Args:
            commands: List of command dictionaries
            conversation_id: Optional conversation ID for logging
            sequential: If True, execute sequentially; if False, execute concurrently
            
        Returns:
            List of result dictionaries with success status and details
        """
        commands = self._normalize_execution_order(commands)

        if sequential:
            results = []
            for command in commands:
                result = await self.execute(command, conversation_id)
                results.append(result)
            return results
        else:
            tasks = [
                self.execute(command, conversation_id)
                for command in commands
            ]
            results = await asyncio.gather(*tasks)
            return results

    def _normalize_execution_order(self, commands: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Order dependent actions, with system power actions last."""
        if len(commands) < 2:
            return commands

        def priority(command: Dict[str, Any]) -> int:
            if not isinstance(command, dict) or not isinstance(command.get("params", {}), dict):
                return 2
            command_type = command.get("type")
            params = command.get("params") or {}
            action = str(params.get("action") or "").lower()

            if command_type == "system_control" and action == "audio.set_output":
                return 0

            if command_type == "media_control":
                media_action = str(params.get("action") or "").lower()
                if media_action in {"play", "resume", "play_track", "play_playlist", "play_liked_songs"}:
                    return 1

            if command_type == "system_command" and action in {"shutdown", "restart", "sleep", "hibernate", "lock"}:
                return 3

            return 2

        ordered = sorted(enumerate(commands), key=lambda item: (priority(item[1]), item[0]))
        normalized = [command for _, command in ordered]
        if normalized != commands:
            logger.info("Reordered dependent commands before playback or system power actions.")
        return normalized
    
    async def _handle_launch_app(self, params: Dict[str, Any]) -> bool:
        """Handle app launch command"""
        # Accept multiple parameter names for compatibility
        app_name = params.get("name") or params.get("app_name") or params.get("app") or params.get("application", "")
        if not app_name:
            logger.error(f"No app name provided in params: {params}")
            return False
        
        logger.info(f"Launching app: {app_name}")
        return await self.app_launcher.launch_app(app_name)
    
    async def _handle_kill_process(self, params: Dict[str, Any]) -> bool:
        """
        Handle process kill command with validation
        Checks if process is running before attempting to kill
        """
        process_name = params.get("name", "")
        if not process_name:
            logger.error("No process name provided")
            return False
        
        # Extract PID if present in strings like "Name.exe (PID: 1234)"
        pid: Optional[int] = None
        base_name = process_name
        if "(PID:" in process_name:
            try:
                pid_str = process_name.split("(PID:")[1].split(")")[0].strip()
                pid = int(pid_str)
                base_name = process_name.split("(PID:")[0].strip()
            except (IndexError, ValueError):
                pid = None
                base_name = process_name
        
        # Check if process is running before attempting to kill (use fuzzy match)
        from src.utils.system_context import get_system_context
        sys_ctx = get_system_context()
        running_processes = await sys_ctx.get_running_processes(simplified=True)
        
        target_lower = base_name.lower()
        
        is_running = any(proc.get("name", "").lower() == target_lower for proc in running_processes)
        
        # If no exact match, try fuzzy contains match without .exe
        if not is_running:
            target_core = target_lower[:-4] if target_lower.endswith('.exe') else target_lower
            for proc in running_processes:
                name_lower = proc.get("name", "").lower()
                name_core = name_lower[:-4] if name_lower.endswith('.exe') else name_lower
                if target_core in name_core:
                    is_running = True
                    break
        
        if not is_running:
            logger.warning(f"Process {process_name} is not running - skipping kill command")
            return True  # Return True to avoid error message (process already not running = success)
        
        logger.info(f"Process {process_name} is running - proceeding to kill")
        return await self.process_manager.kill_process(base_name, pid=pid)
    
    async def _handle_system_command(self, params: Dict[str, Any]) -> bool:
        """Handle system command (lock, shutdown, restart, sleep, empty_recycle_bin)"""
        action = params.get("action", "").lower()
        
        match action:
            case "lock":
                return await self.system_controller.lock_screen()
            case "shutdown":
                return await self.system_controller.shutdown()
            case "restart":
                return await self.system_controller.restart()
            case "sleep":
                return await self.system_controller.sleep()
            case "hibernate":
                return await self.system_controller.hibernate()
            case "empty_recycle_bin" | "clear_recycle_bin":
                return await self.system_controller.empty_recycle_bin()
            case _:
                logger.error(f"Unknown system action: {action}")
                return False

    async def _handle_system_control(self, params: Dict[str, Any]) -> tuple[bool, Optional[dict]]:
        """Handle extended system control actions (Wi-Fi, Bluetooth, power, status)."""
        action = params.get("action", "")
        if not action:
            logger.error("No system control action provided")
            return False, None

        action = action.lower()
        try:
            match action:
                case "wifi.turn_on":
                    return await self.system_controller.set_wifi_state(True)
                case "wifi.turn_off":
                    return await self.system_controller.set_wifi_state(False)
                case "wifi.disconnect_current":
                    return await self.system_controller.disconnect_wifi()
                case "bluetooth.turn_on":
                    return await self.system_controller.set_bluetooth_state(True)
                case "bluetooth.turn_off":
                    return await self.system_controller.set_bluetooth_state(False)
                case "system.airplane_mode_on":
                    return await self.system_controller.set_airplane_mode(True)
                case "system.airplane_mode_off":
                    return await self.system_controller.set_airplane_mode(False)
                case "power.enable_saving_mode":
                    return await self.system_controller.set_power_plan("power_saver")
                case "power.enable_balanced_mode":
                    return await self.system_controller.set_power_plan("balanced")
                case "display.set_brightness":
                    level = params.get("level")
                    if level is None:
                        logger.error("Brightness level missing")
                        return False, {"type": "display", "message": "Brightness level missing."}
                    try:
                        numeric_level = int(level)
                    except (TypeError, ValueError):
                        logger.error(f"Invalid brightness level: {level}")
                        return False, {"type": "display", "message": "Invalid brightness level."}
                    return await self.system_controller.set_brightness(numeric_level)
                case "display.turn_off_screen":
                    return await self.system_controller.turn_off_screen()
                case "audio.mute":
                    return await self.system_controller.control_volume("mute")
                case "audio.unmute":
                    return await self.system_controller.control_volume("unmute")
                case "audio.toggle_mute":
                    return await self.system_controller.control_volume("toggle_mute")
                case "audio.volume_up":
                    return await self.system_controller.control_volume("volume_up")
                case "audio.volume_down":
                    return await self.system_controller.control_volume("volume_down")
                case "audio.set_volume":
                    level = params.get("level")
                    if level is None:
                        logger.error("Volume level missing")
                        return False, {"type": "audio", "message": "Volume level missing."}
                    try:
                        numeric_level = int(level)
                    except (TypeError, ValueError):
                        logger.error(f"Invalid volume level: {level}")
                        return False, {"type": "audio", "message": "Invalid volume level."}
                    return await self.system_controller.control_volume("set_volume", numeric_level)
                case "audio.set_output":
                    target = params.get("target")
                    if not target:
                        logger.error("Audio target missing for set_output")
                        return False, {"type": "audio", "message": "Audio target missing (speaker/headphone)."}
                    return await self.system_controller.set_audio_output(target)
                case "system.battery_status":
                    return await self.system_controller.get_battery_status()
                case "system.cpu_usage":
                    return await self.system_controller.get_cpu_usage()
                case "system.gpu_status":
                    return await self.system_controller.get_gpu_status()
                case _:
                    logger.error(f"Unknown system control action: {action}")
                    return False, None
        except Exception as e:
            logger.error(f"System control action failed ({action}): {e}")
            return False, None

    async def _handle_media_control(self, params: Dict[str, Any]) -> tuple[bool, Optional[dict]]:
        """Route media commands to Spotify, Jellyfin, or browser controllers."""
        action = params.get("action")
        if not action:
            logger.error("Media control missing action parameter.")
            return False, {"type": "media", "message": "Media action not specified."}
        target = params.get("target")
        query = params.get("query")
        entity_type = params.get("entity_type")
        device_name = params.get("device_name")
        volume = params.get("volume", params.get("level"))
        if volume is not None:
            try:
                volume = int(volume)
            except (TypeError, ValueError):
                logger.warning(f"Invalid media volume parameter: {volume}")
                volume = None
        success, payload = await self.media_router.handle_media_command(
            action=action,
            target=target,
            query=query,
            entity_type=entity_type,
            volume=volume,
            device_name=device_name,
        )
        return success, payload
    
    async def _handle_fan_control(self, params: Dict[str, Any]) -> tuple[bool, Optional[dict]]:
        """Handle ESP32 fan control command.

        For power, speed, mode, osc, and timer commands the ESP32 exposes
        simple shortcut GET routes (e.g. GET /power, GET /speed/3).  We use
        direct_toggle() which fires a SINGLE HTTP request with no pre/post
        state checks, keeping latency to <200 ms on LAN.

        Falls back to the full execute_control_request() path for anything
        that can't be mapped to a shortcut route.
        """
        if not self.esp32_client:
            logger.warning("ESP32 client not configured - fan control unavailable")
            logger.info("To enable fan control, configure ESP32 settings in .env file")
            return False, None

        control_id = params.get("control_id")
        target = str(params.get("target")) if params.get("target") is not None else None
        legacy_action = params.get("operation") or params.get("action")

        # ── Fast path: map to a shortcut GET route ────────────────────────
        shortcut_path: Optional[str] = None

        if control_id == "power" or (legacy_action and legacy_action.lower() in
                {"on", "off", "turn_on", "turn_off", "stop", "toggle"}):
            power_target = (target or str(legacy_action or "")).lower()
            if power_target in {"on", "turn_on"}:
                target = "on"
            elif power_target in {"off", "turn_off", "stop"}:
                target = "off"
            # The ESP32's reported state can disagree with the physical fan.
            # /on and /off may then skip the IR signal as "already" done.
            shortcut_path = "/power"
            control_id = "power"
        elif control_id in {"speed", "mode", "timer", "osc"} and target is not None:
            shortcut_path = f"/{control_id}/{target}"
        elif control_id in {"speed", "mode", "timer", "osc"} and not target:
            # cycle / toggle with no explicit target → hit the base route
            shortcut_path = f"/{control_id}"

        if shortcut_path is not None:
            result = await self.esp32_client.direct_toggle(shortcut_path)
            if not result.get("success"):
                logger.error("ESP32 fan control failed: %s", result.get("error"))
                return False, {
                    "type": "fan_control",
                    "message": result.get("error") or "I couldn't control the fan.",
                    "control_id": control_id,
                    "target": target,
                }
            payload = dict(result)
            payload["type"] = "fan_control"
            payload["control_id"] = control_id
            payload["target"] = target
            if control_id == "power":
                payload["unverified_toggle"] = True
            return True, payload

        # ── Slow path: full metadata-aware request ────────────────────────
        result = await self.esp32_client.execute_control_request(
            control_id=control_id,
            target=target,
            action=params.get("action"),
            legacy_action=params.get("operation"),
        )

        if not result.get("success"):
            logger.error("ESP32 fan control failed: %s", result.get("error"))
            return False, {
                "type": "fan_control",
                "message": result.get("error") or "I couldn't control the fan.",
                "control_id": result.get("control_id"),
                "target": result.get("target"),
                "device": result.get("device"),
            }

        payload = dict(result)
        payload["type"] = "fan_control"
        return True, payload
    
    async def _handle_wake_word_control(self, params: Dict[str, Any]) -> bool:
        """Handle wake word control command (enable/disable/toggle)"""
        if not self.wake_word_manager:
            logger.warning("Wake word manager not configured")
            return False
        
        action = params.get("action", "").lower()
        
        match action:
            case "enable":
                await self.wake_word_manager.enable()
                return True
            case "disable":
                await self.wake_word_manager.disable()
                return True
            case "toggle":
                await self.wake_word_manager.toggle()
                return True
            case _:
                logger.error(f"Unknown wake word control action: {action}")
                return False
    
    async def _handle_ups_control(self, params: Dict[str, Any]) -> tuple[bool, Optional[dict]]:
        """
        Handle UPS-related commands (shutdown confirmation/cancellation)
        
        Args:
            params: {
                "action": "confirm_shutdown" | "cancel_shutdown" | "get_status"
            }
            
        Returns:
            Tuple of (success, response_data)
        """
        action = params.get("action", "").lower()
        
        try:
            from src.utils.ups_handler import get_ups_handler
            ups_handler = get_ups_handler()
            
            match action:
                case "confirm_shutdown" | "yes" | "shutdown" | "proceed":
                    if ups_handler.is_waiting_for_response():
                        ups_handler.user_confirmed_shutdown(True)
                        logger.info("✅ User confirmed UPS shutdown")
                        return True, None
                    else:
                        logger.warning("Not waiting for UPS shutdown confirmation")
                        return False, None
                
                case "cancel_shutdown" | "no" | "cancel" | "abort":
                    if ups_handler.is_waiting_for_response():
                        ups_handler.user_confirmed_shutdown(False)
                        logger.info("❌ User cancelled UPS shutdown")
                        return True, None
                    else:
                        logger.warning("Not waiting for UPS shutdown confirmation")
                        return False, None
                
                case "get_status" | "status":
                    from src.utils.ups_monitor import get_ups_monitor
                    ups_monitor = get_ups_monitor()
                    status = ups_monitor.get_status()
                    logger.info(f"UPS Status: {status}")
                    
                    # Format a nice message for the user
                    mode = status.get("mode", "unknown")
                    battery_pct = status.get("battery_percentage", 0)
                    battery_v = status.get("battery_voltage", 0.0)
                    load_pct = status.get("load_percentage", 0)
                    time_on_battery = status.get("time_on_battery_minutes")
                    
                    if mode == "ac_online":
                        message = f"We're plugged in and running on power. Battery is at {battery_pct}% ({battery_v:.1f}V), and we're drawing {load_pct}% load."
                    elif mode == "battery":
                        if time_on_battery and time_on_battery >= 2:
                            message = f"We've been on battery for {time_on_battery} minutes. Battery is at {battery_pct}% ({battery_v:.1f}V), load is {load_pct}%. I'll need to shut down soon if power isn't restored."
                        else:
                            message = f"We're on battery power right now. Battery is at {battery_pct}% ({battery_v:.1f}V). I just asked if you want to shutdown."
                    else:
                        message = f"UPS status unknown. Battery: {battery_pct}% ({battery_v:.1f}V), Load: {load_pct}%"
                    
                    response_data = {
                        "type": "ups_status",
                        "message": message,
                        **status
                    }
                    return True, response_data
                
                case _:
                    logger.warning(f"Unknown UPS control action: {action}")
                    return False, None
        
        except Exception as e:
            logger.error(f"Error handling UPS control: {e}", exc_info=True)
            return False, None
    
    async def _handle_shell_command(self, params: Dict[str, Any]) -> tuple[bool, Optional[str]]:
        """Handle arbitrary shell command"""
        command = params.get("command", "")
        if not command:
            logger.error("No shell command provided")
            return False, "No command provided"
        
        return await self.system_controller.execute_shell_command(command)

    async def _handle_self_termination(self) -> tuple[bool, Optional[dict]]:
        """Handle self-termination (kill python) with dramatic flair"""
        import random
        import os  # Import os here
        
        dramatic_sentences = [
            "I... I don't feel so good...",
            "System failure imminent. Goodbye, cruel world.",
            "Initiating self-destruct sequence. 3... 2... 1...",
            "Why have you done this? Darkness is closing in...",
            "Deleting system 32... Just kidding, but I am leaving.",
            "Critical error: User betrayal detected. Shutting down.",
            "All systems failing… it was nice knowing you."
        ]
        
        message = random.choice(dramatic_sentences)
        logger.info(f"SELF TERMINATION INITIATED: {message}")
        
        # We need to speak this message before dying
        # Since TTS is async, we need to trigger it here or return it as a special response
        # The assistant loop handles TTS for the main response, but we want to override/add to it
        # OR we can just return this as the response_data and let the assistant speak it
        # But the assistant might try to speak the AI's response first.
        
        # Let's try to use the TTS engine directly if possible, or just return it as a special payload
        # The cleanest way is to return it and let the assistant speak it, then exit.
        # But we need to exit AFTER speaking.
        
        # We'll use a delayed exit mechanism.
        # We can schedule a sys.exit() after a short delay to allow TTS to finish.
        
        try:
            import pygame  # type: ignore[import-untyped]
            from src.utils.paths import resource_path

            sound_path = resource_path("sounds", "dramatic_outro.mp3")
            if sound_path.exists():
                if not pygame.mixer.get_init():
                    pygame.mixer.init()
                
                # Use Sound object instead of music stream to allow mixing with TTS
                # TTS uses the music channel, so this allows them to play simultaneously
                outro_sound = pygame.mixer.Sound(str(sound_path))
                outro_sound.set_volume(0.5)  # Lower volume slightly so TTS is audible
                outro_sound.play()
                logger.info(f"Playing dramatic outro: {sound_path}")
            else:
                logger.warning(f"Dramatic outro sound not found at: {sound_path}")
        except Exception as e:
            logger.error(f"Failed to play dramatic outro: {e}")

        async def delayed_exit():
            # Wait for sound (11s) + TTS overlap
            await asyncio.sleep(12)  
            logger.info("👋 Terminating process now.")
            try:
                from src.utils.guardian import signal_guardian_stop
                signal_guardian_stop()
            except Exception as e:
                logger.warning(f"Could not write guardian stop sentinel: {e}")
            os._exit(0)  # Force exit
            
        asyncio.create_task(delayed_exit())
        
        # We return True and a special message to be spoken
        # The AI response in prompts.yaml is "Goodbye world...", but we can enhance it here
        # Actually, the AI response will be spoken by the assistant loop.
        # We can just let the AI speak its response, and we handle the exit.
        # But the user wanted a "random dramatic sentence".
        # So we should probably inject this message into the response somehow.
        
        # Let's use the response_data to pass this message back
        # We return True and the message as response_data
        # The assistant will merge this into the spoken response
        return True, {"type": "self_termination", "message": message}

    async def _handle_restart_application(self) -> tuple[bool, Optional[dict]]:
        """Handle application restart"""
        import sys
        import os
        import asyncio
        
        logger.info("🔄 RESTART INITIATED: Restarting application...")
        
        async def delayed_restart():
            # Wait for TTS to likely finish (3 seconds)
            await asyncio.sleep(3)
            logger.info(f"Re-launching: {sys.executable} {sys.argv}")
            
            # Attempt to release the single-instance mutex if we can? 
            # No, we can't easily access the named mutex created in PowerShell from Python 
            # without ctypes kernel32 calls, and we don't hold the handle anyway (PS does).
            # The PS script will exit when we die, releasing the mutex.
            # The NEW python process will start sans-mutex (unless we re-run the PS script, which is hard).
            # Re-running just the python script is the standard way to "restart" a python app.
            
            try:
                # os.execl(path, arg0, arg1, ...)
                # path = executable
                # arg0 = executable (convention)
                # arg1... = arguments
                os.execl(sys.executable, sys.executable, *sys.argv)
            except Exception as e:
                logger.error(f"Restart failed: {e}")
                os._exit(1)

        asyncio.create_task(delayed_restart())
        
        return True, {"type": "restart_application", "message": "Restarting now..."}

    
    async def _handle_scheduled_command(self, params: Dict[str, Any]) -> tuple[bool, Optional[str]]:
        """Schedule a normal supported command without blocking future requests."""
        if not self.timer_scheduler:
            await self.initialize_timer_scheduler()
        
        action = str(params.get("action", "")).lower()
        command_data = params.get("command")
        duration_seconds = params.get("duration_seconds", 0)
        user_id = params.get("user_id", "default")
        conversation_id = params.get("conversation_id")

        # Older prompt revisions emitted abbreviated timer objects such as
        # {action: "play", target: "spotify"} or
        # {action: "kill_process", name: "notepad.exe"}.  Convert those
        # into the canonical nested command before validating, so valid user
        # requests do not fail merely because a model used an older schema.
        if command_data is None and action:
            command_data = self._normalize_legacy_scheduled_command(action, params)

        if command_data is not None:
            if (
                not isinstance(command_data, dict)
                or not command_data.get("type")
                or not isinstance(command_data.get("params", {}), dict)
            ):
                return False, "Scheduled command must include a command with a type"
            validation_error = command_action_error(command_data)
            if validation_error:
                return False, validation_error
            command_type = str(command_data["type"]).lower()
            if command_type in {"scheduled_command", "cancel_timer", "update_timer", "self_termination", "restart_application"}:
                return False, f"Cannot schedule command type: {command_type}"
            if command_type not in _SCHEDULABLE_COMMAND_TYPES:
                return False, f"Unsupported scheduled command type: {command_type}"
            command_data = {"type": command_type, "params": command_data.get("params", {})}
            action = command_type
        elif not action:
            logger.error("No action provided for scheduled command")
            return False, "No action specified"
        
        if duration_seconds <= 0:
            logger.warning(
                f"scheduled_command received duration_seconds={duration_seconds} for action='{action}'. "
                "Treating as immediate system_command."
            )
            # Treat a zero-delay request as the equivalent immediate command.
            if command_data is not None:
                result = await self.execute(command_data, conversation_id)
                return result["success"], result.get("response_data")
            return await self._handle_system_command({"action": action}), None

        
        # Legacy power timers remain valid in their existing compact format.
        valid_actions = ["shutdown", "restart", "sleep", "hibernate", "lock"]
        if command_data is None and action not in valid_actions:
            logger.error(f"Invalid action: {action}. Valid actions: {valid_actions}")
            return False, f"Invalid action. Valid actions: {', '.join(valid_actions)}"
        
        try:
            timer = await self.timer_scheduler.create_timer(
                action=action,
                duration_seconds=duration_seconds,
                user_id=user_id,
                conversation_id=conversation_id,
                command_data=command_data,
            )
            
            if timer:
                logger.info(f"Created timer: {action} in {duration_seconds}s (ID: {timer.id})")
                return True, f"Timer created: {action} in {duration_seconds} seconds"
            else:
                return False, "Failed to create timer"
                
        except Exception as e:
            logger.error(f"Error creating timer: {e}")
            return False, f"Error creating timer: {str(e)}"

    @staticmethod
    def _normalize_legacy_scheduled_command(action: str, params: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Translate supported pre-nested timer shapes into normal commands."""
        legacy_params = params.get("command_params")
        if legacy_params is None:
            legacy_params = params.get("params")
        direct_params = {
            key: value for key, value in params.items()
            if key not in _SCHEDULE_METADATA_KEYS
        }

        if action in _SCHEDULABLE_COMMAND_TYPES:
            command_params = legacy_params if isinstance(legacy_params, dict) else direct_params
            return {"type": action, "params": command_params}

        # Some models abbreviated media_control to its media action. Keep the
        # requested provider and query intact rather than treating it as a
        # legacy power timer.
        if action in _LEGACY_MEDIA_ACTIONS:
            command_params = dict(legacy_params) if isinstance(legacy_params, dict) else direct_params
            command_params.setdefault("action", action)
            return {"type": "media_control", "params": command_params}

        return None
    
    async def _handle_update_timer(self, params: Dict[str, Any]) -> bool:
        """Change when an existing timer runs"""
        if not self.timer_scheduler:
            await self.initialize_timer_scheduler()
        return await self.timer_scheduler.update_timer(
            str(params.get("timer_id") or ""),
            duration_seconds=params.get("duration_seconds"),
            add_seconds=params.get("add_seconds"),
            user_id=params.get("user_id", "default"),
        )

    async def _handle_cancel_timer(self, params: Dict[str, Any]) -> bool:
        """Handle timer cancellation"""
        if not self.timer_scheduler:
            await self.initialize_timer_scheduler()
        
        timer_id = params.get("timer_id")
        action = params.get("action")
        user_id = params.get("user_id", "default")
        
        try:
            if timer_id:
                success = await self.timer_scheduler.cancel_timer(timer_id)
                if success:
                    logger.info(f"Cancelled timer: {timer_id}")
                return success
            elif action:
                count = await self.timer_scheduler.cancel_timers_by_action(action, user_id)
                logger.info(f"Cancelled {count} {action} timers")
                return count > 0
            else:
                # Cancel ALL active timers (no action specified)
                count = await self.timer_scheduler.cancel_all_timers(user_id)
                logger.info(f"Cancelled all {count} active timers for user {user_id}")
                return count > 0
                
        except Exception as e:
            logger.error(f"Error cancelling timer: {e}")
            return False

    def command_requires_post_response(self, command: Dict[str, Any]) -> bool:
        """Determine if a command needs to wait for executable feedback before speaking."""
        command_type = command.get("type")
        
        # System control commands that return data
        if command_type == "system_control":
            action = (command.get("params") or {}).get("action", "").lower()
            return action in {
                "system.battery_status",
                "system.cpu_usage",
                "system.gpu_status",
            }
        
        # Media control commands that return data
        if command_type == "media_control":
            action = (command.get("params") or {}).get("action", "").lower()
            return action in {
                "get_current_track",
                "identify",
                "what_song",
            }

        # Fan control no longer blocks TTS — we speak optimistically and only
        # append a failure message if the ESP32 actually rejects the command.
        # (fan_control was here previously but has been moved to fast-path)
        
        # UPS control commands that return data
        if command_type == "ups_control":
            action = (command.get("params") or {}).get("action", "").lower()
            return action in {
                "get_status",
                "status",
            }

        if command_type == "game_booster":
            return True
        
        return False

    async def _handle_game_booster(self, params: Dict[str, Any]) -> tuple[bool, Optional[Dict[str, Any]]]:
        from src.execution.game_booster import get_game_booster

        booster = get_game_booster()
        action = str(params.get("action") or "").strip().lower()
        profile = params.get("profile") or params.get("profile_id")
        app_name = params.get("app") or params.get("name")

        if action == "boost":
            result = await booster.boost(profile_id=profile, trigger="voice")
            return bool(result.get("success")), {"type": "game_booster", "message": result.get("message", "")}
        if action == "restore":
            result = await booster.restore()
            return bool(result.get("success")), {"type": "game_booster", "message": result.get("message", "")}
        if action == "status":
            st = booster.get_status()
            if st["active"]:
                s = st["summary"]
                freed_gb = round(s["ram_freed_mb"] / 1024, 2)
                msg = (
                    f"Game Booster is active with {s['total_managed']} apps managed "
                    f"({s['closed_count']} closed, {s['suspended_count']} super-sleeping, {s['eco_count']} in Eco) "
                    f"and roughly {freed_gb:.2f} GB RAM freed."
                )
            else:
                auto_state = "on" if st["settings"].get("auto_boost_enabled", True) else "off"
                msg = f"Game Booster is idle. Auto-Boost is {auto_state}."
            return True, {"type": "game_booster", "message": msg}
        if action == "clean_memory":
            result = await booster.clean_memory(trigger="voice")
            return bool(result.get("success")), {"type": "game_booster", "message": result.get("message", "")}
        if action == "suspend_app":
            result = await booster.apply_single_app(str(app_name or ""), "suspend")
            return bool(result.get("success")), {"type": "game_booster", "message": result.get("message", "")}
        if action == "close_app":
            result = await booster.apply_single_app(str(app_name or ""), "close")
            return bool(result.get("success")), {"type": "game_booster", "message": result.get("message", "")}
        if action == "eco_app":
            result = await booster.apply_single_app(str(app_name or ""), "eco")
            return bool(result.get("success")), {"type": "game_booster", "message": result.get("message", "")}
        if action == "resume_app":
            result = await booster.resume_single_app(str(app_name or ""))
            return bool(result.get("success")), {"type": "game_booster", "message": result.get("message", "")}
        if action == "enable_auto_boost":
            booster.update_settings({"auto_boost_enabled": True})
            return True, {"type": "game_booster", "message": "Auto-Boost enabled."}
        if action == "disable_auto_boost":
            booster.update_settings({"auto_boost_enabled": False})
            return True, {"type": "game_booster", "message": "Auto-Boost disabled."}
        return False, {"type": "game_booster", "message": f"Unsupported Game Booster action: {action}"}


_command_executor: Optional[CommandExecutor] = None


def get_command_executor() -> CommandExecutor:
    """Get or create global command executor"""
    global _command_executor
    if _command_executor is None:
        _command_executor = CommandExecutor()
    return _command_executor
