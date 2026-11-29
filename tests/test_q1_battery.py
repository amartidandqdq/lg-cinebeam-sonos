"""tools/q1_battery.py: the operator's Q1 battery, on the watcher's own configuration rules."""
import importlib.util
import json
import pathlib
import sys

import pytest


@pytest.fixture
def battery(watcher, monkeypatch):
    source = pathlib.Path(__file__).resolve().parents[1]/'tools/q1_battery.py'
    spec = importlib.util.spec_from_file_location('q1_battery_tool', source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, 'load_watcher', lambda: watcher)
    monkeypatch.setenv('ALLOW_INSECURE_TLS', '1')
    monkeypatch.setenv('SONOS_BT', '12:34:56:78:9a:bc')
    monkeypatch.setenv('LG_HOST', '192.0.2.1')  # the tool writes the flags into the environment
    asked = []

    class Probe(watcher.RootProbe):
        def probe(self):
            return True

        def uptime(self):
            return 500.0

        def luna(self, uri, payload=None, t=6):
            asked.append((self.host, (payload or {}).get('address')))
            return {'returnValue': True}

    monkeypatch.setattr(watcher, 'RootProbe', Probe)
    return module, asked


def test_bt_and_host_flags_are_the_ones_queried(battery, monkeypatch, capsys):
    module, asked = battery
    monkeypatch.setattr(sys, 'argv', ['q1_battery.py', '--host', '192.0.2.9', '--bt', '12:34:56:78:9A:BD'])
    assert module.main() == 0
    assert json.loads(capsys.readouterr().out)['bt'] == '12:34:56:78:9a:bd'
    addresses = {address for _, address in asked if address}
    assert addresses == {'12:34:56:78:9a:bd'}
    assert {host for host, _ in asked} == {'192.0.2.9'}


def test_invalid_flag_is_a_clean_error(battery, monkeypatch, capsys):
    module, asked = battery
    monkeypatch.setattr(sys, 'argv', ['q1_battery.py', '--bt', 'not-an-address'])
    assert module.main() == 2
    assert 'Traceback' not in capsys.readouterr().err
    assert asked == []


def test_repair_counts_already_connected_as_accepted(battery, watcher, monkeypatch, capsys):
    module, asked = battery

    class DeadLinkProbe(watcher.RootProbe):
        def probe(self):
            return True

        def uptime(self):
            return 500.0

        def luna(self, uri, payload=None, t=6):
            asked.append(uri)
            if uri == watcher.A2DP_CONNECT:
                return {'returnValue': False, 'errorCode': 131}
            return {'returnValue': False, 'errorCode': 106}

    monkeypatch.setattr(watcher, 'RootProbe', DeadLinkProbe)
    monkeypatch.setattr(sys, 'argv', ['q1_battery.py', '--repair'])
    assert module.main() == 0
    repair = json.loads(capsys.readouterr().out)['repair']
    assert repair['note'].startswith('131 already connected')
    assert repair['link_after'] == 'unavailable'
    assert watcher.A2DP_CONNECT in asked


def test_root_down_is_a_json_error(battery, watcher, monkeypatch, capsys):
    module, asked = battery

    class DownProbe(watcher.RootProbe):
        def probe(self):
            self.lost(watcher.RootError("ssh_failed", "no route"))
            return False

    monkeypatch.setattr(watcher, 'RootProbe', DownProbe)
    monkeypatch.setattr(sys, 'argv', ['q1_battery.py'])
    assert module.main() == 2
    error = json.loads(capsys.readouterr().err)
    assert error == {'error': 'root_unavailable', 'detail': 'ssh_failed: no route'}
