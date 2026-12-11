# SyncFreeze

**Temporarily pause file-sync services for a specified duration.**

SyncFreeze is a Windows system tray utility that lets you pause and resume popular
file-sync clients (Dropbox, OneDrive, Google Drive, Nextcloud, Syncthing, Seafile, and more) via the tray
icon or command line. You choose which services it controls in **Settings**. After
the pause duration expires, the selected services automatically restart.

## Supported Services

Select any combination of the following in the **Settings** screen:

| Service            | Process             |
| ------------------ | ------------------- |
| Microsoft OneDrive | `OneDrive.exe`      |
| Google Drive       | `GoogleDriveFS.exe` |
| Dropbox            | `Dropbox.exe`       |
| Apple iCloud Drive | `iCloudDrive.exe`   |
| Box                | `Box.exe`           |
| MEGA               | `MEGAsync.exe`      |
| IDrive             | `idwutil_64.exe`    |
| pCloud             | `pCloud.exe`        |
| Sync.com           | `sync-taskbar.exe`  |
| Koofr              | `storagegui.exe` (+ `storagesync.exe`) |
| Nextcloud          | `nextcloud.exe` |
| Syncthing          | `syncthing.exe` (also `SyncTrayzor.exe` / `syncthingtray.exe`) |
| Seafile            | `seafile-applet.exe` (+ `seaf-daemon.exe`) |

None of these clients expose a reliable command-line "pause" interface, so SyncFreeze
pauses a service by stopping its process and restarts it when the timer expires (or
when you resume). The exact executable path is captured when the process is stopped
so it can be relaunched reliably. Dropbox is enabled by default.

## Features

- **Multi-service support** — pause/resume several sync clients at once
- **Settings screen** — check off which services SyncFreeze controls, and whether it checks for updates on startup
- **Update check** — compares this install with `release.json` in the GitHub repository and can install a newer build
- **System tray icon** with right-click menu for quick pause/resume
- **Command-line interface** for scripting and quick access
- **Visual indicator** — the tray icon glows blue while paused
- **Balloon notifications** when pausing/resuming (can be disabled)
- **Status dialog** (double-click tray icon) with per-service checkboxes, Running/Stopped state, and independent countdown timers
- **Selective pause/resume** — check one, some, or all listed services in the status window; Settings still defines which services appear
- **Single instance** — CLI commands route to the running tray app via IPC
- **Auto-resume on exit** — if you close SyncFreeze while paused, it restarts the paused services

## Installation

### Requirements

- Python 3.10+
- Windows 10/11

### Setup

```bash
pip install -r requirements.txt
```

### Build standalone executables

```bash
pip install pyinstaller
build.bat
```

Two executables are produced in `dist\`:

| File                  | Purpose                                                             |
| --------------------- | ------------------------------------------------------------------- |
| `SyncFreeze.exe`      | CLI / launcher — prints output, exits immediately                   |
| `SyncFreeze_tray.exe` | Background tray process — spawned automatically by `SyncFreeze.exe` |

Both files must be kept in the same directory.

## Usage

### Command Line

```
SyncFreeze.exe -t 5        # Pause selected services for 5 minutes
SyncFreeze.exe -t .5       # Pause for 30 seconds
SyncFreeze.exe -t 0        # Pause indefinitely
SyncFreeze.exe -r          # Resume selected services (overrides any timer)
SyncFreeze.exe -s          # Show current status
SyncFreeze.exe             # Launch tray app (no action)
SyncFreeze.exe -v          # Show version
SyncFreeze.exe -h          # Show help
```

The CLI process exits immediately after sending its command. If no tray instance is running, `SyncFreeze_tray.exe` is spawned as a detached background process so your terminal prompt returns right away.

### System Tray

- **Right-click** — Context menu with preset durations and options (acts on all Settings-enabled services)
- **Double-click** — Status dialog: check which services to pause/resume, each with its own timer

### Tray Menu Options

| Option               | Action                                                |
| -------------------- | ----------------------------------------------------- |
| Status...            | Open status dialog (default action)                   |
| Pause                | Submenu of durations, plus a custom duration          |
| Resume               | Restart selected services immediately (while paused)  |
| Settings...          | Services, notifications, and the startup update check |
| Check for updates... | Look for a newer `release.json` on GitHub             |
| About...             | Version info                                          |
| Exit                 | Resume selected services (if paused) and close        |

The status dialog lists each Settings-enabled service with a checkbox, a live
**Running** / **Stopped** indicator, and that service’s own pause timer. Checkboxes
only choose which services the status window’s Pause/Resume act on; they do not
change Settings.

## Settings

Open **Settings...** from the tray menu to choose which sync services SyncFreeze
pauses and resumes. Each supported service has a checkbox; services that are
running right now are marked. Enable the ones you use and click **Save**. The
same screen turns balloon notifications on or off, and turns the startup update
check on or off. Your selection is stored in the config file and applied to every
subsequent pause/resume (from both the tray and the CLI).

## Configuration

Settings are stored in `%APPDATA%\SyncFreeze\config.json`:

```json
{
  "notifications_enabled": true,
  "check_updates_on_startup": true,
  "enabled_services": ["dropbox", "onedrive", "nextcloud"],
  "service_paths": {
    "dropbox": "C:\\Program Files (x86)\\Dropbox\\Client\\Dropbox.exe",
    "onedrive": "C:\\Users\\you\\AppData\\Local\\Microsoft\\OneDrive\\OneDrive.exe"
  }
}
```

- `check_updates_on_startup` — when true (the default), SyncFreeze reads
  `release.json` from the GitHub repository a couple of seconds after launch
  and offers to install a newer version. Turn this off in **Settings** or on
  the update window.
- `enabled_services` — service ids SyncFreeze will stop/start (managed via the
  **Settings** screen). Defaults to `["dropbox"]`.
- `service_paths` — cache of each service's executable path, captured automatically
  when a service is stopped so it can be restarted. Well-known install locations are
  used as a fallback if a path hasn't been captured yet.

Config files from earlier versions (which used a single `dropbox_path`) are migrated
automatically on first run.

## Updates

SyncFreeze **v1.2 beta** checks this repository for
[`release.json`](release.json):

```json
{
  "version": "1.2.0-beta",
  "name": "v1.2 beta",
  "notes": "What changed.",
  "download_url": "https://github.com/krypdoh/SyncFreeze/releases/download/v1.2.0-beta/SyncFreeze-v1.2.0-beta.zip",
  "info_url": "https://github.com/krypdoh/SyncFreeze/releases/tag/v1.2.0-beta"
}
```

`version` is compared with the running build. When it is newer, SyncFreeze
offers to install it. The zip (or `.7z`, if 7-Zip is installed) must contain
`SyncFreeze.exe` and `SyncFreeze_tray.exe`. An optional `sha256` field is
checked before install. The packaged app replaces those two files and restarts;
a source checkout opens the release page instead.

Use **Check for updates...** in the tray menu at any time. Uncheck **Check for
updates on startup** to skip the automatic check.

## Running from Source

```bash
python -m syncfreeze.main
python -m syncfreeze.main -t 5
python -m syncfreeze.main -s
python -m syncfreeze.main -r
```

## Architecture

- **Two-process design**: `SyncFreeze.exe` is a short-lived CLI process; `SyncFreeze_tray.exe` is the long-running background tray process. This keeps the terminal prompt responsive and avoids shared-tempdir cleanup issues.
- **IPC**: Localhost TCP socket on port 49152 — subsequent CLI calls route to the running tray instance (no firewall prompt).
- **Single instance**: If a tray is already running, CLI commands are forwarded via IPC and the CLI exits immediately.
- **Timer**: Background thread with cancelable timer.
- **Tray**: pystray with Windows notification support.
- **Tkinter thread safety**: All dialogs run on a single dedicated Tk thread via a shared `Tk` root, preventing `Tcl_AsyncDelete` crashes on repeated opens.
- **Process management**: psutil for finding/killing sync processes, subprocess for restarting them.

## License

AGPL-3.0
