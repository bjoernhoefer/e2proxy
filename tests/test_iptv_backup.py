"""Backup connection of selected movies and series: who serves which byte, and when."""
import json
import threading
import time
import urllib.error
import urllib.request

import pytest

from conftest import http as http_request
from e2proxy import iptv, iptv_backup, iptv_vod, sync_domains
from test_iptv_vod import MEDIA, iptv_store, provider  # noqa: F401


@pytest.fixture
def two(server, provider):  # noqa: F811
    """Film 42 and series 7 at ``main``; the same titles as 420/70 at ``spare``."""
    main = iptv.get_provider(provider["id"])
    _, body = http_request(server + "/api/iptv/providers", "POST", {
        "name": "Spare", "url": main["url"], "username": "spare", "password": "pw"})
    provider["spare"] = json.loads(body)["provider"]["id"]
    pid = provider["id"]
    assert http_request(server + "/api/iptv/plex/movie", "POST", {
        "provider_id": pid, "id": "42", "selected": True})[0] == 200
    assert http_request(server + "/api/iptv/plex/series", "POST", {
        "provider_id": pid, "id": "7", "mode": "all"})[0] == 200
    with iptv_vod._db() as db, db:
        iptv_backup.put(db, "movie", pid, "42", {"provider": provider["spare"], "id": "420", "extension": "mp4"})
        iptv_backup.put(db, "series", pid, "7", {"provider": provider["spare"], "id": "70"})
        iptv_backup.put_episodes(db, provider["spare"], "70", [
            {"id": "1010", "season": 1, "episode": 1, "extension": "mp4"}])
        db.execute("DELETE FROM sizes")
    iptv_backup._viewers.clear()
    provider["requests"].clear()
    return provider


class Client:
    """Serves ``_proxy_file`` the way the gateway does, without a real socket."""

    def __init__(self, range_header=None, client="192.0.2.1"):
        import io
        self.headers = {"Range": range_header} if range_header else {}
        self.client_address = (client, 1)
        self.connection = None
        self.command = "GET"
        self.path = "/"
        self.close_connection = False
        self.wfile, self.sent, self.status = io.BytesIO(), {}, None

    def send_response(self, status, *_):
        self.status = status

    def send_header(self, name, value):
        self.sent[name] = value

    def end_headers(self):
        pass


def film(two, size=0):
    return iptv_vod._File(two["id"], "movie", "", "42", "mp4", size, 0)


def play(entry, range_header=None, client="192.0.2.1", **options):
    handler = Client(range_header, client)
    iptv_vod._proxy_file(handler, entry, **options)
    return handler.status, handler.wfile.getvalue()


def used(two):
    """Accounts asked, in order."""
    accounts = [path.split("/")[2] for path, _ in two["requests"]]
    two["requests"].clear()
    return accounts


def test_main_provider_is_used_while_it_delivers(two):
    assert play(film(two)) == (200, MEDIA) and used(two) == ["demo"]


@pytest.mark.parametrize("status", [403, 404, 429, 503])
def test_backup_takes_over_when_the_main_provider_refuses(two, status):
    two["refuse"] = {"demo": status}
    assert play(film(two)) == (200, MEDIA)
    assert used(two)[-1] == "spare"
    assert play(iptv_vod._File(two["id"], "episode", "7", "101", "mp4", 0, 0)) == (200, MEDIA)
    # Season 2 does not exist at the backup: the original refusal is reported.
    assert play(iptv_vod._File(two["id"], "episode", "7", "102", "mkv", 0, 0))[0] == status


def test_backup_takes_over_at_the_connection_limit_and_slots_are_per_provider(two, monkeypatch):
    monkeypatch.setattr(iptv_vod, "FAILOVER_WAIT_SECONDS", 0.05)
    monkeypatch.setattr(iptv_vod, "SLOT_GRACE_SECONDS", 0.1)
    busy = iptv_vod._acquire((two["id"], "movie", "43"), None, 0, two["id"])
    assert busy
    try:
        assert play(film(two)) == (200, MEDIA) and used(two) == ["spare"]
        other = iptv_vod._acquire((two["spare"], "movie", "9"), None, 0, two["spare"])
        assert other
        iptv_backup._viewers.clear()
        assert play(film(two))[0] == 503 and used(two) == []
        iptv_vod._release(other)
    finally:
        iptv_vod._release(busy)
    assert not iptv_vod._active_streams


def test_first_refusal_is_reported_when_both_fail(two):
    two["refuse"] = {"demo": 429, "spare": 404}
    assert play(film(two))[0] == 429 and not iptv_vod._active_streams


def test_seeks_stay_in_the_file_that_was_started(two, monkeypatch):
    two["refuse"] = {"demo": 403}
    assert play(film(two), "bytes=0-") == (206, MEDIA)
    two["refuse"] = {}
    used(two)
    assert play(film(two), "bytes=4-") == (206, MEDIA[4:]) and used(two) == ["spare"]
    assert play(film(two), "bytes=4-", client="192.0.2.2")[0] == 206 and used(two) == ["demo"]
    # Started again later: the main provider comes first again.
    now = time.monotonic()
    monkeypatch.setattr(iptv_backup.time, "monotonic", lambda: now + iptv_backup.RESTART_SECONDS + 1)
    assert play(film(two), "bytes=0-")[0] == 206 and used(two) == ["demo"]


def test_a_different_file_never_continues_a_running_title(two):
    two["media"] = {"spare": MEDIA + b"more"}
    assert play(film(two), "bytes=0-")[0] == 206
    two["refuse"] = {"demo": 403}
    assert play(film(two), "bytes=4-")[0] == 403
    # rclone/Plex already know the size of the main file.
    assert play(film(two, len(MEDIA)))[0] == 403
    two["media"] = {}
    assert play(film(two), "bytes=4-") == (206, MEDIA[4:])
    assert not iptv_vod._active_streams


def test_backup_size_is_not_stored_as_size_of_the_title(two):
    two["refuse"], two["media"] = {"demo": 403}, {"spare": MEDIA + b"more"}
    assert play(film(two))[0] == 200
    with iptv_vod._db() as db:
        assert db.execute("SELECT size FROM sizes WHERE size>0").fetchall() == []


def test_preview_and_peer_exit_show_exactly_the_requested_provider(two, server):
    two["refuse"] = {"demo": 403}
    assert play(film(two), source=None)[0] == 403
    request = urllib.request.Request(
        f"{server}/iptv/preview?provider={two['id']}&kind=movie&id=42", headers={"Range": "bytes=0-3"})
    with pytest.raises(urllib.error.HTTPError) as error:
        urllib.request.urlopen(request, timeout=10)
    assert error.value.code == 403 and "spare" not in used(two)


def test_two_titles_play_at_once_over_both_connections(two, monkeypatch):
    monkeypatch.setattr(iptv_vod, "FAILOVER_WAIT_SECONDS", 0.05)
    two["slow"].add("43")
    client = Client()
    write, gone = client.wfile.write, threading.Event()

    def deliver(chunk):
        if gone.is_set():
            raise BrokenPipeError
        write(chunk)
    client.wfile = type("Pipe", (), {"write": staticmethod(deliver), "flush": lambda _: None,
                                     "tell": client.wfile.tell})()
    thread = threading.Thread(target=iptv_vod._proxy_file, args=(
        client, iptv_vod._File(two["id"], "movie", "", "43", "mkv", 0, 0)), daemon=True)
    thread.start()
    deadline = time.monotonic() + 5
    while not client.wfile.tell() and time.monotonic() < deadline:
        time.sleep(0.01)
    try:
        used(two)
        assert play(film(two), client="192.0.2.2") == (200, MEDIA) and used(two) == ["spare"]
    finally:
        gone.set()
        thread.join(5)
    assert not iptv_vod._active_streams


def test_backup_is_shown_and_can_be_removed(two, server):
    state = iptv_vod.get_state(None)
    assert state["movies"][0]["backup"] == state["series"][0]["backup"] == "Spare"
    url = server + "/api/iptv/plex/backup"
    body = {"provider_id": two["id"], "id": "42", "kind": "movie"}
    assert http_request(url, "POST", {**body, "kind": "live"})[0] == 400
    assert json.loads(http_request(url, "POST", body)[1])["removed"] is True
    assert json.loads(http_request(url, "POST", body)[1])["removed"] is False
    assert iptv_vod.get_state(None)["movies"][0]["backup"] == ""
    two["refuse"] = {"demo": 403}
    assert play(film(two))[0] == 403


def test_deselected_title_loses_its_backup(two, server):
    assert http_request(server + "/api/iptv/plex/movie", "POST", {
        "provider_id": two["id"], "id": "42", "selected": False})[0] == 200
    with iptv_vod._db() as db:
        assert set(iptv_backup.all_links(db)) == {("series", two["id"], "7")}


def test_link_is_synchronized_and_validated(two):
    items = sync_domains.vod_export()
    key = f"movie/{two['id']}/42"
    link = {"provider": two["spare"], "id": "420", "extension": "mp4"}
    assert items[key]["backup"] == link
    plain = {name: value for name, value in items[key].items() if name != "backup"}
    assert sync_domains.vod_apply({key: plain}) == []
    assert "backup" not in sync_domains.vod_export()[key]
    assert sync_domains.vod_apply({key: items[key]}) == []
    assert sync_domains.vod_export()[key] == items[key]
    assert sync_domains.vod_join(key, plain, items[key])[0]["backup"] == link
    for broken in ("x", {}, {**link, "id": "../1"}, {**link, "extension": "m/p"}, {**link, "url": "http://x"}):
        assert sync_domains.vod_apply({key: {**items[key], "backup": broken}}) == [key]


def test_renewal_of_either_provider_keeps_the_link(two):
    with iptv_vod._db() as db, db:
        iptv_backup.rename_provider(db, two["spare"], "renewed")
        assert iptv_backup.get(db, "movie", two["id"], "42")["provider"] == "renewed"
        assert db.execute("SELECT DISTINCT provider FROM backup_episodes").fetchall() == [("renewed",)]
        iptv_backup.rename_provider(db, two["id"], "renewed")
        assert iptv_backup.all_links(db) == {}  # an account is never its own backup
