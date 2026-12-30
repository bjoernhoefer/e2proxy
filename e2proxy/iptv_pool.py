"""Per-account IPTV provider connection pool and connection metrics.

Every provider connection of this node (live passthrough hubs, IPTV
transcodes, VOD playback and size probes) holds one lease. A provider with
``max_connections`` set in its configuration admits at most that many leases;
without the field only metrics are kept (pre-9.8 behaviour). Viewers of the
same live channel share one hub and therefore one lease. There is no
pre-emption across channels; only a newer reader of the *same* VOD file may
end the older one (seek). Counters live in memory and restart with the process.
"""
import itertools
import json
import threading
import time
import urllib.parse
import urllib.request

from e2proxy import extensions, iptv
from e2proxy.logs import log

ACCOUNT_TTL = 300
ACCOUNT_TIMEOUT = 8

_cond = threading.Condition()
_leases = {}
_ids = itertools.count(1)
_counters = {}
_accounts = {}
_account_refresh = set()


class LimitReached(Exception):
    """The provider account has no free connection on this node."""

    status = 503

    def __init__(self, provider_id, limit):
        super().__init__(f"IPTV account connection limit reached ({limit}/{limit})")
        self.provider_id = provider_id
        self.limit = limit


def limit_of(provider):
    value = (provider or {}).get("max_connections")
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= iptv.MAX_ACCOUNT_CONNECTIONS:
        return None
    return value


class Lease:
    __slots__ = ("id", "provider_id", "account", "key", "kind", "item", "name", "started",
                 "cancel", "stop", "via", "consumers", "_consumer_ids")

    def __init__(self, provider_id, key, kind, item, name, cancel, account=""):
        self.id = next(_ids)
        self.provider_id, self.key, self.kind = provider_id, key, kind
        self.item, self.name, self.cancel = item, name, cancel
        self.account = account  # user name: a renewal has its own connection limit
        self.stop = cancel  # WebUI "stop"; live leases replace it with their hub
        self.via = ""  # exit site when the connection is routed (see iptv_route)
        self.started = time.time()
        self.consumers = {}
        self._consumer_ids = itertools.count(1)

    def attach(self, consumer):
        """Register one client of this connection; returns a handle for ``detach``."""
        with _cond:
            handle = next(self._consumer_ids)
            self.consumers[handle] = dict(consumer, since=time.time())
        return handle

    def detach(self, handle):
        with _cond:
            self.consumers.pop(handle, None)

    def release(self):
        with _cond:
            if _leases.pop(self.id, None) is not None:
                _cond.notify_all()


def _count(provider_id, name):
    bucket = _counters.setdefault(provider_id, {})
    bucket[name] = bucket.get(name, 0) + 1


def count(provider_id, name):
    with _cond:
        _count(provider_id, name)


def acquire(provider, key, kind, item="", name="", consumer=None, wait=3.0, cancel=None):
    """Take a connection lease or raise ``LimitReached`` after ``wait`` seconds."""
    provider_id, account = provider["id"], provider.get("username", "")
    deadline = time.monotonic() + wait
    with _cond:
        while True:
            limit = limit_of(provider)
            active = [lease for lease in _leases.values() if lease.provider_id == provider_id
                      and lease.account == account]
            if limit is None or len(active) < limit:
                break
            for lease in active:
                if lease.key == key and lease.cancel is not None:
                    lease.cancel()
                    lease.cancel = None
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _count(provider_id, "rejected_limit")
                log.info("IPTV account %s full (%d/%d): refused %s %s", provider_id, len(active),
                         limit, kind, name or item, extra={"component": "iptv"})
                raise LimitReached(provider_id, limit)
            _cond.wait(remaining)
        lease = Lease(provider_id, key, kind, item, name, cancel, account)
        _leases[lease.id] = lease
        _count(provider_id, "opened")
        if consumer:
            lease.consumers[next(lease._consumer_ids)] = dict(consumer, since=time.time())
    return lease


class LeasedResponse:
    """Provider response that returns its lease when closed."""

    def __init__(self, response, lease):
        self._response, self.lease = response, lease
        self.headers = response.headers
        self.status = getattr(response, "status", 200)
        lease.via = getattr(response, "peer_id", "")

    def read(self, size=-1):
        return self._response.read(size)

    def read1(self, size=-1):
        return self._response.read1(size)

    def close(self):
        try:
            self._response.close()
        finally:
            self.lease.release()


def active_count(provider_id=None):
    with _cond:
        return sum(1 for lease in _leases.values()
                   if provider_id is None or lease.provider_id == provider_id)


def consumer_from(handler, app=""):
    """Bounded description of the client behind a request (relay-aware)."""
    from e2proxy import peer_relay

    headers = getattr(handler, "headers", None) or {}
    via = (headers.get(peer_relay.RELAY_HEADER) or "")[:32]
    client = (getattr(handler, "client_address", None) or ("",))[0]
    forwarded = (headers.get(peer_relay.CLIENT_HEADER) or "")[:64] if via else ""
    agent = (headers.get("User-Agent") or "")[:80]
    return {"node": via, "client": forwarded or client, "peer": client if via else "",
            "app": (app or _app_from_agent(agent))[:32]}


def _app_from_agent(agent):
    lowered = agent.lower()
    for marker, app in (("e2proxy-relay", "relay"), ("jellyfin", "jellyfin"), ("plex", "plex"),
                        ("lavf", "ffmpeg"), ("vlc", "vlc"), ("kodi", "kodi"),
                        ("mozilla", "webui")):
        if marker in lowered:
            return app
    return "other"


def _refresh_account(provider):
    from e2proxy import iptv_servers

    query = "/player_api.php?" + urllib.parse.urlencode(
        {"username": provider["username"], "password": provider["password"]})

    def fetch(url):
        request = urllib.request.Request(url, headers={"User-Agent": "e2proxy"})
        with urllib.request.build_opener(iptv.NoRedirect).open(request, timeout=ACCOUNT_TIMEOUT) as r:
            raw = r.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError("Response too large")
        user = json.loads(raw).get("user_info", {})
        if not isinstance(user, dict):
            raise ValueError("Invalid user_info")
        return iptv._connection_details(user)

    try:
        details = iptv_servers.open_with_failover(provider, query, fetch)
        error = ""
    except Exception as exc:  # noqa: BLE001 - metrics must never fail
        details, error = {}, type(exc).__name__
    with _cond:
        _accounts[provider["id"]] = {"login": provider["username"],
                                     "checked": int(time.time()), "error": error,
                                     **{k: details[k] for k in ("max_connections", "active_connections",
                                                                "status") if k in details}}
        _account_refresh.discard(provider["id"])


def _account(provider, refresh):
    """Cached player_api connection counters; refreshed in the background."""
    with _cond:
        cached = _accounts.get(provider["id"])
        if cached and cached.get("login") != provider.get("username"):
            cached = None  # a renewal took over; its counters are different
        stale = not cached or time.time() - cached["checked"] > ACCOUNT_TTL
        if refresh and stale and provider["id"] not in _account_refresh and \
                all(provider.get(k) for k in ("url", "username", "password")):
            _account_refresh.add(provider["id"])
            threading.Thread(target=_refresh_account, args=(provider,), daemon=True,
                             name="iptv-account").start()
        return {k: v for k, v in cached.items() if k != "login"} if cached else {}


def snapshot(refresh_accounts=False):
    """Connection state per provider for the metrics API (no credentials)."""
    providers = [p for p in iptv.get_providers() if p.get("id")]
    now = time.time()
    with _cond:
        leases = list(_leases.values())
        counters = {pid: dict(values) for pid, values in _counters.items()}
        rows = []
        for provider in providers:
            pid = provider["id"]
            active = [{"kind": lease.kind, "item": lease.item, "name": lease.name,
                       "started": int(lease.started), "duration": int(now - lease.started),
                       "consumers": [{**c, "since": int(c["since"])} for c in lease.consumers.values()]}
                      for lease in leases if lease.provider_id == pid]
            rows.append({"id": pid, "name": provider.get("name", pid), "limit": limit_of(provider),
                         "active": len(active), "connections": active,
                         "counters": {"opened": 0, "rejected_limit": 0, "provider_errors": 0,
                                      **counters.get(pid, {})}})
    for row, provider in zip(rows, providers):
        row["account"] = _account(provider, refresh_accounts)
    return rows


def _prometheus(rows, node_id):
    def esc(value):
        return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")

    lines = ["# TYPE e2proxy_iptv_connections gauge",
             "# TYPE e2proxy_iptv_connection_limit gauge",
             "# TYPE e2proxy_iptv_clients gauge",
             "# TYPE e2proxy_iptv_requests_total counter",
             "# TYPE e2proxy_iptv_account_connections gauge",
             "# TYPE e2proxy_iptv_account_max_connections gauge"]
    for row in rows:
        labels = f'node="{esc(node_id)}",provider="{esc(row["id"])}"'
        lines.append(f"e2proxy_iptv_connections{{{labels}}} {row['active']}")
        if row["limit"]:
            lines.append(f"e2proxy_iptv_connection_limit{{{labels}}} {row['limit']}")
        clients = sum(len(c["consumers"]) for c in row["connections"])
        lines.append(f"e2proxy_iptv_clients{{{labels}}} {clients}")
        for name, value in sorted(row["counters"].items()):
            lines.append(f'e2proxy_iptv_requests_total{{{labels},result="{esc(name)}"}} {value}')
        account = row.get("account") or {}
        if "active_connections" in account:
            lines.append(f"e2proxy_iptv_account_connections{{{labels}}} {account['active_connections']}")
        if "max_connections" in account:
            lines.append(f"e2proxy_iptv_account_max_connections{{{labels}}} {account['max_connections']}")
    return "\n".join(lines) + "\n"


def _allowed(req):
    from e2proxy import node, xtream_gateway

    return (xtream_gateway._direct_private_client(req.client_ip, req.headers)
            or node.authorized(req.headers))


_DENIED = {"ok": False, "error": "Private client or peer token required"}, 403


def streams():
    """Provider connections held by this node; relayed peer channels are not local resources."""
    from e2proxy import stream_share

    names = {p["id"]: p.get("name", p["id"]) for p in iptv.get_providers() if p.get("id")}
    hubs = {row["key"]: row for row in stream_share.active()}
    now = time.time()
    with _cond:
        leases = list(_leases.values())
        rows = [{"id": f"lease:{lease.id}", "kind": lease.kind,
                 "provider": names.get(lease.provider_id, lease.provider_id),
                 "name": lease.name or lease.item, "item": lease.item,
                 "started": int(lease.started), "duration": int(now - lease.started),
                 "via": lease.via, "stoppable": lease.stop is not None,
                 "clients": [{**c, "since": int(c["since"])} for c in lease.consumers.values()]}
                for lease in leases]
    for lease, row in zip(leases, rows):
        hub = hubs.get("iptv:" + ":".join(lease.key.split(":", 2)[1:])) if (
            isinstance(lease.key, str) and lease.key.startswith("live:")) else None
        row["bytes"] = hub["bytes"] if hub else None
    return sorted(rows, key=lambda row: row["started"])


def stop(stream_id):
    """Stop one entry of ``streams()``; False when it no longer runs."""
    kind, _, ident = str(stream_id).partition(":")
    if kind != "lease" or not ident.isdigit():
        return False
    with _cond:
        lease = _leases.get(int(ident))
        stopper = lease.stop if lease else None
    if stopper is None:
        return False
    log.info("IPTV stream stopped from the WebUI: %s %s", lease.kind, lease.name or lease.item,
             extra={"component": "iptv"})
    stopper()
    return True


@extensions.route("GET", "/api/iptv/streams")
def streams_api(req):
    if not _allowed(req):
        return _DENIED
    return {"ok": True, "streams": streams()}


@extensions.route("POST", "/api/iptv/streams/stop")
def stop_api(req):
    if not _allowed(req):
        return _DENIED
    if not stop((req.data or {}).get("id", "")):
        return {"ok": False, "error": "Stream is no longer active"}, 404
    return {"ok": True}


@extensions.route("GET", "/api/iptv/connections")
def connections_api(req):
    from e2proxy import node

    if not _allowed(req):
        return _DENIED
    rows = snapshot(refresh_accounts=req.arg("account", "1") != "0")
    node_id = node.settings()["id"]
    if req.arg("format") == "prometheus":
        return extensions.RawResponse(_prometheus(rows, node_id).encode("utf-8"),
                                      "text/plain; version=0.0.4; charset=utf-8")
    return {"ok": True, "node": node_id, "role": node.role(), "providers": rows}
