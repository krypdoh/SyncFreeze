"""IPC server/client over a private localhost port."""
import json
import socket
import sys
import threading

import pytest

import syncfreeze.ipc as ipc
from syncfreeze.ipc import IPCError, IPCServer, send_command


@pytest.fixture
def server(free_port):
    servers = []

    def _start(handler):
        srv = IPCServer(handler)
        srv.start()
        servers.append(srv)
        return srv

    yield _start
    for srv in servers:
        srv.stop()


def test_round_trip(server):
    server(lambda cmd: {"status": "ok", "echo": cmd})
    assert send_command({"action": "ping"}) == {"status": "ok", "echo": {"action": "ping"}}


def test_concurrent_clients(server):
    server(lambda cmd: {"status": "ok", "n": cmd["n"]})
    results = {}

    def call(n):
        results[n] = send_command({"n": n})["n"]

    threads = [threading.Thread(target=call, args=(n,)) for n in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert results == {n: n for n in range(10)}


def test_handler_exception_returns_error(server, caplog):
    def boom(cmd):
        raise RuntimeError("bad")

    server(boom)
    reply = send_command({"action": "pause"})
    assert reply["status"] == "error"
    assert "IPC handler failed" in caplog.text


def test_invalid_json_returns_error(server, free_port):
    server(lambda cmd: {"status": "ok"})
    with socket.create_connection(("127.0.0.1", free_port), timeout=5) as sock:
        sock.sendall(b"not json\n")
        reply = json.loads(sock.makefile().readline())
    assert reply["status"] == "error"


def test_not_running_raises_connection_refused(free_port):
    with pytest.raises(ConnectionRefusedError):
        send_command({"action": "ping"}, timeout=2)


def test_silent_listener_times_out(free_port):
    sock = socket.socket()
    sock.bind(("127.0.0.1", free_port))
    sock.listen(1)
    try:
        with pytest.raises(socket.timeout):
            send_command({"action": "ping"}, timeout=0.5)
    finally:
        sock.close()


def test_closed_without_reply_is_ipc_error(free_port):
    sock = socket.socket()
    sock.bind(("127.0.0.1", free_port))
    sock.listen(1)

    def accept_and_close():
        conn, _ = sock.accept()
        conn.recv(1024)
        conn.close()

    t = threading.Thread(target=accept_and_close)
    t.start()
    try:
        with pytest.raises(IPCError):
            send_command({"action": "ping"}, timeout=2)
    finally:
        t.join(5)
        sock.close()


@pytest.mark.skipif(sys.platform != "win32", reason="SO_EXCLUSIVEADDRUSE is Windows-only")
def test_second_server_cannot_bind(server):
    server(lambda cmd: {"status": "ok"})
    with pytest.raises(OSError):
        IPCServer(lambda cmd: {}).start()


@pytest.mark.skipif(sys.platform != "win32", reason="SO_EXCLUSIVEADDRUSE is Windows-only")
def test_simultaneous_starts_yield_one_server(free_port):
    winners, errors = [], []
    barrier = threading.Barrier(8)

    def attempt():
        srv = IPCServer(lambda cmd: {"status": "ok"})
        barrier.wait()
        try:
            srv.start()
            winners.append(srv)
        except OSError:
            errors.append(1)

    threads = [threading.Thread(target=attempt) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    try:
        assert len(winners) == 1
        assert len(errors) == 7
    finally:
        for srv in winners:
            srv.stop()
