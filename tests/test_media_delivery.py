from e2proxy import favorites, iptv_catalog


def test_provider_wanted_epg_honors_explicit_iptv_reference(monkeypatch):
    monkeypatch.setattr(favorites, "load_favorites", lambda: [
        {"ref": "iptv:a:1", "sources": ["iptv:a:2"], "name": "ARD",
         "epg_selection": {"mode": "iptv", "ref": "iptv:a:3"}}])
    calls = []

    def item(provider, ident):
        calls.append((provider, ident))
        return {"name": "ARD", "epg_id": "selected-guide"}

    monkeypatch.setattr(iptv_catalog, "get_live_item", item)
    assert iptv_catalog.wanted_epg("a") == ({"selected-guide"}, set())
    assert calls == [("a", "3")]


def test_provider_wanted_epg_skips_manual_sat_and_online(monkeypatch):
    monkeypatch.setattr(favorites, "load_favorites", lambda: [
        {"ref": "iptv:a:1", "epg_selection": {"mode": "sat", "ref": "1:0:1:1:"}},
        {"ref": "iptv:a:2", "epg_selection": {"mode": "online", "feed_id": "feed",
                                           "channel_id": "ard"}}])
    monkeypatch.setattr(iptv_catalog, "get_live_item", lambda *args: (_ for _ in ()).throw(
        AssertionError("Manual SAT/online selections must not download provider EPG")))
    assert iptv_catalog.wanted_epg("a") == (set(), set())


def test_xtream_identity_does_not_follow_selected_source(monkeypatch):
    from e2proxy import channel_media, xtream_gateway

    favorite = {"channel_id": "ard", "ref": "iptv:a:1", "name": "ARD",
                "sources": ["iptv:a:2"], "folders": ["tv"],
                "export_source_refs": {"tv": "iptv:a:1"}}
    monkeypatch.setattr(xtream_gateway, "get_channel_folders",
                        lambda: [{"id": "tv", "name": "TV", "jellyfin": True}])
    monkeypatch.setattr(xtream_gateway, "get_favorites", lambda: [favorite])
    monkeypatch.setattr(xtream_gateway, "exports_favorite", lambda *args: True)
    monkeypatch.setattr(channel_media, "sat_channel_names", lambda: {})
    monkeypatch.setattr(channel_media, "favorite_logo_url", lambda *args: "")
    monkeypatch.setattr(iptv_catalog, "get_live_item",
                        lambda *args: {"name": "ARD", "extension": "ts"})
    first = xtream_gateway._live_snapshot({"id": "a"})[1][0]
    favorite["folder_sources"] = {"tv": "iptv:a:2"}
    changed = xtream_gateway._live_snapshot({"id": "a"})[1][0]
    assert changed["_ref"] == "iptv:a:2"
    assert changed["stream_id"] == first["stream_id"]


def test_xtream_routed_url_addresses_logical_channel(monkeypatch):
    from e2proxy import source_policy, xtream_gateway

    monkeypatch.setattr(source_policy, "configured", lambda: True)
    stream = {"name": "ARD", "_ref": "iptv:a:2",
              "_favorite": {"channel_id": "ard", "ref": "iptv:a:1"}}
    assert xtream_gateway._live_url(stream, None, True) == (
        "/stream?channel=ard&profile=jellyfin&name=ARD")
