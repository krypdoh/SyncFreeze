import subprocess
import sys
import time

import psutil

CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
WM_CLOSE = 0x0010


def _as_list(exe_names):
    if isinstance(exe_names, str):
        return [exe_names]
    return list(exe_names)


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _TH32CS_SNAPPROCESS = 0x00000002
    _INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value

    class _PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    _kernel32 = ctypes.windll.kernel32
    _kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    _kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    def _snapshot():
        """Return [(pid, lowercase exe name)] using Toolhelp32 (~10 ms).

        psutil.process_iter takes close to a second on busy machines because it
        opens every process; this only reads the kernel's process list.
        """
        handle = _kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
        if not handle or handle == _INVALID_HANDLE_VALUE:
            return _psutil_snapshot()
        entries = []
        try:
            entry = _PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
            ok = _kernel32.Process32FirstW(handle, ctypes.byref(entry))
            while ok:
                entries.append((int(entry.th32ProcessID), entry.szExeFile.lower()))
                ok = _kernel32.Process32NextW(handle, ctypes.byref(entry))
        finally:
            _kernel32.CloseHandle(handle)
        return entries
else:
    def _snapshot():
        return _psutil_snapshot()


def _psutil_snapshot():
    entries = []
    for proc in psutil.process_iter(["name"]):
        try:
            name = proc.info.get("name")
            if name:
                entries.append((proc.pid, name.lower()))
        except (psutil.AccessDenied, psutil.NoSuchProcess):
            continue
    return entries


def running_process_names():
    """Return the lowercase names of currently running processes."""
    return {name for _pid, name in _snapshot()}


def is_service_running(exe_names):
    """Check if any process matching any of ``exe_names`` is running."""
    targets = {name.lower() for name in _as_list(exe_names)}
    if not targets:
        return False
    return bool(targets & running_process_names())


def _matching_processes(exe_names):
    """Return psutil.Process objects for processes named in ``exe_names``."""
    targets = {name.lower() for name in _as_list(exe_names)}
    procs = []
    for pid, name in _snapshot():
        if name in targets:
            try:
                procs.append(psutil.Process(pid))
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    return procs


def _proc_name(proc):
    try:
        return (proc.name() or "").lower()
    except (psutil.AccessDenied, psutil.NoSuchProcess):
        return ""


def _cmdline_blob(proc):
    try:
        parts = proc.cmdline() or []
    except (psutil.AccessDenied, psutil.NoSuchProcess):
        parts = []
    return " ".join(parts).lower()


def _wait_until_stopped(exe_names, timeout=8.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not is_service_running(exe_names):
            return True
        time.sleep(0.15)
    return not is_service_running(exe_names)


def _close_windows_for_pids(pids):
    if sys.platform != "win32" or not pids:
        return
    user32 = ctypes.windll.user32
    wanted = set(int(pid) for pid in pids)
    EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _each(hwnd, _lparam):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in wanted:
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        return True

    user32.EnumWindows(EnumWindowsProc(_each), 0)


def _taskkill_soft(exe_names):
    if sys.platform != "win32":
        return
    for name in _as_list(exe_names):
        try:
            subprocess.run(
                ["taskkill", "/IM", name],
                creationflags=CREATE_NO_WINDOW,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=4,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue


def _hard_kill_processes(procs):
    for proc in procs:
        try:
            proc.kill()
        except (psutil.AccessDenied, psutil.NoSuchProcess):
            continue
    for proc in procs:
        try:
            proc.wait(timeout=2)
        except (psutil.TimeoutExpired, psutil.NoSuchProcess, psutil.AccessDenied):
            continue


def _split_by_cmdline(procs, needles):
    first, rest = [], []
    for proc in procs:
        blob = _cmdline_blob(proc)
        if any(needle in blob for needle in needles):
            first.append(proc)
        else:
            rest.append(proc)
    return first, rest


def stop_service(
    exe_names,
    path_exe=None,
    capture_exes=None,
    quit_args=None,
    force_kill=True,
    kill_first_cmdline=None,
):
    """Stop all processes matching any of ``exe_names``.

    When ``kill_first_cmdline`` is set (substring list), matching processes are
    force-killed first — used for Dropbox's ``exit-monitor`` / crashpad helpers
    so they cannot show the "unexpectedly quit" dialog.

    Returns a captured executable path for restart, or None.
    """
    names = _as_list(exe_names)
    if not names:
        return None
    priority = [n.lower() for n in (capture_exes or [path_exe or names[-1]])]
    procs = _matching_processes(names)
    if not procs:
        return None

    found = {}
    for proc in procs:
        name = _proc_name(proc)
        if not name or name in found:
            continue
        try:
            exe = proc.exe()
        except (psutil.AccessDenied, psutil.NoSuchProcess):
            exe = None
        if exe:
            found[name] = exe

    exe_path = None
    for key in priority:
        if key in found:
            exe_path = found[key]
            break

    needles = [s.lower() for s in (kill_first_cmdline or [])]
    if needles:
        first, procs = _split_by_cmdline(procs, needles)
        _hard_kill_processes(first)

    if quit_args and exe_path:
        try:
            subprocess.Popen(
                [exe_path, *list(quit_args)],
                creationflags=CREATE_NO_WINDOW | DETACHED_PROCESS,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
            )
        except OSError:
            pass
        if _wait_until_stopped(names, timeout=3.0):
            return exe_path

    _close_windows_for_pids([p.pid for p in procs])
    if _wait_until_stopped(names, timeout=1.5):
        return exe_path

    if not force_kill:
        _taskkill_soft(names)
        _wait_until_stopped(names, timeout=4.0)
        return exe_path

    remaining = _matching_processes(names)
    if needles:
        late, remaining = _split_by_cmdline(remaining, needles)
        _hard_kill_processes(late)
    _hard_kill_processes(remaining)

    # A monitor can respawn between passes; sweep once more.
    leftover = _matching_processes(names)
    if leftover:
        _hard_kill_processes(leftover)
    _wait_until_stopped(names, timeout=2.0)
    return exe_path


def start_service(exe_path):
    """Start a service executable as a detached process."""
    subprocess.Popen(
        [exe_path],
        creationflags=DETACHED_PROCESS | CREATE_NO_WINDOW,
        close_fds=True,
    )
