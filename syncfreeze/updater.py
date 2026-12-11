"""Check GitHub for a newer SyncFreeze build and install it.

The repository publishes ``release.json`` at its root. SyncFreeze reads that
file (not the GitHub Releases API) and, when ``version`` is newer than this
build, offers to download the zip and replace the running executables.
"""
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from urllib.parse import urlparse

from syncfreeze import __version__


RELEASE_URLS = (
    "https://raw.githubusercontent.com/krypdoh/SyncFreeze/main/release.json",
    "https://raw.githubusercontent.com/krypdoh/SyncFreeze/master/release.json",
    "https://api.github.com/repos/krypdoh/SyncFreeze/contents/release.json",
)
INFO_URL = "https://github.com/krypdoh/SyncFreeze/releases"
MAX_MANIFEST_BYTES = 256 * 1024
MAX_DOWNLOAD_BYTES = 250 * 1024 * 1024
_PRE_RANK = {"alpha": 0, "beta": 1, "rc": 2, "preview": 1}
_VERSION_RE = re.compile(
    r"(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:[.\-_ ]?(alpha|beta|rc|preview)[.\-_ ]?(\d+)?)?",
    re.IGNORECASE,
)


class UpdateError(Exception):
    """A problem the user can act on."""


def is_frozen():
    """True when running as a packaged executable."""
    return bool(getattr(sys, "frozen", False))


def parse_version(value):
    """Parse ``1.1.0-beta`` / ``v1.1 beta`` into a comparable tuple.

    Final releases sort after any prerelease with the same numbers, so
    ``1.1.0`` is newer than ``1.1.0-beta``.
    """
    text = str(value).strip()
    if text[:1] in ("v", "V"):
        text = text[1:].strip()
    match = _VERSION_RE.fullmatch(text)
    if not match:
        raise UpdateError(f"Unrecognized version {value!r} in release.json.")
    major = int(match.group(1))
    minor = int(match.group(2) or 0)
    patch = int(match.group(3) or 0)
    pre = (match.group(4) or "").lower()
    pre_n = int(match.group(5) or 0)
    rank = (99, 0) if not pre else (_PRE_RANK[pre], pre_n)
    return (major, minor, patch, rank)


def compare_versions(left, right):
    """Return negative if ``left`` is older than ``right``, 0 if equal, else positive."""
    a = parse_version(left)
    b = parse_version(right)
    return (a > b) - (a < b)


def version_label(version=None):
    """Human label such as ``v1.1 beta`` or ``v1.0.1``."""
    version = __version__ if version is None else str(version).strip()
    try:
        major, minor, patch, rank = parse_version(version)
    except UpdateError:
        return version if version.lower().startswith("v") else f"v{version}"
    if rank[0] == 99:
        return f"v{major}.{minor}.{patch}"
    pre_name = next(name for name, value in _PRE_RANK.items() if value == rank[0])
    # "preview" shares beta's rank; keep the word that was actually written.
    raw = version.lstrip("vV")
    for name in ("alpha", "beta", "rc", "preview"):
        if name in raw.lower():
            pre_name = name
            break
    base = f"v{major}.{minor}" if patch == 0 else f"v{major}.{minor}.{patch}"
    suffix = pre_name if rank[1] == 0 else f"{pre_name} {rank[1]}"
    return f"{base} {suffix}"


def release_label(release):
    """Preferred display name for a release.json document."""
    name = str(release.get("name") or "").strip()
    if name:
        return name
    return version_label(release.get("version", ""))


def fetch_release():
    """Download and parse release.json from the SyncFreeze repository.

    Returns a dict with at least ``version``. ``notes``, ``name``,
    ``download_url``, ``info_url``, and ``sha256`` are optional.
    """
    errors = []
    for url in RELEASE_URLS:
        try:
            body = _read_url(url, MAX_MANIFEST_BYTES)
            data = _parse_manifest(body)
            if not isinstance(data, dict) or "version" not in data:
                raise UpdateError("release.json is missing a version.")
            parse_version(data["version"])
            data.setdefault("info_url", INFO_URL)
            return data
        except UpdateError as exc:
            errors.append(str(exc))
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError):
            errors.append(url)
    raise UpdateError(
        "Couldn't read release.json from GitHub. Check your connection and try again."
    )


def stage_update(release, on_progress=None):
    """Download and extract an update. Returns the directory that holds the exes."""
    if not is_frozen():
        raise UpdateError("source")
    url = str(release.get("download_url") or "").strip()
    if not url:
        raise UpdateError("This release doesn't include a download link.")
    _check_download_url(url)
    payload_root = tempfile.mkdtemp(prefix="syncfreeze-update-")
    filename = os.path.basename(urlparse(url).path) or "SyncFreeze.zip"
    archive_path = os.path.join(payload_root, filename)
    try:
        _download(url, archive_path, on_progress)
        digest = str(release.get("sha256") or "").strip().lower()
        if digest:
            _verify_sha256(archive_path, digest)
        extract_dir = os.path.join(payload_root, "files")
        os.makedirs(extract_dir, exist_ok=True)
        _extract_archive(archive_path, extract_dir)
        return _payload_root(extract_dir)
    except Exception:
        shutil.rmtree(payload_root, ignore_errors=True)
        raise


def apply_staged_update(payload_dir):
    """Launch a helper that copies ``payload_dir`` over this install after we exit.

    The caller should then shut the app down so the executables are unlocked.
    """
    target = os.path.dirname(os.path.abspath(sys.executable))
    if not os.path.isfile(os.path.join(target, "SyncFreeze_tray.exe")):
        raise UpdateError("Couldn't find SyncFreeze_tray.exe next to this program.")
    script = os.path.join(tempfile.gettempdir(), "SyncFreeze-update.cmd")
    _write_helper(script)
    _spawn_helper(script, payload_dir, target)


def open_info(release):
    """Open the release page in the browser."""
    import webbrowser

    url = str(release.get("info_url") or INFO_URL)
    _check_download_url(url, allow_info=True)
    webbrowser.open(url)


def _check_download_url(url, allow_info=False):
    parts = urlparse(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https":
        raise UpdateError("The update link has to be an https URL.")
    if host in ("github.com", "www.github.com"):
        path = parts.path or ""
        if path.startswith("/krypdoh/SyncFreeze/") or (allow_info and path.startswith("/krypdoh/SyncFreeze")):
            return
        raise UpdateError("The update link isn't from the SyncFreeze repository.")
    allowed = {
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
        "github-releases.githubusercontent.com",
        "codeload.github.com",
    }
    if host in allowed:
        return
    raise UpdateError("The update link isn't a GitHub download.")


def _read_url(url, limit):
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"SyncFreeze/{__version__}",
            "Accept": "application/vnd.github+json, application/json, */*",
        },
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        return response.read(limit + 1)[: limit + 1]


def _parse_manifest(body):
    if len(body) > MAX_MANIFEST_BYTES:
        raise UpdateError("release.json from GitHub was larger than expected.")
    data = json.loads(body.decode("utf-8-sig"))
    if isinstance(data, dict) and data.get("encoding") == "base64" and "content" in data:
        decoded = base64.b64decode(data["content"])
        data = json.loads(decoded.decode("utf-8-sig"))
    return data


def _download(url, dest, on_progress):
    request = urllib.request.Request(url, headers={"User-Agent": f"SyncFreeze/{__version__}"})
    with urllib.request.urlopen(request, timeout=30) as response:
        total = int(response.headers.get("Content-Length") or 0)
        if total > MAX_DOWNLOAD_BYTES:
            raise UpdateError("The update download is larger than expected.")
        read = 0
        with open(dest, "wb") as handle:
            while True:
                chunk = response.read(64 * 1024)
                if not chunk:
                    break
                read += len(chunk)
                if read > MAX_DOWNLOAD_BYTES:
                    raise UpdateError("The update download is larger than expected.")
                handle.write(chunk)
                if on_progress:
                    frac = (read / total) if total else None
                    if frac is None:
                        label = "Downloading update…"
                    else:
                        label = f"Downloading update… {int(frac * 100)}%"
                    on_progress(frac, label)
    if on_progress:
        on_progress(1.0, "Download complete")


def _verify_sha256(path, expected):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest().lower() != expected:
        raise UpdateError("The downloaded update didn't match the published checksum.")


def _extract_archive(path, dest):
    lower = path.lower()
    if lower.endswith(".zip"):
        _extract_zip(path, dest)
        return
    if lower.endswith(".7z"):
        _extract_7z(path, dest)
        return
    raise UpdateError("The update file needs to be a .zip (or a .7z).")


def _extract_zip(path, dest):
    import zipfile

    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            name = info.filename.replace("\\", "/")
            if name.startswith("/") or ".." in name.split("/"):
                raise UpdateError("The update archive contains an unsafe path.")
            target = os.path.abspath(os.path.join(dest, info.filename))
            root = os.path.abspath(dest)
            if target != root and not target.startswith(root + os.sep):
                raise UpdateError("The update archive contains an unsafe path.")
        archive.extractall(dest)


def _extract_7z(path, dest):
    exe = shutil.which("7z") or shutil.which("7z.exe")
    if not exe:
        for candidate in (
            r"C:\Program Files\7-Zip\7z.exe",
            r"C:\Program Files (x86)\7-Zip\7z.exe",
        ):
            if os.path.isfile(candidate):
                exe = candidate
                break
    if not exe:
        raise UpdateError("This update is a .7z file. Install 7-Zip, or publish the release as a .zip.")
    result = subprocess.run(
        [exe, "x", path, f"-o{dest}", "-y"],
        capture_output=True,
        creationflags=0x08000000,
    )
    if result.returncode != 0:
        raise UpdateError("Couldn't extract the update archive.")


def _has_exes(directory):
    if not os.path.isdir(directory):
        return False
    names = {name.lower() for name in os.listdir(directory)}
    return "syncfreeze.exe" in names and "syncfreeze_tray.exe" in names


def _payload_root(directory):
    if _has_exes(directory):
        return directory
    children = [
        os.path.join(directory, name)
        for name in os.listdir(directory)
        if os.path.isdir(os.path.join(directory, name))
    ]
    matches = [path for path in children if _has_exes(path)]
    if len(matches) == 1:
        return matches[0]
    raise UpdateError(
        "The update archive doesn't contain SyncFreeze.exe and SyncFreeze_tray.exe."
    )


def _write_helper(path):
    # Pure ASCII. Paths arrive as arguments so non-ASCII user names survive.
    script = r"""@echo off
setlocal
set "SOURCE=%~1"
set "TARGET=%~2"
set "LOG=%TEMP%\SyncFreeze-update.log"
echo SyncFreeze update %DATE% %TIME% > "%LOG%"
set /a TRIES=0
:waitloop
set /a TRIES+=1
if %TRIES% GTR 60 goto timedout
tasklist /FI "IMAGENAME eq SyncFreeze_tray.exe" | find /I "SyncFreeze_tray.exe" >nul
if not errorlevel 1 (
  ping -n 2 127.0.0.1 >nul
  goto waitloop
)
tasklist /FI "IMAGENAME eq SyncFreeze.exe" | find /I "SyncFreeze.exe" >nul
if not errorlevel 1 (
  ping -n 2 127.0.0.1 >nul
  goto waitloop
)
robocopy "%SOURCE%" "%TARGET%" /E /R:10 /W:1 /NFL /NDL /NJH /NJS >> "%LOG%"
set "RC=%ERRORLEVEL%"
if %RC% GEQ 8 goto failed
start "" /D "%TARGET%" "%TARGET%\SyncFreeze_tray.exe"
rmdir /s /q "%SOURCE%" >> "%LOG%" 2>&1
del "%~f0"
exit /b 0
:timedout
echo timed out waiting for SyncFreeze to exit >> "%LOG%"
goto failed
:failed
echo update failed %RC% >> "%LOG%"
powershell -NoProfile -Command "Add-Type -AssemblyName PresentationFramework; [System.Windows.MessageBox]::Show('SyncFreeze could not finish installing the update. See %TEMP%\SyncFreeze-update.log','SyncFreeze')"
exit /b 1
"""
    with open(path, "w", encoding="ascii", newline="\r\n") as handle:
        handle.write(script)


def _spawn_helper(script, source, target):
    inner = subprocess.list2cmdline([script, source, target])
    command = f'cmd.exe /s /c "{inner}"'
    flags = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED | NEW_GROUP | NO_WINDOW
    try:
        subprocess.Popen(
            command,
            creationflags=flags | 0x01000000,  # BREAKAWAY_FROM_JOB
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
    except OSError:
        subprocess.Popen(
            command,
            creationflags=flags,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
