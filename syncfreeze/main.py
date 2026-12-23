import argparse
import logging
import os
import queue
import socket
import subprocess
import sys
import threading
import time

from syncfreeze import __version__
from syncfreeze.applog import setup_logging
from syncfreeze.config import (
    load_config,
    get_enabled_service_ids,
    get_enabled_services,
    get_service_path,
    remember_service_path,
)
from syncfreeze.console import (
    MODE_CONSOLE,
    attach_parent_console,
    ensure_streams,
    show_message,
)
from syncfreeze.services import SERVICES, SERVICES_BY_ID
from syncfreeze.process_mgr import (
    is_service_running,
    running_process_names,
    start_service,
    stop_service,
)
from syncfreeze.runtime import executable_dir, is_frozen, log_dir, project_root
from syncfreeze.timer_mgr import TimerManager, validate_minutes
from syncfreeze.ipc import IPCError, IPCServer, send_command, IPC_PORT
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

log = logging.getLogger("syncfreeze")

# Internal switch: run the persistent tray. Not shown in --help.
TRAY_FLAG = "--tray"

EXIT_OK = 0
EXIT_FAILED = 1     # the tray reported that the requested action failed
EXIT_USAGE = 2      # invalid arguments (argparse convention)
EXIT_IPC = 3        # could not talk to a running tray
EXIT_STARTUP = 4    # the tray process could not be started

READY_WAIT = 15.0       # tray: how long IPC commands wait for the tray icon
ACTION_WAIT = 45.0      # tray: how long pause/resume replies wait for the worker
ACTION_CLIENT_TIMEOUT = READY_WAIT + ACTION_WAIT + 10.0
STARTUP_TIMEOUT = 45.0  # launcher: how long a freshly spawned tray may take
SHUTDOWN_LOCK_WAIT = 60.0

DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000


class ActionResult:
    """Outcome of one queued pause/resume job."""

    def __init__(self):
        self.done = threading.Event()
        self.targets = []
        self.failures = []
        self.superseded = False
        self.skipped = False
        self.error = None


class App:
    """Main application controller."""

    def __init__(self):
        self.config = load_config()
        self.timer_mgr = TimerManager(on_expire_callback=self._on_timer_expire)
        self.tray = SyncFreezeTray(self)
        self.ipc_server = None
        self._closing = False
        self._ready = threading.Event()
        self._initial_command = None
        self._update_lock = threading.Lock()
        self._action_lock = threading.Lock()
        self._actions = queue.Queue()
        self._seq_lock = threading.Lock()
        self._seq = 0
        self._latest = {}
        # Services this session stopped and has not restarted yet; shutdown
        # restarts these even when their resume job never got to run.
        self._stopped_by_us = set()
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
        """Start the tray application. Returns a process exit code."""
        enable_dpi()
        self._initial_command = initial_command
        try:
            self.ipc_server = IPCServer(handler=self._handle_ipc_command)
            self.ipc_server.start()
        except OSError as exc:
            self.ipc_server = None
            return _handle_bind_failure(exc, initial_command)

        log.info("Tray started: SyncFreeze %s, pid %d", __version__, os.getpid())
        try:
            # Run tray (blocking)
            self.tray.start()
        finally:
            if not self._closing:
                log.warning("Tray loop ended without Exit; restarting paused services")
                self.shutdown()
        log.info("Tray exited")
        return EXIT_OK

    def on_tray_ready(self):
        """Called when tray icon is visible and ready."""
        self._ready.set()
        if self._initial_command:
            cmd = self._initial_command
            try:
                if cmd["action"] == "pause":
                    self.do_pause(cmd["minutes"])
                elif cmd["action"] == "resume":
                    self.do_resume()
                elif cmd["action"] == "status":
                    _print_status(self._status_payload())
            except Exception:
                log.exception("Initial command %r failed", cmd)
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
        """Stop selected (or all enabled) services, caching executable paths.

        Returns the names of services that could not be stopped.
        """
        failures = []
        for svc in self._resolve_services(service_ids):
            try:
                was_running = is_service_running(svc.status_exes)
                path = stop_service(
                    svc.stop_exes,
                    capture_exes=svc.capture_exes,
                    quit_args=svc.quit_args,
                    force_kill=svc.force_kill,
                    kill_first_cmdline=svc.kill_first_cmdline,
                )
            except Exception:
                log.exception("Failed to stop %s", svc.name)
                failures.append(svc.name)
                continue
            if was_running:
                self._stopped_by_us.add(svc.id)
            try:
                remember_service_path(self.config, svc.id, path)
            except Exception:
                log.exception("Could not save the restart path for %s", svc.name)
            if is_service_running(svc.status_exes):
                log.error("%s is still running after the stop attempt", svc.name)
                failures.append(svc.name)
            elif was_running:
                log.info("Stopped %s", svc.name)
        return failures

    def _start_services(self, service_ids=None):
        """Restart selected (or all enabled) services from known paths.

        Explicit ids are restarted even if they were disabled in Settings
        after being paused. Returns the names of services that failed to start.
        """
        if service_ids is None:
            services = self._resolve_services()
        else:
            services = [SERVICES_BY_ID[sid] for sid in service_ids if sid in SERVICES_BY_ID]
        failures = []
        for svc in services:
            try:
                if is_service_running(svc.status_exes):
                    self._stopped_by_us.discard(svc.id)
                    continue
                path = get_service_path(self.config, svc)
                if not path:
                    log.warning("No known executable path for %s; not restarting it", svc.name)
                    continue
                start_service(path)
                self._stopped_by_us.discard(svc.id)
                log.info("Started %s", svc.name)
            except Exception:
                log.exception("Failed to restart %s", svc.name)
                failures.append(svc.name)
        return failures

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
        if service_ids is None:
            services = self._resolve_services()
        else:
            wanted = set(service_ids)
            services = [svc for svc in SERVICES if svc.id in wanted]
        names = [svc.name for svc in services]
        if not names:
            return "sync"
        if len(names) <= 2:
            return " & ".join(names)
        return f"{len(names)} sync services"

    def _enabled_label(self):
        """Human-readable label for the enabled services."""
        return self._label_for()

    def _enqueue(self, job, on_done=None, result=None):
        """Run ``job`` on the single action worker, in submission order."""
        self._actions.put((job, on_done, result or ActionResult()))

    def _finish_now(self, result, on_done):
        if on_done:
            try:
                on_done()
            except Exception:
                log.exception("Action completion callback failed")
        result.done.set()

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
            job, on_done, result = self._actions.get()
            try:
                if self._closing:
                    result.skipped = True
                else:
                    with self._action_lock:
                        job()
            except Exception as exc:
                log.exception("Service action failed")
                result.error = str(exc) or exc.__class__.__name__
            finally:
                try:
                    self.tray.update()
                except Exception:
                    log.debug("Tray refresh failed", exc_info=True)
                self._finish_now(result, on_done)

    def do_pause(self, minutes, service_ids=None, on_done=None):
        """Pause selected (or all enabled) services for the specified minutes.

        Timer state updates immediately so the UI stays responsive. Process
        stop work runs on the action worker. Returns an ``ActionResult``.
        """
        problem = validate_minutes(minutes)
        if problem:
            raise ValueError(problem)
        result = ActionResult()
        services = self._resolve_services(service_ids)
        ids = [svc.id for svc in services]
        if not ids:
            self._finish_now(result, on_done)
            return result

        # Never call tray.update/notify on the Tk thread; pystray can hang.
        self.timer_mgr.pause(ids, minutes)
        seq = self._claim(ids)
        log.info("Pause requested for %s (%s minutes)", ids, minutes)

        def job():
            targets = self.timer_mgr.paused_ids(self._current(ids, seq))
            result.targets = targets
            if not targets:
                result.superseded = True
                return
            result.failures = self._stop_services(targets)
            if self._closing:
                return
            if result.failures:
                self.tray.notify(f"Couldn't stop {', '.join(result.failures)}")
                return
            label = self._label_for(targets)
            if minutes == 0:
                self.tray.notify(f"Pausing {label} indefinitely")
            else:
                self.tray.notify(f"Pausing {label} for {_format_duration(minutes)}")

        self._enqueue(job, on_done, result)
        return result

    def do_resume(self, service_ids=None, on_done=None):
        """Resume selected services, or all currently paused services.

        Timer state clears immediately; process start runs on the action
        worker. Returns an ``ActionResult``.
        """
        result = ActionResult()
        if service_ids is None:
            ids = self.timer_mgr.paused_ids()
        else:
            ids = [sid for sid in service_ids if sid in SERVICES_BY_ID]
        if not ids:
            self._finish_now(result, on_done)
            return result

        self.timer_mgr.resume(ids)
        seq = self._claim(ids)
        log.info("Resume requested for %s", ids)

        def job():
            current = self._current(ids, seq)
            paused = set(self.timer_mgr.paused_ids(current))
            targets = [sid for sid in current if sid not in paused]
            result.targets = targets
            if not targets:
                result.superseded = True
                return
            result.failures = self._start_services(targets)
            if self._closing:
                return
            if result.failures:
                self.tray.notify(f"Couldn't restart {', '.join(result.failures)}")
            else:
                self.tray.notify(f"Resuming {self._label_for(targets)}")

        self._enqueue(job, on_done, result)
        return result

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
                    log.warning("Update check failed: %s", exc)
                    if manual and not self._closing:
                        self.update_dialog.show_error(str(exc))
                except Exception:
                    log.exception("Update check failed")
                    if manual and not self._closing:
                        self.update_dialog.show_error(
                            "Couldn't check for updates. Try again in a moment."
                        )
                else:
                    if not self._closing:
                        try:
                            self._present_release(release, manual)
                        except Exception:
                            log.exception("Could not present release %r", release.get("version"))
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
        """Clean shutdown: resume all paused services, then exit.

        One failing restart never stops the others; failures are logged.
        """
        with self._seq_lock:
            if self._closing:
                return
            self._closing = True
        log.info("Shutting down")
        try:
            acquired = self._action_lock.acquire(timeout=SHUTDOWN_LOCK_WAIT)
            if not acquired:
                log.warning(
                    "A service action was still running after %.0fs; restarting paused services anyway",
                    SHUTDOWN_LOCK_WAIT,
                )
            try:
                restart = set(self.timer_mgr.paused_ids()) | set(self._stopped_by_us)
                ordered = [svc.id for svc in SERVICES if svc.id in restart]
                if ordered:
                    self.timer_mgr.resume(ordered)
                    log.info("Restarting %s before exit", ordered)
                    failures = self._start_services(ordered)
                    if failures:
                        log.error("Could not restart on exit: %s", ", ".join(failures))
            finally:
                if acquired:
                    self._action_lock.release()
        except Exception:
            log.exception("Error while restarting services during shutdown")
        finally:
            if self.ipc_server:
                try:
                    self.ipc_server.stop()
                except Exception:
                    log.exception("Could not stop the IPC server")
            try:
                self.tray.stop()
            except Exception:
                log.exception("Could not remove the tray icon")

    def _on_timer_expire(self, service_id):
        """Called when one service's pause timer expires."""
        try:
            seq = self._claim([service_id])
            log.info("Pause timer expired for %s", service_id)

            def job():
                if not self._current([service_id], seq):
                    return
                if self.timer_mgr.paused_ids([service_id]):
                    return
                failures = self._start_services([service_id])
                if self._closing:
                    return
                svc = SERVICES_BY_ID.get(service_id)
                label = svc.name if svc else service_id
                if failures:
                    self.tray.notify(f"Couldn't restart {label}")
                else:
                    self.tray.notify(f"Resuming {label}")

            self._enqueue(job)
        except Exception:
            log.exception("Timer expiry handling failed for %s", service_id)

    def _handle_ipc_command(self, command):
        """Handle an IPC command from a CLI invocation."""
        action = command.get("action")

        if action == "ping":
            return {
                "status": "ok",
                "app": "SyncFreeze",
                "version": __version__,
                "ready": self._ready.is_set(),
                "pid": os.getpid(),
            }
        if self._closing:
            return {"status": "error", "message": "SyncFreeze is shutting down."}
        if not self._ready.wait(READY_WAIT):
            return {"status": "error", "message": "SyncFreeze is still starting. Try again."}

        if action == "pause":
            return self._ipc_pause(command.get("minutes", 5))

        elif action == "resume":
            return self._ipc_resume()

        elif action == "status":
            payload = self._status_payload()
            payload["status"] = "ok"
            return payload

        return {"status": "error", "message": f"Unknown action: {action}"}

    def _ipc_pause(self, minutes):
        problem = validate_minutes(minutes)
        if problem:
            return {"status": "error", "message": problem}
        ids = get_enabled_service_ids(self.config)
        if not ids:
            return {
                "status": "error",
                "message": "No sync services are selected. Choose them in Settings.",
            }
        label = self._label_for(ids)
        duration = "indefinitely" if minutes == 0 else f"for {_format_duration(minutes)}"
        result = self.do_pause(minutes)
        return self._action_response(
            result,
            done=f"{label} paused {duration}",
            requested=f"Pause of {label} requested {duration}",
            verb="stop",
        )

    def _ipc_resume(self):
        paused = self.timer_mgr.paused_ids()
        if not paused:
            return {"status": "ok", "message": "Nothing is paused"}
        label = self._label_for(paused)
        result = self.do_resume()
        return self._action_response(
            result,
            done=f"{label} resumed",
            requested=f"Resume of {label} requested",
            verb="restart",
        )

    def _action_response(self, result, done, requested, verb):
        """IPC reply that reports completion, not just acceptance."""
        if not result.done.wait(ACTION_WAIT):
            return {
                "status": "ok",
                "pending": True,
                "message": f"{requested}; still working in the background",
            }
        if result.skipped:
            return {"status": "error", "message": "SyncFreeze is shutting down."}
        if result.error:
            return {
                "status": "error",
                "message": f"{requested}, but it failed: {result.error}. See logs in {log_dir()}",
            }
        if result.failures:
            return {
                "status": "error",
                "message": (
                    f"Couldn't {verb} {', '.join(result.failures)}. "
                    f"See logs in {log_dir()}"
                ),
            }
        if result.superseded:
            return {"status": "ok", "message": f"{requested}, but a newer request replaced it"}
        return {"status": "ok", "message": done}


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


def _handle_bind_failure(exc, initial_command):
    """The IPC port is taken: defer to a running tray, or report the conflict."""
    try:
        send_command({"action": "ping"}, timeout=3.0)
    except (OSError, IPCError) as probe:
        log.error(
            "Could not bind %s:%d (%s) and no SyncFreeze answered there (%s)",
            "127.0.0.1", IPC_PORT, exc, probe,
        )
        message = (
            f"SyncFreeze couldn't start because port {IPC_PORT} is in use "
            "by another application or an unresponsive SyncFreeze."
        )
        print(f"ERROR: {message}", file=sys.stderr)
        show_message(message)
        return EXIT_STARTUP

    log.info("Another SyncFreeze tray is already running; this instance will exit")
    if not initial_command:
        return EXIT_OK
    try:
        response = send_command(initial_command, timeout=ACTION_CLIENT_TIMEOUT)
    except (OSError, IPCError) as fwd:
        log.error("Could not forward %r to the running tray: %s", initial_command, fwd)
        return EXIT_IPC
    log.info("Forwarded %r to the running tray: %s", initial_command, response.get("message"))
    return EXIT_OK if response.get("status") == "ok" else EXIT_FAILED


def _spawn_tray_detached(extra_args=()):
    """Start ``SyncFreeze.exe --tray`` as an independent background process.

    Packaged builds relaunch their own executable; source runs start
    ``python -m syncfreeze.main --tray``. Returns the ``Popen`` handle.
    """
    if is_frozen():
        cmd = [sys.executable, TRAY_FLAG] + list(extra_args)
    else:
        cmd = [sys.executable, "-m", "syncfreeze.main", TRAY_FLAG] + list(extra_args)

    env = os.environ.copy()
    if is_frozen():
        # Otherwise the onefile bootloader treats the tray as the launcher's
        # own child and reuses the launcher's _MEI temp dir, which the
        # launcher deletes when it exits.
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"

    kwargs = dict(
        cwd=executable_dir() if is_frozen() else project_root(),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )
    log.info("Starting tray process: %s", cmd)
    if sys.platform != "win32":
        return subprocess.Popen(cmd, start_new_session=True, **kwargs)
    flags = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    try:
        return subprocess.Popen(cmd, creationflags=flags | CREATE_BREAKAWAY_FROM_JOB, **kwargs)
    except OSError:
        # Jobs that forbid breakaway reject the flag outright.
        return subprocess.Popen(cmd, creationflags=flags, **kwargs)


def _ping(timeout=2.0):
    return send_command({"action": "ping"}, timeout=timeout)


def _wait_for_tray(proc, timeout=STARTUP_TIMEOUT):
    """Wait until a tray answers ping and reports ready. Returns (ok, detail)."""
    deadline = time.monotonic() + timeout
    detail = "timed out waiting for the tray to start"
    while time.monotonic() < deadline:
        try:
            response = _ping()
            # Trays older than this build do not report readiness.
            if response.get("ready", True):
                return True, None
        except ConnectionRefusedError:
            pass
        except (OSError, IPCError) as exc:
            detail = f"tray did not answer: {exc}"
        code = proc.poll() if proc is not None else None
        if code is not None:
            # A simultaneous launch may own the port; this tray then exits.
            try:
                if _ping().get("ready", True):
                    return True, None
            except (OSError, IPCError):
                pass
            return False, f"the tray process exited with code {code}"
        time.sleep(0.25)
    return False, detail


def _start_tray():
    """Spawn a tray and wait for it. Returns None on success, else an error message."""
    try:
        proc = _spawn_tray_detached()
    except OSError as exc:
        log.exception("Could not start the tray process")
        return f"Could not start the SyncFreeze tray: {exc}"
    ok, detail = _wait_for_tray(proc)
    if ok:
        return None
    log.error("Tray startup failed: %s", detail)
    return f"SyncFreeze could not start ({detail}). See logs in {log_dir()}"


def _client_timeout(command):
    if command["action"] in ("pause", "resume"):
        return ACTION_CLIENT_TIMEOUT
    return READY_WAIT + 10.0


def _report(command, response):
    """Print a tray reply and map it to an exit code."""
    if response.get("status") == "ok":
        if "message" in response:
            print(response["message"])
        elif command["action"] == "status":
            _print_status(response)
        return EXIT_OK
    print(f"Error: {response.get('message', 'Unknown error')}", file=sys.stderr)
    return EXIT_FAILED


def _error(message, code, popup=False):
    print(f"Error: {message}", file=sys.stderr)
    if popup:
        show_message(message)
    return code


def _build_parser():
    parser = argparse.ArgumentParser(
        prog="SyncFreeze",
        description="SyncFreeze - Temporarily pause file-sync services",
        epilog=(
            "Exit codes: 0 success, 1 action failed, 2 invalid arguments, "
            "3 tray not reachable, 4 tray failed to start."
        ),
    )
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument(
        "-t", "--time",
        type=float,
        metavar="MINUTES",
        help="Pause selected services for MINUTES (0 = indefinitely, decimals OK)",
    )
    actions.add_argument(
        "-r", "--resume",
        action="store_true",
        help="Resume selected services (overrides any active pause timer)",
    )
    actions.add_argument(
        "-s", "--status",
        action="store_true",
        help="Show current status",
    )
    parser.add_argument(
        "-v", "--version",
        action="version",
        version=f"SyncFreeze {version_label()}",
    )
    return parser


def run_cli(argv):
    """Launcher / command mode. Returns a process exit code."""
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        # -h / -v exit 0; usage errors exit 2.
        if exc.code is None:
            return EXIT_OK
        return exc.code if isinstance(exc.code, int) else EXIT_USAGE

    command = None
    if args.time is not None:
        problem = validate_minutes(args.time)
        if problem:
            print(f"ERROR: {problem}", file=sys.stderr)
            return EXIT_USAGE
        command = {"action": "pause", "minutes": args.time}
    elif args.resume:
        command = {"action": "resume"}
    elif args.status:
        command = {"action": "status"}

    if command is None:
        return _launch_tray_only()

    # Try to send to an existing running instance
    try:
        response = send_command(command, timeout=_client_timeout(command))
    except ConnectionRefusedError:
        if command["action"] == "status":
            print("SyncFreeze is not running.")
            return EXIT_OK
        # pause/resume with no running instance: start the tray, then forward.
        error = _start_tray()
        if error:
            return _error(error, EXIT_STARTUP)
        try:
            response = send_command(command, timeout=_client_timeout(command))
        except (OSError, IPCError) as exc:
            log.error("Tray started but %r could not be delivered: %s", command, exc)
            return _error(f"SyncFreeze started but did not accept the command: {exc}", EXIT_IPC)
    except socket.timeout:
        log.error("Tray did not answer %r in time", command)
        return _error("SyncFreeze is running but not responding.", EXIT_IPC)
    except (OSError, IPCError) as exc:
        log.error("IPC failure for %r: %s", command, exc)
        return _error(f"Could not reach SyncFreeze: {exc}", EXIT_IPC)

    code = _report(command, response)
    if code != EXIT_OK:
        log.warning("Command %r failed: %s", command, response.get("message"))
    return code


def _launch_tray_only():
    """No action requested: make sure a tray is running."""
    try:
        _ping()
        log.info("Tray already running; nothing to do")
        return EXIT_OK
    except ConnectionRefusedError:
        pass
    except (OSError, IPCError) as exc:
        log.error("Port %d is busy but not answering as SyncFreeze: %s", IPC_PORT, exc)
        return _error(
            f"SyncFreeze couldn't start because port {IPC_PORT} is in use "
            "by another application or an unresponsive SyncFreeze.",
            EXIT_IPC,
            popup=True,
        )
    error = _start_tray()
    if error:
        return _error(error, EXIT_STARTUP, popup=True)
    return EXIT_OK


def run_tray(argv):
    """Persistent tray mode (``--tray``). Returns a process exit code."""
    if sys.platform == "win32" and not is_frozen():
        import ctypes
        ctypes.windll.kernel32.FreeConsole()
        sys.stdout = open(os.devnull, "w")
        sys.stderr = open(os.devnull, "w")
    ensure_streams()
    setup_logging("tray")

    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("-t", "--time", type=float, dest="time", default=None)
    parser.add_argument("-r", "--resume", action="store_true")
    args, _ = parser.parse_known_args(argv)

    command = None
    if args.time is not None:
        problem = validate_minutes(args.time)
        if problem:
            log.error("Ignoring initial pause: %s", problem)
        else:
            command = {"action": "pause", "minutes": args.time}
    elif args.resume:
        command = {"action": "resume"}

    try:
        app = App()
        return app.run(initial_command=command)
    except Exception:
        log.critical("SyncFreeze tray failed", exc_info=True)
        show_message(f"SyncFreeze stopped because of an unexpected error. See logs in {log_dir()}")
        return EXIT_STARTUP


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if TRAY_FLAG in argv:
        argv.remove(TRAY_FLAG)
        return run_tray(argv)

    mode = attach_parent_console() if argv else None
    ensure_streams()
    if mode == MODE_CONSOLE:
        # The shell may already have redrawn its prompt; start on a fresh line.
        print()
    setup_logging("cli")
    try:
        return run_cli(argv)
    except Exception:
        log.critical("SyncFreeze command failed", exc_info=True)
        print(f"Error: unexpected failure. See logs in {log_dir()}", file=sys.stderr)
        return EXIT_FAILED
    finally:
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.flush()
            except Exception:
                pass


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
    sys.exit(main())
