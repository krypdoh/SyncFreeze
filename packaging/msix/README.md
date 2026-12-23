# SyncFreeze MSIX packaging plan

Status: **plan + starter manifest only.** The portable build (`build.bat` →
`dist\SyncFreeze.exe`) remains the supported distribution. Nothing here is
used by `build.bat`.

## What the single-EXE refactor already provides

| Requirement | State |
| --- | --- |
| One executable for launcher, tray and CLI | Done (`SyncFreeze.exe`, `--tray` internal) |
| No writes beside the executable at runtime | Done. Config: `%APPDATA%\SyncFreeze\config.json`; logs: `%LOCALAPPDATA%\SyncFreeze\logs` |
| Per-user, standard-user operation | Done (no elevation, no HKLM, no Program Files writes) |
| Detects MSIX identity | Done (`runtime.is_msix_packaged()` via `GetCurrentPackageFullName`) |
| Portable self-update disabled under MSIX | Done (`updater.can_self_update()`; dialog shows "View release" and opens `appinstaller_url` if `release.json` has one) |
| Launch at sign-in without arguments | Works: no-argument launch starts the tray, which is what `StartupTask` needs |
| Single instance across installs | Works: the exclusive localhost port 49152 is shared by portable and packaged copies |

## Open issues to resolve before shipping an MSIX

1. **Child-process package context (most important).** Processes started by a
   packaged full-trust app inherit its package context. Sync clients that
   SyncFreeze restarts (Dropbox, OneDrive, ...) would then:
   - have their `AppData` writes virtualized into SyncFreeze's private store
     (deleted on uninstall), and
   - be terminated by Windows when the SyncFreeze package is updated or removed.

   The starter manifest disables file-system and registry write virtualization
   (`desktop6`, Windows 10 2004+, needs the `unvirtualizedResources` restricted
   capability). That fixes the first point only. For the second, restart
   clients outside the package, for example by launching them through
   `explorer.exe "<path>"` when `is_msix_packaged()` is true, then verify in a
   packaged build that Dropbox survives a SyncFreeze package update.
2. **onedir instead of onefile for MSIX.** A onefile exe unpacks ~35 MB into
   `%TEMP%` on every start. For the package, add a onedir variant of the spec
   (`COLLECT(...)`) so files are installed once, start faster, and every
   binary can be signed.
3. **Signing.** MSIX requires a trusted code-signing certificate whose subject
   matches `Publisher` (Azure Trusted Signing, an OV/EV certificate, or the
   Microsoft Store, which signs for you).
4. **Update channel.** Pick one:
   - Microsoft Store (simplest updates), or
   - a hosted `.appinstaller` file with
     `<UpdateSettings><OnLaunch HoursBetweenUpdateChecks="24"/></UpdateSettings>`,
     published as `appinstaller_url` in `release.json`.
5. **Assets.** Generate `Assets\StoreLogo.png` (50x50),
   `Square44x44Logo.png` and `Square150x150Logo.png` from
   `syncfreeze-icon.png` (plus scale variants if desired).
6. **Version mapping.** MSIX needs `major.minor.build.revision`, all numeric.
   Map `1.2.0` to `1.2.0.0`; for a prerelease such as `1.3.0-beta`, use
   `1.3.0.0` and bump the revision for each prerelease build.

## Manual packaging steps (once the issues above are handled)

Run these from a Developer Command Prompt for Visual Studio, or with the
Windows SDK `bin` folder on PATH.

```bat
REM 1. Lay out the package
mkdir build\msix\Assets
copy dist\SyncFreeze.exe build\msix\
copy packaging\msix\AppxManifest.xml build\msix\
copy <generated PNGs> build\msix\Assets\

REM 2. Pack
makeappx pack /d build\msix /p build\SyncFreeze-1.2.0.0.msix /o

REM 3. Sign (Publisher in the manifest must match the certificate subject)
signtool sign /fd SHA256 /a /f path\to\cert.pfx /p <password> build\SyncFreeze-1.2.0.0.msix
```

For local testing with a self-signed certificate, trust it under
`Local Machine\Trusted People`, then run
`Add-AppxPackage build\SyncFreeze-1.2.0.0.msix`.

## Test checklist for a packaged build

- Install and uninstall as a standard user; the uninstall leaves no files behind
- Tray starts from the Start menu; enabling the StartupTask launches it at sign-in
- The `SyncFreeze -s` alias works from cmd and PowerShell
- Pause and resume Dropbox. Dropbox's own settings and cache stay in the real
  `%APPDATA%\Dropbox`, and Dropbox keeps running after a SyncFreeze package update
- Exiting while paused restarts the paused clients
- "Check for updates" shows the MSIX message and never downloads a zip
- Existing portable config in `%APPDATA%\SyncFreeze\config.json` is picked up
