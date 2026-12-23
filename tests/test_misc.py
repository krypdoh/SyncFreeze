"""Config recovery, duration validation, runtime detection, console helpers."""
import json
import sys

import syncfreeze.config as config
from syncfreeze import console, runtime
from syncfreeze.timer_mgr import MAX_PAUSE_MINUTES, validate_minutes


def test_validate_minutes():
    assert validate_minutes(0) is None
    assert validate_minutes(0.5) is None
    assert validate_minutes(MAX_PAUSE_MINUTES) is None
    assert validate_minutes(MAX_PAUSE_MINUTES + 1)
    assert validate_minutes(-1) == "Time must be >= 0"
    assert validate_minutes(float("nan"))
    assert validate_minutes(True)
    assert validate_minutes("5")


def test_corrupt_config_falls_back_and_is_kept(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    path.write_text("{not json")
    monkeypatch.setattr(config, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(config, "CONFIG_FILE", str(path))
    data = config.load_config()
    assert data["enabled_services"] == ["dropbox"]
    assert (tmp_path / "config.json.bad").read_text() == "{not json"


def test_save_config_is_atomic_and_migrates(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"dropbox_path": "C:\\Dropbox\\Dropbox.exe"}))
    monkeypatch.setattr(config, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(config, "CONFIG_FILE", str(path))
    data = config.load_config()
    assert data["service_paths"]["dropbox"] == "C:\\Dropbox\\Dropbox.exe"
    config.save_config(data)
    assert json.loads(path.read_text())["service_paths"]["dropbox"]
    assert not (tmp_path / "config.json.tmp").exists()


def test_not_msix_in_tests():
    assert runtime.is_msix_packaged() is False


def test_log_dir_is_under_localappdata(monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", "C:\\Users\\x\\AppData\\Local")
    assert runtime.log_dir() == "C:\\Users\\x\\AppData\\Local\\SyncFreeze\\logs"


def test_attach_is_noop_when_streams_work():
    before = (sys.stdout, sys.stderr)
    assert console.attach_parent_console() is None
    assert (sys.stdout, sys.stderr) == before
