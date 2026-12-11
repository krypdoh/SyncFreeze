import pystray
from pystray import MenuItem, Menu

from syncfreeze.icon import load_app_icon, load_paused_icon


class SyncFreezeTray:
    """System tray icon for SyncFreeze."""

    def __init__(self, app):
        """
        Args:
            app: The main App instance (provides timer_mgr, config, pause/resume methods).
        """
        self.app = app
        self._icon = None

    def start(self):
        """Create and run the tray icon (blocking)."""
        self._icon = pystray.Icon(
            "SyncFreeze",
            icon=self._get_current_icon(),
            title="SyncFreeze - File Sync Pause Utility",
            menu=self._build_menu(),
        )
        self._icon.run(setup=self._on_setup)

    def stop(self):
        """Stop the tray icon."""
        if self._icon:
            self._icon.stop()

    def update(self):
        """Refresh icon and menu state."""
        if self._icon:
            self._icon.icon = self._get_current_icon()
            self._icon.update_menu()

    def notify(self, message, title="SyncFreeze"):
        """Show a balloon notification."""
        if self._icon and self.app.config.get("notifications_enabled", True):
            self._icon.notify(message, title)

    def _on_setup(self, icon):
        """Called after tray icon is visible. Start background services."""
        icon.visible = True
        self.app.on_tray_ready()

    def _get_current_icon(self):
        """Return the tray icon, with a blue glow when any service is paused."""
        if self.app.timer_mgr.is_paused:
            return load_paused_icon(size=64)
        return load_app_icon(size=64)

    def _can_pause_more(self):
        """True if at least one enabled service is not currently paused."""
        from syncfreeze.config import get_enabled_service_ids
        enabled = get_enabled_service_ids(self.app.config)
        if not enabled:
            return False
        paused = set(self.app.timer_mgr.paused_ids(enabled))
        return any(sid not in paused for sid in enabled)

    def _build_menu(self):
        """Build the context menu."""
        pause_menu = Menu(
            MenuItem("1 minute", lambda: self._on_pause(1)),
            MenuItem("5 minutes", lambda: self._on_pause(5)),
            MenuItem("10 minutes", lambda: self._on_pause(10)),
            MenuItem("30 minutes", lambda: self._on_pause(30)),
            MenuItem("1 hour", lambda: self._on_pause(60)),
            MenuItem("Until I resume", lambda: self._on_pause(0)),
            Menu.SEPARATOR,
            MenuItem("Custom...", self._on_custom_pause),
        )
        return Menu(
            MenuItem("Status...", self._on_status, default=True),
            Menu.SEPARATOR,
            MenuItem(
                "Pause",
                pause_menu,
                enabled=lambda item: self._can_pause_more(),
            ),
            MenuItem(
                "Resume",
                self._on_resume,
                enabled=lambda item: self.app.timer_mgr.is_paused,
            ),
            Menu.SEPARATOR,
            MenuItem("Settings...", self._on_settings),
            MenuItem("Check for updates...", self._on_updates),
            Menu.SEPARATOR,
            MenuItem("About...", self._on_about),
            MenuItem("Exit", self._on_exit),
        )

    def _on_pause(self, minutes):
        """Handle pause menu item click."""
        self.app.do_pause(minutes)

    def _on_resume(self, icon=None, item=None):
        """Handle resume menu item click."""
        self.app.do_resume()

    def _on_status(self, icon=None, item=None):
        """Handle status/double-click."""
        self.app.show_status_dialog()

    def _on_settings(self, icon=None, item=None):
        """Show the settings dialog."""
        self.app.show_settings_dialog()

    def _on_custom_pause(self, icon=None, item=None):
        """Ask for a duration that isn't in the preset list."""
        self.app.show_pause_dialog()

    def _on_updates(self, icon=None, item=None):
        """Check GitHub for a newer release."""
        self.app.check_for_updates(manual=True)

    def _on_about(self, icon=None, item=None):
        """Show about dialog."""
        self.app.show_about_dialog()

    def _on_exit(self, icon=None, item=None):
        """Exit the application."""
        self.app.shutdown()
