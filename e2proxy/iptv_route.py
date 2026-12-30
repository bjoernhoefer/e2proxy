"""How this node reaches an IPTV provider: directly or through another e2proxy site.

``node.json`` maps a provider id to one peer ("exit site"). That peer opens the
stream with its own synchronised credentials, so the provider sees the peer's
address; neither URLs nor passwords cross the link. A configured route never falls
back to direct access: that would silently use the address the user wants to avoid.
An exit always connects directly and refuses providers it routes elsewhere itself.
"""
import http.client
import re
import urllib.parse

from e2proxy import iptv, iptv_access, iptv_servers, iptv_stream, node, peer_relay
from e2proxy.logs import log

EXIT_PATH = "/api/node/iptv/exit"
STATUS_HEADER = "X-E2proxy-Provider-Status"
KINDS = {"live": "live", "movie": "movie", "episode": "series"}
LIVE_WRITE_TIMEOUT = 60
VOD_WRITE_TIMEOUT = 900  # a paused player may stall a film for minutes
_ITEM = re.compile(r"[A-Za-z0-9._-]{1,100}")
_EXTENSION = re.compile(r"[A-Za-z0-9]{1,10}")


class RouteError(iptv_stream.StreamOpenError):
    """The exit site (not the provider) could not deliver; the text is safe to show."""

    def __init__(self, message, status=503):
        super().__init__(message, status=status)


def peer_of(provider_id):
    """Id of the exit site configured for a provider, '' for direct access.

    Unreadable settings raise ``RouteError``: a lost route must not turn into direct access.
    """
    try:
        return node.iptv_routes().get(provider_id or "", "")
    except (OSError, ValueError):
        raise RouteError("Node settings are unreadable, IPTV route unknown") from None


def open_upstream(provider, kind, item_id, extension, user_agent, range_header=None, client_ip=""):
    """Open one provider stream the configured way or raise ``StreamOpenError``."""
    if kind == "live" and not (extension and extension.isalnum()):
        extension = "ts"
    peer_id = peer_of(provider.get("id"))
    if peer_id:
        return _open_via(peer_id, provider["id"], kind, item_id, extension, user_agent,
                         range_header, client_ip)
    try:
        return _open_direct(provider, kind, item_id, extension, user_agent, range_header)
    except iptv_stream.StreamOpenError as error:
        # 4xx may mean an expired subscription; only a verified rejection switches the access.
        if not getattr(error, "refused", False) or error.status in (416, 429):
            raise
        iptv_access.check(provider.get("id"))
        # Also retry when a parallel request has just switched.
        current = iptv.get_provider(provider.get("id"))
        if not current or all(current.get(key) == provider.get(key) for key in ("username", "password")):
            raise
        return _open_direct(current, kind, item_id, extension, user_agent, range_header)


def _open_direct(provider, kind, item_id, extension, user_agent, range_header):
    path = "/{}/{}/{}/{}.{}".format(KINDS[kind], *(
        urllib.parse.quote(part, safe="")
        for part in (provider["username"], provider["password"], item_id, extension)))
    try:
        return iptv_servers.open_with_failover(provider, path, lambda url: iptv_stream.open_stream(
            url, user_agent, method="GET", range_header=range_header))
    except ValueError as error:
        raise iptv_stream.StreamOpenError(str(error)) from None


def _open_via(peer_id, provider_id, kind, item_id, extension, user_agent, range_header, client_ip):
    secret = node.token()
    peer = next((p for p in node.settings()["peers"] if p["id"] == peer_id), None)
    if not peer or not secret:
        raise RouteError(f"IPTV exit site '{peer_id}' is not configured (peer or token missing)")
    role, can_exit = peer_relay.exit_status(peer, secret)
    if role is None:
        raise RouteError(f"IPTV exit site '{peer_id}' is unreachable or rejects the peer token")
    if not can_exit or role not in ("iptv", "both"):
        raise RouteError(f"IPTV exit site '{peer_id}' cannot forward IPTV (role or version too old)")
    query = {"provider": provider_id, "kind": kind, "item": item_id, "extension": extension,
             "source_role": "record"}  # usage is booked where the viewer is, not at the exit
    headers = {"User-Agent": iptv_stream.upstream_agent(user_agent)}
    if range_header:
        headers["Range"] = range_header
    try:
        conn, response = peer_relay.request(peer, secret, EXIT_PATH, query, client_ip, headers)
    except (OSError, http.client.HTTPException) as error:
        log.warning("IPTV route: exit site %s unreachable: %s", peer_id, type(error).__name__,
                    extra={"component": "iptv"})
        raise RouteError(f"IPTV exit site '{peer_id}' is unreachable") from None
    if response.status in (200, 206):
        log.info("IPTV ROUTE via %s: %s %s:%s", peer_id, kind, provider_id, item_id,
                 extra={"component": "iptv"})
        return peer_relay.PeerStream(conn, response, peer_id)
    try:
        message = response.read(200).decode("utf-8", "replace").strip()
    except (OSError, http.client.HTTPException):
        message = ""
    provider_status = response.headers.get(STATUS_HEADER, "")
    conn.close()
    log.info("IPTV route: exit site %s answered %s (provider %s) for %s:%s: %s", peer_id,
             response.status, provider_status or "-", provider_id, item_id, message[:80],
             extra={"component": "iptv"})
    if re.fullmatch(r"[1-5]\d\d", provider_status):
        raise iptv_stream.StreamOpenError(f"HTTP {provider_status} via {peer_id}",
                                          status=int(provider_status))
    raise RouteError(f"{peer_id}: {message or 'HTTP ' + str(response.status)}", response.status)


def serve_exit(handler, params):
    """Peer endpoint: stream one item of an own provider account, always directly."""
    if not node.authorized(handler.headers):
        handler.send_text("Peer token required", 401)
        return
    if not handler.headers.get(peer_relay.RELAY_HEADER):
        handler.send_text("Peer request required", 400)
        return
    if not node.has_iptv():
        handler.send_text("This site has no IPTV role", 503)
        return
    provider_id, kind, item_id, extension = (
        params.get(name, [""])[0] for name in ("provider", "kind", "item", "extension"))
    if (kind not in KINDS or not _ITEM.fullmatch(provider_id) or not _ITEM.fullmatch(item_id)
            or not _EXTENSION.fullmatch(extension)):
        handler.send_text("Invalid stream request", 400)
        return
    provider = iptv.get_provider(provider_id)
    if not provider:
        handler.send_text("Provider is not configured at this site", 404)
        return
    try:
        routed = peer_of(provider_id)
    except RouteError as error:
        handler.send_text(str(error), 503)
        return
    if routed:
        handler.send_text("This site routes the provider through another site itself", 503)
        return
    if kind == "live":
        from e2proxy import http_proxy

        handler.connection.settimeout(LIVE_WRITE_TIMEOUT)
        handler.iptv_provider_status = handler.iptv_failure_status = None
        handler.iptv_failure_reason = ""
        if not http_proxy._proxy_iptv_stream(handler, provider_id, item_id, provider,
                                             {"extension": extension}, None):
            http_proxy.send_iptv_failure(handler, "Provider stream unavailable",
                                         status_headers(handler.iptv_provider_status))
        return
    from e2proxy import iptv_vod

    handler.connection.settimeout(VOD_WRITE_TIMEOUT)
    iptv_vod._proxy_file(handler, iptv_vod._File(provider_id, kind, "", item_id, extension, 0, 0),
                         record=False, source=None)


def status_headers(status):
    """Lets the asking site tell a provider refusal from a problem at the exit."""
    return ((STATUS_HEADER, str(status)),) if status else ()
