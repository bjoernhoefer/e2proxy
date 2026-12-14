"""Configuration backups: contents, encryption, pre-rollout trigger, retention, API."""
import io
import json
import os
import shutil
import sqlite3
import subprocess
import tarfile
import time
import urllib.parse
import urllib.request

import pytest

from e2proxy import backup
from conftest import http

needs_openssl = pytest.mark.skipif(not shutil.which("openssl"), reason="openssl not installed")


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(backup, "MIN_FREE_BYTES", 0)
    (tmp_path / "config.json").write_text(json.dumps({"receivers": [{"id": "rx1", "default": True}]}))
    (tmp_path / "favorites.json").write_text("[]")
    (tmp_path / "iptv.json").write_text(json.dumps({"providers": [{"password": "secret"}]}))
    (tmp_path / "logo_server.key").write_bytes(b"synthetic-key")
    (tmp_path / "custom_logos").mkdir()
    (tmp_path / "custom_logos" / "a.png").write_bytes(b"png")
    (tmp_path / "recorder").mkdir()
    (tmp_path / "recorder" / "series.json").write_text("[]")
    (tmp_path / "epg_cache.xml").write_text("<tv/>")             # cache – excluded
    (tmp_path / "e2proxy.log").write_text("log")                 # log – excluded
    db = sqlite3.connect(tmp_path / "iptv_plex.sqlite3")
    db.execute("CREATE TABLE movies (item_id TEXT)")
    db.execute("INSERT INTO movies VALUES ('m1')")
    db.commit()                                                  # connection stays open, like the live app
    yield tmp_path
    db.close()


def _members(path):
    with tarfile.open(path) as tar:
        return {m.name: (tar.extractfile(m).read() if m.isfile() else None) for m in tar.getmembers()}


def test_backup_contains_configuration_but_not_caches(data):
    info = backup.create("manual")
    assert info["kind"] == "manual" and not info["encrypted"] and info["size"] > 0
    path = data / "backups" / info["name"]
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    files = _members(path)
    assert {"config.json", "favorites.json", "iptv.json", "custom_logos/a.png",
            "recorder/series.json", "iptv_plex.sqlite3", "logo_server.key", backup.MANIFEST} <= set(files)
    assert files["logo_server.key"] == b"synthetic-key"
    assert b"secret" in files["iptv.json"]                       # IPTV passwords in plain text by design
    assert not {"epg_cache.xml", "e2proxy.log"} & set(files)
    assert not any(n.startswith("backups") for n in files)
    snap = data / "snap.sqlite3"
    snap.write_bytes(files["iptv_plex.sqlite3"])
    assert sqlite3.connect(snap).execute("SELECT item_id FROM movies").fetchall() == [("m1",)]
    assert json.loads(files[backup.MANIFEST])["kind"] == "manual"


@needs_openssl
def test_encrypted_backup_decrypts_with_plain_openssl(data):
    backup.set_password("pä ss")
    info = backup.create("manual")
    assert info["encrypted"] and info["name"].endswith(".tar.gz.enc")
    enc = data / "backups" / info["name"]
    assert enc.read_bytes().startswith(b"Salted__")
    out = data / "out.tar.gz"
    cmd = ["openssl", "enc", "-d", *backup.OPENSSL_ARGS[:-1], "-in", str(enc), "-out", str(out), "-pass"]
    assert subprocess.run(cmd + ["pass:pä ss"], capture_output=True).returncode == 0
    assert "config.json" in _members(out)
    wrong = subprocess.run(cmd + ["pass:wrong"], capture_output=True)
    assert wrong.returncode != 0 or not tarfile.is_tarfile(out)
    assert " ".join(backup.OPENSSL_ARGS[:-1]) in backup.DECRYPT_HINT


def test_rollout_backup_only_when_build_changes(data):
    first = backup.backup_before_rollout("7.4+main.aaa")
    assert first["kind"] == "auto" and first["version"] == "unknown"
    assert backup.backup_before_rollout("7.4+main.aaa") is None
    second = backup.backup_before_rollout("7.5+main.bbb")
    assert second["version"] == "7.4_main.aaa"                   # labelled with the build that wrote the data
    assert "rx1" in _members(data / "backups" / second["name"])["config.json"].decode()


def test_corrupt_password_file_never_falls_back_to_plain_text(data):
    (data / "backups").mkdir()
    (data / "backups" / "settings.json").write_text("[]")
    with pytest.raises(backup.BackupError):
        backup.create("manual")
    assert backup.list_backups() == []
    assert any(p.name.startswith("settings.json.corrupt-") for p in (data / "backups").iterdir())


def test_rollout_backup_without_openssl_still_snapshots(data, monkeypatch):
    backup._ensure_dir()
    (data / "backups" / "settings.json").write_text(json.dumps({"password": "pw"}))
    monkeypatch.setattr(backup.shutil, "which", lambda name: None)
    info = backup.backup_before_rollout("8+x")
    assert info and not info["encrypted"]


def test_password_limit_counts_bytes():
    with pytest.raises(backup.BackupError):
        backup.set_password("ä" * 501)                           # 1002 bytes > openssl's stdin/fd limit


def test_damaged_sqlite_does_not_cost_the_config_backup(data):
    (data / "iptv_plex.sqlite3").unlink()
    (data / "iptv_plex.sqlite3").write_bytes(b"not a database" * 100)
    files = _members(data / "backups" / backup.create("manual")["name"])
    assert "config.json" in files and "iptv_plex.sqlite3" not in files
    assert json.loads(files[backup.MANIFEST])["skipped"] == ["iptv_plex.sqlite3"]


def test_failed_encryption_and_stale_leftovers_leave_no_files(data, monkeypatch):
    backup._ensure_dir()
    (data / "backups" / ".tmp-old").write_text("x")             # left over after power loss
    (data / "backups" / ".backup-old").mkdir()
    backup.cleanup_stale()
    assert list((data / "backups").iterdir()) == []

    def boom(dst, password, write):
        raise backup.BackupError("encryption failed")
    (data / "backups" / "settings.json").write_text(json.dumps({"password": "pw"}))
    monkeypatch.setattr(backup, "_write_encrypted", boom)
    with pytest.raises(backup.BackupError):
        backup.create("manual")
    assert [p.name for p in (data / "backups").iterdir()] == ["settings.json"]


def test_symlinked_backup_is_neither_listed_nor_served(data):
    backup._ensure_dir()
    name = "e2proxy-manual-20260101T000000Z-x.tar.gz"
    os.symlink(data / "config.json", data / "backups" / name)
    assert backup.list_backups() == []
    with pytest.raises(backup.BackupError):
        backup.path_for(name)


def test_low_disk_space_refuses_backup(data, monkeypatch):
    monkeypatch.setattr(backup, "MIN_FREE_BYTES", 1 << 62)
    with pytest.raises(backup.BackupError, match="space"):
        backup.create("manual")


def test_rollout_backup_skipped_on_fresh_data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "DATA_DIR", str(tmp_path))
    assert backup.backup_before_rollout("1+x") is None
    assert backup.list_backups() == [] and (tmp_path / "backups" / "last_build").read_text() == "1+x"


def test_rollout_backup_failure_does_not_raise_and_retries(data, monkeypatch):
    monkeypatch.setattr(backup, "create", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    assert backup.backup_before_rollout("9+x") is None
    assert not (data / "backups" / "last_build").exists()


def test_app_backs_up_before_config_is_loaded():
    import inspect
    from e2proxy import app
    src = inspect.getsource(app.run)
    assert src.index("backup.backup_before_rollout()") < src.index("load_config()")


def _fake(directory, kind, age_days, now, n):
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(now - age_days * 86400))
    name = f"e2proxy-{kind}-{stamp}-v{n}.tar.gz"
    (directory / name).write_bytes(b"x")
    return name


def test_retention(data):
    d = data / "backups"
    d.mkdir()
    now = time.time()
    autos = [_fake(d, "auto", i, now, i) for i in range(12)]
    manual = [_fake(d, "manual", i, now, i) for i in range(11)] + [_fake(d, "manual", 200, now, 99)]
    old_recent = backup.prune(manual=False, now=now)
    assert sorted(old_recent) == sorted(autos[10:])               # auto: newest 10 kept, manual untouched
    removed = backup.prune(manual=True, now=now)
    assert sorted(removed) == sorted([manual[-1], manual[10]])   # > 6 months, then beyond newest 10
    kinds = [b["kind"] for b in backup.list_backups()]
    assert kinds.count("auto") == 10 and kinds.count("manual") == 10


def test_auto_backup_prunes_to_ten(data):
    for _ in range(12):
        backup.create("auto", version="v")
    assert len(backup.list_backups()) == 10


def test_backup_api(server, data):
    status, body = http(server + "/api/backups", "POST", {})
    assert status == 200
    name = json.loads(body)["backup"]["name"]
    listing = json.loads(http(server + "/api/backups")[1])
    assert [b["name"] for b in listing["backups"]] == [name] and listing["encrypted"] is False
    with urllib.request.urlopen(server + "/api/backups/download?name=" + urllib.parse.quote(name)) as r:
        assert "attachment" in r.headers["Content-Disposition"]
        assert tarfile.open(fileobj=io.BytesIO(r.read())).getmember("config.json")
    for bad in ("../config.json", "config.json", "e2proxy-manual-20260101T000000Z-x.tar.gz"):
        assert http(server + "/api/backups/download?name=" + urllib.parse.quote(bad))[0] in (400, 404)
        assert http(server + "/api/backups/delete", "POST", {"name": bad})[0] in (400, 404)
    assert os.path.exists(data / "config.json")
    assert http(server + "/api/backups/settings", "POST", {"password": ""})[0] == 400
    assert http(server + "/api/backups/settings", "POST", {"password": "a\nb"})[0] == 400
    assert http(server + "/api/backups/delete", "POST", {"name": 123})[0] == 400
    assert http(server + "/api/backups/delete", "POST", {"name": name})[0] == 200
    assert json.loads(http(server + "/api/backups")[1])["backups"] == []


@needs_openssl
def test_backup_api_password_never_returned(server, data):
    assert http(server + "/api/backups/settings", "POST", {"password": "topsecret"})[0] == 200
    body = http(server + "/api/backups")[1]
    assert json.loads(body)["encrypted"] is True and "topsecret" not in body
    assert "topsecret" not in http(server + "/api/config")[1]
    assert json.loads(http(server + "/api/backups/settings", "POST", {"clear": True})[1])["encrypted"] is False
