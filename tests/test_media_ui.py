"""Focused tests for the unified media workspace."""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from e2proxy.webui.page_media import build_media_rules_ui, build_media_ui


def test_media_pages_render_shared_navigation_and_parse_scripts(tmp_path):
    for html in (build_media_ui(), build_media_rules_ui()):
        assert html.count('class="media-workspace-nav"') == 1
        assert all(f'data-media-tab="{tab}"' in html for tab in ("channels", "vod", "sources", "rules"))
        assert 'id="media-list"' in html and 'id="sim-run"' in html
        assert 'href="/settings#dp-table"' in html
        assert "channel_id" in html and "confirm_conflicts" in html
        for index, script in enumerate(re.findall(r"<script[^>]*>(.*?)</script>", html, re.S)):
            path = tmp_path / f"script-{index}.js"
            path.write_text(script, encoding="utf-8")
            subprocess.run(["node", "--check", str(path)], check=True, capture_output=True)


def test_media_http_render(server):
    from conftest import http

    status, page = http(server + "/iptv?tab=channels")
    assert status == 200 and 'id="media-list"' in page
    assert 'href="/iptv?tab=vod"' in page
    assert 'href="/iptv?tab=settings"' in page
    assert 'href="/iptv?tab=rules"' in page


def test_picker_favorite_sources_and_global_search(tmp_path, monkeypatch, server):
    from conftest import http
    from e2proxy import channels as channel_api, extensions, favorites, iptv, iptv_catalog

    monkeypatch.setattr(iptv, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(iptv, "get_providers", lambda: [{"id": "a"}, {"id": "b"}])
    monkeypatch.setattr(channel_api, "get_sat_channels", lambda: [
        {"ref": f"sat:{i}", "name": f"News {i:03}", "bouquet": "SAT"} for i in range(51)])
    monkeypatch.setattr(favorites, "get_favorites", lambda: [
        {"name": "Favorite", "source_bindings": [
            {"ref": "sat:1", "node_id": "remote", "receiver": "rx"},
            {"ref": "iptv:a:1"}, {"ref": "iptv:b:2"}, {"ref": "sat:1"}]},
        {"name": "Legacy", "ref": "sat:2", "sources": ["iptv:b:3"]},
    ])
    with iptv_catalog._db() as db:
        db.executemany("INSERT INTO items VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [
            (provider, "live", "1", "News provider", "category", "", "", "news provider")
            for provider in ("a", "b")])

    def req(**query):
        return extensions.Request("GET", "", query, {}, "127.0.0.1")

    sat = channel_api.browse_favorite_sources(req(source="sat"))
    assert [item["ref"] for item in sat["items"]] == ["sat:1", "sat:2"]
    iptv_favorites = channel_api.browse_favorite_sources(req(source="iptv"))
    assert [item["ref"] for item in iptv_favorites["items"]] == ["iptv:a:1", "iptv:b:2", "iptv:b:3"]
    status, body = http(server + "/api/channel-favorite-sources?source=iptv")
    assert status == 200 and json.loads(body) == iptv_favorites
    assert all(set(item) == {"ref", "name"} for item in sat["items"])
    assert channel_api.browse_favorite_sources(req(source="sat", offset="-1"))[1] == 400
    monkeypatch.setattr(favorites, "get_favorites", lambda: [
        {"name": str(i), "ref": f"sat:{i}"} for i in range(51)])
    assert channel_api.browse_favorite_sources(req(source="sat"))["more"]
    assert channel_api.browse_favorite_sources(req(source="sat", offset="50"))["items"] == [
        {"ref": "sat:50", "name": "50"}]
    first = channel_api.search_channels(req(q="News"))
    second = channel_api.search_channels(req(q="News", offset="50"))
    assert len(first["items"]) == 50 and first["more"]
    assert [item["ref"] for item in second["items"]] == ["sat:50", "iptv:a:1", "iptv:b:1"]
    assert not second["more"]
    sat_only = channel_api.search_channels(req(q="News", offset="50", source="sat"))
    assert [item["ref"] for item in sat_only["items"]] == ["sat:50"]
    assert channel_api.search_channels(req(q="News", source="invalid"))[1] == 400


def test_real_catalog_metadata_roundtrip(server):
    from conftest import http

    channel = {"ref": "iptv:ui_test:101", "name": "Synthetic UI station", "folders": ["favorites"],
               "sources": [], "source_bindings": [{"ref": "iptv:ui_test:101"}],
               "jellyfin": False, "plex": True, "enigma": True,
               "epg_selection": {"mode": "online", "feed_id": "missing_feed", "channel_id": "example"}}
    status, body = http(server + "/api/media/channel", "POST", {"channel": channel})
    assert status == 200, body
    ident = json.loads(body)["channel"]["channel_id"]
    try:
        status, body = http(server + "/api/media/channels?q=Synthetic%20UI%20station&offset=0&limit=25")
        result = json.loads(body)
        assert status == 200 and result["channels"][0]["epg_status"] == "missing_feed"
        assert result["channels"][0]["epg_selection"]["channel_id"] == "example"
        status, body = http(server + "/api/channel-media/online-feeds")
        assert status == 200 and "feeds" in json.loads(body)
    finally:
        http(server + "/api/media/channel/remove", "POST", {"channel_id": ident})


def test_real_browser_metadata_save(server):
    from conftest import http

    playwright = pytest.importorskip("playwright.sync_api")
    chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    if not Path(chrome).exists():
        chrome = shutil.which("chromium") or shutil.which("google-chrome")
    if not chrome:
        pytest.skip("Chrome/Chromium not installed")
    channel = {"ref": "iptv:ui_test:102", "name": "Real browser station", "folders": ["favorites"],
               "sources": [], "source_bindings": [{"ref": "iptv:ui_test:102"}],
               "jellyfin": False, "plex": True, "enigma": True}
    status, body = http(server + "/api/media/channel", "POST", {"channel": channel})
    assert status == 200, body
    ident = json.loads(body)["channel"]["channel_id"]
    try:
        with playwright.sync_playwright() as p:
            browser = p.chromium.launch(headless=True, executable_path=chrome)
            page = browser.new_page(viewport={"width": 360, "height": 800})
            page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(server)
                       else route.abort())
            page.goto(server + "/iptv?tab=channels")
            page.get_by_text("Real browser station", exact=True).click()
            page.locator('[data-detail-tab="metadata"]').click()
            page.locator("#edit-epg-mode").select_option("iptv")
            page.locator("#epg-search").click()
            page.locator("#edit-epg-choice").select_option("iptv:ui_test:102")
            with page.expect_response(lambda r: r.url.endswith("/api/media/channel")
                                      and r.request.method == "POST") as response:
                page.locator("#media-save").click()
            assert response.value.status == 200
            browser.close()
        status, body = http(server + "/api/media/channels?q=Real%20browser%20station&offset=0&limit=25")
        selected = json.loads(body)["channels"][0]["epg_selection"]
        assert status == 200 and selected["mode"] == "iptv" and selected["ref"] == "iptv:ui_test:102"
    finally:
        http(server + "/api/media/channel/remove", "POST", {"channel_id": ident})


@pytest.fixture
def media_browser(server):
    playwright = pytest.importorskip("playwright.sync_api")
    browser_path = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    if not Path(browser_path).exists():
        browser_path = shutil.which("chromium") or shutil.which("google-chrome")
    if not browser_path:
        pytest.skip("Chrome/Chromium not installed")
    channels = [
        {"channel_id": str(i) * 64, "ref": f"sat:{i}", "name": f"Station {i:02}",
         "folders": ["favorites"], "channel_number": i, "sources": [],
         "source_bindings": [{"source_id": str(i) * 64, "ref": f"sat:{i}", "node_id": "", "receiver": ""}],
         "jellyfin": False, "plex": True, "enigma": True}
        for i in range(1, 4)
    ]
    channels[0]["logo_name"] = "Example logo"
    channels[1]["epg_status"] = "missing_feed"
    folders = [{"id": "favorites", "name": "Favorites", "jellyfin": True,
                "plex": True, "enigma": True, "jellyfin_scope": "selected", "position": 0}]
    calls = []

    def handle(route):
        req = route.request
        url = req.url
        if "/logos/synthetic.png" in url:
            route.fulfill(status=200, content_type="image/png",
                          body=bytes.fromhex(
                              "89504e470d0a1a0a0000000d494844520000000100000001"
                              "08060000001f15c4890000000d49444154789c63606060f80f"
                              "0001040100a9f95e7d0000000049454e44ae426082"))
            return
        if "/api/" not in url:
            route.abort()
            return
        calls.append((req.method, url, req.post_data_json if req.method == "POST" else None))
        if "/api/media/channels" in url:
            data = {"ok": True, "channels": channels, "total": len(channels), "more": False, "folders": folders}
        elif "/api/media/rules/simulate" in url:
            data = {"ok": True, "policy_id": "test", "candidates": [{"ref": "sat:1", "node_id": "local"}]}
        elif "/api/media/rules" in url:
            data = {"ok": True, "policies": [], "profile_policies": {}, "site_policies": {},
                    "profiles": [{"id": "default", "name": "Default"}], "sites": [],
                    "nodes": [{"id": "local", "site": ""}], "providers": [
                        {"id": "a", "name": "Alpha"}, {"id": "b", "name": "Beta"}],
                    "receivers": [{"id": "rx", "name": "Receiver"}]}
        elif "/api/channel-media/logos" in url:
            data = {"ok": True, "logos": [{"name": "Example logo", "url": "/logos/synthetic.png"}]}
        elif "/api/channel-media/online-feeds" in url:
            data = {"ok": True, "feeds": []}
        elif "/api/channel-bouquets" in url:
            if "source=iptv" in url:
                data = {"ok": True, "bouquets": [
                    {"source": "iptv", "provider": "a", "id": "a1", "name": "A bouquet"},
                    {"source": "iptv", "provider": "b", "id": "b1", "name": "B bouquet"}]}
            else:
                data = {"ok": True, "bouquets": [{"source": "sat", "id": "one", "name": "Example"}]}
        elif "/api/channel-favorite-sources" in url:
            item = ({"ref": "iptv:a:1", "name": "Favorite IPTV"} if "source=iptv" in url
                    else {"ref": "sat:4", "name": "New source"})
            data = {"ok": True, "items": [item], "more": False}
        elif "/api/channel-search" in url:
            data = {"ok": True, "items": [{"ref": "sat:4", "name": "Global result"},
                                           {"ref": "iptv:b:9", "name": "Global result"}], "more": False}
        elif "/api/channel-bouquet" in url:
            data = {"ok": True, "items": [{"ref": "sat:4", "name": "New source"}], "more": False}
        elif "/api/media/channel/merge" in url:
            payload = req.post_data_json
            if not payload["confirm_conflicts"]:
                route.fulfill(status=409, content_type="application/json",
                              body=json.dumps({"ok": False, "conflicts": [{"fields": ["plex"]}]}))
                return
            data = {"ok": True}
        elif "/api/media/channel" in url and req.method == "POST":
            data = {"ok": True, "channel": req.post_data_json["channel"]}
        elif "/api/folders" in url:
            data = folders
        else:
            data = {"ok": True}
        route.fulfill(status=200, content_type="application/json", body=json.dumps(data))

    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(headless=True, executable_path=browser_path)
        context = browser.new_context(viewport={"width": 360, "height": 800})
        context.add_init_script("localStorage.setItem('e2proxy-lang', 'en')")
        context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(server + "/iptv")
                      else handle(route))
        page = context.new_page()
        yield page, calls, server
        context.close()
        browser.close()


def test_media_browser_navigation_edit_and_merge(media_browser):
    page, calls, server = media_browser
    page.goto(server + "/iptv?tab=channels")
    page.locator("#media-list .media-row").first.wait_for()
    assert page.locator("#media-list .media-logo").count() == 3
    assert page.locator("#media-list .media-logo img").count() == 1
    assert page.locator("#media-list .media-logo").nth(1).inner_text() == ""
    assert page.get_by_text("Selected online EPG feed is not configured on this node.").count() == 1
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.locator("#media-list .media-row").first.click()
    page.locator("#edit-name").fill("Renamed")
    page.locator("#media-save").click()
    page.wait_for_timeout(200)
    assert any(url.endswith("/api/media/channel") and body["channel"]["name"] == "Renamed"
               for method, url, body in calls if method == "POST")
    page.locator('[data-detail-tab="bindings"]').click()
    page.locator("#add-binding").click()
    page.get_by_text("New source").first.click()
    assert page.locator("#edit-bindings").get_by_text("SAT: sat:4").count() == 1
    page.locator("#media-save").click()
    page.wait_for_timeout(200)
    assert any(url.endswith("/api/media/channel") and len(body["channel"]["source_bindings"]) == 2
               for method, url, body in calls if method == "POST")
    page.on("dialog", lambda dialog: dialog.accept())
    page.locator("#merge-open").click()
    page.locator("#merge-list button").first.click()
    page.wait_for_timeout(1000)
    merged = [body for method, url, body in calls if method == "POST" and url.endswith("/api/media/channel/merge")]
    assert [body["confirm_conflicts"] for body in merged] == [False, True]


def test_picker_provider_global_search_and_reference_only(media_browser):
    page, calls, server = media_browser
    page.goto(server + "/iptv?tab=channels")
    page.locator("#media-list .media-row").first.click()
    page.locator('[data-detail-tab="bindings"]').click()
    page.locator("#add-binding").click()
    page.locator("#picker-list button").first.wait_for()
    labels = page.locator("#picker-source option").all_text_contents()
    assert labels[:3] == ["Favorites · SAT", "Favorites · IPTV", "SAT bouquets"]
    page.locator("#picker-source").select_option("favorite:iptv")
    page.get_by_text("Favorite IPTV").wait_for()
    assert page.locator("#picker-group").is_hidden()
    page.locator("#picker-source").select_option("iptv:b")
    assert page.locator("#picker-group option").all_text_contents() == ["B bouquet"]
    assert page.locator("#picker-receiver").is_disabled()
    page.locator("#picker-query").fill("Global")
    page.locator("#picker-search").click()
    page.locator("#picker-list button").first.wait_for()
    assert page.locator("#picker-list button").count() == 2
    assert "IPTV · Beta: iptv:b:9" in page.locator("#picker-list").inner_text()
    assert any("/api/channel-search?" in url and "q=Global" in url for _, url, _ in calls)
    output = os.environ.get("MEDIA_SCREENSHOT_DIR")
    if output:
        page.screenshot(path=str(Path(output) / "media-source-picker.png"))
        page.set_viewport_size({"width": 1280, "height": 900})
        page.screenshot(path=str(Path(output) / "media-source-picker-desktop.png"))
    page.locator("#picker-list button").last.click()
    page.locator("#media-save").click()
    page.wait_for_timeout(200)
    saved = [body for method, url, body in calls if method == "POST" and url.endswith("/api/media/channel")]
    assert saved[-1]["channel"]["source_bindings"][-1] == {
        "ref": "iptv:b:9", "node_id": "", "receiver": ""}


@pytest.mark.parametrize("role", ["sat", "iptv", "both"])
def test_picker_search_respects_node_role(media_browser, role):
    page, calls, server = media_browser
    page.goto(server + "/iptv?tab=channels")
    page.evaluate("(role) => document.body.dataset.role = role", role)
    page.locator("#media-add").click()
    page.locator("#picker-list button").first.wait_for()
    assert (page.locator("#picker-source option[value='iptv:b']").count() == 1) == (role != "sat")
    page.locator("#picker-query").fill("Global")
    page.locator("#picker-search").click()
    page.locator("#picker-list button").first.wait_for()
    search_url = next(url for _, url, _ in reversed(calls) if "/api/channel-search?" in url)
    assert ("source=sat" in search_url) == (role == "sat")


def test_picker_discards_old_search_and_reports_failure(media_browser):
    page, _, server = media_browser
    page.goto(server + "/iptv?tab=channels")
    page.locator("#media-add").click()
    page.locator("#picker-list button").first.wait_for()
    page.evaluate("""() => {
      const original=window.fetch;
      window.pendingSearches={};
      window.fetch=(url, ...args) => String(url).startsWith('/api/channel-search?')
        ? new Promise(resolve => { window.pendingSearches[new URL(url, location.origin).searchParams.get('q')]=resolve; })
        : original(url, ...args);
    }""")
    page.locator("#picker-query").fill("old")
    page.locator("#picker-search").click()
    page.locator("#picker-query").fill("new")
    page.locator("#picker-search").click()
    page.evaluate("""() => window.pendingSearches.new(new Response(JSON.stringify(
      {ok:true,items:[{ref:'sat:new',name:'New result'}],more:false}), {status:200}))""")
    page.get_by_text("New result").wait_for()
    page.evaluate("""() => window.pendingSearches.old(new Response(JSON.stringify(
      {ok:true,items:[{ref:'sat:old',name:'Old result'}],more:false}), {status:200}))""")
    page.wait_for_timeout(100)
    assert page.get_by_text("Old result").count() == 0
    page.locator("#picker-query").fill("broken")
    page.locator("#picker-search").click()
    page.evaluate("""() => window.pendingSearches.broken(new Response(JSON.stringify(
      {ok:false,error:'Search failed'}), {status:500}))""")
    page.wait_for_function("document.getElementById('picker-status').textContent === 'Search failed'")
    assert page.locator("#picker-list button").count() == 0


def test_picker_german_labels(media_browser):
    page, _, server = media_browser
    page.goto(server + "/iptv?tab=channels")
    page.evaluate("localStorage.setItem('e2proxy-lang', 'de'); applyI18n()")
    page.locator("#media-add").click()
    page.locator("#picker-list button").first.wait_for()
    assert page.locator("#picker-source option").all_text_contents()[:3] == [
        "Favoriten · SAT", "Favoriten · IPTV", "SAT-Bouquets"]
    assert page.locator("#picker-list").get_by_text("SAT: sat:4").count() == 1


def test_media_rules_simulator_and_responsive(media_browser):
    page, calls, server = media_browser
    page.goto(server + "/iptv?tab=channels#rules")
    page.locator("#policy-add").wait_for()
    page.locator("#sim-channel").fill("1" * 64)
    page.locator("#sim-run").click()
    page.get_by_text("1. sat:1 · local").wait_for()
    assert any("/api/media/rules/simulate?" in url for _, url, _ in calls)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_media_save_failure_and_dirty_back(media_browser):
    page, _, server = media_browser
    page.goto(server + "/iptv?tab=channels")
    page.locator("#media-list .media-row").first.click()
    page.locator("#edit-name").fill("Unsaved")
    page.locator('[data-detail-tab="metadata"]').click()
    page.locator('[data-detail-tab="general"]').click()
    assert page.locator("#edit-name").input_value() == "Unsaved"

    def fail_save(route):
        route.fulfill(status=500, content_type="application/json",
                      body='{"ok":false,"error":"Synthetic save failure"}')

    page.route("**/api/media/channel", fail_save)
    page.locator("#media-save").click()
    page.get_by_text("Synthetic save failure").wait_for()
    page.on("dialog", lambda dialog: dialog.dismiss())
    page.locator("#media-back").click()
    assert page.locator("#edit-name").input_value() == "Unsaved"
    assert page.locator("#media-detail").is_visible()


def test_legacy_jellyfin_edit_reports_conflict(media_browser):
    page, calls, server = media_browser
    channel = {"channel_id": "a" * 64, "ref": "sat:1", "name": "Legacy",
               "folders": ["favorites"], "channel_number": 1, "sources": [],
               "source_bindings": [{"source_id": "a" * 64, "ref": "sat:1"}],
               "jellyfin": False, "plex": True, "enigma": True}
    folder = {"id": "favorites", "name": "Favorites", "jellyfin": True,
              "plex": True, "enigma": True, "jellyfin_scope": "all"}
    page.route("**/api/media/channels?*", lambda route: route.fulfill(
        status=200, content_type="application/json",
        body=json.dumps({"ok": True, "channels": [channel], "folders": [folder], "total": 1, "more": False})))

    def conflict(route):
        calls.append(("POST", route.request.url, route.request.post_data_json))
        route.fulfill(status=409, content_type="application/json", body=json.dumps(
            {"ok": False, "error": "conflict", "conflicts": [{"channel_id": "b" * 64, "folder_id": "other"}]}))

    page.route("**/api/media/channel", conflict)
    page.goto(server + "/iptv?tab=channels")
    page.locator("#media-list .media-row").first.click()
    page.locator('[data-detail-tab="exports"]').click()
    jellyfin = page.locator("#edit-exports input").first
    assert jellyfin.is_checked()
    jellyfin.uncheck()
    page.locator("#media-save").click()
    page.get_by_text("Cannot change this permission", exact=False).wait_for()
    assert any(body and body.get("jellyfin_edit") is True
               for method, url, body in calls if method == "POST" and url.endswith("/api/media/channel"))


def test_sat_sources_navigation(media_browser, monkeypatch):
    from e2proxy.webui import base

    monkeypatch.setattr(base, "_role", lambda: "sat")
    page, _, server = media_browser
    page.goto(server + "/iptv?tab=channels#sources")
    page.locator("#workspace-sources").wait_for()
    assert page.locator('[data-media-tab="vod"]').is_hidden()
    assert page.locator('[data-media-tab="sources"]').get_attribute("href") == "/iptv?tab=channels#sources"
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert page.locator(".media-workspace-tabs a:visible").evaluate_all(
        "els => els.every(el => el.getBoundingClientRect().height >= 44)")


@pytest.mark.parametrize(("width", "theme"), [(360, "dark"), (360, "light"), (1280, "dark"), (1280, "light")])
def test_media_responsive_themes(media_browser, width, theme):
    page, _, server = media_browser
    page.route("**/api/channel-media/logos", lambda route: route.fulfill(
        status=200, content_type="application/json", body='{"ok":true,"logos":[]}'))
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(server + "/iptv?tab=channels")
    page.evaluate("(theme) => localStorage.setItem('e2proxy-theme', theme)", theme)
    page.reload()
    page.locator("#media-list .media-row").first.wait_for()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert page.locator(".media-workspace-tabs a:visible").evaluate_all(
        "els => els.every(el => el.getBoundingClientRect().height >= 44)")
    output = os.environ.get("MEDIA_SCREENSHOT_DIR")
    if output:
        Path(output).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(output) / f"media-{width}-{theme}.png"), full_page=True)
        page.locator("#media-list .media-row").first.click()
        page.screenshot(path=str(Path(output) / f"media-detail-{width}-{theme}.png"), full_page=True)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
