"""Node-local IPTV server failover and request-derived proxy host (v9.7)."""
import json
import os

import pytest

from e2proxy import config, iptv_servers, iptv_stream


@pytest.fixture
def state(monkeypatch, tmp_path):
    monkeypatch.setattr(iptv_servers, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(iptv_servers, "_state", {"loaded": False, "servers": {}})
    return tmp_path


PROVIDER = {"id": "legacy", "url": "http://pro.example", "urls": ["http://pro.example", "http://alt.example"],
            "jellyfin_url": "http://apps.example/", "username": "u", "password": "p"}


def _opener(results, calls):
    def opener(url):
        calls.append(url)
        outcome = results[url.split("/live", 1)[0]]
        if isinstance(outcome, int):
            raise iptv_stream.StreamOpenError(f"HTTP {outcome}", status=outcome)
        return outcome
    return opener


def test_fails_over_across_urls_and_jellyfin_url_and_remembers_locally(state):
    calls = []
    results = {"http://pro.example": 511, "http://alt.example": 403, "http://apps.example": "ok"}
    assert iptv_servers.open_with_failover(PROVIDER, "/live/u/p/1.ts", _opener(results, calls)) == "ok"
    assert [c.split("/live")[0] for c in calls] == ["http://pro.example", "http://alt.example",
                                                     "http://apps.example"]
    stored = state / "iptv_servers.json"
    assert json.loads(stored.read_text()) == {"legacy": "http://apps.example"}
    assert stored.stat().st_mode & 0o777 == 0o600

    calls.clear()
    iptv_servers._state.update(loaded=False, servers={})  # simulate restart
    assert iptv_servers.open_with_failover(PROVIDER, "/live/u/p/1.ts", _opener(results, calls)) == "ok"
    assert len(calls) == 1 and calls[0].startswith("http://apps.example")


def test_unknown_remembered_server_is_ignored(state):
    (state / "iptv_servers.json").write_text(json.dumps({"legacy": "http://removed.example"}))
    assert iptv_servers.candidates(PROVIDER)[0] == "http://pro.example"


def test_throttling_does_not_hammer_other_servers(state):
    calls = []
    results = {"http://pro.example": 429, "http://alt.example": "ok", "http://apps.example": "ok"}
    with pytest.raises(iptv_stream.StreamOpenError) as error:
        iptv_servers.open_with_failover(PROVIDER, "/live/x", _opener(results, calls))
    assert error.value.status == 429 and len(calls) == 1
    assert not os.path.exists(state / "iptv_servers.json")


def test_last_error_is_reported_when_every_server_fails(state):
    calls = []
    results = {"http://pro.example": 511, "http://alt.example": 403, "http://apps.example": 503}
    with pytest.raises(iptv_stream.StreamOpenError) as error:
        iptv_servers.open_with_failover(PROVIDER, "/live/x", _opener(results, calls))
    assert error.value.status == 503 and len(calls) == 3


def test_live_proxy_uses_failover(state, monkeypatch):
    from e2proxy import http_proxy

    class Response:
        headers = {"Content-Type": "video/mp2t"}
        sent = False

        def read1(self, size):
            if Response.sent:
                return b""
            Response.sent = True
            return b"ts"

        read = read1

        def close(self):
            pass

    tried = []

    def open_stream(url, user_agent, **kwargs):
        tried.append(url)
        if url.startswith("http://pro.example"):
            raise iptv_stream.StreamOpenError("HTTP 511", status=511)
        return Response()

    class Handler:
        client_address = ("127.0.0.1", 0)
        headers = {"User-Agent": "test"}

        def __init__(self):
            self.status = None
            self.wfile = type("W", (), {"data": bytearray(),
                                        "write": lambda s, d: s.data.extend(d)})()

        def send_response(self, status):
            self.status = status

        def send_header(self, *args):
            pass

        def end_headers(self):
            pass

    monkeypatch.setattr(iptv_stream, "open_stream", open_stream)
    handler = Handler()
    assert http_proxy._proxy_iptv_stream(handler, "legacy", "77", PROVIDER, {"extension": "ts"}, None)
    assert handler.status == 200
    assert [url.split("/live")[0] for url in tried] == ["http://pro.example", "http://alt.example"]


@pytest.mark.parametrize("header,forwarded,expected", [
    ("192.168.200.2:8888", False, "192.168.200.2"),
    ("10.203.30.1:8888", False, "10.203.30.1"),
    ("[fd00::5]:8888", False, "[fd00::5]"),
    ("192.168.200.2:8888", True, None),
    ("192.168.200.2:9999", False, None),
    ("192.168.200.2", False, None),
    ("127.0.0.1:8888", False, None),
    ("8.8.8.8:8888", False, None),
    ("evil.example:8888", False, None),
    ("", False, None),
])
def test_request_host_only_accepts_private_ip_on_proxy_port(monkeypatch, header, forwarded, expected):
    monkeypatch.setattr(config, "get_proxy_port", lambda: 8888)
    assert config.request_host_from_header(header, forwarded) == expected


def test_proxy_host_follows_request_and_falls_back(monkeypatch):
    monkeypatch.setattr(config, "get_config", lambda: {"proxy_host": "192.168.88.67"})
    try:
        config.set_request_host("192.168.201.2")
        assert config.get_proxy_host() == "192.168.201.2"
        assert config.get_configured_proxy_host() == "192.168.88.67"
    finally:
        config.set_request_host(None)
    assert config.get_proxy_host() == "192.168.88.67"


def test_playlist_uses_private_host_of_request(server, monkeypatch):
    import http.client
    import urllib.parse

    port = urllib.parse.urlsplit(server).port
    monkeypatch.setattr(config, "get_proxy_port", lambda: port)

    def fetch(headers):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.request("GET", "/playlist.m3u", headers=headers)
        body = conn.getresponse().read().decode()
        conn.close()
        return body.splitlines()[0]

    assert "//192.168.201.2:" in fetch({"Host": f"192.168.201.2:{port}"})
    forwarded = fetch({"Host": f"192.168.201.2:{port}", "X-Forwarded-For": "1.2.3.4"})
    assert "192.168.201.2" not in forwarded
    assert "192.168.201.2" not in fetch({"Host": f"127.0.0.1:{port}"})
