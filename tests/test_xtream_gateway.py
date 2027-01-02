"""Xtream compatibility, selection isolation, credentials and direct redirects."""
import http.server as http_server
import io
import json
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import pytest

from conftest import http

from e2proxy import jellyfin_sync


@pytest.fixture
def gateway(monkeypatch):
    from e2proxy import epg, iptv_catalog, xtream_config, xtream_gateway

    settings = {"enabled": True, "username": "gateway", "password_hash": "unused",
                "provider_id": "dedicated", "max_connections": 1}
    provider = {"id": "dedicated", "username": "provider-user", "password": "provider-pass",
                "jellyfin_mode": "direct", "jellyfin_url": "https://provider.invalid",
                "stream": False, "record": False}
    folders = [{"id": "sat", "name": "Satellite"},
               {"id": "iptv", "name": "IPTV"}]
    favorites = [
        {"ref": "1:0:1:NEWS:", "sources": ["iptv:dedicated:42"],
         "name": "News", "channel_number": 7, "folders": ["sat", "iptv"],
         "folder_sources": {"sat": "1:0:1:NEWS:", "iptv": "iptv:dedicated:42"}},
        {"ref": "iptv:other:99", "name": "Hidden", "folders": ["iptv"]},
    ]
    monkeypatch.setattr(xtream_config, "get_settings", lambda: settings)
    monkeypatch.setattr(xtream_config, "verify_credentials",
                        lambda user, pwd: settings["enabled"] and
                        (user, pwd) == ("gateway", "gateway-pass"))
    monkeypatch.setattr(xtream_gateway.iptv, "get_providers", lambda: [provider])
    monkeypatch.setattr(xtream_gateway, "get_channel_folders", lambda: folders)
    monkeypatch.setattr(xtream_gateway, "get_favorites", lambda: favorites)
    monkeypatch.setattr(iptv_catalog, "get_live_item",
                        lambda pid, ident: {"id": ident, "extension": "ts"})
    monkeypatch.setattr(epg, "get_epg_xml", lambda: (
        '<tv><channel id="1_0_1_NEWS_"/><channel id="hidden"/>'
        '<programme channel="1_0_1_NEWS_"/><programme channel="hidden"/></tv>'))
    return settings, provider, folders, favorites


def _api(server, action="", **params):
    query = {"username": "gateway", "password": "gateway-pass", **params}
    if action:
        query["action"] = action
    status, body = http(server + "/player_api.php?" + urllib.parse.urlencode(query))
    return status, json.loads(body)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        return None


def _response(url, method="GET"):
    opener = urllib.request.build_opener(_NoRedirect)
    request = urllib.request.Request(url, method=method)
    try:
        with opener.open(request, timeout=10) as response:
            return response.status, response.headers
    except urllib.error.HTTPError as error:
        return error.code, error.headers


def test_xtream_live_tv_selection_auth_and_xmltv(server, gateway):
    status, auth = _api(server)
    assert status == 200 and auth["user_info"]["auth"] == 1
    status, categories = _api(server, "get_live_categories")
    assert status == 200 and {item["category_name"] for item in categories} == {"Satellite", "IPTV"}
    status, streams = _api(server, "get_live_streams")
    assert status == 200 and len(streams) == 2
    assert all(stream["name"] == "News" for stream in streams)
    assert len({stream["epg_channel_id"] for stream in streams}) == 2
    assert "provider-pass" not in json.dumps(streams)
    sat = next(category for category in categories if category["category_name"] == "Satellite")
    status, selected = _api(server, "get_live_streams", category_id=sat["category_id"])
    assert status == 200 and len(selected) == 1
    before = time.monotonic()
    status, guide = http(server + "/xmltv.php?username=gateway&password=gateway-pass")
    root = ET.fromstring(guide)
    assert status == 200 and "hidden" not in guide
    assert jellyfin_sync._state["guide_fetch"] >= before  # Jellyfin's cache age is tracked
    assert {node.get("id") for node in root.findall("channel")} == {
        stream["epg_channel_id"] for stream in streams}
    assert {node.get("channel") for node in root.findall("programme")} == {
        stream["epg_channel_id"] for stream in streams}
    assert http(server + "/player_api.php?username=gateway&password=bad")[0] == 401
    assert http(server + "/xmltv.php?username=gateway&password=bad")[0] == 401
    gateway[0]["enabled"] = False
    assert http(server + "/player_api.php?username=gateway&password=gateway-pass")[0] == 401


def test_xtream_exports_enabled_folders_and_selected_favorites(server, gateway):
    folders, favorites = gateway[2], gateway[3]
    _, streams = _api(server, "get_live_streams")
    stream_id = streams[0]["stream_id"]
    for folder in folders:
        folder["jellyfin"] = False
    status, streams = _api(server, "get_live_streams")
    assert status == 200 and streams == []
    assert _api(server, "get_live_categories")[1] == []
    status, guide = http(server + "/xmltv.php?username=gateway&password=gateway-pass")
    assert status == 200 and ET.fromstring(guide).findall("channel") == []
    assert _response(server + f"/live/gateway/gateway-pass/{stream_id}.ts")[0] == 404
    folders.append({"id": "favorites", "name": "Favoriten", "jellyfin": True,
                    "jellyfin_scope": "selected"})
    # A custom bouquet is not implicitly duplicated into Favorites anymore.
    assert _api(server, "get_live_streams")[1] == []
    favorites[0]["folders"] = ["favorites"]
    favorites[0]["jellyfin"] = False
    assert _api(server, "get_live_streams")[1] == []
    folders[-1]["jellyfin_scope"] = "all"
    assert [s["name"] for s in _api(server, "get_live_streams")[1]] == ["News"]
    folders[-1]["jellyfin_scope"] = "selected"
    favorites[0]["jellyfin"] = True
    assert [s["name"] for s in _api(server, "get_live_streams")[1]] == ["News"]
    folders[0]["jellyfin"] = True
    favorites[0]["folders"] = ["sat"]
    assert len(_api(server, "get_live_streams")[1]) == 1
    favorites[0]["folders"].append("iptv")
    folders[1]["jellyfin"] = True
    assert len(_api(server, "get_live_streams")[1]) == 2


def test_xtream_live_numbers_follow_e2proxy_order(server, gateway):
    folders, favorites = gateway[2], gateway[3]
    favorites[:] = [
        {"ref": f"1:0:1:{name}:", "name": name, "channel_number": number, "folders": ["sat"]}
        for name, number in [("ZDF", 34), ("PULS 4", 35), ("FOX", 29), ("News", 7)]]
    favorites[-1]["folders"].append("iptv")
    status, streams = _api(server, "get_live_streams")
    assert status == 200
    assert [(s["name"], s["num"]) for s in streams] == [
        ("ZDF", 1), ("PULS 4", 2), ("FOX", 3), ("News", 4), ("News", 5)]
    favorites.insert(0, favorites.pop(2))
    folders.reverse()
    assert [(s["name"], s["num"]) for s in _api(server, "get_live_streams")[1]] == [
        ("News", 1), ("FOX", 2), ("ZDF", 3), ("PULS 4", 4), ("News", 5)]


def test_xtream_live_redirects_sat_and_iptv_without_media_proxy(server, gateway):
    _, categories = _api(server, "get_live_categories")
    for category in categories:
        _, streams = _api(server, "get_live_streams", category_id=category["category_id"])
        stream_id = streams[0]["stream_id"]
        path = f"/live/gateway/gateway-pass/{stream_id}.ts"
        status, headers = _response(server + path)
        assert status == 302 and headers["Cache-Control"] == "no-store"
        if category["category_name"] == "IPTV":
            assert headers["Location"].startswith("https://provider.invalid/live/")
        else:
            assert headers["Location"].startswith("/stream?")
            assert "profile=jellyfin" in headers["Location"]
        assert _response(server + path, "HEAD")[0] == 302
        assert _response(server + path.replace("gateway-pass", "wrong"))[0] == 401
    gateway[1].update(stream=True, record=True, jellyfin_mode="proxy")
    assert http(server + "/player_api.php?username=gateway&password=gateway-pass"
                "&action=get_live_streams")[0] == 200


def test_xtream_direct_redirect_follows_active_server_and_preserves_override(server, gateway, monkeypatch):
    from e2proxy import iptv_vod

    provider = gateway[1]
    provider.update(url="http://first.invalid", jellyfin_url="", jellyfin_mode="proxy",
                    stream=True, record=True)
    _, categories = _api(server, "get_live_categories")
    category = next(c for c in categories if c["category_name"] == "IPTV")
    stream_id = _api(server, "get_live_streams", category_id=category["category_id"])[1][0]["stream_id"]
    snapshot = {
        "folders": [{"id": "movies", "kind": "movie", "name": "Movies"},
                    {"id": "shows", "kind": "series", "name": "Shows"}],
        "movies": [{"id": "42", "name": "Movie", "extension": "mp4", "folder_ids": ["movies"]}],
        "series": [{"id": "7", "name": "Show", "folder_ids": ["shows"]}],
        "episodes": [{"id": "101", "series_id": "7", "name": "Episode", "season": 1,
                      "episode": 1, "extension": "mkv", "folder_ids": ["shows"]}],
    }
    monkeypatch.setattr(iptv_vod, "get_vod_snapshot", lambda provider_id: snapshot)
    movie_id = _api(server, "get_vod_streams")[1][0]["stream_id"]
    show_id = _api(server, "get_series")[1][0]["series_id"]
    episode_id = _api(server, "get_series_info", series_id=show_id)[1]["episodes"]["1"][0]["id"]
    paths = [(server + f"/live/gateway/gateway-pass/{stream_id}.ts", "live"),
             (server + f"/movie/gateway/gateway-pass/{movie_id}.mp4", "movie"),
             (server + f"/series/gateway/gateway-pass/{episode_id}.mkv", "series")]
    for path, kind in paths:
        assert _response(path)[1]["Location"].startswith(f"http://first.invalid/{kind}/")
    provider["url"] = "https://second.invalid"
    for path, kind in paths:
        assert _response(path)[1]["Location"].startswith(f"https://second.invalid/{kind}/")
    provider["jellyfin_url"] = "https://override.invalid"
    for path, kind in paths:
        assert _response(path)[1]["Location"].startswith(f"https://override.invalid/{kind}/")
    provider["jellyfin_url"] = ""
    for path, kind in paths:
        assert _response(path)[1]["Location"].startswith(f"https://second.invalid/{kind}/")


def test_xtream_sat_redirect_serves_raw_shared_tuner(server, gateway, monkeypatch):
    from e2proxy import http_proxy, receivers

    ref = "1:0:1:NEWS:"
    monkeypatch.setattr(http_proxy, "get_channels", lambda: [{"ref": ref, "name": "News"}])
    monkeypatch.setattr(http_proxy, "get_device_profile", lambda name: {
        "transcode_profile": "pass", "receiver": "auto", "shared_stream": True})
    monkeypatch.setattr(http_proxy, "get_transcode_profile",
                        lambda name: {"codec": "pass", "label": "pass"})
    monkeypatch.setattr(http_proxy, "get_free_receiver", lambda *args, **kwargs: "rx1")
    monkeypatch.setattr(http_proxy, "zap_with_failover", lambda rid, epoch, *args, **kwargs: (rid, epoch))
    monkeypatch.setattr(http_proxy, "open_shared_passthrough", lambda rid, service_ref: object())
    monkeypatch.setattr(http_proxy, "stream_shared_passthrough",
                        lambda subscription, rid, service_ref, wfile, *args, **kw: wfile.write(b"raw-sat"))
    with receivers.receiver_lock:
        receivers._receiver_state["rx1"] = None
    _, categories = _api(server, "get_live_categories")
    sat = next(category for category in categories if category["category_name"] == "Satellite")
    stream_id = _api(server, "get_live_streams", category_id=sat["category_id"])[1][0]["stream_id"]
    status, body = http(server + f"/live/gateway/gateway-pass/{stream_id}.ts")
    assert status == 200 and body == "raw-sat"
    assert receivers._receiver_state["rx1"] is None


def test_private_client_restriction():
    from e2proxy.xtream_gateway import _direct_private_client, _private_client

    assert _private_client("127.0.0.1") and _private_client("10.2.3.4")
    assert _private_client("::ffff:192.168.1.1")
    assert not _private_client("8.8.8.8") and not _private_client("invalid")
    assert not _direct_private_client("127.0.0.1", {"X-Forwarded-For": "8.8.8.8"})


def test_xtream_selection_errors_fail_closed(server, gateway, monkeypatch):
    from e2proxy import iptv_catalog, xtream_gateway

    url = server + "/player_api.php?username=gateway&password=gateway-pass&action=get_live_streams"
    monkeypatch.setattr(iptv_catalog, "get_live_item", lambda provider_id, item_id: None)
    assert http(url)[0] == 503
    monkeypatch.setattr(iptv_catalog, "get_live_item",
                        lambda provider_id, item_id: {"extension": "ts"})
    monkeypatch.setattr(xtream_gateway, "_stable_id", lambda *args: 1)
    assert http(url)[0] == 503


def test_xtream_skips_a_single_missing_channel(server, gateway, monkeypatch):
    from e2proxy import iptv_catalog

    gateway[3].append({"ref": "iptv:dedicated:43", "name": "Gone", "folders": ["iptv"]})
    monkeypatch.setattr(iptv_catalog, "get_live_item",
                        lambda pid, ident: {"id": ident, "extension": "ts"} if ident == "42" else None)
    status, streams = _api(server, "get_live_streams")
    assert status == 200 and [stream["name"] for stream in streams] == ["News", "News"]


def test_xtream_guide_limit_fails_instead_of_truncating(server, gateway, monkeypatch):
    from e2proxy import xtream_gateway

    monkeypatch.setattr(xtream_gateway, "MAX_GUIDE_BYTES", 20)
    status, body = http(server + "/xmltv.php?username=gateway&password=gateway-pass")
    assert status == 503 and "<tv" not in body


def test_xtream_vod_folders_selected_media_and_revocation(server, gateway, monkeypatch):
    from e2proxy import iptv_vod

    snapshot = {
        "folders": [{"id": "movies", "kind": "movie", "name": "Movies"},
                    {"id": "family", "kind": "movie", "name": "Family"},
                    {"id": "shows", "kind": "series", "name": "Shows"}],
        "movies": [{"id": "42", "name": "Demo Movie", "extension": "mp4",
                    "folder_ids": ["movies", "family"]}],
        "series": [{"id": "7", "name": "Demo Show", "folder_ids": ["shows"]}],
        "episodes": [{"id": "101", "series_id": "7", "name": "Pilot", "season": 1,
                      "episode": 1, "extension": "mkv", "folder_ids": ["shows"]}],
    }
    monkeypatch.setattr(iptv_vod, "get_vod_snapshot", lambda provider_id: snapshot)
    _, movie_categories = _api(server, "get_vod_categories")
    _, show_categories = _api(server, "get_series_categories")
    assert {item["category_name"] for item in movie_categories} == {"Movies", "Family"}
    assert [item["category_name"] for item in show_categories] == ["Shows"]
    _, movies = _api(server, "get_vod_streams",
                     category_id=movie_categories[0]["category_id"])
    assert len(movies) == 1 and movies[0]["container_extension"] == "mp4"
    movie_id = movies[0]["stream_id"]
    _, details = _api(server, "get_vod_info", vod_id=movie_id)
    assert details["movie_data"]["stream_id"] == movie_id
    _, shows = _api(server, "get_series", category_id=show_categories[0]["category_id"])
    assert len(shows) == 1 and shows[0]["name"] == "Demo Show"
    revision = shows[0]["last_modified"]
    assert _api(server, "get_series")[1][0]["last_modified"] == revision
    snapshot["episodes"].append({"id": "102", "series_id": "7", "name": "Second",
                                 "season": 1, "episode": 2, "extension": "mkv",
                                 "folder_ids": ["shows"]})
    assert _api(server, "get_series")[1][0]["last_modified"] != revision
    snapshot["episodes"].reverse()
    updated_revision = _api(server, "get_series")[1][0]["last_modified"]
    snapshot["episodes"].reverse()
    assert _api(server, "get_series")[1][0]["last_modified"] == updated_revision
    snapshot["episodes"].pop()
    assert _api(server, "get_series")[1][0]["last_modified"] == revision
    _, series = _api(server, "get_series_info", series_id=shows[0]["series_id"])
    episode = series["episodes"]["1"][0]
    assert episode["title"] == "Pilot" and episode["episode_num"] == 1
    movie_url = f"/movie/gateway/gateway-pass/{movie_id}.mp4"
    episode_url = f"/series/gateway/gateway-pass/{episode['id']}.mkv"
    for path, kind in ((movie_url, "movie"), (episode_url, "series")):
        status, headers = _response(server + path)
        assert status == 302 and headers["Location"].startswith(f"https://provider.invalid/{kind}/")
        assert _response(server + path, "HEAD")[0] == 302
        assert _response(server + path.replace("gateway-pass", "wrong"))[0] == 401
    snapshot["movies"].clear()
    snapshot["episodes"].clear()
    assert _response(server + movie_url)[0] == 404
    assert _response(server + episode_url)[0] == 404


def test_xtream_proxy_delivery_streams_through_this_node(server, gateway, monkeypatch):
    from e2proxy import iptv_servers, iptv_vod, usage

    begin, sources = usage.begin_vod, []
    monkeypatch.setattr(usage, "begin_vod", lambda *args, **kw: (
        sources.append(kw["source"]), begin(*args, **kw))[1])
    settings, provider = gateway[0], gateway[1]
    requests = []

    class Provider(http_server.BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", "5")
            self.end_headers()
            self.wfile.write(b"movie")

        def log_message(self, *args):
            pass

    upstream = http_server.ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
    provider["jellyfin_url"] = f"http://127.0.0.1:{upstream.server_port}"
    settings["delivery"] = "proxy"
    monkeypatch.setattr(iptv_vod.iptv, "get_provider", lambda pid: provider)
    monkeypatch.setattr(iptv_vod, "_max_streams", None)
    monkeypatch.setattr(iptv_servers, "remember", lambda *args: None)
    monkeypatch.setattr(iptv_vod, "get_vod_snapshot", lambda provider_id: {
        "folders": [{"id": "movies", "kind": "movie", "name": "Movies"}],
        "movies": [{"id": "42", "name": "Demo", "extension": "mp4", "folder_ids": ["movies"]}],
        "series": [], "episodes": []})
    try:
        _, categories = _api(server, "get_live_categories")
        iptv_category = next(c for c in categories if c["category_name"] == "IPTV")
        _, streams = _api(server, "get_live_streams", category_id=iptv_category["category_id"])
        status, headers = _response(server + f"/live/gateway/gateway-pass/{streams[0]['stream_id']}.ts")
        assert status == 302
        assert headers["Location"].startswith("/stream?ref=iptv%3Adedicated%3A42")
        assert "profile=jellyfin" in headers["Location"]
        _, movies = _api(server, "get_vod_streams")
        path = f"/movie/gateway/gateway-pass/{movies[0]['stream_id']}.mp4"
        status, headers = _response(server + path, "HEAD")
        assert status == 200 and headers["Content-Type"] == "video/mp4" and requests == []
        with urllib.request.urlopen(server + path, timeout=10) as response:
            assert response.read() == b"movie"
            assert "provider-pass" not in str(response.headers)
        assert requests == ["/movie/provider-user/provider-pass/42.mp4"]
        assert sources == ["Xtream-Gateway"]
    finally:
        upstream.shutdown()
        upstream.server_close()


def test_xtream_never_redirects_a_routed_provider(server, gateway, monkeypatch):
    """A redirect would let Jellyfin contact the provider past the configured exit site."""
    from e2proxy import iptv_pool, iptv_route, iptv_vod

    monkeypatch.setattr(iptv_route, "peer_of", lambda provider_id: "wien")
    monkeypatch.setattr(iptv_vod.iptv, "get_provider", lambda pid: gateway[1])
    monkeypatch.setattr(iptv_vod, "_max_streams", None)
    opened = []

    class Upstream(io.BytesIO):
        status, headers, peer_id = 200, {"Content-Length": "5"}, "wien"

    monkeypatch.setattr(iptv_route, "open_upstream", lambda *args: opened.append(args[1:3]) or Upstream(b"movie"))
    monkeypatch.setattr(iptv_vod, "get_vod_snapshot", lambda provider_id: {
        "folders": [{"id": "movies", "kind": "movie", "name": "Movies"}],
        "movies": [{"id": "42", "name": "Demo", "extension": "mp4", "folder_ids": ["movies"]}],
        "series": [], "episodes": []})
    _, categories = _api(server, "get_live_categories")
    category = next(c for c in categories if c["category_name"] == "IPTV")
    _, streams = _api(server, "get_live_streams", category_id=category["category_id"])
    status, headers = _response(server + f"/live/gateway/gateway-pass/{streams[0]['stream_id']}.ts")
    assert status == 302 and headers["Location"].startswith("/stream?ref=iptv")
    _, movies = _api(server, "get_vod_streams")
    with urllib.request.urlopen(server + f"/movie/gateway/gateway-pass/{movies[0]['stream_id']}.mp4",
                                timeout=10) as response:
        assert response.read() == b"movie"
    assert opened == [("movie", "42")] and iptv_pool.streams() == []


def test_xtream_keeps_titles_with_a_backup_on_this_node(server, gateway, monkeypatch):
    """After a redirect nobody could change to the backup; other titles stay direct."""
    from e2proxy import iptv_backup, iptv_vod

    monkeypatch.setattr(iptv_vod, "get_vod_snapshot", lambda provider_id: {
        "folders": [{"id": "movies", "kind": "movie", "name": "Movies"}],
        "movies": [{"id": ident, "name": name, "extension": "mp4", "folder_ids": ["movies"]}
                   for ident, name in (("42", "Demo"), ("43", "Other"))],
        "series": [], "episodes": []})
    monkeypatch.setattr(iptv_backup, "resolve", lambda entry: (
        iptv_vod._File("spare", "movie", "", "7", "mkv", 0, 0) if entry.item_id == "42" else None, 0))
    opened = []

    def proxy(handler, entry, *args, **kwargs):
        opened.append(entry.item_id)
        handler.send_text("movie")

    monkeypatch.setattr(iptv_vod, "_proxy_file", proxy)
    _, movies = _api(server, "get_vod_streams")
    answers = {movie["name"]: _response(server + f"/movie/gateway/gateway-pass/{movie['stream_id']}.mp4")
               for movie in movies}
    assert answers["Demo"][0] == 200 and opened == ["42"]
    assert answers["Other"][0] == 302 and answers["Other"][1]["Location"].endswith("/43.mp4")


@pytest.mark.parametrize("routed", [False, True])
def test_vod_redirect_never_brokers_movies_but_keeps_live_here(server, gateway, monkeypatch, routed):
    """Movies play from their own provider even with a backup; a routed one stays on its route."""
    from e2proxy import iptv_backup, iptv_route, iptv_vod

    settings, provider = gateway[:2]
    settings["delivery"] = "vod_redirect"
    monkeypatch.setattr(iptv_vod.iptv, "get_provider", lambda pid: provider)
    monkeypatch.setattr(iptv_route, "peer_of", lambda pid: "wien" if routed else "")
    monkeypatch.setattr(iptv_vod, "get_vod_snapshot", lambda provider_id: {
        "folders": [{"id": "movies", "kind": "movie", "name": "Movies"}],
        "movies": [{"id": "42", "name": "Demo", "extension": "mp4", "folder_ids": ["movies"]}],
        "series": [], "episodes": []})
    monkeypatch.setattr(iptv_backup, "resolve", lambda entry: (
        iptv_vod._File("spare", "movie", "", "7", "mkv", 0, 0), 0))
    opened = []

    def proxy(handler, entry, *args, **kwargs):
        opened.append((entry.provider, entry.item_id, kwargs["failover"]))
        handler.send_text("movie")

    monkeypatch.setattr(iptv_vod, "_proxy_file", proxy)
    _, movies = _api(server, "get_vod_streams")
    status, headers = _response(server + f"/movie/gateway/gateway-pass/{movies[0]['stream_id']}.mp4")
    if routed:
        assert status == 200 and opened == [("dedicated", "42", False)]
    else:
        assert status == 302 and opened == []
        assert headers["Location"] == "https://provider.invalid/movie/provider-user/provider-pass/42.mp4"
    _, categories = _api(server, "get_live_categories")
    category = next(c for c in categories if c["category_name"] == "IPTV")
    _, streams = _api(server, "get_live_streams", category_id=category["category_id"])
    status, headers = _response(server + f"/live/gateway/gateway-pass/{streams[0]['stream_id']}.ts")
    assert status == 302 and headers["Location"].startswith("/stream?ref=iptv")


def test_live_viewer_with_source_policies_does_not_block_other_requests(server, gateway, monkeypatch):
    from e2proxy import live_sources, source_policy, xtream_gateway

    gateway[0]["delivery"] = "vod_redirect"
    monkeypatch.setattr(xtream_gateway, "_live_snapshot", lambda provider: (
        [], [{"stream_id": 9, "_favorite": {"channel_id": "one"}, "_ref": "iptv:dedicated:1"}]))
    monkeypatch.setattr(source_policy, "configured", lambda: True)
    free = []

    def serve(handler, *args):
        free.append(xtream_gateway._work_slot.acquire(blocking=False))
        if free[0]:
            xtream_gateway._work_slot.release()
        handler.send_text("live")
        return True

    monkeypatch.setattr(live_sources, "try_serve", serve)
    status, _ = _response(server + "/live/gateway/gateway-pass/9.ts")
    assert status == 200 and free == [True]


def test_xtream_uses_real_provider_scoped_vod_selections(server, gateway, monkeypatch, tmp_path):
    from e2proxy import iptv, iptv_vod
    from e2proxy.extensions import Request

    monkeypatch.setattr(iptv, "DATA_DIR", str(tmp_path))
    with iptv_vod._db() as db, db:
        db.execute("INSERT INTO movies VALUES ('dedicated','42','Selected movie','mp4')")
        db.execute("INSERT INTO movies VALUES ('other','43','Other account','mp4')")
        db.execute("""INSERT INTO series_rules VALUES
                   ('dedicated','7','Selected show','all','[]','[]')""")
        db.execute("""INSERT INTO episodes VALUES
                   ('dedicated','7','101','Selected episode',1,1,'mkv')""")
    for kind, ident, folder in (("movie", "42", "movies"), ("series", "7", "series")):
        request = Request("POST", "", {}, {"kind": kind, "id": ident,
                          "provider_id": "dedicated", "folder_ids": [folder]}, "127.0.0.1")
        assert iptv_vod.assign_folders(request)["ok"]
    _, movies = _api(server, "get_vod_streams")
    _, series = _api(server, "get_series")
    assert [item["name"] for item in movies] == ["Selected movie"]
    assert [item["name"] for item in series] == ["Selected show"]
    revision = series[0]["last_modified"]
    with iptv_vod._db() as db, db:
        db.execute("INSERT INTO display_names VALUES ('dedicated','movie','42','Better movie')")
        db.execute("INSERT INTO display_names VALUES ('dedicated','series','7','Better show')")
    _, movies = _api(server, "get_vod_streams")
    _, series = _api(server, "get_series")
    assert [item["name"] for item in movies] == ["Better movie"]
    # A renamed series needs a new revision, or Jellyfin's incremental sync skips it.
    assert [item["name"] for item in series] == ["Better show"]
    assert series[0]["last_modified"] != revision
    assert _api(server, "get_vod_info", vod_id=movies[0]["stream_id"])[1]["info"]["name"] == "Better movie"
    assert _api(server, "get_series_info", series_id=series[0]["series_id"])[1][
        "episodes"]["1"][0]["title"] == "Selected episode"


def test_xtream_exports_all_existing_providers(server, gateway, monkeypatch, tmp_path):
    """A channel or title of a second provider plays with that provider's own account."""
    from e2proxy import iptv, iptv_vod

    settings, dedicated, _, favorites = gateway
    second = {**dedicated, "id": "second", "username": "second-user", "password": "second-pass"}
    monkeypatch.setattr(iptv, "get_providers", lambda: [dedicated, second])
    monkeypatch.setattr(iptv, "get_provider", lambda ident: {"dedicated": dedicated, "second": second}.get(ident))
    monkeypatch.setattr(iptv, "DATA_DIR", str(tmp_path))
    favorites.append({"ref": "iptv:second:50", "name": "Second", "folders": ["iptv"]})
    with iptv_vod._db() as db, db:
        db.execute("INSERT INTO movies VALUES ('second','43','Second movie','mp4')")
        db.execute("INSERT INTO vod_memberships VALUES ('movies','second','43')")
    _, movies = _api(server, "get_vod_streams")
    _, live = _api(server, "get_live_streams")
    assert [item["name"] for item in movies] == ["Second movie"]
    assert "Second" in [item["name"] for item in live] and "Hidden" not in [item["name"] for item in live]
    assert not any(key.startswith("_") for key in movies[0])
    channel = next(item for item in live if item["name"] == "Second")
    for path in (f"/movie/gateway/gateway-pass/{movies[0]['stream_id']}.mp4",
                 f"/live/gateway/gateway-pass/{channel['stream_id']}.ts"):
        status, headers = _response(server + path)
        assert status == 302 and "/second-user/second-pass/" in headers["Location"]
    settings["delivery"] = "proxy"
    assert _response(server + path)[1]["Location"].startswith("/stream?")


def test_xtream_exception_does_not_log_credentials(server, monkeypatch, caplog):
    from e2proxy import xtream_gateway

    def broken(handler, parsed):
        raise ValueError("provider-pass gateway-pass")

    monkeypatch.setattr(xtream_gateway, "handle", broken)
    status, body = http(server + "/live/gateway/gateway-pass/1.ts")
    assert status == 500 and "gateway-pass" not in body
    assert "gateway-pass" not in caplog.text and "provider-pass" not in caplog.text


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
                    reason="ffmpeg and ffprobe are required for playback verification")
def test_ffprobe_follows_live_movie_and_series_redirects(server, gateway, monkeypatch):
    from e2proxy import iptv_vod

    encoded = subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=64x64:r=5",
         "-t", "1", "-c:v", "mpeg2video", "-f", "mpegts", "pipe:1"],
        capture_output=True, timeout=30, check=True).stdout
    accesses = []

    class Provider(http_server.BaseHTTPRequestHandler):
        def do_GET(self):
            accesses.append(self.path.split("/")[1])
            self.send_response(200)
            self.send_header("Content-Type", "video/mp2t")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, fmt, *args):
            pass

    upstream = http_server.ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=upstream.serve_forever, daemon=True)
    thread.start()
    gateway[1]["jellyfin_url"] = f"http://127.0.0.1:{upstream.server_port}"
    from e2proxy import xtream_gateway
    monkeypatch.setattr(xtream_gateway, "_provider", lambda settings: gateway[1])
    monkeypatch.setattr(iptv_vod, "get_vod_snapshot", lambda provider_id: {
        "folders": [{"id": "m", "kind": "movie", "name": "Movies"},
                    {"id": "s", "kind": "series", "name": "Shows"}],
        "movies": [{"id": "42", "name": "Movie", "extension": "ts", "folder_ids": ["m"]}],
        "series": [{"id": "7", "name": "Show", "folder_ids": ["s"]}],
        "episodes": [{"id": "101", "series_id": "7", "name": "Episode",
                      "season": 1, "episode": 1, "extension": "ts", "folder_ids": ["s"]}],
    })
    try:
        _, categories = _api(server, "get_live_categories")
        iptv_folder = next(c["category_id"] for c in categories if c["category_name"] == "IPTV")
        live = _api(server, "get_live_streams", category_id=iptv_folder)[1][0]["stream_id"]
        movie = _api(server, "get_vod_streams")[1][0]["stream_id"]
        series_id = _api(server, "get_series")[1][0]["series_id"]
        episode = _api(server, "get_series_info", series_id=series_id)[1]["episodes"]["1"][0]["id"]
        for kind, ident in (("live", live), ("movie", movie), ("series", episode)):
            path = f"/{kind}/gateway/gateway-pass/{ident}.ts"
            result = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type",
                 "-of", "json", server + path], capture_output=True, timeout=30)
            assert result.returncode == 0
            assert any(item.get("codec_type") == "video"
                       for item in json.loads(result.stdout)["streams"])
        assert accesses == ["live", "movie", "series"]
    finally:
        upstream.shutdown()
        upstream.server_close()
        thread.join(timeout=5)
