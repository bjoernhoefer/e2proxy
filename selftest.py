#!/usr/bin/env python3
"""Container selftest – run by CI (test.yml) and by pi-deploy on the Pi before a
rollout is accepted:  docker exec <container> python3 /app/selftest.py

Exit 0 = healthy. Checks only what must hold on every host, without a receiver:
API health, WebUI served + its embedded JS self-check, ffmpeg can transcode
with the codecs the stream profiles use.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from unittest.mock import patch

BASE = os.environ.get("E2PROXY_SELFTEST_URL", "http://127.0.0.1:8888")


def get(path, timeout=5):
    with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
        return r.status, r.read().decode("utf-8", "replace")


def check_health():
    deadline = time.time() + 60
    while True:
        try:
            status, body = get("/api/health")
            assert status == 200 and json.loads(body).get("ok"), body[:200]
            return
        except Exception:
            if time.time() > deadline:
                raise
            time.sleep(2)


def check_ui():
    for path in ("/", "/settings", "/epg-browser"):
        status, body = get(path, timeout=15)
        assert status == 200 and "</html>" in body.lower(), f"{path}: {status}"
        if path == "/settings":   # v5.2/5.3: only receiver roles Stream / Record
            assert "applyReceiverRoles" in body and ">Record</th>" in body, "receiver roles missing"
            assert "<th>Default</th>" not in body, "legacy Default column still shown"
            assert 'id="tab-iptv"' in body and 'id="iptv-password"' in body, "IPTV settings missing"


def check_iptv_settings():
    from e2proxy import iptv
    from e2proxy.extensions import Request

    with tempfile.TemporaryDirectory() as d, \
         patch.object(iptv, "DATA_DIR", d), \
         patch.object(iptv, "SETTINGS_FILE", os.path.join(d, "iptv.json")):
        req = Request("POST", "/api/iptv/settings", {}, {
            "url": "https://example.invalid", "username": "test", "password": "test",
            "expires": ""}, "127.0.0.1")
        assert iptv.save_settings(req)["ok"]
        public = iptv.get_settings(req)
        assert public["has_password"] and "password" not in public
        assert iptv.delete_settings(req)["ok"] and not iptv.get_settings(req)["has_password"]


def check_webui_selfcheck():
    with tempfile.TemporaryDirectory() as d:
        r = subprocess.run([sys.executable, "-m", "e2proxy", "--selfcheck"], cwd="/app",
                           env={**os.environ, "E2PROXY_DATA_DIR": d},
                           capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, (r.stdout + r.stderr)[-1500:]


def check_plex_lineup():
    from e2proxy import hdhr

    refs = ["1:0:1:A:1:1:1:0:0:0:", "1:0:1:B:1:1:1:0:0:0:"]
    channels = [{"name": name, "ref": ref} for name, ref in zip(("A", "B"), refs)]
    with patch.object(hdhr, "get_channels", return_value=channels), \
         patch.object(hdhr, "get_favorites", side_effect=[channels, channels[::-1]]), \
         patch.object(hdhr, "get_proxy_host", return_value="localhost"), \
         patch.object(hdhr, "get_proxy_port", return_value=8888):
        first = hdhr.build_hdhr_lineup()
        second = hdhr.build_hdhr_lineup()
    for ref, row in zip(refs, first):
        assert row["GuideNumber"] == hdhr.ref_to_channel_id(ref)
        assert urllib.parse.parse_qs(urllib.parse.urlsplit(row["URL"]).query)["ref"] == [ref]
    assert {row["GuideName"]: row["GuideNumber"] for row in first} == {
        row["GuideName"]: row["GuideNumber"] for row in second}


def check_transcode():
    """Same codec path as the H.264 stream profile, 2 s of test video in < 60 s."""
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
           "-f", "lavfi", "-i", "testsrc=duration=2:size=640x360:rate=25",
           "-f", "lavfi", "-i", "sine=duration=2",
           "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", "-f", "mpegts", "-"]
    t0 = time.time()
    r = subprocess.run(cmd, capture_output=True, timeout=60)
    assert r.returncode == 0 and len(r.stdout) > 10_000, r.stderr.decode()[-500:]
    return time.time() - t0


def main():
    checks = [("health", check_health), ("ui", check_ui), ("iptv-settings", check_iptv_settings),
              ("plex-lineup", check_plex_lineup),
              ("webui-selfcheck", check_webui_selfcheck), ("transcode", check_transcode)]
    failed = 0
    for name, fn in checks:
        try:
            res = fn()
            print(f"OK   {name}" + (f" ({res:.1f}s)" if isinstance(res, float) else ""))
        except Exception as e:  # report all checks, not only the first failure
            failed += 1
            print(f"FAIL {name}: {e}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
