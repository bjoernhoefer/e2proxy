"""Xtream live-stream opening with bounded and isolated redirects."""
import http.client
import ipaddress
import re
import socket
import urllib.error
import urllib.parse
import urllib.request

from e2proxy import iptv


class StreamOpenError(Exception):
    """A provider stream could not be opened safely."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def _pinned_opener(address):
    class HTTPConnection(http.client.HTTPConnection):
        def connect(self):
            self.sock = socket.create_connection((address, self.port), self.timeout,
                                                 self.source_address)

    class HTTPSConnection(http.client.HTTPSConnection):
        def connect(self):
            sock = socket.create_connection((address, self.port), self.timeout,
                                            self.source_address)
            try:
                self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
            except BaseException:
                sock.close()
                raise

    class HTTPHandler(urllib.request.HTTPHandler):
        def http_open(self, request):
            return self.do_open(HTTPConnection, request)

    class HTTPSHandler(urllib.request.HTTPSHandler):
        def https_open(self, request):
            return self.do_open(HTTPSConnection, request, context=self._context,
                                check_hostname=self._check_hostname)

    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}), iptv.NoRedirect, HTTPHandler, HTTPSHandler)


# Providers block HTTP-library agents (CandyCloud: Python-urllib → 403, while
# Lavf/VLC/curl/"e2proxy" are redirected), so those are replaced upstream.
_LIBRARY_AGENTS = ("python-urllib", "python-requests", "go-http-client", "java/",
                   "okhttp", "aiohttp", "libwww-perl")


def upstream_agent(user_agent):
    """Client User-Agent to forward to a provider; library agents become ``e2proxy``."""
    agent = "".join(ch for ch in (user_agent or "")[:200] if ch.isprintable()).strip()
    if not agent or agent.lower().startswith(_LIBRARY_AGENTS):
        return "e2proxy"
    return agent


def open_stream(url, user_agent, method="GET", range_header=None):
    """Follow up to three provider redirects, never forwarding the original URL."""
    if method not in ("GET", "HEAD"):
        raise StreamOpenError("unsupported method")
    if range_header and (len(range_header) > 100 or
                         not re.fullmatch(r"bytes=\d*-\d*", range_header)):
        raise StreamOpenError("invalid range", status=416)
    origin = urllib.parse.urlsplit(url)
    origin_key = (origin.scheme, origin.hostname, origin.port or (443 if origin.scheme == "https" else 80))
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), iptv.NoRedirect)
    for redirects in range(4):
        try:
            headers = {"User-Agent": upstream_agent(user_agent)}
            if range_header:
                headers["Range"] = range_header
            request = urllib.request.Request(url, headers=headers, method=method)
            return opener.open(request, timeout=15)
        except urllib.error.HTTPError as error:
            status = error.code
            location = error.headers.get("Location")
            error.close()
            if status not in (301, 302, 303, 307, 308):
                raise StreamOpenError(f"HTTP {status}", status=status) from None
            if redirects == 3 or not location:
                raise StreamOpenError("invalid or excessive redirects") from None
            try:
                target = urllib.parse.urljoin(url, location)
                parsed = urllib.parse.urlsplit(target)
                port = parsed.port or (443 if parsed.scheme == "https" else 80)
                if (parsed.scheme not in ("http", "https") or not parsed.hostname
                        or parsed.username is not None or parsed.password is not None
                        or (urllib.parse.urlsplit(url).scheme == "https" and parsed.scheme != "https")):
                    raise StreamOpenError("unsafe redirect")
                key = (parsed.scheme, parsed.hostname, port)
                if key == origin_key:
                    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), iptv.NoRedirect)
                else:
                    addresses = socket.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM)
                    public = [info[4][0] for info in addresses
                              if ipaddress.ip_address(info[4][0]).is_global]
                    if not public:
                        raise StreamOpenError("non-public redirect")
                    opener = _pinned_opener(public[0])
            except (OSError, ValueError):
                raise StreamOpenError("invalid or unreachable redirect") from None
            url = target
        except (OSError, ValueError, http.client.HTTPException, urllib.error.URLError) as error:
            raise StreamOpenError(type(error).__name__) from None
    raise StreamOpenError("excessive redirects")
