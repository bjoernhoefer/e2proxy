"""Jellyfin folders, filtered guide and shared raw-stream regressions."""
import json
import threading
import time
import xml.etree.ElementTree as ET

from conftest import http


def _restore_config(monkeypatch, folders):
    from e2proxy import config

    cfg = config.get_config()
    cfg["channel_folders"] = folders
    monkeypatch.setattr(config, "_config", cfg)


def test_folder_crud_and_multi_folder_jellyfin_playlist(server, monkeypatch, tmp_path):
    import e2proxy.favorites as favorites
    from e2proxy import config, http_proxy, iptv, iptv_catalog

    monkeypatch.setattr(favorites, "FAVORITES_FILE", str(tmp_path / "favorites.json"))
    old_config = config.get_config()
    folders = [
        {"id": "favorites", "name": "Favoriten", "position": 0},
        {"id": "news", "name": "News", "position": 1},
    ]
    _restore_config(monkeypatch, folders)
    try:
        status, body = http(server + "/api/folders", "POST", folders)
        assert status == 200 and json.loads(body)["folders"][1]["channel_count"] == 0
        favorite = {
            "ref": "1:0:1:SAT:1:1:1:0:0:0:",
            "sources": ["iptv:one:42"],
            "name": "World News",
            "folders": ["favorites", "news"],
            "folder_sources": {"news": "iptv:one:42"},
            "channel_number": 37,
        }
        assert http(server + "/api/favorites", "POST", [favorite])[0] == 200
        monkeypatch.setattr(http_proxy, "get_channels", lambda: [
            {"ref": favorite["ref"], "name": "World News", "bouquet": "SAT"},
            {"ref": "iptv:one:42", "name": "World News", "bouquet": "News",
             "source": "iptv", "provider_id": "one", "stream_id": "42"},
        ])
        provider = {
            "id": "one", "name": "One", "url": "http://provider.invalid",
            "jellyfin_url": "http://jellyfin.invalid", "jellyfin_mode": "proxy",
            "username": "alice", "password": "secret", "stream": True,
        }
        monkeypatch.setattr(iptv, "get_providers", lambda: [provider])
        monkeypatch.setattr(iptv, "get_provider", lambda ident: provider)
        monkeypatch.setattr(iptv_catalog, "get_live_item",
                            lambda provider_id, item_id: {
                                "id": item_id, "name": "World News", "extension": "ts"})

        status, playlist = http(
            server + "/playlist.m3u?folder=all&profile=jellyfin")
        assert status == 200
        assert playlist.count('tvg-id="1_0_1_SAT_1_1_1_0_0_0_"') == 2
        assert 'tvg-chno="37"' in playlist
        assert 'group-title="Favoriten"' in playlist
        assert 'group-title="News"' in playlist
        assert "/stream?ref=iptv%3Aone%3A42&profile=jellyfin" in playlist
        assert "secret" not in playlist

        provider["jellyfin_mode"] = "direct"
        cfg = config.get_config()
        cfg["jellyfin_token"] = "required-token"
        monkeypatch.setattr(config, "_config", cfg)
        status, direct = http(
            server + "/playlist.m3u?folder=news&profile=jellyfin")
        assert status == 403
        status, direct = http(
            server + "/playlist.m3u?folder=news&profile=jellyfin&token=required-token")
        assert status == 200
        assert "http://jellyfin.invalid/live/alice/secret/42.ts" in direct
        listed = json.loads(http(server + "/api/folders")[1])
        assert listed == [
            {"id": "favorites", "name": "Favoriten", "position": 0, "channel_count": 1},
            {"id": "news", "name": "News", "position": 1, "channel_count": 1},
        ]
        status, body = http(
            server + "/api/folders", "POST",
            {"id": "sport", "name": "Sport", "position": 2})
        assert status == 200 and json.loads(body)["folders"][-1]["id"] == "sport"
        assert http(server + "/api/folders", "DELETE", {"id": "sport"})[0] == 200
        assert http(server + "/api/folders", "DELETE", {"id": "favorites"})[0] == 400
    finally:
        _restore_config(monkeypatch, old_config.get("channel_folders", []))


def test_folder_epg_keeps_only_playlist_channels(monkeypatch):
    from e2proxy import epg, playlist

    xml = """<tv>
  <channel id="sat_a"><display-name>A</display-name></channel>
  <channel id="sat_b"><display-name>B</display-name></channel>
  <programme channel="sat_a" start="20260101000000 +0000" stop="20260101010000 +0000"><title>A</title></programme>
  <programme channel="sat_b" start="20260101000000 +0000" stop="20260101010000 +0000"><title>B</title></programme>
</tv>"""
    monkeypatch.setattr(playlist, "_folder_rows", lambda channels, folder: [
        ({}, {"ref": "sat:a"}, {}),
    ])
    assert playlist.refs_for_folder("news") == {"sat_a"}
    filtered = epg.filter_epg_xml(xml, playlist.refs_for_folder("news"))
    root = ET.fromstring(filtered)
    assert [node.get("id") for node in root.findall("channel")] == ["sat_a"]
    assert [node.get("channel") for node in root.findall("programme")] == ["sat_a"]


def test_folder_epg_http_endpoint_filters_cached_guide(server, monkeypatch):
    from e2proxy import http_proxy

    xml = """<tv><channel id="a"/><channel id="b"/>
<programme channel="a"/><programme channel="b"/></tv>"""
    monkeypatch.setattr(http_proxy, "get_epg_xml", lambda force_refresh=False: xml)
    monkeypatch.setattr(http_proxy, "refs_for_folder", lambda folder: {"a"})
    status, body = http(server + "/epg.xml?folder=news")
    assert status == 200
    root = ET.fromstring(body)
    assert [node.get("id") for node in root.findall("channel")] == ["a"]
    assert [node.get("channel") for node in root.findall("programme")] == ["a"]


def test_source_filtered_playlists_and_guides(server, monkeypatch):
    from e2proxy import channels, http_proxy, iptv, iptv_catalog, playlist

    sat = "1:0:1:SAT:"
    live = "iptv:dedicated:42"
    entries = [{"ref": sat, "name": "Both"}, {"ref": live, "name": "Both"},
               {"ref": "iptv:other:43", "name": "Other"}]
    favorites = [
        {"ref": sat, "sources": [live], "name": "Both", "folders": ["favorites"],
         "channel_number": 1},
        {"ref": "iptv:other:43", "name": "Other", "folders": ["favorites"],
         "channel_number": 2},
    ]
    provider = {"id": "dedicated", "username": "demo", "password": "test",
                "jellyfin_mode": "proxy", "url": "http://example.invalid",
                "stream": True, "record": True}
    providers = [provider]
    monkeypatch.setattr(playlist, "get_channel_folders", lambda: [
        {"id": "favorites", "name": "Favorites"}])
    monkeypatch.setattr(playlist, "load_favorites", lambda: favorites)
    monkeypatch.setattr(playlist, "get_channel_logo", lambda name: "")
    monkeypatch.setattr(iptv, "get_providers", lambda: providers)
    monkeypatch.setattr(iptv, "get_provider", lambda ident: provider if ident == "dedicated" else None)
    monkeypatch.setattr(iptv_catalog, "get_live_item", lambda provider_id, item_id: {"extension": "ts"})
    monkeypatch.setattr(http_proxy, "get_channels", lambda: entries)
    monkeypatch.setattr(channels, "get_channels", lambda: entries)
    monkeypatch.setattr(http_proxy, "get_epg_xml", lambda force_refresh=False:
                        '<tv><channel id="1_0_1_SAT_"/><channel id="iptv_other_43"/></tv>')

    direct_query = "folder=favorites&source=direct&provider=dedicated"
    status, direct = http(server + "/playlist.m3u?profile=jellyfin&" + direct_query)
    assert status == 200 and direct.count("#EXTINF") == 1
    assert "/live/" in direct and "/stream?" not in direct
    assert "source=direct&amp;provider=dedicated" in direct
    assert "http://example.invalid/live/" in direct
    provider["url"] = "https://new.example.invalid"
    assert "https://new.example.invalid/live/" in http(server + "/playlist.m3u?" + direct_query)[1]
    provider["jellyfin_url"] = "https://alternative.invalid"
    assert "https://alternative.invalid/live/" in http(server + "/playlist.m3u?" + direct_query)[1]
    status, guide = http(server + "/epg.xml?" + direct_query)
    assert status == 200
    assert [item.get("id") for item in ET.fromstring(guide).findall("channel")] == ["1_0_1_SAT_"]
    status, sat_playlist = http(server + "/playlist.m3u?folder=favorites&source=sat")
    assert status == 200 and sat_playlist.count("#EXTINF") == 1
    assert "/stream?" in sat_playlist and "/live/" not in sat_playlist
    assert http(server + "/playlist.m3u?folder=favorites&source=direct")[0] == 404
    assert http(server + "/playlist.m3u?source=sat")[0] == 400
    assert http(server + "/epg.xml?source=sat")[0] == 400

    providers.append({"id": "duplicate", "username": "demo"})
    assert http(server + "/playlist.m3u?" + direct_query)[0] == 200
    assert http(server + "/epg.xml?" + direct_query)[0] == 200
    providers.pop()
    monkeypatch.setattr(iptv_catalog, "get_live_item", lambda *args: None)
    assert http(server + "/playlist.m3u?" + direct_query)[0] == 404
    assert http(server + "/epg.xml?" + direct_query)[0] == 400


def test_legacy_favorites_migrate_to_jellyfin_fields(monkeypatch, tmp_path):
    from e2proxy import favorites

    path = tmp_path / "favorites.json"
    path.write_text(json.dumps([
        {"ref": "sat:1", "name": "News", "group": "Nachrichten"},
        {"ref": "iptv:p:2", "name": "Sport"},
    ]))
    monkeypatch.setattr(favorites, "FAVORITES_FILE", str(path))
    monkeypatch.setattr(favorites, "get_config", lambda: {"channel_folders": []})
    monkeypatch.setattr(favorites, "update_config", lambda cfg: True)
    migrated = favorites.get_favorites()
    assert [item["channel_number"] for item in migrated] == [1, 2]
    assert migrated[0]["folders"][0] == "favorites"
    assert len(migrated[0]["folders"]) == 2
    assert migrated[1]["folders"] == ["favorites"]
    assert json.loads(path.read_text()) == migrated


def test_config_save_failure_restores_previous_in_memory_value(monkeypatch, tmp_path):
    from e2proxy import config

    monkeypatch.setattr(config, "CONFIG_FILE", str(tmp_path / "config.json"))
    previous = config.get_config()
    monkeypatch.setattr(config, "save_config", lambda: False)
    updated = {**previous, "proxy_host": "changed.invalid"}
    assert config.update_config(updated) is False
    assert config.get_config() == previous


def test_provider_direct_mode_defaults_to_active_url_and_preserves_override(server, monkeypatch, tmp_path):
    from e2proxy import iptv

    monkeypatch.setattr(iptv, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(iptv, "SETTINGS_FILE", str(tmp_path / "iptv.json"))
    account = {
        "name": "Jellyfin",
        "url": "http://provider.example",
        "username": "user",
        "password": "secret",
        "jellyfin_mode": "direct",
    }
    status, body = http(server + "/api/iptv/providers", "POST", account)
    assert status == 200
    account["id"] = json.loads(body)["provider"]["id"]
    assert json.loads(body)["provider"]["jellyfin_url"] == ""
    account["jellyfin_url"] = "http://apps.provider.example"
    status, body = http(server + "/api/iptv/providers", "POST", account)
    assert status == 200
    public = json.loads(body)["provider"]
    assert public["jellyfin_mode"] == "direct"
    assert public["jellyfin_url"] == account["jellyfin_url"]
    assert "secret" not in body
    stored = json.loads((tmp_path / "iptv.json").read_text())["providers"][0]
    assert stored["jellyfin_url"] == account["jellyfin_url"]


def test_access_log_redacts_playlist_token():
    from e2proxy.accesslog import _redact_path

    assert _redact_path(
        "/playlist.m3u?folder=news&token=secret&profile=jellyfin"
    ) == "/playlist.m3u?folder=news&token=%2A%2A%2A&profile=jellyfin"
    assert _redact_path("/live/user/secret/42.ts") == "/live/[redacted]"
    assert _redact_path("/movie/user/secret/42.mp4?token=other") == "/movie/[redacted]"
    assert _redact_path("/series/user/secret/42.mkv") == "/series/[redacted]"


def test_jellyfin_profile_shares_sat_receiver_connection(server, monkeypatch):
    from e2proxy import http_proxy, receivers

    ref = "1:0:1:SHARED:1:1:1:0:0:0:"
    active = []
    release = threading.Event()
    two_active = threading.Event()
    subscriptions = 0
    results = []

    monkeypatch.setattr(http_proxy, "get_channels",
                        lambda: [{"ref": ref, "name": "Shared", "bouquet": "SAT"}])
    monkeypatch.setattr(http_proxy, "get_device_profile", lambda name: {
        "transcode_profile": "pass", "receiver": "auto", "shared_stream": True})
    monkeypatch.setattr(http_proxy, "get_transcode_profile",
                        lambda name: {"codec": "pass", "label": "pass"})
    monkeypatch.setattr(http_proxy, "get_free_receiver", lambda *args, **kwargs: "rx1")
    monkeypatch.setattr(http_proxy, "zap_with_failover",
                        lambda rid, epoch, *args, **kwargs: (rid, epoch))

    def subscribe(rid, service_ref):
        nonlocal subscriptions
        subscriptions += 1
        return object()

    def stream(subscription, rid, service_ref, wfile, use_chunked=False):
        active.append(1)
        if len(active) == 2:
            two_active.set()
        assert release.wait(5)
        wfile.write(b"x")

    monkeypatch.setattr(http_proxy, "open_shared_passthrough", subscribe)
    monkeypatch.setattr(http_proxy, "stream_shared_passthrough", stream)
    with receivers.receiver_lock:
        receivers._receiver_state["rx1"] = None
    threads = [
        threading.Thread(
            target=lambda: results.append(http(
                server + f"/stream?ref={ref}&profile=jellyfin", timeout=10)),
            daemon=True)
        for _ in range(2)
    ]
    try:
        threads[0].start()
        assert wait_until(lambda: active == [1])
        threads[1].start()
        assert two_active.wait(5)
        assert subscriptions == 2
        assert receivers._receiver_state["rx1"]["users"] == 2
    finally:
        release.set()
        for thread in threads:
            thread.join(5)
    assert [status for status, _ in results] == [200, 200]
    assert receivers._receiver_state["rx1"] is None


def test_sat_passthrough_opens_one_upstream_for_two_subscribers(monkeypatch):
    from e2proxy import streaming

    opened = 0
    release = threading.Event()
    classes = []

    class Source:
        headers = {"Content-Type": "video/mp2t"}

        def __init__(self):
            self.first = True

        def read(self, size):
            if self.first:
                self.first = False
                assert release.wait(5)
                return b"transport"
            return b""

        def close(self):
            classes.append("closed")

    def open_source(rid, service_ref):
        nonlocal opened
        opened += 1
        return Source()

    monkeypatch.setattr(streaming, "_open_receiver_source", open_source)
    first = streaming.open_shared_passthrough("rx1", "sat:shared")
    second = streaming.open_shared_passthrough("rx1", "sat:shared")
    assert opened == 1
    release.set()
    assert list(first) == [b"transport"]
    assert list(second) == [b"transport"]
    first.close()
    second.close()
    assert classes == ["closed"]


def test_timed_out_shared_opener_closes_late_source(monkeypatch):
    from e2proxy import stream_share

    release = threading.Event()
    closed = threading.Event()

    class Source:
        def read(self, size):
            return b""

        def close(self):
            closed.set()

    def opener():
        assert release.wait(5)
        return Source()

    def run():
        try:
            stream_share.subscribe("late", opener)
        except Exception as exc:
            errors.append(exc)

    monkeypatch.setattr(stream_share, "STARTUP_TIMEOUT", 0.05)
    errors = []
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(1)
    assert not thread.is_alive() and isinstance(errors[-1], stream_share.SharedStreamError)
    release.set()
    assert closed.wait(2)


def wait_until(predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def test_shared_iptv_opens_only_one_provider_connection(monkeypatch):
    from e2proxy import http_proxy, iptv_stream

    reads = 0
    opener_count = 0
    both_open = threading.Barrier(3)
    release = threading.Event()

    class Response:
        headers = {"Content-Type": "video/mp2t"}

        def read(self, size):
            nonlocal reads
            if reads:
                return b""
            reads += 1
            assert release.wait(5)
            return b"stream"

        def close(self):
            pass

    class Handler:
        headers = {"User-Agent": "Jellyfin"}

        def __init__(self):
            self.status = None
            self.wfile = bytearray()

        def send_response(self, status):
            self.status = status

        def send_header(self, name, value):
            pass

        def end_headers(self):
            pass

    def opener(*args, **kwargs):
        nonlocal opener_count
        opener_count += 1
        return Response()

    monkeypatch.setattr(iptv_stream, "open_stream", opener)
    provider = {"id": "one", "url": "http://provider", "username": "u", "password": "p"}
    item = {"extension": "ts"}
    handlers = [Handler(), Handler()]

    class Writer:
        def __init__(self):
            self.data = bytearray()

        def write(self, data):
            self.data.extend(data)

    for handler in handlers:
        handler.wfile = Writer()

    def serve(handler):
        both_open.wait()
        http_proxy._proxy_iptv_stream(handler, "one", "42", provider, item, None)

    threads = [threading.Thread(target=serve, args=(handler,), daemon=True)
               for handler in handlers]
    for thread in threads:
        thread.start()
    both_open.wait()
    wait_until(lambda: opener_count == 1)
    time.sleep(0.05)
    release.set()
    for thread in threads:
        thread.join(5)
    assert opener_count == 1
    assert all(handler.status == 200 for handler in handlers)
    assert all(handler.wfile.data == b"stream" for handler in handlers)
