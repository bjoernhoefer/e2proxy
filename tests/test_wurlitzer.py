"""Restricted Wurlitzer listener and settings."""
import http.client
import json
import shutil
import subprocess
import threading
from contextlib import closing
from pathlib import Path

import pytest

from e2proxy import extensions, iptv, iptv_catalog, node, wurlitzer


@pytest.fixture
def listener(monkeypatch, tmp_path):
    monkeypatch.setattr(iptv, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(iptv, "SETTINGS_FILE", str(tmp_path / "iptv.json"))
    monkeypatch.setattr(iptv, "get_providers", lambda: [{"id": "p1", "name": "Example"}])
    monkeypatch.setattr(iptv_catalog.central_catalog, "owner", lambda: None)
    with closing(iptv_catalog._db()) as db, db:
        db.execute("INSERT INTO items VALUES (?,?,?,?,?,?,?,?)",
                   ("p1", "movies", "1", "DE - Example", "", "", "mp4", "de - example"))
    server = wurlitzer.Server(("127.0.0.1", 0))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()
    thread.join()


def request(server, method, path, body=None, headers=None):
    connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    try:
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read()
    finally:
        connection.close()


def test_search_and_restricted_routes(listener):
    status, headers, body = request(listener, "GET", "/")
    assert status == 200 and b"Wurlitzer" in body
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    status, _, body = request(listener, "GET", "/api/search?q=example")
    assert status == 200 and json.loads(body)["items"][0]["id"] == "1"
    for path in ("/api/config", "/api/iptv/providers", "/settings", "/api/xtream/settings"):
        assert request(listener, "GET", path)[0] == 404


def test_rejects_forwarded_and_untrusted_hosts(listener):
    assert request(listener, "GET", "/", headers={"Host": "attacker.example:8890"})[0] == 403
    assert request(listener, "GET", "/", headers={"X-Forwarded-For": "127.0.0.1"})[0] == 403
    assert request(listener, "GET", "/preview", headers={"Sec-Fetch-Site": "cross-site"})[0] == 403
    assert wurlitzer._host_allowed("127.0.0.1", 80)
    assert wurlitzer._same_origin("http://127.0.0.1", "127.0.0.1:80")
    assert not wurlitzer._same_origin("http://127.0.0.1.attacker.example", "127.0.0.1:80")


def test_unknown_episode_cannot_be_proxied(listener, monkeypatch):
    monkeypatch.setattr(wurlitzer.iptv_vod, "get_series", lambda req: {
        "ok": True, "seasons": [{"episodes": [{"id": "10", "extension": "mp4"}]}]})
    monkeypatch.setattr(wurlitzer.iptv_vod, "serve_preview",
                        lambda *args: pytest.fail("Unknown episode was proxied"))
    assert request(listener, "GET", "/preview?provider=p1&kind=episode&series=7&id=11&ext=mp4")[0] == 404


def test_provider_exclusion_applies_to_search_preview_and_add(listener):
    wurlitzer._write({**wurlitzer.DEFAULTS, "providers": []})
    status, _, body = request(listener, "GET", "/api/search?q=example")
    assert status == 200 and json.loads(body)["items"] == []
    assert request(listener, "GET", "/preview?provider=p1&kind=movie&id=1")[0] == 404
    headers = {"Content-Type": "application/json", "X-Wurlitzer": "1",
               "Origin": f"http://127.0.0.1:{listener.server_port}"}
    payload = json.dumps({"provider_id": "p1", "id": "1", "kind": "movies"})
    assert request(listener, "POST", "/api/add", payload, headers)[0] == 404


def test_listener_lifecycle_and_role(monkeypatch, tmp_path):
    monkeypatch.setattr(iptv, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(wurlitzer, "_server", None)
    monkeypatch.setattr(wurlitzer, "_status", {"running": False, "port": None, "error": ""})
    monkeypatch.setattr(node, "has_iptv", lambda: False)
    wurlitzer.restart()
    assert not wurlitzer._status["running"]
    monkeypatch.setattr(node, "has_iptv", lambda: True)
    with wurlitzer.Server(("0.0.0.0", 0)) as occupied:
        wurlitzer._write({**wurlitzer.DEFAULTS, "port": occupied.server_port})
        wurlitzer.restart()
    assert not wurlitzer._status["running"] and wurlitzer._status["error"]


def test_add_requires_same_origin_and_allowed_provider(listener, monkeypatch):
    calls = []
    monkeypatch.setattr(wurlitzer.iptv_vod, "select_movie",
                        lambda req: calls.append(req.data) or {"ok": True})
    payload = json.dumps({"provider_id": "p1", "id": "1", "kind": "movies"})
    assert request(listener, "POST", "/api/add", payload)[0] == 403
    headers = {"Content-Type": "application/json", "X-Wurlitzer": "1",
               "Origin": f"http://127.0.0.1:{listener.server_port}"}
    status, _, body = request(listener, "POST", "/api/add", payload, headers)
    assert status == 200 and json.loads(body)["sync"] == "not_configured"
    assert calls == [{"provider_id": "p1", "id": "1", "selected": True}]
    payload = json.dumps({"provider_id": ["p1"], "id": "1", "kind": "movies"})
    assert request(listener, "POST", "/api/add", payload, headers)[0] == 404


def test_shared_selection_and_removal_are_filtered_and_guarded(listener, monkeypatch):
    vod = wurlitzer.iptv_vod
    with closing(vod._db()) as db, db:
        db.execute("INSERT INTO movies VALUES (?,?,?,?)", ("p1", "1", "Example", "mp4"))
        db.execute("INSERT INTO movies VALUES (?,?,?,?)", ("hidden", "2", "Hidden", "mp4"))
        db.execute("INSERT INTO series_rules VALUES (?,?,?,?,?,?)",
                   ("p1", "7", "Show", "custom", "[2]", "[]"))
    changed = []
    monkeypatch.setattr(vod, "_selection_changed", lambda: changed.append(True))
    status, _, body = request(listener, "GET", "/api/selected")
    items = json.loads(body)["items"]
    assert status == 200 and [(item["kind"], item["id"]) for item in items] == [
        ("movies", "1"), ("series", "7")]
    assert items[1]["seasons"] == [2] and items[1]["provider_name"] == "Example"
    headers = {"Content-Type": "application/json", "X-Wurlitzer": "1",
               "Origin": f"http://127.0.0.1:{listener.server_port}"}
    payload = json.dumps({"provider_id": "p1", "id": "1", "kind": "movies"})
    assert request(listener, "POST", "/api/remove", payload)[0] == 403
    assert request(listener, "POST", "/api/remove", payload, headers)[0] == 200
    payload = json.dumps({"provider_id": "p1", "id": "7", "kind": "series"})
    assert request(listener, "POST", "/api/remove", payload, headers)[0] == 200
    assert len(changed) == 2
    with closing(vod._db()) as db:
        assert db.execute("SELECT item_id FROM movies").fetchall() == [("2",)]
        assert db.execute("SELECT COUNT(*) FROM series_rules").fetchone()[0] == 0
    wurlitzer._write({**wurlitzer.DEFAULTS, "providers": []})
    assert json.loads(request(listener, "GET", "/api/selected")[2])["items"] == []
    assert request(listener, "POST", "/api/remove", payload, headers)[0] == 404


def test_shared_selection_is_paginated(listener):
    with closing(wurlitzer.iptv_vod._db()) as db, db:
        db.executemany("INSERT INTO movies VALUES (?,?,?,?)",
                       [("p1", str(i), f"Title {i:02}", "mp4") for i in range(31)])
    first = json.loads(request(listener, "GET", "/api/selected")[2])
    second = json.loads(request(listener, "GET", "/api/selected?offset=30")[2])
    assert len(first["items"]) == 30 and first["more"]
    assert len(second["items"]) == 1 and not second["more"]
    assert first["items"][-1]["id"] != second["items"][0]["id"]
    assert request(listener, "GET", "/api/selected?offset=10001")[0] == 400


def test_shared_selection_confirmation_in_browser(listener, monkeypatch, tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    chrome = (shutil.which("google-chrome") or shutil.which("chromium") or
              "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    if not Path(chrome).is_file():
        pytest.skip("Chrome/Chromium is not available")
    vod = wurlitzer.iptv_vod
    with closing(vod._db()) as db, db:
        db.execute("INSERT INTO movies VALUES (?,?,?,?)", ("p1", "1", "Example", "mp4"))
    monkeypatch.setattr(vod, "_selection_changed", lambda: None)
    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=chrome, headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page(locale="en")
            page.goto(f"http://127.0.0.1:{listener.server_port}/")
            page.get_by_role("button", name="Manage shared selection").click()
            page.get_by_text("Example", exact=True).wait_for()
            page.screenshot(path=str(tmp_path / "shared-selection.png"), full_page=True)
            def decline(dialog):
                assert "all users" in dialog.message
                dialog.dismiss()
            page.on("dialog", decline)
            page.get_by_role("button", name="Remove").click()
            assert page.get_by_text("Example", exact=True).count() == 1
            page.remove_listener("dialog", decline)
            page.on("dialog", lambda dialog: dialog.accept())
            page.get_by_role("button", name="Remove").click()
            page.get_by_text("Saved. Jellyfin sync is not configured or unavailable.").wait_for()
            assert page.locator(".result").count() == 0
        finally:
            browser.close()


def test_settings_are_private_and_validated(listener, monkeypatch):
    monkeypatch.setattr(node, "has_iptv", lambda: False)
    request_data = extensions.Request("POST", "/api/wurlitzer/settings", {},
                                      {**wurlitzer.DEFAULTS, "enabled": False}, "127.0.0.1",
                                      {"Content-Type": "application/json"})
    assert wurlitzer.save_settings_api(request_data)["ok"]
    assert not wurlitzer.settings()["enabled"]
    assert (listener.server_port != wurlitzer.settings()["port"])
    request_data.data["port"] = -1
    assert wurlitzer.save_settings_api(request_data)[1] == 400
    request_data.client_ip = "8.8.8.8"
    assert wurlitzer.save_settings_api(request_data)[1] == 403


def test_settings_reject_cross_site_changes(listener):
    data = {**wurlitzer.DEFAULTS, "enabled": False}
    request_data = extensions.Request("POST", "/api/wurlitzer/settings", {}, data, "127.0.0.1",
                                      {"Content-Type": "text/plain"})
    assert wurlitzer.save_settings_api(request_data)[1] == 403
    request_data.headers = {"Content-Type": "application/json", "Host": "127.0.0.1:8888",
                            "Origin": "http://attacker.example", "Sec-Fetch-Site": "cross-site"}
    assert wurlitzer.save_settings_api(request_data)[1] == 403


def test_search_and_unverified_confirmation_in_browser(listener, monkeypatch, tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    chrome = (shutil.which("google-chrome") or shutil.which("chromium") or
              "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    if not Path(chrome).is_file():
        pytest.skip("Chrome/Chromium is not available")
    calls = []
    monkeypatch.setattr(wurlitzer.iptv_vod, "select_movie",
                        lambda req: calls.append(req.data) or {"ok": True})
    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=chrome, headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page(viewport={"width": 390, "height": 844}, locale="en")
            page.goto(f"http://127.0.0.1:{listener.server_port}/")
            assert page.locator(".result").count() == 0
            page.locator("#query").fill("example")
            page.locator("#submit").click()
            page.get_by_text("DE - Example").wait_for()
            dialogs = []
            def decline(dialog):
                dialogs.append(dialog.message)
                dialog.dismiss()
            page.on("dialog", decline)
            page.get_by_role("button", name="Add", exact=True).click()
            assert dialogs and not calls
            page.remove_listener("dialog", decline)
            page.on("dialog", lambda dialog: dialog.accept())
            page.get_by_role("button", name="Add", exact=True).click()
            page.get_by_text("Saved. Jellyfin sync is not configured or unavailable.").wait_for()
            assert calls[0]["id"] == "1"
            page.screenshot(path=str(tmp_path / "wurlitzer-mobile.png"), full_page=True)
        finally:
            browser.close()


def test_played_preview_avoids_confirmation_in_browser(listener, monkeypatch, tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    chrome = (shutil.which("google-chrome") or shutil.which("chromium") or
              "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    ffmpeg = shutil.which("ffmpeg")
    if not Path(chrome).is_file() or not ffmpeg:
        pytest.skip("Chrome/Chromium and ffmpeg are required")
    video = tmp_path / "preview.mp4"
    subprocess.run([ffmpeg, "-loglevel", "error", "-f", "lavfi", "-i", "color=c=black:s=64x64:r=5",
                    "-t", "3", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                    str(video)], check=True, timeout=30)
    body = video.read_bytes()
    def serve(handler, params):
        handler._headers(200, "video/mp4", len(body))
        handler.wfile.write(body)
    monkeypatch.setattr(iptv_vod := wurlitzer.iptv_vod, "serve_preview", serve)
    calls = []
    monkeypatch.setattr(iptv_vod, "select_movie", lambda req: calls.append(req.data) or {"ok": True})
    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=chrome, headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page(locale="en")
            page.goto(f"http://127.0.0.1:{listener.server_port}/")
            page.locator("#query").fill("example")
            page.locator("#submit").click()
            page.get_by_role("button", name="Preview").click()
            page.get_by_text("Preview is playing").wait_for(timeout=10000)
            page.wait_for_timeout(2000)
            page.get_by_role("button", name="Close", exact=True).click()
            dialogs = []
            page.on("dialog", lambda dialog: (dialogs.append(dialog.message), dialog.dismiss()))
            page.get_by_role("button", name="Add", exact=True).click()
            page.get_by_text("Saved. Jellyfin sync is not configured or unavailable.").wait_for()
            assert calls and not dialogs
        finally:
            browser.close()
