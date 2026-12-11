"""Registry of supported file-sync services.

Each service is identified by a stable ``id`` and the name of its main
executable. None of these clients expose a reliable, documented command-line
"pause" interface, so SyncFreeze pauses a service by terminating its process
and restarts it later (the same technique originally used for Dropbox). The
full path of the running executable is captured at stop time so it can be
restarted; ``default_paths`` provides best-effort fallbacks used only when the
process was not running (and therefore no path could be captured).
"""
import os


class Service:
    """Describes a supported file-sync application."""

    def __init__(
        self,
        id,
        name,
        exe,
        default_paths=None,
        also_stop=None,
        prefer_launchers=None,
        quit_args=None,
        force_kill=True,
        kill_first_cmdline=None,
    ):
        self.id = id
        self.name = name
        # Primary executable used for start/path caching and Settings display.
        self.exe = exe
        self.default_paths = default_paths or []
        # Extra worker processes to terminate after the primary (and that also
        # count as "running") — e.g. a sync engine owned by a GUI app.
        self.also_stop = list(also_stop or [])
        # Tray/watchdog executables that relaunch the sync engine if left
        # running. Each entry is (exe_name, default_paths). If one of these is
        # running it is the process we restart; all of them are stopped.
        self.prefer_launchers = list(prefer_launchers or [])
        # Optional args passed to the captured executable for a vendor quit.
        self.quit_args = list(quit_args or [])
        # When False, never TerminateProcess/kill.
        self.force_kill = bool(force_kill)
        # Cmdline substrings to hard-kill first (Dropbox exit-monitor/crashpad).
        self.kill_first_cmdline = list(kill_first_cmdline or [])

    @property
    def launcher_exes(self):
        return [name for name, _paths in self.prefer_launchers]

    @property
    def stop_exes(self):
        """Process names to kill on pause: launchers, primary, then workers."""
        return self.launcher_exes + [self.exe] + self.also_stop

    @property
    def status_exes(self):
        """Process names that count as the service being running."""
        return self.launcher_exes + [self.exe] + self.also_stop

    @property
    def capture_exes(self):
        """Exe names in restart priority order (first running path wins)."""
        return self.launcher_exes + [self.exe] + self.also_stop

    def __repr__(self):
        return f"Service(id={self.id!r}, name={self.name!r}, exe={self.exe!r})"


def _p(*parts):
    """Join an environment-variable-rooted path, or None if the root is unset."""
    root = os.environ.get(parts[0])
    if not root:
        return None
    return os.path.join(root, *parts[1:])


# Ordered list of supported services (registry).
SERVICES = [
    Service(
        "onedrive",
        "Microsoft OneDrive",
        "OneDrive.exe",
        [
            _p("LOCALAPPDATA", "Microsoft", "OneDrive", "OneDrive.exe"),
            _p("PROGRAMFILES", "Microsoft OneDrive", "OneDrive.exe"),
            _p("PROGRAMFILES(X86)", "Microsoft OneDrive", "OneDrive.exe"),
        ],
    ),
    Service(
        "googledrive",
        "Google Drive",
        "GoogleDriveFS.exe",
        [
            _p("PROGRAMFILES", "Google", "Drive File Stream", "GoogleDriveFS.exe"),
        ],
    ),
    Service(
        "dropbox",
        "Dropbox",
        "Dropbox.exe",
        [
            _p("PROGRAMFILES(X86)", "Dropbox", "Client", "Dropbox.exe"),
            _p("PROGRAMFILES", "Dropbox", "Client", "Dropbox.exe"),
            _p("LOCALAPPDATA", "Dropbox", "Client", "Dropbox.exe"),
        ],
        # Kill exit-monitor/crashpad helpers first so they cannot show
        # Dropbox's "unexpectedly quit" dialog when the main client dies.
        kill_first_cmdline=["exit-monitor", "crashpad-handler", "-type:crashpad"],
    ),
    Service(
        "icloud",
        "Apple iCloud Drive",
        "iCloudDrive.exe",
        [
            _p("PROGRAMFILES", "Common Files", "Apple", "Internet Services", "iCloudDrive.exe"),
            _p("PROGRAMFILES(X86)", "Common Files", "Apple", "Internet Services", "iCloudDrive.exe"),
        ],
    ),
    Service(
        "box",
        "Box",
        "Box.exe",
        [
            _p("PROGRAMFILES", "Box", "Box", "Box.exe"),
            _p("PROGRAMFILES(X86)", "Box", "Box", "Box.exe"),
        ],
    ),
    Service(
        "mega",
        "MEGA",
        "MEGAsync.exe",
        [
            _p("PROGRAMFILES", "MEGAsync", "MEGAsync.exe"),
            _p("PROGRAMFILES(X86)", "MEGAsync", "MEGAsync.exe"),
        ],
    ),
    Service(
        "idrive",
        "IDrive",
        "idwutil_64.exe",
        [
            _p("PROGRAMFILES(X86)", "IDriveWindows", "id_bg", "idwutil_64.exe"),
        ],
    ),
    Service(
        "pcloud",
        "pCloud",
        "pCloud.exe",
        [
            _p("PROGRAMFILES(X86)", "pCloud Drive", "pCloud.exe"),
            _p("PROGRAMFILES", "pCloud Drive", "pCloud.exe"),
        ],
    ),
    Service(
        "sync",
        "Sync.com",
        "sync-taskbar.exe",
        [
            _p("LOCALAPPDATA", "Sync", "sync-taskbar.exe"),
        ],
    ),
    Service(
        "koofr",
        "Koofr",
        "storagegui.exe",
        [
            _p("LOCALAPPDATA", "koofr", "storagegui.exe"),
        ],
        # Sync engine; must die with the GUI or it keeps syncing / gets orphaned
        also_stop=["storagesync.exe"],
    ),
    Service(
        "nextcloud",
        "Nextcloud",
        "nextcloud.exe",
        [
            _p("PROGRAMFILES", "Nextcloud", "nextcloud.exe"),
            _p("PROGRAMFILES(X86)", "Nextcloud", "nextcloud.exe"),
            _p("LOCALAPPDATA", "Programs", "Nextcloud", "nextcloud.exe"),
            _p("LOCALAPPDATA", "Nextcloud", "nextcloud.exe"),
        ],
    ),
    Service(
        "syncthing",
        "Syncthing",
        "syncthing.exe",
        [
            _p("APPDATA", "SyncTrayzor", "syncthing.exe"),
            _p("LOCALAPPDATA", "Syncthing", "syncthing.exe"),
            _p("PROGRAMFILES", "Syncthing", "syncthing.exe"),
            _p("LOCALAPPDATA", "Programs", "Syncthing", "syncthing.exe"),
        ],
        # Tray apps respawn syncthing.exe if they are left running, so they
        # have to stop too. Restart whichever launcher was actually in use.
        prefer_launchers=[
            (
                "SyncTrayzor.exe",
                [
                    _p("PROGRAMFILES", "SyncTrayzor", "SyncTrayzor.exe"),
                    _p("LOCALAPPDATA", "Programs", "SyncTrayzor", "SyncTrayzor.exe"),
                ],
            ),
            (
                "syncthingtray.exe",
                [
                    _p("PROGRAMFILES", "SyncthingTray", "syncthingtray.exe"),
                    _p("PROGRAMFILES", "syncthingtray", "syncthingtray.exe"),
                    _p("LOCALAPPDATA", "Programs", "SyncthingTray", "syncthingtray.exe"),
                ],
            ),
        ],
    ),
    Service(
        "seafile",
        "Seafile",
        "seafile-applet.exe",
        [
            _p("PROGRAMFILES", "Seafile", "bin", "seafile-applet.exe"),
            _p("PROGRAMFILES(X86)", "Seafile", "bin", "seafile-applet.exe"),
            _p("LOCALAPPDATA", "Seafile", "bin", "seafile-applet.exe"),
        ],
        # The applet owns the daemon. Older clients also keep ccnet.exe alive.
        also_stop=["seaf-daemon.exe", "ccnet.exe"],
    ),
]

# Lookup helpers ----------------------------------------------------------------
SERVICES_BY_ID = {s.id: s for s in SERVICES}


def get_service(service_id):
    """Return the Service with the given id, or None."""
    return SERVICES_BY_ID.get(service_id)


def find_service_path(service):
    """Best-effort lookup of a service executable path from default locations.

    Launcher apps (SyncTrayzor, Syncthing Tray, …) are preferred when present,
    because starting them brings the sync engine back with it.
    """
    for _name, paths in getattr(service, "prefer_launchers", ()):
        for path in paths:
            if path and os.path.isfile(path):
                return path
    for path in service.default_paths:
        if path and os.path.isfile(path):
            return path
    return None
