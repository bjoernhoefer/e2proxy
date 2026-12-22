"""Configuration store (config.json) and typed accessors."""
import copy
import ipaddress
import json
import os
import tempfile
import threading

from e2proxy.paths import CONFIG_DEFAULT, CONFIG_FILE
from e2proxy.logs import log

# ── Config Management ─────────────────────────────────────

config_lock = threading.Lock()
_config = {}

def migrate_receiver_roles(cfg):
    """Seit v5.2 gibt es nur die Rollen ``stream`` und ``record``. Das alte
    Flag ``default`` übernimmt beide Rollen, sofern sie noch frei sind, und
    wird dann entfernt. Rückgabe: True, wenn sich etwas geändert hat."""
    rxs = cfg.get("receivers") or []
    legacy = [r for r in rxs if "default" in r]
    if not legacy:
        return False
    old = next((r for r in legacy if r["default"]), None)
    if old:
        for role in ("stream", "record"):
            if not any(r.get(role) for r in rxs):
                old[role] = True
    for r in legacy:
        del r["default"]
    return True


def migrate_jellyfin_profile(cfg):
    """Ensure the raw-TS Jellyfin profile exists on upgraded installations."""
    # Token of the folder playlists removed in v8.0 (Xtream gateway replaces them).
    changed = cfg.pop("jellyfin_token", None) is not None
    transcode = cfg.get("transcode_profiles")
    if not isinstance(transcode, dict):
        transcode = {}
        cfg["transcode_profiles"] = transcode
        changed = True
    raw_name = "pass"
    if "pass" not in transcode:
        transcode["pass"] = {
            "label": "Passthrough",
            "codec": "pass",
            "container": "mpegts",
        }
        changed = True
    elif not isinstance(transcode["pass"], dict) or transcode["pass"].get("codec") != "pass":
        raw_name = "jellyfin-raw"
        raw_profile = {
            "label": "Passthrough",
            "codec": "pass",
            "container": "mpegts",
        }
        if transcode.get(raw_name) != raw_profile:
            transcode[raw_name] = raw_profile
            changed = True
    profiles = cfg.get("device_profiles")
    if not isinstance(profiles, dict):
        profiles = {}
        cfg["device_profiles"] = profiles
        changed = True
    jellyfin = profiles.get("jellyfin")
    if not isinstance(jellyfin, dict):
        jellyfin = {
            "label": "Jellyfin",
            "receiver": "auto",
            "description": "Raw transport stream with shared upstream connections",
        }
        profiles["jellyfin"] = jellyfin
    wanted = {
        "transcode_profile": raw_name,
        "chunked_http": False,
        "shared_stream": True,
    }
    if any(jellyfin.get(key) != value for key, value in wanted.items()):
        jellyfin.update(wanted)
        changed = True
    return changed

def load_config():
    global _config
    try:
        if os.path.exists(CONFIG_FILE):
            with open(CONFIG_FILE, 'r') as f:
                _config = json.load(f)
                log.info(f"Config loaded: {CONFIG_FILE}")
            migrated_roles = migrate_receiver_roles(_config)
            migrated_jellyfin = migrate_jellyfin_profile(_config)
            if migrated_roles:
                log.info("Config: Receiver-Flag 'default' → Rollen Stream/Record migriert")
            if migrated_jellyfin:
                log.info("Config: Jellyfin-Passthrough-Profil hinzugefügt")
            if migrated_roles or migrated_jellyfin:
                save_config()
            return
    except Exception as e:
        log.warning(f"Config laden fehlgeschlagen: {e}")
    # Default laden
    try:
        with open(CONFIG_DEFAULT, 'r') as f:
            _config = json.load(f)
        log.info("Default config loaded")
        save_config()
    except Exception as e:
        log.error(f"Default-Config laden fehlgeschlagen: {e}")
        _config = {"receivers": [], "transcode_profiles": {}, "device_profiles": {}}
    if migrate_jellyfin_profile(_config):
        save_config()

def save_config():
    directory = os.path.dirname(CONFIG_FILE)
    tmp = None
    try:
        os.makedirs(directory, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".config-", dir=directory)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(_config, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, CONFIG_FILE)
        tmp = None
        return True
    except Exception as e:
        log.error(f"Config speichern fehlgeschlagen: {e}")
        return False
    finally:
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)

def get_config():
    with config_lock:
        return copy.deepcopy(_config)

def update_config(new_config):
    global _config
    migrate_receiver_roles(new_config)
    migrate_jellyfin_profile(new_config)
    previous = _config
    with config_lock:
        _config = new_config
        if save_config():
            return True
        _config = previous
        return False

def get_receivers():
    return get_config().get("receivers", [])

def get_receiver_by_id(rid):
    for r in get_receivers():
        if r["id"] == rid:
            return r
    return None

def is_receiver_locked(r):
    """True, wenn der Tuner für Live-Streams gesperrt ist (nur Aufnahme-Reserve)."""
    return bool(r.get("locked", False))

def is_receiver_usable(r, purpose=None):
    """Receiver darf vom e2proxy verwendet werden.

    Deaktivierte Receiver nie. Gesperrte Receiver streamen nicht live, stehen
    aber für Aufnahmen (``purpose="record"``) als letzte Reserve bereit.
    """
    if not r.get("enabled", True):
        return False
    return purpose == "record" or not is_receiver_locked(r)

# Built-in browser profile of the WebUI player: H.264 is copied, audio becomes AAC
# and fragmented MP4 lets browsers start at the next keyframe without re-encoding.
WEB_DIRECT_PROFILE = "web-direct"
BUILTIN_TRANSCODE_PROFILES = {
    WEB_DIRECT_PROFILE: {"label": "Web direct (fMP4, video copy)", "codec": "fmp4",
                         "container": "mp4", "abitrate": "128k"},
}


def get_transcode_profile(name):
    profile = get_config().get("transcode_profiles", {}).get(name)
    return profile or BUILTIN_TRANSCODE_PROFILES.get(name)

def get_device_profile(name):
    return get_config().get("device_profiles", {}).get(name)

_request_host = threading.local()


def get_configured_proxy_host():
    return get_config().get("proxy_host", "127.0.0.1")


def get_proxy_host():
    """Address clients should use: the private IP of the current request, else proxy_host."""
    return getattr(_request_host, "value", None) or get_configured_proxy_host()


def request_host_from_header(host_header, forwarded=False):
    """Return the host of a ``Host`` header if it is a private IP on the proxy port."""
    if forwarded or not host_header or len(host_header) > 64:
        return None
    host, sep, port = host_header.strip().rpartition(":")
    if not sep or not port.isdigit() or int(port) != get_proxy_port():
        return None
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return None
    if not address.is_private or address.is_loopback or address.is_link_local or address.is_unspecified:
        return None
    return f"[{address}]" if address.version == 6 else str(address)


def set_request_host(host):
    """Bind (or with None clear) the request host for the current handler thread."""
    _request_host.value = host

def get_proxy_port():
    return int(get_config().get("proxy_port", 8888))

def get_zap_wait():
    return float(get_config().get("zap_wait_sec", 2.0))

def get_default_profile():
    return get_config().get("default_device_profile", "Web-SD")


def get_owif_config():
    """Konfiguration der OpenWebif-Emulation ('virtuelle Enigma2-Box').

    e2proxy imitiert auf einem eigenen Port eine Enigma2-Box, sodass Enigma2-
    Clients (z.B. Dream Player, Kodi) glauben, mit einer echten Box zu reden.
    Metadaten/EPG werden per Reverse-Proxy vom Receiver geliefert (authentisch),
    Streaming wird orchestriert (freier Tuner) und standardmäßig als rohes TS
    durchgereicht. Plex bleibt davon unberührt (eigener HDHomeRun-Pfad).

    ua_overrides: Liste von {"match": <substring>, "profile": <transcode-profil>}
    — case-insensitive User-Agent-Match wählt ein abweichendes Profil (falls ein
    Player kein rohes TS kann).
    """
    c = get_config().get("openwebif_emulation", {}) or {}
    overrides = []
    for ov in c.get("ua_overrides", []) or []:
        if isinstance(ov, dict) and ov.get("match") and ov.get("profile"):
            overrides.append({"match": str(ov["match"]), "profile": str(ov["profile"])})
    # Enigma2-Standardports: OpenWebif :80, Streaming :8001 — für eine 1:1-
    # Imitation. "port" (Alt-Schlüssel) wird als webif_port akzeptiert.
    webif_port = int(c.get("webif_port", c.get("port", 80)))
    stream_port = int(c.get("stream_port", 8001))
    # Aufnahmen: Dream Player erwartet die Movielist auf einem zweiten
    # OpenWebif-Web-Port (Enigma-Standard-Alt-Port 81). 0 = deaktiviert.
    recordings_port = int(c.get("recordings_port", 81))
    return {
        "enabled": bool(c.get("enabled", False)),
        "bind": c.get("bind", "0.0.0.0"),
        "webif_port": webif_port,
        "stream_port": stream_port,
        "recordings_port": recordings_port,
        "recordings_enabled": bool(c.get("recordings_enabled", True)),
        "default_profile": c.get("default_profile", "pass"),
        "metadata_receiver": c.get("metadata_receiver", "auto"),
        "ua_overrides": overrides,
    }


