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


class Stop(Exception):
    pass


class FakeWS:
    def send(self, _):
        pass

    def recv(self, timeout=None):
        return '{"type":"registered","payload":{"client-key":"key"}}'

    def close(self):
        pass


@pytest.fixture
def fake_ws():
    return FakeWS


@pytest.fixture
def rec(watcher):
    return watcher.Recovery()


@pytest.fixture
def sim(watcher, monkeypatch):
    clock = [0.0]
    st = {"out": "tv_speaker", "calls": [], "connect_works": True, "script": [], "limit": 5000.0,
          "start_cycle": True}

    def reachable():
        if clock[0] > st["limit"]:
            raise Stop
        item = st["script"].pop(0) if st["script"] else True
        if isinstance(item, dict):
            st.update(item)
            return True
        if item == "manual":  # utilisateur choisit une autre sortie a la main
            st["out"] = "tv_speaker"
            return True
        if item == "reboot":  # cycle d'alimentation plus court que l'hysterese : le lien BT est perdu
            st["out"] = "tv_speaker"
            return False
        return item

    def connector(how):
        def fn(ws):
            st["calls"].append(how)
            if st["connect_works"]:
                st["out"] = "bt_soundbar"
        return fn

    watcher.CK_FILE.write_text("key")
    watcher.CK_FILE.chmod(0o600)
    monkeypatch.setattr(watcher.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    monkeypatch.setattr(watcher.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(watcher, "reachable", reachable)
    monkeypatch.setattr(watcher, "open_ws", lambda: FakeWS())
    monkeypatch.setattr(watcher, "sound_output", lambda ws: st["out"])
    monkeypatch.setattr(watcher, "luna_connect", connector("luna"))
    monkeypatch.setattr(watcher, "menu_connect", connector("menu"))
    monkeypatch.setenv("SONOS_BT", "12:34:56:78:9a:bc")
    monkeypatch.setenv("ALLOW_INSECURE_TLS", "1")
    monkeypatch.setenv("MENU_FALLBACK", "1")
    monkeypatch.setenv("MENU_PROFILE", "hu710qke-webos24")
    monkeypatch.setenv("ROOT_MODE", "ssap")  # hermetic: no SSH attempt in loop tests

    def run():
        if st["start_cycle"]:
            st["script"] = [False] * 4 + st["script"]
        with pytest.raises(Stop):
            watcher.validate_config()
            watcher.main()
        return st["calls"]

    st["run"] = run
    return st
