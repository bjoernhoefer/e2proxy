"""Config sync (Phase 3b): engine semantics with in-memory domains, HTTP endpoint, adapters."""
import copy
import hashlib
import json
import os
import urllib.request

import pytest

from conftest import http
from e2proxy import node, sync, sync_domains
from e2proxy.sync import ORDER, Domain, Engine

TOKEN = "s" * 40


class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


class Mem:
    """In-memory domain store; ``normalise`` mimics a module rewriting values on save."""

    def __init__(self, data=None, normalise=None):
        self.data = dict(data or {})
        self.normalise = normalise or (lambda value: value)
        self.applied = 0
        self.fail = set()
        self.broken = False

    def export(self):
        if self.broken:
            raise ValueError("unreadable")
        return copy.deepcopy(self.data)

    def apply(self, changes, fetch):
        self.applied += 1
        for key, value in changes.items():
            if key in self.fail:
                continue
            if value is None:
                self.data.pop(key, None)
            else:
                self.data[key] = self.normalise(copy.deepcopy(value))
        return [key for key in changes if key in self.fail]


def make(tmp_path, node_id, mode="join", role="both", clock=None, **stores):
    stores = stores or {"fav": Mem()}
    domains = []
    for name, store in stores.items():
        roles = sync.IPTV_ROLES if name == "secret" else sync.ALL_ROLES
        local = (lambda item: item.startswith("local/")) if name == "fav" else None
        domains.append(Domain(name, store.export, store.apply, roles=roles,
                              secret=name == "secret", local=local))
    backups = []
    engine = Engine(node_id, role, domains, str(tmp_path / f"{node_id}.json"), mode=mode,
                    clock=clock or Clock(), backup=lambda: backups.append(node_id))
    engine.backups = backups
    return engine


def pull(dst, src, role=None):
    src.scan()
    body, _ = src.document(role or dst.role)
    return dst.merge(src.node_id, json.loads(body))


def test_hlc_is_monotonic_and_observes_remote_time(tmp_path):
    clock = Clock(100.0)
    engine = make(tmp_path, "a", clock=clock)
    first = engine.stamp()
    clock.now = 50.0  # wall clock jumps back
    second = engine.stamp()
    assert second[0] > first[0] and second[1] == "a"
    engine.observe(10**12)
    assert engine.stamp()[0] == 10**12 + 1


def test_versions_compare_causally():
    assert sync.compare({"a": 1}, {"a": 2}) == "before"
    assert sync.compare({"a": 2, "b": 1}, {"a": 2}) == "after"
    assert sync.compare({"a": 2}, {"b": 1}) == "concurrent"
    assert sync.compare({}, {}) == "equal"


def test_seed_wins_join_adopts_and_backs_up_once(tmp_path):
    a = make(tmp_path, "a", mode="seed", fav=Mem({"x": 1, "y": 2}))
    store_b = Mem({"x": 9, "z": 3})
    b = make(tmp_path, "b", fav=store_b)
    stats = pull(b, a)
    assert store_b.data == {"x": 1, "y": 2, "z": 3} and stats["applied"] == 2
    assert b.backups == ["b"] and b.state["backup_done"]
    pull(a, b)
    assert a.domains[0].export() == {"x": 1, "y": 2, "z": 3}
    assert a.backups == []  # a seed node never needs the pre-join backup
    a.domains[0].apply({"y": 5}, None)
    pull(b, a)
    assert store_b.data["y"] == 5 and b.backups == ["b"]


def test_new_domain_with_join_hook_merges_after_a_backup(tmp_path):
    a, b = Mem({"x": [1]}), Mem({"x": [2]})
    left, right = make(tmp_path, "a", fav=Mem()), make(tmp_path, "b", fav=Mem())
    for engine, store in ((left, a), (right, b)):
        engine.scan()
        engine.state["backup_done"] = True  # synced for a long time before the update
        engine.domains.append(Domain("new", store.export, store.apply,
                                     join=lambda _id, x, y: (sorted({*x, *y}), False)))
    pull(left, right)
    pull(right, left)
    pull(left, right)
    assert a.data == b.data == {"x": [1, 2]}
    assert left.backups == ["a"] and right.backups == ["b"]
    assert (a.applied, b.applied) == (1, 1) and not left.state["conflicts"] + right.state["conflicts"]
    a.data["x"] = [3]
    pull(right, left)
    assert b.data == {"x": [3]}


def test_series_exclusions_survive_mixed_version_sync_and_engine_rollback(tmp_path):
    a, b = Mem({"p/7": {"seasons": [2], "episodes": ["101"]}}), Mem()
    left = make(tmp_path, "a", mode="seed", vod=Mem({"series/p/7": "legacy rule"}))
    right = make(tmp_path, "b", vod=Mem())
    domain = Domain("vod_exclusions", a.export, a.apply, roles=sync.IPTV_ROLES,
                    join=sync_domains.vod_exclusions_join)
    left.domains.append(domain)
    pull(right, left)  # 11.3/11.4 ignore the unknown domain.
    pull(left, right)  # Its absence cannot become a deletion.
    assert a.data == {"p/7": {"seasons": [2], "episodes": ["101"]}}
    # An old process saves the same state file without understanding exclusions.
    old = make(tmp_path, "a", vod=Mem({"series/p/7": "changed on old build"}))
    old.scan()
    restored = make(tmp_path, "a", vod=old.domains[0])
    restored.domains.append(domain)
    restored.scan()
    assert "p/7" in restored.state["items"]["vod_exclusions"]
    right.domains.append(Domain("vod_exclusions", b.export, b.apply, roles=sync.IPTV_ROLES,
                                join=sync_domains.vod_exclusions_join))
    pull(right, restored)
    assert b.data == a.data
    assert right.backups  # The new domain joins only after the existing backup hook.
    a.data["p/7"] = {"seasons": [2], "episodes": []}  # Explicitly add one episode back.
    pull(right, restored)
    assert b.data["p/7"] == {"seasons": [2], "episodes": []}


def test_vod_join_keeps_explicit_episode_override_of_an_excluded_season():
    base = {"name": "Show", "display": "", "folders": ["series"],
            "mode": "all", "seasons": [], "episodes": []}
    merged, _conflict = sync_domains.vod_join("series/p/7", base, {**base, "episodes": ["101"]})
    assert merged["episodes"] == ["101"] and merged["mode"] == "all"


def test_edits_and_deletes_propagate_and_tombstones_expire(tmp_path):
    clock = Clock()
    sa, sb = Mem({"x": 1}), Mem()
    a, b = make(tmp_path, "a", mode="seed", clock=clock, fav=sa), make(tmp_path, "b", clock=clock, fav=sb)
    pull(b, a)
    del sb.data["x"]
    pull(a, b)
    assert sa.data == {} and a.state["items"]["fav"]["x"]["h"] is None
    clock.now += 91 * 86400
    a.scan()
    assert "x" not in a.state["items"]["fav"]


def test_concurrent_edit_newer_wins_and_logs_loser(tmp_path):
    clock = Clock()
    sa, sb = Mem({"x": "base"}), Mem()
    a, b = make(tmp_path, "a", mode="seed", clock=clock, fav=sa), make(tmp_path, "b", clock=clock, fav=sb)
    pull(b, a)
    sa.data["x"] = "from a"
    a.scan()
    clock.now += 1
    sb.data["x"] = "from b"
    b.scan()
    assert pull(a, b)["conflicts"] == 1
    pull(b, a)
    assert sa.data == sb.data == {"x": "from b"}
    conflict = a.state["conflicts"][0]
    assert (conflict["winner"], conflict["loser"], conflict["value"]) == ("b", "a", '"from a"')
    for _ in range(3):  # converged: no further versions, no repeated conflicts
        pull(a, b)
        pull(b, a)
    assert len(a.state["conflicts"]) == 1 and not b.state["conflicts"]
    assert a.state["items"] == b.state["items"]
    a.clear_conflicts()
    assert json.load(open(a.path))["conflicts"] == []


def test_older_concurrent_value_is_logged_on_the_winner(tmp_path):
    clock = Clock()
    sa, sb = Mem({"x": 0}), Mem()
    a, b = make(tmp_path, "a", mode="seed", clock=clock, fav=sa), make(tmp_path, "b", clock=clock, fav=sb)
    pull(b, a)
    sb.data["x"] = "old"
    b.scan()
    clock.now += 5
    sa.data["x"] = "new"
    a.scan()
    pull(a, b)
    assert sa.data["x"] == "new" and a.state["conflicts"][0]["value"] == '"old"'
    pull(b, a)
    assert sb.data["x"] == "new"


def test_three_nodes_converge_by_gossip(tmp_path):
    clock = Clock()
    sa, sb, sc = Mem({"x": 1}), Mem(), Mem()
    a = make(tmp_path, "a", mode="seed", clock=clock, fav=sa)
    b, c = make(tmp_path, "b", clock=clock, fav=sb), make(tmp_path, "c", clock=clock, fav=sc)
    sc.data["only-c"] = "c"
    for _ in range(2):  # chain a – b – c: a and c never talk directly
        pull(b, a)
        pull(c, b)
        pull(b, c)
        pull(a, b)
    assert sa.data == sb.data == sc.data == {"x": 1, "only-c": "c"}


def test_normalisation_does_not_ping_pong(tmp_path):
    sa = Mem({"x": " padded "})
    sb = Mem(normalise=lambda v: v.strip())
    a, b = make(tmp_path, "a", mode="seed", fav=sa), make(tmp_path, "b", fav=sb)
    for _ in range(4):
        pull(b, a)
        pull(a, b)
    assert sb.data == {"x": "padded"} and sa.data == {"x": " padded "}
    assert sb.applied == 1 and sa.applied == 0
    assert b.state["items"]["fav"]["x"]["c"] == {"a": 1}


def test_secret_domains_only_for_iptv_roles(tmp_path):
    a = make(tmp_path, "a", mode="seed", fav=Mem({"x": 1}), secret=Mem({"p": {"password": "pw"}}))
    for role, visible in (("sat", False), ("iptv", True), ("both", True)):
        doc = json.loads(a.document(role)[0])
        assert ("secret" in doc["domains"]) is visible
        assert (b"pw" in a.document(role)[0]) is visible
    store = Mem()
    sat = make(tmp_path, "s", role="sat", fav=Mem(), secret=store)
    body, _ = a.document("both")  # even a forged document is ignored by a SAT node
    sat.merge("a", json.loads(body))
    assert store.data == {} and "secret" not in sat.state["items"]


def test_secret_conflicts_never_store_values(tmp_path):
    clock = Clock()
    sa, sb = Mem({"p": "pw0"}), Mem()
    a = make(tmp_path, "a", mode="seed", clock=clock, fav=Mem(), secret=sa)
    b = make(tmp_path, "b", clock=clock, fav=Mem(), secret=sb)
    pull(b, a)
    sa.data["p"], sb.data["p"] = "pw-a", "pw-b"
    a.scan()
    clock.now += 1
    b.scan()
    pull(a, b)
    assert a.state["conflicts"][0]["value"] is None
    assert b"pw-a" not in open(a.path, "rb").read()


def test_local_items_are_neither_sent_nor_overwritten(tmp_path):
    sa, sb = Mem({"local/p": "a-only", "x": 1}), Mem({"local/p": "b-only"})
    a, b = make(tmp_path, "a", mode="seed", fav=sa), make(tmp_path, "b", fav=sb)
    assert b"a-only" not in a.document("both")[0]
    forged = json.loads(a.document("both")[0])
    forged["domains"]["fav"]["local/p"] = {"v": [1, "a"], "c": {"a": 5}, "d": "evil"}
    b.merge("a", forged)
    assert sb.data == {"local/p": "b-only", "x": 1}


@pytest.mark.parametrize("doc", [
    [], {"format": 2, "node": "a", "domains": {}}, {"format": 1, "node": "z", "domains": {}},
    {"format": 1, "node": "a", "domains": []}, {"format": 1, "node": "a", "domains": {"fav": []}},
])
def test_invalid_documents_are_rejected(tmp_path, doc):
    b = make(tmp_path, "b")
    with pytest.raises(ValueError):
        b.merge("a", doc)


def test_invalid_entries_are_skipped(tmp_path):
    store = Mem()
    b = make(tmp_path, "b", fav=store)
    good = {"v": [1, "a"], "c": {"a": 1}, "d": 1}
    far_future = (int(b.clock()) + 8 * 86400) * 1000
    entries = {
        "ok": good, "": good, "bad\nid": good, "x" * 600: good,
        "no-data": {"v": [1, "a"], "c": {"a": 1}},
        "bad-v": {**good, "v": [1, "A B"]}, "bool-v": {**good, "v": [True, "a"]},
        "future": {**good, "v": [far_future, "a"]}, "bad-c": {**good, "c": {"a": -1}},
        "big": {**good, "d": "x" * (sync.MAX_ITEM_BYTES + 1)},
    }
    stats = b.merge("a", {"format": 1, "node": "a", "domains": {"fav": entries, "unknown": {"x": good}}})
    assert store.data == {"ok": 1} and stats["rejected"] == len(entries) - 1


def test_failed_apply_is_retried_and_export_errors_never_delete(tmp_path):
    sa, sb = Mem({"x": 1, "y": 2}), Mem()
    a, b = make(tmp_path, "a", mode="seed", fav=sa), make(tmp_path, "b", fav=sb)
    sb.fail = {"y"}
    assert pull(b, a)["failed"] == 1 and "y" not in b.state["items"]["fav"]
    sb.fail = set()
    pull(b, a)
    assert sb.data == {"x": 1, "y": 2}
    sb.broken = True
    b.scan()
    assert all(e["h"] for e in b.state["items"]["fav"].values())


def test_failed_backup_blocks_first_apply(tmp_path):
    a, store = make(tmp_path, "a", mode="seed", fav=Mem({"x": 1})), Mem()
    b = make(tmp_path, "b", fav=store)

    def broken():
        raise OSError("disk full")
    b.backup = broken
    with pytest.raises(sync.SyncError):
        pull(b, a)
    assert store.data == {} and not b.state["backup_done"]


def test_corrupt_state_is_moved_aside_and_node_joins(tmp_path):
    path = tmp_path / "a.json"
    path.write_text("{broken")
    engine = make(tmp_path, "a", mode="seed")
    assert engine.mode == "join" and not path.exists()
    assert list(tmp_path.glob("a.json.corrupt-*"))


# ── node wiring and HTTP endpoint ────────────────────────────

@pytest.fixture
def node_dir(monkeypatch, tmp_path):
    monkeypatch.delenv("E2PROXY_NODE_TOKEN", raising=False)
    monkeypatch.setattr(node, "DATA_DIR", str(tmp_path))
    node._cache.update(mtime=None, data=None)
    monkeypatch.setattr(sync, "_engine", None)
    monkeypatch.setattr(sync, "_status", {"last_tick": None, "last_error": "", "peers": {},
                                          "etags": {}, "served": {}})
    return tmp_path


def test_standalone_node_writes_nothing_and_starts_no_thread(server, node_dir, monkeypatch):
    started = []
    monkeypatch.setattr(sync, "_loop", lambda: started.append(1))
    http(server + "/api/node/settings", "POST", {"token": TOKEN})
    assert not sync.ensure_running() and not started and not sync.running()
    status = json.loads(http(server + "/api/node/sync/status")[1])
    assert status["ok"] and not status["enabled"] and not status["configured"]
    assert http(server + "/api/node/sync/conflicts/clear", "POST", {})[0] == 200
    assert sorted(os.listdir(node_dir)) == ["node.json"]
    assert json.load(open(node_dir / "node.json"))["sync"] is False


def test_node_settings_validate_sync_fields(node_dir):
    clean = node.validate({"sync": True, "sync_mode": "seed", "local_profiles": " Pi \nTV\n\nPi"})
    assert (clean["sync"], clean["sync_mode"], clean["local_profiles"]) == (True, "seed", ["Pi", "TV"])
    for bad in ({"sync": "yes"}, {"sync_mode": "master"}, {"local_profiles": ["x"] * 65},
                {"local_profiles": ["a\tb"]}, {"local_profiles": ["x" * 101]}):
        with pytest.raises(ValueError):
            node.validate(bad)


def _get(url, role=None, etag=None, token=TOKEN):
    headers = {"Authorization": "Bearer " + token, "X-E2proxy-Node": "peer"}
    if role:
        headers["X-E2proxy-Role"] = role
    if etag:
        headers["If-None-Match"] = etag
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=5) as response:
            return response.status, response.read(), response.headers.get("ETag")
    except urllib.error.HTTPError as error:
        return error.code, error.read(), error.headers.get("ETag")


def test_sync_endpoint_auth_etag_and_role_filter(server, node_dir, monkeypatch):
    public = Mem({"x": 1})
    secret = Mem({"p": {"password": "pw-secret"}})
    monkeypatch.setattr(sync_domains, "default_domains", lambda: [
        Domain("fav", public.export, public.apply),
        Domain("secret", secret.export, secret.apply, roles=sync.IPTV_ROLES, secret=True)])
    monkeypatch.setattr(sync, "ensure_running", lambda: False)
    url = server + "/api/node/sync"
    assert _get(url, token="x" * 40)[0] == 401
    http(server + "/api/node/settings", "POST", {"token": TOKEN})
    assert _get(url)[0] == 404  # token alone does not enable sync
    http(server + "/api/node/settings", "POST", {"sync": True, "sync_mode": "seed", "peers": [
        {"id": "peer", "site": "", "url": "http://127.0.0.1:9"}]})
    status, body, etag = _get(url, role="sat")
    doc = json.loads(body)
    assert status == 200 and etag and list(doc["domains"]) == ["fav"] and b"pw-secret" not in body
    assert doc["domains"]["fav"]["x"]["d"] == 1 and doc["node"] == node.settings()["id"]
    assert _get(url, role="sat", etag=etag)[:2] == (304, b"")
    assert _get(url, role="invalid")[2] == etag  # unknown roles are treated as SAT
    status, body, etag_iptv = _get(url, role="iptv")
    assert b"pw-secret" in body and etag_iptv != etag
    peer = {"id": "x", "url": server}
    own = {"id": "peer", "role": "iptv"}
    fetched, new_etag = sync.fetch_document(peer, TOKEN, own)
    assert fetched["domains"]["secret"] and new_etag == etag_iptv
    assert sync.fetch_document(peer, TOKEN, own, new_etag) == (None, new_etag)
    with pytest.raises(urllib.error.HTTPError):
        sync.fetch_document(peer, "y" * 40, own)
    status = json.loads(http(server + "/api/node/sync/status")[1])
    assert status["enabled"] and status["initialized"] and status["items"] == {"fav": 1, "secret": 1}
    assert "peer" in status["served"]
    assert oct(os.stat(node_dir / "sync_state.json").st_mode & 0o777) == "0o600"


def test_tick_pulls_peer_document(node_dir, monkeypatch):
    store = Mem()
    monkeypatch.setattr(sync_domains, "default_domains", lambda: [Domain("fav", store.export, store.apply)])
    monkeypatch.setattr(sync, "_backup", lambda: None)
    node._write({**node._defaults(), "id": "me", "token": TOKEN, "sync": True,
                 "peers": [{"id": "vm", "site": "", "url": "http://vm"}, {"id": "gone", "site": "", "url": "http://g"}]})
    doc = {"format": 1, "node": "vm", "domains": {"fav": {"x": {"v": [1, "vm"], "c": {"vm": 1}, "d": 7}}}}

    def fake_fetch(peer, secret, own, etag=None):
        if peer["id"] == "gone":
            raise TimeoutError()
        assert secret == TOKEN and own == {"id": "me", "role": "both"}
        return (None, etag) if etag else (doc, '"e1"')
    monkeypatch.setattr(sync, "fetch_document", fake_fetch)
    sync.tick()
    sync.tick()
    assert store.data == {"x": 7} and store.applied == 1
    assert sync._status["peers"]["vm"]["status"] == "unchanged"
    assert sync._status["peers"]["gone"] == {**sync._status["peers"]["gone"], "status": "error", "error": "timeout"}


# ── real adapters ────────────────────────────────────────────

def test_provider_adapter_copies_password_exactly(tmp_path, monkeypatch):
    from e2proxy import iptv
    monkeypatch.setattr(iptv, "SETTINGS_FILE", str(tmp_path / "iptv.json"))
    monkeypatch.setattr(iptv, "DATA_DIR", str(tmp_path))
    provider = {"id": "p1", "name": "P", "url": "http://a.example", "urls": ["http://a.example"],
                "jellyfin_url": "", "username": "u", "password": " pä$s ", "expires": "",
                "stream": True, "record": False}
    bad = {**provider, "id": "p2", "url": "http://u:p@evil"}
    assert sync_domains.providers_apply({"provider/p1": provider, "provider/p2": bad,
                                         ORDER: ["p1"]}) == ["provider/p2"]
    exported = sync_domains.providers_export()
    assert exported["provider/p1"]["password"] == " pä$s " and exported[ORDER] == ["p1"]
    sync_domains.providers_apply({"provider/p1": None})
    assert sync_domains.providers_export() == {ORDER: []}


def test_xtream_adapter_roundtrip(tmp_path, monkeypatch):
    from e2proxy import iptv, jellyfin_sync
    monkeypatch.setattr(iptv, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(jellyfin_sync, "notify", lambda: None)
    assert sync_domains.xtream_export() == {}
    value = {"enabled": False, "username": "u", "password_hash": "", "max_connections": 2, "provider_id": ""}
    assert sync_domains.xtream_apply({"settings": {**value, "extra": 1}}) == ["settings"]
    assert sync_domains.xtream_apply({"settings": value}) == []
    assert sync_domains.xtream_export() == {"settings": value}
    assert oct(os.stat(tmp_path / "xtream.json").st_mode & 0o777) == "0o600"
    sync_domains.xtream_apply({"settings": None})
    assert not (tmp_path / "xtream.json").exists()


def test_favorites_adapter_keeps_order(tmp_path, monkeypatch):
    from e2proxy import favorites
    monkeypatch.setattr(favorites, "FAVORITES_FILE", str(tmp_path / "favorites.json"))
    monkeypatch.setattr(favorites, "_notify_jellyfin", lambda: None)
    favs = [{"ref": "1:0:1:A", "name": "A", "folders": ["favorites"]},
            {"ref": "1:0:1:B", "name": "B", "folders": ["favorites"]}]
    favorites.save_favorites(favs)
    exported = sync_domains.favorites_export()
    assert exported[ORDER] == ["1:0:1:A", "1:0:1:B"]
    new = {"ref": "1:0:1:C", "name": "C", "folders": ["favorites"]}
    assert sync_domains.favorites_apply({"fav/1:0:1:C": new, "fav/1:0:1:A": None, "fav/x": {"ref": "y"},
                                         ORDER: ["1:0:1:C", "1:0:1:B"]}) == ["fav/x"]
    assert [f["ref"] for f in favorites.load_favorites()] == ["1:0:1:C", "1:0:1:B"]


def test_logo_adapter_verifies_blobs(tmp_path, monkeypatch):
    from e2proxy import logos
    for attr, rel in (("CUSTOM_LOGO_DIR", "custom_logos"), ("CUSTOM_LOGOS_FILE", "custom_logos.json"),
                      ("CUSTOM_LOGO_SOURCES_FILE", "sources.json"), ("LOGO_ALIASES_FILE", "aliases.json")):
        monkeypatch.setattr(logos, attr, str(tmp_path / rel))
    png = b"\x89PNG\r\n\x1a\n" + b"\0" * 200
    meta = {"sha256": hashlib.sha256(png).hexdigest(), "size": len(png), "source": "https://cdn.example/a.png"}
    calls = []

    def fetch(item_id):
        calls.append(item_id)
        return png
    failed = sync_domains.logos_apply({"logo/Das Erste": meta, "logo/../evil": {**meta, "sha256": "0" * 64},
                                       "alias/ARD HD": "Das Erste"}, fetch)
    assert failed == ["logo/../evil"] and not list(tmp_path.glob("*evil*"))
    assert logos.has_custom_logo("Das Erste") and logos.custom_logo_path("Das Erste").startswith(str(tmp_path))
    exported = sync_domains.logos_export()
    assert exported["logo/Das Erste"] == meta and exported["alias/ARD HD"] == "Das Erste"
    assert sync_domains.logos_blob("logo/Das Erste") == png and sync_domains.logos_blob("logo/none") is None
    sync_domains.logos_apply({"logo/Das Erste": meta}, fetch)
    assert calls == ["logo/Das Erste", "logo/../evil"]  # unchanged file is not fetched again
    sync_domains.logos_apply({"logo/Das Erste": None, "alias/ARD HD": None}, fetch)
    assert sync_domains.logos_export() == {}


def test_profile_adapter_honours_local_profiles(node_dir, monkeypatch):
    from e2proxy import config
    saved = {}
    monkeypatch.setattr(config, "get_config", lambda: {"transcode_profiles": {"Pi": {"crf": 1}, "TV": {"crf": 2}},
                                                       "device_profiles": {}, "default_device_profile": "TV"})
    monkeypatch.setattr(config, "update_config", lambda cfg: saved.update(cfg) or True)
    node._write({**node._defaults(), "local_profiles": ["Pi"]})
    domain = next(d for d in sync_domains.default_domains() if d.name == "profiles")
    assert domain.is_local("transcode/Pi") and not domain.is_local("transcode/TV")
    assert domain.export()["default_device_profile"] == "TV"
    assert domain.apply({"transcode/TV": {"crf": 3}, "device/x": "bad"}, None) == ["device/x"]
    assert saved["transcode_profiles"]["TV"] == {"crf": 3}
