"""Online guide feeds are bounded and retain the last successful data."""
import gzip
import io
import json

import pytest

from e2proxy import online_epg


@pytest.fixture
def feed(monkeypatch, tmp_path):
    monkeypatch.setattr(online_epg, "DATA_DIR", str(tmp_path))
    online_epg.save_feeds([{"id": "test", "name": "Test", "url": "https://example.test/tv.xml"}])
    return tmp_path


def response(monkeypatch, payload, encoding=""):
    class Response(io.BytesIO):
        headers = {"Content-Encoding": encoding}

    monkeypatch.setattr(online_epg.urllib.request, "build_opener",
                        lambda *args: type("Opener", (), {
                            "open": lambda self, request, timeout: Response(payload)})())


def test_catalog_search_refresh_and_failure_retains_cache(feed, monkeypatch):
    channels = b"".join(b'<channel id="c%d"><display-name>News %d</display-name></channel>' % (i, i)
                        for i in range(60))
    payload = (b'<!DOCTYPE tv SYSTEM "http://example.test/never-fetch.dtd"><tv>' + channels
               + b'<programme channel="c1" start="20990101000000 +0000" '
                 b'stop="20990101010000 +0000"><title>Selected</title></programme></tv>')
    response(monkeypatch, payload)
    online_epg.refresh("test", {"c1"})
    assert len(online_epg.candidates("test", "news")["channels"]) == 50
    assert online_epg.candidates("test", "c1")["channels"][0]["id"] == "c1"
    assert online_epg.status("test", "c1") == "current"
    response(monkeypatch, b'<!DOCTYPE tv [<!ENTITY x "bad">]><tv>&x;</tv>')
    with pytest.raises(ValueError):
        online_epg.refresh("test", {"c1"})
    assert online_epg.status("test", "c1") == "stale"
    assert "Selected" in online_epg.programmes("test", "c1")[0]
    assert online_epg.status("test", "c2") == "missing"
    assert (feed / "online_epg.json").stat().st_mode & 0o777 == 0o600


def test_gzip_decompressed_limit_preserves_cache(feed, monkeypatch):
    monkeypatch.setattr(online_epg, "MAX_DOWNLOAD", 100)
    response(monkeypatch, gzip.compress(b"<tv>" + b" " * 1000 + b"</tv>"), "gzip")
    with pytest.raises(ValueError):
        online_epg.refresh("test")
    assert online_epg.cache("test") == {}


def test_gzip_magic_without_header(feed, monkeypatch):
    response(monkeypatch, gzip.compress(b'<tv><channel id="a"><display-name>A</display-name></channel></tv>'))
    online_epg.refresh("test")
    assert online_epg.candidates("test")["channels"] == [{"id": "a", "name": "A"}]


def test_changed_url_never_reuses_old_cache(feed, monkeypatch):
    response(monkeypatch, b'<tv><channel id="a"><display-name>A</display-name></channel></tv>')
    online_epg.refresh("test")
    online_epg.save_feeds([{"id": "test", "name": "Test", "url": "https://example.test/other"}])
    assert online_epg.candidates("test")["channels"] == []


def test_stale_channel_kept_when_refresh_omits_programmes(feed, monkeypatch):
    response(monkeypatch, b'<tv><channel id="x"><display-name>X</display-name></channel>'
             b'<programme channel="x"><title>Old</title></programme></tv>')
    online_epg.refresh("test", {"x"})
    response(monkeypatch, b'<tv><channel id="x"><display-name>X</display-name></channel></tv>')
    online_epg.refresh("test", {"x"})
    assert online_epg.status("test", "x") == "stale"
    assert "Old" in online_epg.programmes("test", "x")[0]


def test_config_url_validation(feed):
    for url in ("file:///etc/passwd", "https://u:p@example.test/x", "https://example.test/x?password=secret"):
        with pytest.raises(ValueError):
            online_epg.save_feeds([{"id": "x", "name": "X", "url": url}])
    assert json.loads((feed / "online_epg.json").read_text())["feeds"][0]["id"] == "test"
