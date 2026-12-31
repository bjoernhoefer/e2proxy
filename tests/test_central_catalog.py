"""One shared IPTV catalogue for several nodes and the synced VOD selection (v11.0)."""
import http.server as http_server
import json
import sqlite3
import threading
from contextlib import closing

import pytest

from e2proxy import (central_catalog, channels, extensions, favorites, iptv, iptv_adopt, iptv_catalog,
                     iptv_vod, jellyfin_sync, node, peer_relay, source_policy, sync_domains, unified_channels)

assert channels  # registers /api/channel-search
TOKEN = "c" * 40
PROVIDER = {"id": "p1", "name": "Anbieter", "stream": True, "record": False, "url": "http://tv.example",
            "urls": ["http://tv.example"], "jellyfin_url": "", "username": "user-secret",
            "password": "pass-secret", "expires": ""}
ROWS = [("live", "1", "DE: Sender Eins", "Deutsch", "eins.de", ""),
        ("live", "2", "DE: Sender Zwei", "Deutsch", "zwei.de", ""),
        ("movies", "10", "Ein Film", "Kino", "", "mkv"), ("movies", "11", "Zweiter Film", "Kino", "", "mp4"),
        ("series", "20", "Eine Serie", "Serien", "", "")]


class Handler(http_server.BaseHTTPRequestHandler):
    """The other node: the real routes, run on its own data directory."""

    def do_GET(self):
        srv = self.server
        self._send({"id": srv.peer_id, "role": srv.role, "capabilities": srv.capabilities}, 200)

    def do_POST(self):
        srv = self.server
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        body = json.loads(raw)
        srv.requests.append(raw.decode())
        if srv.legacy:
            return self._send({"error": "Not found"}, 404)
        with srv.enter():
            answer = extensions.resolve("POST", self.path)(
                extensions.Request("POST", self.path, {}, body, "127.0.0.1", self.headers))
        answer, status = answer if isinstance(answer, tuple) else (answer, 200)
        self._send(answer, status)

    def _send(self, answer, status):
        data = json.dumps(answer).encode()
        self.server.answers.append(data.decode())
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class Site:
    """Data directory of one node; entering it points all modules there."""

    def __init__(self, path):
        self.path = path
        path.mkdir()

    def __enter__(self):
        self.saved = (iptv.DATA_DIR, iptv.SETTINGS_FILE, node.DATA_DIR, favorites.FAVORITES_FILE)
        self.use()

    def use(self):
        self._set(str(self.path), str(self.path / "iptv.json"), str(self.path),
                  str(self.path / "favorites.json"))

    def _set(self, data, settings, node_dir, favs):
        iptv.DATA_DIR, iptv.SETTINGS_FILE, node.DATA_DIR, favorites.FAVORITES_FILE = data, settings, node_dir, favs
        node._cache.update(mtime=None, data=None)

    def __exit__(self, *exc):
        self._set(*self.saved)


def configure(role, peers=(), **extra):
    data = node.validate({"id": extra.pop("ident", "wien"), "site": "", "role": role, "sites": {},
                          "peers": [{"id": srv.peer_id, "site": "", "url": f"http://127.0.0.1:{srv.server_port}"}
                                    for srv in peers], **extra})
    data["token"] = TOKEN
    node._write(data)


def fill(rows=ROWS):
    with closing(iptv_catalog._db()) as db, db:
        db.execute("DELETE FROM items")
        db.executemany("INSERT INTO items VALUES ('p1',?,?,?,?,?,?,?)",
                       [(*row, iptv_catalog._normalize(row[2])) for row in rows])


@pytest.fixture
def sites(monkeypatch, tmp_path):
    monkeypatch.delenv("E2PROXY_NODE_TOKEN", raising=False)
    for module, name in ((iptv, "DATA_DIR"), (iptv, "SETTINGS_FILE"), (node, "DATA_DIR"),
                         (favorites, "FAVORITES_FILE"), (source_policy, "DATA_DIR")):
        monkeypatch.setattr(module, name, str(tmp_path / "unused"))  # restored after the test
    monkeypatch.setattr(central_catalog, "schedule", lambda: None)
    monkeypatch.setattr(jellyfin_sync, "notify", lambda *a, **k: None)
    monkeypatch.setattr(iptv_vod, "_notify_plex", lambda settings: None)
    monkeypatch.setattr(unified_channels, "schedule_epg_refresh", lambda: None)
    peer_relay._roles.clear()
    servers = []

    def peer(peer_id="vm", role="iptv", rows=ROWS, **settings):
        site = Site(tmp_path / peer_id)
        srv = http_server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        srv.peer_id, srv.role, srv.enter, srv.legacy = peer_id, role, lambda: site, False
        srv.capabilities, srv.requests, srv.answers = [node.CATALOG_CAPABILITY], [], []
        with site:
            iptv._write([PROVIDER])
            configure(role, ident=peer_id, **settings)
            fill(rows)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        return srv

    Site(tmp_path / "wien").use()
    iptv._write([PROVIDER])
    yield peer
    for srv in servers:
        srv.shutdown()
        srv.server_close()
    peer_relay._roles.clear()
    node._cache.update(mtime=None, data=None)


def ask(method, path, **values):
    query, body = (values, {}) if method == "GET" else ({}, values)
    request = extensions.Request(method, path, query, body, "127.0.0.1", {})
    result = extensions.resolve(method, path)(request)
    return result if isinstance(result, tuple) else (result, 200)


def search(q="", kind="movies"):
    return ask("GET", "/api/iptv/catalog", id="p1", kind=kind, q=q)


def names(answer):
    return [item["name"] for item in answer[0]["items"]]


def test_wurlitzer_search_orders_and_filters_before_pagination(sites):
    rows = [
        ("movies", "1", "Other Film", "", "", "mp4"),
        ("series", "2", "DE - Film Serie", "", "", ""),
        ("movies", "3", "4K-DE - Film", "", "", "mp4"),
        ("movies", "4", "4K-DE - Film sample", "", "", "mp4"),
    ]
    fill(rows)
    prefixes = ["4K-DE -", "DE -"]
    first = iptv_catalog.search_vod(["p1"], "film", prefixes, ["SAMPLE"], 1, 0)
    second = iptv_catalog.search_vod(["p1"], "film", prefixes, ["SAMPLE"], 1, 1)
    assert first["items"][0]["id"] == "3" and first["more"]
    assert second["items"][0]["id"] == "2" and second["more"]
    assert iptv_catalog.search_vod(["p1"], "film", prefixes, ["sample"], 1, 2)["items"][0]["id"] == "1"


def test_wurlitzer_search_queries_central_owner(sites):
    server = sites()
    configure("both", peers=[server], catalog_owner="vm")
    answer = iptv_catalog.search_vod(["p1"], "film", ["DE -"], [], 50, 0)
    assert [item["name"] for item in answer["items"]] == ["Ein Film", "Zweiter Film"]
    assert any("wurlitzer_search" in request for request in server.requests)


def test_wurlitzer_search_without_preferred_prefixes(sites):
    fill()
    answer = iptv_catalog.search_vod(["p1"], "film", [], [], 50, 0)
    assert [item["name"] for item in answer["items"]] == ["Ein Film", "Zweiter Film"]


def test_wurlitzer_search_reports_pagination_limit(sites):
    rows = [("movies", str(i), f"Film {i:05d}", "", "", "mp4") for i in range(10002)]
    fill(rows)
    answer = iptv_catalog.search_vod(["p1"], "film", [], [], 1, 10000)
    assert len(answer["items"]) == 1
    assert answer["truncated"] and not answer["more"]


def test_wurlitzer_search_times_out_without_partial_results(sites, monkeypatch):
    rows = [("movies", str(i), f"Film {i}", "", "", "mp4") for i in range(500)]
    fill(rows)
    monkeypatch.setattr(iptv_catalog, "VOD_SEARCH_TIMEOUT", -1)
    with pytest.raises(sqlite3.OperationalError, match="interrupted"):
        iptv_catalog.search_vod(["p1"], "film", [], [], 30, 0)


@pytest.mark.parametrize("query,limit,offset", [("", 50, 0), ("film", 51, 0),
                                               ("film", 50, -1), ("x" * 101, 50, 0)])
def test_wurlitzer_search_rejects_unbounded_inputs(sites, query, limit, offset):
    with pytest.raises(ValueError):
        iptv_catalog.search_vod(["p1"], query, [], [], limit, offset)


def test_single_node_asks_nobody(sites, monkeypatch):
    fill()
    monkeypatch.setattr(central_catalog, "_post", lambda *a: pytest.fail("network"))
    assert central_catalog.owner() is None and central_catalog.known_owner_id() == node.settings()["id"]
    assert names(search()) == ["Ein Film", "Zweiter Film"] and "central" not in search()[0]
    assert central_catalog.fetch_selected() is None


def test_auto_uses_the_only_pure_iptv_node(sites):
    vm = sites()
    configure("both", [vm])
    fill([("movies", "99", "Alter Film", "Kino", "", "mkv")])
    answer = search()
    assert names(answer) == ["Ein Film", "Zweiter Film"] and answer[0]["central"] == "vm"
    assert names(search("zweiter")) == ["Zweiter Film"]
    assert central_catalog.known_owner_id() == "vm"
    channels = ask("GET", "/api/channel-search", q="sender")[0]["items"]
    assert [item["name"] for item in channels] == ["DE: Sender Eins", "DE: Sender Zwei"]
    assert len(ask("GET", "/api/iptv/bouquets", id="p1")[0]["bouquets"]) == 1
    exchanged = "".join(vm.requests + vm.answers)
    assert "secret" not in exchanged and "tv.example" not in exchanged


@pytest.mark.parametrize("roles", [("both",), ("iptv", "iptv"), ("sat",)])
def test_auto_keeps_the_own_catalogue_without_one_clear_owner(sites, roles):
    configure("both", [sites(f"n{index}", role) for index, role in enumerate(roles)])
    fill([("movies", "99", "Eigener Film", "Kino", "", "mkv")])
    assert names(search()) == ["Eigener Film"]


def test_outage_is_reported_and_never_answered_from_the_old_catalogue(sites):
    vm = sites()
    configure("both", [vm])
    fill([("movies", "99", "Alter Film", "Kino", "", "mkv")])
    assert search()[1] == 200
    vm.shutdown()
    vm.server_close()
    peer_relay._roles.clear()
    answer, status = search()
    assert (status, answer["reason"], answer["node"]) == (503, "central_unreachable", "vm")
    assert ask("GET", "/api/channel-search", q="sender")[0]["reason"] == "central_unreachable"
    assert ask("POST", "/api/iptv/catalog/update", id="p1")[0]["reason"] == "central_unreachable"


@pytest.mark.parametrize("prepare, reason", [
    (lambda srv: setattr(srv, "legacy", True), "central_unsupported"),
    (lambda srv: _in(srv, lambda: node._write(node.settings() | {"role": "sat"})), "central_not_owner"),
    (lambda srv: _in(srv, lambda: iptv._write([])), "central_provider_missing"),
    (lambda srv: _in(srv, lambda: fill([])), "central_empty"),
])
def test_owner_refusals_have_a_reason(sites, prepare, reason):
    vm = sites()
    configure("both", [vm], iptv_catalog="peer:vm")
    prepare(vm)
    answer, status = search()
    assert status >= 400 and answer["reason"] == reason and answer["node"] == "vm"


def _in(srv, action):
    with srv.enter():
        action()


def test_owner_requires_the_peer_token(sites):
    vm = sites()
    configure("both", [vm], iptv_catalog="peer:vm")
    data = node.settings() | {"token": "x" * 40}
    node._write(data)
    assert search()[0]["reason"] == "central_unauthorized"


def test_selection_stays_usable_without_the_owner(sites):
    vm = sites()
    configure("both", [vm])
    assert ask("POST", "/api/iptv/plex/movie", provider_id="p1", id="10", selected=True)[1] == 200
    favorites.save_favorites([{"ref": "iptv:p1:2", "name": "Zwei"}])
    central_catalog.fetch_selected()
    with closing(iptv_catalog._db()) as db:
        assert db.execute("SELECT kind,item_id,epg_id FROM items ORDER BY kind").fetchall() == [
            ("live", "2", "zwei.de"), ("movies", "10", "")]
        assert iptv_catalog.imported_kinds(db, "p1") == []
    assert iptv_catalog.item_extensions("p1", "movies", ["10", "11"]) == {"10": "mkv", "11": "mp4"}
    assert iptv_adopt._selected("p1")
    vm.shutdown()
    vm.server_close()
    assert ask("POST", "/api/iptv/plex/movie", provider_id="p1", id="11", selected=True)[0]["reason"] == \
        "central_unreachable"
    assert ask("POST", "/api/iptv/plex/movie", provider_id="p1", id="10", selected=False)[1] == 200


def test_prune_needs_confirmation_and_a_complete_owner(sites):
    vm = sites(rows=ROWS[:2])
    configure("both", [vm], iptv_catalog="own")
    fill()
    assert ask("POST", "/api/iptv/plex/movie", provider_id="p1", id="10", selected=True)[1] == 200
    assert ask("POST", "/api/node/catalog/prune", confirm=True)[1] == 409
    configure("both", [vm])
    assert ask("POST", "/api/node/catalog/prune")[1] == 400
    assert ask("POST", "/api/node/catalog/prune", confirm=True)[0]["names"] == ["Anbieter"]
    _in(vm, fill)
    assert ask("GET", "/api/node/catalog/state")[0]["surplus"] == 4
    assert ask("POST", "/api/node/catalog/prune", confirm=True)[0] == {"ok": True, "removed": 4}
    state = ask("GET", "/api/node/catalog/state")[0]
    assert (state["owner"], state["surplus"], state["candidates"]) == ("vm", 0, ["vm"])
    assert state["providers"][0]["counts"] == {"live": 2, "movies": 2, "series": 1}


def test_only_the_owner_refreshes_at_night(sites, monkeypatch):
    vm = sites()
    configure("both", [vm])
    started = []
    monkeypatch.setattr(iptv_catalog, "_start_combined_refresh", lambda *a, **k: started.append(a) or {"ok": True})
    monkeypatch.setattr(iptv_catalog, "_refresh_window", lambda *a: True, raising=False)
    monkeypatch.setattr(node, "check_peers", lambda: pytest.fail("a client must not ask further"))
    iptv_catalog._scheduled_refresh()
    assert started == []


def test_unknown_catalogue_node_is_rejected(sites):
    configure("both")
    answer, status = ask("POST", "/api/node/settings", id="wien", site="", role="both", peers=[], sites={},
                         iptv_catalog="peer:nobody")
    assert status == 400 and "catalogue" in answer["error"]


# ── VOD selection as sync domain ─────────────────────────────

SERIES = {"name": "Eine Serie", "mode": "custom", "seasons": [1], "episodes": ["e9"],
          "display": "Meine Serie", "folders": ["kids"]}


@pytest.fixture
def loaded(monkeypatch):
    calls = []
    monkeypatch.setattr(iptv_vod, "load_synced_series", calls.extend)
    return calls


def test_vod_selection_roundtrip(sites, loaded):
    changes = {"folder/kids": {"kind": "series", "name": "Kinder", "position": 3},
               "movie/p1/10": {"name": "Ein Film", "extension": "mkv", "display": "", "folders": ["movies"]},
               "series/p1/20": SERIES}
    assert sync_domains.vod_apply(changes) == []
    exported = sync_domains.vod_export()
    assert {key: exported[key] for key in changes} == changes
    assert set(exported) - set(changes) == {"folder/movies", "folder/series"}
    assert loaded == [("p1", "20")]
    loaded.clear()
    assert sync_domains.vod_apply({"series/p1/20": {**SERIES, "display": ""}}) == [] and loaded == []

    assert sync_domains.vod_apply({"folder/kids": None}) == []
    assert sync_domains.vod_export()["series/p1/20"]["folders"] == ["series"]
    assert sync_domains.vod_apply({"series/p1/20": None, "movie/p1/10": None}) == []
    assert set(sync_domains.vod_export()) == {"folder/movies", "folder/series"}


def test_vod_changed_rule_drops_deselected_episodes(sites, loaded):
    sync_domains.vod_apply({"series/p1/20": {**SERIES, "mode": "all", "seasons": [], "episodes": []}})
    with closing(iptv_vod._db()) as db, db:
        db.executemany("INSERT INTO episodes VALUES ('p1','20',?,?,?,1,'mkv')",
                       [("e1", "A", 1), ("e5", "B", 2), ("e9", "C", 3)])
    sync_domains.vod_apply({"series/p1/20": SERIES})
    with closing(iptv_vod._db()) as db:
        assert [row[0] for row in db.execute("SELECT episode_id FROM episodes ORDER BY 1")] == ["e1", "e9"]


@pytest.mark.parametrize("item, value", [
    ("folder/movies", None), ("folder/movies", {"kind": "series", "name": "X", "position": 0}),
    ("folder/x", {"kind": "movie", "name": "", "position": 0}),
    ("movie/p1/../x", {"name": "A", "extension": "mkv", "display": "", "folders": []}),
    ("movie/p1/1", {"name": "A", "extension": "m/v", "display": "", "folders": []}),
    ("movie/p1/1", {"name": "A", "extension": "mkv", "display": "a/b", "folders": []}),
    ("series/p1/1", {**SERIES, "episodes": [1]}), ("series/p1/1", {**SERIES, "mode": "none"}),
    ("other/p1/1", None),
])
def test_vod_rejects_invalid_peer_data(sites, loaded, item, value):
    before = sync_domains.vod_export()
    assert sync_domains.vod_apply({item: value}) == [item]
    assert sync_domains.vod_export() == before


def test_older_owner_catalogue_never_drops_a_selected_channel(sites):
    vm = sites(rows=ROWS[:1])
    configure("both", [vm])
    fill(ROWS)
    favorites.save_favorites([{"ref": "iptv:p1:1", "name": "Eins"}, {"ref": "iptv:p1:2", "name": "Zwei"}])
    central_catalog.fetch_selected()
    assert iptv_catalog.get_live_item("p1", "2")["name"] == "DE: Sender Zwei"


def test_first_vod_join_merges_and_converges_in_any_order():
    default = {"kind": "series", "name": "Series", "position": 0}
    custom = {**default, "name": "Serien", "position": 2}
    plain = {**SERIES, "display": "", "folders": ["series"], "mode": "custom", "seasons": [1], "episodes": []}
    edited = {**plain, "display": "Eigener Name", "folders": ["kids"], "seasons": [2], "episodes": ["e9"]}
    for item, left, right, wanted in (
            ("folder/series", default, custom, {**custom, "position": 0}),
            ("series/p1/20", plain, edited, {**edited, "seasons": [1, 2]}),
            ("series/p1/20", {**plain, "mode": "all", "seasons": []}, edited,
             {**edited, "mode": "all", "seasons": [], "episodes": ["e9"]})):
        assert sync_domains.vod_join(item, left, right) == sync_domains.vod_join(item, right, left) \
            == (wanted, False)
        assert sync_domains.vod_join(item, wanted, right)[0] == wanted
    other = {**edited, "display": "Anderer Name"}
    assert sync_domains.vod_join("series/p1/20", edited, other)[1] is True
    assert sync_domains.vod_join("series/p1/20", edited, {"name": 1}) is None


def test_exported_titles_are_always_accepted_by_peers(sites, loaded):
    with closing(iptv_vod._db()) as db, db:
        db.execute("INSERT INTO movies VALUES ('p1','10',?,'mkv')", ("Ein\tFilm\n2" + "x" * 2000,))
    value = sync_domains.vod_export()["movie/p1/10"]
    assert value["name"].startswith("Ein Film 2") and sync_domains._valid_vod_item("movie", value)
