"""Launcher / CLI behavior: arguments, IPC forwarding, and exit codes."""
import socket
from unittest import mock

import pytest

import syncfreeze.main as sfmain
from syncfreeze.ipc import IPCError


@pytest.fixture
def no_spawn(monkeypatch):
    spawn = mock.MagicMock(side_effect=AssertionError("tray must not be spawned"))
    monkeypatch.setattr(sfmain, "_spawn_tray_detached", spawn)
    return spawn


def run(argv):
    return sfmain.run_cli(argv)


def test_help_exits_zero(capsys, no_spawn):
    assert run(["-h"]) == sfmain.EXIT_OK
    out = capsys.readouterr().out
    assert "usage: SyncFreeze" in out
    assert "--tray" not in out


def test_version_exits_zero(capsys, no_spawn):
    assert run(["-v"]) == sfmain.EXIT_OK
    assert "SyncFreeze v" in capsys.readouterr().out


@pytest.mark.parametrize("value", ["-1", "nan", "inf", "100000000"])
def test_bad_durations_are_usage_errors(value, capsys, no_spawn):
    assert run(["-t", value]) == sfmain.EXIT_USAGE
    assert "ERROR" in capsys.readouterr().err


def test_non_numeric_duration_is_usage_error(no_spawn):
    assert run(["-t", "soon"]) == sfmain.EXIT_USAGE


@pytest.mark.parametrize("argv", [["-t", "5", "-r"], ["-r", "-s"], ["-t", "1", "-s"]])
def test_conflicting_arguments(argv, capsys, no_spawn):
    assert run(argv) == sfmain.EXIT_USAGE
    assert "not allowed with" in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv, minutes",
    [(["-t", "5"], 5.0), (["-t", ".5"], 0.5), (["-t", "0"], 0.0)],
)
def test_pause_forwards_minutes(argv, minutes, monkeypatch, capsys, no_spawn):
    sent = []

    def fake_send(command, timeout):
        sent.append(command)
        return {"status": "ok", "message": "Dropbox paused"}

    monkeypatch.setattr(sfmain, "send_command", fake_send)
    assert run(argv) == sfmain.EXIT_OK
    assert sent == [{"action": "pause", "minutes": minutes}]
    assert "Dropbox paused" in capsys.readouterr().out


def test_resume_forwards(monkeypatch, no_spawn):
    sent = []
    monkeypatch.setattr(
        sfmain, "send_command",
        lambda c, timeout: sent.append(c) or {"status": "ok", "message": "resumed"},
    )
    assert run(["-r"]) == sfmain.EXIT_OK
    assert sent == [{"action": "resume"}]


def test_error_response_exits_nonzero(monkeypatch, capsys, no_spawn):
    monkeypatch.setattr(
        sfmain, "send_command",
        lambda c, timeout: {"status": "error", "message": "Couldn't stop Dropbox"},
    )
    assert run(["-t", "5"]) == sfmain.EXIT_FAILED
    assert "Couldn't stop Dropbox" in capsys.readouterr().err


def test_status_prints_table(monkeypatch, capsys, no_spawn):
    payload = {
        "status": "ok",
        "services": [{
            "id": "dropbox", "name": "Dropbox", "running": False,
            "timer_state": "paused", "indefinite": False, "remaining": 65,
        }],
        "timer_state": "paused", "indefinite": False, "remaining": 65,
    }
    monkeypatch.setattr(sfmain, "send_command", lambda c, timeout: payload)
    assert run(["-s"]) == sfmain.EXIT_OK
    out = capsys.readouterr().out
    assert "Dropbox: Stopped (paused 01:05 left)" in out
    assert "SyncFreeze state: Paused" in out


def test_status_when_not_running(monkeypatch, capsys, no_spawn):
    def refused(c, timeout):
        raise ConnectionRefusedError()

    monkeypatch.setattr(sfmain, "send_command", refused)
    assert run(["-s"]) == sfmain.EXIT_OK
    assert "SyncFreeze is not running." in capsys.readouterr().out


def test_unresponsive_tray_is_ipc_error(monkeypatch, capsys, no_spawn):
    def timeout(c, timeout):
        raise socket.timeout()

    monkeypatch.setattr(sfmain, "send_command", timeout)
    assert run(["-t", "5"]) == sfmain.EXIT_IPC
    assert "not responding" in capsys.readouterr().err


def test_foreign_listener_is_ipc_error(monkeypatch, no_spawn):
    def garbage(c, timeout):
        raise IPCError("not SyncFreeze")

    monkeypatch.setattr(sfmain, "send_command", garbage)
    assert run(["-r"]) == sfmain.EXIT_IPC


def test_pause_starts_tray_then_forwards(monkeypatch, capsys):
    calls = []

    def fake_send(command, timeout):
        calls.append(command)
        if len(calls) == 1:
            raise ConnectionRefusedError()
        return {"status": "ok", "message": "Dropbox paused for 5 minutes"}

    monkeypatch.setattr(sfmain, "send_command", fake_send)
    monkeypatch.setattr(sfmain, "_start_tray", lambda: None)
    assert run(["-t", "5"]) == sfmain.EXIT_OK
    assert calls == [{"action": "pause", "minutes": 5.0}] * 2
    assert "paused for 5 minutes" in capsys.readouterr().out


def test_tray_startup_failure_exits_nonzero(monkeypatch, capsys):
    def refused(c, timeout):
        raise ConnectionRefusedError()

    monkeypatch.setattr(sfmain, "send_command", refused)
    monkeypatch.setattr(sfmain, "_start_tray", lambda: "tray exited with code 1")
    assert run(["-r"]) == sfmain.EXIT_STARTUP
    assert "tray exited" in capsys.readouterr().err


def test_no_args_with_running_tray_does_not_spawn(monkeypatch, no_spawn):
    monkeypatch.setattr(sfmain, "_ping", lambda timeout=2.0: {"status": "ok", "ready": True})
    assert run([]) == sfmain.EXIT_OK
    no_spawn.assert_not_called()


def test_no_args_without_tray_spawns_once(monkeypatch):
    def refused(timeout=2.0):
        raise ConnectionRefusedError()

    started = []
    monkeypatch.setattr(sfmain, "_ping", refused)
    monkeypatch.setattr(sfmain, "_start_tray", lambda: started.append(1))
    assert run([]) == sfmain.EXIT_OK
    assert started == [1]


def test_main_routes_tray_flag(monkeypatch):
    seen = []
    monkeypatch.setattr(sfmain, "run_tray", lambda argv: seen.append(argv) or 0)
    assert sfmain.main(["--tray", "-t", "5"]) == 0
    assert seen == [["-t", "5"]]


def test_format_duration():
    assert sfmain._format_duration(0.5) == "30 seconds"
    assert sfmain._format_duration(5) == "5 minutes"
    assert sfmain._format_duration(1) == "1 minute"
    assert sfmain._format_duration(60) == "1 hour"
    assert sfmain._format_duration(90) == "1.5 hours"
