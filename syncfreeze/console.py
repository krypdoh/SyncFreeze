"""Console output for the windowed (GUI-subsystem) SyncFreeze.exe.

A GUI-subsystem process starts without a console, so ``sys.stdout`` and
``sys.stderr`` are ``None``. For command-line use we rebind them to:

1. inherited standard handles when the caller redirected output to a file or
   pipe (``SyncFreeze.exe -s > out.txt``, ``| findstr``, PowerShell capture), or
2. the invoking terminal via ``AttachConsole(ATTACH_PARENT_PROCESS)``.

Limitation: interactive cmd.exe and PowerShell do not wait for GUI-subsystem
programs, so the prompt can return before our output is printed and
``%ERRORLEVEL%`` / ``$LASTEXITCODE`` is not updated. Batch files, redirected
or piped output, ``start /wait`` and ``Start-Process -Wait`` do wait.
"""
import locale
import os
import sys

MODE_NONE = None
MODE_INHERITED = "inherited"
MODE_CONSOLE = "console"

_STD_OUTPUT_HANDLE = -11
_STD_ERROR_HANDLE = -12
_ATTACH_PARENT_PROCESS = 0xFFFFFFFF
_FILE_TYPE_DISK = 1
_FILE_TYPE_PIPE = 3
_MB_ICONERROR = 0x10
_MB_ICONINFORMATION = 0x40
_MB_SETFOREGROUND = 0x10000


def _kernel32():
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetStdHandle.argtypes = [wintypes.DWORD]
    k32.GetStdHandle.restype = wintypes.HANDLE
    k32.GetFileType.argtypes = [wintypes.HANDLE]
    k32.GetFileType.restype = wintypes.DWORD
    k32.AttachConsole.argtypes = [wintypes.DWORD]
    k32.AttachConsole.restype = wintypes.BOOL
    k32.GetConsoleOutputCP.restype = wintypes.UINT
    return k32


def _redirected_stream(k32, std_id):
    """Text stream over an inherited file/pipe handle, or None."""
    import ctypes
    import msvcrt

    handle = k32.GetStdHandle(ctypes.c_ulong(std_id & 0xFFFFFFFF).value)
    if not handle or handle == ctypes.c_void_p(-1).value:
        return None
    if k32.GetFileType(handle) not in (_FILE_TYPE_DISK, _FILE_TYPE_PIPE):
        return None
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_WRONLY)
        return open(
            fd, "w", encoding=locale.getpreferredencoding(False),
            errors="replace", buffering=1,
        )
    except OSError:
        return None


def _bootloader_parent_ppid():
    """PID that launched our onefile bootloader, or None.

    In a onefile build Python runs in a child of the bootloader, and the
    bootloader (GUI subsystem) has no console of its own to attach to.
    """
    if not getattr(sys, "frozen", False):
        return None
    try:
        import psutil

        parent = psutil.Process().parent()
        if parent is None:
            return None
        if os.path.normcase(parent.exe()) != os.path.normcase(sys.executable):
            return None
        return parent.ppid()
    except Exception:
        return None


def _attach_caller_console(k32):
    if k32.AttachConsole(_ATTACH_PARENT_PROCESS):
        return True
    pid = _bootloader_parent_ppid()
    return bool(pid) and bool(k32.AttachConsole(pid))


def _console_stream():
    try:
        return open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
    except OSError:
        return None


def attach_parent_console():
    """Make print() reach the caller. Returns MODE_INHERITED, MODE_CONSOLE or None.

    No-op when streams already work (source runs under python.exe).
    """
    if sys.platform != "win32":
        return MODE_NONE
    if sys.stdout is not None and sys.stderr is not None:
        return MODE_NONE
    try:
        k32 = _kernel32()
    except (OSError, AttributeError):
        return MODE_NONE

    mode = MODE_NONE
    out = _redirected_stream(k32, _STD_OUTPUT_HANDLE)
    err = _redirected_stream(k32, _STD_ERROR_HANDLE)
    if out is not None or err is not None:
        mode = MODE_INHERITED
    if (out is None or err is None) and _attach_caller_console(k32):
        if out is None:
            out = _console_stream()
        if err is None:
            err = _console_stream()
        if mode is MODE_NONE:
            mode = MODE_CONSOLE
    if out is not None:
        sys.stdout = out
    if err is not None:
        sys.stderr = err
    return mode


def ensure_streams():
    """Give print() somewhere harmless to go when no console is available."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")


def show_message(text, error=True):
    """Modal message box for failures nobody would otherwise see (no console)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        flags = (_MB_ICONERROR if error else _MB_ICONINFORMATION) | _MB_SETFOREGROUND
        ctypes.windll.user32.MessageBoxW(None, str(text), "SyncFreeze", flags)
    except Exception:
        pass
