"""Opt-in checks against the built dist\\SyncFreeze.exe.

    set SYNCFREEZE_LIVE_TESTS=1
    python -m pytest tests/test_live_exe.py -v

Each test runs the exe with its own IPC port and its own APPDATA/LOCALAPPDATA,
so it never talks to a real SyncFreeze tray and never sees your real config.
Pause tests only enable a sync client that is neither installed nor running,
so no real sync process can be stopped.
"""
import json
import os
import socket
import subprocess
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXE = os.path.join(ROOT, "dist", "SyncFreeze.exe")

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.environ.get("SYNCFREEZE_LIVE_TESTS") != "1", reason="set SYNCFREEZE_LIVE_TESTS=1",
    ),
    pytest.mark.skipif(sys.platform != "win32", reason="Windows only"),
    pytest.mark.skipif(not os.path.isfile(EXE), reason="build dist\\SyncFreeze.exe first"),
]


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _unused_service_id():
    from syncfreeze.process_mgr import is_service_running
    from syncfreeze.services import SERVICES, find_service_path

    for svc in SERVICES:
        if find_service_path(svc) is None and not is_service_running(svc.status_exes):
            return svc.id
    return None


@pytest.fixture
def sandbox(tmp_path):
    """Environment for an isolated SyncFreeze; kills its tray afterwards."""
    roaming = tmp_path / "roaming"
    (roaming / "SyncFreeze").mkdir(parents=True)
    (tmp_path / "local").mkdir()
    env = dict(os.environ)
    env.update(
        APPDATA=str(roaming),
        LOCALAPPDATA=str(tmp_path / "local"),
        SYNCFREEZE_IPC_PORT=str(_free_port()),
    )

    def configure(enabled):
        (roaming / "SyncFreeze" / "config.json").write_text(json.dumps({
            "notifications_enabled": False,
            "enabled_services": enabled,
            "service_paths": {},
            "check_updates_on_startup": False,
        }))

    configure([])
    box = type("Sandbox", (), {"env": env, "configure": staticmethod(configure), "path": tmp_path})
    yield box
    _kill_tray(env)


def _run(sandbox, *args, timeout=90):
    proc = subprocess.run(
        [EXE, *args], env=sandbox.env, capture_output=True, text=True, timeout=timeout,
    )
    return proc.returncode, proc.stdout + proc.stderr


def _tray_pids(env):
    import psutil

    pids = []
    for proc in psutil.process_iter(["name", "cmdline", "environ"]):
        try:
            if (proc.info["name"] or "").lower() != "syncfreeze.exe":
                continue
            if "--tray" not in (proc.info["cmdline"] or []):
                continue
            penv = proc.environ()
            if penv.get("SYNCFREEZE_IPC_PORT") == env["SYNCFREEZE_IPC_PORT"]:
                pids.append(proc.pid)
        except (psutil.AccessDenied, psutil.NoSuchProcess):
            continue
    return pids


def _kill_tray(env):
    import psutil

    for pid in _tray_pids(env):
        try:
            psutil.Process(pid).kill()
        except psutil.NoSuchProcess:
            pass


def test_version_and_help(sandbox):
    code, out = _run(sandbox, "-v")
    assert code == 0 and "SyncFreeze v" in out
    code, out = _run(sandbox, "-h")
    assert code == 0 and "usage: SyncFreeze" in out and "--tray" not in out


def test_usage_errors(sandbox):
    assert _run(sandbox, "-t", "-1")[0] == 2
    assert _run(sandbox, "-t", "5", "-r")[0] == 2


def test_status_without_tray(sandbox):
    code, out = _run(sandbox, "-s")
    assert code == 0 and "not running" in out


def test_cold_start_pause_resume_and_single_instance(sandbox):
    sid = _unused_service_id()
    if sid is None:
        pytest.skip("every supported sync client is installed or running here")
    sandbox.configure([sid])

    code, out = _run(sandbox, "-t", "5")
    assert code == 0, out
    assert "paused for 5 minutes" in out
    assert len(_tray_pids(sandbox.env)) == 2  # onefile bootloader + app

    code, out = _run(sandbox, "-s")
    assert code == 0 and "SyncFreeze state: Paused" in out

    code, out = _run(sandbox, "-t", ".5")
    assert code == 0 and "30 seconds" in out

    code, out = _run(sandbox, "-r")
    assert code == 0 and "resumed" in out

    assert _run(sandbox)[0] == 0  # no args while running
    time.sleep(1)
    assert len(_tray_pids(sandbox.env)) == 2


def test_pause_without_enabled_services_fails(sandbox):
    code, out = _run(sandbox, "-t", "1")
    assert code == 1
    assert "No sync services are selected" in out


def test_simultaneous_launches_make_one_tray(sandbox):
    procs = [
        subprocess.Popen([EXE], env=sandbox.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        for _ in range(5)
    ]
    for proc in procs:
        assert proc.wait(90) == 0
    time.sleep(1)
    assert len(_tray_pids(sandbox.env)) == 2
