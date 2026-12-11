"""
System Tray Application
Unified tray app that runs hidden in background
"""
import webbrowser
from pathlib import Path
from typing import Optional
import pystray
from PIL import Image, ImageDraw

from src.utils.config import get_settings
from src.utils.elevation import open_url
from src.utils.logger import get_logger

logger = get_logger(__name__)

# Sentinel file path — when this file exists the guardian will NOT restart Aiden.
# Written here (tray exit) so intentional shutdowns are respected.
_GUARDIAN_SENTINEL = Path(__file__).resolve().parent.parent / "temp" / ".guardian_stop"


def _signal_guardian_stop() -> None:
    """Write the guardian sentinel file to prevent auto-restart on clean exit."""
    try:
        _GUARDIAN_SENTINEL.parent.mkdir(parents=True, exist_ok=True)
        _GUARDIAN_SENTINEL.touch()
        logger.info(f"Guardian sentinel written: {_GUARDIAN_SENTINEL}")
    except Exception as exc:
        logger.warning(f"Could not write guardian sentinel: {exc}")


class AidenTrayApp:
    """
    System tray application for Aiden
    Provides menu access to dashboard, settings, and exit
    """
    
    def __init__(
        self,
        on_exit_callback: Optional[callable] = None,
        wake_word_manager=None,
        event_loop=None,
        on_restart_callback: Optional[callable] = None,
    ):
        """
        Initialize tray app
        
        Args:
            on_exit_callback: Function to call when exiting
            wake_word_manager: Wake word manager for toggle functionality
            event_loop: Main asyncio event loop for running coroutines
        """
        self.settings = get_settings()
        self.on_exit_callback = on_exit_callback
        self.on_restart_callback = on_restart_callback
        self.wake_word_manager = wake_word_manager
        self.event_loop = event_loop
        self.icon = None
        
        logger.info("Tray app initialized")
    
    def create_icon(self) -> Image.Image:
        """Load the Aiden icon for the tray"""
        from src.utils.paths import app_root

        root = app_root()
        icon_paths = [
            root / "desktop" / "src-tauri" / "icons" / "icon.png",
            root / "dashboard" / "public" / "icon.png",
            root / "dashboard" / "build" / "icon.png",
        ]
        
        for icon_path in icon_paths:
            if icon_path.exists():
                try:
                    logger.info(f"Loading tray icon from: {icon_path}")
                    return Image.open(icon_path)
                except Exception as e:
                    logger.warning(f"Failed to load icon from {icon_path}: {e}")
        
        # Fallback: Create a simple icon if file not found
        logger.warning("Icon file not found, using fallback")
        width = 64
        height = 64
        image = Image.new('RGB', (width, height), color=(52, 152, 219))  # Blue
        
        # Draw a simple "A" for Aiden
        draw = ImageDraw.Draw(image)
        draw.text((20, 15), "A", fill=(255, 255, 255))
        
        return image
    
    def build_menu(self):
        """Build the tray menu based on current settings and state."""
        wake_word_enabled = self.get_wake_word_state()
        status_text = "Disable Wake Word" if wake_word_enabled else "Enable Wake Word"
        booster_active, freed_mb = self.get_booster_state()
        boost_label = (
            f"Restore Apps ({round(freed_mb / 1024, 1)} GB freed)"
            if booster_active and freed_mb >= 100
            else ("Restore Apps" if booster_active else "Boost PC (Game Mode)")
        )

        items = [
            pystray.MenuItem("Open Dashboard", self.open_dashboard),
            pystray.MenuItem(boost_label, self.toggle_game_booster),
            pystray.MenuItem(status_text, self.toggle_wake_word),
            pystray.MenuItem("Settings", self.open_settings),
        ]

        if self.settings.app.tray_show_restart:
            items.append(pystray.MenuItem("Restart Aiden", self.restart_app))

        items.extend([
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Exit Aiden", self.exit_app),
        ])

        return pystray.Menu(*items)

    def open_dashboard(self, icon, item):
        """Open the dashboard in browser"""
        try:
            import os
            host = "localhost" if self.settings.api.host == "0.0.0.0" else self.settings.api.host
            protocol = "https" if os.path.exists("key.pem") else "http"
            url = f"{protocol}://{host}:{self.settings.api.port}"
            logger.info(f"Opening dashboard: {url}")
            open_url(url)
        except Exception as e:
            logger.error(f"Error opening dashboard: {e}")
    
    def open_settings(self, icon, item):
        """Open settings (future implementation)"""
        logger.info("Settings clicked (not implemented yet)")
    
    def toggle_wake_word(self, icon, item):
        """Toggle wake word listening on/off"""
        try:
            if not self.wake_word_manager:
                logger.error("Wake word manager not available")
                return
            
            if not self.event_loop:
                logger.error("Event loop not available")
                return
            
            import asyncio
            future = asyncio.run_coroutine_threadsafe(
                self.wake_word_manager.toggle(),
                self.event_loop
            )
            
            try:
                new_state = future.result(timeout=10)
                logger.info(f"Wake word toggled: {'ENABLED' if new_state else 'DISABLED'}")
                
                self.update_menu(icon)
            except TimeoutError:
                logger.error("Wake word toggle timed out")
            except Exception as e:
                logger.error(f"Error waiting for toggle result: {e}", exc_info=True)
                
        except Exception as e:
            logger.error(f"Error toggling wake word from tray: {e}", exc_info=True)
    
    def get_wake_word_state(self) -> bool:
        """Get current wake word state"""
        if self.wake_word_manager:
            return self.wake_word_manager.get_state()
        return True  # Default to enabled

    def get_booster_state(self) -> tuple[bool, float]:
        try:
            from src.execution.game_booster import get_game_booster
            status = get_game_booster().get_status()
            return bool(status.get("active")), float(status.get("summary", {}).get("ram_freed_mb", 0.0))
        except Exception:
            return False, 0.0

    def toggle_game_booster(self, icon, item):
        """Toggle Game Booster boost / restore from the system tray."""
        try:
            if not self.event_loop:
                logger.error("Event loop not available")
                return
            import asyncio
            from src.execution.game_booster import get_game_booster

            booster = get_game_booster()
            active = booster.get_status().get("active")
            coro = booster.restore() if active else booster.boost(trigger="tray")
            future = asyncio.run_coroutine_threadsafe(coro, self.event_loop)
            future.result(timeout=15)
            self.update_menu(icon)
        except Exception as e:
            logger.error(f"Error toggling Game Booster from tray: {e}", exc_info=True)
    
    def update_menu(self, icon=None):
        """Update the tray menu"""
        if icon is None:
            icon = self.icon
        
        if icon is None:
            logger.warning("Cannot update menu: icon not initialized")
            return
        
        icon.menu = self.build_menu()
        logger.debug("Tray menu updated")

    def restart_app(self, icon, item):
        """Restart the application from the tray."""
        logger.info("Restart requested from tray")

        icon.stop()

        if self.on_restart_callback:
            self.on_restart_callback()
        elif self.on_exit_callback:
            self.on_exit_callback()

    def exit_app(self, icon, item):
        """Exit the application"""
        logger.info("Exit requested from tray")

        # Tell the guardian this is an intentional exit — do NOT restart.
        _signal_guardian_stop()

        icon.stop()
        
        if self.on_exit_callback:
            self.on_exit_callback()
    
    def run(self):
        """Run the tray app (blocks until exit)"""
        try:
            menu = self.build_menu()
            
            self.icon = pystray.Icon(
                "aiden",
                self.create_icon(),
                "Aiden AI Assistant",
                menu
            )
            
            logger.info("Starting tray icon...")
            
            # Run (blocks)
            self.icon.run()
            
        except Exception as e:
            logger.error(f"Tray app error: {e}", exc_info=True)
            raise


def run_tray_app(
    on_exit_callback: Optional[callable] = None,
    wake_word_manager=None,
    event_loop=None,
    on_restart_callback: Optional[callable] = None,
):
    """
    Run the tray app
    This function blocks until the app exits
    
    Args:
        on_exit_callback: Function to call when exiting
        wake_word_manager: Wake word manager for toggle functionality
        event_loop: Main asyncio event loop for running coroutines
    """
    app = AidenTrayApp(on_exit_callback, wake_word_manager, event_loop, on_restart_callback)
    app.run()


