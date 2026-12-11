@echo off
setlocal EnableExtensions
echo SyncFreeze Build Script
echo =======================
echo.

REM Ensure the application icon is present
if not exist syncfreeze-icon.ico (
    echo ERROR: syncfreeze-icon.ico not found in the project root.
    exit /b 1
)

REM Prefer the Python that runs this script (avoid PATH picking a different pip).
where python >nul 2>&1
if errorlevel 1 (
    echo ERROR: python is not on PATH.
    exit /b 1
)

REM Runtime + build deps. Python 3.14+/TclTk9 needs PyInstaller 6.22+.
REM A broken site-packages\pip (missing __main__.py) is common after upgrades;
REM skip install when imports already work, otherwise try to repair pip first.
echo Checking dependencies...
python -c "import pystray,psutil,PIL,PyInstaller; major,minor=map(int,PyInstaller.__version__.split('.')[:2]); assert (major,minor)>=(6,22), PyInstaller.__version__" 2>nul
if errorlevel 1 (
    echo Dependencies missing or PyInstaller is older than 6.22.
    echo Attempting to repair pip and install requirements...
    call :repair_pip
    if errorlevel 1 (
        echo ERROR: pip is broken and required packages are not installed.
        echo Fix pip for this Python, then re-run build.bat:
        echo   python -m ensurepip --upgrade
        echo   python -m pip install -r requirements.txt "pyinstaller^>=6.22"
        exit /b 1
    )
    python -m pip install -r requirements.txt "pyinstaller>=6.22"
    if errorlevel 1 (
        echo ERROR: Could not install build dependencies.
        exit /b 1
    )
    python -c "import pystray,psutil,PIL,PyInstaller; major,minor=map(int,PyInstaller.__version__.split('.')[:2]); assert (major,minor)>=(6,22), PyInstaller.__version__"
    if errorlevel 1 (
        echo ERROR: Dependencies still missing after install.
        exit /b 1
    )
) else (
    echo Dependencies OK - skipping pip install.
)

REM Stop running builds so PyInstaller can overwrite dist\*.exe
echo Stopping any running SyncFreeze processes...
taskkill /F /IM SyncFreeze.exe >nul 2>&1
taskkill /F /IM SyncFreeze_tray.exe >nul 2>&1

REM Drop stale Analysis caches that may still expect filesystem Tcl/Tk trees
if exist build rmdir /s /q build

echo Building executables...
python -m PyInstaller --noconfirm --clean SyncFreeze.spec
if errorlevel 1 (
    echo ERROR: PyInstaller build failed.
    exit /b 1
)

echo.
echo Build complete! Executables:
echo   dist\SyncFreeze.exe       ^(CLI / launcher^)
echo   dist\SyncFreeze_tray.exe  ^(background tray process^)
pause
exit /b 0

:repair_pip
REM Return 0 if python -m pip works after repair attempts.
python -m pip --version >nul 2>&1
if not errorlevel 1 exit /b 0

echo pip is broken - reinstalling with get-pip.py...
set "GETPIP=%TEMP%\syncfreeze-get-pip.py"
powershell -NoProfile -Command "try { Invoke-WebRequest -UseBasicParsing -Uri https://bootstrap.pypa.io/get-pip.py -OutFile $env:GETPIP; exit 0 } catch { exit 1 }"
if errorlevel 1 (
    echo WARNING: Could not download get-pip.py.
    exit /b 1
)
python "%GETPIP%" --force-reinstall
if errorlevel 1 (
    del "%GETPIP%" >nul 2>&1
    exit /b 1
)
del "%GETPIP%" >nul 2>&1
python -m pip --version >nul 2>&1
exit /b %ERRORLEVEL%