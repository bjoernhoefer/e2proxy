"""Provider renewals: dated accesses, early switch and adopting a second entry (v11.0)."""
import datetime
import io
import json
import os
import sqlite3
import urllib.error
import urllib.request
from contextlib import closing

import pytest

from e2proxy import (backup, extensions, favorites, iptv, iptv_access, iptv_adopt, iptv_catalog, iptv_route,
                     iptv_servers, iptv_stream, iptv_vod, jellyfin_sync, node, paths, source_policy,
                     sync_domains, unified_channels, xtream_config)

TODAY = datetime.date.today()
NEW_ID = "a" * 32


def day(offset):
    return (TODAY + datetime.timedelta(days=offset)).isoformat()


def access(offset, **values):
    return {"id": NEW_ID, "from": day(offset), "url": "http://new.example", "urls": ["http://new.example"],
            "jellyfin_url": "", "username": "new", "password": "new-secret", "expires": "", **values}


def provider(ident="p1", **values):
    return {"id": ident, "name": ident, "stream": True, "record": False, "url": "http://old.example",
            "urls": ["http://old.example"], "jellyfin_url": "", "username": "old",
            "password": "old-secret", "expires": "", **values}


@pytest.fixture
def data(monkeypatch, tmp_path):
    for module in (iptv, node, source_policy, iptv_servers, paths, backup):
        monkeypatch.setattr(module, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(iptv, "SETTINGS_FILE", str(tmp_path / "iptv.json"))
    monkeypatch.setattr(favorites, "FAVORITES_FILE", str(tmp_path / "favorites.json"))
    monkeypatch.setattr(iptv_access, "_state", {"path": None, "early": {}})
    monkeypatch.setattr(iptv_access, "_checked", {})
    monkeypatch.setattr(iptv_servers, "_state", {"loaded": False, "servers": {}})
    monkeypatch.setattr(jellyfin_sync, "notify", lambda *a, **k: None)
    monkeypatch.setattr(iptv_vod, "_notify_plex", lambda settings: None)
    monkeypatch.setattr(unified_channels, "schedule_epg_refresh", lambda: None)
    node._cache.update(mtime=None, data=None)
    yield tmp_path
    node._cache.update(mtime=None, data=None)


def store(*providers):
    iptv._write(list(providers))


def call(method, path, body):
    request = extensions.Request(method, path, {}, body, "127.0.0.1", {})
    result = extensions.resolve(method, path)(request)
    return result if isinstance(result, tuple) else (result, 200)


def answers(monkeypatch, replies):
    asked = []

    def info(current):
        asked.append(current["username"])
        reply = replies[current["username"]]
        if isinstance(reply, Exception):
            raise reply
        return reply
    monkeypatch.setattr(iptv, "_account_info", info)
    return asked


REJECTED = {"auth": 0}
EXPIRED = {"auth": 1, "status": "Expired"}
ACTIVE = {"auth": 1, "status": "Active"}


def http_error(code):
    return urllib.error.HTTPError("http://old.example", code, "x", {}, io.BytesIO())


def test_access_changes_on_its_start_date_without_writing(data):
    store(provider(accesses=[access(3)], max_connections=2))
    before = (data / "iptv.json").read_bytes()
    record = iptv.get_record("p1")
    assert iptv_access.effective(record, TODAY + datetime.timedelta(days=2))["username"] == "old"
    switched = iptv_access.effective(record, TODAY + datetime.timedelta(days=3))
    assert (switched["id"], switched["username"], switched["url"], switched["max_connections"]) == (
        "p1", "new", "http://new.example", 2)
    assert "accesses" not in switched
    assert iptv.get_provider("p1")["username"] == "old"
    store(provider(accesses=[access(0)]))
    assert [p["username"] for p in iptv.get_providers()] == ["new"]
    store(provider(accesses=[access(3)], max_connections=2))
    assert (data / "iptv.json").read_bytes() == before


@pytest.mark.parametrize("old, new, switched", [
    (REJECTED, ACTIVE, True), (EXPIRED, ACTIVE, True), (http_error(401), ACTIVE, True),
    (REJECTED, REJECTED, False), (REJECTED, EXPIRED, False), (REJECTED, TimeoutError(), False),
    (TimeoutError(), ACTIVE, False), (http_error(429), ACTIVE, False), (http_error(403), ACTIVE, False),
    (http_error(503), ACTIVE, False), ({}, ACTIVE, False), (ACTIVE, ACTIVE, False),
])
def test_early_switch_needs_a_clear_rejection_and_a_working_renewal(data, monkeypatch, old, new, switched):
    store(provider(accesses=[access(5)]))
    answers(monkeypatch, {"old": old, "new": new})
    assert iptv_access.check("p1") is switched
    assert iptv.get_provider("p1")["username"] == ("new" if switched else "old")
    assert (data / "iptv_access.json").exists() is switched


def test_early_switch_is_private_survives_restart_and_ends_with_new_credentials(data, monkeypatch):
    store(provider(accesses=[access(5)]))
    asked = answers(monkeypatch, {"old": REJECTED, "new": ACTIVE})
    assert iptv_access.check("p1")
    path = data / "iptv_access.json"
    assert path.stat().st_mode & 0o777 == 0o600
    assert "secret" not in path.read_text() and "example" not in path.read_text()
    monkeypatch.setattr(iptv_access, "_state", {"path": None, "early": {}})
    shown = iptv.list_providers(None)["providers"][0]
    assert [a["state"] for a in shown["accesses"]] == ["past", "active"]
    assert shown["accesses"][1]["early"]["reason"] == "credentials"
    asked.clear()
    assert not iptv_access.check("p1") and asked == []  # nothing newer: no request
    store(provider(password="corrected", accesses=[access(5)]))
    assert iptv.get_provider("p1")["username"] == "old"


def test_successful_test_of_the_scheduled_access_returns_to_it(data, monkeypatch):
    store(provider(accesses=[access(5)]))
    answers(monkeypatch, {"old": REJECTED, "new": ACTIVE})
    iptv_access.check("p1")
    answers(monkeypatch, {"old": ACTIVE, "new": ACTIVE})
    assert call("POST", "/api/iptv/test", {"id": "p1", "access": NEW_ID})[1] == 200
    assert iptv.get_provider("p1")["username"] == "new"
    assert call("POST", "/api/iptv/test", {"id": "p1", "access": "base"})[1] == 200
    assert iptv.get_provider("p1")["username"] == "old"


def test_rejection_checks_are_throttled(data, monkeypatch):
    store(provider(accesses=[access(5)]))
    asked = answers(monkeypatch, {"old": TimeoutError(), "new": ACTIVE})
    for _ in range(3):
        iptv_access.check("p1")
    assert asked == ["old"]


@pytest.mark.parametrize("status, retried", [(401, True), (403, True), (429, False), (503, False), (None, False)])
def test_refused_stream_continues_with_the_renewal(data, monkeypatch, status, retried):
    store(provider(accesses=[access(5)]))
    asked = answers(monkeypatch, {"old": REJECTED, "new": ACTIVE})
    opened = []

    def open_stream(url, *args, **kwargs):
        opened.append(url)
        if "/old/" in url:
            raise iptv_stream.StreamOpenError("refused", status=status)
        return "stream"
    monkeypatch.setattr(iptv_stream, "open_stream", open_stream)
    current = iptv.get_provider("p1")
    if retried:
        assert iptv_route.open_upstream(current, "live", "7", "ts", "agent") == "stream"
        assert opened == ["http://old.example/live/old/old-secret/7.ts",
                          "http://new.example/live/new/new-secret/7.ts"]
    else:
        with pytest.raises(iptv_stream.StreamOpenError):
            iptv_route.open_upstream(current, "live", "7", "ts", "agent")
        assert asked == [] and iptv.get_provider("p1")["username"] == "old"


def test_access_api_validates_and_never_returns_passwords(data):
    store(provider(expires=day(2)))
    body = {"provider": "p1", "from": day(3), "url": "http://new.example", "username": "new",
            "password": "new-secret", "expires": day(33)}
    result, status = call("POST", "/api/iptv/providers/access", body)
    assert status == 200 and "secret" not in json.dumps(result)
    planned = result["provider"]["accesses"][1]
    assert planned["state"] == "planned" and planned["has_password"] and planned["from"] == day(3)
    assert result["provider"]["warning"] == ""  # renewal follows: no expiry warning
    assert call("POST", "/api/iptv/providers/access", body)[1] == 400  # same date
    for wrong in ({"from": "2027-13-01"}, {"from": ""}, {"from": day(40)}, {"password": ""}, {"url": "ftp://x"},
                  {"max_connections": 0.5}):
        assert call("POST", "/api/iptv/providers/access", {**body, "from": day(9), **wrong})[1] == 400, wrong
    # Editing keeps the password while server and user stay the same.
    edited, status = call("POST", "/api/iptv/providers/access",
                          {**body, "id": result["id"], "from": day(6), "password": ""})
    assert status == 200 and edited["provider"]["warning"] == "gap"
    assert iptv.get_record("p1")["accesses"][0]["password"] == "new-secret"
    assert "secret" not in json.dumps(iptv.list_providers(None))


def test_editing_the_provider_keeps_planned_accesses(data):
    store(provider(accesses=[access(3)]))
    body = {"id": "p1", "name": "Renamed", "url": "http://old.example", "username": "old", "password": ""}
    assert call("POST", "/api/iptv/providers", body)[1] == 200
    assert call("POST", "/api/iptv/settings", body)[1] == 200
    record = iptv.get_record("p1")
    assert record["name"] == "Renamed" and record["accesses"] == [access(3)]


def test_removing_the_base_access_promotes_the_next_one(data):
    store(provider(max_connections=2, accesses=[access(-3, max_connections=1)]))
    assert call("DELETE", "/api/iptv/providers/access", {"provider": "p1", "id": "base"})[1] == 200
    record = iptv.get_record("p1")
    assert (record["id"], record["username"], record["max_connections"]) == ("p1", "new", 1)
    assert "accesses" not in record and "from" not in record
    assert call("DELETE", "/api/iptv/providers/access", {"provider": "p1", "id": "base"})[1] == 400


def test_sync_accepts_valid_and_rejects_damaged_accesses(data):
    good = provider(accesses=[access(3, was="p0")])
    assert sync_domains.providers_apply({"provider/p1": good}) == []
    assert iptv.get_record("p1") == good
    for bad in ("x", [access(3, password="")], [access(3, url="file:///x")], [access(3), access(4)],
                [{**access(3), "from": "soon"}], [access(3, extra=1)], [access(3, max_connections=True)],
                [access(3, was="../x")], [access(3, expires="never")]):
        assert sync_domains.providers_apply({"provider/p1": provider(accesses=bad)}) == ["provider/p1"], bad
    assert iptv.get_record("p1") == good


# ── adopting a second provider entry ─────────────────────────

def catalogue(ident, *items):
    with closing(iptv_catalog._db()) as db, db:
        db.executemany("INSERT INTO items VALUES (?,?,?,?,'','','mkv',?)",
                       [(ident, kind, item, name, name.lower()) for kind, item, name in items])


def vod(sql, *args):
    with closing(iptv_vod._db()) as db, db:
        return db.execute(sql, args).fetchall()


@pytest.fixture
def two(data, monkeypatch):
    store(provider("p1", expires=day(4)),
          provider("p2", username="new", password="new-secret", url="http://new.example",
                   urls=["http://new.example"], expires=day(30)))
    items = [("live", "1", "News"), ("live", "2", "Sport"), ("movies", "10", "Film"), ("series", "20", "Show")]
    catalogue("p1", *items)
    catalogue("p2", *items, ("movies", "11", "Other"))
    vod("INSERT INTO movies VALUES ('p1','10','Film','mkv')")
    vod("INSERT INTO movies VALUES ('p2','11','Other','mkv')")
    vod("INSERT INTO vod_memberships VALUES ('movies','p2','11')")
    vod("INSERT INTO series_rules VALUES ('p1','20','Show','all','[]','[]')")
    vod("INSERT INTO episodes VALUES ('p1','20','201','E1',1,1,'mkv')")
    vod("INSERT INTO series_rules VALUES ('p2','20','Show','custom','[]','[\"299\"]')")
    vod("INSERT INTO episodes VALUES ('p2','20','299','E9',1,9,'mkv')")
    (data / "favorites.json").write_text(json.dumps([
        {"ref": "iptv:p1:1", "name": "News", "sources": ["iptv:p2:1"]},
        {"ref": "iptv:p2:2", "name": "Sport", "epg_ref": "iptv:p2:2"},
        {"ref": "1:0:1:1:2:3:4:0:0:0:", "name": "SAT", "sources": ["iptv:p2:1"]}]))
    monkeypatch.setattr(iptv_vod, "_load_series", lambda source, ident: {
        "name": "Show", "episodes": [{"id": "201"}] if source["username"] == "new" else []})
    node._write({**node._defaults(), "token": "", "iptv_routes": {"p2": "vm"},
                 "peers": [{"id": "vm", "url": "http://10.0.0.2:8888"}]})
    return data


def test_adoption_keeps_every_selection_and_makes_a_backup(two):
    preview, status = call("POST", "/api/iptv/providers/adopt/preview", {"provider": "p1", "source": "p2"})
    assert status == 200 and not preview["needs_confirmation"]
    assert preview["counts"]["live"]["same"] == preview["counts"]["movies"]["same"] == 1
    assert preview["episodes"]["checked"] == 1 and preview["episodes"]["missing"] == 0
    assert preview["route_dropped"] and "secret" not in json.dumps(preview)

    result, status = call("POST", "/api/iptv/providers/adopt",
                          {"provider": "p1", "source": "p2", "from": day(5)})
    assert status == 200 and "secret" not in json.dumps(result)
    assert (two / "backups" / result["backup"]).exists()
    (record,) = iptv._read()
    assert record["id"] == "p1" and record["username"] == "old"
    assert [(a["from"], a["username"], a["was"]) for a in record["accesses"]] == [(day(5), "new", "p2")]
    assert vod("SELECT provider,item_id FROM movies ORDER BY item_id") == [("p1", "10"), ("p1", "11")]
    assert vod("SELECT provider,mode FROM series_rules") == [("p1", "all")]
    assert vod("SELECT provider,episode_id FROM episodes") == [("p1", "201")]
    favs = favorites.get_favorites()
    assert [f["ref"] for f in favs] == ["iptv:p1:1", "iptv:p1:2", "1:0:1:1:2:3:4:0:0:0:"]
    assert not any("iptv:p2" in ref for f in favs for ref in favorites.source_refs(f))
    assert favs[1]["epg_ref"] == "iptv:p1:2" and favs[2]["sources"] == ["iptv:p1:1"]
    assert favorites.find_by_ref(favs, "iptv:p2:2") is favs[1]  # old links keep working
    assert node.iptv_routes() == {}
    for fav in favs:  # what a peer accepts as a new item
        unified_channels._validate_channel(fav)


def test_same_channel_of_both_entries_is_merged_once(data):
    channels = [{"ref": "iptv:p2:1", "name": "B", "folders": ["b"], "legacy_refs": ["x:1"]},
                {"ref": "iptv:p1:1", "name": "A", "folders": ["a"]}]
    for fav in channels:
        fav["channel_id"] = favorites.channel_id(fav["ref"])
    (merged,), moved = iptv_adopt.move_favorites(channels, lambda ref: iptv_adopt._rename_ref(ref, "p2", "p1"))
    assert moved == 1 and merged["name"] == "A" and merged["folders"] == ["a", "b"]
    assert merged["channel_id"] == favorites.channel_id("iptv:p1:1")
    assert set(merged["legacy_refs"]) == {"x:1", "iptv:p2:1"}
    assert [b["ref"] for b in merged["source_bindings"]] == ["iptv:p1:1"]


def test_differences_need_confirmation(two):
    with closing(iptv_catalog._db()) as db, db:
        db.execute("UPDATE items SET name='Elsewhere' WHERE provider='p2' AND item_id='10'")
        db.execute("DELETE FROM items WHERE provider='p2' AND item_id='20'")
    body = {"provider": "p1", "source": "p2", "from": day(5)}
    result, status = call("POST", "/api/iptv/providers/adopt", body)
    assert status == 409 and len(iptv._read()) == 2
    assert {(d["id"], d["state"]) for d in result["comparison"]["differences"]} == {
        ("10", "renamed"), ("20", "missing")}
    assert call("POST", "/api/iptv/providers/adopt", {**body, "confirm": True})[1] == 200


def test_failed_adoption_restores_everything(two, monkeypatch):
    names = ("iptv.json", "favorites.json", "node.json")
    favorites.get_favorites()
    before = {name: (two / name).read_bytes() for name in names}
    rows = vod("SELECT * FROM movies")
    monkeypatch.setattr(iptv_adopt, "_drop_route", lambda ident: (_ for _ in ()).throw(OSError("disk")))
    assert call("POST", "/api/iptv/providers/adopt",
                {"provider": "p1", "source": "p2", "from": day(5)})[1] == 500
    assert {name: (two / name).read_bytes() for name in names} == before
    assert vod("SELECT * FROM movies") == rows


@pytest.mark.parametrize("body", [{"source": "p1"}, {"source": "gone"}, {"from": "x"}, {"from": day(31)}])
def test_invalid_adoption_changes_nothing(two, body):
    request = {"provider": "p1", "source": "p2", "from": day(5), **body}
    assert call("POST", "/api/iptv/providers/adopt", request)[1] == 400
    assert len(iptv._read()) == 2 and not os.path.exists(two / "backups")


def test_other_nodes_move_their_local_selections_after_sync(two):
    renewed = provider("p1", accesses=[access(5, was="p2")])
    assert sync_domains.providers_apply({"provider/p1": renewed, "provider/p2": None}) == []
    assert vod("SELECT DISTINCT provider FROM movies") == [("p1",)]
    assert node.iptv_routes() == {}
    # An entry that still exists is never touched.
    vod("INSERT INTO movies VALUES ('p3','5','X','mkv')")
    store(provider("p1", accesses=[access(5, was="p3")]), provider("p3"))
    iptv_adopt.reconcile()
    assert ("p3",) in vod("SELECT provider FROM movies")


def test_gateway_and_rules_follow_the_kept_provider(two):
    xtream_config._write({**xtream_config._DEFAULT, "provider_id": "p2"})
    source_policy.save({"policies": [{"id": "x", "name": "X", "allowed_types": ["iptv"], "order": [
        {"type": "iptv", "provider_id": "p1"}, {"type": "iptv", "provider_id": "p2"}]}]})
    assert call("POST", "/api/iptv/providers/adopt",
                {"provider": "p1", "source": "p2", "from": day(5)})[1] == 200
    assert xtream_config._read()["provider_id"] == "p1"
    assert source_policy.load()["policies"][0]["order"] == [{"type": "iptv", "provider_id": "p1"}]


def test_vod_database_errors_do_not_break_sync(data, monkeypatch):
    monkeypatch.setattr(iptv_adopt, "reconcile", lambda: (_ for _ in ()).throw(sqlite3.OperationalError()))
    assert sync_domains.providers_apply({"provider/p1": provider()}) == []


@pytest.mark.parametrize("first, second, switched", [
    (http_error(401), ACTIVE, False), (TimeoutError(), EXPIRED, True), (REJECTED, TimeoutError(), True)])
def test_all_servers_are_asked_before_switching(data, monkeypatch, first, second, switched):
    store(provider(urls=["http://old.example", "http://backup.example"], accesses=[access(5)]))

    def info(current):
        reply = ACTIVE if current["username"] == "new" else \
            second if current["url"] == "http://backup.example" else first
        if isinstance(reply, Exception):
            raise reply
        return reply
    monkeypatch.setattr(iptv, "_account_info", info)
    assert iptv_access.check("p1") is switched


def test_refusal_counts_even_if_the_last_server_times_out_and_parallel_requests_retry(data, monkeypatch):
    store(provider(urls=["http://old.example", "http://backup.example"], accesses=[access(5)]))
    answers(monkeypatch, {"old": REJECTED, "new": ACTIVE})

    def open_stream(url, *args, **kwargs):
        if "/new/" in url:
            return "stream"
        raise iptv_stream.StreamOpenError("no", status=None if "backup" in url else 401)
    monkeypatch.setattr(iptv_stream, "open_stream", open_stream)
    first, second = iptv.get_provider("p1"), iptv.get_provider("p1")
    for current in (first, second):  # the second one finds the switch already done
        assert iptv_route.open_upstream(current, "live", "7", "ts", "agent") == "stream"


def test_routed_provider_is_not_checked_from_here(data, monkeypatch):
    store(provider(accesses=[access(5)]))
    asked = answers(monkeypatch, {"old": REJECTED, "new": ACTIVE})
    monkeypatch.setattr(iptv_route, "peer_of", lambda provider_id: "vm")
    iptv_access.check_planned()
    assert asked == []


def series_api(monkeypatch, refused):
    """Fake player_api: ``refused`` maps a URL part to an HTTP status or exception."""
    catalogue("p1", ("series", "20", "Show"))
    opened = []

    class Opener:
        def open(self, request, timeout):
            opened.append(request.full_url.split("/player_api.php")[0] + "|" +
                          ("new" if "username=new" in request.full_url else "old"))
            for part, reply in refused.items():
                if part in request.full_url:
                    raise http_error(reply) if isinstance(reply, int) else reply
            return io.BytesIO(json.dumps({"info": {"name": "Show"}, "episodes": {
                "1": [{"id": 1, "episode_num": 1, "title": "Pilot"}]}}).encode())

    monkeypatch.setattr(urllib.request, "build_opener", lambda *handlers: Opener())
    return opened


def series_details():
    result = iptv_vod.get_series(extensions.Request(
        "GET", "/api/iptv/plex/series", {"provider": "p1", "id": "20"}, {}, "127.0.0.1"))
    return result if isinstance(result, tuple) else (result, 200)


def test_series_details_use_the_alternative_server_without_moving_playback(data, monkeypatch):
    store(provider(jellyfin_url="http://backup.example"))
    opened = series_api(monkeypatch, {"old.example": 403})
    result, status = series_details()
    assert status == 200 and result["seasons"][0]["episodes"][0]["name"] == "Pilot"
    assert opened == ["http://old.example|old", "http://backup.example|old"]
    assert iptv_servers.candidates(iptv.get_provider("p1"))[0] == "http://old.example"


def test_series_details_continue_with_the_renewal_when_the_subscription_expired(data, monkeypatch):
    store(provider(accesses=[access(5)]))
    answers(monkeypatch, {"old": EXPIRED, "new": ACTIVE})
    opened = series_api(monkeypatch, {"username=old": 403})
    assert series_details()[1] == 200
    assert opened == ["http://old.example|old", "http://new.example|new"]


@pytest.mark.parametrize("reply, account, message", [
    (403, EXPIRED, "The IPTV provider reports this subscription as expired"),
    (401, REJECTED, "The IPTV provider rejects the account credentials"),
    (403, ACTIVE, "Series details could not be loaded"),
    (429, EXPIRED, "Series details could not be loaded"),
    (TimeoutError(), EXPIRED, "Series details could not be loaded"),
])
def test_series_failure_names_only_a_verified_account_problem(data, monkeypatch, caplog, reply, account, message):
    store(provider(accesses=[access(5)]))
    asked = answers(monkeypatch, {"old": account, "new": TimeoutError()})
    series_api(monkeypatch, {"": reply})
    result, status = series_details()
    assert (status, result["error"]) == (502, message)
    if reply == 429 or isinstance(reply, Exception):
        assert asked == []
    else:
        assert "status=%s" % reply in caplog.text
    assert "secret" not in caplog.text and "old.example/player_api" not in caplog.text
