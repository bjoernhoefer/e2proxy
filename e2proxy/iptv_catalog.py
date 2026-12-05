"""Bounded Xtream catalogue import and local, paginated search."""
import gzip
import hashlib
import json
import os
import re
import socket
import sqlite3
import ssl
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from contextlib import closing
from http.client import HTTPException

from e2proxy import extensions, iptv
from e2proxy.logs import log

MAX_RESPONSE = 16 * 1024 * 1024
MAX_EPG = 64 * 1024 * 1024
KINDS = {"live": ("get_live_streams", "stream_id"),
         "movies": ("get_vod_streams", "stream_id"),
         "series": ("get_series", "series_id")}
_job_lock = threading.Lock()
_jobs = {}


class CatalogueError(ValueError):
    def __init__(self, reason, **details):
        super().__init__(reason)
        self.reason = reason
        self.details = details


def _failure(exc):
    """Return bounded diagnostics without exception text or provider data."""
    if isinstance(exc, CatalogueError):
        return exc.reason, exc.details
    if isinstance(exc, urllib.error.HTTPError):
        return "http_error", {"http_status": int(exc.code)}
    if isinstance(exc, urllib.error.URLError):
        exc = exc.reason
        if isinstance(exc, socket.gaierror):
            return "dns_error", {}
        if isinstance(exc, ssl.SSLError):
            return "tls_error", {}
        if isinstance(exc, TimeoutError):
            return "timeout", {}
        return "network_error", {}
    if isinstance(exc, TimeoutError):
        return "timeout", {}
    if isinstance(exc, json.JSONDecodeError):
        return "invalid_json", {"line": exc.lineno, "column": exc.colno}
    if isinstance(exc, UnicodeError):
        return "invalid_encoding", {}
    if isinstance(exc, ET.ParseError):
        return "invalid_xml", {"line": exc.position[0], "column": exc.position[1]}
    if isinstance(exc, (gzip.BadGzipFile, EOFError, zlib.error)):
        return "invalid_compression", {}
    if isinstance(exc, sqlite3.Error):
        return "database_error", {}
    if isinstance(exc, HTTPException):
        return "http_protocol_error", {}
    if isinstance(exc, OSError):
        return "io_error", {}
    return "invalid_data", {}


def _db():
    os.makedirs(iptv.DATA_DIR, exist_ok=True)
    db = sqlite3.connect(os.path.join(iptv.DATA_DIR, "iptv_catalog.sqlite3"), timeout=10)
    db.execute("""CREATE TABLE IF NOT EXISTS items (
        provider TEXT NOT NULL, kind TEXT NOT NULL, item_id TEXT NOT NULL,
        name TEXT NOT NULL, category TEXT NOT NULL, epg_id TEXT NOT NULL,
        extension TEXT NOT NULL, search TEXT NOT NULL,
        PRIMARY KEY(provider, kind, item_id))""")
    return db


def _normalize(value):
    return "".join(c for c in unicodedata.normalize("NFKD", value.casefold())
                   if not unicodedata.combining(c))


def _field(value, max_length, field, item_index):
    if value is None:
        return ""
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        raise CatalogueError("invalid_field", field=field, item_index=item_index)
    value = str(value).strip()
    if len(value) > max_length:
        raise CatalogueError("field_too_long", field=field, item_index=item_index,
                             limit=max_length)
    return value


def get_live_channels():
    """Return imported live channels in the common channel shape."""
    try:
        providers = {p["id"]: p for p in iptv.get_providers()}
        if not providers:
            return []
        with closing(_db()) as db:
            rows = db.execute(
                """SELECT provider, item_id, name, category, epg_id FROM items
                   WHERE kind = 'live' ORDER BY provider, search, item_id"""
            ).fetchall()
    except (OSError, ValueError, sqlite3.Error) as exc:
        log.warning("Imported IPTV channels unavailable: %s", exc)
        return []
    channels = []
    for provider_id, item_id, name, category, epg_id in rows:
        provider = providers.get(provider_id)
        if not provider:
            continue
        channels.append({
            "name": name,
            "ref": f"iptv:{provider_id}:{item_id}",
            "bouquet": provider["name"],
            "source": "iptv",
            "provider_id": provider_id,
            "stream_id": item_id,
            "epg_id": epg_id,
            "category_id": category,
        })
    return channels


def get_live_item(provider_id, item_id):
    """Return a live item by its stable provider-scoped ID."""
    with closing(_db()) as db:
        row = db.execute(
            """SELECT item_id, name, extension FROM items
               WHERE provider = ? AND kind = 'live' AND item_id = ?""",
            (provider_id, item_id)).fetchone()
    return {"id": row[0], "name": row[1], "extension": row[2]} if row else None


def _fetch(provider, kind):
    action, id_key = KINDS[kind]
    query = urllib.parse.urlencode({"username": provider["username"],
                                    "password": provider["password"], "action": action})
    request = urllib.request.Request(provider["url"] + "/player_api.php?" + query,
                                     headers={"User-Agent": "e2proxy"})
    with urllib.request.build_opener(iptv.NoRedirect).open(request, timeout=15) as response:
        data = response.read(MAX_RESPONSE + 1)
    if len(data) > MAX_RESPONSE:
        raise CatalogueError("catalog_too_large", limit_bytes=MAX_RESPONSE)
    entries = json.loads(data)
    if not isinstance(entries, list):
        raise CatalogueError("invalid_catalog")
    result = []
    seen = set()
    for item_index, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            raise CatalogueError("invalid_item", item_index=item_index)
        ident = _field(entry.get(id_key), 100, id_key, item_index)
        name = _field(entry.get("name"), 500, "name", item_index)
        if not ident or not re.fullmatch(r"[A-Za-z0-9._-]+", ident):
            raise CatalogueError("invalid_identifier", item_index=item_index)
        if not name:
            raise CatalogueError("missing_name", item_index=item_index)
        if ident in seen:
            raise CatalogueError("duplicate_identifier", item_index=item_index)
        seen.add(ident)
        category = _field(entry.get("category_id"), 100, "category_id", item_index)
        epg_id = _field(entry.get("epg_channel_id"), 250, "epg_channel_id", item_index)
        extension = _field(entry.get("container_extension"), 20, "container_extension", item_index)
        result.append((provider["id"], kind, ident, name, category, epg_id,
                       extension, _normalize(name)))
    return result


def epg_path(provider_id):
    """Local XMLTV cache path; provider ids never become filesystem paths."""
    digest = hashlib.sha256(provider_id.encode("utf-8")).hexdigest()
    return os.path.join(iptv.DATA_DIR, "iptv_epg", digest + ".xml")


def _same_account(provider):
    current = iptv.get_provider(provider["id"])
    return current and all(current.get(k) == provider.get(k) for k in ("url", "username", "password"))


def _fetch_epg(provider):
    query = urllib.parse.urlencode({"username": provider["username"], "password": provider["password"]})
    request = urllib.request.Request(provider["url"] + "/xmltv.php?" + query,
                                     headers={"User-Agent": "e2proxy", "Accept-Encoding": "gzip"})
    target = epg_path(provider["id"])
    os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".epg-", dir=os.path.dirname(target))
    try:
        with os.fdopen(fd, "wb") as out, \
             urllib.request.build_opener(iptv.NoRedirect).open(request, timeout=15) as response:
            stream = gzip.GzipFile(fileobj=response) if response.headers.get("Content-Encoding", "").lower() == "gzip" else response
            total = 0
            tail = b""
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_EPG:
                    raise CatalogueError("epg_too_large", limit_bytes=MAX_EPG)
                if b"\x00" in chunk:
                    raise CatalogueError("invalid_encoding")
                check = (tail + chunk).upper()
                if b"<!DOCTYPE" in check or b"<!ENTITY" in check:
                    raise CatalogueError("xml_dtd")
                tail = check[-16:]
                out.write(chunk)
        root = None
        programmes = 0
        for event, elem in ET.iterparse(temp, events=("start", "end")):
            if root is None:
                if event != "start" or elem.tag != "tv":
                    raise CatalogueError("invalid_xml_root")
                root = elem
            if event == "end" and elem.tag == "programme":
                programmes += 1
                root.clear()
            elif event == "end" and elem.tag == "channel":
                root.clear()
        if not programmes:
            raise CatalogueError("empty_epg")
        if not _same_account(provider):
            raise CatalogueError("account_changed")
        os.replace(temp, target)
        return total, programmes
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def _run(provider):
    provider_id = provider["id"]
    stage = "live"
    started = time.monotonic()
    log.info("IPTV catalogue import started provider=%s", provider_id)
    try:
        for kind in KINDS:
            stage = kind
            with _job_lock:
                _jobs[provider_id]["stage"] = stage
            stage_started = time.monotonic()
            log.info("IPTV catalogue import provider=%s stage=%s started", provider_id, stage)
            rows = _fetch(provider, kind)
            if not _same_account(provider):
                raise CatalogueError("account_changed")
            with closing(_db()) as db, db:
                if not rows and db.execute(
                        "SELECT 1 FROM items WHERE provider = ? AND kind = ? LIMIT 1",
                        (provider_id, kind)).fetchone():
                    raise CatalogueError("empty_catalog_preserved")
                db.execute("DELETE FROM items WHERE provider = ? AND kind = ?", (provider_id, kind))
                db.executemany("INSERT INTO items VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
            if kind == "live":
                from e2proxy import channels
                with channels.channel_cache_lock:
                    channels.channel_cache["last_update"] = 0
            with _job_lock:
                _jobs[provider_id]["completed"].append(kind)
            log.info("IPTV catalogue import provider=%s stage=%s items=%d duration_s=%.1f",
                     provider_id, stage, len(rows), time.monotonic() - stage_started)
        stage = "epg"
        with _job_lock:
            _jobs[provider_id]["stage"] = stage
        stage_started = time.monotonic()
        log.info("IPTV catalogue import provider=%s stage=%s started", provider_id, stage)
        epg_bytes, programmes = _fetch_epg(provider)
        log.info("IPTV catalogue import provider=%s stage=epg bytes=%d programmes=%d duration_s=%.1f",
                 provider_id, epg_bytes, programmes, time.monotonic() - stage_started)
        log.info("IPTV catalogue import complete provider=%s duration_s=%.1f",
                 provider_id, time.monotonic() - started)
        with _job_lock:
            _jobs[provider_id]["completed"].append("epg")
            _jobs[provider_id].update(running=False, ok=True, stage=None)
    except (OSError, ValueError, UnicodeError, sqlite3.Error, HTTPException, ET.ParseError, EOFError, zlib.error) as exc:
        reason, details = _failure(exc)
        log.warning("IPTV catalogue import failed provider=%s stage=%s reason=%s details=%s duration_s=%.1f",
                    provider_id, stage, reason, json.dumps(details, sort_keys=True),
                    time.monotonic() - started)
        with _job_lock:
            _jobs[provider_id].update(running=False, ok=False, error="Catalogue import failed",
                                      stage=stage, reason=reason, details=details)


@extensions.route("POST", "/api/iptv/catalog/refresh")
def refresh(req):
    provider_id = req.data.get("id")
    if not isinstance(provider_id, str) or not provider_id:
        return {"ok": False, "error": "Provider id is required"}, 400
    provider = iptv.get_provider(provider_id)
    if not provider:
        return {"ok": False, "error": "Provider not found"}, 404
    with _job_lock:
        if any(job["running"] for job in _jobs.values()):
            return {"ok": False, "error": "A catalogue import is already running"}, 409
        _jobs[provider_id] = {"running": True, "ok": None, "completed": [], "stage": None}
    threading.Thread(target=_run, args=(provider,), daemon=True, name="iptv-catalog").start()
    return {"ok": True}


@extensions.route("GET", "/api/iptv/catalog/status")
def status(req):
    provider_id = req.arg("id")
    if not iptv.get_provider(provider_id):
        return {"ok": False, "error": "Provider not found"}, 404
    with _job_lock:
        job = dict(_jobs.get(provider_id, {"running": False, "ok": None, "completed": []}))
        job["completed"] = list(job["completed"])
    return {"ok": True, "running": job["running"], "result": job["ok"],
            "completed": job["completed"], "error": job.get("error"),
            "stage": job.get("stage"), "reason": job.get("reason"),
            "details": job.get("details", {})}


@extensions.route("GET", "/api/iptv/catalog")
def search(req):
    provider_id = req.arg("id")
    kind = req.arg("kind", "live")
    if not iptv.get_provider(provider_id):
        return {"ok": False, "error": "Provider not found"}, 404
    if kind not in KINDS:
        return {"ok": False, "error": "Invalid catalogue type"}, 400
    try:
        offset = int(req.arg("offset", "0"))
        if offset < 0:
            raise ValueError
    except ValueError:
        return {"ok": False, "error": "Invalid offset"}, 400
    query = _normalize(req.arg("q").strip())
    query = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    with closing(_db()) as db:
        rows = db.execute("""SELECT item_id,name,category,epg_id,extension FROM items
             WHERE provider=? AND kind=? AND search LIKE ? ESCAPE '\\'
             ORDER BY search,item_id LIMIT 51 OFFSET ?""",
                          (provider_id, kind, "%" + query + "%", offset)).fetchall()
    return {"ok": True, "items": [dict(zip(("id", "name", "category", "epg_id", "extension"), row))
                                  for row in rows[:50]], "more": len(rows) > 50}
