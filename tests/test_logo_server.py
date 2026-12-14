import threading
import urllib.error
import urllib.parse
import urllib.request

import pytest

from e2proxy import extensions, logo_server, logos


@pytest.fixture
def logo_env(monkeypatch, tmp_path):
    monkeypatch.setattr(logo_server, "KEY_FILE", str(tmp_path / "key"))
    monkeypatch.setattr(logo_server, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(logos, "CUSTOM_LOGO_DIR", str(tmp_path / "custom"))
    monkeypatch.setattr(logos, "LOGO_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(logo_server, "get_config", lambda: {"logo_public_url": "https://logos.example.com"})
    (tmp_path / "cache").mkdir()
    (tmp_path / "custom").mkdir()
    return tmp_path


def test_tunnel_serves_only_existing_images_with_stable_opaque_names(logo_env):
    png = b"\x89PNG\r\n\x1a\n" + b"x" * 200
    (logo_env / "cache" / "ZDF_HD.png").write_bytes(png)
    url = logos.get_logo_for_xmltv("ZDF HD")
    assert url.startswith("https://logos.example.com/")
    assert "ZDF" not in url
    assert url == logos.get_logo_for_xmltv("ZDF HD")
    server = logo_server.LogoServer(("127.0.0.1", 0), logo_server.LogoHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        path = urllib.parse.urlsplit(url).path
        with urllib.request.urlopen(base + path) as response:
            assert response.headers["Content-Type"] == "image/png"
            assert response.read() == png
        with urllib.request.urlopen(urllib.request.Request(base + path, method="HEAD")) as response:
            assert response.read() == b""
        for bad in ("/api/config", "/ZDF_HD.png", "/../key", "/" + "0" * 32 + ".png"):
            with pytest.raises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(base + bad)
            assert error.value.code == 404
        (logo_env / "custom" / "ZDF_HD.png").write_bytes(png + b"custom")
        assert logos.get_logo_for_xmltv("ZDF HD") != url
        with urllib.request.urlopen(base + path) as response:
            assert response.read() == png + b"custom"
        (logo_env / "custom" / "ZDF_HD.png").unlink()
        (logo_env / "cache" / "ZDF_HD.png").unlink()
        (logo_env / "cache" / "ZDF_HD.png").symlink_to(logo_env / "key")
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(base + path)
        assert error.value.code == 404
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_logo_settings_validation_and_save(logo_env, monkeypatch):
    saved = []
    monkeypatch.setattr(logo_server, "update_config", lambda cfg: saved.append(cfg) or True)
    from e2proxy import epg
    monkeypatch.setattr(epg, "apply_custom_logos_to_epg_cache", lambda: None)
    def request(url):
        return extensions.Request("POST", "/api/logo-server/settings", {}, {"url": url}, "127.0.0.1")

    for invalid in ("http://example.com", "https://127.0.0.1", "https://user@example.com",
                    "https://example.com/path", "https://example.com?x=1", "https://bad host.example.com"):
        assert logo_server.save_settings(request(invalid))[1] == 400
    assert logo_server.save_settings(request("https://logos.example.com/")) == {"ok": True}
    assert saved[-1]["logo_public_url"] == "https://logos.example.com"
    assert (logo_env / "key").stat().st_mode & 0o777 == 0o600
    assert logo_server.save_settings(request("")) == {"ok": True}
    assert saved[-1]["logo_public_url"] == ""


def test_cached_xmltv_rewrites_channel_and_programme_icons(logo_env, monkeypatch):
    from e2proxy import epg
    (logo_env / "cache" / "ZDF_HD.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"x" * 200)
    old = "https://old.example.com/logo.png"
    xml = (f'<tv>\n  <channel id="c">\n    <display-name>ZDF HD</display-name>\n'
           f'    <icon src="{old}"/>\n  </channel>\n'
           f'  <programme channel="c">\n    <icon src="{old}"/>\n  </programme>\n</tv>')
    monkeypatch.setitem(epg.epg_cache, "xml", xml)
    monkeypatch.setattr(epg, "save_epg_to_disk", lambda _: None)
    assert epg.apply_custom_logos_to_epg_cache()
    result = epg.epg_cache["xml"]
    assert old not in result
    assert result.count(logos.get_logo_for_xmltv("ZDF HD")) == 2
