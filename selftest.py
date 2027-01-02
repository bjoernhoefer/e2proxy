#!/usr/bin/env python3
"""Container selftest – run by CI (test.yml) and by pi-deploy on the Pi before a
rollout is accepted:  docker exec <container> python3 /app/selftest.py

Exit 0 = healthy. Checks only what must hold on every host, without a receiver:
API health, WebUI served + its embedded JS self-check, ffmpeg can transcode
with the codecs the stream profiles use, configuration backups archive and
encrypt (in a temporary directory).
"""
import json
import io
import http.server
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
import types
import urllib.parse
import urllib.request
from unittest.mock import patch

BASE = os.environ.get("E2PROXY_SELFTEST_URL", "http://127.0.0.1:8888")
LOGO_BASE = os.environ.get("E2PROXY_SELFTEST_LOGO_URL", "http://127.0.0.1:8889")
BUILD_INFO = pathlib.Path("/app/build-info.json")


def get(path, timeout=5):
    with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
        return r.status, r.read().decode("utf-8", "replace")


def check_health():
    deadline = time.time() + 60
    while True:
        try:
            status, body = get("/api/health")
            assert status == 200 and json.loads(body).get("ok"), body[:200]
            return
        except Exception:
            if time.time() > deadline:
                raise
            time.sleep(2)


def check_version():
    from e2proxy.version import BUILD_BRANCH, BUILD_SEQ, INTERNAL_VERSION, VERSION

    if BUILD_INFO.exists() or pathlib.Path(__file__).resolve() == pathlib.Path("/app/selftest.py"):
        info = json.loads(BUILD_INFO.read_text())
        assert os.environ.get("E2PROXY_BUILD_SEQ") == info["sha"], "container build SHA was overridden"
        assert BUILD_BRANCH == info["branch"] and BUILD_SEQ == info["sha"][:7], "container build was overridden"
        expected = f"{VERSION}+{info['branch'].split('/')[-1]}.{info['sha'][:7]}"
    else:
        expected = INTERNAL_VERSION

    status, body = get("/api/version")
    assert status == 200 and json.loads(body).get("internal_version") == expected, \
        "running API version differs from this container's build"


def check_ui():
    for path in ("/", "/settings", "/epg-browser", "/iptv",
                 "/iptv?tab=channels", "/iptv?tab=logos", "/iptv?tab=settings",
                 "/iptv?tab=rules"):
        status, body = get(path, timeout=15)
        assert status == 200 and "</html>" in body.lower(), f"{path}: {status}"
        if path == "/":
            assert "/api/favorites/add" in body and "btn-favorite" in body, "IPTV favorite action missing"
            assert 'id="home-layout"' in body and 'id="home-player"' in body, "home layout missing"
            assert 'href="/iptv"' in body, "IPTV VOD page link missing"
            assert 'data-i18n="nav.iptv">Media Management' in body, "media management entry missing"
            assert 'href="/settings/senders"' not in body, "duplicate favorites entry still on main page"
            assert 'id="iptv-slots"' not in body and "refreshIptvSlots" not in body, "IPTV slots still shown"
        if path == "/iptv":
            assert "/api/iptv/plex/series" in body and "vod-movies-tab" in body
            assert "iptvCatalogMessage" in body and "vod.catalog_partial" in body, \
                "catalogue partial-result handling missing"
            assert 'data-i18n="vod.warning"' in body and "remain to be verified" in body, \
                "Plex compatibility warning missing"
        assert '<a class="logo" href="/"' in body, f"{path}: logo does not link home"
        if path.startswith("/iptv"):
            assert 'class="media-workspace-nav"' in body and 'media-workspace-content' in body, \
                "media management layout missing"
            assert 'data-i18n="hub.title">Media Management' in body, "media management title missing"
            for tab in ("channels", "vod", "settings", "rules"):
                assert f'href="/iptv?tab={tab}"' in body, "IPTV workspace navigation missing"
        if path == "/iptv?tab=logos":
            assert 'id="cm-logo-dialog"' in body and 'id="cm-epg-dialog"' in body, "logo/EPG picker missing"
        if path == "/settings":   # v5.2/5.3: only receiver roles Stream / Record
            assert "e2proxy-layout-v1:" in body and "layout.edit" in body, "page customization missing"
            assert "applyReceiverRoles" in body and ">Record</th>" in body, "receiver roles missing"
            assert "<th>Default</th>" not in body, "legacy Default column still shown"
            assert 'id="tab-iptv"' not in body and 'id="iptv-password"' not in body, \
                "IPTV settings still duplicated in /settings"
            assert "/settings/senders" not in body, "legacy favorites link still in /settings"
            assert 'class="log-component"' in body and "logComponentQuery" in body, "log filter missing"
            assert 'id="tab-backup"' in body and "bkpLoad" in body, "backup tab missing"
            assert 'id="logo-public-url"' in body and "saveLogoServer" in body, "logo settings missing"
        if path == "/iptv?tab=settings":
            assert 'id="tab-iptv"' in body and 'id="iptv-password"' in body, "IPTV settings missing"
            assert "iptv.details" in body and "iptv.details_max" in body, "provider details missing"
            assert "/api/iptv/catalog/update" in body and "iptvCatalogMessage" in body, \
                "provider catalogue update missing"
            for kind in ("live", "movies", "series"):
                assert f'id="iptv-catalog-limit-{kind}"' in body, "category limit missing"
            assert 'id="iptv-jellyfin-mode"' not in body and 'id="iptv-jellyfin-url"' in body
        if path == "/iptv?tab=channels":
            assert "/api/media/channels" in body, "unified channel list missing"
            assert "/api/media/channel/merge" in body, "explicit channel merge missing"
            assert "/api/channel-media/logos" in body, "sender logo picker missing"
            assert "/api/folders" in body, "bouquet editor missing"
            assert 'id="picker-source"' in body and "/api/channel-favorite-sources" in body, \
                "source picker missing"
        if path == "/iptv?tab=rules":
            assert "/api/media/rules" in body and "/simulate" in body, "source rule simulator missing"
            assert 'id="workspace-rules"' in body and "e2proxy-layout-v1:" in body, "rules layout missing"


def check_unified_channels():
    from e2proxy import channels, favorites, iptv, iptv_catalog, source_policy
    from e2proxy.extensions import Request

    source_policy.run_selftest()
    favorite = {"name": "Example", "source_bindings": [
        {"ref": "sat:1", "node_id": "remote"}, {"ref": "iptv:test:1"}]}
    with tempfile.TemporaryDirectory() as directory, \
         patch.object(iptv, "DATA_DIR", directory), \
         patch.object(iptv, "get_providers", return_value=[{"id": "test"}]), \
         patch.object(favorites, "get_favorites", return_value=[favorite]), \
         patch.object(channels, "get_sat_channels", return_value=[
             {"ref": "sat:1", "name": "Example", "bouquet": "Test"}]):
        with iptv_catalog._db() as db:
            db.execute("INSERT INTO items VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       ("test", "live", "1", "Example", "other", "", "", "example"))
        def request(**query):
            return Request("GET", "", query, {}, "127.0.0.1")
        favorite_sources = channels.browse_favorite_sources(request(source="iptv"))
        assert favorite_sources["items"] == [{"ref": "iptv:test:1", "name": "Example"}]
        results = channels.search_channels(request(q="Example"))
        assert [item["ref"] for item in results["items"]] == ["sat:1", "iptv:test:1"]
        sat = channels.search_channels(request(q="Example", source="sat"))
        assert [item["ref"] for item in sat["items"]] == ["sat:1"]


def check_iptv_settings():
    from e2proxy import iptv
    from e2proxy.extensions import Request

    with tempfile.TemporaryDirectory() as d, \
         patch.object(iptv, "DATA_DIR", d), \
         patch.object(iptv, "SETTINGS_FILE", os.path.join(d, "iptv.json")):
        req = Request("POST", "/api/iptv/settings", {}, {
            "url": "https://example.invalid", "username": "test", "password": "test",
            "expires": ""}, "127.0.0.1")
        assert iptv.save_settings(req)["ok"]
        public = iptv.get_settings(req)
        assert public["has_password"] and "password" not in public
        details = iptv._connection_details({"status": "Active", "max_connections": "2",
                                           "password": "do-not-expose"})
        assert details == {"status": "active", "max_connections": 2}
        req.data = {"name": "Second", "url": "https://example.invalid",
                    "username": "test2", "password": "test2", "stream": True}
        assert iptv.save_provider(req)["ok"]
        providers = iptv.list_providers(req)["providers"]
        assert len(providers) == 2 and providers[1]["stream"] and "password" not in providers[1]
        assert providers[1]["catalog_limits_mb"] == {"live": 48, "movies": 48, "series": 48}
        req.data = {**providers[1], "password": "test2",
                    "urls": ["https://example.invalid", "https://second.invalid"]}
        assert iptv.save_provider(req)["ok"]
        req.data.update(password="", url="https://second.invalid")
        assert iptv.save_provider(req)["provider"]["url"] == "https://second.invalid"
        assert iptv.delete_settings(req)["ok"] and iptv.get_settings(req)["has_password"]
        req.data = {"id": providers[1]["id"]}
        assert iptv.delete_provider(req)["ok"] and not iptv.get_settings(req)["has_password"]


def check_iptv_favorite():
    from e2proxy import config, favorites

    with tempfile.TemporaryDirectory() as d, \
         patch.object(config, "CONFIG_FILE", os.path.join(d, "config.json")), \
         patch.object(config, "_config", {}), \
         patch.object(favorites, "FAVORITES_FILE", os.path.join(d, "favorites.json")):
        favorite = {"ref": "iptv:demo:42", "name": "Demo"}
        result, status = favorites.add_iptv_favorite(favorite)
        assert status == 200 and result["added"]
        result, status = favorites.add_iptv_favorite(favorite)
        assert status == 200 and not result["added"]
        saved = favorites.get_favorites()
        assert saved[0]["ref"] == favorite["ref"] and saved[0]["name"] == favorite["name"]
        assert saved[0]["folders"] == ["favorites"] and saved[0]["channel_number"] == 1
        assert saved[0]["jellyfin"] is False, "new favorites must be opt-in for Jellyfin"


def check_openwebif_favorites():
    from e2proxy import openwebif

    favorites = [("1:0:1:A:1:1:0:0:0:0:", "Before")]
    with patch.object(openwebif, "_owif_bouquets", lambda: [
            ({"id": "favorites", "name": openwebif._OWIF_FAV_BNAME}, list(favorites))] if favorites else []):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), openwebif.OpenWebifHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            query = urllib.parse.urlencode({"sRef": openwebif._OWIF_FAV_BREF})
            previous = ""
            for client, name in (("one", "Before"), ("two", "After")):
                favorites[0] = (favorites[0][0], name)
                request = urllib.request.Request(
                    f"http://127.0.0.1:{server.server_port}/api/getservices?{query}",
                    headers={"User-Agent": f"e2proxy-probe-{client}", "If-None-Match": previous})
                with urllib.request.urlopen(request, timeout=3) as response:
                    assert response.status == 200
                    assert "no-store" in response.headers.get("Cache-Control", ""), "cacheable favorites"
                    revision = response.headers.get("X-E2proxy-List-Revision")
                    assert revision and revision != previous, "unchanged list revision"
                    previous = revision
                    assert json.load(response)["services"][0]["servicename"] == name, "stale favorites"
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


def check_jellyfin_contract():
    from e2proxy import config, epg

    cfg = {"transcode_profiles": {}, "device_profiles": {}}
    assert config.migrate_jellyfin_profile(cfg)
    profile = cfg["device_profiles"]["jellyfin"]
    assert profile["transcode_profile"] == "pass" and profile["shared_stream"]
    assert cfg["transcode_profiles"]["pass"]["codec"] == "pass"
    assert epg.filter_epg_xml(
        '<tv><channel id="a"/><channel id="b"/><programme channel="a"/><programme channel="b"/></tv>',
        {"a"},
    ).count("<channel") == 1
    deduped = epg.filter_epg_xml(
        '<tv><programme channel="a" start="20260101100000 +0000"><title>T</title></programme>'
        '<programme channel="a" start="20260101100002 +0000"><title>T</title></programme>'
        '<programme channel="s" start="20260101100000 +0000"><title>S</title></programme></tv>',
        {"a", "b"}, {"b": "s"})
    assert deduped.count(">T<") == 1, "duplicate provider programmes kept"
    assert 'channel="b"' in deduped, "linked SAT guide missing for new favorite"
    cfg["jellyfin_token"] = "legacy"
    assert config.migrate_jellyfin_profile(cfg) and "jellyfin_token" not in cfg
    check_shared_stream_stall()


def check_shared_stream_stall():
    """Raw fan-out survives a short client stall with small socket reads."""
    from e2proxy import stream_share

    class Source:
        left = 600

        def read(self, size):
            time.sleep(0.0005)
            self.left -= 1
            return b"\x47" * 1316 if self.left >= 0 else b""

        def close(self):
            pass

    subscription = stream_share.subscribe("selftest:stall", Source)
    received = 0
    for index, chunk in enumerate(subscription):
        received += len(chunk)
        if index == 10:
            time.sleep(0.2)
    subscription.close()
    assert received == 600 * 1316, received
    assert stream_share._queued_bytes == 0

    # A provider start burst pauses the upstream: a slow client gets it without a gap.
    class Burst:
        left = 200

        def read(self, size):
            self.left -= 1
            return b"\x00" * 50 + (b"\x47" + bytes(187)) * 5 if self.left >= 0 else b""

        def close(self):
            pass

    limit = stream_share.SUBSCRIBER_MAX_BYTES
    stream_share.SUBSCRIBER_MAX_BYTES = 64 * 1000
    try:
        burst = stream_share.subscribe("selftest:burst", Burst)
        time.sleep(0.2)
        chunks = list(burst)
        burst.close()
    finally:
        stream_share.SUBSCRIBER_MAX_BYTES = limit
    assert not burst.inbox.skips and sum(map(len, chunks)) == 200 * 990, burst.inbox.skips
    assert stream_share._queued_bytes == 0

    # WebUI stop ends a stream and its clients; a hub without clients stops reading.
    class Endless:
        def read(self, size):
            time.sleep(0.001)
            return b"\x47" * 1316

        def close(self):
            pass

    endless = stream_share.subscribe("selftest:stop", Endless, label="Selftest")
    next(iter(endless))
    assert [row["label"] for row in stream_share.active(("selftest:stop",))] == ["Selftest"]
    assert stream_share.stop("selftest:stop")
    for _ in endless:
        pass
    endless.close()
    hub = stream_share.subscribe("selftest:orphan", Endless)
    next(iter(hub))
    hub.close()
    deadline = time.monotonic() + 3
    while not hub.hub.ended and time.monotonic() < deadline:
        time.sleep(0.01)
    assert hub.hub.ended and not stream_share.active(("selftest:",))
    assert stream_share._queued_bytes == 0


def check_xtream_gateway():
    from e2proxy import epg, iptv, iptv_catalog, iptv_vod, xtream_config, xtream_gateway
    from e2proxy.extensions import Request

    provider = {"id": "test-provider", "name": "Test",
                "username": "provider", "password": "provider-test",
                "jellyfin_mode": "proxy", "url": "https://example.invalid",
                "stream": True, "record": True}
    snapshot = {
        "folders": [{"id": "movies", "kind": "movie", "name": "Movies"},
                    {"id": "series", "kind": "series", "name": "Series"}],
        "movies": [{"id": "12", "name": "Movie", "extension": "mp4", "folder_ids": ["movies"]}],
        "series": [{"id": "13", "name": "Show", "folder_ids": ["series"]}],
        "episodes": [{"id": "14", "series_id": "13", "name": "Episode",
                      "season": 1, "episode": 1, "extension": "mkv", "folder_ids": ["series"]}],
    }

    class Handler:
        command = "GET"
        client_address = ("127.0.0.1", 1)
        headers = {}

        def __init__(self):
            self.status = None
            self.headers = {}
            self.data = None
            self.wfile = io.BytesIO()

        def send_json(self, data, status=200):
            self.status, self.data = status, data

        def send_text(self, text, status=200):
            self.status, self.data = status, text

        def send_response(self, status):
            self.status = status

        def send_header(self, name, value):
            self.headers[name] = value

        def end_headers(self):
            pass

    def call(path):
        handler = Handler()
        assert xtream_gateway.handle(handler, urllib.parse.urlsplit(path))
        return handler

    with tempfile.TemporaryDirectory() as directory, \
         patch.object(iptv, "DATA_DIR", directory), \
         patch.object(iptv, "get_providers", return_value=[provider]), \
         patch.object(iptv, "get_provider", return_value=provider), \
         patch.object(iptv_vod, "get_vod_snapshot", return_value=snapshot), \
         patch.object(iptv_catalog, "get_live_item", return_value={"extension": "ts"}), \
         patch.object(xtream_gateway, "get_channel_folders", return_value=[
             {"id": "favorites", "name": "Favoriten", "jellyfin": True,
              "jellyfin_scope": "selected"},
             {"id": "tv", "name": "TV", "jellyfin": False}]), \
         patch.object(xtream_gateway, "get_favorites", return_value=[
             {"ref": "iptv:test-provider:42", "name": "News", "folders": ["favorites"]},
             {"ref": "iptv:test-provider:43", "name": "Off", "folders": ["favorites"],
              "jellyfin": False}]), \
         patch.object(epg, "get_epg_xml", return_value='<tv><channel id="iptv_test-provider_42"/></tv>'):
        request = Request("POST", "", {}, {"enabled": True, "username": "gateway",
                          "password": "gateway-test", "provider_id": "test-provider"}, "127.0.0.1")
        assert xtream_config.save_settings_api(request)["ok"]
        query = "?username=gateway&password=gateway-test&action="
        live_streams = call("/player_api.php" + query + "get_live_streams").data
        assert [item["name"] for item in live_streams] == ["News"], "disabled favorite/folder exposed"
        assert live_streams[0]["num"] == 1, "live number does not follow e2proxy order"
        live = live_streams[0]
        movie = call("/player_api.php" + query + "get_vod_streams").data[0]
        show = call("/player_api.php" + query + "get_series").data[0]
        series = call("/player_api.php" + query + "get_series_info&series_id=" +
                      str(show["series_id"])).data
        episode = series["episodes"]["1"][0]
        for kind, ident, extension in (("live", live["stream_id"], "ts"),
                                       ("movie", movie["stream_id"], "mp4"),
                                       ("series", episode["id"], "mkv")):
            response = call(f"/{kind}/gateway/gateway-test/{ident}.{extension}")
            assert response.status == 302 and response.headers["Location"].startswith(
                f"https://example.invalid/{kind}/")
        provider["url"] = "https://second.invalid"
        response = call(f"/live/gateway/gateway-test/{live['stream_id']}.ts")
        assert response.headers["Location"].startswith("https://second.invalid/live/")
        request = Request("POST", "/api/xtream/settings", {}, {"delivery": "vod_redirect"}, "127.0.0.1")
        assert xtream_config.save_settings_api(request)["ok"]
        response = call(f"/movie/gateway/gateway-test/{movie['stream_id']}.mp4")
        assert response.headers["Location"].startswith("https://second.invalid/movie/")
        response = call(f"/live/gateway/gateway-test/{live['stream_id']}.ts")
        assert response.headers["Location"].startswith("/stream?"), "live TV left the pool"
        assert call("/xmltv.php?username=gateway&password=gateway-test").status == 200
        assert call("/live/gateway/wrong/1.ts").status == 401


def check_iptv_catalog():
    from e2proxy import iptv, iptv_catalog
    from e2proxy.extensions import Request

    def fake_download(provider, kind, path, byte_limit, progress):
        id_key = iptv_catalog.KINDS[kind][1]
        payload = json.dumps([{id_key: "1", "name": "Österreich"}]).encode()
        with open(path, "wb") as target:
            target.write(payload)
        progress(len(payload))
        return len(payload)

    with tempfile.TemporaryDirectory() as d, \
         patch.object(iptv, "DATA_DIR", d), \
         patch.object(iptv, "SETTINGS_FILE", os.path.join(d, "iptv.json")), \
         patch.object(iptv_catalog, "_download_catalogue", side_effect=fake_download), \
         patch.object(iptv_catalog, "_fetch_epg", return_value=(0, 0)), \
         patch.object(iptv_catalog.log, "info"), \
         patch.object(iptv_catalog.log, "warning"):
        req = Request("POST", "", {}, {"name": "Test", "url": "https://example.invalid",
                                      "username": "test", "password": "test"}, "127.0.0.1")
        provider_id = iptv.save_provider(req)["provider"]["id"]
        req.data = {"id": provider_id, "schema_notes": "live: stream_id"}
        assert iptv.save_provider_schema(req)["ok"]
        req.data = {"id": provider_id, "kind": "live"}
        url = iptv_catalog.catalogue_url(req)["url"]
        assert "action=get_live_streams" in url and "password=test" in url
        req.query = {"id": provider_id, "kind": "live"}
        exported = iptv_catalog.download_catalogue(req)
        try:
            with open(exported.path, "rb") as source:
                assert json.load(source)[0]["name"] == "Österreich"
        finally:
            exported.cleanup()
        req.data = {"id": provider_id}
        assert iptv_catalog.inspect(req)["ok"]
        req.query = {"id": provider_id}
        deadline = time.monotonic() + 10
        while iptv_catalog.status(req)["running"] and time.monotonic() < deadline:
            time.sleep(0.05)
        state = iptv_catalog.status(req)
        assert state["result"] is True
        assert state["provider_limit_bytes"] == {kind: 48 * 1024 * 1024
                                                   for kind in iptv.CATALOG_KINDS}
        req.data = {"id": provider_id}
        assert iptv_catalog.refresh(req)["ok"]
        deadline = time.monotonic() + 10
        while iptv_catalog.status(req)["running"] and time.monotonic() < deadline:
            time.sleep(0.05)
        assert iptv_catalog.status(req)["result"] is True
        req.query.update(kind="live", q="osterreich")
        assert iptv_catalog.search(req)["items"][0]["name"] == "Österreich"
        req.query = {"id": provider_id}
        bouquets = iptv_catalog.live_bouquets(req)["bouquets"]
        assert len(bouquets) == 1 and bouquets[0]["count"] == 1
        req.query["category"] = bouquets[0]["id"]
        page = iptv_catalog.live_bouquet_channels(req)
        assert page["items"][0]["name"] == "Österreich" and not page["more"]
        req.data = {"id": provider_id}
        with patch.object(iptv_catalog, "_idle_provider", return_value=False):
            assert iptv_catalog.update_catalogue(req)["ok"]
            deadline = time.monotonic() + 10
            while iptv_catalog.status(req)["running"] and time.monotonic() < deadline:
                time.sleep(0.05)
            assert iptv_catalog.status(req)["reason"] == "provider_busy_or_unknown"
        with patch.object(iptv_catalog, "_idle_provider", return_value=True):
            assert iptv_catalog.update_catalogue(req)["ok"]
            deadline = time.monotonic() + 10
            while iptv_catalog.status(req)["running"] and time.monotonic() < deadline:
                time.sleep(0.05)
            assert iptv_catalog.status(req)["result"] is True
        with patch.object(iptv_catalog, "_idle_provider", return_value=True), \
             patch.object(iptv_catalog, "_fetch_epg",
                          side_effect=iptv_catalog.CatalogueError("empty_epg")):
            assert iptv_catalog.update_catalogue(req)["ok"]
            deadline = time.monotonic() + 10
            while iptv_catalog.status(req)["running"] and time.monotonic() < deadline:
                time.sleep(0.05)
            state = iptv_catalog.status(req)
            assert state["result"] is False and state["stage"] == "epg"
            assert state["reason"] == "empty_epg" and state["completed"] == ["live", "movies", "series"]
        req.query = {"id": provider_id}
        assert iptv_catalog.inspect(req)["ok"]
        deadline = time.monotonic() + 10
        while iptv_catalog.status(req)["running"] and time.monotonic() < deadline:
            time.sleep(0.05)
        with patch.object(iptv_catalog, "_import_catalogue_kind",
                          side_effect=iptv_catalog.CatalogueError("duplicate_identifier", item_index=2)):
            req.data = {"id": provider_id}
            assert iptv_catalog.refresh(req)["ok"]
            deadline = time.monotonic() + 10
            while iptv_catalog.status(req)["running"] and time.monotonic() < deadline:
                time.sleep(0.05)
            state = iptv_catalog.status(req)
            assert state["result"] is False and state["stage"] == "live"
            assert state["reason"] == "duplicate_identifier" and state["details"] == {"item_index": 2}


def check_iptv_xmltv():
    from e2proxy import iptv, iptv_catalog

    class Response(io.BytesIO):
        headers = {}

    class Opener:
        def __init__(self, payload):
            self.payload = payload

        def open(self, request, timeout):
            return Response(self.payload)

    provider = {"id": "test", "url": "https://example.invalid", "username": "u", "password": "p"}
    safe = (b'<!DOCTYPE tv SYSTEM "xmltv.dtd"><tv>'
            b'<channel id="ard.de"><display-name>Das Erste HD</display-name></channel>'
            b'<channel id="other"><display-name>Other</display-name></channel>'
            b'<programme channel="other" stop="20991231000000 +0000"><title>X</title></programme>'
            b'<programme channel="ard.de" stop="20991231000000 +0000"><title>News</title>'
            b'</programme><programme channel="ard.de" stop="20000101000000 +0000">'
            b'<title>Old</title></programme></tv>')
    unsafe = b'<!DOCTYPE tv [<!ENTITY x "x">]><tv><programme>&x;</programme></tv>'
    with tempfile.TemporaryDirectory() as d, \
         patch.object(iptv, "DATA_DIR", d), \
         patch.object(iptv_catalog, "_same_account", return_value=True):
        # Name matching: catalogue channel without epg id, display name with prefix/suffix.
        wanted = (set(), {"daserste"})
        with patch.object(iptv_catalog.urllib.request, "build_opener", return_value=Opener(safe)):
            assert iptv_catalog._fetch_epg(provider, wanted)[1] == 1
        with patch.object(iptv_catalog.urllib.request, "build_opener", return_value=Opener(unsafe)):
            try:
                iptv_catalog._fetch_epg(provider, wanted)
            except iptv_catalog.CatalogueError as exc:
                assert exc.reason == "xml_dtd"
            else:
                raise AssertionError("Internal DTD was accepted")
        with open(iptv_catalog.epg_path(provider["id"]), "rb") as cached:
            stored = cached.read()
        assert b"News" in stored and b">X<" not in stored and b"Old" not in stored, stored
        assert iptv_catalog.load_epg_meta("test")["keys"] == {"daserste": "ard.de"}


def check_channel_media():
    """Synthetic: name matching and the IPTV EPG priority, no persistent data."""
    from e2proxy import epg
    from e2proxy.logos import logo_key

    assert logo_key("PRIME: DAS ERSTE ᴿᴬᵂ") == logo_key("Das Erste HD") == "daserste"
    favorites = [{"ref": "iptv:p:1", "name": "A", "epg_ref": "1:0:1:A:"},
                 {"ref": "iptv:p:2", "name": "B", "epg_ref": "1:0:1:A:"}]
    events = {"1:0:1:A:": [{"begin_timestamp": 1, "duration_sec": 60, "title": "SAT"}]}
    with patch.object(epg, "load_favorites", return_value=favorites):
        linked = epg.apply_epg_links(events, covered={"iptv:p:2"})
    assert linked.get("iptv:p:1") == events["1:0:1:A:"] and "iptv:p:2" not in linked
    status, body = get("/api/channel-media", timeout=15)
    assert status == 200 and json.loads(body)["ok"], f"channel-media API: {status}"


def check_webui_selfcheck():
    with tempfile.TemporaryDirectory() as d:
        r = subprocess.run([sys.executable, "-m", "e2proxy", "--selfcheck"],
                           cwd=os.path.dirname(os.path.abspath(__file__)),
                           env={**os.environ, "E2PROXY_DATA_DIR": d},
                           capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, (r.stdout + r.stderr)[-1500:]


def check_log_filter():
    from e2proxy import logs

    for path in ("/api/logs?component=iptv", "/api/logs/history?hours=all&component=iptv&scope=recent"):
        try:
            status, body = get(path)
        except OSError as exc:
            raise RuntimeError(f"{path}: {type(exc).__name__}") from exc
        data = json.loads(body)
        assert status == 200 and data["ok"]
        assert all(entry["component"] == "iptv" for entry in data["entries"])
        if "history" in path:
            assert data["scope"] == "recent"
    with tempfile.TemporaryDirectory() as d, patch.object(logs, "DATA_DIR", d):
        with open(os.path.join(d, "e2proxy.log"), "w", encoding="utf-8") as f:
            f.write("2026-12-05 12:00:00 [INFO] [component=iptv source=iptv] marker\n")
            f.write("2026-12-05 12:00:01 [INFO] [component=sat source=receivers] other\n")
        entries = logs.get_log_entries_from_disk(components=["iptv"], recent_bytes=1024)
        assert [entry["msg"] for entry in entries] == ["marker"]


def check_plex_lineup():
    from e2proxy import hdhr, openwebif

    refs = ["1:0:1:A:1:1:1:0:0:0:", "1:0:1:B:1:1:1:0:0:0:"]
    channels = [{"name": name, "ref": ref} for name, ref in zip(("A", "B"), refs)]
    with patch.object(hdhr, "get_channels", return_value=channels), \
         patch.object(hdhr, "get_channel_folders", return_value=[{"id": "favorites"}]), \
         patch.object(hdhr, "get_favorites", side_effect=[channels, channels[::-1]]), \
         patch.object(hdhr, "get_proxy_host", return_value="localhost"), \
         patch.object(hdhr, "get_proxy_port", return_value=8888):
        first = hdhr.build_hdhr_lineup()
        second = hdhr.build_hdhr_lineup()
    for ref, row in zip(refs, first):
        assert row["GuideNumber"] == hdhr.ref_to_channel_id(ref)
        assert urllib.parse.parse_qs(urllib.parse.urlsplit(row["URL"]).query)["ref"] == [ref]
    assert {row["GuideName"]: row["GuideNumber"] for row in first} == {
        row["GuideName"]: row["GuideNumber"] for row in second}
    favorites = [{**channel, "folders": ["tv"], "plex": index == 0, "enigma": index == 1}
                 for index, channel in enumerate(channels)]
    bouquets = [{"id": "favorites", "name": "Favoriten"},
                {"id": "tv", "name": "My IPTV", "plex": True, "enigma": True}]
    with patch.object(hdhr, "get_channels", return_value=channels), \
         patch.object(hdhr, "get_channel_folders", return_value=bouquets), \
         patch.object(hdhr, "get_favorites", return_value=favorites), \
         patch.object(openwebif, "get_channel_folders", return_value=bouquets), \
         patch.object(openwebif, "load_favorites", return_value=favorites), \
         patch("e2proxy.iptv.get_providers", return_value=[]), \
         patch("e2proxy.iptv_catalog.get_live_channels", return_value=[]):
        assert [row["GuideName"] for row in hdhr.build_hdhr_lineup()] == ["A"]
        assert openwebif._owif_fav_list() == [], "custom bouquet duplicated into Favorites"
        assert openwebif._owif_fav_list("tv") == [(refs[1], "B")]
        bouquets[1]["plex"] = False
        bouquets[1]["enigma"] = False
        assert hdhr.build_hdhr_lineup() == [] and openwebif._owif_fav_list("tv") == []


def check_plex_logos():
    """Plex >= 1.43.5 refuses XMLTV images on private addresses."""
    from e2proxy import logo_server, logos

    with patch.object(logos, "has_custom_logo", return_value=False), \
         patch.object(logos, "get_proxy_host", return_value="192.168.1.2"), \
         patch.object(logo_server, "get_config", return_value={}):
        for name in ("ZDF HD", "Das Erste HD", "RTL HD"):
            assert logos.is_public_url(logos.get_logo_for_xmltv(name)), name
    assert not logos.is_public_url("http://192.168.1.2:8888/logos/ZDF_HD.png")
    try:
        urllib.request.urlopen(LOGO_BASE + "/api/config", timeout=5)
        raise AssertionError("logo server exposed configuration")
    except urllib.error.HTTPError as error:
        assert error.code == 404
    with tempfile.TemporaryDirectory() as tmp, \
         patch.object(logo_server, "KEY_FILE", os.path.join(tmp, "key")), \
         patch.object(logo_server, "DATA_DIR", tmp), \
         patch.object(logos, "LOGO_CACHE_DIR", os.path.join(tmp, "cache")), \
         patch.object(logos, "CUSTOM_LOGO_DIR", os.path.join(tmp, "custom")), \
         patch.object(logo_server, "get_config", return_value={"logo_public_url": "https://logos.example.com"}):
        os.mkdir(logos.LOGO_CACHE_DIR)
        png = b"\x89PNG\r\n\x1a\n" + b"x" * 200
        pathlib.Path(logos.LOGO_CACHE_DIR, "ZDF_HD.png").write_bytes(png)
        path = urllib.parse.urlsplit(logos.get_logo_for_xmltv("ZDF HD")).path
        server = logo_server.LogoServer(("127.0.0.1", 0), logo_server.LogoHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}{path}", timeout=5) as response:
                assert response.read() == png and response.headers["Content-Type"] == "image/png"
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


def check_transcode():
    """Same codec path as the H.264 stream profile, 2 s of test video in < 60 s."""
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
           "-f", "lavfi", "-i", "testsrc=duration=2:size=640x360:rate=25",
           "-f", "lavfi", "-i", "sine=duration=2",
           "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", "-f", "mpegts", "-"]
    t0 = time.time()
    r = subprocess.run(cmd, capture_output=True, timeout=60)
    assert r.returncode == 0 and len(r.stdout) > 10_000, r.stderr.decode()[-500:]
    # WebUI direct play: the same TS remuxed to fragmented MP4 without re-encoding.
    from e2proxy.config import WEB_DIRECT_PROFILE, get_transcode_profile
    from e2proxy.streaming import build_ffmpeg_cmd
    remux, ctype = build_ffmpeg_cmd(None, None, get_transcode_profile(WEB_DIRECT_PROFILE),
                                    input_url="pipe:0")
    m = subprocess.run(remux, input=r.stdout, capture_output=True, timeout=60)
    assert ctype == "video/mp4" and m.returncode == 0 and m.stdout[4:8] == b"ftyp", \
        m.stderr.decode()[-500:]
    return time.time() - t0


def check_iptv_playback():
    from e2proxy import http_proxy, iptv_stream

    class Provider(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/start":
                self.send_response(302)
                self.send_header("Location", "/media")
                self.end_headers()
            else:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"stream")

        def log_message(self, fmt, *args):
            pass

    provider = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=provider.serve_forever, daemon=True)
    thread.start()
    try:
        with iptv_stream.open_stream(f"http://127.0.0.1:{provider.server_port}/start", "selftest") as result:
            assert result.read() == b"stream"
    finally:
        provider.shutdown()
        provider.server_close()
        thread.join()

    class Handler:
        client_address = ("127.0.0.1", 1)

        def __init__(self):
            self.wfile = io.BytesIO()
            self.status = None
            self.headers = {}

        def send_response(self, status):
            self.status = status

        def send_header(self, name, value):
            self.headers[name] = value

        def end_headers(self):
            pass

        def send_text(self, text, status):
            self.status = status

    refused = Handler()
    http_proxy._note_iptv_failure(refused, 429)
    http_proxy._note_iptv_failure(refused, 503)
    http_proxy.send_iptv_failure(refused)
    assert refused.status == 503 and refused.headers.get("Retry-After") == "3", \
        "last IPTV refusal must be reported after all sources"

    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
           "testsrc=duration=2:size=160x90:rate=10", "-f", "lavfi", "-i",
           "sine=duration=2", "-c:v", "libx264", "-c:a", "aac", "-f", "mpegts", "-"]
    sample = subprocess.run(cmd, capture_output=True, timeout=30, check=True).stdout
    handler = Handler()
    profile = {"codec": "vp8", "container": "webm", "height": 90,
               "vbitrate": "300k", "abitrate": "64k"}
    assert http_proxy._transcode_iptv_stream(handler, io.BytesIO(sample), profile, "selftest")
    assert handler.status == 200 and handler.headers["Content-Type"] == "video/webm"
    output = handler.wfile.getvalue()
    assert output.startswith(b"\x1a\x45\xdf\xa3"), "invalid WebM output"
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name",
                            "-of", "csv=p=0", "pipe:0"], input=output, capture_output=True,
                           timeout=30, check=True)
    assert b"vp8" in probe.stdout and b"vorbis" in probe.stdout, "unexpected IPTV codecs"


def check_iptv_vod():
    from e2proxy import iptv, iptv_stream, iptv_vod

    with tempfile.TemporaryDirectory() as d, \
         patch.object(iptv, "DATA_DIR", d), \
         patch.object(iptv, "get_providers", return_value=[
             {"id": "test-provider", "name": "Test", "username": "test-user",
              "password": "test-pass", "url": "http://127.0.0.1:9"}]):
        legacy = pathlib.Path(d) / "iptv_plex" / "Movies"
        legacy.mkdir(parents=True)
        (legacy / "Old [12345678-9abcdef0].strm").write_text(
            "http://127.0.0.1:8888/iptv/vod/test-provider/movie/1\n")
        assert iptv_vod._cleanup_legacy_export() == 1, "legacy .strm not removed"
        assert not (pathlib.Path(d) / "iptv_plex").exists()
        with iptv_vod._db() as db, db:
            db.execute("INSERT INTO movies VALUES ('test-provider','42','Demo Movie','mp4')")
            db.execute("""INSERT INTO series_rules VALUES
                       ('test-provider','7','Demo Show','all','[]','[]')""")
            db.execute("""INSERT INTO episodes VALUES
                       ('test-provider','7','101','Pilot',1,1,'MKV')""")
        for kind, ident, folder in (("movie", "42", "movies"), ("series", "7", "series")):
            request = types.SimpleNamespace(data={"kind": kind, "provider_id": "test-provider",
                                                 "id": ident, "folder_ids": [folder]})
            assert iptv_vod.assign_folders(request)["ok"]
        snapshot = iptv_vod.get_vod_snapshot("test-provider")
        assert snapshot["movies"][0]["folder_ids"] == ["movies"]
        assert snapshot["episodes"][0]["folder_ids"] == ["series"]
        assert iptv_vod._build_tree() == {"Movies": {}, "TV": {}}, "sizeless file listed"
        iptv_vod._record_size("test-provider", "movie", "42", 1000)
        iptv_vod._record_size("test-provider", "episode", "101", 2000)
        provider = iptv.get_providers()[0]
        with patch.object(iptv_stream, "open_stream",
                          side_effect=iptv_stream.StreamOpenError("HTTP 406", status=406)):
            assert iptv_vod._probe_one(provider, "movie", "42", "mp4") is False
        empty = io.BytesIO(b"")
        empty.status = 206
        empty.headers = {"Content-Range": "bytes 0-0/2000"}
        with patch.object(iptv_stream, "open_stream", return_value=empty):
            assert iptv_vod._probe_one(provider, "episode", "101", "mkv") is False
        assert empty.closed
        state = iptv_vod.get_state(None)
        assert state["movies"][0]["delivery"]["failures"] == [{"error": "HTTP 406", "count": 1}]
        assert state["series"][0]["delivery"]["failures"] == [{"error": "empty", "count": 1}]
        tree = iptv_vod._build_tree()
        movie_dir, = tree["Movies"].values()
        movie, = movie_dir
        assert movie.startswith("Demo Movie [") and movie.endswith("].mp4"), movie
        season = tree["TV"][next(iter(tree["TV"]))]["Season 01"]
        episode, = season
        assert episode.startswith("Demo Show - S01E01 - Pilot [") and episode.endswith(".mkv")
        page = iptv_vod._listing_html("/iptv/plexfs/TV/", tree["TV"])
        assert 'href="Demo%20Show%20%5B' in page and "test-pass" not in page
        rename = types.SimpleNamespace(data={"provider_id": "test-provider", "kind": "series",
                                             "id": "7", "name": "Proper Show"})
        assert iptv_vod.save_display_name(rename)["ok"]
        assert iptv_vod.get_vod_snapshot("test-provider")["series"][0]["name"] == "Proper Show"
        assert next(iter(iptv_vod._build_tree()["TV"])).startswith("Proper Show ["), "display name"
        request = types.SimpleNamespace(data={
            "provider_id": "test-provider", "id": "7", "selected": False})
        assert iptv_vod.select_series(request)["ok"]
        assert iptv_vod._build_tree()["TV"] == {}
        assert iptv_vod.get_state(None)["series"] == []


def check_backup():
    """Backup archive holds the configuration, encrypts with the image's openssl, retention applies."""
    import shutil
    import tarfile
    from e2proxy import backup

    status, body = get("/api/backups")
    assert status == 200 and json.loads(body)["openssl"], "backup API or openssl missing"
    assert shutil.which("openssl"), "openssl missing in image"
    ram = "/dev/shm" if os.access("/dev/shm", os.W_OK) else None   # spare the SD card
    with tempfile.TemporaryDirectory(dir=ram) as d, patch.object(backup, "DATA_DIR", d), \
         patch.object(backup, "KEEP_AUTO", 2), patch.object(backup, "MIN_FREE_BYTES", 0):
        with open(os.path.join(d, "config.json"), "w") as f:
            json.dump({"receivers": []}, f)
        with open(os.path.join(d, "epg_cache.xml"), "w") as f:
            f.write("<tv/>")
        plain = backup.create("manual")
        with tarfile.open(os.path.join(d, "backups", plain["name"])) as tar:
            names = tar.getnames()
        assert "config.json" in names and "epg_cache.xml" not in names, names
        backup.set_password("selftest")
        enc = backup.create("manual")
        out = os.path.join(d, "out.tar.gz")
        subprocess.run(["openssl", "enc", "-d", *backup.OPENSSL_ARGS[:-1], "-pass", "pass:selftest",
                        "-in", os.path.join(d, "backups", enc["name"]), "-out", out], check=True, capture_output=True)
        with tarfile.open(out) as tar:
            assert "config.json" in tar.getnames()
        backup.set_password("")   # keep the retention loop fast on the Pi (no PBKDF2 per archive)
        for _ in range(backup.KEEP_AUTO + 1):
            backup.create("auto", version="selftest")
        assert sum(b["kind"] == "auto" for b in backup.list_backups()) == backup.KEEP_AUTO


def check_iptv_servers():
    """IPTV server failover tries the next server and remembers the working one locally."""
    from e2proxy import iptv_servers

    provider = {"id": "selftest", "url": "http://a.invalid", "urls": ["http://a.invalid"],
                "jellyfin_url": "http://b.invalid"}

    def opener(url):
        if url.startswith("http://a.invalid"):
            raise RuntimeError("511")
        return url

    saved = dict(iptv_servers._state)
    with tempfile.TemporaryDirectory() as d, patch.object(iptv_servers, "DATA_DIR", d):
        iptv_servers._state.update(loaded=False, servers={})
        assert iptv_servers.open_with_failover(provider, "/live/x", opener) == "http://b.invalid/live/x"
        iptv_servers._state.update(loaded=False, servers={})
        assert iptv_servers.candidates(provider)[0] == "http://b.invalid", "working server not remembered"
    iptv_servers._state.clear()
    iptv_servers._state.update(saved)


def check_iptv_pool():
    """Account limit refuses a second channel, frees on release; metrics endpoint answers."""
    from e2proxy import iptv_pool

    provider = {"id": "selftest-pool", "max_connections": 1}
    lease = iptv_pool.acquire(provider, "live:selftest:1", "live", wait=0)
    try:
        try:
            iptv_pool.acquire(provider, "live:selftest:2", "live", wait=0).release()
            raise AssertionError("second channel exceeded the account limit")
        except iptv_pool.LimitReached:
            pass
    finally:
        lease.release()
    iptv_pool.acquire(provider, "live:selftest:2", "live", wait=0).release()
    with iptv_pool._cond:
        iptv_pool._counters.pop("selftest-pool", None)
    status, body = get("/api/iptv/connections?account=0")
    assert status == 200 and "providers" in json.loads(body), body[:200]
    status, body = get("/api/iptv/connections?account=0&format=prometheus")
    assert status == 200 and "e2proxy_iptv_connections" in body, body[:200]


def check_node():
    """Node role is reported, peer info requires the token, settings validate in isolation."""
    from e2proxy import node

    status, body = get("/api/health")
    assert json.loads(body)["node"]["role"] in node.ROLES, "health lacks node role"
    request = urllib.request.Request(BASE + "/api/node/info",
                                     headers={"Authorization": "Bearer " + "x" * 40})
    try:
        status = urllib.request.urlopen(request, timeout=5).status
    except urllib.request.HTTPError as error:
        status = error.code
    assert status == 401, f"peer info without valid token answered {status}"
    with tempfile.TemporaryDirectory() as d, patch.object(node, "DATA_DIR", d), \
         patch.dict(os.environ, {"E2PROXY_NODE_TOKEN": ""}):
        node._write(node.validate({"id": "selftest", "role": "sat",
                                   "sites": {"pc": ["192.168.188.0/24"]}}))
        assert node.role() == "sat" and not node.has_iptv()
        assert node.MEDIA_SOURCE_CAPABILITY in node.identity()["capabilities"]
        assert node.site_for_ip("192.168.188.13") == "pc" and node.site_for_ip("8.8.8.8") == ""
    node._cache.update(mtime=None, data=None)


def check_sync():
    """Config sync endpoint is token-protected; synthetic engines converge without touching data."""
    from e2proxy import sync, sync_domains

    request = urllib.request.Request(BASE + "/api/node/sync",
                                     headers={"Authorization": "Bearer " + "x" * 40})
    try:
        status = urllib.request.urlopen(request, timeout=5).status
    except urllib.request.HTTPError as error:
        status = error.code
    assert status == 401, f"sync document without valid token answered {status}"
    with tempfile.TemporaryDirectory() as d:
        stores = {"a": {"x": 1}, "b": {"x": 0, "y": 2}, "secret": {"p": "pw"}}

        def domains(name):
            def apply(changes, _fetch):
                for key, value in changes.items():
                    if value is None:
                        stores[name].pop(key, None)
                    else:
                        stores[name][key] = value
            return [sync.Domain("fav", lambda: dict(stores[name]), apply),
                    sync.Domain("secret", lambda: dict(stores["secret"]), apply,
                                roles=sync.IPTV_ROLES, secret=True)]
        a = sync.Engine("a", "both", domains("a"), os.path.join(d, "a.json"), mode="seed")
        b = sync.Engine("b", "sat", domains("b"), os.path.join(d, "b.json"))
        body = a.document("sat")[0]
        assert b"pw" not in body, "secret domain sent to a SAT node"
        b.merge("a", json.loads(body))
        a.merge("b", json.loads(b.document("both")[0]))
        assert stores["a"] == stores["b"] == {"x": 1, "y": 2}, "sync engines did not converge"
    names = {domain.name for domain in sync_domains.default_domains()}
    assert {"wz_users", "wz_vod", "wz_vod_rules"} <= names, "Wurlitzer user lists are not synced"
    on = {"active": True, "epoch": 1}
    merged = sync_domains.wz_users_merge("u", dict(on), {"active": False, "epoch": 2})
    assert merged == {"active": False, "epoch": 2}, "a deactivated user came back through a conflict"


def check_peer_relay():
    """Peer EPG is token-protected; a synthetic SAT relay copies bytes and honours the loop guard."""
    from e2proxy import node, peer_relay

    request = urllib.request.Request(BASE + "/api/node/epg", data=b'{"refs": []}', method="POST",
                                     headers={"Authorization": "Bearer " + "x" * 40,
                                              "Content-Type": "application/json"})
    try:
        status = urllib.request.urlopen(request, timeout=5).status
    except urllib.request.HTTPError as error:
        status = error.code
    assert status == 401, f"peer EPG without valid token answered {status}"
    token = "s" * 40

    class Peer(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            body = (json.dumps({"id": "peer", "role": "sat"}).encode()
                    if self.path == "/api/node/info" else b"relayed-ts")
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

    class Handler:
        def __init__(self, headers):
            self.headers, self.client_address, self.wfile = headers, ("127.0.0.1", 0), io.BytesIO()

        def send_response(self, status):
            self.status = status

        def send_header(self, *args):
            pass

        def end_headers(self):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Peer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with tempfile.TemporaryDirectory() as d, patch.object(node, "DATA_DIR", d), \
             patch.dict(os.environ, {"E2PROXY_NODE_TOKEN": token}):
            node._cache.update(mtime=None, data=None)
            node._write(node.validate({"id": "selftest", "role": "iptv", "peers": [
                {"id": "peer", "url": f"http://127.0.0.1:{server.server_address[1]}"}]}))
            peer_relay._roles.clear()
            looped = Handler({peer_relay.RELAY_HEADER: "other"})
            assert not peer_relay.relay(looped, "1:0:1:1:1:1:0:0:0:0:", "jellyfin"), "relay loop"
            handler = Handler({})
            assert peer_relay.relay(handler, "1:0:1:1:1:1:0:0:0:0:", "jellyfin"), "relay failed"
            assert handler.wfile.getvalue() == b"relayed-ts", handler.wfile.getvalue()[:40]
    finally:
        server.shutdown()
        node._cache.update(mtime=None, data=None)
        peer_relay._roles.clear()


def check_iptv_route():
    """The exit endpoint needs the token; a routed provider never falls back to direct access."""
    from e2proxy import iptv_route, iptv_stream, node, peer_relay

    try:
        status = urllib.request.urlopen(
            BASE + iptv_route.EXIT_PATH + "?provider=p&kind=live&item=1&extension=ts", timeout=5).status
    except urllib.request.HTTPError as error:
        status = error.code
    assert status == 401, f"IPTV exit without token answered {status}"
    provider = {"id": "selftest", "url": "http://127.0.0.1:9", "username": "u", "password": "p"}
    with tempfile.TemporaryDirectory() as d, patch.object(node, "DATA_DIR", d), \
         patch.dict(os.environ, {"E2PROXY_NODE_TOKEN": "s" * 40}), \
         patch.object(iptv_stream, "open_stream") as direct:
        node._cache.update(mtime=None, data=None)
        node._write(node.validate({"id": "a", "iptv_routes": {"selftest": "b"},
                                   "peers": [{"id": "b", "url": "http://127.0.0.1:9"}]}))
        peer_relay._roles.clear()
        try:
            iptv_route.open_upstream(provider, "live", "1", "ts", "selftest")
            raise AssertionError("unreachable exit site was ignored")
        except iptv_route.RouteError:
            pass
        assert not direct.called, "routed provider was contacted directly"
    node._cache.update(mtime=None, data=None)
    peer_relay._roles.clear()


def check_jellyfin_sync():
    from e2proxy import jellyfin_sync
    from e2proxy.extensions import Request

    key, calls = "selftest0123456789", []

    class Jellyfin(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            calls.append((self.command, self.path, self.headers.get("Authorization")))
            body = json.dumps([{"Key": "XtreamLibrarySync", "Id": "abc123"},
                               {"Key": "RefreshGuide", "Id": "def456"}]).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            calls.append((self.command, self.path, self.headers.get("Authorization")))
            self.send_response(204)
            self.end_headers()

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Jellyfin)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}"
        result = jellyfin_sync.save_settings_api(Request(
            "POST", "", {}, {"enabled": True, "url": url, "api_key": key}, "127.0.0.1"))
        assert result["ok"] and key not in json.dumps(result), "API key returned"
        assert key not in json.dumps(jellyfin_sync.settings_api(Request("GET", "", {}, {}, "127.0.0.1")))
        result, status = jellyfin_sync.run_api(Request("POST", "", {}, {}, "127.0.0.1"))
        assert status == 200 and result["ok"], result
        assert calls[-1] == ("POST", "/ScheduledTasks/Running/abc123", f'MediaBrowser Token="{key}"'), calls
        assert jellyfin_sync._refresh_guide({"url": url, "api_key": key}), "guide refresh failed"
        assert calls[-1][:2] == ("POST", "/ScheduledTasks/Running/def456"), calls
        assert ("POST", jellyfin_sync.PLUGIN_CACHE_PATH) in [c[:2] for c in calls], "stale plugin guide cache kept"
    finally:
        server.shutdown()

    def movie(ident, folder, created):
        return {"Id": ident, "Name": folder, "Path": f"/lib/Movies/{folder}/{folder}.strm", "DateCreated": created,
                "MediaSources": [{"Path": "http://gw:8888/movie/u/p/42.mkv"}]}
    stale = jellyfin_sync.find_stale([movie("old", "A (2025)", "2026-01-01T00:00:00Z"),
                                      movie("new", "A", "2026-01-02T00:00:00Z")], [], [], "u")
    assert stale == [("old", "A (2025)")], stale
    orphans = jellyfin_sync.find_orphans([movie("x", "B", "2026-01-01T00:00:00Z")], [], [], "u", {("movie", "1")})
    assert orphans == ([("x", "B")], []), orphans


def check_usage():
    from e2proxy import iptv_vod, usage

    with tempfile.TemporaryDirectory() as d, patch.object(usage, "_usage", None), \
         patch.object(usage, "USAGE_STATS_FILE", os.path.join(d, "usage.json")), \
         patch.object(usage, "_vod_sessions", {}), \
         patch.object(iptv_vod, "describe_item",
                      return_value={"id": "7", "name": "Demo Show", "episode": "S01E01 – Pilot"}):
        usage.record_usage_session("1:0:1:1:1:1:1:0:0:0", "SAT", duration_sec=60)
        usage.record_usage_session("iptv:test:42", "News", duration_sec=100)
        session = usage.begin_vod("test", "episode", "101", now=1000)
        for now in range(1060, 1301, 60):
            usage.progress_vod(session, usage._VOD_MIN_BYTES, now=now)
        usage.end_vod(session, now=1300)
        report = usage.build_usage_report()
    shares = {row["kind"]: row["share"] for row in report["iptv"]["distribution"]}
    assert shares == {"live": 25.0, "movie": 0.0, "series": 75.0}, shares
    assert report["sat"]["seconds"] == 60 and report["iptv"]["seconds"] == 400
    assert report["iptv"]["series"][0]["name"] == "Demo Show"


def check_iptv_accesses():
    """A renewal takes over on its date; the provider ID and older top-level fields stay."""
    import datetime

    from e2proxy import iptv_access

    record = {"id": "selftest-renewal", "name": "Test", "url": "http://old.invalid", "username": "old",
              "password": "old", "max_connections": 2,
              "accesses": [{"id": "a" * 32, "from": "2030-02-01", "url": "http://new.invalid",
                            "username": "new", "password": "new"}]}
    with tempfile.TemporaryDirectory() as d, \
         patch.object(iptv_access, "_path", return_value=os.path.join(d, "access.json")):
        before = iptv_access.effective(record, datetime.date(2030, 1, 31))
        after = iptv_access.effective(record, datetime.date(2030, 2, 1))
    assert before["username"] == "old" and after["username"] == "new", "renewal date not honoured"
    assert after["id"] == record["id"] and after["max_connections"] == 2, after
    status, body = get("/api/iptv/providers")
    assert status == 200, body[:200]
    for provider in json.loads(body)["providers"]:
        assert provider["accesses"] and not any("password" in a for a in provider["accesses"]), \
            "access list incomplete or exposes a password"


def check_iptv_series_details():
    """Series details try every provider server and name a verified account problem."""
    import urllib.error

    from e2proxy import iptv, iptv_access, iptv_servers, iptv_vod

    provider = {"id": "selftest-series", "url": "http://a.invalid", "urls": ["http://a.invalid"],
                "jellyfin_url": "http://b.invalid", "username": "u", "password": "p"}

    class Opener:
        def open(self, request, timeout):
            if request.full_url.startswith("http://a.invalid"):
                raise urllib.error.HTTPError(request.full_url, 403, "no", {}, io.BytesIO())
            return io.BytesIO(b'{"episodes": {}}')

    saved = dict(iptv_servers._state)
    with tempfile.TemporaryDirectory() as d, patch.object(iptv_servers, "DATA_DIR", d), \
         patch("urllib.request.build_opener", return_value=Opener()):
        iptv_servers._state.update(loaded=False, servers={})
        assert iptv_vod._fetch_series(provider, "1") == {"episodes": {}}
        assert iptv_servers.candidates(provider)[0] == "http://a.invalid", "metadata moved playback"
        with patch.object(iptv_access, "rejection", return_value="expired"), \
             patch.object(iptv, "get_provider", return_value=provider):
            body, status = iptv_vod._series_failure(
                "selftest-series", urllib.error.HTTPError("", 403, "no", {}, None), "generic")
        assert status == 502 and "expired" in body["error"], body
    iptv_servers._state.clear()
    iptv_servers._state.update(saved)


def check_iptv_duplicates():
    """Only one exact title is preselected; ambiguous titles stay the user's choice."""
    from contextlib import closing

    from e2proxy import favorites, iptv, iptv_adopt, iptv_catalog, iptv_duplicates

    with tempfile.TemporaryDirectory() as d, patch.object(iptv, "DATA_DIR", d), \
         patch.object(favorites, "get_favorites", return_value=[]), \
         patch.object(iptv_adopt, "_selected",
                      return_value=[("movies", "1", "Einmal"), ("movies", "2", "Doppelt")]):
        with closing(iptv_catalog._db()) as db, db:
            db.executemany("INSERT INTO items VALUES (?,?,?,?,?,?,?,?)", [
                ("new", "movies", ident, name, "", "", "mkv", iptv_catalog._normalize(name))
                for ident, name in (("11", "Einmal"), ("12", "Doppelt"), ("13", "Doppelt"))])
        rows = {row["id"]: row for row in iptv_duplicates.find("old", "new")["items"]}
    assert rows["1"]["preselect"] == "11", rows["1"]
    assert rows["2"]["count"] == 2 and not rows["2"]["preselect"], rows["2"]


def check_iptv_undo():
    """A moved film keeps its gateway ID, and undo restores the previous selection."""
    from contextlib import closing

    from e2proxy import iptv, iptv_undo, iptv_vod, sync_domains, xtream_gateway

    providers = [{"id": "old", "name": "Old"}, {"id": "new", "name": "New"}]

    def gateway_id():
        return [item["stream_id"] for item in xtream_gateway._vod_snapshot(providers[0])[1]]

    with tempfile.TemporaryDirectory() as d, patch.object(iptv, "DATA_DIR", d), \
         patch.object(iptv, "get_providers", return_value=providers):
        with closing(iptv_vod._db()) as db, db:
            sync_domains._store_vod(db, "movie", "old", "1", {"name": "Film", "extension": "mkv", "display": ""})
            sync_domains._set_vod_folders(db, "movie", "old", "1", [])
        before, first = sync_domains.vod_export(), gateway_id()
        move = iptv_undo.capture(*providers, {"live": {}, "movies": {"1": "2"}, "series": {}})
        with closing(iptv_vod._db()) as db, db:
            iptv_vod.carry_origin(db, "movie", ("old", "1"), ("new", "2"))
            db.execute("UPDATE movies SET provider='new',item_id='2'")
            db.execute("UPDATE vod_memberships SET provider='new',item_id='2'")
        assert first and gateway_id() == first, "moved film changed its gateway ID"
        moved = {"live": 0, "movies": 1, "series": 0}
        assert iptv_undo.record(move, "reserve", moved, "", []), "move not recorded"
        with closing(iptv_vod._db()) as db, db:
            assert iptv_undo._restore_vod(db, iptv_undo._load()[-1])[1] == []
        assert sync_domains.vod_export() == before, "undo did not restore the selection"


def check_iptv_backup():
    """A title finds its backup file, episodes by number; removing the link ends it."""
    from contextlib import closing

    from e2proxy import iptv, iptv_backup, iptv_vod

    with tempfile.TemporaryDirectory() as d, patch.object(iptv, "DATA_DIR", d), \
         patch.object(iptv, "get_provider", side_effect=lambda pid: {"id": pid}):
        with closing(iptv_vod._db()) as db, db:
            db.execute("INSERT INTO episodes (provider,series_id,episode_id,season,episode,name,extension) "
                       "VALUES ('main','5','51',1,2,'','mkv')")
            iptv_backup.put(db, "movie", "main", "1", {"provider": "spare", "id": "9", "extension": "mp4"})
            iptv_backup.put(db, "series", "main", "5", {"provider": "spare", "id": "8"})
            iptv_backup.put_episodes(db, "spare", "8", [
                {"season": 1, "episode": 1, "id": "81", "extension": "mkv"},
                {"season": 1, "episode": 2, "id": "82", "extension": "mkv"}])
        film = iptv_backup.resolve(iptv_vod._File("main", "movie", "", "1", "mkv", 0, 0))[0]
        episode = iptv_backup.resolve(iptv_vod._File("main", "episode", "5", "51", "mkv", 0, 0))[0]
        assert (film.provider, film.item_id, film.extension) == ("spare", "9", "mp4"), film
        assert (episode.provider, episode.item_id) == ("spare", "82"), episode
        with closing(iptv_vod._db()) as db, db:
            iptv_backup.put(db, "movie", "main", "1", None)
        assert iptv_backup.resolve(iptv_vod._File("main", "movie", "", "1", "mkv", 0, 0))[0] is None


def check_central_catalog():
    """Catalogue queries between nodes need the token; a node without peers keeps its own."""
    from e2proxy import central_catalog, node

    request = urllib.request.Request(BASE + central_catalog.PATH, data=b'{"op": "overview", "args": {}}',
                                     method="POST", headers={"Authorization": "Bearer " + "x" * 40,
                                                             "Content-Type": "application/json"})
    try:
        status = urllib.request.urlopen(request, timeout=5).status
    except urllib.request.HTTPError as error:
        status = error.code
    assert status == 401, f"catalogue query without valid token answered {status}"
    with tempfile.TemporaryDirectory() as d, patch.object(node, "DATA_DIR", d), \
         patch.dict(os.environ, {"E2PROXY_NODE_TOKEN": ""}):
        node._write(node.validate({"id": "selftest", "role": "both"}))
        assert central_catalog.owner() is None, "standalone node looks for a central catalogue"
    node._cache.update(mtime=None, data=None)


def check_wurlitzer():
    """Search synthetic VOD through the restricted listener without touching installation data."""
    from contextlib import closing

    from e2proxy import central_catalog, iptv, iptv_catalog, iptv_vod, wurlitzer, wurlitzer_users

    with tempfile.TemporaryDirectory() as d, patch.object(iptv, "DATA_DIR", d), \
         patch.object(iptv, "get_providers", return_value=[{"id": "test", "name": "Test"}]), \
         patch.object(iptv, "get_provider", return_value={"id": "test", "name": "Test"}), \
         patch.object(iptv_vod, "_load_series", return_value={"name": "Show", "episodes": [
             {"id": "10", "name": "Pilot", "season": 1, "episode": 1, "extension": "mp4"}]}), \
         patch.object(central_catalog, "owner", return_value=None), \
         patch.object(iptv_vod, "_selection_changed"):
        with closing(iptv_catalog._db()) as db, db:
            db.execute("INSERT INTO items VALUES (?,?,?,?,?,?,?,?)",
                       ("test", "movies", "1", "DE - Example", "", "", "mp4", "de - example"))
            db.execute("INSERT INTO items VALUES (?,?,?,?,?,?,?,?)",
                       ("test", "series", "7", "Show", "", "", "", "show"))
        with closing(iptv_vod._db()) as db, db:
            db.execute("INSERT INTO movies VALUES (?,?,?,?)", ("test", "1", "Example", "mp4"))
        server = wurlitzer.Server(("127.0.0.1", 0))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}"
            with urllib.request.urlopen(url + "/api/search?q=example", timeout=5) as response:
                data = json.load(response)
            assert data["items"][0]["id"] == "1", data
            with urllib.request.urlopen(url + "/api/selected", timeout=5) as response:
                assert json.load(response)["items"][0]["id"] == "1"
            body = json.dumps({"provider_id": "test", "id": "1", "kind": "movies"}).encode()
            removal = urllib.request.Request(url + "/api/remove", data=body, headers={
                "Content-Type": "application/json", "X-Wurlitzer": "1", "Origin": url})
            with urllib.request.urlopen(removal, timeout=5) as response:
                assert json.load(response)["ok"]
            with urllib.request.urlopen(url + "/api/selected", timeout=5) as response:
                assert not json.load(response)["items"]
            body = json.dumps({"provider_id": "test", "id": "7", "kind": "series",
                               "mode": "custom", "episodes": ["10"]}).encode()
            addition = urllib.request.Request(url + "/api/add", data=body, headers={
                "Content-Type": "application/json", "X-Wurlitzer": "1", "Origin": url})
            with urllib.request.urlopen(addition, timeout=5) as response:
                assert json.load(response)["ok"]
            with closing(iptv_vod._db()) as db:
                rule = db.execute("SELECT mode,seasons,episodes FROM series_rules").fetchone()
                assert rule and rule[0] == "custom" and json.loads(rule[2]) == ["10"], rule
            with urllib.request.urlopen(url + "/api/series?provider=test&id=7&managed=1", timeout=5) as response:
                managed = json.load(response)
            body = json.dumps({"provider_id": "test", "id": "7", "kind": "series",
                               "scope": "episode", "target": "10", "revision": managed["revision"]}).encode()
            removal = urllib.request.Request(url + "/api/remove", data=body, headers={
                "Content-Type": "application/json", "X-Wurlitzer": "1", "Origin": url})
            with urllib.request.urlopen(removal, timeout=5) as response:
                assert json.load(response)["ok"]
            with closing(iptv_vod._db()) as db:
                assert db.execute("SELECT COUNT(*) FROM series_rules").fetchone()[0] == 1
                assert db.execute("SELECT COUNT(*) FROM episodes").fetchone()[0] == 0
                assert db.execute("SELECT episodes FROM series_exclusions").fetchone()[0] == '["10"]'
            try:
                urllib.request.urlopen(url + "/api/config", timeout=5)
                raise AssertionError("administration route exposed")
            except urllib.request.HTTPError as error:
                assert error.code == 404, error.code
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


def main():
    with tempfile.TemporaryDirectory(prefix="e2proxy-selftest-") as data_dir, \
         patch.dict(os.environ, {"E2PROXY_DATA_DIR": data_dir}):
        return run_checks()


def run_checks():
    checks = [("health", check_health), ("version", check_version), ("ui", check_ui),
              ("iptv-settings", check_iptv_settings),
              ("iptv-favorite", check_iptv_favorite), ("openwebif-favorites", check_openwebif_favorites),
              ("jellyfin", check_jellyfin_contract),
              ("xtream", check_xtream_gateway), ("jellyfin-sync", check_jellyfin_sync),
              ("iptv-catalog", check_iptv_catalog), ("iptv-xmltv", check_iptv_xmltv),
              ("channel-media", check_channel_media), ("unified-channels", check_unified_channels),
              ("plex-lineup", check_plex_lineup), ("plex-logos", check_plex_logos),
              ("log-filter", check_log_filter),
              ("webui-selfcheck", check_webui_selfcheck), ("transcode", check_transcode),
              ("iptv-playback", check_iptv_playback), ("iptv-servers", check_iptv_servers),
              ("iptv-vod", check_iptv_vod), ("usage", check_usage), ("iptv-pool", check_iptv_pool),
              ("backup", check_backup), ("node", check_node),
              ("sync", check_sync), ("peer-relay", check_peer_relay),
              ("iptv-route", check_iptv_route),
              ("iptv-accesses", check_iptv_accesses), ("iptv-series-details", check_iptv_series_details),
              ("iptv-duplicates", check_iptv_duplicates), ("iptv-undo", check_iptv_undo),
              ("iptv-backup", check_iptv_backup),
              ("central-catalog", check_central_catalog), ("wurlitzer", check_wurlitzer)]
    failed = 0
    for name, fn in checks:
        try:
            res = fn()
            print(f"OK   {name}" + (f" ({res:.1f}s)" if isinstance(res, float) else ""))
        except Exception as e:  # report all checks, not only the first failure
            failed += 1
            print(f"FAIL {name}: {e}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
