@echo off
setlocal EnableExtensions
REM SyncFreeze build script
REM   build.bat          build dist\SyncFreeze.exe
REM   build.bat clean    delete dist\ and the PyInstaller work folder, then exit
cd /d "%~dp0"
set "EXITCODE=0"
echo SyncFreeze Build Script
echo =======================
echo.

REM PyInstaller works outside the Dropbox-synced repo: Dropbox locks files it is
REM hashing, which breaks PyInstaller's in-place resource updates. Only the
REM finished exe is copied into dist\.
if defined LOCALAPPDATA (
    set "BUILDROOT=%LOCALAPPDATA%\SyncFreeze-build"
) else (
    set "BUILDROOT=%TEMP%\SyncFreeze-build"
)
set "WORKDIR=%BUILDROOT%\work"
set "STAGEDIR=%BUILDROOT%\dist"
set "DISTDIR=%~dp0dist"
set "EXE=%DISTDIR%\SyncFreeze.exe"

if /I "%~1"=="clean" goto clean

if not exist syncfreeze-icon.ico (
    echo ERROR: syncfreeze-icon.ico not found in %CD%.
    goto fail
)
if not exist SyncFreeze.spec (
    echo ERROR: SyncFreeze.spec not found in %CD%.
    goto fail
)

REM Prefer the Python that runs this script (avoid PATH picking a different pip).
where python >nul 2>&1
if errorlevel 1 (
    echo ERROR: python is not on PATH.
    goto fail
)
python -c "import sys; assert sys.version_info >= (3, 10), sys.version" >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python 3.10 or newer is required.
    python --version
    goto fail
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
        goto fail
    )
    python -m pip install -r requirements.txt "pyinstaller>=6.22"
    if errorlevel 1 (
        echo ERROR: Could not install build dependencies.
        goto fail
    )
    python -c "import pystray,psutil,PIL,PyInstaller; major,minor=map(int,PyInstaller.__version__.split('.')[:2]); assert (major,minor)>=(6,22), PyInstaller.__version__"
    if errorlevel 1 (
        echo ERROR: Dependencies still missing after install.
        goto fail
    )
) else (
    echo Dependencies OK - skipping pip install.
)

for /f "usebackq delims=" %%V in (`python -c "import syncfreeze; print(syncfreeze.__version__)"`) do set "APPVER=%%V"
if not defined APPVER (
    echo ERROR: Could not read the version from syncfreeze\__init__.py.
    goto fail
)
echo Version: %APPVER%

REM A running SyncFreeze locks dist\SyncFreeze.exe. Resume paused services
REM first so killing the tray never leaves a sync client stopped.
tasklist /FI "IMAGENAME eq SyncFreeze.exe" | find /I "SyncFreeze.exe" >nul
if not errorlevel 1 (
    echo SyncFreeze is running - resuming paused services, then closing it...
    python -m syncfreeze.main -r
    taskkill /F /IM SyncFreeze.exe >nul 2>&1
)
tasklist /FI "IMAGENAME eq SyncFreeze_tray.exe" | find /I "SyncFreeze_tray.exe" >nul
if not errorlevel 1 (
    python -m syncfreeze.main -r
    taskkill /F /IM SyncFreeze_tray.exe >nul 2>&1
)

REM Keep the previous build instead of silently overwriting it.
if exist "%EXE%" (
    if not exist "%DISTDIR%\previous" mkdir "%DISTDIR%\previous"
    move /y "%EXE%" "%DISTDIR%\previous\SyncFreeze.exe" >nul
    if errorlevel 1 (
        echo ERROR: Could not move the previous dist\SyncFreeze.exe aside. Is it still running?
        goto fail
    )
    echo Previous build saved to dist\previous\SyncFreeze.exe
)

echo Building SyncFreeze.exe in %STAGEDIR%...
if exist "%STAGEDIR%\SyncFreeze.exe" del /f /q "%STAGEDIR%\SyncFreeze.exe"
python -m PyInstaller --noconfirm --clean --workpath "%WORKDIR%" --distpath "%STAGEDIR%" SyncFreeze.spec
if errorlevel 1 (
    echo ERROR: PyInstaller build failed.
    goto fail
)
if not exist "%STAGEDIR%\SyncFreeze.exe" (
    echo ERROR: PyInstaller finished but SyncFreeze.exe was not produced.
    goto fail
)
if not exist "%DISTDIR%" mkdir "%DISTDIR%"
copy /y "%STAGEDIR%\SyncFreeze.exe" "%EXE%" >nul
if errorlevel 1 (
    echo ERROR: Could not copy SyncFreeze.exe into %DISTDIR%.
    goto fail
)
if not exist "%EXE%" (
    echo ERROR: %EXE% is missing after the copy.
    goto fail
)
copy /y SyncFreezeCLI.cmd "%DISTDIR%\SyncFreezeCLI.cmd" >nul
if errorlevel 1 (
    echo ERROR: Could not copy SyncFreezeCLI.cmd into %DISTDIR%.
    goto fail
)

echo Verifying the executable...
set "VERFILE=%TEMP%\syncfreeze-build-version.txt"
"%EXE%" -v > "%VERFILE%" 2>&1
if errorlevel 1 (
    echo ERROR: dist\SyncFreeze.exe -v failed.
    type "%VERFILE%"
    goto fail
)
findstr /C:"SyncFreeze v" "%VERFILE%" >nul
if errorlevel 1 (
    echo ERROR: dist\SyncFreeze.exe -v printed unexpected output:
    type "%VERFILE%"
    goto fail
)
type "%VERFILE%"
del "%VERFILE%" >nul 2>&1

echo.
echo Build complete: dist\SyncFreeze.exe
echo   (optional synchronous CLI wrapper: dist\SyncFreezeCLI.cmd)
if exist "%DISTDIR%\SyncFreeze_tray.exe" (
    echo NOTE: dist\SyncFreeze_tray.exe is from an older build and is no longer used.
)
goto done

:clean
echo Removing %DISTDIR% and %BUILDROOT%...
if exist "%DISTDIR%" rmdir /s /q "%DISTDIR%"
if exist "%BUILDROOT%" rmdir /s /q "%BUILDROOT%"
if exist build (
    echo Removing legacy build\ folder...
    rmdir /s /q build
)
echo Clean complete.
goto done

:fail
set "EXITCODE=1"
echo.
echo BUILD FAILED.

:done
REM Pause only when double-clicked (Explorer passes the full quoted path)
REM so the window doesn't vanish; never pause from a terminal or script.
echo %CMDCMDLINE% | find /I """%~f0""" >nul
if not errorlevel 1 pause
exit /b %EXITCODE%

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
