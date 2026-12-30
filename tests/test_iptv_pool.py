"""Per-account IPTV connection pool, limit enforcement and metrics (v9.8)."""
import http.server as http_server
import json
import threading
import urllib.error
import urllib.parse
import urllib.request

import pytest

from conftest import http
from e2proxy import iptv_pool

LIMITED = {"id": "p1", "max_connections": 1}


@pytest.fixture(autouse=True)
def clean_pool():
    def reset():
        with iptv_pool._cond:
            iptv_pool._leases.clear()
            iptv_pool._counters.clear()
            iptv_pool._accounts.clear()
    reset()
    yield
    reset()


@pytest.mark.parametrize("value, limit", [(None, None), (0, None), (True, None), ("2", None),
                                          (101, None), (1, 1), (100, 100)])
def test_limit_of_accepts_only_valid_values(value, limit):
    assert iptv_pool.limit_of({"id": "p", "max_connections": value}) == limit


def test_limit_refuses_other_channel_and_counts():
    lease = iptv_pool.acquire(LIMITED, "live:p1:1", "live", wait=0)
    with pytest.raises(iptv_pool.LimitReached) as error:
        iptv_pool.acquire(LIMITED, "live:p1:2", "live", wait=0)
    assert error.value.status == 503 and "(1/1)" in str(error.value)
    lease.release()
    iptv_pool.acquire(LIMITED, "live:p1:2", "live", wait=0).release()
    assert iptv_pool._counters["p1"] == {"opened": 2, "rejected_limit": 1}
    assert iptv_pool.active_count("p1") == 0


def test_unlimited_provider_is_only_counted():
    leases = [iptv_pool.acquire({"id": "p2"}, f"live:p2:{i}", "live", wait=0) for i in range(5)]
    assert iptv_pool.active_count("p2") == 5
    for lease in leases:
        lease.release()


def test_waiting_request_gets_released_slot():
    lease = iptv_pool.acquire(LIMITED, "live:p1:1", "live", wait=0)
    threading.Timer(0.1, lease.release).start()
    iptv_pool.acquire(LIMITED, "live:p1:2", "live", wait=2).release()


def test_same_file_with_cancel_is_preempted():
    cancelled = []

    def cancel():
        cancelled.append(True)
        threading.Timer(0.05, old.release).start()

    old = iptv_pool.acquire(LIMITED, "vod:1", "movie", wait=0, cancel=cancel)
    iptv_pool.acquire(LIMITED, "vod:1", "movie", wait=2).release()
    assert cancelled == [True]


@pytest.fixture
def provider(monkeypatch, tmp_path):
    from e2proxy import http_proxy, iptv, iptv_catalog, node

    monkeypatch.setattr(iptv, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(iptv, "SETTINGS_FILE", str(tmp_path / "iptv.json"))
    monkeypatch.setattr(node, "has_sat", lambda: False)  # IPTV-only node: no SAT fallback
    release = threading.Event()
    opened = []

    class Provider(http_server.BaseHTTPRequestHandler):
        def do_GET(self):
            opened.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "video/mp2t")
            self.end_headers()
            try:
                while not release.wait(0.02):
                    self.wfile.write(b"G" * 65536)
            except OSError:
                pass

        def log_message(self, *args):
            pass

    srv = http_server.ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    account = {"name": "Limited", "url": f"http://127.0.0.1:{srv.server_port}",
               "username": "u", "password": "secret", "stream": True, "max_connections": 1}
    pid = iptv.save_provider(type("Request", (), {"data": account})())["provider"]["id"]
    with iptv_catalog._db() as db:
        for item in ("1", "2"):
            db.execute("INSERT INTO items VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       (pid, "live", item, "Ch " + item, "", "", "ts", "ch " + item))
    monkeypatch.setattr(http_proxy, "get_favorites", lambda: [
        {"ref": f"1:0:1:{item}:", "sources": [f"iptv:{pid}:{item}"], "name": "Ch " + item}
        for item in ("1", "2")])
    yield pid, opened
    release.set()
    srv.shutdown()
    srv.server_close()


def _open(server, pid, item):
    url = server + "/stream?ref=" + urllib.parse.quote(f"1:0:1:{item}:", safe="") + "&profile=jellyfin"
    request = urllib.request.Request(url, headers={"User-Agent": "Jellyfin-Server/10.10"})
    return urllib.request.urlopen(request, timeout=10)


def test_account_limit_shares_channel_and_rejects_other(server, provider):
    pid, opened = provider
    first = _open(server, pid, "1")
    second = _open(server, pid, "1")
    try:
        assert first.read(188) == b"G" * 188 and second.read(188) == b"G" * 188
        with pytest.raises(urllib.error.HTTPError) as error:
            _open(server, pid, "2")
        assert error.value.code == 503
        assert b"connection limit reached (1/1)" in error.value.read()
        assert len(opened) == 1 and "secret" not in json.dumps(
            json.loads(http(server + "/api/iptv/connections?account=0")[1]))
        data = json.loads(http(server + "/api/iptv/connections?account=0")[1])
        row = next(p for p in data["providers"] if p["id"] == pid)
        assert row["limit"] == 1 and row["active"] == 1
        assert row["counters"]["rejected_limit"] == 1 and row["counters"]["opened"] == 1
        connection = row["connections"][0]
        assert connection["kind"] == "live" and connection["item"] == "1"
        assert [c["app"] for c in connection["consumers"]] == ["jellyfin", "jellyfin"]
        status, text = http(server + "/api/iptv/connections?account=0&format=prometheus")
        assert status == 200
        assert f'e2proxy_iptv_connections{{node="{data["node"]}",provider="{pid}"}} 1' in text
        assert f'provider="{pid}",result="rejected_limit"}} 1' in text
    finally:
        first.close()
        second.close()


def test_stream_list_shows_viewers_and_stop_frees_the_account(server, provider):
    """WebUI reset: a stuck IPTV stream is listed with its viewers and can be stopped."""
    pid, _opened = provider
    first = _open(server, pid, "1")
    try:
        assert first.read(188) == b"G" * 188
        status, text = http(server + "/api/iptv/streams")
        assert status == 200 and "secret" not in text
        [row] = json.loads(text)["streams"]
        assert row["name"] == "Ch 1" and row["kind"] == "live" and row["provider"] == "Limited"
        assert row["stoppable"] and row["clients"][0]["app"] == "jellyfin"
        assert http(server + "/api/iptv/streams/stop", "POST", {"id": row["id"]})[0] == 200
        with pytest.raises(Exception):  # noqa: B017 - connection ends (EOF or reset)
            while first.read(65536):
                pass
            raise EOFError
        second = _open(server, pid, "2")
        assert second.read(188) == b"G" * 188
        second.close()
        assert http(server + "/api/iptv/streams/stop", "POST", {"id": row["id"]})[0] == 404
    finally:
        first.close()


def test_provider_connection_limit_validation(monkeypatch, tmp_path):
    from e2proxy import iptv

    monkeypatch.setattr(iptv, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(iptv, "SETTINGS_FILE", str(tmp_path / "iptv.json"))

    def save(**fields):
        data = {"name": "P", "url": "http://provider.invalid", "username": "u",
                "password": "p", **fields}
        return iptv.save_provider(type("Request", (), {"data": data})())

    saved = save(max_connections=2)["provider"]
    assert saved["max_connections"] == 2
    for value in (101, True, "2", -1):
        result = save(id=saved["id"], max_connections=value)
        assert isinstance(result, tuple) and result[1] == 400
    for value in ("", 0, None):
        assert save(id=saved["id"], max_connections=value)["provider"].get("max_connections") is None


def test_stream_of_the_old_access_does_not_block_the_renewal():
    old = iptv_pool.acquire({**LIMITED, "username": "old"}, "live:p1:1", "live", wait=0)
    new = iptv_pool.acquire({**LIMITED, "username": "new"}, "live:p1:2", "live", wait=0)
    with pytest.raises(iptv_pool.LimitReached):
        iptv_pool.acquire({**LIMITED, "username": "new"}, "live:p1:3", "live", wait=0)
    old.release()
    new.release()
