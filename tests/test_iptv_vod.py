"""Plex VOD selection, .strm generation and bounded provider streaming."""
import http.server
import json
import re
import threading
import time
import urllib.parse
import urllib.request

import pytest

from conftest import http as http_request


@pytest.fixture
def iptv_store(monkeypatch, tmp_path):
    from e2proxy import iptv
    monkeypatch.setattr(iptv, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(iptv, "SETTINGS_FILE", str(tmp_path / "iptv.json"))
    return tmp_path / "iptv.json"


def test_movie_and_selected_series_episodes_export_and_stream(
        server, iptv_store, tmp_path):
    from e2proxy import iptv, iptv_catalog

    media = b"0123456789"
    series_payload = {
        "info": {"name": "Demo Show"},
        "episodes": {
            "1": [{"id": 101, "season": 1, "episode_num": 1,
                   "title": "Pilot", "container_extension": "mp4"}],
            "2": [{"id": 102, "season": 2, "episode_num": 1,
                   "title": "Return", "container_extension": "mkv"},
                  {"id": 103, "season": 2, "episode_num": 2,
                   "title": "Finale", "container_extension": "mp4"}],
        },
    }

    class Provider(http.server.BaseHTTPRequestHandler):
        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(len(media)))
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()

        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path == "/player_api.php":
                body = json.dumps(series_payload).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            range_header = self.headers.get("Range")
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

    provider_server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    threading.Thread(target=provider_server.serve_forever, daemon=True).start()
    try:
        _, response = http_request(server + "/api/iptv/providers", "POST", {
            "name": "Synthetic", "url": f"http://127.0.0.1:{provider_server.server_port}",
            "username": "demo", "password": "do-not-export",
        })
        provider_id = json.loads(response)["provider"]["id"]
        assert http_request(server + "/api/iptv/plex/settings", "POST",
                    {"base_url": server, "section_id": ""})[0] == 200
        with iptv_catalog._db() as db, db:
            db.execute("INSERT INTO items VALUES (?,?,?,?,?,?,?,?)",
                       (provider_id, "movies", "42", "Demo Movie", "", "", "mp4", "demo movie"))
            db.execute("INSERT INTO items VALUES (?,?,?,?,?,?,?,?)",
                       (provider_id, "series", "7", "Demo Show", "", "", "", "demo show"))

        assert http_request(server + "/api/iptv/plex/movie", "POST", {
            "provider_id": provider_id, "id": "42", "selected": True,
        })[0] == 200
        status, body = http_request(server + "/api/iptv/plex/series?provider=" +
                            provider_id + "&id=7")
        assert status == 200
        details = json.loads(body)
        assert [season["number"] for season in details["seasons"]] == [1, 2]
        assert http_request(server + "/api/iptv/plex/series", "POST", {
            "provider_id": provider_id, "id": "7", "mode": "custom",
            "seasons": [2], "episodes": [],
        })[0] == 200

        output = tmp_path / "iptv_plex"
        assert len(list((output / "Movies").glob("*.strm"))) == 1
        episode_files = list((output / "TV").rglob("*.strm"))
        assert len(episode_files) == 2
        assert all("Season 02" in str(path) for path in episode_files)
        assert "do-not-export" not in "\n".join(
            path.read_text() for path in output.rglob("*.strm"))

        request = urllib.request.Request(
            server + f"/iptv/vod/{provider_id}/movie/42", headers={"Range": "bytes=2-5"})
        with urllib.request.urlopen(request, timeout=5) as response:
            assert response.status == 206
            assert response.headers["Content-Range"] == "bytes 2-5/10"
            assert response.read() == b"2345"
        head_request = urllib.request.Request(
            server + f"/iptv/vod/{provider_id}/movie/42", method="HEAD")
        with urllib.request.urlopen(head_request, timeout=5) as response:
            assert response.status == 200 and response.headers["Content-Length"] == "10"
            assert response.read() == b""

        episode_request = urllib.request.Request(
            server + f"/iptv/vod/{provider_id}/episode/7/102")
        with urllib.request.urlopen(episode_request, timeout=5) as response:
            assert response.status == 200
            assert response.read() == media
        assert http_request(server + f"/iptv/vod/{provider_id}/episode/7/101")[0] == 404
        series_payload["episodes"]["2"].append({
            "id": 104, "season": 2, "episode_num": 3,
            "title": "New episode", "container_extension": "mp4",
        })
        series_payload["episodes"]["3"] = [{
            "id": 201, "season": 3, "episode_num": 1,
            "title": "New season", "container_extension": "mp4",
        }]
        assert http_request(server + "/api/iptv/plex/refresh", "POST", {})[0] == 200
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            _, state_body = http_request(server + "/api/iptv/plex")
            refresh = json.loads(state_body)["refresh"]
            if not refresh["running"]:
                break
            time.sleep(0.02)
        assert not refresh["running"]
        assert refresh["errors"] == 0
        episode_files = list((output / "TV").rglob("*.strm"))
        assert len(episode_files) == 3
        assert all("Season 03" not in str(path) for path in episode_files)

        status, response = http_request(server + "/api/iptv/plex/series", "POST", {
            "provider_id": provider_id, "id": "7", "mode": "all",
            "seasons": [], "episodes": [],
        })
        assert status == 200 and json.loads(response)["selected_episodes"] == 5
        episode_files = list((output / "TV").rglob("*.strm"))
        assert len(episode_files) == 5
        assert http_request(server + "/api/iptv/plex/series", "POST", {
            "provider_id": provider_id, "id": "7", "mode": "custom",
            "seasons": [], "episodes": ["999"],
        })[0] == 400
        # A refreshed catalogue may no longer list an already selected series.
        with iptv_catalog._db() as db, db:
            db.execute("DELETE FROM items WHERE kind='series'")
        assert http_request(
            server + f"/api/iptv/plex/series?provider={provider_id}&id=7")[0] == 200
        status, response = http_request(server + "/api/iptv/plex/series", "POST", {
            "provider_id": provider_id, "id": "7", "mode": "custom",
            "seasons": [], "episodes": ["101"],
        })
        assert status == 200 and json.loads(response)["selected_episodes"] == 1
        assert len(list((output / "TV").rglob("*.strm"))) == 1
        assert http_request(server + f"/iptv/vod/{provider_id}/episode/7/102")[0] == 404
        assert http_request(server + "/api/iptv/plex/series", "POST", {
            "provider_id": provider_id, "id": "7", "selected": False,
        })[0] == 200
        assert not list((output / "TV").rglob("*.strm"))
        assert http_request(server + f"/iptv/vod/{provider_id}/episode/7/101")[0] == 404
        assert len(list((output / "Movies").glob("*.strm"))) == 1
    finally:
        provider_server.shutdown()
        provider_server.server_close()


def test_iptv_plex_settings_reject_credentials_and_unknown_stream(server, iptv_store):
    assert http_request(server + "/api/iptv/plex/settings", "POST", {
        "base_url": "http://user:password@example.test", "section_id": "",
    })[0] == 400
    assert http_request(server + "/iptv/vod/provider/movie/1")[0] == 404


def test_remove_selected_media_after_provider_deleted(server, iptv_store):
    from e2proxy import iptv_vod

    with iptv_vod._db() as db, db:
        db.execute("INSERT INTO settings VALUES ('base_url',?)", (server,))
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
