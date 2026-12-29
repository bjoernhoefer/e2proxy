"""Node identity, role, peer token and peer checks."""
import http.server as http_server
import json
import threading
import urllib.error

import pytest

from conftest import http
from e2proxy import node

TOKEN = "t" * 40


@pytest.fixture
def node_dir(monkeypatch, tmp_path):
    monkeypatch.delenv("E2PROXY_NODE_TOKEN", raising=False)
    monkeypatch.setattr(node, "DATA_DIR", str(tmp_path))
    node._cache.update(mtime=None, data=None)
    return tmp_path


def test_defaults_without_file(node_dir):
    assert node.role() == "both" and node.has_sat() and node.has_iptv()
    assert node.site_for_ip("192.168.88.10") == ""


def test_settings_roundtrip_token_is_write_only(server, node_dir):
    path = server + "/api/node/settings"
    data = {"id": "wien", "site": "wien", "role": "sat", "token": TOKEN,
            "peers": [{"id": "vm", "site": "azure", "url": "http://10.203.20.1:8888/"}],
            "sites": {"wien": ["192.168.88.0/24", "10.203.20.2"], "pc": "192.168.188.0/24"}}
    status, body = http(path, "POST", data)
    result = json.loads(body)
    assert status == 200 and result["restart_required"]
    assert result["settings"]["has_token"] and result["settings"]["peers"][0]["url"] == "http://10.203.20.1:8888"
    stored = node_dir / "node.json"
    assert stored.stat().st_mode & 0o777 == 0o600
    assert json.loads(stored.read_text())["token"] == TOKEN
    for text in (body, http(path)[1]):
        assert TOKEN not in text
    assert node.role() == "sat" and node.has_sat() and not node.has_iptv()
    assert node.site_for_ip("192.168.188.13") == "pc"
    assert node.site_for_ip("10.203.20.2") == "wien" and node.site_for_ip("8.8.8.8") == ""
    # saving without token keeps it; clear_token removes it
    assert http(path, "POST", {"role": "sat"})[0] == 200
    assert not json.loads(http(path, "POST", {"role": "sat"})[1])["restart_required"]
    assert node.token() == TOKEN
    assert http(path, "POST", {"clear_token": True})[0] == 200
    assert node.token() == ""


@pytest.mark.parametrize("data", [
    {"id": "Bad Id"}, {"site": "x" * 40}, {"role": "tv"},
    {"peers": [{"id": "a", "url": "ftp://host"}]},
    {"peers": [{"id": "a", "url": "http://user:pw@host"}]},
    {"peers": [{"id": "a", "url": "http://h"}, {"id": "a", "url": "http://h2"}]},
    {"id": "self", "peers": [{"id": "self", "url": "http://h"}]},
    {"peers": [{"id": f"p{i}", "url": "http://h"} for i in range(17)]},
    {"sites": {"wien": ["not-a-net"]}}, {"sites": {"wien": ["10.0.0.0/8"] * 33}},
    {"token": "short"}, {"token": "x" * 40 + "\n"},
    {"iptv_relay": "on"}, {"iptv_relay_fallback": "sat"}, {"iptv_relay": None},
    {"iptv_routes": ["wien"]}, {"iptv_routes": {"p1": "Not a slug!"}}, {"iptv_routes": {"p/1": "wien"}},
    {"iptv_routes": {"p1": "wien"}},  # no such peer
])
def test_invalid_settings_rejected(server, node_dir, data):
    assert http(server + "/api/node/settings", "POST", data)[0] == 400
    assert not (node_dir / "node.json").exists()


def test_settings_require_private_direct_client(server, node_dir):
    import urllib.request
    request = urllib.request.Request(server + "/api/node/settings",
                                     headers={"X-Forwarded-For": "203.0.113.9"})
    try:
        urllib.request.urlopen(request, timeout=5)
        status = 200
    except urllib.error.HTTPError as error:
        status = error.code
    assert status == 403


def test_env_token_overrides_file(server, node_dir, monkeypatch):
    http(server + "/api/node/settings", "POST", {"token": TOKEN})
    monkeypatch.setenv("E2PROXY_NODE_TOKEN", "e" * 40)
    assert node.token() == "e" * 40
    settings = json.loads(http(server + "/api/node/settings")[1])["settings"]
    assert settings["token_from_env"] and "e" * 40 not in json.dumps(settings)


def test_info_requires_peer_token(server, node_dir, monkeypatch):
    import urllib.request
    url = server + "/api/node/info"
    assert http(url)[0] == 401
    monkeypatch.setenv("E2PROXY_NODE_TOKEN", TOKEN)
    for value, expected in (("Bearer " + "x" * 40, 401), ("Bearer " + TOKEN, 200)):
        request = urllib.request.Request(url, headers={"Authorization": value})
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                status, body = response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            status, body = error.code, None
        assert status == expected
    assert body["role"] == "both" and "version" in body and "token" not in body
    assert set(node.CAPABILITIES) == set(body["capabilities"])


def test_peer_check_reports_status(server, node_dir, monkeypatch):
    class Peer(http_server.BaseHTTPRequestHandler):
        def do_GET(self):
            ok = self.headers.get("Authorization") == "Bearer " + TOKEN
            self.send_response(200 if ok else 401)
            self.end_headers()
            self.wfile.write(json.dumps({"id": "vm", "site": "azure", "role": "iptv",
                                         "version": "9.2"}).encode())

        def log_message(self, *args):
            pass

    srv = http_server.ThreadingHTTPServer(("127.0.0.1", 0), Peer)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{srv.server_port}"
        http(server + "/api/node/settings", "POST", {"token": TOKEN, "peers": [
            {"id": "vm", "site": "azure", "url": url},
            {"id": "other", "site": "", "url": url},
            {"id": "gone", "site": "", "url": "http://127.0.0.1:9"}]})
        peers = {p["id"]: p for p in json.loads(http(server + "/api/node/peers")[1])["peers"]}
        assert peers["vm"]["status"] == "ok" and peers["vm"]["role"] == "iptv"
        assert peers["other"]["status"] == "id_mismatch"
        assert peers["gone"]["status"] == "unreachable"
        monkeypatch.setenv("E2PROXY_NODE_TOKEN", "w" * 40)
        peers = json.loads(http(server + "/api/node/peers")[1])["peers"]
        assert peers[0]["status"] == "unauthorized"
    finally:
        srv.shutdown()
        srv.server_close()


def test_health_reports_node(server, node_dir):
    http(server + "/api/node/settings", "POST", {"id": "wien", "site": "wien", "role": "iptv"})
    assert json.loads(http(server + "/api/health")[1])["node"] == {
        "id": "wien", "site": "wien", "role": "iptv"}


def test_sat_role_disables_vod_jobs(monkeypatch):
    from e2proxy import http_proxy, iptv_vod
    monkeypatch.setattr(node, "role", lambda: "sat")
    started = []
    monkeypatch.setattr(iptv_vod.threading, "Thread", lambda *a, **k: started.append(k))
    iptv_vod._start()
    assert not started and http_proxy.node is node


@pytest.mark.parametrize("role,hidden,shown", [
    ("sat", "role-iptv", "role-sat"), ("iptv", "role-sat", "role-iptv")])
def test_webui_hides_sections_of_other_role(server, node_dir, role, hidden, shown):
    http(server + "/api/node/settings", "POST", {"role": role})
    main, settings = http(server + "/")[1], http(server + "/settings")[1]
    assert f'<body data-role="{role}">' in main and 'rx-bar role-sat' in main
    assert 'card role-sat' in settings
    assert f'body[data-role="{role}"] .{hidden}' in settings
    assert f'body[data-role="{role}"] .{shown}' not in settings
    nav = http(server + "/iptv?tab=logos")[1]
    assert 'btn role-iptv" href="/iptv?tab=vod"' in nav


def test_sat_only_iptv_page_opens_favorites(server, node_dir):
    vod = http(server + "/iptv")[1]
    http(server + "/api/node/settings", "POST", {"role": "sat"})
    for tab in ("", "?tab=vod", "?tab=settings"):
        body = http(server + "/iptv" + tab)[1]
        assert body != vod and "xtream-enabled" not in body
    assert http(server + "/iptv?tab=logos")[1] != http(server + "/iptv")[1]
