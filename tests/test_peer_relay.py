"""SAT relay and SAT EPG from SAT-capable peers (v9.6)."""
import http.server as http_server
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import pytest

from e2proxy import epg, http_proxy, node, peer_relay

TOKEN = "r" * 40
SAT_REF = "1:0:19:283D:3FB:1:C00000:0:0:0:"


class Peer(http_server.BaseHTTPRequestHandler):
    def do_GET(self):
        srv = self.server
        if self.path == "/api/node/info":
            ok = self.headers.get("Authorization") == "Bearer " + TOKEN
            body = json.dumps({"id": srv.peer_id, "role": srv.role,
                               "capabilities": getattr(srv, "capabilities", [])}).encode()
            self.send_response(200 if ok else 401)
            self.end_headers()
            self.wfile.write(body)
            return
        if getattr(srv, "legacy_protocol", False) and self.path.startswith("/stream/source?"):
            self.send_response(404)
            self.end_headers()
            return
        srv.streams.append((self.path, dict(self.headers)))
        if srv.status != 200:
            self.send_response(srv.status)
            self.end_headers()
            return
        body = getattr(srv, "stream_body", b"TS from " + srv.peer_id.encode())
        if getattr(srv, "chunked", False):
            self.protocol_version = "HTTP/1.1"
            self.send_response(200)
            self.send_header("Content-Type", "video/mp2t")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            self.wfile.write(b"%x\r\n%s\r\n0\r\n\r\n" % (len(body), body))
            self.close_connection = True
            return
        self.send_response(200)
        self.send_header("Content-Type", "video/mp2t")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        srv = self.server
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        srv.epg_requests.append(body)
        if getattr(srv, "epg_empty", False):
            body["refs"] = []
        now = int(time.time())
        payload = {"ok": True, "events": {ref: [{
            "begin_timestamp": now, "duration_sec": 3600, "title": "Peer Show",
            "shortdesc": "", "longdesc": ""}] for ref in body["refs"]}}
        data = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture
def peers(monkeypatch, tmp_path):
    monkeypatch.delenv("E2PROXY_NODE_TOKEN", raising=False)
    monkeypatch.setattr(node, "DATA_DIR", str(tmp_path))
    node._cache.update(mtime=None, data=None)
    peer_relay._roles.clear()
    peer_relay._known_roles.clear()
    servers = []

    def make(peer_id, role="both", status=200):
        srv = http_server.ThreadingHTTPServer(("127.0.0.1", 0), Peer)
        srv.peer_id, srv.role, srv.status = peer_id, role, status
        srv.streams, srv.epg_requests = [], []
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        return srv

    def configure(role, peer_list, token=TOKEN, sites=None, **extra):
        data = node.validate({"id": "vm", "site": "azure", "role": role, "sites": sites or {},
                              **extra,
                              "peers": [{"id": s.peer_id, "site": site,
                                         "url": f"http://127.0.0.1:{s.server_port}"}
                                        for s, site in peer_list]})
        data["token"] = token
        node._write(data)

    yield make, configure
    for srv in servers:
        srv.shutdown()
        srv.server_close()
    node._cache.update(mtime=None, data=None)
    peer_relay._roles.clear()
    peer_relay._known_roles.clear()


def _stream(server, headers=None):
    request = urllib.request.Request(
        server + "/stream?" + urllib.parse.urlencode({"ref": SAT_REF, "name": "Das Erste"}),
        headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


@pytest.fixture
def sat_favorite(monkeypatch):
    monkeypatch.setattr(http_proxy, "get_favorites", lambda: [{"ref": SAT_REF}])


def test_iptv_only_node_relays_sat_favorite(server, peers, sat_favorite):
    make, configure = peers
    wien = make("wien")
    configure("iptv", [(wien, "wien")])
    assert _stream(server) == (200, b"TS from wien")
    path, headers = wien.streams[0]
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(path).query)
    assert query["ref"] == [SAT_REF] and query["name"] == ["Das Erste"]
    assert headers["Authorization"] == "Bearer " + TOKEN
    assert headers[peer_relay.RELAY_HEADER] == "vm"


@pytest.mark.parametrize("supported", [False, True])
def test_sat_only_policy_requires_exact_source_peer(server, peers, monkeypatch, supported):
    from e2proxy import source_policy, unified_channels

    make, configure = peers
    remote = make("remote")
    remote.capabilities = [node.MEDIA_SOURCE_CAPABILITY] if supported else []
    remote.stream_body = b"SAT exact source" if supported else b"IPTV legacy favorite fallback"
    configure("iptv", [(remote, "")])
    favorite = {"ref": SAT_REF, "name": "SAT-only", "channel_id": "sat-only"}
    monkeypatch.setattr(unified_channels, "find_channel", lambda value: favorite)
    monkeypatch.setattr(source_policy, "configured", lambda: True)
    monkeypatch.setattr(source_policy, "resolve", lambda *args: {
        "candidates": [{"ref": SAT_REF, "node_id": "remote"}],
        "policy_id": "sat-only", "error": ""})
    status, body = _stream(server)
    if supported:
        assert (status, body) == (200, b"SAT exact source")
        assert len(remote.streams) == 1
        assert remote.streams[0][0].startswith("/stream/source?")
        assert "media_source=1" in remote.streams[0][0]
    else:
        assert status == 503 and b"IPTV" not in body
        assert remote.streams == []


def test_stale_peer_capability_cannot_enable_legacy_source_fallback(server, peers, monkeypatch):
    from e2proxy import source_policy, unified_channels

    make, configure = peers
    remote = make("remote")
    remote.capabilities = [node.MEDIA_SOURCE_CAPABILITY]
    configure("iptv", [(remote, "")])
    assert peer_relay._peer_role(node.settings()["peers"][0], TOKEN) == "both"
    remote.capabilities = []
    remote.legacy_protocol = True
    remote.stream_body = b"IPTV legacy favorite fallback"
    monkeypatch.setattr(unified_channels, "find_channel", lambda value: {
        "ref": SAT_REF, "name": "SAT-only", "channel_id": "sat-only"})
    monkeypatch.setattr(source_policy, "configured", lambda: True)
    monkeypatch.setattr(source_policy, "resolve", lambda *args: {
        "candidates": [{"ref": SAT_REF, "node_id": "remote"}],
        "policy_id": "sat-only", "error": ""})
    status, body = _stream(server)
    assert status == 502 and b"IPTV" not in body
    assert remote.streams == []


def test_chunked_peer_stream_stays_chunked(server, peers, sat_favorite):
    make, configure = peers
    wien = make("wien")
    wien.chunked = True
    configure("iptv", [(wien, "")])
    request = urllib.request.Request(server + "/stream?ref=" + urllib.parse.quote(SAT_REF))
    with urllib.request.urlopen(request, timeout=10) as response:
        assert response.headers["Transfer-Encoding"] == "chunked"
        assert response.read() == b"TS from wien"


def test_same_site_peer_preferred_and_iptv_peers_skipped(server, peers, sat_favorite):
    make, configure = peers
    far, iptv_peer, near = make("far"), make("cloud", role="iptv"), make("near")
    configure("iptv", [(far, "berlin"), (iptv_peer, "local"), (near, "local")],
              sites={"local": ["127.0.0.0/8"]})
    assert _stream(server) == (200, b"TS from near")
    assert not far.streams and not iptv_peer.streams


def test_refusing_peer_falls_through_to_next(server, peers, sat_favorite):
    make, configure = peers
    busy, free = make("busy", status=503), make("free")
    configure("iptv", [(busy, ""), (free, "")])
    assert _stream(server) == (200, b"TS from free")
    assert len(busy.streams) == 1


def test_all_peers_refuse_keeps_503(server, peers, sat_favorite):
    make, configure = peers
    busy = make("busy", status=429)
    configure("iptv", [(busy, "")])
    assert _stream(server)[0] == 503


def test_relayed_request_is_never_relayed_again(server, peers, sat_favorite):
    make, configure = peers
    wien = make("wien")
    configure("iptv", [(wien, "")])
    assert _stream(server, {peer_relay.RELAY_HEADER: "other"})[0] == 503
    assert not wien.streams


@pytest.mark.parametrize("token", ["", "with-token-no-peers"])
def test_relay_inert_without_token_or_peers(server, peers, sat_favorite, token):
    make, configure = peers
    wien = make("wien")
    if token:
        configure("iptv", [])
    else:
        configure("iptv", [(wien, "")], token="")
    assert _stream(server)[0] == 503
    assert not wien.streams


def test_busy_local_tuners_relay_to_peer(server, peers, sat_favorite, monkeypatch):
    make, configure = peers
    wien = make("wien")
    configure("both", [(wien, "")])
    monkeypatch.setattr(http_proxy, "get_free_receiver", lambda *args, **kwargs: None)
    monkeypatch.setattr(http_proxy, "get_channels", lambda: [])
    monkeypatch.setattr(http_proxy, "get_device_profile", lambda name: None)
    monkeypatch.setattr(http_proxy, "get_transcode_profile", lambda name: {"codec": "pass"})
    assert _stream(server) == (200, b"TS from wien")


IPTV_REF = "iptv:p1:42"


@pytest.fixture
def iptv_local(monkeypatch):
    """IPTV favorite whose local provider path answers 'local' (records calls)."""
    from e2proxy import iptv, iptv_catalog

    calls = []
    monkeypatch.setattr(http_proxy, "get_favorites", lambda: [{"ref": IPTV_REF}])
    monkeypatch.setattr(iptv, "get_provider", lambda pid: {"id": pid})
    monkeypatch.setattr(iptv_catalog, "get_live_item", lambda pid, item: {"extension": "ts"})

    def local(handler, *args):
        calls.append(args[:2])
        handler.send_text("local", 200)
        return True

    monkeypatch.setattr(http_proxy, "_proxy_iptv_stream", local)
    return calls


def _iptv(server, headers=None):
    request = urllib.request.Request(server + "/stream?ref=" + urllib.parse.quote(IPTV_REF),
                                     headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def test_sat_node_fetches_iptv_from_iptv_peer(server, peers, iptv_local):
    make, configure = peers
    wien, cloud = make("wien"), make("cloud", role="iptv")
    configure("sat", [(wien, ""), (cloud, "")])
    assert _iptv(server) == (200, b"TS from cloud")
    path, headers = cloud.streams[0]
    assert urllib.parse.parse_qs(urllib.parse.urlsplit(path).query) == {"ref": [IPTV_REF]}
    assert headers[peer_relay.RELAY_HEADER] == "vm"
    assert headers[peer_relay.CLIENT_HEADER] == "127.0.0.1"
    assert not wien.streams and not iptv_local


def test_relayed_iptv_counts_as_watching_but_recordings_do_not(server, peers, iptv_local, monkeypatch):
    make, configure = peers
    cloud = make("cloud", role="iptv")
    configure("both", [(cloud, "")])
    booked = []
    monkeypatch.setattr(http_proxy, "record_usage_session",
                        lambda ref, name, **kw: booked.append((ref, kw["source"], kw["bytes_sent"])))
    for marker in ("source_role=record", "preacquired=rx1"):
        recording = f"{server}/stream?{marker}&ref=" + urllib.parse.quote(IPTV_REF)
        with urllib.request.urlopen(recording, timeout=10) as response:
            assert response.read() == b"TS from cloud"
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(cloud.streams[0][0]).query)
    assert query["source_role"] == ["record"]
    assert _iptv(server) == (200, b"TS from cloud")
    deadline = time.time() + 5
    while not booked and time.time() < deadline:
        time.sleep(0.02)
    assert booked == [(IPTV_REF, "IPTV (/stream, via IPTV node)", len(b"TS from cloud"))]


def test_iptv_peer_refusal_skips_local_provider(server, peers, iptv_local):
    make, configure = peers
    cloud = make("cloud", role="iptv", status=503)
    configure("both", [(cloud, "")])
    assert _iptv(server)[0] == 503
    assert len(cloud.streams) == 1 and not iptv_local


@pytest.mark.parametrize("fallback", ["local", "none"])
def test_unreachable_iptv_peer_uses_configured_fallback(server, peers, iptv_local, fallback):
    make, configure = peers
    cloud = make("cloud", role="iptv")
    configure("both", [(cloud, "")], iptv_relay_fallback=fallback)
    peer = node.settings()["peers"][0]
    assert peer_relay._peer_role(peer, TOKEN) == "iptv"
    cloud.shutdown()
    cloud.server_close()
    peer_relay._roles.clear()
    status, body = _iptv(server)
    if fallback == "local":
        assert (status, body) == (200, b"local") and iptv_local
    else:
        assert (status, body) == (503, b"IPTV node unreachable") and not iptv_local


def test_without_iptv_peer_local_provider_is_used(server, peers, iptv_local):
    make, configure = peers
    wien = make("wien")
    configure("both", [(wien, "")], iptv_relay_fallback="none")
    assert _iptv(server) == (200, b"local")
    assert not wien.streams


def test_relayed_iptv_request_served_locally_only(server, peers, iptv_local):
    make, configure = peers
    other = make("other", role="iptv")
    configure("iptv", [(other, "")])
    assert _iptv(server, {peer_relay.RELAY_HEADER: "wien", "Authorization": "Bearer " + TOKEN}) \
        == (200, b"local")
    assert not other.streams


@pytest.fixture
def sat_store(monkeypatch, tmp_path):
    monkeypatch.setattr(epg, "SAT_EVENTS_FILE", str(tmp_path / "epg_sat_events.json"))
    monkeypatch.setattr(epg, "_sat_events", {})
    return tmp_path / "epg_sat_events.json"


def test_sat_events_persist_across_restart(sat_store, monkeypatch):
    now = int(time.time())
    epg.store_sat_events({SAT_REF: [{"begin_timestamp": now, "duration_sec": 60, "title": "Kept",
                                     "sref": SAT_REF}]})
    assert sat_store.stat().st_mode & 0o777 == 0o600
    assert "sref" not in sat_store.read_text()
    monkeypatch.setattr(epg, "_sat_events", {})  # restart
    assert [ev["title"] for ev in epg.sat_events_for({SAT_REF})[SAT_REF]] == ["Kept"]
    monkeypatch.setattr(epg, "_sat_events", {})
    monkeypatch.setattr(epg, "MAX_SAT_EVENTS_BYTES", 10)
    assert epg.sat_events_for({SAT_REF}) == {}
    sat_store.write_text("{broken")
    monkeypatch.setattr(epg, "MAX_SAT_EVENTS_BYTES", 1 << 20)
    assert epg.sat_events_for({SAT_REF}) == {}


def _run_iptv_epg(monkeypatch, tmp_path):
    monkeypatch.setattr(epg, "load_favorites", lambda: [{"ref": SAT_REF}])
    monkeypatch.setattr(epg, "save_epg_to_disk", lambda xml: None)
    monkeypatch.setattr(epg, "EPG_RUNS_FILE", str(tmp_path / "runs.json"))
    monkeypatch.setattr(epg, "zap_and_fetch_epg", lambda *a, **k: pytest.fail("zapped"))
    monkeypatch.setitem(epg.epg_cache, "xml", None)
    monkeypatch.setitem(epg.epg_cache, "last_update", 0)
    assert epg.run_epg_update("startup")
    return epg.epg_cache["xml"]


def test_previous_sat_epg_kept_when_peer_has_none(peers, sat_store, monkeypatch, tmp_path):
    make, configure = peers
    wien = make("wien")
    wien.epg_empty = True
    configure("iptv", [(wien, "")])
    now = int(time.time())
    epg.store_sat_events({SAT_REF.rstrip("/"): [
        {"begin_timestamp": now, "duration_sec": 600, "title": "Earlier Show"}]})
    monkeypatch.setattr(epg, "_sat_events", {})
    assert "Earlier Show" in _run_iptv_epg(monkeypatch, tmp_path)
    assert wien.epg_requests


def test_sat_epg_from_peer_merged_for_iptv_node(peers, sat_store, monkeypatch, tmp_path):
    make, configure = peers
    wien = make("wien")
    configure("iptv", [(wien, "")])
    xml = _run_iptv_epg(monkeypatch, tmp_path)
    assert wien.epg_requests == [{"refs": [SAT_REF.rstrip("/")]}]
    assert "Peer Show" in json.dumps(epg.sat_events_for({SAT_REF.rstrip("/")}))
    assert "Peer Show" in xml and 'channel="' + SAT_REF.replace(":", "_") in xml


def test_peer_epg_endpoint_requires_token(server, peers, monkeypatch):
    _, configure = peers
    configure("both", [])
    now = int(time.time())
    monkeypatch.setattr(epg, "_sat_events", {SAT_REF: [
        {"begin_timestamp": now, "duration_sec": 60, "title": "Live", "sref": SAT_REF},
        {"begin_timestamp": now - 7200, "duration_sec": 60, "title": "Old"}]})

    def post(headers):
        request = urllib.request.Request(
            server + "/api/node/epg", data=json.dumps({"refs": [SAT_REF]}).encode(),
            method="POST", headers={"Content-Type": "application/json", **headers})
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, None

    assert post({})[0] == 401
    status, body = post({"Authorization": "Bearer " + TOKEN})
    assert status == 200
    assert [ev["title"] for ev in body["events"][SAT_REF]] == ["Live"]
    assert "sref" not in body["events"][SAT_REF][0]
