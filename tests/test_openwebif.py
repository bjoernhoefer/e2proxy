"""Dream Player channel refreshes through the real OpenWebif HTTP handler."""
import hashlib
import http.server
import json
import threading
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import pytest

from e2proxy import openwebif


@pytest.fixture
def owif_server(monkeypatch):
    favorite_list = [("1:0:1:A:1:1:0:0:0:0:", "First"),
                     ("1:0:1:B:1:1:0:0:0:0:", "Second")]
    monkeypatch.setattr(openwebif, "_owif_bouquets", lambda: [
        ({"id": "favorites", "name": openwebif._OWIF_FAV_BNAME}, list(favorite_list))] if favorite_list else [])
    monkeypatch.setattr(openwebif, "BOUQUETS", ["userbouquet.test.tv"])
    upstream_ref = '1:7:1:0:0:0:0:0:0:0:FROM BOUQUET "userbouquet.test.tv" ORDER BY bouquet'

    class Upstream(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            path = urllib.parse.urlparse(self.path).path
            nested = path.endswith("getallservices")
            empty = "empty=1" in self.path
            if path.startswith("/api/"):
                item = {"servicereference": upstream_ref, "servicename": "Receiver"}
                if nested:
                    item["subservices"] = []
                body = json.dumps({"services": [] if empty else [item]}).encode()
                ctype = "application/json"
            else:
                root = ET.Element("e2servicelistrecursive" if nested else "e2servicelist")
                if not empty:
                    item = ET.SubElement(root, "e2bouquet" if nested else "e2service")
                    ET.SubElement(item, "e2servicereference").text = upstream_ref
                    ET.SubElement(item, "e2servicename").text = "Receiver"
                    if nested:
                        ET.SubElement(item, "e2servicelist")
                body = ET.tostring(root)
                ctype = "text/xml"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    upstream = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    proxy = http.server.ThreadingHTTPServer(("127.0.0.1", 0), openwebif.OpenWebifHandler)
    monkeypatch.setattr(openwebif, "_owif_metadata_receiver", lambda: {
        "id": "test", "ip": "127.0.0.1", "port": upstream.server_port})
    threads = [threading.Thread(target=server.serve_forever, daemon=True)
               for server in (upstream, proxy)]
    for thread in threads:
        thread.start()
    try:
        yield f"http://127.0.0.1:{proxy.server_port}", favorite_list
    finally:
        for server, thread in zip((upstream, proxy), threads):
            server.shutdown()
            server.server_close()
            thread.join()


def _read(url, client, revision="old"):
    request = urllib.request.Request(url, headers={
        "User-Agent": client, "If-None-Match": f'"{revision}"',
        "If-Modified-Since": "Wed, 01 Jan 2031 00:00:00 GMT",
    })
    with urllib.request.urlopen(request, timeout=3) as response:
        assert response.status == 200
        body = response.read()
        assert "no-store" in response.headers["Cache-Control"]
        assert "no-cache" in response.headers["Cache-Control"]
        assert response.headers["Pragma"] == "no-cache"
        assert response.headers["Expires"] == "0"
        revision = response.headers["X-E2proxy-List-Revision"]
        assert revision == hashlib.sha256(body).hexdigest()[:12]
        return body, revision


@pytest.mark.parametrize("api", ["web", "api"])
@pytest.mark.parametrize("nested", [False, True])
def test_two_players_receive_changed_favorites(owif_server, api, nested, caplog):
    caplog.set_level("INFO", logger="e2proxy")
    base, favorites = owif_server
    path = f"/{api}/getallservices" if nested else (
        f"/{api}/getservices?" + urllib.parse.urlencode({"sRef": openwebif._OWIF_FAV_BREF}))

    def channels(body):
        if api == "api":
            services = json.loads(body)["services"]
            return services[0]["subservices"] if nested else services
        root = ET.fromstring(body)
        if nested:
            root = root.find("e2bouquet/e2servicelist")
            assert root is not None
        return [{"servicereference": item.findtext("e2servicereference"),
                 "servicename": item.findtext("e2servicename")} for item in root]

    for client in ("DreamPlayer-one", "DreamPlayer-two"):
        before, revision = _read(base + path, client)
        assert [item["servicename"] for item in channels(before)] == ["First", "Second"]
    favorites[:] = [favorites[1], ("1:0:1:C:1:1:0:0:0:0:", "New & renamed")]
    after_one, revision_one = _read(base + path, "DreamPlayer-one", revision)
    after_two, revision_two = _read(base + path, "DreamPlayer-two", revision)
    assert revision_one == revision_two != revision
    assert after_one == after_two
    assert [(item["servicereference"], item["servicename"]) for item in channels(after_two)] == favorites
    favorites.clear()
    empty, empty_revision = _read(base + path, "DreamPlayer-two", revision_two)
    assert empty_revision != revision_two
    if not nested:
        assert channels(empty) == []
    else:
        assert b"e2proxy_favoriten" not in empty
    entries = [record.message for record in caplog.records if "OpenWebif LIST" in record.message]
    assert any("DreamPlayer-one" in line for line in entries)
    assert any("DreamPlayer-two" in line for line in entries)
    assert all("from=127.0.0.1" in line and "revision=" in line for line in entries)


@pytest.mark.parametrize("api", ["web", "api"])
def test_bouquet_lists_and_passthrough_are_not_cached(owif_server, api):
    base, _ = owif_server
    body, _ = _read(f"{base}/{api}/getservices", "DreamPlayer")
    assert b"e2proxy_favoriten" in body
    body, _ = _read(f"{base}/{api}/getservices?sRef=radio", "DreamPlayer")
    assert b"Receiver" in body
    assert b"e2proxy_favoriten" not in body


def test_full_xml_sync_keeps_nested_favorites_with_empty_receiver(owif_server):
    base, favorites = owif_server
    body, _ = _read(base + "/web/getallservices?empty=1", "DreamPlayer")
    root = ET.fromstring(body)
    assert root.tag == "e2servicelistrecursive"
    assert [item.findtext("e2servicename")
            for item in root.findall("e2bouquet/e2servicelist/e2service")] == [
                name for _, name in favorites]


def test_json_favorites_use_one_snapshot(monkeypatch):
    calls = []

    def changing_favorites(folder_id="favorites"):
        calls.append(True)
        return [("1:0:1:A:1:1:0:0:0:0:", "First")] if len(calls) == 1 else []

    monkeypatch.setattr(openwebif, "_owif_fav_list", changing_favorites)
    body, _, count = openwebif._owif_fav_channels_payload(True)
    assert count == len(json.loads(body)["services"]) == 1
    assert len(calls) == 1


def test_openwebif_container_selftest():
    import selftest

    selftest.check_openwebif_favorites()
