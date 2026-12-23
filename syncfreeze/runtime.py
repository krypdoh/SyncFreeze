"""Where SyncFreeze is running from, and where it may write.

Writable data always lives under the user profile (never beside the
executable) so the same build works portable and inside an MSIX package.
"""
import os
import sys

APP_NAME = "SyncFreeze"
_APPMODEL_ERROR_NO_PACKAGE = 15700
_ERROR_INSUFFICIENT_BUFFER = 122


def is_frozen():
    """True when running as a packaged (PyInstaller) executable."""
    return bool(getattr(sys, "frozen", False))


def is_msix_packaged():
    """True when this process has MSIX package identity."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        func = ctypes.windll.kernel32.GetCurrentPackageFullName
    except (AttributeError, OSError, ImportError):
        return False
    func.argtypes = [ctypes.POINTER(wintypes.UINT), wintypes.LPWSTR]
    func.restype = wintypes.LONG
    length = wintypes.UINT(0)
    rc = func(ctypes.byref(length), None)
    if rc == _APPMODEL_ERROR_NO_PACKAGE:
        return False
    return rc in (0, _ERROR_INSUFFICIENT_BUFFER)


def project_root():
    """Source checkout root (parent of the ``syncfreeze`` package)."""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def executable_dir():
    """Directory that holds SyncFreeze.exe (or the source checkout)."""
    if is_frozen():
        return os.path.dirname(os.path.abspath(sys.executable))
    return project_root()


def local_data_dir():
    """Per-user, machine-local data directory (%LOCALAPPDATA%\\SyncFreeze)."""
    base = os.environ.get("LOCALAPPDATA") or os.path.join(
        os.path.expanduser("~"), "AppData", "Local"
    )
    return os.path.join(base, APP_NAME)


def log_dir():
    return os.path.join(local_data_dir(), "logs")
