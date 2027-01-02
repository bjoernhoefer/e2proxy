"""Wurlitzer users: name-only login, isolated lists, gateway accounts and Jellyfin setup."""
import json
import shutil
import tarfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from conftest import http
from e2proxy import (backup, iptv, iptv_catalog, iptv_vod, jellyfin_sync, sync, sync_domains, wurlitzer,
                     wurlitzer_jellyfin, wurlitzer_users, xtream_config, xtream_gateway)
from test_wurlitzer import listener, request  # noqa: F401  (fixture)

PROVIDERS = [{"id": ident, "name": name, "username": "u", "password": "p", "jellyfin_mode": "direct",
              "jellyfin_url": "https://provider.invalid", "stream": False, "record": False}
             for ident, name in (("p1", "Example"), ("p2", "Second"))]


@pytest.fixture
def two_providers(listener, monkeypatch):  # noqa: F811
    monkeypatch.setattr(iptv, "get_providers", lambda: PROVIDERS)
    monkeypatch.setattr(iptv, "get_provider", lambda ident: next(
        (p for p in PROVIDERS if p["id"] == ident), None))
    with closing(iptv_catalog._db()) as db, db:
        db.execute("INSERT INTO items VALUES (?,?,?,?,?,?,?,?)",
                   ("p2", "movies", "2", "Second Example", "", "", "mp4", "second example"))
    return listener


def _post(server, path, data, cookie=""):
    headers = {"Content-Type": "application/json", "X-Wurlitzer": "1",
               "Origin": f"http://127.0.0.1:{server.server_port}"}
    if cookie:
        headers["Cookie"] = cookie
    status, headers, body = request(server, "POST", path, json.dumps(data), headers)
    return status, headers, json.loads(body)


def _get(server, path, cookie=""):
    status, headers, body = request(server, "GET", path, headers={"Cookie": cookie} if cookie else {})
    return status, headers, json.loads(body)


def _login(server, name):
    status, headers, data = _post(server, "/api/login", {"name": name})
    assert status == 200, data
    return headers["Set-Cookie"].split(";")[0]


def test_registry_rules_and_seven_day_sliding_cookie(two_providers):
    michael = wurlitzer_users.create("michael")
    assert (michael["movies_library"], michael["series_library"]) == ("michaels Filme", "michaels Serien")
    assert wurlitzer_users.default_library_names("Markus")[0] == "Markus' Filme"
    for bad in ("", "../x", "a/b", "x" * 41, "Michael"):
        with pytest.raises(wurlitzer_users.UserError):
            wurlitzer_users.create(bad)
    with pytest.raises(wurlitzer_users.UserError):
        wurlitzer_users.create("anna", movies_library="MICHAELS Filme")
    with pytest.raises(wurlitzer_users.UserError):
        wurlitzer_users.create("anna", provider_id="nope")

    token = wurlitzer_users.session_token(michael, now=1000)
    assert wurlitzer_users.session_user(token, now=1000 + 7 * 86400 - 1)["id"] == michael["id"]
    assert wurlitzer_users.session_user(token, now=1000 + 7 * 86400) is None
    assert wurlitzer_users.session_user(token[:-1] + ("0" if token[-1] != "0" else "1"), now=1000) is None
    # Deactivation ends the session for good, even after reactivation.
    wurlitzer_users.update(michael["id"], {"active": False})
    assert wurlitzer_users.find_login("michael") is None
    wurlitzer_users.update(michael["id"], {"active": True})
    assert wurlitzer_users.session_user(token, now=1000) is None


def test_login_isolates_lists_and_providers(two_providers):
    server = two_providers
    status, _, data = _get(server, "/api/session")
    assert data == {"ok": True, "login_required": False, "user": None}
    wurlitzer_users.create("michael")
    wurlitzer_users.create("anna", provider_id="p2")
    assert _get(server, "/api/selected")[0] == 401
    assert _post(server, "/api/add", {"provider_id": "p1", "id": "1", "kind": "movies"})[0] == 401
    assert _post(server, "/api/login", {"name": "nobody"})[0] == 403

    status, headers, data = _post(server, "/api/login", {"name": "  MICHAEL "})
    cookie_header = headers["Set-Cookie"]
    assert status == 200 and data["user"]["name"] == "michael"
    for part in ("HttpOnly", "SameSite=Strict", "Max-Age=604800"):
        assert part in cookie_header
    michael = cookie_header.split(";")[0]
    anna = _login(server, "anna")
    # Every visit renews the cookie for another seven days.
    assert "Max-Age=604800" in request(server, "GET", "/", headers={"Cookie": michael})[1]["Set-Cookie"]

    assert [i["id"] for i in _get(server, "/api/search?q=example", michael)[2]["items"]] == ["1"]
    assert [i["id"] for i in _get(server, "/api/search?q=example", anna)[2]["items"]] == ["2"]
    assert _post(server, "/api/add", {"provider_id": "p2", "id": "2", "kind": "movies"}, michael)[0] == 404
    assert _post(server, "/api/add", {"provider_id": "p1", "id": "1", "kind": "movies"}, michael)[0] == 200

    def selected(cookie):
        return [i["id"] for i in _get(server, "/api/selected", cookie)[2]["items"]]

    assert selected(michael) == ["1"]
    assert selected(anna) == []
    assert iptv_vod.selected_titles(["p1", "p2"])["items"] == []  # shared list untouched
    assert _get(server, "/api/sync?since=0", michael)[2]["sync"] in ("not_configured", "library_missing")

    status, headers, _ = _post(server, "/api/logout", {}, michael)
    assert status == 200 and "Max-Age=0" in headers["Set-Cookie"]


def test_gateway_account_exports_only_the_own_lists(two_providers, server, monkeypatch):
    michael = wurlitzer_users.create("michael")
    monkeypatch.setattr(xtream_config, "get_settings", lambda: {
        "enabled": True, "username": "gateway", "password_hash": "unused", "provider_id": "p1",
        "max_connections": 1})
    monkeypatch.setattr(xtream_config, "verify_credentials", lambda u, p: False)
    monkeypatch.setattr(xtream_gateway.iptv, "get_providers", lambda: PROVIDERS)
    wurlitzer_users.set_fields(michael["id"], gateway_username="wz-michael",
                               gateway_password_hash=xtream_config.hash_password("s3cret"))
    with wurlitzer_users.use(michael):
        iptv_vod.select_movie(type("Req", (), {"data": {"provider_id": "p1", "id": "1", "selected": True}})())

    def api(action, password="s3cret"):
        query = {"username": "wz-michael", "password": password, "action": action}
        return http(server + "/player_api.php?" + urllib.parse.urlencode(query))

    status, body = api("get_vod_streams")
    assert status == 200 and [item["name"] for item in json.loads(body)] == ["DE - Example"]
    assert json.loads(api("get_live_streams")[1]) == []
    assert api("get_vod_streams", "wrong")[0] == 401


@pytest.mark.parametrize("link", ["added", "moved"])
@pytest.mark.parametrize("assigned, kind, location", [
    ("", "movie", "http://one.invalid/movie/u1/w1/1.mp4"),
    ("p1", "movie", "http://one.invalid/movie/u1/w1/1.mp4"),
    ("p2", "movie", "http://two.invalid/movie/u2/w2/7.mkv"),
    ("p2", "series", "http://two.invalid/series/u2/w2/72.mkv")])
def test_direct_titles_use_the_assigned_provider(two_providers, server, monkeypatch,
                                                 link, assigned, kind, location):
    """A title picked at p1 plays from p2 when the shared selection links both, in any direction."""
    from e2proxy import iptv_backup

    providers = [{**PROVIDERS[0], "username": "u1", "password": "w1", "server_url": "http://one.invalid"},
                 {**PROVIDERS[1], "username": "u2", "password": "w2", "server_url": "http://two.invalid"}]
    monkeypatch.setattr(xtream_gateway.iptv, "get_providers", lambda: providers)
    monkeypatch.setattr(xtream_gateway.iptv, "get_provider",
                        lambda ident: next((p for p in providers if p["id"] == ident), None))
    monkeypatch.setattr(xtream_gateway.iptv, "direct_base_url", lambda provider: provider["server_url"])
    monkeypatch.setattr(xtream_config, "get_settings", lambda: {
        "enabled": True, "username": "gateway", "password_hash": "unused", "provider_id": "p2",
        "max_connections": 1, "delivery": "vod_redirect"})
    with closing(iptv_vod._db(shared=True)) as db, db:
        if link == "added":
            iptv_backup.put(db, "movie", "p1", "1", {"provider": "p2", "id": "7", "extension": "mkv"})
            iptv_backup.put(db, "series", "p1", "5", {"provider": "p2", "id": "70"})
            iptv_backup.put_episodes(db, "p2", "70", [
                {"season": 1, "episode": n, "id": f"7{n}", "extension": "mkv"} for n in (1, 2)])
        else:
            db.execute("INSERT INTO movies VALUES ('p2','7','Example','mkv')")
            iptv_backup.put(db, "movie", "p2", "7", {"provider": "p1", "id": "1", "extension": "mp4"})
            iptv_backup.put(db, "series", "p2", "70", {"provider": "p1", "id": "5"})
            db.executemany("INSERT INTO episodes VALUES ('p2','70',?,'Episode',1,?,'mkv')",
                           [("71", 1), ("72", 2)])
    michael = wurlitzer_users.create("michael")
    fields = {"provider_id": assigned} if assigned else {}
    wurlitzer_users.set_fields(michael["id"], gateway_username="wz-michael", **fields,
                               gateway_password_hash=xtream_config.hash_password("s3cret"))
    with wurlitzer_users.use(michael), closing(iptv_vod._db()) as db, db:
        db.execute("INSERT INTO movies VALUES ('p1','1','Example','mp4')")
        db.execute("INSERT INTO episodes VALUES ('p1','5','52','Episode',1,2,'mp4')")
    item = {"movie": {"_provider": "p1", "_item_id": "1", "stream_id": 9, "container_extension": "mp4"},
            "series": {"_provider": "p1", "_item_id": "52", "_series_id": "5", "id": "9",
                       "container_extension": "mp4"}}[kind]
    monkeypatch.setattr(xtream_gateway, "_vod_snapshot", lambda provider: (
        [], [item] if kind == "movie" else [], [], [item] if kind == "series" else []))

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None

    with pytest.raises(urllib.error.HTTPError) as error:
        urllib.request.build_opener(NoRedirect).open(
            f"{server}/{kind}/wz-michael/s3cret/9.mp4", timeout=10)
    assert error.value.code == 302 and error.value.headers["Location"] == location


class _Jellyfin(BaseHTTPRequestHandler):
    """The parts of Jellyfin and the Xtream Library plugin that provisioning touches."""
    state = None

    def log_message(self, *args):
        pass

    def _send(self, data=None, status=200):
        body = b"" if data is None else json.dumps(data).encode()
        self.send_response(status if body else 204)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        length = int(self.headers.get("Content-Length", "0"))
        return json.loads(self.rfile.read(length)) if length else None

    def do_GET(self):
        state = self.state
        path = self.path.split("?")[0]
        if path == wurlitzer_jellyfin.PLUGIN_CONFIG_PATH:
            self._send(state["config"])
        elif path == "/Library/VirtualFolders":
            self._send(state["folders"])
        elif path == "/Users":
            self._send(state["users"])
        elif path == "/ScheduledTasks":
            self._send([])
        else:
            self._send({}, 404)

    def do_POST(self):
        state = self.state
        parsed = urllib.parse.urlsplit(self.path)
        path, query = parsed.path, dict(urllib.parse.parse_qsl(parsed.query))
        body = self._body()
        if path == wurlitzer_jellyfin.PLUGIN_CONFIG_PATH:
            state["config"] = body
        elif path == "/Library/VirtualFolders":
            state["folders"].append({"Name": query["name"], "Locations": [query["paths"]],
                                     "ItemId": f"lib{len(state['folders'])}"})
        elif path == "/Users/New":
            account = {"Id": "new-user", "Name": body["Name"], "Policy": {"EnableAllFolders": True}}
            state["users"].append(account)
            state["passwords"].append(body["Password"])
            return self._send(account)
        elif path.endswith("/Policy"):
            ident = path.split("/")[2]
            next(u for u in state["users"] if u["Id"] == ident)["Policy"] = body
        elif path != "/Library/Refresh":
            return self._send({}, 404)
        self._send()


@pytest.fixture
def jellyfin(two_providers, monkeypatch):
    _Jellyfin.state = {
        "config": {"Providers": [{"Name": "e2proxy", "Username": "gateway", "Password": "x",
                                  "LibraryPath": "/config/xtream-library", "IsEnabled": True}]},
        "folders": [{"Name": "Movies", "Locations": ["/config/xtream-library/Movies"], "ItemId": "shared"}],
        "users": [{"Id": "admin", "Name": "root", "Policy": {"IsAdministrator": True}},
                  {"Id": "kid", "Name": "kid", "Policy": {"EnableAllFolders": True}}],
        "passwords": [],
    }
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Jellyfin)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    settings = {"enabled": True, "url": f"http://127.0.0.1:{srv.server_port}", "api_key": "k" * 32}
    monkeypatch.setattr(jellyfin_sync, "_read", lambda: settings)
    monkeypatch.setattr(jellyfin_sync, "_start", lambda *a, **k: (True, "HTTP 204", "task"))
    monkeypatch.setattr(jellyfin_sync, "_wait_for_task", lambda *a: "Completed")
    monkeypatch.setattr(jellyfin_sync, "_start_and_follow", lambda s: (True, "ok"))
    monkeypatch.setattr(xtream_config, "get_settings", lambda: {
        "enabled": True, "username": "gateway", "password_hash": "unused", "provider_id": "p1",
        "max_connections": 1})
    yield _Jellyfin.state
    srv.shutdown()


def test_provisioning_creates_isolated_libraries_idempotently(jellyfin, tmp_path):
    michael = wurlitzer_users.create("michael")
    wurlitzer_jellyfin.provision(michael["id"])
    wurlitzer_jellyfin.provision(michael["id"])
    providers = jellyfin["config"]["Providers"]
    assert [p["Name"] for p in providers] == ["e2proxy", "e2proxy michael"]  # appended once
    entry = providers[1]
    assert entry["LibraryPath"].startswith("/config/e2proxy-users/michael-")
    # a re-added title must be rewritten even though the plugin snapshot still lists it
    assert entry["EnableIncrementalSync"] is False
    assert entry["Password"] != "x" and xtream_config.password_matches(
        entry["Password"], wurlitzer_users.get(michael["id"])["gateway_password_hash"])
    assert sorted(f["Name"] for f in jellyfin["folders"]) == ["Movies", "michaels Filme", "michaels Serien"]

    name, password = wurlitzer_jellyfin.assign_account(michael["id"], "new")
    assert name == "michael" and password == jellyfin["passwords"][0]
    assert password not in (tmp_path / "wurlitzer_users.json").read_text()
    policy = jellyfin["users"][-1]["Policy"]
    assert not policy["EnableAllFolders"] and len(policy["EnabledFolders"]) == 2

    preview = wurlitzer_jellyfin.restrict()
    assert preview["admins"] == ["root"] and jellyfin["users"][1]["Policy"] == {"EnableAllFolders": True}
    assert preview["changes"] == [{"user": "kid", "added": [],
                                   "removed": ["michaels Filme", "michaels Serien"]}]
    wurlitzer_jellyfin.restrict(apply=True)
    assert jellyfin["users"][1]["Policy"]["EnabledFolders"] == ["shared"]
    assert jellyfin["users"][0]["Policy"] == {"IsAdministrator": True}

    wurlitzer_users.delete(michael["id"])
    assert wurlitzer_jellyfin._disable_plugin_entry(entry["Username"]) == ""
    assert jellyfin["config"]["Providers"][1]["IsEnabled"] is False
    assert len(jellyfin["folders"]) == 3 and len(jellyfin["users"]) == 3  # kept


def test_provisioning_refuses_foreign_folders_and_names(jellyfin):
    michael = wurlitzer_users.create("michael", movies_library="Movies")
    with pytest.raises(wurlitzer_jellyfin.ProvisionError, match="already called"):
        wurlitzer_jellyfin.provision(michael["id"])
    wurlitzer_users.set_library_root("/config/xtream-library/Movies")
    anna = wurlitzer_users.create("anna")
    with pytest.raises(wurlitzer_jellyfin.ProvisionError, match="overlaps"):
        wurlitzer_jellyfin.provision(anna["id"])


def test_second_list_account_needs_livetv_confirmation(jellyfin, monkeypatch):
    jellyfin["config"].update({"EnableLiveTv": True})
    jellyfin["config"]["Providers"][0]["BaseUrl"] = "http://gateway"
    michael = wurlitzer_users.create("michael")
    started = []
    monkeypatch.setattr(wurlitzer_jellyfin, "start_provision", started.append)
    action = {"action": "provision", "id": michael["id"]}
    assert wurlitzer_jellyfin._action(action) == {"confirm": "livetv"} and started == []
    wurlitzer_jellyfin._action({**action, "accept_ungrouped_livetv": True})
    assert started == [michael["id"]]
    # Tag-restricted Jellyfin users would see no channels at all: refuse.
    jellyfin["config"]["LiveTvCategoryAsTag"] = True
    jellyfin["users"][1]["Policy"]["AllowedTags"] = ["Sport"]
    with pytest.raises(wurlitzer_jellyfin.ProvisionError, match="tags"):
        wurlitzer_jellyfin._action({**action, "accept_ungrouped_livetv": True})
    with pytest.raises(wurlitzer_jellyfin.ProvisionError, match="tags"):
        wurlitzer_jellyfin.provision(michael["id"])
    assert len(jellyfin["config"]["Providers"]) == 1
    # Once a second account exists the grouping is already gone: nothing to confirm.
    jellyfin["config"]["LiveTvCategoryAsTag"] = False
    wurlitzer_jellyfin.provision(michael["id"])
    assert wurlitzer_jellyfin._action(action) == {}


WZ_DOMAINS = ("vod", "vod_exclusions", "wz_users", "wz_vod", "wz_vod_rules")


class _Node:
    """One e2proxy node: its own data directory and sync engine."""

    def __init__(self, tmp_path, monkeypatch, name, domains=WZ_DOMAINS, mode="join"):
        self.monkeypatch, self.directory = monkeypatch, tmp_path / name
        self.directory.mkdir(exist_ok=True)
        self.engine = sync.Engine(
            name, "both", [d for d in sync_domains.default_domains() if d.name in domains],
            str(self.directory / "sync_state.json"), mode=mode, backup=lambda: None)

    def use(self):
        self.monkeypatch.setattr(iptv, "DATA_DIR", str(self.directory))
        return self

    def pull(self, source):
        source.use().engine.scan()
        document, _etag = source.engine.document("both")
        self.use()
        return self.engine.merge(source.engine.node_id, json.loads(document))

    def movies(self, name):
        user = self.use()._user(name)
        with wurlitzer_users.use(user):
            return sorted(key for key in sync_domains.vod_export() if key.startswith("movie/"))

    def add_movie(self, name, ident):
        with wurlitzer_users.use(self.use()._user(name)):
            assert sync_domains.vod_apply({f"movie/p1/{ident}": {
                "name": f"Film {ident}", "extension": "mp4", "display": "", "folders": ["movies"]}}) == []

    def _user(self, name):
        return next(u for u in wurlitzer_users.users() if u["name"].casefold() == name.casefold())


def _exchange(left, right):
    for _ in range(2):
        right.pull(left)
        left.pull(right)


def test_users_and_lists_merge_between_two_nodes(two_providers, monkeypatch, tmp_path):
    monkeypatch.setattr(iptv_vod, "load_synced_series", lambda pairs: None)
    home, cloud = (_Node(tmp_path, monkeypatch, name) for name in ("home", "cloud"))
    for node_, name, ident in ((home, "michael", "1"), (cloud, "Michael", "2")):
        node_.use()
        wurlitzer_users.create(name)
        node_.add_movie(name, ident)
    _exchange(home, cloud)
    home.use()
    ids = [u["id"] for u in wurlitzer_users.users()]
    cloud.use()
    assert len(ids) == 1 and [u["id"] for u in wurlitzer_users.users()] == ids
    assert home.movies("michael") == cloud.movies("michael") == ["movie/p1/1", "movie/p1/2"]
    assert sync_domains.vod_export().get("movie/p1/1") is None  # shared list untouched

    home.use()
    user_id = home._user("michael")["id"]
    wurlitzer_users.update(user_id, {"active": False})
    cloud.use()
    wurlitzer_users.set_fields(user_id, movies_library="Filme neu", provisioned=True)
    with wurlitzer_users.use(cloud._user("michael")):
        sync_domains.vod_exclusions_apply({"p1/9": {"seasons": [2], "episodes": []}})
    home.add_movie("michael", "3")
    _exchange(home, cloud)
    for node_ in (home, cloud):
        user = node_.use()._user("michael")
        # deactivation survives a concurrent edit of another field
        assert not user["active"] and user["movies_library"] == "Filme neu" and user["provisioned"]
        with wurlitzer_users.use(user):
            assert sync_domains.vod_exclusions_export() == {"p1/9": {"seasons": [2], "episodes": []}}
        assert node_.movies("michael") == ["movie/p1/1", "movie/p1/2", "movie/p1/3"]

    cloud.use()
    wurlitzer_users.delete(user_id)
    _exchange(cloud, home)
    for node_ in (home, cloud):
        node_.use()
        assert wurlitzer_users.users() == []
        assert not (node_.directory / wurlitzer_users.store_name(user_id)).exists()


def test_older_peer_and_rollback_keep_user_lists(two_providers, monkeypatch, tmp_path):
    monkeypatch.setattr(iptv_vod, "load_synced_series", lambda pairs: None)
    new = _Node(tmp_path, monkeypatch, "new", mode="seed")
    old = _Node(tmp_path, monkeypatch, "old", domains=("vod", "vod_exclusions"))
    new.use()
    wurlitzer_users.create("michael")
    new.add_movie("michael", "1")
    _exchange(new, old)
    assert new.movies("michael") == ["movie/p1/1"]
    # The same node rolled back to an older version and updated again keeps everything.
    rolled_back = _Node(tmp_path, monkeypatch, "new", domains=("vod", "vod_exclusions"))
    rolled_back.use().engine.scan()
    rolled_back.pull(old)
    upgraded = _Node(tmp_path, monkeypatch, "new")
    upgraded.use().engine.scan()
    upgraded.pull(old)
    assert upgraded.movies("michael") == ["movie/p1/1"]


EPISODES = [{"id": f"e{n}", "name": f"Folge {n}", "season": season, "episode": n, "extension": "mp4"}
            for n, season in ((1, 1), (2, 1), (3, 2))]


class _Request:
    def __init__(self, data):
        self.data = data


@pytest.fixture
def pair(two_providers, monkeypatch, tmp_path):
    """Two joined nodes with one user; series episodes load synchronously."""
    monkeypatch.setattr(iptv_vod, "_load_series", lambda *a: {"name": "Serie", "episodes": EPISODES})
    monkeypatch.setattr(iptv_vod, "_series_catalog_name", lambda *a: "Serie")
    monkeypatch.setattr(iptv_vod, "load_synced_series",
                        lambda pairs: [iptv_vod._refresh_series(PROVIDERS[0], series) for _, series in pairs])
    monkeypatch.setattr(iptv_vod, "_selection_changed", lambda: None)
    home, cloud = (_Node(tmp_path, monkeypatch, name) for name in ("home", "cloud"))
    for node_ in (home, cloud):
        node_.use()
        with closing(iptv_catalog._db()) as db, db:
            db.execute("INSERT OR IGNORE INTO items VALUES (?,?,?,?,?,?,?,?)",
                       ("p1", "movies", "1", "Film", "", "", "mp4", "film"))
    home.use()
    wurlitzer_users.create("michael")
    _exchange(home, cloud)
    return home, cloud


def _call(node_, handler, **data):
    with wurlitzer_users.use(node_.use()._user("michael")):
        result = handler(_Request({"provider_id": "p1", **data}))
    assert not isinstance(result, tuple), result


def _movie(node_, selected):
    _call(node_, iptv_vod.select_movie, id="1", selected=selected)


def _add(node_, mode="custom", seasons=(), episodes=()):
    _call(node_, iptv_vod.select_series, id="7", mode=mode, additive=True,
          seasons=list(seasons), episodes=list(episodes))


def _remove(node_, scope, target=None):
    with wurlitzer_users.use(node_.use()._user("michael")):
        revision = iptv_vod.managed_series("p1", "7")["revision"]
    _call(node_, iptv_vod.remove_series_items, id="7", scope=scope, target=target, revision=revision)


def _episodes(node_):
    with wurlitzer_users.use(node_.use()._user("michael")), closing(iptv_vod._db()) as db:
        return sorted(row[0] for row in db.execute("SELECT episode_id FROM episodes"))


def _both(nodes, check, expected):
    _exchange(*nodes)
    assert [check(node_) for node_ in nodes] == [expected, expected]


def _films(node_):
    return node_.movies("michael")


@pytest.mark.parametrize("actor", [0, 1])
def test_removed_and_readded_selections_replicate(pair, actor):
    first, second = pair[actor], pair[1 - actor]
    film = ["movie/p1/1"]
    _movie(first, True)
    _both(pair, _films, film)
    _movie(first, False)                       # the peer still has the old selection
    _both(pair, _films, [])
    _movie(second, True)
    _both(pair, _films, film)
    _movie(first, False)
    first.use().engine.scan()
    _movie(first, True)                        # removed and added again before the next sync
    _both(pair, _films, film)

    _add(first, mode="all")
    _both(pair, _episodes, ["e1", "e2", "e3"])
    _remove(first, "episode", "e1")
    _both(pair, _episodes, ["e2", "e3"])
    _add(second, episodes=["e1"])
    _both(pair, _episodes, ["e1", "e2", "e3"])
    _remove(second, "season", 1)
    _both(pair, _episodes, ["e3"])
    _add(first, seasons=[1])
    _both(pair, _episodes, ["e1", "e2", "e3"])
    _remove(first, "series")
    _both(pair, _episodes, [])
    _add(second, mode="all")
    _both(pair, _episodes, ["e1", "e2", "e3"])


@pytest.mark.parametrize("actor", [0, 1])
@pytest.mark.parametrize("start, mine, theirs, expected", [
    # a re-add must survive a concurrent removal of another episode
    (("all", "e1"), ("add", "e1"), ("remove", "e2"), ["e1", "e3"]),
    # two nodes adding or removing different episodes keep both changes
    (("e1",), ("add", "e2"), ("add", "e3"), ["e1", "e2", "e3"]),
    (("all",), ("remove", "e1"), ("remove", "e2"), ["e3"]),
    (("e1",), ("add", "e2"), ("remove", "e1"), ["e2"]),
    # switching to the whole series survives a concurrent episode edit
    (("e1",), ("all", None), ("add", "e2"), ["e1", "e2", "e3"]),
    (("all",), ("season", 1), ("remove", "e3"), []),
    # removing the whole series wins over a concurrently added episode
    (("e1",), ("series", None), ("add", "e2"), []),
])
def test_concurrent_series_edits_converge(pair, actor, start, mine, theirs, expected):
    first, second = pair[actor], pair[1 - actor]
    if start[0] == "all":
        _add(first, mode="all")
        for episode in start[1:]:
            _remove(first, "episode", episode)
    else:
        _add(first, episodes=start)
    _exchange(*pair)
    for node_, (action, value) in ((first, mine), (second, theirs)):
        if action == "add":
            _add(node_, episodes=[value])
        elif action == "all":
            _add(node_, mode="all")
        elif action == "series":
            _remove(node_, "series")
        elif action == "season":
            _remove(node_, "season", value)
        else:
            _remove(node_, "episode", value)
        node_.use().engine.scan()
    _both(pair, _episodes, expected)
    _both(pair, _episodes, expected)          # stable, no ping-pong
    assert [first.pull(second)["failed"], second.pull(first)["failed"]] == [0, 0]  # nothing retries forever


@pytest.mark.parametrize("actor", [0, 1])
def test_concurrent_movie_remove_and_readd_converge(pair, actor):
    first, second = pair[actor], pair[1 - actor]
    _movie(first, True)
    _exchange(*pair)
    _movie(first, False)
    first.use().engine.scan()
    _movie(first, True)
    first.use().engine.scan()
    _movie(second, False)                      # the later change wins
    second.use().engine.scan()
    _both(pair, _films, [])


def test_removals_during_a_rollback_apply_after_the_upgrade(pair, tmp_path, monkeypatch):
    home, cloud = pair
    _movie(home, True)
    _add(home, mode="all")
    _exchange(home, cloud)
    rolled_back = _Node(tmp_path, monkeypatch, "cloud", domains=("vod", "vod_exclusions"))
    _movie(home, False)
    _remove(home, "episode", "e1")
    rolled_back.pull(home)
    upgraded = _Node(tmp_path, monkeypatch, "cloud")
    _both((home, upgraded), _films, [])
    _both((home, upgraded), _episodes, ["e2", "e3"])
    _add(upgraded, episodes=["e1"])
    _both((home, upgraded), _episodes, ["e1", "e2", "e3"])


def test_series_mode_all_survives_a_concurrent_change_of_the_same_entry():
    older, newer = ({"name": name, "mode": mode} for name, mode in (("Old", "all"), ("New", "custom")))
    assert sync_domains.wz_vod_merge("u/series/p1/7", newer, older) == {"name": "New", "mode": "all"}
    assert sync_domains.wz_vod_merge("u/series/p1/7", None, older) is NotImplemented


def test_synced_series_load_into_the_users_list(two_providers, monkeypatch):
    michael = wurlitzer_users.create("michael")
    seen = []
    monkeypatch.setattr(iptv_vod, "_refresh_series", lambda *a: seen.append(iptv_vod._store.get()))
    monkeypatch.setattr(iptv_vod, "_providers", lambda: {"p1": PROVIDERS[0]})
    with wurlitzer_users.use(michael):
        iptv_vod.load_synced_series([("p1", "5")])
    for thread in threading.enumerate():
        if thread.name == "iptv-vod-sync":
            thread.join(5)
    assert seen == [wurlitzer_users.store_name(michael["id"])]


def test_admin_api_is_private_and_same_origin(server, two_providers):
    url = server + "/api/wurlitzer/users"
    status, body = http(url, "POST", {"action": "create", "name": "michael"})
    assert status == 200 and json.loads(body)["ok"]
    data = json.loads(http(url)[1])
    assert data["users"][0]["effective_provider"] == "p1" and "gateway_password_hash" not in data["users"][0]
    import urllib.request

    bad = urllib.request.Request(url, data=b'{"action":"delete"}', headers={
        "Content-Type": "application/json", "Origin": "http://evil.example"})
    with pytest.raises(urllib.error.HTTPError) as error:
        urllib.request.urlopen(bad, timeout=5)
    assert error.value.code == 403


def test_backup_contains_user_lists(two_providers, monkeypatch, tmp_path):
    michael = wurlitzer_users.create("michael")
    with wurlitzer_users.use(michael):
        iptv_vod.selected_titles(["p1"])  # creates the personal database
    monkeypatch.setattr(backup, "DATA_DIR", str(tmp_path))
    entry = backup.create(encrypt=False)
    path = next(tmp_path.rglob(entry["name"]))
    with tarfile.open(path) as archive:
        names = archive.getnames()
    assert any(n.endswith("wurlitzer_users.json") for n in names)
    assert any(n.endswith(f"wurlitzer_users/{michael['id']}.sqlite3") for n in names)


@pytest.mark.parametrize("mobile", [False, True])
def test_login_and_logout_in_browser(two_providers, mobile, tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    chrome = (shutil.which("google-chrome") or shutil.which("chromium") or
              "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    if not shutil.os.path.exists(chrome):
        pytest.skip("No Chrome")
    wurlitzer_users.create("michael")
    viewport = {"width": 390, "height": 844} if mobile else {"width": 1200, "height": 800}
    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=chrome, headless=True, args=["--no-sandbox"])
        context = browser.new_context(viewport=viewport, locale="de-DE")
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"http://127.0.0.1:{two_providers.server_port}/")
        page.locator("#name").fill("michael")
        page.locator("#login-submit").click()
        page.locator("#who").filter(has_text="michael").wait_for()
        cookie = context.cookies()[0]
        assert cookie["name"] == wurlitzer_users.COOKIE and cookie["httpOnly"]
        page.locator("#query").fill("example")
        page.locator("#submit").click()
        page.get_by_text("DE - Example").first.wait_for()
        page.screenshot(path=str(tmp_path / "user.png"), full_page=True)
        page.reload()
        page.locator("#who").filter(has_text="michael").wait_for()
        page.locator("#logout").click()
        page.locator("#name").wait_for()
        assert page.locator("#search").is_hidden()
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        browser.close()
        assert errors == []


def test_livetv_confirmation_in_browser(server, jellyfin, monkeypatch):
    playwright = pytest.importorskip("playwright.sync_api")
    chrome = (shutil.which("google-chrome") or shutil.which("chromium") or
              "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    if not shutil.os.path.exists(chrome):
        pytest.skip("No Chrome")
    jellyfin["config"].update({"EnableLiveTv": True})
    jellyfin["config"]["Providers"][0]["BaseUrl"] = "http://gateway"
    wurlitzer_users.create("michael")
    started = []
    monkeypatch.setattr(wurlitzer_jellyfin, "start_provision", started.append)
    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=chrome, headless=True, args=["--no-sandbox"])
        page = browser.new_page()
        page.add_init_script("localStorage.setItem('e2proxy-lang','en')")
        dialogs = []
        page.on("dialog", lambda d: (dialogs.append(d.message),
                                     d.accept() if len(dialogs) > 1 else d.dismiss()))
        page.goto(server + "/settings")
        page.locator("button.tab-btn", has_text="Wurlitzer").click()
        row = page.locator("#wzu-list details", has_text="michael")
        row.locator("summary").click()
        button = row.get_by_role("button", name="Create Jellyfin libraries")
        button.click()
        page.wait_for_timeout(1000)
        assert dialogs and "group" in dialogs[0] and started == []
        if not button.is_visible():
            row.locator("summary").click()
        button.click()
        page.wait_for_timeout(1000)
        browser.close()
    assert len(started) == 1


def test_settings_cards_in_browser(server, two_providers, tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    chrome = (shutil.which("google-chrome") or shutil.which("chromium") or
              "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    if not shutil.os.path.exists(chrome):
        pytest.skip("No Chrome")
    assert wurlitzer and iptv_vod  # listener modules registered their routes
    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=chrome, headless=True, args=["--no-sandbox"])
        page = browser.new_page()
        page.add_init_script("localStorage.setItem('e2proxy-lang','en')")
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(server + "/settings")
        page.locator("button.tab-btn", has_text="Wurlitzer").click()
        page.locator("#wzu-name").fill("michael")
        page.locator("#wzu-add button[type=submit]").click()
        row = page.locator("#wzu-list details", has_text="michael")
        row.wait_for()
        row.locator("summary").click()
        assert row.get_by_label("Movie library name").input_value() == "michaels Filme"
        page.screenshot(path=str(tmp_path / "settings.png"), full_page=True)
        page.goto(server + "/iptv?tab=settings")
        page.locator("#wz-sources select").wait_for()
        page.locator("#wz-sources select").select_option("p2")
        page.locator("#wzs-result", has_text="Saved").wait_for()
        browser.close()
        assert errors == []
    assert wurlitzer_users.users()[0]["provider_id"] == "p2"
