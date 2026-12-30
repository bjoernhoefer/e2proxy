"""Xtream account settings and provider authentication."""
import datetime
import http.server as http_server
import io
import json
import os
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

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
    assert json.loads(iptv_store.read_text())["providers"][0]["password"] == "top-secret"
    for path in ("/api/iptv/settings", "/api/config", "/settings"):
        assert "top-secret" not in http(server + path)[1]
    account.update(password="", expires=(datetime.date.today() - datetime.timedelta(days=1)).isoformat())
    status, body = http(server + "/api/iptv/settings", "POST", account)
    assert status == 200 and json.loads(body)["settings"]["warning"] == "expired"
    assert json.loads(iptv_store.read_text())["providers"][0]["password"] == "top-secret"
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
    assert json.loads(iptv_store.read_text())["providers"][0]["url"] == "https://provider.example"


def test_provider_urls_switch_and_legacy_migration(server, iptv_store):
    iptv_store.write_text(json.dumps({"url": "https://one.example", "username": "demo",
                                     "password": "secret", "expires": ""}))
    old = json.loads(http(server + "/api/iptv/providers")[1])["providers"][0]
    assert old["urls"] == ["https://one.example"]
    old.update(password="", urls=["https://one.example", "https://two.example"])
    assert http(server + "/api/iptv/providers", "POST", old)[0] == 400
    old["password"] = "secret"
    assert http(server + "/api/iptv/providers", "POST", old)[0] == 200
    old.update(password="", url="https://two.example")
    status, body = http(server + "/api/iptv/providers", "POST", old)
    result = json.loads(body)["provider"]
    assert status == 200 and result["url"] == "https://two.example"
    assert result["urls"] == ["https://one.example", "https://two.example"]
    assert json.loads(iptv_store.read_text())["providers"][0]["password"] == "secret"
    old["urls"] = ["https://one.example"]
    assert http(server + "/api/iptv/providers", "POST", old)[0] == 400
    old["urls"] = ["https://two.example", "https://two.example/"]
    assert http(server + "/api/iptv/providers", "POST", old)[0] == 400
    old["urls"] = ["https://two.example", "https://user:pass@bad.example"]
    assert http(server + "/api/iptv/providers", "POST", old)[0] == 400
    old["urls"] = ["https://two.example"] * 17
    assert http(server + "/api/iptv/providers", "POST", old)[0] == 400
    stored = json.loads(iptv_store.read_text())["providers"][0]
    assert stored["url"] == "https://two.example" and len(stored["urls"]) == 2


def test_shared_gateway_follows_saved_active_provider_server(server, iptv_store):
    from e2proxy import xtream_gateway

    account = {"name": "Shared", "url": "http://one.example",
               "urls": ["http://one.example", "https://two.example"],
               "username": "demo", "password": "secret", "stream": True, "record": True}
    status, body = http(server + "/api/iptv/providers", "POST", account)
    assert status == 200
    account = json.loads(body)["provider"]
    settings = {"enabled": True, "username": "gateway", "password": "gateway-secret",
                "provider_id": account["id"]}
    assert http(server + "/api/xtream/settings", "POST", settings)[0] == 200
    provider = xtream_gateway._provider(settings)
    assert xtream_gateway._media_url(provider, "live", "42", "ts").startswith("http://one.example/live/")
    account.update(url="https://two.example", password="")
    assert http(server + "/api/iptv/providers", "POST", account)[0] == 200
    provider = xtream_gateway._provider(settings)
    assert provider["stream"] and provider["record"]
    assert xtream_gateway._media_url(provider, "live", "42", "ts").startswith("https://two.example/live/")


def test_legacy_migration_multiple_providers_and_roles(server, iptv_store):
    iptv_store.write_text(json.dumps({"url": "https://old.example", "username": "alice",
                                     "password": "old-secret", "expires": ""}))
    old = json.loads(http(server + "/api/iptv/providers")[1])["providers"][0]
    assert old["id"] == "legacy" and old["has_password"]
    assert "old-secret" not in json.dumps(old)
    new = {"name": "Second", "url": "https://second.example", "username": "bob",
           "password": "new-secret", "stream": True, "record": True}
    status, body = http(server + "/api/iptv/providers", "POST", new)
    assert status == 200 and "new-secret" not in body
    second = json.loads(body)["provider"]
    old.update(password="", stream=True, record=False)
    status, _ = http(server + "/api/iptv/providers", "POST", old)
    assert status == 200
    data = json.loads(iptv_store.read_text())["providers"]
    assert len(data) == 2 and data[0]["password"] == "old-secret"
    assert data[0]["stream"] and not data[1]["stream"] and data[1]["record"]
    status, _ = http(server + "/api/iptv/providers", "DELETE", {"id": second["id"]})
    assert status == 200 and len(json.loads(iptv_store.read_text())["providers"]) == 1
    assert http(server + "/api/iptv/providers", "DELETE", {"id": second["id"]})[0] == 404


def test_legacy_api_does_not_remove_other_providers(server, iptv_store):
    for name in ("One", "Two"):
        data = {"name": name, "url": "https://provider.example", "username": name,
                "password": name + "-secret", "stream": False, "record": False}
        assert http(server + "/api/iptv/providers", "POST", data)[0] == 200
    assert http(server + "/api/iptv/settings", "DELETE")[0] == 200
    remaining = json.loads(http(server + "/api/iptv/providers")[1])["providers"]
    assert [p["name"] for p in remaining] == ["Two"]


def test_provider_catalog_limit_is_bounded_and_persisted(server, iptv_store):
    data = {"name": "Large", "url": "https://provider.example", "username": "demo",
            "password": "secret"}
    status, body = http(server + "/api/iptv/providers", "POST", data)
    assert status == 200
    provider = json.loads(body)["provider"]
    assert provider["catalog_limits_mb"] == {"live": 48, "movies": 48, "series": 48}
    limits = {"live": 32, "movies": 128, "series": 256}
    data.update(id=provider["id"], password="", catalog_limits_mb=limits)
    status, body = http(server + "/api/iptv/providers", "POST", data)
    assert status == 200
    provider = json.loads(body)["provider"]
    assert provider["catalog_limits_mb"] == limits
    assert json.loads(iptv_store.read_text())["providers"][0]["catalog_limits_mb"] == limits
    for invalid in (0, 257, True, 1.5, "32"):
        data["catalog_limits_mb"] = {**limits, "movies": invalid}
        assert http(server + "/api/iptv/providers", "POST", data)[0] == 400
    for invalid in ({}, {"live": 1, "movies": 1, "series": 1, "other": 1}, [], None):
        data["catalog_limits_mb"] = invalid
        assert http(server + "/api/iptv/providers", "POST", data)[0] == 400


def test_legacy_catalog_limit_migrates_independently_for_each_provider(server, iptv_store):
    iptv_store.write_text(json.dumps({"providers": [
        {"id": "one", "name": "One", "url": "https://example.test",
         "username": "u", "password": "p", "catalog_limit_mb": 80},
        {"id": "two", "name": "Two", "url": "https://example.test",
         "username": "u", "password": "p", "catalog_limit_mb": 32}]}))
    _, body = http(server + "/api/iptv/providers")
    one, two = json.loads(body)["providers"]
    assert one["catalog_limits_mb"] == {"live": 80, "movies": 80, "series": 80}
    assert two["catalog_limits_mb"] == {"live": 32, "movies": 32, "series": 32}
    one.update(password="", catalog_limits_mb={"live": 25, "movies": 90, "series": 90})
    assert http(server + "/api/iptv/providers", "POST", one)[0] == 200
    _, body = http(server + "/api/iptv/providers")
    one, two = json.loads(body)["providers"]
    assert one["catalog_limits_mb"] == {"live": 25, "movies": 90, "series": 90}
    assert two["catalog_limits_mb"] == {"live": 32, "movies": 32, "series": 32}


def test_provider_schema_notes_are_isolated_and_survive_provider_edits(server, iptv_store):
    account = {"name": "One", "url": "https://example.test", "username": "u", "password": "p"}
    _, body = http(server + "/api/iptv/providers", "POST", account)
    one = json.loads(body)["provider"]["id"]
    _, body = http(server + "/api/iptv/providers", "POST", {**account, "name": "Two"})
    two = json.loads(body)["provider"]["id"]
    assert http(server + "/api/iptv/providers/schema", "POST",
                {"id": one, "schema_notes": "live: stream_id, name"})[0] == 200
    for bad in (None, {}, "x" * 8193):
        assert http(server + "/api/iptv/providers/schema", "POST",
                    {"id": one, "schema_notes": bad})[0] == 400
    assert http(server + "/api/iptv/providers/schema", "POST",
                {"id": "missing", "schema_notes": "x"})[0] == 404
    assert http(server + "/api/iptv/providers", "POST",
                {**account, "id": one, "password": ""})[0] == 200
    _, body = http(server + "/api/iptv/providers")
    providers = {p["id"]: p for p in json.loads(body)["providers"]}
    assert providers[one]["schema_notes"] == "live: stream_id, name"
    assert providers[two]["schema_notes"] == ""


def test_catalogue_urls_and_bounded_downloads(server, iptv_store, monkeypatch, caplog):
    import gzip
    import urllib.request

    from e2proxy import extensions, iptv_catalog
    cleanup_started = threading.Event()
    allow_cleanup = threading.Event()
    cleanup_finished = threading.Event()

    class DelayedFileResponse(extensions.FileResponse):
        def __init__(self, path, filename, cleanup):
            def finish():
                cleanup_started.set()
                try:
                    allow_cleanup.wait(5)
                finally:
                    cleanup()
                    cleanup_finished.set()

            super().__init__(path, filename, finish)

    monkeypatch.setattr(extensions, "FileResponse", DelayedFileResponse)
    payloads = {"get_live_streams": b'[{"stream_id":1}]',
                "get_vod_streams": b'[{"stream_id":2}]',
                "get_series": b'[{"series_id":3}]'}
    epg = b'<!DOCTYPE tv [<!ENTITY x "x">]><tv><programme>&x;</programme></tv>'
    observed = []

    class Provider(http_server.BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
            query = urllib.parse.parse_qs(parsed.query)
            observed.append((parsed.path, query))
            if parsed.path == "/xmltv.php":
                body = gzip.compress(epg)
            else:
                body = payloads[query["action"][0]]
            self.send_response(200)
            if parsed.path == "/xmltv.php":
                self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):
            pass

    provider = http_server.ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=provider.serve_forever, daemon=True)
    thread.start()
    try:
        account = {"name": "Demo", "url": f"http://127.0.0.1:{provider.server_port}",
                   "username": "demo user", "password": "top-secret&special"}
        _, body = http(server + "/api/iptv/providers", "POST", account)
        provider_id = json.loads(body)["provider"]["id"]
        kinds = {"live": "get_live_streams", "movies": "get_vod_streams", "series": "get_series", "epg": None}
        for kind, action in kinds.items():
            cleanup_started.clear()
            cleanup_finished.clear()
            allow_cleanup.clear()
            request = urllib.request.Request(
                server + "/api/iptv/catalog/url",
                data=json.dumps({"id": provider_id, "kind": kind}).encode(),
                headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(request) as response:
                assert response.headers["Cache-Control"] == "no-store"
                parsed = urllib.parse.urlsplit(json.load(response)["url"])
            query = urllib.parse.parse_qs(parsed.query)
            assert query["username"] == ["demo user"] and query["password"] == ["top-secret&special"]
            assert query.get("action") == ([action] if action else None)
            with urllib.request.urlopen(server + f"/api/iptv/catalog/download?id={provider_id}&kind={kind}") as response:
                assert response.headers["Cache-Control"] == "no-store"
                assert "attachment" in response.headers["Content-Disposition"]
                assert response.read() == (payloads[action] if action else epg)
            assert cleanup_started.wait(5)
            assert http(server + f"/api/iptv/catalog/download?id={provider_id}&kind={kind}")[0] == 409
            allow_cleanup.set()
            assert cleanup_finished.wait(5)
        assert not list(iptv_store.parent.glob(".iptv-export-*"))
        assert "top-secret" not in caplog.text
        assert http(server + "/api/iptv/catalog/url", "POST", {"id": provider_id, "kind": "other"})[0] == 400
        assert http(server + "/api/iptv/catalog/url", "POST", {"id": "missing", "kind": "live"})[0] == 404
        monkeypatch.setattr(iptv_catalog, "MAX_RESPONSE", 4)
        status, body = http(server + f"/api/iptv/catalog/download?id={provider_id}&kind=live")
        assert status == 502 and json.loads(body)["reason"] == "catalog_too_large"
        assert not list(iptv_store.parent.glob(".iptv-export-*"))
        assert not iptv_catalog._exporting
        monkeypatch.setattr(iptv_catalog, "MAX_EPG", 4)
        status, body = http(server + f"/api/iptv/catalog/download?id={provider_id}&kind=epg")
        assert status == 502 and json.loads(body)["reason"] == "epg_too_large"
        assert not list(iptv_store.parent.glob(".iptv-export-*"))
        assert not iptv_catalog._exporting
        with monkeypatch.context() as m:
            m.setattr(iptv_catalog, "_exporting", True)
            assert http(server + f"/api/iptv/catalog/download?id={provider_id}&kind=epg")[0] == 409
            assert http(server + "/api/iptv/catalog/inspect", "POST", {"id": provider_id})[0] == 409
    finally:
        allow_cleanup.set()
        if cleanup_started.is_set():
            cleanup_finished.wait(5)
        provider.shutdown()
        provider.server_close()
        thread.join()


def test_catalogue_json_is_decoded_incrementally_with_an_item_bound(monkeypatch):
    from e2proxy import iptv_catalog

    content = '[ \n {"stream_id":"1","name":"News"} ,\n {"stream_id":"2","name":"Sports"} \n]'
    assert [entry for _, entry in iptv_catalog._iter_json_array(io.StringIO(content))] == [
        {"stream_id": "1", "name": "News"}, {"stream_id": "2", "name": "Sports"}]
    monkeypatch.setattr(iptv_catalog, "MAX_ITEM_CHARS", 10)
    with pytest.raises(iptv_catalog.CatalogueError) as error:
        list(iptv_catalog._iter_json_array(io.StringIO(content)))
    assert error.value.reason == "catalog_item_too_large"


def test_catalogue_download_stops_when_declared_size_exceeds_hard_cap(tmp_path, monkeypatch):
    from e2proxy import iptv_catalog

    class Response:
        headers = {"Content-Length": "4096"}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

    class Opener:
        def open(self, request, timeout):
            return Response()

    monkeypatch.setattr(iptv_catalog.urllib.request, "build_opener", lambda *args: Opener())
    with pytest.raises(iptv_catalog.CatalogueError) as error:
        iptv_catalog._download_catalogue(
            {"id": "demo", "url": "https://provider.example", "username": "u", "password": "p"},
            "live", str(tmp_path / "catalog.json"), 1024, lambda count: None)
    assert error.value.reason == "catalog_too_large"
    assert error.value.details == {"limit_bytes": 1024, "declared_bytes": 4096}


def test_catalogue_scratch_database_limit_preserves_previous_cache(
        iptv_store, tmp_path, monkeypatch):
    from e2proxy import iptv_catalog

    provider = {"id": "p"}
    with iptv_catalog._db() as db:
        db.execute("INSERT INTO items VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                   ("p", "live", "old", "Old channel", "", "", "", "old channel"))
    catalogue = tmp_path / "catalog.json"
    catalogue.write_text('[{"stream_id":"new","name":"New channel"}]', encoding="utf-8")
    monkeypatch.setattr(iptv_catalog, "MAX_IMPORT_DB_BYTES", 0)
    with pytest.raises(iptv_catalog.CatalogueError) as error:
        iptv_catalog._import_catalogue_kind(provider, "live", str(catalogue))
    assert error.value.reason == "catalog_storage_too_large"
    with iptv_catalog._db() as db:
        rows = db.execute("SELECT item_id FROM items WHERE provider='p' AND kind='live'").fetchall()
    assert rows == [("old",)]


def test_unknown_provider_is_not_created_or_modified(server, iptv_store):
    data = {"id": "missing", "name": "Missing", "url": "https://provider.example",
            "username": "alice", "password": "secret", "stream": True}
    assert http(server + "/api/iptv/providers", "POST", data)[0] == 404
    assert http(server + "/api/iptv/test", "POST", {"id": "missing"})[0] == 400
    assert not iptv_store.exists()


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
            payload = json.dumps({"user_info": {
                "auth": 1, "username": "private-user", "password": "top-secret",
                "status": "Active", "exp_date": "1893456000", "max_connections": "3",
                "active_cons": "2", "is_trial": "0",
            }, "server_info": {"url": "private-host"}}).encode()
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
        tested = json.loads(http(server + "/api/iptv/test", "POST", {})[1])
        assert tested["ok"]
        assert tested["details"] == {"status": "active", "expires": "2030-01-01",
                                     "max_connections": 3, "active_connections": 2,
                                     "trial": False}
        assert "top-secret" not in json.dumps(tested)
        assert "private-user" not in json.dumps(tested)
        assert "private-host" not in json.dumps(tested)
        parsed = urllib.parse.urlsplit(requests[0])
        assert parsed.path == "/player_api.php"
        assert urllib.parse.parse_qs(parsed.query) == {"username": ["a+b"], "password": ["p&x"]}
        account["url"] = base + "/redirect"
        assert http(server + "/api/iptv/settings", "POST", account)[0] == 200
        assert http(server + "/api/iptv/test", "POST", {})[0] == 502
        assert len(requests) == 2
        account.update(url=base, password="")
        assert http(server + "/api/iptv/settings", "POST", account)[0] == 200
        assert http(server + "/api/iptv/test", "POST", {})[0] == 200
        assert urllib.parse.urlsplit(requests[-1]).path == "/player_api.php"
    finally:
        provider.shutdown()
        provider.server_close()
        thread.join()


def test_provider_details_ignore_untrusted_or_missing_values():
    from e2proxy import iptv

    assert iptv._connection_details({
        "status": "secret-password", "exp_date": "999999999999999999999",
        "max_connections": "secret-password", "active_cons": -1, "is_trial": "maybe",
    }) == {}
    assert iptv._connection_details({}) == {}


@pytest.mark.parametrize(("exception", "reason", "details"), [
    (ValueError("secret-user secret-password"), "invalid_data", {}),
    (urllib.error.HTTPError("https://example.invalid/?password=secret-password", 403,
                            "secret-user", {}, None), "http_error", {"http_status": 403}),
    (urllib.error.URLError(TimeoutError("secret-password")), "timeout", {}),
])
def test_import_failure_reports_phase_without_provider_secrets(iptv_store, tmp_path, monkeypatch,
                                                               caplog, exception, reason, details):
    from e2proxy import iptv_catalog

    provider = {"id": "legacy", "username": "secret-user", "password": "secret-password"}
    iptv_catalog._jobs[provider["id"]] = {"running": True, "ok": None, "completed": []}

    def import_kind(account, kind, path):
        if kind == "movies":
            raise exception
        return 1

    monkeypatch.setattr(iptv_catalog, "_import_catalogue_kind", import_kind)
    monkeypatch.setattr(iptv_catalog, "_same_account", lambda account: True)
    monkeypatch.setattr(iptv_catalog.iptv, "get_provider", lambda ident: provider)
    staged_dir = tmp_path / "staged"
    staged_dir.mkdir()
    staged = {"directory": str(staged_dir), "files": {}, "sizes": {"live": 10},
              "created": time.monotonic(), "account": ("", "", "")}
    for kind in iptv_catalog.KINDS:
        staged["files"][kind] = str(staged_dir / (kind + ".json"))
    with caplog.at_level("INFO", logger="e2proxy"):
        iptv_catalog._run(provider, staged)
    request = type("Request", (), {"arg": lambda self, key: "legacy"})()
    result = iptv_catalog.status(request)
    assert result["result"] is False
    assert result["completed"] == ["live"]
    assert result["stage"] == "movies"
    assert result["reason"] == reason
    assert result["details"] == details
    assert "stage=live items=1" in caplog.text
    assert "stage=movies" in caplog.text and "reason=" + reason in caplog.text
    assert "secret-user" not in caplog.text
    assert "secret-password" not in caplog.text
    assert "secret-password" not in json.dumps(result)


def test_one_click_catalogue_refresh_checks_activity_and_keeps_limits(server, iptv_store, monkeypatch):
    from e2proxy import diag, iptv, iptv_catalog, iptv_vod

    account = {"name": "Test", "url": "https://provider.example",
               "username": "demo", "password": "secret",
               "catalog_limits_mb": {"live": 1, "movies": 1, "series": 1}}
    _, body = http(server + "/api/iptv/providers", "POST", account)
    provider_id = json.loads(body)["provider"]["id"]
    monkeypatch.setattr(diag, "diag_active_streams", lambda: [])
    vod_busy = [False]
    monkeypatch.setattr(iptv_vod, "has_provider_activity", lambda: vod_busy[0])
    details = {}
    monkeypatch.setattr(iptv, "test_connection", lambda request: {"ok": True, "details": details})
    downloads = []
    oversized = [False]
    become_busy = [False]
    leave_window = [False]

    class Clock:
        current = datetime.datetime(2026, 12, 20, 3, 10)

        @classmethod
        def now(cls):
            return cls.current

    def download(provider, kind, path, limit, progress):
        downloads.append(kind)
        payload = json.dumps([{iptv_catalog.KINDS[kind][1]: 1, "name": kind}]).encode()
        with open(path, "wb") as target:
            target.write(payload)
        if become_busy[0] and kind == "series":
            details["active_connections"] = 1
        if leave_window[0] and kind == "series":
            Clock.current = datetime.datetime(2026, 12, 20, 6, 0)
        return 2 * 1024 * 1024 if oversized[0] and kind == "movies" else len(payload)

    monkeypatch.setattr(iptv_catalog, "_download_catalogue", download)
    monkeypatch.setattr(iptv_catalog, "_fetch_epg", lambda provider: (0, 0))

    def update(day=None):
        if day:
            assert iptv_catalog._start_combined_refresh(provider_id, day)["ok"]
        else:
            assert http(server + "/api/iptv/catalog/update", "POST", {"id": provider_id})[0] == 200
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            result = json.loads(http(server + "/api/iptv/catalog/status?id=" + provider_id)[1])
            if not result["running"]:
                return result
            time.sleep(0.02)
        pytest.fail("Catalogue refresh did not finish")

    assert update()["reason"] == "provider_busy_or_unknown"
    assert downloads == []
    details["active_connections"] = 1
    assert update()["reason"] == "provider_busy_or_unknown"
    assert downloads == []
    details["active_connections"] = 0
    vod_busy[0] = True
    assert update()["reason"] == "provider_busy_or_unknown"
    assert downloads == []
    vod_busy[0] = False
    assert update()["result"] is True
    assert downloads == ["live", "movies", "series"]
    assert json.loads(http(server + "/api/iptv/catalog?id=" + provider_id + "&kind=movies")[1])["items"]
    become_busy[0] = True
    assert update()["reason"] == "provider_busy_or_unknown"
    assert json.loads(http(server + "/api/iptv/catalog?id=" + provider_id + "&kind=movies")[1])["items"]
    become_busy[0] = False
    details["active_connections"] = 0
    oversized[0] = True
    result = update()
    assert result["result"] is False and result["reason"] == "catalog_too_large"
    assert json.loads(http(server + "/api/iptv/catalog?id=" + provider_id + "&kind=movies")[1])["items"]
    monkeypatch.setattr(iptv_catalog, "datetime", Clock)
    details["active_connections"] = 1
    assert update("2026-12-20")["reason"] == "provider_busy_or_unknown"
    with iptv_catalog._db() as db:
        assert db.execute("SELECT day FROM refresh_days WHERE provider=?", (provider_id,)).fetchone() is None
    details["active_connections"] = 0
    oversized[0] = False
    leave_window[0] = True
    assert update("2026-12-20")["reason"] == "outside_refresh_window"
    with iptv_catalog._db() as db:
        assert db.execute("SELECT day FROM refresh_days WHERE provider=?", (provider_id,)).fetchone() is None
    leave_window[0] = False
    Clock.current = datetime.datetime(2026, 12, 20, 3, 10)
    assert update("2026-12-20")["result"] is True
    with iptv_catalog._db() as db:
        assert db.execute("SELECT day FROM refresh_days WHERE provider=?", (provider_id,)).fetchone() == (
            "2026-12-20",)


def test_nightly_catalogue_refresh_window_and_node_role(iptv_store, monkeypatch):
    from e2proxy import iptv, iptv_catalog, node

    class Clock:
        current = datetime.datetime(2026, 12, 20, 2, 59)

        @classmethod
        def now(cls):
            return cls.current

    monkeypatch.setattr(iptv_catalog, "datetime", Clock)
    monkeypatch.setattr(node, "has_iptv", lambda: True)
    peers = []
    monkeypatch.setattr(node, "check_peers", lambda: peers)
    monkeypatch.setattr(iptv, "get_providers", lambda: [{"id": "p"}, {"id": "q"}])
    iptv_catalog._scheduled_attempts.clear()
    attempts = []
    monkeypatch.setattr(iptv_catalog, "_start_combined_refresh",
                        lambda provider, day: attempts.append((provider, day)) or {"ok": True})
    iptv_catalog._scheduled_refresh()
    assert not attempts
    Clock.current = datetime.datetime(2026, 12, 20, 3, 0)
    peers.append({"status": "unreachable"})
    iptv_catalog._scheduled_refresh()
    peers[:] = [{"status": "ok", "role": "iptv"}]
    iptv_catalog._scheduled_refresh()
    assert not attempts
    peers[:] = [{"status": "ok", "role": "sat"}]
    iptv_catalog._scheduled_refresh()
    iptv_catalog._scheduled_refresh()
    assert attempts == [("p", "2026-12-20"), ("q", "2026-12-20")]
    with iptv_catalog._db() as db, db:
        db.execute("INSERT INTO refresh_days VALUES (?,?)", ("p", "2026-12-20"))
    iptv_catalog._scheduled_refresh()
    assert attempts[-1][0] == "q"
    Clock.current = datetime.datetime(2026, 12, 20, 6, 0)
    iptv_catalog._scheduled_refresh()
    assert len(attempts) == 3
    monkeypatch.setattr(node, "has_iptv", lambda: False)
    Clock.current = datetime.datetime(2026, 12, 21, 3, 0)
    iptv_catalog._scheduled_refresh()
    assert len(attempts) == 3


def test_catalogue_import_search_and_failed_refresh_preserves_cache(server, iptv_store, monkeypatch):
    import gzip

    from e2proxy import channels, iptv_catalog
    failing = threading.Event()
    epg_override = [None]
    compressed = threading.Event()
    bad_gzip = threading.Event()
    requests = []
    dtd_requests = []

    class Provider(http_server.BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path == "/external.dtd":
                dtd_requests.append(parsed.path)
            query = urllib.parse.parse_qs(parsed.query)
            requests.append(query)
            action = query.get("action", [""])[0]
            if parsed.path == "/xmltv.php":
                payload = epg_override[0] if epg_override[0] is not None else (
                    b'<tv><channel id="at.news"/><channel id="other"/>'
                    b'<programme channel="other" start="20991205120000 +0000" '
                    b'stop="20991205130000 +0000"><title>Other</title></programme>'
                    b'<programme channel="at.news" start="20991205120000 +0000" '
                    b'stop="20991205130000 +0000"><title>News</title></programme></tv>')
                if compressed.is_set():
                    payload = b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x00\xff\xff" if bad_gzip.is_set() else gzip.compress(payload)
            elif failing.is_set():
                payload = b'{"error":"unavailable"}'
            elif action == "get_live_streams":
                payload = json.dumps([{"stream_id": 1, "name": "Österreich Nachrichten",
                                       "epg_channel_id": "at.news", "direct_source": "secret-url"}]).encode()
            elif action == "get_vod_streams":
                payload = json.dumps([{"stream_id": 2, "name": "Film", "container_extension": "mkv"}]).encode()
            else:
                payload = json.dumps([{"series_id": 3, "name": "Serie"}]).encode()
            self.send_response(200)
            if parsed.path == "/xmltv.php" and compressed.is_set():
                self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, fmt, *args):
            pass

    provider = http_server.ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=provider.serve_forever, daemon=True)
    thread.start()
    try:
        account = {"name": "Test", "url": f"http://127.0.0.1:{provider.server_port}",
                   "username": "demo", "password": "top-secret"}
        _, body = http(server + "/api/iptv/providers", "POST", account)
        provider_id = json.loads(body)["provider"]["id"]
        monkeypatch.setitem(channels.channel_cache, "last_update", time.time())
        monkeypatch.setattr(iptv_catalog, "wanted_epg", lambda pid: ({"at.news"}, set()))

        def refresh():
            assert http(server + "/api/iptv/catalog/inspect", "POST", {"id": provider_id})[0] == 200
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                _, result = http(server + "/api/iptv/catalog/status?id=" + provider_id)
                state = json.loads(result)
                if not state["running"]:
                    assert state["result"] is True, state
                    break
                time.sleep(0.02)
            else:
                pytest.fail("Catalogue size check did not finish")
            assert http(server + "/api/iptv/catalog/refresh", "POST", {"id": provider_id})[0] == 200
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                _, result = http(server + "/api/iptv/catalog/status?id=" + provider_id)
                state = json.loads(result)
                if not state["running"]:
                    return state
                time.sleep(0.02)
            pytest.fail("Catalogue import did not finish")

        assert refresh()["result"] is True
        assert channels.channel_cache["last_update"] == 0
        _, body = http(server + f"/api/iptv/catalog?id={provider_id}&kind=live&q=osterreich")
        result = json.loads(body)
        assert result["items"][0]["name"] == "Österreich Nachrichten"
        assert "secret" not in body and "direct_source" not in body
        assert requests[0]["password"] == ["top-secret"]
        _, body = http(server + f"/api/iptv/catalog?id={provider_id}&kind=movies")
        assert json.loads(body)["items"][0]["extension"] == "mkv"
        epg_file = iptv_catalog.epg_path(provider_id)
        with open(epg_file, "rb") as f:
            epg = f.read()
        assert b"<title>News</title>" in epg and b"Other" not in epg
        assert iptv_catalog.load_epg_meta(provider_id)["programme_ids"] == ["at.news"]
        compressed.set()
        assert refresh()["result"] is True
        external_dtd = f"http://127.0.0.1:{provider.server_port}/external.dtd".encode()
        for declaration in (
                b"<!DOCTYPE tv>",
                b'<!DOCTYPE tv SYSTEM "' + external_dtd + b'">',
                b'<!DOCTYPE tv PUBLIC "-//XMLTV//DTD XMLTV 1.0//EN" "' + external_dtd + b'">'):
            epg_override[0] = (b'<?xml version="1.0"?>' + declaration +
                               b'<tv><programme channel="at.news"><title>News</title>'
                               b'</programme></tv>')
            state = refresh()
            assert state["result"] is True, state
            with open(epg_file, "rb") as f:
                assert b"<title>News</title>" in f.read()
        assert not dtd_requests
        epg_override[0] = b"<tv><programme><title><![CDATA[<!DOCTYPE tv>]]></title></programme></tv>"
        assert refresh()["result"] is True
        epg_override[0] = None
        assert refresh()["result"] is True
        for invalid in (b"<tv>", b"<tv/>",
                        b'<!DOCTYPE tv [<!ENTITY x "x">]><tv><programme>&x;</programme></tv>',
                        b'<!DOCTYPE tv [<!ELEMENT tv ANY>]><tv><programme/></tv>',
                        b'<!DOCTYPE tv [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
                        b'<tv><programme>&x;</programme></tv>',
                        b'<!DOCTYPE tv SYSTEM "' + external_dtd + b'">'
                        b'<tv><programme>&unknown;</programme></tv>',
                        '<?xml version="1.0" encoding="UTF-16"?><tv/>'.encode("utf-16")):
            epg_override[0] = invalid
            state = refresh()
            assert state["result"] is False and state["completed"] == ["live", "movies", "series"]
            assert state["stage"] == "epg"
            assert state["reason"] in ("invalid_xml", "empty_epg", "xml_dtd", "invalid_encoding")
            if invalid == b"<tv/>":
                assert state["reason"] == "empty_epg"
            if invalid.startswith(b"<!DOCTYPE tv ["):
                assert state["reason"] == "xml_dtd"
                assert state["details"]["internal_subset"] is True
            with open(epg_file, "rb") as f:
                assert f.read() == epg
        assert not dtd_requests
        epg_override[0] = None
        bad_gzip.set()
        state = refresh()
        assert state["result"] is False and state["reason"] == "invalid_compression"
        with open(epg_file, "rb") as f:
            assert f.read() == epg
        compressed.clear()
        with monkeypatch.context() as m:
            m.setattr(iptv_catalog, "MAX_EPG", 50)
            state = refresh()
            assert state["result"] is False and state["reason"] == "epg_too_large"
            assert state["details"]["limit_bytes"] == 50
            with open(epg_file, "rb") as f:
                assert f.read() == epg
        failing.set()
        state = refresh()
        assert state["result"] is False and state["stage"] == "live"
        assert state["reason"] == "invalid_catalog"
        _, body = http(server + f"/api/iptv/catalog?id={provider_id}&kind=live")
        assert json.loads(body)["items"][0]["id"] == "1"
        assert iptv_catalog._jobs[provider_id]["completed"] == []
    finally:
        provider.shutdown()
        provider.server_close()
        thread.join()


def test_catalogue_size_check_reuses_staged_files_after_limit_change(
        server, iptv_store, monkeypatch):
    from e2proxy import iptv_catalog

    account = {"name": "Large", "url": "https://provider.example", "username": "demo",
               "password": "secret", "catalog_limits_mb": {"live": 1, "movies": 1, "series": 1}}
    status, body = http(server + "/api/iptv/providers", "POST", account)
    assert status == 200
    provider_id = json.loads(body)["provider"]["id"]
    downloaded = []
    imported_kinds = []

    def fake_download(provider, kind, path, byte_limit, progress):
        size = 1024 * 1024 + 8 if kind == "live" else 600 * 1024
        payload = b" " * size + b"[]"
        assert len(payload) <= byte_limit
        with open(path, "wb") as target:
            target.write(payload)
        downloaded.append(kind)
        progress(len(payload))
        return len(payload)

    monkeypatch.setattr(iptv_catalog, "_download_catalogue", fake_download)
    monkeypatch.setattr(iptv_catalog, "_fetch_epg", lambda provider, wanted=None: (0, 0))
    import_kind = iptv_catalog._import_catalogue_kind

    def track_import(provider, kind, path):
        imported_kinds.append(kind)
        iptv_catalog._expire_staged_catalogue(provider_id, staged)
        assert os.path.exists(path)
        return import_kind(provider, kind, path)

    monkeypatch.setattr(iptv_catalog, "_import_catalogue_kind", track_import)

    def wait_for_job():
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            _, body = http(server + f"/api/iptv/catalog/status?id={provider_id}")
            state = json.loads(body)
            if not state["running"]:
                return state
            time.sleep(0.02)
        pytest.fail("Catalogue operation did not finish")

    assert http(server + "/api/iptv/catalog/inspect", "POST", {"id": provider_id})[0] == 200
    measured = wait_for_job()
    assert measured["result"] is True
    assert measured["sizes"]["live"] == 1024 * 1024 + 10
    assert measured["total_bytes"] == sum(measured["sizes"].values())
    assert measured["max_catalog_bytes"] == 256 * 1024 * 1024
    assert downloaded == ["live", "movies", "series"]

    status, body = http(server + "/api/iptv/catalog/refresh", "POST", {"id": provider_id})
    rejected = json.loads(body)
    assert status == 413 and rejected["reason"] == "catalog_too_large"
    assert rejected["exceeded"] == ["live"]
    assert rejected["total_bytes"] == measured["total_bytes"]

    account.update(id=provider_id, password="",
                   catalog_limits_mb={"live": 2, "movies": 1, "series": 1})
    assert http(server + "/api/iptv/providers", "POST", account)[0] == 200
    staged = iptv_catalog._staged_catalogues[provider_id]
    assert http(server + "/api/iptv/catalog/refresh", "POST", {"id": provider_id})[0] == 200
    imported = wait_for_job()
    assert imported["result"] is True
    assert imported["total_bytes"] > 2 * 1024 * 1024
    assert imported_kinds == ["live", "movies", "series"]
    assert downloaded == ["live", "movies", "series"]


def test_imported_live_channels_are_available_without_satellite(iptv_store, monkeypatch):
    from e2proxy import channels, iptv, iptv_catalog

    account = {"name": "Provider", "url": "https://provider.example",
               "username": "demo", "password": "secret", "stream": True}
    provider_id = iptv.save_provider(type("Request", (), {"data": account})())["provider"]["id"]
    with iptv_catalog._db() as db:
        db.execute("INSERT INTO items VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                   (provider_id, "live", "42", "News HD", "3", "news.xml", "ts", "news hd"))
    monkeypatch.setattr(channels, "get_receivers", lambda: [])
    result = channels.fetch_channels_from_receiver()
    assert result == [{"name": "News HD", "ref": f"iptv:{provider_id}:42",
                       "bouquet": "Provider", "source": "iptv", "provider_id": provider_id,
                       "stream_id": "42", "epg_id": "news.xml", "category_id": "3"}]


def test_live_bouquets_use_existing_catalog_and_load_channels_on_demand(server, iptv_store, monkeypatch):
    from e2proxy import channels, iptv, iptv_catalog

    class Provider(http_server.BaseHTTPRequestHandler):
        def do_GET(self):
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            assert query["action"] == ["get_live_categories"]
            payload = json.dumps([
                {"category_id": "3", "category_name": "Nachrichten"},
                {"category_id": "4", "category_name": "Sport"},
            ]).encode()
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
        account = {"name": "Demo", "url": f"http://127.0.0.1:{provider.server_port}",
                   "username": "demo", "password": "top-secret"}
        provider_id = iptv.save_provider(type("Request", (), {"data": account})())["provider"]["id"]
        rows = [(provider_id, "live", str(i), f"News {i:03}", "3", "", "ts", f"news {i:03}")
                for i in range(65)]
        rows.append((provider_id, "live", "sport", "News 000", "4", "", "ts", "news 000"))
        with iptv_catalog._db() as db:
            db.executemany("INSERT INTO items VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
            db.execute("INSERT INTO live_extra_categories VALUES (?, ?, ?)", (provider_id, "4", "0"))
        monkeypatch.setattr(channels, "get_sat_channels", lambda: [
            {"ref": "sat:1", "name": "SAT News", "bouquet": "Free TV"}])

        status, body = http(server + "/api/channel-bouquets?source=iptv")
        overview = json.loads(body)
        assert status == 200 and overview["missing_names"] == [provider_id]
        assert len(overview["bouquets"]) == 2 and "News 000" not in body
        assert http(server + "/api/iptv/bouquets/refresh", "POST", {"id": provider_id})[0] == 200
        overview = json.loads(http(server + "/api/channel-bouquets?source=iptv")[1])
        assert overview["missing_names"] == []
        assert {(g["name"], g["count"]) for g in overview["bouquets"]} == {
            ("Nachrichten", 65), ("Sport", 2)}
        url = server + f"/api/channel-bouquet?source=iptv&id={provider_id}&category=3"
        first = json.loads(http(url)[1])
        second = json.loads(http(url + "&offset=50")[1])
        assert len(first["items"]) == 50 and first["more"] is True
        assert len(second["items"]) == 15 and second["more"] is False
        assert all(item["ref"].startswith(f"iptv:{provider_id}:") for item in first["items"])
        sport = json.loads(http(url.replace("category=3", "category=4"))[1])
        assert {item["ref"] for item in sport["items"]} == {
            f"iptv:{provider_id}:sport", f"iptv:{provider_id}:0"}
        assert http(url + "&offset=-1")[0] == 400
        search = json.loads(http(server + "/api/channel-search?q=News%20000")[1])
        assert len(search["items"]) == 2  # both provider entries remain distinct
        assert "top-secret" not in json.dumps(overview)
        for path in ("/", "/iptv?tab=channels"):
            body = http(server + path)[1]
            assert "News 000" not in body
    finally:
        provider.shutdown()
        provider.server_close()
        thread.join()


def test_import_preserves_multiple_bouquet_memberships(iptv_store, tmp_path):
    from e2proxy import iptv, iptv_catalog
    from e2proxy.extensions import Request

    account = {"name": "Demo", "url": "https://provider.example",
               "username": "demo", "password": "secret"}
    provider_id = iptv.save_provider(Request("POST", "", {}, account, ""))["provider"]["id"]
    path = tmp_path / "live.json"
    path.write_text(json.dumps([
        {"stream_id": 1, "name": "News", "category_id": "3", "category_ids": ["3", "4", "4"]},
        {"stream_id": 2, "name": "Other", "category_ids": ["4", "5"]},
    ]))
    assert iptv_catalog._import_catalogue_kind(iptv.get_provider(provider_id), "live", str(path)) == 2
    with iptv_catalog._db() as db:
        assert db.execute("SELECT item_id,category FROM items ORDER BY item_id").fetchall() == [
            ("1", "3"), ("2", "4")]
        assert db.execute("SELECT item_id,category_id FROM live_extra_categories ORDER BY item_id").fetchall() == [
            ("1", "4"), ("2", "5")]


def test_failed_bouquet_refresh_preserves_cached_names(iptv_store, monkeypatch):
    from e2proxy import iptv, iptv_catalog
    from e2proxy.extensions import Request

    account = {"name": "Demo", "url": "https://provider.example",
               "username": "demo", "password": "secret"}
    provider_id = iptv.save_provider(Request("POST", "", {}, account, ""))["provider"]["id"]
    with iptv_catalog._db() as db:
        db.execute("INSERT INTO live_categories VALUES (?, ?, ?)", (provider_id, "3", "Nachrichten"))

    class Opener:
        def open(self, request, timeout):
            return io.BytesIO(b"[]")

    monkeypatch.setattr(iptv_catalog.urllib.request, "build_opener", lambda *_: Opener())
    response, status = iptv_catalog.refresh_live_bouquets(
        Request("POST", "", {}, {"id": provider_id}, ""))
    assert status == 502 and response["reason"] == "empty_categories"
    with iptv_catalog._db() as db:
        assert db.execute("SELECT name FROM live_categories").fetchone() == ("Nachrichten",)


def test_iptv_stream_is_proxied_without_exposing_credentials(server, iptv_store, monkeypatch):
    from e2proxy import http_proxy, iptv, iptv_catalog

    requests = []

    class Provider(http_server.BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            payload = b"live transport stream"
            self.send_response(200)
            self.send_header("Content-Type", "video/mp2t")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, fmt, *args):
            pass

    provider_server = http_server.ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=provider_server.serve_forever, daemon=True)
    thread.start()
    try:
        account = {"name": "Provider", "url": f"http://127.0.0.1:{provider_server.server_port}",
                   "username": "test user", "password": "secret/pass", "stream": True}
        provider_id = iptv.save_provider(type("Request", (), {"data": account})())["provider"]["id"]
        with iptv_catalog._db() as db:
            db.execute("INSERT INTO items VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       (provider_id, "live", "42", "News HD", "", "", "ts", "news hd"))
        monkeypatch.setattr(http_proxy, "get_favorites", lambda: [
            {"ref": "1:0:1:NEWS:", "sources": [f"iptv:{provider_id}:42"], "name": "News HD"}])
        url = server + "/stream?ref=" + urllib.parse.quote("1:0:1:NEWS:", safe="")
        status, body = http(url)
        assert status == 200 and body == "live transport stream"
        assert requests == ["/live/test%20user/secret%2Fpass/42.ts"]
        assert "secret" not in url
    finally:
        provider_server.shutdown()
        provider_server.server_close()
        thread.join()


def test_stream_redirects_are_bounded_and_do_not_reach_private_destinations():
    from e2proxy import iptv_stream

    requests = []

    class Provider(http_server.BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            if self.path == "/start":
                self.send_response(302)
                self.send_header("Location", "/media")
            elif self.path == "/loop":
                self.send_response(302)
                self.send_header("Location", "/loop")
            elif self.path == "/private":
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.2/private")
            elif self.path == "/malformed":
                self.send_response(302)
                self.send_header("Location", "http://[invalid")
            else:
                self.send_response(200)
                self.send_header("Content-Type", "video/mp2t")
            self.end_headers()
            if self.path == "/media":
                self.wfile.write(b"stream")

        def log_message(self, fmt, *args):
            pass

    provider = http_server.ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=provider.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{provider.server_port}"
    try:
        with iptv_stream.open_stream(base + "/start", "test") as response:
            assert response.read() == b"stream"
        with pytest.raises(iptv_stream.StreamOpenError, match="excessive"):
            iptv_stream.open_stream(base + "/loop", "test")
        with pytest.raises(iptv_stream.StreamOpenError, match="non-public"):
            iptv_stream.open_stream(base + "/private", "test")
        with pytest.raises(iptv_stream.StreamOpenError) as malformed:
            iptv_stream.open_stream(base + "/malformed", "test")
        assert "[invalid" not in str(malformed.value)
        assert requests == ["/start", "/media"] + ["/loop"] * 4 + ["/private", "/malformed"]
    finally:
        provider.shutdown()
        provider.server_close()
        thread.join()


@pytest.mark.parametrize("agent, sent", [
    ("Python-urllib/3.11", "e2proxy"), ("python-requests/2.31", "e2proxy"), ("", "e2proxy"),
    (None, "e2proxy"), ("Go-http-client/1.1", "e2proxy"),
    ("Lavf/60.16.100", "Lavf/60.16.100"), ("VLC/3.0.20 LibVLC/3.0.20", "VLC/3.0.20 LibVLC/3.0.20"),
    ("Jellyfin-Server/10.10", "Jellyfin-Server/10.10")])
def test_provider_never_sees_http_library_user_agent(agent, sent):
    """CandyCloud answers Python-urllib with 403 but streams to players and e2proxy."""
    from e2proxy import iptv_stream

    assert iptv_stream.upstream_agent(agent) == sent


def test_stream_cross_host_redirect_uses_pinned_address_without_forwarding_credentials(monkeypatch):
    import socket
    from e2proxy import iptv_stream

    requests = []

    class Provider(http_server.BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append((self.path, self.headers.get("Authorization"), self.headers.get("Referer")))
            if self.path.startswith("/live/"):
                self.send_response(302)
                self.send_header("Location", f"http://cdn.example:{self.server.server_port}/media")
            else:
                self.send_response(200)
            self.end_headers()
            if self.path == "/media":
                self.wfile.write(b"stream")

        def log_message(self, fmt, *args):
            pass

    provider = http_server.ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=provider.serve_forever, daemon=True)
    thread.start()
    original_getaddrinfo = socket.getaddrinfo
    original_opener = iptv_stream._pinned_opener
    selected = []

    def resolve(host, port, *args, **kwargs):
        if host == "cdn.example":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", port))]
        return original_getaddrinfo(host, port, *args, **kwargs)

    def pinned(address):
        selected.append(address)
        return original_opener("127.0.0.1")

    monkeypatch.setattr(iptv_stream.socket, "getaddrinfo", resolve)
    monkeypatch.setattr(iptv_stream, "_pinned_opener", pinned)
    try:
        url = f"http://127.0.0.1:{provider.server_port}/live/user/secret/42.ts"
        with iptv_stream.open_stream(url, "test") as response:
            assert response.read() == b"stream"
        assert selected == ["8.8.8.8"]
        assert requests == [("/live/user/secret/42.ts", None, None), ("/media", None, None)]
    finally:
        provider.shutdown()
        provider.server_close()
        thread.join()


@pytest.mark.parametrize("location", [
    "http://cdn.example/stream",
    "https://user:secret@cdn.example/stream",
    "file:///etc/passwd",
])
def test_stream_rejects_unsafe_redirects_without_disclosing_urls(monkeypatch, location):
    from email.message import Message
    from e2proxy import iptv_stream

    class Opener:
        def open(self, request, timeout):
            headers = Message()
            headers["Location"] = location
            raise urllib.error.HTTPError(request.full_url, 302, "redirect", headers, io.BytesIO())

    monkeypatch.setattr(iptv_stream.urllib.request, "build_opener", lambda *args: Opener())
    with pytest.raises(iptv_stream.StreamOpenError, match="unsafe redirect") as error:
        iptv_stream.open_stream("https://provider.example/live/user/password/42.ts", "test")
    assert "password" not in str(error.value)
    assert "secret" not in str(error.value)


def test_iptv_web_player_uses_selected_profile(server, iptv_store, monkeypatch):
    from e2proxy import config, http_proxy, iptv, iptv_catalog

    class Provider(http_server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "video/mp2t")
            self.end_headers()
            self.wfile.write(b"transport stream")

        def log_message(self, fmt, *args):
            pass

    provider = http_server.ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=provider.serve_forever, daemon=True)
    thread.start()
    try:
        account = {"name": "Provider", "url": f"http://127.0.0.1:{provider.server_port}",
                   "username": "demo", "password": "secret", "stream": True}
        provider_id = iptv.save_provider(type("Request", (), {"data": account})())["provider"]["id"]
        with iptv_catalog._db() as db:
            db.execute("INSERT INTO items VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       (provider_id, "live", "42", "News", "", "", "ts", "news"))
        monkeypatch.setattr(http_proxy, "get_favorites", lambda: [])
        monkeypatch.setattr(http_proxy, "get_device_profile", lambda name: {"transcode_profile": "web"})
        monkeypatch.setattr(http_proxy, "get_transcode_profile", lambda name: {"codec": "vp8"})
        seen = []

        def transcode(handler, response, profile, provider_id, owner=None, meter=None):
            seen.append((response.read(), profile, provider_id))
            handler.send_text("converted", 200)
            return True

        monkeypatch.setattr(http_proxy, "_transcode_iptv_stream", transcode)
        url = server + "/stream?ref=" + urllib.parse.quote(f"iptv:{provider_id}:42")
        assert http(url + "&profile=Web-SD&web_player=1") == (200, "converted")
        assert seen == [(b"transport stream", {"codec": "vp8"}, provider_id)]
        assert http(url + "&profile=Web-SD") == (200, "transport stream")
        http_proxy._iptv_transcode_slot.acquire()
        try:
            assert http(url + "&profile=Web-SD&web_player=1")[0] == 503
            assert http(url + "&profile=Web-SD") == (200, "transport stream")
            # The WebUI direct-play remux is cheap and does not need the transcode slot.
            monkeypatch.setattr(http_proxy, "get_device_profile", lambda name: None)
            monkeypatch.setattr(http_proxy, "get_transcode_profile", config.get_transcode_profile)
            assert http(url + "&profile=web-direct&web_player=1") == (200, "converted")
            assert seen[-1][1]["codec"] == "fmp4"
            monkeypatch.setattr(http_proxy, "get_device_profile",
                                lambda name: {"transcode_profile": "web"})
            monkeypatch.setattr(http_proxy, "get_transcode_profile", lambda name: {"codec": "vp8"})
        finally:
            http_proxy._iptv_transcode_slot.release()
        assert http(url + "&profile=Web-SD&web_player=1") == (200, "converted")
        http_proxy._iptv_transcode_slot.acquire()
        release = threading.Timer(0.1, http_proxy._iptv_transcode_slot.release)
        release.start()
        try:
            assert http(url + "&profile=Web-SD&web_player=1") == (200, "converted")
        finally:
            release.join()
        # A reconnect of the same browser replaces its own stuck transcode at once;
        # another client's transcode is never interrupted.
        killed = []
        http_proxy._iptv_transcode_slot.acquire()
        try:
            http_proxy._iptv_transcode_owner.update(client="192.0.2.9", kill=lambda: killed.append(1))
            assert http(url + "&profile=Web-SD&web_player=1")[0] == 503
            assert not killed

            def replace():
                killed.append(1)
                http_proxy._iptv_transcode_owner.clear()
                http_proxy._iptv_transcode_slot.release()

            http_proxy._iptv_transcode_owner.update(client="127.0.0.1", kill=replace)
            assert http(url + "&profile=Web-SD&web_player=1") == (200, "converted")
            assert killed == [1]
        finally:
            http_proxy._iptv_transcode_owner.clear()
    finally:
        provider.shutdown()
        provider.server_close()
        thread.join()


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
                    reason="ffmpeg and ffprobe required")
def test_iptv_redirect_to_browser_webm_end_to_end(server, iptv_store, monkeypatch):
    import urllib.request
    from e2proxy import http_proxy, iptv, iptv_catalog

    sample = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
         "testsrc=duration=2:size=160x90:rate=10", "-f", "lavfi", "-i",
         "sine=duration=2", "-c:v", "libx264", "-c:a", "aac", "-f", "mpegts", "-"],
        capture_output=True, timeout=30, check=True).stdout

    class Provider(http_server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/live/"):
                self.send_response(302)
                self.send_header("Location", "/media")
                self.end_headers()
            else:
                self.send_response(200)
                self.send_header("Content-Type", "video/mp2t")
                self.send_header("Content-Length", str(len(sample)))
                self.end_headers()
                self.wfile.write(sample)

        def log_message(self, fmt, *args):
            pass

    provider = http_server.ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=provider.serve_forever, daemon=True)
    thread.start()
    try:
        account = {"name": "Provider", "url": f"http://127.0.0.1:{provider.server_port}",
                   "username": "demo", "password": "secret", "stream": True}
        provider_id = iptv.save_provider(type("Request", (), {"data": account})())["provider"]["id"]
        with iptv_catalog._db() as db:
            db.execute("INSERT INTO items VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       (provider_id, "live", "42", "News", "", "", "ts", "news"))
        monkeypatch.setattr(http_proxy, "get_favorites", lambda: [])
        monkeypatch.setattr(http_proxy, "get_device_profile", lambda name: {"transcode_profile": "web"})
        monkeypatch.setattr(http_proxy, "get_transcode_profile", lambda name: {
            "codec": "vp8", "container": "webm", "height": 90, "vbitrate": "300k", "abitrate": "64k"})
        url = server + "/stream?ref=" + urllib.parse.quote(f"iptv:{provider_id}:42")
        with urllib.request.urlopen(url + "&profile=Web-SD&web_player=1", timeout=60) as response:
            assert response.headers["Content-Type"] == "video/webm"
            output = response.read()
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name",
                                "-of", "csv=p=0", "pipe:0"], input=output, capture_output=True,
                               timeout=30, check=True)
        assert b"vp8" in probe.stdout and b"vorbis" in probe.stdout
        with urllib.request.urlopen(url + "&profile=Web-SD", timeout=30) as response:
            assert response.read() == sample

        class DisconnectedHandler:
            class Writer:
                def write(self, data):
                    raise BrokenPipeError()

            wfile = Writer()

            def send_response(self, status):
                assert status == 200

            def send_header(self, name, value):
                pass

            def end_headers(self):
                pass

            def send_text(self, text, status):
                pytest.fail(f"unexpected HTTP {status}: {text}")

        processes = []
        popen = subprocess.Popen

        def capture_process(cmd, **kwargs):
            assert "secret" not in " ".join(cmd)
            process = popen(cmd, **kwargs)
            processes.append(process)
            return process

        with monkeypatch.context() as patch:
            patch.setattr(http_proxy.subprocess, "Popen", capture_process)
            profile = {"codec": "vp8", "container": "webm", "height": 90,
                       "vbitrate": "300k", "abitrate": "64k"}
            assert http_proxy._transcode_iptv_stream(DisconnectedHandler(), io.BytesIO(sample), profile,
                                                    provider_id)
        assert len(processes) == 1 and processes[0].poll() is not None
    finally:
        provider.shutdown()
        provider.server_close()
        thread.join()


def test_provider_xmltv_merges_to_stable_channel_id(iptv_store, monkeypatch):
    from e2proxy import epg, iptv, iptv_catalog

    account = {"name": "Provider", "url": "https://provider.example",
               "username": "demo", "password": "secret"}
    provider_id = iptv.save_provider(type("Request", (), {"data": account})())["provider"]["id"]
    channels = [{"name": "News HD", "ref": f"iptv:{provider_id}:42", "source": "iptv",
                 "provider_id": provider_id, "epg_id": "news.xml"}]
    target = iptv_catalog.epg_path(provider_id)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "wb") as f:
        f.write(b'<tv><channel id="news.xml"/><programme channel="news.xml" '
                b'start="20261205120000 +0000" stop="20261205130000 +0000">'
                b"<title>Provider News</title></programme></tv>")
    monkeypatch.setattr(epg, "get_logo_for_xmltv", lambda name: "")
    xml = epg.build_merged_xmltv(channels, {}, {}, {}, fetch_tmdb=False)
    assert '<channel id="iptv_' + provider_id + '_42">' in xml
    assert 'channel="iptv_' + provider_id + '_42"' in xml
    assert "Provider News" in xml


def test_provider_epg_run_works_without_satellite(iptv_store, monkeypatch, tmp_path):
    from e2proxy import epg, iptv, iptv_catalog

    account = {"name": "Provider", "url": "https://provider.example",
               "username": "demo", "password": "secret"}
    provider_id = iptv.save_provider(type("Request", (), {"data": account})())["provider"]["id"]
    channel = {"name": "News HD", "ref": f"iptv:{provider_id}:42", "source": "iptv",
               "provider_id": provider_id, "epg_id": "news.xml", "bouquet": "Provider"}
    epg_file = iptv_catalog.epg_path(provider_id)
    os.makedirs(os.path.dirname(epg_file), exist_ok=True)
    with open(epg_file, "wb") as f:
        f.write(b'<tv><channel id="news.xml"/><programme channel="news.xml" '
                b'start="20261205120000 +0000" stop="20261205130000 +0000">'
                b"<title>Provider News</title></programme></tv>")
    monkeypatch.setattr(epg, "load_favorites", lambda: [{"ref": channel["ref"], "name": channel["name"]}])
    monkeypatch.setattr(epg, "get_receivers", lambda: [])
    monkeypatch.setattr(epg, "fetch_rytec_epg", lambda: {})
    monkeypatch.setattr(epg, "get_logo_for_xmltv", lambda name: "")
    monkeypatch.setattr(epg, "EPG_CACHE_FILE", str(tmp_path / "epg.xml"))
    monkeypatch.setattr(epg, "EPG_RUNS_FILE", str(tmp_path / "runs.json"))
    monkeypatch.setattr(epg, "channel_cache", {"channels": [channel], "last_update": 1})
    monkeypatch.setattr(epg, "epg_cache", {"xml": None, "last_update": 0})
    assert epg.run_epg_update(triggered_by="startup"), epg.epg_run_state["log"]
    assert "Provider News" in epg.epg_cache["xml"]


def test_epg_normalizes_legacy_favorite_reference(monkeypatch, tmp_path):
    from e2proxy import epg

    channel = {"name": "News", "ref": "1:0:1:NEWS:", "source": "sat"}
    monkeypatch.setattr(epg, "load_favorites", lambda: [{"ref": "1_0_1_NEWS", "name": "News"}])
    monkeypatch.setattr(epg, "get_receivers", lambda: [{"id": "receiver", "name": "Receiver"}])
    monkeypatch.setattr(epg, "is_receiver_usable", lambda receiver: True)
    monkeypatch.setattr(epg, "is_receiver_unhealthy", lambda receiver_id: False)
    monkeypatch.setattr(epg, "fetch_epg_events_from_receiver", lambda receiver, refs: {
        "1:0:1:NEWS:": [{"begin_timestamp": 1_800_000_000, "duration_sec": 3600,
                         "title": "News"}]
    } if refs == {"1:0:1:NEWS:"} else {})
    monkeypatch.setattr(epg, "fetch_rytec_epg", lambda: {})
    monkeypatch.setattr(epg, "get_logo_for_xmltv", lambda name: "")
    monkeypatch.setattr(epg, "save_epg_to_disk", lambda xml: None)
    monkeypatch.setattr(epg, "_save_tmdb_cache", lambda: None)
    monkeypatch.setattr(epg, "EPG_RUNS_FILE", str(tmp_path / "runs.json"))
    monkeypatch.setattr(epg, "channel_cache", {"channels": [channel], "last_update": 1})
    monkeypatch.setattr(epg, "epg_cache", {"xml": None, "last_update": 0})

    assert epg.run_epg_update(triggered_by="startup"), epg.epg_run_state["log"]
    assert "News" in epg.epg_cache["xml"]


def test_favorite_alternative_source_priority_and_openwebif_reference(iptv_store, monkeypatch):
    from e2proxy import iptv, iptv_catalog, openwebif
    from e2proxy.favorites import resolve_favorite_channel, source_refs

    account = {"name": "Primary", "url": "https://provider.example",
               "username": "demo", "password": "secret", "stream": True}
    provider_id = iptv.save_provider(type("Request", (), {"data": account})())["provider"]["id"]
    record_account = {"name": "Recorder", "url": "https://provider.example",
                      "username": "record", "password": "secret", "record": True}
    record_id = iptv.save_provider(type("Request", (), {"data": record_account})())["provider"]["id"]
    iptv_ref = f"iptv:{provider_id}:42"
    record_ref = f"iptv:{record_id}:43"
    favorite = {"ref": "1:0:1:NEWS:", "sources": [record_ref, iptv_ref], "name": "News"}
    assert source_refs(favorite, {provider_id}) == [iptv_ref, record_ref, favorite["ref"]]
    assert source_refs(favorite, {record_id}) == [record_ref, iptv_ref, favorite["ref"]]
    chosen = resolve_favorite_channel(
        favorite,
        [{"ref": favorite["ref"], "source": "sat"}, {"ref": iptv_ref, "source": "iptv"}],
        {provider_id})
    assert chosen["source"] == "iptv"
    monkeypatch.setattr(openwebif, "load_favorites", lambda: [favorite])
    monkeypatch.setattr(iptv_catalog, "get_live_channels",
                        lambda: [{"ref": iptv_ref, "source": "iptv"}])
    service_ref, _ = openwebif._owif_fav_list()[0]
    assert openwebif._owif_sref_to_iptv(service_ref) == iptv_ref


def test_favorite_api_persists_alternate_sources(server):
    favorite = {"ref": "1:0:1:NEWS:", "sources": ["iptv:provider:42"],
                "name": "News", "group": "Hybrid"}
    status, body = http(server + "/api/favorites", "POST", [favorite])
    assert status == 200 and json.loads(body)["ok"]
    saved = json.loads(http(server + "/api/favorites")[1])
    assert [{key: saved[0][key] for key in favorite}] == [favorite]
    assert "favorites" not in saved[0]["folders"] and len(saved[0]["folders"]) == 1
    assert saved[0]["channel_number"] == 1
    invalid = {**favorite, "sources": [""]}
    assert http(server + "/api/favorites", "POST", [invalid])[0] == 400
    persisted = json.loads(http(server + "/api/favorites")[1])
    assert [{key: persisted[0][key] for key in favorite}] == [favorite]


def test_add_iptv_favorite_preserves_folders_sources_and_concurrent_additions(server, monkeypatch, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from e2proxy import favorites

    monkeypatch.setattr(favorites, "FAVORITES_FILE", str(tmp_path / "favorites.json"))
    existing = {"ref": "sat:1", "name": "News", "group": "News",
                "sources": ["iptv:p:already"]}
    assert http(server + "/api/favorites", "POST", [existing])[0] == 200
    path = server + "/api/favorites/add"
    status, body = http(path, "POST", {"ref": "iptv:p:already", "name": "Other name"})
    assert status == 200 and not json.loads(body)["added"]
    entries = [{"ref": f"iptv:p:{i}", "name": f"Channel {i}"} for i in range(8)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda item: http(path, "POST", item), entries + entries))
    assert all(status == 200 for status, _ in results)
    assert sum(json.loads(body)["added"] for _, body in results) == len(entries)
    saved = json.loads(http(server + "/api/favorites")[1])
    assert {key: saved[0][key] for key in existing} == existing
    assert saved[0]["folders"] and saved[0]["channel_number"] == 1
    assert {item["ref"] for item in saved[1:]} == {item["ref"] for item in entries}
    for invalid in ([], {"ref": "sat:1", "name": "Test"}, {"ref": "iptv:p:", "name": "Test"},
                    {"ref": "iptv:p:1", "name": " "}):
        assert http(path, "POST", invalid)[0] == 400
    assert json.loads(http(server + "/api/favorites")[1]) == saved
    monkeypatch.setattr(favorites, "save_favorites", lambda _: False)
    assert http(path, "POST", {"ref": "iptv:p:failure", "name": "Failure"})[0] == 500
    assert json.loads(http(server + "/api/favorites")[1]) == saved


def test_add_iptv_favorite_respects_existing_limit(server, monkeypatch, tmp_path):
    from e2proxy import favorites

    monkeypatch.setattr(favorites, "FAVORITES_FILE", str(tmp_path / "favorites.json"))
    existing = [{"ref": f"iptv:p:{i}", "name": str(i)} for i in range(2000)]
    assert favorites.save_favorites(existing)
    status, body = http(server + "/api/favorites/add", "POST", {"ref": "iptv:p:new", "name": "New"})
    assert status == 400 and not json.loads(body)["ok"]
    saved = favorites.get_favorites()
    assert [item["ref"] for item in saved] == [item["ref"] for item in existing]
    assert all(item["folders"] == ["favorites"] for item in saved)


def test_favorite_save_failure_keeps_previous_file(server, monkeypatch, tmp_path):
    from e2proxy import favorites

    path = tmp_path / "favorites.json"
    monkeypatch.setattr(favorites, "FAVORITES_FILE", str(path))
    assert favorites.save_favorites([{"ref": "iptv:p:1", "name": "Existing"}])
    original = path.read_bytes()

    def fail_dump(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(favorites.json, "dump", fail_dump)
    result, status = favorites.add_iptv_favorite({"ref": "iptv:p:2", "name": "New"})
    assert status == 500 and not result["ok"]
    assert path.read_bytes() == original
    assert list(tmp_path.iterdir()) == [path]


def test_add_iptv_favorite_does_not_replace_unreadable_favorites(monkeypatch, tmp_path):
    from e2proxy import favorites

    path = tmp_path / "favorites.json"
    monkeypatch.setattr(favorites, "FAVORITES_FILE", str(path))
    path.write_text('{"incomplete":', encoding="utf-8")
    result, status = favorites.add_iptv_favorite({"ref": "iptv:p:2", "name": "New"})
    assert status == 500 and not result["ok"]
    assert path.read_text(encoding="utf-8") == '{"incomplete":'


@pytest.fixture
def refusing_providers(iptv_store):
    """Two local Xtream providers; ``statuses[name]`` makes one refuse the stream."""
    from e2proxy import iptv, iptv_catalog

    statuses = {}

    class Provider(http_server.BaseHTTPRequestHandler):
        def do_GET(self):
            status = statuses.get(self.server.name, 200)
            self.send_response(status)
            self.send_header("Content-Type", "video/mp2t" if status == 200 else "text/plain")
            self.end_headers()
            self.wfile.write(b"stream from " + self.server.name.encode())

        def log_message(self, fmt, *args):
            pass

    servers, refs = [], {}
    for name in ("first", "second"):
        srv = http_server.ThreadingHTTPServer(("127.0.0.1", 0), Provider)
        srv.name = name
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        account = {"name": name, "url": f"http://127.0.0.1:{srv.server_port}",
                   "username": "demo", "password": "secret", "stream": name == "first"}
        provider_id = iptv.save_provider(type("Request", (), {"data": account})())["provider"]["id"]
        with iptv_catalog._db() as db:
            db.execute("INSERT INTO items VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       (provider_id, "live", "42", "News", "", "", "ts", "news"))
        refs[name] = f"iptv:{provider_id}:42"
    try:
        yield statuses, refs
    finally:
        for srv in servers:
            srv.shutdown()
            srv.server_close()


@pytest.mark.parametrize("status", [403, 429, 503])
def test_refused_iptv_source_falls_back_to_next_provider(server, refusing_providers,
                                                         monkeypatch, status):
    from e2proxy import http_proxy

    statuses, refs = refusing_providers
    statuses["first"] = status
    monkeypatch.setattr(http_proxy, "get_favorites", lambda: [
        {"ref": refs["first"], "sources": [refs["second"]]}])
    url = server + "/stream?ref=" + urllib.parse.quote(refs["first"])
    assert http(url) == (200, "stream from second")


def test_comparison_plays_exactly_the_named_source(server, refusing_providers, monkeypatch):
    from e2proxy import http_proxy

    statuses, refs = refusing_providers
    monkeypatch.setattr(http_proxy, "get_favorites", lambda: [
        {"ref": refs["first"], "sources": [refs["second"]]}])
    url = server + "/stream?exact=1&ref="
    # Without ``exact`` a channel always starts with its preferred source.
    assert http(url + urllib.parse.quote(refs["second"])) == (200, "stream from second")
    statuses["first"] = 403
    assert http(url + urllib.parse.quote(refs["first"]))[0] == 403


@pytest.mark.parametrize("status", [403, 429, 503])
def test_refused_iptv_source_falls_back_to_sat(server, refusing_providers, monkeypatch, status):
    from e2proxy import http_proxy

    statuses, refs = refusing_providers
    statuses["first"] = status
    reached = []

    def sat_channels():
        reached.append(True)
        raise RuntimeError("SAT path reached")

    monkeypatch.setattr(http_proxy, "get_favorites", lambda: [
        {"ref": refs["first"], "sources": ["1:0:19:283D:3FB:1:C00000:0:0:0:"]}])
    monkeypatch.setattr(http_proxy, "get_channels", sat_channels)
    try:
        http(server + "/stream?ref=" + urllib.parse.quote(refs["first"]), timeout=5)
    except Exception:
        pass
    assert reached


def test_last_iptv_refusal_is_reported_after_all_sources(server, refusing_providers, monkeypatch):
    from e2proxy import http_proxy

    statuses, refs = refusing_providers
    statuses.update(first=429, second=503)
    monkeypatch.setattr(http_proxy, "get_favorites", lambda: [
        {"ref": refs["first"], "sources": [refs["second"]]}])
    request = urllib.request.Request(server + "/stream?ref=" + urllib.parse.quote(refs["first"]))
    with pytest.raises(urllib.error.HTTPError) as error:
        urllib.request.urlopen(request, timeout=10)
    assert error.value.code == 503 and error.value.headers["Retry-After"] == "3"


def test_sat_only_node_skips_iptv_sources(server, refusing_providers, monkeypatch):
    from e2proxy import http_proxy, node

    _, refs = refusing_providers
    reached = []

    def sat_channels():
        reached.append(True)
        raise RuntimeError("SAT path reached")

    monkeypatch.setattr(node, "role", lambda: "sat")
    monkeypatch.setattr(http_proxy, "get_favorites", lambda: [
        {"ref": refs["first"], "sources": ["1:0:19:283D:3FB:1:C00000:0:0:0:"]}])
    monkeypatch.setattr(http_proxy, "get_channels", sat_channels)
    try:
        http(server + "/stream?ref=" + urllib.parse.quote(refs["first"]), timeout=5)
    except Exception:
        pass
    assert reached


def test_iptv_only_node_never_tunes_sat(server, refusing_providers, monkeypatch):
    from e2proxy import http_proxy, node

    statuses, refs = refusing_providers
    statuses["first"] = 429
    reached = []
    monkeypatch.setattr(node, "role", lambda: "iptv")
    monkeypatch.setattr(http_proxy, "get_favorites", lambda: [
        {"ref": refs["first"], "sources": ["1:0:19:283D:3FB:1:C00000:0:0:0:"]}])
    monkeypatch.setattr(http_proxy, "get_channels", lambda: reached.append(True) or [])
    request = urllib.request.Request(server + "/stream?ref=" + urllib.parse.quote(refs["first"]))
    with pytest.raises(urllib.error.HTTPError) as error:
        urllib.request.urlopen(request, timeout=10)
    assert error.value.code == 429 and not reached
