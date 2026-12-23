"""Usage statistics: IPTV live, movies/series sessions, migration and report."""
import json
import time

import pytest

from e2proxy import usage
from tests.test_iptv_vod import MEDIA, _preview, iptv_store, provider  # noqa: F401 - fixture

SAT = "1:0:1:1:1:1:C00000:0:0:0:"
MB10 = 10 * 1024 * 1024


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(usage, "USAGE_STATS_FILE", str(tmp_path / "usage.json"))
    monkeypatch.setattr(usage, "_usage", None)
    monkeypatch.setattr(usage, "_vod_sessions", {})
    return tmp_path / "usage.json"


@pytest.fixture
def titles(monkeypatch):
    from e2proxy import iptv_vod
    monkeypatch.setattr(iptv_vod, "describe_item", lambda provider, kind, item, series="": {
        "id": item if kind == "movie" else "7", "name": "Film" if kind == "movie" else "Show",
        "episode": "" if kind == "movie" else f"E{item}"})


def play(start, end, item="1", kind="movie", client="10.0.0.1", size=MB10):
    """Deliver ``size`` bytes per started minute between start and end."""
    session = usage.begin_vod("p", kind, item, client_ip=client, user_agent="VLC", now=start)
    for now in range(start, end, 60):
        usage.progress_vod(session, size, now=now)
    usage.end_vod(session, now=end)


def test_old_totals_become_sat(store):
    store.write_text(json.dumps({"since": "2026-01-01T00:00:00", "channels": {
        SAT: {"name": "ORF 1", "sessions": 2, "seconds": 600, "bytes": 5, "last": None}},
        "totals": {"sessions": 2, "seconds": 600, "bytes": 5}}))
    usage.record_usage_session("iptv:p:1", "News", duration_sec=60)
    report = usage.build_usage_report()
    assert report["sat"]["seconds"] == 600 and report["iptv"]["seconds"] == 60
    assert report["totals"]["seconds"] == 660
    assert [(c["name"], c["share"]) for c in report["channels"]] == [("ORF 1", 100.0)]
    assert [(c["name"], c["share"]) for c in report["iptv"]["channels"]] == [("News", 100.0)]


def test_alternative_sources_count_as_one_favorite(store, monkeypatch):
    from e2proxy import favorites
    monkeypatch.setattr(favorites, "load_favorites", lambda: [{
        "ref": "iptv:a:1", "name": "News HD",
        "sources": ["iptv:a:1", "iptv:b:2"]}])
    usage.record_usage_session("iptv:a:1", "NEWS (a)", duration_sec=60)
    usage.record_usage_session("iptv:b:2", "NEWS (b)", duration_sec=30)
    channel, = usage.build_usage_report()["iptv"]["channels"]
    assert (channel["name"], channel["seconds"], channel["sessions"]) == ("News HD", 90, 2)


def test_range_requests_merge_into_one_session(store, titles):
    play(1000, 1040)
    assert usage.build_usage_report()["iptv"]["sessions"] == 0  # below one minute
    play(1100, 1160)   # 60 s gap is bridged
    play(1460, 1520)   # 300 s pause: same session, pause not counted
    movie, = usage.build_usage_report()["iptv"]["movies"]
    assert (movie["sessions"], movie["seconds"], movie["bytes"]) == (1, 220, 3 * MB10)
    play(3000, 3100)   # long pause: new session
    movie, = usage.build_usage_report()["iptv"]["movies"]
    assert (movie["sessions"], movie["seconds"]) == (2, 320)


@pytest.mark.parametrize("gap, seconds", [(120, 320), (121, 200)])
def test_gap_limit(store, titles, gap, seconds):
    play(1000, 1100)
    play(1100 + gap, 1200 + gap)
    assert usage.build_usage_report()["iptv"]["seconds"] == seconds


def test_paused_player_with_open_connection_is_capped(store, titles):
    session = usage.begin_vod("p", "movie", "1", now=1000)
    usage.progress_vod(session, MB10, now=1100)
    usage.progress_vod(session, MB10, now=1100 + 3 * 3600)  # write blocked for three hours
    usage.end_vod(session, now=1110 + 3 * 3600)
    assert usage.build_usage_report()["iptv"]["seconds"] == 100 + 120 + 10


def test_vod_is_written_by_the_flush_even_while_playing(store, titles):
    session = usage.begin_vod("p", "movie", "1", now=time.time() - 100)
    usage.progress_vod(session, MB10)
    assert not store.exists()
    usage.flush_usage_stats()
    assert json.loads(store.read_text())["kinds"]["movie"]["sessions"] == 1
    usage.end_vod(session)
    assert usage.build_usage_report()["iptv"]["sessions"] == 1


def test_reset_during_playback_starts_a_new_session(store, titles):
    now = time.time()
    session = usage.begin_vod("p", "movie", "1", now=now - 100)
    usage.progress_vod(session, MB10, now=now)
    usage.flush_usage_stats()
    usage.reset_usage_stats()
    usage.progress_vod(session, MB10, now=now + 90)
    usage.end_vod(session, now=now + 90)
    iptv = usage.build_usage_report()["iptv"]
    assert iptv["sessions"] == 1 and iptv["bytes"] == MB10 and 88 <= iptv["seconds"] <= 90


@pytest.mark.parametrize("kind, series, key", [
    ("movie", "", "p:1"), ("episode", "7", "p:7"), ("episode", "", "p:episode-1")])
def test_failed_title_lookup_keeps_watch_time(store, monkeypatch, kind, series, key):
    from e2proxy import iptv_vod

    def broken(*args):
        raise OSError("database is locked")
    monkeypatch.setattr(iptv_vod, "describe_item", broken)
    session = usage.begin_vod("p", kind, "1", series, now=1000)
    usage.progress_vod(session, MB10, now=1100)
    usage.end_vod(session, now=1100)
    bucket = usage.get_usage_snapshot()["movies" if kind == "movie" else "series"]
    assert bucket[key]["seconds"] == 100


def test_title_limit_drops_the_oldest(store, titles):
    for item in range(usage._USAGE_MAX_TITLES + 1):
        play(1_000_000 + item * 1000, 1_000_100 + item * 1000, item=str(item))
    movies = usage.get_usage_snapshot()["movies"]
    assert len(movies) <= 400 and "p:0" not in movies and f"p:{usage._USAGE_MAX_TITLES}" in movies


def test_live_minimum_and_name_merge(store):
    usage.record_usage_session("iptv:a:1", "News", duration_sec=4)
    assert usage.build_usage_report()["iptv"]["sessions"] == 0
    usage.record_usage_session("iptv:a:1", "News", duration_sec=5)
    usage.record_usage_session("iptv:b:9", "News", duration_sec=5)
    channel, = usage.build_usage_report()["iptv"]["channels"]
    assert channel["sessions"] == 2


def test_sat_total_survives_rollback_to_older_version(store, monkeypatch):
    usage.record_usage_session(SAT, "ORF 1", duration_sec=600)
    usage.record_usage_session("iptv:p:1", "News", duration_sec=60)
    data = json.loads(store.read_text())
    data["totals"]["seconds"] += 300  # v9.10 books SAT into the totals only
    data["totals"]["sessions"] += 1
    store.write_text(json.dumps(data))
    monkeypatch.setattr(usage, "_usage", None)
    report = usage.build_usage_report()
    assert (report["sat"]["sessions"], report["sat"]["seconds"]) == (2, 900)
    assert report["iptv"]["seconds"] == 60


@pytest.mark.parametrize("content", ['{"totals": ', "[]"])
def test_damaged_file_is_kept_aside(store, content):
    store.write_text(content)
    usage.record_usage_session(SAT, "ORF 1", duration_sec=60)
    kept, = store.parent.glob("usage.json.corrupt-*")
    assert kept.read_text() == content
    assert json.loads(store.read_text())["totals"]["seconds"] == 60


@pytest.mark.parametrize("settings, expected", [
    ({"enabled": False, "delivery": "redirect"}, False),
    ({"enabled": True, "delivery": "redirect"}, True),
    ({"enabled": True, "delivery": "proxy"}, False)])
def test_redirect_hint_follows_gateway_settings(store, monkeypatch, settings, expected):
    from e2proxy import xtream_config
    monkeypatch.setattr(xtream_config, "get_settings", lambda: settings)
    assert usage.build_usage_report()["iptv"]["gateway_redirect"] is expected


def test_parallel_requests_are_not_counted_twice(store, titles):
    first = usage.begin_vod("p", "movie", "1", now=1000)
    second = usage.begin_vod("p", "movie", "1", now=1010)
    usage.progress_vod(second, MB10, now=1050)
    usage.end_vod(first, now=1090)
    usage.end_vod(second, now=1100)
    assert usage.build_usage_report()["iptv"]["seconds"] == 100


def test_library_scan_does_not_count(store, titles):
    for item in range(50):
        play(1000 + item, 1003 + item, item=str(item), size=100_000)
        play(1100 + item, 1103 + item, item=str(item), size=100_000)  # second probe, gap bridged
    assert usage.build_usage_report()["totals"]["sessions"] == 0


def test_episodes_group_by_series_and_survive_restart(store, titles, monkeypatch):
    play(1000, 1300, "101", "episode")
    play(1300, 1600, "102", "episode")
    play(5000, 5200, "9", "movie")
    usage.flush_usage_stats()
    monkeypatch.setattr(usage, "_usage", None)
    iptv = usage.build_usage_report()["iptv"]
    series, = iptv["series"]
    assert (series["name"], series["seconds"], series["last_episode"]) == ("Show", 600, "E102")
    assert {d["kind"]: d["share"] for d in iptv["distribution"]} == {
        "live": 0.0, "movie": 25.0, "series": 75.0}


def test_vod_delivery_books_title_and_ignores_probes(server, provider, store, monkeypatch):  # noqa: F811
    from e2proxy import iptv, iptv_vod
    monkeypatch.setattr(usage, "_VOD_MIN_SESSION_SEC", 0)
    monkeypatch.setattr(usage, "_VOD_MIN_BYTES", 0)
    with iptv_vod._db() as db, db:
        db.execute("INSERT INTO episodes VALUES (?,?,?,?,?,?,?)",
                   (provider["id"], "7", "101", "Pilot", 1, 1, "mp4"))
        db.execute("INSERT INTO series_rules VALUES (?,?,?,?,?,?)",
                   (provider["id"], "7", "Demo Show", "all", "[]", "[]"))
    account = iptv.get_provider(provider["id"])
    iptv_vod._probe_one(account, "episode", "101", "mp4")
    assert usage.build_usage_report()["iptv"]["sessions"] == 0
    assert _preview(server, provider=provider["id"], kind="episode", id="101", ext="mp4")[1] == MEDIA[:4]
    deadline = time.time() + 5
    while not usage.build_usage_report()["iptv"]["sessions"] and time.time() < deadline:
        time.sleep(0.02)
    report = usage.build_usage_report()
    series, = report["iptv"]["series"]
    assert (series["name"], series["last_episode"], series["bytes"]) == ("Demo Show", "S01E01 – Pilot", 4)
    assert report["interfaces"][0]["name"] == "WebUI preview"
    assert account["password"] not in json.dumps(usage.get_usage_snapshot())


@pytest.mark.parametrize("path, relay, expected", [
    ("/stream?ref=x", "", ("IPTV (/stream)", "10.0.0.5", "")),
    ("/1:0:1:0", "", ("IPTV (OpenWebif)", "10.0.0.5", "")),
    ("/stream?ref=x", "wien", ("IPTV (/stream)", "192.168.88.20", "e2proxy (wien)")),
    ("/stream?ref=x&source_role=record", "", None),
    ("/stream?ref=x&preacquired=rx1", "", None),
])
def test_live_meter_labels_and_skips_recordings(monkeypatch, path, relay, expected):
    import types

    from e2proxy import http_proxy, peer_relay
    booked = []
    monkeypatch.setattr(http_proxy, "record_usage_session",
                        lambda ref, name, **kw: booked.append((kw["source"], kw["client_ip"], kw["device"])))
    headers = {"User-Agent": "VLC"}
    if relay:
        headers.update({peer_relay.RELAY_HEADER: relay, peer_relay.CLIENT_HEADER: "192.168.88.20"})
    handler = types.SimpleNamespace(path=path, headers=headers, client_address=("10.0.0.5", 1))
    meter = http_proxy._DeliveryMeter()
    meter.book(handler, "iptv:p:1", "News", None)
    assert booked == []  # nothing delivered
    meter.add(188)
    meter.book(handler, "iptv:p:1", "News", None)
    assert booked == ([expected] if expected else [])
