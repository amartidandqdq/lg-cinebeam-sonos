#!/usr/bin/env python3
"""Conservative local Bluetooth recovery for the measured LG HU710QKE / webOS 24.
Observe at startup; recover default output after a detected off/on cycle. Exact route
stability does not prove device identity, A2DP connection or audible audio. See README;
the main-loop phases (class Recovery) are documented in docs/state-machine.md.
"""
import argparse
import hashlib
import hmac
import http.client
import io
import itertools
import json
import logging
import os
import pathlib
import re
import shlex
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.parse
from datetime import datetime
from enum import Enum
from logging.handlers import RotatingFileHandler
from typing import NamedTuple

from PIL import Image, ImageStat
from websockets.sync.client import connect

PORT = 3001
CK_FILE = pathlib.Path.home() / "sonos-watcher" / "client-key.txt"
LOG_FILE = pathlib.Path.home() / "sonos-watcher" / "watcher.log"
PAUSE_FILE = LOG_FILE.parent / "paused"
TARGET = "bt_soundbar"  # nom qui reconnecte la Sonos (bt_audio est annule)
FALLBACK = "tv_speaker"  # sortie par defaut du projecteur apres un echec BT
POLL = 10          # s entre deux sondes quand le projecteur est joignable
SCAN = 15          # s entre deux scans quand il est eteint
OFF_AFTER = 4      # sondes ratees d'affilee avant de conclure "eteint" (coupure LAN != extinction)
BLIP_POLL = 5      # s entre deux sondes quand une sonde vient d'echouer
RETRY_DELAYS = (15, 120, 600, 1800)  # s avant chaque reprise apres un echec ; ensuite on abandonne
ROLLBACK_PAUSE = 2  # s entre deux essais luna quand la sortie est revenue sur tv_speaker
CHANGE_OUTPUT_TIMEOUT = 10  # s : le projecteur repond lentement juste apres la connexion BT
DROP_CONFIRM_READS = 2   # lectures tv_speaker consecutives (>= 1 POLL) avant d'agir
MAX_DROP_RECOVERIES = 5  # par allumage : au-dela, on laisse la sortie telle quelle
LINK_HOT_WINDOW = 900.0  # s de regime chaud apres une transition de route ou de lien
LINK_CONFIRM_READS = 2  # lectures lien non connecte consecutives avant de declarer bt_link_lost
Q1_MAX_CAPTURES = 5     # captures Q1 par allumage : un episode = une capture, pas plus
MAX_SCREENSHOT_BYTES = 4 * 1024 * 1024

# --- settings: defaults here, values from the environment only through validate_config() ---
HOST = "192.168.1.2"  # LG_HOST : IP LAN du projecteur (reserver sur la box)
SONOS_BT = ""  # adresse BT de l'Arc Ultra (= MAC Wi-Fi), requise
WARMUP = 25.0  # s d'attente apres l'allumage (services webOS)
STABILITY_SECONDS = 10.0
TLS_FINGERPRINT = ""
ALLOW_INSECURE_TLS = False
AUTO_RECOVER_BLIPS = False
AUTO_RECOVER_DROPS = False  # reconnexion quand la route BT retombe sur tv_speaker projecteur allume
MENU_FALLBACK = False
MENU_PROFILE = ""
MEASURED_MENU_PROFILE = "hu710qke-webos24"
# Settings -> Sound -> Sound Out -> Use Wireless Speaker -> (options) -> 1er appareil enregistre
# (Living Room SONOS XXXX) -> Connect. Releve a l'ecran le 2026-10-25 sur webOS 24.
DEFAULT_MENU_KEYS = ["DOWN", "ENTER", "RIGHT", "DOWN", "ENTER", "DOWN", "DOWN", "ENTER",
                     "RIGHT", "ENTER", "DOWN", "ENTER", "DOWN", "ENTER"]
MENU_KEYS = DEFAULT_MENU_KEYS
ROOT_MODE = "auto"  # auto|ssap|root : transport SSH root vers le projecteur
ROOT_SSH_KEY = str(pathlib.Path.home() / ".ssh" / "id_ed25519")
ROOT_KNOWN_HOSTS = str(pathlib.Path.home() / ".ssh" / "known_hosts.cinebeam")
LINK_POLL = 60.0  # s entre deux lectures du lien quand le WS est tombe
LINK_POLL_CALM = 300.0  # s, regime calme : lien stable
LINK_POLL_HOT = 30.0  # s, regime chaud apres une transition


def validate_bt(addr):
    """Adresse BT bien formee et pas le placeholder du depot."""
    addr = addr.strip().lower()
    if not re.fullmatch(r"([0-9a-f]{2}:){5}[0-9a-f]{2}", addr) or addr.startswith("aa:bb:cc:"):
        raise ValueError("absent ou invalide (attendu aa:bb:cc:dd:ee:ff, voir watcher.env.example)")
    return addr


def parse_keys(text):
    return [k.strip().upper() for k in text.split(",") if k.strip()] or DEFAULT_MENU_KEYS


def _menu_keys(text):
    keys = parse_keys(text)
    if len(keys) > 32:
        raise ValueError("must contain at most 32 keys")
    if any(key not in {"UP", "DOWN", "LEFT", "RIGHT", "ENTER", "EXIT", "BACK", "HOME"} for key in keys):
        raise ValueError("contains an unsupported key")
    return keys


def _host(text):
    if len(text) > 253 or any(not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", part)
                              for part in text.split(".")):
        raise ValueError("must be a host name or IPv4 address, without scheme or port")
    return text


def _number(low, high):
    def parse(text):
        try:
            value = float(text)
        except ValueError:
            raise ValueError("must be numeric") from None
        if not low <= value <= high:
            raise ValueError(f"must be between {low} and {high}")
        return value
    return parse


def _choice(*allowed):
    def parse(text):
        if text not in allowed:
            raise ValueError("must be one of " + ", ".join(allowed))
        return text
    return parse


def _flag(text):
    if text not in ("0", "1"):
        raise ValueError("must be 0 or 1")
    return text == "1"


def _fingerprint(text):
    pin = text.replace(":", "").lower()
    if pin and not re.fullmatch(r"[0-9a-f]{64}", pin):
        raise ValueError("must contain a SHA256 fingerprint")
    return pin


SETTINGS = {
    "LG_HOST": ("HOST", _host),
    "SONOS_BT": ("SONOS_BT", validate_bt),
    "WARMUP": ("WARMUP", _number(0, 300)),
    "STABILITY_SECONDS": ("STABILITY_SECONDS", _number(10, 60)),
    "TLS_FINGERPRINT": ("TLS_FINGERPRINT", _fingerprint),
    "ALLOW_INSECURE_TLS": ("ALLOW_INSECURE_TLS", _flag),
    "AUTO_RECOVER_BLIPS": ("AUTO_RECOVER_BLIPS", _flag),
    "AUTO_RECOVER_DROPS": ("AUTO_RECOVER_DROPS", _flag),
    "MENU_FALLBACK": ("MENU_FALLBACK", _flag),
    "MENU_PROFILE": ("MENU_PROFILE", str),
    "MENU_KEYS": ("MENU_KEYS", _menu_keys),
    "ROOT_MODE": ("ROOT_MODE", _choice("auto", "ssap", "root")),
    "ROOT_SSH_KEY": ("ROOT_SSH_KEY", str),
    "ROOT_KNOWN_HOSTS": ("ROOT_KNOWN_HOSTS", str),
    "LINK_POLL": ("LINK_POLL", _number(20, 600)),
    "LINK_POLL_CALM": ("LINK_POLL_CALM", _number(60, 600)),
    "LINK_POLL_HOT": ("LINK_POLL_HOT", _number(20, 120)),
}
DEFAULTS = {name: globals()[attr] for name, (attr, _) in SETTINGS.items()}
TLS_SETTINGS = ("TLS_FINGERPRINT", "ALLOW_INSECURE_TLS")


def _check_tls(values):
    if not values["TLS_FINGERPRINT"] and not values["ALLOW_INSECURE_TLS"]:
        raise ValueError("TLS requires a verified TLS_FINGERPRINT or explicit ALLOW_INSECURE_TLS=1")


def _check_menu(values):
    if values["MENU_FALLBACK"] and values["MENU_PROFILE"] != MEASURED_MENU_PROFILE:
        raise ValueError("MENU_FALLBACK requires the measured MENU_PROFILE")


def _check_link_poll(values):
    if values["LINK_POLL_HOT"] > values["LINK_POLL_CALM"]:
        raise ValueError("LINK_POLL_HOT must not exceed LINK_POLL_CALM")


CHECKS = ((TLS_SETTINGS, _check_tls), (("MENU_FALLBACK", "MENU_PROFILE"), _check_menu),
          (("LINK_POLL_HOT", "LINK_POLL_CALM"), _check_link_poll))
REQUIRED = ("SONOS_BT",)  # no usable default: validated as if set to ""


def validate_config(names=tuple(SETTINGS), overrides=None):
    """Read the named settings (default: all) from `overrides` (env name -> text, e.g. a tool's
    command-line flags) or else the environment, validate, then apply them."""
    values = {}
    source = {**os.environ, **(overrides or {})}
    for name in names:
        attr, parse = SETTINGS[name]
        text = source.get(name, "" if name in REQUIRED else None)
        try:
            values[attr] = DEFAULTS[name] if text is None else parse(text)
        except ValueError as exc:
            raise ValueError(f"{name} {exc}") from None
    for needed, check in CHECKS:
        if set(needed) <= set(names):
            check(values)
    globals().update(values)


def validate_tls_policy():
    _check_tls(globals())


def classify_output(output):
    if output == TARGET:
        return "TARGET"
    if output == FALLBACK:
        return "DEFAULT_FALLBACK"
    return "OTHER_USER_OUTPUT" if isinstance(output, str) and output else "UNKNOWN"


def actionable(output):
    """Only the target and the default fallback may be changed: any other output is the user's choice."""
    return output in (TARGET, FALLBACK)


# The projector presents a self-signed certificate: trust comes from TLS_FINGERPRINT, or from the
# explicit ALLOW_INSECURE_TLS home-LAN opt-in; port 3001 must never be exposed outside the LAN.
ctx = ssl.create_default_context()
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE


class PowerTracker:
    """Allume/eteint avec hysteresis : 'off' seulement apres `off_after` sondes ratees d'affilee."""

    def __init__(self, off_after=OFF_AFTER):
        self.off_after = off_after
        self.online = True  # on suppose le projecteur allume au demarrage du service
        self.misses = 0

    def update(self, reachable):
        if reachable:
            self.misses = 0
            if not self.online:
                self.online = True
                return "on"
            return None
        self.misses += 1
        if self.online and self.misses >= self.off_after:
            self.online = False
            return "off"
        return None


def methods_for(failed_rounds, adopted, root_ok=False):
    """Methodes a essayer. Le root passe en premier quand le transport est disponible
    (connect direct + route luna, sans popup) ; l'alerte SSAP reste le repli. Le menu
    rejoue des touches visibles a l'ecran : uniquement au 1er tour apres un vrai allumage,
    jamais en reprise ni sur un projecteur deja allume (`adopted`)."""
    base = ["root", "luna"] if root_ok else ["luna", "luna"]
    if failed_rounds == 0 and not adopted and MENU_FALLBACK:
        return base + ["menu"]
    return base


def root_connect(probe, ws):
    """Etape 3 en root : connect direct + route par luna (valide a la main le 2026-11-09 :
    lien en ~3 s, route basculee par setSystemSettings inaccessible sans root). Le connect
    fait apparaitre le popup '<Sonos> wants to connect' qui ne disparait pas sans action :
    confirmation par ENTER, meme chemin que le repli SSAP."""
    probe.connect_bt()
    time.sleep(2)
    if allowed_output(ws) == FALLBACK:
        probe.set_route()
    confirm_popup(ws)


def fmt_delay(seconds):
    return f"{seconds} s" if seconds < 60 else f"{seconds // 60} min"


def retry_delay(failed_rounds):
    """Delai avant la reprise suivante (failed_rounds >= 1), None = abandon jusqu'au prochain allumage."""
    return RETRY_DELAYS[failed_rounds - 1] if failed_rounds <= len(RETRY_DELAYS) else None


class Phase(str, Enum):
    """Recovery phase for the current power-on. Diagram and transition table: docs/state-machine.md."""
    STARTUP_OBSERVE = "STARTUP_OBSERVE"  # service started on a running projector: read once, never act
    OFF = "OFF"                          # OFF_AFTER consecutive probes missed
    RECOVER = "RECOVER"                  # next output reading may start a connect round
    RETRY_WAIT = "RETRY_WAIT"            # a round failed; nothing until next_try (monotonic)
    WATCH = "WATCH"                      # settled for this power-on; only drops/blips can reopen it


class LinkUpdate(NamedTuple):
    capture: bool
    changed: bool


class Recovery:
    """Decisions of the main loop, without I/O: main() probes, reads and connects; this class decides.
    Every phase change goes through _enter(), which logs `state=OLD->NEW reason=...`."""

    def __init__(self):
        self.phase = Phase.STARTUP_OBSERVE
        self.reason = "service_start"
        self.since = datetime.now().isoformat(timespec="seconds")
        self.luna_only = True   # no menu keys: startup, blip/drop recovery (only a real power-on allows them)
        self.failed_rounds = 0
        self.next_try = 0.0     # monotonic : pas de reprise avant cet instant
        self.had_miss = False   # une sonde a rate depuis la derniere lecture de la sortie
        self.last_bt = False    # derniere sortie lue = bt_* (permet de reperer un cycle plus court que OFF_AFTER)
        self.drop_reads = 0     # lectures tv_speaker consecutives alors que la route BT etait active
        self.drops = 0          # reconnexions apres perte de route pour cet allumage
        self.link_down = False  # WS deja signale indisponible : on ne le relogue pas a chaque essai
        self.link = "unknown"   # dernier etat du lien A2DP lu par le root (state.json / --diagnose)
        self.link_reads = 0     # lectures lien non connecte consecutives (confirmation bt_link_lost)
        self.link_flag = False  # episode bt_link_lost en cours : log unique jusqu'au retablissement
        self.link_episodes = 0  # episodes bt_link_lost depuis l'allumage
        self.q1_captures = 0    # captures Q1 lancees depuis l'allumage (plafond Q1_MAX_CAPTURES)

    def _enter(self, phase, reason):
        if phase is not self.phase:
            log(f"state={self.phase.value}->{phase.value} reason={reason}")
            self.since = datetime.now().isoformat(timespec="seconds")
        self.phase, self.reason = phase, reason

    def power_off(self):
        self.failed_rounds, self.next_try, self.link_down = 0, 0.0, False
        self._enter(Phase.OFF, "power_off")

    def power_on(self):
        self.luna_only, self.had_miss, self.last_bt, self.drop_reads, self.drops = False, False, False, 0, 0
        self.link, self.link_reads, self.link_flag, self.link_episodes = "unknown", 0, False, 0
        self.q1_captures = 0
        self._enter(Phase.RECOVER, "power_on")

    def probe_missed(self):
        self.had_miss = True

    def waiting(self, now):
        """True while a retry is scheduled; once due, the phase moves to RECOVER."""
        if self.phase is not Phase.RETRY_WAIT:
            return False
        if now < self.next_try:
            return True
        self._enter(Phase.RECOVER, f"retry_{self.failed_rounds}_due")
        return False

    def session_failed(self):
        """True only on the first failure, so an outage is logged once."""
        first, self.link_down = not self.link_down, True
        return first

    def session_restored(self):
        restored, self.link_down = self.link_down, False
        return restored

    def on_reading(self, out):
        """Process one output reading; True when a connect round must run now."""
        kind = classify_output(out)
        if self.phase is Phase.STARTUP_OBSERVE:
            log(f"observation au demarrage: {kind}; identite BT non verifiee")
            self._enter(Phase.WATCH, "startup_observation")
        if self.phase is Phase.WATCH:
            trigger = self._watch(kind)
            if trigger is None:
                return False
            self.failed_rounds, self.next_try, self.luna_only = 0, 0.0, True
            self._enter(Phase.RECOVER, trigger)
        self.had_miss = False
        if kind == "TARGET":
            log("route BT cible selectionnee; identite non verifiee")
            self.last_bt = True
            self._enter(Phase.WATCH, "bt_route_selected")
            return False
        if kind != "DEFAULT_FALLBACK":
            log(f"sortie changee a la main ({out}) — reprises annulees")
            self._enter(Phase.WATCH, "other_output_respected")
            return False
        log(f"sortie actuelle {out} -> connexion Sonos...")
        return True

    def _watch(self, kind):
        """WATCH: returns the reason to reopen recovery, or None to keep watching."""
        if AUTO_RECOVER_BLIPS and self.had_miss and self.last_bt and kind == "DEFAULT_FALLBACK":
            # BT actif avant la coupure, autre sortie au retour : cela peut etre un redemarrage
            # plus court que OFF_AFTER. On reconnecte par luna seul, sans navigation dans les menus.
            log("sortie BT perdue apres une coupure — reconnexion (luna seul)")
            return "blip_lost_bt"
        if AUTO_RECOVER_DROPS and not self.had_miss and self.last_bt and kind == "DEFAULT_FALLBACK":
            # Projecteur reste allume, Sonos decrochee : on confirme puis on reconnecte (luna seul).
            self.drop_reads += 1
            if self.drop_reads < DROP_CONFIRM_READS:
                return None
            self.drop_reads = 0
            if self.drops >= MAX_DROP_RECOVERIES:
                log(f"route BT perdue {self.drops + 1} fois depuis l'allumage — sortie laissee telle quelle")
                self.last_bt = False
                self.reason = "drop_cap_reached"
                return None
            self.drops += 1
            log("route BT perdue projecteur allume — reconnexion (luna seul)")
            return "bt_route_dropped"
        self.drop_reads = 0
        self.last_bt, self.had_miss = kind == "TARGET", False
        return None

    def link_seen(self, state):
        """A link state read outside WATCH (WS down): shown in state.json, no decision taken."""
        self.link = state

    def on_link(self, state):
        """Enregistre un etat du lien A2DP lu par le root (appele en WATCH sur route cible).
        capture: cette lecture ouvre un episode down/unavailable dont la batterie Q1 doit capturer
        l'evidence tout de suite : l'etat est ephemere (le lien se retablit seul). Une capture par
        episode, au plus Q1_MAX_CAPTURES par allumage, tous episodes confondus.
        changed: the state differs from the previous reading (a link transition)."""
        was_flagged, previous = self.link_flag, self.link
        self._track_link(state)
        capture = (self.link_flag and not was_flagged and state in ("down", "unavailable")
                   and self.q1_captures < Q1_MAX_CAPTURES)
        if capture:
            self.q1_captures += 1
        return LinkUpdate(capture=capture, changed=state != previous)

    def _track_link(self, state):
        """Etape 1 : rendre la panne visible (route TARGET + lien mort, le cas du 2026-11-09 19:52) ;
        aucune reprise ici. 'unavailable' (106) est ambigu (reset bluetooth2, desappairage, adresse
        changee) : discrimination requise, pas d'action."""
        previous, self.link = self.link, state
        if state in ("connected", "connecting"):
            self.link_reads = 0
            if self.link_flag:
                log("lien A2DP retabli")
                self.reason = "link_restored"
                self.link_flag = False
            return
        if state == "unavailable":
            if not self.link_flag or previous != state:
                log("lien A2DP unavailable (106) — cas ambigu, discrimination requise avant toute action")
                self.link_flag = True
            return
        if state != "down":  # unknown : erreur autre que 106, pas discriminante
            if not self.link_flag or previous != state:
                log(f"lien A2DP illisible ({state}) — discrimination requise avant toute action")
                self.link_flag = True
            return
        if not self.last_bt:
            return  # route non cible : un lien mort sans route BT est un etat respecte
        self.link_reads += 1
        if self.link_reads < LINK_CONFIRM_READS:
            return
        self.link_reads = 0
        if not self.link_flag:
            self.link_flag = True
            self.link_episodes += 1
            self.reason = "bt_link_lost"
            log(f"route BT affichee mais lien A2DP mort — panne visible (root, episode {self.link_episodes})")

    def methods(self, root_ok):
        return methods_for(self.failed_rounds, self.luna_only, root_ok)

    def on_round(self, result, now):
        if result.route_stable:
            self.last_bt = True
            self._enter(Phase.WATCH, "bt_route_stable")
        elif result.reason == "other_or_unknown_output":
            self._enter(Phase.WATCH, "other_output_respected")
        else:
            self.failed_rounds += 1
            delay = retry_delay(self.failed_rounds)
            if delay is None:
                log("echec definitif — Sonos eteinte ou hors de portee ? (reessai au prochain allumage)")
                self.last_bt = False
                self._enter(Phase.WATCH, "retries_exhausted")
            else:
                log(f"echec — reprise (luna seul) dans {fmt_delay(delay)}")
                self.next_try = now + delay
                self._enter(Phase.RETRY_WAIT, result.reason)

    def snapshot(self, now):
        """JSON-safe view for --diagnose; no secrets, addresses or outputs."""
        state = {"phase": self.phase.value, "reason": self.reason, "since": self.since,
                 "failed_rounds": self.failed_rounds, "drops": self.drops, "max_drops": MAX_DROP_RECOVERIES,
                 "session": "down" if self.link_down else "up", "link": self.link}
        if self.phase is Phase.RETRY_WAIT:
            at = datetime.now().timestamp() + max(0.0, self.next_try - now)
            state["next_retry_at"] = datetime.fromtimestamp(at).isoformat(timespec="seconds")
        return state


def state_file():
    return LOG_FILE.parent / "state.json"


def save_state(state):
    """Atomic best-effort write; a missing or read-only directory never stops the watcher."""
    path = state_file()
    try:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(state, pid=os.getpid()), sort_keys=True), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def load_state():
    try:
        state = json.loads(state_file().read_text(encoding="utf-8"))
        if not isinstance(state, dict):
            return None
    except (OSError, ValueError):
        return None
    pid = state.get("pid")
    if isinstance(pid, int) and pid > 0:
        try:
            os.kill(pid, 0)
            state["pid_alive"] = True
        except PermissionError:
            state["pid_alive"] = True
        except OSError:
            state["pid_alive"] = False
    return state


def log(msg):
    line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    print(line, flush=True)
    handler = RotatingFileHandler(LOG_FILE, maxBytes=1_000_000, backupCount=3, encoding="utf-8", delay=True)
    try:
        handler.emit(logging.LogRecord("sonos", logging.INFO, "", 0, line, (), None))
    except OSError:
        pass
    finally:
        handler.close()


def reachable():
    s = socket.socket()
    s.settimeout(2.0)
    try:
        return s.connect_ex((HOST, PORT)) == 0
    finally:
        s.close()


class SessionError(RuntimeError):
    pass


def verify_certificate(certificate):
    if TLS_FINGERPRINT and not hmac.compare_digest(hashlib.sha256(certificate).hexdigest(), TLS_FINGERPRINT):
        raise ValueError("certificate fingerprint mismatch")


def secure_connect(url):
    validate_tls_policy()
    parsed = urllib.parse.urlsplit(url)
    if (parsed.scheme != "wss" or parsed.hostname != HOST or parsed.username or parsed.password
            or parsed.port not in (None, PORT)):
        raise ValueError("untrusted websocket destination")
    ws = connect(url, ssl=ctx, origin=None, open_timeout=8, legacy=True)
    try:
        if TLS_FINGERPRINT:
            verify_certificate(ws.socket.getpeercert(binary_form=True))
    except Exception:
        close(ws)
        raise
    return ws


def open_ws():
    return secure_connect(f"wss://{HOST}:{PORT}/ssap/local")


def register(ws, key, timeout=8):
    if handshake(ws, {"client-key": key}, timeout) != key:
        raise SessionError("registration_invalid")


def handshake(ws, payload, timeout):
    """SSAP register; returns the client-key the projector grants (pairing and every session)."""
    ws.send(json.dumps({"type": "register", "id": "r", "payload": payload}))
    deadline = time.monotonic() + timeout
    for _ in range(64):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            message = json.loads(ws.recv(timeout=remaining))
            if not isinstance(message, dict):
                raise SessionError("registration_invalid")
            if message.get("type") == "error":
                raise SessionError("registration_refused")
            if message.get("type") == "registered":
                received = message.get("payload", {}).get("client-key")
                if not isinstance(received, str) or not received:
                    raise SessionError("registration_invalid")
                return received
        except (TypeError, ValueError, TimeoutError, OSError) as exc:
            raise SessionError("registration_invalid_or_timeout") from exc
    raise SessionError("registration_timeout")


REQUEST_IDS = itertools.count(1)


def call(ws, uri, payload=None, t=5):
    """One SSAP request; its id is never reused, so a late reply cannot answer a newer request."""
    request_id = f"w{next(REQUEST_IDS)}"
    deadline = time.monotonic() + t
    try:
        ws.send(json.dumps({"type": "request", "id": request_id, "uri": uri, "payload": payload or {}}))
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise SessionError("status_timeout")
            response = ws.recv(timeout=remaining)
            message = json.loads(response)
            if not isinstance(message, dict):
                raise SessionError("invalid_payload")
            if message.get("id") == request_id:
                if message.get("type") == "error":
                    raise SessionError("request_refused")
                return response
    except SessionError:
        raise
    except Exception as exc:
        raise SessionError("request_invalid_or_disconnected") from exc


def allowed_output(ws):
    """The current output when audio may be changed right now (no pause, actionable output), else None.
    Called before every mutation: the user may pause or pick another output at any time."""
    if PAUSE_FILE.exists():
        return None
    output = sound_output(ws)
    return output if actionable(output) and not PAUSE_FILE.exists() else None


def pointer(ws):
    """Remote-control input socket of the projector (a websocket, used as a context manager)."""
    path = json.loads(call(ws, "ssap://com.webos.service.networkinput/getPointerInputSocket"))["payload"]["socketPath"]
    return secure_connect(path)


def send_button(sp, key):
    sp.send(f"type:button\nname:{key}\n\n")


def menu_connect(ws):
    if not allowed_output(ws):
        return
    call(ws, "ssap://system.launcher/launch", {"id": "com.palm.app.settings"})
    time.sleep(7)  # 1er lancement apres boot lent : 3 s ne suffisaient pas
    if not allowed_output(ws):
        return
    with pointer(ws) as sp:
        for key in MENU_KEYS:
            if not allowed_output(ws):
                return
            send_button(sp, key)
            time.sleep(1.2)
        time.sleep(6)
        if allowed_output(ws):
            send_button(sp, "EXIT")


class RootError(RuntimeError):
    """Echec du transport root. Contrat : jamais un succes sans preuve — rc=0 sans sortie
    est une erreur, pas un succes (constat 2026-11-09 : luna-send sans PTY renvoie rc=0 muet)."""

    def __init__(self, reason, detail=""):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail


BT2 = "luna://com.webos.service.bluetooth2"
A2DP_CONNECT = f"{BT2}/a2dp/connect"
A2DP_STATUS = f"{BT2}/a2dp/getStatus"
SNOOP_LOG = "/tmp/btsnoop.cfa"  # tmpfs du projecteur ; la pile MTK ecrit <SNOOP_LOG>_MTK* (rotation)


def connect_accepted(reply):
    """a2dp/connect reply that is not a failure: 131 = Already connected, a no-op."""
    return bool(reply.get("returnValue")) or reply.get("errorCode") == 131


class RootProbe:
    """Transport root par SSH. -tt obligatoire : sans PTY, luna-send renvoie rc=0 sans
    aucune sortie — mecanisme intrinseque au PTY, verifie le 2026-11-09 (4 bras : -T direct,
    login shell, XDG_RUNTIME_DIR exporte : tous muets ; -tt : OK). Lectures : a2dp/getStatus
    et /proc/uptime. Ecritures (etape 3, validees a la main le 2026-11-09) : a2dp/connect
    direct (fini le hack alerte) et changeSoundOutput par luna (fini le detour SSAP)."""

    def __init__(self, host, key, known_hosts):
        self.host = host
        self.key = key
        self.known_hosts = known_hosts
        self.available = False
        self.reason = "not_probed"
        self.reason_detail = ""  # str(RootError) du dernier echec : reason + queue de stderr
        self.last_uptime = None  # dernier echantillon ; sert de reference pour blip vs reboot
        self.snoop_armed = False  # snoop MTK (re)arme : /tmp se vide au reboot du projecteur

    @staticmethod
    def _stderr_tail(result, limit=140):
        text = result.stderr.decode("utf-8", errors="replace").strip().replace("\n", " ")
        return text[-limit:]

    def _options(self, connect_timeout):
        """Options shared by ssh and scp."""
        # -F /dev/null : ignore les configs ssh systeme et utilisateur. Obligatoire sous
        # PrivateTmp (l'unite) : la resolution userns y fait apparaitre /etc/ssh/ssh_config.d
        # en nobody:nogroup et ssh refuse le fichier ("Bad owner or permissions"). Toutes les
        # options utiles sont passees en -o : le transport devient deterministe.
        return ["-F", "/dev/null", "-o", "BatchMode=yes", "-o", "LogLevel=ERROR",
                "-o", f"ConnectTimeout={connect_timeout}", "-i", self.key,
                # Cle epinglee a la premiere connexion (accept-new) : un changement de host key
                # devient une erreur franche (MITM potentiel), pas un prompt silencieux.
                "-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={self.known_hosts}"]

    def _run(self, remote, timeout):
        try:
            result = subprocess.run(["ssh", "-tt"] + self._options(2) + [f"root@{self.host}", remote],
                                    capture_output=True, timeout=timeout, check=False)
        except subprocess.TimeoutExpired:
            raise RootError("ssh_timeout") from None
        except OSError as exc:
            raise RootError("ssh_unavailable", exc.__class__.__name__) from None
        if result.returncode != 0:
            raise RootError("ssh_failed", self._stderr_tail(result))
        lines = [ln.strip() for ln in result.stdout.decode("utf-8", errors="replace")
                 .replace("\r", "\n").splitlines() if ln.strip()]
        if not lines:
            raise RootError("empty_output", self._stderr_tail(result))
        return lines[-1]  # derniere ligne non vide : insensible aux bannieres/eventuels \r de PTY

    def luna(self, uri, payload=None, t=6):
        """Appel luna one-shot. Erreur metier (errorCode) renvoyee telle quelle a l'appelant ;
        echec de transport -> RootError. Budgets : -w en ms < timeout subprocess."""
        if payload is None:
            payload = {}  # luna-send exige un payload positionnel, sinon il imprime son usage
        remote = f"luna-send -n 1 -w {int(t * 1000)} {shlex.quote(uri)}"
        remote += " " + shlex.quote(json.dumps(payload))
        line = self._run(remote, t + 4)
        try:
            reply = json.loads(line)
        except ValueError:
            detail = "<redacted: reply contains key material>" if "key" in line.lower() else line[:60]
            raise RootError("bad_json", detail) from None
        if not isinstance(reply, dict):
            raise RootError("bad_json", "not_an_object")
        return reply

    def probe(self):
        """Detection bornee : /proc/uptime lisible = transport root operationnel."""
        if not self.available:
            # le root a ete perdu : le projecteur a peut-etre reboote (/tmp vide, snoop off)
            self.snoop_armed = False
        try:
            self.uptime()
            self.available, self.reason = True, "ok"
            if not self.snoop_armed:
                try:
                    self.arm_snoop()
                    self.snoop_armed = True
                except RootError:
                    pass  # le snoop est un diagnostic : jamais bloquant
        except RootError as exc:
            self.lost(exc)
        return self.available

    def lost(self, exc):
        """Record a transport failure; the transport is probed again at the next power-on."""
        self.available, self.reason, self.reason_detail = False, exc.reason, str(exc)

    def uptime(self):
        line = self._run("cat /proc/uptime", 6)
        try:
            value = float(line.split()[0])
        except (IndexError, ValueError):
            raise RootError("bad_uptime", line[:40]) from None
        self.last_uptime = value
        return value

    def link_report(self):
        """{"state": connected / connecting / down / unavailable / unknown, plus the reply fields behind it}.
        Un lien coupe mais appaire devrait repondre connected:false ; 106 signale plutot un reset
        bluetooth2, un desappairage ou une adresse changee — d'ou 'unavailable', distinct de 'down'."""
        reply = self.luna(A2DP_STATUS, {"address": SONOS_BT})
        if not reply.get("returnValue"):
            code = reply.get("errorCode")
            return {"state": "unavailable" if code == 106 else "unknown", "errorCode": code}
        connected, connecting = bool(reply.get("connected")), bool(reply.get("connecting"))
        return {"state": "connected" if connected else ("connecting" if connecting else "down"),
                **{k: reply.get(k) for k in ("connected", "connecting", "playing")}}

    def link_status(self):
        return self.link_report()["state"]

    def arm_snoop(self):
        """Re-arme le snoop HCI de la pile MTK vers /tmp (tmpfs : zero flash, perdu au
        reboot — d'ou le re-armement a chaque (re)gain de root). Rotation native 2 Mo.
        Valide le 2026-11-09 : setTrace accepte du premier coup, fichier cree en ~1 s."""
        return self.luna(f"{BT2}/adapter/internal/setTrace", {"snoopTraceEnabled": True, "snoopLogPath": SNOOP_LOG})

    def fetch_snoop(self, directory):
        """Best effort copy of the snoop HCI trace next to a Q1 capture, before rotation or reboot."""
        try:
            subprocess.run(["scp"] + self._options(6) + [f"root@{self.host}:{SNOOP_LOG}_MTK*", f"{directory}/"],
                           capture_output=True, timeout=60, check=False)
        except (OSError, subprocess.TimeoutExpired):
            pass  # the JSON capture stays the primary evidence

    def connect_reply(self, t=15):
        """a2dp/connect direct (valide le 2026-11-09 : lien etabli en ~3 s, sans popup
        bloquant); the raw reply, judged by connect_accepted()."""
        return self.luna(A2DP_CONNECT, {"address": SONOS_BT}, t=t)

    def connect_bt(self, t=15):
        """connect_reply() that raises when the projector refused; the route re-read stays with
        the caller (connected ne prouve pas le routage)."""
        reply = self.connect_reply(t)
        if connect_accepted(reply):
            return reply
        raise RootError("a2dp_connect_failed", f"errorCode {reply.get('errorCode')}")

    def set_route(self, output=TARGET, t=10):
        """changeSoundOutput par luna root — passe par setSystemSettings, l'appel qui etait
        refuse 401 sans root (valide le 2026-11-09 : route basculee en ~3 s)."""
        return self.luna("luna://com.webos.service.apiadapter/audio/changeSoundOutput",
                         {"output": output}, t=t)


def q1_battery(probe, bt):
    """Batterie Q1 en lecture seule : face a un 106, distingue un lien coupe mais appaire
    (reparable par a2dp/connect) d'un reset de l'adaptateur ou d'un desappairage (permanent)."""
    return {
        "uptime": probe.uptime(),
        "a2dp_getStatus": probe.luna(A2DP_STATUS, {"address": bt}),
        "adapter_getStatus": probe.luna(f"{BT2}/adapter/getStatus"),
        "getLinkKey": probe.luna(f"{BT2}/device/internal/getLinkKey", {"address": bt}),
        "avrcp_getStatus": probe.luna(f"{BT2}/avrcp/getStatus", {"address": bt}),
    }


def q1_report(probe, bt):
    """The Q1 battery with its verdict, key material masked: what is filed and printed."""
    replies = q1_battery(probe, bt)
    return {"bt": bt, "verdict": q1_verdict(replies), "replies": q1_masked(replies)}


def q1_masked(replies):
    """Copie sans secret : tout champ *key* non vide (string ou liste d'octets) -> taille seule."""
    out = {}
    for name, reply in replies.items():
        if not isinstance(reply, dict):
            out[name] = reply
            continue
        clean = {}
        for key, value in reply.items():
            if "key" in key.lower() and value and isinstance(value, (str, list)):
                unit = "chars" if isinstance(value, str) else "bytes"
                clean[key] = f"<present: {len(value)} {unit}>"
            else:
                clean[key] = value
        out[name] = clean
    return out


def q1_verdict(replies):
    status = replies["a2dp_getStatus"]
    if status.get("returnValue"):
        return "link_up: no discrimination needed; keep this snapshot as the healthy reference"
    if status.get("errorCode") != 106:
        return f"unexpected errorCode {status.get('errorCode')}: extend the battery before acting"
    adapter, linkkey = replies["adapter_getStatus"], replies["getLinkKey"]
    if not adapter.get("returnValue") or adapter.get("powered") is False:
        return "106 with adapter down or reset: a2dp/connect cannot repair; re-check the adapter first"
    if not linkkey.get("returnValue") or not linkkey.get("linkKey"):
        return "106 with adapter up and no link key: unpaired or address changed; 106 is permanent, re-pair"
    return ("106 with adapter up and link key present: link down but still paired; "
            "a2dp/connect is expected to repair (tools/q1_battery.py --repair)")


def spawn_q1_capture(state):
    """Batterie Q1 dans un processus separe, sans bloquer la boucle. Tout echec (disque plein...)
    est logge, jamais laisse crasher la boucle."""
    capture = LOG_FILE.parent / "q1-captures" / f"{datetime.now():%Y%m%d-%H%M%S}-{state}.json"
    try:
        capture.parent.mkdir(parents=True, exist_ok=True)
        with open(capture.with_suffix(".err"), "w") as err:
            subprocess.Popen([sys.executable, str(pathlib.Path(__file__).resolve()),
                              "--q1-capture", str(capture)],
                             stdout=subprocess.DEVNULL, stderr=err)
    except OSError as exc:
        log(f"capture Q1 impossible ({exc.__class__.__name__}) — episode non documente")
        return None
    log(f"episode lien {state} — capture Q1 (lecture seule) -> {capture.name}")
    return capture


def confirm_popup(ws):
    """Le connect fait apparaitre un popup '<Sonos> wants to connect' (focus sur Yes) qui ne
    disparait pas sans action (constat utilisateur 2026-11-09) : le detecter et le confirmer
    par ENTER, que le connect vienne du chemin root ou de l'alerte SSAP. La route doit etre
    cible ou repli : toute autre sortie est respectee, on ne confirme pas a l'aveugle."""
    for _ in range(8):
        time.sleep(2)
        if not allowed_output(ws):
            return False
        state = popup_state(ws)
        if state == "UNKNOWN":
            log("  raison=screenshot_unavailable")
        if state == "YES_FOCUSED":
            if not allowed_output(ws):  # capturing the screen can take seconds
                return False
            log("  popup de connexion detecte -> Yes")
            try:
                press(ws, "ENTER")
            except (OSError, TimeoutError) as exc:
                # Socket pointeur lent juste apres l'allumage : le popup reste affiche, on reessaie
                # au tour suivant sans abandonner la session principale.
                log(f"  appui Yes impossible ({exc.__class__.__name__}) — nouvel essai")
                continue
            time.sleep(3)
            return True
    return False


def luna_connect(ws):
    """Connexion A2DP par l'alerte SSAP (repli sans root), invisible a l'ecran."""
    uri = A2DP_CONNECT
    params = {"address": SONOS_BT}
    alert = json.loads(call(ws, "ssap://system.notifications/createAlert", {
        "message": " ", "buttons": [{"label": "", "onClick": uri, "params": params}],
        "onclose": {"uri": uri, "params": params}, "onfail": {"uri": uri, "params": params}}))
    call(ws, "ssap://system.notifications/closeAlert", {"alertId": alert["payload"]["alertId"]})
    confirm_popup(ws)
    # On target, the popup was enough: no output write on a projector still busy connecting.
    if allowed_output(ws) == FALLBACK:
        call(ws, "ssap://com.webos.service.apiadapter/audio/changeSoundOutput", {"output": TARGET},
             t=CHANGE_OUTPUT_TIMEOUT)


# (x, y) -> couleur attendue sur une capture 960x540 du popup "<Sonos> wants to connect"
POPUP = {(640, 428): (125, 132, 140), (735, 428): (125, 132, 140),   # bouton No
         (645, 378): (230, 230, 230), (735, 392): (230, 230, 230),   # bouton Yes (focus)
         (205, 440): (202, 203, 205), (760, 360): (203, 204, 206)}   # fond du popup


def validate_screenshot_url(uri):
    parsed = urllib.parse.urlsplit(uri)
    if (parsed.scheme not in ("http", "https") or parsed.hostname != HOST
            or parsed.username or parsed.password or parsed.fragment
            or parsed.port not in (None, 80, 443, 3000, 3001)):
        raise ValueError("untrusted screenshot destination")
    if parsed.scheme == "http" and not ALLOW_INSECURE_TLS:
        raise ValueError("HTTP screenshot requires explicit insecure LAN mode")
    return parsed


def screenshot_bytes(uri):
    """A killable worker bounds DNS, TCP, TLS, headers and body together."""
    validate_tls_policy()
    validate_screenshot_url(uri)
    options = {"uri": uri, "host": HOST, "pin": TLS_FINGERPRINT, "insecure": ALLOW_INSECURE_TLS}
    try:
        result = subprocess.run(
            [sys.executable, str(pathlib.Path(__file__).resolve()), "--capture-worker"],
            input=json.dumps(options).encode(), capture_output=True, timeout=8, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        # run() kills and reaps the worker, including any stalled resolver/TLS operation.
        raise TimeoutError("screenshot total deadline") from exc
    if result.returncode or len(result.stdout) > MAX_SCREENSHOT_BYTES:
        raise ValueError("screenshot worker failed or exceeded size limit")
    return result.stdout


def capture_worker():
    global HOST, TLS_FINGERPRINT, ALLOW_INSECURE_TLS
    try:
        options = json.load(sys.stdin)
        HOST, TLS_FINGERPRINT = options["host"], options["pin"]
        ALLOW_INSECURE_TLS = options["insecure"]
        sys.stdout.buffer.write(_download_screenshot(options["uri"]))
        return 0
    except Exception:
        return 2  # No endpoint URLs, certificates, private content or exception details on stderr.


def _download_screenshot(uri):
    validate_tls_policy()
    parsed = validate_screenshot_url(uri)
    https = parsed.scheme == "https"
    factory = http.client.HTTPSConnection if https else http.client.HTTPConnection
    kwargs = {"context": ctx} if https else {}
    connection = factory(parsed.hostname, parsed.port, timeout=8, **kwargs)
    deadline = time.monotonic() + 8
    timer = None
    try:
        connection.connect()
        transport_socket = getattr(connection, "sock", None)

        def abort_download():
            if transport_socket is not None:
                try:
                    transport_socket.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("screenshot total deadline")
        # HTTP header parsing also performs multiple reads: interrupt the actual socket at deadline.
        timer = threading.Timer(remaining, abort_download)
        timer.daemon = True
        timer.start()
        if https and TLS_FINGERPRINT:
            verify_certificate(connection.sock.getpeercert(binary_form=True))
        connection.request("GET", urllib.parse.urlunsplit(("", "", parsed.path or "/", parsed.query, "")))
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError("screenshot HTTP status or redirect rejected")
        length = response.getheader("Content-Length")
        if length and int(length) > MAX_SCREENSHOT_BYTES:
            raise ValueError("screenshot too large")
        content = bytearray()
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("screenshot total deadline")
            if response.isclosed():
                return bytes(content)
            if transport_socket is not None:
                transport_socket.settimeout(remaining)
            chunk = response.read1(min(65536, MAX_SCREENSHOT_BYTES + 1 - len(content)))
            if time.monotonic() >= deadline:
                raise TimeoutError("screenshot total deadline")
            if not chunk:
                return bytes(content)
            content.extend(chunk)
            if len(content) > MAX_SCREENSHOT_BYTES:
                raise ValueError("screenshot too large")
    finally:
        if timer is not None:
            timer.cancel()
        connection.close()


def popup_match(image):
    image = image.convert("RGB").resize((960, 540))
    # Median patches reject isolated matching pixels; this remains a firmware-specific heuristic.
    for (x, y), color in POPUP.items():
        median = ImageStat.Stat(image.crop((x - 2, y - 2, x + 3, y + 3))).median
        if max(abs(a - b) for a, b in zip(median, color)) > 15:
            return False
    return True


def popup_state(ws):
    try:
        uri = json.loads(call(ws, "ssap://tv/executeOneShot"))["payload"]["imageUri"]
        with Image.open(io.BytesIO(screenshot_bytes(uri))) as image:
            if image.width * image.height > 8_500_000:
                raise ValueError("screenshot dimensions too large")
            return "YES_FOCUSED" if popup_match(image) else "ABSENT"
    except SessionError:
        raise
    except Exception:
        return "UNKNOWN"


def press(ws, key):
    with pointer(ws) as sp:
        if allowed_output(ws):
            send_button(sp, key)
            time.sleep(0.5)


def close(ws):
    try:
        ws.close()
    except Exception:
        pass


def sound_output(ws):
    output = json.loads(call(ws, "ssap://audio/getStatus"))["payload"]["volumeStatus"]["soundOutput"]
    if not isinstance(output, str) or not re.fullmatch(r"[a-zA-Z0-9_]{1,64}", output):
        raise SessionError("invalid_output_payload")
    return output


class RouteResult(NamedTuple):
    evidence: str
    reason: str
    last_output: str | None = None
    link_confirmed: bool = False
    audio_verified: bool = False

    @property
    def route_stable(self):
        return self.evidence == "BT_ROUTE_STABLE"


def observe_route(ws):
    """Three exact-route readings spanning at least ten seconds. Identity is not proved."""
    out = None
    for sample in range(3):
        if sample:
            time.sleep(STABILITY_SECONDS / 2)
        try:
            out = sound_output(ws)
        except Exception:
            return RouteResult("UNKNOWN", "status_timeout")
        if out != TARGET:
            reason = "output_rolled_back" if out == FALLBACK else "other_or_unknown_output"
            return RouteResult("FAILED" if out == FALLBACK else "UNKNOWN", reason, out)
    return RouteResult("BT_ROUTE_STABLE", "identity_and_audio_unverified", out)


def connect_round(ws, methods, probe=None):
    result = RouteResult("UNKNOWN", "no_attempt")
    for i, how in enumerate(methods, 1):
        if PAUSE_FILE.exists():
            return RouteResult("UNKNOWN", "paused")
        try:
            out = sound_output(ws)
        except Exception:
            return RouteResult("UNKNOWN", "status_timeout")
        if not actionable(out):
            return RouteResult("UNKNOWN", "other_or_unknown_output", out)
        if out != TARGET:
            try:
                if how == "root":
                    root_connect(probe, ws)
                elif how == "luna":
                    luna_connect(ws)
                else:
                    menu_connect(ws)
            except Exception as e:
                # A failed session must not be reused for further mutations.
                result = RouteResult("UNKNOWN", "command_failed")
                log_attempt(i, how, result, f" detail={e.__class__.__name__}")
                return result
        time.sleep(2)
        result = observe_route(ws)
        log_attempt(i, how, result)
        if result.route_stable or result.reason in ("other_or_unknown_output", "status_timeout"):
            return result
        time.sleep(ROLLBACK_PAUSE if result.reason == "output_rolled_back" else 5)
    return result


def read_key():
    if os.name != "nt" and CK_FILE.stat().st_mode & 0o077:
        raise ValueError("client-key.txt must have permissions 0600")
    key = CK_FILE.read_text().strip()
    if not key:
        raise ValueError("client-key.txt is empty")
    return key


def set_paused(paused):
    if paused:
        PAUSE_FILE.parent.mkdir(parents=True, exist_ok=True)
        PAUSE_FILE.touch(mode=0o600, exist_ok=True)
    else:
        PAUSE_FILE.unlink(missing_ok=True)


# Read back by last_attempt() and by the lg-cinebeam-sonos-campaign repository.
ATTEMPT_LINE = re.compile(r"attempt=(\d+) method=([a-z]+) evidence=([A-Z_]+) reason=([a-z_]+)")


def log_attempt(attempt, method, result, suffix=""):
    log(f"attempt={attempt} method={method} evidence={result.evidence} reason={result.reason}{suffix}")


def last_attempt():
    try:
        # Bounded input even if an older unrotated log exists.
        with LOG_FILE.open("rb") as stream:
            stream.seek(max(0, LOG_FILE.stat().st_size - 65536))
            lines = stream.read(65536).decode("utf-8", errors="replace").splitlines()
        for line in reversed(lines):
            match = ATTEMPT_LINE.search(line)
            if match:
                return dict(zip(("attempt", "method", "evidence", "reason"), match.groups()))
    except OSError:
        pass
    return None


def configured_root_probe():
    """The root transport built from the settings, not probed yet."""
    return RootProbe(HOST, ROOT_SSH_KEY, ROOT_KNOWN_HOSTS)


def root_probe():
    """The root transport selected by ROOT_MODE (not probed yet), or None in ssap mode."""
    return None if ROOT_MODE == "ssap" else configured_root_probe()


def ready_root_probe():
    """The configured root transport, probed: RootError("root_unavailable", detail) when it is down.
    Used by the Q1 battery whatever ROOT_MODE says, since the battery only reads."""
    probe = configured_root_probe()
    if not probe.probe():
        raise RootError("root_unavailable", probe.reason_detail)
    return probe


def root_diagnose():
    """Tri-etat root : ssh (probe bornee), luna, lien. Strictement lecteur et independant
    du SSAP — consulte meme si le WS est tombe, precisement le cas ou le root sert."""
    probe = root_probe()
    if probe is None:
        return {"mode": "ssap", "available": False}
    info = {"mode": ROOT_MODE, "available": probe.probe(),
            "ssh": probe.reason_detail or probe.reason}
    if info["available"]:
        try:
            info["link"] = probe.link_report()
            info["luna"] = "ok"
        except RootError as exc:
            info["luna"] = exc.reason
        try:
            info["uptime"] = probe.uptime()
        except RootError as exc:
            info["uptime_error"] = exc.reason
    return info


def diagnose():
    result = {"reachable": reachable(), "paired": False, "paused": PAUSE_FILE.exists(),
              "evidence": "UNKNOWN", "identity": "unverified", "audio": "unverified",
              "last_attempt": last_attempt(), "watcher": load_state(),
              "root": root_diagnose()}
    if not result["reachable"]:
        return result
    ws = None
    try:
        key = read_key()
        ws = open_ws()
        register(ws, key)
        result["paired"] = True
        output = sound_output(ws)
        result["output"] = output
        result["evidence"] = "BT_ROUTE_SELECTED" if output == TARGET else "UNKNOWN"
    except Exception as exc:
        result["reason"] = exc.__class__.__name__
    finally:
        close(ws)
    return result


def log_root(probe, when=""):
    if probe.available:
        log(f"root actif{when} (uptime {probe.last_uptime:.0f} s) — lien A2DP lisible")
    else:
        log(f"root indisponible ({probe.reason_detail}) — lectures SSAP seules, re-evaluation au prochain allumage")


def power_on_warmup(probe):
    """Seconds to wait after a power-on. With root, /proc/uptime tells a reboot (warmup kept) from a
    network outage (uptime continues: same boot, warmup skipped)."""
    previous = current = None
    if probe is not None:
        previous = probe.last_uptime  # reference d'avant la coupure, avant toute re-probe
        if probe.available or probe.probe():
            try:
                current = probe.uptime()
            except RootError as exc:
                probe.lost(exc)
                log(f"root perdu ({exc}) — re-evaluation au prochain allumage")
        else:
            log_root(probe)
    if current is None:
        log(f"projecteur detecte — warmup {WARMUP} s...")
        return WARMUP
    if previous is not None and current >= previous:
        log(f"uptime continu ({current:.0f} s) — coupure reseau sans reboot, warmup saute")
        return 0.0
    log(f"projecteur detecte — warmup {WARMUP} s (uptime {current:.0f} s)")
    return WARMUP


class LinkCadence:
    """When the root transport reads the A2DP link next: hot (LINK_POLL_HOT) during LINK_HOT_WINDOW
    after any route or link transition, calm (LINK_POLL_CALM) when stable; never one SSH per loop turn."""

    def __init__(self):
        self.next_read = 0.0
        self.hot_until = 0.0
        self.route = None

    def transition(self, now):
        self.hot_until = now + LINK_HOT_WINDOW

    def restored(self, now):
        """The session is back: read the link now, then in the hot regime."""
        self.transition(now)
        self.next_read = now

    def route_read(self, kind, now):
        if kind != self.route:
            self.route = kind
            self.transition(now)

    def take(self, now, delay=None):
        """True when a read is due now; then schedules the next one after `delay`, or hot/calm."""
        if now < self.next_read:
            return False
        if delay is None:
            delay = LINK_POLL_HOT if now < self.hot_until else LINK_POLL_CALM
        self.next_read = now + delay
        return True


def main():
    """The service loop; cli() has validated the configuration."""
    log(f"=== watcher demarre (cible {TARGET} sur {HOST}) ===")
    if not CK_FILE.exists():
        log(f"FATAL: {CK_FILE} absent — lancer tools/pair.py")
        sys.exit(1)
    try:
        ck = read_key()
    except (OSError, ValueError) as exc:
        log(f"FATAL: key_invalid ({exc.__class__.__name__})")
        sys.exit(2)

    probe = root_probe()
    if probe is not None:
        # Detection bornee (2 s) ; jamais d'exit : le projecteur coupe son Wi-Fi en veille, un
        # demarrage sans SSH est normal.
        probe.probe()
        log_root(probe)

    tracker = PowerTracker()
    recovery = Recovery()
    cadence = LinkCadence()
    saved = None

    def publish():  # state.json for --diagnose, rewritten only when the snapshot changes
        nonlocal saved
        state = recovery.snapshot(time.monotonic())
        if probe is not None:
            state["transport"] = "root" if probe.available else "ssap"
        if state != saved:
            save_state(state)
            saved = state

    def root_up():
        return probe is not None and probe.available

    while True:
        publish()
        event = tracker.update(reachable())
        if event == "off":
            log("projecteur eteint — surveillance du reseau...")
            recovery.power_off()
        elif event == "on":
            warm = power_on_warmup(probe)
            recovery.power_on()
            publish()
            time.sleep(warm)
            if probe is not None and not probe.available and warm and probe.probe():
                log_root(probe, " apres warmup")  # sshd est parfois lent au boot du projecteur
        if PAUSE_FILE.exists():
            time.sleep(POLL)
            continue
        if not tracker.online:
            time.sleep(SCAN)
            continue
        if tracker.misses:  # sonde ratee mais pas encore "eteint" : coupure breve, on ne touche a rien
            recovery.probe_missed()
            time.sleep(BLIP_POLL)
            continue
        if recovery.waiting(time.monotonic()):
            time.sleep(POLL)
            continue

        ws = None
        try:
            ws = open_ws()
            register(ws, ck)
        except Exception as e:
            close(ws)
            if recovery.session_failed():
                log(f"WS indisponible ({e.__class__.__name__}) — nouvelles tentatives toutes les {SCAN}s")
            if root_up() and cadence.take(time.monotonic(), LINK_POLL):
                # Le root garde la visibilite pendant une panne SSAP : lecture seule, aucune
                # action possible sans session (popup, route, ecriture restent SSAP).
                try:
                    state = probe.link_status()
                    recovery.link_seen(state)
                    log(f"WS tombe — lien A2DP (root): {state}")
                except RootError as exc:
                    probe.lost(exc)
                    log(f"WS tombe — lien A2DP illisible ({exc})")
            time.sleep(SCAN)
            continue
        if recovery.session_restored():
            log("WS retabli")
            cadence.restored(time.monotonic())

        try:
            out = sound_output(ws)
        except Exception:
            log("lecture etat impossible — reessai plus tard")
            close(ws)
            time.sleep(SCAN)
            continue

        route_kind = classify_output(out)
        cadence.route_read(route_kind, time.monotonic())
        if recovery.on_reading(out):
            result = connect_round(ws, recovery.methods(root_up()), probe)
            recovery.on_round(result, time.monotonic())
        elif (root_up() and recovery.phase is Phase.WATCH and route_kind == "TARGET"
              and cadence.take(time.monotonic())):
            try:
                state = probe.link_status()
            except RootError as exc:
                probe.lost(exc)
                log(f"lecture lien root impossible ({exc}) — re-evaluation au prochain allumage")
            else:
                update = recovery.on_link(state)
                if update.capture:
                    spawn_q1_capture(state)
                if update.changed:
                    cadence.transition(time.monotonic())
        close(ws)
        time.sleep(POLL)


def q1_capture(path):
    """--q1-capture: the read-only Q1 battery filed as JSON evidence, the snoop trace next to it."""
    path = pathlib.Path(path)
    probe = ready_root_probe()
    path.write_text(json.dumps(q1_report(probe, SONOS_BT), indent=1, sort_keys=True), encoding="utf-8")
    probe.fetch_snoop(path.parent)


def reconnect_now():
    """--reconnect-now: one connect round (root first when available); exit 0 only on a stable route."""
    if PAUSE_FILE.exists():
        raise ValueError("resume before reconnect-now")
    probe = root_probe()
    root_ok = probe is not None and probe.probe()
    ws = None
    try:
        ws = open_ws()
        register(ws, read_key())
        result = connect_round(ws, methods_for(0, True, root_ok), probe)
        print(json.dumps(result._asdict()))
        return 0 if result.route_stable else 1
    finally:
        close(ws)


def cli():
    parser = argparse.ArgumentParser(description="Local Sonos recovery; diagnostics never mutate audio")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--diagnose", action="store_true")
    group.add_argument("--pause", action="store_true")
    group.add_argument("--resume", action="store_true")
    group.add_argument("--reconnect-now", action="store_true")
    group.add_argument("--q1-capture", metavar="PATH",
                       help="run the read-only Q1 battery and write JSON evidence to PATH")
    args = parser.parse_args()
    if args.pause or args.resume:
        set_paused(args.pause)
        return 0
    try:
        validate_config()
        if args.diagnose:
            print(json.dumps(diagnose(), sort_keys=True))
            return 0
        if args.q1_capture:
            q1_capture(args.q1_capture)
            return 0
        if args.reconnect_now:
            return reconnect_now()
        main()
        return 0
    except (OSError, ValueError, SessionError, RootError) as exc:
        print(f"Configuration, key, session or root transport invalid ({exc.__class__.__name__}); "
              "use --help and the operations guide.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(capture_worker() if sys.argv[1:] == ["--capture-worker"] else cli())
