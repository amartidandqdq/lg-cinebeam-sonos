import importlib.util
import pathlib

import pytest


@pytest.fixture
def pair():
    source = pathlib.Path(__file__).resolve().parents[1]/'tools/pair.py'
    spec = importlib.util.spec_from_file_location('pair_tool', source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_existing_pair_key_is_never_replaced_on_refusal(pair, tmp_path, monkeypatch):
    key = tmp_path/'client-key.txt'
    key.write_text('private-existing-key')
    key.chmod(0o600)
    class Socket:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
    class Core:
        SessionError = RuntimeError
        TLS_SETTINGS = ()
        def validate_config(self, names, overrides):
            pass
        def open_ws(self):
            return Socket()
        def read_key(self):
            return key.read_text()
        def register(self, ws, saved):
            raise RuntimeError('registration_refused')
    monkeypatch.setattr(pair, 'load_watcher', lambda: Core())
    with pytest.raises(RuntimeError):
        pair.pair('192.0.2.2', key)
    assert key.read_text() == 'private-existing-key'


@pytest.mark.parametrize('env,error', [({}, 'TLS requires'),
                                       ({'ALLOW_INSECURE_TLS': '1', 'TLS_FINGERPRINT': 'abc'}, 'TLS_FINGERPRINT')])
def test_pairing_applies_the_environment_tls_policy_before_connecting(pair, tmp_path, monkeypatch, env, error):
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match=error):
        pair.pair('192.0.2.2', tmp_path/'client-key.txt')


def test_pairing_host_follows_the_lg_host_rules(pair, tmp_path, monkeypatch):
    monkeypatch.setenv('ALLOW_INSECURE_TLS', '1')
    key = tmp_path/'client-key.txt'
    with pytest.raises(ValueError, match='^LG_HOST'):
        pair.pair('https://x/a', key)
    assert not key.exists()


@pytest.mark.parametrize('replies,saved', [
    (['{"type":"response","payload":{"pairingType":"PROMPT"}}',
      '{"type":"registered","payload":{"client-key":"granted"}}'], 'granted'),
    (['[]'], None),
    (['not json'], None),
])
def test_new_pairing_saves_only_a_granted_key(pair, tmp_path, monkeypatch, replies, saved):
    core = pair.load_watcher()
    class Socket:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def send(self, content):
            pass
        def recv(self, timeout):
            return replies.pop(0)
    monkeypatch.setattr(core, 'open_ws', Socket)
    monkeypatch.setattr(pair, 'load_watcher', lambda: core)
    monkeypatch.setenv('ALLOW_INSECURE_TLS', '1')
    key = tmp_path/'client-key.txt'
    if saved:
        pair.pair('192.0.2.2', key)
        assert key.read_text() == saved
    else:
        with pytest.raises(core.SessionError):
            pair.pair('192.0.2.2', key)
        assert not key.exists()
