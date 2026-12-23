"""Development shim: ``python -m syncfreeze.tray_main`` == ``SyncFreeze.exe --tray``.

Packaged builds no longer ship a separate tray executable; SyncFreeze.exe
relaunches itself with ``--tray``. All logic lives in ``syncfreeze.main``.
"""
import sys

from syncfreeze.main import TRAY_FLAG, main as _main


def main():
    return _main([TRAY_FLAG] + sys.argv[1:])


if __name__ == "__main__":
    sys.exit(main())
