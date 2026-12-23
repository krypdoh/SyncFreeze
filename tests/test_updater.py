"""Portable updater with a single SyncFreeze.exe, plus MSIX guards."""
import os
from unittest import mock

import pytest

import syncfreeze.updater as updater
from syncfreeze.updater import UpdateError


def touch(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(b"MZ")


def test_payload_with_single_exe(tmp_path):
    touch(tmp_path / "SyncFreeze.exe")
    assert updater._payload_root(str(tmp_path)) == str(tmp_path)


def test_payload_in_subfolder(tmp_path):
    touch(tmp_path / "SyncFreeze-v1.3" / "SyncFreeze.exe")
    assert updater._payload_root(str(tmp_path)) == str(tmp_path / "SyncFreeze-v1.3")


def test_payload_without_exe_rejected(tmp_path):
    touch(tmp_path / "SyncFreeze_tray.exe")
    with pytest.raises(UpdateError, match="SyncFreeze.exe"):
        updater._payload_root(str(tmp_path))


def test_stage_update_refused_in_msix(monkeypatch):
    monkeypatch.setattr(updater, "is_frozen", lambda: True)
    monkeypatch.setattr(updater, "is_msix_packaged", lambda: True)
    with pytest.raises(UpdateError, match="MSIX"):
        updater.stage_update({"download_url": "https://github.com/krypdoh/SyncFreeze/x.zip"})


def test_apply_refused_from_source(monkeypatch):
    monkeypatch.setattr(updater, "is_frozen", lambda: False)
    with pytest.raises(UpdateError):
        updater.apply_staged_update("C:\\payload")


def test_apply_spawns_helper_for_single_exe(tmp_path, monkeypatch):
    install = tmp_path / "install"
    touch(install / "SyncFreeze.exe")
    monkeypatch.setattr(updater, "is_frozen", lambda: True)
    monkeypatch.setattr(updater, "is_msix_packaged", lambda: False)
    monkeypatch.setattr(updater.sys, "executable", str(install / "SyncFreeze.exe"))
    monkeypatch.setattr(updater.tempfile, "gettempdir", lambda: str(tmp_path))
    spawn = mock.MagicMock()
    monkeypatch.setattr(updater, "_spawn_helper", spawn)
    updater.apply_staged_update(str(tmp_path / "payload"))
    script, source, target = spawn.call_args.args
    assert target == str(install)
    text = open(script, encoding="ascii").read()
    assert '"%EXE%" --tray' in text
    assert 'SyncFreeze_tray.exe"\n' not in text.replace("\r\n", "\n").split("start")[-1]
    assert "SyncFreeze.exe.old" in text


def test_apply_requires_exe_beside_program(tmp_path, monkeypatch):
    monkeypatch.setattr(updater, "is_frozen", lambda: True)
    monkeypatch.setattr(updater, "is_msix_packaged", lambda: False)
    monkeypatch.setattr(updater.sys, "executable", str(tmp_path / "Other.exe"))
    with pytest.raises(UpdateError, match="SyncFreeze.exe"):
        updater.apply_staged_update(str(tmp_path))


def test_helper_resets_pyinstaller_environment(monkeypatch):
    popen = mock.MagicMock()
    monkeypatch.setattr(updater.subprocess, "Popen", popen)
    updater._spawn_helper("C:\\t\\u.cmd", "C:\\src", "C:\\dst")
    assert popen.call_args.kwargs["env"]["PYINSTALLER_RESET_ENVIRONMENT"] == "1"


def test_can_self_update(monkeypatch):
    monkeypatch.setattr(updater, "is_frozen", lambda: True)
    monkeypatch.setattr(updater, "is_msix_packaged", lambda: False)
    assert updater.can_self_update() is True
    monkeypatch.setattr(updater, "is_msix_packaged", lambda: True)
    assert updater.can_self_update() is False


def test_version_comparison_preserved():
    assert updater.compare_versions("1.2.0", "1.2.0-beta") > 0
    assert updater.compare_versions("1.2.0-beta", "1.2.0-beta") == 0
    assert updater.compare_versions("v1.1 beta", "1.2.0-beta") < 0
    assert updater.version_label("1.2.0-beta") == "v1.2 beta"


def test_sha256_mismatch_rejected(tmp_path):
    path = tmp_path / "x.zip"
    path.write_bytes(b"data")
    with pytest.raises(UpdateError, match="checksum"):
        updater._verify_sha256(str(path), "0" * 64)


def test_msix_open_info_prefers_appinstaller(monkeypatch):
    monkeypatch.setattr(updater, "is_msix_packaged", lambda: True)
    opened = []
    import webbrowser
    monkeypatch.setattr(webbrowser, "open", opened.append)
    updater.open_info({
        "appinstaller_url": "https://github.com/krypdoh/SyncFreeze/releases/download/v1/SyncFreeze.appinstaller",
        "info_url": "https://github.com/krypdoh/SyncFreeze/releases",
    })
    assert opened[0].endswith(".appinstaller")
