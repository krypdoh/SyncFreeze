"""Shared fixtures. Nothing here touches real processes or the real config.

Every process-management call made by ``syncfreeze.main`` is replaced by
``FakeProcesses``, so unit tests can never stop Dropbox, OneDrive, etc.
"""
import socket
import threading
from unittest import mock

import pytest

import syncfreeze.ipc as ipc
import syncfreeze.main as sfmain
from syncfreeze.services import SERVICES_BY_ID


class FakeProcesses:
    """In-memory stand-in for the Windows process table."""

    def __init__(self, running=()):
        self.lock = threading.Lock()
        self.running = {name.lower() for name in running}
        self.stopped = []
        self.started = []
        self.fail_start = set()   # service ids whose start raises
        self.fail_stop = set()    # service ids whose stop raises
        self.stuck = set()        # service ids that survive stop

    def _svc_for(self, names):
        lowered = {n.lower() for n in names}
        for svc in SERVICES_BY_ID.values():
            if lowered & {n.lower() for n in svc.stop_exes}:
                return svc
        return None

    def stop_service(self, exe_names, **_kwargs):
        svc = self._svc_for(exe_names)
        if svc and svc.id in self.fail_stop:
            raise OSError(f"cannot stop {svc.id}")
        with self.lock:
            self.stopped.append(svc.id if svc else None)
            if svc and svc.id in self.stuck:
                return None
            for name in exe_names:
                self.running.discard(name.lower())
        return f"C:\\fake\\{svc.exe}" if svc else None

    def start_service(self, path):
        exe = path.rsplit("\\", 1)[-1].lower()
        svc = next((s for s in SERVICES_BY_ID.values() if s.exe.lower() == exe), None)
        if svc and svc.id in self.fail_start:
            raise OSError(f"cannot start {svc.id}")
        with self.lock:
            self.started.append(svc.id if svc else exe)
            self.running.add(exe)

    def is_service_running(self, exe_names):
        with self.lock:
            return any(n.lower() in self.running for n in exe_names)

    def running_process_names(self):
        with self.lock:
            return set(self.running)


@pytest.fixture
def fake_procs():
    return FakeProcesses(running=["Dropbox.exe", "OneDrive.exe"])


@pytest.fixture
def make_app(fake_procs, monkeypatch):
    """Build an App with fake processes, an in-memory config and a mock tray."""
    created = []

    def _make(enabled=("dropbox", "onedrive")):
        config = {
            "notifications_enabled": False,
            "enabled_services": list(enabled),
            "service_paths": {},
            "check_updates_on_startup": False,
        }
        monkeypatch.setattr(sfmain, "load_config", lambda: config)
        monkeypatch.setattr(sfmain, "remember_service_path", lambda *a, **k: None)
        monkeypatch.setattr(
            sfmain, "get_service_path", lambda cfg, svc: f"C:\\fake\\{svc.exe}"
        )
        monkeypatch.setattr(sfmain, "stop_service", fake_procs.stop_service)
        monkeypatch.setattr(sfmain, "start_service", fake_procs.start_service)
        monkeypatch.setattr(sfmain, "is_service_running", fake_procs.is_service_running)
        monkeypatch.setattr(sfmain, "running_process_names", fake_procs.running_process_names)
        app = sfmain.App()
        app.tray = mock.MagicMock()
        created.append(app)
        return app

    yield _make
    for app in created:
        app._closing = True


@pytest.fixture
def free_port(monkeypatch):
    """Point the IPC client and server at an unused port instead of 49152."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    monkeypatch.setattr(ipc, "IPC_PORT", port)
    return port


def wait_idle(app, timeout=5.0):
    """Block until every queued action has run."""
    marker = threading.Event()
    app._enqueue(lambda: None, on_done=marker.set)
    assert marker.wait(timeout), "action worker did not drain"
