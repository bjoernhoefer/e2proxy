"""SAT/IPTV relay and SAT EPG from peers (multi-node, opt-in).

IPTV (v9.8): a node that is not itself a dedicated IPTV node forwards IPTV
live streams to peers with role ``iptv``, so only that node talks to the
provider and enforces its account limit. A refusal (e.g. limit reached) moves
to the next source; only an unreachable IPTV node allows the local provider
(node setting ``iptv_relay_fallback``).

A node without SAT role (or without a free local receiver) forwards ``/stream``
for a SAT service to a peer whose role is ``sat`` or ``both``. The relay is a
plain byte copy: one upstream connection per client, no ffmpeg, no buffering
beyond one chunk. Requests carrying ``X-E2proxy-Relay`` are never relayed again.
The same peers supply SAT programme data to nodes without usable receivers via
the token-protected ``POST /api/node/epg``. Everything is inert without token
and peers.
"""
import http.client
import json
import threading
import time
import urllib.parse

from e2proxy import extensions, node
from e2proxy.logs import log

RELAY_HEADER = "X-E2proxy-Relay"
CLIENT_HEADER = "X-E2proxy-Client"
CONNECT_TIMEOUT = 5
READ_TIMEOUT = 60
CHUNK = 64 * 1024
ROLE_TTL = 60
FAILED_ROLE_TTL = 15
EPG_TIMEOUT = 30
MAX_EPG_BYTES = 16 * 1024 * 1024
MAX_EPG_REFS = 2048
MAX_EVENTS_PER_REF = 1000
MAX_TEXT = 4096
SAT_ROLES = ("sat", "both")
IPTV_ROLES = ("iptv",)
SERVED, REFUSED, UNREACHABLE, NO_PEER = "served", "refused", "unreachable", "no-peer"

_roles = {}
_known_roles = {}  # last role a peer reported successfully (survives outages)
_roles_lock = threading.Lock()


def _peer_info(peer, secret):
    """Cache role, exact-source, IPTV-exit and catalogue support from one authenticated peer probe."""
    key = (peer["id"], peer["url"])
    now = time.monotonic()
    with _roles_lock:
        hit = _roles.get(key)
        if hit and hit[0] > now:
            return hit[1:]
    result = node._check_peer(peer, secret)
    role = result.get("role") if result.get("status") == "ok" else None
    capabilities = result.get("capabilities", []) if role else []
    info = (role, node.MEDIA_SOURCE_CAPABILITY in capabilities,
            node.IPTV_EXIT_CAPABILITY in capabilities, node.CATALOG_CAPABILITY in capabilities)
    with _roles_lock:
        _roles[key] = (now + (ROLE_TTL if role else FAILED_ROLE_TTL),) + info
        if role:
            _known_roles[key] = role
    return info


def _peer_status(peer, secret):
    """Role and exact-source support of a peer."""
    return _peer_info(peer, secret)[:2]


def exit_status(peer, secret):
    """Role (None when unreachable) and IPTV-exit support of a peer."""
    role, _, can_exit, _ = _peer_info(peer, secret)
    return role, can_exit


def catalog_status(peer, secret):
    """Role (None when unreachable) and shared-catalogue support of a peer."""
    role, _, _, can_serve = _peer_info(peer, secret)
    return role, can_serve


def _peer_role(peer, secret):
    """Role reported by the peer's /api/node/info, cached; None when unreachable."""
    return _peer_status(peer, secret)[0]


def _known_role(peer):
    with _roles_lock:
        return _known_roles.get((peer["id"], peer["url"]))


def _sat_peers(site="", roles=SAT_ROLES):
    """Yield (peer, token) for peers with one of ``roles``; same-site first. Lazy probes."""
    data = node.settings()
    secret = node.token()
    if not secret or not data["peers"]:
        return
    peers = data["peers"]
    if site:
        peers = [p for p in peers if p["site"] == site] + [p for p in peers if p["site"] != site]
    for peer in peers:
        if _peer_role(peer, secret) in roles:
            yield peer, secret


def _connect(url, timeout):
    parts = urllib.parse.urlsplit(url)
    cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    conn = cls(parts.hostname, parts.port, timeout=timeout)
    conn.connect()
    return conn, parts


def request(peer, secret, path, query, client="", extra=None):
    """Authenticated GET to a peer; returns the open ``(connection, response)``."""
    headers = {"Authorization": "Bearer " + secret, RELAY_HEADER: node.settings()["id"],
               "User-Agent": "e2proxy-relay", **(extra or {})}
    if client:
        headers[CLIENT_HEADER] = client
    conn, parts = _connect(peer["url"], CONNECT_TIMEOUT)
    try:
        conn.sock.settimeout(READ_TIMEOUT)
        conn.request("GET", (parts.path or "") + path + "?" + urllib.parse.urlencode(query),
                     headers=headers)
        return conn, conn.getresponse()
    except BaseException:
        conn.close()
        raise


def _open_stream(peer, secret, query, client=""):
    path = "/stream/source" if query.get("media_source") == "1" else "/stream"
    return request(peer, secret, path, query, client)


def relay(handler, service_ref, profile, name=""):
    """Serve a SAT stream from a peer. False when nothing was sent (caller answers)."""
    query = {"ref": service_ref, "profile": profile}
    if name:
        query["name"] = name
    return _relay(handler, query, SAT_ROLES, "sat", name or service_ref)[0] == SERVED


def relay_source(handler, source, profile, name="", web_player=False):
    """Ask exactly one configured node for one source, never a second routing plan."""
    query = {"ref": source["ref"], "profile": profile, "media_source": "1", "name": name}
    if source.get("receiver"):
        query["receiver"] = source["receiver"]
    if web_player:
        query["web_player"] = "1"
    return _relay(handler, query, SAT_ROLES, "live", name or source["ref"],
                  target_id=source["node_id"])


def iptv_relay_active():
    """True when IPTV should be fetched from a dedicated IPTV peer."""
    data = node.settings()
    return (data["role"] not in IPTV_ROLES and data.get("iptv_relay", "auto") == "auto"
            and bool(node.token()) and bool(data["peers"]))


def iptv_local_fallback():
    return node.settings().get("iptv_relay_fallback", "local") == "local"


class RelayError(Exception):
    """No IPTV peer delivered; ``outcome`` is REFUSED, UNREACHABLE or NO_PEER."""

    def __init__(self, outcome, status=None, message=""):
        super().__init__(message or f"IPTV relay: {outcome}")
        self.outcome, self.status = outcome, status


class PeerStream:
    """Peer response usable as a shared-stream source (chunked bodies are decoded)."""

    def __init__(self, conn, response, peer_id):
        self._conn, self._response, self.peer_id = conn, response, peer_id
        self.headers, self.status = response.headers, response.status

    def read(self, size=-1):
        return self._response.read(size)

    def read1(self, size=-1):
        return self._response.read1(size)

    def close(self):
        # With "Connection: close" the response, not the connection, owns the socket.
        try:
            self._conn.close()
        finally:
            self._response.close()


def open_iptv(service_ref, client_ip="", site="", recording=False):
    """Open one IPTV live stream from a peer with role ``iptv`` or raise ``RelayError``."""
    outcome, status, message = NO_PEER, None, ""
    query = {"ref": service_ref}
    if recording:
        query["source_role"] = "record"  # keeps recordings out of the peer's usage statistics
    data, secret = node.settings(), node.token()
    peers = data["peers"] if secret else []
    if site:
        peers = [p for p in peers if p["site"] == site] + [p for p in peers if p["site"] != site]
    for peer in peers:
        role = _peer_role(peer, secret)
        if role is None and _known_role(peer) in IPTV_ROLES:
            if outcome == NO_PEER:
                outcome = UNREACHABLE
            continue
        if role not in IPTV_ROLES:
            continue
        try:
            conn, response = _open_stream(peer, secret, query, client_ip)
        except (OSError, http.client.HTTPException) as error:
            log.warning("IPTV relay: peer %s unreachable: %s", peer["id"], error,
                        extra={"component": "iptv"})
            if outcome == NO_PEER:
                outcome = UNREACHABLE
            continue
        if response.status != 200:
            try:
                message = response.read(200).decode("utf-8", "replace").strip()
            except (OSError, http.client.HTTPException):
                message = ""
            conn.close()
            log.info("IPTV relay: peer %s answered %s for %s: %s", peer["id"], response.status,
                     service_ref, message[:80], extra={"component": "iptv"})
            outcome, status = REFUSED, response.status
            continue
        log.info("IPTV RELAY via peer %s: %s", peer["id"], service_ref,
                 extra={"component": "iptv"})
        return PeerStream(conn, response, peer["id"])
    raise RelayError(outcome, status, message)


def _relay(handler, query, roles, component, label, target_id=""):
    if handler.headers.get(RELAY_HEADER):
        return NO_PEER, None
    client_ip = handler.client_address[0]
    outcome, status = NO_PEER, None
    if target_id:
        token = node.token()
        targets = ((peer, token) for peer in node.settings()["peers"]
                   if token and peer["id"] == target_id)
    else:
        targets = _sat_peers(node.site_for_ip(client_ip), roles)
    for peer, secret in targets:
        if target_id:
            role, exact_source = _peer_status(peer, secret)
            if role is None:
                outcome = UNREACHABLE
                continue
            if not exact_source:
                log.warning("LIVE relay: peer %s lacks exact-source support; upgrade the peer",
                            peer["id"], extra={"component": component})
                outcome, status = REFUSED, 503
                continue
        try:
            conn, response = _open_stream(peer, secret, query, client_ip)
        except (OSError, http.client.HTTPException) as error:
            log.warning("%s relay: peer %s unreachable: %s", component.upper(), peer["id"], error,
                        extra={"component": component})
            if outcome == NO_PEER:
                outcome = UNREACHABLE
            continue
        if response.status != 200:
            log.info("%s relay: peer %s answered %s for %s", component.upper(), peer["id"],
                     response.status, label, extra={"component": component})
            outcome, status = REFUSED, response.status
            conn.close()
            continue
        chunked = (response.getheader("Transfer-Encoding") or "").lower() == "chunked"
        log.info("%s RELAY from %s via peer %s: %s", component.upper(), client_ip, peer["id"],
                 label, extra={"component": component})
        try:
            if chunked:
                handler.protocol_version = "HTTP/1.1"
            handler.send_response(200)
            handler.send_header("Content-Type", response.getheader("Content-Type") or "video/mp2t")
            handler.send_header("Cache-Control", "no-cache, no-store")
            handler.send_header("Pragma", "no-cache")
            if chunked:
                handler.send_header("Transfer-Encoding", "chunked")
                handler.send_header("Connection", "keep-alive")
            else:
                handler.send_header("Connection", "close")
            handler.end_headers()
            while chunk := response.read1(CHUNK):
                handler.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk) if chunked else chunk)
            if chunked:
                handler.wfile.write(b"0\r\n\r\n")
        except (OSError, http.client.HTTPException):
            pass
        finally:
            conn.close()
            handler.close_connection = True
        return SERVED, 200
    return outcome, status


def _clean_event(event):
    try:
        begin, duration = int(event["begin_timestamp"]), int(event["duration_sec"])
    except (KeyError, TypeError, ValueError):
        return None
    if duration <= 0:
        return None
    clean = {"begin_timestamp": begin, "duration_sec": duration}
    for key in ("title", "shortdesc", "longdesc"):
        value = event.get(key, "")
        clean[key] = value[:MAX_TEXT] if isinstance(value, str) else ""
    return clean


def _clean_events(raw, refs):
    result = {}
    if not isinstance(raw, dict):
        return result
    for ref, events in raw.items():
        if ref not in refs or not isinstance(events, list):
            continue
        clean = [item for item in (_clean_event(ev) for ev in events[:MAX_EVENTS_PER_REF]
                                   if isinstance(ev, dict)) if item]
        if clean:
            result[ref] = clean
    return result


def fetch_peer_epg(refs):
    """SAT events {ref: [event]} for ``refs`` from the first SAT peer that has data."""
    refs = sorted(set(refs))[:MAX_EPG_REFS]
    if not refs:
        return {}
    body = json.dumps({"refs": refs}).encode("utf-8")
    for peer, secret in _sat_peers(node.settings()["site"]):
        try:
            conn, parts = _connect(peer["url"], CONNECT_TIMEOUT)
            try:
                conn.sock.settimeout(EPG_TIMEOUT)
                conn.request("POST", (parts.path or "") + "/api/node/epg", body=body, headers={
                    "Authorization": "Bearer " + secret, "Content-Type": "application/json",
                    RELAY_HEADER: node.settings()["id"], "User-Agent": "e2proxy-node"})
                response = conn.getresponse()
                raw = response.read(MAX_EPG_BYTES + 1)
            finally:
                conn.close()
            if response.status != 200 or len(raw) > MAX_EPG_BYTES:
                log.warning("SAT EPG: peer %s answered %s (%d bytes)", peer["id"],
                            response.status, len(raw), extra={"component": "epg"})
                continue
            events = _clean_events(json.loads(raw.decode("utf-8")).get("events"), set(refs))
        except (OSError, ValueError, AttributeError, http.client.HTTPException) as error:
            log.warning("SAT EPG: peer %s failed: %s", peer["id"], error,
                        extra={"component": "epg"})
            continue
        if events:
            log.info("SAT EPG: %d channels from peer %s", len(events), peer["id"],
                     extra={"component": "epg"})
            return events
    return {}


@extensions.route("POST", "/api/node/epg")
def epg_api(req):
    if not node.authorized(req.headers):
        return {"ok": False, "error": "Peer token required"}, 401
    refs = req.data.get("refs") if isinstance(req.data, dict) else None
    if not isinstance(refs, list) or len(refs) > MAX_EPG_REFS:
        return {"ok": False, "error": "Invalid refs"}, 400
    from e2proxy import epg
    return {"ok": True, "events": epg.sat_events_for({str(ref) for ref in refs})}
