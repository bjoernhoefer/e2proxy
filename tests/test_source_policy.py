import json

import pytest

from e2proxy import config, iptv, node, source_policy, sync_domains


@pytest.fixture
def routing(tmp_path, monkeypatch):
    monkeypatch.setattr(source_policy, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(config, "_config", {"device_profiles": {"jellyfin": {}, "web": {}}})
    settings = {"id": "local", "site": "vienna", "sites": {"vienna": ["10.0.0.0/8"],
                 "island": ["10.1.0.0/16"]},
                "peers": [{"id": "remote", "site": "island"}], "local_profiles": []}
    monkeypatch.setattr(node, "settings", lambda: settings)
    monkeypatch.setattr(iptv, "get_providers", lambda: [
        {"id": "a", "name": "A", "stream": False}, {"id": "b", "name": "B", "stream": True}])
    return settings


def test_legacy_order_and_local_binding(routing):
    favorite = {"ref": "1:0:1:A", "sources": ["iptv:a:1", "iptv:b:2"]}
    plan = source_policy.resolve(favorite, "web", "")
    assert [c["ref"] for c in plan["candidates"]] == ["iptv:b:2", "iptv:a:1", "1:0:1:A"]
    assert plan["candidates"][-1]["node_id"] == ""
    assert not source_policy.configured()


def test_profile_hard_filter_site_order_and_longest_cidr(routing):
    source_policy.save({"policies": [
        {"id": "only-iptv", "name": "IPTV", "allowed_types": ["iptv"],
         "order": [{"type": "iptv"}]},
        {"id": "site", "name": "Site", "allowed_types": ["sat", "iptv"],
         "order": [{"type": "sat", "node_id": "remote"}, {"type": "iptv", "provider_id": "a"},
                   {"type": "iptv", "provider_id": "b"}]}],
        "profile_policies": {"jellyfin": "only-iptv"}, "site_policies": {"island": "site"}})
    favorite = {"ref": "1:0:1:A", "source_bindings": [
        {"source_id": "sat", "ref": "1:0:1:A", "node_id": "remote", "receiver": "rx"},
        {"source_id": "b", "ref": "iptv:b:2", "node_id": "", "receiver": ""},
        {"source_id": "a", "ref": "iptv:a:1", "node_id": "", "receiver": ""}]}
    plan = source_policy.resolve(favorite, "jellyfin", "10.1.2.3")
    assert plan["policy_id"] == "site" and not plan["error"]
    assert [c["source_id"] for c in plan["candidates"]] == ["a", "b"]
    assert [c["source_id"] for c in source_policy.resolve(favorite, "web", "10.1.2.3")["candidates"]] == [
        "sat", "a", "b"]


def test_configured_order_never_appends_unlisted_and_local_sat(routing):
    source_policy.save({"policies": [{"id": "one", "name": "One", "allowed_types": ["sat", "iptv"],
                                      "order": [{"type": "sat", "node_id": "local"}]}],
                        "profile_policies": {"web": "one"}, "site_policies": {}})
    plan = source_policy.resolve({"ref": "1:0:1:A", "sources": ["iptv:a:1"]}, "web", "")
    assert len(plan["candidates"]) == 1
    assert plan["candidates"][0]["node_id"] == "local"


def test_empty_allowed_unknown_reference_and_corrupt_fail_closed(routing, tmp_path):
    data = {"policies": [{"id": "none", "name": "None", "allowed_types": [], "order": []}],
            "profile_policies": {"web": "none"}, "site_policies": {}}
    source_policy.save(data)
    assert "Empty allowed" in source_policy.resolve({"ref": "1:0:1:A"}, "web", "")["error"]
    with pytest.raises(ValueError):
        source_policy.save({**data, "profile_policies": {"missing": "none"}})
    with pytest.raises(ValueError):
        source_policy.save({**data, "profile_policies": {"web": "missing"}})
    (tmp_path / "routing.json").write_text("{bad")
    assert source_policy.configured()
    assert source_policy.resolve({"ref": "1:0:1:A"}, "web", "")["error"]
    assert source_policy.resolve({"ref": "1:0:1:A"}, "web", "")["error"]
    assert list(tmp_path.glob("routing.json.corrupt-*"))


def test_sync_policies_rejects_dangling_and_preserves_local_profiles(routing):
    routing["local_profiles"] = ["jellyfin"]
    data = {"policies": [{"id": "p", "name": "P", "allowed_types": ["iptv"],
                           "order": [{"type": "iptv"}]}],
            "profile_policies": {"jellyfin": "p", "web": "p"}, "site_policies": {}}
    source_policy.save(data)
    exported = sync_domains.policies_export()["settings"]
    assert exported["profile_policies"] == {"web": "p"}
    assert sync_domains.policies_apply({"settings": {**exported, "policies": []}}) == ["settings"]
    assert sync_domains.policies_apply({"settings": exported}) == []
    assert source_policy.load()["profile_policies"]["jellyfin"] == "p"
    assert "password" not in json.dumps(exported)


def test_synthetic_selftest_never_reads_or_writes_installation_data(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("synthetic selftest accessed external state")

    monkeypatch.setattr(source_policy, "load", forbidden)
    monkeypatch.setattr(source_policy, "save", forbidden)
    monkeypatch.setattr(config, "get_config", forbidden)
    monkeypatch.setattr(node, "settings", forbidden)
    monkeypatch.setattr(node, "site_for_ip", forbidden)
    monkeypatch.setattr(iptv, "get_providers", forbidden)
    assert source_policy.run_selftest()
