"""Jellyfin auto-sync trigger: write-only API key, real-change detection, safe HTTP."""
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import threading
import time

import pytest

from conftest import http
from e2proxy import iptv, jellyfin_sync

KEY = "0123456789abcdef0123456789abcdef"


class _Jellyfin(BaseHTTPRequestHandler):
    calls = []
    redirect = False

    def log_message(self, *args):
        pass

    def do_GET(self):
        type(self).calls.append(("GET", self.path, self.headers.get("Authorization")))
        if type(self).redirect:
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.2:1/elsewhere")
            self.end_headers()
            return
        body = [{"Name": "Other", "Key": "Other", "Id": "aaa"},
                {"Name": "Sync Xtream Library", "Key": "XtreamLibrarySync",
                 "Id": "207fc741e284bd103bba9790292f0ca8"},
                {"Name": "Refresh Guide", "Key": "RefreshGuide", "Id": "bea9b218c97bbf98c5dc1303bdb9a0ca"}]
        if self.path.startswith("/ScheduledTasks/"):  # a finished run
            body = {"State": "Idle", "LastExecutionResult": {
                "EndTimeUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "Status": "Completed"}}
        body = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        type(self).calls.append(("POST", self.path, self.headers.get("Authorization")))
        self.send_response(204)
        self.end_headers()


@pytest.fixture
def jellyfin(monkeypatch, tmp_path):
    monkeypatch.setattr(iptv, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(jellyfin_sync, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(jellyfin_sync, "CLEANUP_DELAYS", ())
    monkeypatch.setitem(jellyfin_sync._state, "following", False)
    _Jellyfin.calls, _Jellyfin.redirect = [], False
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Jellyfin)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_settings_keep_api_key_write_only(server, jellyfin, tmp_path):
    path = server + "/api/jellyfin/sync/settings"
    assert json.loads(http(path)[1])["has_api_key"] is False
    assert http(path, "POST", {"enabled": True, "url": jellyfin})[0] == 400
    assert http(path, "POST", {"url": "ftp://x"})[0] == 400
    assert http(path, "POST", {"api_key": "bad key!"})[0] == 400
    assert http(path, "POST", {"token": KEY})[0] == 400
    status, body = http(path, "POST", {"enabled": True, "url": jellyfin, "api_key": KEY})
    assert status == 200 and KEY not in body
    status, body = http(path, "POST", {"enabled": True, "url": jellyfin, "api_key": ""})
    assert status == 200 and KEY not in body and json.loads(body)["settings"]["has_api_key"]
    assert KEY not in http(path)[1]
    assert os.stat(tmp_path / "jellyfin_sync.json").st_mode & 0o777 == 0o600
    assert json.loads((tmp_path / "jellyfin_sync.json").read_text())["api_key"] == KEY


def test_run_now_starts_task_by_key(server, jellyfin):
    jellyfin_sync._write({"enabled": False, "url": jellyfin + "/", "api_key": KEY})
    status, body = http(server + "/api/jellyfin/sync/run", "POST", {})
    assert status == 200 and json.loads(body)["ok"] and KEY not in body
    assert _Jellyfin.calls[-1] == ("POST", "/ScheduledTasks/Running/207fc741e284bd103bba9790292f0ca8",
                                  f'MediaBrowser Token="{KEY}"')


def test_redirect_does_not_forward_key(jellyfin):
    _Jellyfin.redirect = True
    ok, message = jellyfin_sync.trigger({"url": jellyfin, "api_key": KEY})
    assert not ok and message == "HTTP 302"
    assert [call[0] for call in _Jellyfin.calls] == ["GET"]


def test_unreachable_jellyfin_reports_error_without_secret():
    ok, message = jellyfin_sync.trigger({"url": "http://127.0.0.1:1", "api_key": KEY})
    assert not ok and KEY not in message


def test_notify_debounces_and_only_syncs_real_changes(monkeypatch, jellyfin):
    jellyfin_sync._write({"enabled": True, "url": jellyfin, "api_key": KEY})
    snapshot = ["a"]
    monkeypatch.setattr(jellyfin_sync, "DEBOUNCE_SECONDS", 0.2)
    monkeypatch.setattr(jellyfin_sync, "_fingerprint", lambda: snapshot[0])
    monkeypatch.setitem(jellyfin_sync._state, "fingerprint", None)

    def settle():
        time.sleep(0.8)

    for _ in range(5):
        jellyfin_sync.notify()
    settle()
    assert sum(call[0] == "POST" for call in _Jellyfin.calls) == 1
    jellyfin_sync.notify()  # e.g. hourly refresh without new episodes
    settle()
    assert sum(call[0] == "POST" for call in _Jellyfin.calls) == 1
    snapshot[0] = "b"
    jellyfin_sync.notify()
    settle()
    assert sum(call[0] == "POST" for call in _Jellyfin.calls) == 2


GUIDE_POST = "/ScheduledTasks/Running/bea9b218c97bbf98c5dc1303bdb9a0ca"


def test_live_channel_change_refreshes_guide_with_one_follow_up(monkeypatch, jellyfin):
    jellyfin_sync._write({"enabled": True, "url": jellyfin, "api_key": KEY})
    live = ["sat+iptv"]
    monkeypatch.setattr(jellyfin_sync, "DEBOUNCE_SECONDS", 0.1)
    monkeypatch.setattr(jellyfin_sync, "GUIDE_RECHECK_SECONDS", 0.4)
    monkeypatch.setattr(jellyfin_sync, "_fingerprint", lambda: None)
    monkeypatch.setattr(jellyfin_sync, "_live_fingerprint", lambda: live[0])
    monkeypatch.setitem(jellyfin_sync._state, "live_fingerprint", None)
    monkeypatch.setitem(jellyfin_sync._state, "guide_fetch", -1e9)  # Jellyfin's copy expired

    def guide_posts():
        return sum(call[:2] == ("POST", GUIDE_POST) for call in _Jellyfin.calls)

    jellyfin_sync.notify()
    time.sleep(0.3)
    assert guide_posts() == 1
    # The plugin's cached Epg.xml must be dropped before the guide is rebuilt.
    assert [call[1] for call in _Jellyfin.calls if call[0] == "POST"] == [
        jellyfin_sync.PLUGIN_CACHE_PATH, GUIDE_POST]
    assert not any(call[1].endswith("207fc741e284bd103bba9790292f0ca8") for call in _Jellyfin.calls)
    jellyfin_sync.notify()  # unchanged export: no further refresh
    time.sleep(0.6)
    assert guide_posts() == 2  # only the delayed follow-up for the plugin's channel cache
    live[0] = "iptv only"
    jellyfin_sync.notify()
    time.sleep(0.3)
    live[0] = "iptv only, renamed"
    jellyfin_sync.notify()
    time.sleep(0.7)
    assert guide_posts() == 5  # two changes + one follow-up for the newest only


def test_guide_follow_up_waits_for_jellyfins_cached_guide_to_expire(monkeypatch, jellyfin):
    # Jellyfin keeps a downloaded Epg.xml for an hour: a follow-up before that would map a new
    # channel to the stale guide's channel with the same number (HGTV showing Kabel 1).
    jellyfin_sync._write({"enabled": True, "url": jellyfin, "api_key": KEY})
    monkeypatch.setattr(jellyfin_sync, "DEBOUNCE_SECONDS", 0.05)
    monkeypatch.setattr(jellyfin_sync, "GUIDE_RECHECK_SECONDS", 0.2)
    monkeypatch.setattr(jellyfin_sync, "JELLYFIN_XMLTV_CACHE_SECONDS", 0.8)
    monkeypatch.setattr(jellyfin_sync, "_fingerprint", lambda: None)
    monkeypatch.setattr(jellyfin_sync, "_live_fingerprint", lambda: "hgtv added")
    monkeypatch.setitem(jellyfin_sync._state, "live_fingerprint", None)
    jellyfin_sync.guide_fetched()  # Jellyfin just cached the guide before the change

    def guide_posts():
        return sum(call[:2] == ("POST", GUIDE_POST) for call in _Jellyfin.calls)

    jellyfin_sync.notify()
    time.sleep(0.5)
    assert guide_posts() == 1  # immediate refresh only; the 0.2 s follow-up is postponed
    time.sleep(0.6)
    assert guide_posts() == 2  # follow-up once the cached copy expired
    time.sleep(0.5)
    assert guide_posts() == 2


def test_favorite_and_folder_saves_notify(monkeypatch, tmp_path):
    from e2proxy import favorites

    notified = []
    monkeypatch.setattr(jellyfin_sync, "notify", lambda: notified.append(True))
    monkeypatch.setattr(favorites, "FAVORITES_FILE", str(tmp_path / "favorites.json"))
    assert favorites.save_favorites([])
    assert notified == [True]


def test_notify_is_silent_when_disabled(monkeypatch, jellyfin):
    jellyfin_sync._write({"enabled": False, "url": jellyfin, "api_key": KEY})
    monkeypatch.setattr(jellyfin_sync, "DEBOUNCE_SECONDS", 0.05)
    monkeypatch.setattr(jellyfin_sync, "_fingerprint", lambda: "x")
    jellyfin_sync.notify()
    time.sleep(0.4)
    assert _Jellyfin.calls == []


GATEWAY = "http://192.168.88.67:8888"


def _movie(ident, folder, created, stream, user="jf"):
    return {"Id": ident, "Name": folder, "Path": f"/lib/Movies/{folder}/{folder}.strm", "DateCreated": created,
            "MediaSources": [{"Path": f"{GATEWAY}/movie/{user}/pw/{stream}.mkv"}]}


def _episode(series_id, stream):
    return {"SeriesId": series_id, "MediaSources": [{"Path": f"{GATEWAY}/series/jf/pw/{stream}.mkv"}]}


def test_find_stale_only_removes_fully_superseded_older_folders():
    movies = [_movie("old1", "Bugonia (2025)", "2026-12-12T10:00:00Z", 7),
              _movie("new1", "Bugonia", "2026-12-13T10:00:00Z", 7),
              _movie("solo", "Other", "2026-12-01T10:00:00Z", 8),
              _movie("foreign", "Foreign", "2026-12-01T10:00:00Z", 9, user="else"),
              _movie("foreign2", "Foreign2", "2026-12-02T10:00:00Z", 9, user="else")]
    series = [{"Id": "s1", "Name": "Euphoria (2019)", "Path": "/lib/Series/Euphoria (2019)",
               "DateCreated": "2026-12-13T14:28:01Z"},
              {"Id": "s2", "Name": "Euphoria", "Path": "/lib/Series/Euphoria", "DateCreated": "2026-12-13T14:28:42Z"},
              {"Id": "s3", "Name": "MobLand DE", "Path": "/lib/Series/MobLand DE", "DateCreated": "2026-12-01T00:00:00Z"},
              {"Id": "s4", "Name": "MobLand", "Path": "/lib/Series/MobLand", "DateCreated": "2026-12-13T00:00:00Z"}]
    episodes = [_episode("s1", 1), _episode("s1", 2), _episode("s2", 1), _episode("s2", 2),
                _episode("s3", 3), _episode("s3", 4), _episode("s4", 4), _episode("s4", 5)]
    stale = jellyfin_sync.find_stale(movies, series, episodes, "jf")
    # MobLand DE only partially overlaps, the foreign account and different parents are never touched
    assert sorted(stale) == [("old1", "Bugonia (2025)"), ("s1", "Euphoria (2019)")]
    moved = [_movie("a", "X", "2026-12-12T10:00:00Z", 7), dict(_movie("b", "X", "2026-12-13T10:00:00Z", 7),
                                                              Path="/lib/Movies/Category/X/X.strm")]
    assert jellyfin_sync.find_stale(moved, [], [], "jf") == []
    same_time = [_movie("a", "X", "2026-12-12T10:00:00Z", 7), _movie("b", "Y", "2026-12-12T10:00:00Z", 7)]
    assert jellyfin_sync.find_stale(same_time, [], [], "jf") == []


class _Library(BaseHTTPRequestHandler):
    calls, deleted, task_runs, started = [], [], [], []

    def log_message(self, *args):
        pass

    def _json(self, value):
        body = json.dumps(value).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        type(self).calls.append(self.path)
        if self.path.startswith("/ScheduledTasks?"):
            self._json([{"Key": jellyfin_sync.TASK_KEY, "Id": "abc"}])
        elif self.path.startswith("/ScheduledTasks/abc"):
            done = time.strftime("%Y-%m-%dT%H:%M:%S.1234567Z", time.gmtime())
            self._json({"State": "Idle" if type(self).task_runs else "Running",
                        "LastExecutionResult": {"EndTimeUtc": done, "Status": "Completed"}})
            type(self).task_runs.append(1)
        elif "IncludeItemTypes=Movie" in self.path:
            items = [_movie("old1", "Old", "2026-12-12T10:00:00Z", 7), _movie("new1", "New", "2026-12-13T10:00:00Z", 7)]
            self._json({"Items": [item for item in items if item["Id"] not in type(self).deleted]})
        else:
            self._json({"Items": []})

    def do_POST(self):
        type(self).started.append(self.path)
        self.send_response(204)
        self.end_headers()

    def do_DELETE(self):
        type(self).deleted.append(self.path.rsplit("/", 1)[-1])
        self.send_response(204)
        self.end_headers()


def test_sync_then_cleanup_removes_superseded_entry(monkeypatch, tmp_path):
    from e2proxy import xtream_config

    _Library.calls, _Library.deleted, _Library.task_runs, _Library.started = [], [], [], []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Library)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(jellyfin_sync, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(jellyfin_sync, "CLEANUP_DELAYS", (0, 0))
    monkeypatch.setattr(xtream_config, "get_settings", lambda: {"username": "jf"})
    monkeypatch.setattr(jellyfin_sync, "_exported", lambda: {("movie", "7")})
    try:
        settings = {"url": f"http://127.0.0.1:{srv.server_address[1]}", "api_key": KEY}
        jellyfin_sync.sync_and_cleanup(settings, "abc", time.time())
    finally:
        srv.shutdown()
    assert _Library.deleted == ["old1"]
    # Waited for the running task; one more sync recreates titles whose folder was only outdated
    # (after checking again that no other run is active).
    assert _Library.started == ["/ScheduledTasks/Running/abc"] and len(_Library.task_runs) == 4
    assert jellyfin_sync._state["last"]["ok"] and "1 old" in jellyfin_sync._state["last"]["message"]


class _Busy(BaseHTTPRequestHandler):
    """A task that ignores start requests while it runs, as Jellyfin does."""
    running_polls, started, states = 0, [], []

    def log_message(self, *args):
        pass

    def do_GET(self):
        cls = type(self)
        if self.path.startswith("/ScheduledTasks?"):
            body = [{"Key": jellyfin_sync.TASK_KEY, "Id": "abc"}]
        else:
            state = "Running" if cls.running_polls > 0 else "Idle"
            cls.running_polls -= 1
            body = {"State": state, "LastExecutionResult": {
                "EndTimeUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "Status": "Completed"}}
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        cls = type(self)
        cls.started.append(cls.running_polls > 0)
        cls.running_polls = 5
        self.send_response(204)
        self.end_headers()


def test_changes_during_a_running_sync_get_their_own_run(monkeypatch, tmp_path):
    monkeypatch.setattr(iptv, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(jellyfin_sync, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(jellyfin_sync, "CLEANUP_DELAYS", ())
    monkeypatch.setitem(jellyfin_sync._state, "following", False)
    _Busy.running_polls, _Busy.started = 20, []  # an earlier (scheduled) run is active
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Busy)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    settings = {"url": f"http://127.0.0.1:{srv.server_address[1]}", "api_key": KEY}
    try:
        threads = [threading.Thread(target=jellyfin_sync._start_and_follow, args=(settings,))
                   for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        for _ in range(500):
            if not jellyfin_sync._state["following"]:
                break
            time.sleep(0.01)
    finally:
        srv.shutdown()
    # Never started while running; the changes are covered by at most one queued + one more run.
    assert _Busy.started and len(_Busy.started) <= 2 and not any(_Busy.started)
    assert not jellyfin_sync._state["following"]


def test_only_personal_libraries_are_reported_after_a_sync(monkeypatch):
    from e2proxy import wurlitzer_users

    monkeypatch.setattr(wurlitzer_users, "users", lambda: [{"library_path": "/m/users/anna"},
                                                           {"library_path": ""}])
    calls = []
    monkeypatch.setattr(jellyfin_sync, "_call",
                        lambda _s, method, path, body=None: calls.append((method, path, body)))
    jellyfin_sync._scan_personal_libraries({})
    assert calls == [("POST", "/Library/Media/Updated", {"Updates": [
        {"Path": "/m/users/anna/Movies", "UpdateType": "Modified"},
        {"Path": "/m/users/anna/Series", "UpdateType": "Modified"}]})]
    monkeypatch.setattr(wurlitzer_users, "users", lambda: [])
    calls.clear()
    jellyfin_sync._scan_personal_libraries({})
    assert calls == []


def test_cleanup_refuses_mass_deletion(monkeypatch):
    many = [item for n in range(jellyfin_sync.MAX_CLEANUP_DELETES + 1)
            for item in (_movie(f"o{n}", f"O{n}", "2026-12-12T10:00:00Z", n),
                         _movie(f"n{n}", f"N{n}", "2026-12-13T10:00:00Z", n))]
    calls = []
    monkeypatch.setattr(jellyfin_sync, "_library", lambda _s, types, _f: many if types == "Movie" else [])
    monkeypatch.setattr(jellyfin_sync, "_call", lambda *args, **kwargs: calls.append(args))
    from e2proxy import xtream_config
    monkeypatch.setattr(xtream_config, "get_settings", lambda: {"username": "jf"})
    monkeypatch.setattr(jellyfin_sync, "_exported", lambda: {("movie", "0")})
    assert jellyfin_sync.cleanup({}) == 0 and calls == []


def test_find_orphans_removes_unexported_folders_and_episodes_only():
    movies = [_movie("keep", "Bugonia", "2026-12-13T10:00:00Z", 7),
              _movie("gone", "Old film", "2026-12-01T10:00:00Z", 8),
              _movie("foreign", "Foreign", "2026-12-01T10:00:00Z", 9, user="else")]
    series = [{"Id": "s1", "Name": "MobLand"}, {"Id": "s2", "Name": "Euphoria"}, {"Id": "s3", "Name": "Empty"}]
    episodes = [dict(_episode("s1", 1), Id="e1"), dict(_episode("s1", 2), Id="e2"),
                dict(_episode("s2", 3), Id="e3", Name="S03E01"), dict(_episode("s2", 4), Id="e4", Name="S02E01")]
    exported = {("movie", "7"), ("series", "3")}
    folders, loose = jellyfin_sync.find_orphans(movies, series, episodes, "jf", exported)
    assert folders == [("gone", "Old film"), ("s1", "MobLand")]
    assert loose == [("e4", "Euphoria – S02E01")]
    assert jellyfin_sync.find_orphans(movies, series, episodes, "jf", set()) == ([], [])
    # a deliberately emptied selection still cleans up (Jellyfin keeps items of an empty folder)
    folders, loose = jellyfin_sync.find_orphans(movies, series, episodes, "jf", set(), wiped=True)
    assert [ident for ident, _name in folders] == ["keep", "gone", "s1", "s2"] and loose == []


def test_only_an_emptied_user_selection_counts_as_wiped(monkeypatch, tmp_path):
    from e2proxy import iptv_vod, wurlitzer_users, xtream_config

    monkeypatch.setattr(iptv, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(xtream_config, "get_settings", lambda: {"username": "jf"})
    monkeypatch.setattr(jellyfin_sync, "_exported", lambda user=None: set())  # e.g. provider down
    user = wurlitzer_users.create("michael")
    wurlitzer_users.set_fields(user["id"], gateway_username="wz-michael")
    assert jellyfin_sync._accounts()[1] == ("wz-michael", set(), True)
    with wurlitzer_users.use(wurlitzer_users.get(user["id"])), closing(iptv_vod._db()) as db, db:
        db.execute("INSERT INTO movies VALUES ('p', '1', 'Film', 'mp4')")
    assert jellyfin_sync._accounts() == [("jf", set(), False), ("wz-michael", set(), False)]
