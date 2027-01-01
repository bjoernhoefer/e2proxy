"""Restricted Wurlitzer listener and settings."""
import http.client
import json
import shutil
import subprocess
import threading
from contextlib import closing
from pathlib import Path

import pytest

from e2proxy import extensions, iptv, iptv_catalog, node, wurlitzer, wurlitzer_users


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


def test_external_access_needs_the_switch_and_a_named_login(listener, monkeypatch):
    monkeypatch.setattr(wurlitzer, "_failed_logins", type(wurlitzer._failed_logins)())
    outside = {"Host": "wurlitzer.example", "X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "https"}
    post = {**outside, "Origin": "https://wurlitzer.example", "Content-Type": "application/json",
            "X-Wurlitzer": "1"}

    def login(name, headers=post):
        return request(listener, "POST", "/api/login", json.dumps({"name": name}), headers)

    wurlitzer_users.create("michael")
    assert request(listener, "GET", "/", headers=outside)[0] == 403       # off by default
    wurlitzer._write({"external": True}, wurlitzer._access_path())
    assert request(listener, "GET", "/", headers=outside)[0] == 200
    assert request(listener, "GET", "/api/search?q=example", headers=outside)[0] == 401
    assert login("michael", {**post, "Origin": "https://attacker.example"})[0] == 403
    status, headers, _ = login("michael")
    assert status == 200 and headers["Set-Cookie"].endswith("; Secure")
    cookie = {"Cookie": headers["Set-Cookie"].split(";")[0]}
    assert request(listener, "GET", "/api/search?q=example", headers={**outside, **cookie})[0] == 200

    assert {login(f"guess{n}")[0] for n in range(wurlitzer._FAILED_LIMIT)} == {403}
    assert login("michael")[0] == 429
    local = {"Origin": f"http://127.0.0.1:{listener.server_port}", "Content-Type": "application/json",
             "X-Wurlitzer": "1"}
    status, headers, _ = login("michael", local)
    assert status == 200 and "Secure" not in headers["Set-Cookie"]

    wurlitzer_users.delete(wurlitzer_users.users()[0]["id"])
    assert request(listener, "GET", "/", headers=outside)[0] == 403       # no users, nothing outside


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


@pytest.fixture
def series_catalog(listener, monkeypatch):
    vod = wurlitzer.iptv_vod
    provider = {"id": "p1", "name": "Example"}
    episodes = [
        {"id": "101", "name": "First", "season": 1, "episode": 1, "extension": "mp4"},
        {"id": "102", "name": "Second", "season": 1, "episode": 2, "extension": "mp4"},
        {"id": "201", "name": "Third", "season": 2, "episode": 1, "extension": "mp4"},
    ]
    with closing(iptv_catalog._db()) as db, db:
        db.execute("INSERT INTO items VALUES (?,?,?,?,?,?,?,?)",
                   ("p1", "series", "7", "Example Show", "", "", "", "example show"))
    monkeypatch.setattr(iptv, "get_provider", lambda ident: provider if ident == "p1" else None)
    monkeypatch.setattr(vod, "_load_series", lambda _provider, _id: {"name": "Example Show", "episodes": episodes})
    monkeypatch.setattr(vod, "_selection_changed", lambda: None)
    monkeypatch.setattr(vod.iptv_backup, "refresh", lambda *_args: None)
    return provider, episodes


def test_series_add_api_preserves_rules_and_future_episodes(listener, series_catalog):
    provider, episodes = series_catalog
    vod = wurlitzer.iptv_vod
    headers = {"Content-Type": "application/json", "X-Wurlitzer": "1",
               "Origin": f"http://127.0.0.1:{listener.server_port}"}
    base = {"provider_id": "p1", "id": "7", "kind": "series"}
    def add(**kwargs):
        return request(listener, "POST", "/api/add", json.dumps({**base, **kwargs}), headers)[0]
    def selected():
        return {ep["id"] for ep in vod.get_vod_snapshot("p1")["episodes"]}
    assert add(mode="custom", episodes=["missing"]) == 400
    assert add(mode="custom", episodes=["101"]) == 200
    assert selected() == {"101"}
    episodes.append({"id": "103", "name": "New", "season": 1, "episode": 3, "extension": "mp4"})
    vod._refresh_series(provider, "7")
    assert selected() == {"101"}
    assert add(mode="custom", seasons=[2]) == 200
    episodes.append({"id": "202", "name": "New season 2", "season": 2, "episode": 2, "extension": "mp4"})
    vod._refresh_series(provider, "7")
    assert selected() == {"101", "201", "202"}
    assert add(mode="all") == 200
    episodes.append({"id": "301", "name": "New season", "season": 3, "episode": 1, "extension": "mp4"})
    vod._refresh_series(provider, "7")
    assert selected() == {ep["id"] for ep in episodes}
    assert add(mode="custom", episodes=["101"]) == 200
    with closing(vod._db()) as db:
        assert db.execute("SELECT mode FROM series_rules WHERE provider='p1' AND series_id='7'").fetchone() == ("all",)


def test_series_choices_and_compact_settings_in_browser(listener, series_catalog, tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    chrome = (shutil.which("google-chrome") or shutil.which("chromium") or
              "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    if not Path(chrome).is_file():
        pytest.skip("Chrome/Chromium is not available")
    from e2proxy.webui import page_settings
    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=chrome, headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page(viewport={"width": 390, "height": 844}, locale="en")
            page.goto(f"http://127.0.0.1:{listener.server_port}/")
            page.locator("#query").fill("example show")
            page.locator("#submit").click()
            page.get_by_role("button", name="▶ Series details").click()
            page.locator("details.season").first.locator("summary").click()
            episode = page.get_by_role("listitem").filter(has_text="S1 E1 · First")
            page.on("dialog", lambda dialog: dialog.accept())
            episode.get_by_role("button", name="Add episode").click()
            page.get_by_text("Saved. Jellyfin sync is not configured or unavailable.").wait_for()
            assert {ep["id"] for ep in wurlitzer.iptv_vod.get_vod_snapshot("p1")["episodes"]} == {"101"}
            page.locator("details.season").nth(1).locator("summary").click()
            page.get_by_label("Season 2", exact=True).check()
            page.get_by_role("button", name="Add selected seasons").click()
            page.wait_for_function("document.querySelector('#status').textContent.startsWith('Saved')")
            page.wait_for_function("""async () => {
                const r=await fetch('/api/series?provider=p1&id=7'); const d=await r.json();
                return d.selected_seasons.includes(2);
            }""")
            assert {ep["id"] for ep in wurlitzer.iptv_vod.get_vod_snapshot("p1")["episodes"]} == {"101", "201"}
            page.get_by_role("button", name="Add whole series").click()
            page.wait_for_function("""async () => {
                const r=await fetch('/api/series?provider=p1&id=7'); return (await r.json()).mode === 'all';
            }""")
            page.screenshot(path=str(tmp_path / "wurlitzer-series.png"), full_page=True)
            settings = browser.new_page(viewport={"width": 1280, "height": 900}, locale="en")
            settings.set_content(page_settings.build_settings_ui(), wait_until="domcontentloaded")
            settings.locator("#tab-wurlitzer").evaluate("(el) => { el.style.display = 'block'; }")
            for ident in ("wz-prefixes", "wz-excluded"):
                field = settings.locator("#" + ident)
                assert field.bounding_box()["height"] <= 190
                field.fill("DE -\nEN -")
                assert field.input_value() == "DE -\nEN -"
            settings.locator("#wz-search").screenshot(path=str(tmp_path / "wurlitzer-settings.png"))
        finally:
            browser.close()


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
    managed = json.loads(request(listener, "GET", "/api/series?provider=p1&id=7&managed=1")[2])
    payload = json.dumps({"provider_id": "p1", "id": "7", "kind": "series",
                          "scope": "series", "revision": managed["revision"]})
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


def series_request(server, path, **data):
    headers = {"Content-Type": "application/json", "X-Wurlitzer": "1",
               "Origin": f"http://127.0.0.1:{server.server_port}"}
    payload = {"provider_id": "p1", "id": "7", "kind": "series", **data}
    if path == "/api/remove" and "revision" not in payload:
        managed = json.loads(request(server, "GET", "/api/series?provider=p1&id=7&managed=1")[2])
        payload["revision"] = managed["revision"]
    return request(server, "POST", path, json.dumps(payload), headers)


def test_scoped_removal_preserves_subscriptions_and_explicit_readdition(listener, series_catalog):
    provider, episodes = series_catalog
    vod = wurlitzer.iptv_vod
    def selected():
        return {ep["id"] for ep in vod.get_vod_snapshot("p1")["episodes"]}
    assert series_request(listener, "/api/add", mode="all")[0] == 200
    assert series_request(listener, "/api/remove", scope="episode", target="101")[0] == 200
    assert selected() == {"102", "201"}
    episodes.append({"id": "103", "name": "Future", "season": 1, "episode": 3, "extension": "mp4"})
    vod._refresh_series(provider, "7")
    assert selected() == {"102", "103", "201"}
    assert series_request(listener, "/api/remove", scope="season", target=1)[0] == 200
    episodes.append({"id": "104", "name": "Later", "season": 1, "episode": 4, "extension": "mp4"})
    episodes.append({"id": "301", "name": "Next", "season": 3, "episode": 1, "extension": "mp4"})
    vod._refresh_series(provider, "7")
    assert selected() == {"201", "301"}
    assert series_request(listener, "/api/add", mode="custom", episodes=["101"])[0] == 200
    vod._refresh_series(provider, "7")
    assert selected() == {"101", "201", "301"}
    assert series_request(listener, "/api/add", mode="custom", seasons=[1])[0] == 200
    assert selected() == {ep["id"] for ep in episodes}
    assert series_request(listener, "/api/remove", scope="episode", target="201")[0] == 200
    assert series_request(listener, "/api/add", mode="custom", seasons=[1])[0] == 200
    assert "201" not in selected()
    assert series_request(listener, "/api/remove", scope="episode", target="102")[0] == 200
    assert series_request(listener, "/api/add", mode="custom", episodes=["201"])[0] == 200
    assert "201" in selected() and "102" not in selected()
    assert series_request(listener, "/api/add", mode="all")[0] == 200
    assert selected() == {ep["id"] for ep in episodes}


def test_custom_season_and_last_episode_removal_keep_future_rules(listener, series_catalog):
    provider, episodes = series_catalog
    vod = wurlitzer.iptv_vod
    assert series_request(listener, "/api/add", mode="custom", seasons=[2], episodes=["101"])[0] == 200
    assert series_request(listener, "/api/remove", scope="episode", target="201")[0] == 200
    episodes.append({"id": "202", "name": "Future", "season": 2, "episode": 2, "extension": "mp4"})
    vod._refresh_series(provider, "7")
    assert {ep["id"] for ep in vod.get_vod_snapshot("p1")["episodes"]} == {"101", "202"}
    assert series_request(listener, "/api/remove", scope="season", target=2)[0] == 200
    assert {ep["id"] for ep in vod.get_vod_snapshot("p1")["episodes"]} == {"101"}
    assert series_request(listener, "/api/remove", scope="episode", target="101")[0] == 200
    state = vod.managed_series("p1", "7")
    assert state["mode"] == "custom" and state["selected_seasons"] == []
    assert vod.get_vod_snapshot("p1")["episodes"] == []
    assert series_request(listener, "/api/remove", scope="series")[0] == 200
    assert vod.managed_series("p1", "7")[1] == 409
    vod._refresh_series(provider, "7")
    assert vod.get_vod_snapshot("p1")["episodes"] == []


def test_removal_offline_stale_revision_and_failed_add_are_safe(listener, series_catalog, monkeypatch):
    vod = wurlitzer.iptv_vod
    assert series_request(listener, "/api/add", mode="custom", episodes=["101"])[0] == 200
    revision = vod.managed_series("p1", "7")["revision"]
    assert series_request(listener, "/api/add", mode="custom", seasons=[2])[0] == 200
    assert series_request(listener, "/api/remove", scope="series", revision=revision)[0] == 409
    def unavailable(*_args):
        raise OSError("provider unavailable")
    monkeypatch.setattr(vod, "_load_series", unavailable)
    assert series_request(listener, "/api/add", mode="all")[0] == 502
    assert series_request(listener, "/api/remove", scope="episode", target="missing")[0] == 409
    assert series_request(listener, "/api/remove", scope="season", target=True)[0] == 400
    assert {ep["id"] for ep in vod.get_vod_snapshot("p1")["episodes"]} == {"101", "201"}
    assert series_request(listener, "/api/remove", scope="episode", target="101")[0] == 200
    assert {ep["id"] for ep in vod.get_vod_snapshot("p1")["episodes"]} == {"201"}
    with closing(vod._db()) as db, db:
        db.execute("""CREATE TRIGGER refuse_exclusions BEFORE INSERT ON series_exclusions
                      BEGIN SELECT RAISE(ABORT, 'synthetic disk error'); END""")
    assert series_request(listener, "/api/remove", scope="episode", target="201")[0] == 500
    assert {ep["id"] for ep in vod.get_vod_snapshot("p1")["episodes"]} == {"201"}


def test_removal_updates_gateway_identity_and_jellyfin_fingerprint(listener, series_catalog, monkeypatch):
    from e2proxy import jellyfin_sync, xtream_config, xtream_gateway
    vod = wurlitzer.iptv_vod
    provider = series_catalog[0]
    monkeypatch.setattr(xtream_gateway, "_provider", lambda _settings: provider)
    monkeypatch.setattr(xtream_config, "get_settings", lambda: {"provider_id": "p1"})
    assert series_request(listener, "/api/add", mode="all")[0] == 200
    before = {ep["_item_id"]: ep["id"] for ep in xtream_gateway._vod_snapshot(provider)[3]}
    fingerprint = jellyfin_sync._fingerprint()
    notified = []
    monkeypatch.setattr(vod, "_selection_changed", lambda: notified.append(jellyfin_sync._fingerprint()))
    assert series_request(listener, "/api/remove", scope="episode", target="101")[0] == 200
    after = {ep["_item_id"]: ep["id"] for ep in xtream_gateway._vod_snapshot(provider)[3]}
    assert after == {ident: value for ident, value in before.items() if ident != "101"}
    assert notified[-1] != fingerprint
    assert series_request(listener, "/api/add", mode="custom", episodes=["101"])[0] == 200
    assert {ep["_item_id"]: ep["id"] for ep in xtream_gateway._vod_snapshot(provider)[3]} == before
    assert notified[-1] == fingerprint


def test_refresh_cannot_resurrect_concurrent_removal(listener, series_catalog, monkeypatch):
    provider, episodes = series_catalog
    vod = wurlitzer.iptv_vod
    assert series_request(listener, "/api/add", mode="all")[0] == 200
    entered, resume = threading.Event(), threading.Event()
    def load(*_args):
        entered.set()
        assert resume.wait(5)
        return {"name": "Example Show", "episodes": episodes}
    monkeypatch.setattr(vod, "_load_series", load)
    worker = threading.Thread(target=vod._refresh_series, args=(provider, "7"))
    worker.start()
    try:
        assert entered.wait(5)
        assert series_request(listener, "/api/remove", scope="episode", target="101")[0] == 200
    finally:
        resume.set()
        worker.join(5)
    assert not worker.is_alive()
    assert {ep["id"] for ep in vod.get_vod_snapshot("p1")["episodes"]} == {"102", "201"}


def test_exclusions_survive_legacy_sync_and_sqlite_backup(listener, series_catalog, monkeypatch, tmp_path):
    import sqlite3
    from e2proxy import backup, sync_domains
    vod = wurlitzer.iptv_vod
    monkeypatch.setattr(vod, "load_synced_series", lambda _pairs: None)
    assert series_request(listener, "/api/add", mode="all")[0] == 200
    assert series_request(listener, "/api/remove", scope="episode", target="101")[0] == 200
    exclusions = sync_domains.vod_exclusions_export()
    legacy = sync_domains.vod_export()
    assert sync_domains.vod_apply(legacy) == []
    assert sync_domains.vod_exclusions_export() == exclusions
    assert sync_domains.vod_exclusions_apply({"p1/7": None}) == ["p1/7"]
    assert sync_domains.vod_exclusions_export() == exclusions
    copy = tmp_path / "snapshot.sqlite3"
    backup._sqlite_snapshot(str(tmp_path / "iptv_plex.sqlite3"), str(copy))
    with closing(sqlite3.connect(copy)) as db:
        assert db.execute("SELECT episodes FROM series_exclusions").fetchone() == ('["101"]',)
    with closing(vod._db()) as db, db:
        db.execute("DELETE FROM series_exclusions")
    assert sync_domains.vod_exclusions_apply(exclusions) == []
    assert {ep["id"] for ep in vod.get_vod_snapshot("p1")["episodes"]} == {"102", "201"}
    assert sync_domains.vod_exclusions_export() == exclusions


@pytest.mark.parametrize("mobile", [False, True])
def test_series_disclosure_and_scoped_removal_in_browser(listener, series_catalog, tmp_path, mobile):
    playwright = pytest.importorskip("playwright.sync_api")
    chrome = (shutil.which("google-chrome") or shutil.which("chromium") or
              "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    if not Path(chrome).is_file():
        pytest.skip("Chrome/Chromium is not available")
    vod = wurlitzer.iptv_vod
    assert series_request(listener, "/api/add", mode="all")[0] == 200
    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=chrome, headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page(viewport={"width": 390 if mobile else 1280, "height": 844},
                                    locale="en", has_touch=mobile, is_mobile=mobile)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(f"http://127.0.0.1:{listener.server_port}/")
            page.locator("#query").fill("example show")
            page.locator("#submit").click()
            toggle = page.get_by_role("button", name="▶ Series details")
            toggle.wait_for()
            assert toggle.bounding_box()["height"] >= 44
            if mobile:
                toggle.tap()
            else:
                toggle.focus()
                page.keyboard.press("Enter")
            page.locator("details.season").first.locator("summary").wait_for()
            assert page.locator("#results select").count() == 0
            page.locator("details.season").first.locator("summary").click()
            first = page.get_by_role("listitem").filter(has_text="S1 E1 · First")
            assert first.get_by_role("button", name="Preview").bounding_box()["height"] >= 44
            assert first.get_by_role("button", name="Add episode").bounding_box()["height"] >= 44
            page.screenshot(path=str(tmp_path / ("search-phone.png" if mobile else "search-desktop.png")),
                            full_page=True)
            page.route("**/preview?*", lambda route: route.fulfill(status=404, body="synthetic preview"))
            if mobile:
                first.get_by_role("button", name="Preview").tap()
            else:
                first.get_by_role("button", name="Preview").click()
            page.locator("#player[open]").wait_for()
            assert "kind=episode" in page.locator("#video").get_attribute("src")
            assert "id=101" in page.locator("#video").get_attribute("src")
            page.get_by_role("button", name="Close", exact=True).click()
            assert page.get_by_role("button", name="▼ Series details").get_attribute("aria-expanded") == "true"
            page.get_by_role("button", name="▼ Series details").click()
            assert page.locator(".episodes").count() == 0
            page.get_by_role("button", name="Manage shared selection").click()
            page.get_by_role("button", name="▶ Series details").click()
            season = page.locator("details.season").filter(has=page.locator("summary", has_text="Season 1"))
            summary = season.locator("summary")
            summary.wait_for()
            assert summary.bounding_box()["height"] >= 44
            if mobile:
                summary.tap()
            else:
                summary.click()
            episode = season.get_by_role("listitem").filter(has_text="S1 E1 · First")
            page.screenshot(path=str(tmp_path / ("manage-phone.png" if mobile else "manage-desktop.png")),
                            full_page=True)
            confirmations = []
            def decline(dialog):
                confirmations.append(dialog.message)
                dialog.dismiss()
            page.on("dialog", decline)
            if mobile:
                episode.get_by_role("button", name="Remove episode").tap()
            else:
                episode.get_by_role("button", name="Remove episode").click()
            assert "all users" in confirmations[-1] and "S1 E1" in confirmations[-1]
            assert "11.5" in confirmations[-1] and "rollbacks do not enforce" in confirmations[-1]
            assert len(vod.get_vod_snapshot("p1")["episodes"]) == 3
            page.remove_listener("dialog", decline)
            page.on("dialog", lambda dialog: dialog.accept())
            episode.get_by_role("button", name="Remove episode").click()
            page.get_by_text("Saved. Jellyfin sync is not configured or unavailable.").wait_for()
            assert {ep["id"] for ep in vod.get_vod_snapshot("p1")["episodes"]} == {"102", "201"}
            page.get_by_role("button", name="▶ Series details").click()
            page.locator("details.season").first.locator("summary").click()
            page.locator("details.season").first.get_by_role("button", name="Remove season", exact=True).click()
            page.get_by_text("Saved. Jellyfin sync is not configured or unavailable.").wait_for()
            assert {ep["id"] for ep in vod.get_vod_snapshot("p1")["episodes"]} == {"201"}
            page.get_by_role("button", name="▶ Series details").click()
            page.get_by_role("button", name="Remove whole series").wait_for()
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            page.screenshot(path=str(tmp_path / ("series-phone.png" if mobile else "series-desktop.png")),
                            full_page=True)
            page.get_by_role("button", name="Remove whole series").click()
            page.get_by_text("Saved. Jellyfin sync is not configured or unavailable.").wait_for()
            assert page.locator(".result").count() == 0
            assert not errors
        finally:
            browser.close()


def test_phone_episode_lists_can_add_and_remove_beyond_first_page(listener, series_catalog):
    playwright = pytest.importorskip("playwright.sync_api")
    chrome = (shutil.which("google-chrome") or shutil.which("chromium") or
              "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    if not Path(chrome).is_file():
        pytest.skip("Chrome/Chromium is not available")
    series_catalog[1].extend(
        {"id": f"x{number}", "name": f"Episode {number}", "season": 1, "episode": number, "extension": "mp4"}
        for number in range(3, 55))
    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=chrome, headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page(viewport={"width": 390, "height": 844}, locale="en",
                                    has_touch=True, is_mobile=True)
            page.on("dialog", lambda dialog: dialog.accept())
            page.goto(f"http://127.0.0.1:{listener.server_port}/")
            page.locator("#query").fill("example show")
            page.locator("#submit").click()
            page.get_by_role("button", name="▶ Series details").tap()
            season = page.locator("details.season").first
            season.locator("summary").tap()
            assert season.get_by_role("listitem").count() == 50
            season.get_by_role("button", name="More episodes").tap()
            assert season.get_by_role("listitem").count() == 54
            episode = season.get_by_role("listitem").filter(has_text="S1 E54 · Episode 54")
            episode.get_by_role("button", name="Add episode").tap()
            page.get_by_text("Saved. Jellyfin sync is not configured or unavailable.").wait_for()
            assert [ep["id"] for ep in wurlitzer.iptv_vod.get_vod_snapshot("p1")["episodes"]] == ["x54"]
            page.get_by_role("button", name="Manage shared selection").tap()
            page.get_by_role("button", name="▶ Series details").tap()
            page.locator("details.season").first.locator("summary").tap()
            page.get_by_role("listitem").filter(has_text="S1 E54 · Episode 54").get_by_role(
                "button", name="Remove episode").tap()
            page.get_by_text("Saved. Jellyfin sync is not configured or unavailable.").wait_for()
            assert wurlitzer.iptv_vod.get_vod_snapshot("p1")["episodes"] == []
        finally:
            browser.close()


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
                                      {**wurlitzer.DEFAULTS, "enabled": False, "external": True}, "127.0.0.1",
                                      {"Content-Type": "application/json"})
    assert wurlitzer.save_settings_api(request_data)["ok"]
    assert not wurlitzer.settings()["enabled"]
    assert wurlitzer.external_access()
    assert "external" not in wurlitzer.settings()          # older versions must still read the file
    assert (listener.server_port != wurlitzer.settings()["port"])
    request_data.data["external"] = "no"
    assert wurlitzer.save_settings_api(request_data)[1] == 400
    assert wurlitzer.external_access()
    del request_data.data["external"]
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
