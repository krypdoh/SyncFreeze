import argparse
import sys
import os
import queue
import threading

from syncfreeze import __version__
from syncfreeze.config import (
    load_config,
    get_enabled_service_ids,
    get_enabled_services,
    get_service_path,
    remember_service_path,
)
from syncfreeze.services import SERVICES_BY_ID
from syncfreeze.process_mgr import (
    is_service_running,
    running_process_names,
    start_service,
    stop_service,
)
from syncfreeze.timer_mgr import TimerManager
from syncfreeze.ipc import IPCServer, send_command, IPC_PORT
from syncfreeze.tray import SyncFreezeTray
from syncfreeze.dialog import (
    AboutDialog,
    PauseDialog,
    SettingsDialog,
    StatusDialog,
    UpdateDialog,
)
from syncfreeze.ui import enable_dpi
from syncfreeze.updater import UpdateError, compare_versions, fetch_release, version_label


class App:
    """Main application controller."""

    def __init__(self):
        self.config = load_config()
        self.timer_mgr = TimerManager(on_expire_callback=self._on_timer_expire)
        self.tray = SyncFreezeTray(self)
        self.ipc_server = None
        self._closing = False
        self._update_lock = threading.Lock()
        self._action_lock = threading.Lock()
        self._actions = queue.Queue()
        self._seq_lock = threading.Lock()
        self._seq = 0
        self._latest = {}
        threading.Thread(
            target=self._action_worker, daemon=True, name="ServiceActions",
        ).start()
        self._update_wants_report = False
        self.status_dialog = StatusDialog(self)
        self.settings_dialog = SettingsDialog(self)
        self.pause_dialog = PauseDialog(self)
        self.update_dialog = UpdateDialog(self)
        self.about_dialog = AboutDialog(self)

    def run(self, initial_command=None):
        """Start the tray application."""
        enable_dpi()
        # Start IPC server
        try:
            self.ipc_server = IPCServer(handler=self._handle_ipc_command)
            self.ipc_server.start()
        except OSError:
            print(
                f"ERROR: Could not bind to port {IPC_PORT}. "
                "Another application may be using it. Exiting.",
                file=sys.stderr,
            )
            sys.exit(1)

        # Store initial command to execute once tray is ready
        self._initial_command = initial_command

        # Run tray (blocking)
        self.tray.start()

    def on_tray_ready(self):
        """Called when tray icon is visible and ready."""
        # Execute initial command if any
        if self._initial_command:
            cmd = self._initial_command
            if cmd["action"] == "pause":
                self.do_pause(cmd["minutes"])
            elif cmd["action"] == "resume":
                self.do_resume()
            elif cmd["action"] == "status":
                _print_status(self._status_payload())
        if self.config.get("check_updates_on_startup", True):
            timer = threading.Timer(2.0, lambda: self.check_for_updates(manual=False))
            timer.daemon = True
            timer.start()

    def _resolve_services(self, service_ids=None):
        """Return enabled Service objects, optionally filtered to ``service_ids``."""
        services = get_enabled_services(self.config)
        if service_ids is None:
            return services
        wanted = set(service_ids)
        return [svc for svc in services if svc.id in wanted]

    def _stop_services(self, service_ids=None):
        """Stop selected (or all enabled) services, caching executable paths."""
        for svc in self._resolve_services(service_ids):
            path = stop_service(
                svc.stop_exes,
                capture_exes=svc.capture_exes,
                quit_args=svc.quit_args,
                force_kill=svc.force_kill,
                kill_first_cmdline=svc.kill_first_cmdline,
            )
            remember_service_path(self.config, svc.id, path)

    def _start_services(self, service_ids=None):
        """Restart selected (or all enabled) services from known paths."""
        for svc in self._resolve_services(service_ids):
            if is_service_running(svc.status_exes):
                continue
            path = get_service_path(self.config, svc)
            if path:
                start_service(path)

    def _service_status(self):
        """Return status rows for enabled services.

        Each row is a dict: id, name, running, timer_state, indefinite, remaining.
        """
        active = running_process_names()
        rows = []
        for svc in get_enabled_services(self.config):
            state = self.timer_mgr.get_state(svc.id)
            rows.append({
                "id": svc.id,
                "name": svc.name,
                "running": any(name.lower() in active for name in svc.status_exes),
                "timer_state": state["status"],
                "indefinite": state["indefinite"],
                "remaining": state["remaining"],
            })
        return rows

    def _status_payload(self):
        """IPC/CLI status payload with aggregate + per-service timers."""
        services = self._service_status()
        paused = [row for row in services if row["timer_state"] == "paused"]
        if not paused:
            aggregate = {"timer_state": "running", "indefinite": False, "remaining": None}
        elif all(row["indefinite"] for row in paused):
            aggregate = {"timer_state": "paused", "indefinite": True, "remaining": None}
        else:
            remainings = [
                row["remaining"] for row in paused
                if row["remaining"] is not None
            ]
            aggregate = {
                "timer_state": "paused",
                "indefinite": False,
                "remaining": min(remainings) if remainings else None,
            }
        return {
            "services": services,
            "timer_state": aggregate["timer_state"],
            "indefinite": aggregate["indefinite"],
            "remaining": aggregate["remaining"],
        }

    def _label_for(self, service_ids=None):
        """Human-readable label for the given (or all enabled) services."""
        services = self._resolve_services(service_ids)
        names = [svc.name for svc in services]
        if not names:
            return "sync"
        if len(names) <= 2:
            return " & ".join(names)
        return f"{len(names)} sync services"

    def _enabled_label(self):
        """Human-readable label for the enabled services."""
        return self._label_for()

    def _enqueue(self, job, on_done=None):
        """Run ``job`` on the single action worker, in submission order."""
        self._actions.put((job, on_done))

    def _claim(self, service_ids):
        """Record a new request for ``service_ids``; return its sequence number."""
        with self._seq_lock:
            self._seq += 1
            for sid in service_ids:
                self._latest[sid] = self._seq
            return self._seq

    def _current(self, service_ids, seq):
        """Ids whose most recent request is still ``seq``."""
        with self._seq_lock:
            return [sid for sid in service_ids if self._latest.get(sid) == seq]

    def _action_worker(self):
        while True:
            job, on_done = self._actions.get()
            try:
                if not self._closing:
                    with self._action_lock:
                        job()
            except Exception:
                pass
            finally:
                try:
                    self.tray.update()
                except Exception:
                    pass
                if on_done:
                    try:
                        on_done()
                    except Exception:
                        pass

    def do_pause(self, minutes, service_ids=None, on_done=None):
        """Pause selected (or all enabled) services for the specified minutes.

        Timer state updates immediately so the UI stays responsive. Process
        stop work runs on the action worker.
        """
        services = self._resolve_services(service_ids)
        ids = [svc.id for svc in services]
        if not ids:
            if on_done:
                on_done()
            return

        # Never call tray.update/notify on the Tk thread; pystray can hang.
        self.timer_mgr.pause(ids, minutes)
        seq = self._claim(ids)

        def job():
            targets = self.timer_mgr.paused_ids(self._current(ids, seq))
            if not targets:
                return
            self._stop_services(targets)
            if self._closing:
                return
            label = self._label_for(targets)
            if minutes == 0:
                self.tray.notify(f"Pausing {label} indefinitely")
            else:
                self.tray.notify(f"Pausing {label} for {_format_duration(minutes)}")

        self._enqueue(job, on_done)

    def do_resume(self, service_ids=None, on_done=None):
        """Resume selected services, or all currently paused enabled services.

        Timer state clears immediately; process start runs on the action worker.
        """
        enabled = get_enabled_service_ids(self.config)
        if service_ids is None:
            ids = self.timer_mgr.paused_ids(enabled)
        else:
            ids = [sid for sid in service_ids if sid in SERVICES_BY_ID]
        if not ids:
            if on_done:
                on_done()
            return

        self.timer_mgr.resume(ids)
        seq = self._claim(ids)

        def job():
            current = self._current(ids, seq)
            paused = set(self.timer_mgr.paused_ids(current))
            targets = [sid for sid in current if sid not in paused]
            if not targets:
                return
            self._start_services(targets)
            if not self._closing:
                self.tray.notify(f"Resuming {self._label_for(targets)}")

        self._enqueue(job, on_done)

    def show_status_dialog(self):
        """Show the status dialog window."""
        self.status_dialog.show()

    def show_settings_dialog(self):
        """Show the settings dialog window."""
        self.settings_dialog.show()

    def show_pause_dialog(self):
        """Ask for a custom pause duration."""
        self.pause_dialog.show()

    def show_about_dialog(self):
        """Show the about dialog."""
        self.about_dialog.show()

    def check_for_updates(self, manual=False):
        """Look for a newer release.json. Manual checks always show the result."""
        if self._closing:
            return
        if not manual and not self.config.get("check_updates_on_startup", True):
            return
        if manual:
            self._update_wants_report = True
            self.update_dialog.show_checking()
        if not self._update_lock.acquire(blocking=False):
            return
        threading.Thread(target=self._update_worker, name="UpdateCheck", daemon=True).start()

    def _update_worker(self):
        try:
            while not self._closing:
                manual = self._update_wants_report
                self._update_wants_report = False
                try:
                    release = fetch_release()
                except UpdateError as exc:
                    if manual and not self._closing:
                        self.update_dialog.show_error(str(exc))
                except Exception:
                    if manual and not self._closing:
                        self.update_dialog.show_error(
                            "Couldn't check for updates. Try again in a moment."
                        )
                else:
                    if not self._closing:
                        self._present_release(release, manual)
                if not self._update_wants_report:
                    break
        finally:
            self._update_lock.release()

    def _present_release(self, release, manual):
        newer = compare_versions(release["version"], __version__)
        if newer > 0:
            self.update_dialog.show_available(release)
        elif manual and newer < 0:
            self.update_dialog.show_ahead(release)
        elif manual:
            self.update_dialog.show_current(release)

    def shutdown(self):
        """Clean shutdown: resume all paused services, then exit."""
        self._closing = True
        with self._action_lock:
            paused = self.timer_mgr.paused_ids(get_enabled_service_ids(self.config))
            if paused:
                self.timer_mgr.resume(paused)
                self._start_services(paused)

        if self.ipc_server:
            self.ipc_server.stop()
        self.tray.stop()

    def _on_timer_expire(self, service_id):
        """Called when one service's pause timer expires."""
        seq = self._claim([service_id])

        def job():
            if not self._current([service_id], seq):
                return
            if self.timer_mgr.paused_ids([service_id]):
                return
            self._start_services([service_id])
            if self._closing:
                return
            svc = SERVICES_BY_ID.get(service_id)
            label = svc.name if svc else service_id
            self.tray.notify(f"Resuming {label}")

        self._enqueue(job)

    def _handle_ipc_command(self, command):
        """Handle an IPC command from a CLI invocation."""
        action = command.get("action")

        if action == "pause":
            minutes = command.get("minutes", 5)
            self.do_pause(minutes)
            label = self._enabled_label()
            if minutes == 0:
                return {"status": "ok", "message": f"{label} paused indefinitely"}
            return {"status": "ok", "message": f"{label} paused for {_format_duration(minutes)}"}

        elif action == "resume":
            self.do_resume()
            return {"status": "ok", "message": f"{self._enabled_label()} resumed"}

        elif action == "status":
            payload = self._status_payload()
            payload["status"] = "ok"
            return payload

        return {"status": "error", "message": f"Unknown action: {action}"}


def _format_duration(minutes):
    """Format minutes into a human-readable string."""
    if minutes >= 60:
        hours = minutes / 60
        if hours == int(hours):
            return f"{int(hours)} hour{'s' if hours != 1 else ''}"
        return f"{hours:.1f} hours"
    if minutes == int(minutes):
        return f"{int(minutes)} minute{'s' if minutes != 1 else ''}"
    # For fractional minutes, show seconds
    seconds = minutes * 60
    if seconds == int(seconds):
        return f"{int(seconds)} seconds"
    return f"{minutes} minutes"


def _spawn_tray_detached(extra_args=()):
    """Spawn SyncFreeze_tray.exe as a detached background process.

    Looks for SyncFreeze_tray.exe next to the current executable (installed/dist
    layout). Falls back to running tray_main.py via the current interpreter
    for development runs.
    """
    import subprocess
    DETACHED_PROCESS = 0x00000008
    CREATE_NEW_PROCESS_GROUP = 0x00000200

    exe_dir = os.path.dirname(sys.executable)
    tray_exe = os.path.join(exe_dir, "SyncFreeze_tray.exe")
    if os.path.isfile(tray_exe):
        cmd = [tray_exe] + list(extra_args)
    else:
        # Development fallback
        cmd = [sys.executable, "-m", "syncfreeze.tray_main"] + list(extra_args)

    subprocess.Popen(
        cmd,
        creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def main():
    parser = argparse.ArgumentParser(
        prog="SyncFreeze",
        description="SyncFreeze - Temporarily pause file-sync services",
    )
    parser.add_argument(
        "-t", "--time",
        type=float,
        metavar="MINUTES",
        help="Pause selected services for MINUTES (0 = indefinitely, decimals OK)",
    )
    parser.add_argument(
        "-r", "--resume",
        action="store_true",
        help="Resume selected services (overrides any active pause timer)",
    )
    parser.add_argument(
        "-s", "--status",
        action="store_true",
        help="Show current status",
    )
    parser.add_argument(
        "-v", "--version",
        action="version",
        version=f"SyncFreeze {version_label()}",
    )

    args = parser.parse_args()

    # ── CLI mode ──────────────────────────────────────────────────────────
    command = None
    if args.time is not None:
        if args.time < 0:
            print("ERROR: Time must be >= 0", file=sys.stderr)
            sys.exit(1)
        command = {"action": "pause", "minutes": args.time}
    elif args.resume:
        command = {"action": "resume"}
    elif args.status:
        command = {"action": "status"}

    # Try to send to an existing running instance
    if command:
        try:
            response = send_command(command)
            if response.get("status") == "ok":
                if "message" in response:
                    print(response["message"])
                elif command["action"] == "status":
                    _print_status(response)
            else:
                print(f"Error: {response.get('message', 'Unknown error')}", file=sys.stderr)
            sys.exit(0)
        except (ConnectionRefusedError, OSError):
            if command["action"] == "status":
                print("SyncFreeze is not running.")
                sys.exit(0)
            # pause/resume with no running instance: fall through to spawn tray

    # No running instance — spawn SyncFreeze_tray.exe detached and exit immediately.
    extra = []
    if args.time is not None:
        extra += ["-t", str(args.time)]
    elif args.resume:
        extra += ["-r"]
    _spawn_tray_detached(extra)
    sys.exit(0)




def _print_status(response):
    """Print status response to console."""
    services = response.get("services", [])
    timer_state = response.get("timer_state", "unknown")
    indefinite = response.get("indefinite", False)
    remaining = response.get("remaining")

    if services:
        print("Sync services:")
        for row in services:
            if isinstance(row, dict):
                name = row.get("name", "?")
                running = row.get("running", False)
                paused = row.get("timer_state") == "paused"
                process = "Running" if running else "Stopped"
                if paused:
                    if row.get("indefinite"):
                        timer = "paused until resume"
                    elif row.get("remaining") is not None:
                        rem = int(row["remaining"])
                        timer = f"paused {_clock(rem)} left"
                    else:
                        timer = "paused"
                    print(f"  {name}: {process} ({timer})")
                else:
                    print(f"  {name}: {process}")
            else:
                # Legacy (name, running) tuples
                name, running = row
                print(f"  {name}: {'Running' if running else 'Stopped'}")
    else:
        print("Sync services:   (none selected)")
    print(f"SyncFreeze state: {timer_state.title()}")

    if timer_state == "paused":
        if indefinite:
            print("Duration:        Indefinitely")
        elif remaining is not None:
            print(f"Remaining:       {_clock(int(remaining))}")


def _clock(seconds):
    seconds = max(0, int(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


if __name__ == "__main__":
    main()
