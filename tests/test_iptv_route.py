"""IPTV provider traffic through another e2proxy site (v10.4)."""
import http.server as http_server
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import pytest
from test_peer_relay import TOKEN, peers  # noqa: F401 - shared fixture

from e2proxy import http_proxy, iptv, iptv_pool, iptv_route, iptv_servers, iptv_stream, node, peer_relay, usage

REF = "iptv:p1:42"
MEDIA = b"0123456789"
TS = (b"\x47" + b"\x00" * 187) * 50


@pytest.fixture
def account(monkeypatch, tmp_path):
    """Provider p1 on a real HTTP server that records (path, range, user agent)."""
    seen = []

    class Provider(http_server.BaseHTTPRequestHandler):
        status = 200

        def do_GET(self):
            seen.append((self.path, self.headers.get("Range"), self.headers.get("User-Agent")))
            if Provider.status != 200:
                self.send_error(Provider.status)
                return
            wanted = self.headers.get("Range")
            if self.path.startswith("/live/"):
                body = TS
            elif wanted:
                start, end = wanted[6:].split("-")
                body = MEDIA[int(start):int(end or 9) + 1]
            else:
                body = MEDIA
            self.send_response(206 if wanted else 200)
            if wanted:
                self.send_header("Content-Range", f"bytes {start}-{start}/{len(MEDIA)}")
            self.send_header("Content-Type", "video/mp2t")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    srv = http_server.ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    provider = {"id": "p1", "name": "P1", "url": f"http://127.0.0.1:{srv.server_port}",
                "username": "user", "password": "s3cret"}
    from e2proxy import iptv_catalog, iptv_vod
    monkeypatch.setattr(iptv, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(iptv, "get_providers", lambda: [provider])
    monkeypatch.setattr(iptv, "get_provider", lambda pid: provider if pid == "p1" else None)
    monkeypatch.setattr(iptv_catalog, "get_live_item", lambda pid, item: {"extension": "ts"})
    monkeypatch.setattr(iptv_servers, "remember", lambda *args: None)
    monkeypatch.setattr(iptv_vod, "_max_streams", None)
    monkeypatch.setattr(http_proxy, "get_favorites", lambda: [{"ref": REF}])
    yield provider, seen, Provider
    srv.shutdown()
    srv.server_close()


def _get(url, headers=None):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}),
                                    timeout=10) as response:
            return response.status, response.read(), response.headers
    except urllib.error.HTTPError as error:
        return error.code, error.read(), error.headers


def _exit(server, headers=None, **changes):
    query = {"provider": "p1", "kind": "live", "item": "42", "extension": "ts", **changes}
    return _get(server + iptv_route.EXIT_PATH + "?" + urllib.parse.urlencode(query),
                {"Authorization": "Bearer " + TOKEN, peer_relay.RELAY_HEADER: "vm", **(headers or {})})


def _routed(peers, **attributes):  # noqa: F811
    make, configure = peers
    wien = make("wien", role=attributes.pop("role", "both"), status=attributes.pop("status", 200))
    wien.capabilities = attributes.pop("capabilities", list(node.CAPABILITIES))
    wien.stream_body = TS
    configure("iptv", [(wien, "wien")], iptv_routes={"p1": "wien"}, **attributes)
    return wien


# ── asking site ────────────────────────────────────────────────────────────

def test_live_leaves_through_the_exit_site_without_credentials(server, account, peers):  # noqa: F811
    wien = _routed(peers)
    status, body, _ = _get(server + "/stream?ref=" + REF, {"User-Agent": "VLC/3.0"})
    assert status == 200 and body.startswith(b"\x47")
    (path, headers), = wien.streams
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(path).query))
    assert path.startswith(iptv_route.EXIT_PATH + "?")
    assert query == {"provider": "p1", "kind": "live", "item": "42", "extension": "ts",
                     "source_role": "record"}
    assert headers["User-Agent"] == "VLC/3.0" and "s3cret" not in str(wien.streams)
    assert account[1] == []


def test_unrouted_provider_stays_direct(server, account, peers):  # noqa: F811
    make, configure = peers
    wien = make("wien")
    configure("iptv", [(wien, "")], iptv_routes={"other": "wien"})
    assert _get(server + "/stream?ref=" + REF)[0] == 200
    assert account[1][0][0] == "/live/user/s3cret/42.ts" and wien.streams == []


@pytest.mark.parametrize("problem,reason", [
    ("down", b"unreachable"), ("old", b"version too old"), ("sat", b"role or version"),
    ("removed", b"not configured"), ("token", b"unreachable or rejects"), ("refused", b"wien: HTTP 503")])
def test_exit_problem_is_reported_and_never_goes_direct(server, account, peers, problem, reason):  # noqa: F811
    wien = _routed(peers, role="sat" if problem == "sat" else "both",
                   status=503 if problem == "refused" else 200,
                   capabilities=[node.MEDIA_SOURCE_CAPABILITY] if problem == "old" else list(node.CAPABILITIES))
    data = dict(node.settings(), token=TOKEN)
    if problem == "removed":
        node._write({**data, "peers": []})
    elif problem == "token":
        node._write({**data, "token": "x" * 40})
    elif problem == "down":
        wien.shutdown()
        wien.server_close()
    status, body, _ = _get(server + "/stream?ref=" + REF)
    assert status == 503 and reason in body, body
    assert account[1] == []


def test_provider_refusal_behind_the_exit_keeps_its_status(account, peers, monkeypatch):  # noqa: F811
    _routed(peers)

    class Refused:
        status, headers = 502, {iptv_route.STATUS_HEADER: "511"}
        read = staticmethod(lambda size: b"Provider stream unavailable")

    monkeypatch.setattr(peer_relay, "request", lambda *args: (
        type("Conn", (), {"close": lambda self: None})(), Refused()))
    with pytest.raises(iptv_stream.StreamOpenError) as error:
        iptv_route.open_upstream(account[0], "live", "42", "ts", "test")
    assert error.value.status == 511 and not isinstance(error.value, iptv_route.RouteError)


def test_stream_list_names_the_exit_site(account, peers):  # noqa: F811
    _routed(peers)
    lease = iptv_pool.acquire(account[0], REF, "live", "x", wait=0)
    response = iptv_pool.LeasedResponse(
        iptv_route.open_upstream(account[0], "live", "42", "ts", "test"), lease)
    try:
        assert [s["via"] for s in iptv_pool.streams() if s["provider"] == "P1"] == ["wien"]
    finally:
        response.close()


def test_routed_size_probe_failure_leaves_no_backoff(account, peers, monkeypatch):  # noqa: F811
    from e2proxy import iptv_vod
    _routed(peers, status=503)
    recorded = []
    monkeypatch.setattr(iptv_vod, "_record_probe", lambda *args: recorded.append(args))
    monkeypatch.setattr(iptv_vod, "_record_size", lambda *args: recorded.append(args))
    assert iptv_vod._probe_one(account[0], "movie", "7", "mp4") is False
    assert recorded == [] and account[1] == []
    iptv_pool.acquire({"id": "p1", "max_connections": 1}, "x", "live", wait=0).release()


def test_unreadable_settings_never_mean_direct_access(server, account, peers, tmp_path):  # noqa: F811
    _routed(peers)
    with open(node._path(), "w") as file:
        file.write("{broken")
    with pytest.raises(iptv_route.RouteError):
        iptv_route.open_upstream(account[0], "movie", "7", "mp4", "test")
    assert _get(server + "/stream?ref=" + REF)[0] == 503
    assert account[1] == []


def test_closing_a_peer_stream_closes_its_socket(account, peers):  # noqa: F811
    _routed(peers)
    response = iptv_route.open_upstream(account[0], "live", "42", "ts", "test")
    response.close()
    assert response._response.isclosed()


# ── exit site ──────────────────────────────────────────────────────────────

def test_exit_serves_live_and_ranges_directly(server, account, peers, monkeypatch):  # noqa: F811
    make, configure = peers
    configure("both", [])
    booked = []
    monkeypatch.setattr(usage, "begin_vod", lambda *args, **kw: booked.append(args))
    monkeypatch.setattr(http_proxy, "track_ended", lambda *a, **k: booked.append(a), raising=False)
    status, body, _ = _exit(server, {"User-Agent": "VLC/3.0"})
    assert status == 200 and body.startswith(b"\x47")
    assert account[1][-1] == ("/live/user/s3cret/42.ts", None, "VLC/3.0")
    status, body, headers = _exit(server, {"Range": "bytes=2-4"}, kind="episode", extension="mkv")
    assert (status, body) == (206, b"234") and headers["Content-Range"].endswith("/10")
    assert account[1][-1][:2] == ("/series/user/s3cret/42.mkv", "bytes=2-4")
    assert booked == []


@pytest.mark.parametrize("kind,extension", [("live", "ts"), ("movie", "mp4")])
def test_exit_reports_the_provider_status(server, account, peers, kind, extension):  # noqa: F811
    peers[1]("both", [])
    account[2].status = 511
    status, body, headers = _exit(server, kind=kind, extension=extension)
    assert status == (502 if kind == "live" else 511) and headers[iptv_route.STATUS_HEADER] == "511"
    assert b"s3cret" not in body


def test_exit_marks_provider_failures_without_status(server, account, peers, monkeypatch):  # noqa: F811
    """Otherwise the asking site skips the provider and retries the same file forever."""
    peers[1]("both", [])

    def fail(*args, **kwargs):
        raise iptv_stream.StreamOpenError("TimeoutError")

    monkeypatch.setattr(iptv_stream, "open_stream", fail)
    status, _, headers = _exit(server, kind="movie", extension="mp4")
    assert status == 502 and headers[iptv_route.STATUS_HEADER] == "502"


def test_exit_guards(server, account, peers):  # noqa: F811
    make, configure = peers
    configure("both", [])
    assert _exit(server, {"Authorization": "Bearer " + "x" * 40})[0] == 401
    assert _exit(server, provider="other")[0] == 404
    for bad in ({"kind": "file"}, {"item": "../1"}, {"extension": "t/s"}, {"provider": ""},
                {"item": "http://evil/"}):
        assert _exit(server, **bad)[0] == 400
    configure("sat", [])
    assert _exit(server)[0] == 503
    other = make("other")
    configure("both", [(other, "")], iptv_routes={"p1": "other"})
    status, body, _ = _exit(server)
    assert status == 503 and b"another site" in body
    assert other.streams == [] and account[1] == []


def test_exit_never_relays_to_an_iptv_node(server, account, peers):  # noqa: F811
    """Wien fetches IPTV from the VM (auto) while the VM leaves through Wien: no loop."""
    make, configure = peers
    cloud = make("cloud", role="iptv")
    configure("both", [(cloud, "")])
    assert _exit(server)[0] == 200
    assert cloud.streams == [] and len(account[1]) == 1


def test_client_disconnect_frees_the_exit_connection(server, account, peers, monkeypatch):  # noqa: F811
    peers[1]("both", [])

    class Endless:
        headers, status = {"Content-Type": "video/mp2t"}, 200

        def read1(self, size):
            time.sleep(0.01)
            return TS

        read = read1

        def close(self):
            pass

    monkeypatch.setattr(iptv_stream, "open_stream", lambda *args, **kw: Endless())
    request = urllib.request.Request(
        server + iptv_route.EXIT_PATH + "?provider=p1&kind=live&item=9&extension=ts",
        headers={"Authorization": "Bearer " + TOKEN, peer_relay.RELAY_HEADER: "vm"})

    def active():
        return [s for s in iptv_pool.streams() if s["provider"] == "P1"]

    response = urllib.request.urlopen(request, timeout=10)
    assert response.read(188)[:1] == b"\x47" and active()
    response.close()
    deadline = time.time() + 10
    while active() and time.time() < deadline:
        time.sleep(0.05)
    assert not active()
