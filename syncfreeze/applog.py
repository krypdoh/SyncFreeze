"""Logging setup shared by the launcher and the tray process.

Each process role writes its own rotating file so the tray and short-lived
CLI invocations never fight over a log rotation on Windows.
"""
import logging
import logging.handlers
import os
import sys
import threading

from syncfreeze.runtime import log_dir

LOG_MAX_BYTES = 512 * 1024
LOG_BACKUPS = 3
_FORMAT = "%(asctime)s %(levelname)-7s [%(process)d:%(threadName)s] %(name)s: %(message)s"

_configured = False


def setup_logging(role, level=logging.INFO):
    """Log to %LOCALAPPDATA%\\SyncFreeze\\logs\\<role>.log. Never raises."""
    global _configured
    if _configured:
        return logging.getLogger("syncfreeze")
    _configured = True
    # A failing handler must never crash the tray (stderr may be None when windowed).
    logging.raiseExceptions = False
    root = logging.getLogger("syncfreeze")
    root.setLevel(level)
    try:
        directory = log_dir()
        os.makedirs(directory, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(
            os.path.join(directory, f"{role}.log"),
            maxBytes=LOG_MAX_BYTES,
            backupCount=LOG_BACKUPS,
            encoding="utf-8",
            delay=True,
        )
        handler.setFormatter(logging.Formatter(_FORMAT))
        root.addHandler(handler)
    except Exception:
        root.addHandler(logging.NullHandler())
    _install_excepthooks(root)
    return root


def _install_excepthooks(logger):
    previous_sys = sys.excepthook

    def _sys_hook(exc_type, exc, tb):
        if not issubclass(exc_type, (KeyboardInterrupt, SystemExit)):
            logger.critical("Unhandled exception", exc_info=(exc_type, exc, tb))
        previous_sys(exc_type, exc, tb)

    def _thread_hook(args):
        if args.exc_type is SystemExit:
            return
        name = args.thread.name if args.thread else "?"
        logger.error(
            "Unhandled exception in thread %s", name,
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )

    sys.excepthook = _sys_hook
    threading.excepthook = _thread_hook
