"""Plex VOD selection, the /iptv/plexfs/ virtual tree and bounded provider streaming."""
import html.parser
import http.server
import json
import re
import sqlite3
import threading
import time
import urllib.parse
import urllib.request

import pytest

from conftest import http as http_request

MEDIA = b"0123456789"


def test_vod_folder_migration_and_bounded_provider_snapshot(monkeypatch, tmp_path):
    from e2proxy import iptv, iptv_vod
    monkeypatch.setattr(iptv, "DATA_DIR", str(tmp_path))
    with sqlite3.connect(tmp_path / "iptv_plex.sqlite3") as db:
        db.execute("""CREATE TABLE movies
            (provider TEXT,item_id TEXT,name TEXT,extension TEXT,PRIMARY KEY(provider,item_id))""")
        db.execute("""CREATE TABLE series_rules
            (provider TEXT,series_id TEXT,name TEXT,mode TEXT,seasons TEXT,episodes TEXT,
             PRIMARY KEY(provider,series_id))""")
        db.execute("""CREATE TABLE episodes
            (provider TEXT,series_id TEXT,episode_id TEXT,name TEXT,season INTEGER,episode INTEGER,
             extension TEXT,PRIMARY KEY(provider,series_id,episode_id))""")
        db.execute("INSERT INTO movies VALUES ('p','1','Film','mp4')")
        db.execute("INSERT INTO movies VALUES ('other','2','Other','mkv')")
        db.execute("INSERT INTO series_rules VALUES ('p','3','Show','all','[]','[]')")
        db.execute("INSERT INTO episodes VALUES ('p','3','4','Pilot',1,2,'mkv')")
    snapshot = iptv_vod.get_vod_snapshot("p")
    assert snapshot["folders"] == [
        {"id": "movies", "kind": "movie", "name": "Movies", "position": 0},
        {"id": "series", "kind": "series", "name": "Series", "position": 0}]
    assert snapshot["movies"] == [{"provider_id": "p", "id": "1", "item_id": "1",
                                   "name": "Film", "extension": "mp4", "folder_ids": ["movies"]}]
    assert snapshot["series"][0]["folder_ids"] == ["series"]
    assert snapshot["episodes"] == [{"provider_id": "p", "id": "4", "item_id": "4",
        "series_id": "3", "name": "Pilot", "extension": "mkv", "season": 1,
        "episode": 2, "folder_ids": ["series"]}]
    assert iptv_vod.get_vod_snapshot("other")["series"] == []
    with pytest.raises(ValueError):
        iptv_vod.get_vod_snapshot("../invalid")
    monkeypatch.setattr(iptv_vod, "MAX_EXPORT_FILES", 3)
    with pytest.raises(ValueError, match="row limit"):
        iptv_vod.get_vod_snapshot("p")


def test_vod_folder_management_and_assignment(server, provider):
    from e2proxy import iptv_vod
    pid = provider["id"]
    def post(path, payload):
        status, body = http_request(server + "/api/iptv/plex/" + path, "POST", payload)
        return status, json.loads(body)
    assert post("movie", {"provider_id": pid, "id": "42", "selected": True})[0] == 200
    assert post("series", {"provider_id": pid, "id": "7", "mode": "all"})[0] == 200
    status, result = post("folders", {"action": "create", "kind": "movie", "name": "<Test>"})
    assert status == 200
    folder = result["id"]
    assert post("folders", {"action": "create", "kind": "movie", "name": "<test>"})[0] == 400
    assert post("folders", {"action": "rename", "kind": "movie", "id": folder, "name": "  "})[0] == 400
    assert post("folders", {"action": "reorder", "kind": "movie", "ids": [folder, folder]})[0] == 400
    assert post("folders", {"action": "reorder", "kind": "movie", "ids": [folder, "movies"]})[0] == 200
    payload = {"kind": "movie", "provider_id": pid, "id": "42", "folder_ids": [folder]}
    assert post("folder-assignment", {**payload, "folder_ids": []})[0] == 400
    assert post("folder-assignment", {**payload, "folder_ids": ["series"]})[0] == 400
    assert post("folder-assignment", {**payload, "id": "43"})[0] == 404
    assert post("folder-assignment", payload)[0] == 200
    assert iptv_vod.get_vod_snapshot(pid)["movies"][0]["folder_ids"] == [folder]
    status, series_folder = post("folders", {"action": "create", "kind": "series", "name": "Drama"})
    assert status == 200
    series_folder = series_folder["id"]
    assert post("folder-assignment", {"kind": "series", "provider_id": pid, "id": "7",
                                     "folder_ids": ["series", series_folder]})[0] == 200
    assert post("series", {"provider_id": pid, "id": "7", "mode": "custom",
                           "seasons": [1], "episodes": []})[0] == 200
    snapshot = iptv_vod.get_vod_snapshot(pid)
    assert snapshot["series"][0]["folder_ids"] == ["series", series_folder]
    assert [episode["id"] for episode in snapshot["episodes"]] == ["101"]
    assert snapshot["episodes"][0]["folder_ids"] == ["series", series_folder]
    assert post("folders", {"action": "delete", "kind": "series", "id": series_folder})[0] == 200
    assert iptv_vod.get_vod_snapshot(pid)["series"][0]["folder_ids"] == ["series"]
    assert post("movie", {"provider_id": pid, "id": "42", "selected": True})[0] == 200
    assert iptv_vod.get_vod_snapshot(pid)["movies"][0]["folder_ids"] == [folder]
    assert post("folders", {"action": "delete", "kind": "movie", "id": "movies"})[0] == 400
    assert post("folders", {"action": "delete", "kind": "movie", "id": folder})[0] == 200
    assert iptv_vod.get_vod_snapshot(pid)["movies"][0]["folder_ids"] == ["movies"]
    assert post("movie", {"provider_id": pid, "id": "42", "selected": False})[0] == 200
    assert post("movie", {"provider_id": pid, "id": "42", "selected": True})[0] == 200
    assert iptv_vod.get_vod_snapshot(pid)["movies"][0]["folder_ids"] == ["movies"]


def test_additive_series_selection_preserves_existing_rules(server, provider):
    from e2proxy import iptv_vod

    pid = provider["id"]
    url = server + "/api/iptv/plex/series"
    base = {"provider_id": pid, "id": "7", "mode": "custom"}
    assert http_request(url, "POST", {**base, "seasons": [1], "episodes": ["102"]})[0] == 200
    assert http_request(url, "POST", {**base, "seasons": [2], "additive": True})[0] == 200
    with iptv_vod._db() as db:
        mode, seasons, episodes = db.execute(
            "SELECT mode,seasons,episodes FROM series_rules WHERE provider=? AND series_id='7'", (pid,)
        ).fetchone()
    assert mode == "custom"
    assert json.loads(seasons) == [1, 2]
    assert json.loads(episodes) == ["102"]
    assert http_request(url, "POST", {**base, "mode": "all"})[0] == 200
    assert http_request(url, "POST", {**base, "seasons": [1], "additive": True})[0] == 200
    with iptv_vod._db() as db:
        assert db.execute("SELECT mode FROM series_rules WHERE provider=? AND series_id='7'",
                          (pid,)).fetchone()[0] == "all"


def test_additive_series_selection_keeps_concurrent_seasons(server, provider):
    from concurrent.futures import ThreadPoolExecutor
    from e2proxy import iptv_vod

    pid = provider["id"]
    url = server + "/api/iptv/plex/series"
    def add(season):
        return http_request(url, "POST", {"provider_id": pid, "id": "7", "mode": "custom",
                                          "seasons": [season], "additive": True})[0]
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(add, [1, 2])) == [200, 200]
    with iptv_vod._db() as db:
        row = db.execute("SELECT seasons FROM series_rules WHERE provider=? AND series_id='7'",
                         (pid,)).fetchone()
    assert json.loads(row[0]) == [1, 2]


def test_additive_selection_keeps_episodes_missing_from_provider_response(server, provider, monkeypatch):
    from e2proxy import iptv_vod

    pid = provider["id"]
    url = server + "/api/iptv/plex/series"
    base = {"provider_id": pid, "id": "7", "mode": "custom"}
    assert http_request(url, "POST", {**base, "seasons": [1]})[0] == 200
    load = iptv_vod._load_series
    def only_second_season(provider, series_id):
        details = load(provider, series_id)
        details["episodes"] = [ep for ep in details["episodes"] if ep["season"] == 2]
        return details
    monkeypatch.setattr(iptv_vod, "_load_series", only_second_season)
    assert http_request(url, "POST", {**base, "seasons": [2], "additive": True})[0] == 200
    assert {episode["id"] for episode in iptv_vod.get_vod_snapshot(pid)["episodes"]} >= {"101", "102"}


def test_hourly_xtream_refresh_only_dedicated_selected_series(monkeypatch, iptv_store):
    from e2proxy import iptv_vod, xtream_config
    with iptv_vod._db() as db, db:
        db.executemany("INSERT INTO series_rules VALUES (?,?,?,'all','[]','[]')",
                       [("p", "1", "One"), ("other", "2", "Two")])
        db.execute("INSERT INTO display_names VALUES ('p','series','1','My title')")
    fetched = []
    monkeypatch.setattr(iptv_vod, "_providers", lambda: {
        "p": {"id": "p"}, "other": {"id": "other"}})
    def load(provider, series_id):
        fetched.append((provider["id"], series_id))
        return {"name": "Updated", "episodes": [
            {"id": "101", "name": "New", "season": 1, "episode": 1, "extension": "mp4"}]}
    monkeypatch.setattr(iptv_vod, "_load_series", load)
    settings = {"enabled": False, "provider_id": "p"}
    monkeypatch.setattr(xtream_config, "get_settings", lambda: settings)
    iptv_vod._refresh_xtream_series()
    assert fetched == []
    settings["enabled"] = True
    iptv_vod._refresh_xtream_series()
    deadline = time.monotonic() + 5
    while iptv_vod._refresh_status["running"] and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not iptv_vod._refresh_status["running"]
    assert fetched == [("p", "1")]
    assert [ep["id"] for ep in iptv_vod.get_vod_snapshot("p")["episodes"]] == ["101"]
    # The provider refresh updates the provider title but never the user's display name.
    assert iptv_vod.get_vod_snapshot("p")["series"][0]["name"] == "My title"
    assert iptv_vod.get_vod_snapshot("other")["episodes"] == []
    with iptv_vod._refresh_lock:
        iptv_vod._refresh_xtream_series()
    assert fetched == [("p", "1")]


def test_hourly_refresh_waits_before_first_run_and_survives_errors(monkeypatch, caplog):
    from e2proxy import iptv_vod
    events = []
    def sleep(seconds):
        events.append(seconds)
        if len(events) == 3:
            raise StopIteration
    def refresh():
        events.append("refresh")
        raise RuntimeError("test")
    monkeypatch.setattr(iptv_vod.time, "sleep", sleep)
    monkeypatch.setattr(iptv_vod, "_refresh_xtream_series", refresh)
    with pytest.raises(StopIteration):
        iptv_vod._hourly_refresh()
    assert events == [3600, "refresh", 3600]
    assert "IPTV hourly" in caplog.text


@pytest.fixture
def iptv_store(monkeypatch, tmp_path):
    from e2proxy import iptv, iptv_backup, iptv_vod
    iptv_backup._viewers.clear()
    monkeypatch.setattr(iptv, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(iptv, "SETTINGS_FILE", str(tmp_path / "iptv.json"))
    monkeypatch.setattr(iptv_vod, "_max_streams", None)
    iptv_vod._active_streams.clear()
    return tmp_path / "iptv.json"


class _Links(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.links.append(dict(attrs)["href"])


def listing(server, path):
    status, body = http_request(server + path)
    assert status == 200, (path, status)
    parser = _Links()
    parser.feed(body)
    return [link for link in parser.links if link != "../"], body


def head(url):
    with urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=5) as response:
        return response.status, response.headers


@pytest.fixture
def provider(server, iptv_store):
    """Synthetic Xtream provider; slow=True streams forever in small chunks."""
    state = {"requests": [], "slow": set(), "full": False, "failure": None, "refuse": {}, "media": {}, "series": {
        "info": {"name": "Demo Show"},
        "episodes": {
            "1": [{"id": 101, "season": 1, "episode_num": 1,
                   "title": "Pilot", "container_extension": "mp4"}],
            "2": [{"id": 102, "season": 2, "episode_num": 1,
                   "title": "Return", "container_extension": "mkv"},
                  {"id": 103, "season": 2, "episode_num": 2,
                   "title": "Finale", "container_extension": "mp4"}],
        },
    }}

    class Provider(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path == "/player_api.php":
                body = json.dumps(state["series"]).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            range_header = self.headers.get("Range")
            state["requests"].append((parsed.path, range_header))
            if state["failure"]:
                failure = state["failure"]
                self.send_response(failure if isinstance(failure, int) else 206)
                self.send_header("Content-Range", "bytes 0-0/" + ("0" if failure == "zero" else "10"))
                self.send_header("Content-Length", "1" if failure == "zero" else "0")
                self.end_headers()
                if failure == "zero":
                    self.wfile.write(b"x")
                return
            account = parsed.path.split("/")[2]
            media = state["media"].get(account, MEDIA)
            if account in state["refuse"]:
                self.send_response(state["refuse"][account])
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if state["full"]:  # Xtream answers 400 while the account's connections are in use
                self.send_response(400)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if parsed.path.rsplit("/", 1)[-1].split(".")[0] in state["slow"] and not range_header:
                self.send_response(200)
                self.send_header("Content-Length", "100000000")
                self.end_headers()
                try:
                    while True:
                        self.wfile.write(b"x" * 1024)
                        self.wfile.flush()
                        time.sleep(0.05)
                except OSError:
                    return
            if range_header:
                match = re.fullmatch(r"bytes=(\d+)-(\d*)", range_header)
                start = int(match.group(1))
                end = int(match.group(2)) if match.group(2) else len(media) - 1
                body = media[start:end + 1]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(media)}")
            else:
                body = media
                self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):
            pass

    from e2proxy import iptv_catalog
    provider_server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    threading.Thread(target=provider_server.serve_forever, daemon=True).start()
    _, response = http_request(server + "/api/iptv/providers", "POST", {
        "name": "Synthetic", "url": f"http://127.0.0.1:{provider_server.server_port}",
        "username": "demo", "password": "do-not-export",
    })
    state["id"] = json.loads(response)["provider"]["id"]
    with iptv_catalog._db() as db, db:
        for item_id, name, extension in (("42", "Demo Movie", "mp4"), ("43", "Other: Movie", "mkv")):
            db.execute("INSERT INTO items VALUES (?,?,?,?,?,?,?,?)",
                       (state["id"], "movies", item_id, name, "", "", extension, name.lower()))
        db.execute("INSERT INTO items VALUES (?,?,?,?,?,?,?,?)",
                   (state["id"], "series", "7", "Demo Show", "", "", "", "demo show"))
    yield state
    provider_server.shutdown()
    provider_server.server_close()


def _movie_url(server, name):
    links, _ = listing(server, "/iptv/plexfs/Movies/")
    folder = next(link for link in links if urllib.parse.unquote(link).startswith(name))
    files, _ = listing(server, "/iptv/plexfs/Movies/" + folder)
    return server + "/iptv/plexfs/Movies/" + folder + files[0]


@pytest.mark.parametrize("failure", [406, 429, "empty", "zero"])
def test_delivery_checks_real_bytes_reports_failure_and_recovers(server, provider, failure):
    from e2proxy import iptv_vod
    pid = provider["id"]
    assert http_request(server + "/api/iptv/plex/series", "POST", {
        "provider_id": pid, "id": "7", "mode": "all"})[0] == 200
    state = iptv_vod.get_state(None)
    assert state["series"][0]["delivery"]["pending"] == 3
    provider["failure"] = failure
    assert iptv_vod._probe_pending() == 0
    assert len(provider["requests"]) == 1
    delivery = iptv_vod.get_state(None)["series"][0]["delivery"]
    assert delivery["ready"] == 0 and delivery["pending"] == 2
    assert delivery["failures"] == [
        {"error": f"HTTP {failure}" if isinstance(failure, int) else
         "size" if failure == "zero" else failure, "count": 1}]
    assert delivery["checked"]
    assert listing(server, "/iptv/plexfs/TV/")[0] == []
    # No additional request to the failed episode during its cooldown.
    failed_request = provider["requests"][0]
    iptv_vod._probe_pending()
    assert provider["requests"].count(failed_request) == 1
    provider["failure"] = None
    with iptv_vod._db() as db, db:
        db.execute("UPDATE sizes SET checked=0")
    assert iptv_vod._probe_pending() == 3
    delivery = iptv_vod.get_state(None)["series"][0]["delivery"]
    assert delivery["ready"] == delivery["total"] == 3
    assert delivery["pending"] == 0 and delivery["failures"] == []
    assert "do-not-export" not in json.dumps(delivery)


def test_activation_rechecks_cached_movie_and_newly_selected_episodes(server, provider):
    from e2proxy import iptv_vod
    pid = provider["id"]
    iptv_vod._record_size(pid, "movie", "42", 10)
    assert http_request(server + "/api/iptv/plex/movie", "POST", {
        "provider_id": pid, "id": "42", "selected": True})[0] == 200
    assert iptv_vod.get_state(None)["movies"][0]["delivery"]["pending"] == 1
    assert iptv_vod._probe_pending() == 1
    assert http_request(server + "/api/iptv/plex/series", "POST", {
        "provider_id": pid, "id": "7", "mode": "custom", "seasons": [1]})[0] == 200
    assert iptv_vod._probe_pending() == 1
    assert http_request(server + "/api/iptv/plex/series", "POST", {
        "provider_id": pid, "id": "7", "mode": "all"})[0] == 200
    assert iptv_vod.get_state(None)["series"][0]["delivery"]["pending"] == 2
    assert iptv_vod._probe_pending() == 2
    assert len(provider["requests"]) == 4


def test_busy_slot_leaves_delivery_pending_without_provider_call(server, provider):
    from e2proxy import iptv_vod
    assert http_request(server + "/api/iptv/plex/movie", "POST", {
        "provider_id": provider["id"], "id": "42", "selected": True})[0] == 200
    token = iptv_vod._acquire(("playback",), None, 0)
    assert token is not None
    try:
        assert iptv_vod._probe_pending() == 0
        assert provider["requests"] == []
        assert iptv_vod.get_state(None)["movies"][0]["delivery"]["pending"] == 1
    finally:
        iptv_vod._release(token)


def test_legacy_zero_size_is_hidden_and_checked_again(server, provider):
    from e2proxy import iptv_vod
    pid = provider["id"]
    assert http_request(server + "/api/iptv/plex/movie", "POST", {
        "provider_id": pid, "id": "42", "selected": True})[0] == 200
    iptv_vod._record_size(pid, "movie", "42", 0)
    assert iptv_vod._build_tree()["Movies"] == {}
    assert iptv_vod.get_state(None)["pending_sizes"] == 1
    with iptv_vod._db() as db, db:
        db.execute("UPDATE sizes SET checked=0")
    assert iptv_vod._probe_pending() == 1
    assert iptv_vod.get_state(None)["movies"][0]["delivery"]["ready"] == 1


def test_plexfs_tree_sizes_head_and_range(server, provider):
    from e2proxy import iptv_vod
    pid = provider["id"]
    assert http_request(server + "/api/iptv/plex/movie", "POST", {
        "provider_id": pid, "id": "42", "selected": True})[0] == 200
    status, body = http_request(server + f"/api/iptv/plex/series?provider={pid}&id=7")
    assert status == 200
    assert [season["number"] for season in json.loads(body)["seasons"]] == [1, 2]
    assert http_request(server + "/api/iptv/plex/series", "POST", {
        "provider_id": pid, "id": "7", "mode": "custom", "seasons": [2], "episodes": []})[0] == 200

    # Unknown size: hidden from listings until probed, so Plex never indexes a sizeless file.
    assert listing(server, "/iptv/plexfs/")[0] == ["Movies/", "TV/"]
    assert listing(server, "/iptv/plexfs/Movies/")[0] == []
    assert json.loads(http_request(server + "/api/iptv/plex")[1])["pending_sizes"] == 3
    # A full account (Xtream answers 400) costs one request per round, not one per file.
    provider["full"] = True
    assert iptv_vod._probe_pending() == 0 and len(provider["requests"]) == 1
    for _ in range(2):  # let every selected file fail once
        assert iptv_vod._probe_pending() == 0
    provider["full"], provider["requests"][:] = False, []
    # Backoff: failing for 2 h, last tried 30 min ago -> waits ~90 min, not 10 min.
    now = int(time.time())
    with iptv_vod._db() as db, db:
        db.execute("UPDATE sizes SET mtime=?, checked=?", (now - 7200, now - 1800))
    assert iptv_vod._probe_pending() == 0 and provider["requests"] == []
    with iptv_vod._db() as db, db:
        db.execute("UPDATE sizes SET checked=0")  # retry interval elapsed
    assert iptv_vod._probe_pending() == 3
    assert all(range_header == "bytes=0-0" for _, range_header in provider["requests"])

    movie_url = _movie_url(server, "Demo Movie [")
    assert movie_url.endswith("%5D.mp4")
    shows, _ = listing(server, "/iptv/plexfs/TV/")
    assert len(shows) == 1 and urllib.parse.unquote(shows[0]).startswith("Demo Show [")
    seasons, _ = listing(server, "/iptv/plexfs/TV/" + shows[0])
    assert seasons == ["Season%2002/"]
    episodes, page = listing(server, "/iptv/plexfs/TV/" + shows[0] + seasons[0])
    names = [urllib.parse.unquote(link) for link in episodes]
    assert names[0].startswith("Demo Show - S02E01 - Return [") and names[0].endswith(".mkv")
    assert names[1].startswith("Demo Show - S02E02 - Finale [") and names[1].endswith(".mp4")
    assert "do-not-export" not in page and "Index of /iptv/plexfs/TV/" in page

    requests_before = len(provider["requests"])
    status, headers = head(movie_url)
    assert status == 200 and headers["Content-Length"] == "10"
    assert headers["Accept-Ranges"] == "bytes" and headers["Last-Modified"]
    assert headers["Content-Type"] == "video/mp4"
    assert len(provider["requests"]) == requests_before  # HEAD answered from the size cache

    request = urllib.request.Request(movie_url, headers={"Range": "bytes=2-5"})
    with urllib.request.urlopen(request, timeout=5) as response:
        assert response.status == 206
        assert response.headers["Content-Range"] == "bytes 2-5/10"
        assert response.read() == b"2345"
    with urllib.request.urlopen(movie_url, timeout=5) as response:
        assert response.read() == MEDIA
    request = urllib.request.Request(movie_url, headers={"Range": "bytes=0-1,4-5"})
    with pytest.raises(urllib.error.HTTPError) as error:
        urllib.request.urlopen(request, timeout=5)
    assert error.value.code == 416

    assert http_request(server + "/iptv/plexfs/Movies", "HEAD")[0] in (200, 301)
    assert http_request(server + "/iptv/plexfs/%2E%2E/")[0] == 404
    assert http_request(server + "/iptv/plexfs/Missing/")[0] == 404
    assert http_request(server + movie_url[len(server):] + "/")[0] == 404
    assert http_request(server + f"/iptv/vod/{pid}/movie/42")[0] == 404

    # Daily/manual refresh adds new episodes of selected seasons only.
    provider["series"]["episodes"]["2"].append({
        "id": 104, "season": 2, "episode_num": 3, "title": "New", "container_extension": "mp4"})
    provider["series"]["episodes"]["3"] = [{
        "id": 201, "season": 3, "episode_num": 1, "title": "Later", "container_extension": "mp4"}]
    assert http_request(server + "/api/iptv/plex/refresh", "POST", {})[0] == 200
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        refresh = json.loads(http_request(server + "/api/iptv/plex")[1])["refresh"]
        if not refresh["running"]:
            break
        time.sleep(0.02)
    assert not refresh["running"] and refresh["errors"] == 0
    assert iptv_vod._probe_pending() == 1
    assert len(listing(server, "/iptv/plexfs/TV/" + shows[0] + seasons[0])[0]) == 3
    status, response = http_request(server + "/api/iptv/plex/series", "POST", {
        "provider_id": pid, "id": "7", "mode": "all", "seasons": [], "episodes": []})
    assert status == 200 and json.loads(response)["selected_episodes"] == 5
    assert http_request(server + "/api/iptv/plex/series", "POST", {
        "provider_id": pid, "id": "7", "mode": "custom", "seasons": [], "episodes": ["999"]})[0] == 400
    # A refreshed catalogue may no longer list an already selected series: it stays editable.
    from e2proxy import iptv_catalog
    with iptv_catalog._db() as db, db:
        db.execute("DELETE FROM items WHERE kind='series'")
    assert http_request(server + f"/api/iptv/plex/series?provider={pid}&id=7")[0] == 200
    status, response = http_request(server + "/api/iptv/plex/series", "POST", {
        "provider_id": pid, "id": "7", "mode": "custom", "seasons": [], "episodes": ["101"]})
    assert status == 200 and json.loads(response)["selected_episodes"] == 1
    assert http_request(server + "/api/iptv/plex/series", "POST", {
        "provider_id": pid, "id": "7", "selected": False})[0] == 200
    assert listing(server, "/iptv/plexfs/TV/")[0] == []
    assert len(listing(server, "/iptv/plexfs/Movies/")[0]) == 1


def test_display_name_overrides_provider_title_everywhere(server, provider, monkeypatch):
    from e2proxy import iptv_vod, jellyfin_sync
    notified = []
    monkeypatch.setattr(jellyfin_sync, "notify", lambda: notified.append(True))
    pid = provider["id"]
    rename = lambda **body: http_request(server + "/api/iptv/plex/name", "POST", {
        "provider_id": pid, **body})
    assert rename(kind="movie", id="42", name="Late")[0] == 404  # not selected yet
    assert http_request(server + "/api/iptv/plex/movie", "POST", {
        "provider_id": pid, "id": "42", "selected": True})[0] == 200
    assert http_request(server + "/api/iptv/plex/series", "POST", {
        "provider_id": pid, "id": "7", "mode": "all"})[0] == 200
    for bad in ({"kind": "movie", "id": "42", "name": "a/b"},
                {"kind": "movie", "id": "42", "name": "x" * 201},
                {"kind": "movie", "id": "42", "name": 5},
                {"kind": "other", "id": "42", "name": "ok"}):
        assert rename(**bad)[0] == 400
    notified.clear()
    status, body = rename(kind="movie", id="42", name="  The   Real Movie ")
    assert status == 200 and json.loads(body)["display_name"] == "The Real Movie"
    assert rename(kind="series", id="7", name="Proper Show")[0] == 200
    assert len(notified) == 2  # each rename schedules the Jellyfin re-sync

    state = json.loads(http_request(server + "/api/iptv/plex")[1])
    movie, show = state["movies"][0], state["series"][0]
    assert (movie["name"], movie["original_name"], movie["display_name"]) == (
        "The Real Movie", "Demo Movie", "The Real Movie")
    assert (show["name"], show["original_name"]) == ("Proper Show", "Demo Show")
    snapshot = iptv_vod.get_vod_snapshot(pid)
    assert [m["name"] for m in snapshot["movies"]] == ["The Real Movie"]
    assert [s["name"] for s in snapshot["series"]] == ["Proper Show"]

    # Re-selecting rewrites the provider title but keeps the override.
    assert http_request(server + "/api/iptv/plex/movie", "POST", {
        "provider_id": pid, "id": "42", "selected": True})[0] == 200
    with iptv_vod._db() as db, db:
        db.execute("UPDATE sizes SET size=10, mtime=1")
        db.execute("""INSERT OR IGNORE INTO sizes (provider,kind,item_id,size,mtime,checked)
                      SELECT provider,'episode',episode_id,10,1,1 FROM episodes""")
        db.execute("""INSERT OR IGNORE INTO sizes (provider,kind,item_id,size,mtime,checked)
                      VALUES (?, 'movie', '42', 10, 1, 1)""", (pid,))
    iptv_vod._invalidate_tree()
    assert _movie_url(server, "The Real Movie [")
    shows, _ = listing(server, "/iptv/plexfs/TV/")
    assert urllib.parse.unquote(shows[0]).startswith("Proper Show [")

    # Empty (or the provider title) resets; deselecting drops the override.
    status, body = rename(kind="movie", id="42", name="")
    assert status == 200 and json.loads(body) == {
        "ok": True, "display_name": "", "name": "Demo Movie"}
    assert http_request(server + "/api/iptv/plex/series", "POST", {
        "provider_id": pid, "id": "7", "selected": False})[0] == 200
    with iptv_vod._db() as db:
        assert db.execute("SELECT COUNT(*) FROM display_names").fetchone()[0] == 0


def test_plexfs_connection_limit_refuses_fast_and_same_file_preempts(server, provider):
    from e2proxy import iptv_vod
    pid = provider["id"]
    for item in ("42", "43"):
        assert http_request(server + "/api/iptv/plex/movie", "POST", {
            "provider_id": pid, "id": item, "selected": True})[0] == 200
    assert iptv_vod._probe_pending() == 2
    first, second = _movie_url(server, "Demo Movie ["), _movie_url(server, "Other_ Movie [")
    assert second.endswith(".mkv")
    provider["slow"].add("42")
    held = urllib.request.urlopen(first, timeout=5)
    try:
        assert held.read(1) == b"x"
        started = time.monotonic()
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(second, timeout=10)
        assert error.value.code == 503 and error.value.headers["Retry-After"]
        assert time.monotonic() - started < iptv_vod.SLOT_GRACE_SECONDS + 2
        # HEAD never needs a provider connection, even while the slot is taken.
        assert head(second)[0] == 200
        # A seek (new range request for the same file) replaces the stale reader.
        request = urllib.request.Request(first, headers={"Range": "bytes=2-5"})
        with urllib.request.urlopen(request, timeout=10) as response:
            assert response.status == 206 and response.read() == b"2345"
    finally:
        held.close()


def test_plex_settings_validate_stream_limit(server, iptv_store):
    from e2proxy import iptv_vod
    assert json.loads(http_request(server + "/api/iptv/plex")[1])["max_streams"] == 1
    for bad in (0, 9, "2", True):
        assert http_request(server + "/api/iptv/plex/settings", "POST",
                            {"section_id": "", "max_streams": bad})[0] == 400
    assert http_request(server + "/api/iptv/plex/settings", "POST",
                        {"section_id": "abc", "max_streams": 1})[0] == 400
    assert http_request(server + "/api/iptv/plex/settings", "POST",
                        {"section_id": "12", "max_streams": 3})[0] == 200
    state = json.loads(http_request(server + "/api/iptv/plex")[1])
    assert state["max_streams"] == 3 and state["section_id"] == "12"
    assert state["plexfs_path"] == "/iptv/plexfs/" and "base_url" not in state
    iptv_vod._max_streams = None
    assert iptv_vod._stream_limit() == 3  # persisted


def test_legacy_strm_export_is_removed(iptv_store, tmp_path):
    from e2proxy import iptv_vod
    output = tmp_path / "iptv_plex"
    season = output / "TV" / "Show [12345678]" / "Season 01"
    season.mkdir(parents=True)
    (output / "Movies").mkdir()
    movie = output / "Movies" / "Film [12345678-9abcdef0].strm"
    movie.write_text("http://192.168.1.2:8888/iptv/vod/p1/movie/42\n")
    episode = season / "Show - S01E01 - Pilot [12345678-0fedcba9].strm"
    episode.write_text("http://h:8888/iptv/vod/p1/episode/7/101\n")
    foreign = output / "Movies" / "Mine [12345678-9abcdef0].strm"
    foreign.write_text("file:///somewhere/else\n")
    keep = output / "notes.txt"
    keep.write_text("user data")
    with iptv_vod._db() as db, db:
        db.execute("INSERT INTO settings VALUES ('base_url','http://h:8888')")
    assert iptv_vod._cleanup_legacy_export() == 2
    assert not movie.exists() and not (output / "TV").exists()
    assert foreign.exists() and keep.exists()
    assert "base_url" not in iptv_vod._settings()


def test_remove_selected_media_after_provider_deleted(server, iptv_store):
    from e2proxy import iptv_vod

    with iptv_vod._db() as db, db:
        db.execute("INSERT INTO movies VALUES ('deleted','42','Movie','mp4')")
        db.execute("INSERT INTO series_rules VALUES ('deleted','7','Show','all','[]','[]')")
        db.execute("INSERT INTO episodes VALUES ('deleted','7','101','Pilot',1,1,'mp4')")
    for kind, ident in (("series", "7"), ("movie", "42")):
        assert http_request(server + f"/api/iptv/plex/{kind}", "POST", {
            "provider_id": "deleted", "id": ident, "selected": False,
        })[0] == 200
    _, body = http_request(server + "/api/iptv/plex")
    state = json.loads(body)
    assert state["series"] == [] and state["movies"] == []
    with iptv_vod._db() as db:
        assert db.execute("SELECT COUNT(*) FROM episodes").fetchone()[0] == 0


def _preview(server, **params):
    request = urllib.request.Request(server + "/iptv/preview?" + urllib.parse.urlencode(params),
                                     headers={"Range": "bytes=0-3"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.read(), response.headers
    except urllib.error.HTTPError as error:
        return error.code, error.read(), error.headers


def test_preview_streams_unselected_items_without_recording(server, provider):
    from e2proxy import iptv_vod
    pid = provider["id"]
    status, body, headers = _preview(server, provider=pid, kind="movie", id="43", ext="exe")
    assert status == 206 and body == MEDIA[:4]
    assert headers["Content-Type"] == "video/x-matroska"  # catalogue extension wins
    assert provider["requests"][-1] == ("/movie/demo/do-not-export/43.mkv", "bytes=0-3")
    status, body, _ = _preview(server, provider=pid, kind="episode", id="102", ext="mkv")
    assert status == 206 and body == MEDIA[:4]
    provider["failure"] = 406
    status, _, _ = _preview(server, provider=pid, kind="episode", id="103", ext="mp4")
    assert status == 406
    with iptv_vod._db() as db:
        assert db.execute("SELECT COUNT(*) FROM sizes").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM probes").fetchone()[0] == 0
    count = len(provider["requests"])
    for params in ({"kind": "series", "id": "7", "ext": "mp4"},
                   {"kind": "episode", "id": "../1", "ext": "mp4"},
                   {"kind": "episode", "id": "103", "ext": "m/p4"},
                   {"kind": "movie", "id": "999"}):
        assert _preview(server, provider=pid, **params)[0] in (400, 404)
    assert len(provider["requests"]) == count


def test_preview_shares_connection_limit(server, provider):
    from e2proxy import iptv_vod
    token = iptv_vod._acquire(("playback",), None, 0)
    try:
        status, body, _ = _preview(server, provider=provider["id"], kind="movie", id="42")
        assert status == 503 and b"limit" in body
    finally:
        iptv_vod._release(token)
