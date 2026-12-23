@echo off
REM Synchronous command-line wrapper for SyncFreeze.exe (keep it beside the exe).
REM Interactive cmd.exe and PowerShell don't wait for GUI programs; batch files
REM do, so this returns only after SyncFreeze.exe finishes, with its exit code.
"%~dp0SyncFreeze.exe" %*
exit /b %ERRORLEVEL%
