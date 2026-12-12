"""Jellyfin auto-sync trigger: write-only API key, real-change detection, safe HTTP."""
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
        body = json.dumps([{"Name": "Other", "Key": "Other", "Id": "aaa"},
                           {"Name": "Sync Xtream Library", "Key": "XtreamLibrarySync",
                            "Id": "207fc741e284bd103bba9790292f0ca8"}]).encode()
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


def test_notify_is_silent_when_disabled(monkeypatch, jellyfin):
    jellyfin_sync._write({"enabled": False, "url": jellyfin, "api_key": KEY})
    monkeypatch.setattr(jellyfin_sync, "DEBOUNCE_SECONDS", 0.05)
    monkeypatch.setattr(jellyfin_sync, "_fingerprint", lambda: "x")
    jellyfin_sync.notify()
    time.sleep(0.4)
    assert _Jellyfin.calls == []
