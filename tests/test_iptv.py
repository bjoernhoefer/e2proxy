"""Xtream account settings and provider authentication."""
import datetime
import http.server as http_server
import json
import threading
import urllib.parse

import pytest

from conftest import http


@pytest.fixture
def iptv_store(monkeypatch, tmp_path):
    from e2proxy import iptv
    monkeypatch.setattr(iptv, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(iptv, "SETTINGS_FILE", str(tmp_path / "iptv.json"))
    return tmp_path / "iptv.json"


def test_settings_roundtrip_and_expiry(server, iptv_store):
    expires = (datetime.date.today() + datetime.timedelta(days=7)).isoformat()
    account = {"url": "https://provider.example", "username": "alice",
               "password": "top-secret", "expires": expires}
    status, body = http(server + "/api/iptv/settings", "POST", account)
    assert status == 200 and json.loads(body)["settings"]["warning"] == "soon"
    assert "top-secret" not in body
    assert iptv_store.stat().st_mode & 0o777 == 0o600
    assert json.loads(iptv_store.read_text())["password"] == "top-secret"
    for path in ("/api/iptv/settings", "/api/config", "/settings"):
        assert "top-secret" not in http(server + path)[1]
    account.update(password="", expires=(datetime.date.today() - datetime.timedelta(days=1)).isoformat())
    status, body = http(server + "/api/iptv/settings", "POST", account)
    assert status == 200 and json.loads(body)["settings"]["warning"] == "expired"
    assert json.loads(iptv_store.read_text())["password"] == "top-secret"
    assert http(server + "/api/iptv/settings", "DELETE")[0] == 200
    assert not iptv_store.exists()
    assert not json.loads(http(server + "/api/iptv/settings")[1])["has_password"]


@pytest.mark.parametrize("changes", [
    {"url": "https://user:pass@example.com"}, {"url": "file:///etc/passwd"},
    {"url": "https://example.com?password=x"}, {"expires": "2026-02-31"},
    {"username": ""}, {"password": 42},
])
def test_invalid_settings_are_rejected(server, iptv_store, changes):
    account = {"url": "https://provider.example", "username": "alice",
               "password": "secret", "expires": ""}
    account.update(changes)
    assert http(server + "/api/iptv/settings", "POST", account)[0] == 400
    assert not iptv_store.exists()


def test_server_change_requires_password(server, iptv_store):
    account = {"url": "https://provider.example", "username": "alice", "password": "secret"}
    assert http(server + "/api/iptv/settings", "POST", account)[0] == 200
    account.update(url="https://other.example", password="")
    assert http(server + "/api/iptv/settings", "POST", account)[0] == 400
    assert json.loads(iptv_store.read_text())["url"] == "https://provider.example"


def test_connection_uses_saved_credentials_and_rejects_redirects(server, iptv_store):
    requests = []

    class Provider(http_server.BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            if self.path.startswith("/redirect/"):
                self.send_response(302)
                self.send_header("Location", "/other")
                self.end_headers()
                return
            payload = json.dumps({"user_info": {"auth": 1}}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, fmt, *args):
            pass

    provider = http_server.ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=provider.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{provider.server_port}"
        account = {"url": base, "username": "a+b", "password": "p&x"}
        assert http(server + "/api/iptv/settings", "POST", account)[0] == 200
        assert json.loads(http(server + "/api/iptv/test", "POST", {})[1])["ok"]
        parsed = urllib.parse.urlsplit(requests[0])
        assert parsed.path == "/player_api.php"
        assert urllib.parse.parse_qs(parsed.query) == {"username": ["a+b"], "password": ["p&x"]}
        account["url"] = base + "/redirect"
        assert http(server + "/api/iptv/settings", "POST", account)[0] == 200
        assert http(server + "/api/iptv/test", "POST", {})[0] == 502
        assert len(requests) == 2
    finally:
        provider.shutdown()
        provider.server_close()
        thread.join()
