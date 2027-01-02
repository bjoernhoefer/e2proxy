"""Configuration backups: manual (Settings → Backup) and automatic before a new build runs.

A backup is a ``.tar.gz`` of every configuration-relevant file in ``DATA_DIR``
(caches, logs, statistics and recordings are left out). With a backup password
the archive is encrypted exactly like pfSense/OPNsense configuration backups:
``openssl enc -aes-256-cbc -md sha256 -pbkdf2 -iter 500000 -salt``, so it can
be decrypted on any machine without e2proxy::

    openssl enc -d -aes-256-cbc -md sha256 -pbkdf2 -iter 500000 \\
        -in e2proxy-….tar.gz.enc -out backup.tar.gz

Retention: automatic (pre-rollout) backups keep the newest ``KEEP_AUTO``;
manual backups are checked daily – older than ``MANUAL_MAX_AGE_DAYS`` or beyond
the newest ``KEEP_MANUAL`` are removed.
"""
from __future__ import annotations

import datetime
import gzip
import io
import json
import os
import pathlib
import re
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
import threading
import time

from e2proxy import extensions
from e2proxy.logs import log
from e2proxy.paths import DATA_DIR
from e2proxy.version import INTERNAL_VERSION

KEEP_AUTO = 10
KEEP_MANUAL = 10
MANUAL_MAX_AGE_DAYS = 183           # ~6 months
CHECK_INTERVAL = 86400              # daily retention check
MAX_PASSWORD_BYTES = 1000
MIN_FREE_BYTES = 64 * 1024 * 1024   # never fill the SD card with backups
OPENSSL_ARGS = ["-aes-256-cbc", "-md", "sha256", "-pbkdf2", "-iter", "500000", "-salt"]
DECRYPT_HINT = "openssl enc -d " + " ".join(OPENSSL_ARGS[:-1]) + " -in <file>.tar.gz.enc -out backup.tar.gz"

FILES = ("config.json", "config_default.json", "favorites.json", "iptv.json", "xtream.json", "routing.json", "logo_server.key",
         "jellyfin_sync.json", "node.json", "online_epg.json", "wurlitzer.json", "wurlitzer_access.json",
         "custom_logos.json", "custom_logo_sources.json", "logo_aliases.json", "wurlitzer_users.json",
         "recorder/series.json", "recorder/recordings.json")
DIRS = ("custom_logos",)
SQLITE = ("iptv_plex.sqlite3",)     # VOD selections + folders (snapshot via SQLite backup API)
MANIFEST = "e2proxy-backup.json"

_NAME_RE = re.compile(r"^e2proxy-(auto|manual)-(\d{8}T\d{6}Z)-([A-Za-z0-9._-]{1,80})\.tar\.gz(\.enc)?$")
_lock = threading.RLock()
_state = {"last_check": None}


class BackupError(Exception):
    pass


def backup_dir() -> str:
    return os.path.join(DATA_DIR, "backups")


def _settings_file() -> str:
    return os.path.join(backup_dir(), "settings.json")


def _marker_file() -> str:
    return os.path.join(backup_dir(), "last_build")


def _ensure_dir() -> str:
    path = backup_dir()
    os.makedirs(path, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def _write_private(path: str, text: str) -> None:
    directory = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


# ── Password (stored outside config.json, never returned by the API) ──

def _password() -> str:
    """Configured backup password ("" = unencrypted). A damaged settings file is
    quarantined and raises, so backups never silently fall back to plain text."""
    path = _settings_file()
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("not an object")
        return str(data.get("password") or "")
    except FileNotFoundError:
        return ""
    except (OSError, ValueError) as e:
        try:
            os.replace(path, f"{path}.corrupt-{int(time.time())}")
        except OSError:
            pass
        raise BackupError(f"backup settings unreadable ({e}) – set the backup password again") from e


def set_password(password: str) -> None:
    password = password or ""
    # openssl reads at most 1023 bytes of a password from a file descriptor
    if len(password.encode()) > MAX_PASSWORD_BYTES or "\n" in password or "\r" in password:
        raise BackupError(f"invalid password (max. {MAX_PASSWORD_BYTES} bytes, single line)")
    if password and not openssl_available():
        raise BackupError("openssl not installed – encryption unavailable")
    with _lock:
        _ensure_dir()
        _write_private(_settings_file(), json.dumps({"password": password}))


def openssl_available() -> bool:
    return shutil.which("openssl") is not None


# ── Listing / naming ──────────────────────────────────────

def _parse(name: str) -> dict | None:
    m = _NAME_RE.match(name)
    if not m:
        return None
    created = datetime.datetime.strptime(m.group(2), "%Y%m%dT%H%M%SZ").replace(tzinfo=datetime.timezone.utc)
    return {"name": name, "kind": m.group(1), "created": int(created.timestamp()),
            "version": m.group(3), "encrypted": bool(m.group(4))}


def list_backups() -> list[dict]:
    try:
        entries = os.scandir(backup_dir())
    except FileNotFoundError:
        return []
    items = []
    with entries:
        for entry in entries:
            info = _parse(entry.name)
            if info and entry.is_file(follow_symlinks=False):
                st = entry.stat(follow_symlinks=False)
                info["size"] = st.st_size
                items.append((info["created"], st.st_mtime_ns, info["name"], info))
    return [item[-1] for item in sorted(items, key=lambda i: i[:3], reverse=True)]


def path_for(name: str) -> str:
    """Absolute path of an existing backup; raises for unknown/unsafe names."""
    if not isinstance(name, str) or not _parse(name):
        raise BackupError("invalid backup name")
    path = os.path.join(backup_dir(), name)
    if os.path.islink(path) or not os.path.isfile(path):
        raise BackupError("backup not found")
    return path


def _label(version: str) -> str:
    return (re.sub(r"[^A-Za-z0-9._-]", "_", version or "unknown").strip("._-") or "unknown")[:60]


def cleanup_stale() -> None:
    """Remove temporary leftovers of a backup interrupted by power loss or a kill."""
    try:
        entries = list(os.scandir(backup_dir()))
    except FileNotFoundError:
        return
    for entry in entries:
        if entry.name.startswith((".backup-", ".tmp-")):
            try:
                if entry.is_dir(follow_symlinks=False):
                    shutil.rmtree(entry.path, ignore_errors=True)
                else:
                    os.unlink(entry.path)
                log.info(f"Backup: verwaiste Temp-Datei entfernt: {entry.name}")
            except OSError:
                pass


# ── Create ────────────────────────────────────────────────

def _sqlite_snapshot(src: str, dst: str) -> None:
    source = sqlite3.connect(pathlib.Path(src).as_uri() + "?mode=ro", uri=True, timeout=2)
    try:
        target = sqlite3.connect(dst)
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()


def _scratch_dir(directory: str) -> str:
    """Scratch space for SQLite snapshots: RAM (/dev/shm) if available, else the backup dir."""
    for base in ("/dev/shm", directory):
        try:
            return tempfile.mkdtemp(prefix=".backup-", dir=base)
        except OSError:
            continue
    raise BackupError("no scratch space for backup")


def _user_stores() -> tuple:
    """Per-user Wurlitzer selections (no import of iptv_vod: backups run before config load)."""
    try:
        names = os.listdir(os.path.join(DATA_DIR, "wurlitzer_users"))
    except FileNotFoundError:
        return ()
    return tuple(f"wurlitzer_users/{name}" for name in sorted(names) if name.endswith(".sqlite3"))


def _write_archive(out, kind: str, version: str, scratch: str) -> list[str]:
    included, skipped = [], []
    with gzip.GzipFile(fileobj=out, mode="wb", compresslevel=6) as gz, \
         tarfile.open(fileobj=gz, mode="w|") as tar:
        for rel in FILES:
            path = os.path.join(DATA_DIR, rel)
            if os.path.isfile(path):
                tar.add(path, arcname=rel)
                included.append(rel)
        for rel in DIRS:
            path = os.path.join(DATA_DIR, rel)
            if os.path.isdir(path):
                tar.add(path, arcname=rel)
                included.append(rel + "/")
        for rel in SQLITE + _user_stores():
            path = os.path.join(DATA_DIR, rel)
            if os.path.isfile(path):
                snap = os.path.join(scratch, os.path.basename(rel))
                try:
                    _sqlite_snapshot(path, snap)
                except sqlite3.Error as e:   # damaged/locked DB must not cost the config backup
                    log.warning(f"Backup: {rel} übersprungen ({e})")
                    skipped.append(rel)
                    continue
                tar.add(snap, arcname=rel)
                included.append(rel)
        manifest = json.dumps({"format": 1, "kind": kind, "version": version,
                               "created": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                               "files": included, "skipped": skipped}, indent=1).encode()
        info = tarfile.TarInfo(MANIFEST)
        info.size, info.mtime, info.mode = len(manifest), int(time.time()), 0o600
        tar.addfile(info, io.BytesIO(manifest))
    return included


def _write_encrypted(dst: str, password: str, write) -> list[str]:
    """Stream the archive through ``openssl enc`` – no plain-text copy touches the disk."""
    exe = shutil.which("openssl")
    if not exe:
        raise BackupError("openssl not installed – cannot encrypt backup")
    r, w = os.pipe()
    try:
        os.write(w, password.encode())
    finally:
        os.close(w)
    try:
        proc = subprocess.Popen([exe, "enc", "-e", *OPENSSL_ARGS, "-out", dst, "-pass", f"fd:{r}"],
                                stdin=subprocess.PIPE, stderr=subprocess.PIPE, pass_fds=(r,))
    finally:
        os.close(r)
    try:
        included = write(proc.stdin)
        proc.stdin.close()
        err = proc.stderr.read()
        if proc.wait(timeout=300) != 0:
            raise BackupError("encryption failed: " + err.decode(errors="replace")[-200:])
        return included
    except BaseException:
        proc.kill()
        proc.wait()
        raise


def _check_space(directory: str) -> None:
    free = shutil.disk_usage(directory).free
    if free < MIN_FREE_BYTES:
        raise BackupError(f"not enough free disk space for a backup ({free // 1048576} MB free)")


def create(kind: str = "manual", version: str | None = None, encrypt: bool = True) -> dict:
    """Write a new backup and return its listing entry."""
    if kind not in ("auto", "manual"):
        raise BackupError("invalid kind")
    with _lock:
        started = time.monotonic()
        directory = _ensure_dir()
        _check_space(directory)
        password = _password() if encrypt else ""
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        label = _label(version or INTERNAL_VERSION)
        suffix = ".tar.gz.enc" if password else ".tar.gz"
        name, n = f"e2proxy-{kind}-{stamp}-{label}{suffix}", 1
        while os.path.exists(os.path.join(directory, name)):
            n += 1
            name = f"e2proxy-{kind}-{stamp}-{label}-{n}{suffix}"
        scratch = _scratch_dir(directory)
        fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=directory)
        os.close(fd)
        try:
            def write(out):
                return _write_archive(out, kind, version or INTERNAL_VERSION, scratch)
            if password:
                included = _write_encrypted(tmp, password, write)
            else:
                with open(tmp, "wb") as out:
                    included = write(out)
            with open(tmp, "rb+") as f:
                os.fsync(f.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, os.path.join(directory, name))
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
            if os.path.exists(tmp):
                os.unlink(tmp)
        log.info(f"Backup erstellt: {name} ({len(included)} Einträge"
                 f"{', verschlüsselt' if password else ''}, {time.monotonic() - started:.1f}s)")
        if kind == "auto":
            prune(manual=False)
        return next(b for b in list_backups() if b["name"] == name)


def delete(name: str) -> None:
    with _lock:
        os.unlink(path_for(name))
    log.info(f"Backup gelöscht: {name}")


# ── Retention ─────────────────────────────────────────────

def prune(manual: bool = True, now: float | None = None) -> list[str]:
    """Apply retention. Automatic: newest KEEP_AUTO. Manual (daily): ≤ MANUAL_MAX_AGE_DAYS, newest KEEP_MANUAL."""
    now = time.time() if now is None else now
    removed = []
    with _lock:
        items = list_backups()
        doomed = [b for b in items if b["kind"] == "auto"][KEEP_AUTO:]
        if manual:
            keep = [b for b in items if b["kind"] == "manual"]
            doomed += [b for b in keep if now - b["created"] > MANUAL_MAX_AGE_DAYS * 86400]
            keep = [b for b in keep if b not in doomed]
            doomed += keep[KEEP_MANUAL:]
        for b in doomed:
            try:
                os.unlink(os.path.join(backup_dir(), b["name"]))
                removed.append(b["name"])
            except OSError as e:
                log.warning(f"Backup {b['name']} konnte nicht gelöscht werden: {e}")
        if manual:
            _state["last_check"] = int(now)
    if removed:
        log.info(f"Backup-Aufbewahrung: {len(removed)} alte Sicherung(en) entfernt: {', '.join(removed)}")
    return removed


def maintenance_loop(interval: float = CHECK_INTERVAL, stop: threading.Event | None = None) -> None:
    stop = stop or threading.Event()
    while not stop.is_set():
        try:
            cleanup_stale()
            prune(manual=True)
        except Exception as e:
            log.error(f"Backup-Aufbewahrung fehlgeschlagen: {e}")
        stop.wait(interval)


# ── Pre-rollout backup ────────────────────────────────────

def backup_before_rollout(current: str = INTERNAL_VERSION) -> dict | None:
    """Back up the data left by the previous build before this build touches it.

    Called in ``app.run`` before the configuration is loaded/migrated. The data
    is labelled with the build that wrote it. Never raises: a failed backup must
    not keep the service down (it is retried on the next start).
    """
    try:
        try:
            with open(_marker_file(), encoding="utf-8") as f:
                previous = f.read().strip()
        except FileNotFoundError:
            previous = ""
        if previous == current:
            return None
        info = None
        cleanup_stale()
        if any(os.path.exists(os.path.join(DATA_DIR, rel)) for rel in FILES + DIRS + SQLITE):
            label = previous or "unknown"
            try:
                info = create("auto", version=label)
            except BackupError as e:
                if "space" in str(e):
                    raise
                # e.g. openssl missing or password file damaged: an unencrypted
                # local snapshot beats none before the new build migrates the data
                log.warning(f"Verschlüsseltes Rollout-Backup fehlgeschlagen ({e}) – sichere unverschlüsselt")
                info = create("auto", version=label, encrypt=False)
            log.info(f"Backup vor Rollout {previous or '?'} → {current}: {info['name']}")
        _ensure_dir()
        _write_private(_marker_file(), current)
        return info
    except Exception as e:
        log.error(f"Backup vor Rollout fehlgeschlagen (wird beim nächsten Start wiederholt): {e}")
        return None


# ── API ───────────────────────────────────────────────────

def _start() -> None:
    threading.Thread(target=maintenance_loop, daemon=True, name="backup-retention").start()


extensions.register(extensions.Extension(name="backup", start=_start))


def _error(e: Exception):
    status = 404 if str(e) == "backup not found" else 400
    return {"ok": False, "error": str(e)}, status


@extensions.route("GET", "/api/backups")
def api_list(req):
    try:
        encrypted, warning = bool(_password()), ""
    except BackupError as e:
        encrypted, warning = False, str(e)
    usage = shutil.disk_usage(_ensure_dir())
    return {"ok": True, "backups": list_backups(), "encrypted": encrypted, "warning": warning,
            "disk_free": usage.free,
            "openssl": openssl_available(), "keep_auto": KEEP_AUTO, "keep_manual": KEEP_MANUAL,
            "manual_max_age_days": MANUAL_MAX_AGE_DAYS, "last_check": _state["last_check"],
            "decrypt_hint": DECRYPT_HINT}


@extensions.route("POST", "/api/backups")
def api_create(req):
    try:
        return {"ok": True, "backup": create("manual")}
    except BackupError as e:
        return _error(e)


@extensions.route("POST", "/api/backups/delete")
def api_delete(req):
    try:
        delete(req.data.get("name"))
        return {"ok": True}
    except BackupError as e:
        return _error(e)


@extensions.route("GET", "/api/backups/download")
def api_download(req):
    try:
        name = req.arg("name")
        return extensions.FileResponse(path_for(name), name, lambda: None)
    except BackupError as e:
        return _error(e)


@extensions.route("POST", "/api/backups/settings")
def api_settings(req):
    try:
        password = "" if req.data.get("clear") else str(req.data.get("password") or "")
        if not password and not req.data.get("clear"):
            raise BackupError("password required")
        set_password(password)
        return {"ok": True, "encrypted": bool(password)}
    except BackupError as e:
        return _error(e)
