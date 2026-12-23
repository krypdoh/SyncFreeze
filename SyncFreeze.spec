# -*- mode: python ; coding: utf-8 -*-
#
# Single executable: dist\SyncFreeze.exe
#   SyncFreeze.exe            launcher (starts the tray if needed, exits)
#   SyncFreeze.exe --tray     persistent tray process (started by the launcher)
#   SyncFreeze.exe -t/-r/-s   CLI commands, forwarded to the tray over IPC
#
# Windowed (GUI subsystem) so double-clicking never flashes a console; CLI
# output attaches to the caller's console or redirected handles at runtime
# (see syncfreeze/console.py).
#
# Requires PyInstaller >= 6.22 on Python 3.14+ (Tcl/Tk 9 embedded archives).
import os
import re

from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo,
    StringFileInfo,
    StringStruct,
    StringTable,
    VarFileInfo,
    VarStruct,
    VSVersionInfo,
)

ROOT = os.path.abspath(SPECPATH)

with open(os.path.join(ROOT, 'syncfreeze', '__init__.py'), encoding='utf-8') as fh:
    APP_VERSION = re.search(r'__version__\s*=\s*"([^"]+)"', fh.read()).group(1)
_nums = [int(n) for n in re.findall(r'\d+', APP_VERSION.split('-')[0])[:3]]
VERSION_TUPLE = tuple((_nums + [0, 0, 0, 0])[:4])
VERSION_DOTTED = '.'.join(str(n) for n in VERSION_TUPLE)

version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=VERSION_TUPLE, prodvers=VERSION_TUPLE),
    kids=[
        StringFileInfo([
            StringTable('040904B0', [
                StringStruct('CompanyName', 'krypdoh'),
                StringStruct('FileDescription', 'SyncFreeze - File Sync Pause Utility'),
                StringStruct('FileVersion', VERSION_DOTTED),
                StringStruct('InternalName', 'SyncFreeze'),
                StringStruct('LegalCopyright', 'AGPL-3.0'),
                StringStruct('OriginalFilename', 'SyncFreeze.exe'),
                StringStruct('ProductName', 'SyncFreeze'),
                StringStruct('ProductVersion', APP_VERSION),
            ]),
        ]),
        VarFileInfo([VarStruct('Translation', [1033, 1200])]),
    ],
)

a = Analysis(
    [os.path.join(ROOT, 'syncfreeze', 'main.py')],
    pathex=[ROOT],
    binaries=[],
    datas=[(os.path.join(ROOT, 'syncfreeze-icon.ico'), '.')],
    hiddenimports=['pystray._win32', 'tkinter', '_tkinter'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='SyncFreeze',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=[os.path.join(ROOT, 'syncfreeze-icon.ico')],
    version=version_info,
)
