import importlib.util
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session")
def watcher():
    spec = importlib.util.spec_from_file_location("sonos_watcher", ROOT / "watcher" / "sonos-watcher.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(autouse=True)
def private_files(watcher, monkeypatch, tmp_path):
    """Never touch the real ~/sonos-watcher: its watcher.log is read by --diagnose and by the
    campaign, its pause flag stops the service."""
    monkeypatch.setattr(watcher, "LOG_FILE", tmp_path / "watcher.log")
    monkeypatch.setattr(watcher, "PAUSE_FILE", tmp_path / "paused")
    monkeypatch.setattr(watcher, "CK_FILE", tmp_path / "client-key.txt")


@pytest.fixture(autouse=True)
def default_settings(watcher, monkeypatch):
    """Start every test from the default settings with none in the environment; validate_config()
    writes module globals, so they are restored after each test."""
    for name, (attr, _) in watcher.SETTINGS.items():
        monkeypatch.delenv(name, raising=False)
        monkeypatch.setattr(watcher, attr, watcher.DEFAULTS[name])
