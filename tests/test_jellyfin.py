"""Jellyfin folders, filtered guide and shared raw-stream regressions."""
import json
import threading
import time
import xml.etree.ElementTree as ET

import pytest

from conftest import http


def _restore_config(monkeypatch, folders):
    from e2proxy import config

    cfg = config.get_config()
    cfg["channel_folders"] = folders
    monkeypatch.setattr(config, "_config", cfg)


def test_folder_crud_and_removed_jellyfin_playlist(server, monkeypatch, tmp_path):
    import e2proxy.favorites as favorites
    from e2proxy import config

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
        assert http(server + "/api/favorites", "POST",
                    [{**favorite, "jellyfin": "yes"}])[0] == 400
        assert http(server + "/api/favorites", "POST", [{**favorite, "jellyfin": False}])[0] == 200
        assert json.loads(http(server + "/api/favorites")[1])[0]["jellyfin"] is False
        assert http(server + "/api/favorites", "POST", [{**favorite, "custom_name": 1}])[0] == 400
        assert http(server + "/api/favorites", "POST", [favorite])[0] == 200
        for query in ("folder=all&profile=jellyfin", "folder=news&source=sat",
                      "folder=favorites&source=direct&provider=one"):
            assert http(server + "/playlist.m3u?" + query)[0] == 410
        listed = json.loads(http(server + "/api/folders")[1])
        assert listed == [
            {"id": "favorites", "name": "Favoriten", "position": 0, "channel_count": 0,
             "jellyfin": True, "jellyfin_scope": "selected", "plex": True, "enigma": True},
            {"id": "news", "name": "News", "position": 1, "channel_count": 1,
             "jellyfin": True, "jellyfin_scope": "all", "plex": True, "enigma": True},
        ]
        status, body = http(
            server + "/api/folders", "POST",
            {"id": "sport", "name": "Sport", "position": 2})
        assert status == 200 and json.loads(body)["folders"][-1] == {
            "id": "sport", "name": "Sport", "position": 2, "channel_count": 0,
            "jellyfin": False, "plex": False, "enigma": False, "jellyfin_scope": "selected"}
        assert http(server + "/api/folders", "POST",
                    {"id": "sport", "name": "Sport", "jellyfin": "yes"})[0] == 400
        changed = [{**item, "jellyfin": item["id"] != "news"} for item in listed]
        changed[0]["jellyfin_scope"] = "all"
        status, body = http(server + "/api/folders", "POST", changed)
        saved = {item["id"]: item for item in json.loads(body)["folders"]}
        assert saved["news"]["jellyfin"] is False and saved["favorites"]["jellyfin_scope"] == "all"
        assert http(server + "/api/folders", "POST",
                    {"id": "news", "name": "Nachrichten", "position": 1})[0] == 200
        renamed = json.loads(http(server + "/api/folders")[1])[1]
        assert renamed["name"] == "Nachrichten" and renamed["jellyfin"] is False
        status, body = http(
            server + "/api/folders", "POST",
            {"id": "sport", "name": "Sport", "position": 2})
        assert status == 200
        assert http(server + "/api/folders", "DELETE", {"id": "sport"})[0] == 200
        assert http(server + "/api/folders", "DELETE", {"id": "favorites"})[0] == 400
    finally:
        _restore_config(monkeypatch, old_config.get("channel_folders", []))


def test_epg_ignores_removed_folder_filter(server, monkeypatch):
    from e2proxy import http_proxy

    xml = """<tv><channel id="a"/><channel id="b"/></tv>"""
    monkeypatch.setattr(http_proxy, "get_epg_xml", lambda force_refresh=False: xml)
    status, body = http(server + "/epg.xml?folder=news")
    assert status == 200
    assert [node.get("id") for node in ET.fromstring(body).findall("channel")] == ["a", "b"]


def test_legacy_favorites_migrate_to_jellyfin_fields(monkeypatch, tmp_path):
    from e2proxy import favorites

    path = tmp_path / "favorites.json"
    path.write_text(json.dumps([
        {"ref": "sat:1", "name": "News", "group": "Nachrichten"},
        {"ref": "iptv:p:2", "name": "Sport"},
    ]))
    monkeypatch.setattr(favorites, "FAVORITES_FILE", str(path))
    settings = {"channel_folders": []}
    monkeypatch.setattr(favorites, "get_config", lambda: settings)
    monkeypatch.setattr(favorites, "update_config", lambda cfg: True)
    migrated = favorites.get_favorites()
    assert [item["channel_number"] for item in migrated] == [1, 2]
    assert migrated[0]["folders"] == ["folder-b6c785073a0b"]
    assert migrated[1]["folders"] == ["favorites"]
    assert [item["jellyfin"] for item in migrated] == [True, True]
    assert all(item["plex"] and item["enigma"] for item in migrated)
    assert json.loads(path.read_text()) == migrated
    assert favorites.migrate_favorite_data(migrated) is False


def test_legacy_jellyfin_settings_are_dropped(monkeypatch, tmp_path):
    from e2proxy import config, iptv

    cfg = {"jellyfin_token": "old", "device_profiles": {}, "transcode_profiles": {}}
    assert config.migrate_jellyfin_profile(cfg) and "jellyfin_token" not in cfg
    monkeypatch.setattr(iptv, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(iptv, "SETTINGS_FILE", str(tmp_path / "iptv.json"))
    (tmp_path / "iptv.json").write_text(json.dumps({"providers": [
        {"id": "p", "name": "P", "url": "http://x.invalid", "jellyfin_mode": "proxy"}]}))
    assert "jellyfin_mode" not in iptv.get_providers()[0]
    assert iptv.drop_legacy_settings() is True
    assert "jellyfin_mode" not in (tmp_path / "iptv.json").read_text()
    assert iptv.get_providers()[0]["url"] == "http://x.invalid"
    assert iptv.drop_legacy_settings() is False


def test_bouquet_exports_are_independent_and_survive_rename_and_delete(server, monkeypatch, tmp_path):
    from e2proxy import config, favorites, hdhr, iptv_catalog, openwebif, xtream_gateway

    monkeypatch.setattr(favorites, "FAVORITES_FILE", str(tmp_path / "favorites.json"))
    _restore_config(monkeypatch, [
        {"id": "favorites", "name": "Favoriten"},
        {"id": "tv", "name": "Meine Sender", "jellyfin": True, "jellyfin_scope": "selected",
         "plex": True, "enigma": True}])
    monkeypatch.setattr(config, "save_config", lambda: True)
    monkeypatch.setattr(favorites, "_notify_jellyfin", lambda: None)
    channels = [
        {"ref": f"1:0:1:{index}:1:1:1:0:0:0:", "name": name, "folders": ["favorites", "tv"],
         "jellyfin": name == "Jellyfin", "plex": name == "Plex", "enigma": name == "Enigma"}
        for index, name in enumerate(("Jellyfin", "Plex", "Enigma"), 1)]
    monkeypatch.setattr(hdhr, "get_channels", lambda: channels)
    monkeypatch.setattr(iptv_catalog, "get_live_channels", lambda: [])
    for target in ("plex", "enigma"):
        assert http(server + "/api/folders", "POST", {"id": "tv", "name": "TV", target: 1})[0] == 400
        assert http(server + "/api/favorites", "POST", [{**channels[0], target: "yes"}])[0] == 400
    assert http(server + "/api/favorites", "POST", channels)[0] == 200
    saved = json.loads(http(server + "/api/favorites")[1])
    assert all(favorite["folders"] == ["tv"] for favorite in saved)
    assert [row["GuideName"] for row in hdhr.build_hdhr_lineup()] == ["Plex"]
    assert [name for _, name in openwebif._owif_fav_list("tv")] == ["Enigma"]
    assert openwebif._owif_fav_list() == []
    assert [row["name"] for row in xtream_gateway._live_snapshot(None)[1]] == ["Jellyfin"]
    before = hdhr.build_hdhr_lineup()
    before_ref = openwebif._owif_bouquet_ref("tv")
    assert http(server + "/api/folders", "POST", {"id": "tv", "name": "Neu & TV"})[0] == 200
    assert hdhr.build_hdhr_lineup() == before
    assert openwebif._owif_bouquet_ref("tv") == before_ref
    folder = next(item for item in favorites.get_channel_folders() if item["id"] == "tv")
    assert folder["plex"] and folder["enigma"] and folder["jellyfin_scope"] == "selected"
    assert http(server + "/api/folders", "POST",
                {"id": "tv", "name": "Neu & TV", "plex": False, "enigma": False})[0] == 200
    assert hdhr.build_hdhr_lineup() == [] and openwebif._owif_fav_list("tv") == []
    assert [row["name"] for row in xtream_gateway._live_snapshot(None)[1]] == ["Jellyfin"]
    assert http(server + "/api/folders", "DELETE", {"id": "tv"})[0] == 200
    assert all(favorite["folders"] == ["favorites"] for favorite in favorites.get_favorites())


@pytest.mark.parametrize("nested", [False, True])
def test_enigma_named_bouquets_json_xml_and_channel_routing(monkeypatch, nested):
    import http.server as http_server
    import urllib.parse

    from e2proxy import iptv, iptv_catalog, openwebif

    bouquets = [{"id": "favorites", "name": "Favoriten"},
                {"id": "favoriten", "name": "IPTV & Sport"},
                {"id": "hidden", "name": "Hidden", "enigma": False}]
    channels = [{"ref": "1:0:1:1:1:1:1:0:0:0:", "name": "SAT", "folders": ["favorites"]},
                {"ref": "iptv:p:2", "name": "Sport & TV", "folders": ["favoriten"]},
                {"ref": "iptv:p:3", "name": "Off", "folders": ["favoriten"], "enigma": False},
                {"ref": "iptv:p:4", "name": "Hidden", "folders": ["hidden"]}]
    monkeypatch.setattr(openwebif, "get_channel_folders", lambda: bouquets)
    monkeypatch.setattr(openwebif, "load_favorites", lambda: channels)
    monkeypatch.setattr(iptv_catalog, "get_live_channels", lambda: [
        {"ref": f"iptv:p:{i}"} for i in (2, 3, 4)])
    monkeypatch.setattr(iptv, "get_providers", lambda: [])
    handler = object.__new__(openwebif.OpenWebifHandler)
    body, _, count = handler._filter_bouquet_payload(b'{"services":[]}', True, "", nested)
    listed = json.loads(body)["services"]
    assert count == 2 and [item["servicename"] for item in listed] == ["Favoriten", "IPTV & Sport"]
    if nested:
        assert [row["servicename"] for row in listed[1]["subservices"]] == ["Sport & TV"]
    else:
        assert [row["pos"] for row in listed] == [0, 1]
    ref = listed[1]["servicereference"]
    assert ref != openwebif._OWIF_FAV_BREF
    body, _, count = handler._filter_bouquet_payload(b"<e2servicelist/>", False, "", nested)
    assert count == 2
    assert [item.findtext("e2servicename") for item in ET.fromstring(body)] == ["Favoriten", "IPTV & Sport"]
    if nested:
        assert ET.fromstring(body)[1].find("e2servicelist/e2service/e2servicename").text == "Sport & TV"
    epg_refs = []

    def upstream_epg(path):
        epg_refs.extend(urllib.parse.parse_qs(urllib.parse.urlsplit(path).query)["sRef"])
        if path.startswith("/api"):
            return b'{"events":[{"title":"Sport now"}]}'
        return b"<e2eventlist><e2event><e2eventtitle>Sport now</e2eventtitle></e2event></e2eventlist>"

    monkeypatch.setattr(openwebif, "_owif_fetch_upstream", upstream_epg)
    srv = http_server.ThreadingHTTPServer(("127.0.0.1", 0), openwebif.OpenWebifHandler)
    worker = threading.Thread(target=srv.serve_forever, daemon=True)
    worker.start()
    base = f"http://127.0.0.1:{srv.server_port}"
    try:
        query = urllib.parse.urlencode({"sRef": ref})
        status, body = http(base + "/api/getservices?" + query)
        assert status == 200
        services = json.loads(body)["services"]
        assert [item["servicename"] for item in services] == ["Sport & TV"]
        assert services[0]["servicereference"] == "1:0:1:IPTV:p:2:0:0:0:0:"
        bare = ref.split('"')[1]
        assert json.loads(http(base + "/api/getservices?" +
                               urllib.parse.urlencode({"sRef": bare}))[1])["services"] == services
        assert json.loads(http(base + "/api/getservices?" + urllib.parse.urlencode({
            "sRef": "userbouquet.e2proxy_favoriten.tv"}))[1])["services"][0]["servicename"] == "SAT"
        status, body = http(base + "/web/getservices?" + query)
        assert status == 200
        assert [item.findtext("e2servicename") for item in ET.fromstring(body)] == ["Sport & TV"]
        status, body = http(base + "/api/epgnow?" + urllib.parse.urlencode({"bRef": ref}))
        assert status == 200 and json.loads(body)["events"] == [{"title": "Sport now"}]
        status, body = http(base + "/web/epgnow?" + query)
        assert status == 200 and ET.fromstring(body).findtext("e2event/e2eventtitle") == "Sport now"
        assert epg_refs == ["1:0:1:IPTV:p:2:0:0:0:0:"] * 2
        bouquets[1]["enigma"] = False
        assert json.loads(http(base + "/api/getservices?" + query)[1])["services"] == []
    finally:
        srv.shutdown()
        srv.server_close()
        worker.join(timeout=5)


def test_config_save_failure_restores_previous_in_memory_value(monkeypatch, tmp_path):
    from e2proxy import config

    monkeypatch.setattr(config, "CONFIG_FILE", str(tmp_path / "config.json"))
    previous = config.get_config()
    monkeypatch.setattr(config, "save_config", lambda: False)
    updated = {**previous, "proxy_host": "changed.invalid"}
    assert config.update_config(updated) is False
    assert config.get_config() == previous


def test_provider_gateway_url_defaults_to_active_url_and_preserves_override(server, monkeypatch, tmp_path):
    from e2proxy import iptv

    monkeypatch.setattr(iptv, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(iptv, "SETTINGS_FILE", str(tmp_path / "iptv.json"))
    account = {
        "name": "Jellyfin",
        "url": "http://provider.example",
        "username": "user",
        "password": "secret",
    }
    status, body = http(server + "/api/iptv/providers", "POST", account)
    assert status == 200
    account["id"] = json.loads(body)["provider"]["id"]
    assert json.loads(body)["provider"]["jellyfin_url"] == ""
    account["jellyfin_url"] = "http://apps.provider.example"
    status, body = http(server + "/api/iptv/providers", "POST", account)
    assert status == 200
    public = json.loads(body)["provider"]
    assert "jellyfin_mode" not in public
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


class _SmallChunkSource:
    """Receiver socket reads return a few KB, not 64 KB."""

    def __init__(self, chunks, delay=0.0):
        self.left = chunks
        self.delay = delay

    def read(self, size):
        if self.delay:
            time.sleep(self.delay)
        if self.left <= 0:
            return b""
        self.left -= 1
        return b"\x47" * 1316

    def close(self):
        pass


def test_shared_stream_survives_short_client_stall():
    from e2proxy import stream_share

    subscription = stream_share.subscribe(
        "stall", lambda: _SmallChunkSource(1500, delay=0.0005))
    received = 0
    for index, chunk in enumerate(subscription):
        received += len(chunk)
        if index == 20:
            time.sleep(0.3)
    subscription.close()
    assert received == 1500 * 1316
    assert stream_share._queued_bytes == 0


def test_shared_stream_drops_only_lagging_client_without_leak(monkeypatch):
    from e2proxy import stream_share

    monkeypatch.setattr(stream_share, "SUBSCRIBER_MAX_BYTES", 64 * 1316)
    monkeypatch.setattr(stream_share, "MAX_SKIPS_PER_WINDOW", 0)
    gate = threading.Event()

    class Source(_SmallChunkSource):
        def read(self, size):
            gate.wait(2)
            return super().read(size)

    fast = stream_share.subscribe("lag", lambda: Source(400, delay=0.001))
    slow = stream_share.subscribe("lag", lambda: Source(400, delay=0.001))
    fast_bytes = []
    reader = threading.Thread(
        target=lambda: fast_bytes.append(sum(len(c) for c in fast)), daemon=True)
    reader.start()
    gate.set()
    reader.join(5)
    assert fast_bytes == [400 * 1316]
    with pytest.raises(stream_share.SharedStreamError):
        for _ in slow:
            pass
    fast.close()
    slow.close()
    assert stream_share._queued_bytes == 0


class _BurstSource:
    """Provider dumping its timeshift buffer: numbered TS packets as fast as read."""

    def __init__(self, packets):
        self.total = packets
        self.sent = 0

    def read(self, size):
        if self.sent >= self.total:
            return b""
        self.sent += 1
        return b"\x47" + self.sent.to_bytes(4, "big") + bytes(183)

    def close(self):
        pass


def test_start_burst_reaches_slow_client_without_gap(monkeypatch):
    """v9.12: a hole from the start burst was fatal for Jellyfin's HLS in the browser."""
    from e2proxy import stream_share

    monkeypatch.setattr(stream_share, "SUBSCRIBER_MAX_BYTES", 20 * 188)
    source = _BurstSource(400)
    subscription = stream_share.subscribe("burst", lambda: source)
    time.sleep(0.2)
    assert source.sent <= 22  # the upstream is paused, not read ahead and discarded
    received = b"".join(subscription)
    subscription.close()
    assert received == b"".join(b"\x47" + n.to_bytes(4, "big") + bytes(183)
                                for n in range(1, 401))
    assert not subscription.inbox.skips
    assert stream_share._queued_bytes == 0


def test_hanging_client_holds_up_others_only_briefly(monkeypatch):
    from e2proxy import stream_share

    monkeypatch.setattr(stream_share, "SUBSCRIBER_MAX_BYTES", 20 * 188)
    monkeypatch.setattr(stream_share, "SHARED_WAIT_SECONDS", 0.3)
    gate = threading.Event()

    class Source(_BurstSource):
        def read(self, size):
            gate.wait(5)
            return super().read(size)

    source = Source(150)
    fast = stream_share.subscribe("hang", lambda: source)
    hanging = stream_share.subscribe("hang", lambda: source)
    started = time.monotonic()
    gate.set()
    assert sum(len(chunk) for chunk in fast) == 150 * 188
    assert time.monotonic() - started < 2  # one budget, not one wait per full queue
    assert not fast.inbox.skips and hanging.inbox.skips
    fast.close()
    hanging.close()
    assert stream_share._queued_bytes == 0


def test_closing_a_full_client_releases_the_waiting_upstream(monkeypatch):
    from e2proxy import stream_share

    monkeypatch.setattr(stream_share, "SUBSCRIBER_MAX_BYTES", 4 * 188)
    subscription = stream_share.subscribe("full", lambda: _BurstSource(10 ** 6))
    time.sleep(0.1)
    subscription.close()
    deadline = time.monotonic() + 2
    while not subscription.hub.ended and time.monotonic() < deadline:
        time.sleep(0.01)
    assert subscription.hub.ended
    assert stream_share._queued_bytes == 0


def test_client_over_wait_limit_skips_then_is_dropped(monkeypatch):
    """A client that never catches up resumes at live a few times before it is dropped."""
    from e2proxy import stream_share

    monkeypatch.setattr(stream_share, "SUBSCRIBER_MAX_BYTES", 4 * 188)
    monkeypatch.setattr(stream_share, "LONE_WAIT_SECONDS", 0)
    inbox = stream_share._Inbox()
    puts = 0
    while not inbox.final and puts < 1000:
        inbox.put(b"\x47" + bytes(187))
        puts += 1
    assert inbox.final and len(inbox.skips) == stream_share.MAX_SKIPS_PER_WINDOW
    assert puts > 4 * stream_share.MAX_SKIPS_PER_WINDOW
    inbox.close()


def test_client_resumes_at_a_packet_start_after_a_skip(monkeypatch):
    from e2proxy import stream_share

    monkeypatch.setattr(stream_share, "SUBSCRIBER_MAX_BYTES", 2 * 1040)
    monkeypatch.setattr(stream_share, "LONE_WAIT_SECONDS", 0)
    inbox = stream_share._Inbox()
    for _ in range(3):
        inbox.put(b"\x00" * 100 + (b"\x47" + bytes(187)) * 5)  # unaligned, like socket reads
    assert len(inbox.skips) == 1
    assert inbox.get() == (b"\x47" + bytes(187)) * 5
    inbox.close()
    assert stream_share._queued_bytes == 0


def test_orphaned_hub_closes_socket_backed_source():
    """Last client leaving must end the upstream even if its read keeps blocking."""
    import socket as socket_module
    from e2proxy import stream_share

    server, client = socket_module.socketpair()
    reading = threading.Event()

    class Source:
        def __init__(self):
            self._sock = client
            self.file = client.makefile("rb")  # holds the fd like HTTPResponse

        def read(self, size):
            reading.set()
            return self.file.read1(size)

        def close(self):
            pass  # like HTTPConnection.close() with a live response

    server.sendall(b"\x47" + bytes(187))
    subscription = stream_share.subscribe("orphan", Source)
    next(iter(subscription))
    assert reading.wait(2)
    hub = subscription.hub
    subscription.close()
    assert wait_until(lambda: hub.ended)
    assert "orphan" not in stream_share._hubs
    server.close()
    client.close()


def test_stop_ends_shared_stream_clients():
    from e2proxy import stream_share

    subscription = stream_share.subscribe(
        "iptv:p:1", lambda: _SmallChunkSource(100000, delay=0.001), info={"ip": "10.0.0.5"},
        label="Das Erste")
    next(iter(subscription))
    rows = stream_share.active()
    assert [(r["key"], r["label"], r["clients"][0]["ip"]) for r in rows] == [
        ("iptv:p:1", "Das Erste", "10.0.0.5")]
    assert stream_share.stop("iptv:p:1")
    assert wait_until(lambda: not stream_share.active())
    with pytest.raises(StopIteration):
        while True:
            next(subscription)
    subscription.close()
    assert not stream_share.stop("iptv:p:1")
    assert stream_share._queued_bytes == 0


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
        client_address = ("127.0.0.1", 0)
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


def test_custom_channel_names_survive_catalog_refresh(monkeypatch, tmp_path):
    import json
    from e2proxy import channels, extensions, favorites, unified_channels  # noqa: F401
    from e2proxy.extensions import Request

    path = tmp_path / "favorites.json"
    path.write_text(json.dumps([
        {"ref": "sat:1", "name": "Mein Sender", "custom_name": True},
        {"ref": "sat:2", "name": "Old"}]), encoding="utf-8")
    monkeypatch.setattr(favorites, "FAVORITES_FILE", str(path))
    monkeypatch.setattr(channels, "channel_cache", {"channels": [
        {"ref": "sat:1", "name": "ORF 1"}, {"ref": "sat:2", "name": "ORF 2"}]})
    result = extensions.resolve("GET", "/api/media/channels")(
        Request("GET", "/api/media/channels", {}, {}, "127.0.0.1"))
    assert result["ok"]
    custom = next(item for item in result["channels"] if item["ref"] == "sat:1")
    assert custom["name"] == "Mein Sender" and custom["custom_name"] is True
