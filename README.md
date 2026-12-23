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

### Build the standalone executable

From a Command Prompt in the project folder:

```bat
build.bat
```

`build.bat` checks for Python 3.10+, installs missing dependencies
(PyInstaller 6.22+), builds, and then runs `dist\SyncFreeze.exe -v` to confirm
the result. It exits with a nonzero code if any step fails. Output:

| File                      | Purpose                                                        |
| ------------------------- | -------------------------------------------------------------- |
| `dist\SyncFreeze.exe`     | The application: tray, launcher and command line in one file    |
| `dist\SyncFreezeCLI.cmd`  | Optional wrapper for synchronous command-line use (see below)  |

PyInstaller's work files go to `%LOCALAPPDATA%\SyncFreeze-build` (outside the
Dropbox-synced repo); only the finished exe is copied into `dist\`. The
previous `dist\SyncFreeze.exe` is kept as `dist\previous\SyncFreeze.exe`.
`build.bat clean` deletes `dist\` and the work folder.

If a SyncFreeze tray is running, `build.bat` first resumes any paused services
(`-r`) and then closes it, so the exe can be replaced.

**Upgrading from v1.2 beta builds:** `SyncFreeze_tray.exe` is gone. Point any
shortcuts (including a Startup-folder shortcut) at `SyncFreeze.exe` with no
arguments.

## Usage

### Command Line

```
SyncFreeze.exe -t 5        # Pause selected services for 5 minutes
SyncFreeze.exe -t .5       # Pause for 30 seconds
SyncFreeze.exe -t 0        # Pause indefinitely
SyncFreeze.exe -r          # Resume selected services (overrides any timer)
SyncFreeze.exe -s          # Show current status
SyncFreeze.exe             # Launch tray app (no action; does nothing if already running)
SyncFreeze.exe -v          # Show version
SyncFreeze.exe -h          # Show help
```

Each command is forwarded to the running tray over IPC. If no tray is running,
`-t` and `-r` start one in the background (`SyncFreeze.exe --tray`), wait until
it is ready, and then send the command. `-s` only reports status and never
starts a tray. Pause and resume report the outcome once the services have
actually stopped or restarted. If that takes longer than about 45 seconds,
the message says the request is still being worked on.

`-t`, `-r` and `-s` can't be combined. Durations must be between 0 and 71582
minutes (about 49 days; use `0` for "until I resume").

| Exit code | Meaning                                                          |
| --------- | ---------------------------------------------------------------- |
| 0         | Success                                                          |
| 1         | The tray reported that the action failed (e.g. a service wouldn't stop) |
| 2         | Invalid arguments                                                |
| 3         | A tray is running but couldn't be reached or didn't answer       |
| 4         | The tray process couldn't be started                             |

#### Terminal behavior

`SyncFreeze.exe` is a windowed (GUI) program, so double-clicking it never
flashes a console. When run with arguments, it writes to the terminal that
started it, or to a file or pipe if you redirect its output.

| Where you run it                                                | Output                  | Exit code           |
| --------------------------------------------------------------- | ----------------------- | ------------------- |
| Batch file (`.cmd` / `.bat`)                                    | In order                | `%ERRORLEVEL%` set  |
| Redirected or piped (`> out.txt`, `\| findstr`, `\| Out-Host`)  | In order                | Set                 |
| `SyncFreezeCLI.cmd` from cmd or PowerShell                      | In order                | Set                 |
| `SyncFreeze.exe` typed directly in interactive cmd / PowerShell | Printed after the prompt returns | **Not set** |

Interactive cmd.exe and PowerShell don't wait for GUI programs; that's a
Windows rule, not something one GUI executable can change. For interactive or
scripted use where the exit code matters, run `SyncFreezeCLI.cmd` (same
arguments) or append `| Out-Host` in PowerShell.

### Logs

Logs are written to `%LOCALAPPDATA%\SyncFreeze\logs\`: `tray.log` for the tray
and `cli.log` for command-line runs. Each file rotates at 512 KB and keeps 3
backups. They record service stop and restart failures, IPC errors, timer and
update-check problems, and shutdown errors.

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
`SyncFreeze.exe`, either at the top level or in a single folder. An optional
`sha256` field is checked before install.

A portable build downloads to a temp folder and checks the checksum. After
SyncFreeze exits, a helper script renames the current exe to
`SyncFreeze.exe.old`, copies in the new files, removes any leftover
`SyncFreeze_tray.exe`, and starts the new tray. If the copy fails, it restores
the previous exe and restarts that instead. The helper writes
`%TEMP%\SyncFreeze-update.log`. If the install folder isn't writable, the
update window says so instead of failing halfway.

A source checkout opens the release page instead. An MSIX-installed copy never
replaces its own files; it opens `appinstaller_url` from `release.json` (if
present) or the release page, because Windows installs MSIX updates.

**Publishing the first single-exe release:** v1.2 beta's updater only accepts
archives that contain both `SyncFreeze.exe` and `SyncFreeze_tray.exe`, and it
restarts `SyncFreeze_tray.exe`. To let those installs update automatically,
also put a copy of the new `SyncFreeze.exe` in the zip under the name
`SyncFreeze_tray.exe`. Started with no arguments, that copy just launches the
tray, and the new updater deletes it on the next update. The old helper
restarts the tray without resetting PyInstaller's environment, so if no tray
icon appears after that one update, start `SyncFreeze.exe` manually; the files
have already been replaced by then.

Use **Check for updates...** in the tray menu at any time. Uncheck **Check for
updates on startup** to skip the automatic check.

## Running from Source

```bash
python -m syncfreeze.main
python -m syncfreeze.main -t 5
python -m syncfreeze.main -s
python -m syncfreeze.main -r
python -m syncfreeze.main --tray   # run the tray in this process (debugging)
```

## Tests

```bash
pip install pytest
python -m pytest                     # unit tests; never touch real sync clients
```

The unit tests replace all process management with an in-memory fake and run
IPC on a random port, so they can run while your real SyncFreeze is open.

Live tests against the built exe are opt-in:

```bat
set SYNCFREEZE_LIVE_TESTS=1
python -m pytest tests\test_live_exe.py -v
```

They give the exe its own IPC port (`SYNCFREEZE_IPC_PORT`) and its own
`APPDATA`/`LOCALAPPDATA`, and they only ever enable a sync client that isn't
installed or running.

## Architecture

- **One executable, two process roles**: every role runs the same `SyncFreeze.exe`.
  - `SyncFreeze.exe` with no arguments is a short-lived launcher. It starts the tray if none is running, then exits.
  - `SyncFreeze.exe -t/-r/-s` is a short-lived command process.
  - `SyncFreeze.exe --tray` (internal, not shown in `-h`) is the long-running tray.

  The launcher starts the tray detached, in its own process group, outside the caller's job object and with no console handles. It sets `PYINSTALLER_RESET_ENVIRONMENT=1`, so the tray unpacks its own copy instead of reusing the launcher's temp folder, which is deleted when the launcher exits.
- **IPC**: Localhost TCP socket on port 49152 — subsequent CLI calls route to the running tray instance (no firewall prompt). Commands: `ping`, `pause`, `status`, `resume`.
- **Single instance**: the tray binds port 49152 with `SO_EXCLUSIVEADDRUSE`, so a second tray can't bind it. A tray that loses the race forwards its startup command to the winner and exits. If the port belongs to another application, SyncFreeze shows an error instead of starting.
- **Shutdown**: Exit waits for any in-progress stop or restart, then restarts every paused service and every service it stopped that hasn't been restarted yet. One failed restart doesn't stop the others, and failures are logged. The IPC server and tray icon are always removed.
- **Packaging for MSIX**: see [packaging/msix/README.md](packaging/msix/README.md) for the plan and a starter manifest. The portable exe remains the supported build.
- **Timer**: Background thread with cancelable timer.
- **Tray**: pystray with Windows notification support.
- **Tkinter thread safety**: All dialogs run on a single dedicated Tk thread via a shared `Tk` root, preventing `Tcl_AsyncDelete` crashes on repeated opens.
- **Process management**: psutil for finding/killing sync processes, subprocess for restarting them.

## License

AGPL-3.0
