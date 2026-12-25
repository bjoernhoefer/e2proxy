import copy
import json

import pytest

from e2proxy import (
    backup, config, extensions, favorites, iptv, jellyfin_sync, node, source_policy, unified_channels, xtream_config,
)


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    monkeypatch.setattr(favorites, "FAVORITES_FILE", str(tmp_path / "favorites.json"))
    monkeypatch.setattr(favorites, "_notify_jellyfin", lambda: None)
    monkeypatch.setattr(source_policy, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(config, "_config", {"device_profiles": {"web": {"label": "Web"}},
                                           "receivers": [{"id": "rx", "name": "Box", "ip": "secret"}]})
    def update_config(cfg):
        monkeypatch.setattr(config, "_config", copy.deepcopy(cfg))
        return True

    monkeypatch.setattr(favorites, "update_config", update_config)
    monkeypatch.setattr(config, "update_config", update_config)
    monkeypatch.setattr(jellyfin_sync, "notify", lambda: None)
    monkeypatch.setattr(xtream_config, "get_settings", lambda: {"provider_id": "a"})
    monkeypatch.setattr(iptv, "get_providers", lambda: [{"id": "a", "name": "A", "password": "secret"}])
    monkeypatch.setattr(unified_channels, "schedule_epg_refresh", lambda: None)
    monkeypatch.setattr(node, "settings", lambda: {"id": "local", "site": "here", "sites": {},
                                                    "peers": [], "local_profiles": [], "token": "secret"})


def req(data=None, **query):
    return extensions.Request("GET", "", query, data or {}, "127.0.0.1")


def create(ref, name="Channel", **kwargs):
    return unified_channels.channel_api(req({"channel": {"ref": ref, "name": name, **kwargs}}))


def test_migration_export_id_and_updates_preserve_identity(catalog):
    favorites.save_favorites([{"ref": "iptv:b:1", "name": "Old", "sources": ["iptv:a:2", "1:0:1:A"],
                               "folders": ["favorites"], "folder_sources": {}}])
    old = favorites.get_favorites()[0]
    assert old["export_source_refs"] == {"favorites": "iptv:a:2"}
    ident = old["channel_id"]
    old["sources"] = ["1:0:1:A"]
    old["source_bindings"] = [{"ref": "1:0:1:A", "node_id": "", "receiver": ""}]
    result = unified_channels.channel_api(req({"channel": old}))
    assert result["ok"] and result["channel"]["channel_id"] == ident
    assert result["channel"]["export_source_refs"]["favorites"] == "iptv:a:2"
    assert unified_channels.find_channel("iptv:b:1")["channel_id"] == ident


def test_merge_requires_confirmation_and_preserves_aliases_and_sources(catalog):
    a = create("1:0:1:A", jellyfin=True)["channel"]
    b = create("iptv:a:2", jellyfin=False)["channel"]
    payload = {"target_id": a["channel_id"], "source_ids": [b["channel_id"]]}
    response, status = unified_channels.merge_api(req(payload))
    assert status == 409 and response["conflicts"][0]["fields"] == ["jellyfin"]
    result = unified_channels.merge_api(req({**payload, "confirm_conflicts": True}))
    assert result["ok"] and result["channel"]["jellyfin"] is True
    assert unified_channels.find_channel("iptv:a:2")["channel_id"] == a["channel_id"]
    assert len(source_policy.bindings(result["channel"])) == 2
    assert len(favorites.get_favorites()) == 1


def test_pagination_validation_and_safe_rules_data(catalog):
    create("1:0:1:A")
    create("iptv:a:1", "Other")
    page = unified_channels.channels_api(req(limit="1", offset="0"))
    assert page["total"] == 2 and page["more"] and len(page["channels"]) == 1
    assert unified_channels.channels_api(req(limit="101"))[1] == 400
    assert unified_channels.channels_api(req(q="Other"))["total"] == 1
    assert unified_channels.channel_api(req({"channel": {"ref": "iptv:a:3", "name": "N",
                                                          "epg_selection": {"mode": "bad"}}}))[1] == 400
    rules = unified_channels.rules_api(req())
    assert rules["profiles"] == [{"id": "web", "name": "Web"}]
    assert "secret" not in json.dumps(rules)


def test_sync_legacy_peer_preserves_new_fields(catalog):
    from e2proxy import sync_domains
    favorite = create("1:0:1:A", logo_name="ard.png",
                      epg_selection={"mode": "online", "feed_id": "feed", "channel_id": "abc"})["channel"]
    old_peer = {"ref": favorite["ref"], "name": "Renamed", "folders": ["favorites"]}
    assert sync_domains.favorites_apply({"fav/" + favorite["ref"]: old_peer}) == []
    result = favorites.get_favorites()[0]
    assert result["channel_id"] == favorite["channel_id"]
    assert result["logo_name"] == "ard.png"
    assert result["epg_selection"]["channel_id"] == "abc"
    assert result["export_source_refs"] == favorite["export_source_refs"]


def test_sync_allows_added_aliases_but_not_removed_or_bad(catalog):
    from e2proxy import sync_domains
    fav = create("1:0:1:A")["channel"]
    changed = {**fav, "legacy_refs": ["1:0:1:B"]}
    assert sync_domains.favorites_apply({"fav/" + fav["ref"]: changed}) == []
    assert unified_channels.find_channel("1:0:1:B")["channel_id"] == fav["channel_id"]
    assert sync_domains.favorites_apply({"fav/" + fav["ref"]: {**changed, "legacy_refs": []}}) == [
        "fav/" + fav["ref"]]
    assert sync_domains.favorites_apply({"fav/" + fav["ref"]: {**changed, "legacy_refs": ["bad"]}}) == [
        "fav/" + fav["ref"]]


def test_corrupt_favorites_quarantined_and_not_silently_overwritten(catalog, tmp_path):
    (tmp_path / "favorites.json").write_text("{invalid")
    response, status = unified_channels.channel_api(req({"channel": {"ref": "1:0:1:A", "name": "A"}}))
    assert status == 400 and not response["ok"]
    assert (tmp_path / "favorites.json").read_text() == "{invalid"
    assert not list(tmp_path.glob("favorites.json.corrupt-*"))
    assert favorites.load_favorites() == []
    assert list(tmp_path.glob("favorites.json.corrupt-*"))
    assert unified_channels.channel_api(req({"channel": {"ref": "1:0:1:A", "name": "A"}}))[1] == 400
    assert not (tmp_path / "favorites.json").exists()


def test_routing_and_online_epg_backed_up():
    assert "routing.json" in backup.FILES
    assert "online_epg.json" in backup.FILES
    assert "online_epg_cache" not in backup.DIRS


def test_missing_local_feed_is_visible_without_changing_selection(catalog, monkeypatch):
    from e2proxy import online_epg

    monkeypatch.setattr(online_epg, "feeds", lambda: [])
    selection = {"mode": "online", "feed_id": "remote", "channel_id": "id"}
    favorite = create("1:0:1:A", epg_selection=selection)["channel"]
    row = unified_channels.channels_api(req())["channels"][0]
    assert row["epg_status"] == "missing_feed" and row["epg_error"]
    assert row["epg_selection"] == favorite["epg_selection"]
    assert unified_channels.channel_api(req({"channel": row}))["ok"]
    stored = favorites.get_favorites()[0]
    assert "epg_status" not in stored and stored["epg_selection"] == favorite["epg_selection"]


def test_metadata_edits_and_sync_schedule_offline_cache_rebuild_outside_lock(catalog, monkeypatch):
    from e2proxy import sync_domains

    calls = []
    monkeypatch.setattr(unified_channels, "schedule_epg_refresh",
                        lambda: calls.append(favorites.favorites_lock.locked()))
    favorite = create("1:0:1:A")["channel"]
    assert not calls
    selection = {"mode": "online", "feed_id": "remote", "channel_id": "channel"}
    updated = unified_channels.channel_api(req({"channel": {**favorite, "epg_selection": selection}}))
    assert updated["ok"] and calls == [False]
    changed = {**updated["channel"], "epg_selection": {"mode": "sat", "ref": "1:0:1:A"}}
    assert sync_domains.favorites_apply({"fav/1:0:1:A": changed}) == []
    assert calls == [False, False]


def _legacy_bouquet_setup():
    cfg = config.get_config()
    cfg["channel_folders"] = [
        {"id": "favorites", "name": "Favoriten", "position": 0, "jellyfin": True,
         "plex": True, "enigma": True, "jellyfin_scope": "selected"},
        {"id": "legacy", "name": "Legacy", "position": 1, "jellyfin": True,
         "plex": True, "enigma": True, "jellyfin_scope": "all"},
        {"id": "other", "name": "Other", "position": 2, "jellyfin": True,
         "plex": True, "enigma": True, "jellyfin_scope": "selected"},
    ]
    assert config.update_config(cfg)


def test_legacy_all_scope_edit_preserves_other_members(catalog):
    _legacy_bouquet_setup()
    original = [{"ref": "1:0:1:A", "name": "A", "folders": ["legacy"], "jellyfin": False,
                 "plex": False, "sources": ["iptv:a:1"]},
                {"ref": "1:0:1:B", "name": "B", "folders": ["legacy"], "jellyfin": False,
                 "enigma": False, "sources": ["iptv:a:2"]}]
    assert favorites.save_favorites(original)
    old = favorites.get_favorites()
    response = unified_channels.channel_api(req({"channel": old[0], "jellyfin_edit": True}))
    assert response["ok"]
    result = favorites.get_favorites()
    folders = {f["id"]: f for f in favorites.channel_folder_definitions()}
    assert folders["legacy"]["jellyfin_scope"] == "selected"
    assert not favorites.exports_favorite(result[0], folders["legacy"], "jellyfin")
    assert favorites.exports_favorite(result[1], folders["legacy"], "jellyfin")
    assert result[1]["sources"] == ["iptv:a:2"] and result[1]["enigma"] is False
    assert result[0]["sources"] == ["iptv:a:1"] and result[0]["plex"] is False


def test_legacy_all_scope_conflict_does_not_change_other_selected_bouquet(catalog, tmp_path):
    _legacy_bouquet_setup()
    assert favorites.save_favorites([
        {"ref": "1:0:1:A", "name": "A", "folders": ["legacy"], "jellyfin": False},
        {"ref": "1:0:1:B", "name": "B", "folders": ["legacy", "other"], "jellyfin": False},
    ])
    target, other = favorites.get_favorites()
    before = json.loads((tmp_path / "favorites.json").read_text())
    response, status = unified_channels.channel_api(req({"channel": target, "jellyfin_edit": True}))
    assert status == 409 and response["conflicts"] == [
        {"channel_id": other["channel_id"], "folder_id": "other"}]
    assert json.loads((tmp_path / "favorites.json").read_text()) == before
    assert next(f for f in favorites.channel_folder_definitions() if f["id"] == "legacy")[
        "jellyfin_scope"] == "all"


def test_legacy_all_scope_rejects_target_change_in_other_selected_bouquet(catalog):
    _legacy_bouquet_setup()
    assert favorites.save_favorites([
        {"ref": "1:0:1:A", "name": "A", "folders": ["legacy", "other"], "jellyfin": True},
    ])
    target = favorites.get_favorites()[0]
    response, status = unified_channels.channel_api(req(
        {"channel": {**target, "jellyfin": False}, "jellyfin_edit": True}))
    assert status == 409 and response["conflicts"] == [
        {"channel_id": target["channel_id"], "folder_id": "other"}]


def test_metadata_only_edit_does_not_convert_legacy_all_scope(catalog):
    _legacy_bouquet_setup()
    assert favorites.save_favorites([
        {"ref": "1:0:1:A", "name": "A", "folders": ["legacy"], "jellyfin": False},
    ])
    target = favorites.get_favorites()[0]
    assert unified_channels.channel_api(req({"channel": {**target, "name": "New"}}))["ok"]
    assert next(f for f in favorites.channel_folder_definitions() if f["id"] == "legacy")[
        "jellyfin_scope"] == "all"


def test_legacy_all_scope_conversion_restores_favorites_if_config_write_fails(catalog, monkeypatch, tmp_path):
    _legacy_bouquet_setup()
    assert favorites.save_favorites([
        {"ref": "1:0:1:A", "name": "A", "folders": ["legacy"], "jellyfin": False},
        {"ref": "1:0:1:B", "name": "B", "folders": ["legacy"], "jellyfin": False},
    ])
    target = favorites.get_favorites()[0]
    before = json.loads((tmp_path / "favorites.json").read_text())
    monkeypatch.setattr(config, "update_config", lambda cfg: False)
    response, status = unified_channels.channel_api(req({"channel": target, "jellyfin_edit": True}))
    assert status == 500 and "restored" in response["error"]
    assert json.loads((tmp_path / "favorites.json").read_text()) == before


