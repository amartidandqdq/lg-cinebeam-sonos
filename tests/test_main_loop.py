"""Drive main() with a fake projector and a fake clock (the sim fixture); no network, no sleeping."""
import pytest


def test_service_restart_on_running_projector_never_presses_remote_keys(sim):
    sim["start_cycle"] = False
    sim["connect_works"] = False
    calls = sim["run"]()
    assert "menu" not in calls
    assert calls == []


def test_fresh_power_on_replays_menu_once_then_luna_only_retries(sim):
    sim["connect_works"] = False
    sim["script"] = [False] * 4 + [True]  # extinction confirmee puis allumage
    calls = sim["run"]()
    assert calls[:3] == ["luna", "luna", "menu"]
    assert calls.count("menu") == 1
    assert len(calls) == 3 + 4 * 2


def test_lan_blip_does_not_trigger_a_new_reconnect(sim):
    sim["script"] = [True, "manual", False, True]  # connecte, choix manuel, 1 sonde ratee
    assert sim["run"]() == ["luna"]


def test_real_power_cycle_reconnects_again(sim):
    sim["script"] = [True, "manual", False, False, False, False, True]
    calls = sim["run"]()
    assert calls == ["luna", "luna"]  # 1 reconnexion au demarrage + 1 apres le vrai cycle


def test_short_power_cycle_under_the_hysteresis_still_reconnects(sim):
    sim["script"] = [True, "reboot", True]  # BT perdu pendant la coupure -> reconnexion (luna seul)
    assert sim["run"]() == ["luna"]  # ambiguous cycle is observation by default


def test_blip_with_bt_still_active_does_nothing(sim):
    sim["script"] = [True, False, True]
    assert sim["run"]() == ["luna"]


@pytest.mark.parametrize("misses", [1, 2, 3])
def test_subthreshold_cycles_reconnect_without_menu(sim, misses):
    sim["script"] = [True, "reboot"] + [False] * (misses - 1) + [True]
    assert sim["run"]() == ["luna"]


def test_repeated_short_cycles_reconnect_once_each(sim):
    sim["script"] = [True, "reboot", True, "reboot", True]
    assert sim["run"]() == ["luna"]


def test_manual_hdmi_during_retry_wait_cancels_retries(sim):
    sim["connect_works"] = False
    sim["script"] = [True, {"out": "external_arc"}]
    assert sim["run"]() == ["luna", "luna", "menu"]


def test_registration_failure_closes_socket_before_retry(sim, watcher, monkeypatch, fake_ws):
    class FailedRegistration(fake_ws):
        closed = 0

        def recv(self, timeout=None):
            raise TimeoutError

        def close(self):
            self.closed += 1

    connections = []

    def open_ws():
        ws = FailedRegistration()
        connections.append(ws)
        return ws

    monkeypatch.setattr(watcher, "open_ws", open_ws)
    sim["limit"] = 30
    assert sim["run"]() == []
    assert connections
    assert all(ws.closed == 1 for ws in connections)


@pytest.mark.parametrize("output", ["tv_speaker", "external_arc", "bt_headphones", "bt_soundbar", None])
def test_startup_is_observation_only(sim, output):
    sim["start_cycle"] = False
    sim["out"] = output
    assert sim["run"]() == []


def test_first_read_after_cycle_preserves_external_output(sim):
    sim["out"] = "external_arc"
    sim["script"] = [False] * 4 + [True]
    assert sim["run"]() == []


def test_ambiguous_outage_does_not_take_output_back(sim):
    sim["script"] = [False] * 4 + [True, "reboot", True]
    assert sim["run"]() == ["luna"]


def test_failed_blip_recovery_follows_retry_ladder(sim, watcher, monkeypatch):
    monkeypatch.setenv("AUTO_RECOVER_BLIPS", "1")
    sim["script"] = [True, "reboot", {"connect_works": False}, True]
    sim["run"]()
    log = watcher.LOG_FILE.read_text()
    assert log.count("sortie BT perdue apres une coupure") == 1
    assert "dans 2 min" in log and "echec definitif" in log


def test_explicit_blip_recovery_is_luna_only(sim, watcher, monkeypatch):
    monkeypatch.setenv("AUTO_RECOVER_BLIPS", "1")
    sim["script"] = [True, "reboot", True]
    assert sim["run"]() == ["luna", "luna"]
