"""SAT ↔ IPTV channel media: shared logos (aliases, name matching) and EPG links."""
import json

import pytest

from conftest import http


@pytest.fixture
def logo_db(monkeypatch, tmp_path):
    from e2proxy import logos
    monkeypatch.setattr(logos, "LOGO_ALIASES_FILE", str(tmp_path / "logo_aliases.json"))
    monkeypatch.setattr(logos, "CHANNEL_LOGOS", {"Das Erste HD": "https://img.example/ard.png",
                                                 "ORF 1 HD": "https://img.example/orf1.png"})
    monkeypatch.setattr(logos, "load_custom_logos", lambda: {})
    logos.invalidate_logo_index()
    yield logos
    logos.invalidate_logo_index()


def test_logo_key_ignores_provider_prefix_quality_and_superscripts():
    from e2proxy.logos import logo_key
    assert logo_key("PRIME: DAS ERSTE ᴿᴬᵂ") == logo_key("Das Erste HD") == "daserste"
    assert logo_key("ORF1 FHD") != logo_key("ORF 2 HD")
    assert logo_key("HD") == ""


def test_logo_resolution_prefers_alias_then_own_logo_then_name_match(logo_db):
    assert logo_db.resolve_logo_name("PRIME: DAS ERSTE ᴿᴬᵂ") == "Das Erste HD"
    assert logo_db.logo_origin("PRIME: DAS ERSTE ᴿᴬᵂ") == "match"
    assert logo_db.logo_origin("Unknown") == "none"
    logo_db.set_logo_alias("Unknown", "ORF 1 HD")
    assert logo_db.resolve_logo_name("Unknown") == "ORF 1 HD"
    assert logo_db.logo_origin("Unknown") == "alias"
    assert logo_db.get_channel_logo("Unknown") == "https://img.example/orf1.png"
    with pytest.raises(ValueError):
        logo_db.set_logo_alias("Unknown", "Not a logo")
    logo_db.set_logo_alias("Unknown", "")
    assert logo_db.logo_origin("Unknown") == "none"
    assert json.loads(open(logo_db.LOGO_ALIASES_FILE).read()) == {}


def test_favorite_logo_falls_back_to_display_name(logo_db, monkeypatch):
    from e2proxy import channel_media
    monkeypatch.setattr(channel_media, "_iptv_item", lambda ref: {"name": "XYZ 123"})
    url = channel_media.favorite_logo_url({"ref": "iptv:p:1", "name": "Das Erste"}, {})
    assert url.endswith("Das_Erste_HD.png") or "ard.png" in url


def _sat(ref):
    return [{"begin_timestamp": 4_000_000_000, "duration_sec": 60, "title": "SAT " + ref}]


def test_epg_link_priority_provider_then_linked_sat(monkeypatch):
    from e2proxy import epg
    favorites = [{"ref": "iptv:p:1", "name": "A", "epg_ref": "1:0:1:A:"},
                 {"ref": "iptv:p:2", "name": "B", "epg_ref": "1:0:1:B:"},
                 {"ref": "iptv:p:3", "name": "C", "epg_ref": "1:0:1:MISSING:"}]
    monkeypatch.setattr(epg, "load_favorites", lambda: favorites)
    events = {"1:0:1:A:": _sat("A"), "1:0:1:B:": _sat("B")}
    linked = epg.apply_epg_links(events, covered={"iptv:p:2"})
    assert linked["iptv:p:1"] == events["1:0:1:A:"]
    assert "iptv:p:2" not in linked  # provider EPG wins
    assert "iptv:p:3" not in linked
    assert "iptv:p:1" not in events  # input left untouched


def test_merged_xmltv_uses_linked_sat_guide_for_iptv_favorite(monkeypatch):
    from e2proxy import epg
    channels = [{"name": "Das Erste HD", "ref": "1:0:1:A:", "source": "sat"},
                {"name": "DAS ERSTE", "ref": "iptv:p:1", "source": "iptv", "provider_id": "p"}]
    monkeypatch.setattr(epg, "load_favorites", lambda: [
        {"ref": "1:0:1:A:", "name": "Das Erste HD"},
        {"ref": "iptv:p:1", "name": "DAS ERSTE", "epg_ref": "1:0:1:A:"}])
    monkeypatch.setattr(epg, "get_logo_for_xmltv", lambda name: "")
    xml = epg.build_merged_xmltv(channels, {"1:0:1:A:": _sat("A")}, {}, {}, fetch_tmdb=False)
    assert xml.count(">SAT A<") == 2
    assert 'channel="iptv_p_1"' in xml


def test_favorite_migration_drops_invalid_epg_ref():
    from e2proxy import favorites
    raw = [{"ref": "iptv:p:1", "name": "A", "epg_ref": 5},
           {"ref": "iptv:p:2", "name": "B", "epg_ref": "1_0_1_A"}]
    favorites._migrate_favorites(raw)
    assert "epg_ref" not in raw[0]
    assert raw[1]["epg_ref"] == favorites.normalize_ref("1_0_1_A")


def test_channel_media_api_validates_links(server, logo_db):
    status, body = http(server + "/api/channel-media")
    assert status == 200 and json.loads(body)["ok"]
    status, body = http(server + "/api/channel-media/logos")
    assert {item["name"] for item in json.loads(body)["logos"]} >= {"Das Erste HD"}
    assert http(server + "/api/channel-media/logo-alias", "POST",
                {"name": "X", "target": "nope"})[0] == 400
    assert http(server + "/api/channel-media/epg-link", "POST",
                {"ref": "iptv:none:1", "epg_ref": ""})[0] == 404
    assert http(server + "/api/channel-media/epg-link", "POST",
                {"ref": "iptv:none:1", "epg_ref": "iptv:p:2"})[0] == 400
    status, body = http(server + "/api/channel-media/epg-candidates?q=&for=Das%20Erste")
    assert status == 200 and isinstance(json.loads(body)["channels"], list)


def test_provider_epg_name_match_skips_shared_placeholder_ids(monkeypatch, tmp_path):
    import io
    from e2proxy import iptv, iptv_catalog

    class Response(io.BytesIO):
        headers = {}

    placeholders = b"".join(b'<channel id="TS"><display-name>Dummy %d</display-name></channel>' % i
                            for i in range(iptv_catalog.EPG_SHARED_ID_NAMES))
    payload = (b'<tv>'
               b'<channel id="TS"><display-name>UK: CNN 4K</display-name></channel>' + placeholders +
               b'<channel id="ard.de"><display-name>DE: DAS ERSTE HD</display-name></channel>'
               b'<channel id="ard.de"><display-name>DAS ERSTE LOWBIT</display-name></channel>'
               b'<channel id="cnn.us"><display-name>US: CNN HD</display-name></channel>'
               b'<programme channel="TS" stop="20991231000000 +0000"><title>TimeShift</title></programme>'
               b'<programme channel="cnn.us" stop="20991231000000 +0000"><title>News</title></programme>'
               b'<programme channel="ard.de" stop="20991231000000 +0000"><title>Tagesschau</title></programme>'
               b'</tv>')
    monkeypatch.setattr(iptv, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(iptv_catalog, "_same_account", lambda provider: True)
    monkeypatch.setattr(iptv_catalog.urllib.request, "build_opener",
                        lambda *a: type("O", (), {"open": lambda self, r, timeout: Response(payload)})())
    provider = {"id": "p", "url": "https://example.invalid", "username": "u", "password": "p"}
    assert iptv_catalog._fetch_epg(provider, (set(), {"cnn", "daserste"}))[1] == 2
    meta = iptv_catalog.load_epg_meta("p")
    assert meta["keys"] == {"cnn": "cnn.us", "daserste": "ard.de"}
    assert meta["programme_ids"] == ["ard.de", "cnn.us"]


def _programme(channel, start, title):
    return (f'<programme start="{start} +0000" stop="20991231000000 +0000" channel="{channel}">'
            f'<title>{title}</title></programme>')


def test_provider_epg_drops_shifted_duplicate_programmes(monkeypatch, tmp_path):
    from e2proxy import epg, iptv_catalog
    path = tmp_path / "p.xml"
    path.write_text("<tv>" + _programme("Kabel1.de", "20261215054413", "Magnum")
                    + _programme("Kabel1.de", "20261215063700", "MacGyver")
                    + _programme("Kabel1.de", "20261215054416", "Magnum")
                    + _programme("Kabel1.de", "20261215063702", "MacGyver")
                    + _programme("Kabel1.de", "20261216054413", "Magnum") + "</tv>")
    monkeypatch.setattr(iptv_catalog, "epg_path", lambda provider_id: str(path))
    lines = []
    epg._append_provider_epg(lines, {"p": {"Kabel1.de": ["iptv:p:1", "iptv:p:2"]}})
    assert sum("Magnum" in line for line in lines) == 4  # next day's rerun stays, per target
    assert sum("MacGyver" in line for line in lines) == 2


def test_guide_filter_dedupes_and_uses_linked_sat_guide_for_new_favorite():
    from e2proxy import epg
    xml = ("<tv>" + _programme("iptv_p_1", "20261215054413", "Magnum")
           + _programme("iptv_p_1", "20261215054414", "Magnum")
           + _programme("1_0_19_A", "20261215060000", "SAT A")
           + _programme("1_0_19_B", "20261215060000", "SAT B")
           + _programme("other", "20261215060000", "Other") + "</tv>")
    links = {"iptv_p_1": "1_0_19_B", "iptv_p_2": "1_0_19_A"}
    filtered = epg.filter_epg_xml(xml, {"iptv_p_1", "iptv_p_2"}, links)
    assert filtered.count("Magnum") == 1  # own programmes win and are not doubled
    assert "SAT B" not in filtered and "Other" not in filtered
    assert 'channel="iptv_p_2"' in filtered and filtered.count("SAT A") == 1


def test_explicit_guide_overrides_playback_sources(monkeypatch, tmp_path):
    import hashlib
    from e2proxy import epg, online_epg
    monkeypatch.setattr(online_epg, "DATA_DIR", str(tmp_path))
    online_epg.save_feeds([{"id": "f", "name": "Feed", "url": "https://example.test/guide"}])
    online_epg._atomic_json(online_epg._cache_path("f"), {
        "updated": 4000000000, "url_hash": hashlib.sha256(b"https://example.test/guide").hexdigest(),
        "channels": [], "programmes": {
            "online": ['<programme channel="online"><title>Online chosen</title></programme>']}})
    favorites = [
        {"ref": "iptv:p:1", "name": "A", "epg_selection": {"mode": "sat", "ref": "1:0:1:A:"}},
        {"ref": "iptv:p:2", "name": "B", "epg_selection": {"mode": "online", "feed_id": "f", "channel_id": "online"}},
    ]
    monkeypatch.setattr(epg, "load_favorites", lambda: favorites)
    monkeypatch.setattr(epg, "get_logo_for_xmltv", lambda name: "")
    channels = [{"ref": f["ref"], "name": f["name"], "source": "iptv", "provider_id": "p", "epg_id": "prov"}
                for f in favorites]
    xml = epg.build_merged_xmltv(channels, {"1:0:1:A:": _sat("A"), "iptv:p:1": _sat("WRONG"),
                                              "iptv:p:2": _sat("WRONG")}, {}, {}, False)
    assert 'channel="iptv_p_1"' in xml and ">SAT A<" in xml
    assert 'channel="iptv_p_2"' in xml and "Online chosen" in xml
    assert "WRONG" not in xml


def test_explicit_logo_name_overrides_channel_name(logo_db, monkeypatch):
    from e2proxy import channel_media
    monkeypatch.setattr(channel_media, "_iptv_item", lambda ref: {"name": "Das Erste HD"})
    favorite = {"ref": "iptv:p:1", "name": "A", "logo_name": "ORF 1 HD"}
    assert "ORF_1_HD" in channel_media.favorite_logo_url(favorite, {}) or "orf1.png" in channel_media.favorite_logo_url(favorite, {})


def test_filtered_guide_never_uses_legacy_link_for_explicit_online(monkeypatch):
    from e2proxy import epg
    monkeypatch.setattr(epg, "load_favorites", lambda: [{"ref": "iptv:p:1", "name": "A",
        "epg_ref": "1:0:1:A:", "epg_selection": {"mode": "online", "feed_id": "f", "channel_id": "x"}}])
    xml = "<tv>" + _programme("1_0_1_A", "20261215060000", "Unselected") + "</tv>"
    result = epg.filter_epg_xml(xml, {"iptv_p_1"}, {"iptv_p_1": "1_0_1_A"})
    assert "Unselected" not in result


def test_overview_explicit_sat_reports_stale_cache(monkeypatch, tmp_path):
    from e2proxy import channel_media, epg
    monkeypatch.setattr(epg, "SAT_EVENTS_FILE", str(tmp_path / "sat.json"))
    monkeypatch.setattr(epg, "_sat_stale_refs", set())
    monkeypatch.setattr(epg, "_sat_events", {})
    epg.store_sat_events({"1:0:1:A:": _sat("A")})
    epg._set_sat_stale({"1:0:1:A:"}, {"1:0:1:A:"})
    status = channel_media._selected_epg_status({"mode": "sat", "ref": "1:0:1:A:"}, {})
    assert status == "stale"
    monkeypatch.setattr(epg, "_sat_stale_refs", None)
    assert epg.sat_events_stale("1:0:1:A:")


def test_missing_feed_is_distinct_and_never_uses_old_target_guide(monkeypatch, tmp_path):
    from e2proxy import channel_media, epg, online_epg
    monkeypatch.setattr(online_epg, "DATA_DIR", str(tmp_path))
    favorite = {"ref": "iptv:p:1", "name": "A", "epg_selection": {
        "mode": "online", "feed_id": "absent", "channel_id": "news"}}
    monkeypatch.setattr(channel_media, "load_favorites", lambda: [favorite])
    monkeypatch.setattr(channel_media, "_iptv_item", lambda ref: {})
    monkeypatch.setattr(epg, "load_favorites", lambda: [favorite])
    row = channel_media.overview()[0]
    assert row["epg_status"] == "missing_feed" and not row["has_epg"]
    xml = '<tv><channel id="iptv_p_1"><display-name>A</display-name></channel>' + _programme(
        "iptv_p_1", "20261215060000", "Old provider") + '</tv>'
    assert "Old provider" not in epg.filter_epg_xml(xml, {"iptv_p_1"})


def test_filter_materializes_explicit_sat_without_old_target(monkeypatch, tmp_path):
    from e2proxy import epg
    monkeypatch.setattr(epg, "SAT_EVENTS_FILE", str(tmp_path / "sat.json"))
    monkeypatch.setattr(epg, "_sat_events", {})
    epg.store_sat_events({"1:0:1:A:": _sat("A")})
    monkeypatch.setattr(epg, "load_favorites", lambda: [{"ref": "iptv:p:1", "name": "A",
        "epg_selection": {"mode": "sat", "ref": "1:0:1:A:"}}])
    xml = "<tv>" + _programme("iptv_p_1", "20261215060000", "Old provider") + "</tv>"
    result = epg.filter_epg_xml(xml, {"iptv_p_1"})
    assert "Old provider" not in result and ">SAT A<" in result
    assert '<channel id="iptv_p_1">' in result


def test_cache_patch_changes_guide_without_fetch(monkeypatch, tmp_path):
    from e2proxy import epg, online_epg
    import hashlib
    monkeypatch.setattr(online_epg, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(epg, "EPG_CACHE_FILE", str(tmp_path / "guide.xml"))
    online_epg.save_feeds([{"id": "f", "name": "Feed", "url": "https://example.test/guide"}])
    online_epg._atomic_json(online_epg._cache_path("f"), {
        "updated": 4000000000, "url_hash": hashlib.sha256(b"https://example.test/guide").hexdigest(),
        "channels": [], "programmes": {"x": ['<programme channel="x"><title>New online</title></programme>']}})
    favorite = {"ref": "iptv:p:1", "name": "A", "epg_selection": {
        "mode": "online", "feed_id": "f", "channel_id": "x"}}
    monkeypatch.setattr(epg, "load_favorites", lambda: [favorite])
    original = '<tv><channel id="iptv_p_1"><display-name>A</display-name></channel>' + _programme(
        "iptv_p_1", "20261215060000", "Old provider") + '</tv>'
    monkeypatch.setitem(epg.epg_cache, "xml", original)
    assert epg.apply_explicit_selections_to_cache()
    assert "New online" in epg.epg_cache["xml"] and "Old provider" not in epg.epg_cache["xml"]
    assert "New online" in (tmp_path / "guide.xml").read_text()


def test_filter_materializes_explicit_iptv_selection(monkeypatch, tmp_path):
    from e2proxy import epg, iptv_catalog
    favorite = {"ref": "1:0:1:A:", "name": "A", "epg_selection": {
        "mode": "iptv", "ref": "iptv:p:2"}}
    monkeypatch.setattr(epg, "load_favorites", lambda: [favorite])
    monkeypatch.setattr(iptv_catalog, "get_live_item", lambda provider, item: {"epg_id": "selected"})
    monkeypatch.setattr(iptv_catalog, "load_epg_meta", lambda provider: {})
    provider = tmp_path / "provider.xml"
    provider.write_text("<tv>" + _programme("selected", "20261215060000", "Selected IPTV") + "</tv>")
    monkeypatch.setattr(iptv_catalog, "epg_path", lambda provider_id: str(provider))
    xml = "<tv>" + _programme("1_0_1_A_", "20261215060000", "Old SAT") + "</tv>"
    filtered = epg.filter_epg_xml(xml, {"1_0_1_A_"})
    assert "Selected IPTV" in filtered and "Old SAT" not in filtered


def test_selection_cache_scheduler_coalesces_and_retries(monkeypatch):
    import threading
    import time
    from e2proxy import epg
    started, release, completed = threading.Event(), threading.Event(), threading.Event()
    calls = []

    def apply():
        calls.append(len(calls))
        if len(calls) == 1:
            started.set()
            assert release.wait(5)
            return False
        if len(calls) >= 3:
            completed.set()
        return True

    monkeypatch.setattr(epg, "apply_explicit_selections_to_cache", apply)
    monkeypatch.setitem(epg.epg_cache, "xml", "<tv/>")
    monkeypatch.setattr(epg, "_selection_update_running", False)
    monkeypatch.setattr(epg, "_selection_update_pending", False)
    epg.schedule_explicit_selections_update()
    assert started.wait(5)
    epg.schedule_explicit_selections_update()
    epg.schedule_explicit_selections_update()
    release.set()
    assert completed.wait(5)
    deadline = time.monotonic() + 5
    while epg._selection_update_running and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not epg._selection_update_running and len(calls) == 3


def test_selection_scheduler_recovers_from_thread_start_failure(monkeypatch):
    from e2proxy import epg
    monkeypatch.setattr(epg, "_selection_update_running", False)
    monkeypatch.setattr(epg, "_selection_update_pending", False)

    class BrokenThread:
        def __init__(self, **kwargs):
            pass

        def start(self):
            raise RuntimeError("no threads")

    monkeypatch.setattr(epg.threading, "Thread", BrokenThread)
    epg.schedule_explicit_selections_update()
    assert not epg._selection_update_running
    assert epg._selection_update_pending
