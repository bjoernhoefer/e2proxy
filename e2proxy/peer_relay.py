"""SAT relay and SAT EPG from SAT-capable peers (multi-node, opt-in).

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

_roles = {}
_roles_lock = threading.Lock()


def _peer_role(peer, secret):
    """Role reported by the peer's /api/node/info, cached; None when unreachable."""
    key = (peer["id"], peer["url"])
    now = time.monotonic()
    with _roles_lock:
        hit = _roles.get(key)
        if hit and hit[0] > now:
            return hit[1]
    result = node._check_peer(peer, secret)
    role = result.get("role") if result.get("status") == "ok" else None
    with _roles_lock:
        _roles[key] = (now + (ROLE_TTL if role else FAILED_ROLE_TTL), role)
    return role


def _sat_peers(site=""):
    """Yield (peer, token) for SAT-capable peers; same-site peers first. Lazy probes."""
    data = node.settings()
    secret = node.token()
    if not secret or not data["peers"]:
        return
    peers = data["peers"]
    if site:
        peers = [p for p in peers if p["site"] == site] + [p for p in peers if p["site"] != site]
    for peer in peers:
        if _peer_role(peer, secret) in SAT_ROLES:
            yield peer, secret


def _connect(url, timeout):
    parts = urllib.parse.urlsplit(url)
    cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    conn = cls(parts.hostname, parts.port, timeout=timeout)
    conn.connect()
    return conn, parts


def _open_stream(peer, secret, query):
    conn, parts = _connect(peer["url"], CONNECT_TIMEOUT)
    conn.sock.settimeout(READ_TIMEOUT)
    conn.request("GET", (parts.path or "") + "/stream?" + urllib.parse.urlencode(query), headers={
        "Authorization": "Bearer " + secret, RELAY_HEADER: node.settings()["id"],
        "User-Agent": "e2proxy-relay"})
    return conn, conn.getresponse()


def relay(handler, service_ref, profile, name=""):
    """Serve a SAT stream from a peer. False when nothing was sent (caller answers)."""
    if handler.headers.get(RELAY_HEADER):
        return False
    client_ip = handler.client_address[0]
    query = {"ref": service_ref, "profile": profile}
    if name:
        query["name"] = name
    for peer, secret in _sat_peers(node.site_for_ip(client_ip)):
        try:
            conn, response = _open_stream(peer, secret, query)
        except (OSError, http.client.HTTPException) as error:
            log.warning("SAT relay: peer %s unreachable: %s", peer["id"], error,
                        extra={"component": "sat"})
            continue
        if response.status != 200:
            log.info("SAT relay: peer %s answered %s for %s", peer["id"], response.status,
                     name or service_ref, extra={"component": "sat"})
            conn.close()
            continue
        chunked = (response.getheader("Transfer-Encoding") or "").lower() == "chunked"
        log.info("SAT RELAY from %s via peer %s: %s", client_ip, peer["id"], name or service_ref,
                 extra={"component": "sat"})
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
        return True
    return False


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
