"""HTTP smoke tests against the real request handler."""
import json

import pytest

from conftest import http


@pytest.mark.parametrize("path", ["/", "/help", "/epg-browser", "/settings"])
def test_pages_render(server, path):
    status, body = http(server + path)
    assert status == 200 and "<html" in body.lower()


@pytest.mark.parametrize("path", ["/api/version", "/api/config", "/discover.json",
                                  "/lineup.json", "/api/record/status", "/api/interfaces"])
def test_api_endpoints_answer(server, path):
    status, _ = http(server + path)
    assert status == 200


def test_health_is_fast_and_reports_tuners(server):
    """Health must not probe receivers (dead box once failed the container healthcheck)."""
    import time
    t0 = time.time()
    status, body = http(server + "/api/health", timeout=3)
    d = json.loads(body)
    assert status == 200 and d["ok"] and time.time() - t0 < 1.5
    assert {"receivers", "tuners_free", "tuners_free_record", "uptime_sec"} <= d.keys()
    assert d["tuners_free_record"] >= d["tuners_free"]


def test_log_components_filter_live_and_history(server, monkeypatch, tmp_path):
    import logging
    import os
    from e2proxy import logs

    root = os.path.dirname(logs.__file__)
    for path, message in (("iptv_catalog.py", "IPTV test marker"),
                          ("receivers.py", "SAT test marker"),
                          ("recorder/engine.py", "Recorder test marker")):
        record = logs.log.makeRecord("e2proxy", logging.INFO, os.path.join(root, path),
                                     1, message, (), None)
        logs.log.handle(record)
    _, body = http(server + "/api/logs?level=INFO&n=all&component=iptv&component=recorder")
    entries = json.loads(body)["entries"]
    markers = {entry["msg"]: (entry["component"], entry["source"]) for entry in entries
               if entry["msg"].endswith("test marker")}
    assert markers == {"IPTV test marker": ("iptv", "iptv_catalog"),
                       "Recorder test marker": ("recorder", "recorder.engine")}
    assert json.loads(http(server + "/api/logs?component=none")[1])["entries"] == []
    assert http(server + "/api/logs?component=invalid")[0] == 400

    monkeypatch.setattr(logs, "DATA_DIR", str(tmp_path))
    (tmp_path / "e2proxy.log").write_text(
        "2026-12-05 12:00:00 [INFO] [component=iptv source=iptv_catalog] IPTV import\n"
        "2026-12-05 12:01:00 [WARNING] Old log without metadata\n"
        "2026-12-05 12:02:00 [INFO] [component=sat source=receivers] SAT event\n")
    _, body = http(server + "/api/logs/history?hours=all&component=iptv&component=unknown")
    entries = json.loads(body)["entries"]
    assert [(entry["component"], entry["msg"]) for entry in entries] == [
        ("iptv", "IPTV import"), ("unknown", "Old log without metadata")]
    assert http(server + "/api/logs/history?component=invalid")[0] == 400


def test_log_history_recent_scope_is_bounded_and_preserves_full_history(server, monkeypatch, tmp_path):
    from e2proxy import logs

    monkeypatch.setattr(logs, "DATA_DIR", str(tmp_path))
    current = ("2026-12-05 12:00:00 [INFO] [component=iptv source=iptv] Neuigkeiten ä\n")
    old = "2026-12-04 12:00:00 [INFO] [component=iptv source=iptv] Old entry\n"
    (tmp_path / "e2proxy.log").write_text(current, encoding="utf-8")
    (tmp_path / "e2proxy.log.2026-12-04.log").write_text(old, encoding="utf-8")
    _, body = http(server + "/api/logs/history?hours=all&component=iptv&scope=recent")
    state = json.loads(body)
    assert state["scope"] == "recent"
    assert [entry["msg"] for entry in state["entries"]] == ["Neuigkeiten ä"]
    _, body = http(server + "/api/logs/history?hours=all&component=iptv")
    assert [entry["msg"] for entry in json.loads(body)["entries"]] == ["Neuigkeiten ä", "Old entry"]
    assert http(server + "/api/logs/history?scope=invalid")[0] == 400
    (tmp_path / "e2proxy.log.2026-12-04.log").write_bytes((old + old).replace("\n", "\r").encode())
    entries = logs.get_log_entries_from_disk(components=["iptv"])
    assert [entry["msg"] for entry in entries] == ["Neuigkeiten ä", "Old entry", "Old entry"]

    prefix = b"x" * 100 + b"\n"
    tail = current.encode("utf-8")
    (tmp_path / "e2proxy.log").write_bytes(prefix + tail)
    for extra in (0, 10):
        entries = logs.get_log_entries_from_disk(components=["iptv"], recent_bytes=len(tail) + extra)
        assert [entry["msg"] for entry in entries] == ["Neuigkeiten ä"]
    assert logs.get_log_entries_from_disk(components=["iptv"], recent_bytes=10) == []
    with (tmp_path / "e2proxy.log.2026-01-01.log").open("wb") as archive:
        archive.truncate(139 * 1024 * 1024)
    with (tmp_path / "e2proxy.log").open("wb") as active:
        active.write(b"x" * (2 * 1024 * 1024) + b"\n" + tail)
    status, body = http(server + "/api/logs/history?hours=all&component=iptv&scope=recent", timeout=5)
    assert status == 200 and [entry["msg"] for entry in json.loads(body)["entries"]] == ["Neuigkeiten ä"]


def test_log_rotation_retains_old_archives_and_limits_new_backups(monkeypatch, tmp_path):
    from e2proxy import logs

    monkeypatch.setattr(logs, "DATA_DIR", str(tmp_path))
    handlers = []
    monkeypatch.setattr(logs.log, "addHandler", handlers.append)
    monkeypatch.setattr(logs.log, "info", lambda *args: None)
    old = tmp_path / "e2proxy.log.2000-01-01.log"
    old.write_text("archive", encoding="utf-8")
    old_unextended = tmp_path / "e2proxy.log.2000-01-02"
    old_unextended.write_text("older archive", encoding="utf-8")
    for day in range(1, 8):
        (tmp_path / f"e2proxy.log.2000-01-{day:02d}.managed").write_text("new backup", encoding="utf-8")
    logs._setup_file_logging(retention_days=5)
    handler = handlers[0]
    try:
        handler.doRollover()
        retained = list(tmp_path.glob("e2proxy.log.2000-01-*"))
        assert old.read_text(encoding="utf-8") == "archive"
        assert old_unextended.read_text(encoding="utf-8") == "older archive"
        assert len([p for p in retained if p.name.endswith(".managed")]) == 4
    finally:
        handler.close()


def test_log_selftest_reports_which_endpoint_timed_out(monkeypatch):
    import selftest

    def get(path):
        if "/history" in path:
            raise TimeoutError("timed out")
        return 200, '{"ok": true, "entries": []}'

    monkeypatch.setattr(selftest, "get", get)
    with pytest.raises(RuntimeError, match=r"/api/logs/history.*TimeoutError"):
        selftest.check_log_filter()


def test_iptv_favorite_selftest_does_not_overwrite_configuration(monkeypatch, tmp_path):
    import selftest
    from e2proxy import config

    path = tmp_path / "config.json"
    original = b'{"receivers":[{"id":"sat"}],"device_profiles":{"web":{}}}'
    path.write_bytes(original)
    monkeypatch.setattr(config, "CONFIG_FILE", str(path))
    monkeypatch.setattr(config, "_config", {})
    selftest.check_iptv_favorite()
    assert path.read_bytes() == original
    assert config._config == {}


def test_container_selftest_does_not_modify_persistent_data(server, tmp_path):
    import threading
    import os
    import subprocess
    import sys

    original = {
        "config.json": b'{"receivers":[{"id":"sat"}],"device_profiles":{"web":{}}}',
        "favorites.json": b'[{"ref":"1:0:1:A:"}]',
        "iptv.json": b'{"providers":[]}',
    }
    for name, contents in original.items():
        (tmp_path / name).write_bytes(contents)
    from e2proxy.logo_server import LogoHandler, LogoServer
    logo_server = LogoServer(("127.0.0.1", 0), LogoHandler)
    thread = threading.Thread(target=logo_server.serve_forever, daemon=True)
    thread.start()
    try:
        env = {**os.environ, "E2PROXY_DATA_DIR": str(tmp_path), "E2PROXY_SELFTEST_URL": server,
               "E2PROXY_SELFTEST_LOGO_URL": f"http://127.0.0.1:{logo_server.server_port}"}
        result = subprocess.run([sys.executable, "selftest.py"], env=env, capture_output=True,
                                text=True, timeout=180)
    finally:
        logo_server.shutdown()
        logo_server.server_close()
        thread.join()
    assert result.returncode == 0, result.stdout + result.stderr
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == original


def test_unknown_routes_404(server):
    assert http(server + "/api/does-not-exist", "POST", {})[0] == 404
    assert http(server + "/api/does-not-exist", "PUT", {})[0] == 404


def test_recorder_api_toggle(server, monkeypatch):
    """Recorder API exists only while enabled; settings stay reachable to enable it."""
    monkeypatch.setattr("e2proxy.extensions.start_all", lambda: None)  # no background loops
    assert http(server + "/api/recorder/series")[0] == 404
    status, body = http(server + "/api/recorder/settings", "POST", {"enabled": True, "pre_buffer_sec": "45"})
    assert status == 200 and json.loads(body)["settings"]["pre_buffer_sec"] == 45
    try:
        assert http(server + "/api/recorder/series")[0] == 200
        status, body = http(server + "/api/recorder/series", "POST", {"name": "", "channel_ref": ""})
        assert status == 400
    finally:
        http(server + "/api/recorder/settings", "POST", {"enabled": False})
    assert http(server + "/api/recorder/series")[0] == 404


def test_recording_stream_not_counted_in_usage(server, monkeypatch):
    """v5.1: the recorder's own ffmpeg (/stream?preacquired=…) showed up as a
    'ffmpeg/Lavf' device in the usage report – only real viewers count."""
    from e2proxy import http_proxy, receivers
    booked = []
    monkeypatch.setattr(http_proxy, "record_usage_session", lambda *a, **k: booked.append(a))
    monkeypatch.setattr(http_proxy, "do_zap", lambda *a, **k: False)
    monkeypatch.setattr(http_proxy, "get_device_profile", lambda name: None)
    monkeypatch.setattr(http_proxy, "get_transcode_profile", lambda name: {"codec": "pass"})
    epoch = receivers.acquire_receiver("rx1", "127.0.0.1", service_ref="1:0:1:A:")
    try:
        status, _ = http(server + "/stream?ref=1:0:1:A:&profile=pass&preacquired=rx1")
        assert status == 502 and booked == []
    finally:
        receivers.release_receiver("rx1", epoch)


def test_stream_requests_ask_for_stream_receiver(server, monkeypatch):
    """v5.2: live streams allocate with purpose="stream" (Settings → Receivers → Stream)."""
    import e2proxy.http_proxy as hp
    seen = []
    monkeypatch.setattr(hp, "get_free_receiver", lambda *a, **k: seen.append(k.get("purpose")))
    status, _ = http(server + "/prezap?ref=1:0:1:1:1:1:1:0:0:0:")
    assert status == 200 and seen == ["stream"]


def test_config_roundtrip_keeps_receiver_roles(server):
    _, body = http(server + "/api/config")
    cfg = json.loads(body)
    cfg["receivers"][0].update(stream=True, record=True)
    assert json.loads(http(server + "/api/config", "POST", cfg)[1])["ok"]
    try:
        rx = json.loads(http(server + "/api/config")[1])["receivers"][0]
        assert rx["stream"] is True and rx["record"] is True
        _, page = http(server + "/settings")
        assert '<td data-rx-role="stream"><span class="tag green">stream</span></td>' in page
        assert '<td data-rx-role="record"><span class="tag red">record</span></td>' in page
    finally:
        cfg["receivers"][0].update(stream=False, record=False)
        http(server + "/api/config", "POST", cfg)


def test_config_post_drops_legacy_default_flag(server):
    """v5.3: only Stream/Record exist; a posted "default" becomes the free roles."""
    cfg = json.loads(http(server + "/api/config")[1])
    cfg["receivers"][0].update(default=True, stream=False, record=False)
    assert json.loads(http(server + "/api/config", "POST", cfg)[1])["ok"]
    try:
        rx = json.loads(http(server + "/api/config")[1])["receivers"][0]
        assert "default" not in rx and rx["stream"] is True and rx["record"] is True
        assert "<th>Default</th>" not in http(server + "/settings")[1]
    finally:
        cfg["receivers"][0].update(stream=False, record=False)
        cfg["receivers"][0].pop("default", None)
        http(server + "/api/config", "POST", cfg)


def test_iptv_lives_on_one_page_and_logos_link_home(server):
    import urllib.parse
    from http.client import HTTPConnection
    host = urllib.parse.urlsplit(server).netloc
    for legacy in ("/favorites", "/settings/senders"):
        conn = HTTPConnection(host, timeout=5)
        conn.request("GET", legacy)
        response = conn.getresponse()
        assert response.status == 302 and response.getheader("Location") == "/iptv?tab=channels"
        conn.close()
    settings = http(server + "/settings")[1]
    for marker in ('id="tab-iptv"', 'id="iptv-password"', 'id="xtream-enabled"',
                   "iptv-jellyfin-url", "/settings/senders", "loadIptv()"):
        assert marker not in settings
    main = http(server + "/")[1]
    assert 'href="/iptv"' in main and "/settings/senders" not in main
    for path in ("/", "/help", "/settings", "/epg-browser", "/iptv",
                 "/iptv?tab=channels", "/iptv?tab=settings"):
        assert '<a class="logo" href="/"' in http(server + path)[1], path
