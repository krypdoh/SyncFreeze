import json
import logging
import os
import socket
import sys
import threading
import time


def _port_from_env(default=49152):
    """SYNCFREEZE_IPC_PORT lets tests run a second instance beside a real one."""
    try:
        port = int(os.environ.get("SYNCFREEZE_IPC_PORT", default))
    except ValueError:
        return default
    return port if 1024 <= port <= 65535 else default


IPC_PORT = _port_from_env()
IPC_HOST = "127.0.0.1"
DEFAULT_TIMEOUT = 5.0
MAX_MESSAGE_BYTES = 64 * 1024
CONNECT_RETRY_DELAY = 0.05

log = logging.getLogger("syncfreeze.ipc")


class IPCError(Exception):
    """The port answered, but not with a usable SyncFreeze response."""


class IPCServer:
    """TCP server that listens for commands from CLI invocations."""

    def __init__(self, handler):
        """
        Args:
            handler: Callable that takes a dict command and returns a dict response.
        """
        self._handler = handler
        self._server_socket = None
        self._thread = None
        self._running = False

    def start(self):
        """Start the IPC server. Raises OSError if port is already in use.

        The exclusive bind doubles as the single-instance lock.
        """
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if sys.platform == "win32":
                # SO_REUSEADDR on Windows lets a second process bind the same
                # port, which would allow duplicate tray instances.
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((IPC_HOST, IPC_PORT))
            # Clients disable SYN retransmission (_fail_fast_if_refused), so a
            # full backlog refuses them outright instead of retrying.
            sock.listen(socket.SOMAXCONN)
            sock.settimeout(1.0)  # Allow periodic check for shutdown
        except OSError:
            sock.close()
            raise
        self._server_socket = sock
        self._running = True

        self._thread = threading.Thread(target=self._serve, daemon=True, name="IPCServer")
        self._thread.start()

    def stop(self):
        """Stop the IPC server."""
        self._running = False
        if self._server_socket:
            try:
                self._server_socket.close()
            except OSError:
                pass

    def _serve(self):
        """Main server loop."""
        while self._running:
            try:
                conn, _ = self._server_socket.accept()
            except socket.timeout:
                continue
            except OSError:
                break

            threading.Thread(
                target=self._handle_client, args=(conn,), daemon=True, name="IPCClient",
            ).start()

    def _handle_client(self, conn):
        """Handle a single client connection."""
        try:
            conn.settimeout(5.0)
            data = _recv_line(conn)
            if not data:
                return
            try:
                command = json.loads(data.decode("utf-8").strip())
            except (UnicodeDecodeError, json.JSONDecodeError):
                command = None
            if not isinstance(command, dict):
                response = {"status": "error", "message": "Invalid request"}
            else:
                try:
                    response = self._handler(command)
                except Exception:
                    log.exception("IPC handler failed for action %r", command.get("action"))
                    response = {"status": "error", "message": "SyncFreeze hit an internal error. See the log."}
            conn.sendall((json.dumps(response) + "\n").encode("utf-8"))
        except (socket.timeout, OSError, IPCError) as exc:
            log.warning("IPC client connection failed: %s", exc)
        finally:
            conn.close()


def _recv_line(sock):
    data = b""
    while b"\n" not in data:
        chunk = sock.recv(4096)
        if not chunk:
            break
        data += chunk
        if len(data) > MAX_MESSAGE_BYTES:
            raise IPCError("IPC message too large")
    return data


_SIO_TCP_INITIAL_RTO = 0x98000011
_TCP_INITIAL_RTO_UNSPECIFIED_RTT = 0xFFFF
_TCP_INITIAL_RTO_NO_SYN_RETRANSMISSIONS = 0xFE


def _fail_fast_if_refused(sock):
    """Make connect() to a closed port fail immediately on Windows.

    By default Windows retransmits the SYN for ~2 s before reporting
    ConnectionRefusedError, which a short timeout turns into a timeout that
    is indistinguishable from a hung tray. Best effort; ignored on failure.
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        class _InitialRto(ctypes.Structure):
            _fields_ = [("Rtt", ctypes.c_ushort), ("MaxSynRetransmissions", ctypes.c_ubyte)]

        params = _InitialRto(
            _TCP_INITIAL_RTO_UNSPECIFIED_RTT, _TCP_INITIAL_RTO_NO_SYN_RETRANSMISSIONS,
        )
        returned = wintypes.DWORD()
        ctypes.windll.ws2_32.WSAIoctl(
            ctypes.c_size_t(sock.fileno()), wintypes.DWORD(_SIO_TCP_INITIAL_RTO),
            ctypes.byref(params), ctypes.sizeof(params), None, 0,
            ctypes.byref(returned), None, None,
        )
    except Exception:
        pass


def send_command(command, timeout=DEFAULT_TIMEOUT):
    """
    Send a command to the running SyncFreeze instance.

    Args:
        command: Dict to send (e.g., {"action": "pause", "minutes": 5})
        timeout: Seconds to wait for connect and for the reply.

    Returns:
        Dict response from the server.

    Raises:
        ConnectionRefusedError: If no instance is running.
        socket.timeout: If the instance did not answer in time.
        IPCError: If the reply was empty or not a JSON object.
        OSError: If the port is unreachable.
    """
    for attempt in range(2):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        _fail_fast_if_refused(sock)
        try:
            sock.connect((IPC_HOST, IPC_PORT))
            sock.sendall((json.dumps(command) + "\n").encode("utf-8"))
            data = _recv_line(sock)
            break
        except ConnectionRefusedError:
            if attempt:
                raise
        finally:
            sock.close()
        time.sleep(CONNECT_RETRY_DELAY)
    if not data.strip():
        raise IPCError("SyncFreeze closed the connection without replying.")
    try:
        response = json.loads(data.decode("utf-8").strip())
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise IPCError("Port 49152 answered with something that isn't SyncFreeze.") from exc
    if not isinstance(response, dict):
        raise IPCError("Port 49152 answered with something that isn't SyncFreeze.")
    return response


def is_instance_running():
    """Check if another SyncFreeze instance is already running."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(2.0)
        _fail_fast_if_refused(sock)
        sock.connect((IPC_HOST, IPC_PORT))
        sock.close()
        return True
    except (ConnectionRefusedError, OSError):
        return False
