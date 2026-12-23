"""App controller: pause/resume, timers, IPC replies, and shutdown safety."""
import threading
import time

import pytest

import syncfreeze.main as sfmain
from tests.conftest import wait_idle


def test_pause_stops_enabled_services(make_app, fake_procs):
    app = make_app()
    result = app.do_pause(5)
    assert result.done.wait(5)
    assert sorted(fake_procs.stopped) == ["dropbox", "onedrive"]
    assert result.failures == []
    assert set(app.timer_mgr.paused_ids()) == {"dropbox", "onedrive"}


def test_selective_pause_and_resume(make_app, fake_procs):
    app = make_app()
    app.do_pause(0, ["onedrive"]).done.wait(5)
    assert fake_procs.stopped == ["onedrive"]
    assert app.timer_mgr.get_state("onedrive")["indefinite"] is True
    assert app.timer_mgr.get_state("dropbox")["status"] == "running"
    app.do_resume(["onedrive"]).done.wait(5)
    assert fake_procs.started == ["onedrive"]
    assert app.timer_mgr.paused_ids() == []


def test_fractional_timer_expiry_restarts_service(make_app, fake_procs):
    app = make_app(enabled=["dropbox"])
    app.do_pause(0.002).done.wait(5)  # 0.12 s
    deadline = time.time() + 5
    while "dropbox" not in fake_procs.started and time.time() < deadline:
        time.sleep(0.05)
    assert fake_procs.started == ["dropbox"]
    assert app.timer_mgr.paused_ids() == []


def test_independent_timers(make_app, fake_procs):
    app = make_app()
    app.do_pause(0.002, ["dropbox"])
    app.do_pause(10, ["onedrive"])
    deadline = time.time() + 5
    while "dropbox" not in fake_procs.started and time.time() < deadline:
        time.sleep(0.05)
    wait_idle(app)
    assert fake_procs.started == ["dropbox"]
    assert app.timer_mgr.paused_ids() == ["onedrive"]


def test_pause_then_immediate_resume_ends_running(make_app, fake_procs):
    app = make_app(enabled=["dropbox"])
    gate = threading.Event()
    app._enqueue(gate.wait)  # hold the worker so both requests queue up
    pause = app.do_pause(5)
    resume = app.do_resume()
    gate.set()
    assert pause.done.wait(5) and resume.done.wait(5)
    assert pause.superseded is True
    assert fake_procs.stopped == []
    assert app.timer_mgr.paused_ids() == []


def test_resume_then_immediate_pause_ends_paused(make_app, fake_procs):
    app = make_app(enabled=["dropbox"])
    app.do_pause(5).done.wait(5)
    gate = threading.Event()
    app._enqueue(gate.wait)
    resume = app.do_resume()
    pause = app.do_pause(5)
    gate.set()
    assert resume.done.wait(5) and pause.done.wait(5)
    assert resume.superseded is True
    assert app.timer_mgr.paused_ids() == ["dropbox"]
    assert "dropbox" not in fake_procs.running_process_names()


def test_stop_failure_is_reported(make_app, fake_procs, caplog):
    app = make_app()
    fake_procs.fail_stop.add("dropbox")
    result = app.do_pause(5)
    assert result.done.wait(5)
    assert result.failures == ["Dropbox"]
    assert fake_procs.stopped == ["onedrive"]
    assert "Failed to stop Dropbox" in caplog.text


def test_service_still_running_after_stop_is_a_failure(make_app, fake_procs):
    app = make_app(enabled=["dropbox"])
    fake_procs.stuck.add("dropbox")
    result = app.do_pause(5)
    assert result.done.wait(5)
    assert result.failures == ["Dropbox"]


def test_failed_service_launch_is_logged(make_app, fake_procs, caplog):
    app = make_app(enabled=["dropbox"])
    app.do_pause(5).done.wait(5)
    fake_procs.fail_start.add("dropbox")
    result = app.do_resume()
    assert result.done.wait(5)
    assert result.failures == ["Dropbox"]
    assert "Failed to restart Dropbox" in caplog.text


def test_worker_logs_job_exceptions(make_app, caplog):
    app = make_app()

    def boom():
        raise RuntimeError("kaboom")

    app._enqueue(boom)
    wait_idle(app)
    assert "Service action failed" in caplog.text
    assert "kaboom" in caplog.text


def test_invalid_minutes_rejected(make_app):
    app = make_app()
    with pytest.raises(ValueError):
        app.do_pause(-1)
    with pytest.raises(ValueError):
        app.do_pause(float("nan"))


# ── IPC handler ───────────────────────────────────────────────────────────


def ready(app):
    app._ready.set()
    return app


def test_ipc_ping_before_ready(make_app):
    app = make_app()
    reply = app._handle_ipc_command({"action": "ping"})
    assert reply["status"] == "ok" and reply["ready"] is False
    assert reply["app"] == "SyncFreeze"


def test_ipc_pause_reports_completion(make_app, fake_procs):
    app = ready(make_app(enabled=["dropbox"]))
    reply = app._handle_ipc_command({"action": "pause", "minutes": 5})
    assert reply == {"status": "ok", "message": "Dropbox paused for 5 minutes"}
    assert fake_procs.stopped == ["dropbox"]


def test_ipc_pause_indefinite_message(make_app):
    app = ready(make_app(enabled=["dropbox"]))
    reply = app._handle_ipc_command({"action": "pause", "minutes": 0})
    assert reply["message"] == "Dropbox paused indefinitely"


def test_ipc_pause_failure_is_error(make_app, fake_procs):
    app = ready(make_app(enabled=["dropbox"]))
    fake_procs.fail_stop.add("dropbox")
    reply = app._handle_ipc_command({"action": "pause", "minutes": 5})
    assert reply["status"] == "error"
    assert "Couldn't stop Dropbox" in reply["message"]


def test_ipc_pause_pending_when_slow(make_app, monkeypatch):
    app = ready(make_app(enabled=["dropbox"]))
    monkeypatch.setattr(sfmain, "ACTION_WAIT", 0.05)
    gate = threading.Event()
    app._enqueue(gate.wait)
    try:
        reply = app._handle_ipc_command({"action": "pause", "minutes": 5})
    finally:
        gate.set()
    assert reply["status"] == "ok" and reply["pending"] is True
    assert "requested" in reply["message"]


def test_ipc_pause_without_enabled_services(make_app):
    app = ready(make_app(enabled=[]))
    reply = app._handle_ipc_command({"action": "pause", "minutes": 5})
    assert reply["status"] == "error"


@pytest.mark.parametrize("minutes", [-5, "5", None, float("inf"), 10**9])
def test_ipc_pause_rejects_bad_minutes(make_app, minutes):
    app = ready(make_app())
    reply = app._handle_ipc_command({"action": "pause", "minutes": minutes})
    assert reply["status"] == "error"
    assert app.timer_mgr.paused_ids() == []


def test_ipc_resume_nothing_paused(make_app):
    app = ready(make_app())
    assert app._handle_ipc_command({"action": "resume"}) == {
        "status": "ok", "message": "Nothing is paused",
    }


def test_ipc_resume_after_pause(make_app, fake_procs):
    app = ready(make_app())
    app._handle_ipc_command({"action": "pause", "minutes": 5})
    reply = app._handle_ipc_command({"action": "resume"})
    assert reply == {"status": "ok", "message": "Microsoft OneDrive & Dropbox resumed"}
    assert sorted(fake_procs.started) == ["dropbox", "onedrive"]


def test_ipc_status_payload(make_app):
    app = ready(make_app(enabled=["dropbox"]))
    app.do_pause(0).done.wait(5)
    reply = app._handle_ipc_command({"action": "status"})
    assert reply["status"] == "ok"
    assert reply["timer_state"] == "paused" and reply["indefinite"] is True
    assert reply["services"][0]["running"] is False


def test_ipc_unknown_action(make_app):
    app = ready(make_app())
    assert app._handle_ipc_command({"action": "explode"})["status"] == "error"


def test_ipc_while_closing(make_app):
    app = ready(make_app())
    app._closing = True
    assert app._handle_ipc_command({"action": "pause", "minutes": 1})["status"] == "error"


# ── Shutdown ──────────────────────────────────────────────────────────────


def test_shutdown_restarts_paused_services(make_app, fake_procs):
    app = make_app()
    app.do_pause(0).done.wait(5)
    app.ipc_server = type("S", (), {"stopped": False, "stop": lambda self: setattr(self, "stopped", True)})()
    app.shutdown()
    assert sorted(fake_procs.started) == ["dropbox", "onedrive"]
    assert app.timer_mgr.paused_ids() == []
    assert app.ipc_server.stopped is True
    app.tray.stop.assert_called_once()


def test_shutdown_continues_after_a_failed_restart(make_app, fake_procs, caplog):
    app = make_app()
    app.do_pause(0).done.wait(5)
    fake_procs.fail_start.add("dropbox")
    app.shutdown()
    assert fake_procs.started == ["onedrive"]
    assert "Could not restart on exit: Dropbox" in caplog.text
    app.tray.stop.assert_called_once()


def test_shutdown_restarts_services_whose_resume_never_ran(make_app, fake_procs):
    app = make_app(enabled=["dropbox"])
    app.do_pause(0).done.wait(5)
    gate = threading.Event()
    app._enqueue(gate.wait)
    app.do_resume()           # timer cleared, start job still queued
    threading.Timer(0.2, gate.set).start()
    app.shutdown()
    assert fake_procs.started == ["dropbox"]


def test_shutdown_restarts_services_disabled_while_paused(make_app, fake_procs):
    app = make_app()
    app.do_pause(0).done.wait(5)
    app.config["enabled_services"] = ["dropbox"]
    app.shutdown()
    assert sorted(fake_procs.started) == ["dropbox", "onedrive"]


def test_shutdown_skips_queued_pause(make_app, fake_procs):
    app = make_app(enabled=["dropbox"])
    gate = threading.Event()
    app._enqueue(gate.wait)
    pause = app.do_pause(5)
    threading.Timer(0.2, gate.set).start()
    app.shutdown()
    assert pause.done.wait(5)
    assert pause.skipped is True
    assert fake_procs.stopped == []
    assert "dropbox.exe" in fake_procs.running_process_names()


def test_shutdown_is_idempotent(make_app):
    app = make_app()
    app.shutdown()
    app.shutdown()
    app.tray.stop.assert_called_once()


def test_shutdown_tears_down_even_if_restart_logic_raises(make_app, monkeypatch):
    app = make_app()
    monkeypatch.setattr(app.timer_mgr, "paused_ids", lambda *a: 1 / 0)
    app.shutdown()
    app.tray.stop.assert_called_once()
