"""Node identity and role of this e2proxy instance (multi-node groundwork).

An instance serves SAT (local Enigma2 receivers), IPTV (provider accounts) or both.
``node.json`` in the data directory is local to this instance and never replicated.
The peer token authenticates instances to each other; it is write-only (never
returned or logged) and may be supplied via ``E2PROXY_NODE_TOKEN`` instead.
Role changes take effect after a restart (background jobs are started once).
"""
import hmac
import ipaddress
import json
import os
import re
import socket
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from e2proxy import extensions, iptv
from e2proxy.logs import log
from e2proxy.paths import DATA_DIR

ROLES = ("sat", "iptv", "both")
MEDIA_SOURCE_CAPABILITY = "media_source_v1"
IPTV_EXIT_CAPABILITY = "iptv_exit_v1"
CATALOG_CAPABILITY = "catalog_v1"
CAPABILITIES = (MEDIA_SOURCE_CAPABILITY, IPTV_EXIT_CAPABILITY, CATALOG_CAPABILITY)
MAX_PEERS = 16
MAX_SITES = 16
MAX_NETWORKS = 32
MAX_LOCAL_PROFILES = 64
MAX_IPTV_ROUTES = 64
SYNC_MODES = ("join", "seed")
IPTV_RELAY_MODES = ("auto", "off")
IPTV_RELAY_FALLBACKS = ("local", "none")
PEER_TIMEOUT = 3
_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
_PROVIDER = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
_TOKEN = re.compile(r"^[\x21-\x7e]{32,256}$")
_lock = threading.Lock()
_cache = {"mtime": None, "data": None}


def _path():
    return os.path.join(DATA_DIR, "node.json")


def _default_id():
    slug = re.sub(r"[^a-z0-9-]+", "-", socket.gethostname().lower()).strip("-")[:32]
    return slug if _SLUG.fullmatch(slug or "") else "node"


def _defaults():
    return {"id": _default_id(), "site": "", "role": "both", "peers": [], "sites": {}, "token": "",
            "sync": False, "sync_mode": "join", "local_profiles": [],
            "iptv_relay": "auto", "iptv_relay_fallback": "local",
            "iptv_catalog": "auto",  # auto | own | peer:<id>
            "iptv_routes": {}}  # provider id -> peer id; missing = direct


def validate(data, current=None):
    """Return a normalised settings dict or raise ValueError with a short reason."""
    if not isinstance(data, dict):
        raise ValueError("Invalid settings")
    current = current or _defaults()
    result = {"token": current.get("token", "")}
    node_id = str(data.get("id", current["id"])).strip().lower()
    if not _SLUG.fullmatch(node_id):
        raise ValueError("Invalid node id (a-z, 0-9, '-', max. 32)")
    site = str(data.get("site", current["site"])).strip().lower()
    if site and not _SLUG.fullmatch(site):
        raise ValueError("Invalid site (a-z, 0-9, '-', max. 32)")
    role = data.get("role", current["role"])
    if role not in ROLES:
        raise ValueError("Invalid role")
    peers = data.get("peers", current["peers"])
    if not isinstance(peers, list) or len(peers) > MAX_PEERS:
        raise ValueError(f"At most {MAX_PEERS} peers")
    seen, clean_peers = {node_id}, []
    for peer in peers:
        if not isinstance(peer, dict):
            raise ValueError("Invalid peer")
        peer_id = str(peer.get("id", "")).strip().lower()
        if not _SLUG.fullmatch(peer_id) or peer_id in seen:
            raise ValueError(f"Invalid or duplicate peer id: {peer_id or '?'}")
        seen.add(peer_id)
        peer_site = str(peer.get("site", "")).strip().lower()
        if peer_site and not _SLUG.fullmatch(peer_site):
            raise ValueError(f"Invalid site of peer {peer_id}")
        url = str(peer.get("url", "")).strip().rstrip("/")
        parts = urllib.parse.urlsplit(url)
        if (parts.scheme not in ("http", "https") or not parts.hostname or parts.username
                or parts.password or parts.query or parts.fragment or len(url) > 256):
            raise ValueError(f"Invalid URL of peer {peer_id}")
        clean_peers.append({"id": peer_id, "site": peer_site, "url": url})
    sites = data.get("sites", current["sites"])
    if not isinstance(sites, dict) or len(sites) > MAX_SITES:
        raise ValueError(f"At most {MAX_SITES} sites")
    clean_sites = {}
    for name, networks in sites.items():
        name = str(name).strip().lower()
        if not _SLUG.fullmatch(name):
            raise ValueError(f"Invalid site name: {name or '?'}")
        if isinstance(networks, str):
            networks = networks.replace(",", " ").split()
        if not isinstance(networks, list) or len(networks) > MAX_NETWORKS:
            raise ValueError(f"At most {MAX_NETWORKS} networks per site")
        try:
            clean_sites[name] = [str(ipaddress.ip_network(str(net).strip(), strict=False))
                                 for net in networks]
        except ValueError:
            raise ValueError(f"Invalid network in site {name}") from None
    sync = data.get("sync", current.get("sync", False))
    if not isinstance(sync, bool):
        raise ValueError("Invalid sync flag")
    sync_mode = data.get("sync_mode", current.get("sync_mode", "join"))
    if sync_mode not in SYNC_MODES:
        raise ValueError("Invalid sync mode")
    iptv_relay = data.get("iptv_relay", current.get("iptv_relay", "auto"))
    if iptv_relay not in IPTV_RELAY_MODES:
        raise ValueError("Invalid IPTV relay mode")
    iptv_fallback = data.get("iptv_relay_fallback", current.get("iptv_relay_fallback", "local"))
    if iptv_fallback not in IPTV_RELAY_FALLBACKS:
        raise ValueError("Invalid IPTV relay fallback")
    catalog = data.get("iptv_catalog", current.get("iptv_catalog", "auto"))
    if catalog not in ("auto", "own") and not (
            isinstance(catalog, str) and catalog.startswith("peer:") and _SLUG.fullmatch(catalog[5:])):
        raise ValueError("Invalid catalogue node")
    routes = data.get("iptv_routes", current.get("iptv_routes", {}))
    if not isinstance(routes, dict) or len(routes) > MAX_IPTV_ROUTES or not all(
            isinstance(peer_id, str) and _PROVIDER.fullmatch(provider)
            and (not peer_id or _SLUG.fullmatch(peer_id)) for provider, peer_id in routes.items()):
        raise ValueError("Invalid IPTV routes")
    local_profiles = data.get("local_profiles", current.get("local_profiles", []))
    if isinstance(local_profiles, str):
        local_profiles = local_profiles.splitlines()
    if not isinstance(local_profiles, list) or len(local_profiles) > MAX_LOCAL_PROFILES:
        raise ValueError(f"At most {MAX_LOCAL_PROFILES} local profiles")
    clean_profiles = []
    for name in local_profiles:
        name = str(name).strip()
        if not name:
            continue
        if len(name) > 100 or any(ord(ch) < 32 for ch in name):
            raise ValueError("Invalid local profile name")
        if name not in clean_profiles:
            clean_profiles.append(name)
    result.update(id=node_id, site=site, role=role, peers=clean_peers, sites=clean_sites,
                  sync=sync, sync_mode=sync_mode, local_profiles=clean_profiles,
                  iptv_relay=iptv_relay, iptv_relay_fallback=iptv_fallback,
                  iptv_catalog=catalog,
                  iptv_routes={provider: peer for provider, peer in routes.items() if peer})
    return result


def _read():
    path = _path()
    try:
        stat = os.stat(path)
        mtime = (path, stat.st_mtime_ns, stat.st_size)
    except FileNotFoundError:
        return _defaults()
    if _cache["mtime"] == mtime:
        return dict(_cache["data"])
    with open(path, encoding="utf-8") as file:
        raw = json.load(file)
    data = validate(raw, {**_defaults(), "token": ""})
    token = raw.get("token", "") if isinstance(raw, dict) else ""
    data["token"] = token if isinstance(token, str) and _TOKEN.fullmatch(token) else ""
    _cache.update(mtime=mtime, data=data)
    return dict(data)


def settings():
    """Private snapshot including the token; never return it to clients."""
    try:
        with _lock:
            return _read()
    except (OSError, ValueError, UnicodeError):
        log.error("Node settings could not be read, using role 'both'")
        return _defaults()


def iptv_routes():
    """Provider routes; unlike ``settings`` this raises when ``node.json`` is unreadable."""
    with _lock:
        return _read()["iptv_routes"]


def _write(data):
    os.makedirs(DATA_DIR, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".node-", dir=DATA_DIR)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            os.fchmod(file.fileno(), 0o600)
            json.dump(data, file, ensure_ascii=True, indent=1)
            file.flush()
            os.fsync(file.fileno())
        os.replace(tmp, _path())
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    _cache.update(mtime=None, data=None)


def role():
    return settings()["role"]


def has_sat():
    return role() in ("sat", "both")


def has_iptv():
    return role() in ("iptv", "both")


def token():
    env = os.environ.get("E2PROXY_NODE_TOKEN", "")
    return env if _TOKEN.fullmatch(env) else settings()["token"]


def token_from_env():
    return bool(_TOKEN.fullmatch(os.environ.get("E2PROXY_NODE_TOKEN", "")))


def site_for_ip(address):
    """Return the configured site whose network contains ``address`` ('' if none)."""
    try:
        ip = ipaddress.ip_address(address)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
    except ValueError:
        return ""
    best, best_len = "", -1
    for name, networks in settings()["sites"].items():
        for net in networks:
            network = ipaddress.ip_network(net)
            if ip.version == network.version and ip in network and network.prefixlen > best_len:
                best, best_len = name, network.prefixlen
    return best


def authorized(headers):
    """True when the request carries this node's peer token."""
    expected = token()
    if not expected or not headers:
        return False
    value = headers.get("Authorization") or ""
    if not value.startswith("Bearer "):
        return False
    return hmac.compare_digest(value[7:].encode("utf-8", "replace"), expected.encode("utf-8"))


def identity():
    from e2proxy import central_catalog
    from e2proxy.version import INTERNAL_VERSION, VERSION
    data = settings()
    return {"id": data["id"], "site": data["site"], "role": data["role"],
            "version": VERSION, "internal_version": INTERNAL_VERSION,
            "capabilities": list(CAPABILITIES),
            "catalog_node": central_catalog.known_owner_id()}


def public(data=None):
    data = data or settings()
    return {"id": data["id"], "site": data["site"], "role": data["role"],
            "peers": data["peers"], "sites": data["sites"],
            "has_token": bool(token()), "token_from_env": token_from_env(),
            "roles": list(ROLES), "client_site": "",
            "sync": data.get("sync", False), "sync_mode": data.get("sync_mode", "join"),
            "local_profiles": data.get("local_profiles", []),
            "iptv_relay": data.get("iptv_relay", "auto"),
            "iptv_relay_fallback": data.get("iptv_relay_fallback", "local"),
            "iptv_catalog": data.get("iptv_catalog", "auto"),
            "iptv_routes": data.get("iptv_routes", {}),
            "iptv_providers": [{"id": p["id"], "name": p.get("name") or p["id"]}
                               for p in (iptv.get_providers() if data["role"] != "sat" else [])
                               if p.get("id")]}


def _check_peer(peer, secret):
    started = time.monotonic()
    result = {"id": peer["id"], "site": peer["site"], "url": peer["url"],
              "reachable": False, "authorized": False, "status": "error"}
    request = urllib.request.Request(peer["url"] + "/api/node/info", headers={
        "Authorization": "Bearer " + secret, "User-Agent": "e2proxy-node"})
    opener = urllib.request.build_opener(iptv.NoRedirect)
    try:
        with opener.open(request, timeout=PEER_TIMEOUT) as response:
            info = json.loads(response.read(64 * 1024).decode("utf-8"))
        result.update(reachable=True, authorized=True)
        if not isinstance(info, dict) or info.get("id") != peer["id"]:
            result["status"] = "id_mismatch"
            result["remote_id"] = str(info.get("id", ""))[:32] if isinstance(info, dict) else ""
        else:
            result.update(status="ok", role=info.get("role"), remote_site=info.get("site"),
                          version=info.get("version"))
            capabilities = info.get("capabilities")
            result["capabilities"] = [c for c in CAPABILITIES if c in capabilities] \
                if isinstance(capabilities, list) else []
            catalog_node = info.get("catalog_node")
            result["catalog_node"] = catalog_node if isinstance(catalog_node, str) \
                and _SLUG.fullmatch(catalog_node) else ""
    except urllib.error.HTTPError as error:
        result["reachable"] = True
        result["status"] = "unauthorized" if error.code in (401, 403) else f"http_{error.code}"
    except (OSError, ValueError) as error:
        result["status"] = "timeout" if isinstance(error, TimeoutError) or "timed out" in str(error) \
            else "unreachable"
    result["latency_ms"] = int((time.monotonic() - started) * 1000)
    return result


def check_peers():
    """Probe every peer's /api/node/info in parallel (bounded by PEER_TIMEOUT)."""
    data = settings()
    secret = token()
    if not data["peers"]:
        return []
    if not secret:
        return [{"id": p["id"], "site": p["site"], "url": p["url"], "reachable": False,
                 "authorized": False, "status": "no_token"} for p in data["peers"]]
    with ThreadPoolExecutor(max_workers=min(8, len(data["peers"]))) as pool:
        return list(pool.map(lambda peer: _check_peer(peer, secret), data["peers"]))


def _private(req):
    from e2proxy.xtream_gateway import _direct_private_client
    return _direct_private_client(req.client_ip, req.headers)


@extensions.route("GET", "/api/node/info")
def info_api(req):
    if not authorized(req.headers):
        return {"ok": False, "error": "Peer token required"}, 401
    return identity()


@extensions.route("GET", "/api/node/settings")
def settings_api(req):
    if not _private(req):
        return {"ok": False, "error": "Private client required"}, 403
    payload = public()
    payload["client_site"] = site_for_ip(req.client_ip)
    return {"ok": True, "settings": payload}


@extensions.route("POST", "/api/node/settings")
def save_settings_api(req):
    if not _private(req):
        return {"ok": False, "error": "Private client required"}, 403
    data = req.data if isinstance(req.data, dict) else {}
    with _lock:
        try:
            current = _read()
        except (OSError, ValueError, UnicodeError):
            current = _defaults()
        try:
            new = validate(data, current)
        except ValueError as error:
            return {"ok": False, "error": str(error)}, 400
        missing = set(new["iptv_routes"].values()) - {peer["id"] for peer in new["peers"]}
        if missing and "iptv_routes" in data:
            return {"ok": False, "error": "IPTV route uses an unknown peer: "
                                          + ", ".join(sorted(missing))}, 400
        if ("iptv_catalog" in data and new["iptv_catalog"].startswith("peer:")
                and new["iptv_catalog"][5:] not in {peer["id"] for peer in new["peers"]}):
            return {"ok": False, "error": "The catalogue node is not a configured peer"}, 400
        if data.get("clear_token"):
            new["token"] = ""
        elif data.get("token"):
            if not isinstance(data["token"], str) or not _TOKEN.fullmatch(data["token"]):
                return {"ok": False, "error": "Token must be 32–256 printable characters"}, 400
            new["token"] = data["token"]
        restart = new["role"] != current["role"]
        try:
            _write(new)
        except OSError:
            log.error("Node settings could not be saved")
            return {"ok": False, "error": "Could not save node settings"}, 500
    log.info("Node settings saved: id=%s site=%s role=%s peers=%d", new["id"], new["site"] or "-",
             new["role"], len(new["peers"]), extra={"component": "node"})
    from e2proxy import central_catalog, sync
    sync.ensure_running()
    central_catalog.schedule()
    return {"ok": True, "settings": public(new), "restart_required": restart}


@extensions.route("GET", "/api/node/peers")
def peers_api(req):
    if not _private(req):
        return {"ok": False, "error": "Private client required"}, 403
    return {"ok": True, "self": identity(), "peers": check_peers()}
