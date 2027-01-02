"""Node-local IPTV server failover.

Providers often accept a stream only from some servers depending on where the
request comes from (e.g. data-centre IPs get HTTP 511 on one server and 200 on
another). The synced provider settings therefore stay untouched; every node
tries the active server, the saved server URLs and the legacy ``jellyfin_url``
in turn and remembers the last working server locally (never synced).
"""
import json
import logging
import os
import threading

from e2proxy.paths import DATA_DIR

log = logging.getLogger("e2proxy")

# Account-wide throttling: another server of the same account would only add load.
NO_FAILOVER_STATUS = frozenset({429})

_lock = threading.Lock()
_state = {"loaded": False, "servers": {}}


def _path():
    return os.path.join(DATA_DIR, "iptv_servers.json")


def _load():
    if _state["loaded"]:
        return
    _state["loaded"] = True
    try:
        with open(_path(), encoding="utf-8") as file:
            data = json.load(file)
    except FileNotFoundError:
        return
    except (OSError, ValueError, UnicodeError):
        log.warning("IPTV server state unreadable, starting empty", extra={"component": "iptv"})
        return
    if isinstance(data, dict):
        _state["servers"] = {str(k): v for k, v in data.items()
                             if isinstance(v, str) and len(v) <= 256}


def candidates(provider):
    """Ordered, de-duplicated server base URLs for one provider."""
    configured = [provider.get("url", "")]
    configured += provider.get("urls") or []
    configured.append(provider.get("jellyfin_url", ""))
    servers = [str(url).strip().rstrip("/") for url in configured if isinstance(url, str) and url.strip()]
    with _lock:
        _load()
        remembered = _state["servers"].get(provider.get("id", ""))
    if remembered in servers:
        servers.insert(0, remembered)
    return list(dict.fromkeys(servers))


def remember(provider_id, url):
    """Persist the last working server of this node (only written on change)."""
    with _lock:
        _load()
        if _state["servers"].get(provider_id) == url:
            return
        _state["servers"][provider_id] = url
        data = dict(_state["servers"])
    log.info("IPTV provider %s: switched to server %s", provider_id,
             url.split("://", 1)[-1].split("/", 1)[0], extra={"component": "iptv"})
    path = _path()
    tmp = path + ".tmp"
    try:
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w",
                  encoding="utf-8") as file:
            json.dump(data, file)
        os.replace(tmp, path)
    except OSError:
        log.warning("IPTV server state could not be saved", extra={"component": "iptv"})


def open_with_failover(provider, path, opener, remember_success=True):
    """Call ``opener(base_url + path)`` per server until one works.

    ``opener`` raises an exception with an optional ``status`` attribute on
    failure; the last error is re-raised once every server was tried. Metadata
    requests pass ``remember_success=False``: a server answering the API may
    still refuse streams, so they must not replace the remembered server.
    """
    last, refused = None, False
    for base in candidates(provider):
        try:
            result = opener(base + path)
        except Exception as error:  # noqa: BLE001 - re-raised below
            last = error
            status = getattr(error, "status", None)
            refused = refused or bool(status and 400 <= status < 500 and status not in (416, 429))
            log.info("IPTV provider %s: server %s failed (%s)", provider.get("id", "?"),
                     base.split("://", 1)[-1].split("/", 1)[0], status or type(error).__name__,
                     extra={"component": "iptv"})
            if status in NO_FAILOVER_STATUS:
                break
            continue
        if remember_success:
            remember(provider.get("id", ""), base)
        return result
    if last is None:
        raise ValueError("IPTV provider has no server URL")
    last.refused = refused  # a server refused, even if the last one merely timed out
    raise last
