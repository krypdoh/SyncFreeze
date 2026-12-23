"""Self-launching tray process and startup waits (no real processes)."""
import os
import sys
from unittest import mock

import pytest

import syncfreeze.main as sfmain


@pytest.fixture
def popen(monkeypatch):
    fake = mock.MagicMock(name="Popen")
    monkeypatch.setattr(sfmain.subprocess, "Popen", fake)
    return fake


def test_frozen_spawn_relaunches_same_exe(monkeypatch, popen):
    monkeypatch.setattr(sfmain, "is_frozen", lambda: True)
    monkeypatch.setattr(sys, "executable", r"C:\Apps\SyncFreeze\SyncFreeze.exe")
    monkeypatch.setattr(sfmain, "executable_dir", lambda: r"C:\Apps\SyncFreeze")
    sfmain._spawn_tray_detached()
    args, kwargs = popen.call_args
    assert args[0] == [r"C:\Apps\SyncFreeze\SyncFreeze.exe", "--tray"]
    assert kwargs["env"]["PYINSTALLER_RESET_ENVIRONMENT"] == "1"
    assert kwargs["cwd"] == r"C:\Apps\SyncFreeze"
    assert kwargs["stdin"] is sfmain.subprocess.DEVNULL
    if sys.platform == "win32":
        assert kwargs["creationflags"] & sfmain.DETACHED_PROCESS


def test_source_spawn_runs_module(monkeypatch, popen):
    monkeypatch.setattr(sfmain, "is_frozen", lambda: False)
    sfmain._spawn_tray_detached()
    args, kwargs = popen.call_args
    assert args[0][1:] == ["-m", "syncfreeze.main", "--tray"]
    assert "PYINSTALLER_RESET_ENVIRONMENT" not in kwargs["env"] or \
        os.environ.get("PYINSTALLER_RESET_ENVIRONMENT")
    assert os.path.isdir(os.path.join(kwargs["cwd"], "syncfreeze"))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows creation flags")
def test_breakaway_falls_back(monkeypatch, popen):
    monkeypatch.setattr(sfmain, "is_frozen", lambda: False)
    popen.side_effect = [OSError("access denied"), mock.MagicMock()]
    sfmain._spawn_tray_detached()
    first, second = popen.call_args_list
    assert first.kwargs["creationflags"] & sfmain.CREATE_BREAKAWAY_FROM_JOB
    assert not second.kwargs["creationflags"] & sfmain.CREATE_BREAKAWAY_FROM_JOB


def test_wait_for_tray_ready(monkeypatch):
    replies = iter([ConnectionRefusedError(), {"status": "ok", "ready": False},
                    {"status": "ok", "ready": True}])

    def ping(timeout=2.0):
        reply = next(replies)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(sfmain, "_ping", ping)
    monkeypatch.setattr(sfmain.time, "sleep", lambda s: None)
    proc = mock.MagicMock()
    proc.poll.return_value = None
    assert sfmain._wait_for_tray(proc, timeout=5) == (True, None)


def test_wait_for_tray_detects_dead_process(monkeypatch):
    def refused(timeout=2.0):
        raise ConnectionRefusedError()

    monkeypatch.setattr(sfmain, "_ping", refused)
    proc = mock.MagicMock()
    proc.poll.return_value = 1
    ok, detail = sfmain._wait_for_tray(proc, timeout=5)
    assert not ok and "exited with code 1" in detail


def test_wait_for_tray_accepts_racing_winner(monkeypatch):
    """Our tray lost the bind race and exited, but another tray answers."""
    calls = iter([ConnectionRefusedError(), {"status": "ok", "ready": True}])

    def ping(timeout=2.0):
        reply = next(calls)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(sfmain, "_ping", ping)
    proc = mock.MagicMock()
    proc.poll.return_value = 0
    assert sfmain._wait_for_tray(proc, timeout=5) == (True, None)


def test_start_tray_reports_spawn_error(monkeypatch):
    monkeypatch.setattr(sfmain, "_spawn_tray_detached", mock.MagicMock(side_effect=OSError("nope")))
    assert "nope" in sfmain._start_tray()


def test_bind_failure_defers_to_running_tray(monkeypatch):
    sent = []

    def fake_send(command, timeout):
        sent.append(command)
        return {"status": "ok", "message": "ok"}

    monkeypatch.setattr(sfmain, "send_command", fake_send)
    code = sfmain._handle_bind_failure(OSError("in use"), {"action": "pause", "minutes": 1})
    assert code == sfmain.EXIT_OK
    assert sent == [{"action": "ping"}, {"action": "pause", "minutes": 1}]


def test_bind_failure_with_foreign_port_owner(monkeypatch):
    def refused(command, timeout):
        raise ConnectionRefusedError()

    shown = []
    monkeypatch.setattr(sfmain, "send_command", refused)
    monkeypatch.setattr(sfmain, "show_message", shown.append)
    assert sfmain._handle_bind_failure(OSError("in use"), None) == sfmain.EXIT_STARTUP
    assert shown and "49152" in shown[0]


def test_run_returns_bind_failure_code(make_app, monkeypatch):
    app = make_app()

    class BusyServer:
        def __init__(self, handler):
            pass

        def start(self):
            raise OSError("in use")

    monkeypatch.setattr(sfmain, "IPCServer", BusyServer)
    monkeypatch.setattr(sfmain, "enable_dpi", lambda: None)
    monkeypatch.setattr(sfmain, "_handle_bind_failure", lambda exc, cmd: 42)
    assert app.run() == 42
    app.tray.start.assert_not_called()
